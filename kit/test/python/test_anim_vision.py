"""Unit tests for kit/anim/anim_vision.py (Multi-Modal Pro-R6 AI Animation Vision Engine)."""

from __future__ import annotations

import copy
import os
import sys

ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", "..", ".."))
sys.path.insert(0, os.path.join(ROOT, "kit", "anim"))

import anim_vision as AV  # noqa: E402
import clip as C  # noqa: E402
import r6_native_synth as RNS  # noqa: E402


def test_vision_scores_native_r6_high_and_flags_static_feet_and_wooden_timing(tmp_path):
    cleave = RNS.synthesize_native_r6("overhead_cleave", style="heavy", r6_backend="cpu", root=ROOT)["clip"]
    kick = RNS.synthesize_native_r6("spinning_kick", style="aggressive", r6_backend="cpu", root=ROOT)["clip"]
    boxing = RNS.synthesize_native_r6("boxing_combo", style="aggressive", r6_backend="cpu", root=ROOT)["clip"]

    for cl in (cleave, kick, boxing):
        rep = AV.score_clip(cl, root=ROOT)
        assert rep["schema"] == 2
        assert rep["gate"] == "PASS", f"{cl['name']} failed vision gate: {rep}"
        assert rep["overall"] >= 75.0
        assert rep["flags"] == []
        assert rep["r6_vocabulary"]["calibration_loaded"] is True
        assert rep["silhouette"]["peak_concavity"] >= 0.18
        assert rep["pose_craft"]["max_line_of_action_deg"] >= 12.0

    # Sabotage cleave into a static-foot arm-only wooden clip -> vision MUST catch & rank lower + emit repairs
    bad = copy.deepcopy(cleave)
    n = len(bad["times"])
    for leg in ("Right Leg", "Left Leg"):
        f0 = list(bad["joints"][leg]["frames"][0])
        bad["joints"][leg]["frames"] = [list(f0) for _ in range(n)]
    bad["joints"]["Torso"]["frames"] = [list(bad["joints"]["Torso"]["frames"][0]) for _ in range(n)]
    bad_rep = AV.score_clip(bad, root=ROOT)
    good_rep = AV.score_clip(cleave, root=ROOT)
    assert good_rep["overall"] > bad_rep["overall"] + 15.0
    assert "STATIC_FEET" in bad_rep["flags"] or "ARM_ONLY_SWING" in bad_rep["flags"]
    assert len(bad_rep["repairs"]) >= 1

    # Multi-modal compare_clips should pick good over sabotaged clip across axes
    cmp_res = AV.compare_clips(cleave, bad)
    assert cmp_res["winner"] == cleave["name"]
    assert cmp_res["overall_delta"] > 15.0
    assert cmp_res["axis_deltas"]["footwork"] > 20.0

    # Reference cross-alignment (without penalizing exaggeration)
    ref_res = AV.compare_to_reference(cleave, cleave)
    assert ref_res["score"] >= 95.0
    assert ref_res["energy_correlation"] >= 0.99

    sheet_out = str(tmp_path / "cleave_vision.png")
    AV.render_vision_sheet(cleave, good_rep, sheet_out)
    assert os.path.isfile(sheet_out) and os.path.getsize(sheet_out) > 15_000


def test_vision_catches_leg_self_clip_and_f0_velocity_spike():
    cleave = RNS.synthesize_native_r6("overhead_cleave", style="heavy", r6_backend="cpu", root=ROOT)["clip"]
    rig = C.load_rig("R6", root=ROOT)

    # Inject severe leg-on-leg cross clipping by sliding both legs onto the exact same X=0 centerline
    clipped = copy.deepcopy(cleave)
    for i in range(len(clipped["times"])):
        clipped["joints"]["Right Leg"]["frames"][i][4] = -0.55
        clipped["joints"]["Left Leg"]["frames"][i][4] = 0.55
    rep_clip = AV.score_clip(clipped, rig=rig, root=ROOT)
    assert any(f.startswith("LEG_SELF_CLIP") for f in rep_clip["flags"]), rep_clip["flags"]
    assert rep_clip["hygiene"]["leg_self_clip_depth"] > 0.12
    assert any(r["flag"] == "LEG_SELF_CLIP" for r in rep_clip["repairs"])

    # Inject a Frame-0 launch velocity discontinuity on sword tip
    spiky = copy.deepcopy(cleave)
    spiky["sword"]["tip"][1] = [spiky["sword"]["tip"][0][0] + 2.0, spiky["sword"]["tip"][0][1], spiky["sword"]["tip"][0][2]]
    rep_spike = AV.score_clip(spiky, rig=rig, root=ROOT)
    assert any(f.startswith("F0_VELOCITY_SPIKE") for f in rep_spike["flags"]), rep_spike["flags"]
    assert any(r["flag"] == "F0_VELOCITY_SPIKE" for r in rep_spike["repairs"])


def test_all_10_native_r6_archetypes_pass_vision_and_metrics():
    rig = C.load_rig("R6", root=ROOT)
    for arch in (
        "overhead_cleave",
        "spinning_kick",
        "boxing_combo",
        "diagonal_kesa",
        "horizontal_sweep",
        "rising_slash",
        "thrust_lunge",
        "parry_counter",
        "uppercut",
        "dodge_dash",
    ):
        style = "heavy" if arch == "overhead_cleave" else "aggressive"
        cl = RNS.synthesize_native_r6(arch, style=style, r6_backend="cpu", root=ROOT)["clip"]
        m = C.metrics(cl, rig)
        v = AV.score_clip(cl, rig=rig, root=ROOT)
        assert m["problems"] == [], f"{arch} clip.metrics failed: {m['problems']}"
        assert v["gate"] == "PASS", f"{arch} vision failed: {v['flags']} ({v['overall']})"


def test_vision_windup_spike_in_place_loco_and_cli_validation(tmp_path):
    rig = C.load_rig("R6", root=ROOT)
    # 1. Windup velocity spike faster than Hit must be flagged
    cleave = RNS.synthesize_native_r6("overhead_cleave", style="heavy", r6_backend="cpu", root=ROOT)["clip"]
    bad_w = copy.deepcopy(cleave)
    bad_w["sword"]["tip"][6] = [bad_w["sword"]["tip"][5][0] + 6.0, bad_w["sword"]["tip"][5][1], bad_w["sword"]["tip"][5][2]]
    rep_w = AV.score_clip(bad_w, rig=rig, root=ROOT)
    assert any(f.startswith("WINDUP_VELOCITY_SPIKE") for f in rep_w["flags"]), rep_w["flags"]

    # 2. Single-frame deep leg self-clip (> 0.18 st) must be flagged
    clip1 = copy.deepcopy(cleave)
    clip1["joints"]["Right Leg"]["frames"][0] = [0.0, 0.0, 0.0, 1.0, -0.5, 0.0, 0.0]
    clip1["joints"]["Left Leg"]["frames"][0] = [0.0, 0.0, 0.0, 1.0, 0.5, 0.0, 0.0]
    rep_c1 = AV.score_clip(clip1, rig=rig, root=ROOT)
    assert any(f.startswith("LEG_SELF_CLIP") for f in rep_c1["flags"]), rep_c1["flags"]

    # 3. In-place treadmill locomotion must NOT trigger false FOOT_SLIDE
    import motionbricks_bridge as MB  # noqa: PLC0415

    walk_seq = MB.synthesize_soma_inbetween({"kind": "walk", "duration": 0.80, "speed": 8.0}, fps=30)
    walk_cl = MB.soma_to_r6_controllers(walk_seq, name="walk_in_place", loop=True, in_place_speed=8.0, backend="cpu", root=ROOT)
    rep_walk = AV.score_clip(walk_cl, rig=rig, root=ROOT)
    assert not any(f.startswith("FOOT_SLIDE") for f in rep_walk["flags"]), rep_walk["flags"]

    # 4. CLI missing file / missing option value exits cleanly with code 2 (no IndexError)
    assert AV.main(["score", "--json", str(tmp_path / "x.json")]) == 2
    assert AV.main(["score", "a.json", "--sheet"]) == 2
