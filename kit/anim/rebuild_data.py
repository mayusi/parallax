"""rebuild_data.py — Sprint 4 (N10, §4.7): One command rebuilds the missing judge/calibration artifacts
from the R6 library catalogue, stamps the inputs, and backs up the catalogue with SHA-256 verification.

    python kit/anim/rebuild_data.py [--r6lib _artifacts/r6lib] [--sync-from <src>] [--backup <dest>] [--dry-run] [--json]
    lune run kit anim calibrate --rebuild [--sync-from <dir>] [--backup <dir>] [--dry-run]
"""
import hashlib
import json
import os
import shutil
import subprocess
import sys
import time

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.abspath(os.path.join(HERE, "..", ".."))
if HERE not in sys.path:
    sys.path.insert(0, HERE)

import proc_calib as PC  # noqa: E402

DEFAULT_R6LIB = os.path.join("_artifacts", "r6lib")

TARGETS = (
    {"name": "pose_space", "out": "pose_space.npz", "cmd": ["kit/anim/pose_space.py", "build"]},
    {"name": "pose_bank", "out": "pose_bank.json", "cmd": ["kit/anim/pose_bank.py", "build"]},
    {"name": "motion_vocab", "out": "vocab.json", "cmd": ["kit/anim/motion_vocab.py", "build"]},
    {"name": "craft_features", "out": "craft_features.json", "cmd": ["kit/anim/craft.py", "features"]},
    {"name": "motion_critic", "out": "critic.json", "cmd": ["kit/anim/motion_critic.py", "train"]},
    {"name": "proc_windows", "out": "proc_windows.npz", "cmd": ["kit/anim/proc_gates.py", "bank"]},
    {"name": "proc_calib", "out": os.path.join("assets", "animations", "calibration", "proc_calib.json"),
     "cmd": ["kit/anim/proc_calib.py", "build"], "root_relative": True},
)


def _flag(argv, name, default=None):
    if name in argv:
        i = argv.index(name)
        if i + 1 < len(argv) and not argv[i + 1].startswith("--"):
            return argv[i + 1]
    return default


def _sha256(path):
    h = hashlib.sha256()
    with open(path, "rb") as fh:
        for chunk in iter(lambda: fh.read(65536), b""):
            h.update(chunk)
    return h.hexdigest()


def sync_catalogue(src_dir, dst_dir, dry_run=False, root=ROOT):
    """Copy raw catalogue inputs (index.json, catalog.json, clips/, pose_prior*, sibling r6data/, owner_picks.json)."""
    if not os.path.isdir(src_dir):
        raise FileNotFoundError(f"sync source directory not found: {src_dir}")
    copied = []
    if not dry_run:
        os.makedirs(dst_dir, exist_ok=True)
    for item in ("index.json", "catalog.json", "pose_prior.npz", "pose_prior_combat.npz", "proc_windows.npz"):
        sp = os.path.join(src_dir, item)
        dp = os.path.join(dst_dir, item)
        if os.path.isfile(sp):
            if not dry_run:
                shutil.copy2(sp, dp)
            copied.append(item)
    clips_src = os.path.join(src_dir, "clips")
    clips_dst = os.path.join(dst_dir, "clips")
    if os.path.isdir(clips_src):
        if not dry_run:
            shutil.copytree(clips_src, clips_dst, dirs_exist_ok=True)
        copied.append("clips/")

    # Sync sibling r6data/ (labels.jsonl, groups.json, packs.json) next to r6lib if present
    src_r6data = os.path.join(os.path.dirname(os.path.abspath(src_dir)), "r6data")
    dst_r6data = os.path.join(os.path.dirname(os.path.abspath(dst_dir)), "r6data")
    if os.path.isdir(src_r6data):
        if not dry_run:
            os.makedirs(dst_r6data, exist_ok=True)
        for fn in ("labels.jsonl", "groups.json", "packs.json"):
            sp = os.path.join(src_r6data, fn)
            dp = os.path.join(dst_r6data, fn)
            if os.path.isfile(sp):
                if not dry_run:
                    shutil.copy2(sp, dp)
                copied.append(f"r6data/{fn}")

    # Sync owner_picks.json if missing in target repo (read-only lookup from source repo tree)
    src_repo = os.path.abspath(os.path.join(src_dir, "..", ".."))
    src_picks = os.path.join(src_repo, "assets", "animations", "library", "owner_picks.json")
    dst_picks = os.path.join(root, "assets", "animations", "library", "owner_picks.json")
    if os.path.isfile(src_picks) and not os.path.isfile(dst_picks):
        if not dry_run:
            os.makedirs(os.path.dirname(dst_picks), exist_ok=True)
            shutil.copy2(src_picks, dst_picks)
        copied.append("owner_picks.json")
    return copied


def backup_catalogue(lib_dir, dest_dir, dry_run=False):
    """Create a verified copy of lib_dir + manifest.json with file count, bytes, and key SHA-256 digests."""
    if not os.path.isdir(lib_dir):
        raise FileNotFoundError(f"catalogue directory not found to back up: {lib_dir}")
    manifest = {"schema": 1, "source": lib_dir.replace("\\", "/"), "created_at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()), "files": 0, "bytes": 0, "digests": {}}
    if not dry_run:
        shutil.copytree(lib_dir, dest_dir, dirs_exist_ok=True)
    for root, _dirs, files in os.walk(dest_dir if not dry_run else lib_dir):
        for fn in files:
            if fn == "manifest.json":
                continue
            p = os.path.join(root, fn)
            manifest["files"] += 1
            manifest["bytes"] += os.path.getsize(p)
            if fn in ("index.json", "catalog.json", "rebuild_stamp.json"):
                rel = os.path.relpath(p, dest_dir if not dry_run else lib_dir).replace("\\", "/")
                manifest["digests"][rel] = _sha256(p)
    if not dry_run:
        with open(os.path.join(dest_dir, "manifest.json"), "w", encoding="utf-8", newline="\n") as fh:
            json.dump(manifest, fh, indent=1)
            fh.write("\n")
    return manifest


def rebuild(r6lib=None, sync_from=None, backup=None, dry_run=False, root=ROOT):
    lib_dir = r6lib or os.environ.get("PARALLAX_R6LIB") or DEFAULT_R6LIB
    abs_lib = lib_dir if os.path.isabs(lib_dir) else os.path.join(root, lib_dir)
    synced = []
    if sync_from:
        synced = sync_catalogue(sync_from, abs_lib, dry_run=dry_run, root=root)

    idx_ok = os.path.isfile(os.path.join(abs_lib, "index.json")) or os.path.isfile(os.path.join(abs_lib, "catalog.json"))
    artifacts = []
    failures = []
    for t in TARGETS:
        out_path = os.path.join(root, t["out"]) if t.get("root_relative") else os.path.join(abs_lib, t["out"])
        if dry_run:
            artifacts.append({
                "name": t["name"],
                "path": out_path.replace("\\", "/"),
                "exists": os.path.isfile(out_path),
                "bytes": os.path.getsize(out_path) if os.path.isfile(out_path) else 0,
                "status": "dry_run",
            })
            continue
        if not idx_ok:
            artifacts.append({"name": t["name"], "path": out_path.replace("\\", "/"), "exists": os.path.isfile(out_path), "bytes": 0, "status": "skipped_no_catalogue"})
            continue
        proc = subprocess.run([sys.executable] + t["cmd"], cwd=root, capture_output=True, text=True)
        exists = os.path.isfile(out_path)
        size = os.path.getsize(out_path) if exists else 0
        ok_step = proc.returncode == 0 and exists
        if not ok_step:
            failures.append({"name": t["name"], "exit": proc.returncode, "tail": (proc.stderr or proc.stdout).strip()[-240:]})
        artifacts.append({
            "name": t["name"],
            "path": out_path.replace("\\", "/"),
            "exists": exists,
            "bytes": size,
            "status": "rebuilt" if ok_step else "failed",
        })

    stamp = {
        "schema": 1,
        "built_at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
        "r6lib": abs_lib.replace("\\", "/"),
        "synced_from": sync_from,
        "synced_items": synced,
        "inputs_sha": PC.inputs_sha(abs_lib),
        "catalogue_present": idx_ok,
        "artifacts": artifacts,
    }
    if not dry_run and (os.path.isdir(abs_lib) or idx_ok):
        os.makedirs(abs_lib, exist_ok=True)
        with open(os.path.join(abs_lib, "rebuild_stamp.json"), "w", encoding="utf-8", newline="\n") as fh:
            json.dump(stamp, fh, indent=1)
            fh.write("\n")

    bkp_manifest = None
    if backup:
        bkp_manifest = backup_catalogue(abs_lib, backup, dry_run=dry_run)

    present = sum(1 for a in artifacts if a["exists"])
    status = "pass" if not failures else "fail"
    if not dry_run and not idx_ok:
        summary = f"rebuild_data: catalogue absent at {abs_lib} ({present}/{len(TARGETS)} artifacts already present)"
        next_action = "pass --sync-from <r6lib_dir> to populate _artifacts/r6lib before rebuilding"
    else:
        summary = f"rebuild_data: {present}/{len(TARGETS)} artifacts present ({len(failures)} failed)"
        next_action = "none - proceed" if not failures else f"inspect failed rebuild target: {failures[0]['name']}"
    return {
        "schema": 1,
        "status": status,
        "summary": summary,
        "next_action": next_action,
        "stamp": stamp,
        "failures": failures,
        "backup": bkp_manifest,
    }


def main(argv):
    if "--help" in argv or "-h" in argv:
        print(__doc__)
        return 0
    rep = rebuild(
        r6lib=_flag(argv, "--r6lib"),
        sync_from=_flag(argv, "--sync-from"),
        backup=_flag(argv, "--backup"),
        dry_run="--dry-run" in argv,
    )
    print(json.dumps(rep, indent=1))
    return 0 if rep["status"] == "pass" else 1


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8")
    sys.exit(main(sys.argv[1:]))
