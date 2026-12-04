"""test_e2e_anim_t2.py — Tier 2 Boundary, Corner & Negative Regression Suite (F1-F10, 52 tests).

Tests invalid inputs, boundary lengths, category mismatches, baseline defective DodgeRoll
rejection, loved_lib bad-vs-love discrimination, tampered provenance, and locked-file guards.
"""

from __future__ import annotations

import json
import os
from pathlib import Path

import pytest

import e2e_helpers as H


# ---------------------------------------------------------------------------
# F1: anim_vision.py & validate_r6.py boundary/negative tests (6 tests)
# ---------------------------------------------------------------------------


def test_f1_anim_vision_rejects_floating_zero_contact_locomotion() -> None:
    H.ensure_anim_path()
    import anim_vision as AV  # noqa: PLC0415
    import validate_r6 as VR  # noqa: PLC0415

    floating = H.make_floating_r6_clip()
    v_rep = AV.score_clip(floating, category="locomotion", clip_name="E2E_Float")
    assert v_rep["gate"] == "FAIL", f"Floating locomotion clip should FAIL anim_vision: {v_rep}"
    r_rep = VR.validate_clip(floating, category="locomotion", root=H.ROOT)
    assert r_rep["pass"] is False


def test_f1_anim_vision_rejects_detached_splayed_arms() -> None:
    H.ensure_anim_path()
    import anim_vision as AV  # noqa: PLC0415

    splayed = H.make_detached_splayed_clip()
    rep = AV.score_clip(splayed, category="combat", clip_name="E2E_Splay")
    assert rep["overall"] <= 52.0
    assert rep["gate"] == "FAIL"
    assert any("SPLAY" in f or "DETACH" in f for f in rep["flags"])


def test_f1_anim_vision_flags_dead_tail_clip_in_acrobatic() -> None:
    H.ensure_anim_path()
    import anim_vision as AV  # noqa: PLC0415

    dead = H.make_dead_tail_clip()
    rep = AV.score_clip(dead, category="acrobatic", clip_name="E2E_DeadTail")
    assert rep["diagnostics"]["dead_tail_ratio"] > 0.40
    assert rep["gate"] != "PASS"


def test_f1_validate_r6_rejects_non_r6_rig() -> None:
    H.ensure_anim_path()
    import validate_r6 as VR  # noqa: PLC0415

    r15 = H.make_non_r6_clip()
    with pytest.raises(ValueError):
        VR.validate_clip(r15, root=H.ROOT)


def test_f1_anim_vision_rejects_unknown_category_and_cli_exits_nonzero(tmp_path: Path) -> None:
    H.ensure_anim_path()
    import anim_vision as AV  # noqa: PLC0415

    clip = H.make_detached_splayed_clip()
    with pytest.raises(ValueError):
        AV.score_clip(clip, category="invalid_e2e_category")

    bad_path = H.write_clip_json(clip, tmp_path / "splayed.clip.json")
    p_fail = H.run_cli(["kit/anim/anim_vision.py", "score", bad_path], timeout=20)
    assert p_fail.returncode == 1

    p_usage = H.run_cli(["kit/anim/anim_vision.py", "score"], timeout=20)
    assert p_usage.returncode == 2


def test_f1_validate_r6_allows_inward_tuck_acrobatic_vs_floating_non_tumble() -> None:
    H.ensure_anim_path()
    import validate_r6 as VR  # noqa: PLC0415

    floating = H.make_floating_r6_clip()
    rep_float = VR.validate_clip(floating, category="locomotion", root=H.ROOT)
    assert rep_float["pass"] is False

    loved_roll = H.loved_clip_or_skip("s15259391918_6")
    rep_roll = VR.validate_clip(loved_roll, category="acrobatic", root=H.ROOT)
    assert rep_roll["pass"] is True


# ---------------------------------------------------------------------------
# F2: Critics, Dossiers, Gates & pipeline_guard.py negative tests (6 tests)
# ---------------------------------------------------------------------------


def test_f2_pipeline_guard_strict_rejects_sha256_tampering(tmp_path: Path) -> None:
    H.ensure_anim_path()
    import pipeline_guard as PG  # noqa: PLC0415
    import r6_native_synth as RNS  # noqa: PLC0415

    name = "E2E_Tampered"
    clip = RNS.synthesize_native_r6("overhead_cleave", name=name, r6_backend="cpu")["clip"]
    clip_path = tmp_path / "build" / "animations" / f"{name}.clip.json"
    H.write_clip_json(clip, clip_path)
    rec = H.make_valid_make_record(name, clip_path, category="combat", root=tmp_path)
    make_path = tmp_path / ".verify" / "make" / f"{name}.json"
    make_path.parent.mkdir(parents=True, exist_ok=True)
    make_path.write_text(json.dumps(rec, indent=1), encoding="utf-8")

    # Mutate clip after provenance stamp
    clip["name"] = "TamperedName"
    H.write_clip_json(clip, clip_path)

    rep = PG.check_provenance(name, strict=True, root=str(tmp_path))
    assert rep["status"] == "fail"
    assert any("hash mismatch" in f for f in rep["failures"])


def test_f2_pipeline_guard_strict_rejects_missing_visual_review(tmp_path: Path) -> None:
    H.ensure_anim_path()
    import pipeline_guard as PG  # noqa: PLC0415
    import r6_native_synth as RNS  # noqa: PLC0415

    name = "E2E_NoVisual"
    clip = RNS.synthesize_native_r6("overhead_cleave", name=name, r6_backend="cpu")["clip"]
    clip_path = tmp_path / "build" / "animations" / f"{name}.clip.json"
    H.write_clip_json(clip, clip_path)
    rec = H.make_valid_make_record(name, clip_path, include_visual_review=False, root=tmp_path)
    make_path = tmp_path / ".verify" / "make" / f"{name}.json"
    make_path.parent.mkdir(parents=True, exist_ok=True)
    make_path.write_text(json.dumps(rec, indent=1), encoding="utf-8")

    rep = PG.check_provenance(name, strict=True, root=str(tmp_path))
    assert rep["status"] == "fail"


def test_f2_pipeline_guard_strict_rejects_high_artifact_cost_and_low_motion_critic(tmp_path: Path) -> None:
    H.ensure_anim_path()
    import pipeline_guard as PG  # noqa: PLC0415
    import r6_native_synth as RNS  # noqa: PLC0415

    name = "E2E_BadJudges"
    clip = RNS.synthesize_native_r6("overhead_cleave", name=name, r6_backend="cpu")["clip"]
    clip_path = tmp_path / "build" / "animations" / f"{name}.clip.json"
    H.write_clip_json(clip, clip_path)
    rec = H.make_valid_make_record(
        name,
        clip_path,
        artifact_cost=0.62,
        motion_critic_score=0.21,
        engine="hymotion",
        root=tmp_path,
    )
    make_path = tmp_path / ".verify" / "make" / f"{name}.json"
    make_path.parent.mkdir(parents=True, exist_ok=True)
    make_path.write_text(json.dumps(rec, indent=1), encoding="utf-8")

    rep = PG.check_provenance(name, strict=True, root=str(tmp_path))
    assert rep["status"] == "fail"
    joined = " | ".join(rep["failures"])
    assert "artifact cost" in joined
    assert "motion_critic" in joined


def test_f2_pipeline_guard_strict_rejects_failed_vision_in_all_categories(tmp_path: Path) -> None:
    H.ensure_anim_path()
    import pipeline_guard as PG  # noqa: PLC0415
    import r6_loco_synth as RLS  # noqa: PLC0415

    for cat in ("locomotion", "acrobatic", "idle_emote"):
        name = f"E2E_Fail_{cat}"
        clip_path = tmp_path / "build" / "animations" / f"{name}.clip.json"
        H.write_clip_json(RLS.synthesize_locomotion("walk", name=name), clip_path)
        H.write_dummy_visual_artifacts(tmp_path / "build" / "animations", name)
        rec = H.make_valid_make_record(
            name,
            clip_path,
            category=cat,
            vision_overall=40.0,
            vision_gate="FAIL",
            vision_flags=["FOOT_SLIDE"],
            root=tmp_path,
        )
        make_path = tmp_path / ".verify" / "make" / f"{name}.json"
        make_path.parent.mkdir(parents=True, exist_ok=True)
        make_path.write_text(json.dumps(rec, indent=1), encoding="utf-8")

        rep = PG.check_provenance(name, strict=True, root=str(tmp_path))
        assert rep["status"] == "fail", f"Category {cat!r} bypassed vision_gate == 'FAIL'"
        assert "vision" in " ".join(rep["failures"]).lower(), f"Expected vision failure in {rep['failures']}"


def test_f2_proc_gates_rejects_frozen_statue_clip() -> None:
    H.ensure_anim_path()
    import proc_gates as PG  # noqa: PLC0415

    rest = H.make_rest_r6_clip(n_frames=45)
    res = PG.check(rest, category="idle")
    assert res["statue"]["pass"] is False
    assert res["pass"] is False


def test_f2_owner_faults_catches_stilts_and_arm_only_and_missing_dossier() -> None:
    H.ensure_anim_path()
    import owner_faults as OF  # noqa: PLC0415

    bad_cut = H.make_synthetic_cut_with_faults()
    found = OF.faults(bad_cut)
    fault_names = {f["fault"] for f in found}
    assert "stilts" in fault_names
    assert "arm-only" in fault_names

    p = H.run_cli(["kit/anim/proc_dossier.py", "check", "nonexistent_e2e_dossier_999"], timeout=20)
    assert p.returncode == 1


# ---------------------------------------------------------------------------
# F3: Baseline DodgeRoll rejection & loved_lib bad vs love regression (5 tests)
# ---------------------------------------------------------------------------


def test_f3_baseline_dodgeroll_rejected_by_anim_vision() -> None:
    H.ensure_anim_path()
    import anim_vision as AV  # noqa: PLC0415

    baseline = H.load_baseline_dodgeroll_clip()
    rep = AV.score_clip(baseline, category="acrobatic", clip_name="DodgeRoll_Baseline")
    assert rep["gate"] == "FAIL", f"Defective baseline DodgeRoll falsely passed anim_vision: {rep}"


def test_f3_baseline_dodgeroll_rejected_by_validate_r6() -> None:
    H.ensure_anim_path()
    import validate_r6 as VR  # noqa: PLC0415

    baseline = H.load_baseline_dodgeroll_clip()
    rep = VR.validate_clip(baseline, category="acrobatic", root=H.ROOT)
    assert rep["pass"] is False, f"Defective baseline DodgeRoll falsely passed validate_r6: {rep}"


def test_f3_baseline_dodgeroll_rejected_by_pipeline_guard_strict(tmp_path: Path) -> None:
    H.ensure_anim_path()
    import anim_vision as AV  # noqa: PLC0415
    import pipeline_guard as PG  # noqa: PLC0415

    baseline = H.load_baseline_dodgeroll_clip()
    v_rep = AV.score_clip(baseline, category="acrobatic", clip_name="DodgeRoll_Baseline")
    name = "E2E_BaselineReject"
    clip_path = tmp_path / "build" / "animations" / f"{name}.clip.json"
    H.write_clip_json(baseline, clip_path)
    H.write_dummy_visual_artifacts(tmp_path / "build" / "animations", name)
    rec = H.make_valid_make_record(
        name,
        clip_path,
        category="acrobatic",
        vision_overall=float(v_rep["overall"]),
        vision_gate=str(v_rep["gate"]),
        vision_flags=list(v_rep["flags"]),
        root=tmp_path,
    )
    make_path = tmp_path / ".verify" / "make" / f"{name}.json"
    make_path.parent.mkdir(parents=True, exist_ok=True)
    make_path.write_text(json.dumps(rec, indent=1), encoding="utf-8")

    g_rep = PG.check_provenance(name, strict=True, root=str(tmp_path))
    assert g_rep["status"] == "fail"
    assert "vision" in " ".join(g_rep["failures"]).lower(), f"Expected vision failure in {g_rep['failures']}"


def test_f3_loved_lib_bad_clips_discriminated_against_loved_parkour_roll() -> None:
    H.ensure_anim_path()
    import anim_vision as AV  # noqa: PLC0415
    import owner_judge as OJ  # noqa: PLC0415

    roll = H.loved_clip_or_skip("s15259391918_6")
    bad_run = H.loved_clip_or_skip("d1595359_0_1")
    bad_walk = H.loved_clip_or_skip("d1881301_0_1")

    model = OJ.load(os.path.join(H.ROOT, OJ.MODEL))
    roll_v = AV.score_clip(roll, category="acrobatic")
    assert roll_v["gate"] != "FAIL"
    assert AV.score_clip(bad_run, category="locomotion", clip_name="d1595359_0_1")["gate"] != "PASS"
    assert AV.score_clip(bad_walk, category="locomotion", clip_name="d1881301_0_1")["gate"] != "PASS"
    assert OJ.score(roll, model=model) >= OJ.score(bad_run, model=model)
    assert OJ.score(roll, model=model) >= OJ.score(bad_walk, model=model)


def test_f3_loved_lib_unknown_id_raises_error() -> None:
    H.ensure_anim_path()
    import loved_lib as LL  # noqa: PLC0415

    if not LL.available():
        pytest.skip("loved_lib dataset not available")
    with pytest.raises((FileNotFoundError, KeyError, OSError)):
        LL.loved_clip("e2e_nonexistent_clip_id_00000")


# ---------------------------------------------------------------------------
# F4: Approach A boundary & negative cases (5 tests)
# ---------------------------------------------------------------------------


def test_f4_smpl_retarget_rejects_missing_and_malformed_inputs(tmp_path: Path) -> None:
    H.ensure_anim_path()
    import smpl_retarget as SR  # noqa: PLC0415

    with pytest.raises((FileNotFoundError, OSError)):
        SR.load_smpl_motion(str(tmp_path / "does_not_exist.npz"))

    bad_json = tmp_path / "bad_smpl.json"
    bad_json.write_text("{not valid json", encoding="utf-8")
    with pytest.raises((ValueError, json.JSONDecodeError)):
        SR.load_smpl_motion(str(bad_json))


def test_f4_smpl_retarget_handles_minimal_three_frame_input() -> None:
    H.ensure_anim_path()
    import smpl_retarget as SR  # noqa: PLC0415

    smpl = H.make_synthetic_smpl_walk(n_frames=3, fps=30.0)
    clip = SR.retarget_smpl_to_clip(smpl, rig="R6", name="E2E_MinSMPL", backend="cpu", root=H.ROOT)
    H.assert_canonical_r6_clip(clip, min_frames=2)


def test_f4_motionbricks_tier0_empty_keys_returns_finite_sequence() -> None:
    H.ensure_anim_path()
    import motionbricks_bridge as MB  # noqa: PLC0415

    soma = MB.synthesize_soma_inbetween({"keys": [], "duration": 0.4}, fps=30)
    assert soma["positions"].shape[0] >= 2
    assert soma["positions"].shape[1:] == (30, 3)


def test_f4_hymotion_bridge_cli_missing_out_and_unavailable_cache(tmp_path: Path) -> None:
    H.ensure_anim_path()
    import hymotion_bridge as HB  # noqa: PLC0415

    p = H.run_cli(["kit/anim/hymotion_bridge.py", "generate", "run forward"], timeout=20)
    assert p.returncode == 2

    empty_cache = str(tmp_path / "empty_hymotion_cache")
    env_info = HB.check_environment(cache_dir=empty_cache)
    assert env_info["ready"] is False
    assert env_info["weights_present"] is False

    res = HB.generate_motion("run forward", str(tmp_path / "unavail.clip.json"), cache_dir=empty_cache, root=H.ROOT)
    assert res.get("status") == "unavailable"


def test_f4_smpl_retarget_cli_missing_out_returns_exit_2(tmp_path: Path) -> None:
    dummy = tmp_path / "dummy.json"
    dummy.write_text("{}", encoding="utf-8")
    proc = H.run_cli(["kit/anim/smpl_retarget.py", str(dummy)], timeout=20)
    assert proc.returncode == 2


# ---------------------------------------------------------------------------
# F5: Approach B boundary & negative cases (5 tests)
# ---------------------------------------------------------------------------


def test_f5_r6_loco_synth_rejects_unknown_preset() -> None:
    H.ensure_anim_path()
    import r6_loco_synth as RLS  # noqa: PLC0415

    with pytest.raises(ValueError):
        RLS.synthesize_locomotion("teleport_invalid_preset")


def test_f5_r6_loco_synth_extreme_overrides_stay_finite_and_normalized() -> None:
    H.ensure_anim_path()
    import r6_loco_synth as RLS  # noqa: PLC0415

    clip = RLS.synthesize_locomotion("fast_sprint", overrides={"speed": 42.0, "lean": 42.0, "arm_fwd": 90.0})
    H.assert_canonical_r6_clip(clip, min_frames=20)


def test_f5_r6_native_synth_missing_blend_raises_and_prompt_fallback(tmp_path: Path) -> None:
    H.ensure_anim_path()
    import r6_native_synth as RNS  # noqa: PLC0415

    with pytest.raises(FileNotFoundError):
        RNS.synthesize_native_r6("overhead_cleave", r6_backend="blender", root=str(tmp_path))

    res = RNS.synthesize_native_r6("custom agile spin cut", r6_backend="cpu", root=H.ROOT)
    H.assert_canonical_r6_clip(res["clip"], min_frames=16)


def test_f5_action_director_handles_empty_prompt_and_cli_missing_out() -> None:
    H.ensure_anim_path()
    import action_director as AD  # noqa: PLC0415

    intent = AD.parse_intent("")
    assert isinstance(intent, dict) and "rig" in intent

    proc = H.run_cli(["kit/anim/action_director.py", "katana slash"], timeout=20)
    assert proc.returncode == 2


def test_f5_r6_native_synth_blocking_clip_sets_stepped_flag() -> None:
    H.ensure_anim_path()
    import r6_native_synth as RNS  # noqa: PLC0415

    res = RNS.synthesize_native_r6("overhead_cleave", r6_backend="cpu", blocking_clip=True, root=H.ROOT)
    clip = res["clip"]
    assert clip.get("stepped") is True
    H.assert_canonical_r6_clip(clip, min_frames=6)


# ---------------------------------------------------------------------------
# F6: Approach C boundary & negative cases (5 tests)
# ---------------------------------------------------------------------------


def test_f6_r6_traj_opt_rejects_one_frame_or_empty_seed() -> None:
    H.ensure_anim_path()
    import r6_traj_opt as RTO  # noqa: PLC0415

    fn = getattr(RTO, "optimize_r6_trajectory", None) or getattr(RTO, "optimize_clip", None)
    assert callable(fn)
    with pytest.raises((ValueError, KeyError, TypeError)):
        fn(H.make_one_frame_clip(), category="acrobatic", root=H.ROOT)


def test_f6_r6_traj_opt_rejects_non_r6_rig() -> None:
    H.ensure_anim_path()
    import r6_traj_opt as RTO  # noqa: PLC0415

    fn = getattr(RTO, "optimize_r6_trajectory", None) or getattr(RTO, "optimize_clip", None)
    with pytest.raises((ValueError, KeyError)):
        fn(H.make_non_r6_clip(), category="combat", root=H.ROOT)


def test_f6_r6_traj_opt_minimal_iteration_budget_remains_valid() -> None:
    H.ensure_anim_path()
    import r6_native_synth as RNS  # noqa: PLC0415
    import r6_traj_opt as RTO  # noqa: PLC0415

    seed = RNS.synthesize_native_r6("dodge_dash", r6_backend="cpu", root=H.ROOT)["clip"]
    fn = getattr(RTO, "optimize_r6_trajectory", None) or getattr(RTO, "optimize_clip", None)
    clip = fn(seed, category="acrobatic", max_iters=1, root=H.ROOT)
    H.assert_canonical_r6_clip(clip, min_frames=12)


def test_f6_r6_traj_opt_cli_help_and_missing_args_exit_cleanly() -> None:
    p_help = H.run_cli(["kit/anim/r6_traj_opt.py", "--help"], timeout=20)
    assert p_help.returncode == 0
    p_err = H.run_cli(["kit/anim/r6_traj_opt.py"], timeout=20)
    assert p_err.returncode != 0


def test_f6_r6_traj_opt_never_outputs_nan_on_adversarial_seed() -> None:
    H.ensure_anim_path()
    import r6_traj_opt as RTO  # noqa: PLC0415

    fn = getattr(RTO, "optimize_r6_trajectory", None) or getattr(RTO, "optimize_clip", None)
    assert callable(fn)
    for seed in (H.make_dead_tail_clip(), H.make_detached_splayed_clip()):
        clip = fn(seed, category="acrobatic", root=H.ROOT)
        H.assert_canonical_r6_clip(clip, min_frames=20)
        assert clip["joints"] != seed["joints"], "r6_traj_opt must not return an unmodified adversarial seed"


# ---------------------------------------------------------------------------
# F7: Prototype & rendering negative/boundary cases (5 tests)
# ---------------------------------------------------------------------------


def test_f7_visual_review_missing_clip_exits_nonzero(tmp_path: Path) -> None:
    proc = H.run_cli(
        ["kit/anim/visual_review.py", str(tmp_path / "missing.clip.json"), "--gif", str(tmp_path / "out.gif")],
        timeout=20,
    )
    assert proc.returncode != 0


def test_f7_anim_vision_compare_identical_clips_returns_tie() -> None:
    H.ensure_anim_path()
    import anim_vision as AV  # noqa: PLC0415
    import r6_loco_synth as RLS  # noqa: PLC0415

    clip = RLS.synthesize_locomotion("walk")
    res = AV.compare_clips(clip, clip)
    assert res["winner"] == "TIE"
    assert res["overall_delta"] == 0.0


def test_f7_silhouette_gate_rejects_identical_clone_candidates() -> None:
    H.ensure_anim_path()
    import r6_native_synth as RNS  # noqa: PLC0415
    import silhouette_gate as SG  # noqa: PLC0415

    clip = RNS.synthesize_native_r6("overhead_cleave", r6_backend="cpu", root=H.ROOT)["clip"]
    res = SG.check_candidate_diversity([clip, clip], rig="R6")
    assert res["status"] == "fail"
    assert any("cousin_clone" in p for p in res["problems"])


def test_f7_anim_vision_cli_compare_missing_second_clip_exits_2(tmp_path: Path) -> None:
    H.ensure_anim_path()
    import r6_loco_synth as RLS  # noqa: PLC0415

    c1 = H.write_clip_json(RLS.synthesize_locomotion("walk"), tmp_path / "walk.clip.json")
    proc = H.run_cli(["kit/anim/anim_vision.py", "compare", c1], timeout=20)
    assert proc.returncode == 2


def test_f7_prototype_renders_are_nonempty_valid_images() -> None:
    proto_root = Path(H.PROTOTYPES_DIR)
    assert proto_root.is_dir(), f"M2 deliverable missing: {proto_root}"

    approaches = H.collect_prototype_approaches(proto_root)
    assert len(approaches) >= 2, (
        f"Expected >= 2 distinct rendered approach directories in {proto_root}, found {list(approaches.keys())}"
    )
    gifs: list[Path] = []
    strips: list[Path] = []
    visions: list[Path] = []
    for approach_name, cats in approaches.items():
        missing = set(H.PROTOTYPE_CATEGORIES) - set(cats.keys())
        assert not missing, f"Approach {approach_name!r} missing rendered bundles for: {sorted(missing)}"
        for bundle in cats.values():
            gifs.append(bundle["gif"])
            strips.append(bundle["strip"])
            visions.append(bundle["vision"])

    assert len(gifs) >= 10 and len(strips) >= 10 and len(visions) >= 10
    for g in gifs:
        assert g.stat().st_size > 1024 and g.read_bytes()[:6] in (b"GIF87a", b"GIF89a")
    for img in strips + visions:
        assert img.stat().st_size > 1024 and img.read_bytes()[:8] == b"\x89PNG\r\n\x1a\n"


# ---------------------------------------------------------------------------
# F8: Orchestrator & stylize/polish boundary/negative cases (5 tests)
# ---------------------------------------------------------------------------


def test_f8_stylize_r6_rejects_unknown_preset() -> None:
    H.ensure_anim_path()
    import r6_loco_synth as RLS  # noqa: PLC0415
    import stylize_r6 as SR6  # noqa: PLC0415

    clip = RLS.synthesize_locomotion("walk")
    with pytest.raises(ValueError):
        SR6.stylize_clip(clip, preset="invalid_stylize_preset", root=H.ROOT)


def test_f8_stylize_r6_is_idempotent_on_already_stylized_clip() -> None:
    H.ensure_anim_path()
    import r6_loco_synth as RLS  # noqa: PLC0415
    import r6_native_synth as RNS  # noqa: PLC0415
    import stylize_r6 as SR6  # noqa: PLC0415

    raw_act = RNS.synthesize_native_r6("diagonal_kesa", r6_backend="cpu", root=H.ROOT)["clip"]
    raw_loco = RLS.synthesize_locomotion("fast_sprint")
    for raw, preset in ((raw_act, "action"), (raw_loco, "locomotion")):
        once = SR6.stylize_clip(raw, preset=preset, root=H.ROOT)
        twice = SR6.stylize_clip(once, preset=preset, root=H.ROOT)
        assert once["times"] == twice["times"]
        assert once["joints"] == twice["joints"], f"stylize_clip({preset!r}) mutated joints on second pass"


def test_f8_combat_polish_handles_short_and_unarmed_clips_safely() -> None:
    H.ensure_anim_path()
    import combat_polish as CP  # noqa: PLC0415
    import r6_native_synth as RNS  # noqa: PLC0415

    one = H.make_one_frame_clip()
    out_one = CP.retime_combat(one)
    assert len(out_one["times"]) == 1

    kick = RNS.synthesize_native_r6("roundhouse_kick", r6_backend="cpu", root=H.ROOT)["clip"]
    out_kick = CP.retime_combat(kick, {"weight": "light"})
    H.assert_canonical_r6_clip(out_kick, min_frames=10)


def test_f8_make_orchestrator_blocks_protected_gate_skip_without_unsafe_flag() -> None:
    H.ensure_anim_path()
    import make_orchestrator as MO  # noqa: PLC0415

    with pytest.raises(ValueError):
        MO.run_make(
            "E2E_BlockedSkip",
            "test protected gate skip",
            dossier="katana_kesa",
            skip_tools=("vision",),
            why="attempt unsafe skip",
            dry_run=True,
            root=H.ROOT,
        )


def test_f8_make_orchestrator_requires_why_and_nonempty_brief() -> None:
    H.ensure_anim_path()
    import make_orchestrator as MO  # noqa: PLC0415

    with pytest.raises(ValueError):
        MO.run_make("E2E_NoWhy", "valid brief", skip_tools=("look",), why="", dry_run=True, root=H.ROOT)

    with pytest.raises(ValueError):
        MO.run_make("E2E_NoBrief", "", dry_run=True, root=H.ROOT)


# ---------------------------------------------------------------------------
# F9: Export & Lune boundary/negative cases (5 tests)
# ---------------------------------------------------------------------------


def test_f9_export_clip_cli_rejects_non_r6_rig(tmp_path: Path) -> None:
    in_path = H.write_clip_json(H.make_non_r6_clip(), tmp_path / "r15.clip.json")
    out_glb = tmp_path / "r15.glb"
    proc = H.run_cli(["kit/anim/export_clip.py", in_path, str(out_glb)], timeout=20)
    assert proc.returncode != 0
    assert not out_glb.exists()


def test_f9_export_clip_read_glb_rejects_corrupt_binary(tmp_path: Path) -> None:
    H.ensure_anim_path()
    import export_clip as EC  # noqa: PLC0415

    bad = tmp_path / "corrupt.glb"
    bad.write_bytes(b"NOT_A_GLB_FILE_123456")
    with pytest.raises((ValueError, Exception)):
        EC.read_glb(str(bad))


def test_f9_lune_clip_of_missing_input_exits_nonzero(tmp_path: Path) -> None:
    proc = H.run_cmd(
        ["lune", "run", "kit/anim/clip_of.luau", str(tmp_path / "missing.clip.json"), str(tmp_path / "out.json"), "R6"],
        timeout=20,
    )
    assert proc.returncode != 0


def test_f9_lune_model_from_clip_rejects_unfolded_r15_for_r6(tmp_path: Path) -> None:
    in_path = H.write_clip_json(H.make_non_r6_clip(), tmp_path / "r15.clip.json")
    res = H.run_lune_kfs_parity(in_path, tmp_path, rig_name="R6")
    assert res["ok"] is False
    assert len(res["issues"]) >= 1


def test_f9_export_clip_minimal_two_frame_r6_glb_valid(tmp_path: Path) -> None:
    H.ensure_anim_path()
    import clip as C  # noqa: PLC0415
    import export_clip as EC  # noqa: PLC0415

    two = H.make_rest_r6_clip(name="E2E_Two", n_frames=2)
    rig = C.load_rig("R6", root=H.ROOT)
    glb_path = tmp_path / "two.glb"
    meta = EC.glb(two, rig, str(glb_path))
    assert meta["frames"] == 2
    doc, blob = EC.read_glb(str(glb_path))
    assert len(doc["animations"]) == 1
    assert len(blob) > 0


# ---------------------------------------------------------------------------
# F10: Registry, route_card & locked-file negative/boundary checks (5 tests)
# ---------------------------------------------------------------------------


def test_f10_route_card_detects_out_of_sync_card_in_tmp(tmp_path: Path) -> None:
    H.ensure_anim_path()
    import route_card as RC  # noqa: PLC0415

    stale_card = tmp_path / "ROUTE_CARD.md"
    stale_card.write_text("# Stale Route Card\n", encoding="utf-8")
    rep = RC.check(card_path=str(stale_card), root=H.ROOT)
    assert rep["status"] == "fail"
    assert any("out of sync" in p for p in rep["problems"])


def test_f10_route_card_detects_missing_tool_in_tmp_routes(tmp_path: Path) -> None:
    H.ensure_anim_path()
    import route_card as RC  # noqa: PLC0415

    routes = json.loads((Path(H.ROOT) / "kit" / "knowledge" / "routes.json").read_text(encoding="utf-8"))
    routes["anim"]["registry"]["e2e_fake_cmd"] = {
        "stage": "gates",
        "tools": ["kit/anim/nonexistent_e2e_tool_999.py"],
        "default": False,
        "status": "active",
    }
    bad_routes = tmp_path / "routes.json"
    bad_routes.write_text(json.dumps(routes, indent=1), encoding="utf-8")
    rep = RC.check(routes_path=str(bad_routes), root=H.ROOT)
    assert rep["status"] == "fail"
    assert any("nonexistent_e2e_tool_999.py" in p for p in rep["problems"])


def test_f10_route_text_detects_dead_kit_anim_command() -> None:
    import test_anim_route_text as ART  # noqa: PLC0415

    cmd_txt = Path(ART.CMD).read_text(encoding="utf-8")
    v32_txt = Path(ART.CMD_V32).read_text(encoding="utf-8")
    subs = ART.subcommands(cmd_txt, v32_txt)
    assert ART.unknown("Run `kit anim e2e_dead_subcommand_xyz` now.", subs) == ["e2e_dead_subcommand_xyz"]


def test_f10_locked_files_not_staged_or_untracked() -> None:
    proc = H.run_cmd(["git", "diff", "--cached", "--", *H.LOCKED_FILES], timeout=20)
    assert proc.returncode == 0
    assert proc.stdout.strip() == ""


def test_f10_e2e_piece_scope_refuses_non_e2e_cleanup_and_preserves_dodgeroll() -> None:
    for bad_name in ("DodgeRoll", "E2E", "E2E_"):
        with pytest.raises(ValueError):
            H.cleanup_e2e_piece(bad_name)
    assert Path(H.BUILD_ANIM_DIR, "DodgeRoll.clip.json").exists() or any(
        "dodgeroll" in f.lower() for f in os.listdir(H.FIXTURES_DIR)
    )
