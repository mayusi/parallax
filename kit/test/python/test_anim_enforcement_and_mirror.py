"""Tests for reference blend mirroring (blend_mirror.py), provenance guard (pipeline_guard.py),
and mandatory full-pipeline enforcement in make_orchestrator.py + routes.json.
"""
import copy
import json
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.abspath(os.path.join(HERE, "..", "..", ".."))
sys.path.insert(0, os.path.join(ROOT, "kit", "anim"))
os.chdir(ROOT)

import blend_mirror as BM  # noqa: E402
import clip as C  # noqa: E402
import make_orchestrator as MO  # noqa: E402
import pipeline_guard as PG  # noqa: E402
import route_card as RC  # noqa: E402


def _synthetic_raw_punch_clip(n=16, fps=60):
    rig = C.load_rig("r6", ROOT)
    times = [round(i / float(fps), 6) for i in range(n)]
    joints = {}
    for j in ("Torso", "Head", "Right Arm", "Left Arm", "Right Leg", "Left Leg"):
        joints[j] = {"frames": []}
    for i in range(n):
        u = i / float(max(n - 1, 1))
        yaw = -60.0 + 170.0 * (u ** 1.3)
        q_t = C.mat_quat(C.euler_mat([22.0 * u, yaw, 8.0 * u]))
        # Deliberately frozen torso translation & lifted/skating leg to exercise enhancer fixes
        joints["Torso"]["frames"].append([round(x, 6) for x in q_t] + [0.1, -0.1, 0.0])
        joints["Head"]["frames"].append([round(x, 6) for x in C.mat_quat(C.euler_mat([-10.0, -yaw * 0.85, 0.0]))] + [0.0, 0.0, 0.0])
        q_ra = C.mat_quat(C.euler_mat([85.0 * u, -25.0 * u, 15.0]))
        joints["Right Arm"]["frames"].append([round(x, 6) for x in q_ra] + [0.0, 0.0, -0.8 * u])
        joints["Left Arm"]["frames"].append([round(x, 6) for x in C.mat_quat(C.euler_mat([45.0, 12.0, -8.0]))] + [0.0, 0.0, 0.0])
        joints["Left Leg"]["frames"].append([round(x, 6) for x in C.mat_quat(C.euler_mat([18.0, 0.0, 0.0]))] + [0.0, 0.0, 0.0])
        joints["Right Leg"]["frames"].append([round(x, 6) for x in C.mat_quat(C.euler_mat([-28.0 * u, 0.0, 0.0]))] + [0.0, -0.8 * u, 0.0])
    return {
        "schema": 1,
        "name": "SyntheticRawPunch",
        "rig": "R6",
        "fps": fps,
        "loop": False,
        "priority": "Action",
        "duration": times[-1],
        "times": times,
        "events": [],
        "joints": joints,
        "source": {"kind": "blend_mirror", "enhanced": False},
    }, rig


def test_blend_mirror_enhance_grounds_ramps_and_recovers():
    raw, rig = _synthetic_raw_punch_clip()
    enh = BM.enhance_mirrored_clip(raw, rig=rig, recovery_frames=16, windup_frames=4, shoulder_slide=0.25)

    assert len(enh["times"]) == len(raw["times"]) + 4 + 16
    assert enh["source"]["enhanced"] is True
    assert any(ev.get("name") == "Hit" for ev in enh["events"])
    assert len(enh["joints"]["Right Arm"]["frames"]) == len(enh["times"])

    # Clamped limb socket offsets must stay bounded (no raw 0.8 stud detached leg/arm)
    for leg in ("Left Leg", "Right Leg"):
        for fr in enh["joints"][leg]["frames"]:
            p_norm = sum(v * v for v in fr[4:7]) ** 0.5
            assert p_norm <= 0.16, f"{leg} offset exceeded clamp: {p_norm}"

    # Faithful lockstep enhancement must preserve frame 0 Torso rotation when f0 is smooth (windup_frames=0)
    assert enh["joints"]["Torso"]["frames"][0][:4] == raw["joints"]["Torso"]["frames"][0][:4]

    # Ground contact and slide gates in clip.metrics must stay clean
    m = C.metrics(enh, rig)
    assert not any("ground penetration" in p for p in m["problems"]), m["problems"]
    assert m["feet"]["slide_max_studs_frame"] <= 0.1, m["feet"]


def test_anim_vision_rejects_detached_or_splayed_combat_arms():
    import anim_vision as AV  # noqa: PLC0415
    import pytest  # noqa: PLC0415

    raw, rig = _synthetic_raw_punch_clip()
    enh = BM.enhance_mirrored_clip(raw, rig=rig, recovery_frames=12, windup_frames=0, shoulder_slide=0.14)
    # Deliberately rip Right Arm 0.90 studs off shoulder socket across frames -> must FAIL
    bad = copy.deepcopy(enh)
    for fr in bad["joints"]["Right Arm"]["frames"]:
        fr[4] = 0.90
    rep = AV.score_clip(bad, rig=rig, root=ROOT)
    assert rep["gate"] == "FAIL", rep
    assert any(f.startswith("SOCKET_DETACH") for f in rep["flags"]), rep["flags"]

    # Protected gates cannot be skipped in make_orchestrator without allow_unsafe_skip
    with pytest.raises(ValueError, match="allow-unsafe-skip"):
        MO.run_make("BlockedSkip", "test", skip_tools=["vision"], why="try bypass", dry_run=True, root=ROOT)
    with pytest.raises(ValueError, match="allow-unsafe-skip"):
        MO.run_make("BlockedSkipGuard", "test", skip_tools=["guard"], why="try bypass", dry_run=True, root=ROOT)


def test_routes_json_enforces_defaults_and_route_card_sync():
    cfg = MO._load_routes(root=ROOT)
    reg = cfg["registry"]
    for k in ("direct", "stylize", "vision", "guard"):
        assert reg[k]["default"] is True, f"{k} must be default=true"
    assert "mirror" in reg and reg["mirror"]["stage"] == "author"
    assert reg["guard"]["stage"] == "gates"
    rep = RC.check(root=ROOT)
    assert rep["status"] == "pass", rep["problems"]


def test_make_orchestrator_provenance_and_pipeline_guard(tmp_path):
    raw, _ = _synthetic_raw_punch_clip()
    enh = BM.enhance_mirrored_clip(raw, recovery_frames=12, windup_frames=4)
    clip_file = tmp_path / "MirrorCombat.clip.json"
    clip_file.write_text(json.dumps(enh, indent=1), encoding="utf-8")
    make_file = tmp_path / "MirrorCombat.make.json"

    rep = MO.run_make(
        "MirrorCombat",
        "enhanced combat mirror",
        category="combat",
        clip_path=str(clip_file),
        skip_tools=["dossier", "block", "sheet", "look", "picks"],
        why="isolated enforcement unit test",
        polish_rounds=0,
        out_path=str(make_file),
        root=ROOT,
    )
    assert rep["status"] == "pass"
    prov = rep["provenance"]
    assert prov is not None and prov["clip_sha256"] == PG.sha256_file(str(clip_file))
    gates_stage = next(s for s in rep["stages"] if s["stage"] == "gates")
    ran_names = {r["command"] for r in gates_stage["ran"]}
    assert {"metrics", "proc_gates", "vision", "guard"}.issubset(ran_names)

    # Guard passes on matching SHA-256
    g_ok = PG.check_provenance("MirrorCombat", clip_path=str(clip_file), make_path=str(make_file), root=ROOT)
    assert g_ok["status"] == "pass"

    # Tamper clip to simulate raw pose_r6.py bypass -> guard MUST fail
    tampered = copy.deepcopy(enh)
    tampered["joints"]["Torso"]["frames"][0][4] += 0.25
    clip_file.write_text(json.dumps(tampered, indent=1), encoding="utf-8")
    g_tamper = PG.check_provenance("MirrorCombat", clip_path=str(clip_file), make_path=str(make_file), root=ROOT)
    assert g_tamper["status"] == "fail"
    assert any("hash mismatch" in f for f in g_tamper["failures"])

    # Missing make record -> guard MUST fail
    g_missing = PG.check_provenance("MissingClip", clip_path=str(clip_file), make_path=str(tmp_path / "none.json"), root=ROOT)
    assert g_missing["status"] == "fail"

    # Combat FAIL vision_gate -> guard MUST fail
    bad_rec = json.loads(make_file.read_text(encoding="utf-8"))
    bad_rec["provenance"]["clip_sha256"] = PG.sha256_file(str(clip_file))
    bad_rec["provenance"]["vision_gate"] = "FAIL"
    make_file.write_text(json.dumps(bad_rec, indent=1), encoding="utf-8")
    g_badv = PG.check_provenance("MirrorCombat", clip_path=str(clip_file), make_path=str(make_file), root=ROOT)
    assert g_badv["status"] == "fail"
    assert any("anim_vision gate FAILED" in f for f in g_badv["failures"])
