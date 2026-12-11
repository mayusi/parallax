"""roblox_export_v4.py -- Dual-Target Blender-to-Roblox Studio Compiler for Parallax World v4.

Compiles a World v4 `.blend` scene + `scene_v4.json` cleanly into playable Roblox Studio assets:
  1. Exports organized Blender scene collections into Roblox-budgeted FBX + `.mesh.json` MeshParts
     (hard <= 20,000 tris cap, default target 18,500 tris safety margin via UV/material-preserving
     Blender COLLAPSE Decimate + automatic material & spatial chunk splitting + bottom-center origins)
  2. Registers all exported pieces into `build/worldmeshes/meshes.json` with `original_tris`,
     `exported_tris`, `decimated`, and `SurfaceAppearance` PBR references preserved
  3. Compiles all Enterable Building & Area POIs (`KitPoiDoor`, `KitPoiSwitch`, `KitPoiTerminal`,
     `KitPoiSeat`, `KitPoiArea`) via `kit/world/poi_builder.py` so `src/kit/PoiInteract.luau` drives them live!
  4. Emits a playable Roblox world blueprint JSON (`build/worlds/<name>_v4_roblox.json`) and an
     export manifest JSON ready for `lune run kit world`, `world check`, `world nav`, and `rojo serve`!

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

HARD_MAX_TRIS = 20000
DEFAULT_MAX_TRIS = 20000
DEFAULT_TARGET_TRIS = 18500


def resolve_tri_budget(
    max_tris: int = DEFAULT_MAX_TRIS,
    target_tris: int | None = None,
) -> tuple[int, int]:
    """Clamp max_tris to Roblox Studio's hard 20,000-tri cap and compute safety-margin target_tris."""
    eff_max = min(HARD_MAX_TRIS, max(100, int(max_tris)))
    if target_tris is None:
        eff_target = DEFAULT_TARGET_TRIS if eff_max >= DEFAULT_MAX_TRIS else max(50, int(eff_max * 0.925))
    else:
        eff_target = max(50, min(eff_max, int(target_tris)))
    return eff_max, min(eff_target, eff_max)


_BLENDER_EXPORT_SCRIPT = r'''
import json, math, os, shutil, sys
import bmesh
import bpy
import numpy as np
from mathutils import Vector

cfg_path = sys.argv[sys.argv.index("--") + 1]
cfg = json.load(open(cfg_path, encoding="utf-8"))
blend_path = cfg["blend_path"]
out_dir = cfg["out_meshes"]
name = cfg["name"]
max_tris = min(20000, max(100, int(cfg.get("max_tris", 20000))))
target_tris = min(max_tris, max(50, int(cfg.get("target_tris", min(18500, int(max_tris * 0.925))))))
world_dir = cfg["world_dir"]
sys.path.insert(0, world_dir)
import meshes_blender as MB

bpy.ops.wm.open_mainfile(filepath=blend_path)
os.makedirs(out_dir, exist_ok=True)
reg_path = os.path.join(out_dir, "meshes.json")
reg = json.load(open(reg_path, encoding="utf-8")) if os.path.isfile(reg_path) else {}

# Preserve any pre-existing custom PBR/trim metadata for this scene, then purge stale entries for `name`
# so renamed/split chunks never leave legacy >20k entries behind in meshes.json.
prev_v4 = {
    k: v
    for k, v in reg.items()
    if isinstance(v, dict) and v.get("of") == name and v.get("source_v4")
}
for stale_k in list(prev_v4.keys()):
    reg.pop(stale_k, None)


def _tri_count(mesh) -> int:
    n = len(mesh.polygons)
    if n == 0:
        return 0
    counts = np.empty(n, dtype=np.int32)
    mesh.polygons.foreach_get("loop_total", counts)
    return int(np.maximum(1, counts - 2).sum())


def _safe_piece_name(base: str, suffix: str, used_names: set[str]) -> str:
    if suffix:
        cand = f"{base[: max(1, 60 - len(suffix))]}{suffix}"
    else:
        cand = base[:60]
    if cand not in used_names:
        used_names.add(cand)
        return cand
    idx = 1
    while True:
        tag = f"_{idx:02d}"
        alt = f"{cand[: max(1, 60 - len(tag))]}{tag}"
        if alt not in used_names:
            used_names.add(alt)
            return alt
        idx += 1


def _prune_unused_materials(me) -> None:
    if len(me.materials) <= 1 or len(me.polygons) == 0:
        return
    n_polys = len(me.polygons)
    mat_idxs = np.empty(n_polys, dtype=np.int32)
    me.polygons.foreach_get("material_index", mat_idxs)
    used_idxs = sorted({int(i) for i in np.unique(mat_idxs) if 0 <= int(i) < len(me.materials)})
    if 0 < len(used_idxs) < len(me.materials):
        remap = {old_i: new_i for new_i, old_i in enumerate(used_idxs)}
        kept = [me.materials[i] for i in used_idxs]
        me.materials.clear()
        for km in kept:
            me.materials.append(km)
        new_idxs = np.array([remap.get(int(i), 0) for i in mat_idxs], dtype=np.int32)
        me.polygons.foreach_set("material_index", new_idxs)
        me.update()


def _find_upstream_image(sock, max_depth: int = 6):
    if sock is None or not sock.is_linked:
        return None
    seen = set()
    stack = [(sock, 0)]
    while stack:
        cur, depth = stack.pop()
        if depth > max_depth or cur in seen:
            continue
        seen.add(cur)
        for lk in getattr(cur, "links", ()):
            node = lk.from_node
            if node is None:
                continue
            if node.type == "TEX_IMAGE" and getattr(node, "image", None) is not None:
                return node.image
            for inp in getattr(node, "inputs", ()):
                if inp.is_linked:
                    stack.append((inp, depth + 1))
    return None


def _image_key(img) -> str | None:
    if img is None:
        return None
    fp = (getattr(img, "filepath", "") or "").strip()
    raw = os.path.basename(fp.replace("\\", "/")) if fp else (getattr(img, "name", "") or "").strip()
    if not raw:
        return None
    stem, _ext = os.path.splitext(raw)
    return stem or raw


def _extract_material_pbr(obj) -> dict:
    mats = [m for m in obj.data.materials if m is not None]
    mat_names = [m.name for m in mats]
    pbr = {}
    socket_map = (
        ("Base Color", "color"),
        ("Normal", "normal"),
        ("Roughness", "roughness"),
        ("Metallic", "metal"),
    )
    for m in mats:
        if not getattr(m, "use_nodes", False) or m.node_tree is None:
            continue
        bsdf = next((n for n in m.node_tree.nodes if n.type == "BSDF_PRINCIPLED"), None)
        if bsdf is None:
            continue
        for sock_name, key in socket_map:
            if key in pbr:
                continue
            sock = bsdf.inputs.get(sock_name)
            img = _find_upstream_image(sock)
            ikey = _image_key(img)
            if ikey:
                pbr[key] = ikey
    sa = None
    if pbr:
        sa = {}
        for k, sa_prop in (("color", "ColorMap"), ("normal", "NormalMap"), ("roughness", "RoughnessMap"), ("metal", "MetalnessMap")):
            if k in pbr:
                sa[sa_prop] = pbr[k]
    is_glass = bool(mat_names) and all("glass" in mn.lower() for mn in mat_names)
    is_leaf = any(any(tok in mn.lower() for tok in ("leaf", "leaves", "foliage", "ivy")) for mn in mat_names)
    return {
        "materials": mat_names,
        "pbr": pbr,
        "surface_appearance": sa,
        "is_glass": is_glass,
        "is_leaf": is_leaf,
    }


def _extract_submesh_by_mask(src_obj, keep_mask: np.ndarray, new_name: str):
    bm = bmesh.new()
    bm.from_mesh(src_obj.data)
    bm.faces.ensure_lookup_table()
    to_del = [f for i, f in enumerate(bm.faces) if not bool(keep_mask[i])]
    if to_del:
        bmesh.ops.delete(bm, geom=to_del, context="FACES")
    loose_verts = [v for v in bm.verts if not v.link_faces]
    if loose_verts:
        bmesh.ops.delete(bm, geom=loose_verts, context="VERTS")
    if len(bm.faces) == 0:
        bm.free()
        return None
    me = bpy.data.meshes.new(new_name)
    bm.to_mesh(me)
    bm.free()
    for m in src_obj.data.materials:
        me.materials.append(m)
    me.update()
    _prune_unused_materials(me)
    obj = bpy.data.objects.new(new_name, me)
    bpy.context.scene.collection.objects.link(obj)
    return obj


def _decimate_to_budget(obj, target_t: int, max_t: int) -> tuple[int, bool]:
    """Apply clean Blender COLLAPSE Decimate (preserving UVs/materials) toward target_t."""
    did_decimate = False
    tri_now = _tri_count(obj.data)
    if tri_now <= max_t:
        return tri_now, False

    bpy.ops.object.select_all(action="DESELECT")
    obj.select_set(True)
    bpy.context.view_layer.objects.active = obj

    unrestricted_tried = False
    for p_idx in range(4):
        tri_now = _tri_count(obj.data)
        if tri_now <= target_t:
            break
        ratio = max(0.001, min(0.95, (target_t * 0.94) / float(tri_now)))
        mod = obj.modifiers.new(f"RobloxBudgetDecimate_{p_idx}", type="DECIMATE")
        mod.decimate_type = "COLLAPSE"
        if hasattr(mod, "use_collapse_triangulate"):
            mod.use_collapse_triangulate = True
        try:
            if p_idx == 0 and ratio >= 0.15:
                mod.delimit = {"MATERIAL", "UV"}
            elif p_idx <= 1:
                mod.delimit = {"MATERIAL"}
            else:
                mod.delimit = set()
                unrestricted_tried = True
        except Exception:
            unrestricted_tried = True
        mod.ratio = ratio
        bpy.ops.object.modifier_apply(modifier=mod.name)
        tri_after = _tri_count(obj.data)
        if tri_after < tri_now:
            did_decimate = True
        if tri_after <= target_t:
            tri_now = tri_after
            break
        # If COLLAPSE hit an irreducible topological floor (e.g. disconnected leaf cards), exit to splitter
        if tri_after >= int(tri_now * 0.97) and unrestricted_tried:
            tri_now = tri_after
            break
        tri_now = tri_after

    return _tri_count(obj.data), did_decimate


def _split_by_material(obj, base_name: str) -> list[tuple]:
    me = obj.data
    n_polys = len(me.polygons)
    if n_polys == 0 or len(me.materials) <= 1:
        return [(obj, _tri_count(me), "")]
    mat_idxs = np.empty(n_polys, dtype=np.int32)
    me.polygons.foreach_get("material_index", mat_idxs)
    unique_mats = [int(i) for i in np.unique(mat_idxs)]
    if len(unique_mats) <= 1:
        return [(obj, _tri_count(me), "")]
    pieces = []
    for mi, mat_i in enumerate(unique_mats):
        mask = mat_idxs == mat_i
        sub = _extract_submesh_by_mask(obj, mask, f"{base_name}_m{mi:02d}")
        if sub is not None:
            pieces.append((sub, _tri_count(sub.data), f"_m{mi:02d}"))
    bpy.data.objects.remove(obj, do_unlink=True)
    return pieces


def _spatial_bisect_to_budget(obj, orig_tris: int, target_t: int, max_t: int, base_name: str, depth: int = 0) -> list[tuple]:
    """Recursively bisect a mesh along its longest centroid axis until every chunk is <= target_t <= max_t."""
    me = obj.data
    n_polys = len(me.polygons)
    cur_tris = _tri_count(me)
    if cur_tris <= target_t or n_polys <= 1 or depth >= 16:
        return [(obj, max(orig_tris, cur_tris))]

    loop_totals = np.empty(n_polys, dtype=np.int32)
    me.polygons.foreach_get("loop_total", loop_totals)
    poly_tris = np.maximum(1, loop_totals - 2)

    centers = np.empty(n_polys * 3, dtype=np.float32)
    me.polygons.foreach_get("center", centers)
    centers = centers.reshape((n_polys, 3))
    span = centers.max(axis=0) - centers.min(axis=0)
    axis = int(np.argmax(span))

    order = np.argsort(centers[:, axis], kind="mergesort")
    cum = np.cumsum(poly_tris[order])
    half_tris = cur_tris * 0.5
    split_k = int(np.searchsorted(cum, half_tris, side="right"))
    split_k = max(1, min(n_polys - 1, split_k))

    left_mask = np.zeros(n_polys, dtype=bool)
    left_mask[order[:split_k]] = True
    right_mask = ~left_mask

    left_tris_est = int(poly_tris[left_mask].sum())
    right_tris_est = max(1, cur_tris - left_tris_est)
    orig_left = max(left_tris_est, int(round(orig_tris * (left_tris_est / float(max(1, cur_tris))))))
    orig_right = max(right_tris_est, orig_tris - orig_left)

    left_obj = _extract_submesh_by_mask(obj, left_mask, f"{base_name}_L{depth}")
    right_obj = _extract_submesh_by_mask(obj, right_mask, f"{base_name}_R{depth}")
    bpy.data.objects.remove(obj, do_unlink=True)

    out = []
    if left_obj is not None:
        if _tri_count(left_obj.data) > target_t:
            out.extend(_spatial_bisect_to_budget(left_obj, orig_left, target_t, max_t, f"{base_name}a", depth + 1))
        else:
            out.append((left_obj, orig_left))
    if right_obj is not None:
        if _tri_count(right_obj.data) > target_t:
            out.extend(_spatial_bisect_to_budget(right_obj, orig_right, target_t, max_t, f"{base_name}b", depth + 1))
        else:
            out.append((right_obj, orig_right))
    return out


def _enforce_tri_budget(obj, base_name: str, target_t: int, max_t: int, used_names: set[str]) -> list[dict]:
    """Guarantee 100% of output piece objects are <= max_t (targeting target_t), recording exact stats."""
    orig_total = _tri_count(obj.data)
    if orig_total <= max_t:
        pname = _safe_piece_name(base_name, "", used_names)
        obj.name = pname
        return [{
            "obj": obj,
            "name": pname,
            "original_tris": orig_total,
            "decimated": False,
            "budget_method": "none",
        }]

    # Step 1: Split multi-material over-budget meshes by material FIRST so each Roblox MeshPart keeps
    # single-material SurfaceAppearance fidelity and high-poly foliage never crushes trunk/pot geometry.
    mat_parts = _split_by_material(obj, base_name)
    did_mat_split = len(mat_parts) > 1

    final_pieces = []
    for sub_obj, sub_orig_tris, mat_suffix in mat_parts:
        sub_base = f"{base_name}{mat_suffix}"
        if sub_orig_tris <= max_t:
            pname = _safe_piece_name(base_name, mat_suffix, used_names)
            sub_obj.name = pname
            final_pieces.append({
                "obj": sub_obj,
                "name": pname,
                "original_tris": sub_orig_tris,
                "decimated": False,
                "budget_method": "material_split" if did_mat_split else "none",
            })
            continue

        # Step 2: Apply clean Blender COLLAPSE Decimate (preserving UVs & materials)
        tri_after, did_dec = _decimate_to_budget(sub_obj, target_t, max_t)
        methods = []
        if did_mat_split:
            methods.append("material_split")
        if did_dec:
            methods.append("decimate")

        if tri_after <= max_t:
            pname = _safe_piece_name(base_name, mat_suffix, used_names)
            sub_obj.name = pname
            final_pieces.append({
                "obj": sub_obj,
                "name": pname,
                "original_tris": sub_orig_tris,
                "decimated": did_dec,
                "budget_method": "+".join(methods) if methods else "none",
            })
            continue

        # Step 3: Irreducible floor (e.g. disconnected leaf cards on jacaranda_tree) -> spatial chunk split!
        methods.append("spatial_split")
        method_str = "+".join(methods)
        chunks = _spatial_bisect_to_budget(sub_obj, sub_orig_tris, target_t, max_t, sub_base)
        for ci, (c_obj, c_orig_tris) in enumerate(chunks):
            pname = _safe_piece_name(base_name, f"{mat_suffix}_c{ci:02d}", used_names)
            c_obj.name = pname
            final_pieces.append({
                "obj": c_obj,
                "name": pname,
                "original_tris": c_orig_tris,
                "decimated": did_dec,
                "budget_method": method_str,
            })

    return final_pieces


# Export targeted playable collections as budgeted Roblox MeshParts!
target_cols = [
    ("Architecture", True),
    ("Street_And_Alley", True),
    ("Botanical_Foliage", False),
    ("Hero_Props_And_Clutter", False),
]

used_names: set[str] = set()
exported = []
for col_name, collide in target_cols:
    col = bpy.data.collections.get(col_name)
    if not col:
        continue
    mesh_objs = [o for o in col.all_objects if o.type == "MESH" and not o.hide_render and len(o.data.polygons) > 0]
    if not mesh_objs:
        continue

    # Chunk objects into <= target_tris batches; isolate single high-poly objects (> target_tris)
    # so decimating a huge model never degrades unrelated nearby small props!
    batches = []
    cur_batch, cur_tris = [], 0
    for o in mesh_objs:
        # Skip massive distant skyline or volume boxes from playable MeshPart export
        if "Atmosphere" in o.name or "Skyline_" in o.name:
            continue
        t_est = _tri_count(o.data)
        if t_est == 0:
            continue
        if t_est > target_tris:
            if cur_batch:
                batches.append(cur_batch)
                cur_batch, cur_tris = [], 0
            batches.append([o])
            continue
        if cur_batch and cur_tris + t_est > target_tris:
            batches.append(cur_batch)
            cur_batch, cur_tris = [], 0
        cur_batch.append(o)
        cur_tris += t_est
    if cur_batch:
        batches.append(cur_batch)

    for bi, batch in enumerate(batches):
        base_pname = f"{name}__{col_name.lower()}_{bi:02d}"
        src_names = [src.name for src in batch]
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
        merged.name = base_pname

        # Enforce hard <= max_tris (20,000) Roblox MeshPart ceiling (targeting target_tris = 18,500)!
        budgeted_pieces = _enforce_tri_budget(merged, base_pname, target_tris, max_tris, used_names)

        for piece in budgeted_pieces:
            pobj = piece["obj"]
            pname = piece["name"]
            orig_tris = int(piece["original_tris"])
            was_decimated = bool(piece["decimated"])
            budget_method = str(piece["budget_method"])

            # Compute world placement (Roblox coords: X=bx, Y=bz, Z=-by) and re-center vertices to bottom-center
            vs = pobj.data.vertices
            if not vs or len(pobj.data.polygons) == 0:
                bpy.data.objects.remove(pobj, do_unlink=True)
                continue
            co_arr = np.empty(len(vs) * 3, dtype=np.float32)
            vs.foreach_get("co", co_arr)
            co_arr = co_arr.reshape((-1, 3))
            mn = co_arr.min(axis=0)
            mx = co_arr.max(axis=0)
            cx = float(0.5 * (mn[0] + mx[0]))
            cy = float(0.5 * (mn[1] + mx[1]))
            z0 = float(mn[2])
            co_arr[:, 0] -= cx
            co_arr[:, 1] -= cy
            co_arr[:, 2] -= z0
            vs.foreach_set("co", co_arr.ravel())
            pobj.data.update()

            pbr_info = _extract_material_pbr(pobj)
            prev_entry = prev_v4.get(pname) or {}

            fbx_out = os.path.join(out_dir, f"{pname}.fbx")
            json_out = os.path.join(out_dir, f"{pname}.mesh.json")
            MB.export_fbx(pobj, fbx_out)
            shutil.rmtree(os.path.join(out_dir, f"{pname}.fbm"), ignore_errors=True)
            data = MB.mesh_json(pobj, json_out, True)
            exported_tris = int(data["tris"])
            if exported_tris > max_tris:
                bpy.data.objects.remove(pobj, do_unlink=True)
                raise RuntimeError(
                    f"Hard Roblox tri-budget violation on '{pname}': {exported_tris} > {max_tris}"
                )

            sz = [round(data["max"][i] - data["min"][i], 4) for i in range(3)]
            reg_entry = {
                "kind": "piece",
                "tris": exported_tris,
                "original_tris": orig_tris,
                "exported_tris": exported_tris,
                "decimated": was_decimated,
                "budget_method": budget_method,
                "size": sz,
                "min": data["min"],
                "textured": True,
                "foliage": col_name == "Botanical_Foliage" or bool(pbr_info["is_leaf"]),
                "glass": bool(pbr_info["is_glass"]),
                "fbx": f"{pname}.fbx",
                "of": name,
                "source_v4": True,
            }
            if pbr_info["materials"]:
                reg_entry["materials"] = pbr_info["materials"]
            if pbr_info["pbr"]:
                reg_entry["pbr"] = pbr_info["pbr"]
            elif isinstance(prev_entry.get("pbr"), dict):
                reg_entry["pbr"] = prev_entry["pbr"]
            if pbr_info["surface_appearance"]:
                reg_entry["surface_appearance"] = pbr_info["surface_appearance"]
            for keep_key in ("trim", "trim_prefix", "tiling_pbr"):
                if keep_key in prev_entry and keep_key not in reg_entry:
                    reg_entry[keep_key] = prev_entry[keep_key]

            reg[pname] = reg_entry
            exp_rec = {
                "mesh": pname,
                "collection": col_name,
                "source_objects": src_names,
                "tris": exported_tris,
                "original_tris": orig_tris,
                "exported_tris": exported_tris,
                "decimated": was_decimated,
                "budget_method": budget_method,
                "materials": pbr_info["materials"],
                "pos_rbx": [round(cx, 3), round(z0, 3), round(-cy, 3)],
                "height": round(sz[1], 3),
                "collide": collide,
            }
            if "pbr" in reg_entry:
                exp_rec["pbr"] = reg_entry["pbr"]
            if "surface_appearance" in reg_entry:
                exp_rec["surface_appearance"] = reg_entry["surface_appearance"]
            exported.append(exp_rec)
            bpy.data.objects.remove(pobj, do_unlink=True)

with open(reg_path, "w", encoding="utf-8", newline="\n") as fh:
    json.dump(reg, fh, indent=2)

print(json.dumps({
    "status": "pass",
    "name": name,
    "max_tris": max_tris,
    "target_tris": target_tris,
    "pieces": len(exported),
    "decimated_pieces": sum(1 for e in exported if e["decimated"]),
    "max_piece_tris": max((e["exported_tris"] for e in exported), default=0),
    "original_total_tris": sum(e["original_tris"] for e in exported),
    "total_tris": sum(e["exported_tris"] for e in exported),
    "all_within_budget": all(e["exported_tris"] <= max_tris for e in exported),
    "exported": exported,
}))
'''


def export_v4_to_roblox(
    scene_spec_path: str,
    style_mode: str = "cinema_blender",
    out_meshes: str = "build/worldmeshes",
    out_world: str | None = None,
    max_tris: int = DEFAULT_MAX_TRIS,
    target_tris: int | None = None,
) -> dict[str, Any]:
    """Export a compiled World v4 `.blend` scene to Roblox Studio MeshParts + playable blueprint + Enterable POIs."""
    t0 = time.time()
    eff_max_tris, eff_target_tris = resolve_tri_budget(max_tris=max_tris, target_tris=target_tris)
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
            "max_tris": eff_max_tris,
            "target_tris": eff_target_tris,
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
        timeout=360,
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

    exported_pieces = parsed.get("exported") or []
    over_budget = [e for e in exported_pieces if int(e.get("exported_tris", e.get("tris", 0))) > eff_max_tris]
    if over_budget:
        bad = ", ".join(f"{e['mesh']}={e.get('exported_tris', e.get('tris'))}" for e in over_budget)
        raise RuntimeError(f"Exported piece(s) exceeded hard max_tris={eff_max_tris}: {bad}")

    # Compile Enterable POI interactables from hero building into Roblox tags/attributes!
    custom_poi = spec.get("poi") if isinstance(spec.get("poi"), dict) else None
    poi_spec = custom_poi or {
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
    if poi_res.get("status") != "pass":
        raise RuntimeError(f"POI compilation failed: {poi_res.get('issues')}")

    # Emit playable Roblox world blueprint referencing exported MeshParts + Enterable POIs!
    build_steps: list[dict[str, Any]] = [
        {"floor": {"name": "BaseGround", "center": [0, 0, 20], "size": [280, 220], "thickness": 1.0, "mat": "asphalt"}},
    ]
    for e in exported_pieces:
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
    poi_steps = poi_res.get("steps") or []
    build_steps.extend(poi_steps)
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

    poi_tags = sorted({
        tag
        for step in poi_steps
        for tag in ((step.get("part") or {}).get("tags") or [])
    })
    manifest = {
        "status": "pass",
        "name": name,
        "style_mode": style_mode,
        "max_tris": eff_max_tris,
        "target_tris": eff_target_tris,
        "pieces": parsed["pieces"],
        "decimated_pieces": parsed.get("decimated_pieces", sum(1 for e in exported_pieces if e.get("decimated"))),
        "max_piece_tris": parsed["max_piece_tris"],
        "original_total_tris": parsed.get("original_total_tris", sum(int(e.get("original_tris", e["tris"])) for e in exported_pieces)),
        "total_tris": parsed["total_tris"],
        "all_within_budget": bool(parsed.get("all_within_budget", True)) and parsed["max_piece_tris"] <= eff_max_tris,
        "poi_count": poi_res.get("count", 0),
        "poi_tags": poi_tags,
        "world_blueprint": world_out.replace("\\", "/"),
        "out_meshes": out_meshes_abs.replace("\\", "/"),
        "exported": exported_pieces,
        "time_s": round(time.time() - t0, 2),
    }
    manifest_work = os.path.join(work_dir, "export_manifest.json")
    manifest_meshes = os.path.join(out_meshes_abs, f"{name}_v4_manifest.json")
    for mp in (manifest_work, manifest_meshes):
        with open(mp, "w", encoding="utf-8", newline="\n") as fh:
            json.dump(manifest, fh, indent=2)

    return {
        "status": "pass",
        "name": name,
        "max_tris": eff_max_tris,
        "target_tris": eff_target_tris,
        "pieces": parsed["pieces"],
        "decimated_pieces": manifest["decimated_pieces"],
        "max_piece_tris": parsed["max_piece_tris"],
        "original_total_tris": manifest["original_total_tris"],
        "total_tris": parsed["total_tris"],
        "all_within_budget": manifest["all_within_budget"],
        "poi_count": poi_res.get("count", 0),
        "poi_tags": poi_tags,
        "manifest": manifest_meshes.replace("\\", "/"),
        "world_blueprint": world_out.replace("\\", "/"),
        "out_meshes": out_meshes_abs.replace("\\", "/"),
        "time_s": manifest["time_s"],
    }


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="world v4 export-roblox")
    ap.add_argument("scene_spec", help="Path to scene_v4.json")
    ap.add_argument("--style", default="cinema_blender")
    ap.add_argument("--out-meshes", default="build/worldmeshes")
    ap.add_argument("--out-world", default=None)
    ap.add_argument("--max-tris", type=int, default=DEFAULT_MAX_TRIS)
    ap.add_argument("--target-tris", type=int, default=None)
    args = ap.parse_args(argv)
    res = export_v4_to_roblox(
        args.scene_spec,
        style_mode=args.style,
        out_meshes=args.out_meshes,
        out_world=args.out_world,
        max_tris=args.max_tris,
        target_tris=args.target_tris,
    )
    print(json.dumps(res, indent=2))
    return 0


if __name__ == "__main__":
    sys.exit(main())
