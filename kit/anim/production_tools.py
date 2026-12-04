"""production_tools.py — Creative & cross-lane animation boosters (Deep-Dive Section 4A/4B).

Provides four self-contained, zero-stub production workflows:
  1. `apply_anime_timing`: Anime timing switch (moves on twos, held Hitstop frames, VFX smear markers).
  2. `generate_reaction_set`: Derives 6 directional/intensity MuJoCo physical hit reactions from ONE guard clip.
  3. `align_beats_to_sfx`: Timing-from-sound (locks windup/hit/recovery beats to an SFX lane hit clock).
  4. `weapon_profile_from_3d_meta`: Derives blade length, grip, and weight class from 3D lane asset metadata.
"""
from __future__ import annotations

import copy
import json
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


def apply_anime_timing(
    clip: dict[str, Any],
    *,
    on_twos: bool = True,
    hitstop_frames: int = 3,
    smear_frames: int = 1,
) -> dict[str, Any]:
    """Apply anime timing switch: hitstop freeze on Hit events, stepped on-twos cadence, and VFX impact markers."""
    out = copy.deepcopy(clip)
    times = out.get("times") or []
    n = len(times)
    if n < 4:
        return out
    fps = MC.clip_fps(out)
    hit_frames: list[int] = []
    for ev in out.get("events") or []:
        if isinstance(ev, dict) and ev.get("name") == "Hit":
            fi = int(np.argmin(np.abs(np.asarray(times, dtype=float) - float(ev["t"]))))
            hit_frames.append(fi)
    hit_frames = sorted(set(hit_frames))

    # Build remapped frame index schedule: hold each Hit frame for `hitstop_frames`
    # and optionally quantize non-impact frames to twos (stride 2)
    idx_map: list[int] = []
    for i in range(n):
        src_i = (i // 2) * 2 if (on_twos and i not in hit_frames and (i + 1) not in hit_frames) else i
        idx_map.append(min(n - 1, src_i))
        if i in hit_frames and hitstop_frames > 0:
            for _ in range(int(hitstop_frames)):
                idx_map.append(i)

    new_n = len(idx_map)
    out["times"] = [round(k / fps, 6) for k in range(new_n)]
    out["duration"] = float(out["times"][-1])
    for jdata in (out.get("joints") or {}).values():
        if isinstance(jdata, dict) and isinstance(jdata.get("frames"), list) and len(jdata["frames"]) == n:
            orig = jdata["frames"]
            jdata["frames"] = [list(orig[k]) for k in idx_map]
    if isinstance(out.get("root"), list) and len(out["root"]) == n:
        orig_r = out["root"]
        out["root"] = [list(orig_r[k]) for k in idx_map]
    if isinstance(out.get("sword"), dict):
        for tr in ("tip", "grip_path", "edge"):
            if isinstance(out["sword"].get(tr), list) and len(out["sword"][tr]) == n:
                orig_t = out["sword"][tr]
                out["sword"][tr] = [list(orig_t[k]) for k in idx_map]

    # Shift events onto new timeline + attach VFX Hitstop & Smear markers
    old_to_new: dict[int, int] = {}
    for new_i, old_i in enumerate(idx_map):
        if old_i not in old_to_new:
            old_to_new[old_i] = new_i

    new_events: list[dict[str, Any]] = []
    for ev in out.get("events") or []:
        if not isinstance(ev, dict):
            continue
        old_f = int(np.argmin(np.abs(np.asarray(times, dtype=float) - float(ev.get("t", 0.0)))))
        nf = old_to_new.get(old_f, min(old_f, new_n - 1))
        e2 = dict(ev, t=float(out["times"][nf]))
        new_events.append(e2)
        if ev.get("name") == "Hit":
            if smear_frames > 0 and nf >= 1:
                new_events.append({"name": "VFX_Smear", "t": float(out["times"][max(0, nf - int(smear_frames))])})
            if hitstop_frames > 0:
                new_events.append({
                    "name": "VFX_Hitstop",
                    "t": float(out["times"][nf]),
                    "frames": int(hitstop_frames),
                })

    out["events"] = sorted(new_events, key=lambda e: float(e.get("t", 0.0)))
    out["source"] = {
        **(out.get("source") or {}),
        "anime_timing": {"on_twos": bool(on_twos), "hitstop_frames": int(hitstop_frames), "smear_frames": int(smear_frames)},
    }
    return out


REACTION_PRESETS: dict[str, dict[str, Any]] = {
    "front_light": {"part": "Torso", "dir": [0.0, 0.1, 1.0], "speed": 9.0, "spin": 0.6, "dur": 0.05},
    "front_heavy": {"part": "Torso", "dir": [0.0, 0.15, 1.0], "speed": 17.0, "spin": 1.1, "dur": 0.065},
    "back_heavy": {"part": "Torso", "dir": [0.0, 0.1, -1.0], "speed": 16.0, "spin": 1.0, "dur": 0.065},
    "left_hook": {"part": "Head", "dir": [0.85, 0.15, 0.50], "speed": 13.0, "spin": 1.3, "dur": 0.055},
    "right_hook": {"part": "Head", "dir": [-0.85, 0.15, 0.50], "speed": 13.0, "spin": 1.3, "dur": 0.055},
    "uppercut_launch": {"part": "Head", "dir": [0.0, 0.78, 0.62], "speed": 15.0, "spin": 1.2, "dur": 0.06},
}


def generate_reaction_set(
    base_clip: dict[str, Any],
    *,
    hit_t: float = 0.25,
    presets: list[str] | None = None,
    root: str = ROOT,
) -> dict[str, dict[str, Any]]:
    """Derive a full directional/intensity reaction set from ONE authored guard/idle clip via MuJoCo."""
    import proc_physics as PP  # noqa: PLC0415

    rig = C.load_rig("r6", root=root)
    chosen = presets or list(REACTION_PRESETS.keys())
    out: dict[str, dict[str, Any]] = {}
    sole_loc = np.array([0.0, -1.0, 0.0, 1.0])

    for pname in chosen:
        if pname not in REACTION_PRESETS:
            continue
        cfg = dict(REACTION_PRESETS[pname], t=float(hit_t))
        c_react, disp = PP.react(
            base_clip,
            [cfg],
            neck_deg=52.0,
            root_give=0.75,
            root_rot_give=0.60,
            joint_give=0.30,
            part_give=0.14,
            give_s=0.34,
        )
        # Keep soles above floor
        wf = C.world_frames(c_react, rig)
        t_fr = c_react["joints"]["Torso"]["frames"]
        for i, fr in enumerate(wf):
            low_y = min(float((fr["Left Leg"] @ sole_loc)[1]), float((fr["Right Leg"] @ sole_loc)[1]))
            if low_y < -3.005:
                t_fr[i][5] = round(float(t_fr[i][5]) + (-3.0 - low_y), 5)
        c_react["name"] = f"{base_clip.get('name', 'Guard')}_React_{pname}"
        c_react["events"] = [{"name": "ReactHit", "t": float(hit_t), "preset": pname}]
        c_react["source"] = {**(c_react.get("source") or {}), "engine": "reaction_set", "preset": pname, "peak_disp": round(float(disp), 3)}
        out[pname] = c_react
    return out


def align_beats_to_sfx(
    gesture_spec: dict[str, Any],
    sfx_hit_times: list[float],
    *,
    windup_lead_s: float = 0.22,
    follow_lag_s: float = 0.14,
) -> dict[str, Any]:
    """Timing-from-sound: align strike beat timestamps in a gesture spec to an SFX lane hit clock."""
    out = copy.deepcopy(gesture_spec)
    beats = out.get("beats") or []
    hits_t = sorted(float(t) for t in sfx_hit_times if float(t) > 0.05)
    if not beats or not hits_t:
        return out

    strike_beats = [b for b in beats if str(b.get("name") or "").startswith("hit")]
    for idx, sb in enumerate(strike_beats):
        if idx >= len(hits_t):
            break
        target_t = hits_t[idx]
        old_t = float(sb.get("t", target_t))
        delta = target_t - old_t
        suf = str(sb["name"])[3:]
        sb["t"] = round(target_t, 4)
        for b in beats:
            bn = str(b.get("name") or "")
            if bn == f"windup{suf}":
                b["t"] = round(max(0.05, target_t - windup_lead_s), 4)
            elif bn == f"launch{suf}":
                b["t"] = round(max(0.08, target_t - 0.5 * windup_lead_s), 4)
            elif bn == f"through{suf}":
                b["t"] = round(target_t + follow_lag_s, 4)
            elif bn == f"hold{suf}":
                b["t"] = round(target_t + follow_lag_s + 0.09, 4)
    # Enforce strictly monotonic timestamps
    for i in range(1, len(beats)):
        if float(beats[i]["t"]) <= float(beats[i - 1]["t"]) + 0.02:
            beats[i]["t"] = round(float(beats[i - 1]["t"]) + 0.03, 4)
    out["end"] = round(float(beats[-1]["t"]), 4)
    out["sfx_aligned"] = True
    return out


def align_clip_events_to_sfx(
    clip: dict[str, Any],
    sfx_hit_times: list[float],
) -> dict[str, Any]:
    """Align Hit/ReactHit timestamps on an authored clip to an SFX lane hit clock (clamped to clip duration)."""
    out = copy.deepcopy(clip)
    times = out.get("times") or []
    hits_t = sorted(float(t) for t in sfx_hit_times if float(t) > 0.02)
    if not times or not hits_t:
        return out
    dur = float(times[-1])
    events = [dict(e) for e in (out.get("events") or []) if isinstance(e, dict)]
    hit_indices = [i for i, e in enumerate(events) if str(e.get("name") or "") in ("Hit", "ReactHit")]
    if hit_indices:
        for idx, ev_i in enumerate(hit_indices):
            if idx >= len(hits_t):
                break
            t_clamped = round(min(dur, max(0.03, hits_t[idx])), 4)
            events[ev_i]["t"] = t_clamped
            events[ev_i]["sfx_aligned"] = True
    else:
        for t_sfx in hits_t:
            if t_sfx <= dur + 0.02:
                events.append({"name": "Hit", "t": round(min(dur, t_sfx), 4), "by": "Right Arm", "sfx_aligned": True})
    out["events"] = sorted(events, key=lambda e: float(e.get("t", 0.0)))
    out["source"] = {**(out.get("source") or {}), "sfx_aligned": True, "sfx_hit_times": [round(t, 4) for t in hits_t]}
    return out


def weapon_profile_from_3d_meta(meta: dict[str, Any]) -> dict[str, Any]:
    """Derive exact gesture_synth weapon dimensions/weight class from 3D lane asset metadata."""
    dims = meta.get("dimensions_studs") or meta.get("size_studs") or meta.get("bbox_studs")
    if isinstance(dims, (list, tuple)) and len(dims) == 3:
        length = round(float(max(dims)), 3)
    else:
        length = float(meta.get("length_studs") or meta.get("length") or 4.8)
    length = max(1.2, min(9.0, length))
    grip = float(meta.get("grip_studs") or round(min(1.8, max(0.45, length * 0.24)), 3))
    mass_kg = meta.get("mass_kg")
    if isinstance(mass_kg, (int, float)) and float(mass_kg) > 0:
        weight = round(max(0.65, min(1.85, 0.70 + float(mass_kg) * 0.22)), 3)
    else:
        weight = round(max(0.65, min(1.85, 0.60 + length * 0.12)), 3)
    two_hand = bool(meta.get("two_hand")) if "two_hand" in meta else (length >= 4.2 or weight >= 1.15)
    kind = str(meta.get("weapon") or meta.get("kind") or ("greatsword" if length >= 5.8 else ("dagger" if length <= 2.2 else "katana")))
    return {
        "weapon": kind,
        "kind": kind,
        "length": length,
        "grip": grip,
        "two_hand": two_hand,
        "grip_spacing": round(min(0.85, max(0.35, grip * 0.42)), 3),
        "weight": weight,
        "from_3d_asset": str(meta.get("asset") or meta.get("name") or "unknown"),
    }
