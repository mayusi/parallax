"""test_e2e_anim_t5.py — Tier 5 Adversarial Coverage Hardening Suite (29 tests).

Exercises white-box adversarial gate bypasses, CWD-independent critic/gate resolution,
malformed/static/non-unit/missing-joint validator boundaries, SMPL < 2 frame contracts,
full 5-deliverable export & render parity, prototype completeness, loop-seam & stylize
idempotency, trajectory optimization defect repair, orchestrator owner_stop/sidecar
hygiene, missing explicit --clip fast-fail, and locked files.
"""

from __future__ import annotations

import copy
import glob
import json
import os
import subprocess
import sys
from pathlib import Path

import numpy as np
import pytest
from PIL import Image, ImageChops

import e2e_helpers as H

KIT_PY_FILE_TIMEOUT = 1800


def _gif_has_multiframe_pixel_delta(gif_path: Path) -> tuple[int, bool]:
    with Image.open(gif_path) as im:
        n_frames = int(getattr(im, "n_frames", 1))
        if n_frames < 2:
            return n_frames, False
        im.seek(0)
        f0 = im.convert("RGB")
        for idx in range(1, n_frames):
            im.seek(idx)
            fk = im.convert("RGB")
            diff = ImageChops.difference(f0, fk)
            if diff.getbbox() is not None:
                return n_frames, True
        return n_frames, False


def test_t5_pipeline_guard_rejects_zero_byte_and_corrupt_visual_headers(tmp_path: Path) -> None:
    H.ensure_anim_path()
    import pipeline_guard as PG  # noqa: PLC0415
    import r6_native_synth as RNS  # noqa: PLC0415

    name = "E2E_T5_CorruptVis"
    clip = RNS.synthesize_native_r6("overhead_cleave", name=name, r6_backend="cpu", root=H.ROOT)["clip"]
    clip_path = tmp_path / "build" / "animations" / f"{name}.clip.json"
    H.write_clip_json(clip, clip_path)

    rec = H.make_valid_make_record(name, clip_path, category="combat", root=tmp_path)
    make_path = tmp_path / ".verify" / "make" / f"{name}.json"
    make_path.parent.mkdir(parents=True, exist_ok=True)
    make_path.write_text(json.dumps(rec, indent=1), encoding="utf-8")

    bdir = tmp_path / "build" / "animations"

    # 1. Zero-byte and junk visual stubs must FAIL strict guard
    (bdir / f"{name}.review.gif").write_bytes(b"")
    (bdir / f"{name}.review_strip.png").write_bytes(b"not-a-png")
    (bdir / f"{name}.vision.png").write_bytes(b"junk")
    rep_zero = PG.check_provenance(name, strict=True, root=str(tmp_path))
    assert rep_zero["status"] == "fail"
    assert any("visual_review" in f or "vision sheet" in f for f in rep_zero["failures"])

    # 2. Single-frame 14-byte GIF89a + padded 40-byte PNG stubs must FAIL strict guard
    (bdir / f"{name}.review.gif").write_bytes(b"GIF89a\x01\x00\x01\x00\x00\x00\x00;")
    (bdir / f"{name}.review_strip.png").write_bytes(b"\x89PNG\r\n\x1a\n" + b"\x00" * 32)
    (bdir / f"{name}.vision.png").write_bytes(b"\x89PNG\r\n\x1a\n" + b"\x00" * 64)
    rep_stub = PG.check_provenance(name, strict=True, root=str(tmp_path))
    assert rep_stub["status"] == "fail"
    assert any("visual_review" in f or "vision sheet" in f for f in rep_stub["failures"])

    # 3. Valid multi-frame GIF89a + valid PIL PNGs PASS
    H.write_dummy_visual_artifacts(bdir, name)
    rep_ok = PG.check_provenance(name, strict=True, root=str(tmp_path))
    assert rep_ok["status"] == "pass", rep_ok

    # 4. External --clip outside build/animations/ must still require build/animations/<name>.* renders
    ext_name = "E2E_T5_ExtClip"
    ext_clip = tmp_path / "external_dir" / f"{ext_name}.clip.json"
    H.write_clip_json(clip, ext_clip)
    ext_rec = H.make_valid_make_record(ext_name, ext_clip, category="combat", root=tmp_path)
    ext_make = tmp_path / ".verify" / "make" / f"{ext_name}.json"
    ext_make.write_text(json.dumps(ext_rec, indent=1), encoding="utf-8")
    rep_ext = PG.check_provenance(ext_name, clip_path=str(ext_clip), strict=True, root=str(tmp_path))
    assert rep_ext["status"] == "fail"
    assert any("visual_review" in f for f in rep_ext["failures"])


def test_t5_pipeline_guard_rejects_null_mc_and_motionbricks_low_mc(tmp_path: Path) -> None:
    H.ensure_anim_path()
    import motion_critic as MC  # noqa: PLC0415
    import pipeline_guard as PG  # noqa: PLC0415
    import proc_gates as PRG  # noqa: PLC0415
    import r6_native_synth as RNS  # noqa: PLC0415

    # 1. Reject motion_critic_score=None for hymotion/traj-opt
    for eng in ("hymotion", "traj-opt"):
        name = f"E2E_T5_NullMC_{eng.replace('-', '_')}"
        clip = RNS.synthesize_native_r6("overhead_cleave", name=name, r6_backend="cpu", root=H.ROOT)["clip"]
        clip_path = tmp_path / "build" / "animations" / f"{name}.clip.json"
        H.write_clip_json(clip, clip_path)
        H.write_dummy_visual_artifacts(tmp_path / "build" / "animations", name)

        rec = H.make_valid_make_record(name, clip_path, category="combat", engine=eng, root=tmp_path)
        rec["provenance"]["motion_critic_score"] = None
        mpath = tmp_path / ".verify" / "make" / f"{name}.json"
        mpath.parent.mkdir(parents=True, exist_ok=True)
        mpath.write_text(json.dumps(rec, indent=1), encoding="utf-8")
        rep = PG.check_provenance(name, strict=True, root=str(tmp_path))
        assert rep["status"] == "fail"
        assert any("motion_critic" in f for f in rep["failures"])

    # 2. Reject low motion_critic (< 0.50) across motionbricks / motionbricks_onnx / smpl22 / gvhmr
    for eng in ("motionbricks", "motionbricks_onnx", "smpl22", "gvhmr"):
        name = f"E2E_T5_LowMC_{eng}"
        clip = RNS.synthesize_native_r6("overhead_cleave", name=name, r6_backend="cpu", root=H.ROOT)["clip"]
        clip["source"] = {**(clip.get("source") or {}), "engine": eng}
        clip_path = tmp_path / "build" / "animations" / f"{name}.clip.json"
        H.write_clip_json(clip, clip_path)
        H.write_dummy_visual_artifacts(tmp_path / "build" / "animations", name)

        rec = H.make_valid_make_record(
            name, clip_path, category="combat", engine=eng, motion_critic_score=0.10, root=tmp_path
        )
        mpath = tmp_path / ".verify" / "make" / f"{name}.json"
        mpath.write_text(json.dumps(rec, indent=1), encoding="utf-8")
        rep = PG.check_provenance(name, strict=True, root=str(tmp_path))
        assert rep["status"] == "fail"
        assert any("motion_critic" in f for f in rep["failures"])

    # 3. Verify motion_critic.score() and proc_gates.check() succeed when CWD != repo root
    sample_clip = RNS.synthesize_native_r6("overhead_cleave", name="E2E_T5_CwdCheck", r6_backend="cpu", root=H.ROOT)["clip"]
    orig_cwd = os.getcwd()
    try:
        os.chdir(str(tmp_path))
        sc = MC.score(sample_clip)
        pg_rep = PRG.check(sample_clip, category="combat")
    finally:
        os.chdir(orig_cwd)
    assert 0.0 <= float(sc) <= 1.0
    assert pg_rep["pass"] is True
    assert not pg_rep.get("copy_floor", {}).get("skipped", False)


def test_t5_validate_prototype_comparison_report_rejects_prose_false_pass(tmp_path: Path) -> None:
    # Prose-only stub with space-separated "approach a vs approach b" must FAIL
    prose_dir = tmp_path / "prose_only"
    prose_dir.mkdir(parents=True, exist_ok=True)
    (prose_dir / "comparison_report.md").write_text(
        "This report compares approach a vs approach b across dodge_roll, locomotion, combat, "
        "acrobatic, and idle_emote animations. Recommendation: choose the better visual candidate.",
        encoding="utf-8",
    )
    with pytest.raises(AssertionError):
        H.validate_prototype_comparison_report(prose_dir)

    # Even with approach_a and approach_b, omitting numeric scores must FAIL
    no_scores_dir = tmp_path / "no_scores"
    no_scores_dir.mkdir(parents=True, exist_ok=True)
    (no_scores_dir / "comparison_report.md").write_text(
        "Comparison between approach_a and approach_b for dodge_roll, locomotion, combat, "
        "acrobatic, and idle_emote categories. Winner recommendation: select approach_b.",
        encoding="utf-8",
    )
    with pytest.raises(AssertionError):
        H.validate_prototype_comparison_report(no_scores_dir)

    # Valid report passes
    good_dir = tmp_path / "good_report"
    good_dir.mkdir(parents=True, exist_ok=True)
    (good_dir / "comparison_report.md").write_text(
        "Side-by-side comparison of approach_a vs approach_b across dodge_roll, locomotion, combat, "
        "acrobatic, and idle_emote. Mean anim_vision score: 88.06 vs 86.69. Winner recommendation: approach_b.",
        encoding="utf-8",
    )
    assert H.validate_prototype_comparison_report(good_dir).name == "comparison_report.md"

    # cleanup_e2e_piece rejects glob metacharacters and path traversal
    for bad_name in ("E2E_*", "E2E_../foo", "E2E_a/b", "E2E_", "DodgeRoll"):
        with pytest.raises(ValueError):
            H.cleanup_e2e_piece(bad_name)


def test_t5_validate_r6_rejects_static_rest_nonunit_quat_and_empty_frames() -> None:
    H.ensure_anim_path()
    import r6_native_synth as RNS  # noqa: PLC0415
    import validate_r6 as VR  # noqa: PLC0415

    # 1. Static identity rest pose must FAIL in all 4 categories
    rest = H.make_rest_r6_clip(name="E2E_T5_StaticRest", n_frames=32)
    for cat in ("combat", "locomotion", "idle_emote", "acrobatic"):
        r_rep = VR.validate_clip(rest, category=cat, root=H.ROOT)
        assert r_rep["pass"] is False, f"Static rest clip falsely passed validate_r6 in {cat}"
        assert any("static_pose" in p for p in r_rep["problems"]), r_rep["problems"]

    # 2. Non-unit quaternion [0,0,0,3.5] and NaN quaternion must FAIL cleanly
    good = RNS.synthesize_native_r6("overhead_cleave", name="E2E_T5_NonUnit", r6_backend="cpu", root=H.ROOT)["clip"]
    bad_norm = copy.deepcopy(good)
    bad_norm["joints"]["Right Arm"]["frames"][len(bad_norm["times"]) // 2][:4] = [0.0, 0.0, 0.0, 3.5]
    rep_norm = VR.validate_clip(bad_norm, category="combat", root=H.ROOT)
    assert rep_norm["pass"] is False
    assert any("quat" in p for p in rep_norm["problems"]), rep_norm["problems"]

    bad_nan = copy.deepcopy(good)
    bad_nan["joints"]["Torso"]["frames"][1][0] = float("nan")
    rep_nan = VR.validate_clip(bad_nan, category="combat", root=H.ROOT)
    assert rep_nan["pass"] is False
    assert any("quat" in p for p in rep_nan["problems"]), rep_nan["problems"]

    # 3. 0-frame and 1-frame inputs must fail cleanly without IndexError
    empty_clip = H.make_rest_r6_clip(name="E2E_T5_Empty", n_frames=2)
    empty_clip["times"] = []
    empty_clip["duration"] = 0.0
    for jn in empty_clip["joints"]:
        empty_clip["joints"][jn]["frames"] = []
    rep_empty = VR.validate_clip(empty_clip, category="combat", root=H.ROOT)
    assert rep_empty["pass"] is False

    one_clip = H.make_one_frame_clip(name="E2E_T5_One")
    rep_one = VR.validate_clip(one_clip, category="combat", root=H.ROOT)
    assert rep_one["pass"] is False


def test_t5_smpl_retarget_rejects_fewer_than_two_frames_r6_and_r15() -> None:
    H.ensure_anim_path()
    import smpl_retarget as SR  # noqa: PLC0415

    smpl_1 = H.make_synthetic_smpl_walk(n_frames=1, fps=30.0)
    smpl_0 = {
        "schema": 1,
        "fps": 30.0,
        "positions_22": np.zeros((0, 22, 3), dtype=float),
        "rotations_22": None,
        "source": {"kind": "e2e_smpl_empty"},
    }
    for rig_name in ("R6", "R15"):
        for payload in (smpl_0, smpl_1):
            with pytest.raises(ValueError):
                SR.retarget_smpl_to_clip(payload, rig=rig_name, backend="cpu", root=H.ROOT)


def test_t5_five_production_deliverables_export_parity_and_renders(tmp_path: Path) -> None:
    H.ensure_anim_path()
    import anim_vision as AV  # noqa: PLC0415
    import clip as C  # noqa: PLC0415
    import export_clip as EC  # noqa: PLC0415
    import pipeline_guard as PG  # noqa: PLC0415
    import proc_dossier as PD  # noqa: PLC0415
    import validate_r6 as VR  # noqa: PLC0415

    rig = C.load_rig("R6", root=H.ROOT)
    deliverables = [
        ("DodgeRoll", "acrobatic", "dodgeroll"),
        ("FastLeanSprint", "locomotion", "fast_lean_sprint"),
        ("KatanaSlash", "combat", None),
        ("AcroFlips", "acrobatic", "acro_flips"),
        ("IdleEmote", "idle_emote", "idle_emote"),
    ]
    for name, cat, dossier_name in deliverables:
        clip_path = Path(H.BUILD_ANIM_DIR) / f"{name}.clip.json"
        gif_path = Path(H.BUILD_ANIM_DIR) / f"{name}.review.gif"
        strip_path = Path(H.BUILD_ANIM_DIR) / f"{name}.review_strip.png"
        vis_path = Path(H.BUILD_ANIM_DIR) / f"{name}.vision.png"
        assert clip_path.is_file(), f"Missing clip: {clip_path}"

        clip = H.read_clip_json(clip_path)
        H.assert_canonical_r6_clip(clip, min_frames=16)

        v_rep = AV.score_clip(clip, rig=rig, category=cat, clip_name=name, root=H.ROOT)
        r_rep = VR.validate_clip(clip, rig=rig, category=cat, root=H.ROOT)
        assert v_rep["gate"] != "FAIL", f"{name} failed anim_vision: {v_rep}"
        assert r_rep["pass"] is True, f"{name} failed validate_r6: {r_rep}"

        g_rep = PG.check_provenance(name, strict=True, root=H.ROOT)
        assert g_rep["status"] == "pass", f"{name} failed strict pipeline_guard: {g_rep}"

        assert gif_path.read_bytes()[:6] in (b"GIF87a", b"GIF89a")
        nf, has_delta = _gif_has_multiframe_pixel_delta(gif_path)
        assert nf >= 2 and has_delta, f"{gif_path} lacks >= 2 distinct frames (n={nf})"
        for png_p in (strip_path, vis_path):
            assert png_p.stat().st_size >= 64 and png_p.read_bytes()[:8] == b"\x89PNG\r\n\x1a\n"

        glb_out = tmp_path / f"{name}.glb"
        glb_meta = EC.glb(clip, rig, str(glb_out))
        doc, _ = EC.read_glb(str(glb_out))
        assert glb_meta["frames"] == len(clip["times"])
        assert set(H.R6_JOINTS) <= {n["name"] for n in doc["nodes"] if "name" in n}

        kfs = H.run_lune_kfs_parity(clip_path, tmp_path, rig_name="R6")
        assert kfs["ok"] is True
        assert kfs["issues"] == {} or kfs["issues"] == []
        assert set(H.R6_JOINTS) <= set(kfs["poseNames"])

        if dossier_name is not None:
            d_rep = PD.check(clip, PD.require(dossier_name))
            assert d_rep["pass"] is True, f"{name} failed dossier {dossier_name}: {d_rep['checks']}"


def test_t5_prototypes_all_renders_valid_and_all_clips_pass_gates() -> None:
    H.ensure_anim_path()
    import anim_vision as AV  # noqa: PLC0415
    import validate_r6 as VR  # noqa: PLC0415

    proto_root = Path(H.PROTOTYPES_DIR)
    approaches = H.collect_prototype_approaches(proto_root)
    assert len(approaches) >= 3

    dir_cat_map = {
        "dodge_roll": "acrobatic",
        "dodgeroll": "acrobatic",
        "acrobatic": "acrobatic",
        "locomotion": "locomotion",
        "idle_emote": "idle_emote",
        "idle": "idle_emote",
        "emote": "idle_emote",
        "combat_melee": "combat",
        "combat": "combat",
        "melee": "combat",
    }
    valid_cats = ("combat", "locomotion", "acrobatic", "idle_emote", "dodge_roll")
    checked = 0
    for approach_name, cats in approaches.items():
        for cat_name, bundle in cats.items():
            gif_p, strip_p, vis_p = bundle["gif"], bundle["strip"], bundle["vision"]
            assert gif_p.read_bytes()[:6] in (b"GIF87a", b"GIF89a"), gif_p
            nf, has_delta = _gif_has_multiframe_pixel_delta(gif_p)
            assert nf >= 2 and has_delta, f"{gif_p} lacks >= 2 distinct frames"
            for png_p in (strip_p, vis_p):
                assert png_p.stat().st_size >= 64 and png_p.read_bytes()[:8] == b"\x89PNG\r\n\x1a\n", png_p

            cf = bundle["clip"]
            clip = H.read_clip_json(cf)
            H.assert_canonical_r6_clip(clip)
            raw_cat = str((clip.get("source") or {}).get("category") or "").strip().lower().replace("-", "_").replace(" ", "_")
            cat_hint = raw_cat if raw_cat in valid_cats else dir_cat_map.get(cf.parent.name.lower(), "combat")
            v_rep = AV.score_clip(clip, category=cat_hint, clip_name=cf.stem)
            r_rep = VR.validate_clip(clip, category=cat_hint, root=H.ROOT)
            assert v_rep["gate"] != "FAIL", f"{approach_name}/{cat_name} failed anim_vision: {v_rep}"
            assert r_rep["pass"] is True, f"{approach_name}/{cat_name} failed validate_r6: {r_rep}"
            checked += 1
    assert checked >= 15


def test_t5_locomotion_loop_seam_and_stylize_full_joint_idempotency() -> None:
    H.ensure_anim_path()
    import clip as C  # noqa: PLC0415
    import r6_loco_synth as RLS  # noqa: PLC0415
    import r6_native_synth as RNS  # noqa: PLC0415
    import stylize_r6 as SR6  # noqa: PLC0415

    # 1. r6_loco_synth + stylize_r6 and FastLeanSprint.clip.json loop seam continuity
    loco_raw = RLS.synthesize_locomotion("fast_sprint")
    loco_sty = SR6.stylize_clip(loco_raw, preset="locomotion", root=H.ROOT)
    fast_prod = H.read_clip_json(Path(H.BUILD_ANIM_DIR) / "FastLeanSprint.clip.json")
    for label, cl in (("loco_sty", loco_sty), ("FastLeanSprint_prod", fast_prod)):
        assert cl.get("loop") is True, f"{label} must have loop=True"
        for jn in H.R6_JOINTS:
            fr = cl["joints"][jn]["frames"]
            dq = C.quat_angle(fr[0], fr[-1])
            dp = float(np.linalg.norm(np.array(fr[0][4:7]) - np.array(fr[-1][4:7])))
            assert dq <= 2.0, f"{label}.{jn} loop seam angle {dq:.3f} deg > 2.0 deg"
            assert dp <= 0.02, f"{label}.{jn} loop seam pos {dp:.4f} st > 0.02 st"

    # 2. Full 6-joint, all-frame bitwise idempotency for BOTH "action" and "locomotion"
    act_raw = RNS.synthesize_native_r6("diagonal_kesa", r6_backend="cpu", root=H.ROOT)["clip"]
    for preset, seed in (("action", act_raw), ("locomotion", loco_raw)):
        once = SR6.stylize_clip(seed, preset=preset, root=H.ROOT)
        twice = SR6.stylize_clip(once, preset=preset, root=H.ROOT)
        assert once["times"] == twice["times"]
        for jn in H.R6_JOINTS:
            assert once["joints"][jn]["frames"] == twice["joints"][jn]["frames"], (
                f"stylize_clip(preset={preset!r}) mutated {jn} on second pass"
            )


def test_t5_r6_traj_opt_repairs_degraded_floating_detached_seed() -> None:
    H.ensure_anim_path()
    import anim_vision as AV  # noqa: PLC0415
    import r6_traj_opt as RTO  # noqa: PLC0415
    import validate_r6 as VR  # noqa: PLC0415

    # 1. Perturb valid DodgeRoll with floating Torso (+0.65 st) & detached Right Arm (+0.35 st)
    clean_roll = H.read_clip_json(Path(H.BUILD_ANIM_DIR) / "DodgeRoll.clip.json")
    degraded = copy.deepcopy(clean_roll)
    for fr in degraded["joints"]["Torso"]["frames"]:
        fr[5] += 0.65
    for fr in degraded["joints"]["Right Arm"]["frames"]:
        fr[4] += 0.35

    deg_av = AV.score_clip(degraded, category="acrobatic", clip_name="E2E_T5_DegradedSeed")
    deg_vr = VR.validate_clip(degraded, category="acrobatic", root=H.ROOT)
    assert deg_av["gate"] == "FAIL", deg_av
    assert deg_vr["pass"] is False, deg_vr

    repaired = RTO.optimize_clip(degraded, category="acrobatic", max_iters=80, root=H.ROOT)
    rep_av = AV.score_clip(repaired, category="acrobatic", clip_name="E2E_T5_Repaired")
    rep_vr = VR.validate_clip(repaired, category="acrobatic", root=H.ROOT)
    assert rep_av["gate"] == "PASS", rep_av
    assert rep_vr["pass"] is True, rep_vr

    # 2. Verify r6_traj_opt repairs facing drift on defective_DodgeRoll_baseline
    baseline = H.load_baseline_dodgeroll_clip()
    rep_base = RTO.optimize_clip(baseline, category="acrobatic", root=H.ROOT)
    base_av = AV.score_clip(rep_base, category="acrobatic", clip_name="E2E_T5_BaseOpt")
    base_vr = VR.validate_clip(rep_base, category="acrobatic", root=H.ROOT)
    assert base_av["gate"] == "PASS", base_av
    assert base_vr["pass"] is True, base_vr
    assert float(base_av["diagnostics"]["facing_drift_deg"]["max"]) < 35.0


def test_t5_make_orchestrator_multi_candidate_owner_stop_and_no_tmp_leaks(tmp_path: Path) -> None:
    H.ensure_anim_path()
    import make_orchestrator as MO  # noqa: PLC0415
    import r6_native_synth as RNS  # noqa: PLC0415

    # 1. Early owner_stop ('dossier') with clip_path must NOT return status='pass' and must run/surface guard
    seed_clip = RNS.synthesize_native_r6("overhead_cleave", name="E2E_T5_Seed", r6_backend="cpu", root=H.ROOT)["clip"]
    seed_path = H.write_clip_json(seed_clip, tmp_path / "custom_seed.clip.json")
    stop_out = tmp_path / "stop_rec.json"
    stop_rep = MO.run_make(
        "E2E_T5_OwnerStop",
        "overhead katana cut",
        dossier="definitely_missing_t5_dossier_xyz",
        category="combat",
        clip_path=seed_path,
        skip_tools=("block", "look", "studio"),
        why="t5 early owner_stop test",
        out_path=str(stop_out),
        root=H.ROOT,
    )
    assert stop_rep["owner_stop"] == "dossier"
    assert stop_rep["status"] != "pass", f"Early owner_stop with failed guard must not return status='pass': {stop_rep}"

    # 2. Multi-candidate (candidates=2) tournament + zero .tmp.metrics.json / .cand*.metrics.json leaks
    with H.e2e_piece_scope("E2E_T5_MultiCand") as name:
        rep_mc = MO.run_make(
            name,
            "overhead katana cleave slash",
            dossier="katana_kesa",
            category="combat",
            engine="direct",
            candidates=2,
            polish_rounds=1,
            skip_tools=("block", "look"),
            why="t5 multi-candidate tournament check",
            root=H.ROOT,
        )
        assert rep_mc["status"] == "pass", rep_mc
        t_info = (rep_mc.get("provenance") or {}).get("tournament")
        assert t_info is not None and t_info["count"] == 2

    # 3. --engine traj-opt --clip respects explicit seed clip (does not silently swap smpl_cache)
    with H.e2e_piece_scope("E2E_T5_TrajSeed") as name:
        custom_roll = RNS.synthesize_native_r6("dodge_roll", name=name, r6_backend="cpu", root=H.ROOT)["clip"]
        custom_path = H.write_clip_json(custom_roll, tmp_path / "explicit_seed.clip.json")
        rep_to = MO.run_make(
            name,
            "forward dodge roll",
            dossier="dodgeroll",
            category="acrobatic",
            engine="traj-opt",
            clip_path=custom_path,
            skip_tools=("block", "look"),
            why="t5 explicit clip seed check",
            root=H.ROOT,
        )
        assert rep_to["status"] == "pass", rep_to
        out_clip = H.read_clip_json(Path(H.BUILD_ANIM_DIR) / f"{name}.clip.json")
        assert len(out_clip["times"]) == len(custom_roll["times"]), (
            "Explicit --clip seed was overridden by smpl_cache under --engine traj-opt"
        )

    # Confirm zero leftover .cand* or .tmp.metrics.json sidecars in build/animations/
    leaks = [
        p
        for p in glob.glob(os.path.join(H.BUILD_ANIM_DIR, "*.metrics.json"))
        if any(tok in os.path.basename(p) for tok in (".cand", ".tmp.metrics.json", ".styled.tmp.", ".r1.", ".r2."))
    ]
    assert leaks == [], f"Metrics sidecar leaks in build/animations: {leaks}"


def test_t5_locked_files_both_staged_and_unstaged_clean() -> None:
    locked = list(H.LOCKED_FILES) + [
        "kit/test/fixtures/defective_DodgeRoll_baseline.clip.json",
    ]
    diff_unstaged = H.run_cmd(["git", "diff", "--", *locked], timeout=20)
    assert diff_unstaged.returncode == 0 and diff_unstaged.stdout.strip() == "", diff_unstaged.stdout

    diff_staged = H.run_cmd(["git", "diff", "--cached", "--", *locked], timeout=20)
    assert diff_staged.returncode == 0 and diff_staged.stdout.strip() == "", diff_staged.stdout

    assert not os.path.exists(os.path.join(H.ROOT, ".user_uploaded"))


def test_t5_r1_pipeline_guard_and_video_mocap_provenance(tmp_path: Path) -> None:
    H.ensure_anim_path()
    import pipeline_guard as PG  # noqa: PLC0415
    import r6_native_synth as RNS  # noqa: PLC0415
    import video_mocap as VM  # noqa: PLC0415

    # 1. Strict pipeline_guard must reject mc=0.10 across all neural/mocap/retarget source tokens
    tokens = [
        ("kind", "video_mocap"),
        ("kind", "video_mocap_r15"),
        ("kind", "motionbricks_onnx_chained"),
        ("kind", "motionbricks_tier0"),
        ("kind", "motionbricks_tier0_loco"),
        ("kind", "motionbricks_r6"),
        ("kind", "motionbricks_custom_fabrik"),
        ("engine", "smpl_retarget"),
    ]
    for idx, (field, tok) in enumerate(tokens):
        name = f"E2E_T5_R1_{idx}_{tok}"
        clip = RNS.synthesize_native_r6("overhead_cleave", name=name, r6_backend="cpu", root=H.ROOT)["clip"]
        clip["source"] = {**(clip.get("source") or {}), field: tok}
        clip_path = tmp_path / "build" / "animations" / f"{name}.clip.json"
        H.write_clip_json(clip, clip_path)
        H.write_dummy_visual_artifacts(tmp_path / "build" / "animations", name)

        rec = H.make_valid_make_record(
            name, clip_path, category="combat", engine="direct", motion_critic_score=0.10, root=tmp_path
        )
        mpath = tmp_path / ".verify" / "make" / f"{name}.json"
        mpath.parent.mkdir(parents=True, exist_ok=True)
        mpath.write_text(json.dumps(rec, indent=1), encoding="utf-8")
        rep = PG.check_provenance(name, strict=True, root=str(tmp_path))
        assert rep["status"] == "fail", f"{field}={tok} bypassed strict motion_critic at 0.10: {rep}"
        assert any("motion_critic" in f for f in rep["failures"]), rep["failures"]

    # 2. video_mocap.mocap_to_clip preserves video_mocap kind/engine AND retains solver/rig_ref
    n_frames = 24
    pts = np.zeros((n_frames, 33, 3), dtype=float)
    for f in range(n_frames):
        u = f / max(1, n_frames - 1)
        pts[f, VM.MP["l_hip"]] = [-0.14, 0.0, 0.0]
        pts[f, VM.MP["r_hip"]] = [0.14, 0.0, 0.0]
        pts[f, VM.MP["l_knee"]] = [-0.16, -0.42, 0.05]
        pts[f, VM.MP["r_knee"]] = [0.16, -0.42, 0.05]
        pts[f, VM.MP["l_ankle"]] = [-0.16, -0.85, 0.0]
        pts[f, VM.MP["r_ankle"]] = [0.16, -0.85, 0.0]
        pts[f, VM.MP["l_heel"]] = [-0.16, -0.87, -0.04]
        pts[f, VM.MP["r_heel"]] = [0.16, -0.87, -0.04]
        pts[f, VM.MP["l_foot"]] = [-0.16, -0.87, 0.14]
        pts[f, VM.MP["r_foot"]] = [0.16, -0.87, 0.14]
        pts[f, VM.MP["l_shoulder"]] = [-0.20, 0.45, 0.0]
        pts[f, VM.MP["r_shoulder"]] = [0.20, 0.45, 0.0]
        pts[f, VM.MP["nose"]] = [0.0, 0.67, 0.12]
        pts[f, VM.MP["l_ear"]] = [-0.07, 0.67, 0.07]
        pts[f, VM.MP["r_ear"]] = [0.07, 0.67, 0.07]
        pts[f, VM.MP["l_elbow"]] = [-0.30, 0.25, 0.10]
        pts[f, VM.MP["l_wrist"]] = [-0.32, 0.10, 0.20]
        pts[f, VM.MP["r_elbow"]] = [0.30, 0.35 + 0.15 * np.sin(np.pi * u), 0.15]
        pts[f, VM.MP["r_wrist"]] = [0.25 - 0.35 * u, 0.55 - 0.40 * u, 0.38]

    vm_clip = VM.mocap_to_clip(pts, rig="R6", name="E2E_T5_VMProv", fps=60.0, use_blender=False, root=H.ROOT)
    vm_src = vm_clip.get("source") or {}
    assert vm_src.get("kind") == "video_mocap", vm_src
    assert vm_src.get("engine") == "video_mocap", vm_src
    assert vm_src.get("solver") == "ik_solver_cpu", vm_src
    assert vm_src.get("rig_ref") == "assets/rigs/R6_IK.blend", vm_src

    vm_path = tmp_path / "build" / "animations" / "E2E_T5_VMProv.clip.json"
    H.write_clip_json(vm_clip, vm_path)
    H.write_dummy_visual_artifacts(tmp_path / "build" / "animations", "E2E_T5_VMProv")
    vm_rec = H.make_valid_make_record(
        "E2E_T5_VMProv", vm_path, category="combat", engine="auto", motion_critic_score=0.10, root=tmp_path
    )
    vm_mpath = tmp_path / ".verify" / "make" / "E2E_T5_VMProv.json"
    vm_mpath.write_text(json.dumps(vm_rec, indent=1), encoding="utf-8")
    vm_guard = PG.check_provenance("E2E_T5_VMProv", strict=True, root=str(tmp_path))
    assert vm_guard["status"] == "fail", vm_guard
    assert any("motion_critic" in f for f in vm_guard["failures"]), vm_guard["failures"]


def test_t5_r2_external_cwd_cli_and_eval_modules(tmp_path: Path) -> None:
    H.ensure_anim_path()
    import loved_lib as LL  # noqa: PLC0415
    import owner_faults as OF  # noqa: PLC0415
    import owner_judge as OJ  # noqa: PLC0415
    import proc_calib as PC  # noqa: PLC0415
    import r6_native_synth as RNS  # noqa: PLC0415

    clip = RNS.synthesize_native_r6("overhead_cleave", name="E2E_T5_ExtCwd", r6_backend="cpu", root=H.ROOT)["clip"]
    clip_path = tmp_path / "ext_cwd_clip.clip.json"
    H.write_clip_json(clip, clip_path)

    root_ll_avail = LL.available()

    # 1. Subprocess CLIs executed from outside repo ROOT
    mc_proc = subprocess.run(
        [sys.executable, os.path.join(H.ROOT, "kit", "anim", "motion_critic.py"), "score", str(clip_path)],
        cwd=str(tmp_path),
        capture_output=True,
        text=True,
        timeout=60,
    )
    assert mc_proc.returncode == 0, f"motion_critic CLI failed from external CWD: {mc_proc.stderr}\n{mc_proc.stdout}"
    mc_json = H.parse_json_output(mc_proc.stdout.splitlines()[-1])
    assert mc_json["schema"] == 1

    pg_proc = subprocess.run(
        [sys.executable, os.path.join(H.ROOT, "kit", "anim", "proc_gates.py"), "verify-built"],
        cwd=str(tmp_path),
        capture_output=True,
        text=True,
        timeout=60,
    )
    assert pg_proc.returncode == 0, f"proc_gates verify-built failed from external CWD: {pg_proc.stderr}\n{pg_proc.stdout}"
    pg_json = H.parse_json_output(pg_proc.stdout)
    assert pg_json["status"] == "pass"
    assert pg_json["checked"] > 0, f"proc_gates verify-built checked 0 clips from external CWD: {pg_json}"

    # 2. Direct Python APIs under external CWD
    orig_cwd = os.getcwd()
    try:
        os.chdir(str(tmp_path))
        oj_score = OJ.score(clip)
        of_faults = OF.faults(clip)
        ext_ll_avail = LL.available()
        stamp = PC.check_stamp()
    finally:
        os.chdir(orig_cwd)

    assert 0.0 <= float(oj_score) <= 1.0
    assert isinstance(of_faults, list)
    assert ext_ll_avail == root_ll_avail
    if root_ll_avail:
        assert not stamp.get("skipped", False), f"PC.check_stamp skipped from external CWD: {stamp}"


def test_t5_r3_validate_r6_missing_joint_truncated_frames_and_mismatched_root() -> None:
    H.ensure_anim_path()
    import validate_r6 as VR  # noqa: PLC0415

    idle_prod = H.read_clip_json(Path(H.BUILD_ANIM_DIR) / "IdleEmote.clip.json")

    # 1. Missing canonical R6 joint ('Left Arm') must FAIL validate_r6
    missing_arm = copy.deepcopy(idle_prod)
    del missing_arm["joints"]["Left Arm"]
    rep_miss = VR.validate_clip(missing_arm, category="idle_emote", root=H.ROOT)
    assert rep_miss["pass"] is False, rep_miss
    assert any("Left Arm" in p for p in rep_miss["problems"]), rep_miss["problems"]

    # 2. Truncated joint frames (len(frames) == 2 while len(times) > 2) must FAIL cleanly
    trunc_arm = copy.deepcopy(idle_prod)
    trunc_arm["joints"]["Left Arm"]["frames"] = trunc_arm["joints"]["Left Arm"]["frames"][:2]
    rep_trunc = VR.validate_clip(trunc_arm, category="idle_emote", root=H.ROOT)
    assert rep_trunc["pass"] is False, rep_trunc
    assert any("Left Arm" in p and "frame" in p for p in rep_trunc["problems"]), rep_trunc["problems"]

    # 3. Mismatched root length (len(root) != len(times)) must FAIL cleanly
    bad_root = copy.deepcopy(idle_prod)
    bad_root["root"] = [[0.0, 0.0, 0.0, 1.0, 0.0, 0.0, 0.0], [0.0, 0.0, 0.0, 1.0, 0.0, 0.0, 0.1]]
    rep_root = VR.validate_clip(bad_root, category="idle_emote", root=H.ROOT)
    assert rep_root["pass"] is False, rep_root
    assert any("root" in p for p in rep_root["problems"]), rep_root["problems"]


def test_t5_r4_make_orchestrator_fails_fast_on_missing_explicit_clip(tmp_path: Path) -> None:
    H.ensure_anim_path()
    import make_orchestrator as MO  # noqa: PLC0415

    missing_clip = tmp_path / "definitely_missing_explicit_clip.clip.json"
    out_rec = tmp_path / "missing_explicit.make.json"

    with pytest.raises(FileNotFoundError):
        MO.run_make(
            "E2E_T5_MissingExplicit",
            "katana slash",
            dossier="katana_kesa",
            category="combat",
            clip_path=str(missing_clip),
            skip_tools=("block", "look"),
            why="t5 missing explicit clip check",
            out_path=str(out_rec),
            root=H.ROOT,
        )

    assert not out_rec.exists()
    assert not Path(H.BUILD_ANIM_DIR, "E2E_T5_MissingExplicit.clip.json").exists()

    # CLI invocation must fail with exit code != 0 and JSON status == 'fail'
    cli_proc = subprocess.run(
        [
            sys.executable,
            os.path.join(H.ROOT, "kit", "anim", "make_orchestrator.py"),
            "E2E_T5_MissingExplicitCLI",
            "katana slash",
            "--dossier",
            "katana_kesa",
            "--clip",
            str(missing_clip),
            "--skip-tool",
            "block",
            "--skip-tool",
            "look",
            "--why",
            "t5 missing explicit clip CLI check",
            "--out",
            str(out_rec),
        ],
        cwd=H.ROOT,
        capture_output=True,
        text=True,
        timeout=30,
    )
    assert cli_proc.returncode == 2, f"Expected rc=2 on missing explicit --clip, got {cli_proc.returncode}: {cli_proc.stdout}\n{cli_proc.stderr}"
    cli_json = H.parse_json_output(cli_proc.stdout)
    assert cli_json["status"] == "fail"
    assert not Path(H.BUILD_ANIM_DIR, "E2E_T5_MissingExplicitCLI.clip.json").exists()


def test_t5_r2bis_external_cwd_guards_evaluators_dossier_and_v32_clis(tmp_path: Path) -> None:
    H.ensure_anim_path()
    import anim_vision as AV  # noqa: PLC0415
    import proc_dossier as PD  # noqa: PLC0415
    import validate_r6 as VR  # noqa: PLC0415

    roll_path = os.path.join(H.BUILD_ANIM_DIR, "DodgeRoll.clip.json")
    slash_path = os.path.join(H.BUILD_ANIM_DIR, "KatanaSlash.clip.json")
    sheet_out = tmp_path / "av_ext_sheet.png"
    loco_out = tmp_path / "ext_loco.clip.json"
    nat_out = tmp_path / "ext_nat.clip.json"
    sty_out = tmp_path / "ext_sty.clip.json"
    pol_out = tmp_path / "ext_pol.clip.json"
    ad_out = tmp_path / "ext_ad.clip.json"
    opt_out = tmp_path / "ext_opt.clip.json"
    opt2_out = tmp_path / "ext_opt2.clip.json"
    smpl_in = tmp_path / "ext_smpl.json"
    smpl_payload = H.make_synthetic_smpl_walk(n_frames=20, fps=30.0)
    smpl_in.write_text(
        json.dumps({"fps": 30.0, "positions": smpl_payload["positions_22"].tolist()}),
        encoding="utf-8",
    )

    def _run_ext(args: list[str], timeout: int = 120) -> subprocess.CompletedProcess[str]:
        return subprocess.run(
            [sys.executable, *args],
            cwd=str(tmp_path),
            capture_output=True,
            text=True,
            timeout=timeout,
        )

    # 1. pipeline_guard.py --strict
    pg = _run_ext([os.path.join(H.ROOT, "kit", "anim", "pipeline_guard.py"), "DodgeRoll", "--strict", "--json"])
    assert pg.returncode == 0, f"pipeline_guard failed from ext CWD:\n{pg.stdout}\n{pg.stderr}"
    assert H.parse_json_output(pg.stdout)["status"] == "pass"

    # 2. anim_vision.py score (+ --sheet)
    av = _run_ext([
        os.path.join(H.ROOT, "kit", "anim", "anim_vision.py"),
        "score", slash_path, "--category", "combat", "--sheet", str(sheet_out),
    ])
    assert av.returncode == 0, f"anim_vision failed from ext CWD:\n{av.stdout}\n{av.stderr}"
    assert H.parse_json_output(av.stdout)["gate"] != "FAIL"
    assert sheet_out.is_file() and sheet_out.read_bytes()[:8] == b"\x89PNG\r\n\x1a\n"

    # 3. validate_r6.py
    vr = _run_ext([os.path.join(H.ROOT, "kit", "anim", "validate_r6.py"), slash_path, "--category", "combat"])
    assert vr.returncode == 0, f"validate_r6 failed from ext CWD:\n{vr.stdout}\n{vr.stderr}"
    assert H.parse_json_output(vr.stdout)["pass"] is True

    # 4. proc_dossier.py check & measure
    pd_chk = _run_ext([os.path.join(H.ROOT, "kit", "anim", "proc_dossier.py"), "check", "dodgeroll"])
    assert pd_chk.returncode == 0, f"proc_dossier check failed from ext CWD:\n{pd_chk.stdout}\n{pd_chk.stderr}"
    assert H.parse_json_output(pd_chk.stdout)["status"] == "pass"

    pd_meas = _run_ext([os.path.join(H.ROOT, "kit", "anim", "proc_dossier.py"), "measure", "dodgeroll", roll_path])
    assert pd_meas.returncode == 0, f"proc_dossier measure failed from ext CWD:\n{pd_meas.stdout}\n{pd_meas.stderr}"

    # 5. Generation, stylization, polish, and trajectory-opt CLIs
    cli_checks = [
        [os.path.join(H.ROOT, "kit", "anim", "r6_loco_synth.py"), "run", "--out", str(loco_out)],
        [os.path.join(H.ROOT, "kit", "anim", "r6_native_synth.py"), "--archetype", "overhead_cleave", "--cpu", "--out", str(nat_out)],
        [os.path.join(H.ROOT, "kit", "anim", "stylize_r6.py"), str(nat_out), "--out", str(sty_out)],
        [os.path.join(H.ROOT, "kit", "anim", "combat_polish.py"), str(nat_out), "--out", str(pol_out)],
        [os.path.join(H.ROOT, "kit", "anim", "action_director.py"), "overhead katana cleave", "--cpu", "--out", str(ad_out)],
        [os.path.join(H.ROOT, "kit", "anim", "r6_traj_opt.py"), "from-smpl", str(smpl_in), "--steps", "3", "--lbfgs", "1", "--out", str(opt_out)],
        [os.path.join(H.ROOT, "kit", "anim", "r6_traj_opt.py"), "optimize", roll_path, "--steps", "3", "--lbfgs", "1", "--out", str(opt2_out)],
    ]
    for cmd in cli_checks:
        res = _run_ext(cmd)
        assert res.returncode == 0, f"{os.path.basename(cmd[0])} failed from ext CWD:\n{res.stdout}\n{res.stderr}"
    for out_p in (loco_out, nat_out, sty_out, pol_out, ad_out, opt_out, opt2_out):
        assert out_p.is_file() and out_p.stat().st_size > 100

    # 6. Direct Python API calls without explicit root= under external CWD
    slash_clip = H.read_clip_json(slash_path)
    orig_cwd = os.getcwd()
    try:
        os.chdir(str(tmp_path))
        av_api = AV.score_clip(slash_clip, category="combat")
        vr_api = VR.validate_clip(slash_clip, category="combat")
        dos_api = PD.require("dodgeroll")
    finally:
        os.chdir(orig_cwd)
    assert av_api["gate"] != "FAIL"
    assert vr_api["pass"] is True
    assert dos_api["name"] == "dodgeroll"


def test_t5_r3bis_validate_r6_rejects_short_frames_and_singular_nonunit_quats() -> None:
    H.ensure_anim_path()
    import validate_r6 as VR  # noqa: PLC0415

    idle_prod = H.read_clip_json(Path(H.BUILD_ANIM_DIR) / "IdleEmote.clip.json")

    # 1. Joint frame with < 7 floats (5 floats and 4 floats) must FAIL cleanly without ValueError
    for short_fr in ([0.0, 0.0, 0.0, 1.0, 0.0], [0.0, 0.0, 0.0, 1.0]):
        bad_j = copy.deepcopy(idle_prod)
        bad_j["joints"]["Torso"]["frames"][0] = short_fr
        rep_j = VR.validate_clip(bad_j, category="idle_emote", root=H.ROOT)
        assert rep_j["pass"] is False
        assert any("malformed frame" in p for p in rep_j["problems"]), rep_j["problems"]

    # 2. Root frame with < 7 floats must FAIL cleanly without ValueError
    bad_rt_len = copy.deepcopy(idle_prod)
    bad_rt_len["root"] = [[0.0, 0.0, 0.0, 1.0]] * len(bad_rt_len["times"])
    rep_rt_len = VR.validate_clip(bad_rt_len, category="idle_emote", root=H.ROOT)
    assert rep_rt_len["pass"] is False
    assert any("malformed root frame" in p for p in rep_rt_len["problems"]), rep_rt_len["problems"]

    # 3. Singular non-unit quaternion (||q||=0.7071) on Torso and on root must FAIL cleanly without LinAlgError
    bad_q_torso = copy.deepcopy(idle_prod)
    bad_q_torso["joints"]["Torso"]["frames"][0] = [0.5, 0.5, 0.0, 0.0, 0.0, 0.0, 0.0]
    rep_qt = VR.validate_clip(bad_q_torso, category="idle_emote", root=H.ROOT)
    assert rep_qt["pass"] is False
    assert any("non-unit quaternion" in p for p in rep_qt["problems"]), rep_qt["problems"]

    bad_q_root = copy.deepcopy(idle_prod)
    bad_q_root["root"] = [[0.0, 0.0, 0.0, 1.0, 0.0, 0.0, 0.0]] * len(bad_q_root["times"])
    bad_q_root["root"][0] = [0.5, 0.5, 0.0, 0.0, 0.0, 0.0, 0.0]
    rep_qr = VR.validate_clip(bad_q_root, category="idle_emote", root=H.ROOT)
    assert rep_qr["pass"] is False
    assert any("non-unit quaternion" in p for p in rep_qr["problems"]), rep_qr["problems"]


def test_t5_r3ter_validate_r6_rejects_invalid_times_array() -> None:
    H.ensure_anim_path()
    import validate_r6 as VR  # noqa: PLC0415

    idle_prod = H.read_clip_json(Path(H.BUILD_ANIM_DIR) / "IdleEmote.clip.json")
    n = len(idle_prod["times"])

    cases: list[tuple[str, object]] = [
        ("non_numeric_str", ["bad" if i == 1 else t for i, t in enumerate(idle_prod["times"])]),
        ("bool_entry", [True if i == 1 else t for i, t in enumerate(idle_prod["times"])]),
        ("nan_entry", [float("nan") if i == 0 else t for i, t in enumerate(idle_prod["times"])]),
        ("pos_inf_entry", [float("inf") if i == 1 else t for i, t in enumerate(idle_prod["times"])]),
        ("neg_inf_entry", [float("-inf") if i == 0 else t for i, t in enumerate(idle_prod["times"])]),
        ("zero_duration", [0.0] * n),
        ("decreasing", [1.0 - i * 0.01 for i in range(n)]),
        ("duplicate_step", [idle_prod["times"][1] if i == 2 else t for i, t in enumerate(idle_prod["times"])]),
        ("non_list", "not-a-list"),
    ]
    for label, bad_times in cases:
        cl = copy.deepcopy(idle_prod)
        cl["times"] = bad_times
        rep = VR.validate_clip(cl, category="idle_emote", root=H.ROOT)
        assert rep["status"] == "fail", f"{label}: {rep}"
        assert rep["pass"] is False, f"{label}: {rep}"
        if isinstance(bad_times, list):
            assert any("times:" in p for p in rep["problems"]), f"{label}: {rep['problems']}"
        else:
            assert any("frames:" in p for p in rep["problems"]), f"{label}: {rep['problems']}"


def test_t5_r2ter_external_cwd_motionbricks_secondary_export_and_stragglers(tmp_path: Path) -> None:
    H.ensure_anim_path()
    import export_clip as EC  # noqa: PLC0415
    import motionbricks_bridge as MB  # noqa: PLC0415
    import secondary_layer as SL  # noqa: PLC0415
    import sync_pair as SP  # noqa: PLC0415

    slash_path = os.path.join(H.BUILD_ANIM_DIR, "KatanaSlash.clip.json")
    slash_clip = H.read_clip_json(slash_path)
    slash_copy = tmp_path / "KatanaSlash.clip.json"
    H.write_clip_json(slash_clip, slash_copy)
    ext_glb = tmp_path / "ext_slash.glb"
    ext_sec = tmp_path / "ext_sec.clip.json"

    # 1. Python APIs without explicit root= under external CWD
    orig_cwd = os.getcwd()
    try:
        os.chdir(str(tmp_path))
        env_rep = MB.check_environment()
        assert env_rep["schema"] == 1
        soma = MB.synthesize_soma_inbetween({"kind": "walk", "duration": 0.4}, fps=60)
        mb_r6 = MB.soma_to_r6_controllers(soma, name="E2E_T5_ExtMB_R6", loop=False, backend="cpu")
        assert mb_r6["rig"] == "R6" and len(mb_r6["times"]) >= 2
        mb_r15 = MB.soma_to_r15_clip(soma, name="E2E_T5_ExtMB_R15")
        assert mb_r15["rig"] == "R15" and len(mb_r15["times"]) >= 2
        sec_out = SL.bake_secondary_chain(slash_clip)
        assert "cape" in (sec_out.get("secondary") or {})
        idle_clip = H.make_rest_r6_clip(name="E2E_T5_PairRest", n_frames=16)
        pair_bundle = SP.build_pair({"name": "E2E_T5_Pair", "attacker": idle_clip, "victim": idle_clip})
        pair_ver = SP.verify_pair(pair_bundle)
        assert pair_ver["schema"] == 1
    finally:
        os.chdir(orig_cwd)

    # 2. Subprocess CLIs executed from external CWD
    def _run_ext(args: list[str], timeout: int = 120) -> subprocess.CompletedProcess[str]:
        return subprocess.run(
            [sys.executable, *args],
            cwd=str(tmp_path),
            capture_output=True,
            text=True,
            timeout=timeout,
        )

    exp_proc = _run_ext([os.path.join(H.ROOT, "kit", "anim", "export_clip.py"), slash_path, str(ext_glb)])
    assert exp_proc.returncode == 0, f"export_clip failed from ext CWD:\n{exp_proc.stdout}\n{exp_proc.stderr}"
    assert ext_glb.is_file() and ext_glb.read_bytes()[:4] == b"glTF"
    doc, _ = EC.read_glb(str(ext_glb))
    assert set(H.R6_JOINTS) <= {n["name"] for n in doc["nodes"] if "name" in n}

    met_proc = _run_ext([os.path.join(H.ROOT, "kit", "anim", "metrics.py"), str(slash_copy)])
    assert met_proc.returncode == 0, f"metrics.py failed from ext CWD:\n{met_proc.stdout}\n{met_proc.stderr}"
    assert H.parse_json_output(met_proc.stdout)["status"] == "pass"

    mb_cli = _run_ext([os.path.join(H.ROOT, "kit", "anim", "motionbricks_bridge.py"), "check"])
    assert mb_cli.returncode == 0, f"motionbricks_bridge check failed from ext CWD:\n{mb_cli.stdout}\n{mb_cli.stderr}"

    sec_cli = _run_ext([
        os.path.join(H.ROOT, "kit", "anim", "secondary_layer.py"),
        "secondary", slash_path, "--kind", "cape", "--out", str(ext_sec),
    ])
    assert sec_cli.returncode == 0, f"secondary_layer failed from ext CWD:\n{sec_cli.stdout}\n{sec_cli.stderr}"
    assert ext_sec.is_file() and ext_sec.stat().st_size > 100


def test_t5_r5_validate_r6_rejects_bad_fps_nondict_negative_times_events_stepped() -> None:
    H.ensure_anim_path()
    import validate_r6 as VR  # noqa: PLC0415

    # 1. Non-dict clip must fail cleanly without AttributeError
    for bad_clip in (None, [], "bad", 123):
        rep_nd = VR.validate_clip(bad_clip, root=H.ROOT)  # type: ignore[arg-type]
        assert rep_nd["status"] == "fail" and rep_nd["pass"] is False, rep_nd
        assert any("clip:" in p for p in rep_nd["problems"]), rep_nd["problems"]

    idle_prod = H.read_clip_json(Path(H.BUILD_ANIM_DIR) / "IdleEmote.clip.json")
    slash_prod = H.read_clip_json(Path(H.BUILD_ANIM_DIR) / "KatanaSlash.clip.json")
    n = len(idle_prod["times"])

    # 2. Invalid fps (string, 0, negative, bool, NaN, Inf, and NaN+stepped) must fail cleanly
    for bad_fps in ("bad", 0, -60, True, False, float("nan"), float("inf")):
        for base in (idle_prod, slash_prod):
            cl = copy.deepcopy(base)
            cl["fps"] = bad_fps
            rep = VR.validate_clip(cl, root=H.ROOT)
            assert rep["status"] == "fail" and rep["pass"] is False, (bad_fps, rep)
            assert any("fps:" in p for p in rep["problems"]), (bad_fps, rep["problems"])

    cl_nan_step = copy.deepcopy(slash_prod)
    cl_nan_step["fps"] = float("nan")
    cl_nan_step["stepped"] = [[0.0, 0.2, 2]]
    rep_ns = VR.validate_clip(cl_nan_step, root=H.ROOT)
    assert rep_ns["status"] == "fail" and rep_ns["pass"] is False, rep_ns

    # 3. Negative timestamps (e.g. times[0] < 0) must fail
    for neg_times in (
        [-0.5 + i / 60.0 for i in range(n)],
        [-2.0 + i * 0.01 for i in range(n)],
    ):
        cl_neg = copy.deepcopy(idle_prod)
        cl_neg["times"] = neg_times
        rep_neg = VR.validate_clip(cl_neg, category="idle_emote", root=H.ROOT)
        assert rep_neg["status"] == "fail" and rep_neg["pass"] is False, rep_neg
        assert any("times:" in p for p in rep_neg["problems"]), rep_neg["problems"]

    # 4. Malformed events must fail cleanly without AttributeError / ValueError
    for bad_ev in (
        "bad",
        ["bad"],
        [{"name": "Hit", "t": "bad", "by": "Right Arm"}],
        [{"name": "Hit", "t": float("nan"), "by": "Right Arm"}],
        [{"name": "Hit", "t": -0.1, "by": "Right Arm"}],
        [{"name": "Hit", "t": True, "by": "Right Arm"}],
    ):
        cl_ev = copy.deepcopy(slash_prod)
        cl_ev["events"] = bad_ev
        rep_ev = VR.validate_clip(cl_ev, category="combat", root=H.ROOT)
        assert rep_ev["status"] == "fail" and rep_ev["pass"] is False, (bad_ev, rep_ev)
        assert any("events:" in p for p in rep_ev["problems"]), (bad_ev, rep_ev["problems"])

    # 5. Malformed stepped must fail cleanly without NaN/Inf/stride crashes
    for bad_stepped in (
        True,
        "bad",
        [[0.0, float("nan"), 2]],
        [[0.0, float("inf"), 2]],
        [[0.0, 0.2, 0]],
        [[-0.1, 0.2, 2]],
        [[0.3, 0.1, 2]],
    ):
        cl_stp = copy.deepcopy(slash_prod)
        cl_stp["stepped"] = bad_stepped
        rep_stp = VR.validate_clip(cl_stp, category="combat", root=H.ROOT)
        assert rep_stp["status"] == "fail" and rep_stp["pass"] is False, (bad_stepped, rep_stp)
        assert any("stepped:" in p for p in rep_stp["problems"]), (bad_stepped, rep_stp["problems"])

    # 6. Valid stepped window on KatanaSlash still passes
    cl_stp_ok = copy.deepcopy(slash_prod)
    cl_stp_ok["stepped"] = [[0.0, 0.2, 2]]
    rep_stp_ok = VR.validate_clip(cl_stp_ok, category="combat", root=H.ROOT)
    assert rep_stp_ok["pass"] is True, rep_stp_ok


def test_t5_r5_pipeline_guard_strict_rejects_non_combat_foot_slide_warn(tmp_path: Path) -> None:
    H.ensure_anim_path()
    import anim_vision as AV  # noqa: PLC0415
    import pipeline_guard as PG  # noqa: PLC0415

    # 1. Replicate FastLeanSprint perturbation yielding gate='WARN' + FOOT_SLIDE(...)
    sprint = H.read_clip_json(Path(H.BUILD_ANIM_DIR) / "FastLeanSprint.clip.json")
    slide_clip = copy.deepcopy(sprint)
    slide_clip.pop("locomotion", None)
    slide_clip["loop"] = False
    for i in range(1, len(slide_clip["times"]), 2):
        slide_clip["joints"]["Right Leg"]["frames"][i][4] += 0.25

    av_rep = AV.score_clip(slide_clip, category="locomotion", clip_name="E2E_T5_SlideLoco", root=H.ROOT)
    assert av_rep["gate"] == "WARN", av_rep
    assert any(f.startswith("FOOT_SLIDE") for f in av_rep["flags"]), av_rep["flags"]

    name = "E2E_T5_SlideLoco"
    clip_path = tmp_path / "build" / "animations" / f"{name}.clip.json"
    H.write_clip_json(slide_clip, clip_path)
    H.write_dummy_visual_artifacts(tmp_path / "build" / "animations", name)
    rec = H.make_valid_make_record(
        name,
        clip_path,
        category="locomotion",
        vision_overall=float(av_rep["overall"]),
        vision_gate=str(av_rep["gate"]),
        vision_flags=list(av_rep["flags"]),
        root=tmp_path,
    )
    mpath = tmp_path / ".verify" / "make" / f"{name}.json"
    mpath.parent.mkdir(parents=True, exist_ok=True)
    mpath.write_text(json.dumps(rec, indent=1), encoding="utf-8")

    rep_loco = PG.check_provenance(name, strict=True, root=str(tmp_path))
    assert rep_loco["status"] == "fail", rep_loco
    assert any("FOOT_SLIDE" in f for f in rep_loco["failures"]), rep_loco["failures"]

    # 2. Also verify acrobatic and idle_emote block FOOT_SLIDE WARN ledgers under --strict
    for cat_idx, cat_name in enumerate(("acrobatic", "idle_emote")):
        c_name = f"E2E_T5_Slide_{cat_idx}_{cat_name}"
        c_path = tmp_path / "build" / "animations" / f"{c_name}.clip.json"
        H.write_clip_json(sprint, c_path)
        H.write_dummy_visual_artifacts(tmp_path / "build" / "animations", c_name)
        c_rec = H.make_valid_make_record(
            c_name,
            c_path,
            category=cat_name,
            vision_overall=66.0,
            vision_gate="WARN",
            vision_flags=["FOOT_SLIDE(0.450)"],
            root=tmp_path,
        )
        cmpath = tmp_path / ".verify" / "make" / f"{c_name}.json"
        cmpath.write_text(json.dumps(c_rec, indent=1), encoding="utf-8")
        c_rep = PG.check_provenance(c_name, strict=True, root=str(tmp_path))
        assert c_rep["status"] == "fail", (cat_name, c_rep)
        assert any("FOOT_SLIDE" in f for f in c_rep["failures"]), (cat_name, c_rep["failures"])


def test_t5_r5_anim_vision_rejects_malformed_inputs_without_crash_or_false_pass() -> None:
    H.ensure_anim_path()
    import anim_vision as AV  # noqa: PLC0415

    # 1. Non-dict clip
    for bad_clip in (None, [], "bad", 123):
        rep = AV.score_clip(bad_clip, root=H.ROOT)  # type: ignore[arg-type]
        assert rep["gate"] == "FAIL" and rep["overall"] == 0.0, rep
        assert "INVALID_CLIP" in rep["flags"], rep["flags"]

    idle_prod = H.read_clip_json(Path(H.BUILD_ANIM_DIR) / "IdleEmote.clip.json")
    slash_prod = H.read_clip_json(Path(H.BUILD_ANIM_DIR) / "KatanaSlash.clip.json")
    n = len(idle_prod["times"])

    # 2. Non-dict or empty joints
    for bad_joints in (None, [], "bad", {}):
        cl = copy.deepcopy(idle_prod)
        cl["joints"] = bad_joints
        rep = AV.score_clip(cl, category="idle_emote", root=H.ROOT)
        assert rep["gate"] == "FAIL" and rep["overall"] == 0.0, (bad_joints, rep)
        assert "INVALID_JOINTS" in rep["flags"], (bad_joints, rep["flags"])

    # 3. Malformed times (non-list, non-numeric, bool, NaN, Inf, negative, zero-duration, decreasing)
    bad_times_cases = [
        "bad",
        ["bad" if i == 1 else t for i, t in enumerate(idle_prod["times"])],
        [True if i == 1 else t for i, t in enumerate(idle_prod["times"])],
        [float("nan") if i == 0 else t for i, t in enumerate(idle_prod["times"])],
        [float("inf") if i == 1 else t for i, t in enumerate(idle_prod["times"])],
        [-0.5 + i / 60.0 for i in range(n)],
        [0.0] * n,
        [1.0 - i * 0.01 for i in range(n)],
    ]
    for bt in bad_times_cases:
        cl = copy.deepcopy(idle_prod)
        cl["times"] = bt
        rep = AV.score_clip(cl, category="idle_emote", root=H.ROOT)
        assert rep["gate"] == "FAIL" and rep["overall"] == 0.0, (bt, rep)
        assert "INVALID_TIMES" in rep["flags"], (bt, rep["flags"])

    # 4. Malformed fps
    for bad_fps in ("bad", 0, -30, True, float("nan"), float("inf")):
        cl = copy.deepcopy(idle_prod)
        cl["fps"] = bad_fps
        rep = AV.score_clip(cl, category="idle_emote", root=H.ROOT)
        assert rep["gate"] == "FAIL" and rep["overall"] == 0.0, (bad_fps, rep)
        assert "INVALID_FPS" in rep["flags"], (bad_fps, rep["flags"])

    # 5. Malformed joint frames (non-list frames, wrong length, short frame, NaN, zero quaternion)
    cl_f1 = copy.deepcopy(idle_prod)
    cl_f1["joints"]["Torso"]["frames"] = "bad"
    assert "INVALID_FRAMES" in AV.score_clip(cl_f1, category="idle_emote", root=H.ROOT)["flags"]

    cl_f2 = copy.deepcopy(idle_prod)
    cl_f2["joints"]["Torso"]["frames"] = cl_f2["joints"]["Torso"]["frames"][:2]
    assert "INVALID_FRAMES" in AV.score_clip(cl_f2, category="idle_emote", root=H.ROOT)["flags"]

    cl_f3 = copy.deepcopy(idle_prod)
    cl_f3["joints"]["Torso"]["frames"][0] = [0.0, 0.0, 0.0, 1.0]
    assert "INVALID_FRAMES" in AV.score_clip(cl_f3, category="idle_emote", root=H.ROOT)["flags"]

    cl_f4 = copy.deepcopy(idle_prod)
    cl_f4["joints"]["Torso"]["frames"][1][0] = float("nan")
    assert "INVALID_FRAMES" in AV.score_clip(cl_f4, category="idle_emote", root=H.ROOT)["flags"]

    cl_f5 = copy.deepcopy(idle_prod)
    cl_f5["joints"]["Torso"]["frames"][1] = [0.0, 0.0, 0.0, 0.0, 0.0, 0.0, 0.0]
    assert "INVALID_FRAMES" in AV.score_clip(cl_f5, category="idle_emote", root=H.ROOT)["flags"]

    # 6. Malformed events & stepped
    for bad_ev in ("bad", ["bad"], [{"name": "Hit", "t": "bad"}], [{"name": "Hit", "t": float("nan")}], [{"name": "Hit", "t": -0.1}]):
        cl_ev = copy.deepcopy(slash_prod)
        cl_ev["events"] = bad_ev
        rep_ev = AV.score_clip(cl_ev, category="combat", root=H.ROOT)
        assert rep_ev["gate"] == "FAIL" and rep_ev["overall"] == 0.0, (bad_ev, rep_ev)
        assert "INVALID_EVENTS" in rep_ev["flags"], (bad_ev, rep_ev["flags"])

    for bad_stp in (True, [[0.0, float("nan"), 2]], [[0.0, 0.2, 0]]):
        cl_stp = copy.deepcopy(slash_prod)
        cl_stp["stepped"] = bad_stp
        rep_stp = AV.score_clip(cl_stp, category="combat", root=H.ROOT)
        assert rep_stp["gate"] == "FAIL" and rep_stp["overall"] == 0.0, (bad_stp, rep_stp)
        assert "INVALID_STEPPED" in rep_stp["flags"], (bad_stp, rep_stp["flags"])


def test_t5_r6_anim_vision_rejects_incomplete_skeletons_and_bad_rig_or_loco_speed() -> None:
    H.ensure_anim_path()
    import anim_vision as AV  # noqa: PLC0415

    idle_prod = H.read_clip_json(Path(H.BUILD_ANIM_DIR) / "IdleEmote.clip.json")
    sprint_prod = H.read_clip_json(Path(H.BUILD_ANIM_DIR) / "FastLeanSprint.clip.json")
    slash_prod = H.read_clip_json(Path(H.BUILD_ANIM_DIR) / "KatanaSlash.clip.json")
    roll_prod = H.read_clip_json(Path(H.BUILD_ANIM_DIR) / "DodgeRoll.clip.json")

    # 1. Incomplete R6 skeletons must FAIL with overall=0.0 and INVALID_JOINTS (with rig='R6', omitted, or '')
    head_only = copy.deepcopy(idle_prod)
    head_only["joints"] = {"Head": head_only["joints"]["Head"]}
    for rig_mode in ("keep", "omit", "empty"):
        probe = copy.deepcopy(head_only)
        if rig_mode == "omit":
            probe.pop("rig", None)
        elif rig_mode == "empty":
            probe["rig"] = ""
        rep = AV.score_clip(probe, category="idle_emote", root=H.ROOT)
        assert rep["gate"] == "FAIL" and rep["overall"] == 0.0, (rig_mode, rep)
        assert "INVALID_JOINTS" in rep["flags"], (rig_mode, rep["flags"])

    no_legs = copy.deepcopy(sprint_prod)
    del no_legs["joints"]["Right Leg"]
    del no_legs["joints"]["Left Leg"]
    rep_nl = AV.score_clip(no_legs, category="locomotion", root=H.ROOT)
    assert rep_nl["gate"] == "FAIL" and rep_nl["overall"] == 0.0 and "INVALID_JOINTS" in rep_nl["flags"], rep_nl

    for base_cl, cat in ((slash_prod, "combat"), (roll_prod, "acrobatic")):
        no_arms = copy.deepcopy(base_cl)
        del no_arms["joints"]["Right Arm"]
        del no_arms["joints"]["Left Arm"]
        rep_na = AV.score_clip(no_arms, category=cat, root=H.ROOT)
        assert rep_na["gate"] == "FAIL" and rep_na["overall"] == 0.0 and "INVALID_JOINTS" in rep_na["flags"], (cat, rep_na)

    # 2. Incomplete R15 skeleton must also FAIL with INVALID_JOINTS
    r15_incomplete = H.make_non_r6_clip(name="E2E_T5_R15Bad")
    r15_incomplete["joints"] = {"Head": r15_incomplete["joints"]["Head"]}
    rep_r15 = AV.score_clip(r15_incomplete, category="combat", root=H.ROOT)
    assert rep_r15["gate"] == "FAIL" and rep_r15["overall"] == 0.0 and "INVALID_JOINTS" in rep_r15["flags"], rep_r15

    # 3. Complete R6 clip with omitted or empty rig defaults to R6 cleanly without crashing
    for rig_mode in ("omit", "empty"):
        ok_cl = copy.deepcopy(idle_prod)
        if rig_mode == "omit":
            ok_cl.pop("rig", None)
        else:
            ok_cl["rig"] = ""
        rep_ok = AV.score_clip(ok_cl, category="idle_emote", root=H.ROOT)
        assert rep_ok["gate"] == "PASS", (rig_mode, rep_ok)

    # 4. Malformed rig values (None, non-string, unknown rig) return clean FAIL without FileNotFoundError
    for bad_rig in (None, 123, True, "INVALID_RIG"):
        cl_rig = copy.deepcopy(idle_prod)
        cl_rig["rig"] = bad_rig
        rep_rig = AV.score_clip(cl_rig, category="idle_emote", root=H.ROOT)
        assert rep_rig["gate"] == "FAIL" and rep_rig["overall"] == 0.0, (bad_rig, rep_rig)
        assert "INVALID_RIG" in rep_rig["flags"], (bad_rig, rep_rig["flags"])

    # 5. Malformed locomotion / locomotion.speed return clean FAIL without ValueError
    for bad_loco in (
        "bad",
        {"speed": "bad"},
        {"speed": True},
        {"speed": float("nan")},
        {"speed": -2.0},
        {"direction": ["bad", 0.0, -1.0]},
    ):
        cl_loco = copy.deepcopy(sprint_prod)
        cl_loco["locomotion"] = bad_loco
        rep_loco = AV.score_clip(cl_loco, category="locomotion", root=H.ROOT)
        assert rep_loco["gate"] == "FAIL" and rep_loco["overall"] == 0.0, (bad_loco, rep_loco)
        assert "INVALID_LOCOMOTION" in rep_loco["flags"], (bad_loco, rep_loco["flags"])


def test_t5_r6_pipeline_guard_strict_catches_missing_rig_and_malformed_disk_clips(tmp_path: Path) -> None:
    H.ensure_anim_path()
    import anim_vision as AV  # noqa: PLC0415
    import pipeline_guard as PG  # noqa: PLC0415

    sprint = H.read_clip_json(Path(H.BUILD_ANIM_DIR) / "FastLeanSprint.clip.json")
    idle = H.read_clip_json(Path(H.BUILD_ANIM_DIR) / "IdleEmote.clip.json")

    slide_base = copy.deepcopy(sprint)
    slide_base.pop("locomotion", None)
    slide_base["loop"] = False
    for i in range(1, len(slide_base["times"]), 2):
        slide_base["joints"]["Right Leg"]["frames"][i][4] += 0.25
    av_slide = AV.score_clip(slide_base, category="locomotion", clip_name="E2E_T5_SlideRig", root=H.ROOT)
    assert av_slide["gate"] == "WARN" and any(f.startswith("FOOT_SLIDE") for f in av_slide["flags"])

    # 1. Sliding clip on disk with omitted or empty 'rig' and stale PASS ledger must FAIL --strict
    for tag, mut in (("omit_rig", lambda c: c.pop("rig", None)), ("empty_rig", lambda c: c.__setitem__("rig", ""))):
        cl = copy.deepcopy(slide_base)
        mut(cl)
        name = f"E2E_T5_PG_{tag}"
        cpath = tmp_path / "build" / "animations" / f"{name}.clip.json"
        H.write_clip_json(cl, cpath)
        H.write_dummy_visual_artifacts(tmp_path / "build" / "animations", name)
        rec = H.make_valid_make_record(name, cpath, category="locomotion", vision_overall=86.0, vision_gate="PASS", root=tmp_path)
        mpath = tmp_path / ".verify" / "make" / f"{name}.json"
        mpath.parent.mkdir(parents=True, exist_ok=True)
        mpath.write_text(json.dumps(rec, indent=1), encoding="utf-8")
        rep = PG.check_provenance(name, strict=True, root=str(tmp_path))
        assert rep["status"] == "fail", (tag, rep)
        assert any("FOOT_SLIDE" in f for f in rep["failures"]), (tag, rep["failures"])

    # 2. Valid IdleEmote on disk with omitted 'rig' and valid ledger PASSES --strict
    idle_omit = copy.deepcopy(idle)
    idle_omit.pop("rig", None)
    ok_name = "E2E_T5_PG_ValidOmit"
    ok_path = tmp_path / "build" / "animations" / f"{ok_name}.clip.json"
    H.write_clip_json(idle_omit, ok_path)
    H.write_dummy_visual_artifacts(tmp_path / "build" / "animations", ok_name)
    ok_rec = H.make_valid_make_record(ok_name, ok_path, category="idle_emote", vision_overall=95.0, vision_gate="PASS", root=tmp_path)
    (tmp_path / ".verify" / "make" / f"{ok_name}.json").write_text(json.dumps(ok_rec, indent=1), encoding="utf-8")
    assert PG.check_provenance(ok_name, strict=True, root=str(tmp_path))["status"] == "pass"

    # 3. Malformed disk payloads (joints=None, 1-frame times, incomplete joints, bad rig, non-dict JSON) FAIL --strict
    malformed_cases: list[tuple[str, object]] = [
        ("joints_none", {**copy.deepcopy(idle), "joints": None}),
        ("one_frame", {**H.make_one_frame_clip(name="E2E_T5_OnePG")}),
        ("head_only", {**copy.deepcopy(idle), "joints": {"Head": copy.deepcopy(idle["joints"]["Head"])}}),
        ("bad_rig", {**copy.deepcopy(idle), "rig": "INVALID_RIG"}),
        ("non_dict", ["not-a-clip"]),
    ]
    for label, payload in malformed_cases:
        m_name = f"E2E_T5_PG_{label}"
        m_cpath = tmp_path / "build" / "animations" / f"{m_name}.clip.json"
        m_cpath.parent.mkdir(parents=True, exist_ok=True)
        m_cpath.write_text(json.dumps(payload, indent=1), encoding="utf-8")
        H.write_dummy_visual_artifacts(tmp_path / "build" / "animations", m_name)
        m_rec = H.make_valid_make_record(m_name, m_cpath, category="idle_emote", vision_overall=90.0, vision_gate="PASS", root=tmp_path)
        (tmp_path / ".verify" / "make" / f"{m_name}.json").write_text(json.dumps(m_rec, indent=1), encoding="utf-8")
        m_rep = PG.check_provenance(m_name, strict=True, root=str(tmp_path))
        assert m_rep["status"] == "fail", (label, m_rep)
        assert any("[STRICT]" in f for f in m_rep["failures"]), (label, m_rep["failures"])


def test_t5_r6_make_orchestrator_blocks_non_combat_foot_slide_warn(tmp_path: Path) -> None:
    H.ensure_anim_path()
    import make_orchestrator as MO  # noqa: PLC0415

    # 1. _vision_blocked must block FOOT_SLIDE WARN across ALL categories
    slide_warn = {
        "gate": "WARN",
        "overall": 66.0,
        "flags": ["FOOT_SLIDE(0.479)"],
        "pose_craft": {"score": 80.0},
        "hygiene": {"max_detach_studs": 0.1},
    }
    for cat in ("locomotion", "acrobatic", "idle_emote", "combat"):
        assert MO._vision_blocked(slide_warn, cat) is True, f"FOOT_SLIDE WARN not blocked in {cat}"

    # 2. run_make on a sliding locomotion clip must record vision gate exit=1 and fail
    sprint = H.read_clip_json(Path(H.BUILD_ANIM_DIR) / "FastLeanSprint.clip.json")
    slide_clip = copy.deepcopy(sprint)
    slide_clip.pop("locomotion", None)
    slide_clip["loop"] = False
    for i in range(1, len(slide_clip["times"]), 2):
        slide_clip["joints"]["Right Leg"]["frames"][i][4] += 0.25
    seed_path = H.write_clip_json(slide_clip, tmp_path / "slide_loco.clip.json")

    with H.e2e_piece_scope("E2E_T5_SlideBlock") as name:
        out_rec = tmp_path / f"{name}.make.json"
        rep = MO.run_make(
            name,
            "sliding locomotion probe",
            category="locomotion",
            clip_path=seed_path,
            polish_rounds=0,
            skip_tools=("dossier", "block", "look"),
            allow_unsafe_skip=True,
            why="t5 foot_slide gate regression check",
            out_path=str(out_rec),
            root=H.ROOT,
        )
        assert rep["status"] != "pass", rep
        gates_stage = next(s for s in rep["stages"] if s["stage"] == "gates")
        vis_ran = [r for r in gates_stage["ran"] if r.get("command") == "vision"]
        assert vis_ran and vis_ran[0]["exit"] == 1, vis_ran


def test_t5_r6_validate_r6_rejects_bad_rig_loco_foot_phase_sword_and_bool_frames() -> None:
    H.ensure_anim_path()
    import validate_r6 as VR  # noqa: PLC0415

    idle_prod = H.read_clip_json(Path(H.BUILD_ANIM_DIR) / "IdleEmote.clip.json")
    sprint_prod = H.read_clip_json(Path(H.BUILD_ANIM_DIR) / "FastLeanSprint.clip.json")
    slash_prod = H.read_clip_json(Path(H.BUILD_ANIM_DIR) / "KatanaSlash.clip.json")
    n_idle = len(idle_prod["times"])
    n_sprint = len(sprint_prod["times"])
    n_slash = len(slash_prod["times"])

    # 1. Malformed rig (None, non-string, unknown) returns clean fail; omitted/'' defaults to R6; R15 still raises
    for bad_rig in (None, 123, True, "INVALID_RIG"):
        cl_r = copy.deepcopy(idle_prod)
        cl_r["rig"] = bad_rig
        rep_r = VR.validate_clip(cl_r, category="idle_emote", root=H.ROOT)
        assert rep_r["status"] == "fail" and rep_r["pass"] is False, (bad_rig, rep_r)
        assert any("rig:" in p for p in rep_r["problems"]), (bad_rig, rep_r["problems"])

    for rig_mode in ("omit", "empty"):
        cl_ok = copy.deepcopy(idle_prod)
        if rig_mode == "omit":
            cl_ok.pop("rig", None)
        else:
            cl_ok["rig"] = ""
        rep_ok = VR.validate_clip(cl_ok, category="idle_emote", root=H.ROOT)
        assert rep_ok["pass"] is True, (rig_mode, rep_ok)

    with pytest.raises(ValueError):
        VR.validate_clip(H.make_non_r6_clip(), root=H.ROOT)

    # 2. Malformed locomotion.speed / locomotion
    for bad_loco in ("bad", {"speed": "bad"}, {"speed": True}, {"speed": float("nan")}, {"speed": -1.5}):
        cl_l = copy.deepcopy(sprint_prod)
        cl_l["locomotion"] = bad_loco
        rep_l = VR.validate_clip(cl_l, category="locomotion", root=H.ROOT)
        assert rep_l["status"] == "fail" and rep_l["pass"] is False, (bad_loco, rep_l)
        assert any("locomotion:" in p for p in rep_l["problems"]), (bad_loco, rep_l["problems"])

    # 3. Malformed foot_phase
    for bad_fp in (
        "bad",
        {"left_contact": ["bad"] * n_sprint},
        {"right_contact": [True] * n_sprint},
        {"left_contact": [0.0, 1.0]},
    ):
        cl_fp = copy.deepcopy(sprint_prod)
        cl_fp["foot_phase"] = bad_fp
        rep_fp = VR.validate_clip(cl_fp, category="locomotion", root=H.ROOT)
        assert rep_fp["status"] == "fail" and rep_fp["pass"] is False, (bad_fp, rep_fp)
        assert any("foot_phase:" in p for p in rep_fp["problems"]), (bad_fp, rep_fp["problems"])

    # 4. Malformed sword
    for bad_sw in (
        "bad",
        {"tip": ["bad"] * n_slash, "grip_path": ["bad"] * n_slash},
        {"tip": [[0.0, 0.0, 0.0]] * (n_slash - 1)},
        {"tip": [[float("nan"), 0.0, 0.0]] * n_slash},
    ):
        cl_sw = copy.deepcopy(slash_prod)
        cl_sw["sword"] = bad_sw
        rep_sw = VR.validate_clip(cl_sw, category="combat", root=H.ROOT)
        assert rep_sw["status"] == "fail" and rep_sw["pass"] is False, (bad_sw, rep_sw)
        assert any("sword:" in p for p in rep_sw["problems"]), (bad_sw, rep_sw["problems"])

    # 5. Bool values inside joint or root frame floats must be rejected
    cl_bj = copy.deepcopy(idle_prod)
    cl_bj["joints"]["Torso"]["frames"][0][4] = True
    rep_bj = VR.validate_clip(cl_bj, category="idle_emote", root=H.ROOT)
    assert rep_bj["status"] == "fail" and rep_bj["pass"] is False, rep_bj
    assert any("non-numeric" in p for p in rep_bj["problems"]), rep_bj["problems"]

    cl_br = copy.deepcopy(idle_prod)
    cl_br["root"] = [[0.0, 0.0, 0.0, 1.0, 0.0, 0.0, 0.0] for _ in range(n_idle)]
    cl_br["root"][0][5] = False
    rep_br = VR.validate_clip(cl_br, category="idle_emote", root=H.ROOT)
    assert rep_br["status"] == "fail" and rep_br["pass"] is False, rep_br
    assert any("root" in p and "non-numeric" in p for p in rep_br["problems"]), rep_br["problems"]


def test_t5_r7_anim_vision_rejects_malformed_sword_subfields_and_stationary_striker() -> None:
    H.ensure_anim_path()
    import anim_vision as AV  # noqa: PLC0415

    slash_prod = H.read_clip_json(Path(H.BUILD_ANIM_DIR) / "KatanaSlash.clip.json")
    idle_prod = H.read_clip_json(Path(H.BUILD_ANIM_DIR) / "IdleEmote.clip.json")
    n_slash = len(slash_prod["times"])

    # 1. Malformed sword subfields (tip, grip_path, edge) must FAIL upfront with overall=0.0 & INVALID_SWORD
    malformed_swords: list[tuple[str, object]] = [
        ("non_dict", "bad"),
        ("tip_str", {"tip": "bad"}),
        ("tip_bad_pts", {"tip": ["bad"] * n_slash}),
        ("tip_nan", {"tip": [[float("nan"), 0.0, 0.0]] * n_slash}),
        ("tip_inf", {"tip": [[float("inf"), 0.0, 0.0]] * n_slash}),
        ("tip_bool", {"tip": [[True, 0.0, 0.0]] * n_slash}),
        ("tip_short", {"tip": [[0.0, 0.0, 0.0]] * (n_slash - 1)}),
        ("grip_bad", {"tip": [[0.0, 0.0, 0.0]] * n_slash, "grip_path": ["bad"] * n_slash}),
        ("grip_nan", {"tip": [[0.0, 0.0, 0.0]] * n_slash, "grip_path": [[float("nan"), 0.0, 0.0]] * n_slash}),
        ("edge_bad", {"tip": [[0.0, 0.0, 0.0]] * n_slash, "edge": ["bad"] * n_slash}),
    ]
    for label, sw in malformed_swords:
        cl = copy.deepcopy(slash_prod)
        cl["sword"] = sw
        rep = AV.score_clip(cl, category="combat", root=H.ROOT)
        assert rep["gate"] == "FAIL" and rep["overall"] == 0.0, (label, rep)
        assert "INVALID_SWORD" in rep["flags"], (label, rep["flags"])

    # 2. Stationary sword.tip with Hit by='Blade' must not crash clip.metrics and must FAIL
    cl_stat_blade = copy.deepcopy(slash_prod)
    cl_stat_blade["sword"] = {"tip": [[0.0, 0.0, 0.0]] * n_slash}
    rep_sb = AV.score_clip(cl_stat_blade, category="combat", root=H.ROOT)
    assert rep_sb["gate"] == "FAIL", rep_sb
    assert "INVALID_SWORD" in rep_sb["flags"], rep_sb["flags"]

    # 3. Stationary non-Blade effector referenced by ev['by'] must not crash clip.metrics and must FAIL
    cl_stat_leg = copy.deepcopy(idle_prod)
    n_idle = len(cl_stat_leg["times"])
    for i in range(n_idle):
        u = i / max(1, n_idle - 1)
        cl_stat_leg["joints"]["Torso"]["frames"][i] = [0.0, 0.0, 0.0, 1.0, 0.0, 0.0, 0.0]
        cl_stat_leg["joints"]["Right Arm"]["frames"][i] = [0.0, 0.0, 0.0, 1.0, 1.5, 0.5 + 2.0 * u, 0.0]
        cl_stat_leg["joints"]["Left Leg"]["frames"][i] = [0.0, 0.0, 0.0, 1.0, -0.5, -2.0, 0.0]
    cl_stat_leg["events"] = [{"name": "Hit", "t": 0.35, "by": "Left Leg"}]
    rep_sl = AV.score_clip(cl_stat_leg, category="combat", root=H.ROOT)
    assert rep_sl["gate"] == "FAIL", rep_sl
    assert any(f.startswith("STATIC_STRIKER") for f in rep_sl["flags"]), rep_sl["flags"]


def test_t5_r7_validate_r6_and_in_hand_reject_inf_on_blade_fps_and_stationary_blade() -> None:
    H.ensure_anim_path()
    import in_hand as IH  # noqa: PLC0415
    import validate_r6 as VR  # noqa: PLC0415

    slash_prod = H.read_clip_json(Path(H.BUILD_ANIM_DIR) / "KatanaSlash.clip.json")
    idle_prod = H.read_clip_json(Path(H.BUILD_ANIM_DIR) / "IdleEmote.clip.json")
    n_slash = len(slash_prod["times"])

    # 1. Infinite/NaN/bool on_blade bounds and infinite fps + on_blade must fail cleanly without OverflowError
    for label, bad_ob in (
        ("inf", {"right": [[float("inf"), 1.0]]}),
        ("neg_inf", {"left": [[float("-inf"), 0.5]]}),
        ("nan", {"right": [[0.1, float("nan")]]}),
        ("bool", {"right": [[True, 1.0]]}),
    ):
        cl_ob = copy.deepcopy(slash_prod)
        cl_ob["on_blade"] = bad_ob
        rep_ob = VR.validate_clip(cl_ob, category="combat", root=H.ROOT)
        assert rep_ob["status"] == "fail" and rep_ob["pass"] is False, (label, rep_ob)
        assert any("on_blade:" in p for p in rep_ob["problems"]), (label, rep_ob["problems"])
        with pytest.raises(ValueError):
            IH.on_blade_said(cl_ob, n_slash, 60.0)

    cl_fps_inf = copy.deepcopy(slash_prod)
    cl_fps_inf["fps"] = float("inf")
    cl_fps_inf["on_blade"] = {"right": [[0.1, 0.2]]}
    rep_fi = VR.validate_clip(cl_fps_inf, category="combat", root=H.ROOT)
    assert rep_fi["status"] == "fail" and rep_fi["pass"] is False, rep_fi
    assert any("fps:" in p for p in rep_fi["problems"]), rep_fi["problems"]
    with pytest.raises(ValueError):
        IH.on_blade_said(cl_fps_inf, n_slash, float("inf"))

    # 2. Stationary sword.tip with Hit by='Blade' (with/without grip_path=[None]*n) must fail cleanly without ValueError
    for label, sw in (
        ("stat_tip", {"tip": [[0.0, 0.0, 0.0]] * n_slash}),
        ("stat_tip_none_grip", {"tip": [[0.0, 0.0, 0.0]] * n_slash, "grip_path": [None] * n_slash}),
        ("stat_tip_bad_meta", {"tip": [[0.0, 0.0, 0.0]] * n_slash, "grip": "bad", "length": "bad"}),
    ):
        cl_sb = copy.deepcopy(slash_prod)
        cl_sb["sword"] = sw
        rep_sb = VR.validate_clip(cl_sb, category="combat", root=H.ROOT)
        assert rep_sb["status"] == "fail" and rep_sb["pass"] is False, (label, rep_sb)
        assert any("stationary" in p for p in rep_sb["problems"]), (label, rep_sb["problems"])

    # 3. Stationary non-Blade effector referenced by ev['by'] must fail cleanly
    cl_sl = copy.deepcopy(idle_prod)
    n_idle = len(cl_sl["times"])
    for i in range(n_idle):
        u = i / max(1, n_idle - 1)
        cl_sl["joints"]["Torso"]["frames"][i] = [0.0, 0.0, 0.0, 1.0, 0.0, 0.0, 0.0]
        cl_sl["joints"]["Right Arm"]["frames"][i] = [0.0, 0.0, 0.0, 1.0, 1.5, 0.5 + 2.0 * u, 0.0]
        cl_sl["joints"]["Left Leg"]["frames"][i] = [0.0, 0.0, 0.0, 1.0, -0.5, -2.0, 0.0]
    cl_sl["events"] = [{"name": "Hit", "t": 0.35, "by": "Left Leg"}]
    rep_sl = VR.validate_clip(cl_sl, category="combat", root=H.ROOT)
    assert rep_sl["status"] == "fail" and rep_sl["pass"] is False, rep_sl
    assert any("stationary" in p for p in rep_sl["problems"]), rep_sl["problems"]


def test_t5_r7_pipeline_guard_rejects_nondict_ledger_and_malformed_provenance(tmp_path: Path) -> None:
    H.ensure_anim_path()
    import pipeline_guard as PG  # noqa: PLC0415

    slash_prod = H.read_clip_json(Path(H.BUILD_ANIM_DIR) / "KatanaSlash.clip.json")
    name = "E2E_T5_BadLedger"
    clip_path = tmp_path / "build" / "animations" / f"{name}.clip.json"
    H.write_clip_json(slash_prod, clip_path)
    H.write_dummy_visual_artifacts(tmp_path / "build" / "animations", name)

    mpath = tmp_path / ".verify" / "make" / f"{name}.json"
    mpath.parent.mkdir(parents=True, exist_ok=True)

    malformed_ledgers: list[tuple[str, object]] = [
        ("list_root", ["not_a_dict"]),
        ("str_root", "not_a_dict"),
        ("int_root", 42),
        ("prov_str", {"status": "pass", "provenance": "bad", "stages": []}),
        ("prov_list", {"status": "pass", "provenance": ["bad"], "stages": []}),
        ("stages_int", {"status": "pass", "provenance": {}, "stages": 123, "skipped_tools": "bad"}),
        (
            "nested_bad",
            {
                "status": "pass",
                "category": "combat",
                "provenance": {
                    "clip": f"build/animations/{name}.clip.json",
                    "clip_sha256": PG.sha256_file(str(clip_path)),
                    "tools_executed": "visual_review",
                    "owner_judge_artifact_cost": "bad",
                    "motion_critic_score": "bad",
                    "tournament": "bad",
                    "vision_flags": 123,
                },
                "stages": [{"stage": "gates", "ran": "bad"}],
            },
        ),
    ]
    for label, payload in malformed_ledgers:
        mpath.write_text(json.dumps(payload), encoding="utf-8")
        rep = PG.check_provenance(name, strict=True, root=str(tmp_path))
        assert rep["status"] == "fail", (label, rep)
        assert rep["failures"], (label, rep)


def test_t5_r8_anim_vision_and_validate_r6_reject_bad_by_gate_fps_and_stepped_bounds() -> None:
    H.ensure_anim_path()
    import anim_vision as AV  # noqa: PLC0415
    import clip as C  # noqa: PLC0415
    import validate_r6 as VR  # noqa: PLC0415

    slash_prod = H.read_clip_json(Path(H.BUILD_ANIM_DIR) / "KatanaSlash.clip.json")
    rig_obj = C.load_rig("R6", root=H.ROOT)

    # 1. Unhashable / non-string events[].by must FAIL cleanly in both AV and VR
    for bad_by in (["Right Arm"], {"a": 1}, 123, True):
        cl_by = copy.deepcopy(slash_prod)
        cl_by["events"] = [{"name": "Hit", "t": 0.3, "by": bad_by}]
        av_by = AV.score_clip(cl_by, category="combat", root=H.ROOT)
        assert av_by["gate"] == "FAIL" and av_by["overall"] == 0.0, (bad_by, av_by)
        assert "INVALID_EVENTS" in av_by["flags"], (bad_by, av_by["flags"])
        vr_by = VR.validate_clip(cl_by, category="combat", root=H.ROOT)
        assert vr_by["status"] == "fail" and vr_by["pass"] is False, (bad_by, vr_by)
        assert any("events:" in p for p in vr_by["problems"]), (bad_by, vr_by["problems"])

    # Direct _safe_metrics defense-in-depth with unhashable by
    cl_by_raw = copy.deepcopy(slash_prod)
    cl_by_raw["events"] = [{"name": "Hit", "t": 0.3, "by": ["Right Arm"]}]
    frames_ok = C.world_frames(slash_prod, rig_obj)
    m_av, flags_av = AV._safe_metrics(cl_by_raw, rig_obj, frames_ok)
    assert any(f.startswith("METRICS_ERROR") for f in flags_av) or isinstance(m_av, dict)
    m_vr = VR._safe_metrics(cl_by_raw, rig_obj, frames_ok)
    assert isinstance(m_vr.get("problems"), list) and m_vr["problems"]

    # events[].by = None on non-Hit event remains valid
    cl_by_none = copy.deepcopy(slash_prod)
    cl_by_none["events"][0]["by"] = None
    assert AV.score_clip(cl_by_none, category="combat", root=H.ROOT)["gate"] != "FAIL"
    assert VR.validate_clip(cl_by_none, category="combat", root=H.ROOT)["pass"] is True

    # 2. Invalid gate values (str, None, list, bool, NaN, Inf) must FAIL cleanly in AV and VR
    bad_gates: list[tuple[str, dict[str, object]]] = [
        ("pop_str", {"pop_deg": "bad"}),
        ("hit_str", {"hit_before": "bad"}),
        ("slide_none", {"foot_slide": None}),
        ("pop_list", {"pop_deg": [15.0]}),
        ("pop_bool", {"pop_deg": True}),
        ("pop_nan", {"pop_deg": float("nan")}),
        ("pop_inf", {"pop_deg": float("inf")}),
    ]
    for label, g_bad in bad_gates:
        cl_g = copy.deepcopy(slash_prod)
        cl_g["gate"] = g_bad
        av_g = AV.score_clip(cl_g, category="combat", root=H.ROOT)
        assert av_g["gate"] == "FAIL" and av_g["overall"] == 0.0, (label, av_g)
        assert "INVALID_CLIP" in av_g["flags"], (label, av_g["flags"])
        vr_g = VR.validate_clip(cl_g, category="combat", root=H.ROOT)
        assert vr_g["status"] == "fail" and vr_g["pass"] is False, (label, vr_g)
        assert any("gate:" in p for p in vr_g["problems"]), (label, vr_g["problems"])

    # Direct _safe_metrics defense-in-depth with invalid gate value
    cl_g_raw = copy.deepcopy(slash_prod)
    cl_g_raw["gate"] = {"pop_deg": "bad"}
    _, flags_g_av = AV._safe_metrics(cl_g_raw, rig_obj, frames_ok)
    assert any(f.startswith("METRICS_ERROR") for f in flags_g_av), flags_g_av
    m_g_vr = VR._safe_metrics(cl_g_raw, rig_obj, frames_ok)
    assert any("metrics:" in p for p in m_g_vr["problems"]), m_g_vr["problems"]

    # Valid numeric gate override still passes
    cl_g_ok = copy.deepcopy(slash_prod)
    cl_g_ok["gate"] = {"pop_deg": 25.0}
    assert AV.score_clip(cl_g_ok, category="combat", root=H.ROOT)["gate"] == "PASS"
    assert VR.validate_clip(cl_g_ok, category="combat", root=H.ROOT)["pass"] is True

    # 3. Excessive fps (> 10000.0) and stepped frame-span overflow/DoS must FAIL cleanly without hang or OverflowError
    for bad_fps in (10000.1, 1e308):
        cl_f = copy.deepcopy(slash_prod)
        cl_f["fps"] = bad_fps
        cl_f["stepped"] = [[0.1, 0.2, 1]]
        av_f = AV.score_clip(cl_f, category="combat", root=H.ROOT)
        assert av_f["gate"] == "FAIL" and av_f["overall"] == 0.0, (bad_fps, av_f)
        assert "INVALID_FPS" in av_f["flags"], (bad_fps, av_f["flags"])
        vr_f = VR.validate_clip(cl_f, category="combat", root=H.ROOT)
        assert vr_f["status"] == "fail" and vr_f["pass"] is False, (bad_fps, vr_f)
        assert any("fps:" in p for p in vr_f["problems"]), (bad_fps, vr_f["problems"])

    step_overflow_cases: list[tuple[str, float | None, list[list[float]]]] = [
        ("1e308_bounds", 60.0, [[1e308, 1e308, 1]]),
        ("huge_span_1e10", 60.0, [[0.0, 1e10, 1]]),
        ("huge_span_1e306", 60.0, [[0.0, 1e306, 1]]),
        ("omitted_fps_huge_span", None, [[0.0, 10000.0, 1]]),
    ]
    for label, fps_val, bad_stepped in step_overflow_cases:
        cl_s = copy.deepcopy(slash_prod)
        if fps_val is None:
            cl_s.pop("fps", None)
        else:
            cl_s["fps"] = fps_val
        cl_s["stepped"] = bad_stepped
        av_s = AV.score_clip(cl_s, category="combat", root=H.ROOT)
        assert av_s["gate"] == "FAIL" and av_s["overall"] == 0.0, (label, av_s)
        assert "INVALID_STEPPED" in av_s["flags"], (label, av_s["flags"])
        vr_s = VR.validate_clip(cl_s, category="combat", root=H.ROOT)
        assert vr_s["status"] == "fail" and vr_s["pass"] is False, (label, vr_s)
        assert any("stepped:" in p for p in vr_s["problems"]), (label, vr_s["problems"])

    # Valid stepped window still passes both AV and VR
    cl_s_ok = copy.deepcopy(slash_prod)
    cl_s_ok["stepped"] = [[0.0, 0.2, 2]]
    assert AV.score_clip(cl_s_ok, category="combat", root=H.ROOT)["gate"] == "PASS"
    assert VR.validate_clip(cl_s_ok, category="combat", root=H.ROOT)["pass"] is True


def test_t5_r8_pipeline_guard_strict_rejects_unhashable_keys_and_nonfinite_scores(tmp_path: Path) -> None:
    H.ensure_anim_path()
    import pipeline_guard as PG  # noqa: PLC0415

    slash_prod = H.read_clip_json(Path(H.BUILD_ANIM_DIR) / "KatanaSlash.clip.json")
    name = "E2E_T5_PG8"
    clip_path = tmp_path / "build" / "animations" / f"{name}.clip.json"
    H.write_clip_json(slash_prod, clip_path)
    H.write_dummy_visual_artifacts(tmp_path / "build" / "animations", name)

    mpath = tmp_path / ".verify" / "make" / f"{name}.json"
    mpath.parent.mkdir(parents=True, exist_ok=True)

    base_rec = H.make_valid_make_record(
        name,
        clip_path,
        category="combat",
        vision_overall=80.56,
        vision_gate="PASS",
        artifact_cost=0.05,
        motion_critic_score=0.75,
        engine="hymotion",
        root=tmp_path,
    )
    mpath.write_text(json.dumps(base_rec), encoding="utf-8")
    assert PG.check_provenance(name, strict=True, root=str(tmp_path))["status"] == "pass"

    # 1. Unhashable / non-string stage or command keys must fail cleanly without TypeError
    bad_key_cases: list[tuple[str, object]] = [
        ("stage_list", [{"stage": ["gates"]}]),
        ("stage_dict", [{"stage": {"name": "gates"}}]),
        ("stage_int", [{"stage": 123}]),
        ("cmd_list", [{"stage": "gates", "ran": [{"command": ["metrics"], "exit": 0}]}]),
        ("cmd_dict", [{"stage": "gates", "ran": [{"command": {"cmd": "metrics"}, "exit": 0}]}]),
    ]
    for label, bad_stages in bad_key_cases:
        rec_k = copy.deepcopy(base_rec)
        rec_k["stages"] = bad_stages
        mpath.write_text(json.dumps(rec_k), encoding="utf-8")
        rep_k = PG.check_provenance(name, strict=True, root=str(tmp_path))
        assert rep_k["status"] == "fail", (label, rep_k)
        assert rep_k["failures"], (label, rep_k)

    # 2. bool / NaN / Inf / out-of-range owner_judge_artifact_cost must fail under strict=True
    for bad_art in (float("nan"), float("-inf"), float("inf"), False, True, -0.01, 1.01):
        rec_a = copy.deepcopy(base_rec)
        rec_a["provenance"]["owner_judge_artifact_cost"] = bad_art
        mpath.write_text(json.dumps(rec_a), encoding="utf-8")
        rep_a = PG.check_provenance(name, strict=True, root=str(tmp_path))
        assert rep_a["status"] == "fail", (bad_art, rep_a)
        assert any("owner_judge_artifact_cost" in f for f in rep_a["failures"]), (bad_art, rep_a["failures"])

    # 3. bool / NaN / Inf / out-of-range motion_critic_score must fail under strict=True (both hymotion and direct)
    for eng in ("hymotion", "direct"):
        for bad_mc in (float("nan"), float("inf"), float("-inf"), True, False, -0.1, 1.1):
            rec_m = copy.deepcopy(base_rec)
            rec_m["provenance"]["tournament"] = {"engine": eng}
            rec_m["provenance"]["motion_critic_score"] = bad_mc
            mpath.write_text(json.dumps(rec_m), encoding="utf-8")
            rep_m = PG.check_provenance(name, strict=True, root=str(tmp_path))
            assert rep_m["status"] == "fail", (eng, bad_mc, rep_m)
            assert any("motion_critic_score" in f for f in rep_m["failures"]), (eng, bad_mc, rep_m["failures"])

    # 4. bool / NaN / Inf / out-of-range vision_overall must fail under strict=True
    for bad_vo in (float("nan"), float("inf"), float("-inf"), True, False, -1.0, 100.1):
        rec_v = copy.deepcopy(base_rec)
        rec_v["provenance"]["vision_overall"] = bad_vo
        mpath.write_text(json.dumps(rec_v), encoding="utf-8")
        rep_v = PG.check_provenance(name, strict=True, root=str(tmp_path))
        assert rep_v["status"] == "fail", (bad_vo, rep_v)
        assert any("vision_overall" in f for f in rep_v["failures"]), (bad_vo, rep_v["failures"])


def test_t5_r9_pipeline_guard_rejects_bool_and_nonint_ran_exits_and_vision_failures(tmp_path: Path) -> None:
    H.ensure_anim_path()
    import pipeline_guard as PG  # noqa: PLC0415

    slash_prod = H.read_clip_json(Path(H.BUILD_ANIM_DIR) / "KatanaSlash.clip.json")
    name = "E2E_T5_PG9"
    clip_path = tmp_path / "build" / "animations" / f"{name}.clip.json"
    H.write_clip_json(slash_prod, clip_path)
    H.write_dummy_visual_artifacts(tmp_path / "build" / "animations", name)

    mpath = tmp_path / ".verify" / "make" / f"{name}.json"
    mpath.parent.mkdir(parents=True, exist_ok=True)

    base_rec = H.make_valid_make_record(
        name,
        clip_path,
        category="combat",
        vision_overall=80.56,
        vision_gate="PASS",
        artifact_cost=0.05,
        motion_critic_score=0.75,
        engine="hymotion",
        root=tmp_path,
    )
    mpath.write_text(json.dumps(base_rec), encoding="utf-8")
    assert PG.check_provenance(name, strict=True, root=str(tmp_path))["status"] == "pass"

    # 1. Boolean False/True, float 0.0, str "0", None, and missing "exit" must FAIL for metrics/proc_gates/validate_r6/vision
    bad_exit_values: list[tuple[str, object, bool]] = [
        ("bool_false", False, True),
        ("bool_true", True, True),
        ("float_zero", 0.0, True),
        ("str_zero", "0", True),
        ("none_exit", None, True),
        ("nonzero_one", 1, True),
        ("missing_exit", None, False),
    ]
    for cmd_name in ("metrics", "proc_gates", "validate_r6", "vision"):
        for label, exit_val, include_key in bad_exit_values:
            rec_e = copy.deepcopy(base_rec)
            for row in rec_e["stages"][0]["ran"]:
                if row.get("command") == cmd_name:
                    if include_key:
                        row["exit"] = exit_val
                    else:
                        row.pop("exit", None)
            mpath.write_text(json.dumps(rec_e), encoding="utf-8")
            rep_strict = PG.check_provenance(name, strict=True, root=str(tmp_path))
            assert rep_strict["status"] == "fail", (cmd_name, label, rep_strict)
            assert any(cmd_name in f or "anim_vision" in f for f in rep_strict["failures"]), (
                cmd_name, label, rep_strict["failures"]
            )
            rep_nonstrict = PG.check_provenance(name, strict=False, root=str(tmp_path))
            assert rep_nonstrict["status"] == "fail", (cmd_name, label, rep_nonstrict)


def test_t5_r9_anim_vision_cli_score_compare_skips_sheet_on_invalid_and_writes_json(tmp_path: Path) -> None:
    H.ensure_anim_path()
    import anim_vision as AV  # noqa: PLC0415

    slash_path = Path(H.BUILD_ANIM_DIR) / "KatanaSlash.clip.json"
    slash_clip = H.read_clip_json(slash_path)
    one_clip = H.make_one_frame_clip(name="E2E_T5_OneFrameSheet")
    no_times = {"rig": "R6", "joints": {}}
    non_dict = ["not-a-clip"]

    # 1. CLI `score --sheet --json` on structurally invalid clips must NOT crash, must skip --sheet, write --json, and exit 1
    bad_cases: list[tuple[str, object, str]] = [
        ("one_frame", one_clip, "TOO_SHORT"),
        ("no_times", no_times, "INVALID_TIMES"),
        ("non_dict", non_dict, "INVALID_CLIP"),
    ]
    for label, payload, expected_flag in bad_cases:
        c_p = tmp_path / f"{label}.clip.json"
        s_p = tmp_path / f"{label}.vision.png"
        j_p = tmp_path / f"{label}.vision.json"
        c_p.write_text(json.dumps(payload), encoding="utf-8")
        proc = H.run_cli(
            ["kit/anim/anim_vision.py", "score", str(c_p), "--sheet", str(s_p), "--json", str(j_p)],
            timeout=30,
        )
        assert proc.returncode == 1, (label, proc.returncode, proc.stdout, proc.stderr)
        assert j_p.is_file(), f"{label}: --json was not written"
        assert not s_p.exists(), f"{label}: --sheet should be skipped on structurally invalid clip"
        j_data = json.loads(j_p.read_text(encoding="utf-8"))
        assert j_data["gate"] == "FAIL" and j_data["overall"] == 0.0
        assert expected_flag in j_data["flags"], (label, j_data["flags"])

    # Invalid --category writes --json and exits 2
    bad_cat_json = tmp_path / "bad_cat.vision.json"
    proc_cat = H.run_cli(
        ["kit/anim/anim_vision.py", "score", str(slash_path), "--category", "nonexistent_cat_xyz", "--json", str(bad_cat_json)],
        timeout=30,
    )
    assert proc_cat.returncode == 2
    assert bad_cat_json.is_file()
    assert json.loads(bad_cat_json.read_text(encoding="utf-8"))["status"] == "fail"

    # Positive control: valid KatanaSlash AND structurally valid failing baseline DodgeRoll BOTH render --sheet and write --json
    baseline_path = H.find_baseline_dodgeroll_path()
    for label, c_path, cat_name, exp_rc in (
        ("valid_slash", slash_path, "combat", 0),
        ("baseline_fail", Path(baseline_path), "acrobatic", 1),
    ):
        s_ok = tmp_path / f"{label}.vision.png"
        j_ok = tmp_path / f"{label}.vision.json"
        proc_ok = H.run_cli(
            ["kit/anim/anim_vision.py", "score", str(c_path), "--category", cat_name, "--sheet", str(s_ok), "--json", str(j_ok)],
            timeout=60,
        )
        assert proc_ok.returncode == exp_rc, (label, proc_ok.returncode, proc_ok.stderr)
        assert j_ok.is_file() and s_ok.is_file() and s_ok.read_bytes()[:8] == b"\x89PNG\r\n\x1a\n"

    # 2. compare_to_reference / compare_clips / score_clip(..., ref_clip=...) reject malformed inputs cleanly
    for bad_in in ({"bad": 1}, None, [], one_clip, no_times):
        cmp_ref_a = AV.compare_to_reference(bad_in, slash_clip, root=H.ROOT)  # type: ignore[arg-type]
        assert cmp_ref_a["status"] == "fail" and cmp_ref_a["score"] == 0.0 and cmp_ref_a["flags"]
        cmp_ref_b = AV.compare_to_reference(slash_clip, bad_in, root=H.ROOT)  # type: ignore[arg-type]
        assert cmp_ref_b["status"] == "fail" and cmp_ref_b["score"] == 0.0 and cmp_ref_b["flags"]

        cmp_cl_a = AV.compare_clips(bad_in, slash_clip, root=H.ROOT)  # type: ignore[arg-type]
        assert cmp_cl_a["status"] == "fail" and cmp_cl_a["a"]["gate"] == "FAIL"
        cmp_cl_b = AV.compare_clips(slash_clip, bad_in, root=H.ROOT)  # type: ignore[arg-type]
        assert cmp_cl_b["status"] == "fail" and cmp_cl_b["b"]["gate"] == "FAIL"

        if bad_in is not None:
            sc_ref = AV.score_clip(slash_clip, ref_clip=bad_in, category="combat", root=H.ROOT)  # type: ignore[arg-type]
            assert sc_ref["gate"] == "FAIL" and sc_ref["overall"] == 0.0
            assert "INVALID_REFERENCE" in sc_ref["flags"]
            assert sc_ref["reference_alignment"]["status"] == "fail"

    # Positive reference alignment still works
    sc_ref_ok = AV.score_clip(slash_clip, ref_clip=slash_clip, category="combat", root=H.ROOT)
    assert sc_ref_ok["gate"] == "PASS" and sc_ref_ok["reference_alignment"]["score"] >= 95.0

    # 3. CLI `compare` handles malformed clip_a or clip_b cleanly without KeyError
    bad_nt_path = tmp_path / "bad_notimes.clip.json"
    bad_nt_path.write_text(json.dumps({"bad": 1}), encoding="utf-8")
    cmp_s1 = tmp_path / "cmp_bad_a.png"
    cmp_j1 = tmp_path / "cmp_bad_a.json"
    p_cmp1 = H.run_cli(
        ["kit/anim/anim_vision.py", "compare", str(bad_nt_path), str(slash_path), "--sheet", str(cmp_s1), "--json", str(cmp_j1)],
        timeout=30,
    )
    assert p_cmp1.returncode == 1
    assert cmp_j1.is_file() and not cmp_s1.exists()
    assert json.loads(cmp_j1.read_text(encoding="utf-8"))["status"] == "fail"

    cmp_s2 = tmp_path / "cmp_bad_b.png"
    cmp_j2 = tmp_path / "cmp_bad_b.json"
    p_cmp2 = H.run_cli(
        ["kit/anim/anim_vision.py", "compare", str(slash_path), str(bad_nt_path), "--sheet", str(cmp_s2), "--json", str(cmp_j2)],
        timeout=30,
    )
    assert p_cmp2.returncode == 1
    assert cmp_j2.is_file() and cmp_s2.is_file() and cmp_s2.read_bytes()[:8] == b"\x89PNG\r\n\x1a\n"
    assert json.loads(cmp_j2.read_text(encoding="utf-8"))["status"] == "fail"


def test_t5_r9_anim_vision_propagates_metrics_slide_declaration_faults() -> None:
    H.ensure_anim_path()
    import anim_vision as AV  # noqa: PLC0415
    import loved_lib as LL  # noqa: PLC0415
    import validate_r6 as VR  # noqa: PLC0415

    slash_prod = H.read_clip_json(Path(H.BUILD_ANIM_DIR) / "KatanaSlash.clip.json")

    # 1. Unreadable / malformed slides must FAIL both validate_r6 and anim_vision (INVALID_SLIDES)
    for bad_slides in (
        "bad",
        [{"foot": "bad", "from": 0.0, "to": 0.2, "kind": "skid"}],
        [{"foot": "Right Leg", "from": 0.4, "to": 0.1, "kind": "skid"}],
        [{"foot": "Right Leg", "from": True, "to": 0.2, "kind": "skid"}],
    ):
        cl_bad = copy.deepcopy(slash_prod)
        cl_bad["slides"] = bad_slides
        vr_rep = VR.validate_clip(cl_bad, category="combat", root=H.ROOT)
        av_rep = AV.score_clip(cl_bad, category="combat", root=H.ROOT)
        assert vr_rep["pass"] is False, (bad_slides, vr_rep)
        assert av_rep["gate"] == "FAIL" and av_rep["overall"] <= 52.0, (bad_slides, av_rep)
        assert "INVALID_SLIDES" in av_rep["flags"], (bad_slides, av_rep["flags"])

    # 2. Stale / false slide declaration must FAIL both validate_r6 and anim_vision (SLIDE_FAULT)
    cl_stale = copy.deepcopy(slash_prod)
    cl_stale["slides"] = [{"foot": "Right Leg", "from": 0.0, "to": 0.3, "kind": "skid"}]
    vr_stale = VR.validate_clip(cl_stale, category="combat", root=H.ROOT)
    av_stale = AV.score_clip(cl_stale, category="combat", root=H.ROOT)
    assert vr_stale["pass"] is False, vr_stale
    assert av_stale["gate"] == "FAIL" and av_stale["overall"] <= 52.0, av_stale
    assert "SLIDE_FAULT" in av_stale["flags"], av_stale["flags"]

    # 3. Positive control: valid slides in approach_a/dodge_roll and loved_lib s15259391918_6 must NOT trigger slide faults
    proto_roll = H.read_clip_json(Path(H.PROTOTYPES_DIR) / "approach_a" / "dodge_roll" / "dodge_roll.clip.json")
    av_proto = AV.score_clip(proto_roll, category="acrobatic", root=H.ROOT)
    assert av_proto["gate"] != "FAIL", av_proto
    assert not any(f in ("INVALID_SLIDES", "SLIDE_FAULT") for f in av_proto["flags"]), av_proto["flags"]

    if LL.available():
        parkour, _, _ = LL.loved_clip("s15259391918_6")
        av_pk = AV.score_clip(parkour, category="acrobatic", root=H.ROOT)
        assert av_pk["gate"] == "PASS", av_pk
        assert not any(f in ("INVALID_SLIDES", "SLIDE_FAULT") for f in av_pk["flags"]), av_pk["flags"]






