"""motion_core.py — Single shared motion-math core for Parallax R6/R15 animation tools.

Consolidates duplicated spline/easing math, FPS-agnostic frame<->time conversions,
foot-planting schedules & IK pinning, hit-peak alignment (eliminating hardcoded 60 fps
assumptions), support-polygon COM balance analysis & correction, breathing + head-lead
attention layering, and error-bounded keyframe reduction into one canonical module.
"""
from __future__ import annotations

import copy
import math
import os
import sys
from typing import Any, Callable

import numpy as np

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.abspath(os.path.join(HERE, "..", ".."))
if HERE not in sys.path:
    sys.path.insert(0, HERE)

import clip as C  # noqa: E402

DEFAULT_FPS: float = 60.0
R6_JOINTS: tuple[str, ...] = ("Torso", "Head", "Right Arm", "Left Arm", "Right Leg", "Left Leg")
R6_FLOOR_Y: float = -3.0

R6_PART_MASS: dict[str, float] = {
    "Torso": 4.0,
    "Head": 1.0,
    "Right Arm": 1.2,
    "Left Arm": 1.2,
    "Right Leg": 1.6,
    "Left Leg": 1.6,
}


# ------------------------------------------------------------------ FPS & frame math
def clip_fps(clip: dict[str, Any] | None, default: float = DEFAULT_FPS) -> float:
    """Return the clip's true FPS from clip['fps'] or clip['times'], never assuming 60."""
    if not isinstance(clip, dict):
        return float(default)
    raw = clip.get("fps")
    if isinstance(raw, (int, float)) and not isinstance(raw, bool) and float(raw) > 0:
        return float(raw)
    times = clip.get("times") or []
    if len(times) >= 2:
        dt = float(times[1]) - float(times[0])
        if dt > 1e-6:
            return round(1.0 / dt, 3)
    return float(default)


def time_to_frame(t: float, fps: float = DEFAULT_FPS, n_frames: int | None = None) -> int:
    """Convert time in seconds to a clamped frame index at the given FPS."""
    eff_fps = max(float(fps), 1e-6)
    f = int(round(float(t) * eff_fps))
    if n_frames is not None and int(n_frames) > 0:
        return max(0, min(int(n_frames) - 1, f))
    return max(0, f)


def frame_to_time(frame: int | float, fps: float = DEFAULT_FPS) -> float:
    """Convert a frame index to time in seconds at the given FPS."""
    return float(frame) / max(float(fps), 1e-6)


# ------------------------------------------------------------------ Vector, spline & easing math
def unit_vec(
    v: Any,
    fallback: list[float] | tuple[float, ...] | np.ndarray | None = None,
) -> np.ndarray:
    """Safely normalize a vector; returns fallback (or zeros) when norm is degenerate."""
    a = np.asarray(v, dtype=float)
    n = float(np.linalg.norm(a))
    if n > 1e-9:
        return a / n
    if fallback is not None:
        return np.asarray(fallback, dtype=float)
    return np.zeros_like(a)


def eval_ease(name: str, u: float) -> float:
    """Unified easing curve evaluator shared across all builders.

    Supports classic curves (linear, quad, cubic, bezier/smoothstep, lead_in) plus sharp
    Battlegrounds / Moon Animator hold-whip-hold curves (quart, quint, expo, circ, back,
    sine, constant, snap_whip / hold_whip_hold).
    """
    t = max(0.0, min(1.0, float(u)))
    e = str(name or "cubic_inout").strip().lower()
    if e == "linear":
        return t
    if e == "constant":
        return 0.0 if t < 1.0 else 1.0
    if e == "quad_in":
        return t * t
    if e == "quad_out":
        return 1.0 - (1.0 - t) * (1.0 - t)
    if e == "quad_inout":
        return 2.0 * t * t if t < 0.5 else 1.0 - ((-2.0 * t + 2.0) ** 2) / 2.0
    if e == "cubic_in":
        return t * t * t
    if e == "cubic_out":
        return 1.0 - (1.0 - t) ** 3
    if e in ("bezier", "smoothstep"):
        return t * t * (3.0 - 2.0 * t)
    if e == "lead_in":
        return t * t * (2.0 - t)
    if e == "sine_in":
        return 1.0 - math.cos(t * math.pi * 0.5)
    if e == "sine_out":
        return math.sin(t * math.pi * 0.5)
    if e == "sine_inout":
        return -(math.cos(math.pi * t) - 1.0) * 0.5
    if e == "quart_in":
        return t ** 4
    if e == "quart_out":
        return 1.0 - (1.0 - t) ** 4
    if e == "quart_inout":
        return 8.0 * (t ** 4) if t < 0.5 else 1.0 - ((-2.0 * t + 2.0) ** 4) / 2.0
    if e == "quint_in":
        return t ** 5
    if e == "quint_out":
        return 1.0 - (1.0 - t) ** 5
    if e == "quint_inout":
        return 16.0 * (t ** 5) if t < 0.5 else 1.0 - ((-2.0 * t + 2.0) ** 5) / 2.0
    if e == "expo_in":
        return 0.0 if t <= 0.0 else (2.0 ** (10.0 * (t - 1.0)))
    if e == "expo_out":
        return 1.0 if t >= 1.0 else (1.0 - 2.0 ** (-10.0 * t))
    if e in ("expo_inout", "snap_whip", "hold_whip_hold"):
        if t <= 0.0:
            return 0.0
        if t >= 1.0:
            return 1.0
        if t < 0.5:
            return (2.0 ** (20.0 * t - 10.0)) * 0.5
        return (2.0 - 2.0 ** (-20.0 * t + 10.0)) * 0.5
    if e == "circ_in":
        return 1.0 - math.sqrt(max(0.0, 1.0 - t * t))
    if e == "circ_out":
        return math.sqrt(max(0.0, 1.0 - (t - 1.0) ** 2))
    if e == "circ_inout":
        if t < 0.5:
            return (1.0 - math.sqrt(max(0.0, 1.0 - (2.0 * t) ** 2))) * 0.5
        return (math.sqrt(max(0.0, 1.0 - (-2.0 * t + 2.0) ** 2)) + 1.0) * 0.5
    if e == "back_in":
        c1 = 1.70158
        c3 = c1 + 1.0
        return c3 * t * t * t - c1 * t * t
    if e == "back_out":
        c1 = 1.70158
        c3 = c1 + 1.0
        tm = t - 1.0
        return 1.0 + c3 * tm * tm * tm + c1 * tm * tm
    if e == "back_inout":
        c1 = 1.70158
        c2 = c1 * 1.525
        if t < 0.5:
            return (((2.0 * t) ** 2) * ((c2 + 1.0) * 2.0 * t - c2)) * 0.5
        return (((2.0 * t - 2.0) ** 2) * ((c2 + 1.0) * (2.0 * t - 2.0) + c2) + 2.0) * 0.5
    # cubic_inout default
    return 4.0 * t * t * t if t < 0.5 else 1.0 - ((-2.0 * t + 2.0) ** 3) / 2.0


def slerp_quat(
    q0: Any,
    q1: Any,
    u: float,
    *,
    shortest: bool = True,
) -> np.ndarray:
    """True spherical linear interpolation (SLERP) on unit quaternions [qx, qy, qz, qw].

    Supports slight overshoot/undershoot parameters `u` (e.g. from `back_out` / `back_in`)
    via geodesic angle extrapolation without component-wise distortion.
    """
    a = np.asarray(q0, dtype=float)[:4].copy()
    b = np.asarray(q1, dtype=float)[:4].copy()
    na = float(np.linalg.norm(a))
    nb = float(np.linalg.norm(b))
    a = a / na if na > 1e-12 else np.array([0.0, 0.0, 0.0, 1.0], dtype=float)
    b = b / nb if nb > 1e-12 else np.array([0.0, 0.0, 0.0, 1.0], dtype=float)
    dot = float(np.dot(a, b))
    if shortest and dot < 0.0:
        b = -b
        dot = -dot
    dot = max(-1.0, min(1.0, dot))
    uf = float(u)
    if dot > 0.9995:
        q = a + (b - a) * uf
        nq = float(np.linalg.norm(q))
        return q / nq if nq > 1e-12 else a
    theta = math.acos(dot)
    sin_t = math.sin(theta)
    if abs(sin_t) < 1e-9:
        q = a + (b - a) * uf
    else:
        w0 = math.sin((1.0 - uf) * theta) / sin_t
        w1 = math.sin(uf * theta) / sin_t
        q = w0 * a + w1 * b
    nq = float(np.linalg.norm(q))
    return q / nq if nq > 1e-12 else a


def ensure_quat_continuity(quats: np.ndarray) -> np.ndarray:
    """Enforce quaternion hemisphere continuity dot(q[i], q[i-1]) >= 0 across a [T, 4] track."""
    arr = np.asarray(quats, dtype=float).copy()
    if arr.ndim != 2 or arr.shape[0] < 2 or arr.shape[1] != 4:
        return arr
    for i in range(arr.shape[0]):
        nrm = float(np.linalg.norm(arr[i]))
        if nrm > 1e-12:
            arr[i] /= nrm
        else:
            arr[i] = np.array([0.0, 0.0, 0.0, 1.0], dtype=float)
        if i > 0 and float(np.dot(arr[i], arr[i - 1])) < 0.0:
            arr[i] = -arr[i]
    return arr


def slerp_pose_frames(
    frame_a: list[float] | np.ndarray,
    frame_b: list[float] | np.ndarray,
    u: float,
    *,
    ease: str = "linear",
) -> list[float]:
    """Interpolate two 7-float [qx, qy, qz, qw, px, py, pz] frames using eased SLERP + lerp."""
    e = eval_ease(ease, u)
    q = slerp_quat(frame_a[:4], frame_b[:4], e, shortest=True)
    pa = np.asarray(frame_a[4:7], dtype=float)
    pb = np.asarray(frame_b[4:7], dtype=float)
    p = pa * (1.0 - e) + pb * e
    return [round(float(v), 6) for v in q] + [round(float(v), 6) for v in p]


def reinterpolate_clip_slerp(
    clip: dict[str, Any],
    key_frames: list[int],
    segment_eases: list[str] | dict[int, str] | None = None,
    *,
    upgrade_bezier: str | None = "expo_inout",
    joints: list[str] | tuple[str, ...] | None = None,
) -> dict[str, Any]:
    """Re-sample segments between `key_frames` with true SLERP + sharp Battlegrounds easing.

    Preserves exact authored key poses at `key_frames` while replacing mushy component-wise
    AUTO_CLAMPED Bezier transitions with geodesic SLERP and crisp hold-whip-hold spacing.
    """
    out = copy.deepcopy(clip)
    times = out.get("times") or []
    n = len(times)
    if n < 3 or not key_frames or len(key_frames) < 2:
        return out

    kf = sorted({max(0, min(n - 1, int(f))) for f in key_frames})
    if len(kf) < 2:
        return out

    def _seg_ease(seg_idx: int, f0: int) -> str:
        raw = "bezier"
        if isinstance(segment_eases, dict):
            raw = str(segment_eases.get(f0, "bezier"))
        elif isinstance(segment_eases, list) and seg_idx < len(segment_eases):
            raw = str(segment_eases[seg_idx])
        if upgrade_bezier and raw.strip().lower() in ("", "bezier", "smoothstep"):
            return str(upgrade_bezier)
        return raw

    jmap = out.get("joints") or {}
    target_joints = list(joints) if joints is not None else list(jmap.keys())
    for jname in target_joints:
        jd = jmap.get(jname)
        if not isinstance(jd, dict):
            continue
        fr = jd.get("frames")
        if not isinstance(fr, list) or len(fr) != n:
            continue
        new_fr = [list(row) for row in fr]
        for seg_idx, (f0, f1) in enumerate(zip(kf, kf[1:])):
            span = f1 - f0
            if span <= 1:
                continue
            ease_nm = _seg_ease(seg_idx, f0)
            fa = fr[f0]
            fb = fr[f1]
            for f in range(f0 + 1, f1):
                u = (f - f0) / float(span)
                new_fr[f] = slerp_pose_frames(fa, fb, u, ease=ease_nm)
        # Enforce hemisphere continuity across entire track
        qs = ensure_quat_continuity(np.asarray([row[:4] for row in new_fr], dtype=float))
        for i in range(n):
            new_fr[i] = [round(float(v), 6) for v in qs[i]] + [round(float(v), 6) for v in new_fr[i][4:7]]
        jd["frames"] = new_fr

    # Also re-interpolate root track if present
    rt = out.get("root")
    if isinstance(rt, list) and len(rt) == n:
        new_rt = [list(row) for row in rt]
        for seg_idx, (f0, f1) in enumerate(zip(kf, kf[1:])):
            span = f1 - f0
            if span <= 1:
                continue
            ease_nm = _seg_ease(seg_idx, f0)
            for f in range(f0 + 1, f1):
                u = (f - f0) / float(span)
                new_rt[f] = slerp_pose_frames(rt[f0], rt[f1], u, ease=ease_nm)
        qs = ensure_quat_continuity(np.asarray([row[:4] for row in new_rt], dtype=float))
        for i in range(n):
            new_rt[i] = [round(float(v), 6) for v in qs[i]] + [round(float(v), 6) for v in new_rt[i][4:7]]
        out["root"] = new_rt

    return out


def measure_spacing_profile(
    clip: dict[str, Any],
    *,
    joints: list[str] | tuple[str, ...] | None = None,
    hold_deg_s: float = 60.0,
    whip_deg_s: float = 400.0,
) -> dict[str, Any]:
    """Measure HQ_Combat hold / mush / whip spacing fractions and peak angular velocity (deg/s)."""
    times = np.asarray(clip.get("times") or [], dtype=float)
    n = len(times)
    if n < 2:
        return {
            "hold_frac": 1.0,
            "mush_frac": 0.0,
            "whip_frac": 0.0,
            "peak_deg_s": 0.0,
            "median_deg_s": 0.0,
            "whip_ratio": 0.0,
            "n_transitions": 0,
        }
    eff_fps = clip_fps(clip)
    dt = np.maximum(np.diff(times), 1.0 / max(eff_fps * 10.0, 1.0))
    jmap = clip.get("joints") or {}
    jlist = list(joints) if joints is not None else [j for j in R6_JOINTS if j in jmap]
    max_vel = np.zeros(n - 1, dtype=float)
    for jn in jlist:
        fr = (jmap.get(jn) or {}).get("frames") or []
        if len(fr) != n:
            continue
        qs = ensure_quat_continuity(np.asarray([row[:4] for row in fr], dtype=float))
        dots = np.clip(np.abs(np.sum(qs[:-1] * qs[1:], axis=1)), 0.0, 1.0)
        angs = np.degrees(2.0 * np.arccos(dots)) / dt
        max_vel = np.maximum(max_vel, angs)

    n_tr = len(max_vel)
    hold_n = int(np.sum(max_vel < float(hold_deg_s)))
    whip_n = int(np.sum(max_vel > float(whip_deg_s)))
    mush_n = n_tr - hold_n - whip_n
    peak = float(np.max(max_vel)) if n_tr else 0.0
    med = float(np.median(max_vel)) if n_tr else 0.0
    return {
        "hold_frac": round(hold_n / float(n_tr), 4),
        "mush_frac": round(mush_n / float(n_tr), 4),
        "whip_frac": round(whip_n / float(n_tr), 4),
        "peak_deg_s": round(peak, 2),
        "median_deg_s": round(med, 2),
        "whip_ratio": round(peak / max(med, 1.0), 2),
        "n_transitions": n_tr,
    }


def smoothstep(u: float) -> float:
    """Canonical C1 smoothstep curve u^2 * (3 - 2u) clamped to [0, 1]."""
    return eval_ease("smoothstep", u)


def catmull_rom(p0: Any, p1: Any, p2: Any, p3: Any, u: float) -> np.ndarray:
    """Evaluate a uniform Catmull-Rom cubic spline segment at u in [0, 1]."""
    t = max(0.0, min(1.0, float(u)))
    a0 = np.asarray(p0, dtype=float)
    a1 = np.asarray(p1, dtype=float)
    a2 = np.asarray(p2, dtype=float)
    a3 = np.asarray(p3, dtype=float)
    t2 = t * t
    t3 = t2 * t
    return 0.5 * (
        2.0 * a1
        + (a2 - a0) * t
        + (2.0 * a0 - 5.0 * a1 + 4.0 * a2 - a3) * t2
        + (3.0 * a1 - a0 - 3.0 * a2 + a3) * t3
    )


def retime_piecewise(t: float, old: list[float] | np.ndarray, new: list[float] | np.ndarray) -> float:
    """Piecewise-linear retime mapping old timestamps -> new timestamps, preserving tail offsets."""
    tv = float(t)
    if len(old) == 0 or len(new) == 0:
        return tv
    o0 = float(old[0])
    n0 = float(new[0])
    if tv <= o0:
        return tv + (n0 - o0)
    for a0, a1, b0, b1 in zip(old, old[1:], new, new[1:]):
        fa0, fa1, fb0, fb1 = float(a0), float(a1), float(b0), float(b1)
        if tv <= fa1:
            return fb0 + (tv - fa0) * (fb1 - fb0) / max(fa1 - fa0, 1e-9)
    return tv - float(old[-1]) + float(new[-1])


def smooth_track(
    ts: list[float] | np.ndarray,
    vs: list[float] | np.ndarray,
    n: int,
    *,
    fps: float = DEFAULT_FPS,
    w: int = 4,
) -> np.ndarray:
    """Sample (ts, vs) on an n-frame grid at `fps` and box-smooth with half-width `w`."""
    eff_fps = max(float(fps), 1e-6)
    x = np.interp(np.arange(int(n), dtype=float) / eff_fps, ts, vs)
    if w <= 0 or len(x) <= 1:
        return x
    pad = np.r_[x[:1].repeat(w), x, x[-1:].repeat(w)]
    return np.convolve(pad, np.ones(2 * w + 1) / (2 * w + 1), "valid")


# ------------------------------------------------------------------ FPS-preserving R6 array helpers
def clip_arrays(
    clip: dict[str, Any],
    joints: list[str] | tuple[str, ...] = R6_JOINTS,
) -> tuple[np.ndarray, np.ndarray]:
    """Extract (q [T, J, 4], p [T, J, 3]) numpy arrays from a clip dict."""
    t_len = len(clip.get("times") or [])
    q = np.array([[clip["joints"][j]["frames"][t][:4] for j in joints] for t in range(t_len)], dtype=float)
    p = np.array([[clip["joints"][j]["frames"][t][4:7] for j in joints] for t in range(t_len)], dtype=float)
    return q, p


def set_clip_arrays(
    clip: dict[str, Any],
    q: np.ndarray,
    p: np.ndarray,
    *,
    joints: list[str] | tuple[str, ...] = R6_JOINTS,
    fps: float | None = None,
) -> dict[str, Any]:
    """Write (q, p) arrays back into a copy of `clip` while preserving dynamic FPS and time grid."""
    out = copy.deepcopy(clip)
    eff_fps = clip_fps(clip) if fps is None else float(fps)
    eff_fps = max(eff_fps, 1e-6)
    n = len(q)
    for k, j in enumerate(joints):
        out["joints"][j] = {
            "frames": [list(map(float, q[t, k])) + list(map(float, p[t, k])) for t in range(n)]
        }
    out["times"] = [round(t / eff_fps, 6) for t in range(n)]
    out["fps"] = int(round(eff_fps)) if abs(eff_fps - round(eff_fps)) < 1e-6 else round(eff_fps, 3)
    if "duration" in out and out["times"]:
        out["duration"] = out["times"][-1]
    return out


# ------------------------------------------------------------------ Foot-planting & sole schedule math
def eval_foot_sole(
    steps: list[dict[str, Any]],
    t: float,
    yaw_of: Callable[[float], float] | None = None,
) -> np.ndarray:
    """Evaluate (x, lift, z) of a foot at time `t` from its step schedule."""
    yaw_fn = yaw_of or (lambda _t: 0.0)

    def _xz(st: dict[str, Any], at_t: float) -> np.ndarray:
        a = np.asarray(st["at"], dtype=float)
        if not st.get("orbit"):
            return a
        y = float(yaw_fn(at_t))
        return np.array(
            [a[0] * math.cos(y) + a[1] * math.sin(y), -a[0] * math.sin(y) + a[1] * math.cos(y)],
            dtype=float,
        )

    if t <= float(steps[0]["t"]):
        a = _xz(steps[0], float(steps[0]["t"]))
        return np.array([a[0], 0.0, a[1]], dtype=float)
    for s0, s1 in zip(steps, steps[1:]):
        if t <= float(s1["t"]):
            u = (float(t) - float(s0["t"])) / max(float(s1["t"]) - float(s0["t"]), 1e-9)
            e = smoothstep(u)
            if s0.get("orbit") and s1.get("orbit"):
                a, z = _xz(s0, t), _xz(s1, t)
                h = float(s1["skim"]) if s1.get("skim") else float(s0.get("skim", 0.0)) * (1.0 - e)
            else:
                a, z = _xz(s0, float(s0["t"])), _xz(s1, float(s1["t"]))
                h = float(s1.get("lift", 0.0)) * math.sin(math.pi * u) if float(np.linalg.norm(z - a)) > 1e-6 else 0.0
            v = a + (z - a) * e
            return np.array([v[0], h, v[1]], dtype=float)
    a = _xz(steps[-1], float(steps[-1]["t"]))
    return np.array([a[0], 0.0, a[1]], dtype=float)


def planted_foot_spans(steps: list[dict[str, Any]]) -> list[tuple[float, float, int]]:
    """Return [(t0, t1, first_step_idx)] spans where a foot stays planted in one spot."""
    out: list[tuple[float, float, int]] = []
    for i, (a, b) in enumerate(zip(steps, steps[1:])):
        if np.allclose(a["at"], b["at"]) and not b.get("lift") and not a.get("orbit") and not b.get("orbit"):
            out.append((float(a["t"]), float(b["t"]), i))
    return out


def plant_lead_before_hit(
    feet: dict[str, Any],
    lead_leg: str,
    hit_t: float,
    *,
    plant_frames: int = 4,
    fps: float = DEFAULT_FPS,
) -> dict[str, Any] | None:
    """Shift the lead step's landing so it plants at least `plant_frames` before `hit_t` at `fps`."""
    lead = feet.get(lead_leg) or []
    lands = [i for i, st in enumerate(lead) if i > 0 and st.get("lift") and not st.get("orbit") and not st.get("recover")]
    if not lands:
        return None
    eff_fps = max(float(fps), 1e-6)
    i = min(lands, key=lambda k: abs(float(lead[k]["t"]) - float(hit_t)))
    want = float(hit_t) - float(plant_frames) / eff_fps
    if float(lead[i]["t"]) <= want + 1e-6 or abs(float(lead[i]["t"]) - float(hit_t)) > 0.3:
        return None
    new = copy.deepcopy(feet)
    st = new[lead_leg]
    dt = float(st[i]["t"]) - want
    floor_t = float(st[i - 2]["t"]) + 1.0 / eff_fps if i >= 2 else 0.0
    st[i]["t"] = round(want, 4)
    st[i - 1]["t"] = round(max(floor_t, float(st[i - 1]["t"]) - dt), 4)
    if st[i - 1]["t"] >= st[i]["t"]:
        st[i - 1]["t"] = round(max(floor_t, st[i]["t"] - 2.0 / eff_fps), 4)
    return new


def pin_planted_feet(
    clip: dict[str, Any],
    rng: dict[str, tuple[np.ndarray, np.ndarray]] | None = None,
    *,
    legs: tuple[str, ...] = ("Right Leg", "Left Leg"),
    touch: float = 0.06,
    release: int = 4,
    fps: float | None = None,
) -> dict[str, Any]:
    """FPS-agnostic grounded-foot pinning: locks soles within `touch` of floor and releases lift-first."""
    import proc_director as DR  # noqa: PLC0415
    import proc_r6 as P  # noqa: PLC0415

    eff_fps = clip_fps(clip) if fps is None else float(fps)
    rel_frames = max(1, int(round(release * (eff_fps / DEFAULT_FPS))))
    lo_hi = rng or {leg: (np.full(3, -0.6), np.full(3, 0.6)) for leg in ("Right Leg", "Left Leg")}
    q, p = clip_arrays(clip)
    n = len(q)
    for leg in legs:
        k = R6_JOINTS.index(leg)
        sole = np.array([P.sole_char(q[t, 0], p[t, 0], q[t, k], p[t, k], leg) for t in range(n)], dtype=float)
        down = sole[:, 1] <= P.FLOOR + touch
        t = 0
        while t < n:
            if not down[t]:
                t += 1
                continue
            s = t
            while t < n and down[t]:
                t += 1
            spot = sole[s].copy()
            spot[1] = P.FLOOR
            for f in range(s, t):
                q[f, k], p[f, k] = DR.leg_ik_keep(q[f, 0], p[f, 0], q[f, k], p[f, k], leg, spot, *lo_hi[leg])
            for i, f in enumerate(range(t, min(n, t + rel_frames))):
                u = smoothstep(1.0 - (i + 1) / float(rel_frames + 1))
                goal = np.array(
                    [spot[0] * u + sole[f, 0] * (1.0 - u), max(sole[f, 1], P.FLOOR), spot[2] * u + sole[f, 2] * (1.0 - u)],
                    dtype=float,
                )
                q[f, k], p[f, k] = DR.leg_ik_keep(q[f, 0], p[f, 0], q[f, k], p[f, k], leg, goal, *lo_hi[leg])
    dig = np.array(
        [
            max(
                0.0,
                P.FLOOR
                - min(
                    P.sole_char(q[f, 0], p[f, 0], q[f, kk], p[f, kk], lg)[1]
                    for kk, lg in ((4, "Right Leg"), (5, "Left Leg"))
                ),
            )
            for f in range(n)
        ],
        dtype=float,
    )
    if dig.max() > 0:
        lift = np.array([dig[max(0, f - 2) : f + 3].max() for f in range(n)], dtype=float)
        p[:, 0, 1] += np.maximum(
            np.convolve(np.r_[lift[:1].repeat(2), lift, lift[-1:].repeat(2)], np.ones(5) / 5.0, "valid"),
            dig,
        )
    return set_clip_arrays(clip, q, p, fps=eff_fps)


# ------------------------------------------------------------------ Hit-timing alignment (FPS-agnostic)
def snap_hit_to_local_peak(
    clip: dict[str, Any],
    t_hit: float,
    *,
    event_index: int = 0,
    max_lag_frames: int = 3,
    max_window_frames: int | None = None,
    rig: dict[str, Any] | None = None,
    root: str = ROOT,
) -> float:
    """Snap a Hit timestamp onto the clip's own frame grid 0..max_lag_frames after its metrics peak."""
    times = clip.get("times") or []
    n = len(times)
    if n < 2:
        return float(t_hit)
    fps = clip_fps(clip)
    rig_obj = rig or C.load_rig(clip.get("rig", "R6"), root=root)
    ev_rows = C.metrics(clip, rig_obj).get("events") or []
    if event_index >= len(ev_rows):
        return float(t_hit)
    ev = ev_rows[event_index]
    if not isinstance(ev, dict) or ev.get("peak_t") is None:
        return float(t_hit)
    pk_f = time_to_frame(float(ev["peak_t"]), fps, n)
    cur_f = time_to_frame(float(t_hit), fps, n)
    if max_window_frames is not None and abs(pk_f - cur_f) > int(max_window_frames):
        return float(t_hit)
    f = min(max(cur_f, pk_f), pk_f + int(max_lag_frames), n - 1)
    return float(times[f])


def place_hit_events(
    clip: dict[str, Any],
    strike_windows: list[tuple[float, float]],
    *,
    striker: str = "Blade",
    max_lag_frames: int = 3,
    rig: dict[str, Any] | None = None,
    root: str = ROOT,
) -> dict[str, Any]:
    """Place one Hit event at the striker speed peak inside every strike window (FPS-agnostic)."""
    out = copy.deepcopy(clip)
    times = out.get("times") or []
    n = len(times)
    if n < 2 or not strike_windows:
        out["events"] = []
        return out
    fps = clip_fps(out)
    sw = out.get("sword") if isinstance(out.get("sword"), dict) else None
    if sw and isinstance(sw.get("tip"), list) and len(sw["tip"]) == n:
        pts = np.asarray(sw["tip"], dtype=float)
    else:
        rig_obj = rig or C.load_rig(out.get("rig", "R6"), root=root)
        wf = C.world_frames(out, rig_obj)
        part = striker if striker in wf[0] else "Right Arm"
        hand_loc = np.array([0.0, -1.0, 0.0, 1.0])
        pts = np.array([(f[part] @ hand_loc)[:3] for f in wf], dtype=float)

    sp = np.r_[np.linalg.norm(np.diff(pts, axis=0), axis=1) * fps, 0.0]
    hit_evs: list[dict[str, Any]] = []
    win_bounds: list[tuple[int, int]] = []
    for a_s, z_s in strike_windows:
        a = time_to_frame(float(a_s), fps, n)
        z = max(a, min(n - 1, time_to_frame(float(z_s), fps, n) + 1))
        f = a + int(np.argmax(sp[a : z + 1]))
        hit_evs.append({"t": float(times[f]), "name": "Hit", "by": striker})
        win_bounds.append((a, z))
    out["events"] = hit_evs
    rig_obj = rig or C.load_rig(out.get("rig", "R6"), root=root)
    ev_rows = C.metrics(out, rig_obj).get("events") or []
    slack = max(4, int(round(4.0 * (fps / DEFAULT_FPS))))
    for idx_h, ev_row in enumerate(ev_rows):
        if idx_h >= len(hit_evs):
            break
        if isinstance(ev_row, dict) and ev_row.get("peak_t") is not None:
            pk = time_to_frame(float(ev_row["peak_t"]), fps, n)
            a, z = win_bounds[idx_h]
            if a - slack <= pk <= z + slack:
                cur_f = time_to_frame(float(hit_evs[idx_h]["t"]), fps, n)
                f = min(max(cur_f, pk), pk + int(max_lag_frames), n - 1)
                hit_evs[idx_h]["t"] = float(times[f])
    hit_evs.sort(key=lambda e: float(e["t"]))
    out["events"] = hit_evs
    return out


def align_hit_to_peak(
    clip: dict[str, Any],
    rig: dict[str, Any] | None = None,
    *,
    max_window_s: float = 0.20,
    max_lag_frames: int = 2,
    root: str = ROOT,
) -> dict[str, Any]:
    """FPS-agnostic Hit event alignment: snaps each Hit 0..max_lag_frames after its local striker speed peak."""
    out = copy.deepcopy(clip)
    events = out.get("events") or []
    if not events:
        return out
    fps = clip_fps(out)
    rig_obj = rig or C.load_rig(out.get("rig", "R6"), root=root)
    times = np.asarray(out.get("times") or [], dtype=float)
    n = len(times)
    if n < 3:
        return out

    # Striker track: sword tip if present, else Right Arm hand
    sw = out.get("sword") if isinstance(out.get("sword"), dict) else None
    if sw and isinstance(sw.get("tip"), list) and len(sw["tip"]) == n:
        pts = np.asarray(sw["tip"], dtype=float)
    else:
        wf = C.world_frames(out, rig_obj)
        hand_loc = np.array([0.0, -1.0, 0.0, 1.0])
        pts = np.array([(f["Right Arm"] @ hand_loc)[:3] for f in wf], dtype=float)

    spd = np.r_[0.0, np.linalg.norm(np.diff(pts, axis=0), axis=1)] * fps
    win_f = max(3, int(round(max_window_s * fps)))
    for ev in events:
        if not isinstance(ev, dict) or ev.get("name") != "Hit":
            continue
        cur_f = int(np.argmin(np.abs(times - float(ev.get("t", 0.0)))))
        lo = max(1, cur_f - win_f)
        hi = min(n - 1, cur_f + max(2, win_f // 2))
        pk_f = lo + int(np.argmax(spd[lo : hi + 1]))
        if abs(pk_f - cur_f) <= win_f and (cur_f < pk_f or cur_f > pk_f + max_lag_frames):
            new_f = min(max(cur_f, pk_f), pk_f + max_lag_frames, n - 1)
            ev["t"] = float(times[new_f])
    return out


# ------------------------------------------------------------------ COM support-polygon balance
def frame_balance_margin(
    frame: dict[str, np.ndarray],
    rig: dict[str, Any] | None = None,
    ground_y: float = R6_FLOOR_Y,
) -> dict[str, Any]:
    """Measure horizontal signed margin of the R6 center of mass inside the planted-foot support envelope.

    Positive margin = COM is safely inside the support base (feet straddling COM).
    Negative margin = COM projects outside the planted-foot base by `|margin|` studs (falling over).
    """
    sole_loc = np.array([0.0, -1.0, 0.0, 1.0])
    com = np.zeros(3, dtype=float)
    tot_m = 0.0
    for part, m in R6_PART_MASS.items():
        if part in frame:
            com += m * frame[part][:3, 3]
            tot_m += m
    if tot_m > 0:
        com /= tot_m

    planted_xz: list[np.ndarray] = []
    for leg in ("Left Leg", "Right Leg"):
        if leg not in frame:
            continue
        sole = (frame[leg] @ sole_loc)[:3]
        if sole[1] <= ground_y + 0.35:
            planted_xz.append(np.array([sole[0], sole[2]], dtype=float))

    if not planted_xz:
        return {"airborne": True, "margin_st": 0.0, "com_xz": [round(float(com[0]), 3), round(float(com[2]), 3)]}

    # Foot sole footprint half-extents (R6 leg is 1x1 studs in XZ -> +/-0.50 st around sole center)
    xs = [p[0] for p in planted_xz]
    zs = [p[1] for p in planted_xz]
    pad = 0.50
    x_lo, x_hi = min(xs) - pad, max(xs) + pad
    z_lo, z_hi = min(zs) - pad, max(zs) + pad
    mx = min(com[0] - x_lo, x_hi - com[0])
    mz = min(com[2] - z_lo, z_hi - com[2])
    margin = float(min(mx, mz))
    return {
        "airborne": False,
        "margin_st": round(margin, 4),
        "com_xz": [round(float(com[0]), 3), round(float(com[2]), 3)],
        "support_x": [round(float(x_lo), 3), round(float(x_hi), 3)],
        "support_z": [round(float(z_lo), 3), round(float(z_hi), 3)],
    }


def clip_balance_report(
    clip: dict[str, Any],
    rig: dict[str, Any] | None = None,
    *,
    tolerance_st: float = -0.30,
    root: str = ROOT,
) -> dict[str, Any]:
    """Evaluate per-frame and per-phase COM support-polygon balance across a clip."""
    rig_obj = rig or C.load_rig(clip.get("rig", "R6"), root=root)
    wf = C.world_frames(clip, rig_obj)
    margins: list[float] = []
    airborne_count = 0
    worst_f = 0
    worst_m = 999.0
    for i, fr in enumerate(wf):
        b = frame_balance_margin(fr, rig_obj)
        if b["airborne"]:
            airborne_count += 1
            continue
        m = float(b["margin_st"])
        margins.append(m)
        if m < worst_m:
            worst_m = m
            worst_f = i

    if not margins:
        return {"balanced": True, "min_margin_st": 0.0, "worst_frame": 0, "airborne_frames": airborne_count, "grounded_frames": 0}
    return {
        "balanced": worst_m >= tolerance_st,
        "min_margin_st": round(worst_m, 4),
        "mean_margin_st": round(float(np.mean(margins)), 4),
        "worst_frame": worst_f,
        "grounded_frames": len(margins),
        "airborne_frames": airborne_count,
    }


def _retransform_sword_by_torso_delta(
    clip_out: dict[str, Any],
    old_torso_mats: list[np.ndarray],
    rig_obj: dict[str, Any],
) -> None:
    """Keep character-space sword tracks rigidly synced to Torso deltas (0.000 in_hand drift)."""
    sw = clip_out.get("sword")
    if not isinstance(sw, dict):
        return
    n = len(clip_out.get("times") or [])
    tips = sw.get("tip")
    grips = sw.get("grip_path")
    edges = sw.get("edge")
    if not isinstance(tips, list) or len(tips) != n:
        return
    for i in range(n):
        t_new = C.fk(rig_obj, C.character_transforms(clip_out, rig_obj, i))["Torso"]
        delta = t_new @ np.linalg.inv(old_torso_mats[i])
        tp = (delta @ np.array([float(tips[i][0]), float(tips[i][1]), float(tips[i][2]), 1.0]))[:3]
        tips[i] = [round(float(x), 4) for x in tp]
        if isinstance(grips, list) and len(grips) == n:
            gp = (delta @ np.array([float(grips[i][0]), float(grips[i][1]), float(grips[i][2]), 1.0]))[:3]
            grips[i] = [round(float(x), 4) for x in gp]
        if isinstance(edges, list) and len(edges) == n:
            ed = unit_vec(delta[:3, :3] @ np.asarray(edges[i], dtype=float), fallback=edges[i])
            edges[i] = [round(float(x), 4) for x in ed]


def ensure_com_balance(
    clip: dict[str, Any],
    rig: dict[str, Any] | None = None,
    *,
    tolerance_st: float = -0.25,
    max_shift_st: float = 0.24,
    preserve_endpoints: bool = True,
    root: str = ROOT,
) -> tuple[dict[str, Any], dict[str, Any]]:
    """Opt-in COM balance polish: gently nudges Torso XZ back over planted feet while keeping soles pinned."""
    rig_name = str(clip.get("rig", "R6")).upper()
    rig_obj = rig or C.load_rig(rig_name, root=root)
    before = clip_balance_report(clip, rig_obj, tolerance_st=tolerance_st, root=root)
    if before.get("balanced") or rig_name != "R6":
        return copy.deepcopy(clip), {"adjusted": False, "before": before, "after": before}

    import proc_director as DR  # noqa: PLC0415
    import proc_r6 as P  # noqa: PLC0415

    fps = clip_fps(clip)
    wf = C.world_frames(clip, rig_obj)
    n = len(wf)
    if n < 3:
        return copy.deepcopy(clip), {"adjusted": False, "before": before, "after": before}

    q, p = clip_arrays(clip)
    old_torso_mats = [C.fk(rig_obj, C.character_transforms(clip, rig_obj, i))["Torso"] for i in range(n)]
    orig_soles = {
        leg: [P.sole_char(q[t, 0], p[t, 0], q[t, R6_JOINTS.index(leg)], p[t, R6_JOINTS.index(leg)], leg) for t in range(n)]
        for leg in ("Right Leg", "Left Leg")
    }

    shift_xz = np.zeros((n, 2), dtype=float)
    for i, fr in enumerate(wf):
        bm = frame_balance_margin(fr, rig_obj)
        if bm.get("airborne") or float(bm["margin_st"]) >= tolerance_st:
            continue
        cx, cz = float(bm["com_xz"][0]), float(bm["com_xz"][1])
        x_lo, x_hi = float(bm["support_x"][0]), float(bm["support_x"][1])
        z_lo, z_hi = float(bm["support_z"][0]), float(bm["support_z"][1])
        tx = min(max(cx, x_lo - tolerance_st), x_hi + tolerance_st)
        tz = min(max(cz, z_lo - tolerance_st), z_hi + tolerance_st)
        dx = float(np.clip(tx - cx, -max_shift_st, max_shift_st))
        dz = float(np.clip(tz - cz, -max_shift_st, max_shift_st))
        shift_xz[i, 0] = dx
        shift_xz[i, 1] = dz

    if float(np.max(np.abs(shift_xz))) < 1e-4:
        return copy.deepcopy(clip), {"adjusted": False, "before": before, "after": before}

    # Smooth horizontal correction to prevent velocity spikes and taper endpoints for seam safety
    w = max(2, int(round(3.0 * (fps / DEFAULT_FPS))))
    for axis in (0, 1):
        pad = np.r_[shift_xz[:1, axis].repeat(w), shift_xz[:, axis], shift_xz[-1:, axis].repeat(w)]
        shift_xz[:, axis] = np.convolve(pad, np.ones(2 * w + 1) / (2 * w + 1), "valid")

    if preserve_endpoints and not clip.get("loop"):
        ramp = max(2, min(n // 5, int(round(0.08 * fps))))
        for i in range(n):
            e_in = smoothstep(i / float(ramp)) if i < ramp else 1.0
            e_out = smoothstep((n - 1 - i) / float(ramp)) if (n - 1 - i) < ramp else 1.0
            shift_xz[i] *= min(e_in, e_out)

    p[:, 0, 0] += shift_xz[:, 0]
    p[:, 0, 2] += shift_xz[:, 1]

    # Re-solve planted legs so feet remain strictly floor-pinned with zero skate
    lo = np.full(3, -0.65)
    hi = np.full(3, 0.65)
    for leg in ("Right Leg", "Left Leg"):
        k = R6_JOINTS.index(leg)
        for i in range(n):
            if orig_soles[leg][i][1] <= P.FLOOR + 0.08:
                q[i, k], p[i, k] = DR.leg_ik_keep(q[i, 0], p[i, 0], q[i, k], p[i, k], leg, orig_soles[leg][i], lo, hi)
        for i in range(1, n):
            if float(np.dot(q[i, k], q[i - 1, k])) < 0.0:
                q[i, k] = -q[i, k]

    out = set_clip_arrays(clip, q, p, fps=fps)
    _retransform_sword_by_torso_delta(out, old_torso_mats, rig_obj)
    after = clip_balance_report(out, rig_obj, tolerance_st=tolerance_st, root=root)
    if float(after.get("min_margin_st", -99.0)) < float(before.get("min_margin_st", -99.0)):
        return copy.deepcopy(clip), {"adjusted": False, "before": before, "after": before}
    src = dict(out.get("source") or {})
    src["com_balance_polish"] = {"applied": True, "before_min_st": before.get("min_margin_st"), "after_min_st": after.get("min_margin_st")}
    out["source"] = src
    return out, {
        "adjusted": True,
        "before": before,
        "after": after,
        "max_shift_applied_st": round(float(np.max(np.linalg.norm(shift_xz, axis=1))), 4),
    }


# ------------------------------------------------------------------ Breathing + Head-Lead Attention Layering
def apply_breathing_and_head_lead(
    clip: dict[str, Any],
    *,
    breath_amp_studs: float = 0.014,
    breath_pitch_deg: float = 1.1,
    breath_period_s: float = 2.6,
    head_lead_frames: int = 2,
    head_lead_weight: float = 0.35,
    head_max_deg: float = 10.0,
    preserve_endpoints: bool = True,
    preserve_feet: bool = True,
    rig: dict[str, Any] | None = None,
    root: str = ROOT,
) -> dict[str, Any]:
    """Add subtle asymmetric chest breathing (40% inhale / 60% exhale) and torso-anticipating
    head-lead attention onto any R6 or R15 clip without regressing foot contact, seams, or weapon grip.
    """
    import proc_r6 as P  # noqa: PLC0415

    out = copy.deepcopy(clip)
    times = [float(t) for t in (out.get("times") or [])]
    n = len(times)
    joints = out.get("joints") or {}
    if n < 4 or not joints:
        return out

    fps = clip_fps(out)
    rig_name = str(out.get("rig", "R6")).upper()
    is_loop = bool(out.get("loop"))
    dur = max(times[-1] - times[0], frame_to_time(n - 1, fps))

    # Endpoint envelope: guarantees zero frame-0 velocity spike and zero moveset seam pop on one-shots
    env = np.ones(n, dtype=float)
    if preserve_endpoints and not is_loop:
        ramp = max(2, min(n // 5, int(round(0.08 * fps))))
        for i in range(n):
            e_in = smoothstep(i / float(ramp)) if i < ramp else 1.0
            e_out = smoothstep((n - 1 - i) / float(ramp)) if (n - 1 - i) < ramp else 1.0
            env[i] = min(e_in, e_out)

    # Asymmetric breathing wave: 40% inhale, 60% exhale
    if is_loop and dur > 1e-4:
        nb = max(1, int(round(dur / max(float(breath_period_s), 0.25))))
        period = dur / float(nb)
    else:
        period = max(float(breath_period_s), 0.25)

    breath = np.zeros(n, dtype=float)
    for i, t in enumerate(times):
        ph = ((t - times[0]) / period) % 1.0
        if ph < 0.4:
            b = math.sin(math.pi * (ph / 0.4) * 0.5) ** 2
        else:
            b = math.cos(math.pi * ((ph - 0.4) / 0.6) * 0.5) ** 2
        breath[i] = b * env[i]

    # Torso yaw trajectory for head-lead anticipation
    torso_key = "Torso" if "Torso" in joints else ("LowerTorso" if "LowerTorso" in joints else None)
    head_key = "Head" if "Head" in joints else None
    if torso_key is None:
        return out

    t_frames = joints[torso_key]["frames"]
    yaws = []
    for fr in t_frames:
        fwd = P.q_rot(np.asarray(fr[:4], dtype=float), np.array([0.0, 0.0, -1.0]))
        yaws.append(math.atan2(-float(fwd[0]), -float(fwd[2])))
    yaw_arr = np.unwrap(np.asarray(yaws, dtype=float))

    lead_f = max(1, min(n - 1, int(round(float(head_lead_frames) * (fps / DEFAULT_FPS)))))
    max_lead_rad = math.radians(max(0.0, float(head_max_deg)))
    raw_lead = np.zeros(n, dtype=float)
    for i in range(n):
        j_ahead = (i + lead_f) % n if is_loop else min(n - 1, i + lead_f)
        dyaw = float(yaw_arr[j_ahead] - yaw_arr[i])
        if is_loop:
            dyaw = ((dyaw + math.pi) % (2.0 * math.pi)) - math.pi
        raw_lead[i] = float(np.clip(dyaw * float(head_lead_weight), -max_lead_rad, max_lead_rad))

    # Gentle 3-frame smoothing on head lead so sudden torso whips never induce a 1-frame head pop
    if n >= 5:
        pad = np.r_[raw_lead[:1], raw_lead, raw_lead[-1:]]
        head_lead = np.convolve(pad, np.array([0.25, 0.5, 0.25]), "valid") * env
    else:
        head_lead = raw_lead * env

    pitch_rad = math.radians(float(breath_pitch_deg))

    if rig_name == "R6" and all(j in joints for j in R6_JOINTS):
        import proc_director as DR  # noqa: PLC0415

        rig_obj = rig or C.load_rig("R6", root=root)
        old_torso_mats = [C.fk(rig_obj, C.character_transforms(out, rig_obj, i))["Torso"] for i in range(n)]
        q, p = clip_arrays(out)
        orig_soles = {
            leg: [P.sole_char(q[t, 0], p[t, 0], q[t, R6_JOINTS.index(leg)], p[t, R6_JOINTS.index(leg)], leg) for t in range(n)]
            for leg in ("Right Leg", "Left Leg")
        }

        for i in range(n):
            b_pitch = pitch_rad * breath[i]
            if abs(b_pitch) > 1e-8:
                q[i, 0] = P.q_mul(P.q_exp(np.array([b_pitch, 0.0, 0.0])), q[i, 0])
            p[i, 0, 1] += float(breath_amp_studs) * breath[i]
            h_rot = np.array([-0.45 * b_pitch, float(head_lead[i]), 0.0], dtype=float)
            if float(np.linalg.norm(h_rot)) > 1e-8:
                q[i, 1] = P.q_mul(P.q_exp(h_rot), q[i, 1])

        if preserve_feet:
            lo = np.full(3, -0.65)
            hi = np.full(3, 0.65)
            for leg in ("Right Leg", "Left Leg"):
                k = R6_JOINTS.index(leg)
                for i in range(n):
                    if orig_soles[leg][i][1] <= P.FLOOR + 0.08:
                        q[i, k], p[i, k] = DR.leg_ik_keep(
                            q[i, 0], p[i, 0], q[i, k], p[i, k], leg, orig_soles[leg][i], lo, hi
                        )

        for k in range(len(R6_JOINTS)):
            for i in range(1, n):
                if float(np.dot(q[i, k], q[i - 1, k])) < 0.0:
                    q[i, k] = -q[i, k]

        out = set_clip_arrays(out, q, p, fps=fps)
        _retransform_sword_by_torso_delta(out, old_torso_mats, rig_obj)
    else:
        # R15 (or custom rig): rotate UpperTorso (or Torso) + Head so lower-body ground contact stays untouched
        chest_key = "UpperTorso" if "UpperTorso" in joints else torso_key
        c_frames = joints[chest_key]["frames"]
        for i in range(n):
            b_pitch = pitch_rad * breath[i]
            if abs(b_pitch) > 1e-8:
                qc = P.q_mul(P.q_exp(np.array([b_pitch, 0.0, 0.0])), np.asarray(c_frames[i][:4], dtype=float))
                if i > 0 and float(np.dot(qc, np.asarray(c_frames[i - 1][:4], dtype=float))) < 0.0:
                    qc = -qc
                c_frames[i] = [round(float(v), 6) for v in qc] + list(c_frames[i][4:7])
            if head_key is not None:
                h_frames = joints[head_key]["frames"]
                h_rot = np.array([-0.45 * b_pitch, float(head_lead[i]), 0.0], dtype=float)
                if float(np.linalg.norm(h_rot)) > 1e-8:
                    qh = P.q_mul(P.q_exp(h_rot), np.asarray(h_frames[i][:4], dtype=float))
                    if i > 0 and float(np.dot(qh, np.asarray(h_frames[i - 1][:4], dtype=float))) < 0.0:
                        qh = -qh
                    h_frames[i] = [round(float(v), 6) for v in qh] + list(h_frames[i][4:7])

    src = dict(out.get("source") or {})
    src["layered_polish"] = {
        "breathing": True,
        "head_lead": True,
        "fps": fps,
        "lead_frames": lead_f,
        "breath_amp_studs": float(breath_amp_studs),
        "head_lead_weight": float(head_lead_weight),
    }
    out["source"] = src
    return out


# ------------------------------------------------------------------ Error-bounded keyframe reduction
def _quat_ang_deg(q1: list[float], q2: list[float]) -> float:
    dot = abs(sum(float(a) * float(b) for a, b in zip(q1[:4], q2[:4])))
    return math.degrees(2.0 * math.acos(max(-1.0, min(1.0, dot))))


def reduce_keys(
    clip: dict[str, Any],
    *,
    max_deg: float = 0.5,
    max_pos: float = 0.008,
) -> dict[str, Any]:
    """Error-bounded Ramer-Douglas-Peucker key reduction per joint, guaranteeing <= max_deg & <= max_pos fidelity."""
    times = clip.get("times") or []
    n = len(times)
    if n <= 2:
        return {"kept_indices": list(range(n)), "original_keys": n, "reduced_keys": n, "max_deg_err": 0.0, "max_pos_err": 0.0}

    joints = clip.get("joints") or {}
    # Always preserve event timestamps
    pinned: set[int] = {0, n - 1}
    for ev in clip.get("events") or []:
        if isinstance(ev, dict) and ev.get("t") is not None:
            idx = int(np.argmin(np.abs(np.asarray(times, dtype=float) - float(ev["t"]))))
            pinned.add(idx)

    def frame_err(i_a: int, i_b: int, i_m: int) -> tuple[float, float]:
        t0, t1, tm = float(times[i_a]), float(times[i_b]), float(times[i_m])
        u = (tm - t0) / max(t1 - t0, 1e-9)
        worst_d = 0.0
        worst_p = 0.0
        for jd in joints.values():
            fr = jd.get("frames") if isinstance(jd, dict) else None
            if not fr or len(fr) != n:
                continue
            qa = C.slerp(fr[i_a][:4], fr[i_b][:4], u)
            d_ang = _quat_ang_deg(qa, fr[i_m][:4])
            if d_ang > worst_d:
                worst_d = d_ang
            pa = [float(fr[i_a][k]) * (1.0 - u) + float(fr[i_b][k]) * u for k in range(4, 7)]
            dp = math.sqrt(sum((pa[k] - float(fr[i_m][4 + k])) ** 2 for k in range(3)))
            if dp > worst_p:
                worst_p = dp
        return worst_d, worst_p

    keep: set[int] = set(pinned)

    def rdp(lo: int, hi: int) -> None:
        if hi - lo <= 1:
            return
        best_i = -1
        best_ratio = 0.0
        for m in range(lo + 1, hi):
            ed, ep = frame_err(lo, hi, m)
            ratio = max(ed / max(max_deg, 1e-6), ep / max(max_pos, 1e-6))
            if ratio > best_ratio:
                best_ratio = ratio
                best_i = m
        if best_ratio > 1.0 and best_i > lo:
            keep.add(best_i)
            rdp(lo, best_i)
            rdp(best_i, hi)

    pin_sorted = sorted(pinned)
    for a, b in zip(pin_sorted, pin_sorted[1:]):
        rdp(a, b)

    kept = sorted(keep)
    # Verify exact worst reconstruction error across all dropped frames
    max_d_err = 0.0
    max_p_err = 0.0
    for a, b in zip(kept, kept[1:]):
        for m in range(a + 1, b):
            ed, ep = frame_err(a, b, m)
            max_d_err = max(max_d_err, ed)
            max_p_err = max(max_p_err, ep)

    return {
        "kept_indices": kept,
        "original_keys": n,
        "reduced_keys": len(kept),
        "compression_ratio": round(len(kept) / max(n, 1), 3),
        "max_deg_err": round(max_d_err, 4),
        "max_pos_err": round(max_p_err, 5),
    }
