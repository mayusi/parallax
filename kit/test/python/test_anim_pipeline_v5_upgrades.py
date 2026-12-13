"""Comprehensive unit & contract tests for all 10 Parallax R6 animation pipeline upgrades."""

from __future__ import annotations

import copy
import json
import math
import os
import sys
import xml.etree.ElementTree as ET
from pathlib import Path

import numpy as np
import pytest
from PIL import Image, ImageDraw

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.abspath(os.path.join(HERE, "..", "..", ".."))
ANIM_DIR = os.path.join(ROOT, "kit", "anim")
if ANIM_DIR not in sys.path:
    sys.path.insert(0, ANIM_DIR)

import anim_gallery as AG  # noqa: E402
import anim_vision as AV  # noqa: E402
import clip as C  # noqa: E402
import export_clip as EC  # noqa: E402
import gesture_synth as GS  # noqa: E402
import loco_pack as LP  # noqa: E402
import make_orchestrator as MO  # noqa: E402
import moveset as MS  # noqa: E402
import pipeline_guard as PG  # noqa: E402
import proc_air as PA  # noqa: E402
import proc_blade as PB  # noqa: E402
import ref_plates as RP  # noqa: E402
import structural_contracts as SC  # noqa: E402
import verdict_actions as VA  # noqa: E402
import vlm_critic as VC  # noqa: E402


def _make_static_r6_clip(name: str = "StaticMannequin", n: int = 36, fps: int = 60) -> dict:
    times = [round(i / float(fps), 6) for i in range(n)]
    rest = [0.0, 0.0, 0.0, 1.0, 0.0, 0.0, 0.0]
    joints = {j: {"frames": [list(rest) for _ in times]} for j in ("Torso", "Head", "Right Arm", "Left Arm", "Right Leg", "Left Leg")}
    return {
        "schema": 1,
        "name": name,
        "rig": "R6",
        "fps": fps,
        "duration": times[-1],
        "loop": False,
        "priority": "Action",
        "times": times,
        "events": [],
        "joints": joints,
        "source": {"kind": "unit_test"},
    }


def _build_synth_weapon_clip(name: str, brief: str, out_path: Path) -> tuple[dict, dict]:
    spec = GS.spec_from_brief(brief, name=name)
    gest = GS.compile_gesture(spec)
    dos = GS.dossier_stub_for_weapon(gest["weapon_profile"], name=name)
    prev_cwd = os.getcwd()
    try:
        os.chdir(ROOT)
        cl, _ = PB.build(dos, {"time": 0.1, "weight": 0.2, "space": 0.15, "flow": 0.1}, name, gesture_override=gest)
    finally:
        os.chdir(prev_cwd)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_text(json.dumps(cl, indent=1), encoding="utf-8")
    return cl, gest


# ------------------------------------------------------------------ Upgrade 1: PromptX Compiler
def test_upgrade1_promptx_compiles_brief_and_logs_in_make_ledger(tmp_path: Path) -> None:
    px = MO.compile_anim_brief(
        "HeavyGreatsword3",
        "aggressive 3-hit greatsword combo slash with forward lunge, no floaty weight",
        root=ROOT,
    )
    assert px["packet"]["compiled"] is True
    assert px["intent"] == "aggressive"
    assert px["footwork"] == "lunge"
    assert px["hit_count"] == 3
    assert px["weapon"] == "greatsword"
    assert px["suggested_engine"] == "proc_blade"
    assert "intent=aggressive" in px["enriched_prompt"]
    assert "3-hit combo" in px["enriched_prompt"]
    assert len(px["matched_lexicon"]) >= 1

    out_rec = tmp_path / "HeavyGreatsword3.make.json"
    rep = MO.run_make(
        "HeavyGreatsword3",
        "aggressive 3-hit greatsword combo slash with forward lunge",
        dry_run=True,
        out_path=str(out_rec),
        root=ROOT,
    )
    assert rep["status"] == "pass"
    saved = json.loads(out_rec.read_text(encoding="utf-8"))
    assert "promptx" in saved
    assert saved["promptx"]["weapon"] == "greatsword"
    assert saved["promptx"]["hit_count"] == 3


# ------------------------------------------------------------------ Upgrade 2: All 5 Golden Procedural Engines
def test_upgrade2_golden_procedural_engines_wired_in_make_orchestrator(tmp_path: Path) -> None:
    # Verify all 5 new engines are accepted by run_make
    for eng in ("proc_kick", "proc_react", "proc_air", "proc_strike", "sync_pair"):
        rec_p = tmp_path / f"dry_{eng}.json"
        r = MO.run_make(f"Dry_{eng}", f"test {eng}", engine=eng, dry_run=True, out_path=str(rec_p), root=ROOT)
        assert r["status"] == "pass"

    # Live execution of all 5 proc_air kinds — every one must pass C.metrics cleanly
    rig_r6 = C.load_rig("R6", root=ROOT)
    for ak in ("backflip", "frontflip", "jump", "fall", "land"):
        ac = PA.build_air(ak, name=f"UnitAir_{ak}")
        assert ac["source"]["kind"] == "proc_air"
        assert C.metrics(ac, rig_r6)["problems"] == [], f"proc_air {ak} metrics failed"
    assert any(e["name"] == "Apex" for e in PA.build_air("backflip", name="UnitBackFlip")["events"])

    # Live end-to-end auto-routing & execution of ALL 5 golden procedural engines through make_orchestrator
    live_cases = [
        ("TestPipe_KickAuto", "explosive roundhouse kick to head", "roundhouse_kick", "combat", "auto", "proc_kick"),
        ("TestPipe_ReactAuto", "head hook hit reaction stagger", "head_hook_reaction", "reaction", "auto", "proc_react"),
        ("TestPipe_StrikeAuto", "katana kesa diagonal slash", "katana_kesa", "combat", "auto", "proc_strike"),
        ("TestPipe_AirBackflip", "athletic standing backflip", None, "acrobatic", "auto", "proc_air"),
        ("TestPipe_SyncRiposte", "sword parry riposte paired move", None, "combat", "auto", "sync_pair"),
    ]
    for nm, brief, dos, cat, eng, exp_eng in live_cases:
        skips = ["block", "look"] if dos else ["dossier", "block", "sheet", "look", "picks"]
        try:
            rep = MO.run_make(
                nm,
                brief,
                dossier=dos,
                category=cat,
                engine=eng,
                candidates=1,
                polish_rounds=0,
                skip_tools=skips,
                why=f"unit test {exp_eng} live wiring",
                out_path=str(tmp_path / f"{nm}.make.json"),
                root=ROOT,
            )
            assert rep["status"] == "pass", f"{nm} failed: {rep}"
            assert rep["provenance"] is not None
            assert rep["provenance"]["engine"] == exp_eng, f"{nm} routed to {rep['provenance']['engine']} != {exp_eng}"
            assert exp_eng in rep["provenance"]["tools_executed"]
            if exp_eng == "sync_pair":
                assert (Path(ROOT) / "build" / "animations" / f"{nm}.pair.json").is_file()
                assert (Path(ROOT) / "build" / "animations" / f"{nm}.victim.clip.json").is_file()
        finally:
            import shutil as _shutil

            for nm_ext in (
                f"{nm}.clip.json",
                f"{nm}.pair.json",
                f"{nm}.attacker.clip.json",
                f"{nm}.victim.clip.json",
                f"{nm}.vision.png",
                f"{nm}.vision.json",
                f"{nm}.metrics.json",
            ):
                p = Path(ROOT) / "build" / "animations" / nm_ext
                if p.is_file():
                    p.unlink()
            sh_dir = Path(ROOT) / "build" / "animations" / f"{nm}.sheet"
            if sh_dir.is_dir():
                _shutil.rmtree(sh_dir, ignore_errors=True)
            for ext in (".glb", ".rbxmx", ".markers.json"):
                p = Path(ROOT) / "build" / "animations" / "export" / f"{nm}{ext}"
                if p.is_file():
                    p.unlink()


# ------------------------------------------------------------------ Upgrade 3 + 10a: Gesture Synth & Lead-In Ease
def test_upgrade3_and_10a_gesture_synth_unlimited_weapons_and_lead_in_ease(tmp_path: Path) -> None:
    rig = C.load_rig("R6", root=ROOT)
    test_cases = [
        ("U3_Dagger1H", "fast one-handed dagger reverse slash", False, 1),
        ("U3_Katana2H", "two-handed katana diagonal kesa slash", True, 1),
        ("U3_SpearThrust", "two-handed spear forward lunge thrust", True, 1),
        ("U3_Combo3", "3-hit katana combo slash kesa then gyaku then yoko", True, 3),
    ]
    for name, brief, exp_2h, exp_hits in test_cases:
        out_p = tmp_path / f"{name}.clip.json"
        cl, gest = _build_synth_weapon_clip(name, brief, out_p)
        assert gest["two_hand"] is exp_2h
        assert cl["source"].get("lead_in_frames") == 2

        # Zero metrics problems & zero F0_VELOCITY_SPIKE (Upgrade 10a)
        m = C.metrics(cl, rig)
        assert m["problems"] == [], f"{name} metrics problems: {m['problems']}"
        av = AV.score_clip(cl, rig=rig, category="combat", root=ROOT)
        assert not any(f.startswith("F0_VELOCITY_SPIKE") for f in av["flags"]), f"{name} had F0 spike: {av['flags']}"

        # Hard structural contracts + r6_vocab liveness pass
        sc = SC.evaluate_contracts(str(out_p), brief=brief, category="combat", root=ROOT)
        assert sc["pass"] is True, f"{name} contracts failed: {sc['failures']}"
        assert sc["checks"]["in_hand"]["status"] == "pass"
        assert sc["checks"]["blade_body_max"] <= 0.25
        assert sc["checks"]["r6_vocab"]["pass"] is True
        if exp_hits >= 2:
            assert sc["checks"]["detected_peaks"]["peaks"] >= exp_hits
        evs = cl.get("events") or []
        hit_evs = [e for e in evs if e.get("name") == "Hit"]
        assert len(hit_evs) == exp_hits, f"{name} expected {exp_hits} Hit events, got {hit_evs}"
        assert all(e.get("by") == "Blade" for e in hit_evs), hit_evs
        assert len([e for e in evs if e.get("name") == "Swing"]) == exp_hits
        assert len([e for e in evs if e.get("name") == "ActiveStart"]) == exp_hits
        assert len([e for e in evs if e.get("name") == "ActiveEnd"]) == exp_hits
        ev_times = [float(e["t"]) for e in evs]
        assert ev_times == sorted(ev_times), f"{name} events not sorted chronologically: {evs}"


# ------------------------------------------------------------------ Upgrade 4: Locomotion State-Machine Anchoring
def test_upgrade4_loco_pack_60fps_state_machine_seams_under_8_deg(tmp_path: Path) -> None:
    out_dir = tmp_path / "r6_loco_anchored"
    manifest = LP.build_loco_pack(
        str(out_dir),
        rig="R6",
        backend="analytic",
        r6_backend="cpu",
        root=ROOT,
        max_seam_deg=8.0,
    )
    assert manifest["status"] == "pass", f"R6 loco pack problems: {manifest['problems']}"
    assert manifest["seam_pass"] is True
    assert manifest["seams"]["worst_seam_deg"] <= 8.0
    assert len(manifest["seams"]["edges"]) >= 12
    for cname, info in manifest["clips"].items():
        assert info["fps"] == 60, f"{cname} expected 60fps, got {info['fps']}"

    # Verify sprint preset also generates cleanly at 60fps
    sp = LP.generate_loco_clip("sprint", rig="R6", backend="analytic", r6_backend="cpu", root=ROOT)
    assert int(round(C.clip_fps(sp))) == 60

    # Adversarial edge case: tamper start[-1] Torso by 45 deg -> verify_loco_seams MUST fail
    start_c = C.load_clip(manifest["clips"]["start"]["file"])
    run_c = C.load_clip(manifest["clips"]["run"]["file"])
    bad_start = copy.deepcopy(start_c)
    bad_start["joints"]["Torso"]["frames"][-1][:4] = list(C.mat_quat(C.euler_mat((0.0, 45.0, 0.0))))
    bad_seam = LP.verify_loco_seams({"start": bad_start, "run": run_c}, max_seam_deg=8.0)
    assert bad_seam["pass"] is False
    assert bad_seam["worst_seam_deg"] > 30.0


# ------------------------------------------------------------------ Upgrade 5: Moveset Continuity Gate
def test_upgrade5_moveset_continuity_gate_pass_fail_and_sheet(tmp_path: Path) -> None:
    c1_p = tmp_path / "Sword1H_Kesa.clip.json"
    c2_p = tmp_path / "Sword1H_Yoko.clip.json"
    _build_synth_weapon_clip("Sword1H_Kesa", "one-handed sword diagonal kesa slash", c1_p)
    _build_synth_weapon_clip("Sword1H_Yoko", "one-handed sword horizontal yoko slash", c2_p)

    sheet_out = tmp_path / "SwordSet.moveset.png"
    ok_rep = MS.validate_clip_moveset(
        "SwordSet",
        {"Sword1H_Kesa": str(c1_p), "Sword1H_Yoko": str(c2_p)},
        chains=[["Sword1H_Kesa", "Sword1H_Yoko"]],
        out_sheet=str(sheet_out),
        max_seam_deg=15.0,
        root=ROOT,
    )
    assert ok_rep["pass"] is True, ok_rep["failures"]
    assert ok_rep["worst_seam_deg"] <= 15.0
    assert sheet_out.is_file() and sheet_out.stat().st_size > 2048

    # End-to-end through make_orchestrator --moveset
    ms_cfg = tmp_path / "sword_moveset.json"
    ms_cfg.write_text(
        json.dumps(
            {
                "name": "SwordSet",
                "clips": {"Sword1H_Kesa": str(c1_p), "Sword1H_Yoko": str(c2_p)},
                "chains": [["Sword1H_Kesa", "Sword1H_Yoko"]],
                "max_seam_deg": 15.0,
            }
        ),
        encoding="utf-8",
    )
    make_ms = MO.run_make(
        "Sword1H_Yoko",
        "one-handed sword horizontal yoko slash",
        clip_path=str(c2_p),
        moveset_spec=str(ms_cfg),
        skip_tools=["dossier", "block", "sheet", "look", "picks"],
        why="test moveset gate in make_orchestrator",
        polish_rounds=0,
        out_path=str(tmp_path / "ms_ok.make.json"),
        root=ROOT,
    )
    assert make_ms["status"] == "pass", make_ms
    assert make_ms["provenance"]["moveset"]["pass"] is True

    # 2H katana cuts (kesa -> gyaku -> yoko -> spin) unwind axial roll cleanly & chain <= 15 deg
    k2h_paths = {}
    for cut in ("kesa", "gyaku", "yoko", "spin"):
        kp = tmp_path / f"Katana2H_{cut}.clip.json"
        spec = {"name": f"Katana2H_{cut}", "weapon": "katana", "cuts": [cut], "footwork": "lunge"}
        g2 = GS.compile_gesture(spec)
        d2 = GS.dossier_stub_for_weapon(g2["weapon_profile"], name=f"Katana2H_{cut}")
        prev_cwd = os.getcwd()
        try:
            os.chdir(ROOT)
            c2, _ = PB.build(d2, {"time": 0.0, "weight": 0.2, "space": 0.15, "flow": 0.1}, f"Katana2H_{cut}", intent="proper", gesture_override=g2)
        finally:
            os.chdir(prev_cwd)
        assert C.metrics(c2, C.load_rig("R6", root=ROOT))["problems"] == []
        kp.write_text(json.dumps(c2, indent=1), encoding="utf-8")
        k2h_paths[f"Katana2H_{cut}"] = str(kp)
    ok_2h = SC.evaluate_moveset_continuity(
        k2h_paths,
        chains=[["Katana2H_kesa", "Katana2H_gyaku", "Katana2H_yoko", "Katana2H_spin"]],
        max_seam_deg=15.0,
        root=ROOT,
    )
    assert ok_2h["pass"] is True, ok_2h["failures"]
    assert ok_2h["worst_seam_deg"] <= 5.0

    # Adversarial seam pop: rotate Sword1H_Yoko frame 0 Torso by 55 deg -> MUST fail > 15 deg
    cl2_bad = C.load_clip(str(c2_p))
    cl2_bad["joints"]["Torso"]["frames"][0][:4] = list(C.mat_quat(C.euler_mat((0.0, 55.0, 0.0))))
    bad_p = tmp_path / "Sword1H_Bad.clip.json"
    bad_p.write_text(json.dumps(cl2_bad, indent=1), encoding="utf-8")
    bad_rep = SC.evaluate_moveset_continuity(
        {"Sword1H_Kesa": str(c1_p), "Sword1H_Bad": str(bad_p)},
        chains=[["Sword1H_Kesa", "Sword1H_Bad"]],
        max_seam_deg=15.0,
        root=ROOT,
    )
    assert bad_rep["pass"] is False
    assert any("MOVESET_SEAM_POP" in f for f in bad_rep["failures"])


# ------------------------------------------------------------------ Upgrade 6: Pixel CV Critic + R6 Liveness
def test_upgrade6_pixel_aware_vlm_critic_and_r6_vocab_liveness(tmp_path: Path) -> None:
    # 1. Clean R6 figure with visible metallic blade -> PASS
    clean_p = tmp_path / "clean_armed.png"
    im = Image.new("RGB", (360, 360), (48, 50, 56))
    dr = ImageDraw.Draw(im)
    dr.rectangle([160, 120, 200, 210], fill=(38, 124, 196))  # torso
    dr.rectangle([165, 85, 195, 118], fill=(242, 206, 62))   # head
    dr.rectangle([138, 125, 158, 200], fill=(242, 206, 62))  # left arm
    dr.rectangle([202, 125, 222, 195], fill=(242, 206, 62))  # right arm
    dr.rectangle([160, 212, 178, 295], fill=(164, 198, 72))  # legs
    dr.rectangle([182, 212, 200, 295], fill=(164, 198, 72))
    dr.line([(215, 175), (305, 85)], fill=(225, 228, 234), width=8)  # visible steel blade
    im.save(clean_p)
    r_ok = VC.analyze_sheet_pixels(str(clean_p), requires_weapon=True, category="combat")
    assert r_ok["pass"] is True, r_ok["defects"]
    assert r_ok["weapon_visible"] is True

    # 2. Unarmed R6 figure tested with requires_weapon=True -> MUST fail PIXEL_NO_VISIBLE_WEAPON
    no_w_p = tmp_path / "unarmed.png"
    im_nw = Image.new("RGB", (360, 360), (48, 50, 56))
    dr_nw = ImageDraw.Draw(im_nw)
    dr_nw.rectangle([160, 120, 200, 210], fill=(38, 124, 196))
    dr_nw.rectangle([138, 125, 158, 200], fill=(242, 206, 62))
    dr_nw.rectangle([202, 125, 222, 195], fill=(242, 206, 62))
    dr_nw.rectangle([160, 212, 200, 295], fill=(164, 198, 72))
    im_nw.save(no_w_p)
    r_nw = VC.analyze_sheet_pixels(str(no_w_p), requires_weapon=True, category="combat")
    assert r_nw["pass"] is False
    assert any("PIXEL_NO_VISIBLE_WEAPON" in d for d in r_nw["defects"])

    # 2b. Unarmed R6 figure with bright white caption text (like review_strip.png) MUST STILL fail PIXEL_NO_VISIBLE_WEAPON
    no_w_txt = tmp_path / "unarmed_with_text.png"
    im_nt = Image.new("RGB", (360, 360), (63, 66, 71))
    dr_nt = ImageDraw.Draw(im_nt)
    dr_nt.rectangle([0, 0, 360, 26], fill=(22, 24, 28))
    dr_nt.text((10, 6), "FRONT f=00 SIDE f=12", fill=(235, 238, 244))
    dr_nt.rectangle([0, 120, 360, 146], fill=(22, 24, 28))
    dr_nt.text((10, 126), "REAR 3/4 f=24", fill=(235, 238, 244))
    dr_nt.rectangle([160, 160, 200, 240], fill=(38, 124, 196))
    dr_nt.rectangle([138, 165, 158, 235], fill=(242, 206, 62))
    dr_nt.rectangle([202, 165, 222, 235], fill=(242, 206, 62))
    dr_nt.rectangle([160, 242, 200, 315], fill=(164, 198, 72))
    im_nt.save(no_w_txt)
    r_nt = VC.analyze_sheet_pixels(str(no_w_txt), requires_weapon=True, category="combat")
    assert r_nt["pass"] is False
    assert any("PIXEL_NO_VISIBLE_WEAPON" in d for d in r_nt["defects"])

    # 3. Edge-cropped figure -> MUST fail PIXEL_EDGE_CROP
    crop_p = tmp_path / "cropped.png"
    im_cr = Image.new("RGB", (320, 320), (48, 50, 56))
    ImageDraw.Draw(im_cr).rectangle([0, 40, 70, 280], fill=(38, 124, 196))
    im_cr.save(crop_p)
    r_cr = VC.analyze_sheet_pixels(str(crop_p), requires_weapon=False, category="combat")
    assert r_cr["pass"] is False
    assert any("PIXEL_EDGE_CROP" in d for d in r_cr["defects"])

    # 4. Wide starfish arm splay -> MUST fail PIXEL_ARM_SPLAY_WIDE
    splay_p = tmp_path / "splay.png"
    im_sp = Image.new("RGB", (360, 320), (48, 50, 56))
    dr_sp = ImageDraw.Draw(im_sp)
    dr_sp.rectangle([162, 110, 198, 205], fill=(38, 124, 196))
    dr_sp.rectangle([30, 118, 162, 138], fill=(242, 206, 62))
    dr_sp.rectangle([198, 118, 330, 138], fill=(242, 206, 62))
    im_sp.save(splay_p)
    r_sp = VC.analyze_sheet_pixels(str(splay_p), requires_weapon=False, category="combat")
    assert r_sp["pass"] is False
    assert any("PIXEL_ARM_SPLAY_WIDE" in d for d in r_sp["defects"])

    # 5. R6 liveness floor blocks dead static mannequin clip
    static_c = _make_static_r6_clip()
    lv = SC.evaluate_r6_liveness(static_c, category="combat", root=ROOT)
    assert lv["pass"] is False
    assert any("R6_VOCAB_STATIC_CLIP" in f for f in lv["failures"])


# ------------------------------------------------------------------ Upgrade 7: Verdict Actions + Gated Feel Pass
def test_upgrade7_rejection_memory_blocks_repeat_and_feel_pass_is_gated(tmp_path: Path) -> None:
    # Isolated fake root with routes.json + rejected_routes.json
    fake_root = tmp_path / "repo"
    (fake_root / "kit" / "knowledge").mkdir(parents=True)
    (fake_root / "assets" / "animations" / "calibration").mkdir(parents=True)
    # Copy routes.json into fake root
    routes_src = Path(ROOT) / "kit" / "knowledge" / "routes.json"
    (fake_root / "kit" / "knowledge" / "routes.json").write_text(routes_src.read_text(encoding="utf-8"), encoding="utf-8")

    VA.record_rejection(
        "OldBadSlash",
        2.0,
        route="proc_blade",
        settings={"footwork": "lunge", "intent": "aggressive", "taste": False},
        words="felt robotic",
        path=str(fake_root / VA.REJECTED_PATH),
    )

    # Repeating identical rejected route+settings without --change MUST fail before authoring
    blocked = MO.run_make(
        "RepeatSlash",
        "aggressive katana slash with forward lunge",
        engine="proc_blade",
        intent="aggressive",
        footwork="lunge",
        skip_tools=["dossier", "block", "sheet", "look", "picks"],
        why="test rejection memory",
        out_path=str(tmp_path / "blocked.make.json"),
        root=str(fake_root),
    )
    assert blocked["status"] == "fail"
    auth_st = next(s for s in blocked["stages"] if s["stage"] == "author")
    assert any(r.get("command") == "verdict_actions" and r.get("blocked") is True for r in auth_st["ran"])

    # Contract-gated `--feel` pass on a real clip through run_make
    cl_path = tmp_path / "FeelClip.clip.json"
    _build_synth_weapon_clip("FeelClip", "two-handed katana diagonal kesa slash", cl_path)
    rep_feel = MO.run_make(
        "FeelClip",
        "two-handed katana diagonal kesa slash",
        clip_path=str(cl_path),
        apply_feel=True,
        skip_tools=["dossier", "block", "sheet", "look", "picks"],
        why="test contract-gated feel pass",
        polish_rounds=0,
        out_path=str(tmp_path / "feel.make.json"),
        root=ROOT,
    )
    assert rep_feel["status"] == "pass"
    assert rep_feel["provenance"] is not None
    assert "feel" in rep_feel["provenance"]
    assert rep_feel["provenance"]["feel"]["kept"] is True, rep_feel["provenance"]["feel"]
    assert rep_feel["provenance"]["feel"]["validate_r6_ok"] is True
    assert "feel" in rep_feel["provenance"]["tools_executed"]


# ------------------------------------------------------------------ Upgrade 8 & 10b: Studio Export + Strict Guard
def test_upgrade8_and_10b_studio_export_rbxmx_markers_and_tightened_guard(tmp_path: Path) -> None:
    cl_path = tmp_path / "ExportSlash.clip.json"
    _build_synth_weapon_clip("ExportSlash", "two-handed katana diagonal kesa slash", cl_path)
    make_path = tmp_path / "ExportSlash.make.json"

    rep = MO.run_make(
        "ExportSlash",
        "two-handed katana diagonal kesa slash",
        clip_path=str(cl_path),
        skip_tools=["dossier", "block", "sheet", "look", "picks"],
        why="test studio export + guard",
        polish_rounds=0,
        out_path=str(make_path),
        root=ROOT,
    )
    assert rep["status"] == "pass", rep
    exp = rep["provenance"]["export"]
    assert exp["pass"] is True
    assert Path(exp["glb"]).is_file()
    assert Path(exp["glb"]).read_bytes()[:4] == b"glTF"
    assert Path(exp["rbxmx"]).is_file()
    assert Path(exp["markers_json"]).is_file()

    # Verify .rbxmx XML structure contains KeyframeSequence + KeyframeMarker nodes
    tree = ET.parse(exp["rbxmx"])
    classes = [el.attrib.get("class") for el in tree.getroot().iter("Item")]
    assert "KeyframeSequence" in classes
    assert "Keyframe" in classes
    assert "KeyframeMarker" in classes
    assert "Pose" in classes

    mk_doc = json.loads(Path(exp["markers_json"]).read_text(encoding="utf-8"))
    assert mk_doc["validation"]["pass"] is True
    assert mk_doc["validation"]["monotonic"] is True
    mk_names = [m["name"] for m in mk_doc["markers"]]
    assert {"Swing", "ActiveStart", "Hit"}.issubset(set(mk_names))

    # Non-monotonic marker edge case MUST fail validation
    bad_mv = EC.validate_event_markers(
        [{"name": "Hit", "t": 0.40}, {"name": "Swing", "t": 0.20}],
        duration=0.80,
        category="combat",
    )
    assert bad_mv["pass"] is False
    assert bad_mv["monotonic"] is False

    # Round-trip .rbxmx Motor6D.Transform CFrames against frame_contract.ENGINE_POSES + Lune kfs_dump
    import shutil
    import subprocess
    import frame_contract as FC  # noqa: PLC0415
    import kfs_import as KFS  # noqa: PLC0415

    rig_r6 = C.load_rig("R6", root=ROOT)
    cal = FC.calibration()
    cal["events"] = [{"name": "Swing", "t": 0.033333}, {"name": "Hit", "t": 0.1}]
    cal_rbx = tmp_path / "cal_roundtrip.rbxmx"
    cal_mks = EC.normalize_event_markers(cal, rig_r6, category="combat")
    EC.write_rbxmx(cal, rig_r6, str(cal_rbx), markers=cal_mks)
    # Direct matrix verification against canonical ENGINE_POSES
    for (pose_i, part_nm), want_cf in FC.ENGINE_POSES.items():
        M_got = EC._pose_transform_matrix(FC.POSES[pose_i][part_nm], rig_r6, part_nm)
        got_cf = [M_got[0, 3], M_got[1, 3], M_got[2, 3], *M_got[:3, :3].flatten()]
        assert np.allclose(got_cf, want_cf, atol=1e-4), (pose_i, part_nm, got_cf, want_cf)
    if shutil.which("lune"):
        dump_json = tmp_path / "cal_dump.json"
        r_lune = subprocess.run(
            ["lune", "run", os.path.join(ROOT, "kit", "anim", "kfs_dump.luau"), str(cal_rbx), str(dump_json)],
            capture_output=True,
            text=True,
        )
        assert r_lune.returncode == 0, r_lune.stderr
        dump_obj = json.loads(dump_json.read_text(encoding="utf-8"))
        for (pose_i, part_nm), want_cf in FC.ENGINE_POSES.items():
            assert np.allclose(dump_obj["keyframes"][pose_i]["poses"][part_nm]["cf"], want_cf, atol=1e-4)
        rt_clip, _ = KFS.convert(dump_obj, {"name": "CalRT", "fps": 30, "loop": False}, rig_r6)
        assert FC.check(FC.python_route(rt_clip)) == []

    # Pipeline guard passes on intact export bundle
    g_ok = PG.check_provenance("ExportSlash", clip_path=str(cl_path), make_path=str(make_path), root=ROOT)
    assert g_ok["status"] == "pass", g_ok["failures"]

    # Tamper exported .markers.json with non-monotonic markers -> pipeline_guard MUST catch SHA-256 + live marker fail
    mk_orig = Path(exp["markers_json"]).read_text(encoding="utf-8")
    forged_mk = json.loads(mk_orig)
    forged_mk["markers"] = [{"name": "Hit", "t": 0.40}, {"name": "Swing", "t": 0.10}]
    Path(exp["markers_json"]).write_text(json.dumps(forged_mk, indent=1), encoding="utf-8")
    g_mk_bad = PG.check_provenance("ExportSlash", clip_path=str(cl_path), make_path=str(make_path), root=ROOT)
    assert g_mk_bad["status"] == "fail"
    assert any("markers.json SHA-256 mismatch" in f for f in g_mk_bad["failures"])
    assert any("live re-validation failed" in f for f in g_mk_bad["failures"])
    Path(exp["markers_json"]).write_text(mk_orig, encoding="utf-8")

    # Tamper exported .glb -> pipeline_guard MUST catch SHA-256 mismatch
    Path(exp["glb"]).write_bytes(b"glTF_corrupted_bytes_1234567890")
    g_bad = PG.check_provenance("ExportSlash", clip_path=str(cl_path), make_path=str(make_path), root=ROOT)
    assert g_bad["status"] == "fail"
    assert any("SHA-256 mismatch" in f for f in g_bad["failures"])


# ------------------------------------------------------------------ Upgrade 9: Dual-View Plates & Video Extractor
def test_upgrade9_dual_view_ref_plates_and_video_landmarks_extractor(tmp_path: Path) -> None:
    # 1. Dual-view plate dimensions (1024x512 = Side Profile + Player Rear 3/4)
    plate_p = tmp_path / "dual_plate.png"
    RP._draw_plate(
        str(plate_p),
        "sword_slash_set",
        {"name": "contact", "game_s": [0.28, 0.36], "source": "measured"},
        RP.SCHEMATICS["sword_slash_set"]["contact"],
        dual_view=True,
    )
    assert plate_p.is_file()
    with Image.open(plate_p) as im:
        assert im.size == (1024, 512)

    # 2. Extract phase timings & reference plates from MediaPipe landmarks JSON via footage_measure
    fps = 30.0
    n = 36
    frames = []
    for i in range(n):
        u = i / float(n - 1)
        pts = [[0.0, 0.0, 0.0] for _ in range(33)]
        pts[0] = [0.0, 1.65, 0.0]    # nose
        pts[11] = [-0.20, 1.40, 0.0]
        pts[12] = [0.20, 1.40, 0.0]
        pts[15] = [-0.25, 1.45, -0.2]
        pts[16] = [0.30, 1.15, 0.1]
        pts[23] = [-0.12, 0.95, 0.0]
        pts[24] = [0.12, 0.95, 0.0]
        pts[27] = [-0.15, 0.05, 0.0]
        # Right ankle lifts into kick arc
        lift = 0.85 * math.sin(math.pi * u) if 0.15 <= u <= 0.85 else 0.0
        reach = 0.75 * math.sin(math.pi * u) if 0.15 <= u <= 0.85 else 0.0
        pts[28] = [0.15 + reach, 0.05 + lift, -0.2 * reach]
        pts[29] = [-0.15, 0.0, 0.08]
        pts[31] = [-0.15, 0.0, -0.10]
        pts[30] = [0.15, 0.0, 0.08]
        pts[32] = [0.15, 0.0, -0.10]
        frames.append(pts)
    lm_file = tmp_path / "kick_footage.json"
    lm_file.write_text(json.dumps({"fps": fps, "frames": frames}), encoding="utf-8")

    ext_dir = tmp_path / "refs"
    res = RP.extract_from_video(str(lm_file), "roundhouse_kick", root=ROOT, out_dir=str(ext_dir), write_dossier=False)
    assert res["status"] == "pass"
    assert res["plates"] == 4
    assert "peak_s" in res["measured"] and "extend_s" in res["measured"]
    assert (ext_dir / "contact.png").is_file()

    # 3. Real .mp4 extraction via cv2 (or ffmpeg fallback)
    try:
        import cv2  # noqa: PLC0415

        mp4_p = tmp_path / "sample_slash.mp4"
        vw = cv2.VideoWriter(str(mp4_p), cv2.VideoWriter_fourcc(*"mp4v"), 30.0, (160, 120))
        for fi in range(18):
            frm = np.full((120, 160, 3), 25, dtype=np.uint8)
            cv2.rectangle(frm, (20 + fi * 5, 35), (40 + fi * 5, 85), (200, 180, 60), -1)
            if fi == 9:
                cv2.rectangle(frm, (10, 10), (150, 110), (240, 240, 240), -1)
            vw.write(frm)
        vw.release()
        mp4_dir = tmp_path / "mp4_refs"
        mp4_res = RP.extract_from_video(str(mp4_p), "sword_slash_set", root=ROOT, out_dir=str(mp4_dir), write_dossier=False)
        assert mp4_res["status"] == "pass"
        assert mp4_res["plates"] >= 4
        assert mp4_res["measured"]["peak_motion_frame"] in (9, 10)
        assert (mp4_dir / "contact.png").is_file()
    except ImportError:
        pass


# ------------------------------------------------------------------ Upgrade 10c: Single-Page Pipeline Review Gallery
def test_upgrade10c_anim_gallery_single_page_html_review_board(tmp_path: Path) -> None:
    v_dir = tmp_path / ".verify" / "make"
    b_dir = tmp_path / "build" / "animations"
    v_dir.mkdir(parents=True)
    b_dir.mkdir(parents=True)

    # Write dummy GIF + Pose Sheet + Make Ledger
    gif_p = b_dir / "HeroSlash.review.gif"
    f1 = Image.new("RGB", (64, 64), (30, 40, 50))
    f2 = Image.new("RGB", (64, 64), (40, 50, 60))
    f1.save(gif_p, save_all=True, append_images=[f2], duration=100, loop=0)
    ps_dir = b_dir / "HeroSlash.sheet"
    ps_dir.mkdir()
    ps_p = ps_dir / "pose_sheet.png"
    f1.save(ps_p)

    ledger = {
        "schema": 1,
        "piece": "HeroSlash",
        "status": "pass",
        "category": "combat",
        "brief": "aggressive katana diagonal kesa cut",
        "promptx": {"intent": "aggressive"},
        "provenance": {
            "engine": "proc_blade",
            "vision_overall": 86.5,
            "vision_gate": "PASS",
            "owner_judge_artifact_cost": 0.01,
            "structural_contracts_pass": True,
            "vlm_critic_pass": True,
            "pose_sheet": os.path.relpath(str(ps_p), str(tmp_path)).replace("\\", "/"),
            "export": {"pass": True, "marker_validation": {"count": 4}},
        },
    }
    (v_dir / "HeroSlash.json").write_text(json.dumps(ledger, indent=1), encoding="utf-8")

    html_out = tmp_path / "review_board.html"
    rep = AG.build_review_board(str(html_out), verify_dir=str(v_dir), build_dir=str(b_dir), root=str(tmp_path))
    assert rep["status"] == "pass"
    assert rep["clips"] == 1
    assert html_out.is_file()
    html_text = html_out.read_text(encoding="utf-8")
    assert "HeroSlash" in html_text
    assert "HeroSlash.review.gif" in html_text
    assert "pose_sheet.png" in html_text
    assert "Contracts: PASS" in html_text
    assert "Export: PASS" in html_text


# ------------------------------------------------------------------ Round 2: proc_air jump/fall/land E2E + Regression
def test_upgrade2_proc_air_jump_fall_land_e2e_and_grounded_exit_regression(tmp_path: Path) -> None:
    import shutil as _shutil
    import validate_r6 as VR  # noqa: PLC0415

    rig = C.load_rig("R6", root=ROOT)

    # 1. End-to-end make_orchestrator --engine proc_air passes cleanly for jump, fall, AND land
    air_cases = [
        ("TestPipe_AirJump", "athletic vertical jump takeoff", "jump"),
        ("TestPipe_AirFall", "mid-air freefall loop", "fall"),
        ("TestPipe_AirLand", "cushioned landing impact recovery", "land"),
    ]
    for nm, brief, exp_kind in air_cases:
        try:
            rep = MO.run_make(
                nm,
                brief,
                engine="proc_air",
                candidates=1,
                polish_rounds=0,
                skip_tools=["dossier", "block", "sheet", "look", "picks"],
                why=f"unit test proc_air {exp_kind} e2e",
                out_path=str(tmp_path / f"{nm}.make.json"),
                root=ROOT,
            )
            assert rep["status"] == "pass", f"{nm} ({exp_kind}) failed: {rep}"
            assert rep["provenance"] is not None
            assert rep["provenance"]["engine"] == "proc_air"
            assert "proc_air" in rep["provenance"]["tools_executed"]
            assert rep["provenance"]["vision_flags"] == [], f"{nm} unexpected flags: {rep['provenance']['vision_flags']}"
            assert rep["provenance"]["vision_gate"] == "PASS", f"{nm} expected PASS gate, got {rep['provenance']['vision_gate']} ({rep['provenance'].get('vision_overall')})"
        finally:
            for nm_ext in (f"{nm}.clip.json", f"{nm}.vision.png", f"{nm}.vision.json", f"{nm}.metrics.json"):
                p = Path(ROOT) / "build" / "animations" / nm_ext
                if p.is_file():
                    p.unlink()
            sh_dir = Path(ROOT) / "build" / "animations" / f"{nm}.sheet"
            if sh_dir.is_dir():
                _shutil.rmtree(sh_dir, ignore_errors=True)
            for ext in (".glb", ".rbxmx", ".markers.json"):
                p = Path(ROOT) / "build" / "animations" / "export" / f"{nm}{ext}"
                if p.is_file():
                    p.unlink()

    # 1b. _air_phase_kind is shared (single source of truth) and never misclassifies compound/roll/flip names
    assert VR._air_phase_kind is AV._air_phase_kind
    for bad_nm in (
        "JumpRoll", "RollJump", "LandingRoll", "Jump_Dive", "Jump_Slam",
        "Jump_Attack", "Jump_Kick", "Jump_Vault", "JumpLandCombo", "BackFlip", "FrontFlip", "DodgeRoll",
    ):
        assert VR._air_phase_kind({"name": bad_nm, "loop": False, "source": {}}) is None, bad_nm
    assert VR._air_phase_kind({"name": "AirJump", "loop": False, "source": {}}) == "jump"
    assert VR._air_phase_kind({"name": "HeroLand", "loop": False, "source": {}}) == "land"
    assert VR._air_phase_kind({"name": "FreeFall", "loop": True, "source": {}}) == "fall"
    assert VR._air_phase_kind({"name": "Fall", "loop": False, "source": {}}) is None

    # 1c. _infer_proc_air_kind handles tricky names/briefs without substring or negation false matches
    assert MO._infer_proc_air_kind("LandFromFall", "cushioned land from high fall") == "land"
    assert MO._infer_proc_air_kind("JumpIsland", "athletic jump off island") == "jump"
    assert MO._infer_proc_air_kind("JumpNoFall", "athletic jump without falling") == "jump"
    assert MO._infer_proc_air_kind("MyMove", "cushioned landing from high fall") == "land"
    assert MO._infer_proc_air_kind("MyMove", "athletic jump without falling") == "jump"

    # 2. Grounded-entry/exit checks MUST NOT be weakened:
    # 2a. Jump with floating entry must fail validate_r6 and anim_vision
    bad_jump = copy.deepcopy(PA.build_air("jump", name="BadJumpFloatEntry"))
    for i in range(8):
        bad_jump["joints"]["Torso"]["frames"][i][5] += 0.8
    assert VR.validate_clip(bad_jump, rig=rig, category="acrobatic", root=ROOT)["pass"] is False
    av_bj = AV.score_clip(bad_jump, rig=rig, category="acrobatic", root=ROOT)
    assert av_bj["gate"] == "FAIL"
    assert any(f.startswith("FLOATING_RECOVERY") for f in av_bj["flags"])

    # 2b. Land with floating exit must fail validate_r6 and anim_vision
    bad_land = copy.deepcopy(PA.build_air("land", name="BadLandFloatExit"))
    for i in range(len(bad_land["times"]) - 8, len(bad_land["times"])):
        bad_land["joints"]["Torso"]["frames"][i][5] += 0.8
    assert VR.validate_clip(bad_land, rig=rig, category="acrobatic", root=ROOT)["pass"] is False
    av_bl = AV.score_clip(bad_land, rig=rig, category="acrobatic", root=ROOT)
    assert av_bl["gate"] == "FAIL"
    assert any(f.startswith("FLOATING_RECOVERY") for f in av_bl["flags"])

    # 2c. Backflip with floating exit OR floating entry must STILL fail validate_r6 and anim_vision
    bad_flip = copy.deepcopy(PA.build_air("backflip", name="BadBackflipFloatExit"))
    for i in range(len(bad_flip["times"]) - 10, len(bad_flip["times"])):
        bad_flip["joints"]["Torso"]["frames"][i][5] += 0.8
    assert VR.validate_clip(bad_flip, rig=rig, category="acrobatic", root=ROOT)["pass"] is False
    av_bf = AV.score_clip(bad_flip, rig=rig, category="acrobatic", root=ROOT)
    assert av_bf["gate"] == "FAIL"
    assert any(f.startswith("FLOATING_RECOVERY") for f in av_bf["flags"])

    bad_flip_entry = copy.deepcopy(PA.build_air("backflip", name="BadBackflipFloatEntry"))
    for i in range(10):
        bad_flip_entry["joints"]["Torso"]["frames"][i][5] += 0.8
    assert VR.validate_clip(bad_flip_entry, rig=rig, category="acrobatic", root=ROOT)["pass"] is False
    av_bfe = AV.score_clip(bad_flip_entry, rig=rig, category="acrobatic", root=ROOT)
    assert av_bfe["gate"] == "FAIL"
    assert any(f.startswith("FLOATING_RECOVERY") for f in av_bfe["flags"])

    # 2d. Compound jump move ('Jump_Dive') with floating exit must NOT bypass grounded-exit checks
    bad_dive = copy.deepcopy(PA.build_air("jump", name="Jump_Dive"))
    bad_dive["source"] = {"kind": "unit_test"}
    assert VR.validate_clip(bad_dive, rig=rig, category="acrobatic", root=ROOT)["pass"] is False
    av_bd = AV.score_clip(bad_dive, rig=rig, category="acrobatic", root=ROOT)
    assert av_bd["gate"] == "FAIL"
    assert any(f.startswith("FLOATING_RECOVERY") for f in av_bd["flags"])

    # 2e. Padded frozen tail on land (> 35% identical end frames) must STILL fail DEAD_TAIL
    frozen_land = copy.deepcopy(PA.build_air("land", name="BadLandFrozenTail"))
    last_t = frozen_land["times"][-1]
    dt = 1.0 / 60.0
    for k in range(1, 25):
        frozen_land["times"].append(round(last_t + k * dt, 6))
        for jdata in frozen_land["joints"].values():
            jdata["frames"].append(list(jdata["frames"][-1]))
    frozen_land["duration"] = frozen_land["times"][-1]
    vr_fl = VR.validate_clip(frozen_land, rig=rig, category="acrobatic", root=ROOT)
    assert vr_fl["pass"] is False
    assert any("dead_tail" in p for p in vr_fl["problems"])
    av_fl = AV.score_clip(frozen_land, rig=rig, category="acrobatic", root=ROOT)
    assert any(f.startswith("DEAD_TAIL") for f in av_fl["flags"])


# ------------------------------------------------------------------ Round 2: ref_plates ffmpeg CLI fallback test
def test_upgrade9_ref_plates_ffmpeg_cli_fallback_when_cv2_fails(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    import shutil as _shutil
    import subprocess as _subprocess

    mp4_p = tmp_path / "fallback_slash.mp4"
    ff_bin = _shutil.which("ffmpeg")
    if ff_bin:
        # Build a real 1.0s MP4 with bright red background and a sharp white flash at t=0.5s using ffmpeg directly
        png_dir = tmp_path / "src_frames"
        png_dir.mkdir()
        for fi in range(18):
            im = Image.new("RGB", (160, 120), (220, 40, 30))
            dr = ImageDraw.Draw(im)
            dr.rectangle([15 + fi * 6, 35, 35 + fi * 6, 85], fill=(40, 210, 80))
            if fi == 9:
                dr.rectangle([5, 5, 155, 115], fill=(245, 245, 245))
            im.save(png_dir / f"f_{fi:04d}.png")
        proc = _subprocess.run(
            [ff_bin, "-y", "-hide_banner", "-loglevel", "error", "-framerate", "18",
             "-i", str(png_dir / "f_%04d.png"), "-pix_fmt", "yuv420p", str(mp4_p)],
            capture_output=True,
            text=True,
        )
        assert proc.returncode == 0, proc.stderr
    else:
        # Deterministic mock fallback if ffmpeg is absent in a minimal CI container
        mp4_p.write_bytes(b"mock_mp4_header")

        def _fake_which(cmd: str) -> str | None:
            return "/usr/bin/ffmpeg" if cmd == "ffmpeg" else None

        def _fake_run(cmd: list[str], **_kw: object) -> _subprocess.CompletedProcess[str]:
            pat = cmd[-1]
            for idx in range(1, 13):
                im = Image.new("RGB", (160, 120), (220, 40, 30))
                if idx == 6:
                    ImageDraw.Draw(im).rectangle([5, 5, 155, 115], fill=(245, 245, 245))
                im.save(pat % idx)
            return _subprocess.CompletedProcess(cmd, 0, "", "")

        monkeypatch.setattr(_shutil, "which", _fake_which)
        monkeypatch.setattr(_subprocess, "run", _fake_run)

    # Case A: Force cv2 import to fail (ImportError) -> must execute ffmpeg CLI fallback
    monkeypatch.setitem(sys.modules, "cv2", None)
    out_dir = tmp_path / "ff_refs_import_err"
    res = RP.extract_from_video(str(mp4_p), "sword_slash_set", root=ROOT, out_dir=str(out_dir), write_dossier=False)
    assert res["status"] == "pass"
    assert res["plates"] >= 4
    assert res["measured"]["fps"] == 15.0  # confirms ffmpeg CLI branch (15fps) ran, not cv2
    assert (out_dir / "guard.png").is_file()
    assert (out_dir / "contact.png").is_file()
    # Verify BGR->RGB channel order survived ffmpeg fallback without R/B swap
    with Image.open(out_dir / "guard.png") as g_im:
        r_px, g_px, b_px = g_im.convert("RGB").getpixel((2, 2))
        assert r_px > b_px + 100, f"Expected red-dominant pixel (no R/B swap), got {(r_px, g_px, b_px)}"

    # Case B: Mock cv2 present but VideoCapture raises RuntimeError -> must fall back to ffmpeg CLI
    import types as _types

    fake_cv2_raise = _types.ModuleType("cv2")
    fake_cv2_raise.CAP_PROP_FPS = 5

    def _raising_cap(_src: str) -> object:
        raise RuntimeError("mock cv2 decoder crash")

    fake_cv2_raise.VideoCapture = _raising_cap  # type: ignore[attr-defined]
    monkeypatch.setitem(sys.modules, "cv2", fake_cv2_raise)
    out_dir_b = tmp_path / "ff_refs_cv2_raise"
    res_b = RP.extract_from_video(str(mp4_p), "sword_slash_set", root=ROOT, out_dir=str(out_dir_b), write_dossier=False)
    assert res_b["status"] == "pass"
    assert res_b["measured"]["fps"] == 15.0
    assert (out_dir_b / "contact.png").is_file()

    # Case C: Mock cv2 present but VideoCapture returns 0 frames (codec failure) -> releases handle & falls back to ffmpeg
    released = {"called": False}

    class _EmptyCap:
        def get(self, _prop: int) -> float:
            return 30.0

        def read(self) -> tuple[bool, object]:
            return False, None

        def release(self) -> None:
            released["called"] = True

    fake_cv2_empty = _types.ModuleType("cv2")
    fake_cv2_empty.CAP_PROP_FPS = 5
    fake_cv2_empty.VideoCapture = lambda _src: _EmptyCap()  # type: ignore[attr-defined]
    monkeypatch.setitem(sys.modules, "cv2", fake_cv2_empty)
    out_dir_c = tmp_path / "ff_refs_cv2_empty"
    res_c = RP.extract_from_video(str(mp4_p), "sword_slash_set", root=ROOT, out_dir=str(out_dir_c), write_dossier=False)
    assert released["called"] is True
    assert res_c["status"] == "pass"
    assert res_c["measured"]["fps"] == 15.0

    # When both cv2 and ffmpeg are unavailable, extract_from_video must raise RuntimeError clearly
    monkeypatch.setitem(sys.modules, "cv2", None)
    monkeypatch.setattr(_shutil, "which", lambda _cmd: None)
    with pytest.raises(RuntimeError, match="neither cv2 nor ffmpeg"):
        RP.extract_from_video(str(mp4_p), "sword_slash_set", root=ROOT, out_dir=str(tmp_path / "fail_refs"), write_dossier=False)


# ------------------------------------------------------------------ Round 3: Audit Remediation & Stress Verification
def test_round3_upgrade1_promptx_consumption_and_keyword_collisions(tmp_path: Path) -> None:
    # Keyword collisions must be resolved cleanly
    px_run = MO.compile_anim_brief("FastRun", "fast forward athletic run cycle", root=ROOT)
    assert px_run["inferred_category"] == "locomotion"
    assert px_run["intent"] != "aggressive", px_run

    px_parry = MO.compile_anim_brief("ParryRiposte", "sword parry riposte counter move", root=ROOT)
    assert px_parry["suggested_engine"] == "sync_pair"
    assert px_parry["suggested_dossier"] != "sword_slash_set"

    px_react = MO.compile_anim_brief("HitStagger", "heavy hit stagger recoil", root=ROOT)
    assert px_react["inferred_category"] == "reaction"
    assert px_react["suggested_engine"] == "proc_react"
    assert px_react["suggested_dossier"] == "head_hook_reaction"

    # run_make must consume inferred_category and suggested_dossier when omitted
    out_dry = tmp_path / "inferred.make.json"
    rep = MO.run_make(
        "HitStagger",
        "heavy hit stagger recoil",
        dry_run=True,
        out_path=str(out_dry),
        root=ROOT,
    )
    assert rep["category"] == "reaction"
    assert rep["dossier"] == "head_hook_reaction"

    # proc_strike brief-based auto-routing (without explicit dossier)
    px_strike = MO.compile_anim_brief("SamuraiKesa", "katana kesa diagonal cut", root=ROOT)
    assert px_strike["suggested_engine"] == "proc_strike"
    assert px_strike["suggested_dossier"] == "katana_kesa"


def test_round3_upgrade2_pair_spec_routing_sync_fail_and_proc_air_category(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    # 1. pair_spec must participate in verdict_actions route detection (blocks rejected sync_pair)
    fake_root = tmp_path / "repo_pair"
    (fake_root / "kit" / "knowledge").mkdir(parents=True)
    (fake_root / "assets" / "animations" / "calibration").mkdir(parents=True)
    routes_src = Path(ROOT) / "kit" / "knowledge" / "routes.json"
    (fake_root / "kit" / "knowledge" / "routes.json").write_text(routes_src.read_text(encoding="utf-8"), encoding="utf-8")
    VA.record_rejection(
        "OldBadPair",
        2.0,
        route="sync_pair",
        settings={"footwork": "default", "intent": "proper", "taste": False},
        words="bad contact",
        path=str(fake_root / VA.REJECTED_PATH),
    )
    ps_file = tmp_path / "dummy_pair.json"
    ps_file.write_text(json.dumps({"name": "PairBlock", "kind": "riposte"}), encoding="utf-8")
    blocked_pair = MO.run_make(
        "PairBlock",
        "ordinary unarmed exchange",
        pair_spec=str(ps_file),
        skip_tools=["dossier", "block", "sheet", "look", "picks"],
        why="test pair_spec verdict_actions routing",
        out_path=str(tmp_path / "pair_blocked.make.json"),
        root=str(fake_root),
    )
    assert blocked_pair["status"] == "fail"
    auth_st = next(s for s in blocked_pair["stages"] if s["stage"] == "author")
    assert any(r.get("command") == "verdict_actions" and r.get("route") == "sync_pair" and r.get("blocked") is True for r in auth_st["ran"])

    # 2. Under engine='auto', failed sync_pair.verify_pair() MUST fail run_make (never ignored)
    import sync_pair as SP_PAIR  # noqa: PLC0415

    monkeypatch.setattr(SP_PAIR, "verify_pair", lambda bundle, root=ROOT: {"status": "fail", "problems": ["contact missed"]})
    fail_pair = MO.run_make(
        "TestFailSyncAuto",
        "sword parry riposte paired move",
        engine="auto",
        skip_tools=["dossier", "block", "sheet", "look", "picks"],
        why="test auto sync_pair failure propagation",
        out_path=str(tmp_path / "pair_fail.make.json"),
        root=ROOT,
    )
    assert fail_pair["status"] == "fail"
    for nm_ext in ("TestFailSyncAuto.clip.json", "TestFailSyncAuto.pair.json", "TestFailSyncAuto.attacker.clip.json", "TestFailSyncAuto.victim.clip.json"):
        p = Path(ROOT) / "build" / "animations" / nm_ext
        if p.is_file():
            p.unlink()

    # 3. proc_air must persist rec["category"] == "acrobatic" even if caller passed category="combat"
    air_make = tmp_path / "air_cat.make.json"
    try:
        rep_air = MO.run_make(
            "TestAirCatPersist",
            "athletic standing backflip",
            category="combat",
            engine="proc_air",
            candidates=1,
            polish_rounds=0,
            skip_tools=["dossier", "block", "sheet", "look", "picks"],
            why="test proc_air persists acrobatic category",
            out_path=str(air_make),
            root=ROOT,
        )
        assert rep_air["status"] == "pass", rep_air
        assert rep_air["category"] == "acrobatic"
        saved_air = json.loads(air_make.read_text(encoding="utf-8"))
        assert saved_air["category"] == "acrobatic"
    finally:
        for nm_ext in ("TestAirCatPersist.clip.json", "TestAirCatPersist.vision.png", "TestAirCatPersist.vision.json", "TestAirCatPersist.metrics.json"):
            p = Path(ROOT) / "build" / "animations" / nm_ext
            if p.is_file():
                p.unlink()
        for ext in (".glb", ".rbxmx", ".markers.json"):
            p = Path(ROOT) / "build" / "animations" / "export" / f"TestAirCatPersist{ext}"
            if p.is_file():
                p.unlink()


def test_round3_upgrade3_stress_weapons_and_greatsword_dimensions(tmp_path: Path) -> None:
    import validate_r6 as VR  # noqa: PLC0415

    rig = C.load_rig("R6", root=ROOT)
    stress_specs = [
        ("Greatsword_Overhead", "heavy two-handed greatsword overhead chop", 1, 6.40),
        ("AxeCombo3", "3-hit heavy battle axe combo", 3, 4.50),
        ("ScytheCombo4", "4-hit sweeping scythe combo", 4, 6.20),
        ("KatanaCombo5", "5-hit katana combo slash", 5, 5.03),
        ("HalberdSpin", "two-handed halberd spinning cleave", 1, 6.90),
    ]
    for nm, br, exp_hits, exp_len in stress_specs:
        out_p = tmp_path / f"{nm}.clip.json"
        cl, _ = _build_synth_weapon_clip(nm, br, out_p)
        assert C.metrics(cl, rig)["problems"] == [], f"{nm} metrics failed"
        vr = VR.validate_clip(cl, rig, category="combat", root=ROOT)
        assert vr["pass"] is True, f"{nm} validate_r6 failed: {vr['problems']}"
        sc = SC.evaluate_contracts(str(out_p), brief=br, category="combat", root=ROOT)
        assert sc["pass"] is True, f"{nm} contracts failed: {sc['failures']}"
        hit_evs = [e for e in (cl.get("events") or []) if e.get("name") == "Hit"]
        assert len(hit_evs) == exp_hits, f"{nm}: expected {exp_hits} Hit events, got {hit_evs}"
        assert abs(float(cl["sword"]["length"]) - exp_len) < 0.05

        # Multi-hit export verification (.rbxmx + .markers.json carry all N Hit markers)
        if exp_hits >= 3:
            exp_dir = tmp_path / f"exp_{nm}"
            exp_rep = EC.export_studio_bundle(str(out_p), str(exp_dir), name=nm, category="combat", root=ROOT)
            assert exp_rep["pass"] is True
            mk_doc = json.loads(Path(exp_rep["markers_json"]).read_text(encoding="utf-8"))
            assert sum(1 for m in mk_doc["markers"] if m["name"] == "Hit") == exp_hits
            tree = ET.parse(exp_rep["rbxmx"])
            rbx_hits = [
                el for el in tree.getroot().iter("Item")
                if el.attrib.get("class") == "KeyframeMarker"
                and el.find("Properties/string[@name='Name']") is not None
                and el.find("Properties/string[@name='Name']").text == "Hit"
            ]
            assert len(rbx_hits) == exp_hits

    # Stale dossier sword dimensions on fallback: greatsword brief + sword_slash_set must yield length=6.4, NOT 4.8
    gs_make = tmp_path / "gs_dims.make.json"
    try:
        rep_gs = MO.run_make(
            "TestGreatswordFallback",
            "heavy two-handed greatsword overhead chop",
            dossier="sword_slash_set",
            category="combat",
            engine="proc_blade",
            candidates=1,
            polish_rounds=0,
            skip_tools=["block", "sheet", "look", "picks"],
            why="test greatsword sword dims override stale dossier",
            out_path=str(gs_make),
            root=ROOT,
        )
        assert rep_gs["status"] == "pass", rep_gs
        gs_clip = C.load_clip(os.path.join(ROOT, rep_gs["provenance"]["clip"]))
        assert abs(float(gs_clip["sword"]["length"]) - 6.40) < 0.05, gs_clip["sword"]
    finally:
        for nm_ext in ("TestGreatswordFallback.clip.json", "TestGreatswordFallback.vision.png", "TestGreatswordFallback.vision.json", "TestGreatswordFallback.metrics.json"):
            p = Path(ROOT) / "build" / "animations" / nm_ext
            if p.is_file():
                p.unlink()
        for ext in (".glb", ".rbxmx", ".markers.json"):
            p = Path(ROOT) / "build" / "animations" / "export" / f"TestGreatswordFallback{ext}"
            if p.is_file():
                p.unlink()


def test_round3_upgrade4_loco_walk_sprint_seams_and_medium_v3_vision(tmp_path: Path) -> None:
    out_dir = tmp_path / "full_loco_pack"
    manifest = LP.build_loco_pack(
        str(out_dir),
        rig="R6",
        backend="auto",
        clips=LP.LOCO_FULL_ORDER,
        r6_backend="cpu",
        root=ROOT,
        max_seam_deg=8.0,
    )
    assert manifest["status"] == "pass", f"Full loco pack failed: {manifest['problems']}"
    assert manifest["seam_pass"] is True
    assert manifest["seams"]["worst_seam_deg"] <= 8.0
    edge_pairs = {(e["from"], e["to"]): e["angle_deg"] for e in manifest["seams"]["edges"]}
    for pair in (
        ("idle", "start_walk"), ("start_walk", "walk"), ("walk", "stop_walk"), ("stop_walk", "idle"),
        ("idle", "start_sprint"), ("start_sprint", "sprint"), ("sprint", "stop_sprint"), ("stop_sprint", "idle"),
        ("idle", "start"), ("start", "run"), ("run", "stop"), ("stop", "idle"),
    ):
        assert pair in edge_pairs, f"missing edge {pair}"
        assert edge_pairs[pair] <= 8.0, f"edge {pair} delta {edge_pairs[pair]} > 8.0"

    # Ensure medium_v3 refinement never injects DEAD_TAIL / BLOB_SILHOUETTE / LEG_SELF_CLIP into transitions
    rig = C.load_rig("R6", root=ROOT)
    for cname in ("start", "stop", "pivot", "turnLeft", "turnRight"):
        cl = C.load_clip(manifest["clips"][cname]["file"])
        av = AV.score_clip(cl, rig=rig, category="locomotion", clip_name=cname, root=ROOT)
        assert av["gate"] != "FAIL", f"{cname} anim_vision FAIL: {av['flags']}"
        bad = [f for f in av["flags"] if f.startswith(("DEAD_TAIL", "BLOB_SILHOUETTE", "LEG_SELF_CLIP"))]
        assert bad == [], f"{cname} had hygiene regression: {bad}"


def test_round3_upgrade5_6_7_8_9_10_contracts(tmp_path: Path) -> None:
    # Upgrade 5: translation jump (pos_studs > 0.35) with 0 deg rotation MUST fail moveset continuity
    c1 = _make_static_r6_clip("PosA", n=12)
    c2 = _make_static_r6_clip("PosB", n=12)
    c2["joints"]["Torso"]["frames"][0][4] = 0.85  # 0.85 stud translation jump, 0 deg rotation
    p1 = tmp_path / "PosA.clip.json"
    p2 = tmp_path / "PosB.clip.json"
    p1.write_text(json.dumps(c1), encoding="utf-8")
    p2.write_text(json.dumps(c2), encoding="utf-8")
    pos_rep = SC.evaluate_moveset_continuity({"PosA": str(p1), "PosB": str(p2)}, chains=[["PosA", "PosB"]], root=ROOT)
    assert pos_rep["pass"] is False
    assert any("pos_studs" in f for f in pos_rep["failures"])

    # Upgrade 6: Real pose_sheet.png weapon/arm-splay CV checks + offline pixel defect guard
    unarmed_ps = Path(ROOT) / "build" / "animations" / "BackFlip.sheet" / "pose_sheet.png"
    armed_ps = Path(ROOT) / "build" / "animations" / "KatanaMaster1_Kesa.sheet" / "pose_sheet.png"
    real_strip = Path(ROOT) / "build" / "animations" / "FastLeanSprint.review_strip.png"
    if unarmed_ps.is_file():
        r_un = VC.analyze_sheet_pixels(str(unarmed_ps), requires_weapon=True, category="acrobatic")
        assert r_un["weapon_pixels"] == 0, f"Unarmed pose_sheet had false weapon pixels: {r_un}"
        assert r_un["weapon_visible"] is False
        assert r_un["max_arm_splay_ratio"] > 0.0
    if armed_ps.is_file():
        r_ar = VC.analyze_sheet_pixels(str(armed_ps), requires_weapon=True, category="combat")
        assert r_ar["weapon_visible"] is True and r_ar["weapon_pixels"] > 100
        assert r_ar["max_arm_splay_ratio"] > 0.0
        assert r_ar["pass"] is True, r_ar["defects"]
    if real_strip.is_file():
        r_st = VC.analyze_sheet_pixels(str(real_strip), requires_weapon=False, category="locomotion")
        assert r_st["max_arm_splay_ratio"] > 0.0
        assert r_st["pass"] is True, r_st["defects"]

    # Upgrade 7: verdict_actions reads engine before kind & normalizes across direct/proc_kick/proc_strike/proc_blade
    for eng_nm, raw_kind in (("direct", "action_director"), ("proc_kick", "proc_kick"), ("proc_strike", "strike"), ("proc_blade", "fp_weapon")):
        cf = tmp_path / f"v_{eng_nm}.clip.json"
        cf.write_text(json.dumps({"name": f"V_{eng_nm}", "source": {"engine": eng_nm, "kind": raw_kind, "intent": " Proper ", "footwork": " Lunge "}}), encoding="utf-8")
        ext = VA._extract_clip_source(f"V_{eng_nm}", clip_path=str(cf), root=str(tmp_path))
        assert ext["route"] == eng_nm
        assert ext["intent"] == "proper"
        assert ext["footwork"] == "lunge"

    # Upgrade 8: write_rbxmx composes clip["root"] travel into Torso CFrame
    rig = C.load_rig("R6", root=ROOT)
    dr_clip = C.load_clip(os.path.join(ROOT, "build", "animations", "DodgeRoll.clip.json"))
    assert isinstance(dr_clip.get("root"), list) and len(dr_clip["root"]) == len(dr_clip["times"])
    dr_rbx = tmp_path / "DodgeRoll_root.rbxmx"
    EC.write_rbxmx(dr_clip, rig, str(dr_rbx))
    tree = ET.parse(str(dr_rbx))
    tor_cfs = [
        el.find("Properties/CoordinateFrame")
        for el in tree.getroot().iter("Item")
        if el.attrib.get("class") == "Pose"
        and el.find("Properties/string[@name='Name']") is not None
        and el.find("Properties/string[@name='Name']").text == "Torso"
    ]
    zs = [float(cf.find("Z").text) for cf in tor_cfs if cf is not None]
    ys = [float(cf.find("Y").text) for cf in tor_cfs if cf is not None]
    # Root travel in DodgeRoll moves several studs along Z (mapped to Y or Z via R6 RootJoint c0)
    assert max(max(zs) - min(zs), max(ys) - min(ys)) > 2.0, "root travel was dropped in .rbxmx"

    # Upgrade 9: all 9 dossiers in SCHEMATICS and 1024x512 dual-view plates on disk
    all_dossiers = sorted(p.stem for p in (Path(ROOT) / "assets" / "animations" / "dossiers").glob("*.json"))
    assert len(all_dossiers) >= 9
    for dnm in all_dossiers:
        assert dnm in RP.SCHEMATICS, f"missing {dnm} in ref_plates.SCHEMATICS"
        d_json = json.loads((Path(ROOT) / "assets" / "animations" / "dossiers" / f"{dnm}.json").read_text(encoding="utf-8"))
        refs = d_json.get("reference_frames") or []
        assert len(refs) >= 3, f"{dnm} missing reference_frames"
        img_p = Path(ROOT) / refs[0]["image"]
        assert img_p.is_file(), f"missing ref plate {img_p}"
        with Image.open(img_p) as rim:
            assert rim.size == (1024, 512), f"{img_p} size {rim.size} != (1024, 512)"

    # Upgrade 10: anim_gallery --html emits single-line JSON & run_make persists rec["gallery"]
    import subprocess as _subp  # noqa: PLC0415

    gal_html = tmp_path / "board.html"
    p_gal = _subp.run(
        [sys.executable, os.path.join(ROOT, "kit", "anim", "anim_gallery.py"), "--html", str(gal_html)],
        cwd=ROOT,
        capture_output=True,
        text=True,
    )
    assert p_gal.returncode == 0, p_gal.stderr
    non_empty_lines = [ln for ln in p_gal.stdout.splitlines() if ln.strip()]
    assert len(non_empty_lines) == 1, f"expected single-line JSON, got {len(non_empty_lines)} lines"
    gal_obj = json.loads(non_empty_lines[0])
    assert gal_obj["status"] == "pass" and gal_html.is_file()


def test_round4_review_regressions(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    import subprocess as _subp  # noqa: PLC0415

    # 1. moveset.py --check-clips CLI must NOT crash with TypeError: emit() got multiple values for 'status'
    c1 = _make_static_r6_clip("CliMsA", n=12)
    c2 = _make_static_r6_clip("CliMsB", n=12)
    p1 = tmp_path / "CliMsA.clip.json"
    p2 = tmp_path / "CliMsB.clip.json"
    p1.write_text(json.dumps(c1), encoding="utf-8")
    p2.write_text(json.dumps(c2), encoding="utf-8")
    ms_sheet = tmp_path / "cli_ms.png"
    p_ms = _subp.run(
        [
            sys.executable,
            os.path.join(ROOT, "kit", "anim", "moveset.py"),
            "--check-clips",
            f"{p1},{p2}",
            "--max-seam",
            "15",
            "--max-seam-pos",
            "0.35",
            "--sheet",
            str(ms_sheet),
        ],
        cwd=ROOT,
        capture_output=True,
        text=True,
    )
    assert p_ms.returncode == 0, f"moveset --check-clips crashed/failed: {p_ms.stderr}\n{p_ms.stdout}"
    ms_obj = json.loads(p_ms.stdout.strip().splitlines()[-1])
    assert ms_obj["status"] == "pass" and ms_obj["pass"] is True

    # 2. export_clip.py --markers standalone (without --rbxmx) must write the .markers.json file
    ks_clip = os.path.join(ROOT, "build", "animations", "KatanaSlash.clip.json")
    out_glb = tmp_path / "standalone.glb"
    out_mk = tmp_path / "standalone.markers.json"
    p_exp = _subp.run(
        [sys.executable, os.path.join(ROOT, "kit", "anim", "export_clip.py"), ks_clip, str(out_glb), "--markers", str(out_mk)],
        cwd=ROOT,
        capture_output=True,
        text=True,
    )
    assert p_exp.returncode == 0, f"export_clip --markers failed: {p_exp.stderr}\n{p_exp.stdout}"
    assert out_glb.is_file() and out_mk.is_file()
    mk_doc = json.loads(out_mk.read_text(encoding="utf-8"))
    assert mk_doc["validation"]["pass"] is True and len(mk_doc["markers"]) >= 1

    # 3. End-to-end verdict_actions repeat-blocking on proc_kick (source intent/footwork parity)
    rej_file = tmp_path / "rejected_routes.json"
    monkeypatch.setattr(VA, "REJECTED_PATH", str(rej_file))
    created_artifacts: list[Path] = []
    try:
        for nm in ("_R4RejectKickA", "_R4RejectKickB", "_R4RejectKickC", "_R4KatanaDuel"):
            created_artifacts.extend([
                Path(ROOT) / "build" / "animations" / f"{nm}.clip.json",
                Path(ROOT) / "build" / "animations" / f"{nm}.metrics.json",
                Path(ROOT) / "build" / "animations" / f"{nm}.vision.png",
                Path(ROOT) / "build" / "animations" / f"{nm}.vision.json",
                Path(ROOT) / "build" / "animations" / f"{nm}.pair.json",
                Path(ROOT) / "build" / "animations" / f"{nm}.attacker.clip.json",
                Path(ROOT) / "build" / "animations" / f"{nm}.victim.clip.json",
            ])

        rec_k1 = MO.run_make(
            "_R4RejectKickA",
            "roundhouse kick",
            engine="proc_kick",
            candidates=1,
            skip_tools=("dossier", "design", "block", "look", "picks", "sheet", "play", "record", "export"),
            why="round4 verdict_actions repeat-block test",
            out_path=str(tmp_path / "k1.make.json"),
            root=ROOT,
        )
        assert rec_k1["status"] == "pass", rec_k1
        kick_clip = Path(ROOT) / "build" / "animations" / "_R4RejectKickA.clip.json"
        assert kick_clip.is_file()
        kick_src = json.loads(kick_clip.read_text(encoding="utf-8")).get("source") or {}
        assert kick_src.get("engine") == "proc_kick" and kick_src.get("intent") == "proper"
        VA.record_rejection(
            "_R4RejectKickA",
            2.0,
            route=None,
            words="too stiff",
            path=str(rej_file),
            clip_path=str(kick_clip),
            root=ROOT,
        )
        rec_k2_blocked = MO.run_make(
            "_R4RejectKickB",
            "roundhouse kick",
            engine="proc_kick",
            candidates=1,
            skip_tools=("dossier", "design", "block", "look", "picks", "sheet", "play", "record", "export"),
            why="round4 verdict_actions repeat-block test",
            out_path=str(tmp_path / "k2_blk.make.json"),
            root=ROOT,
        )
        assert rec_k2_blocked["status"] == "fail", "identical proc_kick route/settings should be blocked after 2/10 rejection"
        assert any(
            r.get("command") == "verdict_actions" and r.get("blocked") is True
            for st in rec_k2_blocked["stages"]
            for r in st.get("ran", [])
        )
        rec_k2_changed = MO.run_make(
            "_R4RejectKickC",
            "roundhouse kick",
            engine="proc_kick",
            candidates=1,
            change="added deeper hip windup",
            skip_tools=("dossier", "design", "block", "look", "picks", "sheet", "play", "record", "export"),
            why="round4 verdict_actions repeat-block test",
            out_path=str(tmp_path / "k2_chg.make.json"),
            root=ROOT,
        )
        assert rec_k2_changed["status"] == "pass", rec_k2_changed

        # 4. --pair-spec under engine='auto' MUST take precedence over weapon brief keywords (never hijacked by proc_blade)
        pair_spec_p = tmp_path / "katana_duel.pair.json"
        pair_spec_p.write_text(
            json.dumps(MO._default_pair_spec("_R4KatanaDuel", "katana duel exchange", root=ROOT)), encoding="utf-8"
        )
        rec_pair = MO.run_make(
            "_R4KatanaDuel",
            "katana duel exchange",
            engine="auto",
            pair_spec=str(pair_spec_p),
            candidates=1,
            skip_tools=("dossier", "design", "block", "look", "picks", "sheet", "play", "record", "export"),
            why="round4 pair_spec precedence test",
            out_path=str(tmp_path / "pair.make.json"),
            root=ROOT,
        )
        assert rec_pair["status"] == "pass", rec_pair
        assert (rec_pair.get("provenance") or {}).get("engine") == "sync_pair"
    finally:
        for ap in created_artifacts:
            if ap.is_file():
                ap.unlink()

    # 5. vlm_critic pixel audit on KatanaMaster3_Yoko pose_sheet (no false arm splay) & armed review_strip (strong blade detection)
    yoko_ps = Path(ROOT) / "build" / "animations" / "KatanaMaster3_Yoko.sheet" / "pose_sheet.png"
    if yoko_ps.is_file():
        r_yoko = VC.analyze_sheet_pixels(str(yoko_ps), requires_weapon=True, category="combat")
        assert r_yoko["pass"] is True, r_yoko["defects"]
        assert r_yoko["weapon_visible"] is True and r_yoko["weapon_pixels"] > 1000
        assert 0.5 < r_yoko["max_arm_splay_ratio"] < 3.6
    armed_strip = Path(ROOT) / "build" / "animations" / "NativeKesaLegsAudit.review_strip.png"
    if armed_strip.is_file():
        r_ast = VC.analyze_sheet_pixels(str(armed_strip), requires_weapon=True, category="combat")
        assert r_ast["pass"] is True, r_ast["defects"]
        assert r_ast["weapon_visible"] is True and r_ast["weapon_pixels"] >= 100
