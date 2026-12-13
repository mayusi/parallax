"""proc_air.py — JUMP / FALL / LAND made FROM SCRATCH (mission 2026-10-14; the earlier jump / fall re-animated loved
clips' own keys). Craft (research 2026-10-13): anticipation crouch -> takeoff STRETCH (arms flung up, head up) -> a
tuck in the air (asymmetric legs, no twinning) -> apex; a fall that never freezes (arms up and out, a slow alternating
flail, legs dangling, the head looking down for the ground); a land with an impact squash (drop + forward pitch, arms
out for balance) and a recovery. R6 has no knee: a crouch = the legs split + slid up, the torso dropped.
    from proc_air import jump_keys, fall_keys, land_keys"""
import math
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
if HERE not in sys.path:
    sys.path.insert(0, HERE)
import proc_director as DR  # noqa: E402

D2R = math.pi / 180


def body(lean=0.0, dy=0.0, head_pitch=0.0, legR=0.0, legL=0.0, liftR=0.0, liftL=0.0, armR=0.0, armL=0.0, outR=0.0,
         outL=0.0, roll=0.0):
    """a pose from body-language numbers (deg / studs): lean + = forward; arms + = forward/up; out + = away from body"""
    p = DR.rest()
    p = DR.turn(p, "Torso", [-lean * D2R, 0.0, roll * D2R])
    p["Torso"][5] += dy
    p = DR.turn(p, "Head", [(lean * 0.5 + head_pitch) * D2R, 0.0, 0.0])
    for leg, a, lift in (("Right Leg", legR, liftR), ("Left Leg", legL, liftL)):
        p = DR.turn(p, leg, [a * D2R, 0.0, 0.0])
        p[leg][5] += lift
    for arm, a, o, s in (("Right Arm", armR, outR, 1), ("Left Arm", armL, outL, -1)):
        p = DR.turn(p, arm, [a * D2R, 0.0, o * D2R * s])
    return p


def jump_keys():
    stand = body(lean=3, legR=4, legL=-4, armR=4, armL=6, outR=4, outL=5)
    crouch = body(lean=14, dy=-0.28, head_pitch=-2, legR=8, legL=-8, liftR=0.26, liftL=0.26, armR=-38, armL=-34, outR=8, outL=8)
    stretch = body(lean=-10, dy=0.38, head_pitch=6, legR=-6, legL=-10, armR=150, armL=142, outR=14, outL=12)
    tuck = body(lean=6, dy=0.52, head_pitch=4, legR=38, legL=-6, liftR=0.38, liftL=0.12, armR=118, armL=124, outR=24, outL=20)
    apex = body(lean=4, dy=0.45, head_pitch=-2, legR=26, legL=8, liftR=0.28, liftL=0.18, armR=96, armL=104, outR=30, outL=26)
    # crouch + stretch are 0.1 s apart: stiff keys, or the torso's spring smooths the 26-deg lean swing to ~10 and the
    # arm fling reads as arms-only (the robot_arm gate)
    return [{"pose": stand, "t": 0.0}, {"pose": crouch, "t": 0.12, "stiff": 1.6}, {"pose": stretch, "t": 0.24, "stiff": 1.8},
            {"pose": tuck, "t": 0.40}, {"pose": apex, "t": 0.58}], 0.58


def fall_keys(period=0.9):
    a = body(lean=-4, head_pitch=-12, legR=14, legL=-4, liftR=0.15, liftL=0.05, armR=128, armL=112, outR=34, outL=40, roll=2)
    b = body(lean=-6, head_pitch=-9, legR=-2, legL=12, liftR=0.06, liftL=0.16, armR=110, armL=130, outR=40, outL=33, roll=-2)
    return [{"pose": a, "t": 0.0}, {"pose": b, "t": period / 2}, {"pose": a, "t": period}], period


def land_keys():
    air = body(lean=-4, dy=0.26, head_pitch=-12, legR=10, legL=-6, liftR=0.12, liftL=0.08, armR=120, armL=118, outR=36, outL=36)
    impact = body(lean=16, dy=-0.30, head_pitch=4, legR=8, legL=-8, liftR=0.28, liftL=0.28, armR=34, armL=28, outR=34, outL=30)
    settle = body(lean=7, dy=-0.10, legR=5, legL=-5, liftR=0.09, liftL=0.09, armR=10, armL=12, outR=10, outL=12)
    stand = body(lean=3, legR=4, legL=-4, armR=4, armL=6, outR=4, outL=5)
    return [{"pose": air, "t": 0.0}, {"pose": impact, "t": 0.12}, {"pose": settle, "t": 0.30}, {"pose": stand, "t": 0.52}], 0.52


def acro_pose(
    pitch_deg=0.0,
    dy=0.0,
    dz=0.0,
    dx=0.0,
    head_pitch=0.0,
    head_yaw=0.0,
    legR=0.0,
    legL=0.0,
    liftR=0.0,
    liftL=0.0,
    zlegR=0.0,
    zlegL=0.0,
    armR=0.0,
    armL=0.0,
    outR=0.0,
    outL=0.0,
    zarmR=0.0,
    zarmL=0.0,
    roll=0.0,
    yaw=0.0,
):
    """Acrobatic R6 pose helper: +pitch_deg tilts backward (backflip), -pitch_deg tilts forward (frontflip).
    Supports vertical (+Y) and fore/aft (-Z/+Z) limb slides to sell tight R6 tucks within hip_gap bounds."""
    p = DR.rest()
    p = DR.turn(p, "Torso", [pitch_deg * D2R, yaw * D2R, roll * D2R])
    p["Torso"][4] += dx
    p["Torso"][5] += dy
    p["Torso"][6] += dz
    p = DR.turn(p, "Head", [head_pitch * D2R, head_yaw * D2R, 0.0])
    for leg, a, lift, zl in (("Right Leg", legR, liftR, zlegR), ("Left Leg", legL, liftL, zlegL)):
        p = DR.turn(p, leg, [a * D2R, 0.0, 0.0])
        p[leg][5] += lift
        p[leg][6] += zl
    for arm, a, o, za, s in (("Right Arm", armR, outR, zarmR, 1), ("Left Arm", armL, outL, zarmL, -1)):
        p = DR.turn(p, arm, [a * D2R, 0.0, o * D2R * s])
        p[arm][6] += za
    return p


def backflip_keys(scale=1.0, tuck_tight=1.0, apex_y=2.65):
    """Standing backflip: athletic load -> explosive upward set -> tight tucked 360-deg back rotation -> spot/open -> cushioned squash."""
    ready = acro_pose(
        pitch_deg=-4.0, dy=0.0, dz=0.0, head_pitch=3.0,
        legR=6.0, legL=-6.0, liftR=0.03, liftL=0.02,
        armR=12.0, armL=8.0, outR=8.0, outL=10.0,
    )
    crouch = acro_pose(
        pitch_deg=-26.0, dy=-0.42, dz=0.02, head_pitch=20.0,
        legR=26.0, legL=-16.0, liftR=0.36, liftL=0.30,
        armR=-74.0, armL=-68.0, outR=12.0, outL=14.0,
    )
    takeoff = acro_pose(
        pitch_deg=18.0, dy=0.42, dz=0.16, head_pitch=14.0,
        legR=-16.0, legL=-10.0, liftR=0.0, liftL=0.0,
        armR=162.0, armL=156.0, outR=16.0, outL=14.0, roll=1.5,
    )
    tuck_in = acro_pose(
        pitch_deg=100.0, dy=apex_y * 0.72, dz=0.56, head_pitch=12.0,
        legR=86.0 * tuck_tight, legL=80.0 * tuck_tight, liftR=0.42, liftL=0.38, zlegR=-0.16, zlegL=-0.14,
        armR=86.0, armL=80.0, outR=-8.0, outL=-8.0,
    )
    apex = acro_pose(
        pitch_deg=190.0, dy=apex_y, dz=0.98, head_pitch=24.0,
        legR=96.0 * tuck_tight, legL=90.0 * tuck_tight, liftR=0.44, liftL=0.40, zlegR=-0.18, zlegL=-0.16,
        armR=76.0, armL=72.0, outR=-10.0, outL=-10.0, roll=-1.0,
    )
    open_spot = acro_pose(
        pitch_deg=280.0, dy=apex_y * 0.62, dz=1.34, head_pitch=-10.0,
        legR=36.0, legL=22.0, liftR=0.18, liftL=0.14,
        armR=56.0, armL=52.0, outR=38.0, outL=36.0,
    )
    touchdown = acro_pose(
        pitch_deg=346.0, dy=0.05, dz=1.56, head_pitch=-4.0,
        legR=18.0, legL=-10.0, liftR=0.10, liftL=0.08,
        armR=46.0, armL=42.0, outR=36.0, outL=34.0,
    )
    squash = acro_pose(
        pitch_deg=339.0, dy=-0.44, dz=1.60, head_pitch=8.0,
        legR=26.0, legL=-20.0, liftR=0.38, liftL=0.34,
        armR=42.0, armL=36.0, outR=34.0, outL=32.0,
    )
    rise = acro_pose(
        pitch_deg=353.0, dy=-0.08, dz=1.60, head_pitch=4.0,
        legR=8.0, legL=-6.0, liftR=0.08, liftL=0.06,
        armR=18.0, armL=14.0, outR=14.0, outL=14.0,
    )
    settle = acro_pose(
        pitch_deg=356.0, dy=0.0, dz=1.60, head_pitch=3.0,
        legR=6.0, legL=-6.0, liftR=0.03, liftL=0.02,
        armR=12.0, armL=8.0, outR=8.0, outL=10.0,
    )
    times = [0.0, 0.14, 0.24, 0.36, 0.48, 0.60, 0.72, 0.81, 0.94, 1.06]
    poses = [ready, crouch, takeoff, tuck_in, apex, open_spot, touchdown, squash, rise, settle]
    stiffs = [1.0, 1.4, 2.0, 1.6, 1.4, 1.5, 1.8, 1.6, 1.2, 1.0]
    keys = [{"pose": p, "t": round(t * scale, 4), "stiff": st} for p, t, st in zip(poses, times, stiffs)]
    return keys, round(times[-1] * scale, 4)


def frontflip_keys(scale=1.0, tuck_tight=1.0, apex_y=2.60):
    """Forward running/punch frontflip: punch-block load -> high upward set -> tight tucked -360 forward whip -> kick-out -> squash."""
    ready = acro_pose(
        pitch_deg=-5.0, dy=0.0, dz=0.0, head_pitch=3.0,
        legR=8.0, legL=-6.0, liftR=0.03, liftL=0.02,
        armR=12.0, armL=10.0, outR=8.0, outL=10.0,
    )
    crouch = acro_pose(
        pitch_deg=-28.0, dy=-0.42, dz=-0.06, head_pitch=16.0,
        legR=26.0, legL=-16.0, liftR=0.36, liftL=0.32,
        armR=-58.0, armL=-52.0, outR=12.0, outL=12.0,
    )
    set_up = acro_pose(
        pitch_deg=-8.0, dy=0.46, dz=-0.24, head_pitch=14.0,
        legR=-22.0, legL=-14.0, liftR=0.0, liftL=0.0,
        armR=146.0, armL=140.0, outR=14.0, outL=12.0, roll=-1.5,
    )
    whip_in = acro_pose(
        pitch_deg=-96.0, dy=apex_y * 0.74, dz=-0.88, head_pitch=-26.0,
        legR=86.0 * tuck_tight, legL=80.0 * tuck_tight, liftR=0.42, liftL=0.38, zlegR=-0.16, zlegL=-0.14,
        armR=82.0, armL=78.0, outR=-8.0, outL=-8.0,
    )
    apex = acro_pose(
        pitch_deg=-188.0, dy=apex_y, dz=-1.48, head_pitch=-28.0,
        legR=96.0 * tuck_tight, legL=90.0 * tuck_tight, liftR=0.44, liftL=0.40, zlegR=-0.18, zlegL=-0.16,
        armR=74.0, armL=70.0, outR=-10.0, outL=-10.0, roll=1.0,
    )
    kick_out = acro_pose(
        pitch_deg=-284.0, dy=apex_y * 0.62, dz=-2.02, head_pitch=12.0,
        legR=30.0, legL=16.0, liftR=0.16, liftL=0.12,
        armR=52.0, armL=48.0, outR=40.0, outL=38.0,
    )
    touchdown = acro_pose(
        pitch_deg=-362.0, dy=0.12, dz=-2.30, head_pitch=6.0,
        legR=14.0, legL=-8.0, liftR=0.14, liftL=0.10,
        armR=44.0, armL=40.0, outR=36.0, outL=34.0,
    )
    squash = acro_pose(
        pitch_deg=-374.0, dy=-0.42, dz=-2.32, head_pitch=10.0,
        legR=22.0, legL=-14.0, liftR=0.38, liftL=0.34,
        armR=38.0, armL=32.0, outR=36.0, outL=34.0,
    )
    rise = acro_pose(
        pitch_deg=-367.0, dy=-0.08, dz=-2.32, head_pitch=4.0,
        legR=8.0, legL=-6.0, liftR=0.08, liftL=0.06,
        armR=18.0, armL=14.0, outR=14.0, outL=14.0,
    )
    settle = acro_pose(
        pitch_deg=-364.0, dy=0.0, dz=-2.32, head_pitch=3.0,
        legR=8.0, legL=-6.0, liftR=0.03, liftL=0.02,
        armR=12.0, armL=10.0, outR=8.0, outL=10.0,
    )
    times = [0.0, 0.13, 0.24, 0.36, 0.48, 0.61, 0.73, 0.82, 0.95, 1.08]
    poses = [ready, crouch, set_up, whip_in, apex, kick_out, touchdown, squash, rise, settle]
    stiffs = [1.0, 1.5, 2.0, 1.7, 1.4, 1.5, 1.8, 1.6, 1.2, 1.0]
    keys = [{"pose": p, "t": round(t * scale, 4), "stiff": st} for p, t, st in zip(poses, times, stiffs)]
    return keys, round(times[-1] * scale, 4)


def build_flip(kind, name=None, scale=1.0, tuck_tight=1.0, apex_y=None):
    """Build BackFlip or FrontFlip through proc_r6.sim(interp='hermite') and verify monotonic 360 pitch unwrap."""
    import numpy as np
    import proc_r6 as P

    k = str(kind).lower()
    if k in ("backflip", "back_flip", "back"):
        keys, dur = backflip_keys(scale=scale, tuck_tight=tuck_tight, apex_y=apex_y or 2.65)
        clip_name = name or "BackFlip"
        sign = 1.0
    elif k in ("frontflip", "front_flip", "front"):
        keys, dur = frontflip_keys(scale=scale, tuck_tight=tuck_tight, apex_y=apex_y or 2.60)
        clip_name = name or "FrontFlip"
        sign = -1.0
    else:
        raise ValueError(f"unknown flip kind: {kind}")

    params = {
        "follow": {
            "Torso": 0.0,
            "Head": 0.45,
            "Right Arm": 0.55,
            "Left Arm": 0.55,
            "Right Leg": 0.20,
            "Left Leg": 0.20,
        },
        "delay": {"Head": 0.025, "Right Arm": 0.02, "Left Arm": 0.02},
        "lean_v": 0.0,
        "lean_a": 0.0,
    }
    clip = P.sim(keys, dur, params, loop=False, plant=False, interp="hermite", name=clip_name)
    clip["events"] = [
        {"t": round(keys[2]["t"], 4), "name": "Takeoff"},
        {"t": round(keys[4]["t"], 4), "name": "Apex"},
        {"t": round(keys[6]["t"], 4), "name": "Land"},
    ]
    clip["source"] = {
        "kind": "proc_air",
        "flip": k,
        "dossier": "acro_flips",
        "keys": len(keys),
    }

    # Verify Torso pitch swept a full monotonic ~360 deg without unwrap snap
    pitch_rad = []
    for fr in clip["joints"]["Torso"]["frames"]:
        vec = P.q_rot(np.array(fr[:4], float), np.array([0.0, 1.0, 0.0]))
        pitch_rad.append(math.atan2(float(vec[2]), float(vec[1])))
    pitch_deg = np.degrees(np.unwrap(pitch_rad))
    sweep = float(pitch_deg[-1] - pitch_deg[0])
    if sign > 0 and sweep < 330.0:
        raise RuntimeError(f"{clip_name}: backflip pitch sweep {sweep:.1f} deg < +330 deg (unwrap fault)")
    if sign < 0 and sweep > -330.0:
        raise RuntimeError(f"{clip_name}: frontflip pitch sweep {sweep:.1f} deg > -330 deg (unwrap fault)")
    return clip


def build_air(kind, name=None, scale=1.0, tuck_tight=1.0, apex_y=None):
    """Unified builder for all proc_air motions: backflip, frontflip, jump, fall, land."""
    import proc_r6 as P

    k = str(kind or "jump").strip().lower()
    if k in ("backflip", "back_flip", "back", "frontflip", "front_flip", "front"):
        return build_flip(k, name=name, scale=scale, tuck_tight=tuck_tight, apex_y=apex_y)

    if k == "jump":
        keys, dur = jump_keys()
        clip_name = name or "Jump"
        loop = False
        events = [{"t": round(keys[2]["t"], 4), "name": "Takeoff"}, {"t": round(keys[-1]["t"], 4), "name": "Apex"}]
    elif k == "fall":
        keys, dur = fall_keys()
        clip_name = name or "Fall"
        loop = True
        events = []
    elif k == "land":
        keys, dur = land_keys()
        clip_name = name or "Land"
        loop = False
        events = [{"t": round(keys[1]["t"], 4), "name": "Land"}]
    else:
        raise ValueError(f"unknown proc_air kind: {kind!r} (expected backflip|frontflip|jump|fall|land)")

    params = {
        "follow": {"Torso": 0.2, "Head": 0.45, "Right Arm": 0.55, "Left Arm": 0.55, "Right Leg": 0.35, "Left Leg": 0.35},
        "delay": {"Head": 0.025, "Right Arm": 0.02, "Left Arm": 0.02},
        "lean_v": 0.0,
        "lean_a": 0.0,
    }
    clip = P.sim(keys, dur, params, loop=loop, plant=False, interp="hermite", name=clip_name)
    clip["events"] = events
    clip["source"] = {"kind": "proc_air", "engine": "proc_air", "air_kind": k, "keys": len(keys)}
    return clip


if __name__ == "__main__":
    import json

    if sys.argv[1:2] == ["build"] and len(sys.argv) >= 4:
        kind, out = sys.argv[2], sys.argv[3]
        nm = sys.argv[4] if len(sys.argv) >= 5 else None
        clip = build_flip(kind, name=nm)
        os.makedirs(os.path.dirname(os.path.abspath(out)), exist_ok=True)
        with open(out, "w", encoding="utf-8") as f:
            json.dump(clip, f, indent=1)
        print(json.dumps({"built": out, "name": clip["name"], "frames": len(clip["times"]), "duration": clip["times"][-1]}))
