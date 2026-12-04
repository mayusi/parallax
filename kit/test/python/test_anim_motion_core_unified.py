"""test_anim_motion_core_unified.py — Unified motion_core, dynamic FPS, all-builder verdict_feedback,
breathing/head-lead layering, COM balance polish, and AST zero-hardcoded-60fps guard tests.
"""
from __future__ import annotations

import ast
import copy
import json
import math
import os
import sys
from pathlib import Path

import numpy as np
import pytest

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.abspath(os.path.join(HERE, "..", "..", ".."))
ANIM_DIR = os.path.join(ROOT, "kit", "anim")
if ANIM_DIR not in sys.path:
    sys.path.insert(0, ANIM_DIR)

import action_director as AD  # noqa: E402
import anim_vision as AV  # noqa: E402
import clip as C  # noqa: E402
import gesture_synth as GS  # noqa: E402
import in_hand as IH  # noqa: E402
import motion_core as MC  # noqa: E402
import proc_blade as PB  # noqa: E402
import proc_kick as PK  # noqa: E402
import proc_r6 as P  # noqa: E402
import proc_react as PR  # noqa: E402
import proc_strike as PS  # noqa: E402
import verdict_feedback as VF  # noqa: E402

OWNED_ANIM_FILES = (
    "motion_core.py",
    "verdict_feedback.py",
    "proc_blade.py",
    "proc_strike.py",
    "proc_kick.py",
    "proc_react.py",
    "gesture_synth.py",
    "action_director.py",
)


def _make_turning_r6_clip(
    name: str = "TurnClip",
    *,
    fps: float = 60.0,
    duration_s: float = 0.8,
    yaw_peak_deg: float = 45.0,
    with_sword: bool = True,
) -> dict:
    """Build a smooth grounded R6 clip at any FPS (30/60/120) with a clear Torso turn and blade swing peak."""
    n = int(round(duration_s * fps)) + 1
    times = [round(MC.frame_to_time(i, fps), 6) for i in range(n)]
    rest_q = [0.0, 0.0, 0.0, 1.0]
    joints = {j: {"frames": []} for j in MC.R6_JOINTS}

    for i, t in enumerate(times):
        u = t / max(duration_s, 1e-6)
        # Smooth bell-shaped turn peaking at u=0.55 so velocity peaks cleanly around u=0.35
        yaw_deg = yaw_peak_deg * math.sin(math.pi * MC.smoothstep(u))
        qt = P.q_exp(np.array([0.0, math.radians(yaw_deg), 0.0]))
        pt = np.array([0.0, 0.0, 0.0], dtype=float)
        # Arm swings sharply around u=0.45
        arm_pitch = math.radians(70.0 * math.sin(math.pi * u))
        qa_r = P.q_exp(np.array([arm_pitch, 0.0, 0.0]))
        qa_l = P.q_exp(np.array([-0.15 * arm_pitch, 0.0, 0.0]))
        # Counter-rotate legs so feet stay planted at floor
        ql = P.q_inv(qt)
        joints["Torso"]["frames"].append(list(map(float, qt)) + list(map(float, pt)))
        joints["Head"]["frames"].append(list(rest_q) + [0.0, 0.0, 0.0])
        joints["Right Arm"]["frames"].append(list(map(float, qa_r)) + [0.0, 0.0, 0.0])
        joints["Left Arm"]["frames"].append(list(map(float, qa_l)) + [0.0, 0.0, 0.0])
        joints["Right Leg"]["frames"].append(list(map(float, ql)) + [0.0, 0.0, 0.0])
        joints["Left Leg"]["frames"].append(list(map(float, ql)) + [0.0, 0.0, 0.0])

    clip = {
        "schema": 1,
        "name": name,
        "rig": "R6",
        "fps": int(fps) if float(fps).is_integer() else fps,
        "duration": times[-1],
        "loop": False,
        "priority": "Action",
        "times": times,
        "events": [{"name": "Hit", "t": times[int(round(0.45 * (n - 1)))], "by": "Blade" if with_sword else "Right Arm"}],
        "joints": joints,
        "source": {"kind": "unit_test"},
    }
    if with_sword:
        clip["sword"] = PB.blade_tracks(clip, length=4.5, grip=1.1, kind="katana", two_hand=False)
    return clip


# ------------------------------------------------------------------ 1. Dynamic FPS (30 / 60 / 120)
@pytest.mark.parametrize("fps", [30, 60, 120])
def test_dynamic_fps_math_hit_alignment_and_foot_planting(fps: int) -> None:
    clip = _make_turning_r6_clip(f"DynFps_{fps}", fps=fps, duration_s=0.8, with_sword=True)
    assert MC.clip_fps(clip) == float(fps)
    assert len(clip["times"]) == int(round(0.8 * fps)) + 1

    # 1. set_clip_arrays preserves dynamic FPS and exact time grid
    q, p = MC.clip_arrays(clip)
    roundtrip = MC.set_clip_arrays(clip, q, p)
    assert MC.clip_fps(roundtrip) == float(fps)
    assert np.allclose(roundtrip["times"], clip["times"], atol=1e-6)

    # 2. smooth_track scales with dynamic FPS
    tr = PK.smooth_track([0.0, 0.4, 0.8], [0.0, 10.0, 0.0], len(clip["times"]), w=2, fps=fps)
    assert len(tr) == len(clip["times"])
    mid_idx = MC.time_to_frame(0.4, fps, len(clip["times"]))
    assert tr[mid_idx] > 8.5

    # 3. plant_lead_before_hit / proc_blade.plant_before shifts by exact 4 / fps seconds
    hit_t = 0.40
    feet = {
        "Left Leg": [
            {"t": 0.0, "at": [-0.6, 0.0]},
            {"t": 0.30, "at": [-0.6, 0.0]},
            {"t": 0.39, "at": [-0.6, -0.8], "lift": 0.25},
            {"t": 0.80, "at": [-0.6, -0.8]},
        ],
        "Right Leg": [{"t": 0.0, "at": [0.6, 0.4]}, {"t": 0.80, "at": [0.6, 0.4]}],
    }
    moved = PB.plant_before(feet, {"lead_leg": "Left Leg"}, hit_t, fps=fps)
    assert moved is not None
    expected_t = round(hit_t - PB.PLANT_FRAMES / float(fps), 4)
    assert abs(moved["Left Leg"][2]["t"] - expected_t) < 1e-4

    # 4. place_hit_events & align_hit_to_peak honor dynamic FPS without assuming 60
    placed = PB.place_hits(copy.deepcopy(clip), [(0.05, 0.75)])
    assert len(placed["events"]) == 1
    assert placed["events"][0]["t"] in placed["times"]

    shifted = copy.deepcopy(placed)
    shifted["events"][0]["t"] = shifted["times"][max(0, MC.time_to_frame(placed["events"][0]["t"], fps, len(shifted["times"])) - 2)]
    aligned = MC.align_hit_to_peak(shifted, root=ROOT)
    assert aligned["events"][0]["t"] in aligned["times"]

    # 5. apply_spin, designed_blade, feet_pass, pin_planted_feet preserve 30/60/120 fps
    spun = PB.apply_spin(clip, lambda t: 30.0 * t)
    assert MC.clip_fps(spun) == float(fps)
    assert np.allclose(spun["times"], clip["times"], atol=1e-6)

    beats = [
        {"t": 0.0, "sword": {"blade": [0.0, 1.0, 0.0]}},
        {"t": 0.4, "sword": {"blade": [0.0, 0.0, -1.0]}},
        {"t": 0.8, "sword": {"blade": [0.0, -1.0, 0.0]}},
    ]
    blade_line = PB.designed_blade(beats, len(clip["times"]), fps=fps)
    assert len(blade_line) == len(clip["times"])
    # Midpoint at t=0.4 should point mostly along -Z regardless of FPS!
    assert blade_line[mid_idx][2] < -0.75

    pinned = MC.pin_planted_feet(clip)
    assert MC.clip_fps(pinned) == float(fps)
    assert np.allclose(pinned["times"], clip["times"], atol=1e-6)

    # 6. action_director dynamic FPS on CPU R6 solve
    res = AD.direct_move(
        {"prompt": "diagonal katana slash", "fps": fps, "name": f"DirectFps{fps}"},
        r6_backend="cpu",
        max_iters=1,
        root=ROOT,
    )
    assert int(round(MC.clip_fps(res["clip"]))) == fps
    if len(res["clip"]["times"]) >= 2:
        dt = res["clip"]["times"][1] - res["clip"]["times"][0]
        assert abs(dt - 1.0 / fps) < 1e-4


# ------------------------------------------------------------------ 2. All 5 Builder Verdict-Edit Appliers
def test_verdict_feedback_all_five_builders_and_unified_dispatcher() -> None:
    critique = (
        "legs look like stilts, falls over backward, arms only, too slow, "
        "stupid end, feet sliding, narrow slash, jittery"
    )
    parsed = VF.parse_verdict_words(critique)
    edits = parsed["edits"]
    assert {"stilts", "off_balance", "arm_only", "floaty", "bad_ending", "foot_skate", "pokey_arc", "jitter"}.issubset(
        set(parsed["faults"])
    )

    # 1. action_director / direct (pose_spec)
    pose0 = AD.build_pose_spec(AD.parse_intent("diagonal katana slash"))
    pose1, ap_pose = VF.apply_edits_for_route("direct", pose0, edits)
    assert pose1 is not pose0
    assert len(ap_pose) >= 5
    assert len(pose1["keys"]) == len(pose0["keys"]) + 1  # clean_ending appended
    assert pose1["keys"][1]["body"]["pos"][1] <= pose0["keys"][1]["body"]["pos"][1]

    # 2. proc_blade / gesture_synth (gesture)
    g0 = GS.compile_gesture({"name": "VFBlade", "weapon": "katana", "cuts": ["kesa"]})
    g1, ap_g = VF.apply_edits_for_route("proc_blade", g0, edits)
    assert g1 is not g0
    assert len(ap_g) >= 5
    assert g1["beats"][0]["torso"]["crouch"] > g0["beats"][0]["torso"]["crouch"]
    assert len(g1["beats"]) == len(g0["beats"]) + 1  # clean_ending beat added
    assert g1["footwork"] == "planted"

    # Also test gesture_synth.compile_gesture direct wiring
    g_wired = GS.compile_gesture({"name": "VFBladeWired", "weapon": "katana", "cuts": ["kesa"]}, verdict_edits=edits)
    assert g_wired.get("verdict_edits_applied")
    assert g_wired["beats"][0]["torso"]["crouch"] > g0["beats"][0]["torso"]["crouch"]

    # 3. proc_strike (both move dict AND slider dict)
    strike_move0 = {
        "name": "TestStrike",
        "lag": 0.04,
        "keys": [
            {"t": 0.0, "crouch": 0.20, "yaw": -25.0, "pitch": -10.0, "overshoot": 0.2},
            {"t": 0.25, "crouch": 0.28, "yaw": 35.0, "pitch": -25.0, "overshoot": 0.3},
            {"t": 0.60, "crouch": 0.20, "yaw": 0.0, "pitch": -8.0},
        ],
        "events": [{"name": "Hit", "t": 0.25}],
        "feet": [{"t": 0.0, "at": [-0.6, 0.0]}, {"t": 0.60, "at": [-0.5, -0.2]}],
    }
    strike_move1, ap_sm = VF.apply_edits_for_route("proc_strike", strike_move0, edits)
    assert len(ap_sm) >= 5
    assert strike_move1["keys"][1]["crouch"] > strike_move0["keys"][1]["crouch"]
    assert strike_move1["keys"][1]["pitch"] >= -float(edits["clamp_torso_pitch_deg"])
    assert strike_move1["lag"] < strike_move0["lag"]
    assert len(strike_move1["keys"]) == len(strike_move0["keys"]) + 1  # clean_ending
    assert strike_move1["feet"][1]["at"] == strike_move1["feet"][0]["at"]  # lock_planted_feet

    sliders0 = {"time": 0.0, "weight": 0.0, "space": 0.0, "flow": 0.0}
    sliders1, ap_sl = VF.apply_edits_to_strike_params(sliders0, edits)
    assert len(ap_sl) >= 3
    assert sliders1["weight"] > 0.0
    assert sliders1["space"] > 0.0
    assert sliders1["flow"] < 0.0

    # 4. proc_kick (build dict / dossier)
    rk_path = Path(ROOT) / "assets" / "animations" / "dossiers" / "roundhouse_kick.json"
    kick_dos = json.loads(rk_path.read_text(encoding="utf-8"))
    kick1, ap_k = VF.apply_edits_for_route("proc_kick", kick_dos, edits)
    assert len(ap_k) >= 4
    assert len(kick1["build"]["keys"]) == len(kick_dos["build"]["keys"]) + 1
    assert kick1["build"]["keys"][0]["dip"] >= kick_dos["build"]["keys"][0]["dip"]
    assert 0.5 <= kick1["build"]["pivot_share"] <= 0.85

    # 5. proc_react (both direct hit dict AND full dossier)
    hit0 = {"part": "Head", "speed": 14.0, "dur": 0.14, "spin": 2.5, "t": 0.3}
    hit1, ap_rh = VF.apply_edits_for_route("proc_react", hit0, edits)
    assert len(ap_rh) >= 3
    assert hit1["w_joint"] >= 16.0
    assert hit1["pin_feet"] is True

    rr_path = Path(ROOT) / "assets" / "animations" / "dossiers" / "head_hook_reaction.json"
    react_dos = json.loads(rr_path.read_text(encoding="utf-8"))
    react1, ap_rd = VF.apply_edits_to_react_params(react_dos, edits)
    assert len(ap_rd) >= 3
    assert react1["build"]["seconds"] > react_dos["build"]["seconds"]

    # 6. Unknown route MUST raise ValueError (no silent pass)
    with pytest.raises(ValueError, match="unknown route"):
        VF.apply_edits_for_route("nonexistent_builder", {}, edits)

    # 7. Live end-to-end verdict_edits wiring across proc_kick, proc_strike, proc_blade, and action_director
    prev_cwd = os.getcwd()
    try:
        os.chdir(ROOT)
        mild_edits = VF.parse_verdict_words("legs look like stilts, arms only")["edits"]
        pk_clip, _ = PK.build(kick_dos, name="VFKickLive", verdict_edits=mild_edits)
        assert pk_clip["source"].get("verdict_edits_applied")
        assert C.metrics(pk_clip, C.load_rig("R6", root=ROOT))["problems"] == []

        kk_path = Path(ROOT) / "assets" / "animations" / "dossiers" / "katana_kesa.json"
        if kk_path.is_file():
            strike_dos = json.loads(kk_path.read_text(encoding="utf-8"))
            ps_clip, _ = PS.build(strike_dos, {"time": 0.0, "weight": 0.0, "space": 0.0, "flow": 0.0}, "VFStrikeLive", verdict_edits=mild_edits)
            assert ps_clip["source"].get("verdict_edits_applied")

        dos_pb = GS.dossier_stub_for_weapon(g0["weapon_profile"], name="VFBladeLive")
        pb_clip, _ = PB.build(dos_pb, {"time": 0.1, "weight": 0.1, "space": 0.1, "flow": 0.1}, "VFBladeLive", gesture_override=g0, verdict_edits=mild_edits)
        assert pb_clip["source"].get("verdict_edits_applied")
        assert C.metrics(pb_clip, C.load_rig("R6", root=ROOT))["problems"] == []

        ad_live = AD.direct_move(
            {"prompt": "diagonal katana slash", "name": "VFDirectLive"},
            r6_backend="cpu",
            verdict_edits=mild_edits,
            root=ROOT,
        )
        assert ad_live.get("verdict_edits_applied")
    finally:
        os.chdir(prev_cwd)


# ------------------------------------------------------------------ 3. Breathing + Head-Lead & COM Balance Polish
def test_breathing_head_lead_layering_and_com_balance_polish() -> None:
    rig_r6 = C.load_rig("R6", root=ROOT)

    # A. Direct unit test on synthetic turning clips at 30fps and 60fps
    for fps in (30, 60):
        base = _make_turning_r6_clip(f"LayerBase_{fps}", fps=fps, duration_s=1.0, yaw_peak_deg=50.0, with_sword=True)
        layered = MC.apply_breathing_and_head_lead(base, root=ROOT)

        assert MC.clip_fps(layered) == float(fps)
        assert layered["source"]["layered_polish"]["breathing"] is True
        assert layered["source"]["layered_polish"]["head_lead"] is True

        # Endpoints preserved exactly (zero F0 velocity spike / zero seam pop)
        for j in ("Torso", "Head"):
            assert np.allclose(layered["joints"][j]["frames"][0], base["joints"][j]["frames"][0], atol=1e-6)
            assert np.allclose(layered["joints"][j]["frames"][-1], base["joints"][j]["frames"][-1], atol=1e-6)

        # Interior frames show real breathing + head-lead motion
        mid = len(base["times"]) // 3
        head_diff = max(
            float(np.linalg.norm(np.asarray(layered["joints"]["Head"]["frames"][i][:4]) - np.asarray(base["joints"]["Head"]["frames"][i][:4])))
            for i in range(len(base["times"]))
        )
        torso_y_diff = max(
            abs(float(layered["joints"]["Torso"]["frames"][i][5]) - float(base["joints"]["Torso"]["frames"][i][5]))
            for i in range(len(base["times"]))
        )
        assert head_diff > 0.005, f"Expected measurable head-lead rotation, got {head_diff}"
        assert torso_y_diff > 0.004, f"Expected measurable breathing rise, got {torso_y_diff}"
        assert mid > 0

        # Sword grip rigidly preserved (in_hand stays tight)
        ih = IH.read(layered)
        assert float(ih.get("worst", 0.0)) <= 0.18, f"in_hand regressed after layering: {ih}"

    # B. Opt-in wiring in action_director.direct_move (passes ALL gates with breathing/head-lead + COM balance)
    ad_res = AD.direct_move(
        {"prompt": "diagonal katana slash", "name": "DirectedPolished", "balance_polish": True, "breathing_head_lead": True},
        r6_backend="cpu",
        root=ROOT,
    )
    assert ad_res["status"] == "pass", f"action_director layered polish failed: {ad_res['report']['problems']}"
    assert ad_res["clip"]["source"]["layered_polish"]["breathing"] is True
    assert ad_res["report"]["balance"] is not None
    assert ad_res["report"]["balance"]["balanced"] is True

    # C. Opt-in wiring in gesture_synth + proc_blade (passes metrics + in_hand + vision F0 guard)
    gs_spec = {
        "name": "LayeredKatana",
        "weapon": "katana",
        "cuts": ["kesa"],
        "balance_polish": True,
        "breathing_head_lead": True,
    }
    gest = GS.compile_gesture(gs_spec)
    assert gest.get("balance_polish") is True
    assert gest.get("breathing_head_lead") is True
    dos = GS.dossier_stub_for_weapon(gest["weapon_profile"], name="LayeredKatana")
    prev_cwd = os.getcwd()
    try:
        os.chdir(ROOT)
        pb_clip, _ = PB.build(dos, {"time": 0.1, "weight": 0.2, "space": 0.15, "flow": 0.1}, "LayeredKatana", gesture_override=gest)
    finally:
        os.chdir(prev_cwd)
    assert pb_clip["source"]["layered_polish"]["breathing"] is True
    assert C.metrics(pb_clip, rig_r6)["problems"] == []
    assert float(IH.read(pb_clip).get("worst", 0.0)) <= 0.18
    av = AV.score_clip(pb_clip, rig=rig_r6, category="combat", root=ROOT)
    assert not any(f.startswith("F0_VELOCITY_SPIKE") for f in av["flags"])

    # Also test gesture_synth.polish_gesture_clip helper directly
    pol_clip, pol_info = GS.polish_gesture_clip(pb_clip, balance_polish=True, breathing_head_lead=True, root=ROOT)
    assert pol_info["layered_polish"] is True
    assert pol_info["balance"] is not None
    assert C.metrics(pol_clip, rig_r6)["problems"] == []

    # D. COM balance correction rescues an off-balance clip without breaking feet
    off_bal = _make_turning_r6_clip("OffBalanceTest", fps=60, duration_s=0.6, yaw_peak_deg=10.0, with_sword=False)
    for i in range(4, len(off_bal["times"]) - 4):
        # Shift Torso+upper body forward while keeping soles strictly grounded back at z=0 so COM falls outside support base
        off_bal["joints"]["Torso"]["frames"][i] = [0.0, 0.0, 0.0, 1.0, 0.0, 0.0, -1.35]
        for leg in ("Right Leg", "Left Leg"):
            off_bal["joints"][leg]["frames"][i] = [0.0, 0.0, 0.0, 1.0, 0.0, 0.0, 1.35]
    before_rep = MC.clip_balance_report(off_bal, rig_r6, tolerance_st=-0.25, root=ROOT)
    assert before_rep["balanced"] is False
    fixed_bal, bal_info = MC.ensure_com_balance(off_bal, rig_r6, tolerance_st=-0.25, max_shift_st=0.50, root=ROOT)
    assert bal_info["adjusted"] is True
    assert bal_info["after"]["min_margin_st"] > bal_info["before"]["min_margin_st"]
    assert fixed_bal["source"]["com_balance_polish"]["applied"] is True

    # E. R15 breathing + head-lead works cleanly without touching lower body ground contact
    r15_res = AD.direct_move(
        {"prompt": "diagonal katana slash", "rig": "R15", "name": "LayeredR15", "breathing_head_lead": True},
        max_iters=1,
        root=ROOT,
    )
    assert r15_res["clip"]["source"]["layered_polish"]["breathing"] is True


# ------------------------------------------------------------------ 4. AST Zero Hardcoded *60 / /60 Guard
def test_zero_hardcoded_60_fps_math_in_owned_files() -> None:
    """AST regression guard: no owned motion_core / builder / verdict_feedback file may hardcode * 60 or / 60."""
    offenders: list[str] = []

    def _is_literal_60(node: ast.AST) -> bool:
        return isinstance(node, ast.Constant) and isinstance(node.value, (int, float)) and not isinstance(node.value, bool) and float(node.value) == 60.0

    for fname in OWNED_ANIM_FILES:
        fpath = Path(ANIM_DIR) / fname
        assert fpath.is_file(), f"Missing owned file: {fpath}"
        tree = ast.parse(fpath.read_text(encoding="utf-8"), filename=str(fpath))
        for node in ast.walk(tree):
            if isinstance(node, ast.BinOp) and isinstance(node.op, (ast.Mult, ast.Div, ast.FloorDiv)):
                if _is_literal_60(node.left) or _is_literal_60(node.right):
                    offenders.append(f"{fname}:{node.lineno}")
    assert offenders == [], f"Hardcoded * 60 / / 60 found in owned files: {offenders}"


# ------------------------------------------------------------------ 5. Shared Math Delegation Sanity
def test_builders_route_shared_math_through_motion_core() -> None:
    # Piecewise retime matches motion_core
    assert PS.retime(0.3, [0.0, 0.5, 1.0], [0.0, 0.4, 0.8]) == pytest.approx(MC.retime_piecewise(0.3, [0.0, 0.5, 1.0], [0.0, 0.4, 0.8]))
    # Unit vector matches motion_core
    assert np.allclose(PB.unit([3.0, 4.0, 0.0]), MC.unit_vec([3.0, 4.0, 0.0]))
    assert np.allclose(AD._unit([0.0, 3.0, 4.0]), MC.unit_vec([0.0, 3.0, 4.0]))
    assert np.allclose(GS._unit([0.0, 0.0, 0.0]), [0.0, 0.0, -1.0])
    # Foot sole & planted spans match motion_core
    steps = [{"t": 0.0, "at": [-0.5, 0.0]}, {"t": 0.4, "at": [-0.5, 0.0]}, {"t": 0.6, "at": [-0.5, -0.6], "lift": 0.2}]
    assert PB.planted_spans(steps) == MC.planted_foot_spans(steps)
    assert np.allclose(PB.sole_at(steps, 0.5), MC.eval_foot_sole(steps, 0.5))
    # Ease curves match
    for nm in ("linear", "quad_in", "quad_out", "cubic_in", "cubic_out", "bezier", "smoothstep", "cubic_inout", "lead_in"):
        assert 0.0 <= MC.eval_ease(nm, 0.5) <= 1.0
        assert MC.eval_ease(nm, 0.0) == pytest.approx(0.0)
        assert MC.eval_ease(nm, 1.0) == pytest.approx(1.0)
