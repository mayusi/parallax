"""moveset_builder.py — Linked Combat Moveset Verification, Combo Reel & Bounded Style Variants.

Provides three core Section 4 tools built directly on ``clip.py``, ``motion_core.py``, and ``validate_r6.py``:
  1. ``verify_moveset``: shared stance check across clips, end->start transition error check,
     and cancel-window + input-buffering combo tree JSON export derived from clip events.
  2. ``build_moveset_reel``: generates a moveset combo reel JSON and self-contained interactive
     HTML5 playback & transition-audit page for the full combo sequence.
  3. ``generate_style_variants``: generates bounded, deterministic in-style runtime variations
     strictly within accepted pose drift & contract gates (preserving start/end seams & floor clearance).

CLI (single-line JSON verdict on stdout):
    python kit/anim/moveset_builder.py verify <clip1.json> <clip2.json> ... [--guard <g.json>] [--out <tree.json>]
    python kit/anim/moveset_builder.py reel <clip1.json> <clip2.json> ... --out-html <reel.html> [--out-json <reel.json>]
    python kit/anim/moveset_builder.py variants <clip.json> [--count 3] [--out-dir <dir>] [--max-drift-deg 8.0]
"""

from __future__ import annotations

import copy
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
import validate_r6 as VR  # noqa: E402

_R6_JOINTS = ("Torso", "Head", "Right Arm", "Left Arm", "Right Leg", "Left Leg")


def _load_clip_map(clips_or_paths: list[str | dict[str, Any]] | dict[str, str | dict[str, Any]]) -> dict[str, dict[str, Any]]:
    out: dict[str, dict[str, Any]] = {}
    if isinstance(clips_or_paths, dict):
        for name, item in clips_or_paths.items():
            out[str(name)] = C.load_clip(item) if isinstance(item, str) else copy.deepcopy(item)
        return out
    for idx, item in enumerate(clips_or_paths):
        if isinstance(item, str):
            c = C.load_clip(item)
            base = os.path.basename(item)
            nm = base[: -len(".clip.json")] if base.endswith(".clip.json") else os.path.splitext(base)[0]
        else:
            c = copy.deepcopy(item)
            nm = str(c.get("name") or f"Move_{idx + 1}")
        key = nm
        suffix = 2
        while key in out:
            key = f"{nm}_{suffix}"
            suffix += 1
        out[key] = c
    return out


def _pose_diff(clip_a: dict[str, Any], idx_a: int, clip_b: dict[str, Any], idx_b: int) -> dict[str, Any]:
    """Compare two clip frames across shared R6 joints -> worst angle (deg), worst pos (studs), per-joint breakdown."""
    ja = clip_a.get("joints") or {}
    jb = clip_b.get("joints") or {}
    worst_deg = 0.0
    worst_deg_joint = ""
    worst_pos = 0.0
    worst_pos_joint = ""
    per_joint: dict[str, dict[str, float]] = {}

    for j in _R6_JOINTS:
        fa = (ja.get(j) or {}).get("frames")
        fb = (jb.get(j) or {}).get("frames")
        if not fa or not fb:
            continue
        va = fa[max(0, min(len(fa) - 1, idx_a))]
        vb = fb[max(0, min(len(fb) - 1, idx_b))]
        ang = float(C.quat_angle(va[:4], vb[:4]))
        pos = float(np.linalg.norm(np.asarray(va[4:7], dtype=float) - np.asarray(vb[4:7], dtype=float)))
        per_joint[j] = {"deg": round(ang, 3), "pos": round(pos, 4)}
        if ang > worst_deg:
            worst_deg = ang
            worst_deg_joint = j
        if pos > worst_pos:
            worst_pos = pos
            worst_pos_joint = j

    return {
        "max_deg": round(worst_deg, 3),
        "worst_deg_joint": worst_deg_joint,
        "max_pos": round(worst_pos, 4),
        "worst_pos_joint": worst_pos_joint,
        "per_joint": per_joint,
    }


def _stance_signature(clip_data: dict[str, Any], frame_idx: int, rig: dict[str, Any]) -> dict[str, Any]:
    wf = C.world_frames(clip_data, rig)
    fr = wf[max(0, min(len(wf) - 1, frame_idx))]
    sole_loc = np.array([0.0, -1.0, 0.0, 1.0], dtype=float)
    torso = fr["Torso"]
    fwd = torso[:3, :3] @ np.array([0.0, 0.0, -1.0])
    yaw_deg = math.degrees(math.atan2(fwd[0], -fwd[2]))
    lean_deg = math.degrees(math.asin(max(-1.0, min(1.0, -fwd[1]))))
    rf = (fr["Right Leg"] @ sole_loc)[:3] if "Right Leg" in fr else np.array([0.5, -3.0, 0.0])
    lf = (fr["Left Leg"] @ sole_loc)[:3] if "Left Leg" in fr else np.array([-0.5, -3.0, 0.0])
    stance_w = float(np.linalg.norm((rf - lf)[[0, 2]]))
    bal = MC.frame_balance_margin(fr, rig)
    return {
        "torso_yaw_deg": round(yaw_deg, 2),
        "torso_lean_deg": round(lean_deg, 2),
        "torso_y": round(float(torso[1, 3]), 3),
        "stance_width": round(stance_w, 3),
        "balance_margin_st": float(bal.get("margin_st", 0.0)),
    }


def _extract_combo_windows(clip_data: dict[str, Any], rig: dict[str, Any]) -> dict[str, Any]:
    """Derive active strike window, cancel window, and input-buffer window from clip events & striker speed."""
    fps = MC.clip_fps(clip_data)
    times = np.asarray(clip_data.get("times") or [0.0], dtype=float)
    n = len(times)
    dur = float(times[-1] - times[0]) if n >= 2 else 0.0
    t0 = float(times[0]) if n >= 1 else 0.0

    events = [
        ev
        for ev in (clip_data.get("events") or [])
        if isinstance(ev, dict) and isinstance(ev.get("t"), (int, float))
    ]
    hit_times = sorted(
        round(float(ev["t"]) - t0, 4)
        for ev in events
        if str(ev.get("name", "")).lower() in C.HIT_NAMES
    )
    cancel_ev = next(
        (float(ev["t"]) - t0 for ev in events if "cancel" in str(ev.get("name", "")).lower()),
        None,
    )

    # Estimate striker peak time if Hit events are absent
    sw = clip_data.get("sword") if isinstance(clip_data.get("sword"), dict) else None
    if sw and isinstance(sw.get("tip"), list) and len(sw["tip"]) == n and n >= 2:
        pts = np.asarray(sw["tip"], dtype=float)
        spd = np.r_[0.0, np.linalg.norm(np.diff(pts, axis=0), axis=1)] * fps
    elif n >= 2:
        wf = C.world_frames(clip_data, rig)
        end_loc = np.array([0.0, -1.0, 0.0, 1.0], dtype=float)
        best = np.zeros(n, dtype=float)
        for limb in ("Right Arm", "Left Arm", "Right Leg", "Left Leg"):
            if limb in wf[0]:
                pts = np.array([(fr[limb] @ end_loc)[:3] for fr in wf], dtype=float)
                s = np.r_[0.0, np.linalg.norm(np.diff(pts, axis=0), axis=1)] * fps
                if float(s.max()) > float(best.max()):
                    best = s
        spd = best
    else:
        spd = np.zeros(max(n, 1), dtype=float)

    peak_idx = int(np.argmax(spd)) if len(spd) else 0
    peak_t = float(times[peak_idx] - t0) if n >= 1 else 0.0
    primary_hit = hit_times[0] if hit_times else round(peak_t, 4)
    last_hit = hit_times[-1] if hit_times else primary_hit

    active_start = round(max(0.0, primary_hit - min(0.08, dur * 0.15)), 4)
    active_end = round(min(dur, last_hit + min(0.08, dur * 0.15)), 4)

    # Cancel window opens right after hitstop (~0.06s after last Hit), closes near end of recovery
    cancel_open = round(cancel_ev if cancel_ev is not None else min(dur * 0.88, last_hit + max(0.05, dur * 0.08)), 4)
    cancel_close = round(min(dur, max(cancel_open + 0.04, dur * 0.96)), 4)
    if cancel_open > cancel_close:
        cancel_open = round(max(0.0, cancel_close - 0.04), 4)

    # Input buffer window opens ~0.18s before cancel_open (allows responsive queueing during hitstop/strike)
    buffer_open = round(max(0.0, cancel_open - min(0.18, dur * 0.30)), 4)

    return {
        "fps": round(fps, 3),
        "duration_s": round(dur, 4),
        "hit_times_s": hit_times,
        "peak_speed_t_s": round(peak_t, 4),
        "active_window_s": [active_start, active_end],
        "cancel_window_s": [cancel_open, cancel_close],
        "input_buffer_s": [buffer_open, cancel_open],
        "events": [
            {"name": str(ev.get("name", "")), "t": round(float(ev["t"]) - t0, 4)}
            for ev in events
        ],
    }


def verify_moveset(
    clips_or_paths: list[str | dict[str, Any]] | dict[str, str | dict[str, Any]],
    *,
    chains: list[list[str]] | None = None,
    guard_clip: str | dict[str, Any] | None = None,
    max_seam_deg: float = 15.0,
    max_seam_pos: float = 0.35,
    max_stance_deg: float = 20.0,
    name: str = "CombatMoveset",
    root: str = ROOT,
) -> dict[str, Any]:
    """Verify a linked combat moveset: shared stance check, end->start seam check, and combo tree JSON."""
    clips = _load_clip_map(clips_or_paths)
    if not clips:
        raise ValueError("verify_moveset requires at least one clip")
    rig = C.load_rig("r6", root=root)
    move_names = list(clips.keys())

    if guard_clip is not None:
        ref_clip = C.load_clip(guard_clip) if isinstance(guard_clip, str) else guard_clip
        ref_name = str(ref_clip.get("name") or "Guard")
    else:
        ref_name = move_names[0]
        ref_clip = clips[ref_name]

    ref_sig = _stance_signature(ref_clip, 0, rig)
    stance_checks: dict[str, Any] = {}
    problems: list[str] = []

    for mv, c in clips.items():
        diff = _pose_diff(ref_clip, 0, c, 0)
        sig = _stance_signature(c, 0, rig)
        ok = diff["max_deg"] <= max_stance_deg
        stance_checks[mv] = {
            "pass": ok,
            "delta_deg": diff["max_deg"],
            "worst_joint": diff["worst_deg_joint"],
            "delta_pos": diff["max_pos"],
            "stance_width_delta": round(abs(sig["stance_width"] - ref_sig["stance_width"]), 3),
            "signature": sig,
        }
        if not ok:
            problems.append(
                f"STANCE_DRIFT({mv}): opening pose differs {diff['max_deg']:.1f}deg from {ref_name} ({diff['worst_deg_joint']})"
            )

    resolved_chains = chains if chains is not None else ([move_names] if len(move_names) >= 2 else [])
    transitions: list[dict[str, Any]] = []
    next_map: dict[str, list[dict[str, Any]]] = {mv: [] for mv in move_names}

    for chain in resolved_chains:
        for src, dst in zip(chain, chain[1:]):
            if src not in clips or dst not in clips:
                problems.append(f"MISSING_CHAIN_CLIP: {src} -> {dst}")
                continue
            ca, cb = clips[src], clips[dst]
            na = len(ca.get("times") or [])
            seam = _pose_diff(ca, max(0, na - 1), cb, 0)
            ok = seam["max_deg"] <= max_seam_deg and seam["max_pos"] <= max_seam_pos
            blend_s = round(max(0.05, min(0.18, seam["max_deg"] / 180.0)), 3)
            rec = {
                "from": src,
                "to": dst,
                "end_to_start_deg": seam["max_deg"],
                "end_to_start_pos": seam["max_pos"],
                "worst_deg_joint": seam["worst_deg_joint"],
                "worst_pos_joint": seam["worst_pos_joint"],
                "recommended_blend_s": blend_s,
                "pass": ok,
            }
            transitions.append(rec)
            next_map[src].append({
                "to": dst,
                "trigger": "AttackInput",
                "blend_time_s": blend_s,
                "seam_deg": seam["max_deg"],
                "seam_pos": seam["max_pos"],
                "seamless": ok,
            })
            if not ok:
                problems.append(
                    f"SEAM_ERROR({src}->{dst}): {seam['max_deg']:.1f}deg / {seam['max_pos']:.3f}st "
                    f"(limits {max_seam_deg}deg / {max_seam_pos}st)"
                )

    # Build combo tree JSON
    states: dict[str, Any] = {}
    for mv, c in clips.items():
        win = _extract_combo_windows(c, rig)
        bal = MC.clip_balance_report(c, rig)
        states[mv] = {
            "clip_name": str(c.get("name") or mv),
            "fps": win["fps"],
            "duration_s": win["duration_s"],
            "hit_times_s": win["hit_times_s"],
            "active_window_s": win["active_window_s"],
            "cancel_window_s": win["cancel_window_s"],
            "input_buffer_s": win["input_buffer_s"],
            "balanced": bool(bal.get("balanced", True)),
            "min_balance_margin_st": float(bal.get("min_margin_st", 0.0)),
            "transitions": next_map[mv],
            "events": win["events"],
        }

    combo_tree = {
        "schema": 1,
        "name": name,
        "entry": move_names[0],
        "guard_reference": ref_name,
        "chains": resolved_chains,
        "states": states,
    }

    passed = len(problems) == 0
    return {
        "schema": 1,
        "status": "pass" if passed else "fail",
        "pass": passed,
        "name": name,
        "move_count": len(move_names),
        "shared_stance": {
            "reference": ref_name,
            "reference_signature": ref_sig,
            "max_stance_deg": max_stance_deg,
            "all_pass": all(v["pass"] for v in stance_checks.values()),
            "per_move": stance_checks,
        },
        "transitions": transitions,
        "combo_tree": combo_tree,
        "problems": problems,
        "summary": (
            f"moveset {name}: PASS ({len(move_names)} moves, {len(transitions)} transitions, shared stance ok)"
            if passed
            else f"moveset {name}: FAIL ({len(problems)} problem(s): {problems[0]})"
        ),
    }


def _sample_reel_frames(clips: dict[str, dict[str, Any]], sequence: list[str], rig: dict[str, Any]) -> list[dict[str, Any]]:
    """Sample lightweight world part centers & blade tips for the interactive HTML combo reel."""
    frames_out: list[dict[str, Any]] = []
    t_acc = 0.0
    for mv in sequence:
        c = clips[mv]
        wf = C.world_frames(c, rig)
        fps = MC.clip_fps(c)
        n = len(wf)
        stride = max(1, int(round(fps / 30.0)))
        sw = c.get("sword") if isinstance(c.get("sword"), dict) else None
        tips = sw.get("tip") if (sw and isinstance(sw.get("tip"), list) and len(sw["tip"]) == n) else None
        grips = sw.get("grip_path") if (sw and isinstance(sw.get("grip_path"), list) and len(sw["grip_path"]) == n) else None
        times = c.get("times") or [i / max(fps, 1.0) for i in range(n)]
        for i in range(0, n, stride):
            fr = wf[i]
            parts = {p: [round(float(v), 3) for v in fr[p][:3, 3]] for p in _R6_JOINTS if p in fr}
            rec: dict[str, Any] = {
                "move": mv,
                "frame": i,
                "t": round(t_acc + float(times[i]) - float(times[0]), 4),
                "parts": parts,
            }
            if tips is not None and grips is not None:
                rec["blade"] = [
                    [round(float(v), 3) for v in grips[i]],
                    [round(float(v), 3) for v in tips[i]],
                ]
            frames_out.append(rec)
        t_acc += float(times[-1] - times[0]) if n >= 2 else 0.0
    return frames_out


def build_moveset_reel(
    clips_or_paths: list[str | dict[str, Any]] | dict[str, str | dict[str, Any]],
    *,
    out_json: str | None = None,
    out_html: str | None = None,
    chains: list[list[str]] | None = None,
    name: str = "CombatMoveset",
    max_seam_deg: float = 15.0,
    max_stance_deg: float = 20.0,
    root: str = ROOT,
) -> dict[str, Any]:
    """Generate a moveset combo reel JSON and/or self-contained interactive HTML5 reel player."""
    clips = _load_clip_map(clips_or_paths)
    ver = verify_moveset(
        clips,
        chains=chains,
        name=name,
        max_seam_deg=max_seam_deg,
        max_stance_deg=max_stance_deg,
        root=root,
    )
    rig = C.load_rig("r6", root=root)
    seq = (chains[0] if chains and chains[0] else list(clips.keys()))
    seq = [m for m in seq if m in clips]
    sampled = _sample_reel_frames(clips, seq, rig)

    segments: list[dict[str, Any]] = []
    t_cursor = 0.0
    for mv in seq:
        st = ver["combo_tree"]["states"][mv]
        dur = float(st["duration_s"])
        segments.append({
            "move": mv,
            "start_s": round(t_cursor, 4),
            "end_s": round(t_cursor + dur, 4),
            "duration_s": dur,
            "hit_times_s": [round(t_cursor + h, 4) for h in st["hit_times_s"]],
            "cancel_window_s": [round(t_cursor + st["cancel_window_s"][0], 4), round(t_cursor + st["cancel_window_s"][1], 4)],
            "input_buffer_s": [round(t_cursor + st["input_buffer_s"][0], 4), round(t_cursor + st["input_buffer_s"][1], 4)],
        })
        t_cursor += dur

    reel_data = {
        "schema": 1,
        "name": name,
        "sequence": seq,
        "total_duration_s": round(t_cursor, 4),
        "segments": segments,
        "transitions": ver["transitions"],
        "shared_stance": ver["shared_stance"],
        "combo_tree": ver["combo_tree"],
        "frames": sampled,
    }

    if out_json:
        abs_j = out_json if os.path.isabs(out_json) else os.path.join(root, out_json)
        os.makedirs(os.path.dirname(abs_j), exist_ok=True)
        with open(abs_j, "w", encoding="utf-8", newline="\n") as fh:
            json.dump(reel_data, fh, indent=2)

    if out_html:
        abs_h = out_html if os.path.isabs(out_html) else os.path.join(root, out_html)
        os.makedirs(os.path.dirname(abs_h), exist_ok=True)
        reel_json_str = json.dumps(reel_data, separators=(",", ":")).replace("</", "<\\/")
        html = f"""<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="utf-8" />
<title>{name} — Moveset Combo Reel</title>
<style>
  body {{ margin:0; font-family:-apple-system,Segoe UI,sans-serif; background:#0f131a; color:#e6edf7; }}
  header {{ padding:12px 18px; background:#171d27; border-bottom:1px solid #2c374b; display:flex; justify-content:space-between; align-items:center; }}
  .grid {{ display:grid; grid-template-columns:1.2fr 1fr; gap:14px; padding:14px; }}
  .card {{ background:#171d27; border:1px solid #2c374b; border-radius:8px; padding:12px; }}
  canvas {{ width:100%; height:380px; background:#0b0f16; border-radius:6px; display:block; }}
  table {{ width:100%; border-collapse:collapse; font-size:12px; }}
  th, td {{ text-align:left; padding:6px 8px; border-bottom:1px solid #263144; }}
  .ok {{ color:#38d39f; }} .bad {{ color:#ff5c6c; }}
  .bar-track {{ position:relative; height:26px; background:#0b0f16; border:1px solid #2c374b; border-radius:4px; margin-top:8px; overflow:hidden; }}
  .seg {{ position:absolute; top:0; bottom:0; border-right:1px solid #0f131a; font-size:11px; padding:4px 6px; box-sizing:border-box; white-space:nowrap; overflow:hidden; }}
  button {{ background:#1f4c84; color:#fff; border:1px solid #4da3ff; border-radius:5px; padding:5px 11px; cursor:pointer; }}
</style>
</head>
<body>
<header>
  <div><strong>{name}</strong> &mdash; Combo Reel ({len(seq)} moves, {t_cursor:.2f}s)</div>
  <div><button id="btnPlay">Pause</button> <span id="lblTime" style="margin-left:8px;font-size:12px">0.00s</span></div>
</header>
<div class="grid">
  <div class="card">
    <canvas id="cv" width="640" height="380"></canvas>
    <input id="scrub" type="range" min="0" max="{max(len(sampled)-1, 1)}" value="0" style="width:100%;margin-top:8px" />
    <div class="bar-track" id="segBar"></div>
  </div>
  <div class="card">
    <h3 style="margin-top:0">Transitions &amp; Cancel Windows</h3>
    <table>
      <thead><tr><th>Transition</th><th>Seam Deg</th><th>Seam Pos</th><th>Blend</th><th>Status</th></tr></thead>
      <tbody id="trBody"></tbody>
    </table>
    <h3>Combo States</h3>
    <table>
      <thead><tr><th>Move</th><th>Duration</th><th>Cancel Window</th><th>Input Buffer</th></tr></thead>
      <tbody id="stBody"></tbody>
    </table>
  </div>
</div>
<script>
const REEL = {reel_json_str};
const cv = document.getElementById("cv"), ctx = cv.getContext("2d");
const scrub = document.getElementById("scrub");
let playing = true, idx = 0;

// Populate tables
const trBody = document.getElementById("trBody");
REEL.transitions.forEach(tr => {{
  const row = document.createElement("tr");
  row.innerHTML = `<td>${{tr.from}} &rarr; ${{tr.to}}</td><td>${{tr.end_to_start_deg}}&deg;</td><td>${{tr.end_to_start_pos}} st</td><td>${{tr.recommended_blend_s}}s</td><td class="${{tr.pass?'ok':'bad'}}">${{tr.pass?'PASS':'FAIL'}}</td>`;
  trBody.appendChild(row);
}});
const stBody = document.getElementById("stBody");
Object.entries(REEL.combo_tree.states).forEach(([mv, st]) => {{
  const row = document.createElement("tr");
  row.innerHTML = `<td>${{mv}}</td><td>${{st.duration_s}}s</td><td>[${{st.cancel_window_s[0]}}, ${{st.cancel_window_s[1]}}]s</td><td>[${{st.input_buffer_s[0]}}, ${{st.input_buffer_s[1]}}]s</td>`;
  stBody.appendChild(row);
}});
const segBar = document.getElementById("segBar");
const colors = ["#2b5b9e","#3c7a64","#7a5b2b","#6c3c7a"];
REEL.segments.forEach((sg, i) => {{
  const d = document.createElement("div");
  d.className = "seg";
  d.style.left = (sg.start_s / Math.max(REEL.total_duration_s, 1e-4) * 100) + "%";
  d.style.width = (sg.duration_s / Math.max(REEL.total_duration_s, 1e-4) * 100) + "%";
  d.style.background = colors[i % colors.length];
  d.textContent = sg.move;
  segBar.appendChild(d);
}});

function proj(p) {{
  // 3/4 view projection of character-space point [x, y, z]
  const a = 0.55;
  const rx = p[0]*Math.cos(a) - p[2]*Math.sin(a);
  const rz = p[0]*Math.sin(a) + p[2]*Math.cos(a);
  const scale = 58 / (1 + rz * 0.06);
  return [cv.width*0.5 + rx*scale, cv.height*0.56 - p[1]*scale];
}}

function drawFrame(fi) {{
  ctx.clearRect(0, 0, cv.width, cv.height);
  const f = REEL.frames[fi];
  if (!f) return;
  document.getElementById("lblTime").textContent = `${{f.move}} | t=${{f.t.toFixed(2)}}s`;
  // Ground line
  const g1 = proj([-3, -3, 0]), g2 = proj([3, -3, 0]);
  ctx.strokeStyle = "#2c374b"; ctx.lineWidth = 2;
  ctx.beginPath(); ctx.moveTo(g1[0], g1[1]); ctx.lineTo(g2[0], g2[1]); ctx.stroke();

  const p = f.parts;
  const links = [["Torso","Head"],["Torso","Right Arm"],["Torso","Left Arm"],["Torso","Right Leg"],["Torso","Left Leg"]];
  ctx.strokeStyle = "#4da3ff"; ctx.lineWidth = 5; ctx.lineCap = "round";
  links.forEach(([a,b]) => {{
    if (p[a] && p[b]) {{
      const pa = proj(p[a]), pb = proj(p[b]);
      ctx.beginPath(); ctx.moveTo(pa[0], pa[1]); ctx.lineTo(pb[0], pb[1]); ctx.stroke();
    }}
  }});
  Object.entries(p).forEach(([nm, pt]) => {{
    const pp = proj(pt);
    ctx.beginPath(); ctx.arc(pp[0], pp[1], nm==="Torso"?10:7, 0, Math.PI*2);
    ctx.fillStyle = nm==="Head" ? "#f2c14e" : "#e6edf7";
    ctx.fill();
  }});
  if (f.blade) {{
    const ba = proj(f.blade[0]), bb = proj(f.blade[1]);
    ctx.strokeStyle = "#ff5c6c"; ctx.lineWidth = 3;
    ctx.beginPath(); ctx.moveTo(ba[0], ba[1]); ctx.lineTo(bb[0], bb[1]); ctx.stroke();
  }}
}}

document.getElementById("btnPlay").addEventListener("click", () => {{
  playing = !playing;
  document.getElementById("btnPlay").textContent = playing ? "Pause" : "Play";
}});
scrub.addEventListener("input", () => {{ playing = false; idx = Number(scrub.value); drawFrame(idx); }});
setInterval(() => {{
  if (playing && REEL.frames.length) {{
    idx = (idx + 1) % REEL.frames.length;
    scrub.value = idx;
    drawFrame(idx);
  }}
}}, 33);
drawFrame(0);
</script>
</body>
</html>
"""
        with open(abs_h, "w", encoding="utf-8", newline="\n") as fh:
            fh.write(html)

    return {
        "schema": 1,
        "status": "pass" if ver["pass"] else "fail",
        "pass": ver["pass"],
        "name": name,
        "sequence": seq,
        "total_duration_s": round(t_cursor, 4),
        "frame_count": len(sampled),
        "out_json": out_json,
        "out_html": out_html,
        "transitions": ver["transitions"],
        "problems": ver["problems"],
        "summary": f"moveset reel {name}: {len(seq)} moves ({t_cursor:.2f}s), {len(ver['problems'])} problem(s)",
    }


def _mul_quat(q1: list[float], q2: list[float]) -> list[float]:
    x1, y1, z1, w1 = (float(v) for v in q1[:4])
    x2, y2, z2, w2 = (float(v) for v in q2[:4])
    q = np.array([
        w1 * x2 + x1 * w2 + y1 * z2 - z1 * y2,
        w1 * y2 - x1 * z2 + y1 * w2 + z1 * x2,
        w1 * z2 + x1 * y2 - y1 * x2 + z1 * w2,
        w1 * w2 - x1 * x2 - y1 * y2 - z1 * z2,
    ], dtype=float)
    n = float(np.linalg.norm(q))
    if n > 1e-9:
        q /= n
    return [round(float(v), 6) for v in q]


def _axis_angle_quat(axis: tuple[float, float, float], deg: float) -> list[float]:
    ax = np.asarray(axis, dtype=float)
    n = float(np.linalg.norm(ax))
    if n < 1e-9 or abs(deg) < 1e-6:
        return [0.0, 0.0, 0.0, 1.0]
    ax /= n
    half = math.radians(deg) * 0.5
    s = math.sin(half)
    return [float(ax[0] * s), float(ax[1] * s), float(ax[2] * s), float(math.cos(half))]


def generate_style_variants(
    clip_or_path: str | dict[str, Any],
    *,
    count: int = 3,
    seed: int = 42,
    max_pose_drift_deg: float = 8.0,
    max_pos_drift: float = 0.10,
    category: str = "combat",
    root: str = ROOT,
) -> dict[str, Any]:
    """Generate bounded in-style runtime variations staying strictly within pose drift & contract gates."""
    base = C.load_clip(clip_or_path) if isinstance(clip_or_path, str) else copy.deepcopy(clip_or_path)
    rig = C.load_rig(base.get("rig", "R6"), root=root)
    base_vr = VR.validate_clip(base, rig, root=root, category=category)
    base_bal = MC.clip_balance_report(base, rig)
    base_prob_n = len(base_vr.get("problems") or [])

    rng = np.random.default_rng(int(seed))
    n = len(base.get("times") or [])
    if n < 3:
        raise ValueError("Clip needs at least 3 frames to generate style variants")

    # Smooth C2 boundary-preserving envelope (0 at first & last frame so combo seams stay exact!)
    u = np.linspace(0.0, 1.0, n)
    env = np.sin(np.pi * u) ** 2

    variants: list[dict[str, Any]] = []
    variant_reports: list[dict[str, Any]] = []

    for vi in range(int(count)):
        cand = copy.deepcopy(base)
        cand["name"] = f"{base.get('name', 'Clip')}_var{vi + 1}"

        # Deterministic bounded per-joint angle & tiny position offsets scaled well within limits
        ang_budget = min(float(max_pose_drift_deg) * 0.72, 6.5)
        pos_budget = min(float(max_pos_drift) * 0.60, 0.05)

        torso_yaw = float(rng.uniform(-ang_budget, ang_budget))
        torso_lean = float(rng.uniform(-ang_budget * 0.5, ang_budget * 0.5))
        head_yaw = float(rng.uniform(-ang_budget * 0.8, ang_budget * 0.8))
        r_arm_pitch = float(rng.uniform(-ang_budget, ang_budget))
        l_arm_pitch = float(rng.uniform(-ang_budget, ang_budget))
        hip_bob = float(rng.uniform(-pos_budget, pos_budget))

        joint_deltas = {
            "Torso": (_axis_angle_quat((0.0, 1.0, 0.0), torso_yaw), _axis_angle_quat((1.0, 0.0, 0.0), torso_lean)),
            "Head": (_axis_angle_quat((0.0, 1.0, 0.0), head_yaw), None),
            "Right Arm": (_axis_angle_quat((1.0, 0.0, 0.0), r_arm_pitch), None),
            "Left Arm": (_axis_angle_quat((1.0, 0.0, 0.0), l_arm_pitch), None),
        }

        joints = cand.get("joints") or {}
        for jname, (q_a, q_b) in joint_deltas.items():
            fr = (joints.get(jname) or {}).get("frames")
            if not fr or len(fr) != n:
                continue
            for i in range(n):
                w = float(env[i])
                if w < 1e-6:
                    continue
                dq = C.slerp([0.0, 0.0, 0.0, 1.0], q_a, w)
                if q_b is not None:
                    dq = _mul_quat(dq, C.slerp([0.0, 0.0, 0.0, 1.0], q_b, w))
                new_q = _mul_quat(fr[i][:4], dq)
                new_p = list(fr[i][4:7])
                if jname == "Torso":
                    new_p[1] = round(float(new_p[1]) + hip_bob * w, 5)
                fr[i] = new_q + [round(float(v), 5) for v in new_p]

        # Enforce floor clearance on soles without violating max_pos_drift
        wf_c = C.world_frames(cand, rig)
        sole_loc = np.array([0.0, -1.0, 0.0, 1.0], dtype=float)
        torso_fr = (joints.get("Torso") or {}).get("frames")
        if torso_fr and len(torso_fr) == n:
            for i, fr_w in enumerate(wf_c):
                low_y = min(float((fr_w["Left Leg"] @ sole_loc)[1]), float((fr_w["Right Leg"] @ sole_loc)[1]))
                if low_y < -3.005:
                    lift = min(-3.0 - low_y, max_pos_drift * 0.9)
                    torso_fr[i][5] = round(float(torso_fr[i][5]) + lift, 5)

        # Measure exact worst drift against base across every frame and joint
        max_d = 0.0
        max_p = 0.0
        for i in range(n):
            diff = _pose_diff(base, i, cand, i)
            max_d = max(max_d, diff["max_deg"])
            max_p = max(max_p, diff["max_pos"])

        # Measure seam preservation (frame 0 & last frame)
        seam_start = _pose_diff(base, 0, cand, 0)["max_deg"]
        seam_end = _pose_diff(base, n - 1, cand, n - 1)["max_deg"]

        vr = VR.validate_clip(cand, rig, root=root, category=category)
        bal = MC.clip_balance_report(cand, rig)
        prob_n = len(vr.get("problems") or [])

        within_drift = (max_d <= max_pose_drift_deg + 1e-4) and (max_p <= max_pos_drift + 1e-4)
        no_regression = prob_n <= base_prob_n
        bal_ok = bool(bal.get("balanced", True)) or (not bool(base_bal.get("balanced", True)))
        v_pass = within_drift and no_regression and bal_ok

        cand["source"] = {
            **(cand.get("source") or {}),
            "variant_of": base.get("name"),
            "variant_index": vi + 1,
            "seed": int(seed),
            "max_drift_deg": round(max_d, 3),
            "max_pos_drift": round(max_p, 4),
        }
        variants.append(cand)
        variant_reports.append({
            "variant_index": vi + 1,
            "name": cand["name"],
            "max_drift_deg": round(max_d, 3),
            "max_pos_drift": round(max_p, 4),
            "seam_start_deg": round(seam_start, 4),
            "seam_end_deg": round(seam_end, 4),
            "balanced": bool(bal.get("balanced", True)),
            "min_balance_margin_st": float(bal.get("min_margin_st", 0.0)),
            "baseline_problems": base_prob_n,
            "variant_problems": prob_n,
            "pass": v_pass,
        })

    all_pass = all(r["pass"] for r in variant_reports)
    return {
        "schema": 1,
        "status": "pass" if all_pass else "fail",
        "pass": all_pass,
        "source_clip": base.get("name"),
        "count": len(variants),
        "limits": {"max_pose_drift_deg": max_pose_drift_deg, "max_pos_drift": max_pos_drift},
        "reports": variant_reports,
        "variants": variants,
        "summary": (
            f"style_variants {base.get('name')}: {sum(1 for r in variant_reports if r['pass'])}/{len(variant_reports)} within drift & gates"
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

    def _positional(start_idx: int = 1) -> list[str]:
        out: list[str] = []
        i = start_idx
        while i < len(args):
            if args[i].startswith("--"):
                i += 2
            else:
                out.append(args[i])
                i += 1
        return out

    cmd = args[0]
    try:
        if cmd == "verify":
            clips_in = _positional(1)
            if not clips_in:
                raise ValueError("verify requires at least one clip path")
            guard_p = _opt("--guard")
            out_p = _opt("--out")
            name = _opt("--name") or "CombatMoveset"
            max_seam = float(_opt("--max-seam-deg", "15.0") or "15.0")
            max_stance = float(_opt("--max-stance-deg", "20.0") or "20.0")
            rep = verify_moveset(
                clips_in,
                guard_clip=guard_p,
                name=name,
                max_seam_deg=max_seam,
                max_stance_deg=max_stance,
                root=ROOT,
            )
            if out_p:
                abs_out = out_p if os.path.isabs(out_p) else os.path.join(ROOT, out_p)
                os.makedirs(os.path.dirname(abs_out), exist_ok=True)
                with open(abs_out, "w", encoding="utf-8", newline="\n") as fh:
                    json.dump(rep["combo_tree"], fh, indent=2)
                rep["out"] = abs_out
            print(json.dumps(rep))
            return 0 if rep["pass"] else 1

        if cmd == "reel":
            clips_in = _positional(1)
            if not clips_in:
                raise ValueError("reel requires at least one clip path")
            out_html = _opt("--out-html")
            out_json = _opt("--out-json")
            name = _opt("--name") or "CombatMoveset"
            max_seam = float(_opt("--max-seam-deg", "15.0") or "15.0")
            max_stance = float(_opt("--max-stance-deg", "20.0") or "20.0")
            rep = build_moveset_reel(
                clips_in,
                out_json=out_json,
                out_html=out_html,
                name=name,
                max_seam_deg=max_seam,
                max_stance_deg=max_stance,
                root=ROOT,
            )
            print(json.dumps(rep))
            return 0 if rep["pass"] else 1

        if cmd == "variants":
            clips_in = _positional(1)
            if not clips_in:
                raise ValueError("variants requires <clip.json>")
            count = int(_opt("--count", "3") or "3")
            seed = int(_opt("--seed", "42") or "42")
            max_deg = float(_opt("--max-drift-deg", "8.0") or "8.0")
            max_pos = float(_opt("--max-pos-drift", "0.10") or "0.10")
            out_dir = _opt("--out-dir")
            res = generate_style_variants(
                clips_in[0],
                count=count,
                seed=seed,
                max_pose_drift_deg=max_deg,
                max_pos_drift=max_pos,
                root=ROOT,
            )
            saved: list[str] = []
            if out_dir:
                abs_d = out_dir if os.path.isabs(out_dir) else os.path.join(ROOT, out_dir)
                os.makedirs(abs_d, exist_ok=True)
                for var_clip in res["variants"]:
                    p = os.path.join(abs_d, f"{var_clip['name']}.clip.json")
                    with open(p, "w", encoding="utf-8", newline="\n") as fh:
                        json.dump(var_clip, fh, indent=1)
                    saved.append(p)
            cli_out = {k: v for k, v in res.items() if k != "variants"}
            cli_out["saved"] = saved
            print(json.dumps(cli_out))
            return 0 if res["pass"] else 1

        raise ValueError(f"Unknown moveset_builder subcommand: {cmd}")
    except Exception as exc:
        print(json.dumps({"schema": 1, "status": "fail", "pass": False, "error": str(exc), "summary": f"moveset_builder {cmd} failed: {exc}"}))
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
