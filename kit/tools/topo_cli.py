"""topo_cli.py — CLI runner for `lune run kit topo <audit|optimize|bench|stress|craft|critic>`.

Exposes Parallax's v4/v5 topology & craft QA pipeline from both Python 3.11 and Luau CLI:
  - ``audit <file.blend> [--unit-scale studs|meters] [--profile hardsurface|organic] [--json <out>]``
  - ``optimize <file.blend> [--mode hard|organic|auto] [--holes] [--harmony] [--out <file.blend>]``
  - ``bench [--assets ...] [--render-dir <dir>] [--json <out>]``
  - ``stress <file.blend> [--unit-scale meters] [--out-dir <dir>] [--skip-parity]``
  - ``craft <file.blend> [--unit-scale studs|meters] [--profile hardsurface|organic|hybrid] [--json <out>]``
  - ``critic <file.blend> --out <strip.png> [--res 384] [--samples 16] [--title "..."]``

Emits Parallax's standard JSON contract on stdout:
  ``{"schema": 1, "status": "pass"|"fail", "summary": ..., "next_action": ...}``
Works 100% locally on Tier 0-1 CPU PCs with zero mandatory GPU or cloud dependencies.
"""

from __future__ import annotations

import argparse
import json
import os
import subprocess
import sys
import tempfile
import time
from typing import Any

HERE = os.path.dirname(os.path.abspath(__file__))
REPO = os.path.abspath(os.path.join(HERE, "..", ".."))
KIT_DIR = os.path.join(REPO, "kit")
BLENDER_DIR = os.path.join(KIT_DIR, "blender")
BENCH_DIR = os.path.join(KIT_DIR, "test", "benchmarks")

for _p in (KIT_DIR, BLENDER_DIR, HERE):
    if _p not in sys.path:
        sys.path.insert(0, _p)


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


def _run_in_blender(blend_path: str, inner_args: list[str], explicit_blender: str = "", timeout: int = 900) -> int:
    exe = _find_blender_exe(explicit_blender)
    if not exe:
        return emit(
            "fail",
            "topo: Blender 5.2+ executable not found",
            "install Blender 5.2+ or set BLENDER / KIT_BLENDER env var",
        )
    cmd = [
        exe,
        "-b",
        "--factory-startup",
        os.path.abspath(blend_path),
        "-P",
        os.path.abspath(__file__),
        "--",
        *inner_args,
    ]
    proc = subprocess.run(cmd, capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=timeout)
    payload = _last_json_line(proc.stdout)
    if payload is not None:
        print(json.dumps(payload, ensure_ascii=True, default=str))
        return 0 if payload.get("status") == "pass" else 1
    tail = ((proc.stderr or "") + "\n" + (proc.stdout or "")).strip().splitlines()[-8:]
    return emit(
        "fail",
        f"topo: Blender worker exited with code {proc.returncode} without JSON result",
        "inspect Blender stderr below and retry",
        tail="\n".join(tail),
    )


# ------------------------------------------------------------------
# In-Blender execution handlers
# ------------------------------------------------------------------


def _blender_audit(args: argparse.Namespace) -> int:
    import bpy  # noqa: PLC0415
    import topo_audit  # noqa: PLC0415

    t0 = time.time()
    mesh_objs = [o for o in bpy.data.objects if o.type == "MESH" and len(o.data.polygons) > 0]
    if not mesh_objs:
        return emit(
            "fail",
            f"topo audit: no non-empty MESH objects in {os.path.basename(args.blend)}",
            "check that the .blend file contains at least one mesh object",
        )

    per_object: list[dict[str, Any]] = []
    passed = 0
    total_tris = 0
    total_ngons = 0
    total_slivers = 0
    failed_names: list[str] = []

    for obj in sorted(mesh_objs, key=lambda o: o.name):
        rep = topo_audit.audit_object(
            obj,
            profile=args.profile,
            unit_scale=args.unit_scale,
        )
        ok = bool(rep.get("pass"))
        if ok:
            passed += 1
        else:
            failed_names.append(obj.name)
        arity = rep.get("arity") or {}
        slivers = rep.get("slivers") or {}
        total_tris += int(arity.get("tris", 0))
        total_ngons += int(arity.get("ngons", 0))
        total_slivers += int(slivers.get("count", 0))
        per_object.append({
            "name": obj.name,
            "pass": ok,
            "tris": int(arity.get("tris", 0)),
            "quad_rate": round(float(arity.get("quad_rate", 0.0)), 4),
            "ngons": int(arity.get("ngons", 0)),
            "slivers": int(slivers.get("count", 0)),
            "sliver_share": round(float(slivers.get("share", 0.0)), 5),
            "star_pole_rate": round(float((rep.get("poles") or {}).get("star_pole_rate", 0.0)), 5),
            "flat_waste_share": round(float((rep.get("flat_waste") or {}).get("share", 0.0)), 5),
            "sharp_seam_sync": round(float((rep.get("sharp_seam") or {}).get("sync_rate", 1.0)), 4),
            "failures": list(rep.get("failures") or []),
        })

    total = len(per_object)
    pass_rate = round(passed / max(1, total), 4)
    report = {
        "blend": os.path.abspath(args.blend),
        "unit_scale": args.unit_scale,
        "profile": args.profile,
        "blender_version": ".".join(str(x) for x in bpy.app.version),
        "elapsed_s": round(time.time() - t0, 2),
        "total_objects": total,
        "passed_objects": passed,
        "failed_objects": total - passed,
        "pass_rate": pass_rate,
        "total_tris": total_tris,
        "total_ngons": total_ngons,
        "total_slivers": total_slivers,
        "failed_names": failed_names,
        "objects": per_object,
    }

    if args.json_out:
        out_abs = os.path.abspath(args.json_out)
        os.makedirs(os.path.dirname(out_abs) or ".", exist_ok=True)
        with open(out_abs, "w", encoding="utf-8") as fh:
            json.dump(report, fh, indent=2)

    all_pass = passed == total
    status = "pass" if all_pass else "fail"
    summary = (
        f"topo audit ({os.path.basename(args.blend)}): {passed}/{total} passed ({pass_rate:.1%}), "
        f"{total_tris} tris, {total_ngons} ngons, {total_slivers} slivers [{args.unit_scale}]"
    )
    next_action = (
        f"ready for export: lune run kit export3d {args.blend} --name <Asset> --engine all"
        if all_pass
        else f"optimize failing meshes ({', '.join(failed_names[:5])}): lune run kit topo optimize {args.blend} --mode auto"
    )
    return emit(
        status,
        summary,
        next_action,
        json_out=os.path.abspath(args.json_out) if args.json_out else None,
        total_objects=total,
        passed_objects=passed,
        failed_objects=total - passed,
        pass_rate=pass_rate,
        total_tris=total_tris,
        total_ngons=total_ngons,
        total_slivers=total_slivers,
        failed_names=failed_names,
        report=report,
    )


def _classify_mesh_mode(obj) -> str:
    """Heuristically classify a Blender mesh object as 'hard' or 'organic'."""
    import bmesh  # noqa: PLC0415
    import math  # noqa: PLC0415

    bm = bmesh.new()
    bm.from_mesh(obj.data)
    bm.edges.ensure_lookup_table()
    sharp_thresh = math.radians(30.0)
    n_edges = len(bm.edges)
    sharp = 0
    for e in bm.edges:
        if len(e.link_faces) == 2:
            if (not e.smooth) or e.calc_face_angle(0.0) >= sharp_thresh:
                sharp += 1
    bm.free()
    sharp_ratio = sharp / max(1, n_edges)
    return "hard" if sharp_ratio >= 0.08 or n_edges <= 400 else "organic"


def _blender_optimize(args: argparse.Namespace) -> int:
    import bpy  # noqa: PLC0415
    import retopo_hardsurface  # noqa: PLC0415
    import retopo_organic  # noqa: PLC0415
    import topo_audit  # noqa: PLC0415
    import topo_harmony  # noqa: PLC0415
    import topo_holes  # noqa: PLC0415

    t0 = time.time()
    mesh_objs = [o for o in bpy.data.objects if o.type == "MESH" and len(o.data.polygons) > 0]
    if not mesh_objs:
        return emit(
            "fail",
            f"topo optimize: no non-empty MESH objects in {os.path.basename(args.blend)}",
            "check that the .blend file contains at least one mesh object",
        )

    tris_before = 0
    passed_before = 0
    for obj in mesh_objs:
        rep = topo_audit.audit_object(obj, unit_scale=args.unit_scale)
        tris_before += int((rep.get("arity") or {}).get("tris", 0))
        if rep.get("pass"):
            passed_before += 1

    modules_used: list[str] = []
    per_object_modes: dict[str, str] = {}
    hard_objs = []

    for obj in sorted(mesh_objs, key=lambda o: o.name):
        chosen = _classify_mesh_mode(obj) if args.mode == "auto" else args.mode
        per_object_modes[obj.name] = chosen
        cur_tris = sum(max(0, len(p.vertices) - 2) for p in obj.data.polygons)
        target = args.target_tris if args.target_tris and args.target_tris > 0 else max(32, cur_tris)

        if chosen == "hard":
            hard_objs.append(obj)
            if args.holes:
                try:
                    topo_holes.retopo_planar_holes(obj, unit_scale=args.unit_scale)
                    if "topo_holes" not in modules_used:
                        modules_used.append("topo_holes")
                except Exception:  # noqa: BLE001
                    pass
            retopo_hardsurface.optimize_hardsurface(
                obj,
                target_tris=target,
                unit_scale=args.unit_scale,
            )
            if "retopo_hardsurface" not in modules_used:
                modules_used.append("retopo_hardsurface")
        else:
            high_copy = obj.copy()
            high_copy.data = obj.data.copy()
            high_copy.name = f"__high_{obj.name}"
            bpy.context.scene.collection.objects.link(high_copy)
            try:
                retopo_organic.retopo_organic(
                    obj,
                    high_copy,
                    target_tris=max(64, int(target)),
                    unit_scale=args.unit_scale,
                )
                if "retopo_organic" not in modules_used:
                    modules_used.append("retopo_organic")
            finally:
                hc_data = high_copy.data
                bpy.data.objects.remove(high_copy, do_unlink=True)
                if hc_data and hc_data.users == 0:
                    bpy.data.meshes.remove(hc_data)

    harmony_report = None
    if args.harmony and hard_objs:
        try:
            harmony_report = topo_harmony.harmonize_assembly(hard_objs, unit_scale=args.unit_scale)
            if "topo_harmony" not in modules_used:
                modules_used.append("topo_harmony")
        except Exception:  # noqa: BLE001
            harmony_report = None

    tris_after = 0
    passed_after = 0
    for obj in mesh_objs:
        prof = "organic" if per_object_modes.get(obj.name) == "organic" else "hardsurface"
        rep = topo_audit.audit_object(obj, profile=prof, unit_scale=args.unit_scale)
        tris_after += int((rep.get("arity") or {}).get("tris", 0))
        if rep.get("pass"):
            passed_after += 1

    if args.out:
        out_abs = os.path.abspath(args.out)
    else:
        stem, ext = os.path.splitext(os.path.abspath(args.blend))
        out_abs = f"{stem}_optimized{ext or '.blend'}"
    os.makedirs(os.path.dirname(out_abs) or ".", exist_ok=True)
    bpy.ops.wm.save_as_mainfile(filepath=out_abs)

    elapsed = round(time.time() - t0, 2)
    total = len(mesh_objs)
    summary = (
        f"topo optimize ({os.path.basename(args.blend)}, mode={args.mode}): "
        f"{tris_before} -> {tris_after} tris, audit {passed_before}/{total} -> {passed_after}/{total} "
        f"in {elapsed}s -> {os.path.basename(out_abs)}"
    )
    return emit(
        "pass",
        summary,
        f"audit result: lune run kit topo audit {out_abs} --unit-scale {args.unit_scale}",
        mode=args.mode,
        out_blend=out_abs,
        unit_scale=args.unit_scale,
        modules_used=modules_used,
        per_object_modes=per_object_modes,
        tris_before=tris_before,
        tris_after=tris_after,
        passed_before=passed_before,
        passed_after=passed_after,
        total_objects=total,
        harmony=harmony_report,
        elapsed_s=elapsed,
    )


def _select_asset_mesh_objects(bpy):
    """Return non-empty asset mesh objects in the active scene, excluding lookdev studio rigs."""
    scene_objs = [
        o
        for o in bpy.context.scene.objects
        if o.type == "MESH" and not o.get("rbx_lookdev_rig") and len(o.data.polygons) > 0
    ]
    if scene_objs:
        return sorted(scene_objs, key=lambda o: o.name)
    all_objs = [
        o
        for o in bpy.data.objects
        if o.type == "MESH" and not o.get("rbx_lookdev_rig") and len(o.data.polygons) > 0
    ]
    return sorted(all_objs, key=lambda o: o.name)


def _blender_craft(args: argparse.Namespace) -> int:
    import bpy  # noqa: PLC0415
    import craft_audit  # noqa: PLC0415

    t0 = time.time()
    mesh_objs = _select_asset_mesh_objects(bpy)
    if not mesh_objs:
        return emit(
            "fail",
            f"topo craft: no non-empty asset MESH objects in {os.path.basename(args.blend)}",
            "check that the .blend file contains at least one mesh object",
        )

    res = craft_audit.audit_asset_craft(
        mesh_objs,
        unit_scale=args.unit_scale,
        profile=args.profile,
    )
    elapsed = round(time.time() - t0, 2)
    craft_score = float(res.get("craft_score", 0.0))
    grade = str(res.get("grade", "F"))
    pillars = res.get("pillars") or {}
    diagnostics = res.get("diagnostics") or {}
    anti_ai_tells = list(res.get("anti_ai_tells") or [])
    actionable_fixes = list(res.get("actionable_fixes") or [])

    report = {
        "blend": os.path.abspath(args.blend),
        "blender_version": ".".join(str(x) for x in bpy.app.version),
        "object_count": len(mesh_objs),
        "object_names": [o.name for o in mesh_objs],
        "elapsed_s": elapsed,
        **res,
    }

    if args.json_out:
        out_abs = os.path.abspath(args.json_out)
        os.makedirs(os.path.dirname(out_abs) or ".", exist_ok=True)
        with open(out_abs, "w", encoding="utf-8") as fh:
            json.dump(report, fh, indent=2)

    min_score = float(getattr(args, "min_score", 75.0))
    passed = craft_score >= min_score
    status = "pass" if passed else "fail"
    uv_score = (diagnostics.get("uv_distortion") or {}).get("score")
    uv_note = f", uv_distortion={uv_score}" if uv_score is not None else ""
    summary = (
        f"topo craft ({os.path.basename(args.blend)}): {grade} ({craft_score:.1f}/100, "
        f"{len(mesh_objs)} mesh(es), {len(anti_ai_tells)} tell(s){uv_note}) [{args.profile}/{args.unit_scale}]"
    )
    if passed:
        next_action = f"render 5-pass diagnostic strip: lune run kit topo critic {args.blend} --out build/critic_strip.png"
    elif actionable_fixes:
        next_action = actionable_fixes[0]
    else:
        next_action = f"inspect craft diagnostics and raise score >= {min_score:.0f}"

    return emit(
        status,
        summary,
        next_action,
        craft_score=craft_score,
        grade=grade,
        pillars=pillars,
        diagnostics=diagnostics,
        anti_ai_tells=anti_ai_tells,
        actionable_fixes=actionable_fixes,
        profile=args.profile,
        unit_scale=args.unit_scale,
        object_count=len(mesh_objs),
        min_score=min_score,
        json_out=os.path.abspath(args.json_out) if args.json_out else None,
        elapsed_s=elapsed,
    )


def _blender_critic(args: argparse.Namespace) -> int:
    import bpy  # noqa: PLC0415
    import visual_critic  # noqa: PLC0415

    t0 = time.time()
    mesh_objs = _select_asset_mesh_objects(bpy)
    if not mesh_objs:
        return emit(
            "fail",
            f"topo critic: no non-empty asset MESH objects in {os.path.basename(args.blend)}",
            "check that the .blend file contains at least one mesh object",
        )

    out_abs = os.path.abspath(args.out)
    os.makedirs(os.path.dirname(out_abs) or ".", exist_ok=True)
    title = (args.title or "").strip() or os.path.splitext(os.path.basename(args.blend))[0]

    # Temporarily hide lookdev studio backdrops/floors so diagnostic passes frame only the asset
    rig_hidden: list[tuple[Any, bool]] = []
    for o in bpy.context.scene.objects:
        if o.get("rbx_lookdev_rig"):
            rig_hidden.append((o, bool(o.hide_render)))
            o.hide_render = True
    try:
        res = visual_critic.render_diagnostic_strip(
            mesh_objs,
            out_path=out_abs,
            res=int(args.res),
            samples=int(args.samples),
            title=title,
        )
    finally:
        for o, prev in rig_hidden:
            try:
                o.hide_render = prev
            except Exception:  # noqa: BLE001
                pass

    elapsed = round(time.time() - t0, 2)
    ok = os.path.isfile(out_abs) and os.path.getsize(out_abs) > 0
    if not ok:
        return emit(
            "fail",
            f"topo critic: failed to render diagnostic strip -> {out_abs}",
            "inspect Blender Cycles CPU logs and retry",
            out_path=out_abs,
            elapsed_s=elapsed,
        )

    summary = (
        f"topo critic ({os.path.basename(args.blend)}): rendered 5-pass strip "
        f"{res.get('width')}x{res.get('height')} (res={args.res}, samples={args.samples}) "
        f"in {elapsed}s -> {os.path.basename(out_abs)}"
    )
    return emit(
        "pass",
        summary,
        f"inspect diagnostic strip at {out_abs}",
        out_path=res.get("out_path", out_abs),
        width=res.get("width"),
        height=res.get("height"),
        panel_res=res.get("panel_res"),
        panels=res.get("panels"),
        panel_stats=res.get("panel_stats"),
        object_count=len(mesh_objs),
        title=title,
        elapsed_s=elapsed,
    )


# ------------------------------------------------------------------
# Subcommand dispatchers (Python host side)
# ------------------------------------------------------------------


def cmd_audit(args: argparse.Namespace) -> int:
    if not os.path.isfile(args.blend):
        return emit(
            "fail",
            f"topo audit: file not found: {args.blend}",
            "pass an existing .blend file path",
        )
    if "bpy" in sys.modules:
        return _blender_audit(args)
    inner = ["__blender_audit", os.path.abspath(args.blend), "--unit-scale", args.unit_scale, "--profile", args.profile]
    if args.json_out:
        inner += ["--json", os.path.abspath(args.json_out)]
    return _run_in_blender(args.blend, inner, explicit_blender=args.blender)


def cmd_optimize(args: argparse.Namespace) -> int:
    if not os.path.isfile(args.blend):
        return emit(
            "fail",
            f"topo optimize: file not found: {args.blend}",
            "pass an existing .blend file path",
        )
    if "bpy" in sys.modules:
        return _blender_optimize(args)
    inner = [
        "__blender_optimize",
        os.path.abspath(args.blend),
        "--mode",
        args.mode,
        "--unit-scale",
        args.unit_scale,
    ]
    if args.holes:
        inner.append("--holes")
    if args.harmony:
        inner.append("--harmony")
    if args.target_tris is not None:
        inner += ["--target-tris", str(args.target_tris)]
    if args.out:
        inner += ["--out", os.path.abspath(args.out)]
    return _run_in_blender(args.blend, inner, explicit_blender=args.blender)


def cmd_bench(args: argparse.Namespace) -> int:
    bench_script = os.path.join(BENCH_DIR, "bench_3d_suite.py")
    if not os.path.isfile(bench_script):
        return emit("fail", f"topo bench: missing {bench_script}", "verify repository integrity")

    assets_spec = ",".join(a.strip() for chunk in (args.assets or ["all"]) for a in chunk.split(",") if a.strip()) or "all"
    tmp_dir = None
    json_path = os.path.abspath(args.json_out) if args.json_out else None
    if not json_path:
        tmp_dir = tempfile.mkdtemp(prefix="parallax_bench_")
        json_path = os.path.join(tmp_dir, "bench_report.json")

    cmd = [
        sys.executable,
        bench_script,
        "--assets",
        assets_spec,
        "--json",
        json_path,
        "--unit-scale",
        args.unit_scale,
        "--tile-res",
        str(args.tile_res),
    ]
    if args.render_dir:
        cmd += ["--render-dir", os.path.abspath(args.render_dir)]
    if args.parity:
        cmd.append("--parity")
    if args.blender:
        cmd += ["--blender", args.blender]

    proc = subprocess.run(cmd, cwd=REPO, capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=900)
    report = None
    if os.path.isfile(json_path):
        try:
            with open(json_path, encoding="utf-8") as fh:
                report = json.load(fh)
        except Exception:  # noqa: BLE001
            report = None

    if tmp_dir:
        try:
            import shutil  # noqa: PLC0415

            shutil.rmtree(tmp_dir, ignore_errors=True)
        except Exception:  # noqa: BLE001
            pass

    if report is None:
        tail = ((proc.stderr or "") + "\n" + (proc.stdout or "")).strip().splitlines()[-8:]
        return emit(
            "fail",
            f"topo bench: benchmark runner exited with code {proc.returncode} and produced no report",
            "inspect benchmark output and ensure Blender 5.2+ is installed",
            tail="\n".join(tail),
        )

    assets = report.get("assets") or {}
    passed = sum(
        1
        for a in assets.values()
        if isinstance(a, dict) and bool(a.get("topo_audit_pass", a.get("pass")))
    )
    total = len(assets)
    ok = (proc.returncode == 0) and (total > 0) and (bool(report.get("all_passed", passed == total)))
    summary = f"topo bench ({assets_spec}): {passed}/{total} benchmark asset(s) passed"
    return emit(
        "pass" if ok else "fail",
        summary,
        "inspect per-asset metrics or pass --render-dir <dir> for visual sheets",
        assets=assets_spec,
        passed_assets=passed,
        total_assets=total,
        json_out=os.path.abspath(args.json_out) if args.json_out else None,
        render_dir=os.path.abspath(args.render_dir) if args.render_dir else None,
        benchmark_summary={
            k: {
                "pass": bool(v.get("topo_audit_pass", v.get("pass"))),
                "before_tris": v.get("before_tris"),
                "after_tris": v.get("after_tris"),
                "tri_reduction_pct": v.get("tri_reduction_pct"),
                "quad_ratio": v.get("quad_ratio"),
                "ngons": v.get("ngons"),
                "sliver_rate": v.get("sliver_rate"),
            }
            for k, v in assets.items()
            if isinstance(v, dict)
        },
    )


def cmd_stress(args: argparse.Namespace) -> int:
    if not os.path.isfile(args.blend):
        return emit(
            "fail",
            f"topo stress: file not found: {args.blend}",
            "pass an existing .blend file path",
        )
    stress_script = os.path.join(BENCH_DIR, "assembly_stress_test.py")
    if not os.path.isfile(stress_script):
        return emit("fail", f"topo stress: missing {stress_script}", "verify repository integrity")

    out_dir = os.path.abspath(args.out_dir or os.path.join(REPO, "build", "stress_test"))
    os.makedirs(out_dir, exist_ok=True)
    cmd = [
        sys.executable,
        stress_script,
        "--blend",
        os.path.abspath(args.blend),
        "--unit-scale",
        args.unit_scale,
        "--out-dir",
        out_dir,
        "--tier",
        args.tier,
    ]
    if args.skip_parity:
        cmd.append("--skip-parity")
    if args.blender:
        cmd += ["--blender", args.blender]

    proc = subprocess.run(cmd, cwd=REPO, capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=1800)
    tax_path = os.path.join(out_dir, "assembly_stress_taxonomy.json")
    tax = None
    if os.path.isfile(tax_path):
        try:
            with open(tax_path, encoding="utf-8") as fh:
                tax = json.load(fh)
        except Exception:  # noqa: BLE001
            tax = None

    if tax is None:
        tail = ((proc.stderr or "") + "\n" + (proc.stdout or "")).strip().splitlines()[-8:]
        return emit(
            "fail",
            f"topo stress: stress runner exited with code {proc.returncode} without taxonomy JSON",
            "inspect Blender output and retry",
            tail="\n".join(tail),
        )

    s = tax.get("summary") or {}
    passed = int(s.get("optimized_pass_count", 0))
    total = int(s.get("total_mesh_objects", 0))
    rate = round(passed / max(1, total), 4)
    ok = proc.returncode == 0 and total > 0
    return emit(
        "pass" if ok else "fail",
        f"topo stress ({os.path.basename(args.blend)}): {passed}/{total} ({rate:.1%}) passed -> {tax_path}",
        f"inspect failure taxonomy in {tax_path}",
        out_dir=out_dir,
        taxonomy_json=tax_path,
        passed_objects=passed,
        total_objects=total,
        pass_rate=rate,
        raw_total_tris=s.get("raw_total_tris"),
        optimized_total_tris=s.get("optimized_total_tris"),
        tri_reduction_pct=s.get("tri_reduction_pct"),
    )


def cmd_craft(args: argparse.Namespace) -> int:
    if not os.path.isfile(args.blend):
        return emit(
            "fail",
            f"topo craft: file not found: {args.blend}",
            "pass an existing .blend file path",
        )
    if "bpy" in sys.modules:
        return _blender_craft(args)
    inner = [
        "__blender_craft",
        os.path.abspath(args.blend),
        "--unit-scale",
        args.unit_scale,
        "--profile",
        args.profile,
        "--min-score",
        str(args.min_score),
    ]
    if args.json_out:
        inner += ["--json", os.path.abspath(args.json_out)]
    return _run_in_blender(args.blend, inner, explicit_blender=args.blender)


def cmd_critic(args: argparse.Namespace) -> int:
    if not os.path.isfile(args.blend):
        return emit(
            "fail",
            f"topo critic: file not found: {args.blend}",
            "pass an existing .blend file path",
        )
    if "bpy" in sys.modules:
        return _blender_critic(args)
    inner = [
        "__blender_critic",
        os.path.abspath(args.blend),
        "--out",
        os.path.abspath(args.out),
        "--res",
        str(args.res),
        "--samples",
        str(args.samples),
    ]
    if args.title:
        inner += ["--title", args.title]
    return _run_in_blender(args.blend, inner, explicit_blender=args.blender)


def build_parser() -> argparse.ArgumentParser:
    ap = argparse.ArgumentParser(
        prog="topo_cli.py",
        description="Parallax v4/v5 3D topology audit, craft QA, 5-pass visual critic, optimization, benchmarking, and assembly stress-testing CLI.",
    )
    sub = ap.add_subparsers(dest="subcommand")

    for name in ("audit", "__blender_audit"):
        p = sub.add_parser(name, help="Audit every mesh object in a .blend file via topo_audit" if name == "audit" else argparse.SUPPRESS)
        p.add_argument("blend", help="Path to input .blend file")
        p.add_argument("--unit-scale", dest="unit_scale", default="studs", help="Physical unit scale (studs|meters|cm|mm|auto)")
        p.add_argument("--profile", default="hardsurface", choices=("hardsurface", "organic"), help="Audit gate profile")
        p.add_argument("--json", dest="json_out", default="", help="Optional path to write full JSON audit report")
        p.add_argument("--blender", default="", help="Optional explicit Blender executable path")

    for name in ("optimize", "__blender_optimize"):
        p = sub.add_parser(name, help="Optimize hard-surface or organic mesh topology in a .blend file" if name == "optimize" else argparse.SUPPRESS)
        p.add_argument("blend", help="Path to input .blend file")
        p.add_argument("--mode", default="auto", choices=("hard", "organic", "auto"), help="Retopology mode")
        p.add_argument("--holes", action="store_true", help="Run topo_holes planar hole ring cleanup (hard mode)")
        p.add_argument("--harmony", action="store_true", help="Run topo_harmony assembly segment harmonization")
        p.add_argument("--target-tris", dest="target_tris", type=int, default=None, help="Optional target triangle budget per mesh")
        p.add_argument("--unit-scale", dest="unit_scale", default="studs", help="Physical unit scale (studs|meters|cm|mm|auto)")
        p.add_argument("--out", default="", help="Output .blend path (defaults to <stem>_optimized.blend)")
        p.add_argument("--blender", default="", help="Optional explicit Blender executable path")

    for name in ("craft", "__blender_craft"):
        p = sub.add_parser(
            name,
            help="Run full Craft Audit v2 (5 pillars + UV distortion, wear restraint, trim grounding & 60/30/10 rest balance)"
            if name == "craft"
            else argparse.SUPPRESS,
        )
        p.add_argument("blend", help="Path to input .blend file")
        p.add_argument("--unit-scale", dest="unit_scale", default="studs", help="Physical unit scale (studs|meters|cm|mm|auto)")
        p.add_argument("--profile", default="hardsurface", choices=("hardsurface", "organic", "hybrid", "deformable"), help="Craft audit profile")
        p.add_argument("--min-score", dest="min_score", type=float, default=75.0, help="Minimum passing craft score (default 75.0)")
        p.add_argument("--json", dest="json_out", default="", help="Optional path to write full Craft Audit v2 JSON report")
        p.add_argument("--blender", default="", help="Optional explicit Blender executable path")

    for name in ("critic", "__blender_critic"):
        p = sub.add_parser(
            name,
            help="Render 5-pass CPU visual diagnostic strip (Clay Wireframe | UV Checker | Albedo | Roughness | AgX Beauty)"
            if name == "critic"
            else argparse.SUPPRESS,
        )
        p.add_argument("blend", help="Path to input .blend file")
        p.add_argument("--out", required=True, help="Output PNG path for the 5-panel diagnostic strip")
        p.add_argument("--res", type=int, default=384, help="Per-panel square resolution in pixels (default 384)")
        p.add_argument("--samples", type=int, default=16, help="Cycles CPU beauty samples (default 16)")
        p.add_argument("--title", default="", help="Optional header title rendered on the diagnostic strip")
        p.add_argument("--blender", default="", help="Optional explicit Blender executable path")

    p_bench = sub.add_parser("bench", help="Run the 5-asset Parallax v4 3D topology benchmark suite")
    p_bench.add_argument("--assets", nargs="+", default=["all"], help="Comma- or space-separated benchmark asset names, or 'all'")
    p_bench.add_argument("--render-dir", dest="render_dir", default="", help="Optional directory for rendered benchmark sheets")
    p_bench.add_argument("--json", dest="json_out", default="", help="Optional path to write full benchmark JSON")
    p_bench.add_argument("--unit-scale", dest="unit_scale", default="studs", help="Unit scale (studs|meters|cm|mm)")
    p_bench.add_argument("--tile-res", dest="tile_res", type=int, default=420, help="Tile render resolution in pixels")
    p_bench.add_argument("--parity", action="store_true", help="Enable optional Cycles lit PBR parity check")
    p_bench.add_argument("--blender", default="", help="Optional explicit Blender executable path")

    p_stress = sub.add_parser("stress", help="Run read-only multi-part assembly topology stress test & failure taxonomy")
    p_stress.add_argument("blend", help="Path to input .blend assembly")
    p_stress.add_argument("--unit-scale", dest="unit_scale", default="meters", help="Physical unit scale (meters|studs|cm|mm)")
    p_stress.add_argument("--out-dir", dest="out_dir", default="", help="Output directory for taxonomy JSON and renders")
    p_stress.add_argument("--tier", default="hero", choices=("aaa", "hero", "prop", "low"), help="Quality tier")
    p_stress.add_argument("--skip-parity", dest="skip_parity", action="store_true", help="Skip Cycles lit PBR parity rendering")
    p_stress.add_argument("--blender", default="", help="Optional explicit Blender executable path")

    return ap


def main(argv: list[str] | None = None) -> int:
    raw = list(sys.argv[1:] if argv is None else argv)
    if "--" in raw:
        raw = raw[raw.index("--") + 1 :]
    ap = build_parser()
    if not raw:
        return emit(
            "fail",
            "topo: missing subcommand (expected: audit | optimize | bench | stress | craft | critic)",
            "lune run kit topo --help",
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
            "topo: invalid arguments (see --help)",
            "lune run kit topo --help",
            usage=True,
        )

    if args.subcommand in ("audit", "__blender_audit"):
        return cmd_audit(args)
    if args.subcommand in ("optimize", "__blender_optimize"):
        return cmd_optimize(args)
    if args.subcommand in ("craft", "__blender_craft"):
        return cmd_craft(args)
    if args.subcommand in ("critic", "__blender_critic"):
        return cmd_critic(args)
    if args.subcommand == "bench":
        return cmd_bench(args)
    if args.subcommand == "stress":
        return cmd_stress(args)

    return emit("fail", f"topo: unknown subcommand {args.subcommand!r}", "lune run kit topo --help", usage=True)


if __name__ == "__main__":
    sys.exit(main())
