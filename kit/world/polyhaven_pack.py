"""polyhaven_pack.py — Discover and import locally cached CC0 Poly Haven 3D photogrammetry scans
(rock_face_01, boulder_01, rock_moss_set_01, rock_moss_set_02, ...) through import_blender.py
with full PBR maps (Color + Normal + Roughness + Metallic) into build/worldmeshes/.

CLI:
    python kit/world/polyhaven_pack.py [--list] [--only rock_face_01,boulder_01] [--out build/worldmeshes]
                                       [--max-tris 12000] [--tex-res 1024] [--scale 3.5714]
"""

import argparse
import json
import os
import subprocess
import sys
import tempfile

_HERE = os.path.dirname(os.path.abspath(__file__))
_REPO = os.path.abspath(os.path.join(_HERE, "..", ".."))
_KIT = os.path.join(_REPO, "kit")
if _KIT not in sys.path:
    sys.path.insert(0, _KIT)

from blender_path import find_blender  # noqa: E402

STUD_M = 0.28


def default_polyhaven_dir():
    env = os.environ.get("KIT_POLYHAVEN")
    if env:
        return env
    return os.path.join(os.path.expanduser("~"), ".cache", "roblox-kit", "polyhaven")


def discover_polyhaven_scans(cache_dir=None):
    """Return sorted list of discovered CC0 Poly Haven glTF/GLB assets `{id, name, file, split}`."""
    root = cache_dir or default_polyhaven_dir()
    if not root or not os.path.isdir(root):
        return []
    found = []
    for entry in sorted(os.listdir(root)):
        sub = os.path.join(root, entry)
        if not os.path.isdir(sub):
            continue
        cands = []
        for fn in sorted(os.listdir(sub)):
            low = fn.lower()
            if low.endswith((".gltf", ".glb")):
                cands.append(os.path.join(sub, fn))
        if not cands:
            continue
        # Prefer 2k/1k gltf over higher-res if multiple exist
        pick = next((c for c in cands if "_2k." in os.path.basename(c).lower()), None) or next(
            (c for c in cands if "_1k." in os.path.basename(c).lower()), cands[0]
        )
        is_set = "set" in entry.lower()
        found.append(
            {
                "id": entry,
                "name": f"ph_{entry}",
                "file": pick.replace(os.sep, "/"),
                "split": is_set,
            }
        )
    return found


def import_polyhaven_pack(
    out_dir=None,
    cache_dir=None,
    only=None,
    max_tris=12000,
    tex_res=1024,
    scale=None,
):
    """Import discovered Poly Haven rock scans via import_blender.py into out_dir."""
    scans = discover_polyhaven_scans(cache_dir=cache_dir)
    if only:
        wanted = {s.strip().lower() for s in only if s.strip()}
        scans = [s for s in scans if s["id"].lower() in wanted or s["name"].lower() in wanted]
    if not scans:
        return {
            "status": "fail",
            "summary": f"polyhaven rockpack: no cached scans found in {cache_dir or default_polyhaven_dir()}",
            "next_action": "fetch CC0 Poly Haven scans into ~/.cache/roblox-kit/polyhaven/ or check --only",
            "imported": [],
        }

    blender = find_blender()
    if not blender:
        return {
            "status": "fail",
            "summary": "polyhaven rockpack: Blender executable not found",
            "next_action": "install Blender 4.5+ or set BLENDER",
            "imported": [],
        }

    out = os.path.abspath(out_dir or os.path.join(_REPO, "build", "worldmeshes"))
    os.makedirs(out, exist_ok=True)
    sc = float(scale) if scale is not None else round(1.0 / STUD_M, 4)

    items = []
    for s in scans:
        items.append(
            {
                "name": s["name"],
                "file": s["file"],
                "split": bool(s["split"]),
                "recentre": True,
                "maxTris": int(max_tris),
                "texRes": int(tex_res),
                "scale": sc,
                "scan": {"source": "polyhaven_cc0", "id": s["id"], "studs_per_m": sc},
            }
        )

    with tempfile.NamedTemporaryFile("w", suffix=".json", delete=False, encoding="utf-8") as tf:
        json.dump(items, tf, indent=2)
        items_path = tf.name
    try:
        res = subprocess.run(
            [
                blender,
                "-b",
                "--factory-startup",
                "--python-exit-code",
                "2",
                "-P",
                os.path.join(_HERE, "import_blender.py"),
                "--",
                items_path,
                out,
            ],
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
        )
    finally:
        if os.path.isfile(items_path):
            os.remove(items_path)

    verdict_line = next((ln for ln in reversed(res.stdout.splitlines()) if ln.strip().startswith("{")), None)
    parsed = json.loads(verdict_line) if verdict_line else {}
    ok = res.returncode == 0 and parsed.get("status") == "pass"
    return {
        "status": "pass" if ok else "fail",
        "summary": parsed.get("summary") or (res.stderr.strip() or "polyhaven rockpack failed"),
        "next_action": "place ph_* photogrammetry rocks in blueprint mesh/cliffs/scatter steps"
        if ok
        else (parsed.get("next_action") or "inspect Blender stderr"),
        "out": out.replace(os.sep, "/"),
        "scans": [s["name"] for s in scans],
    }


def main(argv=None):
    ap = argparse.ArgumentParser(prog="kit world rockpack")
    ap.add_argument("--list", action="store_true", help="List discovered cached Poly Haven scans without importing")
    ap.add_argument("--only", default="", help="Comma-separated scan IDs (e.g. rock_face_01,boulder_01)")
    ap.add_argument("--out", default=os.path.join(_REPO, "build", "worldmeshes"), help="Output worldmeshes directory")
    ap.add_argument("--cache", default=None, help="Override Poly Haven cache directory")
    ap.add_argument("--max-tris", type=int, default=12000)
    ap.add_argument("--tex-res", type=int, default=1024)
    ap.add_argument("--scale", type=float, default=None, help="Scale multiplier (default: 1/0.28 studs per metre)")
    args = ap.parse_args(argv)

    if args.list:
        scans = discover_polyhaven_scans(cache_dir=args.cache)
        print(
            json.dumps(
                {
                    "status": "pass",
                    "summary": f"{len(scans)} cached Poly Haven scan(s) available",
                    "next_action": "lune run parallax world rockpack",
                    "scans": scans,
                }
            )
        )
        return 0

    only = [x.strip() for x in args.only.split(",") if x.strip()] if args.only else None
    result = import_polyhaven_pack(
        out_dir=args.out,
        cache_dir=args.cache,
        only=only,
        max_tris=args.max_tris,
        tex_res=args.tex_res,
        scale=args.scale,
    )
    print(json.dumps(result))
    return 0 if result["status"] == "pass" else 1


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
