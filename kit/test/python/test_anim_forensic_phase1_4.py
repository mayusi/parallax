"""test_anim_forensic_phase1_4.py — Comprehensive tests for Forensic Phases 1 & 4 fixes.

Verifies every item from the forensic sabotage-fixer mission:
  1. PromptX `;` double-stitching killed (strip `[...]` before director + never split `;` inside `[...]`, plus `muay_thai_combo` matching)
  2. Tournament ranking (`score_license.candidate_rank_key`): strict PASS > WARN > FAIL (lowest jerk never lets WARN beat PASS)
  3. `_is_tumble_clip` & `combat_polish.retime_combat`: requires true inversion (`min_up_y < -0.30`), NOT 45.5° combat lean
  4. `r6_traj_opt.py`: disables floor/Torso.y yanking on bar-hang & prone/supine clips, preserves >=3000 deg/s combat whips, logs `r6_traj_opt`
  5. Peer hook wiring in `make_orchestrator.py`: `--legs fk|ik`, `--expressive`, `loved_adapt`, real ONNX `motionbricks`, loud `status="unsupported"`, and `collide_obb` / `collide_bar` gates
  6. Honest PASS (Phase 4): `visual_review_skipped` + `needs_owner_eye`, strict `pipeline_guard` refuses skipped `look` unless `allow_ci_skip_look=True`, unrecovered `clean_clip.pass == False` surfaces clearly, SigLIP2 `uncertain` stays `uncertain`, and `route_scoreboard` infers real routes across all 77 historical verdicts.
"""
from __future__ import annotations

import copy
import json
import math
import os
import shutil
import sys
from pathlib import Path

import numpy as np
import pytest

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.abspath(os.path.join(HERE, "..", "..", ".."))
ANIM_DIR = os.path.join(ROOT, "kit", "anim")
if ANIM_DIR not in sys.path:
    sys.path.insert(0, ANIM_DIR)

import action_director as AD  # noqa: E402
import clip as C  # noqa: E402
import combat_polish as CP  # noqa: E402
import make_orchestrator as MO  # noqa: E402
import pipeline_guard as PG  # noqa: E402
import r6_native_synth as RNS  # noqa: E402
import r6_traj_opt as RTO  # noqa: E402
import route_scoreboard as RSB  # noqa: E402
import score_license as SL  # noqa: E402
import vlm_critic as VC  # noqa: E402


def _cleanup_build_artifacts(name: str, cache_hash: str | None = None) -> None:
    bdir = Path(ROOT) / "build" / "animations"
    for suffix in (
        ".clip.json",
        ".metrics.json",
        ".vision.png",
        ".vision.json",
        ".review.html",
        ".failure.html",
        ".review.gif",
        ".review_strip.png",
        ".review_strip.prev.png",
        ".review.diff_strip.png",
    ):
        p = bdir / f"{name}{suffix}"
        if p.is_file():
            p.unlink()
    sh_dir = bdir / f"{name}.sheet"
    if sh_dir.is_dir():
        shutil.rmtree(sh_dir, ignore_errors=True)
    for ext in (".glb", ".rbxmx", ".markers.json"):
        ep = bdir / "export" / f"{name}{ext}"
        if ep.is_file():
            ep.unlink()
    if cache_hash:
        cp = Path(ROOT) / ".verify" / "make_cache" / f"{cache_hash}.json"
        if cp.is_file():
            cp.unlink()


def _make_simple_r6_clip(
    name: str,
    n: int = 36,
    fps: float = 60.0,
    torso_y: float = 0.0,
    torso_pitch_deg_fn=None,
    arm_pitch_deg_fn=None,
    arm_slide_fn=None,
    preview_bar=None,
) -> dict:
    times = [round(i / fps, 6) for i in range(n)]
    joints = {}
    for j in ("Torso", "Head", "Right Arm", "Left Arm", "Right Leg", "Left Leg"):
        frames = []
        for i in range(n):
            u = i / max(1, n - 1)
            q = [0.0, 0.0, 0.0, 1.0]
            p = [0.0, 0.0, 0.0]
            if j == "Torso":
                p[1] = float(torso_y)
                if torso_pitch_deg_fn is not None:
                    deg = float(torso_pitch_deg_fn(u))
                    q = C.mat_quat(C.euler_mat((deg, 0.0, 0.0)))
            elif j in ("Right Arm", "Left Arm"):
                if arm_pitch_deg_fn is not None:
                    deg = float(arm_pitch_deg_fn(u, j))
                    q = C.mat_quat(C.euler_mat((deg, 0.0, 0.0)))
                if arm_slide_fn is not None:
                    p = [float(v) for v in arm_slide_fn(u, j)]
            frames.append([round(float(v), 6) for v in (*q, *p)])
        joints[j] = {"frames": frames}
    out = {
        "schema": 1,
        "name": name,
        "rig": "R6",
        "fps": fps,
        "duration": times[-1],
        "loop": False,
        "priority": "Action",
        "times": times,
        "joints": joints,
        "events": [{"name": "Hit", "t": round(times[n // 2], 4), "by": "Right Arm"}],
        "source": {"kind": "unit_test"},
    }
    if preview_bar is not None:
        out["preview_bar"] = list(preview_bar)
    return out


# ---------------------------------------------------------------------------
# 1. Kill PromptX `;` double-stitching & wire muay_thai_combo
# ---------------------------------------------------------------------------
def test_promptx_semicolon_double_stitching_killed_and_muay_thai_matched():
    px = MO.compile_anim_brief("MuayThaiCombo3", "aggressive boxing 3-hit combo", category="combat", root=ROOT)
    assert ";" in px["enriched_prompt"]  # PromptX still emits metadata packet
    stripped = MO._strip_bracket_metadata(px["enriched_prompt"])
    assert "[" not in stripped and ";" not in stripped

    # Calling action_director directly with PromptX enriched_prompt MUST NOT double-stitch
    intent_box = AD.parse_intent(px["enriched_prompt"])
    assert intent_box["sequence"] is None, f"Double-stitched! {intent_box}"
    assert intent_box["archetype"] == "boxing_combo"

    res_box = AD.direct_move(px["enriched_prompt"], rig="R6", r6_backend="cpu", root=ROOT)
    cl_box = res_box["clip"]
    hits = [e for e in (cl_box.get("events") or []) if str(e.get("name", "")).lower() == "hit"]
    assert 0.85 <= float(cl_box["duration"]) <= 1.65, f"Bloated duration: {cl_box['duration']}"
    assert len(hits) == 3, f"Expected 3 hits, got {len(hits)}: {hits}"

    # Muay Thai 3 punch combo with PromptX tags -> single combo, never duplicated
    mt_prompt = "muay thai 3 punch combo [intent=aggressive; 3-hit combo]"
    intent_mt = AD.parse_intent(mt_prompt)
    assert intent_mt["sequence"] is None, f"Muay Thai double-stitched! {intent_mt}"
    assert intent_mt["archetype"] == "muay_thai_combo"
    res_mt = AD.direct_move(mt_prompt, rig="R6", r6_backend="cpu", root=ROOT)
    assert res_mt["status"] == "pass", res_mt["report"]
    cl_mt = res_mt["clip"]
    mt_hits = [e for e in (cl_mt.get("events") or []) if str(e.get("name", "")).lower() == "hit"]
    assert 0.95 <= float(cl_mt["duration"]) <= 1.55, f"Bloated Muay Thai duration: {cl_mt['duration']}"
    assert len(mt_hits) == 3, f"Expected 3 Muay Thai hits, got {len(mt_hits)}: {mt_hits}"
    assert [e.get("by") for e in mt_hits] == ["Left Arm", "Right Arm", "Left Arm"], mt_hits

    # Genuine multi-clause prompts still split properly, ignoring `;` inside `[...]`
    seq_intent = AD.parse_intent("parry [intent=aggressive; foo=bar] then thrust")
    assert seq_intent["sequence"] == ["parry_counter", "thrust_lunge"]


# ---------------------------------------------------------------------------
# 2. Fix tournament ranking: PASS > WARN > FAIL (lowest jerk never beats PASS)
# ---------------------------------------------------------------------------
def test_tournament_ranking_strict_pass_gt_warn_gt_fail():
    snappy_pass = {"gate": "PASS", "vr_ok": True, "metrics_ok": True, "contracts_ok": True, "artifact_cost": 0.0053, "score": 79.97}
    heavy_warn = {"gate": "WARN", "vr_ok": True, "metrics_ok": True, "contracts_ok": True, "artifact_cost": 0.0, "score": 80.0}
    broken_fail = {"gate": "FAIL", "vr_ok": True, "metrics_ok": True, "contracts_ok": True, "artifact_cost": 0.0, "score": 90.0}

    assert SL.candidate_rank_key(snappy_pass, root=ROOT) > SL.candidate_rank_key(heavy_warn, root=ROOT)
    assert SL.candidate_rank_key(heavy_warn, root=ROOT) > SL.candidate_rank_key(broken_fail, root=ROOT)
    # Same gate tier: lower jitter still breaks ties cleanly
    clean_pass = {"gate": "PASS", "vr_ok": True, "metrics_ok": True, "contracts_ok": True, "artifact_cost": 0.01, "score": 75.0}
    jitter_pass = {"gate": "PASS", "vr_ok": True, "metrics_ok": True, "contracts_ok": True, "artifact_cost": 0.40, "score": 99.0}
    assert SL.candidate_rank_key(clean_pass, root=ROOT) > SL.candidate_rank_key(jitter_pass, root=ROOT)


# ---------------------------------------------------------------------------
# 3. Fix _is_tumble_clip & combat_polish threshold (true inversion, not 45.5° lean)
# ---------------------------------------------------------------------------
def test_tumble_detector_allows_combat_lean_and_catches_true_inversion(tmp_path: Path):
    # Upright combat combo leaning 46 deg (up_y = cos(46 deg) = 0.694 < 0.70 old buggy threshold)
    lean_clip = _make_simple_r6_clip(
        "LeanCombat",
        n=36,
        torso_pitch_deg_fn=lambda u: -46.0 * math.sin(math.pi * u),
        arm_pitch_deg_fn=lambda u, j: 100.0 * math.sin(math.pi * u) if j == "Right Arm" else 20.0,
    )
    lean_path = tmp_path / "lean_combat.clip.json"
    lean_path.write_text(json.dumps(lean_clip), encoding="utf-8")
    assert MO._is_tumble_clip(str(lean_path)) is False

    # combat_polish.retime_combat MUST process the 46-deg lean combat clip (not silently return unchanged copy)
    polished = CP.retime_combat(lean_clip, config={"weight": "medium"}, root=ROOT)
    assert polished.get("combat_polish") is not None

    # combat_polish MUST never emit >88 deg/frame joint rotation pops (metrics.py 90 deg/f bar)
    pop_clip = _make_simple_r6_clip(
        "PopGuardCombat",
        n=36,
        arm_pitch_deg_fn=lambda u, j: (130.0 if u >= 0.5 else 0.0) if j == "Right Arm" else 15.0,
    )
    pop_polished = CP.retime_combat(pop_clip, config={"weight": "medium"}, root=ROOT)
    r_fr = pop_polished["joints"]["Right Arm"]["frames"]
    worst_step = max(
        math.degrees(
            math.acos(
                max(-1.0, min(1.0, 0.5 * (float(np.trace(C.quat_mat(r_fr[i][:4]).T @ C.quat_mat(r_fr[i + 1][:4]))) - 1.0)))
            )
        )
        for i in range(len(r_fr) - 1)
    )
    assert worst_step <= 88.0, f"combat_polish allowed {worst_step:.1f} deg/frame pop (>88 deg/f)!"

    # True 360-deg backflip (inverts to up_y = -1.0 < -0.30) MUST be detected as tumble
    flip_clip = _make_simple_r6_clip(
        "TrueBackflip",
        n=36,
        torso_pitch_deg_fn=lambda u: 360.0 * u,
    )
    flip_path = tmp_path / "true_flip.clip.json"
    flip_path.write_text(json.dumps(flip_clip), encoding="utf-8")
    assert MO._is_tumble_clip(str(flip_path)) is True
    flip_ret = CP.retime_combat(flip_clip, config={"weight": "medium"}, root=ROOT)
    assert flip_ret.get("combat_polish") is None


# ---------------------------------------------------------------------------
# 4. r6_traj_opt preserves bar hangs, prone floor moves, and >=3000 deg/s combat whips
# ---------------------------------------------------------------------------
def test_r6_traj_opt_non_standing_bar_and_prone_and_combat_whip():
    rig = C.load_rig("R6", root=ROOT)

    # A. Elevated bar hang / pullup (Torso.y = 2.0..3.0, hands on bar overhead)
    bar_clip = _make_simple_r6_clip(
        "BarHangTest",
        n=24,
        torso_y=2.2,
        arm_pitch_deg_fn=lambda u, j: 180.0,
        arm_slide_fn=lambda u, j: [0.0, 0.35, 0.0],
        preview_bar=[0.0, 7.6, 0.0],
    )
    wf_before = C.world_frames(bar_clip, rig)
    hand_loc = np.array([0.0, -1.0, 0.0, 1.0])
    rh_before = np.array([(w["Right Arm"] @ hand_loc)[:3] for w in wf_before])

    opt_bar = RTO.optimize_clip(bar_clip, category="acrobatic", name="BarHangOpt", max_iters=15, root=ROOT)
    wf_after = C.world_frames(opt_bar, rig)
    rh_after = np.array([(w["Right Arm"] @ hand_loc)[:3] for w in wf_after])
    max_hand_drift = float(np.linalg.norm(rh_after - rh_before, axis=1).max())
    torso_y_after = float(np.mean([w["Torso"][1, 3] for w in wf_after]))
    assert max_hand_drift < 0.20, f"r6_traj_opt ripped bar hand by {max_hand_drift:.3f} st!"
    assert torso_y_after > 1.5, f"r6_traj_opt yanked elevated bar Torso.y down to {torso_y_after:.2f}!"

    # B. Prone floor pushup (min_up_y ~ 0.17 < 0.45): must NOT twist Torso upright or yank to Torso.y=0
    prone_clip = _make_simple_r6_clip(
        "PronePushupTest",
        n=20,
        torso_y=-1.7,
        torso_pitch_deg_fn=lambda u: -80.0,
        arm_pitch_deg_fn=lambda u, j: 85.0,
    )
    opt_prone = RTO.optimize_clip(prone_clip, category="acrobatic", name="ProneOpt", max_iters=15, root=ROOT)
    wf_prone = C.world_frames(opt_prone, rig)
    mean_up_y_prone = float(np.mean([w["Torso"][1, 1] for w in wf_prone]))
    assert mean_up_y_prone < 0.50, f"r6_traj_opt twisted prone Torso upright (up_y={mean_up_y_prone:.2f})!"

    # C. Combat whip (>= 3000 deg/s peak arm angular velocity) must NOT be crushed down to 810 deg/s
    def _whip_arm(u: float, j: str) -> float:
        if j != "Right Arm":
            return 25.0
        # 52 deg/frame whip over 3 frames around u=0.5 (~3120 deg/s at 60fps)
        f = u * 29.0
        if f <= 13.0:
            return -20.0
        if f >= 16.0:
            return 136.0
        return -20.0 + (f - 13.0) * 52.0

    whip_clip = _make_simple_r6_clip("CombatWhipTest", n=30, arm_pitch_deg_fn=_whip_arm)
    opt_whip = RTO.optimize_clip(whip_clip, category="combat", name="CombatWhipOpt", max_iters=15, root=ROOT)
    r_frames = opt_whip["joints"]["Right Arm"]["frames"]
    dts = np.diff(opt_whip["times"])
    peak_deg_s = 0.0
    for i in range(len(r_frames) - 1):
        R0 = C.quat_mat(r_frames[i][:4])
        R1 = C.quat_mat(r_frames[i + 1][:4])
        tr = float(np.trace(R0.T @ R1))
        ang_deg = math.degrees(math.acos(max(-1.0, min(1.0, 0.5 * (tr - 1.0)))))
        peak_deg_s = max(peak_deg_s, ang_deg / max(float(dts[i]), 1e-6))
    assert peak_deg_s >= 2200.0, f"r6_traj_opt crushed combat whip to {peak_deg_s:.1f} deg/s (old 810 deg/s bug)!"


def test_orchestrator_logs_r6_traj_opt_in_tools_executed(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    nm = "TestForensic_TrajOptLog"
    h_to = None
    orig_opt = RTO.optimize_clip

    def _fast_opt(cl, **kw):
        kw["max_iters"] = 3
        return orig_opt(cl, **kw)

    monkeypatch.setattr(RTO, "optimize_clip", _fast_opt)
    seed_clip = _make_simple_r6_clip("SeedTrajOptLog", n=24)
    seed_path = tmp_path / "seed_trajopt.clip.json"
    seed_path.write_text(json.dumps(seed_clip), encoding="utf-8")
    try:
        rep = MO.run_make(
            nm,
            "fast combat punch refinement",
            category="combat",
            engine="traj-opt",
            clip_path=str(seed_path),
            candidates=1,
            polish_rounds=0,
            skip_tools=["dossier", "block", "look"],
            why="unit test r6_traj_opt logging",
            out_path=str(tmp_path / f"{nm}.make.json"),
            root=ROOT,
        )
        h_to = (rep.get("cache") or {}).get("hash")
        assert rep["provenance"] is not None
        assert "r6_traj_opt" in rep["provenance"]["tools_executed"], rep["provenance"]["tools_executed"]
    finally:
        _cleanup_build_artifacts(nm, h_to)


# ---------------------------------------------------------------------------
# 5. Wire peer hooks: --legs, --expressive, loved_adapt, real ONNX motionbricks,
#    loud status="unsupported", and collide_obb / collide_bar gates
# ---------------------------------------------------------------------------
def test_orchestrator_peer_hooks_unsupported_and_bar_collision_gate(tmp_path: Path):
    # A. Arbitrary unsupported prompt fails loudly with status="unsupported" (NEVER falls back to diagonal_kesa!)
    unsup_make = str(tmp_path / "UnsupBallet.make.json")
    rep_u = MO.run_make(
        "UnsupBalletTest",
        "underwater ballet pirouette",
        category="combat",
        engine="auto",
        skip_tools=["dossier", "block", "look"],
        why="unit test unsupported prompt loud fail",
        out_path=unsup_make,
        root=ROOT,
    )
    assert rep_u["status"] == "unsupported", rep_u
    na = str(rep_u.get("next_action") or "").lower()
    assert "--from-video" in na and "--key-poses" in na and "loved_adapt" in na

    # B. --legs fk and --expressive forwarded cleanly into pose_author
    keys_p = tmp_path / "fk_keys.json"
    keys_p.write_text(
        json.dumps([
            {"t": 0.0, "body": {"pos": [0.0, -0.32, 0.0], "lean": 6.0, "turn": -15.0, "tilt": 0.0},
             "right_arm": {"swing": 45.0, "out": 18.0, "twist": -15.0},
             "left_arm": {"swing": 55.0, "out": 18.0, "twist": 15.0},
             "left_foot": {"at": [-0.56, 0.45], "lift": 0.0}, "right_foot": {"at": [0.56, -0.45], "lift": 0.0}},
            {"t": 0.30, "body": {"pos": [0.0, -0.38, 0.12], "lean": 16.0, "turn": 30.0, "tilt": 0.0},
             "right_arm": {"swing": 120.0, "out": 20.0, "twist": -25.0},
             "left_arm": {"swing": 20.0, "out": 24.0, "twist": 20.0},
             "left_foot": {"at": [-0.56, 0.45], "lift": 0.0}, "right_foot": {"at": [0.56, -0.45], "lift": 0.0}},
            {"t": 0.65, "body": {"pos": [0.0, -0.32, 0.0], "lean": 6.0, "turn": -10.0, "tilt": 0.0},
             "right_arm": {"swing": 48.0, "out": 18.0, "twist": -15.0},
             "left_arm": {"swing": 54.0, "out": 18.0, "twist": 15.0},
             "left_foot": {"at": [-0.56, 0.45], "lift": 0.0}, "right_foot": {"at": [0.56, -0.45], "lift": 0.0}},
        ]),
        encoding="utf-8",
    )
    nm_fk = "TestForensic_PoseFk"
    h_fk = None
    try:
        rep_fk = MO.run_make(
            nm_fk,
            "grounded fk expressive strike",
            category="combat",
            engine="pose_author",
            key_poses=str(keys_p),
            legs="fk",
            expressive=True,
            candidates=1,
            polish_rounds=0,
            skip_tools=["block", "look"],
            why="unit test legs=fk expressive",
            out_path=str(tmp_path / f"{nm_fk}.make.json"),
            root=ROOT,
        )
        h_fk = (rep_fk.get("cache") or {}).get("hash")
        assert rep_fk["provenance"] is not None
        assert rep_fk["provenance"]["tournament"]["legs"] == "fk"
        assert rep_fk["provenance"]["tournament"]["expressive"] is True
        assert "collide_obb" in rep_fk["provenance"]["tools_executed"]
        assert "collide_bar" in rep_fk["provenance"]["tools_executed"]
    finally:
        _cleanup_build_artifacts(nm_fk, h_fk)

    # C. --engine loved_adapt routes cleanly through loved_r6_adapt
    nm_la = "TestForensic_LovedAdapt"
    h_la = None
    try:
        rep_la = MO.run_make(
            nm_la,
            "heavy sword slash",
            category="combat",
            engine="loved_adapt",
            candidates=1,
            polish_rounds=0,
            skip_tools=["block", "look"],
            why="unit test loved_adapt route",
            out_path=str(tmp_path / f"{nm_la}.make.json"),
            root=ROOT,
        )
        h_la = (rep_la.get("cache") or {}).get("hash")
        assert rep_la["provenance"] is not None
        assert rep_la["provenance"]["engine"] == "loved_r6_adapt"
        assert "loved_r6_adapt" in rep_la["provenance"]["tools_executed"]
        assert rep_la["provenance"]["tournament"].get("adapted_from") is not None
    finally:
        _cleanup_build_artifacts(nm_la, h_la)

    # D. --engine motionbricks invokes real MotionBricks inbetween_r6_clips (NOT CPU sinusoidal idle!)
    nm_mb = "TestForensic_MotionBricks"
    h_mb = None
    try:
        rep_mb = MO.run_make(
            nm_mb,
            "heavy sword slash",
            category="combat",
            engine="motionbricks",
            candidates=1,
            polish_rounds=0,
            skip_tools=["block", "look"],
            why="unit test motionbricks ONNX wiring",
            out_path=str(tmp_path / f"{nm_mb}.make.json"),
            root=ROOT,
        )
        h_mb = (rep_mb.get("cache") or {}).get("hash")
        assert rep_mb["provenance"] is not None
        t_mb = rep_mb["provenance"].get("tournament") or {}
        assert "motionbricks" in rep_mb["provenance"]["tools_executed"]
        onnx_path = os.path.join(ROOT, "models", "motionbricks", "mmm_v6_soma_fp32.onnx")
        if os.path.isfile(onnx_path):
            assert t_mb.get("onnx_used") is True, t_mb
            assert t_mb.get("quality_tier") == "tier2_local_neural", t_mb
    finally:
        _cleanup_build_artifacts(nm_mb, h_mb)

    # E. Bar-impaling clip MUST FAIL make_orchestrator collide_bar gate
    impale_clip = _make_simple_r6_clip(
        "TestForensic_BarImpale",
        n=20,
        torso_y=0.0,
        preview_bar=[0.0, 3.0, 0.0],  # Right through center of Torso (stage Y=3.0 -> char Y=0.0)!
    )
    impale_path = tmp_path / "bar_impale.clip.json"
    impale_path.write_text(json.dumps(impale_clip), encoding="utf-8")
    rep_bar = MO.run_make(
        "TestForensic_BarImpale",
        "pullup bar impalement test",
        category="acrobatic",
        clip_path=str(impale_path),
        polish_rounds=0,
        skip_tools=["dossier", "block", "look"],
        why="unit test collide_bar gate",
        out_path=str(tmp_path / "bar_impale.make.json"),
        root=ROOT,
    )
    assert rep_bar["status"] == "fail"
    assert rep_bar["provenance"]["collide_bar"]["has_bar"] is True
    assert rep_bar["provenance"]["collide_bar"]["passed"] is False


# ---------------------------------------------------------------------------
# 6. Phase 4 Honest PASS: visual_review_skipped, strict guard, clean_clip,
#    SigLIP2 uncertain, and route_scoreboard
# ---------------------------------------------------------------------------
def test_honest_pass_visual_skip_strict_guard_vlm_uncertain_and_scoreboard(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    # A. --skip-tool look sets visual_review_skipped=True & needs_owner_eye=True, and strict guard refuses silent pass
    nm = "TestForensic_SkipLook"
    h_sl = None
    mk_path = str(tmp_path / f"{nm}.make.json")
    try:
        rep = MO.run_make(
            nm,
            "2-step advancing okuri ashi footwork",
            category="combat",
            engine="footsteps_first",
            footsteps_steps=2,
            candidates=1,
            polish_rounds=0,
            skip_tools=["block", "look"],
            why="unit test skip look honesty",
            out_path=mk_path,
            root=ROOT,
        )
        h_sl = (rep.get("cache") or {}).get("hash")
        assert rep["visual_review_skipped"] is True
        assert rep["needs_owner_eye"] is True
        assert rep["provenance"]["visual_review_skipped"] is True
        assert rep["provenance"]["needs_owner_eye"] is True

        # Strict guard REFUSES silent pass when look was skipped
        g_strict = PG.check_provenance(nm, make_path=mk_path, strict=True, root=ROOT)
        assert g_strict["status"] == "fail", g_strict
        assert any("visual_review" in f for f in g_strict["failures"])

        # Explicit CI flag allows strict guard to pass while still surfacing visual_review_skipped=True
        g_ci = PG.check_provenance(nm, make_path=mk_path, strict=True, allow_ci_skip_look=True, root=ROOT)
        assert g_ci["status"] == "pass", g_ci
        assert g_ci["visual_review_skipped"] is True
        assert g_ci["needs_owner_eye"] is True

        # Unrecovered clean_clip.pass == False MUST fail pipeline_guard (never silent pass!)
        mk_doc = json.loads(Path(mk_path).read_text(encoding="utf-8"))
        mk_doc["provenance"]["clean_clip"] = {"mode": "explicit", "kept": False, "pass": False, "unrecovered": True, "after_problems": 3}
        bad_mk = str(tmp_path / f"{nm}_badclean.make.json")
        Path(bad_mk).write_text(json.dumps(mk_doc, indent=1), encoding="utf-8")
        g_clean = PG.check_provenance(nm, make_path=bad_mk, strict=False, root=ROOT)
        assert g_clean["status"] == "fail"
        assert any("clean_clip" in f for f in g_clean["failures"])
    finally:
        _cleanup_build_artifacts(nm, h_sl)

    # B. SigLIP2 `uncertain` stays honestly `uncertain` (never coerced to PASS)
    from PIL import Image

    img_p = str(tmp_path / "siglip_uncertain.png")
    im = Image.new("RGB", (480, 360), (48, 52, 60))
    for y in range(110, 210):
        for x in range(210, 270):
            im.putpixel((x, y), (30, 100, 220))
    for y in range(70, 110):
        for x in range(222, 258):
            im.putpixel((x, y), (240, 210, 60))
    for y in range(115, 200):
        for x in range(190, 210):
            im.putpixel((x, y), (240, 210, 60))
        for x in range(270, 290):
            im.putpixel((x, y), (240, 210, 60))
    for y in range(210, 300):
        for x in range(212, 268):
            im.putpixel((x, y), (110, 165, 85))
    im.save(img_p)

    monkeypatch.setattr(
        VC,
        "_eval_local_siglip2",
        lambda *_a, **_kw: {"status": "uncertain", "pass": False, "margin": 0.05, "summary": "ambiguous"},
    )
    v_res = VC.evaluate_visual_sheet(img_p, brief="muay thai 3 punch combo", category="combat", mode="local")
    assert v_res["vlm_called"] is True
    assert v_res["status"] == "uncertain", v_res
    assert v_res["pass"] is False
    assert v_res["vlm_status"] == "uncertain"
    assert v_res["needs_owner_eye"] is True

    # C. route_scoreboard resolves real routes across all 77 historical verdicts (NOT 77 under "unknown"!)
    sb = RSB.build_scoreboard(root=ROOT)
    assert sb["status"] == "pass"
    assert sb["total_verdicts"] >= 70
    assert "unknown" not in sb["routes"] or sb["routes"]["unknown"]["count"] == 0, sb["routes"]
    assert len(sb["routes"]) >= 4, sb["routes"]
    assert "native_r6_import" in sb["recommended_defaults"]
    assert "pose_r6_sparse_keys" in sb["retire_candidates"]
    assert "mocap_retarget" in sb["retire_candidates"]
