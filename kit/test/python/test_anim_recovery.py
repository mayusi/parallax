"""proc_blade's RECOVERY FOOTWORK (C1, kit/anim/proc_blade.py)."""
import copy
import json
import os
import sys

import numpy as np
import pytest

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.abspath(os.path.join(HERE, "..", "..", ".."))
sys.path.insert(0, os.path.join(ROOT, "kit", "anim"))
os.chdir(ROOT)
import autoloop as AL          # noqa: E402
import clip as C               # noqa: E402
import foot_modes as FM        # noqa: E402
import owner_faults as OF      # noqa: E402
import proc_blade as PB        # noqa: E402
import proc_candidates as PC   # noqa: E402
import proc_dossier as DS      # noqa: E402

if not os.path.isfile(os.path.join(ROOT, DS.DIR, "katana_kesa.json")) or not os.path.isfile(os.path.join(ROOT, "assets", "animations", "gestures", "katana_kesa_cut.json")):
    pytest.skip("katana_kesa dossier/gesture not present in this checkout", allow_module_level=True)

N0 = {"time": 0.0, "weight": 0.0, "space": 0.0, "flow": 0.0}
_S = AL.sample(24, 11)
SETTINGS = {
    "neutral": (N0, None, "proper"),
    "plain": (N0, None, None),
    "heavy": ({"time": -0.4, "weight": 0.8, "space": 0.3, "flow": 0.3}, None, "proper"),
    "light": ({"time": 0.5, "weight": -0.7, "space": -0.5, "flow": -0.3}, None, "proper"),
    "auto_best": ({"time": -0.101, "weight": -0.047, "space": 0.098, "flow": 0.015},
                  {"stance_width": 1.37, "crouch": -0.004, "step": 0.951, "snap": 1.063, "hold": 0.9, "turn": -0.823,
                   "follow": 1.006}, "proper"),
    "loose_calm": (_S[13]["efforts"], _S[13]["taste"], "calm"),
    "sample_8": (_S[8]["efforts"], _S[8]["taste"], None),
    "max_calm": ({"time": 1.0, "weight": 1.0, "space": 1.0, "flow": 1.0},
                 {"stance_width": 2.0, "crouch": 0.2, "step": 1.4, "snap": 1.4, "hold": 0.6, "turn": 20.0, "follow": 1.6},
                 "calm"),
    "fast_aggressive": ({"time": -1.0, "weight": 1.0, "space": 0.0, "flow": 1.0}, None, "aggressive"),
}
EXTREMES = ("loose_calm", "sample_8", "max_calm", "fast_aggressive")
TORSO_HOME = 0.06
TORSO_HOME_LOOSE = 0.12
CUT_SAME = 0.005
_B = {}


def katana():
    d = DS.require("katana_kesa")
    sw = json.load(open(d["build"]["move_file"], encoding="utf-8"))["sword"]
    return {**d, "build": {**d["build"], "gestures": {"*": "katana_kesa_cut"}, "sword": sw}}


RETURN = [{"name": "return", "t": 0.86, "seg": "settle", "phase": "rest",
           "torso": {"yaw": -6, "pitch": 6, "roll": 0, "crouch": 0.62, "x": 0.0, "z": -0.3},
           "sword": {"reach": [-0.25, -0.5, -0.83], "blade": [0.05, 0.4, -0.92]}},
          {"name": "chudan_end", "t": 0.95, "seg": "settle", "phase": "rest", "stiff": 2.0}]


def with_return(g):
    if g["beats"][-1]["name"] != "chudan_end":
        g["beats"] += copy.deepcopy(RETURN)
        g["end"] = 0.98
        for leg in ("Right Leg", "Left Leg"):
            g["feet"][leg][-1]["t"] = 0.95
        g["segments"]["settle"] = "back to chudan"
    return g


def gesture(recovery="back", tweak=None):
    g = with_return(copy.deepcopy(PB.gesture_for(katana(), "x")))
    g.pop("recovery", None)
    if recovery is not None:
        g["recovery"] = recovery
    if tweak:
        tweak(g)
    return g


def beat(g, name):
    return next(b for b in g["beats"] if b["name"] == name)


def short_hold(g):
    g["feet"]["Right Leg"] = [{"t": 0.0, "at": [0.45, -0.55]}, {"t": 0.02, "at": [0.45, -0.55]},
                              {"t": 0.05, "at": [0.42, -1.45], "lift": 0.35}, {"t": 0.95, "at": [0.42, -1.45]}]
    beat(g, "zanshin")["t"], beat(g, "zanshin_b")["t"] = 0.42, 0.43


def early_return(g):
    beat(g, "zanshin")["t"], beat(g, "zanshin_b")["t"] = 0.42, 0.44


def no_room(g):
    beat(g, "zanshin_b")["t"], beat(g, "return")["t"] = 0.9, 0.93


TWEAKS = {None: None, "short_hold": short_hold, "early_return": early_return, "no_room": no_room}


def built(recovery="back", setting="neutral", footwork="planted", tweak=None):
    k = (recovery, setting, footwork, tweak)
    if k not in _B:
        g = gesture(recovery, TWEAKS[tweak])
        eff, taste, intent = SETTINGS[setting]
        keep = PB.gesture_for
        PB.gesture_for = lambda d, name: copy.deepcopy(g)
        try:
            _B[k] = PB.build(katana(), {**eff, "arms": PB.HABITS[0]}, "RecoveryTest", intent=intent, footwork=footwork,
                             taste=taste)
        finally:
            PB.gesture_for = keep
    return _B[k]


def soles(c, leg):
    W = C.world_frames(c, C.load_rig("R6"))
    return np.array([(fr[leg] @ np.array([0.0, -1.0, 0.0, 1.0]))[:3] for fr in W]), W


def hit_frame(c):
    return int(round(next(float(e["t"]) for e in c["events"] if e["name"] == "Hit") * 60))


def step_back(c):
    st = c["source"]["feet"]["Right Leg"]
    i = max(k for k, x in enumerate(st) if x.get("lift"))
    return i, float(st[i - 1]["t"]), float(st[i]["t"])


def failing(why):
    return sorted(" ".join(w.split(" ")[:2]) for w in why)


@pytest.mark.parametrize("setting", list(SETTINGS))
@pytest.mark.parametrize("footwork", PB.FOOTWORK)
def test_the_feet_land_home_and_the_body_comes_back_over_them(setting, footwork):
    c, _ = built("back", setting, footwork)
    g = gesture()
    for leg, tol in ((g["lead_leg"], 0.01), (g["rear_leg"], 0.06)):
        s, W = soles(c, leg)
        assert np.linalg.norm(s[-1][[0, 2]] - s[0][[0, 2]]) < tol, (leg, s[0], s[-1])
    t0, t1 = W[0]["Torso"][:3, 3], W[-1]["Torso"][:3, 3]
    off = float(np.linalg.norm((t1 - t0)[[0, 2]]))
    assert off < (TORSO_HOME_LOOSE if setting in EXTREMES else TORSO_HOME), off
    assert c["source"]["recovery"] == "back"


@pytest.mark.parametrize("setting", list(SETTINGS))
def test_the_step_back_lifts_after_the_held_finish_and_lands_before_the_end(setting):
    c, _ = built("back", setting)
    i, go, land = step_back(c)
    st = c["source"]["feet"]["Right Leg"]
    assert st[i]["lift"] == PB.RECOVER_LIFT and st[i]["at"] == st[0]["at"]
    hold = max(float(v[0]) for k, v in c["beats"].items() if k.startswith("zanshin"))
    assert go >= hold - 1e-3 and land - go >= PB.RECOVER_MIN_S
    assert float(c["times"][-1]) - land >= PB.RECOVER_SETTLE - 1e-3
    s, _ = soles(c, "Right Leg")
    f0, f1 = int(round(go * 60)), int(round(land * 60))
    assert float(s[f0:f1 + 1, 1].max() - s[0, 1]) > 0.1
    speed = np.r_[0.0, np.linalg.norm(np.diff(s, axis=0), axis=1)] * 60
    stop = f1 + next(k for k, v in enumerate(speed[f1:]) if v < 0.6)
    assert stop - f1 <= 3 and (speed[stop:] < 0.6).all(), speed[f1:]


@pytest.mark.parametrize("setting", ("neutral", "auto_best", "sample_8", "fast_aggressive"))
@pytest.mark.parametrize("footwork", PB.FOOTWORK)
def test_the_step_back_adds_no_gate_failure(setting, footwork):
    c, b = built("back", setting, footwork)
    a, ba = built("none", setting, footwork)
    assert sorted(x["fault"] for x in OF.faults(c)) == sorted(x["fault"] for x in OF.faults(a))
    assert failing(PB.vocab_check(c)[0]) == failing(PB.vocab_check(a)[0])
    assert FM.stale(c) == [] and FM.stale(a) == []
    if setting in ("neutral", "auto_best"):
        assert OF.faults(c) == [] and PB.vocab_check(c)[0] == []
    _, why_a, _ = PC.gate(a, katana(), ba, "technique")
    _, why, warn = PC.gate(c, katana(), b, "technique")
    assert failing(why) == failing(why_a)
    assert not any(w.startswith("recovery:") for w in warn)


@pytest.mark.parametrize("setting", ("neutral", "sample_8", "loose_calm"))
def test_the_cut_is_left_as_it_was(setting):
    a, _ = built("none", setting)
    b, _ = built("back", setting)
    assert a["events"] == b["events"]
    assert a["source"]["feet"]["Right Leg"][2] == b["source"]["feet"]["Right Leg"][2]
    _, go, _ = step_back(b)
    upto = min(int(round(go * 60)) - 6, hit_frame(a) + 8)
    for j in a["joints"]:
        fa = np.array(a["joints"][j]["frames"], float)[:upto]
        fb = np.array(b["joints"][j]["frames"], float)[:upto]
        assert np.abs(fa - fb).max() < CUT_SAME, j
    assert np.abs(np.array(a["sword"]["tip"])[:upto] - np.array(b["sword"]["tip"])[:upto]).max() < CUT_SAME


def test_the_step_back_is_never_taken_for_the_step_that_lands_with_the_cut():
    a, _ = built("none", "plain", tweak="short_hold")
    b, _ = built("back", "plain", tweak="short_hold")
    sa, sb = a["source"]["feet"]["Right Leg"], b["source"]["feet"]["Right Leg"]
    h = hit_frame(b) / 60
    _, go, land = step_back(b)
    assert abs(land - PB.RECOVER_S - go) < 1e-3 and abs(land - h) < abs(float(sa[2]["t"]) - h)
    assert sa[2] == sb[2]
    assert go > h and land > go


def test_the_step_back_never_moves_the_guard():
    a, _ = built("none", tweak="early_return")
    b, _ = built("back", tweak="early_return")
    assert a["source"]["feet"]["Right Leg"][0] == b["source"]["feet"]["Right Leg"][0]
    sa, _ = soles(a, "Right Leg")
    sb, _ = soles(b, "Right Leg")
    assert np.linalg.norm(sa[0] - sb[0]) < 1e-6


def test_no_key_builds_as_designed_and_is_flagged_undecided():
    a, _ = built("none")
    u, bu = built(None)
    for j in a["joints"]:
        assert np.allclose(a["joints"][j]["frames"], u["joints"][j]["frames"]), j
    assert a["source"]["recovery"] == "none" and u["source"]["recovery"] == "undecided"
    _, _, warn = PC.gate(u, katana(), bu, "technique")
    assert any(w.startswith("recovery:") for w in warn), warn
    s, _ = soles(u, "Right Leg")
    assert np.linalg.norm(s[-1][[0, 2]] - s[0][[0, 2]]) > 0.5


def test_a_step_back_with_no_room_is_flagged_not_silent():
    c, b = built("back", tweak="no_room")
    assert c["source"]["recovery"] == "back: no room"
    assert not any(x.get("recover") for x in c["source"]["feet"]["Right Leg"])
    _, _, warn = PC.gate(c, katana(), b, "technique")
    assert any(w.startswith("recovery:") and "no room" in w for w in warn), warn


def test_an_unknown_recovery_is_refused():
    with pytest.raises(ValueError, match="recovery"):
        PB.effort(gesture("hop"), N0)


def test_the_plan_says_why_it_leaves_a_move_alone():
    g = gesture()
    beats, feet, end, _ = PB.effort(gesture("none"), N0)
    assert PB.recovery_plan(g, beats, feet, end)[1] == ""
    assert [b.get("phase") for b in beats[-2:]] == ["rest", "rest"]
    assert PB.recovery_plan(g, beats[:-2], feet, end) == (None, "no return")
    home = copy.deepcopy(feet)
    home["Right Leg"][-1]["at"] = list(home["Right Leg"][0]["at"])
    assert PB.recovery_plan(g, beats, home, end) == (None, "home")
    own = copy.deepcopy(feet)
    away = [own["Right Leg"][0]["at"][0], own["Right Leg"][0]["at"][1] - 0.5]
    own["Right Leg"].append({"t": round(end - 0.05, 4), "at": away, "lift": 0.2})
    assert PB.recovery_plan(g, beats, own, end) == (None, "own step")
    spin = copy.deepcopy(feet)
    spin["Right Leg"][1]["orbit"] = True
    assert PB.recovery_plan(g, beats, spin, end) == (None, "spin")
    go = next(b["t"] for b in reversed(beats) if b.get("phase") != "rest")
    assert PB.recovery_plan(g, beats, feet, go + PB.RECOVER_SETTLE + PB.RECOVER_MIN_S / 2) == (None, "no room")
