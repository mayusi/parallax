"""test_anim_gate_alignment.py — M1 gate alignment & regression suite.

Verifies:
1. Defective baseline DodgeRoll fixture SHA-256 and rejection across anim_vision, validate_r6,
   proc_dossier (dodgeroll.json), and pipeline_guard (--strict).
2. Reference loved_lib clips (ParkourRoll s15259391918_6, Run3, SwordSlash1, PunchIdle,
   FlossEmote, AerialKick) align without false FAILs.
3. motion_critic handles 8-9 frame clips without ValueError, owner_faults avoids pitch-flip
   gimbal-lock false 'legs twist', silhouette_gate handles inverted frames safely, and
   proc_gates maps acrobatic/idle_emote categories cleanly.
4. Broad loved_lib sweep across all 5 categories confirms 0 crashes, 0 flip-gimbal false
   'legs twist', >=95% owner_judge.artifacts <= 0.35, and category-aligned gate behavior.
"""

from __future__ import annotations

import copy
import hashlib
import json
import os
import sys
from pathlib import Path

import pytest

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.abspath(os.path.join(HERE, "..", "..", ".."))
ANIM_DIR = os.path.join(ROOT, "kit", "anim")
if ANIM_DIR not in sys.path:
    sys.path.insert(0, ANIM_DIR)
if HERE not in sys.path:
    sys.path.insert(0, HERE)

import anim_vision as AV  # noqa: E402
import clip as C  # noqa: E402
import e2e_helpers as H  # noqa: E402
import loved_lib as LL  # noqa: E402
import motion_critic as MC  # noqa: E402
import owner_faults as OF  # noqa: E402
import owner_judge as OJ  # noqa: E402
import pipeline_guard as PG  # noqa: E402
import proc_dossier as PD  # noqa: E402
import proc_gates as PRG  # noqa: E402
import r6_loco_synth as RLS  # noqa: E402
import r6_native_synth as RNS  # noqa: E402
import silhouette_gate as SG  # noqa: E402
import validate_r6 as VR  # noqa: E402

BASELINE_CLIP_PATH = os.path.join(ROOT, "kit", "test", "fixtures", "defective_DodgeRoll_baseline.clip.json")
BASELINE_MAKE_PATH = os.path.join(ROOT, "kit", "test", "fixtures", "defective_DodgeRoll_baseline.make.json")
BASELINE_VISION_PATH = os.path.join(ROOT, "kit", "test", "fixtures", "defective_DodgeRoll_baseline.vision.json")

BASELINE_CLIP_SHA = "6ae0f3ea04cfac719c7522413252265fc8ccf4122a20e88d9d05257d8a02508a"
BASELINE_MAKE_SHA = "3c53e1788755b175ebc081d171632a101582f1fe8946c8936bcab6de7f91009e"
BASELINE_VISION_SHA = "94065c62cbcd8a34512f1f14c3629c5fe1a71074b51d91a5444d2995f6d15bac"


def _sha256(path: str) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as fh:
        while chunk := fh.read(65536):
            h.update(chunk)
    return h.hexdigest()


def test_baseline_dodgeroll_fixtures_match_sha256_and_fail_all_gates(tmp_path: Path) -> None:
    assert os.path.isfile(BASELINE_CLIP_PATH)
    assert os.path.isfile(BASELINE_MAKE_PATH)
    assert os.path.isfile(BASELINE_VISION_PATH)
    assert _sha256(BASELINE_CLIP_PATH) == BASELINE_CLIP_SHA
    assert _sha256(BASELINE_MAKE_PATH) == BASELINE_MAKE_SHA
    assert _sha256(BASELINE_VISION_PATH) == BASELINE_VISION_SHA

    clip = C.load_clip(BASELINE_CLIP_PATH)
    rig = C.load_rig("R6", root=ROOT)

    # 1. anim_vision must FAIL (< 45)
    v_rep = AV.score_clip(clip, rig=rig, root=ROOT, category="acrobatic", clip_name="DodgeRollBaseline")
    assert v_rep["gate"] == "FAIL"
    assert v_rep["overall"] < 45.0
    flag_heads = {f.split("(")[0] for f in v_rep["flags"]}
    assert {"NO_GROUND_CONTACT", "FLOATING_RECOVERY", "HOVER_INVERSION", "FACING_DRIFT", "DEAD_TAIL", "SOCKET_DETACH"}.issubset(flag_heads)

    # 2. validate_r6 must FAIL
    r_rep = VR.validate_clip(clip, rig=rig, root=ROOT, category="acrobatic")
    assert r_rep["pass"] is False
    assert any("hip_gap" in p for p in r_rep["problems"])
    assert any("sole_coverage" in p for p in r_rep["problems"])
    assert any("facing_drift" in p for p in r_rep["problems"])

    # 3. proc_dossier dodgeroll.json must FAIL
    dos = PD.require("dodgeroll")
    d_rep = PD.check(clip, dos)
    assert d_rep["pass"] is False
    assert d_rep["checks"]["sole_entry_contact"]["pass"] is False
    assert d_rep["checks"]["sole_exit_contact"]["pass"] is False
    assert d_rep["checks"]["facing_entry"]["pass"] is False
    assert d_rep["checks"]["no_dead_tail"]["pass"] is False
    assert d_rep["checks"]["upright_hip_socket"]["pass"] is False

    # 4. pipeline_guard --strict must FAIL even with stale baseline make ledger
    b_dir = tmp_path / "build" / "animations"
    m_dir = tmp_path / ".verify" / "make"
    b_dir.mkdir(parents=True)
    m_dir.mkdir(parents=True)
    clip_copy = b_dir / "DodgeRoll.clip.json"
    clip_copy.write_text(Path(BASELINE_CLIP_PATH).read_text(encoding="utf-8"), encoding="utf-8")
    H.write_dummy_visual_artifacts(b_dir, "DodgeRoll")
    make_copy = m_dir / "DodgeRoll.json"
    make_copy.write_text(Path(BASELINE_MAKE_PATH).read_text(encoding="utf-8"), encoding="utf-8")

    g_rep = PG.check_provenance("DodgeRoll", strict=True, root=str(tmp_path))
    assert g_rep["status"] == "fail"
    assert any("anim_vision" in f for f in g_rep["failures"])


def test_loved_parkour_roll_and_named_refs_pass_aligned_gates() -> None:
    if not LL.available():
        pytest.skip("loved_lib dataset not available")
    rig = C.load_rig("R6", root=ROOT)

    # Parkour Roll passes anim_vision, validate_r6, and dodgeroll dossier
    roll, _, _ = LL.loved_clip("s15259391918_6")
    assert AV.score_clip(roll, rig=rig, root=ROOT, category="acrobatic", clip_name="s15259391918_6")["gate"] == "PASS"
    assert VR.validate_clip(roll, rig=rig, root=ROOT, category="acrobatic")["pass"] is True
    dos = PD.require("dodgeroll")
    d_rep = PD.check(roll, dos)
    assert d_rep["pass"] is True, d_rep["checks"]

    # Named references across all categories do not get FAIL and pass validate_r6
    refs = [
        ("s136548520660837_3", "locomotion"),
        ("s12510269939_2", "combat"),
        ("s80460719695191_1", "idle_emote"),
        ("s6830462326_10", "idle_emote"),
        ("s16334543300_81", "combat"),
    ]
    for cid, cat in refs:
        cl, _, _ = LL.loved_clip(cid)
        v_rep = AV.score_clip(cl, rig=rig, root=ROOT, category=cat, clip_name=cid)
        r_rep = VR.validate_clip(cl, rig=rig, root=ROOT, category=cat)
        assert v_rep["gate"] != "FAIL", f"{cid} ({cat}) failed anim_vision: {v_rep['flags']}"
        assert r_rep["pass"] is True, f"{cid} ({cat}) failed validate_r6: {r_rep['problems']}"


def test_motion_critic_short_clips_no_crash_and_owner_faults_flip_safe() -> None:
    if not LL.available():
        pytest.skip("loved_lib dataset not available")
    rig = C.load_rig("R6", root=ROOT)

    # 8-9 frame clips previously raised ValueError in np.convolve(..., mode='same')
    for cid in ("s125909948357929_1", "s8199431593_12", "s70937916157058_4"):
        cl, _, _ = LL.loved_clip(cid)
        sc = MC.score(cl, rig)
        assert 0.0 <= sc <= 1.0

    # Pitch-inverted flip must not trigger gimbal-lock false 'legs twist'
    flip, _, _ = LL.loved_clip("s15008746676_4")
    fs = OF.faults(flip)
    assert not any(f["fault"] == "legs twist" for f in fs), fs

    # silhouette_gate handles inverted frames safely if combat event present
    flip_c = copy.deepcopy(flip)
    flip_c["events"] = [{"name": "Hit", "t": 0.2, "by": "Right Leg"}]
    sg_rep = SG.check_clip(flip_c, rig="R6")
    assert sg_rep["schema"] == 1


def test_proc_gates_category_mapping_and_statue_translation(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(PRG, "BANK", "__skip_bank_for_unit_test__")
    if LL.available():
        kick, _, _ = LL.loved_clip("s16334543300_81")
        res_acro = PRG.check(kick, category="acrobatic")
        assert res_acro["jitter"]["pass"] is True, res_acro["jitter"]

        idle, _, _ = LL.loved_clip("s80460719695191_1")
        res_idle = PRG.check(idle, category="idle_emote")
        assert res_idle["statue"]["pass"] is True, res_idle["statue"]

    rest = H.make_rest_r6_clip(n_frames=40)
    res_rest = PRG.check(rest, category="idle_emote")
    assert res_rest["statue"]["pass"] is False


def test_pipeline_guard_strict_category_enforcement_and_artifacts(tmp_path: Path) -> None:
    for cat in ("locomotion", "acrobatic", "idle_emote", "combat"):
        name = f"GuardCat_{cat}"
        clip = RLS.synthesize_locomotion("walk", name=name) if cat == "locomotion" else RNS.synthesize_native_r6("overhead_cleave", name=name, r6_backend="cpu")["clip"]
        clip_path = tmp_path / "build" / "animations" / f"{name}.clip.json"
        H.write_clip_json(clip, clip_path)
        H.write_dummy_visual_artifacts(tmp_path / "build" / "animations", name)

        rec = H.make_valid_make_record(
            name,
            clip_path,
            category=cat,
            vision_overall=40.0,
            vision_gate="FAIL",
            vision_flags=["NO_GROUND_CONTACT"],
            root=tmp_path,
        )
        m_path = tmp_path / ".verify" / "make" / f"{name}.json"
        m_path.parent.mkdir(parents=True, exist_ok=True)
        m_path.write_text(json.dumps(rec, indent=1), encoding="utf-8")
        rep = PG.check_provenance(name, strict=True, root=str(tmp_path))
        assert rep["status"] == "fail"

    # Missing visual_review artifacts on disk under build/animations/ must fail strict guard
    ok_name = "GuardMissingPng"
    ok_clip = RNS.synthesize_native_r6("overhead_cleave", name=ok_name, r6_backend="cpu")["clip"]
    ok_path = tmp_path / "build" / "animations" / f"{ok_name}.clip.json"
    H.write_clip_json(ok_clip, ok_path)
    ok_rec = H.make_valid_make_record(ok_name, ok_path, category="combat", root=tmp_path)
    ok_m = tmp_path / ".verify" / "make" / f"{ok_name}.json"
    ok_m.write_text(json.dumps(ok_rec, indent=1), encoding="utf-8")
    rep_no_png = PG.check_provenance(ok_name, strict=True, root=str(tmp_path))
    assert rep_no_png["status"] == "fail"
    assert any("missing visual_review artifacts" in f for f in rep_no_png["failures"])


def test_loved_lib_broad_355_sweep_stability_and_calibration(monkeypatch: pytest.MonkeyPatch) -> None:
    if not LL.available():
        pytest.skip("loved_lib dataset not available")
    monkeypatch.setattr(PRG, "BANK", "__skip_bank_for_sweep__")
    rig = C.load_rig("R6", root=ROOT)
    oj_model = OJ.load(os.path.join(ROOT, OJ.MODEL))

    love_labels = [lb for lb in LL.labels() if lb.get("owner_verdict") == "love"]
    assert len(love_labels) >= 350

    oj_art_ok = 0
    mc_crashes = []
    of_flip_twists = []
    pg_cat_map = {"combat": "combat", "locomotion": "locomotion", "idle": "idle_emote", "dance_emote": "idle_emote", "other": "combat"}
    av_cat_map = {"combat": "combat", "locomotion": "locomotion", "idle": "idle_emote", "dance_emote": "idle_emote", "other": None}
    sampled_by_grp: dict[str, list[tuple[str, str | None, str]]] = {g: [] for g in pg_cat_map}

    for lb in love_labels:
        cid = lb["id"]
        grp = lb.get("group") or "other"
        cl, _, _ = LL.loved_clip(cid)
        try:
            sc = MC.score(cl, rig)
            assert 0.0 <= sc <= 1.0
        except Exception as exc:
            mc_crashes.append((cid, repr(exc)))
        cost, _ = OJ.artifacts(cl, model=oj_model)
        if cost <= 0.35:
            oj_art_ok += 1
        # Check inverted pitch flips without full upright yaw spin for false gimbal-lock legs twist
        t_frames = cl["joints"]["Torso"]["frames"]
        min_up_y = min(float(C.quat_mat(fr[:4])[1, 1]) for fr in t_frames)
        if min_up_y < 0.25:
            m_of = OF.measure(cl)
            if float(m_of.get("spin_turns") or 0.0) < 1.0 and any(f["fault"] == "legs twist" for f in OF.faults(cl, m_of)):
                of_flip_twists.append(cid)
        if len(sampled_by_grp.get(grp, [])) < 8:
            sampled_by_grp.setdefault(grp, []).append((cid, av_cat_map.get(grp), pg_cat_map.get(grp, "combat")))

    assert mc_crashes == [], f"motion_critic crashed on loved clips: {mc_crashes}"
    assert of_flip_twists == [], f"owner_faults falsely flagged legs twist on pitch flips: {of_flip_twists}"
    assert oj_art_ok / float(len(love_labels)) >= 0.95

    # Stratified anim_vision & proc_gates check across all 5 loved_lib categories
    non_fail = 0
    total_sampled = 0
    by_grp_ok: dict[str, list[bool]] = {}
    for grp, items in sampled_by_grp.items():
        for cid, av_cat, pg_cat in items:
            cl, _, _ = LL.loved_clip(cid)
            PRG.check(cl, category=pg_cat)
            rep = AV.score_clip(cl, rig=rig, root=ROOT, category=av_cat, clip_name=cid)
            ok = rep["gate"] != "FAIL"
            total_sampled += 1
            if ok:
                non_fail += 1
            by_grp_ok.setdefault(grp, []).append(ok)
    assert non_fail / float(max(1, total_sampled)) >= 0.72, by_grp_ok
    assert sum(by_grp_ok["dance_emote"]) / len(by_grp_ok["dance_emote"]) >= 0.85, by_grp_ok["dance_emote"]


def _make_smooth_roll(
    *,
    n: int = 60,
    mid_torso_y: float = -1.5,
    diagonal_roll_deg: float = 0.0,
    dip_then_hover: bool = False,
    inv_leg_splay_deg: float = 0.0,
    touch_arm_ground: bool = False,
) -> dict:
    import math  # noqa: PLC0415

    times = [round(i / 60.0, 6) for i in range(n)]
    rest = [0.0, 0.0, 0.0, 1.0, 0.0, 0.0, 0.0]
    cl = {
        "schema": 1,
        "name": "SmoothRollProbe",
        "rig": "R6",
        "fps": 60,
        "duration": times[-1],
        "loop": False,
        "priority": "Action",
        "times": times,
        "events": [],
        "joints": {j: {"frames": [list(rest) for _ in range(n)]} for j in H.R6_JOINTS},
        "source": {"kind": "hymotion"},
    }
    for i in range(n):
        u = i / float(n - 1)
        sw = math.sin(math.pi * u)
        pitch = -360.0 * u
        roll = diagonal_roll_deg * sw
        q_t = C.mat_quat(C.euler_mat([pitch, 0.0, roll]))
        if dip_then_hover:
            ty = -1.05 * math.exp(-((u - 0.18) / 0.04) ** 2) - 0.80 * sw
            if 15 <= i <= 44:
                ty = -0.80
        else:
            ty = mid_torso_y * sw
        cl["joints"]["Torso"]["frames"][i] = [round(float(x), 6) for x in q_t] + [0.0, round(ty, 4), 0.0]
        if touch_arm_ground and 12 <= i <= 47:
            # Zero-detach shoulder rotation pointing arm straight down in world (-Y) when inverted
            q_a = C.mat_quat(C.euler_mat([180.0 * sw, 0.0, 0.0]))
            cl["joints"]["Right Arm"]["frames"][i] = [round(float(x), 6) for x in q_a] + [0.0, 0.0, 0.0]
            cl["joints"]["Left Arm"]["frames"][i] = [round(float(x), 6) for x in q_a] + [0.0, 0.0, 0.0]
        if inv_leg_splay_deg > 0.0:
            s_deg = inv_leg_splay_deg * sw
            cl["joints"]["Right Leg"]["frames"][i][:4] = [round(float(x), 6) for x in C.mat_quat(C.euler_mat([0.0, 0.0, s_deg]))]
            cl["joints"]["Left Leg"]["frames"][i][:4] = [round(float(x), 6) for x in C.mat_quat(C.euler_mat([0.0, 0.0, -s_deg]))]
    return cl


def test_hover_inversion_bypasses_and_leg_splay_closed_across_gates() -> None:
    rig = C.load_rig("R6", root=ROOT)
    dos = PD.require("dodgeroll")

    # 1. Diagonal forward shoulder roll hovering at -0.741 with arm touching floor
    diag_hover = _make_smooth_roll(mid_torso_y=-0.741, diagonal_roll_deg=55.0, touch_arm_ground=True)
    av_d = AV.score_clip(diag_hover, rig=rig, root=ROOT, category="acrobatic")
    vr_d = VR.validate_clip(diag_hover, rig=rig, root=ROOT, category="acrobatic")
    assert av_d["gate"] == "FAIL" and any(f.startswith("HOVER_INVERSION") for f in av_d["flags"]), av_d["flags"]
    assert vr_d["pass"] is False and any("hover_inversion" in p for p in vr_d["problems"]), vr_d["problems"]

    # 2. Sagittal roll hovering at -0.741 with arm touching floor
    sag_hover = _make_smooth_roll(mid_torso_y=-0.741, diagonal_roll_deg=0.0, touch_arm_ground=True)
    av_s = AV.score_clip(sag_hover, rig=rig, root=ROOT, category="acrobatic")
    vr_s = VR.validate_clip(sag_hover, rig=rig, root=ROOT, category="acrobatic")
    assert av_s["gate"] == "FAIL" and any(f.startswith("HOVER_INVERSION") for f in av_s["flags"]), av_s["flags"]
    assert vr_s["pass"] is False and any("hover_inversion" in p for p in vr_s["problems"]), vr_s["problems"]

    # 3. Brief dip to -1.05 followed by hover at -0.80 must fail dodgeroll dossier
    dip_hover = _make_smooth_roll(dip_then_hover=True)
    pd_dh = PD.check(dip_hover, dos)
    assert pd_dh["pass"] is False
    assert pd_dh["checks"]["inv_torso_elevation"]["pass"] is False

    # 4. Inverted V-leg splay > 26 deg must fail validate_r6 and dodgeroll dossier
    splay_roll = _make_smooth_roll(mid_torso_y=-1.55, inv_leg_splay_deg=32.0)
    vr_sp = VR.validate_clip(splay_roll, rig=rig, root=ROOT, category="acrobatic")
    pd_sp = PD.check(splay_roll, dos)
    assert vr_sp["pass"] is False and any("inv_leg_splay" in p for p in vr_sp["problems"]), vr_sp["problems"]
    assert pd_sp["pass"] is False and pd_sp["checks"]["inv_leg_splay"]["pass"] is False

    # 5. Hovering floor roll disguised with a pre-hop and flip name must fail anim_vision & validate_r6
    disguised = copy.deepcopy(RNS.synthesize_native_r6("aerial_flip", r6_backend="cpu", root=ROOT)["clip"])
    disguised["name"] = "CombatEvade_Pure"
    disguised["source"] = {"kind": "hymotion", "archetype": "CombatEvade_Pure"}
    for fr in disguised["joints"]["Torso"]["frames"]:
        if C.quat_mat(fr[:4])[1, 1] < 0.0:
            fr[5] = -0.75
        else:
            fr[5] = min(fr[5], 0.80)
    av_dis = AV.score_clip(disguised, rig=rig, root=ROOT, category="acrobatic")
    vr_dis = VR.validate_clip(disguised, rig=rig, root=ROOT, category="acrobatic")
    assert av_dis["gate"] == "FAIL" and any(f.startswith("HOVER_INVERSION") for f in av_dis["flags"]), av_dis["flags"]
    assert vr_dis["pass"] is False and any("hover_inversion" in p for p in vr_dis["problems"]), vr_dis["problems"]


def test_dead_tail_alignment_and_grounded_dead_tail_failure() -> None:
    import math  # noqa: PLC0415

    rig = C.load_rig("R6", root=ROOT)
    dos = PD.require("dodgeroll")
    base_roll = RNS.synthesize_native_r6("dodge_roll", r6_backend="cpu", root=ROOT)["clip"]
    n_tail = int(round(len(base_roll["times"]) * 0.5))
    last_f = {j: list(base_roll["joints"][j]["frames"][-1]) for j in H.R6_JOINTS}
    for k in range(1, n_tail + 1):
        base_roll["times"].append(round(base_roll["times"][-1] + 1.0 / 60.0, 6))
        ang = 105.0 * (k / 60.0)
        for j in H.R6_JOINTS:
            fr = list(last_f[j])
            if j == "Right Arm":
                fr[:4] = [round(float(x), 6) for x in C.mat_quat(C.euler_mat([ang, 0.0, 0.0]))]
            base_roll["joints"][j]["frames"].append(fr)
        if isinstance(base_roll.get("root"), list):
            base_roll["root"].append(list(base_roll["root"][-1]))
    base_roll["duration"] = base_roll["times"][-1]

    av_dt = AV.score_clip(base_roll, rig=rig, root=ROOT, category="acrobatic")
    vr_dt = VR.validate_clip(base_roll, rig=rig, root=ROOT, category="acrobatic")
    pd_dt = PD.check(base_roll, dos)
    assert av_dt["gate"] == "FAIL" and any(f.startswith("DEAD_TAIL") for f in av_dt["flags"]), av_dt
    assert vr_dt["pass"] is False and any("dead_tail" in p for p in vr_dt["problems"]), vr_dt
    assert pd_dt["pass"] is False and pd_dt["checks"]["no_dead_tail"]["pass"] is False


def test_owner_faults_pitch_flip_with_sword_no_crash_and_dt4_rejected() -> None:
    pitch_sw = _make_smooth_roll(mid_torso_y=-1.2)
    n = len(pitch_sw["times"])
    pitch_sw["sword"] = {
        "length": 3.2,
        "grip": 0.4,
        "grip_path": [[1.5, 0.0, -0.5] for _ in range(n)],
        "tip": [[1.5, 2.5, -1.5] for _ in range(n)],
        "edge": [[0.0, 0.707, -0.707] for _ in range(n)],
    }
    assert OF.faults(pitch_sw) == []

    dt4_path = os.path.join(ROOT, "kit", "selftest", "anim", "faults", "rejected", "DTDrillSpin4.move.json")
    dt4 = OF.load(dt4_path)
    dt4_faults = {f["fault"] for f in OF.faults(dt4)}
    assert dt4_faults == {"blade flops", "legs twist"}


def test_validate_r6_unknown_category_arm_detach_and_pipeline_guard_contracts(tmp_path: Path) -> None:
    import math  # noqa: PLC0415

    rig = C.load_rig("R6", root=ROOT)
    arm_bad = H.make_rest_r6_clip("Arm085Probe", 45)
    for i in range(45):
        arm_bad["joints"]["Right Arm"]["frames"][i] = [0.0, 0.0, 0.0, 1.0, 0.851, 0.0, 0.0]
        arm_bad["joints"]["Torso"]["frames"][i][5] = -0.1 * math.sin(math.pi * i / 44)
    arm_bad.pop("source", None)

    with pytest.raises(ValueError):
        VR.validate_clip(arm_bad, rig=rig, root=ROOT, category="invalid_xyz")

    for src in (None, {"kind": "hymotion"}):
        probe = copy.deepcopy(arm_bad)
        if src is not None:
            probe["source"] = src
        for cat in ("idle_emote", "locomotion", "combat"):
            r_rep = VR.validate_clip(probe, rig=rig, root=ROOT, category=cat)
            assert r_rep["pass"] is False and any("arm_gap" in p for p in r_rep["problems"]), (src, cat, r_rep)

    # pipeline_guard must fail if validate_r6 ran and exited non-zero or if strict judges missing with artifact_cost=None
    ok_name = "GuardValidateR6Contract"
    ok_clip = RNS.synthesize_native_r6("overhead_cleave", name=ok_name, r6_backend="cpu", root=ROOT)["clip"]
    clip_path = tmp_path / "build" / "animations" / f"{ok_name}.clip.json"
    H.write_clip_json(ok_clip, clip_path)
    H.write_dummy_visual_artifacts(tmp_path / "build" / "animations", ok_name)
    rec = H.make_valid_make_record(ok_name, clip_path, category="combat", root=tmp_path)
    gates_st = next(s for s in rec["stages"] if s["stage"] == "gates")
    gates_st["ran"].append({"command": "validate_r6", "exit": 1})
    m_path = tmp_path / ".verify" / "make" / f"{ok_name}.json"
    m_path.parent.mkdir(parents=True, exist_ok=True)
    m_path.write_text(json.dumps(rec, indent=1), encoding="utf-8")
    g_vr = PG.check_provenance(ok_name, strict=True, root=str(tmp_path))
    assert g_vr["status"] == "fail"
    assert any("validate_r6" in f for f in g_vr["failures"])

    rec2 = H.make_valid_make_record(ok_name, clip_path, category="combat", root=tmp_path)
    rec2["provenance"]["owner_judge_artifact_cost"] = None
    rec2["provenance"]["tools_executed"] = [t for t in rec2["provenance"]["tools_executed"] if t not in ("owner_judge", "motion_critic")]
    m_path.write_text(json.dumps(rec2, indent=1), encoding="utf-8")
    g_j = PG.check_provenance(ok_name, strict=True, root=str(tmp_path))
    assert g_j["status"] == "fail"
    assert any("owner_judge" in f for f in g_j["failures"])


def test_r3_frozen_pose_roll_token_and_hover_flip_alignment() -> None:
    rig = C.load_rig("R6", root=ROOT)

    # 1. Near-frozen statue with 1-frame 0.15 st shift must fail anim_vision FROZEN_POSE
    nf_pos = H.make_rest_r6_clip("NearFrozen_0p15st_1f", 45)
    nf_pos["joints"]["Right Arm"]["frames"][22][5] = 0.15
    av_nf = AV.score_clip(nf_pos, rig=rig, root=ROOT, category="idle_emote")
    assert av_nf["gate"] == "FAIL" and "FROZEN_POSE" in av_nf["flags"], av_nf

    # 2. Backflip_Controller must NOT trigger floor-roll 'roll' substring false rejection
    ctrl_flip = copy.deepcopy(RNS.synthesize_native_r6("backflip", r6_backend="cpu", root=ROOT)["clip"])
    ctrl_flip["name"] = "Backflip_Controller"
    ctrl_flip["source"] = {"kind": "native", "archetype": "Backflip_Controller"}
    av_cf = AV.score_clip(ctrl_flip, rig=rig, root=ROOT, category="acrobatic")
    vr_cf = VR.validate_clip(ctrl_flip, rig=rig, root=ROOT, category="acrobatic")
    assert av_cf["gate"] == "PASS" and av_cf["flags"] == [], av_cf
    assert vr_cf["pass"] is True and vr_cf["problems"] == [], vr_cf

    # 3. HoverFlip_mid_ty_0p05 (mid_ty=+0.047) must fail HOVER_INVERSION / hover_inversion
    hf = copy.deepcopy(RNS.synthesize_native_r6("aerial_flip", r6_backend="cpu", root=ROOT)["clip"])
    hf["name"] = "Frontflip"
    hf["source"] = {"kind": "hymotion", "archetype": "Frontflip"}
    for fr in hf["joints"]["Torso"]["frames"]:
        if C.quat_mat(fr[:4])[1, 1] < 0.0:
            fr[5] = 0.047
        else:
            fr[5] = min(fr[5], 0.25)
    av_hf = AV.score_clip(hf, rig=rig, root=ROOT, category="acrobatic")
    vr_hf = VR.validate_clip(hf, rig=rig, root=ROOT, category="acrobatic")
    assert av_hf["gate"] == "FAIL" and any(f.startswith("HOVER_INVERSION") for f in av_hf["flags"]), av_hf
    assert vr_hf["pass"] is False and any("hover_inversion" in p for p in vr_hf["problems"]), vr_hf

    # 4. dodge_dash passes both anim_vision and validate_r6 cleanly
    dd = RNS.synthesize_native_r6("dodge_dash", r6_backend="cpu", root=ROOT)["clip"]
    av_dd = AV.score_clip(dd, rig=rig, root=ROOT)
    vr_dd = VR.validate_clip(dd, rig=rig, root=ROOT)
    assert av_dd["gate"] == "PASS" and av_dd["flags"] == [], av_dd
    assert vr_dd["pass"] is True and vr_dd["problems"] == [], vr_dd
