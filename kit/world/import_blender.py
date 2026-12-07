"""kit world import — vetted CC0 / local generated models (glTF/GLB) into the world-mesh registry (run by Blender, background).

    blender -b --factory-startup --python-exit-code 2 -P kit/world/import_blender.py -- <list.json> <out_dir>

<list.json>: [{ "name": "ctree_1", "file": "<path>.gltf", "foliage": ["Leaves"] }, ...] — "foliage": material-name
fragments whose pieces are leaf cards (alpha-tested, soft light in the viewer). Options per item: "split": true = every
mesh object in the file is its own asset <name>_<k> (a photoscanned SET of rocks); "maxTris": 20000 = decimated to
fit (a Roblox MeshPart's limit; photoscans come at 60k-120k); "texRes": 1024 = textures scaled down (Roblox's
largest). Textures are always written as real PNGs (scans ship JPEGs). "scale": k = the mesh scaled by k before
anything is written (kit world scan: metres -> studs, so the FBX, the .mesh.json and the registry agree); "height": h =
scale uniformly so final height equals h studs; "scan": {...} = stamped on the asset and every piece.
A Roblox MeshPart carries ONE SurfaceAppearance, so every asset is split by material into pieces:
  <name>__<material>.fbx + <name>__<material>.png (Color) + __normal.png + __roughness.png + __metallic.png +
  __emissive.png (each written when present on the source PBR material, unpacking glTF metallicRoughness G/B channels)
  + .mesh.json.
Writes into <out_dir>/meshes.json (shared with kit world meshes) with a `maps` dict per piece for full PBR parity
across Blender Cycles (`look_blender.py`) and Roblox Studio (`meshpart_emitter.luau`). One JSON verdict line.
"""

import json
import math
import os
import shutil
import sys

try:
    import bpy
    from mathutils import Matrix
except ImportError:  # pragma: no cover - pure-Python helper import outside Blender
    bpy = None
    Matrix = None

import numpy as np

_HERE = os.path.dirname(os.path.abspath(__file__))
if _HERE not in sys.path:
    sys.path.insert(0, _HERE)

import trims_pbr  # noqa: E402


def export_piece(obj, path):
    bpy.ops.object.select_all(action="DESELECT")
    obj.select_set(True)
    bpy.context.view_layer.objects.active = obj
    obj.data.transform(Matrix.Rotation(math.pi, 4, "Z"))  # the measured Roblox import turn (see meshes_blender.py)
    try:
        bpy.ops.export_scene.fbx(
            filepath=path,
            use_selection=True,
            axis_forward="-Z",
            axis_up="Y",
            apply_unit_scale=True,
            apply_scale_options="FBX_SCALE_UNITS",
            bake_anim=False,
            add_leaf_bones=False,
            path_mode="COPY",
            embed_textures=False,
        )
    finally:
        obj.data.transform(Matrix.Rotation(-math.pi, 4, "Z"))


def _trace_tex_source(sock, max_depth=8):
    """Walk upstream from a BSDF input socket to locate (bpy.types.Image, channel_index_or_None).
    Handles glTF's `TEX_IMAGE -> SEPARATE_COLOR/SEPARATE_RGB -> Roughness/Metallic` and `NORMAL_MAP -> TEX_IMAGE`."""
    seen = set()
    cur = sock
    channel_idx = None
    channel_names = {"Red": 0, "R": 0, "Green": 1, "G": 1, "Blue": 2, "B": 2, "Alpha": 3, "A": 3}

    for _ in range(max_depth):
        if cur is None or not getattr(cur, "is_linked", False):
            return None, None
        link = cur.links[0]
        from_node = link.from_node
        from_sock = link.from_socket
        if from_node in seen:
            return None, None
        seen.add(from_node)

        if from_node.type == "TEX_IMAGE":
            return getattr(from_node, "image", None), channel_idx

        if from_node.type in ("SEPARATE_COLOR", "SEPARATE_RGB", "SEPXYZ"):
            if channel_idx is None and from_sock.name in channel_names:
                channel_idx = channel_names[from_sock.name]
            cur = from_node.inputs[0] if from_node.inputs else None
            continue

        # Follow primary color/value input through Normal Map, Mix, Math, MapRange, HueSat, etc.
        next_sock = None
        for preferred in ("Color", "Image", "A", "B", "Value", "Color1", "Color2"):
            s = from_node.inputs.get(preferred) if hasattr(from_node.inputs, "get") else None
            if s is not None and s.is_linked:
                next_sock = s
                break
        if next_sock is None:
            for s in from_node.inputs:
                if s.is_linked:
                    next_sock = s
                    break
        cur = next_sock
    return None, None


def extract_pbr_sources(mat):
    """Inspect a Blender material's Principled BSDF and return dict of channel -> (image, channel_idx_or_None).
    Channels: color, normal, roughness, metallic, emissive."""
    out = {}
    if not mat or not getattr(mat, "use_nodes", False) or not getattr(mat, "node_tree", None):
        return out
    nt = mat.node_tree
    bsdf = next((n for n in nt.nodes if n.type == "BSDF_PRINCIPLED"), None)
    if bsdf is not None:
        slots = [
            ("color", ("Base Color",)),
            ("normal", ("Normal",)),
            ("roughness", ("Roughness",)),
            ("metallic", ("Metallic",)),
            ("emissive", ("Emission Color", "Emission")),
        ]
        for key, names in slots:
            for nm in names:
                sock = bsdf.inputs.get(nm) if hasattr(bsdf.inputs, "get") else None
                if sock is not None and sock.is_linked:
                    img, ch = _trace_tex_source(sock)
                    if img is not None:
                        out[key] = (img, ch)
                        break
    if "color" not in out:
        for node in nt.nodes:
            if node.type == "TEX_IMAGE" and getattr(node, "image", None):
                out["color"] = (node.image, None)
                break
    return out


def base_image(mat):
    """Backwards-compatible helper returning only the Base Color image."""
    src = extract_pbr_sources(mat).get("color")
    return src[0] if src else None


def _image_to_rgba_uint8(img, max_res=1024):
    """Read a bpy.types.Image into a top-down (H, W, 4) uint8 numpy array, resized to <= max_res."""
    im = img.copy()
    try:
        w, h = int(im.size[0]), int(im.size[1])
        if w <= 0 or h <= 0:
            return None
        if max_res and max(w, h) > max_res:
            scale = float(max_res) / float(max(w, h))
            nw = max(1, int(round(w * scale)))
            nh = max(1, int(round(h * scale)))
            im.scale(nw, nh)
            w, h = nw, nh
        px = np.empty(w * h * 4, dtype=np.float32)
        im.pixels.foreach_get(px)
        arr = px.reshape((h, w, 4))
        # Flip vertically: Blender pixel buffers are bottom-up, PNG is top-down
        arr = np.flipud(arr)
        return np.clip(np.rint(arr * 255.0), 0, 255).astype(np.uint8)
    finally:
        bpy.data.images.remove(im)


def save_channel_png(img, path, res=1024, channel_idx=None, grayscale=False, keep_alpha=False):
    """Save a Blender image (or single extracted channel, e.g. glTF metallicRoughness G/B) as a clean PNG."""
    rgba = _image_to_rgba_uint8(img, max_res=res)
    if rgba is None:
        return False
    if channel_idx is not None and 0 <= int(channel_idx) < 4:
        trims_pbr.write_png(path, rgba[:, :, int(channel_idx)])
        return True
    if grayscale:
        # Luminance / single channel for roughness or metallic maps
        gray = rgba[:, :, 0]
        trims_pbr.write_png(path, gray)
        return True
    if keep_alpha and np.any(rgba[:, :, 3] < 255):
        trims_pbr.write_png(path, rgba)
        return True
    trims_pbr.write_png(path, rgba[:, :, :3])
    return True


def save_png(img, path, res):
    """Backwards-compatible wrapper writing an image as a PNG at <= res x res."""
    if not save_channel_png(img, path, res=res, keep_alpha=True):
        raise ValueError(f"Empty image for {path}")


def tri_count(obj):
    return sum(len(p.vertices) - 2 for p in obj.data.polygons)


def decimate(obj, max_tris):
    """Collapse until the mesh fits within max_tris while welding glTF UV-seam splits."""
    if not max_tris:
        return tri_count(obj)
    if tri_count(obj) > max_tris:
        import bmesh
        bm = bmesh.new()
        bm.from_mesh(obj.data)
        bmesh.ops.remove_doubles(bm, verts=bm.verts, dist=1e-5)
        bm.to_mesh(obj.data)
        bm.free()
    for attempt in range(8):
        tris = tri_count(obj)
        if tris <= max_tris:
            return tris
        m = obj.modifiers.new("fit", "DECIMATE")
        m.use_collapse_triangulate = True
        # Slightly tighter ratio on later passes handles dense UV-seam meshes (e.g. TRELLIS.2 GLBs)
        factor = 0.94 if attempt < 2 else (0.85 if attempt < 5 else 0.72)
        m.ratio = max(0.05, min(0.98, (max_tris / tris) * factor))
        bpy.context.view_layer.objects.active = obj
        bpy.ops.object.modifier_apply(modifier=m.name)
        new_tris = tri_count(obj)
        if new_tris >= tris and attempt >= 1:
            # Weld proportional micro-seams if collapse stalled on tiny open UV-chart slivers
            import bmesh
            bm = bmesh.new()
            bm.from_mesh(obj.data)
            xs = [v.co.x for v in bm.verts]
            ys = [v.co.y for v in bm.verts]
            zs = [v.co.z for v in bm.verts]
            diag = max(1e-3, ((max(xs) - min(xs)) ** 2 + (max(ys) - min(ys)) ** 2 + (max(zs) - min(zs)) ** 2) ** 0.5) if xs else 1.0
            weld_dist = diag * (0.0015 * (attempt))
            bmesh.ops.remove_doubles(bm, verts=bm.verts, dist=weld_dist)
            bm.to_mesh(obj.data)
            bm.free()
    tris = tri_count(obj)
    if tris > max_tris:
        raise ValueError(f"{obj.name}: {tris} tris after decimation, over the {max_tris} cap")
    return tris


def to_base(obj):
    """Move the mesh's bottom-centre onto the origin."""
    from mathutils import Vector
    vs = [v.co for v in obj.data.vertices]
    if not vs:
        return
    lo = Vector((min(v.x for v in vs), min(v.y for v in vs), min(v.z for v in vs)))
    hi = Vector((max(v.x for v in vs), max(v.y for v in vs), max(v.z for v in vs)))
    obj.data.transform(Matrix.Translation(-Vector(((lo.x + hi.x) / 2, (lo.y + hi.y) / 2, lo.z))))


def _scale_to_height(obj, target_height):
    vs = [v.co for v in obj.data.vertices]
    if not vs:
        return
    z_lo = min(v.z for v in vs)
    z_hi = max(v.z for v in vs)
    cur_h = z_hi - z_lo
    if cur_h > 1e-6 and target_height > 0:
        obj.data.transform(Matrix.Scale(float(target_height) / cur_h, 4))


def import_one(it, name, objs, out, reg, MB, done):
    """objs (already imported) -> one asset `name` split by material into full-PBR pieces."""
    if (reg.get(name) or {}).get("scan") and not it.get("scan"):
        raise ValueError(
            f"{name} is a scanned real thing (kit world scan): a plain import may not replace it - "
            "name the import another way"
        )
    bpy.ops.object.select_all(action="DESELECT")
    for o in objs:
        o.select_set(True)
    bpy.context.view_layer.objects.active = objs[0]
    if len(objs) > 1:
        bpy.ops.object.join()
    obj = bpy.context.view_layer.objects.active
    bpy.ops.object.transform_apply(location=True, rotation=True, scale=True)
    if it.get("scale"):
        obj.data.transform(Matrix.Scale(float(it["scale"]), 4))
    if it.get("height"):
        _scale_to_height(obj, float(it["height"]))
    decimate(obj, it.get("maxTris"))
    if len(obj.data.polygons) >= 120:
        # Clear stale glTF custom split normals that corrupt shading after DECIMATE / vertex welding,
        # recalculate consistent outward normals, and enable clean smooth shading.
        import bmesh
        bpy.ops.object.select_all(action="DESELECT")
        obj.select_set(True)
        bpy.context.view_layer.objects.active = obj
        try:
            bpy.ops.mesh.customdata_custom_splitnormals_clear()
        except Exception:  # noqa: BLE001
            pass
        bm = bmesh.new()
        bm.from_mesh(obj.data)
        bmesh.ops.recalc_face_normals(bm, faces=bm.faces)
        bm.to_mesh(obj.data)
        bm.free()
        for poly in obj.data.polygons:
            poly.use_smooth = True
    if it.get("split") or it.get("recentre") or it.get("height"):
        to_base(obj)
    bpy.ops.object.select_all(action="DESELECT")
    obj.select_set(True)
    bpy.context.view_layer.objects.active = obj
    bpy.ops.object.mode_set(mode="EDIT")
    bpy.ops.mesh.select_all(action="SELECT")
    bpy.ops.mesh.separate(type="MATERIAL")
    bpy.ops.object.mode_set(mode="OBJECT")
    pieces = [o for o in bpy.context.selected_objects if o.type == "MESH"]
    lo, hi, parts, tris = [1e9] * 3, [-1e9] * 3, [], 0
    tex_res = int(it.get("texRes", 1024))
    for k, o in enumerate(pieces):
        mat = o.data.materials[0] if o.data.materials else None
        mname = (mat.name if mat else f"part{k}").replace(".", "_").replace(" ", "_")
        pname = f"{name}__{mname}"[:60]
        foliage = any(s.lower() in mname.lower() for s in it.get("foliage", ["Leaves", "Leaf", "Foliage", "Needle"]))
        sources = extract_pbr_sources(mat)
        maps = {}
        channel_files = [
            ("color", f"{pname}.png", False, True),
            ("normal", f"{pname}__normal.png", False, False),
            ("roughness", f"{pname}__roughness.png", True, False),
            ("metallic", f"{pname}__metallic.png", True, False),
            ("emissive", f"{pname}__emissive.png", False, False),
        ]
        for ch_key, fname, is_gray, keep_alpha in channel_files:
            src = sources.get(ch_key)
            if not src:
                continue
            img_obj, ch_idx = src
            try:
                if save_channel_png(
                    img_obj,
                    os.path.join(out, fname),
                    res=tex_res,
                    channel_idx=ch_idx,
                    grayscale=is_gray,
                    keep_alpha=keep_alpha,
                ):
                    maps[ch_key] = fname
            except Exception:  # noqa: BLE001 — missing/corrupt channel leaves other channels intact
                continue

        tex = maps.get("color")
        data = MB.mesh_json(o, os.path.join(out, pname + ".mesh.json"), True)
        export_piece(o, os.path.join(out, pname + ".fbx"))
        shutil.rmtree(os.path.join(out, pname + ".fbm"), ignore_errors=True)
        size = [round(data["max"][i] - data["min"][i], 4) for i in range(3)]
        entry = {
            "kind": "piece",
            "tris": data["tris"],
            "size": size,
            "min": data["min"],
            "textured": bool(tex or maps),
            "foliage": foliage,
            "fbx": pname + ".fbx",
            "texture": tex,
            "of": name,
        }
        if maps:
            entry["maps"] = maps
        if it.get("scan"):
            entry["scan"] = it["scan"]
        reg[pname] = entry
        parts.append(pname)
        tris += data["tris"]
        for i in range(3):
            lo[i], hi[i] = min(lo[i], data["min"][i]), max(hi[i], data["max"][i])
    reg[name] = {
        "kind": "import",
        "parts": parts,
        "tris": tris,
        "size": [round(hi[i] - lo[i], 4) for i in range(3)],
        "min": lo,
        "source": os.path.basename(it["file"]),
    }
    if len(parts) == 1 and reg[parts[0]].get("maps"):
        reg[name]["maps"] = dict(reg[parts[0]]["maps"])
    if it.get("scan"):
        reg[name]["scan"] = it["scan"]
    if isinstance(it.get("prop3d"), dict):
        reg[name]["prop3d"] = it["prop3d"]
    done.append(f"{name} ({len(parts)} piece(s), {tris} tris)")


def import_item(it, name, objs, out, reg, MB, done):
    """one list item -> its asset(s); a scanned SET with "split" becomes one asset per rock, each on its own base."""
    if it.get("split") and len(objs) > 1:
        objs.sort(key=lambda o: o.name)
        for k, o in enumerate(objs):
            for other in objs:
                other.hide_set(other is not o)
            bpy.context.view_layer.update()
            import_one(it, f"{name}_{k + 1}", [o], out, reg, MB, done)
    else:
        import_one(it, name, objs, out, reg, MB, done)


def main():
    argv = sys.argv[sys.argv.index("--") + 1 :]
    items = json.load(open(argv[0], encoding="utf-8"))
    out = os.path.abspath(argv[1])
    os.makedirs(out, exist_ok=True)
    import meshes_blender as MB  # (its mesh_json writer; importing runs nothing: main() is guarded below)
    reg_path = os.path.join(out, "meshes.json")
    reg = json.load(open(reg_path, encoding="utf-8")) if os.path.isfile(reg_path) else {}
    done, errors = [], []
    for it in items:
        name, f = it["name"], os.path.abspath(os.path.expanduser(it["file"]))
        bpy.ops.wm.read_factory_settings(use_empty=True)
        if not f.lower().endswith((".gltf", ".glb")):
            errors.append(f"{name}: only glTF is imported (got {os.path.basename(f)})")
            continue
        bpy.ops.import_scene.gltf(filepath=f)
        objs = [o for o in bpy.context.scene.objects if o.type == "MESH"]
        if not objs:
            errors.append(f"{name}: no mesh in {f}")
            continue
        try:
            import_item(it, name, objs, out, reg, MB, done)
        except ValueError as e:  # (one asset over its cap: reported, the rest of the list still lands)
            errors.append(f"{name}: {e}")
    json.dump(reg, open(reg_path, "w", encoding="utf-8"), indent=1)
    ok = not errors
    print(
        json.dumps(
            {
                "status": "pass" if ok else "fail",
                "summary": f"{len(done)} imported: {', '.join(done)}" + (f"; {errors[0]}" if errors else ""),
                "next_action": "use them by name in forest / tree / scatter / mesh steps" if ok else errors[0],
            }
        )
    )
    sys.exit(0 if ok else 1)


if __name__ == "__main__":
    main()
