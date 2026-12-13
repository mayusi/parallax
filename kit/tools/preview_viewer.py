"""preview_viewer.py — Zero-dependency interactive local HTML/Three.js 3D turntable viewer (Branch B).

Usage:
    python kit/tools/preview_viewer.py <asset.glb|.gltf|.obj|.blend> [--out preview.html] [--no-open]
    lune run kit preview <asset.glb|.gltf|.obj|.blend> [--out preview.html] [--no-open]

Features:
  - Accepts ``.glb``, ``.gltf``, ``.obj``, or ``.blend`` (exports ``.blend`` to a clean
    temporary ``.glb`` via headless Blender 5.2+ CPU).
  - Embeds the binary ``.glb`` as a base64 payload inside a single self-contained dark-studio
    ``preview.html`` (zero local server required, zero CORS issues on ``file://``, zero personal
    filesystem paths leaked into the output HTML).
  - Interactive Three.js turntable UI: Drag-to-Orbit, Auto-Spin, Wireframe Toggle, procedural
    Matcap Clay Toggle, procedural UV Checker Toggle, Studio Lighting Azimuth Slider (0-360 deg),
    Tri & Mesh HUD, and one-click offline ``.glb`` download.
  - Graceful offline canvas fallback when external CDN is unavailable.
"""

from __future__ import annotations

import argparse
import base64
import html
import json
import math
import os
import re
import shutil
import struct
import subprocess
import sys
import tempfile
import webbrowser
from typing import Any

HERE = os.path.dirname(os.path.abspath(__file__))
REPO = os.path.abspath(os.path.join(HERE, "..", ".."))
KIT_DIR = os.path.join(REPO, "kit")
if KIT_DIR not in sys.path and os.path.isdir(KIT_DIR):
    sys.path.insert(0, KIT_DIR)

SUPPORTED_EXTENSIONS: tuple[str, ...] = (".glb", ".gltf", ".obj", ".blend")
_GLB_MAGIC = b"glTF"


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


def _find_blender_exe(explicit: str | None = None) -> str | None:
    if explicit and os.path.isfile(explicit):
        return os.path.abspath(explicit)
    for var in ("KIT_BLENDER", "BLENDER"):
        val = os.environ.get(var, "")
        if val and os.path.isfile(val):
            return os.path.abspath(val)
    try:
        from blender_path import find_blender  # noqa: PLC0415

        found = find_blender()
        if found and os.path.isfile(found):
            return os.path.abspath(found)
    except Exception:  # noqa: BLE001
        pass
    return shutil.which("blender")


def _sanitize_display_name(raw_name: str) -> str:
    """Return a clean basename free of host directories, drive letters, or usernames."""
    base = os.path.basename(str(raw_name or "asset.glb").replace("\\", "/")).strip()
    base = re.sub(r"^[A-Za-z]:", "", base).strip("/\\")
    return base or "asset.glb"


def _pad4(data: bytes, pad: bytes = b"\x00") -> bytes:
    rem = len(data) % 4
    return data if rem == 0 else data + pad * (4 - rem)


def _pack_glb_from_arrays(
    positions: list[tuple[float, float, float]],
    normals: list[tuple[float, float, float]],
    uvs: list[tuple[float, float]],
    triangles: list[tuple[int, int, int]],
    *,
    mesh_name: str = "Asset",
) -> bytes:
    """Pack pure-Python triangle mesh arrays into a spec-compliant binary glTF 2.0 (.glb)."""
    pos_bytes = b"".join(struct.pack("<fff", x, y, z) for x, y, z in positions)
    nrm_bytes = b"".join(struct.pack("<fff", nx, ny, nz) for nx, ny, nz in normals)
    uv_bytes = b"".join(struct.pack("<ff", u, v) for u, v in uvs)
    idx_bytes = b"".join(struct.pack("<III", a, b, c) for a, b, c in triangles)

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

    doc = {
        "asset": {"version": "2.0", "generator": "Parallax-v7-PreviewViewer"},
        "scene": 0,
        "scenes": [{"name": "Scene", "nodes": [0]}],
        "nodes": [{"name": mesh_name, "mesh": 0}],
        "materials": [
            {
                "name": f"{mesh_name}_DefaultMat",
                "pbrMetallicRoughness": {
                    "baseColorFactor": [0.68, 0.71, 0.76, 1.0],
                    "metallicFactor": 0.15,
                    "roughnessFactor": 0.50,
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
            {"bufferView": 1, "componentType": 5126, "count": len(normals), "type": "VEC3"},
            {"bufferView": 2, "componentType": 5126, "count": len(uvs), "type": "VEC2"},
            {"bufferView": 3, "componentType": 5125, "count": len(triangles) * 3, "type": "SCALAR"},
        ],
    }

    json_bytes = _pad4(json.dumps(doc, separators=(",", ":")).encode("utf-8"), b" ")
    total_len = 12 + 8 + len(json_bytes) + 8 + len(bin_chunk)
    return (
        struct.pack("<4sII", _GLB_MAGIC, 2, total_len)
        + struct.pack("<II", len(json_bytes), 0x4E4F534A)
        + json_bytes
        + struct.pack("<II", len(bin_chunk), 0x004E4942)
        + bin_chunk
    )


def obj_to_glb_bytes(obj_path: str) -> bytes:
    """Convert a Wavefront ``.obj`` mesh into binary glTF 2.0 (``.glb``) bytes using Python stdlib."""
    raw_v: list[tuple[float, float, float]] = []
    raw_vt: list[tuple[float, float]] = []
    raw_vn: list[tuple[float, float, float]] = []
    faces: list[list[tuple[int, int | None, int | None]]] = []

    def _resolve_idx(val: str, count: int) -> int | None:
        if not val:
            return None
        idx = int(val)
        return (idx - 1) if idx > 0 else (count + idx)

    with open(obj_path, encoding="utf-8", errors="replace") as fh:
        for line in fh:
            s = line.strip()
            if not s or s.startswith("#"):
                continue
            parts = s.split()
            tag = parts[0]
            if tag == "v" and len(parts) >= 4:
                raw_v.append((float(parts[1]), float(parts[2]), float(parts[3])))
            elif tag == "vt" and len(parts) >= 3:
                raw_vt.append((float(parts[1]), float(parts[2])))
            elif tag == "vn" and len(parts) >= 4:
                raw_vn.append((float(parts[1]), float(parts[2]), float(parts[3])))
            elif tag == "f" and len(parts) >= 4:
                loop: list[tuple[int, int | None, int | None]] = []
                for tok in parts[1:]:
                    segs = tok.split("/")
                    vi = _resolve_idx(segs[0], len(raw_v))
                    if vi is None or vi < 0 or vi >= len(raw_v):
                        continue
                    vti = _resolve_idx(segs[1], len(raw_vt)) if len(segs) > 1 else None
                    vni = _resolve_idx(segs[2], len(raw_vn)) if len(segs) > 2 else None
                    loop.append((vi, vti, vni))
                if len(loop) >= 3:
                    faces.append(loop)

    if not raw_v or not faces:
        raise ValueError(f"OBJ contains no geometry: {os.path.basename(obj_path)}")

    positions: list[tuple[float, float, float]] = []
    normals: list[tuple[float, float, float]] = []
    uvs: list[tuple[float, float]] = []
    triangles: list[tuple[int, int, int]] = []
    vert_cache: dict[tuple[int, int | None, int | None], int] = {}

    def _face_normal(p0: tuple[float, float, float], p1: tuple[float, float, float], p2: tuple[float, float, float]) -> tuple[float, float, float]:
        e1 = (p1[0] - p0[0], p1[1] - p0[1], p1[2] - p0[2])
        e2 = (p2[0] - p0[0], p2[1] - p0[1], p2[2] - p0[2])
        nx = e1[1] * e2[2] - e1[2] * e2[1]
        ny = e1[2] * e2[0] - e1[0] * e2[2]
        nz = e1[0] * e2[1] - e1[1] * e2[0]
        ln = math.sqrt(nx * nx + ny * ny + nz * nz) or 1.0
        return (nx / ln, ny / ln, nz / ln)

    for loop in faces:
        p0 = raw_v[loop[0][0]]
        p1 = raw_v[loop[1][0]]
        p2 = raw_v[loop[2][0]]
        fn = _face_normal(p0, p1, p2)
        tri_verts: list[int] = []
        for vi, vti, vni in loop:
            use_nrm = raw_vn[vni] if (vni is not None and 0 <= vni < len(raw_vn)) else fn
            use_uv = raw_vt[vti] if (vti is not None and 0 <= vti < len(raw_vt)) else (0.0, 0.0)
            key = (vi, vti, vni) if vni is not None else (vi, vti, -len(positions) - 1)
            if key in vert_cache:
                tri_verts.append(vert_cache[key])
            else:
                idx = len(positions)
                positions.append(raw_v[vi])
                normals.append(use_nrm)
                uvs.append(use_uv)
                vert_cache[key] = idx
                tri_verts.append(idx)
        for i in range(1, len(tri_verts) - 1):
            triangles.append((tri_verts[0], tri_verts[i], tri_verts[i + 1]))

    stem = os.path.splitext(_sanitize_display_name(obj_path))[0] or "ObjAsset"
    return _pack_glb_from_arrays(positions, normals, uvs, triangles, mesh_name=stem)


def gltf_to_glb_bytes(gltf_path: str) -> bytes:
    """Pack a standalone ``.gltf`` (embedded or sibling ``.bin`` buffer) into binary ``.glb`` bytes."""
    gltf_dir = os.path.dirname(os.path.abspath(gltf_path))
    with open(gltf_path, encoding="utf-8") as fh:
        doc = json.load(fh)

    buffers = doc.get("buffers") or []
    bin_parts: list[bytes] = []
    if len(buffers) == 1:
        uri = str(buffers[0].get("uri") or "")
        if uri.startswith("data:"):
            _, b64_part = uri.split(",", 1)
            raw_bin = base64.b64decode(b64_part)
        elif uri:
            bin_path = os.path.realpath(os.path.join(gltf_dir, uri))
            if os.path.commonpath([os.path.realpath(gltf_dir), bin_path]) != os.path.realpath(gltf_dir):
                raise ValueError(f"Unsafe external buffer path in glTF: {uri!r}")
            with open(bin_path, "rb") as bfh:
                raw_bin = bfh.read()
        else:
            raw_bin = b""
        buffers[0] = {"byteLength": len(raw_bin)}
        bin_parts.append(raw_bin)
    elif len(buffers) > 1:
        raise ValueError("Multi-buffer .gltf requires Blender conversion to single-buffer .glb")

    bin_chunk = _pad4(b"".join(bin_parts), b"\x00")
    json_bytes = _pad4(json.dumps(doc, separators=(",", ":")).encode("utf-8"), b" ")
    total_len = 12 + 8 + len(json_bytes) + (8 + len(bin_chunk) if bin_chunk else 0)
    out = struct.pack("<4sII", _GLB_MAGIC, 2, total_len)
    out += struct.pack("<II", len(json_bytes), 0x4E4F534A) + json_bytes
    if bin_chunk:
        out += struct.pack("<II", len(bin_chunk), 0x004E4942) + bin_chunk
    return out


def export_blend_to_glb(blend_path: str, out_glb: str, blender_bin: str | None = None) -> str:
    """Export a ``.blend`` scene to a clean temporary ``.glb`` using headless Blender 5.2+."""
    blend_abs = os.path.abspath(blend_path)
    if not os.path.isfile(blend_abs):
        raise FileNotFoundError(f"Blend file not found: {blend_path}")
    blender_exe = _find_blender_exe(blender_bin)
    if not blender_exe or not os.path.isfile(blender_exe):
        raise RuntimeError("Blender 5.2+ executable not found; set KIT_BLENDER or pass --blender")

    out_abs = os.path.abspath(out_glb)
    os.makedirs(os.path.dirname(out_abs), exist_ok=True)
    export_script = f'''import os, sys, bpy
mesh_objs = [o for o in bpy.context.scene.objects if o.type == "MESH" and not o.hide_render and len(o.data.polygons) > 0]
if not mesh_objs:
    mesh_objs = [o for o in bpy.context.scene.objects if o.type == "MESH" and len(o.data.polygons) > 0]
if not mesh_objs:
    raise RuntimeError("No non-empty mesh objects found in .blend scene")
bpy.ops.object.select_all(action="DESELECT")
for o in mesh_objs:
    o.hide_set(False)
    o.hide_viewport = False
    o.select_set(True)
bpy.context.view_layer.objects.active = mesh_objs[0]
bpy.ops.export_scene.gltf(
    filepath={out_abs!r},
    export_format="GLB",
    use_selection=True,
    export_apply=True,
    export_materials="EXPORT",
    export_yup=True,
)
'''
    with tempfile.TemporaryDirectory(prefix="parallax_preview_blend_") as tmp:
        sp = os.path.join(tmp, "export_glb.py")
        with open(sp, "w", encoding="utf-8") as fh:
            fh.write(export_script)
        proc = subprocess.run(
            [blender_exe, "--background", "--factory-startup", blend_abs, "--python", sp],
            capture_output=True,
            text=True,
            check=False,
        )
        if proc.returncode != 0 or not os.path.isfile(out_abs):
            raise RuntimeError(f"Blender .blend -> .glb export failed (rc={proc.returncode}): {proc.stderr[-500:]}")
    return out_abs


def load_asset_as_glb_bytes(input_path: str, *, blender_bin: str | None = None) -> tuple[bytes, str]:
    """Load ``.glb``, ``.gltf``, ``.obj``, or ``.blend`` and return ``(glb_bytes, source_format)``."""
    abs_path = os.path.abspath(input_path)
    if not os.path.isfile(abs_path):
        raise FileNotFoundError(f"3D asset not found: {input_path}")

    ext = os.path.splitext(abs_path)[1].lower()
    if ext not in SUPPORTED_EXTENSIONS:
        supported = ", ".join(SUPPORTED_EXTENSIONS)
        raise ValueError(f"Unsupported asset format {ext!r}; expected one of: {supported}")

    if ext == ".glb":
        with open(abs_path, "rb") as fh:
            data = fh.read()
        if len(data) < 12 or data[:4] != _GLB_MAGIC:
            raise ValueError(f"Invalid GLB header in {os.path.basename(abs_path)}")
        return data, "glb"

    if ext == ".blend":
        with tempfile.TemporaryDirectory(prefix="parallax_preview_glb_") as tmp:
            tmp_glb = os.path.join(tmp, "exported.glb")
            export_blend_to_glb(abs_path, tmp_glb, blender_bin=blender_bin)
            with open(tmp_glb, "rb") as fh:
                return fh.read(), "blend"

    if ext == ".obj":
        return obj_to_glb_bytes(abs_path), "obj"

    # .gltf
    try:
        return gltf_to_glb_bytes(abs_path), "gltf"
    except Exception:  # noqa: BLE001
        blender_exe = _find_blender_exe(blender_bin)
        if not blender_exe:
            raise
        with tempfile.TemporaryDirectory(prefix="parallax_preview_gltf_") as tmp:
            tmp_glb = os.path.join(tmp, "packed.glb")
            sp = os.path.join(tmp, "repack_gltf.py")
            with open(sp, "w", encoding="utf-8") as fh:
                fh.write(
                    "import bpy\n"
                    "bpy.ops.wm.read_factory_settings(use_empty=True)\n"
                    f"bpy.ops.import_scene.gltf(filepath={abs_path!r})\n"
                    f"bpy.ops.export_scene.gltf(filepath={tmp_glb!r}, export_format='GLB', export_materials='EXPORT')\n"
                )
            proc = subprocess.run(
                [blender_exe, "--background", "--factory-startup", "--python", sp],
                capture_output=True,
                text=True,
                check=False,
            )
            if proc.returncode != 0 or not os.path.isfile(tmp_glb):
                raise RuntimeError(f"Blender .gltf -> .glb repack failed: {proc.stderr[-400:]}")
            with open(tmp_glb, "rb") as fh:
                return fh.read(), "gltf"


def inspect_glb_stats(glb_bytes: bytes) -> dict[str, Any]:
    """Parse binary glTF 2.0 header + JSON chunk to extract mesh/tri/vertex/bounds stats."""
    if len(glb_bytes) < 20 or glb_bytes[:4] != _GLB_MAGIC:
        raise ValueError("Invalid GLB payload: missing glTF header")

    _magic, version, _total_len = struct.unpack_from("<4sII", glb_bytes, 0)
    json_len, chunk_type = struct.unpack_from("<II", glb_bytes, 12)
    if chunk_type != 0x4E4F534A:
        raise ValueError("Invalid GLB payload: first chunk is not JSON")

    doc = json.loads(glb_bytes[20 : 20 + json_len].decode("utf-8"))
    accessors = doc.get("accessors") or []
    meshes = doc.get("meshes") or []
    nodes = doc.get("nodes") or []
    materials = doc.get("materials") or []

    total_verts = 0
    total_tris = 0
    bmin = [float("inf"), float("inf"), float("inf")]
    bmax = [float("-inf"), float("-inf"), float("-inf")]

    for mesh in meshes:
        for prim in mesh.get("primitives") or []:
            attrs = prim.get("attributes") or {}
            pos_idx = attrs.get("POSITION")
            v_count = 0
            if isinstance(pos_idx, int) and 0 <= pos_idx < len(accessors):
                acc = accessors[pos_idx]
                v_count = int(acc.get("count", 0))
                total_verts += v_count
                amin = acc.get("min")
                amax = acc.get("max")
                if isinstance(amin, list) and len(amin) == 3 and isinstance(amax, list) and len(amax) == 3:
                    for i in range(3):
                        bmin[i] = min(bmin[i], float(amin[i]))
                        bmax[i] = max(bmax[i], float(amax[i]))

            mode = int(prim.get("mode", 4))  # 4 = TRIANGLES
            idx_acc = prim.get("indices")
            if isinstance(idx_acc, int) and 0 <= idx_acc < len(accessors):
                icount = int(accessors[idx_acc].get("count", 0))
            else:
                icount = v_count

            if mode == 4:
                total_tris += icount // 3
            elif mode in (5, 6) and icount >= 3:
                total_tris += icount - 2

    if math.isfinite(bmin[0]) and math.isfinite(bmax[0]):
        size = [round(bmax[i] - bmin[i], 4) for i in range(3)]
        bounds = {"min": [round(v, 4) for v in bmin], "max": [round(v, 4) for v in bmax], "size": size}
    else:
        bounds = {"min": [0.0, 0.0, 0.0], "max": [0.0, 0.0, 0.0], "size": [0.0, 0.0, 0.0]}

    return {
        "gltf_version": int(version),
        "meshes": len(meshes),
        "nodes": len(nodes),
        "materials": len(materials),
        "vertices": int(total_verts),
        "triangles": int(total_tris),
        "bounds": bounds,
        "bytes": len(glb_bytes),
    }


def render_preview_html(
    glb_bytes: bytes,
    asset_name: str,
    *,
    title: str | None = None,
) -> str:
    """Render a sleek, dark-studio, self-contained HTML/Three.js turntable viewer with embedded base64 GLB."""
    safe_name = _sanitize_display_name(asset_name)
    display_title = _sanitize_display_name(title) if title else safe_name
    stats = inspect_glb_stats(glb_bytes)
    b64_glb = base64.b64encode(glb_bytes).decode("ascii")
    stats_json = json.dumps(stats, separators=(",", ":"))
    safe_name_js = json.dumps(safe_name)
    title_html = html.escape(display_title, quote=True)
    name_html = html.escape(safe_name, quote=True)
    size_kb = f"{len(glb_bytes) / 1024.0:.1f} KB"
    dims = stats["bounds"]["size"]
    dims_str = f"{dims[0]:.2f} x {dims[1]:.2f} x {dims[2]:.2f} m"

    return f'''<!DOCTYPE html>
<html lang="en">
<head>
  <meta charset="utf-8" />
  <meta name="viewport" content="width=device-width, initial-scale=1.0" />
  <title>Parallax 3D Preview — {title_html}</title>
  <style>
    :root {{
      --bg: #0b0e14;
      --bg-radial: #161d2b;
      --panel: rgba(15, 20, 30, 0.82);
      --border: rgba(148, 163, 184, 0.18);
      --text: #e2e8f0;
      --muted: #94a3b8;
      --accent: #38bdf8;
      --accent-soft: rgba(56, 189, 248, 0.16);
      --warn: #f59e0b;
    }}
    * {{ box-sizing: border-box; }}
    html, body {{
      margin: 0;
      padding: 0;
      width: 100%;
      height: 100%;
      overflow: hidden;
      background: radial-gradient(circle at 50% 42%, var(--bg-radial) 0%, var(--bg) 72%);
      color: var(--text);
      font-family: ui-sans-serif, -apple-system, BlinkMacSystemFont, "Segoe UI", Roboto, sans-serif;
      user-select: none;
    }}
    #viewport {{
      position: fixed;
      inset: 0;
      width: 100vw;
      height: 100vh;
    }}
    #offline-canvas {{
      position: fixed;
      inset: 0;
      width: 100vw;
      height: 100vh;
      display: none;
    }}
    .hud-card {{
      position: fixed;
      background: var(--panel);
      border: 1px solid var(--border);
      border-radius: 12px;
      backdrop-filter: blur(12px);
      -webkit-backdrop-filter: blur(12px);
      box-shadow: 0 12px 32px rgba(0, 0, 0, 0.45);
      z-index: 10;
    }}
    #hud-stats {{
      top: 16px;
      left: 16px;
      padding: 14px 16px;
      min-width: 248px;
    }}
    .brand {{
      display: flex;
      align-items: center;
      gap: 8px;
      font-size: 11px;
      letter-spacing: 0.12em;
      text-transform: uppercase;
      color: var(--accent);
      font-weight: 700;
      margin-bottom: 6px;
    }}
    .asset-title {{
      font-size: 15px;
      font-weight: 600;
      color: #f8fafc;
      margin-bottom: 10px;
      word-break: break-word;
    }}
    .stat-grid {{
      display: grid;
      grid-template-columns: auto 1fr;
      gap: 4px 14px;
      font-size: 12px;
      font-family: ui-monospace, SFMono-Regular, Menlo, Consolas, monospace;
    }}
    .stat-k {{ color: var(--muted); }}
    .stat-v {{ color: #f1f5f9; text-align: right; }}
    #status-pill {{
      top: 16px;
      right: 16px;
      padding: 8px 12px;
      font-size: 12px;
      display: flex;
      align-items: center;
      gap: 8px;
      color: var(--muted);
    }}
    .dot {{
      width: 8px;
      height: 8px;
      border-radius: 999px;
      background: #22c55e;
      box-shadow: 0 0 8px rgba(34, 197, 94, 0.7);
    }}
    .dot.offline {{
      background: var(--warn);
      box-shadow: 0 0 8px rgba(245, 158, 11, 0.7);
    }}
    #controls {{
      bottom: 18px;
      left: 50%;
      transform: translateX(-50%);
      padding: 10px 14px;
      display: flex;
      flex-wrap: wrap;
      align-items: center;
      justify-content: center;
      gap: 8px;
      max-width: calc(100vw - 32px);
    }}
    button.ctrl-btn {{
      appearance: none;
      border: 1px solid var(--border);
      background: rgba(30, 41, 59, 0.72);
      color: var(--text);
      border-radius: 8px;
      padding: 7px 11px;
      font-size: 12px;
      font-weight: 600;
      cursor: pointer;
      transition: all 0.14s ease;
      white-space: nowrap;
    }}
    button.ctrl-btn:hover {{
      border-color: var(--accent);
      background: rgba(56, 189, 248, 0.14);
    }}
    button.ctrl-btn.active {{
      border-color: var(--accent);
      background: var(--accent-soft);
      color: #e0f2fe;
      box-shadow: inset 0 0 0 1px rgba(56, 189, 248, 0.35);
    }}
    .slider-wrap {{
      display: flex;
      align-items: center;
      gap: 8px;
      padding: 4px 10px;
      border-left: 1px solid var(--border);
      font-size: 12px;
      color: var(--muted);
    }}
    .slider-wrap input[type="range"] {{
      width: 116px;
      accent-color: var(--accent);
      cursor: pointer;
    }}
    #azimuth-readout {{
      min-width: 34px;
      text-align: right;
      font-family: ui-monospace, SFMono-Regular, Menlo, Consolas, monospace;
      color: var(--text);
    }}
    #offline-banner {{
      position: fixed;
      top: 50%;
      left: 50%;
      transform: translate(-50%, -50%);
      max-width: 520px;
      width: calc(100vw - 40px);
      padding: 20px 22px;
      display: none;
      text-align: left;
      z-index: 20;
    }}
    #offline-banner h2 {{
      margin: 0 0 8px 0;
      font-size: 16px;
      color: var(--warn);
    }}
    #offline-banner p {{
      margin: 6px 0;
      font-size: 13px;
      line-height: 1.5;
      color: var(--text);
    }}
    #offline-banner code {{
      background: rgba(148, 163, 184, 0.14);
      padding: 2px 6px;
      border-radius: 4px;
      font-size: 12px;
    }}
    .hint-bar {{
      position: fixed;
      bottom: 76px;
      left: 50%;
      transform: translateX(-50%);
      font-size: 11px;
      color: rgba(148, 163, 184, 0.72);
      letter-spacing: 0.03em;
      pointer-events: none;
      z-index: 5;
    }}
  </style>
  <script type="importmap">
  {{
    "imports": {{
      "three": "https://cdn.jsdelivr.net/npm/three@0.170.0/build/three.module.min.js",
      "three/addons/": "https://cdn.jsdelivr.net/npm/three@0.170.0/examples/jsm/"
    }}
  }}
  </script>
</head>
<body>
  <div id="viewport" aria-label="Interactive 3D Turntable Viewport"></div>
  <canvas id="offline-canvas" aria-label="Offline Fallback 3D Canvas"></canvas>

  <section id="hud-stats" class="hud-card" aria-label="Tri and Mesh HUD">
    <div class="brand">Parallax 3D Studio</div>
    <div class="asset-title" id="hud-asset-name">{name_html}</div>
    <div class="stat-grid">
      <span class="stat-k">Triangles</span><span class="stat-v" id="hud-tris">{stats["triangles"]:,}</span>
      <span class="stat-k">Vertices</span><span class="stat-v" id="hud-verts">{stats["vertices"]:,}</span>
      <span class="stat-k">Meshes</span><span class="stat-v" id="hud-meshes">{stats["meshes"]}</span>
      <span class="stat-k">Materials</span><span class="stat-v" id="hud-mats">{stats["materials"]}</span>
      <span class="stat-k">Bounds</span><span class="stat-v" id="hud-bounds">{dims_str}</span>
      <span class="stat-k">GLB Size</span><span class="stat-v" id="hud-size">{size_kb}</span>
      <span class="stat-k">Shading</span><span class="stat-v" id="hud-mode">PBR Studio</span>
    </div>
  </section>

  <div id="status-pill" class="hud-card">
    <span class="dot" id="status-dot"></span>
    <span id="status-text">Loading embedded GLB...</span>
  </div>

  <div id="offline-banner" class="hud-card" role="status">
    <h2>Offline Fallback Mode — External Three.js CDN Unavailable</h2>
    <p>
      External CDN scripts could not be loaded (offline environment or blocked network).
      Your embedded <code>{name_html}</code> GLB payload ({size_kb}, {stats["triangles"]:,} tris,
      {stats["vertices"]:,} verts) is intact inside this self-contained HTML file.
    </p>
    <p>
      Reconnect to load the full interactive WebGL turntable viewer, or click
      <strong>Download .glb</strong> below to open the embedded model directly in Blender 5.2 or any local viewer.
    </p>
  </div>

  <div class="hint-bar">Drag to Orbit &middot; Scroll to Zoom &middot; Right-Drag to Pan</div>

  <nav id="controls" class="hud-card" aria-label="Turntable Viewer Controls">
    <button id="btn-autospin" class="ctrl-btn active" type="button" title="Toggle turntable auto-spin">Auto-Spin: ON</button>
    <button id="btn-wireframe" class="ctrl-btn" type="button" title="Toggle wireframe display">Wireframe</button>
    <button id="btn-matcap" class="ctrl-btn" type="button" title="Toggle studio clay matcap shading">Matcap Clay</button>
    <button id="btn-uvchecker" class="ctrl-btn" type="button" title="Toggle procedural UV checker texture">UV Checker</button>
    <button id="btn-reset" class="ctrl-btn" type="button" title="Reset orbit camera">Reset Orbit</button>
    <button id="btn-download" class="ctrl-btn" type="button" title="Download embedded GLB asset">Download .glb</button>
    <div class="slider-wrap">
      <label for="slider-azimuth">Light Azimuth</label>
      <input id="slider-azimuth" type="range" min="0" max="360" step="1" value="35" />
      <span id="azimuth-readout">35&deg;</span>
    </div>
  </nav>

  <script>
    window.__PARALLAX_PREVIEW__ = {{
      assetName: {safe_name_js},
      stats: {stats_json},
      glbDataUri: "data:model/gltf-binary;base64,{b64_glb}",
      glbBase64: "{b64_glb}"
    }};

    function decodeEmbeddedGlbBytes() {{
      const b64 = window.__PARALLAX_PREVIEW__.glbBase64;
      const bin = atob(b64);
      const out = new Uint8Array(bin.length);
      for (let i = 0; i < bin.length; i++) out[i] = bin.charCodeAt(i);
      return out;
    }}

    document.getElementById("btn-download").addEventListener("click", () => {{
      const bytes = decodeEmbeddedGlbBytes();
      const blob = new Blob([bytes], {{ type: "model/gltf-binary" }});
      const url = URL.createObjectURL(blob);
      const a = document.createElement("a");
      const rawName = window.__PARALLAX_PREVIEW__.assetName || "asset.glb";
      a.download = rawName.toLowerCase().endsWith(".glb") ? rawName : rawName.replace(/\\.[^.]+$/, "") + ".glb";
      a.href = url;
      a.click();
      setTimeout(() => URL.revokeObjectURL(url), 1000);
    }});

    function drawOfflineFallbackCanvas(reason) {{
      if (window.__PARALLAX_THREE_READY__) return;
      const dot = document.getElementById("status-dot");
      const txt = document.getElementById("status-text");
      const banner = document.getElementById("offline-banner");
      const canvas = document.getElementById("offline-canvas");
      dot.classList.add("offline");
      txt.textContent = "Offline Canvas Fallback";
      banner.style.display = "block";
      canvas.style.display = "block";

      const ctx = canvas.getContext("2d");
      if (!ctx) return;
      const dpr = Math.min(window.devicePixelRatio || 1, 2);
      const renderGrid = () => {{
        canvas.width = Math.floor(window.innerWidth * dpr);
        canvas.height = Math.floor(window.innerHeight * dpr);
        ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
        const w = window.innerWidth;
        const h = window.innerHeight;
        ctx.clearRect(0, 0, w, h);
        ctx.strokeStyle = "rgba(56, 189, 248, 0.08)";
        ctx.lineWidth = 1;
        const step = 40;
        for (let x = 0; x < w; x += step) {{
          ctx.beginPath(); ctx.moveTo(x, 0); ctx.lineTo(x, h); ctx.stroke();
        }}
        for (let y = 0; y < h; y += step) {{
          ctx.beginPath(); ctx.moveTo(0, y); ctx.lineTo(w, y); ctx.stroke();
        }}
      }};
      renderGrid();
      window.addEventListener("resize", renderGrid);
      if (reason) console.warn("[Parallax Preview] Offline fallback active:", reason);
    }}

    window.__PARALLAX_OFFLINE_FALLBACK__ = drawOfflineFallbackCanvas;
    setTimeout(() => {{
      if (!window.__PARALLAX_THREE_READY__) {{
        drawOfflineFallbackCanvas("Three.js CDN load timeout");
      }}
    }}, 4500);
  </script>

  <script type="module">
    async function bootViewer() {{
      let THREE, OrbitControls, GLTFLoader;
      try {{
        THREE = await import("three");
        ({{ OrbitControls }} = await import("three/addons/controls/OrbitControls.js"));
        ({{ GLTFLoader }} = await import("three/addons/loaders/GLTFLoader.js"));
      }} catch (err) {{
        window.__PARALLAX_OFFLINE_FALLBACK__(err);
        return;
      }}

      window.__PARALLAX_THREE_READY__ = true;
      const statusText = document.getElementById("status-text");
      const hudMode = document.getElementById("hud-mode");
      const container = document.getElementById("viewport");

      const scene = new THREE.Scene();
      const camera = new THREE.PerspectiveCamera(42, window.innerWidth / window.innerHeight, 0.01, 500);
      const renderer = new THREE.WebGLRenderer({{ antialias: true, alpha: true, powerPreference: "high-performance" }});
      renderer.setPixelRatio(Math.min(window.devicePixelRatio || 1, 2));
      renderer.setSize(window.innerWidth, window.innerHeight);
      renderer.toneMapping = THREE.ACESFilmicToneMapping;
      renderer.toneMappingExposure = 1.15;
      renderer.outputColorSpace = THREE.SRGBColorSpace;
      renderer.shadowMap.enabled = true;
      renderer.shadowMap.type = THREE.PCFSoftShadowMap;
      container.appendChild(renderer.domElement);

      const controls = new OrbitControls(camera, renderer.domElement);
      controls.enableDamping = true;
      controls.dampingFactor = 0.06;
      controls.enablePan = true;
      controls.autoRotate = true;
      controls.autoRotateSpeed = 1.6;

      // Dark studio ground grid & subtle turntable disc
      const grid = new THREE.GridHelper(12, 24, 0x334155, 0x1e293b);
      grid.position.y = -0.002;
      scene.add(grid);

      // 3-point studio light rig rotated by Azimuth slider
      const lightRig = new THREE.Group();
      scene.add(lightRig);

      const hemi = new THREE.HemisphereLight(0xdbeafe, 0x0f172a, 0.65);
      scene.add(hemi);

      const keyLight = new THREE.DirectionalLight(0xfff7ed, 2.4);
      keyLight.position.set(4.5, 6.2, 4.0);
      keyLight.castShadow = true;
      lightRig.add(keyLight);

      const fillLight = new THREE.DirectionalLight(0xbae6fd, 0.95);
      fillLight.position.set(-5.0, 2.8, 3.0);
      lightRig.add(fillLight);

      const rimLight = new THREE.DirectionalLight(0x7dd3fc, 1.35);
      rimLight.position.set(-1.5, 4.2, -5.5);
      lightRig.add(rimLight);

      function updateLightAzimuth(deg) {{
        lightRig.rotation.y = THREE.MathUtils.degToRad(deg);
        document.getElementById("azimuth-readout").textContent = `${{deg}}\u00b0`;
      }}
      updateLightAzimuth(35);

      // Procedural Matcap Clay Texture (zero external image files)
      function makeClayMatcapTexture() {{
        const size = 256;
        const c = document.createElement("canvas");
        c.width = size; c.height = size;
        const ctx = c.getContext("2d");
        const grad = ctx.createRadialGradient(size * 0.36, size * 0.32, size * 0.04, size * 0.5, size * 0.5, size * 0.5);
        grad.addColorStop(0.0, "#f5ede6");
        grad.addColorStop(0.28, "#c9b3a3");
        grad.addColorStop(0.68, "#7c675b");
        grad.addColorStop(0.92, "#3a2f2a");
        grad.addColorStop(1.0, "#231c19");
        ctx.fillStyle = grad;
        ctx.fillRect(0, 0, size, size);
        const tex = new THREE.CanvasTexture(c);
        tex.colorSpace = THREE.SRGBColorSpace;
        return tex;
      }}

      // Procedural UV Checker Texture (zero external image files)
      function makeUvCheckerTexture() {{
        const size = 512;
        const cells = 16;
        const step = size / cells;
        const c = document.createElement("canvas");
        c.width = size; c.height = size;
        const ctx = c.getContext("2d");
        const palette = ["#1e293b", "#e2e8f0", "#0284c7", "#f59e0b", "#10b981", "#ef4444"];
        for (let y = 0; y < cells; y++) {{
          for (let x = 0; x < cells; x++) {{
            const odd = (x + y) % 2 === 1;
            const q = (x < cells / 2 ? 0 : 1) + (y < cells / 2 ? 0 : 2);
            ctx.fillStyle = odd ? palette[2 + q] : (q % 2 === 0 ? palette[0] : palette[1]);
            ctx.fillRect(x * step, y * step, step, step);
          }}
        }}
        ctx.strokeStyle = "rgba(15, 23, 42, 0.55)";
        ctx.lineWidth = 2;
        for (let i = 0; i <= cells; i++) {{
          ctx.beginPath(); ctx.moveTo(i * step, 0); ctx.lineTo(i * step, size); ctx.stroke();
          ctx.beginPath(); ctx.moveTo(0, i * step); ctx.lineTo(size, i * step); ctx.stroke();
        }}
        const tex = new THREE.CanvasTexture(c);
        tex.wrapS = THREE.RepeatWrapping;
        tex.wrapT = THREE.RepeatWrapping;
        tex.colorSpace = THREE.SRGBColorSpace;
        return tex;
      }}

      const clayMaterial = new THREE.MeshMatcapMaterial({{ matcap: makeClayMatcapTexture() }});
      const uvMaterial = new THREE.MeshStandardMaterial({{ map: makeUvCheckerTexture(), roughness: 0.62, metalness: 0.05 }});
      const originalMaterials = new Map();
      const meshes = [];
      let shadingMode = "pbr";
      let wireframeEnabled = false;
      let defaultCamPos = new THREE.Vector3(2.2, 1.5, 2.6);
      let defaultTarget = new THREE.Vector3(0, 0.5, 0);

      function applyShadingState() {{
        for (const m of meshes) {{
          if (shadingMode === "matcap") {{
            m.material = clayMaterial;
          }} else if (shadingMode === "uv") {{
            m.material = uvMaterial;
          }} else {{
            m.material = originalMaterials.get(m);
          }}
          const mats = Array.isArray(m.material) ? m.material : [m.material];
          for (const mat of mats) {{
            if (mat && "wireframe" in mat) mat.wireframe = wireframeEnabled;
          }}
        }}
        const label = shadingMode === "matcap" ? "Matcap Clay" : (shadingMode === "uv" ? "UV Checker" : "PBR Studio");
        hudMode.textContent = wireframeEnabled ? `${{label}} + Wire` : label;
      }}

      function frameModel(root) {{
        const box = new THREE.Box3().setFromObject(root);
        const size = new THREE.Vector3();
        const center = new THREE.Vector3();
        box.getSize(size);
        box.getCenter(center);

        // Ground model neatly on Y=0 centered on X/Z
        root.position.x -= center.x;
        root.position.z -= center.z;
        root.position.y -= box.min.y;

        const maxDim = Math.max(size.x, size.y, size.z, 0.25);
        const dist = maxDim * 1.95;
        defaultTarget.set(0, size.y * 0.48, 0);
        defaultCamPos.set(dist * 0.72, Math.max(size.y * 0.65, dist * 0.42), dist * 0.85);
        camera.position.copy(defaultCamPos);
        camera.near = Math.max(0.005, maxDim * 0.005);
        camera.far = Math.max(100, maxDim * 80);
        camera.updateProjectionMatrix();
        controls.target.copy(defaultTarget);
        controls.update();

        grid.scale.setScalar(Math.max(0.4, maxDim * 0.65));
        document.getElementById("hud-bounds").textContent =
          `${{size.x.toFixed(2)}} x ${{size.y.toFixed(2)}} x ${{size.z.toFixed(2)}} m`;
      }}

      const loader = new GLTFLoader();
      const glbBytes = window.decodeEmbeddedGlbBytes();
      loader.parse(
        glbBytes.buffer,
        "",
        (gltf) => {{
          const root = gltf.scene || gltf.scenes[0];
          let liveTris = 0;
          let liveVerts = 0;
          const matSet = new Set();

          root.traverse((obj) => {{
            if (obj.isMesh) {{
              meshes.push(obj);
              originalMaterials.set(obj, obj.material);
              obj.castShadow = true;
              obj.receiveShadow = true;
              const geom = obj.geometry;
              if (geom) {{
                const pos = geom.attributes.position;
                if (pos) liveVerts += pos.count;
                if (geom.index) liveTris += Math.floor(geom.index.count / 3);
                else if (pos) liveTris += Math.floor(pos.count / 3);
              }}
              const mats = Array.isArray(obj.material) ? obj.material : [obj.material];
              mats.forEach((mt) => mt && matSet.add(mt.uuid));
            }}
          }});

          scene.add(root);
          frameModel(root);
          document.getElementById("hud-tris").textContent = liveTris.toLocaleString();
          document.getElementById("hud-verts").textContent = liveVerts.toLocaleString();
          document.getElementById("hud-meshes").textContent = String(meshes.length);
          document.getElementById("hud-mats").textContent = String(matSet.size);
          statusText.textContent = "Interactive WebGL Ready";
        }},
        (err) => {{
          statusText.textContent = "GLB Parse Error";
          console.error("[Parallax Preview] GLTFLoader parse failed:", err);
        }}
      );

      // Wire UI Controls
      const btnSpin = document.getElementById("btn-autospin");
      const btnWire = document.getElementById("btn-wireframe");
      const btnMatcap = document.getElementById("btn-matcap");
      const btnUv = document.getElementById("btn-uvchecker");
      const btnReset = document.getElementById("btn-reset");
      const sliderAz = document.getElementById("slider-azimuth");

      btnSpin.addEventListener("click", () => {{
        controls.autoRotate = !controls.autoRotate;
        btnSpin.classList.toggle("active", controls.autoRotate);
        btnSpin.textContent = controls.autoRotate ? "Auto-Spin: ON" : "Auto-Spin: OFF";
      }});

      btnWire.addEventListener("click", () => {{
        wireframeEnabled = !wireframeEnabled;
        btnWire.classList.toggle("active", wireframeEnabled);
        applyShadingState();
      }});

      btnMatcap.addEventListener("click", () => {{
        shadingMode = shadingMode === "matcap" ? "pbr" : "matcap";
        btnMatcap.classList.toggle("active", shadingMode === "matcap");
        btnUv.classList.remove("active");
        applyShadingState();
      }});

      btnUv.addEventListener("click", () => {{
        shadingMode = shadingMode === "uv" ? "pbr" : "uv";
        btnUv.classList.toggle("active", shadingMode === "uv");
        btnMatcap.classList.remove("active");
        applyShadingState();
      }});

      btnReset.addEventListener("click", () => {{
        camera.position.copy(defaultCamPos);
        controls.target.copy(defaultTarget);
        controls.update();
      }});

      sliderAz.addEventListener("input", (e) => {{
        updateLightAzimuth(Number(e.target.value));
      }});

      window.addEventListener("resize", () => {{
        camera.aspect = window.innerWidth / window.innerHeight;
        camera.updateProjectionMatrix();
        renderer.setSize(window.innerWidth, window.innerHeight);
      }});

      function animate() {{
        requestAnimationFrame(animate);
        controls.update();
        renderer.render(scene, camera);
      }}
      animate();
    }}

    bootViewer();
  </script>
</body>
</html>
'''


def generate_preview(
    input_path: str,
    out_html: str | None = None,
    *,
    open_browser: bool = True,
    title: str | None = None,
    blender_bin: str | None = None,
) -> dict[str, Any]:
    """Generate a self-contained dark-studio interactive HTML turntable viewer for a 3D asset."""
    abs_in = os.path.abspath(input_path)
    glb_bytes, src_format = load_asset_as_glb_bytes(abs_in, blender_bin=blender_bin)
    safe_name = _sanitize_display_name(abs_in)
    stats = inspect_glb_stats(glb_bytes)

    if out_html:
        out_abs = os.path.abspath(out_html)
    else:
        stem = os.path.splitext(safe_name)[0] or "asset"
        out_abs = os.path.join(os.path.dirname(abs_in), f"{stem}_preview.html")

    os.makedirs(os.path.dirname(out_abs), exist_ok=True)
    html_text = render_preview_html(glb_bytes, safe_name, title=title)
    with open(out_abs, "w", encoding="utf-8") as fh:
        fh.write(html_text)

    opened = False
    if open_browser:
        try:
            uri = "file:///" + out_abs.replace("\\", "/").lstrip("/")
            opened = bool(webbrowser.open(uri))
        except Exception:  # noqa: BLE001
            opened = False

    return {
        "ok": True,
        "html_path": out_abs,
        "asset_name": safe_name,
        "format": src_format,
        "glb_bytes": len(glb_bytes),
        "html_bytes": len(html_text.encode("utf-8")),
        "stats": stats,
        "opened_browser": opened,
    }


def build_parser() -> argparse.ArgumentParser:
    ap = argparse.ArgumentParser(
        prog="preview_viewer.py",
        description="Parallax zero-dependency interactive local HTML/Three.js 3D turntable viewer.",
    )
    ap.add_argument(
        "asset",
        help="Path to 3D asset (.glb, .gltf, .obj, or .blend)",
    )
    ap.add_argument(
        "--out",
        default=None,
        help="Output self-contained preview.html path (default: <asset_dir>/<stem>_preview.html)",
    )
    ap.add_argument(
        "--no-open",
        action="store_true",
        help="Generate HTML without opening the system browser (ideal for CI/testing)",
    )
    ap.add_argument(
        "--title",
        default=None,
        help="Optional display title shown in the viewer header (basename-sanitized)",
    )
    ap.add_argument(
        "--blender",
        default=None,
        help="Optional explicit Blender 5.2+ executable path for .blend export",
    )
    return ap


def main(argv: list[str] | None = None) -> int:
    raw = list(sys.argv[1:] if argv is None else argv)
    ap = build_parser()
    if not raw:
        return emit(
            "fail",
            "preview: missing asset path (.glb, .gltf, .obj, or .blend)",
            "lune run kit preview <asset.glb|.blend> [--out preview.html] [--no-open]",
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
            "preview: invalid arguments (see --help)",
            "lune run kit preview --help",
            usage=True,
        )

    try:
        res = generate_preview(
            args.asset,
            out_html=args.out,
            open_browser=not bool(args.no_open),
            title=args.title,
            blender_bin=args.blender,
        )
    except Exception as exc:  # noqa: BLE001
        return emit(
            "fail",
            f"preview failed: {exc}",
            "pass a valid .glb, .gltf, .obj, or .blend asset to `lune run kit preview <file> [--out preview.html] [--no-open]`",
        )

    st = res["stats"]
    return emit(
        "pass",
        f"preview: wrote {os.path.basename(res['html_path'])} ({st['triangles']:,} tris, {st['vertices']:,} verts, {res['glb_bytes']:,}B GLB)",
        f"open {res['html_path']} in any browser (or run with --no-open for headless CI)",
        html_path=res["html_path"],
        asset_name=res["asset_name"],
        format=res["format"],
        glb_bytes=res["glb_bytes"],
        html_bytes=res["html_bytes"],
        stats=st,
        opened_browser=res["opened_browser"],
    )


if __name__ == "__main__":
    sys.exit(main())
