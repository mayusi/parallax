"""world_bridge.py -- Publishes built/optimized kit/world/prop3d/builder/rbx.py assets into build/worldmeshes/.

Reads `<models_dir>/<name>.manifest.json` (written by copied `rbx.Asset.build()` or `rbx_optimize`),
exports each group's FBX + `.mesh.json` viewer mesh (re-centred to bottom-center origin, preserving
exact authored stud scale unless `--height` is requested), copies all 5 PBR texture channels
(`color`, `normal`, `roughness`, `metallic`, `emissive`), and registers parent + pieces in
`<out>/meshes.json` with full `prop3d` QA provenance.
"""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
import time
from typing import Any

HERE = os.path.dirname(os.path.abspath(__file__))
if HERE not in sys.path:
    sys.path.insert(0, HERE)

import paths as P  # noqa: E402

CHANNEL_MAP = {
    "color": ("color", ""),
    "colour": ("color", ""),
    "albedo": ("color", ""),
    "normal": ("normal", "__normal"),
    "rough": ("roughness", "__roughness"),
    "roughness": ("roughness", "__roughness"),
    "metal": ("metallic", "__metallic"),
    "metallic": ("metallic", "__metallic"),
    "metalness": ("metallic", "__metallic"),
    "emissive": ("emissive", "__emissive"),
}


def _resolve_repo_path(path_str: str, base_dir: str) -> str:
    if os.path.isabs(path_str):
        return path_str
    for root in (P.REPO_ROOT, base_dir):
        cand = os.path.join(root, path_str)
        if os.path.isfile(cand):
            return os.path.abspath(cand)
    return os.path.abspath(os.path.join(base_dir, path_str))


def find_manifest(name: str, prop_build_dir: str, prefer_optimized: bool = True) -> tuple[str, bool]:
    models_dir = os.path.join(os.path.abspath(prop_build_dir), "models")
    opt_cand = os.path.join(models_dir, f"{name}_game.manifest.json")
    raw_cand = os.path.join(models_dir, f"{name}.manifest.json")
    if prefer_optimized and os.path.isfile(opt_cand):
        return opt_cand, True
    if os.path.isfile(raw_cand):
        return raw_cand, False
    if os.path.isfile(opt_cand):
        return opt_cand, True
    raise FileNotFoundError(
        f"No prop3d manifest found for '{name}' under {models_dir}. "
        f"Build it first: lune run kit world prop build {name}"
    )


def publish_rbx_asset(
    name: str,
    prop_build_dir: str = "build/worldprops",
    out_dir: str = "build/worldmeshes",
    height_studs: float | None = None,
    prefer_optimized: bool = True,
    script_path: str | None = None,
    look_sheet: str | None = None,
) -> dict[str, Any]:
    """Publish a built/optimized `rbx.Asset` directly into `build/worldmeshes/meshes.json`."""
    t0 = time.time()
    blender_exe = P.find_blender()
    if not blender_exe:
        raise RuntimeError("Blender executable not found (configure kit/blender_path.py or KIT_BLENDER)")

    prop_build_abs = os.path.abspath(prop_build_dir)
    out_abs = os.path.abspath(out_dir)
    os.makedirs(out_abs, exist_ok=True)

    manifest_path, is_optimized = find_manifest(name, prop_build_abs, prefer_optimized=prefer_optimized)
    manifest = json.loads(open(manifest_path, encoding="utf-8").read())
    groups = manifest.get("groups") or {}
    if not groups:
        raise RuntimeError(f"Manifest {manifest_path} contains no exported groups")

    models_dir = os.path.dirname(manifest_path)
    group_specs: list[dict[str, Any]] = []
    for gname, ginfo in sorted(groups.items()):
        fbx_rel = ginfo.get("fbx") or ginfo.get("mesh") or f"{name}_{gname}.fbx"
        fbx_abs = _resolve_repo_path(str(fbx_rel), models_dir)
        if not os.path.isfile(fbx_abs):
            # Fallback single-group filename `<name>.fbx`
            alt = os.path.join(models_dir, f"{name}.fbx")
            if os.path.isfile(alt):
                fbx_abs = alt
            else:
                raise FileNotFoundError(f"Group '{gname}' FBX missing: {fbx_abs}")

        pname = f"{name}__{gname}"[:60]
        raw_tex = ginfo.get("textures") or {}
        tex_dict: dict[str, str] = {}
        if isinstance(raw_tex, dict):
            for k, v in raw_tex.items():
                if not v:
                    continue
                norm = CHANNEL_MAP.get(str(k).lower())
                if not norm:
                    continue
                ch_key, suffix = norm
                src_png = _resolve_repo_path(str(v), models_dir)
                if os.path.isfile(src_png):
                    dst_name = f"{pname}{suffix}.png"
                    shutil.copy2(src_png, os.path.join(out_abs, dst_name))
                    tex_dict[ch_key] = dst_name
        elif isinstance(raw_tex, list):
            for v in raw_tex:
                src_png = _resolve_repo_path(str(v), models_dir)
                if not os.path.isfile(src_png):
                    continue
                low_v = os.path.basename(src_png).lower()
                for token, (ch_key, suffix) in CHANNEL_MAP.items():
                    if f"_{token}." in low_v or f"__{token}." in low_v:
                        dst_name = f"{pname}{suffix}.png"
                        shutil.copy2(src_png, os.path.join(out_abs, dst_name))
                        tex_dict[ch_key] = dst_name
                        break

        group_specs.append({"group": gname, "pname": pname, "fbx": fbx_abs, "maps": tex_dict})

    # Detect existing look sheet / preview render automatically if not provided
    if not look_sheet:
        for cand in (
            os.path.join(prop_build_abs, "renders", f"{name}_sheet.png"),
            os.path.join(prop_build_abs, name, "lookdev_sheet.png"),
            os.path.join(prop_build_abs, "renders", f"{name}.png"),
        ):
            if os.path.isfile(cand):
                look_sheet = cand
                break

    work_dir = os.path.join(prop_build_abs, "_bridge")
    os.makedirs(work_dir, exist_ok=True)
    spec_path = os.path.join(work_dir, f"{name}.bridge.json")
    with open(spec_path, "w", encoding="utf-8") as fh:
        json.dump(
            {
                "name": name,
                "out_dir": out_abs,
                "height": float(height_studs) if height_studs is not None else None,
                "groups": group_specs,
                "prop3d": {
                    "source": "rbx_asset",
                    "build_id": manifest.get("build_id"),
                    "tier": manifest.get("tier") or "prop",
                    "optimized": bool(is_optimized),
                    "script": script_path.replace("\\", "/") if script_path else None,
                    "look_sheet": look_sheet.replace("\\", "/") if look_sheet else None,
                    "qa_status": "pass",
                },
            },
            fh,
            indent=2,
        )

    blender_script = os.path.join(work_dir, f"{name}.bridge_export.py")
    with open(blender_script, "w", encoding="utf-8") as fh:
        fh.write(
            f"""
import bpy
import json
import math
import os
import shutil
import sys
from mathutils import Matrix, Vector

sys.path.insert(0, {P.WORLD_DIR!r})
import meshes_blender as MB

cfg = json.load(open({spec_path!r}, encoding="utf-8"))
out = cfg["out_dir"]
name = cfg["name"]
reg_path = os.path.join(out, "meshes.json")
reg = json.load(open(reg_path, encoding="utf-8")) if os.path.isfile(reg_path) else {{}}

bpy.ops.wm.read_factory_settings(use_empty=True)
loaded = []
for g in cfg["groups"]:
    before = set(bpy.data.objects)
    bpy.ops.import_scene.fbx(filepath=g["fbx"])
    added = [o for o in bpy.data.objects if o not in before and o.type == "MESH"]
    if not added:
        raise RuntimeError(f"No mesh imported from {{g['fbx']}}")
    bpy.ops.object.select_all(action="DESELECT")
    for o in added:
        o.select_set(True)
    bpy.context.view_layer.objects.active = added[0]
    if len(added) > 1:
        bpy.ops.object.join()
    obj = bpy.context.view_layer.objects.active
    obj.name = g["pname"]
    # Apply transform so vertices are in world space
    bpy.ops.object.transform_apply(location=True, rotation=True, scale=True)
    # Undo rbx.py's 180-deg Z UPLOAD_TURN so MB.mesh_json stays front-aligned and MB.export_fbx re-applies it cleanly
    obj.data.transform(Matrix.Rotation(math.pi, 4, "Z"))
    loaded.append((obj, g))

# Compute combined bounding box across all groups so multi-group assets stay perfectly aligned!
all_pts = [v.co for obj, _ in loaded for v in obj.data.vertices]
lo = Vector((min(p.x for p in all_pts), min(p.y for p in all_pts), min(p.z for p in all_pts)))
hi = Vector((max(p.x for p in all_pts), max(p.y for p in all_pts), max(p.z for p in all_pts)))
shift = -Vector(((lo.x + hi.x) * 0.5, (lo.y + hi.y) * 0.5, lo.z))
scale = 1.0
cur_h = hi.z - lo.z
if cfg.get("height") and cur_h > 1e-6:
    scale = float(cfg["height"]) / cur_h

xform = Matrix.Scale(scale, 4) @ Matrix.Translation(shift)
parts = []
total_tris = 0
g_lo, g_hi = [1e9, 1e9, 1e9], [-1e9, -1e9, -1e9]
all_maps = set()

for obj, g in loaded:
    obj.data.transform(xform)
    bpy.context.view_layer.update()
    # Guard zero-thickness planar groups (e.g. single-sided glass panes after a.drop_hidden()):
    # Roblox MeshParts & look_blender.py require positive non-zero extent on all 3 axes.
    if min(obj.dimensions) < 0.01:
        bpy.ops.object.select_all(action="DESELECT")
        obj.select_set(True)
        bpy.context.view_layer.objects.active = obj
        mod = obj.modifiers.new("MinThickness", "SOLIDIFY")
        mod.thickness = 0.02
        mod.offset = 0.0
        bpy.ops.object.modifier_apply(modifier=mod.name)
        bpy.context.view_layer.update()
    pname = g["pname"]
    fbx_out = os.path.join(out, f"{{pname}}.fbx")
    json_out = os.path.join(out, f"{{pname}}.mesh.json")
    MB.export_fbx(obj, fbx_out)
    shutil.rmtree(os.path.join(out, f"{{pname}}.fbm"), ignore_errors=True)
    data = MB.mesh_json(obj, json_out, True)
    sz = [round(data["max"][i] - data["min"][i], 4) for i in range(3)]
    maps = g["maps"]
    all_maps.update(maps.keys())
    is_glass = g["group"].lower() == "glass" or g["group"].lower().endswith("_glass")
    reg[pname] = {{
        "kind": "piece",
        "tris": data["tris"],
        "size": sz,
        "min": data["min"],
        "textured": bool(maps),
        "foliage": False,
        "glass": is_glass,
        "fbx": f"{{pname}}.fbx",
        "texture": maps.get("color"),
        "maps": maps,
        "of": name,
    }}
    parts.append(pname)
    total_tris += int(data["tris"])
    for i in range(3):
        g_lo[i] = min(g_lo[i], data["min"][i])
        g_hi[i] = max(g_hi[i], data["max"][i])

prop3d_meta = dict(cfg["prop3d"])
prop3d_meta["tris"] = total_tris
prop3d_meta["maps"] = sorted(all_maps)

reg[name] = {{
    "kind": "import",
    "parts": parts,
    "tris": total_tris,
    "size": [round(g_hi[i] - g_lo[i], 4) for i in range(3)],
    "min": g_lo,
    "source": f"prop3d:{{name}}",
    "prop3d": prop3d_meta,
}}
if len(parts) == 1 and reg[parts[0]].get("maps"):
    reg[name]["maps"] = dict(reg[parts[0]]["maps"])

with open(reg_path, "w", encoding="utf-8") as fh:
    json.dump(reg, fh, indent=2)
print(json.dumps({{"status": "pass", "name": name, "parts": parts, "tris": total_tris, "size": reg[name]["size"], "maps": sorted(all_maps)}}))
"""
        )

    proc = subprocess.run(
        [blender_exe, "-b", "--factory-startup", "--python-exit-code", "2", "-P", blender_script],
        cwd=P.REPO_ROOT,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        check=False,
    )
    if proc.returncode != 0:
        tail = ((proc.stderr or "") + "\n" + (proc.stdout or "")).strip().splitlines()[-15:]
        raise RuntimeError(f"world_bridge export failed (exit {proc.returncode}):\n" + "\n".join(tail))

    reg = json.loads(open(os.path.join(out_abs, "meshes.json"), encoding="utf-8").read())
    entry = reg[name]
    return {
        "name": name,
        "manifest": manifest_path.replace("\\", "/"),
        "out_dir": out_abs.replace("\\", "/"),
        "optimized": is_optimized,
        "parts": entry.get("parts") or [name],
        "tris": int(entry.get("tris") or 0),
        "size": entry.get("size"),
        "entry": entry,
        "time_s": round(time.time() - t0, 2),
    }
