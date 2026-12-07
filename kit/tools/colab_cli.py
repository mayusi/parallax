"""colab_cli.py — CLI runner for `lune run kit colab <status|bundle|ingest>`.

Wraps ``kit/gen/colab_bridge.py`` with Parallax's JSON contract
(``{"schema": 1, "status": "pass"|"fail", "summary": ..., "next_action": ...}``).
Runs 100% locally on Tier 0-1 CPU PCs with zero mandatory GPU or cloud dependencies.
"""

from __future__ import annotations

import argparse
import json
import os
import re
import sys
from typing import Any

HERE = os.path.dirname(os.path.abspath(__file__))
REPO = os.path.abspath(os.path.join(HERE, "..", ".."))
KIT_DIR = os.path.join(REPO, "kit")
GEN_DIR = os.path.join(KIT_DIR, "gen")
for _p in (KIT_DIR, GEN_DIR):
    if _p not in sys.path:
        sys.path.insert(0, _p)

import colab_bridge  # noqa: E402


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

    return ap


def main(argv: list[str] | None = None) -> int:
    raw = list(sys.argv[1:] if argv is None else argv)
    ap = build_parser()
    if not raw:
        return emit(
            "fail",
            "colab: missing subcommand (expected: status | bundle | ingest)",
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

    return emit(
        "fail",
        f"colab: unknown subcommand {args.subcommand!r}",
        "lune run kit colab status",
        usage=True,
    )


if __name__ == "__main__":
    sys.exit(main())
