"""test_anim_creative_tools.py — End-to-end tests for all 5 Section 4 creative R6 tools.

Exercises:
  1. ``kit/anim/r6_mannequin_web.py`` (HTML5 mannequin editor, COM balance HUD, exact pose_author round-trip, CLI)
  2. ``kit/anim/pose_bank.py`` (real workspace clip indexing, semantic+geometric query, pure-rhythm timing skeleton, CLI)
  3. ``kit/anim/moveset_builder.py`` (shared stance & seam checks, cancel/buffer combo tree, reel HTML/JSON, style variants, CLI)
  4. ``kit/anim/coupled_pair.py`` (blade_impact / parry_lock / grab-throw coupled solver, grounding & COM balance, CLI)
  5. ``kit/anim/phase_judge.py`` (per-phase balance & biomechanics, contact timing error, game-distance readability, measured dossier verifier, CLI)
"""

from __future__ import annotations

import copy
import json
import math
import os
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", "..", ".."))
ANIM_DIR = os.path.join(ROOT, "kit", "anim")
if ANIM_DIR not in sys.path:
    sys.path.insert(0, ANIM_DIR)

import clip as C  # noqa: E402
import coupled_pair as CP  # noqa: E402
import motion_core as MC  # noqa: E402
import moveset_builder as MB  # noqa: E402
import phase_judge as PJ  # noqa: E402
import pose_author as PA  # noqa: E402
import pose_bank as PB  # noqa: E402
import r6_mannequin_web as MW  # noqa: E402


def _run_cli(script: str, args: list[str]) -> tuple[int, dict, str]:
    cmd = [sys.executable, os.path.join(ANIM_DIR, script), *args]
    proc = subprocess.run(cmd, cwd=ROOT, capture_output=True, text=True, check=False)
    lines = [ln.strip() for ln in (proc.stdout or "").splitlines() if ln.strip()]
    assert lines, f"{script} produced empty stdout; stderr={proc.stderr}"
    # Run.content contract: last stdout line MUST be valid single-line JSON!
    parsed = json.loads(lines[-1])
    assert isinstance(parsed, dict)
    assert "schema" in parsed and "status" in parsed
    return proc.returncode, parsed, proc.stdout


def _real_clip_path(*candidates: str) -> str | None:
    for name in candidates:
        p = os.path.join(ROOT, "build", "animations", name)
        if os.path.isfile(p):
            return p
    return None


def _make_clean_strike_clip(name: str = "SynthStrike", fps: int = 60, hit_t: float = 0.35) -> dict:
    """Author a clean, grounded, COM-balanced R6 strike clip via pose_author."""
    keys = MW.default_key_poses()
    # Scale key frames to match requested fps cleanly
    scale = fps / 60.0
    scaled = []
    for k in keys:
        kc = copy.deepcopy(k)
        kc["f"] = int(round(kc["f"] * scale))
        scaled.append(kc)
    clip_data, _ = PA.author_from_key_poses(
        scaled,
        name=name,
        fps=fps,
        clean=True,
        preserve_exact=True,
        use_traj_opt=False,
        root=ROOT,
    )
    clip_data["events"] = [
        {"name": "Swing", "t": round(max(0.05, hit_t - 0.12), 4), "by": "Right Arm"},
        {"name": "Hit", "t": round(hit_t, 4), "by": "Right Arm"},
    ]
    return clip_data


# ---------------------------------------------------------------------------
# 1. r6_mannequin_web.py
# ---------------------------------------------------------------------------

def test_mannequin_web_html_and_pose_author_roundtrip(tmp_path: Path):
    out_html = tmp_path / "mannequin.html"
    verdict = MW.write_mannequin_html(str(out_html), clip_name="TestSlash", fps=60)
    assert verdict["pass"] is True
    assert out_html.is_file()
    html = out_html.read_text(encoding="utf-8")

    # Verify all 6 R6 parts, live COM A-frame balance indicator, timeline & export/import UI exist
    for token in (
        "Torso", "Head", "Right Arm", "Left Arm", "Right Leg", "Left Leg",
        "COM A-Frame Balance", "exportPoseAuthorJson", "btnImport", "btnExport", "keyStrip",
    ):
        assert token in html

    # Verify default exported key poses solve cleanly through pose_author.author_from_key_poses
    poses = MW.default_key_poses()
    val = MW.validate_key_pose_spec({"name": "TestSlash", "fps": 60, "keys": poses}, test_solve=True, root=ROOT)
    assert val["valid"] is True
    assert val["solve"] is not None
    assert val["solve"]["frames"] >= 30

    # Verify key_poses_from_clip works on a real workspace clip
    real_p = _real_clip_path("KatanaHybrid1_Kesa.clip.json", "KatanaMaster1_Kesa.clip.json", "BoxingCombo3_Fixed.clip.json")
    if real_p:
        extracted, fps, nm = MW.key_poses_from_clip(real_p, max_keys=6, root=ROOT)
        assert len(extracted) >= 2
        assert fps > 0
        assert nm

    # Verify CLI emits valid single-line JSON
    cli_html = tmp_path / "mannequin_cli.html"
    rc, payload, _ = _run_cli("r6_mannequin_web.py", ["--out", str(cli_html), "--name", "CliSlash"])
    assert rc == 0
    assert payload["status"] == "pass"
    assert cli_html.is_file()


# ---------------------------------------------------------------------------
# 2. pose_bank.py
# ---------------------------------------------------------------------------

def test_pose_bank_index_query_and_timing_skeleton(tmp_path: Path):
    real_clips_dir = os.path.join(ROOT, "build", "animations")
    bank_out = tmp_path / "pose_bank_idx.json"

    # Index real clips from build/animations (bounded for fast test runtime)
    bank = PB.index_clips(dirs=[real_clips_dir], out_path=str(bank_out), root=ROOT, max_clips=18)
    assert bank_out.is_file()
    assert bank["clips_indexed"] >= 5
    assert bank["pose_count"] >= 15

    # Natural-language geometric + tag query
    matches = PB.query("low guard, blade right", top_k=5, bank=bank)
    assert len(matches) == 5
    assert matches[0]["similarity"] >= matches[-1]["similarity"]
    for m in matches:
        assert "clip_name" in m and "frame_idx" in m and "t" in m and "similarity" in m and "pose_dict" in m
        assert 0.0 <= m["similarity"] <= 1.0
        assert "Torso" in m["pose_dict"]

    # Geometric pose-to-pose lookup should return exact self-match (~1.0 similarity)
    seed_pose = matches[0]["pose_dict"]
    nn = PB.query_by_pose(seed_pose, top_k=3, bank=bank)
    assert nn[0]["similarity"] >= 0.99

    # Timing skeleton extraction (pure rhythm — zero joint pose data copied!)
    real_p = _real_clip_path("KatanaHybrid1_Kesa.clip.json", "KatanaMaster1_Kesa.clip.json", "BoxingCombo3_Fixed.clip.json")
    assert real_p is not None
    skel = PB.extract_timing_skeleton(real_p, root=ROOT)
    assert skel["kind"] == "timing_skeleton"
    assert "joints" not in skel and "pose_dict" not in skel
    ratios = skel["phase_ratios"]
    assert set(ratios.keys()) == {"windup", "strike", "hold_hitstop", "recovery"}
    assert abs(sum(ratios.values()) - 1.0) <= 0.01
    assert skel["duration_s"] > 0.0 and skel["fps"] > 0.0

    # Verify non-60fps clip keeps true FPS (FPS-agnostic check)
    clip_30 = _make_clean_strike_clip("Strike30", fps=30, hit_t=0.36)
    skel_30 = PB.extract_timing_skeleton(clip_30, root=ROOT)
    assert abs(skel_30["fps"] - 30.0) < 0.5
    assert any(ev["name"] == "Hit" for ev in skel_30["events"])

    # CLI checks (single-line JSON stdout)
    rc_q, pay_q, _ = _run_cli("pose_bank.py", ["query", "low guard, blade right", "--top-k", "3", "--bank", str(bank_out)])
    assert rc_q == 0 and pay_q["status"] == "pass" and pay_q["count"] == 3

    skel_out = tmp_path / "skel.json"
    rc_s, pay_s, _ = _run_cli("pose_bank.py", ["skeleton", real_p, "--out", str(skel_out)])
    assert rc_s == 0 and pay_s["status"] == "pass" and skel_out.is_file()


# ---------------------------------------------------------------------------
# 3. moveset_builder.py
# ---------------------------------------------------------------------------

def test_moveset_builder_verify_reel_and_style_variants(tmp_path: Path):
    # Two seamlessly linked clips sharing the same guard stance
    c1 = _make_clean_strike_clip("Combo1", fps=60, hit_t=0.35)
    c2 = _make_clean_strike_clip("Combo2", fps=60, hit_t=0.32)
    p1 = tmp_path / "Combo1.clip.json"
    p2 = tmp_path / "Combo2.clip.json"
    p1.write_text(json.dumps(c1), encoding="utf-8")
    p2.write_text(json.dumps(c2), encoding="utf-8")

    # Pass case: shared stance + clean end->start seam + combo tree windows
    ver = MB.verify_moveset([str(p1), str(p2)], name="KatanaSet", root=ROOT)
    assert ver["pass"] is True
    assert ver["shared_stance"]["all_pass"] is True
    assert len(ver["transitions"]) == 1
    assert ver["transitions"][0]["pass"] is True
    st1 = ver["combo_tree"]["states"]["Combo1"]
    assert st1["cancel_window_s"][0] < st1["cancel_window_s"][1]
    assert st1["input_buffer_s"][0] <= st1["input_buffer_s"][1] <= st1["cancel_window_s"][0] + 1e-4

    # Negative test: corrupt Combo2 opening Torso rotation by 90 deg -> MUST fail seam & stance (zero silent passes!)
    c_bad = copy.deepcopy(c2)
    c_bad["joints"]["Torso"]["frames"][0][:4] = [0.0, 0.707107, 0.0, 0.707107]
    ver_bad = MB.verify_moveset({"Combo1": c1, "ComboBad": c_bad}, max_seam_deg=15.0, max_stance_deg=20.0, root=ROOT)
    assert ver_bad["pass"] is False
    assert any("SEAM_ERROR" in p for p in ver_bad["problems"])
    assert any("STANCE_DRIFT" in p for p in ver_bad["problems"])

    # Moveset combo reel HTML + JSON
    reel_html = tmp_path / "reel.html"
    reel_json = tmp_path / "reel.json"
    reel = MB.build_moveset_reel([str(p1), str(p2)], out_json=str(reel_json), out_html=str(reel_html), name="KatanaSet", root=ROOT)
    assert reel["pass"] is True
    assert reel_html.is_file() and reel_json.is_file()
    assert "Moveset Combo Reel" in reel_html.read_text(encoding="utf-8")

    # Bounded in-style runtime variations
    vars_res = MB.generate_style_variants(c1, count=3, seed=7, max_pose_drift_deg=8.0, max_pos_drift=0.10, root=ROOT)
    assert vars_res["pass"] is True
    assert len(vars_res["variants"]) == 3
    for rep in vars_res["reports"]:
        assert rep["max_drift_deg"] <= 8.0
        assert rep["max_pos_drift"] <= 0.10
        assert rep["seam_start_deg"] < 0.01
        assert rep["seam_end_deg"] < 0.01

    # Also exercise real KatanaHybrid1/2/3 clips through reel generation
    k1 = _real_clip_path("KatanaHybrid1_Kesa.clip.json", "KatanaMaster1_Kesa.clip.json")
    k2 = _real_clip_path("KatanaHybrid2_Gyaku.clip.json", "KatanaMaster2_Gyaku.clip.json")
    if k1 and k2:
        real_reel = MB.build_moveset_reel([k1, k2], out_json=str(tmp_path / "real_reel.json"), name="RealKatana", root=ROOT)
        assert real_reel["frame_count"] > 10

    # CLI checks
    tree_out = tmp_path / "tree.json"
    rc_v, pay_v, _ = _run_cli("moveset_builder.py", ["verify", str(p1), str(p2), "--out", str(tree_out)])
    assert rc_v == 0 and pay_v["status"] == "pass" and tree_out.is_file()

    var_dir = tmp_path / "variants"
    rc_g, pay_g, _ = _run_cli("moveset_builder.py", ["variants", str(p1), "--count", "2", "--out-dir", str(var_dir)])
    assert rc_g == 0 and pay_g["status"] == "pass" and len(pay_g["saved"]) == 2


# ---------------------------------------------------------------------------
# 4. coupled_pair.py
# ---------------------------------------------------------------------------

def test_coupled_pair_solver_and_cli(tmp_path: Path):
    att = _make_clean_strike_clip("AttackerPunch", fps=60, hit_t=0.35)
    vic = _make_clean_strike_clip("VictimGuard", fps=60, hit_t=0.35)

    # Test 1: blade_impact / punch impact convergence from wider spacing (4.2 studs)
    contacts = [
        {
            "type": "blade_impact",
            "t_start": 0.30,
            "t_end": 0.40,
            "attacker_part": "RightHand",
            "victim_part": "Torso",
            "target_dist": 0.35,
        }
    ]
    res = CP.solve_coupled_pair(att, vic, contacts, spacing=4.2, victim_yaw_deg=180.0, root=ROOT)
    assert res["pass"] is True
    c0 = res["contacts"][0]
    assert c0["after_mean_dist"] < c0["before_mean_dist"]
    assert c0["improved_studs"] > 0.5
    assert res["attacker_balance"]["after"]["balanced"] is True
    assert res["victim_balance"]["after"]["balanced"] is True
    assert res["grounding"]["attacker"]["min_sole_y"] >= -3.08
    assert res["grounding"]["victim"]["min_sole_y"] >= -3.08

    # Test 2: parry_lock + grab/throw on real sparring clips if present
    att_real = _real_clip_path("BoxingSpar10s_Attacker.clip.json", "KatanaHybrid1_Kesa.clip.json")
    vic_real = _real_clip_path("BoxingSpar10s_Defender.clip.json", "KatanaHybrid2_Gyaku.clip.json")
    if att_real and vic_real:
        # Slice to first 60 frames for crisp test runtime
        ca = C.load_clip(att_real)
        cv = C.load_clip(vic_real)
        for clip_d in (ca, cv):
            n_keep = min(45, len(clip_d["times"]))
            clip_d["times"] = clip_d["times"][:n_keep]
            clip_d["duration"] = clip_d["times"][-1]
            for jd in clip_d["joints"].values():
                if jd.get("frames"):
                    jd["frames"] = jd["frames"][:n_keep]
            if isinstance(clip_d.get("root"), list):
                clip_d["root"] = clip_d["root"][:n_keep]
            if isinstance(clip_d.get("sword"), dict):
                for tr in ("tip", "grip_path", "edge"):
                    if isinstance(clip_d["sword"].get(tr), list):
                        clip_d["sword"][tr] = clip_d["sword"][tr][:n_keep]
        parry_res = CP.solve_coupled_pair(
            ca, cv,
            [{"type": "parry_lock", "t_start": 0.20, "t_end": 0.35, "attacker_part": "RightHand", "victim_part": "RightHand"}],
            spacing=3.5,
            root=ROOT,
        )
        assert parry_res["contacts"][0]["after_mean_dist"] < parry_res["contacts"][0]["before_mean_dist"]

    # CLI test
    att_p = tmp_path / "att.clip.json"
    vic_p = tmp_path / "vic.clip.json"
    att_p.write_text(json.dumps(att), encoding="utf-8")
    vic_p.write_text(json.dumps(vic), encoding="utf-8")
    out_dir = tmp_path / "pair_out"
    rc, pay, _ = _run_cli(
        "coupled_pair.py",
        [str(att_p), str(vic_p), "--contact", "grab:0.28:0.38:RightHand:Torso:0.25", "--spacing", "4.0", "--out-dir", str(out_dir)],
    )
    assert rc == 0 and pay["status"] == "pass"
    assert os.path.isfile(pay["saved"]["manifest"])


# ---------------------------------------------------------------------------
# 5. phase_judge.py
# ---------------------------------------------------------------------------

def _synthetic_landmarks(n_frames: int = 45, fps: float = 30.0, yaw_span_deg: float = 75.0) -> dict:
    """Create a realistic synthetic 33-landmark MediaPipe sequence with controlled yaw & wrist strike."""
    frames = []
    for i in range(n_frames):
        u = i / max(n_frames - 1, 1)
        yaw = math.radians(-yaw_span_deg * 0.5 + yaw_span_deg * u)
        pts = [[0.0, 0.0, 0.0] for _ in range(33)]
        # Hips (23, 24)
        pts[23] = [-0.15, 0.0, 0.0]
        pts[24] = [0.15, 0.0, 0.0]
        # Shoulders (11, 12) rotating by yaw
        sh_x = 0.22 * math.cos(yaw)
        sh_z = 0.22 * math.sin(yaw)
        pts[11] = [-sh_x, 0.52, -sh_z]
        pts[12] = [sh_x, 0.52, sh_z]
        # Wrists (15, 16)
        pts[15] = [-0.30, 0.35, 0.20]
        pts[16] = [0.35 * math.cos(yaw), 0.45 - 0.25 * math.sin(u * math.pi), 0.45 * math.sin(u * math.pi)]
        # Ankles (27, 28)
        pts[27] = [-0.25, -0.88, 0.10]
        pts[28] = [0.25, -0.88, -0.10]
        frames.append(pts)
    return {"fps": fps, "source": "synthetic_ref.mp4", "frames": frames}


def test_phase_judge_all_four_checks_and_cli(tmp_path: Path):
    clip_ok = _make_clean_strike_clip("CleanJudgeClip", fps=60, hit_t=0.35)
    clip_p = tmp_path / "clean.clip.json"
    clip_p.write_text(json.dumps(clip_ok), encoding="utf-8")

    # 1. Per-phase balance & biomechanics
    pj = PJ.judge_phases(clip_ok, root=ROOT)
    assert set(pj["phases"].keys()) == {"wind_up", "strike", "follow_through"}
    assert pj["pass"] is True

    # Negative test: introduce a huge floor penetration in strike -> MUST fail!
    clip_pen = copy.deepcopy(clip_ok)
    mid = len(clip_pen["times"]) // 2
    clip_pen["joints"]["Torso"]["frames"][mid][5] -= 1.2
    pj_bad = PJ.judge_phases(clip_pen, root=ROOT)
    assert pj_bad["pass"] is False
    assert any("floor penetration" in issue for issue in pj_bad["issues"])

    # 2. Contact timing error vs source window
    t_ok = PJ.check_contact_timing(clip_ok, (0.30, 0.40), tolerance_s=0.05, root=ROOT)
    assert t_ok["pass"] is True
    assert t_ok["error_s"] == 0.0

    t_bad = PJ.check_contact_timing(clip_ok, (0.80, 0.90), tolerance_s=0.05, root=ROOT)
    assert t_bad["pass"] is False
    assert t_bad["error_s"] < -0.3

    # 3. Game-distance camera readability (scales with cam_dist!)
    real_p = _real_clip_path("KatanaHybrid1_Kesa.clip.json", "KatanaMaster1_Kesa.clip.json") or str(clip_p)
    r_near = PJ.check_game_distance_readability(real_p, cam_dist=12.0, root=ROOT)
    r_far = PJ.check_game_distance_readability(real_p, cam_dist=28.0, root=ROOT)
    assert r_near["cam_dist"] == 12.0 and r_far["cam_dist"] == 28.0
    assert r_near["cameras"]["behind"]["silhouette_span_frac"] > r_far["cameras"]["behind"]["silhouette_span_frac"]
    assert "worst_camera" in r_near and "mean_score" in r_near

    # 4. Measured dossier verifier against MediaPipe landmarks (pass + fail cases)
    lm = _synthetic_landmarks(n_frames=45, fps=30.0, yaw_span_deg=75.0)
    lm_p = tmp_path / "ref.landmarks.json"
    lm_p.write_text(json.dumps(lm), encoding="utf-8")

    dossier_ok = {
        "name": "test_measured_slash",
        "phases": [
            {"name": "wind_up", "real_s": [0.0, 0.5]},
            {"name": "strike", "real_s": [0.5, 1.0]},
            {"name": "follow", "real_s": [1.0, 1.4]},
        ],
        "checks": [
            {"id": "torso_turn", "measure": "torso_yaw_range_deg", "range": [50.0, 100.0]},
            {"id": "stance", "measure": "stance_width_m", "range": [0.30, 0.80]},
        ],
    }
    dos_p = tmp_path / "dossier_ok.json"
    dos_p.write_text(json.dumps(dossier_ok), encoding="utf-8")

    dv_ok = PJ.verify_measured_dossier(str(dos_p), str(lm_p))
    assert dv_ok["pass"] is True
    assert dv_ok["phases_checked"] == 3
    assert dv_ok["checks_verified"] == 2

    # Negative dossier test: wrong yaw range -> MUST fail!
    dossier_bad = copy.deepcopy(dossier_ok)
    dossier_bad["checks"][0]["range"] = [120.0, 160.0]
    dv_bad = PJ.verify_measured_dossier(dossier_bad, lm)
    assert dv_bad["pass"] is False
    assert any("torso_yaw_range_deg" in m for m in dv_bad["mismatches"])

    # CLI checks (single-line JSON on stdout)
    rc1, pay1, _ = _run_cli("phase_judge.py", ["phases", str(clip_p)])
    assert rc1 == 0 and pay1["status"] == "pass"

    rc2, pay2, _ = _run_cli("phase_judge.py", ["timing", str(clip_p), "--window", "0.30,0.40"])
    assert rc2 == 0 and pay2["status"] == "pass"

    rc3, pay3, _ = _run_cli("phase_judge.py", ["readability", real_p, "--cam-dist", "18.0"])
    assert pay3["schema"] == 1 and "worst_score" in pay3

    rc4, pay4, _ = _run_cli("phase_judge.py", ["dossier", str(dos_p), "--landmarks", str(lm_p)])
    assert rc4 == 0 and pay4["status"] == "pass"

    rc5, pay5, _ = _run_cli("phase_judge.py", ["all", str(clip_p), "--window", "0.30,0.40", "--cam-dist", "18.0"])
    assert pay5["schema"] == 1 and "phases" in pay5 and "readability" in pay5 and "timing" in pay5


def test_pose_bank_backcompat_and_throw_mixed_fps_and_extra_clis(tmp_path: Path):
    # Legacy pose_bank exports preserved for craft.py / learn_compose.py
    for sym in ("LIB", "BANK", "PICKS", "ARM_END", "yaw_pitch_roll", "end_of", "phases", "describe", "build", "load"):
        assert hasattr(PB, sym)

    # Mixed-FPS coupled_pair throw test (30fps attacker + 45fps victim)
    att30 = _make_clean_strike_clip("ThrowAtt30", fps=30, hit_t=0.35)
    vic45 = _make_clean_strike_clip("ThrowVic45", fps=45, hit_t=0.35)
    res = CP.solve_coupled_pair(
        att30,
        vic45,
        [{"type": "throw", "t_start": 0.25, "t_end": 0.35, "attacker_part": "RightHand", "victim_part": "Torso", "release_impulse": 1.4}],
        spacing=3.6,
        root=ROOT,
    )
    assert abs(res["fps"] - 45.0) < 0.5
    assert res["contacts"][0]["after_mean_dist"] < res["contacts"][0]["before_mean_dist"]
    # Victim should travel backward along world -Z (local +Z when yaw=180) after release
    assert abs(res["victim"]["root"][-1][6] - res["victim"]["root"][0][6]) > 0.5

    # 30fps timing error calculation uses true FPS (not hardcoded 60)
    t30 = PJ.check_contact_timing(att30, (0.45, 0.50), tolerance_s=0.05, root=ROOT)
    assert t30["pass"] is False
    assert abs(t30["fps"] - 30.0) < 0.5
    assert abs(t30["error_frames"] - (t30["error_s"] * 30.0)) < 0.2

    # Extra CLI checks: r6_mannequin_web --from-clip and moveset_builder reel
    p1 = tmp_path / "m1.clip.json"
    p2 = tmp_path / "m2.clip.json"
    p1.write_text(json.dumps(att30), encoding="utf-8")
    p2.write_text(json.dumps(_make_clean_strike_clip("ThrowAtt30_b", fps=30, hit_t=0.33)), encoding="utf-8")

    man_html = tmp_path / "from_clip.html"
    rc_m, pay_m, _ = _run_cli("r6_mannequin_web.py", ["--out", str(man_html), "--from-clip", str(p1)])
    assert rc_m == 0 and pay_m["status"] == "pass" and pay_m["fps"] == 30 and man_html.is_file()

    reel_html = tmp_path / "cli_reel.html"
    reel_json = tmp_path / "cli_reel.json"
    rc_r, pay_r, _ = _run_cli("moveset_builder.py", ["reel", str(p1), str(p2), "--out-html", str(reel_html), "--out-json", str(reel_json)])
    assert rc_r == 0 and pay_r["status"] == "pass" and reel_html.is_file() and reel_json.is_file()

