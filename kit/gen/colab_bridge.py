"""Optional Google Colab MCP GPU Offload Bridge ("Tier 4-Cloud") for Parallax.

Low-tier PCs (Tier 0-1, integrated graphics / 8 GB RAM) run 100% of core
Parallax 3D locally on CPU with ZERO mandatory GPU or cloud account. When a
user explicitly enables the official open-source Google Colab MCP server
(``https://github.com/googlecolab/colab-mcp`` via
``uvx git+https://github.com/googlecolab/colab-mcp``), this module optionally
routes ONLY heavy GPU-bound jobs to a Colab T4/L4/A100 runtime and cleanly
falls back to local CPU whenever Colab is disabled, unconfigured, or offline.

Security guarantees:
  - Strict zip-slip path traversal rejection on every archive member
  - Archive size / member-count guards against zip bombs
  - Mandatory SHA-256 manifest checksum verification on both upload and ingest
  - Zero cloud tokens or credentials ever written into the repository
"""

from __future__ import annotations

import hashlib
import json
import os
import posixpath
import re
import stat
import time
import uuid
import zipfile
from typing import Any

COLAB_MCP_REPO = "https://github.com/googlecolab/colab-mcp"
COLAB_MCP_UVX_CMD: tuple[str, ...] = ("uvx", "git+https://github.com/googlecolab/colab-mcp")

OFFLOADABLE_TASKS: dict[str, dict[str, Any]] = {
    "trellis2_maquette": {
        "min_local_tier": 3,
        "recommended_gpu": "T4/L4/A100 (>=16 GB VRAM)",
        "description": "3D volumetric maquette generation from concept image",
    },
    "multiview_paint": {
        "min_local_tier": 3,
        "recommended_gpu": "L4/A100 (>=16 GB VRAM)",
        "description": "Depth-conditioned multi-view FLUX/Qwen concept renders",
    },
    "cycles_gpu_bake": {
        "min_local_tier": 2,
        "recommended_gpu": "T4/L4 (headless Blender Cycles GPU)",
        "description": "4K Cycles GPU cage texture baking and lit PBR parity renders",
    },
    "perceptual_score": {
        "min_local_tier": 2,
        "recommended_gpu": "T4 (DINOv2 / LPIPS torch scoring)",
        "description": "Neural DINOv2 / LPIPS perceptual similarity scoring",
    },
    "cycles_4k_bake": {
        "min_local_tier": 2,
        "recommended_gpu": "T4/L4/A100 (headless Blender Cycles GPU 2K-4K)",
        "description": "2K-4K 64-sample headless Blender Cycles GPU 7-channel PBR + UV1 Dual-UV Grounding Mask + AgX Turntable Lookdev bake",
    },
    "multiview_pbr_project": {
        "min_local_tier": 3,
        "recommended_gpu": "L4/A100 (>=16 GB VRAM, ControlNet/FLUX/SDXL + UV PBR projection)",
        "description": "Multi-view conditioning sheet to Colab GPU diffusion/ControlNet paint-over and back-projected PBR bundle",
    },
    "colab_mesh_gen": {
        "min_local_tier": 2,
        "recommended_gpu": "T4/L4/A100 (>=16 GB VRAM, TRELLIS.2 / TripoSR / Hunyuan3D)",
        "description": "Opt-in Colab T4/L4 GPU generative 3D mesh synthesis (text/image -> raw mesh -> local CPU sanitize/retopo/UV/PBR)",
        "supported_backends": ("auto", "trellis2", "triposr", "hunyuan3d"),
    },
}

JOB_TYPES: dict[str, dict[str, Any]] = OFFLOADABLE_TASKS
VALID_MESH_GEN_BACKENDS: tuple[str, ...] = ("auto", "trellis2", "triposr", "hunyuan3d")

DEFAULT_MAX_UNCOMPRESSED_BYTES = 512 * 1024 * 1024  # 512 MiB
DEFAULT_MAX_MEMBERS = 1024

_SAFE_KEY_RE = re.compile(r"^[A-Za-z0-9._-]+$")


class ZipSecurityError(ValueError):
    """Raised when a zip bundle violates path-traversal, symlink, size, or checksum rules."""


def _sha256_file(path: str) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as fh:
        for chunk in iter(lambda: fh.read(65536), b""):
            h.update(chunk)
    return h.hexdigest()


def _sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _normalize_tier(local_tier: int | str) -> int:
    if isinstance(local_tier, int):
        return max(0, min(4, local_tier))
    s = str(local_tier).strip().lower()
    m = re.search(r"(\d+)", s)
    if m:
        return max(0, min(4, int(m.group(1))))
    if "cpu" in s or "low" in s:
        return 0
    return 1


def _default_mcp_config_paths() -> list[str]:
    home = os.path.expanduser("~")
    appdata = os.environ.get("APPDATA", "")
    candidates = [
        os.path.join(os.getcwd(), ".mcp.json"),
        os.path.join(os.getcwd(), "mcp.json"),
        os.path.join(home, ".cursor", "mcp.json"),
        os.path.join(home, ".claude", "mcp.json"),
        os.path.join(home, ".gemini", "antigravity", "mcp_config.json"),
        os.path.join(home, ".config", "claude", "mcp.json"),
    ]
    if appdata:
        candidates.append(os.path.join(appdata, "Claude", "claude_desktop_config.json"))
    return candidates


def _entry_is_colab_mcp(name: str, cfg: Any) -> bool:
    if not isinstance(cfg, dict):
        return False
    haystack = " ".join([
        str(name),
        str(cfg.get("command", "")),
        " ".join(str(a) for a in cfg.get("args", []) if isinstance(cfg.get("args"), list)),
        str(cfg.get("url", "")),
    ]).lower()
    return ("colab-mcp" in haystack) or ("colab_mcp" in haystack) or ("googlecolab/colab-mcp" in haystack)


def detect_colab_mcp_config(search_paths: list[str] | None = None) -> dict[str, Any]:
    """Detect whether the official Google Colab MCP server is configured locally.

    Never makes network requests and never fails when no MCP config exists.
    """
    paths = list(search_paths) if search_paths is not None else _default_mcp_config_paths()
    env_override = os.environ.get("PARALLAX_COLAB_MCP_CONFIG")
    if env_override and search_paths is None:
        paths.insert(0, env_override)

    checked: list[str] = []
    for p in paths:
        if not p:
            continue
        abs_p = os.path.abspath(p)
        checked.append(abs_p)
        if not os.path.isfile(abs_p):
            continue
        try:
            with open(abs_p, encoding="utf-8") as fh:
                data = json.load(fh)
        except (OSError, json.JSONDecodeError):
            continue
        if not isinstance(data, dict):
            continue
        servers = data.get("mcpServers") or data.get("mcp_servers") or data.get("servers") or {}
        if not isinstance(servers, dict):
            continue
        for srv_name, srv_cfg in servers.items():
            if _entry_is_colab_mcp(srv_name, srv_cfg):
                cmd = [str(srv_cfg.get("command", ""))]
                if isinstance(srv_cfg.get("args"), list):
                    cmd.extend(str(a) for a in srv_cfg["args"])
                return {
                    "configured": True,
                    "config_path": abs_p,
                    "server_name": str(srv_name),
                    "command": [c for c in cmd if c],
                    "repo": COLAB_MCP_REPO,
                    "checked_paths": checked,
                }

    return {
        "configured": False,
        "config_path": None,
        "server_name": None,
        "command": None,
        "repo": COLAB_MCP_REPO,
        "recommended_command": list(COLAB_MCP_UVX_CMD),
        "checked_paths": checked,
    }


def should_offload(
    task_kind: str,
    local_tier: int | str,
    colab_enabled: bool = False,
    *,
    colab_available: bool | None = None,
    force_colab: bool = False,
) -> dict[str, Any]:
    """Decide whether to run a task locally (CPU/GPU) or offload to optional Colab MCP.

    Guarantees:
      - Core CPU tasks (anything not in ``OFFLOADABLE_TASKS``) ALWAYS stay local.
      - Tier 0-1 PCs with ``colab_enabled=False`` ALWAYS run locally on CPU.
      - If ``colab_enabled=True`` but Colab MCP is absent/offline, cleanly falls
        back to local execution with ``fallback=True``.
      - Tier 2+ discrete GPUs run locally unless the task exceeds local VRAM tier
        (or ``force_colab=True``).
    """
    tier = _normalize_tier(local_tier)
    local_target = "local_gpu" if tier >= 2 else "local_cpu"
    task = str(task_kind).strip()

    if task not in OFFLOADABLE_TASKS:
        return {
            "task_kind": task,
            "local_tier": tier,
            "offload": False,
            "target": local_target,
            "fallback": False,
            "reason": "core_local_task_no_cloud_needed",
        }

    spec = OFFLOADABLE_TASKS[task]
    min_local = int(spec["min_local_tier"])

    if not colab_enabled:
        return {
            "task_kind": task,
            "local_tier": tier,
            "offload": False,
            "target": local_target,
            "fallback": False,
            "reason": "colab_disabled_running_local",
        }

    # Check whether local hardware already satisfies the task comfortably
    if tier >= min_local and not force_colab:
        return {
            "task_kind": task,
            "local_tier": tier,
            "offload": False,
            "target": local_target,
            "fallback": False,
            "reason": f"local_tier_{tier}_meets_requirement_{min_local}",
        }

    # Colab is requested and beneficial — verify availability without blocking
    avail = colab_available
    if avail is None:
        avail = bool(detect_colab_mcp_config()["configured"])

    if not avail:
        return {
            "task_kind": task,
            "local_tier": tier,
            "offload": False,
            "target": local_target,
            "fallback": True,
            "reason": "colab_unavailable_fallback_to_local",
        }

    return {
        "task_kind": task,
        "local_tier": tier,
        "offload": True,
        "target": "colab_mcp",
        "fallback": False,
        "reason": f"offload_tier_{tier}_heavy_gpu_task_to_colab",
        "recommended_gpu": spec["recommended_gpu"],
    }


def _validate_archive_relpath(relpath: str) -> str:
    """Validate and normalize a relative POSIX path inside a zip archive."""
    raw = str(relpath).replace("\\", "/")
    if not raw or raw.startswith("/") or raw.startswith("\\"):
        raise ZipSecurityError(f"Absolute archive path rejected: {relpath!r}")
    if re.match(r"^[A-Za-z]:", raw):
        raise ZipSecurityError(f"Drive-prefixed archive path rejected: {relpath!r}")
    norm = posixpath.normpath(raw)
    parts = norm.split("/")
    if norm in (".", "..") or ".." in parts or parts[0] == "":
        raise ZipSecurityError(f"Path traversal rejected in archive member: {relpath!r}")
    return norm


def create_colab_job_bundle(
    task_kind: str,
    inputs: dict[str, str],
    out_zip: str,
    *,
    params: dict[str, Any] | None = None,
    job_id: str | None = None,
) -> dict[str, Any]:
    """Package validated job inputs + SHA-256 ``manifest.json`` into a zip bundle."""
    task = str(task_kind).strip()
    if task not in OFFLOADABLE_TASKS:
        valid = ", ".join(sorted(OFFLOADABLE_TASKS.keys()))
        raise ValueError(f"Unsupported Colab task_kind {task!r}; expected one of: {valid}")

    jid = str(job_id or f"job_{uuid.uuid4().hex[:12]}")
    if not _SAFE_KEY_RE.match(jid):
        raise ValueError(f"Invalid job_id: {jid!r}")

    out_abs = os.path.abspath(out_zip)
    os.makedirs(os.path.dirname(out_abs), exist_ok=True)

    file_records: dict[str, dict[str, Any]] = {}
    with zipfile.ZipFile(out_abs, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        for logical_key, src_path in sorted((inputs or {}).items()):
            if not _SAFE_KEY_RE.match(str(logical_key)):
                raise ValueError(f"Invalid input key (must be alphanumeric/._-): {logical_key!r}")
            src_abs = os.path.abspath(src_path)
            if not os.path.isfile(src_abs):
                raise FileNotFoundError(f"Colab job input {logical_key!r} not found: {src_path}")
            ext = os.path.splitext(src_abs)[1]
            arcname = _validate_archive_relpath(f"inputs/{logical_key}{ext}")
            digest = _sha256_file(src_abs)
            size_bytes = os.path.getsize(src_abs)
            zf.write(src_abs, arcname=arcname)
            file_records[logical_key] = {
                "arcname": arcname,
                "sha256": digest,
                "bytes": int(size_bytes),
            }

        manifest = {
            "schema": 1,
            "job_id": jid,
            "task_kind": task,
            "created_at": time.time(),
            "params": params or {},
            "inputs": file_records,
        }
        manifest_bytes = json.dumps(manifest, indent=2, sort_keys=True).encode("utf-8")
        zf.writestr("manifest.json", manifest_bytes)

    return {
        "job_id": jid,
        "task_kind": task,
        "bundle_path": out_abs,
        "bundle_sha256": _sha256_file(out_abs),
        "bundle_bytes": os.path.getsize(out_abs),
        "manifest": manifest,
    }


def create_bake4k_bundle(
    blend_path: str,
    out_zip: str,
    res: int = 2048,
    samples: int = 64,
    include_grounding: bool = True,
    job_id: str | None = None,
) -> dict[str, Any]:
    """Package a `.blend` scene for optional Colab GPU 2K-4K Cycles 7-channel PBR + UV1 Grounding + AgX Lookdev bake.

    Preserves strict zip-slip validation and SHA-256 manifest verification.
    """
    blend_abs = os.path.abspath(blend_path)
    if not os.path.isfile(blend_abs):
        raise FileNotFoundError(f"Blend scene not found: {blend_path}")
    tex_res = max(64, int(res))
    bake_samples = max(1, int(samples))
    params: dict[str, Any] = {
        "res": tex_res,
        "samples": bake_samples,
        "include_grounding": bool(include_grounding),
        "turntable_lookdev": True,
        "pbr_channels": 7,
    }
    return create_colab_job_bundle(
        "cycles_4k_bake",
        inputs={"scene": blend_abs},
        out_zip=out_zip,
        params=params,
        job_id=job_id,
    )


def create_multiview_pbr_bundle(
    blend_path: str,
    conditioning_dir: str,
    prompt: str,
    out_zip: str,
    res: int = 1024,
    style: str = "factory_used",
    job_id: str | None = None,
) -> dict[str, Any]:
    """Package a `.blend` scene + multi-view conditioning directory for Colab GPU paint-over & PBR projection.

    Validates all conditioning filenames against path traversal / symlinks and records
    SHA-256 digests for every bundled file in ``manifest.json``.
    """
    blend_abs = os.path.abspath(blend_path)
    if not os.path.isfile(blend_abs):
        raise FileNotFoundError(f"Blend scene not found: {blend_path}")

    cond_abs = os.path.abspath(conditioning_dir)
    if not os.path.isdir(cond_abs):
        raise FileNotFoundError(f"Conditioning directory not found: {conditioning_dir}")

    inputs: dict[str, str] = {"scene": blend_abs}
    conditioning_map: dict[str, str] = {}
    used_keys: set[str] = {"scene"}

    allowed_exts = {".png", ".jpg", ".jpeg", ".webp", ".json"}
    for entry in sorted(os.listdir(cond_abs)):
        fpath = os.path.join(cond_abs, entry)
        if os.path.islink(fpath):
            raise ZipSecurityError(f"Symlink rejected in conditioning_dir: {entry!r}")
        if not os.path.isfile(fpath):
            continue
        ext = os.path.splitext(entry)[1].lower()
        if ext not in allowed_exts:
            continue
        _validate_archive_relpath(entry)
        stem = os.path.splitext(entry)[0]
        safe_stem = re.sub(r"[^A-Za-z0-9._-]+", "_", stem).strip("._-") or "file"
        safe_ext = ext.lstrip(".")
        key = f"cond__{safe_stem}_{safe_ext}"
        idx = 2
        while key in used_keys:
            key = f"cond__{safe_stem}_{safe_ext}_{idx}"
            idx += 1
        used_keys.add(key)
        inputs[key] = fpath
        conditioning_map[key] = entry

    params: dict[str, Any] = {
        "prompt": str(prompt or ""),
        "res": max(64, int(res)),
        "style": str(style or "factory_used"),
        "conditioning_map": conditioning_map,
    }
    return create_colab_job_bundle(
        "multiview_pbr_project",
        inputs=inputs,
        out_zip=out_zip,
        params=params,
        job_id=job_id,
    )


def create_mesh_gen_bundle(
    prompt: str,
    out_zip: str,
    ref_image: str | None = None,
    backend: str = "auto",
    target_tris: int = 8000,
    seed: int = 42,
    *,
    job_id: str | None = None,
    retopo_mode: str = "auto",
    preset: str = "anodized_gunmetal",
) -> dict[str, Any]:
    """Package a text/image generative 3D mesh job for optional Colab T4/L4 GPU synthesis.

    Supports ``backend`` in ``("auto", "trellis2", "triposr", "hunyuan3d")`` with strict
    symlink/path validation and SHA-256 manifest verification.
    """
    backend_norm = str(backend or "auto").strip().lower()
    if backend_norm not in VALID_MESH_GEN_BACKENDS:
        valid = ", ".join(VALID_MESH_GEN_BACKENDS)
        raise ValueError(f"Unsupported mesh generation backend {backend!r}; expected one of: {valid}")

    prompt_text = str(prompt or "").strip()
    if not prompt_text and not ref_image:
        raise ValueError("create_mesh_gen_bundle requires a non-empty prompt or ref_image")

    inputs: dict[str, str] = {}
    if ref_image is not None:
        if os.path.islink(ref_image):
            raise ZipSecurityError(f"Symlink rejected for ref_image: {ref_image!r}")
        ref_abs = os.path.abspath(ref_image)
        if not os.path.isfile(ref_abs):
            raise FileNotFoundError(f"Reference image not found: {ref_image}")
        inputs["ref_image"] = ref_abs

    retopo_norm = str(retopo_mode or "auto").strip().lower()
    if retopo_norm not in ("auto", "organic", "cad", "hardsurface"):
        retopo_norm = "auto"

    params: dict[str, Any] = {
        "prompt": prompt_text,
        "backend": backend_norm,
        "target_tris": max(64, int(target_tris)),
        "seed": int(seed),
        "has_ref_image": bool(ref_image),
        "retopo_mode": retopo_norm,
        "preset": str(preset or "anodized_gunmetal"),
    }
    return create_colab_job_bundle(
        "colab_mesh_gen",
        inputs=inputs,
        out_zip=out_zip,
        params=params,
        job_id=job_id,
    )


def generate_colab_bootstrap_script(
    task_kind: str,
    job_meta: dict[str, Any],
    *,
    worker_filename: str = "colab_worker.py",
    work_dir: str = "/content/parallax_job",
) -> str:
    """Generate clean, self-contained Python cell code for execution over ``colab-mcp``."""
    task = str(task_kind).strip()
    if task not in OFFLOADABLE_TASKS:
        valid = ", ".join(sorted(OFFLOADABLE_TASKS.keys()))
        raise ValueError(f"Unsupported Colab task_kind {task!r}; expected one of: {valid}")

    job_id = str(job_meta.get("job_id", "job_unknown"))
    bundle_name = os.path.basename(str(job_meta.get("bundle_path", f"{job_id}.zip")))
    expected_sha = str(job_meta.get("bundle_sha256", ""))

    setup_hints = {
        "cycles_gpu_bake": "# Ensure headless Blender is installed if missing (e.g. apt-get or Blender tarball)",
        "cycles_4k_bake": "# Ensure headless Blender 5.2+ is installed on Colab GPU runtime for 2K-4K Cycles PBR + UV1 Grounding + AgX Lookdev",
        "trellis2_maquette": "# Optional: pip install -q torch torchvision trimesh",
        "multiview_paint": "# Optional: pip install -q diffusers transformers accelerate safetensors",
        "multiview_pbr_project": "# Optional: pip install -q diffusers transformers accelerate safetensors pillow numpy",
        "perceptual_score": "# Optional: pip install -q torch lpips timm",
        "colab_mesh_gen": "# Optional T4 GPU generative 3D backends: pip install -q torch torchvision trimesh huggingface_hub (plus trellis2 / tsr / hy3dgen)",
    }

    lines = [
        '"""Parallax Tier 4-Cloud Colab MCP Bootstrap Cell (MIT)."""',
        "import hashlib, json, os, subprocess, sys",
        "",
        f"TASK_KIND = {task!r}",
        f"JOB_ID = {job_id!r}",
        f"WORK_DIR = {work_dir!r}",
        f"JOB_ZIP = os.path.join(WORK_DIR, {bundle_name!r})",
        f"RESULT_ZIP = os.path.join(WORK_DIR, f'{{JOB_ID}}_result.zip')",
        f"EXPECTED_SHA256 = {expected_sha!r}",
        f"WORKER_SCRIPT = os.path.join(WORK_DIR, {worker_filename!r})",
        "",
        "os.makedirs(WORK_DIR, exist_ok=True)",
        "",
        "# 1. Verify Colab GPU runtime",
        "gpu_proc = subprocess.run(['nvidia-smi', '--query-gpu=name,memory.total', '--format=csv,noheader'],",
        "                          capture_output=True, text=True)",
        "print('COLAB_GPU:', gpu_proc.stdout.strip() if gpu_proc.returncode == 0 else 'CPU_ONLY')",
        "",
        f"{setup_hints.get(task, '# Task-specific optional dependencies')}",
        "",
        "# 2. Verify uploaded job bundle checksum before execution",
        "if EXPECTED_SHA256 and os.path.isfile(JOB_ZIP):",
        "    h = hashlib.sha256()",
        "    with open(JOB_ZIP, 'rb') as fh:",
        "        for chunk in iter(lambda: fh.read(65536), b''):",
        "            h.update(chunk)",
        "    actual = h.hexdigest()",
        "    assert actual == EXPECTED_SHA256, f'Bundle checksum mismatch: {actual} != {EXPECTED_SHA256}'",
        "",
        "# 3. Run MIT-safe Parallax Colab worker and produce verified result bundle",
        "cmd = [sys.executable, WORKER_SCRIPT, '--job', JOB_ZIP, '--out', RESULT_ZIP]",
        "res = subprocess.run(cmd, capture_output=True, text=True)",
        "print(res.stdout)",
        "if res.returncode != 0:",
        "    print(res.stderr, file=sys.stderr)",
        "    raise RuntimeError(f'colab_worker failed with exit code {res.returncode}')",
        "print(json.dumps({'status': 'ok', 'job_id': JOB_ID, 'task_kind': TASK_KIND, 'result_zip': RESULT_ZIP}))",
    ]
    return "\n".join(lines) + "\n"


def safe_extract_zip(
    zip_path: str,
    dest_dir: str,
    *,
    max_uncompressed_bytes: int = DEFAULT_MAX_UNCOMPRESSED_BYTES,
    max_members: int = DEFAULT_MAX_MEMBERS,
) -> list[str]:
    """Extract a zip archive safely with strict zip-slip, symlink, and size guards."""
    dest_real = os.path.realpath(os.path.abspath(dest_dir))
    os.makedirs(dest_real, exist_ok=True)
    extracted: list[str] = []

    with zipfile.ZipFile(zip_path, "r") as zf:
        infos = zf.infolist()
        if len(infos) > int(max_members):
            raise ZipSecurityError(f"Archive member count {len(infos)} exceeds limit {max_members}")

        total_bytes = 0
        for info in infos:
            # Reject Unix symlinks encoded in external_attr
            unix_mode = (info.external_attr >> 16) & 0xFFFF
            if stat.S_ISLNK(unix_mode):
                raise ZipSecurityError(f"Symlink member rejected in archive: {info.filename!r}")

            if info.is_dir():
                _validate_archive_relpath(info.filename.rstrip("/"))
                continue

            norm_rel = _validate_archive_relpath(info.filename)
            total_bytes += int(info.file_size)
            if total_bytes > int(max_uncompressed_bytes):
                raise ZipSecurityError(
                    f"Archive uncompressed size {total_bytes} exceeds limit {max_uncompressed_bytes}"
                )

            target_path = os.path.realpath(os.path.join(dest_real, *norm_rel.split("/")))
            try:
                common = os.path.commonpath([dest_real, target_path])
            except ValueError as exc:
                raise ZipSecurityError(f"Zip-slip outside destination: {info.filename!r}") from exc
            if common != dest_real:
                raise ZipSecurityError(f"Zip-slip outside destination: {info.filename!r}")

            os.makedirs(os.path.dirname(target_path), exist_ok=True)
            data = zf.read(info)
            if len(data) + (total_bytes - int(info.file_size)) > int(max_uncompressed_bytes):
                raise ZipSecurityError("Actual decompressed size exceeded limit")
            with open(target_path, "wb") as out_fh:
                out_fh.write(data)
            extracted.append(norm_rel)

    return extracted


def ingest_colab_result_bundle(
    result_zip: str,
    dest_dir: str,
    *,
    expected_job_id: str | None = None,
    max_uncompressed_bytes: int = DEFAULT_MAX_UNCOMPRESSED_BYTES,
    max_members: int = DEFAULT_MAX_MEMBERS,
) -> dict[str, Any]:
    """Safely unpack and SHA-256-verify a Colab worker result bundle.

    Performs zip-slip/symlink/size validation before writing any file, verifies
    ``result_manifest.json`` (or ``manifest.json``), checks ``expected_job_id``
    if supplied, and verifies the SHA-256 digest of EVERY declared output file.
    """
    dest_abs = os.path.abspath(dest_dir)
    extracted = safe_extract_zip(
        result_zip,
        dest_abs,
        max_uncompressed_bytes=max_uncompressed_bytes,
        max_members=max_members,
    )

    manifest_rel = None
    for candidate in ("result_manifest.json", "manifest.json"):
        if candidate in extracted:
            manifest_rel = candidate
            break
    if manifest_rel is None:
        raise ZipSecurityError("Result bundle missing required result_manifest.json")

    manifest_path = os.path.join(dest_abs, manifest_rel)
    with open(manifest_path, encoding="utf-8") as fh:
        manifest = json.load(fh)

    if not isinstance(manifest, dict):
        raise ZipSecurityError("Result manifest must be a JSON object")

    job_id = str(manifest.get("job_id", ""))
    if expected_job_id is not None and job_id != str(expected_job_id):
        raise ZipSecurityError(f"Job ID mismatch: expected {expected_job_id!r}, got {job_id!r}")

    outputs = manifest.get("outputs", {})
    if not isinstance(outputs, dict):
        raise ZipSecurityError("Result manifest 'outputs' must be an object")

    verified_outputs: dict[str, str] = {}
    dest_real = os.path.realpath(dest_abs)
    for label, rec in outputs.items():
        if not isinstance(rec, dict) or "arcname" not in rec or "sha256" not in rec:
            raise ZipSecurityError(f"Malformed manifest output record for {label!r}")
        rel = _validate_archive_relpath(rec["arcname"])
        fpath = os.path.realpath(os.path.join(dest_real, *rel.split("/")))
        if os.path.commonpath([dest_real, fpath]) != dest_real:
            raise ZipSecurityError(f"Manifest output path escapes dest_dir: {rel!r}")
        if not os.path.isfile(fpath):
            raise ZipSecurityError(f"Declared output file missing from bundle: {rel!r}")
        actual_sha = _sha256_file(fpath)
        expected_sha = str(rec["sha256"]).lower().strip()
        if actual_sha != expected_sha:
            raise ZipSecurityError(
                f"SHA-256 mismatch for {label!r} ({rel}): expected {expected_sha}, got {actual_sha}"
            )
        verified_outputs[str(label)] = fpath

    return {
        "ok": True,
        "job_id": job_id,
        "task_kind": manifest.get("task_kind"),
        "status": manifest.get("status", "ok"),
        "gpu_info": manifest.get("gpu_info", {}),
        "outputs": verified_outputs,
        "manifest": manifest,
        "dest_dir": dest_abs,
    }


def _find_local_blender(explicit: str | None = None) -> str | None:
    """Locate Blender 5.2+ locally without raising if absent."""
    import shutil  # noqa: PLC0415
    import sys  # noqa: PLC0415

    if explicit and os.path.isfile(explicit):
        return os.path.abspath(explicit)
    for env_key in ("KIT_BLENDER", "BLENDER"):
        val = os.environ.get(env_key)
        if val and os.path.isfile(val):
            return os.path.abspath(val)
    kit_dir = os.path.abspath(os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))
    if kit_dir not in sys.path and os.path.isdir(kit_dir):
        sys.path.insert(0, kit_dir)
    try:
        import blender_path  # type: ignore  # noqa: PLC0415

        found = blender_path.find_blender()
        if found and os.path.isfile(found):
            return os.path.abspath(found)
    except Exception:  # noqa: BLE001
        pass
    return shutil.which("blender")


def _build_mesh_clean_blender_script(kit_blender_dir: str, kit_core_dir: str) -> str:
    """Return a headless Blender 5.2 CPU cleanup script for ingested generative meshes.

    Pipes the raw ``.glb``/``.gltf``/``.obj`` through:
      1. ``mesh_sanitize.sanitize_mesh_for_retopo``
      2. ``retopo_organic.retopo_organic`` or ``cad_retopo.retopo_cad``
      3. ``uv_autoseam.auto_place_seams``
      4. ``pbr_smart_materials.apply_smart_material``
    and writes ``cleaned_asset.blend``, ``cleaned_asset.glb``, and ``mesh_clean_report.json``.
    """
    return f'''"""Auto-generated Parallax colab_mesh_gen local CPU cleanup runner (MIT)."""
import json
import math
import os
import sys

for _p in ({kit_blender_dir!r}, {kit_core_dir!r}):
    if _p and os.path.isdir(_p) and _p not in sys.path:
        sys.path.insert(0, _p)

import bpy
import bmesh

import mesh_sanitize
import retopo_organic
import cad_retopo
import uv_autoseam
import pbr_smart_materials

argv = sys.argv[sys.argv.index("--") + 1:]
cfg_path = argv[0]
with open(cfg_path, encoding="utf-8") as fh:
    cfg = json.load(fh)

raw_mesh = cfg["raw_mesh"]
out_dir = cfg["out_dir"]
retopo_mode = str(cfg.get("retopo_mode", "auto")).strip().lower()
target_tris = max(64, int(cfg.get("target_tris", 8000)))
preset = str(cfg.get("preset", "anodized_gunmetal"))
os.makedirs(out_dir, exist_ok=True)

bpy.ops.wm.read_factory_settings(use_empty=True)
ext = os.path.splitext(raw_mesh)[1].lower()
if ext in (".glb", ".gltf"):
    bpy.ops.import_scene.gltf(filepath=raw_mesh)
elif ext == ".obj":
    bpy.ops.wm.obj_import(filepath=raw_mesh)
else:
    raise RuntimeError(f"Unsupported raw mesh format: {{ext}}")

mesh_objs = [o for o in bpy.context.scene.objects if o.type == "MESH" and len(o.data.polygons) > 0]
if not mesh_objs:
    raise RuntimeError("No non-empty mesh objects imported from raw generative mesh")

bpy.ops.object.select_all(action="DESELECT")
if len(mesh_objs) > 1:
    for o in mesh_objs:
        o.select_set(True)
    bpy.context.view_layer.objects.active = mesh_objs[0]
    bpy.ops.object.join()
    hero = bpy.context.active_object
else:
    hero = mesh_objs[0]
    hero.select_set(True)
    bpy.context.view_layer.objects.active = hero

bpy.ops.object.transform_apply(location=False, rotation=True, scale=True)
hero.name = "ColabGeneratedAsset"

tris_before = sum(max(0, len(p.vertices) - 2) for p in hero.data.polygons)
verts_before = len(hero.data.vertices)
stages = {{}}

# 1. Local CPU mesh sanitize
san_res = mesh_sanitize.sanitize_mesh_for_retopo(hero)
stages["mesh_sanitize"] = {{"ok": True, "tris_after": int(san_res.get("tris_after", tris_before))}}

# 2. Decide organic vs CAD retopo (auto checks sharp dihedral edge ratio)
chosen_retopo = retopo_mode
if chosen_retopo == "auto":
    bm = bmesh.new()
    bm.from_mesh(hero.data)
    bm.edges.ensure_lookup_table()
    sharp_count = 0
    manifold_edges = 0
    for e in bm.edges:
        if len(e.link_faces) == 2:
            manifold_edges += 1
            if math.degrees(e.calc_face_angle(0.0)) >= 35.0:
                sharp_count += 1
    bm.free()
    sharp_ratio = (sharp_count / manifold_edges) if manifold_edges > 0 else 0.0
    chosen_retopo = "cad" if sharp_ratio >= 0.18 else "organic"

if chosen_retopo in ("cad", "hardsurface"):
    try:
        r_res = cad_retopo.retopo_cad(hero, unit_scale="meters", add_bevel_hierarchy=False)
        stages["retopo"] = {{"ok": True, "engine": "cad_retopo", "summary": str(r_res.get("metadata_source", "inferred"))}}
    except Exception as exc:
        stages["retopo"] = {{"ok": False, "engine": "cad_retopo", "fallback": "kept_sanitized", "error": str(exc)}}
else:
    high_copy = hero.copy()
    high_copy.data = hero.data.copy()
    high_copy.name = "_ColabHighRef"
    bpy.context.scene.collection.objects.link(high_copy)
    try:
        r_res = retopo_organic.retopo_organic(
            hero,
            high_copy,
            target_tris=min(target_tris, max(128, tris_before * 2)),
            symmetry="auto",
            unit_scale="meters",
            triangulate=False,
        )
        stages["retopo"] = {{"ok": True, "engine": "retopo_organic", "tris_after": int(r_res.get("tris_after", 0))}}
    except Exception as exc:
        stages["retopo"] = {{"ok": False, "engine": "retopo_organic", "fallback": "kept_sanitized", "error": str(exc)}}
    finally:
        if high_copy.name in bpy.data.objects:
            bpy.data.objects.remove(high_copy, do_unlink=True)

# 3. Local CPU UV auto-seam + unwrap
try:
    uv_res = uv_autoseam.auto_place_seams(hero, unwrap=True)
    stages["uv_autoseam"] = {{"ok": True, "seams": int(uv_res.get("seam_edges", 0))}}
except Exception as exc:
    if not hero.data.uv_layers:
        hero.data.uv_layers.new(name="UVMap")
    bpy.ops.object.select_all(action="DESELECT")
    hero.select_set(True)
    bpy.context.view_layer.objects.active = hero
    bpy.ops.object.mode_set(mode="EDIT")
    bpy.ops.mesh.select_all(action="SELECT")
    bpy.ops.uv.smart_project(angle_limit=math.radians(66.0), island_margin=0.02)
    bpy.ops.object.mode_set(mode="OBJECT")
    stages["uv_autoseam"] = {{"ok": True, "fallback": "smart_project", "note": str(exc)}}

# 4. Local CPU Smart PBR material assignment
try:
    mat = pbr_smart_materials.apply_smart_material(hero, preset=preset)
    stages["pbr_smart_materials"] = {{"ok": True, "preset": preset, "material": mat.name if mat else None}}
except Exception as exc:
    stages["pbr_smart_materials"] = {{"ok": False, "preset": preset, "error": str(exc)}}

cleaned_blend = os.path.join(out_dir, "cleaned_asset.blend")
cleaned_glb = os.path.join(out_dir, "cleaned_asset.glb")
bpy.ops.wm.save_as_mainfile(filepath=cleaned_blend)
bpy.ops.object.select_all(action="DESELECT")
hero.select_set(True)
bpy.context.view_layer.objects.active = hero
bpy.ops.export_scene.gltf(
    filepath=cleaned_glb,
    export_format="GLB",
    use_selection=True,
    export_apply=True,
    export_materials="EXPORT",
)

tris_after = sum(max(0, len(p.vertices) - 2) for p in hero.data.polygons)
verts_after = len(hero.data.vertices)
report = {{
    "ok": True,
    "pipeline": ["mesh_sanitize", chosen_retopo, "uv_autoseam", "pbr_smart_materials"],
    "tris_before": int(tris_before),
    "verts_before": int(verts_before),
    "tris_after": int(tris_after),
    "verts_after": int(verts_after),
    "stages": stages,
    "cleaned_blend": os.path.basename(cleaned_blend),
    "cleaned_glb": os.path.basename(cleaned_glb),
}}
with open(os.path.join(out_dir, "mesh_clean_report.json"), "w", encoding="utf-8") as fh:
    json.dump(report, fh, indent=2)
print("MESH_CLEAN_OK", json.dumps(report))
'''


def ingest_mesh_gen_result(
    result_zip: str,
    out_dir: str,
    auto_clean: bool = True,
    *,
    expected_job_id: str | None = None,
    retopo_mode: str = "auto",
    target_tris: int | None = None,
    preset: str = "anodized_gunmetal",
    blender_bin: str | None = None,
) -> dict[str, Any]:
    """Safely ingest a ``colab_mesh_gen`` result bundle and optionally run local Tier 0-1 CPU cleanup.

    1. Verifies zip-slip, symlink, size, job ID, and every SHA-256 output digest via
       ``ingest_colab_result_bundle``.
    2. Locates the extracted raw mesh (``.glb`` / ``.gltf`` / ``.obj``).
    3. When ``auto_clean=True`` and Blender 5.2+ is available locally, pipes the mesh through
       ``mesh_sanitize`` -> ``retopo_organic`` / ``cad_retopo`` -> ``uv_autoseam`` ->
       ``pbr_smart_materials`` on Tier 0-1 local CPU and writes ``cleaned_asset.blend`` +
       ``cleaned_asset.glb``.
    """
    import subprocess  # noqa: PLC0415
    import tempfile  # noqa: PLC0415

    ingested = ingest_colab_result_bundle(
        result_zip,
        out_dir,
        expected_job_id=expected_job_id,
    )
    outputs = ingested.get("outputs") or {}

    # Locate raw mesh in priority order: .glb > .gltf > .obj
    raw_mesh_path: str | None = None
    for ext_pref in (".glb", ".gltf", ".obj"):
        for _label, fpath in sorted(outputs.items()):
            if fpath.lower().endswith(ext_pref) and os.path.isfile(fpath):
                raw_mesh_path = fpath
                break
        if raw_mesh_path:
            break

    # Load optional mesh_gen_report.json from bundle outputs
    gen_report: dict[str, Any] = {}
    for label, fpath in sorted(outputs.items()):
        if (label == "mesh_gen_report" or os.path.basename(fpath) == "mesh_gen_report.json") and os.path.isfile(fpath):
            try:
                with open(fpath, encoding="utf-8") as fh:
                    parsed = json.load(fh)
                if isinstance(parsed, dict):
                    gen_report = parsed
            except (OSError, json.JSONDecodeError):
                pass
            break

    resolved_target_tris = int(target_tris or gen_report.get("target_tris") or 8000)
    resolved_retopo = str(retopo_mode or gen_report.get("retopo_mode") or "auto")
    resolved_preset = str(preset or gen_report.get("preset") or "anodized_gunmetal")

    cleaned_blend: str | None = None
    cleaned_glb: str | None = None
    auto_clean_applied = False
    clean_report: dict[str, Any] = {}

    if auto_clean:
        if raw_mesh_path is None:
            clean_report = {"ok": False, "status": "no_raw_mesh_found"}
        else:
            blender_exe = _find_local_blender(blender_bin)
            kit_dir = os.path.abspath(os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))
            kit_blender = os.path.join(kit_dir, "blender")
            kit_core = os.path.join(kit_dir, "core")
            if not blender_exe or not os.path.isfile(blender_exe):
                clean_report = {"ok": False, "status": "blender_not_found_skipped_auto_clean"}
            else:
                with tempfile.TemporaryDirectory(prefix="parallax_mesh_clean_") as tmp:
                    runner_path = os.path.join(tmp, "_mesh_clean_runner.py")
                    cfg_path = os.path.join(tmp, "_mesh_clean_cfg.json")
                    with open(runner_path, "w", encoding="utf-8") as fh:
                        fh.write(_build_mesh_clean_blender_script(kit_blender, kit_core))
                    with open(cfg_path, "w", encoding="utf-8") as fh:
                        json.dump(
                            {
                                "raw_mesh": raw_mesh_path,
                                "out_dir": ingested["dest_dir"],
                                "retopo_mode": resolved_retopo,
                                "target_tris": resolved_target_tris,
                                "preset": resolved_preset,
                            },
                            fh,
                            indent=2,
                        )
                    proc = subprocess.run(
                        [
                            blender_exe,
                            "--background",
                            "--factory-startup",
                            "--python",
                            runner_path,
                            "--",
                            cfg_path,
                        ],
                        capture_output=True,
                        text=True,
                        check=False,
                    )
                    report_file = os.path.join(ingested["dest_dir"], "mesh_clean_report.json")
                    if proc.returncode == 0 and os.path.isfile(report_file):
                        with open(report_file, encoding="utf-8") as fh:
                            clean_report = json.load(fh)
                        cand_blend = os.path.join(ingested["dest_dir"], "cleaned_asset.blend")
                        cand_glb = os.path.join(ingested["dest_dir"], "cleaned_asset.glb")
                        if os.path.isfile(cand_blend):
                            cleaned_blend = cand_blend
                        if os.path.isfile(cand_glb):
                            cleaned_glb = cand_glb
                        auto_clean_applied = True
                    else:
                        clean_report = {
                            "ok": False,
                            "status": "blender_clean_failed",
                            "returncode": int(proc.returncode),
                            "stderr_tail": (proc.stderr or "")[-500:],
                        }

    return {
        "ok": True,
        "job_id": ingested["job_id"],
        "task_kind": ingested.get("task_kind"),
        "status": ingested.get("status", "ok"),
        "mode": gen_report.get("mode"),
        "backend": gen_report.get("resolved_backend") or gen_report.get("requested_backend"),
        "dest_dir": ingested["dest_dir"],
        "raw_mesh": raw_mesh_path,
        "cleaned_blend": cleaned_blend,
        "cleaned_glb": cleaned_glb,
        "auto_clean_requested": bool(auto_clean),
        "auto_clean_applied": bool(auto_clean_applied),
        "auto_clean_report": clean_report,
        "gen_report": gen_report,
        "outputs": outputs,
        "gpu_info": ingested.get("gpu_info", {}),
        "manifest": ingested["manifest"],
    }
