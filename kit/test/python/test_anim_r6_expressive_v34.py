"""test_anim_r6_expressive_v34.py — Phase 2 verification for Moon-Animator / Loved-R6 expressiveness.

Proves without touching locked `pose_r6.py`:
  1. Bidirectional R6 limb sliding ("fake elbows & knees": inward -0.55..0 and outward 0..+1.15 st arms,
     -0.45..+0.95 st legs) in `ik_solver`, `pose_author`, and `r6_native_synth`.
  2. Zero >90 deg random shortest-arc unarmed arm-block roll flips + explicit `roll` / `elbow_hint` control
     and quaternion hemisphere continuity.
  3. True SLERP + sharp Battlegrounds easing (`expo_in`, `quint_in`, `back_out`, `expo_inout`, `quint_inout`)
     producing real hold-whip-hold contrast (>=40% holds, <=22% mush, sharp whips).
  4. Torso-lead + arm/head drag offsets (`lag >= 1f`) and subtle organic L/R asymmetry (`6-14 deg`) in `pose_author`.
  5. `legs="fk"` + world-contact hand anchoring (`world_contacts`) locking bar/floor hands `< 0.06 st` across
     every frame while Torso moves freely around the bar/floor.
  6. Authentic 9/10 `muay_thai_combo` archetype (3 hits: Lead Jab -> Heavy Rear Cross -> Lead Power Hook,
     real Battlegrounds arm thrust slides, ~1.22-1.24s duration, validate_r6 & anim_vision PASS).
"""
from __future__ import annotations

import math
import os
import sys

import numpy as np
import pytest

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.abspath(os.path.join(HERE, "..", "..", ".."))
ANIM_DIR = os.path.join(ROOT, "kit", "anim")
if ANIM_DIR not in sys.path:
    sys.path.insert(0, ANIM_DIR)

import anim_vision as AV  # noqa: E402
import clip as C  # noqa: E402
import collide as COL  # noqa: E402
import ik_solver as IK  # noqa: E402
import motion_core as MC  # noqa: E402
import pose_author as PA  # noqa: E402
import proc_dossier as PD  # noqa: E402
import r6_native_synth as RNS  # noqa: E402
import rig_schema as RS  # noqa: E402
import validate_r6 as VR  # noqa: E402


def _max_arm_roll_step_deg(clip: dict, arm: str, rig: dict | None = None) -> float:
    """Measure max frame-to-frame PURE roll/twist step (deg) around the arm's longitudinal Y axis
    via exact swing-twist decomposition in world space (eliminates swing crosstalk)."""
    rig_obj = rig or C.load_rig("R6", root=ROOT)
    wf = C.world_frames(clip, rig_obj)
    Rs = [fr[arm][:3, :3] for fr in wf]
    worst = 0.0
    for i in range(1, len(Rs)):
        y0, y1 = Rs[i - 1][:, 1], Rs[i][:, 1]
        v = np.cross(y0, y1)
        s = float(np.linalg.norm(v))
        c = float(np.clip(np.dot(y0, y1), -1.0, 1.0))
        if s > 1e-8:
            ax = v / s
            a = math.atan2(s, c)
            x, y, z = ax
            cs, sn, t = math.cos(a), math.sin(a), 1.0 - math.cos(a)
            R_sw = np.array(
                [
                    [t * x * x + cs, t * x * y - sn * z, t * x * z + sn * y],
                    [t * x * y + sn * z, t * y * y + cs, t * y * z - sn * x],
                    [t * x * z - sn * y, t * y * z + sn * x, t * z * z + cs],
                ],
                dtype=float,
            )
        else:
            R_sw = np.eye(3, dtype=float)
        dR_twist = (R_sw @ Rs[i - 1]).T @ Rs[i]
        ang = math.degrees(math.atan2(float(dR_twist[0, 2] - dR_twist[2, 0]), float(dR_twist[0, 0] + dR_twist[2, 2])))
        worst = max(worst, abs(ang))
    return worst


def _assert_quat_hemisphere_continuity(clip: dict) -> None:
    for jn, jd in (clip.get("joints") or {}).items():
        fr = jd.get("frames") or []
        for i in range(1, len(fr)):
            dot = sum(float(a) * float(b) for a, b in zip(fr[i - 1][:4], fr[i][:4]))
            assert dot >= -1e-5, f"Quaternion hemisphere flip on {jn} at frame {i}: dot={dot}"


# ------------------------------------------------------------------ 1. Bidirectional R6 Limb Sliding
def test_bidirectional_arm_and_leg_slides_unlock_fake_elbows_and_knees() -> None:
    rig = C.load_rig("R6", root=ROOT)

    # Frame 0: bent-arm target CLOSE to right shoulder (dist ~1.12 < REACH 1.5811 -> negative inward slide!)
    # Frame 20: extended punch target FAR from right shoulder (dist ~2.55 > REACH 1.5811 -> positive outward slide > 0.24!)
    spec = {
        "name": "BidirSlideTest",
        "fps": 60,
        "legs": "fk",
        "expressive": True,
        "keys": [
            {
                "f": 0,
                "ease": "linear",
                "body": {"pos": [0.0, 0.0, 0.0], "lean": 0.0, "turn": 0.0, "tilt": 0.0},
                "right_arm": {"hand": [1.0, 3.1, 1.05]},  # dist from [1.0, 3.5, 0.0] = sqrt(0.16 + 1.1025) = 1.124 < 1.581
                "left_arm": {"hand": [-1.0, 3.1, 1.05]},
                "right_leg": {"swing": 45.0, "out": 6.0, "twist": 0.0, "slide": [0.0, 0.35, 0.25]},
                "left_leg": {"swing": 20.0, "out": 4.0, "twist": 0.0, "slide": [0.0, -0.30, -0.15]},
            },
            {
                "f": 20,
                "ease": "linear",
                "body": {"pos": [0.0, 0.0, 0.0], "lean": 0.0, "turn": 0.0, "tilt": 0.0},
                "right_arm": {"hand": [1.0, 3.5, 2.55]},  # dist = 2.55 -> slide = +0.969 st (well past old 0.24 cap!)
                "left_arm": {"hand": [-1.0, 3.5, 2.55]},
                "right_leg": {"swing": -15.0, "out": 4.0, "twist": 0.0, "slide": [0.0, 0.65, 0.45]},
                "left_leg": {"swing": 35.0, "out": 4.0, "twist": 0.0, "slide": [0.0, 0.30, 0.20]},
            },
        ],
    }

    # Compare legacy (expressive=False, arm_stretch=0.24) vs expressive=True
    legacy = IK.solve_r6_softik_cpu({**spec, "expressive": False, "arm_stretch": 0.24}, root=ROOT)
    expr = IK.solve_r6_expressive(spec, r6_backend="cpu", root=ROOT)

    wf_leg = C.world_frames(legacy, rig)
    wf_exp = C.world_frames(expr, rig)
    hand_loc = np.array([0.0, -1.0, 0.0, 1.0])

    # Frame 0 bent arm: legacy clamps slide >= 0 (misses target by ~0.46 st), expressive pulls inward cleanly (<0.02 st!)
    t0_char = RS.stage_to_char([1.0, 3.1, 1.05], hrp_y=3.0)
    err0_leg = float(np.linalg.norm((wf_leg[0]["Right Arm"] @ hand_loc)[:3] - t0_char))
    err0_exp = float(np.linalg.norm((wf_exp[0]["Right Arm"] @ hand_loc)[:3] - t0_char))
    assert err0_leg > 0.35, f"Expected legacy inward clamp miss, got {err0_leg}"
    assert err0_exp < 0.02, f"Expected expressive inward pull to reach bent target, got err={err0_exp}"

    # Verify negative (backward along aim = +Z char!) slide on frame 0 and large outward thrust (-Z char!) on frame 20
    sl0 = np.asarray(expr["joints"]["Right Arm"]["frames"][0][4:7], dtype=float)
    sl20 = np.asarray(expr["joints"]["Right Arm"]["frames"][-1][4:7], dtype=float)
    assert sl0[2] > 0.35, f"Expected inward pullback slide (+Z char), got {sl0}"
    assert float(np.linalg.norm(sl0)) <= abs(IK.R6_EXPRESSIVE_ARM_SLIDE_MIN) + 1e-3
    assert sl20[2] < -0.80, f"Expected outward forward thrust slide (-Z char > 0.80), got {sl20}"
    assert float(np.linalg.norm(sl20)) <= IK.R6_EXPRESSIVE_ARM_SLIDE_MAX + 1e-3

    t20_char = RS.stage_to_char([1.0, 3.5, 2.55], hrp_y=3.0)
    err20_exp = float(np.linalg.norm((wf_exp[-1]["Right Arm"] @ hand_loc)[:3] - t20_char))
    assert err20_exp < 0.02, f"Expected expressive outward thrust to reach target, got err={err20_exp}"

    # Verify bidirectional FK leg slides preserved inside [-0.45, +0.95]
    l_sl0 = np.asarray(expr["joints"]["Left Leg"]["frames"][0][4:7], dtype=float)
    r_sl20 = np.asarray(expr["joints"]["Right Leg"]["frames"][-1][4:7], dtype=float)
    assert l_sl0[1] < -0.25, f"Expected negative inward leg slide, got {l_sl0}"
    assert float(np.linalg.norm(r_sl20)) > 0.65 and float(np.linalg.norm(r_sl20)) <= IK.R6_EXPRESSIVE_LEG_SLIDE_MAX + 1e-3


# ------------------------------------------------------------------ 2. Zero Random Unarmed Arm Roll Flips
def test_zero_random_arm_roll_flips_and_explicit_roll_elbow_hint_control() -> None:
    # Sweep unarmed arms from low hang -> forward -> straight overhead (+Y, the classic shortest-arc singularity!) -> back down
    sweep_keys = [
        {"f": 0, "ease": "linear", "body": {"pos": [0.0, 0.0, 0.0], "lean": 0.0, "turn": 0.0, "tilt": 0.0},
         "right_arm": {"hand": [1.35, 2.0, 0.10]}, "left_arm": {"hand": [-1.35, 2.0, 0.10]}},
        {"f": 12, "ease": "linear", "body": {"pos": [0.0, 0.0, 0.0], "lean": 10.0, "turn": -25.0, "tilt": 0.0},
         "right_arm": {"hand": [0.40, 3.5, 1.95]}, "left_arm": {"hand": [-0.40, 3.5, 1.95]}},
        {"f": 24, "ease": "linear", "body": {"pos": [0.0, 0.0, 0.0], "lean": -8.0, "turn": 20.0, "tilt": 0.0},
         "right_arm": {"hand": [1.05, 5.15, 0.15]}, "left_arm": {"hand": [-1.05, 5.15, 0.15]}},
        {"f": 36, "ease": "linear", "body": {"pos": [0.0, 0.0, 0.0], "lean": 15.0, "turn": -35.0, "tilt": 0.0},
         "right_arm": {"hand": [-0.30, 3.8, 1.60]}, "left_arm": {"hand": [0.30, 3.8, 1.60]}},
        {"f": 48, "ease": "linear", "body": {"pos": [0.0, 0.0, 0.0], "lean": 0.0, "turn": 0.0, "tilt": 0.0},
         "right_arm": {"hand": [1.35, 2.0, 0.10]}, "left_arm": {"hand": [-1.35, 2.0, 0.10]}},
    ]
    clip = IK.solve_r6_expressive(
        {"name": "OverheadSweepNoFlip", "fps": 60, "legs": "fk", "keys": sweep_keys},
        r6_backend="cpu",
        root=ROOT,
    )
    _assert_quat_hemisphere_continuity(clip)
    for arm in ("Right Arm", "Left Arm"):
        max_step = _max_arm_roll_step_deg(clip, arm)
        assert max_step < 45.0, f"{arm} had random roll flip of {max_step:.1f} deg (limit < 90 deg)"
        # Zero spherical holonomy drift: identical start & end poses must close within < 0.5 deg!
        q0 = clip["joints"][arm]["frames"][0][:4]
        q1 = clip["joints"][arm]["frames"][-1][:4]
        seam_deg = math.degrees(2.0 * math.acos(min(1.0, abs(sum(float(a) * float(b) for a, b in zip(q0, q1))))))
        assert seam_deg < 0.5, f"{arm} accumulated spherical holonomy seam drift: {seam_deg:.2f} deg"

    # Explicit `roll` and `elbow_hint` control produces deterministic, exact twist change
    k0 = [{"f": 0, "right_arm": {"hand": [1.0, 3.5, 1.5], "roll": 0.0}}, {"f": 10, "right_arm": {"hand": [1.0, 3.5, 1.5], "roll": 0.0}}]
    k1 = [{"f": 0, "right_arm": {"hand": [1.0, 3.5, 1.5], "roll": 45.0}}, {"f": 10, "right_arm": {"hand": [1.0, 3.5, 1.5], "roll": 45.0}}]
    c0 = IK.solve_r6_expressive({"name": "Roll0", "fps": 60, "legs": "fk", "keys": k0}, r6_backend="cpu", root=ROOT)
    c1 = IK.solve_r6_expressive({"name": "Roll45", "fps": 60, "legs": "fk", "keys": k1}, r6_backend="cpu", root=ROOT)
    R0 = C.quat_mat(c0["joints"]["Right Arm"]["frames"][5][:4])
    R1 = C.quat_mat(c1["joints"]["Right Arm"]["frames"][5][:4])
    dR = R0.T @ R1
    ang = math.degrees(math.acos(max(-1.0, min(1.0, (float(np.trace(dR)) - 1.0) * 0.5))))
    assert 42.0 <= ang <= 48.0, f"Expected explicit 45 deg roll delta, got {ang:.2f} deg"

    # Identical hold frames with non-zero roll MUST stay 0.0 deg/s (zero roll-integration bug!)
    R_hold_a = C.quat_mat(c1["joints"]["Right Arm"]["frames"][3][:4])
    R_hold_b = C.quat_mat(c1["joints"]["Right Arm"]["frames"][8][:4])
    hold_diff = math.degrees(math.acos(max(-1.0, min(1.0, (float(np.trace(R_hold_a.T @ R_hold_b)) - 1.0) * 0.5))))
    assert hold_diff < 0.05, f"Non-zero roll drifted during static hold: {hold_diff:.2f} deg"


# ------------------------------------------------------------------ 3. SLERP Sharp Hold-Whip-Hold Contrast
def test_slerp_and_sharp_battlegrounds_easing_hold_whip_hold_contrast() -> None:
    # Verify Battlegrounds curves in motion_core.eval_ease
    assert MC.eval_ease("expo_in", 0.0) == pytest.approx(0.0)
    assert MC.eval_ease("expo_in", 1.0) == pytest.approx(1.0)
    assert MC.eval_ease("expo_in", 0.5) < 0.05  # holds tightly near 0, then whips!
    assert MC.eval_ease("quint_in", 0.5) == pytest.approx(0.5 ** 5)
    assert MC.eval_ease("back_out", 0.7) > 1.0  # authentic settle overshoot!
    assert MC.eval_ease("back_out", 1.0) == pytest.approx(1.0)
    assert MC.eval_ease("expo_inout", 0.25) < 0.03
    assert MC.eval_ease("expo_inout", 0.75) > 0.97

    # Verify SLERP preserves exact unit norm and geodesic midpoint
    q0 = np.array([0.0, 0.0, 0.0, 1.0])
    q1 = np.array([0.0, math.sin(math.radians(45.0)), 0.0, math.cos(math.radians(45.0))])  # 90 deg yaw
    qm = MC.slerp_quat(q0, q1, 0.5)
    assert abs(float(np.linalg.norm(qm)) - 1.0) < 1e-6
    ang_mid = math.degrees(2.0 * math.acos(min(1.0, abs(float(np.dot(q0, qm))))))
    assert ang_mid == pytest.approx(45.0, abs=1e-3)

    # Compare mushy plain bezier (expressive=False) vs sharp SLERP (expressive=True) on identical sparse key poses
    sparse_keys = [
        {"f": 0, "ease": "bezier", "body": {"pos": [0.0, 0.0, 0.0], "lean": 5.0, "turn": -40.0, "tilt": -6.0},
         "right_arm": {"hand": [1.2, 3.0, 0.8]}, "left_arm": {"hand": [-1.0, 3.0, 1.2]}},
        {"f": 24, "ease": "bezier", "body": {"pos": [0.0, -0.35, 0.4], "lean": 32.0, "turn": 50.0, "tilt": 12.0},
         "right_arm": {"hand": [-0.2, 3.4, 2.4]}, "left_arm": {"hand": [-1.2, 2.9, 0.9]}},
        {"f": 48, "ease": "bezier", "body": {"pos": [0.0, 0.0, 0.0], "lean": 5.0, "turn": -40.0, "tilt": -6.0},
         "right_arm": {"hand": [1.2, 3.0, 0.8]}, "left_arm": {"hand": [-1.0, 3.0, 1.2]}},
    ]
    mush_clip, _ = PA.author_from_key_poses(
        sparse_keys, name="MushBezier", legs="fk", expressive=False, clean=False, r6_backend="cpu", root=ROOT
    )
    sharp_clip, _ = PA.author_from_key_poses(
        sparse_keys, name="SharpSLERP", legs="fk", expressive=True, offsets={"arms": 0, "head": 0},
        clean=False, r6_backend="cpu", root=ROOT,
    )
    sp_mush = MC.measure_spacing_profile(mush_clip)
    sp_sharp = MC.measure_spacing_profile(sharp_clip)

    assert sp_sharp["hold_frac"] >= 0.40, f"Expected >=40% crisp holds (<60 deg/s), got {sp_sharp}"
    assert sp_sharp["mush_frac"] <= 0.25, f"Expected <=25% mush frames, got {sp_sharp}"
    assert sp_sharp["hold_frac"] > sp_mush["hold_frac"] + 0.15
    assert sp_sharp["peak_deg_s"] > sp_mush["peak_deg_s"] * 1.4
    assert sp_sharp["whip_ratio"] >= 8.0, f"Expected snappy whip contrast, got {sp_sharp}"
    _assert_quat_hemisphere_continuity(sharp_clip)


# ------------------------------------------------------------------ 4. Drag Hierarchy & Organic L/R Asymmetry
def test_pose_author_drag_offsets_and_organic_asymmetry() -> None:
    keys = [
        {"f": 0, "ease": "linear", "body": {"pos": [0.0, 0.0, 0.0], "lean": 0.0, "turn": -35.0, "tilt": 0.0},
         "head": {"look": [-0.5, 0.0, 0.86], "tilt": 0.0},
         "right_arm": {"hand": [1.1, 2.2, 0.7]}, "left_arm": {"hand": [-1.1, 2.2, 0.7]}},
        {"f": 10, "ease": "linear", "body": {"pos": [0.0, -0.3, 0.2], "lean": 25.0, "turn": 35.0, "tilt": 0.0},
         "head": {"look": [0.5, 0.0, 0.86], "tilt": 0.0},
         "right_arm": {"hand": [1.1, 4.1, 1.9]}, "left_arm": {"hand": [-1.1, 4.1, 1.9]}},
        {"f": 24, "ease": "linear", "body": {"pos": [0.0, -0.3, 0.2], "lean": 25.0, "turn": 35.0, "tilt": 0.0},
         "head": {"look": [0.5, 0.0, 0.86], "tilt": 0.0},
         "right_arm": {"hand": [1.1, 4.1, 1.9]}, "left_arm": {"hand": [-1.1, 4.1, 1.9]}},
    ]
    no_lag, _ = PA.author_from_key_poses(
        keys, name="NoLag", legs="fk", expressive=True, offsets={"arms": 0, "head": 0},
        asymmetry_deg=0.0, sharp_spacing=False, clean=False, r6_backend="cpu", root=ROOT,
    )
    with_lag, _ = PA.author_from_key_poses(
        keys, name="WithLag", legs="fk", expressive=True, offsets={"arms": 2, "head": 3},
        asymmetry_deg=10.0, sharp_spacing=False, clean=False, r6_backend="cpu", root=ROOT,
    )

    def _first_arrival_frame(cl: dict, joint: str) -> int:
        fr = cl["joints"][joint]["frames"]
        q_end = np.asarray(fr[-1][:4], dtype=float)
        for i, row in enumerate(fr):
            ang = math.degrees(2.0 * math.acos(min(1.0, abs(float(np.dot(row[:4], q_end))))))
            if ang < 1.0:
                return i
        return len(fr) - 1

    f_torso = _first_arrival_frame(with_lag, "Torso")
    f_arm = _first_arrival_frame(with_lag, "Right Arm")
    f_head = _first_arrival_frame(with_lag, "Head")
    assert f_arm >= f_torso + 1, f"Expected arm drag >= 1f behind torso (torso={f_torso}, arm={f_arm})"
    assert f_head >= f_torso + 2, f"Expected head drag >= 2f behind torso (torso={f_torso}, head={f_head})"

    # Verify organic L/R asymmetry (6..14 deg) on a mirror-symmetric pose vs robotic 0 deg when asymmetry_deg=0
    sym_keys = [
        {"f": 0, "ease": "linear", "body": {"pos": [0.0, 0.0, 0.0], "lean": 10.0, "turn": 0.0, "tilt": 0.0},
         "right_arm": {"hand": [1.1, 3.0, 1.3]}, "left_arm": {"hand": [-1.1, 3.0, 1.3]}},
        {"f": 12, "ease": "linear", "body": {"pos": [0.0, -0.2, 0.1], "lean": 20.0, "turn": 0.0, "tilt": 0.0},
         "right_arm": {"hand": [1.1, 3.8, 1.7]}, "left_arm": {"hand": [-1.1, 3.8, 1.7]}},
    ]
    sym_off, _ = PA.author_from_key_poses(
        sym_keys, name="SymOff", legs="fk", expressive=True, offsets={"arms": 0, "head": 0},
        asymmetry_deg=0.0, sharp_spacing=False, clean=False, r6_backend="cpu", root=ROOT,
    )
    sym_on, _ = PA.author_from_key_poses(
        sym_keys, name="SymOn", legs="fk", expressive=True, offsets={"arms": 0, "head": 0},
        asymmetry_deg=10.0, sharp_spacing=False, clean=False, r6_backend="cpu", root=ROOT,
    )

    def _lr_arm_asym_deg(cl: dict, frame_i: int) -> float:
        Rr = C.quat_mat(cl["joints"]["Right Arm"]["frames"][frame_i][:4])
        Rl = C.quat_mat(cl["joints"]["Left Arm"]["frames"][frame_i][:4])
        S = np.diag([-1.0, 1.0, 1.0])
        Rl_mir = S @ Rl @ S
        dR = Rr.T @ Rl_mir
        return math.degrees(math.acos(max(-1.0, min(1.0, (float(np.trace(dR)) - 1.0) * 0.5))))

    asym_off = _lr_arm_asym_deg(sym_off, 6)
    asym_on = _lr_arm_asym_deg(sym_on, 6)
    assert asym_off < 1.0, f"Expected symmetric arms when asymmetry_deg=0, got {asym_off:.2f} deg"
    assert 6.0 <= asym_on <= 14.0, f"Expected organic L/R asymmetry in 6-14 deg, got {asym_on:.2f} deg"


# ------------------------------------------------------------------ 5. World-Anchored Bar/Floor Contacts + legs="fk"
def test_world_contacts_bar_pullup_and_floor_pushup_lock_under_0_06_studs() -> None:
    rig = C.load_rig("R6", root=ROOT)
    hand_loc = np.array([0.0, -1.0, 0.0, 1.0])

    # A. Pullup: hands literally pinned to pullup bar at Y=5.45 while torso pulls up 1.25 st, legs in FK!
    bar_contacts = {"right_hand": [1.15, 5.45, 0.25], "left_hand": [-1.15, 5.45, 0.25]}
    pullup_keys = [
        {"f": 0, "ease": "bezier", "body": {"pos": [0.0, 0.70, 0.0], "lean": 4.0, "turn": 0.0, "tilt": 0.0},
         "right_leg": {"swing": -10.0, "out": 4.0, "twist": 0.0, "slide": [0.0, 0.10, -0.08]},
         "left_leg": {"swing": -14.0, "out": 4.0, "twist": 0.0, "slide": [0.0, 0.12, -0.08]}},
        {"f": 20, "ease": "bezier", "body": {"pos": [0.0, 1.95, -0.08], "lean": -6.0, "turn": 0.0, "tilt": 0.0},
         "right_leg": {"swing": 24.0, "out": 5.0, "twist": 0.0, "slide": [0.0, 0.25, 0.18]},
         "left_leg": {"swing": 20.0, "out": 5.0, "twist": 0.0, "slide": [0.0, 0.22, 0.18]}},
        {"f": 30, "ease": "bezier", "body": {"pos": [0.0, 1.95, -0.08], "lean": -6.0, "turn": 0.0, "tilt": 0.0},
         "right_leg": {"swing": 24.0, "out": 5.0, "twist": 0.0, "slide": [0.0, 0.25, 0.18]},
         "left_leg": {"swing": 20.0, "out": 5.0, "twist": 0.0, "slide": [0.0, 0.22, 0.18]}},
        {"f": 54, "ease": "bezier", "body": {"pos": [0.0, 0.70, 0.0], "lean": 4.0, "turn": 0.0, "tilt": 0.0},
         "right_leg": {"swing": -10.0, "out": 4.0, "twist": 0.0, "slide": [0.0, 0.10, -0.08]},
         "left_leg": {"swing": -14.0, "out": 4.0, "twist": 0.0, "slide": [0.0, 0.12, -0.08]}},
    ]
    pu_clip, _ = PA.author_from_key_poses(
        pullup_keys,
        name="PullupBarLocked",
        category="acrobatic",
        legs="fk",
        expressive=True,
        world_contacts=bar_contacts,
        use_traj_opt=False,
        r6_backend="cpu",
        root=ROOT,
    )
    assert pu_clip["source"]["legs"] == "fk"
    _assert_quat_hemisphere_continuity(pu_clip)
    wf_pu = C.world_frames(pu_clip, rig)
    r_tgt = RS.stage_to_char(bar_contacts["right_hand"], hrp_y=3.0)
    l_tgt = RS.stage_to_char(bar_contacts["left_hand"], hrp_y=3.0)
    max_r_err = max(float(np.linalg.norm((fr["Right Arm"] @ hand_loc)[:3] - r_tgt)) for fr in wf_pu)
    max_l_err = max(float(np.linalg.norm((fr["Left Arm"] @ hand_loc)[:3] - l_tgt)) for fr in wf_pu)
    assert max_r_err < 0.06, f"Right hand drifted {max_r_err:.4f} st off bar (limit < 0.06)"
    assert max_l_err < 0.06, f"Left hand drifted {max_l_err:.4f} st off bar (limit < 0.06)"
    assert _max_arm_roll_step_deg(pu_clip, "Right Arm") < 60.0
    assert _max_arm_roll_step_deg(pu_clip, "Left Arm") < 60.0

    # B. Pushup: hands literally pinned to floor (Y=0.05) while prone torso lowers & presses back up, legs in FK!
    floor_contacts = {"right_hand": [1.15, 0.05, 0.65], "left_hand": [-1.15, 0.05, 0.65]}
    pushup_keys = [
        {"f": 0, "ease": "bezier", "body": {"pos": [0.0, -1.25, 0.0], "lean": 76.0, "turn": 0.0, "tilt": 0.0},
         "right_leg": {"swing": 6.0, "out": 3.0, "twist": 0.0, "slide": [0.0, 0.0, 0.0]},
         "left_leg": {"swing": 6.0, "out": 3.0, "twist": 0.0, "slide": [0.0, 0.0, 0.0]}},
        {"f": 18, "ease": "bezier", "body": {"pos": [0.0, -2.05, 0.10], "lean": 85.0, "turn": 0.0, "tilt": 0.0},
         "right_leg": {"swing": 2.0, "out": 3.0, "twist": 0.0, "slide": [0.0, 0.0, 0.0]},
         "left_leg": {"swing": 2.0, "out": 3.0, "twist": 0.0, "slide": [0.0, 0.0, 0.0]}},
        {"f": 38, "ease": "bezier", "body": {"pos": [0.0, -1.25, 0.0], "lean": 76.0, "turn": 0.0, "tilt": 0.0},
         "right_leg": {"swing": 6.0, "out": 3.0, "twist": 0.0, "slide": [0.0, 0.0, 0.0]},
         "left_leg": {"swing": 6.0, "out": 3.0, "twist": 0.0, "slide": [0.0, 0.0, 0.0]}},
    ]
    psh_clip, _ = PA.author_from_key_poses(
        pushup_keys,
        name="PushupFloorLocked",
        category="acrobatic",
        legs="fk",
        expressive=True,
        world_contacts=floor_contacts,
        clean=False,
        r6_backend="cpu",
        root=ROOT,
    )
    wf_psh = C.world_frames(psh_clip, rig)
    rf_tgt = RS.stage_to_char(floor_contacts["right_hand"], hrp_y=3.0)
    lf_tgt = RS.stage_to_char(floor_contacts["left_hand"], hrp_y=3.0)
    max_rf = max(float(np.linalg.norm((fr["Right Arm"] @ hand_loc)[:3] - rf_tgt)) for fr in wf_psh)
    max_lf = max(float(np.linalg.norm((fr["Left Arm"] @ hand_loc)[:3] - lf_tgt)) for fr in wf_psh)
    assert max_rf < 0.06, f"Pushup right hand drifted {max_rf:.4f} st off floor"
    assert max_lf < 0.06, f"Pushup left hand drifted {max_lf:.4f} st off floor"


# ------------------------------------------------------------------ 6. Authentic 9/10 Muay Thai 3-Hit Combo Archetype
def test_muay_thai_combo_archetype_3_hit_expressive_quality() -> None:
    assert "muay_thai_combo" in RNS.NATIVE_ARCHETYPES
    assert RNS.resolve_native_archetype("muay thai 3 punch combo") == "muay_thai_combo"
    assert RNS.resolve_native_archetype("nak muai jab cross hook") == "muay_thai_combo"

    # Verify build_native_pose_spec lifts old 0.24 arm_stretch cap while staying within boxing_set [0.05, 0.65]
    spec = RNS.build_native_pose_spec("muay_thai_combo", style="aggressive")
    assert 0.55 <= spec["arm_stretch"] <= 0.65, f"Expected calibrated arm_stretch in [0.55, 0.65], got {spec['arm_stretch']}"
    assert spec["expressive"] is True
    assert spec["arm_slide_min"] <= -0.15

    rig = C.load_rig("R6", root=ROOT)
    res = RNS.synthesize_native_r6("muay_thai_combo", style="aggressive", r6_backend="cpu", root=ROOT)
    cl = res["clip"]

    # Duration & 3 authentic alternating hits: Lead Jab (L) -> Rear Cross (R) -> Lead Power Hook (L)
    assert 1.10 <= float(cl["duration"]) <= 1.35, f"Unexpected duration {cl['duration']}"
    hits = [e for e in cl["events"] if e.get("name") == "Hit"]
    assert len(hits) == 3, f"Expected 3 Hit events, got {hits}"
    assert [h.get("by") for h in hits] == ["Left Arm", "Right Arm", "Left Arm"]

    # Calibrated Battlegrounds arm thrust slides: punchy without shoulder detachment (Mean ~0.35-0.45, Max ~0.55-0.63)
    arm_sls = [
        float(np.linalg.norm(f[4:7]))
        for arm in ("Right Arm", "Left Arm")
        for f in cl["joints"][arm]["frames"]
    ]
    mean_sl = float(np.mean(arm_sls))
    max_sl = float(np.max(arm_sls))
    assert 0.32 <= mean_sl <= 0.50, f"Expected MeanArmSl in [0.32, 0.50], got {mean_sl:.3f}"
    assert 0.55 <= max_sl <= 0.65, f"Expected MaxArmSl in [0.55, 0.65], got {max_sl:.3f}"

    # Zero guard-arm torso OBB clipping (retracted guard hands stay cleanly outside chest box)
    obb = COL.check_torso_limb_obb(cl, rig, max_depth=0.14)
    assert obb["per_limb"]["Right Arm"]["max_depth"] <= 0.14, f"Right Arm OBB clip: {obb['per_limb']['Right Arm']}"
    assert obb["per_limb"]["Left Arm"]["max_depth"] <= 0.14, f"Left Arm OBB clip: {obb['per_limb']['Left Arm']}"

    # Passes boxing_set structural dossier contract (including arm_reach_slide in [0.05, 0.65])
    import json
    boxing_dossier = json.load(open(os.path.join(PD.DIR, "boxing_set.json"), encoding="utf-8"))
    d_res = PD.check(cl, boxing_dossier)
    assert d_res["pass"] is True, f"boxing_set dossier failed: {d_res['checks']}"
    assert d_res["checks"]["arm_reach_slide"]["pass"] is True

    # Zero >90 deg random arm roll flips & continuous quaternions
    _assert_quat_hemisphere_continuity(cl)
    assert _max_arm_roll_step_deg(cl, "Right Arm", rig=rig) < 60.0
    assert _max_arm_roll_step_deg(cl, "Left Arm", rig=rig) < 60.0

    # Passes ALL objective gates cleanly (clip.metrics, validate_r6, anim_vision)
    m = C.metrics(cl, rig)
    assert m["problems"] == [], f"muay_thai_combo metrics problems: {m['problems']}"
    vr = VR.validate_clip(cl, rig, root=ROOT, category="combat")
    assert vr["pass"] is True, f"muay_thai_combo validate_r6 failed: {vr['problems']}"
    av = AV.score_clip(cl, rig=rig, category="combat", root=ROOT)
    assert av["gate"] == "PASS", f"muay_thai_combo anim_vision not PASS: {av['gate']} ({av['overall']}) {av['flags']}"
    assert av["flags"] == []
