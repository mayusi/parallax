"""test_e2e_anim_t3.py — Tier 3 Cross-Feature Pairwise Integration Suite (12 tests).

Exercises end-to-end multi-module pipelines across generation, stylization/polish,
evaluation gates, strict provenance, reference comparison, prototypes, and exports.
"""

from __future__ import annotations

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


def test_t3_native_combat_stylize_polish_evaluate_strict_guard(tmp_path: Path) -> None:
    H.ensure_anim_path()
    import anim_vision as AV  # noqa: PLC0415
    import combat_polish as CP  # noqa: PLC0415
    import motion_critic as MC  # noqa: PLC0415
    import owner_faults as OF  # noqa: PLC0415
    import owner_judge as OJ  # noqa: PLC0415
    import pipeline_guard as PG  # noqa: PLC0415
    import proc_gates as PRG  # noqa: PLC0415
    import r6_native_synth as RNS  # noqa: PLC0415
    import stylize_r6 as SR6  # noqa: PLC0415
    import validate_r6 as VR  # noqa: PLC0415

    name = "E2E_T3_CombatChain"
    raw = RNS.synthesize_native_r6("overhead_cleave", name=name, style="aggressive", r6_backend="cpu", root=H.ROOT)["clip"]
    styled = SR6.stylize_clip(raw, preset="action", root=H.ROOT)
    polished = CP.retime_combat(styled, {"weight": "medium"})
    H.assert_canonical_r6_clip(polished, min_frames=16)

    v_rep = AV.score_clip(polished, category="combat", clip_name=name)
    r_rep = VR.validate_clip(polished, category="combat", root=H.ROOT)
    p_rep = PRG.check(polished, category="combat")
    faults = OF.faults(polished)
    model = OJ.load(os.path.join(H.ROOT, OJ.MODEL))
    cost, _ = OJ.artifacts(polished, model=model)
    mc_sc = MC.score(polished)

    assert v_rep["gate"] != "FAIL", v_rep["flags"]
    assert r_rep["pass"] is True, r_rep["problems"]
    assert p_rep["pass"] is True, p_rep
    assert faults == [], faults

    clip_path = tmp_path / "build" / "animations" / f"{name}.clip.json"
    H.write_clip_json(polished, clip_path)
    H.write_dummy_visual_artifacts(tmp_path / "build" / "animations", name)
    AV.render_vision_sheet(polished, v_rep, str(tmp_path / "build" / "animations" / f"{name}.vision.png"))

    rec = H.make_valid_make_record(
        name,
        clip_path,
        category="combat",
        vision_overall=float(v_rep["overall"]),
        vision_gate=str(v_rep["gate"]),
        vision_flags=list(v_rep["flags"]),
        artifact_cost=float(cost),
        motion_critic_score=float(mc_sc),
        root=tmp_path,
    )
    make_path = tmp_path / ".verify" / "make" / f"{name}.json"
    make_path.parent.mkdir(parents=True, exist_ok=True)
    make_path.write_text(json.dumps(rec, indent=1), encoding="utf-8")

    g_rep = PG.check_provenance(name, strict=True, root=str(tmp_path))
    assert g_rep["status"] == "pass", g_rep


def test_t3_loco_synth_stylize_validate_and_vision_locomotion() -> None:
    H.ensure_anim_path()
    import anim_vision as AV  # noqa: PLC0415
    import proc_gates as PRG  # noqa: PLC0415
    import r6_loco_synth as RLS  # noqa: PLC0415
    import stylize_r6 as SR6  # noqa: PLC0415
    import validate_r6 as VR  # noqa: PLC0415

    raw = RLS.synthesize_locomotion("fast_sprint")
    styled = SR6.stylize_clip(raw, preset="locomotion", root=H.ROOT)
    H.assert_canonical_r6_clip(styled, min_frames=20)

    v_rep = AV.score_clip(styled, category="locomotion", clip_name="E2E_T3_FastSprint")
    r_rep = VR.validate_clip(styled, category="locomotion", root=H.ROOT)
    p_rep = PRG.check(styled, category="locomotion")

    assert v_rep["gate"] != "FAIL", v_rep["flags"]
    assert r_rep["pass"] is True, r_rep["problems"]
    assert p_rep["pass"] is True, p_rep


def test_t3_motionbricks_tier0_idle_to_r6_and_idle_emote_gates() -> None:
    H.ensure_anim_path()
    import anim_vision as AV  # noqa: PLC0415
    import motionbricks_bridge as MB  # noqa: PLC0415
    import proc_gates as PRG  # noqa: PLC0415
    import validate_r6 as VR  # noqa: PLC0415

    soma = MB.synthesize_soma_inbetween({"kind": "idle", "duration": 1.2}, fps=60)
    clip = MB.soma_to_r6_controllers(soma, name="E2E_T3_Idle", loop=True, backend="cpu", root=H.ROOT)
    H.assert_canonical_r6_clip(clip, min_frames=20)

    v_rep = AV.score_clip(clip, category="idle_emote", clip_name="E2E_T3_Idle")
    r_rep = VR.validate_clip(clip, category="idle_emote", root=H.ROOT)
    p_rep = PRG.check(clip, category="idle")

    assert v_rep["gate"] != "FAIL", v_rep["flags"]
    assert r_rep["pass"] is True, r_rep["problems"]
    assert p_rep["pass"] is True, p_rep


def test_t3_smpl_retarget_tumble_to_acrobatic_gates_and_dossier() -> None:
    H.ensure_anim_path()
    import anim_vision as AV  # noqa: PLC0415
    import proc_dossier as PD  # noqa: PLC0415
    import smpl_retarget as SR  # noqa: PLC0415
    import validate_r6 as VR  # noqa: PLC0415

    smpl = H.make_synthetic_smpl_tumble(n_active=36, n_dead_tail=14, fps=30.0)
    clip = SR.retarget_smpl_to_clip(smpl, rig="R6", name="E2E_T3_Tumble", backend="cpu", root=H.ROOT)
    H.assert_canonical_r6_clip(clip, min_frames=20)

    v_rep = AV.score_clip(clip, category="acrobatic", clip_name="E2E_T3_Tumble")
    r_rep = VR.validate_clip(clip, category="acrobatic", root=H.ROOT)
    assert v_rep["gate"] != "FAIL", v_rep["flags"]
    assert r_rep["pass"] is True, r_rep["problems"]

    dos = PD.require("dodgeroll")
    d_rep = PD.check(clip, dos)
    assert d_rep["pass"] is True, d_rep["checks"]


def test_t3_r6_traj_opt_to_acrobatic_gates_and_baseline_comparison() -> None:
    H.ensure_anim_path()
    import anim_vision as AV  # noqa: PLC0415
    import r6_native_synth as RNS  # noqa: PLC0415
    import r6_traj_opt as RTO  # noqa: PLC0415
    import validate_r6 as VR  # noqa: PLC0415

    seed = RNS.synthesize_native_r6("dodge_dash", r6_backend="cpu", root=H.ROOT)["clip"]
    fn = getattr(RTO, "optimize_r6_trajectory", None) or getattr(RTO, "optimize_clip", None)
    assert callable(fn)
    opt_clip = fn(seed, category="acrobatic", root=H.ROOT)
    H.assert_canonical_r6_clip(opt_clip, min_frames=16)

    v_rep = AV.score_clip(opt_clip, category="acrobatic", clip_name="E2E_T3_TrajOpt")
    r_rep = VR.validate_clip(opt_clip, category="acrobatic", root=H.ROOT)
    assert v_rep["gate"] != "FAIL", v_rep["flags"]
    assert r_rep["pass"] is True, r_rep["problems"]

    baseline = H.load_baseline_dodgeroll_clip()
    base_rep = AV.score_clip(baseline, category="acrobatic", clip_name="Baseline")
    assert base_rep["gate"] == "FAIL"
    assert v_rep["overall"] > base_rep["overall"]


def test_t3_compare_to_reference_against_loved_parkour_roll() -> None:
    H.ensure_anim_path()
    import anim_vision as AV  # noqa: PLC0415
    import r6_native_synth as RNS  # noqa: PLC0415

    loved_roll = H.loved_clip_or_skip("s15259391918_6")
    cand = RNS.synthesize_native_r6("dodge_dash", r6_backend="cpu", root=H.ROOT)["clip"]

    align = AV.compare_to_reference(cand, loved_roll)
    assert 0.0 <= float(align["score"]) <= 100.0
    assert -1.0 <= float(align["energy_correlation"]) <= 1.0
    assert float(align["tempo_ratio"]) > 0.0


def test_t3_action_director_to_silhouette_gate_and_diversity_check() -> None:
    H.ensure_anim_path()
    import action_director as AD  # noqa: PLC0415
    import silhouette_gate as SG  # noqa: PLC0415

    m1 = AD.direct_move("clean overhead katana slash", r6_backend="cpu", max_iters=2, root=H.ROOT)
    m2 = AD.direct_move("heavy spinning roundhouse kick", r6_backend="cpu", max_iters=2, root=H.ROOT)
    assert m1["status"] == "pass" and m2["status"] == "pass"

    s1 = SG.check_clip(m1["clip"], rig="R6")
    s2 = SG.check_clip(m2["clip"], rig="R6")
    assert s1["status"] == "pass" and s2["status"] == "pass"

    div = SG.check_candidate_diversity([m1["clip"], m2["clip"]], rig="R6")
    assert div["status"] == "pass", div["problems"]


def test_t3_clip_to_visual_review_and_vision_sheet_artifacts(tmp_path: Path) -> None:
    H.ensure_anim_path()
    import anim_vision as AV  # noqa: PLC0415
    import r6_loco_synth as RLS  # noqa: PLC0415
    import visual_review as VRW  # noqa: PLC0415

    clip = RLS.synthesize_locomotion("walk")
    idxs = np.linspace(0, len(clip["times"]) - 1, 12, dtype=int).tolist()
    short = dict(clip)
    short["times"] = [round(i / 60.0, 6) for i in range(len(idxs))]
    short["duration"] = short["times"][-1]
    short["joints"] = {j: {"frames": [clip["joints"][j]["frames"][k] for k in idxs]} for j in H.R6_JOINTS}

    clip_path = H.write_clip_json(short, tmp_path / "t3_walk.clip.json")
    gif_out = tmp_path / "t3_walk.review.gif"
    strip_out = tmp_path / "t3_walk.review_strip.png"
    vision_out = tmp_path / "t3_walk.vision.png"

    VRW.render_3view_review(clip_path, str(gif_out), strip_out=str(strip_out), size=160)
    v_rep = AV.score_clip(short, category="locomotion", clip_name="E2E_T3_Walk")
    AV.render_vision_sheet(short, v_rep, str(vision_out))

    assert gif_out.stat().st_size > 1024 and gif_out.read_bytes()[:6] in (b"GIF87a", b"GIF89a")
    assert strip_out.stat().st_size > 1024 and strip_out.read_bytes()[:8] == b"\x89PNG\r\n\x1a\n"
    assert vision_out.stat().st_size > 1024 and vision_out.read_bytes()[:8] == b"\x89PNG\r\n\x1a\n"


def test_t3_clip_to_glb_and_lune_keyframe_sequence_export_parity(tmp_path: Path) -> None:
    H.ensure_anim_path()
    import clip as C  # noqa: PLC0415
    import export_clip as EC  # noqa: PLC0415
    import motionbricks_bridge as MB  # noqa: PLC0415
    import r6_native_synth as RNS  # noqa: PLC0415

    clip = RNS.synthesize_native_r6("diagonal_kesa", r6_backend="cpu", root=H.ROOT)["clip"]
    clip_path = H.write_clip_json(clip, tmp_path / "kesa.clip.json")
    rig = C.load_rig("R6", root=H.ROOT)

    glb_path = tmp_path / "kesa.glb"
    glb_meta = EC.glb(clip, rig, str(glb_path))
    doc, _ = EC.read_glb(str(glb_path))
    glb_nodes = {n["name"] for n in doc["nodes"] if "name" in n}

    r15 = MB.soma_to_r15_clip(MB.synthesize_soma_inbetween({"kind": "walk", "duration": 0.6}, fps=60), root=H.ROOT)
    r15_path = H.write_clip_json(r15, tmp_path / "walk_r15.clip.json")
    folded_path = tmp_path / "walk_folded_r6.clip.json"
    p_fold = H.run_cmd(["lune", "run", "kit/anim/clip_of.luau", r15_path, str(folded_path), "R6"], timeout=20)
    assert p_fold.returncode == 0, p_fold.stderr
    H.assert_canonical_r6_clip(H.read_clip_json(folded_path), min_frames=20)

    kfs = H.run_lune_kfs_parity(clip_path, tmp_path, rig_name="R6")
    assert kfs["ok"] is True
    assert kfs["className"] == "KeyframeSequence"
    n_t = len(clip["times"])
    assert glb_meta["frames"] == n_t
    assert n_t <= kfs["keyframes"] <= n_t + len(clip.get("events", []))
    assert set(H.R6_JOINTS) <= set(kfs["poseNames"]), f"Missing R6 poseNames: {kfs['poseNames']}"
    assert set(H.R6_JOINTS) <= glb_nodes


def test_t3_make_orchestrator_cpu_run_and_pipeline_guard_e2e_scope() -> None:
    H.ensure_anim_path()
    import make_orchestrator as MO  # noqa: PLC0415
    import pipeline_guard as PG  # noqa: PLC0415

    with H.e2e_piece_scope("E2E_T3_Orch") as name:
        rep = MO.run_make(
            name,
            "diagonal katana kesa slash",
            dossier="katana_kesa",
            category="combat",
            engine="direct",
            candidates=1,
            skip_tools=("block", "look"),
            why="e2e t3 cpu pipeline chain",
            root=H.ROOT,
        )
        assert rep["status"] == "pass", rep
        g_rep = PG.check_provenance(name, strict=False, root=H.ROOT)
        assert g_rep["status"] == "pass", g_rep


def test_t3_build_prototypes_render_and_evaluator_consistency() -> None:
    H.ensure_anim_path()
    import anim_vision as AV  # noqa: PLC0415
    import validate_r6 as VR  # noqa: PLC0415

    proto_root = Path(H.PROTOTYPES_DIR)
    assert proto_root.is_dir(), f"M2 deliverable missing: {proto_root}"
    approaches = H.collect_prototype_approaches(proto_root)
    assert len(approaches) >= 2, (
        f"Expected >= 2 distinct rendered approach directories in {proto_root}, found {list(approaches.keys())}"
    )
    clip_files: list[Path] = []
    for approach_name, cats in approaches.items():
        missing = set(H.PROTOTYPE_CATEGORIES) - set(cats.keys())
        assert not missing, f"Approach {approach_name!r} missing rendered bundles for: {sorted(missing)}"
        for bundle in cats.values():
            clip_files.append(bundle["clip"])
    assert len(clip_files) >= 10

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
    from PIL import Image  # noqa: PLC0415

    for approach_name, cats in approaches.items():
        for cat_name, bundle in cats.items():
            gif_p, strip_p, vis_p = bundle["gif"], bundle["strip"], bundle["vision"]
            assert gif_p.read_bytes()[:6] in (b"GIF87a", b"GIF89a"), gif_p
            with Image.open(gif_p) as g_im:
                assert getattr(g_im, "n_frames", 1) >= 2, f"{gif_p} has < 2 frames"
            for png_p in (strip_p, vis_p):
                assert png_p.stat().st_size >= 64 and png_p.read_bytes()[:8] == b"\x89PNG\r\n\x1a\n", png_p

    for cf in clip_files:
        clip = H.read_clip_json(cf)
        H.assert_canonical_r6_clip(clip)
        raw_cat = str((clip.get("source") or {}).get("category") or "").strip().lower().replace("-", "_").replace(" ", "_")
        if raw_cat in valid_cats:
            cat_hint = raw_cat
        else:
            cat_hint = dir_cat_map.get(cf.parent.name.strip().lower().replace("-", "_").replace(" ", "_"), "combat")
        v_rep = AV.score_clip(clip, category=cat_hint, clip_name=cf.stem)
        assert "overall" in v_rep and "diagnostics" in v_rep
        assert v_rep["gate"] != "FAIL", f"{cf} failed anim_vision: {v_rep}"
        r_rep = VR.validate_clip(clip, category=cat_hint, root=H.ROOT)
        assert r_rep["pass"] is True, f"{cf} failed validate_r6: {r_rep}"


def test_t3_route_card_and_route_text_and_locked_files_remain_clean() -> None:
    import test_anim_route_text as ART  # noqa: PLC0415

    rc_proc = H.run_cli(["kit/anim/route_card.py", "check", "--json"], timeout=20)
    assert rc_proc.returncode == 0
    assert H.parse_json_output(rc_proc.stdout)["status"] == "pass"
    assert ART.route_text_problems(H.ROOT) == []

    diff_proc = H.run_cmd(["git", "diff", "--", *H.LOCKED_FILES], timeout=20)
    assert diff_proc.returncode == 0 and diff_proc.stdout.strip() == ""
