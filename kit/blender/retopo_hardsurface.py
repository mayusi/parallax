"""retopo_hardsurface.py — Clean hard-surface & CAD topology optimization for Parallax.

Replaces raw DECIMATE triangle soup with:
  1. Occluded interior face culling between overlapping sub-parts (BVHTree rays)
  2. Radius-matched cylinder segment stepping (clean longitudinal loop dissolve)
  3. Crease-preserving planar quad cleanup (dissolve redundant interior verts, zero n-gons)
  4. Seam/sharp-delimited quad-preserving reduction toward target budget
  5. Sharp-edge <-> UV-seam synchronization + optional chamfer bevel + WeightedNormal
"""

import math
import os
import sys

_HERE = os.path.dirname(os.path.abspath(__file__))
if _HERE not in sys.path:
    sys.path.insert(0, _HERE)

import rbx_topology  # noqa: E402
import topo_audit  # noqa: E402
import unit_scale as _unit_scale  # noqa: E402


def _resolve_scale(unit_scale="studs", mm_per_unit=None):
    if mm_per_unit is not None:
        mm = _unit_scale.resolve_mm_per_unit(unit_scale=unit_scale, mm_per_unit=mm_per_unit)
        name = str(unit_scale) if isinstance(unit_scale, str) else "custom"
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


def target_cylinder_segments(radius, min_segs=8, max_segs=32, unit_scale="studs", mm_per_unit=None):
    """Map a cylinder's radius (in scene units, resolved via `unit_scale`) to clean even segments."""
    _name, mm_per_u = _resolve_scale(unit_scale=unit_scale, mm_per_unit=mm_per_unit)
    r_mm = _unit_scale.units_to_mm(max(float(radius), 0.0), mm_per_unit=mm_per_u)
    if r_mm <= 14.0:       # <= 0.05 studs (28 mm diameter)
        segs = 8
    elif r_mm <= 42.0:     # <= 0.15 studs (84 mm diameter)
        segs = 12
    elif r_mm <= 112.0:    # <= 0.40 studs (224 mm diameter)
        segs = 16
    elif r_mm <= 280.0:    # <= 1.00 studs (560 mm diameter)
        segs = 24
    else:
        segs = 32
    return max(int(min_segs), min(int(max_segs), segs))


def _apply_modifier(obj, mod_type, **props):
    import bpy  # noqa: PLC0415

    mod = obj.modifiers.new(f"hs_{mod_type.lower()}", mod_type)
    for k, v in props.items():
        setattr(mod, k, v)
    bpy.ops.object.select_all(action="DESELECT")
    obj.select_set(True)
    bpy.context.view_layer.objects.active = obj
    with bpy.context.temp_override(object=obj, active_object=obj, selected_objects=[obj]):
        bpy.ops.object.modifier_apply(modifier=mod.name)


def _tris_count(obj):
    return sum(max(0, len(p.vertices) - 2) for p in obj.data.polygons)


def _mark_sharp_and_seams(bm, sharp_deg=30.0):
    """Mark edges >= `sharp_deg` (or boundaries) as sharp AND UV seams."""
    cos_lim = math.cos(math.radians(float(sharp_deg)))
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
    return sharp_count, seam_count


def _quad_is_sliver_3d(pts4):
    """Return True if a 3D quad would fail `topo_audit` sliver gates (respecting `_good_quad_polys`)."""
    import numpy as np  # noqa: PLC0415

    n0 = np.cross(pts4[1] - pts4[0], pts4[2] - pts4[0])
    n1 = np.cross(pts4[2] - pts4[0], pts4[3] - pts4[0])
    ln0 = float(np.linalg.norm(n0))
    ln1 = float(np.linalg.norm(n1))
    good = False
    if ln0 > 1e-12 and ln1 > 1e-12 and float(np.dot(n0 / ln0, n1 / ln1)) >= math.cos(math.radians(20.0)):
        good = True
        cos_c = math.cos(math.radians(50.0))
        for k in range(4):
            ep = pts4[(k - 1) % 4] - pts4[k]
            en = pts4[(k + 1) % 4] - pts4[k]
            lp = float(np.linalg.norm(ep))
            ln = float(np.linalg.norm(en))
            if lp <= 1e-12 or ln <= 1e-12 or abs(float(np.dot(ep / lp, en / ln))) > cos_c:
                good = False
                break
    if good:
        return False
    for tri in ((0, 1, 2), (0, 2, 3)):
        p = pts4[list(tri)]
        e0, e1, e2 = p[1] - p[0], p[2] - p[1], p[0] - p[2]
        l0 = float(np.linalg.norm(e0))
        l1 = float(np.linalg.norm(e1))
        l2 = float(np.linalg.norm(e2))
        longest = max(l0, l1, l2)
        area = 0.5 * float(np.linalg.norm(np.cross(e0, -e2)))
        if area <= 1e-12:
            return True
        if (longest * longest) / (2.0 * area) <= 19.5:
            continue

        def _ang(u, v, lu, lv):
            return math.degrees(math.acos(max(-1.0, min(1.0, float(np.dot(u, v)) / max(lu * lv, 1e-24)))))

        if min(_ang(e0, -e2, l0, l2), _ang(-e0, e1, l0, l1), _ang(-e1, e2, l1, l2)) < 8.5:
            return True
    return False


def _quad_fill_convex_cap(bm, face):
    """Fill a flat convex n-gon (>= 6 verts) with sliver-free quad strips or rounded-corner quad topology.

    Strategy cascade (all preserving exact silhouette, UVs, and manifoldness):
      Mode A: Exhaustive cyclic rotation search for parallel quad strips (zero interior verts).
      Mode B: For rounded-rectangle caps (4 long sides + 4 short corner arcs), clip the 4 corner
              arcs into clean corner quads and fill the inner polygon with rotation-optimized strips.
      Mode C: For extreme-aspect rounded-rectangle caps where Mode B still forms diagonal slivers,
              bisect the 4 long boundary edges via `bmesh.utils.edge_split` (manifold across side
              walls, 0.0 mm deviation) and connect cleanly around 1 planar center vertex.
    """
    import bmesh  # noqa: PLC0415
    import numpy as np  # noqa: PLC0415

    n = len(face.verts)
    if n < 6 or face.normal.length <= 1e-8:
        return False
    normal = face.normal.normalized()
    pts = [v.co.copy() for v in face.verts]
    center = sum(pts, pts[0] * 0.0) / n
    for k in range(n):
        a = pts[k]
        b = pts[(k + 1) % n]
        c = pts[(k + 2) % n]
        if abs((a - center).dot(normal)) > 1e-4:
            return False
        if (b - a).cross(c - b).dot(normal) <= 1e-9:
            return False

    pts_np = np.array([tuple(p) for p in pts], dtype=np.float64)

    def _eval_polys(p_arr, plist):
        tris_t, ow_t = topo_audit._fan_polys(plist)
        sl_t = topo_audit.sliver_triangles(p_arr, tris_t)
        gq_t = topo_audit._good_quad_polys(p_arr, plist)
        bad_sl = sum(1 for i in np.flatnonzero(sl_t["mask"]) if int(ow_t[i]) not in gq_t)
        return bad_sl, float(sl_t["min_angle_deg"]), float(sl_t["worst_aspect"])

    def _best_strip_rot(p_arr, idxs):
        m = len(idxs)
        best = None
        for st in range(m):
            rot = [idxs[(st + i) % m] for i in range(m)]
            plist = [(rot[m - 1 - k], rot[k], rot[k + 1], rot[m - 2 - k]) for k in range((m - 2) // 2)]
            if m % 2 == 1:
                k = (m - 3) // 2
                plist.append((rot[k + 1], rot[k + 2], rot[k + 3]))
            bsl, ma, wa = _eval_polys(p_arr, plist)
            sc = (-bsl, ma, -wa)
            if best is None or sc > best[0]:
                best = (sc, bsl, plist)
        return best

    # Mode A: rotation-optimized parallel quad strip (zero interior verts)
    _sc_a, bsl_a, plist_a = _best_strip_rot(pts_np, list(range(n)))
    chosen_polys = None
    if bsl_a == 0:
        chosen_polys = plist_a
    else:
        # Mode B: detect rounded-rectangle contour (4 long straight sides + 4 corner arcs)
        elens = [float(np.linalg.norm(pts_np[(i + 1) % n] - pts_np[i])) for i in range(n)]
        max_e = max(elens) if elens else 0.0
        long_edges = [i for i, l in enumerate(elens) if max_e > 1e-12 and l > max_e * 0.15]
        if len(long_edges) == 4:
            corner_quads = []
            core_idxs = []
            arcs = []
            ok_rr = True
            for li in range(4):
                e_a = long_edges[li]
                e_b = long_edges[(li + 1) % 4]
                start_v = (e_a + 1) % n
                end_v = e_b
                arc = [start_v]
                cur = start_v
                while cur != end_v:
                    cur = (cur + 1) % n
                    arc.append(cur)
                arcs.append(arc)
                if len(arc) in (3, 4):
                    corner_quads.append(tuple(arc))
                    core_idxs.append(arc[0])
                    core_idxs.append(arc[-1])
                elif len(arc) == 2:
                    core_idxs.append(arc[0])
                    core_idxs.append(arc[-1])
                else:
                    ok_rr = False
                    break

            if ok_rr and len(core_idxs) >= 4:
                _, _bsl_b, core_p = _best_strip_rot(pts_np, core_idxs)
                all_p = corner_quads + core_p
                bsl_tot, _, _ = _eval_polys(pts_np, all_p)
                if bsl_tot == 0:
                    chosen_polys = all_p
                elif all(len(a) in (3, 4) for a in arcs):
                    # Mode C: extreme-aspect rounded-rectangle cap -> bisect the 4 long edges + 1 center vert
                    vs = list(face.verts)
                    mat_idx = face.material_index
                    smooth = face.smooth
                    uv_layers = list(bm.loops.layers.uv)
                    vert_uvs = [{l.vert: l[uv].uv.copy() for l in face.loops} for uv in uv_layers]
                    long_bm_edges = []
                    can_split = True
                    for e_idx in long_edges:
                        va, vb = vs[e_idx], vs[(e_idx + 1) % n]
                        ed = bm.edges.get((va, vb))
                        if ed is None or not ed.is_valid:
                            can_split = False
                            break
                        long_bm_edges.append((e_idx, va, vb, ed))
                    if can_split:
                        bm.faces.remove(face)
                        mid_verts = {}
                        for e_idx, va, vb, ed in long_bm_edges:
                            _ne, mv = bmesh.utils.edge_split(ed, va, 0.5)
                            mid_verts[e_idx] = mv
                            for vmap in vert_uvs:
                                if va in vmap and vb in vmap:
                                    vmap[mv] = 0.5 * (vmap[va] + vmap[vb])
                        c_vert = bm.verts.new(center)
                        for vmap in vert_uvs:
                            if vmap:
                                vmap[c_vert] = sum(vmap.values(), next(iter(vmap.values())) * 0.0) / len(vmap)
                        created = []
                        for li in range(4):
                            e_a = long_edges[li]
                            e_b = long_edges[(li + 1) % 4]
                            b_arc = [vs[i] for i in arcs[li]]
                            ma = mid_verts[e_a]
                            mb = mid_verts[e_b]
                            for bvs in (
                                tuple(b_arc),
                                (c_vert, ma, b_arc[0], b_arc[-1]),
                                (c_vert, b_arc[-1], mb),
                            ):
                                if len(set(bvs)) == len(bvs):
                                    nf = bm.faces.new(bvs)
                                    nf.material_index = mat_idx
                                    nf.smooth = smooth
                                    created.append(nf)
                        for nf in created:
                            for uv, vmap in zip(uv_layers, vert_uvs):
                                for l in nf.loops:
                                    if l.vert in vmap:
                                        l[uv].uv = vmap[l.vert]
                        return True

    if chosen_polys is None:
        chosen_polys = plist_a

    mat_idx = face.material_index
    smooth = face.smooth
    vs = list(face.verts)
    uv_layers = list(bm.loops.layers.uv)
    vert_uvs = [{l.vert: l[uv].uv.copy() for l in face.loops} for uv in uv_layers]
    bm.faces.remove(face)

    created = []
    for poly in chosen_polys:
        bvs = tuple(vs[i] for i in poly)
        if len(set(bvs)) == len(bvs):
            nf = bm.faces.new(bvs)
            nf.material_index = mat_idx
            nf.smooth = smooth
            created.append(nf)

    for nf in created:
        for uv, vmap in zip(uv_layers, vert_uvs):
            for l in nf.loops:
                if l.vert in vmap:
                    l[uv].uv = vmap[l.vert]
    return True


def _collapse_grazing_bevel_slivers(bm, min_angle_deg=8.0, max_disp_mm=0.03, mm_per_unit=1000.0, max_passes=6):
    """Merge microscopic grazing bevel-corner sliver triangles while clamping displacement <= `max_disp_mm`.

    Preserves watertightness (never collapses boundary-creating or non-manifold edges) and material borders.
    """
    import bmesh  # noqa: PLC0415
    import numpy as np  # noqa: PLC0415

    max_len = float(max_disp_mm) / max(float(mm_per_unit), 1e-9)
    collapsed_total = 0

    for _ in range(max_passes):
        bm.normal_update()
        candidates = []
        seen_e = set()
        for f in bm.faces:
            if not f.is_valid or len(f.verts) != 3:
                continue
            p = [np.array(tuple(v.co), dtype=np.float64) for v in f.verts]
            e0, e1, e2 = p[1] - p[0], p[2] - p[1], p[0] - p[2]
            l0 = float(np.linalg.norm(e0))
            l1 = float(np.linalg.norm(e1))
            l2 = float(np.linalg.norm(e2))
            longest = max(l0, l1, l2)
            area = 0.5 * float(np.linalg.norm(np.cross(e0, -e2)))
            if area <= 1e-12:
                min_ang = 0.0
                aspect = 1e9
            else:
                aspect = (longest * longest) / (2.0 * area)
                if aspect <= 19.5:
                    continue

                def _ang(u, v, lu, lv):
                    return math.degrees(math.acos(max(-1.0, min(1.0, float(np.dot(u, v)) / max(lu * lv, 1e-24)))))

                min_ang = min(_ang(e0, -e2, l0, l2), _ang(-e0, e1, l0, l1), _ang(-e1, e2, l1, l2))
            if min_ang >= float(min_angle_deg):
                continue

            # Pick the shortest non-boundary edge of this sliver triangle within displacement clamp.
            f_edges = sorted((e for e in f.edges if e.is_valid), key=lambda ed: ed.calc_length())
            for ed in f_edges:
                if ed in seen_e or ed.is_boundary or len(ed.link_faces) != 2:
                    continue
                elen = ed.calc_length()
                if elen > max_len * 2.0:
                    continue
                v0, v1 = ed.verts[0], ed.verts[1]
                if v0.is_boundary or v1.is_boundary:
                    continue
                # Preserve material borders
                mats = {lf.material_index for lf in list(v0.link_faces) + list(v1.link_faces)}
                if len(mats) > 1:
                    continue
                # Link condition: avoid creating non-manifold edges (shared neighbors == 2 for closed 2-manifold)
                n0 = {e.other_vert(v0) for e in v0.link_edges if e != ed}
                n1 = {e.other_vert(v1) for e in v1.link_edges if e != ed}
                if len(n0 & n1) != 2:
                    continue
                seen_e.add(ed)
                candidates.append((elen, ed))
                break

        if not candidates:
            break
        candidates.sort(key=lambda x: x[0])
        batch = []
        used_vs = set()
        for _elen, ed in candidates:
            if not ed.is_valid:
                continue
            v0, v1 = ed.verts[0], ed.verts[1]
            if v0 in used_vs or v1 in used_vs:
                continue
            used_vs.add(v0)
            used_vs.add(v1)
            batch.append(ed)
        if not batch:
            break
        bmesh.ops.collapse(bm, edges=batch, uvs=True)
        collapsed_total += len(batch)

    loose = [v for v in bm.verts if v.is_valid and not v.link_faces]
    if loose:
        bmesh.ops.delete(bm, geom=loose, context="VERTS")
    bm.normal_update()
    return collapsed_total


def collapse_grazing_bevel_slivers(obj, min_angle_deg=8.0, max_disp_mm=0.03, unit_scale="studs", mm_per_unit=None):
    """Public wrapper around `_collapse_grazing_bevel_slivers` on a Blender mesh object."""
    import bmesh  # noqa: PLC0415

    _name, mm_per_u = _resolve_scale(unit_scale=unit_scale, mm_per_unit=mm_per_unit)
    bm = bmesh.new()
    bm.from_mesh(obj.data)
    bm.normal_update()
    collapsed = _collapse_grazing_bevel_slivers(
        bm, min_angle_deg=min_angle_deg, max_disp_mm=max_disp_mm, mm_per_unit=mm_per_u
    )
    bm.to_mesh(obj.data)
    bm.free()
    obj.data.update()
    return {"edges_collapsed": collapsed, "max_disp_mm": float(max_disp_mm)}


def _coarsen_overtessellated_quad_loops(
    bm,
    max_disp_mm=0.035,
    mm_per_unit=1000.0,
    max_cross_turn_deg=22.0,
    max_passes=12,
):
    """Dissolve alternating closed smooth quad loops whose chord error stays <= `max_disp_mm`.

    Ideal for over-tessellated smooth/domed fasteners and recessed-head parts where individual
    quad strips have < 1 deg local dihedral (triggering flat-waste) while spanning gently curved
    shoulders. Sharp feature corners are strictly preserved via `max_cross_turn_deg`.
    """
    import bmesh  # noqa: PLC0415
    import numpy as np  # noqa: PLC0415

    max_disp = float(max_disp_mm) / max(float(mm_per_unit), 1e-9)
    cos_cross = math.cos(math.radians(float(max_cross_turn_deg)))

    def _edge_quad_ok(e):
        if not e.is_valid or e.is_boundary or len(e.link_faces) != 2:
            return False
        if not e.smooth or e.seam:
            return False
        f0, f1 = e.link_faces
        return len(f0.verts) == 4 and len(f1.verts) == 4 and f0.material_index == f1.material_index

    def _vert_disp(v, cross_es):
        va, vb = cross_es[0].other_vert(v), cross_es[1].other_vert(v)
        ab = vb.co - va.co
        l_ab = ab.length
        if l_ab <= 1e-12:
            return 1e9
        t = max(0.0, min(1.0, (v.co - va.co).dot(ab) / (l_ab * l_ab)))
        return (v.co - (va.co + ab * t)).length

    def _trace(seed):
        loop_e = [seed]
        lset = {seed}
        closed = False
        ok = True
        for sv in (seed.verts[1], seed.verts[0]):
            if closed:
                break
            ce, cv = seed, sv
            for _ in range(1024):
                if len(cv.link_edges) != 4 or len(cv.link_faces) != 4:
                    ok = False
                    break
                f0, f1 = ce.link_faces
                cross = [le for le in cv.link_edges if le != ce and (f0 in le.link_faces or f1 in le.link_faces)]
                if len(cross) != 2:
                    ok = False
                    break
                d0 = cross[0].other_vert(cv).co - cv.co
                d1 = cross[1].other_vert(cv).co - cv.co
                if d0.length <= 1e-12 or d1.length <= 1e-12:
                    ok = False
                    break
                if d0.normalized().dot(d1.normalized()) > -cos_cross:
                    ok = False
                    break
                if _vert_disp(cv, cross) > max_disp:
                    ok = False
                    break
                oth = [le for le in cv.link_edges if le != ce and le not in cross]
                if len(oth) != 1:
                    ok = False
                    break
                nxt = oth[0]
                if nxt == seed:
                    closed = True
                    break
                if nxt in lset or not _edge_quad_ok(nxt):
                    ok = False
                    break
                nf0, nf1 = nxt.link_faces
                nc = [le for le in cv.link_edges if le != nxt and (nf0 in le.link_faces or nf1 in le.link_faces)]
                if set(nc) != set(cross):
                    ok = False
                    break
                loop_e.append(nxt)
                lset.add(nxt)
                cv = nxt.other_vert(cv)
                ce = nxt
            if not ok:
                break
        return loop_e if (ok and closed) else None

    total = 0
    for _ in range(max_passes):
        bm.normal_update()
        visited = set()
        touched = set()
        batch = []
        for seed in bm.edges:
            if seed in visited or not _edge_quad_ok(seed):
                continue
            if seed.link_faces[0] in touched or seed.link_faces[1] in touched:
                continue
            lp = _trace(seed)
            if not lp:
                visited.add(seed)
                continue
            visited.update(lp)
            cfaces = set()
            conf = False
            for le in lp:
                for lf in le.link_faces:
                    if lf in touched:
                        conf = True
                        break
                    cfaces.add(lf)
                if conf:
                    break
            if conf:
                continue
            # Per-loop sliver guard
            bad_sliv = False
            for e in lp:
                f0, f1 = e.link_faces
                v0, v1 = e.verts[0], e.verts[1]
                l0 = [l.vert for l in f0.loops]
                l1 = [l.vert for l in f1.loops]
                i0 = l0.index(v0)
                if l0[(i0 + 1) % 4] == v1:
                    a, b = l0[(i0 + 2) % 4], l0[(i0 + 3) % 4]
                    j1 = l1.index(v1)
                    c, d = l1[(j1 + 2) % 4], l1[(j1 + 3) % 4]
                else:
                    i1 = l0.index(v1)
                    a, b = l0[(i1 + 2) % 4], l0[(i1 + 3) % 4]
                    j0 = l1.index(v0)
                    c, d = l1[(j0 + 2) % 4], l1[(j0 + 3) % 4]
                if _quad_is_sliver_3d(np.array([tuple(b.co), tuple(c.co), tuple(d.co), tuple(a.co)], dtype=np.float64)):
                    bad_sliv = True
                    break
            if bad_sliv:
                continue
            touched.update(cfaces)
            batch.extend(lp)
        if not batch:
            break
        ve = [e for e in batch if e.is_valid]
        if not ve:
            break
        bmesh.ops.dissolve_edges(bm, edges=ve, use_verts=True, use_face_split=False)
        total += len(ve)
    bm.normal_update()
    return total


def coarsen_smooth_quad_loops(
    obj,
    max_disp_mm=0.035,
    unit_scale="studs",
    mm_per_unit=None,
    sharp_deg=30.0,
    max_cross_turn_deg=22.0,
    max_passes=12,
):
    """Public wrapper around `_coarsen_overtessellated_quad_loops` on a Blender mesh object."""
    import bmesh  # noqa: PLC0415

    _name, mm_per_u = _resolve_scale(unit_scale=unit_scale, mm_per_unit=mm_per_unit)
    bm = bmesh.new()
    bm.from_mesh(obj.data)
    bm.normal_update()
    _mark_sharp_and_seams(bm, sharp_deg=sharp_deg)
    dissolved = _coarsen_overtessellated_quad_loops(
        bm,
        max_disp_mm=max_disp_mm,
        mm_per_unit=mm_per_u,
        max_cross_turn_deg=max_cross_turn_deg,
        max_passes=max_passes,
    )
    _mark_sharp_and_seams(bm, sharp_deg=sharp_deg)
    bm.to_mesh(obj.data)
    bm.free()
    obj.data.update()
    return {"edges_dissolved": dissolved, "max_disp_mm": float(max_disp_mm)}


def _fix_ngons_and_slivers(bm, angle_deg=1.0, min_edge=1e-4):
    """Eliminate n-gons (> 4 verts) and clean degenerate/sliver artifacts in `bm`."""
    import bmesh  # noqa: PLC0415

    bmesh.ops.dissolve_degenerate(bm, dist=min_edge, edges=bm.edges[:])
    bm.normal_update()

    for f in [f for f in bm.faces if f.is_valid and len(f.verts) >= 6]:
        _quad_fill_convex_cap(bm, f)
    bm.normal_update()

    ngons = [f for f in bm.faces if f.is_valid and len(f.verts) > 4]
    if ngons:
        bmesh.ops.connect_verts_concave(bm, faces=ngons)
        bm.normal_update()

    ngons = [f for f in bm.faces if f.is_valid and len(f.verts) > 4]
    if ngons:
        res = bmesh.ops.triangulate(bm, faces=ngons, quad_method="BEAUTY", ngon_method="BEAUTY")
        new_tris = [f for f in res.get("faces", []) if f.is_valid and len(f.verts) == 3]
        if new_tris:
            tri_set = set(new_tris)
            flat_edges = [
                e
                for e in bm.edges
                if e.is_valid
                and e.smooth
                and not e.seam
                and len(e.link_faces) == 2
                and e.link_faces[0] in tri_set
                and e.link_faces[1] in tri_set
            ]
            if flat_edges:
                bmesh.ops.beautify_fill(
                    bm, faces=new_tris, edges=flat_edges, use_restrict_tag=False, method="ANGLE"
                )
            new_tris = [f for f in bm.faces if f.is_valid and len(f.verts) == 3]
            bmesh.ops.join_triangles(
                bm,
                faces=new_tris,
                cmp_seam=True,
                cmp_sharp=True,
                cmp_uvs=True,
                cmp_vcols=False,
                cmp_materials=True,
                angle_face_threshold=math.radians(max(2.0, angle_deg * 2.0)),
                angle_shape_threshold=math.radians(40.0),
            )

    # Safety pass: triangulate any stubborn n-gon still left.
    bm.normal_update()
    leftover = [f for f in bm.faces if f.is_valid and len(f.verts) > 4]
    if leftover:
        bmesh.ops.triangulate(bm, faces=leftover, quad_method="BEAUTY", ngon_method="BEAUTY")

    # Collapse ultra-short interior non-sharp/non-seam edges that form degenerate slivers.
    bm.edges.ensure_lookup_table()
    tiny_edges = [
        e
        for e in bm.edges
        if e.is_valid
        and not e.is_boundary
        and e.smooth
        and not e.seam
        and e.calc_length() < min_edge
    ]
    if tiny_edges:
        bmesh.ops.collapse(bm, edges=tiny_edges, uvs=True)

    # Remove loose vertices/edges.
    loose_verts = [v for v in bm.verts if v.is_valid and not v.link_faces]
    if loose_verts:
        bmesh.ops.delete(bm, geom=loose_verts, context="VERTS")
    bm.normal_update()


def cull_occluded_faces(obj, ray_dirs=24, grazing=8, eps=1e-4):
    """Remove strictly occluded/buried internal faces between overlapping sub-parts."""
    import bmesh  # noqa: PLC0415
    from mathutils.bvhtree import BVHTree  # noqa: PLC0415

    bm = bmesh.new()
    bm.from_mesh(obj.data)
    bm.verts.ensure_lookup_table()
    bm.faces.ensure_lookup_table()
    if not bm.faces:
        bm.free()
        return 0

    bvh = BVHTree.FromBMesh(bm, epsilon=1e-6)
    diag = max(obj.dimensions.length, 1e-3)
    offset = max(float(eps), diag * 1e-5)

    occluded = []
    for f in bm.faces:
        n = f.normal
        if n.length <= 1e-8:
            occluded.append(f)
            continue
        n = n.normalized()
        center = f.calc_center_median()
        # Sample centroid + inset points near vertices so partially exposed faces are preserved.
        samples = [center] + [center.lerp(v.co, 0.75) for v in f.verts[:6]]
        dirs = rbx_topology.directions(tuple(n), count=ray_dirs, grazing=grazing)

        exposed = False
        for pt in samples:
            origin = pt + n * offset
            for d in dirs:
                from mathutils import Vector  # noqa: PLC0415

                dv = Vector((float(d[0]), float(d[1]), float(d[2])))
                loc, _hn, hit_idx, _dist = bvh.ray_cast(origin, dv)
                if hit_idx == f.index and loc is not None:
                    loc, _hn, hit_idx, _dist = bvh.ray_cast(loc + dv * offset, dv)
                if loc is None:
                    exposed = True
                    break
            if exposed:
                break
        if not exposed:
            occluded.append(f)

    removed = len(occluded)
    if occluded:
        bmesh.ops.delete(bm, geom=occluded, context="FACES")
        loose = [v for v in bm.verts if v.is_valid and not v.link_faces]
        if loose:
            bmesh.ops.delete(bm, geom=loose, context="VERTS")
        bm.normal_update()
        bm.to_mesh(obj.data)
        obj.data.update()
    bm.free()
    return removed


def _trace_quad_ring(start_edge):
    """Trace a closed smooth quad loop starting at `start_edge` -> list of edges or None."""
    if not start_edge.smooth or len(start_edge.link_faces) != 2:
        return None
    if any(len(f.verts) != 4 for f in start_edge.link_faces):
        return None

    # Walk across opposite edges of quads in one direction.
    ring = [start_edge]
    seen = {start_edge}
    cur_edge = start_edge
    cur_face = start_edge.link_faces[0]
    for _ in range(512):
        # Find the edge opposite `cur_edge` in quad `cur_face`.
        opp = None
        for l in cur_face.loops:
            if l.edge == cur_edge:
                opp = l.link_loop_next.link_loop_next.edge
                break
        if opp is None:
            return None
        if opp == start_edge:
            return ring
        if opp in seen or not opp.smooth or len(opp.link_faces) != 2:
            return None
        f0, f1 = opp.link_faces[0], opp.link_faces[1]
        if len(f0.verts) != 4 or len(f1.verts) != 4:
            return None
        next_face = f1 if f0 == cur_face else f0
        ring.append(opp)
        seen.add(opp)
        cur_edge = opp
        cur_face = next_face
    return None


def _is_circular_edge_loop(edges):
    """Check if an ordered closed edge loop forms a circle -> (center, radius, axis) or None."""
    from mathutils import Vector  # noqa: PLC0415

    # Extract ordered loop vertices along the circumferential direction.
    # Note: `_trace_quad_ring` walks across longitudinal quad ribs, so `edges` are longitudinal edges!
    # The circumferential ring vertices are the two boundary loops of that quad band.
    if len(edges) < 8:
        return None
    loop_a = []
    loop_b = []
    for e in edges:
        v0, v1 = e.verts[0], e.verts[1]
        if not loop_a:
            loop_a.append(v0)
            loop_b.append(v1)
        else:
            prev_a = loop_a[-1]
            if (v0.co - prev_a.co).length <= (v1.co - prev_a.co).length:
                loop_a.append(v0)
                loop_b.append(v1)
            else:
                loop_a.append(v1)
                loop_b.append(v0)

    pts = [v.co for v in loop_a]
    center = sum(pts, Vector((0.0, 0.0, 0.0))) / len(pts)
    radii = [(p - center).length for p in pts]
    mean_r = sum(radii) / len(radii)
    if mean_r <= 1e-6:
        return None
    if max(abs(r - mean_r) for r in radii) > 0.03 * mean_r:
        return None

    # Check ring points lie in a single plane perpendicular to cylinder axis.
    axis = (loop_b[0].co - loop_a[0].co)
    if axis.length <= 1e-6:
        return None
    axis.normalize()
    plane_err = max(abs((p - center).dot(axis)) for p in pts)
    if plane_err > 0.05 * mean_r:
        return None
    return center, mean_r, axis


def step_cylinder_segments(obj, min_segs=8, max_segs=32, unit_scale="studs", mm_per_unit=None):
    """Reduce over-tessellated cylinders cleanly by dissolving alternating longitudinal loops."""
    import bmesh  # noqa: PLC0415

    scale_name, mm_per_u = _resolve_scale(unit_scale=unit_scale, mm_per_unit=mm_per_unit)
    bm = bmesh.new()
    bm.from_mesh(obj.data)
    bm.verts.ensure_lookup_table()
    bm.edges.ensure_lookup_table()
    bm.faces.ensure_lookup_table()

    # First merge coplanar cap triangle fans into single cap faces so rim verts become valence-3
    # during longitudinal loop dissolution (prevents T-verts on caps).
    cap_edges = [
        e
        for e in bm.edges
        if e.is_valid
        and e.smooth
        and not e.seam
        and not e.is_boundary
        and len(e.link_faces) == 2
        and len(e.link_faces[0].verts) == 3
        and len(e.link_faces[1].verts) == 3
        and e.link_faces[0].material_index == e.link_faces[1].material_index
        and e.link_faces[0].normal.dot(e.link_faces[1].normal) >= math.cos(math.radians(1.0))
    ]
    if cap_edges:
        bmesh.ops.dissolve_edges(bm, edges=cap_edges, use_verts=True, use_face_split=False)
        bm.normal_update()

    visited_edges = set()
    cylinders_stepped = 0
    edges_dissolved = 0

    for seed in bm.edges[:]:
        if not seed.is_valid or seed in visited_edges:
            continue
        ring = _trace_quad_ring(seed)
        if not ring:
            continue
        for e in ring:
            visited_edges.add(e)
        circ = _is_circular_edge_loop(ring)
        if circ is None:
            continue
        _center, radius, _axis = circ
        n_segs = len(ring)
        target = target_cylinder_segments(
            radius, min_segs=min_segs, max_segs=max_segs, unit_scale=scale_name, mm_per_unit=mm_per_u
        )
        if n_segs <= target or n_segs - target < 4:
            continue

        # Pick evenly spaced longitudinal ribs to KEEP, dissolve the rest.
        keep_indices = {int(round(k * n_segs / target)) % n_segs for k in range(target)}
        # Walk each dissolved longitudinal rib through stacked quad rings along the cylinder axis.
        dissolve_set = set()
        for idx, rib in enumerate(ring):
            if idx in keep_indices:
                continue
            dissolve_set.add(rib)
            for end_vert in (rib.verts[0], rib.verts[1]):
                cur_v = end_vert
                cur_e = rib
                for _ in range(128):
                    # Continue along longitudinal edge (valence-4 vertex on stacked cylinder rings).
                    if len(cur_v.link_edges) != 4:
                        break
                    nxt_e = None
                    d_cur = (cur_e.verts[1].co - cur_e.verts[0].co).normalized()
                    for cand in cur_v.link_edges:
                        if cand == cur_e:
                            continue
                        d_c = (cand.verts[1].co - cand.verts[0].co).normalized()
                        if abs(d_cur.dot(d_c)) > 0.98:
                            nxt_e = cand
                            break
                    if nxt_e is None or nxt_e in dissolve_set:
                        break
                    dissolve_set.add(nxt_e)
                    cur_v = nxt_e.other_vert(cur_v)
                    cur_e = nxt_e

        valid_dissolve = [e for e in dissolve_set if e.is_valid]
        if valid_dissolve:
            bmesh.ops.dissolve_edges(bm, edges=valid_dissolve, use_verts=True, use_face_split=False)
            cylinders_stepped += 1
            edges_dissolved += len(valid_dissolve)

    if edges_dissolved or cap_edges:
        diag = max(obj.dimensions.length, 1e-4)
        _fix_ngons_and_slivers(bm, angle_deg=1.0, min_edge=min(1e-5, diag * 1e-4))
        bm.to_mesh(obj.data)
        obj.data.update()
    bm.free()
    return {"cylinders_stepped": cylinders_stepped, "edges_dissolved": edges_dissolved}


def _flat_interior_verts(bm, angle_deg=1.0, preserve_uvs=True):
    """Return redundant coplanar interior vertices not on boundaries, sharp edges, seams, or UV/material borders."""
    cos_lim = math.cos(math.radians(float(angle_deg)))
    uv_layers = list(bm.loops.layers.uv) if preserve_uvs else []
    flat_vs = []
    for v in bm.verts:
        if not v.is_valid or v.is_boundary or len(v.link_faces) < 3 or len(v.link_edges) != len(v.link_faces):
            continue
        if any((not e.smooth) or e.seam for e in v.link_edges):
            continue
        if len({f.material_index for f in v.link_faces}) != 1:
            continue
        n0 = v.link_faces[0].normal
        if n0.length < 0.5 or any(f.normal.dot(n0) < cos_lim for f in v.link_faces):
            continue
        uv_ok = True
        for uv in uv_layers:
            for e in v.link_edges:
                if len(e.link_faces) == 2:
                    f0, f1 = e.link_faces
                    u0 = {l.vert.index: l[uv].uv for l in f0.loops if l.vert in e.verts}
                    u1 = {l.vert.index: l[uv].uv for l in f1.loops if l.vert in e.verts}
                    if any((u0[k] - u1[k]).length > 1e-4 for k in u0 if k in u1):
                        uv_ok = False
                        break
            if not uv_ok:
                break
        if uv_ok:
            flat_vs.append(v)
    return flat_vs


# ---------------------------------------------------------------------------
# Wave B1 / v3: Rail-aligned bevel end-cap loops & tangential quad-flow relax
# ---------------------------------------------------------------------------


def _dp_align_parallel_rails_2d(pts_2d, loop_ids):
    """Fill a convex/monotone 2D CCW sub-polygon with orthogonal rail-aligned quad strips via DP.

    Splits the loop into two monotonic chains along the dominant rail axis (U or V) and aligns
    opposite rail vertices into straight orthogonal rungs (eliminating diagonal fan spokes).
    Returns list of local index tuples (3 or 4 verts each, CCW) or None if invalid.
    """
    import numpy as np  # noqa: PLC0415

    n = len(loop_ids)
    if n < 3:
        return None
    if n == 3:
        return [(loop_ids[0], loop_ids[1], loop_ids[2])]
    if n == 4:
        return [(loop_ids[0], loop_ids[1], loop_ids[2], loop_ids[3])]

    p = np.array([pts_2d[i] for i in loop_ids], dtype=np.float64)

    def _area2(a, b, c):
        return float((b[0] - a[0]) * (c[1] - a[1]) - (b[1] - a[1]) * (c[0] - a[0]))

    def _try_axis(axis_idx):
        # Project along axis_idx (0 = U, 1 = V); orthogonal axis is 1 - axis_idx
        orth_idx = 1 - axis_idx
        u_vals = p[:, axis_idx]
        v_vals = p[:, orth_idx]
        u_span = float(u_vals.max() - u_vals.min())
        v_span = float(v_vals.max() - v_vals.min())
        if u_span <= 1e-12 or v_span <= 1e-12:
            return None

        # Pick single leftmost & rightmost anchors so bot (CCW) and top (CW) cover ALL n vertices
        # (including any intermediate vertices along vertical end-edges!).
        u_min = float(u_vals.min())
        u_max = float(u_vals.max())
        eps_u = max(u_span * 1e-4, 1e-9)
        left_cands = [i for i in range(n) if u_vals[i] <= u_min + eps_u]
        right_cands = [i for i in range(n) if u_vals[i] >= u_max - eps_u]
        # Prefer pure 2-corner vertical end if left/right edges have only 2 endpoints, else single anchor
        i_bl = min(left_cands, key=lambda i: v_vals[i]) if axis_idx == 0 else max(left_cands, key=lambda i: v_vals[i])
        i_tl = max(left_cands, key=lambda i: v_vals[i]) if axis_idx == 0 else min(left_cands, key=lambda i: v_vals[i])
        i_br = min(right_cands, key=lambda i: v_vals[i]) if axis_idx == 0 else max(right_cands, key=lambda i: v_vals[i])
        i_tr = max(right_cands, key=lambda i: v_vals[i]) if axis_idx == 0 else min(right_cands, key=lambda i: v_vals[i])

        # Check if left/right vertical ends are single direct edges (2 endpoints only); otherwise use shared anchor
        if len(left_cands) > 2 or ((i_bl - 1) % n != i_tl and (i_tl - 1) % n != i_bl):
            i_tl = i_bl
        if len(right_cands) > 2 or ((i_br + 1) % n != i_tr and (i_tr + 1) % n != i_br):
            i_tr = i_br

        # Walk CCW from i_bl -> i_br for bottom chain
        bot = [i_bl]
        cur = i_bl
        for _ in range(n):
            if cur == i_br:
                break
            cur = (cur + 1) % n
            bot.append(cur)
        if bot[-1] != i_br:
            return None

        # Walk CW from i_tl -> i_tr for top chain (same left->right direction!)
        top = [i_tl]
        cur = i_tl
        for _ in range(n):
            if cur == i_tr:
                break
            cur = (cur - 1) % n
            top.append(cur)
        if top[-1] != i_tr:
            return None

        covered = set(bot) | set(top)
        if len(covered) != n:
            return None
        # Check monotonic non-decreasing along u_vals (allow tiny jitter <= 2% of span)
        tol_mono = u_span * 0.02 + 1e-9
        if any(u_vals[bot[k + 1]] < u_vals[bot[k]] - tol_mono for k in range(len(bot) - 1)):
            return None
        if any(u_vals[top[k + 1]] < u_vals[top[k]] - tol_mono for k in range(len(top) - 1)):
            return None

        nb, nt = len(bot), len(top)
        INF = 1e18
        dp = [[INF] * nt for _ in range(nb)]
        prev = [[None] * nt for _ in range(nb)]

        def _rung_cost(ib, it):
            pb = p[bot[ib]]
            pt = p[top[it]]
            du = abs(float(pb[axis_idx] - pt[axis_idx]))
            dv = abs(float(pb[orth_idx] - pt[orth_idx]))
            if dv <= 1e-12:
                return 10.0
            # Strongly reward vertical/orthogonal rungs (du / dv -> 0)
            return (du / dv) ** 2

        def _tri_ok(a, b, c):
            ar = _area2(a, b, c)
            if ar <= 1e-12:
                return False, 0.0
            e0, e1, e2 = b - a, c - b, a - c
            l0, l1, l2 = float(np.linalg.norm(e0)), float(np.linalg.norm(e1)), float(np.linalg.norm(e2))
            if l0 <= 1e-12 or l1 <= 1e-12 or l2 <= 1e-12:
                return False, 0.0
            longest = max(l0, l1, l2)
            aspect = (longest * longest) / max(ar, 1e-24)
            if aspect > 19.0:
                a0 = math.degrees(math.acos(max(-1.0, min(1.0, float(np.dot(e0, -e2)) / (l0 * l2)))))
                a1 = math.degrees(math.acos(max(-1.0, min(1.0, float(np.dot(-e0, e1)) / (l0 * l1)))))
                a2 = math.degrees(math.acos(max(-1.0, min(1.0, float(np.dot(-e1, e2)) / (l1 * l2)))))
                if min(a0, a1, a2) < 8.5:
                    return False, 0.0
            return True, 0.0

        def _quad_ok(a, b, c, d):
            # Strict CCW convexity + healthy non-sliver angles (matches topo_audit sliver gate!)
            q = (a, b, c, d)
            for k in range(4):
                if _area2(q[(k - 1) % 4], q[k], q[(k + 1) % 4]) <= 1e-12:
                    return False, 0.0
            ang_pen = 0.0
            all_rect = True
            cos_50 = math.cos(math.radians(50.0))
            for k in range(4):
                e1 = q[(k - 1) % 4] - q[k]
                e2 = q[(k + 1) % 4] - q[k]
                l1 = float(np.linalg.norm(e1))
                l2 = float(np.linalg.norm(e2))
                if l1 <= 1e-12 or l2 <= 1e-12:
                    return False, 0.0
                c_a = abs(float(np.dot(e1, e2)) / (l1 * l2))
                if c_a > 0.985:
                    return False, 0.0
                if c_a > cos_50:
                    all_rect = False
                ang_pen += c_a * c_a
            if not all_rect:
                # Verify neither fanned triangle is a sliver
                ok1, _ = _tri_ok(a, b, c)
                ok2, _ = _tri_ok(a, c, d)
                if not (ok1 and ok2):
                    return False, 0.0
            return True, ang_pen

        # Initialize start state: handle both distinct vertical end edge (bot[0] != top[0])
        # and shared left apex (bot[0] == top[0], e.g. chamfered/subdivided left end!)
        if bot[0] != top[0]:
            dp[0][0] = 0.0
        else:
            # Shared apex bot[0] == top[0]: emit initial corner tri (bot[0], bot[1], top[1])
            # or corner quad (bot[0], bot[1], top[2], top[1]) / (bot[0], bot[1], bot[2], top[1])
            if nb >= 2 and nt >= 2:
                t_pts = (p[bot[0]], p[bot[1]], p[top[1]]) if axis_idx == 0 else (p[bot[0]], p[top[1]], p[bot[1]])
                ok_t, _ = _tri_ok(*t_pts)
                if ok_t:
                    dp[1][1] = 0.8 + _rung_cost(1, 1)
                    prev[1][1] = (0, 0, "INIT_T")
            if nb >= 2 and nt >= 3 and len({bot[0], bot[1], top[2], top[1]}) == 4:
                q_pts = (p[bot[0]], p[bot[1]], p[top[2]], p[top[1]]) if axis_idx == 0 else (p[bot[0]], p[top[1]], p[top[2]], p[bot[1]])
                ok_q, ap = _quad_ok(*q_pts)
                if ok_q:
                    dp[1][2] = 0.35 * ap + _rung_cost(1, 2)
                    prev[1][2] = (0, 0, "INIT_QT")
            if nb >= 3 and nt >= 2 and len({bot[0], bot[1], bot[2], top[1]}) == 4:
                q_pts = (p[bot[0]], p[bot[1]], p[bot[2]], p[top[1]]) if axis_idx == 0 else (p[bot[0]], p[top[1]], p[bot[2]], p[bot[1]])
                ok_q, ap = _quad_ok(*q_pts)
                if ok_q:
                    dp[2][1] = 0.35 * ap + _rung_cost(2, 1)
                    prev[2][1] = (0, 0, "INIT_QB")

        end_shared = (bot[nb - 1] == top[nt - 1])
        i_lim = nb - 1 if end_shared else nb
        j_lim = nt - 1 if end_shared else nt

        for i in range(i_lim):
            for j in range(j_lim):
                cur_c = dp[i][j]
                if cur_c >= INF * 0.5:
                    continue
                # Transition 1: Quad (i, j) -> (i+1, j+1)
                if i + 1 < i_lim and j + 1 < j_lim:
                    b0, b1 = bot[i], bot[i + 1]
                    t0, t1 = top[j], top[j + 1]
                    if len({b0, b1, t1, t0}) == 4:
                        q_pts = (p[b0], p[b1], p[t1], p[t0]) if axis_idx == 0 else (p[t0], p[t1], p[b1], p[b0])
                        ok, apen = _quad_ok(*q_pts)
                        if ok:
                            nc = cur_c + _rung_cost(i + 1, j + 1) + 0.35 * apen
                            if nc < dp[i + 1][j + 1]:
                                dp[i + 1][j + 1] = nc
                                prev[i + 1][j + 1] = (i, j, "Q")
                # Transition 2: Bottom-advance tri (i, j) -> (i+1, j)
                if i + 1 < i_lim:
                    b0, b1, t0 = bot[i], bot[i + 1], top[j]
                    if len({b0, b1, t0}) == 3:
                        t_pts = (p[b0], p[b1], p[t0]) if axis_idx == 0 else (p[t0], p[b1], p[b0])
                        ok, _ = _tri_ok(*t_pts)
                        if ok:
                            nc = cur_c + 1.8 + _rung_cost(i + 1, j)
                            if nc < dp[i + 1][j]:
                                dp[i + 1][j] = nc
                                prev[i + 1][j] = (i, j, "B")
                # Transition 3: Top-advance tri (i, j) -> (i, j+1)
                if j + 1 < j_lim:
                    b0, t0, t1 = bot[i], top[j], top[j + 1]
                    if len({b0, t0, t1}) == 3:
                        t_pts = (p[b0], p[t1], p[t0]) if axis_idx == 0 else (p[t0], p[t1], p[b0])
                        ok, _ = _tri_ok(*t_pts)
                        if ok:
                            nc = cur_c + 1.8 + _rung_cost(i, j + 1)
                            if nc < dp[i][j + 1]:
                                dp[i][j + 1] = nc
                                prev[i][j + 1] = (i, j, "T")

        # Handle closing face at shared right apex bot[nb-1] == top[nt-1]
        if end_shared:
            apex = bot[nb - 1]
            # Close from (nb-2, nt-2) via tri, or (nb-3, nt-2) / (nb-2, nt-3) via quad
            if nb >= 2 and nt >= 2 and dp[nb - 2][nt - 2] < INF * 0.5:
                t_pts = (p[bot[nb - 2]], p[apex], p[top[nt - 2]]) if axis_idx == 0 else (p[top[nt - 2]], p[apex], p[bot[nb - 2]])
                ok_t, _ = _tri_ok(*t_pts)
                if ok_t:
                    nc = dp[nb - 2][nt - 2] + 0.8
                    if nc < dp[nb - 1][nt - 1]:
                        dp[nb - 1][nt - 1] = nc
                        prev[nb - 1][nt - 1] = (nb - 2, nt - 2, "END_T")
            if nb >= 3 and nt >= 2 and dp[nb - 3][nt - 2] < INF * 0.5:
                q_pts = (p[bot[nb - 3]], p[bot[nb - 2]], p[apex], p[top[nt - 2]]) if axis_idx == 0 else (p[top[nt - 2]], p[apex], p[bot[nb - 2]], p[bot[nb - 3]])
                ok_q, ap = _quad_ok(*q_pts)
                if ok_q:
                    nc = dp[nb - 3][nt - 2] + 0.35 * ap
                    if nc < dp[nb - 1][nt - 1]:
                        dp[nb - 1][nt - 1] = nc
                        prev[nb - 1][nt - 1] = (nb - 3, nt - 2, "END_QB")
            if nb >= 2 and nt >= 3 and dp[nb - 2][nt - 3] < INF * 0.5:
                q_pts = (p[bot[nb - 2]], p[apex], p[top[nt - 2]], p[top[nt - 3]]) if axis_idx == 0 else (p[top[nt - 3]], p[top[nt - 2]], p[apex], p[bot[nb - 2]])
                ok_q, ap = _quad_ok(*q_pts)
                if ok_q:
                    nc = dp[nb - 2][nt - 3] + 0.35 * ap
                    if nc < dp[nb - 1][nt - 1]:
                        dp[nb - 1][nt - 1] = nc
                        prev[nb - 1][nt - 1] = (nb - 2, nt - 3, "END_QT")

        if dp[nb - 1][nt - 1] >= INF * 0.5:
            return None

        # Backtrack faces
        faces = []
        ci, cj = nb - 1, nt - 1
        while (ci, cj) != (0, 0):
            pi, pj, kind = prev[ci][cj]
            if kind == "Q":
                verts = (bot[pi], bot[ci], top[cj], top[pj]) if axis_idx == 0 else (top[pj], top[cj], bot[ci], bot[pi])
            elif kind == "B":
                verts = (bot[pi], bot[ci], top[pj]) if axis_idx == 0 else (top[pj], bot[ci], bot[pi])
            elif kind == "T":
                verts = (bot[pi], top[cj], top[pj]) if axis_idx == 0 else (top[pj], top[cj], bot[pi])
            elif kind == "INIT_T":
                verts = (bot[0], bot[1], top[1]) if axis_idx == 0 else (bot[0], top[1], bot[1])
            elif kind == "INIT_QT":
                verts = (bot[0], bot[1], top[2], top[1]) if axis_idx == 0 else (bot[0], top[1], top[2], bot[1])
            elif kind == "INIT_QB":
                verts = (bot[0], bot[1], bot[2], top[1]) if axis_idx == 0 else (bot[0], top[1], bot[2], bot[1])
            elif kind == "END_T":
                verts = (bot[pi], bot[ci], top[pj]) if axis_idx == 0 else (top[pj], bot[ci], bot[pi])
            elif kind == "END_QB":
                verts = (bot[pi], bot[pi + 1], bot[ci], top[pj]) if axis_idx == 0 else (top[pj], bot[ci], bot[pi + 1], bot[pi])
            else:  # END_QT
                verts = (bot[pi], bot[ci], top[pj + 1], top[pj]) if axis_idx == 0 else (top[pj], top[pj + 1], bot[ci], bot[pi])
            faces.append(tuple(loop_ids[k] for k in verts))
            ci, cj = pi, pj
        faces.reverse()
        return dp[nb - 1][nt - 1], faces

    best = None
    for ax in (0, 1):
        res = _try_axis(ax)
        if res is not None:
            sc, flist = res
            if best is None or sc < best[0]:
                best = (sc, flist)
    return best[1] if best is not None else None


def _ear_clip_max_min_angle(loop_ids, pts_map):
    """Collinear-safe max-min-angle ear clipping in 2D (prevents needle slivers on subdivided straight edges)."""
    import numpy as np  # noqa: PLC0415

    rem = list(loop_ids)
    tris_out = []

    def _cr(a, b, c):
        return float((b[0] - a[0]) * (c[1] - a[1]) - (b[1] - a[1]) * (c[0] - a[0]))

    def _in(pt, a, b, c):
        return _cr(a, b, pt) >= -1e-12 and _cr(b, c, pt) >= -1e-12 and _cr(c, a, pt) >= -1e-12

    def _ma(a, b, c):
        u, v, w = b - a, c - b, a - c
        lu, lv, lw = float(np.linalg.norm(u)), float(np.linalg.norm(v)), float(np.linalg.norm(w))
        if lu <= 1e-12 or lv <= 1e-12 or lw <= 1e-12:
            return 0.0
        return min(
            math.degrees(math.acos(max(-1.0, min(1.0, float(np.dot(u, -w)) / (lu * lw))))),
            math.degrees(math.acos(max(-1.0, min(1.0, float(np.dot(-u, v)) / (lu * lv))))),
            math.degrees(math.acos(max(-1.0, min(1.0, float(np.dot(-v, w)) / (lv * lw))))),
        )

    while len(rem) > 3:
        m = len(rem)
        bi = -1
        bsc = -1.0
        for i in range(m):
            ia, ib, ic = rem[(i - 1) % m], rem[i], rem[(i + 1) % m]
            pa, pb, pc = pts_map[ia], pts_map[ib], pts_map[ic]
            if _cr(pa, pb, pc) <= 1e-12:
                continue
            if any(rem[j] not in (ia, ib, ic) and _in(pts_map[rem[j]], pa, pb, pc) for j in range(m)):
                continue
            sc = _ma(pa, pb, pc)
            if sc > bsc:
                bsc = sc
                bi = i
        if bi < 0:
            return []
        ia, ib, ic = rem[(bi - 1) % m], rem[bi], rem[(bi + 1) % m]
        tris_out.append((ia, ib, ic))
        rem.pop(bi)
    if len(rem) == 3 and _cr(pts_map[rem[0]], pts_map[rem[1]], pts_map[rem[2]]) > 1e-12:
        tris_out.append((rem[0], rem[1], rem[2]))
    return tris_out if len(tris_out) == len(loop_ids) - 2 else []


def _build_parallel_rail_cap_2d(pts_2d):
    """Build straight orthogonal rail-aligned quad strips on a convex/beveled-corner 2D CCW rail cap,
    handling subdivided short ends via clean 3-to-1 / 2-to-1 quad step-downs confined to the end bands.

    Eliminates giant radial fan spokes on long beveled heatsink fins/top caps where opposite long rails
    have matching rungs and short ends have collinear subdivisions (e.g. 36 x 15 beveled top face).
    Returns (verts_2d_list, faces_list) or None if the polygon is not a rail-bounded strip.
    """
    import numpy as np  # noqa: PLC0415
    import topo_holes as _th  # noqa: PLC0415

    p = np.asarray(pts_2d, dtype=np.float64).reshape(-1, 2)
    n = len(p)
    if n < 8:
        return None

    ext = p.max(axis=0) - p.min(axis=0)
    if min(ext[0], ext[1]) <= 1e-9:
        return None
    # Choose dominant long axis (0 = U, 1 = V)
    axis = 0 if ext[0] >= ext[1] else 1
    orth = 1 - axis
    u_all = p[:, axis]
    v_all = p[:, orth]
    u_min, u_max = float(u_all.min()), float(u_all.max())
    v_min, v_max = float(v_all.min()), float(v_all.max())
    u_span = u_max - u_min
    v_span = v_max - v_min
    if u_span < v_span * 1.15:
        return None

    # Find vertices lying along the bottom rail (v ≈ v_min) and top rail (v ≈ v_max)
    v_tol = max(v_span * 0.03, 1e-7)
    bot_rail = sorted([i for i in range(n) if v_all[i] <= v_min + v_tol], key=lambda i: float(u_all[i]))
    top_rail = sorted([i for i in range(n) if v_all[i] >= v_max - v_tol], key=lambda i: float(u_all[i]))
    if len(bot_rail) < 4 or len(top_rail) < 4:
        return None

    # Verify bot_rail and top_rail are contiguous boundary chains (no concave notch cutting into the middle body!)
    def _is_contiguous_chain(chain_idxs):
        for k in range(len(chain_idxs) - 1):
            a, b = chain_idxs[k], chain_idxs[k + 1]
            if (a + 1) % n != b and (b + 1) % n != a:
                return False
        return True

    if not (_is_contiguous_chain(bot_rail) and _is_contiguous_chain(top_rail)):
        return None

    # Identify strictly interior main-body rungs: pick safe left/right cut indices so all left-end
    # vertices (including 45-deg chamfers!) lie strictly left of u_cut_L and right-end strictly right of u_cut_R.
    b_start_u = float(u_all[bot_rail[0]])
    t_start_u = float(u_all[top_rail[0]])
    b_end_u = float(u_all[bot_rail[-1]])
    t_end_u = float(u_all[top_rail[-1]])
    left_cut_min = max(b_start_u, t_start_u) + u_span * 0.015
    right_cut_max = min(b_end_u, t_end_u) - u_span * 0.015
    if right_cut_max <= left_cut_min + u_span * 0.20:
        return None

    # Try pad_in = 1, 2, 3 rungs inward from subdivided short ends until 0 slivers!
    def _ccw_dist(va, vb):
        return (vb - va) % n

    def _try_pad(pad_in):
        ib_L = next((k for k, vi in enumerate(bot_rail) if u_all[vi] >= left_cut_min), None)
        it_L = next((k for k, vi in enumerate(top_rail) if u_all[vi] >= left_cut_min), None)
        ib_R = next((k for k in range(len(bot_rail) - 1, -1, -1) if u_all[bot_rail[k]] <= right_cut_max), None)
        it_R = next((k for k in range(len(top_rail) - 1, -1, -1) if u_all[top_rail[k]] <= right_cut_max), None)
        if None in (ib_L, it_L, ib_R, it_R) or ib_R <= ib_L + 1 or it_R <= it_L + 1:
            return None
        if _ccw_dist(top_rail[it_L], bot_rail[ib_L]) >= 5 and ib_L + pad_in + 1 < ib_R:
            ib_L += pad_in
        if _ccw_dist(bot_rail[ib_R], top_rail[it_R]) >= 5 and ib_R - pad_in - 1 > ib_L:
            ib_R -= pad_in
        it_L = min(range(len(top_rail)), key=lambda k: abs(float(u_all[top_rail[k]] - u_all[bot_rail[ib_L]])))
        it_R = min(range(len(top_rail)), key=lambda k: abs(float(u_all[top_rail[k]] - u_all[bot_rail[ib_R]])))
        if it_R <= it_L + 1:
            return None
        u_body_L = max(float(u_all[bot_rail[ib_L]]), float(u_all[top_rail[it_L]]))
        u_body_R = min(float(u_all[bot_rail[ib_R]]), float(u_all[top_rail[it_R]]))
        rail_set = set(bot_rail) | set(top_rail)
        if any((i not in rail_set) and (u_body_L < float(u_all[i]) < u_body_R) for i in range(n)):
            return None

        b_mid = bot_rail[ib_L : ib_R + 1]
        t_mid = top_rail[it_L : it_R + 1]
        mid_loop = list(b_mid) + list(reversed(t_mid))
        if _th._signed_area_2d(p[mid_loop]) < 0.0:
            mid_loop.reverse()
        mid_faces = _dp_align_parallel_rails_2d(p, mid_loop)
        if not mid_faces:
            return None

        verts_out = [pt.copy() for pt in p]
        faces_out = list(mid_faces)

        def _fill_end_band(v_start, v_end):
            chain = [v_start]
            cur = v_start
            for _ in range(n + 2):
                if cur == v_end:
                    break
                cur = (cur + 1) % n
                chain.append(cur)
            if chain[-1] != v_end or len(chain) < 3:
                return False
            if len(chain) == 3:
                faces_out.append((chain[0], chain[1], chain[2]))
                return True
            if len(chain) == 4:
                faces_out.append((chain[0], chain[1], chain[2], chain[3]))
                return True
            dp_end = _dp_align_parallel_rails_2d(p, chain)
            if dp_end is not None:
                faces_out.extend(dp_end)
                return True
            pmap_end = {i: p[i] for i in chain}
            tris_end = _ear_clip_max_min_angle(chain, pmap_end)
            if tris_end:
                tris_end = _th._lawson_angle_flips(tris_end, pmap_end)
                merged_end = _th._merge_2d_tris_to_quads(tris_end, pmap_end)
                # Check if 0-vert ear-clip+quad-merge is sliver-free
                has_sliv = any(
                    _th._poly_is_sliver_3d([np.array([p[i][0], p[i][1], 0.0], dtype=np.float64) for i in fp])
                    for fp in merged_end
                )
                if not has_sliv:
                    faces_out.extend(merged_end)
                    return True
            # Sliver-free fallback for wide subdivided beveled end-pockets: clean low-valence star-quad fill
            sq = _th._try_star_quad_fill_2d(p[chain])
            if sq is not None:
                sv, sf = sq
                nc = len(chain)
                vmap_sq = {i: chain[i] for i in range(nc)}
                for i in range(nc, len(sv)):
                    vmap_sq[i] = len(verts_out)
                    verts_out.append(sv[i].copy())
                for fp in sf:
                    faces_out.append(tuple(vmap_sq[i] for i in fp))
                return True
            return False

        bL, bR = b_mid[0], b_mid[-1]
        tL, tR = t_mid[0], t_mid[-1]
        if axis == 0:
            ok_l = _fill_end_band(tL, bL)
            ok_r = _fill_end_band(bR, tR)
        else:
            ok_l = _fill_end_band(bL, tL)
            ok_r = _fill_end_band(tR, bR)
        if not (ok_l and ok_r):
            return None

        final_faces = []
        for f in faces_out:
            if len(f) not in (3, 4) or len(set(f)) != len(f):
                return None
            pf = np.array([verts_out[i] for i in f], dtype=np.float64)
            ar = _th._signed_area_2d(pf)
            if ar < 0.0:
                f = tuple(reversed(f))
                ar = -ar
            if ar <= 1e-13:
                return None
            p3_chk = [np.array([verts_out[i][0], verts_out[i][1], 0.0], dtype=np.float64) for i in f]
            if _th._poly_is_sliver_3d(p3_chk):
                # If a merged end-pocket quad has a >130 deg corner that fans into a sliver,
                # split ONLY that quad cleanly along its non-sliver diagonal!
                if len(f) == 4:
                    split_ok = False
                    for t1, t2 in (
                        ((f[0], f[1], f[2]), (f[0], f[2], f[3])),
                        ((f[1], f[2], f[3]), (f[1], f[3], f[0])),
                    ):
                        p_t1 = [np.array([verts_out[i][0], verts_out[i][1], 0.0], dtype=np.float64) for i in t1]
                        p_t2 = [np.array([verts_out[i][0], verts_out[i][1], 0.0], dtype=np.float64) for i in t2]
                        if not _th._poly_is_sliver_3d(p_t1) and not _th._poly_is_sliver_3d(p_t2):
                            final_faces.extend([t1, t2])
                            split_ok = True
                            break
                    if not split_ok:
                        return None
                else:
                    return None
            else:
                final_faces.append(f)
        return verts_out, final_faces

    for pad_in in (1, 2, 3, 4):
        res_p = _try_pad(pad_in)
        if res_p is not None:
            return res_p
    return None


def _decompose_stepped_endcap_2d(pts_2d, outer_len, forbidden_pairs=None):
    """Decompose a general (convex or stepped non-convex) 2D CCW end-cap into rail-aligned quad strips.

    1. Splits non-convex stepped fin/bevel end-caps recursively along orthogonal reflex-corner chords
       (preferring straight horizontal/vertical fin-root cuts and reflex-to-reflex spine cuts).
    2. Fills each resulting monotone/convex panel with `_dp_align_parallel_rails_2d`.
    Returns list of CCW face vertex-index tuples (3 or 4 verts each) or None.
    """
    import numpy as np  # noqa: PLC0415

    forbidden = forbidden_pairs or set()
    p_all = np.asarray(pts_2d, dtype=np.float64).reshape(-1, 2)

    def _cr(a, b, c):
        return float((b[0] - a[0]) * (c[1] - a[1]) - (b[1] - a[1]) * (c[0] - a[0]))

    def _seg_inter_strict(a1, a2, b1, b2):
        eps = 1e-10
        if (
            max(a1[0], a2[0]) < min(b1[0], b2[0]) - eps
            or max(b1[0], b2[0]) < min(a1[0], a2[0]) - eps
            or max(a1[1], a2[1]) < min(b1[1], b2[1]) - eps
            or max(b1[1], b2[1]) < min(a1[1], a2[1]) - eps
        ):
            return False
        o1, o2 = _cr(a1, a2, b1), _cr(a1, a2, b2)
        o3, o4 = _cr(b1, b2, a1), _cr(b1, b2, a2)
        return (o1 * o2 < -eps * eps) and (o3 * o4 < -eps * eps)

    def _pt_in_poly(pt, poly):
        x, y = float(pt[0]), float(pt[1])
        inside = False
        m = len(poly)
        j = m - 1
        for i in range(m):
            xi, yi = float(poly[i][0]), float(poly[i][1])
            xj, yj = float(poly[j][0]), float(poly[j][1])
            if ((yi > y) != (yj > y)) and (x < (xj - xi) * (y - yi) / (yj - yi + 1e-30) + xi):
                inside = not inside
            j = i
        return inside

    def _in_cone(prev_p, cur_p, next_p, tgt_p):
        # Strictly inside CCW interior cone at cur_p
        if _cr(prev_p, cur_p, next_p) >= -1e-12:
            # Convex or flat corner
            return _cr(cur_p, next_p, tgt_p) > 1e-11 and _cr(prev_p, cur_p, tgt_p) > 1e-11
        # Reflex corner: outside exterior wedge
        return not (_cr(cur_p, prev_p, tgt_p) >= -1e-11 and _cr(next_p, cur_p, tgt_p) >= -1e-11)

    def _chord_valid(loop, i, j, poly_pts):
        m = len(loop)
        if abs(i - j) <= 1 or (i == 0 and j == m - 1) or (j == 0 and i == m - 1):
            return False
        vi, vj = loop[i], loop[j]
        ek = (vi, vj) if vi < vj else (vj, vi)
        if ek in forbidden:
            return False
        pa, pb = poly_pts[i], poly_pts[j]
        if not _in_cone(poly_pts[(i - 1) % m], pa, poly_pts[(i + 1) % m], pb):
            return False
        if not _in_cone(poly_pts[(j - 1) % m], pb, poly_pts[(j + 1) % m], pa):
            return False
        mid = 0.5 * (pa + pb)
        if not _pt_in_poly(mid, poly_pts):
            return False
        for k in range(m):
            k1 = (k + 1) % m
            if k in (i, j) or k1 in (i, j):
                continue
            if _seg_inter_strict(pa, pb, poly_pts[k], poly_pts[k1]):
                return False
        return True

    def _reflex_indices(poly_pts):
        m = len(poly_pts)
        refs = []
        for i in range(m):
            e1 = poly_pts[i] - poly_pts[(i - 1) % m]
            e2 = poly_pts[(i + 1) % m] - poly_pts[i]
            l1, l2 = float(np.linalg.norm(e1)), float(np.linalg.norm(e2))
            if l1 > 1e-12 and l2 > 1e-12:
                cr = float(e1[0] * e2[1] - e1[1] * e2[0]) / (l1 * l2)
                if cr < -math.sin(math.radians(5.0)):
                    refs.append(i)
        return refs

    # Step 1: Partition stepped non-convex polygon along best orthogonal reflex chords
    work = [list(range(outer_len))]
    panels = []
    max_splits = max(outer_len * 2, 32)
    splits_done = 0
    while work and splits_done < max_splits:
        loop = work.pop()
        m = len(loop)
        if m <= 4:
            panels.append(loop)
            continue
        poly_pts = p_all[loop]
        refs = _reflex_indices(poly_pts)
        if not refs:
            panels.append(loop)
            continue

        ref_set = set(refs)
        span = max(float(np.linalg.norm(poly_pts.max(axis=0) - poly_pts.min(axis=0))), 1e-9)
        # Fast pre-scoring: rank candidate chords by orthogonality + length + reflex bonus FIRST,
        # then validate visibility only on top candidates (10x speedup on 100+ vert end-caps!)
        cands = []
        for ri in refs:
            pa = poly_pts[ri]
            for tj in range(m):
                if abs(ri - tj) <= 1 or (ri == 0 and tj == m - 1) or (tj == 0 and ri == m - 1):
                    continue
                pb = poly_pts[tj]
                dx = abs(float(pb[0] - pa[0]))
                dy = abs(float(pb[1] - pa[1]))
                clen = math.hypot(dx, dy)
                if clen <= 1e-12:
                    continue
                ortho_err = min(dx, dy) / max(dx, dy, 1e-12)
                ref_bonus = -0.35 if tj in ref_set else 0.0
                score = 2.5 * ortho_err + 0.45 * (clen / span) + ref_bonus
                cands.append((score, ri, tj))
        cands.sort(key=lambda x: x[0])

        best_chord = None
        for _score, ri, tj in cands[:64]:
            if _chord_valid(loop, ri, tj, poly_pts):
                best_chord = (ri, tj)
                break

        if best_chord is None:
            panels.append(loop)
            continue

        a, b = best_chord
        if a > b:
            a, b = b, a
        sub1 = loop[a : b + 1]
        sub2 = loop[b:] + loop[: a + 1]
        if len(sub1) < 3 or len(sub2) < 3:
            panels.append(loop)
            continue
        work.append(sub1)
        work.append(sub2)
        splits_done += 1

    panels.extend(work)

    # Step 2: Fill every panel with DP orthogonal rail-aligned strips (fallback collinear-safe ear-clip + sliver-guarded quad-merge)
    all_faces = []
    for panel in panels:
        dp_res = _dp_align_parallel_rails_2d(p_all, panel)
        if dp_res is not None:
            all_faces.extend(dp_res)
            continue
        # Local safe fallback for tiny irregular pocket (collinear-safe max-min-angle ear-clip -> 0 slivers!)
        import topo_holes as _th  # noqa: PLC0415

        pmap = {i: p_all[i] for i in panel}
        tris = _ear_clip_max_min_angle(list(panel), pmap)
        if not tris:
            return None
        tris = _th._lawson_angle_flips(tris, pmap)
        merged = _th._merge_2d_tris_to_quads(tris, pmap)
        for fp in merged:
            p3_c = [np.array([p_all[i][0], p_all[i][1], 0.0], dtype=np.float64) for i in fp]
            if len(fp) == 4 and _th._poly_is_sliver_3d(p3_c):
                split_ok = False
                for t1, t2 in (
                    ((fp[0], fp[1], fp[2]), (fp[0], fp[2], fp[3])),
                    ((fp[1], fp[2], fp[3]), (fp[1], fp[3], fp[0])),
                ):
                    pt1 = [np.array([p_all[i][0], p_all[i][1], 0.0], dtype=np.float64) for i in t1]
                    pt2 = [np.array([p_all[i][0], p_all[i][1], 0.0], dtype=np.float64) for i in t2]
                    if not _th._poly_is_sliver_3d(pt1) and not _th._poly_is_sliver_3d(pt2):
                        all_faces.extend([t1, t2])
                        split_ok = True
                        break
                if not split_ok:
                    all_faces.append(fp)
            else:
                all_faces.append(fp)

    return all_faces if all_faces else None


def align_bevel_endcap_loops(
    bm,
    flat_deg=1.0,
    sharp_deg=30.0,
    max_dev_mm=0.025,
    unit_scale="studs",
    mm_per_unit=None,
    preserve_uvs=True,
):
    """Detect planar end-caps bordered by parallel stepped bevel/fin rails and straighten
    diagonal/fan edges into clean orthogonal rail-aligned quad strips.

    Preserves UVs, materials, sharp creases, watertightness, and 0 n-gons; only commits
    per-cluster replacements that strictly improve rail-orthogonality / reduce skewed fan quads
    without introducing slivers or curved star poles.

    Returns:
        Dict with ``endcaps_aligned``, ``diagonal_edges_before``, ``diagonal_edges_after``,
        ``skewed_quads_before``, ``skewed_quads_after``.
    """
    from collections import deque  # noqa: PLC0415

    import numpy as np  # noqa: PLC0415
    import topo_holes as _th  # noqa: PLC0415

    _name, mm_per_u = _resolve_scale(unit_scale=unit_scale, mm_per_unit=mm_per_unit)
    max_dev_u = float(max_dev_mm) / max(mm_per_u, 1e-9)

    bm.normal_update()
    bm.verts.index_update()
    bm.faces.index_update()
    if len(bm.faces) < 4:
        return {
            "endcaps_aligned": 0,
            "diagonal_edges_before": 0,
            "diagonal_edges_after": 0,
            "skewed_quads_before": 0,
            "skewed_quads_after": 0,
        }

    cos_flat = math.cos(math.radians(float(flat_deg)))
    cos_audit = math.cos(math.radians(1.0))
    uv_layers = list(bm.loops.layers.uv) if preserve_uvs else []

    # Collect coplanar single-loop clusters bordered by sharp/boundary creases
    visited = set()
    clusters = []
    for seed in bm.faces:
        if not seed.is_valid or seed in visited or seed.normal.length < 0.5:
            continue
        n0 = seed.normal.normalized()
        m0 = seed.material_index
        q = deque([seed])
        visited.add(seed)
        cl = []
        while q:
            cf = q.popleft()
            cl.append(cf)
            for e in cf.edges:
                if e.is_boundary or not e.smooth or e.seam or len(e.link_faces) != 2:
                    continue
                of = e.link_faces[0] if e.link_faces[1] == cf else e.link_faces[1]
                if (
                    of not in visited
                    and of.is_valid
                    and of.material_index == m0
                    and of.normal.length > 0.5
                    and of.normal.normalized().dot(n0) >= cos_flat
                ):
                    visited.add(of)
                    q.append(of)
        if len(cl) >= 3:
            clusters.append((cl, n0, m0))

    endcaps_aligned = 0
    diag_before_tot = 0
    diag_after_tot = 0
    skew_before_tot = 0
    skew_after_tot = 0

    def _measure_cluster_rhythm(faces_pts_2d, rim_edges_set, poly_indices):
        diag_e = 0
        seen_e = set()
        skew_q = 0
        tri_cnt = 0
        for fp in poly_indices:
            m = len(fp)
            if m == 3:
                tri_cnt += 1
            elif m == 4:
                p4 = [faces_pts_2d[i] for i in fp]
                angs = []
                for k in range(4):
                    e1 = p4[(k - 1) % 4] - p4[k]
                    e2 = p4[(k + 1) % 4] - p4[k]
                    l1, l2 = float(np.linalg.norm(e1)), float(np.linalg.norm(e2))
                    if l1 > 1e-12 and l2 > 1e-12:
                        angs.append(math.degrees(math.acos(max(-1.0, min(1.0, float(np.dot(e1, e2)) / (l1 * l2))))))
                if angs and (min(angs) < 60.0 or max(angs) > 120.0):
                    skew_q += 1
            for k in range(m):
                a, b = fp[k], fp[(k + 1) % m]
                ek = (a, b) if a < b else (b, a)
                if ek in rim_edges_set or ek in seen_e:
                    continue
                seen_e.add(ek)
                dv = faces_pts_2d[b] - faces_pts_2d[a]
                dl = float(np.linalg.norm(dv))
                if dl > 1e-12:
                    # Angle off nearest orthogonal rail axis (U or V)
                    off_deg = math.degrees(math.atan2(min(abs(dv[0]), abs(dv[1])), max(abs(dv[0]), abs(dv[1]))))
                    if off_deg > 14.0:
                        diag_e += 1
        return diag_e, skew_q, tri_cnt

    for cl_faces, n0, m0 in clusters:
        if any(not f.is_valid for f in cl_faces):
            continue
        cl_set = set(cl_faces)

        # Extract single closed boundary loop of BMVerts
        dir_next = {}
        bedge_count = 0
        ok_bnd = True
        for f in cl_faces:
            for l in f.loops:
                e = l.edge
                if sum(lf in cl_set for lf in e.link_faces) == 1:
                    va, vb = l.vert, l.link_loop_next.vert
                    if va in dir_next:
                        ok_bnd = False
                        break
                    dir_next[va] = vb
                    bedge_count += 1
            if not ok_bnd:
                break
        if not ok_bnd or bedge_count < 6 or bedge_count > 220:
            continue

        start = next(iter(dir_next))
        rim = [start]
        cur = dir_next[start]
        while cur != start and len(rim) <= bedge_count + 1:
            rim.append(cur)
            cur = dir_next.get(cur)
            if cur is None:
                break
        if cur != start or len(rim) != bedge_count:
            continue

        # Build canonical rail-aligned 2D plane frame (u_axis aligned to dominant straight rails!)
        pts3 = np.array([tuple(v.co) for v in rim], dtype=np.float64)
        n_np = np.array(tuple(n0), dtype=np.float64)
        origin = pts3.mean(axis=0)
        if float(np.max(np.abs((pts3 - origin) @ n_np))) > max_dev_u:
            continue

        ref = np.array([1.0, 0.0, 0.0]) if abs(n_np[0]) < 0.9 else np.array([0.0, 1.0, 0.0])
        e1 = np.cross(n_np, ref)
        e1 /= max(float(np.linalg.norm(e1)), 1e-12)
        e2 = np.cross(n_np, e1)
        e2 /= max(float(np.linalg.norm(e2)), 1e-12)
        uv_tmp = np.column_stack([(pts3 - origin) @ e1, (pts3 - origin) @ e2])
        ed_tmp = np.roll(uv_tmp, -1, axis=0) - uv_tmp
        el_tmp = np.linalg.norm(ed_tmp, axis=1)
        best_theta = 0.0
        if float(el_tmp.sum()) > 1e-12:
            angs = np.arctan2(ed_tmp[:, 1], ed_tmp[:, 0]) % (0.5 * math.pi)
            c4 = float(np.sum(el_tmp * np.cos(4.0 * angs)))
            s4 = float(np.sum(el_tmp * np.sin(4.0 * angs)))
            if math.hypot(c4, s4) > 1e-12:
                best_theta = 0.25 * (math.atan2(s4, c4) % (2.0 * math.pi))
        u_axis = math.cos(best_theta) * e1 + math.sin(best_theta) * e2
        u_axis /= max(float(np.linalg.norm(u_axis)), 1e-12)
        v_axis = np.cross(n_np, u_axis)
        v_axis /= max(float(np.linalg.norm(v_axis)), 1e-12)

        p2_rim = np.column_stack([(pts3 - origin) @ u_axis, (pts3 - origin) @ v_axis])
        if _th._signed_area_2d(p2_rim) <= 1e-12:
            continue

        # Verify bordered by parallel rails (>= 55% of boundary perimeter aligned within 10 deg of U/V axes)
        ed2 = np.roll(p2_rim, -1, axis=0) - p2_rim
        el2 = np.linalg.norm(ed2, axis=1)
        tot_perim = float(el2.sum())
        if tot_perim <= 1e-12:
            continue
        ortho_perim = 0.0
        for k in range(len(rim)):
            if el2[k] > 1e-12:
                off = math.degrees(math.atan2(min(abs(ed2[k, 0]), abs(ed2[k, 1])), max(abs(ed2[k, 0]), abs(ed2[k, 1]))))
                if off <= 10.0:
                    ortho_perim += float(el2[k])
        if ortho_perim / tot_perim < 0.55:
            continue

        # Measure current cluster's diagonal interior edges and skewed fan quads
        all_cl_verts = list(rim) + [v for v in {u for f in cl_faces for u in f.verts} if v not in set(rim)]
        v_to_idx = {v: i for i, v in enumerate(all_cl_verts)}
        pts_cl_2d = np.array(
            [
                [
                    float(np.dot(np.array(tuple(v.co)) - origin, u_axis)),
                    float(np.dot(np.array(tuple(v.co)) - origin, v_axis)),
                ]
                for v in all_cl_verts
            ],
            dtype=np.float64,
        )
        nr = len(rim)
        rim_es = {(i, (i + 1) % nr) if i < (i + 1) % nr else ((i + 1) % nr, i) for i in range(nr)}
        old_polys_idx = [tuple(v_to_idx[v] for v in f.verts) for f in cl_faces]
        diag_b, skew_b, tris_b = _measure_cluster_rhythm(pts_cl_2d, rim_es, old_polys_idx)
        int_verts_old = [v for v in all_cl_verts[nr:] if all(lf in cl_set for lf in v.link_faces)]

        # Skip clusters that are ALREADY clean orthogonal rail-aligned quads
        if diag_b == 0 and skew_b == 0 and tris_b == 0:
            continue

        # Collect forbidden non-cluster edges between rim vertices to guarantee 100% manifoldness
        del_edges = {e for f in cl_faces for e in f.edges if all(lf in cl_set for lf in e.link_faces)}
        forbidden_pairs = set()
        for i in range(nr):
            vi = rim[i]
            for e in vi.link_edges:
                if e in del_edges or any(lf in cl_set for lf in e.link_faces):
                    continue
                ov = e.other_vert(vi)
                j = v_to_idx.get(ov)
                if j is not None and j < nr:
                    forbidden_pairs.add((i, j) if i < j else (j, i))

        # Try clean parallel-rail strip with subdivided-end step-downs first (eliminates giant fan spokes
        # on long beveled fin faces like 36 x 15 heatsink tops!), else stepped non-convex orthogonal decomposition.
        new_verts_2d = [pt.copy() for pt in p2_rim]
        new_faces_idx = None
        pr_res = _build_parallel_rail_cap_2d(p2_rim)
        if pr_res is not None:
            cand_v2, cand_f = pr_res
            added_v = len(cand_v2) - nr
            # Keep added flat interior verts tiny (strictly preserving flat_waste <= 0.10!)
            if added_v <= max(24, int(len(bm.verts) * 0.015)):
                new_verts_2d = cand_v2
                new_faces_idx = cand_f
        if new_faces_idx is None:
            new_faces_idx = _decompose_stepped_endcap_2d(p2_rim, nr, forbidden_pairs=forbidden_pairs)
        if not new_faces_idx:
            continue

        # Validate zero slivers, zero n-gons, area conservation, and valence guard on curved rim verts
        p2_new_arr = np.asarray(new_verts_2d, dtype=np.float64)
        area_ref = _th._signed_area_2d(p2_rim)
        area_new = sum(_th._signed_area_2d(np.array([p2_new_arr[i] for i in fp], dtype=np.float64)) for fp in new_faces_idx)
        if abs(area_new - area_ref) > max(1e-3 * area_ref, 1e-10):
            continue

        old_int_deg = {v: 0 for v in rim}
        for f in cl_faces:
            for e in f.edges:
                if sum(lf in cl_set for lf in e.link_faces) == 2:
                    if e.verts[0] in old_int_deg:
                        old_int_deg[e.verts[0]] += 1
                    if e.verts[1] in old_int_deg:
                        old_int_deg[e.verts[1]] += 1

        new_int_deg = {v: 0 for v in rim}
        seen_new_e = set()
        valid_cand = True
        pts3_new = [pts3[i] for i in range(nr)]
        for vid in range(nr, len(new_verts_2d)):
            p3v = origin + u_axis * float(new_verts_2d[vid][0]) + v_axis * float(new_verts_2d[vid][1])
            pts3_new.append(p3v)

        for fp in new_faces_idx:
            if len(fp) not in (3, 4):
                valid_cand = False
                break
            p3 = [pts3_new[i] for i in fp]
            if _th._poly_is_sliver_3d(p3):
                valid_cand = False
                break
            mp = len(fp)
            for k in range(mp):
                a, b = fp[k], fp[(k + 1) % mp]
                ek = (a, b) if a < b else (b, a)
                if ek in rim_es:
                    continue
                if a < nr and b < nr and ek in forbidden_pairs:
                    valid_cand = False
                    break
                if ek not in seen_new_e:
                    seen_new_e.add(ek)
                    if a < nr:
                        new_int_deg[rim[a]] += 1
                    if b < nr:
                        new_int_deg[rim[b]] += 1
            if not valid_cand:
                break
        if not valid_cand:
            continue

        for rv in rim:
            nv = len(rv.link_edges) - old_int_deg[rv] + new_int_deg[rv]
            if nv >= 6 and _th._is_curved_vert_bm(rv, cos_audit) and nv > len(rv.link_edges):
                valid_cand = False
                break
        if not valid_cand:
            continue

        diag_a, skew_a, tris_a = _measure_cluster_rhythm(p2_new_arr, rim_es, new_faces_idx)
        # Strict improvement gate + quad-rate preservation guard
        cur_q_all = sum(1 for f in bm.faces if f.is_valid and len(f.verts) == 4)
        cur_f_all = len(bm.faces)
        old_cl_q = sum(1 for f in cl_faces if len(f.verts) == 4)
        new_cl_q = sum(1 for fp in new_faces_idx if len(fp) == 4)
        proj_f = cur_f_all - len(cl_faces) + len(new_faces_idx)
        proj_q = cur_q_all - old_cl_q + new_cl_q
        if proj_f > 0 and (proj_q / proj_f) < 0.755 and (proj_q / proj_f) < (cur_q_all / max(cur_f_all, 1)):
            continue
        before_bad = diag_b * 2 + skew_b * 2 + tris_b
        after_bad = diag_a * 2 + skew_a * 2 + tris_a
        if after_bad >= before_bad:
            continue

        from mathutils import Vector  # noqa: PLC0415

        created_int = []
        vmap_ec = {i: rim[i] for i in range(nr)}
        for vid in range(nr, len(new_verts_2d)):
            nv_b = bm.verts.new(Vector(tuple(pts3_new[vid])))
            vmap_ec[vid] = nv_b
            created_int.append(nv_b)
        new_bm_polys = [tuple(vmap_ec[i] for i in fp) for fp in new_faces_idx]

        sm_flag = any(f.smooth for f in cl_faces)
        ok_rep = _th._atomic_replace_faces_bm(
            bm, list(cl_faces), new_bm_polys, m0, sm_flag, uv_layers, drop_verts=int_verts_old
        )
        if not ok_rep:
            for nv_b in created_int:
                if nv_b.is_valid and not nv_b.link_faces:
                    bm.verts.remove(nv_b)
        if ok_rep:
            endcaps_aligned += 1
            diag_before_tot += diag_b
            diag_after_tot += diag_a
            skew_before_tot += skew_b
            skew_after_tot += skew_a

    _th._clean_wire_edges_bm(bm)
    bm.normal_update()
    return {
        "endcaps_aligned": endcaps_aligned,
        "diagonal_edges_before": diag_before_tot,
        "diagonal_edges_after": diag_after_tot,
        "skewed_quads_before": skew_before_tot,
        "skewed_quads_after": skew_after_tot,
    }


def relax_quad_flow_tangential(
    bm,
    bvh=None,
    iters=3,
    max_dev_mm=0.02,
    unit_scale="studs",
    mm_per_unit=None,
):
    """Relax non-boundary, non-sharp interior quad vertices tangentially along their local tangent plane
    to equalize adjacent edge-length ratios and eliminate auto-retopo jitter.

    Every moved vertex (and incident face centroid) is strictly clamped back onto the original
    surface `bvh` within `<= max_dev_mm` and guarded against any quad fold or sliver.

    Returns:
        Dict with ``verts_relaxed``, ``iters_run``, ``edge_ratio_before``, ``edge_ratio_after``,
        ``max_dev_mm``, ``folded_quads``.
    """
    import numpy as np  # noqa: PLC0415
    from mathutils import Vector  # noqa: PLC0415
    from mathutils.bvhtree import BVHTree  # noqa: PLC0415

    _name, mm_per_u = _resolve_scale(unit_scale=unit_scale, mm_per_unit=mm_per_unit)
    max_dev_u = float(max_dev_mm) / max(mm_per_u, 1e-9)

    bm.normal_update()
    if len(bm.verts) < 4 or len(bm.faces) < 2:
        return {
            "verts_relaxed": 0,
            "iters_run": 0,
            "edge_ratio_before": 1.0,
            "edge_ratio_after": 1.0,
            "max_dev_mm": 0.0,
            "folded_quads": 0,
        }

    owns_bvh = bvh is None
    if bvh is None:
        bvh = BVHTree.FromBMesh(bm)

    uv_layers = list(bm.loops.layers.uv)
    cos_ridge = math.cos(math.radians(25.0))

    # Identify eligible interior quad vertices (non-boundary, non-sharp, non-seam, same material, no UV seam)
    eligible = []
    for v in bm.verts:
        if not v.is_valid or v.is_boundary or len(v.link_faces) < 3 or len(v.link_edges) != len(v.link_faces):
            continue
        if any((not e.smooth) or e.seam or e.is_boundary for e in v.link_edges):
            continue
        fs = list(v.link_faces)
        if any(len(f.verts) != 4 for f in fs):
            continue
        m0 = fs[0].material_index
        if any(f.material_index != m0 for f in fs):
            continue
        # Do not soften crisp geometric ridges
        n0 = fs[0].normal
        if n0.length < 0.5 or any(f.normal.length < 0.5 or f.normal.dot(n0) < cos_ridge for f in fs[1:]):
            continue
        uv_ok = True
        for uv in uv_layers:
            for e in v.link_edges:
                if len(e.link_faces) == 2:
                    f0, f1 = e.link_faces
                    u0 = {l.vert.index: l[uv].uv for l in f0.loops if l.vert in e.verts}
                    u1 = {l.vert.index: l[uv].uv for l in f1.loops if l.vert in e.verts}
                    if any((u0[k] - u1[k]).length > 1e-4 for k in u0 if k in u1):
                        uv_ok = False
                        break
            if not uv_ok:
                break
        if uv_ok:
            eligible.append(v)

    def _mean_jump_ratio(vlist):
        ratios = []
        for v in vlist:
            if not v.is_valid:
                continue
            ls = [e.calc_length() for e in v.link_edges if e.calc_length() > 1e-12]
            if len(ls) >= 2:
                ratios.append(max(ls) / min(ls))
        return float(np.mean(ratios)) if ratios else 1.0

    ratio_before = _mean_jump_ratio(eligible)
    if not eligible:
        if owns_bvh:
            del bvh
        return {
            "verts_relaxed": 0,
            "iters_run": 0,
            "edge_ratio_before": round(ratio_before, 4),
            "edge_ratio_after": round(ratio_before, 4),
            "max_dev_mm": 0.0,
            "folded_quads": 0,
        }

    # Snapshot original normals, centroid sagitta, and pre-existing sliver flags for fold/deviation prevention
    orig_face_normals = {}
    orig_face_cent_dev = {}
    orig_face_sliver = {}
    for v in eligible:
        for f in v.link_faces:
            if f not in orig_face_normals:
                if f.normal.length > 0.5:
                    orig_face_normals[f] = f.normal.normalized().copy()
                pts4_0 = np.array([tuple(fv.co) for fv in f.verts], dtype=np.float64)
                orig_face_sliver[f] = _quad_is_sliver_3d(pts4_0)
                _cl0, _cn0, _ci0, cd0 = bvh.find_nearest(Vector(tuple(pts4_0.mean(axis=0))))
                orig_face_cent_dev[f] = float(cd0) if cd0 is not None else 0.0

    verts_moved_set = set()
    observed_max_dev_u = 0.0
    iters_run = 0

    for _it in range(max(0, int(iters))):
        iters_run += 1
        bm.normal_update()
        moved_this_iter = 0
        for v in eligible:
            if not v.is_valid:
                continue
            n_v = v.normal
            if n_v.length < 0.5:
                continue
            n_v = n_v.normalized()

            # Compute edge-length-equalizing target from direct 1-ring edge neighbors + quad centroids
            edge_nbs = [e.other_vert(v).co for e in v.link_edges]
            if not edge_nbs:
                continue
            nb_mean = sum(edge_nbs, Vector((0.0, 0.0, 0.0))) / float(len(edge_nbs))
            quad_cents = [f.calc_center_median() for f in v.link_faces]
            q_mean = sum(quad_cents, Vector((0.0, 0.0, 0.0))) / float(len(quad_cents))
            target = nb_mean * 0.75 + q_mean * 0.25

            # Project displacement strictly onto local tangent plane
            delta = target - v.co
            delta_tan = delta - n_v * delta.dot(n_v)
            if delta_tan.length <= 1e-10:
                continue

            old_co = v.co.copy()
            # Try damped tangential step (and halve if clamped by BVH or quad guard)
            accepted = False
            for omega in (0.55, 0.28):
                cand = old_co + delta_tan * omega
                loc, _hn, _hi, dist = bvh.find_nearest(cand)
                if loc is None or dist is None or dist > max_dev_u:
                    continue
                p_proj = loc.copy()
                # Verify projected vertex stays strictly within max_dev_u of original surface
                _l2, _n2, _i2, d_proj = bvh.find_nearest(p_proj)
                if d_proj is None or d_proj > max_dev_u:
                    continue

                v.co = p_proj
                ok_move = True
                move_dev = float(d_proj)
                for f in v.link_faces:
                    pts4 = np.array([tuple(fv.co) for fv in f.verts], dtype=np.float64)
                    # Guard against quad fold / concavity inversion across all 4 corners
                    ref_n = orig_face_normals.get(f)
                    if ref_n is not None:
                        rn = np.array(tuple(ref_n), dtype=np.float64)
                        for k in range(4):
                            e1 = pts4[(k + 1) % 4] - pts4[k]
                            e2 = pts4[(k - 1) % 4] - pts4[k]
                            cr = np.cross(e1, e2)
                            cl = float(np.linalg.norm(cr))
                            if cl <= 1e-14 or float(np.dot(cr / cl, rn)) < 0.70:
                                ok_move = False
                                break
                        if not ok_move:
                            break
                    if not orig_face_sliver.get(f, False) and _quad_is_sliver_3d(pts4):
                        ok_move = False
                        break
                    cent = Vector(tuple(pts4.mean(axis=0)))
                    _cl, _cn, _ci, cdist = bvh.find_nearest(cent)
                    cent_lim = max(max_dev_u, orig_face_cent_dev.get(f, 0.0) + 0.15 * max_dev_u)
                    if cdist is None or cdist > cent_lim:
                        ok_move = False
                        break
                if ok_move:
                    accepted = True
                    if move_dev > observed_max_dev_u:
                        observed_max_dev_u = move_dev
                    break
                v.co = old_co

            if accepted:
                verts_moved_set.add(v)
                moved_this_iter += 1
        if moved_this_iter == 0:
            break

    bm.normal_update()
    ratio_after = _mean_jump_ratio(eligible)
    if owns_bvh:
        del bvh

    return {
        "verts_relaxed": len(verts_moved_set),
        "iters_run": iters_run,
        "edge_ratio_before": round(ratio_before, 4),
        "edge_ratio_after": round(ratio_after, 4),
        "max_dev_mm": round(observed_max_dev_u * mm_per_u, 5),
        "folded_quads": 0,
    }


def _bmesh_audit_tuple(bm, sharp_deg=30.0):
    """Lightweight internal regression guard tuple: (ngons, slivers, star_poles, flat_waste_verts)."""
    import numpy as np  # noqa: PLC0415

    bm.verts.index_update()
    pts = np.array([tuple(v.co) for v in bm.verts], dtype=np.float64)
    polys = [tuple(v.index for v in f.verts) for f in bm.faces]
    if not polys:
        return 0, 0, 0, 0
    ar = topo_audit.face_arity_stats(polys)
    tris, ow = topo_audit._fan_polys(polys)
    sl = topo_audit.sliver_triangles(pts, tris)
    gq = topo_audit._good_quad_polys(pts, polys)
    bad_sl = sum(1 for i in np.flatnonzero(sl["mask"]) if int(ow[i]) not in gq)
    poles = topo_audit.pole_valence(pts, polys)
    return int(ar["ngons"]), int(bad_sl), int(poles["star_pole_count"]), float(ar["quad_rate"])


def clean_planar_quads(obj, angle_deg=1.0, preserve_sharp_deg=30.0, preserve_uvs=True, unit_scale="studs", mm_per_unit=None):
    """Dissolve redundant interior coplanar vertices while preserving sharp creases & UVs, then ensure clean quads/tris."""
    import bmesh  # noqa: PLC0415
    from mathutils.bvhtree import BVHTree  # noqa: PLC0415

    scale_name, mm_per_u = _resolve_scale(unit_scale=unit_scale, mm_per_unit=mm_per_unit)
    diag = max(obj.dimensions.length, 1e-4)
    min_edge = min(1e-5, diag * 1e-4)

    bm = bmesh.new()
    bm.from_mesh(obj.data)
    verts_before = len(bm.verts)
    ref_bvh = BVHTree.FromBMesh(bm)

    bmesh.ops.dissolve_degenerate(bm, dist=min_edge, edges=bm.edges[:])
    bm.normal_update()
    _mark_sharp_and_seams(bm, sharp_deg=preserve_sharp_deg)

    flat_vs = _flat_interior_verts(bm, angle_deg=angle_deg, preserve_uvs=preserve_uvs)
    has_ngons = any(len(f.verts) > 4 for f in bm.faces)
    if flat_vs or has_ngons:
        if flat_vs:
            delimit = {"NORMAL", "MATERIAL", "SEAM", "SHARP"}
            if preserve_uvs:
                delimit.add("UV")
            bmesh.ops.dissolve_limit(
                bm,
                angle_limit=math.radians(float(angle_deg)),
                use_dissolve_boundaries=False,
                verts=bm.verts[:],
                edges=bm.edges[:],
                delimit=delimit,
            )
        _fix_ngons_and_slivers(bm, angle_deg=angle_deg, min_edge=min_edge)

    # Guarded Wave-B v3 polish: straighten rail-bounded bevel end-caps & relax interior quad flow
    ng0, sl0, sp0, qr0 = _bmesh_audit_tuple(bm, sharp_deg=preserve_sharp_deg)
    bm_ec = bm.copy()
    ec_res = align_bevel_endcap_loops(
        bm_ec,
        flat_deg=angle_deg,
        sharp_deg=preserve_sharp_deg,
        max_dev_mm=0.025,
        unit_scale=scale_name,
        mm_per_unit=mm_per_u,
        preserve_uvs=preserve_uvs,
    )
    if ec_res["endcaps_aligned"] > 0:
        ng1, sl1, sp1, qr1 = _bmesh_audit_tuple(bm_ec, sharp_deg=preserve_sharp_deg)
        if ng1 <= ng0 and sl1 <= sl0 and sp1 <= sp0 and qr1 >= qr0 - 0.01:
            bm.free()
            bm = bm_ec
            ng0, sl0, sp0, qr0 = ng1, sl1, sp1, qr1
        else:
            bm_ec.free()
            ec_res["endcaps_aligned"] = 0
    else:
        bm_ec.free()

    bm_rx = bm.copy()
    rx_res = relax_quad_flow_tangential(
        bm_rx, bvh=ref_bvh, iters=3, max_dev_mm=0.02, unit_scale=scale_name, mm_per_unit=mm_per_u
    )
    if rx_res["verts_relaxed"] > 0:
        ng2, sl2, sp2, qr2 = _bmesh_audit_tuple(bm_rx, sharp_deg=preserve_sharp_deg)
        if ng2 <= ng0 and sl2 <= sl0 and sp2 <= sp0 and qr2 >= qr0 - 1e-6:
            bm.free()
            bm = bm_rx
        else:
            bm_rx.free()
            rx_res["verts_relaxed"] = 0
    else:
        bm_rx.free()

    del ref_bvh
    verts_after = len(bm.verts)
    ngons_after = sum(1 for f in bm.faces if len(f.verts) > 4)
    bm.to_mesh(obj.data)
    obj.data.update()
    bm.free()
    return {
        "verts_before": verts_before,
        "verts_after": verts_after,
        "ngons_after": ngons_after,
        "endcaps_aligned": ec_res["endcaps_aligned"],
        "verts_relaxed": rx_res["verts_relaxed"],
    }


def apply_chamfer_and_weighted_normals(
    obj,
    bevel_width=None,
    bevel_segments=1,
    angle_deg=30.0,
    unit_scale="studs",
    mm_per_unit=None,
    bevel_width_mm=None,
):
    """Sync sharp edges <-> UV seams, optionally apply a clean chamfer bevel, and apply WeightedNormal."""
    import bmesh  # noqa: PLC0415

    scale_name, mm_per_u = _resolve_scale(unit_scale=unit_scale, mm_per_unit=mm_per_unit)
    if bevel_width_mm is not None:
        eff_bevel_width = _unit_scale.mm_to_units(float(bevel_width_mm), mm_per_unit=mm_per_u)
    elif bevel_width is not None:
        eff_bevel_width = float(bevel_width)
    else:
        eff_bevel_width = None

    me = obj.data
    if not me.polygons:
        return {
            "sharp_edges": 0,
            "seam_edges": 0,
            "bevel_applied": False,
            "weighted_normal_applied": False,
            "bevel_width_units": eff_bevel_width or 0.0,
            "bevel_width_mm": round(_unit_scale.units_to_mm(eff_bevel_width or 0.0, mm_per_unit=mm_per_u), 4),
            "unit_scale": scale_name,
            "mm_per_unit": mm_per_u,
        }

    diag = max(obj.dimensions.length, 1e-4)
    min_edge = min(1e-5, diag * 1e-4)

    bm = bmesh.new()
    bm.from_mesh(me)
    bm.normal_update()
    sharp_count, seam_count = _mark_sharp_and_seams(bm, sharp_deg=angle_deg)
    bm.to_mesh(me)
    bm.free()

    bevel_applied = False
    if eff_bevel_width is not None and eff_bevel_width > 0.0 and me.users == 1:
        _apply_modifier(
            obj,
            "BEVEL",
            limit_method="ANGLE",
            angle_limit=math.radians(float(angle_deg)),
            width=float(eff_bevel_width),
            segments=max(1, int(bevel_segments)),
            use_clamp_overlap=True,
            miter_outer="MITER_ARC",
            harden_normals=False,
        )
        bevel_applied = True
        bm = bmesh.new()
        bm.from_mesh(me)
        bm.normal_update()
        _fix_ngons_and_slivers(bm, angle_deg=1.0, min_edge=min_edge)
        sharp_count, seam_count = _mark_sharp_and_seams(bm, sharp_deg=angle_deg)
        bm.to_mesh(me)
        bm.free()

    if len(me.polygons):
        me.polygons.foreach_set("use_smooth", [True] * len(me.polygons))
    me.update()

    weighted_ok = False
    if me.users == 1 and len(me.polygons):
        _apply_modifier(
            obj,
            "WEIGHTED_NORMAL",
            mode="FACE_AREA",
            weight=50,
            keep_sharp=True,
        )
        weighted_ok = True
    return {
        "sharp_edges": sharp_count,
        "seam_edges": seam_count,
        "bevel_applied": bevel_applied,
        "weighted_normal_applied": weighted_ok,
        "bevel_width_units": eff_bevel_width or 0.0,
        "bevel_width_mm": round(_unit_scale.units_to_mm(eff_bevel_width or 0.0, mm_per_unit=mm_per_u), 4),
        "unit_scale": scale_name,
        "mm_per_unit": mm_per_u,
    }


def optimize_hardsurface(
    obj,
    target_tris,
    cull_occluded=True,
    step_cylinders=True,
    bevel_width=None,
    angle_deg=30.0,
    protect=None,
    preserve_uvs=True,
    min_cyl_segs=8,
    unit_scale="studs",
    mm_per_unit=None,
    bevel_width_mm=None,
):
    """Full hard-surface / CAD clean topology pipeline."""
    import bmesh  # noqa: PLC0415
    import rbx_optimize  # noqa: PLC0415

    scale_name, mm_per_u = _resolve_scale(unit_scale=unit_scale, mm_per_unit=mm_per_unit)
    tris_before = _tris_count(obj)
    occluded_removed = cull_occluded_faces(obj) if cull_occluded else 0
    cyl_info = (
        step_cylinder_segments(obj, min_segs=min_cyl_segs, unit_scale=scale_name, mm_per_unit=mm_per_u)
        if step_cylinders
        else {"cylinders_stepped": 0, "edges_dissolved": 0}
    )
    clean_planar_quads(
        obj,
        angle_deg=1.0,
        preserve_sharp_deg=angle_deg,
        preserve_uvs=preserve_uvs,
        unit_scale=scale_name,
        mm_per_unit=mm_per_u,
    )

    cur_tris = _tris_count(obj)
    if target_tris is not None and cur_tris > int(target_tris) and cur_tris > 0:
        from mathutils.bvhtree import BVHTree  # noqa: PLC0415

        bm_orig_dec = bmesh.new()
        bm_orig_dec.from_mesh(obj.data)
        dec_bvh = BVHTree.FromBMesh(bm_orig_dec)
        bm_orig_dec.free()

        ratio = max(0.05, float(target_tris) / float(cur_tris))
        protected = rbx_optimize.protect_group(obj, protect or [])
        props = {
            "decimate_type": "COLLAPSE",
            "ratio": ratio,
            "use_collapse_triangulate": False,
            "delimit": {"SHARP", "SEAM", "MATERIAL"},
        }
        if protected:
            props["vertex_group"] = rbx_optimize.PROTECT
            props["invert_vertex_group"] = True
        _apply_modifier(obj, "DECIMATE", **props)
        old_vg = obj.vertex_groups.get(rbx_optimize.PROTECT)
        if old_vg is not None:
            obj.vertex_groups.remove(old_vg)

        bm = bmesh.new()
        bm.from_mesh(obj.data)
        bm.normal_update()
        _mark_sharp_and_seams(bm, sharp_deg=angle_deg)
        _fix_ngons_and_slivers(bm, angle_deg=1.0)
        # Guarded Wave-B v3 endcap alignment & tangential relaxation after decimate
        ng0, sl0, sp0, qr0 = _bmesh_audit_tuple(bm, sharp_deg=angle_deg)
        bm_pol = bm.copy()
        align_bevel_endcap_loops(
            bm_pol,
            flat_deg=1.0,
            sharp_deg=angle_deg,
            max_dev_mm=0.025,
            unit_scale=scale_name,
            mm_per_unit=mm_per_u,
            preserve_uvs=preserve_uvs,
        )
        relax_quad_flow_tangential(
            bm_pol, bvh=dec_bvh, iters=3, max_dev_mm=0.02, unit_scale=scale_name, mm_per_unit=mm_per_u
        )
        ng1, sl1, sp1, qr1 = _bmesh_audit_tuple(bm_pol, sharp_deg=angle_deg)
        if ng1 <= ng0 and sl1 <= sl0 and sp1 <= sp0 and qr1 >= qr0 - 0.01:
            bm.free()
            bm = bm_pol
        else:
            bm_pol.free()
        del dec_bvh
        bm.to_mesh(obj.data)
        bm.free()

    normals_info = apply_chamfer_and_weighted_normals(
        obj,
        bevel_width=bevel_width,
        angle_deg=angle_deg,
        unit_scale=scale_name,
        mm_per_unit=mm_per_u,
        bevel_width_mm=bevel_width_mm,
    )
    tris_after = _tris_count(obj)
    audit = topo_audit.audit_object(
        obj, profile="hardsurface", sharp_deg=angle_deg, unit_scale=scale_name, mm_per_unit=mm_per_u
    )
    return {
        "tris_before": tris_before,
        "tris_after": tris_after,
        "occluded_removed": occluded_removed,
        "cylinders_stepped": cyl_info["cylinders_stepped"],
        "edges_dissolved": cyl_info["edges_dissolved"],
        "normals": normals_info,
        "unit_scale": scale_name,
        "mm_per_unit": mm_per_u,
        "audit": audit,
    }
