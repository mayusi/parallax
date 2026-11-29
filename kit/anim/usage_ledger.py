"""usage_ledger.py — Sprint 2 of board/plans/2026-11-28-anim-pipeline-deep-dive.md (N1, N2):
Measures which `kit anim` subcommands and tools actually ran in the last N days from the append-only ledger
(.verify/anim_usage.jsonl, never wiped by `kit start`), compares against the full tool registry in
kit/knowledge/routes.json (`anim.registry` + `anim.scripts`), and flags unused commands, orphan scripts,
unregistered Python modules, and missing calibration/runtime data files.

    python kit/anim/usage_ledger.py [--days 30] [--json] [--stage <stage>] [--unused-only] [--ledger <path>] [--routes <path>]
"""
import datetime
import glob
import json
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.abspath(os.path.join(HERE, "..", ".."))
DEFAULT_ROUTES = os.path.join("kit", "knowledge", "routes.json")
DEFAULT_LEDGER = os.path.join(".verify", "anim_usage.jsonl")


def _flag(argv, name, default=None):
    if name in argv:
        idx = argv.index(name)
        if idx + 1 < len(argv) and not argv[idx + 1].startswith("--"):
            return argv[idx + 1]
    return default


def _parse_iso(ts):
    if not isinstance(ts, str) or not ts.strip():
        return None
    s = ts.strip()
    if s.endswith("Z"):
        s = s[:-1] + "+00:00"
    try:
        dt = datetime.datetime.fromisoformat(s)
    except ValueError:
        return None
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=datetime.timezone.utc)
    return dt


def load_routes(routes_path=None):
    p = routes_path or DEFAULT_ROUTES
    if not os.path.isabs(p):
        p = os.path.join(ROOT, p)
    with open(p, encoding="utf-8") as fh:
        data = json.load(fh)
    anim = data.get("anim") if isinstance(data, dict) else {}
    return {
        "stages": list(anim.get("stages") or []),
        "registry": dict(anim.get("registry") or {}),
        "scripts": dict(anim.get("scripts") or {}),
    }


def read_ledger(ledger_path=None):
    p = ledger_path or os.environ.get("PARALLAX_ANIM_USAGE_LOG") or DEFAULT_LEDGER
    if not os.path.isabs(p):
        p = os.path.join(ROOT, p)
    if not os.path.isfile(p):
        return [], p
    rows = []
    with open(p, encoding="utf-8", errors="replace") as fh:
        for line in fh:
            s = line.strip()
            if not s:
                continue
            try:
                rec = json.loads(s)
            except ValueError:
                continue
            if isinstance(rec, dict) and isinstance(rec.get("sub"), str):
                rows.append(rec)
    return rows, p


def disk_anim_scripts(root=ROOT):
    return sorted(
        os.path.relpath(p, root).replace("\\", "/")
        for p in glob.glob(os.path.join(root, "kit", "anim", "*.py"))
    )


def analyze(days=30, stage=None, unused_only=False, ledger_path=None, routes_path=None, now=None, root=ROOT):
    cfg = load_routes(routes_path)
    reg = cfg["registry"]
    scripts_meta = cfg["scripts"]
    events, resolved_ledger = read_ledger(ledger_path)
    ref_now = now or datetime.datetime.now(datetime.timezone.utc)
    cutoff = ref_now - datetime.timedelta(days=max(0, float(days)))

    window_events = []
    stats = {}
    for sub, meta in reg.items():
        stats[sub] = {
            "stage": meta.get("stage", "maintenance"),
            "default": bool(meta.get("default", False)),
            "status": meta.get("status", "active"),
            "tools": list(meta.get("tools") or []),
            "fixture": meta.get("fixture"),
            "data": list(meta.get("data") or []),
            "runs": 0,
            "passes": 0,
            "fails": 0,
            "last_at": None,
            "pieces": [],
            "_pieces_seen": set(),
        }

    unknown_subs = {}
    for ev in events:
        dt = _parse_iso(ev.get("at"))
        if dt is not None and dt < cutoff:
            continue
        window_events.append(ev)
        sub = ev["sub"]
        if sub not in stats:
            unknown_subs[sub] = unknown_subs.get(sub, 0) + 1
            continue
        row = stats[sub]
        row["runs"] += 1
        if ev.get("ok"):
            row["passes"] += 1
        else:
            row["fails"] += 1
        at = ev.get("at")
        if isinstance(at, str) and (row["last_at"] is None or at > row["last_at"]):
            row["last_at"] = at
        piece = ev.get("piece")
        if isinstance(piece, str) and piece and piece not in row["_pieces_seen"]:
            row["_pieces_seen"].add(piece)
            row["pieces"].append(piece)

    commands_out = {}
    unused_commands = []
    active_used = 0
    for sub in sorted(stats):
        row = stats[sub]
        row.pop("_pieces_seen", None)
        if stage and row["stage"] != stage:
            continue
        if row["runs"] == 0 and row["status"] != "retired":
            unused_commands.append(sub)
        elif row["runs"] > 0:
            active_used += 1
        if unused_only and row["runs"] > 0:
            continue
        commands_out[sub] = row

    registered_tools = {t for meta in reg.values() for t in (meta.get("tools") or [])}
    on_disk = disk_anim_scripts(root)
    unregistered_scripts = [s for s in on_disk if s not in registered_tools and s not in scripts_meta]
    orphan_scripts = sorted(k for k, v in scripts_meta.items() if (v.get("role") if isinstance(v, dict) else v) == "orphan")

    missing_tools = sorted({
        t for meta in reg.values() for t in (meta.get("tools") or [])
        if not os.path.isfile(os.path.join(root, t))
    })
    missing_fixtures = sorted({
        meta["fixture"] for meta in reg.values() if meta.get("fixture")
        and not os.path.isfile(os.path.join(root, meta["fixture"]))
    })
    missing_data = sorted({
        d: [sub for sub, meta in reg.items() if d in (meta.get("data") or [])]
        for meta in reg.values() for d in (meta.get("data") or [])
        if not os.path.exists(os.path.join(root, d))
    }.items())

    total_in_scope = len([s for s, m in reg.items() if (not stage or m.get("stage") == stage)])
    return {
        "schema": 1,
        "status": "pass",
        "window_days": days,
        "stage_filter": stage,
        "ledger": os.path.relpath(resolved_ledger, root).replace("\\", "/") if os.path.isabs(resolved_ledger) else resolved_ledger.replace("\\", "/"),
        "events_in_window": len(window_events),
        "events_total": len(events),
        "commands_total": total_in_scope,
        "commands_used": active_used,
        "unused_commands": unused_commands,
        "unknown_logged_commands": unknown_subs,
        "commands": commands_out,
        "scripts_on_disk": len(on_disk),
        "orphan_scripts": orphan_scripts,
        "unregistered_scripts": unregistered_scripts,
        "missing_tools": missing_tools,
        "missing_fixtures": missing_fixtures,
        "missing_data": [{"path": p, "commands": subs} for p, subs in missing_data],
    }


def main(argv):
    if "--help" in argv or "-h" in argv:
        print(__doc__)
        return 0
    try:
        days = int(_flag(argv, "--days", "30"))
    except ValueError as e:
        print(json.dumps({"schema": 1, "status": "fail", "summary": f"anim usage: invalid --days ({e})",
                          "next_action": "lune run kit anim usage --days 30"}))
        return 2
    stage = _flag(argv, "--stage")
    unused_only = "--unused-only" in argv
    as_json = "--json" in argv
    ledger = _flag(argv, "--ledger")
    routes = _flag(argv, "--routes")
    rep = analyze(days=days, stage=stage, unused_only=unused_only, ledger_path=ledger, routes_path=routes)

    summary = (
        f"anim usage ({days}d): {rep['commands_used']}/{rep['commands_total']} registered command(s) ran "
        f"({rep['events_in_window']} event(s)); {len(rep['unused_commands'])} unused, "
        f"{len(rep['orphan_scripts'])} orphan script(s), {len(rep['unregistered_scripts'])} unregistered"
    )
    if rep["missing_data"]:
        summary += f", {len(rep['missing_data'])} missing data path(s)"
    next_action = (
        "none - proceed"
        if not rep["unregistered_scripts"] and not rep["unused_commands"]
        else f"inspect {len(rep['unused_commands'])} unused command(s) and {len(rep['orphan_scripts'])} orphan script(s) to wire or retire"
    )
    rep["summary"] = summary
    rep["next_action"] = next_action

    if as_json:
        print(json.dumps(rep, indent=1))
        return 0

    print(f"anim usage ledger ({rep['ledger']}, last {days} day(s), {rep['events_in_window']} event(s))")
    if rep["commands"]:
        for sub, row in rep["commands"].items():
            mark = f"{row['runs']:>3}x" if row["runs"] else "  0x"
            print(f"  {mark}  {sub:<16} [{row['stage']:<11} {row['status']:<12}]  {', '.join(row['tools'][:2])}")
    if rep["orphan_scripts"]:
        print(f"orphan scripts ({len(rep['orphan_scripts'])}): " + ", ".join(rep["orphan_scripts"]))
    if rep["unregistered_scripts"]:
        print(f"UNREGISTERED scripts ({len(rep['unregistered_scripts'])}): " + ", ".join(rep["unregistered_scripts"]))
    if rep["missing_data"]:
        print("missing optional/calibration data: " + ", ".join(d["path"] for d in rep["missing_data"]))
    print(f"summary: {summary}")
    print(f"next_action: {next_action}")
    return 0


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8")
    sys.exit(main(sys.argv[1:]))
