"""r6_mannequin_web.py — Self-contained interactive HTML5 3D/2.5D posable R6 mannequin editor.

Generates a standalone local HTML5 application (zero external CDN dependencies) where an
animator can:
  - Drag and rotate all 6 R6 parts (Torso/Root, Head, Right Arm, Left Arm, Right Leg, Left Leg)
  - Inspect a live COM-over-feet A-frame balance indicator matching ``motion_core.R6_PART_MASS``
  - Add, duplicate, delete, reorder, scrub, and preview key poses on a timeline
  - Export and import exact ``pose_author.py`` / ``ik_solver.py`` key-pose JSON

CLI:
    python kit/anim/r6_mannequin_web.py --out <path.html> [--from-clip <clip.json>]
        [--from-poses <poses.json>] [--name <MoveName>] [--fps 60] [--serve] [--port 8765]
"""

from __future__ import annotations

import copy
from functools import partial
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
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
import pose_author as PA  # noqa: E402
import rig_schema as RS  # noqa: E402


def default_key_poses() -> list[dict[str, Any]]:
    """Return a clean 4-key starter sequence compatible with ``pose_author.author_from_key_poses``."""
    return [
        {
            "f": 0,
            "ease": "bezier",
            "root": {"pos": [0.0, 0.0, 0.0], "turn": 0.0},
            "body": {"pos": [0.0, -0.1, 0.0], "lean": 6.0, "turn": -12.0, "tilt": 0.0},
            "head": {"look": [0.0, 0.0, 1.0], "tilt": 0.0},
            "right_arm": {"hand": [1.3, 2.3, 0.7]},
            "left_arm": {"hand": [-1.2, 2.4, 0.8]},
            "right_foot": {"at": [0.65, -0.25], "lift": 0.0, "turn": 10.0},
            "left_foot": {"at": [-0.6, 0.35], "lift": 0.0, "turn": -8.0},
        },
        {
            "f": 12,
            "ease": "cubic_in",
            "root": {"pos": [0.0, 0.0, 0.1], "turn": 0.0},
            "body": {"pos": [0.0, -0.25, -0.05], "lean": 10.0, "turn": -38.0, "tilt": -5.0},
            "head": {"look": [0.1, 0.0, 1.0], "tilt": 2.0},
            "right_arm": {"hand": [1.7, 3.3, -0.35]},
            "left_arm": {"hand": [-0.8, 2.6, 0.9]},
            "right_foot": {"at": [0.75, -0.4], "lift": 0.0, "turn": 15.0},
            "left_foot": {"at": [-0.65, 0.45], "lift": 0.0, "turn": -10.0},
        },
        {
            "f": 22,
            "ease": "cubic_out",
            "root": {"pos": [0.0, 0.0, 0.35], "turn": 0.0},
            "body": {"pos": [0.0, -0.3, 0.15], "lean": 16.0, "turn": 32.0, "tilt": 6.0},
            "head": {"look": [0.0, 0.0, 1.0], "tilt": -2.0},
            "right_arm": {"hand": [-0.6, 2.2, 1.55]},
            "left_arm": {"hand": [-1.4, 2.1, -0.2]},
            "right_foot": {"at": [0.65, 0.55], "lift": 0.0, "turn": 5.0},
            "left_foot": {"at": [-0.7, -0.3], "lift": 0.0, "turn": -12.0},
        },
        {
            "f": 38,
            "ease": "bezier",
            "root": {"pos": [0.0, 0.0, 0.0], "turn": 0.0},
            "body": {"pos": [0.0, -0.1, 0.0], "lean": 6.0, "turn": -12.0, "tilt": 0.0},
            "head": {"look": [0.0, 0.0, 1.0], "tilt": 0.0},
            "right_arm": {"hand": [1.3, 2.3, 0.7]},
            "left_arm": {"hand": [-1.2, 2.4, 0.8]},
            "right_foot": {"at": [0.65, -0.25], "lift": 0.0, "turn": 10.0},
            "left_foot": {"at": [-0.6, 0.35], "lift": 0.0, "turn": -8.0},
        },
    ]


def key_poses_from_clip(
    clip_or_path: str | dict[str, Any],
    *,
    max_keys: int = 8,
    root: str = ROOT,
) -> tuple[list[dict[str, Any]], int, str]:
    """Extract editable ``pose_author.py`` key poses from an existing R6 clip."""
    clip = C.load_clip(clip_or_path) if isinstance(clip_or_path, str) else clip_or_path
    rig = C.load_rig(clip.get("rig", "R6"), root=root)
    wf = C.world_frames(clip, rig)
    fps = int(round(MC.clip_fps(clip)))
    n = len(wf)
    if n < 2:
        return default_key_poses(), fps, str(clip.get("name") or "MannequinMove")

    # Select representative frames (start, end, events, plus uniform samples)
    picked: set[int] = {0, n - 1}
    times = np.asarray(clip.get("times") or [i / max(fps, 1) for i in range(n)], dtype=float)
    for ev in clip.get("events") or []:
        if isinstance(ev, dict) and isinstance(ev.get("t"), (int, float)):
            picked.add(int(np.argmin(np.abs(times - float(ev["t"])))))
    k_target = max(2, min(int(max_keys), n))
    for i in range(k_target):
        if len(picked) >= k_target:
            break
        picked.add(int(round(i * (n - 1) / max(k_target - 1, 1))))
    indices = sorted(picked)[:k_target]
    if indices[-1] != n - 1:
        indices[-1] = n - 1

    hand_loc = np.array([0.0, -1.0, 0.0, 1.0], dtype=float)
    sole_loc = np.array([0.0, -1.0, 0.0, 1.0], dtype=float)
    root_track = clip.get("root") if isinstance(clip.get("root"), list) and len(clip["root"]) == n else None

    keys: list[dict[str, Any]] = []
    for idx in indices:
        fr = wf[idx]
        t_mat = fr["Torso"]
        R_t = t_mat[:3, :3]
        fwd = R_t @ np.array([0.0, 0.0, -1.0])
        right = R_t @ np.array([1.0, 0.0, 0.0])
        turn = math.degrees(math.atan2(fwd[0], -fwd[2]))
        lean = math.degrees(math.asin(max(-1.0, min(1.0, -fwd[1]))))
        tilt = math.degrees(math.asin(max(-1.0, min(1.0, -right[1]))))

        torso_stage = RS.char_to_stage(t_mat[:3, 3], hrp_y=3.0)
        body_pos = [round(float(torso_stage[0]), 3), round(float(torso_stage[1] - 3.0), 3), round(float(torso_stage[2]), 3)]

        r_pos = [0.0, 0.0, 0.0]
        r_turn = 0.0
        if root_track is not None:
            rt = root_track[idx]
            rs = RS.char_to_stage(rt[4:7], hrp_y=0.0)
            r_pos = [round(float(rs[0]), 3), round(float(rs[1]), 3), round(float(rs[2]), 3)]
            r_fwd = C.quat_mat(rt[:4]) @ np.array([0.0, 0.0, -1.0])
            r_turn = round(math.degrees(math.atan2(r_fwd[0], -r_fwd[2])), 2)

        h_fwd = fr["Head"][:3, :3] @ np.array([0.0, 0.0, -1.0]) if "Head" in fr else np.array([0.0, 0.0, -1.0])
        h_stage = RS.char_to_stage(h_fwd, hrp_y=0.0)
        rh = RS.char_to_stage((fr["Right Arm"] @ hand_loc)[:3], hrp_y=3.0) if "Right Arm" in fr else np.array([1.5, 2.0, 0.0])
        lh = RS.char_to_stage((fr["Left Arm"] @ hand_loc)[:3], hrp_y=3.0) if "Left Arm" in fr else np.array([-1.5, 2.0, 0.0])
        rf = RS.char_to_stage((fr["Right Leg"] @ sole_loc)[:3], hrp_y=3.0) if "Right Leg" in fr else np.array([0.5, 0.0, 0.0])
        lf = RS.char_to_stage((fr["Left Leg"] @ sole_loc)[:3], hrp_y=3.0) if "Left Leg" in fr else np.array([-0.5, 0.0, 0.0])

        keys.append(
            {
                "f": int(idx),
                "ease": "bezier",
                "root": {"pos": r_pos, "turn": r_turn},
                "body": {"pos": body_pos, "lean": round(lean, 2), "turn": round(turn, 2), "tilt": round(tilt, 2)},
                "head": {"look": [round(float(h_stage[0]), 3), round(float(h_stage[1]), 3), round(float(h_stage[2]), 3)], "tilt": 0.0},
                "right_arm": {"hand": [round(float(rh[0]), 3), round(float(rh[1]), 3), round(float(rh[2]), 3)]},
                "left_arm": {"hand": [round(float(lh[0]), 3), round(float(lh[1]), 3), round(float(lh[2]), 3)]},
                "right_foot": {"at": [round(float(rf[0]), 3), round(float(rf[2]), 3)], "lift": round(max(0.0, float(rf[1])), 3), "turn": 0.0},
                "left_foot": {"at": [round(float(lf[0]), 3), round(float(lf[2]), 3)], "lift": round(max(0.0, float(lf[1])), 3), "turn": 0.0},
            }
        )
    return keys, fps, str(clip.get("name") or "MannequinMove")


def validate_key_pose_spec(
    spec_or_keys: dict[str, Any] | list[dict[str, Any]],
    *,
    test_solve: bool = False,
    root: str = ROOT,
) -> dict[str, Any]:
    """Validate exported/imported key-pose JSON for exact ``pose_author.py`` compatibility."""
    if isinstance(spec_or_keys, list):
        keys = spec_or_keys
        fps = 60
        name = "MannequinMove"
    elif isinstance(spec_or_keys, dict) and isinstance(spec_or_keys.get("keys"), list):
        keys = spec_or_keys["keys"]
        fps = int(spec_or_keys.get("fps", 60))
        name = str(spec_or_keys.get("name", "MannequinMove"))
    else:
        return {"valid": False, "errors": ["Spec must be a list of key poses or a dict containing 'keys'"]}

    errors: list[str] = []
    if len(keys) < 2:
        errors.append("Need at least 2 key poses")
    for idx, k in enumerate(keys):
        if not isinstance(k, dict):
            errors.append(f"Key {idx} is not an object")
            continue
        if "f" not in k and "t" not in k:
            errors.append(f"Key {idx} missing frame 'f' or time 't'")
        for part in ("body", "right_arm", "left_arm", "right_foot", "left_foot"):
            if part in k and not isinstance(k[part], (dict, str)):
                errors.append(f"Key {idx}.{part} has invalid type")

    solve_info: dict[str, Any] | None = None
    if not errors and test_solve:
        try:
            clip_out, info = PA.author_from_key_poses(
                copy.deepcopy(keys),
                name=name,
                fps=fps,
                clean=True,
                preserve_exact=True,
                use_traj_opt=False,
                root=root,
            )
            solve_info = {
                "frames": len(clip_out.get("times") or []),
                "duration_s": round(float(clip_out.get("duration") or 0.0), 4),
                "pass": bool(info.get("pass")),
                "after_balance": info.get("after_balance"),
            }
        except Exception as exc:
            errors.append(f"pose_author solve failed: {exc}")

    return {
        "valid": len(errors) == 0,
        "key_count": len(keys),
        "fps": fps,
        "name": name,
        "errors": errors,
        "solve": solve_info,
    }


def build_mannequin_html(
    initial_poses: list[dict[str, Any]] | None = None,
    *,
    title: str = "Parallax R6 Interactive Mannequin Editor",
    clip_name: str = "MannequinMove",
    fps: int = 60,
) -> str:
    """Build a 100% self-contained interactive HTML5 3D/2.5D R6 mannequin editor."""
    poses = copy.deepcopy(initial_poses) if initial_poses else default_key_poses()
    payload = {
        "schema": 1,
        "name": clip_name,
        "fps": int(fps),
        "legs": "ik",
        "masses": MC.R6_PART_MASS,
        "keys": poses,
    }
    init_json = json.dumps(payload, separators=(",", ":")).replace("</", "<\\/")

    return f"""<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="utf-8" />
<meta name="viewport" content="width=device-width, initial-scale=1" />
<title>{title}</title>
<style>
  :root {{
    --bg: #0f131a;
    --panel: #171d27;
    --panel2: #1e2634;
    --border: #2c374b;
    --text: #e6edf7;
    --muted: #8ea0bc;
    --accent: #4da3ff;
    --ok: #38d39f;
    --warn: #f6b73c;
    --bad: #ff5c6c;
  }}
  * {{ box-sizing: border-box; }}
  body {{
    margin: 0;
    font-family: -apple-system, BlinkMacSystemFont, "Segoe UI", Roboto, sans-serif;
    background: var(--bg);
    color: var(--text);
    display: grid;
    grid-template-columns: 1fr 360px;
    grid-template-rows: 48px 1fr 195px;
    height: 100vh;
    overflow: hidden;
  }}
  header {{
    grid-column: 1 / 3;
    display: flex;
    align-items: center;
    justify-content: space-between;
    padding: 0 14px;
    background: var(--panel);
    border-bottom: 1px solid var(--border);
  }}
  header h1 {{
    font-size: 15px;
    margin: 0;
    letter-spacing: 0.3px;
  }}
  .toolbar {{
    display: flex;
    gap: 8px;
    align-items: center;
  }}
  button, select, input[type="text"], input[type="number"] {{
    background: var(--panel2);
    color: var(--text);
    border: 1px solid var(--border);
    border-radius: 5px;
    padding: 5px 9px;
    font-size: 12px;
  }}
  button {{ cursor: pointer; }}
  button:hover {{ border-color: var(--accent); }}
  button.primary {{ background: #1e4b86; border-color: var(--accent); }}
  button.danger {{ background: #5a1f29; border-color: var(--bad); }}
  #viewport-wrap {{
    position: relative;
    background: radial-gradient(circle at 50% 35%, #1c2433 0%, #0d1117 100%);
    overflow: hidden;
  }}
  #stage {{ width: 100%; height: 100%; display: block; cursor: grab; }}
  #stage:active {{ cursor: grabbing; }}
  .hud {{
    position: absolute;
    top: 10px;
    left: 10px;
    display: flex;
    flex-direction: column;
    gap: 6px;
    pointer-events: none;
  }}
  .pill {{
    background: rgba(18, 24, 34, 0.88);
    border: 1px solid var(--border);
    padding: 5px 10px;
    border-radius: 6px;
    font-size: 12px;
    backdrop-filter: blur(4px);
  }}
  .pill strong {{ color: var(--accent); }}
  .bal-ok {{ border-color: var(--ok); color: var(--ok); }}
  .bal-warn {{ border-color: var(--warn); color: var(--warn); }}
  .bal-bad {{ border-color: var(--bad); color: var(--bad); }}
  .cam-bar {{
    position: absolute;
    bottom: 10px;
    left: 10px;
    display: flex;
    gap: 6px;
  }}
  aside {{
    background: var(--panel);
    border-left: 1px solid var(--border);
    overflow-y: auto;
    padding: 12px;
    display: flex;
    flex-direction: column;
    gap: 10px;
  }}
  .section {{
    background: var(--panel2);
    border: 1px solid var(--border);
    border-radius: 7px;
    padding: 10px;
  }}
  .section h2 {{
    font-size: 12px;
    text-transform: uppercase;
    color: var(--muted);
    margin: 0 0 8px 0;
    letter-spacing: 0.6px;
  }}
  .part-grid {{
    display: grid;
    grid-template-columns: 1fr 1fr;
    gap: 5px;
  }}
  .part-btn.active {{
    background: #1f4c84;
    border-color: var(--accent);
    font-weight: 600;
  }}
  .row {{
    display: grid;
    grid-template-columns: 82px 1fr 54px;
    align-items: center;
    gap: 6px;
    margin-bottom: 6px;
    font-size: 12px;
  }}
  .row input[type="range"] {{ width: 100%; }}
  .row span.val {{ text-align: right; font-variant-numeric: tabular-nums; color: var(--muted); }}
  #timeline-panel {{
    grid-column: 1 / 3;
    background: var(--panel);
    border-top: 1px solid var(--border);
    padding: 10px 14px;
    display: flex;
    flex-direction: column;
    gap: 8px;
  }}
  .tl-controls {{
    display: flex;
    align-items: center;
    gap: 8px;
    flex-wrap: wrap;
  }}
  .key-strip {{
    display: flex;
    gap: 8px;
    overflow-x: auto;
    padding: 4px 0;
  }}
  .key-card {{
    min-width: 148px;
    background: var(--panel2);
    border: 1px solid var(--border);
    border-radius: 6px;
    padding: 7px 9px;
    font-size: 12px;
    cursor: pointer;
    flex-shrink: 0;
  }}
  .key-card.active {{
    border-color: var(--accent);
    box-shadow: 0 0 0 1px var(--accent) inset;
  }}
  .key-card .kc-top {{
    display: flex;
    justify-content: space-between;
    font-weight: 600;
    margin-bottom: 4px;
  }}
  .key-card .kc-btns {{
    display: flex;
    gap: 4px;
    margin-top: 5px;
  }}
  .key-card .kc-btns button {{
    padding: 2px 6px;
    font-size: 11px;
  }}
  dialog {{
    background: var(--panel);
    color: var(--text);
    border: 1px solid var(--border);
    border-radius: 8px;
    width: min(760px, 92vw);
    padding: 14px;
  }}
  dialog::backdrop {{ background: rgba(0,0,0,0.65); }}
  textarea {{
    width: 100%;
    height: 320px;
    background: #0b0f16;
    color: #cde3ff;
    border: 1px solid var(--border);
    border-radius: 6px;
    font-family: ui-monospace, SFMono-Regular, Consolas, monospace;
    font-size: 12px;
    padding: 8px;
  }}
</style>
</head>
<body>
<header>
  <h1>Parallax R6 Mannequin Editor &mdash; Pose-First Authoring</h1>
  <div class="toolbar">
    <label style="font-size:12px;color:var(--muted)">Clip:</label>
    <input id="clipName" type="text" style="width:150px" />
    <label style="font-size:12px;color:var(--muted)">FPS:</label>
    <input id="clipFps" type="number" min="15" max="120" style="width:62px" />
    <button id="btnExport" class="primary">Export pose_author JSON</button>
    <button id="btnImport">Import JSON</button>
    <button id="btnDownload">Download .pose.json</button>
  </div>
</header>

<div id="viewport-wrap">
  <canvas id="stage"></canvas>
  <div class="hud">
    <div class="pill" id="hudPart">Selected: <strong>Torso</strong> &middot; Drag canvas to manipulate (Shift+Drag orbits)</div>
    <div class="pill bal-ok" id="hudBalance">COM A-Frame Balance: <strong>+0.42 st (BALANCED)</strong></div>
  </div>
  <div class="cam-bar">
    <button data-cam="game">Game Cam</button>
    <button data-cam="threeq">3/4 View</button>
    <button data-cam="side">Side</button>
    <button data-cam="front">Front</button>
    <button data-cam="top">Top</button>
  </div>
</div>

<aside>
  <div class="section">
    <h2>R6 Parts (Click Viewport or Select)</h2>
    <div class="part-grid" id="partButtons">
      <button class="part-btn active" data-part="Torso">Torso / Root</button>
      <button class="part-btn" data-part="Head">Head</button>
      <button class="part-btn" data-part="Right Arm">Right Arm</button>
      <button class="part-btn" data-part="Left Arm">Left Arm</button>
      <button class="part-btn" data-part="Right Leg">Right Leg / Foot</button>
      <button class="part-btn" data-part="Left Leg">Left Leg / Foot</button>
    </div>
  </div>

  <div class="section">
    <h2 id="inspectorTitle">Torso / Root Controls</h2>
    <div id="controlsHost"></div>
  </div>

  <div class="section">
    <h2>Key Pose Properties</h2>
    <div class="row">
      <span>Frame (f)</span>
      <input id="keyFrameInput" type="number" min="0" max="600" />
      <span class="val" id="keyTimeSec">0.00s</span>
    </div>
    <div class="row">
      <span>Ease</span>
      <select id="keyEaseSelect">
        <option value="bezier">bezier</option>
        <option value="linear">linear</option>
        <option value="cubic_in">cubic_in</option>
        <option value="cubic_out">cubic_out</option>
        <option value="cubic_inout">cubic_inout</option>
        <option value="quad_in">quad_in</option>
        <option value="quad_out">quad_out</option>
      </select>
      <span class="val"></span>
    </div>
  </div>
</aside>

<section id="timeline-panel">
  <div class="tl-controls">
    <button id="btnPlay" class="primary">Play</button>
    <input id="scrubSlider" type="range" min="0" max="40" step="0.1" value="0" style="width:260px" />
    <span id="scrubLabel" style="font-size:12px;color:var(--muted);min-width:95px">f=0.0 (0.00s)</span>
    <button id="btnAddKey">+ Add Key Pose</button>
    <button id="btnDupKey">Duplicate Key</button>
    <button id="btnResetPose">Reset Rest Pose</button>
    <button id="btnDelKey" class="danger">Delete Key</button>
  </div>
  <div class="key-strip" id="keyStrip"></div>
</section>

<dialog id="ioDialog">
  <h3 id="ioTitle" style="margin:0 0 8px 0">pose_author.py Key-Pose JSON</h3>
  <textarea id="ioText"></textarea>
  <div style="display:flex;justify-content:flex-end;gap:8px;margin-top:10px">
    <button id="btnCopyJson">Copy</button>
    <button id="btnApplyJson" class="primary">Apply Import</button>
    <button id="btnCloseDlg">Close</button>
  </div>
</dialog>

<script>
const INIT_SPEC = {init_json};
const MASS = INIT_SPEC.masses || {{"Torso":4.0,"Head":1.0,"Right Arm":1.2,"Left Arm":1.2,"Right Leg":1.6,"Left Leg":1.6}};
const PART_COLORS = {{
  "Torso": "#4b83d6",
  "Head": "#f2c14e",
  "Right Arm": "#e87a5d",
  "Left Arm": "#59c3c3",
  "Right Leg": "#6e9e6e",
  "Left Leg": "#8c7ae6"
}};

let state = {{
  name: INIT_SPEC.name || "MannequinMove",
  fps: INIT_SPEC.fps || 60,
  keys: JSON.parse(JSON.stringify(INIT_SPEC.keys || [])),
  selectedKey: 0,
  selectedPart: "Torso",
  playing: false,
  playFrame: 0,
  camYaw: -32,
  camPitch: 18,
  camDist: 11.5,
  camTarget: [0, 2.5, 0]
}};

function clamp(v, lo, hi) {{ return Math.max(lo, Math.min(hi, v)); }}
function rad(d) {{ return d * Math.PI / 180; }}
function add3(a, b) {{ return [a[0]+b[0], a[1]+b[1], a[2]+b[2]]; }}
function sub3(a, b) {{ return [a[0]-b[0], a[1]-b[1], a[2]-b[2]]; }}
function scale3(a, s) {{ return [a[0]*s, a[1]*s, a[2]*s]; }}
function dot3(a, b) {{ return a[0]*b[0] + a[1]*b[1] + a[2]*b[2]; }}
function cross3(a, b) {{ return [a[1]*b[2]-a[2]*b[1], a[2]*b[0]-a[0]*b[2], a[0]*b[1]-a[1]*b[0]]; }}
function norm3(a) {{ return Math.hypot(a[0], a[1], a[2]); }}
function unit3(a) {{ const n = norm3(a); return n > 1e-6 ? [a[0]/n, a[1]/n, a[2]/n] : [0,0,1]; }}

function rotX(v, deg) {{
  const c = Math.cos(rad(deg)), s = Math.sin(rad(deg));
  return [v[0], v[1]*c - v[2]*s, v[1]*s + v[2]*c];
}}
function rotY(v, deg) {{
  const c = Math.cos(rad(deg)), s = Math.sin(rad(deg));
  return [v[0]*c + v[2]*s, v[1], -v[0]*s + v[2]*c];
}}
function rotZ(v, deg) {{
  const c = Math.cos(rad(deg)), s = Math.sin(rad(deg));
  return [v[0]*c - v[1]*s, v[0]*s + v[1]*c, v[2]];
}}

function evalEase(name, u) {{
  const t = clamp(u, 0, 1);
  if (name === "linear") return t;
  if (name === "quad_in") return t*t;
  if (name === "quad_out") return 1 - (1-t)*(1-t);
  if (name === "cubic_in") return t*t*t;
  if (name === "cubic_out") return 1 - Math.pow(1-t, 3);
  if (name === "cubic_inout") return t < 0.5 ? 4*t*t*t : 1 - Math.pow(-2*t+2, 3)/2;
  return t*t*(3 - 2*t);
}}

function normalizeKey(k) {{
  return {{
    f: Number(k.f ?? 0),
    ease: String(k.ease || "bezier"),
    root: {{ pos: [...(k.root?.pos || [0,0,0])], turn: Number(k.root?.turn ?? 0) }},
    body: {{ pos: [...(k.body?.pos || [0,0,0])], lean: Number(k.body?.lean ?? 0), turn: Number(k.body?.turn ?? 0), tilt: Number(k.body?.tilt ?? 0) }},
    head: {{ look: [...(k.head?.look || [0,0,1])], tilt: Number(k.head?.tilt ?? 0) }},
    right_arm: {{ hand: [...(k.right_arm?.hand || [1.5, 2.0, 0.2])] }},
    left_arm: {{ hand: [...(k.left_arm?.hand || [-1.5, 2.0, 0.2])] }},
    right_foot: {{ at: [...(k.right_foot?.at || [0.5, 0.0])], lift: Number(k.right_foot?.lift ?? 0), turn: Number(k.right_foot?.turn ?? 0) }},
    left_foot: {{ at: [...(k.left_foot?.at || [-0.5, 0.0])], lift: Number(k.left_foot?.lift ?? 0), turn: Number(k.left_foot?.turn ?? 0) }}
  }};
}}
state.keys = state.keys.map(normalizeKey);

function lerpArr(a, b, u) {{ return a.map((v, i) => v*(1-u) + b[i]*u); }}
function interpPose(a, b, u) {{
  return {{
    f: a.f*(1-u) + b.f*u,
    ease: a.ease,
    root: {{ pos: lerpArr(a.root.pos, b.root.pos, u), turn: a.root.turn*(1-u)+b.root.turn*u }},
    body: {{
      pos: lerpArr(a.body.pos, b.body.pos, u),
      lean: a.body.lean*(1-u)+b.body.lean*u,
      turn: a.body.turn*(1-u)+b.body.turn*u,
      tilt: a.body.tilt*(1-u)+b.body.tilt*u
    }},
    head: {{ look: lerpArr(a.head.look, b.head.look, u), tilt: a.head.tilt*(1-u)+b.head.tilt*u }},
    right_arm: {{ hand: lerpArr(a.right_arm.hand, b.right_arm.hand, u) }},
    left_arm: {{ hand: lerpArr(a.left_arm.hand, b.left_arm.hand, u) }},
    right_foot: {{ at: lerpArr(a.right_foot.at, b.right_foot.at, u), lift: a.right_foot.lift*(1-u)+b.right_foot.lift*u, turn: a.right_foot.turn*(1-u)+b.right_foot.turn*u }},
    left_foot: {{ at: lerpArr(a.left_foot.at, b.left_foot.at, u), lift: a.left_foot.lift*(1-u)+b.left_foot.lift*u, turn: a.left_foot.turn*(1-u)+b.left_foot.turn*u }}
  }};
}}

function samplePoseAt(frame) {{
  const sorted = [...state.keys].sort((a,b) => a.f - b.f);
  if (!sorted.length) return normalizeKey({{}});
  if (frame <= sorted[0].f) return sorted[0];
  if (frame >= sorted[sorted.length-1].f) return sorted[sorted.length-1];
  for (let i = 0; i < sorted.length - 1; i++) {{
    const a = sorted[i], b = sorted[i+1];
    if (frame >= a.f && frame <= b.f) {{
      const u = evalEase(a.ease, (frame - a.f) / Math.max(b.f - a.f, 1e-6));
      return interpPose(a, b, u);
    }}
  }}
  return sorted[sorted.length-1];
}}

function bodyToStage(v, pose) {{
  // Apply torso tilt (Z), lean (X), turn (Y), then root turn + pos
  let p = rotZ(v, pose.body.tilt);
  p = rotX(p, pose.body.lean);
  p = rotY(p, pose.body.turn);
  p = add3(p, [pose.body.pos[0], 3.0 + pose.body.pos[1], pose.body.pos[2]]);
  p = rotY(p, pose.root.turn);
  p = add3(p, pose.root.pos);
  return p;
}}

function rootToStage(v, pose) {{
  return add3(rotY(v, pose.root.turn), pose.root.pos);
}}

function evaluateRig(pose) {{
  const torsoCenter = bodyToStage([0, 0, 0], pose);
  const headCenter = bodyToStage([0, 1.5, 0], pose);
  const rShoulder = bodyToStage([1.25, 0.6, 0], pose);
  const lShoulder = bodyToStage([-1.25, 0.6, 0], pose);
  const rHip = bodyToStage([0.5, -1.0, 0], pose);
  const lHip = bodyToStage([-0.5, -1.0, 0], pose);

  const rHand = rootToStage(pose.right_arm.hand, pose);
  const lHand = rootToStage(pose.left_arm.hand, pose);
  const rFoot = rootToStage([pose.right_foot.at[0], pose.right_foot.lift, pose.right_foot.at[1]], pose);
  const lFoot = rootToStage([pose.left_foot.at[0], pose.left_foot.lift, pose.left_foot.at[1]], pose);

  const rArmMid = scale3(add3(rShoulder, rHand), 0.5);
  const lArmMid = scale3(add3(lShoulder, lHand), 0.5);
  const rLegMid = scale3(add3(rHip, rFoot), 0.5);
  const lLegMid = scale3(add3(lHip, lFoot), 0.5);

  const centers = {{
    "Torso": torsoCenter,
    "Head": headCenter,
    "Right Arm": rArmMid,
    "Left Arm": lArmMid,
    "Right Leg": rLegMid,
    "Left Leg": lLegMid
  }};

  // Weighted COM matching motion_core.R6_PART_MASS
  let com = [0, 0, 0], totM = 0;
  for (const [part, c] of Object.entries(centers)) {{
    const m = MASS[part] || 1.0;
    com = add3(com, scale3(c, m));
    totM += m;
  }}
  com = scale3(com, 1.0 / Math.max(totM, 1e-6));

  // Support polygon from planted feet (lift <= 0.35 st, matching motion_core.frame_balance_margin)
  const planted = [];
  if (rFoot[1] <= 0.35) planted.push([rFoot[0], rFoot[2]]);
  if (lFoot[1] <= 0.35) planted.push([lFoot[0], lFoot[2]]);
  let balance = {{ airborne: planted.length === 0, margin: 0, poly: null }};
  if (planted.length > 0) {{
    const xs = planted.map(p => p[0]), zs = planted.map(p => p[1]);
    const pad = 0.50;
    const xLo = Math.min(...xs) - pad, xHi = Math.max(...xs) + pad;
    const zLo = Math.min(...zs) - pad, zHi = Math.max(...zs) + pad;
    const mx = Math.min(com[0] - xLo, xHi - com[0]);
    const mz = Math.min(com[2] - zLo, zHi - com[2]);
    balance = {{ airborne: false, margin: Math.min(mx, mz), poly: {{ xLo, xHi, zLo, zHi }} }};
  }}

  return {{
    pose, centers, com, balance,
    joints: {{ rShoulder, lShoulder, rHip, lHip, rHand, lHand, rFoot, lFoot }}
  }};
}}

// Perspective 3D -> 2D projection
const canvas = document.getElementById("stage");
const ctx = canvas.getContext("2d");
let projectedParts = [];

function getCameraBasis() {{
  const cy = rad(state.camYaw), cp = rad(state.camPitch);
  const camPos = [
    state.camTarget[0] + state.camDist * Math.cos(cp) * Math.sin(cy),
    state.camTarget[1] + state.camDist * Math.sin(cp),
    state.camTarget[2] + state.camDist * Math.cos(cp) * Math.cos(cy)
  ];
  const fwd = unit3(sub3(state.camTarget, camPos));
  const right = unit3(cross3(fwd, [0, 1, 0]));
  const up = cross3(right, fwd);
  return {{ camPos, fwd, right, up }};
}}

function project(pt, basis) {{
  const rel = sub3(pt, basis.camPos);
  const depth = dot3(rel, basis.fwd);
  if (depth <= 0.2) return null;
  const f = (Math.min(canvas.width, canvas.height) * 0.92);
  const sx = canvas.width * 0.5 + (dot3(rel, basis.right) / depth) * f;
  const sy = canvas.height * 0.5 - (dot3(rel, basis.up) / depth) * f;
  return {{ x: sx, y: sy, depth }};
}}

function drawLine3D(a, b, basis, color, width=2, dash=[]) {{
  const pa = project(a, basis), pb = project(b, basis);
  if (!pa || !pb) return;
  ctx.save();
  ctx.strokeStyle = color;
  ctx.lineWidth = width;
  ctx.setLineDash(dash);
  ctx.beginPath();
  ctx.moveTo(pa.x, pa.y);
  ctx.lineTo(pb.x, pb.y);
  ctx.stroke();
  ctx.restore();
}}

function drawBoxBlock(center, size, basis, color, selected, partName, rotFn) {{
  const [hx, hy, hz] = [size[0]/2, size[1]/2, size[2]/2];
  const corners = [
    [-hx,-hy,-hz],[hx,-hy,-hz],[hx,hy,-hz],[-hx,hy,-hz],
    [-hx,-hy,hz],[hx,-hy,hz],[hx,hy,hz],[-hx,hy,hz]
  ].map(c => add3(center, rotFn ? rotFn(c) : c));
  const proj = corners.map(c => project(c, basis));
  if (proj.some(p => !p)) return;
  const faces = [
    [0,1,2,3],[4,5,6,7],[0,1,5,4],[2,3,7,6],[1,2,6,5],[0,3,7,4]
  ];
  const avgDepth = proj.reduce((s,p) => s + p.depth, 0) / proj.length;
  projectedParts.push({{ partName, center: project(center, basis), depth: avgDepth }});
  faces.sort((fa, fb) => {{
    const da = fa.reduce((s,i)=>s+proj[i].depth,0)/4;
    const db = fb.reduce((s,i)=>s+proj[i].depth,0)/4;
    return db - da;
  }});
  for (const f of faces) {{
    ctx.beginPath();
    ctx.moveTo(proj[f[0]].x, proj[f[0]].y);
    for (let i=1;i<4;i++) ctx.lineTo(proj[f[i]].x, proj[f[i]].y);
    ctx.closePath();
    ctx.fillStyle = color;
    ctx.globalAlpha = selected ? 0.92 : 0.72;
    ctx.fill();
    ctx.globalAlpha = 1.0;
    ctx.strokeStyle = selected ? "#ffffff" : "#101622";
    ctx.lineWidth = selected ? 2.2 : 1.1;
    ctx.stroke();
  }}
}}

function drawLimbCapsule(a, b, thickness, basis, color, selected, partName) {{
  const pa = project(a, basis), pb = project(b, basis);
  if (!pa || !pb) return;
  const mid = project(scale3(add3(a,b), 0.5), basis);
  projectedParts.push({{ partName, center: mid, depth: mid.depth }});
  const w = Math.max(8, (thickness / mid.depth) * Math.min(canvas.width, canvas.height) * 0.85);
  ctx.save();
  ctx.lineCap = "round";
  ctx.strokeStyle = selected ? "#ffffff" : "#101622";
  ctx.lineWidth = w + (selected ? 5 : 2);
  ctx.beginPath(); ctx.moveTo(pa.x, pa.y); ctx.lineTo(pb.x, pb.y); ctx.stroke();
  ctx.strokeStyle = color;
  ctx.lineWidth = w;
  ctx.beginPath(); ctx.moveTo(pa.x, pa.y); ctx.lineTo(pb.x, pb.y); ctx.stroke();
  ctx.restore();
}}

function render() {{
  const rect = canvas.parentElement.getBoundingClientRect();
  if (canvas.width !== Math.floor(rect.width) || canvas.height !== Math.floor(rect.height)) {{
    canvas.width = Math.floor(rect.width);
    canvas.height = Math.floor(rect.height);
  }}
  ctx.clearRect(0, 0, canvas.width, canvas.height);
  const basis = getCameraBasis();
  projectedParts = [];

  // Floor grid (stage y = 0)
  for (let g = -5; g <= 5; g++) {{
    drawLine3D([g, 0, -5], [g, 0, 5], basis, g === 0 ? "#365072" : "#222c3c", g === 0 ? 1.5 : 1);
    drawLine3D([-5, 0, g], [5, 0, g], basis, g === 0 ? "#365072" : "#222c3c", g === 0 ? 1.5 : 1);
  }}
  // Forward arrow (+Z)
  drawLine3D([0, 0.02, 0], [0, 0.02, 2.2], basis, "#4da3ff", 2.5);

  const curPose = state.playing ? samplePoseAt(state.playFrame) : state.keys[state.selectedKey];
  const rig = evaluateRig(curPose);

  // COM-over-feet A-frame balance indicator
  const bal = rig.balance;
  const balColor = bal.airborne ? "#4da3ff" : (bal.margin >= 0 ? "#38d39f" : (bal.margin >= -0.30 ? "#f6b73c" : "#ff5c6c"));
  if (bal.poly) {{
    const p = bal.poly;
    const corners = [[p.xLo,0.03,p.zLo],[p.xHi,0.03,p.zLo],[p.xHi,0.03,p.zHi],[p.xLo,0.03,p.zHi]].map(c => project(c, basis));
    if (corners.every(Boolean)) {{
      ctx.save();
      ctx.beginPath();
      ctx.moveTo(corners[0].x, corners[0].y);
      for (let i=1;i<4;i++) ctx.lineTo(corners[i].x, corners[i].y);
      ctx.closePath();
      ctx.fillStyle = balColor;
      ctx.globalAlpha = 0.16;
      ctx.fill();
      ctx.globalAlpha = 0.85;
      ctx.strokeStyle = balColor;
      ctx.lineWidth = 1.8;
      ctx.stroke();
      ctx.restore();
    }}
  }}
  // A-frame struts from COM to both feet + vertical plumb line
  drawLine3D(rig.com, rig.joints.rFoot, basis, balColor, 1.8, [5,4]);
  drawLine3D(rig.com, rig.joints.lFoot, basis, balColor, 1.8, [5,4]);
  const comGround = [rig.com[0], 0.04, rig.com[2]];
  drawLine3D(rig.com, comGround, basis, balColor, 2.2, [3,3]);

  // Draw R6 mannequin sorted back-to-front
  const drawItems = [
    {{ name: "Left Leg", depth: project(rig.centers["Left Leg"], basis)?.depth ?? 99, fn: () => drawLimbCapsule(rig.joints.lHip, rig.joints.lFoot, 0.85, basis, PART_COLORS["Left Leg"], state.selectedPart==="Left Leg", "Left Leg") }},
    {{ name: "Right Leg", depth: project(rig.centers["Right Leg"], basis)?.depth ?? 99, fn: () => drawLimbCapsule(rig.joints.rHip, rig.joints.rFoot, 0.85, basis, PART_COLORS["Right Leg"], state.selectedPart==="Right Leg", "Right Leg") }},
    {{ name: "Torso", depth: project(rig.centers["Torso"], basis)?.depth ?? 99, fn: () => drawBoxBlock(rig.centers["Torso"], [2.0, 2.0, 1.0], basis, PART_COLORS["Torso"], state.selectedPart==="Torso", "Torso", v => rotY(rotX(rotZ(v, curPose.body.tilt), curPose.body.lean), curPose.body.turn + curPose.root.turn)) }},
    {{ name: "Head", depth: project(rig.centers["Head"], basis)?.depth ?? 99, fn: () => drawBoxBlock(rig.centers["Head"], [1.15, 1.15, 1.15], basis, PART_COLORS["Head"], state.selectedPart==="Head", "Head", v => rotY(v, curPose.body.turn + curPose.root.turn)) }},
    {{ name: "Left Arm", depth: project(rig.centers["Left Arm"], basis)?.depth ?? 99, fn: () => drawLimbCapsule(rig.joints.lShoulder, rig.joints.lHand, 0.80, basis, PART_COLORS["Left Arm"], state.selectedPart==="Left Arm", "Left Arm") }},
    {{ name: "Right Arm", depth: project(rig.centers["Right Arm"], basis)?.depth ?? 99, fn: () => drawLimbCapsule(rig.joints.rShoulder, rig.joints.rHand, 0.80, basis, PART_COLORS["Right Arm"], state.selectedPart==="Right Arm", "Right Arm") }}
  ];
  drawItems.sort((a,b) => b.depth - a.depth);
  drawItems.forEach(item => item.fn());

  // COM dot + floor projection marker
  for (const pt of [rig.com, comGround]) {{
    const pr = project(pt, basis);
    if (pr) {{
      ctx.beginPath();
      ctx.arc(pr.x, pr.y, 6, 0, Math.PI*2);
      ctx.fillStyle = balColor;
      ctx.fill();
      ctx.strokeStyle = "#0b0f16";
      ctx.lineWidth = 2;
      ctx.stroke();
    }}
  }}

  // Update HUD
  const hudBal = document.getElementById("hudBalance");
  hudBal.className = "pill " + (bal.airborne ? "bal-ok" : (bal.margin >= 0 ? "bal-ok" : (bal.margin >= -0.30 ? "bal-warn" : "bal-bad")));
  hudBal.innerHTML = bal.airborne
    ? `COM A-Frame Balance: <strong>AIRBORNE</strong> (COM [${{rig.com[0].toFixed(2)}}, ${{rig.com[2].toFixed(2)}}])`
    : `COM A-Frame Balance: <strong>${{bal.margin >= 0 ? "+" : ""}}${{bal.margin.toFixed(2)}} st (${{bal.margin >= -0.30 ? "BALANCED" : "OFF-BALANCE"}})</strong>`;
  document.getElementById("hudPart").innerHTML = `Selected: <strong>${{state.selectedPart}}</strong> &middot; Drag canvas to pose (Shift+Drag orbits)`;
}}

// Inspector slider builder
function buildControls() {{
  const host = document.getElementById("controlsHost");
  host.innerHTML = "";
  const k = state.keys[state.selectedKey];
  if (!k) return;
  document.getElementById("inspectorTitle").textContent = `${{state.selectedPart}} Controls`;

  function addSlider(label, value, min, max, step, onChange) {{
    const row = document.createElement("div");
    row.className = "row";
    const span = document.createElement("span");
    span.textContent = label;
    const inp = document.createElement("input");
    inp.type = "range"; inp.min = min; inp.max = max; inp.step = step; inp.value = value;
    const val = document.createElement("span");
    val.className = "val";
    val.textContent = Number(value).toFixed(step >= 1 ? 0 : 2);
    inp.addEventListener("input", () => {{
      const v = Number(inp.value);
      val.textContent = v.toFixed(step >= 1 ? 0 : 2);
      onChange(v);
      render();
    }});
    row.append(span, inp, val);
    host.appendChild(row);
  }}

  if (state.selectedPart === "Torso") {{
    addSlider("Body X", k.body.pos[0], -2, 2, 0.05, v => k.body.pos[0] = v);
    addSlider("Body Y", k.body.pos[1], -1.5, 2.0, 0.05, v => k.body.pos[1] = v);
    addSlider("Body Z", k.body.pos[2], -2, 2, 0.05, v => k.body.pos[2] = v);
    addSlider("Turn", k.body.turn, -120, 120, 1, v => k.body.turn = v);
    addSlider("Lean", k.body.lean, -60, 60, 1, v => k.body.lean = v);
    addSlider("Tilt", k.body.tilt, -45, 45, 1, v => k.body.tilt = v);
    addSlider("Root Z", k.root.pos[2], -4, 6, 0.05, v => k.root.pos[2] = v);
    addSlider("Root Turn", k.root.turn, -180, 180, 1, v => k.root.turn = v);
  }} else if (state.selectedPart === "Head") {{
    addSlider("Look X", k.head.look[0], -1, 1, 0.05, v => k.head.look[0] = v);
    addSlider("Look Y", k.head.look[1], -1, 1, 0.05, v => k.head.look[1] = v);
    addSlider("Look Z", k.head.look[2], -1, 1, 0.05, v => k.head.look[2] = v);
    addSlider("Tilt", k.head.tilt, -45, 45, 1, v => k.head.tilt = v);
  }} else if (state.selectedPart === "Right Arm") {{
    addSlider("Hand X", k.right_arm.hand[0], -2.5, 3.0, 0.05, v => k.right_arm.hand[0] = v);
    addSlider("Hand Y", k.right_arm.hand[1], 0.3, 5.5, 0.05, v => k.right_arm.hand[1] = v);
    addSlider("Hand Z", k.right_arm.hand[2], -2.5, 3.0, 0.05, v => k.right_arm.hand[2] = v);
  }} else if (state.selectedPart === "Left Arm") {{
    addSlider("Hand X", k.left_arm.hand[0], -3.0, 2.5, 0.05, v => k.left_arm.hand[0] = v);
    addSlider("Hand Y", k.left_arm.hand[1], 0.3, 5.5, 0.05, v => k.left_arm.hand[1] = v);
    addSlider("Hand Z", k.left_arm.hand[2], -2.5, 3.0, 0.05, v => k.left_arm.hand[2] = v);
  }} else if (state.selectedPart === "Right Leg") {{
    addSlider("Foot X", k.right_foot.at[0], -1.5, 2.5, 0.05, v => k.right_foot.at[0] = v);
    addSlider("Foot Z", k.right_foot.at[1], -2.5, 2.5, 0.05, v => k.right_foot.at[1] = v);
    addSlider("Lift", k.right_foot.lift, 0, 3.0, 0.05, v => k.right_foot.lift = v);
    addSlider("Turn", k.right_foot.turn, -60, 60, 1, v => k.right_foot.turn = v);
  }} else if (state.selectedPart === "Left Leg") {{
    addSlider("Foot X", k.left_foot.at[0], -2.5, 1.5, 0.05, v => k.left_foot.at[0] = v);
    addSlider("Foot Z", k.left_foot.at[1], -2.5, 2.5, 0.05, v => k.left_foot.at[1] = v);
    addSlider("Lift", k.left_foot.lift, 0, 3.0, 0.05, v => k.left_foot.lift = v);
    addSlider("Turn", k.left_foot.turn, -60, 60, 1, v => k.left_foot.turn = v);
  }}
  document.getElementById("keyFrameInput").value = k.f;
  document.getElementById("keyTimeSec").textContent = (k.f / Math.max(state.fps, 1)).toFixed(2) + "s";
  document.getElementById("keyEaseSelect").value = k.ease || "bezier";
}}

function renderTimeline() {{
  const strip = document.getElementById("keyStrip");
  strip.innerHTML = "";
  const maxF = Math.max(1, ...state.keys.map(k => k.f));
  document.getElementById("scrubSlider").max = maxF;

  state.keys.forEach((k, idx) => {{
    const card = document.createElement("div");
    card.className = "key-card" + (idx === state.selectedKey ? " active" : "");
    card.innerHTML = `
      <div class="kc-top"><span>Key #${{idx+1}}</span><span>f=${{k.f}} (${{(k.f/state.fps).toFixed(2)}}s)</span></div>
      <div style="color:var(--muted);font-size:11px">ease: ${{k.ease}} &middot; turn ${{Math.round(k.body.turn)}}&deg;</div>
      <div class="kc-btns">
        <button data-mv="-1">&larr;</button>
        <button data-mv="1">&rarr;</button>
      </div>
    `;
    card.addEventListener("click", (ev) => {{
      if (ev.target.dataset.mv) {{
        ev.stopPropagation();
        const dir = Number(ev.target.dataset.mv);
        const ni = idx + dir;
        if (ni >= 0 && ni < state.keys.length) {{
          const fA = state.keys[idx].f, fB = state.keys[ni].f;
          const tmp = state.keys[idx];
          state.keys[idx] = state.keys[ni];
          state.keys[ni] = tmp;
          state.keys[idx].f = fA;
          state.keys[ni].f = fB;
          state.selectedKey = ni;
          renderTimeline(); buildControls(); render();
        }}
        return;
      }}
      state.playing = false;
      state.selectedKey = idx;
      state.playFrame = k.f;
      document.getElementById("scrubSlider").value = k.f;
      document.getElementById("scrubLabel").textContent = `f=${{k.f}} (${{(k.f/state.fps).toFixed(2)}}s)`;
      renderTimeline(); buildControls(); render();
    }});
    strip.appendChild(card);
  }});
}}

function exportPoseAuthorJson() {{
  const sorted = [...state.keys].sort((a,b) => a.f - b.f);
  return JSON.stringify({{
    schema: 1,
    name: state.name,
    fps: state.fps,
    legs: "ik",
    keys: sorted
  }}, null, 2);
}}

// Pointer interaction: click part to select, drag to pose selected part, Shift+Drag or background drag to orbit
let dragging = false, dragMode = "orbit", lastX = 0, lastY = 0;
canvas.addEventListener("pointerdown", (e) => {{
  const rect = canvas.getBoundingClientRect();
  const mx = e.clientX - rect.left, my = e.clientY - rect.top;
  lastX = e.clientX; lastY = e.clientY;
  dragging = true;
  if (e.shiftKey || e.button === 2) {{
    dragMode = "orbit";
    return;
  }}
  let hit = null, bestD = 34;
  for (const pp of projectedParts) {{
    if (!pp.center) continue;
    const d = Math.hypot(pp.center.x - mx, pp.center.y - my);
    if (d < bestD) {{ bestD = d; hit = pp.partName; }}
  }}
  if (hit) {{
    state.selectedPart = hit;
    dragMode = "pose";
    document.querySelectorAll(".part-btn").forEach(b => b.classList.toggle("active", b.dataset.part === hit));
    buildControls();
    render();
  }} else {{
    dragMode = "orbit";
  }}
}});
window.addEventListener("pointermove", (e) => {{
  if (!dragging) return;
  const dx = e.clientX - lastX, dy = e.clientY - lastY;
  lastX = e.clientX; lastY = e.clientY;
  if (dragMode === "orbit") {{
    state.camYaw -= dx * 0.5;
    state.camPitch = clamp(state.camPitch + dy * 0.4, -20, 82);
  }} else {{
    const k = state.keys[state.selectedKey];
    const s = 0.018;
    if (state.selectedPart === "Torso") {{
      k.body.turn = clamp(k.body.turn + dx * 0.6, -120, 120);
      k.body.pos[1] = clamp(k.body.pos[1] - dy * s, -1.5, 2.0);
    }} else if (state.selectedPart === "Head") {{
      k.head.look[0] = clamp(k.head.look[0] + dx * 0.01, -1, 1);
      k.head.look[1] = clamp(k.head.look[1] - dy * 0.01, -1, 1);
    }} else if (state.selectedPart === "Right Arm") {{
      k.right_arm.hand[0] = clamp(k.right_arm.hand[0] + dx * s, -2.5, 3.0);
      k.right_arm.hand[1] = clamp(k.right_arm.hand[1] - dy * s, 0.3, 5.5);
    }} else if (state.selectedPart === "Left Arm") {{
      k.left_arm.hand[0] = clamp(k.left_arm.hand[0] + dx * s, -3.0, 2.5);
      k.left_arm.hand[1] = clamp(k.left_arm.hand[1] - dy * s, 0.3, 5.5);
    }} else if (state.selectedPart === "Right Leg") {{
      k.right_foot.at[0] = clamp(k.right_foot.at[0] + dx * s, -1.5, 2.5);
      k.right_foot.lift = clamp(k.right_foot.lift - dy * s, 0, 3.0);
    }} else if (state.selectedPart === "Left Leg") {{
      k.left_foot.at[0] = clamp(k.left_foot.at[0] + dx * s, -2.5, 1.5);
      k.left_foot.lift = clamp(k.left_foot.lift - dy * s, 0, 3.0);
    }}
    buildControls();
  }}
  render();
}});
window.addEventListener("pointerup", () => {{ dragging = false; }});
canvas.addEventListener("wheel", (e) => {{
  e.preventDefault();
  state.camDist = clamp(state.camDist + e.deltaY * 0.01, 4.5, 28);
  render();
}}, {{ passive: false }});

// UI Wiring
document.getElementById("clipName").value = state.name;
document.getElementById("clipFps").value = state.fps;
document.getElementById("clipName").addEventListener("input", e => state.name = e.target.value || "MannequinMove");
document.getElementById("clipFps").addEventListener("input", e => {{ state.fps = Math.max(15, Number(e.target.value) || 60); renderTimeline(); buildControls(); }});

document.querySelectorAll(".part-btn").forEach(btn => {{
  btn.addEventListener("click", () => {{
    state.selectedPart = btn.dataset.part;
    document.querySelectorAll(".part-btn").forEach(b => b.classList.toggle("active", b === btn));
    buildControls(); render();
  }});
}});

document.querySelectorAll(".cam-bar button").forEach(btn => {{
  btn.addEventListener("click", () => {{
    const m = btn.dataset.cam;
    if (m === "game") {{ state.camYaw = 180; state.camPitch = 16; state.camDist = 14; }}
    else if (m === "threeq") {{ state.camYaw = -32; state.camPitch = 18; state.camDist = 11.5; }}
    else if (m === "side") {{ state.camYaw = 90; state.camPitch = 8; state.camDist = 11; }}
    else if (m === "front") {{ state.camYaw = 0; state.camPitch = 10; state.camDist = 11; }}
    else if (m === "top") {{ state.camYaw = 0; state.camPitch = 80; state.camDist = 13; }}
    render();
  }});
}});

document.getElementById("keyFrameInput").addEventListener("change", e => {{
  state.keys[state.selectedKey].f = Math.max(0, Math.round(Number(e.target.value) || 0));
  renderTimeline(); buildControls(); render();
}});
document.getElementById("keyEaseSelect").addEventListener("change", e => {{
  state.keys[state.selectedKey].ease = e.target.value;
  renderTimeline();
}});

document.getElementById("btnAddKey").addEventListener("click", () => {{
  const cur = JSON.parse(JSON.stringify(state.keys[state.selectedKey] || normalizeKey({{}})));
  const maxF = Math.max(0, ...state.keys.map(k => k.f));
  cur.f = maxF + 10;
  state.keys.push(cur);
  state.selectedKey = state.keys.length - 1;
  renderTimeline(); buildControls(); render();
}});
document.getElementById("btnDupKey").addEventListener("click", () => {{
  const cur = JSON.parse(JSON.stringify(state.keys[state.selectedKey]));
  cur.f += 6;
  state.keys.splice(state.selectedKey + 1, 0, cur);
  state.selectedKey += 1;
  renderTimeline(); buildControls(); render();
}});
document.getElementById("btnDelKey").addEventListener("click", () => {{
  if (state.keys.length <= 2) return;
  state.keys.splice(state.selectedKey, 1);
  state.selectedKey = Math.max(0, state.selectedKey - 1);
  renderTimeline(); buildControls(); render();
}});
document.getElementById("btnResetPose").addEventListener("click", () => {{
  const f = state.keys[state.selectedKey].f;
  state.keys[state.selectedKey] = normalizeKey({{ f }});
  buildControls(); render();
}});

const dlg = document.getElementById("ioDialog");
const ioText = document.getElementById("ioText");
document.getElementById("btnExport").addEventListener("click", () => {{
  document.getElementById("ioTitle").textContent = "Export pose_author.py Key-Pose JSON";
  ioText.value = exportPoseAuthorJson();
  dlg.showModal();
}});
document.getElementById("btnImport").addEventListener("click", () => {{
  document.getElementById("ioTitle").textContent = "Import pose_author.py Key-Pose JSON";
  ioText.value = exportPoseAuthorJson();
  dlg.showModal();
}});
document.getElementById("btnCopyJson").addEventListener("click", () => {{
  navigator.clipboard?.writeText(ioText.value);
}});
document.getElementById("btnApplyJson").addEventListener("click", () => {{
  try {{
    const parsed = JSON.parse(ioText.value);
    const arr = Array.isArray(parsed) ? parsed : parsed.keys;
    if (!Array.isArray(arr) || arr.length < 2) throw new Error("Need at least 2 key poses");
    state.keys = arr.map(normalizeKey);
    if (!Array.isArray(parsed) && parsed.name) state.name = parsed.name;
    if (!Array.isArray(parsed) && parsed.fps) state.fps = Number(parsed.fps);
    document.getElementById("clipName").value = state.name;
    document.getElementById("clipFps").value = state.fps;
    state.selectedKey = 0;
    renderTimeline(); buildControls(); render();
    dlg.close();
  }} catch (err) {{
    alert("Invalid key-pose JSON: " + err.message);
  }}
}});
document.getElementById("btnCloseDlg").addEventListener("click", () => dlg.close());
document.getElementById("btnDownload").addEventListener("click", () => {{
  const blob = new Blob([exportPoseAuthorJson()], {{ type: "application/json" }});
  const a = document.createElement("a");
  a.href = URL.createObjectURL(blob);
  a.download = `${{state.name}}.pose.json`;
  a.click();
}});

// Playback loop
let lastTs = 0;
document.getElementById("btnPlay").addEventListener("click", () => {{
  state.playing = !state.playing;
  document.getElementById("btnPlay").textContent = state.playing ? "Pause" : "Play";
  if (state.playing) {{ lastTs = performance.now(); requestAnimationFrame(tick); }}
}});
document.getElementById("scrubSlider").addEventListener("input", e => {{
  state.playing = false;
  document.getElementById("btnPlay").textContent = "Play";
  state.playFrame = Number(e.target.value);
  document.getElementById("scrubLabel").textContent = `f=${{state.playFrame.toFixed(1)}} (${{(state.playFrame/state.fps).toFixed(2)}}s)`;
  const orig = state.keys[state.selectedKey];
  state.keys[state.selectedKey] = samplePoseAt(state.playFrame);
  render();
  state.keys[state.selectedKey] = orig;
}});
function tick(ts) {{
  if (!state.playing) return;
  const dt = Math.min(0.1, (ts - lastTs) / 1000);
  lastTs = ts;
  const maxF = Math.max(1, ...state.keys.map(k => k.f));
  state.playFrame = (state.playFrame + dt * state.fps) % (maxF + 0.001);
  document.getElementById("scrubSlider").value = state.playFrame;
  document.getElementById("scrubLabel").textContent = `f=${{state.playFrame.toFixed(1)}} (${{(state.playFrame/state.fps).toFixed(2)}}s)`;
  render();
  requestAnimationFrame(tick);
}}

window.addEventListener("resize", render);
renderTimeline();
buildControls();
render();
</script>
</body>
</html>
"""


def write_mannequin_html(
    out_path: str,
    *,
    initial_poses: list[dict[str, Any]] | None = None,
    clip_name: str = "MannequinMove",
    fps: int = 60,
    title: str = "Parallax R6 Interactive Mannequin Editor",
) -> dict[str, Any]:
    """Write the self-contained R6 mannequin HTML editor to ``out_path``."""
    poses = copy.deepcopy(initial_poses) if initial_poses else default_key_poses()
    val = validate_key_pose_spec({"name": clip_name, "fps": fps, "keys": poses}, test_solve=False)
    html = build_mannequin_html(poses, title=title, clip_name=clip_name, fps=fps)
    abs_out = os.path.abspath(out_path)
    os.makedirs(os.path.dirname(abs_out), exist_ok=True)
    with open(abs_out, "w", encoding="utf-8", newline="\n") as fh:
        fh.write(html)
    return {
        "schema": 1,
        "status": "pass" if val["valid"] else "fail",
        "pass": bool(val["valid"]),
        "out": abs_out,
        "bytes": len(html.encode("utf-8")),
        "name": clip_name,
        "fps": int(fps),
        "key_count": len(poses),
        "errors": val["errors"],
        "summary": f"r6_mannequin_web: wrote {abs_out} ({len(poses)} key poses, {len(html)//1024} KB)",
    }


def serve_mannequin(html_path: str, *, host: str = "127.0.0.1", port: int = 8765) -> None:
    """Serve the generated mannequin editor HTML on a local HTTP server until interrupted."""
    abs_path = os.path.abspath(html_path)
    directory = os.path.dirname(abs_path)
    filename = os.path.basename(abs_path)
    handler = partial(SimpleHTTPRequestHandler, directory=directory)
    httpd = ThreadingHTTPServer((host, int(port)), handler)
    url = f"http://{host}:{port}/{filename}"
    print(json.dumps({"schema": 1, "status": "pass", "serving": url, "out": abs_path}), flush=True)
    try:
        httpd.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        httpd.server_close()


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

    out_path = _opt("--out") or os.path.join(ROOT, "build", "animations", "r6_mannequin_editor.html")
    from_clip = _opt("--from-clip")
    from_poses = _opt("--from-poses")
    clip_name = _opt("--name")
    fps_opt = _opt("--fps")
    do_serve = "--serve" in args
    port = int(_opt("--port", "8765") or "8765")

    poses: list[dict[str, Any]] | None = None
    fps = int(fps_opt) if fps_opt else 60
    name = clip_name or "MannequinMove"

    try:
        if from_clip:
            poses, clip_fps_val, inferred_name = key_poses_from_clip(from_clip, root=ROOT)
            if not fps_opt:
                fps = clip_fps_val
            if not clip_name:
                name = inferred_name
        elif from_poses:
            with open(from_poses, encoding="utf-8") as fh:
                raw = json.load(fh)
            if isinstance(raw, list):
                poses = raw
            elif isinstance(raw, dict) and isinstance(raw.get("keys"), list):
                poses = raw["keys"]
                if not fps_opt and raw.get("fps"):
                    fps = int(raw["fps"])
                if not clip_name and raw.get("name"):
                    name = str(raw["name"])
            else:
                raise ValueError("--from-poses JSON must be a key list or object containing 'keys'")

        verdict = write_mannequin_html(out_path, initial_poses=poses, clip_name=name, fps=fps)
    except Exception as exc:
        print(json.dumps({"schema": 1, "status": "fail", "pass": False, "error": str(exc), "summary": f"r6_mannequin_web failed: {exc}"}))
        return 1

    if do_serve:
        serve_mannequin(out_path, port=port)
        return 0

    print(json.dumps(verdict))
    return 0 if verdict["pass"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
