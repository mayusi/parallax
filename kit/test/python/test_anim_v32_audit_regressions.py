"""Regression tests for v3.2 cold-audit fixes and edge cases discovered during independent review."""
import copy
import json
import os
import shutil
import sys

import numpy as np
import pytest

ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", "..", ".."))
ANIM_DIR = os.path.join(ROOT, "kit", "anim")
if ANIM_DIR not in sys.path:
    sys.path.insert(0, ANIM_DIR)

import anim_gallery as AG  # noqa: E402
import clip as C  # noqa: E402
import export_clip as EX  # noqa: E402
import feel as FL  # noqa: E402
import in_hand as IH  # noqa: E402
import make_orchestrator as MO  # noqa: E402
import proc_blade as PB  # noqa: E402
import proc_dossier as DS  # noqa: E402
import ref_plates as RP  # noqa: E402
import verdict_actions as VA  # noqa: E402
import vlm_critic as VC  # noqa: E402


def _make_sandbox_root(tmp_path):
    """Build a minimal isolated workspace root for live make_orchestrator tests without mutating repo files."""
    sb = tmp_path / "sb"
    for rel in (
        os.path.join("assets", "animations", "dossiers"),
        os.path.join("assets", "animations", "gestures"),
        os.path.join("assets", "animations", "calibration"),
        os.path.join("assets", "rigs"),
        os.path.join("kit", "knowledge"),
        os.path.join("kit", "prompt"),
        os.path.join("kit", "anim"),
    ):
        src = os.path.join(ROOT, rel)
        dst = sb / rel
        if os.path.isdir(src):
            shutil.copytree(src, dst, ignore=shutil.ignore_patterns("__pycache__", "*.pyc"))
    # Remove any inherited rejected_routes.json so tests control rejection memory cleanly
    rej = sb / VA.REJECTED_PATH
    if rej.exists():
        rej.unlink()
    return str(sb)


def test_compile_anim_brief_splits_digits_and_routes_correctly():
    cases = [
        ("Katana2HitKesa", "two hit diagonal kesa slash", "proc_blade", "sword_slash_set", "katana", 2),
        ("Katana2HitKesa", "diagonal kesa slash", "proc_blade", "sword_slash_set", "katana", 2),
        ("GreatswordCombo3", "heavy greatsword 3-hit cleave combo", "proc_blade", "sword_slash_set", "greatsword", 3),
        ("GreatswordCombo3", "heavy greatsword cleave combo", "proc_blade", "sword_slash_set", "greatsword", 3),
        ("DaggerCombo3", "rapid dagger combo", "proc_blade", "sword_slash_set", "dagger", 3),
        ("SpearYoko", "horizontal spear sweep", "proc_blade", "sword_slash_set", "spear", 1),
        ("SwordSlash1_Kesa", "clean overhead katana cut", "proc_blade", "sword_slash_set", "katana", 1),
        ("SwordSlash3_Yoko", "horizontal yoko finishing slash", "proc_blade", "sword_slash_set", "sword", 1),
        ("BoxingJabHook", "quick jab cross hook boxing combo", "auto", "boxing_set", None, 1),
        ("HeroJump", "athletic standing jump", "proc_air", "acro_flips", None, 1),
        ("ParryRiposte", "paired sword parry and riposte", "sync_pair", None, "sword", 1),
    ]
    for name, brief, exp_eng, exp_dos, exp_wep, exp_hits in cases:
        px = MO.compile_anim_brief(name, brief, root=ROOT)
        assert px["suggested_engine"] == exp_eng, f"{name} ({brief}): {px}"
        assert px["suggested_dossier"] == exp_dos, f"{name} ({brief}): {px}"
        assert px["weapon"] == exp_wep, f"{name} ({brief}): {px}"
        assert px["hit_count"] == exp_hits, f"{name} ({brief}): {px}"


def test_verdict_actions_blocks_omitted_footwork_and_intent_in_make_orchestrator(tmp_path):
    sb = _make_sandbox_root(tmp_path)
    rej_path = os.path.join(sb, VA.REJECTED_PATH)

    # Case A: rejection recorded with footwork="planted" & intent="proper" blocks omitted --footwork
    VA.record_rejection(
        "OldSlash", 2, "proc_blade",
        {"footwork": "planted", "intent": "proper", "taste": False},
        "too stiff", path=rej_path,
    )
    rep_a = MO.run_make(
        "RetrySlash", "clean overhead katana cut",
        skip_tools=("block", "dossier"), why="unit test",
        candidates=1, render_sheet=False, root=sb,
    )
    assert rep_a["status"] == "fail"
    auth_a = next(s for s in rep_a["stages"] if s["stage"] == "author")
    va_rec_a = next(r for r in auth_a["ran"] if r.get("command") == "verdict_actions")
    assert va_rec_a["blocked"] is True

    # Case B: rejection recorded with omitted intent ("default") still blocks omitted --intent / --footwork
    os.remove(rej_path)
    VA.record_rejection(
        "OldSlashDefaultIntent", 2, "proc_blade",
        {"footwork": "planted"},
        "stiff default", path=rej_path,
    )
    rep_b = MO.run_make(
        "RetrySlashB", "clean overhead katana cut",
        skip_tools=("block", "dossier"), why="unit test",
        candidates=1, render_sheet=False, root=sb,
    )
    assert rep_b["status"] == "fail"
    auth_b = next(s for s in rep_b["stages"] if s["stage"] == "author")
    assert next(r for r in auth_b["ran"] if r.get("command") == "verdict_actions")["blocked"] is True

    # Case C: rejection for gesture_synth default footwork="passing" blocks GreatswordCombo3 with omitted --footwork
    os.remove(rej_path)
    VA.record_rejection(
        "OldGS", 2, "proc_blade",
        {"footwork": "passing", "intent": "calm", "taste": False},
        "floaty gs", path=rej_path,
    )
    rep_c = MO.run_make(
        "GreatswordCombo3", "heavy greatsword 3-hit cleave combo",
        skip_tools=("block", "dossier"), why="unit test",
        candidates=1, render_sheet=False, root=sb,
    )
    assert rep_c["status"] == "fail"
    auth_c = next(s for s in rep_c["stages"] if s["stage"] == "author")
    assert next(r for r in auth_c["ran"] if r.get("command") == "verdict_actions")["blocked"] is True

    # Case D: explicit --change bypasses the rejection block (verdict_actions exits 0)
    rep_d = MO.run_make(
        "GreatswordCombo3", "heavy greatsword 3-hit cleave combo",
        skip_tools=("block", "dossier", "look", "vision"),
        why="unit test", allow_unsafe_skip=True,
        change="added heavier hip drop and wider cleave plane",
        candidates=1, render_sheet=False, root=sb,
    )
    auth_d = next(s for s in rep_d["stages"] if s["stage"] == "author")
    assert next(r for r in auth_d["ran"] if r.get("command") == "verdict_actions")["blocked"] is False


def test_proc_blade_authoring_does_not_hijack_greatsword_katana2hit_spear_dagger(tmp_path):
    sb = _make_sandbox_root(tmp_path)
    # Verify real authored weapon length & hit count from gesture_synth (not static 4.8 katana / 1-hit kesa)
    specs = [
        ("GreatswordCombo3", "heavy greatsword cleave combo", 6.0, 9.0, 3),
        ("Katana2HitKesa", "diagonal kesa slash", 4.0, 5.5, 2),
        ("SpearYoko", "horizontal spear sweep", 6.0, 9.0, 1),
        ("DaggerCombo3", "rapid dagger combo", 0.8, 2.5, 3),
    ]
    for nm, brief, min_len, max_len, exp_hits in specs:
        MO.run_make(
            nm, brief,
            skip_tools=("block", "dossier", "look", "vision"),
            why="unit test", allow_unsafe_skip=True,
            candidates=1, render_sheet=False, root=sb,
        )
        cp = os.path.join(sb, "build", "animations", f"{nm}.clip.json")
        assert os.path.isfile(cp), f"{nm} clip was not authored"
        clip = json.load(open(cp, encoding="utf-8"))
        assert clip["source"]["approach"] == "parametric_gesture_synth", f"{nm} was hijacked by static gesture!"
        sw_len = float(clip["sword"]["length"])
        assert min_len <= sw_len <= max_len, f"{nm} sword length {sw_len} outside [{min_len}, {max_len}]"
        hit_evs = [e for e in (clip.get("events") or []) if e.get("name") == "Hit"]
        assert len(hit_evs) == exp_hits, f"{nm} expected {exp_hits} Hit events, got {len(hit_evs)}"


def test_proc_blade_combat_polish_remaps_beats_and_preserves_2h_grip_and_seam():
    prev_cwd = os.getcwd()
    try:
        os.chdir(ROOT)
        d = copy.deepcopy(DS.require("sword_slash_set"))
        d["build"]["combat_polish"] = {"weight": "medium"}
        c, _ = PB.build(d, {"time": 0, "weight": 0.2, "space": 0.15, "flow": 0.1}, "SwordSlash3_Yoko", intent="proper")
    finally:
        os.chdir(prev_cwd)

    ih_res, ih_err = IH.gate(c)
    assert ih_err is None and ih_res["worst_studs"] <= 1e-4
    q0 = np.array(c["joints"]["Left Arm"]["frames"][0][:4])
    q1 = np.array(c["joints"]["Left Arm"]["frames"][-1][:4])
    la_seam = float(np.degrees(2.0 * np.arccos(min(1.0, abs(float(np.dot(q0, q1)))))))
    assert la_seam <= 15.0, f"Left Arm seam drift {la_seam:.2f} deg > 15 deg"
    # Verify beats were retimed to match the retimed clip duration
    dur = float(c["times"][-1])
    last_span = list(c["beats"].values())[-1]
    assert abs(last_span[1] - dur) <= 0.02, f"Un-retimed beat span {last_span} vs duration {dur}"


def test_feel_multi_hit_precedence_and_beats_retiming():
    times = [round(i / 60.0, 6) for i in range(90)]
    _, sam = FL.warp(times, [0.30, 0.60], 60, anticipation=1.3, snap=0.5, hitstop=2, recovery=1.4)
    steps_snap2 = [sam[i + 1] - sam[i] for i in range(len(sam) - 1) if 0.52 <= sam[i] < 0.59 and sam[i + 1] > sam[i]]
    avg_speed_snap2 = float(np.mean(steps_snap2)) * 60.0
    assert avg_speed_snap2 > 1.5, f"Hit 2 snap was clobbered by Hit 1 recovery (speed={avg_speed_snap2:.3f})"

    prev_cwd = os.getcwd()
    try:
        os.chdir(ROOT)
        d = DS.require("sword_slash_set")
        c_src, _ = PB.build(d, {"time": 0, "weight": 0.2, "space": 0.15, "flow": 0.1}, "SwordSlash1_Kesa", intent="proper")
    finally:
        os.chdir(prev_cwd)
    rig = C.load_rig("r6", root=ROOT)
    f_clip, _ = FL.apply(
        c_src,
        {"name": "FeelTestClip", "hits": "auto", "anticipation": 1.25, "snap": 0.65, "hitstop": 2, "overshoot": 0.14, "settle": 3, "recovery": 1.12, "lag": {"Head": 1}},
        rig,
    )
    dur = float(f_clip["duration"])
    for b_name, span in f_clip["beats"].items():
        assert 0.0 <= span[0] <= span[1] <= dur + 1e-5, f"Beat {b_name} out of bounds: {span} vs {dur}"
    assert abs(list(f_clip["beats"].values())[-1][1] - dur) <= 1e-4


def test_ref_plates_extract_from_video_sanitizes_and_dedupes_phase_names(tmp_path):
    cv2 = pytest.importorskip("cv2")
    vid = tmp_path / "sample.mp4"
    vw = cv2.VideoWriter(str(vid), cv2.VideoWriter_fourcc(*"mp4v"), 30.0, (64, 64))
    for i in range(8):
        vw.write(np.full((64, 64, 3), i * 25, dtype=np.uint8))
    vw.release()

    dos_dir = tmp_path / "assets" / "animations" / "dossiers"
    dos_dir.mkdir(parents=True)
    (dos_dir / "evil_dos.json").write_text(
        json.dumps({
            "name": "evil_dos",
            "phases": [
                {"name": "../../escaped"},
                {"name": ".."},
                {"name": "../hit"},
                {"name": "hit"},
            ],
        }),
        encoding="utf-8",
    )
    res = RP.extract_from_video(str(vid), "evil_dos", root=str(tmp_path), write_dossier=True)
    ref_dir = os.path.abspath(str(tmp_path / "assets" / "animations" / "references" / "evil_dos"))
    imgs = [r["image"] for r in res["reference_frames"]]
    assert len(set(imgs)) == 4, f"Duplicate sanitized phase filenames collided: {imgs}"
    for rel in imgs:
        abs_p = os.path.abspath(str(tmp_path / rel))
        assert os.path.commonpath([abs_p, ref_dir]) == ref_dir, f"Path traversal escaped ref_dir: {abs_p}"
        assert os.path.isfile(abs_p)


def test_vlm_critic_vision_png_zero_unarmed_fp_even_when_renamed(tmp_path):
    unarmed_v = os.path.join(ROOT, "build", "animations", "IdleEmote.vision.png")
    armed_v = os.path.join(ROOT, "build", "animations", "KatanaMaster1_Kesa.vision.png")
    if not (os.path.isfile(unarmed_v) and os.path.isfile(armed_v)):
        pytest.skip("rendered vision sheets not present")
    r_un = VC.analyze_sheet_pixels(unarmed_v, requires_weapon=True)
    assert r_un["weapon_pixels"] == 0 and r_un["weapon_visible"] is False
    renamed = tmp_path / "renamed_sheet.png"
    shutil.copy2(unarmed_v, renamed)
    r_rn = VC.analyze_sheet_pixels(str(renamed), requires_weapon=True)
    assert r_rn["weapon_pixels"] == 0 and r_rn["weapon_visible"] is False
    r_ar = VC.analyze_sheet_pixels(armed_v, requires_weapon=True)
    assert r_ar["weapon_visible"] is True and r_ar["weapon_pixels"] >= 100


def test_cli_missing_trailing_flag_values_fail_cleanly_without_partial_output(tmp_path, capsys):
    assert AG.main(["--html"]) == 2
    out_ag = json.loads(capsys.readouterr().out.strip())
    assert out_ag["status"] == "fail"

    sample_clip = os.path.join(ROOT, "build", "animations", "IdleEmote.clip.json")
    if not os.path.isfile(sample_clip):
        pytest.skip("IdleEmote.clip.json not present")
    out_glb = tmp_path / "should_not_exist.glb"
    assert EX.main([sample_clip, "--studio-bundle"], root=ROOT) == 2
    out_sb = json.loads(capsys.readouterr().out.strip())
    assert out_sb["status"] == "fail"

    assert EX.main([sample_clip, str(out_glb), "--rbxmx"], root=ROOT) == 2
    out_rx = json.loads(capsys.readouterr().out.strip())
    assert out_rx["status"] == "fail"
    assert not out_glb.exists(), "export_clip wrote partial .glb before validating missing --rbxmx value"
