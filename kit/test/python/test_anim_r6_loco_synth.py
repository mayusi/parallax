import copy
import os
import sys

import pytest

ROOT_DIR = os.path.dirname(os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))))
ANIM_DIR = os.path.join(ROOT_DIR, "kit", "anim")
if ANIM_DIR not in sys.path:
    sys.path.insert(0, ANIM_DIR)

import anim_vision as AV  # noqa: E402
import clip as C  # noqa: E402
import r6_loco_synth as RLS  # noqa: E402
import strike as S  # noqa: E402


@pytest.mark.parametrize("preset", ["fast_sprint", "sprint", "run", "walk"])
def test_r6_loco_synth_presets_pass_metrics_and_vision(preset: str):
    r6 = C.load_rig("r6", root=ROOT_DIR)
    cl = RLS.synthesize_locomotion(preset, fps=60)
    assert cl["loop"] is True
    assert cl["rig"] == "R6"

    m = C.metrics(cl, r6)
    assert m["problems"] == [], f"{preset} metrics failed: {m['problems']}"

    # Exact loop closure across all joints
    for jn, track in cl["joints"].items():
        assert track["frames"][0] == pytest.approx(track["frames"][-1], abs=1e-4), jn

    rep = AV.score_clip(cl, r6, root=ROOT_DIR)
    assert rep["flags"] == [], f"{preset} vision flags: {rep['flags']}"
    assert rep["gate"] == "PASS", f"{preset} vision gate={rep['gate']} ({rep['overall']})"
    assert rep["hygiene"]["max_arm_splay"] <= 0.30
    assert rep["hygiene"]["max_hip_gap"] <= 0.35
    assert rep["hygiene"]["torso_limb_clip_depth"] == 0.0


def test_vision_flags_torso_limb_clip_arm_splay_and_hip_gap():
    r6 = C.load_rig("r6", root=ROOT_DIR)
    base = RLS.synthesize_locomotion("fast_sprint", fps=60)

    # 1. Inject chicken-wing arm splay (+75 deg outward roll on both arms)
    splayed = copy.deepcopy(base)
    q_r = S.frame_of(S.euler((0.0, 0.0, 75.0)))[:4]
    q_l = S.frame_of(S.euler((0.0, 0.0, -75.0)))[:4]
    for f_r, f_l in zip(splayed["joints"]["Right Arm"]["frames"], splayed["joints"]["Left Arm"]["frames"]):
        f_r[:4] = q_r
        f_l[:4] = q_l
    rep_splay = AV.score_clip(splayed, r6, root=ROOT_DIR)
    assert any(f.startswith("ARM_SPLAY") for f in rep_splay["flags"]), rep_splay["flags"]
    assert rep_splay["overall"] <= 66.0

    # 2. Inject leg stabbing up through Torso + hip gap
    stab = copy.deepcopy(base)
    for fr in stab["joints"]["Right Leg"]["frames"]:
        fr[5] += 0.95  # shove leg 0.95 studs upward into torso
    rep_stab = AV.score_clip(stab, r6, root=ROOT_DIR)
    assert any(f.startswith("HIP_HINGE_GAP") for f in rep_stab["flags"]), rep_stab["flags"]
    assert any(f.startswith("TORSO_LIMB_CLIP") for f in rep_stab["flags"]), rep_stab["flags"]
    assert rep_stab["overall"] <= 66.0
