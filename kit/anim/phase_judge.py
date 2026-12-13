"""phase_judge.py — Per-Phase Balance & Biomechanics Judge, Timing Check, Game-Distance Readability, & Measured Dossier Verifier.

Provides four Section 4 evaluation and verification gates:
  1. ``judge_phases(clip)``: per-phase (wind_up / strike / follow_through) COM balance and
     biomechanical plausibility breakdown (socket gaps, floor penetration, snap/pops, torso envelope).
  2. ``check_contact_timing(clip, expected_window)``: signed timing error (seconds & true-FPS frames)
     of authored Hit events and geometric/speed strike peaks against a source contact window.
  3. ``check_game_distance_readability(clip, cam_dist=18.0)``: perspective game-distance camera
     readability score & gate across behind / left-45 / right-45 angles (occlusion, across-screen
     travel, silhouette span, and pose contrast scaled accurately by ``cam_dist``).
  4. ``verify_measured_dossier(dossier_path, landmarks_path)``: checks numeric dossier phase ranges
     and biomechanical measurements directly against MediaPipe 33-landmark trajectories.

CLI (single-line JSON verdict on stdout):
    python kit/anim/phase_judge.py phases <clip.json>
    python kit/anim/phase_judge.py timing <clip.json> --window <lo,hi> [--tolerance 0.06]
    python kit/anim/phase_judge.py readability <clip.json> [--cam-dist 18.0]
    python kit/anim/phase_judge.py dossier <dossier.json> --landmarks <landmarks.json>
    python kit/anim/phase_judge.py all <clip.json> [--window <lo,hi>] [--cam-dist 18.0]
"""

from __future__ import annotations

import json
import math
import os
import sys
from typing import Any

import numpy as np

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.abspath(os.path.join(HERE, "..", ".."))
if HERE not in sys.path:
    sys.path.insert(0, HERE)

import clip as C  # noqa: E402
import motion_core as MC  # noqa: E402

_R6_PARTS = ("Torso", "Head", "Right Arm", "Left Arm", "Right Leg", "Left Leg")
_LIMB_END = np.array([0.0, -1.0, 0.0, 1.0], dtype=float)


def _load_clip(clip_or_path: str | dict[str, Any]) -> dict[str, Any]:
    return C.load_clip(clip_or_path) if isinstance(clip_or_path, str) else clip_or_path


def _striker_track(
    clip_data: dict[str, Any],
    wf: list[dict[str, np.ndarray]],
    fps: float,
) -> tuple[str, np.ndarray, np.ndarray]:
    """Return (striker_name, positions [n, 3], speed_studs_s [n])."""
    n = len(wf)
    sw = clip_data.get("sword") if isinstance(clip_data.get("sword"), dict) else None
    if sw and isinstance(sw.get("tip"), list) and len(sw["tip"]) == n:
        pts = np.asarray(sw["tip"], dtype=float)
        root_tr = clip_data.get("root")
        if isinstance(root_tr, list) and len(root_tr) == n:
            pts = np.array(
                [C.quat_mat(root_tr[i][:4]) @ pts[i] + np.asarray(root_tr[i][4:7], dtype=float) for i in range(n)],
                dtype=float,
            )
        spd = np.r_[0.0, np.linalg.norm(np.diff(pts, axis=0), axis=1)] * fps if n > 1 else np.zeros(n)
        return "BladeTip", pts, spd

    best_name = "Right Arm"
    best_pts = np.zeros((n, 3), dtype=float)
    best_spd = np.zeros(n, dtype=float)
    for limb in ("Right Arm", "Left Arm", "Right Leg", "Left Leg"):
        if limb not in wf[0]:
            continue
        pts = np.array([(fr[limb] @ _LIMB_END)[:3] for fr in wf], dtype=float)
        spd = np.r_[0.0, np.linalg.norm(np.diff(pts, axis=0), axis=1)] * fps if n > 1 else np.zeros(n)
        if float(spd.max()) >= float(best_spd.max()):
            best_name, best_pts, best_spd = limb, pts, spd
    return best_name, best_pts, best_spd


def _segment_phases(
    clip_data: dict[str, Any],
    spd: np.ndarray,
    fps: float,
) -> dict[str, tuple[int, int]]:
    """Segment frame indices into wind_up, strike, and follow_through."""
    n = len(spd)
    if n < 3:
        return {"wind_up": (0, 0), "strike": (0, max(0, n - 1)), "follow_through": (max(0, n - 1), max(0, n - 1))}

    times = np.asarray(clip_data.get("times") or [i / max(fps, 1.0) for i in range(n)], dtype=float)
    peak_idx = int(np.argmax(spd))
    hit_times = [
        float(ev["t"])
        for ev in (clip_data.get("events") or [])
        if isinstance(ev, dict) and str(ev.get("name", "")).lower() in C.HIT_NAMES and isinstance(ev.get("t"), (int, float))
    ]
    center = peak_idx
    if hit_times:
        h_idx = int(np.argmin(np.abs(times - hit_times[0])))
        if abs(h_idx - peak_idx) <= max(3, int(round(0.25 * fps))):
            center = peak_idx
        else:
            center = h_idx

    top = float(spd[peak_idx])
    thresh = max(0.40 * top, 1e-4)
    s0 = center
    while s0 > 1 and spd[s0 - 1] >= thresh:
        s0 -= 1
    s1 = center
    while s1 < n - 2 and spd[s1 + 1] >= thresh:
        s1 += 1

    # Ensure every phase has at least 1 valid frame index
    s0 = max(1, min(s0, n - 2))
    s1 = max(s0, min(s1, n - 2))
    return {
        "wind_up": (0, s0),
        "strike": (s0, s1),
        "follow_through": (s1, n - 1),
    }


# ---------------------------------------------------------------------------
# 1. Per-Phase Balance & Biomechanical Plausibility Judge
# ---------------------------------------------------------------------------

def judge_phases(
    clip_or_path: str | dict[str, Any],
    *,
    balance_tol_st: float = -0.35,
    max_floor_pen_st: float = 0.12,
    max_hip_gap_st: float = 1.15,
    max_pop_deg: float = 22.0,
    ground_y: float = -3.0,
    root: str = ROOT,
) -> dict[str, Any]:
    """Produce a per-phase (wind_up / strike / follow_through) balance & biomechanical plausibility report."""
    clip_data = _load_clip(clip_or_path)
    rig = C.load_rig(clip_data.get("rig", "R6"), root=root)
    wf = C.world_frames(clip_data, rig)
    n = len(wf)
    if n < 2:
        raise ValueError("Clip must contain at least 2 frames")
    fps = MC.clip_fps(clip_data)
    times = np.asarray(clip_data.get("times") or [i / max(fps, 1.0) for i in range(n)], dtype=float)
    striker_name, _, spd = _striker_track(clip_data, wf, fps)
    seg = _segment_phases(clip_data, spd, fps)

    joints = clip_data.get("joints") or {}

    # Precompute per-frame joint angular steps (deg) for pop & speed analysis
    step_deg: dict[str, np.ndarray] = {}
    for jn in _R6_PARTS:
        fr = (joints.get(jn) or {}).get("frames")
        if fr and len(fr) == n:
            arr = np.array([C.quat_angle(fr[i][:4], fr[i + 1][:4]) for i in range(n - 1)], dtype=float)
            step_deg[jn] = arr

    torso_hip_l = np.array([-0.5, -1.0, 0.0, 1.0], dtype=float)
    torso_hip_r = np.array([0.5, -1.0, 0.0, 1.0], dtype=float)
    leg_top = np.array([0.0, 1.0, 0.0, 1.0], dtype=float)

    phases_out: dict[str, Any] = {}
    all_issues: list[str] = []

    for pname, (f0, f1) in seg.items():
        margins: list[float] = []
        airborne = 0
        max_pen = 0.0
        max_hip_gap = 0.0
        max_lean = 0.0
        max_roll = 0.0

        for i in range(f0, f1 + 1):
            fr = wf[i]
            bal = MC.frame_balance_margin(fr, rig, ground_y=ground_y)
            if bal["airborne"]:
                airborne += 1
            else:
                margins.append(float(bal["margin_st"]))

            # Floor penetration
            for leg in ("Left Leg", "Right Leg"):
                if leg in fr:
                    sole_y = float((fr[leg] @ _LIMB_END)[1])
                    if sole_y < ground_y:
                        max_pen = max(max_pen, ground_y - sole_y)

            # Hip socket separation
            if "Torso" in fr:
                t_mat = fr["Torso"]
                fwd = t_mat[:3, :3] @ np.array([0.0, 0.0, -1.0])
                right = t_mat[:3, :3] @ np.array([1.0, 0.0, 0.0])
                lean = abs(math.degrees(math.asin(max(-1.0, min(1.0, -fwd[1])))))
                roll = abs(math.degrees(math.asin(max(-1.0, min(1.0, -right[1])))))
                max_lean = max(max_lean, lean)
                max_roll = max(max_roll, roll)

                if "Left Leg" in fr:
                    hl = (t_mat @ torso_hip_l)[:3]
                    lt = (fr["Left Leg"] @ leg_top)[:3]
                    max_hip_gap = max(max_hip_gap, float(np.linalg.norm(hl - lt)))
                if "Right Leg" in fr:
                    hr = (t_mat @ torso_hip_r)[:3]
                    rt = (fr["Right Leg"] @ leg_top)[:3]
                    max_hip_gap = max(max_hip_gap, float(np.linalg.norm(hr - rt)))

        # Angular speed and one-frame pop count inside phase
        peak_ang_spd = 0.0
        pop_count = 0
        worst_pop = 0.0
        for jn, steps in step_deg.items():
            hi_s = min(len(steps), f1)
            lo_s = min(len(steps), f0)
            if hi_s <= lo_s:
                continue
            seg_s = steps[lo_s:hi_s]
            peak_ang_spd = max(peak_ang_spd, float(seg_s.max()) * fps)
            for k in range(max(1, lo_s), min(len(steps) - 1, hi_s)):
                nbr = max(float(steps[k - 1]), float(steps[k + 1]), 1e-4)
                if float(steps[k]) >= max_pop_deg and float(steps[k]) >= 3.0 * nbr:
                    pop_count += 1
                    worst_pop = max(worst_pop, float(steps[k]))

        min_m = round(float(min(margins)), 4) if margins else 0.0
        mean_m = round(float(np.mean(margins)), 4) if margins else 0.0
        balanced = (not margins) or (min_m >= balance_tol_st)

        p_issues: list[str] = []
        if not balanced:
            p_issues.append(f"{pname}: off-balance (min margin {min_m:.3f}st < {balance_tol_st}st)")
        if max_pen > max_floor_pen_st:
            p_issues.append(f"{pname}: floor penetration {max_pen:.3f}st > {max_floor_pen_st}st")
        if max_hip_gap > max_hip_gap_st:
            p_issues.append(f"{pname}: hip socket gap {max_hip_gap:.3f}st > {max_hip_gap_st}st")
        if pop_count > 0:
            p_issues.append(f"{pname}: {pop_count} joint pop(s) (max {worst_pop:.1f}deg)")

        plausible = (max_pen <= max_floor_pen_st) and (max_hip_gap <= max_hip_gap_st) and (pop_count == 0)
        p_pass = balanced and plausible
        all_issues.extend(p_issues)

        phases_out[pname] = {
            "frames": [int(f0), int(f1)],
            "times_s": [round(float(times[f0]), 4), round(float(times[f1]), 4)],
            "duration_s": round(float(times[f1] - times[f0]), 4),
            "balance": {
                "balanced": balanced,
                "min_margin_st": min_m,
                "mean_margin_st": mean_m,
                "grounded_frames": len(margins),
                "airborne_frames": airborne,
            },
            "biomechanics": {
                "plausible": plausible,
                "peak_ang_speed_deg_s": round(peak_ang_spd, 1),
                "pop_count": pop_count,
                "max_pop_deg": round(worst_pop, 2),
                "max_floor_penetration_st": round(max_pen, 4),
                "max_hip_gap_st": round(max_hip_gap, 4),
                "max_torso_lean_deg": round(max_lean, 1),
                "max_torso_roll_deg": round(max_roll, 1),
            },
            "pass": p_pass,
            "issues": p_issues,
        }

    overall_bal = MC.clip_balance_report(clip_data, rig, tolerance_st=balance_tol_st)
    passed = all(p["pass"] for p in phases_out.values())
    return {
        "schema": 1,
        "status": "pass" if passed else "fail",
        "pass": passed,
        "name": clip_data.get("name"),
        "fps": round(fps, 3),
        "striker": striker_name,
        "phases": phases_out,
        "overall_balance": overall_bal,
        "issues": all_issues,
        "summary": (
            f"phase_judge {clip_data.get('name')}: PASS (all 3 phases balanced & plausible)"
            if passed
            else f"phase_judge {clip_data.get('name')}: FAIL ({len(all_issues)} issue(s): {all_issues[0]})"
        ),
    }


# ---------------------------------------------------------------------------
# 2. Contact Timing Error vs Expected Source Contact Window
# ---------------------------------------------------------------------------

def _window_error(t_val: float, lo: float, hi: float) -> float:
    """Signed error in seconds: 0 inside [lo, hi], negative if early, positive if late."""
    if t_val < lo:
        return t_val - lo
    if t_val > hi:
        return t_val - hi
    return 0.0


def check_contact_timing(
    clip_or_path: str | dict[str, Any],
    expected_window: tuple[float, float] | list[float] | dict[str, float],
    *,
    tolerance_s: float = 0.06,
    root: str = ROOT,
) -> dict[str, Any]:
    """Measure timing error of clip Hit events & geometric/speed strike peak against ``expected_window``."""
    clip_data = _load_clip(clip_or_path)
    rig = C.load_rig(clip_data.get("rig", "R6"), root=root)
    wf = C.world_frames(clip_data, rig)
    fps = MC.clip_fps(clip_data)
    times = np.asarray(clip_data.get("times") or [i / max(fps, 1.0) for i in range(len(wf))], dtype=float)

    if isinstance(expected_window, dict):
        lo = float(expected_window.get("start_s", expected_window.get("lo", 0.0)))
        hi = float(expected_window.get("end_s", expected_window.get("hi", lo)))
    else:
        lo, hi = float(expected_window[0]), float(expected_window[1])
    if hi < lo:
        lo, hi = hi, lo
    center = 0.5 * (lo + hi)

    striker_name, _, spd = _striker_track(clip_data, wf, fps)
    peak_idx = int(np.argmax(spd)) if len(spd) else 0
    peak_t = float(times[peak_idx]) if len(times) else 0.0

    # Try geometric contact reader if available on R6
    geo_contact_t: float | None = None
    try:
        import contact as CT  # noqa: PLC0415

        cread = CT.read(clip_data)
        contacts = cread.get("contacts") or []
        if contacts:
            best_c = min(contacts, key=lambda c: abs(float(c["t"]) - center))
            geo_contact_t = float(best_c["t"])
    except Exception:
        geo_contact_t = None

    hit_events = [
        float(ev["t"])
        for ev in (clip_data.get("events") or [])
        if isinstance(ev, dict) and str(ev.get("name", "")).lower() in C.HIT_NAMES and isinstance(ev.get("t"), (int, float))
    ]
    nearest_hit_t = min(hit_events, key=lambda t: abs(t - center)) if hit_events else None

    primary_t = nearest_hit_t if nearest_hit_t is not None else (geo_contact_t if geo_contact_t is not None else peak_t)
    primary_source = "hit_event" if nearest_hit_t is not None else ("geometric_contact" if geo_contact_t is not None else "speed_peak")

    primary_err_s = _window_error(primary_t, lo, hi)
    peak_err_s = _window_error(peak_t, lo, hi)
    geo_err_s = _window_error(geo_contact_t, lo, hi) if geo_contact_t is not None else None
    passed = abs(primary_err_s) <= float(tolerance_s)

    return {
        "schema": 1,
        "status": "pass" if passed else "fail",
        "pass": passed,
        "name": clip_data.get("name"),
        "fps": round(fps, 3),
        "striker": striker_name,
        "expected_window_s": [round(lo, 4), round(hi, 4)],
        "tolerance_s": float(tolerance_s),
        "primary_source": primary_source,
        "actual_contact_t_s": round(primary_t, 4),
        "error_s": round(primary_err_s, 4),
        "error_frames": round(primary_err_s * fps, 2),
        "offset_from_center_s": round(primary_t - center, 4),
        "hit_event_t_s": round(nearest_hit_t, 4) if nearest_hit_t is not None else None,
        "speed_peak_t_s": round(peak_t, 4),
        "speed_peak_error_s": round(peak_err_s, 4),
        "geometric_contact_t_s": round(geo_contact_t, 4) if geo_contact_t is not None else None,
        "geometric_error_s": round(geo_err_s, 4) if geo_err_s is not None else None,
        "summary": (
            f"contact_timing {clip_data.get('name')}: {'PASS' if passed else 'FAIL'} "
            f"({primary_source} t={primary_t:.3f}s vs [{lo:.3f}, {hi:.3f}]s, err={primary_err_s:+.3f}s)"
        ),
    }


# ---------------------------------------------------------------------------
# 3. Game-Distance Camera Readability Score & Gate
# ---------------------------------------------------------------------------

def _project_perspective(pt: np.ndarray, cam: np.ndarray, fwd: np.ndarray, right: np.ndarray, up: np.ndarray, focal: float) -> tuple[np.ndarray, float]:
    rel = pt - cam
    depth = max(float(np.dot(rel, fwd)), 1e-4)
    sx = float(np.dot(rel, right)) / depth * focal
    sy = float(np.dot(rel, up)) / depth * focal
    return np.array([sx, sy], dtype=float), depth


def _point_occluded_by_torso(cam: np.ndarray, pt: np.ndarray, torso_pos: np.ndarray, radius: float = 0.85) -> bool:
    """Return True if segment cam->pt intersects Torso sphere before reaching pt."""
    d = pt - cam
    seg_len = float(np.linalg.norm(d))
    if seg_len < 1e-5:
        return False
    u = d / seg_len
    t_proj = float(np.dot(torso_pos - cam, u))
    if t_proj <= 0.1 or t_proj >= seg_len - 0.15:
        return False
    closest = cam + u * t_proj
    return float(np.linalg.norm(closest - torso_pos)) < radius


def check_game_distance_readability(
    clip_or_path: str | dict[str, Any],
    cam_dist: float = 18.0,
    *,
    fov_deg: float = 70.0,
    min_read_score: float = 0.25,
    min_silhouette_span: float = 0.04,
    root: str = ROOT,
) -> dict[str, Any]:
    """Evaluate game-distance third-person camera readability across behind / left-45 / right-45 views."""
    clip_data = _load_clip(clip_or_path)
    rig = C.load_rig(clip_data.get("rig", "R6"), root=root)
    wf = C.world_frames(clip_data, rig)
    n = len(wf)
    if n < 3:
        raise ValueError("Clip must contain at least 3 frames")
    fps = MC.clip_fps(clip_data)
    striker_name, striker_pts, spd = _striker_track(clip_data, wf, fps)
    seg = _segment_phases(clip_data, spd, fps)
    s0, s1 = seg["strike"]
    if s1 <= s0:
        s0, s1 = max(0, s0 - 1), min(n - 1, s1 + 1)

    focal = 1.0 / math.tan(math.radians(float(fov_deg)) * 0.5)  # half-screen = 1.0 in NDC
    dist = max(4.0, float(cam_dist))
    elevation = 2.6 + 0.10 * dist

    cameras = {"behind": 0.0, "left_45": -45.0, "right_45": 45.0}
    cam_results: dict[str, Any] = {}

    for cname, yaw_deg in cameras.items():
        ya = math.radians(yaw_deg)
        # Behind camera sits at +Z looking toward -Z (facing direction of R6)
        base_off = np.array([math.sin(ya) * dist, elevation, math.cos(ya) * dist], dtype=float)

        visible_frames = 0
        total_strike_frames = max(1, s1 - s0 + 1)
        across_num = 0.0
        across_den = 0.0
        screen_travel = 0.0
        sil_spans: list[float] = []
        prev_scr: np.ndarray | None = None
        start_ends: list[np.ndarray] | None = None
        end_ends: list[np.ndarray] | None = None

        for i in range(s0, s1 + 1):
            fr = wf[i]
            torso_p = fr["Torso"][:3, 3]
            aim = np.array([torso_p[0], 0.0, torso_p[2]], dtype=float)
            cam = aim + base_off
            f_vec = aim - cam
            f_vec /= max(float(np.linalg.norm(f_vec)), 1e-6)
            r_vec = np.cross(f_vec, np.array([0.0, 1.0, 0.0]))
            r_vec /= max(float(np.linalg.norm(r_vec)), 1e-6)
            u_vec = np.cross(r_vec, f_vec)

            sp = striker_pts[i]
            if not _point_occluded_by_torso(cam, sp, torso_p):
                visible_frames += 1

            scr, _ = _project_perspective(sp, cam, f_vec, r_vec, u_vec, focal)
            if prev_scr is not None:
                screen_travel += float(np.linalg.norm(scr - prev_scr))
                step3 = striker_pts[i] - striker_pts[i - 1]
                sn = float(np.linalg.norm(step3))
                if sn > 1e-6:
                    perp = step3 - float(np.dot(step3, f_vec)) * f_vec
                    across_num += float(np.linalg.norm(perp))
                    across_den += sn
            prev_scr = scr

            # Projected silhouette bounding span (all 6 parts + blade tip if armed)
            pts_2d: list[np.ndarray] = []
            for p in _R6_PARTS:
                if p in fr:
                    p2, _ = _project_perspective(fr[p][:3, 3], cam, f_vec, r_vec, u_vec, focal)
                    pts_2d.append(p2)
                    if p != "Torso" and p != "Head":
                        pe, _ = _project_perspective((fr[p] @ _LIMB_END)[:3], cam, f_vec, r_vec, u_vec, focal)
                        pts_2d.append(pe)
            pts_2d.append(scr)
            arr2 = np.asarray(pts_2d, dtype=float)
            span_w = float(arr2[:, 0].max() - arr2[:, 0].min())
            span_h = float(arr2[:, 1].max() - arr2[:, 1].min())
            # Convert NDC [-1, 1] width/height to fraction of full screen (divide by 2)
            sil_spans.append(0.5 * math.hypot(span_w, span_h))

            ends_now = [
                _project_perspective((fr[p] @ _LIMB_END)[:3], cam, f_vec, r_vec, u_vec, focal)[0]
                for p in ("Right Arm", "Left Arm", "Right Leg", "Left Leg")
                if p in fr
            ]
            ends_now.append(scr)
            if i == s0:
                start_ends = ends_now
            if i == s1:
                end_ends = ends_now

        vis_ratio = visible_frames / total_strike_frames
        across_ratio = across_num / max(across_den, 1e-6) if across_den > 1e-6 else 0.0
        mean_span = float(np.mean(sil_spans)) if sil_spans else 0.0
        pose_contrast = 0.0
        if start_ends and end_ends and len(start_ends) == len(end_ends):
            pose_contrast = float(np.mean([float(np.linalg.norm(b - a)) for a, b in zip(start_ends, end_ends)])) * 0.5

        # Composite readability score (0..1) combining visibility, lateral motion, screen travel, & silhouette size
        travel_term = min(1.0, (screen_travel * 0.5) / 0.22)
        span_term = min(1.0, mean_span / 0.18)
        contrast_term = min(1.0, pose_contrast / 0.10)
        score = vis_ratio * (0.35 * across_ratio + 0.30 * travel_term + 0.20 * span_term + 0.15 * contrast_term)

        cam_results[cname] = {
            "striker_visibility": round(vis_ratio, 4),
            "across_screen_ratio": round(across_ratio, 4),
            "screen_travel_frac": round(screen_travel * 0.5, 4),
            "silhouette_span_frac": round(mean_span, 4),
            "pose_contrast_frac": round(pose_contrast, 4),
            "readability_score": round(float(max(0.0, min(1.0, score))), 4),
        }

    worst_cam = min(cam_results, key=lambda k: cam_results[k]["readability_score"])
    worst_score = cam_results[worst_cam]["readability_score"]
    mean_score = round(float(np.mean([v["readability_score"] for v in cam_results.values()])), 4)
    never_seen = all(v["striker_visibility"] <= 0.0 for v in cam_results.values())
    min_span_seen = min(v["silhouette_span_frac"] for v in cam_results.values())

    passed = (not never_seen) and (worst_score >= float(min_read_score)) and (min_span_seen >= float(min_silhouette_span))
    return {
        "schema": 1,
        "status": "pass" if passed else "fail",
        "pass": passed,
        "name": clip_data.get("name"),
        "cam_dist": dist,
        "fov_deg": float(fov_deg),
        "striker": striker_name,
        "strike_frames": [int(s0), int(s1)],
        "cameras": cam_results,
        "worst_camera": worst_cam,
        "worst_score": worst_score,
        "mean_score": mean_score,
        "never_seen": never_seen,
        "summary": (
            f"readability@{dist:.1f}st {clip_data.get('name')}: {'PASS' if passed else 'FAIL'} "
            f"(worst={worst_cam}:{worst_score:.2f}, mean={mean_score:.2f})"
        ),
    }


# ---------------------------------------------------------------------------
# 4. Measured Dossier Verifier against MediaPipe Landmarks
# ---------------------------------------------------------------------------

def _load_landmark_frames(landmarks_data: dict[str, Any]) -> tuple[float, list[list[list[float]] | None]]:
    fps = float(landmarks_data.get("fps") or 30.0)
    if isinstance(landmarks_data.get("frames"), list):
        return fps, landmarks_data["frames"]
    if isinstance(landmarks_data.get("landmarks"), list):
        return fps, landmarks_data["landmarks"]
    tracks = landmarks_data.get("tracks")
    if isinstance(tracks, list) and tracks:
        # Pick longest valid track
        best_tr = max(tracks, key=lambda tr: sum(1 for f in (tr.get("frames") or []) if f))
        start = int(best_tr.get("start", 0))
        frames = [None] * start + list(best_tr.get("frames") or [])
        return fps, frames
    raise ValueError("Landmarks JSON must contain 'frames', 'landmarks', or 'tracks'")


def _measure_landmark_window(frames: list[Any], f0: int, f1: int, fps: float) -> dict[str, Any]:
    """Compute real 3D biomechanical measurements from MediaPipe 33-landmark slice [f0..f1]."""
    sub = frames[f0 : f1 + 1]
    valid = [np.asarray(fr, dtype=float) for fr in sub if isinstance(fr, list) and len(fr) >= 29]
    total = max(1, len(sub))
    cov = len(valid) / total
    if not valid:
        return {"coverage": 0.0, "valid_frames": 0, "total_frames": len(sub)}

    # MediaPipe indices: 11=L_shoulder, 12=R_shoulder, 15=L_wrist, 16=R_wrist, 23=L_hip, 24=R_hip, 27=L_ankle, 28=R_ankle
    yaws: list[float] = []
    leans: list[float] = []
    widths: list[float] = []
    ankle_ys: list[float] = []
    r_wrists: list[np.ndarray] = []
    l_wrists: list[np.ndarray] = []

    for lm in valid:
        sh_vec = lm[12] - lm[11]
        hip_mid = 0.5 * (lm[23] + lm[24])
        sh_mid = 0.5 * (lm[11] + lm[12])
        spine = sh_mid - hip_mid
        yaws.append(math.degrees(math.atan2(float(sh_vec[2]), float(sh_vec[0]))))
        horiz = math.hypot(float(spine[0]), float(spine[2]))
        leans.append(math.degrees(math.atan2(horiz, max(float(spine[1]), 1e-4))))
        ankle_d = math.hypot(float(lm[28][0] - lm[27][0]), float(lm[28][2] - lm[27][2]))
        widths.append(ankle_d)
        ankle_ys.append(max(float(lm[27][1]), float(lm[28][1])))
        r_wrists.append(lm[16])
        l_wrists.append(lm[15])

    # Unwrapped yaw range
    unwrapped = np.rad2deg(np.unwrap(np.deg2rad(yaws)))
    yaw_range = float(unwrapped.max() - unwrapped.min())

    wrist_peak = 0.0
    if len(r_wrists) >= 2:
        rw_s = np.linalg.norm(np.diff(np.asarray(r_wrists), axis=0), axis=1) * fps
        lw_s = np.linalg.norm(np.diff(np.asarray(l_wrists), axis=0), axis=1) * fps
        wrist_peak = float(max(rw_s.max(), lw_s.max()))

    base_ankle_y = min(float(min(lm[27][1], lm[28][1])) for lm in valid)
    ankle_lift = max(0.0, float(max(ankle_ys)) - base_ankle_y)

    return {
        "coverage": round(cov, 4),
        "valid_frames": len(valid),
        "total_frames": len(sub),
        "duration_s": round((f1 - f0) / max(fps, 1e-6), 4),
        "torso_yaw_range_deg": round(yaw_range, 2),
        "torso_lean_deg": round(float(max(leans)), 2),
        "stance_width_m": round(float(max(widths)), 4),
        "wrist_peak_speed_m_s": round(wrist_peak, 4),
        "ankle_peak_lift_m": round(ankle_lift, 4),
    }


def verify_measured_dossier(
    dossier_path: str | dict[str, Any],
    landmarks_path: str | dict[str, Any],
    *,
    min_coverage: float = 0.50,
    timing_tol_s: float = 0.15,
) -> dict[str, Any]:
    """Verify numeric measurements and phase frame ranges in a dossier against landmark trajectories."""
    dossier = json.load(open(dossier_path, encoding="utf-8")) if isinstance(dossier_path, str) else dossier_path
    lm_data = json.load(open(landmarks_path, encoding="utf-8")) if isinstance(landmarks_path, str) else landmarks_path

    fps, frames = _load_landmark_frames(lm_data)
    n_frames = len(frames)
    if n_frames == 0:
        raise ValueError("Landmarks file contains 0 frames")
    total_dur_s = (n_frames - 1) / max(fps, 1e-6)

    phase_reports: list[dict[str, Any]] = []
    mismatches: list[str] = []
    all_measured_phases: dict[str, dict[str, Any]] = {}

    for ph in dossier.get("phases") or []:
        if not isinstance(ph, dict):
            continue
        pname = str(ph.get("name", "phase"))
        rs = ph.get("real_s")
        fr_spec = ph.get("frame_range")
        if fr_spec is not None and isinstance(fr_spec, (list, tuple)) and len(fr_spec) == 2:
            f0, f1 = int(fr_spec[0]), int(fr_spec[1])
            t0, t1 = f0 / fps, f1 / fps
        elif isinstance(rs, (list, tuple)) and len(rs) == 2 and all(isinstance(v, (int, float)) for v in rs):
            t0, t1 = float(rs[0]), float(rs[1])
            f0 = int(round(t0 * fps))
            f1 = int(round(t1 * fps))
        else:
            continue

        in_bounds = (0 <= f0 <= f1 < n_frames) or (t1 <= total_dur_s + timing_tol_s and f0 >= 0)
        cf0 = max(0, min(n_frames - 1, f0))
        cf1 = max(cf0, min(n_frames - 1, f1))
        meas = _measure_landmark_window(frames, cf0, cf1, fps)
        cov_ok = meas["coverage"] >= float(min_coverage)

        ph_issues: list[str] = []
        if not in_bounds:
            ph_issues.append(f"phase '{pname}' range [{f0}, {f1}] ({t0:.2f}..{t1:.2f}s) exceeds landmarks ({n_frames} frames, {total_dur_s:.2f}s)")
        if not cov_ok:
            ph_issues.append(f"phase '{pname}' landmark coverage {meas['coverage']:.2f} < {min_coverage:.2f}")

        # Verify optional phase-level numeric measurement ranges (e.g. phase["measured_ranges"])
        for m_key, m_range in (ph.get("measured_ranges") or {}).items():
            if m_key in meas and isinstance(m_range, (list, tuple)) and len(m_range) == 2:
                val = float(meas[m_key])
                lo_v, hi_v = float(m_range[0]), float(m_range[1])
                if not (lo_v <= val <= hi_v):
                    ph_issues.append(f"phase '{pname}' {m_key}={val} outside [{lo_v}, {hi_v}]")

        mismatches.extend(ph_issues)
        all_measured_phases[pname] = meas
        phase_reports.append({
            "phase": pname,
            "frame_range": [f0, f1],
            "time_range_s": [round(t0, 4), round(t1, 4)],
            "in_bounds": in_bounds,
            "measurements": meas,
            "pass": len(ph_issues) == 0,
            "issues": ph_issues,
        })

    # Compute whole-clip landmark measurements to verify dossier-level numeric checks
    whole_meas = _measure_landmark_window(frames, 0, n_frames - 1, fps)
    check_reports: list[dict[str, Any]] = []
    for ck in dossier.get("checks") or []:
        if not isinstance(ck, dict):
            continue
        measure_name = str(ck.get("measure") or ck.get("id") or "")
        rg = ck.get("range")
        if not (isinstance(rg, (list, tuple)) and len(rg) == 2):
            continue
        lo_v, hi_v = float(rg[0]), float(rg[1])

        # Determine frame slice for check if specified, else whole clip
        ck_fr = ck.get("frame_range")
        if isinstance(ck_fr, (list, tuple)) and len(ck_fr) == 2:
            cf0 = max(0, min(n_frames - 1, int(ck_fr[0])))
            cf1 = max(cf0, min(n_frames - 1, int(ck_fr[1])))
            src_m = _measure_landmark_window(frames, cf0, cf1, fps)
        elif ck.get("phase") and ck["phase"] in all_measured_phases:
            src_m = all_measured_phases[ck["phase"]]
        else:
            src_m = whole_meas

        if measure_name in src_m:
            val = float(src_m[measure_name])
            ok = lo_v <= val <= hi_v
            if not ok:
                mismatches.append(f"check '{ck.get('id', measure_name)}': {measure_name}={val} outside [{lo_v}, {hi_v}]")
            check_reports.append({
                "id": str(ck.get("id", measure_name)),
                "measure": measure_name,
                "value": val,
                "range": [lo_v, hi_v],
                "pass": ok,
            })

    if not phase_reports and not check_reports:
        mismatches.append("dossier has no measurable real_s/frame_range phases or landmark-verifiable numeric checks")

    passed = len(mismatches) == 0
    return {
        "schema": 1,
        "status": "pass" if passed else "fail",
        "pass": passed,
        "dossier": str(dossier.get("name", "")),
        "landmarks_fps": round(fps, 3),
        "landmarks_frames": n_frames,
        "landmarks_duration_s": round(total_dur_s, 4),
        "whole_clip_measurements": whole_meas,
        "phases_checked": len(phase_reports),
        "checks_verified": len(check_reports),
        "phase_reports": phase_reports,
        "check_reports": check_reports,
        "mismatches": mismatches,
        "summary": (
            f"dossier_verify {dossier.get('name', '')}: PASS ({len(phase_reports)} phase(s), {len(check_reports)} check(s))"
            if passed
            else f"dossier_verify {dossier.get('name', '')}: FAIL ({len(mismatches)} mismatch(es): {mismatches[0]})"
        ),
    }


def main(argv: list[str] | None = None) -> int:
    args = list(sys.argv[1:] if argv is None else argv)
    if not args or args[0] in ("-h", "--help"):
        print(__doc__ or "")
        return 0

    def _opt(flag: str, default: str | None = None) -> str | None:
        if flag in args:
            i = args.index(flag)
            if i + 1 < len(args):
                return args[i + 1]
        return default

    cmd = args[0]
    try:
        if cmd == "phases":
            if len(args) < 2:
                raise ValueError("phases requires <clip.json>")
            rep = judge_phases(args[1], root=ROOT)
            print(json.dumps(rep))
            return 0 if rep["pass"] else 1

        if cmd == "timing":
            if len(args) < 2:
                raise ValueError("timing requires <clip.json> --window <lo,hi>")
            win_str = _opt("--window")
            if not win_str or "," not in win_str:
                raise ValueError("--window must be <lo,hi> in seconds")
            lo_s, hi_s = (float(x.strip()) for x in win_str.split(",", 1))
            tol = float(_opt("--tolerance", "0.06") or "0.06")
            rep = check_contact_timing(args[1], (lo_s, hi_s), tolerance_s=tol, root=ROOT)
            print(json.dumps(rep))
            return 0 if rep["pass"] else 1

        if cmd == "readability":
            if len(args) < 2:
                raise ValueError("readability requires <clip.json>")
            cam_d = float(_opt("--cam-dist", "18.0") or "18.0")
            rep = check_game_distance_readability(args[1], cam_dist=cam_d, root=ROOT)
            print(json.dumps(rep))
            return 0 if rep["pass"] else 1

        if cmd == "dossier":
            if len(args) < 2:
                raise ValueError("dossier requires <dossier.json> --landmarks <landmarks.json>")
            lm_p = _opt("--landmarks")
            if not lm_p:
                raise ValueError("dossier requires --landmarks <landmarks.json>")
            rep = verify_measured_dossier(args[1], lm_p)
            print(json.dumps(rep))
            return 0 if rep["pass"] else 1

        if cmd == "all":
            if len(args) < 2:
                raise ValueError("all requires <clip.json>")
            clip_p = args[1]
            cam_d = float(_opt("--cam-dist", "18.0") or "18.0")
            win_str = _opt("--window")
            p_rep = judge_phases(clip_p, root=ROOT)
            r_rep = check_game_distance_readability(clip_p, cam_dist=cam_d, root=ROOT)
            t_rep = None
            if win_str and "," in win_str:
                lo_s, hi_s = (float(x.strip()) for x in win_str.split(",", 1))
                tol = float(_opt("--tolerance", "0.06") or "0.06")
                t_rep = check_contact_timing(clip_p, (lo_s, hi_s), tolerance_s=tol, root=ROOT)
            passed = bool(p_rep["pass"]) and bool(r_rep["pass"]) and (True if t_rep is None else bool(t_rep["pass"]))
            out = {
                "schema": 1,
                "status": "pass" if passed else "fail",
                "pass": passed,
                "name": p_rep.get("name"),
                "phases": p_rep,
                "readability": r_rep,
                "timing": t_rep,
                "summary": f"phase_judge all {p_rep.get('name')}: {'PASS' if passed else 'FAIL'}",
            }
            print(json.dumps(out))
            return 0 if passed else 1

        raise ValueError(f"Unknown phase_judge subcommand: {cmd}")
    except Exception as exc:
        print(json.dumps({"schema": 1, "status": "fail", "pass": False, "error": str(exc), "summary": f"phase_judge {cmd} failed: {exc}"}))
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
