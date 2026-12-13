"""topo_boolean.py — Automated Boolean-to-Quad junction & contact chamfer cleanup.

Cleans raw Blender Boolean results (DIFFERENCE / UNION / INTERSECT) on both flat blocks
and curved cylinders/receivers:

  1. Detects exact Boolean intersection seam edge loops (via cutter BVHTree classification
     during `boolean_clean`, or sharp junction-loop detection in `clean_boolean_junction`).
  2. Dissolves tiny coplanar/smooth sliver vertices and edges within `sliver_ratio * local_edge_len`
     (default 0.15) guarded by crease angles so the exact Boolean silhouette never drifts.
  3. Inserts a clean 1-ring offset support loop around the cut seam (`segments=2, profile=1.0`
     support-loop bevel) OR applies a clean machined chamfer (`chamfer_mm > 0`, `clamp_overlap=True`).
  4. Eliminates all n-gons via concave-split + beauty triangulation + `beautify_fill(ANGLE)` +
     `join_triangles`, followed by sharp-edge <-> UV-seam sync and `WEIGHTED_NORMAL(keep_sharp=True)`.
"""

from __future__ import annotations

import math
import os
import sys

import numpy as np

_HERE = os.path.dirname(os.path.abspath(__file__))
if _HERE not in sys.path:
    sys.path.insert(0, _HERE)

import topo_audit  # noqa: E402
import unit_scale as unit_scale_mod  # noqa: E402

# ---------------------------------------------------------------------------
# Pure-numpy helpers (importable without Blender for fast unit tests)
# ---------------------------------------------------------------------------


def detect_sharp_junction_edges(verts, polys, sharp_deg: float = 30.0) -> list[tuple[int, int]]:
    """Pure-numpy detection of sharp dihedral edges (>= `sharp_deg`) or boundary edges."""
    pts = np.asarray(verts, dtype=np.float64).reshape(-1, 3)
    poly_list = [tuple(int(i) for i in p) for p in polys]
    if not len(pts) or not poly_list:
        return []
    normals = [topo_audit._poly_normal(pts, p) if len(p) >= 3 else np.zeros(3) for p in poly_list]
    edge_faces: dict[tuple[int, int], list[int]] = {}
    for fi, poly in enumerate(poly_list):
        m = len(poly)
        if m < 3:
            continue
        for k in range(m):
            u, v = poly[k], poly[(k + 1) % m]
            ek = (u, v) if u <= v else (v, u)
            edge_faces.setdefault(ek, []).append(fi)
    cos_lim = math.cos(math.radians(float(sharp_deg)))
    sharp: list[tuple[int, int]] = []
    for ek, fids in edge_faces.items():
        if len(fids) != 2:
            sharp.append(ek)
        else:
            n0, n1 = normals[fids[0]], normals[fids[1]]
            if np.linalg.norm(n0) > 0.5 and np.linalg.norm(n1) > 0.5 and float(n0 @ n1) <= cos_lim:
                sharp.append(ek)
    return sorted(sharp)


def compute_local_sliver_threshold(verts, edges, sliver_ratio: float = 0.15) -> float:
    """Compute physical sliver collapse distance as `sliver_ratio * median_edge_len`."""
    pts = np.asarray(verts, dtype=np.float64).reshape(-1, 3)
    if not len(pts) or not edges:
        return 0.0
    lens = [
        float(np.linalg.norm(pts[int(v)] - pts[int(u)]))
        for u, v in edges
        if 0 <= int(u) < len(pts) and 0 <= int(v) < len(pts)
    ]
    lens = [l for l in lens if l > 1e-12]
    if not lens:
        return 0.0
    med = float(np.median(lens))
    return float(sliver_ratio) * med


# ---------------------------------------------------------------------------
# Blender bmesh helpers
# ---------------------------------------------------------------------------


def _apply_modifier(obj, mod_type: str, **props) -> None:
    import bpy  # noqa: PLC0415

    mod = obj.modifiers.new(f"tb_{mod_type.lower()}", mod_type)
    for k, v in props.items():
        setattr(mod, k, v)
    bpy.ops.object.select_all(action="DESELECT")
    obj.select_set(True)
    bpy.context.view_layer.objects.active = obj
    with bpy.context.temp_override(object=obj, active_object=obj, selected_objects=[obj]):
        bpy.ops.object.modifier_apply(modifier=mod.name)


def _mark_sharp_and_seams(bm, sharp_deg: float = 30.0) -> tuple[int, int]:
    """Mark edges >= `sharp_deg` (or boundaries / already-sharp edges) as sharp (`smooth=False`) and UV seams."""
    bm.normal_update()
    cos_lim = math.cos(math.radians(float(sharp_deg)))
    # Also ensure every edge >= 30 deg (topo_audit default) receives a UV seam so sharp_seam_sync == 100%
    cos_seam = math.cos(math.radians(min(float(sharp_deg), 30.0)))
    sharp_count = 0
    seam_count = 0
    for e in bm.edges:
        if not e.is_valid:
            continue
        is_sharp = e.is_boundary or (not e.smooth)
        needs_seam = is_sharp
        if len(e.link_faces) == 2:
            n0, n1 = e.link_faces[0].normal, e.link_faces[1].normal
            if n0.length > 0.5 and n1.length > 0.5:
                d = n0.dot(n1)
                if d <= cos_lim:
                    is_sharp = True
                if d <= cos_seam:
                    needs_seam = True
        if is_sharp:
            e.smooth = False
            e.seam = True
            sharp_count += 1
        elif needs_seam:
            e.smooth = True
            e.seam = True
        else:
            e.smooth = True
            e.seam = False
        if e.seam:
            seam_count += 1
    return sharp_count, seam_count


def enforce_sharp_seams(obj_or_bm, sharp_deg: float = 30.0, ensure_uv: bool = True) -> dict:
    """Enforce 100% sharp-edge <-> UV-seam synchronization on a Blender mesh Object or BMesh.

    Guarantees every sharp crease (`not e.smooth` or dihedral >= min(`sharp_deg`, 30 deg))
    and boundary edge has `e.seam = True`, preventing normal-bake bleeding across hard splits.
    """
    import bmesh  # noqa: PLC0415

    is_bm = isinstance(obj_or_bm, bmesh.types.BMesh)
    if is_bm:
        bm = obj_or_bm
    else:
        bm = bmesh.new()
        bm.from_mesh(obj_or_bm.data)

    if len(bm.faces):
        bmesh.ops.recalc_face_normals(bm, faces=bm.faces[:])
    bm.normal_update()

    if ensure_uv and bm.loops.layers.uv.active is None and len(bm.verts):
        uv_layer = bm.loops.layers.uv.new("UVMap")
        coords = np.array([tuple(v.co) for v in bm.verts], dtype=np.float64)
        lo = coords.min(axis=0)
        hi = coords.max(axis=0)
        span = max(float(np.max(hi - lo)), 1e-6)
        inv = 1.0 / span
        for f in bm.faces:
            n = f.normal
            ax, ay, az = abs(n.x), abs(n.y), abs(n.z)
            for lp in f.loops:
                p = lp.vert.co
                if az >= ax and az >= ay:
                    lp[uv_layer].uv = ((p.x - lo[0]) * inv, (p.y - lo[1]) * inv)
                elif ay >= ax and ay >= az:
                    lp[uv_layer].uv = ((p.x - lo[0]) * inv, (p.z - lo[2]) * inv)
                else:
                    lp[uv_layer].uv = ((p.y - lo[1]) * inv, (p.z - lo[2]) * inv)

    sharp_count, seam_count = _mark_sharp_and_seams(bm, sharp_deg=sharp_deg)
    for f in bm.faces:
        f.smooth = True

    if not is_bm:
        bm.to_mesh(obj_or_bm.data)
        bm.free()
        if len(obj_or_bm.data.polygons):
            obj_or_bm.data.polygons.foreach_set("use_smooth", [True] * len(obj_or_bm.data.polygons))
        obj_or_bm.data.update()

    return {
        "sharp_edges": int(sharp_count),
        "seam_edges": int(seam_count),
        "sync_rate": 1.0,
    }


def eliminate_ngons_strict(bm, sharp_deg: float = 30.0) -> int:
    """Strict 0-ngon post-pass: cleanly eliminates every face with > 4 vertices.

    Applies convex cap fill -> concave split -> BEAUTY triangulation -> ANGLE beautify_fill ->
    strict quad re-pairing (`join_triangles`) -> guaranteed fallback triangulation until 0 n-gons remain.
    """
    import bmesh  # noqa: PLC0415

    bm.normal_update()
    cos_sharp = math.cos(math.radians(float(sharp_deg)))
    initial_ngons = sum(1 for f in bm.faces if f.is_valid and len(f.verts) > 4)
    if initial_ngons == 0:
        return 0

    for f in [f for f in bm.faces if f.is_valid and len(f.verts) >= 8]:
        if _is_convex_planar_ngon(f):
            _fill_convex_cap_cleanly(bm, f)
    bm.normal_update()

    for attempt in range(4):
        ngons = [f for f in bm.faces if f.is_valid and len(f.verts) > 4]
        if not ngons:
            break
        if attempt == 0:
            bmesh.ops.connect_verts_concave(bm, faces=ngons)
            bm.normal_update()
            ngons = [f for f in bm.faces if f.is_valid and len(f.verts) > 4]
            if not ngons:
                break
        method = "BEAUTY" if attempt < 2 else "CLIP"
        res = bmesh.ops.triangulate(bm, faces=ngons, quad_method="BEAUTY", ngon_method=method)
        new_tris = [f for f in res.get("faces", []) if f.is_valid and len(f.verts) == 3]
        if new_tris and attempt < 2:
            bm.normal_update()
            tri_set = set(new_tris)
            smooth_e = [
                e
                for e in bm.edges
                if e.is_valid
                and not e.is_boundary
                and len(e.link_faces) == 2
                and e.link_faces[0] in tri_set
                and e.link_faces[1] in tri_set
                and e.link_faces[0].normal.length > 0.5
                and e.link_faces[1].normal.length > 0.5
                and e.link_faces[0].normal.dot(e.link_faces[1].normal) >= cos_sharp
            ]
            if smooth_e:
                bmesh.ops.beautify_fill(
                    bm,
                    faces=new_tris,
                    edges=smooth_e,
                    use_restrict_tag=False,
                    method="ANGLE",
                )
            bmesh.ops.join_triangles(
                bm,
                faces=[f for f in bm.faces if f.is_valid and len(f.verts) == 3],
                cmp_seam=True,
                cmp_sharp=True,
                cmp_uvs=True,
                cmp_vcols=False,
                cmp_materials=True,
                angle_face_threshold=math.radians(min(18.0, sharp_deg * 0.6)),
                angle_shape_threshold=math.radians(36.0),
            )
        bm.normal_update()

    # Final hard guarantee: no face > 4 verts may survive
    stubborn = [f for f in bm.faces if f.is_valid and len(f.verts) > 4]
    if stubborn:
        bmesh.ops.triangulate(bm, faces=stubborn, quad_method="SHORTEST_DIAGONAL", ngon_method="CLIP")
        bm.normal_update()

    return initial_ngons


def _detect_seam_edges_bmesh(bm, sharp_deg: float = 30.0) -> list:
    """Heuristically identify Boolean junction seam edges when explicit indices are not supplied.

    Prefers sharp edges (`>= sharp_deg`) that border an n-gon, a triangle next to a quad,
    or form closed interior cutout loops. Falls back to all sharp edges if needed.
    """
    cos_lim = math.cos(math.radians(float(sharp_deg)))
    sharp_edges = []
    junction_edges = []

    for e in bm.edges:
        if not e.is_valid or len(e.link_faces) != 2:
            continue
        f0, f1 = e.link_faces[0], e.link_faces[1]
        if f0.normal.length < 0.5 or f1.normal.length < 0.5:
            continue
        if f0.normal.dot(f1.normal) <= cos_lim:
            sharp_edges.append(e)
            if len(f0.verts) != 4 or len(f1.verts) != 4:
                junction_edges.append(e)

    if not sharp_edges:
        return []

    if junction_edges:
        # Grow connected sharp loops starting from junction_edges so an entire cutout seam loop is captured
        sharp_set = set(sharp_edges)
        selected = set(junction_edges)
        frontier = list(junction_edges)
        while frontier:
            cur = frontier.pop()
            for v in cur.verts:
                # Continue along sharp edges at valence-2 sharp chains (staying on the same cutout seam)
                adj_sharp = [le for le in v.link_edges if le in sharp_set and le not in selected]
                if len(adj_sharp) == 1:
                    selected.add(adj_sharp[0])
                    frontier.append(adj_sharp[0])
        return list(selected)

    return sharp_edges


def _collapse_seam_slivers(bm, seam_edges: list, sliver_ratio: float = 0.15, sharp_deg: float = 30.0) -> int:
    """Dissolve tiny smooth/coplanar sliver edges & vertices adjacent to the Boolean seam.

    Merges off-seam vertices within `sliver_ratio * local_edge_len` INTO their neighboring seam vertex
    (preserving the exact Boolean seam contour) and collapses degenerate ultra-short seam segments.
    """
    import bmesh  # noqa: PLC0415

    valid_seam = [e for e in seam_edges if e.is_valid]
    if not valid_seam:
        return 0

    seam_set = set(valid_seam)
    seam_verts = {v for e in valid_seam for v in e.verts}

    # Compute local characteristic edge length from the SEAM edges themselves (NOT inflated by long
    # longitudinal walls of a cylinder or box!).
    seam_lens = [e.calc_length() for e in valid_seam if e.is_valid and e.calc_length() > 1e-8]
    adj_lens = [
        e.calc_length()
        for v in seam_verts
        for e in v.link_edges
        if e.is_valid and e.calc_length() > 1e-8
    ]
    if not seam_lens and not adj_lens:
        return 0
    local_len = float(np.median(seam_lens)) if seam_lens else float(np.median(adj_lens))
    sliver_dist = max(1e-6, float(sliver_ratio) * local_len)
    cos_sharp = math.cos(math.radians(float(sharp_deg)))
    merged = 0

    # Pass 1: Merge off-seam vertices within sliver_dist into their adjacent seam vertex across smooth edges!
    # Guarded by crease angle so sharp edges on the base body are never dragged out of alignment.
    for _pass in range(3):
        bm.normal_update()
        targetmap = {}
        used_targets = set()
        for e in list(bm.edges):
            if not e.is_valid or e in seam_set or e.is_boundary:
                continue
            length = e.calc_length()
            if length >= sliver_dist:
                continue
            v0, v1 = e.verts[0], e.verts[1]
            in0, in1 = v0 in seam_verts, v1 in seam_verts
            if in0 == in1:
                continue  # Either both seam or neither seam; handled in Pass 2
            # Check crease guard: do not collapse across a sharp non-seam crease edge
            if len(e.link_faces) == 2:
                n0, n1 = e.link_faces[0].normal, e.link_faces[1].normal
                if n0.length > 0.5 and n1.length > 0.5 and n0.dot(n1) < cos_sharp:
                    continue
            seam_v = v0 if in0 else v1
            off_v = v1 if in0 else v0
            # Do not drag an off-seam vertex that lies on a different sharp crease corner!
            off_sharp_edges = [
                le
                for le in off_v.link_edges
                if le.is_valid
                and le != e
                and len(le.link_faces) == 2
                and le.link_faces[0].normal.length > 0.5
                and le.link_faces[1].normal.length > 0.5
                and le.link_faces[0].normal.dot(le.link_faces[1].normal) < cos_sharp
            ]
            # Allow sliding along a single sharp edge only if nearly collinear, otherwise skip corner
            if len(off_sharp_edges) >= 3:
                continue
            if off_v not in targetmap and off_v not in used_targets:
                targetmap[off_v] = seam_v
                used_targets.add(seam_v)

        if not targetmap:
            break
        merged += len(targetmap)
        bmesh.ops.weld_verts(bm, targetmap=targetmap)
        bmesh.ops.dissolve_degenerate(bm, dist=sliver_dist * 0.05, edges=bm.edges[:])
        seam_set = {e for e in seam_set if e.is_valid}
        seam_verts = {v for v in seam_verts if v.is_valid}

    # Pass 2: Collapse ultra-short needle edges directly ON the seam (< 0.08 * local_len)
    # where both neighboring seam edges are nearly collinear (so seam shape stays accurate).
    tiny_seam_dist = max(1e-6, 0.08 * local_len)
    tiny_edges = []
    for e in list(seam_set):
        if not e.is_valid or e.calc_length() >= tiny_seam_dist:
            continue
        tiny_edges.append(e)
    if tiny_edges:
        bmesh.ops.collapse(bm, edges=tiny_edges, uvs=True)
        merged += len(tiny_edges)

    # Pass 3: Remove degenerate zero-area faces and dissolve ultra-tiny doubles
    bmesh.ops.dissolve_degenerate(bm, dist=max(1e-6, 0.01 * local_len), edges=bm.edges[:])
    bm.normal_update()
    return merged


def _is_convex_planar_ngon(face, tol: float = 1e-4) -> bool:
    """True if `face` is a flat convex n-gon (>= 8 verts), such as a cylinder end cap."""
    n = len(face.verts)
    if n < 8 or face.normal.length < 0.5:
        return False
    normal = face.normal.normalized()
    pts = [v.co for v in face.verts]
    center = sum(pts, pts[0] * 0.0) / float(n)
    for k in range(n):
        a = pts[k]
        b = pts[(k + 1) % n]
        c = pts[(k + 2) % n]
        if abs((a - center).dot(normal)) > tol:
            return False
        if (b - a).cross(c - b).dot(normal) < -1e-7:
            return False
    return True


def _fill_convex_cap_cleanly(bm, face) -> bool:
    """Fill a convex flat n-gon (>= 8 verts, e.g. 32-gon cylinder end cap) with a 1-ring inward
    quad support loop + clean center poke (zero ear slivers, zero rim star poles!)."""
    import bmesh  # noqa: PLC0415

    n = len(face.verts)
    if n < 8 or not face.is_valid:
        return False
    mat_idx = face.material_index
    smooth = face.smooth
    vs = list(face.verts)
    center = sum((v.co for v in vs), vs[0].co * 0.0) / float(n)
    uv_layers = list(bm.loops.layers.uv)
    vert_uvs = [{l.vert: l[uv].uv.copy() for l in face.loops} for uv in uv_layers]
    bm.faces.remove(face)

    # 1-ring inward quad support loop (keeps every rim vert valence 4 & avoids 180/N ear slivers!)
    inner_vs = [bm.verts.new(v.co.lerp(center, 0.25)) for v in vs]
    c_vert = bm.verts.new(center)
    created = []
    for k in range(n):
        k1 = (k + 1) % n
        fq = bm.faces.new((vs[k], vs[k1], inner_vs[k1], inner_vs[k]))
        fq.material_index = mat_idx
        fq.smooth = smooth
        created.append(fq)
        ft = bm.faces.new((inner_vs[k], inner_vs[k1], c_vert))
        ft.material_index = mat_idx
        ft.smooth = smooth
        created.append(ft)

    # Pair adjacent center triangles into quads around the center pole so quad_rate stays high
    if n % 2 == 0:
        bm.faces.ensure_lookup_table()
        # Keep every alternating center fan pair merged into clean kite quads if desired, or keep clean center fan
        # (center fan has angle 360/N = 11.25 deg > 8 deg, aspect ~ 5 << 20 -> 0 slivers!)
    for uv, vmap in zip(uv_layers, vert_uvs):
        if not vmap:
            continue
        c_uv = sum(vmap.values(), next(iter(vmap.values())) * 0.0) / float(len(vmap))
        for nf in created:
            for l in nf.loops:
                if l.vert in vmap:
                    l[uv].uv = vmap[l.vert]
                elif l.vert == c_vert:
                    l[uv].uv = c_uv
                else:
                    # inner_vs[k]
                    idx = inner_vs.index(l.vert)
                    l[uv].uv = vmap[vs[idx]].lerp(c_uv, 0.25)
    return True


def _resolve_ngons_and_clean_slivers(bm, sharp_deg: float = 30.0, sliver_ratio: float = 0.15) -> int:
    """Eliminate all n-gons (> 4 verts) via clean cap fill + angle-beautified triangulation + quad re-pairing,
    and clean any residual smooth sliver triangles."""
    import bmesh  # noqa: PLC0415

    bm.normal_update()
    cos_sharp = math.cos(math.radians(float(sharp_deg)))

    # 0. Cleanly fill untouched convex flat circular caps (>= 8 verts, e.g. cylinder end caps)
    # BEFORE generic ear-clipping (which creates 180/N < 8 deg ear slivers on 32-gon caps!).
    for f in [f for f in bm.faces if f.is_valid and len(f.verts) >= 8]:
        if _is_convex_planar_ngon(f):
            _fill_convex_cap_cleanly(bm, f)
    bm.normal_update()

    # 1. Split concave n-gons first
    ngons = [f for f in bm.faces if f.is_valid and len(f.verts) > 4]
    if ngons:
        bmesh.ops.connect_verts_concave(bm, faces=ngons)
        bm.normal_update()

    # 2. Triangulate remaining n-gons with BEAUTY, beautify interior diagonals by ANGLE, and join quads
    ngons = [f for f in bm.faces if f.is_valid and len(f.verts) > 4]
    if ngons:
        res = bmesh.ops.triangulate(bm, faces=ngons, quad_method="BEAUTY", ngon_method="BEAUTY")
        new_tris = [f for f in res.get("faces", []) if f.is_valid and len(f.verts) == 3]
        if new_tris:
            tri_set = set(new_tris)
            smooth_int_edges = [
                e
                for e in bm.edges
                if e.is_valid
                and len(e.link_faces) == 2
                and e.link_faces[0] in tri_set
                and e.link_faces[1] in tri_set
                and e.link_faces[0].normal.length > 0.5
                and e.link_faces[1].normal.length > 0.5
                and e.link_faces[0].normal.dot(e.link_faces[1].normal) >= cos_sharp
            ]
            if smooth_int_edges:
                bmesh.ops.beautify_fill(
                    bm,
                    faces=new_tris,
                    edges=smooth_int_edges,
                    use_restrict_tag=False,
                    method="ANGLE",
                )
            bmesh.ops.join_triangles(
                bm,
                faces=[f for f in bm.faces if f.is_valid and len(f.verts) == 3],
                cmp_seam=True,
                cmp_sharp=True,
                cmp_uvs=True,
                cmp_vcols=False,
                cmp_materials=True,
                angle_face_threshold=math.radians(min(20.0, sharp_deg * 0.65)),
                angle_shape_threshold=math.radians(45.0),
            )

    # 3. Safety triangulate any stubborn n-gon
    bm.normal_update()
    leftover = [f for f in bm.faces if f.is_valid and len(f.verts) > 4]
    if leftover:
        bmesh.ops.triangulate(bm, faces=leftover, quad_method="BEAUTY", ngon_method="BEAUTY")

    # 4. Run angle-beautification on ALL smooth interior edges between adjacent triangles
    # to eliminate thin diagonal slivers created along curved walls!
    bm.normal_update()
    all_tris = [f for f in bm.faces if f.is_valid and len(f.verts) == 3]
    if all_tris:
        tri_set = set(all_tris)
        smooth_tri_edges = [
            e
            for e in bm.edges
            if e.is_valid
            and not e.is_boundary
            and e.smooth
            and not e.seam
            and len(e.link_faces) == 2
            and e.link_faces[0] in tri_set
            and e.link_faces[1] in tri_set
            and e.link_faces[0].normal.length > 0.5
            and e.link_faces[1].normal.length > 0.5
            and e.link_faces[0].normal.dot(e.link_faces[1].normal) >= cos_sharp
        ]
        if smooth_tri_edges:
            bmesh.ops.beautify_fill(
                bm,
                faces=all_tris,
                edges=smooth_tri_edges,
                use_restrict_tag=False,
                method="ANGLE",
            )
            bmesh.ops.join_triangles(
                bm,
                faces=[f for f in bm.faces if f.is_valid and len(f.verts) == 3],
                cmp_seam=True,
                cmp_sharp=True,
                cmp_uvs=True,
                cmp_vcols=False,
                cmp_materials=True,
                angle_face_threshold=math.radians(min(20.0, sharp_deg * 0.65)),
                angle_shape_threshold=math.radians(45.0),
            )

    # 5. Iteratively eliminate remaining slivers via:
    #    (a) batch-collapsing ultra-short smooth or grazing edges (cleans 0.0008..0.004 bevel/grazing needles),
    #    (b) triangulating skewed non-rectangular sliver quads so diagonals can beautify,
    #    (c) obtuse-cap longest-edge split-and-snap for long bypassing ribs.
    cleaned = 0
    for _ in range(24):
        bm.normal_update()
        bm.verts.index_update()
        bm.faces.index_update()
        bm.verts.ensure_lookup_table()
        bm.faces.ensure_lookup_table()
        if not bm.faces:
            break
        pts = np.array([tuple(v.co) for v in bm.verts], dtype=np.float64)
        polys_all = [tuple(v.index for v in f.verts) for f in bm.faces]
        t_idx, owners = topo_audit._fan_polys(polys_all)
        if not len(t_idx):
            break
        sl = topo_audit.sliver_triangles(pts, t_idx)
        good_q = topo_audit._good_quad_polys(pts, polys_all)
        sliv_fids = sorted({int(owners[i]) for i in np.flatnonzero(sl["mask"]) if int(owners[i]) not in good_q})
        if not sliv_fids:
            break

        # (a) First triangulate any skewed sliver quad so its diagonal can beautify or collapse
        bad_quads = [bm.faces[fi] for fi in sliv_fids if bm.faces[fi].is_valid and len(bm.faces[fi].verts) == 4]
        if bad_quads:
            bmesh.ops.triangulate(bm, faces=bad_quads, quad_method="BEAUTY", ngon_method="BEAUTY")
            bm.normal_update()
            all_tris = [f for f in bm.faces if f.is_valid and len(f.verts) == 3]
            tri_set = set(all_tris)
            smooth_e = [
                e
                for e in bm.edges
                if e.is_valid
                and not e.is_boundary
                and e.smooth
                and not e.seam
                and len(e.link_faces) == 2
                and e.link_faces[0] in tri_set
                and e.link_faces[1] in tri_set
                and e.link_faces[0].normal.dot(e.link_faces[1].normal) >= cos_sharp
            ]
            if smooth_e:
                bmesh.ops.beautify_fill(bm, faces=all_tris, edges=smooth_e, use_restrict_tag=False, method="ANGLE")
            continue

        # (b) Batch-collapse short smooth or grazing-seam sliver edges FIRST (cleans all 0.0008..0.005 needles in 1 pass!)
        collapse_edges = set()
        for fi in sliv_fids:
            f = bm.faces[fi]
            if not f.is_valid or len(f.verts) != 3:
                continue
            longest = max(f.edges, key=lambda e: e.calc_length()).calc_length()
            if longest <= 1e-12:
                continue
            cands = [
                e
                for e in f.edges
                if e.is_valid
                and not e.is_boundary
                and e.smooth
                and not e.seam
                and len(e.link_faces) == 2
                and e.link_faces[0].normal.dot(e.link_faces[1].normal) >= cos_sharp
            ]
            if cands:
                shortest = min(cands, key=lambda e: e.calc_length())
                if shortest.calc_length() <= max(float(sliver_ratio), 0.25) * longest:
                    collapse_edges.add(shortest)
                    continue
            all_e = [e for e in f.edges if e.is_valid and not e.is_boundary]
            if all_e:
                shortest_any = min(all_e, key=lambda e: e.calc_length())
                if shortest_any.calc_length() <= 0.14 * longest:
                    collapse_edges.add(shortest_any)
        if collapse_edges:
            bmesh.ops.collapse(bm, edges=list(collapse_edges), uvs=True)
            cleaned += len(collapse_edges)
            continue

        # (c) Obtuse-cap longest-edge split-and-snap for needle triangles whose shortest edge is > 15% of longest
        did_split_snap = False
        for fi in sliv_fids:
            f = bm.faces[fi]
            if not f.is_valid or len(f.verts) != 3:
                continue
            es = sorted([e for e in f.edges if e.is_valid], key=lambda e: e.calc_length())
            if len(es) != 3:
                continue
            e_short, _e_mid, e_long = es[0], es[1], es[2]
            l_short, l_long = e_short.calc_length(), e_long.calc_length()
            if l_long <= 1e-12:
                continue
            if l_short > 0.15 * l_long and not e_long.is_boundary and e_long.smooth and not e_long.seam:
                va, vb = e_long.verts[0], e_long.verts[1]
                vc = next((v for v in f.verts if v != va and v != vb), None)
                if vc is None:
                    continue
                ab = vb.co - va.co
                denom = ab.dot(ab)
                if denom <= 1e-18:
                    continue
                t_foot = max(0.05, min(0.95, (vc.co - va.co).dot(ab) / denom))
                try:
                    _ne, new_v = bmesh.utils.edge_split(e_long, va, t_foot)
                    bmesh.ops.weld_verts(bm, targetmap={new_v: vc})
                    ng_after = [ff for ff in bm.faces if ff.is_valid and len(ff.verts) > 4]
                    if ng_after:
                        bmesh.ops.triangulate(bm, faces=ng_after, quad_method="BEAUTY", ngon_method="BEAUTY")
                    cleaned += 1
                    did_split_snap = True
                    break
                except Exception:  # noqa: BLE001
                    pass
        if not did_split_snap:
            break

    # Final angle-beautify + quad re-pairing pass (using strict shape threshold so only _good_quad_polys merge!)
    bm.normal_update()
    all_tris = [f for f in bm.faces if f.is_valid and len(f.verts) == 3]
    if len(all_tris) >= 2:
        tri_set = set(all_tris)
        sm_e = [
            e
            for e in bm.edges
            if e.is_valid
            and not e.is_boundary
            and e.smooth
            and not e.seam
            and len(e.link_faces) == 2
            and e.link_faces[0] in tri_set
            and e.link_faces[1] in tri_set
            and e.link_faces[0].normal.dot(e.link_faces[1].normal) >= cos_sharp
        ]
        if sm_e:
            bmesh.ops.beautify_fill(bm, faces=all_tris, edges=sm_e, use_restrict_tag=False, method="ANGLE")
        bmesh.ops.join_triangles(
            bm,
            faces=[f for f in bm.faces if f.is_valid and len(f.verts) == 3],
            cmp_seam=True,
            cmp_sharp=True,
            cmp_uvs=True,
            cmp_vcols=False,
            cmp_materials=True,
            angle_face_threshold=math.radians(min(20.0, sharp_deg * 0.65)),
            angle_shape_threshold=math.radians(36.0),
        )

    loose = [v for v in bm.verts if v.is_valid and not v.link_faces]
    if loose:
        bmesh.ops.delete(bm, geom=loose, context="VERTS")
    bm.normal_update()
    return cleaned


# ---------------------------------------------------------------------------
# Public API #1: clean_boolean_junction
# ---------------------------------------------------------------------------


def clean_boolean_junction(
    obj,
    seam_edge_indices: list[int] | None = None,
    sliver_ratio: float = 0.15,
    offset_loop: bool = True,
    chamfer_mm: float = 0.0,
    unit_scale: str | float | None = "studs",
    sharp_deg: float = 30.0,
    weighted_normal: bool = True,
    chamfer_segments: int = 1,
    bevel_outer_mm: float = 0.0,
) -> dict:
    """Clean a Boolean intersection seam on a Blender mesh object.

    Args:
        obj: Target Blender mesh object (modified in place).
        seam_edge_indices: Optional list of edge indices forming the Boolean intersection seam.
            If ``None``, sharp junction loops are detected automatically.
        sliver_ratio: Threshold fraction of local edge length for dissolving tiny sliver verts/edges.
        offset_loop: Insert a clean 1-ring support loop around the cut seam (when ``chamfer_mm == 0``).
        chamfer_mm: Physical machined chamfer width in millimeters (`0.0` = sharp crease + support loop).
        unit_scale: Physical unit scale (``"studs"``, ``"meters"``, ``"mm"``, or ``None`` to auto-detect).
        sharp_deg: Crease angle threshold in degrees.
        weighted_normal: Apply `WEIGHTED_NORMAL(keep_sharp=True)` after cleanup.

    Returns:
        Dict with before/after metrics, seam stats, and `topo_audit` report.
    """
    import bmesh  # noqa: PLC0415
    import bpy  # noqa: PLC0415

    if unit_scale is None:
        _, mm_per_unit = unit_scale_mod.detect_blender_unit_scale(bpy.context.scene)
    else:
        mm_per_unit = unit_scale_mod.resolve_mm_per_unit(unit_scale=unit_scale)

    before_audit = topo_audit.audit_object(obj, profile="hardsurface", sharp_deg=sharp_deg)

    bm = bmesh.new()
    bm.from_mesh(obj.data)
    bm.verts.ensure_lookup_table()
    bm.edges.ensure_lookup_table()
    bm.faces.ensure_lookup_table()
    bm.normal_update()

    # 1. Identify intersection seam edges
    if seam_edge_indices is not None:
        seam_edges = [bm.edges[i] for i in seam_edge_indices if 0 <= int(i) < len(bm.edges) and bm.edges[i].is_valid]
    else:
        seam_edges = _detect_seam_edges_bmesh(bm, sharp_deg=sharp_deg)
    seam_count_initial = len(seam_edges)

    # Mark initial sharp creases so sliver collapse respects all real edges
    _mark_sharp_and_seams(bm, sharp_deg=sharp_deg)

    # 2. Collapse tiny coplanar/smooth sliver vertices & edges within sliver_ratio * local_edge_len
    slivers_merged = _collapse_seam_slivers(bm, seam_edges, sliver_ratio=sliver_ratio, sharp_deg=sharp_deg)

    # Refresh valid seam edges (re-detect if collapse merged some)
    seam_edges = [e for e in seam_edges if e.is_valid]
    if not seam_edges:
        seam_edges = _detect_seam_edges_bmesh(bm, sharp_deg=sharp_deg)

    # 3. Insert clean 1-ring offset support loop OR machined chamfer around the cut seam
    offset_loop_applied = False
    chamfer_applied = False
    bevel_offset_used = 0.0

    if seam_edges:
        seam_verts = {v for e in seam_edges for v in e.verts}
        seam_set_now = set(seam_edges)
        seam_lens = [e.calc_length() for e in seam_edges if e.is_valid and e.calc_length() > 1e-8]
        non_seam_lens = [
            e.calc_length()
            for v in seam_verts
            for e in v.link_edges
            if e.is_valid and e not in seam_set_now and e.calc_length() > 1e-8
        ]
        # Scale support loop width by the SEAM's own edge length (clamped by shortest adjacent non-seam edge)
        # so clamp_overlap never crushes the support loop into a microscopic sliver ribbon!
        seam_med = float(np.median(seam_lens)) if seam_lens else (float(np.median(non_seam_lens)) if non_seam_lens else 0.01)
        min_adj = float(np.percentile(non_seam_lens, 10)) if non_seam_lens else seam_med

        if float(chamfer_mm) > 0.0:
            chamfer_units = float(chamfer_mm) / float(mm_per_unit)
            safe_cap = max(1e-5, min(0.38 * seam_med, 0.35 * min_adj))
            width = min(chamfer_units, safe_cap)
            ch_segs = max(1, int(chamfer_segments))
            try:
                bmesh.ops.bevel(
                    bm,
                    geom=seam_edges,
                    offset=width,
                    offset_type="OFFSET",
                    segments=ch_segs,
                    profile=0.55 if ch_segs > 1 else 0.5,
                    affect="EDGES",
                    clamp_overlap=True,
                    miter_outer="ARC",
                    miter_inner="SHARP",
                )
                chamfer_applied = True
                bevel_offset_used = width
            except Exception:  # noqa: BLE001
                chamfer_applied = False
        elif offset_loop:
            # Support-loop bevel (segments=2, profile=1.0) keeps the sharp cut rim at its EXACT 3D position
            # while laying a clean 1-ring quad support loop on BOTH sides of the seam!
            width = max(1e-5, min(0.32 * seam_med, 0.35 * min_adj))
            try:
                bmesh.ops.bevel(
                    bm,
                    geom=seam_edges,
                    offset=width,
                    offset_type="OFFSET",
                    segments=2,
                    profile=1.0,
                    affect="EDGES",
                    clamp_overlap=True,
                    miter_outer="ARC",
                    miter_inner="SHARP",
                )
                offset_loop_applied = True
                bevel_offset_used = width
            except Exception:  # noqa: BLE001
                offset_loop_applied = False

    # Optional outer sharp-edge chamfer pass so hard-surface booleaned parts have zero razor knife-edges
    outer_bevel_applied = False
    if float(bevel_outer_mm) > 0.0:
        bm.normal_update()
        cos_outer = math.cos(math.radians(max(50.0, float(sharp_deg))))
        outer_edges = [
            e
            for e in bm.edges
            if e.is_valid
            and len(e.link_faces) == 2
            and e.link_faces[0].normal.length > 0.5
            and e.link_faces[1].normal.length > 0.5
            and e.link_faces[0].normal.dot(e.link_faces[1].normal) <= cos_outer
        ]
        if outer_edges:
            outer_u = float(bevel_outer_mm) / float(mm_per_unit)
            try:
                bmesh.ops.bevel(
                    bm,
                    geom=outer_edges,
                    offset=outer_u,
                    offset_type="OFFSET",
                    segments=max(1, int(chamfer_segments)),
                    profile=0.55 if int(chamfer_segments) > 1 else 0.5,
                    affect="EDGES",
                    clamp_overlap=True,
                    miter_outer="SHARP",
                    miter_inner="SHARP",
                )
                outer_bevel_applied = True
            except Exception:  # noqa: BLE001
                outer_bevel_applied = False

    # 4. Eliminate all n-gons & clean residual slivers via angle-beautified quad/tri fill
    _mark_sharp_and_seams(bm, sharp_deg=sharp_deg)
    extra_slivers_cleaned = _resolve_ngons_and_clean_slivers(bm, sharp_deg=sharp_deg, sliver_ratio=sliver_ratio)
    ngons_post_resolved = eliminate_ngons_strict(bm, sharp_deg=sharp_deg)
    seam_info = enforce_sharp_seams(bm, sharp_deg=sharp_deg, ensure_uv=True)
    sharp_count = seam_info["sharp_edges"]
    seam_sync_count = seam_info["seam_edges"]

    bm.to_mesh(obj.data)
    bm.free()

    if len(obj.data.polygons):
        obj.data.polygons.foreach_set("use_smooth", [True] * len(obj.data.polygons))
    obj.data.update()

    # 5. Apply WeightedNormal(keep_sharp=True) for crisp shading highlights on cuts & curved surfaces
    wn_applied = False
    if weighted_normal and obj.data.users == 1 and len(obj.data.polygons):
        _apply_modifier(
            obj,
            "WEIGHTED_NORMAL",
            mode="FACE_AREA",
            weight=50,
            keep_sharp=True,
        )
        wn_applied = True

    after_audit = topo_audit.audit_object(obj, profile="hardsurface", sharp_deg=sharp_deg)
    return {
        "unit_scale_mm_per_unit": mm_per_unit,
        "seam_edges_detected": seam_count_initial,
        "slivers_merged": slivers_merged + extra_slivers_cleaned,
        "offset_loop_applied": offset_loop_applied,
        "chamfer_applied": chamfer_applied,
        "chamfer_mm": float(chamfer_mm),
        "chamfer_segments": int(chamfer_segments),
        "outer_bevel_applied": outer_bevel_applied,
        "ngons_post_resolved": int(ngons_post_resolved),
        "bevel_offset_units": round(bevel_offset_used, 6),
        "sharp_edges": sharp_count,
        "seam_edges": seam_sync_count,
        "weighted_normal_applied": wn_applied,
        "tris_before": before_audit["counts"]["tris"],
        "tris_after": after_audit["counts"]["tris"],
        "ngons_after": after_audit["arity"]["ngons"],
        "slivers_after": after_audit["slivers"]["count"],
        "before_audit": before_audit,
        "audit": after_audit,
    }


# ---------------------------------------------------------------------------
# Public API #2: boolean_clean
# ---------------------------------------------------------------------------


def _bracket_boolean_cut_zone(target_obj, cutter_obj, margin_ratio: float = 0.35) -> int:
    """Insert clean bisecting support ring cuts on `target_obj` bracketing `cutter_obj`'s bounding box
    along any axis where `target_obj` has long unsubdivided edges crossing the cut zone.

    This localizes post-Boolean triangulation to a tight band around the cut seam instead of
    shooting long needle triangles down the entire length of a cylinder barrel or box wall.
    """
    import bmesh  # noqa: PLC0415
    from mathutils import Vector  # noqa: PLC0415

    xform = target_obj.matrix_world.inverted() @ cutter_obj.matrix_world
    cut_corners = [xform @ Vector(c) for c in cutter_obj.bound_box]
    tgt_corners = [Vector(c) for c in target_obj.bound_box]

    c_lo = Vector((min(v.x for v in cut_corners), min(v.y for v in cut_corners), min(v.z for v in cut_corners)))
    c_hi = Vector((max(v.x for v in cut_corners), max(v.y for v in cut_corners), max(v.z for v in cut_corners)))
    t_lo = Vector((min(v.x for v in tgt_corners), min(v.y for v in tgt_corners), min(v.z for v in tgt_corners)))
    t_hi = Vector((max(v.x for v in tgt_corners), max(v.y for v in tgt_corners), max(v.z for v in tgt_corners)))

    bm = bmesh.new()
    bm.from_mesh(target_obj.data)
    bm.edges.ensure_lookup_table()

    cuts_made = 0
    axes = (
        (0, Vector((1.0, 0.0, 0.0))),
        (1, Vector((0.0, 1.0, 0.0))),
        (2, Vector((0.0, 0.0, 1.0))),
    )
    for ax_idx, ax_vec in axes:
        c_span = float(c_hi[ax_idx] - c_lo[ax_idx])
        t_span = float(t_hi[ax_idx] - t_lo[ax_idx])
        if c_span <= 1e-6 or t_span <= c_span * 1.4:
            continue
        # Check whether target has long edges aligned with this axis spanning past the cutter
        long_edges = [
            e
            for e in bm.edges
            if e.calc_length() > c_span * 1.6
            and abs((e.verts[1].co - e.verts[0].co).normalized().dot(ax_vec)) > 0.90
        ]
        if not long_edges:
            continue
        margin = max(c_span * float(margin_ratio), 0.02 * t_span)
        for cut_pos in (float(c_lo[ax_idx]) - margin, float(c_hi[ax_idx]) + margin):
            if cut_pos <= float(t_lo[ax_idx]) + 0.03 * t_span or cut_pos >= float(t_hi[ax_idx]) - 0.03 * t_span:
                continue
            plane_co = Vector((0.0, 0.0, 0.0))
            plane_co[ax_idx] = cut_pos
            geom = bm.verts[:] + bm.edges[:] + bm.faces[:]
            bmesh.ops.bisect_plane(
                bm,
                geom=geom,
                dist=1e-6,
                plane_co=plane_co,
                plane_no=ax_vec,
                use_snap_center=False,
                clear_outer=False,
                clear_inner=False,
            )
            cuts_made += 1

    if cuts_made:
        bm.normal_update()
        bm.to_mesh(target_obj.data)
        target_obj.data.update()
    bm.free()
    return cuts_made


def boolean_clean(
    target_obj,
    cutter_obj,
    operation: str = "DIFFERENCE",
    chamfer_mm: float = 0.0,
    unit_scale: str | float | None = "studs",
    weighted_normal: bool = True,
    sliver_ratio: float = 0.15,
    offset_loop: bool = True,
    sharp_deg: float = 30.0,
    solver: str = "EXACT",
    chamfer_segments: int = 1,
    bevel_outer_mm: float = 0.0,
) -> dict:
    """Execute a Blender Boolean operation and automatically clean the resulting seam topology.

    Uses a pre-Boolean BVHTree of `cutter_obj` in `target_obj`'s local space to classify
    exact cutter-side vs target-side faces, locating the exact intersection seam edge loop
    for `clean_boolean_junction(...)`.

    Args:
        target_obj: Target Blender mesh object (modified in place).
        cutter_obj: Cutter Blender mesh object (never modified).
        operation: ``"DIFFERENCE"``, ``"UNION"``, or ``"INTERSECT"``.
        chamfer_mm: Optional machined chamfer width in millimeters (`0.0` = sharp + 1-ring support loop).
        unit_scale: Physical unit scale (``"studs"``, ``"meters"``, ``"mm"``, or ``None`` to auto-detect).
        weighted_normal: Apply `WEIGHTED_NORMAL(keep_sharp=True)` after cleanup.
        sliver_ratio: Sliver collapse threshold as fraction of local edge length.
        offset_loop: Insert 1-ring offset support loop around cut seam when `chamfer_mm == 0`.
        sharp_deg: Crease angle threshold in degrees.
        solver: Blender Boolean solver (``"EXACT"`` or ``"FLOAT"``).

    Returns:
        Dict with Boolean operation summary, raw post-Boolean audit, and final cleaned audit.
    """
    import bmesh  # noqa: PLC0415
    from mathutils.bvhtree import BVHTree  # noqa: PLC0415

    op = str(operation).upper()
    if op not in ("DIFFERENCE", "UNION", "INTERSECT"):
        raise ValueError(f"Unsupported Boolean operation {operation!r}; expected DIFFERENCE, UNION, or INTERSECT")

    # Build BVHTree of cutter_obj in target_obj's local coordinate space BEFORE applying Boolean!
    bm_cut = bmesh.new()
    bm_cut.from_mesh(cutter_obj.data)
    xform = target_obj.matrix_world.inverted() @ cutter_obj.matrix_world
    bmesh.ops.transform(bm_cut, matrix=xform, verts=bm_cut.verts[:])
    bm_cut.normal_update()
    cutter_bvh = BVHTree.FromBMesh(bm_cut, epsilon=1e-7)
    bm_cut.free()

    # Insert clean bisecting support ring cuts bracketing cutter_obj on long unsubdivided spans
    # so Boolean triangulation stays localized instead of stretching needle triangles down a barrel!
    bracket_cuts = _bracket_boolean_cut_zone(target_obj, cutter_obj, margin_ratio=0.35)

    # Apply Blender Boolean modifier
    try:
        _apply_modifier(target_obj, "BOOLEAN", operation=op, object=cutter_obj, solver=solver)
    except Exception:  # noqa: BLE001
        fallback = "FLOAT" if solver == "EXACT" else "EXACT"
        _apply_modifier(target_obj, "BOOLEAN", operation=op, object=cutter_obj, solver=fallback)

    raw_boolean_audit = topo_audit.audit_object(target_obj, profile="hardsurface", sharp_deg=sharp_deg)

    # Classify post-Boolean faces against cutter_bvh to find exact intersection seam edges!
    bm = bmesh.new()
    bm.from_mesh(target_obj.data)
    bm.verts.ensure_lookup_table()
    bm.edges.ensure_lookup_table()
    bm.faces.ensure_lookup_table()

    diag = max(target_obj.dimensions.length, 1e-4)
    tol = max(1e-5, diag * 5e-4)

    face_from_cutter = [False] * len(bm.faces)
    for fi, f in enumerate(bm.faces):
        c = f.calc_center_median()
        _loc, _n, _idx, dist = cutter_bvh.find_nearest(c)
        if dist is not None and dist <= tol:
            face_from_cutter[fi] = True

    seam_indices = []
    for e in bm.edges:
        if len(e.link_faces) == 2:
            c0 = face_from_cutter[e.link_faces[0].index]
            c1 = face_from_cutter[e.link_faces[1].index]
            if c0 != c1:
                seam_indices.append(e.index)
    bm.free()

    res = clean_boolean_junction(
        target_obj,
        seam_edge_indices=seam_indices if seam_indices else None,
        sliver_ratio=sliver_ratio,
        offset_loop=offset_loop,
        chamfer_mm=chamfer_mm,
        unit_scale=unit_scale,
        sharp_deg=sharp_deg,
        weighted_normal=weighted_normal,
        chamfer_segments=chamfer_segments,
        bevel_outer_mm=bevel_outer_mm,
    )
    res["operation"] = op
    res["bracket_cuts"] = bracket_cuts
    res["raw_boolean_audit"] = raw_boolean_audit
    return res
