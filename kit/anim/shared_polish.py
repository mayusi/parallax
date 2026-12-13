"""shared_polish.py — Sprint 6 (N4): Shared post-engine polish passes for BOTH keyed and procedural routes.

Brings camera kick, impact dip, moving hold, follow-through push, smear arcs/markers, head/free-arm overlap,
whip-chain shaping/telemetry, and optional upper-body masking onto procedural clips (`proc_blade`, `proc_kick`,
`proc_react`) while strictly keeping clip length, `times`, `Hit` event times, planted feet, and two-hand hilt contact intact.

    python kit/anim/shared_polish.py apply <in.clip.json> --out <out.clip.json> [--upper] [--smear]
"""
import copy
import json
import math
import os
import sys

import numpy as np

HERE = os.path.dirname(os.path.abspath(__file__))
if HERE not in sys.path:
    sys.path.insert(0, HERE)

import clip as C  # noqa: E402


def _unit(v):
    v = np.asarray(v, float)
    n = float(np.linalg.norm(v))
    return v / n if n > 1e-9 else np.zeros_like(v)


def _rot_x_mat(rad):
    c, s = math.cos(rad), math.sin(rad)
    return np.array([[1.0, 0.0, 0.0], [0.0, c, -s], [0.0, s, c]], float)


def _apply_rotvec_torso(frame, deg_x):
    rad = math.radians(deg_x)
    M = C.quat_mat(np.asarray(frame[:4], float))
    R = _rot_x_mat(rad) @ M
    q = list(C.mat_quat(R))
    return [round(float(v), 6) for v in q] + [round(float(v), 5) for v in frame[4:7]]


def _sample_quat(frames, u):
    n = len(frames)
    u = max(0.0, min(float(n - 1), float(u)))
    i = int(math.floor(u))
    j = min(n - 1, i + 1)
    w = u - i
    q = C.slerp(frames[i][:4], frames[j][:4], w) if (i != j and w > 1e-9) else list(frames[i][:4])
    p = [float(frames[i][k]) * (1.0 - w) + float(frames[j][k]) * w for k in range(4, len(frames[i]))]
    return [round(float(v), 6) for v in q] + [round(float(v), 5) for v in p]


def _two_hand_locked(c):
    src = c.get("source") if isinstance(c.get("source"), dict) else {}
    return bool(c.get("two_hand") or c.get("hands") == "two" or src.get("two_hand") or c.get("grip_left"))


def _ang_speeds(frames, fps):
    if len(frames) < 2:
        return [0.0] * len(frames)
    qa = np.asarray([f[:4] for f in frames], float)
    dot = np.abs(np.sum(qa[1:] * qa[:-1], axis=1))
    sp = np.degrees(2.0 * np.arccos(np.clip(dot, -1.0, 1.0))) * fps
    return [0.0] + [float(x) for x in sp]


def apply(clip, opts=None):
    """Apply shared polish passes to an R6 clip, returning a new polished copy."""
    if not isinstance(clip, dict) or not isinstance(clip.get("joints"), dict) or not clip.get("times"):
        raise ValueError("shared_polish.apply requires a valid clip dict")
    cfg = dict(opts) if isinstance(opts, dict) else {}
    c = copy.deepcopy(clip)
    times = [float(t) for t in c["times"]]
    n = len(times)
    fps = round(float(c.get("fps") or 60))
    J = c["joints"]
    evs = list(c.get("events") or [])
    hit_ev = next((e for e in evs if isinstance(e, dict) and e.get("name") == "Hit" and isinstance(e.get("t"), (int, float))), None)
    hit_t = float(hit_ev["t"]) if hit_ev else (times[n // 2] if n else 0.0)
    hi = min(n - 1, max(0, int(np.argmin(np.abs(np.asarray(times) - hit_t))))) if n else 0

    applied = []
    # 1. Camera kick + swing/active/smear markers around Hit
    sw = c.get("sword") if isinstance(c.get("sword"), dict) else {}
    tips = sw.get("tip") or []
    speeds = [0.0] * n
    if len(tips) == n and n > 1:
        tip_arr = np.asarray(tips, float)
        sp = np.linalg.norm(np.diff(tip_arr, axis=0), axis=1) * fps
        speeds = [0.0] + [float(x) for x in sp]
    elif "Right Arm" in J and len(J["Right Arm"].get("frames") or []) == n:
        speeds = _ang_speeds(J["Right Arm"]["frames"], fps)

    if cfg.get("markers", True) and hit_ev is not None and n > 1:
        hit_evs = sorted(
            [e for e in evs if isinstance(e, dict) and e.get("name") == "Hit" and isinstance(e.get("t"), (int, float))],
            key=lambda e: float(e["t"]),
        )
        t_arr = np.asarray(times, dtype=float)
        prev_end_i = 0
        for h_idx, h_e in enumerate(hit_evs):
            ht_k = float(h_e["t"])
            hi_k = min(n - 1, max(0, int(np.argmin(np.abs(t_arr - ht_k)))))
            next_hi = (
                min(n - 1, max(hi_k + 1, int(np.argmin(np.abs(t_arr - float(hit_evs[h_idx + 1]["t"]))))))
                if h_idx + 1 < len(hit_evs)
                else n - 1
            )
            win_lo = max(prev_end_i, hi_k - max(4, int(round(0.22 * fps))))
            win_hi = min(n - 1, hi_k + max(4, int(round(0.15 * fps))), max(hi_k, (hi_k + next_hi) // 2 if h_idx + 1 < len(hit_evs) else n - 1))
            local_peak = max(speeds[win_lo:min(n, hi_k + 2)]) if speeds[win_lo:min(n, hi_k + 2)] else (max(speeds) if speeds else 0.0)

            def _has_near(mname):
                return any(
                    isinstance(e, dict)
                    and e.get("name") == mname
                    and isinstance(e.get("t"), (int, float))
                    and abs(float(e["t"]) - ht_k) <= 0.22
                    for e in evs
                )

            sw_i = hi_k
            if not _has_near("Swing") and local_peak > 0:
                i = max(win_lo, hi_k)
                while i > win_lo and speeds[i - 1] > 0.4 * local_peak:
                    i -= 1
                sw_i = max(prev_end_i, min(hi_k, i))
                evs.append({"name": "Swing", "t": round(times[sw_i], 4)})
            act_s_i = max(sw_i, hi_k - 1)
            if not _has_near("ActiveStart"):
                evs.append({"name": "ActiveStart", "t": round(times[act_s_i], 4)})
            end_i = min(win_hi, hi_k)
            if not _has_near("ActiveEnd") and local_peak > 0:
                j = min(win_hi, hi_k)
                while j + 1 <= win_hi and speeds[j] > 0.3 * local_peak and (times[j] - ht_k) < 0.15:
                    j += 1
                end_i = max(hi_k, min(win_hi, j))
                evs.append({"name": "ActiveEnd", "t": round(times[end_i], 4)})
            prev_end_i = min(n - 1, end_i + 1)
        applied.append("markers")

    if cfg.get("smear", True) and n > 2:
        have = {e.get("name") for e in evs}
        lo = max(0, hi - max(1, int(round(0.2 * fps))))
        pk_i = lo + int(np.argmax(speeds[lo:min(n, hi + 2)])) if len(speeds) > lo else hi
        if "Smear" not in have:
            start_i = max(0, pk_i - 1)
            evs.append({"name": "Smear", "t": round(times[start_i], 4), "value": "Right Arm;0.05"})
        c["smear_arcs"] = [{"t": round(times[max(0, pk_i - 1)], 4), "end_t": round(times[min(n - 1, pk_i + 2)], 4), "parts": ["Right Arm"]}]
        applied.append("smear")

    if cfg.get("camera", True) and "camera_kick" not in c and n > 2:
        if len(tips) == n:
            d = np.asarray(tips[min(n - 1, hi + 1)], float) - np.asarray(tips[max(0, hi - 1)], float)
        else:
            d = np.array([0.0, -0.3, -1.0])
        u = _unit(d)
        if np.linalg.norm(u) > 0:
            amp = float(cfg.get("camera_amp", 0.2))
            c["camera_kick"] = {"t": round(hit_t, 4), "dir": [round(float(x), 4) for x in u], "amp": round(amp, 3)}
            applied.append("camera_kick")

    _ev_rank = {"Swing": 10, "ActiveStart": 20, "Smear": 25, "Hit": 30, "Impact": 30, "ActiveEnd": 40}
    evs.sort(key=lambda e: (float(e.get("t", 0.0)), _ev_rank.get(str(e.get("name", "")), 50)))
    c["events"] = evs

    # 2. Impact dip (Torso cushion + rebound centered on Hit, zero at endpoints)
    dip_deg = float(cfg.get("impact_dip_deg", 0.0))
    if dip_deg > 0 and "Torso" in J and len(J["Torso"].get("frames") or []) == n and hit_ev is not None:
        tf = list(J["Torso"]["frames"])
        span = max(2, int(round(0.08 * fps)))
        for k in range(max(1, hi - span), min(n - 1, hi + span + 1)):
            u = 1.0 - abs(k - hi) / float(span + 1)
            tf[k] = _apply_rotvec_torso(tf[k], dip_deg * (u * u))
        J["Torso"] = dict(J["Torso"], frames=tf)
        applied.append("impact_dip")

    # 3. Follow-through push (Torso lean drive right after Hit, decaying cleanly before clip end)
    push_deg = float(cfg.get("push_deg", 0.0))
    if push_deg > 0 and "Torso" in J and len(J["Torso"].get("frames") or []) == n and hit_ev is not None and hi + 2 < n - 1:
        tf = list(J["Torso"]["frames"])
        p_end = min(n - 1, hi + max(4, int(round(0.14 * fps))))
        span_p = max(2, p_end - hi)
        for k in range(hi + 1, p_end):
            u = (k - hi) / float(span_p)
            env = math.sin(math.pi * u)
            tf[k] = _apply_rotvec_torso(tf[k], -push_deg * env)
        J["Torso"] = dict(J["Torso"], frames=tf)
        applied.append("push")

    # 4. Moving hold on Head so held tails stay alive
    if cfg.get("moving_hold", True) and "Head" in J and len(J["Head"].get("frames") or []) == n and n >= 12:
        hf = list(J["Head"]["frames"])
        tail_0 = min(n - 2, max(hi + 3, int(0.75 * n)))
        if tail_0 < n - 2:
            amp_h = float(cfg.get("moving_hold_deg", 0.8))
            for k in range(tail_0, n - 1):
                u = (k - tail_0) / max(1, (n - 1) - tail_0)
                ang = amp_h * math.sin(math.pi * u)
                hf[k] = _apply_rotvec_torso(hf[k], ang)
            J["Head"] = dict(J["Head"], frames=hf)
            applied.append("moving_hold")

    # 5. Successive overlap lag (Head + single-hand free arm; smoothly tapers to 0 at ends & Hit so no 1-frame snap occurs)
    def _tapered_lag(k, max_lag):
        d_edge = min(k, n - 1 - k)
        d_anchor = min(d_edge, abs(k - hi)) if (hit_ev is not None and 0 < hi < n - 1) else d_edge
        w = min(1.0, d_anchor / 4.0)
        return max_lag * w

    head_lag = float(cfg.get("head_lag_f", 0.0))
    if head_lag > 0 and "Head" in J and len(J["Head"].get("frames") or []) == n and n > 6:
        orig_h = list(J["Head"]["frames"])
        new_h = [orig_h[0]] + [_sample_quat(orig_h, k - _tapered_lag(k, head_lag)) for k in range(1, n - 1)] + [orig_h[-1]]
        if hit_ev is not None and 0 < hi < n - 1:
            new_h[hi] = orig_h[hi]
        J["Head"] = dict(J["Head"], frames=new_h)
        applied.append("overlap")

    arm_lag = float(cfg.get("free_arm_lag_f", 0.0))
    if arm_lag > 0 and not _two_hand_locked(c) and "Left Arm" in J and len(J["Left Arm"].get("frames") or []) == n and n > 6:
        orig_a = list(J["Left Arm"]["frames"])
        new_a = [orig_a[0]] + [_sample_quat(orig_a, k - _tapered_lag(k, arm_lag)) for k in range(1, n - 1)] + [orig_a[-1]]
        if hit_ev is not None and 0 < hi < n - 1:
            new_a[hi] = orig_a[hi]
        J["Left Arm"] = dict(J["Left Arm"], frames=new_a)
        if "overlap" not in applied:
            applied.append("overlap")

    # 6. Whip-chain kinetic sequence measurement (Torso -> Right Arm -> Blade tip)
    whip_info = None
    if cfg.get("whip_chain", True) and "Torso" in J and "Right Arm" in J and n > 4:
        t_sp = _ang_speeds(J["Torso"]["frames"], fps) if len(J["Torso"].get("frames") or []) == n else []
        a_sp = _ang_speeds(J["Right Arm"]["frames"], fps) if len(J["Right Arm"].get("frames") or []) == n else []
        lo = max(1, hi - max(2, int(round(0.35 * fps))))
        hi_w = min(n, hi + 4)
        torso_f = lo + int(np.argmax(t_sp[lo:hi_w])) if len(t_sp) >= hi_w and hi_w > lo else hi
        arm_f = lo + int(np.argmax(a_sp[lo:hi_w])) if len(a_sp) >= hi_w and hi_w > lo else hi
        tip_f = lo + int(np.argmax(speeds[lo:hi_w])) if len(speeds) >= hi_w and hi_w > lo else arm_f
        whip_info = {
            "torso_f": int(torso_f),
            "arm_f": int(arm_f),
            "tip_f": int(tip_f),
            "ordered": bool(torso_f <= arm_f <= tip_f),
        }
        applied.append("whip_chain")

    if cfg.get("upper"):
        c["upper"] = True
        applied.append("upper_mask")

    c["polish"] = {"schema": 1, "passes": applied, "two_hand_preserved": _two_hand_locked(c), "whip_chain": whip_info}
    return c


def apply_default(clip, polish_cfg=None):
    """Default procedural polish hook called by proc_blade, proc_kick, and proc_react (Sprint 6 N4)."""
    if polish_cfg is False:
        return clip
    defaults = {
        "markers": True,
        "smear": True,
        "camera": True,
        "impact_dip_deg": 1.2,
        "push_deg": 1.0,
        "moving_hold": True,
        "head_lag_f": 1.0,
        "free_arm_lag_f": 1.0,
        "whip_chain": True,
    }
    if isinstance(polish_cfg, dict):
        defaults.update(polish_cfg)
    return apply(clip, defaults)


def main(argv):
    if not argv or argv[0] in ("-h", "--help"):
        print(__doc__)
        return 0
    if argv[0] == "apply" and len(argv) >= 2:
        in_p = argv[1]
        out_p = argv[argv.index("--out") + 1] if "--out" in argv and argv.index("--out") + 1 < len(argv) else in_p
        with open(in_p, encoding="utf-8") as fh:
            clip = json.load(fh)
        opts = {
            "upper": "--upper" in argv,
            "smear": True,
            "impact_dip_deg": 1.2,
            "push_deg": 1.0,
            "head_lag_f": 1.0,
            "free_arm_lag_f": 1.0,
            "whip_chain": True,
        }
        done = apply(clip, opts)
        os.makedirs(os.path.dirname(out_p) or ".", exist_ok=True)
        with open(out_p, "w", encoding="utf-8", newline="\n") as fh:
            json.dump(done, fh, indent=1)
        print(json.dumps({"schema": 1, "status": "pass", "out": out_p, "passes": done["polish"]["passes"]}))
        return 0
    print(json.dumps({"schema": 1, "status": "fail", "summary": "usage: shared_polish.py apply <clip.json> [--out <file>]"}))
    return 2


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8")
    sys.exit(main(sys.argv[1:]))
