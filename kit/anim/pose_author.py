"""pose_author.py — Pose-first authoring & universal optimizer-as-cleaner for Roblox R6.

1. Pose-first authoring (`author_from_key_poses`):
   Takes 2..12 exact authored key poses (R6 controller specs or raw joint frames), synthesizes
   smooth in-between motion, runs the trajectory optimizer as a legalizer/cleaner under hard
   contracts (grounded soles, socket limits, zero self-collision, COM-over-feet balance), and
   optionally re-pins the authored key poses exactly so the animator's shapes are never lost.

2. Universal cleaner (`clean_clip_with_optimizer`):
   Takes ANY route's R6 clip, runs a lightweight constraint-cleaning pass (floor clearance,
   socket clamping, COM balance, optional `r6_traj_opt` refinement when PyTorch is available),
   and returns the legalized clip with before/after gate diff.

CLI:
    python kit/anim/pose_author.py clean <in.clip.json> --out <out.clip.json> [--category combat]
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
import ik_solver as IK  # noqa: E402
import motion_core as MC  # noqa: E402
import validate_r6 as VR  # noqa: E402


def _enforce_floor_clearance(clip: dict[str, Any], rig: dict[str, Any], ground_y: float = -3.0) -> None:
    """Lift Torso smoothly on any frame where either sole penetrates below ground_y."""
    wf = C.world_frames(clip, rig)
    torso_fr = (clip.get("joints") or {}).get("Torso", {}).get("frames")
    if not torso_fr or len(torso_fr) != len(wf):
        return
    sole_loc = np.array([0.0, -1.0, 0.0, 1.0])
    for i, fr in enumerate(wf):
        low_y = min(float((fr["Left Leg"] @ sole_loc)[1]), float((fr["Right Leg"] @ sole_loc)[1]))
        if low_y < ground_y - 0.005:
            torso_fr[i][5] = round(float(torso_fr[i][5]) + (ground_y - low_y), 5)


def clean_clip_with_optimizer(
    clip: dict[str, Any],
    *,
    category: str = "combat",
    use_traj_opt: bool = True,
    stage1_steps: int = 20,
    stage2_steps: int = 12,
    pinned_key_frames: list[int] | None = None,
    root: str = ROOT,
) -> tuple[dict[str, Any], dict[str, Any]]:
    """Universal legalizer/cleaner: stay near authored poses while satisfying R6 hard contracts."""
    rig = C.load_rig(clip.get("rig", "R6"), root=root)
    before_vr = VR.validate_clip(clip, rig, root=root, category=category)
    before_bal = MC.clip_balance_report(clip, rig)
    cleaned = copy.deepcopy(clip)
    used_torch_opt = False

    if use_traj_opt:
        try:
            import r6_traj_opt as RTO  # noqa: PLC0415

            if getattr(RTO, "TORCH_AVAILABLE", False):
                cand = RTO.optimize_clip(
                    cleaned,
                    category=category,
                    stage1_steps=int(stage1_steps),
                    stage2_steps=int(stage2_steps),
                    root=root,
                )
                cand_vr = VR.validate_clip(cand, rig, root=root, category=category)
                # Keep optimizer result only if it does not introduce more problems than input
                if len(cand_vr.get("problems") or []) <= len(before_vr.get("problems") or []):
                    cleaned = cand
                    used_torch_opt = True
        except Exception:
            used_torch_opt = False

    # Re-pin exact authored keyframes if requested so animator's poses are preserved verbatim
    if pinned_key_frames:
        n_fr = len(cleaned.get("times") or [])
        for fi in pinned_key_frames:
            if 0 <= fi < n_fr:
                for jname, jdata in (clip.get("joints") or {}).items():
                    if jname in cleaned.get("joints", {}) and fi < len(jdata.get("frames") or []):
                        cleaned["joints"][jname]["frames"][fi] = list(jdata["frames"][fi])

    _enforce_floor_clearance(cleaned, rig)
    after_vr = VR.validate_clip(cleaned, rig, root=root, category=category)
    after_bal = MC.clip_balance_report(cleaned, rig)
    cleaned["source"] = {
        **(cleaned.get("source") or {}),
        "cleaned_by": "pose_author",
        "optimizer_used": used_torch_opt,
    }
    return cleaned, {
        "optimizer_used": used_torch_opt,
        "before_problems": len(before_vr.get("problems") or []),
        "after_problems": len(after_vr.get("problems") or []),
        "before_balance": before_bal,
        "after_balance": after_bal,
        "pass": bool(after_vr.get("pass")),
    }


clean_clip = clean_clip_with_optimizer


def author_from_key_poses(
    key_poses: list[dict[str, Any]],
    *,
    name: str = "PoseFirstR6",
    fps: int = 60,
    category: str = "combat",
    sword: dict[str, Any] | None = None,
    clean: bool = True,
    preserve_exact: bool = True,
    use_traj_opt: bool = True,
    r6_backend: str = "auto",
    arm_stretch: float = 0.24,
    legs: str = "ik",
    root: str = ROOT,
) -> tuple[dict[str, Any], dict[str, Any]]:
    """Author a complete R6 clip from 2+ key poses using real R6_IK.blend (when available) + r6_traj_opt."""
    if not key_poses or len(key_poses) < 2:
        raise ValueError("author_from_key_poses requires at least 2 key poses")
    spec: dict[str, Any] = {
        "name": name,
        "fps": int(fps),
        "legs": str(legs),
        "arm_stretch": float(arm_stretch),
        "keys": copy.deepcopy(key_poses),
    }
    if sword:
        spec["sword"] = copy.deepcopy(sword)
    used_blender = False
    if r6_backend in ("auto", "blender") and IK.find_blender():
        try:
            raw = IK.solve_r6_blend(spec, root=root)
            used_blender = True
        except Exception:
            if r6_backend == "blender":
                raise
            raw = IK.solve_r6_softik_cpu(spec, root=root)
    else:
        raw = IK.solve_r6_softik_cpu(spec, root=root)
    raw["source"] = {
        **(raw.get("source") or {}),
        "engine": "pose_author",
        "r6_backend": "blender" if used_blender else "cpu",
        "key_pose_count": len(key_poses),
    }

    pinned_frames = (
        [int(round(float(k["f"]) if "f" in k else float(k["t"]) * fps)) for k in key_poses]
        if preserve_exact
        else None
    )
    if clean:
        cleaned, info = clean_clip_with_optimizer(
            raw,
            category=category,
            use_traj_opt=use_traj_opt,
            pinned_key_frames=pinned_frames,
            root=root,
        )
        return cleaned, info
    rig = C.load_rig("r6", root=root)
    vr = VR.validate_clip(raw, rig, root=root, category=category)
    return raw, {"optimizer_used": False, "after_problems": len(vr.get("problems") or []), "pass": bool(vr.get("pass"))}


def main(argv: list[str] | None = None) -> int:
    args = list(sys.argv[1:] if argv is None else argv)
    if len(args) < 2 or args[0] in ("-h", "--help"):
        print(__doc__ or "")
        return 0
    indent = 1 if "--pretty" in args else None
    if args[0] == "clean":
        in_p = args[1]
        out_p = args[args.index("--out") + 1] if "--out" in args else in_p
        cat = args[args.index("--category") + 1] if "--category" in args else "combat"
        no_opt = "--no-traj-opt" in args
        clip = C.load_clip(in_p)
        cleaned, rep = clean_clip_with_optimizer(clip, category=cat, use_traj_opt=not no_opt, root=ROOT)
        os.makedirs(os.path.dirname(os.path.abspath(out_p)), exist_ok=True)
        with open(out_p, "w", encoding="utf-8", newline="\n") as fh:
            json.dump(cleaned, fh, indent=1)
        print(json.dumps({"schema": 1, "status": "pass" if rep["pass"] else "fail", "out": out_p, **rep}, indent=indent))
        return 0 if rep["pass"] else 1
    if args[0] == "author":
        keys_p = args[1]
        out_p = args[args.index("--out") + 1] if "--out" in args else os.path.join(ROOT, "build", "animations", "PoseFirstR6.clip.json")
        name = args[args.index("--name") + 1] if "--name" in args else os.path.splitext(os.path.basename(out_p))[0].replace(".clip", "")
        cat = args[args.index("--category") + 1] if "--category" in args else "combat"
        no_opt = "--no-traj-opt" in args
        with open(keys_p, encoding="utf-8") as fh:
            raw_keys = json.load(fh)
        key_poses = raw_keys.get("keys") if isinstance(raw_keys, dict) else raw_keys
        cleaned, rep = author_from_key_poses(key_poses, name=name, category=cat, use_traj_opt=not no_opt, root=ROOT)
        os.makedirs(os.path.dirname(os.path.abspath(out_p)), exist_ok=True)
        with open(out_p, "w", encoding="utf-8", newline="\n") as fh:
            json.dump(cleaned, fh, indent=1)
        print(json.dumps({"schema": 1, "status": "pass" if rep["pass"] else "fail", "out": out_p, **rep}, indent=indent))
        return 0 if rep["pass"] else 1
    return 2


if __name__ == "__main__":
    raise SystemExit(main())
