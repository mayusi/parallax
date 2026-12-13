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


_ROUTE_ALIASES: dict[str, str] = {
    "fp_weapon": "proc_blade",
    "gesture": "proc_blade",
    "gesture_synth": "proc_blade",
    "strike": "proc_strike",
    "kick": "proc_kick",
    "react": "proc_react",
    "air": "proc_air",
    "pair": "sync_pair",
    "action_director": "direct",
    "r6_native_synth": "direct",
    "r6_loco_synth": "direct",
    "traj_opt": "traj-opt",
    "r6_traj_opt": "traj-opt",
    "loved_r6_adapt": "loved_adapt",
}


def _norm_route(raw: Any) -> str | None:
    if raw is None:
        return None
    tok = str(raw).strip().lower()
    if not tok or tok == "unknown":
        return None
    return _ROUTE_ALIASES.get(tok, tok)


def _strip_clip_stem(fn: str) -> str:
    low = fn.lower()
    for suf in ("_r6.clip.json", ".r6.clip.json", ".clip.json", ".make.json", ".move.json", ".json"):
        if low.endswith(suf):
            return fn[: -len(suf)]
    return os.path.splitext(fn)[0]


def _extract_route_from_make_doc(doc: dict[str, Any]) -> str | None:
    if not isinstance(doc, dict):
        return None
    prov = doc.get("provenance") if isinstance(doc.get("provenance"), dict) else {}
    tourn = prov.get("tournament") if isinstance(prov.get("tournament"), dict) else {}
    for cand in (prov.get("engine"), tourn.get("engine"), doc.get("engine")):
        rt = _norm_route(cand)
        if rt:
            return rt
    for st in doc.get("stages") or []:
        if isinstance(st, dict) and st.get("stage") == "author":
            for r in st.get("ran") or []:
                if isinstance(r, dict):
                    cmd = _norm_route(r.get("command"))
                    if cmd and cmd not in ("verdict_actions", "author"):
                        return cmd
    return None


def _collect_piece_routes(root: str, rejected_doc: dict[str, Any], keepers_doc: dict[str, Any]) -> dict[str, str]:
    """Collect real per-piece route/engine names from .make.json, .clip.json, .move.json, and verdict_actions."""
    piece_route: dict[str, str] = {}

    # 1. verdict_actions calibration logs (lowest priority of explicit files; overridden by live .make/.clip)
    for row in (rejected_doc.get("rejected") or []) + (keepers_doc.get("keepers") or []):
        if isinstance(row, dict):
            p = str(row.get("piece") or "").strip().lower()
            rt = _norm_route(row.get("route") or row.get("engine"))
            if p and rt:
                piece_route[p] = rt

    # 2. .move.json specs under assets/animations/
    assets_anim = os.path.join(root, "assets", "animations")
    if os.path.isdir(assets_anim):
        for dirpath, _dirnames, filenames in os.walk(assets_anim):
            for fn in filenames:
                if fn.lower().endswith(".move.json"):
                    stem = _strip_clip_stem(fn).lower()
                    doc = _read_json(os.path.join(dirpath, fn), {})
                    if isinstance(doc, dict):
                        rt = _norm_route(doc.get("engine") or doc.get("builder") or doc.get("kind")) or "proc_strike"
                        piece_route[stem] = rt
                        nm = str(doc.get("name") or "").strip().lower()
                        if nm:
                            piece_route[nm] = rt

    # 3. .clip.json files in build/animations/
    build_dir = os.path.join(root, "build", "animations")
    if os.path.isdir(build_dir):
        for fn in os.listdir(build_dir):
            if fn.lower().endswith(".clip.json"):
                stem = _strip_clip_stem(fn).lower()
                doc = _read_json(os.path.join(build_dir, fn), {})
                if isinstance(doc, dict):
                    src = doc.get("source") if isinstance(doc.get("source"), dict) else {}
                    rt = _norm_route(src.get("engine") or src.get("kind") or src.get("approach"))
                    if rt:
                        piece_route[stem] = rt
                        nm = str(doc.get("name") or "").strip().lower()
                        if nm:
                            piece_route[nm] = rt

    # 4. .make.json ledgers in .verify/make/ and build/animations/ (highest explicit provenance fidelity)
    make_dirs = [os.path.join(root, ".verify", "make"), build_dir]
    for mdir in make_dirs:
        if not os.path.isdir(mdir):
            continue
        for fn in os.listdir(mdir):
            low = fn.lower()
            if low.endswith(".vlm.json") or not (low.endswith(".make.json") or (mdir.endswith("make") and low.endswith(".json"))):
                continue
            doc = _read_json(os.path.join(mdir, fn), {})
            rt = _extract_route_from_make_doc(doc)
            if rt:
                piece_route[_strip_clip_stem(fn).lower()] = rt
                piece_nm = str(doc.get("piece") or "").strip().lower()
                if piece_nm:
                    piece_route[piece_nm] = rt

    return piece_route


def _infer_historical_route(piece: str, note: str) -> str:
    """Infer route/engine from historical verdict notes and piece families when build files no longer exist."""
    p = str(piece or "").strip().lower()
    n = str(note or "").strip().lower()

    if any(k in n for k in ("native r6", "community walk", "community sprint", "creator store")) or p.startswith(
        ("hq", "refsprint", "community")
    ):
        return "native_r6_import"
    if any(k in n for k in ("8 key poses", "rule-built key poses", "sparse key")) or p.startswith(
        ("craft", "gscraft", "rigrun")
    ):
        return "pose_r6_sparse_keys"
    if any(k in n for k in ("mocap", "non-roblox", "ual2", "kimodo", "punch-reference")) or p.startswith(
        ("claymore", "mco", "ki")
    ) or p == "swordcombo":
        return "mocap_retarget"
    if any(k in n for k in ("proc_candidates", "round 0", "c0 c2", "c2 c4")) or p.startswith(
        ("dt", "swordtrick", "demonicsword")
    ):
        return "proc_candidates"
    if any(k in n for k in ("proc_blade", "gesture_synth", "fp_weapon")):
        return "proc_blade"
    if any(k in n for k in ("underhip", "kiriage", "arms_pose", "blender", "drag", "stepped")) or p.startswith(
        ("katana", "greatsword", "gscombo", "gsm1")
    ):
        return "proc_strike"
    if p.startswith("gun"):
        return "pose_author"
    return "unknown"


def _resolve_piece_route(
    piece: str,
    explicit_route: Any,
    note: str,
    piece_route: dict[str, str],
) -> str:
    rt = _norm_route(explicit_route)
    if rt:
        return rt
    p_low = str(piece or "").strip().lower()
    if p_low in piece_route:
        return piece_route[p_low]
    return _infer_historical_route(piece, note)


def build_scoreboard(root: str = ROOT) -> dict[str, Any]:
    """Compute per-engine scoreboard + revisit list from owner verdicts, keepers, and rejections."""
    verdicts_doc = _read_json(os.path.join(root, "assets", "animations", "verdicts.json"), {})
    rejected_doc = _read_json(os.path.join(root, "assets", "animations", "calibration", "rejected_routes.json"), {})
    keepers_doc = _read_json(os.path.join(root, "assets", "animations", "calibration", "accepted_keepers.json"), {})

    # Collect per-piece route metadata from .make.json, .clip.json, .move.json, and verdict_actions
    piece_route = _collect_piece_routes(root, rejected_doc, keepers_doc)

    entries: list[dict[str, Any]] = []
    seen: set[tuple[str, float, str]] = set()

    for r in rejected_doc.get("rejected") or []:
        if not isinstance(r, dict) or r.get("score") is None:
            continue
        p = str(r.get("piece") or "")
        sc = float(r["score"])
        words = str(r.get("words") or "")
        rt = _resolve_piece_route(p, r.get("route") or r.get("engine"), words, piece_route)
        key = (p.lower(), sc, rt)
        if key not in seen:
            seen.add(key)
            entries.append({"piece": p, "score": sc, "route": rt, "words": words})

    for k in keepers_doc.get("keepers") or []:
        if not isinstance(k, dict) or k.get("score") is None:
            continue
        p = str(k.get("piece") or "")
        sc = float(k["score"])
        rt = _resolve_piece_route(p, k.get("route") or k.get("engine"), "", piece_route)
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
                words = str(row.get("note") or row.get("words") or "")
                rt = _resolve_piece_route(str(piece_name), row.get("route") or row.get("engine"), words, piece_route)
                key = (str(piece_name).lower(), sc, rt)
                if key not in seen:
                    seen.add(key)
                    entries.append({"piece": str(piece_name), "score": sc, "route": rt, "words": words})
    elif isinstance(raw_verdicts, list):
        for row in raw_verdicts:
            if not isinstance(row, dict) or row.get("score") is None:
                continue
            p = str(row.get("piece") or row.get("name") or "")
            sc = float(row["score"])
            words = str(row.get("words") or row.get("notes") or "")
            rt = _resolve_piece_route(p, row.get("route") or row.get("engine"), words, piece_route)
            key = (p.lower(), sc, rt)
            if key not in seen:
                seen.add(key)
                entries.append({"piece": p, "score": sc, "route": rt, "words": words})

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
