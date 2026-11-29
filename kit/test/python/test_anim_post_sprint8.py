"""Post-Sprint-8 regression suite: reference board, ACL fidelity line, evidence page,
swordsmanship footwork menu + root travel, CurveAnimation/Graph probe, gesture clock digest, and run.py honesty."""
import copy
import json
import os
import sys

import numpy as np

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.abspath(os.path.join(HERE, "..", "..", ".."))
sys.path.insert(0, os.path.join(ROOT, "kit", "anim"))
sys.path.insert(0, os.path.join(ROOT, "kit", "tools"))
os.chdir(ROOT)

import clip as C                # noqa: E402
import evidence_page as EP      # noqa: E402
import fidelity as FID          # noqa: E402
import lanecheck as LC          # noqa: E402
import proc_blade as PB         # noqa: E402
import proc_dossier as DS       # noqa: E402
import ref_board as RB          # noqa: E402
import roblox_probes as RP      # noqa: E402


def _make_sample_clip_and_model(perturb_deg=0.0):
    rig = C.load_rig("R6")
    n = 15
    times = [round(i / 30.0, 6) for i in range(n)]
    frames_by_joint = {}
    for j in ("Torso", "Head", "Right Arm", "Left Arm", "Right Leg", "Left Leg"):
        frames = []
        for i in range(n):
            ang = math_rad = 0.0
            if j == "Right Arm":
                ang = np.radians(10.0 * (i / max(1, n - 1)))
            h = ang / 2.0
            frames.append([float(np.sin(h)), 0.0, 0.0, float(np.cos(h)), 0.0, 0.0, 0.0])
        frames_by_joint[j] = {"frames": frames}
    clip_dict = {
        "schema": 1,
        "name": "FidTest",
        "rig": "R6",
        "fps": 30,
        "loop": False,
        "duration": times[-1],
        "times": times,
        "events": [{"name": "Hit", "t": times[n // 2], "by": "Blade"}],
        "joints": frames_by_joint,
        "sword": {"length": 4.5, "grip": 1.2},
    }
    # Build exact KeyframeSequence .model.json matching clip_dict joint transforms
    keyframes = []
    for fi, t in enumerate(times):
        def pose_node(part, extra_deg=0.0):
            jcfg = rig["joints"][part]
            f = frames_by_joint[part]["frames"][fi]
            R = C.quat_mat(f[:4])
            if part == "Right Arm" and abs(extra_deg) > 1e-6:
                rad = np.radians(extra_deg)
                c, s = float(np.cos(rad)), float(np.sin(rad))
                R = np.array([[1, 0, 0], [0, c, -s], [0, s, c]], float) @ R
            p = np.array(f[4:7], float)
            tj, pj = C.joint_space(rig, part, R, p)
            children = []
            if part == "Torso":
                for sub in ("Head", "Right Arm", "Left Arm", "Right Leg", "Left Leg"):
                    children.append(pose_node(sub, extra_deg))
            node = {
                "Name": part,
                "ClassName": "Pose",
                "Properties": {
                    "Weight": 1,
                    "CFrame": {"CFrame": {"position": [float(v) for v in pj], "orientation": [[float(x) for x in row] for row in tj]}},
                    "EasingStyle": "Linear",
                    "EasingDirection": "InOut",
                },
            }
            if children:
                node["Children"] = children
            return node

        root_pose = {
            "Name": rig["root"],
            "ClassName": "Pose",
            "Properties": {
                "Weight": 0,
                "CFrame": {"CFrame": {"position": [0, 0, 0], "orientation": [[1, 0, 0], [0, 1, 0], [0, 0, 1]]}},
                "EasingStyle": "Linear",
                "EasingDirection": "InOut",
            },
            "Children": [pose_node("Torso", perturb_deg)],
        }
        keyframes.append({"Name": "Keyframe", "ClassName": "Keyframe", "Properties": {"Time": t}, "Children": [root_pose]})
    model_dict = {"Name": "FidTest", "ClassName": "KeyframeSequence", "Children": keyframes}
    return clip_dict, model_dict


def test_ref_board_builds_for_katana_kesa(tmp_path):
    res = RB.build_board("katana_kesa", out_dir=str(tmp_path / "board"))
    assert os.path.isfile(res["html"]) and os.path.isfile(res["json"])
    assert res["phase_count"] >= 3
    assert res["loved_matches"] >= 1
    body = json.load(open(res["json"], encoding="utf-8"))
    assert body["dossier"] == "katana_kesa"
    assert len(body["reading_cues"]) >= 3


def test_fidelity_line_passes_exact_and_catches_deviation():
    c, exact_m = _make_sample_clip_and_model(perturb_deg=0.0)
    ok = FID.measure_fidelity(c, exact_m)
    assert ok["status"] == "pass"
    assert ok["max_err_studs"] < 0.005

    _, bad_m = _make_sample_clip_and_model(perturb_deg=8.0)
    bad = FID.measure_fidelity(c, bad_m)
    assert bad["status"] == "fail"
    assert bad["max_err_studs"] > 0.1
    assert bad["worst_vertex"] in ("blade_tip", "right_hand")


def test_evidence_page_combines_all_sections(tmp_path):
    c, exact_m = _make_sample_clip_and_model(0.0)
    c["dossier"] = "katana_kesa"
    c["pass_record"] = {"passes": ["sim", "stance_initial", "plant"], "clashes": []}
    cpath = str(tmp_path / "KatanaProbe.clip.json")
    json.dump(c, open(cpath, "w", encoding="utf-8"))
    out = str(tmp_path / "ev")
    res = EP.build_evidence("KatanaProbe", dossier_name="katana_kesa", clip_path=cpath, out_dir=out)
    assert os.path.isfile(res["html"]) and os.path.isfile(res["json"])
    secs = res["sections"]
    assert "metrics" in secs and "proc_gates" in secs and "pass_record" in secs
    assert isinstance(secs["metrics"], dict)


def test_footwork_menu_and_root_travel_on_proc_blade():
    d = DS.require("katana_kesa")
    d_g = {**d, "build": {**d["build"], "gestures": {"Katana1Kesa": "katana_kesa_cut"}}}
    s = {"time": 0.0, "weight": 0.0, "space": 0.0, "flow": 0.0, "arms": "habit:0:out"}
    base, _ = PB.build(d_g, s, "Katana1Kesa", footwork="planted")
    rig = C.load_rig("R6")
    base_soles = np.array(C.world_frames(base, rig)[len(base["times"]) // 2]["Right Leg"][:3, 3])
    seen_diffs = 0
    for fw in ("passing", "sliding", "lunge", "cross_step", "pivot"):
        c, info = PB.build(d_g, s, "Katana1Kesa", footwork=fw)
        assert info["footwork"] == fw
        assert c["source"]["footwork"] == fw
        soles = np.array(C.world_frames(c, rig)[len(c["times"]) // 2]["Right Leg"][:3, 3])
        if np.linalg.norm(soles - base_soles) > 0.02 or c["source"]["feet"] != base["source"]["feet"]:
            seen_diffs += 1
    assert seen_diffs >= 4

    # Root travel populates clip['root'] and keeps world-space planted feet pinned
    traveled, _ = PB.build(d_g, s, "Katana1Kesa", footwork="lunge", root_travel={"dx": 0.0, "dz": -2.5})
    assert "root" in traveled and len(traveled["root"]) == len(traveled["times"])
    assert abs(traveled["root"][-1][6] - (-2.5)) < 1e-3
    W = C.world_frames(traveled, rig)
    lead_soles = np.array([(w[PB.gesture_for(d_g, "Katana1Kesa")["lead_leg"]] @ np.array([0, -1, 0, 1]))[:3] for w in W])
    # First 5 frames at rest should stay world-planted despite root travel beginning smoothly at windup
    assert np.linalg.norm(lead_soles[2] - lead_soles[0]) < 0.08


def test_roblox_probes_curve_loss_and_studio_script(tmp_path):
    # 30 Hz clip loses 0.0 on the 30 Hz CurveAnimation grid
    c30, _ = _make_sample_clip_and_model(0.0)
    r30 = RP.curve_loss_audit(c30)
    assert r30["lost_deg"] == 0.0 and r30["recommendation"] == "curve_ready"

    # Sharp 60 Hz spike loses > 0.25 deg on odd frame -> keep KeyframeSequence
    c60 = copy.deepcopy(c30)
    t60 = [round(i / 60.0, 6) for i in range(11)]
    c60["fps"] = 60
    c60["times"] = t60
    c60["duration"] = t60[-1]
    frames60 = []
    for i in range(11):
        ang = np.radians(40.0 if i == 5 else 0.0)
        h = ang / 2.0
        frames60.append([float(np.sin(h)), 0.0, 0.0, float(np.cos(h)), 0.0, 0.0, 0.0])
    for j in c60["joints"]:
        c60["joints"][j]["frames"] = frames60 if j == "Right Arm" else [[0, 0, 0, 1, 0, 0, 0] for _ in t60]
    r60 = RP.curve_loss_audit(c60)
    assert r60["lost_deg"] > 0.25 and r60["recommendation"] == "keep_keyframe_sequence"

    out_luau = RP.generate_studio_probe(str(tmp_path / "probe.luau"))
    txt = open(out_luau, encoding="utf-8").read()
    assert "AnimationNodeDefinition" in txt and "AnimCurve.fromSequence" in txt


def test_lanecheck_and_run_py_honesty():
    # Gesture JSON included in anim piece_files digest (§4.2)
    pf = [
        p.replace("\\", "/")
        for p in LC.piece_files(
            "anim",
            "katana_kesa",
            os.path.join(ROOT, "assets", "animations", "dossiers"),
            spec={"build": {"gestures": {"Katana1Kesa": "katana_kesa_cut"}}},
        )
    ]
    assert any(p.endswith("assets/animations/gestures/katana_kesa_cut.json") for p in pf)

    # run.py fails on missing numpy and reports skips / timeouts (§4.11)
    src = open(os.path.join(ROOT, "kit", "test", "python", "run.py"), encoding="utf-8").read()
    assert "python tests: FAILED — numpy is not installed" in src
    assert "skipped_total" in src and "stopped (timed out):" in src
