"""hero_gen.py -- Backwards-compatible facade to Parallax World-Integrated 3D Prop Pipeline.

Delegates cleanly into `kit/world/prop3d/pipeline.py` so existing `world hero` callers
and tests automatically leverage the integrated 3D prop stack while preserving exact CLI
and API compatibility (`parse_args`, `image_has_alpha`, `compute_cache_key`, `build_hero_prop`).
"""

from __future__ import annotations

import argparse
import os
import sys
from typing import Any

HERE = os.path.dirname(os.path.abspath(__file__))
PROP3D_DIR = os.path.join(HERE, "prop3d")
for _d in (HERE, PROP3D_DIR):
    if _d not in sys.path:
        sys.path.insert(0, _d)

import paths as prop3d_paths  # noqa: E402
import pipeline as prop3d_pipeline  # noqa: E402

SCHEMA_VERSION = prop3d_pipeline.SCHEMA_VERSION
resolve_env_python = prop3d_paths.resolve_env_python
image_has_alpha = prop3d_pipeline.image_has_alpha
emit = prop3d_pipeline.emit


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    p = argparse.ArgumentParser(
        prog="hero_gen.py",
        description="Build a full-PBR Parallax world hero mesh via kit/world/prop3d/pipeline.py.",
    )
    p.add_argument("name", help="World mesh name (letters, digits, underscores)")
    src = p.add_mutually_exclusive_group(required=True)
    src.add_argument("--glb", help="Path to an existing .glb or .gltf model")
    src.add_argument("--image", help="Path to a concept/reference PNG/JPG image")
    src.add_argument("--prompt", help="Text description for local FLUX.2 klein 4B concept generation")
    p.add_argument("--height", type=float, required=True, help="Target uniform height in Roblox studs")
    p.add_argument("--route", choices=("auto", "organic", "hard_surface", "round", "multipart"), default="auto")
    p.add_argument("--engine", choices=("auto", "trellis2", "hunyuan", "pixal3d", "partcrafter"), default="auto")
    p.add_argument("--quads", type=int, default=6500, help="Target quad budget for Instant Meshes / QuadriFlow retopo")
    p.add_argument("--max-tris", type=int, default=16000, help="Triangle cap for world import (default: 16000)")
    p.add_argument("--tex-res", type=int, default=1024, help="Max PBR texture resolution in px (default: 1024)")
    p.add_argument("--seed", type=int, default=7, help="Deterministic seed for concept and 3D generation (default: 7)")
    p.add_argument("--res", type=int, choices=(512, 1024), default=512, help="TRELLIS.2 voxel resolution (default: 512)")
    p.add_argument("--faces", type=int, default=80000, help="Pre-retopo generator face target (default: 80000)")
    p.add_argument("--sharpen", action="store_true", help="Enable multi-view FLUX.2 texture sharpening")
    p.add_argument("--retopo", action="store_true", help="Force quad retopo even on --glb inputs")
    p.add_argument("--lookdev", action="store_true", help="Force 6-view lookdev sheet even on fast --glb inputs")
    p.add_argument("--out", default="build/worldmeshes", help="Output worldmeshes directory")
    p.add_argument("--work", default="build/worldheroes", help="Working cache directory")
    p.add_argument("--force", action="store_true", help="Ignore cached stamp and rebuild from scratch")
    return p.parse_args(argv)


def build_hero_prop(args: argparse.Namespace) -> dict[str, Any]:
    # For direct --glb imports without explicit --retopo/--lookdev, keep fast zero-retopo parity
    is_glb_only = bool(args.glb)
    make_ns = argparse.Namespace(
        cmd="make",
        name=args.name,
        glb=args.glb,
        image=args.image,
        images=None,
        prompt=args.prompt,
        cad=None,
        height=args.height,
        meters=None,
        route=getattr(args, "route", "auto"),
        engine=getattr(args, "engine", "auto"),
        quads=getattr(args, "quads", 6500),
        remesher="instant",
        max_tris=args.max_tris,
        tex_res=args.tex_res,
        bake_res=args.tex_res,
        faces=args.faces,
        fillet_mm=0.0,
        seed=args.seed,
        inner_wall=False,
        sharpen=bool(getattr(args, "sharpen", False)),
        sharpen_about="",
        hulls=False,
        no_clean=is_glb_only and not getattr(args, "retopo", False),
        no_retopo=is_glb_only and not getattr(args, "retopo", False),
        no_normal=False,
        no_lookdev=is_glb_only and not getattr(args, "lookdev", False),
        lookdev_tile=512,
        lookdev_samples=24,
        allow_warn=True,
        out=args.out,
        work=args.work,
        force=args.force,
    )
    return prop3d_pipeline.build_world_prop(make_ns)


def main(argv: list[str] | None = None) -> int:
    try:
        args = parse_args(argv)
        res = build_hero_prop(args)
        cached_tag = " (cached)" if res["cached"] else ""
        parts = (res.get("entry") or {}).get("parts") or [res["name"]]
        return emit(
            "pass",
            f"world hero {res['name']}{cached_tag}: {len(parts)} piece(s), height={args.height:g} studs -> {res['out_dir']} ({res['time_s']}s)",
            f'place in blueprint via {{ "mesh": {{ "mesh": "{res["name"]}", "pos": [x, y, z], "height": {args.height:g} }} }}',
            **res,
        )
    except SystemExit as exc:
        return int(exc.code) if isinstance(exc.code, int) else 2
    except Exception as exc:
        return emit(
            "fail",
            f"world hero failed: {exc}",
            'usage: lune run kit world hero <Name> (--glb <file> | --image <png> | --prompt "<desc>") --height <studs>',
        )


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
