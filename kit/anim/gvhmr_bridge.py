"""gvhmr_bridge.py — World-grounded GVHMR video-to-SMPL bridge for Parallax R6/R15.

Integrates `zju3dv/GVHMR` (Gravity-View Human Motion Recovery) using SimpleVO (`-s`)
to extract drift-free 3D world-grounded human motion (`hmr4d_results.pt`) from
in-the-wild moving-camera videos without requiring Linux-only DPVO CUDA extensions,
then retargets cleanly to Roblox R6/R15 via `smpl_retarget.py`.

CLI:
    python kit/anim/gvhmr_bridge.py check
    python kit/anim/gvhmr_bridge.py retarget <hmr4d_results.pt> --out <clip.json> [--rig R6|R15] [--fps 30]
    python kit/anim/gvhmr_bridge.py video <input.mp4> --out <clip.json> [--rig R6|R15] [--static-cam]
"""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
import tempfile
from typing import Any

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.abspath(os.path.join(HERE, "..", ".."))
if HERE not in sys.path:
    sys.path.insert(0, HERE)

import clip as C  # noqa: E402
import smpl_retarget as SR  # noqa: E402
import stylize_r6 as ST  # noqa: E402


def _rig_root(root: str | None, rig_name: str = "R6") -> str:
    base = root or ROOT
    return base if os.path.isfile(C.rig_path(rig_name, base)) else ROOT

GVHMR_REPO_URL = "https://github.com/zju3dv/GVHMR.git"


def default_cache_dir() -> str:
    return os.environ.get("PARALLAX_GVHMR_DIR") or os.path.join(
        os.path.expanduser("~"), ".cache", "parallax", "gvhmr"
    )


def _gpu_info() -> dict[str, Any]:
    try:
        import torch  # noqa: PLC0415

        avail = bool(torch.cuda.is_available())
        return {
            "cuda": avail,
            "device": torch.cuda.get_device_name(0) if avail else None,
        }
    except Exception:
        return {"cuda": False, "device": None}


def check_environment(cache_dir: str | None = None) -> dict[str, Any]:
    """Check whether GVHMR repo, checkpoints, SMPL model, and CUDA GPU are available."""
    cdir = os.path.abspath(cache_dir or default_cache_dir())
    repo_dir = os.path.join(cdir, "GVHMR")
    demo_py = os.path.join(repo_dir, "tools", "demo", "demo.py")
    ckpt_root = os.path.join(repo_dir, "inputs", "checkpoints")
    expected_ckpts = {
        "gvhmr": os.path.join(ckpt_root, "gvhmr", "gvhmr_siga24_release.ckpt"),
        "hmr2": os.path.join(ckpt_root, "hmr2", "epoch=10-step=25000.ckpt"),
        "vitpose": os.path.join(ckpt_root, "vitpose", "vitpose-h-multi-coco.pth"),
        "yolo": os.path.join(ckpt_root, "yolo", "yolov8x.pt"),
        "smpl": os.path.join(ckpt_root, "body_models", "smpl", "SMPL_NEUTRAL.pkl"),
    }
    present = {k: os.path.isfile(p) for k, p in expected_ckpts.items()}
    gpu = _gpu_info()
    ready = bool(gpu["cuda"] and os.path.isfile(demo_py) and all(present.values()))
    return {
        "schema": 1,
        "engine": "gvhmr-simplevo",
        "cache_dir": cdir,
        "repo_dir": repo_dir,
        "repo_present": os.path.isfile(demo_py),
        "checkpoints": present,
        "gpu": gpu,
        "ready": ready,
        "missing_checkpoints": [k for k, ok in present.items() if not ok],
        "notes": "Uses SimpleVO (-s) on Windows to avoid DPVO CUDA/Linux build requirements.",
    }


def run_gvhmr_video(
    video_path: str,
    out_dir: str,
    static_cam: bool = False,
    cache_dir: str | None = None,
    allow_research: bool | None = None,
) -> dict[str, Any]:
    """Run GVHMR SimpleVO demo inference on `video_path` and locate `hmr4d_results.pt`."""
    import vet_gate as VG  # noqa: PLC0415

    vg = VG.check_engine_vetted("gvhmr", allow_research=allow_research, root=ROOT)
    if not vg["allowed"]:
        return {
            "schema": 1,
            "status": "blocked_vet_gate",
            "reason": vg["reason"],
            "vet_gate": vg,
        }
    env = check_environment(cache_dir)
    if not env["ready"]:
        return {
            "schema": 1,
            "status": "unavailable",
            "reason": "GVHMR repo/checkpoints not ready locally",
            "env": env,
        }
    os.makedirs(out_dir, exist_ok=True)
    demo_py = os.path.join(env["repo_dir"], "tools", "demo", "demo.py")
    cmd = [sys.executable, demo_py, f"--video={os.path.abspath(video_path)}", f"--output_root={os.path.abspath(out_dir)}"]
    if static_cam or True:
        # Always pass -s (SimpleVO / static) on Windows to avoid missing DPVO extension
        cmd.append("-s")
    proc = subprocess.run(cmd, cwd=env["repo_dir"], capture_output=True, text=True)
    pt_path = None
    for dirpath, _, files in os.walk(out_dir):
        if "hmr4d_results.pt" in files:
            pt_path = os.path.join(dirpath, "hmr4d_results.pt")
            break
    if proc.returncode != 0 or not pt_path:
        return {
            "schema": 1,
            "status": "fail",
            "exit": proc.returncode,
            "reason": (proc.stderr or proc.stdout or "GVHMR failed").strip()[-300:],
        }
    return {"schema": 1, "status": "pass", "pt_path": pt_path}


def convert_hmr4d_to_clip(
    pt_path: str,
    out_clip: str,
    rig: str = "R6",
    fps: float = 30.0,
    preset: str | None = "action",
    name: str | None = None,
    backend: str = "auto",
    root: str = ROOT,
) -> dict[str, Any]:
    """Convert GVHMR `hmr4d_results.pt` (or `.npz`/`.json`) into a grounded R6/R15 clip."""
    motion = SR.load_smpl_motion(pt_path)
    clip_name = name or os.path.splitext(os.path.basename(out_clip))[0].replace(".clip", "")
    rig_root = _rig_root(root, rig)
    clip = SR.retarget_smpl_to_clip(
        motion,
        rig=rig,
        fps=float(motion.get("fps", fps)),
        name=clip_name,
        backend=backend,
        root=rig_root,
    )
    if preset:
        clip = ST.stylize_clip(clip, preset=preset, rig=rig, root=rig_root)
    if str(rig).upper() == "R6":
        r6_rig = C.load_rig("R6", root=_rig_root(root, "R6"))
        SR.clamp_r6_arm_sockets(clip, r6_rig, max_detach=0.26)
        SR.clamp_r6_leg_sockets(clip, r6_rig, max_detach=0.52)
    clip["source"] = {
        **(clip.get("source") or {}),
        "engine": "gvhmr",
        "pt_file": os.path.basename(pt_path),
    }
    os.makedirs(os.path.dirname(os.path.abspath(out_clip)), exist_ok=True)
    with open(out_clip, "w", encoding="utf-8") as fh:
        json.dump(clip, fh, indent=1)
    return {
        "schema": 1,
        "status": "pass",
        "out": out_clip,
        "rig": clip.get("rig", rig),
        "frames": len(clip.get("times") or []),
        "engine": "gvhmr",
    }


def main(argv: list[str] | None = None) -> int:
    args = list(sys.argv[1:] if argv is None else argv)
    if not args or "--help" in args or "-h" in args:
        print(__doc__)
        return 0
    sub = args[0]
    if sub == "check":
        cdir = args[args.index("--cache-dir") + 1] if "--cache-dir" in args else None
        print(json.dumps(check_environment(cdir), indent=1))
        return 0
    if sub == "retarget":
        if len(args) < 2 or "--out" not in args:
            print(json.dumps({"schema": 1, "status": "fail", "summary": "usage: gvhmr_bridge.py retarget <hmr4d_results.pt> --out <clip.json>"}))
            return 2
        pt_path = args[1]
        out_path = args[args.index("--out") + 1]
        rig = args[args.index("--rig") + 1] if "--rig" in args else "R6"
        fps = float(args[args.index("--fps") + 1]) if "--fps" in args else 30.0
        preset = None if "--no-stylize" in args else (args[args.index("--preset") + 1] if "--preset" in args else "action")
        backend = "cpu" if "--cpu" in args else "auto"
        rep = convert_hmr4d_to_clip(pt_path, out_path, rig=rig, fps=fps, preset=preset, backend=backend)
        print(json.dumps(rep, indent=1))
        return 0 if rep.get("status") == "pass" else 1
    if sub == "video":
        if len(args) < 2 or "--out" not in args:
            print(json.dumps({"schema": 1, "status": "fail", "summary": "usage: gvhmr_bridge.py video <input.mp4> --out <clip.json>"}))
            return 2
        v_path = args[1]
        out_path = args[args.index("--out") + 1]
        rig = args[args.index("--rig") + 1] if "--rig" in args else "R6"
        tmp = tempfile.mkdtemp(prefix="gvhmr_")
        try:
            g_rep = run_gvhmr_video(v_path, tmp, static_cam="--static-cam" in args)
            if g_rep.get("status") != "pass":
                print(json.dumps(g_rep, indent=1))
                return 1
            rep = convert_hmr4d_to_clip(g_rep["pt_path"], out_path, rig=rig)
            print(json.dumps(rep, indent=1))
            return 0 if rep.get("status") == "pass" else 1
        finally:
            shutil.rmtree(tmp, ignore_errors=True)

    print(json.dumps({"schema": 1, "status": "fail", "summary": f"unknown subcommand {sub!r}"}))
    return 2


if __name__ == "__main__":
    sys.exit(main())
