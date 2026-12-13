"""cad_retopo.py — Semantic B-rep CAD retopology for Parallax.

Consumes optional semantic B-rep metadata emitted by `kit/tools/cad_run.py --meta <path.json>`
(or infers face semantics directly from dihedral/curvature clusters when metadata is absent)
and reconstructs clean game-ready quad-dominant hard-surface topology:

  1. Cylindrical B-rep faces -> radius-matched uniform quad rings (clean longitudinal loops).
  2. Fillet / torus strips -> clean uniform quad ribbons along the blend spine.
  3. Planar B-rep faces with holes -> concentric quad support loops & orthogonal bridge cuts
     via `topo_holes.retopo_planar_holes(...)`.
  4. Sharp B-rep edge creases -> synced sharp/UV-seam flags + `WeightedNormal(keep_sharp=True)`.
"""

from __future__ import annotations

import json
import math
import os
import sys
from collections import deque

import numpy as np

_HERE = os.path.dirname(os.path.abspath(__file__))
if _HERE not in sys.path:
    sys.path.insert(0, _HERE)

import retopo_hardsurface  # noqa: E402
import topo_audit  # noqa: E402
import topo_holes  # noqa: E402
import unit_scale as unit_scale_mod  # noqa: E402

# ---------------------------------------------------------------------------
# Pure-numpy metadata loader & curvature-cluster semantic inference
# ---------------------------------------------------------------------------


def load_brep_metadata(meta_or_path) -> dict | None:
    """Load semantic B-rep metadata from a JSON file path or dict."""
    if meta_or_path is None:
        return None
    if isinstance(meta_or_path, dict):
        return dict(meta_or_path)
    if isinstance(meta_or_path, (str, os.PathLike)):
        path = os.fspath(meta_or_path)
        if not os.path.isfile(path):
            raise FileNotFoundError(f"B-rep metadata file not found: {path}")
        with open(path, encoding="utf-8") as fh:
            data = json.load(fh)
        if not isinstance(data, dict) or "faces" not in data:
            raise ValueError(f"Invalid B-rep metadata JSON in {path}: missing 'faces'")
        return data
    raise TypeError(f"Expected dict, path, or None for meta_or_path; got {type(meta_or_path).__name__}")


def _fit_cylinder_patch(pts: np.ndarray, face_normals: np.ndarray):
    """Fit a cylinder axis, center, radius, and angular arc span from patch vertices & normals.

    For a true cylindrical patch, all face normals are perpendicular to the cylinder axis,
    so the axis is the smallest right-singular vector of the normal matrix.
    Returns dict or None if the patch is not cylindrical.
    """
    if len(pts) < 6 or len(face_normals) < 3:
        return None
    # SVD on face normals: cylindrical normals span a 2D plane perpendicular to axis
    _, svals, vt = np.linalg.svd(face_normals, full_matrices=False)
    if len(svals) < 3 or svals[0] <= 1e-8:
        return None
    # Smallest singular value near zero (normals orthogonal to axis), 2nd significant (curved, not planar)
    if svals[2] / svals[0] > 0.12 or svals[1] / svals[0] < 0.12:
        return None

    axis = vt[2] / max(float(np.linalg.norm(vt[2])), 1e-12)
    # Build 2D basis perpendicular to axis
    ref = np.array([1.0, 0.0, 0.0]) if abs(float(axis[0])) < 0.9 else np.array([0.0, 1.0, 0.0])
    u = np.cross(axis, ref)
    u /= max(float(np.linalg.norm(u)), 1e-12)
    v = np.cross(axis, u)

    # Project vertices to 2D perpendicular plane and solve algebraic circle fit:
    # x^2 + y^2 = 2*cx*x + 2*cy*y + (r^2 - cx^2 - cy^2)
    xy = np.column_stack([pts @ u, pts @ v])
    A = np.column_stack([2.0 * xy[:, 0], 2.0 * xy[:, 1], np.ones(len(xy), dtype=np.float64)])
    b = xy[:, 0] ** 2 + xy[:, 1] ** 2
    try:
        sol, *_ = np.linalg.lstsq(A, b, rcond=None)
    except np.linalg.LinAlgError:
        return None
    cx, cy, c0 = float(sol[0]), float(sol[1]), float(sol[2])
    r2 = c0 + cx * cx + cy * cy
    if r2 <= 1e-12:
        return None
    radius = math.sqrt(r2)
    radii = np.hypot(xy[:, 0] - cx, xy[:, 1] - cy)
    rel_err = float(np.max(np.abs(radii - radius))) / max(radius, 1e-9)
    if rel_err > 0.08:
        return None

    # Measure angular coverage around the cylinder axis
    angs = np.sort(np.arctan2(xy[:, 1] - cy, xy[:, 0] - cx))
    diffs = np.diff(np.append(angs, angs[0] + 2.0 * math.pi))
    max_gap = float(diffs.max()) if len(diffs) else 2.0 * math.pi
    arc_deg = math.degrees(max(0.0, 2.0 * math.pi - max_gap))

    z_mid = float(np.mean(pts @ axis))
    origin = cx * u + cy * v + z_mid * axis
    return {
        "axis_origin": origin.tolist(),
        "axis_dir": axis.tolist(),
        "radius": float(radius),
        "arc_deg": round(arc_deg, 2),
        "fit_rel_err": round(rel_err, 5),
    }


def infer_face_semantics(
    verts,
    polys,
    sharp_deg: float = 30.0,
    flat_deg: float = 2.0,
    mm_per_unit: float = 1.0,
) -> dict:
    """Infer B-rep-equivalent semantic face clusters from raw mesh geometry when metadata is absent.

    Segments faces along sharp dihedral edges (`>= sharp_deg`), then classifies each smooth patch
    as ``planar``, ``cylinder``, ``fillet``, ``torus``, ``sphere``, or ``freeform``.
    """
    pts = np.asarray(verts, dtype=np.float64).reshape(-1, 3)
    poly_list = [tuple(int(i) for i in p) for p in polys]
    nf = len(poly_list)
    if not len(pts) or not nf:
        return {"schema": 1, "source": "inferred", "faces": [], "sharp_face_pairs": [], "sharp_vertex_pairs": []}

    normals = np.zeros((nf, 3), dtype=np.float64)
    areas = np.zeros(nf, dtype=np.float64)
    for fi, poly in enumerate(poly_list):
        if len(poly) < 3:
            continue
        normals[fi] = topo_audit._poly_normal(pts, poly)
        p = pts[np.asarray(poly, dtype=np.int64)]
        p0 = p[0]
        a_sum = 0.0
        for k in range(1, len(p) - 1):
            a_sum += 0.5 * float(np.linalg.norm(np.cross(p[k] - p0, p[k + 1] - p0)))
        areas[fi] = a_sum

    # Build edge -> faces adjacency
    edge_faces: dict[tuple[int, int], list[int]] = {}
    for fi, poly in enumerate(poly_list):
        m = len(poly)
        for k in range(m):
            u, v = poly[k], poly[(k + 1) % m]
            ek = (u, v) if u <= v else (v, u)
            edge_faces.setdefault(ek, []).append(fi)

    cos_sharp = math.cos(math.radians(float(sharp_deg)))
    cos_flat = math.cos(math.radians(float(flat_deg)))
    flat_adj: list[list[int]] = [[] for _ in range(nf)]
    smooth_adj: list[list[int]] = [[] for _ in range(nf)]
    sharp_vertex_pairs: list[list[int]] = []

    for ek, fids in edge_faces.items():
        if len(fids) == 2:
            a, b = fids
            na, nb = normals[a], normals[b]
            if np.linalg.norm(na) > 0.5 and np.linalg.norm(nb) > 0.5:
                dot_ab = float(na @ nb)
                if dot_ab >= cos_flat:
                    flat_adj[a].append(b)
                    flat_adj[b].append(a)
                if dot_ab >= cos_sharp:
                    smooth_adj[a].append(b)
                    smooth_adj[b].append(a)
                else:
                    sharp_vertex_pairs.append([int(ek[0]), int(ek[1])])
            else:
                sharp_vertex_pairs.append([int(ek[0]), int(ek[1])])
        else:
            sharp_vertex_pairs.append([int(ek[0]), int(ek[1])])

    # Pass 1: Extract flat planar clusters FIRST so tangent G1 fillets stay cleanly separated from flat walls!
    visited = np.zeros(nf, dtype=bool)
    face_to_patch = np.full(nf, -1, dtype=np.int64)
    patches: list[list[int]] = []
    patch_is_planar: list[bool] = []

    # A face belongs to a planar face patch if it has coplanar flat neighbors (or is a large isolated flat face
    # not part of a curved strip). To distinguish a flat side wall (2+ coplanar tris or large quad) from a single
    # narrow curved fillet strip segment (1 quad whose normal tilts on both sides), require either:
    # - >= 2 coplanar faces sharing a flat edge, OR
    # - an isolated face bounded entirely by sharp edges (all neighbors >= sharp_deg).
    for seed in range(nf):
        if visited[seed] or np.linalg.norm(normals[seed]) < 0.5:
            continue
        has_flat_nb = bool(flat_adj[seed])
        isolated_sharp = len(smooth_adj[seed]) == 0
        if not has_flat_nb and not isolated_sharp:
            continue
        n0 = normals[seed]
        q = deque([seed])
        visited[seed] = True
        cl = []
        while q:
            cur = q.popleft()
            cl.append(cur)
            for nb in flat_adj[cur]:
                if not visited[nb] and float(normals[nb] @ n0) >= cos_flat:
                    visited[nb] = True
                    q.append(nb)
        # Check whether this flat strip is actually just 1 thin longitudinal strip of a triangulated cylinder/fillet:
        # if all its smooth (non-flat) neighbors curve smoothly on BOTH opposite sides with similar step angles,
        # keep it for Pass 2 curved-patch clustering!
        if len(cl) == 2 and all(len(poly_list[fi]) == 3 for fi in cl):
            # 2 triangles forming 1 quad: check if it has smooth curved neighbors on >= 2 distinct faces
            smooth_outside = [nb for fi in cl for nb in smooth_adj[fi] if nb not in cl]
            if len(smooth_outside) >= 2:
                # Could be a fillet/cylinder strip quad — release to Pass 2 unless it's much wider than neighbors
                my_area = float(areas[cl].sum())
                nb_areas = [float(areas[nb]) for nb in smooth_outside if areas[nb] > 1e-12]
                if nb_areas and my_area < 2.2 * float(np.median(nb_areas)):
                    for fi in cl:
                        visited[fi] = False
                    continue

        pid = len(patches)
        for fi in cl:
            face_to_patch[fi] = pid
        patches.append(cl)
        patch_is_planar.append(True)

    # Pass 2: Flood-fill remaining curved faces into smooth patches bounded by planar patches & sharp edges
    for seed in range(nf):
        if visited[seed]:
            continue
        q = deque([seed])
        visited[seed] = True
        cl = []
        while q:
            cur = q.popleft()
            cl.append(cur)
            for nb in smooth_adj[cur]:
                if not visited[nb]:
                    visited[nb] = True
                    q.append(nb)
        pid = len(patches)
        for fi in cl:
            face_to_patch[fi] = pid
        patches.append(cl)
        patch_is_planar.append(False)

    # Track sharp patch pairs
    sharp_patch_pairs = set()
    for u, v in sharp_vertex_pairs:
        fids = edge_faces.get((u, v), [])
        if len(fids) == 2:
            p0, p1 = int(face_to_patch[fids[0]]), int(face_to_patch[fids[1]])
            if p0 >= 0 and p1 >= 0 and p0 != p1:
                sharp_patch_pairs.add((min(p0, p1), max(p0, p1)))

    # Classify each patch
    face_records = []
    for pid, cl in enumerate(patches):
        cl_ns = normals[cl]
        ok_n = np.linalg.norm(cl_ns, axis=1) > 0.5
        cl_ns = cl_ns[ok_n]
        cl_verts = sorted({v for fi in cl for v in poly_list[fi]})
        cl_pts = pts[cl_verts]
        patch_area = float(areas[cl].sum())
        center = cl_pts.mean(axis=0) if len(cl_pts) else np.zeros(3)

        geom_type = "freeform"
        semantic = "freeform"
        extra: dict = {}

        if len(cl_ns):
            mean_n = cl_ns.mean(axis=0)
            mn_len = float(np.linalg.norm(mean_n))
            if mn_len > 0.5:
                mean_n /= mn_len
                if float((cl_ns @ mean_n).min()) >= cos_flat:
                    geom_type = "planar"
                    semantic = "planar"
                    extra["normal"] = mean_n.tolist()

        if geom_type == "freeform" and len(cl_ns) >= 3:
            cyl = _fit_cylinder_patch(cl_pts, cl_ns)
            if cyl is not None:
                geom_type = "cylinder"
                # Partial narrow curved strip (<= 135 deg) -> fillet blend; wider -> cylinder
                semantic = "fillet" if cyl["arc_deg"] <= 135.0 else "cylinder"
                extra["axis_origin_mm"] = [round(x * mm_per_unit, 4) for x in cyl["axis_origin"]]
                extra["axis_dir"] = [round(x, 6) for x in cyl["axis_dir"]]
                extra["radius_mm"] = round(cyl["radius"] * mm_per_unit, 4)
                extra["arc_deg"] = cyl["arc_deg"]
            else:
                # Check spherical / toroidal fillet heuristics
                c_est = cl_pts.mean(axis=0)
                dists = np.linalg.norm(cl_pts - c_est, axis=1)
                mean_d = float(dists.mean()) if len(dists) else 0.0
                if mean_d > 1e-6 and float(np.max(np.abs(dists - mean_d))) / mean_d < 0.06:
                    geom_type = "sphere"
                    semantic = "sphere"
                    extra["radius_mm"] = round(mean_d * mm_per_unit, 4)
                else:
                    # Check if elongated smooth curved ribbon (torus/fillet) via bbox aspect
                    ext = np.sort(cl_pts.max(axis=0) - cl_pts.min(axis=0))
                    if ext[2] > 1e-6 and ext[1] / ext[2] < 0.35:
                        geom_type = "torus"
                        semantic = "fillet"

        face_records.append(
            {
                "face_id": pid,
                "geom_type": geom_type,
                "semantic": semantic,
                "poly_indices": cl,
                "tri_count": sum(max(0, len(poly_list[fi]) - 2) for fi in cl),
                "area_mm2": round(patch_area * (mm_per_unit ** 2), 4),
                "center_mm": [round(float(x) * mm_per_unit, 4) for x in center],
                **extra,
            }
        )

    return {
        "schema": 1,
        "source": "inferred",
        "face_count": len(face_records),
        "faces": face_records,
        "sharp_face_pairs": [[a, b] for a, b in sorted(sharp_patch_pairs)],
        "sharp_vertex_pairs": sharp_vertex_pairs,
    }


def summarize_metadata(meta: dict) -> dict:
    """Count faces and triangles per semantic category (`planar`, `cylinder`, `fillet`, `cone`, `torus`, `sphere`, `freeform`)."""
    by_sem: dict[str, int] = {}
    tris_by_sem: dict[str, int] = {}
    for rec in meta.get("faces", []):
        sem = str(rec.get("semantic", rec.get("geom_type", "freeform")))
        by_sem[sem] = by_sem.get(sem, 0) + 1
        tris_by_sem[sem] = tris_by_sem.get(sem, 0) + int(rec.get("tri_count", 0))
    return {"face_counts": by_sem, "tri_counts": tris_by_sem}


# ---------------------------------------------------------------------------
# Blender bmesh reconstruction passes
# ---------------------------------------------------------------------------


def _collapse_micro_boolean_rim_edges(bm, diag: float, sharp_deg: float = 30.0) -> int:
    """Collapse microscopic hairline boolean-split edges on sharp hole/boss rims (e.g. < 20% of neighbor rim length)."""
    import bmesh  # noqa: PLC0415

    collapsed = 0
    cos_sharp = math.cos(math.radians(float(sharp_deg)))
    max_micro = max(diag * 0.012, 1e-4)
    for _ in range(4):
        bm.edges.ensure_lookup_table()
        bm.faces.ensure_lookup_table()
        bm.normal_update()
        candidates = []
        for e in bm.edges:
            if not e.is_valid or len(e.link_faces) != 2:
                continue
            el = e.calc_length()
            if el <= 1e-12 or el > max_micro:
                continue
            f0, f1 = e.link_faces[0], e.link_faces[1]
            if f0.normal.length < 0.5 or f1.normal.length < 0.5:
                continue
            # Must be a sharp rim edge (planar cap meeting cylinder/wall)
            if f0.normal.dot(f1.normal) > cos_sharp:
                continue
            # Compare against adjacent sharp rim edges sharing a vertex with `e`
            adj_sharp_lens = []
            for v in e.verts:
                for ne in v.link_edges:
                    if ne == e or not ne.is_valid or len(ne.link_faces) != 2:
                        continue
                    nf0, nf1 = ne.link_faces[0], ne.link_faces[1]
                    if nf0.normal.length > 0.5 and nf1.normal.length > 0.5 and nf0.normal.dot(nf1.normal) <= cos_sharp:
                        adj_sharp_lens.append(ne.calc_length())
            if len(adj_sharp_lens) >= 2:
                med_adj = float(np.median(adj_sharp_lens))
                if med_adj > 1e-9 and el < 0.42 * med_adj:
                    candidates.append((el, e))
        if not candidates:
            break
        candidates.sort(key=lambda t: t[0])
        did_any = False
        for _el, e in candidates:
            if not e.is_valid:
                continue
            try:
                bmesh.ops.collapse(bm, edges=[e], uvs=True)
                collapsed += 1
                did_any = True
            except Exception:  # noqa: BLE001
                pass
        if not did_any:
            break
    if collapsed > 0:
        bmesh.ops.dissolve_degenerate(bm, dist=1e-6, edges=bm.edges[:])
        bm.normal_update()
    return collapsed


def _collapse_bevel_miter_slivers(bm, max_edge_len: float, min_angle_deg: float = 8.0) -> int:
    """Collapse ultra-thin bevel-miter sliver faces (tris or skewed quads with shortest edge <= max_edge_len)."""
    import bmesh  # noqa: PLC0415

    collapsed = 0
    for _ in range(8):
        bm.verts.ensure_lookup_table()
        bm.edges.ensure_lookup_table()
        bm.faces.ensure_lookup_table()
        bm.normal_update()
        pts = np.array([tuple(v.co) for v in bm.verts], dtype=np.float64)
        polys = [tuple(v.index for v in f.verts) for f in bm.faces]
        if not len(pts) or not polys:
            break
        tris, owners = topo_audit._fan_polys(polys)
        sl = topo_audit.sliver_triangles(pts, tris, min_angle_deg=min_angle_deg)
        good_q = topo_audit._good_quad_polys(pts, polys)
        sl_fids = {int(owners[i]) for i in np.flatnonzero(sl["mask"]) if int(owners[i]) not in good_q}
        if not sl_fids:
            break
        target_edges = []
        seen_e = set()
        for fi in sl_fids:
            f = bm.faces[fi]
            if not f.is_valid:
                continue
            short_e = min(f.edges, key=lambda e: e.calc_length())
            el = short_e.calc_length()
            if (
                short_e.is_valid
                and short_e not in seen_e
                and not short_e.is_boundary
                and len(short_e.link_faces) == 2
                and el <= max_edge_len
            ):
                seen_e.add(short_e)
                target_edges.append((el, short_e))
        if not target_edges:
            break
        target_edges.sort(key=lambda t: t[0])
        did_any = False
        for _l, e in target_edges:
            if not e.is_valid:
                continue
            try:
                bmesh.ops.collapse(bm, edges=[e], uvs=True)
                collapsed += 1
                did_any = True
            except Exception:  # noqa: BLE001
                pass
        if not did_any:
            break
    if collapsed > 0:
        bmesh.ops.dissolve_degenerate(bm, dist=1e-6, edges=bm.edges[:])
        bm.normal_update()
    return collapsed


def _apply_weighted_normal(obj) -> bool:
    import bpy  # noqa: PLC0415

    if obj.data.users != 1 or not len(obj.data.polygons):
        return False
    mod = obj.modifiers.new("cad_weighted_normal", "WEIGHTED_NORMAL")
    mod.mode = "FACE_AREA"
    mod.weight = 50
    mod.keep_sharp = True
    bpy.ops.object.select_all(action="DESELECT")
    obj.select_set(True)
    bpy.context.view_layer.objects.active = obj
    with bpy.context.temp_override(object=obj, active_object=obj, selected_objects=[obj]):
        bpy.ops.object.modifier_apply(modifier=mod.name)
    return True


def _resolve_patch_bmfaces(bm, meta: dict) -> dict[int, list]:
    """Map each metadata `face_id` to its list of live `BMFace` objects."""
    bm.faces.ensure_lookup_table()
    nf = len(bm.faces)
    patch_faces: dict[int, list] = {}
    for rec in meta.get("faces", []):
        fid = int(rec["face_id"])
        if "poly_indices" in rec:
            patch_faces[fid] = [bm.faces[i] for i in rec["poly_indices"] if 0 <= int(i) < nf and bm.faces[i].is_valid]
        elif "tri_start" in rec and "tri_end" in rec:
            ts = max(0, int(rec["tri_start"]))
            te = min(nf, int(rec["tri_end"]))
            patch_faces[fid] = [bm.faces[i] for i in range(ts, te) if bm.faces[i].is_valid]
        else:
            patch_faces[fid] = []
    return patch_faces


def _mark_brep_creases(bm, meta: dict, sharp_deg: float = 30.0) -> tuple[int, int]:
    """Mark sharp edges from B-rep metadata (face pairs / vertex pairs) + dihedral threshold."""
    bm.verts.ensure_lookup_table()
    bm.edges.ensure_lookup_table()
    bm.faces.ensure_lookup_table()
    bm.normal_update()

    sharp_edge_set = set()
    # 1. Exact sharp vertex pairs (if mesh vertex indices align with welded metadata)
    nv = len(bm.verts)
    for pair in meta.get("sharp_vertex_pairs", []):
        if len(pair) != 2:
            continue
        u, v = int(pair[0]), int(pair[1])
        if 0 <= u < nv and 0 <= v < nv:
            e = bm.edges.get((bm.verts[u], bm.verts[v]))
            if e is not None and e.is_valid:
                sharp_edge_set.add(e)

    # 2. Exact sharp face pairs (boundaries between two B-rep faces listed in sharp_face_pairs)
    sharp_fp = {(min(int(a), int(b)), max(int(a), int(b))) for a, b in meta.get("sharp_face_pairs", []) if a != b}
    if sharp_fp:
        patch_faces = _resolve_patch_bmfaces(bm, meta)
        face_owner = {}
        for fid, flist in patch_faces.items():
            for f in flist:
                face_owner[f] = fid
        for e in bm.edges:
            if len(e.link_faces) == 2:
                f0 = face_owner.get(e.link_faces[0])
                f1 = face_owner.get(e.link_faces[1])
                if f0 is not None and f1 is not None and f0 != f1:
                    if (min(f0, f1), max(f0, f1)) in sharp_fp:
                        sharp_edge_set.add(e)

    # 3. Dihedral fallback (>= sharp_deg) & boundary edges
    cos_sharp = math.cos(math.radians(float(sharp_deg)))
    for e in bm.edges:
        if not e.is_valid:
            continue
        if e.is_boundary:
            sharp_edge_set.add(e)
        elif len(e.link_faces) == 2:
            n0, n1 = e.link_faces[0].normal, e.link_faces[1].normal
            if n0.length > 0.5 and n1.length > 0.5 and n0.dot(n1) <= cos_sharp:
                sharp_edge_set.add(e)

    sharp_count = 0
    seam_count = 0
    for e in bm.edges:
        if not e.is_valid:
            continue
        if e in sharp_edge_set:
            e.smooth = False
            e.seam = True
            sharp_count += 1
        else:
            e.smooth = True
            e.seam = False
        if e.seam:
            seam_count += 1
    return sharp_count, seam_count


def _quadrangulate_patch(bm, faces: list, max_face_deg: float = 35.0, max_shape_deg: float = 55.0) -> int:
    """Convert triangulated CAD face patch into clean uniform quad ribbons/rings without crossing sharp borders."""
    import bmesh  # noqa: PLC0415

    tris = [f for f in faces if f.is_valid and len(f.verts) == 3]
    if len(tris) < 2:
        return 0
    before_tris = len(tris)
    bmesh.ops.join_triangles(
        bm,
        faces=tris,
        cmp_seam=True,
        cmp_sharp=True,
        cmp_uvs=False,
        cmp_vcols=False,
        cmp_materials=True,
        angle_face_threshold=math.radians(float(max_face_deg)),
        angle_shape_threshold=math.radians(float(max_shape_deg)),
    )
    after_tris = sum(1 for f in faces if f.is_valid and len(f.verts) == 3)
    return max(0, (before_tris - after_tris) // 2)


def _coarsen_curved_patch_ribs(
    bm,
    faces: list,
    target_segs: int,
    is_closed: bool = True,
    axis_dir=None,
    axis_origin=None,
) -> tuple[int, int]:
    """Step an over-tessellated CAD cylinder or fillet quad ribbon cleanly down to `target_segs` strips.

    Groups interior longitudinal ribs (edges between faces curving around the cylinder/fillet axis)
    by angular order and dissolves excess columns cleanly without breaking watertightness.
    """
    import bmesh  # noqa: PLC0415

    face_set = {f for f in faces if f.is_valid}
    if len(face_set) < 4:
        return 0, 0

    # Collect smooth interior edges whose 2 incident faces actually turn (longitudinal ribs, not axial rings!)
    cos_turn = math.cos(math.radians(1.2))
    rib_edges = []
    for f in face_set:
        for e in f.edges:
            if not e.is_valid or not e.smooth or len(e.link_faces) != 2:
                continue
            f0, f1 = e.link_faces[0], e.link_faces[1]
            if f0 in face_set and f1 in face_set:
                if f0.normal.length > 0.5 and f1.normal.length > 0.5 and f0.normal.dot(f1.normal) < cos_turn:
                    rib_edges.append(e)
    rib_edges = sorted(
        set(rib_edges),
        key=lambda e: (
            min(e.verts[0].index, e.verts[1].index),
            max(e.verts[0].index, e.verts[1].index),
        ),
    )
    if not rib_edges:
        return 0, 0

    # Estimate axis direction from rib edge directions if not provided
    if axis_dir is not None and float(np.linalg.norm(axis_dir)) > 0.5:
        ax = np.asarray(axis_dir, dtype=np.float64)
        ax = ax / float(np.linalg.norm(ax))
    else:
        e0 = rib_edges[0]
        d0 = np.array(tuple(e0.verts[1].co - e0.verts[0].co), dtype=np.float64)
        if float(np.linalg.norm(d0)) < 1e-9:
            return 0, 0
        ax = d0 / float(np.linalg.norm(d0))

    # Filter ribs aligned with `ax` (longitudinal spine edges) and group connected colinear chains into columns
    aligned = []
    for e in rib_edges:
        d = np.array(tuple(e.verts[1].co - e.verts[0].co), dtype=np.float64)
        ln = float(np.linalg.norm(d))
        if ln > 1e-9 and abs(float(np.dot(d / ln, ax))) > 0.92:
            aligned.append(e)
    if not aligned:
        return 0, 0

    aligned_set = set(aligned)
    visited = set()
    columns = []
    for seed in aligned:
        if seed in visited:
            continue
        comp = []
        q = deque([seed])
        visited.add(seed)
        while q:
            ce = q.popleft()
            comp.append(ce)
            for v in ce.verts:
                for ne in v.link_edges:
                    if ne in aligned_set and ne not in visited:
                        visited.add(ne)
                        q.append(ne)
        columns.append(comp)

    n_cols = len(columns)
    min_needed = max(4, int(target_segs)) if is_closed else max(2, int(target_segs) - 1)
    if n_cols <= min_needed or (n_cols - min_needed) < 2:
        return 0, 0

    # Sort columns angularly around the cylinder/fillet axis
    all_pts = np.array([tuple(v.co) for f in face_set for v in f.verts], dtype=np.float64)
    origin = np.asarray(axis_origin, dtype=np.float64) if axis_origin is not None else all_pts.mean(axis=0)
    ref = np.array([1.0, 0.0, 0.0]) if abs(float(ax[0])) < 0.9 else np.array([0.0, 1.0, 0.0])
    u_ax = np.cross(ax, ref)
    u_ax /= max(float(np.linalg.norm(u_ax)), 1e-12)
    v_ax = np.cross(ax, u_ax)

    col_angles = []
    for ci, comp in enumerate(columns):
        pts_c = np.array([tuple(0.5 * (e.verts[0].co + e.verts[1].co)) for e in comp], dtype=np.float64).mean(axis=0)
        rel = pts_c - origin
        ang = math.atan2(float(np.dot(rel, v_ax)), float(np.dot(rel, u_ax)))
        col_angles.append((ang, ci))
    col_angles.sort(key=lambda t: t[0])

    # For closed cylinders, rotate so index 0 sits closest to angle 0 (canonical +U axis),
    # guaranteeing deterministic cardinal-axis-aligned vertices across runs!
    if is_closed and len(col_angles) >= 4:
        best_start = min(range(len(col_angles)), key=lambda i: abs(col_angles[i][0]))
        col_angles = col_angles[best_start:] + col_angles[:best_start]
    # For open fillet arcs, unwrap across the largest angular gap so indices run 0..n_cols-1 monotonically
    elif not is_closed and len(col_angles) >= 2:
        angs = [a for a, _ in col_angles]
        gaps = [(angs[(k + 1) % len(angs)] - angs[k]) % (2.0 * math.pi) for k in range(len(angs))]
        split_k = int(np.argmax(gaps))
        col_angles = col_angles[split_k + 1 :] + col_angles[: split_k + 1]

    ordered_cols = [columns[ci] for _, ci in col_angles]
    keep_count = min_needed
    if is_closed:
        keep_idx = {int(round(k * n_cols / float(keep_count))) % n_cols for k in range(keep_count)}
    else:
        keep_idx = {int(round((k + 1) * (n_cols + 1) / float(keep_count + 1))) - 1 for k in range(keep_count)}
        keep_idx = {max(0, min(n_cols - 1, i)) for i in keep_idx}

    # Never dissolve a column whose rim vertex anchors a cross-patch bridge edge (prevents T-junction n-gons!)
    for idx_c, comp in enumerate(ordered_cols):
        if idx_c in keep_idx:
            continue
        comp_set = set(comp)
        for e in comp:
            for v in e.verts:
                # Any vertex with >3 incident edges (e.g. touching a planar hole bridge edge) must be kept
                non_comp_edges = [ne for ne in v.link_edges if ne not in comp_set]
                if len(non_comp_edges) > 2:
                    keep_idx.add(idx_c)
                    break
            if idx_c in keep_idx:
                break

    to_dissolve = []
    for idx_c, comp in enumerate(ordered_cols):
        if idx_c not in keep_idx:
            to_dissolve.extend(comp)

    valid_d = [e for e in to_dissolve if e.is_valid]
    if not valid_d:
        return 0, 0
    touched_verts = list({v for e in valid_d for v in e.verts if v.is_valid})
    try:
        bmesh.ops.dissolve_edges(bm, edges=valid_d, use_verts=True, use_face_split=False)
        val2 = [v for v in touched_verts if v.is_valid and len(v.link_edges) == 2]
        if val2:
            bmesh.ops.dissolve_verts(bm, verts=val2, use_face_split=False, use_boundary_tear=False)
        return 1, len(valid_d)
    except Exception:
        return 0, 0


def _step_cylinder_patch(
    bm,
    faces: list,
    radius_studs: float | None,
    min_segs: int = 8,
    max_segs: int = 32,
) -> tuple[int, int]:
    """Dissolve excess longitudinal ribs on a quad-reconstructed cylindrical patch to match radius target."""
    import bmesh  # noqa: PLC0415

    face_set = {f for f in faces if f.is_valid}
    if not face_set:
        return 0, 0
    # Candidate interior smooth edges within this cylinder patch
    patch_edges = {
        e
        for f in face_set
        for e in f.edges
        if e.is_valid and e.smooth and len(e.link_faces) == 2 and e.link_faces[0] in face_set and e.link_faces[1] in face_set
    }
    visited = set()
    stepped = 0
    dissolved = 0

    for seed in list(patch_edges):
        if not seed.is_valid or seed in visited:
            continue
        ring = retopo_hardsurface._trace_quad_ring(seed)
        if not ring:
            continue
        for e in ring:
            visited.add(e)
        circ = retopo_hardsurface._is_circular_edge_loop(ring)
        if circ is None:
            continue
        _center, r_scene, _axis = circ
        r_for_target = radius_studs if (radius_studs is not None and radius_studs > 0.0) else r_scene
        n_segs = len(ring)
        target = retopo_hardsurface.target_cylinder_segments(r_for_target, min_segs=min_segs, max_segs=max_segs)
        if n_segs <= target or n_segs - target < 4:
            continue

        keep_indices = {int(round(k * n_segs / target)) % n_segs for k in range(target)}
        dissolve_set = set()
        for idx, rib in enumerate(ring):
            if idx in keep_indices:
                continue
            dissolve_set.add(rib)
            for end_v in (rib.verts[0], rib.verts[1]):
                cur_v = end_v
                cur_e = rib
                for _ in range(128):
                    if len(cur_v.link_edges) != 4:
                        break
                    d_cur = (cur_e.verts[1].co - cur_e.verts[0].co).normalized()
                    nxt_e = None
                    for cand in cur_v.link_edges:
                        if cand == cur_e or not cand.is_valid:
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

        valid_d = [e for e in dissolve_set if e.is_valid]
        if valid_d:
            bmesh.ops.dissolve_edges(bm, edges=valid_d, use_verts=True, use_face_split=False)
            stepped += 1
            dissolved += len(valid_d)

    return stepped, dissolved


def _ensure_uvs_and_sync_seams(bm, sharp_deg: float = 30.0) -> tuple[int, int]:
    """Guarantee valid distortion-free UVs exist and synchronize sharp creases <-> UV seams 100%."""
    if len(bm.verts) and len(bm.faces):
        uv_layer = bm.loops.layers.uv.active
        needs_uv = False
        if uv_layer is None:
            uv_layer = bm.loops.layers.uv.new("UVMap")
            needs_uv = True
        else:
            f0 = next((f for f in bm.faces if f.is_valid), None)
            if f0 is not None:
                uvs = [lp[uv_layer].uv for lp in f0.loops]
                if all((u - uvs[0]).length < 1e-7 for u in uvs[1:]):
                    needs_uv = True
        if needs_uv:
            coords = np.array([tuple(v.co) for v in bm.verts if v.is_valid], dtype=np.float64)
            lo = coords.min(axis=0)
            hi = coords.max(axis=0)
            span = max(float(np.max(hi - lo)), 1e-6)
            inv = 1.0 / span
            for f in bm.faces:
                if not f.is_valid:
                    continue
                n = f.normal
                ax, ay, az = abs(n.x), abs(n.y), abs(n.z)
                if az >= ax and az >= ay:
                    for lp in f.loops:
                        p = lp.vert.co
                        lp[uv_layer].uv = ((p.x - lo[0]) * inv, (p.y - lo[1]) * inv)
                elif ay >= ax and ay >= az:
                    for lp in f.loops:
                        p = lp.vert.co
                        lp[uv_layer].uv = ((p.x - lo[0]) * inv, (p.z - lo[2]) * inv)
                else:
                    for lp in f.loops:
                        p = lp.vert.co
                        lp[uv_layer].uv = ((p.y - lo[1]) * inv, (p.z - lo[2]) * inv)
    return topo_holes._mark_sharp_and_seams(bm, sharp_deg=sharp_deg)


def _rebuild_convex_caps_grid_fill(obj, flat_deg: float = 1.0, sharp_deg: float = 30.0) -> int:
    """Replace triangulated or fan-hubbed convex hole-free planar caps with hub-free grid-fill quads."""
    import bmesh  # noqa: PLC0415

    bm_cap = bmesh.new()
    bm_cap.from_mesh(obj.data)
    bm_cap.normal_update()
    topo_holes._mark_sharp_and_seams(bm_cap, sharp_deg=sharp_deg)
    cos_fl = math.cos(math.radians(max(1.5, flat_deg)))
    visited_c = set()
    cap_clusters = []

    for f in bm_cap.faces:
        if f in visited_c or not f.is_valid or f.normal.length < 0.5:
            continue
        n0 = f.normal.normalized()
        q_c = deque([f])
        visited_c.add(f)
        cl_c = []
        while q_c:
            cf = q_c.popleft()
            cl_c.append(cf)
            for e in cf.edges:
                if e.smooth and not e.seam and len(e.link_faces) == 2:
                    o2 = e.link_faces[0] if e.link_faces[1] == cf else e.link_faces[1]
                    if (
                        o2 not in visited_c
                        and o2.is_valid
                        and o2.material_index == cf.material_index
                        and o2.normal.length > 0.5
                        and o2.normal.normalized().dot(n0) >= cos_fl
                    ):
                        visited_c.add(o2)
                        q_c.append(o2)
        if len(cl_c) >= 4:
            cap_clusters.append(cl_c)

    rebuilt = 0
    for cl_c in cap_clusters:
        fset = {f for f in cl_c if f.is_valid}
        if len(fset) < 4:
            continue
        int_es = list(
            {
                e
                for f in fset
                for e in f.edges
                if e.is_valid and len(e.link_faces) == 2 and e.link_faces[0] in fset and e.link_faces[1] in fset
            }
        )
        b_edges = {
            e for f in fset for e in f.edges if e.is_valid and (len(e.link_faces) != 2 or any(lf not in fset for lf in e.link_faces))
        }
        if len(b_edges) < 8 or (len(b_edges) % 2) != 0 or not int_es:
            continue

        # Ensure strictly 1 boundary loop (hole-free planar cap)
        adj_b: dict = {}
        for e in b_edges:
            adj_b.setdefault(e.verts[0], []).append(e)
            adj_b.setdefault(e.verts[1], []).append(e)
        if any(len(es) != 2 for es in adj_b.values()):
            continue
        ev_b = set()
        n_loops = 0
        for e in b_edges:
            if e in ev_b:
                continue
            n_loops += 1
            qe = deque([e])
            ev_b.add(e)
            while qe:
                ce = qe.popleft()
                for vv in ce.verts:
                    for ne in adj_b.get(vv, ()):
                        if ne not in ev_b:
                            ev_b.add(ne)
                            qe.append(ne)
        if n_loops != 1:
            continue

        # Check convexity before mutating
        sample_f = next(iter(fset))
        norm_c = sample_f.normal.normalized()
        mat_c = sample_f.material_index
        # Walk ordered boundary loop
        start_v = next(iter(adj_b.keys()))
        loop_vs = [start_v]
        prev_v = None
        cur_v = start_v
        while True:
            nxt_v = None
            for e in adj_b[cur_v]:
                ov = e.other_vert(cur_v)
                if ov != prev_v:
                    nxt_v = ov
                    break
            if nxt_v is None or nxt_v == start_v:
                break
            loop_vs.append(nxt_v)
            prev_v = cur_v
            cur_v = nxt_v
        if len(loop_vs) != len(b_edges):
            continue
        # Ensure CCW around norm_c
        cent_c = sum((v.co for v in loop_vs), loop_vs[0].co * 0.0) / float(len(loop_vs))
        signed_a = sum(
            (loop_vs[k].co - cent_c).cross(loop_vs[(k + 1) % len(loop_vs)].co - cent_c).dot(norm_c)
            for k in range(len(loop_vs))
        )
        if signed_a < 0.0:
            loop_vs.reverse()
        n_c = len(loop_vs)
        is_conv = all(
            (loop_vs[(k + 1) % n_c].co - loop_vs[k].co).cross(loop_vs[(k + 2) % n_c].co - loop_vs[(k + 1) % n_c].co).dot(norm_c) >= -1e-6
            for k in range(n_c)
        )
        if not is_conv:
            continue

        # Skip flat rectangular side walls (<= 4 true corners with collinear subdivisions):
        # Coons grid-fill is meant for circular/rounded caps (6+ true corners), not flat side rectangles.
        true_corners = 0
        cos_collinear = math.cos(math.radians(10.0))
        for k in range(n_c):
            d0 = loop_vs[k].co - loop_vs[(k - 1) % n_c].co
            d1 = loop_vs[(k + 1) % n_c].co - loop_vs[k].co
            if d0.length > 1e-8 and d1.length > 1e-8 and d0.normalized().dot(d1.normalized()) < cos_collinear:
                true_corners += 1
        if true_corners <= 4:
            continue

        # Remove interior faces & orphaned interior verts, then fill with a hub-free
        # arc-length Coons quad patch (0 fan hubs, 0 star poles, 0 slivers, 100% quads!)
        int_verts = list({v for f in fset for v in f.verts if v.is_valid and v not in adj_b})
        for f in list(fset):
            if f.is_valid:
                bm_cap.faces.remove(f)
        for v in int_verts:
            if v.is_valid and not v.link_faces:
                bm_cap.verts.remove(v)

        new_fs = []
        # Project ordered CCW boundary loop to local 2D PCA plane for Coons quad grid construction
        pts_3d = np.array([tuple(v.co) for v in loop_vs], dtype=np.float64)
        mean_3d = pts_3d.mean(axis=0)
        rel_3d = pts_3d - mean_3d
        # Build orthonormal (u_ax, v_ax) in cap plane perpendicular to norm_c
        n_np = np.array([float(norm_c.x), float(norm_c.y), float(norm_c.z)], dtype=np.float64)
        ref = np.array([1.0, 0.0, 0.0]) if abs(n_np[0]) < 0.9 else np.array([0.0, 1.0, 0.0])
        u0 = np.cross(n_np, ref)
        u0 /= max(float(np.linalg.norm(u0)), 1e-12)
        v0 = np.cross(n_np, u0)
        p2_raw = np.column_stack([rel_3d @ u0, rel_3d @ v0])
        # Align 2D axes to loop's principal axes so corners snap to diagonals cleanly
        _, _, vt2 = np.linalg.svd(p2_raw, full_matrices=False)
        uv2 = p2_raw @ vt2.T
        if np.linalg.det(vt2) < 0.0:
            uv2[:, 1] = -uv2[:, 1]
        ext2 = uv2.max(axis=0) - uv2.min(axis=0)
        mid2 = 0.5 * (uv2.max(axis=0) + uv2.min(axis=0))
        uv_n = (uv2 - mid2[None, :]) / np.maximum(0.5 * ext2[None, :], 1e-9)

        su = max(1, n_c // 4)
        sv = max(1, (n_c // 2) - su)
        c0 = int(np.argmin(np.hypot(uv_n[:, 0] + 1.0, uv_n[:, 1] + 1.0)))
        idx_cyc = [(c0 + k) % n_c for k in range(n_c)]

        def _arclen_param(arr):
            seg_d = np.linalg.norm(np.diff(arr, axis=0), axis=1)
            cum = np.concatenate([[0.0], np.cumsum(seg_d)])
            return cum / max(float(cum[-1]), 1e-12)

        B3 = pts_3d[idx_cyc[0 : su + 1]]
        R3 = pts_3d[idx_cyc[su : su + sv + 1]]
        T3 = pts_3d[idx_cyc[su + sv : 2 * su + sv + 1]][::-1]
        L3 = pts_3d[idx_cyc[2 * su + sv :] + [idx_cyc[0]]][::-1]
        sB, sT = _arclen_param(B3), _arclen_param(T3)
        tL, tR = _arclen_param(L3), _arclen_param(R3)

        grid_v: dict[tuple[int, int], object] = {}
        for i in range(su + 1):
            grid_v[(i, 0)] = loop_vs[idx_cyc[i]]
            grid_v[(i, sv)] = loop_vs[idx_cyc[2 * su + sv - i]]
        for j in range(1, sv):
            grid_v[(su, j)] = loop_vs[idx_cyc[su + j]]
            grid_v[(0, j)] = loop_vs[idx_cyc[(2 * su + 2 * sv - j) % n_c]]

        for i in range(1, su):
            s = 0.5 * (float(sB[i]) + float(sT[i]))
            for j in range(1, sv):
                t = 0.5 * (float(tL[j]) + float(tR[j]))
                pt = (
                    (1.0 - t) * B3[i]
                    + t * T3[i]
                    + (1.0 - s) * L3[j]
                    + s * R3[j]
                    - (
                        (1.0 - s) * (1.0 - t) * B3[0]
                        + s * (1.0 - t) * B3[-1]
                        + s * t * T3[-1]
                        + (1.0 - s) * t * T3[0]
                    )
                )
                grid_v[(i, j)] = bm_cap.verts.new((float(pt[0]), float(pt[1]), float(pt[2])))

        for i in range(su):
            for j in range(sv):
                try:
                    fq = bm_cap.faces.new(
                        (grid_v[(i, j)], grid_v[(i + 1, j)], grid_v[(i + 1, j + 1)], grid_v[(i, j + 1)])
                    )
                    new_fs.append(fq)
                except ValueError:
                    pass

        for nf in new_fs:
            nf.material_index = mat_c
            nf.smooth = True
            nf.normal_update()
            if nf.normal.length > 0.5 and nf.normal.dot(norm_c) < 0.0:
                nf.normal_flip()
        rebuilt += 1

    if rebuilt > 0:
        bmesh.ops.recalc_face_normals(bm_cap, faces=bm_cap.faces[:])
        bm_cap.normal_update()
        _ensure_uvs_and_sync_seams(bm_cap, sharp_deg=sharp_deg)
        bm_cap.to_mesh(obj.data)
        obj.data.update()
    bm_cap.free()
    return rebuilt


def _rebuild_annular_single_hole_caps(obj, flat_deg: float = 1.0, sharp_deg: float = 30.0, ring_width_ratio: float = 0.35) -> tuple[int, int]:
    """Rebuild convex planar faces containing 1 single inner hole into a clean concentric quad collar
    plus a monotonic angular radial-quad bridge (supports both matching `N_out == N_in` AND arbitrary
    `N_out != N_in` with max valence <= 5, 0 star poles, 0 radial fan hubs, and 0 slivers!).

    Returns `(holes_processed, rings_added)`.
    """
    import bmesh  # noqa: PLC0415
    from mathutils import Vector  # noqa: PLC0415

    bm = bmesh.new()
    bm.from_mesh(obj.data)
    bm.verts.ensure_lookup_table()
    bm.edges.ensure_lookup_table()
    bm.faces.ensure_lookup_table()
    bm.normal_update()

    pts = np.array([tuple(v.co) for v in bm.verts], dtype=np.float64)
    polys = [tuple(v.index for v in f.verts) for f in bm.faces]
    mats = [f.material_index for f in bm.faces]
    regions = topo_holes.detect_planar_holes(pts, polys, material_indices=mats, flat_deg=flat_deg)

    # Pre-resolve live BMVert/BMFace handles for ALL regions BEFORE mutating `bm`
    pre_regions = []
    for reg in regions:
        if len(reg.get("hole_loops", [])) != 1:
            continue
        out_idx = list(reg["outer_loop"])
        in_idx = list(reg["hole_loops"][0])
        if len(out_idx) < 4 or len(in_idx) < 6 or max(len(out_idx), len(in_idx)) > 3 * min(len(out_idx), len(in_idx)):
            continue
        cl_faces = [bm.faces[fi] for fi in reg["face_indices"] if 0 <= fi < len(bm.faces) and bm.faces[fi].is_valid]
        out_vs = [bm.verts[i] for i in out_idx if 0 <= i < len(bm.verts) and bm.verts[i].is_valid]
        in_vs = [bm.verts[i] for i in in_idx if 0 <= i < len(bm.verts) and bm.verts[i].is_valid]
        if cl_faces and len(out_vs) == len(out_idx) and len(in_vs) == len(in_idx):
            pre_regions.append((reg, cl_faces, out_vs, in_vs))

    holes_done = 0
    rings_done = 0
    rebuilt_plane_keys: set[tuple[float, float, float, float]] = set()
    changed = False

    for reg, cl_faces, out_vs, in_vs in pre_regions:
        cl_faces = [f for f in cl_faces if f.is_valid]
        if not cl_faces or not all(v.is_valid for v in out_vs) or not all(v.is_valid for v in in_vs):
            continue
        n_out = len(out_vs)
        n_in = len(in_vs)
        norm_c = np.asarray(reg["normal"], dtype=np.float64)
        u_ax = np.asarray(reg["u_axis"], dtype=np.float64)
        v_ax = np.asarray(reg["v_axis"], dtype=np.float64)
        mat_c = cl_faces[0].material_index

        p_out = np.array([tuple(v.co) for v in out_vs], dtype=np.float64)
        p_in = np.array([tuple(v.co) for v in in_vs], dtype=np.float64)
        h_ctr = p_in.mean(axis=0)

        def _loop_2d(p3):
            r = p3 - h_ctr[None, :]
            return np.column_stack([r @ u_ax, r @ v_ax])

        o2 = _loop_2d(p_out)
        i2 = _loop_2d(p_in)
        if topo_holes._signed_area_2d(o2) < 0.0:
            out_vs.reverse()
            p_out = p_out[::-1]
            o2 = o2[::-1]
        if topo_holes._signed_area_2d(i2) < 0.0:
            in_vs.reverse()
            p_in = p_in[::-1]
            i2 = i2[::-1]

        # Verify hole center sits strictly inside the outer polygon and outer loop is star-shaped around hole
        if not topo_holes._point_in_polygon_2d(np.zeros(2, dtype=np.float64), o2):
            continue
        # Check monotonic polar angles around h_ctr for both loops
        ang_o = np.arctan2(o2[:, 1], o2[:, 0])
        ang_i = np.arctan2(i2[:, 1], i2[:, 0])
        d_ang_o = (np.diff(np.append(ang_o, ang_o[0])) + 2.0 * math.pi) % (2.0 * math.pi)
        if np.any(d_ang_o >= math.pi):
            continue

        # Compute radial clearance along rays from h_ctr so concentric collar sits cleanly inside outer loop
        r_in_arr = np.linalg.norm(i2, axis=1)
        r_in_mean = float(np.mean(r_in_arr))
        # Ray distance from hole center to outer polygon along each inner vertex angle
        r_out_at_in = np.zeros(n_in, dtype=np.float64)
        for k in range(n_in):
            ray_d = i2[k] / max(float(r_in_arr[k]), 1e-12)
            best_t = float("inf")
            for m in range(n_out):
                a = o2[m]
                b = o2[(m + 1) % n_out]
                ab = b - a
                # Solve t * ray_d = a + s * ab
                det = ray_d[0] * (-ab[1]) - ray_d[1] * (-ab[0])
                if abs(det) < 1e-12:
                    continue
                t_val = (a[0] * (-ab[1]) - a[1] * (-ab[0])) / det
                s_val = (ray_d[0] * a[1] - ray_d[1] * a[0]) / det
                if t_val > 0.0 and -1e-6 <= s_val <= 1.0 + 1e-6:
                    best_t = min(best_t, t_val)
            r_out_at_in[k] = best_t

        if not np.all(np.isfinite(r_out_at_in)) or np.any(r_out_at_in <= r_in_arr * 1.15):
            continue

        # Align cyclic start indices so out_vs[0] and in_vs[0] share closest polar angle
        a0 = float(ang_o[0])
        best_i0 = int(np.argmin(np.abs(((ang_i - a0 + math.pi) % (2.0 * math.pi)) - math.pi)))
        in_vs = in_vs[best_i0:] + in_vs[:best_i0]
        p_in = np.roll(p_in, -best_i0, axis=0)
        i2 = np.roll(i2, -best_i0, axis=0)
        ang_i = np.roll(ang_i, -best_i0)
        r_in_arr = np.roll(r_in_arr, -best_i0)
        r_out_at_in = np.roll(r_out_at_in, -best_i0)

        # Remove old triangulated annular faces & interior vertices
        keep_vs = set(out_vs) | set(in_vs)
        int_vs = list({v for f in cl_faces for v in f.verts if v.is_valid and v not in keep_vs})
        for f in cl_faces:
            if f.is_valid:
                bm.faces.remove(f)
        for v in int_vs:
            if v.is_valid and not v.link_faces:
                bm.verts.remove(v)

        # Build 2 clean concentric buffer rings:
        #   1) `ring1` (n_in verts): concentric support collar around the circular hole
        #   2) `ring2` (n_out verts): smoothed inward offset collar inside the outer rim
        # Bridging `ring1 <-> ring2` connects two smooth oval rings with zero acute corner slivers!
        collar_w = max(0.24, min(0.40, float(ring_width_ratio)))
        ring1 = []
        r1_2d = np.zeros((n_in, 2), dtype=np.float64)
        for k in range(n_in):
            r_c = r_in_arr[k] + min(r_in_mean * collar_w, (r_out_at_in[k] - r_in_arr[k]) * 0.32)
            dir2 = i2[k] / max(float(r_in_arr[k]), 1e-12)
            r1_2d[k] = dir2 * r_c
            p3 = h_ctr + r1_2d[k, 0] * u_ax + r1_2d[k, 1] * v_ax
            ring1.append(bm.verts.new((float(p3[0]), float(p3[1]), float(p3[2]))))

        # Build `ring2` via true mitered inward offset along the CCW outer polygon normals
        # so every outer collar quad stays strictly parallel to the outer silhouette (0 slivers!).
        r_out_arr = np.linalg.norm(o2, axis=1)
        r_max_r1 = float(np.max(np.linalg.norm(r1_2d, axis=1)))
        min_clear = float(np.min(r_out_arr)) - r_max_r1
        off_d = max(0.08 * float(np.min(r_out_arr)), min(min_clear * 0.36, r_in_mean * 0.45))
        r2_2d = np.zeros((n_out, 2), dtype=np.float64)
        for k in range(n_out):
            p_prev = o2[(k - 1) % n_out]
            p_cur = o2[k]
            p_next = o2[(k + 1) % n_out]
            e0 = p_cur - p_prev
            e1 = p_next - p_cur
            l0, l1 = float(np.linalg.norm(e0)), float(np.linalg.norm(e1))
            n0 = np.array([-e0[1], e0[0]]) / max(l0, 1e-12)
            n1 = np.array([-e1[1], e1[0]]) / max(l1, 1e-12)
            miter = n0 + n1
            ml = float(np.linalg.norm(miter))
            if ml > 1e-6:
                miter = miter / ml
                cos_h = max(0.5, float(np.dot(miter, n0)))
                cand = p_cur + miter * (off_d / cos_h)
            else:
                cand = p_cur + n0 * off_d
            if float(np.linalg.norm(cand)) <= r_max_r1 * 1.12 or not topo_holes._point_in_polygon_2d(cand, o2):
                cand = p_cur * 0.78
            r2_2d[k] = cand

        ring2 = []
        for k in range(n_out):
            p3 = h_ctr + r2_2d[k, 0] * u_ax + r2_2d[k, 1] * v_ax
            ring2.append(bm.verts.new((float(p3[0]), float(p3[1]), float(p3[2]))))

        n_vec = Vector((float(norm_c[0]), float(norm_c[1]), float(norm_c[2])))

        def _add_face(vs_tup):
            try:
                f_new = bm.faces.new(vs_tup)
                f_new.material_index = mat_c
                f_new.smooth = True
                f_new.normal_update()
                if f_new.normal.length > 0.5 and f_new.normal.dot(n_vec) < 0.0:
                    f_new.normal_flip()
                return f_new
            except ValueError:
                return None

        # 1. Inner concentric support-loop quads: in_vs -> ring1 (100% quads!)
        for k in range(n_in):
            k1 = (k + 1) % n_in
            _add_face((in_vs[k], ring1[k], ring1[k1], in_vs[k1]))

        # 2. Outer perimeter support-loop quads: ring2 -> out_vs (100% quads!)
        for k in range(n_out):
            k1 = (k + 1) % n_out
            _add_face((ring2[k], out_vs[k], out_vs[k1], ring2[k1]))

        # 3. Compute strictly increasing monotonic polar angles of `ring1` and `ring2` in [0, 2*pi]
        ang1 = np.arctan2(r1_2d[:, 1], r1_2d[:, 0])
        ang2 = np.arctan2(r2_2d[:, 1], r2_2d[:, 0])
        # Align start of ring1 to ring2[0]
        sh1 = int(np.argmin(np.abs(((ang1 - ang2[0] + math.pi) % (2.0 * math.pi)) - math.pi)))
        ring1_al = ring1[sh1:] + ring1[:sh1]
        ang1_al = np.roll(ang1, -sh1)
        r1_al = np.roll(r1_2d, -sh1, axis=0)

        da_i = (np.diff(np.append(ang1_al, ang1_al[0])) + 2.0 * math.pi) % (2.0 * math.pi)
        da_o = (np.diff(np.append(ang2, ang2[0])) + 2.0 * math.pi) % (2.0 * math.pi)
        a_in = np.concatenate([[0.0], np.cumsum(da_i)])
        a_out = np.concatenate([[0.0], np.cumsum(da_o)])
        a_in *= (2.0 * math.pi) / max(float(a_in[-1]), 1e-9)
        a_out *= (2.0 * math.pi) / max(float(a_out[-1]), 1e-9)

        # Bridge ring1_al (n_in) to ring2 (n_out) with quad-maximizing DP + 2D convexity guard
        INF = 1e18
        dp = np.full((n_in + 1, n_out + 1), INF, dtype=np.float64)
        parent = {}
        dp[0, 0] = 0.0
        for i in range(n_in + 1):
            for j in range(n_out + 1):
                cur = dp[i, j]
                if cur >= INF * 0.5:
                    continue
                if i < n_in and j < n_out:
                    ang_err = abs(float(a_in[i + 1]) - float(a_out[j + 1]))
                    cost = cur + ang_err * ang_err
                    if cost < dp[i + 1, j + 1]:
                        dp[i + 1, j + 1] = cost
                        parent[(i + 1, j + 1)] = (i, j, "Q")
                if i < n_in and n_in > n_out:
                    ang_err = abs(float(a_in[i + 1]) - float(a_out[j]))
                    cost = cur + 2.5 + ang_err * ang_err
                    if cost < dp[i + 1, j]:
                        dp[i + 1, j] = cost
                        parent[(i + 1, j)] = (i, j, "I")
                if j < n_out and n_out > n_in:
                    ang_err = abs(float(a_in[i]) - float(a_out[j + 1]))
                    cost = cur + 2.5 + ang_err * ang_err
                    if cost < dp[i, j + 1]:
                        dp[i, j + 1] = cost
                        parent[(i, j + 1)] = (i, j, "O")

        steps = []
        ci, cj = n_in, n_out
        while (ci, cj) != (0, 0) and (ci, cj) in parent:
            pi, pj, kind = parent[(ci, cj)]
            steps.append((pi, pj, ci, cj, kind))
            ci, cj = pi, pj
        steps.reverse()

        for pi, pj, ci, cj, kind in steps:
            vi0, vi1 = ring1_al[pi % n_in], ring1_al[ci % n_in]
            vo0, vo1 = ring2[pj % n_out], ring2[cj % n_out]
            if kind == "Q":
                _add_face((vi0, vo0, vo1, vi1))
            elif kind == "O":
                _add_face((vi0, vo0, vo1))
            else:
                _add_face((vi0, vo0, vi1))

        holes_done += 1
        rings_done += 2
        rebuilt_plane_keys.add(
            (
                round(float(reg.get("plane_d", 0.0)), 3),
                round(float(norm_c[0]), 2),
                round(float(norm_c[1]), 2),
                round(float(norm_c[2]), 2),
            )
        )
        changed = True

    if changed:
        bmesh.ops.recalc_face_normals(bm, faces=bm.faces[:])
        bm.normal_update()
        _ensure_uvs_and_sync_seams(bm, sharp_deg=sharp_deg)
        bm.to_mesh(obj.data)
        obj.data.update()
    bm.free()
    return holes_done, rings_done, rebuilt_plane_keys


# ---------------------------------------------------------------------------
# Public API: retopo_cad (v2)
# ---------------------------------------------------------------------------


def retopo_cad(
    obj,
    meta=None,
    unit_scale: str | float | None = "studs",
    sharp_deg: float = 30.0,
    flat_deg: float = 1.0,
    ring_width_ratio: float = 0.35,
    min_cyl_segs: int = 8,
    max_cyl_segs: int = 32,
    retopo_holes: bool = True,
    weighted_normal: bool = True,
    align_endcaps: bool = True,
    relax_quads: bool = True,
    concentric_caps: bool = True,
    add_bevel_hierarchy: bool = False,
    bevel_primary_mm: float = 1.2,
    bevel_secondary_mm: float = 0.55,
    bevel_micro_mm: float = 0.25,
    bevel_segments: int = 2,
) -> dict:
    """Reconstruct clean, AAA-grade quad-dominant hard-surface topology from a CAD mesh + optional B-rep metadata (v2).

    Integrates:
      - Semantic B-rep cylinder / fillet / planar patch reconstruction
      - Hub-free concentric & grid-fill cap reconstruction (0 cap fan hubs)
      - `topo_holes` v3 hole collars (`use_square_collar=True`) & concentric dome caps
      - `retopo_hardsurface` v3 `align_bevel_endcap_loops` + `relax_quad_flow_tangential`
      - Optional `rbx_detail_craft.apply_bevel_hierarchy` on un-beveled CAD knife-edges
      - 100% sharp/UV-seam synchronization + `WEIGHTED_NORMAL(keep_sharp=True)`
    """
    import bmesh  # noqa: PLC0415
    import bpy  # noqa: PLC0415

    if unit_scale is None:
        _, mm_per_unit = unit_scale_mod.detect_blender_unit_scale(bpy.context.scene)
    else:
        mm_per_unit = unit_scale_mod.resolve_mm_per_unit(unit_scale=unit_scale)

    before_audit = topo_audit.audit_object(obj, profile="hardsurface", sharp_deg=sharp_deg)

    loaded_meta = load_brep_metadata(meta)
    metadata_source = "brep_json" if loaded_meta is not None else "inferred"

    bm = bmesh.new()
    bm.from_mesh(obj.data)
    bm.verts.ensure_lookup_table()
    bm.edges.ensure_lookup_table()
    bm.faces.ensure_lookup_table()
    bm.normal_update()

    # Weld coincident per-face CAD vertices if any exist (OpenCASCADE exports per-face vertices)
    diag = max(obj.dimensions.length, 1e-4)
    weld_dist = min(1e-5, diag * 1e-5)
    bmesh.ops.remove_doubles(bm, verts=bm.verts[:], dist=weld_dist)
    _collapse_micro_boolean_rim_edges(bm, diag=diag, sharp_deg=sharp_deg)
    bm.verts.ensure_lookup_table()
    bm.edges.ensure_lookup_table()
    bm.faces.ensure_lookup_table()
    bm.normal_update()

    if loaded_meta is None:
        pts = np.array([tuple(v.co) for v in bm.verts], dtype=np.float64)
        polys = [tuple(v.index for v in f.verts) for f in bm.faces]
        loaded_meta = infer_face_semantics(pts, polys, sharp_deg=sharp_deg, flat_deg=max(1.5, flat_deg), mm_per_unit=mm_per_unit)

    summary = summarize_metadata(loaded_meta)

    # Step 1: Mark exact sharp B-rep creases (smooth=False, seam=True)
    _mark_brep_creases(bm, loaded_meta, sharp_deg=sharp_deg)

    # Create `brep_fid` int face layer BEFORE resolving BMFace handles (creating a customdata
    # layer reallocates face blocks and invalidates prior BMFace references!).
    fid_layer = bm.faces.layers.int.new("brep_fid")
    for f in bm.faces:
        f[fid_layer] = -1
    patch_faces = _resolve_patch_bmfaces(bm, loaded_meta)
    for fid, flist in patch_faces.items():
        for f in flist:
            if f.is_valid:
                f[fid_layer] = int(fid)

    def _live_patch(fid_val: int) -> list:
        return [f for f in bm.faces if f.is_valid and f[fid_layer] == int(fid_val)]

    # Step 2: Reconstruct cylindrical B-rep faces as radius-matched uniform quad rings
    cyl_quads_joined = 0
    cylinders_stepped = 0
    cyl_edges_dissolved = 0

    for rec in loaded_meta.get("faces", []):
        sem = str(rec.get("semantic", rec.get("geom_type", "")))
        if sem != "cylinder":
            continue
        flist = _live_patch(int(rec["face_id"]))
        if not flist:
            continue
        cyl_quads_joined += _quadrangulate_patch(bm, flist, max_face_deg=35.0, max_shape_deg=88.0)

    # Step 3: Reconstruct fillet / torus strips as clean uniform quad ribbons
    fillet_quads_joined = 0
    fillet_patches_processed = 0
    for rec in loaded_meta.get("faces", []):
        sem = str(rec.get("semantic", rec.get("geom_type", "")))
        gtype = str(rec.get("geom_type", ""))
        if sem != "fillet" and gtype != "torus":
            continue
        flist = _live_patch(int(rec["face_id"]))
        if not flist:
            continue
        fillet_quads_joined += _quadrangulate_patch(bm, flist, max_face_deg=45.0, max_shape_deg=88.0)
        fillet_patches_processed += 1

    # Also quadrangulate any remaining smooth non-planar curved patches (cones, spheres, freeform)
    for rec in loaded_meta.get("faces", []):
        sem = str(rec.get("semantic", rec.get("geom_type", "")))
        if sem in ("cone", "sphere", "freeform"):
            flist = _live_patch(int(rec["face_id"]))
            if flist:
                _quadrangulate_patch(bm, flist, max_face_deg=30.0, max_shape_deg=85.0)

    # Also quadrangulate simple planar B-rep faces (rectangles / 4-gon side walls) cleanly
    bm.normal_update()
    for rec in loaded_meta.get("faces", []):
        sem = str(rec.get("semantic", rec.get("geom_type", "")))
        if sem != "planar":
            continue
        flist = _live_patch(int(rec["face_id"]))
        if len(flist) == 2 and all(len(f.verts) == 3 for f in flist):
            _quadrangulate_patch(bm, flist, max_face_deg=max(2.0, flat_deg * 2.0), max_shape_deg=88.0)

    # Dissolve strictly coplanar interior edges of multi-triangle planar B-rep caps BEFORE stepping
    # cylinders and fillets so rim vertices can be dissolved cleanly during rib coarsening!
    bm.normal_update()
    cos_coplanar = math.cos(math.radians(min(0.6, max(0.25, flat_deg * 0.5))))
    for rec in loaded_meta.get("faces", []):
        sem = str(rec.get("semantic", rec.get("geom_type", "")))
        if sem != "planar":
            continue
        flist = _live_patch(int(rec["face_id"]))
        if len(flist) < 3:
            continue
        fset_p = set(flist)
        int_planar = [
            e
            for f in fset_p
            for e in f.edges
            if e.is_valid
            and e.smooth
            and not e.seam
            and len(e.link_faces) == 2
            and e.link_faces[0] in fset_p
            and e.link_faces[1] in fset_p
            and e.link_faces[0].normal.dot(e.link_faces[1].normal) >= cos_coplanar
        ]
        int_planar = list(set(int_planar))
        if int_planar:
            try:
                bmesh.ops.dissolve_edges(bm, edges=int_planar, use_verts=True, use_face_split=False)
            except Exception:
                pass

    # Step over-tessellated CAD fillet ribbons down to clean uniform 3-seg arcs (4 corners * 3 + 4 sides = 16 verts,
    # matching standard 16-seg circular holes for 100%-quad pole-free annular bridges!)
    bm.normal_update()
    fillet_edges_dissolved = 0
    for rec in loaded_meta.get("faces", []):
        sem = str(rec.get("semantic", rec.get("geom_type", "")))
        gtype = str(rec.get("geom_type", ""))
        if sem != "fillet" and gtype != "torus":
            continue
        flist = _live_patch(int(rec["face_id"]))
        if not flist:
            continue
        ax_d = rec.get("axis_dir")
        ax_o = [x / max(mm_per_unit, 1e-9) for x in rec["axis_origin_mm"]] if rec.get("axis_origin_mm") else None
        _st_f, dis_f = _coarsen_curved_patch_ribs(bm, flist, target_segs=3, is_closed=False, axis_dir=ax_d, axis_origin=ax_o)
        fillet_edges_dissolved += dis_f

    # Step over-tessellated CAD cylinder / hole patches down to radius-matched clean even quad rings
    bm.normal_update()
    for rec in loaded_meta.get("faces", []):
        sem = str(rec.get("semantic", rec.get("geom_type", "")))
        if sem != "cylinder":
            continue
        flist = _live_patch(int(rec["face_id"]))
        if not flist:
            continue
        r_mm = rec.get("radius_mm")
        r_studs = (float(r_mm) / 280.0) if (r_mm is not None and float(r_mm) > 0.0) else None
        tgt = retopo_hardsurface.target_cylinder_segments(
            r_studs if r_studs is not None else 0.05,
            min_segs=max(12, min_cyl_segs),
            max_segs=max_cyl_segs,
        )
        tgt = max(12, int(round(tgt / 4.0) * 4))
        ax_d = rec.get("axis_dir")
        ax_o = [x / max(mm_per_unit, 1e-9) for x in rec["axis_origin_mm"]] if rec.get("axis_origin_mm") else None
        st, dis = _coarsen_curved_patch_ribs(bm, flist, target_segs=tgt, is_closed=True, axis_dir=ax_d, axis_origin=ax_o)
        if st == 0:
            st, dis = _step_cylinder_patch(bm, flist, radius_studs=r_studs, min_segs=min_cyl_segs, max_segs=max_cyl_segs)
        cylinders_stepped += st
        cyl_edges_dissolved += dis

    bm.normal_update()
    ngons_pre = [f for f in bm.faces if f.is_valid and len(f.verts) > 4]
    if ngons_pre:
        bmesh.ops.triangulate(bm, faces=ngons_pre, quad_method="BEAUTY", ngon_method="BEAUTY")
        bm.normal_update()
    _ensure_uvs_and_sync_seams(bm, sharp_deg=sharp_deg)
    bm.to_mesh(obj.data)
    bm.free()
    obj.data.update()

    # Step 4: Global radius-matched cylinder stepping ONLY if Step 3b didn't already step cylinders
    has_cyl = any(str(r.get("semantic", r.get("geom_type", ""))) == "cylinder" for r in loaded_meta.get("faces", []))
    if has_cyl and cylinders_stepped == 0:
        extra_cyl = retopo_hardsurface.step_cylinder_segments(obj, min_segs=min_cyl_segs, max_segs=max_cyl_segs)
        cylinders_stepped += int(extra_cyl.get("cylinders_stepped", 0))
        cyl_edges_dissolved += int(extra_cyl.get("edges_dissolved", 0))

    # Step 4b (v2): Rebuild convex hole-free planar/cylinder caps with hub-free grid_fill quads (0 fan hubs!)
    caps_grid_rebuilt = _rebuild_convex_caps_grid_fill(obj, flat_deg=flat_deg, sharp_deg=sharp_deg)

    # Step 5: Reconstruct single-hole concentric annular planar caps with 100%-quad pole-free bridges,
    # then ALWAYS run `topo_holes.retopo_planar_holes` v3 for any remaining multi-hole / complex planar faces!
    annular_holes_done = 0
    annular_rings_done = 0
    holes_res = None
    if retopo_holes:
        annular_holes_done, annular_rings_done, rebuilt_pkeys = _rebuild_annular_single_hole_caps(
            obj,
            flat_deg=flat_deg,
            sharp_deg=sharp_deg,
            ring_width_ratio=ring_width_ratio,
        )
        # Always run general multi-hole collar solver for any remaining multi-hole / non-annular regions
        holes_res = topo_holes.retopo_planar_holes(
            obj,
            unit_scale=mm_per_unit,
            ring_width_ratio=ring_width_ratio,
            flat_deg=flat_deg,
            sharp_deg=sharp_deg,
            dissolve_collinear_sides=True,
            clean_flat_caps=False,
            use_square_collar=True,
            preserve_uvs=True,
            sync_seams=True,
            weighted_normal=False,
            skip_plane_keys=rebuilt_pkeys if rebuilt_pkeys else None,
        )

    # Step 5b (v2): Rebuild any remaining convex hole-free caps with hub-free Coons quad grid
    caps_grid_rebuilt += _rebuild_convex_caps_grid_fill(obj, flat_deg=flat_deg, sharp_deg=sharp_deg)
    concentric_caps_rebuilt = 0
    if concentric_caps and caps_grid_rebuilt == 0:
        try:
            cc_res = topo_holes.rebuild_concentric_dome_caps(
                obj,
                sharp_deg=sharp_deg,
                max_dev_mm=0.025,
                unit_scale=mm_per_unit,
                preserve_uvs=True,
                sync_seams=True,
            )
            concentric_caps_rebuilt = int(cc_res.get("caps_rebuilt", 0))
        except Exception:
            concentric_caps_rebuilt = 0

    # Step 5c (v2): retopo_hardsurface v3 endcap alignment + tangential quad flow relaxation
    endcaps_aligned = 0
    verts_relaxed = 0
    if align_endcaps or relax_quads:
        bm_v3 = bmesh.new()
        bm_v3.from_mesh(obj.data)
        bm_v3.normal_update()
        _ensure_uvs_and_sync_seams(bm_v3, sharp_deg=sharp_deg)
        if align_endcaps:
            try:
                al_res = retopo_hardsurface.align_bevel_endcap_loops(
                    bm_v3,
                    flat_deg=max(1.0, flat_deg),
                    sharp_deg=sharp_deg,
                    max_dev_mm=0.025,
                    unit_scale=mm_per_unit,
                    preserve_uvs=True,
                )
                endcaps_aligned = int(al_res.get("endcaps_aligned", 0))
            except Exception:
                endcaps_aligned = 0
        if relax_quads:
            try:
                rx_res = retopo_hardsurface.relax_quad_flow_tangential(
                    bm_v3,
                    iters=3,
                    max_dev_mm=0.02,
                    unit_scale=mm_per_unit,
                )
                verts_relaxed = int(rx_res.get("verts_relaxed", 0))
            except Exception:
                verts_relaxed = 0
        _ensure_uvs_and_sync_seams(bm_v3, sharp_deg=sharp_deg)
        bm_v3.to_mesh(obj.data)
        bm_v3.free()
        obj.data.update()

    # Step 5d (v2): Optional 3-tier bevel hierarchy on un-beveled CAD razor edges (guarded!)
    bevel_hierarchy_applied = False
    bevel_hierarchy_info = None
    if add_bevel_hierarchy:
        try:
            import craft_audit as _ca  # noqa: PLC0415
            import rbx_detail_craft as _dc  # noqa: PLC0415

            pre_verts = np.array([tuple(v.co) for v in obj.data.vertices], dtype=np.float64)
            pre_faces = [tuple(p.vertices) for p in obj.data.polygons]
            pre_bv = _ca.audit_bevel_hierarchy(pre_verts, pre_faces, mm_per_unit=mm_per_unit)
            # Only apply bevel hierarchy when genuine un-beveled razor edges remain
            if pre_bv["raw_razor_edges"] >= 4 and pre_bv["chamfered_ratio"] < 0.80:
                # Snapshot mesh data in case bevel introduces slivers or breaks topology
                snap_mesh = obj.data.copy()
                pre_audit_snap = topo_audit.audit_object(obj, profile="hardsurface", sharp_deg=sharp_deg)
                # Clamp bevel width safely to smallest bounding dimension AND shortest sharp edge so
                # short fillet/hole rim edges never pinch into grazing slivers under clamp_overlap
                min_dim_mm = min(float(d) * mm_per_unit for d in obj.dimensions if float(d) > 1e-6) if any(d > 1e-6 for d in obj.dimensions) else 10.0
                bm_chk = bmesh.new()
                bm_chk.from_mesh(obj.data)
                bm_chk.normal_update()
                cos_sh_chk = math.cos(math.radians(float(sharp_deg)))
                sh_lens = [
                    e.calc_length() * mm_per_unit
                    for e in bm_chk.edges
                    if len(e.link_faces) == 2 and ((not e.smooth) or e.link_faces[0].normal.dot(e.link_faces[1].normal) <= cos_sh_chk)
                ]
                bm_chk.free()
                min_sh_mm = float(np.percentile(sh_lens, 10)) if sh_lens else min_dim_mm
                safe_cap = min(min_dim_mm * 0.14, max(0.28, min_sh_mm * 0.38))
                safe_pri = min(float(bevel_primary_mm), safe_cap)
                safe_sec = min(float(bevel_secondary_mm), safe_pri * 0.65)
                safe_mic = min(float(bevel_micro_mm), safe_sec * 0.65)
                req_segs = max(1, int(bevel_segments))
                trials = [(req_segs, safe_pri, safe_sec, safe_mic, max(0.03, safe_pri * 0.04))]
                if req_segs > 1:
                    s1_pri = min(max(safe_pri, 2.0), min_dim_mm * 0.08)
                    trials.append((1, s1_pri, s1_pri * 0.60, s1_pri * 0.40, max(0.05, s1_pri * 1.60)))
                    s1_uni = min(max(safe_pri, 1.6), min_dim_mm * 0.06)
                    trials.append((1, s1_uni, s1_uni * 0.85, s1_uni * 0.70, max(0.05, s1_uni * 2.20)))
                for tr_segs, tr_pri, tr_sec, tr_mic, tr_collapse_mm in trials:
                    # Restore clean snapshot before each trial
                    if obj.data != snap_mesh:
                        old_try = obj.data
                        obj.data = snap_mesh.copy()
                        if old_try.users == 0:
                            bpy.data.meshes.remove(old_try)
                    else:
                        obj.data = snap_mesh.copy()
                    bv_res = _dc.apply_bevel_hierarchy(
                        obj,
                        primary_mm=tr_pri,
                        secondary_mm=tr_sec,
                        micro_mm=tr_mic,
                        segments=tr_segs,
                        unit_scale=mm_per_unit,
                        weighted_normal=False,
                        apply_modifier=True,
                    )
                    # Clean grazing bevel miter slivers & n-gons before audit check
                    bm_bv = bmesh.new()
                    bm_bv.from_mesh(obj.data)
                    bm_bv.normal_update()
                    _collapse_bevel_miter_slivers(
                        bm_bv,
                        max_edge_len=max(1e-5, tr_collapse_mm / max(mm_per_unit, 1e-9)),
                        min_angle_deg=9.0 if tr_segs == 1 else 6.0,
                    )
                    bv_ngons = [f for f in bm_bv.faces if f.is_valid and len(f.verts) > 4]
                    if bv_ngons:
                        retopo_hardsurface._fix_ngons_and_slivers(
                            bm_bv, angle_deg=flat_deg, min_edge=min(1e-5, diag * 1e-4)
                        )
                    _ensure_uvs_and_sync_seams(bm_bv, sharp_deg=sharp_deg)
                    bm_bv.to_mesh(obj.data)
                    bm_bv.free()
                    obj.data.update()
                    try:
                        retopo_hardsurface.collapse_grazing_bevel_slivers(
                            obj,
                            min_angle_deg=6.0,
                            max_disp_mm=0.03,
                            unit_scale=mm_per_unit,
                        )
                    except Exception:
                        pass
                    post_audit_snap = topo_audit.audit_object(obj, profile="hardsurface", sharp_deg=sharp_deg)
                    if (
                        post_audit_snap["arity"]["ngons"] == 0
                        and post_audit_snap["slivers"]["share"] <= 0.005
                        and post_audit_snap["arity"]["quad_rate"] >= max(0.75, pre_audit_snap["arity"]["quad_rate"] - 0.08)
                    ):
                        bevel_hierarchy_applied = True
                        bevel_hierarchy_info = bv_res
                        break
                if bevel_hierarchy_applied:
                    if snap_mesh.users == 0:
                        bpy.data.meshes.remove(snap_mesh)
                else:
                    # Rollback cleanly to pre-bevel snapshot
                    bad_mesh = obj.data
                    obj.data = snap_mesh
                    if bad_mesh.users == 0:
                        bpy.data.meshes.remove(bad_mesh)
        except Exception:
            bevel_hierarchy_applied = False

    # Step 6: Final zero-ngon safety check + 100% UV sharp/seam sync
    bm = bmesh.new()
    bm.from_mesh(obj.data)
    bm.normal_update()
    sharp_count, seam_count = _ensure_uvs_and_sync_seams(bm, sharp_deg=sharp_deg)
    leftover_ngons = [f for f in bm.faces if f.is_valid and len(f.verts) > 4]
    if leftover_ngons:
        retopo_hardsurface._fix_ngons_and_slivers(bm, angle_deg=flat_deg, min_edge=min(1e-5, diag * 1e-4))
        sharp_count, seam_count = _ensure_uvs_and_sync_seams(bm, sharp_deg=sharp_deg)
    bm.to_mesh(obj.data)
    bm.free()

    if len(obj.data.polygons):
        obj.data.polygons.foreach_set("use_smooth", [True] * len(obj.data.polygons))
    obj.data.update()

    # Step 7: Apply WeightedNormal(keep_sharp=True)
    wn_applied = _apply_weighted_normal(obj) if weighted_normal else False

    after_audit = topo_audit.audit_object(obj, profile="hardsurface", sharp_deg=sharp_deg)
    return {
        "metadata_source": metadata_source,
        "unit_scale_mm_per_unit": mm_per_unit,
        "semantic_summary": summary,
        "cyl_quads_joined": cyl_quads_joined,
        "cylinders_stepped": cylinders_stepped,
        "cyl_edges_dissolved": cyl_edges_dissolved,
        "fillet_patches_processed": fillet_patches_processed,
        "fillet_quads_joined": fillet_quads_joined,
        "holes_processed": annular_holes_done + (int(holes_res["holes_processed"]) if holes_res else 0),
        "support_rings_added": annular_rings_done + (int(holes_res["support_rings_added"]) if holes_res else 0),
        "caps_grid_rebuilt": caps_grid_rebuilt,
        "concentric_caps_rebuilt": concentric_caps_rebuilt,
        "endcaps_aligned": endcaps_aligned,
        "verts_relaxed": verts_relaxed,
        "bevel_hierarchy_applied": bevel_hierarchy_applied,
        "bevel_hierarchy_info": bevel_hierarchy_info,
        "sharp_edges": sharp_count,
        "seam_edges": seam_count,
        "weighted_normal_applied": wn_applied,
        "tris_before": before_audit["counts"]["tris"],
        "tris_after": after_audit["counts"]["tris"],
        "ngons_after": after_audit["arity"]["ngons"],
        "slivers_after": after_audit["slivers"]["count"],
        "before_audit": before_audit,
        "audit": after_audit,
    }


# ---------------------------------------------------------------------------
# v10.0: Crowned / Curved CAD Face Human-Quad Retopo & Safe LOW-Mesh Pipeline
# ---------------------------------------------------------------------------


def _extract_bmface_cluster_loops(faces: list) -> list[list] | None:
    """Extract oriented directed boundary BMVert loops of a BMFace cluster.

    Returns None if any boundary vertex is non-manifold (bow-tie / in_deg != 1 or out_deg != 1).
    """
    directed: dict[tuple, int] = {}
    for f in faces:
        if not f.is_valid:
            continue
        verts = list(f.verts)
        m = len(verts)
        if m < 3:
            continue
        for k in range(m):
            va = verts[k]
            vb = verts[(k + 1) % m]
            if va == vb:
                continue
            directed[(va, vb)] = directed.get((va, vb), 0) + 1

    out_adj: dict = {}
    in_deg: dict = {}
    boundary_hes: list[tuple] = []
    for (va, vb), cnt in directed.items():
        rev = directed.get((vb, va), 0)
        if cnt > rev:
            if cnt - rev != 1:
                return None
            out_adj.setdefault(va, []).append(vb)
            in_deg[vb] = in_deg.get(vb, 0) + 1
            boundary_hes.append((va, vb))

    if not boundary_hes:
        return []
    for va, nbs in out_adj.items():
        if len(nbs) != 1 or in_deg.get(va, 0) != 1:
            return None

    used: set[tuple] = set()
    loops: list[list] = []
    for start_a, start_b in boundary_hes:
        if (start_a, start_b) in used:
            continue
        loop = [start_a]
        cur_a, cur_b = start_a, start_b
        guard = 0
        max_steps = len(boundary_hes) + 4
        while guard < max_steps:
            guard += 1
            used.add((cur_a, cur_b))
            if cur_b == start_a:
                break
            loop.append(cur_b)
            nxts = out_adj.get(cur_b, ())
            if len(nxts) != 1:
                return None
            cur_a, cur_b = cur_b, nxts[0]
        if len(loop) >= 3 and cur_b == start_a:
            loops.append(loop)
        else:
            return None
    return loops


def _cluster_pca_tangent_frame(faces: list) -> tuple[np.ndarray, np.ndarray, np.ndarray, np.ndarray, float] | None:
    """Compute local orthonormal PCA tangent frame (origin, u_axis, v_axis, normal, min_dot) for a BMFace cluster."""
    n_sum = np.zeros(3, dtype=np.float64)
    face_ns: list[np.ndarray] = []
    uniq_vs: list = []
    seen_v: set = set()
    for f in faces:
        if not f.is_valid:
            continue
        fn = np.array(tuple(f.normal), dtype=np.float64)
        fn_len = float(np.linalg.norm(fn))
        if fn_len > 0.5:
            fn = fn / fn_len
            area = max(float(f.calc_area()), 1e-12)
            n_sum += fn * area
            face_ns.append(fn)
        for v in f.verts:
            if v not in seen_v:
                seen_v.add(v)
                uniq_vs.append(v)

    n_len = float(np.linalg.norm(n_sum))
    if n_len <= 1e-12 or len(uniq_vs) < 3 or not face_ns:
        return None
    normal = n_sum / n_len
    min_dot = min(float(np.dot(fn, normal)) for fn in face_ns)

    pts = np.array([tuple(v.co) for v in uniq_vs], dtype=np.float64)
    origin = pts.mean(axis=0)
    ref = np.array([1.0, 0.0, 0.0], dtype=np.float64) if abs(float(normal[0])) < 0.9 else np.array([0.0, 1.0, 0.0], dtype=np.float64)
    e1 = np.cross(normal, ref)
    e1 /= max(float(np.linalg.norm(e1)), 1e-12)
    e2 = np.cross(normal, e1)
    e2 /= max(float(np.linalg.norm(e2)), 1e-12)

    rel = pts - origin[None, :]
    uv_raw = np.column_stack([rel @ e1, rel @ e2])
    if len(uv_raw) >= 3:
        _, _, vt2 = np.linalg.svd(uv_raw, full_matrices=False)
        u_dir2 = vt2[0] / max(float(np.linalg.norm(vt2[0])), 1e-12)
        u_axis = u_dir2[0] * e1 + u_dir2[1] * e2
        u_axis /= max(float(np.linalg.norm(u_axis)), 1e-12)
    else:
        u_axis = e1
    v_axis = np.cross(normal, u_axis)
    v_axis /= max(float(np.linalg.norm(v_axis)), 1e-12)
    return origin, u_axis, v_axis, normal, min_dot


def _bvh_from_bmfaces(faces: list):
    """Build a local-space Blender BVHTree from a list of BMFace objects."""
    from mathutils.bvhtree import BVHTree  # noqa: PLC0415

    verts_list = []
    v_idx: dict = {}
    polys_list = []
    for f in faces:
        if not f.is_valid:
            continue
        p = []
        for v in f.verts:
            idx = v_idx.get(v)
            if idx is None:
                idx = len(verts_list)
                v_idx[v] = idx
                verts_list.append(v.co.copy())
            p.append(idx)
        if len(p) >= 3:
            polys_list.append(p)
    if not verts_list or not polys_list:
        return None
    return BVHTree.FromPolygons(verts_list, polys_list)


def _bvh_from_object_in_local(src_obj, dst_obj):
    """Build a BVHTree of `src_obj` transformed into `dst_obj`'s local coordinate frame."""
    from mathutils.bvhtree import BVHTree  # noqa: PLC0415

    me = src_obj.data
    if not len(me.vertices) or not len(me.polygons):
        return None
    xform = dst_obj.matrix_world.inverted() @ src_obj.matrix_world
    verts = [xform @ v.co for v in me.vertices]
    polys = [tuple(p.vertices) for p in me.polygons if len(p.vertices) >= 3]
    if not polys:
        return None
    return BVHTree.FromPolygons(verts, polys)


def _bvh_from_bmesh(bm):
    """Build a BVHTree directly from a BMesh."""
    from mathutils.bvhtree import BVHTree  # noqa: PLC0415

    bm.verts.ensure_lookup_table()
    bm.faces.ensure_lookup_table()
    verts = [v.co.copy() for v in bm.verts if v.is_valid]
    if not verts:
        return None
    vmap = {v: i for i, v in enumerate(v for v in bm.verts if v.is_valid)}
    polys = [[vmap[v] for v in f.verts if v in vmap] for f in bm.faces if f.is_valid]
    polys = [p for p in polys if len(p) >= 3]
    if not polys:
        return None
    return BVHTree.FromPolygons(verts, polys)


def retopo_crowned_cad_face(
    bm,
    face_cluster,
    high_bvh,
    collar_width_ratio: float = 0.35,
    target_quad_size: float | None = None,
) -> dict:
    """Retopologize a gently-crowned or flat multi-hole CAD face cluster into human-style quads
    with concentric hole collars while keeping exact boundary and hole vertices pinned (watertight).

    Args:
        bm: Live Blender ``BMesh`` (modified in place).
        face_cluster: Sequence/set of ``BMFace`` objects forming one smooth patch.
        high_bvh: ``BVHTree`` of the HIGH reference mesh in ``bm``'s local space (or ``None`` to use
            the original patch surface itself).
        collar_width_ratio: Concentric hole collar width ratio relative to hole radius.
        target_quad_size: Optional target interior quad edge length in ``bm``'s local units.

    Returns:
        Dict with ``applied`` (bool), ``reason`` (on skip), and before/after face/quad metrics.
    """
    from mathutils import Vector  # noqa: PLC0415

    faces = [f for f in face_cluster if f.is_valid]
    if not faces or (len(faces) == 1 and len(faces[0].verts) <= 4):
        return {"applied": False, "reason": "too_few_faces"}

    frame = _cluster_pca_tangent_frame(faces)
    if frame is None:
        return {"applied": False, "reason": "degenerate_frame"}
    origin, u_axis, v_axis, n_avg, min_dot = frame

    # Guard against curved patches that wrap past ~72 deg (non-monotone height field)
    if min_dot < 0.30:
        return {"applied": False, "reason": "non_monotone_normals", "min_dot": round(min_dot, 4)}

    # Check 2D projection non-foldover across all triangles of `faces`
    pos_area = 0.0
    neg_area = 0.0
    for f in faces:
        f_pts = np.array([tuple(v.co) for v in f.verts], dtype=np.float64)
        rel_f = f_pts - origin[None, :]
        f2 = np.column_stack([rel_f @ u_axis, rel_f @ v_axis])
        a_f = topo_holes._signed_area_2d(f2)
        if a_f >= 0.0:
            pos_area += a_f
        else:
            neg_area += -a_f
    if pos_area <= 1e-14 or neg_area > 0.015 * pos_area:
        return {"applied": False, "reason": "overlapping_projection"}

    loops = _extract_bmface_cluster_loops(faces)
    if loops is None or not loops:
        return {"applied": False, "reason": "non_manifold_boundary"}

    # Project loops to 2D and classify outer (CCW, area > 0) vs holes (CW, area < 0)
    outer_candidates = []
    hole_candidates = []
    for lp in loops:
        lp3 = np.array([tuple(v.co) for v in lp], dtype=np.float64)
        rel_lp = lp3 - origin[None, :]
        lp2 = np.column_stack([rel_lp @ u_axis, rel_lp @ v_axis])
        area = topo_holes._signed_area_2d(lp2)
        if area > 1e-12:
            outer_candidates.append((area, lp, lp2))
        elif area < -1e-12:
            hole_candidates.append((area, lp, lp2))

    if len(outer_candidates) != 1:
        return {"applied": False, "reason": "multiple_or_missing_outer_loops"}

    _, outer_bmv, outer_2d = outer_candidates[0]
    hole_bmv_list = [h[1] for h in hole_candidates]
    hole_2d_list = [h[2] for h in hole_candidates]

    # Validate non-self-intersection & containment in 2D before touching `bm`
    if topo_holes._polygon_self_intersects(outer_2d):
        return {"applied": False, "reason": "self_intersecting_outer_2d"}
    for hi, h2 in enumerate(hole_2d_list):
        if topo_holes._polygon_self_intersects(h2):
            return {"applied": False, "reason": "self_intersecting_hole_2d"}
        if topo_holes._polygons_intersect_edges(h2, outer_2d):
            return {"applied": False, "reason": "hole_intersects_outer_2d"}
        if not topo_holes._point_in_polygon_2d(h2[0], outer_2d):
            return {"applied": False, "reason": "hole_outside_outer_2d"}
        for hj in range(hi + 1, len(hole_2d_list)):
            if topo_holes._polygons_intersect_edges(h2, hole_2d_list[hj]):
                return {"applied": False, "reason": "holes_intersect_2d"}

    # Build local patch BVH & capture face metadata/UVs BEFORE modifying `bm`
    patch_bvh = _bvh_from_bmfaces(faces)
    if patch_bvh is None:
        return {"applied": False, "reason": "empty_patch_bvh"}

    mat_idx = int(faces[0].material_index)
    smooth_flag = any(f.smooth for f in faces)
    float_layers = [(ly, faces[0][ly]) for ly in bm.faces.layers.float.values()]
    int_layers = [(ly, faces[0][ly]) for ly in bm.faces.layers.int.values()]
    uv_layers = list(bm.loops.layers.uv)
    tri_2d_list = []
    tri_uv_lists = [[] for _ in uv_layers]
    if uv_layers:
        for f in faces:
            fl = list(f.loops)
            p_f = np.array(
                [
                    [
                        float(np.dot(np.array(lp.vert.co) - origin, u_axis)),
                        float(np.dot(np.array(lp.vert.co) - origin, v_axis)),
                    ]
                    for lp in fl
                ],
                dtype=np.float64,
            )
            for k in range(1, len(fl) - 1):
                tri_2d_list.append([p_f[0], p_f[k], p_f[k + 1]])
                for ui, uvl in enumerate(uv_layers):
                    tri_uv_lists[ui].append([tuple(fl[0][uvl].uv), tuple(fl[k][uvl].uv), tuple(fl[k + 1][uvl].uv)])
    tri_2d_arr = np.asarray(tri_2d_list, dtype=np.float64) if tri_2d_list else np.zeros((0, 3, 2))
    tri_uv_arrs = [np.asarray(ul, dtype=np.float64) for ul in tri_uv_lists]

    # Measure patch curvature span in local normal direction to size interior quads cleanly
    all_cl_pts = np.array([tuple(v.co) for f in faces for v in f.verts], dtype=np.float64)
    z_vals = (all_cl_pts - origin[None, :]) @ n_avg
    z_span = float(z_vals.max() - z_vals.min()) if len(z_vals) else 0.0
    u_span = float(outer_2d[:, 0].max() - outer_2d[:, 0].min())
    v_span = float(outer_2d[:, 1].max() - outer_2d[:, 1].min())
    outer_span = max(math.hypot(u_span, v_span), 1e-9)
    min_span = max(min(u_span, v_span), 1e-9)

    eff_target = target_quad_size
    if eff_target is None:
        o_lens = np.linalg.norm(np.roll(outer_2d, -1, axis=0) - outer_2d, axis=1)
        med_o = float(np.median(o_lens)) if len(o_lens) else outer_span / 14.0
        if z_span > 5e-4 * outer_span:
            # Estimate curvature radius & target chord length so sag stays minimal (< 0.04 mm)
            r_est = (outer_span * outer_span) / max(8.0 * z_span, 1e-9)
            h_curv = math.sqrt(max(8.0 * r_est * (0.00025 * outer_span), 1e-12))
            eff_target = 0.5 * (h_curv + min(med_o * 1.25, min_span / 4.5))
            eff_target = max(outer_span / 28.0, min(eff_target, min_span / 3.2))
        else:
            eff_target = max(outer_span / 22.0, min(med_o * 1.25, min_span / 3.2))

    # Build 2D human-quad layout with concentric hole collars and pinned boundary/hole vertices
    layout = topo_holes.build_2d_multi_hole_quad_layout(
        outer_2d,
        hole_2d_list,
        ring_width_ratio=float(collar_width_ratio),
        target_edge_len=eff_target,
    )
    if not layout["all_faces"] or layout["stats"]["num_ngons"] > 0:
        return {"applied": False, "reason": "layout_failed"}

    # Map pinned vertex IDs to existing BMVerts
    vid_to_bmv: dict[int, object] = {}
    for k, bmv in enumerate(outer_bmv):
        vid_to_bmv[k] = bmv
    cursor = len(outer_bmv)
    for hl in hole_bmv_list:
        for bmv in hl:
            vid_to_bmv[cursor] = bmv
            cursor += 1
    n_pinned = cursor

    # Lift every NEW interior/collar vertex back onto the exact HIGH surface (with patch_bvh local anchor!)
    n_vec = Vector((float(n_avg[0]), float(n_avg[1]), float(n_avg[2])))
    ray_pad = max(z_span * 2.5, outer_span * 0.25, 1e-3)
    step_pad = max(z_span * 0.45, outer_span * 0.06, 1e-4)
    lifted_3d: dict[int, Vector] = {}
    max_lift = 0.0

    for vid in range(n_pinned, len(layout["verts_2d"])):
        u_val, v_val = layout["verts_2d"][vid]
        p_pl = origin + float(u_val) * u_axis + float(v_val) * v_axis
        p_plane = Vector((float(p_pl[0]), float(p_pl[1]), float(p_pl[2])))

        # Step A: Local anchor on original patch_bvh (never hits the opposite side of a thin solid!)
        p_patch = None
        loc_dn, _ndn, _idn, _ddn = patch_bvh.ray_cast(p_plane + n_vec * ray_pad, -n_vec, 2.0 * ray_pad)
        if loc_dn is not None:
            p_patch = loc_dn
        else:
            loc_up, _nup, _iup, _dup = patch_bvh.ray_cast(p_plane - n_vec * ray_pad, n_vec, 2.0 * ray_pad)
            if loc_up is not None:
                p_patch = loc_up
            else:
                loc_nr, _nnr, _inr, _dnr = patch_bvh.find_nearest(p_plane)
                p_patch = loc_nr if loc_nr is not None else p_plane

        # Step B: Refine onto exact HIGH surface along +/-n_vec (fallback: high_bvh.find_nearest)
        final_p = p_patch
        if high_bvh is not None:
            best_hit = None
            best_d = float("inf")
            for sign_r in (-1.0, 1.0):
                r_orig = p_patch - n_vec * (sign_r * step_pad)
                r_dir = n_vec * sign_r
                loc_h, norm_h, _ih, _dh = high_bvh.ray_cast(r_orig, r_dir, 2.0 * step_pad)
                if loc_h is not None and norm_h is not None and norm_h.dot(n_vec) >= 0.25:
                    d_p = (loc_h - p_patch).length
                    if d_p < best_d:
                        best_d = d_p
                        best_hit = loc_h
            if best_hit is not None:
                final_p = best_hit
            else:
                loc_hn, norm_hn, _ihn, d_hn = high_bvh.find_nearest(p_patch, step_pad)
                if loc_hn is not None and norm_hn is not None and norm_hn.dot(n_vec) >= 0.25 and d_hn <= step_pad:
                    final_p = loc_hn

        max_lift = max(max_lift, float((final_p - p_patch).length))
        lifted_3d[vid] = final_p

    faces_before = len(faces)
    keep_vs = set(vid_to_bmv.values())
    orphan_vs = list({v for f in faces for v in f.verts if v.is_valid and v not in keep_vs})
    # Track all edges belonging to `faces` so any interior chord edge between two boundary verts
    # that becomes a wire edge (`not e.link_faces`) after face deletion is removed cleanly!
    cluster_edges = list({e for f in faces for e in f.edges if e.is_valid})

    # Replace cluster faces cleanly in `bm`
    for f in faces:
        if f.is_valid:
            bm.faces.remove(f)
    for e in cluster_edges:
        if e.is_valid and not e.link_faces:
            bm.edges.remove(e)
    for v in orphan_vs:
        if v.is_valid and not v.link_faces:
            bm.verts.remove(v)

    for vid, co_vec in lifted_3d.items():
        vid_to_bmv[vid] = bm.verts.new(co_vec)

    created_faces = []
    uv_cache: dict[int, list[tuple[float, float]]] = {}
    for poly_vids in layout["all_faces"]:
        bm_vs = [vid_to_bmv[v] for v in poly_vids if v in vid_to_bmv]
        if len(bm_vs) < 3 or len(set(bm_vs)) != len(bm_vs):
            continue
        try:
            nf = bm.faces.new(bm_vs)
        except ValueError:
            continue
        nf.material_index = mat_idx
        nf.smooth = smooth_flag
        for ly, val in float_layers:
            nf[ly] = val
        for ly, val in int_layers:
            nf[ly] = val
        nf.normal_update()
        if nf.normal.length > 0.5 and nf.normal.dot(n_vec) < 0.0:
            nf.normal_flip()
            nf.normal_update()
        if uv_layers:
            for lp, vid in zip(nf.loops, poly_vids):
                uvs = uv_cache.get(vid)
                if uvs is None:
                    uvs = topo_holes._sample_uv_barycentric(
                        np.asarray(layout["verts_2d"][vid], dtype=np.float64), tri_2d_arr, tri_uv_arrs
                    )
                    uv_cache[vid] = uvs
                for uvl, uv_xy in zip(uv_layers, uvs):
                    lp[uvl].uv = uv_xy
        created_faces.append(nf)

    quads_after = sum(1 for f in created_faces if f.is_valid and len(f.verts) == 4)
    tris_after = sum(1 for f in created_faces if f.is_valid and len(f.verts) == 3)
    return {
        "applied": True,
        "faces_before": faces_before,
        "faces_after": len(created_faces),
        "quads_after": quads_after,
        "tris_after": tris_after,
        "quad_rate_after": round(quads_after / max(len(created_faces), 1), 4),
        "hole_count": len(hole_bmv_list),
        "collar_rings": len(layout["hole_collar_rings"]),
        "max_lift_local": round(max_lift, 6),
        "created_faces": created_faces,
    }


def _measure_bm_deviation_mm(bm, ref_bvh, mm_per_unit: float, face_subset=None) -> tuple[float, float]:
    """Measure (p95_mm, max_mm) surface deviation of vertices + face centroids against `ref_bvh`."""
    if ref_bvh is None:
        return 0.0, 0.0
    samples = []
    if face_subset is not None:
        seen_v = set()
        for f in face_subset:
            if not f.is_valid:
                continue
            samples.append(f.calc_center_median())
            for v in f.verts:
                if v.is_valid and v not in seen_v:
                    seen_v.add(v)
                    samples.append(v.co)
    else:
        for v in bm.verts:
            if v.is_valid:
                samples.append(v.co)
        for f in bm.faces:
            if f.is_valid:
                samples.append(f.calc_center_median())
    if not samples:
        return 0.0, 0.0
    dists = []
    scale = float(mm_per_unit)
    for p in samples:
        loc, _n, _idx, d = ref_bvh.find_nearest(p)
        if loc is not None:
            dists.append(float(d) * scale)
    if not dists:
        return 0.0, 0.0
    arr = np.asarray(dists, dtype=np.float64)
    return float(np.percentile(arr, 95)), float(np.max(arr))


def _bm_topo_stats(bm) -> dict:
    faces = [f for f in bm.faces if f.is_valid]
    nf = len(faces)
    quads = sum(1 for f in faces if len(f.verts) == 4)
    ngons = sum(1 for f in faces if len(f.verts) > 4)
    tris = sum(max(0, len(f.verts) - 2) for f in faces)
    non_manifold = sum(1 for e in bm.edges if e.is_valid and not e.is_manifold)
    open_edges = sum(1 for e in bm.edges if e.is_valid and e.is_boundary)
    return {
        "faces": nf,
        "quads": quads,
        "ngons": ngons,
        "tris": tris,
        "quad_rate": quads / float(nf) if nf else 0.0,
        "non_manifold": non_manifold,
        "open_edges": open_edges,
    }


def _coons_fill_convex_planar_cap(bm, faces: list) -> dict:
    """Fill a convex hole-free planar cap with even boundary vertex count using a 100%-quad Coons grid."""
    from mathutils import Vector  # noqa: PLC0415

    live = [f for f in faces if f.is_valid]
    if not live:
        return {"applied": False}
    frame = _cluster_pca_tangent_frame(live)
    if frame is None:
        return {"applied": False}
    origin, u_axis, v_axis, n_avg, min_dot = frame
    if min_dot < math.cos(math.radians(1.5)):
        return {"applied": False}
    loops = _extract_bmface_cluster_loops(live)
    if loops is None or len(loops) != 1:
        return {"applied": False}
    loop_vs = list(loops[0])
    n_c = len(loop_vs)
    if n_c < 8 or (n_c % 2) != 0:
        return {"applied": False}

    pts_3d = np.array([tuple(v.co) for v in loop_vs], dtype=np.float64)
    rel_3d = pts_3d - origin[None, :]
    uv2 = np.column_stack([rel_3d @ u_axis, rel_3d @ v_axis])
    if topo_holes._signed_area_2d(uv2) < 0.0:
        loop_vs.reverse()
        pts_3d = pts_3d[::-1]
        uv2 = uv2[::-1]

    # Require strictly convex loop with >= 6 true turning vertices (circular/rounded cap, not rectangle)
    if any(topo_holes._orient2d(uv2[k], uv2[(k + 1) % n_c], uv2[(k + 2) % n_c]) < -1e-9 for k in range(n_c)):
        return {"applied": False}
    cos_col = math.cos(math.radians(10.0))
    true_corners = 0
    for k in range(n_c):
        d0 = uv2[k] - uv2[(k - 1) % n_c]
        d1 = uv2[(k + 1) % n_c] - uv2[k]
        l0, l1 = float(np.linalg.norm(d0)), float(np.linalg.norm(d1))
        if l0 > 1e-12 and l1 > 1e-12 and float(np.dot(d0, d1)) / (l0 * l1) < cos_col:
            true_corners += 1
    if true_corners <= 4:
        return {"applied": False}

    mat_idx = int(live[0].material_index)
    smooth_flag = any(f.smooth for f in live)
    float_layers = [(ly, live[0][ly]) for ly in bm.faces.layers.float.values()]
    int_layers = [(ly, live[0][ly]) for ly in bm.faces.layers.int.values()]

    keep_vs = set(loop_vs)
    orphan_vs = list({v for f in live for v in f.verts if v.is_valid and v not in keep_vs})
    cluster_edges = list({e for f in live for e in f.edges if e.is_valid})
    for f in live:
        if f.is_valid:
            bm.faces.remove(f)
    for e in cluster_edges:
        if e.is_valid and not e.link_faces:
            bm.edges.remove(e)
    for v in orphan_vs:
        if v.is_valid and not v.link_faces:
            bm.verts.remove(v)

    ext2 = uv2.max(axis=0) - uv2.min(axis=0)
    mid2 = 0.5 * (uv2.max(axis=0) + uv2.min(axis=0))
    uv_n = (uv2 - mid2[None, :]) / np.maximum(0.5 * ext2[None, :], 1e-9)
    su = max(1, n_c // 4)
    sv = max(1, (n_c // 2) - su)
    c0 = int(np.argmin(np.hypot(uv_n[:, 0] + 1.0, uv_n[:, 1] + 1.0)))
    idx_cyc = [(c0 + k) % n_c for k in range(n_c)]

    def _arclen(arr):
        seg = np.linalg.norm(np.diff(arr, axis=0), axis=1)
        cum = np.concatenate([[0.0], np.cumsum(seg)])
        return cum / max(float(cum[-1]), 1e-12)

    B3 = pts_3d[idx_cyc[0 : su + 1]]
    R3 = pts_3d[idx_cyc[su : su + sv + 1]]
    T3 = pts_3d[idx_cyc[su + sv : 2 * su + sv + 1]][::-1]
    L3 = pts_3d[idx_cyc[2 * su + sv :] + [idx_cyc[0]]][::-1]
    sB, sT = _arclen(B3), _arclen(T3)
    tL, tR = _arclen(L3), _arclen(R3)

    grid_v: dict[tuple[int, int], object] = {}
    for i in range(su + 1):
        grid_v[(i, 0)] = loop_vs[idx_cyc[i]]
        grid_v[(i, sv)] = loop_vs[idx_cyc[2 * su + sv - i]]
    for j in range(1, sv):
        grid_v[(su, j)] = loop_vs[idx_cyc[su + j]]
        grid_v[(0, j)] = loop_vs[idx_cyc[(2 * su + 2 * sv - j) % n_c]]
    for i in range(1, su):
        s = 0.5 * (float(sB[i]) + float(sT[i]))
        for j in range(1, sv):
            t = 0.5 * (float(tL[j]) + float(tR[j]))
            pt = (
                (1.0 - t) * B3[i]
                + t * T3[i]
                + (1.0 - s) * L3[j]
                + s * R3[j]
                - (
                    (1.0 - s) * (1.0 - t) * B3[0]
                    + s * (1.0 - t) * B3[-1]
                    + s * t * T3[-1]
                    + (1.0 - s) * t * T3[0]
                )
            )
            grid_v[(i, j)] = bm.verts.new(Vector((float(pt[0]), float(pt[1]), float(pt[2]))))

    n_vec = Vector((float(n_avg[0]), float(n_avg[1]), float(n_avg[2])))
    created = []
    for i in range(su):
        for j in range(sv):
            try:
                fq = bm.faces.new((grid_v[(i, j)], grid_v[(i + 1, j)], grid_v[(i + 1, j + 1)], grid_v[(i, j + 1)]))
            except ValueError:
                continue
            fq.material_index = mat_idx
            fq.smooth = smooth_flag
            for ly, val in float_layers:
                fq[ly] = val
            for ly, val in int_layers:
                fq[ly] = val
            fq.normal_update()
            if fq.normal.length > 0.5 and fq.normal.dot(n_vec) < 0.0:
                fq.normal_flip()
                fq.normal_update()
            created.append(fq)
    return {"applied": True, "created_faces": created}


def _extract_crowned_subpatches(patch: list) -> list[list]:
    """Sub-segment a G1-smooth CAD shell (with tilt > 65 deg due to tangent perimeter fillets)
    into isolated gently-crowned sub-patches separated from high-curvature fillet ribbons.
    """
    fset = {f for f in patch if f.is_valid}
    if len(fset) < 20:
        return []
    # Try gentle curvature step thresholds (10 deg, 8 deg, 12 deg) to cleanly split dome from G1 fillet
    for step_deg in (10.0, 8.0, 12.0):
        cos_step = math.cos(math.radians(step_deg))
        visited = set()
        candidates: list[list] = []
        for seed in sorted(fset, key=lambda f: -f.calc_area()):
            if seed in visited or seed.normal.length < 0.5:
                continue
            q = deque([seed])
            visited.add(seed)
            cl = []
            while q:
                cur = q.popleft()
                cl.append(cur)
                for e in cur.edges:
                    if len(e.link_faces) != 2 or not e.smooth or e.seam:
                        continue
                    nb = e.link_faces[0] if e.link_faces[1] == cur else e.link_faces[1]
                    if nb not in fset or nb in visited or nb.normal.length < 0.5:
                        continue
                    if cur.normal.dot(nb.normal) >= cos_step:
                        visited.add(nb)
                        q.append(nb)
            if len(cl) < 16:
                continue
            fr = _cluster_pca_tangent_frame(cl)
            if fr is None:
                continue
            _o, _u, _v, _n, md = fr
            tilt = math.degrees(math.acos(max(-1.0, min(1.0, md))))
            if tilt > 48.0:
                continue
            lps = _extract_bmface_cluster_loops(cl)
            if lps is None or len(lps) < 2:
                continue
            # Verify it actually has 1 outer loop + >= 1 hole loop
            out_c = 0
            hol_c = 0
            for lp in lps:
                lp3 = np.array([tuple(v.co) for v in lp], dtype=np.float64)
                rel_lp = lp3 - _o[None, :]
                lp2 = np.column_stack([rel_lp @ _u, rel_lp @ _v])
                a_lp = topo_holes._signed_area_2d(lp2)
                if a_lp > 1e-12:
                    out_c += 1
                elif a_lp < -1e-12:
                    hol_c += 1
            if out_c == 1 and hol_c >= 1:
                candidates.append(cl)
        if candidates:
            return candidates
    return []


def _partition_smooth_patches(bm, sharp_deg: float = 30.0) -> list[list]:
    """Partition BMesh faces into smooth patches separated by sharp creases, seams, and material boundaries."""
    bm.normal_update()
    cos_sharp = math.cos(math.radians(float(sharp_deg)))
    sharp_edges = set()
    for e in bm.edges:
        if not e.is_valid:
            continue
        if not e.is_manifold or len(e.link_faces) != 2 or not e.smooth or e.seam:
            sharp_edges.add(e)
            continue
        f0, f1 = e.link_faces[0], e.link_faces[1]
        if f0.material_index != f1.material_index:
            sharp_edges.add(e)
            continue
        if f0.normal.length > 0.5 and f1.normal.length > 0.5 and f0.normal.dot(f1.normal) <= cos_sharp:
            sharp_edges.add(e)

    visited = set()
    patches: list[list] = []
    for seed in bm.faces:
        if not seed.is_valid or seed in visited:
            continue
        q = deque([seed])
        visited.add(seed)
        cl = []
        while q:
            cur = q.popleft()
            cl.append(cur)
            for e in cur.edges:
                if e in sharp_edges or len(e.link_faces) != 2:
                    continue
                nb = e.link_faces[0] if e.link_faces[1] == cur else e.link_faces[1]
                if nb.is_valid and nb not in visited:
                    visited.add(nb)
                    q.append(nb)
        patches.append(cl)
    return patches


def _pair_3d_smooth_tris_to_quads(bm, max_dihedral_deg: float = 35.0, faces=None) -> int:
    """Pair adjacent smooth triangles into strictly convex 3D quads via augmenting-path matching.

    Using maximum-cardinality augmenting paths (instead of greedy `join_triangles`) eliminates
    isolated `T - Q - T` triangles along CAD fillet ribbons, cylinder walls, and curved side walls.
    Dissolves a triangle-disjoint matching of smooth interior edges so every merged pair produces
    an exact 4-gon (zero n-gons) while strictly respecting sharp creases, UV seams, and materials.
    """
    import bmesh  # noqa: PLC0415

    bm.normal_update()
    if faces is not None:
        tris = [f for f in faces if f.is_valid and len(f.verts) == 3]
    else:
        tris = [f for f in bm.faces if f.is_valid and len(f.verts) == 3]
    nt = len(tris)
    if nt < 2:
        return 0
    f_to_i = {f: i for i, f in enumerate(tris)}
    cos_dih = math.cos(math.radians(float(max_dihedral_deg)))

    cands: list[tuple[float, int, int, object]] = []
    pair_edge: dict[tuple[int, int], object] = {}
    nbs: list[list[int]] = [[] for _ in range(nt)]

    cand_edges = list({e for f in tris for e in f.edges if e.is_valid})
    for e in cand_edges:
        if not e.is_valid or not e.is_manifold or len(e.link_faces) != 2:
            continue
        if not e.smooth or e.seam:
            continue
        f0, f1 = e.link_faces[0], e.link_faces[1]
        i0, i1 = f_to_i.get(f0), f_to_i.get(f1)
        if i0 is None or i1 is None or i0 == i1:
            continue
        if f0.material_index != f1.material_index:
            continue
        if f0.normal.length < 0.5 or f1.normal.length < 0.5:
            continue
        if f0.normal.dot(f1.normal) < cos_dih:
            continue
        # Order quad vertices (u, w1, v, w0) around shared edge e=(u, v)
        vs0 = list(f0.verts)
        u, v = e.verts[0], e.verts[1]
        u_idx = vs0.index(u)
        if vs0[(u_idx + 1) % 3] != v:
            u, v = v, u
        w0 = next((x for x in vs0 if x != u and x != v), None)
        w1 = next((x for x in f1.verts if x != u and x != v), None)
        if w0 is None or w1 is None or w0 == w1:
            continue
        if bm.edges.get((w0, w1)) is not None:
            continue
        n_mid = (f0.normal + f1.normal).normalized()
        n_np = np.array(tuple(n_mid), dtype=np.float64)
        ref = np.array([1.0, 0.0, 0.0]) if abs(n_np[0]) < 0.9 else np.array([0.0, 1.0, 0.0])
        ax_u = np.cross(n_np, ref)
        ax_u /= max(float(np.linalg.norm(ax_u)), 1e-12)
        ax_v = np.cross(n_np, ax_u)
        q3 = np.array([tuple(x.co) for x in (u, w1, v, w0)], dtype=np.float64)
        rel = q3 - q3.mean(axis=0)[None, :]
        q2 = np.column_stack([rel @ ax_u, rel @ ax_v])
        if topo_holes._signed_area_2d(q2) < 0.0:
            q2 = q2[::-1]
        if not topo_holes._is_good_quad_2d(q2, min_angle_deg=12.0, max_angle_deg=172.0):
            continue
        score = topo_holes._quad_quality_2d(q2) + 1.5 * float(f0.normal.dot(f1.normal))
        pk = (i0, i1) if i0 < i1 else (i1, i0)
        if pk not in pair_edge:
            pair_edge[pk] = e
            cands.append((score, i0, i1, e))
            nbs[i0].append(i1)
            nbs[i1].append(i0)

    if not cands:
        return 0
    cands.sort(key=lambda x: -x[0])
    match = [-1] * nt
    for _sc, i0, i1, _e in cands:
        if match[i0] == -1 and match[i1] == -1:
            match[i0] = i1
            match[i1] = i0

    # BFS augmenting paths to convert T - Q - ... - Q - T chains into pure quads!
    for _ in range(10):
        improved = False
        for start in range(nt):
            if match[start] != -1:
                continue
            parent: dict[int, int] = {start: -1}
            q_bfs = deque([start])
            found_end = -1
            while q_bfs and found_end == -1:
                u_t = q_bfs.popleft()
                for v_t in nbs[u_t]:
                    if v_t in parent:
                        continue
                    if match[v_t] == -1:
                        parent[v_t] = u_t
                        found_end = v_t
                        break
                    w_t = match[v_t]
                    if w_t not in parent:
                        parent[v_t] = u_t
                        parent[w_t] = v_t
                        q_bfs.append(w_t)
            if found_end != -1:
                cur = found_end
                while cur != -1:
                    prev = parent[cur]
                    next_cur = parent[prev]
                    match[cur] = prev
                    match[prev] = cur
                    cur = next_cur
                improved = True
        if not improved:
            break

    dissolve_es = []
    seen = [False] * nt
    for ti in range(nt):
        if seen[ti]:
            continue
        mate = match[ti]
        if mate != -1 and not seen[mate]:
            pk = (ti, mate) if ti < mate else (mate, ti)
            e = pair_edge.get(pk)
            if e is not None and e.is_valid:
                dissolve_es.append(e)
            seen[ti] = True
            seen[mate] = True
        else:
            seen[ti] = True

    if not dissolve_es:
        return 0
    bmesh.ops.dissolve_edges(bm, edges=dissolve_es, use_verts=False, use_face_split=False)
    return len(dissolve_es)


def retopo_cad_low_mesh(
    low_obj,
    high_obj=None,
    sharp_deg: float = 30.0,
    max_dev_mm: float = 0.15,
    mm_per_unit: float = 280.0,
) -> dict:
    """Single-call human-quad CAD retopology for LOW game meshes (with guaranteed rollback safety gate).

    Designed to run right after OpenCASCADE B-Rep tessellation in ``rbx_cad_bridge.py`` BEFORE
    ``rbx_uvparts`` & ``rbx_bake``:
      1. Snapshots the original mesh (``bm_backup``) for zero-risk bit-for-bit rollback.
      2. Preserves material slots and custom float/int face layers (e.g. ``kit_edge_r``).
      3. Runs ``topo_holes.retopo_planar_holes`` on straight-walled planar multi-hole plates,
         ``retopo_crowned_cad_face`` on curved-outline planar multi-hole & gently-crowned multi-hole/open
         patches (snapping interior/collar vertices back onto ``high_obj`` BVH when provided), and
         structured quad cleanup on cylindrical/fillet/bevel strips (0 n-gons everywhere).
      4. Verifies strict safety gates (non-manifold, zero n-gons, surface deviation <= ``max_dev_mm``,
         quad-rate non-regression) and cleanly rolls back if any gate fails.
    """
    import bmesh  # noqa: PLC0415

    bm_backup = bmesh.new()
    bm_backup.from_mesh(low_obj.data)
    bm_backup.verts.ensure_lookup_table()
    bm_backup.edges.ensure_lookup_table()
    bm_backup.faces.ensure_lookup_table()
    bm_backup.normal_update()

    before = _bm_topo_stats(bm_backup)
    if before["faces"] == 0:
        bm_backup.free()
        return {
            "applied": False,
            "rolled_back": False,
            "reason": "empty_mesh",
            "quad_rate_before": 0.0,
            "quad_rate_after": 0.0,
            "ngons_before": 0,
            "ngons_after": 0,
            "tris_before": 0,
            "tris_after": 0,
            "non_manifold_before": 0,
            "non_manifold_after": 0,
            "p95_dev_mm": 0.0,
            "max_dev_mm": 0.0,
            "crowned_patches_retopod": 0,
            "planar_hole_patches_retopod": 0,
        }

    # Reference BVH in `low_obj` local space (exact HIGH if provided, else original LOW)
    ref_bvh = _bvh_from_object_in_local(high_obj, low_obj) if high_obj is not None else None
    orig_bvh = _bvh_from_bmesh(bm_backup)
    if ref_bvh is None:
        ref_bvh = orig_bvh

    _p95_before, max_dev_before = _measure_bm_deviation_mm(bm_backup, ref_bvh, mm_per_unit=mm_per_unit)

    # Check if straight-walled rectangular planar multi-hole regions exist for `topo_holes.retopo_planar_holes`
    planar_hole_patches_retopod = 0
    crowned_patches_retopod = 0
    bm = bm_backup.copy()
    bm.normal_update()

    # Optional Pass 0: straight-walled planar multi-hole regions (<= 12 outer verts, e.g. machined plates/PCBs)
    try:
        pts_p0 = np.array([tuple(v.co) for v in bm.verts], dtype=np.float64)
        polys_p0 = [tuple(v.index for v in f.verts) for f in bm.faces]
        mats_p0 = [f.material_index for f in bm.faces]
        regs_p0 = topo_holes.detect_planar_holes(pts_p0, polys_p0, material_indices=mats_p0, flat_deg=1.0)
        has_simple_rect_holes = any(len(r.get("outer_loop", ())) <= 12 for r in regs_p0)
        if has_simple_rect_holes:
            # Test `topo_holes.retopo_planar_holes` on `low_obj`; keep only if strictly manifold & 0 n-gons
            bm.to_mesh(low_obj.data)
            low_obj.data.update()
            th_res = topo_holes.retopo_planar_holes(
                low_obj,
                unit_scale=float(mm_per_unit),
                ring_width_ratio=0.35,
                flat_deg=1.0,
                sharp_deg=sharp_deg,
                dissolve_collinear_sides=True,
                clean_flat_caps=False,
                use_square_collar=True,
                preserve_uvs=bool(low_obj.data.uv_layers),
                sync_seams=False,
                weighted_normal=False,
                skip_before_audit=True,
            )
            bm_th = bmesh.new()
            bm_th.from_mesh(low_obj.data)
            bm_th.normal_update()
            st_th = _bm_topo_stats(bm_th)
            if (
                int(th_res.get("regions_processed", 0)) > 0
                and st_th["non_manifold"] <= before["non_manifold"]
                and st_th["ngons"] == 0
            ):
                bm.free()
                bm = bm_th
                planar_hole_patches_retopod += int(th_res.get("regions_processed", 0))
            else:
                bm_th.free()
                bm_backup.to_mesh(low_obj.data)
                low_obj.data.update()
    except Exception:  # noqa: BLE001
        pass

    # Mark sharp B-Rep creases on `bm` (preserving existing sharp/seam edges)
    cos_sharp = math.cos(math.radians(float(sharp_deg)))
    for e in bm.edges:
        if not e.is_valid:
            continue
        if not e.is_manifold or len(e.link_faces) != 2:
            e.smooth = False
        else:
            f0, f1 = e.link_faces[0], e.link_faces[1]
            if f0.material_index != f1.material_index or (
                f0.normal.length > 0.5 and f1.normal.length > 0.5 and f0.normal.dot(f1.normal) <= cos_sharp
            ):
                e.smooth = False

    patches = _partition_smooth_patches(bm, sharp_deg=sharp_deg)
    modified_faces = set()

    for patch in patches:
        live = [f for f in patch if f.is_valid]
        if not live:
            continue

        p_ngons = sum(1 for f in live if len(f.verts) > 4)
        p_quads = sum(1 for f in live if len(f.verts) == 4)
        p_qrate = p_quads / float(len(live))

        frame = _cluster_pca_tangent_frame(live)
        is_planar = False
        max_tilt_deg = 180.0
        n_holes = 0
        outer_len = 0
        if frame is not None:
            _o, _u, _v, n_avg, min_dot = frame
            max_tilt_deg = math.degrees(math.acos(max(-1.0, min(1.0, min_dot))))
            is_planar = max_tilt_deg <= 1.5
            if max_tilt_deg <= 65.0:
                lps = _extract_bmface_cluster_loops(live)
                if lps is not None and len(lps) >= 1:
                    # Count outer vs hole loops
                    out_c = 0
                    hol_c = 0
                    for lp in lps:
                        lp3 = np.array([tuple(v.co) for v in lp], dtype=np.float64)
                        rel_lp = lp3 - _o[None, :]
                        lp2 = np.column_stack([rel_lp @ _u, rel_lp @ _v])
                        a_lp = topo_holes._signed_area_2d(lp2)
                        if a_lp > 1e-12:
                            out_c += 1
                            outer_len = len(lp)
                        elif a_lp < -1e-12:
                            hol_c += 1
                    if out_c == 1:
                        n_holes = hol_c

        # Case 1: Planar or gently-crowned multi-hole face -> `retopo_crowned_cad_face`!
        if n_holes >= 1 and max_tilt_deg <= 65.0 and (p_ngons > 0 or p_qrate < 0.85):
            res_c = retopo_crowned_cad_face(bm, live, ref_bvh, collar_width_ratio=0.35)
            if res_c.get("applied"):
                modified_faces.update(f for f in res_c.get("created_faces", ()) if f.is_valid)
                if is_planar:
                    planar_hole_patches_retopod += 1
                else:
                    crowned_patches_retopod += 1
                continue

        # Case 1b: G1-smooth shell with tilt > 65 deg (crowned multi-hole dome tangent to perimeter fillet):
        # Isolate the crowned dome sub-patch(es) cleanly and retopo them while keeping fillet ribbons intact!
        if max_tilt_deg > 65.0 and len(live) >= 30:
            sub_patches = _extract_crowned_subpatches(live)
            if sub_patches:
                sub_face_set = {f for sp in sub_patches for f in sp}
                for sp in sub_patches:
                    sp_live = [f for f in sp if f.is_valid]
                    if not sp_live:
                        continue
                    res_c = retopo_crowned_cad_face(bm, sp_live, ref_bvh, collar_width_ratio=0.35)
                    if res_c.get("applied"):
                        modified_faces.update(f for f in res_c.get("created_faces", ()) if f.is_valid)
                        crowned_patches_retopod += 1
                # Quadrangulate the remaining G1 fillet/side-wall faces using augmenting-path matching first!
                rem_shell = [f for f in live if f.is_valid and f not in sub_face_set]
                if rem_shell:
                    _pair_3d_smooth_tris_to_quads(bm, max_dihedral_deg=min(42.0, max(30.0, float(sharp_deg))), faces=rem_shell)
                    _quadrangulate_patch(bm, [f for f in rem_shell if f.is_valid], max_face_deg=min(35.0, sharp_deg), max_shape_deg=85.0)
                continue

        # Case 2: Planar n-gon / dense triangulated cap (0 holes, curved/circular outline >= 8 verts)
        if is_planar and n_holes == 0 and outer_len >= 8 and (p_ngons > 0 or (len(live) >= 6 and p_quads / max(len(live), 1) < 0.70)):
            # Try lean 100%-quad Coons grid first for convex even-vert circular caps (e.g. counterbore floors)
            res_coons = _coons_fill_convex_planar_cap(bm, live)
            if res_coons.get("applied"):
                modified_faces.update(f for f in res_coons.get("created_faces", ()) if f.is_valid)
                continue
            res_c = retopo_crowned_cad_face(bm, live, ref_bvh, collar_width_ratio=0.35)
            if res_c.get("applied"):
                modified_faces.update(f for f in res_c.get("created_faces", ()) if f.is_valid)
                continue

        # Case 3: Structured quad cleanup on cylinders, fillets, bevels, ruled blade lofts, etc.
        if p_ngons > 0:
            ngon_fs = [f for f in live if f.is_valid and len(f.verts) > 4]
            if ngon_fs:
                t_res = bmesh.ops.triangulate(bm, faces=ngon_fs, quad_method="BEAUTY", ngon_method="BEAUTY")
                live = [f for f in live if f.is_valid] + [f for f in t_res.get("faces", []) if f.is_valid]

        _pair_3d_smooth_tris_to_quads(bm, max_dihedral_deg=min(42.0, max(30.0, float(sharp_deg))), faces=live)
        _quadrangulate_patch(bm, [f for f in live if f.is_valid], max_face_deg=min(35.0, sharp_deg), max_shape_deg=85.0)

        # Case 4: Broad curved/crowned open patch that remained poorly triangulated (spider-web) after join_triangles
        live_after = [f for f in live if f.is_valid]
        if (
            not is_planar
            and n_holes == 0
            and max_tilt_deg <= 55.0
            and len(live_after) >= 10
            and outer_len >= 8
        ):
            q_after = sum(1 for f in live_after if len(f.verts) == 4) / float(len(live_after))
            if q_after < 0.72 and frame is not None:
                _o, _u, _v, _n, _md = frame
                cl_pts = np.array([tuple(v.co) for f in live_after for v in f.verts], dtype=np.float64)
                rel_p = cl_pts - _o[None, :]
                u_s = float((rel_p @ _u).max() - (rel_p @ _u).min())
                v_s = float((rel_p @ _v).max() - (rel_p @ _v).min())
                # Skip thin fillet ribbons (aspect < 0.12)
                if u_s > 1e-9 and (min(u_s, v_s) / max(u_s, v_s)) >= 0.12:
                    res_c = retopo_crowned_cad_face(bm, live_after, ref_bvh, collar_width_ratio=0.35)
                    if res_c.get("applied"):
                        modified_faces.update(f for f in res_c.get("created_faces", ()) if f.is_valid)
                        crowned_patches_retopod += 1

    # Global zero-ngon & final triangle-to-quad pass respecting sharp creases & materials
    bm.normal_update()
    rem_ngons = [f for f in bm.faces if f.is_valid and len(f.verts) > 4]
    if rem_ngons:
        bmesh.ops.triangulate(bm, faces=rem_ngons, quad_method="BEAUTY", ngon_method="BEAUTY")
        bm.normal_update()

    # Re-apply sharp crease flags before final join_triangles
    for e in bm.edges:
        if not e.is_valid:
            continue
        if not e.is_manifold or len(e.link_faces) != 2:
            e.smooth = False
        else:
            f0, f1 = e.link_faces[0], e.link_faces[1]
            if f0.material_index != f1.material_index or (
                f0.normal.length > 0.5 and f1.normal.length > 0.5 and f0.normal.dot(f1.normal) <= cos_sharp
            ):
                e.smooth = False

    rem_tris = [f for f in bm.faces if f.is_valid and len(f.verts) == 3]
    if len(rem_tris) >= 2:
        # Pass 1: high-quality near-planar / gentle-curve quad pairing
        bmesh.ops.join_triangles(
            bm,
            faces=rem_tris,
            cmp_seam=True,
            cmp_sharp=True,
            cmp_uvs=bool(bm.loops.layers.uv),
            cmp_vcols=False,
            cmp_materials=True,
            angle_face_threshold=math.radians(min(30.0, sharp_deg)),
            angle_shape_threshold=math.radians(82.0),
        )
        # Pass 2: pair remaining curved fillet/cylinder/flute triangles within smooth patches
        # (`cmp_sharp=True` guarantees sharp B-Rep creases are NEVER crossed!)
        rem_tris2 = [f for f in bm.faces if f.is_valid and len(f.verts) == 3]
        if len(rem_tris2) >= 2:
            bmesh.ops.join_triangles(
                bm,
                faces=rem_tris2,
                cmp_seam=True,
                cmp_sharp=True,
                cmp_uvs=bool(bm.loops.layers.uv),
                cmp_vcols=False,
                cmp_materials=True,
                angle_face_threshold=math.radians(48.0),
                angle_shape_threshold=math.radians(135.0),
            )
    # Pass 3: Augmenting-path 3D smooth triangle-to-quad pairing (cleans remaining adjacent smooth tri pairs)
    _pair_3d_smooth_tris_to_quads(bm, max_dihedral_deg=min(42.0, max(30.0, float(sharp_deg))))

    bmesh.ops.recalc_face_normals(bm, faces=bm.faces[:])
    bm.normal_update()

    # Recompute clean sharp edges & smooth faces
    for f in bm.faces:
        if f.is_valid:
            f.smooth = True
    for e in bm.edges:
        if not e.is_valid:
            continue
        if not e.is_manifold or len(e.link_faces) != 2:
            e.smooth = False
        else:
            f0, f1 = e.link_faces[0], e.link_faces[1]
            e.smooth = (
                f0.material_index == f1.material_index
                and f0.normal.length > 0.5
                and f1.normal.length > 0.5
                and f0.normal.dot(f1.normal) > cos_sharp
            )

    after = _bm_topo_stats(bm)

    # Measure surface deviation against `ref_bvh` (both whole mesh and modified retopo faces)
    p95_whole, max_whole = _measure_bm_deviation_mm(bm, ref_bvh, mm_per_unit=mm_per_unit)
    live_mod = [f for f in modified_faces if f.is_valid]
    if live_mod:
        p95_mod, max_mod = _measure_bm_deviation_mm(bm, ref_bvh, mm_per_unit=mm_per_unit, face_subset=live_mod)
    else:
        p95_mod, max_mod = p95_whole, max_whole

    # Strict safety gate verification
    fail_reason = None
    if after["non_manifold"] > before["non_manifold"]:
        fail_reason = f"non_manifold_regressed ({before['non_manifold']} -> {after['non_manifold']})"
    elif after["ngons"] > 0:
        fail_reason = f"ngons_remaining ({after['ngons']})"
    elif after["quad_rate"] + 1e-6 < before["quad_rate"]:
        fail_reason = f"quad_rate_regressed ({before['quad_rate']:.4f} -> {after['quad_rate']:.4f})"
    else:
        # Deviation gate: if original mesh was within max_dev_mm of high_obj, enforce whole-mesh <= max_dev_mm;
        # if original low_obj intentionally differed on unmodified fillets, enforce modified patches <= max_dev_mm
        # AND whole mesh did not worsen past max_dev_before + max_dev_mm.
        if max_dev_before <= float(max_dev_mm):
            if max_whole > float(max_dev_mm):
                fail_reason = f"max_dev_mm_exceeded ({max_whole:.5f} > {float(max_dev_mm):.5f})"
        else:
            if max_mod > float(max_dev_mm):
                fail_reason = f"modified_patch_dev_mm_exceeded ({max_mod:.5f} > {float(max_dev_mm):.5f})"
            elif max_whole > max_dev_before + float(max_dev_mm):
                fail_reason = f"whole_mesh_dev_mm_regressed ({max_whole:.5f} > {max_dev_before + float(max_dev_mm):.5f})"

    if fail_reason is not None:
        # Guaranteed clean bit-for-bit rollback to `bm_backup`
        bm_backup.to_mesh(low_obj.data)
        low_obj.data.update()
        bm.free()
        bm_backup.free()
        return {
            "applied": False,
            "rolled_back": True,
            "reason": fail_reason,
            "quad_rate_before": round(before["quad_rate"], 4),
            "quad_rate_after": round(before["quad_rate"], 4),
            "candidate_quad_rate": round(after["quad_rate"], 4),
            "ngons_before": before["ngons"],
            "ngons_after": before["ngons"],
            "tris_before": before["tris"],
            "tris_after": before["tris"],
            "non_manifold_before": before["non_manifold"],
            "non_manifold_after": before["non_manifold"],
            "p95_dev_mm": round(p95_mod if live_mod else p95_whole, 5),
            "max_dev_mm": round(max_mod if live_mod else max_whole, 5),
            "whole_p95_dev_mm": round(p95_whole, 5),
            "whole_max_dev_mm": round(max_whole, 5),
            "crowned_patches_retopod": crowned_patches_retopod,
            "planar_hole_patches_retopod": planar_hole_patches_retopod,
        }

    # Commit clean human-quad mesh to `low_obj`
    bm.to_mesh(low_obj.data)
    if len(low_obj.data.polygons):
        low_obj.data.polygons.foreach_set("use_smooth", [True] * len(low_obj.data.polygons))
    low_obj.data.update()
    bm.free()
    bm_backup.free()

    return {
        "applied": True,
        "rolled_back": False,
        "quad_rate_before": round(before["quad_rate"], 4),
        "quad_rate_after": round(after["quad_rate"], 4),
        "ngons_before": before["ngons"],
        "ngons_after": after["ngons"],
        "tris_before": before["tris"],
        "tris_after": after["tris"],
        "non_manifold_before": before["non_manifold"],
        "non_manifold_after": after["non_manifold"],
        "p95_dev_mm": round(p95_mod if (live_mod and max_dev_before > float(max_dev_mm)) else p95_whole, 5),
        "max_dev_mm": round(max_mod if (live_mod and max_dev_before > float(max_dev_mm)) else max_whole, 5),
        "whole_p95_dev_mm": round(p95_whole, 5),
        "whole_max_dev_mm": round(max_whole, 5),
        "crowned_patches_retopod": crowned_patches_retopod,
        "planar_hole_patches_retopod": planar_hole_patches_retopod,
    }
