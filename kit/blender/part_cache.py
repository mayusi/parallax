"""Incremental per-part dirty hashing cache and safe Cycles GPU/CPU auto-detect.

Phase 6.3 of Parallax 3D:
  1. ``compute_part_hash(...)`` + ``PartCache`` store per-part outputs under
     ``build/cache/parts/<sha256>/`` so retopo, UV packing, cage generation,
     and texture baking ONLY re-run on parts whose geometry, parameters, or
     material definitions actually changed.
  2. ``configure_cycles_device(scene, prefer_gpu=True)`` safely probes Cycles
     backends in priority order (``OPTIX > CUDA > HIP > ONEAPI > METAL``) on
     Tier 2+ GPUs and falls back cleanly to tuned ``CPU`` rendering on Tier 0-1
     low-spec Windows PCs without ever raising on headless/no-GPU machines.

All caching functions are pure Python + NumPy (no Blender dependency required).
"""

from __future__ import annotations

import hashlib
import json
import os
import shutil
import time
from typing import Any

import numpy as np

try:
    import bpy  # type: ignore
except ImportError:  # pragma: no cover - pure Python mode
    bpy = None

GPU_BACKEND_PRIORITY: tuple[str, ...] = ("OPTIX", "CUDA", "HIP", "ONEAPI", "METAL")
DEFAULT_CACHE_ROOT = os.path.join("build", "cache", "parts")


def _update_hash_canonical(hasher: "hashlib._Hash", value: Any) -> None:
    """Deterministically feed arbitrary Python/NumPy data into a SHA-256 hasher."""
    if value is None:
        hasher.update(b"N;")
    elif isinstance(value, bool):
        hasher.update(b"B1;" if value else b"B0;")
    elif isinstance(value, int):
        hasher.update(f"I{value};".encode("utf-8"))
    elif isinstance(value, float):
        # Quantize tiny floating-point noise at 1e-6 so identical geometry hashes identically
        q = 0.0 if abs(value) < 1e-12 else round(float(value), 6)
        hasher.update(f"F{q:.6f};".encode("utf-8"))
    elif isinstance(value, str):
        b = value.encode("utf-8")
        hasher.update(f"S{len(b)}:".encode("utf-8"))
        hasher.update(b)
        hasher.update(b";")
    elif isinstance(value, (bytes, bytearray)):
        hasher.update(f"Y{len(value)}:".encode("utf-8"))
        hasher.update(value)
        hasher.update(b";")
    elif isinstance(value, np.ndarray):
        arr = np.ascontiguousarray(value)
        if np.issubdtype(arr.dtype, np.floating):
            arr = np.round(arr.astype(np.float64), 6)
            arr[np.abs(arr) < 1e-12] = 0.0
        hasher.update(f"A{arr.dtype.str}:{arr.shape}:".encode("utf-8"))
        hasher.update(arr.tobytes())
        hasher.update(b";")
    elif isinstance(value, dict):
        hasher.update(b"D{")
        for k in sorted(value.keys(), key=lambda x: str(x)):
            _update_hash_canonical(hasher, str(k))
            _update_hash_canonical(hasher, value[k])
        hasher.update(b"};")
    elif isinstance(value, (list, tuple)):
        hasher.update(f"L{len(value)}[".encode("utf-8"))
        for item in value:
            _update_hash_canonical(hasher, item)
        hasher.update(b"];")
    elif isinstance(value, set):
        items = sorted(value, key=lambda x: str(x))
        hasher.update(f"T{len(items)}[".encode("utf-8"))
        for item in items:
            _update_hash_canonical(hasher, item)
        hasher.update(b"];")
    else:
        _update_hash_canonical(hasher, repr(value))


def compute_part_hash(
    part_name: str,
    verts: Any,
    faces: Any,
    params: dict[str, Any] | None = None,
    materials: Any = None,
    stage: str = "all",
    version: str = "v3.2",
) -> str:
    """Compute a deterministic SHA-256 content hash for a 3D part + stage inputs.

    Any change in geometry (vertices/faces), pipeline parameters, material specs,
    or stage name produces a new hash; unchanged parts produce the exact same
    64-character hex digest across runs.
    """
    h = hashlib.sha256()
    _update_hash_canonical(h, version)
    _update_hash_canonical(h, str(stage))
    _update_hash_canonical(h, str(part_name))

    if verts is not None:
        v_arr = np.asarray(verts, dtype=np.float64).reshape(-1, 3) if len(verts) else np.zeros((0, 3), dtype=np.float64)
        _update_hash_canonical(h, v_arr)
    else:
        _update_hash_canonical(h, None)

    if faces is not None:
        # Faces may be jagged polygons (tris/quads/ngons) or an ndarray
        if isinstance(faces, np.ndarray):
            _update_hash_canonical(h, faces.astype(np.int64, copy=False))
        else:
            norm_faces = [[int(idx) for idx in poly] for poly in faces]
            _update_hash_canonical(h, norm_faces)
    else:
        _update_hash_canonical(h, None)

    _update_hash_canonical(h, params or {})
    _update_hash_canonical(h, materials)
    return h.hexdigest()


def compute_blender_object_hash(
    obj: Any,
    params: dict[str, Any] | None = None,
    stage: str = "all",
    version: str = "v3.2",
) -> str:
    """Extract mesh geometry & material signatures from a Blender object and hash it."""
    if obj is None or getattr(obj, "data", None) is None:
        raise ValueError("Expected a valid Blender mesh object")
    me = obj.data
    n_verts = len(me.vertices)
    verts = np.empty(n_verts * 3, dtype=np.float64)
    if n_verts:
        me.vertices.foreach_get("co", verts)
    verts = verts.reshape(-1, 3)
    faces = [list(p.vertices) for p in me.polygons]
    mat_sigs = []
    for m in me.materials:
        if m is None:
            mat_sigs.append(None)
            continue
        sig: dict[str, Any] = {"name": m.name, "use_nodes": bool(getattr(m, "use_nodes", False))}
        if sig["use_nodes"] and getattr(m, "node_tree", None) is not None:
            bsdf = next((n for n in m.node_tree.nodes if n.type == "BSDF_PRINCIPLED"), None)
            if bsdf is not None:
                for sock_name in ("Base Color", "Roughness", "Metallic"):
                    if sock_name in bsdf.inputs:
                        val = bsdf.inputs[sock_name].default_value
                        sig[sock_name] = list(val) if hasattr(val, "__iter__") else float(val)
        mat_sigs.append(sig)
    return compute_part_hash(
        part_name=obj.name,
        verts=verts,
        faces=faces,
        params=params,
        materials=mat_sigs,
        stage=stage,
        version=version,
    )


def _validate_hex_key(part_hash: str) -> str:
    key = str(part_hash).strip().lower()
    if not key or len(key) > 128 or any(c not in "0123456789abcdef_-" for c in key):
        raise ValueError(f"Invalid part cache hash key: {part_hash!r}")
    return key


class PartCache:
    """Content-addressed disk cache under ``<root>/<sha256>/`` for per-part stages."""

    def __init__(self, root: str = DEFAULT_CACHE_ROOT) -> None:
        self.root = os.path.abspath(root)
        self._hits = 0
        self._misses = 0
        self._puts = 0

    def entry_dir(self, part_hash: str) -> str:
        key = _validate_hex_key(part_hash)
        return os.path.join(self.root, key)

    def _meta_path(self, part_hash: str) -> str:
        return os.path.join(self.entry_dir(part_hash), "meta.json")

    def has(self, part_hash: str) -> bool:
        return os.path.isfile(self._meta_path(part_hash))

    def get(self, part_hash: str, verify_files: bool = True) -> dict[str, Any] | None:
        """Fetch cached metadata and artifact paths if valid, else return None."""
        meta_path = self._meta_path(part_hash)
        if not os.path.isfile(meta_path):
            self._misses += 1
            return None
        try:
            with open(meta_path, encoding="utf-8") as fh:
                entry = json.load(fh)
        except (OSError, json.JSONDecodeError):
            self._misses += 1
            return None

        entry_root = self.entry_dir(part_hash)
        artifacts = entry.get("artifacts", {})
        resolved_artifacts: dict[str, str] = {}
        if verify_files:
            for name, rec in artifacts.items():
                rel = rec["rel_path"] if isinstance(rec, dict) else str(rec)
                fpath = os.path.join(entry_root, rel)
                if not os.path.isfile(fpath):
                    self._misses += 1
                    return None
                if isinstance(rec, dict) and rec.get("sha256"):
                    actual = _sha256_file(fpath)
                    if actual != rec["sha256"]:
                        self._misses += 1
                        return None
                resolved_artifacts[name] = fpath
        else:
            for name, rec in artifacts.items():
                rel = rec["rel_path"] if isinstance(rec, dict) else str(rec)
                resolved_artifacts[name] = os.path.join(entry_root, rel)

        self._hits += 1
        return {
            "hash": entry.get("hash", part_hash),
            "part_name": entry.get("part_name", ""),
            "stage": entry.get("stage", "all"),
            "payload": entry.get("payload", {}),
            "artifacts": resolved_artifacts,
            "created_at": entry.get("created_at"),
            "entry_dir": entry_root,
        }

    def put(
        self,
        part_hash: str,
        payload: dict[str, Any] | None = None,
        *,
        part_name: str = "",
        stage: str = "all",
        artifacts: dict[str, str] | None = None,
    ) -> dict[str, Any]:
        """Store JSON metadata and optional artifact file copies under ``<root>/<hash>/``."""
        key = _validate_hex_key(part_hash)
        target_dir = self.entry_dir(key)
        os.makedirs(target_dir, exist_ok=True)

        stored_artifacts: dict[str, dict[str, str]] = {}
        resolved_artifacts: dict[str, str] = {}
        if artifacts:
            art_dir = os.path.join(target_dir, "artifacts")
            os.makedirs(art_dir, exist_ok=True)
            for label, src_path in artifacts.items():
                src_abs = os.path.abspath(src_path)
                if not os.path.isfile(src_abs):
                    raise FileNotFoundError(f"Cache artifact {label!r} not found: {src_path}")
                safe_label = "".join(c if c.isalnum() or c in "._-" else "_" for c in str(label))
                ext = os.path.splitext(src_abs)[1]
                fname = f"{safe_label}{ext}" if not safe_label.endswith(ext) else safe_label
                dst_abs = os.path.join(art_dir, fname)
                if os.path.normcase(src_abs) != os.path.normcase(dst_abs):
                    shutil.copy2(src_abs, dst_abs)
                rel = os.path.join("artifacts", fname).replace("\\", "/")
                stored_artifacts[label] = {
                    "rel_path": rel,
                    "sha256": _sha256_file(dst_abs),
                }
                resolved_artifacts[label] = dst_abs

        record = {
            "schema": 1,
            "hash": key,
            "part_name": part_name,
            "stage": stage,
            "created_at": time.time(),
            "payload": payload or {},
            "artifacts": stored_artifacts,
        }
        tmp_meta = self._meta_path(key) + ".tmp"
        with open(tmp_meta, "w", encoding="utf-8") as fh:
            json.dump(record, fh, indent=2, sort_keys=True)
        os.replace(tmp_meta, self._meta_path(key))

        self._puts += 1
        return {
            "hash": key,
            "part_name": part_name,
            "stage": stage,
            "payload": record["payload"],
            "artifacts": resolved_artifacts,
            "created_at": record["created_at"],
            "entry_dir": target_dir,
        }

    def invalidate(self, part_hash: str) -> bool:
        """Remove a single cached entry by hash. Returns True if it existed."""
        target_dir = self.entry_dir(part_hash)
        if os.path.isdir(target_dir):
            shutil.rmtree(target_dir, ignore_errors=False)
            return True
        return False

    def clear(self) -> int:
        """Remove all cached entries under ``self.root``. Returns count removed."""
        if not os.path.isdir(self.root):
            return 0
        removed = 0
        for name in os.listdir(self.root):
            full = os.path.join(self.root, name)
            if os.path.isdir(full):
                shutil.rmtree(full, ignore_errors=False)
                removed += 1
        return removed

    def stats(self) -> dict[str, Any]:
        """Return cache hit/miss counters, entry count, and disk usage."""
        entries = 0
        total_bytes = 0
        if os.path.isdir(self.root):
            for name in os.listdir(self.root):
                full = os.path.join(self.root, name)
                if os.path.isdir(full) and os.path.isfile(os.path.join(full, "meta.json")):
                    entries += 1
                    for dirpath, _dirs, filenames in os.walk(full):
                        for fn in filenames:
                            try:
                                total_bytes += os.path.getsize(os.path.join(dirpath, fn))
                            except OSError:
                                pass
        total_lookups = self._hits + self._misses
        hit_rate = (self._hits / total_lookups) if total_lookups else 0.0
        return {
            "root": self.root,
            "entries": entries,
            "bytes": total_bytes,
            "hits": self._hits,
            "misses": self._misses,
            "puts": self._puts,
            "hit_rate": round(hit_rate, 4),
        }


def _sha256_file(path: str) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as fh:
        for chunk in iter(lambda: fh.read(65536), b""):
            h.update(chunk)
    return h.hexdigest()


def configure_cycles_device(
    scene: Any = None,
    prefer_gpu: bool = True,
    *,
    cycles_prefs: Any = None,
    low_tier_cpu_tile_size: int = 256,
    enable_denoising: bool = True,
) -> dict[str, Any]:
    """Safely configure Blender Cycles compute device with GPU auto-detect and CPU fallback.

    Probes backends in order ``OPTIX > CUDA > HIP > ONEAPI > METAL``.
    On Tier 0-1 PCs without a supported GPU (or headless CI / ``prefer_gpu=False``),
    never raises and configures Cycles cleanly for CPU with memory-friendly tiling
    and OpenImageDenoise when available.

    ``cycles_prefs`` may be injected in pure-Python unit tests to verify backend
    selection logic without launching Blender.
    """
    result: dict[str, Any] = {
        "engine": "CYCLES",
        "device": "CPU",
        "backend": "CPU",
        "gpu_available": False,
        "devices": [],
        "denoising": False,
        "tile_size": int(low_tier_cpu_tile_size),
        "fallback_reason": None,
    }

    if scene is None and bpy is not None:
        scene = getattr(bpy.context, "scene", None)

    if scene is not None:
        try:
            scene.render.engine = "CYCLES"
        except Exception as exc:  # pragma: no cover - defensive
            result["fallback_reason"] = f"cycles_engine_unavailable: {exc}"
            return result

    prefs = cycles_prefs
    if prefs is None and bpy is not None:
        try:
            addon = bpy.context.preferences.addons.get("cycles")
            prefs = addon.preferences if addon is not None else None
        except Exception as exc:
            result["fallback_reason"] = f"cycles_prefs_unavailable: {exc}"
            prefs = None

    selected_backend: str | None = None
    enabled_devices: list[str] = []

    if prefer_gpu and prefs is not None:
        for backend in GPU_BACKEND_PRIORITY:
            try:
                devices = list(prefs.get_devices_for_type(backend))
            except Exception:
                continue
            gpu_devs = [d for d in devices if getattr(d, "type", "") == backend]
            if not gpu_devs:
                continue
            try:
                prefs.compute_device_type = backend
                for d in devices:
                    is_target = getattr(d, "type", "") == backend
                    d.use = is_target
                    if is_target:
                        enabled_devices.append(str(getattr(d, "name", backend)))
                selected_backend = backend
                break
            except Exception:
                enabled_devices.clear()
                continue

    if selected_backend is not None and enabled_devices:
        result["device"] = "GPU"
        result["backend"] = selected_backend
        result["gpu_available"] = True
        result["devices"] = enabled_devices
        if scene is not None and hasattr(scene, "cycles"):
            c = scene.cycles
            try:
                c.device = "GPU"
            except Exception:
                result["device"] = "CPU"
                result["backend"] = "CPU"
                result["gpu_available"] = False
                result["fallback_reason"] = "scene_gpu_switch_failed"
            if result["device"] == "GPU":
                if hasattr(c, "use_auto_tile"):
                    c.use_auto_tile = True
                if hasattr(c, "tile_size"):
                    c.tile_size = 2048
                    result["tile_size"] = 2048
                if enable_denoising and hasattr(c, "use_denoising"):
                    c.use_denoising = True
                    result["denoising"] = True
                    if hasattr(c, "denoiser"):
                        try:
                            c.denoiser = "OPTIX" if selected_backend == "OPTIX" else "OPENIMAGEDENOISE"
                        except Exception:
                            try:
                                c.denoiser = "OPENIMAGEDENOISE"
                            except Exception:
                                pass
    else:
        if not prefer_gpu:
            result["fallback_reason"] = "prefer_gpu_false"
        elif prefs is None:
            result["fallback_reason"] = result["fallback_reason"] or "no_cycles_prefs"
        else:
            result["fallback_reason"] = "no_supported_gpu_detected"

        if prefs is not None:
            try:
                prefs.compute_device_type = "NONE"
            except Exception:
                pass
        if scene is not None and hasattr(scene, "cycles"):
            c = scene.cycles
            try:
                c.device = "CPU"
            except Exception:
                pass
            if hasattr(c, "use_auto_tile"):
                c.use_auto_tile = True
            if hasattr(c, "tile_size"):
                c.tile_size = int(low_tier_cpu_tile_size)
            if hasattr(c, "use_denoising"):
                c.use_denoising = bool(enable_denoising)
                result["denoising"] = bool(enable_denoising)
            if enable_denoising and hasattr(c, "denoiser"):
                try:
                    c.denoiser = "OPENIMAGEDENOISE"
                except Exception:
                    pass
            if hasattr(c, "denoising_use_gpu"):
                try:
                    c.denoising_use_gpu = False
                except Exception:
                    pass

    return result
