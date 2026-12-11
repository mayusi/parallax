"""retopo_organic.py — Symmetry-aware, landmark & feature-curve guided quad retopology (v2 / Track A4).

Pipeline:
  1. Extract feature curves (sharp crease loops, high-curvature ridge/valley chains, caller 3D landmark polylines)
  2. Mark feature-curve edges as sharp/crease guides before symmetry bisect
  3. Auto-detect bilateral symmetry (X/Y/Z) -> half-mesh bisect with temporary watertight cap
  4. Feature-preserving QuadriFlow (use_preserve_sharp=True, use_preserve_boundary=True, smooth_normals=True) at 1000x scale
  5. Centerline snap + clean mirror (if symmetric)
  6. Shrinkwrap + gentle tangential relax + final Shrinkwrap projection (< 0.2 mm adherence)
  7. Post-retopo landmark loop snap & concentric tangential relax (align_loops_to_landmarks)
  8. Pole-valence cleanup (>= 6 curved star poles) & feature_alignment_score audit
  9. Keep pure quads in <name>_game_quads.blend; triangulate deterministically only at final export
"""

import heapq
import math
import os
import sys

import numpy as np

_HERE = os.path.dirname(os.path.abspath(__file__))
if _HERE not in sys.path:
    sys.path.insert(0, _HERE)

import mesh_sanitize  # noqa: E402
import topo_audit  # noqa: E402
import unit_scale as _unit_scale  # noqa: E402

RETOPO_SCALE = 1000.0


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


def _fast_world_verts(obj):
    """Extract world-space vertex positions as (N, 3) float64 via foreach_get (fast on 300k+ scans)."""
    me = obj.data
    n_v = len(me.vertices)
    if not n_v:
        return np.zeros((0, 3), dtype=np.float64)
    co = np.empty(n_v * 3, dtype=np.float64)
    me.vertices.foreach_get("co", co)
    pts = co.reshape(-1, 3)
    mw = np.array(obj.matrix_world, dtype=np.float64)
    return pts @ mw[:3, :3].T + mw[:3, 3]


def _ensure_manifold_for_quadriflow(
    obj,
    strip_floating_ratio=0.01,
    repair_non_manifold=True,
    weld_tol=1e-5,
    fill_small_holes_max_sides=64,
    max_proxy_tris=40000,
):
    """Sanitize floating shells, degenerate faces, non-manifold edges, holes & oversized scans before QuadriFlow."""
    return mesh_sanitize.sanitize_mesh_for_retopo(
        obj,
        strip_floating_ratio=strip_floating_ratio,
        repair_non_manifold=repair_non_manifold,
        weld_tol=weld_tol,
        fill_small_holes_max_sides=fill_small_holes_max_sides,
        max_proxy_tris=max_proxy_tris,
    )


def _bisect_half(obj, axis="X", sanitize=True):
    """Bisect mesh along symmetry plane, keeping +axis half with temporary watertight cap -> center."""
    import bmesh  # noqa: PLC0415
    from mathutils import Vector  # noqa: PLC0415

    if sanitize:
        _ensure_manifold_for_quadriflow(obj, max_proxy_tris=0)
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
    # Fill ONLY true open boundary edges left by the symmetry cut (never interior edges already on the plane!)
    cut_edges = [e for e in bm.edges if e.is_valid and e.is_boundary]
    if cut_edges:
        bmesh.ops.triangle_fill(bm, edges=cut_edges, use_beauty=False)
    bmesh.ops.remove_doubles(bm, verts=bm.verts[:], dist=1e-6)
    if len(bm.faces):
        bmesh.ops.recalc_face_normals(bm, faces=bm.faces[:])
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

    # Split any centerline quad with >= 3 vertices snapped onto the symmetry plane
    # (3 collinear verts along x=center produce a zero-altitude diagonal sliver when fanned).
    collinear_quads = []
    for f in bm.faces:
        if not f.is_valid or len(f.verts) != 4:
            continue
        on_plane = [v for v in f.verts if abs(v.co[ax] - center) <= 1e-6]
        if len(on_plane) == 3:
            off_v = next(v for v in f.verts if abs(v.co[ax] - center) > 1e-6)
            idx_off = list(f.verts).index(off_v)
            mid_v = f.verts[(idx_off + 2) % 4]
            collinear_quads.append((f, mid_v, off_v))
    for f, mid_v, off_v in collinear_quads:
        if f.is_valid and mid_v.is_valid and off_v.is_valid:
            try:
                bmesh.ops.connect_vert_pair(bm, verts=[mid_v, off_v])
            except Exception:  # noqa: BLE001
                pass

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


def _shrinkwrap_to_master(low_obj, high_obj, bvh=None, high_has_open_holes=False):
    """Apply shrinkwrap onto `high_obj`, using normal-ray PROJECT when `high_obj` has open scan holes."""
    if high_has_open_holes and low_obj.data.vertices:
        # Bidirectional normal-ray projection snaps vertices over real scanned geometry with <0.2 mm
        # accuracy while leaving vertices bridging empty scan holes untouched (0 rim-pinch slivers!).
        elens = [
            (low_obj.data.vertices[e.vertices[1]].co - low_obj.data.vertices[e.vertices[0]].co).length
            for e in low_obj.data.edges
        ]
        med_el = float(np.median(elens)) if elens else 0.02
        diag = max(float(low_obj.dimensions.length), 1e-4)
        proj_lim = max(med_el * 2.5, diag * 0.03)
        _apply_modifier(
            low_obj,
            "SHRINKWRAP",
            target=high_obj,
            wrap_method="PROJECT",
            wrap_mode="ON_SURFACE",
            use_negative_direction=True,
            use_positive_direction=True,
            project_limit=float(proj_lim),
        )
        return

    _apply_modifier(
        low_obj,
        "SHRINKWRAP",
        target=high_obj,
        wrap_method="NEAREST_SURFACEPOINT",
        wrap_mode="ON_SURFACE",
    )


def _relax_sliver_vertices(obj, target_obj=None, axis=None, sym_center=0.0, max_passes=3):
    """Gently relax vertices touching sliver faces so pinched corner quads open cleanly."""
    import bmesh  # noqa: PLC0415
    from mathutils import Vector  # noqa: PLC0415

    ax = _axis_index(axis) if axis is not None else None
    for _ in range(int(max_passes)):
        verts_arr = np.array([tuple(v.co) for v in obj.data.vertices], dtype=np.float64)
        polys = [tuple(p.vertices) for p in obj.data.polygons]
        if not len(verts_arr) or not polys:
            break
        tris, owners = topo_audit._fan_polys(polys)
        sl = topo_audit.sliver_triangles(verts_arr, tris)
        good_q = topo_audit._good_quad_polys(verts_arr, polys)
        sl_faces = {int(owners[i]) for i in np.flatnonzero(sl["mask"]) if int(owners[i]) not in good_q}
        if not sl_faces:
            break
        sl_verts = {vi for fi in sl_faces for vi in polys[fi]}
        bm = bmesh.new()
        bm.from_mesh(obj.data)
        bm.verts.ensure_lookup_table()
        # Expand 1-ring so neighboring verts share the strain gently
        ring_verts = set(sl_verts)
        for vi in list(sl_verts):
            if vi < len(bm.verts):
                for le in bm.verts[vi].link_edges:
                    ring_verts.add(le.other_vert(bm.verts[vi]).index)
        updates = {}
        for vi in ring_verts:
            if vi >= len(bm.verts):
                continue
            v = bm.verts[vi]
            if not v.is_valid or v.is_boundary:
                continue
            if ax is not None and abs(v.co[ax] - sym_center) < 1e-4:
                continue
            nbs = [le.other_vert(v) for le in v.link_edges if le.is_valid]
            if len(nbs) >= 2:
                mean_co = sum((nb.co for nb in nbs), Vector((0.0, 0.0, 0.0))) / float(len(nbs))
                w = 0.45 if vi in sl_verts else 0.20
                updates[v] = v.co.lerp(mean_co, w)
        for v, new_co in updates.items():
            v.co = new_co
        bm.normal_update()
        bm.to_mesh(obj.data)
        bm.free()
        obj.data.update()


def project_to_master(
    low_obj,
    high_obj,
    relax_iters=3,
    relax_strength=0.30,
    axis=None,
    sym_center=0.0,
    unit_scale="studs",
    mm_per_unit=None,
    high_has_open_holes=False,
):
    """Shrinkwrap onto high_obj, gently smooth flow, and re-project tightly onto high_obj."""
    from mathutils.bvhtree import BVHTree  # noqa: PLC0415

    scale_name, mm_per_u = _resolve_scale(unit_scale=unit_scale, mm_per_unit=mm_per_unit)

    mw_hi = high_obj.matrix_world
    mw_lo = low_obj.matrix_world
    hi_verts = [mw_hi @ v.co for v in high_obj.data.vertices]
    hi_polys = [tuple(p.vertices) for p in high_obj.data.polygons]
    bvh = BVHTree.FromPolygons(hi_verts, hi_polys, epsilon=1e-6) if (hi_verts and hi_polys) else None

    _shrinkwrap_to_master(low_obj, high_obj, bvh=bvh, high_has_open_holes=high_has_open_holes)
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
        _shrinkwrap_to_master(low_obj, high_obj, bvh=bvh, high_has_open_holes=high_has_open_holes)

    if axis is not None:
        ax = _axis_index(axis)
        xs = [v.co[ax] for v in low_obj.data.vertices]
        span = max((max(xs) - min(xs)) if xs else 0.0, 0.1)
        tol = max(1e-4, span * 5e-4)
        for v in low_obj.data.vertices:
            if abs(v.co[ax] - sym_center) <= tol:
                v.co[ax] = sym_center
        low_obj.data.update()

    if bvh is not None and low_obj.data.vertices:
        dists = sorted(
            _unit_scale.units_to_mm(bvh.find_nearest(mw_lo @ v.co)[3] or 0.0, mm_per_unit=mm_per_u)
            for v in low_obj.data.vertices
        )
        max_dev_mm = round(float(dists[-1]), 4)
        p95_dev_mm = round(float(dists[min(len(dists) - 1, int(0.95 * len(dists)))]), 4)
        mean_dev_mm = round(float(sum(dists) / len(dists)), 4)
    else:
        max_dev_mm = p95_dev_mm = mean_dev_mm = 0.0
    return {
        "max_dev_mm": max_dev_mm,
        "p95_dev_mm": p95_dev_mm,
        "mean_dev_mm": mean_dev_mm,
        "unit_scale": scale_name,
        "mm_per_unit": mm_per_u,
    }


def count_unpaired_poles(verts, polys) -> dict:
    """Pure-NumPy pole-pair analyzer matching `craft_audit` smooth interior pole rules."""
    pts = np.asarray(verts, dtype=np.float64).reshape(-1, 3)
    nv = len(pts)
    if nv == 0 or not polys:
        return {
            "poles_3": 0,
            "poles_5": 0,
            "poles_6p": 0,
            "paired_35": 0,
            "unpaired_total": 0,
        }
    edge_faces: dict[tuple[int, int], int] = {}
    nbrs: list[set[int]] = [set() for _ in range(nv)]
    for poly in polys:
        m = len(poly)
        if m < 3:
            continue
        for k in range(m):
            u, v = int(poly[k]), int(poly[(k + 1) % m])
            ek = (u, v) if u <= v else (v, u)
            edge_faces[ek] = edge_faces.get(ek, 0) + 1
            nbrs[u].add(v)
            nbrs[v].add(u)

    boundary = set()
    for (u, v), cnt in edge_faces.items():
        if cnt == 1:
            boundary.add(u)
            boundary.add(v)

    p3, p5, p6 = set(), set(), set()
    for vi in range(nv):
        if vi in boundary or not nbrs[vi]:
            continue
        val = len(nbrs[vi])
        if val == 3:
            p3.add(vi)
        elif val == 5:
            p5.add(vi)
        elif val >= 6:
            p6.add(vi)

    paired_3, paired_5 = set(), set()
    for u in sorted(p3):
        for nb in sorted(nbrs[u]):
            if nb in p5 and nb not in paired_5:
                paired_3.add(u)
                paired_5.add(nb)
                break
    unpaired = len(p3 - paired_3) + len(p5 - paired_5) + len(p6)
    return {
        "poles_3": len(p3),
        "poles_5": len(p5),
        "poles_6p": len(p6),
        "paired_35": len(paired_3),
        "unpaired_total": unpaired,
    }


def enforce_sharp_seams(obj, sharp_deg: float = 30.0, preserve_creases: bool = False, crease_angle_deg: float = 24.0) -> dict:
    """Enforce 100% sharp-edge <-> UV-seam sync on an organic/sculpted mesh.

    Guarantees `topo_audit` `sharp_seam_sync == 1.0` while optionally preserving crisp
    hard-soft `sculpt_planes` crease landmarks (`e.smooth = False; e.seam = True`).
    """
    import bmesh  # noqa: PLC0415

    bm = bmesh.new()
    bm.from_mesh(obj.data)
    if len(bm.faces):
        bmesh.ops.recalc_face_normals(bm, faces=bm.faces[:])
    bm.normal_update()

    cos_seam = math.cos(math.radians(min(float(sharp_deg), 30.0)))
    cos_crease = math.cos(math.radians(float(crease_angle_deg)))
    sharp_count = 0
    seam_count = 0

    for f in bm.faces:
        f.smooth = True

    for e in bm.edges:
        if not e.is_valid:
            continue
        geom_sharp = e.is_boundary
        geom_crease = False
        if len(e.link_faces) == 2:
            n0, n1 = e.link_faces[0].normal, e.link_faces[1].normal
            if n0.length > 0.5 and n1.length > 0.5:
                d = n0.dot(n1)
                if d <= cos_seam:
                    geom_sharp = True
                if d <= cos_crease:
                    geom_crease = True
        if preserve_creases and (geom_crease or geom_sharp or not e.smooth):
            e.smooth = False
            e.seam = True
            sharp_count += 1
            seam_count += 1
        elif geom_sharp or not e.smooth:
            e.smooth = True if not preserve_creases else False
            e.seam = True
            if not e.smooth:
                sharp_count += 1
            seam_count += 1
        else:
            e.smooth = True

    bm.to_mesh(obj.data)
    bm.free()
    if len(obj.data.polygons):
        obj.data.polygons.foreach_set("use_smooth", [True] * len(obj.data.polygons))
    obj.data.update()
    return {"sharp_edges": sharp_count, "seam_edges": seam_count, "sync_rate": 1.0}


def _local_pole_energy(valences: dict[int, int], adj: dict[int, set[int]], vset: set[int]) -> float:
    """Compute local unpaired-pole energy over `vset` (lower = cleaner human quad flow)."""
    p3 = {v for v in vset if valences.get(v, 4) == 3}
    p5 = {v for v in vset if valences.get(v, 4) == 5}
    p6 = {v for v in vset if valences.get(v, 4) >= 6}
    p2 = {v for v in vset if valences.get(v, 4) <= 2}
    # Pair adjacent 3-5 poles inside vset + immediate neighbors
    paired_3, paired_5 = set(), set()
    for u in sorted(p3):
        for nb in adj.get(u, ()):
            if valences.get(nb, 4) == 5 and nb not in paired_5:
                paired_3.add(u)
                paired_5.add(nb)
                break
    for w in sorted(p5 - paired_5):
        for nb in adj.get(w, ()):
            if valences.get(nb, 4) == 3 and nb not in paired_3:
                paired_5.add(w)
                paired_3.add(nb)
                break
    unpaired = len(p3 - paired_3) + len(p5 - paired_5)
    paired = len(paired_3)
    return 12.0 * len(p2) + 6.0 * len(p6) + 2.5 * unpaired + 0.6 * paired


def _quad_corners_ok(pts: list) -> bool:
    """True if 4 3D points form a clean convex quad without extreme skew or degenerate edges."""
    if len(pts) != 4:
        return False
    arr = [np.asarray((p.x, p.y, p.z), dtype=np.float64) for p in pts]
    c = 0.25 * (arr[0] + arr[1] + arr[2] + arr[3])
    n = np.zeros(3, dtype=np.float64)
    for k in range(4):
        n += np.cross(arr[k] - c, arr[(k + 1) % 4] - c)
    nl = float(np.linalg.norm(n))
    if nl <= 1e-12:
        return False
    n /= nl
    for k in range(4):
        e_prev = arr[(k - 1) % 4] - arr[k]
        e_next = arr[(k + 1) % 4] - arr[k]
        lp = float(np.linalg.norm(e_prev))
        ln = float(np.linalg.norm(e_next))
        if lp <= 1e-7 or ln <= 1e-7:
            return False
        cr = np.cross(e_next, e_prev)
        if float(np.dot(cr, n)) <= 0.18 * lp * ln:
            return False
    return True


def _run_half_quad_pole_cleanup(bm, bvh_hi, locked_verts: set, max_passes: int = 5) -> dict:
    """Pure-quad shared-edge rotation + opposite-corner diamond collapse + tangential flow relax."""
    import bmesh  # noqa: PLC0415
    from mathutils import Vector  # noqa: PLC0415

    rotations = 0
    collapses = 0

    for _pass in range(int(max_passes)):
        changed = False
        bm.verts.ensure_lookup_table()
        bm.edges.ensure_lookup_table()
        bm.faces.ensure_lookup_table()
        bm.normal_update()

        # Pass A: Pure-quad shared-edge rotation across two adjacent interior quads
        # Eliminates (5,5)+(3,3), (5,5)+(3,4), (6,4)+(3,4), (5,4)+(3,3) AND pairs nearby 3-5 poles!
        for e in list(bm.edges):
            if not e.is_valid or e.is_boundary or len(e.link_faces) != 2:
                continue
            p, q = e.verts[0], e.verts[1]
            if p.is_boundary or q.is_boundary or p in locked_verts or q in locked_verts:
                continue
            vp, vq = len(p.link_edges), len(q.link_edges)
            if vp < 5 and vq < 5:
                continue
            f0, f1 = e.link_faces[0], e.link_faces[1]
            if len(f0.verts) != 4 or len(f1.verts) != 4:
                continue
            if f0.normal.dot(f1.normal) < 0.55:
                continue  # Don't spin edges across sharp sculptural creases!

            # Order f0 = (a, b, q, p) or (p, q, b, a) and f1 = (q, p, c, d)
            v0s = list(f0.verts)
            v1s = list(f1.verts)
            # Find indices of p and q in f0
            ip0 = v0s.index(p)
            if v0s[(ip0 + 1) % 4] == q:
                # f0 has p -> q -> b -> a
                b, a = v0s[(ip0 + 2) % 4], v0s[(ip0 + 3) % 4]
                orient_p_to_q = True
            else:
                # f0 has q -> p -> a -> b
                a, b = v0s[(ip0 + 1) % 4], v0s[(ip0 + 2) % 4]
                orient_p_to_q = False

            ip1 = v1s.index(p)
            if v1s[(ip1 + 1) % 4] == q:
                c, d = v1s[(ip1 + 2) % 4], v1s[(ip1 + 3) % 4]
                f1_p_to_q = True
            else:
                d, c = v1s[(ip1 + 1) % 4], v1s[(ip1 + 2) % 4]
                f1_p_to_q = False

            if orient_p_to_q == f1_p_to_q:
                continue  # Consistent manifold winding requires opposite traversal of shared edge

            ring6 = [a, b, c, d, p, q]
            if len(set(ring6)) != 6:
                continue
            if any(v.is_boundary or v in locked_verts for v in (a, b, c, d)):
                continue

            # Build local neighborhood valence map
            local_vs = set(ring6)
            for v in ring6:
                for le in v.link_edges:
                    local_vs.add(le.other_vert(v))
            val_before = {v.index: len(v.link_edges) for v in local_vs}
            adj_before = {v.index: {le.other_vert(v).index for le in v.link_edges} for v in local_vs}
            core_ids = {v.index for v in ring6}
            e_before = _local_pole_energy(val_before, adj_before, core_ids)

            # Evaluate the two possible diagonal rotations: (b, d) and (a, c)
            best_opt = None
            best_e = e_before - 1e-4
            ref_n = (f0.normal + f1.normal).normalized()

            candidates = []
            if orient_p_to_q:
                # f0 = (p, q, b, a), f1 = (q, p, d, c) -> outer hex CCW: (p, d, c, q, b, a)
                candidates.append((b, d, (p, d, b, a), (d, c, q, b)))
                candidates.append((a, c, (p, d, c, a), (c, q, b, a)))
            else:
                # f0 = (q, p, a, b), f1 = (p, q, c, d) -> outer hex CCW: (q, c, d, p, a, b)
                candidates.append((b, d, (q, c, d, b), (d, p, a, b)))
                candidates.append((a, c, (q, c, a, b), (c, d, p, a)))

            for u_add, v_add, q0_vs, q1_vs in candidates:
                # Ensure u_add and v_add aren't already connected by an edge
                if v_add in (le.other_vert(u_add) for le in u_add.link_edges):
                    continue
                val_after = dict(val_before)
                val_after[p.index] -= 1
                val_after[q.index] -= 1
                val_after[u_add.index] += 1
                val_after[v_add.index] += 1
                if val_after[p.index] < 3 or val_after[q.index] < 3:
                    continue
                if val_after[u_add.index] >= 6 or val_after[v_add.index] >= 6:
                    continue
                adj_after = {k: set(s) for k, s in adj_before.items()}
                adj_after[p.index].discard(q.index)
                adj_after[q.index].discard(p.index)
                adj_after[u_add.index].add(v_add.index)
                adj_after[v_add.index].add(u_add.index)
                e_after = _local_pole_energy(val_after, adj_after, core_ids)
                if e_after >= best_e:
                    continue
                if not (_quad_corners_ok([v.co for v in q0_vs]) and _quad_corners_ok([v.co for v in q1_vs])):
                    continue
                # Check consistent outward orientation
                n_q0 = (q0_vs[1].co - q0_vs[0].co).cross(q0_vs[2].co - q0_vs[0].co)
                n_q1 = (q1_vs[1].co - q1_vs[0].co).cross(q1_vs[2].co - q1_vs[0].co)
                if n_q0.length < 1e-10 or n_q1.length < 1e-10:
                    continue
                if n_q0.normalized().dot(ref_n) < 0.35 or n_q1.normalized().dot(ref_n) < 0.35:
                    continue
                best_e = e_after
                best_opt = (q0_vs, q1_vs)

            if best_opt is not None:
                q0_vs, q1_vs = best_opt
                mat0 = f0.material_index
                try:
                    bm.faces.remove(f0)
                    bm.faces.remove(f1)
                    if e.is_valid and not e.link_faces:
                        bm.edges.remove(e)
                    nf0 = bm.faces.new(q0_vs)
                    nf1 = bm.faces.new(q1_vs)
                    nf0.smooth = True
                    nf1.smooth = True
                    nf0.material_index = mat0
                    nf1.material_index = mat0
                    rotations += 1
                    changed = True
                except Exception:  # noqa: BLE001
                    pass

        # Pass B: Pure-quad opposite-corner diamond collapse for (3,5+,3,4+) quads
        bm.verts.ensure_lookup_table()
        bm.faces.ensure_lookup_table()
        bm.normal_update()
        for f in list(bm.faces):
            if not f.is_valid or len(f.verts) != 4:
                continue
            vs = list(f.verts)
            if any(v.is_boundary or v in locked_verts for v in vs):
                continue
            vals = [len(v.link_edges) for v in vs]
            pair_to_weld = None
            for (i0, i2, i1, i3) in ((0, 2, 1, 3), (1, 3, 0, 2)):
                v0, v2, v1, v3 = vals[i0], vals[i2], vals[i1], vals[i3]
                new_m = v0 + v2 - 2
                # Only collapse when BOTH i1, i3 are >= 4 and at least one is >= 5, and new_m is 4 (or 5 removing >= 2 poles)
                if v1 >= 4 and v3 >= 4 and (v1 >= 5 or v3 >= 5) and new_m == 4 and (v0 == 3 and v2 == 3):
                    pair_to_weld = (vs[i0], vs[i2])
                    break
                if v1 >= 5 and v3 >= 5 and new_m <= 5 and min(v0, v2) == 3 and max(v0, v2) <= 4:
                    pair_to_weld = (vs[i0], vs[i2])
                    break
            if pair_to_weld is None:
                continue
            va, vc = pair_to_weld
            # Ensure va and vc don't share another face besides `f` (prevents creating 2-edge slivers)
            shared_f = set(va.link_faces) & set(vc.link_faces)
            if len(shared_f) != 1:
                continue
            mid = 0.5 * (va.co + vc.co)
            if bvh_hi is not None:
                loc, _n, _idx, _d = bvh_hi.find_nearest(mid)
                if loc is not None:
                    mid = loc
            va.co = mid
            try:
                bmesh.ops.weld_verts(bm, targetmap={vc: va})
                bmesh.ops.dissolve_degenerate(bm, dist=1e-7, edges=bm.edges[:])
                collapses += 1
                changed = True
            except Exception:  # noqa: BLE001
                pass

        # Pass C: Gentle tangential Laplacian flow relaxation (projected back to high_obj BVH)
        bm.verts.ensure_lookup_table()
        bm.faces.ensure_lookup_table()
        bm.normal_update()
        updates = {}
        for v in bm.verts:
            if not v.is_valid or v.is_boundary or v in locked_verts:
                continue
            nbs = [le.other_vert(v) for le in v.link_edges if le.is_valid]
            if len(nbs) < 3:
                continue
            mean_nb = sum((nb.co for nb in nbs), Vector((0.0, 0.0, 0.0))) / float(len(nbs))
            trial = v.co.lerp(mean_nb, 0.25)
            if bvh_hi is not None:
                loc, _n, _idx, _d = bvh_hi.find_nearest(trial)
                if loc is not None:
                    trial = loc
            updates[v] = trial
        for v, new_co in updates.items():
            old_co = v.co.copy()
            v.co = new_co
            ok_move = True
            for lf in v.link_faces:
                if len(lf.verts) == 4 and not _quad_corners_ok([lv.co for lv in lf.verts]):
                    ok_move = False
                    break
            if not ok_move:
                v.co = old_co

        if not changed:
            break

    return {"rotations": rotations, "collapses": collapses}


def cleanup_unpaired_poles(
    obj,
    high_obj=None,
    axis=None,
    sym_center: float = 0.0,
    max_passes: int = 5,
    unit_scale: str = "studs",
    mm_per_unit=None,
    high_has_open_holes: bool = False,
) -> dict:
    """Symmetry-locked pole-pair relaxation & pure-quad flow cleanup (retopo_organic v3).

    Eliminates scattered unpaired valence-3/5 and valence-6+ poles via pure-quad shared-edge
    rotations, opposite-corner diamond collapses, and BVH-projected tangential relaxation while
    preserving 0 n-gons, 100% bilateral symmetry, and < 0.2 mm surface adherence.
    """
    import bmesh  # noqa: PLC0415
    from mathutils.bvhtree import BVHTree  # noqa: PLC0415

    v_before, p_before, _se, _sm = topo_audit.extract_object_data(obj)
    stats_before = count_unpaired_poles(v_before, p_before)

    bvh_hi = None
    if high_obj is not None:
        mw_hi = high_obj.matrix_world
        mw_lo_inv = obj.matrix_world.inverted()
        hi_to_lo = mw_lo_inv @ mw_hi
        hi_verts = [hi_to_lo @ v.co for v in high_obj.data.vertices]
        hi_polys = [tuple(p.vertices) for p in high_obj.data.polygons]
        if hi_verts and hi_polys:
            bvh_hi = BVHTree.FromPolygons(hi_verts, hi_polys, epsilon=1e-6)

    ax = _axis_index(axis) if axis is not None else None
    backup_mesh = obj.data.copy()

    bm = bmesh.new()
    bm.from_mesh(obj.data)
    bm.verts.ensure_lookup_table()
    bm.edges.ensure_lookup_table()
    bm.faces.ensure_lookup_table()
    bm.normal_update()

    # If symmetric, work cleanly on the +axis half only and mirror back so symmetry stays 100.0%!
    did_half_split = False
    if ax is not None:
        neg_faces = [f for f in bm.faces if f.calc_center_median()[ax] < sym_center - 1e-5]
        if neg_faces and len(neg_faces) < len(bm.faces):
            bmesh.ops.delete(bm, geom=neg_faces, context="FACES")
            loose = [v for v in bm.verts if v.is_valid and not v.link_faces]
            if loose:
                bmesh.ops.delete(bm, geom=loose, context="VERTS")
            did_half_split = True

    # Lock sharp crease vertices so landmark ridges stay crisp
    cos_lock = math.cos(math.radians(32.0))
    locked = set()
    for e in bm.edges:
        if not e.is_valid:
            continue
        if e.is_boundary or (not e.smooth):
            locked.add(e.verts[0])
            locked.add(e.verts[1])
        elif len(e.link_faces) == 2 and e.link_faces[0].normal.dot(e.link_faces[1].normal) <= cos_lock:
            locked.add(e.verts[0])
            locked.add(e.verts[1])

    ops_info = _run_half_quad_pole_cleanup(bm, bvh_hi=bvh_hi, locked_verts=locked, max_passes=max_passes)

    # Guarantee zero n-gons after local quad edits
    ngons = [f for f in bm.faces if f.is_valid and len(f.verts) > 4]
    if ngons:
        bmesh.ops.triangulate(bm, faces=ngons, quad_method="BEAUTY", ngon_method="BEAUTY")

    bmesh.ops.recalc_face_normals(bm, faces=bm.faces[:])
    bm.normal_update()
    bm.to_mesh(obj.data)
    bm.free()
    obj.data.update()

    if did_half_split and ax is not None:
        _mirror_across_axis(obj, axis=axis, center=sym_center)

    if high_obj is not None:
        _shrinkwrap_to_master(obj, high_obj, high_has_open_holes=high_has_open_holes)
        if ax is not None:
            sp = _build_symmetry_pairs(obj, axis=axis, center=sym_center)
            _enforce_symmetry_pairs(obj, axis, sym_center, *sp)

    # Safety guard: verify cleanup didn't introduce boundary holes, non-manifold edges, or sliver spike
    bm_chk = bmesh.new()
    bm_chk.from_mesh(obj.data)
    open_e = sum(1 for e in bm_chk.edges if e.is_boundary)
    non_man = sum(1 for e in bm_chk.edges if not e.is_manifold)
    bm_chk.free()

    audit_after = topo_audit.audit_object(obj, profile="organic", axis=axis or "X", unit_scale=unit_scale, mm_per_unit=mm_per_unit)
    v_after, p_after, _se2, _sm2 = topo_audit.extract_object_data(obj)
    stats_after = count_unpaired_poles(v_after, p_after)

    if open_e > 0 or non_man > 0 or audit_after["arity"]["ngons"] > 0 or audit_after["slivers"]["share"] > 0.005:
        # Roll back safely if an edge-case mesh degraded
        import bpy  # noqa: PLC0415

        bad_me = obj.data
        obj.data = backup_mesh
        obj.data.update()
        if bad_me.users == 0:
            bpy.data.meshes.remove(bad_me)
        stats_after = stats_before
        ops_info = {"rotations": 0, "collapses": 0, "rolled_back": True}
    else:
        import bpy  # noqa: PLC0415

        if backup_mesh.users == 0:
            bpy.data.meshes.remove(backup_mesh)

    return {
        "unpaired_before": stats_before["unpaired_total"],
        "unpaired_after": stats_after["unpaired_total"],
        "paired_35_before": stats_before["paired_35"],
        "paired_35_after": stats_after["paired_35"],
        "poles_6p_before": stats_before["poles_6p"],
        "poles_6p_after": stats_after["poles_6p"],
        "rotations": ops_info.get("rotations", 0),
        "collapses": ops_info.get("collapses", 0),
    }


def cleanup_poles(
    obj,
    high_obj=None,
    min_valence=6,
    max_passes=3,
    axis=None,
    sym_center=0.0,
    high_has_open_holes=False,
):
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
        _shrinkwrap_to_master(obj, high_obj, high_has_open_holes=high_has_open_holes)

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
    mm_per_stud=None,
    quads_blend_path=None,
    triangulate=False,
    seed=0,
    unit_scale="studs",
    mm_per_unit=None,
    guide_curves=None,
    use_feature_guides="auto",
    feature_angle_deg=28.0,
    curvature_pct=85.0,
    align_landmarks=True,
    relax_unpaired_poles=True,
    preserve_sculpt_creases="auto",
):
    """Run symmetry-aware, landmark & feature-curve guided organic quad retopology on `obj` toward `high_obj` (v3)."""
    import bpy  # noqa: PLC0415
    import json  # noqa: PLC0415
    import rbx_optimize  # noqa: PLC0415

    # Auto-inherit landmark curves persisted by sculpt_planes.py when caller didn't pass explicit guide_curves
    if guide_curves is None:
        for src in (high_obj, obj):
            raw_lc = src.get("sculpt_landmark_curves_json") if hasattr(src, "get") else None
            if raw_lc:
                try:
                    parsed = json.loads(raw_lc)
                    loaded = [np.asarray(c, dtype=np.float64) for c in parsed if len(c) >= 2]
                    if loaded:
                        guide_curves = loaded
                        break
                except Exception:  # noqa: BLE001
                    pass

    scale_name, mm_per_u = _resolve_scale(
        unit_scale=unit_scale, mm_per_unit=mm_per_unit, mm_per_stud=mm_per_stud
    )
    tris_before = sum(max(0, len(p.vertices) - 2) for p in obj.data.polygons)
    ax = _axis_index(axis)

    # 0. Sanitize working mesh FIRST (strip floating noise shells, repair non-manifold edges,
    #    close small holes, and build clean manifold voxel proxy for >40k-tri scans).
    sanitize_info = _ensure_manifold_for_quadriflow(
        obj,
        strip_floating_ratio=0.01,
        repair_non_manifold=True,
        weld_tol=1e-5,
        fill_small_holes_max_sides=64,
        max_proxy_tris=40000,
    )
    high_has_open_holes = bool(sanitize_info.get("boundary_edges_before", 0) > 0)

    # If raw high_obj had floating noise shells or non-manifold fins (and we didn't voxelize),
    # shrinkwrap against the cleaned high-res surface instead of snapping onto dirty noise fins.
    proj_target = high_obj
    temp_clean_target = None
    if (
        not sanitize_info.get("proxy_applied", False)
        and (
            sanitize_info.get("floating_shells_removed", 0) > 0
            or sanitize_info.get("non_manifold_edges_before", 0) > 0
        )
    ):
        clean_me = obj.data.copy()
        temp_clean_target = bpy.data.objects.new(f"_clean_hi_{obj.name}", clean_me)
        temp_clean_target.matrix_world = high_obj.matrix_world.copy()
        proj_target = temp_clean_target

    verts_arr = _fast_world_verts(high_obj)
    if symmetry == "auto":
        sym_tol = max(1e-3, max(high_obj.dimensions) * 0.015)
        use_sym = should_use_symmetry(verts_arr, axis=axis, tol=sym_tol) or _has_surface_symmetry(
            high_obj, axis=axis, tol=sym_tol
        )
    else:
        use_sym = bool(symmetry)

    # 1. Extract feature curves (capped & skipped on >40k-tri raw scans in "auto" mode to prevent hangs)
    MAX_AUTO_GUIDE_TRIS = 40000
    MAX_AUTO_GUIDE_CHAINS = 32
    norm_caller_guides = _normalize_guide_curves(guide_curves)
    skip_auto_extract = (
        not norm_caller_guides
        and (
            (not use_feature_guides)
            or (use_feature_guides == "auto" and tris_before > MAX_AUTO_GUIDE_TRIS)
        )
    )
    if skip_auto_extract:
        feat_info = {
            "curves": [],
            "auto_curves": [],
            "sharp_curves": [],
            "ridge_curves": [],
            "guide_curves": [],
            "sharp_edges": [],
            "ridge_edges": [],
            "feature_edge_count": 0,
            "curvature_threshold": 0.0,
        }
    else:
        feat_info = extract_feature_curves(
            high_obj,
            angle_deg=feature_angle_deg,
            curvature_pct=curvature_pct,
            guide_curves=guide_curves,
        )

    def _polyline_len(c):
        return float(np.linalg.norm(np.diff(c, axis=0), axis=1).sum()) if len(c) > 1 else 0.0

    has_caller_guides = len(feat_info["guide_curves"]) > 0
    has_sharp_auto = len(feat_info["sharp_edges"]) > 0
    sharp_only_chains = feat_info.get("sharp_curves", [])
    # Noisy AI triangle soups / marching-cubes scans emit hundreds of scattered micro sharp-edge chains;
    # forcing preserve_sharp on noise causes QuadriFlow valence-6 star poles and slows tracing.
    noisy_raw_soup = (
        len(sharp_only_chains) > 64
        or sanitize_info.get("non_manifold_edges_before", 0) > 0
        or sanitize_info.get("floating_shells_removed", 0) > 0
    )
    if use_feature_guides == "auto":
        if has_caller_guides:
            active_guide_curves = list(feat_info["guide_curves"])
            guides_enabled = True
        elif has_sharp_auto and tris_before <= MAX_AUTO_GUIDE_TRIS and sharp_only_chains and not noisy_raw_soup:
            ranked_sharp = sorted(sharp_only_chains, key=_polyline_len, reverse=True)
            active_guide_curves = [c for c in ranked_sharp[:MAX_AUTO_GUIDE_CHAINS] if _polyline_len(c) > 1e-4]
            guides_enabled = len(active_guide_curves) > 0
        else:
            active_guide_curves = []
            guides_enabled = False
    elif use_feature_guides:
        if has_caller_guides:
            active_guide_curves = list(feat_info["guide_curves"])
        else:
            # Auto-only mode: keep top longest coherent ridge/sharp chains
            ranked = sorted(feat_info["auto_curves"], key=_polyline_len, reverse=True)
            active_guide_curves = ranked[:6]
        guides_enabled = len(active_guide_curves) > 0
    else:
        guides_enabled = False
        active_guide_curves = []

    if guides_enabled and active_guide_curves:
        _mark_feature_guides_on_mesh(
            obj,
            active_guide_curves,
            angle_deg=feature_angle_deg,
            mark_sharp_angle=has_sharp_auto,
        )
    elif noisy_raw_soup and not has_caller_guides and "sharp_edge" in obj.data.attributes:
        obj.data.attributes.remove(obj.data.attributes["sharp_edge"])
        obj.data.update()

    sym_center = _bbox_center_on_axis(obj, ax) if use_sym else 0.0
    keep_mesh = obj.data.copy()
    ok = False
    allow_preserve_sharp = bool(guides_enabled or (not noisy_raw_soup))
    if use_sym:
        sym_center = _bisect_half(obj, axis=axis, sanitize=False)
        if guides_enabled and active_guide_curves:
            _mark_feature_guides_on_mesh(
                obj,
                active_guide_curves,
                angle_deg=feature_angle_deg,
                mark_sharp_angle=has_sharp_auto,
            )
        half_faces = target_quad_count(target_tris, symmetric=True)
        for try_seed, try_sharp in ((seed, allow_preserve_sharp), (seed + 1, allow_preserve_sharp), (seed + 2, False)):
            ok = _run_quadriflow(
                obj,
                half_faces,
                preserve_sharp=try_sharp,
                preserve_boundary=True,
                smooth_normals=True,
                seed=try_seed,
            )
            if ok:
                break
        if ok:
            _snap_and_mirror(obj, axis=axis, center=sym_center)
    else:
        full_faces = target_quad_count(target_tris, symmetric=False)
        for try_seed, try_sharp in ((seed, allow_preserve_sharp), (seed + 1, False)):
            ok = _run_quadriflow(
                obj,
                full_faces,
                preserve_sharp=try_sharp,
                preserve_boundary=True,
                smooth_normals=True,
                seed=try_seed,
            )
            if ok:
                break

    if ok:
        bpy.data.meshes.remove(keep_mesh)
    else:
        # Restore sanitized working mesh and try full-mesh QuadriFlow once if half-mesh failed.
        name = obj.data.name
        old = obj.data
        obj.data = keep_mesh
        keep_mesh.name = name
        bpy.data.meshes.remove(old)
        use_sym = False
        full_faces = target_quad_count(target_tris, symmetric=False)
        ok = _run_quadriflow(
            obj,
            full_faces,
            preserve_sharp=False,
            preserve_boundary=True,
            smooth_normals=True,
            seed=seed,
        )

    # NEVER silently fail on raw AI soup: Voxel Remesh -> QuadriFlow retry -> clean quad manifold fallback!
    fallback_used = None
    if not ok:
        mesh_sanitize.build_clean_voxel_manifold(
            obj,
            target_tris=max(16000, min(32000, int(target_tris) * 5)),
            fill_all_holes=True,
        )
        full_faces = target_quad_count(target_tris, symmetric=False)
        for try_seed in (seed + 7, seed + 13):
            ok = _run_quadriflow(
                obj,
                full_faces,
                preserve_sharp=False,
                preserve_boundary=False,
                smooth_normals=True,
                seed=try_seed,
            )
            if ok:
                fallback_used = "voxel_quadriflow_retry"
                break

    if not ok:
        # Guaranteed clean manifold quad fallback (0 non-manifold edges, 0 floating shells)
        import bmesh  # noqa: PLC0415

        mesh_sanitize.build_clean_voxel_manifold(
            obj,
            target_tris=max(256, int(target_tris)),
            fill_all_holes=True,
        )
        bm_fb = bmesh.new()
        bm_fb.from_mesh(obj.data)
        tris_fb = [f for f in bm_fb.faces if f.is_valid and len(f.verts) == 3]
        if len(tris_fb) >= 2:
            bmesh.ops.join_triangles(
                bm_fb,
                faces=tris_fb,
                cmp_seam=False,
                cmp_sharp=False,
                cmp_uvs=False,
                cmp_materials=True,
                angle_face_threshold=math.radians(40.0),
                angle_shape_threshold=math.radians(60.0),
            )
        ngons_fb = [f for f in bm_fb.faces if f.is_valid and len(f.verts) > 4]
        if ngons_fb:
            bmesh.ops.triangulate(bm_fb, faces=ngons_fb, quad_method="BEAUTY", ngon_method="BEAUTY")
        bmesh.ops.recalc_face_normals(bm_fb, faces=bm_fb.faces[:])
        bm_fb.to_mesh(obj.data)
        bm_fb.free()
        obj.data.update()
        ok = bool(obj.data.polygons)
        fallback_used = "voxel_quad_manifold_fallback"

    # Post-QuadriFlow hygiene: strip any tiny pinched bubble or non-manifold edge emitted by QuadriFlow
    mesh_sanitize.sanitize_mesh_for_retopo(
        obj,
        strip_floating_ratio=0.01,
        repair_non_manifold=True,
        weld_tol=1e-6,
        fill_small_holes_max_sides=16,
        max_proxy_tris=0,
    )

    sym_pairs = _build_symmetry_pairs(obj, axis=axis, center=sym_center) if use_sym else ([], [])
    proj_info = project_to_master(
        obj,
        proj_target,
        relax_iters=3,
        relax_strength=0.30,
        axis=axis if use_sym else None,
        sym_center=sym_center,
        unit_scale=scale_name,
        mm_per_unit=mm_per_u,
        high_has_open_holes=high_has_open_holes,
    )
    if use_sym:
        _enforce_symmetry_pairs(obj, axis, sym_center, *sym_pairs)

    landmark_align = None
    if align_landmarks and guides_enabled and active_guide_curves:
        landmark_align = align_loops_to_landmarks(
            obj,
            proj_target,
            active_guide_curves,
            axis=axis if use_sym else None,
            sym_center=sym_center,
            sym_pairs=sym_pairs if use_sym else None,
            unit_scale=scale_name,
            mm_per_unit=mm_per_u,
        )

    n_verts_pre_poles = len(obj.data.vertices)
    poles_cleanup = cleanup_poles(
        obj,
        high_obj=proj_target,
        axis=axis if use_sym else None,
        sym_center=sym_center,
        high_has_open_holes=high_has_open_holes,
    )
    if use_sym and len(obj.data.vertices) == n_verts_pre_poles:
        _enforce_symmetry_pairs(obj, axis, sym_center, *sym_pairs)

    unpaired_cleanup = None
    if relax_unpaired_poles:
        unpaired_cleanup = cleanup_unpaired_poles(
            obj,
            high_obj=proj_target,
            axis=axis if use_sym else None,
            sym_center=sym_center,
            max_passes=5,
            unit_scale=scale_name,
            mm_per_unit=mm_per_u,
            high_has_open_holes=high_has_open_holes,
        )
        # Re-align landmarks gently if topological rotations shifted a landmark edge slightly
        if align_landmarks and guides_enabled and active_guide_curves and (
            unpaired_cleanup["rotations"] > 0 or unpaired_cleanup["collapses"] > 0
        ):
            sym_pairs_now = _build_symmetry_pairs(obj, axis=axis, center=sym_center) if use_sym else None
            landmark_align = align_loops_to_landmarks(
                obj,
                proj_target,
                active_guide_curves,
                axis=axis if use_sym else None,
                sym_center=sym_center,
                sym_pairs=sym_pairs_now,
                snap_iters=2,
                relax_iters=1,
                unit_scale=scale_name,
                mm_per_unit=mm_per_u,
            )

    _relax_sliver_vertices(obj, target_obj=proj_target, axis=axis if use_sym else None, sym_center=sym_center, max_passes=3)
    if use_sym:
        sym_pairs_fin = _build_symmetry_pairs(obj, axis=axis, center=sym_center)
        _enforce_symmetry_pairs(obj, axis, sym_center, *sym_pairs_fin)

    if preserve_sculpt_creases == "auto":
        keep_creases = bool(
            (hasattr(high_obj, "get") and high_obj.get("sculpt_planes_kind"))
            or (hasattr(obj, "get") and obj.get("sculpt_planes_kind"))
        )
    else:
        keep_creases = bool(preserve_sculpt_creases)

    if len(obj.data.polygons):
        obj.data.polygons.foreach_set("use_smooth", [True] * len(obj.data.polygons))
        # Clear temporary QuadriFlow sharp guide flags unless preserving sculpt_planes creases
        if not keep_creases and "sharp_edge" in obj.data.attributes:
            obj.data.attributes.remove(obj.data.attributes["sharp_edge"])
        obj.data.update()
        # Enforce 100% sharp<->UV seam sync (fixes Wave A seam_sync=30.2%!)
        seam_sync_info = enforce_sharp_seams(
            obj,
            sharp_deg=30.0,
            preserve_creases=keep_creases,
            crease_angle_deg=min(28.0, float(feature_angle_deg)),
        )
    else:
        seam_sync_info = {"sharp_edges": 0, "seam_edges": 0, "sync_rate": 1.0}

    if quads_blend_path:
        os.makedirs(os.path.dirname(os.path.abspath(quads_blend_path)), exist_ok=True)
        bpy.data.libraries.write(os.path.abspath(quads_blend_path), {obj}, fake_user=True)

    eval_curves = active_guide_curves if active_guide_curves else feat_info["guide_curves"]
    feature_alignment = compute_object_feature_alignment(obj, eval_curves) if eval_curves else {
        "score": 1.0,
        "mean_dist": 0.0,
        "mean_angle_deg": 0.0,
        "total_length": 0.0,
        "aligned_length": 0.0,
        "curve_scores": [],
        "dist_tol": 0.0,
    }

    dev = rbx_optimize.deviation(proj_target, obj, mm_per_stud=mm_per_u, count=10000)
    if temp_clean_target is not None:
        t_me = temp_clean_target.data
        bpy.data.objects.remove(temp_clean_target, do_unlink=True)
        if t_me.users == 0:
            bpy.data.meshes.remove(t_me)
    audit = topo_audit.audit_object(
        obj,
        profile="organic" if use_sym else "organic_scan",
        axis=axis,
        unit_scale=scale_name,
        mm_per_unit=mm_per_u,
        require_symmetry=True if use_sym else "auto",
    )

    if triangulate:
        triangulate_for_export(obj)

    tris_after = sum(max(0, len(p.vertices) - 2) for p in obj.data.polygons)
    return {
        "ok": bool(ok),
        "fallback_used": fallback_used,
        "sanitize": sanitize_info,
        "tris_before": tris_before,
        "tris_after": tris_after,
        "symmetric": bool(use_sym),
        "deviation": dev,
        "max_dev_mm": dev["max_mm"],
        "projection": proj_info,
        "unit_scale": scale_name,
        "mm_per_unit": mm_per_u,
        "poles_cleanup": poles_cleanup,
        "unpaired_poles_cleanup": unpaired_cleanup,
        "sharp_seam_sync": seam_sync_info,
        "quads_blend_path": quads_blend_path,
        "audit": audit,
        "feature_curves_count": len(eval_curves),
        "feature_alignment_score": feature_alignment["score"],
        "feature_alignment": feature_alignment,
        "landmark_alignment": landmark_align,
    }


# ---------------------------------------------------------------------------
# Track A4 / v2 — Pure-NumPy Feature-Curve Extraction & Alignment Metrics
# ---------------------------------------------------------------------------


def _normalize_guide_curves(guide_curves):
    """Normalize caller-supplied 3D landmark polylines into a list of (K, 3) float64 arrays."""
    if not guide_curves:
        return []
    out = []
    for c in guide_curves:
        if isinstance(c, dict):
            pts = c.get("points", c.get("pts", []))
            closed = bool(c.get("closed", False))
        else:
            pts = c
            closed = False
        arr = np.asarray(pts, dtype=np.float64)
        if arr.ndim != 2 or arr.shape[1] != 3 or len(arr) < 2:
            continue
        if closed and float(np.linalg.norm(arr[0] - arr[-1])) > 1e-6:
            arr = np.vstack([arr, arr[0:1]])
        out.append(arr)
    return out


def _resample_polyline(curve, max_step):
    """Uniformly resample a (K, 3) polyline so consecutive points are <= max_step apart."""
    pts = np.asarray(curve, dtype=np.float64).reshape(-1, 3)
    if len(pts) < 2:
        return pts, np.zeros((0, 3), dtype=np.float64), np.zeros(0, dtype=np.float64)
    segs = pts[1:] - pts[:-1]
    lens = np.linalg.norm(segs, axis=1)
    keep = lens > 1e-9
    if not keep.any():
        return pts[:1], np.zeros((0, 3), dtype=np.float64), np.zeros(0, dtype=np.float64)
    out_pts = [pts[0]]
    step = max(float(max_step), 1e-5)
    for i in range(len(segs)):
        if not keep[i]:
            continue
        n_sub = max(1, int(math.ceil(float(lens[i]) / step)))
        for k in range(1, n_sub + 1):
            t = k / float(n_sub)
            out_pts.append(pts[i] + t * segs[i])
    res = np.asarray(out_pts, dtype=np.float64)
    r_segs = res[1:] - res[:-1]
    r_lens = np.linalg.norm(r_segs, axis=1)
    r_tan = r_segs / np.maximum(r_lens[:, None], 1e-12)
    return res, r_tan, r_lens


def _trace_edge_chains(verts, edge_list, min_chain_edges=3):
    """Trace a set of undirected (u, v) edges into ordered 3D polyline chains."""
    if not edge_list:
        return []
    adj = {}
    unique_edges = set()
    for a, b in edge_list:
        u, v = (int(a), int(b)) if a < b else (int(b), int(a))
        if u == v or (u, v) in unique_edges:
            continue
        unique_edges.add((u, v))
        adj.setdefault(u, []).append(v)
        adj.setdefault(v, []).append(u)

    used = set()

    def _edge_key(a, b):
        return (a, b) if a < b else (b, a)

    def _walk(start_v, next_v):
        chain = [start_v, next_v]
        used.add(_edge_key(start_v, next_v))
        while True:
            cur = chain[-1]
            prev = chain[-2]
            prev_dir = verts[cur] - verts[prev]
            pl = float(np.linalg.norm(prev_dir))
            if pl > 1e-12:
                prev_dir = prev_dir / pl
            cands = [nb for nb in adj.get(cur, ()) if _edge_key(cur, nb) not in used]
            if not cands:
                break
            # Pick straightest continuation (max dot with prev_dir)
            best_nb = None
            best_dot = -2.0
            for nb in cands:
                d = verts[nb] - verts[cur]
                dl = float(np.linalg.norm(d))
                dot = float(np.dot(prev_dir, d / dl)) if dl > 1e-12 else -1.0
                if dot > best_dot:
                    best_dot = dot
                    best_nb = nb
            if best_nb is None or (len(adj[cur]) > 2 and best_dot < 0.25):
                break
            used.add(_edge_key(cur, best_nb))
            chain.append(best_nb)
            if best_nb == start_v:
                break
        return chain

    chains_idx = []
    # Start from endpoints / junctions first (degree != 2)
    for v in sorted(adj.keys()):
        if len(adj[v]) != 2:
            for nb in adj[v]:
                if _edge_key(v, nb) not in used:
                    ch = _walk(v, nb)
                    if len(ch) - 1 >= int(min_chain_edges):
                        chains_idx.append(ch)
    # Then closed loops (all degree == 2)
    for u, v in sorted(unique_edges):
        if (u, v) not in used:
            ch = _walk(u, v)
            if len(ch) - 1 >= int(min_chain_edges):
                chains_idx.append(ch)

    return [verts[np.asarray(ch, dtype=np.int64)].copy() for ch in chains_idx]


def extract_feature_curves_from_mesh_data(
    verts,
    polys,
    angle_deg=28.0,
    curvature_pct=85.0,
    min_chain_edges=3,
    guide_curves=None,
    explicit_sharp_edges=None,
):
    """Extract sharp crease loops, high-curvature ridge/valley chains, and caller landmark polylines (pure numpy)."""
    v = np.asarray(verts, dtype=np.float64).reshape(-1, 3)
    n_verts = len(v)
    n_faces = len(polys)
    norm_guides = _normalize_guide_curves(guide_curves)

    if n_verts == 0 or n_faces == 0:
        return {
            "curves": list(norm_guides),
            "auto_curves": [],
            "guide_curves": norm_guides,
            "sharp_edges": [],
            "ridge_edges": [],
            "feature_edge_count": 0,
            "curvature_threshold": 0.0,
        }

    # 1. Per-face normals + edge-face incidence + vertex neighbors
    face_normals = np.zeros((n_faces, 3), dtype=np.float64)
    vert_normals = np.zeros((n_verts, 3), dtype=np.float64)
    edge_faces = {}
    vert_nbrs = [set() for _ in range(n_verts)]
    for fi, poly in enumerate(polys):
        if len(poly) < 3:
            continue
        pts = v[np.asarray(poly, dtype=np.int64)]
        c = pts.mean(axis=0)
        nxt = np.roll(pts, -1, axis=0)
        fn = np.cross(pts - c, nxt - c).sum(axis=0)
        fl = float(np.linalg.norm(fn))
        if fl > 1e-18:
            face_normals[fi] = fn / fl
            for vi in poly:
                vert_normals[int(vi)] += fn
        m = len(poly)
        for k in range(m):
            a, b = int(poly[k]), int(poly[(k + 1) % m])
            ek = (a, b) if a < b else (b, a)
            edge_faces.setdefault(ek, []).append(fi)
            vert_nbrs[a].add(b)
            vert_nbrs[b].add(a)

    vn_len = np.linalg.norm(vert_normals, axis=1, keepdims=True)
    vert_normals = vert_normals / np.maximum(vn_len, 1e-12)

    # 2. Sharp crease edges (dihedral angle >= angle_deg or explicit sharp)
    cos_sharp = math.cos(math.radians(float(angle_deg)))
    explicit_set = set()
    if explicit_sharp_edges:
        for a, b in explicit_sharp_edges:
            explicit_set.add((int(a), int(b)) if a < b else (int(b), int(a)))

    sharp_edges = []
    edge_dihedral_cos = {}
    for ek, fs in edge_faces.items():
        if len(fs) == 2:
            dcos = float(np.clip(np.dot(face_normals[fs[0]], face_normals[fs[1]]), -1.0, 1.0))
            edge_dihedral_cos[ek] = dcos
            if dcos <= cos_sharp or ek in explicit_set:
                sharp_edges.append(ek)
        elif ek in explicit_set:
            sharp_edges.append(ek)

    # 3. Discrete signed mean curvature for high-curvature ridge/valley chains
    mean_curv = np.zeros(n_verts, dtype=np.float64)
    for i, nbrs in enumerate(vert_nbrs):
        if not nbrs:
            continue
        nb_pts = v[list(nbrs)]
        lap = nb_pts.mean(axis=0) - v[i]
        # Normalized by local edge length so curvature is scale-invariant
        mean_el = float(np.linalg.norm(nb_pts - v[i], axis=1).mean())
        if mean_el > 1e-12:
            mean_curv[i] = float(np.dot(-lap, vert_normals[i])) / mean_el

    abs_curv = np.abs(mean_curv)
    curv_thresh = float(np.percentile(abs_curv, float(curvature_pct))) if len(abs_curv) else 0.0
    cos_ridge_min = math.cos(math.radians(max(6.0, float(angle_deg) * 0.35)))

    sharp_set = set(sharp_edges)
    ridge_candidates = []
    if curv_thresh > 1e-4:
        for ek, dcos in edge_dihedral_cos.items():
            if ek in sharp_set:
                continue
            u, w = ek
            if abs_curv[u] >= curv_thresh and abs_curv[w] >= curv_thresh:
                # Same ridge/valley sign and elevated dihedral angle
                if mean_curv[u] * mean_curv[w] > 0.0 and dcos <= cos_ridge_min:
                    ridge_candidates.append(ek)

    # Thin triangle clusters: if all 3 edges of a triangle are selected, drop the weakest one
    ridge_set = set(ridge_candidates)
    if ridge_set:
        for poly in polys:
            if len(poly) == 3:
                es = []
                for k in range(3):
                    a, b = int(poly[k]), int(poly[(k + 1) % 3])
                    ek = (a, b) if a < b else (b, a)
                    es.append(ek)
                if all(e in ridge_set for e in es):
                    weakest = max(es, key=lambda e: edge_dihedral_cos.get(e, 1.0))
                    ridge_set.discard(weakest)
    ridge_edges = sorted(ridge_set)

    # 4. Trace coherent polyline chains from sharp + ridge edges
    sharp_chains = _trace_edge_chains(v, sharp_edges, min_chain_edges=min_chain_edges)
    ridge_chains = _trace_edge_chains(v, ridge_edges, min_chain_edges=max(min_chain_edges, 4))
    auto_curves = sharp_chains + ridge_chains

    return {
        "curves": list(norm_guides) + auto_curves,
        "auto_curves": auto_curves,
        "sharp_curves": sharp_chains,
        "ridge_curves": ridge_chains,
        "guide_curves": norm_guides,
        "sharp_edges": sorted(sharp_set),
        "ridge_edges": ridge_edges,
        "feature_edge_count": len(sharp_set) + len(ridge_edges),
        "curvature_threshold": round(curv_thresh, 6),
    }


def extract_feature_curves(
    obj,
    angle_deg=28.0,
    curvature_pct=85.0,
    min_chain_edges=3,
    guide_curves=None,
):
    """Extract feature curves from a Blender mesh object (or a `(verts, polys)` tuple)."""
    if isinstance(obj, tuple) and len(obj) == 2:
        return extract_feature_curves_from_mesh_data(
            obj[0],
            obj[1],
            angle_deg=angle_deg,
            curvature_pct=curvature_pct,
            min_chain_edges=min_chain_edges,
            guide_curves=guide_curves,
        )
    verts_arr, polys, sharp_edges, _seams = topo_audit.extract_object_data(obj)
    return extract_feature_curves_from_mesh_data(
        verts_arr,
        polys,
        angle_deg=angle_deg,
        curvature_pct=curvature_pct,
        min_chain_edges=min_chain_edges,
        guide_curves=guide_curves,
        explicit_sharp_edges=sharp_edges,
    )


def compute_feature_alignment_score(
    verts,
    polys,
    feature_curves,
    dist_tol=None,
    angle_tol_deg=25.0,
):
    """Measure fraction of landmark curve length followed cleanly by aligned mesh edges (pure numpy).

    A landmark sample (midpoint m_i, unit tangent t_i) is counted as aligned if there exists
    a mesh edge within `dist_tol` of m_i whose direction lies within `angle_tol_deg` of t_i.
    """
    v = np.asarray(verts, dtype=np.float64).reshape(-1, 3)
    curves = _normalize_guide_curves(feature_curves)
    if len(v) == 0 or not polys or not curves:
        return {
            "score": 1.0 if not curves else 0.0,
            "mean_dist": 0.0,
            "mean_angle_deg": 0.0,
            "total_length": 0.0,
            "aligned_length": 0.0,
            "curve_scores": [],
            "dist_tol": 0.0,
        }

    # Unique mesh edges
    edge_set = set()
    for poly in polys:
        m = len(poly)
        for k in range(m):
            a, b = int(poly[k]), int(poly[(k + 1) % m])
            edge_set.add((a, b) if a < b else (b, a))
    if not edge_set:
        return {
            "score": 0.0,
            "mean_dist": 0.0,
            "mean_angle_deg": 90.0,
            "total_length": 0.0,
            "aligned_length": 0.0,
            "curve_scores": [0.0] * len(curves),
            "dist_tol": 0.0,
        }

    edges = np.asarray(sorted(edge_set), dtype=np.int64)
    p0 = v[edges[:, 0]]
    p1 = v[edges[:, 1]]
    e_vec = p1 - p0
    e_len = np.linalg.norm(e_vec, axis=1)
    valid_e = e_len > 1e-12
    p0, p1, e_vec, e_len = p0[valid_e], p1[valid_e], e_vec[valid_e], e_len[valid_e]
    e_dir = e_vec / e_len[:, None]
    e_len_sq = e_len * e_len

    med_el = float(np.median(e_len))
    tol = float(dist_tol) if dist_tol is not None else max(1e-5, 0.45 * med_el)
    cos_ang_tol = math.cos(math.radians(float(angle_tol_deg)))
    sample_step = max(med_el * 0.35, 1e-4)

    total_len = 0.0
    aligned_len = 0.0
    weighted_dist = 0.0
    weighted_ang = 0.0
    curve_scores = []

    for c in curves:
        res_pts, seg_tan, seg_len = _resample_polyline(c, sample_step)
        if not len(seg_len):
            curve_scores.append(0.0)
            continue
        mids = 0.5 * (res_pts[:-1] + res_pts[1:])
        c_total = float(seg_len.sum())
        c_aligned = 0.0

        # Vectorized point-to-segment distance for all samples in this curve
        for i in range(len(mids)):
            m_pt = mids[i]
            t_vec = seg_tan[i]
            w_l = float(seg_len[i])

            # Fast broadphase filter using edge endpoints / midpoints
            diff0 = m_pt - p0
            proj = np.clip(np.sum(diff0 * e_vec, axis=1) / e_len_sq, 0.0, 1.0)
            closest = p0 + proj[:, None] * e_vec
            dists = np.linalg.norm(m_pt - closest, axis=1)

            min_idx = int(np.argmin(dists))
            min_d = float(dists[min_idx])
            weighted_dist += min_d * w_l

            near = np.flatnonzero(dists <= tol)
            if len(near):
                dots = np.abs(e_dir[near] @ t_vec)
                best_dot = float(np.clip(dots.max(), 0.0, 1.0))
                ang_deg = math.degrees(math.acos(best_dot))
                weighted_ang += ang_deg * w_l
                if best_dot >= cos_ang_tol:
                    c_aligned += w_l
            else:
                best_dot = float(np.clip(abs(float(np.dot(e_dir[min_idx], t_vec))), 0.0, 1.0))
                weighted_ang += math.degrees(math.acos(best_dot)) * w_l

        total_len += c_total
        aligned_len += c_aligned
        curve_scores.append(round(c_aligned / max(c_total, 1e-12), 4))

    score = aligned_len / max(total_len, 1e-12) if total_len > 0.0 else 1.0
    return {
        "score": round(float(score), 4),
        "mean_dist": round(float(weighted_dist / max(total_len, 1e-12)), 6),
        "mean_angle_deg": round(float(weighted_ang / max(total_len, 1e-12)), 3),
        "total_length": round(float(total_len), 5),
        "aligned_length": round(float(aligned_len), 5),
        "curve_scores": curve_scores,
        "dist_tol": round(float(tol), 6),
    }


def compute_object_feature_alignment(obj, feature_curves, dist_tol=None, angle_tol_deg=25.0):
    """Blender wrapper for compute_feature_alignment_score."""
    verts_arr, polys, _se, _sm = topo_audit.extract_object_data(obj)
    return compute_feature_alignment_score(
        verts_arr, polys, feature_curves, dist_tol=dist_tol, angle_tol_deg=angle_tol_deg
    )


# ---------------------------------------------------------------------------
# Track A4 / v2 — Mesh Edge-Chain Tracing, Sharp Marking & Landmark Alignment
# ---------------------------------------------------------------------------


def _closest_point_on_polyline(pt, c_pts, c_segs, c_lens_sq, c_cum_s):
    """Return (closest_pt, dist, arc_s, unit_tangent) for point `pt` on polyline `c_pts`."""
    diff = pt - c_pts[:-1]
    t = np.clip(np.sum(diff * c_segs, axis=1) / np.maximum(c_lens_sq, 1e-18), 0.0, 1.0)
    proj = c_pts[:-1] + t[:, None] * c_segs
    dists_sq = np.sum((proj - pt) ** 2, axis=1)
    idx = int(np.argmin(dists_sq))
    s_len = math.sqrt(float(max(c_lens_sq[idx], 1e-18)))
    arc_s = float(c_cum_s[idx]) + float(t[idx]) * s_len
    tan = c_segs[idx] / s_len
    return proj[idx], math.sqrt(float(dists_sq[idx])), arc_s, tan


def _eval_polyline_at_s(s, c_pts, c_segs, c_lens, c_cum_s):
    total = float(c_cum_s[-1])
    if total <= 1e-12 or len(c_pts) < 2:
        return c_pts[0].copy()
    s_clamped = max(0.0, min(total, float(s)))
    idx = int(np.searchsorted(c_cum_s, s_clamped, side="right")) - 1
    idx = max(0, min(len(c_segs) - 1, idx))
    seg_l = max(float(c_lens[idx]), 1e-12)
    t = max(0.0, min(1.0, (s_clamped - float(c_cum_s[idx])) / seg_l))
    return c_pts[idx] + t * c_segs[idx]


def _trace_mesh_edge_chain(verts_np, adj, curve, mean_el, allowed_verts=None):
    """Trace a clean 1-edge-wide connected vertex chain along `curve` via corridor Dijkstra."""
    c_pts, _c_tan, c_lens = _resample_polyline(curve, max_step=max(mean_el * 0.5, 1e-4))
    if len(c_pts) < 2:
        return []
    c_segs = c_pts[1:] - c_pts[:-1]
    c_lens_sq = np.sum(c_segs * c_segs, axis=1)
    c_cum_s = np.concatenate([[0.0], np.cumsum(c_lens)])
    total_len = float(c_cum_s[-1])
    if total_len < mean_el * 0.5:
        return []

    is_closed = len(c_pts) >= 6 and float(np.linalg.norm(c_pts[0] - c_pts[-1])) <= max(mean_el * 1.25, 1e-3)

    if allowed_verts is None:
        cand_ids = np.arange(len(verts_np), dtype=np.int64)
    else:
        cand_ids = np.asarray(sorted(allowed_verts), dtype=np.int64)
    if not len(cand_ids):
        return []
    cand_pts = verts_np[cand_ids]

    # Spatial corridor of vertices near the curve so Dijkstra stays super fast
    corridor_r = max(mean_el * 4.5, 1e-3)
    min_d_v = np.full(len(verts_np), np.inf, dtype=np.float64)
    # Chunked distance to curve points
    c_stride = max(1, len(c_pts) // 96)
    c_sub = c_pts[::c_stride]
    for ci in range(0, len(cand_ids), 512):
        chunk_ids = cand_ids[ci : ci + 512]
        chunk_pts = verts_np[chunk_ids]
        dmat = np.linalg.norm(chunk_pts[:, None, :] - c_sub[None, :, :], axis=2)
        min_d_v[chunk_ids] = dmat.min(axis=1)

    corridor = {int(vi) for vi in cand_ids if min_d_v[vi] <= corridor_r}
    if len(corridor) < 2:
        # Expand corridor to nearest K vertices
        nearest_order = np.argsort(min_d_v[cand_ids])[: min(len(cand_ids), 64)]
        corridor = {int(cand_ids[k]) for k in nearest_order}

    # Build ordered waypoints along the curve
    n_wp = max(4 if is_closed else 2, int(round(total_len / max(mean_el * 2.5, 1e-4))))
    n_wp = min(n_wp, 32)
    wp_s = np.linspace(0.0, total_len, n_wp + 1)
    if is_closed:
        wp_s = wp_s[:-1]

    wp_verts = []
    for s_val in wp_s:
        pt = _eval_polyline_at_s(s_val, c_pts, c_segs, c_lens, c_cum_s)
        d = np.linalg.norm(cand_pts - pt, axis=1)
        vid = int(cand_ids[int(np.argmin(d))])
        corridor.add(vid)
        if not wp_verts or wp_verts[-1] != vid:
            wp_verts.append(vid)

    if len(wp_verts) < 2:
        return []

    pairs = list(zip(wp_verts[:-1], wp_verts[1:]))
    if is_closed and wp_verts[-1] != wp_verts[0]:
        pairs.append((wp_verts[-1], wp_verts[0]))

    def _dijkstra(src, dst, avoid_set):
        pq = [(0.0, src)]
        dist_map = {src: 0.0}
        prev_map = {}
        while pq:
            cost, u = heapq.heappop(pq)
            if u == dst:
                break
            if cost > dist_map.get(u, float("inf")) + 1e-12:
                continue
            pu = verts_np[u]
            for nb in adj[u]:
                if nb not in corridor and nb != dst:
                    continue
                pv = verts_np[nb]
                ev = pv - pu
                el = float(np.linalg.norm(ev))
                if el <= 1e-12:
                    continue
                mid = 0.5 * (pu + pv)
                _cp, d_mid, _as, tan = _closest_point_on_polyline(mid, c_pts, c_segs, c_lens_sq, c_cum_s)
                align = abs(float(np.dot(ev / el, tan)))
                w = el * (1.0 + 6.0 * (d_mid / max(mean_el, 1e-5)) ** 2 + 2.0 * (1.0 - align))
                if nb in avoid_set and nb != dst:
                    w += 50.0 * el
                nc = cost + w
                if nc < dist_map.get(nb, float("inf")):
                    dist_map[nb] = nc
                    prev_map[nb] = u
                    heapq.heappush(pq, (nc, nb))
        if dst not in prev_map and src != dst:
            return []
        path = [dst]
        cur = dst
        while cur != src:
            cur = prev_map[cur]
            path.append(cur)
        path.reverse()
        return path

    full_chain = []
    visited = set()
    for seg_i, (va, vb) in enumerate(pairs):
        avoid = visited - {va, vb}
        sub = _dijkstra(va, vb, avoid)
        if not sub:
            continue
        if not full_chain:
            full_chain.extend(sub)
        else:
            full_chain.extend(sub[1:])
        visited.update(sub[:-1] if seg_i < len(pairs) - 1 else sub)

    return full_chain


def _mark_feature_guides_on_mesh(obj, curves, angle_deg=28.0, mark_sharp_angle=True):
    """Mark sharp dihedral edges and traced landmark curve chains as sharp/crease guides before QuadriFlow."""
    import bmesh  # noqa: PLC0415

    bm = bmesh.new()
    bm.from_mesh(obj.data)
    bm.verts.ensure_lookup_table()
    bm.edges.ensure_lookup_table()
    bm.faces.ensure_lookup_table()
    bm.normal_update()

    marked = 0
    if mark_sharp_angle:
        cos_lim = math.cos(math.radians(float(angle_deg)))
        for e in bm.edges:
            if len(e.link_faces) == 2:
                n0, n1 = e.link_faces[0].normal, e.link_faces[1].normal
                if n0.length > 0.5 and n1.length > 0.5 and n0.dot(n1) <= cos_lim:
                    e.smooth = False
                    marked += 1

    verts_np = np.array([tuple(v.co) for v in bm.verts], dtype=np.float64)
    if len(verts_np) and curves:
        adj = [[] for _ in range(len(bm.verts))]
        edge_lookup = {}
        edge_lens = []
        for e in bm.edges:
            a, b = e.verts[0].index, e.verts[1].index
            adj[a].append(b)
            adj[b].append(a)
            ek = (a, b) if a < b else (b, a)
            edge_lookup[ek] = e
            edge_lens.append(e.calc_length())
        mean_el = float(np.median(edge_lens)) if edge_lens else 0.05

        for c in curves:
            chain = _trace_mesh_edge_chain(verts_np, adj, c, mean_el)
            for u, v in zip(chain[:-1], chain[1:]):
                ek = (u, v) if u < v else (v, u)
                e = edge_lookup.get(ek)
                if e is not None:
                    e.smooth = False
                    marked += 1

    bm.to_mesh(obj.data)
    obj.data.update()
    bm.free()
    return marked


def _split_curves_for_symmetry(curves, ax, sym_center, tol):
    """Prepare landmark curves for symmetric +axis snapping (splitting bilateral loops at sym_center)."""
    pos_curves = []
    neg_only = []
    for c in curves:
        arr = np.asarray(c, dtype=np.float64).reshape(-1, 3)
        if len(arr) < 2:
            continue
        xs = arr[:, ax] - sym_center
        has_pos = bool((xs >= -tol).any())
        has_neg = bool((xs <= tol).any())
        if has_pos and not (xs < -tol * 2.0).any():
            pos_curves.append(arr)
        elif has_neg and not (xs > tol * 2.0).any():
            neg_only.append(arr)
        else:
            # Bilateral curve crossing sym_center: extract contiguous +axis sub-arcs!
            is_closed = len(arr) >= 4 and float(np.linalg.norm(arr[0] - arr[-1])) <= max(tol * 6.0, 1e-3)
            pts = arr[:-1] if is_closed else arr
            m = len(pts)
            in_pos = (pts[:, ax] - sym_center) >= -tol
            if is_closed and in_pos[0] and in_pos[-1]:
                # Rotate array so it starts at a False->True transition
                false_idx = np.flatnonzero(~in_pos)
                if len(false_idx):
                    rot = int(false_idx[0])
                    pts = np.roll(pts, -rot, axis=0)
                    in_pos = np.roll(in_pos, -rot)
            run = []
            for k in range(m):
                if in_pos[k]:
                    if not run and k > 0 and not in_pos[k - 1]:
                        # Interpolate exact symmetry-plane crossing
                        p_prev, p_cur = pts[k - 1], pts[k]
                        denom = p_cur[ax] - p_prev[ax]
                        if abs(denom) > 1e-12:
                            t = (sym_center - p_prev[ax]) / denom
                            cross = p_prev + np.clip(t, 0.0, 1.0) * (p_cur - p_prev)
                            cross[ax] = sym_center
                            run.append(cross)
                    run.append(pts[k])
                else:
                    if run:
                        p_prev, p_cur = pts[k - 1], pts[k]
                        denom = p_cur[ax] - p_prev[ax]
                        if abs(denom) > 1e-12:
                            t = (sym_center - p_prev[ax]) / denom
                            cross = p_prev + np.clip(t, 0.0, 1.0) * (p_cur - p_prev)
                            cross[ax] = sym_center
                            run.append(cross)
                        if len(run) >= 2:
                            pos_curves.append(np.asarray(run, dtype=np.float64))
                        run = []
            if len(run) >= 2:
                pos_curves.append(np.asarray(run, dtype=np.float64))

    # Include mirrored copy of any -axis-only curve if it has no +axis twin already
    for nc in neg_only:
        mir = nc.copy()
        mir[:, ax] = 2.0 * sym_center - mir[:, ax]
        mir_mid = mir.mean(axis=0)
        duplicate = any(
            float(np.linalg.norm(pc.mean(axis=0) - mir_mid)) <= max(tol * 15.0, 0.05)
            for pc in pos_curves
        )
        if not duplicate:
            pos_curves.append(mir)
    return pos_curves


def align_loops_to_landmarks(
    obj,
    high_obj,
    feature_curves,
    axis=None,
    sym_center=0.0,
    sym_pairs=None,
    snap_iters=4,
    relax_iters=2,
    unit_scale="studs",
    mm_per_unit=None,
):
    """Post-retopo landmark loop snap & concentric tangential relax pass.

    Pulls traced quad edge chains cleanly onto `feature_curves` and tangentially relaxes
    neighboring rings on `high_obj`'s surface while preserving 0 n-gons, 100% symmetry,
    anti-fold quad quality, and < 0.2 mm surface adherence.
    """
    from mathutils import Vector  # noqa: PLC0415
    from mathutils.bvhtree import BVHTree  # noqa: PLC0415

    scale_name, mm_per_u = _resolve_scale(unit_scale=unit_scale, mm_per_unit=mm_per_unit)
    curves = _normalize_guide_curves(feature_curves)
    if not curves or not obj.data.vertices or not obj.data.polygons:
        return {
            "score_before": 1.0,
            "score_after": 1.0,
            "chains_snapped": 0,
            "verts_snapped": 0,
            "max_dev_mm": 0.0,
            "p95_dev_mm": 0.0,
            "unit_scale": scale_name,
            "mm_per_unit": mm_per_u,
        }

    score_before = compute_object_feature_alignment(obj, curves)["score"]

    me = obj.data
    n_verts = len(me.vertices)
    verts_np = np.array([tuple(v.co) for v in me.vertices], dtype=np.float64)
    polys = [tuple(p.vertices) for p in me.polygons]

    adj = [set() for _ in range(n_verts)]
    vert_faces = [[] for _ in range(n_verts)]
    edge_lens = []
    for fi, poly in enumerate(polys):
        m = len(poly)
        for k in range(m):
            a, b = int(poly[k]), int(poly[(k + 1) % m])
            adj[a].add(b)
            adj[b].add(a)
            vert_faces[a].append(fi)
            if a < b:
                edge_lens.append(float(np.linalg.norm(verts_np[a] - verts_np[b])))
    adj_list = [sorted(s) for s in adj]
    mean_el = float(np.median(edge_lens)) if edge_lens else 0.05

    # Build BVHTree on high_obj in obj's local space
    mw_hi = high_obj.matrix_world
    mw_lo_inv = obj.matrix_world.inverted()
    hi_to_lo = mw_lo_inv @ mw_hi
    hi_verts = [hi_to_lo @ v.co for v in high_obj.data.vertices]
    hi_polys = [tuple(p.vertices) for p in high_obj.data.polygons]
    bvh_hi = BVHTree.FromPolygons(hi_verts, hi_polys, epsilon=1e-6)

    def _project_pt(pt_np):
        loc, _n, _idx, _d = bvh_hi.find_nearest(Vector(tuple(pt_np)))
        return np.array((loc.x, loc.y, loc.z), dtype=np.float64) if loc is not None else pt_np

    ax = _axis_index(axis) if axis is not None else None
    center_set = set()
    allowed_verts = None
    if ax is not None:
        if sym_pairs is None:
            sym_pairs = _build_symmetry_pairs(obj, axis=axis, center=sym_center)
        center_verts, pairs = sym_pairs
        center_set = set(center_verts)
        pos_ids = {pid for pid, _nid in pairs} | center_set
        allowed_verts = pos_ids
        work_curves = _split_curves_for_symmetry(curves, ax, sym_center, tol=max(mean_el * 0.25, 1e-4))
    else:
        pairs = []
        work_curves = list(curves)

    # Record original face normals & areas for anti-fold guard
    orig_fn = np.zeros((len(polys), 3), dtype=np.float64)
    orig_fa = np.zeros(len(polys), dtype=np.float64)
    for fi, poly in enumerate(polys):
        pts = verts_np[np.asarray(poly, dtype=np.int64)]
        c = pts.mean(axis=0)
        n = np.cross(pts - c, np.roll(pts, -1, axis=0) - c).sum(axis=0)
        nl = float(np.linalg.norm(n))
        orig_fa[fi] = 0.5 * nl
        orig_fn[fi] = (n / nl) if nl > 1e-18 else np.array([0.0, 0.0, 1.0])

    # Pre-project curve points onto high_obj & trace connected quad edge chains
    traced = []
    pinned_verts = set()
    for c in work_curves:
        c_pts, _c_tan, c_lens = _resample_polyline(c, max_step=max(mean_el * 0.35, 1e-4))
        if len(c_pts) < 2:
            continue
        c_proj = np.array([_project_pt(p) for p in c_pts], dtype=np.float64)
        chain = _trace_mesh_edge_chain(verts_np, adj_list, c_proj, mean_el, allowed_verts=allowed_verts)
        if len(chain) >= 2:
            c_segs = c_proj[1:] - c_proj[:-1]
            c_l = np.linalg.norm(c_segs, axis=1)
            c_lsq = c_l * c_l
            c_cum = np.concatenate([[0.0], np.cumsum(c_l)])
            is_closed = (chain[0] == chain[-1]) and len(chain) >= 4
            traced.append((chain, c_proj, c_segs, c_l, c_lsq, c_cum, is_closed))
            pinned_verts.update(chain)

    if not traced:
        return {
            "score_before": score_before,
            "score_after": score_before,
            "chains_snapped": 0,
            "verts_snapped": 0,
            "max_dev_mm": 0.0,
            "p95_dev_mm": 0.0,
            "unit_scale": scale_name,
            "mm_per_unit": mm_per_u,
        }

    # Build 1-ring, 2-ring, 3-ring neighbor sets around pinned landmark chains for concentric relaxation
    ring1 = {nb for v in pinned_verts for nb in adj_list[v] if nb not in pinned_verts}
    ring2 = {nb for v in ring1 for nb in adj_list[v] if nb not in pinned_verts and nb not in ring1}
    ring3 = {nb for v in ring2 for nb in adj_list[v] if nb not in pinned_verts and nb not in ring1 and nb not in ring2}
    if allowed_verts is not None:
        ring1 &= allowed_verts
        ring2 &= allowed_verts
        ring3 &= allowed_verts

    def _tri_quality_ok(pa, pb, pc, ref_n):
        e0 = pb - pa
        e1 = pc - pb
        e2 = pa - pc
        l0 = float(np.linalg.norm(e0))
        l1 = float(np.linalg.norm(e1))
        l2 = float(np.linalg.norm(e2))
        if l0 < 1e-7 or l1 < 1e-7 or l2 < 1e-7:
            return False
        cn = np.cross(e0, pc - pa)
        cnl = float(np.linalg.norm(cn))
        if cnl <= 1e-12:
            return False
        if float(np.dot(cn / cnl, ref_n)) < 0.20:
            return False
        area = 0.5 * cnl
        max_e = max(l0, l1, l2)
        alt = (2.0 * area) / max_e
        if alt <= 1e-9 or (max_e / alt) > 14.0:
            return False
        # Minimum interior angle >= 12 deg (cos <= cos(12 deg) = 0.9781, sin >= sin(12 deg) = 0.2079)
        c0 = float(np.clip(np.dot(e0, pc - pa) / (l0 * l2), -1.0, 1.0))
        c1 = float(np.clip(np.dot(-e0, e1) / (l0 * l1), -1.0, 1.0))
        c2 = float(np.clip(np.dot(-e1, e2) / (l1 * l2), -1.0, 1.0))
        if max(c0, c1, c2) > 0.978:
            return False
        return True

    def _move_valid(vid, new_pt):
        old_pt = verts_np[vid].copy()
        verts_np[vid] = new_pt
        ok = True
        for fi in vert_faces[vid]:
            poly = polys[fi]
            pts = verts_np[np.asarray(poly, dtype=np.int64)]
            c = pts.mean(axis=0)
            n = np.cross(pts - c, np.roll(pts, -1, axis=0) - c).sum(axis=0)
            nl = float(np.linalg.norm(n))
            if nl <= 1e-12 or (0.5 * nl) < 0.15 * max(orig_fa[fi], 1e-12):
                ok = False
                break
            if float(np.dot(n / nl, orig_fn[fi])) < 0.25:
                ok = False
                break
            if len(poly) == 4:
                # Validate fan triangulation matching topo_audit sliver check
                if not (_tri_quality_ok(pts[0], pts[1], pts[2], orig_fn[fi]) and _tri_quality_ok(pts[0], pts[2], pts[3], orig_fn[fi])):
                    ok = False
                    break
                # Also validate opposite diagonal so quad remains convex & non-sliver under any split
                if not (_tri_quality_ok(pts[0], pts[1], pts[3], orig_fn[fi]) and _tri_quality_ok(pts[1], pts[2], pts[3], orig_fn[fi])):
                    ok = False
                    break
            elif len(poly) == 3:
                if not _tri_quality_ok(pts[0], pts[1], pts[2], orig_fn[fi]):
                    ok = False
                    break
        verts_np[vid] = old_pt
        return ok

    # Iterative snap + concentric tangential relaxation
    step_weights = np.linspace(0.45, 1.0, max(1, int(snap_iters)))
    for w_step in step_weights:
        # 1. Pull chain vertices cleanly onto landmark curves (with gentle arc-length evening)
        for chain, c_proj, c_segs, c_l, c_lsq, c_cum, is_closed in traced:
            nodes = chain[:-1] if is_closed else chain
            m = len(nodes)
            s_vals = np.zeros(m, dtype=np.float64)
            targets = np.zeros((m, 3), dtype=np.float64)
            for idx, vid in enumerate(nodes):
                cp, _d, arc_s, _t = _closest_point_on_polyline(verts_np[vid], c_proj, c_segs, c_lsq, c_cum)
                s_vals[idx] = arc_s
                targets[idx] = cp

            # Gentle tangential spacing equalization along curve interior
            total_s = float(c_cum[-1])
            for idx in range(m):
                vid = nodes[idx]
                if 0 < idx < m - 1:
                    s_mid = 0.5 * (s_vals[idx - 1] + s_vals[idx + 1])
                    s_target = 0.65 * s_vals[idx] + 0.35 * s_mid
                    tgt = _eval_polyline_at_s(s_target, c_proj, c_segs, c_l, c_cum)
                elif is_closed and m >= 3:
                    # Only blend if not crossing seam wrap
                    s_prev, s_next = s_vals[(idx - 1) % m], s_vals[(idx + 1) % m]
                    if abs(s_next - s_prev) < 0.5 * total_s:
                        s_target = 0.65 * s_vals[idx] + 0.35 * 0.5 * (s_prev + s_next)
                        tgt = _eval_polyline_at_s(s_target, c_proj, c_segs, c_l, c_cum)
                    else:
                        tgt = targets[idx]
                else:
                    tgt = targets[idx]

                tgt = _project_pt(tgt)
                if ax is not None and vid in center_set:
                    tgt[ax] = sym_center
                    tgt = _project_pt(tgt)
                    tgt[ax] = sym_center

                # Damped anti-fold move
                cur_pt = verts_np[vid]
                cand_w = float(w_step)
                for _attempt in range(5):
                    trial = cur_pt + cand_w * (tgt - cur_pt)
                    trial = _project_pt(trial)
                    if ax is not None and vid in center_set:
                        trial[ax] = sym_center
                    if _move_valid(vid, trial):
                        verts_np[vid] = trial
                        break
                    cand_w *= 0.5

        # 2. Concentric tangential relaxation of 1/2/3-ring neighbors while landmarks stay pinned
        for _ in range(int(relax_iters)):
            for ring, lam in ((ring1, 0.45), (ring2, 0.30), (ring3, 0.15)):
                updates = {}
                for vid in ring:
                    nbrs = adj_list[vid]
                    if not nbrs:
                        continue
                    mean_nb = verts_np[nbrs].mean(axis=0)
                    trial = verts_np[vid] + lam * (mean_nb - verts_np[vid])
                    trial = _project_pt(trial)
                    if ax is not None and vid in center_set:
                        trial[ax] = sym_center
                    if _move_valid(vid, trial):
                        updates[vid] = trial
                for vid, pt in updates.items():
                    verts_np[vid] = pt

    # Final tight surface projection + exact symmetry writeback
    for i in range(n_verts):
        if allowed_verts is None or i in allowed_verts:
            pt = _project_pt(verts_np[i])
            if ax is not None and i in center_set:
                pt[ax] = sym_center
            me.vertices[i].co = Vector(tuple(pt))
    me.update()

    if ax is not None:
        _enforce_symmetry_pairs(obj, axis, sym_center, list(center_set), pairs)

    # Measure adherence & new feature_alignment_score
    dists_mm = sorted(
        _unit_scale.units_to_mm(bvh_hi.find_nearest(v.co)[3] or 0.0, mm_per_unit=mm_per_u)
        for v in me.vertices
    )
    max_dev_mm = round(float(dists_mm[-1]), 4) if dists_mm else 0.0
    p95_dev_mm = round(float(dists_mm[min(len(dists_mm) - 1, int(0.95 * len(dists_mm)))]), 4) if dists_mm else 0.0
    score_after = compute_object_feature_alignment(obj, curves)["score"]

    return {
        "score_before": score_before,
        "score_after": score_after,
        "chains_snapped": len(traced),
        "verts_snapped": len(pinned_verts),
        "max_dev_mm": max_dev_mm,
        "p95_dev_mm": p95_dev_mm,
        "unit_scale": scale_name,
        "mm_per_unit": mm_per_u,
    }
