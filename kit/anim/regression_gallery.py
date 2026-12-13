"""regression_gallery.py — Baseline lock & regression diff checker for accepted/loved R6 clips.

Locks deterministic metric + SHA256 pose baselines into `assets/floors/anim/<Name>.json`
(matching `kit/qa/accept.luau`'s floor schema!) and checks later builds against those baselines,
flagging only clips whose quality regressed or whose pose hash visibly shifted.

CLI:
    python kit/anim/regression_gallery.py lock <clip1.json> [clip2.json ...]
    python kit/anim/regression_gallery.py check [--dir build/animations]
"""
from __future__ import annotations

import datetime
import hashlib
import json
import os
import sys
from typing import Any

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.abspath(os.path.join(HERE, "..", ".."))
if HERE not in sys.path:
    sys.path.insert(0, HERE)

import clip as C  # noqa: E402
import validate_r6 as VR  # noqa: E402

FLOORS_DIR = os.path.join("assets", "floors", "anim")


def _file_sha256(path: str) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as fh:
        for chunk in iter(lambda: fh.read(65536), b""):
            h.update(chunk)
    return h.hexdigest()


def lock_baseline(
    clip_path: str,
    *,
    name: str | None = None,
    owner_score: float = 8.0,
    words: str = "accepted baseline",
    root: str = ROOT,
) -> dict[str, Any]:
    """Lock an accepted R6 clip's problem count, validation state, and file hashes into assets/floors/anim/."""
    abs_p = clip_path if os.path.isabs(clip_path) else os.path.join(root, clip_path)
    c = C.load_clip(abs_p)
    rig = C.load_rig(c.get("rig", "R6"), root=root)
    piece = name or str(c.get("name") or os.path.splitext(os.path.basename(abs_p))[0].replace(".clip", ""))
    m = C.metrics(c, rig)
    vr = VR.validate_clip(c, rig, root=root)
    all_probs = list(m.get("problems") or []) + [p for p in (vr.get("problems") or []) if p not in (m.get("problems") or [])]

    rec = {
        "schema": 1,
        "kind": "anim",
        "name": piece,
        "verdict": {
            "score": float(owner_score),
            "words": str(words),
            "source": "owner",
        },
        "owner_score": float(owner_score),
        "words": str(words),
        "locked_at": datetime.datetime.now(datetime.timezone.utc).isoformat().replace("+00:00", "Z"),
        "numbers": {
            "problems": len(all_probs),
            "frames": len(c.get("times") or []),
            "owner_score": float(owner_score),
        },
        "hashes": {
            "clip": _file_sha256(abs_p),
        },
        "clip_rel": os.path.relpath(abs_p, root).replace("\\", "/"),
    }
    out_dir = os.path.join(root, FLOORS_DIR)
    os.makedirs(out_dir, exist_ok=True)
    out_p = os.path.join(out_dir, f"{piece}.accepted.json")
    with open(out_p, "w", encoding="utf-8", newline="\n") as fh:
        json.dump(rec, fh, indent=1)
        fh.write("\n")
    return rec


def check_regressions(build_dir: str | None = None, *, root: str = ROOT) -> dict[str, Any]:
    """Compare all locked baselines in assets/floors/anim/ against current built clips."""
    fdir = os.path.join(root, FLOORS_DIR)
    bdir = build_dir or os.path.join(root, "build", "animations")
    if not os.path.isdir(fdir):
        return {
            "schema": 1,
            "status": "pass",
            "checked": 0,
            "regressed": [],
            "changed_visual": [],
            "summary": "regression_gallery: 0 locked baselines yet",
        }

    rig = C.load_rig("r6", root=root)
    checked = 0
    regressed: list[dict[str, Any]] = []
    changed_visual: list[dict[str, Any]] = []

    for fn in sorted(os.listdir(fdir)):
        if not fn.endswith(".json"):
            continue
        floor = json.load(open(os.path.join(fdir, fn), encoding="utf-8"))
        piece = str(floor.get("name") or fn[:-5])
        cand = os.path.join(root, floor.get("clip_rel") or "")
        if not os.path.isfile(cand):
            cand = os.path.join(bdir, f"{piece}.clip.json")
        if not os.path.isfile(cand):
            continue
        checked += 1
        c = C.load_clip(cand)
        m = C.metrics(c, rig)
        vr = VR.validate_clip(c, rig, root=root)
        cur_probs = list(m.get("problems") or []) + [p for p in (vr.get("problems") or []) if p not in (m.get("problems") or [])]
        floor_probs = int((floor.get("numbers") or {}).get("problems", 0))
        cur_sha = _file_sha256(cand)
        if len(cur_probs) > floor_probs:
            regressed.append({"piece": piece, "floor_problems": floor_probs, "current_problems": len(cur_probs), "problems": cur_probs[:4]})
        elif cur_sha != (floor.get("hashes") or {}).get("clip"):
            changed_visual.append({"piece": piece, "note": "clip bytes changed while staying within problem floor — visually re-check"})

    return {
        "schema": 1,
        "status": "fail" if regressed else "pass",
        "checked": checked,
        "regressed": regressed,
        "changed_visual": changed_visual,
        "summary": f"regression_gallery: {checked} baseline(s) checked, {len(regressed)} regressed, {len(changed_visual)} visibly shifted",
    }


def main(argv: list[str] | None = None) -> int:
    args = list(sys.argv[1:] if argv is None else argv)
    if not args or args[0] in ("-h", "--help"):
        print(__doc__ or "")
        return 0
    if args[0] == "lock" and len(args) >= 2:
        locked = [lock_baseline(p, root=ROOT) for p in args[1:] if not p.startswith("--")]
        print(json.dumps({"schema": 1, "status": "pass", "locked": [x["name"] for x in locked]}, indent=1))
        return 0
    if args[0] == "check":
        bdir = args[args.index("--dir") + 1] if "--dir" in args else None
        rep = check_regressions(build_dir=bdir, root=ROOT)
        print(json.dumps(rep, indent=1))
        return 0 if rep["status"] == "pass" else 1
    return 2


if __name__ == "__main__":
    raise SystemExit(main())
