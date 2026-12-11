"""colab_cli.py — CLI runner for `lune run kit colab <status|bundle|ingest|bake4k|project-pbr|generate-mesh>`.

Wraps ``kit/gen/colab_bridge.py``, ``kit/gen/colab_worker.py``, and
``kit/blender/multiview_pbr_project.py`` with Parallax's JSON contract
(``{"schema": 1, "status": "pass"|"fail", "summary": ..., "next_action": ...}``).
Runs 100% locally on Tier 0-1 CPU PCs with zero mandatory GPU or cloud dependencies.
"""

from __future__ import annotations

import argparse
import json
import os
import re
import subprocess
import sys
import tempfile
from typing import Any

HERE = os.path.dirname(os.path.abspath(__file__))
REPO = os.path.abspath(os.path.join(HERE, "..", ".."))
KIT_DIR = os.path.join(REPO, "kit")
GEN_DIR = os.path.join(KIT_DIR, "gen")
BLENDER_DIR = os.path.join(KIT_DIR, "blender")
CORE_DIR = os.path.join(KIT_DIR, "core")
for _p in (KIT_DIR, GEN_DIR, BLENDER_DIR, CORE_DIR):
    if _p not in sys.path and os.path.isdir(_p):
        sys.path.insert(0, _p)

import colab_bridge  # noqa: E402
import colab_worker  # noqa: E402


def emit(status: str, summary: str, next_action: str, **extra: Any) -> int:
    payload = {
        "schema": 1,
        "status": status,
        "summary": summary,
        "next_action": next_action,
        **extra,
    }
    print(json.dumps(payload, ensure_ascii=True))
    return 0 if status == "pass" else 1


def _detect_local_readiness() -> dict[str, Any]:
    blender_exe = None
    try:
        from blender_path import find_blender  # noqa: PLC0415

        blender_exe = find_blender()
    except Exception:  # noqa: BLE001
        blender_exe = None

    cpu_count = os.cpu_count() or 1
    return {
        "tier_0_1_cpu_ready": True,
        "gpu_required": False,
        "cloud_required": False,
        "cpu_cores": int(cpu_count),
        "blender_found": bool(blender_exe and os.path.isfile(blender_exe)),
        "blender_path": blender_exe,
        "core_3d_local_cpu": True,
    }


def _safe_key_from_path(path: str, used: set[str]) -> str:
    stem = os.path.splitext(os.path.basename(path))[0] or "input"
    base = re.sub(r"[^A-Za-z0-9._-]+", "_", stem).strip("._-") or "input"
    cand = base
    idx = 2
    while cand in used:
        cand = f"{base}_{idx}"
        idx += 1
    used.add(cand)
    return cand


def _parse_inputs(raw_inputs: list[str]) -> dict[str, str]:
    inputs: dict[str, str] = {}
    used: set[str] = set()
    for item in raw_inputs:
        if "=" in item and not os.path.isfile(item):
            key, path = item.split("=", 1)
            key = key.strip()
            path = path.strip()
            used.add(key)
            inputs[key] = path
        else:
            key = _safe_key_from_path(item, used)
            inputs[key] = item
    return inputs


def cmd_status(args: argparse.Namespace) -> int:
    search_paths = args.config if args.config else None
    mcp = colab_bridge.detect_colab_mcp_config(search_paths=search_paths)
    local = _detect_local_readiness()
    uvx_snippet = " ".join(colab_bridge.COLAB_MCP_UVX_CMD)
    mcp_snippet = {
        "mcpServers": {
            "colab-mcp": {
                "command": colab_bridge.COLAB_MCP_UVX_CMD[0],
                "args": list(colab_bridge.COLAB_MCP_UVX_CMD[1:]),
            }
        }
    }
    configured = bool(mcp.get("configured"))
    summary = (
        f"colab status: Colab MCP configured ({mcp.get('server_name')}) + Tier 0-1 local CPU ready"
        if configured
        else f"colab status: Colab MCP not configured (optional); Tier 0-1 local CPU ready ({local['cpu_cores']} cores)"
    )
    next_action = (
        "lune run kit colab bundle <task_kind> --in <files...> --out <job.zip>"
        if configured
        else f"optional GPU offload: add `{uvx_snippet}` to your MCP config (or keep running 100% locally on CPU)"
    )
    return emit(
        "pass",
        summary,
        next_action,
        colab_mcp=mcp,
        local_readiness=local,
        uvx_snippet=uvx_snippet,
        mcp_config_snippet=mcp_snippet,
        offloadable_tasks=sorted(colab_bridge.OFFLOADABLE_TASKS.keys()),
    )


def cmd_bundle(args: argparse.Namespace) -> int:
    flat_inputs: list[str] = []
    for group in args.inputs or []:
        flat_inputs.extend(group)
    if not flat_inputs:
        return emit(
            "fail",
            "colab bundle: at least one --in file is required",
            "lune run kit colab bundle <task_kind> --in <files...> --out <job.zip>",
            usage=True,
        )

    params: dict[str, Any] = {}
    if args.params:
        try:
            loaded = json.loads(args.params)
            if not isinstance(loaded, dict):
                raise ValueError("--params must be a JSON object")
            params = loaded
        except Exception as exc:  # noqa: BLE001
            return emit("fail", f"colab bundle: invalid --params JSON: {exc}", "pass a valid JSON object to --params")

    inputs_map = _parse_inputs(flat_inputs)
    try:
        meta = colab_bridge.create_colab_job_bundle(
            args.task_kind,
            inputs_map,
            args.out,
            params=params,
            job_id=args.job_id,
        )
        bootstrap = colab_bridge.generate_colab_bootstrap_script(args.task_kind, meta)
    except Exception as exc:  # noqa: BLE001
        valid = ", ".join(sorted(colab_bridge.OFFLOADABLE_TASKS.keys()))
        return emit(
            "fail",
            f"colab bundle failed: {exc}",
            f"use a valid task_kind ({valid}) and existing input file paths",
        )

    return emit(
        "pass",
        f"colab bundle: packaged {len(inputs_map)} input(s) for {meta['task_kind']} -> {os.path.basename(meta['bundle_path'])} (job_id={meta['job_id']})",
        f"upload {meta['bundle_path']} to Colab MCP, run colab_worker.py, then: lune run kit colab ingest <result.zip> --job-id {meta['job_id']} --dest <dir>",
        job_id=meta["job_id"],
        task_kind=meta["task_kind"],
        bundle_path=meta["bundle_path"],
        bundle_sha256=meta["bundle_sha256"],
        bundle_bytes=meta["bundle_bytes"],
        inputs=meta["manifest"]["inputs"],
        bootstrap_script=bootstrap,
    )


def cmd_ingest(args: argparse.Namespace) -> int:
    if not os.path.isfile(args.result_zip):
        return emit(
            "fail",
            f"colab ingest: result archive not found: {args.result_zip}",
            "pass an existing result .zip produced by colab_worker.py",
        )
    try:
        res = colab_bridge.ingest_colab_result_bundle(
            args.result_zip,
            args.dest,
            expected_job_id=args.job_id,
        )
    except Exception as exc:  # noqa: BLE001
        return emit(
            "fail",
            f"colab ingest rejected archive: {exc}",
            "verify the result zip SHA-256 manifest, job_id, and archive safety before retrying",
        )

    out_count = len(res.get("outputs") or {})
    return emit(
        "pass",
        f"colab ingest: verified {out_count} output(s) for job {res['job_id']} ({res.get('task_kind')}) -> {res['dest_dir']}",
        f"inspect verified outputs in {res['dest_dir']}",
        job_id=res["job_id"],
        task_kind=res.get("task_kind"),
        dest_dir=res["dest_dir"],
        outputs=res["outputs"],
        gpu_info=res.get("gpu_info", {}),
    )


def _run_blender_conditioning_render(
    blend_path: str,
    views_dir: str,
    res: int,
    blender_exe: str,
) -> dict[str, Any]:
    """Invoke headless Blender 5.2 CPU to render conditioning views + cameras.json."""
    os.makedirs(views_dir, exist_ok=True)
    script_src = f'''import json, os, sys
for _p in ({BLENDER_DIR!r}, {CORE_DIR!r}):
    if _p not in sys.path and os.path.isdir(_p):
        sys.path.insert(0, _p)
import bpy
import multiview_pbr_project as MVP
mesh_objs = [o for o in bpy.context.scene.objects if o.type == "MESH" and not o.hide_render and len(o.data.polygons) > 0]
if not mesh_objs:
    raise RuntimeError("No non-empty mesh objects found in blend scene")
res = MVP.render_conditioning_views(mesh_objs, {os.path.abspath(views_dir)!r}, res={int(res)})
print("COND_RENDER_OK", json.dumps({{"cameras_json": res["cameras_json"], "views": sorted(res["views"].keys()), "seconds": res["seconds"]}}))
'''
    with tempfile.TemporaryDirectory(prefix="parallax_cond_") as tmp:
        sp = os.path.join(tmp, "render_cond.py")
        with open(sp, "w", encoding="utf-8") as fh:
            fh.write(script_src)
        proc = subprocess.run(
            [blender_exe, "--background", "--factory-startup", os.path.abspath(blend_path), "--python", sp],
            capture_output=True,
            text=True,
            check=False,
        )
        if proc.returncode != 0:
            raise RuntimeError(f"Blender conditioning render failed (rc={proc.returncode}): {proc.stderr[-500:]}")
    return {"cameras_json": os.path.join(os.path.abspath(views_dir), "cameras.json")}


def _resolve_painted_views_dir(
    views_dir: str,
    work_tmp: str,
    prompt: str,
    style: str,
) -> tuple[str, list[str], str]:
    """Use existing artist/Colab painted `<view>.png` files, or fall back to offline tinting from clay."""
    abs_views = os.path.abspath(views_dir)
    cams_path = os.path.join(abs_views, "cameras.json")
    with open(cams_path, encoding="utf-8") as fh:
        cams = json.load(fh)
    view_names = sorted((cams.get("views") or {}).keys())

    # Check if direct painted PNGs (<view>.png or painted_<view>.png) already exist
    direct_found: list[str] = []
    staged_dir = os.path.join(work_tmp, "staged_views")
    os.makedirs(staged_dir, exist_ok=True)
    for vn in view_names:
        for cand in (f"{vn}.png", f"painted_{vn}.png"):
            cp = os.path.join(abs_views, cand)
            if os.path.isfile(cp):
                direct_found.append(vn)
                dst = os.path.join(staged_dir, f"{vn}.png")
                with open(cp, "rb") as src_fh, open(dst, "wb") as dst_fh:
                    dst_fh.write(src_fh.read())
                break

    if direct_found:
        return staged_dir, direct_found, "provided_views"

    painted_dir = os.path.join(work_tmp, "offline_painted")
    painted = colab_worker._run_offline_multiview_paint(abs_views, painted_dir, prompt=prompt, style=style)
    return painted_dir, painted, "offline_conditioning_passthrough"


def cmd_bake4k(args: argparse.Namespace) -> int:
    blend_abs = os.path.abspath(args.blend_file)
    if not os.path.isfile(blend_abs):
        return emit(
            "fail",
            f"colab bake4k: blend file not found: {args.blend_file}",
            "pass an existing .blend file path to `lune run kit colab bake4k <file.blend> --out <dir>`",
        )

    out_abs = os.path.abspath(args.out)
    os.makedirs(out_abs, exist_ok=True)
    res = max(64, int(args.res))
    samples = max(1, int(args.samples))
    include_grounding = not bool(args.no_grounding)

    search_paths = args.config if args.config else None
    mcp = colab_bridge.detect_colab_mcp_config(search_paths=search_paths)
    configured = bool(mcp.get("configured"))

    bundle_zip = os.path.join(out_abs, "cycles_4k_bake_job.zip")
    offload_params = json.dumps(
        {"res": res, "samples": samples, "include_grounding": include_grounding},
        separators=(",", ":"),
    )
    colab_offload_cmd = (
        f"lune run kit colab bundle cycles_4k_bake --in scene={blend_abs} "
        f"--out {bundle_zip} --params '{offload_params}'"
    )

    # Optional Colab GPU offload path when MCP is configured and --local-fallback is NOT forced
    if configured and not args.local_fallback:
        try:
            meta = colab_bridge.create_bake4k_bundle(
                blend_abs,
                bundle_zip,
                res=res,
                samples=samples,
                include_grounding=include_grounding,
                job_id=args.job_id,
            )
            bootstrap = colab_bridge.generate_colab_bootstrap_script("cycles_4k_bake", meta)
        except Exception as exc:  # noqa: BLE001
            return emit("fail", f"colab bake4k bundle failed: {exc}", colab_offload_cmd)

        return emit(
            "pass",
            f"colab bake4k: packaged {res}px/{samples}spp Colab GPU bundle -> {os.path.basename(bundle_zip)} (job_id={meta['job_id']})",
            f"upload {bundle_zip} to Colab MCP, run colab_worker.py, then: lune run kit colab ingest <result.zip> --job-id {meta['job_id']} --dest {out_abs}",
            mode="colab_bundle_ready",
            job_id=meta["job_id"],
            bundle_path=meta["bundle_path"],
            bundle_sha256=meta["bundle_sha256"],
            bootstrap_script=bootstrap,
            colab_offload_command=colab_offload_cmd,
        )

    # Tier 0-1 local CPU fallback path (clamped to crisp CPU-friendly budget <= 1024px / <= 16 spp)
    local_res = min(res, 1024)
    local_samples = min(samples, 16)
    local_info = _detect_local_readiness()
    blender_exe = local_info.get("blender_path")
    if not blender_exe or not os.path.isfile(blender_exe):
        return emit(
            "fail",
            "colab bake4k: Blender executable not found for local CPU fallback",
            "install Blender 5.2+ or set KIT_BLENDER to blender.exe",
            mode="local_cpu_fallback",
            colab_offload_command=colab_offload_cmd,
        )

    try:
        with tempfile.TemporaryDirectory(prefix="parallax_bake4k_local_") as tmp:
            tmp_job = os.path.join(tmp, "local_bake4k_job.zip")
            tmp_res = os.path.join(tmp, "local_bake4k_result.zip")
            meta = colab_bridge.create_bake4k_bundle(
                blend_abs,
                tmp_job,
                res=local_res,
                samples=local_samples,
                include_grounding=include_grounding,
                job_id=args.job_id,
            )
            colab_worker.run_worker(tmp_job, tmp_res, dry_run=False)
            ingested = colab_bridge.ingest_colab_result_bundle(tmp_res, out_abs, expected_job_id=meta["job_id"])
    except Exception as exc:  # noqa: BLE001
        return emit(
            "fail",
            f"colab bake4k local CPU fallback failed: {exc}",
            f"verify the .blend scene or offload via: {colab_offload_cmd}",
            mode="local_cpu_fallback",
            colab_offload_command=colab_offload_cmd,
        )

    return emit(
        "pass",
        f"colab bake4k (local CPU fallback): baked {local_res}px/{local_samples}spp 7-channel PBR + lookdev -> {out_abs}",
        f"optional 4K GPU offload: {colab_offload_cmd}",
        mode="local_cpu_fallback",
        local_res=local_res,
        local_samples=local_samples,
        requested_res=res,
        requested_samples=samples,
        include_grounding=include_grounding,
        out_dir=out_abs,
        outputs=ingested.get("outputs", {}),
        colab_mcp_configured=configured,
        colab_offload_command=colab_offload_cmd,
    )


def cmd_project_pbr(args: argparse.Namespace) -> int:
    blend_abs = os.path.abspath(args.blend_file)
    if not os.path.isfile(blend_abs):
        return emit(
            "fail",
            f"colab project-pbr: blend file not found: {args.blend_file}",
            "pass an existing .blend file path to `lune run kit colab project-pbr <file.blend> --views-dir <dir> --out <dir>`",
        )

    views_abs = os.path.abspath(args.views_dir)
    out_abs = os.path.abspath(args.out)
    os.makedirs(views_abs, exist_ok=True)
    os.makedirs(out_abs, exist_ok=True)

    res = max(64, int(args.res))
    prompt = str(args.prompt or "")
    preset = str(args.preset or "anodized_gunmetal")
    blend_smart_pbr = float(args.blend_smart_pbr)
    engine = str(args.engine or "all")
    style = str(args.style or "factory_used")

    search_paths = args.config if args.config else None
    mcp = colab_bridge.detect_colab_mcp_config(search_paths=search_paths)
    configured = bool(mcp.get("configured"))

    bundle_zip = os.path.join(out_abs, "multiview_pbr_project_job.zip")
    colab_offload_cmd = (
        f"lune run kit colab project-pbr {blend_abs} --views-dir {views_abs} --out {out_abs} "
        f"--res {max(res, 1024)} --prompt {json.dumps(prompt or 'industrial painted metal')} "
        f"(or bundle directly via create_multiview_pbr_bundle -> {bundle_zip})"
    )

    local_info = _detect_local_readiness()
    blender_exe = local_info.get("blender_path")
    cameras_json = os.path.join(views_abs, "cameras.json")

    # Auto-render local CPU conditioning views if cameras.json does not exist yet
    rendered_conditioning = False
    if not os.path.isfile(cameras_json):
        if not blender_exe or not os.path.isfile(blender_exe):
            return emit(
                "fail",
                "colab project-pbr: cameras.json missing in --views-dir and Blender not found to render conditioning views",
                "install Blender 5.2+ or provide a --views-dir containing cameras.json and multi-view PNGs",
                colab_offload_command=colab_offload_cmd,
            )
        try:
            _run_blender_conditioning_render(blend_abs, views_abs, res=min(res, 512), blender_exe=blender_exe)
            rendered_conditioning = True
        except Exception as exc:  # noqa: BLE001
            return emit(
                "fail",
                f"colab project-pbr conditioning render failed: {exc}",
                "verify the .blend scene has at least one mesh object",
                colab_offload_command=colab_offload_cmd,
            )

    # Optional Colab GPU offload bundle path when MCP is configured and --local-fallback is NOT forced
    if configured and not args.local_fallback:
        try:
            meta = colab_bridge.create_multiview_pbr_bundle(
                blend_abs,
                views_abs,
                prompt=prompt,
                out_zip=bundle_zip,
                res=res,
                style=style,
                job_id=args.job_id,
            )
            bootstrap = colab_bridge.generate_colab_bootstrap_script("multiview_pbr_project", meta)
        except Exception as exc:  # noqa: BLE001
            return emit("fail", f"colab project-pbr bundle failed: {exc}", colab_offload_cmd)

        return emit(
            "pass",
            f"colab project-pbr: packaged multi-view Colab GPU bundle -> {os.path.basename(bundle_zip)} (job_id={meta['job_id']})",
            f"upload {bundle_zip} to Colab MCP, run colab_worker.py, then: lune run kit colab ingest <result.zip> --job-id {meta['job_id']} --dest {out_abs}",
            mode="colab_bundle_ready",
            rendered_conditioning=rendered_conditioning,
            job_id=meta["job_id"],
            bundle_path=meta["bundle_path"],
            bundle_sha256=meta["bundle_sha256"],
            bootstrap_script=bootstrap,
            colab_offload_command=colab_offload_cmd,
        )

    # Tier 0-1 local CPU back-projection + smart PBR harmonization path
    if not blender_exe or not os.path.isfile(blender_exe):
        return emit(
            "fail",
            "colab project-pbr: Blender executable not found for local CPU UV projection",
            "install Blender 5.2+ or set KIT_BLENDER to blender.exe",
            mode="local_cpu_fallback",
            colab_offload_command=colab_offload_cmd,
        )

    try:
        with tempfile.TemporaryDirectory(prefix="parallax_proj_local_") as tmp:
            painted_dir, view_names, view_source_mode = _resolve_painted_views_dir(
                views_abs, tmp, prompt=prompt, style=style
            )
            runner_path = os.path.join(tmp, "proj_runner.py")
            cfg_path = os.path.join(tmp, "proj_cfg.json")
            with open(runner_path, "w", encoding="utf-8") as fh:
                fh.write(colab_worker._build_multiview_project_blender_script(BLENDER_DIR, CORE_DIR))
            with open(cfg_path, "w", encoding="utf-8") as fh:
                json.dump(
                    {
                        "cameras_json": cameras_json,
                        "painted_dir": painted_dir,
                        "views": view_names,
                        "res": res,
                        "preset": preset,
                        "blend_smart_pbr": blend_smart_pbr,
                        "engine": engine,
                    },
                    fh,
                    indent=2,
                )
            proc = subprocess.run(
                [
                    blender_exe,
                    "--background",
                    "--factory-startup",
                    blend_abs,
                    "--python",
                    runner_path,
                    "--",
                    cfg_path,
                    out_abs,
                ],
                capture_output=True,
                text=True,
                check=False,
            )
            if proc.returncode != 0:
                raise RuntimeError(f"Blender project_multiview_to_pbr failed (rc={proc.returncode}): {proc.stderr[-600:]}")
    except Exception as exc:  # noqa: BLE001
        return emit(
            "fail",
            f"colab project-pbr local CPU projection failed: {exc}",
            f"verify views & cameras.json in {views_abs} or offload via: {colab_offload_cmd}",
            mode="local_cpu_fallback",
            colab_offload_command=colab_offload_cmd,
        )

    report_path = os.path.join(out_abs, "projection_report.json")
    proj_report: dict[str, Any] = {}
    if os.path.isfile(report_path):
        with open(report_path, encoding="utf-8") as fh:
            proj_report = json.load(fh)

    return emit(
        "pass",
        f"colab project-pbr (local CPU fallback): projected {len(view_names)} view(s) at {res}px -> {out_abs}",
        f"optional Colab GPU AI paint-over offload: {colab_offload_cmd}",
        mode="local_cpu_fallback",
        view_source_mode=view_source_mode,
        rendered_conditioning=rendered_conditioning,
        views_used=proj_report.get("views_used", view_names),
        coverage_ratio=proj_report.get("coverage_ratio"),
        mean_confidence=proj_report.get("mean_confidence"),
        out_dir=out_abs,
        report_path=report_path,
        pbr_export=proj_report.get("pbr_export", {}),
        colab_mcp_configured=configured,
        colab_offload_command=colab_offload_cmd,
    )


def cmd_generate_mesh(args: argparse.Namespace) -> int:
    prompt = str(args.prompt or "").strip()
    ref_image = args.image
    if not prompt and not ref_image:
        return emit(
            "fail",
            "colab generate-mesh: provide --prompt and/or --image",
            'lune run kit colab generate-mesh --prompt "weathered sci-fi crate" --out job.zip',
            usage=True,
        )

    out_zip = os.path.abspath(args.out or "colab_mesh_gen_job.zip")
    backend = str(args.backend or "auto").strip().lower()
    target_tris = max(64, int(args.target_tris))
    seed = int(args.seed)
    retopo_mode = str(args.retopo_mode or "auto").strip().lower()
    preset = str(args.preset or "anodized_gunmetal")

    search_paths = args.config if args.config else None
    mcp = colab_bridge.detect_colab_mcp_config(search_paths=search_paths)
    configured = bool(mcp.get("configured"))

    try:
        meta = colab_bridge.create_mesh_gen_bundle(
            prompt=prompt,
            out_zip=out_zip,
            ref_image=ref_image,
            backend=backend,
            target_tris=target_tris,
            seed=seed,
            job_id=args.job_id,
            retopo_mode=retopo_mode,
            preset=preset,
        )
        bootstrap = colab_bridge.generate_colab_bootstrap_script("colab_mesh_gen", meta)
    except Exception as exc:  # noqa: BLE001
        return emit(
            "fail",
            f"colab generate-mesh bundle failed: {exc}",
            'lune run kit colab generate-mesh --prompt "..." [--image ref.png] [--backend auto] [--out job.zip]',
        )

    if args.run_local_fallback:
        ingest_dir = os.path.abspath(
            args.ingest_dir or os.path.join(os.path.dirname(out_zip), f"{meta['job_id']}_ingested")
        )
        result_zip = os.path.join(os.path.dirname(out_zip), f"{meta['job_id']}_result.zip")
        try:
            wres = colab_worker.run_worker(meta["bundle_path"], result_zip, dry_run=False)
            ing = colab_bridge.ingest_mesh_gen_result(
                result_zip,
                ingest_dir,
                auto_clean=not bool(args.no_auto_clean),
                expected_job_id=meta["job_id"],
                retopo_mode=retopo_mode,
                target_tris=target_tris,
                preset=preset,
            )
        except Exception as exc:  # noqa: BLE001
            return emit(
                "fail",
                f"colab generate-mesh local fallback failed: {exc}",
                f"inspect job bundle at {meta['bundle_path']}",
            )
        return emit(
            "pass",
            f"colab generate-mesh (offline CPU fallback): generated & ingested {meta['job_id']} -> {ingest_dir}",
            f"lune run kit preview {ing.get('cleaned_glb') or ing.get('raw_mesh') or ingest_dir}",
            mode=ing.get("mode") or "offline_cpu_fallback",
            job_id=meta["job_id"],
            task_kind="colab_mesh_gen",
            backend=backend,
            bundle_path=meta["bundle_path"],
            bundle_sha256=meta["bundle_sha256"],
            result_zip=wres["out_zip"],
            ingest_dir=ingest_dir,
            raw_mesh=ing.get("raw_mesh"),
            cleaned_blend=ing.get("cleaned_blend"),
            cleaned_glb=ing.get("cleaned_glb"),
            auto_clean_applied=ing.get("auto_clean_applied"),
            colab_mcp_configured=configured,
        )

    return emit(
        "pass",
        f"colab generate-mesh: packaged {backend} job bundle -> {os.path.basename(meta['bundle_path'])} (job_id={meta['job_id']})",
        f"upload {meta['bundle_path']} to Colab T4 MCP, run colab_worker.py, then ingest with ingest_mesh_gen_result / `lune run kit colab ingest <result.zip> --job-id {meta['job_id']} --dest <dir>`",
        mode="colab_bundle_ready" if configured else "colab_bundle_offline_ready",
        job_id=meta["job_id"],
        task_kind="colab_mesh_gen",
        backend=backend,
        target_tris=target_tris,
        seed=seed,
        bundle_path=meta["bundle_path"],
        bundle_sha256=meta["bundle_sha256"],
        bundle_bytes=meta["bundle_bytes"],
        inputs=meta["manifest"]["inputs"],
        bootstrap_script=bootstrap,
        colab_mcp_configured=configured,
    )


def build_parser() -> argparse.ArgumentParser:
    ap = argparse.ArgumentParser(
        prog="colab_cli.py",
        description="Parallax optional Google Colab MCP GPU offload helper (Tier 0-1 CPU works 100% locally without Colab).",
    )
    sub = ap.add_subparsers(dest="subcommand")

    p_status = sub.add_parser("status", help="Check local Tier 0-1 CPU readiness and optional Colab MCP configuration")
    p_status.add_argument("--config", action="append", default=[], help="Optional explicit MCP config path(s) to probe")

    p_bundle = sub.add_parser("bundle", help="Package verified inputs + SHA-256 manifest into a Colab job zip")
    p_bundle.add_argument(
        "task_kind",
        help=f"Offloadable task kind ({', '.join(sorted(colab_bridge.OFFLOADABLE_TASKS.keys()))})",
    )
    p_bundle.add_argument("--in", dest="inputs", action="append", nargs="+", required=True, help="Input file path(s) or key=path pairs")
    p_bundle.add_argument("--out", required=True, help="Output job bundle .zip path")
    p_bundle.add_argument("--job-id", dest="job_id", default=None, help="Optional explicit job ID")
    p_bundle.add_argument("--params", default=None, help="Optional JSON object string of job parameters")

    p_ingest = sub.add_parser("ingest", help="Safely unpack and SHA-256-verify a Colab worker result zip")
    p_ingest.add_argument("result_zip", help="Path to the Colab worker result .zip")
    p_ingest.add_argument("--job-id", dest="job_id", default=None, help="Expected job ID to verify against manifest")
    p_ingest.add_argument("--dest", required=True, help="Destination directory for verified outputs")

    p_bake4k = sub.add_parser(
        "bake4k",
        help="Run 2K-4K Cycles 7-channel PBR + UV1 Grounding + AgX Lookdev bake (Colab GPU bundle or Tier 0-1 local CPU fallback)",
    )
    p_bake4k.add_argument("blend_file", help="Path to input .blend scene")
    p_bake4k.add_argument("--out", required=True, help="Output directory for baked PBR maps / Colab job bundle")
    p_bake4k.add_argument("--res", type=int, default=2048, help="Target texture resolution (default: 2048; local CPU fallback caps at 1024)")
    p_bake4k.add_argument("--samples", type=int, default=64, help="Target Cycles samples (default: 64; local CPU fallback caps at 16)")
    p_bake4k.add_argument("--no-grounding", action="store_true", help="Skip UV1 Dual-UV Grounding Mask pass")
    p_bake4k.add_argument("--local-fallback", action="store_true", help="Force Tier 0-1 local CPU execution even if Colab MCP is configured")
    p_bake4k.add_argument("--job-id", dest="job_id", default=None, help="Optional explicit job ID")
    p_bake4k.add_argument("--config", action="append", default=[], help="Optional explicit MCP config path(s) to probe")

    p_proj = sub.add_parser(
        "project-pbr",
        help="Back-project multi-view concept/AI sheets onto mesh UVMap + harmonize Smart PBR (Colab GPU bundle or Tier 0-1 local CPU)",
    )
    p_proj.add_argument("blend_file", help="Path to input .blend scene")
    p_proj.add_argument("--views-dir", required=True, help="Directory with cameras.json & conditioning/painted views (auto-rendered locally if absent)")
    p_proj.add_argument("--out", required=True, help="Output directory for harmonized multi-engine PBR maps / Colab bundle")
    p_proj.add_argument("--prompt", default="", help="Optional style/material paint-over prompt")
    p_proj.add_argument("--res", type=int, default=512, help="Output PBR texture resolution (default: 512)")
    p_proj.add_argument("--preset", default="anodized_gunmetal", help="Smart PBR harmonization preset (default: anodized_gunmetal)")
    p_proj.add_argument("--blend-smart-pbr", type=float, default=0.35, help="Smart PBR harmonization blend weight 0..1 (default: 0.35)")
    p_proj.add_argument("--engine", default="all", help="Export engine profile: all|roblox|godot4|unreal5|unity (default: all)")
    p_proj.add_argument("--style", default="factory_used", help="Paint style hint for Colab/offline pass-through (default: factory_used)")
    p_proj.add_argument("--local-fallback", action="store_true", help="Force Tier 0-1 local CPU projection even if Colab MCP is configured")
    p_proj.add_argument("--job-id", dest="job_id", default=None, help="Optional explicit job ID")
    p_proj.add_argument("--config", action="append", default=[], help="Optional explicit MCP config path(s) to probe")

    p_gen = sub.add_parser(
        "generate-mesh",
        help="Package an opt-in Colab T4 GPU generative 3D mesh bundle (TRELLIS.2 / TripoSR / Hunyuan3D) with local CPU ingest cleanup",
    )
    p_gen.add_argument("--prompt", default="", help="Text prompt describing the target 3D asset")
    p_gen.add_argument("--image", default=None, help="Optional reference concept image path")
    p_gen.add_argument(
        "--backend",
        default="auto",
        choices=list(colab_bridge.VALID_MESH_GEN_BACKENDS),
        help="Generative 3D backend: auto|trellis2|triposr|hunyuan3d (default: auto)",
    )
    p_gen.add_argument("--target-tris", dest="target_tris", type=int, default=8000, help="Target triangle budget for post-ingest retopo (default: 8000)")
    p_gen.add_argument("--seed", type=int, default=42, help="Deterministic generation seed (default: 42)")
    p_gen.add_argument("--out", default="colab_mesh_gen_job.zip", help="Output Colab job bundle .zip path (default: colab_mesh_gen_job.zip)")
    p_gen.add_argument("--job-id", dest="job_id", default=None, help="Optional explicit job ID")
    p_gen.add_argument("--retopo-mode", dest="retopo_mode", default="auto", choices=["auto", "organic", "cad"], help="Post-ingest local CPU retopo mode (default: auto)")
    p_gen.add_argument("--preset", default="anodized_gunmetal", help="Smart PBR material preset for local CPU cleanup (default: anodized_gunmetal)")
    p_gen.add_argument("--run-local-fallback", dest="run_local_fallback", action="store_true", help="Execute offline CPU fallback worker + SHA-256 ingest immediately")
    p_gen.add_argument("--ingest-dir", dest="ingest_dir", default=None, help="Destination directory when --run-local-fallback is enabled")
    p_gen.add_argument("--no-auto-clean", dest="no_auto_clean", action="store_true", help="Skip local CPU sanitize/retopo/UV/PBR cleanup during local fallback ingest")
    p_gen.add_argument("--config", action="append", default=[], help="Optional explicit MCP config path(s) to probe")

    return ap


def main(argv: list[str] | None = None) -> int:
    raw = list(sys.argv[1:] if argv is None else argv)
    ap = build_parser()
    if not raw:
        return emit(
            "fail",
            "colab: missing subcommand (expected: status | bundle | ingest | bake4k | project-pbr | generate-mesh)",
            "lune run kit colab status",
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
            "colab: invalid arguments (see --help)",
            "lune run kit colab --help",
            usage=True,
        )

    if args.subcommand == "status":
        return cmd_status(args)
    if args.subcommand == "bundle":
        return cmd_bundle(args)
    if args.subcommand == "ingest":
        return cmd_ingest(args)
    if args.subcommand == "bake4k":
        return cmd_bake4k(args)
    if args.subcommand == "project-pbr":
        return cmd_project_pbr(args)
    if args.subcommand == "generate-mesh":
        return cmd_generate_mesh(args)

    return emit(
        "fail",
        f"colab: unknown subcommand {args.subcommand!r}",
        "lune run kit colab status",
        usage=True,
    )


if __name__ == "__main__":
    sys.exit(main())
