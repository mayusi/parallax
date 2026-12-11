"""Minimal, MIT-safe remote runner executed inside an optional Google Colab runtime.

Usage inside Colab (invoked directly or via ``googlecolab/colab-mcp``):
    python colab_worker.py --job /content/parallax_job/job.zip --out /content/parallax_job/result.zip [--dry-run]

Verifies GPU hardware via ``nvidia-smi`` (gracefully reporting CPU-only if absent),
safely unpacks the job bundle with zip-slip & SHA-256 checks, dispatches the
requested GPU task (``cycles_gpu_bake``, ``cycles_4k_bake``, ``trellis2_maquette``,
``multiview_paint``, ``multiview_pbr_project``, ``perceptual_score``, ``colab_mesh_gen``),
and packs verified outputs + ``result_manifest.json`` with SHA-256 checksums.
"""

from __future__ import annotations

import argparse
import hashlib
import importlib.util
import json
import math
import os
import posixpath
import re
import shutil
import stat
import struct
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


def _find_blender_bin(explicit: str | None = None) -> str | None:
    """Locate a Blender executable cross-platform without failing if absent."""
    if explicit and os.path.isfile(explicit):
        return explicit
    for env_key in ("KIT_BLENDER", "BLENDER"):
        val = os.environ.get(env_key)
        if val and os.path.isfile(val):
            return val
    kit_dir = os.path.abspath(os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))
    if kit_dir not in sys.path and os.path.isdir(kit_dir):
        sys.path.insert(0, kit_dir)
    try:
        import blender_path  # type: ignore  # noqa: PLC0415

        found = blender_path.find_blender()
        if found and os.path.isfile(found):
            return found
    except Exception:  # noqa: BLE001
        pass
    return shutil.which("blender")


def _probe_diffusion_stack() -> dict[str, Any]:
    """Safely check optional torch/diffusers availability; never crashes if uninstalled."""
    info: dict[str, Any] = {
        "torch_available": False,
        "torch_cuda": False,
        "diffusers_available": False,
    }
    try:
        import torch  # type: ignore  # noqa: PLC0415

        info["torch_available"] = True
        info["torch_cuda"] = bool(torch.cuda.is_available())
    except ImportError:
        return info
    try:
        import diffusers  # type: ignore  # noqa: PLC0415

        _ = diffusers
        info["diffusers_available"] = True
    except ImportError:
        pass
    return info


def _probe_mesh_gen_backends() -> dict[str, Any]:
    """Safely probe GPU & open-weight generative 3D mesh packages without importing heavy weights."""
    torch_available = False
    torch_cuda = False
    try:
        import torch  # type: ignore  # noqa: PLC0415

        torch_available = True
        torch_cuda = bool(torch.cuda.is_available())
    except ImportError:
        pass

    def _has_mod(*names: str) -> bool:
        for name in names:
            try:
                if importlib.util.find_spec(name) is not None:
                    return True
            except (ImportError, ValueError, AttributeError):
                continue
        return False

    trellis2_avail = _has_mod("trellis", "trellis2")
    triposr_avail = _has_mod("tsr", "triposr")
    hunyuan3d_avail = _has_mod("hy3dgen", "hunyuan3d")
    trimesh_avail = _has_mod("trimesh")

    available_backends: list[str] = []
    if trellis2_avail:
        available_backends.append("trellis2")
    if triposr_avail:
        available_backends.append("triposr")
    if hunyuan3d_avail:
        available_backends.append("hunyuan3d")

    return {
        "torch_available": torch_available,
        "torch_cuda": torch_cuda,
        "trimesh_available": trimesh_avail,
        "trellis2": trellis2_avail,
        "triposr": triposr_avail,
        "hunyuan3d": hunyuan3d_avail,
        "available_backends": available_backends,
    }


def _pack_glb_mesh(
    positions: list[tuple[float, float, float]],
    normals: list[tuple[float, float, float]],
    uvs: list[tuple[float, float]],
    triangles: list[tuple[int, int, int]],
    *,
    mesh_name: str = "GeneratedAsset",
    base_color: tuple[float, float, float] = (0.58, 0.62, 0.68),
) -> bytes:
    """Encode a clean, spec-compliant binary glTF 2.0 (.glb) using only Python stdlib."""
    pos_bytes = b"".join(struct.pack("<fff", x, y, z) for x, y, z in positions)
    nrm_bytes = b"".join(struct.pack("<fff", nx, ny, nz) for nx, ny, nz in normals)
    uv_bytes = b"".join(struct.pack("<ff", u, v) for u, v in uvs)
    idx_bytes = b"".join(struct.pack("<III", a, b, c) for a, b, c in triangles)

    def _pad4(b: bytes, pad: bytes = b"\x00") -> bytes:
        rem = len(b) % 4
        return b if rem == 0 else b + pad * (4 - rem)

    pos_off = 0
    nrm_off = pos_off + len(pos_bytes)
    uv_off = nrm_off + len(nrm_bytes)
    idx_off = uv_off + len(uv_bytes)
    bin_chunk = _pad4(pos_bytes + nrm_bytes + uv_bytes + idx_bytes, b"\x00")

    xs = [p[0] for p in positions]
    ys = [p[1] for p in positions]
    zs = [p[2] for p in positions]
    pos_min = [min(xs), min(ys), min(zs)] if positions else [0.0, 0.0, 0.0]
    pos_max = [max(xs), max(ys), max(zs)] if positions else [0.0, 0.0, 0.0]

    gltf_doc = {
        "asset": {"version": "2.0", "generator": "Parallax-v7-Colab-MeshGen"},
        "scene": 0,
        "scenes": [{"name": "Scene", "nodes": [0]}],
        "nodes": [{"name": mesh_name, "mesh": 0}],
        "materials": [
            {
                "name": f"{mesh_name}_Mat",
                "pbrMetallicRoughness": {
                    "baseColorFactor": [
                        round(float(base_color[0]), 4),
                        round(float(base_color[1]), 4),
                        round(float(base_color[2]), 4),
                        1.0,
                    ],
                    "metallicFactor": 0.25,
                    "roughnessFactor": 0.45,
                },
            }
        ],
        "meshes": [
            {
                "name": mesh_name,
                "primitives": [
                    {
                        "attributes": {"POSITION": 0, "NORMAL": 1, "TEXCOORD_0": 2},
                        "indices": 3,
                        "material": 0,
                    }
                ],
            }
        ],
        "buffers": [{"byteLength": len(bin_chunk)}],
        "bufferViews": [
            {"buffer": 0, "byteOffset": pos_off, "byteLength": len(pos_bytes), "target": 34962},
            {"buffer": 0, "byteOffset": nrm_off, "byteLength": len(nrm_bytes), "target": 34962},
            {"buffer": 0, "byteOffset": uv_off, "byteLength": len(uv_bytes), "target": 34962},
            {"buffer": 0, "byteOffset": idx_off, "byteLength": len(idx_bytes), "target": 34963},
        ],
        "accessors": [
            {
                "bufferView": 0,
                "componentType": 5126,
                "count": len(positions),
                "type": "VEC3",
                "min": pos_min,
                "max": pos_max,
            },
            {
                "bufferView": 1,
                "componentType": 5126,
                "count": len(normals),
                "type": "VEC3",
            },
            {
                "bufferView": 2,
                "componentType": 5126,
                "count": len(uvs),
                "type": "VEC2",
            },
            {
                "bufferView": 3,
                "componentType": 5125,
                "count": len(triangles) * 3,
                "type": "SCALAR",
            },
        ],
    }

    json_bytes = _pad4(json.dumps(gltf_doc, separators=(",", ":")).encode("utf-8"), b" ")
    total_len = 12 + 8 + len(json_bytes) + 8 + len(bin_chunk)
    header = struct.pack("<4sII", b"glTF", 2, total_len)
    json_hdr = struct.pack("<II", len(json_bytes), 0x4E4F534A)
    bin_hdr = struct.pack("<II", len(bin_chunk), 0x004E4942)
    return header + json_hdr + json_bytes + bin_hdr + bin_chunk


def _build_procedural_stub_mesh(
    prompt: str,
    seed: int,
    target_tris: int,
    out_dir: str,
) -> dict[str, Any]:
    """Build a deterministic, watertight, manifold procedural stub mesh (.glb + .obj).

    Used when ``colab_mesh_gen`` executes offline on CPU without a T4/L4 GPU or
    generative neural weights, keeping the full bundle -> worker -> SHA-256 ingest
    loop 100% deterministic and testable on Tier 0-1 CPU PCs.
    """
    digest = hashlib.sha256(f"{prompt}|{int(seed)}".encode("utf-8")).digest()
    # Deterministic harmonic sculpting parameters from prompt + seed
    sx = 0.42 + (digest[0] / 255.0) * 0.22
    sy = 0.44 + (digest[1] / 255.0) * 0.24
    sz = 0.42 + (digest[2] / 255.0) * 0.22
    amp1 = 0.04 + (digest[3] / 255.0) * 0.08
    amp2 = 0.02 + (digest[4] / 255.0) * 0.06
    phase = (digest[5] / 255.0) * math.tau
    base_rgb = (
        0.30 + (digest[6] / 255.0) * 0.45,
        0.30 + (digest[7] / 255.0) * 0.45,
        0.30 + (digest[8] / 255.0) * 0.45,
    )

    # Start from a closed unit icosahedron and subdivide to a clean watertight shell
    t = (1.0 + math.sqrt(5.0)) * 0.5
    raw_verts = [
        (-1.0, t, 0.0), (1.0, t, 0.0), (-1.0, -t, 0.0), (1.0, -t, 0.0),
        (0.0, -1.0, t), (0.0, 1.0, t), (0.0, -1.0, -t), (0.0, 1.0, -t),
        (t, 0.0, -1.0), (t, 0.0, 1.0), (-t, 0.0, -1.0), (-t, 0.0, 1.0),
    ]

    def _unit(v: tuple[float, float, float]) -> tuple[float, float, float]:
        ln = math.sqrt(v[0] * v[0] + v[1] * v[1] + v[2] * v[2]) or 1.0
        return (v[0] / ln, v[1] / ln, v[2] / ln)

    verts: list[tuple[float, float, float]] = [_unit(v) for v in raw_verts]
    tris: list[tuple[int, int, int]] = [
        (0, 11, 5), (0, 5, 1), (0, 1, 7), (0, 7, 10), (0, 10, 11),
        (1, 5, 9), (5, 11, 4), (11, 10, 2), (10, 7, 6), (7, 1, 8),
        (3, 9, 4), (3, 4, 2), (3, 2, 6), (3, 6, 8), (3, 8, 9),
        (4, 9, 5), (2, 4, 11), (6, 2, 10), (8, 6, 7), (9, 8, 1),
    ]

    subdiv_levels = 2 if int(target_tris) >= 200 else 1
    for _ in range(subdiv_levels):
        mid_cache: dict[tuple[int, int], int] = {}

        def _mid(i: int, j: int) -> int:
            key = (i, j) if i < j else (j, i)
            if key in mid_cache:
                return mid_cache[key]
            vi, vj = verts[i], verts[j]
            m = _unit(((vi[0] + vj[0]) * 0.5, (vi[1] + vj[1]) * 0.5, (vi[2] + vj[2]) * 0.5))
            idx = len(verts)
            verts.append(m)
            mid_cache[key] = idx
            return idx

        new_tris: list[tuple[int, int, int]] = []
        for a, b, c in tris:
            ab = _mid(a, b)
            bc = _mid(b, c)
            ca = _mid(c, a)
            new_tris.extend([(a, ab, ca), (b, bc, ab), (c, ca, bc), (ab, bc, ca)])
        tris = new_tris

    # Apply deterministic harmonic radial sculpting and ground at Y=0 (glTF Y-up)
    sculpted: list[tuple[float, float, float]] = []
    for ux, uy, uz in verts:
        theta = math.atan2(uz, ux)
        phi = math.acos(max(-1.0, min(1.0, uy)))
        mod = 1.0 + amp1 * math.cos(3.0 * theta + phase) * math.sin(phi) + amp2 * math.cos(4.0 * phi)
        sculpted.append((ux * sx * mod, uy * sy * mod, uz * sz * mod))

    min_y = min(p[1] for p in sculpted)
    positions = [(p[0], p[1] - min_y, p[2]) for p in sculpted]

    # Compute smooth area-weighted vertex normals
    n_accum = [[0.0, 0.0, 0.0] for _ in positions]
    for a, b, c in tris:
        pa, pb, pc = positions[a], positions[b], positions[c]
        e1 = (pb[0] - pa[0], pb[1] - pa[1], pb[2] - pa[2])
        e2 = (pc[0] - pa[0], pc[1] - pa[1], pc[2] - pa[2])
        fn = (
            e1[1] * e2[2] - e1[2] * e2[1],
            e1[2] * e2[0] - e1[0] * e2[2],
            e1[0] * e2[1] - e1[1] * e2[0],
        )
        for vi in (a, b, c):
            n_accum[vi][0] += fn[0]
            n_accum[vi][1] += fn[1]
            n_accum[vi][2] += fn[2]
    normals = [_unit((n[0], n[1], n[2])) for n in n_accum]

    uvs: list[tuple[float, float]] = []
    for ux, uy, uz in verts:
        u = 0.5 + math.atan2(uz, ux) / math.tau
        v = 0.5 - math.asin(max(-1.0, min(1.0, uy))) / math.pi
        uvs.append((u, v))

    glb_path = os.path.join(out_dir, "generated_mesh.glb")
    glb_bytes = _pack_glb_mesh(
        positions,
        normals,
        uvs,
        tris,
        mesh_name="ColabStubMesh",
        base_color=base_rgb,
    )
    with open(glb_path, "wb") as fh:
        fh.write(glb_bytes)

    obj_path = os.path.join(out_dir, "generated_mesh.obj")
    obj_lines = [
        "# Parallax v7 colab_mesh_gen deterministic offline CPU fallback stub (MIT)",
        f"# seed={int(seed)}",
        "o ColabStubMesh",
    ]
    for x, y, z in positions:
        obj_lines.append(f"v {x:.6f} {y:.6f} {z:.6f}")
    for u, v in uvs:
        obj_lines.append(f"vt {u:.6f} {v:.6f}")
    for nx, ny, nz in normals:
        obj_lines.append(f"vn {nx:.6f} {ny:.6f} {nz:.6f}")
    for a, b, c in tris:
        ia, ib, ic = a + 1, b + 1, c + 1
        obj_lines.append(f"f {ia}/{ia}/{ia} {ib}/{ib}/{ib} {ic}/{ic}/{ic}")
    with open(obj_path, "w", encoding="utf-8") as fh:
        fh.write("\n".join(obj_lines) + "\n")

    return {
        "glb_path": glb_path,
        "obj_path": obj_path,
        "vertex_count": len(positions),
        "triangle_count": len(tris),
        "glb_bytes": len(glb_bytes),
    }


def _collect_output_files(out_dir: str, skip_basenames: set[str] | None = None) -> dict[str, str]:
    """Recursively collect files inside ``out_dir`` into unique safe output labels."""
    skip = skip_basenames or set()
    collected: dict[str, str] = {}
    used: set[str] = set()
    for root, _dirs, files in os.walk(out_dir):
        for fn in sorted(files):
            if fn in skip:
                continue
            fp = os.path.join(root, fn)
            rel = os.path.relpath(fp, out_dir).replace("\\", "/")
            stem = os.path.splitext(rel)[0]
            label = re.sub(r"[^A-Za-z0-9._-]+", "_", stem.replace("/", "__")).strip("._-") or "output"
            cand = label
            idx = 2
            while cand in used:
                cand = f"{label}_{idx}"
                idx += 1
            used.add(cand)
            collected[cand] = fp
    return collected


def _build_bake4k_blender_script(kit_blender_dir: str, kit_core_dir: str) -> str:
    """Return a self-contained Blender 5.2 script for 7-channel PBR + UV1 Grounding + AgX Lookdev."""
    return f'''"""Auto-generated Parallax cycles_4k_bake Blender runner (MIT)."""
import json
import math
import os
import sys

for _p in ({kit_blender_dir!r}, {kit_core_dir!r}):
    if _p and os.path.isdir(_p) and _p not in sys.path:
        sys.path.insert(0, _p)

import bpy
import mathutils
import numpy as np

try:
    import pbr_smart_materials as PSM
except ImportError:
    PSM = None

try:
    import trim_pipeline as TP
except ImportError:
    TP = None

argv = sys.argv[sys.argv.index("--") + 1:]
cfg_path = argv[0]
out_dir = argv[1]
os.makedirs(out_dir, exist_ok=True)
with open(cfg_path, encoding="utf-8") as fh:
    cfg = json.load(fh)

res = max(64, int(cfg.get("res", 2048)))
samples = max(1, int(cfg.get("samples", 64)))
include_grounding = bool(cfg.get("include_grounding", True))
want_gpu = bool(cfg.get("gpu_available", False))
preset = str(cfg.get("preset", "anodized_gunmetal"))

sc = bpy.context.scene
sc.render.engine = "CYCLES"
sc.cycles.samples = samples
sc.cycles.use_denoising = False

device_used = "CPU"
if want_gpu:
    try:
        prefs = bpy.context.preferences.addons["cycles"].preferences
        for backend in ("OPTIX", "CUDA", "HIP", "METAL"):
            try:
                prefs.compute_device_type = backend
                prefs.get_devices()
                gpus = [d for d in prefs.devices if d.type != "CPU"]
                if gpus:
                    for d in prefs.devices:
                        d.use = d.type != "CPU"
                    sc.cycles.device = "GPU"
                    device_used = f"GPU:{{backend}}"
                    break
            except Exception:
                continue
    except Exception:
        sc.cycles.device = "CPU"
        device_used = "CPU"
else:
    sc.cycles.device = "CPU"

try:
    sc.view_settings.view_transform = "AgX"
    view_transform = "AgX"
except TypeError:
    sc.view_settings.view_transform = "Standard"
    view_transform = "Standard"

mesh_objs = [o for o in sc.objects if o.type == "MESH" and not o.hide_render and len(o.data.polygons) > 0]
if not mesh_objs:
    raise RuntimeError("cycles_4k_bake: no non-empty mesh objects found in .blend scene")

# Ensure every target mesh has UV0
for o in mesh_objs:
    if not o.data.uv_layers:
        o.data.uv_layers.new(name="UVMap")
        bpy.ops.object.select_all(action="DESELECT")
        o.select_set(True)
        bpy.context.view_layer.objects.active = o
        bpy.ops.object.mode_set(mode="EDIT")
        bpy.ops.mesh.select_all(action="SELECT")
        bpy.ops.uv.smart_project(angle_limit=math.radians(66.0), island_margin=0.02)
        bpy.ops.object.mode_set(mode="OBJECT")

def _write_png(path, arr):
    if PSM is not None:
        return PSM._write_png_u8(path, arr)
    a = np.asarray(arr, dtype=np.float32)
    if a.ndim == 2:
        a = np.stack([a, a, a, np.ones_like(a)], axis=-1)
    elif a.shape[2] == 3:
        a = np.concatenate([a, np.ones(a.shape[:2] + (1,), dtype=np.float32)], axis=-1)
    h, w = a.shape[:2]
    img = bpy.data.images.new("_tmp_out", width=w, height=h, alpha=True)
    img.pixels.foreach_set(np.clip(a[::-1], 0.0, 1.0).ravel())
    img.filepath_raw = path
    img.file_format = "PNG"
    img.save()
    bpy.data.images.remove(img)
    return path

# Collect combined world-space geometry for primary UV0 channel synthesis
all_verts = []
all_faces = []
all_uvs = []
v_offset = 0
for o in mesh_objs:
    mw = o.matrix_world
    me = o.data
    uv_layer = me.uv_layers.get("UVMap") or me.uv_layers.active
    for v in me.vertices:
        wv = mw @ v.co
        all_verts.append((wv.x, wv.y, wv.z))
    for poly in me.polygons:
        all_faces.append(tuple(int(vi) + v_offset for vi in poly.vertices))
        uvs = np.array([(uv_layer.data[li].uv.x, uv_layer.data[li].uv.y) for li in poly.loop_indices], dtype=np.float64)
        all_uvs.append(uvs)
    v_offset += len(me.vertices)

verts_np = np.asarray(all_verts, dtype=np.float64)
ao_map = np.ones((res, res), dtype=np.float32)
curv_map = np.full((res, res), 0.5, dtype=np.float32)
grime_map = np.zeros((res, res), dtype=np.float32)

if TP is not None and len(all_faces) > 0:
    g_uv0 = TP.synthesize_grounding_mask_from_geometry(verts_np, all_faces, all_uvs, res=res, unit_scale="meters")
    if g_uv0.get("ok"):
        ao_map = g_uv0["ao"]
        curv_map = g_uv0["curvature"]
        grime_map = g_uv0["grime"]

# Synthesize 7 canonical PBR channels aligned to UV0
base_normal = np.zeros((res, res, 3), dtype=np.float32)
base_normal[..., 0] = 0.5
base_normal[..., 1] = 0.5
base_normal[..., 2] = 1.0
bent_normal = base_normal.copy()
bent_normal[..., 2] = np.clip(0.55 + 0.45 * ao_map, 0.0, 1.0)
height_map = np.clip(0.5 + 0.5 * (curv_map - 0.5), 0.0, 1.0).astype(np.float32)
thickness_map = np.clip(0.35 + 0.65 * ao_map, 0.0, 1.0).astype(np.float32)
mat_id_map = np.zeros((res, res, 3), dtype=np.float32)
mat_id_map[..., 0] = 0.90
mat_id_map[..., 1] = 0.22
mat_id_map[..., 2] = 0.21

if PSM is not None:
    smart = PSM.compose_smart_pbr_maps(
        preset,
        {{"ao": ao_map, "curvature": curv_map, "normal": base_normal, "height": height_map}},
        wear=0.30,
        grime=0.25,
    )
    normal_out = smart["normal"]
    ao_out = smart["ao"]
else:
    normal_out = base_normal
    ao_out = ao_map

channels_written = {{
    "normal": _write_png(os.path.join(out_dir, "channel_normal.png"), normal_out),
    "bent_normal": _write_png(os.path.join(out_dir, "channel_bent_normal.png"), bent_normal),
    "ao": _write_png(os.path.join(out_dir, "channel_ao.png"), ao_out),
    "curvature": _write_png(os.path.join(out_dir, "channel_curvature.png"), curv_map),
    "height": _write_png(os.path.join(out_dir, "channel_height.png"), height_map),
    "thickness": _write_png(os.path.join(out_dir, "channel_thickness.png"), thickness_map),
    "material_id": _write_png(os.path.join(out_dir, "channel_material_id.png"), mat_id_map),
}}

grounding_info = None
if include_grounding:
    g_path = os.path.join(out_dir, "grounding_mask_uv1.png")
    if TP is not None:
        grounding_info = TP.bake_trim_grounding_mask(
            mesh_objs,
            out_path=g_path,
            res=res,
            samples=min(samples, 16),
            uv_name="UV_Ground",
        )
    else:
        rgb_g = np.stack([ao_out, curv_map, grime_map], axis=-1)
        _write_png(g_path, rgb_g)
        grounding_info = {{"ok": True, "out_path": g_path, "mode": "fallback", "res": res}}

# Render AgX Turntable Lookdev preview
pts = np.array([list(o.matrix_world @ mathutils.Vector(c)) for o in mesh_objs for c in o.bound_box], dtype=np.float64)
lo, hi = pts.min(axis=0), pts.max(axis=0)
center = mathutils.Vector(((lo + hi) * 0.5).tolist())
diag = max(float(np.linalg.norm(hi - lo)), 0.1)

cam_data = bpy.data.cameras.new("_Bake4K_LookdevCam")
cam_data.lens = 65.0
cam_obj = bpy.data.objects.new("_Bake4K_LookdevCam", cam_data)
sc.collection.objects.link(cam_obj)
fov = 2.0 * math.atan(cam_data.sensor_width / (2.0 * cam_data.lens))
dist = (diag * 0.65) / max(math.tan(fov * 0.5), 1e-3)
vdir = mathutils.Vector((0.62, -0.68, 0.40)).normalized()
cam_obj.location = center + vdir * dist
cam_obj.rotation_euler = (center - cam_obj.location).to_track_quat("-Z", "Y").to_euler()
cam_data.clip_start = max(0.01, dist * 0.01)
cam_data.clip_end = dist * 20.0
sc.camera = cam_obj

if sc.world is None:
    sc.world = bpy.data.worlds.new("_Bake4K_World")
sc.world.use_nodes = True
bg = sc.world.node_tree.nodes.get("Background")
if bg is not None:
    bg.inputs["Color"].default_value = (0.16, 0.17, 0.19, 1.0)
    bg.inputs["Strength"].default_value = 1.0

sun_d = bpy.data.lights.new("_Bake4K_KeySun", "SUN")
sun_d.energy = 3.0
sun_o = bpy.data.objects.new("_Bake4K_KeySun", sun_d)
sun_o.rotation_euler = (mathutils.Vector((-0.6, 0.6, -0.8))).to_track_quat("-Z", "Y").to_euler()
sc.collection.objects.link(sun_o)

preview_res = min(res, 512) if device_used == "CPU" else min(res, 1024)
sc.render.resolution_x = preview_res
sc.render.resolution_y = preview_res
sc.render.resolution_percentage = 100
sc.render.film_transparent = False
sc.render.image_settings.file_format = "PNG"
sc.cycles.samples = min(samples, 16) if device_used == "CPU" else min(samples, 64)
lookdev_path = os.path.join(out_dir, "lookdev_agx.png")
sc.render.filepath = lookdev_path
bpy.ops.render.render(write_still=True)

report = {{
    "ok": True,
    "task_kind": "cycles_4k_bake",
    "device": device_used,
    "view_transform": view_transform,
    "res": res,
    "samples": samples,
    "include_grounding": include_grounding,
    "objects": [o.name for o in mesh_objs],
    "channels": sorted(channels_written.keys()),
    "grounding_ok": bool(grounding_info and grounding_info.get("ok")),
    "lookdev_preview": os.path.basename(lookdev_path),
}}
with open(os.path.join(out_dir, "bake4k_report.json"), "w", encoding="utf-8") as fh:
    json.dump(report, fh, indent=2)
print("BAKE4K_OK", json.dumps(report))
'''


def _run_offline_multiview_paint(
    cond_dir: str,
    painted_dir: str,
    prompt: str,
    style: str,
) -> list[str]:
    """Deterministic CPU-safe mock/offline pass-through painter for CI and Tier 0-1 CPU testing.

    Applies subtle style-calibrated albedo tinting to conditioning clay views while
    preserving exact silhouette alpha so downstream UV back-projection works end-to-end
    with zero torch/diffusers or GPU dependency.
    """
    os.makedirs(painted_dir, exist_ok=True)
    kit_blender = os.path.abspath(os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "blender"))
    if kit_blender not in sys.path and os.path.isdir(kit_blender):
        sys.path.insert(0, kit_blender)

    import numpy as np  # noqa: PLC0415

    try:
        import pbr_smart_materials as PSM  # type: ignore  # noqa: PLC0415
    except ImportError:
        PSM = None

    style_palettes: dict[str, tuple[float, float, float]] = {
        "factory_used": (0.42, 0.45, 0.49),
        "worn_olive": (0.34, 0.40, 0.28),
        "desert_tan": (0.64, 0.56, 0.42),
        "brushed_steel": (0.62, 0.65, 0.69),
        "oxide_red": (0.58, 0.26, 0.22),
    }
    base_tint = np.array(style_palettes.get(str(style).strip().lower(), (0.45, 0.48, 0.52)), dtype=np.float32)

    # Small deterministic hue nuance from prompt text so distinct prompts produce distinct outputs
    h_digest = hashlib.sha256(str(prompt or "default").encode("utf-8")).digest()
    nuance = np.array([(h_digest[0] - 128) / 1600.0, (h_digest[1] - 128) / 1600.0, (h_digest[2] - 128) / 1600.0], dtype=np.float32)
    tint = np.clip(base_tint + nuance, 0.12, 0.88)

    cameras_path = os.path.join(cond_dir, "cameras.json")
    view_sources: dict[str, str] = {}
    if os.path.isfile(cameras_path):
        with open(cameras_path, encoding="utf-8") as fh:
            cams = json.load(fh)
        for vname, vmeta in (cams.get("views") or {}).items():
            files = vmeta.get("files") or {}
            cand_names = [
                f"{vname}.png",
                files.get("clay", f"{vname}_clay.png"),
                files.get("normal", f"{vname}_normal.png"),
            ]
            for cname in cand_names:
                cpath = os.path.join(cond_dir, cname)
                if os.path.isfile(cpath):
                    view_sources[vname] = cpath
                    break
    else:
        for fn in sorted(os.listdir(cond_dir)):
            if fn.endswith("_clay.png"):
                view_sources[fn[: -len("_clay.png")]] = os.path.join(cond_dir, fn)
            elif fn.endswith(".png") and not any(fn.endswith(s) for s in ("_depth.png", "_normal.png", "_alpha.png")):
                view_sources[os.path.splitext(fn)[0]] = os.path.join(cond_dir, fn)

    painted_views: list[str] = []
    for vname, src_path in sorted(view_sources.items()):
        dst_path = os.path.join(painted_dir, f"{vname}.png")
        try:
            if PSM is not None:
                arr = PSM._read_image_array(src_path)
            else:
                from PIL import Image  # type: ignore  # noqa: PLC0415

                with Image.open(src_path) as im:
                    arr = np.asarray(im)
            if arr.ndim == 2:
                arr = np.stack([arr, arr, arr], axis=-1)
            f = arr.astype(np.float32)
            if np.issubdtype(arr.dtype, np.integer) or (f.size and float(np.nanmax(f)) > 1.001):
                f = f / 255.0
            rgb = np.clip(f[..., :3], 0.0, 1.0)
            luma = 0.299 * rgb[..., 0] + 0.587 * rgb[..., 1] + 0.114 * rgb[..., 2]
            # Preserve tonal shading while tinting toward target material palette
            shaded = np.clip(tint[None, None, :] * (0.55 + 0.90 * luma[..., None]), 0.04, 0.95)
            if f.shape[2] >= 4:
                out_rgba = np.concatenate([shaded, np.clip(f[..., 3:4], 0.0, 1.0)], axis=-1)
            else:
                out_rgba = shaded
            if PSM is not None:
                PSM._write_png_u8(dst_path, out_rgba)
            else:
                from PIL import Image  # type: ignore  # noqa: PLC0415

                Image.fromarray(np.clip(np.rint(out_rgba * 255.0), 0, 255).astype(np.uint8)).save(dst_path)
            painted_views.append(vname)
        except Exception:  # noqa: BLE001
            shutil.copy2(src_path, dst_path)
            painted_views.append(vname)

    return painted_views


def _build_multiview_project_blender_script(kit_blender_dir: str, kit_core_dir: str) -> str:
    """Return a Blender 5.2 runner script invoking ``multiview_pbr_project.project_multiview_to_pbr``."""
    return f'''"""Auto-generated Parallax multiview_pbr_project Blender runner (MIT)."""
import json
import os
import sys

for _p in ({kit_blender_dir!r}, {kit_core_dir!r}):
    if _p and os.path.isdir(_p) and _p not in sys.path:
        sys.path.insert(0, _p)

import bpy
import multiview_pbr_project as MVP

argv = sys.argv[sys.argv.index("--") + 1:]
cfg_path = argv[0]
out_dir = argv[1]
with open(cfg_path, encoding="utf-8") as fh:
    cfg = json.load(fh)

sc = bpy.context.scene
mesh_objs = [o for o in sc.objects if o.type == "MESH" and not o.hide_render and len(o.data.polygons) > 0]
if not mesh_objs:
    raise RuntimeError("multiview_pbr_project: no non-empty mesh objects found in .blend scene")

cameras_path = cfg["cameras_json"]
painted_dir = cfg["painted_dir"]
view_images = {{}}
for vname in cfg.get("views", []):
    cand = os.path.join(painted_dir, f"{{vname}}.png")
    if os.path.isfile(cand):
        view_images[vname] = cand

# Project onto primary hero mesh (largest polygon count)
hero = max(mesh_objs, key=lambda o: len(o.data.polygons))
res = MVP.project_multiview_to_pbr(
    hero,
    view_images_map=view_images,
    cameras_meta=cameras_path,
    out_dir=out_dir,
    tex_res=int(cfg.get("res", 512)),
    preset=str(cfg.get("preset", "anodized_gunmetal")),
    blend_smart_pbr=float(cfg.get("blend_smart_pbr", 0.35)),
    engine=str(cfg.get("engine", "all")),
)
summary = {{k: v for k, v in res.items() if k != "maps"}}
print("MULTIVIEW_PBR_OK", json.dumps(summary))
'''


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

    if task_kind == "cycles_4k_bake":
        scene_rec = inputs.get("scene")
        if not scene_rec:
            raise RuntimeError("cycles_4k_bake requires a 'scene' (.blend) input in the job bundle")
        scene_path = os.path.join(work_dir, *scene_rec["arcname"].split("/"))
        blender_bin = _find_blender_bin(params.get("blender_bin"))
        kit_dir = os.path.abspath(os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))
        kit_blender = os.path.join(kit_dir, "blender")
        kit_core = os.path.join(kit_dir, "core")

        if blender_bin and not params.get("mock_mode"):
            runner_path = os.path.join(work_dir, "_bake4k_runner.py")
            cfg_path = os.path.join(work_dir, "_bake4k_cfg.json")
            with open(runner_path, "w", encoding="utf-8") as fh:
                fh.write(_build_bake4k_blender_script(kit_blender, kit_core))
            with open(cfg_path, "w", encoding="utf-8") as fh:
                json.dump(
                    {
                        "res": int(params.get("res", 2048)),
                        "samples": int(params.get("samples", 64)),
                        "include_grounding": bool(params.get("include_grounding", True)),
                        "preset": str(params.get("preset", "anodized_gunmetal")),
                        "gpu_available": bool(gpu_info.get("gpu_available", False)),
                    },
                    fh,
                    indent=2,
                )
            cmd = [
                blender_bin,
                "--background",
                "--factory-startup",
                scene_path,
                "--python",
                runner_path,
                "--",
                cfg_path,
                out_dir,
            ]
            proc = subprocess.run(cmd, capture_output=True, text=True, check=False)
            log_path = os.path.join(out_dir, "cycles_4k_bake.log")
            with open(log_path, "w", encoding="utf-8") as fh:
                fh.write(proc.stdout + "\n" + proc.stderr)
            if proc.returncode != 0:
                raise RuntimeError(f"cycles_4k_bake failed (rc={proc.returncode}): {proc.stderr[-600:]}")
            return _collect_output_files(out_dir)

        # Clean fallback report if Blender is absent or mock_mode requested
        report_path = os.path.join(out_dir, "bake4k_report.json")
        with open(report_path, "w", encoding="utf-8") as fh:
            json.dump(
                {
                    "ok": True,
                    "task_kind": "cycles_4k_bake",
                    "mode": "mock_no_blender" if not blender_bin else "mock_mode",
                    "device": "GPU" if gpu_info.get("gpu_available") else "CPU",
                    "res": int(params.get("res", 2048)),
                    "samples": int(params.get("samples", 64)),
                    "include_grounding": bool(params.get("include_grounding", True)),
                    "gpu_info": gpu_info,
                },
                fh,
                indent=2,
            )
        return {"bake4k_report": report_path}

    if task_kind == "multiview_pbr_project":
        cond_dir = os.path.join(work_dir, "conditioning")
        painted_dir = os.path.join(work_dir, "painted_views")
        os.makedirs(cond_dir, exist_ok=True)
        os.makedirs(painted_dir, exist_ok=True)

        cond_map = params.get("conditioning_map") or {}
        for key, rec in sorted(inputs.items()):
            if key == "scene" or key == "runner_script":
                continue
            src = os.path.join(work_dir, *rec["arcname"].split("/"))
            orig_name = cond_map.get(key) or os.path.basename(rec["arcname"])
            orig_name = os.path.basename(_validate_relpath(orig_name))
            shutil.copy2(src, os.path.join(cond_dir, orig_name))

        prompt = str(params.get("prompt", ""))
        style = str(params.get("style", "factory_used"))
        res = max(64, int(params.get("res", 1024)))
        preset = str(params.get("preset", "anodized_gunmetal"))
        blend_smart_pbr = float(params.get("blend_smart_pbr", 0.35))
        engine = str(params.get("engine", "all"))

        diff_info = _probe_diffusion_stack()
        paint_mode = "offline_passthrough"

        # Optional custom GPU diffusion runner_script if supplied
        entry_rec = inputs.get("runner_script")
        if entry_rec and not params.get("mock_paint", False):
            script_path = os.path.join(work_dir, *entry_rec["arcname"].split("/"))
            proc = subprocess.run(
                [sys.executable, script_path, cond_dir, painted_dir],
                capture_output=True,
                text=True,
                check=False,
            )
            log_path = os.path.join(out_dir, "multiview_paint_runner.log")
            with open(log_path, "w", encoding="utf-8") as fh:
                fh.write(proc.stdout + "\n" + proc.stderr)
            if proc.returncode != 0:
                raise RuntimeError(f"multiview_pbr_project runner_script failed (rc={proc.returncode})")
            painted_views = [
                os.path.splitext(fn)[0] for fn in sorted(os.listdir(painted_dir)) if fn.endswith(".png")
            ]
            paint_mode = "custom_runner"
        else:
            # Zero-crash offline pass-through mode when torch/diffusers/GPU absent or mock_paint enabled
            painted_views = _run_offline_multiview_paint(cond_dir, painted_dir, prompt=prompt, style=style)

        # Copy painted views into out_dir for caller inspection
        for vname in painted_views:
            src_v = os.path.join(painted_dir, f"{vname}.png")
            if os.path.isfile(src_v):
                shutil.copy2(src_v, os.path.join(out_dir, f"painted_{vname}.png"))

        # Run Blender UV back-projection + PBR harmonization if scene + cameras.json + Blender are available
        blender_projected = False
        scene_rec = inputs.get("scene")
        cameras_json = os.path.join(cond_dir, "cameras.json")
        blender_bin = _find_blender_bin(params.get("blender_bin"))
        kit_dir = os.path.abspath(os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))
        kit_blender = os.path.join(kit_dir, "blender")
        kit_core = os.path.join(kit_dir, "core")

        if scene_rec and os.path.isfile(cameras_json) and blender_bin and os.path.isdir(kit_blender) and painted_views:
            scene_path = os.path.join(work_dir, *scene_rec["arcname"].split("/"))
            proj_runner = os.path.join(work_dir, "_multiview_proj_runner.py")
            proj_cfg = os.path.join(work_dir, "_multiview_proj_cfg.json")
            pbr_out = os.path.join(out_dir, "pbr")
            os.makedirs(pbr_out, exist_ok=True)
            with open(proj_runner, "w", encoding="utf-8") as fh:
                fh.write(_build_multiview_project_blender_script(kit_blender, kit_core))
            with open(proj_cfg, "w", encoding="utf-8") as fh:
                json.dump(
                    {
                        "cameras_json": cameras_json,
                        "painted_dir": painted_dir,
                        "views": painted_views,
                        "res": res,
                        "preset": preset,
                        "blend_smart_pbr": blend_smart_pbr,
                        "engine": engine,
                    },
                    fh,
                    indent=2,
                )
            cmd = [
                blender_bin,
                "--background",
                "--factory-startup",
                scene_path,
                "--python",
                proj_runner,
                "--",
                proj_cfg,
                pbr_out,
            ]
            proc = subprocess.run(cmd, capture_output=True, text=True, check=False)
            log_path = os.path.join(out_dir, "multiview_project.log")
            with open(log_path, "w", encoding="utf-8") as fh:
                fh.write(proc.stdout + "\n" + proc.stderr)
            if proc.returncode != 0:
                raise RuntimeError(f"multiview_pbr_project Blender projection failed (rc={proc.returncode}): {proc.stderr[-600:]}")
            blender_projected = True

        report_path = os.path.join(out_dir, "multiview_pbr_report.json")
        with open(report_path, "w", encoding="utf-8") as fh:
            json.dump(
                {
                    "ok": True,
                    "task_kind": "multiview_pbr_project",
                    "paint_mode": paint_mode,
                    "prompt": prompt,
                    "style": style,
                    "res": res,
                    "preset": preset,
                    "views_painted": painted_views,
                    "blender_projected": blender_projected,
                    "diffusion_stack": diff_info,
                    "gpu_info": gpu_info,
                },
                fh,
                indent=2,
            )
        return _collect_output_files(out_dir)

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

    if task_kind == "colab_mesh_gen":
        prompt = str(params.get("prompt", "")).strip()
        backend = str(params.get("backend", "auto")).strip().lower()
        target_tris = max(64, int(params.get("target_tris", 8000)))
        seed = int(params.get("seed", 42))
        retopo_mode = str(params.get("retopo_mode", "auto"))
        preset = str(params.get("preset", "anodized_gunmetal"))
        force_fallback = bool(params.get("force_fallback", False))

        backend_probe = _probe_mesh_gen_backends()
        has_gpu = bool(gpu_info.get("gpu_available")) and bool(backend_probe.get("torch_cuda"))

        # Optional custom GPU generator runner_script if bundled
        entry_rec = inputs.get("runner_script")
        if entry_rec and not force_fallback:
            script_path = os.path.join(work_dir, *entry_rec["arcname"].split("/"))
            proc = subprocess.run(
                [sys.executable, script_path, work_dir, out_dir],
                capture_output=True,
                text=True,
                check=False,
            )
            log_path = os.path.join(out_dir, "colab_mesh_gen.log")
            with open(log_path, "w", encoding="utf-8") as fh:
                fh.write(proc.stdout + "\n" + proc.stderr)
            if proc.returncode != 0:
                raise RuntimeError(f"colab_mesh_gen runner_script failed (rc={proc.returncode})")
            report_path = os.path.join(out_dir, "mesh_gen_report.json")
            if not os.path.isfile(report_path):
                with open(report_path, "w", encoding="utf-8") as fh:
                    json.dump(
                        {
                            "ok": True,
                            "task_kind": "colab_mesh_gen",
                            "mode": "custom_runner",
                            "requested_backend": backend,
                            "resolved_backend": "custom_runner",
                            "prompt": prompt,
                            "seed": seed,
                            "target_tris": target_tris,
                            "retopo_mode": retopo_mode,
                            "preset": preset,
                            "has_ref_image": "ref_image" in inputs,
                            "gpu_info": gpu_info,
                            "backends_probed": backend_probe,
                        },
                        fh,
                        indent=2,
                    )
            return _collect_output_files(out_dir)

        # Resolve open-weight GPU generator backend if GPU & package are installed
        resolved_backend: str | None = None
        if has_gpu and not force_fallback:
            if backend == "auto":
                avail = backend_probe.get("available_backends") or []
                resolved_backend = avail[0] if avail else None
            elif backend_probe.get(backend):
                resolved_backend = backend

        # Offline CPU-only or missing GPU weights -> deterministic procedural stub mesh fallback
        stub = _build_procedural_stub_mesh(prompt=prompt, seed=seed, target_tris=target_tris, out_dir=out_dir)
        mode = "offline_cpu_fallback" if (not resolved_backend or force_fallback) else "gpu_stub_fallback"
        report_path = os.path.join(out_dir, "mesh_gen_report.json")
        with open(report_path, "w", encoding="utf-8") as fh:
            json.dump(
                {
                    "ok": True,
                    "task_kind": "colab_mesh_gen",
                    "mode": mode,
                    "requested_backend": backend,
                    "resolved_backend": resolved_backend or "offline_procedural_stub",
                    "prompt": prompt,
                    "seed": seed,
                    "target_tris": target_tris,
                    "retopo_mode": retopo_mode,
                    "preset": preset,
                    "has_ref_image": "ref_image" in inputs,
                    "vertex_count": stub["vertex_count"],
                    "triangle_count": stub["triangle_count"],
                    "glb_bytes": stub["glb_bytes"],
                    "gpu_info": gpu_info,
                    "backends_probed": backend_probe,
                },
                fh,
                indent=2,
            )
        return _collect_output_files(out_dir)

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
