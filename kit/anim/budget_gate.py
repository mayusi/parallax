"""budget_gate.py — Animation performance budget gate & error-bounded key reduction.

Checks per-clip runtime budgets (key count, serialized size, track count, duration) and reports
error-bounded key reduction metrics from `motion_core.reduce_keys`.

CLI:
    python kit/anim/budget_gate.py <clip.json> [--max-keys 900] [--max-bytes 2500000]
"""
from __future__ import annotations

import json
import os
import sys
from typing import Any

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.abspath(os.path.join(HERE, "..", ".."))
if HERE not in sys.path:
    sys.path.insert(0, HERE)

import clip as C  # noqa: E402
import motion_core as MC  # noqa: E402

DEFAULT_BUDGET = {
    "max_keys": 900,
    "max_bytes": 2_500_000,
    "max_tracks": 16,
    "max_duration_s": 15.0,
}


def check_budget(
    clip_or_path: str | dict[str, Any],
    *,
    max_keys: int = DEFAULT_BUDGET["max_keys"],
    max_bytes: int = DEFAULT_BUDGET["max_bytes"],
    max_tracks: int = DEFAULT_BUDGET["max_tracks"],
    max_duration_s: float = DEFAULT_BUDGET["max_duration_s"],
    compute_reduction: bool = True,
) -> dict[str, Any]:
    """Audit a clip against performance budgets and compute error-bounded key reduction stats."""
    if isinstance(clip_or_path, str):
        clip = C.load_clip(clip_or_path)
        byte_size = os.path.getsize(clip_or_path) if os.path.isfile(clip_or_path) else len(json.dumps(clip).encode("utf-8"))
    else:
        clip = clip_or_path
        byte_size = len(json.dumps(clip).encode("utf-8"))

    n_keys = len(clip.get("times") or [])
    joints = clip.get("joints") or {}
    n_tracks = len(joints) + (1 if isinstance(clip.get("root"), list) else 0)
    dur_s = float((clip.get("times") or [0.0])[-1]) if n_keys else 0.0

    problems: list[str] = []
    if n_keys > max_keys:
        problems.append(f"BUDGET_KEYS: {n_keys} keys > max {max_keys}")
    if byte_size > max_bytes:
        problems.append(f"BUDGET_BYTES: {byte_size} bytes > max {max_bytes}")
    if n_tracks > max_tracks:
        problems.append(f"BUDGET_TRACKS: {n_tracks} tracks > max {max_tracks}")
    if dur_s > max_duration_s:
        problems.append(f"BUDGET_DURATION: {dur_s:.2f}s > max {max_duration_s:.2f}s")

    reduction = MC.reduce_keys(clip, max_deg=0.5, max_pos=0.008) if compute_reduction else None
    passed = len(problems) == 0
    return {
        "schema": 1,
        "status": "pass" if passed else "fail",
        "pass": passed,
        "name": clip.get("name"),
        "metrics": {
            "keys": n_keys,
            "bytes": byte_size,
            "tracks": n_tracks,
            "duration_s": round(dur_s, 3),
        },
        "limits": {
            "max_keys": max_keys,
            "max_bytes": max_bytes,
            "max_tracks": max_tracks,
            "max_duration_s": max_duration_s,
        },
        "key_reduction": reduction,
        "problems": problems,
        "summary": (
            f"budget_gate {clip.get('name')}: PASS ({n_keys} keys, {byte_size // 1024} KB, {n_tracks} tracks)"
            if passed
            else f"budget_gate {clip.get('name')}: FAIL ({'; '.join(problems)})"
        ),
    }


def main(argv: list[str] | None = None) -> int:
    args = list(sys.argv[1:] if argv is None else argv)
    if not args or args[0] in ("-h", "--help"):
        print(__doc__ or "")
        return 0
    indent = 1 if "--pretty" in args else None
    clip_p = args[0]
    mk = int(args[args.index("--max-keys") + 1]) if "--max-keys" in args else DEFAULT_BUDGET["max_keys"]
    mb = int(args[args.index("--max-bytes") + 1]) if "--max-bytes" in args else DEFAULT_BUDGET["max_bytes"]
    rep = check_budget(clip_p, max_keys=mk, max_bytes=mb)
    print(json.dumps(rep, indent=indent))
    return 0 if rep["pass"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
