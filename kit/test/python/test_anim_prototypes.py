"""M2 prototype suite: bundle integrity, multi-evaluator gates, dossier regression, FK parity & CPU smoke."""

import json
import math
import os
import sys
from pathlib import Path

import numpy as np
import pytest
import pytest

torch = pytest.importorskip("torch")

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.abspath(os.path.join(HERE, "..", "..", ".."))
sys.path.insert(0, os.path.join(ROOT, "kit", "anim"))
os.chdir(ROOT)

import action_director as AD  # noqa: E402
import anim_vision as AV  # noqa: E402
import clip as C  # noqa: E402
import in_hand as IH  # noqa: E402
import loved_lib as LL  # noqa: E402
import motion_critic as MC  # noqa: E402
import owner_judge as OJ  # noqa: E402
import proc_dossier as PD  # noqa: E402
import proc_gates as PG  # noqa: E402
import r6_loco_synth as RLS  # noqa: E402
import r6_traj_opt as RTO  # noqa: E402
import route_card as RC  # noqa: E402
import smpl_retarget as SR  # noqa: E402
import validate_r6 as VR  # noqa: E402

PROTO_ROOT = Path(ROOT) / "build" / "prototypes"
APPROACHES = ("approach_a", "approach_b", "approach_c")
CATEGORIES = (
    ("dodge_roll", "acrobatic"),
    ("locomotion", "locomotion"),
    ("combat_melee", "combat"),
    ("acrobatic", "acrobatic"),
    ("idle_emote", "idle_emote"),
)
R6_JOINTS = ("Torso", "Head", "Right Arm", "Left Arm", "Right Leg", "Left Leg")
PROTOTYPE_CASES = [
    (approach, clip_name, category)
    for approach in APPROACHES
    for clip_name, category in CATEGORIES
]


@pytest.fixture(scope="module")
def r6_rig():
    return C.load_rig("R6", root=ROOT)


@pytest.fixture(scope="module")
def oj_model():
    return OJ.load()


def _assert_canonical_r6_clip(clip_data: dict) -> None:
    assert str(clip_data.get("rig") or "").upper() == "R6"
    assert float(clip_data["fps"]) == 60.0
    times = clip_data["times"]
    assert isinstance(times, list) and len(times) >= 20
    assert all(isinstance(t, (int, float)) and math.isfinite(t) for t in times)
    assert all(times[i] < times[i + 1] for i in range(len(times) - 1))

    joints = clip_data["joints"]
    assert set(joints.keys()) == set(R6_JOINTS)
    n = len(times)
    for jname in R6_JOINTS:
        jentry = joints[jname]
        assert isinstance(jentry, dict) and isinstance(jentry.get("frames"), list)
        frames = jentry["frames"]
        assert len(frames) == n
        for pose in frames:
            assert len(pose) == 7
            assert all(isinstance(v, (int, float)) and math.isfinite(v) for v in pose)
            qnorm = math.sqrt(sum(float(pose[k]) ** 2 for k in range(4)))
            assert 0.995 <= qnorm <= 1.005

    if "root" in clip_data and clip_data["root"] is not None:
        root_track = clip_data["root"]
        assert len(root_track) == n
        for rpose in root_track:
            assert len(rpose) == 7
            assert all(isinstance(v, (int, float)) and math.isfinite(v) for v in rpose)
            qnorm = math.sqrt(sum(float(rpose[k]) ** 2 for k in range(4)))
            assert 0.995 <= qnorm <= 1.005


def test_prototype_bundle_layout_and_canonical_clip_schema():
    smpl_cache_dir = PROTO_ROOT / "smpl_cache"
    assert smpl_cache_dir.is_dir(), f"Missing SMPL cache directory: {smpl_cache_dir}"
    for clip_name, _ in CATEGORIES:
        npz_path = smpl_cache_dir / f"{clip_name}.npz"
        assert npz_path.is_file() and npz_path.stat().st_size > 1024
        with np.load(npz_path) as data:
            assert "rot6d" in data and "transl" in data and "fps" in data

    for approach, clip_name, cat in PROTOTYPE_CASES:
        bundle_dir = PROTO_ROOT / approach / clip_name
        assert bundle_dir.is_dir(), f"Missing prototype directory: {bundle_dir}"

        clip_path = bundle_dir / f"{clip_name}.clip.json"
        gif_path = bundle_dir / "review.gif"
        strip_path = bundle_dir / "review_strip.png"
        vision_path = bundle_dir / "vision.png"

        for p in (clip_path, gif_path, strip_path, vision_path):
            assert p.is_file() and p.stat().st_size > 1024, f"Missing or empty artifact: {p}"

        assert gif_path.read_bytes()[:6] in (b"GIF87a", b"GIF89a"), f"Invalid GIF header: {gif_path}"
        assert strip_path.read_bytes()[:8] == b"\x89PNG\r\n\x1a\n", f"Invalid PNG header: {strip_path}"
        assert vision_path.read_bytes()[:8] == b"\x89PNG\r\n\x1a\n", f"Invalid PNG header: {vision_path}"

        clip_data = C.load_clip(str(clip_path))
        _assert_canonical_r6_clip(clip_data)

        src = clip_data.get("source") or {}
        assert src.get("category") == cat
        if approach == "approach_a":
            assert src.get("approach") == "approach_a"
            assert src.get("retarget") == "smpl22"
        elif approach == "approach_b":
            assert src.get("kind") in ("action_director", "r6_loco_synth")
        elif approach == "approach_c":
            assert src.get("approach") == "approach_c"
            assert src.get("engine") == "r6_traj_opt"


@pytest.mark.parametrize("approach,clip_name,category", PROTOTYPE_CASES)
def test_all_15_prototypes_pass_evaluators_and_gates(
    approach: str, clip_name: str, category: str, r6_rig, oj_model
):
    clip_path = PROTO_ROOT / approach / clip_name / f"{clip_name}.clip.json"
    clip_data = C.load_clip(str(clip_path))

    av = AV.score_clip(
        clip_data,
        rig=r6_rig,
        category=category,
        root=ROOT,
        clip_name=f"{approach}_{clip_name}",
    )
    assert av["gate"] == "PASS", f"{approach}/{clip_name} anim_vision failed: {av['flags']}"
    assert float(av["overall"]) >= 72.0
    assert av["flags"] == []

    vr = VR.validate_clip(clip_data, rig=r6_rig, root=ROOT, category=category)
    assert vr["pass"] is True, f"{approach}/{clip_name} validate_r6 failed: {vr['problems']}"
    assert vr["problems"] == []

    # In-memory only: never invoke metrics.main() on build/prototypes/ (would write .metrics.json sidecars)
    cm = C.metrics(AV._clip_for_metrics(clip_data, len(clip_data["times"])), r6_rig)
    assert cm["problems"] == [], f"{approach}/{clip_name} clip.metrics failed: {cm['problems']}"
    _, ih_msg = IH.gate(clip_data)
    assert ih_msg is None, f"{approach}/{clip_name} in_hand.gate failed: {ih_msg}"

    pg = PG.check(clip_data, category=category)
    assert pg["pass"] is True, f"{approach}/{clip_name} proc_gates failed: {pg}"

    oj_sc = float(OJ.score(clip_data, model=oj_model))
    art_cost, _ = OJ.artifacts(clip_data, model=oj_model)
    assert 0.0 <= oj_sc <= 1.0 and math.isfinite(oj_sc)
    assert 0.0 <= float(art_cost) <= 0.35

    mc_sc = float(MC.score(clip_data, rig=r6_rig))
    assert 0.0 <= mc_sc <= 1.0 and math.isfinite(mc_sc)
    if approach in ("approach_a", "approach_c"):
        # Per pipeline_guard.py:160, motion_critic >= 0.50 applies to SMPL/traj-opt clips;
        # Approach B parametric R6 curves are exempt.
        assert mc_sc >= 0.50, f"{approach}/{clip_name} motion_critic too low: {mc_sc}"


def test_dodgeroll_prototypes_pass_dossier_and_beat_defective_baseline(r6_rig):
    dos = PD.require("dodgeroll")
    baseline_path = Path(ROOT) / "kit" / "test" / "fixtures" / "defective_DodgeRoll_baseline.clip.json"
    baseline_clip = C.load_clip(str(baseline_path))

    base_av = AV.score_clip(baseline_clip, rig=r6_rig, category="acrobatic", root=ROOT, clip_name="baseline_DodgeRoll")
    assert base_av["gate"] == "FAIL"
    assert len(base_av["flags"]) >= 1

    base_vr = VR.validate_clip(baseline_clip, rig=r6_rig, root=ROOT, category="acrobatic")
    assert base_vr["pass"] is False

    base_dos = PD.check(baseline_clip, dos)
    assert base_dos["pass"] is False

    for approach in APPROACHES:
        clip_path = PROTO_ROOT / approach / "dodge_roll" / "dodge_roll.clip.json"
        clip_data = C.load_clip(str(clip_path))
        dos_res = PD.check(clip_data, dos)
        assert dos_res["pass"] is True, f"{approach}/dodge_roll failed dossier: {dos_res['checks']}"
        assert len(dos_res["checks"]) == 12
        assert all(v["pass"] for v in dos_res["checks"].values())

        av = AV.score_clip(clip_data, rig=r6_rig, category="acrobatic", root=ROOT, clip_name=f"{approach}_dodge_roll")
        assert float(av["overall"]) > float(base_av["overall"]) + 30.0

    if LL.available():
        ref, _, _ = LL.loved_clip("s15259391918_6")
        for approach in APPROACHES:
            clip_data = C.load_clip(str(PROTO_ROOT / approach / "dodge_roll" / "dodge_roll.clip.json"))
            cmp_res = AV.compare_to_reference(clip_data, ref)
            assert math.isfinite(float(cmp_res["score"])) and float(cmp_res["score"]) > 0.0


@pytest.mark.parametrize(
    "rel_clip_path,expect_root",
    [
        ("build/prototypes/approach_c/dodge_roll/dodge_roll.clip.json", True),
        ("build/prototypes/approach_b/locomotion/locomotion.clip.json", False),
    ],
)
def test_r6_traj_opt_fk_parity_with_world_frames(rel_clip_path: str, expect_root: bool, r6_rig):
    clip_data = C.load_clip(os.path.join(ROOT, rel_clip_path))
    has_root = "root" in clip_data and clip_data["root"] is not None
    assert has_root is expect_root

    n = len(clip_data["times"])
    R_arr = np.zeros((n, 6, 3, 3), dtype=np.float64)
    P_arr = np.zeros((n, 6, 3), dtype=np.float64)
    for k, jname in enumerate(RTO.JOINTS):
        frames = clip_data["joints"][jname]["frames"]
        for t in range(n):
            pose = frames[t]
            R_arr[t, k] = C.quat_mat(pose[:4])
            P_arr[t, k] = pose[4:7]

    root_mat = None
    if has_root:
        rm = np.broadcast_to(np.eye(4, dtype=np.float64), (n, 4, 4)).copy()
        for t, rp in enumerate(clip_data["root"]):
            rm[t, :3, :3] = C.quat_mat(rp[:4])
            rm[t, :3, 3] = rp[4:7]
        root_mat = torch.from_numpy(rm)

    with torch.no_grad():
        world_mats, _ = RTO.fk_r6_torch(
            torch.from_numpy(R_arr),
            torch.from_numpy(P_arr),
            root_mat=root_mat,
            rig=r6_rig,
        )

    ref_frames = C.world_frames(clip_data, r6_rig)
    max_err = 0.0
    for t in range(n):
        for part, wf_mat in ref_frames[t].items():
            diff = np.max(np.abs(world_mats[part][t].cpu().numpy() - wf_mat))
            if diff > max_err:
                max_err = float(diff)
    assert max_err < 1e-12, f"fk_r6_torch parity error {max_err} >= 1e-12 on {rel_clip_path}"


def test_approaches_abc_fast_cpu_generation_smoke(r6_rig):
    # Approach A (CPU SMPL retarget)
    motion_a = SR.load_smpl_motion(os.path.join(ROOT, "build", "prototypes", "smpl_cache", "dodge_roll.npz"))
    clip_a = SR.retarget_smpl_to_clip(
        motion_a, rig="R6", fps=30.0, name="SmokeApproachA", loop=False, keep_root_motion=True, backend="cpu", root=ROOT
    )
    _assert_canonical_r6_clip(clip_a)
    assert VR.validate_clip(clip_a, rig=r6_rig, root=ROOT, category="acrobatic")["pass"] is True
    assert AV.score_clip(clip_a, rig=r6_rig, category="acrobatic", root=ROOT, clip_name="SmokeA")["gate"] == "PASS"

    # Approach B (CPU native R6 synthesis + locomotion)
    res_b = AD.direct_move("dodge roll", r6_backend="cpu", root=ROOT)
    clip_b = res_b["clip"]
    _assert_canonical_r6_clip(clip_b)
    assert VR.validate_clip(clip_b, rig=r6_rig, root=ROOT, category="acrobatic")["pass"] is True
    assert AV.score_clip(clip_b, rig=r6_rig, category="acrobatic", root=ROOT, clip_name="SmokeB")["gate"] == "PASS"

    clip_b_loco = RLS.synthesize_locomotion("fast_sprint")
    _assert_canonical_r6_clip(clip_b_loco)
    assert VR.validate_clip(clip_b_loco, rig=r6_rig, root=ROOT, category="locomotion")["pass"] is True
    assert AV.score_clip(clip_b_loco, rig=r6_rig, category="locomotion", root=ROOT, clip_name="SmokeBLoco")["gate"] == "PASS"

    # Approach C (CPU differentiable trajectory optimization)
    clip_c = RTO.optimize_from_smpl(
        os.path.join(ROOT, "build", "prototypes", "smpl_cache", "idle_emote.npz"),
        name="SmokeApproachC",
        category="idle_emote",
        stage1_steps=30,
        stage2_steps=10,
        device="cpu",
        seed=0,
        root=ROOT,
    )
    _assert_canonical_r6_clip(clip_c)
    assert (clip_c.get("source") or {}).get("engine") == "r6_traj_opt"
    assert VR.validate_clip(clip_c, rig=r6_rig, root=ROOT, category="idle_emote")["pass"] is True
    assert AV.score_clip(clip_c, rig=r6_rig, category="idle_emote", root=ROOT, clip_name="SmokeC")["gate"] == "PASS"


def test_routes_json_traj_opt_registered_and_comparison_summary_consistent(r6_rig, oj_model):
    routes = json.loads((Path(ROOT) / "kit" / "knowledge" / "routes.json").read_text(encoding="utf-8"))
    traj_opt = routes["anim"]["registry"]["traj-opt"]
    assert traj_opt["tools"] == ["kit/anim/r6_traj_opt.py"]
    assert traj_opt["fixture"] == "kit/test/python/test_anim_prototypes.py"
    assert traj_opt["status"] == "active"

    rc = RC.check(root=ROOT)
    assert rc["status"] == "pass"
    assert rc["problems"] == []

    summary_path = PROTO_ROOT / "comparison_summary.json"
    assert summary_path.is_file() and summary_path.stat().st_size > 1000
    summary = json.loads(summary_path.read_text(encoding="utf-8"))
    assert summary["schema"] == 1
    assert summary["categories"] == [c for c, _ in CATEGORIES]
    assert summary["baseline"]["metrics"]["anim_vision"]["gate"] == "FAIL"
    assert summary["baseline"]["metrics"]["validate_r6"]["pass"] is False

    for approach in APPROACHES:
        assert summary["summary_stats"]["by_approach"][approach]["all_gates_pass"] is True
        for clip_name, cat in CATEGORIES:
            entry = summary["approaches"][approach]["clips"][clip_name]
            clip_data = C.load_clip(os.path.join(ROOT, entry["clip_path"]))
            live_av = AV.score_clip(clip_data, rig=r6_rig, category=cat, root=ROOT, clip_name=clip_name)
            live_vr = VR.validate_clip(clip_data, rig=r6_rig, root=ROOT, category=cat)
            live_oj_cost, _ = OJ.artifacts(clip_data, model=oj_model)
            assert abs(entry["anim_vision"]["overall"] - round(float(live_av["overall"]), 2)) <= 0.02
            assert entry["anim_vision"]["gate"] == live_av["gate"]
            assert entry["validate_r6"]["pass"] is live_vr["pass"]
            assert abs(entry["owner_judge"]["artifact_cost"] - round(float(live_oj_cost), 4)) <= 1e-4
