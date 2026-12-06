"""bake_cage.py — Sharp-edge UV seam sync, importance/mirrored UV packing, skew-free hybrid cage & 7-channel Cycles baker (v2 / Phase 5.4).

Provides pure-numpy helpers (testable without Blender) plus Blender 5.2 UV packing,
non-self-intersecting & skew-free hybrid cage generation, 7-channel synced PBR baking
(normal, bent_normal, ao, curvature, height, thickness, material_id), and micro-array
detail transfer onto clean low-poly proxy slabs.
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

_KIT_CORE = os.path.abspath(os.path.join(_HERE, "..", "core"))
if _KIT_CORE not in sys.path and os.path.isdir(_KIT_CORE):
    sys.path.insert(0, _KIT_CORE)

try:
    import export_profiles as _export_profiles  # noqa: E402
except ImportError:
    _export_profiles = None

ALL_PBR_CHANNELS = (
    "normal",
    "bent_normal",
    "ao",
    "curvature",
    "height",
    "thickness",
    "material_id",
)

# High-contrast perceptually distinct palette for Material ID baking (linear RGB 0..1)
_MATERIAL_ID_PALETTE = (
    (0.90, 0.22, 0.21),  # red
    (0.18, 0.65, 0.90),  # sky blue
    (0.24, 0.78, 0.36),  # emerald
    (0.96, 0.76, 0.14),  # amber
    (0.68, 0.30, 0.88),  # violet
    (0.95, 0.45, 0.15),  # orange
    (0.15, 0.82, 0.76),  # teal
    (0.93, 0.32, 0.66),  # magenta
    (0.58, 0.84, 0.20),  # lime
    (0.32, 0.44, 0.92),  # indigo
    (0.88, 0.62, 0.44),  # sand
    (0.55, 0.72, 0.82),  # slate
)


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


def _curvature_material(radius=0.015):
    """ShaderNodeBevel + Pointiness hybrid curvature shader (0.5 flat, >0.5 convex, <0.5 concave)."""
    import bpy  # noqa: PLC0415

    mat = bpy.data.materials.new("_BakeCurvature")
    mat.use_nodes = True
    nt = mat.node_tree
    for n in list(nt.nodes):
        nt.nodes.remove(n)

    out = nt.nodes.new("ShaderNodeOutputMaterial")
    em = nt.nodes.new("ShaderNodeEmission")
    geom = nt.nodes.new("ShaderNodeNewGeometry")

    # 1. Bevel edge detector: 0.0 on flat faces, 1.0 on sharp/beveled edges
    bevel = nt.nodes.new("ShaderNodeBevel")
    bevel.samples = 4
    bevel.inputs["Radius"].default_value = float(radius)
    dot = nt.nodes.new("ShaderNodeVectorMath")
    dot.operation = "DOT_PRODUCT"
    bev_strength = nt.nodes.new("ShaderNodeMapRange")
    bev_strength.clamp = True
    bev_strength.inputs["From Min"].default_value = 0.5
    bev_strength.inputs["From Max"].default_value = 0.995
    bev_strength.inputs["To Min"].default_value = 1.0
    bev_strength.inputs["To Max"].default_value = 0.0

    # 2. Signed Pointiness around 0.5 (organic ridges/valleys + edge convexity/concavity sign)
    pt_signed = nt.nodes.new("ShaderNodeMapRange")
    pt_signed.clamp = True
    pt_signed.inputs["From Min"].default_value = 0.44
    pt_signed.inputs["From Max"].default_value = 0.56
    pt_signed.inputs["To Min"].default_value = -0.35
    pt_signed.inputs["To Max"].default_value = 0.35

    # Gate Pointiness softly on flat CAD faces (0.20 base + 0.80 * bev_strength) so flat panels stay ~0.5 neutral gray
    gate_mul = nt.nodes.new("ShaderNodeMath")
    gate_mul.operation = "MULTIPLY"
    gate_mul.inputs[1].default_value = 0.80
    gate_add = nt.nodes.new("ShaderNodeMath")
    gate_add.operation = "ADD"
    gate_add.inputs[1].default_value = 0.20
    pt_gated = nt.nodes.new("ShaderNodeMath")
    pt_gated.operation = "MULTIPLY"

    sign_est = nt.nodes.new("ShaderNodeMapRange")
    sign_est.clamp = True
    sign_est.inputs["From Min"].default_value = 0.485
    sign_est.inputs["From Max"].default_value = 0.502
    sign_est.inputs["To Min"].default_value = -1.0
    sign_est.inputs["To Max"].default_value = 1.0

    bev_signed = nt.nodes.new("ShaderNodeMath")
    bev_signed.operation = "MULTIPLY"
    bev_scale = nt.nodes.new("ShaderNodeMath")
    bev_scale.operation = "MULTIPLY"
    bev_scale.inputs[1].default_value = 0.48

    add_terms = nt.nodes.new("ShaderNodeMath")
    add_terms.operation = "ADD"
    add_mid = nt.nodes.new("ShaderNodeMath")
    add_mid.operation = "ADD"
    add_mid.use_clamp = True
    add_mid.inputs[1].default_value = 0.5

    nt.links.new(geom.outputs["Normal"], dot.inputs[0])
    nt.links.new(bevel.outputs["Normal"], dot.inputs[1])
    nt.links.new(dot.outputs["Value"], bev_strength.inputs["Value"])

    nt.links.new(geom.outputs["Pointiness"], pt_signed.inputs["Value"])
    nt.links.new(bev_strength.outputs["Result"], gate_mul.inputs[0])
    nt.links.new(gate_mul.outputs["Value"], gate_add.inputs[0])
    nt.links.new(pt_signed.outputs["Result"], pt_gated.inputs[0])
    nt.links.new(gate_add.outputs["Value"], pt_gated.inputs[1])

    nt.links.new(geom.outputs["Pointiness"], sign_est.inputs["Value"])
    nt.links.new(bev_strength.outputs["Result"], bev_signed.inputs[0])
    nt.links.new(sign_est.outputs["Result"], bev_signed.inputs[1])
    nt.links.new(bev_signed.outputs["Value"], bev_scale.inputs[0])

    nt.links.new(pt_gated.outputs["Value"], add_terms.inputs[0])
    nt.links.new(bev_scale.outputs["Value"], add_terms.inputs[1])
    nt.links.new(add_terms.outputs["Value"], add_mid.inputs[0])
    nt.links.new(add_mid.outputs["Value"], em.inputs["Color"])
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


# ---------------------------------------------------------------------------
# Phase 5.4 / v2 — Pure-NumPy Skew-Free Helpers & Channel Validation
# ---------------------------------------------------------------------------


def swizzle_normal_map(pixels_rgba, from_y="+Y", to_y="-Y"):
    """Convert tangent-space normal map between OpenGL (+Y) and DirectX (-Y)."""
    if _export_profiles is not None:
        return _export_profiles.swizzle_normal_y(pixels_rgba, from_y=from_y, to_y=to_y)
    arr = np.asarray(pixels_rgba)
    if arr.ndim < 2 or arr.shape[-1] < 3:
        raise ValueError(f"pixels_rgba must have last dim >= 3, got {arr.shape}")
    s_from = "+Y" if str(from_y).strip().upper() in ("+Y", "Y", "OPENGL", "GL") else "-Y"
    s_to = "+Y" if str(to_y).strip().upper() in ("+Y", "Y", "OPENGL", "GL") else "-Y"
    out = arr.copy()
    if s_from == s_to:
        return out
    if np.issubdtype(arr.dtype, np.integer):
        mx = int(np.iinfo(arr.dtype).max)
        out[..., 1] = (mx - out[..., 1].astype(np.int64)).astype(arr.dtype)
    else:
        mx = float(np.nanmax(arr[..., :3])) if arr.size else 1.0
        scale = 255.0 if mx > 1.001 else 1.0
        out[..., 1] = np.clip(scale - out[..., 1], 0.0, scale).astype(arr.dtype)
    return out


def _poly_normal_area_centroid(verts, poly):
    pts = verts[np.asarray(poly, dtype=np.int64)]
    c = pts.mean(axis=0)
    if len(pts) < 3:
        return np.array([0.0, 0.0, 1.0], dtype=np.float64), 0.0, c
    # Newell normal + fan area
    nxt = np.roll(pts, -1, axis=0)
    n_vec = np.cross(pts - c, nxt - c).sum(axis=0)
    norm = float(np.linalg.norm(n_vec))
    area = 0.5 * norm
    if norm <= 1e-18:
        return np.array([0.0, 0.0, 1.0], dtype=np.float64), 0.0, c
    return n_vec / norm, area, c


def classify_planar_faces(
    verts,
    polys,
    flat_angle_deg=5.0,
    min_patch_area_ratio=0.015,
    min_patch_width_ratio=0.025,
):
    """Group coplanar polygons into planar interior panels vs bevels/curved faces (pure numpy).

    Returns:
        dict with keys:
          - planar_face_mask: (F,) bool
          - patch_ids: (F,) int (-1 if degenerate)
          - patch_normals: dict[int, np.ndarray(3,)]
          - non_coplanar_edges: set[(u, v)] with u < v
    """
    v = np.asarray(verts, dtype=np.float64).reshape(-1, 3)
    n_faces = len(polys)
    if n_faces == 0 or len(v) == 0:
        return {
            "planar_face_mask": np.zeros(0, dtype=bool),
            "patch_ids": np.zeros(0, dtype=np.int64),
            "patch_normals": {},
            "non_coplanar_edges": set(),
        }

    normals = np.zeros((n_faces, 3), dtype=np.float64)
    areas = np.zeros(n_faces, dtype=np.float64)
    centroids = np.zeros((n_faces, 3), dtype=np.float64)
    edge_faces = {}
    for fi, poly in enumerate(polys):
        n, a, c = _poly_normal_area_centroid(v, poly)
        normals[fi] = n
        areas[fi] = a
        centroids[fi] = c
        m = len(poly)
        for k in range(m):
            a_i, b_i = int(poly[k]), int(poly[(k + 1) % m])
            ek = (a_i, b_i) if a_i < b_i else (b_i, a_i)
            edge_faces.setdefault(ek, []).append(fi)

    adj = [set() for _ in range(n_faces)]
    for fs in edge_faces.values():
        if len(fs) == 2:
            adj[fs[0]].add(fs[1])
            adj[fs[1]].add(fs[0])

    bbox_span = v.max(axis=0) - v.min(axis=0)
    bbox_diag = max(float(np.linalg.norm(bbox_span)), 1e-6)
    plane_tol = max(1e-4, 0.0025 * bbox_diag)
    cos_lim = math.cos(math.radians(float(flat_angle_deg)))

    patch_ids = np.full(n_faces, -1, dtype=np.int64)
    patch_normals = {}
    patch_faces = {}
    order = np.argsort(-areas)
    pid = 0
    for seed in order:
        seed = int(seed)
        if patch_ids[seed] != -1:
            continue
        seed_n = normals[seed]
        seed_c = centroids[seed]
        queue = [seed]
        patch_ids[seed] = pid
        members = [seed]
        while queue:
            cur = queue.pop()
            cur_n = normals[cur]
            for nb in adj[cur]:
                if patch_ids[nb] != -1:
                    continue
                if float(np.dot(normals[nb], seed_n)) < cos_lim:
                    continue
                if float(np.dot(normals[nb], cur_n)) < cos_lim:
                    continue
                if abs(float(np.dot(centroids[nb] - seed_c, seed_n))) > plane_tol:
                    continue
                patch_ids[nb] = pid
                members.append(nb)
                queue.append(nb)
        # Area-weighted patch normal
        wn = (normals[members] * areas[members, None]).sum(axis=0)
        wl = float(np.linalg.norm(wn))
        patch_normals[pid] = (wn / wl) if wl > 1e-12 else seed_n.copy()
        patch_faces[pid] = members
        pid += 1

    total_area = max(float(areas.sum()), 1e-12)
    planar_face_mask = np.zeros(n_faces, dtype=bool)
    min_width_abs = float(min_patch_width_ratio) * bbox_diag

    for p_id, members in patch_faces.items():
        p_area = float(areas[members].sum())
        if (p_area / total_area) < float(min_patch_area_ratio):
            continue
        # Measure minimum in-plane width via 2D PCA / oriented span so narrow bevel strips are excluded.
        p_vids = sorted({int(vi) for fi in members for vi in polys[fi]})
        pts = v[p_vids]
        n = patch_normals[p_id]
        up = np.array([1.0, 0.0, 0.0]) if abs(n[0]) < 0.8 else np.array([0.0, 1.0, 0.0])
        u_ax = np.cross(n, up)
        u_ax /= max(float(np.linalg.norm(u_ax)), 1e-12)
        v_ax = np.cross(n, u_ax)
        pts2 = np.column_stack((pts @ u_ax, pts @ v_ax))
        pts2_c = pts2 - pts2.mean(axis=0)
        if len(pts2_c) >= 3:
            cov = (pts2_c.T @ pts2_c) / float(len(pts2_c))
            _eigvals, eigvecs = np.linalg.eigh(cov)
            proj = pts2_c @ eigvecs
            spans = proj.max(axis=0) - proj.min(axis=0)
            min_w = float(spans.min())
        else:
            min_w = 0.0
        if min_w >= min_width_abs:
            planar_face_mask[members] = True

    non_coplanar_edges = set()
    for ek, fs in edge_faces.items():
        if len(fs) != 2:
            non_coplanar_edges.add(ek)
        else:
            f0, f1 = fs[0], fs[1]
            if patch_ids[f0] != patch_ids[f1]:
                non_coplanar_edges.add(ek)
            elif float(np.dot(normals[f0], normals[f1])) < cos_lim:
                non_coplanar_edges.add(ek)

    return {
        "planar_face_mask": planar_face_mask,
        "patch_ids": patch_ids,
        "patch_normals": patch_normals,
        "non_coplanar_edges": non_coplanar_edges,
    }


def _rasterize_segment(mask, x0, y0, x1, y1):
    h, w = mask.shape
    dx = x1 - x0
    dy = y1 - y0
    steps = max(2, int(math.ceil(math.hypot(dx, dy) * 2.0)) + 1)
    ts = np.linspace(0.0, 1.0, steps)
    xs = np.clip(np.floor(x0 + dx * ts).astype(np.int64), 0, w - 1)
    ys = np.clip(np.floor(y0 + dy * ts).astype(np.int64), 0, h - 1)
    mask[ys, xs] = True


def rasterize_planar_interior_mask(
    uv_tris,
    tri_is_planar,
    tri_edge_is_boundary,
    tex_size,
    margin_px=6.0,
):
    """Rasterize a smooth UV-space planar-interior blend mask in [0.0, 1.0] (pure numpy).

    Pixel row 0 corresponds to UV v=0 (matching Blender image.pixels layout).
      - 1.0 inside flat planar faces at distance >= margin_px from any non-coplanar edge
      - smoothstep ramp 0.0 -> 1.0 across [0, margin_px]
      - 0.0 on bevels, curved faces, and directly on non-coplanar boundary edges
    """
    if isinstance(tex_size, (tuple, list)):
        h, w = int(tex_size[0]), int(tex_size[1])
    else:
        h = w = int(tex_size)

    uv = np.asarray(uv_tris, dtype=np.float64).reshape(-1, 3, 2)
    is_pl = np.asarray(tri_is_planar, dtype=bool).reshape(-1)
    is_bd = np.asarray(tri_edge_is_boundary, dtype=bool).reshape(-1, 3)

    planar_px = np.zeros((h, w), dtype=bool)
    edge_px = np.zeros((h, w), dtype=bool)

    for ti in range(len(uv)):
        if not is_pl[ti]:
            continue
        tri = uv[ti]
        px = tri[:, 0] * w
        py = tri[:, 1] * h

        # Rasterize triangle fill
        x0 = max(0, int(math.floor(float(px.min()))))
        x1 = min(w - 1, int(math.ceil(float(px.max()))))
        y0 = max(0, int(math.floor(float(py.min()))))
        y1 = min(h - 1, int(math.ceil(float(py.max()))))
        if x1 >= x0 and y1 >= y0:
            xs = np.arange(x0, x1 + 1, dtype=np.float64) + 0.5
            ys = np.arange(y0, y1 + 1, dtype=np.float64) + 0.5
            gx, gy = np.meshgrid(xs, ys)
            ax, ay = px[0], py[0]
            bx, by = px[1], py[1]
            cx, cy = px[2], py[2]
            denom = (by - ay) * (cx - ax) - (bx - ax) * (cy - ay)
            if abs(denom) > 1e-10:
                w0 = ((by - cy) * (gx - cx) + (cx - bx) * (gy - cy)) / (-denom)
                w1 = ((cy - ay) * (gx - cx) + (ax - cx) * (gy - cy)) / (-denom)
                w2 = 1.0 - w0 - w1
                eps = -1e-4
                inside = (w0 >= eps) & (w1 >= eps) & (w2 >= eps)
                planar_px[y0 : y1 + 1, x0 : x1 + 1] |= inside

        # Rasterize non-coplanar boundary edges of this triangle
        for ek in range(3):
            if is_bd[ti, ek]:
                ea, eb = ek, (ek + 1) % 3
                _rasterize_segment(edge_px, px[ea], py[ea], px[eb], py[eb])

    if not planar_px.any():
        return np.zeros((h, w), dtype=np.float32)

    m_px = max(float(margin_px), 0.0)
    if m_px <= 1e-6 or not edge_px.any():
        return planar_px.astype(np.float32)

    # Vectorized 3x3 chamfer distance transform (exact to <0.1 px over [0, margin_px])
    dist = np.full((h, w), m_px + 2.0, dtype=np.float32)
    dist[edge_px] = 0.0
    diag = np.float32(1.41421356)
    orth = np.float32(1.0)
    n_passes = int(math.ceil(m_px)) + 2
    for _ in range(n_passes):
        prev = dist
        d = prev.copy()
        d[1:, :] = np.minimum(d[1:, :], prev[:-1, :] + orth)
        d[:-1, :] = np.minimum(d[:-1, :], prev[1:, :] + orth)
        d[:, 1:] = np.minimum(d[:, 1:], prev[:, :-1] + orth)
        d[:, :-1] = np.minimum(d[:, :-1], prev[:, 1:] + orth)
        d[1:, 1:] = np.minimum(d[1:, 1:], prev[:-1, :-1] + diag)
        d[1:, :-1] = np.minimum(d[1:, :-1], prev[:-1, 1:] + diag)
        d[:-1, 1:] = np.minimum(d[:-1, 1:], prev[1:, :-1] + diag)
        d[:-1, :-1] = np.minimum(d[:-1, :-1], prev[1:, 1:] + diag)
        dist = d

    t = np.clip(dist / np.float32(m_px), 0.0, 1.0)
    smooth = t * t * (3.0 - 2.0 * t)
    return np.where(planar_px, smooth, np.float32(0.0)).astype(np.float32)


def composite_skew_free_normal(avg_normal_rgba, flat_normal_rgba, planar_mask, normal_y="+Y"):
    """Composite averaged-cage normal (watertight edges) with flat-face normal (unskewed interior)."""
    avg = np.asarray(avg_normal_rgba, dtype=np.float32)
    flt = np.asarray(flat_normal_rgba, dtype=np.float32)
    mask = np.clip(np.asarray(planar_mask, dtype=np.float32), 0.0, 1.0)

    if avg.shape[:2] != flt.shape[:2] or avg.shape[:2] != mask.shape[:2]:
        raise ValueError(f"Mismatched shapes: avg={avg.shape}, flat={flt.shape}, mask={mask.shape}")

    # Never introduce ray-miss holes from flat bake: fall back to watertight averaged cage
    if flt.shape[2] >= 4:
        mask = np.where(flt[..., 3] > 0.5, mask, np.float32(0.0))

    v_avg = avg[..., :3] * 2.0 - 1.0
    v_flt = flt[..., :3] * 2.0 - 1.0
    v_avg = v_avg / np.maximum(np.linalg.norm(v_avg, axis=-1, keepdims=True), 1e-6)
    v_flt = v_flt / np.maximum(np.linalg.norm(v_flt, axis=-1, keepdims=True), 1e-6)

    w = mask[..., None]
    v_blend = (1.0 - w) * v_avg + w * v_flt
    v_blend = v_blend / np.maximum(np.linalg.norm(v_blend, axis=-1, keepdims=True), 1e-6)

    out = avg.copy()
    out[..., :3] = np.clip(0.5 * v_blend + 0.5, 0.0, 1.0)
    if str(normal_y).strip().upper() in ("-Y", "DIRECTX", "DX"):
        out = swizzle_normal_map(out, from_y="+Y", to_y="-Y")
    return out.astype(np.float32)


def composite_skew_free_map(avg_rgba, flat_rgba, planar_mask):
    """Composite scalar or RGB map (AO, height, curvature, thickness, material_id) using planar_mask."""
    avg = np.asarray(avg_rgba, dtype=np.float32)
    flt = np.asarray(flat_rgba, dtype=np.float32)
    mask = np.clip(np.asarray(planar_mask, dtype=np.float32), 0.0, 1.0)
    if flt.shape[2] >= 4:
        mask = np.where(flt[..., 3] > 0.5, mask, np.float32(0.0))
    w = mask[..., None]
    out = avg.copy()
    out[..., :3] = (1.0 - w) * avg[..., :3] + w * flt[..., :3]
    return out.astype(np.float32)


def measure_normal_detail_skew(
    normal_rgba,
    expected_centers_px,
    roi_radius_px=24,
    flat_threshold=0.06,
):
    """Measure centroid shift (px) and circularity/eccentricity of raised details in a normal map.

    Args:
        normal_rgba: (H, W, 4) float 0..1 tangent-space normal map (row 0 = v=0).
        expected_centers_px: list of (cx_px, cy_px) true perpendicular UV pixel centers.
        roi_radius_px: half-size of ROI window around each expected center.
        flat_threshold: minimum sqrt((R-0.5)^2 + (G-0.5)^2) to classify detail pixels.
    """
    arr = np.asarray(normal_rgba, dtype=np.float64)
    h, w = arr.shape[:2]
    dev = np.hypot(arr[..., 0] - 0.5, arr[..., 1] - 0.5)
    alpha = arr[..., 3] if arr.shape[2] >= 4 else np.ones((h, w), dtype=np.float64)

    details = []
    for cx_t, cy_t in expected_centers_px:
        x0 = max(0, int(math.floor(cx_t - roi_radius_px)))
        x1 = min(w, int(math.ceil(cx_t + roi_radius_px)) + 1)
        y0 = max(0, int(math.floor(cy_t - roi_radius_px)))
        y1 = min(h, int(math.ceil(cy_t + roi_radius_px)) + 1)
        sub_dev = dev[y0:y1, x0:x1]
        sub_a = alpha[y0:y1, x0:x1]
        m = (sub_dev > float(flat_threshold)) & (sub_a > 0.5)
        if not m.any():
            details.append(
                {
                    "expected": (round(float(cx_t), 3), round(float(cy_t), 3)),
                    "observed": None,
                    "centroid_shift_px": float(roi_radius_px),
                    "eccentricity": 1.0,
                    "aspect_ratio": 99.0,
                    "pixel_count": 0,
                }
            )
            continue

        ys, xs = np.nonzero(m)
        xs = xs.astype(np.float64) + x0 + 0.5
        ys = ys.astype(np.float64) + y0 + 0.5
        wts = sub_dev[m]
        w_sum = float(wts.sum())
        cx_o = float((xs * wts).sum() / w_sum)
        cy_o = float((ys * wts).sum() / w_sum)
        shift = float(math.hypot(cx_o - cx_t, cy_o - cy_t))

        dx = xs - cx_o
        dy = ys - cy_o
        cxx = float((wts * dx * dx).sum() / w_sum)
        cyy = float((wts * dy * dy).sum() / w_sum)
        cxy = float((wts * dx * dy).sum() / w_sum)
        tr = cxx + cyy
        disc = math.sqrt(max(0.0, (cxx - cyy) ** 2 + 4.0 * cxy * cxy))
        l1 = max(0.5 * (tr + disc), 1e-9)
        l2 = max(0.5 * (tr - disc), 1e-9)
        ecc = math.sqrt(max(0.0, 1.0 - l2 / l1))
        aspect = math.sqrt(l1 / l2)

        details.append(
            {
                "expected": (round(float(cx_t), 3), round(float(cy_t), 3)),
                "observed": (round(cx_o, 3), round(cy_o, 3)),
                "centroid_shift_px": round(shift, 4),
                "eccentricity": round(ecc, 4),
                "aspect_ratio": round(aspect, 4),
                "pixel_count": int(m.sum()),
            }
        )

    if not details:
        return {
            "details": [],
            "mean_centroid_shift_px": 0.0,
            "max_centroid_shift_px": 0.0,
            "mean_eccentricity": 0.0,
            "mean_aspect_ratio": 1.0,
        }
    return {
        "details": details,
        "mean_centroid_shift_px": round(float(np.mean([d["centroid_shift_px"] for d in details])), 4),
        "max_centroid_shift_px": round(float(np.max([d["centroid_shift_px"] for d in details])), 4),
        "mean_eccentricity": round(float(np.mean([d["eccentricity"] for d in details])), 4),
        "mean_aspect_ratio": round(float(np.mean([d["aspect_ratio"] for d in details])), 4),
    }


def validate_baked_channel(channel, pixels_rgba):
    """Validate any baked channel in ALL_PBR_CHANNELS."""
    ch = str(channel).strip().lower()
    arr = np.asarray(pixels_rgba, dtype=np.float64)
    if arr.ndim != 3 or arr.shape[2] < 3 or not np.isfinite(arr).all():
        return {"ok": False, "channel": ch, "variance": 0.0}

    alpha = arr[..., 3] > 0.5 if arr.shape[2] >= 4 else np.ones(arr.shape[:2], dtype=bool)
    if not alpha.any():
        return {"ok": False, "channel": ch, "variance": 0.0}

    if ch == "normal":
        res = validate_baked_normal_map(arr)
        res["channel"] = ch
        return res

    if ch == "bent_normal":
        rgb = arr[..., :3]
        z = rgb[..., 2][alpha]
        mean_z = float(z.mean())
        flipped = float((z < 0.05).mean())
        var = float(rgb[alpha].var())
        ok = mean_z >= 0.50 and flipped <= 0.05 and var > 1e-6
        return {
            "ok": bool(ok),
            "channel": ch,
            "mean_z": round(mean_z, 4),
            "flipped_share": round(flipped, 4),
            "variance": round(var, 6),
        }

    if ch == "material_id":
        rgb = arr[..., :3][alpha]
        q = np.rint(rgb * 16.0).astype(np.int32)
        uniq = len(np.unique(q, axis=0))
        var = float(rgb.var())
        ok = bool(np.isfinite(rgb).all() and (uniq >= 1) and (var > 1e-6 or uniq == 1))
        return {
            "ok": ok,
            "channel": ch,
            "unique_ids": int(uniq),
            "variance": round(var, 6),
        }

    # Scalar maps: ao, curvature, height, thickness
    vals = arr[..., 0][alpha]
    var = float(vals.var())
    return {
        "ok": bool(np.isfinite(vals).all() and var > 1e-6),
        "channel": ch,
        "mean": round(float(vals.mean()), 4),
        "min": round(float(vals.min()), 4),
        "max": round(float(vals.max()), 4),
        "variance": round(var, 6),
    }


# ---------------------------------------------------------------------------
# Phase 5.4 / v2 — Blender Skew-Free Hybrid Baking & 7-Channel PBR Suite
# ---------------------------------------------------------------------------


def _extract_low_planar_info(low_obj, flat_angle_deg=5.0):
    me = low_obj.data
    verts = np.array([tuple(v.co) for v in me.vertices], dtype=np.float64)
    polys = [tuple(p.vertices) for p in me.polygons]
    return classify_planar_faces(verts, polys, flat_angle_deg=flat_angle_deg)


def _compute_uv_planar_mask(low_obj, planar_info, tex, edge_margin_px=6.0):
    me = low_obj.data
    if not me.uv_layers:
        return np.zeros((int(tex), int(tex)), dtype=np.float32)
    uv_layer = me.uv_layers.active
    me.calc_loop_triangles()
    n_tris = len(me.loop_triangles)
    if not n_tris:
        return np.zeros((int(tex), int(tex)), dtype=np.float32)

    tri_loops = np.empty(n_tris * 3, dtype=np.int64)
    tri_verts = np.empty(n_tris * 3, dtype=np.int64)
    tri_polys = np.empty(n_tris, dtype=np.int64)
    me.loop_triangles.foreach_get("loops", tri_loops)
    me.loop_triangles.foreach_get("vertices", tri_verts)
    me.loop_triangles.foreach_get("polygon_index", tri_polys)

    all_uv = np.empty(len(me.loops) * 2, dtype=np.float64)
    uv_layer.data.foreach_get("uv", all_uv)
    uv_tri = all_uv.reshape(-1, 2)[tri_loops.reshape(-1, 3)]
    tri_verts = tri_verts.reshape(-1, 3)

    planar_face_mask = planar_info["planar_face_mask"]
    non_cop = planar_info["non_coplanar_edges"]

    tri_is_planar = planar_face_mask[tri_polys]
    tri_edge_bd = np.zeros((n_tris, 3), dtype=bool)
    for ti in range(n_tris):
        if not tri_is_planar[ti]:
            continue
        vs = tri_verts[ti]
        for ek in range(3):
            a, b = int(vs[ek]), int(vs[(ek + 1) % 3])
            key = (a, b) if a < b else (b, a)
            if key in non_cop:
                tri_edge_bd[ti, ek] = True

    return rasterize_planar_interior_mask(
        uv_tri, tri_is_planar, tri_edge_bd, int(tex), margin_px=float(edge_margin_px)
    )


def build_skew_free_cage(
    low_obj,
    high_obj,
    flat_angle_deg=5.0,
    edge_margin_px=6.0,
    mm_per_stud=None,
    margin=1.25,
    pad_mm=0.3,
    min_mm=0.6,
    max_mm=25.0,
    smooth_iters=3,
    unit_scale="studs",
    mm_per_unit=None,
):
    """Build a skew-free hybrid cage bundle: watertight averaged cage + perpendicular planar flat cage.

    Solves hard-surface projection skew where averaged cage normals tilt rays near bevels/corners
    and stretch circular bolts/rivets into ovals. Returns a bundle dict containing:
      - cage_obj / avg_cage_obj: watertight averaged-normal cage (backward-compatible key)
      - flat_low_obj / flat_cage_obj: split-panel low copy (preserving low_obj shading normals & UVs)
        and its strictly perpendicular uniform-offset flat cage
      - planar_info: planar patch classification & non-coplanar edges for UV mask compositing
    """
    import bmesh  # noqa: PLC0415
    import bpy  # noqa: PLC0415
    from mathutils import Vector  # noqa: PLC0415

    scale_name, mm_per_u = _resolve_scale(
        unit_scale=unit_scale, mm_per_unit=mm_per_unit, mm_per_stud=mm_per_stud
    )
    avg_info = build_bake_cage(
        low_obj,
        high_obj,
        mm_per_stud=mm_per_stud,
        margin=margin,
        pad_mm=pad_mm,
        min_mm=min_mm,
        max_mm=max_mm,
        smooth_iters=smooth_iters,
        unit_scale=unit_scale,
        mm_per_unit=mm_per_unit,
    )
    avg_cage = avg_info["cage_obj"]
    planar_info = _extract_low_planar_info(low_obj, flat_angle_deg=flat_angle_deg)

    # Record per-loop shading normals on low_obj BEFORE splitting edges so flat_low matches tangent space identically.
    low_me = low_obj.data
    low_me.update()
    loop_normals = [tuple(cn.vector) for cn in low_me.corner_normals]

    # Measure per-vertex offset magnitude from avg_cage so each planar patch gets a uniform clearing depth.
    low_verts_co = [v.co.copy() for v in low_me.vertices]
    avg_offsets_u = [
        float((avg_cage.data.vertices[i].co - low_verts_co[i]).length)
        for i in range(len(low_me.vertices))
    ]

    # Build flat_low_obj: duplicate low_obj and split along non-coplanar edges.
    flat_low = low_obj.copy()
    flat_low.data = low_obj.data.copy()
    flat_low.name = f"{low_obj.name}_FLAT_LOW"
    bpy.context.scene.collection.objects.link(flat_low)

    bm = bmesh.new()
    bm.from_mesh(flat_low.data)
    bm.verts.ensure_lookup_table()
    bm.edges.ensure_lookup_table()
    bm.faces.ensure_lookup_table()

    # Tag each face with its planar patch ID & uniform patch offset before splitting.
    patch_ids = planar_info["patch_ids"]
    patch_normals = planar_info["patch_normals"]
    non_cop = planar_info["non_coplanar_edges"]

    # Compute uniform clearing depth per planar patch (max vertex offset in patch * 1.05).
    patch_depth_u = {}
    for fi, poly in enumerate(low_me.polygons):
        pid = int(patch_ids[fi]) if fi < len(patch_ids) else -1
        if pid < 0:
            continue
        d_face = max((avg_offsets_u[vi] for vi in poly.vertices), default=_unit_scale.mm_to_units(min_mm, mm_per_unit=mm_per_u))
        if pid not in patch_depth_u or d_face > patch_depth_u[pid]:
            patch_depth_u[pid] = d_face
    for pid in list(patch_depth_u.keys()):
        patch_depth_u[pid] = max(
            patch_depth_u[pid] * 1.05,
            _unit_scale.mm_to_units(min_mm, mm_per_unit=mm_per_u),
        )

    split_edges = []
    for e in bm.edges:
        a, b = e.verts[0].index, e.verts[1].index
        key = (a, b) if a < b else (b, a)
        if key in non_cop:
            split_edges.append(e)
    if split_edges:
        bmesh.ops.split_edges(bm, edges=split_edges)
    bm.normal_update()
    bm.to_mesh(flat_low.data)
    bm.free()

    # Preserve exact low_obj loop normals on flat_low so MikkTSpace tangent basis matches low_obj!
    if len(flat_low.data.loops) == len(loop_normals):
        flat_low.data.normals_split_custom_set(loop_normals)
    flat_low.data.update()

    # Build flat_cage_obj: strictly perpendicular uniform displacement along each planar patch normal.
    flat_cage = flat_low.copy()
    flat_cage.data = flat_low.data.copy()
    flat_cage.name = f"{low_obj.name}_FLAT_CAGE"
    bpy.context.scene.collection.objects.link(flat_cage)

    fc_me = flat_cage.data
    vert_displaced = [False] * len(fc_me.vertices)
    default_d = _unit_scale.mm_to_units(max(avg_info["mean_depth_mm"], min_mm), mm_per_unit=mm_per_u)
    for fi, poly in enumerate(fc_me.polygons):
        pid = int(patch_ids[fi]) if fi < len(patch_ids) else -1
        if pid in patch_normals:
            n_vec = Vector(tuple(patch_normals[pid])).normalized()
            d_u = patch_depth_u.get(pid, default_d)
        else:
            n_vec = poly.normal.normalized() if poly.normal.length > 1e-8 else Vector((0.0, 0.0, 1.0))
            d_u = default_d
        for vi in poly.vertices:
            if not vert_displaced[vi]:
                fc_me.vertices[vi].co = flat_low.data.vertices[vi].co + n_vec * d_u
                vert_displaced[vi] = True
    fc_me.update()

    flat_low.hide_render = True
    flat_cage.hide_render = True
    avg_cage.hide_render = True

    n_faces = len(low_me.polygons)
    n_planar = int(planar_info["planar_face_mask"].sum()) if n_faces else 0
    return {
        "cage_obj": avg_cage,
        "avg_cage_obj": avg_cage,
        "flat_low_obj": flat_low,
        "flat_cage_obj": flat_cage,
        "planar_info": planar_info,
        "planar_face_count": n_planar,
        "total_face_count": n_faces,
        "planar_ratio": round(n_planar / max(n_faces, 1), 4),
        "flat_angle_deg": float(flat_angle_deg),
        "edge_margin_px": float(edge_margin_px),
        "self_intersections": avg_info["self_intersections"],
        "min_depth_mm": avg_info["min_depth_mm"],
        "max_depth_mm": avg_info["max_depth_mm"],
        "mean_depth_mm": avg_info["mean_depth_mm"],
        "unit_scale": scale_name,
        "mm_per_unit": mm_per_u,
        "_helper_objs": [flat_low, flat_cage],
    }


def cleanup_skew_free_cage(cage_bundle, remove_avg_cage=False):
    """Remove temporary helper objects created by build_skew_free_cage."""
    import bpy  # noqa: PLC0415

    if not isinstance(cage_bundle, dict):
        return
    targets = list(cage_bundle.get("_helper_objs", []))
    if remove_avg_cage and cage_bundle.get("avg_cage_obj") is not None:
        targets.append(cage_bundle["avg_cage_obj"])
    for obj in targets:
        if obj is None:
            continue
        try:
            me = obj.data
            bpy.data.objects.remove(obj, do_unlink=True)
            if me is not None and me.users == 0:
                bpy.data.meshes.remove(me)
        except ReferenceError:
            pass


def _save_rgba_png(pixels_rgba, out_path, colorspace="Non-Color"):
    import bpy  # noqa: PLC0415

    arr = np.asarray(pixels_rgba, dtype=np.float32)
    h, w = arr.shape[:2]
    os.makedirs(os.path.dirname(os.path.abspath(out_path)), exist_ok=True)
    img = bpy.data.images.new("_BakeSaveTmp", w, h, alpha=True)
    img.colorspace_settings.name = colorspace
    img.pixels.foreach_set(np.clip(arr, 0.0, 1.0).ravel())
    img.filepath_raw = os.path.abspath(out_path)
    img.file_format = "PNG"
    img.save()
    bpy.data.images.remove(img)
    return os.path.abspath(out_path)


def _read_image_rgba(img, tex):
    px = np.empty(int(tex) * int(tex) * 4, dtype=np.float32)
    img.pixels.foreach_get(px)
    return px.reshape(int(tex), int(tex), 4)


def _run_cycles_bake_pass(
    source_obj,
    target_obj,
    cage_obj,
    tex,
    bake_type,
    samples=16,
    margin_px=8,
    float_buffer=False,
    use_selected_to_active=True,
    pass_direct=None,
    pass_indirect=None,
    pass_color=None,
):
    """Execute one Cycles bake pass into a fresh image and return (H, W, 4) float32 array."""
    import bpy  # noqa: PLC0415

    sc = bpy.context.scene
    sc.cycles.samples = int(samples)
    bk = sc.render.bake
    bk.use_selected_to_active = bool(use_selected_to_active)
    bk.use_cage = bool(use_selected_to_active and cage_obj is not None)
    bk.cage_object = cage_obj if bk.use_cage else None
    bk.margin = int(margin_px)
    bk.margin_type = "ADJACENT_FACES"
    bk.normal_space = "TANGENT"
    bk.normal_r = "POS_X"
    bk.normal_g = "POS_Y"
    bk.normal_b = "POS_Z"
    bk.use_clear = True
    if pass_direct is not None:
        bk.use_pass_direct = bool(pass_direct)
    if pass_indirect is not None:
        bk.use_pass_indirect = bool(pass_indirect)
    if pass_color is not None:
        bk.use_pass_color = bool(pass_color)

    img = bpy.data.images.new(f"_BakePass_{bake_type}", int(tex), int(tex), alpha=True, float_buffer=bool(float_buffer))
    img.colorspace_settings.name = "Non-Color"
    saved_target_mats = list(target_obj.data.materials)
    _ensure_bake_material(target_obj, img)

    target_was_hidden = target_obj.hide_render
    target_obj.hide_render = False
    src_was_hidden = source_obj.hide_render if source_obj is not None else False
    if source_obj is not None:
        source_obj.hide_render = False

    bpy.ops.object.select_all(action="DESELECT")
    if use_selected_to_active and source_obj is not None:
        source_obj.select_set(True)
    target_obj.select_set(True)
    bpy.context.view_layer.objects.active = target_obj
    sel = [source_obj, target_obj] if (use_selected_to_active and source_obj is not None) else [target_obj]
    with bpy.context.temp_override(object=target_obj, active_object=target_obj, selected_objects=sel):
        bpy.ops.object.bake(type=bake_type)

    px = _read_image_rgba(img, tex)

    target_obj.hide_render = target_was_hidden
    if source_obj is not None:
        source_obj.hide_render = src_was_hidden
    target_obj.data.materials.clear()
    for m in saved_target_mats:
        target_obj.data.materials.append(m)
    bpy.data.images.remove(img)
    return px


def _make_geometry_emit_material(output_name, name="_BakeGeoEmit"):
    import bpy  # noqa: PLC0415

    mat = bpy.data.materials.new(name)
    mat.use_nodes = True
    nt = mat.node_tree
    for n in list(nt.nodes):
        nt.nodes.remove(n)
    out = nt.nodes.new("ShaderNodeOutputMaterial")
    em = nt.nodes.new("ShaderNodeEmission")
    geo = nt.nodes.new("ShaderNodeNewGeometry")
    nt.links.new(geo.outputs[output_name], em.inputs["Color"])
    nt.links.new(em.outputs["Emission"], out.inputs["Surface"])
    return mat


def _make_tangent_emit_material(uv_map_name="", name="_BakeTanEmit"):
    import bpy  # noqa: PLC0415

    mat = bpy.data.materials.new(name)
    mat.use_nodes = True
    nt = mat.node_tree
    for n in list(nt.nodes):
        nt.nodes.remove(n)
    out = nt.nodes.new("ShaderNodeOutputMaterial")
    em = nt.nodes.new("ShaderNodeEmission")
    tan = nt.nodes.new("ShaderNodeTangent")
    tan.direction_type = "UV_MAP"
    if uv_map_name:
        tan.uv_map = uv_map_name
    nt.links.new(tan.outputs["Tangent"], em.inputs["Color"])
    nt.links.new(em.outputs["Emission"], out.inputs["Surface"])
    return mat


def _make_attribute_emit_material(attr_name, name="_BakeAttrEmit"):
    import bpy  # noqa: PLC0415

    mat = bpy.data.materials.new(name)
    mat.use_nodes = True
    nt = mat.node_tree
    for n in list(nt.nodes):
        nt.nodes.remove(n)
    out = nt.nodes.new("ShaderNodeOutputMaterial")
    em = nt.nodes.new("ShaderNodeEmission")
    attr = nt.nodes.new("ShaderNodeAttribute")
    attr.attribute_name = attr_name
    nt.links.new(attr.outputs["Color"], em.inputs["Color"])
    nt.links.new(em.outputs["Emission"], out.inputs["Surface"])
    return mat


def _make_thickness_material(distance=0.5, samples=16, name="_BakeThickness"):
    import bpy  # noqa: PLC0415

    mat = bpy.data.materials.new(name)
    mat.use_nodes = True
    nt = mat.node_tree
    for n in list(nt.nodes):
        nt.nodes.remove(n)
    out = nt.nodes.new("ShaderNodeOutputMaterial")
    em = nt.nodes.new("ShaderNodeEmission")
    ao = nt.nodes.new("ShaderNodeAmbientOcclusion")
    ao.inside = True
    ao.only_local = True
    ao.samples = max(4, min(32, int(samples)))
    ao.inputs["Distance"].default_value = float(max(distance, 1e-4))
    nt.links.new(ao.outputs["AO"], em.inputs["Color"])
    nt.links.new(em.outputs["Emission"], out.inputs["Surface"])
    return mat


def _make_white_diffuse_material(name="_BakeWhiteDiffuse"):
    import bpy  # noqa: PLC0415

    mat = bpy.data.materials.new(name)
    mat.use_nodes = True
    nt = mat.node_tree
    for n in list(nt.nodes):
        nt.nodes.remove(n)
    out = nt.nodes.new("ShaderNodeOutputMaterial")
    diff = nt.nodes.new("ShaderNodeBsdfDiffuse")
    diff.inputs["Color"].default_value = (1.0, 1.0, 1.0, 1.0)
    nt.links.new(diff.outputs["BSDF"], out.inputs["Surface"])
    return mat


def _make_bent_normal_worlds():
    """Return (dir_world, white_world) for exact Cycles cosine-hemisphere bent normal baking."""
    import bpy  # noqa: PLC0415

    w_dir = bpy.data.worlds.new("_BakeBentDirWorld")
    w_dir.use_nodes = True
    nt = w_dir.node_tree
    nt.nodes.clear()
    out = nt.nodes.new("ShaderNodeOutputWorld")
    bg = nt.nodes.new("ShaderNodeBackground")
    geo = nt.nodes.new("ShaderNodeNewGeometry")
    vm = nt.nodes.new("ShaderNodeVectorMath")
    vm.operation = "SCALE"
    vm.inputs["Scale"].default_value = -0.5
    va = nt.nodes.new("ShaderNodeVectorMath")
    va.operation = "ADD"
    va.inputs[1].default_value = (0.5, 0.5, 0.5)
    nt.links.new(geo.outputs["Incoming"], vm.inputs[0])
    nt.links.new(vm.outputs["Vector"], va.inputs[0])
    nt.links.new(va.outputs["Vector"], bg.inputs["Color"])
    nt.links.new(bg.outputs["Background"], out.inputs["Surface"])

    w_white = bpy.data.worlds.new("_BakeBentWhiteWorld")
    w_white.use_nodes = True
    nt2 = w_white.node_tree
    nt2.nodes.clear()
    out2 = nt2.nodes.new("ShaderNodeOutputWorld")
    bg2 = nt2.nodes.new("ShaderNodeBackground")
    bg2.inputs["Color"].default_value = (1.0, 1.0, 1.0, 1.0)
    nt2.links.new(bg2.outputs["Background"], out2.inputs["Surface"])
    return w_dir, w_white


def _make_material_id_materials(high_obj, material_colors=None):
    """Build flat emission material-ID shaders for each slot on high_obj -> (mats, palette)."""
    import bpy  # noqa: PLC0415

    orig_mats = list(high_obj.data.materials)
    n_slots = len(orig_mats)
    created = []
    palette = []

    if n_slots >= 2:
        for i, m in enumerate(orig_mats):
            if material_colors is not None and i < len(material_colors):
                rgb = tuple(float(c) for c in material_colors[i][:3])
            else:
                rgb = _MATERIAL_ID_PALETTE[i % len(_MATERIAL_ID_PALETTE)]
            mat = bpy.data.materials.new(f"_BakeMatID_{i}")
            mat.use_nodes = True
            nt = mat.node_tree
            nt.nodes.clear()
            out = nt.nodes.new("ShaderNodeOutputMaterial")
            em = nt.nodes.new("ShaderNodeEmission")
            em.inputs["Color"].default_value = (rgb[0], rgb[1], rgb[2], 1.0)
            nt.links.new(em.outputs["Emission"], out.inputs["Surface"])
            created.append(mat)
            palette.append({"slot": i, "name": m.name if m else f"Slot_{i}", "rgb": [round(c, 4) for c in rgb]})
    else:
        # Single or zero material slots: use Random Per Island -> bright HSV if multi-island, else palette[0].
        mat = bpy.data.materials.new("_BakeMatID_Island")
        mat.use_nodes = True
        nt = mat.node_tree
        nt.nodes.clear()
        out = nt.nodes.new("ShaderNodeOutputMaterial")
        em = nt.nodes.new("ShaderNodeEmission")
        if material_colors is not None and len(material_colors) >= 1:
            rgb = tuple(float(c) for c in material_colors[0][:3])
            em.inputs["Color"].default_value = (rgb[0], rgb[1], rgb[2], 1.0)
            palette.append({"slot": 0, "name": orig_mats[0].name if orig_mats and orig_mats[0] else "Default", "rgb": [round(c, 4) for c in rgb]})
        else:
            geo = nt.nodes.new("ShaderNodeNewGeometry")
            comb = nt.nodes.new("ShaderNodeCombineColor")
            comb.mode = "HSV"
            comb.inputs["Green"].default_value = 0.78  # Saturation
            comb.inputs["Blue"].default_value = 0.90   # Value
            nt.links.new(geo.outputs["Random Per Island"], comb.inputs["Red"])  # Hue
            nt.links.new(comb.outputs["Color"], em.inputs["Color"])
            palette.append({"slot": 0, "name": "PerIslandHSV", "rgb": None})
        nt.links.new(em.outputs["Emission"], out.inputs["Surface"])
        created.append(mat)

    return created, palette


def _bake_low_tangent_frame(low_obj, tex, margin_px):
    """Bake low_obj world-space (P_lo, N_lo, T_lo, B_lo) in 1-sample float32 passes."""
    import bpy  # noqa: PLC0415

    me = low_obj.data
    uv_name = me.uv_layers.active.name if me.uv_layers and me.uv_layers.active else ""

    # Prepare bitangent sign attribute via MikkTSpace calc_tangents
    bsign_attr_name = "_bake_tmp_bsign"
    has_bsign = False
    if uv_name:
        try:
            me.calc_tangents(uvmap=uv_name)
            signs = np.array([1.0 if lp.bitangent_sign >= 0.0 else 0.0 for lp in me.loops], dtype=np.float32)
            me.free_tangents()
            if bsign_attr_name in me.color_attributes:
                me.color_attributes.remove(me.color_attributes[bsign_attr_name])
            ca = me.color_attributes.new(name=bsign_attr_name, type="FLOAT_COLOR", domain="CORNER")
            rgba = np.ones((len(signs), 4), dtype=np.float32)
            rgba[:, 0] = signs
            rgba[:, 1] = signs
            rgba[:, 2] = signs
            ca.data.foreach_set("color", rgba.ravel())
            has_bsign = True
        except RuntimeError:
            has_bsign = False

    saved_mats = list(me.materials)
    m_pos = _make_geometry_emit_material("Position", "_BakeLowPos")
    m_nrm = _make_geometry_emit_material("Normal", "_BakeLowNrm")
    m_tan = _make_tangent_emit_material(uv_name, "_BakeLowTan")
    m_bs = _make_attribute_emit_material(bsign_attr_name, "_BakeLowBSign") if has_bsign else None

    def _self_emit(mat):
        me.materials.clear()
        me.materials.append(mat)
        return _run_cycles_bake_pass(
            None,
            low_obj,
            None,
            tex,
            "EMIT",
            samples=1,
            margin_px=margin_px,
            float_buffer=True,
            use_selected_to_active=False,
        )

    p_lo = _self_emit(m_pos)[..., :3]
    n_lo = _self_emit(m_nrm)[..., :3]
    t_lo = _self_emit(m_tan)[..., :3]
    if m_bs is not None:
        bs_px = _self_emit(m_bs)[..., 0]
        bsign = np.where(bs_px >= 0.5, 1.0, -1.0).astype(np.float32)
    else:
        bsign = np.ones((int(tex), int(tex)), dtype=np.float32)

    # Restore low_obj materials and clean up temp materials/attribute
    me.materials.clear()
    for m in saved_mats:
        me.materials.append(m)
    for m in (m_pos, m_nrm, m_tan, m_bs):
        if m is not None:
            bpy.data.materials.remove(m)
    if has_bsign and bsign_attr_name in me.color_attributes:
        me.color_attributes.remove(me.color_attributes[bsign_attr_name])

    # Orthonormalize tangent frame
    n_lo = n_lo / np.maximum(np.linalg.norm(n_lo, axis=-1, keepdims=True), 1e-6)
    t_lo = t_lo - np.sum(t_lo * n_lo, axis=-1, keepdims=True) * n_lo
    t_norm = np.linalg.norm(t_lo, axis=-1, keepdims=True)
    # Fallback tangent where UV tangent is degenerate
    fb = np.where(np.abs(n_lo[..., 0:1]) < 0.8, np.array([1.0, 0.0, 0.0], dtype=np.float32), np.array([0.0, 1.0, 0.0], dtype=np.float32))
    fb = np.cross(n_lo, fb)
    fb = fb / np.maximum(np.linalg.norm(fb, axis=-1, keepdims=True), 1e-6)
    t_lo = np.where(t_norm > 1e-5, t_lo / np.maximum(t_norm, 1e-6), fb)
    b_lo = bsign[..., None] * np.cross(n_lo, t_lo)
    b_lo = b_lo / np.maximum(np.linalg.norm(b_lo, axis=-1, keepdims=True), 1e-6)
    return p_lo, n_lo, t_lo, b_lo


def bake_skew_free_normal(
    high_obj,
    low_obj,
    cage_bundle=None,
    out_path=None,
    tex=1024,
    samples=16,
    margin_px=None,
    edge_margin_px=None,
    normal_y="+Y",
    flat_angle_deg=5.0,
    save_debug_maps=False,
    unit_scale="studs",
    mm_per_unit=None,
):
    """Bake a skew-free hybrid tangent-space normal map combining averaged-cage + flat-panel rays.

    Args:
        cage_bundle: dict returned by build_skew_free_cage(...), or a plain cage Object, or None.
    """
    import bpy  # noqa: PLC0415

    pad = int(mip_safe_padding(tex) if margin_px is None else margin_px)
    owns_bundle = False
    if isinstance(cage_bundle, dict) and "flat_cage_obj" in cage_bundle:
        bundle = cage_bundle
    else:
        bundle = build_skew_free_cage(
            low_obj,
            high_obj,
            flat_angle_deg=flat_angle_deg,
            edge_margin_px=6.0 if edge_margin_px is None else edge_margin_px,
            unit_scale=unit_scale,
            mm_per_unit=mm_per_unit,
        )
        owns_bundle = True

    e_margin = float(bundle["edge_margin_px"] if edge_margin_px is None else edge_margin_px)
    sc = bpy.context.scene
    prev_engine = sc.render.engine
    prev_samples = sc.cycles.samples
    prev_denoise = sc.cycles.use_denoising
    prev_vt = sc.view_settings.view_transform
    sc.render.engine = "CYCLES"
    sc.cycles.device = "CPU"
    sc.cycles.use_denoising = False
    sc.view_settings.view_transform = "Standard"

    low_was_hidden = low_obj.hide_render
    try:
        bundle["flat_low_obj"].hide_render = True
        bundle["flat_cage_obj"].hide_render = True
        bundle["avg_cage_obj"].hide_render = True
        avg_px = _run_cycles_bake_pass(
            high_obj,
            low_obj,
            bundle["avg_cage_obj"],
            tex,
            "NORMAL",
            samples=samples,
            margin_px=pad,
            float_buffer=False,
        )
        low_obj.hide_render = True
        flat_px = _run_cycles_bake_pass(
            high_obj,
            bundle["flat_low_obj"],
            bundle["flat_cage_obj"],
            tex,
            "NORMAL",
            samples=samples,
            margin_px=pad,
            float_buffer=False,
        )
        low_obj.hide_render = low_was_hidden
        planar_mask = _compute_uv_planar_mask(low_obj, bundle["planar_info"], tex, edge_margin_px=e_margin)
        comp_px = composite_skew_free_normal(avg_px, flat_px, planar_mask, normal_y=normal_y)

        saved_path = _save_rgba_png(comp_px, out_path, colorspace="Non-Color") if out_path else None
        debug_paths = {}
        if save_debug_maps and out_path:
            stem, ext = os.path.splitext(out_path)
            debug_paths["avg"] = _save_rgba_png(avg_px, f"{stem}_avg{ext}", colorspace="Non-Color")
            debug_paths["flat"] = _save_rgba_png(flat_px, f"{stem}_flat{ext}", colorspace="Non-Color")
            m_rgba = np.dstack([planar_mask, planar_mask, planar_mask, np.ones_like(planar_mask)])
            debug_paths["mask"] = _save_rgba_png(m_rgba, f"{stem}_mask{ext}", colorspace="Non-Color")
    finally:
        low_obj.hide_render = low_was_hidden
        sc.render.engine = prev_engine
        sc.cycles.samples = prev_samples
        sc.cycles.use_denoising = prev_denoise
        sc.view_settings.view_transform = prev_vt
        if owns_bundle:
            cleanup_skew_free_cage(bundle, remove_avg_cage=True)

    return {
        "pixels": comp_px,
        "avg_pixels": avg_px,
        "flat_pixels": flat_px,
        "planar_mask": planar_mask,
        "path": saved_path,
        "debug_paths": debug_paths,
        "normal_y": "+Y" if str(normal_y).strip().upper() in ("+Y", "Y", "OPENGL", "GL") else "-Y",
        "validation": validate_baked_channel("normal", comp_px),
    }


def bake_pbr_channels(
    high_obj,
    low_obj,
    cage_obj=None,
    out_dir=".",
    name="asset",
    tex=1024,
    samples=16,
    margin_px=None,
    channels=ALL_PBR_CHANNELS,
    normal_y="+Y",
    skew_free=True,
    edge_margin_px=6.0,
    flat_angle_deg=5.0,
    thickness_distance=None,
    curvature_radius=None,
    material_colors=None,
    unit_scale="studs",
    mm_per_unit=None,
):
    """Bake up to all 7 synced PBR channels in one coordinated CPU Cycles pass.

    Supported channels:
      1. normal       — MikkTSpace tangent normal (+Y OpenGL or -Y DirectX, optional skew-free hybrid)
      2. bent_normal  — Hemisphere occlusion-weighted unoccluded direction in tangent space
      3. ao           — Ambient occlusion
      4. curvature    — ShaderNodeBevel + Pointiness hybrid (0.5 flat, >0.5 convex, <0.5 concave)
      5. height       — Signed normalized surface displacement along low-poly normal
      6. thickness    — Inverted-normal ray AO (inside=True) for subsurface scattering
      7. material_id  — Flat emission color-coded per high-poly material slot / island
    """
    import bpy  # noqa: PLC0415

    os.makedirs(out_dir, exist_ok=True)
    req_channels = [str(c).strip().lower() for c in channels]
    unknown = [c for c in req_channels if c not in ALL_PBR_CHANNELS]
    if unknown:
        raise ValueError(f"Unknown bake channel(s) {unknown}; expected subset of {ALL_PBR_CHANNELS}")

    scale_name, mm_per_u = _resolve_scale(unit_scale=unit_scale, mm_per_unit=mm_per_unit)
    pad = int(mip_safe_padding(tex) if margin_px is None else margin_px)
    norm_y_sign = "+Y" if str(normal_y).strip().upper() in ("+Y", "Y", "OPENGL", "GL") else "-Y"

    # Build or unwrap cage bundle
    owns_bundle = False
    owns_avg_cage = False
    if isinstance(cage_obj, dict) and "flat_cage_obj" in cage_obj:
        bundle = cage_obj
    elif skew_free:
        bundle = build_skew_free_cage(
            low_obj,
            high_obj,
            flat_angle_deg=flat_angle_deg,
            edge_margin_px=edge_margin_px,
            unit_scale=unit_scale,
            mm_per_unit=mm_per_unit,
        )
        owns_bundle = True
        owns_avg_cage = True
    else:
        if cage_obj is None:
            c_info = build_bake_cage(low_obj, high_obj, unit_scale=unit_scale, mm_per_unit=mm_per_unit)
            avg_c = c_info["cage_obj"]
            owns_avg_cage = True
        else:
            avg_c = cage_obj
        bundle = {"avg_cage_obj": avg_c, "flat_low_obj": None, "flat_cage_obj": None, "planar_info": None}

    avg_cage = bundle["avg_cage_obj"]
    flat_low = bundle.get("flat_low_obj")
    flat_cage = bundle.get("flat_cage_obj")
    use_sf = bool(skew_free and flat_low is not None and flat_cage is not None)
    planar_mask = (
        _compute_uv_planar_mask(low_obj, bundle["planar_info"], tex, edge_margin_px=edge_margin_px)
        if use_sf
        else None
    )

    sc = bpy.context.scene
    prev_engine = sc.render.engine
    prev_samples = sc.cycles.samples
    prev_denoise = sc.cycles.use_denoising
    prev_vt = sc.view_settings.view_transform
    prev_world = sc.world
    prev_max_b = sc.cycles.max_bounces
    prev_diff_b = sc.cycles.diffuse_bounces
    sc.render.engine = "CYCLES"
    sc.cycles.device = "CPU"
    sc.cycles.use_denoising = False
    sc.view_settings.view_transform = "Standard"

    high_saved_mats = list(high_obj.data.materials)
    high_poly_mat_indices = [p.material_index for p in high_obj.data.polygons]

    def _restore_high_mats():
        high_obj.data.materials.clear()
        for m in high_saved_mats:
            high_obj.data.materials.append(m)
        if len(high_poly_mat_indices) == len(high_obj.data.polygons):
            high_obj.data.polygons.foreach_set("material_index", high_poly_mat_indices)

    def _set_high_single_mat(mat):
        high_obj.data.materials.clear()
        high_obj.data.materials.append(mat)
        if len(high_obj.data.polygons):
            high_obj.data.polygons.foreach_set("material_index", [0] * len(high_obj.data.polygons))

    def _bake_hybrid(bake_type, s_count, float_buffer=False, pass_direct=None, pass_indirect=None, pass_color=None):
        if flat_low is not None:
            flat_low.hide_render = True
        if flat_cage is not None:
            flat_cage.hide_render = True
        if avg_cage is not None:
            avg_cage.hide_render = True
        avg_px = _run_cycles_bake_pass(
            high_obj,
            low_obj,
            avg_cage,
            tex,
            bake_type,
            samples=s_count,
            margin_px=pad,
            float_buffer=float_buffer,
            pass_direct=pass_direct,
            pass_indirect=pass_indirect,
            pass_color=pass_color,
        )
        if not use_sf:
            return avg_px, None
        prev_lo_hide = low_obj.hide_render
        low_obj.hide_render = True
        try:
            flt_px = _run_cycles_bake_pass(
                high_obj,
                flat_low,
                flat_cage,
                tex,
                bake_type,
                samples=s_count,
                margin_px=pad,
                float_buffer=float_buffer,
                pass_direct=pass_direct,
                pass_indirect=pass_indirect,
                pass_color=pass_color,
            )
        finally:
            low_obj.hide_render = prev_lo_hide
        return avg_px, flt_px

    paths = {}
    validation = {}
    metadata = {
        "unit_scale": scale_name,
        "mm_per_unit": mm_per_u,
        "normal_y": norm_y_sign,
        "skew_free": use_sf,
    }

    low_frame = None
    need_frame = ("height" in req_channels) or ("bent_normal" in req_channels)
    max_dim = max(float(max(high_obj.dimensions)) if high_obj.dimensions else 1.0, 1e-3)

    try:
        if need_frame:
            low_frame = _bake_low_tangent_frame(low_obj, tex, pad)

        for ch in req_channels:
            out_path = os.path.join(out_dir, f"{name}_{ch}.png")

            if ch == "normal":
                avg_px, flt_px = _bake_hybrid("NORMAL", samples, float_buffer=False)
                if use_sf and flt_px is not None:
                    px = composite_skew_free_normal(avg_px, flt_px, planar_mask, normal_y=norm_y_sign)
                else:
                    px = swizzle_normal_map(avg_px, from_y="+Y", to_y=norm_y_sign) if norm_y_sign == "-Y" else avg_px
                _save_rgba_png(px, out_path, colorspace="Non-Color")
                paths[ch] = out_path
                validation[ch] = validate_baked_channel(ch, px)

            elif ch == "ao":
                avg_px, flt_px = _bake_hybrid("AO", samples, float_buffer=False)
                px = composite_skew_free_map(avg_px, flt_px, planar_mask) if (use_sf and flt_px is not None) else avg_px
                _save_rgba_png(px, out_path, colorspace="Non-Color")
                paths[ch] = out_path
                validation[ch] = validate_baked_channel(ch, px)

            elif ch == "curvature":
                curv_r = float(curvature_radius) if curvature_radius is not None else max(0.005, max_dim * 0.015)
                c_mat = _curvature_material(radius=curv_r)
                _set_high_single_mat(c_mat)
                avg_px, flt_px = _bake_hybrid("EMIT", max(4, samples // 2), float_buffer=False)
                _restore_high_mats()
                bpy.data.materials.remove(c_mat)
                px = composite_skew_free_map(avg_px, flt_px, planar_mask) if (use_sf and flt_px is not None) else avg_px
                _save_rgba_png(px, out_path, colorspace="Non-Color")
                paths[ch] = out_path
                validation[ch] = validate_baked_channel(ch, px)

            elif ch == "height":
                p_lo, n_lo, _t_lo, _b_lo = low_frame
                p_mat = _make_geometry_emit_material("Position", "_BakeHighPos")
                _set_high_single_mat(p_mat)
                avg_px, flt_px = _bake_hybrid("EMIT", max(1, min(4, samples)), float_buffer=True)
                _restore_high_mats()
                bpy.data.materials.remove(p_mat)

                p_hi_rgba = composite_skew_free_map(avg_px, flt_px, planar_mask) if (use_sf and flt_px is not None) else avg_px
                p_hi = p_hi_rgba[..., :3]
                alpha = p_hi_rgba[..., 3]
                signed_h = np.sum((p_hi - p_lo) * n_lo, axis=-1)
                active = alpha > 0.5
                max_abs = float(np.abs(signed_h[active]).max()) if active.any() else 1.0
                max_abs = max(max_abs, 1e-6)
                h01 = np.clip(0.5 + 0.5 * (signed_h / max_abs), 0.0, 1.0).astype(np.float32)
                px = np.dstack([h01, h01, h01, alpha.astype(np.float32)])
                _save_rgba_png(px, out_path, colorspace="Non-Color")
                paths[ch] = out_path
                validation[ch] = validate_baked_channel(ch, px)
                metadata["height_range_units"] = round(max_abs, 6)
                metadata["height_range_mm"] = round(_unit_scale.units_to_mm(max_abs, mm_per_unit=mm_per_u), 4)

            elif ch == "thickness":
                t_dist = float(thickness_distance) if thickness_distance is not None else max(0.05, max_dim * 0.5)
                t_mat = _make_thickness_material(distance=t_dist, samples=max(8, samples))
                _set_high_single_mat(t_mat)
                avg_px, flt_px = _bake_hybrid("EMIT", max(4, samples // 2), float_buffer=False)
                _restore_high_mats()
                bpy.data.materials.remove(t_mat)
                px = composite_skew_free_map(avg_px, flt_px, planar_mask) if (use_sf and flt_px is not None) else avg_px
                _save_rgba_png(px, out_path, colorspace="Non-Color")
                paths[ch] = out_path
                validation[ch] = validate_baked_channel(ch, px)
                metadata["thickness_distance_units"] = round(t_dist, 4)

            elif ch == "bent_normal":
                _p_lo, n_lo, t_lo, b_lo = low_frame
                w_dir, w_white = _make_bent_normal_worlds()
                d_mat = _make_white_diffuse_material()
                _set_high_single_mat(d_mat)
                sc.cycles.max_bounces = 0
                sc.cycles.diffuse_bounces = 0

                sc.world = w_dir
                avg_dir, flt_dir = _bake_hybrid(
                    "DIFFUSE", samples, float_buffer=True, pass_direct=True, pass_indirect=False, pass_color=False
                )
                sc.world = w_white
                avg_wht, flt_wht = _bake_hybrid(
                    "DIFFUSE", samples, float_buffer=True, pass_direct=True, pass_indirect=False, pass_color=False
                )

                sc.world = prev_world
                sc.cycles.max_bounces = prev_max_b
                sc.cycles.diffuse_bounces = prev_diff_b
                _restore_high_mats()
                bpy.data.materials.remove(d_mat)
                bpy.data.worlds.remove(w_dir)
                bpy.data.worlds.remove(w_white)

                dir_px = composite_skew_free_map(avg_dir, flt_dir, planar_mask) if (use_sf and flt_dir is not None) else avg_dir
                wht_px = composite_skew_free_map(avg_wht, flt_wht, planar_mask) if (use_sf and flt_wht is not None) else avg_wht

                b_world = 2.0 * dir_px[..., :3] - wht_px[..., :3]
                b_len = np.linalg.norm(b_world, axis=-1, keepdims=True)
                b_world = np.where(b_len > 1e-4, b_world / np.maximum(b_len, 1e-6), n_lo)

                tx = np.sum(b_world * t_lo, axis=-1)
                ty = np.sum(b_world * b_lo, axis=-1)
                tz = np.maximum(np.sum(b_world * n_lo, axis=-1), 0.0)
                t_vec = np.stack([tx, ty, tz], axis=-1)
                t_len = np.linalg.norm(t_vec, axis=-1, keepdims=True)
                t_vec = np.where(t_len > 1e-5, t_vec / np.maximum(t_len, 1e-6), np.array([0.0, 0.0, 1.0], dtype=np.float32))

                px = np.dstack([np.clip(0.5 * t_vec + 0.5, 0.0, 1.0), dir_px[..., 3:4]]).astype(np.float32)
                if norm_y_sign == "-Y":
                    px = swizzle_normal_map(px, from_y="+Y", to_y="-Y")
                _save_rgba_png(px, out_path, colorspace="Non-Color")
                paths[ch] = out_path
                validation[ch] = validate_baked_channel(ch, px)

            elif ch == "material_id":
                id_mats, palette = _make_material_id_materials(high_obj, material_colors=material_colors)
                high_obj.data.materials.clear()
                for m in id_mats:
                    high_obj.data.materials.append(m)
                if len(id_mats) == 1 and len(high_obj.data.polygons):
                    high_obj.data.polygons.foreach_set("material_index", [0] * len(high_obj.data.polygons))
                elif len(id_mats) > 1 and len(high_poly_mat_indices) == len(high_obj.data.polygons):
                    high_obj.data.polygons.foreach_set("material_index", high_poly_mat_indices)
                high_obj.data.update()
                avg_px, flt_px = _bake_hybrid("EMIT", 1, float_buffer=False)
                _restore_high_mats()
                for m in id_mats:
                    bpy.data.materials.remove(m)
                if use_sf and flt_px is not None:
                    # Use crisp threshold on planar_mask for material_id so flat IDs never muddy together
                    hard_mask = (planar_mask >= 0.5).astype(np.float32)
                    px = composite_skew_free_map(avg_px, flt_px, hard_mask)
                else:
                    px = avg_px
                _save_rgba_png(px, out_path, colorspace="Non-Color")
                paths[ch] = out_path
                validation[ch] = validate_baked_channel(ch, px)
                metadata["material_id_palette"] = palette
    finally:
        _restore_high_mats()
        sc.world = prev_world
        sc.render.engine = prev_engine
        sc.cycles.samples = prev_samples
        sc.cycles.use_denoising = prev_denoise
        sc.view_settings.view_transform = prev_vt
        sc.cycles.max_bounces = prev_max_b
        sc.cycles.diffuse_bounces = prev_diff_b
        if owns_bundle:
            cleanup_skew_free_cage(bundle, remove_avg_cage=owns_avg_cage)
        elif owns_avg_cage and avg_cage is not None:
            try:
                me_c = avg_cage.data
                bpy.data.objects.remove(avg_cage, do_unlink=True)
                if me_c is not None and me_c.users == 0:
                    bpy.data.meshes.remove(me_c)
            except ReferenceError:
                pass

    return {
        "paths": paths,
        "validation": validation,
        "metadata": metadata,
        "normal_y": norm_y_sign,
        "skew_free": use_sf,
        "channels": req_channels,
    }


def bake_micro_array_to_proxy(
    micro_objs,
    proxy_obj=None,
    out_dir=".",
    name="micro_array",
    tex=512,
    samples=16,
    channels=("normal", "ao", "height", "material_id"),
    normal_y="+Y",
    slab_thickness=None,
    pad_xy_ratio=0.06,
    include_base_plate=True,
    unit_scale="studs",
    mm_per_unit=None,
):
    """Transfer a dense cluster of high-poly micro-parts (SMD chips/bolts/louvers) onto a clean 12-tri proxy slab.

    Combines `micro_objs` into a temporary bake source (preserving per-part material slots),
    auto-creates a clean 12-triangle low-poly proxy slab if `proxy_obj` is None, builds a skew-free
    projection cage, and bakes skew-free Normal + AO + Height + Material ID maps.
    """
    import bmesh  # noqa: PLC0415
    import bpy  # noqa: PLC0415
    from mathutils import Vector  # noqa: PLC0415

    objs = [micro_objs] if not isinstance(micro_objs, (list, tuple, set)) else list(micro_objs)
    objs = [o for o in objs if o is not None and o.type == "MESH"]
    if not objs:
        raise ValueError("micro_objs must contain at least one Blender mesh object")

    tris_high = sum(sum(max(0, len(p.vertices) - 2) for p in o.data.polygons) for o in objs)

    # Combine transformed copies of all micro objects into one temporary high-poly mesh with material slots.
    bm_all = bmesh.new()
    mat_list = []
    mat_index_map = {}
    temp_mats = []

    all_world_pts = []
    for idx, o in enumerate(objs):
        mw = o.matrix_world
        me = o.data
        # Ensure each micro object maps to a material slot (by existing material name or deterministic part slot)
        if me.materials and any(m is not None for m in me.materials):
            slot_remap = []
            for m in me.materials:
                key = m.name if m is not None else f"_part_{idx}"
                if key not in mat_index_map:
                    mat_index_map[key] = len(mat_list)
                    mat_list.append(m)
                slot_remap.append(mat_index_map[key])
        else:
            key = f"_MicroSlot_{idx % len(_MATERIAL_ID_PALETTE)}"
            if key not in mat_index_map:
                tm = bpy.data.materials.new(key)
                temp_mats.append(tm)
                mat_index_map[key] = len(mat_list)
                mat_list.append(tm)
            slot_remap = [mat_index_map[key]]

        vert_map = {}
        for v in me.vertices:
            wco = mw @ v.co
            all_world_pts.append((wco.x, wco.y, wco.z))
            vert_map[v.index] = bm_all.verts.new(wco)
        for p in me.polygons:
            try:
                nf = bm_all.faces.new([vert_map[vi] for vi in p.vertices])
                nf.smooth = p.use_smooth
                si = p.material_index if p.material_index < len(slot_remap) else 0
                nf.material_index = slot_remap[si]
            except ValueError:
                continue

    pts_arr = np.asarray(all_world_pts, dtype=np.float64)
    bmin = pts_arr.min(axis=0)
    bmax = pts_arr.max(axis=0)
    span = np.maximum(bmax - bmin, 1e-4)
    pad_x = float(span[0] * pad_xy_ratio)
    pad_y = float(span[1] * pad_xy_ratio)
    sx = float(span[0] + 2.0 * pad_x)
    sy = float(span[1] + 2.0 * pad_y)
    sz = float(slab_thickness) if slab_thickness is not None else max(float(span[2] * 0.35), min(sx, sy) * 0.04, 1e-3)
    cx = float(0.5 * (bmin[0] + bmax[0]))
    cy = float(0.5 * (bmin[1] + bmax[1]))
    cz = float(bmin[2] - 0.5 * sz)

    if include_base_plate:
        # Backing substrate slightly below micro base so gaps between micro-parts bake clean flat normal/AO/ID
        base_mat = bpy.data.materials.new("_MicroSubstrate")
        temp_mats.append(base_mat)
        base_slot = len(mat_list)
        mat_list.append(base_mat)
        ret_bp = bmesh.ops.create_cube(bm_all, size=1.0)
        bmesh.ops.scale(bm_all, vec=(sx, sy, sz), verts=ret_bp["verts"])
        bmesh.ops.translate(bm_all, vec=(cx, cy, cz - 1e-4 * float(span[2])), verts=ret_bp["verts"])
        bp_set = set(ret_bp["verts"])
        for f in bm_all.faces:
            if all(v in bp_set for v in f.verts):
                f.smooth = False
                f.material_index = base_slot

    bm_all.normal_update()
    high_me = bpy.data.meshes.new(f"_{name}_MicroHigh")
    bm_all.to_mesh(high_me)
    bm_all.free()
    for m in mat_list:
        high_me.materials.append(m)
    combined_high = bpy.data.objects.new(f"_{name}_MicroHigh", high_me)
    bpy.context.scene.collection.objects.link(combined_high)

    # Create or validate clean 12-triangle proxy slab
    created_proxy = False
    if proxy_obj is None:
        bm_p = bmesh.new()
        bmesh.ops.create_cube(bm_p, size=1.0)
        bmesh.ops.scale(bm_p, vec=(sx, sy, sz), verts=bm_p.verts[:])
        bmesh.ops.translate(bm_p, vec=(cx, cy, cz), verts=bm_p.verts[:])
        for f in bm_p.faces:
            f.smooth = False
        p_me = bpy.data.meshes.new(f"{name}_ProxySlab")
        bm_p.to_mesh(p_me)
        bm_p.free()
        proxy_obj = bpy.data.objects.new(f"{name}_ProxySlab", p_me)
        bpy.context.scene.collection.objects.link(proxy_obj)
        created_proxy = True

    if not proxy_obj.data.uv_layers:
        unwrap_and_pack(proxy_obj, tex=tex, angle_deg=30.0, mirror_stack=False, unit_scale=unit_scale, mm_per_unit=mm_per_unit)

    tris_proxy = sum(max(0, len(p.vertices) - 2) for p in proxy_obj.data.polygons)
    scale_name, mm_per_u = _resolve_scale(unit_scale=unit_scale, mm_per_unit=mm_per_unit)
    # Ensure cage max_mm covers tall micro-parts generously
    z_height_mm = _unit_scale.units_to_mm(float(bmax[2] - bmin[2]), mm_per_unit=mm_per_u)
    cage_max_mm = max(25.0, z_height_mm * 2.5 + 5.0)

    bundle = build_skew_free_cage(
        proxy_obj,
        combined_high,
        flat_angle_deg=5.0,
        edge_margin_px=max(2.0, min(4.0, tex / 128.0)),
        max_mm=cage_max_mm,
        unit_scale=unit_scale,
        mm_per_unit=mm_per_unit,
    )
    try:
        bake_res = bake_pbr_channels(
            combined_high,
            proxy_obj,
            cage_obj=bundle,
            out_dir=out_dir,
            name=name,
            tex=tex,
            samples=samples,
            channels=channels,
            normal_y=normal_y,
            skew_free=True,
            edge_margin_px=bundle["edge_margin_px"],
            unit_scale=unit_scale,
            mm_per_unit=mm_per_unit,
        )
    finally:
        cleanup_skew_free_cage(bundle, remove_avg_cage=True)
        bpy.data.objects.remove(combined_high, do_unlink=True)
        if high_me.users == 0:
            bpy.data.meshes.remove(high_me)
        for tm in temp_mats:
            if tm.users == 0:
                bpy.data.materials.remove(tm)

    return {
        "proxy_obj": proxy_obj,
        "created_proxy": created_proxy,
        "micro_part_count": len(objs),
        "tris_high": int(tris_high),
        "tris_proxy": int(tris_proxy),
        "reduction_ratio": round(1.0 - float(tris_proxy) / max(float(tris_high), 1.0), 5),
        "paths": bake_res["paths"],
        "validation": bake_res["validation"],
        "metadata": bake_res["metadata"],
        "normal_y": bake_res["normal_y"],
        "skew_free": True,
        "channels": bake_res["channels"],
    }
