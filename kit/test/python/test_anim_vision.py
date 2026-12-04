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


def test_vision_category_routing_diagnostics_so3_and_dodgeroll_rejection():
    import json
    import pytest  # noqa: PLC0415

    rig = C.load_rig("R6", root=ROOT)
    fixture_path = os.path.join(ROOT, "kit", "test", "fixtures", "defective_DodgeRoll_baseline.clip.json")
    with open(fixture_path, encoding="utf-8") as fh:
        dodge_roll = json.load(fh)

    rep_acro = AV.score_clip(dodge_roll, rig=rig, root=ROOT, category="acrobatic", clip_name="DodgeRollBaseline")
    rep_alias = AV.score_clip(dodge_roll, rig=rig, root=ROOT, category="dodge_roll", clip_name="DodgeRollBaseline")
    assert rep_acro["category"] == "acrobatic"
    assert rep_alias["category"] == "acrobatic"
    assert rep_acro["overall"] == pytest.approx(rep_alias["overall"], abs=1e-4)
    assert rep_acro["gate"] == "FAIL"
    assert rep_acro["overall"] < 45.0

    # Check axes & diagnostics contract
    for ax in ("silhouette", "pose_craft", "r6_vocabulary", "dynamics", "footwork", "hygiene"):
        assert ax in rep_acro["axes"]
    diag = rep_acro["diagnostics"]
    for key in (
        "raw_hip_gap",
        "outward_hip_gap",
        "raw_arm_detach",
        "outward_arm_detach",
        "inward_tuck_ratio",
        "sole_coverage",
        "dead_tail_ratio",
        "leg_splay_deg",
        "inv_leg_splay_deg",
        "facing_drift_deg",
        "mid_roll_torso_y",
        "torso_so3_peak_deg_s",
    ):
        assert key in diag, f"diagnostics missing {key}"

    # SO(3) rate eliminates 3686 deg/s gimbal singularity
    assert diag["torso_so3_peak_deg_s"] < 800.0
    flag_heads = {f.split("(")[0] for f in rep_acro["flags"]}
    assert {"NO_GROUND_CONTACT", "FLOATING_RECOVERY", "HOVER_INVERSION", "FACING_DRIFT", "DEAD_TAIL", "SOCKET_DETACH"}.issubset(flag_heads)

    # Unknown category must raise ValueError
    with pytest.raises(ValueError):
        AV.score_clip(dodge_roll, rig=rig, root=ROOT, category="nonexistent_category")

    # Loved reference clips must not receive FAIL under aligned category rubrics
    import loved_lib as LL  # noqa: PLC0415

    if LL.available():
        for cid, cat in (
            ("s15259391918_6", "acrobatic"),
            ("s136548520660837_3", "locomotion"),
            ("s12510269939_2", "combat"),
            ("s80460719695191_1", "idle_emote"),
            ("s6830462326_10", "idle_emote"),
            ("s16334543300_81", "combat"),
        ):
            cl, _, _ = LL.loved_clip(cid)
            r = AV.score_clip(cl, rig=rig, root=ROOT, category=cat, clip_name=cid)
            assert r["gate"] != "FAIL", f"{cid} ({cat}) falsely failed: {r['flags']}"
            if cid in ("s15259391918_6", "s80460719695191_1", "s6830462326_10"):
                assert r["gate"] == "PASS", f"{cid} ({cat}) expected PASS: {r}"


def test_vision_aerial_flips_vs_floor_rolls_and_all_20_native_archetypes():
    import validate_r6 as VR  # noqa: PLC0415

    rig = C.load_rig("R6", root=ROOT)
    for arch in RNS.NATIVE_ARCHETYPES:
        cl = RNS.synthesize_native_r6(arch, r6_backend="cpu", root=ROOT)["clip"]
        v_rep = AV.score_clip(cl, rig=rig, root=ROOT)
        r_rep = VR.validate_clip(cl, rig=rig, root=ROOT)
        assert v_rep["gate"] != "FAIL", f"{arch} falsely failed anim_vision: {v_rep['flags']}"
        assert r_rep["pass"] is True, f"{arch} falsely failed validate_r6: {r_rep['problems']}"
        if arch in ("aerial_flip", "backflip", "dodge_roll", "parkour_roll", "dodge_dash", "hero_idle", "idle_emote", "combat_ready_idle", "emote_beckon"):
            assert v_rep["gate"] == "PASS", f"{arch} expected PASS: {v_rep['flags']} ({v_rep['overall']})"
        if arch in ("aerial_flip", "backflip"):
            assert not any(f.startswith(("HOVER_INVERSION", "UNTUCKED_ROLL")) for f in v_rep["flags"]), v_rep["flags"]


def test_vision_rejects_frozen_statue_and_one_frame_clips():
    rig = C.load_rig("R6", root=ROOT)
    rest_times = [round(i / 60.0, 6) for i in range(45)]
    rest_f = [0.0, 0.0, 0.0, 1.0, 0.0, 0.0, 0.0]
    rest_clip = {
        "schema": 1,
        "name": "FrozenRestIdle",
        "rig": "R6",
        "fps": 60,
        "duration": rest_times[-1],
        "loop": True,
        "priority": "Idle",
        "times": rest_times,
        "events": [],
        "joints": {j: {"frames": [list(rest_f) for _ in rest_times]} for j in ("Torso", "Head", "Right Arm", "Left Arm", "Right Leg", "Left Leg")},
    }
    rep_statue = AV.score_clip(rest_clip, rig=rig, root=ROOT, category="idle_emote")
    assert rep_statue["gate"] == "FAIL"
    assert rep_statue["overall"] < 54.0
    assert "FROZEN_POSE" in rep_statue["flags"]

    one_clip = copy.deepcopy(rest_clip)
    one_clip["times"] = [0.0]
    one_clip["duration"] = 0.0
    for j in one_clip["joints"]:
        one_clip["joints"][j]["frames"] = [list(rest_f)]
    rep_one = AV.score_clip(one_clip, rig=rig, root=ROOT, category="combat")
    assert rep_one["gate"] == "FAIL"
    assert rep_one["flags"] == ["TOO_SHORT"]


def test_vision_no_source_not_import_and_idle_sword_category_inference():
    import json  # noqa: PLC0415

    rig = C.load_rig("R6", root=ROOT)
    fixture_path = os.path.join(ROOT, "kit", "test", "fixtures", "defective_DodgeRoll_baseline.clip.json")
    with open(fixture_path, encoding="utf-8") as fh:
        base_no_src = json.load(fh)
    base_no_src.pop("source", None)
    rep_b = AV.score_clip(base_no_src, rig=rig, root=ROOT, category="acrobatic")
    assert rep_b["gate"] == "FAIL"
    assert not any("SOCKET_DETACH(0.00)" in f for f in rep_b["flags"]), rep_b["flags"]
    assert any(f.startswith("SOCKET_DETACH(0.9") for f in rep_b["flags"]), rep_b["flags"]

    # IdleSword with sword track must infer 'combat', never 'locomotion'
    times = [round(i / 60.0, 6) for i in range(45)]
    rest_f = [0.0, 0.0, 0.0, 1.0, 0.0, 0.0, 0.0]
    idle_sw = {
        "schema": 1,
        "name": "IdleSword",
        "rig": "R6",
        "fps": 60,
        "duration": times[-1],
        "loop": False,
        "priority": "Action",
        "times": times,
        "events": [],
        "joints": {j: {"frames": [list(rest_f) for _ in times]} for j in ("Torso", "Head", "Right Arm", "Left Arm", "Right Leg", "Left Leg")},
        "sword": {
            "length": 3.2,
            "grip": 0.4,
            "grip_path": [[1.5, 0.0, -0.5] for _ in times],
            "tip": [[1.5, 2.5, -1.5] for _ in times],
            "edge": [[0.0, 0.707, -0.707] for _ in times],
        },
    }
    assert AV.score_clip(idle_sw, rig=rig, root=ROOT)["category"] == "combat"


def test_vision_rejects_near_frozen_micro_twitch_and_malformed_sword():
    import loved_lib as LL  # noqa: PLC0415

    rig = C.load_rig("R6", root=ROOT)
    times = [round(i / 60.0, 6) for i in range(45)]
    rest_f = [0.0, 0.0, 0.0, 1.0, 0.0, 0.0, 0.0]

    def _rest_clip(name: str) -> dict:
        return {
            "schema": 1,
            "name": name,
            "rig": "R6",
            "fps": 60,
            "duration": times[-1],
            "loop": True,
            "priority": "Idle",
            "times": list(times),
            "events": [],
            "joints": {j: {"frames": [list(rest_f) for _ in times]} for j in ("Torso", "Head", "Right Arm", "Left Arm", "Right Leg", "Left Leg")},
        }

    # 1. Single-frame 1.2 deg Head yaw micro-twitch must still fail FROZEN_POSE
    nf_rot = _rest_clip("NearFrozen_1p2deg")
    nf_rot["joints"]["Head"]["frames"][22][:4] = [round(float(x), 6) for x in C.mat_quat(C.euler_mat([0.0, 1.2, 0.0]))]
    rep_nr = AV.score_clip(nf_rot, rig=rig, root=ROOT, category="idle_emote")
    assert rep_nr["gate"] == "FAIL" and "FROZEN_POSE" in rep_nr["flags"], rep_nr

    # 2. Single-frame 0.035 stud shift must still fail FROZEN_POSE
    nf_pos = _rest_clip("NearFrozen_0p035st")
    nf_pos["joints"]["Right Arm"]["frames"][22][5] = 0.035
    rep_np = AV.score_clip(nf_pos, rig=rig, root=ROOT, category="idle_emote")
    assert rep_np["gate"] == "FAIL" and "FROZEN_POSE" in rep_np["flags"], rep_np

    # 2b. Larger single-frame / sparse glitches on an otherwise frozen statue must still fail FROZEN_POSE
    nf_rot35 = _rest_clip("NearFrozen_3p5deg_1f")
    nf_rot35["joints"]["Head"]["frames"][22][:4] = [round(float(x), 6) for x in C.mat_quat(C.euler_mat([0.0, 3.5, 0.0]))]
    rep_nr35 = AV.score_clip(nf_rot35, rig=rig, root=ROOT, category="idle_emote")
    assert rep_nr35["gate"] == "FAIL" and "FROZEN_POSE" in rep_nr35["flags"], rep_nr35

    nf_pos15 = _rest_clip("NearFrozen_0p15st_1f")
    nf_pos15["joints"]["Right Arm"]["frames"][22][5] = 0.15
    rep_np15 = AV.score_clip(nf_pos15, rig=rig, root=ROOT, category="idle_emote")
    assert rep_np15["gate"] == "FAIL" and "FROZEN_POSE" in rep_np15["flags"], rep_np15

    times60 = [round(i / 60.0, 6) for i in range(60)]
    nf_5of60 = {
        "schema": 1,
        "name": "NearFrozen_3p5deg_5of60",
        "rig": "R6",
        "fps": 60,
        "duration": times60[-1],
        "loop": True,
        "priority": "Idle",
        "times": times60,
        "events": [],
        "joints": {j: {"frames": [list(rest_f) for _ in times60]} for j in ("Torso", "Head", "Right Arm", "Left Arm", "Right Leg", "Left Leg")},
    }
    for idx in (28, 29, 30):
        nf_5of60["joints"]["Head"]["frames"][idx][:4] = [round(float(x), 6) for x in C.mat_quat(C.euler_mat([0.0, 3.5, 0.0]))]
    rep_5of60 = AV.score_clip(nf_5of60, rig=rig, root=ROOT, category="idle_emote")
    assert rep_5of60["gate"] == "FAIL" and "FROZEN_POSE" in rep_5of60["flags"], rep_5of60

    # 3. Genuine subtle continuous breathing idles must continue to PASS
    if LL.available():
        for cid in ("s80460719695191_1", "s13862181489_6"):
            cl, _, _ = LL.loved_clip(cid)
            rep_ok = AV.score_clip(cl, rig=rig, root=ROOT, category="idle_emote", clip_name=cid)
            assert rep_ok["gate"] == "PASS", (cid, rep_ok)
            assert "FROZEN_POSE" not in rep_ok["flags"], (cid, rep_ok["flags"])

    # 4. Partial/malformed sword tracks (missing grip_path or None entries) must not raise TypeError/ValueError/AxisError
    for sw_payload in (
        {"tip": [[0.0, 0.0, -4.0] for _ in range(30)]},
        {"tip": [[0.0, 0.0, -4.0] for _ in range(30)], "grip_path": [None] * 30},
        {"tip": [None] * 30, "grip_path": [[0.0, 0.0, 0.0] for _ in range(30)]},
    ):
        malformed_sw = _rest_clip("MalformedSword")
        malformed_sw["times"] = times[:30]
        malformed_sw["duration"] = times[29]
        for j in malformed_sw["joints"]:
            malformed_sw["joints"][j]["frames"] = malformed_sw["joints"][j]["frames"][:30]
        malformed_sw["sword"] = sw_payload
        rep_sw = AV.score_clip(malformed_sw, rig=rig, root=ROOT, category="combat")
        assert rep_sw["schema"] == 2
        assert isinstance(rep_sw["overall"], float)


def test_vision_rejects_disguised_hover_roll_with_pre_hop():
    import math  # noqa: PLC0415
    import validate_r6 as VR  # noqa: PLC0415

    rig = C.load_rig("R6", root=ROOT)
    base_roll = RNS.synthesize_native_r6("dodge_roll", r6_backend="cpu", root=ROOT)["clip"]
    n = len(base_roll["times"])

    for name, hop_y in (("CombatEvade", 0.80), ("Frontflip", 0.25)):
        disguised = copy.deepcopy(base_roll)
        disguised["name"] = name
        disguised["source"] = {"kind": "hymotion", "archetype": name}
        for i in range(n):
            ty = disguised["joints"]["Torso"]["frames"][i][5]
            if 4 <= i <= 12:
                ty = hop_y * math.sin(math.pi * (i - 4) / 8.0)
            elif 13 <= i <= n - 12:
                ty = max(ty, -0.742)
            disguised["joints"]["Torso"]["frames"][i][5] = round(ty, 4)
        av = AV.score_clip(disguised, rig=rig, root=ROOT, category="acrobatic")
        vr = VR.validate_clip(disguised, rig=rig, root=ROOT, category="acrobatic")
        assert av["gate"] == "FAIL" and any(f.startswith("HOVER_INVERSION") for f in av["flags"]), (name, av)
        assert vr["pass"] is False and any("hover_inversion" in p for p in vr["problems"]), (name, vr)

    # Aerial flip with 'parkour_backflip' or 'Backflip_Controller' name must NOT be misclassified as floor roll
    for flip_name in ("parkour_backflip", "Backflip_Controller"):
        pk_flip = copy.deepcopy(RNS.synthesize_native_r6("backflip", r6_backend="cpu", root=ROOT)["clip"])
        pk_flip["name"] = flip_name
        pk_flip["source"] = {"kind": "r6_native", "archetype": flip_name}
        av_pk = AV.score_clip(pk_flip, rig=rig, root=ROOT, category="acrobatic")
        vr_pk = VR.validate_clip(pk_flip, rig=rig, root=ROOT, category="acrobatic")
        assert av_pk["gate"] == "PASS" and av_pk["flags"] == [], (flip_name, av_pk)
        assert vr_pk["pass"] is True and vr_pk["problems"] == [], (flip_name, vr_pk)

    # Low-hovering inversion (mid_ty ~ +0.05 st) disguised as Frontflip must FAIL HOVER_INVERSION / hover_inversion
    hover_flip = copy.deepcopy(RNS.synthesize_native_r6("aerial_flip", r6_backend="cpu", root=ROOT)["clip"])
    hover_flip["name"] = "Frontflip"
    hover_flip["source"] = {"kind": "hymotion", "archetype": "Frontflip"}
    for fr in hover_flip["joints"]["Torso"]["frames"]:
        if C.quat_mat(fr[:4])[1, 1] < 0.0:
            fr[5] = 0.047
        else:
            fr[5] = min(fr[5], 0.25)
    av_hf = AV.score_clip(hover_flip, rig=rig, root=ROOT, category="acrobatic")
    vr_hf = VR.validate_clip(hover_flip, rig=rig, root=ROOT, category="acrobatic")
    assert av_hf["gate"] == "FAIL" and any(f.startswith("HOVER_INVERSION") for f in av_hf["flags"]), av_hf
    assert vr_hf["pass"] is False and any("hover_inversion" in p for p in vr_hf["problems"]), vr_hf
