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


def _quad_fill_convex_cap(bm, face):
    """Fill a flat convex n-gon (>= 6 verts) with parallel quad strips directly across the rim (zero interior verts)."""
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

    mat_idx = face.material_index
    smooth = face.smooth
    vs = list(face.verts)
    uv_layers = list(bm.loops.layers.uv)
    vert_uvs = [{l.vert: l[uv].uv.copy() for l in face.loops} for uv in uv_layers]
    bm.faces.remove(face)

    created = []
    for k in range((n - 2) // 2):
        a = vs[k]
        b = vs[k + 1]
        c = vs[n - 2 - k]
        d = vs[n - 1 - k]
        if len({a, b, c, d}) == 4:
            nf = bm.faces.new((d, a, b, c))
            nf.material_index = mat_idx
            nf.smooth = smooth
            created.append(nf)
    if n % 2 == 1:
        k = (n - 3) // 2
        a, b, c = vs[k + 1], vs[k + 2], vs[k + 3]
        if len({a, b, c}) == 3:
            nf = bm.faces.new((a, b, c))
            nf.material_index = mat_idx
            nf.smooth = smooth
            created.append(nf)

    for nf in created:
        for uv, vmap in zip(uv_layers, vert_uvs):
            for l in nf.loops:
                if l.vert in vmap:
                    l[uv].uv = vmap[l.vert]
    return True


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


def clean_planar_quads(obj, angle_deg=1.0, preserve_sharp_deg=30.0, preserve_uvs=True):
    """Dissolve redundant interior coplanar vertices while preserving sharp creases & UVs, then ensure clean quads/tris."""
    import bmesh  # noqa: PLC0415

    diag = max(obj.dimensions.length, 1e-4)
    min_edge = min(1e-5, diag * 1e-4)

    bm = bmesh.new()
    bm.from_mesh(obj.data)
    verts_before = len(bm.verts)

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

    verts_after = len(bm.verts)
    ngons_after = sum(1 for f in bm.faces if len(f.verts) > 4)
    bm.to_mesh(obj.data)
    obj.data.update()
    bm.free()
    return {"verts_before": verts_before, "verts_after": verts_after, "ngons_after": ngons_after}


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
    clean_planar_quads(obj, angle_deg=1.0, preserve_sharp_deg=angle_deg, preserve_uvs=preserve_uvs)

    cur_tris = _tris_count(obj)
    if target_tris is not None and cur_tris > int(target_tris) and cur_tris > 0:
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
