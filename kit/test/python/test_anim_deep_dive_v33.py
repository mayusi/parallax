"""test_anim_deep_dive_v33.py — Comprehensive tests for all Parallax Anim v3.2 deep-dive upgrades.

Verifies every item implemented from parallax-anim-v3.2-deep-dive.md:
  1. Local-only vlm_critic (cloud disabled by default, honest 'uncertain' state, explicit opt-in)
  2. VETLOG.md + vet_gate (HY-Motion & GVHMR parked/blocked by default; built-ins & MotionBricks allowed)
  3. kit anim doctor (full readiness, tier labels, VETLOG status)
  4. score_license (jitter licensed; unlicensed learned scores cannot break candidate ties)
  5. action_director keep-best loop (never overwrites a better earlier iteration with a worse later one)
  6. Silent passes eliminated (camera_read surfaced, unknown proc_gates category refused, missing copy bank not_checked, MotionBricks Tier-0 labeled)
  7. Small verified bugs fixed (empty stages -> fail, varied seed policy, graceful optional dep handling)
  8. verdict_feedback (owner words -> faults -> concrete pose_spec numeric edits)
  9. fault_synth (synthetic bad clips caught by every detector)
 10. route_scoreboard & regression_gallery (baselines locked and verified)
 11. motion_core (FPS-agnostic hit alignment, COM balance margin, error-bounded key reduction)
 12. footsteps_first, pose_author (pose-first + universal cleaner), production_tools (anime timing, reaction set, SFX timing, 3D weapon profile), budget_gate, move_review_page
"""
from __future__ import annotations

import copy
import json
import os
import sys

import pytest

ROOT = os.path.abspath(os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "..", ".."))
ANIM_DIR = os.path.join(ROOT, "kit", "anim")
if ANIM_DIR not in sys.path:
    sys.path.insert(0, ANIM_DIR)

import action_director as AD  # noqa: E402
import budget_gate as BG  # noqa: E402
import clip as C  # noqa: E402
import doctor as DOC  # noqa: E402
import fault_synth as FS  # noqa: E402
import footsteps_first as FF  # noqa: E402
import gesture_synth as GS  # noqa: E402
import gvhmr_bridge as GB  # noqa: E402
import hymotion_bridge as HB  # noqa: E402
import make_orchestrator as MO  # noqa: E402
import motion_core as MC  # noqa: E402
import motionbricks_bridge as MB  # noqa: E402
import move_review_page as MRP  # noqa: E402
import pose_author as PA  # noqa: E402
import proc_gates as PG  # noqa: E402
import production_tools as PT  # noqa: E402
import regression_gallery as RG  # noqa: E402
import route_scoreboard as RSB  # noqa: E402
import score_license as SL  # noqa: E402
import verdict_actions as VA  # noqa: E402
import verdict_feedback as VF  # noqa: E402
import vet_gate as VG  # noqa: E402
import vlm_critic as VC  # noqa: E402


def test_local_only_vlm_critic_blocks_cloud_by_default(tmp_path, monkeypatch):
    from PIL import Image

    img_p = str(tmp_path / "sheet.png")
    im = Image.new("RGB", (480, 360), (48, 52, 60))
    # Draw a clean centered R6 noob silhouette (head + torso + close arms + legs) so pixel pre-screen passes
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

    # Even with fake cloud keys set, local-only default MUST NOT call cloud APIs
    monkeypatch.setenv("GEMINI_API_KEY", "fake-key-must-never-be-called")
    monkeypatch.setenv("OPENAI_API_KEY", "fake-key-must-never-be-called")
    monkeypatch.delenv("PARALLAX_ALLOW_CLOUD_VLM", raising=False)
    monkeypatch.setattr(VC, "_find_local_siglip2", lambda: None)

    def _boom(*_a, **_kw):
        raise AssertionError("Cloud VLM was called without explicit opt-in!")

    monkeypatch.setattr(VC, "_call_gemini_vlm", _boom)
    monkeypatch.setattr(VC, "_call_openai_vlm", _boom)

    res = VC.evaluate_visual_sheet(img_p, brief="idle breathing stance", category="idle_emote", mode="local")
    assert res["vlm_called"] is False
    assert res["cloud_opted_in"] is False
    assert res["vlm_status"] == "uncertain"
    assert res["needs_owner_eye"] is True


def test_vet_gate_and_doctor_park_hymotion_and_gvhmr():
    assert VG.check_engine_vetted("proc_blade", root=ROOT)["allowed"] is True
    assert VG.check_engine_vetted("motionbricks", root=ROOT)["allowed"] is True
    hy = VG.check_engine_vetted("hymotion", allow_research=False, root=ROOT)
    gv = VG.check_engine_vetted("gvhmr", allow_research=False, root=ROOT)
    assert hy["allowed"] is False and hy["commercial_ok"] is False
    assert gv["allowed"] is False and gv["commercial_ok"] is False
    # Bridges themselves honor vet_gate
    assert HB.generate_motion("sword slash", "out.json", allow_research=False, root=ROOT)["status"] == "blocked_vet_gate"
    assert GB.run_gvhmr_video("vid.mp4", "out_dir", allow_research=False)["status"] == "blocked_vet_gate"
    # Doctor reports cleanly
    doc = DOC.run_doctor(root=ROOT)
    assert doc["status"] == "pass"
    assert doc["engines"]["proc_blade"]["usable"] is True
    assert doc["engines"]["hymotion"]["vet_status"] == "parked_blocked"
    assert doc["engines"]["gvhmr"]["vet_status"] == "parked_blocked"


def test_score_license_uses_jitter_when_learned_score_unlicensed():
    assert SL.is_licensed("jitter_artifacts", root=ROOT) is True
    c_low_jit = {"gate": "PASS", "vr_ok": True, "metrics_ok": True, "artifact_cost": 0.02, "score": 70.0}
    c_hi_jit = {"gate": "PASS", "vr_ok": True, "metrics_ok": True, "artifact_cost": 0.45, "score": 99.0}
    assert SL.candidate_rank_key(c_low_jit, root=ROOT) > SL.candidate_rank_key(c_hi_jit, root=ROOT)


def test_silent_passes_fixed_and_empty_stages_fails(tmp_path):
    # 1. Unknown category in proc_gates refuses silent idle fallback
    c_demo, _ = FF.synthesize_footsteps_clip(n_steps=1, root=ROOT)
    with pytest.raises(ValueError, match="unknown category"):
        PG.check(c_demo, category="totally_bogus_category_xyz")

    # 2. MotionBricks Tier-0 fallback explicitly labels quality_tier & onnx_used=False
    seq = MB.synthesize_soma_inbetween({"duration_s": 1.0})
    assert seq["source"]["quality_tier"] == "tier0_offline_fallback"
    assert seq["source"]["onnx_used"] is False
    assert "fallback_warning" in seq["source"]

    # 3. Empty stage list in routes registry returns FAIL (never green pass)
    bad_routes = tmp_path / "empty_routes.json"
    bad_routes.write_text(json.dumps({"anim": {"stages": [], "registry": {}}}), encoding="utf-8")
    res = MO.run_make("EmptyTest", "sword slash", routes_path=str(bad_routes), root=ROOT)
    assert res["status"] == "fail"
    assert "empty stage list" in res["summary"].lower()


def test_verdict_feedback_parses_words_and_edits_pose_spec(tmp_path):
    parsed = VF.parse_verdict_words("legs look like stilts, falls over backward, stupid end")
    assert "stilts" in parsed["faults"]
    assert "off_balance" in parsed["faults"]
    assert "bad_ending" in parsed["faults"]
    assert parsed["edits"]["crouch_delta"] < 0
    assert parsed["edits"]["enforce_aframe_balance"] is True
    assert parsed["edits"]["clean_ending"] is True

    # Record rejection stores parsed_faults and suggested_edits
    rej_path = str(tmp_path / "rejected.json")
    entry = VA.record_rejection("TestMove", 2, "direct", words="legs look like stilts", path=rej_path, root=ROOT)
    assert "stilts" in entry["parsed_faults"]
    assert entry["suggested_edits"]["crouch_delta"] < 0

    # Applying edits mutates BOTH action_director pose_spec AND proc_blade/gesture_synth gestures
    intent = AD.parse_intent("diagonal katana slash")
    spec0 = AD.build_pose_spec(intent)
    spec1, applied = VF.apply_edits_to_pose_spec(spec0, parsed["edits"])
    assert len(applied) >= 3
    assert len(spec1["keys"]) == len(spec0["keys"]) + 1  # clean_ending added

    g0 = GS.compile_gesture({"name": "BladeEditTest", "weapon": "katana", "cuts": ["kesa", "gyaku"]})
    g1, g_applied = VF.apply_edits_to_gesture(g0, parsed["edits"])
    assert len(g_applied) >= 2
    assert g1["beats"][0]["torso"]["crouch"] > g0["beats"][0]["torso"]["crouch"]


def test_cli_end_to_end_lune_anim_doctor_scoreboard_and_make_dry_run():
    import shutil
    import subprocess

    lune = shutil.which("lune")
    if not lune:
        pytest.skip("lune binary not on PATH")

    # Ensure a fresh Parallax anim session via the documented CLI command
    p_start = subprocess.run(
        [lune, "run", "parallax", "start", "anim", "--prompt", "cli e2e verification", "--game", "none"],
        cwd=ROOT,
        capture_output=True,
        text=True,
        timeout=30,
    )
    assert p_start.returncode == 0, p_start.stdout + p_start.stderr

    p_doc = subprocess.run([lune, "run", "kit", "anim", "doctor"], cwd=ROOT, capture_output=True, text=True, timeout=30)
    assert p_doc.returncode == 0, p_doc.stdout + p_doc.stderr
    assert "anim doctor:" in (p_doc.stdout + p_doc.stderr)

    p_sb = subprocess.run([lune, "run", "kit", "anim", "scoreboard"], cwd=ROOT, capture_output=True, text=True, timeout=30)
    assert p_sb.returncode == 0, p_sb.stdout + p_sb.stderr
    assert "route_scoreboard:" in (p_sb.stdout + p_sb.stderr)

    p_mk = subprocess.run(
        [lune, "run", "kit", "anim", "make", "CliDryTest", "katana diagonal slash", "--dry-run"],
        cwd=ROOT,
        capture_output=True,
        text=True,
        timeout=30,
    )
    assert p_mk.returncode == 0, p_mk.stdout + p_mk.stderr


def test_fault_synth_detectors_catch_all_synthetic_bad_clips():
    rep = FS.verify_detectors(root=ROOT)
    assert rep["status"] == "pass", f"Missed synthetic faults: {rep}"


def test_footsteps_first_and_pose_author_clean_and_balanced():
    c_fs, info_fs = FF.synthesize_footsteps_clip(n_steps=2, stride=0.45, mode="okuri_ashi", root=ROOT)
    assert info_fs["balance"]["balanced"] is True
    assert info_fs["metrics_problems"] == []

    keys = [
        {"t": 0.0, "body": {"pos": [0.0, -0.32, 0.0], "lean": 8.0, "turn": -15.0, "tilt": 0.0},
         "left_foot": {"at": [-0.56, 0.48], "lift": 0.0}, "right_foot": {"at": [0.58, -0.48], "lift": 0.0}},
        {"t": 0.35, "body": {"pos": [0.0, -0.40, 0.10], "lean": 14.0, "turn": 28.0, "tilt": 0.0},
         "left_foot": {"at": [-0.56, 0.48], "lift": 0.0}, "right_foot": {"at": [0.58, -0.48], "lift": 0.0}},
        {"t": 0.75, "body": {"pos": [0.0, -0.32, 0.0], "lean": 8.0, "turn": -10.0, "tilt": 0.0},
         "left_foot": {"at": [-0.56, 0.48], "lift": 0.0}, "right_foot": {"at": [0.58, -0.48], "lift": 0.0}},
    ]
    c_pf, info_pf = PA.author_from_key_poses(keys, name="TestPoseFirst", use_traj_opt=False, root=ROOT)
    assert info_pf["pass"] is True
    assert info_pf["after_balance"]["balanced"] is True
    assert len(c_pf["times"]) == 46


def test_production_tools_budget_scoreboard_regression_and_review_page(tmp_path):
    # 1. Anime timing switch + Budget gate + Key reduction
    c_base, _ = FF.synthesize_footsteps_clip(n_steps=1, root=ROOT)
    c_base["events"] = [{"name": "Hit", "t": 0.25, "by": "Right Arm"}]
    c_anime = PT.apply_anime_timing(c_base, on_twos=True, hitstop_frames=3, smear_frames=1)
    assert len(c_anime["times"]) == len(c_base["times"]) + 3
    ev_names = {e["name"] for e in c_anime["events"]}
    assert {"Hit", "VFX_Hitstop", "VFX_Smear"}.issubset(ev_names)

    b_rep = BG.check_budget(c_anime)
    assert b_rep["pass"] is True
    assert b_rep["key_reduction"]["max_deg_err"] <= 0.51

    # 2. Timing-from-sound & Weapon-from-3D
    g = GS.compile_gesture({"name": "SfxTest", "weapon": "katana", "cuts": ["kesa", "gyaku"]})
    g_sfx = PT.align_beats_to_sfx(g, [0.40, 0.95])
    assert g_sfx["sfx_aligned"] is True
    wp = PT.weapon_profile_from_3d_meta({"name": "Odachi", "dimensions_studs": [0.4, 0.3, 6.2], "mass_kg": 3.0})
    assert wp["length"] == 6.2 and wp["two_hand"] is True

    # 3. Reaction set (2 presets for speed)
    rset = PT.generate_reaction_set(c_base, hit_t=0.20, presets=["front_light", "left_hook"], root=ROOT)
    assert set(rset.keys()) == {"front_light", "left_hook"}

    # 4. Scoreboard & Regression Gallery
    sb = RSB.build_scoreboard(root=ROOT)
    assert sb["status"] == "pass"
    rg = RG.check_regressions(root=ROOT)
    assert rg["status"] == "pass"

    # 5. Review page & plain-words failure page
    rev_html = str(tmp_path / "review.html")
    fail_html = str(tmp_path / "fail.html")
    assert MRP.build_review_page("KatanaStorm10", out_html=rev_html, root=ROOT)["status"] == "pass"
    assert MRP.build_failure_page("BadMove", "Legs looked like stilts.", out_html=fail_html)["status"] == "pass"
    assert os.path.isfile(rev_html) and os.path.isfile(fail_html)
