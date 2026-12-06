"""bake_cage.py — Sharp-edge UV seam sync, importance/mirrored UV packing, non-self-intersecting bake cage, and Cycles baker.

Provides pure-numpy helpers (testable without Blender) plus Blender 5.2 UV packing,
cage generation, self-intersection resolution, and tangent-space Normal / AO / Curvature baking.
"""

import math
import os
import sys

import numpy as np

_HERE = os.path.dirname(os.path.abspath(__file__))
if _HERE not in sys.path:
    sys.path.insert(0, _HERE)

import rbx_bakecage  # noqa: E402
import rbx_uvpack  # noqa: E402
import unit_scale as _unit_scale  # noqa: E402


def _resolve_scale(unit_scale="studs", mm_per_unit=None, mm_per_stud=None):
    """Resolve (scale_name, mm_per_unit); explicit mm_per_unit > mm_per_stud > unit_scale."""
    if mm_per_unit is not None:
        mm = _unit_scale.resolve_mm_per_unit(unit_scale=unit_scale, mm_per_unit=mm_per_unit)
        name = str(unit_scale) if isinstance(unit_scale, str) else "custom"
        return name, mm
    if mm_per_stud is not None:
        mm = _unit_scale.resolve_mm_per_unit(mm_per_unit=mm_per_stud)
        name = "studs" if abs(mm - 280.0) < 1e-6 else "custom"
        return name, mm
    if isinstance(unit_scale, str) and unit_scale.strip().lower() == "auto":
        scene = None
        try:
            import bpy  # noqa: PLC0415

            scene = getattr(bpy.context, "scene", None)
        except ImportError:
            scene = None
        return _unit_scale.detect_blender_unit_scale(scene)
    mm = _unit_scale.resolve_mm_per_unit(unit_scale=unit_scale, mm_per_unit=None)
    name = str(unit_scale) if isinstance(unit_scale, str) else "custom"
    return name, mm


def mip_safe_padding(tex):
    """Return mip-safe UV island padding in pixels for texture resolution `tex`."""
    return max(4, int(tex) // 128)


def scale_islands_by_importance(uv_tri, isl, island_weights):
    """Scale each UV island around its centroid by sqrt(weight) so area scales with importance."""
    uv = np.asarray(uv_tri, dtype=np.float64).copy()
    isl_arr = np.asarray(isl, dtype=np.int64)
    if not len(uv) or island_weights is None:
        return uv
    for iid in np.unique(isl_arr):
        w = island_weights(int(iid)) if callable(island_weights) else island_weights.get(int(iid), 1.0)
        scale = math.sqrt(max(float(w), 0.1))
        mask = isl_arr == iid
        pts = uv[mask].reshape(-1, 2)
        center = pts.mean(axis=0)
        uv[mask] = (uv[mask] - center) * scale + center
    return uv


def find_symmetric_island_pairs(tri_verts_3d, isl, axis="X", tol=1e-2):
    """Find mirrored UV island pairs across `axis` -> [(primary_id, mirror_id), ...]."""
    pts = np.asarray(tri_verts_3d, dtype=np.float64).reshape(-1, 3, 3)
    isl_arr = np.asarray(isl, dtype=np.int64)
    if not len(pts):
        return []
    ax = {"X": 0, "Y": 1, "Z": 2}[axis.upper()]
    all_pts = pts.reshape(-1, 3)
    center = 0.5 * float(all_pts[:, ax].min() + all_pts[:, ax].max())

    stats = {}
    for iid in np.unique(isl_arr):
        m = isl_arr == iid
        p = pts[m]
        tri_c = p.mean(axis=1)
        areas = 0.5 * np.linalg.norm(np.cross(p[:, 1] - p[:, 0], p[:, 2] - p[:, 0]), axis=1)
        tot_a = float(areas.sum())
        centroid = (tri_c * areas[:, None]).sum(axis=0) / max(tot_a, 1e-12) if tot_a > 1e-12 else tri_c.mean(axis=0)
        stats[int(iid)] = (centroid, tot_a)

    # Ignore islands whose centroid already lies on the symmetry plane (self-symmetric).
    pos_ids = [iid for iid, (c, _a) in stats.items() if c[ax] - center > tol]
    neg_ids = [iid for iid, (c, _a) in stats.items() if center - c[ax] > tol]

    pairs = []
    used_neg = set()
    for pid in sorted(pos_ids):
        pc, pa = stats[pid]
        mir_c = pc.copy()
        mir_c[ax] = 2.0 * center - mir_c[ax]
        best_nid = None
        best_d = float("inf")
        for nid in neg_ids:
            if nid in used_neg:
                continue
            nc, na = stats[nid]
            if abs(pa - na) > 0.15 * max(pa, na, 1e-9):
                continue
            d = float(np.linalg.norm(nc - mir_c))
            if d <= tol and d < best_d:
                best_d = d
                best_nid = nid
        if best_nid is not None:
            used_neg.add(best_nid)
            pairs.append((pid, best_nid))
    return pairs


def validate_baked_normal_map(pixels_rgba):
    """Validate an (H, W, 4) float 0..1 tangent-space normal map."""
    arr = np.asarray(pixels_rgba, dtype=np.float64)
    if arr.ndim != 3 or arr.shape[2] < 3 or not np.isfinite(arr).all():
        return {"ok": False, "mean_z": 0.0, "flipped_share": 1.0, "variance": 0.0}

    rgb = arr[..., :3]
    alpha = arr[..., 3] if arr.shape[2] >= 4 else np.ones(arr.shape[:2], dtype=np.float64)
    active = alpha > 0.5
    if not active.any():
        return {"ok": False, "mean_z": 0.0, "flipped_share": 1.0, "variance": 0.0}

    z = rgb[..., 2][active]
    mean_z = float(z.mean())
    flipped_share = float((z < 0.05).mean())
    variance = float(rgb[active].var())
    ok = mean_z >= 0.70 and flipped_share <= 0.02 and variance > 1e-6
    return {
        "ok": bool(ok),
        "mean_z": round(mean_z, 4),
        "flipped_share": round(flipped_share, 4),
        "variance": round(variance, 6),
    }


def enforce_sharp_seams(obj, angle_deg=30.0):
    """Mark all sharp edges (explicit or >= angle_deg) as sharp AND UV seams."""
    import bmesh  # noqa: PLC0415

    bm = bmesh.new()
    bm.from_mesh(obj.data)
    bm.normal_update()
    cos_lim = math.cos(math.radians(float(angle_deg)))
    sharp_count = 0
    seam_count = 0
    for e in bm.edges:
        is_sharp = not e.smooth or e.is_boundary
        if not is_sharp and len(e.link_faces) == 2:
            n0, n1 = e.link_faces[0].normal, e.link_faces[1].normal
            if n0.length > 0.5 and n1.length > 0.5 and n0.dot(n1) <= cos_lim:
                is_sharp = True
        if is_sharp:
            e.smooth = False
            e.seam = True
            sharp_count += 1
        if e.seam:
            seam_count += 1
    bm.to_mesh(obj.data)
    obj.data.update()
    bm.free()
    return {"sharp_edges": sharp_count, "seam_edges": seam_count}


def unwrap_and_pack(
    obj,
    tex=1024,
    pad_px=None,
    angle_deg=30.0,
    importance_weights=None,
    mirror_stack=False,
    axis="X",
    mm_per_stud=None,
    unit_scale="studs",
    mm_per_unit=None,
):
    """Sync sharp edges to seams, unwrap, optionally importance-scale / mirror-stack, and pack UVs."""
    import bpy  # noqa: PLC0415
    import rbx_optimize  # noqa: PLC0415

    _scale_name, resolved_mm = _resolve_scale(
        unit_scale=unit_scale, mm_per_unit=mm_per_unit, mm_per_stud=mm_per_stud
    )
    pad = float(mip_safe_padding(tex) if pad_px is None else pad_px)
    enforce_sharp_seams(obj, angle_deg=angle_deg)

    me = obj.data
    if not me.uv_layers:
        me.uv_layers.new(name="UVMap")
    uv_layer = me.uv_layers.active

    bpy.ops.object.select_all(action="DESELECT")
    obj.select_set(True)
    bpy.context.view_layer.objects.active = obj
    bpy.ops.object.mode_set(mode="EDIT")
    bpy.ops.mesh.select_all(action="SELECT")
    bpy.ops.uv.unwrap(method="ANGLE_BASED", margin=pad / float(tex))
    bpy.ops.object.mode_set(mode="OBJECT")

    # Re-fetch active UV layer after exiting Edit Mode (Edit BMesh sync reallocates UV data).
    me = obj.data
    uv_layer = me.uv_layers.active
    me.calc_loop_triangles()
    n_tris = len(me.loop_triangles)
    if not n_tris:
        return {"tex": tex, "pad_px": pad, "islands": 0, "stacked_pairs": 0, "cover": 0.0, "texel_density": None}

    tri_loops = np.empty(n_tris * 3, dtype=np.int64)
    tri_verts = np.empty(n_tris * 3, dtype=np.int64)
    me.loop_triangles.foreach_get("loops", tri_loops)
    me.loop_triangles.foreach_get("vertices", tri_verts)
    tri_verts = tri_verts.reshape(-1, 3)

    all_uv = np.empty(len(me.loops) * 2, dtype=np.float64)
    uv_layer.data.foreach_get("uv", all_uv)
    uv_tri = all_uv.reshape(-1, 2)[tri_loops.reshape(-1, 3)]

    co = np.empty(len(me.vertices) * 3, dtype=np.float64)
    me.vertices.foreach_get("co", co)
    co = co.reshape(-1, 3)
    tri_pts_3d = co[tri_verts]

    isl = rbx_uvpack.islands(tri_verts, uv_tri)
    if importance_weights is not None:
        uv_tri = scale_islands_by_importance(uv_tri, isl, importance_weights)

    stacked_pairs = []
    if mirror_stack:
        sym_tol = max(1e-2, max(obj.dimensions) * 0.03)
        pairs = find_symmetric_island_pairs(tri_pts_3d, isl, axis=axis, tol=sym_tol)
        mirror_ids = {mid for _pid, mid in pairs}
        keep_mask = np.array([int(i) not in mirror_ids for i in isl], dtype=bool)
        if keep_mask.any():
            packed_primary = rbx_uvpack.pack_best(uv_tri[keep_mask], isl[keep_mask], tex, pad_px=pad)
            if packed_primary is not None:
                final_uv = uv_tri.copy()
                final_uv[keep_mask] = packed_primary["tri"]

                ax = {"X": 0, "Y": 1, "Z": 2}[axis.upper()]
                center_ax = 0.5 * float(co[:, ax].min() + co[:, ax].max())
                for pid, mid in pairs:
                    p_tris = np.flatnonzero(isl == pid)
                    m_tris = np.flatnonzero(isl == mid)
                    p_vids = tri_verts[p_tris].ravel()
                    p_uvs = final_uv[p_tris].reshape(-1, 2)
                    # Build lookup of primary 3D vertex coordinates -> packed UV
                    p_co = co[p_vids]
                    m_vids = tri_verts[m_tris]
                    for ti, mtri in zip(m_tris, m_vids):
                        for corner_k, vid in enumerate(mtri):
                            mir_pt = co[vid].copy()
                            mir_pt[ax] = 2.0 * center_ax - mir_pt[ax]
                            nearest = int(np.argmin(np.linalg.norm(p_co - mir_pt, axis=1)))
                            final_uv[ti, corner_k] = p_uvs[nearest] + np.array([1.0, 0.0])
                    stacked_pairs.append((pid, mid))

                out_all = all_uv.reshape(-1, 2).copy()
                out_all[tri_loops] = final_uv.reshape(-1, 2)
                uv_layer.data.foreach_set("uv", out_all.ravel())
                me.update()
                td = rbx_optimize.texel_density(obj, tex, mm_per_stud=resolved_mm)
                return {
                    "tex": tex,
                    "pad_px": pad,
                    "islands": int(isl.max()) + 1,
                    "stacked_pairs": len(stacked_pairs),
                    "cover": round(float(packed_primary["cover"]), 4),
                    "texel_density": td,
                }

    packed = rbx_uvpack.pack_best(uv_tri, isl, tex, pad_px=pad)
    if packed is not None:
        out_all = all_uv.reshape(-1, 2).copy()
        out_all[tri_loops] = packed["tri"].reshape(-1, 2)
        uv_layer.data.foreach_set("uv", out_all.ravel())
        me.update()
        cover_val = float(packed["cover"])
    else:
        cover_val = rbx_uvpack.cover(uv_tri)

    td = rbx_optimize.texel_density(obj, tex, mm_per_stud=resolved_mm)
    return {
        "tex": tex,
        "pad_px": pad,
        "islands": int(isl.max()) + 1,
        "stacked_pairs": len(stacked_pairs),
        "cover": round(cover_val, 4),
        "texel_density": td,
    }


def check_cage_self_intersections(cage_obj):
    """Detect non-adjacent polygon self-intersections on `cage_obj` via BVHTree."""
    from mathutils.bvhtree import BVHTree  # noqa: PLC0415

    me = cage_obj.data
    verts = [v.co for v in me.vertices]
    polys = [tuple(p.vertices) for p in me.polygons]
    if not polys:
        return {"self_intersections": 0, "pairs": []}
    bvh = BVHTree.FromPolygons(verts, polys, epsilon=1e-6)
    hits = bvh.overlap(bvh)
    poly_sets = [set(p) for p in polys]
    bad = []
    for f1, f2 in hits:
        if f1 >= f2:
            continue
        if poly_sets[f1] & poly_sets[f2]:
            continue
        bad.append((int(f1), int(f2)))
    return {"self_intersections": len(bad), "pairs": bad[:50]}


def build_bake_cage(
    low_obj,
    high_obj,
    mm_per_stud=None,
    margin=1.25,
    pad_mm=0.3,
    min_mm=0.6,
    max_mm=25.0,
    smooth_iters=3,
    unit_scale="studs",
    mm_per_unit=None,
):
    """Generate a smoothed, non-self-intersecting projection cage matching `low_obj` topology."""
    import bpy  # noqa: PLC0415
    from mathutils import Vector  # noqa: PLC0415
    from mathutils.bvhtree import BVHTree  # noqa: PLC0415

    scale_name, mm_per_u = _resolve_scale(
        unit_scale=unit_scale, mm_per_unit=mm_per_unit, mm_per_stud=mm_per_stud
    )
    cage = low_obj.copy()
    cage.data = low_obj.data.copy()
    cage.name = f"{low_obj.name}_CAGE"
    bpy.context.scene.collection.objects.link(cage)

    me = cage.data
    n_verts = len(me.vertices)
    if not n_verts or not me.polygons:
        return {
            "cage_obj": cage,
            "self_intersections": 0,
            "min_depth_mm": 0.0,
            "max_depth_mm": 0.0,
            "mean_depth_mm": 0.0,
            "unit_scale": scale_name,
            "mm_per_unit": mm_per_u,
        }

    # Compute area-weighted averaged smooth normals so cage rays never split at hard edges.
    avg_normals = [Vector((0.0, 0.0, 0.0)) for _ in range(n_verts)]
    vert_nbrs = [set() for _ in range(n_verts)]
    for p in me.polygons:
        n = p.normal * max(p.area, 1e-8)
        vs = list(p.vertices)
        for k, vid in enumerate(vs):
            avg_normals[vid] += n
            vert_nbrs[vid].add(vs[(k - 1) % len(vs)])
            vert_nbrs[vid].add(vs[(k + 1) % len(vs)])
    for i in range(n_verts):
        if avg_normals[i].length > 1e-8:
            avg_normals[i].normalize()
        else:
            avg_normals[i] = Vector((0.0, 0.0, 1.0))

    mw_low = low_obj.matrix_world
    mw_high = high_obj.matrix_world
    low_world_verts = [mw_low @ v.co for v in me.vertices]
    low_polys = [tuple(p.vertices) for p in me.polygons]
    high_world_verts = [mw_high @ v.co for v in high_obj.data.vertices]
    high_polys = [tuple(p.vertices) for p in high_obj.data.polygons]

    bvh_low = BVHTree.FromPolygons(low_world_verts, low_polys, epsilon=1e-6)
    bvh_high = BVHTree.FromPolygons(high_world_verts, high_polys, epsilon=1e-6)

    need_mm = np.full(n_verts, float(min_mm), dtype=np.float64)
    # 1. Distance from low vertex to nearest high surface
    for i, vw in enumerate(low_world_verts):
        _loc, _hn, _idx, d = bvh_high.find_nearest(vw)
        if d is not None:
            need_mm[i] = max(need_mm[i], _unit_scale.units_to_mm(d, mm_per_unit=mm_per_u) * margin + pad_mm)

    # 2. Project high-poly vertices/face centers onto low_obj so proud embossed detail is cleared!
    high_samples = list(high_world_verts)
    for hp in high_obj.data.polygons:
        if hp.vertices:
            c = sum((high_world_verts[vi] for vi in hp.vertices), Vector((0.0, 0.0, 0.0))) / len(hp.vertices)
            high_samples.append(c)
    for hs in high_samples:
        _loc, _hn, f_idx, d = bvh_low.find_nearest(hs)
        if f_idx is not None and d is not None:
            req = _unit_scale.units_to_mm(d, mm_per_unit=mm_per_u) * margin + pad_mm
            for vid in low_polys[f_idx]:
                if req > need_mm[vid]:
                    need_mm[vid] = req

    need_mm = np.clip(need_mm, float(min_mm), float(max_mm))

    # 3. Self-gap ceiling along outward normal (prevents reaching across narrow slots into opposing walls).
    cap_mm = np.full(n_verts, float(max_mm), dtype=np.float64)
    rot_low = mw_low.to_3x3()
    ray_eps = _unit_scale.mm_to_units(0.28, mm_per_unit=mm_per_u)  # 1e-3 studs at 280 mm/stud
    for i, vw in enumerate(low_world_verts):
        nw = (rot_low @ avg_normals[i]).normalized()
        loc, _hn, _idx, d = bvh_low.ray_cast(vw + nw * ray_eps, nw)
        if loc is not None and d is not None:
            cap_mm[i] = max(
                float(min_mm) * 0.5,
                _unit_scale.units_to_mm(d, mm_per_unit=mm_per_u) * rbx_bakecage.GAP_SHARE,
            )

    depth_mm = rbx_bakecage.taper(need_mm, vert_nbrs, cap_mm)
    # Smooth scalar offsets across neighbors.
    for _ in range(int(smooth_iters)):
        nxt = depth_mm.copy()
        for i, nbrs in enumerate(vert_nbrs):
            if nbrs:
                mean_nb = sum(depth_mm[j] for j in nbrs) / len(nbrs)
                nxt[i] = 0.5 * depth_mm[i] + 0.5 * mean_nb
        depth_mm = np.minimum(nxt, cap_mm)

    def _apply_offsets(offsets_mm):
        for i, v in enumerate(me.vertices):
            offset_u = _unit_scale.mm_to_units(offsets_mm[i], mm_per_unit=mm_per_u)
            v.co = low_obj.data.vertices[i].co + avg_normals[i] * offset_u
        me.update()

    _apply_offsets(depth_mm)
    check = check_cage_self_intersections(cage)
    for _ in range(8):
        if check["self_intersections"] == 0:
            break
        bad_verts = set()
        for f1, f2 in check["pairs"]:
            bad_verts.update(low_polys[f1])
            bad_verts.update(low_polys[f2])
        for vid in bad_verts:
            depth_mm[vid] *= 0.65
        _apply_offsets(depth_mm)
        check = check_cage_self_intersections(cage)

    return {
        "cage_obj": cage,
        "self_intersections": check["self_intersections"],
        "min_depth_mm": round(float(depth_mm.min()), 3),
        "max_depth_mm": round(float(depth_mm.max()), 3),
        "mean_depth_mm": round(float(depth_mm.mean()), 3),
        "unit_scale": scale_name,
        "mm_per_unit": mm_per_u,
    }


def _ensure_bake_material(obj, img):
    import bpy  # noqa: PLC0415

    if not obj.data.materials:
        mat = bpy.data.materials.new(f"_Bake_{obj.name}")
        obj.data.materials.append(mat)
    else:
        mat = obj.data.materials[0]
        if mat is None:
            mat = bpy.data.materials.new(f"_Bake_{obj.name}")
            obj.data.materials[0] = mat
    mat.use_nodes = True
    nt = mat.node_tree
    tex_node = next((n for n in nt.nodes if n.type == "TEX_IMAGE" and n.name == "_BakeTarget"), None)
    if tex_node is None:
        tex_node = nt.nodes.new("ShaderNodeTexImage")
        tex_node.name = "_BakeTarget"
    tex_node.image = img
    nt.nodes.active = tex_node
    return mat, tex_node


def _curvature_material():
    import bpy  # noqa: PLC0415

    mat = bpy.data.materials.new("_BakeCurvature")
    mat.use_nodes = True
    nt = mat.node_tree
    for n in list(nt.nodes):
        nt.nodes.remove(n)
    out = nt.nodes.new("ShaderNodeOutputMaterial")
    em = nt.nodes.new("ShaderNodeEmission")
    geom = nt.nodes.new("ShaderNodeNewGeometry")
    bevel = nt.nodes.new("ShaderNodeBevel")
    bevel.samples = 4
    bevel.inputs["Radius"].default_value = 0.015
    dot = nt.nodes.new("ShaderNodeVectorMath")
    dot.operation = "DOT_PRODUCT"
    mr = nt.nodes.new("ShaderNodeMapRange")
    mr.inputs["From Min"].default_value = 0.5
    mr.inputs["From Max"].default_value = 1.0
    mr.inputs["To Min"].default_value = 1.0
    mr.inputs["To Max"].default_value = 0.0
    nt.links.new(geom.outputs["Normal"], dot.inputs[0])
    nt.links.new(bevel.outputs["Normal"], dot.inputs[1])
    nt.links.new(dot.outputs["Value"], mr.inputs["Value"])
    nt.links.new(mr.outputs["Result"], em.inputs["Color"])
    nt.links.new(em.outputs["Emission"], out.inputs["Surface"])
    return mat


def bake_maps(
    high_obj,
    low_obj,
    cage_obj,
    out_dir,
    name,
    tex=1024,
    samples=16,
    margin_px=None,
    maps=("normal", "ao", "curvature"),
):
    """Bake synced tangent-space normal, AO, and curvature maps from high_obj to low_obj using cage_obj."""
    import bpy  # noqa: PLC0415

    os.makedirs(out_dir, exist_ok=True)
    sc = bpy.context.scene
    pad = int(mip_safe_padding(tex) if margin_px is None else margin_px)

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
    bk.use_cage = True
    bk.cage_object = cage_obj
    bk.margin = pad
    bk.margin_type = "ADJACENT_FACES"
    bk.normal_space = "TANGENT"
    bk.normal_r = "POS_X"
    bk.normal_g = "POS_Y"
    bk.normal_b = "POS_Z"
    bk.use_clear = True

    cage_was_hidden = cage_obj.hide_render
    cage_obj.hide_render = True
    high_obj.hide_render = False
    low_obj.hide_render = False

    paths = {}
    validation = {}

    for kind in maps:
        img = bpy.data.images.new(f"{name}_{kind}", int(tex), int(tex), alpha=True)
        img.colorspace_settings.name = "Non-Color"
        _ensure_bake_material(low_obj, img)

        saved_mats = None
        curv_mat = None
        if kind == "curvature":
            saved_mats = list(high_obj.data.materials)
            curv_mat = _curvature_material()
            high_obj.data.materials.clear()
            high_obj.data.materials.append(curv_mat)

        bpy.ops.object.select_all(action="DESELECT")
        high_obj.select_set(True)
        low_obj.select_set(True)
        bpy.context.view_layer.objects.active = low_obj

        bake_type = {"normal": "NORMAL", "ao": "AO", "curvature": "EMIT"}[kind]
        with bpy.context.temp_override(
            object=low_obj,
            active_object=low_obj,
            selected_objects=[high_obj, low_obj],
        ):
            bpy.ops.object.bake(type=bake_type)

        out_path = os.path.join(out_dir, f"{name}_{kind}.png")
        img.filepath_raw = out_path
        img.file_format = "PNG"
        img.save()
        paths[kind] = out_path

        px = np.empty(int(tex) * int(tex) * 4, dtype=np.float32)
        img.pixels.foreach_get(px)
        px = px.reshape(int(tex), int(tex), 4)
        if kind == "normal":
            validation[kind] = validate_baked_normal_map(px)
        else:
            alpha = px[..., 3] > 0.5
            vals = px[..., 0][alpha] if alpha.any() else px[..., 0].ravel()
            validation[kind] = {
                "ok": bool(np.isfinite(vals).all() and vals.var() > 1e-6),
                "mean": round(float(vals.mean()), 4),
                "variance": round(float(vals.var()), 6),
            }

        if saved_mats is not None:
            high_obj.data.materials.clear()
            for m in saved_mats:
                high_obj.data.materials.append(m)
            if curv_mat is not None:
                bpy.data.materials.remove(curv_mat)

        bpy.data.images.remove(img)

    cage_obj.hide_render = cage_was_hidden
    sc.render.engine = prev_engine
    sc.cycles.samples = prev_samples
    sc.cycles.use_denoising = prev_denoise
    sc.view_settings.view_transform = prev_vt
    return {"paths": paths, "validation": validation}
