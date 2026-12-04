"""verdict_actions.py — Sprint 8 (N6): Verdicts that act on the NEXT move too.

  - score <= 3: records rejected (route, settings_sig) in assets/animations/calibration/rejected_routes.json so
    proc_candidates.make() refuses repeating the same route/settings on a NEW piece without `--change "..."`.
  - score >= 7: records keeper in accepted_keepers.json (calibration/floor tracking) and triggers owner_judge freshness
    check when training inputs exist.

    python kit/anim/verdict_actions.py reject <name> <score> [--route <route>] [--words <words>] [--settings <json>]
    python kit/anim/verdict_actions.py keep <name> <score> [--clip <path>]
    python kit/anim/verdict_actions.py check <route> [--settings <json>] [--change "..."]
"""
import datetime
import hashlib
import json
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.abspath(os.path.join(HERE, "..", ".."))
if HERE not in sys.path:
    sys.path.insert(0, HERE)

REJECTED_PATH = os.path.join("assets", "animations", "calibration", "rejected_routes.json")
KEEPERS_PATH = os.path.join("assets", "animations", "calibration", "accepted_keepers.json")


def _flag(argv, name, default=None):
    if name in argv:
        i = argv.index(name)
        if i + 1 < len(argv) and not argv[i + 1].startswith("--"):
            return argv[i + 1]
    return default


def _load(path, default):
    if not os.path.isfile(path):
        return default
    try:
        with open(path, encoding="utf-8") as fh:
            data = json.load(fh)
        return data if isinstance(data, dict) else default
    except (OSError, ValueError):
        return default


def _save(path, data):
    os.makedirs(os.path.dirname(path) or ".", exist_ok=True)
    with open(path, "w", encoding="utf-8", newline="\n") as fh:
        json.dump(data, fh, indent=1)
        fh.write("\n")


_ROUTE_ALIASES = {
    "fp_weapon": "proc_blade",
    "strike": "proc_strike",
    "kick": "proc_kick",
    "react": "proc_react",
    "air": "proc_air",
    "pair": "sync_pair",
    "action_director": "direct",
    "r6_native_synth": "direct",
    "r6_loco_synth": "direct",
    "traj_opt": "traj-opt",
}


def _norm_token(val, default=None):
    if val is None:
        return default
    txt = str(val).strip().lower()
    return txt if txt else default


def _norm_route(val, default="unknown"):
    tok = _norm_token(val, default)
    if tok is None:
        return default
    return _ROUTE_ALIASES.get(tok, tok)


def _extract_clip_source(name, clip_path=None, root=ROOT):
    """Read built clip's source metadata (engine/kind, footwork, intent, taste) so verdicts block exact routes."""
    candidates = []
    if clip_path:
        candidates.append(clip_path if os.path.isabs(clip_path) else os.path.join(root, clip_path))
    candidates.extend([
        os.path.join(root, "build", "animations", f"{name}_R6.clip.json"),
        os.path.join(root, "build", "animations", f"{name}.clip.json"),
    ])
    for cp in candidates:
        if not os.path.isfile(cp):
            continue
        try:
            with open(cp, encoding="utf-8") as fh:
                src = json.load(fh).get("source")
            if isinstance(src, dict):
                raw_route = src.get("engine") or src.get("kind")
                return {
                    "route": _norm_route(raw_route, None) if raw_route else None,
                    "footwork": _norm_token(src.get("footwork"), None),
                    "intent": _norm_token(src.get("intent"), None),
                    "taste": bool(src.get("taste")),
                }
        except (OSError, ValueError):
            continue
    return {}


def settings_sig(route, settings=None):
    s = settings if isinstance(settings, dict) else {}
    canon = {
        "route": _norm_route(route or s.get("builder"), "unknown"),
        "footwork": _norm_token(s.get("footwork"), "default"),
        "intent": _norm_token(s.get("intent"), "default"),
        "taste": bool(s.get("taste", False)),
    }
    raw = json.dumps(canon, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()[:12], canon


def record_rejection(name, score, route, settings=None, words="", path=None, clip_path=None, root=ROOT):
    p = path or os.path.join(root, REJECTED_PATH)
    data = _load(p, {"schema": 1, "rejected": []})
    s = dict(settings) if isinstance(settings, dict) else {}
    extracted = _extract_clip_source(name, clip_path=clip_path, root=root)
    if (not route or route == "unknown") and extracted.get("route"):
        route = extracted["route"]
    for k in ("footwork", "intent", "taste"):
        if k not in s and extracted.get(k) is not None:
            s[k] = extracted[k]
    sig, canon = settings_sig(route, s)
    now = datetime.datetime.now(datetime.timezone.utc).isoformat().replace("+00:00", "Z")
    parsed_fb = {"faults": [], "edits": {}}
    try:
        import verdict_feedback as VF  # noqa: PLC0415

        parsed_fb = VF.parse_verdict_words(str(words or ""))
    except Exception:
        pass
    entry = {
        "piece": str(name),
        "score": float(score),
        "route": canon["route"],
        "settings_sig": sig,
        "settings": canon,
        "words": str(words or ""),
        "parsed_faults": parsed_fb.get("faults", []),
        "suggested_edits": parsed_fb.get("edits", {}),
        "date": now,
    }
    rows = [r for r in (data.get("rejected") or []) if not (r.get("piece") == entry["piece"] and r.get("settings_sig") == sig)]
    rows.append(entry)
    data["rejected"] = rows
    _save(p, data)
    return entry


def check_blocked(route, settings=None, change=None, path=None):
    if isinstance(change, str) and change.strip():
        return False, None
    p = path or os.path.join(ROOT, REJECTED_PATH)
    data = _load(p, {"schema": 1, "rejected": []})
    sig, canon = settings_sig(route, settings)
    match = next((r for r in reversed(data.get("rejected") or []) if r.get("settings_sig") == sig), None)
    if not match:
        return False, None
    return (
        True,
        f"route '{canon['route']}' with identical settings ({sig}) was previously rejected on "
        f"'{match.get('piece')}' ({match.get('score')}/10: {match.get('words')}); "
        f"supply --change \"<what is structurally different>\" to retry",
    )


def on_keeper(name, score, clip_path=None, path=None):
    p = path or os.path.join(ROOT, KEEPERS_PATH)
    data = _load(p, {"schema": 1, "keepers": []})
    now = datetime.datetime.now(datetime.timezone.utc).isoformat().replace("+00:00", "Z")
    entry = {"piece": str(name), "score": float(score), "clip": clip_path, "date": now}
    rows = [r for r in (data.get("keepers") or []) if r.get("piece") != entry["piece"]]
    rows.append(entry)
    data["keepers"] = rows
    _save(p, data)

    retrained = False
    if path is None:
        try:
            import owner_judge as OJ  # noqa: PLC0415
            if len(OJ.judged_pieces()) >= 2:
                _, how = OJ.fresh()
                retrained = how == "retrained"
        except Exception:  # noqa: BLE001 - insufficient training classes/files must not fail verdict recording
            retrained = False
    return {"schema": 1, "status": "pass", "keeper": entry, "judge_retrained": retrained}


def main(argv):
    if not argv or argv[0] in ("-h", "--help"):
        print(__doc__)
        return 0
    cmd = argv[0]
    if cmd == "reject" and len(argv) >= 3:
        name = argv[1]
        try:
            score = float(argv[2])
        except ValueError as e:
            print(json.dumps({"schema": 1, "status": "fail", "summary": f"invalid score: {e}"}))
            return 2
        route = _flag(argv, "--route", "unknown")
        words = _flag(argv, "--words", "")
        raw_set = _flag(argv, "--settings")
        settings = json.loads(raw_set) if raw_set else {}
        ent = record_rejection(
            name,
            score,
            route,
            settings,
            words,
            path=_flag(argv, "--path"),
            clip_path=_flag(argv, "--clip"),
        )
        print(json.dumps({"schema": 1, "status": "pass", "action": "rejected_route_recorded", "entry": ent}))
        return 0
    if cmd == "keep" and len(argv) >= 3:
        name = argv[1]
        try:
            score = float(argv[2])
        except ValueError as e:
            print(json.dumps({"schema": 1, "status": "fail", "summary": f"invalid score: {e}"}))
            return 2
        res = on_keeper(name, score, clip_path=_flag(argv, "--clip"), path=_flag(argv, "--path"))
        print(json.dumps(res))
        return 0
    if cmd == "check" and len(argv) >= 2:
        route = argv[1]
        raw_set = _flag(argv, "--settings")
        settings = json.loads(raw_set) if raw_set else {}
        blocked, why = check_blocked(route, settings, change=_flag(argv, "--change"), path=_flag(argv, "--path"))
        print(json.dumps({"schema": 1, "status": "fail" if blocked else "pass", "blocked": blocked, "summary": why or "route clear"}))
        return 1 if blocked else 0
    print(json.dumps({"schema": 1, "status": "fail", "summary": "usage: verdict_actions.py reject|keep|check ..."}))
    return 2


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8")
    sys.exit(main(sys.argv[1:]))
