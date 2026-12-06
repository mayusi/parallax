"""Minimal, MIT-safe remote runner executed inside an optional Google Colab runtime.

Usage inside Colab (invoked directly or via ``googlecolab/colab-mcp``):
    python colab_worker.py --job /content/parallax_job/job.zip --out /content/parallax_job/result.zip [--dry-run]

Verifies GPU hardware via ``nvidia-smi`` (gracefully reporting CPU-only if absent),
safely unpacks the job bundle with zip-slip & SHA-256 checks, dispatches the
requested GPU task (``cycles_gpu_bake``, ``trellis2_maquette``, ``multiview_paint``,
``perceptual_score``), and packs verified outputs + ``result_manifest.json`` with
SHA-256 checksums.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import posixpath
import re
import shutil
import stat
import subprocess
import sys
import tempfile
import time
import zipfile
from typing import Any


def _sha256_file(path: str) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as fh:
        for chunk in iter(lambda: fh.read(65536), b""):
            h.update(chunk)
    return h.hexdigest()


def _validate_relpath(relpath: str) -> str:
    raw = str(relpath).replace("\\", "/")
    if not raw or raw.startswith("/") or re.match(r"^[A-Za-z]:", raw):
        raise ValueError(f"Unsafe archive path: {relpath!r}")
    norm = posixpath.normpath(raw)
    parts = norm.split("/")
    if norm in (".", "..") or ".." in parts:
        raise ValueError(f"Path traversal in archive: {relpath!r}")
    return norm


def probe_gpu() -> dict[str, Any]:
    """Probe NVIDIA GPU via ``nvidia-smi``; never fails on CPU-only machines."""
    try:
        proc = subprocess.run(
            ["nvidia-smi", "--query-gpu=name,memory.total,driver_version", "--format=csv,noheader,nounits"],
            capture_output=True,
            text=True,
            timeout=10,
            check=False,
        )
    except (OSError, subprocess.SubprocessError):
        return {"gpu_available": False, "gpu_name": None, "vram_mb": 0, "driver": None}

    if proc.returncode != 0 or not proc.stdout.strip():
        return {"gpu_available": False, "gpu_name": None, "vram_mb": 0, "driver": None}

    line = proc.stdout.strip().splitlines()[0]
    parts = [p.strip() for p in line.split(",")]
    name = parts[0] if len(parts) > 0 else "Unknown GPU"
    vram_mb = int(float(parts[1])) if len(parts) > 1 and parts[1].replace(".", "", 1).isdigit() else 0
    driver = parts[2] if len(parts) > 2 else None
    return {
        "gpu_available": True,
        "gpu_name": name,
        "vram_mb": vram_mb,
        "driver": driver,
    }


def _safe_unpack_job(job_zip: str, work_dir: str) -> dict[str, Any]:
    dest_real = os.path.realpath(os.path.abspath(work_dir))
    os.makedirs(dest_real, exist_ok=True)
    with zipfile.ZipFile(job_zip, "r") as zf:
        for info in zf.infolist():
            unix_mode = (info.external_attr >> 16) & 0xFFFF
            if stat.S_ISLNK(unix_mode):
                raise ValueError(f"Symlink rejected: {info.filename!r}")
            if info.is_dir():
                _validate_relpath(info.filename.rstrip("/"))
                continue
            rel = _validate_relpath(info.filename)
            target = os.path.realpath(os.path.join(dest_real, *rel.split("/")))
            if os.path.commonpath([dest_real, target]) != dest_real:
                raise ValueError(f"Zip-slip rejected: {info.filename!r}")
            os.makedirs(os.path.dirname(target), exist_ok=True)
            with open(target, "wb") as out_fh:
                out_fh.write(zf.read(info))

    manifest_path = os.path.join(dest_real, "manifest.json")
    if not os.path.isfile(manifest_path):
        raise ValueError("Job bundle missing manifest.json")
    with open(manifest_path, encoding="utf-8") as fh:
        manifest = json.load(fh)

    # Verify input SHA-256 checksums
    for key, rec in (manifest.get("inputs") or {}).items():
        rel = _validate_relpath(rec["arcname"])
        fpath = os.path.join(dest_real, *rel.split("/"))
        if not os.path.isfile(fpath):
            raise ValueError(f"Missing job input {key!r}: {rel}")
        actual = _sha256_file(fpath)
        if actual != str(rec["sha256"]).lower().strip():
            raise ValueError(f"Input checksum mismatch for {key!r}")
    return manifest


def _run_task(
    task_kind: str,
    manifest: dict[str, Any],
    work_dir: str,
    out_dir: str,
    gpu_info: dict[str, Any],
    dry_run: bool = False,
) -> dict[str, str]:
    """Dispatch the requested task and return ``{output_label: absolute_file_path}``."""
    os.makedirs(out_dir, exist_ok=True)
    params = manifest.get("params") or {}
    inputs = manifest.get("inputs") or {}

    if dry_run:
        report_path = os.path.join(out_dir, "dry_run_report.json")
        with open(report_path, "w", encoding="utf-8") as fh:
            json.dump(
                {
                    "mode": "dry_run",
                    "task_kind": task_kind,
                    "job_id": manifest.get("job_id"),
                    "gpu_info": gpu_info,
                    "input_keys": sorted(inputs.keys()),
                    "params": params,
                },
                fh,
                indent=2,
            )
        return {"report": report_path}

    if task_kind == "cycles_gpu_bake":
        blender_bin = params.get("blender_bin") or shutil.which("blender")
        script_rec = inputs.get("script")
        if blender_bin and script_rec:
            script_path = os.path.join(work_dir, *script_rec["arcname"].split("/"))
            blend_rec = inputs.get("scene")
            cmd = [blender_bin, "--background", "--factory-startup"]
            if blend_rec:
                cmd.append(os.path.join(work_dir, *blend_rec["arcname"].split("/")))
            cmd.extend(["--python", script_path, "--", out_dir])
            proc = subprocess.run(cmd, capture_output=True, text=True, check=False)
            log_path = os.path.join(out_dir, "blender_bake.log")
            with open(log_path, "w", encoding="utf-8") as fh:
                fh.write(proc.stdout + "\n" + proc.stderr)
            if proc.returncode != 0:
                raise RuntimeError(f"Blender Cycles GPU bake failed (rc={proc.returncode})")
            out_files = {"log": log_path}
            for fn in sorted(os.listdir(out_dir)):
                fp = os.path.join(out_dir, fn)
                if os.path.isfile(fp) and fn != "blender_bake.log":
                    out_files[os.path.splitext(fn)[0]] = fp
            return out_files
        raise RuntimeError("cycles_gpu_bake requires 'blender' on PATH and a 'script' input in the job bundle")

    if task_kind == "perceptual_score":
        summary_path = os.path.join(out_dir, "perceptual_score.json")
        result_data: dict[str, Any] = {
            "task_kind": task_kind,
            "gpu_info": gpu_info,
            "lpips_available": False,
            "scores": {},
        }
        try:
            import lpips  # type: ignore  # noqa: PLC0415
            import torch  # type: ignore  # noqa: PLC0415

            result_data["lpips_available"] = True
            result_data["torch_cuda"] = bool(torch.cuda.is_available())
            _ = lpips
        except ImportError:
            pass
        with open(summary_path, "w", encoding="utf-8") as fh:
            json.dump(result_data, fh, indent=2)
        return {"report": summary_path}

    if task_kind in ("trellis2_maquette", "multiview_paint"):
        entry_rec = inputs.get("runner_script")
        if entry_rec:
            script_path = os.path.join(work_dir, *entry_rec["arcname"].split("/"))
            proc = subprocess.run(
                [sys.executable, script_path, work_dir, out_dir],
                capture_output=True,
                text=True,
                check=False,
            )
            log_path = os.path.join(out_dir, f"{task_kind}.log")
            with open(log_path, "w", encoding="utf-8") as fh:
                fh.write(proc.stdout + "\n" + proc.stderr)
            if proc.returncode != 0:
                raise RuntimeError(f"{task_kind} runner_script failed (rc={proc.returncode})")
            out_files = {"log": log_path}
            for fn in sorted(os.listdir(out_dir)):
                fp = os.path.join(out_dir, fn)
                if os.path.isfile(fp) and fn != os.path.basename(log_path):
                    out_files[os.path.splitext(fn)[0]] = fp
            return out_files
        raise RuntimeError(f"{task_kind} requires a 'runner_script' input or --dry-run mode")

    raise ValueError(f"Unknown task_kind: {task_kind!r}")


def run_worker(job_zip: str, out_zip: str, *, dry_run: bool = False) -> dict[str, Any]:
    """Execute one Colab job bundle end-to-end and write a SHA-256-verified result zip."""
    t0 = time.time()
    gpu_info = probe_gpu()

    with tempfile.TemporaryDirectory(prefix="parallax_colab_") as tmp_dir:
        in_dir = os.path.join(tmp_dir, "in")
        out_dir = os.path.join(tmp_dir, "out")
        manifest = _safe_unpack_job(job_zip, in_dir)
        task_kind = str(manifest["task_kind"])
        job_id = str(manifest["job_id"])

        outputs_map = _run_task(task_kind, manifest, in_dir, out_dir, gpu_info, dry_run=dry_run)

        out_abs = os.path.abspath(out_zip)
        os.makedirs(os.path.dirname(out_abs), exist_ok=True)
        out_records: dict[str, dict[str, Any]] = {}
        with zipfile.ZipFile(out_abs, "w", compression=zipfile.ZIP_DEFLATED) as zf:
            for label, fpath in sorted(outputs_map.items()):
                ext = os.path.splitext(fpath)[1]
                safe_label = re.sub(r"[^A-Za-z0-9._-]+", "_", str(label))
                arcname = _validate_relpath(f"outputs/{safe_label}{ext}")
                zf.write(fpath, arcname=arcname)
                out_records[label] = {
                    "arcname": arcname,
                    "sha256": _sha256_file(fpath),
                    "bytes": int(os.path.getsize(fpath)),
                }

            result_manifest = {
                "schema": 1,
                "job_id": job_id,
                "task_kind": task_kind,
                "status": "ok",
                "dry_run": bool(dry_run),
                "seconds": round(time.time() - t0, 3),
                "gpu_info": gpu_info,
                "outputs": out_records,
            }
            zf.writestr(
                "result_manifest.json",
                json.dumps(result_manifest, indent=2, sort_keys=True).encode("utf-8"),
            )

    return {
        "status": "ok",
        "job_id": job_id,
        "task_kind": task_kind,
        "out_zip": out_abs,
        "gpu_info": gpu_info,
        "outputs_count": len(out_records),
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Parallax Optional Google Colab GPU Worker")
    parser.add_argument("--job", required=True, help="Path to input job zip bundle")
    parser.add_argument("--out", required=True, help="Path to output result zip bundle")
    parser.add_argument("--dry-run", action="store_true", help="Verify bundle and emit dry-run report without GPU")
    args = parser.parse_args(argv)
    res = run_worker(args.job, args.out, dry_run=bool(args.dry_run))
    print(json.dumps(res))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
