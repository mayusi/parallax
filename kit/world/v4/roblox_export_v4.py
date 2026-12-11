"""roblox_export_v4.py -- Dual-Target Blender-to-Roblox Studio Compiler for Parallax World v4.

Compiles a World v4 `.blend` scene + `scene_v4.json` cleanly into playable Roblox Studio assets:
  1. Exports organized Blender scene collections into Roblox-budgeted FBX + `.mesh.json` MeshParts
     (<= 19,500 tris each with automatic non-destructive Decimate guard & clean bottom-center origins)
  2. Registers all exported pieces into `build/worldmeshes/meshes.json` with PBR / tiling_pbr metadata
  3. Compiles all Enterable Building & Area POIs (`KitPoiDoor`, `KitPoiSwitch`, `KitPoiTerminal`,
     `KitPoiSeat`, `KitPoiArea`) via `kit/world/poi_builder.py` so `src/kit/PoiInteract.luau` drives them live!
  4. Emits a playable Roblox world blueprint JSON (`build/worlds/<name>_v4_roblox.json`) ready for
     `lune run kit world`, `world check`, `world nav --rigs r6,r15`, and `rojo serve`!

Usage:
    python kit/world/v4/roblox_export_v4.py <scene_v4.json> [--out-meshes build/worldmeshes] [--out-world build/worlds/<name>_v4_roblox.json]
"""

from __future__ import annotations

import argparse
import json
import os
import subprocess
import sys
import time
from typing import Any

HERE = os.path.dirname(os.path.abspath(__file__))
WORLD_DIR = os.path.dirname(HERE)
PROP3D_DIR = os.path.join(WORLD_DIR, "prop3d")
REPO_ROOT = os.path.abspath(os.path.join(WORLD_DIR, "..", ".."))
for _p in (HERE, WORLD_DIR, PROP3D_DIR):
    if _p not in sys.path:
        sys.path.insert(0, _p)

import paths as P  # noqa: E402
import poi_builder  # noqa: E402


_BLENDER_EXPORT_SCRIPT = r'''
import json, math, os, shutil, sys
import bpy
from mathutils import Vector

cfg_path = sys.argv[sys.argv.index("--") + 1]
cfg = json.load(open(cfg_path, encoding="utf-8"))
blend_path = cfg["blend_path"]
out_dir = cfg["out_meshes"]
name = cfg["name"]
max_tris = int(cfg.get("max_tris", 19500))
world_dir = cfg["world_dir"]
sys.path.insert(0, world_dir)
import meshes_blender as MB

bpy.ops.wm.open_mainfile(filepath=blend_path)
os.makedirs(out_dir, exist_ok=True)
reg_path = os.path.join(out_dir, "meshes.json")
reg = json.load(open(reg_path, encoding="utf-8")) if os.path.isfile(reg_path) else {}

# Export targeted playable collections as budgeted Roblox MeshParts!
target_cols = [
    ("Architecture", True),
    ("Street_And_Alley", True),
    ("Botanical_Foliage", False),
    ("Hero_Props_And_Clutter", False),
]

exported = []
for col_name, collide in target_cols:
    col = bpy.data.collections.get(col_name)
    if not col:
        continue
    mesh_objs = [o for o in col.all_objects if o.type == "MESH" and not o.hide_render and len(o.data.polygons) > 0]
    if not mesh_objs:
        continue

    # Chunk objects into <= max_tris Roblox MeshPart batches!
    batches = []
    cur_batch, cur_tris = [], 0
    for o in mesh_objs:
        # Skip massive distant skyline or volume boxes from playable MeshPart export
        if "Atmosphere" in o.name or "Skyline_" in o.name:
            continue
        t_est = sum(max(1, len(p.vertices) - 2) for p in o.data.polygons)
        if cur_batch and cur_tris + t_est > max_tris:
            batches.append(cur_batch)
            cur_batch, cur_tris = [], 0
        cur_batch.append(o)
        cur_tris += t_est
    if cur_batch:
        batches.append(cur_batch)

    for bi, batch in enumerate(batches):
        pname = f"{name}__{col_name.lower()}_{bi:02d}"[:60]
        # Duplicate & join batch into a clean export mesh
        bpy.ops.object.select_all(action="DESELECT")
        dups = []
        for src in batch:
            dup = src.copy()
            dup.data = src.data.copy()
            bpy.context.scene.collection.objects.link(dup)
            dup.select_set(True)
            dups.append(dup)
        bpy.context.view_layer.objects.active = dups[0]
        bpy.ops.object.parent_clear(type="CLEAR_KEEP_TRANSFORM")
        bpy.ops.object.transform_apply(location=True, rotation=True, scale=True)
        if len(dups) > 1:
            bpy.ops.object.join()
        merged = bpy.context.view_layer.objects.active
        merged.name = pname

        # Enforce Roblox 20k-tri MeshPart hard ceiling via iterative Decimate if needed!
        for _pass in range(3):
            tri_now = sum(max(1, len(p.vertices) - 2) for p in merged.data.polygons)
            if tri_now <= max_tris:
                break
            mod = merged.modifiers.new(f"RobloxBudgetDecimate_{_pass}", type="DECIMATE")
            mod.ratio = max(0.002, (max_tris * 0.90) / float(tri_now))
            bpy.ops.object.modifier_apply(modifier=mod.name)

        # Compute world placement (Roblox coords: X=bx, Y=bz, Z=-by) and re-center vertices to bottom-center
        vs = merged.data.vertices
        if not vs:
            bpy.data.objects.remove(merged, do_unlink=True)
            continue
        xs = [v.co.x for v in vs]
        ys = [v.co.y for v in vs]
        zs = [v.co.z for v in vs]
        cx, cy, z0 = 0.5 * (min(xs) + max(xs)), 0.5 * (min(ys) + max(ys)), min(zs)
        for v in vs:
            v.co.x -= cx
            v.co.y -= cy
            v.co.z -= z0
        merged.data.update()

        fbx_out = os.path.join(out_dir, f"{pname}.fbx")
        json_out = os.path.join(out_dir, f"{pname}.mesh.json")
        MB.export_fbx(merged, fbx_out)
        shutil.rmtree(os.path.join(out_dir, f"{pname}.fbm"), ignore_errors=True)
        data = MB.mesh_json(merged, json_out, True)
        sz = [round(data["max"][i] - data["min"][i], 4) for i in range(3)]
        reg[pname] = {
            "kind": "piece",
            "tris": data["tris"],
            "size": sz,
            "min": data["min"],
            "textured": True,
            "foliage": col_name == "Botanical_Foliage",
            "glass": False,
            "fbx": f"{pname}.fbx",
            "of": name,
            "source_v4": True,
        }
        exported.append({
            "mesh": pname,
            "collection": col_name,
            "tris": int(data["tris"]),
            "pos_rbx": [round(cx, 3), round(z0, 3), round(-cy, 3)],
            "height": round(sz[1], 3),
            "collide": collide,
        })
        bpy.data.objects.remove(merged, do_unlink=True)

with open(reg_path, "w", encoding="utf-8", newline="\n") as fh:
    json.dump(reg, fh, indent=2)

print(json.dumps({
    "status": "pass",
    "name": name,
    "pieces": len(exported),
    "max_piece_tris": max((e["tris"] for e in exported), default=0),
    "total_tris": sum(e["tris"] for e in exported),
    "exported": exported,
}))
'''


def export_v4_to_roblox(
    scene_spec_path: str,
    style_mode: str = "cinema_blender",
    out_meshes: str = "build/worldmeshes",
    out_world: str | None = None,
    max_tris: int = 19500,
) -> dict[str, Any]:
    """Export a compiled World v4 `.blend` scene to Roblox Studio MeshParts + playable blueprint + Enterable POIs."""
    t0 = time.time()
    spec = json.load(open(os.path.abspath(scene_spec_path), encoding="utf-8"))
    name = str(spec.get("name") or "WorldV4Scene")
    out_dir = os.path.abspath(str(spec.get("out_dir") or os.path.join(REPO_ROOT, "build", "worlds_v4", name)))
    blend_path = os.path.join(out_dir, f"{name}_{style_mode}.blend")
    if not os.path.isfile(blend_path):
        raise FileNotFoundError(f"Blend file not found: {blend_path} (run scene_composer.py first)")

    blender_exe = P.find_blender()
    if not blender_exe:
        raise RuntimeError("Blender executable not found")

    out_meshes_abs = os.path.abspath(out_meshes)
    work_dir = os.path.join(out_dir, "_roblox_export")
    os.makedirs(work_dir, exist_ok=True)
    cfg_path = os.path.join(work_dir, "export_cfg.json")
    py_path = os.path.join(work_dir, "export_run.py")
    with open(cfg_path, "w", encoding="utf-8") as fh:
        json.dump({
            "blend_path": blend_path,
            "out_meshes": out_meshes_abs,
            "name": f"{name}_v4",
            "max_tris": max_tris,
            "world_dir": WORLD_DIR,
        }, fh, indent=2)
    with open(py_path, "w", encoding="utf-8") as fh:
        fh.write(_BLENDER_EXPORT_SCRIPT)

    proc = subprocess.run(
        [blender_exe, "-b", "--factory-startup", "--python-exit-code", "2", "-P", py_path, "--", cfg_path],
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        timeout=240,
        check=False,
    )
    parsed: dict[str, Any] = {}
    for line in reversed((proc.stdout or "").splitlines()):
        s = line.strip()
        if s.startswith("{") and s.endswith("}"):
            try:
                parsed = json.loads(s)
                break
            except Exception:
                continue
    if proc.returncode != 0 or parsed.get("status") != "pass":
        tail = ((proc.stderr or "") + "\n" + (proc.stdout or "")).strip().splitlines()[-15:]
        raise RuntimeError(f"Roblox v4 export failed (exit {proc.returncode}):\n" + "\n".join(tail))

    # Compile Enterable POI interactables from hero building into Roblox tags/attributes!
    poi_spec = {
        "id": f"{name}_poi",
        "origin": [0.0, 0.52, 0.0],
        "yaw": 0.0,
        "interactions": [
            {"id": "cafe_front_door", "type": "door", "style": "hinged", "open_angle": 95.0, "starts_open": True, "pos": [-7.5, 5.2, 11.65], "size": [6.0, 9.6, 0.36], "prompt": "Open / Close Roast & Bloom Door"},
            {"id": "cafe_lights", "type": "switch", "target": "CafePendantLights", "pos": [-3.6, 5.4, 10.3], "prompt": "Toggle Cafe Pendant Lights"},
            {"id": "espresso_bar", "type": "terminal", "pos": [3.5, 4.6, -5.4], "prompt": "Order Artisan Espresso", "action": "open_cafe_menu"},
            {"id": "upstairs_desk", "type": "terminal", "pos": [-4.0, 17.8, 9.0], "prompt": "Use Studio Laptop", "action": "open_studio_console"},
            {"id": "bistro_seat", "type": "seat", "pos": [4.5, 2.2, 5.2], "prompt": "Sit at Bistro Table"},
            {"id": "cafe_interior_zone", "type": "area_trigger", "pos": [0.0, 14.5, 0.0], "size": [27.5, 27.0, 21.5], "mood": "warm_cafe", "acoustics": "indoor_wood"},
        ],
    }
    poi_res = poi_builder.compile_poi(poi_spec)

    # Emit playable Roblox world blueprint referencing exported MeshParts + Enterable POIs!
    build_steps: list[dict[str, Any]] = [
        {"floor": {"name": "BaseGround", "center": [0, 0, 20], "size": [280, 220], "thickness": 1.0, "mat": "asphalt"}},
    ]
    for e in parsed["exported"]:
        build_steps.append({
            "mesh": {
                "mesh": e["mesh"],
                "pos": e["pos_rbx"],
                "height": max(0.2, e["height"]),
                "yaw": 0,
                "mat": "arch_fallback",
                "collide": bool(e["collide"]),
            }
        })
    build_steps.extend(poi_res.get("steps") or [])
    build_steps.append({"spawn": {"pos": [-7.5, 0.55, 16.5], "mat": "sidewalk"}})

    bp = {
        "name": f"{name}_V4_Roblox",
        "palette": {
            "asphalt": {"color": [46, 48, 52], "material": "Asphalt"},
            "sidewalk": {"color": [156, 152, 146], "material": "Concrete"},
            "arch_fallback": {"color": [158, 96, 76], "material": "Brick"},
            "door_wood": {"color": [74, 48, 30], "material": "Wood"},
            "brass_accent": {"color": [196, 158, 72], "material": "Metal"},
            "metal_trim": {"color": [42, 46, 52], "material": "Metal"},
            "wood_trim": {"color": [108, 72, 46], "material": "Wood"},
            "glass_clear": {"color": [196, 220, 232], "material": "Glass"},
        },
        "lighting": {"preset": "golden", "clock": 17.2, "exposure": -0.15},
        "build": build_steps,
    }
    world_out = os.path.abspath(out_world or os.path.join(REPO_ROOT, "build", "worlds", f"{name}_v4_roblox.json"))
    os.makedirs(os.path.dirname(world_out), exist_ok=True)
    with open(world_out, "w", encoding="utf-8", newline="\n") as fh:
        json.dump(bp, fh, indent=2)

    return {
        "status": "pass",
        "name": name,
        "pieces": parsed["pieces"],
        "max_piece_tris": parsed["max_piece_tris"],
        "total_tris": parsed["total_tris"],
        "poi_count": poi_res.get("count", 0),
        "world_blueprint": world_out.replace("\\", "/"),
        "out_meshes": out_meshes_abs.replace("\\", "/"),
        "time_s": round(time.time() - t0, 2),
    }


def emit_world_prop_roblox(
    name: str,
    mesh_objs: Any,
    out_dir: str,
    textures: dict[str, Any] | None = None,
    lod_objs: Any = None,
    collision_objs: list[Any] | None = None,
    *,
    armature_objs: list[Any] | None = None,
    source_unit_scale: str = "studs",
    max_tris_per_mesh: int = 10_000,
    max_tex_res: int = 1024,
    flatten_dual_uv: bool = True,
    export_fbx: bool = True,
    **kwargs: Any,
) -> dict[str, Any]:
    """Bridge World v4 prop/building export directly to ``kit.engines.roblox_emit``.

    Enforces Roblox Studio's 10,000-tri per-MeshPart budget, <=1024px SurfaceAppearance
    separate PBR maps, Dual-UV -> Single-UV0 flattening, and separated LOD/collision FBX files.
    """
    kit_dir = os.path.join(REPO_ROOT, "kit")
    engines_dir = os.path.join(kit_dir, "engines")
    for p in (kit_dir, engines_dir):
        if p not in sys.path:
            sys.path.insert(0, p)
    import roblox_emit  # noqa: PLC0415

    return roblox_emit.emit_roblox_asset(
        name,
        mesh_objs,
        out_dir,
        textures=textures,
        lod_objs=lod_objs,
        collision_objs=collision_objs,
        export_fbx=export_fbx,
        armature_objs=armature_objs,
        source_unit_scale=source_unit_scale,
        max_tris_per_mesh=max_tris_per_mesh,
        max_tex_res=max_tex_res,
        flatten_dual_uv=flatten_dual_uv,
        **kwargs,
    )


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="world v4 export-roblox")
    ap.add_argument("scene_spec", help="Path to scene_v4.json")
    ap.add_argument("--style", default="cinema_blender")
    ap.add_argument("--out-meshes", default="build/worldmeshes")
    ap.add_argument("--out-world", default=None)
    ap.add_argument("--max-tris", type=int, default=19500)
    args = ap.parse_args(argv)
    res = export_v4_to_roblox(
        args.scene_spec,
        style_mode=args.style,
        out_meshes=args.out_meshes,
        out_world=args.out_world,
        max_tris=args.max_tris,
    )
    print(json.dumps(res, indent=2))
    return 0


if __name__ == "__main__":
    sys.exit(main())
