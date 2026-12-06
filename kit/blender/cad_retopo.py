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


# ---------------------------------------------------------------------------
# Public API: retopo_cad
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
) -> dict:
    """Reconstruct clean quad-dominant hard-surface topology from a CAD mesh + optional B-rep metadata.

    Args:
        obj: Blender mesh object (modified in place).
        meta: Optional semantic B-rep metadata dict or path to JSON emitted by `cad_run.py --meta`.
            When ``None``, face semantics are inferred automatically via `infer_face_semantics(...)`.
        unit_scale: Physical unit scale (``"studs"``, ``"meters"``, ``"mm"``, or ``None`` to auto-detect).
        sharp_deg: Sharp crease threshold in degrees.
        flat_deg: Coplanar face clustering threshold in degrees.
        ring_width_ratio: Concentric support-loop width ratio passed to `topo_holes.retopo_planar_holes`.
        min_cyl_segs: Minimum cylinder circumferential segments.
        max_cyl_segs: Maximum cylinder circumferential segments.
        retopo_holes: Run `topo_holes.retopo_planar_holes` on planar B-rep faces with holes.
        weighted_normal: Apply `WEIGHTED_NORMAL(keep_sharp=True)` at completion.

    Returns:
        Dict with semantic summary, reconstruction stats, and final `topo_audit` report.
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

    # Resolve live BMFace handles per semantic B-rep face BEFORE modifying topology
    patch_faces = _resolve_patch_bmfaces(bm, loaded_meta)

    # Step 2: Reconstruct cylindrical B-rep faces as radius-matched uniform quad rings
    cyl_quads_joined = 0
    cylinders_stepped = 0
    cyl_edges_dissolved = 0

    for rec in loaded_meta.get("faces", []):
        sem = str(rec.get("semantic", rec.get("geom_type", "")))
        if sem != "cylinder":
            continue
        flist = [f for f in patch_faces.get(int(rec["face_id"]), []) if f.is_valid]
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
        flist = [f for f in patch_faces.get(int(rec["face_id"]), []) if f.is_valid]
        if not flist:
            continue
        fillet_quads_joined += _quadrangulate_patch(bm, flist, max_face_deg=45.0, max_shape_deg=88.0)
        fillet_patches_processed += 1

    # Also quadrangulate any remaining smooth non-planar curved patches (cones, spheres, freeform)
    for rec in loaded_meta.get("faces", []):
        sem = str(rec.get("semantic", rec.get("geom_type", "")))
        if sem in ("cone", "sphere", "freeform"):
            flist = [f for f in patch_faces.get(int(rec["face_id"]), []) if f.is_valid]
            if flist:
                _quadrangulate_patch(bm, flist, max_face_deg=30.0, max_shape_deg=85.0)

    # Also quadrangulate simple planar B-rep faces (rectangles / 4-gon side walls) cleanly
    bm.normal_update()
    for rec in loaded_meta.get("faces", []):
        sem = str(rec.get("semantic", rec.get("geom_type", "")))
        if sem != "planar":
            continue
        flist = [f for f in patch_faces.get(int(rec["face_id"]), []) if f.is_valid]
        if len(flist) == 2 and all(len(f.verts) == 3 for f in flist):
            _quadrangulate_patch(bm, flist, max_face_deg=max(2.0, flat_deg * 2.0), max_shape_deg=88.0)

    # Merge coplanar planar-cap triangles before stepping cylinder longitudinal loops
    # so cylinder rim verts become clean valence-3 during loop dissolve!
    bm.normal_update()
    for rec in loaded_meta.get("faces", []):
        sem = str(rec.get("semantic", rec.get("geom_type", "")))
        if sem != "cylinder":
            continue
        flist = [f for f in patch_faces.get(int(rec["face_id"]), []) if f.is_valid]
        if not flist:
            continue
        r_mm = rec.get("radius_mm")
        r_studs = (float(r_mm) / 280.0) if (r_mm is not None and float(r_mm) > 0.0) else None
        st, dis = _step_cylinder_patch(bm, flist, radius_studs=r_studs, min_segs=min_cyl_segs, max_segs=max_cyl_segs)
        cylinders_stepped += st
        cyl_edges_dissolved += dis

    # Ensure zero n-gons left from cylinder stepping before planar-hole pass
    bm.normal_update()
    ngons_pre = [f for f in bm.faces if f.is_valid and len(f.verts) > 4]
    if ngons_pre:
        bmesh.ops.triangulate(bm, faces=ngons_pre, quad_method="BEAUTY", ngon_method="BEAUTY")
        bm.normal_update()
    _mark_brep_creases(bm, {"faces": [], "sharp_face_pairs": [], "sharp_vertex_pairs": []}, sharp_deg=sharp_deg)
    bm.to_mesh(obj.data)
    bm.free()
    obj.data.update()

    # Step 4: Also run global radius-matched cylinder stepping ONLY when any full cylinder exists
    has_cyl = any(str(r.get("semantic", r.get("geom_type", ""))) == "cylinder" for r in loaded_meta.get("faces", []))
    if has_cyl:
        extra_cyl = retopo_hardsurface.step_cylinder_segments(obj, min_segs=min_cyl_segs, max_segs=max_cyl_segs)
        cylinders_stepped += int(extra_cyl.get("cylinders_stepped", 0))
        cyl_edges_dissolved += int(extra_cyl.get("edges_dissolved", 0))

    # Step 4b: Rebuild convex hole-free rounded-corner planar caps (>= 8 boundary verts, e.g. filleted box tops)
    # AFTER cylinder stepping with a clean 1-ring inward quad support loop + radial center quads (0% slivers, >85% quads!)
    if not has_cyl:
        bm_cap = bmesh.new()
        bm_cap.from_mesh(obj.data)
        bm_cap.normal_update()
        _mark_brep_creases(bm_cap, {"faces": [], "sharp_face_pairs": [], "sharp_vertex_pairs": []}, sharp_deg=sharp_deg)
        cos_fl = math.cos(math.radians(max(1.5, flat_deg)))
        visited_c = set()
        cap_clusters = []
        for f in bm_cap.faces:
            if f in visited_c or f.normal.length < 0.5:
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
                        if o2 not in visited_c and o2.material_index == cf.material_index and o2.normal.length > 0.5 and o2.normal.normalized().dot(n0) >= cos_fl:
                            visited_c.add(o2)
                            q_c.append(o2)
            if len(cl_c) >= 4:
                cap_clusters.append(cl_c)
        changed_caps = False
        for cl_c in cap_clusters:
            fset = {f for f in cl_c if f.is_valid}
            if len(fset) < 4:
                continue
            int_es = [e for f in fset for e in f.edges if e.is_valid and len(e.link_faces) == 2 and e.link_faces[0] in fset and e.link_faces[1] in fset]
            int_es = list(set(int_es))
            b_edges = {e for f in fset for e in f.edges if len(e.link_faces) != 2 or any(lf not in fset for lf in e.link_faces)}
            adj_b = {}
            for e in b_edges:
                adj_b.setdefault(e.verts[0], []).append(e)
                adj_b.setdefault(e.verts[1], []).append(e)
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
            if n_loops == 1 and len(b_edges) >= 8 and int_es:
                try:
                    bmesh.ops.dissolve_edges(bm_cap, edges=int_es, use_verts=True, use_face_split=False)
                    bm_cap.normal_update()
                    for cf in [f for f in bm_cap.faces if f.is_valid and len(f.verts) >= 8 and any(e in b_edges for e in f.edges)]:
                        vs = list(cf.verts)
                        n_c = len(vs)
                        norm_c = cf.normal.normalized() if cf.normal.length > 0.5 else None
                        if norm_c is None:
                            continue
                        cent_c = sum((v.co for v in vs), vs[0].co * 0.0) / float(n_c)
                        is_conv = all((vs[(k + 1) % n_c].co - vs[k].co).cross(vs[(k + 2) % n_c].co - vs[(k + 1) % n_c].co).dot(norm_c) >= -1e-7 for k in range(n_c))
                        if not is_conv:
                            continue
                        mat_c, sm_c = cf.material_index, cf.smooth
                        bm_cap.faces.remove(cf)
                        inner_v = [bm_cap.verts.new(v.co.lerp(cent_c, 0.30)) for v in vs]
                        for k in range(n_c):
                            k1 = (k + 1) % n_c
                            fq = bm_cap.faces.new((vs[k], vs[k1], inner_v[k1], inner_v[k]))
                            fq.material_index = mat_c
                            fq.smooth = sm_c
                        cv = bm_cap.verts.new(cent_c)
                        for k in range(0, n_c - (n_c % 2), 2):
                            # Start quad at `cv` so fan triangulation splits radially (cv -> inner_v[k+1]): 0% slivers!
                            fq2 = bm_cap.faces.new((cv, inner_v[k], inner_v[(k + 1) % n_c], inner_v[(k + 2) % n_c]))
                            fq2.material_index = mat_c
                            fq2.smooth = sm_c
                        if n_c % 2 == 1:
                            ft = bm_cap.faces.new((cv, inner_v[-1], inner_v[0]))
                            ft.material_index = mat_c
                            ft.smooth = sm_c
                        changed_caps = True
                except Exception:  # noqa: BLE001
                    pass
        if changed_caps:
            bm_cap.normal_update()
            bm_cap.to_mesh(obj.data)
            obj.data.update()
        bm_cap.free()

    # Step 5: Reconstruct planar faces with holes via topo_holes.retopo_planar_holes(...)
    holes_res = None
    if retopo_holes:
        holes_res = topo_holes.retopo_planar_holes(
            obj,
            unit_scale=mm_per_unit,
            ring_width_ratio=ring_width_ratio,
            flat_deg=flat_deg,
            sharp_deg=sharp_deg,
            dissolve_collinear_sides=True,
            clean_flat_caps=True,
            preserve_uvs=True,
            sync_seams=True,
            weighted_normal=False,
        )

    # Step 6: Clean remaining redundant coplanar interior vertices on hole-free planar faces
    # while leaving our newly built hole support rings untouched!
    bm = bmesh.new()
    bm.from_mesh(obj.data)
    bm.normal_update()
    # Final sharp crease + UV seam synchronization
    sharp_count, seam_count = topo_holes._mark_sharp_and_seams(bm, sharp_deg=sharp_deg)
    # Safety check: zero n-gons
    leftover_ngons = [f for f in bm.faces if f.is_valid and len(f.verts) > 4]
    if leftover_ngons:
        retopo_hardsurface._fix_ngons_and_slivers(bm, angle_deg=flat_deg, min_edge=min(1e-5, diag * 1e-4))
        sharp_count, seam_count = topo_holes._mark_sharp_and_seams(bm, sharp_deg=sharp_deg)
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
        "holes_processed": int(holes_res["holes_processed"]) if holes_res else 0,
        "support_rings_added": int(holes_res["support_rings_added"]) if holes_res else 0,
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
