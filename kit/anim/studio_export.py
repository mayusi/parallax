"""studio_export.py — Roblox Studio export suite for Parallax Anim v3.2.

Provides three Studio-ready exporters with single-line JSON CLI verdicts:
  1. `export_animation_graph`: generates a Roblox Animation Graph JSON + `--!strict` Luau
     descriptor for any moveset/combo-tree with states, transitions, and cancel windows.
  2. `export_studio_review_harness`: generates a ready-to-run Studio review LocalScript
     (R6 rig, weapon, target dummy, 3rd-person game camera, `R` replay, `T` slow-mo),
     Rojo `default.project.json`, and standalone `.rbxlx` place manifest for any clip.
  3. `export_studio_plugin`: generates a "Send to Parallax" Roblox Studio plugin `.luau`
     that reads the selected R6 rig's Motor6D transforms in Studio's Animation Editor and
     exports exact `pose_author.py` key-pose JSON.

CLI:
    python kit/anim/studio_export.py graph <moveset.json> --out <dir> [--name <Name>]
    python kit/anim/studio_export.py harness <clip.json> --out <dir> [--weapon <name>] [--rig R6]
    python kit/anim/studio_export.py plugin --out <out.plugin.luau> [--fps 60]
"""
from __future__ import annotations

import json
import os
import re
import sys
from typing import Any
from xml.sax.saxutils import escape as xml_escape

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.abspath(os.path.join(HERE, "..", ".."))


def _flag(argv: list[str], name: str, default: str | None = None) -> str | None:
    if name in argv:
        idx = argv.index(name)
        if idx + 1 < len(argv) and not argv[idx + 1].startswith("--"):
            return argv[idx + 1]
    return default


def _safe_ident(raw: str, fallback: str = "ParallaxAnim") -> str:
    cleaned = re.sub(r"[^A-Za-z0-9_]+", "_", str(raw or "").strip()).strip("_")
    if not cleaned:
        return fallback
    if cleaned[0].isdigit():
        cleaned = f"A_{cleaned}"
    return cleaned


def _luau_str(value: str) -> str:
    escaped = (
        str(value)
        .replace("\\", "\\\\")
        .replace('"', '\\"')
        .replace("\r", "\\r")
        .replace("\n", "\\n")
    )
    return f'"{escaped}"'


def _to_luau(value: Any, indent: int = 0) -> str:
    pad = "\t" * indent
    inner_pad = "\t" * (indent + 1)
    if value is None:
        return "nil"
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, (int, float)):
        return str(value)
    if isinstance(value, str):
        return _luau_str(value)
    if isinstance(value, list):
        if not value:
            return "{}"
        parts = [f"{inner_pad}{_to_luau(item, indent + 1)}," for item in value]
        return "{\n" + "\n".join(parts) + f"\n{pad}}}"
    if isinstance(value, dict):
        if not value:
            return "{}"
        parts = []
        for k in sorted(value.keys(), key=lambda x: str(x)):
            ks = str(k)
            key_expr = ks if re.match(r"^[A-Za-z_][A-Za-z0-9_]*$", ks) else f"[{_luau_str(ks)}]"
            parts.append(f"{inner_pad}{key_expr} = {_to_luau(value[k], indent + 1)},")
        return "{\n" + "\n".join(parts) + f"\n{pad}}}"
    return _luau_str(str(value))


def _cdata(text: str) -> str:
    return "<![CDATA[" + str(text).replace("]]>", "]]]]><![CDATA[>") + "]]>"


def _load_json(path_or_dict: str | dict[str, Any]) -> dict[str, Any]:
    if isinstance(path_or_dict, dict):
        return path_or_dict
    with open(path_or_dict, encoding="utf-8") as fh:
        data = json.load(fh)
    if not isinstance(data, dict):
        raise ValueError(f"Expected JSON object in {path_or_dict}")
    return data


# ---------------------------------------------------------------------------
# 1. Roblox Animation Graph Export
# ---------------------------------------------------------------------------


def _normalize_moveset_to_graph(data: dict[str, Any], name_override: str | None = None) -> dict[str, Any]:
    graph_name = str(name_override or data.get("name") or "Moveset")
    rig = str(data.get("rig") or "R6")
    default_buffer = float(data.get("input_buffer_s") or data.get("buffer") or 0.18)

    states: dict[str, dict[str, Any]] = {}
    transitions: list[dict[str, Any]] = []
    seen_edges: set[tuple[str, str]] = set()

    raw_nodes = data.get("nodes") or data.get("moves") or data.get("states") or {}
    if isinstance(raw_nodes, list):
        raw_map = {str(n.get("name") or f"State{i}"): n for i, n in enumerate(raw_nodes) if isinstance(n, dict)}
    elif isinstance(raw_nodes, dict):
        raw_map = {str(k): v for k, v in raw_nodes.items() if isinstance(v, dict)}
    else:
        raw_map = {}

    def _add_transition(
        src: str,
        dst: str,
        *,
        from_s: float,
        to_s: float,
        crossfade_s: float = 0.08,
        condition: str = "input_buffered",
        priority: int = 1,
    ) -> None:
        key = (src, dst)
        if key in seen_edges:
            return
        seen_edges.add(key)
        transitions.append(
            {
                "from": src,
                "to": dst,
                "condition": condition,
                "crossfade_s": round(max(0.0, float(crossfade_s)), 4),
                "cancel_window": {
                    "from_s": round(max(0.0, float(from_s)), 4),
                    "to_s": round(max(float(from_s), float(to_s)), 4),
                },
                "input_buffer_s": round(default_buffer, 4),
                "priority": int(priority),
            }
        )

    for state_name, cfg in raw_map.items():
        fps = float((cfg.get("frames") or {}).get("fps") or cfg.get("fps") or 60.0)
        if isinstance(cfg.get("duration"), (int, float)):
            dur_s = float(cfg["duration"])
        elif isinstance(cfg.get("duration_s"), (int, float)):
            dur_s = float(cfg["duration_s"])
        elif isinstance(cfg.get("frames"), dict):
            fr = cfg["frames"]
            total_f = float(fr.get("startup", 0)) + float(fr.get("active", 1)) + float(fr.get("recovery", 0))
            dur_s = max(0.05, total_f / max(fps, 1.0))
        else:
            dur_s = 0.6

        loop = bool(cfg.get("loop", "idle" in state_name.lower() or "walk" in state_name.lower() or "run" in state_name.lower()))
        clip_name = str(cfg.get("anim") or cfg.get("clip") or cfg.get("from") or state_name)
        cancel_windows: list[dict[str, Any]] = []

        # Collect cancel windows from either `cancel` (MovesRules) or `cancel_windows` (combo tree)
        raw_cancels: list[dict[str, Any]] = []
        if isinstance(cfg.get("cancel"), dict):
            raw_cancels.append(cfg["cancel"])
        if isinstance(cfg.get("cancel_windows"), list):
            raw_cancels.extend(w for w in cfg["cancel_windows"] if isinstance(w, dict))

        for cw in raw_cancels:
            targets = cw.get("into") or ([cw["to"]] if isinstance(cw.get("to"), str) else [])
            if isinstance(targets, str):
                targets = [targets]
            if "from_s" in cw or "to_s" in cw:
                from_s = float(cw.get("from_s", dur_s * 0.5))
                to_s = float(cw.get("to_s", dur_s))
            else:
                from_s = float(cw.get("from", int(dur_s * fps * 0.5))) / max(fps, 1.0)
                to_s = float(cw.get("to", int(dur_s * fps))) / max(fps, 1.0)
            blend = float(cw.get("crossfade_s") or cw.get("blend") or 0.08)
            cancel_windows.append(
                {
                    "into": [str(t) for t in targets],
                    "from_s": round(max(0.0, from_s), 4),
                    "to_s": round(max(from_s, to_s), 4),
                    "crossfade_s": round(max(0.0, blend), 4),
                }
            )
            for tgt in targets:
                _add_transition(
                    state_name,
                    str(tgt),
                    from_s=from_s,
                    to_s=to_s,
                    crossfade_s=blend,
                    condition="cancel_window_input",
                    priority=2,
                )

        states[state_name] = {
            "clip": clip_name,
            "loop": loop,
            "speed": float(cfg.get("speed", 1.0)),
            "duration_s": round(dur_s, 4),
            "priority": str(cfg.get("priority") or ("Idle" if loop else "Action")),
            "events": list(cfg.get("events") or []),
            "cancel_windows": cancel_windows,
        }

    # Explicit transitions / edges list
    for edge in data.get("transitions") or data.get("edges") or []:
        if not isinstance(edge, dict):
            continue
        src = str(edge.get("from") or "")
        dst = str(edge.get("to") or "")
        if not src or not dst:
            continue
        src_dur = states.get(src, {}).get("duration_s", 0.6)
        from_s = float(edge.get("cancel_from_s") or edge.get("from_s") or src_dur * 0.55)
        to_s = float(edge.get("cancel_to_s") or edge.get("to_s") or src_dur)
        blend = float(edge.get("crossfade_s") or edge.get("blend") or 0.08)
        _add_transition(
            src,
            dst,
            from_s=from_s,
            to_s=to_s,
            crossfade_s=blend,
            condition=str(edge.get("condition") or "cancel_window_input"),
            priority=int(edge.get("priority", 2)),
        )

    # Combo chains (moveset.py `chains: [[m1, m2, m3]]` or MovesRules `combo: [m1, m2]`)
    chains = list(data.get("chains") or [])
    if isinstance(data.get("combo"), list) and data["combo"]:
        chains.append(data["combo"])
    for chain in chains:
        if not isinstance(chain, list):
            continue
        for a, b in zip(chain, chain[1:]):
            sa, sb = str(a), str(b)
            if sa not in states:
                states[sa] = {
                    "clip": sa,
                    "loop": False,
                    "speed": 1.0,
                    "duration_s": 0.6,
                    "priority": "Action",
                    "events": [],
                    "cancel_windows": [],
                }
            if sb not in states:
                states[sb] = {
                    "clip": sb,
                    "loop": False,
                    "speed": 1.0,
                    "duration_s": 0.6,
                    "priority": "Action",
                    "events": [],
                    "cancel_windows": [],
                }
            dur_a = states[sa]["duration_s"]
            from_s = round(dur_a * 0.55, 4)
            to_s = round(dur_a * 0.95, 4)
            _add_transition(sa, sb, from_s=from_s, to_s=to_s, crossfade_s=0.07, condition="combo_chain_input", priority=2)
            # Keep state cancel_windows synchronized with chain edges
            if not any(sb in cw.get("into", []) for cw in states[sa]["cancel_windows"]):
                states[sa]["cancel_windows"].append(
                    {"into": [sb], "from_s": from_s, "to_s": to_s, "crossfade_s": 0.07}
                )

    entry_state = str(data.get("entry_state") or "")
    if not entry_state or entry_state not in states:
        idle_candidates = [s for s in states if "idle" in s.lower()]
        entry_state = idle_candidates[0] if idle_candidates else (next(iter(states.keys()), "Idle"))

    # Add return-to-entry transitions for non-looping action states
    if entry_state in states:
        for s_name, st in states.items():
            if s_name != entry_state and not st["loop"]:
                _add_transition(
                    s_name,
                    entry_state,
                    from_s=st["duration_s"],
                    to_s=st["duration_s"],
                    crossfade_s=0.12,
                    condition="on_complete",
                    priority=0,
                )

    return {
        "schema": 1,
        "format": "roblox_animation_graph",
        "name": graph_name,
        "rig": rig,
        "entry_state": entry_state,
        "parameters": [
            {"name": "MoveSpeed", "type": "number", "default": 0.0},
            {"name": "ComboStep", "type": "number", "default": 0},
            {"name": "CancelReady", "type": "boolean", "default": False},
            {"name": "HitStop", "type": "boolean", "default": False},
            {"name": "RequestedMove", "type": "string", "default": ""},
        ],
        "states": states,
        "transitions": transitions,
    }


def export_animation_graph(
    moveset_or_path: str | dict[str, Any],
    out_dir: str,
    *,
    name: str | None = None,
) -> dict[str, Any]:
    """Generate Roblox Animation Graph JSON + `--!strict` Luau descriptor for a moveset."""
    data = _load_json(moveset_or_path)
    graph = _normalize_moveset_to_graph(data, name_override=name)
    safe = _safe_ident(graph["name"], "Moveset")
    os.makedirs(out_dir, exist_ok=True)

    json_path = os.path.join(out_dir, f"{safe}.anim_graph.json")
    luau_path = os.path.join(out_dir, f"{safe}AnimGraph.luau")

    with open(json_path, "w", encoding="utf-8", newline="\n") as fh:
        json.dump(graph, fh, indent=2)
        fh.write("\n")

    luau_body = (
        "--!strict\n"
        f"-- {safe}AnimGraph.luau — Generated Roblox Animation Graph descriptor for {graph['name']}.\n"
        "-- Compatible with Roblox Animation Graph tooling and src/kit/AnimRuntimeLayers.newComboMachine.\n\n"
        "local Graph = "
        + _to_luau(graph, 0)
        + "\n\nreturn Graph\n"
    )
    with open(luau_path, "w", encoding="utf-8", newline="\n") as fh:
        fh.write(luau_body)

    state_count = len(graph["states"])
    trans_count = len(graph["transitions"])
    return {
        "schema": 1,
        "status": "pass",
        "mode": "graph",
        "name": graph["name"],
        "entry_state": graph["entry_state"],
        "state_count": state_count,
        "transition_count": trans_count,
        "json_path": json_path.replace("\\", "/"),
        "luau_path": luau_path.replace("\\", "/"),
        "files": [json_path.replace("\\", "/"), luau_path.replace("\\", "/")],
        "summary": f"studio_export graph {graph['name']}: {state_count} state(s), {trans_count} transition(s) -> {out_dir}",
        "next_action": "none - proceed",
    }


# ---------------------------------------------------------------------------
# 2. Auto-Built Studio Review Place Harness
# ---------------------------------------------------------------------------


def _build_review_harness_luau(clip: dict[str, Any], *, weapon_name: str | None = None, rig: str = "R6") -> str:
    clip_name = str(clip.get("name") or "ReviewClip")
    fps = float(clip.get("fps") or 60.0)
    times = list(clip.get("times") or [0.0, 1.0])
    duration = float(clip.get("duration") or (times[-1] if times else 1.0))
    events = [
        {"name": str(e.get("name", "")), "t": float(e.get("t", 0.0))}
        for e in (clip.get("events") or [])
        if isinstance(e, dict) and "name" in e
    ]
    weapon = weapon_name or (clip.get("sword") and "Blade") or (clip.get("weapon") and str(clip["weapon"])) or "Sword"

    # Extract compact per-joint keyframe table for standalone Motor6D playback inside Studio
    joints_out: dict[str, list[list[float]]] = {}
    for jname, jdata in (clip.get("joints") or {}).items():
        if isinstance(jdata, dict) and isinstance(jdata.get("frames"), list):
            joints_out[str(jname)] = [
                [round(float(v), 5) for v in fr[:7]]
                for fr in jdata["frames"]
                if isinstance(fr, list) and len(fr) >= 7
            ]

    clip_payload = {
        "name": clip_name,
        "rig": rig,
        "fps": fps,
        "duration": round(duration, 4),
        "loop": bool(clip.get("loop", False)),
        "weapon": weapon,
        "events": events,
        "times": [round(float(t), 5) for t in times],
        "joints": joints_out,
    }

    return f"""--!strict
-- ReviewHarness.client.luau — Auto-built Parallax Studio review harness for {clip_name}.
-- Controls: [R] Replay from frame 0 | [T] Toggle 0.25x slow-mo | [Space] Pause/Resume | [[] / []] Step frame

local Players = game:GetService("Players")
local RunService = game:GetService("RunService")
local UserInputService = game:GetService("UserInputService")
local Workspace = game:GetService("Workspace")

local CLIP = {_to_luau(clip_payload, 0)}

local R6_PARTS = {{
	HumanoidRootPart = {{ size = Vector3.new(2, 2, 1), offset = Vector3.new(0, 0, 0), transparency = 1 }},
	Torso = {{ size = Vector3.new(2, 2, 1), offset = Vector3.new(0, 0, 0), color = Color3.fromRGB(64, 118, 200) }},
	Head = {{ size = Vector3.new(2, 1, 1), offset = Vector3.new(0, 1.5, 0), color = Color3.fromRGB(235, 205, 165) }},
	["Left Arm"] = {{ size = Vector3.new(1, 2, 1), offset = Vector3.new(-1.5, 0, 0), color = Color3.fromRGB(235, 205, 165) }},
	["Right Arm"] = {{ size = Vector3.new(1, 2, 1), offset = Vector3.new(1.5, 0, 0), color = Color3.fromRGB(235, 205, 165) }},
	["Left Leg"] = {{ size = Vector3.new(1, 2, 1), offset = Vector3.new(-0.5, -2, 0), color = Color3.fromRGB(48, 54, 68) }},
	["Right Leg"] = {{ size = Vector3.new(1, 2, 1), offset = Vector3.new(0.5, -2, 0), color = Color3.fromRGB(48, 54, 68) }},
}}

local R6_MOTORS = {{
	{{ name = "RootJoint", part0 = "HumanoidRootPart", part1 = "Torso", c0 = CFrame.new(0, 0, 0) * CFrame.Angles(-math.pi / 2, 0, math.pi), c1 = CFrame.new(0, 0, 0) * CFrame.Angles(-math.pi / 2, 0, math.pi) }},
	{{ name = "Neck", part0 = "Torso", part1 = "Head", c0 = CFrame.new(0, 1, 0) * CFrame.Angles(-math.pi / 2, 0, math.pi), c1 = CFrame.new(0, -0.5, 0) * CFrame.Angles(-math.pi / 2, 0, math.pi) }},
	{{ name = "Left Shoulder", part0 = "Torso", part1 = "Left Arm", c0 = CFrame.new(-1, 0.5, 0) * CFrame.Angles(0, -math.pi / 2, 0), c1 = CFrame.new(0.5, 0.5, 0) * CFrame.Angles(0, -math.pi / 2, 0) }},
	{{ name = "Right Shoulder", part0 = "Torso", part1 = "Right Arm", c0 = CFrame.new(1, 0.5, 0) * CFrame.Angles(0, math.pi / 2, 0), c1 = CFrame.new(-0.5, 0.5, 0) * CFrame.Angles(0, math.pi / 2, 0) }},
	{{ name = "Left Hip", part0 = "Torso", part1 = "Left Leg", c0 = CFrame.new(-1, -1, 0) * CFrame.Angles(0, -math.pi / 2, 0), c1 = CFrame.new(-0.5, 1, 0) * CFrame.Angles(0, -math.pi / 2, 0) }},
	{{ name = "Right Hip", part0 = "Torso", part1 = "Right Leg", c0 = CFrame.new(1, -1, 0) * CFrame.Angles(0, math.pi / 2, 0), c1 = CFrame.new(0.5, 1, 0) * CFrame.Angles(0, math.pi / 2, 0) }},
}}

local function buildR6Rig(modelName: string, origin: CFrame, tint: Color3?): (Model, {{ [string]: Motor6D }})
	local existing = Workspace:FindFirstChild(modelName)
	if existing then
		existing:Destroy()
	end
	local model = Instance.new("Model")
	model.Name = modelName
	local parts: {{ [string]: Part }} = {{}}
	for pname, spec in R6_PARTS do
		local p = Instance.new("Part")
		p.Name = pname
		p.Size = spec.size
		p.CFrame = origin * CFrame.new(spec.offset)
		p.Anchored = pname == "HumanoidRootPart"
		p.CanCollide = false
		p.TopSurface = Enum.SurfaceType.Smooth
		p.BottomSurface = Enum.SurfaceType.Smooth
		if spec.transparency then
			p.Transparency = spec.transparency
		end
		p.Color = tint or spec.color or Color3.fromRGB(180, 180, 180)
		p.Parent = model
		parts[pname] = p
	end
	local hum = Instance.new("Humanoid")
	hum.RigType = Enum.HumanoidRigType.R6
	hum.Parent = model
	local motors: {{ [string]: Motor6D }} = {{}}
	for _, m in R6_MOTORS do
		local motor = Instance.new("Motor6D")
		motor.Name = m.name
		motor.Part0 = parts[m.part0]
		motor.Part1 = parts[m.part1]
		motor.C0 = m.c0
		motor.C1 = m.c1
		motor.Parent = parts[m.part0]
		motors[m.part1] = motor
	end
	model.PrimaryPart = parts.HumanoidRootPart
	model.Parent = Workspace
	return model, motors
end

local function attachWeapon(rigModel: Model, weaponName: string)
	local arm = rigModel:FindFirstChild("Right Arm")
	if not arm or not arm:IsA("BasePart") then
		return
	end
	local blade = Instance.new("Part")
	blade.Name = weaponName
	blade.Size = Vector3.new(0.25, 0.3, 4.2)
	blade.Color = Color3.fromRGB(210, 220, 232)
	blade.Material = Enum.Material.Metal
	blade.CanCollide = false
	blade.Parent = rigModel

	local weld = Instance.new("Weld")
	weld.Name = "WeaponGrip"
	weld.Part0 = arm
	weld.Part1 = blade
	weld.C0 = CFrame.new(0, -1, -2.1)
	weld.Parent = arm
end

local function cframeFromQuatPos(row: {{ number }}): CFrame
	local qx, qy, qz, qw = row[1], row[2], row[3], row[4]
	local px, py, pz = row[5], row[6], row[7]
	local xx, yy, zz = qx * qx, qy * qy, qz * qz
	local xy, xz, yz = qx * qy, qx * qz, qy * qz
	local wx, wy, wz = qw * qx, qw * qy, qw * qz
	return CFrame.new(
		px, py, pz,
		1 - 2 * (yy + zz), 2 * (xy - wz), 2 * (xz + wy),
		2 * (xy + wz), 1 - 2 * (xx + zz), 2 * (yz - wx),
		2 * (xz - wy), 2 * (yz + wx), 1 - 2 * (xx + yy)
	)
end

-- Build stage: attacker R6 rig + weapon + target dummy + game camera framing
local attackerOrigin = CFrame.new(0, 3, 0)
local attacker, motors = buildR6Rig("ParallaxReviewRig", attackerOrigin, nil)
attachWeapon(attacker, CLIP.weapon)
local dummy, _ = buildR6Rig("ParallaxTargetDummy", CFrame.new(0, 3, -5.5) * CFrame.Angles(0, math.pi, 0), Color3.fromRGB(205, 88, 88))

local cam = Workspace.CurrentCamera
if cam then
	cam.CameraType = Enum.CameraType.Scriptable
	cam.FieldOfView = 55
	cam.CFrame = CFrame.lookAt(Vector3.new(7.5, 5.2, 4.8), Vector3.new(0, 3.0, -2.2))
end

-- Minimal HUD showing controls and current frame/speed
local hudLabel: TextLabel? = nil
local lp = Players.LocalPlayer
if lp then
	local gui = Instance.new("ScreenGui")
	gui.Name = "ParallaxReviewHUD"
	gui.ResetOnSpawn = false
	local lbl = Instance.new("TextLabel")
	lbl.Size = UDim2.fromOffset(560, 42)
	lbl.Position = UDim2.fromOffset(16, 16)
	lbl.BackgroundColor3 = Color3.fromRGB(18, 22, 30)
	lbl.BackgroundTransparency = 0.2
	lbl.TextColor3 = Color3.fromRGB(238, 242, 248)
	lbl.Font = Enum.Font.Code
	lbl.TextSize = 15
	lbl.TextXAlignment = Enum.TextXAlignment.Left
	lbl.Parent = gui
	gui.Parent = lp:WaitForChild("PlayerGui")
	hudLabel = lbl
end

local elapsed = 0
local speed = 1.0
local paused = false
local firedHits: {{ [number]: boolean }} = {{}}

local function flashDummy()
	for _, d in dummy:GetDescendants() do
		if d:IsA("BasePart") and d.Name ~= "HumanoidRootPart" then
			d.Color = Color3.fromRGB(255, 235, 130)
		end
	end
	task.delay(0.12, function()
		for _, d in dummy:GetDescendants() do
			if d:IsA("BasePart") and d.Name ~= "HumanoidRootPart" then
				d.Color = Color3.fromRGB(205, 88, 88)
			end
		end
	end)
end

local function applyFrame(t: number)
	local idx = math.clamp(math.floor(t * CLIP.fps + 0.5) + 1, 1, math.max(1, #CLIP.times))
	for partName, motor in motors do
		local rows = (CLIP.joints :: any)[partName]
		if rows and #rows > 0 then
			local row = rows[math.min(idx, #rows)]
			motor.Transform = cframeFromQuatPos(row)
		end
	end
	for i, ev in CLIP.events do
		if ev.name == "Hit" and not firedHits[i] and t >= ev.t then
			firedHits[i] = true
			flashDummy()
		end
	end
	if hudLabel then
		hudLabel.Text = string.format(
			" %s | f=%d | t=%.2f/%.2fs | %.2fx %s | [R] Replay [T] Slow-Mo [Space] Pause",
			CLIP.name,
			idx - 1,
			t,
			CLIP.duration,
			speed,
			if paused then "(PAUSED)" else ""
		)
	end
end

UserInputService.InputBegan:Connect(function(input: InputObject, gpe: boolean)
	if gpe then
		return
	end
	if input.KeyCode == Enum.KeyCode.R then
		elapsed = 0
		paused = false
		table.clear(firedHits)
		applyFrame(0)
	elseif input.KeyCode == Enum.KeyCode.T then
		speed = if speed < 0.5 then 1.0 else 0.25
	elseif input.KeyCode == Enum.KeyCode.Space then
		paused = not paused
	elseif input.KeyCode == Enum.KeyCode.LeftBracket then
		paused = true
		elapsed = math.max(0, elapsed - 1 / CLIP.fps)
		applyFrame(elapsed)
	elseif input.KeyCode == Enum.KeyCode.RightBracket then
		paused = true
		elapsed = math.min(CLIP.duration, elapsed + 1 / CLIP.fps)
		applyFrame(elapsed)
	end
end)

applyFrame(0)
RunService.RenderStepped:Connect(function(dt: number)
	if paused then
		return
	end
	elapsed += dt * speed
	if elapsed > CLIP.duration then
		elapsed = 0
		table.clear(firedHits)
	end
	applyFrame(elapsed)
end)
"""


def _build_review_rbxlx(clip_name: str, harness_luau: str, clip_json: str) -> str:
    return (
        '<?xml version="1.0" encoding="utf-8"?>\n'
        '<roblox xmlns:xmime="http://www.w3.org/2005/05/xmlmime" '
        'xmlns:xsi="http://www.w3.org/2001/XMLSchema-instance" '
        'xsi:noNamespaceSchemaLocation="http://www.roblox.com/roblox.xsd" version="4">\n'
        '  <Item class="Workspace" referent="RBXWS">\n'
        '    <Properties><string name="Name">Workspace</string></Properties>\n'
        '    <Item class="Part" referent="RBXFLOOR">\n'
        "      <Properties>\n"
        '        <string name="Name">Baseplate</string>\n'
        '        <bool name="Anchored">true</bool>\n'
        '        <Vector3 name="size"><X>128</X><Y>2</Y><Z>128</Z></Vector3>\n'
        '        <CoordinateFrame name="CFrame"><X>0</X><Y>-1</Y><Z>0</Z>'
        "<R00>1</R00><R01>0</R01><R02>0</R02><R10>0</R10><R11>1</R11><R12>0</R12>"
        "<R20>0</R20><R21>0</R21><R22>1</R22></CoordinateFrame>\n"
        "      </Properties>\n"
        "    </Item>\n"
        "  </Item>\n"
        '  <Item class="ReplicatedStorage" referent="RBXRS">\n'
        '    <Properties><string name="Name">ReplicatedStorage</string></Properties>\n'
        '    <Item class="Folder" referent="RBXREV">\n'
        '      <Properties><string name="Name">ParallaxReview</string></Properties>\n'
        '      <Item class="StringValue" referent="RBXCLIP">\n'
        "        <Properties>\n"
        f'          <string name="Name">{xml_escape(clip_name)}</string>\n'
        f'          <string name="Value">{_cdata(clip_json)}</string>\n'
        "        </Properties>\n"
        "      </Item>\n"
        "    </Item>\n"
        "  </Item>\n"
        '  <Item class="StarterPlayer" referent="RBXSP">\n'
        '    <Properties><string name="Name">StarterPlayer</string></Properties>\n'
        '    <Item class="StarterPlayerScripts" referent="RBXSPS">\n'
        '      <Properties><string name="Name">StarterPlayerScripts</string></Properties>\n'
        '      <Item class="LocalScript" referent="RBXHARNESS">\n'
        "        <Properties>\n"
        '          <string name="Name">ReviewHarness</string>\n'
        f'          <ProtectedString name="Source">{_cdata(harness_luau)}</ProtectedString>\n'
        "        </Properties>\n"
        "      </Item>\n"
        "    </Item>\n"
        "  </Item>\n"
        "</roblox>\n"
    )


def export_studio_review_harness(
    clip_or_path: str | dict[str, Any],
    out_dir: str,
    *,
    weapon_name: str | None = None,
    rig: str = "R6",
    name: str | None = None,
) -> dict[str, Any]:
    """Generate a ready-to-run Studio review Luau script, Rojo project, and `.rbxlx` manifest."""
    clip = _load_json(clip_or_path)
    clip_name = str(name or clip.get("name") or "ReviewClip")
    safe = _safe_ident(clip_name, "ReviewClip")
    os.makedirs(out_dir, exist_ok=True)

    luau_src = _build_review_harness_luau(clip, weapon_name=weapon_name, rig=rig)
    luau_path = os.path.join(out_dir, "ReviewHarness.client.luau")
    with open(luau_path, "w", encoding="utf-8", newline="\n") as fh:
        fh.write(luau_src)

    clip_copy_path = os.path.join(out_dir, f"{safe}.clip.json")
    clip_json_str = json.dumps(clip, separators=(",", ":"))
    with open(clip_copy_path, "w", encoding="utf-8", newline="\n") as fh:
        json.dump(clip, fh, indent=2)
        fh.write("\n")

    rojo_proj = {
        "name": f"ParallaxReview_{safe}",
        "tree": {
            "$className": "DataModel",
            "ReplicatedStorage": {
                "$className": "ReplicatedStorage",
                "ParallaxReview": {
                    "$className": "Folder",
                    "ClipName": {
                        "$className": "StringValue",
                        "$properties": {"Value": clip_name},
                    },
                },
            },
            "StarterPlayer": {
                "$className": "StarterPlayer",
                "StarterPlayerScripts": {
                    "$className": "StarterPlayerScripts",
                    "ReviewHarness": {"$path": "ReviewHarness.client.luau"},
                },
            },
        },
    }
    project_path = os.path.join(out_dir, "default.project.json")
    with open(project_path, "w", encoding="utf-8", newline="\n") as fh:
        json.dump(rojo_proj, fh, indent=2)
        fh.write("\n")

    rbxlx_path = os.path.join(out_dir, f"{safe}_Review.rbxlx")
    with open(rbxlx_path, "w", encoding="utf-8", newline="\n") as fh:
        fh.write(_build_review_rbxlx(clip_name, luau_src, clip_json_str))

    files = [
        luau_path.replace("\\", "/"),
        project_path.replace("\\", "/"),
        rbxlx_path.replace("\\", "/"),
        clip_copy_path.replace("\\", "/"),
    ]
    return {
        "schema": 1,
        "status": "pass",
        "mode": "harness",
        "name": clip_name,
        "rig": rig,
        "weapon": weapon_name or "Sword",
        "luau_path": luau_path.replace("\\", "/"),
        "project_path": project_path.replace("\\", "/"),
        "rbxlx_path": rbxlx_path.replace("\\", "/"),
        "files": files,
        "summary": f"studio_export harness {clip_name}: wrote ReviewHarness.client.luau + default.project.json + {safe}_Review.rbxlx",
        "next_action": f"open {rbxlx_path.replace(chr(92), '/')} in Roblox Studio (R=replay, T=slow-mo)",
    }


# ---------------------------------------------------------------------------
# 3. "Send to Parallax" Roblox Studio Plugin
# ---------------------------------------------------------------------------


def _build_studio_plugin_luau(fps: int = 60) -> str:
    return f"""--!strict
-- SendToParallax.plugin.luau — Roblox Studio plugin that reads the selected R6 rig's Motor6D
-- transforms (e.g. while posing in Studio's Animation Editor) and exports exact `pose_author.py`
-- key-pose JSON (`assets/animations/<Name>.pose.json`).

local HttpService = game:GetService("HttpService")
local ReplicatedStorage = game:GetService("ReplicatedStorage")
local Selection = game:GetService("Selection")

local DEFAULT_FPS = {int(fps)}
local R6_MOTOR_MAP = {{
	Torso = "RootJoint",
	Head = "Neck",
	["Left Arm"] = "Left Shoulder",
	["Right Arm"] = "Right Shoulder",
	["Left Leg"] = "Left Hip",
	["Right Leg"] = "Right Hip",
}}

local toolbar = plugin:CreateToolbar("Parallax Anim")
local captureBtn = toolbar:CreateButton(
	"ParallaxCapturePose",
	"Capture the selected R6 rig's current Motor6D pose as a key pose",
	"rbxassetid://4458901886",
	"Capture Key Pose"
)
local exportBtn = toolbar:CreateButton(
	"ParallaxSendExport",
	"Export captured key poses (or current pose) as pose_author.py JSON",
	"rbxassetid://4458901886",
	"Send to Parallax"
)
local clearBtn = toolbar:CreateButton(
	"ParallaxClearPoses",
	"Clear captured key poses buffer",
	"rbxassetid://4458901886",
	"Clear Poses"
)

local capturedKeys: {{ any }} = {{}}

local function roundN(v: number, digits: number): number
	local m = 10 ^ digits
	return math.floor(v * m + 0.5) / m
end

local function findSelectedR6Rig(): Model?
	for _, inst in Selection:Get() do
		local model = if inst:IsA("Model") then inst else inst:FindFirstAncestorOfClass("Model")
		if model and model:FindFirstChild("HumanoidRootPart") and model:FindFirstChild("Torso") then
			return model
		end
	end
	return nil
end

local function cframeToQuatPos(cf: CFrame): {{ number }}
	local px, py, pz, r00, r01, r02, r10, r11, r12, r20, r21, r22 = cf:GetComponents()
	local tr = r00 + r11 + r22
	local qx, qy, qz, qw: number
	if tr > 0 then
		local s = math.sqrt(tr + 1.0) * 2
		qw = 0.25 * s
		qx = (r21 - r12) / s
		qy = (r02 - r20) / s
		qz = (r10 - r01) / s
	elseif r00 > r11 and r00 > r22 then
		local s = math.sqrt(1.0 + r00 - r11 - r22) * 2
		qw = (r21 - r12) / s
		qx = 0.25 * s
		qy = (r01 + r10) / s
		qz = (r02 + r20) / s
	elseif r11 > r22 then
		local s = math.sqrt(1.0 + r11 - r00 - r22) * 2
		qw = (r02 - r20) / s
		qx = (r01 + r10) / s
		qy = 0.25 * s
		qz = (r12 + r21) / s
	else
		local s = math.sqrt(1.0 + r22 - r00 - r11) * 2
		qw = (r10 - r01) / s
		qx = (r02 + r20) / s
		qy = (r12 + r21) / s
		qz = 0.25 * s
	end
	return {{
		roundN(qx, 6),
		roundN(qy, 6),
		roundN(qz, 6),
		roundN(qw, 6),
		roundN(px, 5),
		roundN(py, 5),
		roundN(pz, 5),
	}}
end

-- Convert Roblox character-space vector (+X right, +Y up, -Z forward) to Parallax stage space (+X right, +Y up, +Z forward)
local function charToStage(v: Vector3): {{ number }}
	return {{ roundN(v.X, 4), roundN(v.Y, 4), roundN(-v.Z, 4) }}
end

local function readR6KeyPose(rig: Model, frameIndex: number): {{ [string]: any }}
	local hrp = rig:FindFirstChild("HumanoidRootPart") :: BasePart
	local torso = rig:FindFirstChild("Torso") :: BasePart
	local rootInv = hrp.CFrame:Inverse()

	-- Read all 6 R6 Motor6D transforms directly
	local motorTransforms: {{ [string]: {{ number }} }} = {{}}
	local partCFrames: {{ [string]: CFrame }} = {{ HumanoidRootPart = CFrame.identity }}
	for partName, motorName in R6_MOTOR_MAP do
		local motor: Motor6D? = nil
		for _, d in rig:GetDescendants() do
			if d:IsA("Motor6D") and d.Name == motorName then
				motor = d
				break
			end
		end
		if motor then
			motorTransforms[partName] = cframeToQuatPos(motor.Transform)
		end
		local part = rig:FindFirstChild(partName)
		if part and part:IsA("BasePart") then
			partCFrames[partName] = rootInv * part.CFrame
		end
	end

	-- Compute controller-space key pose compatible with kit/anim/pose_author.py & ik_solver.py
	local torsoRel = partCFrames.Torso or (rootInv * torso.CFrame)
	local rx, ry, rz = torsoRel:ToEulerAnglesYXZ()
	local bodyPos = charToStage(torsoRel.Position)
	local body = {{
		pos = bodyPos,
		lean = roundN(-math.deg(rx), 2),
		turn = roundN(-math.deg(ry), 2),
		tilt = roundN(math.deg(rz), 2),
	}}

	local headRel = partCFrames.Head or CFrame.new(0, 1.5, 0)
	local headLook = charToStage(headRel.LookVector)
	local _, _, hRoll = headRel:ToEulerAnglesYXZ()
	local head = {{
		look = headLook,
		tilt = roundN(math.deg(hRoll), 2),
	}}

	local function readArm(partName: string): {{ [string]: any }}
		local cf = partCFrames[partName] or CFrame.identity
		local handPos = cf:PointToWorldSpace(Vector3.new(0, -1, 0))
		local aimVec = cf:VectorToWorldSpace(Vector3.new(0, -1, 0))
		return {{
			hand = charToStage(handPos),
			aim = charToStage(aimVec.Unit),
		}}
	end

	local function readFoot(partName: string, defaultX: number): {{ [string]: any }}
		local cf = partCFrames[partName]
		if not cf then
			return {{ at = {{ defaultX, 0 }}, lift = 0, turn = 0 }}
		end
		local sole = cf:PointToWorldSpace(Vector3.new(0, -1, 0))
		local _, yaw, _ = cf:ToEulerAnglesYXZ()
		return {{
			at = {{ roundN(sole.X, 4), roundN(-sole.Z, 4) }},
			lift = roundN(math.max(0, sole.Y + 3.0), 4),
			turn = roundN(-math.deg(yaw), 2),
		}}
	end

	return {{
		f = frameIndex,
		ease = "bezier",
		body = body,
		head = head,
		right_arm = readArm("Right Arm"),
		left_arm = readArm("Left Arm"),
		right_foot = readFoot("Right Leg", 0.5),
		left_foot = readFoot("Left Leg", -0.5),
		motor6d_transforms = motorTransforms,
	}}
end

captureBtn.Click:Connect(function()
	local rig = findSelectedR6Rig()
	if not rig then
		warn("[Parallax] Select an R6 rig Model (with HumanoidRootPart and Torso) first.")
		return
	end
	local frameIdx = #capturedKeys * 12
	local keyPose = readR6KeyPose(rig, frameIdx)
	table.insert(capturedKeys, keyPose)
	print(string.format("[Parallax] Captured key pose #%d (frame %d) from %s", #capturedKeys, frameIdx, rig.Name))
end)

exportBtn.Click:Connect(function()
	local rig = findSelectedR6Rig()
	if #capturedKeys == 0 then
		if not rig then
			warn("[Parallax] Select an R6 rig Model or capture key poses before exporting.")
			return
		end
		table.insert(capturedKeys, readR6KeyPose(rig, 0))
		table.insert(capturedKeys, readR6KeyPose(rig, 18))
	end

	local animName = if rig then rig.Name .. "_StudioPose" else "StudioPose"
	local payload = {{
		schema = 1,
		name = animName,
		rig = "R6",
		fps = DEFAULT_FPS,
		legs = "ik",
		keys = capturedKeys,
	}}
	local encoded = HttpService:JSONEncode(payload)

	local existing = ReplicatedStorage:FindFirstChild("ParallaxPoseExport")
	if existing then
		existing:Destroy()
	end
	local outVal = Instance.new("StringValue")
	outVal.Name = "ParallaxPoseExport"
	outVal.Value = encoded
	outVal.Parent = ReplicatedStorage

	print("PARALLAX_POSE_JSON_BEGIN")
	print(encoded)
	print("PARALLAX_POSE_JSON_END")
	print(string.format("[Parallax] Exported %d key pose(s) to ReplicatedStorage.ParallaxPoseExport (ready for pose_author.py)", #capturedKeys))
end)

clearBtn.Click:Connect(function()
	table.clear(capturedKeys)
	print("[Parallax] Cleared captured key poses.")
end)
"""


def export_studio_plugin(out_path: str, *, fps: int = 60) -> dict[str, Any]:
    """Generate the 'Send to Parallax' Roblox Studio plugin `.luau` script."""
    parent = os.path.dirname(os.path.abspath(out_path))
    if parent:
        os.makedirs(parent, exist_ok=True)
    src = _build_studio_plugin_luau(fps=int(fps))
    with open(out_path, "w", encoding="utf-8", newline="\n") as fh:
        fh.write(src)
    norm = out_path.replace("\\", "/")
    return {
        "schema": 1,
        "status": "pass",
        "mode": "plugin",
        "fps": int(fps),
        "out_path": norm,
        "files": [norm],
        "summary": f"studio_export plugin: wrote SendToParallax Studio plugin -> {norm}",
        "next_action": f"copy {norm} into your Roblox Studio Plugins folder and click 'Send to Parallax'",
    }


def _emit(payload: dict[str, Any]) -> int:
    print(json.dumps(payload, separators=(",", ":")))
    return 0 if payload.get("status") == "pass" else 1


def main(argv: list[str] | None = None) -> int:
    args = list(sys.argv[1:] if argv is None else argv)
    if not args or args[0] in ("-h", "--help"):
        print(__doc__ or "")
        return 0

    mode = args[0]
    try:
        if mode == "graph":
            if len(args) < 2 or args[1].startswith("--"):
                return _emit(
                    {
                        "schema": 1,
                        "status": "fail",
                        "mode": "graph",
                        "summary": "studio_export graph: missing <moveset.json>",
                        "next_action": "python kit/anim/studio_export.py graph <moveset.json> --out <dir>",
                    }
                )
            src = args[1]
            out_dir = _flag(args, "--out") or os.path.join("build", "animations", "studio_graph")
            name = _flag(args, "--name")
            return _emit(export_animation_graph(src, out_dir, name=name))

        if mode == "harness":
            if len(args) < 2 or args[1].startswith("--"):
                return _emit(
                    {
                        "schema": 1,
                        "status": "fail",
                        "mode": "harness",
                        "summary": "studio_export harness: missing <clip.json>",
                        "next_action": "python kit/anim/studio_export.py harness <clip.json> --out <dir>",
                    }
                )
            src = args[1]
            out_dir = _flag(args, "--out") or os.path.join("build", "animations", "studio_review")
            weapon = _flag(args, "--weapon")
            rig = _flag(args, "--rig", "R6") or "R6"
            name = _flag(args, "--name")
            return _emit(export_studio_review_harness(src, out_dir, weapon_name=weapon, rig=rig, name=name))

        if mode == "plugin":
            out_path = _flag(args, "--out") or os.path.join("build", "animations", "SendToParallax.plugin.luau")
            fps = int(_flag(args, "--fps", "60") or "60")
            return _emit(export_studio_plugin(out_path, fps=fps))

        return _emit(
            {
                "schema": 1,
                "status": "fail",
                "mode": mode,
                "summary": f"studio_export: unknown subcommand '{mode}' (expected graph | harness | plugin)",
                "next_action": "python kit/anim/studio_export.py --help",
            }
        )
    except Exception as exc:
        return _emit(
            {
                "schema": 1,
                "status": "fail",
                "mode": mode,
                "summary": f"studio_export {mode} error: {exc}",
                "next_action": "check input path and arguments",
            }
        )


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8")
    raise SystemExit(main())
