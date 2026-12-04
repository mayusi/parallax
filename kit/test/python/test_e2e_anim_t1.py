"""test_e2e_anim_t1.py — Tier 1 Opaque-Box Feature Coverage Suite (F1-F10, 52 tests).

Covers isolated happy-path equivalence-class representatives across all 10 features
defined in `PROJECT.md` and `TEST_INFRA.md`.
"""

from __future__ import annotations

import json
import os
import shutil
from pathlib import Path

import numpy as np
import pytest

import e2e_helpers as H

HAS_BLENDER_ENV = bool(
    shutil.which("blender") or os.path.isfile(r"C:\Program Files\Blender Foundation\Blender 5.2\blender.exe")
)


# ---------------------------------------------------------------------------
# F1: Category-aware anim_vision.py & validate_r6.py overhaul (6 tests)
# ---------------------------------------------------------------------------


def _category_probe_clip(category: str) -> dict:
    import loved_lib as LL  # noqa: PLC0415
    import motionbricks_bridge as MB  # noqa: PLC0415
    import r6_loco_synth as RLS  # noqa: PLC0415
    import r6_native_synth as RNS  # noqa: PLC0415

    loved_map = {
        "acrobatic": "s15259391918_6",
        "dodge_roll": "s15259391918_6",
        "locomotion": "s136548520660837_3",
        "combat": "s12510269939_2",
        "idle_emote": "s80460719695191_1",
    }
    if LL.available():
        clip, _, _ = LL.loved_clip(loved_map[category])
        return clip
    if category in ("acrobatic", "dodge_roll"):
        return RNS.synthesize_native_r6("dodge_dash", r6_backend="cpu", root=H.ROOT)["clip"]
    if category == "locomotion":
        return RLS.synthesize_locomotion("run")
    if category == "combat":
        return RNS.synthesize_native_r6("overhead_cleave", r6_backend="cpu", root=H.ROOT)["clip"]
    soma = MB.synthesize_soma_inbetween({"kind": "idle", "duration": 1.0}, fps=60)
    return MB.soma_to_r6_controllers(soma, name="E2E_IdleProbe", loop=True, backend="cpu", root=H.ROOT)


@pytest.mark.parametrize(
    "category",
    ["combat", "locomotion", "acrobatic", "idle_emote", "dodge_roll"],
)
def test_f1_anim_vision_score_clip_supports_all_categories_and_diagnostics(category: str) -> None:
    H.ensure_anim_path()
    import anim_vision as AV  # noqa: PLC0415

    expected_cat = "acrobatic" if category == "dodge_roll" else category
    clip = _category_probe_clip(category)
    rep = AV.score_clip(clip, category=category, clip_name=f"E2E_Cat_{category}")

    assert isinstance(rep, dict)
    assert rep["category"] == expected_cat
    assert rep["r6_vocabulary"]["category"] == expected_cat
    assert 0.0 <= float(rep["overall"]) <= 100.0
    assert rep["gate"] in ("PASS", "WARN", "FAIL")
    assert isinstance(rep["flags"], list)
    for ax in ("silhouette", "pose_craft", "r6_vocabulary", "dynamics", "footwork", "hygiene"):
        assert ax in rep and "score" in rep[ax]
    diag = rep.get("diagnostics")
    assert isinstance(diag, dict), "M1 contract requires 'diagnostics' dict in score_clip report"
    for key in H.REQUIRED_DIAGNOSTIC_KEYS:
        assert key in diag, f"diagnostics missing {key!r}"
    assert isinstance(diag["sole_coverage"], dict) and diag["sole_coverage"]["any"] >= 1
    assert float(diag["raw_hip_gap"]) >= 0.0
    assert 0.0 <= float(diag["dead_tail_ratio"]) <= 1.0
    assert any(
        float(diag[k]) > 0.0 for k in ("raw_hip_gap", "raw_arm_detach", "dead_tail_ratio", "leg_splay_deg")
    ), f"diagnostics appear trivially zeroed: {diag}"
    if expected_cat == "idle_emote":
        assert diag["sole_coverage"]["both"] >= 10
        assert float(diag["dead_tail_ratio"]) > 0.30
    elif expected_cat == "acrobatic":
        assert float(diag["dead_tail_ratio"]) < 0.25


def test_f1_anim_vision_dodge_roll_alias_maps_to_acrobatic() -> None:
    H.ensure_anim_path()
    import anim_vision as AV  # noqa: PLC0415

    clip = _category_probe_clip("dodge_roll")
    rep_alias = AV.score_clip(clip, category="dodge_roll", clip_name="E2E_Alias")
    rep_acro = AV.score_clip(clip, category="acrobatic", clip_name="E2E_Alias")

    assert rep_alias["category"] == "acrobatic"
    assert rep_acro["category"] == "acrobatic"
    assert rep_alias["r6_vocabulary"]["category"] == "acrobatic"
    assert rep_acro["r6_vocabulary"]["category"] == "acrobatic"
    assert rep_alias["overall"] == pytest.approx(rep_acro["overall"], abs=1e-4)
    assert rep_alias["gate"] == rep_acro["gate"]
    assert rep_alias["diagnostics"]["sole_coverage"]["any"] >= 1
    assert float(rep_alias["diagnostics"]["raw_hip_gap"]) >= 0.0
    assert 0.0 <= float(rep_alias["diagnostics"]["dead_tail_ratio"]) <= 1.0


def test_f1_validate_r6_accepts_category_and_validates_locomotion() -> None:
    H.ensure_anim_path()
    import r6_loco_synth as RLS  # noqa: PLC0415
    import validate_r6 as VR  # noqa: PLC0415

    clip = RLS.synthesize_locomotion("fast_sprint")
    rep = VR.validate_clip(clip, category="locomotion", root=H.ROOT)

    assert rep["schema"] == 1
    assert rep["pass"] is True
    assert rep["status"] == "pass"
    assert rep["hip_gap_studs"]["outward"] <= 0.75
    assert rep["hip_gap_studs"]["max"] <= 0.95
    for leg in ("Left Leg", "Right Leg"):
        assert rep["sole_coverage"][leg]["contact_frames"] >= 2


def test_f1_anim_vision_render_vision_sheet_writes_valid_png(tmp_path: Path) -> None:
    H.ensure_anim_path()
    import anim_vision as AV  # noqa: PLC0415
    import r6_loco_synth as RLS  # noqa: PLC0415

    clip = RLS.synthesize_locomotion("walk")
    rep = AV.score_clip(clip, category="locomotion")
    out_png = tmp_path / "vision_sheet.png"
    ret = AV.render_vision_sheet(clip, rep, str(out_png))

    assert os.path.isfile(ret)
    data = out_png.read_bytes()
    assert len(data) > 4096
    assert data[:8] == b"\x89PNG\r\n\x1a\n"


def test_f1_anim_vision_cli_score_compare_and_rank(tmp_path: Path) -> None:
    H.ensure_anim_path()
    import r6_loco_synth as RLS  # noqa: PLC0415

    clip_a = H.write_clip_json(RLS.synthesize_locomotion("fast_sprint"), tmp_path / "sprint.clip.json")
    clip_b = H.write_clip_json(RLS.synthesize_locomotion("walk"), tmp_path / "walk.clip.json")

    sc_json = tmp_path / "score.json"
    p_score = H.run_cli(["kit/anim/anim_vision.py", "score", clip_a, "--json", str(sc_json)], timeout=30)
    assert p_score.returncode in (0, 1)
    assert sc_json.is_file()
    sc_data = json.loads(sc_json.read_text(encoding="utf-8"))
    assert "overall" in sc_data and "gate" in sc_data

    cmp_json = tmp_path / "compare.json"
    p_cmp = H.run_cli(["kit/anim/anim_vision.py", "compare", clip_a, clip_b, "--json", str(cmp_json)], timeout=30)
    assert p_cmp.returncode == 0
    cmp_data = json.loads(cmp_json.read_text(encoding="utf-8"))
    assert "winner" in cmp_data and "overall_delta" in cmp_data

    rank_json = tmp_path / "rank.json"
    p_rank = H.run_cli(["kit/anim/anim_vision.py", "rank", clip_a, clip_b, "--json", str(rank_json)], timeout=30)
    assert p_rank.returncode == 0
    ranked = json.loads(rank_json.read_text(encoding="utf-8"))["ranked"]
    assert len(ranked) == 2
    assert ranked[0]["overall"] >= ranked[1]["overall"]


def test_f1_anim_vision_compare_clips_and_reference_alignment() -> None:
    H.ensure_anim_path()
    import anim_vision as AV  # noqa: PLC0415
    import r6_native_synth as RNS  # noqa: PLC0415

    clip_a = RNS.synthesize_native_r6("overhead_cleave", r6_backend="cpu")["clip"]
    clip_b = RNS.synthesize_native_r6("diagonal_kesa", r6_backend="cpu")["clip"]

    cmp_rep = AV.compare_clips(clip_a, clip_b)
    assert cmp_rep["schema"] == 2
    assert set(cmp_rep["axis_deltas"].keys()) == {
        "silhouette",
        "pose_craft",
        "r6_vocabulary",
        "dynamics",
        "footwork",
        "hygiene",
    }
    align = AV.compare_to_reference(clip_a, clip_b)
    assert "energy_correlation" in align and "tempo_ratio" in align


# ---------------------------------------------------------------------------
# F2: Critics, Dossiers, Procedural Gates & pipeline_guard.py (6 tests)
# ---------------------------------------------------------------------------


def test_f2_owner_judge_scores_and_computes_artifacts_for_r6_clips() -> None:
    H.ensure_anim_path()
    import owner_judge as OJ  # noqa: PLC0415
    import r6_loco_synth as RLS  # noqa: PLC0415
    import r6_native_synth as RNS  # noqa: PLC0415

    model = OJ.load(os.path.join(H.ROOT, OJ.MODEL))
    for clip in (
        RLS.synthesize_locomotion("run"),
        RNS.synthesize_native_r6("overhead_cleave", r6_backend="cpu")["clip"],
    ):
        assert OJ.usable(clip) is True
        sc = OJ.score(clip, model=model)
        cost, arts = OJ.artifacts(clip, model=model)
        assert 0.0 <= sc <= 1.0
        assert 0.0 <= cost <= 1.0
        assert isinstance(arts, list)


def test_f2_motion_critic_scores_human_reference_clip() -> None:
    H.ensure_anim_path()
    import motion_critic as MC  # noqa: PLC0415

    clip = H.loved_clip_or_skip("s15259391918_6")
    p_human = MC.score(clip)
    assert 0.0 <= p_human <= 1.0
    assert p_human >= 0.50


def test_f2_owner_faults_passes_clean_native_cut() -> None:
    H.ensure_anim_path()
    import owner_faults as OF  # noqa: PLC0415
    import r6_native_synth as RNS  # noqa: PLC0415

    clip = RNS.synthesize_native_r6("parry_counter", style="aggressive", r6_backend="cpu")["clip"]
    meas = OF.measure(clip)
    found = OF.faults(clip, m=meas)
    assert isinstance(meas, dict) and "kind" in meas
    assert found == [], f"Unexpected owner faults on clean native cut: {found}"


def test_f2_proc_gates_check_locomotion_clip_passes_all_subgates() -> None:
    H.ensure_anim_path()
    import proc_gates as PG  # noqa: PLC0415
    import r6_loco_synth as RLS  # noqa: PLC0415

    clip = RLS.synthesize_locomotion("run")
    res = PG.check(clip, category="locomotion")
    for key in ("readable", "floaty", "robot_arm", "face", "statue", "jitter", "style_band", "frozen_limb", "copy_floor"):
        assert key in res
    assert res["pass"] is True, f"proc_gates failed on clean locomotion clip: {res}"


def test_f2_proc_dossier_check_and_silhouette_gate_pass() -> None:
    H.ensure_anim_path()
    import r6_native_synth as RNS  # noqa: PLC0415
    import silhouette_gate as SG  # noqa: PLC0415

    p = H.run_cli(["kit/anim/proc_dossier.py", "check", "dodgeroll"], timeout=20)
    assert p.returncode == 0
    rep = H.parse_json_output(p.stdout)
    assert rep["status"] == "pass"

    clip = RNS.synthesize_native_r6("overhead_cleave", r6_backend="cpu")["clip"]
    s_rep = SG.check_clip(clip, rig="R6")
    assert s_rep["schema"] == 1
    assert s_rep["status"] == "pass"


def test_f2_pipeline_guard_strict_accepts_complete_make_record_in_tmp_root(tmp_path: Path) -> None:
    H.ensure_anim_path()
    import pipeline_guard as PG  # noqa: PLC0415
    import r6_native_synth as RNS  # noqa: PLC0415

    name = "E2E_GuardPass"
    clip = RNS.synthesize_native_r6("overhead_cleave", name=name, r6_backend="cpu")["clip"]
    clip_path = tmp_path / "build" / "animations" / f"{name}.clip.json"
    H.write_clip_json(clip, clip_path)

    # Create valid visual review & vision PNG/GIF artifacts expected by strict guard
    H.write_dummy_visual_artifacts(tmp_path / "build" / "animations", name)

    rec = H.make_valid_make_record(name, clip_path, category="combat", root=tmp_path)
    make_path = tmp_path / ".verify" / "make" / f"{name}.json"
    make_path.parent.mkdir(parents=True, exist_ok=True)
    make_path.write_text(json.dumps(rec, indent=1), encoding="utf-8")

    rep = PG.check_provenance(name, strict=True, root=str(tmp_path))
    assert rep["status"] == "pass", f"Strict guard unexpectedly failed: {rep}"
    assert rep["failures"] == []


# ---------------------------------------------------------------------------
# F3: Baseline defect snapshot & gate calibration tests (5 tests)
# ---------------------------------------------------------------------------


def test_f3_baseline_dodgeroll_snapshot_loads_with_expected_sha256() -> None:
    path = H.find_baseline_dodgeroll_path()
    assert H.sha256_file(path) == H.BASELINE_DODGEROLL_SHA256
    clip = H.load_baseline_dodgeroll_clip()
    H.assert_canonical_r6_clip(clip, min_frames=90)
    assert len(clip["times"]) == 95


def test_f3_loved_parkour_roll_passes_acrobatic_gates() -> None:
    H.ensure_anim_path()
    import anim_vision as AV  # noqa: PLC0415
    import validate_r6 as VR  # noqa: PLC0415

    clip = H.loved_clip_or_skip("s15259391918_6")
    H.assert_canonical_r6_clip(clip, min_frames=30)

    v_rep = AV.score_clip(clip, category="acrobatic", clip_name="s15259391918_6")
    assert v_rep["gate"] != "FAIL", f"Parkour Roll s15259391918_6 falsely failed anim_vision: {v_rep['flags']}"
    r_rep = VR.validate_clip(clip, category="acrobatic", root=H.ROOT)
    assert r_rep["pass"] is True, f"Parkour Roll s15259391918_6 falsely failed validate_r6: {r_rep['problems']}"


def test_f3_loved_run3_passes_locomotion_gates() -> None:
    H.ensure_anim_path()
    import anim_vision as AV  # noqa: PLC0415
    import validate_r6 as VR  # noqa: PLC0415

    clip = H.loved_clip_or_skip("s136548520660837_3")
    H.assert_canonical_r6_clip(clip, min_frames=20)

    v_rep = AV.score_clip(clip, category="locomotion", clip_name="Run3")
    assert v_rep["gate"] != "FAIL", f"Run3 falsely failed anim_vision: {v_rep['flags']}"
    r_rep = VR.validate_clip(clip, category="locomotion", root=H.ROOT)
    assert r_rep["pass"] is True, f"Run3 falsely failed validate_r6: {r_rep['problems']}"


def test_f3_loved_combat_sword_and_aerial_kick_pass_combat_gates() -> None:
    H.ensure_anim_path()
    import anim_vision as AV  # noqa: PLC0415
    import validate_r6 as VR  # noqa: PLC0415

    for cid in ("s12510269939_2", "s16334543300_81"):
        clip = H.loved_clip_or_skip(cid)
        H.assert_canonical_r6_clip(clip, min_frames=20)
        v_rep = AV.score_clip(clip, category="combat", clip_name=cid)
        assert v_rep["gate"] != "FAIL", f"{cid} falsely failed anim_vision: {v_rep['flags']}"
        r_rep = VR.validate_clip(clip, category="combat", root=H.ROOT)
        assert r_rep["pass"] is True, f"{cid} falsely failed validate_r6: {r_rep['problems']}"


def test_f3_loved_idle_and_emote_pass_idle_emote_gates() -> None:
    H.ensure_anim_path()
    import anim_vision as AV  # noqa: PLC0415
    import validate_r6 as VR  # noqa: PLC0415

    for cid in ("s80460719695191_1", "s6830462326_10"):
        clip = H.loved_clip_or_skip(cid)
        H.assert_canonical_r6_clip(clip, min_frames=20)
        v_rep = AV.score_clip(clip, category="idle_emote", clip_name=cid)
        assert v_rep["gate"] != "FAIL", f"{cid} falsely failed anim_vision: {v_rep['flags']}"
        r_rep = VR.validate_clip(clip, category="idle_emote", root=H.ROOT)
        assert r_rep["pass"] is True, f"{cid} falsely failed validate_r6: {r_rep['problems']}"


# ---------------------------------------------------------------------------
# F4: Approach A — Twist-controlled, OBB-aware SMPL-22 -> R6 retargeting (5 tests)
# ---------------------------------------------------------------------------


def test_f4_hymotion_bridge_check_environment_schema() -> None:
    H.ensure_anim_path()
    import hymotion_bridge as HB  # noqa: PLC0415

    info = HB.check_environment()
    assert info["schema"] == 1
    assert info["engine"] == "hy-motion-1.0-lite"
    assert isinstance(info["gpu"], dict)
    assert isinstance(info["ready"], bool)

    proc = H.run_cli(["kit/anim/hymotion_bridge.py", "check"], timeout=20)
    assert proc.returncode == 0
    cli_info = H.parse_json_output(proc.stdout)
    assert cli_info["engine"] == "hy-motion-1.0-lite"


def test_f4_motionbricks_bridge_check_and_tier0_soma_to_r6_cpu() -> None:
    H.ensure_anim_path()
    import motionbricks_bridge as MB  # noqa: PLC0415

    env_info = MB.check_environment(root=H.ROOT)
    assert env_info["schema"] == 1
    assert "onnxruntime_available" in env_info

    soma = MB.synthesize_soma_inbetween({"kind": "run", "duration": 0.8}, fps=60)
    assert soma["positions"].shape[1:] == (30, 3)
    clip = MB.soma_to_r6_controllers(soma, name="E2E_MB_Run", loop=True, backend="cpu", root=H.ROOT)
    H.assert_canonical_r6_clip(clip, min_frames=10)


def test_f4_smpl_retarget_load_smpl_motion_from_json_and_npz(tmp_path: Path) -> None:
    H.ensure_anim_path()
    import smpl_retarget as SR  # noqa: PLC0415

    smpl = H.make_synthetic_smpl_walk(n_frames=20, fps=30.0)
    npz_path = tmp_path / "walk.npz"
    np.savez(npz_path, keypoints3d=smpl["positions_22"], fps=np.array([30.0]))
    loaded_npz = SR.load_smpl_motion(str(npz_path))
    assert loaded_npz["schema"] == 1
    assert loaded_npz["positions_22"].shape == (20, 22, 3)

    json_path = tmp_path / "walk.json"
    json_path.write_text(
        json.dumps({"fps": 30.0, "positions": smpl["positions_22"].tolist()}),
        encoding="utf-8",
    )
    loaded_json = SR.load_smpl_motion(str(json_path))
    assert loaded_json["positions_22"].shape == (20, 22, 3)


def test_f4_smpl_retarget_walk_produces_canonical_r6_facing_minus_z() -> None:
    H.ensure_anim_path()
    import smpl_retarget as SR  # noqa: PLC0415

    smpl = H.make_synthetic_smpl_walk(n_frames=30, fps=30.0)
    clip = SR.retarget_smpl_to_clip(smpl, rig="R6", name="E2E_SMPL_Walk", backend="cpu", root=H.ROOT)
    H.assert_canonical_r6_clip(clip, min_frames=20)
    assert H.torso_forward_z_at(clip, 0) < -0.5
    assert H.torso_forward_z_at(clip, -1) < -0.5


def test_f4_smpl_retarget_tumble_preserves_sockets_minus_z_and_trims_dead_tail() -> None:
    H.ensure_anim_path()
    import anim_vision as AV  # noqa: PLC0415
    import smpl_retarget as SR  # noqa: PLC0415

    smpl = H.make_synthetic_smpl_tumble(n_active=32, n_dead_tail=18, fps=30.0)
    clip = SR.retarget_smpl_to_clip(smpl, rig="R6", name="E2E_SMPL_Tumble", backend="cpu", root=H.ROOT)
    H.assert_canonical_r6_clip(clip, min_frames=20)

    # Entry and exit must face -Z
    assert H.torso_forward_z_at(clip, 0) < -0.45
    assert H.torso_forward_z_at(clip, -1) < -0.45

    # Dead tail must be trimmed (total frames significantly shorter than raw 50@30 -> ~99@60)
    assert len(clip["times"]) < 82, f"Expected dead tail trimming, got {len(clip['times'])} frames"
    rep = AV.score_clip(clip, category="acrobatic", clip_name="E2E_SMPL_Tumble")
    assert rep["diagnostics"]["raw_hip_gap"] < 0.75
    assert rep["diagnostics"]["raw_arm_detach"] < 0.50


# ---------------------------------------------------------------------------
# F5: Approach B — Native R6 controller / parametric synthesis (5 tests)
# ---------------------------------------------------------------------------


def test_f5_r6_native_synth_combat_archetype_cpu() -> None:
    H.ensure_anim_path()
    import r6_native_synth as RNS  # noqa: PLC0415

    res = RNS.synthesize_native_r6("overhead_cleave", style="aggressive", r6_backend="cpu", root=H.ROOT)
    clip = res["clip"]
    H.assert_canonical_r6_clip(clip, min_frames=20)
    assert isinstance(clip.get("sword"), dict) and len(clip["sword"]["tip"]) == len(clip["times"])
    assert any(ev.get("name") == "Hit" for ev in clip.get("events", []))


def test_f5_r6_native_synth_dodge_dash_template_valid() -> None:
    H.ensure_anim_path()
    import r6_native_synth as RNS  # noqa: PLC0415
    import validate_r6 as VR  # noqa: PLC0415

    res = RNS.synthesize_native_r6("dodge_dash", style="snappy", r6_backend="cpu", root=H.ROOT)
    clip = res["clip"]
    H.assert_canonical_r6_clip(clip, min_frames=16)
    assert isinstance(clip.get("root"), list) and len(clip["root"]) == len(clip["times"])
    vrep = VR.validate_clip(clip, root=H.ROOT)
    assert vrep["pass"] is True


@pytest.mark.parametrize("preset", ["fast_sprint", "sprint", "run", "walk"])
def test_f5_r6_loco_synth_presets_all_valid(preset: str) -> None:
    H.ensure_anim_path()
    import r6_loco_synth as RLS  # noqa: PLC0415

    clip = RLS.synthesize_locomotion(preset)
    H.assert_canonical_r6_clip(clip, min_frames=20)
    assert clip["loop"] is True
    assert clip["locomotion"]["direction"] == [0.0, 0.0, -1.0]
    assert clip["locomotion"]["speed"] == RLS.PRESETS[preset]["speed"]


def test_f5_action_director_direct_move_cpu() -> None:
    H.ensure_anim_path()
    import action_director as AD  # noqa: PLC0415

    res = AD.direct_move("clean diagonal katana slash", r6_backend="cpu", max_iters=2, root=H.ROOT)
    assert res["status"] == "pass"
    assert res["report"]["pass"] is True
    H.assert_canonical_r6_clip(res["clip"], min_frames=20)


def test_f5_r6_native_synth_cli_writes_clip_and_pose_spec(tmp_path: Path) -> None:
    out_clip = tmp_path / "kick.clip.json"
    out_pose = tmp_path / "kick.pose.json"
    proc = H.run_cli(
        [
            "kit/anim/r6_native_synth.py",
            "--archetype",
            "roundhouse_kick",
            "--cpu",
            "--out",
            str(out_clip),
            "--pose-out",
            str(out_pose),
        ],
        timeout=25,
    )
    assert proc.returncode == 0, proc.stderr
    assert out_clip.is_file() and out_pose.is_file()
    clip = H.read_clip_json(out_clip)
    H.assert_canonical_r6_clip(clip, min_frames=20)


# ---------------------------------------------------------------------------
# F6: Approach C — Differentiable R6-FK trajectory optimization (5 tests)
# ---------------------------------------------------------------------------


def test_f6_r6_traj_opt_importable_and_registered_in_routes() -> None:
    H.ensure_anim_path()
    import r6_traj_opt  # noqa: PLC0415

    assert r6_traj_opt is not None
    routes = json.loads((Path(H.ROOT) / "kit" / "knowledge" / "routes.json").read_text(encoding="utf-8"))
    raw_routes = json.dumps(routes)
    assert "r6_traj_opt.py" in raw_routes
    p = H.run_cli(["kit/anim/route_card.py", "check", "--json"], timeout=20)
    assert p.returncode == 0
    assert H.parse_json_output(p.stdout)["status"] == "pass"


def test_f6_r6_traj_opt_optimizes_dodge_roll_to_canonical_r6_clip() -> None:
    H.ensure_anim_path()
    import r6_native_synth as RNS  # noqa: PLC0415
    import r6_traj_opt as RTO  # noqa: PLC0415

    seed = RNS.synthesize_native_r6("dodge_dash", r6_backend="cpu", root=H.ROOT)["clip"]
    fn = getattr(RTO, "optimize_r6_trajectory", None) or getattr(RTO, "optimize_clip", None)
    assert callable(fn), "r6_traj_opt must expose optimize_r6_trajectory or optimize_clip"
    clip = fn(seed, category="acrobatic", root=H.ROOT)
    H.assert_canonical_r6_clip(clip, min_frames=16)


def test_f6_r6_traj_opt_preserves_socket_continuity() -> None:
    H.ensure_anim_path()
    import anim_vision as AV  # noqa: PLC0415
    import r6_traj_opt as RTO  # noqa: PLC0415
    import validate_r6 as VR  # noqa: PLC0415

    seed = H.make_detached_splayed_clip()
    for fr in seed["joints"]["Right Leg"]["frames"]:
        fr[4] += 0.9
    seed_av = AV.score_clip(seed, category="acrobatic", clip_name="E2E_DetachedSeed")
    assert seed_av["diagnostics"]["raw_arm_detach"] > 0.80
    assert seed_av["diagnostics"]["raw_hip_gap"] > 0.75

    fn = getattr(RTO, "optimize_r6_trajectory", None) or getattr(RTO, "optimize_clip", None)
    assert callable(fn), "r6_traj_opt must expose optimize_r6_trajectory or optimize_clip"
    clip = fn(seed, category="acrobatic", root=H.ROOT)
    H.assert_canonical_r6_clip(clip, min_frames=16)
    assert clip["joints"] != seed["joints"], "r6_traj_opt must actively repair detached seed instead of returning no-op"

    opt_av = AV.score_clip(clip, category="acrobatic", clip_name="E2E_RepairedSeed")
    assert opt_av["diagnostics"]["raw_arm_detach"] < seed_av["diagnostics"]["raw_arm_detach"]
    assert opt_av["diagnostics"]["raw_hip_gap"] < seed_av["diagnostics"]["raw_hip_gap"]
    vrep = VR.validate_clip(clip, category="acrobatic", root=H.ROOT)
    assert vrep["hip_gap_studs"]["max"] <= 0.75


def test_f6_r6_traj_opt_enforces_floor_contact_and_bounded_penetration() -> None:
    H.ensure_anim_path()
    import anim_vision as AV  # noqa: PLC0415
    import r6_traj_opt as RTO  # noqa: PLC0415

    seed = H.make_floating_r6_clip()
    seed_av = AV.score_clip(seed, category="locomotion", clip_name="E2E_FloatSeed")
    assert seed_av["diagnostics"]["sole_coverage"]["any"] == 0

    fn = getattr(RTO, "optimize_r6_trajectory", None) or getattr(RTO, "optimize_clip", None)
    assert callable(fn), "r6_traj_opt must expose optimize_r6_trajectory or optimize_clip"
    clip = fn(seed, category="locomotion", root=H.ROOT)
    H.assert_canonical_r6_clip(clip, min_frames=16)
    assert clip["joints"] != seed["joints"], "r6_traj_opt must ground floating seed instead of returning no-op"

    rep = AV.score_clip(clip, category="locomotion")
    assert rep["hygiene"]["ground_pen_max"] <= 0.25
    assert rep["diagnostics"]["sole_coverage"]["any"] > seed_av["diagnostics"]["sole_coverage"]["any"]


def test_f6_r6_traj_opt_maintains_minus_z_entry_exit_facing() -> None:
    H.ensure_anim_path()
    import r6_native_synth as RNS  # noqa: PLC0415
    import r6_traj_opt as RTO  # noqa: PLC0415

    seed = RNS.synthesize_native_r6("dodge_dash", r6_backend="cpu", root=H.ROOT)["clip"]
    fn = getattr(RTO, "optimize_r6_trajectory", None) or getattr(RTO, "optimize_clip", None)
    clip = fn(seed, category="acrobatic", root=H.ROOT)
    assert H.torso_forward_z_at(clip, 0) < -0.5
    assert H.torso_forward_z_at(clip, -1) < -0.5


# ---------------------------------------------------------------------------
# F7: Side-by-side prototype rendering & comparative evaluation (5 tests)
# ---------------------------------------------------------------------------


def test_f7_visual_review_renders_3view_gif_and_strip_in_tmp(tmp_path: Path) -> None:
    H.ensure_anim_path()
    import r6_loco_synth as RLS  # noqa: PLC0415
    import visual_review as VRW  # noqa: PLC0415

    clip = RLS.synthesize_locomotion("walk")
    # Subsample to 12 frames so Blender 3-view smoke test executes quickly
    idxs = np.linspace(0, len(clip["times"]) - 1, 12, dtype=int).tolist()
    short = dict(clip)
    short["times"] = [round(i / 60.0, 6) for i in range(len(idxs))]
    short["duration"] = short["times"][-1]
    short["joints"] = {
        j: {"frames": [clip["joints"][j]["frames"][k] for k in idxs]} for j in H.R6_JOINTS
    }
    clip_path = H.write_clip_json(short, tmp_path / "short_walk.clip.json")
    gif_out = tmp_path / "review.gif"
    strip_out = tmp_path / "review_strip.png"

    res = VRW.render_3view_review(clip_path, str(gif_out), strip_out=str(strip_out), size=160)
    assert res["status"] == "pass"
    assert gif_out.read_bytes()[:6] in (b"GIF87a", b"GIF89a")
    assert strip_out.read_bytes()[:8] == b"\x89PNG\r\n\x1a\n"


def test_f7_anim_vision_rank_orders_clips_by_overall_score(tmp_path: Path) -> None:
    H.ensure_anim_path()
    import anim_vision as AV  # noqa: PLC0415
    import r6_loco_synth as RLS  # noqa: PLC0415

    c1 = RLS.synthesize_locomotion("fast_sprint")
    c2 = RLS.synthesize_locomotion("walk")
    p1 = H.write_clip_json(c1, tmp_path / "c1.clip.json")
    p2 = H.write_clip_json(c2, tmp_path / "c2.clip.json")

    proc = H.run_cli(["kit/anim/anim_vision.py", "rank", p1, p2], timeout=30)
    assert proc.returncode == 0
    ranked = H.parse_json_output(proc.stdout)["ranked"]
    s1 = AV.score_clip(c1)["overall"]
    s2 = AV.score_clip(c2)["overall"]
    assert ranked[0]["overall"] == pytest.approx(max(s1, s2), abs=0.05)


def test_f7_build_prototypes_covers_all_five_categories_across_approaches() -> None:
    proto_root = Path(H.PROTOTYPES_DIR)
    assert proto_root.is_dir(), f"M2 deliverable missing: {proto_root}"

    approaches = H.collect_prototype_approaches(proto_root)
    assert len(approaches) >= 2, (
        f"Expected >= 2 distinct rendered approach directories in {proto_root}, found {list(approaches.keys())}"
    )

    total_bundles = 0
    for approach_name, cat_bundles in approaches.items():
        missing_cats = set(H.PROTOTYPE_CATEGORIES) - set(cat_bundles.keys())
        assert not missing_cats, (
            f"Approach {approach_name!r} missing rendered bundles for categories: {sorted(missing_cats)}"
        )
        total_bundles += len(cat_bundles)
    assert total_bundles >= 10, f"Expected >= 10 rendered prototype bundles across >= 2 approaches, found {total_bundles}"


def test_f7_prototype_comparison_report_exists_and_names_recommendation() -> None:
    proto_root = Path(H.PROTOTYPES_DIR)
    assert proto_root.is_dir(), f"M2 deliverable missing: {proto_root}"
    H.validate_prototype_comparison_report(proto_root)


def test_f7_prototype_clips_satisfy_canonical_r6_contract() -> None:
    proto_root = Path(H.PROTOTYPES_DIR)
    assert proto_root.is_dir(), f"M2 deliverable missing: {proto_root}"
    approaches = H.collect_prototype_approaches(proto_root)
    assert len(approaches) >= 2, (
        f"Expected >= 2 distinct rendered approach directories in {proto_root}, found {list(approaches.keys())}"
    )
    clip_paths = [bundle["clip"] for cats in approaches.values() for bundle in cats.values()]
    assert len(clip_paths) >= 10, f"Expected >= 10 prototype .clip.json files across >= 2 approaches, found {len(clip_paths)}"
    for cf in clip_paths[:30]:
        H.assert_canonical_r6_clip(H.read_clip_json(cf))


# ---------------------------------------------------------------------------
# F8: Production pipeline integration & stylization/polish alignment (5 tests)
# ---------------------------------------------------------------------------


def test_f8_stylize_r6_action_preset_preserves_canonical_r6_contract() -> None:
    H.ensure_anim_path()
    import r6_native_synth as RNS  # noqa: PLC0415
    import stylize_r6 as SR6  # noqa: PLC0415

    raw = RNS.synthesize_native_r6("diagonal_kesa", r6_backend="cpu", root=H.ROOT)["clip"]
    styled = SR6.stylize_clip(raw, preset="action", root=H.ROOT)
    H.assert_canonical_r6_clip(styled, min_frames=20)
    assert styled["source"]["stylized"]["preset"] == "action"


def test_f8_combat_polish_retime_combat_preserves_r6_and_markers() -> None:
    H.ensure_anim_path()
    import combat_polish as CP  # noqa: PLC0415
    import r6_native_synth as RNS  # noqa: PLC0415

    raw = RNS.synthesize_native_r6("overhead_cleave", r6_backend="cpu", root=H.ROOT)["clip"]
    polished = CP.retime_combat(raw, {"weight": "medium"})
    H.assert_canonical_r6_clip(polished, min_frames=10)
    ev_names = {ev.get("name") for ev in polished.get("events", [])}
    assert "Hit" in ev_names


def test_f8_make_orchestrator_dry_run_plans_all_routes_stages() -> None:
    H.ensure_anim_path()
    import make_orchestrator as MO  # noqa: PLC0415

    with H.e2e_piece_scope("E2E_Dry") as name:
        rep = MO.run_make(name, "clean overhead katana cut", dossier="katana_kesa", dry_run=True, root=H.ROOT)
        assert rep["status"] == "pass"
        routes = json.loads((Path(H.ROOT) / "kit" / "knowledge" / "routes.json").read_text(encoding="utf-8"))
        expected_stages = routes["anim"]["stages"]
        assert [s["stage"] for s in rep["stages"]] == expected_stages


def test_f8_make_orchestrator_cpu_direct_run_with_e2e_prefix_and_cleanup() -> None:
    H.ensure_anim_path()
    import make_orchestrator as MO  # noqa: PLC0415
    import pipeline_guard as PG  # noqa: PLC0415

    with H.e2e_piece_scope("E2E_Make") as name:
        rep = MO.run_make(
            name,
            "clean overhead katana cut",
            dossier="katana_kesa",
            category="combat",
            engine="direct",
            candidates=1,
            skip_tools=("block", "look"),
            why="e2e tier1 fast cpu check",
            root=H.ROOT,
        )
        assert rep["status"] == "pass", f"make_orchestrator failed: {rep}"
        guard = PG.check_provenance(name, strict=False, root=H.ROOT)
        assert guard["status"] == "pass", f"pipeline_guard failed: {guard}"
    assert not (Path(H.BUILD_ANIM_DIR) / f"{name}.clip.json").exists()
    assert not (Path(H.VERIFY_MAKE_DIR) / f"{name}.json").exists()


def test_f8_pipeline_guard_enforces_vision_on_non_combat_categories(tmp_path: Path) -> None:
    H.ensure_anim_path()
    import pipeline_guard as PG  # noqa: PLC0415
    import r6_loco_synth as RLS  # noqa: PLC0415

    name = "E2E_NonCombatVision"
    clip_path = tmp_path / "build" / "animations" / f"{name}.clip.json"
    H.write_clip_json(RLS.synthesize_locomotion("run", name=name), clip_path)
    H.write_dummy_visual_artifacts(tmp_path / "build" / "animations", name)

    rec = H.make_valid_make_record(
        name,
        clip_path,
        category="acrobatic",
        vision_overall=42.0,
        vision_gate="FAIL",
        vision_flags=["HIP_HINGE_GAP"],
        root=tmp_path,
    )
    make_path = tmp_path / ".verify" / "make" / f"{name}.json"
    make_path.parent.mkdir(parents=True, exist_ok=True)
    make_path.write_text(json.dumps(rec, indent=1), encoding="utf-8")

    rep = PG.check_provenance(name, strict=True, root=str(tmp_path))
    assert rep["status"] == "fail", "M1/M3 contract forbids non-combat vision_gate=='FAIL' bypass"


# ---------------------------------------------------------------------------
# F9: Multi-category generation & Roblox / GLB export parity (5 tests)
# ---------------------------------------------------------------------------


def test_f9_export_clip_glb_and_read_glb_roundtrip(tmp_path: Path) -> None:
    H.ensure_anim_path()
    import clip as C  # noqa: PLC0415
    import export_clip as EC  # noqa: PLC0415
    import r6_loco_synth as RLS  # noqa: PLC0415

    clip = RLS.synthesize_locomotion("run")
    rig = C.load_rig("R6", root=H.ROOT)
    glb_path = tmp_path / "run.glb"
    meta = EC.glb(clip, rig, str(glb_path))
    assert glb_path.is_file()
    assert meta["frames"] == len(clip["times"])

    doc, blob = EC.read_glb(str(glb_path))
    node_names = {n["name"] for n in doc.get("nodes", []) if "name" in n}
    assert set(H.R6_JOINTS) <= node_names
    assert len(blob) > 0


def test_f9_lune_clip_of_folds_r6_clip_cleanly(tmp_path: Path) -> None:
    H.ensure_anim_path()
    import motionbricks_bridge as MB  # noqa: PLC0415

    soma = MB.synthesize_soma_inbetween({"kind": "walk", "duration": 0.6}, fps=60)
    r15_clip = MB.soma_to_r15_clip(soma, name="E2E_FoldR15", root=H.ROOT)
    in_path = H.write_clip_json(r15_clip, tmp_path / "in_r15.clip.json")
    out_path = tmp_path / "folded.clip.json"
    proc = H.run_cmd(["lune", "run", "kit/anim/clip_of.luau", in_path, str(out_path), "R6"], timeout=20)
    assert proc.returncode == 0, proc.stderr
    assert out_path.is_file()
    H.assert_canonical_r6_clip(H.read_clip_json(out_path), min_frames=20)


def test_f9_lune_model_from_clip_produces_valid_keyframe_sequence(tmp_path: Path) -> None:
    H.ensure_anim_path()
    import r6_native_synth as RNS  # noqa: PLC0415

    clip = RNS.synthesize_native_r6("overhead_cleave", r6_backend="cpu", root=H.ROOT)["clip"]
    clip_path = H.write_clip_json(clip, tmp_path / "cleave.clip.json")
    res = H.run_lune_kfs_parity(clip_path, tmp_path, rig_name="R6")

    assert res["ok"] is True
    assert res["className"] == "KeyframeSequence"
    n_t = len(clip["times"])
    assert n_t <= res["keyframes"] <= n_t + len(clip.get("events", []))
    assert set(H.R6_JOINTS) <= set(res["poseNames"]), f"Missing R6 poseNames: {res['poseNames']}"
    assert len(res["issues"]) == 0


def test_f9_multi_category_r6_synthesis_covers_required_categories() -> None:
    H.ensure_anim_path()
    import motionbricks_bridge as MB  # noqa: PLC0415
    import r6_loco_synth as RLS  # noqa: PLC0415
    import r6_native_synth as RNS  # noqa: PLC0415

    clips = {
        "dodge_roll": RNS.synthesize_native_r6("dodge_dash", r6_backend="cpu", root=H.ROOT)["clip"],
        "locomotion": RLS.synthesize_locomotion("fast_sprint"),
        "combat": RNS.synthesize_native_r6("diagonal_kesa", r6_backend="cpu", root=H.ROOT)["clip"],
        "acrobatic": RNS.synthesize_native_r6("roundhouse_kick", r6_backend="cpu", root=H.ROOT)["clip"],
        "idle_emote": MB.soma_to_r6_controllers(
            MB.synthesize_soma_inbetween({"kind": "idle", "duration": 1.0}, fps=60),
            name="E2E_Idle",
            loop=True,
            backend="cpu",
            root=H.ROOT,
        ),
    }
    for cat, clip in clips.items():
        H.assert_canonical_r6_clip(clip, min_frames=12)


def test_f9_export_clip_cli_writes_glb_and_gltf(tmp_path: Path) -> None:
    H.ensure_anim_path()
    import r6_loco_synth as RLS  # noqa: PLC0415

    in_path = H.write_clip_json(RLS.synthesize_locomotion("sprint"), tmp_path / "sprint.clip.json")
    out_glb = tmp_path / "sprint.glb"
    proc = H.run_cli(["kit/anim/export_clip.py", in_path, str(out_glb), "--gltf"], timeout=20)
    assert proc.returncode == 0, proc.stderr
    assert out_glb.is_file()
    out_gltf = tmp_path / "sprint.gltf"
    assert out_gltf.is_file()
    doc = json.loads(out_gltf.read_text(encoding="utf-8"))
    assert doc["asset"]["version"] == "2.0"


# ---------------------------------------------------------------------------
# F10: Opaque-box E2E runner invariants, route_card check & locked files (5 tests)
# ---------------------------------------------------------------------------


def test_f10_route_card_check_cli_passes_with_zero_problems() -> None:
    proc = H.run_cli(["kit/anim/route_card.py", "check", "--json"], timeout=20)
    assert proc.returncode == 0, proc.stdout
    rep = H.parse_json_output(proc.stdout)
    assert rep["status"] == "pass"
    assert rep["problems"] == []


def test_f10_locked_files_have_zero_git_diff() -> None:
    proc = H.run_cmd(["git", "diff", "--", *H.LOCKED_FILES], timeout=20)
    assert proc.returncode == 0
    assert proc.stdout.strip() == "", f"Locked files modified:\n{proc.stdout}"
    stat = H.run_cmd(["git", "status", "--porcelain", "--", *H.LOCKED_FILES], timeout=20)
    assert stat.returncode == 0
    assert stat.stdout.strip() == ""


def test_f10_user_uploaded_directory_absent_and_clean() -> None:
    assert not os.path.exists(os.path.join(H.ROOT, ".user_uploaded"))
    stat = H.run_cmd(["git", "status", "--porcelain", "--", ".user_uploaded"], timeout=20)
    assert stat.returncode == 0
    assert stat.stdout.strip() == ""


def test_f10_test_anim_route_text_problems_empty() -> None:
    import test_anim_route_text as ART  # noqa: PLC0415

    problems = ART.route_text_problems(H.ROOT)
    assert problems == [], f"Route text problems detected: {problems}"


def test_f10_e2e_test_files_comply_with_run_py_conventions() -> None:
    forbidden = chr(117) + "nittest"
    py_dir = Path(H.HERE)
    for tier in range(1, 5):
        p = py_dir / f"test_e2e_anim_t{tier}.py"
        if p.is_file():
            txt = p.read_text(encoding="utf-8")
            assert forbidden not in txt, f"{p.name} must not contain {forbidden!r}"
            assert "\ndef test_" in txt or txt.startswith("def test_")
