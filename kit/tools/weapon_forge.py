"""weapon_forge.py — Parallax 3D v10.0 Golden Route & Unified Hybrid Production Forge.

Unites Parallax's real `rbx.Asset(..., low=True, clean_cad_topo=True)` Golden Route and MIT/Apache-2.0
upstream creation engines with the v4-v8 Tier 0-1 CPU Blender 5.2 production pipeline:
  - Authentic `rbx.Asset(..., low=True, clean_cad_topo=True)` + `a.cad` + `a.pillow` Golden Route pipeline
    (`run_golden_asset_pipeline`) preserving per-material groups, `rbx_uvparts`,
    `rbx_bake`, scanned PBR maps, and `game_fidelity`, followed by LOD0..LOD3,
    `.rbxmx` + `Motor6D`, multi-engine export, and `preview.html`
  - MIT BiRefNet concept cutout (`cutout_concept_birefnet`, with pure-Python Tier 0 fallback)
  - MIT TRELLIS.2-4B sculpted organic ornament synthesis (`run_trellis_to_game_asset`)
    with Parallax `SKILL.md` Graveyard enforcement (refuses whole-object hard-surface guns),
    `kit/gen/sharpen_part.py` watertight solid-skin / inner-crust stripping verification,
    and self-contained `group="sculpt"` ornament handoff records
  - Apache-2.0 build123d / OpenCASCADE B-Rep CAD -> quad retopo -> cage bake -> Smart PBR
    (`run_cad_to_game_asset`)
  - Hybrid CAD + TRELLIS.2 precision fusion aligned at millimeter anchor bounds with zero
    gap/clip and unified High-to-Low PBR baking (`run_hybrid_asset`)
  - Reusable v8 Blender CPU sanitize -> hole-preserving retopo -> UV -> High-to-Low bake pass
    (`retopo_and_bake_glb`, also used by `hybrid_fabricate.py --v8-retopo`)

100% public MIT/Apache-2.0 clean: uses only public MIT/Apache-2.0 creation and processing engines.
CLI:
    python kit/tools/weapon_forge.py golden <build_script.py> --out <dir> --name <asset> [options]
    python kit/tools/weapon_forge.py trellis <concept.png> --out <dir> --name <asset> [options]
    python kit/tools/weapon_forge.py cad <script.py> --out <dir> --name <asset> [options]
    python kit/tools/weapon_forge.py hybrid <cad.py|.blend> <concept.png|.glb> --out <dir> --name <asset> [options]
    python kit/tools/weapon_forge.py cutout <concept.png> --out <out_rgba.png>
"""

from __future__ import annotations

import argparse
import collections
import json
import os
import re
import shutil
import struct
import subprocess
import sys
import tempfile
import time
import xml.etree.ElementTree as ET
from typing import Any

HERE = os.path.dirname(os.path.abspath(__file__))
REPO = os.path.abspath(os.path.join(HERE, "..", ".."))
KIT_DIR = os.path.join(REPO, "kit")
BLENDER_DIR = os.path.join(KIT_DIR, "blender")
GEN_DIR = os.path.join(KIT_DIR, "gen")
CORE_DIR = os.path.join(KIT_DIR, "core")
ENGINES_DIR = os.path.join(KIT_DIR, "engines")
VISION_RUN = os.path.join(KIT_DIR, "vision", "run.py")
CAD_RUN = os.path.join(HERE, "cad_run.py")
TRELLIS2_RUN = os.path.join(GEN_DIR, "trellis2_run.py")
SHARPEN_PART = os.path.join(GEN_DIR, "sharpen_part.py")
EXPORT3D_CLI = os.path.join(HERE, "export3d_cli.py")
PREVIEW_VIEWER = os.path.join(HERE, "preview_viewer.py")

for _p in (KIT_DIR, HERE, GEN_DIR, CORE_DIR, ENGINES_DIR):
    if _p not in sys.path and os.path.isdir(_p):
        sys.path.insert(0, _p)

HOME = os.path.expanduser("~")
CACHE_DIR = os.path.join(HOME, ".cache", "roblox-kit")
ENVS_DIR = os.path.join(CACHE_DIR, "envs")
MODELS_DIR = os.environ.get("KIT_MODELS") or os.path.join(CACHE_DIR, "models")

VALID_ENGINES = ("roblox", "godot4", "unreal5", "unity", "all")
VALID_TRELLIS_PART_KINDS = ("organic_ornament", "hardsurface_whole")


def emit(status: str, summary: str, next_action: str, **extra: Any) -> int:
    payload = {
        "schema": 1,
        "status": status,
        "summary": summary,
        "next_action": next_action,
        **extra,
    }
    print(json.dumps(payload, ensure_ascii=True, default=str))
    return 0 if status in ("pass", "colab_bundle_ready") else 1


def find_cad_python() -> str | None:
    """Locate the build123d CAD environment Python executable."""
    cand = os.environ.get("KIT_CAD_PY") or os.path.join(ENVS_DIR, "cad", "Scripts", "python.exe")
    if cand and os.path.isfile(cand):
        return os.path.abspath(cand)
    posix_cand = os.path.join(ENVS_DIR, "cad", "bin", "python")
    if os.path.isfile(posix_cand):
        return os.path.abspath(posix_cand)
    return None


def find_trellis2_python() -> str | None:
    """Locate the MIT TRELLIS.2-4B environment Python executable."""
    cand = os.environ.get("KIT_TRELLIS2_PY") or os.path.join(ENVS_DIR, "trellis2", "Scripts", "python.exe")
    if cand and os.path.isfile(cand):
        return os.path.abspath(cand)
    posix_cand = os.path.join(ENVS_DIR, "trellis2", "bin", "python")
    if os.path.isfile(posix_cand):
        return os.path.abspath(posix_cand)
    return None


def check_trellis2_weights(weights_dir: str | None = None) -> list[str]:
    """Verify TRELLIS.2 pinned weight files without importing trellis2_run (avoids socket patch)."""
    wdir = weights_dir or os.path.join(MODELS_DIR, "trellis2")
    pins_path = os.path.join(wdir, "pins.json")
    if not os.path.isfile(pins_path):
        return [f"no {pins_path} — TRELLIS.2 weights not fetched"]
    try:
        with open(pins_path, encoding="utf-8") as fh:
            pins = json.load(fh)
    except (OSError, ValueError) as exc:
        return [f"invalid pins.json: {exc}"]
    problems: list[str] = []
    for key, pin in pins.items():
        parts = key.split("/", 2)
        if len(parts) < 3:
            continue
        repo, rel = parts[1], parts[2]
        fpath = os.path.join(wdir, repo, rel)
        if not os.path.isfile(fpath):
            problems.append(f"missing {fpath}")
        elif os.path.getsize(fpath) != pin.get("size"):
            problems.append(f"{fpath} size {os.path.getsize(fpath)} != pinned {pin.get('size')}")
    return problems


def find_blender_exe(explicit: str | None = None) -> str | None:
    """Locate local Blender 5.2+ executable cleanly."""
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


def _last_json_line(text: str, marker: str | None = None) -> dict[str, Any] | None:
    for line in reversed((text or "").splitlines()):
        s = line.strip()
        if marker:
            if s.startswith(marker):
                try:
                    return json.loads(s[len(marker):].strip())
                except ValueError:
                    continue
        elif s.startswith("{") and s.endswith("}"):
            try:
                parsed = json.loads(s)
                if isinstance(parsed, dict):
                    return parsed
            except ValueError:
                continue
    return None


def _downsample_textures_1024(maps_2048: dict[str, str], out_dir_1024: str) -> dict[str, str]:
    """Generate Roblox-capped 1024px copies of baked PBR maps (renormalizing normal vectors)."""
    import numpy as np  # noqa: PLC0415
    from PIL import Image  # noqa: PLC0415

    os.makedirs(out_dir_1024, exist_ok=True)
    out_maps: dict[str, str] = {}
    resample = getattr(getattr(Image, "Resampling", Image), "LANCZOS", Image.BICUBIC)
    for chan, src in maps_2048.items():
        if not src or not os.path.isfile(src):
            continue
        dst = os.path.join(out_dir_1024, os.path.basename(src))
        with Image.open(src) as im:
            w, h = im.size
            if w <= 1024 and h <= 1024:
                im.save(dst)
            else:
                small = im.resize((1024, 1024), resample=resample)
                if chan == "normal":
                    arr = np.asarray(small.convert("RGB"), dtype=np.float32) / 255.0
                    vec = arr * 2.0 - 1.0
                    nrm = np.linalg.norm(vec, axis=-1, keepdims=True)
                    vec = np.where(nrm > 1e-6, vec / np.maximum(nrm, 1e-6), np.array([0.0, 0.0, 1.0], dtype=np.float32))
                    out_u8 = np.clip((vec * 0.5 + 0.5) * 255.0 + 0.5, 0, 255).astype(np.uint8)
                    Image.fromarray(out_u8, mode="RGB").save(dst)
                else:
                    small.save(dst)
        out_maps[chan] = os.path.abspath(dst)
    return out_maps


# ---------------------------------------------------------------------------
# 1. Concept Cutout (MIT BiRefNet + Pure-Python Tier 0 Fallback)
# ---------------------------------------------------------------------------


def _fallback_threshold_cutout(concept_png: str, out_rgba: str, color_tol: float = 26.0) -> str:
    """Pure-Python border-flood threshold cutout for minimal Tier 0 machines without BiRefNet.

    Estimates background color from the image border ring and flood-fills outward from
    the borders so bright specular highlights INSIDE the silhouette are preserved intact.
    """
    import numpy as np  # noqa: PLC0415
    from PIL import Image  # noqa: PLC0415

    im = Image.open(concept_png)
    if im.mode == "RGBA":
        arr = np.asarray(im)
        # Already has real transparency -> keep cleanly
        if int(arr[:, :, 3].min()) < 245:
            im.save(out_rgba)
            return os.path.abspath(out_rgba)

    rgb = np.asarray(im.convert("RGB"), dtype=np.float32)
    h, w = rgb.shape[:2]
    if h == 0 or w == 0:
        raise ValueError(f"Empty concept image: {concept_png}")

    # Sample border ring for background reference color
    border = np.concatenate(
        [
            rgb[0, :, :],
            rgb[-1, :, :],
            rgb[:, 0, :],
            rgb[:, -1, :],
        ],
        axis=0,
    )
    bg_rgb = np.median(border, axis=0)
    dist = np.linalg.norm(rgb - bg_rgb[None, None, :], axis=-1)
    is_bg_cand = dist <= float(color_tol)

    # 4-connected BFS flood fill from image borders so interior highlights are never punched out
    visited = np.zeros((h, w), dtype=bool)
    q: collections.deque[tuple[int, int]] = collections.deque()

    for x in range(w):
        if is_bg_cand[0, x] and not visited[0, x]:
            visited[0, x] = True
            q.append((0, x))
        if is_bg_cand[h - 1, x] and not visited[h - 1, x]:
            visited[h - 1, x] = True
            q.append((h - 1, x))
    for y in range(h):
        if is_bg_cand[y, 0] and not visited[y, 0]:
            visited[y, 0] = True
            q.append((y, 0))
        if is_bg_cand[y, w - 1] and not visited[y, w - 1]:
            visited[y, w - 1] = True
            q.append((y, w - 1))

    while q:
        cy, cx = q.popleft()
        if cy > 0 and is_bg_cand[cy - 1, cx] and not visited[cy - 1, cx]:
            visited[cy - 1, cx] = True
            q.append((cy - 1, cx))
        if cy + 1 < h and is_bg_cand[cy + 1, cx] and not visited[cy + 1, cx]:
            visited[cy + 1, cx] = True
            q.append((cy + 1, cx))
        if cx > 0 and is_bg_cand[cy, cx - 1] and not visited[cy, cx - 1]:
            visited[cy, cx - 1] = True
            q.append((cy, cx - 1))
        if cx + 1 < w and is_bg_cand[cy, cx + 1] and not visited[cy, cx + 1]:
            visited[cy, cx + 1] = True
            q.append((cy, cx + 1))

    fg = ~visited
    # Safety check: if flood-fill ate > 98% of pixels (e.g. dark object on dark bg), tighten tolerance
    if fg.mean() < 0.02:
        fg = dist > max(8.0, float(np.percentile(dist, 40)))

    alpha = np.where(fg, 255, 0).astype(np.uint8)
    rgba = np.dstack([rgb.astype(np.uint8), alpha])
    Image.fromarray(rgba, mode="RGBA").save(out_rgba)
    return os.path.abspath(out_rgba)


def cutout_concept_birefnet(concept_png: str, out_rgba: str) -> str:
    """Cut out `concept_png` via MIT BiRefNet (`kit/vision/run.py cutout ... --rgba`).

    Falls back cleanly to a pure-Python border-flood threshold cutout when the local
    vision environment or BiRefNet weights are unavailable on minimal Tier 0 machines.
    """
    if not os.path.isfile(concept_png):
        raise FileNotFoundError(f"Concept image not found: {concept_png}")
    abs_out = os.path.abspath(out_rgba)
    out_parent = os.path.dirname(abs_out)
    if out_parent:
        os.makedirs(out_parent, exist_ok=True)

    # Attempt MIT BiRefNet via kit/vision/run.py
    if os.path.isfile(VISION_RUN):
        with tempfile.TemporaryDirectory(prefix="wf_birefnet_") as tmp:
            mask_path = os.path.join(tmp, "cutout_mask.png")
            expected_rgba = os.path.join(tmp, "cutout_mask_rgba.png")
            try:
                proc = subprocess.run(
                    [sys.executable, VISION_RUN, "cutout", os.path.abspath(concept_png), "-o", mask_path, "--rgba"],
                    capture_output=True,
                    text=True,
                    cwd=REPO,
                    timeout=240,
                    encoding="utf-8",
                    errors="replace",
                )
                if proc.returncode == 0 and os.path.isfile(expected_rgba):
                    shutil.copy2(expected_rgba, abs_out)
                    return abs_out
            except Exception:  # noqa: BLE001 — fall back cleanly to Tier 0 threshold cutout
                pass

    return _fallback_threshold_cutout(concept_png, abs_out)


# ---------------------------------------------------------------------------
# 2. Blender 5.2 CPU Worker Script Builder (Retopo, Bake, CAD, Hybrid)
# ---------------------------------------------------------------------------


def _build_blender_forge_worker_script() -> str:
    """Return the self-contained headless Blender 5.2 CPU worker script for weapon_forge.

    Supports three modes driven by JSON config:
      - `trellis`: raw GLB HIGH -> clone -> mesh_sanitize -> hole-preserving retopo
                   (silhouette retention >= 95%) -> uv_autoseam -> Cycles CPU High-to-Low
                   5-channel PBR bake -> topo_audit + craft_audit + lod_chain -> .blend + .glb
      - `cad`:     build123d HIGH/LOW .npz + B-rep meta -> cad_retopo -> uv_autoseam ->
                   bake_cage High-to-Low normal/ao/curvature -> Smart PBR v4 -> audits + LODs
      - `hybrid`:  CAD (.npz/.blend/.glb) + TRELLIS.2 sculpted HIGH -> precision millimeter
                   anchor alignment (seat_part_on_datum zero gap/clip) -> texel match &
                   contact seam AO -> unified High-to-Low 5-channel PBR bake -> audits + LODs
    """
    return f'''"""Auto-generated Parallax v8.0 Weapon Forge Blender 5.2 CPU Worker (MIT)."""
import inspect
import json
import math
import os
import sys
import time

for _p in ({BLENDER_DIR!r}, {GEN_DIR!r}, {CORE_DIR!r}, {KIT_DIR!r}):
    if _p and os.path.isdir(_p) and _p not in sys.path:
        sys.path.insert(0, _p)

import bpy
import bmesh
from mathutils import Euler, Matrix, Vector
import numpy as np

import mesh_sanitize
import retopo_organic
import cad_retopo
import uv_autoseam
import bake_cage
import pbr_smart_materials
import topo_audit
import craft_audit
import lod_chain
import hybrid_fabricate

argv = sys.argv[sys.argv.index("--") + 1:]
cfg_path = argv[0]
with open(cfg_path, encoding="utf-8") as fh:
    CFG = json.load(fh)


def _count_tris(obj):
    if obj is None or obj.type != "MESH" or not obj.data:
        return 0
    return int(sum(max(0, len(p.vertices) - 2) for p in obj.data.polygons))


def _quad_rate(obj):
    if obj is None or obj.type != "MESH" or not obj.data or not len(obj.data.polygons):
        return 0.0
    polys = obj.data.polygons
    quads = sum(1 for p in polys if len(p.vertices) == 4)
    return round(float(quads) / float(len(polys)), 4)


def _eval_world_verts_and_tris(obj):
    deps = bpy.context.evaluated_depsgraph_get()
    ev = obj.evaluated_get(deps)
    me = ev.to_mesh()
    try:
        me.calc_loop_triangles()
        mw = obj.matrix_world
        verts = np.array([tuple(mw @ v.co) for v in me.vertices], dtype=np.float64)
        tris = np.array([tuple(lt.vertices) for lt in me.loop_triangles], dtype=np.int64)
        return verts, tris
    finally:
        ev.to_mesh_clear()


def _rasterize_ortho_mask(verts, tris, axis_pair, lo2, hi2, res=192):
    """Fast pure-NumPy 2D orthographic silhouette rasterizer (handles 300k+ tris in <0.1s)."""
    mask = np.zeros((res, res), dtype=bool)
    if len(verts) == 0 or len(tris) == 0:
        return mask
    span = np.maximum(hi2 - lo2, 1e-6)
    uv = (verts[:, list(axis_pair)] - lo2[None, :]) / span[None, :]
    px = np.clip(uv * (res - 1), 0.0, float(res - 1))

    # 1. Splat all vertices & triangle centroids (covers all sub-pixel triangles instantly)
    iv = np.rint(px).astype(np.int32)
    mask[iv[:, 1], iv[:, 0]] = True
    t0, t1, t2 = px[tris[:, 0]], px[tris[:, 1]], px[tris[:, 2]]
    cent = np.rint((t0 + t1 + t2) / 3.0).astype(np.int32)
    mask[cent[:, 1], cent[:, 0]] = True

    # 2. Exact barycentric fill for triangles spanning > 1 pixel
    xmin = np.floor(np.minimum(np.minimum(t0[:, 0], t1[:, 0]), t2[:, 0])).astype(np.int32)
    xmax = np.ceil(np.maximum(np.maximum(t0[:, 0], t1[:, 0]), t2[:, 0])).astype(np.int32)
    ymin = np.floor(np.minimum(np.minimum(t0[:, 1], t1[:, 1]), t2[:, 1])).astype(np.int32)
    ymax = np.ceil(np.maximum(np.maximum(t0[:, 1], t1[:, 1]), t2[:, 1])).astype(np.int32)
    big = np.nonzero(((xmax - xmin) >= 2) | ((ymax - ymin) >= 2))[0]

    for idx in big:
        x0, x1 = max(0, int(xmin[idx])), min(res - 1, int(xmax[idx]))
        y0, y1 = max(0, int(ymin[idx])), min(res - 1, int(ymax[idx]))
        if x1 < x0 or y1 < y0:
            continue
        p0, p1, p2 = t0[idx], t1[idx], t2[idx]
        denom = (p1[1] - p2[1]) * (p0[0] - p2[0]) + (p2[0] - p1[0]) * (p0[1] - p2[1])
        if abs(denom) < 1e-8:
            continue
        xs = np.arange(x0, x1 + 1, dtype=np.float64)[None, :]
        ys = np.arange(y0, y1 + 1, dtype=np.float64)[:, None]
        w0 = ((p1[1] - p2[1]) * (xs - p2[0]) + (p2[0] - p1[0]) * (ys - p2[1])) / denom
        w1 = ((p2[1] - p0[1]) * (xs - p2[0]) + (p0[0] - p2[0]) * (ys - p2[1])) / denom
        w2 = 1.0 - w0 - w1
        inside = (w0 >= -1e-4) & (w1 >= -1e-4) & (w2 >= -1e-4)
        mask[y0 : y1 + 1, x0 : x1 + 1] |= inside
    return mask


def compute_silhouette_retention(high_obj, low_obj, res=160):
    """Compute 3-axis orthographic silhouette IoU between HIGH and LOW (0..1)."""
    vh, th = _eval_world_verts_and_tris(high_obj)
    vl, tl = _eval_world_verts_and_tris(low_obj)
    if len(vh) == 0 or len(vl) == 0:
        return 0.0, {{}}
    lo = np.minimum(vh.min(axis=0), vl.min(axis=0))
    hi = np.maximum(vh.max(axis=0), vl.max(axis=0))
    pad = np.maximum((hi - lo) * 0.04, 1e-4)
    lo = lo - pad
    hi = hi + pad

    ious = {{}}
    for label, pair in (("xy", (0, 1)), ("xz", (0, 2)), ("yz", (1, 2))):
        mh = _rasterize_ortho_mask(vh, th, pair, lo[list(pair)], hi[list(pair)], res=res)
        ml = _rasterize_ortho_mask(vl, tl, pair, lo[list(pair)], hi[list(pair)], res=res)
        union = int((mh | ml).sum())
        inter = int((mh & ml).sum())
        ious[label] = round(float(inter) / float(union), 4) if union > 0 else 1.0
    mean_iou = round(sum(ious.values()) / max(len(ious), 1), 4)
    return mean_iou, ious


def _import_mesh_file(filepath, name, consolidate=True):
    before = set(bpy.data.objects)
    ext = os.path.splitext(filepath)[1].lower()
    if ext in (".glb", ".gltf"):
        bpy.ops.import_scene.gltf(filepath=filepath)
    elif ext == ".obj":
        bpy.ops.wm.obj_import(filepath=filepath)
    elif ext == ".fbx":
        bpy.ops.import_scene.fbx(filepath=filepath)
    elif ext == ".blend":
        with bpy.data.libraries.load(filepath, link=False) as (data_from, data_to):
            data_to.objects = list(data_from.objects)
        for obj in data_to.objects:
            if obj is not None:
                bpy.context.scene.collection.objects.link(obj)
    else:
        raise RuntimeError(f"Unsupported mesh format: {{ext}}")

    new_objs = [o for o in bpy.data.objects if o not in before]
    mesh_objs = [
        o for o in new_objs
        if o.type == "MESH" and o.data and len(o.data.polygons) > 0
        and not o.name.startswith("_wf_") and not o.name.startswith("__master_")
    ]
    if not mesh_objs:
        raise RuntimeError(f"No non-empty mesh objects imported from {{filepath}}")

    # Apply parent world transforms before unparenting so glTF hierarchies stay intact
    bpy.context.view_layer.update()
    for o in mesh_objs:
        mw = o.matrix_world.copy()
        o.parent = None
        o.matrix_world = mw

    # Remove imported empties / cameras / lights
    for o in new_objs:
        if o not in mesh_objs and o.name in bpy.data.objects:
            bpy.data.objects.remove(o, do_unlink=True)

    bpy.ops.object.select_all(action="DESELECT")
    if consolidate and len(mesh_objs) > 1:
        for o in mesh_objs:
            o.select_set(True)
        bpy.context.view_layer.objects.active = mesh_objs[0]
        bpy.ops.object.join()
        root = bpy.context.active_object
        bpy.ops.object.transform_apply(location=False, rotation=True, scale=True)
        root.name = name
        return [root]

    for idx, o in enumerate(mesh_objs):
        bpy.ops.object.select_all(action="DESELECT")
        o.select_set(True)
        bpy.context.view_layer.objects.active = o
        bpy.ops.object.transform_apply(location=False, rotation=True, scale=True)
        o.name = name if len(mesh_objs) == 1 else f"{{name}}_{{idx}}"
    return mesh_objs


def _import_cad_npz(npz_path, name, scale_mm_to_m=0.001):
    data = np.load(npz_path)
    verts = np.asarray(data["verts"], dtype=np.float64) * float(scale_mm_to_m)
    tris = np.asarray(data["tris"], dtype=np.int32)
    me = bpy.data.meshes.new(f"{{name}}_Mesh")
    me.from_pydata([tuple(v) for v in verts.tolist()], [], [tuple(t) for t in tris.tolist()])
    me.update()
    obj = bpy.data.objects.new(name, me)
    bpy.context.scene.collection.objects.link(obj)

    # Weld per-B-rep-face duplicate vertices cleanly
    bm = bmesh.new()
    bm.from_mesh(obj.data)
    bmesh.ops.remove_doubles(bm, verts=bm.verts[:], dist=1e-6)
    bmesh.ops.recalc_face_normals(bm, faces=bm.faces[:])
    bm.to_mesh(obj.data)
    bm.free()
    for p in obj.data.polygons:
        p.use_smooth = True
    obj.data.update()
    return obj


def _clone_object(src_obj, new_name):
    me = src_obj.data.copy()
    me.name = f"{{new_name}}_Mesh"
    dst = bpy.data.objects.new(new_name, me)
    dst.matrix_world = src_obj.matrix_world.copy()
    bpy.context.scene.collection.objects.link(dst)
    bpy.context.view_layer.update()
    return dst


def _decimate_preserve_holes_retopo(obj, high_obj, target_tris):
    """Silhouette- and hole-preserving fallback retopology (never obliterates trigger guards or channels)."""
    cur_tris = _count_tris(obj)
    if cur_tris > int(target_tris * 1.04) and cur_tris > 64:
        ratio = max(0.02, min(0.99, float(target_tris) / float(cur_tris)))
        bpy.ops.object.select_all(action="DESELECT")
        obj.select_set(True)
        bpy.context.view_layer.objects.active = obj
        mod = obj.modifiers.new(name="_wf_decimate", type="DECIMATE")
        mod.decimate_type = "COLLAPSE"
        mod.ratio = ratio
        mod.use_collapse_triangulate = False
        try:
            mod.delimit = {{"SHARP", "SEAM"}}
        except Exception:
            pass
        bpy.ops.object.modifier_apply(modifier=mod.name)

    # Convert coplanar / gentle triangles to clean quads while protecting sharp creases & holes
    bm = bmesh.new()
    bm.from_mesh(obj.data)
    bm.faces.ensure_lookup_table()
    tris_faces = [f for f in bm.faces if len(f.verts) == 3]
    if tris_faces:
        bmesh.ops.join_triangles(
            bm,
            faces=tris_faces,
            cmp_seam=True,
            cmp_sharp=True,
            cmp_uvs=False,
            cmp_materials=True,
            angle_face_threshold=math.radians(32.0),
            angle_shape_threshold=math.radians(48.0),
        )
    # Remove any accidental n-gons > 4
    ngons = [f for f in bm.faces if len(f.verts) > 4]
    if ngons:
        bmesh.ops.triangulate(bm, faces=ngons, quad_method="BEAUTY", ngon_method="BEAUTY")
    bmesh.ops.recalc_face_normals(bm, faces=bm.faces[:])
    bm.to_mesh(obj.data)
    bm.free()
    for p in obj.data.polygons:
        p.use_smooth = True
    obj.data.update()

    # Light shrinkwrap projection back onto HIGH to keep exact surface accuracy
    try:
        bpy.ops.object.select_all(action="DESELECT")
        obj.select_set(True)
        bpy.context.view_layer.objects.active = obj
        sw = obj.modifiers.new(name="_wf_shrink", type="SHRINKWRAP")
        sw.wrap_method = "NEAREST_SURFACEPOINT"
        sw.target = high_obj
        bpy.ops.object.modifier_apply(modifier=sw.name)
    except Exception:
        pass
    return {{
        "engine": "decimate_quads_preserve_holes",
        "tris_after": _count_tris(obj),
        "quad_rate": _quad_rate(obj),
    }}


def _retopo_with_silhouette_guard(high_obj, name, target_tris, unit_scale="meters", min_retention=0.95):
    """Clone HIGH -> sanitize -> retopo_organic -> verify >=95% silhouette retention (fallback if violated)."""
    low_obj = _clone_object(high_obj, name)
    # Clear source materials on LOW before retopo (will get baked PBR material)
    low_obj.data.materials.clear()

    # Keep fill_small_holes_max_sides conservative (16) so trigger guards / barrel bores are NEVER closed
    san_info = mesh_sanitize.sanitize_mesh_for_retopo(
        low_obj,
        strip_floating_ratio=0.005,
        repair_non_manifold=True,
        fill_small_holes_max_sides=16,
    )
    sanitized_backup = _clone_object(low_obj, f"_wf_san_bak_{{name}}")
    sanitized_backup.hide_viewport = True
    sanitized_backup.hide_render = True

    retopo_engine = "retopo_organic"
    retopo_detail = {{}}
    cur_tris = _count_tris(low_obj)

    if cur_tris <= int(target_tris * 1.05) and cur_tris <= 20000 and _quad_rate(low_obj) >= 0.75:
        retopo_engine = "sanitized_clean_quads"
        retopo_detail = {{"note": "Already within game budget with clean quads"}}
    else:
        try:
            r_res = retopo_organic.retopo_organic(
                low_obj,
                high_obj,
                target_tris=int(target_tris),
                symmetry="auto",
                unit_scale=unit_scale,
                triangulate=False,
            )
            retopo_detail = {{"ok": True, "tris_after": _count_tris(low_obj), "raw": str(r_res.get("status", "ok"))}}
        except Exception as exc:
            retopo_detail = {{"ok": False, "error": str(exc)}}
            # Revert to sanitized backup for hole-preserving fallback
            low_obj.data = sanitized_backup.data.copy()
            retopo_engine = "decimate_quads_preserve_holes"
            retopo_detail["fallback"] = _decimate_preserve_holes_retopo(low_obj, high_obj, target_tris)

    sil_ret, sil_views = compute_silhouette_retention(high_obj, low_obj)
    if sil_ret < float(min_retention) or _count_tris(low_obj) < 12:
        # Silhouette or hole retention violated -> revert to sanitized backup and run hole-preserving retopo
        old_data = low_obj.data
        low_obj.data = sanitized_backup.data.copy()
        if old_data and old_data.users == 0:
            bpy.data.meshes.remove(old_data)
        fb = _decimate_preserve_holes_retopo(low_obj, high_obj, target_tris)
        sil_ret, sil_views = compute_silhouette_retention(high_obj, low_obj)
        retopo_engine = "decimate_quads_preserve_holes"
        retopo_detail["silhouette_guard_triggered"] = True
        retopo_detail["fallback"] = fb

    # Clean up temporary sanitized backup
    bak_mesh = sanitized_backup.data
    bpy.data.objects.remove(sanitized_backup, do_unlink=True)
    if bak_mesh and bak_mesh.users == 0:
        bpy.data.meshes.remove(bak_mesh)

    return low_obj, {{
        "sanitize": {{"tris_after": int(san_info.get("tris_after", 0))}},
        "retopo_engine": retopo_engine,
        "retopo_detail": retopo_detail,
        "silhouette_retention": sil_ret,
        "silhouette_views": sil_views,
    }}


def _auto_uv_and_pack(objs, margin=0.02):
    """Run uv_autoseam + clean non-overlapping UV pack on one or more mesh objects."""
    info = {{}}
    for obj in objs:
        hybrid_fabricate.clean_cad_caps_and_seams(obj, sharp_deg=30.0)
        try:
            uv_res = uv_autoseam.auto_place_seams(obj, unwrap=True)
            info[obj.name] = {{"method": "uv_autoseam", "seams": int(uv_res.get("seam_edges", 0))}}
        except Exception as exc:
            if not obj.data.uv_layers:
                obj.data.uv_layers.new(name="UVMap")
            bpy.ops.object.select_all(action="DESELECT")
            obj.select_set(True)
            bpy.context.view_layer.objects.active = obj
            bpy.ops.object.mode_set(mode="EDIT")
            bpy.ops.mesh.select_all(action="SELECT")
            bpy.ops.uv.smart_project(angle_limit=math.radians(66.0), island_margin=float(margin))
            bpy.ops.object.mode_set(mode="OBJECT")
            info[obj.name] = {{"method": "smart_project_fallback", "note": str(exc)}}

        if not obj.data.uv_layers or len(obj.data.uv_layers.active.data) == 0:
            obj.data.uv_layers.new(name="UVMap")
            bpy.ops.object.select_all(action="DESELECT")
            obj.select_set(True)
            bpy.context.view_layer.objects.active = obj
            bpy.ops.object.mode_set(mode="EDIT")
            bpy.ops.mesh.select_all(action="SELECT")
            bpy.ops.uv.smart_project(angle_limit=math.radians(66.0), island_margin=float(margin))
            bpy.ops.object.mode_set(mode="OBJECT")

    # Pack all islands cleanly into [0, 1] with margin (unified across all objs when multiple)
    bpy.ops.object.select_all(action="DESELECT")
    for obj in objs:
        obj.select_set(True)
    bpy.context.view_layer.objects.active = objs[0]
    try:
        bpy.ops.object.mode_set(mode="EDIT")
        bpy.ops.mesh.select_all(action="SELECT")
        bpy.ops.uv.select_all(action="SELECT")
        bpy.ops.uv.pack_islands(rotate=True, margin=float(margin))
        bpy.ops.object.mode_set(mode="OBJECT")
    except Exception:
        if bpy.context.mode != "OBJECT":
            bpy.ops.object.mode_set(mode="OBJECT")
    return info


def _bbox_diag(objs):
    pts = []
    for o in objs:
        mw = o.matrix_world
        for c in o.bound_box:
            pts.append(mw @ Vector(c))
    if not pts:
        return 1.0
    lo = Vector((min(p.x for p in pts), min(p.y for p in pts), min(p.z for p in pts)))
    hi = Vector((max(p.x for p in pts), max(p.y for p in pts), max(p.z for p in pts)))
    return max(float((hi - lo).length), 1e-4)


def _setup_bake_target_material(obj, img):
    mat = bpy.data.materials.get("_wf_BakeTargetMat")
    if mat is None:
        mat = bpy.data.materials.new(name="_wf_BakeTargetMat")
        mat.use_nodes = True
    nt = mat.node_tree
    nt.nodes.clear()
    out = nt.nodes.new("ShaderNodeOutputMaterial")
    bsdf = nt.nodes.new("ShaderNodeBsdfPrincipled")
    tex = nt.nodes.new("ShaderNodeTexImage")
    tex.image = img
    tex.select = True
    nt.nodes.active = tex
    nt.links.new(bsdf.outputs["BSDF"], out.inputs["Surface"])
    obj.data.materials.clear()
    obj.data.materials.append(mat)
    return mat


def _ensure_high_has_principled(high_obj, fallback_color=(0.58, 0.60, 0.63, 1.0), metallic=0.15, roughness=0.45):
    if len(high_obj.data.materials) == 0:
        mat = bpy.data.materials.new(name=f"_wf_HighDefault_{{high_obj.name}}")
        mat.use_nodes = True
        bsdf = next((n for n in mat.node_tree.nodes if n.type == "BSDF_PRINCIPLED"), None)
        if bsdf is not None:
            bsdf.inputs["Base Color"].default_value = fallback_color
            bsdf.inputs["Metallic"].default_value = metallic
            bsdf.inputs["Roughness"].default_value = roughness
        high_obj.data.materials.append(mat)


def _reroute_high_materials_for_channel(high_objs, channel):
    """Temporarily route Base Color / Roughness / Metallic -> Emission so Cycles EMIT bakes exact PBR values."""
    saved = []
    seen = set()
    for ho in high_objs:
        _ensure_high_has_principled(ho)
        for mat in ho.data.materials:
            if mat is None or mat.name in seen:
                continue
            seen.add(mat.name)
            if not mat.use_nodes or not mat.node_tree:
                mat.use_nodes = True
            nt = mat.node_tree
            out_node = next((n for n in nt.nodes if n.type == "OUTPUT_MATERIAL" and n.is_active_output), None)
            if out_node is None:
                out_node = next((n for n in nt.nodes if n.type == "OUTPUT_MATERIAL"), None)
            if out_node is None:
                out_node = nt.nodes.new("ShaderNodeOutputMaterial")
            bsdf = next((n for n in nt.nodes if n.type == "BSDF_PRINCIPLED"), None)
            surf_in = out_node.inputs["Surface"]
            orig_from = surf_in.links[0].from_socket if surf_in.is_linked else None
            em = nt.nodes.new("ShaderNodeEmission")
            em.inputs["Strength"].default_value = 1.0

            if bsdf is not None:
                if channel == "albedo":
                    inp = bsdf.inputs.get("Base Color")
                    if inp is not None and inp.is_linked:
                        nt.links.new(inp.links[0].from_socket, em.inputs["Color"])
                    elif inp is not None:
                        em.inputs["Color"].default_value = tuple(inp.default_value)
                elif channel == "roughness":
                    inp = bsdf.inputs.get("Roughness")
                    if inp is not None and inp.is_linked:
                        nt.links.new(inp.links[0].from_socket, em.inputs["Color"])
                    elif inp is not None:
                        v = float(inp.default_value)
                        em.inputs["Color"].default_value = (v, v, v, 1.0)
                elif channel == "metallic":
                    inp = bsdf.inputs.get("Metallic")
                    if inp is not None and inp.is_linked:
                        nt.links.new(inp.links[0].from_socket, em.inputs["Color"])
                    elif inp is not None:
                        v = float(inp.default_value)
                        em.inputs["Color"].default_value = (v, v, v, 1.0)
            else:
                val = 0.5 if channel != "metallic" else 0.0
                em.inputs["Color"].default_value = (val, val, val, 1.0)

            for lk in list(surf_in.links):
                nt.links.remove(lk)
            nt.links.new(em.outputs["Emission"], surf_in)
            saved.append((nt, out_node, orig_from, em))
    return saved


def _restore_high_materials(saved):
    for nt, out_node, orig_from, em in saved:
        surf_in = out_node.inputs["Surface"]
        for lk in list(surf_in.links):
            nt.links.remove(lk)
        if orig_from is not None:
            nt.links.new(orig_from, surf_in)
        if em.name in nt.nodes:
            nt.nodes.remove(em)


def bake_high_to_low_pbr(
    high_objs,
    low_obj,
    out_dir_2048,
    name,
    tex=2048,
    samples=16,
    channels=("albedo", "normal", "roughness", "metallic", "ao"),
    unit_scale="meters",
):
    """High-to-Low Cycles CPU bake (5 PBR channels) with cage / tuned ray distance."""
    os.makedirs(out_dir_2048, exist_ok=True)
    sc = bpy.context.scene
    pad = int(bake_cage.mip_safe_padding(tex))
    diag = _bbox_diag([low_obj] + list(high_objs))

    # Attempt clean cage build when there is a 1:1 high->low pair
    cage_obj = None
    if len(high_objs) == 1:
        try:
            cage_res = bake_cage.build_bake_cage(low_obj, high_objs[0], unit_scale=unit_scale)
            cand = cage_res.get("cage") if isinstance(cage_res, dict) else cage_res
            if cand is not None and getattr(cand, "type", None) == "MESH":
                cand.name = f"_wf_CAGE_{{name}}"
                cand.hide_render = True
                cand.hide_viewport = True
                cage_obj = cand
        except Exception:
            cage_obj = None

    prev_engine = sc.render.engine
    prev_samples = sc.cycles.samples
    prev_denoise = sc.cycles.use_denoising
    prev_vt = sc.view_settings.view_transform

    sc.render.engine = "CYCLES"
    sc.cycles.device = "CPU"
    sc.cycles.samples = int(samples)
    sc.cycles.use_denoising = False
    sc.view_settings.view_transform = "Standard"

    bk = sc.render.bake
    bk.use_selected_to_active = True
    bk.margin = pad
    bk.margin_type = "ADJACENT_FACES"
    bk.normal_space = "TANGENT"
    bk.normal_r = "POS_X"
    bk.normal_g = "POS_Y"
    bk.normal_b = "POS_Z"
    bk.use_clear = True
    if cage_obj is not None:
        bk.use_cage = True
        bk.cage_object = cage_obj
        bk.max_ray_distance = 0.0
    else:
        bk.use_cage = True
        bk.cage_object = None
        bk.cage_extrusion = max(diag * 0.015, 0.002)
        bk.max_ray_distance = max(diag * 0.04, 0.008)

    for ho in high_objs:
        ho.hide_viewport = False
        ho.hide_render = False
    low_obj.hide_viewport = False
    low_obj.hide_render = False

    paths = {{}}
    try:
        for ch in channels:
            img = bpy.data.images.new(f"_wf_bake_{{name}}_{{ch}}", int(tex), int(tex), alpha=False)
            img.colorspace_settings.name = "sRGB" if ch == "albedo" else "Non-Color"
            _setup_bake_target_material(low_obj, img)

            saved_mats = None
            try:
                if ch in ("albedo", "roughness", "metallic"):
                    saved_mats = _reroute_high_materials_for_channel(high_objs, ch)
                    bake_type = "EMIT"
                elif ch == "normal":
                    bake_type = "NORMAL"
                elif ch == "ao":
                    bake_type = "AO"
                else:
                    continue

                bpy.ops.object.select_all(action="DESELECT")
                for ho in high_objs:
                    ho.select_set(True)
                low_obj.select_set(True)
                bpy.context.view_layer.objects.active = low_obj

                with bpy.context.temp_override(
                    object=low_obj,
                    active_object=low_obj,
                    selected_objects=list(high_objs) + [low_obj],
                ):
                    bpy.ops.object.bake(type=bake_type)

                out_path = os.path.join(out_dir_2048, f"{{ch}}.png")
                img.filepath_raw = out_path
                img.file_format = "PNG"
                img.save()
                paths[ch] = os.path.abspath(out_path)
            finally:
                if saved_mats is not None:
                    _restore_high_materials(saved_mats)
                if img.name in bpy.data.images:
                    bpy.data.images.remove(img)
    finally:
        sc.render.engine = prev_engine
        sc.cycles.samples = prev_samples
        sc.cycles.use_denoising = prev_denoise
        sc.view_settings.view_transform = prev_vt
        if cage_obj is not None and cage_obj.name in bpy.data.objects:
            cm = cage_obj.data
            bpy.data.objects.remove(cage_obj, do_unlink=True)
            if cm and cm.users == 0:
                bpy.data.meshes.remove(cm)
        tmp_mat = bpy.data.materials.get("_wf_BakeTargetMat")
        if tmp_mat is not None and tmp_mat.users == 0:
            bpy.data.materials.remove(tmp_mat)

    return paths


def wire_baked_pbr_material(obj, name, map_paths):
    """Build a clean glTF/Roblox-compatible Principled BSDF material using the baked PBR textures."""
    mat = bpy.data.materials.new(name=f"{{name}}_PBR")
    mat.use_nodes = True
    nt = mat.node_tree
    nt.nodes.clear()

    out = nt.nodes.new("ShaderNodeOutputMaterial")
    bsdf = nt.nodes.new("ShaderNodeBsdfPrincipled")
    nt.links.new(bsdf.outputs["BSDF"], out.inputs["Surface"])

    def _load(key, cs):
        p = map_paths.get(key)
        if not p or not os.path.isfile(p):
            return None
        img = bpy.data.images.load(p, check_existing=True)
        img.colorspace_settings.name = cs
        tex = nt.nodes.new("ShaderNodeTexImage")
        tex.image = img
        return tex

    t_alb = _load("albedo", "sRGB")
    t_met = _load("metallic", "Non-Color")
    t_rgh = _load("roughness", "Non-Color")
    t_nrm = _load("normal", "Non-Color")
    t_ao = _load("ao", "Non-Color")

    if t_alb is not None:
        nt.links.new(t_alb.outputs["Color"], bsdf.inputs["Base Color"])
    if t_ao is not None:
        t_ao.name = "AO_Map"
        t_ao.label = "AO"

    if t_met is not None:
        nt.links.new(t_met.outputs["Color"], bsdf.inputs["Metallic"])
    if t_rgh is not None:
        nt.links.new(t_rgh.outputs["Color"], bsdf.inputs["Roughness"])
    if t_nrm is not None:
        nmap = nt.nodes.new("ShaderNodeNormalMap")
        nt.links.new(t_nrm.outputs["Color"], nmap.inputs["Color"])
        nt.links.new(nmap.outputs["Normal"], bsdf.inputs["Normal"])

    obj.data.materials.clear()
    obj.data.materials.append(mat)
    return mat


def run_audits_and_lods(game_objs, out_dir, name, profile="hardsurface", unit_scale="meters", ref_rgba_path=None, build_lods=True):
    """Run topo_audit, craft_audit (passing ref_rgba_path if supported), and lod_chain."""
    topo_res = {{}}
    for o in game_objs:
        try:
            topo_res[o.name] = topo_audit.audit_object(o, profile=profile, unit_scale=unit_scale)
        except Exception as exc:
            topo_res[o.name] = {{"pass": False, "error": str(exc)}}

    craft_res = {{}}
    try:
        ca_sig = inspect.signature(craft_audit.audit_asset_craft)
        ca_kwargs = {{"unit_scale": unit_scale, "profile": profile}}
        if ref_rgba_path and "ref_rgba_path" in ca_sig.parameters:
            ca_kwargs["ref_rgba_path"] = ref_rgba_path
        craft_res = craft_audit.audit_asset_craft(game_objs, **ca_kwargs)
    except Exception as exc:
        craft_res = {{"ok": False, "error": str(exc)}}

    lod_res = {{}}
    if build_lods:
        for o in game_objs:
            try:
                lres = lod_chain.build_lod_chain(
                    o,
                    tier="hero",
                    unit_scale=unit_scale,
                    export_glb=False,
                    link_to_scene=True,
                )
                # Keep LOD0 duplicate removed and LOD1..3 hidden (viewport+render) so export3d_cli
                # selects clean visible LOD0 cleanly without hidden-object selection errors
                obj_map = lres.get("objects") or {{}}
                for lvl_key, lod_o in list(obj_map.items()):
                    if lod_o is None or lod_o is o:
                        continue
                    if lvl_key == "LOD0":
                        d_me = lod_o.data
                        bpy.data.objects.remove(lod_o, do_unlink=True)
                        if d_me and d_me.users == 0:
                            bpy.data.meshes.remove(d_me)
                    else:
                        lod_o.hide_viewport = True
                        lod_o.hide_render = True
                lod_res[o.name] = {{
                    "base_tris": lres.get("base_tris"),
                    "levels": lres.get("levels"),
                    "all_pass_screen_error": lres.get("all_pass_screen_error"),
                }}
            except Exception as exc:
                lod_res[o.name] = {{"ok": False, "error": str(exc)}}

    return topo_res, craft_res, lod_res


def _save_blend_and_glb(game_objs, hidden_objs, blend_path, glb_path):
    for ho in hidden_objs:
        ho.hide_viewport = True
        ho.hide_render = True
    try:
        bpy.ops.file.pack_all()
    except Exception:
        pass
    bpy.ops.wm.save_as_mainfile(filepath=blend_path)

    bpy.ops.object.select_all(action="DESELECT")
    for o in game_objs:
        o.hide_viewport = False
        o.hide_render = False
        o.select_set(True)
    bpy.context.view_layer.objects.active = game_objs[0]
    bpy.ops.export_scene.gltf(
        filepath=glb_path,
        export_format="GLB",
        use_selection=True,
        export_apply=True,
        export_materials="EXPORT",
    )


def _apply_anchor_transform(sculpt_objs, cad_objs, anchor_spec):
    """Scale, rotate, and seat sculpted part(s) onto CAD part(s) at millimeter anchor bounds."""
    spec = anchor_spec or {{}}
    # 1. Scale sculpt to requested millimeter target dimensions if specified
    target_mm = spec.get("sculpt_target_mm")
    if target_mm is not None:
        pts = []
        for o in sculpt_objs:
            mw = o.matrix_world
            for c in o.bound_box:
                pts.append(mw @ Vector(c))
        if pts:
            cur = Vector((
                max(p.x for p in pts) - min(p.x for p in pts),
                max(p.y for p in pts) - min(p.y for p in pts),
                max(p.z for p in pts) - min(p.z for p in pts),
            ))
            if isinstance(target_mm, (int, float)):
                cur_max = max(cur.x, cur.y, cur.z, 1e-6)
                sf = (float(target_mm) * 0.001) / cur_max
                svec = Vector((sf, sf, sf))
            elif isinstance(target_mm, (list, tuple)) and len(target_mm) == 3:
                svec = Vector((
                    (float(target_mm[0]) * 0.001) / max(cur.x, 1e-6) if target_mm[0] else 1.0,
                    (float(target_mm[1]) * 0.001) / max(cur.y, 1e-6) if target_mm[1] else 1.0,
                    (float(target_mm[2]) * 0.001) / max(cur.z, 1e-6) if target_mm[2] else 1.0,
                ))
            else:
                svec = Vector((1.0, 1.0, 1.0))
            for o in sculpt_objs:
                o.scale = Vector((o.scale.x * svec.x, o.scale.y * svec.y, o.scale.z * svec.z))
                bpy.ops.object.select_all(action="DESELECT")
                o.select_set(True)
                bpy.context.view_layer.objects.active = o
                bpy.ops.object.transform_apply(location=False, rotation=False, scale=True)

    # 2. Rotation (degrees)
    rot_deg = spec.get("rotation_deg")
    if isinstance(rot_deg, (list, tuple)) and len(rot_deg) == 3:
        eul = Euler([math.radians(float(a)) for a in rot_deg], "XYZ")
        for o in sculpt_objs:
            o.rotation_euler = eul
            bpy.ops.object.select_all(action="DESELECT")
            o.select_set(True)
            bpy.context.view_layer.objects.active = o
            bpy.ops.object.transform_apply(location=False, rotation=True, scale=False)

    # 3. Millimeter offset relative to CAD center / anchor
    offset_mm = spec.get("offset_mm") or [0.0, 0.0, 0.0]
    cad_pts = [o.matrix_world @ Vector(c) for o in cad_objs for c in o.bound_box]
    sc_pts = [o.matrix_world @ Vector(c) for o in sculpt_objs for c in o.bound_box]
    if cad_pts and sc_pts:
        cad_center = sum(cad_pts, Vector((0.0, 0.0, 0.0))) / float(len(cad_pts))
        sc_center = sum(sc_pts, Vector((0.0, 0.0, 0.0))) / float(len(sc_pts))
        shift = (cad_center - sc_center) + Vector(tuple(float(v) * 0.001 for v in offset_mm))
        for o in sculpt_objs:
            o.location = o.location + shift
    bpy.context.view_layer.update()


# ---------------------------------------------------------------------------
# Main Mode Dispatch
# ---------------------------------------------------------------------------
t_start = time.time()
bpy.ops.wm.read_factory_settings(use_empty=True)
bpy.context.scene.unit_settings.system = "METRIC"
bpy.context.scene.unit_settings.scale_length = 1.0

mode = CFG["mode"]
out_dir = CFG["out_dir"]
name = CFG["name"]
target_tris = int(CFG.get("target_tris", 14000))
bake_res = int(CFG.get("bake_res", 2048))
bake_samples = int(CFG.get("bake_samples", 16))
build_lods = bool(CFG.get("build_lods", True))
ref_rgba_path = CFG.get("ref_rgba_path")
preset = str(CFG.get("preset", "anodized_gunmetal"))
os.makedirs(out_dir, exist_ok=True)
tex_2048_dir = os.path.join(out_dir, "textures_2048")

if mode == "trellis":
    raw_glb = CFG["raw_glb"]
    consolidate = bool(CFG.get("consolidate_parts", True))
    high_objs = _import_mesh_file(raw_glb, f"_wf_HIGH_{{name}}", consolidate=consolidate)
    high_obj = high_objs[0]
    if len(high_objs) > 1:
        # Keep separate parts if requested; retopo each proportionally
        total_raw = sum(_count_tris(h) for h in high_objs)
        low_objs = []
        sil_rets = []
        retopo_infos = []
        for idx, ho in enumerate(high_objs):
            share = max(256, int(round(target_tris * (_count_tris(ho) / max(total_raw, 1)))))
            lo, rinfo = _retopo_with_silhouette_guard(ho, f"{{name}}_part{{idx}}", share, unit_scale="meters")
            low_objs.append(lo)
            sil_rets.append(rinfo["silhouette_retention"])
            retopo_infos.append(rinfo)
        _auto_uv_and_pack(low_objs, margin=0.02)
        # Join into single unified low mesh for unified bake if desired, or bake per part
        bpy.ops.object.select_all(action="DESELECT")
        for lo in low_objs:
            lo.select_set(True)
        bpy.context.view_layer.objects.active = low_objs[0]
        bpy.ops.object.join()
        low_obj = bpy.context.active_object
        low_obj.name = name
        sil_ret = round(sum(sil_rets) / max(len(sil_rets), 1), 4)
        retopo_info = {{"parts": retopo_infos, "silhouette_retention": sil_ret, "retopo_engine": retopo_infos[0]["retopo_engine"]}}
    else:
        total_raw = _count_tris(high_obj)
        low_obj, retopo_info = _retopo_with_silhouette_guard(high_obj, name, target_tris, unit_scale="meters")
        _auto_uv_and_pack([low_obj], margin=0.02)

    bake_paths = bake_high_to_low_pbr(
        high_objs,
        low_obj,
        tex_2048_dir,
        name,
        tex=bake_res,
        samples=bake_samples,
        unit_scale="meters",
    )
    wire_baked_pbr_material(low_obj, name, bake_paths)

    topo_res, craft_res, lod_res = run_audits_and_lods(
        [low_obj],
        out_dir,
        name,
        profile="organic",
        unit_scale="meters",
        ref_rgba_path=ref_rgba_path,
        build_lods=build_lods,
    )

    blend_path = os.path.join(out_dir, f"{{name}}.blend")
    glb_path = os.path.join(out_dir, f"{{name}}.glb")
    _save_blend_and_glb([low_obj], high_objs, blend_path, glb_path)

    result = {{
        "ok": True,
        "mode": "trellis",
        "raw_tris": int(total_raw),
        "game_tris": _count_tris(low_obj),
        "quad_rate": _quad_rate(low_obj),
        "silhouette_retention": retopo_info["silhouette_retention"],
        "retopo_engine": retopo_info["retopo_engine"],
        "retopo_info": retopo_info,
        "bake_maps_2048": bake_paths,
        "topo_audit": topo_res,
        "craft_audit": craft_res,
        "lod_chain": lod_res,
        "blend_path": os.path.abspath(blend_path),
        "glb_path": os.path.abspath(glb_path),
        "blender_seconds": round(time.time() - t_start, 2),
    }}

elif mode == "cad":
    high_npz = CFG["high_npz"]
    low_npz = CFG["low_npz"]
    low_meta_path = CFG.get("low_meta")

    high_obj = _import_cad_npz(high_npz, f"_wf_HIGH_{{name}}")
    low_obj = _import_cad_npz(low_npz, name)
    raw_tris = _count_tris(high_obj)

    low_meta = cad_retopo.load_brep_metadata(low_meta_path) if low_meta_path and os.path.isfile(low_meta_path) else None
    retopo_info = {{}}
    try:
        r_res = cad_retopo.retopo_cad(low_obj, meta=low_meta, unit_scale="meters", add_bevel_hierarchy=False)
        retopo_info = {{"engine": "cad_retopo", "ok": True, "summary": str(r_res.get("metadata_source", "brep"))}}
    except Exception as exc:
        hybrid_fabricate.clean_cad_caps_and_seams(low_obj, sharp_deg=30.0)
        retopo_info = {{"engine": "clean_cad_caps_fallback", "ok": True, "note": str(exc)}}

    if _count_tris(low_obj) > int(target_tris * 1.15):
        retopo_info["budget_trim"] = _decimate_preserve_holes_retopo(low_obj, high_obj, target_tris)

    _auto_uv_and_pack([low_obj], margin=0.02)

    # Cage-based High-to-Low normal / AO / curvature bake
    os.makedirs(tex_2048_dir, exist_ok=True)
    cage_obj = None
    try:
        cage_res = bake_cage.build_bake_cage(low_obj, high_obj, unit_scale="meters")
        cage_obj = cage_res.get("cage") if isinstance(cage_res, dict) else cage_res
        if cage_obj is not None:
            cage_obj.name = f"_wf_CAGE_{{name}}"
            cage_obj.hide_render = True
            cage_obj.hide_viewport = True
    except Exception:
        cage_obj = None

    baked_channels = {{}}
    if cage_obj is not None:
        bm_res = bake_cage.bake_maps(
            high_obj,
            low_obj,
            cage_obj,
            tex_2048_dir,
            name,
            tex=bake_res,
            samples=bake_samples,
            maps=("normal", "ao", "curvature"),
        )
        baked_channels = bm_res.get("paths") or {{}}
        cm = cage_obj.data
        bpy.data.objects.remove(cage_obj, do_unlink=True)
        if cm and cm.users == 0:
            bpy.data.meshes.remove(cm)
    else:
        baked_channels = bake_high_to_low_pbr(
            [high_obj],
            low_obj,
            tex_2048_dir,
            name,
            tex=bake_res,
            samples=bake_samples,
            channels=("normal", "ao"),
            unit_scale="meters",
        )

    # Smart PBR v4 map synthesis & material application
    pbr_paths = dict(baked_channels)
    try:
        smart_maps = pbr_smart_materials.compose_smart_pbr_maps(preset, baked_channels, wear=0.28, grime=0.20, seed=42)
        saved_pbr = pbr_smart_materials.save_smart_pbr_set(smart_maps, tex_2048_dir, name, engine="all")
        # Flatten engine-nested output dicts (save_smart_pbr_set returns e.g. {{"roblox": {{...}}, ...}})
        flat_saved = {{}}
        if isinstance(saved_pbr, dict):
            for k, v in saved_pbr.items():
                if isinstance(v, dict):
                    if k == "roblox":
                        flat_saved.update(v)
                    else:
                        for sk, sv in v.items():
                            flat_saved.setdefault(sk, sv)
                else:
                    flat_saved[k] = v
        # Normalize canonical map keys (albedo, normal, roughness, metallic, ao)
        for k_src, k_dst in (
            ("albedo", "albedo"),
            ("base_color", "albedo"),
            ("normal", "normal"),
            ("normal_gl", "normal"),
            ("roughness", "roughness"),
            ("metallic", "metallic"),
            ("metalness", "metallic"),
            ("ao", "ao"),
        ):
            val = flat_saved.get(k_src)
            if val and os.path.isfile(str(val)):
                pbr_paths[k_dst] = os.path.abspath(str(val))
        wire_baked_pbr_material(low_obj, name, pbr_paths)
    except Exception as exc:
        retopo_info["smart_pbr_note"] = str(exc)
        wire_baked_pbr_material(low_obj, name, pbr_paths)

    sil_ret, _ = compute_silhouette_retention(high_obj, low_obj)
    topo_res, craft_res, lod_res = run_audits_and_lods(
        [low_obj],
        out_dir,
        name,
        profile="hardsurface",
        unit_scale="meters",
        ref_rgba_path=ref_rgba_path,
        build_lods=build_lods,
    )

    blend_path = os.path.join(out_dir, f"{{name}}.blend")
    glb_path = os.path.join(out_dir, f"{{name}}.glb")
    _save_blend_and_glb([low_obj], [high_obj], blend_path, glb_path)

    result = {{
        "ok": True,
        "mode": "cad",
        "raw_tris": int(raw_tris),
        "game_tris": _count_tris(low_obj),
        "quad_rate": _quad_rate(low_obj),
        "silhouette_retention": sil_ret,
        "retopo_engine": retopo_info.get("engine", "cad_retopo"),
        "retopo_info": retopo_info,
        "bake_maps_2048": pbr_paths,
        "topo_audit": topo_res,
        "craft_audit": craft_res,
        "lod_chain": lod_res,
        "blend_path": os.path.abspath(blend_path),
        "glb_path": os.path.abspath(glb_path),
        "blender_seconds": round(time.time() - t_start, 2),
    }}

elif mode == "hybrid":
    # 1. Load CAD part(s)
    cad_high_objs = []
    cad_low_objs = []
    if CFG.get("cad_high_npz"):
        ch = _import_cad_npz(CFG["cad_high_npz"], f"_wf_HIGH_{{name}}_cad")
        cl = _import_cad_npz(CFG["cad_low_npz"], f"{{name}}_cad")
        low_meta_path = CFG.get("cad_low_meta")
        low_meta = cad_retopo.load_brep_metadata(low_meta_path) if low_meta_path and os.path.isfile(low_meta_path) else None
        try:
            cad_retopo.retopo_cad(cl, meta=low_meta, unit_scale="meters", add_bevel_hierarchy=False)
        except Exception:
            hybrid_fabricate.clean_cad_caps_and_seams(cl, sharp_deg=30.0)
        # Give CAD HIGH a crisp Smart PBR shader so the unified bake captures CAD steel/metal!
        try:
            pbr_smart_materials.apply_smart_material(ch, preset=preset, name=f"_wf_CADHigh_{{name}}")
        except Exception:
            _ensure_high_has_principled(ch, fallback_color=(0.68, 0.70, 0.74, 1.0), metallic=0.88, roughness=0.28)
        cad_high_objs.append(ch)
        cad_low_objs.append(cl)
    else:
        imported_cad = _import_mesh_file(CFG["cad_file"], f"{{name}}_cad", consolidate=True)
        for idx, obj in enumerate(imported_cad):
            ch = _clone_object(obj, f"_wf_HIGH_{{name}}_cad_{{idx}}")
            _ensure_high_has_principled(ch, fallback_color=(0.68, 0.70, 0.74, 1.0), metallic=0.88, roughness=0.28)
            hybrid_fabricate.clean_cad_caps_and_seams(obj, sharp_deg=30.0)
            cad_high_objs.append(ch)
            cad_low_objs.append(obj)

    # 2. Load TRELLIS.2 sculpted part(s)
    sculpt_high_objs = _import_mesh_file(CFG["sculpt_glb"], f"_wf_HIGH_{{name}}_sculpt", consolidate=True)
    sculpt_high = sculpt_high_objs[0]

    # Align sculpted HIGH to CAD at millimeter anchor_spec BEFORE cloning/retopo
    anchor_spec = CFG.get("anchor_spec") or {{}}
    _apply_anchor_transform([sculpt_high], cad_low_objs, anchor_spec)

    # Budget split between CAD and sculpted parts
    cad_tris = sum(_count_tris(o) for o in cad_low_objs)
    sculpt_budget = max(1000, target_tris - cad_tris)
    sculpt_low, retopo_info = _retopo_with_silhouette_guard(
        sculpt_high, f"{{name}}_sculpt", sculpt_budget, unit_scale="meters"
    )

    # Exact BVH datum seating (zero gap / zero clip) -> apply identical delta to sculpt_high!
    seat_info = {{}}
    try:
        before_loc = sculpt_low.location.copy()
        seat_info = hybrid_fabricate.seat_part_on_datum(
            sculpt_low,
            cad_low_objs[0],
            axis=str(anchor_spec.get("seat_axis", "Z")),
            direction=str(anchor_spec.get("seat_direction", "-")),
            clearance_mm=float(anchor_spec.get("clearance_mm", 0.0)),
            unit_scale="meters",
        )
        delta_loc = sculpt_low.location - before_loc
        sculpt_high.location = sculpt_high.location + delta_loc
        bpy.context.view_layer.update()
    except Exception as exc:
        seat_info = {{"seated_ok": False, "error": str(exc)}}

    # Texel density match + contact seam AO attributes + unified UV pack
    all_low = cad_low_objs + [sculpt_low]
    all_high = cad_high_objs + [sculpt_high]
    _auto_uv_and_pack(all_low, margin=0.02)
    texel_info = {{}}
    seam_ao_info = {{}}
    try:
        texel_info = hybrid_fabricate.match_hybrid_texel_density(
            cad_low_objs, [sculpt_low], target_res=bake_res, unit_scale="meters"
        )
        seam_ao_info = hybrid_fabricate.blend_contact_seam_normals_and_ao(
            cad_low_objs, [sculpt_low], unit_scale="meters"
        )
    except Exception as exc:
        texel_info = {{"ok": False, "error": str(exc)}}

    # Re-pack unified UV atlas cleanly after texel equalization and join into unified game mesh
    bpy.ops.object.select_all(action="DESELECT")
    for o in all_low:
        o.select_set(True)
    bpy.context.view_layer.objects.active = all_low[0]
    if len(all_low) > 1:
        bpy.ops.object.join()
    unified_low = bpy.context.active_object
    unified_low.name = name
    _auto_uv_and_pack([unified_low], margin=0.02)

    raw_tris = sum(_count_tris(h) for h in all_high)
    bake_paths = bake_high_to_low_pbr(
        all_high,
        unified_low,
        tex_2048_dir,
        name,
        tex=bake_res,
        samples=bake_samples,
        unit_scale="meters",
    )
    wire_baked_pbr_material(unified_low, name, bake_paths)

    topo_res, craft_res, lod_res = run_audits_and_lods(
        [unified_low],
        out_dir,
        name,
        profile="hardsurface",
        unit_scale="meters",
        ref_rgba_path=ref_rgba_path,
        build_lods=build_lods,
    )

    blend_path = os.path.join(out_dir, f"{{name}}.blend")
    glb_path = os.path.join(out_dir, f"{{name}}.glb")
    _save_blend_and_glb([unified_low], all_high, blend_path, glb_path)

    result = {{
        "ok": True,
        "mode": "hybrid",
        "raw_tris": int(raw_tris),
        "game_tris": _count_tris(unified_low),
        "quad_rate": _quad_rate(unified_low),
        "silhouette_retention": retopo_info["silhouette_retention"],
        "retopo_engine": retopo_info["retopo_engine"],
        "seat_info": seat_info,
        "texel_info": texel_info,
        "seam_ao_info": seam_ao_info,
        "bake_maps_2048": bake_paths,
        "topo_audit": topo_res,
        "craft_audit": craft_res,
        "lod_chain": lod_res,
        "blend_path": os.path.abspath(blend_path),
        "glb_path": os.path.abspath(glb_path),
        "blender_seconds": round(time.time() - t_start, 2),
    }}
else:
    raise RuntimeError(f"Unknown forge worker mode: {{mode}}")

report_path = os.path.join(out_dir, f"{{name}}_forge_blender.json")
with open(report_path, "w", encoding="utf-8") as fh:
    json.dump(result, fh, indent=2, default=str)
print("WEAPON_FORGE_OK " + json.dumps(result, ensure_ascii=True, default=str), flush=True)
'''


def _run_blender_forge_worker(cfg: dict[str, Any], blender_bin: str | None = None, timeout: int = 1200) -> dict[str, Any]:
    """Execute the headless Blender 5.2 CPU forge worker and parse its JSON result."""
    exe = find_blender_exe(blender_bin)
    if not exe or not os.path.isfile(exe):
        raise RuntimeError("Blender 5.2+ executable not found; install Blender or set BLENDER / KIT_BLENDER")

    with tempfile.TemporaryDirectory(prefix="wf_blender_") as tmp:
        script_path = os.path.join(tmp, "_weapon_forge_worker.py")
        cfg_path = os.path.join(tmp, "_weapon_forge_cfg.json")
        with open(script_path, "w", encoding="utf-8") as fh:
            fh.write(_build_blender_forge_worker_script())
        with open(cfg_path, "w", encoding="utf-8") as fh:
            json.dump(cfg, fh, indent=2)

        proc = subprocess.run(
            [exe, "-b", "--factory-startup", "--python-exit-code", "2", "-P", script_path, "--", cfg_path],
            capture_output=True,
            text=True,
            cwd=REPO,
            timeout=timeout,
            encoding="utf-8",
            errors="replace",
        )
        parsed = _last_json_line(proc.stdout, marker="WEAPON_FORGE_OK ")
        if proc.returncode != 0 or not parsed or not parsed.get("ok"):
            tail = ((proc.stderr or "") + "\n" + (proc.stdout or "")).strip().splitlines()[-15:]
            raise RuntimeError(
                f"weapon_forge Blender worker failed (rc={proc.returncode}): " + " | ".join(tail[-6:])
            )
        return parsed


def _run_export_and_preview(
    blend_path: str,
    glb_path: str,
    out_dir: str,
    name: str,
    engine: str = "roblox",
    blender_bin: str | None = None,
) -> dict[str, Any]:
    """Run export3d_cli (Roblox .rbxmx + .glb / target engine) and preview_viewer.py."""
    timings: dict[str, float] = {}
    export_dir = os.path.join(out_dir, "export")
    os.makedirs(export_dir, exist_ok=True)

    # 1. export3d_cli.py
    t0 = time.time()
    export_cmd = [
        sys.executable,
        EXPORT3D_CLI,
        os.path.abspath(blend_path),
        "--name",
        name,
        "--engine",
        engine,
        "--lods",
        "--unit-scale",
        "meters",
        "--out",
        os.path.abspath(export_dir),
    ]
    if blender_bin:
        export_cmd += ["--blender", blender_bin]
    exp_proc = subprocess.run(
        export_cmd,
        capture_output=True,
        text=True,
        cwd=REPO,
        timeout=600,
        encoding="utf-8",
        errors="replace",
    )
    timings["export_s"] = round(time.time() - t0, 2)
    exp_json = _last_json_line(exp_proc.stdout) or {
        "status": "pass" if exp_proc.returncode == 0 else "fail",
        "returncode": exp_proc.returncode,
    }

    # Discover emitted .rbxmx and .glb under export_dir
    rbxmx_path: str | None = None
    exported_glb: str | None = None
    for root, _dirs, files in os.walk(export_dir):
        for fn in sorted(files):
            low_fn = fn.lower()
            full = os.path.abspath(os.path.join(root, fn))
            if low_fn.endswith(".rbxmx") and rbxmx_path is None:
                rbxmx_path = full
            elif low_fn.endswith(".glb") and exported_glb is None:
                exported_glb = full

    # 2. preview_viewer.py (interactive local preview.html)
    t1 = time.time()
    preview_html = os.path.abspath(os.path.join(out_dir, "preview.html"))
    preview_src = glb_path if os.path.isfile(glb_path) else (exported_glb or blend_path)
    prev_cmd = [
        sys.executable,
        PREVIEW_VIEWER,
        os.path.abspath(preview_src),
        "--out",
        preview_html,
        "--no-open",
    ]
    prev_proc = subprocess.run(
        prev_cmd,
        capture_output=True,
        text=True,
        cwd=REPO,
        timeout=180,
        encoding="utf-8",
        errors="replace",
    )
    timings["preview_s"] = round(time.time() - t1, 2)
    if prev_proc.returncode != 0 or not os.path.isfile(preview_html):
        preview_html = None  # type: ignore[assignment]

    return {
        "export": exp_json,
        "rbxmx_path": rbxmx_path,
        "exported_glb": exported_glb,
        "preview_html": preview_html,
        "timings": timings,
    }


# ---------------------------------------------------------------------------
# 3. Reusable v8 Retopo + High-to-Low Bake Entrypoint (also for hybrid_fabricate)
# ---------------------------------------------------------------------------


def retopo_and_bake_glb(
    raw_glb: str,
    out_dir: str,
    name: str,
    target_tris: int = 14000,
    engine: str = "roblox",
    consolidate_parts: bool = True,
    ref_rgba_path: str | None = None,
    bake_res: int = 2048,
    bake_samples: int = 16,
    run_lods: bool = True,
    run_export: bool = True,
    run_preview: bool = True,
    blender_bin: str | None = None,
) -> dict[str, Any]:
    """Run the 100% CPU Blender 5.2 sanitize -> retopo -> UV -> High-to-Low PBR bake pass on a raw GLB."""
    if not os.path.isfile(raw_glb):
        raise FileNotFoundError(f"Raw GLB not found: {raw_glb}")
    abs_out = os.path.abspath(out_dir)
    os.makedirs(abs_out, exist_ok=True)
    timings: dict[str, float] = {}
    t_total = time.time()

    t0 = time.time()
    worker_res = _run_blender_forge_worker(
        {
            "mode": "trellis",
            "raw_glb": os.path.abspath(raw_glb),
            "out_dir": abs_out,
            "name": name,
            "target_tris": int(target_tris),
            "consolidate_parts": bool(consolidate_parts),
            "ref_rgba_path": os.path.abspath(ref_rgba_path) if ref_rgba_path and os.path.isfile(ref_rgba_path) else None,
            "bake_res": int(bake_res),
            "bake_samples": int(bake_samples),
            "build_lods": bool(run_lods),
        },
        blender_bin=blender_bin,
    )
    timings["blender_pass_s"] = round(time.time() - t0, 2)

    maps_2048 = worker_res.get("bake_maps_2048") or {}
    maps_1024 = _downsample_textures_1024(maps_2048, os.path.join(abs_out, "textures_1024"))

    rbxmx_path = None
    preview_html = None
    export_info: dict[str, Any] = {}
    if run_export or run_preview:
        ep = _run_export_and_preview(
            worker_res["blend_path"],
            worker_res["glb_path"],
            abs_out,
            name,
            engine=engine,
            blender_bin=blender_bin,
        )
        rbxmx_path = ep.get("rbxmx_path")
        preview_html = ep.get("preview_html")
        export_info = ep.get("export") or {}
        timings.update(ep.get("timings") or {})

    timings["total_s"] = round(time.time() - t_total, 2)
    summary = {
        "status": "pass",
        "mode": "trellis",
        "name": name,
        "raw_glb": os.path.abspath(raw_glb),
        "raw_tris": int(worker_res.get("raw_tris", 0)),
        "game_tris": int(worker_res.get("game_tris", 0)),
        "quad_rate": float(worker_res.get("quad_rate", 0.0)),
        "silhouette_retention": float(worker_res.get("silhouette_retention", 0.0)),
        "retopo_engine": worker_res.get("retopo_engine"),
        "bake_maps": {"2048": maps_2048, "1024": maps_1024},
        "topo_audit": worker_res.get("topo_audit") or {},
        "craft_audit": worker_res.get("craft_audit") or {},
        "lod_chain": worker_res.get("lod_chain") or {},
        "blend_path": worker_res.get("blend_path"),
        "glb_path": worker_res.get("glb_path"),
        "rbxmx_path": rbxmx_path,
        "preview_html": preview_html,
        "export": export_info,
        "timings": timings,
    }
    with open(os.path.join(abs_out, f"{name}_summary.json"), "w", encoding="utf-8") as fh:
        json.dump(summary, fh, indent=2, default=str)
    return summary


# ---------------------------------------------------------------------------
# 4. Public Pipeline Entrypoints
# ---------------------------------------------------------------------------


_GLTF_COMP_DTYPE = {
    5120: "i1",  # BYTE
    5121: "u1",  # UNSIGNED_BYTE
    5122: "<i2",  # SHORT
    5123: "<u2",  # UNSIGNED_SHORT
    5125: "<u4",  # UNSIGNED_INT
    5126: "<f4",  # FLOAT
}
_GLTF_TYPE_COMPS = {"SCALAR": 1, "VEC2": 2, "VEC3": 3, "VEC4": 4, "MAT2": 4, "MAT3": 9, "MAT4": 16}


def _load_glb_mesh_arrays(glb_path: str) -> tuple[Any, Any] | None:
    """Pure-Python binary glTF 2.0 (.glb) mesh reader returning `(verts_f64, tris_i64)` or `None`."""
    import numpy as np  # noqa: PLC0415

    if not glb_path or not os.path.isfile(glb_path):
        return None
    try:
        with open(glb_path, "rb") as fh:
            raw = fh.read()
    except OSError:
        return None
    if len(raw) < 20 or raw[:4] != b"glTF":
        return None
    version, _total_len = struct.unpack_from("<II", raw, 4)
    if version != 2:
        return None

    gltf_doc: dict[str, Any] | None = None
    bin_blob = b""
    off = 12
    while off + 8 <= len(raw):
        chunk_len, chunk_type = struct.unpack_from("<II", raw, off)
        off += 8
        if off + chunk_len > len(raw):
            break
        chunk_data = raw[off : off + chunk_len]
        off += chunk_len
        if chunk_type == 0x4E4F534A:  # JSON
            try:
                gltf_doc = json.loads(chunk_data.decode("utf-8"))
            except (UnicodeDecodeError, ValueError):
                return None
        elif chunk_type == 0x004E4942:  # BIN
            bin_blob = chunk_data

    if not isinstance(gltf_doc, dict) or not bin_blob:
        return None
    accessors = gltf_doc.get("accessors") or []
    buffer_views = gltf_doc.get("bufferViews") or []
    meshes = gltf_doc.get("meshes") or []
    if not meshes:
        return None

    def _read_accessor(acc_idx: int) -> Any:
        acc = accessors[int(acc_idx)]
        bv_idx = acc.get("bufferView")
        if bv_idx is None:
            return None
        bv = buffer_views[int(bv_idx)]
        comp_type = int(acc["componentType"])
        acc_type = str(acc["type"])
        count = int(acc["count"])
        dtype_str = _GLTF_COMP_DTYPE.get(comp_type)
        ncomp = _GLTF_TYPE_COMPS.get(acc_type)
        if not dtype_str or not ncomp:
            return None
        dt = np.dtype(dtype_str)
        elem_size = dt.itemsize * ncomp
        start = int(bv.get("byteOffset", 0)) + int(acc.get("byteOffset", 0))
        stride = int(bv.get("byteStride") or elem_size)
        if stride == elem_size:
            arr = np.frombuffer(bin_blob, dtype=dt, count=count * ncomp, offset=start)
            return arr.reshape((count, ncomp)) if ncomp > 1 else arr.reshape((count,))
        out = np.empty((count, ncomp), dtype=dt)
        for i in range(count):
            pos = start + i * stride
            out[i] = np.frombuffer(bin_blob, dtype=dt, count=ncomp, offset=pos)
        return out if ncomp > 1 else out.reshape((count,))

    all_verts = []
    all_tris = []
    v_offset = 0
    for mesh in meshes:
        for prim in mesh.get("primitives") or []:
            if int(prim.get("mode", 4)) != 4:  # TRIANGLES only
                continue
            pos_idx = (prim.get("attributes") or {}).get("POSITION")
            if pos_idx is None:
                continue
            pos = _read_accessor(pos_idx)
            if pos is None or len(pos) == 0:
                continue
            pos_f = np.asarray(pos, dtype=np.float64).reshape(-1, 3)
            idx_acc = prim.get("indices")
            if idx_acc is not None:
                idx_arr = _read_accessor(idx_acc)
                if idx_arr is None or len(idx_arr) < 3:
                    continue
                idx_flat = np.asarray(idx_arr, dtype=np.int64).reshape(-1)
            else:
                idx_flat = np.arange(len(pos_f), dtype=np.int64)
            usable = (len(idx_flat) // 3) * 3
            if usable < 3:
                continue
            tri_arr = idx_flat[:usable].reshape(-1, 3) + v_offset
            all_verts.append(pos_f)
            all_tris.append(tri_arr)
            v_offset += len(pos_f)

    if not all_verts or not all_tris:
        return None
    return np.vstack(all_verts), np.vstack(all_tris)


def _inspect_mesh_topology_arrays(verts: Any, tris: Any) -> dict[str, Any]:
    """Lightweight pure-Python topology & single-skin watertightness verifier on `(verts, tris)`."""
    import numpy as np  # noqa: PLC0415

    v_arr = np.asarray(verts, dtype=np.float64)
    t_arr = np.asarray(tris, dtype=np.int64)
    if v_arr.ndim != 2 or v_arr.shape[1] != 3 or len(v_arr) == 0 or t_arr.ndim != 2 or t_arr.shape[1] != 3 or len(t_arr) == 0:
        return {
            "triangles": 0,
            "open_edges": 0,
            "pinched_edges": 0,
            "non_manifold_edges": 0,
            "flipped_edges": 0,
            "connected_components": 0,
            "nested_inner_shells": 0,
            "signed_volume": 0.0,
            "outward_normals": False,
            "watertight": False,
        }

    vmin = v_arr.min(axis=0)
    vmax = v_arr.max(axis=0)
    span = float(np.max(vmax - vmin))
    weld_tol = max(span, 1e-9) * 1e-5
    q = np.rint((v_arr - vmin[None, :]) / weld_tol).astype(np.int64)
    key_to_idx: dict[tuple[int, int, int], int] = {}
    welded_coords: list[list[float]] = []
    remap = np.empty(len(v_arr), dtype=np.int64)
    for i, (qk, vc) in enumerate(zip(q.tolist(), v_arr.tolist())):
        key = (qk[0], qk[1], qk[2])
        idx = key_to_idx.get(key)
        if idx is None:
            idx = len(welded_coords)
            key_to_idx[key] = idx
            welded_coords.append(vc)
        remap[i] = idx

    v_w = np.asarray(welded_coords, dtype=np.float64)
    t_w = remap[t_arr]
    non_degen = (t_w[:, 0] != t_w[:, 1]) & (t_w[:, 1] != t_w[:, 2]) & (t_w[:, 2] != t_w[:, 0])
    t_w = t_w[non_degen]
    if len(t_w) == 0:
        return {
            "triangles": 0,
            "open_edges": 0,
            "pinched_edges": 0,
            "non_manifold_edges": 0,
            "flipped_edges": 0,
            "connected_components": 0,
            "nested_inner_shells": 0,
            "signed_volume": 0.0,
            "outward_normals": False,
            "watertight": False,
        }

    undirected_counts: dict[tuple[int, int], int] = {}
    directed_counts: dict[tuple[int, int], int] = {}
    edge_to_tris: dict[tuple[int, int], list[int]] = {}
    for fi, (a, b, c) in enumerate(t_w.tolist()):
        for u, v in ((a, b), (b, c), (c, a)):
            uk = (u, v) if u < v else (v, u)
            undirected_counts[uk] = undirected_counts.get(uk, 0) + 1
            directed_counts[(u, v)] = directed_counts.get((u, v), 0) + 1
            edge_to_tris.setdefault(uk, []).append(fi)

    open_edges = 0
    pinched_edges = 0
    flipped_edges = 0
    for (u, v), cnt in undirected_counts.items():
        if cnt == 1:
            open_edges += 1
        elif cnt > 2:
            pinched_edges += 1
        elif directed_counts.get((u, v), 0) != 1 or directed_counts.get((v, u), 0) != 1:
            flipped_edges += 1
    non_manifold_edges = open_edges + pinched_edges

    # Connected components & nested inner-shell detection (catches unstripped double-walled generator crusts)
    n_tris = len(t_w)
    visited = [False] * n_tris
    components: list[dict[str, Any]] = []
    t_list = t_w.tolist()
    for start_f in range(n_tris):
        if visited[start_f]:
            continue
        comp_tris: list[int] = []
        queue = collections.deque([start_f])
        visited[start_f] = True
        while queue:
            cur = queue.popleft()
            comp_tris.append(cur)
            a, b, c = t_list[cur]
            for u, v in ((a, b), (b, c), (c, a)):
                uk = (u, v) if u < v else (v, u)
                for nxt in edge_to_tris[uk]:
                    if not visited[nxt]:
                        visited[nxt] = True
                        queue.append(nxt)
        ct = t_w[comp_tris]
        v0, v1, v2 = v_w[ct[:, 0]], v_w[ct[:, 1]], v_w[ct[:, 2]]
        svol = float(np.sum(np.einsum("ij,ij->i", v0, np.cross(v1, v2))) / 6.0)
        uniq_v = v_w[np.unique(ct)]
        clo = uniq_v.min(axis=0)
        chi = uniq_v.max(axis=0)
        bvol = float(np.prod(np.maximum(chi - clo, 0.0)))
        components.append({"tris": len(comp_tris), "signed_volume": svol, "lo": clo, "hi": chi, "bbox_vol": bvol})

    components.sort(key=lambda item: (item["bbox_vol"], item["tris"]), reverse=True)
    primary = components[0]
    eps = max(span, 1e-6) * 1e-3
    nested_inner_shells = 0
    for other in components[1:]:
        contained = bool(np.all(other["lo"] >= primary["lo"] - eps) and np.all(other["hi"] <= primary["hi"] + eps))
        if contained:
            nested_inner_shells += 1

    total_vol = float(sum(c["signed_volume"] for c in components))
    outward_normals = bool(primary["signed_volume"] > 0.0)
    watertight = bool(n_tris > 0 and open_edges == 0 and non_manifold_edges == 0 and flipped_edges == 0)

    return {
        "triangles": int(n_tris),
        "open_edges": int(open_edges),
        "pinched_edges": int(pinched_edges),
        "non_manifold_edges": int(non_manifold_edges),
        "flipped_edges": int(flipped_edges),
        "connected_components": int(len(components)),
        "nested_inner_shells": int(nested_inner_shells),
        "signed_volume": round(total_vol, 6),
        "outward_normals": outward_normals,
        "watertight": watertight,
    }


def _parse_sharpen_part_metrics(
    prep_json: dict[str, Any] | None = None,
    final_json: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Extract structured skin, manifold, winding, and inner-wall metrics from `sharpen_part.py` JSON outputs."""
    out: dict[str, Any] = {}
    prep = prep_json if isinstance(prep_json, dict) else {}
    final = final_json if isinstance(final_json, dict) else {}

    def _int_clean(val: str) -> int:
        return int(val.replace(",", "").strip())

    prep_summary = str(prep.get("summary") or "")
    m_skin = re.search(
        r"a new skin of\s+([\d,]+)\s+triangles\s*\(\s*([\d,]+)\s+open,\s*([\d,]+)\s+pinched,\s*([\d,]+)\s+wound the other way\s*\)",
        prep_summary,
        re.IGNORECASE,
    )
    if m_skin:
        out["triangles"] = _int_clean(m_skin.group(1))
        out["open_edges"] = _int_clean(m_skin.group(2))
        out["pinched_edges"] = _int_clean(m_skin.group(3))
        out["flipped_edges"] = _int_clean(m_skin.group(4))
        out["keep_skin"] = False
    elif "its own skin kept" in prep_summary.lower():
        out["keep_skin"] = True

    m_solid = re.search(
        r"made solid:\s*(\d+(?:\.\d+)?)%.*?inner wall of\s+([\d,]+)\s+faces removed.*?-\s*(\d+(?:\.\d+)?)%\s+now",
        prep_summary,
        re.IGNORECASE,
    )
    if m_solid:
        out["hollow_before"] = round(float(m_solid.group(1)) / 100.0, 4)
        out["inner_faces_removed"] = _int_clean(m_solid.group(2))
        out["hollow_after"] = round(float(m_solid.group(3)) / 100.0, 4)
        out["inner_wall_stripped"] = bool(out["inner_faces_removed"] > 0 and out["hollow_after"] <= 0.20)
    else:
        m_hollow = re.search(r"HOLLOW:\s*(\d+(?:\.\d+)?)%", prep_summary, re.IGNORECASE)
        if m_hollow:
            out["hollow_before"] = round(float(m_hollow.group(1)) / 100.0, 4)
            out["hollow_not_stripped"] = True
            out["inner_wall_stripped"] = False

    # Structured overrides if present directly in prep_json
    for k_src, k_dst in (
        ("triangles", "triangles"),
        ("open_edges", "open_edges"),
        ("pinched_edges", "pinched_edges"),
        ("non_manifold_edges", "non_manifold_edges"),
        ("opposite_windings", "flipped_edges"),
        ("flipped_edges", "flipped_edges"),
        ("inner_faces_removed", "inner_faces_removed"),
    ):
        if prep.get(k_src) is not None:
            out[k_dst] = int(prep[k_src])
    for k_src, k_dst in (("hollow", "hollow_before"), ("hollow_before", "hollow_before"), ("hollow_after", "hollow_after")):
        if prep.get(k_src) is not None:
            out[k_dst] = float(prep[k_src])
    if prep.get("inner_wall_stripped") is not None:
        out["inner_wall_stripped"] = bool(prep["inner_wall_stripped"])

    # Final step metrics override open_edges / pinched_edges when present
    if final.get("open_edges") is not None:
        out["open_edges"] = int(final["open_edges"])
    final_summary = str(final.get("summary") or "")
    m_pinch = re.search(r"([\d,]+)\s+pinched edge\(s\) left", final_summary, re.IGNORECASE)
    if m_pinch:
        out["pinched_edges"] = _int_clean(m_pinch.group(1))
    for k_src, k_dst in (
        ("pinched_edges", "pinched_edges"),
        ("non_manifold_edges", "non_manifold_edges"),
        ("flipped_edges", "flipped_edges"),
    ):
        if final.get(k_src) is not None:
            out[k_dst] = int(final[k_src])

    if "non_manifold_edges" not in out and ("open_edges" in out or "pinched_edges" in out):
        out["non_manifold_edges"] = int(out.get("open_edges", 0)) + int(out.get("pinched_edges", 0))
    return out


def verify_sharpened_mesh(
    mesh_path: str | None = None,
    *,
    verts: Any = None,
    tris: Any = None,
    prep_json: dict[str, Any] | None = None,
    final_json: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Verify post-sharpen organic ornament quality (watertight skin, zero non-manifold/flipped edges, inner wall stripped)."""
    geom_stats: dict[str, Any] | None = None
    mesh_inspected = False
    if verts is not None and tris is not None:
        geom_stats = _inspect_mesh_topology_arrays(verts, tris)
        mesh_inspected = True
    elif mesh_path and os.path.isfile(mesh_path):
        loaded = _load_glb_mesh_arrays(mesh_path)
        if loaded is not None:
            geom_stats = _inspect_mesh_topology_arrays(loaded[0], loaded[1])
            mesh_inspected = True

    parsed = _parse_sharpen_part_metrics(prep_json, final_json)
    has_parsed = bool(parsed)

    if geom_stats is not None:
        triangles = int(geom_stats["triangles"])
        open_edges = max(int(geom_stats["open_edges"]), int(parsed.get("open_edges", 0)))
        pinched_edges = max(int(geom_stats["pinched_edges"]), int(parsed.get("pinched_edges", 0)))
        non_manifold_edges = max(
            int(geom_stats["non_manifold_edges"]),
            open_edges + pinched_edges,
            int(parsed.get("non_manifold_edges", 0)),
        )
        flipped_edges = max(int(geom_stats["flipped_edges"]), int(parsed.get("flipped_edges", 0)))
        connected_components = int(geom_stats["connected_components"])
        nested_inner_shells = int(geom_stats["nested_inner_shells"])
        outward_normals = bool(geom_stats["outward_normals"])
        signed_volume = float(geom_stats["signed_volume"])
        metrics_source = "glb_and_sharpen_part" if has_parsed else "mesh_geometry"
    else:
        triangles = int(parsed.get("triangles", 0))
        open_edges = int(parsed.get("open_edges", 0))
        pinched_edges = int(parsed.get("pinched_edges", 0))
        non_manifold_edges = max(open_edges + pinched_edges, int(parsed.get("non_manifold_edges", 0)))
        flipped_edges = int(parsed.get("flipped_edges", 0))
        connected_components = 1 if triangles > 0 else 0
        nested_inner_shells = 0
        outward_normals = bool(triangles > 0 and flipped_edges == 0)
        signed_volume = None
        metrics_source = "sharpen_part_json" if has_parsed else "unavailable"

    watertight = bool(triangles > 0 and open_edges == 0 and non_manifold_edges == 0 and flipped_edges == 0)
    inner_faces_removed = int(parsed.get("inner_faces_removed", 0))
    hollow_before = parsed.get("hollow_before")
    hollow_after = parsed.get("hollow_after")

    if nested_inner_shells > 0:
        inner_wall_stripped = False
    elif parsed.get("hollow_not_stripped"):
        inner_wall_stripped = False
    elif hollow_after is not None and float(hollow_after) > 0.20:
        inner_wall_stripped = False
    elif hollow_before is not None and float(hollow_before) > 0.20 and inner_faces_removed <= 0:
        inner_wall_stripped = False
    elif parsed.get("inner_wall_stripped") is not None:
        inner_wall_stripped = bool(parsed["inner_wall_stripped"])
    elif geom_stats is not None:
        inner_wall_stripped = bool(watertight and connected_components == 1 and nested_inner_shells == 0)
    elif has_parsed:
        inner_wall_stripped = bool(watertight and not parsed.get("keep_skin", False))
    else:
        inner_wall_stripped = False

    issues: list[str] = []
    if triangles <= 0:
        issues.append("empty_mesh")
    if open_edges > 0:
        issues.append(f"open_edges={open_edges}")
    if non_manifold_edges > 0:
        issues.append(f"non_manifold_edges={non_manifold_edges}")
    if flipped_edges > 0:
        issues.append(f"flipped_edges={flipped_edges}")
    if not outward_normals:
        issues.append("inward_normals")
    if nested_inner_shells > 0:
        issues.append(f"nested_inner_shells={nested_inner_shells}")
    if not inner_wall_stripped:
        issues.append("inner_wall_not_stripped")

    sharpen_verified = bool(
        watertight
        and non_manifold_edges == 0
        and flipped_edges == 0
        and outward_normals
        and inner_wall_stripped
        and not issues
    )

    return {
        "mesh_inspected": mesh_inspected,
        "metrics_source": metrics_source,
        "triangles": triangles,
        "open_edges": open_edges,
        "pinched_edges": pinched_edges,
        "non_manifold_edges": non_manifold_edges,
        "flipped_edges": flipped_edges,
        "connected_components": connected_components,
        "nested_inner_shells": nested_inner_shells,
        "signed_volume": signed_volume,
        "outward_normals": outward_normals,
        "watertight": watertight,
        "inner_faces_removed": inner_faces_removed,
        "hollow_before": hollow_before,
        "hollow_after": hollow_after,
        "inner_wall_stripped": inner_wall_stripped,
        "sharpen_verified": sharpen_verified,
        "issues": issues,
    }


def _build_ornament_handoff(
    mesh_path: str | None,
    name: str,
    *,
    recommended_group: str = "sculpt",
    mesh_stats: dict[str, Any] | None = None,
    inner_wall_stripped: bool | None = None,
    sharpen_verified: bool | None = None,
) -> dict[str, Any]:
    """Emit a self-contained ornament handoff record for Golden-Route `rbx.Asset(low=True, clean_cad_topo=True)` scripts."""
    stats = dict(mesh_stats or {})
    stripped = bool(stats.get("inner_wall_stripped", False)) if inner_wall_stripped is None else bool(inner_wall_stripped)
    verified = bool(stats.get("sharpen_verified", False)) if sharpen_verified is None else bool(sharpen_verified)
    abs_mesh = os.path.abspath(mesh_path) if mesh_path else None
    norm_mesh = abs_mesh.replace("\\", "/") if abs_mesh else ""
    part_label = re.sub(r"[^A-Za-z0-9_]+", "_", str(name or "Ornament")).strip("_") or "Ornament"
    grp = str(recommended_group or "sculpt")
    return {
        "part_name": part_label,
        "mesh_path": abs_mesh,
        "recommended_group": grp,
        "import_snippet": f'a.import_mesh("{part_label}", "{norm_mesh}", group=\'{grp}\')',
        "golden_asset_hint": f'a = rbx.Asset("{part_label.lower()}", low=True, clean_cad_topo=True)',
        "inner_wall_stripped": stripped,
        "sharpen_verified": verified,
        "watertight": bool(stats.get("watertight", False)),
        "non_manifold_edges": int(stats["non_manifold_edges"]) if stats.get("non_manifold_edges") is not None else None,
        "flipped_edges": int(stats["flipped_edges"]) if stats.get("flipped_edges") is not None else None,
        "open_edges": int(stats["open_edges"]) if stats.get("open_edges") is not None else None,
        "triangles": int(stats["triangles"]) if stats.get("triangles") is not None else None,
    }


def _run_sharpen_part(
    raw_glb: str,
    out_dir: str,
    name: str,
    *,
    blender_bin: str | None = None,
    sharpen_size: int = 2048,
    voxel: float | None = None,
    metal: str | None = None,
) -> tuple[str, dict[str, Any]]:
    """Invoke Parallax's `kit/gen/sharpen_part.py` on an organic ornament GLB, verify watertight solid skin, and emit handoff metadata.

    Strips double-walled generator inner crust, builds a watertight outward solid skin,
    sharpens colour/roughness/normal maps (`prep` -> `final`), verifies post-sharpen mesh
    quality (`non_manifold_edges == 0`, `flipped_edges == 0`, inner wall stripped), and emits
    a self-contained `ornament_handoff` record targeting `group='sculpt'`.
    Gracefully falls back to `raw_glb` with structured error info if Blender, `sharpen_part.py`,
    or source maps are unavailable.
    """
    abs_raw = os.path.abspath(raw_glb) if raw_glb else ""
    safe_name = re.sub(r"[^A-Za-z0-9._-]+", "_", str(name or "ornament")).strip("._-") or "ornament"

    def _fallback_record(reason: str, *, ran: bool, prep: Any = None, final: Any = None, error_tail: str | None = None) -> tuple[str, dict[str, Any]]:
        handoff = _build_ornament_handoff(
            abs_raw or raw_glb,
            name,
            recommended_group="sculpt",
            inner_wall_stripped=False,
            sharpen_verified=False,
        )
        rec: dict[str, Any] = {
            "ran": ran,
            "applied": False,
            "reason": reason,
            "sharpened_glb": None,
            "inner_wall_stripped": False,
            "sharpen_verified": False,
            "mesh_stats": None,
            "ornament_handoff": handoff,
        }
        if prep is not None:
            rec["prep"] = prep
        if final is not None:
            rec["final"] = final
        if error_tail:
            rec["error_tail"] = error_tail
        return raw_glb, rec

    if not abs_raw or not os.path.isfile(abs_raw):
        return _fallback_record("raw_glb_not_found", ran=False)
    if not os.path.isfile(SHARPEN_PART):
        return _fallback_record("sharpen_part_not_found", ran=False)
    exe = find_blender_exe(blender_bin)
    if not exe or not os.path.isfile(exe):
        return _fallback_record("blender_not_found", ran=False)

    abs_out = os.path.abspath(out_dir)
    work_dir = os.path.abspath(os.path.join(abs_out, f"_sharpen_{safe_name}"))
    sharpened_glb = os.path.abspath(os.path.join(abs_out, f"{safe_name}_sharpened.glb"))
    os.makedirs(work_dir, exist_ok=True)

    prep_cmd = [
        exe,
        "-b",
        "--factory-startup",
        "--python-exit-code",
        "2",
        "-P",
        SHARPEN_PART,
        "--",
        "prep",
        abs_raw,
        work_dir,
        "--size",
        str(int(sharpen_size)),
    ]
    if voxel is not None:
        prep_cmd += ["--voxel", str(float(voxel))]

    try:
        prep_proc = subprocess.run(
            prep_cmd,
            capture_output=True,
            text=True,
            cwd=REPO,
            timeout=600,
            encoding="utf-8",
            errors="replace",
        )
        prep_json = _last_json_line(prep_proc.stdout)
        if prep_proc.returncode != 0 or not prep_json or prep_json.get("status") != "pass":
            tail_lines = ((prep_proc.stderr or "") + "\n" + (prep_proc.stdout or "")).strip().splitlines()[-6:]
            reason = (prep_json or {}).get("summary") or f"sharpen_prep_rc_{prep_proc.returncode}"
            return _fallback_record(reason, ran=True, prep=prep_json, error_tail=" | ".join(tail_lines))

        final_cmd = [
            exe,
            "-b",
            "--factory-startup",
            "--python-exit-code",
            "2",
            "-P",
            SHARPEN_PART,
            "--",
            "final",
            work_dir,
            sharpened_glb,
        ]
        if metal:
            final_cmd += ["--metal", str(metal)]

        final_proc = subprocess.run(
            final_cmd,
            capture_output=True,
            text=True,
            cwd=REPO,
            timeout=600,
            encoding="utf-8",
            errors="replace",
        )
        final_json = _last_json_line(final_proc.stdout)
        if final_proc.returncode == 0 and final_json and final_json.get("status") == "pass" and os.path.isfile(sharpened_glb):
            mesh_stats = verify_sharpened_mesh(sharpened_glb, prep_json=prep_json, final_json=final_json)
            handoff = _build_ornament_handoff(
                sharpened_glb,
                name,
                recommended_group="sculpt",
                mesh_stats=mesh_stats,
            )
            return sharpened_glb, {
                "ran": True,
                "applied": True,
                "sharpened_glb": sharpened_glb,
                "work_dir": work_dir,
                "prep": prep_json,
                "final": final_json,
                "mesh_stats": mesh_stats,
                "inner_wall_stripped": bool(mesh_stats["inner_wall_stripped"]),
                "sharpen_verified": bool(mesh_stats["sharpen_verified"]),
                "ornament_handoff": handoff,
            }
        tail_lines = ((final_proc.stderr or "") + "\n" + (final_proc.stdout or "")).strip().splitlines()[-6:]
        reason = (final_json or {}).get("summary") or f"sharpen_final_rc_{final_proc.returncode}"
        return _fallback_record(reason, ran=True, prep=prep_json, final=final_json, error_tail=" | ".join(tail_lines))
    except Exception as exc:  # noqa: BLE001 — never crash caller when sharpen hook is optional
        return _fallback_record(f"sharpen_exception: {exc}", ran=True)


_run_sharpen_ornament_hook = _run_sharpen_part


def run_trellis_to_game_asset(
    concept_png: str,
    out_dir: str,
    name: str,
    target_tris: int = 14000,
    trellis_res: int = 1024,
    seed: int = 42,
    engine: str = "roblox",
    use_colab: bool = False,
    consolidate_parts: bool = True,
    *,
    raw_glb: str | None = None,
    bake_res: int = 2048,
    bake_samples: int = 16,
    blender_bin: str | None = None,
    part_kind: str = "organic_ornament",
    allow_whole_hardsurface: bool = False,
    run_sharpen: bool = True,
) -> dict[str, Any]:
    """Concept PNG -> BiRefNet cutout -> MIT TRELLIS.2-4B (or Colab bundle) -> sharpen -> v8 CPU retopo/bake/export.

    Enforces Parallax's `SKILL.md` Graveyard rule: refuses whole-object hard-surface
    (`part_kind="hardsurface_whole"`) AI generation unless `allow_whole_hardsurface=True`,
    directing callers to `run_golden_asset_pipeline` (`rbx.Asset(..., low=True)` + `a.cad` + `a.pillow`).
    """
    kind_norm = str(part_kind or "organic_ornament").strip().lower()
    if kind_norm not in VALID_TRELLIS_PART_KINDS:
        raise ValueError(
            f"Unsupported part_kind={part_kind!r}; expected one of {', '.join(VALID_TRELLIS_PART_KINDS)}"
        )
    if kind_norm == "hardsurface_whole" and not allow_whole_hardsurface:
        raise ValueError(
            "Parallax SKILL.md Graveyard rule: whole-object AI generation (`part_kind='hardsurface_whole'`) "
            "is forbidden for hard-surface hero weapons/props (produces melted single-blob geometry). "
            "Use `weapon_forge.run_golden_asset_pipeline(...)` (`python kit/tools/weapon_forge.py golden <build_script.py>`) "
            "with `rbx.Asset(..., low=True)` + `a.cad` + `a.pillow` instead, and reserve TRELLIS.2 strictly for "
            "`part_kind='organic_ornament'` parts (or pass `allow_whole_hardsurface=True` for an explicit non-shipping override)."
        )

    abs_out = os.path.abspath(out_dir)
    os.makedirs(abs_out, exist_ok=True)
    timings: dict[str, float] = {}
    t_all = time.time()

    # Step 1: Cutout concept via MIT BiRefNet (with clean pure-Python fallback)
    t0 = time.time()
    rgba_path = os.path.join(abs_out, f"{name}_rgba.png")
    rgba_path = cutout_concept_birefnet(concept_png, rgba_path)
    timings["cutout_s"] = round(time.time() - t0, 2)

    # Step 2: Colab bundle handoff OR local MIT TRELLIS.2-4B synthesis
    trellis_py = find_trellis2_python()
    if raw_glb is None:
        if use_colab or not trellis_py:
            import colab_bridge  # noqa: PLC0415

            bundle_zip = os.path.abspath(os.path.join(abs_out, f"{name}_colab_mesh_gen.zip"))
            bundle = colab_bridge.create_mesh_gen_bundle(
                prompt=name,
                out_zip=bundle_zip,
                ref_image=rgba_path,
                backend="trellis2",
                target_tris=int(target_tris),
                seed=int(seed),
            )
            timings["total_s"] = round(time.time() - t_all, 2)
            return {
                "status": "colab_bundle_ready",
                "mode": "trellis",
                "part_kind": kind_norm,
                "name": name,
                "reason": "use_colab_requested" if use_colab else "local_trellis2_env_absent",
                "rgba_path": rgba_path,
                "bundle_path": bundle_zip,
                "bundle": bundle,
                "timings": timings,
            }

        t1 = time.time()
        raw_glb_path = os.path.abspath(os.path.join(abs_out, f"{name}_raw.glb"))
        cmd = [
            trellis_py,
            TRELLIS2_RUN,
            rgba_path,
            raw_glb_path,
            "--res",
            str(int(trellis_res)),
            "--seed",
            str(int(seed)),
            "--texture",
            "2048",
        ]
        proc = subprocess.run(
            cmd,
            capture_output=True,
            text=True,
            cwd=REPO,
            timeout=1800,
            encoding="utf-8",
            errors="replace",
        )
        timings["trellis_s"] = round(time.time() - t1, 2)
        said = _last_json_line(proc.stdout)
        if proc.returncode != 0 or not os.path.isfile(raw_glb_path) or (said and said.get("status") == "fail"):
            detail = (said or {}).get("summary") or ((proc.stdout or "") + (proc.stderr or ""))[-500:]
            raise RuntimeError(f"TRELLIS.2 generation failed: {detail}")
        raw_glb = raw_glb_path
    else:
        raw_glb = os.path.abspath(raw_glb)
        timings["trellis_s"] = 0.0

    # Step 2b: Hardened Parallax `kit/gen/sharpen_part.py` pass for organic ornaments
    sharpen_info: dict[str, Any] = {
        "ran": False,
        "applied": False,
        "reason": "skipped",
        "inner_wall_stripped": False,
        "sharpen_verified": False,
    }
    if kind_norm == "organic_ornament" and run_sharpen:
        t_sh = time.time()
        raw_glb, sharpen_info = _run_sharpen_part(
            raw_glb,
            abs_out,
            name,
            blender_bin=blender_bin,
        )
        timings["sharpen_s"] = round(time.time() - t_sh, 2)

    # Step 3: 100% CPU Blender 5.2 production pass + export + preview
    res = retopo_and_bake_glb(
        raw_glb=raw_glb,
        out_dir=abs_out,
        name=name,
        target_tris=int(target_tris),
        engine=engine,
        consolidate_parts=bool(consolidate_parts),
        ref_rgba_path=rgba_path,
        bake_res=int(bake_res),
        bake_samples=int(bake_samples),
        run_lods=True,
        run_export=True,
        run_preview=True,
        blender_bin=blender_bin,
    )
    res["part_kind"] = kind_norm
    res["sharpen"] = sharpen_info
    if kind_norm == "organic_ornament":
        res["ornament_handoff"] = sharpen_info.get("ornament_handoff") or _build_ornament_handoff(
            res.get("glb_path") or raw_glb,
            name,
            recommended_group="sculpt",
            mesh_stats=sharpen_info.get("mesh_stats"),
            inner_wall_stripped=bool(sharpen_info.get("inner_wall_stripped", False)),
            sharpen_verified=bool(sharpen_info.get("sharpen_verified", False)),
        )
    res["rgba_path"] = rgba_path
    res["timings"] = {**timings, **(res.get("timings") or {}), "total_s": round(time.time() - t_all, 2)}
    with open(os.path.join(abs_out, f"{name}_summary.json"), "w", encoding="utf-8") as fh:
        json.dump(res, fh, indent=2, default=str)
    return res


def _run_cad_script_high_low(
    cad_script_path: str,
    out_dir: str,
    name: str,
    params: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Run build123d `cad_run.py` on Tier 0-1 CPU producing HIGH and LOW `.npz` + B-rep `.json` metadata."""
    if not os.path.isfile(cad_script_path):
        raise FileNotFoundError(f"CAD script not found: {cad_script_path}")
    cad_py = find_cad_python()
    if not cad_py:
        raise RuntimeError(
            f"build123d CAD environment not found at {os.path.join(ENVS_DIR, 'cad')}; "
            "run `lune run kit tools setup cad` or set KIT_CAD_PY"
        )
    abs_out = os.path.abspath(out_dir)
    os.makedirs(abs_out, exist_ok=True)

    high_npz = os.path.join(abs_out, f"{name}_high.npz")
    high_meta = os.path.join(abs_out, f"{name}_high_meta.json")
    low_npz = os.path.join(abs_out, f"{name}_low.npz")
    low_meta = os.path.join(abs_out, f"{name}_low_meta.json")

    base_params = dict(params or {})
    high_params = {**base_params, "kit_high": True, "low": False}
    low_params = {**base_params, "kit_high": False, "low": True}

    def _invoke(npz_out: str, meta_out: str, tol: str, angle: str, prm: dict[str, Any]) -> dict[str, Any]:
        cmd = [
            cad_py,
            CAD_RUN,
            os.path.abspath(cad_script_path),
            "--out",
            npz_out,
            "--tol",
            tol,
            "--angle",
            angle,
            "--meta",
            meta_out,
            "--params",
            json.dumps(prm),
        ]
        proc = subprocess.run(
            cmd,
            capture_output=True,
            text=True,
            cwd=REPO,
            timeout=600,
            encoding="utf-8",
            errors="replace",
        )
        said = _last_json_line(proc.stdout)
        if proc.returncode != 0 or not os.path.isfile(npz_out) or (said and said.get("status") != "pass"):
            detail = (said or {}).get("summary") or ((proc.stdout or "") + (proc.stderr or ""))[-500:]
            raise RuntimeError(f"cad_run failed: {detail}")
        return said or {"status": "pass"}

    t0 = time.time()
    high_facts = _invoke(high_npz, high_meta, "0.04", "8", high_params)
    low_facts = _invoke(low_npz, low_meta, "0.14", "20", low_params)
    return {
        "high_npz": os.path.abspath(high_npz),
        "high_meta": os.path.abspath(high_meta),
        "high_facts": high_facts,
        "low_npz": os.path.abspath(low_npz),
        "low_meta": os.path.abspath(low_meta),
        "low_facts": low_facts,
        "cad_s": round(time.time() - t0, 2),
    }


def run_cad_to_game_asset(
    cad_script_path: str,
    out_dir: str,
    name: str,
    target_tris: int = 14000,
    engine: str = "roblox",
    *,
    preset: str = "anodized_gunmetal",
    params: dict[str, Any] | None = None,
    bake_res: int = 2048,
    bake_samples: int = 16,
    blender_bin: str | None = None,
) -> dict[str, Any]:
    """build123d CPU CAD script -> OpenCASCADE HIGH/LOW -> cad_retopo -> UV -> cage bake -> Smart PBR -> export."""
    abs_out = os.path.abspath(out_dir)
    os.makedirs(abs_out, exist_ok=True)
    timings: dict[str, float] = {}
    t_all = time.time()

    # Step 1: build123d OpenCASCADE B-Rep HIGH + LOW tessellation (100% CPU)
    cad_res = _run_cad_script_high_low(cad_script_path, abs_out, name, params=params)
    timings["cad_s"] = cad_res["cad_s"]

    # Step 2: Blender 5.2 CPU cad_retopo + uv_autoseam + bake_cage + Smart PBR v4 + audits + LODs
    t1 = time.time()
    worker_res = _run_blender_forge_worker(
        {
            "mode": "cad",
            "high_npz": cad_res["high_npz"],
            "low_npz": cad_res["low_npz"],
            "low_meta": cad_res["low_meta"],
            "out_dir": abs_out,
            "name": name,
            "target_tris": int(target_tris),
            "preset": preset,
            "bake_res": int(bake_res),
            "bake_samples": int(bake_samples),
            "build_lods": True,
        },
        blender_bin=blender_bin,
    )
    timings["blender_pass_s"] = round(time.time() - t1, 2)

    maps_2048 = worker_res.get("bake_maps_2048") or {}
    maps_1024 = _downsample_textures_1024(maps_2048, os.path.join(abs_out, "textures_1024"))

    # Step 3: export3d_cli + preview_viewer
    ep = _run_export_and_preview(
        worker_res["blend_path"],
        worker_res["glb_path"],
        abs_out,
        name,
        engine=engine,
        blender_bin=blender_bin,
    )
    timings.update(ep.get("timings") or {})
    timings["total_s"] = round(time.time() - t_all, 2)

    summary = {
        "status": "pass",
        "mode": "cad",
        "name": name,
        "cad_script": os.path.abspath(cad_script_path),
        "cad_high": cad_res["high_facts"],
        "cad_low": cad_res["low_facts"],
        "raw_tris": int(worker_res.get("raw_tris", 0)),
        "game_tris": int(worker_res.get("game_tris", 0)),
        "quad_rate": float(worker_res.get("quad_rate", 0.0)),
        "silhouette_retention": float(worker_res.get("silhouette_retention", 0.0)),
        "retopo_engine": worker_res.get("retopo_engine"),
        "bake_maps": {"2048": maps_2048, "1024": maps_1024},
        "topo_audit": worker_res.get("topo_audit") or {},
        "craft_audit": worker_res.get("craft_audit") or {},
        "lod_chain": worker_res.get("lod_chain") or {},
        "blend_path": worker_res.get("blend_path"),
        "glb_path": worker_res.get("glb_path"),
        "rbxmx_path": ep.get("rbxmx_path"),
        "preview_html": ep.get("preview_html"),
        "export": ep.get("export") or {},
        "timings": timings,
    }
    with open(os.path.join(abs_out, f"{name}_summary.json"), "w", encoding="utf-8") as fh:
        json.dump(summary, fh, indent=2, default=str)
    return summary


def run_hybrid_asset(
    cad_blend_or_script: str,
    trellis_concept_png: str,
    anchor_spec: dict[str, Any] | None,
    out_dir: str,
    name: str,
    target_tris: int = 14000,
    trellis_res: int = 1024,
    seed: int = 42,
    engine: str = "roblox",
    use_colab: bool = False,
    *,
    preset: str = "anodized_gunmetal",
    cad_params: dict[str, Any] | None = None,
    bake_res: int = 2048,
    bake_samples: int = 16,
    blender_bin: str | None = None,
) -> dict[str, Any]:
    """Build CNC build123d parts + MIT TRELLIS.2 sculpted parts, seat at millimeter anchor, bake unified PBR, export."""
    if not os.path.isfile(cad_blend_or_script):
        raise FileNotFoundError(f"CAD input not found: {cad_blend_or_script}")
    if not os.path.isfile(trellis_concept_png):
        raise FileNotFoundError(f"TRELLIS.2 concept/mesh input not found: {trellis_concept_png}")

    abs_out = os.path.abspath(out_dir)
    os.makedirs(abs_out, exist_ok=True)
    timings: dict[str, float] = {}
    t_all = time.time()

    # Step 1: Prepare CAD part (build123d script OR existing .blend/.glb/.obj)
    cad_cfg: dict[str, Any] = {}
    cad_facts: dict[str, Any] = {}
    if cad_blend_or_script.lower().endswith(".py"):
        cad_res = _run_cad_script_high_low(cad_blend_or_script, abs_out, f"{name}_cad", params=cad_params)
        cad_cfg["cad_high_npz"] = cad_res["high_npz"]
        cad_cfg["cad_low_npz"] = cad_res["low_npz"]
        cad_cfg["cad_low_meta"] = cad_res["low_meta"]
        cad_facts = {"high": cad_res["high_facts"], "low": cad_res["low_facts"]}
        timings["cad_s"] = cad_res["cad_s"]
    else:
        cad_cfg["cad_file"] = os.path.abspath(cad_blend_or_script)
        timings["cad_s"] = 0.0

    # Step 2: Prepare MIT TRELLIS.2 sculpted part (accepts concept PNG OR pre-generated .glb/.obj)
    rgba_path: str | None = None
    sculpt_ext = os.path.splitext(trellis_concept_png)[1].lower()
    if sculpt_ext in (".glb", ".gltf", ".obj"):
        sculpt_glb = os.path.abspath(trellis_concept_png)
        timings["cutout_s"] = 0.0
        timings["trellis_s"] = 0.0
    else:
        t0 = time.time()
        rgba_path = cutout_concept_birefnet(trellis_concept_png, os.path.join(abs_out, f"{name}_sculpt_rgba.png"))
        timings["cutout_s"] = round(time.time() - t0, 2)

        trellis_py = find_trellis2_python()
        if use_colab or not trellis_py:
            import colab_bridge  # noqa: PLC0415

            bundle_zip = os.path.abspath(os.path.join(abs_out, f"{name}_sculpt_colab_mesh_gen.zip"))
            bundle = colab_bridge.create_mesh_gen_bundle(
                prompt=f"{name}_sculpt",
                out_zip=bundle_zip,
                ref_image=rgba_path,
                backend="trellis2",
                target_tris=int(target_tris),
                seed=int(seed),
            )
            timings["total_s"] = round(time.time() - t_all, 2)
            return {
                "status": "colab_bundle_ready",
                "mode": "hybrid",
                "name": name,
                "reason": "use_colab_requested" if use_colab else "local_trellis2_env_absent",
                "cad_prepared": cad_cfg,
                "rgba_path": rgba_path,
                "bundle_path": bundle_zip,
                "bundle": bundle,
                "timings": timings,
            }

        t1 = time.time()
        sculpt_glb = os.path.abspath(os.path.join(abs_out, f"{name}_sculpt_raw.glb"))
        proc = subprocess.run(
            [
                trellis_py,
                TRELLIS2_RUN,
                rgba_path,
                sculpt_glb,
                "--res",
                str(int(trellis_res)),
                "--seed",
                str(int(seed)),
                "--texture",
                "2048",
            ],
            capture_output=True,
            text=True,
            cwd=REPO,
            timeout=1800,
            encoding="utf-8",
            errors="replace",
        )
        timings["trellis_s"] = round(time.time() - t1, 2)
        said = _last_json_line(proc.stdout)
        if proc.returncode != 0 or not os.path.isfile(sculpt_glb) or (said and said.get("status") == "fail"):
            detail = (said or {}).get("summary") or ((proc.stdout or "") + (proc.stderr or ""))[-500:]
            raise RuntimeError(f"TRELLIS.2 hybrid sculpt generation failed: {detail}")

    # Step 3: Blender 5.2 CPU fusion, exact millimeter anchor seating, unified PBR bake, audits, LODs
    t2 = time.time()
    worker_res = _run_blender_forge_worker(
        {
            "mode": "hybrid",
            **cad_cfg,
            "sculpt_glb": sculpt_glb,
            "anchor_spec": dict(anchor_spec or {}),
            "out_dir": abs_out,
            "name": name,
            "target_tris": int(target_tris),
            "preset": preset,
            "ref_rgba_path": rgba_path,
            "bake_res": int(bake_res),
            "bake_samples": int(bake_samples),
            "build_lods": True,
        },
        blender_bin=blender_bin,
    )
    timings["blender_pass_s"] = round(time.time() - t2, 2)

    maps_2048 = worker_res.get("bake_maps_2048") or {}
    maps_1024 = _downsample_textures_1024(maps_2048, os.path.join(abs_out, "textures_1024"))

    # Step 4: export3d_cli + preview_viewer
    ep = _run_export_and_preview(
        worker_res["blend_path"],
        worker_res["glb_path"],
        abs_out,
        name,
        engine=engine,
        blender_bin=blender_bin,
    )
    timings.update(ep.get("timings") or {})
    timings["total_s"] = round(time.time() - t_all, 2)

    summary = {
        "status": "pass",
        "mode": "hybrid",
        "name": name,
        "cad_source": os.path.abspath(cad_blend_or_script),
        "cad_facts": cad_facts,
        "sculpt_glb": sculpt_glb,
        "rgba_path": rgba_path,
        "anchor_spec": dict(anchor_spec or {}),
        "seat_info": worker_res.get("seat_info") or {},
        "texel_info": worker_res.get("texel_info") or {},
        "seam_ao_info": worker_res.get("seam_ao_info") or {},
        "raw_tris": int(worker_res.get("raw_tris", 0)),
        "game_tris": int(worker_res.get("game_tris", 0)),
        "quad_rate": float(worker_res.get("quad_rate", 0.0)),
        "silhouette_retention": float(worker_res.get("silhouette_retention", 0.0)),
        "retopo_engine": worker_res.get("retopo_engine"),
        "bake_maps": {"2048": maps_2048, "1024": maps_1024},
        "topo_audit": worker_res.get("topo_audit") or {},
        "craft_audit": worker_res.get("craft_audit") or {},
        "lod_chain": worker_res.get("lod_chain") or {},
        "blend_path": worker_res.get("blend_path"),
        "glb_path": worker_res.get("glb_path"),
        "rbxmx_path": ep.get("rbxmx_path"),
        "preview_html": ep.get("preview_html"),
        "export": ep.get("export") or {},
        "timings": timings,
    }
    with open(os.path.join(abs_out, f"{name}_summary.json"), "w", encoding="utf-8") as fh:
        json.dump(summary, fh, indent=2, default=str)
    return summary


# ---------------------------------------------------------------------------
# 4b. Parallax Golden Route Pipeline (`rbx.Asset(..., low=True)` + v4-v8 Stack)
# ---------------------------------------------------------------------------


def _parse_golden_engines(engines: str | list[str] | tuple[str, ...]) -> list[str]:
    if isinstance(engines, (list, tuple, set)):
        raw = [str(e).strip().lower() for e in engines if str(e).strip()]
    else:
        raw = [tok.strip().lower() for tok in str(engines or "roblox").split(",") if tok.strip()]
    if not raw:
        raw = ["roblox"]
    if "all" in raw:
        return ["roblox", "godot4", "unreal5", "unity"]
    out: list[str] = []
    for eng in raw:
        if eng not in ("roblox", "godot4", "unreal5", "unity"):
            raise ValueError(f"Unsupported engine {eng!r}; expected roblox, godot4, unreal5, unity, or all")
        if eng not in out:
            out.append(eng)
    return out


def _build_golden_downstream_worker_script() -> str:
    """Self-contained Blender 5.2 CPU worker preserving `rbx.Asset` per-material groups & PBR maps."""
    return f'''"""Auto-generated Parallax v9.0 Golden Route Downstream Blender 5.2 CPU Worker (MIT)."""
import json
import os
import re
import sys
import time

for _p in ({BLENDER_DIR!r}, {GEN_DIR!r}, {CORE_DIR!r}, {ENGINES_DIR!r}, {KIT_DIR!r}):
    if _p and os.path.isdir(_p) and _p not in sys.path:
        sys.path.insert(0, _p)

import bpy
from mathutils import Vector

import topo_audit
import craft_audit
import lod_chain
import engines as kit_engines
import roblox_emit

argv = sys.argv[sys.argv.index("--") + 1:]
cfg_path = argv[0]
with open(cfg_path, encoding="utf-8") as fh:
    CFG = json.load(fh)

t0 = time.time()
rbx_blend = CFG["rbx_blend"]
out_dir = CFG["out_dir"]
name = CFG["name"]
engines_list = list(CFG.get("engines") or ["roblox"])
run_lods = bool(CFG.get("run_lods", True))
tex_out_dir = CFG.get("tex_out_dir") or os.path.join(out_dir, "textures")

os.makedirs(out_dir, exist_ok=True)
bpy.ops.wm.open_mainfile(filepath=rbx_blend)


def _is_helper(obj):
    nm = getattr(obj, "name", "") or ""
    if "Lookdev" in nm or "Studio_Floor" in nm or nm.startswith("_wf_") or nm.startswith("__master_"):
        return True
    if obj.get("rbx_lookdev_rig"):
        return True
    return False


def _count_tris(obj):
    if obj is None or obj.type != "MESH" or not obj.data:
        return 0
    return int(sum(max(0, len(p.vertices) - 2) for p in obj.data.polygons))


def _quad_rate_all(objs):
    polys = 0
    quads = 0
    for o in objs:
        if o.type == "MESH" and o.data:
            polys += len(o.data.polygons)
            quads += sum(1 for p in o.data.polygons if len(p.vertices) == 4)
    return round(float(quads) / float(max(polys, 1)), 4)


# Collect authentic rbx.Asset group meshes from active scene (never duplicating across lookdev scenes)
scene_meshes = [
    o for o in bpy.context.scene.objects
    if o.type == "MESH" and o.data and len(o.data.polygons) > 0 and not _is_helper(o)
]
group_objs = [o for o in scene_meshes if not (o.hide_viewport and o.hide_render)] or scene_meshes
if not group_objs:
    raise RuntimeError(f"No asset mesh objects found in rbx.Asset blend: {{rbx_blend}}")

# Verify every group material image is intact without altering or crushing any scanned PBR map
preserved_images = []
for o in group_objs:
    for mat in (o.data.materials or []):
        if mat is None or not mat.use_nodes or not mat.node_tree:
            continue
        for node in mat.node_tree.nodes:
            if node.type == "TEX_IMAGE" and node.image is not None:
                img = node.image
                if img.size[0] == 0 and img.filepath:
                    bn = os.path.basename(bpy.path.abspath(img.filepath))
                    cand = os.path.join(tex_out_dir, bn)
                    if os.path.isfile(cand):
                        img.filepath = cand
                        img.reload()
                preserved_images.append(img.name)

# 1. Export clean multi-material .glb directly from untouched rbx.Asset groups
glb_path = os.path.abspath(os.path.join(out_dir, f"{{name}}.glb"))
bpy.ops.object.select_all(action="DESELECT")
for o in group_objs:
    o.hide_viewport = False
    o.hide_render = False
    o.select_set(True)
bpy.context.view_layer.objects.active = group_objs[0]
bpy.ops.export_scene.gltf(
    filepath=glb_path,
    export_format="GLB",
    use_selection=True,
    export_apply=True,
    export_materials="EXPORT",
    export_yup=True,
)

# 2. Read-only v4-v9 audits (topo_audit + craft_audit in studs space)
topo_res = {{}}
for o in group_objs:
    try:
        topo_res[o.name] = topo_audit.audit_object(o, profile="hardsurface", unit_scale="studs")
    except Exception as exc:
        topo_res[o.name] = {{"pass": False, "error": str(exc)}}

try:
    craft_res = craft_audit.audit_asset_craft(
        group_objs,
        unit_scale="studs",
        profile="hardsurface",
        asset_kind="weapon",
    )
except Exception as exc:
    craft_res = {{"ok": False, "error": str(exc)}}

# 3. Generate LOD1..LOD3 per group via lod_chain while keeping LOD0 untouched
lod_groups = {{0: list(group_objs)}}
lod_res = {{}}
lod_objs_flat = []
if run_lods:
    for o in group_objs:
        try:
            lres = lod_chain.build_lod_chain(
                o,
                tier="hero",
                unit_scale="studs",
                export_glb=False,
                link_to_scene=True,
            )
            obj_map = lres.get("objects") or {{}}
            dup_lod0 = obj_map.get("LOD0")
            if dup_lod0 is not None and dup_lod0 is not o:
                d_me = dup_lod0.data
                bpy.data.objects.remove(dup_lod0, do_unlink=True)
                if d_me and d_me.users == 0:
                    bpy.data.meshes.remove(d_me)
            for lvl_key in sorted(obj_map.keys()):
                if lvl_key != "LOD0" and obj_map[lvl_key] is not None:
                    lvl_num = int(re.sub(r"[^0-9]", "", lvl_key) or "1")
                    lod_o = obj_map[lvl_key]
                    lod_groups.setdefault(lvl_num, []).append(lod_o)
                    lod_objs_flat.append(lod_o)
            lod_res[o.name] = {{
                "base_tris": lres.get("base_tris"),
                "levels": lres.get("levels"),
                "all_pass_screen_error": lres.get("all_pass_screen_error"),
            }}
        except Exception as exc:
            lod_res[o.name] = {{"ok": False, "error": str(exc)}}

# 4. Multi-engine downstream emission WITHOUT flattening or crushing per-material textures
exports_out = {{}}
rbxmx_raw_path = None
export_root = os.path.join(out_dir, "export")
os.makedirs(export_root, exist_ok=True)
for eng in engines_list:
    eng_dir = os.path.join(export_root, eng)
    os.makedirs(eng_dir, exist_ok=True)
    if eng == "roblox":
        r_res = roblox_emit.emit_roblox_asset(
            name,
            group_objs,
            eng_dir,
            textures=None,
            lod_objs=lod_groups if run_lods else None,
            source_unit_scale="studs",
            flatten_dual_uv=False,
            export_lods_separate=bool(run_lods),
            consolidate_weapon=False,
        )
        exports_out["roblox"] = r_res
        rbxmx_raw_path = r_res.get("rbxmx_path")
    else:
        e_res = kit_engines.emit_asset(
            eng,
            name,
            group_objs,
            eng_dir,
            textures=None,
            lod_objs=lod_groups if run_lods else None,
            source_unit_scale="studs",
        )
        exports_out[eng] = e_res

# Hide LOD1..LOD3 in saved .blend so LOD0 stays clean & pack preserved textures
for lo in lod_objs_flat:
    lo.hide_viewport = True
    lo.hide_render = True
try:
    bpy.ops.file.pack_all()
except Exception:
    pass
blend_path = os.path.abspath(os.path.join(out_dir, f"{{name}}.blend"))
bpy.ops.wm.save_as_mainfile(filepath=blend_path)

unique_mats = sorted({{
    m.name
    for o in group_objs
    for m in (o.data.materials or [])
    if m is not None
}})
group_meta = [
    {{
        "name": o.name,
        "tris": _count_tris(o),
        "materials": [m.name for m in (o.data.materials or []) if m is not None],
    }}
    for o in group_objs
]

result = {{
    "ok": True,
    "mode": "golden",
    "game_tris": int(sum(_count_tris(o) for o in group_objs)),
    "quad_rate": _quad_rate_all(group_objs),
    "part_count": len(group_objs),
    "unique_material_slots": len(unique_mats),
    "materials": unique_mats,
    "preserved_images": sorted(set(preserved_images)),
    "group_meta": group_meta,
    "topo_audit": topo_res,
    "craft_audit": craft_res,
    "lod_chain": lod_res,
    "exports": exports_out,
    "rbxmx_raw_path": os.path.abspath(rbxmx_raw_path) if rbxmx_raw_path else None,
    "blend_path": blend_path,
    "glb_path": glb_path,
    "blender_seconds": round(time.time() - t0, 2),
}}
print("WEAPON_FORGE_GOLDEN_OK " + json.dumps(result, ensure_ascii=True, default=str), flush=True)
'''


def _wire_per_material_rbxmx(
    rbxmx_path: str,
    out_rbxmx_path: str,
    rbx_asset_name: str,
    group_textures: dict[str, dict[str, str]],
    manifest_joints: dict[str, Any] | None = None,
) -> str:
    """Wire each MeshPart's SurfaceAppearance in `.rbxmx` to its own preserved per-material PBR maps
    and add `Motor6D` + `Attachment` joints for any `rbx.Asset` manifest joints."""
    tree = ET.parse(rbxmx_path)
    root = tree.getroot()
    model = root.find("Item[@class='Model']")
    if model is None:
        shutil.copy2(rbxmx_path, out_rbxmx_path)
        return os.path.abspath(out_rbxmx_path)

    # Match MeshPart name -> rbx.Asset group key (e.g. "<asset>_flats" -> "flats", "<asset>" -> "main")
    asset_low = str(rbx_asset_name or "").strip().lower()
    group_keys_sorted = sorted(group_textures.keys(), key=len, reverse=True)

    def _match_group(mp_name: str) -> str | None:
        nl = re.sub(r"_lod\d+$", "", mp_name.strip().lower())
        if nl in group_textures:
            return nl
        if asset_low and nl == asset_low and "main" in group_textures:
            return "main"
        for gk in group_keys_sorted:
            gkl = gk.lower()
            if nl == f"{asset_low}_{gkl}" or nl.endswith(f"_{gkl}") or gkl in nl.split("_"):
                return gk
        if "main" in group_textures and len(group_textures) == 1:
            return "main"
        return None

    meshparts = [el for el in model.findall("Item") if el.attrib.get("class") == "MeshPart"]
    mp_by_group: dict[str, tuple[str, ET.Element]] = {}
    max_ref_id = 0
    for el in root.iter("Item"):
        ref = el.attrib.get("referent", "")
        if ref.startswith("RBX"):
            try:
                max_ref_id = max(max_ref_id, int(ref[3:], 16))
            except ValueError:
                pass

    def _next_ref() -> str:
        nonlocal max_ref_id
        max_ref_id += 1
        return f"RBX{max_ref_id:04X}"

    for mp in meshparts:
        name_el = mp.find("./Properties/string[@name='Name']")
        mp_name = name_el.text if (name_el is not None and name_el.text) else ""
        grp = _match_group(mp_name)
        if grp:
            mp_by_group[grp] = (mp.attrib.get("referent", ""), mp)
            gtex = group_textures.get(grp) or {}
            sa = mp.find("Item[@class='SurfaceAppearance']")
            if sa is not None and gtex:
                sa_props = sa.find("Properties")
                if sa_props is not None:
                    for prop_name in ("ColorMap", "NormalMap", "RoughnessMap", "MetalnessMap"):
                        url_val = gtex.get(prop_name)
                        if not url_val:
                            continue
                        content_el = sa_props.find(f"Content[@name='{prop_name}']")
                        if content_el is None:
                            content_el = ET.SubElement(sa_props, "Content", {"name": prop_name})
                        content_el.clear()
                        content_el.attrib["name"] = prop_name
                        ET.SubElement(content_el, "url").text = url_val

    # Emit Motor6D + Attachment for any `rbx.Asset` a.joint(...) definitions not already motorized
    if manifest_joints and meshparts:
        existing_p1 = {
            el.text
            for el in model.findall(".//Item[@class='Motor6D']/Properties/Ref[@name='Part1']")
            if el.text
        }
        root_ref = (mp_by_group.get("main") or (meshparts[0].attrib.get("referent", ""), meshparts[0]))[0]
        root_mp = (mp_by_group.get("main") or (meshparts[0].attrib.get("referent", ""), meshparts[0]))[1]
        for jname, jinfo in sorted(manifest_joints.items()):
            if not isinstance(jinfo, dict):
                continue
            jgrp = str(jinfo.get("group") or jname)
            target = mp_by_group.get(jgrp)
            if target is None or target[0] == root_ref or target[0] in existing_p1:
                continue
            target_ref, target_mp = target
            anch = target_mp.find("./Properties/bool[@name='Anchored']")
            if anch is not None:
                anch.text = "false"
            pivot = jinfo.get("pivot") or jinfo.get("at") or [0.0, 0.0, 0.0]
            px, py, pz = (float(pivot[i]) if i < len(pivot) else 0.0 for i in range(3))

            att = ET.SubElement(root_mp, "Item", {"class": "Attachment", "referent": _next_ref()})
            ap = ET.SubElement(att, "Properties")
            ET.SubElement(ap, "string", {"name": "Name"}).text = f"{jname}_Attachment"
            cf_a = ET.SubElement(ap, "CoordinateFrame", {"name": "CFrame"})
            for tag, val in zip(
                ("X", "Y", "Z", "R00", "R01", "R02", "R10", "R11", "R12", "R20", "R21", "R22"),
                (px, py, pz, 1, 0, 0, 0, 1, 0, 0, 0, 1),
            ):
                ET.SubElement(cf_a, tag).text = f"{float(val):.6g}"

            m6d = ET.SubElement(root_mp, "Item", {"class": "Motor6D", "referent": _next_ref()})
            mp_p = ET.SubElement(m6d, "Properties")
            ET.SubElement(mp_p, "string", {"name": "Name"}).text = f"{jname}_Motor6D"
            ET.SubElement(mp_p, "Ref", {"name": "Part0"}).text = root_ref
            ET.SubElement(mp_p, "Ref", {"name": "Part1"}).text = target_ref
            for cf_name, pos in (("C0", (px, py, pz)), ("C1", (0.0, 0.0, 0.0))):
                cf_el = ET.SubElement(mp_p, "CoordinateFrame", {"name": cf_name})
                for tag, val in zip(
                    ("X", "Y", "Z", "R00", "R01", "R02", "R10", "R11", "R12", "R20", "R21", "R22"),
                    (*pos, 1, 0, 0, 0, 1, 0, 0, 0, 1),
                ):
                    ET.SubElement(cf_el, tag).text = f"{float(val):.6g}"
            ET.SubElement(mp_p, "bool", {"name": "Enabled"}).text = "true"
            existing_p1.add(target_ref)

    try:
        ET.indent(tree, space="  ")
    except AttributeError:
        pass
    os.makedirs(os.path.dirname(os.path.abspath(out_rbxmx_path)), exist_ok=True)
    tree.write(out_rbxmx_path, encoding="utf-8", xml_declaration=True)
    return os.path.abspath(out_rbxmx_path)


def run_golden_asset_pipeline(
    build_script_path: str,
    out_dir: str,
    name: str,
    engines: str = "roblox",
    preview: bool = True,
    run_lods: bool = True,
    blender_bin: str | None = None,
    clean_cad_topo: bool = True,
) -> dict[str, Any]:
    """Execute an authentic `rbx.Asset(..., low=True, clean_cad_topo=True)` build script via Blender 5.2 and run the v4-v8 downstream stack.

    Propagates `PARALLAX_CLEAN_CAD_TOPO="1"` / `"0"` into Blender child environments and records
    `"clean_cad_topo"` in the returned report JSON.
    Respects `rbx.Asset`'s per-material groups, `rbx_uvparts`, `rbx_bake`, scanned PBR maps,
    and `game_fidelity`, then cleanly produces:
      - `<out_dir>/<name>.glb` (multi-material glTF preserving every group's scanned PBR maps)
      - `<out_dir>/<name>.blend` (with `LOD0..LOD3` when `run_lods=True`)
      - `<out_dir>/<name>.rbxmx` (valid Roblox Studio XML with per-material `SurfaceAppearance` & `Motor6D`)
      - `<out_dir>/export/<engine>/...` (multi-engine exports via `kit/engines`)
      - `<out_dir>/preview.html` (interactive Three.js turntable via `preview_viewer.py` when `preview=True`)
    """
    if not os.path.isfile(build_script_path):
        raise FileNotFoundError(f"rbx.Asset build script not found: {build_script_path}")

    clean_cad_topo_flag = bool(clean_cad_topo)
    clean_cad_topo_env = "1" if clean_cad_topo_flag else "0"
    engine_list = _parse_golden_engines(engines)
    exe = find_blender_exe(blender_bin)
    if not exe or not os.path.isfile(exe):
        raise RuntimeError("Blender 5.2+ executable not found; install Blender or set BLENDER / KIT_BLENDER")

    abs_out = os.path.abspath(out_dir)
    os.makedirs(abs_out, exist_ok=True)
    golden_build_dir = os.path.join(abs_out, "_rbx_build")
    models_dir = os.path.join(golden_build_dir, "models")
    tex_out_dir = os.path.join(abs_out, "textures")
    os.makedirs(golden_build_dir, exist_ok=True)
    os.makedirs(tex_out_dir, exist_ok=True)

    timings: dict[str, float] = {}
    t_all = time.time()

    # Step 1: Execute the authentic rbx.Asset(..., low=True) build script in Blender 5.2
    t0 = time.time()
    rbx_env = dict(os.environ)
    rbx_env["KIT_BUILD"] = golden_build_dir
    rbx_env.setdefault("KIT_GAME", "none")
    rbx_env["PARALLAX_CLEAN_CAD_TOPO"] = clean_cad_topo_env

    rbx_cmd = [
        exe,
        "-b",
        "--factory-startup",
        "--python-exit-code",
        "2",
        "-P",
        os.path.abspath(build_script_path),
        "--",
        "--no-preview",
    ]
    rbx_proc = subprocess.run(
        rbx_cmd,
        capture_output=True,
        text=True,
        cwd=REPO,
        env=rbx_env,
        timeout=1800,
        encoding="utf-8",
        errors="replace",
    )
    timings["rbx_build_s"] = round(time.time() - t0, 2)
    rbx_report = _last_json_line(rbx_proc.stdout) or {}
    if rbx_proc.returncode != 0:
        tail = ((rbx_proc.stderr or "") + "\n" + (rbx_proc.stdout or "")).strip().splitlines()[-25:]
        raise RuntimeError(
            f"Golden rbx.Asset build failed (rc={rbx_proc.returncode}): " + " | ".join(tail[-15:])
        )

    # Locate built .blend and .manifest.json under golden_build_dir/models
    rbx_asset_name = str(rbx_report.get("asset") or "").strip()
    rbx_blend: str | None = None
    rbx_manifest_path: str | None = None
    if rbx_asset_name:
        cand_b = os.path.join(models_dir, f"{rbx_asset_name}.blend")
        cand_m = os.path.join(models_dir, f"{rbx_asset_name}.manifest.json")
        if os.path.isfile(cand_b):
            rbx_blend = cand_b
        if os.path.isfile(cand_m):
            rbx_manifest_path = cand_m

    if os.path.isdir(models_dir):
        if rbx_manifest_path is None:
            manifests = sorted(fn for fn in os.listdir(models_dir) if fn.endswith(".manifest.json"))
            if manifests:
                rbx_manifest_path = os.path.join(models_dir, manifests[0])
                if not rbx_asset_name:
                    rbx_asset_name = manifests[0][: -len(".manifest.json")]
        if rbx_blend is None:
            blends = sorted(
                fn for fn in os.listdir(models_dir)
                if fn.endswith(".blend") and not fn.endswith("_high.blend")
            )
            if blends:
                rbx_blend = os.path.join(models_dir, blends[0])
                if not rbx_asset_name:
                    rbx_asset_name = blends[0][: -len(".blend")]

    if not rbx_blend or not os.path.isfile(rbx_blend):
        raise RuntimeError(
            f"Golden rbx.Asset build script {os.path.basename(build_script_path)} did not emit a .blend under {models_dir}"
        )

    manifest_data: dict[str, Any] = {}
    if rbx_manifest_path and os.path.isfile(rbx_manifest_path):
        with open(rbx_manifest_path, encoding="utf-8") as fh:
            manifest_data = json.load(fh)

    # Step 2: Preserve every per-material baked PBR texture untouched (byte-for-byte copy)
    group_textures: dict[str, dict[str, str]] = {}
    channel_map = {
        "color": "ColorMap",
        "normal": "NormalMap",
        "rough": "RoughnessMap",
        "metal": "MetalnessMap",
    }
    manifest_groups = manifest_data.get("groups") or {}
    for grp_name, grp_info in manifest_groups.items():
        if not isinstance(grp_info, dict):
            continue
        gtex_in = grp_info.get("textures") or {}
        if not isinstance(gtex_in, dict):
            continue
        gtex_out: dict[str, str] = {}
        for k_src, k_rbx in channel_map.items():
            rel = gtex_in.get(k_src)
            if not rel:
                continue
            src_p = rel if os.path.isabs(rel) else os.path.normpath(os.path.join(REPO, rel))
            if not os.path.isfile(src_p):
                cand = os.path.join(models_dir, "textures", os.path.basename(rel))
                if os.path.isfile(cand):
                    src_p = cand
            if os.path.isfile(src_p):
                dst_bn = os.path.basename(src_p)
                dst_p = os.path.join(tex_out_dir, dst_bn)
                shutil.copy2(src_p, dst_p)
                gtex_out[k_rbx] = f"textures/{dst_bn}"
        if gtex_out:
            group_textures[grp_name] = gtex_out

    # Also mirror any additional textures from models_dir/textures into abs_out/textures
    src_tex_dir = os.path.join(models_dir, "textures")
    if os.path.isdir(src_tex_dir):
        for fn in sorted(os.listdir(src_tex_dir)):
            sp = os.path.join(src_tex_dir, fn)
            dp = os.path.join(tex_out_dir, fn)
            if os.path.isfile(sp) and not os.path.isfile(dp):
                shutil.copy2(sp, dp)

    # Step 3: Run clean v4-v8 downstream Blender pass (GLB, LOD0..LOD3, roblox_emit/multi-engine, audits)
    t1 = time.time()
    with tempfile.TemporaryDirectory(prefix="wf_golden_") as tmp:
        worker_script = os.path.join(tmp, "_golden_downstream.py")
        cfg_file = os.path.join(tmp, "_golden_cfg.json")
        with open(worker_script, "w", encoding="utf-8") as fh:
            fh.write(_build_golden_downstream_worker_script())
        with open(cfg_file, "w", encoding="utf-8") as fh:
            json.dump(
                {
                    "rbx_blend": os.path.abspath(rbx_blend),
                    "out_dir": abs_out,
                    "name": name,
                    "engines": engine_list,
                    "run_lods": bool(run_lods),
                    "clean_cad_topo": clean_cad_topo_flag,
                    "tex_out_dir": tex_out_dir,
                },
                fh,
                indent=2,
            )
        down_env = dict(os.environ)
        down_env["PARALLAX_CLEAN_CAD_TOPO"] = clean_cad_topo_env
        down_proc = subprocess.run(
            [exe, "-b", "--factory-startup", "--python-exit-code", "2", "-P", worker_script, "--", cfg_file],
            capture_output=True,
            text=True,
            cwd=REPO,
            env=down_env,
            timeout=1200,
            encoding="utf-8",
            errors="replace",
        )
        down_res = _last_json_line(down_proc.stdout, marker="WEAPON_FORGE_GOLDEN_OK ")
        if down_proc.returncode != 0 or not down_res or not down_res.get("ok"):
            tail = ((down_proc.stderr or "") + "\n" + (down_proc.stdout or "")).strip().splitlines()[-15:]
            raise RuntimeError(
                f"Golden downstream Blender worker failed (rc={down_proc.returncode}): " + " | ".join(tail[-6:])
            )
    timings["downstream_blender_s"] = round(time.time() - t1, 2)

    # Step 4: Wire per-material SurfaceAppearance maps + rbx.Asset Motor6D joints into final .rbxmx
    rbxmx_final_path: str | None = None
    raw_rbxmx = down_res.get("rbxmx_raw_path")
    if raw_rbxmx and os.path.isfile(raw_rbxmx):
        # Mirror preserved per-material textures next to export/roblox/*.rbxmx as well
        rbx_exp_tex = os.path.join(os.path.dirname(raw_rbxmx), "textures")
        os.makedirs(rbx_exp_tex, exist_ok=True)
        for fn in sorted(os.listdir(tex_out_dir)):
            sp = os.path.join(tex_out_dir, fn)
            if os.path.isfile(sp):
                shutil.copy2(sp, os.path.join(rbx_exp_tex, fn))

        manifest_joints = manifest_data.get("joints") if isinstance(manifest_data, dict) else None
        _wire_per_material_rbxmx(
            raw_rbxmx,
            raw_rbxmx,
            rbx_asset_name or name,
            group_textures,
            manifest_joints=manifest_joints,
        )
        rbxmx_final_path = os.path.abspath(os.path.join(abs_out, f"{name}.rbxmx"))
        shutil.copy2(raw_rbxmx, rbxmx_final_path)

    # Step 5: Interactive preview.html via preview_viewer.py (no Blender launch needed on .glb)
    preview_html: str | None = None
    if preview:
        t2 = time.time()
        glb_src = down_res.get("glb_path")
        if glb_src and os.path.isfile(glb_src):
            prev_out = os.path.abspath(os.path.join(abs_out, "preview.html"))
            prev_proc = subprocess.run(
                [sys.executable, PREVIEW_VIEWER, os.path.abspath(glb_src), "--out", prev_out, "--no-open"],
                capture_output=True,
                text=True,
                cwd=REPO,
                timeout=180,
                encoding="utf-8",
                errors="replace",
            )
            if prev_proc.returncode == 0 and os.path.isfile(prev_out):
                preview_html = prev_out
        timings["preview_s"] = round(time.time() - t2, 2)

    rbx_facts = rbx_report.get("facts") if isinstance(rbx_report, dict) else {}
    if not isinstance(rbx_facts, dict):
        rbx_facts = {}
    timings["total_s"] = round(time.time() - t_all, 2)

    summary = {
        "status": "pass",
        "mode": "golden",
        "name": name,
        "clean_cad_topo": clean_cad_topo_flag,
        "build_script": os.path.abspath(build_script_path),
        "rbx_asset_name": rbx_asset_name or name,
        "rbx_status": rbx_report.get("status"),
        "rbx_summary": rbx_report.get("summary"),
        "rbx_manifest": os.path.abspath(rbx_manifest_path) if rbx_manifest_path else None,
        "rbx_blend": os.path.abspath(rbx_blend),
        "rbx_groups": sorted(manifest_groups.keys()),
        "rbx_facts": {
            "low": rbx_facts.get("low"),
            "uv_parts": rbx_facts.get("uv_parts"),
            "game_fidelity": rbx_facts.get("game_fidelity"),
        },
        "group_textures": group_textures,
        "engines": engine_list,
        "game_tris": int(down_res.get("game_tris", 0)),
        "quad_rate": float(down_res.get("quad_rate", 0.0)),
        "part_count": int(down_res.get("part_count", 0)),
        "unique_material_slots": int(down_res.get("unique_material_slots", 0)),
        "materials": down_res.get("materials") or [],
        "preserved_images": down_res.get("preserved_images") or [],
        "topo_audit": down_res.get("topo_audit") or {},
        "craft_audit": down_res.get("craft_audit") or {},
        "lod_chain": down_res.get("lod_chain") or {},
        "blend_path": down_res.get("blend_path"),
        "glb_path": down_res.get("glb_path"),
        "rbxmx_path": rbxmx_final_path,
        "preview_html": preview_html,
        "exports": down_res.get("exports") or {},
        "timings": timings,
    }
    with open(os.path.join(abs_out, f"{name}_summary.json"), "w", encoding="utf-8") as fh:
        json.dump(summary, fh, indent=2, default=str)
    return summary


# ---------------------------------------------------------------------------
# 5. CLI Entrypoint (`python kit/tools/weapon_forge.py golden|trellis|cad|hybrid|cutout ...`)
# ---------------------------------------------------------------------------


def _load_anchor_arg(raw: str | None) -> dict[str, Any]:
    if not raw:
        return {}
    if os.path.isfile(raw):
        with open(raw, encoding="utf-8") as fh:
            return json.load(fh)
    return json.loads(raw)


def build_parser() -> argparse.ArgumentParser:
    ap = argparse.ArgumentParser(
        prog="weapon_forge.py",
        description="Parallax 3D v9.0 Golden Route & Unified Hybrid Production Forge (rbx.Asset low=True + build123d CPU CAD + MIT TRELLIS.2-4B + v4-v8 Export).",
    )
    sub = ap.add_subparsers(dest="cmd", required=True)

    # golden
    p_go = sub.add_parser(
        "golden",
        help="Parallax Golden Route: authentic rbx.Asset(..., low=True, clean_cad_topo=True) build -> LODs -> .glb -> .rbxmx -> preview.html",
    )
    p_go.add_argument("build_script", help="Path to rbx.Asset(..., low=True) Python build script")
    p_go.add_argument("--out", required=True, help="Output directory")
    p_go.add_argument("--name", required=True, help="Asset name")
    p_go.add_argument(
        "--engines",
        default="roblox",
        help="Target engine(s): roblox|godot4|unreal5|unity|all (or comma-separated list)",
    )
    p_go.add_argument("--no-preview", action="store_true", help="Skip preview.html generation")
    p_go.add_argument("--no-lods", action="store_true", help="Skip LOD1..LOD3 generation")
    p_go.add_argument(
        "--clean-cad-topo",
        action=argparse.BooleanOptionalAction,
        default=True,
        help="Enable clean CAD quad topology pass via PARALLAX_CLEAN_CAD_TOPO (default: True; use --no-clean-cad-topo to disable)",
    )
    p_go.add_argument("--blender", default=None, help="Optional explicit Blender 5.2+ executable path")

    # trellis
    p_tr = sub.add_parser("trellis", help="Concept PNG -> BiRefNet -> TRELLIS.2-4B (organic ornaments) -> sharpen -> CPU retopo/bake/export")
    p_tr.add_argument("concept_png", help="Concept art PNG path")
    p_tr.add_argument("--out", required=True, help="Output directory")
    p_tr.add_argument("--name", required=True, help="Asset name")
    p_tr.add_argument("--target-tris", type=int, default=14000)
    p_tr.add_argument("--res", type=int, default=1024, choices=(512, 1024))
    p_tr.add_argument("--seed", type=int, default=42)
    p_tr.add_argument("--engine", default="roblox", choices=VALID_ENGINES)
    p_tr.add_argument("--use-colab", action="store_true")
    p_tr.add_argument("--no-consolidate", action="store_true")
    p_tr.add_argument("--raw-glb", default=None, help="Optional already-generated TRELLIS.2 GLB")
    p_tr.add_argument("--bake-res", type=int, default=2048)
    p_tr.add_argument("--bake-samples", type=int, default=16)
    p_tr.add_argument(
        "--part-kind",
        default="organic_ornament",
        choices=VALID_TRELLIS_PART_KINDS,
        help="Part family (default: organic_ornament; hardsurface_whole refused by SKILL.md Graveyard rule)",
    )
    p_tr.add_argument(
        "--allow-whole-hardsurface",
        action="store_true",
        help="Explicitly override SKILL.md Graveyard refusal for non-shipping experiments",
    )
    p_tr.add_argument("--no-sharpen", action="store_true", help="Skip kit/gen/sharpen_part.py pre-import hook")

    # cad
    p_cad = sub.add_parser("cad", help="build123d CAD script -> OpenCASCADE HIGH/LOW -> retopo/bake/Smart PBR/export")
    p_cad.add_argument("cad_script", help="build123d Python script path")
    p_cad.add_argument("--out", required=True, help="Output directory")
    p_cad.add_argument("--name", required=True, help="Asset name")
    p_cad.add_argument("--target-tris", type=int, default=14000)
    p_cad.add_argument("--engine", default="roblox", choices=VALID_ENGINES)
    p_cad.add_argument("--preset", default="anodized_gunmetal")
    p_cad.add_argument("--bake-res", type=int, default=2048)
    p_cad.add_argument("--bake-samples", type=int, default=16)

    # hybrid
    p_hy = sub.add_parser("hybrid", help="Hybrid build123d CAD + MIT TRELLIS.2 sculpted fusion & unified bake")
    p_hy.add_argument("cad_input", help="CAD script (.py) or mesh/blend (.blend/.glb/.obj)")
    p_hy.add_argument("trellis_input", help="Concept PNG or pre-generated TRELLIS.2 GLB")
    p_hy.add_argument("--out", required=True, help="Output directory")
    p_hy.add_argument("--name", required=True, help="Asset name")
    p_hy.add_argument("--anchor", default="{}", help="Anchor spec JSON string or path to JSON file")
    p_hy.add_argument("--target-tris", type=int, default=14000)
    p_hy.add_argument("--res", type=int, default=1024, choices=(512, 1024))
    p_hy.add_argument("--seed", type=int, default=42)
    p_hy.add_argument("--engine", default="roblox", choices=VALID_ENGINES)
    p_hy.add_argument("--use-colab", action="store_true")
    p_hy.add_argument("--preset", default="anodized_gunmetal")
    p_hy.add_argument("--bake-res", type=int, default=2048)
    p_hy.add_argument("--bake-samples", type=int, default=16)

    # cutout
    p_cut = sub.add_parser("cutout", help="Cut out concept PNG via MIT BiRefNet (with Tier 0 fallback)")
    p_cut.add_argument("concept_png", help="Input concept PNG")
    p_cut.add_argument("--out", required=True, help="Output RGBA PNG path")

    return ap


def main(argv: list[str] | None = None) -> int:
    ap = build_parser()
    try:
        args = ap.parse_args(sys.argv[1:] if argv is None else argv)
    except SystemExit as exc:
        return int(exc.code) if isinstance(exc.code, int) else 1

    try:
        if args.cmd == "cutout":
            rgba = cutout_concept_birefnet(args.concept_png, args.out)
            return emit("pass", f"weapon_forge cutout: wrote {rgba}", "pass to trellis or hybrid", rgba_path=rgba)
        if args.cmd == "golden":
            res = run_golden_asset_pipeline(
                args.build_script,
                args.out,
                args.name,
                engines=args.engines,
                preview=not args.no_preview,
                run_lods=not args.no_lods,
                blender_bin=args.blender,
                clean_cad_topo=bool(args.clean_cad_topo),
            )
        elif args.cmd == "trellis":
            res = run_trellis_to_game_asset(
                args.concept_png,
                args.out,
                args.name,
                target_tris=args.target_tris,
                trellis_res=args.res,
                seed=args.seed,
                engine=args.engine,
                use_colab=args.use_colab,
                consolidate_parts=not args.no_consolidate,
                raw_glb=args.raw_glb,
                bake_res=args.bake_res,
                bake_samples=args.bake_samples,
                part_kind=args.part_kind,
                allow_whole_hardsurface=args.allow_whole_hardsurface,
                run_sharpen=not args.no_sharpen,
            )
        elif args.cmd == "cad":
            res = run_cad_to_game_asset(
                args.cad_script,
                args.out,
                args.name,
                target_tris=args.target_tris,
                engine=args.engine,
                preset=args.preset,
                bake_res=args.bake_res,
                bake_samples=args.bake_samples,
            )
        elif args.cmd == "hybrid":
            res = run_hybrid_asset(
                args.cad_input,
                args.trellis_input,
                _load_anchor_arg(args.anchor),
                args.out,
                args.name,
                target_tris=args.target_tris,
                trellis_res=args.res,
                seed=args.seed,
                engine=args.engine,
                use_colab=args.use_colab,
                preset=args.preset,
                bake_res=args.bake_res,
                bake_samples=args.bake_samples,
            )
        else:
            return emit("fail", f"weapon_forge: unknown command {args.cmd}", "use golden, trellis, cad, hybrid, or cutout")
    except Exception as exc:  # noqa: BLE001
        return emit("fail", f"weapon_forge {args.cmd} failed: {exc}", "inspect inputs and retry")

    status = str(res.get("status", "pass"))
    emit_payload = {k: v for k, v in res.items() if k != "status"}
    if status == "colab_bundle_ready":
        return emit(
            "colab_bundle_ready",
            f"weapon_forge {args.cmd} ({args.name}): Colab bundle ready at {res.get('bundle_path')}",
            "upload bundle to Colab GPU worker and re-run with --raw-glb",
            **emit_payload,
        )
    if args.cmd == "golden":
        return emit(
            "pass",
            f"weapon_forge golden ({args.name}): {res.get('game_tris', 0):,} tris across "
            f"{len(res.get('rbx_groups') or [])} material group(s), {res.get('unique_material_slots', 0)} material slot(s)",
            f"open {res.get('preview_html') or res.get('glb_path')}",
            **emit_payload,
        )
    return emit(
        "pass",
        f"weapon_forge {args.cmd} ({args.name}): {res.get('raw_tris', 0):,} -> {res.get('game_tris', 0):,} tris "
        f"(quads {res.get('quad_rate', 0.0):.1%}, sil {res.get('silhouette_retention', 0.0):.1%})",
        f"open {res.get('preview_html') or res.get('glb_path')}",
        **emit_payload,
    )


if __name__ == "__main__":
    sys.exit(main())
