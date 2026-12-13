"""test_e2e_anim_t4.py — Tier 4 Real-World Production Scenario Suite (6 tests).

Exercises full production `make_orchestrator` runs with Blender 3-view renders,
strict provenance enforcement, 5-category synthesis & `loved_lib` regression sweep,
prototype-to-production export parity, and full repository compliance checks.
"""

from __future__ import annotations

import glob
import json
import os
import shutil
from pathlib import Path

import numpy as np

import e2e_helpers as H

KIT_PY_FILE_TIMEOUT = 1800
HAS_BLENDER_ENV = bool(
    shutil.which("blender") or os.path.isfile(r"C:\Program Files\Blender Foundation\Blender 5.2\blender.exe")
)


def test_t4_scenario1_production_dodgeroll_make_and_baseline_regression() -> None:
    H.ensure_anim_path()
    import anim_vision as AV  # noqa: PLC0415
    import loved_lib as LL  # noqa: PLC0415
    import make_orchestrator as MO  # noqa: PLC0415
    import pipeline_guard as PG  # noqa: PLC0415
    import validate_r6 as VR  # noqa: PLC0415

    baseline = H.load_baseline_dodgeroll_clip()
    base_vision = AV.score_clip(baseline, category="acrobatic", clip_name="Baseline_DodgeRoll")
    base_val = VR.validate_clip(baseline, category="acrobatic", root=H.ROOT)
    assert base_vision["gate"] == "FAIL", f"Baseline DodgeRoll must FAIL anim_vision: {base_vision}"
    assert base_val["pass"] is False, f"Baseline DodgeRoll must FAIL validate_r6: {base_val}"

    with H.e2e_piece_scope("E2E_T4_DodgeRoll") as name:
        rep = MO.run_make(
            name,
            "athletic forward parkour dodge roll with tucked shoulder roll and -Z recovery",
            dossier="dodgeroll",
            category="acrobatic",
            candidates=1,
            skip_tools=("block",),
            why="e2e fresh piece without prior blocking state",
            root=H.ROOT,
        )
        assert rep["status"] == "pass", f"Production DodgeRoll make failed: {rep}"

        clip_path = Path(H.BUILD_ANIM_DIR) / f"{name}.clip.json"
        gif_path = Path(H.BUILD_ANIM_DIR) / f"{name}.review.gif"
        strip_path = Path(H.BUILD_ANIM_DIR) / f"{name}.review_strip.png"
        vision_path = Path(H.BUILD_ANIM_DIR) / f"{name}.vision.png"
        for artifact in (clip_path, gif_path, strip_path, vision_path):
            assert artifact.is_file() and artifact.stat().st_size > 512, f"Missing artifact: {artifact}"

        prod_clip = H.read_clip_json(clip_path)
        H.assert_canonical_r6_clip(prod_clip, min_frames=20)
        prod_vision = AV.score_clip(prod_clip, category="acrobatic", clip_name=name)
        prod_val = VR.validate_clip(prod_clip, category="acrobatic", root=H.ROOT)
        assert prod_vision["gate"] != "FAIL", prod_vision["flags"]
        assert prod_val["pass"] is True, prod_val["problems"]
        assert prod_vision["overall"] > base_vision["overall"]

        guard = PG.check_provenance(name, strict=True, root=H.ROOT)
        assert guard["status"] == "pass", guard

        if LL.available():
            loved_roll, _, _ = LL.loved_clip("s15259391918_6")
            align = AV.compare_to_reference(prod_clip, loved_roll)
            assert float(align["score"]) > 0.0


def test_t4_scenario2_multi_category_production_pack_with_3view_renders() -> None:
    H.ensure_anim_path()
    import anim_vision as AV  # noqa: PLC0415
    import make_orchestrator as MO  # noqa: PLC0415
    import pipeline_guard as PG  # noqa: PLC0415
    import validate_r6 as VR  # noqa: PLC0415

    # Discover optional idle/emote dossier if created by M1/M3
    idle_dossier = None
    for cand in ("idle_emote", "idle", "emote", "punch_idle", "floss_emote"):
        if os.path.isfile(os.path.join(H.DOSSIERS_DIR, f"{cand}.json")):
            idle_dossier = cand
            break
    if idle_dossier is None and os.path.isdir(H.DOSSIERS_DIR):
        for dp in sorted(Path(H.DOSSIERS_DIR).glob("*.json")):
            try:
                ddata = json.loads(dp.read_text(encoding="utf-8"))
                dcat = str(ddata.get("category") or "").strip().lower().replace("-", "_")
                if dcat in ("idle_emote", "idle", "emote"):
                    idle_dossier = dp.stem
                    break
            except Exception:
                continue

    specs = [
        ("locomotion", "fast_lean_sprint", "fast athletic forward lean sprint cycle"),
        ("combat", "katana_kesa", "diagonal katana kesa slash with clean follow-through"),
        ("acrobatic", "acro_flips", "dynamic acrobatic flip with clean tucked landing"),
        ("idle_emote", idle_dossier, "relaxed athletic idle breathing and weight shift emote"),
    ]

    for category, dossier, brief in specs:
        with H.e2e_piece_scope(f"E2E_T4_{category}") as name:
            kwargs = {
                "category": category,
                "candidates": 1,
                "skip_tools": ("block",),
                "why": "e2e fresh piece without prior blocking state",
                "root": H.ROOT,
            }
            if dossier is not None:
                kwargs["dossier"] = dossier
            rep = MO.run_make(name, brief, **kwargs)
            assert rep["status"] == "pass", f"Production make failed for {category}: {rep}"

            clip_path = Path(H.BUILD_ANIM_DIR) / f"{name}.clip.json"
            assert clip_path.is_file()
            assert (Path(H.BUILD_ANIM_DIR) / f"{name}.review.gif").is_file()
            assert (Path(H.BUILD_ANIM_DIR) / f"{name}.review_strip.png").is_file()
            assert (Path(H.BUILD_ANIM_DIR) / f"{name}.vision.png").is_file()

            clip = H.read_clip_json(clip_path)
            H.assert_canonical_r6_clip(clip, min_frames=16)
            v_rep = AV.score_clip(clip, category=category, clip_name=name)
            r_rep = VR.validate_clip(clip, category=category, root=H.ROOT)
            assert v_rep["gate"] != "FAIL", f"{category} failed anim_vision: {v_rep['flags']}"
            assert r_rep["pass"] is True, f"{category} failed validate_r6: {r_rep['problems']}"

            guard = PG.check_provenance(name, strict=True, root=H.ROOT)
            assert guard["status"] == "pass", f"{category} failed strict provenance: {guard}"


def test_t4_scenario3_loved_lib_5_category_regression_sweep() -> None:
    H.ensure_anim_path()
    import anim_vision as AV  # noqa: PLC0415
    import owner_judge as OJ  # noqa: PLC0415
    import validate_r6 as VR  # noqa: PLC0415

    loved_cases = [
        ("s15259391918_6", "acrobatic"),
        ("s136548520660837_3", "locomotion"),
        ("s12510269939_2", "combat"),
        ("s80460719695191_1", "idle_emote"),
        ("s6830462326_10", "idle_emote"),
        ("s16334543300_81", "combat"),
    ]
    for cid, cat in loved_cases:
        clip = H.loved_clip_or_skip(cid)
        H.assert_canonical_r6_clip(clip, min_frames=20)
        v_rep = AV.score_clip(clip, category=cat, clip_name=cid)
        r_rep = VR.validate_clip(clip, category=cat, root=H.ROOT)
        assert v_rep["gate"] != "FAIL", f"Loved clip {cid} ({cat}) falsely failed anim_vision: {v_rep}"
        assert r_rep["pass"] is True, f"Loved clip {cid} ({cat}) falsely failed validate_r6: {r_rep}"

    # Verify baseline defective DodgeRoll fails
    baseline = H.load_baseline_dodgeroll_clip()
    assert AV.score_clip(baseline, category="acrobatic")["gate"] == "FAIL"
    assert VR.validate_clip(baseline, category="acrobatic", root=H.ROOT)["pass"] is False

    # Verify bad locomotion clips do not score cleanly above loved Parkour Roll
    model = OJ.load(os.path.join(H.ROOT, OJ.MODEL))
    loved_roll = H.loved_clip_or_skip("s15259391918_6")
    for bad_id in ("d1595359_0_1", "d1881301_0_1"):
        bad_clip = H.loved_clip_or_skip(bad_id)
        bad_v = AV.score_clip(bad_clip, category="locomotion", clip_name=bad_id)
        assert bad_v["gate"] != "PASS", f"Bad clip {bad_id} falsely passed anim_vision: {bad_v}"
        assert OJ.score(bad_clip, model=model) <= OJ.score(loved_roll, model=model)


def test_t4_scenario4_prototype_to_production_and_export_parity(tmp_path: Path) -> None:
    H.ensure_anim_path()
    import clip as C  # noqa: PLC0415
    import export_clip as EC  # noqa: PLC0415
    import motionbricks_bridge as MB  # noqa: PLC0415
    import r6_native_synth as RNS  # noqa: PLC0415

    proto_root = Path(H.PROTOTYPES_DIR)
    assert proto_root.is_dir(), f"M2 prototype directory missing: {proto_root}"

    approaches = H.collect_prototype_approaches(proto_root)
    assert len(approaches) >= 2, (
        f"Expected >= 2 distinct rendered approach directories in {proto_root}, found {list(approaches.keys())}"
    )
    total_bundles = 0
    for approach_name, cats in approaches.items():
        missing = set(H.PROTOTYPE_CATEGORIES) - set(cats.keys())
        assert not missing, f"Approach {approach_name!r} missing rendered bundles for: {sorted(missing)}"
        total_bundles += len(cats)
    assert total_bundles >= 10, f"Expected >= 10 rendered prototype bundles across >= 2 approaches, found {total_bundles}"

    H.validate_prototype_comparison_report(proto_root)

    # Export parity across all 5 production deliverables through GLB and Lune KeyframeSequence
    rig = C.load_rig("R6", root=H.ROOT)
    for dname in ("DodgeRoll", "FastLeanSprint", "KatanaSlash", "AcroFlips", "IdleEmote"):
        d_clip_path = Path(H.BUILD_ANIM_DIR) / f"{dname}.clip.json"
        assert d_clip_path.is_file(), f"Missing production deliverable: {d_clip_path}"
        d_clip = H.read_clip_json(d_clip_path)
        H.assert_canonical_r6_clip(d_clip, min_frames=16)
        d_glb = tmp_path / f"{dname}.glb"
        d_glb_meta = EC.glb(d_clip, rig, str(d_glb))
        d_doc, _ = EC.read_glb(str(d_glb))
        assert d_glb_meta["frames"] == len(d_clip["times"])
        assert set(H.R6_JOINTS) <= {n["name"] for n in d_doc["nodes"] if "name" in n}

        d_kfs = H.run_lune_kfs_parity(d_clip_path, tmp_path, rig_name="R6")
        assert d_kfs["ok"] is True, f"{dname} lune KFS failed: {d_kfs}"
        assert d_kfs["className"] == "KeyframeSequence"
        assert d_kfs["issues"] == {} or d_kfs["issues"] == [], f"{dname} KFS issues: {d_kfs['issues']}"
        assert len(d_clip["times"]) <= d_kfs["keyframes"] <= len(d_clip["times"]) + len(d_clip.get("events", [])) + 8
        assert set(H.R6_JOINTS) <= set(d_kfs["poseNames"]), f"{dname} missing R6 poseNames: {d_kfs['poseNames']}"

    r15 = MB.soma_to_r15_clip(MB.synthesize_soma_inbetween({"kind": "walk", "duration": 0.6}, fps=60), root=H.ROOT)
    r15_path = H.write_clip_json(r15, tmp_path / "prod_r15.clip.json")
    folded_path = tmp_path / "prod_folded.clip.json"
    p_fold = H.run_cmd(["lune", "run", "kit/anim/clip_of.luau", r15_path, str(folded_path), "R6"], timeout=20)
    assert p_fold.returncode == 0, p_fold.stderr
    H.assert_canonical_r6_clip(H.read_clip_json(folded_path), min_frames=20)


def test_t4_scenario5_full_compliance_and_locked_files_hygiene() -> None:
    import test_anim_route_text as ART  # noqa: PLC0415

    rc = H.run_cli(["kit/anim/route_card.py", "check", "--json"], timeout=20)
    assert rc.returncode == 0, rc.stdout
    assert H.parse_json_output(rc.stdout)["status"] == "pass"

    assert ART.route_text_problems(H.ROOT) == []

    diff_p = H.run_cmd(["git", "diff", "--", *H.LOCKED_FILES], timeout=20)
    assert diff_p.returncode == 0 and diff_p.stdout.strip() == ""
    diff_cached = H.run_cmd(["git", "diff", "--cached", "--", *H.LOCKED_FILES], timeout=20)
    assert diff_cached.returncode == 0 and diff_cached.stdout.strip() == ""
    assert not os.path.exists(os.path.join(H.ROOT, ".user_uploaded"))

    stale_build = glob.glob(os.path.join(H.BUILD_ANIM_DIR, "E2E_*"))
    stale_verify = glob.glob(os.path.join(H.VERIFY_MAKE_DIR, "E2E_*"))
    assert stale_build == [], f"Stale E2E files left in build/animations: {stale_build}"
    assert stale_verify == [], f"Stale E2E files left in .verify/make: {stale_verify}"


def test_t4_scenario6_motionbricks_onnx_and_hymotion_readiness_chain(tmp_path: Path) -> None:
    H.ensure_anim_path()
    import anim_vision as AV  # noqa: PLC0415
    import clip as C  # noqa: PLC0415
    import export_clip as EC  # noqa: PLC0415
    import hymotion_bridge as HB  # noqa: PLC0415
    import motionbricks_bridge as MB  # noqa: PLC0415
    import smpl_retarget as SR  # noqa: PLC0415
    import stylize_r6 as SR6  # noqa: PLC0415
    import validate_r6 as VR  # noqa: PLC0415

    hy_env = HB.check_environment()
    assert hy_env["schema"] == 1 and "ready" in hy_env

    mb_env = MB.check_environment(root=H.ROOT)
    assert mb_env["schema"] == 1

    if mb_env.get("ready"):
        runner = MB.MotionBricksONNXRunner(root=H.ROOT)
        ctx = MB.synthesize_soma_inbetween({"kind": "walk", "duration": 0.4}, fps=30)
        tgt = MB.synthesize_soma_inbetween({"kind": "run", "duration": 0.4}, fps=30)
        soma = runner.infer_segment(
            ctx["positions"][:4],
            ctx["rotations"][:4],
            tgt["positions"][:1],
            tgt["rotations"][:1],
        )
        r6_clip = MB.soma_to_r6_controllers(soma, name="E2E_T4_MB", loop=False, backend="cpu", root=H.ROOT)
        r6_clip = SR.resample_clip_fps(r6_clip, 60.0)
    else:
        soma = MB.synthesize_soma_inbetween({"kind": "run", "duration": 0.8}, fps=60)
        r6_clip = MB.soma_to_r6_controllers(soma, name="E2E_T4_MB", loop=False, backend="cpu", root=H.ROOT)
    styled = SR6.stylize_clip(r6_clip, preset="locomotion", root=H.ROOT)
    H.assert_canonical_r6_clip(styled, min_frames=12)

    v_rep = AV.score_clip(styled, category="locomotion", clip_name="E2E_T4_MB")
    r_rep = VR.validate_clip(styled, category="locomotion", root=H.ROOT)
    assert v_rep["gate"] != "FAIL", v_rep["flags"]
    assert r_rep["pass"] is True, r_rep["problems"]

    glb_path = tmp_path / "mb_styled.glb"
    EC.glb(styled, C.load_rig("R6", root=H.ROOT), str(glb_path))
    doc, _ = EC.read_glb(str(glb_path))
    assert len(doc["animations"]) == 1
