"""test_anim_orchestrator_wiring.py — Comprehensive verification of Section 4 orchestrator wiring,
resumable stage cache, parallel candidate execution, verdict_feedback for all 5 builders,
move_review_page (diff strip + synced playback + localhost /verdict server), and honest score calibration.
"""
from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
import time
import urllib.error
import urllib.request
from pathlib import Path

import pytest
from PIL import Image, ImageDraw

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.abspath(os.path.join(HERE, "..", "..", ".."))
ANIM_DIR = os.path.join(ROOT, "kit", "anim")
if ANIM_DIR not in sys.path:
    sys.path.insert(0, ANIM_DIR)

import action_director as AD  # noqa: E402
import budget_gate as BG  # noqa: E402
import clip as C  # noqa: E402
import footsteps_first as FF  # noqa: E402
import gesture_synth as GS  # noqa: E402
import make_orchestrator as MO  # noqa: E402
import move_review_page as MRP  # noqa: E402
import pose_author as PA  # noqa: E402
import score_license as SL  # noqa: E402
import verdict_feedback as VF  # noqa: E402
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


def test_pose_author_and_footsteps_first_routes_live(tmp_path: Path) -> None:
    keys_path = tmp_path / "keys.json"
    keys_path.write_text(
        json.dumps([
            {
                "t": 0.0,
                "body": {"pos": [0.0, -0.32, 0.0], "lean": 3.0, "turn": -20.0, "tilt": -6.0},
                "head": {"look": [0.0, 0.04, 1.0], "tilt": 2.0},
                "right_arm": {"swing": 48.0, "out": 22.0, "twist": -20.0},
                "left_arm": {"swing": 62.0, "out": 24.0, "twist": 24.0},
                "left_foot": {"at": [-0.58, 0.48], "lift": 0.0, "turn": 8.0},
                "right_foot": {"at": [0.58, -0.48], "lift": 0.0, "turn": -18.0},
            },
            {
                "t": 0.22,
                "ease": "cubic_in",
                "body": {"pos": [0.0, -0.40, 0.14], "lean": 4.0, "turn": -38.0, "tilt": -9.0},
                "head": {"look": [0.08, 0.04, 1.0], "tilt": 4.0},
                "right_arm": {"swing": 10.0, "out": 34.0, "twist": -34.0},
                "left_arm": {"swing": 98.0, "out": 30.0, "twist": 32.0},
                "left_foot": {"at": [-0.58, 0.72], "lift": 0.26, "turn": 10.0},
                "right_foot": {"at": [0.58, -0.48], "lift": 0.0, "turn": -18.0},
            },
            {
                "t": 0.34,
                "ease": "cubic_out",
                "body": {"pos": [0.22, -0.48, 0.76], "lean": 28.0, "turn": 46.0, "tilt": 14.0},
                "head": {"look": [0.0, 0.03, 1.0], "tilt": -4.0},
                "right_arm": {"swing": 140.0, "out": 46.0, "twist": -36.0},
                "left_arm": {"swing": 12.0, "out": 42.0, "twist": 34.0},
                "left_foot": {"at": [-0.58, 0.98], "lift": 0.0, "turn": 10.0},
                "right_foot": {"at": [0.58, -0.22], "lift": 0.0, "turn": -18.0},
            },
            {
                "t": 0.72,
                "ease": "cubic_inout",
                "body": {"pos": [0.0, -0.32, 0.42], "lean": 5.0, "turn": -14.0, "tilt": -3.0},
                "head": {"look": [0.0, 0.04, 1.0], "tilt": 0.0},
                "right_arm": {"swing": 50.0, "out": 20.0, "twist": -20.0},
                "left_arm": {"swing": 60.0, "out": 22.0, "twist": 24.0},
                "left_foot": {"at": [-0.58, 0.90], "lift": 0.0, "turn": 8.0},
                "right_foot": {"at": [0.58, -0.06], "lift": 0.0, "turn": -18.0},
            },
        ]),
        encoding="utf-8",
    )

    nm_pa = "TestWire_PoseAuthor"
    nm_ff = "TestWire_FootstepsFirst"
    h_pa = h_ff = None
    try:
        rep_pa = MO.run_make(
            nm_pa,
            "grounded guard strike from authored key poses",
            category="combat",
            engine="pose_author",
            key_poses=str(keys_path),
            candidates=1,
            polish_rounds=0,
            skip_tools=["block", "look"],
            why="unit test pose_author wiring",
            out_path=str(tmp_path / f"{nm_pa}.make.json"),
            root=ROOT,
        )
        h_pa = (rep_pa.get("cache") or {}).get("hash")
        assert rep_pa["status"] == "pass", rep_pa
        assert rep_pa["provenance"]["engine"] == "pose_author"
        assert "pose_author" in rep_pa["provenance"]["tools_executed"]
        assert "budget_gate" in rep_pa["provenance"]["tools_executed"]
        assert rep_pa["budget_gate"]["pass"] is True
        assert rep_pa["provenance"]["budget_gate"]["pass"] is True
        assert rep_pa.get("review_page") and (Path(ROOT) / rep_pa["review_page"]).is_file()

        rep_ff = MO.run_make(
            nm_ff,
            "2-step advancing okuri ashi martial footwork",
            category="combat",
            engine="footsteps_first",
            footsteps_steps=2,
            footsteps_stride=0.45,
            footsteps_mode="okuri_ashi",
            candidates=1,
            polish_rounds=0,
            skip_tools=["block", "look"],
            why="unit test footsteps_first wiring",
            out_path=str(tmp_path / f"{nm_ff}.make.json"),
            root=ROOT,
        )
        h_ff = (rep_ff.get("cache") or {}).get("hash")
        assert rep_ff["status"] == "pass", rep_ff
        assert rep_ff["provenance"]["engine"] == "footsteps_first"
        assert "footsteps_first" in rep_ff["provenance"]["tools_executed"]
        assert rep_ff["budget_gate"]["pass"] is True
        assert rep_ff.get("review_page") and (Path(ROOT) / rep_ff["review_page"]).is_file()
    finally:
        _cleanup_build_artifacts(nm_pa, h_pa)
        _cleanup_build_artifacts(nm_ff, h_ff)


def test_resumable_content_hashed_stage_cache_hit_and_invalidation(tmp_path: Path) -> None:
    nm = "TestWire_CacheResume"
    h1 = h2 = None
    try:
        # 1. Cold build populates .verify/make_cache/<hash>.json
        r1 = MO.run_make(
            nm,
            "2-step grounded footwork advance",
            category="combat",
            engine="footsteps_first",
            footsteps_steps=2,
            candidates=1,
            polish_rounds=0,
            skip_tools=["block", "look"],
            why="unit test cache populate",
            out_path=str(tmp_path / "r1.json"),
            root=ROOT,
        )
        assert r1["status"] == "pass", r1
        h1 = r1["cache"]["hash"]
        assert r1["cache"]["hit"] is False
        assert r1["cache"].get("saved") is True
        assert (Path(ROOT) / ".verify" / "make_cache" / f"{h1}.json").is_file()

        # 2. Resume hits the content-hashed cache
        r2 = MO.run_make(
            nm,
            "2-step grounded footwork advance",
            category="combat",
            engine="footsteps_first",
            footsteps_steps=2,
            candidates=1,
            polish_rounds=0,
            skip_tools=["block", "look"],
            why="unit test cache hit",
            resume=True,
            out_path=str(tmp_path / "r2.json"),
            root=ROOT,
        )
        assert r2["status"] == "pass"
        assert r2["cache"]["hit"] is True
        assert r2["cache"]["hash"] == h1
        assert "cache_resume" in r2["stage_timings"]

        # 3. --no-cache bypasses cache read even with resume=True
        r3 = MO.run_make(
            nm,
            "2-step grounded footwork advance",
            category="combat",
            engine="footsteps_first",
            footsteps_steps=2,
            candidates=1,
            polish_rounds=0,
            skip_tools=["block", "look"],
            why="unit test no_cache",
            resume=True,
            no_cache=True,
            out_path=str(tmp_path / "r3.json"),
            root=ROOT,
        )
        assert r3["status"] == "pass"
        assert r3["cache"]["hit"] is False
        assert r3["cache"]["disabled"] is True

        # 4. Different brief produces a different hash -> cache miss
        r4 = MO.run_make(
            nm,
            "2-step defensive retreat footwork",
            category="combat",
            engine="footsteps_first",
            footsteps_steps=2,
            candidates=1,
            polish_rounds=0,
            skip_tools=["block", "look"],
            why="unit test cache miss on changed brief",
            resume=True,
            out_path=str(tmp_path / "r4.json"),
            root=ROOT,
        )
        h2 = r4["cache"]["hash"]
        assert h2 != h1
        assert r4["cache"]["hit"] is False
    finally:
        _cleanup_build_artifacts(nm, h1)
        if h2 and h2 != h1:
            _cleanup_build_artifacts(nm, h2)


def test_parallel_candidates_deterministic_pool_and_live_tournament(tmp_path: Path) -> None:
    # Deterministic order even when later items finish faster than earlier items
    def _worker(k: int) -> dict:
        time.sleep(0.03 * (3 - k))
        return {"idx": k, "val": k * 10}

    par = MO._run_candidates_pool([0, 1, 2], _worker, parallel=True, max_workers=3)
    seq = MO._run_candidates_pool([0, 1, 2], _worker, parallel=False)
    assert par == seq == [{"idx": 0, "val": 0}, {"idx": 1, "val": 10}, {"idx": 2, "val": 20}]

    nm = "TestWire_ParallelBlade"
    h_p = None
    try:
        rep = MO.run_make(
            nm,
            "aggressive two-handed katana diagonal kesa slash",
            category="combat",
            engine="proc_blade",
            candidates=2,
            parallel_candidates=True,
            max_workers=2,
            polish_rounds=0,
            skip_tools=["dossier", "block", "look"],
            why="unit test parallel candidates",
            out_path=str(tmp_path / f"{nm}.make.json"),
            root=ROOT,
        )
        h_p = (rep.get("cache") or {}).get("hash")
        assert rep["status"] == "pass", rep
        tourn = rep["provenance"]["tournament"]
        assert tourn["parallel"] is True
        assert tourn["count"] == 2
        assert [s["idx"] for s in tourn["scores"]] == [0, 1]
    finally:
        _cleanup_build_artifacts(nm, h_p)


def test_universal_cleaner_explicit_and_auto_recovery(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    # 1. Explicit --clean wired cleanly
    nm = "TestWire_CleanExplicit"
    h_c = None
    try:
        rep = MO.run_make(
            nm,
            "2-step advancing martial footwork",
            category="combat",
            engine="footsteps_first",
            clean_clip=True,
            candidates=1,
            polish_rounds=0,
            skip_tools=["block", "look"],
            why="unit test explicit clean_clip",
            out_path=str(tmp_path / f"{nm}.make.json"),
            root=ROOT,
        )
        h_c = (rep.get("cache") or {}).get("hash")
        assert rep["status"] == "pass", rep
        assert rep["provenance"]["clean_clip"]["mode"] == "explicit"
        assert "pose_author.clean_clip" in rep["provenance"]["tools_executed"]
    finally:
        _cleanup_build_artifacts(nm, h_c)

    # 2. Auto-recovery pass fixes floor penetration automatically when a clip fails contact gates
    nm_rec = "TestWire_CleanAutoRecovery"
    h_r = None
    orig_synth = FF.synthesize_footsteps_clip

    def _sunken_footsteps(*args, **kwargs):
        clip, info = orig_synth(*args, **kwargs)
        # Sink torso by 0.6 studs so soles penetrate floor -> triggers auto-recovery cleaner
        for fr in clip["joints"]["Torso"]["frames"]:
            fr[5] = round(float(fr[5]) - 0.6, 5)
        return clip, info

    monkeypatch.setattr(FF, "synthesize_footsteps_clip", _sunken_footsteps)
    try:
        rep_rec = MO.run_make(
            nm_rec,
            "2-step advancing footwork with floor sink",
            category="combat",
            engine="footsteps_first",
            clean_clip=False,
            auto_clean_recovery=True,
            candidates=1,
            polish_rounds=0,
            skip_tools=["block", "look"],
            why="unit test auto clean recovery",
            out_path=str(tmp_path / f"{nm_rec}.make.json"),
            root=ROOT,
        )
        h_r = (rep_rec.get("cache") or {}).get("hash")
        assert rep_rec["provenance"] is not None
        cl_rep = rep_rec["provenance"].get("clean_clip")
        assert cl_rep is not None and cl_rep["mode"] == "auto_recovery"
        assert cl_rep["kept"] is True
        assert cl_rep["after_problems"] < cl_rep["before_problems"]
    finally:
        _cleanup_build_artifacts(nm_rec, h_r)


def test_production_tools_flags_anime_sfx_and_weapon_meta(tmp_path: Path) -> None:
    nm = "TestWire_ProdTools"
    h_pt = None
    wmeta_p = tmp_path / "odachi_meta.json"
    wmeta_p.write_text(
        json.dumps({"name": "Odachi3D", "weapon": "greatsword", "dimensions_studs": [0.35, 0.35, 6.0], "mass_kg": 2.9}),
        encoding="utf-8",
    )
    try:
        rep = MO.run_make(
            nm,
            "heavy two-handed katana diagonal kesa slash",
            category="combat",
            engine="proc_blade",
            anime_timing=True,
            hitstop_frames=2,
            sfx_times="0.42",
            weapon_meta=str(wmeta_p),
            candidates=1,
            polish_rounds=0,
            skip_tools=["dossier", "block", "look"],
            why="unit test production_tools flags",
            out_path=str(tmp_path / f"{nm}.make.json"),
            root=ROOT,
        )
        h_pt = (rep.get("cache") or {}).get("hash")
        assert rep["provenance"] is not None
        pt = rep["provenance"].get("production_tools") or {}
        assert pt["weapon_profile"]["length"] == 6.0
        assert pt["weapon_profile"]["two_hand"] is True
        assert pt["sfx_times"] == [0.42]
        assert pt["anime_timing"]["hitstop_frames"] == 2
        clip_abs = Path(ROOT) / rep["provenance"]["clip"]
        clip_data = json.loads(clip_abs.read_text(encoding="utf-8"))
        ev_names = {e["name"] for e in clip_data.get("events") or []}
        assert {"Hit", "VFX_Hitstop", "VFX_Smear"}.issubset(ev_names)
    finally:
        _cleanup_build_artifacts(nm, h_pt)


def test_verdict_feedback_wired_across_all_5_builders(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    parsed = VF.parse_verdict_words("legs look like stilts, falls over, arms only, too slow, stupid end")
    edits = parsed["edits"]
    assert edits

    # 1. direct
    spec0 = AD.build_pose_spec(AD.parse_intent("diagonal katana slash"))
    spec1, app_dir = MO._apply_verdict_feedback_route("direct", spec0, edits)
    assert len(app_dir) >= 2 and spec1 != spec0

    # 2. proc_blade
    g0 = GS.compile_gesture({"name": "VfBlade", "weapon": "katana", "cuts": ["kesa"]})
    g1, app_bl = MO._apply_verdict_feedback_route("proc_blade", g0, edits)
    assert len(app_bl) >= 2 and g1 != g0

    # 3. proc_strike
    s0 = {"time": 0.0, "weight": 0.0, "space": 0.0, "flow": 0.0, "variant": 0}
    s1, app_st = MO._apply_verdict_feedback_route("proc_strike", s0, edits)
    assert len(app_st) >= 1 and s1 != s0

    # 4. proc_kick
    kick_d = json.loads((Path(ROOT) / "assets" / "animations" / "dossiers" / "roundhouse_kick.json").read_text(encoding="utf-8"))
    kick_d1, app_kk = MO._apply_verdict_feedback_route("proc_kick", kick_d, edits)
    assert len(app_kk) >= 1 and kick_d1 != kick_d

    # 5. proc_react
    react_d = json.loads((Path(ROOT) / "assets" / "animations" / "dossiers" / "head_hook_reaction.json").read_text(encoding="utf-8"))
    react_d1, app_rc = MO._apply_verdict_feedback_route("proc_react", react_d, edits)
    assert len(app_rc) >= 1 and react_d1 != react_d

    # Verify live orchestrator stamps verdict_feedback in provenance when edits exist for piece
    monkeypatch.setattr(
        VF,
        "edits_for_piece",
        lambda _nm, root=ROOT: {"piece": _nm, "matched_critiques": ["legs look like stilts"], "faults": ["stilts"], "edits": {"crouch_delta": -0.14, "stance_width_delta": 0.24}},
    )
    nm = "TestWire_VfLiveBlade"
    h_vf = None
    try:
        rep = MO.run_make(
            nm,
            "two-handed katana diagonal kesa slash",
            category="combat",
            engine="proc_blade",
            candidates=1,
            polish_rounds=0,
            skip_tools=["dossier", "block", "look"],
            why="unit test live verdict_feedback wiring",
            out_path=str(tmp_path / f"{nm}.make.json"),
            root=ROOT,
        )
        h_vf = (rep.get("cache") or {}).get("hash")
        assert rep["status"] == "pass", rep
        vf_prov = rep["provenance"].get("verdict_feedback")
        assert vf_prov and vf_prov["route"] == "proc_blade" and len(vf_prov["applied"]) >= 1
        assert "verdict_feedback" in rep["provenance"]["tools_executed"]
    finally:
        _cleanup_build_artifacts(nm, h_vf)


def test_auto_failure_page_generated_on_failed_build(tmp_path: Path) -> None:
    # Build a broken floating static clip that fails gates -> make must fail & emit failure.html
    bad_clip_p = tmp_path / "BrokenFloat.clip.json"
    times = [round(i / 60.0, 6) for i in range(30)]
    rest = [0.0, 0.0, 0.0, 1.0, 0.0, 5.0, 0.0]  # floating 5 studs in the air
    joints = {j: {"frames": [list(rest) for _ in times]} for j in ("Torso", "Head", "Right Arm", "Left Arm", "Right Leg", "Left Leg")}
    bad_clip_p.write_text(
        json.dumps({"schema": 1, "name": "TestWire_FailPage", "rig": "R6", "fps": 60, "duration": times[-1], "loop": False, "times": times, "events": [], "joints": joints}),
        encoding="utf-8",
    )

    nm = "TestWire_FailPage"
    try:
        rep = MO.run_make(
            nm,
            "grounded combat punch",
            category="combat",
            clip_path=str(bad_clip_p),
            polish_rounds=0,
            skip_tools=["dossier", "block", "look"],
            why="unit test auto failure page",
            out_path=str(tmp_path / f"{nm}.make.json"),
            root=ROOT,
        )
        assert rep["status"] == "fail"
        assert rep.get("failure_page")
        fail_html = Path(ROOT) / rep["failure_page"]
        assert fail_html.is_file()
        html_txt = fail_html.read_text(encoding="utf-8")
        assert f"Build Rejected: {nm}" in html_txt
        assert "gates" in html_txt and "failed" in html_txt
    finally:
        _cleanup_build_artifacts(nm)


def test_move_review_page_diff_strip_synced_playback_and_verdict_server(tmp_path: Path) -> None:
    # Create synthetic prior strip, current strip (with clear visual change), ref image, and gif
    prior_p = tmp_path / "strip_prior.png"
    curr_p = tmp_path / "strip_curr.png"
    ref_p = tmp_path / "ref.png"
    gif_p = tmp_path / "result.gif"
    clip_p = tmp_path / "DemoMove.clip.json"

    im1 = Image.new("RGB", (320, 120), (30, 34, 42))
    ImageDraw.Draw(im1).rectangle([40, 20, 110, 100], fill=(40, 120, 220))
    im1.save(prior_p)

    im2 = Image.new("RGB", (320, 120), (30, 34, 42))
    ImageDraw.Draw(im2).rectangle([160, 20, 240, 100], fill=(230, 190, 50))
    im2.save(curr_p)
    im1.save(ref_p)
    im1.save(gif_p, save_all=True, append_images=[im2], duration=120, loop=0)

    c_demo, _ = FF.synthesize_footsteps_clip(n_steps=1, name="DemoMove", root=ROOT)
    c_demo["events"] = [{"name": "Hit", "t": 0.25, "by": "Right Arm"}]
    clip_p.write_text(json.dumps(c_demo), encoding="utf-8")

    out_html = tmp_path / "DemoMove.review.html"
    rep = MRP.build_review_page(
        "DemoMove",
        clip_path=str(clip_p),
        gif_path=str(gif_p),
        strip_path=str(curr_p),
        prior_strip_path=str(prior_p),
        ref_path=str(ref_p),
        out_html=str(out_html),
        root=str(tmp_path),
    )
    assert rep["status"] == "pass"
    assert rep["has_diff_strip"] is True
    assert rep["has_synced_playback"] is True
    assert rep["diff_stats"]["changed_pct"] > 5.0
    assert Path(rep["diff_strip"]).is_file()

    html_txt = out_html.read_text(encoding="utf-8")
    assert "what-changed-card" in html_txt
    assert "synced-playback-card" in html_txt
    assert "btn-play-pause" in html_txt
    assert "btn-restart-sync" in html_txt
    assert "lune run kit verdict anim DemoMove" in html_txt
    assert "/verdict" in html_txt

    # Local interactive verdict server (sandboxed to tmp_path, use_cli=False)
    server, url = MRP.serve_review_page(
        "DemoMove",
        str(out_html),
        host="127.0.0.1",
        port=0,
        root=str(tmp_path),
        use_cli=False,
        background=True,
    )
    try:
        # GET / serves review HTML
        with urllib.request.urlopen(url, timeout=5) as resp:
            assert resp.status == 200
            body = resp.read().decode("utf-8")
            assert "Review: DemoMove" in body

        # POST /verdict records cleanly via file contract
        req = urllib.request.Request(
            url + "verdict",
            data=json.dumps({"piece": "DemoMove", "score": 8.5, "words": "solid legs and crisp hit"}).encode("utf-8"),
            headers={"Content-Type": "application/json"},
            method="POST",
        )
        with urllib.request.urlopen(req, timeout=5) as resp:
            assert resp.status == 200
            v_res = json.loads(resp.read().decode("utf-8"))
            assert v_res["status"] == "pass"
            assert v_res["score"] == 8.5
            assert (tmp_path / ".verify" / "make" / "verdicts_log.json").is_file()
            assert (tmp_path / "assets" / "animations" / "calibration" / "accepted_keepers.json").is_file()

        # Invalid score / unsafe piece name rejected with HTTP 400
        bad_req = urllib.request.Request(
            url + "verdict",
            data=json.dumps({"piece": "../bad", "score": 99, "words": "nope"}).encode("utf-8"),
            headers={"Content-Type": "application/json"},
            method="POST",
        )
        with pytest.raises(urllib.error.HTTPError) as exc_info:
            urllib.request.urlopen(bad_req, timeout=5)
        assert exc_info.value.code == 400
    finally:
        server.shutdown()
        server.server_close()


def test_honest_score_license_and_vlm_critic_calibration(tmp_path: Path) -> None:
    lic_path = Path(ROOT) / "assets" / "animations" / "calibration" / "score_licenses.json"
    assert lic_path.is_file()
    lic = json.loads(lic_path.read_text(encoding="utf-8"))
    assert "calibrated_at" in lic and str(lic["calibrated_at"]).endswith("Z")
    scores = lic["scores"]

    # jitter_artifacts is empirically licensed on 142 real blind A/B votes (0.99 over 98 untied)
    assert scores["jitter_artifacts"]["licensed"] is True
    assert scores["jitter_artifacts"]["accuracy"] >= 0.70
    assert scores["jitter_artifacts"]["votes"] >= 5

    # Every score < 0.70 MUST stay unlicensed (never faked!)
    for sname, sdata in scores.items():
        if sdata.get("accuracy") is None or float(sdata["accuracy"]) < 0.70 or int(sdata.get("untied") or 0) < 5:
            if sname != "jitter_artifacts":
                assert sdata["licensed"] is False, f"{sname} illegally licensed: {sdata}"
    assert SL.is_licensed("owner_judge", root=ROOT) is False
    assert SL.is_licensed("anim_vision", root=ROOT) is False
    assert SL.is_licensed("vlm_critic", root=ROOT) is False

    # Verify live ab_pairs_override handles OJ.artifacts() tuple return cleanly (no TypeError)
    c1, _ = FF.synthesize_footsteps_clip(n_steps=1, name="CalA", root=ROOT)
    c2, _ = FF.synthesize_footsteps_clip(n_steps=2, name="CalB", root=ROOT)
    p1 = tmp_path / "a.clip.json"
    p2 = tmp_path / "b.clip.json"
    p1.write_text(json.dumps(c1), encoding="utf-8")
    p2.write_text(json.dumps(c2), encoding="utf-8")
    res_j = SL.evaluate_score_on_ab("jitter_artifacts", root=ROOT, ab_pairs_override=[(str(p1), str(p2))])
    assert res_j["votes"] == 1
    assert res_j["licensed"] is False  # < MIN_AB_VOTES (5)

    # Verify vlm_critic.calibrate_against_history on sheet_pairs honestly refuses licensing < 5 pairs
    s1 = tmp_path / "s1.png"
    s2 = tmp_path / "s2.png"
    Image.new("RGB", (300, 300), (40, 44, 52)).save(s1)
    Image.new("RGB", (300, 300), (40, 44, 52)).save(s2)
    vcal = VC.calibrate_against_history(sheet_pairs=[(str(s1), str(s2))], use_siglip2=False)
    assert vcal["licensed"] is False
    assert str(vcal["calibrated_at"]).endswith("Z")


def test_section4_cli_single_line_json_verdicts(tmp_path: Path) -> None:
    clip_p = tmp_path / "CliClip.clip.json"
    p_ff = subprocess.run(
        [sys.executable, "kit/anim/footsteps_first.py", "demo", "--out", str(clip_p), "--steps", "1"],
        cwd=ROOT,
        capture_output=True,
        text=True,
        timeout=30,
    )
    assert p_ff.returncode == 0, p_ff.stdout + p_ff.stderr
    ff_last = p_ff.stdout.strip().splitlines()[-1]
    assert json.loads(ff_last)["status"] == "pass"

    p_bg = subprocess.run(
        [sys.executable, "kit/anim/budget_gate.py", str(clip_p)],
        cwd=ROOT,
        capture_output=True,
        text=True,
        timeout=30,
    )
    assert p_bg.returncode == 0, p_bg.stdout + p_bg.stderr
    bg_last = p_bg.stdout.strip().splitlines()[-1]
    assert json.loads(bg_last)["pass"] is True

    out_html = tmp_path / "cli_rev.html"
    p_mrp = subprocess.run(
        [sys.executable, "kit/anim/move_review_page.py", "build", "CliMove", "--clip", str(clip_p), "--out", str(out_html)],
        cwd=ROOT,
        capture_output=True,
        text=True,
        timeout=30,
    )
    assert p_mrp.returncode == 0, p_mrp.stdout + p_mrp.stderr
    mrp_last = p_mrp.stdout.strip().splitlines()[-1]
    assert json.loads(mrp_last)["status"] == "pass"
