"""export3d_cli.py — CLI runner for `lune run kit export3d`.

Unified multi-engine 3D export front door targeting Roblox Studio, Godot 4,
Unreal Engine 5, Unity, or all engines simultaneously:
  ``export3d <file.blend> --name <Asset> --engine roblox|godot4|unreal5|unity|all
             [--lods] [--collision] [--pbr-parity] [--unit-scale studs|meters] [--out <dir>]``

Delegates to:
  - ``kit/blender/lod_chain.py`` (``--lods``)
  - ``kit/blender/collision_build.py`` (``--collision``)
  - ``kit/blender/game_fidelity.py`` (``--pbr-parity``)
  - ``kit/engines`` (``emit_asset``) & ``kit/core/export_profiles.py``

Emits Parallax's JSON contract (``{"schema": 1, "status": "pass"|"fail", "summary": ..., "next_action": ...}``).
Runs 100% locally on Tier 0-1 CPU PCs with zero mandatory GPU or cloud dependencies.
"""

from __future__ import annotations

import argparse
import json
import os
import subprocess
import sys
import time
from typing import Any

HERE = os.path.dirname(os.path.abspath(__file__))
REPO = os.path.abspath(os.path.join(HERE, "..", ".."))
KIT_DIR = os.path.join(REPO, "kit")
BLENDER_DIR = os.path.join(KIT_DIR, "blender")
CORE_DIR = os.path.join(KIT_DIR, "core")
ENGINES_DIR = os.path.join(KIT_DIR, "engines")

for _p in (KIT_DIR, BLENDER_DIR, CORE_DIR, ENGINES_DIR, HERE):
    if _p not in sys.path:
        sys.path.insert(0, _p)

VALID_ENGINES = ("roblox", "godot4", "unreal5", "unity", "all")


def emit(status: str, summary: str, next_action: str, **extra: Any) -> int:
    payload = {
        "schema": 1,
        "status": status,
        "summary": summary,
        "next_action": next_action,
        **extra,
    }
    print(json.dumps(payload, ensure_ascii=True, default=str))
    return 0 if status == "pass" else 1


def _find_blender_exe(explicit: str = "") -> str | None:
    if explicit and os.path.isfile(explicit):
        return explicit
    try:
        from blender_path import find_blender  # noqa: PLC0415

        found = find_blender()
        if found and os.path.isfile(found):
            return found
    except Exception:  # noqa: BLE001
        pass
    for var in ("KIT_BLENDER", "BLENDER"):
        cand = os.environ.get(var, "")
        if cand and os.path.isfile(cand):
            return cand
    return None


def _last_json_line(text: str) -> dict[str, Any] | None:
    for line in reversed((text or "").splitlines()):
        s = line.strip()
        if s.startswith("{") and s.endswith("}"):
            try:
                parsed = json.loads(s)
                if isinstance(parsed, dict) and parsed.get("schema") == 1:
                    return parsed
            except json.JSONDecodeError:
                continue
    return None


def _emit_roblox_package(
    name: str,
    mesh_objs: list[Any],
    out_dir: str,
    lod_objs: list[Any] | None = None,
    collision_objs: list[Any] | None = None,
) -> dict[str, Any]:
    """Emit a Roblox Studio export bundle (FBX/GLB + SurfaceAppearance profile manifest)."""
    import bpy  # noqa: PLC0415
    import export_profiles  # noqa: PLC0415

    prof = export_profiles.get_profile("roblox")
    base = export_profiles._clean_base_name(name)
    abs_out = os.path.abspath(out_dir)
    os.makedirs(abs_out, exist_ok=True)

    export_objs = list(mesh_objs) + list(lod_objs or []) + list(collision_objs or [])
    prev_sel = [o for o in bpy.context.scene.objects if o.select_get()]
    prev_active = bpy.context.view_layer.objects.active
    for o in bpy.context.scene.objects:
        o.select_set(False)
    for o in export_objs:
        if o.name not in bpy.context.scene.collection.objects:
            try:
                bpy.context.scene.collection.objects.link(o)
            except RuntimeError:
                pass
        o.select_set(True)
    if export_objs:
        bpy.context.view_layer.objects.active = export_objs[0]

    mesh_path = os.path.join(abs_out, f"{base}.fbx")
    exported_format = "fbx"
    try:
        bpy.ops.export_scene.fbx(
            filepath=mesh_path,
            use_selection=True,
            object_types={"MESH"},
            use_mesh_modifiers=True,
            mesh_smooth_type="FACE",
            add_leaf_bones=False,
            axis_forward="-Z",
            axis_up="Y",
        )
    except Exception:  # noqa: BLE001
        mesh_path = os.path.join(abs_out, f"{base}.glb")
        exported_format = "glb"
        bpy.ops.export_scene.gltf(
            filepath=mesh_path,
            use_selection=True,
            export_format="GLB",
        )
    finally:
        for o in bpy.context.scene.objects:
            o.select_set(False)
        for o in prev_sel:
            if o.name in bpy.data.objects:
                o.select_set(True)
        bpy.context.view_layer.objects.active = prev_active

    manifest = {
        "engine": "roblox",
        "name": base,
        "format": exported_format,
        "mesh_file": os.path.basename(mesh_path),
        "profile": prof.to_dict(),
        "mesh_objects": [o.name for o in mesh_objs],
        "lod_objects": [o.name for o in (lod_objs or [])],
        "collision_objects": [o.name for o in (collision_objs or [])],
        "total_tris": sum(sum(max(0, len(p.vertices) - 2) for p in o.data.polygons) for o in mesh_objs),
    }
    manifest_path = os.path.join(abs_out, f"{base}_roblox_manifest.json")
    with open(manifest_path, "w", encoding="utf-8") as fh:
        json.dump(manifest, fh, indent=2)

    return {
        "engine": "roblox",
        "ok": os.path.isfile(mesh_path) and os.path.isfile(manifest_path),
        "out_dir": abs_out,
        "mesh_path": mesh_path,
        "manifest_path": manifest_path,
        "files": [mesh_path, manifest_path],
    }


def _blender_export(args: argparse.Namespace) -> int:
    import bpy  # noqa: PLC0415
    import collision_build  # noqa: PLC0415
    import engines as kit_engines  # noqa: PLC0415
    import game_fidelity  # noqa: PLC0415
    import lod_chain  # noqa: PLC0415

    t0 = time.time()
    mesh_objs = [o for o in bpy.data.objects if o.type == "MESH" and len(o.data.polygons) > 0]
    if not mesh_objs:
        return emit(
            "fail",
            f"export3d: no non-empty MESH objects in {os.path.basename(args.blend)}",
            "verify that the input .blend contains at least one mesh object",
        )

    out_dir = os.path.abspath(args.out or os.path.join(REPO, "build", "exports", args.name))
    os.makedirs(out_dir, exist_ok=True)

    master_copies: list[Any] = []
    if args.pbr_parity:
        for obj in mesh_objs:
            dup = obj.copy()
            dup.data = obj.data.copy()
            dup.name = f"__master_{obj.name}"
            bpy.context.scene.collection.objects.link(dup)
            master_copies.append(dup)

    lod_objs: list[Any] = []
    lod_summary: dict[str, Any] | None = None
    if args.lods:
        levels_out = []
        for obj in mesh_objs:
            lres = lod_chain.build_lod_chain(obj, unit_scale=args.unit_scale, link_to_scene=True)
            obj_map = lres.get("objects") or {}
            for lvl_key in sorted(obj_map.keys()):
                if lvl_key != "LOD0" and obj_map[lvl_key] is not None:
                    lod_objs.append(obj_map[lvl_key])
            levels_out.append({
                "source": obj.name,
                "base_tris": lres.get("base_tris"),
                "levels": lres.get("levels"),
                "all_pass_screen_error": lres.get("all_pass_screen_error"),
            })
        lod_summary = {
            "count": len(lod_objs),
            "chains": levels_out,
        }

    collision_objs: list[Any] = []
    collision_summary: dict[str, Any] | None = None
    if args.collision:
        col_profile = "roblox" if args.engine in ("roblox", "all") else args.engine
        col_reports = []
        for obj in mesh_objs:
            cres = collision_build.build_collision_hulls(obj, profile=col_profile)
            collision_objs.extend(cres.get("collider_objects") or [])
            col_reports.append({
                "source": obj.name,
                "hull_count": cres.get("hull_count"),
                "collider_names": cres.get("collider_names"),
                "ok": cres.get("ok"),
            })
        collision_summary = {
            "total_hulls": len(collision_objs),
            "parts": col_reports,
        }

    parity_summary: dict[str, Any] | None = None
    if args.pbr_parity:
        parity_dir = os.path.join(out_dir, "pbr_parity")
        try:
            pres = game_fidelity.check_lit_pbr_parity(
                master_copies,
                mesh_objs,
                out_dir=parity_dir,
                views=2,
                res=256,
                samples=8,
                engine="CYCLES",
                prefer_gpu=False,
            )
            parity_summary = {
                "ok": bool(pres.get("ok", pres.get("pass", True))),
                "mean_ssim": pres.get("mean_ssim"),
                "min_ssim": pres.get("min_ssim"),
                "mean_delta_e": pres.get("mean_delta_e"),
                "strip_path": pres.get("strip_path"),
            }
        finally:
            for dup in master_copies:
                d_me = dup.data
                bpy.data.objects.remove(dup, do_unlink=True)
                if d_me and d_me.users == 0:
                    bpy.data.meshes.remove(d_me)

    # Engine emissions
    exports: dict[str, Any] = {}
    all_ok = True
    if args.engine == "roblox":
        rbx_res = _emit_roblox_package(args.name, mesh_objs, out_dir, lod_objs=lod_objs, collision_objs=collision_objs)
        exports["roblox"] = rbx_res
        all_ok = bool(rbx_res.get("ok"))
    elif args.engine in ("godot4", "unreal5", "unity"):
        eng_res = kit_engines.emit_asset(
            args.engine,
            args.name,
            mesh_objs,
            out_dir,
            lod_objs=lod_objs or None,
            collision_objs=collision_objs or None,
            source_unit_scale=args.unit_scale,
        )
        exports[args.engine] = eng_res
        all_ok = bool(eng_res.get("ok"))
    else:
        # "all": emit Godot 4, Unreal 5, Unity via kit/engines.emit_asset("all", ...) + Roblox subfolder
        multi = kit_engines.emit_asset(
            "all",
            args.name,
            mesh_objs,
            out_dir,
            lod_objs=lod_objs or None,
            collision_objs=collision_objs or None,
            source_unit_scale=args.unit_scale,
        )
        for k, v in (multi.get("results") or {}).items():
            exports[k] = v
        rbx_res = _emit_roblox_package(
            args.name,
            mesh_objs,
            os.path.join(out_dir, "roblox"),
            lod_objs=lod_objs,
            collision_objs=collision_objs,
        )
        exports["roblox"] = rbx_res
        all_ok = bool(multi.get("ok")) and bool(rbx_res.get("ok"))

    if parity_summary is not None and not parity_summary.get("ok"):
        all_ok = False

    elapsed = round(time.time() - t0, 2)
    report_path = os.path.join(out_dir, f"{args.name}_export3d_report.json")
    report = {
        "name": args.name,
        "blend": os.path.abspath(args.blend),
        "engine": args.engine,
        "unit_scale": args.unit_scale,
        "out_dir": out_dir,
        "engines_emitted": sorted(exports.keys()),
        "lods": lod_summary,
        "collision": collision_summary,
        "pbr_parity": parity_summary,
        "exports": exports,
        "elapsed_s": elapsed,
        "ok": all_ok,
    }
    with open(report_path, "w", encoding="utf-8") as fh:
        json.dump(report, fh, indent=2, default=str)

    eng_list = ", ".join(sorted(exports.keys()))
    extras = []
    if lod_summary:
        extras.append(f"{lod_summary['count']} LOD(s)")
    if collision_summary:
        extras.append(f"{collision_summary['total_hulls']} hull(s)")
    if parity_summary:
        extras.append(f"SSIM={parity_summary.get('mean_ssim')}")
    extra_str = f" [{', '.join(extras)}]" if extras else ""

    return emit(
        "pass" if all_ok else "fail",
        f"export3d {args.name} -> {eng_list}{extra_str} in {elapsed}s ({out_dir})",
        f"inspect exported bundles and {report_path}",
        name=args.name,
        engine=args.engine,
        engines_emitted=sorted(exports.keys()),
        out_dir=out_dir,
        report_path=report_path,
        lods=lod_summary,
        collision=collision_summary,
        pbr_parity=parity_summary,
    )


def build_parser() -> argparse.ArgumentParser:
    ap = argparse.ArgumentParser(
        prog="export3d_cli.py",
        description="Parallax v4 multi-engine 3D export CLI (Roblox, Godot 4, Unreal 5, Unity, or all).",
    )
    ap.add_argument("blend", help="Path to input .blend file")
    ap.add_argument("--name", required=True, help="Asset name for exported files and manifests")
    ap.add_argument("--engine", default="all", choices=VALID_ENGINES, help="Target engine (roblox|godot4|unreal5|unity|all)")
    ap.add_argument("--lods", action="store_true", help="Generate LOD1..LOD3 chain via lod_chain before export")
    ap.add_argument("--collision", action="store_true", help="Generate engine-named collision hulls via collision_build")
    ap.add_argument("--pbr-parity", dest="pbr_parity", action="store_true", help="Run CPU Cycles lit PBR parity verification")
    ap.add_argument("--unit-scale", dest="unit_scale", default="studs", help="Source .blend unit scale (studs|meters|cm|mm|auto)")
    ap.add_argument("--out", default="", help="Output directory (defaults to build/exports/<name>)")
    ap.add_argument("--blender", default="", help="Optional explicit Blender executable path")
    ap.add_argument("--__blender-worker", dest="blender_worker", action="store_true", help=argparse.SUPPRESS)
    return ap


def main(argv: list[str] | None = None) -> int:
    raw = list(sys.argv[1:] if argv is None else argv)
    if "--" in raw:
        raw = raw[raw.index("--") + 1 :]
    ap = build_parser()
    if not raw:
        return emit(
            "fail",
            "export3d: missing <file.blend> and --name <Asset>",
            "lune run kit export3d <file.blend> --name <Asset> --engine roblox|godot4|unreal5|unity|all",
            usage=True,
        )
    try:
        args = ap.parse_args(raw)
    except SystemExit as exc:
        code = int(exc.code) if isinstance(exc.code, int) else 1
        if code == 0:
            return 0
        return emit(
            "fail",
            "export3d: invalid arguments (see --help)",
            "lune run kit export3d --help",
            usage=True,
        )

    if not os.path.isfile(args.blend):
        return emit(
            "fail",
            f"export3d: input file not found: {args.blend}",
            "pass an existing .blend file path",
        )

    if "bpy" in sys.modules:
        return _blender_export(args)

    exe = _find_blender_exe(args.blender)
    if not exe:
        return emit(
            "fail",
            "export3d: Blender 5.2+ executable not found",
            "install Blender 5.2+ or set BLENDER / KIT_BLENDER env var",
        )

    inner = [
        os.path.abspath(args.blend),
        "--name",
        args.name,
        "--engine",
        args.engine,
        "--unit-scale",
        args.unit_scale,
        "--__blender-worker",
    ]
    if args.lods:
        inner.append("--lods")
    if args.collision:
        inner.append("--collision")
    if args.pbr_parity:
        inner.append("--pbr-parity")
    if args.out:
        inner += ["--out", os.path.abspath(args.out)]

    cmd = [
        exe,
        "-b",
        "--factory-startup",
        os.path.abspath(args.blend),
        "-P",
        os.path.abspath(__file__),
        "--",
        *inner,
    ]
    proc = subprocess.run(cmd, capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=900)
    payload = _last_json_line(proc.stdout)
    if payload is not None:
        print(json.dumps(payload, ensure_ascii=True, default=str))
        return 0 if payload.get("status") == "pass" else 1
    tail = ((proc.stderr or "") + "\n" + (proc.stdout or "")).strip().splitlines()[-8:]
    return emit(
        "fail",
        f"export3d: Blender worker exited with code {proc.returncode} without JSON result",
        "inspect Blender stderr below and retry",
        tail="\n".join(tail),
    )


if __name__ == "__main__":
    sys.exit(main())
