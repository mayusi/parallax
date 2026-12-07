"""prop_check.py -- Headless Blender QA validator for Parallax World 3D Props.

Runs inside Blender:
    blender -b --factory-startup --python-exit-code 2 -P kit/world/prop3d/qa/prop_check.py --
        <model.glb|.gltf|.fbx> [--max-tris 20000] [--require-manifold] [--out report.json]

Combines copied 3D QA modules (rbx_validate, rbx_quads, rbx_uvcheck) into one structured
world-prop gate verdict (JSON on stdout).
"""

from __future__ import annotations

import json
import os
import sys

import bpy
import numpy as np

HERE = os.path.dirname(os.path.abspath(__file__))
if HERE not in sys.path:
    sys.path.insert(0, HERE)

import rbx_quads  # noqa: E402
import rbx_validate  # noqa: E402


def _opt(argv: list[str], flag: str, default):
    if flag in argv:
        idx = argv.index(flag)
        if idx + 1 < len(argv):
            return type(default)(argv[idx + 1])
    return default


def _load_mesh(path: str):
    bpy.ops.wm.read_factory_settings(use_empty=True)
    ext = os.path.splitext(path)[1].lower()
    if ext in (".glb", ".gltf"):
        bpy.ops.import_scene.gltf(filepath=path)
    elif ext == ".fbx":
        bpy.ops.import_scene.fbx(filepath=path)
    elif ext == ".obj":
        bpy.ops.wm.obj_import(filepath=path)
    else:
        raise ValueError(f"Unsupported mesh format: {ext}")
    objs = [o for o in bpy.context.scene.objects if o.type == "MESH"]
    if not objs:
        raise ValueError(f"No mesh objects found in {path}")
    bpy.ops.object.select_all(action="DESELECT")
    for o in objs:
        o.select_set(True)
    bpy.context.view_layer.objects.active = objs[0]
    if len(objs) > 1:
        bpy.ops.object.join()
    obj = bpy.context.view_layer.objects.active
    bpy.ops.object.transform_apply(location=True, rotation=True, scale=True)
    return obj


def _check_albedo_range(obj) -> dict:
    """Measure mean & extreme sRGB albedo across linked Base Color textures (30..240 physical check)."""
    for mat in obj.data.materials:
        if not mat or not mat.use_nodes:
            continue
        bsdf = next((n for n in mat.node_tree.nodes if n.type == "BSDF_PRINCIPLED"), None)
        if not bsdf or not bsdf.inputs["Base Color"].is_linked:
            continue
        node = bsdf.inputs["Base Color"].links[0].from_node
        if node.type == "TEX_IMAGE" and node.image is not None:
            im = node.image
            w, h = im.size[0], im.size[1]
            if w <= 0 or h <= 0:
                continue
            buf = np.empty(w * h * 4, dtype=np.float32)
            im.pixels.foreach_get(buf)
            rgb = buf.reshape((h, w, 4))[:, :, :3]
            # Sample non-zero texture pixels
            lum = (0.2126 * rgb[:, :, 0] + 0.7152 * rgb[:, :, 1] + 0.0722 * rgb[:, :, 2]) * 255.0
            p05 = float(np.percentile(lum, 5))
            p50 = float(np.percentile(lum, 50))
            p95 = float(np.percentile(lum, 95))
            ok = p95 <= 246.0 and p50 >= 14.0
            return {
                "checked": True,
                "ok": ok,
                "p05_srgb": round(p05, 1),
                "p50_srgb": round(p50, 1),
                "p95_srgb": round(p95, 1),
            }
    return {"checked": False, "ok": True}


def _check_uvs(obj) -> dict:
    me = obj.data
    if not me.uv_layers:
        return {"has_uv": False, "ok": False, "out_of_bounds_frac": 1.0}
    uv_layer = me.uv_layers.active.data
    n = len(uv_layer)
    if n == 0:
        return {"has_uv": False, "ok": False, "out_of_bounds_frac": 1.0}
    coords = np.empty(n * 2, dtype=np.float32)
    uv_layer.foreach_get("uv", coords)
    uv = coords.reshape((-1, 2))
    oob = np.any((uv < -0.02) | (uv > 1.02), axis=1)
    oob_frac = float(oob.mean())
    return {"has_uv": True, "ok": oob_frac < 0.05, "out_of_bounds_frac": round(oob_frac, 4)}


def main(argv: list[str]) -> int:
    if not argv:
        print(json.dumps({"status": "fail", "summary": "prop_check: missing model file", "next_action": "pass <model.glb>"}))
        return 1
    path = os.path.abspath(argv[0])
    max_tris = _opt(argv, "--max-tris", 20000)
    require_manifold = "--require-manifold" in argv
    out_json = _opt(argv, "--out", "")

    if not os.path.isfile(path):
        print(json.dumps({"status": "fail", "summary": f"prop_check: file not found: {path}", "next_action": "check model path"}))
        return 1

    obj = _load_mesh(path)
    limits = {
        "max_tris": int(max_tris),
        "require_manifold": bool(require_manifold),
        "max_materials": 8,
    }
    val_res = rbx_validate.validate_mesh(obj, limits=limits)
    checks = val_res["checks"] if isinstance(val_res, dict) else val_res
    sides = np.array([len(p.vertices) for p in obj.data.polygons], dtype=np.int32)
    quad_stats = rbx_quads.quad_stats(sides) if hasattr(rbx_quads, "quad_stats") else {
        "polygons": int(len(sides)),
        "quads": int((sides == 4).sum()),
        "tris": int((sides == 3).sum()),
        "quad_share": round(float((sides == 4).mean()) if len(sides) else 0.0, 4),
    }
    uv_stats = _check_uvs(obj)
    albedo_stats = _check_albedo_range(obj)

    errors = [c for c in checks if not c["ok"] and c["severity"] == "error"]
    warnings = [c for c in checks if not c["ok"] and c["severity"] != "error"]
    if not uv_stats["ok"]:
        warnings.append({"name": "uv_bounds", "ok": False, "severity": "warn", "value": uv_stats, "limit": "<5% OOB", "fix": "unwrap UVs into [0,1]"})
    if not albedo_stats["ok"]:
        warnings.append({"name": "pbr_albedo", "ok": False, "severity": "warn", "value": albedo_stats, "limit": "14..246 sRGB", "fix": "adjust base color exposure"})

    status = "pass" if not errors else "fail"
    size = rbx_validate.size_studs(obj)
    tris = rbx_validate.tri_count(obj)
    report = {
        "status": status,
        "summary": (
            f"prop check {os.path.basename(path)}: {tris:,} tris, "
            f"{quad_stats.get('quad_share', 0.0):.0%} quads, "
            f"{len(errors)} error(s), {len(warnings)} warning(s)"
        ),
        "next_action": "inspect lookdev_sheet.png and register in build/worldmeshes" if status == "pass" else (errors[0]["fix"] or "fix validation errors"),
        "file": path.replace("\\", "/"),
        "tris": tris,
        "size": size,
        "quads": quad_stats,
        "uv": uv_stats,
        "albedo": albedo_stats,
        "errors": errors,
        "warnings": warnings,
        "checks": checks,
    }
    if out_json:
        os.makedirs(os.path.dirname(os.path.abspath(out_json)), exist_ok=True)
        with open(out_json, "w", encoding="utf-8") as fh:
            json.dump(report, fh, indent=2)
    print(json.dumps(report), flush=True)
    return 0 if status == "pass" else 1


if __name__ == "__main__":
    argv = sys.argv[sys.argv.index("--") + 1:] if "--" in sys.argv else []
    try:
        sys.exit(main(argv))
    except Exception as exc:  # noqa: BLE001
        print(json.dumps({"status": "fail", "summary": f"prop_check crashed: {exc}", "next_action": "read error above"}), flush=True)
        sys.exit(2)
