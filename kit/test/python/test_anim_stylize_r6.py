"""Unit tests for kit/anim/stylize_r6.py."""

from __future__ import annotations

import math
import os
import sys

ROOT_DIR = os.path.abspath(os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "..", ".."))
ANIM_DIR = os.path.join(ROOT_DIR, "kit", "anim")
if ANIM_DIR not in sys.path:
    sys.path.insert(0, ANIM_DIR)

import clip as C  # noqa: E402
import loco_pack as LP  # noqa: E402
import stylize_r6 as ST  # noqa: E402


def _joint_span_deg(clip_data: dict, joint: str) -> float:
    fr = clip_data["joints"][joint]["frames"]
    q0 = fr[0][:4]
    return max(abs(C.quat_angle(q0, f[:4])) for f in fr)


def test_stylize_locomotion_increases_dynamics_and_keeps_r6_clean():
    raw_run = LP.generate_loco_clip("run", rig="R6", backend="analytic", r6_backend="cpu", root=ROOT_DIR)
    styled = ST.stylize_clip(raw_run, preset="locomotion", rig="R6", root=ROOT_DIR)

    r6 = C.load_rig("R6", root=ROOT_DIR)
    m = C.metrics(styled, r6)
    assert m["problems"] == [], f"Stylized R6 run problems: {m['problems']}"
    assert _joint_span_deg(styled, "Torso") > _joint_span_deg(raw_run, "Torso")
    assert _joint_span_deg(styled, "Right Arm") > _joint_span_deg(raw_run, "Right Arm")


def test_stylize_r15_action_re_locks_feet_cleanly():
    raw_pivot = LP.generate_loco_clip("pivot", rig="R15", backend="analytic", root=ROOT_DIR)
    styled = ST.stylize_clip(raw_pivot, preset="anime", rig="R15", apply_polish=False, root=ROOT_DIR)

    r15 = C.load_rig("R15", root=ROOT_DIR)
    m = C.metrics(styled, r15)
    assert m["problems"] == [], f"Stylized R15 pivot problems: {m['problems']}"
    assert styled["source"]["stylized"]["preset"] == "anime"


def test_stylize_r6_keeps_socket_bounds_and_zero_pop():
    raw_run = LP.generate_loco_clip("run", rig="R6", backend="analytic", r6_backend="cpu", root=ROOT_DIR)
    styled = ST.stylize_clip(raw_run, preset="locomotion", rig="R6", root=ROOT_DIR)
    for leg in ("Right Leg", "Left Leg"):
        for fr in styled["joints"][leg]["frames"]:
            mag = math.sqrt(sum(v * v for v in fr[4:7]))
            assert mag <= 0.65, f"{leg} detached {mag:.3f} > 0.65"
    r6 = C.load_rig("R6", root=ROOT_DIR)
    m = C.metrics(styled, r6)
    assert m["problems"] == []
