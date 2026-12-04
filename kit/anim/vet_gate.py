"""vet_gate.py — Hard VETLOG.md compliance & commercial-license gate for animation engines.

Ensures no external model or third-party animation engine runs without a VETLOG.md row and
commercial clearance (or explicit owner research opt-in when an engine is parked for license
reasons such as SMPL non-commercial or Tencent territory limits).

CLI:
    python kit/anim/vet_gate.py check <engine> [--allow-research]
    python kit/anim/vet_gate.py list
"""
from __future__ import annotations

import json
import os
import re
import sys
from typing import Any

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.abspath(os.path.join(HERE, "..", ".."))

# Built-in first-party Parallax Python/R6 procedural & solver engines require no third-party weights
BUILTIN_ENGINES: dict[str, dict[str, Any]] = {
    "proc_blade": {"tier": "tier0_procedural", "commercial_ok": True, "vet_status": "builtin"},
    "proc_strike": {"tier": "tier0_procedural", "commercial_ok": True, "vet_status": "builtin"},
    "proc_kick": {"tier": "tier0_procedural", "commercial_ok": True, "vet_status": "builtin"},
    "proc_react": {"tier": "tier0_procedural", "commercial_ok": True, "vet_status": "builtin"},
    "proc_air": {"tier": "tier0_procedural", "commercial_ok": True, "vet_status": "builtin"},
    "proc_gait": {"tier": "tier0_procedural", "commercial_ok": True, "vet_status": "builtin"},
    "gesture_synth": {"tier": "tier0_procedural", "commercial_ok": True, "vet_status": "builtin"},
    "direct": {"tier": "tier1_local_ik_opt", "commercial_ok": True, "vet_status": "builtin"},
    "action_director": {"tier": "tier1_local_ik_opt", "commercial_ok": True, "vet_status": "builtin"},
    "traj-opt": {"tier": "tier1_local_ik_opt", "commercial_ok": True, "vet_status": "builtin"},
    "r6_traj_opt": {"tier": "tier1_local_ik_opt", "commercial_ok": True, "vet_status": "builtin"},
    "sync_pair": {"tier": "tier1_local_ik_opt", "commercial_ok": True, "vet_status": "builtin"},
    "loco_pack": {"tier": "tier0_procedural", "commercial_ok": True, "vet_status": "builtin"},
    "pose_author": {"tier": "tier1_local_ik_opt", "commercial_ok": True, "vet_status": "builtin"},
    "footsteps_first": {"tier": "tier1_local_ik_opt", "commercial_ok": True, "vet_status": "builtin"},
}

# External model engines mapped to their VETLOG search tokens and default policy
EXTERNAL_ENGINES: dict[str, dict[str, Any]] = {
    "motionbricks": {
        "vetlog_token": "NVIDIA MotionBricks",
        "tier": "tier2_local_neural",
        "default_commercial_ok": True,
    },
    "video_mocap": {
        "vetlog_token": "video_mocap.py",
        "tier": "tier2_local_vision",
        "default_commercial_ok": True,
    },
    "siglip2": {
        "vetlog_token": "SigLIP 2",
        "tier": "tier2_local_vision",
        "default_commercial_ok": True,
    },
    "dinov2": {
        "vetlog_token": "DINOv2 with registers",
        "tier": "tier2_local_vision",
        "default_commercial_ok": True,
    },
    "hymotion": {
        "vetlog_token": "HY-Motion 1.0 Lite",
        "tier": "parked_research",
        "default_commercial_ok": False,
    },
    "gvhmr": {
        "vetlog_token": "GVHMR",
        "tier": "parked_research",
        "default_commercial_ok": False,
    },
}

_ALIASES = {
    "hy-motion": "hymotion",
    "hy-motion-1.0-lite": "hymotion",
    "gvhmr-simplevo": "gvhmr",
    "motion_bricks": "motionbricks",
    "fp_weapon": "proc_blade",
    "traj_opt": "traj-opt",
}


def normalize_engine(engine: str) -> str:
    tok = str(engine or "").strip().lower()
    return _ALIASES.get(tok, tok)


def parse_vetlog_rows(root: str = ROOT) -> list[dict[str, str]]:
    """Parse markdown table rows from VETLOG.md."""
    vpath = os.path.join(root or ROOT, "VETLOG.md")
    if not os.path.isfile(vpath):
        return []
    rows: list[dict[str, str]] = []
    with open(vpath, encoding="utf-8", errors="ignore") as fh:
        for line in fh:
            s = line.strip()
            if not s.startswith("|") or s.startswith("|---") or s.startswith("| Date "):
                continue
            cols = [c.strip() for c in s.strip("|").split("|")]
            if len(cols) >= 7:
                rows.append({
                    "date": cols[0],
                    "what": cols[1],
                    "source1": cols[2],
                    "source2": cols[3],
                    "hash": cols[4],
                    "license": cols[5],
                    "decision": cols[6],
                })
    return rows


def check_engine_vetted(
    engine: str,
    *,
    allow_research: bool | None = None,
    root: str = ROOT,
) -> dict[str, Any]:
    """Verify an animation engine has a valid VETLOG.md row and commercial clearance."""
    eng = normalize_engine(engine)
    opt_in = (
        bool(allow_research)
        if allow_research is not None
        else os.environ.get("PARALLAX_ALLOW_RESEARCH_MODELS") == "1"
    )

    if eng in BUILTIN_ENGINES:
        meta = BUILTIN_ENGINES[eng]
        return {
            "schema": 1,
            "engine": eng,
            "allowed": True,
            "vetted": True,
            "commercial_ok": True,
            "tier": meta["tier"],
            "vet_status": "builtin",
            "reason": "First-party Parallax procedural/IK engine (no external weights).",
        }

    ext = EXTERNAL_ENGINES.get(eng)
    rows = parse_vetlog_rows(root)
    token = ext["vetlog_token"] if ext else eng
    matched = [r for r in rows if token.lower() in r["what"].lower()]

    if not matched:
        return {
            "schema": 1,
            "engine": eng,
            "allowed": False,
            "vetted": False,
            "commercial_ok": False,
            "tier": ext["tier"] if ext else "unvetted",
            "vet_status": "missing_vetlog_row",
            "reason": f"Engine '{eng}' has no row in VETLOG.md — refusing to run until vetted.",
            "next_action": "Add a double-vetted entry to VETLOG.md before enabling this engine.",
        }

    row = matched[-1]
    dec_up = row["decision"].upper()
    lic_up = row["license"].upper()
    is_rejected = "REJECT" in dec_up
    is_parked = any(k in dec_up for k in ("PARKED", "BLOCKED_COMMERCIAL", "PRIVATE_OPT_IN", "NON-COMMERCIAL"))
    is_noncommercial = ("NON-COMMERCIAL" in lic_up) or ("BLOCKED_COMMERCIAL" in dec_up)
    commercial_ok = not (is_rejected or is_parked or is_noncommercial)

    if is_rejected:
        return {
            "schema": 1,
            "engine": eng,
            "allowed": False,
            "vetted": True,
            "commercial_ok": False,
            "tier": ext["tier"] if ext else "rejected",
            "vet_status": "rejected",
            "license": row["license"],
            "decision": row["decision"],
            "reason": f"Engine '{eng}' was explicitly REJECTED in VETLOG.md ({row['decision']}).",
        }

    if is_parked:
        allowed = bool(opt_in)
        return {
            "schema": 1,
            "engine": eng,
            "allowed": allowed,
            "vetted": True,
            "commercial_ok": False,
            "tier": "parked_research",
            "vet_status": "parked_research_opt_in" if allowed else "parked_blocked",
            "license": row["license"],
            "decision": row["decision"],
            "reason": (
                f"Engine '{eng}' enabled via explicit research opt-in (NOT cleared for commercial shipping: {row['license']})."
                if allowed
                else f"Engine '{eng}' is PARKED in VETLOG.md ({row['license']}); pass --allow-research or set PARALLAX_ALLOW_RESEARCH_MODELS=1 for private experiments only."
            ),
        }

    return {
        "schema": 1,
        "engine": eng,
        "allowed": True,
        "vetted": True,
        "commercial_ok": commercial_ok,
        "tier": ext["tier"] if ext else "tier2_local_neural",
        "vet_status": "vetted_ok",
        "license": row["license"],
        "decision": row["decision"],
        "reason": f"Engine '{eng}' vetted in VETLOG.md ({row['date']}).",
    }


def list_all(root: str = ROOT) -> dict[str, Any]:
    engines = sorted(set(BUILTIN_ENGINES) | set(EXTERNAL_ENGINES))
    return {
        "schema": 1,
        "engines": {e: check_engine_vetted(e, root=root) for e in engines},
    }


def main(argv: list[str] | None = None) -> int:
    args = list(sys.argv[1:] if argv is None else argv)
    if not args or args[0] in ("-h", "--help"):
        print(__doc__ or "")
        return 0
    if args[0] == "list":
        print(json.dumps(list_all(ROOT), indent=1))
        return 0
    if args[0] == "check" and len(args) >= 2:
        allow_r = "--allow-research" in args
        rep = check_engine_vetted(args[1], allow_research=allow_r, root=ROOT)
        print(json.dumps(rep, indent=1))
        return 0 if rep["allowed"] else 1
    print(json.dumps({"schema": 1, "status": "fail", "summary": "usage: vet_gate.py check <engine> [--allow-research] | list"}))
    return 2


if __name__ == "__main__":
    raise SystemExit(main())
