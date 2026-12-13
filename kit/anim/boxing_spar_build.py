"""boxing_spar_build.py — Build the 10-second two-rig BoxingSpar10s exchange through the real Parallax pipeline:
  - Attacker (`BoxerA`): authored as `.move.json` (`unarmed: true`, `arms: "hands"`, `hands_frame: "torso"`,
    `arm_clearance: 0.22`) and solved via `kit/anim/strike.py` (`generate`) with real foot steps & hip yaw.
  - Defender (`BoxerB`): authored via `proc_r6` + `strike.py` feet + **MuJoCo (`proc_physics.react`)** hit reactions
    (`neck_deg=55`), synchronized `3-4` frame hitstop on heavy blows, and grounded canvas knockdown.
  - Scene (`BoxingSpar10s.scene.json`): rendered on 2 copies of `assets/rigs/R6_IK.blend` in Blender 5.2 (`cutscene_r6.py`)
    from an open ~82-deg side-3/4 ringside camera (`dist=10.5` st) with exact 3D fist-contact sparks & camera shake.

CLI:
    python kit/anim/boxing_spar_build.py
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
import proc_director as DR  # noqa: E402
import proc_physics as PH  # noqa: E402
import proc_r6 as P  # noqa: E402
import strike as S  # noqa: E402

FLOOR = -3.0
FPS = 60


def _defender_root_z(t: float) -> float:
    """BoxerB keeps crisp boxing spacing (~3.2 st at guard, ~2.35 st as BoxerA steps in to land, staggers back after heavy hits)."""
    knots = [
        (0.00, -3.25),
        (0.80, -3.05),
        (0.95, -2.75),   # Jab 1 pocket
        (1.30, -3.05),
        (1.55, -2.85),   # Cross 2 pocket
        (1.90, -3.45),   # Staggers back out of cross
        (2.55, -3.40),   # Counter-jab range across slip
        (3.10, -3.12),   # Hook 3 pocket
        (3.45, -3.65),   # Knocked back after hook
        (4.05, -3.45),   # Body Rip pocket
        (4.50, -3.80),
        (4.95, -3.62),   # Uppercut pocket
        (5.45, -4.10),   # Breathing room
        (5.95, -3.98),   # Flurry Jab pocket
        (6.35, -4.15),   # Flurry Cross pocket
        (6.80, -4.25),   # Flurry Left Hook pocket
        (7.25, -4.90),   # Staggers back from flurry
        (8.15, -4.95),
        (8.40, -4.75),   # Overhand KO pocket
        (8.85, -6.15),   # Knocked far back across ring
        (9.35, -6.85),
        (10.00, -6.90),
    ]
    ts = [k[0] for k in knots]
    zs = [k[1] for k in knots]
    return float(np.interp(t, ts, zs))


# 9 crisp choreographed punches over 10.00s (each with wind-up, fast strike, retract, & genuine spacing)
STRIKE_BEATS = [
    {"t": 0.95, "name": "Jab1_Block",     "arm": "Left Arm",  "part": "Head",  "dir": [0.05, 0.12, -1.0], "speed": 5.0,  "spin": 1.0, "size": 0.45, "shake": 0.08, "hitstop": 0},
    {"t": 1.55, "name": "Cross2_Clean",   "arm": "Right Arm", "part": "Head",  "dir": [-0.20, 0.25, -1.0],"speed": 10.0, "spin": 2.4, "size": 0.78, "shake": 0.16, "hitstop": 2},
    {"t": 3.10, "name": "Hook3_Counter",  "arm": "Left Arm",  "part": "Head",  "dir": [1.0, 0.18, -0.35], "speed": 13.5, "spin": 3.6, "size": 0.95, "shake": 0.22, "hitstop": 3},
    {"t": 4.05, "name": "Body4_Rip",      "arm": "Right Arm", "part": "Torso", "dir": [-0.30, 0.28, -1.0],"speed": 12.5, "spin": 1.8, "size": 0.85, "shake": 0.18, "hitstop": 3},
    {"t": 4.95, "name": "Upper5_Clean",   "arm": "Left Arm",  "part": "Head",  "dir": [0.10, 1.0, -0.45], "speed": 13.0, "spin": 2.6, "size": 0.92, "shake": 0.21, "hitstop": 3},
    {"t": 5.95, "name": "Flurry6_Jab",    "arm": "Left Arm",  "part": "Head",  "dir": [0.08, 0.16, -1.0], "speed": 7.5,  "spin": 1.8, "size": 0.62, "shake": 0.12, "hitstop": 0},
    {"t": 6.35, "name": "Flurry7_Cross",  "arm": "Right Arm", "part": "Torso", "dir": [-0.15, 0.12, -1.0],"speed": 9.0,  "spin": 1.6, "size": 0.72, "shake": 0.14, "hitstop": 0},
    {"t": 6.80, "name": "Flurry8_LHook",  "arm": "Left Arm",  "part": "Head",  "dir": [1.0, 0.20, -0.30], "speed": 14.0, "spin": 3.8, "size": 0.98, "shake": 0.23, "hitstop": 3},
    {"t": 8.40, "name": "KO9_Overhand",   "arm": "Right Arm", "part": "Head",  "dir": [-0.30, 0.30, -1.0],"speed": 17.5, "spin": 4.2, "size": 1.35, "shake": 0.30, "hitstop": 4},
]


def build_attacker_move() -> dict[str, Any]:
    """Author BoxingSpar10s_Attacker.move.json using strike.py unarmed hand targets + real stepping footwork."""
    # Orthodox guard hands in TORSO frame (y=+0.18..+0.42: 45-deg tucked elbows-in guard, NEVER horizontal plank arms!)
    G_L = [-0.46, 0.32, -1.16]
    G_R = [0.52, 0.16, -0.88]

    def mk(t, ease="InOut", yaw=28.0, pitch=14.0, roll=0.0, pos=(0.0, -0.08, 0.0), lhand=G_L, rhand=G_R, lyaw=-18.0, lpitch=-6.0, overshoot=0.0, settle=0.18):
        d: dict[str, Any] = {
            "t": round(t, 4),
            "ease": ease,
            "yaw": yaw,
            "pitch": pitch,
            "roll": roll,
            "pos": list(pos),
            "lhand": list(lhand),
            "rhand": list(rhand),
            "look_yaw": lyaw,
            "look_pitch": lpitch,
            "legs": "solved",
        }
        if overshoot > 0:
            d["overshoot"] = overshoot
            d["settle"] = settle
        return d

    # Notice `strike.py` euler(pitch, yaw, roll): NEGATIVE pitch tilts forward (-Z), POSITIVE pitch leans back (+Z).
    # NEGATIVE yaw turns Right shoulder back (orthodox); POSITIVE yaw swings Right Cross/Hook through!
    keys = [
        # Intro orthodox weave + range-finder rhythm
        mk(0.00, "InOut", yaw=-26, pitch=-14, roll=-3, pos=(-0.04, -0.08, 0.0), lhand=[-0.44, 0.34, -1.18], rhand=[0.54, 0.16, -0.88], lyaw=16),
        mk(0.35, "InOut", yaw=-20, pitch=-16, roll=4,  pos=(0.05, -0.14, 0.0),  lhand=[-0.40, 0.28, -1.20], rhand=[0.50, 0.12, -0.90], lyaw=12),
        mk(0.66, "InOut", yaw=-32, pitch=-13, roll=-4, pos=(-0.05, -0.08, 0.0), lhand=[-0.48, 0.34, -1.14], rhand=[0.54, 0.18, -0.86], lyaw=19),
        # 1. Snap Jab (0.95s)
        mk(0.84, "In",     yaw=-36, pitch=-14, roll=-2, pos=(-0.04, -0.10, 0.0), lhand=[-0.52, 0.12, -0.75], rhand=[0.52, 0.20, -0.92], lyaw=22),
        mk(0.95, "Strike", yaw=12,  pitch=-18, roll=3,  pos=(0.0, -0.10, 0.0),   lhand=[-0.06, 1.18, -2.18], rhand=[0.46, 0.22, -0.96], lyaw=-6),
        mk(1.16, "InOut",  yaw=-28, pitch=-14, roll=-2, pos=(-0.03, -0.08, 0.0), lhand=G_L, rhand=G_R, lyaw=18),
        # 2. Power Right Cross (1.55s)
        mk(1.40, "In",     yaw=-44, pitch=-15, roll=5,  pos=(0.04, -0.14, 0.0),  lhand=[-0.42, 0.30, -1.22], rhand=[0.64, 0.10, -0.68], lyaw=26),
        mk(1.55, "Strike", yaw=50,  pitch=-22, roll=-8, pos=(0.0, -0.14, 0.0),   lhand=[-0.54, 0.18, -0.92], rhand=[0.02, 1.24, -2.22], lyaw=-30),
        mk(1.90, "InOut",  yaw=-26, pitch=-13, roll=0,  pos=(0.0, -0.08, 0.0),   lhand=G_L, rhand=G_R, lyaw=16),
        # Slip RIGHT under BoxerB's counter cross (2.30 -> 2.80) -> 3. Counter Left Hook (3.10s)
        mk(2.22, "InOut",  yaw=-30, pitch=-14, roll=-2, pos=(-0.04, -0.10, 0.0), lhand=G_L, rhand=G_R, lyaw=18),
        mk(2.58, "InOut",  yaw=-38, pitch=-24, roll=22, pos=(0.36, -0.26, 0.0),  lhand=[-0.40, 0.22, -1.08], rhand=[0.52, 0.22, -0.96], lyaw=24, lpitch=-6),
        mk(2.96, "In",     yaw=-40, pitch=-20, roll=10, pos=(0.18, -0.20, 0.0),  lhand=[-1.25, 0.45, -1.15], rhand=[0.48, 0.24, -0.96], lyaw=24),
        mk(3.10, "Strike", yaw=50,  pitch=-18, roll=-14,pos=(-0.02, -0.10, 0.0), lhand=[0.14, 1.24, -2.14],  rhand=[0.44, 0.24, -0.96], lyaw=-30),
        mk(3.44, "InOut",  yaw=-26, pitch=-15, roll=2,  pos=(0.0, -0.12, 0.0),   lhand=G_L, rhand=G_R, lyaw=16),
        # 4. Digging Right Body Rip (4.05s)
        mk(3.90, "In",     yaw=-42, pitch=-22, roll=10, pos=(0.12, -0.24, 0.0),  lhand=[-0.42, 0.30, -1.14], rhand=[0.85, -0.10, -0.78], lyaw=25),
        mk(4.05, "Strike", yaw=44,  pitch=-24, roll=-8, pos=(-0.02, -0.22, 0.0), lhand=[-0.50, 0.26, -0.96], rhand=[0.02, 0.38, -2.20],  lyaw=-26),
        # 5. Rising Left Uppercut (4.95s)
        mk(4.42, "InOut",  yaw=-28, pitch=-16, roll=-4, pos=(-0.04, -0.14, 0.0), lhand=G_L, rhand=G_R, lyaw=18),
        mk(4.80, "In",     yaw=-44, pitch=-22, roll=-14,pos=(-0.14, -0.24, 0.0), lhand=[-0.65, -0.20, -0.92], rhand=[0.48, 0.26, -0.98], lyaw=26),
        mk(4.95, "Strike", yaw=34,  pitch=-4,  roll=8,  pos=(0.0, 0.04, 0.0),    lhand=[-0.02, 1.28, -2.08],  rhand=[0.46, 0.22, -0.96], lyaw=-20, lpitch=-14),
        mk(5.35, "InOut",  yaw=-28, pitch=-14, roll=0,  pos=(0.0, -0.08, 0.0),   lhand=G_L, rhand=G_R, lyaw=18),
        # 6-7-8. Rapid 3-Punch Flurry: Jab (5.95) -> Cross (6.35) -> Whipping Left Hook (6.80)
        mk(5.84, "In",     yaw=-34, pitch=-15, roll=0,  pos=(0.0, -0.12, 0.0),   lhand=[-0.52, 0.14, -0.76], rhand=G_R, lyaw=20),
        mk(5.95, "Strike", yaw=10,  pitch=-18, roll=2,  pos=(0.0, -0.10, 0.0),   lhand=[-0.06, 1.18, -2.16], rhand=[0.48, 0.22, -0.96], lyaw=-6),
        mk(6.22, "In",     yaw=-40, pitch=-16, roll=4,  pos=(0.02, -0.14, 0.0),  lhand=[-0.44, 0.28, -1.14], rhand=[0.62, 0.08, -0.72], lyaw=24),
        mk(6.35, "Strike", yaw=44,  pitch=-22, roll=-6, pos=(0.0, -0.16, 0.0),   lhand=[-0.52, 0.20, -0.92], rhand=[0.04, 0.44, -2.20], lyaw=-26),
        mk(6.66, "In",     yaw=-36, pitch=-16, roll=8,  pos=(0.08, -0.16, 0.0),  lhand=[-1.22, 0.42, -1.10], rhand=[0.46, 0.24, -0.96], lyaw=22),
        mk(6.80, "Strike", yaw=52,  pitch=-18, roll=-14,pos=(-0.02, -0.10, 0.0), lhand=[0.18, 1.22, -2.14],  rhand=[0.46, 0.22, -0.96], lyaw=-30),
        mk(7.25, "InOut",  yaw=-26, pitch=-14, roll=0,  pos=(0.0, -0.10, 0.0),   lhand=G_L, rhand=G_R, lyaw=16),
        # Stalk + Coiled Right Overhand KO (8.40s) -> Follow-through -> Victory Guard (10.00s)
        mk(7.80, "InOut",  yaw=-32, pitch=-16, roll=4,  pos=(0.04, -0.14, 0.0),  lhand=[-0.44, 0.34, -1.22], rhand=G_R, lyaw=20),
        mk(8.22, "In",     yaw=-56, pitch=-20, roll=16, pos=(0.14, -0.22, 0.0),  lhand=[-0.38, 0.36, -1.26], rhand=[1.15, 0.65, -0.58], lyaw=34),
        mk(8.40, "Strike", yaw=62,  pitch=-26, roll=-18,pos=(-0.05, -0.14, 0.0), lhand=[-0.54, 0.16, -0.88], rhand=[-0.02, 1.28, -2.26], lyaw=-36),
        mk(8.75, "Out",    yaw=44,  pitch=-20, roll=-10,pos=(-0.02, -0.14, 0.0), lhand=G_L, rhand=[0.25, 0.48, -1.55], lyaw=-24),
        mk(9.25, "InOut",  yaw=-26, pitch=-14, roll=0,  pos=(0.0, -0.08, 0.0),   lhand=G_L, rhand=G_R, lyaw=16),
        mk(10.00,"InOut",  yaw=-26, pitch=-14, roll=-2, pos=(-0.03, -0.08, 0.0), lhand=G_L, rhand=G_R, lyaw=16),
    ]

    # Alternating stepping feet advancing smoothly behind BoxerB (~2.60 studs advance total, staying ~2.1-2.6 st behind B before KO)
    feet = [
        {"t": 0.00, "ease": "InOut", "left": [-0.52, 0.0, -0.45], "right": [0.54, 0.0, 0.45], "left_h": 0.0, "right_h": 0.0, "hip_shift": [0.0, 0.0, 0.0], "root": [0.0, 0.0, 0.0]},
        {"t": 0.80, "ease": "InOut", "left": [-0.52, 0.0, -0.45], "right": [0.54, 0.0, 0.45], "left_h": 0.0, "right_h": 0.0, "hip_shift": [0.0, 0.0, -0.04], "root": [0.0, 0.0, -0.10]},
        {"t": 1.38, "ease": "InOut", "left": [-0.52, 0.0, -0.60], "right": [0.54, 0.0, 0.35], "left_h": 0.0, "right_h": 0.0, "left_lift": 0.30, "hip_shift": [0.0, 0.0, -0.06], "root": [0.0, 0.0, -0.42]},
        {"t": 2.95, "ease": "InOut", "left": [-0.52, 0.0, -0.50], "right": [0.54, 0.0, 0.40], "left_h": 0.0, "right_h": 0.0, "right_lift": 0.30, "hip_shift": [0.0, 0.0, -0.05], "root": [0.0, 0.0, -0.82]},
        {"t": 4.70, "ease": "InOut", "left": [-0.52, 0.0, -0.55], "right": [0.54, 0.0, 0.40], "left_h": 0.0, "right_h": 0.0, "left_lift": 0.32, "hip_shift": [0.0, 0.0, -0.06], "root": [0.0, 0.0, -1.25]},
        {"t": 5.80, "ease": "InOut", "left": [-0.52, 0.0, -0.50], "right": [0.54, 0.0, 0.42], "left_h": 0.0, "right_h": 0.0, "right_lift": 0.30, "hip_shift": [0.0, 0.0, -0.05], "root": [0.0, 0.0, -1.55]},
        {"t": 6.65, "ease": "InOut", "left": [-0.52, 0.0, -0.56], "right": [0.54, 0.0, 0.38], "left_h": 0.0, "right_h": 0.0, "left_lift": 0.32, "hip_shift": [0.0, 0.0, -0.06], "root": [0.0, 0.0, -2.05]},
        {"t": 8.15, "ease": "InOut", "left": [-0.52, 0.0, -0.50], "right": [0.54, 0.0, 0.45], "left_h": 0.0, "right_h": 0.0, "right_lift": 0.34, "hip_shift": [0.0, 0.0, -0.08], "root": [0.0, 0.0, -2.45]},
        {"t": 8.40, "ease": "Strike","left": [-0.54, 0.0, -0.68], "right": [0.54, 0.0, 0.35], "left_h": 0.0, "right_h": 0.0, "left_lift": 0.26, "hip_shift": [0.0, 0.0, -0.14], "root": [0.0, 0.0, -2.65]},
        {"t": 9.25, "ease": "InOut", "left": [-0.52, 0.0, -0.45], "right": [0.54, 0.0, 0.45], "left_h": 0.0, "right_h": 0.0, "right_lift": 0.25, "hip_shift": [0.0, 0.0, 0.0], "root": [0.0, 0.0, -2.60]},
        {"t": 10.00,"ease": "InOut", "left": [-0.52, 0.0, -0.45], "right": [0.54, 0.0, 0.45], "left_h": 0.0, "right_h": 0.0, "hip_shift": [0.0, 0.0, 0.0], "root": [0.0, 0.0, -2.60]},
    ]

    move = {
        "name": "BoxingSpar10s_Attacker",
        "kind": "strike",
        "unarmed": True,
        "hands_frame": "torso",
        "fps": FPS,
        "arm_slide": 0.52,
        "leg_slide": 0.42,
        "leg_twist_follow": 0.72,
        "pelvis_drop_max": 0.22,
        "arm_clearance": 0.22,
        "lag": 0.02,
        "keys": keys,
        "feet": feet,
    }
    return move


def build_defender_clip() -> dict[str, Any]:
    """Build BoxerB defender clip (facing +Z across 3.65 st gap) with MuJoCo physical hit reactions + canvas KO."""
    D2R = math.pi / 180.0

    def dp(yaw=22.0, lean=12.0, roll=0.0, dy=-0.08, hp=-8.0, ar=68.0, al=74.0, orr=-18.0, ol=-18.0, zr=0.0, zl=0.0, lr=22.0, ll=-22.0, liftr=0.14, liftl=0.14):
        p = DR.rest()
        p = DR.turn(p, "Torso", [-lean * D2R, yaw * D2R, roll * D2R])
        p["Torso"][5] += dy
        p = DR.turn(p, "Head", [-hp * D2R, (-yaw * 0.9) * D2R, 0.0])
        for leg, a, lift, s in (("Right Leg", lr, liftr, 1), ("Left Leg", ll, liftl, -1)):
            p = DR.turn(p, leg, [a * D2R, 0.0, 4.0 * D2R * s])
            p[leg][5] += lift
        for arm, a, o, z, s in (("Right Arm", ar, orr, zr, 1), ("Left Arm", al, ol, zl, -1)):
            # 45-65 deg tucked guard (45 = forearm forward-up diagonally; 95 = jab extension)
            p = DR.turn(p, arm, [a * D2R, 0.0, o * D2R * s])
            p[arm][6] += z
        return p

    raw = [
        {"t": 0.00, "stiff": 1.1, "pose": dp(yaw=22, lean=12, dy=-0.08, ar=58, al=64)},
        {"t": 0.45, "stiff": 1.1, "pose": dp(yaw=18, lean=14, roll=-3, dy=-0.12, ar=60, al=66)},
        # Tighten shell block for Jab 1 (0.95)
        {"t": 0.94, "stiff": 1.8, "pose": dp(yaw=14, lean=16, dy=-0.14, hp=-14, ar=72, al=74, orr=-26, ol=-26)},
        {"t": 1.18, "stiff": 1.3, "pose": dp(yaw=22, lean=12, dy=-0.08, ar=60, al=64)},
        # Cross 2 recoil (1.55)
        {"t": 1.55, "stiff": 1.5, "pose": dp(yaw=18, lean=10, dy=-0.08, ar=58, al=62, orr=-14, ol=-14)},
        # Recover & fire Counter Straight (2.55s) that whiffs cleanly over BoxerA's right slip!
        {"t": 2.15, "stiff": 1.3, "pose": dp(yaw=24, lean=13, dy=-0.10, ar=62, al=64)},
        {"t": 2.55, "stiff": 2.4, "pose": dp(yaw=-18, lean=16, dy=-0.10, ar=60, al=92, ol=-6, zl=-0.42)},
        {"t": 2.86, "stiff": 1.6, "pose": dp(yaw=12, lean=14, dy=-0.10, ar=60, al=64, orr=-16, ol=-16)},
        # Eat Left Counter Hook (3.10) -> then double over at Body Rip (4.05)
        {"t": 3.55, "stiff": 1.3, "pose": dp(yaw=24, lean=12, dy=-0.12, ar=60, al=66)},
        {"t": 4.05, "stiff": 1.8, "pose": dp(yaw=10, lean=26, dy=-0.24, ar=48, al=48, orr=-22, ol=-22, liftr=0.22, liftl=0.22)},
        {"t": 4.30, "stiff": 1.8, "pose": dp(yaw=8,  lean=34, roll=-8, dy=-0.28, hp=-20, ar=42, al=44, orr=-24, ol=-24, liftr=0.26, liftl=0.26)},
        # Eat Uppercut (4.95)
        {"t": 4.94, "stiff": 1.5, "pose": dp(yaw=16, lean=16, dy=-0.16, ar=54, al=58, orr=-14, ol=-14)},
        {"t": 5.45, "stiff": 1.2, "pose": dp(yaw=22, lean=12, dy=-0.10, ar=60, al=66)},
        # Staggered through Flurry (5.95, 6.35, 6.80)
        {"t": 5.95, "stiff": 1.7, "pose": dp(yaw=14, lean=16, dy=-0.12, ar=70, al=72, orr=-24, ol=-24)},
        {"t": 6.35, "stiff": 1.7, "pose": dp(yaw=18, lean=20, dy=-0.16, ar=56, al=62)},
        {"t": 6.80, "stiff": 1.5, "pose": dp(yaw=14, lean=10, dy=-0.10, ar=50, al=54, orr=-10, ol=-10)},
        # Wobble & drop guard before KO (7.40 -> 8.39)
        {"t": 7.55, "stiff": 1.2, "pose": dp(yaw=26, lean=8,  roll=8,  dy=-0.14, ar=46, al=52, orr=-10, ol=-12)},
        {"t": 8.15, "stiff": 1.2, "pose": dp(yaw=16, lean=14, roll=-6, dy=-0.12, ar=52, al=56, orr=-14, ol=-14)},
        {"t": 8.39, "stiff": 1.5, "pose": dp(yaw=18, lean=12, dy=-0.10, ar=50, al=54)},
        # Beat 9 KO Overhand (8.40): recoil back -> collapse flat onto canvas mat (9.35 -> 10.00)
        {"t": 8.60, "stiff": 2.2, "pose": dp(yaw=-24, lean=-38, roll=18, dy=0.12, hp=32, lr=26, ll=-18, ar=38, al=46, orr=34, ol=36)},
        {"t": 8.95, "stiff": 1.8, "pose": dp(yaw=-18, lean=-70, roll=14, dy=-0.95, hp=24, lr=16, ll=8, liftr=0.20, liftl=0.16, ar=32, al=38, orr=46, ol=44)},
        {"t": 9.35, "stiff": 1.5, "pose": dp(yaw=-12, lean=-85, roll=8,  dy=-2.32, hp=12, lr=12, ll=4, liftr=0.08, liftl=0.08, ar=18, al=24, orr=52, ol=48)},
        {"t": 10.00,"stiff": 1.1, "pose": dp(yaw=-12, lean=-85, roll=8,  dy=-2.34, hp=10, lr=12, ll=4, liftr=0.08, liftl=0.08, ar=18, al=24, orr=52, ol=48)},
    ]
    params = {
        "follow": {"Torso": 0.25, "Head": 0.55, "Right Arm": 0.55, "Left Arm": 0.55, "Right Leg": 0.25, "Left Leg": 0.25},
        "delay": {"Head": 0.02, "Right Arm": 0.02, "Left Arm": 0.02},
        "lean_v": 0.0,
        "lean_a": 0.0,
    }
    base = P.sim(raw, 10.00, params, loop=False, plant=False, interp="hermite", name="BoxingSpar10s_Defender")
    ts = np.asarray(base["times"], float)
    base["root"] = [[0.0, 1.0, 0.0, 0.0, 0.0, 0.0, float(round(_defender_root_z(float(t)), 5))] for t in ts]

    mj_hits = [
        {"t": float(h["t"]), "part": h["part"], "dir": list(h["dir"]), "speed": float(h["speed"]), "spin": float(h["spin"]), "dur": 0.065 if h["speed"] < 15.0 else 0.085}
        for h in STRIKE_BEATS
    ]
    reacted, peak_disp = PH.react(
        base,
        mj_hits,
        w_joint=13.5,
        w_root=8.5,
        neck_deg=52.0,
        root_give=0.35,
        give_s=0.42,
        joint_give=0.38,
        part_give=0.10,
        root_rot_give=0.75,
    )
    rig = C.load_rig("R6")
    W = C.world_frames(reacted, rig)
    for i, fr in enumerate(W):
        low = min(C.lowest(rig, p, fr[p]) for p in fr if p in rig["sizes"] and p != rig["root"])
        if low < FLOOR - 0.03:
            reacted["joints"]["Torso"]["frames"][i][5] += (FLOOR - 0.03) - low
    reacted["name"] = "BoxingSpar10s_Defender"
    reacted["source"] = {"kind": "proc_boxing", "move": "boxing_spar_defender_mujoco", "dossier": "boxing_set", "mujoco_peak_disp": round(peak_disp, 3)}
    return reacted


def _inject_hitstop(clip: dict[str, Any], stop_frames_by_idx: dict[int, int]) -> dict[str, Any]:
    """Hold pose identically for `k` frames at heavy Hit frames while keeping exact final 60fps duration."""
    if not stop_frames_by_idx:
        return clip
    out = copy.deepcopy(clip)
    n = len(clip["times"])
    map_idx = []
    # Build remapped source indices (hold heavy impact frames, skip gently during late settle to preserve n frames)
    extra_total = sum(stop_frames_by_idx.values())
    late_skip_every = max(2, int(round(60 / max(1, extra_total))))
    skipped = 0
    for i in range(n):
        map_idx.append(i)
        if i in stop_frames_by_idx:
            map_idx.extend([i] * stop_frames_by_idx[i])
        elif i > int(n * 0.89) and skipped < extra_total and (i % late_skip_every == 0):
            map_idx.pop()
            skipped += 1
    map_idx = (map_idx + [n - 1] * n)[:n]

    for j, jdata in out["joints"].items():
        fr = clip["joints"][j]["frames"]
        out["joints"][j]["frames"] = [list(fr[idx]) for idx in map_idx]
    if isinstance(clip.get("root"), list) and len(clip["root"]) == n:
        out["root"] = [list(clip["root"][idx]) for idx in map_idx]
    return out


def build_all(out_dir: str = "build/animations") -> dict[str, Any]:
    os.makedirs(out_dir, exist_ok=True)
    move = build_attacker_move()
    move_path = os.path.join("assets", "animations", "BoxingSpar10s_Attacker.move.json")
    json.dump(move, open(move_path, "w", encoding="utf-8"), indent=1)

    att_raw, rep = S.generate(move)
    att_raw.pop("sword", None)
    att_raw["name"] = "BoxingSpar10s_Attacker"
    att_raw["source"] = {"kind": "strike_unarmed", "move": move_path, "arm_sink": rep.get("arm_sink")}

    # Lift Torso subtly on any Attacker frame where angled foot corner dips below FLOOR - 0.03
    rig = C.load_rig("R6")
    Wa_raw = C.world_frames(att_raw, rig)
    for i, fr in enumerate(Wa_raw):
        low = min(C.lowest(rig, leg, fr[leg]) for leg in ("Right Leg", "Left Leg"))
        if low < FLOOR - 0.03:
            att_raw["joints"]["Torso"]["frames"][i][5] += (FLOOR - 0.03) - low

    # Align STRIKE_BEATS cleanly using clip.metrics' actual strike detector (or nearest arm speed peak >= threshold)
    Wa0 = C.world_frames(att_raw, rig)
    n_frames = len(att_raw["times"])
    for h in STRIKE_BEATS:
        arm = h["arm"]
        hand = np.array([(fr[arm] @ np.array([0.0, -1.0, 0.0, 1.0]))[:3] for fr in Wa0], float)
        spd = np.r_[0.0, np.linalg.norm(np.diff(hand, axis=0), axis=1)] * FPS
        f0 = max(1, int(round((h["t"] - 0.14) * FPS)))
        f1 = min(n_frames - 2, int(round((h["t"] + 0.04) * FPS)))
        pk = f0 + int(np.argmax(spd[f0:f1 + 1]))
        hit_f = min(n_frames - 1, pk + 1)
        h["t"] = float(round(hit_f / FPS, 6))
        h["frame"] = hit_f

    vic_raw = build_defender_clip()

    # Apply synchronized 2-4 frame hitstop on heavy punches across both boxers AND shift Hit events to remapped frames!
    stops = {h["frame"]: h["hitstop"] for h in STRIKE_BEATS if h["hitstop"] > 0}
    att = _inject_hitstop(att_raw, stops)
    vic = _inject_hitstop(vic_raw, stops)

    Wa = C.world_frames(att, rig)
    Wb = C.world_frames(vic, rig)
    fx = []
    hit_contacts = []
    cum = 0
    remapped_events = []
    for h in STRIKE_BEATS:
        fi = min(n_frames - 1, h["frame"] + cum)
        h["disp_frame"] = fi
        cum += h["hitstop"]
        remapped_events.append({"t": float(round(fi / FPS, 6)), "name": "Hit", "by": h["arm"], "label": h["name"]})
        fist = (Wa[fi][h["arm"]] @ np.array([0.0, -1.0, 0.0, 1.0]))[:3]
        tgt = (Wb[fi][h["part"]] @ np.array([0.0, 0.1 if h["part"] == "Head" else 0.2, 0.0, 1.0]))[:3]
        dist = float(np.linalg.norm(fist - tgt))
        mid = 0.5 * (fist + tgt)
        hit_contacts.append({"name": h["name"], "t": round(fi / FPS, 3), "frame": fi, "dist_studs": round(dist, 3)})
        fx.append({"frame": fi, "type": "impact", "pos": [round(float(v), 3) for v in mid], "size": h["size"], "frames": 6})
    att["events"] = remapped_events

    att_path = os.path.join(out_dir, "BoxingSpar10s_Attacker.clip.json")
    vic_path = os.path.join(out_dir, "BoxingSpar10s_Defender.clip.json")
    json.dump(att, open(att_path, "w", encoding="utf-8"), indent=1)
    json.dump(vic, open(vic_path, "w", encoding="utf-8"), indent=1)

    # OPEN ~82-deg SIDE-3/4 FIGHTING-GAME CAMERA (shows full bodies, daylight between chests, & footwork!)
    camera = []
    for fi in range(n_frames):
        ta = Wa[fi]["Torso"][:3, 3]
        tb = Wb[fi]["Torso"][:3, 3]
        mid = 0.5 * (ta + tb)
        mid[1] = max(-1.2, min(0.8, 0.35 * mid[1]))
        u = fi / max(n_frames - 1, 1)
        # Side-biased 3/4 view (+X side with slight +Z front bias, ~10.6 st away) -> NEVER blocks behind BoxerA!
        ang = math.radians(16.0 - 12.0 * math.sin(math.pi * u))
        cam_dist = 10.6
        cx = mid[0] + cam_dist * math.cos(ang)
        cz = mid[2] + cam_dist * math.sin(ang)
        cy = 1.65 + 0.25 * math.sin(math.pi * u)

        sx = sy = 0.0
        for h in STRIKE_BEATS:
            dt_h = (fi - h["disp_frame"]) / float(FPS)
            if 0.0 <= dt_h < 0.20:
                amp = h["shake"] * math.exp(-dt_h * 16.0)
                sx += amp * math.sin(dt_h * 135.0)
                sy += amp * math.cos(dt_h * 170.0)
        camera.append({
            "loc": [round(float(cx + sx), 4), round(float(cy + sy), 4), round(float(cz), 4)],
            "target": [round(float(mid[0] + 0.4 * sx), 4), round(float(mid[1] + 0.4 * sy), 4), round(float(mid[2]), 4)],
        })

    cut_out = os.path.join(out_dir, "BoxingSpar10s.cut").replace("\\", "/")
    os.makedirs(cut_out, exist_ok=True)
    scene = {
        "name": "BoxingSpar10s",
        "fps": FPS,
        "frames": n_frames,
        "every": 2,
        "size": [768, 512],
        "out": cut_out,
        "actors": {
            "BoxerA": {"clip": att_path.replace("\\", "/"), "look": "noob", "visible": [True] * n_frames},
            "BoxerB": {"clip": vic_path.replace("\\", "/"), "look": "shadow", "visible": [True] * n_frames},
        },
        "fx": fx,
        "camera": camera,
    }
    scene_path = os.path.join(out_dir, "BoxingSpar10s.scene.json")
    json.dump(scene, open(scene_path, "w", encoding="utf-8"))
    return {
        "attacker": att_path,
        "defender": vic_path,
        "scene": scene_path,
        "arm_sink": rep.get("arm_sink"),
        "hit_contacts": hit_contacts,
    }


if __name__ == "__main__":
    print(json.dumps(build_all(), indent=1))
