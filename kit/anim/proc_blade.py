"""proc_blade.py — the WEAPON builder for a move dossier, a sibling of proc_kick on the same engine (the governor's
re-plan 2026-11-05, board/plans/archive/2026-11-05-gt-anim-procedural-replan.md; the owner: "make sure ur using the procedural
pipeline properly"). Weapon moves went AROUND the procedural route (proc_strike = strike.py key poses, graveyard ruling
2); here they are made like every procedural move:
  director   the move's GESTURE (assets/animations/gestures/<name>.json, kind "blade": designed by craft rules - a
             line of action, contrapposto, asymmetry, arcs, R6 exaggeration) is a BEAT SCRIPT: a thought beat (the
             head to the target first) -> the wind-up -> a ~0.2 s snap -> a MOVING hold -> the flourish / retract
  efforts    the four Laban sliders re-time and re-scale the beats (time: the segments shorter / longer; weight: the
             coil, crouch, lean and lunge deeper; space: the body carried further round past contact; flow: the
             springs' follow-through) - candidates DIFFER by these + an ARM HABIT + a WHIP, never by hand-made variants
  vocabulary the loved weapon swings' statistics (r6_vocab.json "weapon": the sword clips carry no legs, so the legs,
             torso speed and pivot come from loved full-body arm strikes): per-phase limb SLIDES (R6's missing elbow
             and knee), the free arm's k-means ARM HABITS (the mean was a T nobody makes) or the combat POSE PRIOR's
             modes given the designed torso (pose_prior.nudge), its WHIP at the strike
  engine     proc_r6 hermite tracking springs, dense 60 fps; the torso leads, head / arms DRAG 3 / 2 frames behind it
  feet       the gesture's foot schedule: soles planted, a step lifts on an arc and lands as the cut lands; the rear
             foot PIVOTS on its sole with the hips by `pivot_share` (loved arm strikes: p50 0.69, never 1.0 - a foot
             turning wholly with the hips froze the leg); legs by IK that keeps their vocabulary slide
  blade      a RIGID child of the grip hand (Roblox's RightGrip: 1 stud down the arm, the blade along the arm's -Z);
             the arm is turned square to the wanted blade and rolled to it; a beat's blade is a STAGE direction (the cut
             goes at the target wherever the torso has turned). The Hit sits on the tip's speed peak
    from proc_blade import build;  c, b = build(dossier, s, name)      (s = {time, weight, space, flow, arms})"""
import copy
import fnmatch
import json
import math
import os
import sys

import numpy as np

HERE = os.path.dirname(os.path.abspath(__file__))
if HERE not in sys.path:
    sys.path.insert(0, HERE)
import clip as C  # noqa: E402
import proc_director as DR  # noqa: E402
import proc_r6 as P  # noqa: E402

J = P.JOINTS
D2R = math.pi / 180
GESTURES = os.path.join("assets", "animations", "gestures")
VOCAB = os.path.join("assets", "animations", "calibration", "r6_vocab.json")
BLADE_LOCAL = np.array([0.0, 0.0, -1.0])          # RightGrip C0: the blade leaves the fist along the arm's -Z
GRIP_LOCAL = np.array([0.0, -1.0, 0.0])           # the fist: 1 stud down the arm part
DRAG_S = {"Head": 3 / 60, "Right Arm": 2 / 60, "Left Arm": 2 / 60}   # the governor's plan: head 3, arms 2 frames
FOLLOW = {"Torso": 0.3, "Head": 0.5, "Right Arm": 0.45, "Left Arm": 0.65, "Right Leg": 0.4, "Left Leg": 0.4}
SEG_TIME = {"antic": 0.15, "stroke": 0.2, "through": 0.15, "hold": 0.15, "flourish": 0.12, "settle": 0.12,
            "spin": 0.1}   # x(1 - k*time)
SPIN_STEP_DEG = 75.0     # a spin is keyed at least this often (consecutive keys < 90 deg apart: the curve never flips)
# whip targets for the FREE (left) arm, torso frame: flung down-back, out wide, up, or across the chest
WHIPS = {"down_back": (-0.4, -0.7, 0.6), "out": (-1.0, 0.0, 0.1), "up": (-0.3, 0.9, 0.2), "across": (0.6, -0.2, -0.7)}
# the free arm's source (a choice per candidate): 'habit:<h>:<whip>' = one of the loved weapon swings' ARM HABITS, or
# 'prior:<mode>:<whip>' = the combat POSE PRIOR's <mode>-th upper body given the designed torso (pose_prior.nudge: loved
# R6 combat poses as a density, never a lookup) - the sword arm always keeps its designed blade
HABITS = ("habit:0:out", "habit:1:down_back", "habit:2:up", "prior:0:down_back", "habit:0:down_back", "prior:1:out",
          "habit:1:out", "habit:2:across")
_V = None


def vocab():
    global _V
    if _V is None:
        _V = json.load(open(VOCAB, encoding="utf-8"))["weapon"]
    return _V


def gesture_for(d, name):
    """the dossier's build.gestures {clip glob: gesture name} -> the gesture spec (no match: no build - the move
    needs its own gesture designed first)"""
    for pat, g in (d["build"].get("gestures") or {}).items():
        if fnmatch.fnmatch(name.split("_r")[0], pat) or fnmatch.fnmatch(name, pat):
            return json.load(open(os.path.join(GESTURES, f"{g}.json"), encoding="utf-8"))
    raise SystemExit(f"proc_blade: no gesture for {name} in the dossier's build.gestures - design one in {GESTURES}/ first")


def unit(v):
    v = np.asarray(v, float)
    return v / max(float(np.linalg.norm(v)), 1e-9)


# ---------------------------------------------------------------- the beat script, through the efforts
def carry(beats):
    """a beat sets only what changes; the rest carries from the beat before (torso / sword / head merged per field)"""
    out, cur = [], {}
    for b in beats:
        nb = copy.deepcopy(cur)
        for k, v in b.items():
            nb[k] = {**nb.get(k, {}), **v} if isinstance(v, dict) and isinstance(nb.get(k), dict) else copy.deepcopy(v)
        nb.pop("drift", None)
        nb.pop("stiff", None)
        if b.get("drift"):
            nb["drift"] = True
        if b.get("stiff"):
            nb["stiff"] = b["stiff"]
        out.append(nb)
        cur = {k: v for k, v in nb.items() if k not in ("seg", "drift", "stiff", "spin")}   # (a spin is its beat's own)
    return out


def expand_spins(beats):
    """a beat with `spin` {turns, to} turns the body from its yaw to the next beat's (which the gesture sets turns x 360
    away) by keys every <= SPIN_STEP_DEG - the director's job; the keys in between carry the beat's pose and its frame"""
    out = []
    for i, b in enumerate(beats):
        out.append(b)
        sp = b.get("spin")
        if not sp or i + 1 >= len(beats):
            continue
        nb = beats[i + 1]
        y0, y1 = float(b["torso"]["yaw"]), float(nb["torso"]["yaw"])
        k = max(1, int(math.ceil(abs(y1 - y0) / SPIN_STEP_DEG)))
        for j in range(1, k):
            u = j / k
            mid = copy.deepcopy(b)
            mid.pop("spin", None)
            mid.update(name=f"{b['name']}_{j}", t=round(b["t"] + u * (nb["t"] - b["t"]), 5), seg="spin")
            mid["torso"]["yaw"] = y0 + u * (y1 - y0)
            out.append(mid)
        nb["seg"] = "spin"
    return out


def spin_layer(beats):
    """a SPIN as its own yaw layer (2026-11-05: five turns keyed as joint rotations broke the engine's log-space curve -
    30-radian rotation vectors turn a tiny axis tilt into a whole-turn whip at the stop): -> (S(t) degrees, the beats
    with S taken out of their torso yaw). A spin segment = the beat before the first `seg: spin` beat .. the last of
    them; S ramps through their yaws (eased in over its first turn's worth of keys, linear into the dead stop) and holds
    after; the keys keep only the residual yaw, the springs work in that de-spun frame, apply_spin puts S back"""
    segs, i = [], 0
    while i < len(beats):
        if beats[i].get("seg") == "spin" and i > 0:
            a = i - 1
            while i < len(beats) and beats[i].get("seg") == "spin":
                i += 1
            segs.append((a, i - 1))
        else:
            i += 1
    if not segs:
        return (lambda t: 0.0), beats
    knots_t, knots_s = [beats[0]["t"]], [0.0]
    acc = 0.0
    for a, z in segs:
        y0 = float(beats[a]["torso"]["yaw"])
        knots_t.append(beats[a]["t"])
        knots_s.append(acc)
        for j in range(a + 1, z + 1):
            knots_t.append(beats[j]["t"])
            knots_s.append(acc + float(beats[j]["torso"]["yaw"]) - y0)
        acc = knots_s[-1]
    T, Sv = np.array(knots_t, float), np.array(knots_s, float)
    # each spin: from rest, a constant acceleration over its first ~quarter (<= 0.3 s), then a constant rate into the
    # dead stop - the rate solved so the turns still end on the stop beat: A = rate x (span - ramp / 2)
    runs = []
    for a, z in segs:
        t0, t1 = beats[a]["t"], beats[z]["t"]
        s0, s1 = float(np.interp(t0, T, Sv)), float(np.interp(t1, T, Sv))
        e = min(0.25 * (t1 - t0), 0.3)
        runs.append((t0, t1, s0, s1, e, (s1 - s0) / max(t1 - t0 - e / 2, 1e-6)))

    def S(t):
        for t0, t1, s0, s1, e, rate in runs:
            if t0 <= t <= t1:
                tau = t - t0
                return s0 + (0.5 * rate * tau * tau / e if tau < e else 0.5 * rate * e + rate * (tau - e))
        return float(np.interp(t, T, Sv))
    out = copy.deepcopy(beats)
    for b in out:
        b["torso"]["yaw"] = float(b["torso"]["yaw"]) - float(np.interp(b["t"], T, Sv))
    return S, out


def apply_spin(c, S):
    """the spin layer back on: the torso (and its offset) turned by S(t) about the vertical, every frame"""
    q, p = DR.arrays(c)
    for t in range(len(q)):
        r = P.q_exp(np.array([0.0, S(t / 60) * D2R, 0.0]))
        q[t, 0] = P.q_mul(r, q[t, 0])
        p[t, 0] = P.q_rot(r, p[t, 0])
    for t in range(1, len(q)):                              # one hemisphere along the clip
        if np.dot(q[t, 0], q[t - 1, 0]) < 0:
            q[t, 0] = -q[t, 0]
    return DR.set_arrays(c, q, p)


# THE OWNER'S TASTE (kit anim taste, 2026-11-28 - the owner's pick from the idea branches): one axis = one meaning, so
# a blind A/B of two values shows him one difference. The defaults ARE the builder as it was (no taste = no change)
TASTE_DEFAULT = {"stance_width": None,   # the guard's feet apart across the torso (None = STANCE_WIDTH)
                 "crouch": 0.0,          # studs added to every beat's crouch (how low the body sits)
                 "step": 1.0,            # the LUNGE, x: the lead step's travel and the body's with it (the stance keeps
                 #                         the legs long either way: a step alone was undone by it, 2026-11-28)
                 "snap": 1.0,            # the cut's duration (stroke + through), x - the time paid back from the hold
                 "hold": 1.0,            # the held finish's duration (hold segments), x
                 "turn": 0.0,            # degrees the body turns further round through and after the cut
                 "follow": 1.0,          # the springs' follow-through (how loose the limbs trail), x
                 "footwork": None}       # planted | turning (None = the build's own)


def taste_of(taste):
    """a taste dict -> every axis with its value (unknown axes refused: a typo must not pass as 'no change')"""
    t = dict(TASTE_DEFAULT)
    for k, v in (taste or {}).items():
        if k not in TASTE_DEFAULT:
            raise ValueError(f"proc_blade: taste axis {k!r} - one of {', '.join(TASTE_DEFAULT)}")
        t[k] = v
    return t


def effort(g, s, intent=None, taste=None):
    """the gesture's beats -> this candidate's: (beats, feet, end). intent (INTENT_BLADE): the stroke + follow-through
    segments x k inside the same retime (the feet keep step with them) and the torso leading into the cut. taste
    (TASTE_DEFAULT): the owner's own values - snap and hold retime, crouch and turn re-pose, step lengthens the lead step"""
    ts = taste_of(taste)
    t, w, sp = (float(s.get(k, 0.0)) for k in ("time", "weight", "space"))
    beats = expand_spins(carry(g["beats"]))
    aim = INTENT_BLADE.get(intent) if intent else None      # (no intent asked: the gesture exactly as designed)
    u = (float(np.clip(t, -1.0, 1.0)) + 1.0) / 2.0
    kk = (aim["k"][1] - u * (aim["k"][1] - aim["k"][0])) if aim else 1.0
    old = [b["t"] for b in beats]
    new = [old[0]]
    segs = tuple((aim or {}).get("segs") or ("stroke", "through"))
    dur = [(z - a) * (1.0 - SEG_TIME.get(b.get("seg"), 0.2) * t) for b, a, z in zip(beats[1:], old, old[1:])]
    scaled = [x * (kk if b.get("seg") in segs else 1.0) for x, b in zip(dur, beats[1:])]
    if aim and aim.get("pay"):
        # the time an intent added or took is paid back by its `pay` segments (never under a tenth of their length)
        extra = sum(scaled) - sum(dur)
        pay = [i for i, b in enumerate(beats[1:]) if b.get("seg") == aim["pay"]]
        room = sum(scaled[i] for i in pay)
        if pay and room > 0:
            for i in pay:
                scaled[i] = max(0.1 * scaled[i], scaled[i] - extra * scaled[i] / room)
    if float(ts["snap"]) != 1.0:
        # the CUT alone faster or slower - the swing from the last wind-up pose through the follow-through (a gesture may
        # call its swing-over "antic": the katana's stroke + through alone were 0.08 s, too little to move the Hit,
        # 2026-11-28); the time it gains or loses is paid by the held finish, so the rest keeps time
        before = sum(scaled)
        last_w = max((i for i, b in enumerate(beats) if b.get("phase") == "windup"), default=0)
        thr = next((i for i, b in enumerate(beats) if b.get("seg") == "through"),
                   next((i for i, b in enumerate(beats) if b.get("phase") == "strike"), len(beats) - 1))
        cut = set(range(last_w, max(last_w, thr)))         # (scaled[j] is the segment that ends at beats[j + 1])
        scaled = [x * (float(ts["snap"]) if j in cut else 1.0) for j, x in enumerate(scaled)]
        holds = [i for i, b in enumerate(beats[1:]) if b.get("seg") == "hold"]
        room = sum(scaled[i] for i in holds)
        if holds and room > 0:
            extra = sum(scaled) - before
            for i in holds:
                scaled[i] = max(0.1 * scaled[i], scaled[i] - extra * scaled[i] / room)
    if float(ts["hold"]) != 1.0:
        scaled = [x * (float(ts["hold"]) if b.get("seg") == "hold" else 1.0) for x, b in zip(scaled, beats[1:])]
    for x in scaled:
        new.append(new[-1] + x)
    ph_at = {b["name"]: i for i, b in enumerate(beats)}
    strike_i = next((i for i, b in enumerate(beats) if b.get("phase") == "strike"), len(beats) // 2)
    for i, b in enumerate(beats):
        b["t"] = round(new[i], 4)
        to = b["torso"]
        to["crouch"] = round(min(0.75, to.get("crouch", 0.0) * (1 + 0.22 * w)), 3)
        if float(ts["crouch"]):
            to["crouch"] = round(float(np.clip(to["crouch"] + float(ts["crouch"]), 0.0, 0.9)), 3)
        if to.get("pitch", 0) > 0:
            to["pitch"] = round(to["pitch"] * (1 + 0.3 * w), 2)
        if b.get("phase") == "windup":
            to["yaw"] = round(to["yaw"] - 14 * w, 2)                 # a deeper coil
        if i > strike_i and b.get("phase") not in ("rest",):
            to["yaw"] = round(to["yaw"] + 22 * sp + float(ts["turn"]), 2)   # carried further round past contact
        if i >= strike_i:
            to["z"] = round(to.get("z", 0.0) * (1 + 0.25 * w), 3)    # a longer lunge
        if float(ts["step"]) != 1.0:
            to["z"] = round(to.get("z", 0.0) * float(ts["step"]), 3)   # the owner's lunge: the body travels with the step
    first = next((i for i, b in enumerate(beats) if b.get("seg") == "stroke"), None)
    if aim and first is not None and first != strike_i:
        # the hips drive the cut: at the stroke's first beat the torso is already `lead` of the way to the strike's turn
        lead = aim["lead"][0] + u * (aim["lead"][1] - aim["lead"][0])
        a0, a1 = beats[first]["torso"], beats[strike_i]["torso"]
        a0["yaw"] = round(a0["yaw"] + lead * (a1["yaw"] - a0["yaw"]), 2)
    retime = lambda x: float(np.interp(x, old, new)) if x <= old[-1] else x - old[-1] + new[-1]  # noqa: E731
    feet = {}
    for leg, steps in g["feet"].items():
        if leg == "about":
            continue
        out, moved = [], {}
        prev_at = None
        for st in steps:
            at = list(st["at"])
            key = tuple(at)
            if st.get("lift") and at[1] < -0.8:                   # a forward step: weight = a longer lunge
                at[1] = round(at[1] * (1 + 0.15 * w), 3)
                moved[key] = list(at)
            elif not st.get("lift") and key in moved:
                # the foot STAYS where the longer step landed (2026-11-28: only the landing was moved, so the sole slid
                # 0.15-0.17 studs back to the designed place over the hold - and no stance saw it standing)
                at = list(moved[key])
            if st.get("lift") and leg == g.get("lead_leg") and float(ts["step"]) != 1.0 and prev_at is not None:
                # the owner's step length: the lead step's travel from where it lifted, x step
                at = [round(prev_at[0] + (at[0] - prev_at[0]) * float(ts["step"]), 3),
                      round(prev_at[1] + (at[1] - prev_at[1]) * float(ts["step"]), 3)]
                moved[key] = list(at)
            prev_at = list(at)
            out.append({**st, "t": round(retime(st["t"]), 4), "at": at})
        feet[leg] = out
    end = retime(g["end"])
    beats, feet = recovery(g, beats, feet, end, t)           # (C1: a move that returns to its guard brings its feet back)
    return beats, feet, end, ph_at


# ---------------------------------------------------------------- poses
def blade_dir(pose, arm):
    return unit(P.q_rot(np.array(pose[arm][:4]), BLADE_LOCAL))


def blade_arm(pose, arm, arm_spec, blade, slide=0.0):
    """aim the sword arm, then roll it so the welded blade lies along the wanted one. On R6 the blade always lies
    square to the shoulder -> hand line, so one of the two gives: the BLADE wins (the arm moved the least that makes
    it reachable) unless the wanted blade runs near the arm's own line (|cos| >= 0.6) - squaring the arm to it there
    threw the arm down (a 280 studs/s flip) - where the ARM wins and the blade is laid square to it"""
    side = arm.split()[0]
    u = unit(DR.arm_dir(side, *arm_spec) if len(arm_spec) == 2 else arm_spec)
    b0 = unit(blade)
    if abs(float(u @ b0)) < 0.6:
        u = unit(u - float(u @ b0) * b0)
    p = DR.aim(pose, arm, u)
    a = unit(P.q_rot(np.array(p[arm][:4]), DR.geom()[arm][1]))
    b = unit(blade)
    b = b - float(b @ a) * a
    b = unit(b if np.linalg.norm(b) > 1e-3 else blade_dir(p, arm))
    best = None
    for k in range(72):                                            # the roll: the 5-degree step nearest, then refined
        th = k * 5.0
        a = blade_dir(DR.roll(p, arm, th), arm)
        if best is None or a @ b > best[1]:
            best = (th, float(a @ b))
    th = best[0]
    for step in (2.5, 1.0, 0.25):
        th = max((th - step, th, th + step), key=lambda x: float(blade_dir(DR.roll(p, arm, x), arm) @ b))
    p = DR.roll(p, arm, th)
    p[arm][4:7] = list(map(float, np.asarray(p[arm][4:7]) + unit(P.q_rot(np.array(p[arm][:4]), DR.geom()[arm][1])) * slide))
    return p


def phase_vec(table, ph):
    if isinstance(ph, (list, tuple)):
        a, z, u = ph
        return (1 - u) * np.asarray(table[a], float) + u * np.asarray(table[z], float)
    return np.asarray(table[ph or "rest"], float)


def free_arm_dir(ph, habit, whip, pose=None, free="Left Arm"):
    """the free arm: an ARM HABIT (k-means centroid of loved weapon swings' choreographies) through the phases - or,
    for a ('prior', mode) source, the combat pose prior's mode given the key's torso - turned `whip` degrees toward
    its whip target at the strike / after (loved free arms whip 53-129 deg, p25-p75)"""
    if isinstance(habit, tuple) and habit[0] == "prior":
        import pose_prior as PP
        nz, _ = PP.nudge(pose, group="combat", rank=int(habit[1]), tau=0.25, seed=int(habit[1]))
        d = unit(P.q_rot(np.array(nz[free][:4]), DR.geom()[free][1]))
    else:
        H = vocab()["arm_habits"][int(habit) % len(vocab()["arm_habits"])]["free_arm"]
        d = unit(phase_vec(H, ph))
    p0 = ph[1] if isinstance(ph, (list, tuple)) else ph
    if whip and p0 == "windup":                              # the counter: loaded AWAY from the whip first
        tgt = unit(WHIPS[whip[0]])
        ax = np.cross(tgt, d)
        if np.linalg.norm(ax) > 1e-9:
            d = P.q_rot(P.q_exp(unit(ax) * 0.35 * whip[1] * D2R), d)
    if whip and p0 in ("strike", "after"):
        tgt = unit(WHIPS[whip[0]])
        ax = np.cross(d, tgt)
        if np.linalg.norm(ax) > 1e-9:
            ang = min(math.atan2(np.linalg.norm(ax), float(d @ tgt)), whip[1] * D2R)
            if isinstance(ph, (list, tuple)) and ph[1] == "after" and ph[0] == "strike":
                ang *= 0.5 + 0.5 * ph[2]
            d = P.q_rot(P.q_exp(unit(ax) * ang), d)
    return d


def on_socket(p, arm, role):
    """the arm stays ON its shoulder: its sideways slide OUT of the socket held to the loved median (r6_vocab weapon
    slide_outward p50; loved arms slide up / forward, little outward). 2026-11-05 drill r2 ('OK BUT WHY IS THE SWORD AND
    HANDS WEIRD MAN'): a reach slid along an arm held out sideways floated it 0.8 studs off the shoulder - a visible gap"""
    cap = float(vocab()["slide_outward"][role]["p50"])
    s = 1.0 if arm.startswith("Right") else -1.0
    if s * p[arm][4] > cap:
        p[arm][4] = s * cap
    return p


def clear_of_body(p, arm, bar, role=None):
    """the arm OUT of the torso and the head until its box sinks no more than `bar` (strike.arm_in_body; the loved
    full-body strikes: worst sink p50 0.15): the free arm TURNED out from the body about the torso's forward axis (5 deg
    steps, up to 60); the sword arm (`role` given: its turn is the blade's line) SLID out instead, never past its
    socket cap (on_socket)"""
    import strike as SK
    s = 1.0 if arm.startswith("Right") else -1.0
    cap = float(vocab()["slide_outward"][role]["p50"]) if role else 0.0
    for _ in range(12):
        if SK.arm_in_body(arm, C.quat_mat(p[arm][:4]), p[arm][4:7]) <= bar:
            break
        if role:
            if s * p[arm][4] >= cap:
                break
            p[arm][4] = s * min(cap, s * p[arm][4] + 0.05)
        else:
            q = P.q_mul(P.q_exp(np.array([0.0, 0.0, s * 5.0 * D2R])), np.array(p[arm][:4]))
            p[arm][:4] = list(map(float, q / np.linalg.norm(q)))
    return p


ARM_CLEAR_BAR = 0.15     # the loved full-body arm strikes' worst arm sink, median (blade_measure 2026-11-05)


def two_hand(p, reach, blade, g, facing=None):
    """BOTH hands on the hilt (a katana, a greatsword - the gesture's `two_hand`), torso frame: the grip centre where the
    beat's `reach` points the sword arm, moved the least that both one-piece R6 arms reach it (strike.solve_grip - the
    solve of the loved katana and greatsword chains), each arm turned to put its fist on the hilt (strike.arm_rotation:
    the box faces the hilt) and slid along itself the rest of the way, at most `arm_slide` (loved R6 sword animators
    slide the arms 1.2-3.2 studs); a grip that sinks an arm into the body is pushed forward first. The sword hand is the
    upper one (near the guard), the free hand the lower (the pommel end), `grip_spacing` apart. `facing` (a dict, kept
    across the keys): each arm box's facing carried from the key before, turned at most ~30 deg a key - solved key by key
    alone, a box flipped between two keys and the quickened cut spun it in one frame (4,398 deg/s, 2026-11-11)"""
    import strike as SK
    I3, O = np.eye(3), np.zeros(3)
    spacing, slide = float(g.get("grip_spacing", 0.5)), float(g.get("arm_slide", 1.2))
    d = unit(blade)
    G0 = SK.SHOULDER["Right Arm"] + unit(reach) * SK.REACH
    best = None
    for push in np.arange(0.0, 1.21, 0.15):
        G, _ = SK.solve_grip(G0 + np.array([0.0, 0.0, -push]), d, I3, O, spacing, slide)
        arms = {}
        for arm, off in ((g["hand"], spacing / 2), (g["free"], -spacing / 2)):
            R, x = SK.arm_rotation(arm, G + off * d, I3, O, d, (facing or {}).get(arm))
            v = G + off * d - SK.SHOULDER[arm]
            arms[arm] = (R, unit(v) * max(-slide, min(slide, float(np.linalg.norm(v)) - SK.REACH)), x)
        sink = max(SK.arm_in_body(a, R, sl) for a, (R, sl, _) in arms.items())
        if best is None or sink < best[0] - 1e-9:
            best = (sink, arms)
        if sink <= ARM_CLEAR_BAR:
            break
    for arm, (R, sl, x) in best[1].items():
        p[arm] = list(map(float, C.mat_quat(R))) + list(map(float, sl))
        if facing is not None:
            facing[arm] = x
    return p


def designed_blade(beats, n):
    """the blade LINE the gesture designs, per frame (character space): a Catmull-Rom curve through each beat's stage
    blade - two-handed, the cut keeps its plane whatever the arms' springs lag (2026-11-11 lab: a blade taken from the
    lagging lower fist smeared 85-103 deg off the cut plane once the stroke was quickened), and it passes through a
    beat still MOVING (eased to a stop at every beat, the kesa's tip peaked in the forward drop, 59 deg off its
    down-left cut at the Hit)"""
    ts = [b["t"] for b in beats if b.get("sword", {}).get("blade") is not None]
    ds = [unit(b["sword"]["blade"]) for b in beats if b.get("sword", {}).get("blade") is not None]
    pts = [ds[0]] + ds + [ds[-1]]
    out = []
    for f in range(n):
        tt = f / 60
        i = max(0, min(len(ts) - 2, int(np.searchsorted(ts, tt, side="right")) - 1))
        u = float(np.clip((tt - ts[i]) / max(ts[i + 1] - ts[i], 1e-6), 0.0, 1.0))
        p0, p1, p2, p3 = pts[i], pts[i + 1], pts[i + 2], pts[i + 3]
        v = 0.5 * (2 * p1 + (p2 - p0) * u + (2 * p0 - 5 * p1 + 4 * p2 - p3) * u * u + (3 * p1 - p0 - 3 * p2 + p3) * u ** 3)
        out.append(unit(v) if np.linalg.norm(v) > 1e-6 else unit(p1))
    return out


def hilt_pass(c, g, line=None, beats=None):
    """two-handed: the hands NEVER leave the tsuka (2026-11-11 lab: the springs move each arm on its own between the keys
    and left the fists 0.64-0.91 studs off their 0.5 spacing - the strike route holds the grip every frame, so does
    this): every frame the free arm is turned and slid so its fist sits `grip_spacing` below the sword fist on the
    blade's line - the gesture's designed line (designed_blade, character space) when given, else the line the two
    fists hold (strike.arm_rotation, its facing carried frame to frame at the move's twist rate)"""
    import strike as SK
    rig = C.load_rig("r6")
    q, p = DR.arrays(c)
    k = J.index(g["free"])
    spacing, slide = float(g.get("grip_spacing", 0.5)), float(g.get("arm_slide", 1.2))
    I3, O = np.eye(3), np.zeros(3)
    times = [float(x) for x in c["times"]]
    unwind_start_f = None
    unwind_end_f = None
    if beats and times:
        last_strike_i = max(
            (i for i, b in enumerate(beats) if b.get("phase") == "strike" or b.get("seg") in ("stroke", "through")),
            default=-1,
        )
        if last_strike_i >= 0:
            trailing_rest_i = [
                i for i in range(last_strike_i + 1, len(beats))
                if beats[i].get("phase") == "rest"
            ]
            if trailing_rest_i:
                first_rec_i = next(
                    (
                        i for i in range(last_strike_i + 1, trailing_rest_i[0] + 1)
                        if beats[i].get("phase") == "rest"
                        or (isinstance(beats[i].get("phase"), (list, tuple)) and len(beats[i]["phase"]) >= 2 and beats[i]["phase"][1] == "rest")
                    ),
                    trailing_rest_i[0],
                )
                start_i = max(last_strike_i + 1, first_rec_i - 1)
                t_start = float(beats[start_i]["t"])
                t_end = float(beats[trailing_rest_i[-1]]["t"])
                t_arr = np.asarray(times, dtype=float)
                unwind_start_f = int(np.argmin(np.abs(t_arr - t_start)))
                unwind_end_f = max(unwind_start_f + 1, int(np.argmin(np.abs(t_arr - t_end))))
    facing = None
    guard_facing = None
    h0 = unit(SK.HAND[g["free"]])
    x0 = unit(np.array([1.0, 0.0, 0.0]) - h0[0] * h0)
    z0 = np.cross(h0, x0)
    B0_T = np.column_stack([h0, x0, z0]).T
    for t in range(len(q)):
        F = C.fk(rig, C.character_transforms(c, rig, t))
        T = F["Torso"]
        hi = (F[g["hand"]] @ np.r_[GRIP_LOCAL, 1.0])[:3]
        lo = (F[g["free"]] @ np.r_[GRIP_LOCAL, 1.0])[:3]
        Ti = np.linalg.inv(T)
        d = unit(Ti[:3, :3] @ (line[t] if line is not None and t < len(line) else unit(hi - lo)))
        tgt = (Ti @ np.r_[hi, 1.0])[:3] - d * spacing
        v = tgt - SK.SHOULDER[g["free"]]
        if unwind_start_f is not None and guard_facing is not None and facing is not None and t >= unwind_start_f:
            u = unit(v)
            gf = guard_facing - np.dot(guard_facing, u) * u
            px = facing - np.dot(facing, u) * u
            if np.linalg.norm(gf) > 1e-6 and np.linalg.norm(px) > 1e-6:
                gf = unit(gf)
                px = unit(px)
                err = math.atan2(float(np.dot(np.cross(px, gf), u)), float(np.dot(px, gf)))
                if abs(err) > math.pi - 0.05:
                    err = math.pi
                rem = max(1, unwind_end_f - t)
                step = err / rem
                max_step = math.radians(max(float(g.get("arm_twist_rate", 16.0)), 24.0))
                step = max(-max_step, min(max_step, step))
                x = unit(SK.rot_axis(u, step) @ px)
                z = np.cross(u, x)
                R = np.column_stack([u, x, z]) @ B0_T
                facing = x
            else:
                R, facing = SK.arm_rotation(g["free"], tgt, I3, O, d, facing, float(g.get("arm_twist_rate", 12)))
        else:
            R, facing = SK.arm_rotation(g["free"], tgt, I3, O, d, facing, float(g.get("arm_twist_rate", 12)))
            if t == 0:
                guard_facing = np.array(facing, float)
        q[t, k] = C.mat_quat(R)
        p[t, k] = unit(v) * max(-slide, min(slide, float(np.linalg.norm(v)) - SK.REACH))
    for t in range(1, len(q)):                                # one hemisphere along the clip
        if np.dot(q[t, k], q[t - 1, k]) < 0:
            q[t, k] = -q[t, k]
    return DR.set_arrays(c, q, p)


# INTENT on a blade (kit/anim/intent.py, proc_candidates.INTENT_KICK - the owner, 2026-11-10: "there's aggressive,
# there's calm, there is proper"): the cut's stroke + follow-through segments x k (sudden = the short end) and the torso
# already turned `lead` of the way into the cut at the stroke's first beat (the hips drive it); k > 1 stretches it. Tuned
# on the kit home's katana kesa cut (lab 2026-11-11, _scratch/anim-intent/)
INTENT_BLADE = {"calm": {"k": (1.15, 1.3), "lead": (0.0, 0.05), "segs": ("antic", "stroke", "through"), "pay": "hold"},
                "proper": {"k": (0.72, 0.85), "lead": (0.05, 0.15), "segs": ("antic", "stroke", "through"), "pay": "hold"},
                "aggressive": {"k": (0.42, 0.5), "lead": (0.15, 0.3), "segs": ("antic", "stroke", "through"),
                               "pay": "hold"}}   # read on the BLADE's own sweep (intent.blade_strike):
# the kesa as designed reads PROPER (920 deg/s, an 11-frame snap) - calm slows the whole action (the raise, the swing over
# AND the cut, so the cut stays its fastest moment and the Hit its down-left sweep) and takes the time back out of the
# held zanshin (`pay`: the clip keeps its length, inside the dossier's 1.1 s); aggressive quickens the whole action to
# ~half and holds the zanshin longer (quickening the cut alone smeared its sweep into the slower raise: 1,200-1,700 deg/s)


def slide_of(role, ph, scale=1.0):
    """the loved weapon vocabulary's median slide for a role at a phase (torso frame), scaled so the role's biggest
    phase slide reaches the loved median slide_p95"""
    V = vocab()
    tab = V["slides"][role]
    big = max(np.linalg.norm(v) for v in tab.values())
    k = V["slide_p95"][role]["p50"] / max(big, 1e-6)
    return phase_vec(tab, ph) * k * scale


def key_pose(b, g, arms, feet=None, rng=None, yaw_of=None, facing=None):
    habit, whip = arms
    p = DR.rest()
    to = b["torso"]
    p = DR.turn(p, "Torso", [-to.get("pitch", 0.0) * D2R, 0.0, 0.0])
    p = DR.turn(p, "Torso", [0.0, 0.0, to.get("roll", 0.0) * D2R])
    p = DR.turn(p, "Torso", [0.0, to.get("yaw", 0.0) * D2R, 0.0])
    p["Torso"][4] += to.get("x", 0.0)
    p["Torso"][5] -= to.get("crouch", 0.0)
    p["Torso"][6] += to.get("z", 0.0)
    sw = b["sword"]
    hand, free = g["hand"], g["free"]
    ph = b.get("phase", "rest")
    # the blade's LINE is the stage's (the cut goes at the target, wherever the torso has turned): stage -> torso frame;
    # so is a `reach` (the shoulder -> hand direction on the stage); an `arm` is the torso-frame [forward, across]
    # (a sword with `frame: torso` rides the body; `frame: heading` turns with the body's YAW only - a spin carries the
    # blade round with it while it stays level whatever the bend: a flat disc, not a cone)
    qt = np.array(p["Torso"][:4])
    if sw.get("frame") == "torso":
        qi = np.array([0.0, 0.0, 0.0, 1.0])
    elif sw.get("frame") == "heading":
        qi = P.q_mul(P.q_inv(qt), P.q_exp(np.array([0.0, to.get("yaw", 0.0) * D2R, 0.0])))
    else:
        qi = P.q_inv(qt)
    bt = P.q_rot(qi, unit(sw["blade"]))
    if g.get("two_hand"):                                    # both fists on the hilt: no free arm to habit
        p = two_hand(p, P.q_rot(qi, unit(sw["reach"])), bt, g, facing)
    else:
        p = blade_arm(p, hand, P.q_rot(qi, unit(sw["reach"])) if "reach" in sw else sw["arm"], bt, sw.get("slide", 0.0))
        p[hand][4:7] = list(map(float, np.asarray(p[hand][4:7]) + float(g.get("sword_arm_vocab", 0.35)) * slide_of("sword_arm", ph)))
        fd = free_arm_dir(ph, habit, whip, p, free)
        if b.get("free"):
            # the beat's GUARD for the free arm (torso frame): a spin's fist tucked in / up, not a swing habit's fling
            # held through a whole turn (drill r2: the free arm folded across the chest, then stuck out low, sinking
            # in); the candidate's habit stays in it by 1 - w
            w = float(b["free"].get("w", 0.7))
            fd = unit((1.0 - w) * fd + w * unit(b["free"]["dir"]))
        p = DR.aim(p, free, fd)
        p[free][4:7] = list(map(float, slide_of("free_arm", ph)))
        p = on_socket(on_socket(p, hand, "sword_arm"), free, "free_arm")
        p = clear_of_body(clear_of_body(p, free, ARM_CLEAR_BAR), hand, ARM_CLEAR_BAR, "sword_arm")
    for leg, role in ((g["lead_leg"], "lead_leg"), (g["rear_leg"], "rear_leg")):
        sl = np.array(slide_of(role, ph, float(g.get("leg_slide", 1.0))), float)
        sl[1] = min(sl[1], LEG_SLIDE_UP_CAP)                 # (the bent knee's forward slide kept; its rise capped)
        p[leg][4:7] = list(map(float, sl))
        if feet and rng:
            # the key's legs ON its feet (the sim lifts the body wherever a straight key leg would go through the floor -
            # that erased the hang's crouch): stood upright, then reached to the beat's soles, the vocabulary slide kept
            s = sole_at(feet[leg], b["t"], yaw_of)
            qt = np.array(p["Torso"][:4])
            ql = P.q_inv(qt)
            ql, pl = DR.leg_ik_keep(qt, np.array(p["Torso"][4:7]), ql, np.array(p[leg][4:7]), leg,
                                    np.array([s[0], P.FLOOR + s[1], s[2]]), *rng[leg])
            p[leg] = list(map(float, ql)) + list(map(float, pl))
    hd = b.get("head", {})
    if hd.get("look"):
        qt, pt = np.array(p["Torso"][:4]), np.array(p["Torso"][4:7])
        p = DR.look_at(p, P.q_rot(P.q_inv(qt), np.asarray(g["target"], float) - pt), hd["look"])
    if hd.get("tilt"):
        p = DR.turn(p, "Head", [0.0, 0.0, hd["tilt"] * D2R])
    if b.get("drift"):                                       # the MOVING hold: it keeps settling, never a statue
        p = DR.turn(p, "Torso", [0.6 * D2R, 1.5 * D2R, 0.0])
        p = DR.turn(p, "Head", [-1.0 * D2R, 2.0 * D2R, 0.0])
    return p


# ---------------------------------------------------------------- the feet
def sole_at(steps, t, yaw_of=None):
    """-> (x, lift, z) of a foot at time t from its schedule (a step lifts on a sine arc between its two keys). An
    `orbit` step's `at` is in the BODY's frame, turned with the body's yaw (yaw_of(t), radians): a free foot riding a
    spin round the pivot foot - between two orbit steps it skims `skim` studs over the floor (it never drags), and it
    lands from that skim on the first orbit step without one; planted, it stays where it was at its own step's time"""
    yaw_of = yaw_of or (lambda _t: 0.0)

    def xz(st, at_t):
        a = np.asarray(st["at"], float)
        if not st.get("orbit"):
            return a
        y = float(yaw_of(at_t))
        return np.array([a[0] * math.cos(y) + a[1] * math.sin(y), -a[0] * math.sin(y) + a[1] * math.cos(y)])
    if t <= steps[0]["t"]:
        a = xz(steps[0], steps[0]["t"])
        return np.array([a[0], 0.0, a[1]])
    for s0, s1 in zip(steps, steps[1:]):
        if t <= s1["t"]:
            u = (t - s0["t"]) / max(s1["t"] - s0["t"], 1e-9)
            e = u * u * (3 - 2 * u)
            if s0.get("orbit") and s1.get("orbit"):
                a, z = xz(s0, t), xz(s1, t)
                h = float(s1["skim"]) if s1.get("skim") else float(s0.get("skim", 0.0)) * (1 - e)
            else:
                a, z = xz(s0, s0["t"]), xz(s1, s1["t"])
                h = float(s1.get("lift", 0.0)) * math.sin(math.pi * u) if np.linalg.norm(z - a) > 1e-6 else 0.0
            v = a + (z - a) * e
            return np.array([v[0], h, v[1]])
    a = xz(steps[-1], steps[-1]["t"])
    return np.array([a[0], 0.0, a[1]])


def feet_pass(c, g, feet, share, rng, turn=None, root_xyz=None):
    """legs by IK to the schedule: each leg first stood upright facing its foot's yaw (a stepping / planted lead foot
    keeps its own; the rear foot pivots on its sole with the hips by `share`), its vocabulary slide kept. `turn`
    ({leg: [(t0, t1, share)]}, the 'turning' footwork): inside each span the foot's place turns `share` of the torso's
    turn since t0 about the torso's floor point at t0 - the stance goes round with the body, the sole dragged on the
    floor (said as a slide after the build: drag_slides). `root_xyz` (n x 3 optional world-root travel): subtracts root
    translation from world-space foot goals so planted soles remain world-planted when `clip["root"]` moves"""
    q, p = DR.arrays(c)
    n = len(q)
    yaw_t = np.unwrap([math.atan2(-f[0], -f[2]) for f in (P.q_rot(qq, np.array([0.0, 0.0, -1.0])) for qq in q[:, 0])])
    q0, p0 = q.copy(), p.copy()
    legs = (g["lead_leg"], g["rear_leg"])
    r_off = np.asarray(root_xyz, float) if root_xyz is not None else np.zeros((n, 3), float)

    def yaw_of(tt):
        return float(np.interp(tt * 60, np.arange(n), yaw_t))
    goals = {leg: np.array([[s[0], P.FLOOR + s[1], s[2]] for s in (sole_at(feet[leg], t / 60, yaw_of) for t in range(n))]) - r_off for leg in legs}
    for leg, spans in (turn or {}).items():
        starts = sorted(float(s0) for s0, _, _ in planted_spans(feet[leg]))
        for t0, t1, sh in spans:
            f0, f1 = max(0, int(round(t0 * 60))), min(n - 1, int(round(t1 * 60)))
            ctr = np.array([p[f0, 0, 0], 0.0, p[f0, 0, 2]])
            designed = goals[leg][f1].copy()
            for f in range(f0, f1 + 1):
                r = P.q_exp(np.array([0.0, sh * (yaw_t[f] - yaw_t[f0]), 0.0]))
                v = P.q_rot(r, np.array([goals[leg][f][0] - ctr[0], 0.0, goals[leg][f][2] - ctr[2]]))
                goals[leg][f] = np.array([ctr[0] + v[0], goals[leg][f][1], ctr[2] + v[2]])
            # a step after the span starts from where the turn left the foot (the offset eased out by its landing);
            # with no step after it, the foot stays there
            off = goals[leg][f1] - designed
            off[1] = 0.0
            nxt = next((s0 for s0 in starts if s0 > t1 + 1e-6), None)
            fe = min(n - 1, int(round(nxt * 60))) if nxt is not None else n - 1
            for f in range(f1 + 1, fe + 1):
                u = (f - f1) / max(1, fe - f1)
                goals[leg][f] = goals[leg][f] + off * ((1.0 - u * u * (3 - 2 * u)) if nxt is not None else 1.0)
    # how much each foot turns with the hips: the stepping lead foot a little, the rear foot by the loved share; a
    # gesture may set its own (a spin: the pivot foot turns wholly on its sole, the orbiting foot rides round)
    shares = {g["lead_leg"]: 0.35, g["rear_leg"]: share, **(g.get("pivot_share") or {})}

    def solve():
        for leg in legs:
            k = J.index(leg)
            for t in range(n):
                yaw = yaw_t[0] + shares[leg] * (yaw_t[t] - yaw_t[0])
                ql = P.q_mul(P.q_inv(q[t, 0]), P.q_exp(np.array([0.0, yaw, 0.0])))
                q[t, k], p[t, k] = DR.leg_ik_keep(q[t, 0], p[t, 0], ql, p0[t, k], leg, goals[leg][t], *rng[leg])
    # a leg the slide range cannot stretch to its planted sole DRAWS THE BODY toward it (the body follows the foot,
    # never the foot the body - a short leg let the rear sole skid 0.10-0.17 studs a frame in the coil); the pull is
    # smoothed over frames so the torso never pops
    for _ in range(4):
        solve()
        pull = np.zeros((n, 3))
        for leg in legs:
            k = J.index(leg)
            for t in range(n):
                e = goals[leg][t] - P.sole_char(q[t, 0], p[t, 0], q[t, k], p[t, k], leg)
                if goals[leg][t][1] <= P.FLOOR + 1e-6 and np.linalg.norm(e) > 0.004:
                    pull[t] += e / len(legs) * 1.6
        if np.abs(pull).max() < 0.004:
            break
        w = 4
        pad = np.concatenate([pull[:1].repeat(w, 0), pull, pull[-1:].repeat(w, 0)])
        pull = np.stack([np.convolve(pad[:, i], np.ones(2 * w + 1) / (2 * w + 1), "valid") for i in range(3)], axis=1)
        p[:, 0] += pull
    solve()
    del q0
    # where a leg could not reach down (slide range) the body sinks / where a sole would dig in the body lifts
    for t in range(n):
        for leg in (g["lead_leg"], g["rear_leg"]):
            k = J.index(leg)
            s = sole_at(feet[leg], t / 60)
            err = P.sole_char(q[t, 0], p[t, 0], q[t, k], p[t, k], leg)[1] - (P.FLOOR + s[1])
            if err < 0:
                p[t, 0, 1] -= err
    return DR.set_arrays(c, q, p)


# ---------------------------------------------------------------- the stance
# THE STANCE (the owner's pick 2026-11-28, "Sword route + legs"; measured on his rig, _artifacts/anim-legs/): the cuts he
# loved WITH legs (GsCombo1-4, Katana1-3: "legs crouch + slide in like the loved HQ pack") and the native R6 pack he
# called amazing (HqM1a-M3a) stand WIDE - the guard's feet 1.41-1.97 / 1.01-2.53 studs apart across the torso - and keep
# the legs LONG: low by tilting them out, no leg slid more than 0.58 studs into the torso at the Hit. This builder stood
# its guard 0.67 apart and at the cut put the lead leg upright under its hip, slid 0.84-0.91 studs into the torso (the
# loved weapon vocabulary's leg slide scaled to its p95 at the strike: 0.72 up; then the IK reaching a sole that landed
# AS the cut landed, still coming down under the hip): the demonic sword's "stiff R6 ... never the leg movement"
# (2026-11-26) and the 10-18 "like his a baby man" (legs slid 1.2 into the torso)
STANCE_WIDTH = 1.3       # the guard's feet apart across the torso, at least (studs)
LEG_SLIDE_UP_CAP = 0.2   # a leg's vocabulary slide INTO the torso, at most (its forward part, the bent knee, is kept)
LEG_IN_CAP = 0.55        # a planted leg's whole slide into the torso the stance allows (loved at the Hit: 0.12-0.58)
PLANT_FRAMES = 4         # the lead step lands at least this many frames before the Hit (A3, LIMITATIONS_FIXES_V4 13.4.1:
#                          the lead foot still >= 2 frames before it; 4 = landed and settled)
PUSH_MAX = 1.2           # the furthest a planted sole is moved out for its leg (studs)
REACH_SPARE = 0.2        # ... and only while the leg could reach this much further still (studs)
FOOTWORK = ("planted", "turning", "passing", "sliding", "lunge", "cross_step", "pivot")
# 'planted' / 'turning': original baseline modes.
# 'passing': rear foot advances toward/past lead line on strike; 'sliding': low tsugi-ashi glide + declared drag slide;
# 'lunge': deeper forward lead landing; 'cross_step': lateral rear cross before strike; 'pivot': wider turn + sidestep.
TURN_SHARE = 0.6


def apply_footwork(feet, beats, g, fw):
    """Apply swordsmanship footwork variation (`passing`, `sliding`, `lunge`, `cross_step`, `pivot`) to a foot
    schedule while leaving `planted`/`turning`, guard step 0, and C1 `recover` steps completely intact."""
    if fw in ("planted", "turning"):
        return feet
    out = copy.deepcopy(feet)
    lead, rear = g.get("lead_leg", "Left Leg"), g.get("rear_leg", "Right Leg")
    l_steps = out.get(lead) or []
    r_steps = out.get(rear) or []
    lead_side = 1.0 if lead.startswith("Right") else -1.0
    rear_side = 1.0 if rear.startswith("Right") else -1.0

    def shift_non_recover(steps, dx, dz, new_lift=None):
        """Shift mid-move steps after step 0 and before any recover step, keeping non-recover planted runs aligned."""
        if len(steps) < 2:
            return
        moved_places = []
        for idx, st in enumerate(steps):
            if idx == 0 or st.get("recover"):
                continue
            if idx == len(steps) - 1 and any(s.get("recover") for s in steps):
                continue
            if st.get("orbit"):
                continue
            if st.get("lift") or any(np.allclose(st["at"], p) for p in moved_places):
                if st.get("lift") and len(moved_places) == 0:
                    moved_places.append(list(st["at"]))
                elif any(np.allclose(st["at"], p) for p in moved_places):
                    pass
                else:
                    continue
                st["at"] = [round(float(st["at"][0]) + dx, 4), round(float(st["at"][1]) + dz, 4)]
                if new_lift is not None and st.get("lift"):
                    st["lift"] = round(float(new_lift), 4)

    if fw == "lunge":
        shift_non_recover(l_steps, 0.0, -0.55, new_lift=0.28)
    elif fw == "sliding":
        shift_non_recover(l_steps, 0.0, -0.35, new_lift=0.05)
    elif fw == "passing":
        if len(r_steps) >= 2 and not any(st.get("orbit") for st in r_steps):
            base = list(r_steps[0]["at"])
            t0 = float(r_steps[0]["t"])
            t_end = float(r_steps[-1]["t"])
            strike_t = next((float(b["t"]) for b in beats if b.get("phase") == "strike"), t0 + (t_end - t0) * 0.45)
            rest_k = next((i for i, b in enumerate(beats) if i > 0 and b.get("phase") == "rest"), None)
            t_go = min(t_end - 0.12, max(strike_t + 0.02, float(beats[rest_k - 1]["t"]) if rest_k else strike_t + 0.08))
            pass_at = [round(base[0], 4), round(base[1] - 0.65, 4)]
            mid_steps = [
                {"t": round(t0, 4), "at": base},
                {"t": round(max(t0 + 0.04, strike_t - 0.08), 4), "at": base},
                {"t": round(strike_t + 0.02, 4), "at": pass_at, "lift": 0.24},
            ]
            if g.get("recovery") == "back" and rest_k is not None and t_end - t_go >= 0.08:
                mid_steps += [
                    {"t": round(t_go, 4), "at": pass_at},
                    {"t": round(min(t_end - 0.04, t_go + 0.16), 4), "at": base, "lift": 0.2, "recover": True},
                    {"t": round(t_end, 4), "at": base},
                ]
            else:
                mid_steps.append({"t": round(t_end, 4), "at": pass_at})
            out[rear] = mid_steps
    elif fw == "cross_step":
        strike_t = next((float(b["t"]) for b in beats if b.get("phase") == "strike"), float(r_steps[-1]["t"]) * 0.5 if r_steps else 0.25)
        for idx, st in enumerate(r_steps):
            if idx > 0 and not st.get("orbit") and not st.get("recover") and float(st["t"]) <= strike_t:
                st["at"] = [round(float(st["at"][0]) - 0.35 * rear_side, 4), round(float(st["at"][1]) - 0.15, 4)]
                if st.get("lift"):
                    st["lift"] = max(float(st["lift"]), 0.2)
    elif fw == "pivot":
        shift_non_recover(l_steps, 0.35 * lead_side, -0.15)
    return out


def _travel_profile(beats, n, fps, travel_spec):
    """Build smooth n x 3 [x, 0, z] world root displacement from travel_spec."""
    if not isinstance(travel_spec, dict):
        return None
    dx = float(travel_spec.get("dx", 0.0))
    dz = float(travel_spec.get("dz", 0.0))
    if abs(dx) < 1e-6 and abs(dz) < 1e-6:
        return None
    start_ph = travel_spec.get("start_phase", "windup")
    end_ph = travel_spec.get("end_phase", "strike")
    t0 = next((float(b["t"]) for b in beats if b.get("phase") == start_ph), float(beats[0]["t"]) if beats else 0.0)
    t1 = next((float(b["t"]) for b in reversed(beats) if b.get("phase") == end_ph), float(beats[-1]["t"]) if beats else (n - 1) / fps)
    if t1 <= t0 + 1e-6:
        t1 = max(t0 + 0.05, (n - 1) / fps)
    out = np.zeros((n, 3), dtype=float)
    for i in range(n):
        t = i / fps
        if t <= t0:
            u = 0.0
        elif t >= t1:
            u = 1.0
        else:
            r = (t - t0) / (t1 - t0)
            u = r * r * (3.0 - 2.0 * r)
        out[i, 0] = dx * u
        out[i, 2] = dz * u
    return out


def apply_root_to_body(body, root_xyz):
    """Subtract world root displacement from Torso in character space so world FK recovers the full path."""
    c = copy.deepcopy(body)
    q, p = DR.arrays(c)
    p[:, 0, 0] -= root_xyz[:, 0]
    p[:, 0, 2] -= root_xyz[:, 2]
    return DR.set_arrays(c, q, p)


def planted_spans(steps):
    """a foot's schedule -> [(t0, t1, index of its first step)] where it stands (two steps at one place, the second
    not lifting; an orbit step is a spin's, never a stance)"""
    out = []
    for i, (a, b) in enumerate(zip(steps, steps[1:])):
        if np.allclose(a["at"], b["at"]) and not b.get("lift") and not a.get("orbit") and not b.get("orbit"):
            out.append((float(a["t"]), float(b["t"]), i))
    return out


def _move_place(steps, old, new):
    """every step of a schedule standing at `old` stands at `new` (a planted span is its steps at one place, and the
    step that lands there)"""
    for st in steps:
        if np.allclose(st["at"], old):
            st["at"] = [round(float(new[0]), 4), round(float(new[1]), 4)]


def leg_in(qt, pt, pl, leg, goal, rng):
    """-> (how far the leg slides INTO the torso once the IK puts its sole on `goal`, studs; does the sole reach it)"""
    pivot, vloc = P._rig()
    ql = P.q_inv(qt)                                       # (the slide the IK gives does not depend on the leg's turn)
    q2, pl2 = DR.leg_ik_keep(qt, pt, ql, pl, leg, goal, *rng)
    reach = float(np.linalg.norm(P.sole_char(qt, pt, q2, pl2, leg) - goal))
    return float(pl2[1]), reach < 0.03


def stance_pass(c, g, feet, rng, width=None):
    """the schedule's soles moved where the legs stand LONG (the clip: the body's own path, after the springs and the
    spin) -> a new schedule (the gesture's file untouched): (1) the guard's feet at least STANCE_WIDTH apart across the
    torso; (2) each planted span's sole pushed out from its hip - along its own offset from it, the designed direction
    kept - until the IK reaches it with the leg slid no more than LEG_IN_CAP into the torso at every frame of the span,
    never so far the leg's slide range cannot stretch to it"""
    q, p = DR.arrays(c)
    n = len(q)
    pivot, _ = P._rig()
    feet = copy.deepcopy(feet)
    legs = (g["lead_leg"], g["rear_leg"])
    side = {leg: (1.0 if leg.startswith("Right") else -1.0) for leg in legs}
    wd = STANCE_WIDTH if width is None else float(width)
    for leg in legs:                                       # (1) the guard
        st0 = feet[leg][0]
        if st0.get("orbit"):
            continue
        loc = P.q_rot(P.q_inv(q[0, 0]), np.array([st0["at"][0], P.FLOOR, st0["at"][1]]) - p[0, 0])
        if side[leg] * loc[0] < wd / 2:
            loc[0] = side[leg] * wd / 2
            w = P.q_rot(q[0, 0], loc) + p[0, 0]
            _move_place(feet[leg], list(st0["at"]), (w[0], w[2]))
    for leg in legs:                                       # (2) every planted span
        k = J.index(leg)
        other = legs[1] if leg == legs[0] else legs[0]
        for t0, t1, i in planted_spans(feet[leg]):
            frames = range(max(0, int(round(t0 * 60))), min(n, int(round(t1 * 60)) + 1))
            if not len(frames) or feet[leg][i].get("recover"):
                continue                                   # (a C1 step back lands on the guard's own place: never pushed)
            at = np.asarray(feet[leg][i]["at"], float)

            def worst(xz):
                goal = np.array([xz[0], P.FLOOR, xz[1]])
                rows = [leg_in(q[f, 0], p[f, 0], p[f, k], leg, goal, rng[leg]) for f in frames]
                return max(r[0] for r in rows), all(r[1] for r in rows)
            w0, _ = worst(at)
            if w0 <= LEG_IN_CAP:
                continue
            # the push's direction keeps the design and never crosses the body: a sole a STEP landed on goes further
            # along that step (a longer lunge); a sole standing from before goes away from the other foot along the
            # stance (2026-11-28 lab: pushed along its offset from the hip at the worst frame - the follow-through - the
            # lead foot crossed in front of the body, x 0.42 -> -0.64, and skidded on landing)
            if i > 0 and feet[leg][i].get("lift"):
                u = at - np.asarray(feet[leg][i - 1]["at"], float)
            else:
                o = sole_at(feet[other], t0)
                u = at - np.array([o[0], o[2]])
            if np.linalg.norm(u) < 1e-3:
                v = P.q_rot(q[frames[0], 0], np.array([side[leg], 0.0, 0.0]))
                u = np.array([v[0], v[2]])
            u = u / np.linalg.norm(u)
            best = at
            for d_ in np.arange(0.05, PUSH_MAX + 1e-9, 0.05):
                cand = at + u * d_
                wv, ok = worst(cand)
                # (and REACH_SPARE further still: the body the legs are finally made on moves a little from the springs'
                # path - a sole pushed to the edge of the leg's reach landed short and skidded on to it, 2026-11-28)
                if not ok or not worst(cand + u * REACH_SPARE)[1]:
                    break                                  # (past what the leg can stretch to: the last place it reached)
                best = cand
                if wv <= LEG_IN_CAP:
                    break
            _move_place(feet[leg], list(at), best)
    return feet


def plant_before(feet, g, hit_t):
    """the lead step's landing moved to PLANT_FRAMES before the Hit when it lands later (its lift-off moved with it, the
    step's length kept; never before the step ahead of it) -> a new schedule, or None when it already does"""
    lead = feet[g["lead_leg"]]
    lands = [i for i, st in enumerate(lead) if i > 0 and st.get("lift") and not st.get("orbit") and not st.get("recover")]
    if not lands:
        return None
    i = min(lands, key=lambda k: abs(float(lead[k]["t"]) - hit_t))
    want = hit_t - PLANT_FRAMES / 60.0
    if float(lead[i]["t"]) <= want + 1e-6 or abs(float(lead[i]["t"]) - hit_t) > 0.3:
        return None
    new = copy.deepcopy(feet)
    st = new[g["lead_leg"]]
    dt = float(st[i]["t"]) - want
    floor_t = float(st[i - 2]["t"]) + 1 / 60.0 if i >= 2 else 0.0
    st[i]["t"] = round(want, 4)
    st[i - 1]["t"] = round(max(floor_t, float(st[i - 1]["t"]) - dt), 4)
    if st[i - 1]["t"] >= st[i]["t"]:
        st[i - 1]["t"] = round(max(floor_t, st[i]["t"] - 2 / 60.0), 4)
    return new


# RECOVERY FOOTWORK (C1, board/plans/2026-11-28-anim-idea-branches.md; the owner on the katana kesa: "the end where he
# goes idle, I think that looks stupid" -> "Yes, do it here"): a move that RETURNS to its guard brought the body back up
# into the guard while the lead foot stayed where the step had stamped it - the body rising out of a frozen lunge (the
# kesa ended in a 3.3-stud stance, the lead leg a stick far ahead of a torso standing in chudan). Every loved cut ends
# with its torso back on its own spot and no root track (GsCombo1-4 / Katana1-3: 0,0 -> 0,0; the native HqM pack within
# 0.4 studs), so the feet come back with the body: the lead foot steps back into its guard place as the body rises out
# of the held finish (returning to kamae) and lands before the clip ends; the planted rear foot keeps its place. (The
# other real recovery - the rear foot drawn up behind the lead, kendo's hikitsuke, which the kesa's dossier names -
# leaves the body forward of its root: it needs the clip's travel as a root track, which no loved R6 cut carries.)
RECOVERY = ("back", "none")   # a gesture's `recovery`: the lead foot steps back into its guard | as designed. A gesture
#                               that returns to its guard with its lead foot away and says neither builds as designed and
#                               is flagged "undecided"; one that says back with no room / on a spin, "back: no room" /
#                               "back: spin" (the candidates' gate warns on each): the pieces built before C1 - their
#                               owner's verdicts were given on them - build exactly as they did
RECOVER_S = 0.2               # the step back's swing (s): the stamp in takes ~0.1 s, a person's quick step 0.2-0.3 s
RECOVER_LIFT = 0.2            # its lift (studs): lower than the stamp's 0.35 - a step back into the guard, never a hop
RECOVER_SETTLE = 4 / 60       # it lands at least this long before the clip's last frame (both feet down to settle on)
RECOVER_MIN_S = 0.1           # a return with less room than this for the step is left as the gesture designed it


def recovery_plan(g, beats, feet, end, time=0.0):
    """-> (plan, why): where the C1 step back goes - {k (the first returning beat), go, land, home, last} - and why
    not when it does not ("" when it does). It applies to a gesture whose LAST beats return to its guard (phase rest,
    after the strike and a finish that is not the strike beat itself) while its lead foot stands away from its guard
    place (>= 0.1 stud), never steps during the return already and never orbits (a spin); the step lifts on the beat
    the return leaves from and lands RECOVER_S later (the time effort quickens it as it does the settle), at least
    RECOVER_SETTLE before the clip's last frame, with RECOVER_MIN_S room"""
    strike_i = next((i for i, b in enumerate(beats) if b.get("phase") == "strike"), None)
    lead = feet.get(g["lead_leg"])
    if strike_i is None or not lead:
        return None, "no strike"
    if any(st.get("orbit") for st in lead):
        return None, "spin"                                # (an orbiting foot rides a spin: no step back)
    k = len(beats)                                         # the first of the trailing rest beats: the return
    while k > strike_i + 1 and beats[k - 1].get("phase") == "rest":
        k -= 1
    if k >= len(beats) or k - 1 <= strike_i or beats[k].get("phase") != "rest":
        return None, "no return"                           # (it ends in its finish, or returns straight off the strike)
    home, last = list(lead[0]["at"]), list(lead[-1]["at"])
    if float(np.linalg.norm(np.subtract(last, home))) < 0.1:
        return None, "home"                                # (the lead foot is home already)
    t_go = float(beats[k - 1]["t"])
    if any(st.get("lift") and float(st["t"]) > t_go + 1e-6 for st in lead):
        return None, "own step"                            # (it steps during the return: the gesture's own recovery)
    swing = RECOVER_S * (1.0 - SEG_TIME["settle"] * float(np.clip(time, -1.0, 1.0)))
    last_f = round(float(end) * P.FPS) / P.FPS               # (the clip's last frame: the springs' frames round the end)
    t_land = min(t_go + swing, last_f - RECOVER_SETTLE)
    if t_land - t_go < RECOVER_MIN_S:
        return None, "no room"                             # (its return is too short for a step: give it time)
    return {"k": k, "go": t_go, "land": t_land, "home": home, "last": last}, ""


def recovery(g, beats, feet, end, time=0.0):
    """C1 -> (beats, feet): a gesture with `"recovery": "back"` whose recovery_plan applies - the lead foot stands where
    it stamped until the return begins, then steps back into its guard place (a low step: RECOVER_LIFT), planted there
    to the end; the returning beats' torso stands over the guard again (their x / z = the first beat's: the body comes
    back over its feet, as the loved cuts end - within 0.1 stud once its springs settle). No `recovery` (or "none"):
    as designed"""
    mode = g.get("recovery")
    if mode is not None and mode not in RECOVERY:
        raise ValueError(f"proc_blade: recovery {mode!r} - one of {', '.join(RECOVERY)}")
    pl = recovery_plan(g, beats, feet, end, time)[0] if mode == "back" else None
    if pl is None:
        return beats, feet
    lead = feet[g["lead_leg"]]
    beats, feet = copy.deepcopy(beats), copy.deepcopy(feet)  # (what it is given is never changed)
    steps = [st for st in feet[g["lead_leg"]] if float(st["t"]) < pl["go"] - 1e-6]
    # (the landing is marked `recover`: plant_before never takes it for the step that lands with the cut, and the
    # stance never pushes its span - the guard's place belongs to the guard's own span at the start)
    steps += [{"t": round(pl["go"], 4), "at": pl["last"]},   # (planted where it stamped until the return begins)
              {"t": round(pl["land"], 4), "at": pl["home"], "lift": RECOVER_LIFT, "recover": True},
              {"t": round(max(float(lead[-1]["t"]), float(end), pl["land"] + 1 / 60), 4), "at": pl["home"]}]
    feet[g["lead_leg"]] = steps
    guard = beats[0]["torso"]
    for b in beats[pl["k"]:]:
        b["torso"]["x"] = guard.get("x", 0.0)
        b["torso"]["z"] = guard.get("z", 0.0)
    return beats, feet


def turn_spans(feet, g, share=TURN_SHARE):
    """the 'turning' footwork's spans -> {leg: [(t0, t1, share)]}: every planted span of the rear foot, and the lead
    foot's until it steps (from its landing it stays planted: A3)"""
    lead, rear = g["lead_leg"], g["rear_leg"]
    first_land = next((float(st["t"]) for i, st in enumerate(feet[lead]) if i > 0 and st.get("lift")), None)
    return {rear: [(t0, t1, share) for t0, t1, _ in planted_spans(feet[rear])],
            lead: [(t0, t1, share) for t0, t1, _ in planted_spans(feet[lead]) if first_land is None or t1 <= first_land + 1e-6]}


def drag_slides(c, turn):
    """the feet the 'turning' footwork drags, SAID as slides (kit/anim/foot_modes.py: a slide the move means is said,
    never passed by raising the skate bar): each foot's slide stretches inside its turn spans -> the clip's "slides"
    """
    import foot_modes as FM
    fps = float(c.get("fps", 60))
    r = FM.read(c)
    out = []
    for leg, spans in (turn or {}).items():
        for row in r["feet"].get(leg, []):
            if row["mode"] != "slide":
                continue
            a, b = int(row["from"]), int(row["to"])
            if any(int(round(t0 * fps)) - FM.SLACK <= a and b <= int(round(t1 * fps)) + FM.SLACK for t0, t1, _ in spans):
                out.append({"foot": leg, "from": round(a / fps, 4), "to": round(b / fps, 4), "kind": "drag"})
    if out:
        c["slides"] = out
    return c


# ---------------------------------------------------------------- the blade
def blade_tracks(c, length, grip=1.23, kind=None, two_hand=False, spacing=0.5):
    """the welded blade per frame from the grip arm's part frame (character space, no root): grip, tip, edge. Two-handed:
    the blade runs along the hilt the two fists hold - from the lower (free) fist through the upper one - its grip the
    point between them, its tip `length - spacing / 2` on (strike.py's two-handed sword track)"""
    rig = C.load_rig("r6")
    tips, grips, edges = [], [], []
    for i in range(len(c["times"])):
        F = C.fk(rig, C.character_transforms(c, rig, i))
        A = F["Right Arm"]
        if two_hand:
            hi, lo = (A @ np.r_[GRIP_LOCAL, 1.0])[:3], (F["Left Arm"] @ np.r_[GRIP_LOCAL, 1.0])[:3]
            d, g = unit(hi - lo), 0.5 * (hi + lo)
            grips.append(g)
            tips.append(g + d * (length - spacing / 2))
            e = -unit(A[:3, :3] @ np.array([1.0, 0.0, 0.0]))
            edges.append(unit(e - float(e @ d) * d) if np.linalg.norm(e - float(e @ d) * d) > 1e-6 else e)
            continue
        g = (A @ np.r_[GRIP_LOCAL, 1.0])[:3]
        d = unit(A[:3, :3] @ BLADE_LOCAL)
        grips.append(g)
        tips.append(g + d * length)
        edges.append(-unit(A[:3, :3] @ np.array([1.0, 0.0, 0.0])))
    out = {"length": length, "grip": grip, "tip": [[round(float(x), 4) for x in v] for v in tips],
           "grip_path": [[round(float(x), 4) for x in v] for v in grips], "edge": [[round(float(x), 4) for x in v] for v in edges]}
    if kind:
        out["kind"] = kind
    return out


def place_hit(c, a_s, z_s):
    """the Hit on the tip's speed peak inside the strike window, then within 0..3 frames after the engine's own peak"""
    return place_hits(c, [(a_s, z_s)])


def place_hits(c, strike_windows):
    """Place one Hit event ('by': 'Blade') at the blade-tip speed peak inside EVERY strike window (1..N hits),
    snapped within 0..3 frames after each hit's engine speed peak, sorted chronologically."""
    tip = np.asarray(c["sword"]["tip"], float)
    sp = np.r_[np.linalg.norm(np.diff(tip, axis=0), axis=1) * 60, 0.0]
    n = len(c["times"])
    hit_evs = []
    win_bounds = []
    for a_s, z_s in strike_windows:
        a = max(0, min(n - 1, int(round(float(a_s) * 60))))
        z = max(a, min(n - 1, int(round(float(z_s) * 60)) + 1))
        f = a + int(np.argmax(sp[a:z + 1]))
        hit_evs.append({"t": float(c["times"][f]), "name": "Hit", "by": "Blade"})
        win_bounds.append((a, z))
    c["events"] = hit_evs
    if not hit_evs:
        return c
    ev_rows = C.metrics(c, C.load_rig("r6")).get("events") or []
    for idx_h, ev_row in enumerate(ev_rows):
        if idx_h >= len(hit_evs):
            break
        if ev_row.get("peak_t") is not None:
            pk = int(round(float(ev_row["peak_t"]) * 60))
            a, z = win_bounds[idx_h]
            if a - 4 <= pk <= z + 4:
                cur_f = int(round(float(hit_evs[idx_h]["t"]) * 60))
                f = min(max(cur_f, pk), pk + 3, n - 1)
                hit_evs[idx_h]["t"] = float(c["times"][f])
    hit_evs.sort(key=lambda e: float(e["t"]))
    c["events"] = hit_evs
    return c


def parse_arms(a):
    """'habit:<h>:<whip>' -> (h, [whip, deg]); 'prior:<mode>:<whip>' -> (('prior', mode), ...); the whip's size from
    the loved free-arm whip band (its median, kept within 35-70 deg)"""
    parts = (a or HABITS[0]).split(":")
    deg = float(np.clip(vocab()["whip_deg"]["free_arm"]["p50"], 35, 70))
    src = ("prior", int(parts[1])) if parts[0] == "prior" else int(parts[1])
    return src, ([parts[2], deg] if len(parts) > 2 and parts[2] in WHIPS else None)


def apply_lead_in_ease(c, lead_frames=2, two_hand=False, spacing=0.5, length=5.03, grip=1.23, kind=None):
    """2-frame C1 lead-in ease guard: eliminates F0_VELOCITY_SPIKE by easing frames 1..lead_frames
    from frame 0 into frame (lead_frames + 1) with zero initial velocity while keeping frame 0
    exact, feet floor-planted, and weapon tracks strictly re-synced to the hands."""
    lf = int(lead_frames)
    times = c.get("times") or []
    n = len(times)
    if lf < 1 or n <= lf + 3:
        return c
    joints = c.get("joints") or {}
    if not joints:
        return c

    end_i = lf + 1
    # C1-continuous ease weights with zero slope at frame 0 (u(0)=0, u'(0)=0)
    # and smooth ramp into end_i so frame 0 -> frame 1 never spikes.
    for jname, jdata in joints.items():
        frames = jdata.get("frames")
        if not isinstance(frames, list) or len(frames) != n:
            continue
        f0 = frames[0]
        f_end = frames[end_i]
        for k in range(1, end_i):
            s = k / float(end_i)
            u = s * s * (2.0 - s)  # C1 at s=0 (du/ds=0) and gentle ramp into s=1 (du/ds=1)
            q_k = C.slerp(f0[:4], f_end[:4], u)
            p_k = [round(float(f0[4 + m]) + (float(f_end[4 + m]) - float(f0[4 + m])) * u, 6) for m in range(3)]
            frames[k] = [round(float(v), 6) for v in q_k] + p_k

    if isinstance(c.get("root"), list) and len(c["root"]) == n:
        r0 = c["root"][0]
        r_end = c["root"][end_i]
        for k in range(1, end_i):
            s = k / float(end_i)
            u = s * s * (2.0 - s)
            q_k = C.slerp(r0[:4], r_end[:4], u)
            p_k = [round(float(r0[4 + m]) + (float(r_end[4 + m]) - float(r0[4 + m])) * u, 5) for m in range(3)]
            c["root"][k] = [round(float(v), 6) for v in q_k] + p_k

    if isinstance(c.get("sword"), dict):
        import grip as GR  # noqa: PLC0415

        c["sword"] = blade_tracks(c, length, grip, kind, two_hand=two_hand, spacing=spacing)
        GR.add_grip(c)
    return c


def build(d, s, name, rng=None, intent=None, footwork=None, taste=None, root_travel=None, gesture_override=None, lead_in_frames=2):
    """-> (clip, build) for proc_candidates: the gesture's beats through the efforts (and an intent's aim) -> key poses
    -> springs -> the stance (stance_pass) -> feet -> the blade -> the Hit, then the lead step landed PLANT_FRAMES before
    the Hit (plant_before; the feet and the blade made again on the same body). footwork: FOOTWORK modes ('planted',
    'turning', 'passing', 'sliding', 'lunge', 'cross_step', 'pivot'). root_travel: optional {dx, dz, start_phase, end_phase}
    writing world travel into clip['root'] while keeping planted feet world-planted. gesture_override: optional compiled
    gesture dict (e.g. from gesture_synth.py) bypassing static dossier lookup."""
    import proc_kick as PK
    g = copy.deepcopy(gesture_override) if isinstance(gesture_override, dict) else gesture_for(d, name)
    ts = taste_of(taste)
    fw = footwork or ts["footwork"] or g.get("footwork") or "planted"
    if fw not in FOOTWORK:
        raise ValueError(f"proc_blade: footwork {fw!r} - one of {', '.join(FOOTWORK)}")
    s = {"time": 0.0, "weight": 0.0, "space": 0.0, "flow": 0.0, **(s or {})}
    beats, feet, end, _ = effort(g, s, intent, ts)
    feet = apply_footwork(feet, beats, g, fw)
    rec = g.get("recovery")                                 # (C1: effort stepped the lead foot back when it says back)
    if rec in (None, "back"):
        gd, fd, ed, _ = effort({**g, "recovery": "none"}, s, intent, ts)   # (the schedule as designed: does C1 apply?)
        why = recovery_plan(g, gd, fd, ed, float(s["time"]))[1]
        if rec is None and not why:
            rec = "undecided"                               # (it returns to its guard, its lead foot away: say back | none)
        elif rec == "back" and why in ("no room", "spin"):
            rec = f"back: {why}"                            # (it asked for the step back and could not have it: warned)
    S, keyed = spin_layer(beats)                            # a spin: its own yaw layer; the keys de-spun
    arms = parse_arms(s.get("arms"))
    rng = rng or PK.slide_ranges()
    # a beat's `stiff` (> 1) settles the springs faster on the segment after it (the finish: a snap, then STILL)
    bt_, by_ = [b["t"] for b in keyed], [float(b["torso"].get("yaw", 0.0)) * D2R for b in keyed]

    def yaw_of(tt):
        return float(np.interp(tt, bt_, by_))
    fc = {}                                                  # (two-handed: the arm boxes' facing, key to key)
    guard_fc = {}
    last_strike_i = max((i for i, b in enumerate(keyed) if b.get("phase") == "strike"), default=-1)
    poses = []
    for idx_b, b in enumerate(keyed):
        # On 2H clips that return to guard (trailing `rest` beats after the final strike), unwind
        # any accumulated 180-deg axial box flip back to the canonical beat-0 guard facing so
        # moveset chaining closes within <= 15 deg instead of ending rolled 160-180 deg.
        if g.get("two_hand") and guard_fc and last_strike_i >= 0 and idx_b > last_strike_i:
            ph_b = b.get("phase")
            if ph_b == "rest":
                fc = {k: np.array(v, float) for k, v in guard_fc.items()}
            elif isinstance(ph_b, (list, tuple)) and len(ph_b) >= 2 and ph_b[1] == "rest":
                for k_arm, gv in guard_fc.items():
                    if k_arm in fc:
                        cur_v = np.asarray(fc[k_arm], float)
                        if float(np.dot(cur_v, gv)) < 0.0:
                            # Guide intermediate recover beat halfway off the opposite facing so settle unwinds smoothly
                            mid_v = np.cross(np.array([0.0, 1.0, 0.0]), gv)
                            if float(np.linalg.norm(mid_v)) > 1e-6:
                                fc[k_arm] = unit(mid_v)
        p_b = key_pose(b, g, arms, feet, rng, yaw_of, fc)
        if idx_b == 0 and g.get("two_hand") and fc:
            guard_fc = {k: np.array(v, float) for k, v in fc.items()}
        poses.append({"pose": p_b, "t": b["t"], "stiff": float(b.get("stiff", 1.0)), "name": b["name"]})
    for k0, k1 in zip(poses, poses[1:]):                     # each key's quaternions on the previous key's hemisphere
        for j in J:                                          # (a sign flip sent the interpolation the long way round)
            if np.dot(k0["pose"][j][:4], k1["pose"][j][:4]) < 0:
                k1["pose"][j][:4] = [-x for x in k1["pose"][j][:4]]
    fl = float(s.get("flow", 0.0))
    pr = {"follow": {j: float(np.clip(v * (1 + 0.6 * fl) * float(ts["follow"]), 0.05, 0.9)) for j, v in FOLLOW.items()},
          "delay": dict(DRAG_S), "lean_v": 0.0, "lean_a": 0.0}
    c = P.sim(poses + [{"pose": poses[-1]["pose"], "t": end, "stiff": 1.0}], end, pr, plant=False, slide_range=rng,
              name=name, interp="hermite")
    c["loop"] = False
    body = apply_spin(c, S)                                  # the body's own path: the legs and the blade are made on it
    travel_spec = root_travel if root_travel is not None else g.get("root_travel")
    root_xyz = _travel_profile(beats, len(body["times"]), P.FPS, travel_spec)
    body_local = apply_root_to_body(body, root_xyz) if root_xyz is not None else body
    share = float(np.clip(vocab()["pivot_share"]["p50"] + 0.15 * float(s.get("space", 0.0)), 0.2, 0.95))
    sw = d["build"].get("sword") or {}
    strike_indices = [
        bi for bi, b in enumerate(beats)
        if b.get("phase") == "strike" and b.get("seg") != "through"
    ]
    if not strike_indices:
        strike_indices = [bi for bi, b in enumerate(beats) if b.get("phase") == "strike"]
    strike_windows = []
    for k_si, bi in enumerate(strike_indices):
        st_b = beats[bi]
        prev_b = beats[max(0, bi - 1)]
        w_a = float(prev_b["t"])
        w_z = float(st_b["t"]) + 0.06
        if k_si + 1 < len(strike_indices):
            next_prev = beats[max(0, strike_indices[k_si + 1] - 1)]
            w_z = min(w_z, max(w_a + 0.02, float(next_prev["t"]) - 0.02))
        strike_windows.append((w_a, w_z))
    import grip as GR

    def legs_and_blade(feet_):
        turn = turn_spans(feet_, g, TURN_SHARE) if fw in ("turning", "pivot") else None
        c = feet_pass(copy.deepcopy(body_local), g, feet_, share, rng, turn, root_xyz=root_xyz)
        if root_xyz is not None:
            c["root"] = [[0.0, 0.0, 0.0, 1.0, round(float(root_xyz[i, 0]), 5), 0.0, round(float(root_xyz[i, 2]), 5)]
                         for i in range(len(c["times"]))]
        if g.get("two_hand"):
            stage = all((b.get("sword") or {}).get("frame") in (None, "stage") for b in beats)
            c = hilt_pass(c, g, designed_blade(beats, len(c["times"])) if stage else None, beats=beats)
        c["sword"] = blade_tracks(c, float(sw.get("length", 5.03)), float(sw.get("grip", 1.23)), sw.get("kind"),
                                  two_hand=bool(g.get("two_hand")), spacing=float(g.get("grip_spacing", 0.5)))
        GR.add_grip(c)
        c = place_hits(c, strike_windows)
        if g.get("events_at"):
            # a move whose beat IS its moment (a drill's dead stop = the burst): the events on that beat's frame - the
            # Hit no later than 3 frames after the blade's last speed peak before it (the engine's rule; a dead stop
            # comes a few frames after the spin's last fastest frame)
            at = {b["name"]: b["t"] for b in beats}
            n = len(c["times"])
            tip = np.asarray(c["sword"]["tip"], float)
            sp = np.r_[0.0, np.linalg.norm(np.diff(tip, axis=0), axis=1)]
            evs = []
            clip_fps = float(c.get("fps") or 60.0)
            for nm, bn in g["events_at"].items():
                f = min(n - 1, int(round(at[bn] * clip_fps)))
                if nm == "Hit":
                    # a strike peak as the engine counts one (clip.metrics): a local speed peak reaching 40 % of the
                    # clip's top - the small bumps of the deceleration into a dead stop are not strikes (2026-11-05:
                    # counting them left the Hit 4-6 frames after the engine's peak)
                    top = float(sp.max())
                    pk = max((i for i in range(1, f + 1) if i + 1 < n and sp[i] >= 0.4 * top and sp[i] >= sp[i - 1]
                              and sp[i] > sp[i + 1]), default=f)
                    f = min(f, pk + 3)
                evs.append({"name": nm, "t": float(c["times"][f]), **({"by": "Blade"} if nm == "Hit" else {})})
            c["events"] = evs
        return c, turn

    import pass_audit as PA  # noqa: PLC0415
    rec_audit = PA.PassRecorder()
    rec_audit.snapshot(body, "sim")

    designed = feet                                          # (the schedule as the gesture and the efforts made it)
    feet = stance_pass(body_local, g, designed, rng, ts["stance_width"])
    c, turn = legs_and_blade(feet)
    rec_audit.snapshot(c, "stance_initial")
    for _ in range(2):                                       # the lead step lands PLANT_FRAMES before the Hit
        hit_t = next((float(e["t"]) for e in c["events"] if e.get("name") == "Hit"), None)
        # (retimed on the DESIGNED schedule, then stood again: a sole the stance had pushed out for a later landing
        # was out of the leg's reach at the earlier one - it landed short and skidded on, 2026-11-28)
        moved = plant_before(designed, g, hit_t) if hit_t is not None else None
        if moved is None:
            break
        designed = moved
        feet = stance_pass(body_local, g, designed, rng, ts["stance_width"])
        c, turn = legs_and_blade(feet)
    rec_audit.snapshot(c, "plant")
    if turn:
        c = drag_slides(c, turn)
    c["dossier"] = d["name"]
    c["hands"] = "two" if g.get("two_hand") else "right"
    import clip_beats as CB                                  # (its own beats in the clip: the sheet poses them, j6x7)
    c["beats"] = CB.from_keys([(b["t"], b.get("name")) for b in beats], float(c["times"][-1]))
    c["source"] = {"kind": "proc_blade", "gesture": g["name"], "efforts": {k: s[k] for k in ("time", "weight", "space", "flow")},
                   "arms": s.get("arms"), "pivot_share": round(share, 3), "footwork": fw,
                   "taste": {k: v for k, v in ts.items() if v != TASTE_DEFAULT[k] and k != "footwork"},
                   "feet": {leg: [{k: v for k, v in st_.items() if k in ("t", "at", "lift", "recover")} for st_ in steps]
                            for leg, steps in feet.items() if leg != "about"}}
    if root_xyz is not None:
        c["source"]["root_travel"] = {"dx": round(float(root_xyz[-1, 0]), 4), "dz": round(float(root_xyz[-1, 2]), 4)}
    if rec is not None:
        c["source"]["recovery"] = rec
    n_pre_polish = len(c["times"])
    polished = False
    if d["build"].get("polish") is not False:
        import shared_polish as SP  # noqa: PLC0415
        c = SP.apply_default(c, d["build"].get("polish"))
        polished = True
        rec_audit.snapshot(c, "polish")
    if d["build"].get("combat_polish"):
        import combat_polish as CP  # noqa: PLC0415
        cfg = d["build"]["combat_polish"] if isinstance(d["build"]["combat_polish"], dict) else {"weight": "medium"}
        c = CP.retime_combat(c, cfg)
        polished = True
        rec_audit.snapshot(c, "combat_polish")
    if polished and g.get("two_hand"):
        stage = all((b.get("sword") or {}).get("frame") in (None, "stage") for b in beats)
        b_line = designed_blade(beats, len(c["times"])) if (stage and len(c["times"]) == n_pre_polish) else None
        hilt_beats = beats
        if len(c["times"]) != n_pre_polish and isinstance(c.get("beats"), dict):
            hilt_beats = []
            for b in beats:
                bn = b.get("name")
                span = c["beats"].get(bn) if bn else None
                if isinstance(span, (list, tuple)) and len(span) == 2:
                    hilt_beats.append(dict(b, t=float(span[0])))
                else:
                    hilt_beats.append(b)
        c = hilt_pass(c, g, b_line, beats=hilt_beats)
        c["sword"] = blade_tracks(c, float(sw.get("length", 5.03)), float(sw.get("grip", 1.23)), sw.get("kind"),
                                  two_hand=True, spacing=float(g.get("grip_spacing", 0.5)))
        GR.add_grip(c)
        rec_audit.snapshot(c, "two_hand_reseat")
    if int(lead_in_frames or 0) > 0:
        c = apply_lead_in_ease(
            c,
            lead_frames=int(lead_in_frames),
            two_hand=bool(g.get("two_hand")),
            spacing=float(g.get("grip_spacing", 0.5)),
            length=float(sw.get("length", 5.03)),
            grip=float(sw.get("grip", 1.23)),
            kind=sw.get("kind"),
        )
        c["source"]["lead_in_frames"] = int(lead_in_frames)
        rec_audit.snapshot(c, "lead_in_ease")
    # Ensure every Hit stays 0..3 frames after its Blade speed peak even after polish/ease passes
    if c.get("events") and not g.get("events_at"):
        ev_chk = C.metrics(c, C.load_rig("r6")).get("events") or []
        hit_rows = [r for r in ev_chk if isinstance(r, dict) and r.get("name") == "Hit"]
        hit_evs = [e for e in c["events"] if isinstance(e, dict) and e.get("name") == "Hit"]
        clip_fps = float(c.get("fps") or 60.0)
        for ev_e, ev_row in zip(hit_evs, hit_rows):
            if ev_row.get("peak_t") is not None:
                pk_f = int(round(float(ev_row["peak_t"]) * clip_fps))
                cur_f = int(round(float(ev_e["t"]) * clip_fps))
                # Only snap within the same strike window (<= 12 frames); never pull an earlier combo hit onto a later hit's peak
                if abs(pk_f - cur_f) <= 12 and (cur_f < pk_f or cur_f > pk_f + 3):
                    fixed_f = min(max(cur_f, pk_f), pk_f + 2, len(c["times"]) - 1)
                    old_t = float(ev_e["t"])
                    new_t = float(c["times"][fixed_f])
                    ev_e["t"] = new_t
                    # Keep paired ActiveStart/Swing <= Hit and ActiveEnd >= Hit
                    for other in c["events"]:
                        if other is ev_e or not isinstance(other, dict):
                            continue
                        ot = float(other.get("t", 0.0))
                        if abs(ot - old_t) <= 0.16:
                            onm = other.get("name")
                            if onm == "ActiveStart" and ot > new_t:
                                other["t"] = float(c["times"][max(0, fixed_f - 1)])
                            elif onm == "Swing" and ot > new_t:
                                other["t"] = float(c["times"][max(0, fixed_f - 2)])
                            elif onm == "ActiveEnd" and ot < new_t:
                                other["t"] = float(c["times"][min(len(c["times"]) - 1, fixed_f + 1)])
        _ev_rank = {"Swing": 10, "ActiveStart": 20, "Smear": 25, "Hit": 30, "ActiveEnd": 40}
        c["events"].sort(key=lambda e: (float(e.get("t", 0.0)), _ev_rank.get(str(e.get("name", "")), 50)))
    c["pass_record"] = rec_audit.compare()
    return c, {**d["build"], "slides": "weapon_vocab", "gesture": g["name"], "footwork": fw}


# ---------------------------------------------------------------- the vocabulary gate + the calibration numbers
def vocab_check(c):
    """-> (fails, warns, numbers): every limb against the loved weapon vocabulary. FAIL = a limb frozen below the loved
    MINIMUM on both its slide and its swing (no loved clip is); WARN = a number outside the loved p10-p90"""
    import r6_vocab as RV
    V = vocab()
    hit = next((float(e["t"]) for e in c.get("events", []) if e.get("name") == "Hit"), None)
    row = RV.weapon_row(c, pk=None if hit is None else int(round(hit * 60)))   # OUR strike is the Hit (a flourish
    # can turn the arm as fast; the loved swings' arm peak is their cut)
    nums = {"torso_peak_deg_s": row["torso_peak_deg_s"], "torso_turn_deg": row["torso_turn_deg"],
            "pivot_share": row["pivot_share"], "whip_sword_arm": row["whip"]["sword_arm"], "whip_free_arm": row["whip"]["free_arm"],
            "lag_head": row["lag"]["head"], "lag_sword_arm": row["lag"]["sword_arm"], "lag_free_arm": row["lag"]["free_arm"]}
    fails, warns = [], []
    for r in RV.WROLE:
        sl = float(np.percentile([np.linalg.norm(row["slides"][r][ph]) for ph in RV.WPH], 95))
        nums[f"slide_{r}"] = sl
        nums[f"swing_{r}"] = row["swing"][r]
        if sl < V["slide_p95"][r]["min"] and row["swing"][r] < V["swing_deg"][r]["min"]:
            fails.append(f"vocab: {r} frozen (slide {sl:.2f} < {V['slide_p95'][r]['min']}, swing {row['swing'][r]:.0f} < {V['swing_deg'][r]['min']})")
    bands = {"torso_peak_deg_s": V["torso_peak_deg_s"], "pivot_share": V["pivot_share"], "whip_free_arm": V["whip_deg"]["free_arm"],
             "whip_sword_arm": V["whip_deg"]["sword_arm"], **{f"slide_{r}": V["slide_p95"][r] for r in RV.WROLE},
             **{f"swing_{r}": V["swing_deg"][r] for r in RV.WROLE}}
    for k, bd in bands.items():
        v = nums.get(k)
        if v is not None and not (bd["p10"] <= v <= bd["p90"]):
            warns.append(f"{k} {v:.2f} outside loved p10-p90 [{bd['p10']}, {bd['p90']}]")
    return fails, warns, {k: (round(v, 3) if isinstance(v, float) else v) for k, v in nums.items()}


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8")
    import proc_dossier as DS
    a = sys.argv[1:]
    d = DS.require(a[a.index("--dossier") + 1])
    s = json.loads(a[a.index("--genome") + 1]) if "--genome" in a else {}
    c, b = build(d, s, a[0])
    out = a[a.index("--out") + 1] if "--out" in a else os.path.join("_artifacts", "gt-anim", "blade", f"{a[0]}.clip.json")
    os.makedirs(os.path.dirname(out), exist_ok=True)
    json.dump(c, open(out, "w", encoding="utf-8"))
    f, w, nums = vocab_check(c)
    print(json.dumps({"clip": out, "hit": c["events"], "vocab_fails": f, "vocab_warns": w, "numbers": nums}, indent=1))
