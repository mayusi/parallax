"""cli.py -- Unified command router for `lune run kit world v4 <status|fetch|concept|forge|compile|build|critique|export-roblox>`."""

from __future__ import annotations

import argparse
import glob
import inspect
import json
import os
import shutil
import subprocess
import sys
from typing import Any

HERE = os.path.dirname(os.path.abspath(__file__))
WORLD_DIR = os.path.dirname(HERE)
for _p in (HERE, WORLD_DIR):
    if _p not in sys.path:
        sys.path.insert(0, _p)

import asset_forge  # noqa: E402
import env_materials  # noqa: E402
import polyhaven_catalog as PH  # noqa: E402
import roblox_export_v4  # noqa: E402
import visual_critic  # noqa: E402


def _find_blender() -> str | None:
    """Locate Blender executable without relying on kit/world/prop3d."""
    env_bin = os.environ.get("BLENDER_BIN")
    if env_bin and os.path.isfile(env_bin):
        return env_bin
    on_path = shutil.which("blender")
    if on_path:
        return on_path
    candidates = sorted(
        glob.glob(r"C:\Program Files\Blender Foundation\Blender *\blender.exe"),
        reverse=True,
    )
    candidates.append(r"C:\Program Files\Blender Foundation\Blender\blender.exe")
    for cand in candidates:
        if os.path.isfile(cand):
            return cand
    return None


def build_parser() -> argparse.ArgumentParser:
    ap = argparse.ArgumentParser(prog="world v4", description="Parallax World v4 Blender-Native Environment Pipeline")
    sub = ap.add_subparsers(dest="cmd", required=True)

    sub.add_parser("status", help="Show locally cached CC0 Poly Haven HDRIs, models, textures, and style modes")

    pf = sub.add_parser("fetch", help="Fetch a curated CC0 Poly Haven biome pack into local cache")
    pf.add_argument("pack", choices=sorted(PH.CURATED_PACKS.keys()))
    pf.add_argument("--hdri-res", default="4k")
    pf.add_argument("--model-res", default="1k")
    pf.add_argument("--tex-res", default="2k")

    pco = sub.add_parser("concept", help="Generate a FLUX.2 target concept frame for a World v4 scene")
    pco.add_argument("name", help="World/scene name (outputs under build/worlds_v4/<name>/concepts/)")
    pco.add_argument("--prompt", required=True, help="Art-direction prompt for concept frame generation")
    pco.add_argument("--style", default="cinema_blender", choices=list(env_materials.STYLE_MODES))
    pco.add_argument("--out-dir", default=None, help="Optional output directory override")
    pco.add_argument("--width", type=int, default=1024)
    pco.add_argument("--height", type=int, default=576)
    pco.add_argument("--dry-run", action="store_true", help="Skip GPU inference and report planned output path")

    pfg = sub.add_parser("forge", help="Resolve a World v4 asset via Tier 1 Poly Haven, Tier 2 CAD, or vetted local mesh")
    pfg.add_argument("spec_or_id", help="Asset ID, CAD builder name, local mesh path, or JSON asset spec/manifest file")
    pfg.add_argument(
        "--source",
        default="polyhaven",
        choices=("polyhaven", "cad", "local"),
        help="Asset sourcing tier (default: polyhaven; generative 3D AI sources are disabled)",
    )
    pfg.add_argument("--res", default="1k", help="Texture/glTF resolution for Poly Haven assets (default: 1k)")
    pfg.add_argument("--path", default=None, help="Explicit local file path when --source local")

    pcm = sub.add_parser("compile", help="Compile a high-level declarative World v4.5 blueprint JSON into scene_v4.json")
    pcm.add_argument("blueprint", help="Path to declarative world blueprint JSON")
    pcm.add_argument("--out", default=None, help="Optional output path for compiled scene_v4.json")

    pb = sub.add_parser("build", help="Compile scene_v4.json into editable .blend + 1080p Cycles OptiX renders")
    pb.add_argument("spec")
    pb.add_argument("--style", default=None, choices=list(env_materials.STYLE_MODES))
    pb.add_argument("--samples", type=int, default=None)
    pb.add_argument("--no-audit-cams", action="store_true", help="Skip rendering macro forensic audit cameras")
    pb.add_argument("--force-graphics", action="store_true", help="Force-regenerate PIL signage/graphic textures")
    pb.add_argument("--cams", default=None, help="Optional comma-separated camera name filter forwarded to scene_composer")

    pc = sub.add_parser("critique", help="Evaluate rendered 1080p PNG(s) with local Qwen3-VL-4B visual critic")
    pc.add_argument("images", nargs="+")
    pc.add_argument("--no-vlm", action="store_true")
    pc.add_argument("--bar", type=float, default=8.0)
    pc.add_argument("--contact-audit", default=None, help="Optional path to contact_audit.json (auto-discovered if omitted)")
    pc.add_argument("--ref", default=None, help="Optional concept image path or prompt text for SigLIP2 alignment scoring")
    pc.add_argument("--concept", default=None, help="Optional FLUX.2 concept PNG path for SigLIP2 alignment scoring (alias for --ref)")
    pc.add_argument("--out", default=None)

    pe = sub.add_parser("export-roblox", help="Export World v4 .blend to Roblox Studio MeshParts + POIs")
    pe.add_argument("spec")
    pe.add_argument("--style", default="cinema_blender")
    pe.add_argument("--out-meshes", default="build/worldmeshes")
    pe.add_argument("--out-world", default=None)
    pe.add_argument("--bake-pbr", action="store_true", help="Bake procedural Cycles PBR maps (Diffuse/Roughness/Normal) for Roblox SurfaceAppearance")

    return ap


def _invoke_generate_concept(args: argparse.Namespace) -> dict[str, Any]:
    fn = getattr(visual_critic, "generate_concept", None)
    if not callable(fn):
        return {
            "status": "fail",
            "summary": "visual_critic.generate_concept is not available yet",
        }
    kwargs: dict[str, Any] = {
        "name": args.name,
        "prompt": args.prompt,
        "style_mode": args.style,
        "out_dir": args.out_dir,
        "width": args.width,
        "height": args.height,
    }
    try:
        params = inspect.signature(fn).parameters
        if "dry_run" in params:
            kwargs["dry_run"] = bool(args.dry_run)
        accepts_var_kw = any(p.kind == inspect.Parameter.VAR_KEYWORD for p in params.values())
        if not accepts_var_kw:
            kwargs = {k: v for k, v in kwargs.items() if k in params}
    except Exception:
        pass
    res = fn(**kwargs)
    return res if isinstance(res, dict) else {"status": "pass", "result": res}


def _invoke_forge(args: argparse.Namespace) -> dict[str, Any]:
    raw_target = str(args.spec_or_id)
    if raw_target.lower().endswith(".json") and os.path.isfile(raw_target):
        data = json.load(open(os.path.abspath(raw_target), encoding="utf-8"))
        if isinstance(data, list):
            resolved = asset_forge.resolve_manifest(data)
            return {
                "status": "pass",
                "count": len(resolved),
                "assets": resolved,
                "summary": f"Forged/resolved {len(resolved)} asset(s) from {raw_target}",
            }
        if isinstance(data, dict) and isinstance(data.get("assets"), list):
            resolved = asset_forge.resolve_manifest(data["assets"])
            return {
                "status": "pass",
                "count": len(resolved),
                "assets": resolved,
                "summary": f"Forged/resolved {len(resolved)} asset(s) from {raw_target}",
            }
        if isinstance(data, dict):
            spec = dict(data)
            spec.setdefault("source", args.source)
            if args.path is not None:
                spec["path"] = args.path
            spec.setdefault("res", args.res)
            res = asset_forge.resolve_asset(spec)
            target_desc = res.get("path") or f"builder:{res.get('builder')}"
            return {
                "status": "pass",
                **res,
                "summary": f"Resolved '{res['id']}' via {res['tier']} -> {target_desc}",
            }
        raise ValueError(f"Unsupported JSON forge spec in {raw_target}")

    spec: dict[str, Any] = {
        "id": raw_target,
        "source": args.source,
        "res": args.res,
    }
    if args.source == "local":
        local_path = args.path or raw_target
        spec["path"] = local_path
        if not args.path:
            spec["id"] = os.path.splitext(os.path.basename(local_path))[0] or raw_target

    res = asset_forge.resolve_asset(spec)
    target_desc = res.get("path") or f"builder:{res.get('builder')}"
    return {
        "status": "pass",
        **res,
        "summary": f"Resolved '{res['id']}' via {res['tier']} -> {target_desc}",
    }


def _invoke_compile(args: argparse.Namespace) -> dict[str, Any]:
    try:
        import world_director  # noqa: E402
    except ImportError as exc:
        return {
            "status": "fail",
            "summary": f"world_director module is not available yet: {exc}",
        }
    fn = getattr(world_director, "compile_blueprint_file", None)
    if not callable(fn):
        return {
            "status": "fail",
            "summary": "world_director.compile_blueprint_file is not available",
        }
    bp_path = os.path.abspath(args.blueprint)
    out_path = os.path.abspath(args.out) if args.out else None
    try:
        params = inspect.signature(fn).parameters
        if "out_json" in params:
            res = fn(bp_path, out_json=out_path)
        elif "out_path" in params:
            res = fn(bp_path, out_path=out_path)
        else:
            res = fn(bp_path, out_path) if out_path is not None else fn(bp_path)
    except Exception:
        res = fn(bp_path, out_path)
    if isinstance(res, dict):
        payload = dict(res)
        payload.setdefault("status", "pass")
        payload.setdefault("summary", f"Compiled blueprint '{bp_path}'" + (f" -> {out_path}" if out_path else ""))
        return payload
    return {"status": "pass", "result": res, "summary": f"Compiled blueprint '{bp_path}'"}


def main(argv: list[str] | None = None) -> int:
    ap = build_parser()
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

    if args.cmd == "concept":
        try:
            res = _invoke_generate_concept(args)
        except Exception as exc:
            print(json.dumps({"status": "fail", "summary": f"concept generation failed: {exc}"}))
            return 1
        print(json.dumps(res))
        return 0 if res.get("status") != "fail" else 1

    if args.cmd == "forge":
        try:
            res = _invoke_forge(args)
        except Exception as exc:
            print(json.dumps({"status": "fail", "summary": f"asset forge failed: {exc}"}))
            return 1
        print(json.dumps(res))
        return 0 if res.get("status") != "fail" else 1

    if args.cmd == "compile":
        try:
            res = _invoke_compile(args)
        except Exception as exc:
            print(json.dumps({"status": "fail", "summary": f"blueprint compile failed: {exc}"}))
            return 1
        print(json.dumps(res))
        return 0 if res.get("status") != "fail" else 1

    if args.cmd == "build":
        spec = json.load(open(os.path.abspath(args.spec), encoding="utf-8"))
        out_dir = os.path.abspath(str(spec.get("out_dir") or os.path.join("build", "worlds_v4", spec.get("name", "world"))))
        gfx_dir = os.path.join(out_dir, "graphics")
        gfx_kwargs: dict[str, Any] = {"force": bool(args.force_graphics)}
        try:
            gfx_params = inspect.signature(env_materials.generate_graphic_textures).parameters
            if "biome" in gfx_params and spec.get("biome"):
                gfx_kwargs["biome"] = str(spec["biome"])
            if "sign_title" in gfx_params and spec.get("sign_title"):
                gfx_kwargs["sign_title"] = str(spec["sign_title"])
            if "sign_subtitle" in gfx_params and spec.get("sign_subtitle"):
                gfx_kwargs["sign_subtitle"] = str(spec["sign_subtitle"])
        except Exception:
            pass
        env_materials.generate_graphic_textures(gfx_dir, **gfx_kwargs)
        blender = _find_blender()
        if not blender:
            print(json.dumps({"status": "fail", "summary": "Blender executable not found"}))
            return 1
        cmd = [blender, "-b", "--factory-startup", "--python-exit-code", "2", "-P", os.path.join(HERE, "scene_composer.py"), "--", os.path.abspath(args.spec)]
        if args.style:
            cmd.extend(["--style", args.style])
        if args.samples:
            cmd.extend(["--samples", str(args.samples)])
        if args.no_audit_cams:
            cmd.append("--no-audit-cams")
        if args.cams:
            cmd.extend(["--cams", args.cams])
        proc = subprocess.run(cmd, capture_output=True, text=True, encoding="utf-8", errors="replace", check=False)
        for line in reversed((proc.stdout or "").splitlines()):
            s = line.strip()
            if s.startswith("{") and s.endswith("}"):
                print(s)
                return 0 if proc.returncode == 0 else 1
        print(json.dumps({"status": "fail", "summary": f"world v4 build failed (exit {proc.returncode})"}))
        return 1

    if args.cmd == "critique":
        ref_arg = args.concept or args.ref
        return visual_critic.main(
            list(args.images)
            + (["--no-vlm"] if args.no_vlm else [])
            + ["--bar", str(args.bar)]
            + (["--contact-audit", args.contact_audit] if args.contact_audit else [])
            + (["--ref", ref_arg] if ref_arg else [])
            + (["--out", args.out] if args.out else [])
        )

    if args.cmd == "export-roblox":
        exp_kwargs: dict[str, Any] = {
            "style_mode": args.style,
            "out_meshes": args.out_meshes,
            "out_world": args.out_world,
        }
        try:
            exp_params = inspect.signature(roblox_export_v4.export_v4_to_roblox).parameters
            if "bake_pbr" in exp_params:
                exp_kwargs["bake_pbr"] = bool(args.bake_pbr)
        except Exception:
            pass
        res = roblox_export_v4.export_v4_to_roblox(args.spec, **exp_kwargs)
        res["summary"] = f"Exported {res['name']} -> {res['pieces']} Roblox MeshParts ({res['total_tris']} tris, max {res['max_piece_tris']}/piece) + {res['poi_count']} POIs"
        print(json.dumps(res))
        return 0

    return 1


if __name__ == "__main__":
    sys.exit(main())
