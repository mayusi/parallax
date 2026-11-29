"""Sprint 6 tests: shared_polish (N4), PassRecorder pass-clash auditing, and in-place turn_repair."""
import math
import os
import sys

import numpy as np

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.abspath(os.path.join(HERE, "..", "..", ".."))
sys.path.insert(0, os.path.join(ROOT, "kit", "anim"))
os.chdir(ROOT)

import pass_audit as PA     # noqa: E402
import shared_polish as SP  # noqa: E402
import turn_repair as TR    # noqa: E402


def _make_strike_clip(jump_frame=None):
    n = 30
    times = [round(i / 60.0, 6) for i in range(n)]
    joints = {}
    for part in ("Torso", "Head", "Right Arm", "Left Arm", "Right Leg", "Left Leg"):
        frames = []
        for i in range(n):
            # Smooth strike curve peaking in speed cleanly around frame 14 -> Hit at frame 15
            ang = 0.65 * (1.0 + math.tanh((i - 14.0) / 3.0))
            if jump_frame is not None and i == jump_frame and part == "Torso":
                ang += math.radians(125.0)
            h = ang / 2.0
            frames.append([0.0, math.sin(h), 0.0, math.cos(h), 0.0, 0.0, 0.0])
        joints[part] = {"frames": frames}
    tips = [[0.0, 1.0, -3.0 - 0.1 * i] for i in range(n)]
    return {
        "schema": 1,
        "name": "PolishTest",
        "rig": "R6",
        "fps": 60,
        "loop": False,
        "duration": times[-1],
        "times": times,
        "events": [{"name": "Hit", "t": times[15]}],
        "joints": joints,
        "sword": {"tip": tips},
        "source": {"kind": "proc_blade"},
    }


def test_shared_polish_adds_camera_smear_and_preserves_length_and_hit():
    src = _make_strike_clip()
    out = SP.apply_default(src, {"upper": True})
    assert out["times"] == src["times"]
    assert len(out["joints"]["Torso"]["frames"]) == len(src["times"])
    assert "camera_kick" in out and out["camera_kick"]["t"] == round(src["events"][0]["t"], 4)
    names = {e["name"] for e in out["events"]}
    assert {"Swing", "ActiveStart", "Hit", "ActiveEnd", "Smear"} <= names
    assert out["upper"] is True
    assert {"impact_dip", "push", "overlap", "whip_chain"} <= set(out["polish"]["passes"])
    assert isinstance(out["polish"]["whip_chain"]["ordered"], bool)


def test_pass_recorder_detects_reversal_clash():
    rec = PA.PassRecorder()
    c0 = _make_strike_clip()
    c1 = _make_strike_clip()
    for f in c1["joints"]["Torso"]["frames"]:
        f[6] -= 1.2
    c2 = _make_strike_clip()
    for f in c2["joints"]["Torso"]["frames"]:
        f[6] -= 0.4  # undoes 0.8 of the -1.2 move -> 66% undo
    rec.snapshot(c0, "sim")
    rec.snapshot(c1, "stance")
    rec.snapshot(c2, "plant")
    rep = rec.compare()
    assert len(rep["clashes"]) >= 1
    assert rep["clashes"][0]["earlier"] == "stance"
    assert rep["clashes"][0]["later"] == "plant"
    assert rep["clashes"][0]["undo_ratio"] > 0.4


def test_turn_repair_in_place_fixes_jump_without_lengthening_or_moving_hit():
    bad = _make_strike_clip(jump_frame=10)
    fixed, reading = TR.repair_in_place(bad)
    assert len(fixed["times"]) == len(bad["times"])
    assert fixed["duration"] == bad["duration"]
    assert fixed["events"][0]["t"] == bad["events"][0]["t"]
    assert reading["longer_by"] == 0.0
    assert reading["after"]["deg"] <= 90.0
    assert reading["over_after"] == 0


def test_turn_repair_in_place_keeps_two_hand_grip_and_zero_added_problems():
    c = _make_strike_clip(jump_frame=8)
    n = len(c["times"])
    c["two_hand"] = True
    c["grip"] = [[0.0, 0.0, 0.0, 1.0, 0.0, -1.0, 0.0]] * n
    c["sword"] = {
        "grip": [[0.0, -1.0, 0.0]] * n,
        "tip": [[0.0, 3.0, -2.0]] * n,
        "dir": [[0.0, 0.8, -0.6]] * n,
    }
    fixed, r = TR.repair_in_place(c)
    assert r["over_after"] == 0
    assert len(fixed["grip"]) == n
    assert TR.held(c, fixed) == []
