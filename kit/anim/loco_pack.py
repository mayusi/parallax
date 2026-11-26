"""loco_pack.py — Complete matched 10-clip locomotion pack for R6 (R6_IK.blend) and R15.

Builds a cohesive locomotion set backed by the NVIDIA MotionBricks SOMA bridge
(or analytic SOMA synthesis in Tier 0 environments without downloaded ONNX weights):
    idle, walk, run, start, stop, pivot, turnLeft, turnRight, jump, land

Every clip carries:
- Canonical R6 authoring via ``assets/rigs/R6_IK.blend`` (or calibrated CPU fallback),
  or R15 analytic 2-bone IK + floor-locked feet.
- ``foot_phase`` metadata (``left_contact``, ``right_contact``, normalized ``phase`` 0..1)
  plus footstep / jump / pivot events (``FootL``, ``FootR``, ``Takeoff``, ``Land``, ``PivotPlant``).
- Verified ``clip.metrics`` (zero foot skate/slide, zero frame pops, closed loop seams)
  and ``silhouette_gate.check_silhouette`` quality checks.

CLI:
    python kit/anim/loco_pack.py --rig R6|R15 --out <dir>
        [--clips idle,walk,...] [--backend auto|motionbricks|analytic] [--r6-backend auto|blender|cpu]
"""

from __future__ import annotations

import json
import os
import sys
from typing import Any

import numpy as np

HERE = os.path.dirname(os.path.abspath(__file__))
if HERE not in sys.path:
    sys.path.insert(0, HERE)

import clip as C  # noqa: E402
import motionbricks_bridge as MB  # noqa: E402
import silhouette_gate as SG  # noqa: E402

LOCO_SPECS: dict[str, dict[str, Any]] = {
    "idle": {
        "kind": "idle",
        "loop": True,
        "priority": "Idle",
        "speed": 0.0,
        "turn_rate": 0.0,
        "duration": 2.4,
        "entry_pose": "idle",
        "exit_pose": "idle",
    },
    "walk": {
        "kind": "walk",
        "loop": True,
        "priority": "Movement",
        "speed": 8.0,
        "turn_rate": 0.0,
        "duration": 0.80,
        "entry_pose": "walk_stride",
        "exit_pose": "walk_stride",
    },
    "run": {
        "kind": "run",
        "loop": True,
        "priority": "Movement",
        "speed": 16.0,
        "turn_rate": 0.0,
        "duration": 0.60,
        "entry_pose": "run_stride",
        "exit_pose": "run_stride",
    },
    "start": {
        "kind": "start",
        "loop": False,
        "priority": "Movement",
        "speed": 0.0,
        "target_speed": 12.0,
        "turn_rate": 0.0,
        "duration": 0.40,
        "entry_pose": "idle",
        "exit_pose": "run_stride",
    },
    "stop": {
        "kind": "stop",
        "loop": False,
        "priority": "Movement",
        "speed": 0.0,
        "target_speed": 0.0,
        "turn_rate": 0.0,
        "duration": 0.45,
        "entry_pose": "run_stride",
        "exit_pose": "idle",
    },
    "pivot": {
        "kind": "pivot",
        "loop": False,
        "priority": "Movement",
        "speed": 0.0,
        "turn_rate": 241.7,
        "duration": 0.60,
        "entry_pose": "run_stride",
        "exit_pose": "run_stride",
    },
    "turnLeft": {
        "kind": "turnLeft",
        "loop": False,
        "priority": "Movement",
        "speed": 0.0,
        "turn_rate": 225.0,
        "duration": 0.40,
        "entry_pose": "idle",
        "exit_pose": "idle",
    },
    "turnRight": {
        "kind": "turnRight",
        "loop": False,
        "priority": "Movement",
        "speed": 0.0,
        "turn_rate": -225.0,
        "duration": 0.40,
        "entry_pose": "idle",
        "exit_pose": "idle",
    },
    "jump": {
        "kind": "jump",
        "loop": False,
        "priority": "Movement",
        "speed": 0.0,
        "turn_rate": 0.0,
        "duration": 0.50,
        "entry_pose": "idle",
        "exit_pose": "airborne",
    },
    "land": {
        "kind": "land",
        "loop": False,
        "priority": "Movement",
        "speed": 0.0,
        "turn_rate": 0.0,
        "duration": 0.40,
        "entry_pose": "airborne",
        "exit_pose": "idle",
    },
}

LOCO_ORDER: tuple[str, ...] = tuple(LOCO_SPECS.keys())


def _extract_foot_phase_and_events(
    kind: str, soma_seq: dict[str, Any], n_frames: int, fps: int
) -> tuple[dict[str, Any], list[dict[str, Any]]]:
    contacts = np.asarray(soma_seq.get("foot_contacts", np.ones((n_frames, 4))), dtype=float)
    if len(contacts) != n_frames:
        idx = np.linspace(0, len(contacts) - 1, n_frames).astype(int)
        contacts = contacts[idx]

    left_c = [round(float(max(row[0], row[1])), 3) for row in contacts]
    right_c = [round(float(max(row[2], row[3])), 3) for row in contacts]
    denom = max(n_frames - 1, 1)
    phases = [round(float(i / denom), 4) for i in range(n_frames)]

    events: list[dict[str, Any]] = []
    for i in range(1, n_frames):
        t = round(i / fps, 6)
        if left_c[i] >= 0.5 and left_c[i - 1] < 0.5:
            events.append({"name": "FootL", "t": t})
        if right_c[i] >= 0.5 and right_c[i - 1] < 0.5:
            events.append({"name": "FootR", "t": t})

    if kind == "jump":
        air = next((i for i in range(n_frames) if left_c[i] < 0.5 and right_c[i] < 0.5), n_frames // 3)
        events.append({"name": "Takeoff", "t": round(air / fps, 6)})
    elif kind == "land":
        land_i = next((i for i in range(n_frames) if left_c[i] >= 0.5 or right_c[i] >= 0.5), 1)
        events.append({"name": "Land", "t": round(land_i / fps, 6)})
    elif kind == "pivot":
        events.append({"name": "PivotPlant", "t": round((n_frames // 4) / fps, 6)})

    events.sort(key=lambda e: float(e["t"]))
    return {"fps": fps, "left_contact": left_c, "right_contact": right_c, "phase": phases}, events


def _synthesize_soma_clip(
    kind: str, spec: dict[str, Any], backend: str = "auto", root: str = "."
) -> dict[str, Any]:
    runner = MB.MotionBricksONNXRunner(root=root) if backend != "analytic" else None
    seq = MB.synthesize_soma_inbetween({"kind": kind, **spec}, fps=MB.SOMA_FPS)

    # When MotionBricks ONNX weights are explicitly installed & selected, refine non-loop
    # transitions through the ONNX in-betweener conditioned on start/end context & target frames.
    if runner is not None and runner.model_path is not None and MB.ort is not None and not spec["loop"]:
        pos = seq["positions"]
        rot = seq["rotations"]
        if len(pos) >= 8:
            try:
                seq = runner.infer_segment(pos[:4], rot[:4], pos[-4:], rot[-4:], allowed_tokens=(6,))
            except Exception:
                pass
    return seq


def generate_loco_clip(
    name: str,
    rig: str = "R6",
    backend: str = "auto",
    r6_backend: str = "auto",
    root: str = ".",
) -> dict[str, Any]:
    """Generate one verified clip from the locomotion pack for ``R6`` or ``R15``."""
    if name not in LOCO_SPECS:
        raise ValueError(f"Unknown locomotion clip {name!r}; expected one of {', '.join(LOCO_ORDER)}")

    spec = LOCO_SPECS[name]
    soma_seq = _synthesize_soma_clip(spec["kind"], spec, backend=backend, root=root)
    in_place_speed = float(spec["speed"]) if spec["loop"] and float(spec["speed"]) > 0.0 else 0.0
    keep_root = not spec["loop"] and name not in ("turnLeft", "turnRight", "pivot")

    rig_up = str(rig).upper()
    if rig_up == "R6":
        clip = MB.soma_to_r6_controllers(
            soma_seq,
            name=name,
            loop=bool(spec["loop"]),
            priority=str(spec["priority"]),
            in_place_speed=in_place_speed,
            keep_root_motion=keep_root,
            backend=r6_backend,
            root=root,
        )
    elif rig_up == "R15":
        clip = MB.soma_to_r15_clip(
            soma_seq,
            name=name,
            loop=bool(spec["loop"]),
            priority=str(spec["priority"]),
            in_place_speed=in_place_speed,
            keep_root_motion=keep_root,
            root=root,
        )
    else:
        raise ValueError(f"Unsupported locomotion rig {rig!r}; expected 'R6' or 'R15'")

    n_frames = len(clip["times"])
    fps = int(round(C.clip_fps(clip)))
    foot_phase, events = _extract_foot_phase_and_events(spec["kind"], soma_seq, n_frames, fps)
    clip["foot_phase"] = foot_phase
    clip["events"] = events
    clip["locomotion"] = {
        **(clip.get("locomotion") or {}),
        "kind": spec["kind"],
        "speed": float(spec["speed"]),
        "target_speed": float(spec.get("target_speed", spec["speed"])),
        "direction": [0.0, 0.0, -1.0],
        "cycle": round(float(clip["duration"]), 4),
        "turn_rate": float(spec["turn_rate"]),
        "entry_pose": spec["entry_pose"],
        "exit_pose": spec["exit_pose"],
    }
    clip["source"] = {
        **(clip.get("source") or {}),
        "generator": "loco_pack.py",
        "backend": backend,
    }
    return clip


def build_loco_pack(
    out_dir: str,
    rig: str = "R6",
    backend: str = "auto",
    clips: list[str] | tuple[str, ...] | None = None,
    r6_backend: str = "auto",
    root: str = ".",
) -> dict[str, Any]:
    """Generate and validate the full 10-clip locomotion pack + manifest."""
    names = list(clips) if clips else list(LOCO_ORDER)
    os.makedirs(out_dir, exist_ok=True)
    rig_obj = C.load_rig(rig, root=root)

    entries: dict[str, Any] = {}
    all_problems: list[str] = []

    for name in names:
        clip = generate_loco_clip(name, rig=rig, backend=backend, r6_backend=r6_backend, root=root)
        out_path = os.path.join(out_dir, f"{name}.clip.json")
        with open(out_path, "w", encoding="utf-8") as fh:
            json.dump(clip, fh, indent=1)

        m = C.metrics(clip, rig_obj)
        sil = SG.check_silhouette(clip, rig_obj)
        probs = list(m["problems"]) + list(sil["problems"])
        if probs:
            all_problems.extend(f"{name}: {p}" for p in probs)

        entries[name] = {
            "file": out_path,
            "frames": len(clip["times"]),
            "duration": clip["duration"],
            "loop": clip["loop"],
            "locomotion": clip["locomotion"],
            "metrics_problems": m["problems"],
            "silhouette_clear": sil["best_arm_separation"],
            "silhouette_pass": sil["pass"],
            "feet": m.get("feet"),
        }

    manifest = {
        "schema": 1,
        "rig": str(rig).upper(),
        "backend": backend,
        "r6_backend": r6_backend if str(rig).upper() == "R6" else None,
        "clips": entries,
        "problems": all_problems,
        "status": "pass" if not all_problems else "fail",
    }
    manifest_path = os.path.join(out_dir, "loco_pack.manifest.json")
    with open(manifest_path, "w", encoding="utf-8") as fh:
        json.dump(manifest, fh, indent=1)
    manifest["manifest_path"] = manifest_path
    return manifest


def main(argv: list[str] | None = None) -> int:
    args = list(sys.argv[1:] if argv is None else argv)
    if "--out" not in args:
        print(json.dumps({"schema": 1, "status": "fail", "summary": "usage: loco_pack.py --rig R6|R15 --out <dir> [--clips a,b] [--backend auto|motionbricks|analytic] [--r6-backend auto|blender|cpu]"}))
        return 2

    out_dir = args[args.index("--out") + 1]
    rig = args[args.index("--rig") + 1] if "--rig" in args else "R6"
    backend = args[args.index("--backend") + 1] if "--backend" in args else "auto"
    r6_backend = args[args.index("--r6-backend") + 1] if "--r6-backend" in args else "auto"
    if "--cpu" in args:
        r6_backend = "cpu"
    clips = args[args.index("--clips") + 1].split(",") if "--clips" in args else None

    manifest = build_loco_pack(
        out_dir=out_dir,
        rig=rig,
        backend=backend,
        clips=clips,
        r6_backend=r6_backend,
    )
    print(json.dumps({"schema": 1, "status": manifest["status"], "rig": manifest["rig"], "clips": len(manifest["clips"]), "problems": manifest["problems"], "manifest": manifest["manifest_path"]}, indent=1))
    return 0 if manifest["status"] == "pass" else 1


if __name__ == "__main__":
    sys.exit(main())
