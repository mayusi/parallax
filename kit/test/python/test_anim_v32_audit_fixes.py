"""Regression tests covering all v3.2 R6 pipeline audit fixes."""

from __future__ import annotations

import copy
import os
import sys

ROOT_DIR = os.path.abspath(os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "..", ".."))
ANIM_DIR = os.path.join(ROOT_DIR, "kit", "anim")
if ANIM_DIR not in sys.path:
    sys.path.insert(0, ANIM_DIR)

import action_director as AD  # noqa: E402
import in_hand as IH  # noqa: E402
import loco_pack as LP  # noqa: E402
import stylize_r6 as SR  # noqa: E402
import validate_r6 as VR  # noqa: E402


def test_left_vs_right_handed_and_footwork_distinct():
    res_l = AD.direct_move("left-handed overhead cleave with no step", rig="R6", r6_backend="cpu", root=ROOT_DIR)
    res_r = AD.direct_move("right-handed overhead cleave with a forward step", rig="R6", r6_backend="cpu", root=ROOT_DIR)

    assert res_l["intent"]["handedness"] == "left"
    assert res_l["intent"]["footwork"] == "no_step"
    assert res_r["intent"]["handedness"] == "right"
    assert res_r["intent"]["footwork"] == "step_forward"

    c_l, c_r = res_l["clip"], res_r["clip"]
    assert c_l["joints"] != c_r["joints"]
    assert c_l["sword"]["tip"] != c_r["sword"]["tip"]
    assert IH.hands_of(c_l) != ""
    assert VR.validate_clip(c_l, root=ROOT_DIR)["pass"], VR.validate_clip(c_l, root=ROOT_DIR)["problems"]
    assert VR.validate_clip(c_r, root=ROOT_DIR)["pass"], VR.validate_clip(c_r, root=ROOT_DIR)["problems"]

    # Footwork contrast: no_step keeps Left Leg sole stationary in Z vs step_forward stepping > 0.45 st
    sole = AD.np.array([0.0, -1.0, 0.0, 1.0])
    wl = AD.C.world_frames(c_l, AD.C.load_rig("r6", ROOT_DIR))
    wr = AD.C.world_frames(c_r, AD.C.load_rig("r6", ROOT_DIR))
    lz_no = [float((f["Left Leg"] @ sole)[2]) for f in wl]
    lz_step = [float((f["Left Leg"] @ sole)[2]) for f in wr]
    span_no_step = max(lz_no) - min(lz_no)
    span_step = max(lz_step) - min(lz_step)
    assert span_step > span_no_step + 0.35


def test_keyword_precedence_and_sequence_parry_then_thrust():
    kick_intent = AD.parse_intent("double spinning kick combo")
    assert kick_intent["archetype"] == "roundhouse_kick"
    kick_res = AD.direct_move(kick_intent, rig="R6", r6_backend="cpu", root=ROOT_DIR)
    assert kick_res["status"] == "pass"
    assert any(e.get("name") == "Hit" and e.get("by") == "Right Leg" for e in kick_res["clip"]["events"])

    seq_res = AD.direct_move("parry then thrust", rig="R6", r6_backend="cpu", root=ROOT_DIR)
    thrust_res = AD.direct_move("thrust", rig="R6", r6_backend="cpu", root=ROOT_DIR)
    assert seq_res["intent"]["sequence"] == ["parry_counter", "thrust_lunge"]
    hits_seq = [e for e in seq_res["clip"]["events"] if e.get("name") == "Hit"]
    assert len(hits_seq) >= 2
    assert seq_res["clip"]["duration"] > thrust_res["clip"]["duration"] + 0.35


def test_dodge_left_vs_right_emits_distinct_root_travel():
    d_left = AD.direct_move("dodge left", rig="R6", r6_backend="cpu", root=ROOT_DIR)
    d_right = AD.direct_move("dodge right", rig="R6", r6_backend="cpu", root=ROOT_DIR)

    assert d_left["intent"]["direction"] == "left"
    assert d_right["intent"]["direction"] == "right"

    cl, cr = d_left["clip"], d_right["clip"]
    assert isinstance(cl.get("root"), list) and len(cl["root"]) == len(cl["times"])
    assert isinstance(cr.get("root"), list) and len(cr["root"]) == len(cr["times"])
    assert cl["root"][-1][4] < -1.5
    assert cr["root"][-1][4] > 1.5
    assert VR.validate_clip(cl, root=ROOT_DIR)["pass"]
    assert VR.validate_clip(cr, root=ROOT_DIR)["pass"]


def test_unsupported_prompt_surfaces_explicit_failure():
    bad = AD.direct_move("backward crawl idle", rig="R6", r6_backend="cpu", root=ROOT_DIR)
    assert bad["intent"]["unsupported"]
    assert bad["status"] == "fail"
    assert any("intent:unsupported" in p for p in bad["report"]["problems"])


def test_stylize_r6_keeps_weapon_in_hand():
    cleave = AD.direct_move("heavy overhead greatsword cleave", rig="R6", r6_backend="cpu", root=ROOT_DIR)["clip"]
    styled = SR.stylize_clip(cleave, preset="action", rig="R6", root=ROOT_DIR)
    ih = IH.read(styled)
    assert ih["weapon"] is True
    assert ih["worst"] <= 0.12, f"weapon drifted after stylize_r6: {ih['worst']}"


def test_direct_move_failed_single_iter_does_not_leak_unsolved_spec():
    intent = AD.parse_intent("aggressive katana diagonal kesa")
    sabotaged = AD.build_pose_spec(intent)
    for k in sabotaged["keys"]:
        k["body"]["turn"] = 0.0
        k["body"]["pos"][1] = 0.0
    snap = copy.deepcopy(sabotaged)

    res = AD.direct_move(intent, pose_spec_override=sabotaged, rig="R6", r6_backend="cpu", max_iters=1, root=ROOT_DIR)
    assert res["status"] == "fail"
    assert res["fixes_applied"] == []
    assert res["pose_spec"] == snap


def test_loco_pack_walk_and_run_use_r6_native_with_real_contacts():
    for name in ("walk", "run"):
        clip = LP.generate_loco_clip(name, rig="R6", r6_backend="cpu", root=ROOT_DIR)
        assert clip["source"]["generator"] == "r6_loco_synth.py"
        rep = VR.validate_clip(clip, root=ROOT_DIR)
        assert rep["pass"], f"{name} failed validate_r6: {rep['problems']}"
        assert rep["hip_gap_studs"]["outward"] <= 0.35
        assert rep["hip_gap_studs"]["max"] <= 0.55
        assert rep["sole_coverage"]["Left Leg"]["contact_frames"] >= 3
        assert rep["sole_coverage"]["Right Leg"]["contact_frames"] >= 3
        assert rep["sole_coverage"]["Left Leg"]["foot_phase_air_mismatches"] == 0
        assert rep["sole_coverage"]["Right Leg"]["foot_phase_air_mismatches"] == 0


def test_validate_r6_catches_silent_failure_modes():
    kick = AD.direct_move("spinning roundhouse kick", rig="R6", r6_backend="cpu", root=ROOT_DIR)["clip"]
    assert VR.validate_clip(kick, root=ROOT_DIR)["pass"]

    bad_hit = copy.deepcopy(kick)
    for ev in bad_hit["events"]:
        if ev.get("name") == "Hit":
            ev.pop("by", None)
    rep_hit = VR.validate_clip(bad_hit, root=ROOT_DIR)
    assert not rep_hit["pass"] and any("missing 'by'" in p for p in rep_hit["problems"])

    cleave = AD.direct_move("heavy overhead greatsword cleave", rig="R6", r6_backend="cpu", root=ROOT_DIR)["clip"]
    bad_wep = copy.deepcopy(cleave)
    bad_wep["sword"]["grip_path"] = [[p[0] + 1.2, p[1], p[2]] for p in bad_wep["sword"]["grip_path"]]
    rep_wep = VR.validate_clip(bad_wep, root=ROOT_DIR)
    assert not rep_wep["pass"] and any("in_hand:" in p for p in rep_wep["problems"])

    dodge = AD.direct_move("dodge left", rig="R6", r6_backend="cpu", root=ROOT_DIR)["clip"]
    dodge.pop("root", None)
    rep_root = VR.validate_clip(dodge, root=ROOT_DIR)
    assert not rep_root["pass"] and any("missing clip['root']" in p for p in rep_root["problems"])
