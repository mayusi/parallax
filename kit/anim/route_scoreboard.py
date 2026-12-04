"""route_scoreboard.py — `kit anim scoreboard`: per-engine owner verdict scoreboard & revisit list.

Tracks real owner ratings over time per animation route/engine:
  - Routes averaging >= 7.0 become recommended defaults
  - Routes averaging <= 4.0 over >= 3 verdicts are flagged as retire candidates
  - Moves scored 4..6 are surfaced in the session revisit list

CLI:
    python kit/anim/route_scoreboard.py [--json]
"""
from __future__ import annotations

import json
import os
import sys
from collections import defaultdict
from typing import Any

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.abspath(os.path.join(HERE, "..", ".."))


def _read_json(path: str, default: Any) -> Any:
    if not os.path.isfile(path):
        return default
    try:
        with open(path, encoding="utf-8") as fh:
            return json.load(fh)
    except (OSError, ValueError):
        return default


def build_scoreboard(root: str = ROOT) -> dict[str, Any]:
    """Compute per-engine scoreboard + revisit list from owner verdicts, keepers, and rejections."""
    verdicts_doc = _read_json(os.path.join(root, "assets", "animations", "verdicts.json"), {})
    rejected_doc = _read_json(os.path.join(root, "assets", "animations", "calibration", "rejected_routes.json"), {})
    keepers_doc = _read_json(os.path.join(root, "assets", "animations", "calibration", "accepted_keepers.json"), {})

    # Collect per-piece route metadata from built clips if present
    piece_route: dict[str, str] = {}
    build_dir = os.path.join(root, "build", "animations")
    if os.path.isdir(build_dir):
        for fn in os.listdir(build_dir):
            if fn.endswith(".clip.json"):
                stem = fn[:-len(".clip.json")]
                try:
                    src = json.load(open(os.path.join(build_dir, fn), encoding="utf-8")).get("source") or {}
                    rt = str(src.get("engine") or src.get("kind") or "unknown")
                    piece_route[stem.lower()] = rt
                except (OSError, ValueError):
                    pass

    entries: list[dict[str, Any]] = []
    seen: set[tuple[str, float, str]] = set()

    for r in rejected_doc.get("rejected") or []:
        if not isinstance(r, dict) or r.get("score") is None:
            continue
        p = str(r.get("piece") or "")
        sc = float(r["score"])
        rt = str(r.get("route") or piece_route.get(p.lower()) or "unknown")
        key = (p.lower(), sc, rt)
        if key not in seen:
            seen.add(key)
            entries.append({"piece": p, "score": sc, "route": rt, "words": str(r.get("words") or "")})

    for k in keepers_doc.get("keepers") or []:
        if not isinstance(k, dict) or k.get("score") is None:
            continue
        p = str(k.get("piece") or "")
        sc = float(k["score"])
        rt = str(k.get("route") or piece_route.get(p.lower()) or "unknown")
        key = (p.lower(), sc, rt)
        if key not in seen:
            seen.add(key)
            entries.append({"piece": p, "score": sc, "route": rt, "words": ""})

    word_to_score = {"loved": 9.0, "good": 7.5, "ok": 5.5, "bad": 3.0, "horrible": 1.5}
    raw_verdicts = verdicts_doc.get("pieces") or verdicts_doc.get("verdicts") or []
    if isinstance(raw_verdicts, dict):
        for piece_name, v_list in raw_verdicts.items():
            if not isinstance(v_list, list):
                continue
            for row in v_list:
                if not isinstance(row, dict):
                    continue
                sc_raw = row.get("score")
                if sc_raw is None:
                    sc_raw = word_to_score.get(str(row.get("verdict") or "").strip().lower())
                if sc_raw is None:
                    continue
                sc = float(sc_raw)
                rt = str(row.get("route") or row.get("engine") or piece_route.get(str(piece_name).lower()) or "unknown")
                key = (str(piece_name).lower(), sc, rt)
                if key not in seen:
                    seen.add(key)
                    entries.append({"piece": str(piece_name), "score": sc, "route": rt, "words": str(row.get("note") or row.get("words") or "")})
    elif isinstance(raw_verdicts, list):
        for row in raw_verdicts:
            if not isinstance(row, dict) or row.get("score") is None:
                continue
            p = str(row.get("piece") or row.get("name") or "")
            sc = float(row["score"])
            rt = str(row.get("route") or row.get("engine") or piece_route.get(p.lower()) or "unknown")
            key = (p.lower(), sc, rt)
            if key not in seen:
                seen.add(key)
                entries.append({"piece": p, "score": sc, "route": rt, "words": str(row.get("words") or row.get("notes") or "")})

    by_route: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for e in entries:
        by_route[e["route"]].append(e)

    routes_summary: dict[str, Any] = {}
    recommended_defaults: list[str] = []
    retire_candidates: list[str] = []

    for rt, rows in sorted(by_route.items()):
        scores = [r["score"] for r in rows]
        avg = round(sum(scores) / len(scores), 2)
        keeps = sum(1 for s in scores if s >= 7.0)
        rejs = sum(1 for s in scores if s <= 3.5)
        status = "default_candidate" if avg >= 7.0 else ("retire_candidate" if (len(scores) >= 3 and avg <= 4.0) else "probation")
        if status == "default_candidate":
            recommended_defaults.append(rt)
        elif status == "retire_candidate":
            retire_candidates.append(rt)
        routes_summary[rt] = {
            "count": len(scores),
            "avg_score": avg,
            "min_score": min(scores),
            "max_score": max(scores),
            "keep_rate": round(keeps / len(scores), 3),
            "reject_rate": round(rejs / len(scores), 3),
            "status": status,
        }

    # Revisit list: pieces scored 4.0..6.5 (promising but not yet >= 7)
    latest_per_piece: dict[str, dict[str, Any]] = {}
    for e in entries:
        latest_per_piece[e["piece"].lower()] = e
    revisit = [
        {"piece": e["piece"], "score": e["score"], "route": e["route"], "words": e["words"]}
        for e in sorted(latest_per_piece.values(), key=lambda x: x["score"])
        if 4.0 <= e["score"] <= 6.5
    ]

    return {
        "schema": 1,
        "status": "pass",
        "total_verdicts": len(entries),
        "routes": routes_summary,
        "recommended_defaults": recommended_defaults,
        "retire_candidates": retire_candidates,
        "revisit_list": revisit,
        "summary": (
            f"route_scoreboard: {len(entries)} verdict(s) across {len(routes_summary)} route(s); "
            f"defaults={recommended_defaults}, retire={retire_candidates}, revisit={len(revisit)}"
        ),
    }


def main(argv: list[str] | None = None) -> int:
    args = list(sys.argv[1:] if argv is None else argv)
    if args and args[0] in ("-h", "--help"):
        print(__doc__ or "")
        return 0
    indent = 1 if "--pretty" in args else None
    print(json.dumps(build_scoreboard(ROOT), indent=indent))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
