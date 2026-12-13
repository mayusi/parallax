"""doctor.py — `kit anim doctor`: comprehensive local readiness, tier, and VETLOG audit.

Reports every animation engine, required Python packages, Blender binary, local vision/neural
model caches, VETLOG vetting/commercial clearance status, and active tier labels.

CLI:
    python kit/anim/doctor.py [--json]
"""
from __future__ import annotations

import importlib.util
import json
import os
import sys
from typing import Any

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.abspath(os.path.join(HERE, "..", ".."))
if HERE not in sys.path:
    sys.path.insert(0, HERE)

import blend_mirror as BM  # noqa: E402
import vet_gate as VG  # noqa: E402


def _has_pkg(mod_name: str) -> bool:
    try:
        return importlib.util.find_spec(mod_name) is not None
    except Exception:
        return False


def _find_siglip2_local() -> str | None:
    home = os.path.expanduser("~")
    candidates = [
        os.path.join(home, ".cache", "roblox-kit", "models", "siglip2-base-patch16-224"),
        os.path.join(home, ".cache", "huggingface", "hub", "models--google--siglip2-base-patch16-224"),
    ]
    for p in candidates:
        if os.path.isdir(p):
            for dirpath, _, files in os.walk(p):
                if any(f.endswith(".safetensors") for f in files):
                    return dirpath
    return None


def _find_motionbricks_onnx() -> str | None:
    env_p = os.environ.get("PARALLAX_MOTIONBRICKS_ONNX")
    if env_p and os.path.isfile(env_p):
        return env_p
    p = os.path.join(os.path.expanduser("~"), ".cache", "parallax", "motionbricks", "mmm_v6_soma_fp32.onnx")
    return p if os.path.isfile(p) else None


def run_doctor(root: str = ROOT) -> dict[str, Any]:
    """Inspect all local animation tools, packages, models, and VETLOG statuses."""
    pkgs = {
        "numpy": _has_pkg("numpy"),
        "scipy": _has_pkg("scipy"),
        "PIL": _has_pkg("PIL"),
        "mujoco": _has_pkg("mujoco"),
        "torch": _has_pkg("torch"),
        "onnxruntime": _has_pkg("onnxruntime"),
        "transformers": _has_pkg("transformers"),
        "mediapipe": _has_pkg("mediapipe"),
    }
    blender = BM.find_blender()
    rig_blend = os.path.join(root, "assets", "rigs", "R6_IK.blend")
    siglip2_dir = _find_siglip2_local()
    mb_onnx = _find_motionbricks_onnx()

    hy_ready = False
    try:
        import hymotion_bridge as HB  # noqa: PLC0415

        hy_ready = bool(HB.check_environment().get("ready"))
    except Exception:
        hy_ready = False

    gv_ready = False
    try:
        import gvhmr_bridge as GB  # noqa: PLC0415

        gv_ready = bool(GB.check_environment().get("ready"))
    except Exception:
        gv_ready = False

    engines_cfg = [
        ("proc_blade", pkgs["numpy"] and pkgs["scipy"], "tier0_procedural", [] if (pkgs["numpy"] and pkgs["scipy"]) else ["numpy/scipy"]),
        ("proc_strike", pkgs["numpy"] and pkgs["scipy"], "tier0_procedural", [] if (pkgs["numpy"] and pkgs["scipy"]) else ["numpy/scipy"]),
        ("proc_kick", pkgs["numpy"] and pkgs["scipy"], "tier0_procedural", [] if (pkgs["numpy"] and pkgs["scipy"]) else ["numpy/scipy"]),
        ("proc_react", pkgs["mujoco"], "tier0_procedural", [] if pkgs["mujoco"] else ["mujoco"]),
        ("proc_air", pkgs["numpy"] and pkgs["scipy"], "tier0_procedural", [] if (pkgs["numpy"] and pkgs["scipy"]) else ["numpy/scipy"]),
        ("gesture_synth", pkgs["numpy"] and pkgs["scipy"], "tier0_procedural", []),
        ("action_director", pkgs["numpy"] and os.path.isfile(rig_blend), "tier1_local_ik_opt", [] if os.path.isfile(rig_blend) else ["assets/rigs/R6_IK.blend"]),
        ("r6_traj_opt", pkgs["torch"], "tier1_local_ik_opt", [] if pkgs["torch"] else ["torch"]),
        ("pose_author", pkgs["numpy"], "tier1_local_ik_opt", []),
        ("footsteps_first", pkgs["numpy"], "tier1_local_ik_opt", []),
        ("motionbricks", bool(mb_onnx and pkgs["onnxruntime"]), "tier2_local_neural" if (mb_onnx and pkgs["onnxruntime"]) else "tier0_offline_fallback", ([] if mb_onnx else ["mmm_v6_soma_fp32.onnx"]) + ([] if pkgs["onnxruntime"] else ["onnxruntime"])),
        ("video_mocap", pkgs["mediapipe"], "tier2_local_vision", [] if pkgs["mediapipe"] else ["mediapipe"]),
        ("siglip2", bool(siglip2_dir and pkgs["transformers"] and pkgs["torch"]), "tier2_local_vision", [] if siglip2_dir else ["siglip2 local cache"]),
        ("hymotion", hy_ready, "parked_research", [] if hy_ready else ["HY-Motion-1.0-Lite cache"]),
        ("gvhmr", gv_ready, "parked_research", [] if gv_ready else ["GVHMR + SMPL_NEUTRAL.pkl (non-commercial)"]),
    ]

    engines_out: dict[str, Any] = {}
    warnings: list[str] = []
    for name, present, active_tier, missing in engines_cfg:
        vg = VG.check_engine_vetted(name, root=root)
        usable = bool(present and vg["allowed"])
        engines_out[name] = {
            "present": bool(present),
            "vetted": bool(vg["vetted"]),
            "allowed_by_vet_gate": bool(vg["allowed"]),
            "commercial_ok": bool(vg["commercial_ok"]),
            "vet_status": vg["vet_status"],
            "active_tier": active_tier,
            "usable": usable,
            "missing": missing,
            **({"license": vg["license"]} if vg.get("license") else {}),
        }
        if not vg["vetted"]:
            warnings.append(f"{name}: missing VETLOG.md entry")
        elif vg["vet_status"] == "parked_blocked":
            warnings.append(f"{name}: parked by VETLOG ({vg.get('license', 'license restricted')})")

    ready_core = all(engines_out[k]["usable"] for k in ("proc_blade", "action_director", "gesture_synth"))
    return {
        "schema": 1,
        "status": "pass" if ready_core else "fail",
        "blender": {"present": bool(blender), "path": blender},
        "r6_rig_blend": os.path.isfile(rig_blend),
        "packages": pkgs,
        "local_models": {
            "siglip2": siglip2_dir,
            "motionbricks_onnx": mb_onnx,
        },
        "engines": engines_out,
        "warnings": warnings,
        "summary": (
            f"anim doctor: {sum(1 for e in engines_out.values() if e['usable'])}/{len(engines_out)} engine(s) usable, "
            f"blender={'ok' if blender else 'missing'}, "
            f"{sum(1 for e in engines_out.values() if e['vet_status'] == 'parked_blocked')} parked"
        ),
    }


def main(argv: list[str] | None = None) -> int:
    args = list(sys.argv[1:] if argv is None else argv)
    if args and args[0] in ("-h", "--help"):
        print(__doc__ or "")
        return 0
    rep = run_doctor(ROOT)
    indent = 1 if "--pretty" in args else None
    print(json.dumps(rep, indent=indent))
    return 0 if rep["status"] == "pass" else 1


if __name__ == "__main__":
    raise SystemExit(main())
