"""test_anim_v32_upgrades.py — Tests for Parallax Anim v3.2 All-5-Pillars Upgrade.

Covers:
1. Shared SMPL-22 / SMPL-H -> Roblox R6 & R15 retargeter (`smpl_retarget.py`)
2. Stylized R6 v2 socket locks, arm-splay tightening, and engine hitstop markers (`stylize_r6.py`, `combat_polish.py`)
3. HY-Motion 1.0 Lite & GVHMR bridges (`hymotion_bridge.py`, `gvhmr_bridge.py`)
4. Multi-candidate tournament + `--from-video` + beat-targeted repair in `make_orchestrator.py`
5. Strict `pipeline_guard.py` + `route_card.py check` sync.
"""

import copy
import json
import math
import os
import sys

import numpy as np
import pytest

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.abspath(os.path.join(HERE, "..", "..", ".."))
sys.path.insert(0, os.path.join(ROOT, "kit", "anim"))
os.chdir(ROOT)

import anim_vision as AV  # noqa: E402
import clip as C  # noqa: E402
import combat_polish as CP  # noqa: E402
import gvhmr_bridge as GB  # noqa: E402
import hymotion_bridge as HB  # noqa: E402
import make_orchestrator as MO  # noqa: E402
import pipeline_guard as PG  # noqa: E402
import route_card as RC  # noqa: E402
import smpl_retarget as SR  # noqa: E402
import stylize_r6 as ST  # noqa: E402


def _synthetic_smpl_punch_npz(path: str, n: int = 48, fps: float = 60.0) -> str:
    global_orient = np.zeros((n, 3), dtype=float)
    body_pose = np.zeros((n, 21, 3), dtype=float)
    transl = np.zeros((n, 3), dtype=float)
    transl[:, 1] = 0.96
    for i in range(n):
        u = i / float(max(1, n - 1))
        sw = math.sin(math.pi * u) ** 2
        # Athletic boxing coil -> forward lunge lean + clear outward punch silhouette + gentle hold at F0/end
        global_orient[i, 0] = math.radians(14.0 * sw)
        global_orient[i, 1] = math.radians(-16.0 + 36.0 * sw)
        body_pose[i, 2, 0] = math.radians(14.0 * sw)    # Spine1 forward lean
        body_pose[i, 8, 1] = math.radians(22.0 * sw)    # Spine3 twist
        # L_Shoulder (joint 16 -> body_pose index 15): drop down & counterbalance back on strike
        body_pose[i, 15, 2] = math.radians(-52.0)
        body_pose[i, 15, 1] = math.radians(-28.0 - 20.0 * sw)
        # R_Shoulder (joint 17 -> body_pose index 16): clear high-guard -> full-reach cross outside torso silhouette
        body_pose[i, 16, 2] = math.radians(52.0 * (1.0 - sw) - 8.0 * sw)
        body_pose[i, 16, 1] = math.radians(22.0 + 62.0 * sw)
        body_pose[i, 18, 1] = math.radians(52.0 * (1.0 - sw))  # R_Elbow bends in guard, snaps straight on punch
        transl[i, 2] = 0.48 * sw
    np.savez(path, global_orient=global_orient, body_pose=body_pose, transl=transl, fps=np.array(fps))
    return path


def test_smpl_retarget_r6_and_r15_grounded_socket_locked(tmp_path):
    npz_path = _synthetic_smpl_punch_npz(str(tmp_path / "punch.npz"))
    motion = SR.load_smpl_motion(npz_path)
    assert motion["positions_22"].shape[1:] == (22, 3)

    clip_r6 = SR.retarget_smpl_to_clip(motion, rig="R6", name="SMPLPunchR6", backend="cpu", root=ROOT)
    r6_rig = C.load_rig("r6", ROOT)
    assert clip_r6["rig"] == "R6"
    assert clip_r6["source"]["retarget"] == "smpl22"
    rep = AV.score_clip(clip_r6, rig=r6_rig, root=ROOT)
    assert rep["hygiene"]["max_arm_detach_studs"] <= 0.28, rep["hygiene"]
    assert rep["hygiene"]["max_detach_studs"] <= 0.65, rep["hygiene"]
    assert rep["hygiene"]["ground_pen_max"] <= 0.08, rep["hygiene"]

    clip_r15 = SR.retarget_smpl_to_clip(motion, rig="R15", name="SMPLPunchR15", root=ROOT)
    assert clip_r15["rig"] == "R15"
    assert len(clip_r15["times"]) == len(clip_r6["times"])


def test_stylize_v2_socket_lock_splay_tighten_and_engine_hitstop():
    import action_director as AD  # noqa: PLC0415

    res = AD.direct_move({"prompt": "fast diagonal katana slash", "style": "aggressive"}, r6_backend="cpu", root=ROOT)
    clip = res["clip"]
    rig = C.load_rig("r6", ROOT)

    # Deliberately inject huge arm detach & outward splay to test v2 guards
    bad = copy.deepcopy(clip)
    for fr in bad["joints"]["Right Arm"]["frames"]:
        fr[4] = 1.15
    styled = ST.stylize_clip(bad, preset="action", rig=rig, root=ROOT, tighten_splay=True, hitstop_mode="engine")
    rep = AV.score_clip(styled, rig=rig, root=ROOT)
    assert rep["hygiene"]["max_arm_detach_studs"] <= 0.30, rep["hygiene"]

    ev_names = {e.get("name") for e in (styled.get("events") or [])}
    assert {"Hit", "HitstopStart", "HitstopEnd", "VFXImpact"}.issubset(ev_names)
    assert styled.get("combat_meta", {}).get("hitstop_mode") == "engine"
    assert styled["combat_meta"]["hitstop_frames"] >= 4


def test_hymotion_and_gvhmr_bridges_and_npz_retarget(tmp_path):
    h_env = HB.check_environment()
    g_env = GB.check_environment()
    assert h_env["schema"] == 1 and "gpu" in h_env
    assert g_env["schema"] == 1 and "checkpoints" in g_env

    npz_path = _synthetic_smpl_punch_npz(str(tmp_path / "gvhmr_mock.npz"), n=28)
    out_clip = str(tmp_path / "GVHMRMock.clip.json")
    rep = GB.convert_hmr4d_to_clip(npz_path, out_clip, rig="R6", backend="cpu", root=ROOT)
    assert rep["status"] == "pass"
    assert os.path.isfile(out_clip)


def test_make_orchestrator_tournament_from_video_and_strict_guard(tmp_path):
    # 1. Multi-candidate tournament on direct combat path
    make_tour = str(tmp_path / "TourPunch.make.json")
    rep_t = MO.run_make(
        "TourPunchV32",
        "fast uppercut punch",
        category="combat",
        skip_tools=["dossier", "block", "sheet", "look", "picks"],
        why="v32 tournament test",
        engine="direct",
        candidates=2,
        polish_rounds=1,
        out_path=make_tour,
        root=ROOT,
    )
    assert rep_t["status"] == "pass", rep_t
    t_info = rep_t["provenance"].get("tournament")
    assert t_info is not None and t_info["count"] == 2
    g_strict = PG.check_provenance("TourPunchV32", make_path=make_tour, strict=True, root=ROOT)
    assert g_strict["status"] == "pass", g_strict

    # Strict guard rejects missing ledger
    g_missing = PG.check_provenance("DoesNotExistV32", strict=True, root=ROOT)
    assert g_missing["status"] == "fail" and "[STRICT]" in g_missing["failures"][0]

    # 2. --from-video SMPL path end-to-end through make_orchestrator
    npz_vid = _synthetic_smpl_punch_npz(str(tmp_path / "vid_smpl.npz"), n=48, fps=60.0)
    make_vid = str(tmp_path / "VidPunch.make.json")
    rep_v = MO.run_make(
        "VidPunchV32",
        "mocap punch reference",
        category="combat",
        from_video=npz_vid,
        skip_tools=["dossier", "block", "sheet", "look", "picks"],
        why="v32 from-video mocap test",
        polish_rounds=1,
        out_path=make_vid,
        root=ROOT,
    )
    assert rep_v["status"] == "pass", rep_v
    assert "mocap" in rep_v["provenance"]["tools_executed"]


def test_route_card_sync():
    rep = RC.check(root=ROOT)
    assert rep["status"] == "pass", rep["problems"]


def test_full3d_tumble_retargets_360_roll_without_clamp(tmp_path):
    n = 36
    global_orient = np.zeros((n, 3), dtype=float)
    body_pose = np.zeros((n, 21, 3), dtype=float)
    transl = np.zeros((n, 3), dtype=float)
    transl[:, 1] = 0.96
    for i in range(n):
        u = i / float(n - 1)
        # Full 360-deg forward somersault pitch + tucked knees/arms + 2m forward dive
        global_orient[i, 0] = 2.0 * math.pi * u
        body_pose[i, 0, 0] = -1.1 * math.sin(math.pi * u)  # L_Hip tuck
        body_pose[i, 1, 0] = -1.1 * math.sin(math.pi * u)  # R_Hip tuck
        body_pose[i, 15, 2] = math.radians(-50.0)
        body_pose[i, 16, 2] = math.radians(50.0)
        transl[i, 2] = 2.0 * u
        transl[i, 1] = 0.96 - 0.35 * math.sin(math.pi * u)
    p = str(tmp_path / "roll360.npz")
    np.savez(p, global_orient=global_orient, body_pose=body_pose, transl=transl, fps=np.array(30.0))
    motion = SR.load_smpl_motion(p)
    clip = SR.retarget_smpl_to_clip(motion, rig="R6", name="Roll360Test", root=ROOT)
    assert clip["source"].get("full3d_tumble") is True
    rig = C.load_rig("r6", ROOT)
    wf = C.world_frames(clip, rig)
    # Torso +Y axis must actually invert (< -0.5) mid-roll rather than stopping at +50 deg!
    min_up_y = min(float(f["Torso"][1, 1]) for f in wf)
    assert min_up_y < -0.5, f"torso failed to invert in 360 roll (min_up_y={min_up_y})"
    m = C.metrics(clip, rig)
    assert not any("ground penetration" in prob for prob in m["problems"]), m["problems"]


