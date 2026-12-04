"""v3.4 tests for real motion sources, ONNX MotionBricks, R6-slide video mocap, OBB/bar collide, and honest motion_critic."""
from __future__ import annotations

import copy
import json
import math
import os
import subprocess
import sys

import numpy as np
import pytest

ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", "..", ".."))
ANIM_DIR = os.path.join(ROOT, "kit", "anim")
if ANIM_DIR not in sys.path:
    sys.path.insert(0, ANIM_DIR)

import clip as C  # noqa: E402
import collide as K  # noqa: E402
import loved_r6_adapt as LA  # noqa: E402
import motion_critic as MC  # noqa: E402
import motionbricks_bridge as MB  # noqa: E402
import video_mocap as VM  # noqa: E402

R6_JOINTS = ("Torso", "Head", "Right Arm", "Left Arm", "Right Leg", "Left Leg")


def _make_r6_pose_clip(
    joint_specs: dict[str, tuple[tuple[float, float, float], tuple[float, float, float]]] | None = None,
    *,
    n_frames: int = 20,
    fps: int = 60,
    name: str = "SynthR6",
    preview_bar: list[float] | None = None,
) -> dict:
    specs = joint_specs or {}
    times = [round(i / float(fps), 6) for i in range(n_frames)]
    joints = {}
    for j in R6_JOINTS:
        eul, pos = specs.get(j, ((0.0, 0.0, 0.0), (0.0, 0.0, 0.0)))
        q = C.mat_quat(C.euler_mat(eul))
        fr = [round(float(v), 6) for v in q] + [round(float(v), 5) for v in pos]
        joints[j] = {"frames": [list(fr) for _ in range(n_frames)]}
    out = {
        "schema": 1,
        "name": name,
        "rig": "R6",
        "fps": fps,
        "duration": times[-1],
        "loop": False,
        "priority": "Action",
        "joints": joints,
        "times": times,
        "events": [],
    }
    if preview_bar is not None:
        out["preview_bar"] = list(preview_bar)
    return out


def _make_synthetic_landmarks(n_frames: int = 24, *, bent: bool = True) -> np.ndarray:
    """Build synthetic 33-joint MediaPipe landmarks (meters, Y-up, +Z forward) with straight or bent limbs."""
    pts = np.zeros((n_frames, 33, 3), dtype=float)
    MP = VM.MP
    for i in range(n_frames):
        u = math.sin(math.pi * i / max(n_frames - 1, 1)) if bent else 0.0
        # Torso & head
        pts[i, MP["l_hip"]] = [-0.11, 0.95, 0.0]
        pts[i, MP["r_hip"]] = [0.11, 0.95, 0.0]
        pts[i, MP["l_shoulder"]] = [-0.19, 1.42, 0.0]
        pts[i, MP["r_shoulder"]] = [0.19, 1.42, 0.0]
        pts[i, MP["nose"]] = [0.0, 1.66, 0.10]
        pts[i, MP["l_ear"]] = [-0.07, 1.65, 0.02]
        pts[i, MP["r_ear"]] = [0.07, 1.65, 0.02]

        # Arms: straight down vs ~100-deg bent elbows punching forward
        pts[i, MP["r_elbow"]] = [0.22, 1.14, 0.04 * u]
        pts[i, MP["r_wrist"]] = [0.22 - 0.05 * u, 0.86 + 0.30 * u, 0.28 * u]
        pts[i, MP["l_elbow"]] = [-0.22, 1.14, 0.04 * u]
        pts[i, MP["l_wrist"]] = [-0.22 + 0.05 * u, 0.86 + 0.30 * u, 0.28 * u]

        # Legs: straight down vs ~95-deg bent knees
        pts[i, MP["r_knee"]] = [0.11, 0.50 + 0.05 * u, 0.26 * u]
        pts[i, MP["r_ankle"]] = [0.11, 0.06 + 0.14 * u, -0.10 * u]
        pts[i, MP["r_heel"]] = [0.11, 0.02 + 0.14 * u, -0.14 * u]
        pts[i, MP["r_foot"]] = [0.11, 0.02 + 0.14 * u, 0.04 - 0.05 * u]

        pts[i, MP["l_knee"]] = [-0.11, 0.50 + 0.05 * u, 0.26 * u]
        pts[i, MP["l_ankle"]] = [-0.11, 0.06 + 0.14 * u, -0.10 * u]
        pts[i, MP["l_heel"]] = [-0.11, 0.02 + 0.14 * u, -0.14 * u]
        pts[i, MP["l_foot"]] = [-0.11, 0.02 + 0.14 * u, 0.04 - 0.05 * u]
    return pts


# ---------------------------------------------------------------------------
# 1. loved_r6_adapt.py
# ---------------------------------------------------------------------------


def test_loved_r6_adapt_indexes_315_plus_and_retrieves_cleanly():
    idx = LA.load_loved_index(root=ROOT)
    assert len(idx) >= 315, f"Expected >= 315 native loved R6 clips, got {len(idx)}"

    combat_hits = LA.retrieve_loved_clips("punch combo", category="combat", top_k=5, root=ROOT)
    assert len(combat_hits) == 5
    assert combat_hits[0]["score"] >= 0.5
    assert combat_hits[0]["category"] == "combat"

    climb_hits = LA.retrieve_loved_clips("ledge climb hang", top_k=5, root=ROOT)
    assert len(climb_hits) == 5
    assert any("ledge" in h["name"].lower() or "climb" in h["name"].lower() for h in climb_hits[:2])


def test_loved_r6_adapt_preserves_slides_mirror_tempo_and_cli(tmp_path):
    base = LA.adapt_loved_clip("combat punch", "LovedPunchBase", style="proper", mirror=False, tempo=1.0, category="combat", root=ROOT)
    fast_mir = LA.adapt_loved_clip("combat punch", "LovedPunchMir", style="snappy", mirror=True, tempo=1.25, category="combat", root=ROOT)

    assert base["rig"] == "R6"
    assert base["fps"] == 60
    assert base["source"]["engine"] == "loved_r6_adapt"
    assert base["source"]["adapted_from"]["id"]
    assert base["source"]["quality_tier"] == "tier1_loved_r6"
    assert all(j in base["joints"] for j in R6_JOINTS)

    # Real loved R6 clips carry non-trivial Moon Animator limb slides
    arm_slides = [
        float(np.linalg.norm(f[4:7]))
        for j in ("Right Arm", "Left Arm")
        for f in base["joints"][j]["frames"]
    ]
    assert max(arm_slides) > 0.15, f"Expected real loved limb slides preserved, max={max(arm_slides)}"

    # Tempo > 1 + snappy shortens duration cleanly, mirror swaps handedness
    assert fast_mir["duration"] < base["duration"]
    assert fast_mir["source"]["mirror"] is True
    assert fast_mir["joints"]["Right Arm"]["frames"] != base["joints"]["Right Arm"]["frames"]

    # Single-line JSON CLI check
    out_p = tmp_path / "LovedCli.clip.json"
    proc = subprocess.run(
        [sys.executable, os.path.join(ANIM_DIR, "loved_r6_adapt.py"), "adapt", "ledge climb", "--name", "CliClimb", "--out", str(out_p)],
        cwd=ROOT,
        capture_output=True,
        text=True,
        check=True,
    )
    lines = [ln for ln in proc.stdout.strip().splitlines() if ln.strip()]
    assert len(lines) == 1, f"CLI must emit single-line JSON, got {len(lines)} lines"
    payload = json.loads(lines[0])
    assert payload["status"] == "pass"
    assert out_p.is_file()


# ---------------------------------------------------------------------------
# 2. motionbricks_bridge.py — REAL local ONNX inference
# ---------------------------------------------------------------------------


def test_motionbricks_real_onnx_inbetween_and_chain():
    model_path = MB.find_soma_onnx(root=ROOT)
    assert model_path is not None and os.path.isfile(model_path), "Local mmm_v6_soma_fp32.onnx must be present"

    clip_a = LA.adapt_loved_clip("combat punch", "MbClipA", category="combat", root=ROOT)
    clip_b = LA.adapt_loved_clip("ledge hang", "MbClipB", category="acrobatic", root=ROOT)

    trans = MB.inbetween_r6_clips(clip_a, clip_b, n_frames=24, root=ROOT)
    assert trans["rig"] == "R6"
    assert trans["fps"] == 60
    assert len(trans["times"]) == 24
    assert trans["source"]["onnx_used"] is True
    assert trans["source"]["quality_tier"] == "tier2_local_neural"
    assert trans["source"]["engine"] == "motionbricks"
    assert trans["source"]["soma_frames_30hz"] >= 18

    # Endpoints must match clip_a[-1] and clip_b[0] with zero pop
    for j in R6_JOINTS:
        fr = np.asarray(trans["joints"][j]["frames"], dtype=float)
        assert np.isfinite(fr).all()
        assert np.allclose(fr[0, 4:7], np.asarray(clip_a["joints"][j]["frames"][-1][4:7], dtype=float), atol=1e-4)
        assert np.allclose(fr[-1, 4:7], np.asarray(clip_b["joints"][j]["frames"][0][4:7], dtype=float), atol=1e-4)

    chained = MB.synthesize_r6_transition(clip_a, clip_b, n_frames=24, name="MbChained", chain=True, root=ROOT)
    assert chained["source"]["onnx_used"] is True
    assert chained["source"]["quality_tier"] == "tier2_local_neural"
    assert chained["source"]["chained"] is True
    assert chained["fps"] == 60
    assert chained["duration"] > clip_a["duration"] + clip_b["duration"] * 0.5


# ---------------------------------------------------------------------------
# 3. video_mocap.py — Calibrated R6-Slide Translation
# ---------------------------------------------------------------------------


def test_video_mocap_r6_slide_translation_bends_and_contacts():
    rig = C.load_rig("R6", root=ROOT)
    lm_straight = _make_synthetic_landmarks(24, bent=False)
    lm_bent = _make_synthetic_landmarks(24, bent=True)

    bends_str = VM.extract_landmark_bend_angles(lm_straight)
    bends_bnt = VM.extract_landmark_bend_angles(lm_bent)
    assert float(bends_str["right_elbow_deg"].max()) < 10.0
    assert float(bends_bnt["right_elbow_deg"].max()) > 75.0
    assert float(bends_bnt["right_knee_deg"].max()) > 75.0

    clip_bent = _make_r6_pose_clip(n_frames=24, fps=60, name="BentMocap")
    VM.apply_r6_slide_translation(clip_bent, rig, root=ROOT, landmarks=lm_bent, category="combat", contact_anchor={"mode": "floor"})

    meta = clip_bent["source"]["r6_slide_translation"]
    assert meta["applied"] is True
    assert meta["contact_anchor_mode"] == "floor"

    # Bent elbows slide R6 arms inward (-X for Right Arm, +X for Left Arm) and forward (-Z)
    mid = 12
    r_arm_p = clip_bent["joints"]["Right Arm"]["frames"][mid][4:7]
    l_arm_p = clip_bent["joints"]["Left Arm"]["frames"][mid][4:7]
    assert r_arm_p[0] < -0.10 and r_arm_p[2] < -0.15, f"Right Arm should slide inward/forward, got {r_arm_p}"
    assert l_arm_p[0] > 0.10 and l_arm_p[2] < -0.15, f"Left Arm should slide inward/forward, got {l_arm_p}"

    # Bent knees slide R6 legs +Y (up) and -Z (forward) within r6_vocab p90 bounds
    r_leg_p = clip_bent["joints"]["Right Leg"]["frames"][mid][4:7]
    assert r_leg_p[1] > 0.20 and r_leg_p[2] < -0.20, f"Right Leg should slide +Y/-Z on knee bend, got {r_leg_p}"
    bounds = VM._load_r6_vocab_slide_bounds("combat", root=ROOT)
    assert float(np.linalg.norm(r_arm_p)) <= bounds["Right Arm"][2] + 1e-3
    assert float(np.linalg.norm(r_leg_p)) <= bounds["Right Leg"][2] + 1e-3

    # Bar contact anchoring pulls hands tightly toward bar_stage
    bar_clip = _make_r6_pose_clip(
        {
            "Right Arm": ((180.0, 0.0, 0.0), (0.0, 0.0, 0.0)),
            "Left Arm": ((180.0, 0.0, 0.0), (0.0, 0.0, 0.0)),
        },
        n_frames=16,
        fps=60,
        name="BarAnchorTest",
        preview_bar=[0.0, 5.20, 0.25],
    )
    before_bar = K.check_prop_bar_contact(bar_clip, rig)
    VM.apply_r6_slide_translation(bar_clip, rig, root=ROOT, contact_anchor={"bar_stage": [0.0, 5.20, 0.25]})
    after_bar = K.check_prop_bar_contact(bar_clip, rig)
    assert after_bar["max_hand_bar_err"] < before_bar["max_hand_bar_err"]
    assert after_bar["hands_passed"] is True


# ---------------------------------------------------------------------------
# 4. collide.py — Real 3D OBB Torso-vs-Limb & Prop/Bar Collision Gate
# ---------------------------------------------------------------------------


def test_collide_torso_limb_obb_catches_leg_jab_and_arm_slice():
    rig = C.load_rig("R6", root=ROOT)

    # Clean rest, clean overhead raise, and clean 85-deg FK hip bend must ALL pass
    for specs in (
        {},
        {"Right Arm": ((180.0, 0.0, 0.0), (0.0, 0.0, 0.0)), "Left Arm": ((180.0, 0.0, 0.0), (0.0, 0.0, 0.0))},
        {"Right Leg": ((85.0, 0.0, 0.0), (0.0, 0.0, 0.0)), "Left Leg": ((85.0, 0.0, 0.0), (0.0, 0.0, 0.0))},
    ):
        clean = _make_r6_pose_clip(specs, n_frames=12)
        res = K.check_torso_limb_obb(clean, rig, max_depth=0.14)
        assert res["passed"] is True, f"Clean pose failed OBB: {res}"
        assert res["worst_depth"] <= 0.02

    # Leg jabbed 0.29 st UP into Torso MUST be caught!
    jab_clip = _make_r6_pose_clip({"Right Leg": ((0.0, 0.0, 0.0), (0.0, 0.29, 0.0))}, n_frames=12)
    jab_res = K.check_torso_limb_obb(jab_clip, rig, max_depth=0.14)
    assert jab_res["passed"] is False
    assert jab_res["worst_limb"] == "Right Leg"
    assert jab_res["worst_depth"] >= 0.27

    # Arm slicing through Torso MUST be caught!
    slice_clip = _make_r6_pose_clip({"Right Arm": ((0.0, 0.0, -55.0), (0.0, 0.0, 0.0))}, n_frames=12)
    slice_res = K.check_torso_limb_obb(slice_clip, rig, max_depth=0.14)
    assert slice_res["passed"] is False
    assert slice_res["worst_limb"] == "Right Arm"
    assert slice_res["worst_depth"] > 0.35


def test_collide_prop_bar_contact_catches_impale_and_hand_rip():
    rig = C.load_rig("R6", root=ROOT)

    # No bar -> cleanly skipped/passed
    no_bar = _make_r6_pose_clip(n_frames=10)
    r_none = K.check_prop_bar_contact(no_bar, rig)
    assert r_none["has_bar"] is False and r_none["passed"] is True

    # Clean hang: arms straight up (180 deg X -> hands sit at char Y=+1.9, Z=0.0 -> stage Y=4.9, Z=0.0)
    # Torso is at char Y=0.0 (top +1.0), Head at Y=+1.5 (top +2.0); raise arms slightly with +0.55Y slide so hands are at Y=+2.45 (stage 5.45), Z=-0.25 (stage +0.25)
    clean_hang = _make_r6_pose_clip(
        {
            "Right Arm": ((180.0, 0.0, 0.0), (0.0, 0.55, -0.25)),
            "Left Arm": ((180.0, 0.0, 0.0), (0.0, 0.55, -0.25)),
        },
        n_frames=12,
        preview_bar=[0.0, 5.45, 0.25],
    )
    r_ok = K.check_prop_bar_contact(clean_hang, rig)
    assert r_ok["has_bar"] is True
    assert r_ok["body_passed"] is True, r_ok
    assert r_ok["hands_passed"] is True, r_ok
    assert r_ok["passed"] is True
    assert r_ok["min_body_clearance"] > 0.10
    assert r_ok["max_hand_bar_err"] < 0.35

    # Bar impaling right through Torso center (char Y=0, Z=0 -> stage Y=3.0, Z=0.0)
    impale = copy.deepcopy(clean_hang)
    impale["preview_bar"] = [0.0, 3.0, 0.0]
    r_imp = K.check_prop_bar_contact(impale, rig)
    assert r_imp["passed"] is False
    assert r_imp["body_passed"] is False
    assert r_imp["min_body_clearance"] < 0.0

    # Hand ripped 0.90 st off the bar
    ripped = copy.deepcopy(clean_hang)
    ripped["joints"]["Right Arm"]["frames"][6][5] = -0.35
    r_rip = K.check_prop_bar_contact(ripped, rig)
    assert r_rip["passed"] is False
    assert r_rip["hands_passed"] is False
    assert r_rip["max_hand_bar_err"] > 0.35


# ---------------------------------------------------------------------------
# 5. motion_critic.py — Graveyard Negatives (made > 0) & Honest Sanity Penalty
# ---------------------------------------------------------------------------


def test_motion_critic_loads_graveyard_negatives_and_penalizes_broken_clips(tmp_path):
    rig = C.load_rig("R6", root=ROOT)

    # 5a. Verdicts loader reads real rejected names from assets/animations/verdicts.json
    rej = MC.rejected_verdict_names(root=ROOT)
    assert len(rej) >= 40
    assert "craftjab" in rej and "claymorelight1" in rej and "rigrun2" in rej

    # 5b. Trained critic.json now has real negative examples (made > 0)
    with open(MC.MODEL, encoding="utf-8") as fh:
        info = json.load(fh)
    assert info["counts"]["made"] > 0, f"Expected made > 0 in critic.json, got {info['counts']}"

    # 5c. Extra graveyard directory clips matching verdicts.json are ingested as ('made', name) with y=0
    grave_clip = _make_r6_pose_clip({"Right Arm": ((45.0, 0.0, 0.0), (0.0, 0.0, 0.0))}, n_frames=20, name="CraftJab")
    grave_path = tmp_path / "CraftJab.clip.json"
    grave_path.write_text(json.dumps(grave_clip), encoding="utf-8")
    _, y, src = MC.dataset(rig, synth_per=0, extra_rejected_dirs=[str(tmp_path)], root=ROOT)
    made_rows = [(i, s) for i, s in enumerate(src) if s[0] == "made"]
    assert len(made_rows) > 0
    assert any(s[1] == "CraftJab" and y[i] == 0.0 for i, s in made_rows)

    # 5d. Sanity penalty blocks bar-ripped/impaled clips from ever scoring high (e.g. 0.9365)
    bar_broken = LA.adapt_loved_clip("combat punch", "BarRipped", category="combat", root=ROOT)
    bar_broken["preview_bar"] = [0.0, 3.0, 0.0]  # impales Torso + hands far from bar
    det_bar = MC.score_detail(bar_broken, rig)
    assert det_bar["score"] <= 0.35, f"Bar-ripped/impaled clip scored too high: {det_bar}"
    assert any("bar_" in r for r in det_bar["reasons"])

    # 5e. Sanity penalty blocks severe torso-limb OBB leg-jab clip
    obb_broken = _make_r6_pose_clip({"Right Leg": ((0.0, 0.0, 0.0), (0.0, 0.30, 0.0))}, n_frames=30, name="LegJab")
    det_obb = MC.score_detail(obb_broken, rig)
    assert det_obb["score"] < 0.50
    assert any("severe_torso_limb_obb" in r for r in det_obb["reasons"])

    # 5f. Sanity penalty catches dead-flat mush (> 45% mush, 0% whip)
    n_m = 60
    mush = _make_r6_pose_clip(n_frames=n_m, fps=60, name="FlatMush")
    for i in range(n_m):
        # Constant 180 deg/s linear spin on Right Arm -> 100% mush, 0% whip!
        ang = 180.0 * (i / 60.0)
        mush["joints"]["Right Arm"]["frames"][i][:4] = [round(float(v), 6) for v in C.mat_quat(C.euler_mat((ang, 0.0, 0.0)))]
    det_mush = MC.score_detail(mush, rig)
    assert det_mush["spacing"]["mush_frac"] > 0.45
    assert det_mush["spacing"]["whip_frac"] == 0.0
    assert det_mush["score"] <= 0.45
    assert any("dead_flat_mush" in r for r in det_mush["reasons"])
