"""cli.py -- Unified command router for `lune run kit world v4 <status|fetch|build|critique|export-roblox>`."""

from __future__ import annotations

import argparse
import json
import os
import subprocess
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
WORLD_DIR = os.path.dirname(HERE)
PROP3D_DIR = os.path.join(WORLD_DIR, "prop3d")
for _p in (HERE, WORLD_DIR, PROP3D_DIR):
    if _p not in sys.path:
        sys.path.insert(0, _p)

import env_materials  # noqa: E402
import paths as P  # noqa: E402
import polyhaven_catalog as PH  # noqa: E402
import roblox_export_v4  # noqa: E402
import visual_critic  # noqa: E402


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="world v4", description="Parallax World v4 Blender-Native Environment Pipeline")
    sub = ap.add_subparsers(dest="cmd", required=True)

    sub.add_parser("status", help="Show locally cached CC0 Poly Haven HDRIs, models, textures, and style modes")

    pf = sub.add_parser("fetch", help="Fetch a curated CC0 Poly Haven biome pack into local cache")
    pf.add_argument("pack", choices=sorted(PH.CURATED_PACKS.keys()))
    pf.add_argument("--hdri-res", default="4k")
    pf.add_argument("--model-res", default="1k")
    pf.add_argument("--tex-res", default="2k")

    pb = sub.add_parser("build", help="Compile scene_v4.json into editable .blend + 1080p Cycles OptiX renders")
    pb.add_argument("spec")
    pb.add_argument("--style", default=None, choices=list(env_materials.STYLE_MODES))
    pb.add_argument("--samples", type=int, default=None)

    pc = sub.add_parser("critique", help="Evaluate rendered 1080p PNG(s) with local Qwen3-VL-4B visual critic")
    pc.add_argument("images", nargs="+")
    pc.add_argument("--no-vlm", action="store_true")
    pc.add_argument("--bar", type=float, default=8.0)
    pc.add_argument("--out", default=None)

    pe = sub.add_parser("export-roblox", help="Export World v4 .blend to Roblox Studio MeshParts + POIs")
    pe.add_argument("spec")
    pe.add_argument("--style", default="cinema_blender")
    pe.add_argument("--out-meshes", default="build/worldmeshes")
    pe.add_argument("--out-world", default=None)

    args = ap.parse_args(argv)

    if args.cmd == "status":
        cached = PH.list_cached_summary()
        print(json.dumps({
            "status": "pass",
            "style_modes": list(env_materials.STYLE_MODES),
            "cached_hdris": len(cached["hdris"]),
            "cached_models": len(cached["models"]),
            "cached_textures": len(cached["textures"]),
            "packs": sorted(PH.CURATED_PACKS.keys()),
            "summary": f"World v4 ready: {len(cached['hdris'])} HDRI(s), {len(cached['models'])} CC0 model(s), {len(cached['textures'])} texture set(s)",
        }))
        return 0

    if args.cmd == "fetch":
        res = PH.fetch_pack(args.pack, hdri_res=args.hdri_res, model_res=args.model_res, tex_res=args.tex_res)
        print(json.dumps({
            "status": res["status"],
            "summary": f"Fetched pack '{args.pack}': {len(res['hdris'])} HDRIs, {len(res['models'])} models, {len(res['textures'])} textures ({res['time_s']}s)",
            "errors": res["errors"],
        }))
        return 0 if res["status"] == "pass" else 1

    if args.cmd == "build":
        spec = json.load(open(os.path.abspath(args.spec), encoding="utf-8"))
        out_dir = os.path.abspath(str(spec.get("out_dir") or os.path.join("build", "worlds_v4", spec.get("name", "world"))))
        env_materials.generate_graphic_textures(os.path.join(out_dir, "graphics"))
        blender = P.find_blender()
        if not blender:
            print(json.dumps({"status": "fail", "summary": "Blender executable not found"}))
            return 1
        cmd = [blender, "-b", "--factory-startup", "--python-exit-code", "2", "-P", os.path.join(HERE, "scene_composer.py"), "--", os.path.abspath(args.spec)]
        if args.style:
            cmd.extend(["--style", args.style])
        if args.samples:
            cmd.extend(["--samples", str(args.samples)])
        proc = subprocess.run(cmd, capture_output=True, text=True, encoding="utf-8", errors="replace", check=False)
        for line in reversed((proc.stdout or "").splitlines()):
            s = line.strip()
            if s.startswith("{") and s.endswith("}"):
                print(s)
                return 0 if proc.returncode == 0 else 1
        print(json.dumps({"status": "fail", "summary": f"world v4 build failed (exit {proc.returncode})"}))
        return 1

    if args.cmd == "critique":
        return visual_critic.main(
            list(args.images)
            + (["--no-vlm"] if args.no_vlm else [])
            + ["--bar", str(args.bar)]
            + (["--out", args.out] if args.out else [])
        )

    if args.cmd == "export-roblox":
        res = roblox_export_v4.export_v4_to_roblox(
            args.spec,
            style_mode=args.style,
            out_meshes=args.out_meshes,
            out_world=args.out_world,
        )
        res["summary"] = f"Exported {res['name']} -> {res['pieces']} Roblox MeshParts ({res['total_tris']} tris, max {res['max_piece_tris']}/piece) + {res['poi_count']} POIs"
        print(json.dumps(res))
        return 0

    return 1


if __name__ == "__main__":
    sys.exit(main())
