"""retopo_organic.py — Symmetry-aware, feature-preserving quad retopology for organic/sculpted meshes.

Pipeline:
  1. Auto-detect bilateral symmetry (X/Y/Z) -> half-mesh bisect with temporary watertight cap
  2. Feature-preserving QuadriFlow (use_preserve_sharp=True, smooth_normals=True) at 1000x scale
  3. Centerline snap + clean mirror (if symmetric)
  4. Shrinkwrap + gentle tangential relax + final Shrinkwrap projection (< 0.2 mm adherence on smooth sculpts)
  5. Pole-valence cleanup (>= 6 curved star poles)
  6. Keep pure quads in <name>_game_quads.blend; triangulate deterministically only at final export
"""

import math
import os
import sys

_HERE = os.path.dirname(os.path.abspath(__file__))
if _HERE not in sys.path:
    sys.path.insert(0, _HERE)

import topo_audit  # noqa: E402

RETOPO_SCALE = 1000.0


def should_use_symmetry(verts, axis="X", tol=1e-2, min_rate=0.90):
    """Return True if vertex symmetry across `axis` meets `min_rate`."""
    res = topo_audit.symmetry_coherence(verts, axis=axis, tol=tol)
    return res["total"] > 0 and res["rate"] >= float(min_rate)


def target_quad_count(target_tris, symmetric=False):
    """Compute QuadriFlow target_faces for full or half-mirrored retopology."""
    t = max(64, int(target_tris))
    if symmetric:
        return max(32, t // 4)
    return max(64, t // 2)


def _apply_modifier(obj, mod_type, **props):
    import bpy  # noqa: PLC0415

    mod = obj.modifiers.new(f"org_{mod_type.lower()}", mod_type)
    for k, v in props.items():
        setattr(mod, k, v)
    bpy.ops.object.select_all(action="DESELECT")
    obj.select_set(True)
    bpy.context.view_layer.objects.active = obj
    with bpy.context.temp_override(object=obj, active_object=obj, selected_objects=[obj]):
        bpy.ops.object.modifier_apply(modifier=mod.name)


def _axis_index(axis):
    ax = axis.upper()
    if ax not in ("X", "Y", "Z"):
        raise ValueError(f"axis must be X, Y, or Z (got {axis!r})")
    return {"X": 0, "Y": 1, "Z": 2}[ax]


def _bbox_center_on_axis(obj, ax):
    xs = [v.co[ax] for v in obj.data.vertices]
    return 0.5 * (min(xs) + max(xs)) if xs else 0.0


def _has_surface_symmetry(obj, axis="X", tol=1e-2, min_rate=0.90):
    """Detect surface symmetry via BVHTree (works even for dyntopo/icosphere triangle soups)."""
    from mathutils import Vector  # noqa: PLC0415
    from mathutils.bvhtree import BVHTree  # noqa: PLC0415

    me = obj.data
    if not me.vertices or not me.polygons:
        return False
    ax = _axis_index(axis)
    verts = [v.co for v in me.vertices]
    polys = [tuple(p.vertices) for p in me.polygons]
    center = _bbox_center_on_axis(obj, ax)
    bvh = BVHTree.FromPolygons(verts, polys, epsilon=1e-6)
    step = max(1, len(verts) // 2000)
    samples = verts[::step]
    matched = 0
    for co in samples:
        mir = Vector(co)
        mir[ax] = 2.0 * center - mir[ax]
        _loc, _n, _idx, d = bvh.find_nearest(mir)
        if d is not None and d <= float(tol):
            matched += 1
    return (matched / len(samples)) >= float(min_rate)


def _bisect_half(obj, axis="X"):
    """Bisect mesh along symmetry plane, keeping +axis half with temporary watertight cap -> center."""
    import bmesh  # noqa: PLC0415
    from mathutils import Vector  # noqa: PLC0415

    ax = _axis_index(axis)
    center = _bbox_center_on_axis(obj, ax)
    plane_co = Vector((center if ax == 0 else 0.0, center if ax == 1 else 0.0, center if ax == 2 else 0.0))
    plane_no = Vector((1.0 if ax == 0 else 0.0, 1.0 if ax == 1 else 0.0, 1.0 if ax == 2 else 0.0))

    bm = bmesh.new()
    bm.from_mesh(obj.data)
    geom = bm.verts[:] + bm.edges[:] + bm.faces[:]
    res = bmesh.ops.bisect_plane(
        bm,
        geom=geom,
        dist=1e-5,
        plane_co=plane_co,
        plane_no=plane_no,
        clear_inner=True,
        clear_outer=False,
    )
    cut_edges = [g for g in res.get("geom_cut", []) if isinstance(g, bmesh.types.BMEdge) and g.is_valid]
    if cut_edges:
        bmesh.ops.triangle_fill(bm, edges=cut_edges, use_beauty=False)
    bm.normal_update()
    bm.to_mesh(obj.data)
    obj.data.update()
    bm.free()
    return center


def _run_quadriflow(obj, target_faces, preserve_sharp=True, preserve_boundary=True, smooth_normals=True, seed=0):
    """Run Blender QuadriFlow at RETOPO_SCALE; return True on success."""
    import bpy  # noqa: PLC0415
    from mathutils import Matrix  # noqa: PLC0415

    before = (len(obj.data.vertices), len(obj.data.polygons))
    obj.data.transform(Matrix.Scale(RETOPO_SCALE, 4))
    obj.data.update()

    bpy.ops.object.select_all(action="DESELECT")
    obj.select_set(True)
    bpy.context.view_layer.objects.active = obj
    try:
        with bpy.context.temp_override(object=obj, active_object=obj, selected_objects=[obj]):
            res = bpy.ops.object.quadriflow_remesh(
                target_faces=max(32, int(target_faces)),
                use_mesh_symmetry=False,
                use_preserve_sharp=bool(preserve_sharp),
                use_preserve_boundary=bool(preserve_boundary),
                smooth_normals=bool(smooth_normals),
                seed=int(seed),
            )
    except RuntimeError:
        res = {"CANCELLED"}

    obj.data.transform(Matrix.Scale(1.0 / RETOPO_SCALE, 4))
    obj.data.update()
    bpy.context.view_layer.update()
    after = (len(obj.data.vertices), len(obj.data.polygons))
    return "FINISHED" in res and bool(obj.data.polygons) and after != before


def _strip_cap_and_snap(obj, axis="X", center=0.0, merge_tol=1e-3):
    """Strip temporary symmetry cap faces, clean any boundary n-gons, and snap boundary verts to `center`."""
    import bmesh  # noqa: PLC0415

    ax = _axis_index(axis)
    bm = bmesh.new()
    bm.from_mesh(obj.data)
    bm.verts.ensure_lookup_table()
    bm.faces.ensure_lookup_table()
    xs = [v.co[ax] for v in bm.verts]
    span = max((max(xs) - min(xs)) if xs else 0.0, 0.1)
    cap_tol = max(merge_tol * 4.0, span * 0.015)

    cap_faces = [
        f
        for f in bm.faces
        if all(abs(v.co[ax] - center) <= cap_tol for v in f.verts) and abs(f.normal[ax]) > 0.85
    ]
    if cap_faces:
        bmesh.ops.delete(bm, geom=cap_faces, context="FACES")

    loose = [v for v in bm.verts if v.is_valid and not v.link_faces]
    if loose:
        bmesh.ops.delete(bm, geom=loose, context="VERTS")

    bm.edges.ensure_lookup_table()
    snap_tol = max(merge_tol * 8.0, span * 0.05)
    for v in bm.verts:
        if v.is_boundary and abs(v.co[ax] - center) <= snap_tol:
            v.co[ax] = center

    ngons = [f for f in bm.faces if f.is_valid and len(f.verts) > 4]
    if ngons:
        res_tri = bmesh.ops.triangulate(bm, faces=ngons, quad_method="BEAUTY", ngon_method="BEAUTY")
        new_tris = [f for f in res_tri.get("faces", []) if f.is_valid and len(f.verts) == 3]
        if new_tris:
            bmesh.ops.join_triangles(
                bm,
                faces=new_tris,
                cmp_seam=True,
                cmp_sharp=True,
                cmp_uvs=True,
                cmp_materials=True,
                angle_face_threshold=math.radians(30.0),
                angle_shape_threshold=math.radians(45.0),
            )
        leftover = [f for f in bm.faces if f.is_valid and len(f.verts) > 4]
        if leftover:
            bmesh.ops.triangulate(bm, faces=leftover, quad_method="BEAUTY", ngon_method="BEAUTY")

    bm.normal_update()
    bm.to_mesh(obj.data)
    obj.data.update()
    bm.free()


def _mirror_across_axis(obj, axis="X", center=0.0, merge_tol=1e-3):
    """Snap boundary centerline verts to `center` and mirror cleanly across `axis`."""
    import bmesh  # noqa: PLC0415
    from mathutils import Matrix, Vector  # noqa: PLC0415

    ax = _axis_index(axis)
    bm = bmesh.new()
    bm.from_mesh(obj.data)
    xs = [v.co[ax] for v in bm.verts]
    span = max((max(xs) - min(xs)) if xs else 0.0, 0.1)
    snap_tol = max(merge_tol * 8.0, span * 0.05)
    for v in bm.verts:
        if v.is_boundary and abs(v.co[ax] - center) <= snap_tol:
            v.co[ax] = center
    bm.normal_update()
    bm.to_mesh(obj.data)
    bm.free()

    shift = Vector((center if ax == 0 else 0.0, center if ax == 1 else 0.0, center if ax == 2 else 0.0))
    if shift.length > 0.0:
        obj.data.transform(Matrix.Translation(-shift))
    _apply_modifier(
        obj,
        "MIRROR",
        use_axis=(ax == 0, ax == 1, ax == 2),
        use_clip=True,
        use_bisect_axis=(False, False, False),
        merge_threshold=float(max(merge_tol, 2e-3)),
    )
    if shift.length > 0.0:
        obj.data.transform(Matrix.Translation(shift))
    bm = bmesh.new()
    bm.from_mesh(obj.data)
    bmesh.ops.recalc_face_normals(bm, faces=bm.faces[:])
    bm.to_mesh(obj.data)
    bm.free()
    obj.data.update()


def _build_symmetry_pairs(obj, axis="X", center=0.0, tol=1e-3):
    """Record centerline vertex indices and 1-to-1 (pos_idx, neg_idx) mirror pairs."""
    ax = _axis_index(axis)
    me = obj.data
    center_verts = []
    pos = []
    neg = []
    for i, v in enumerate(me.vertices):
        dx = v.co[ax] - center
        if abs(dx) <= tol:
            center_verts.append(i)
        elif dx > 0:
            pos.append((i, v.co.copy()))
        else:
            neg.append((i, v.co.copy()))

    used_neg = set()
    pairs = []
    for pid, pco in pos:
        mir = pco.copy()
        mir[ax] = 2.0 * center - mir[ax]
        best_nid = None
        best_d = float("inf")
        for nid, nco in neg:
            if nid in used_neg:
                continue
            d = (nco - mir).length
            if d < best_d:
                best_d = d
                best_nid = nid
        if best_nid is not None and best_d <= max(tol * 4.0, 1e-2):
            used_neg.add(best_nid)
            pairs.append((pid, best_nid))
    return center_verts, pairs


def _enforce_symmetry_pairs(obj, axis, center, center_verts, pairs):
    """Snap centerline vertices and mirror +axis coordinates onto paired -axis vertices."""
    ax = _axis_index(axis)
    vs = obj.data.vertices
    for cid in center_verts:
        if cid < len(vs):
            vs[cid].co[ax] = center
    for pid, nid in pairs:
        if pid < len(vs) and nid < len(vs):
            mco = vs[pid].co.copy()
            mco[ax] = 2.0 * center - mco[ax]
            vs[nid].co = mco
    obj.data.update()


def _snap_and_mirror(obj, axis="X", center=0.0, merge_tol=1e-3):
    """Strip temporary symmetry cap faces, snap centerline verts, and mirror across `axis`."""
    _strip_cap_and_snap(obj, axis=axis, center=center, merge_tol=merge_tol)
    _mirror_across_axis(obj, axis=axis, center=center, merge_tol=merge_tol)


def project_to_master(low_obj, high_obj, relax_iters=3, relax_strength=0.30, axis=None, sym_center=0.0):
    """Shrinkwrap onto high_obj, gently smooth flow, and re-project tightly onto high_obj."""
    _apply_modifier(
        low_obj,
        "SHRINKWRAP",
        target=high_obj,
        wrap_method="NEAREST_SURFACEPOINT",
        wrap_mode="ON_SURFACE",
    )
    if relax_iters > 0 and relax_strength > 0.0:
        _apply_modifier(
            low_obj,
            "SMOOTH",
            factor=float(relax_strength),
            iterations=int(relax_iters),
            use_x=True,
            use_y=True,
            use_z=True,
        )
        _apply_modifier(
            low_obj,
            "SHRINKWRAP",
            target=high_obj,
            wrap_method="NEAREST_SURFACEPOINT",
            wrap_mode="ON_SURFACE",
        )
    if axis is not None:
        ax = _axis_index(axis)
        xs = [v.co[ax] for v in low_obj.data.vertices]
        span = max((max(xs) - min(xs)) if xs else 0.0, 0.1)
        tol = max(1e-4, span * 5e-4)
        for v in low_obj.data.vertices:
            if abs(v.co[ax] - sym_center) <= tol:
                v.co[ax] = sym_center
        low_obj.data.update()


def cleanup_poles(obj, high_obj=None, min_valence=6, max_passes=3, axis=None, sym_center=0.0):
    """Reduce curved high-valence star poles without breaking quad loops or symmetry."""
    import bmesh  # noqa: PLC0415

    ax = _axis_index(axis) if axis is not None else None
    before_audit = topo_audit.audit_object(obj, profile="organic", axis=axis or "X")
    poles_before = before_audit["poles"]["star_pole_count"]

    for _ in range(int(max_passes)):
        bm = bmesh.new()
        bm.from_mesh(obj.data)
        bm.verts.ensure_lookup_table()
        bm.edges.ensure_lookup_table()
        bm.faces.ensure_lookup_table()

        verts_arr = [tuple(v.co) for v in bm.verts]
        polys = [tuple(v.index for v in f.verts) for f in bm.faces]
        pole_info = topo_audit.pole_valence(verts_arr, polys, min_valence=min_valence)
        if not pole_info["star_poles"]:
            bm.free()
            break

        changed = False
        # 1. Join adjacent triangle pairs touching a star pole into quads.
        tris_near = {
            f
            for vid in pole_info["star_poles"]
            if vid < len(bm.verts) and bm.verts[vid].is_valid
            for f in bm.verts[vid].link_faces
            if len(f.verts) == 3
        }
        if tris_near:
            res = bmesh.ops.join_triangles(
                bm,
                faces=list(tris_near),
                cmp_seam=True,
                cmp_sharp=True,
                cmp_uvs=True,
                cmp_materials=True,
                angle_face_threshold=math.radians(30.0),
                angle_shape_threshold=math.radians(45.0),
            )
            if res.get("faces"):
                changed = True

        # 2. Collapse ultra-short non-boundary, non-centerline edges on remaining poles.
        bm.edges.ensure_lookup_table()
        edge_lens = [e.calc_length() for e in bm.edges if e.is_valid]
        mean_len = sum(edge_lens) / max(len(edge_lens), 1)
        for vid in pole_info["star_poles"]:
            if vid >= len(bm.verts) or not bm.verts[vid].is_valid:
                continue
            v = bm.verts[vid]
            if len(v.link_edges) < min_valence or v.is_boundary:
                continue
            if ax is not None and abs(v.co[ax] - sym_center) < 1e-4:
                continue
            cands = [
                e
                for e in v.link_edges
                if e.is_valid
                and not e.is_boundary
                and e.smooth
                and not e.seam
                and e.calc_length() < 0.30 * mean_len
                and all(len(f.verts) == 4 for f in e.link_faces)
            ]
            if cands:
                shortest = min(cands, key=lambda e: e.calc_length())
                ov = shortest.other_vert(v)
                if ax is None or abs(ov.co[ax] - sym_center) >= 1e-4:
                    bmesh.ops.collapse(bm, edges=[shortest], uvs=True)
                    changed = True

        if changed:
            bm.normal_update()
            bm.to_mesh(obj.data)
            obj.data.update()
        bm.free()
        if not changed:
            break

    if high_obj is not None:
        _apply_modifier(
            obj,
            "SHRINKWRAP",
            target=high_obj,
            wrap_method="NEAREST_SURFACEPOINT",
            wrap_mode="ON_SURFACE",
        )

    after_audit = topo_audit.audit_object(obj, profile="organic", axis=axis or "X")
    return {"poles_before": poles_before, "poles_after": after_audit["poles"]["star_pole_count"]}


def triangulate_for_export(obj):
    """Deterministically triangulate quad mesh only for final game export."""
    _apply_modifier(
        obj,
        "TRIANGULATE",
        quad_method="SHORTEST_DIAGONAL",
        ngon_method="BEAUTY",
        keep_custom_normals=True,
    )
    return sum(max(0, len(p.vertices) - 2) for p in obj.data.polygons)


def retopo_organic(
    obj,
    high_obj,
    target_tris,
    symmetry="auto",
    axis="X",
    mm_per_stud=280.0,
    quads_blend_path=None,
    triangulate=False,
    seed=0,
):
    """Run symmetry-aware, feature-preserving organic quad retopology on `obj` toward `high_obj`."""
    import bpy  # noqa: PLC0415
    import rbx_optimize  # noqa: PLC0415

    tris_before = sum(max(0, len(p.vertices) - 2) for p in obj.data.polygons)
    ax = _axis_index(axis)
    verts_arr, _polys, _se, _sm = topo_audit.extract_object_data(high_obj)
    if symmetry == "auto":
        sym_tol = max(1e-3, max(high_obj.dimensions) * 0.015)
        use_sym = should_use_symmetry(verts_arr, axis=axis, tol=sym_tol) or _has_surface_symmetry(
            high_obj, axis=axis, tol=sym_tol
        )
    else:
        use_sym = bool(symmetry)

    sym_center = _bbox_center_on_axis(obj, ax) if use_sym else 0.0
    keep_mesh = obj.data.copy()
    ok = False
    if use_sym:
        sym_center = _bisect_half(obj, axis=axis)
        half_faces = target_quad_count(target_tris, symmetric=True)
        ok = _run_quadriflow(
            obj,
            half_faces,
            preserve_sharp=True,
            preserve_boundary=True,
            smooth_normals=True,
            seed=seed,
        )
        if ok:
            _snap_and_mirror(obj, axis=axis, center=sym_center)
    else:
        full_faces = target_quad_count(target_tris, symmetric=False)
        ok = _run_quadriflow(
            obj,
            full_faces,
            preserve_sharp=True,
            preserve_boundary=True,
            smooth_normals=True,
            seed=seed,
        )

    if ok:
        bpy.data.meshes.remove(keep_mesh)
    else:
        # Restore untouched mesh and try full-mesh QuadriFlow once if half-mesh failed.
        name = obj.data.name
        old = obj.data
        obj.data = keep_mesh
        keep_mesh.name = name
        bpy.data.meshes.remove(old)
        use_sym = False
        ok = _run_quadriflow(
            obj,
            target_quad_count(target_tris, symmetric=False),
            preserve_sharp=True,
            preserve_boundary=True,
            smooth_normals=True,
            seed=seed,
        )

    sym_pairs = _build_symmetry_pairs(obj, axis=axis, center=sym_center) if use_sym else ([], [])
    project_to_master(
        obj,
        high_obj,
        relax_iters=3,
        relax_strength=0.30,
        axis=axis if use_sym else None,
        sym_center=sym_center,
    )
    if use_sym:
        _enforce_symmetry_pairs(obj, axis, sym_center, *sym_pairs)
    n_verts_pre_poles = len(obj.data.vertices)
    poles_cleanup = cleanup_poles(
        obj,
        high_obj=high_obj,
        axis=axis if use_sym else None,
        sym_center=sym_center,
    )
    if use_sym and len(obj.data.vertices) == n_verts_pre_poles:
        _enforce_symmetry_pairs(obj, axis, sym_center, *sym_pairs)

    if len(obj.data.polygons):
        obj.data.polygons.foreach_set("use_smooth", [True] * len(obj.data.polygons))
        obj.data.update()

    if quads_blend_path:
        os.makedirs(os.path.dirname(os.path.abspath(quads_blend_path)), exist_ok=True)
        bpy.data.libraries.write(os.path.abspath(quads_blend_path), {obj}, fake_user=True)

    dev = rbx_optimize.deviation(high_obj, obj, mm_per_stud=mm_per_stud, count=10000)
    audit = topo_audit.audit_object(obj, profile="organic", axis=axis)

    if triangulate:
        triangulate_for_export(obj)

    tris_after = sum(max(0, len(p.vertices) - 2) for p in obj.data.polygons)
    return {
        "ok": bool(ok),
        "tris_before": tris_before,
        "tris_after": tris_after,
        "symmetric": bool(use_sym),
        "deviation": dev,
        "poles_cleanup": poles_cleanup,
        "quads_blend_path": quads_blend_path,
        "audit": audit,
    }
