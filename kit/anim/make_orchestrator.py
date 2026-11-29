"""make_orchestrator.py — Sprint 5 (§4.1 `kit anim make`): Single orchestrated entrypoint that walks every stage
of kit/knowledge/routes.json in order, actually runs default stage tools in live mode, requires `--why` for
`--skip-tool`, stops cleanly at owner stops, and writes the stage ledger record to `.verify/make/<Name>.json`.

    python kit/anim/make_orchestrator.py <Name> "<brief>" [--dossier <move>] [--category combat|idle|locomotion]
        [--set <Set>] [--clip <clip.json>] [--auto] [--skip-tool <tool> --why "<reason>"] [--dry-run] [--json] [--out <record.json>]
"""
import datetime
import json
import os
import subprocess
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.abspath(os.path.join(HERE, "..", ".."))
DEFAULT_ROUTES = os.path.join("kit", "knowledge", "routes.json")
MAKE_DIR = os.path.join(".verify", "make")


def _flag(argv, name, default=None):
    if name in argv:
        i = argv.index(name)
        if i + 1 < len(argv) and not argv[i + 1].startswith("--"):
            return argv[i + 1]
    return default


def _multi_flag(argv, name):
    out = []
    i = 0
    while i < len(argv):
        if argv[i] == name and i + 1 < len(argv) and not argv[i + 1].startswith("--"):
            out.append(argv[i + 1])
            i += 2
        else:
            i += 1
    return out


def _load_routes(routes_path=None, root=ROOT):
    p = routes_path or DEFAULT_ROUTES
    if not os.path.isabs(p):
        p = os.path.join(root, p)
    with open(p, encoding="utf-8") as fh:
        return json.load(fh)["anim"]


def _stage_defaults(anim, stage):
    reg = anim.get("registry") or {}
    return sorted(k for k, meta in reg.items() if meta.get("stage") == stage and meta.get("default"))


def _run_py(cmd, root):
    proc = subprocess.run([sys.executable] + cmd, cwd=root, capture_output=True, text=True)
    tail = ((proc.stdout or "") + "\n" + (proc.stderr or "")).strip().splitlines()[-1:] or [""]
    return {"cmd": " ".join(cmd), "exit": proc.returncode, "tail": tail[0][:240]}


def _find_clip(name, explicit_clip, root):
    if explicit_clip:
        p = explicit_clip if os.path.isabs(explicit_clip) else os.path.join(root, explicit_clip)
        return p if os.path.isfile(p) else None
    for cand in (
        os.path.join(root, "build", "animations", f"{name}_R6.clip.json"),
        os.path.join(root, "build", "animations", f"{name}.clip.json"),
    ):
        if os.path.isfile(cand):
            return cand
    return None


def run_make(
    name,
    brief,
    dossier=None,
    category="combat",
    set_name=None,
    clip_path=None,
    auto_author=False,
    skip_tools=(),
    why=None,
    dry_run=False,
    routes_path=None,
    out_path=None,
    root=ROOT,
):
    if not name or not str(name).strip():
        raise ValueError("make requires an animation <Name>")
    if not brief or not str(brief).strip():
        raise ValueError("make requires a <brief> describing the animation")
    if skip_tools and (not why or not str(why).strip()):
        raise ValueError("--skip-tool requires a non-empty --why \"<reason>\"")

    anim = _load_routes(routes_path, root)
    stages = list(anim.get("stages") or [])
    skipped_set = {s.strip() for s in skip_tools if s and s.strip()}

    dossier_name = dossier or name.lower()
    records = []
    owner_stop = None
    next_action = f'lune run kit anim play {name} then lune run kit verdict anim {name} <0-10> "<his words>"'

    for st in stages:
        defaults = _stage_defaults(anim, st)
        active = [cmd for cmd in defaults if cmd not in skipped_set]
        st_skipped = [cmd for cmd in defaults if cmd in skipped_set]
        entry = {
            "stage": st,
            "default_commands": defaults,
            "ran": [],
            "skipped": [{"command": c, "why": why} for c in st_skipped],
            "status": "planned" if dry_run else "ok",
        }
        if dry_run:
            entry["ran"] = [{"command": c, "mode": "dry_run"} for c in active]
            records.append(entry)
            continue

        # Live execution of every stage
        if st == "dossier" and "dossier" in active:
            d_path = os.path.join(root, "assets", "animations", "dossiers", f"{dossier_name}.json")
            if not os.path.isfile(d_path):
                entry["ran"].append({"command": "dossier", "target": d_path.replace("\\", "/"), "exit": 1})
                entry["status"] = "owner_stop"
                owner_stop = "dossier"
                next_action = f"lune run kit anim dossier new {dossier_name} --category {category}"
                records.append(entry)
                break
            res = _run_py(["kit/anim/proc_dossier.py", "check", dossier_name], root)
            entry["ran"].append({"command": "dossier", **res})
            if res["exit"] != 0:
                entry["status"] = "failed"
                next_action = f"lune run kit anim dossier check {dossier_name}"
                records.append(entry)
                break

        elif st == "design" and "design" in active:
            if set_name:
                s_path = os.path.join(root, "assets", "animations", "design", f"{set_name}.state.json")
                approved = False
                if os.path.isfile(s_path):
                    try:
                        with open(s_path, encoding="utf-8") as fh:
                            approved = json.load(fh).get("status") == "approved"
                    except (OSError, ValueError):
                        approved = False
                entry["ran"].append({"command": "design", "target": s_path.replace("\\", "/"), "approved": approved})
                if not approved:
                    entry["status"] = "owner_stop"
                    owner_stop = "design"
                    next_action = f'lune run kit anim design {set_name} --approve "<the owner words>" --by owner'
                    records.append(entry)
                    break
            else:
                entry["status"] = "not_needed_single"

        elif st == "blocking" and "block" in active:
            b_path = os.path.join(root, "assets", "animations", "blocking", f"{name}.state.json")
            approved = False
            if os.path.isfile(b_path):
                try:
                    with open(b_path, encoding="utf-8") as fh:
                        approved = json.load(fh).get("status") == "approved"
                except (OSError, ValueError):
                    approved = False
            entry["ran"].append({"command": "block", "target": b_path.replace("\\", "/"), "approved": approved})
            if not approved:
                entry["status"] = "owner_stop"
                owner_stop = "blocking"
                next_action = f'lune run kit anim block {name} --sheet  (then --approve "<the owner words>" --by owner)'
                records.append(entry)
                break

        elif st == "author":
            built_clip = _find_clip(name, clip_path, root)
            if built_clip:
                entry["ran"].append({"command": "author", "reused_clip": os.path.relpath(built_clip, root).replace("\\", "/")})
            elif auto_author and "candidates" in active:
                res = _run_py(["kit/anim/autoloop.py", name, "--dossier", dossier_name], root)
                entry["ran"].append({"command": "auto", **res})
                if res["exit"] != 0:
                    entry["status"] = "failed"
                    next_action = f"lune run kit anim auto {name} --dossier {dossier_name}"
                    records.append(entry)
                    break
            elif "candidates" in active:
                res = _run_py(["kit/anim/proc_candidates.py", name, "--dossier", dossier_name, "--n", "4"], root)
                entry["ran"].append({"command": "candidates", **res})
                if res["exit"] != 0:
                    entry["status"] = "failed"
                    next_action = f"lune run kit anim candidates {name} --dossier {dossier_name}"
                    records.append(entry)
                    break

        elif st == "gates" and "<build>" in active:
            built_clip = _find_clip(name, clip_path, root)
            if not built_clip:
                entry["status"] = "failed"
                entry["ran"].append({"command": "gates", "exit": 1, "detail": f"no built clip for {name}"})
                next_action = f"lune run kit anim {name}"
                records.append(entry)
                break
            m_res = _run_py(["kit/anim/metrics.py", built_clip], root)
            entry["ran"].append({"command": "metrics", **m_res})
            pg_proc = subprocess.run(
                [sys.executable, "kit/anim/proc_gates.py", "check", built_clip, "--category", category],
                cwd=root, capture_output=True, text=True,
            )
            pg_pass = pg_proc.returncode == 0
            pg_summary = ""
            if pg_proc.stdout.strip():
                try:
                    pg_data = json.loads(pg_proc.stdout)
                    pg_pass = bool(pg_data.get("pass", True))
                    bad_g = [k for k, v in pg_data.items() if isinstance(v, dict) and not v.get("pass", True)]
                    pg_summary = f"failed: {bad_g}" if bad_g else "pass"
                except ValueError:
                    pg_summary = pg_proc.stdout.strip()[:120]
            entry["ran"].append({
                "command": "proc_gates",
                "cmd": f"kit/anim/proc_gates.py check {built_clip} --category {category}",
                "exit": 0 if pg_pass else 1,
                "tail": pg_summary,
            })
            has_sword = False
            try:
                with open(built_clip, encoding="utf-8") as fh:
                    has_sword = isinstance(json.load(fh).get("sword"), dict)
            except (OSError, ValueError):
                pass
            ih_fail = False
            if has_sword:
                ih_res = _run_py(["kit/anim/in_hand.py", built_clip], root)
                entry["ran"].append({"command": "in_hand", **ih_res})
                ih_fail = ih_res["exit"] != 0
            if m_res["exit"] != 0 or not pg_pass or ih_fail:
                entry["status"] = "failed"
                next_action = f"lune run kit anim sheet {name}"
                records.append(entry)
                break

        elif st == "picks" and active:
            built_clip = _find_clip(name, clip_path, root)
            if built_clip and "sheet" in active:
                sh_res = _run_py(["kit/anim/pose_sheet.py", "--clip", built_clip, "--name", name], root)
                entry["ran"].append({"command": "sheet", **sh_res})
            else:
                entry["ran"].append({"command": "picks", "note": f"lune run kit anim picks {name} or sheet {name}"})

        elif st == "studio" and active:
            entry["ran"].append({"command": "play", "note": f"lune run kit anim play {name} --rig R6"})

        elif st == "verdict":
            owner_stop = "verdict"
            entry["status"] = "owner_stop"
            entry["ran"].append({"command": "verdict", "note": f'lune run kit verdict anim {name} <0-10> "<his words>"'})
            next_action = f'lune run kit verdict anim {name} <0-10> "<his words>"'

        records.append(entry)

    rec = {
        "schema": 1,
        "status": "pass" if all(r["status"] != "failed" for r in records) else "fail",
        "piece": name,
        "brief": brief,
        "dossier": dossier_name,
        "category": category,
        "dry_run": dry_run,
        "updated_at": datetime.datetime.now(datetime.timezone.utc).isoformat().replace("+00:00", "Z"),
        "skipped_tools": [{"tool": s, "why": why} for s in sorted(skipped_set)],
        "owner_stop": owner_stop,
        "stages": records,
        "summary": f"anim make {name}: {len(records)}/{len(stages)} stage(s)" + (f", paused at {owner_stop}" if owner_stop else " planned"),
        "next_action": next_action,
    }

    target = out_path or os.path.join(MAKE_DIR, f"{name}.json")
    abs_target = target if os.path.isabs(target) else os.path.join(root, target)
    os.makedirs(os.path.dirname(abs_target), exist_ok=True)
    with open(abs_target, "w", encoding="utf-8", newline="\n") as fh:
        json.dump(rec, fh, indent=1)
        fh.write("\n")
    rec["record"] = os.path.relpath(abs_target, root).replace("\\", "/")
    return rec


def main(argv):
    if "--help" in argv or "-h" in argv:
        print(__doc__)
        return 0
    pos = []
    i = 0
    flags_with_val = {"--dossier", "--category", "--set", "--clip", "--skip-tool", "--why", "--out", "--routes"}
    while i < len(argv):
        if argv[i] in flags_with_val:
            i += 2
        elif argv[i].startswith("--"):
            i += 1
        else:
            pos.append(argv[i])
            i += 1
    if len(pos) < 2:
        print(json.dumps({
            "schema": 1,
            "status": "fail",
            "summary": 'anim make: needs <Name> "<brief>"',
            "next_action": 'lune run kit anim make KatanaSlash "clean overhead katana cut" --dry-run',
        }))
        return 2
    try:
        rep = run_make(
            name=pos[0],
            brief=pos[1],
            dossier=_flag(argv, "--dossier"),
            category=_flag(argv, "--category", "combat"),
            set_name=_flag(argv, "--set"),
            clip_path=_flag(argv, "--clip"),
            auto_author="--auto" in argv,
            skip_tools=_multi_flag(argv, "--skip-tool"),
            why=_flag(argv, "--why"),
            dry_run="--dry-run" in argv,
            routes_path=_flag(argv, "--routes"),
            out_path=_flag(argv, "--out"),
        )
    except ValueError as e:
        print(json.dumps({"schema": 1, "status": "fail", "summary": f"anim make: {e}", "next_action": 'lune run kit anim make <Name> "<brief>"'}))
        return 2
    print(json.dumps(rep, indent=1))
    return 0 if rep["status"] == "pass" else 1


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8")
    sys.exit(main(sys.argv[1:]))
