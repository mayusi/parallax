"""atlas_consolidate.py — Production draw-call & texture-atlas consolidation for multi-part assemblies.

Provides pure-numpy canonical geometry fingerprinting, shared-instance detection,
and draw-call triangle-budget clustering (testable without Blender), plus a
Blender 5.2 atlas consolidation pipeline that:
  1. Deduplicates UVs across identical repeated sub-parts (bolts, pins, SMDs,
     fasteners, ribs) so all copies share ONE UV island patch for massive
     texel-density gains.
  2. Packs unique UV islands via ``rbx_uvpack.pack_best`` with mip-safe padding
     (``bake_cage.mip_safe_padding`` / ``max(4, target_res // 128)``) and
     optional per-part importance weighting.
  3. Clusters multi-part assemblies into optimal draw-call groups respecting
     per-engine triangle caps (default 20,000 tris for Roblox; configurable
     for Godot, Unreal 5, Unity).
"""

from __future__ import annotations

import hashlib
import math
import os
import sys

import numpy as np

_HERE = os.path.dirname(os.path.abspath(__file__))
if _HERE not in sys.path:
    sys.path.insert(0, _HERE)

import bake_cage  # noqa: E402
import rbx_uvpack  # noqa: E402


def _quantize(val: float, tol: float) -> int:
    """Quantize a non-negative scalar to integer bins of width `tol` with stable tie-breaking."""
    t = max(float(tol), 1e-9)
    return int(math.floor(float(val) / t + 0.5 + 1e-7))


def canonical_mesh_signature(verts, faces, tol: float = 1e-3) -> str:
    """Compute a translation- and rotation-invariant canonical geometric fingerprint.

    Combines vertex/face/edge counts, face-arity distribution, PCA principal
    singular extents, sorted centroid distances, and a sorted edge-length
    signature quantized at ``tol`` so identical repeated sub-parts at any
    3D position or rotation produce the exact same SHA-256 hex signature.

    Parameters
    ----------
    verts : array-like (V, 3)
    faces : sequence of vertex-index sequences
    tol : float, geometric quantization tolerance in mesh units (default 1e-3)

    Returns
    -------
    str : 24-character hex digest uniquely identifying the canonical mesh shape.
    """
    pts = np.asarray(verts, dtype=np.float64).reshape(-1, 3)
    n_verts = len(pts)
    n_faces = len(faces)
    if n_verts == 0 or n_faces == 0:
        return hashlib.sha256(f"empty:{n_verts}:{n_faces}".encode("ascii")).hexdigest()[:24]

    t = max(float(tol), 1e-9)
    center = pts.mean(axis=0)
    rel = pts - center

    # 1. Rotation-invariant PCA principal extents (singular values of centered vertices).
    _u, svals, _vt = np.linalg.svd(rel, full_matrices=False)
    # Pad to 3 singular values if < 3 vertices.
    pca_ext = np.zeros(3, dtype=np.float64)
    pca_ext[: len(svals)] = np.sort(svals)[::-1] / math.sqrt(float(n_verts))
    pca_q = tuple(_quantize(x, t) for x in pca_ext)

    # 2. Rotation- and permutation-invariant sorted radii from centroid.
    radii = np.sort(np.linalg.norm(rel, axis=1))
    # Summarize via quantized quantiles + mean + max so signature stays compact even on dense meshes.
    q_grid = np.linspace(0.0, 1.0, 17)
    radii_q = tuple(_quantize(x, t) for x in np.quantile(radii, q_grid))

    # 3. Unique undirected edge lengths & face arity histogram.
    edge_set: set[tuple[int, int]] = set()
    arities: dict[int, int] = {}
    face_areas: list[float] = []
    for f in faces:
        idx = [int(v) for v in f]
        k = len(idx)
        arities[k] = arities.get(k, 0) + 1
        if k < 2:
            continue
        for j in range(k):
            a, b = idx[j], idx[(j + 1) % k]
            if a != b:
                edge_set.add((a, b) if a < b else (b, a))
        if k >= 3:
            p = pts[idx]
            c = p.mean(axis=0)
            r = p - c
            area = 0.5 * float(np.linalg.norm(np.cross(r, np.roll(r, -1, axis=0)).sum(axis=0)))
            face_areas.append(area)

    if edge_set:
        e_arr = np.array(list(edge_set), dtype=np.int64)
        e_lens = np.sort(np.linalg.norm(pts[e_arr[:, 1]] - pts[e_arr[:, 0]], axis=1))
        e_hist_q = tuple(_quantize(x, t) for x in np.quantile(e_lens, q_grid))
        e_sum_q = _quantize(float(e_lens.sum()), t * max(1.0, math.sqrt(len(e_lens))))
    else:
        e_hist_q = ()
        e_sum_q = 0

    total_area = float(sum(face_areas)) if face_areas else 0.0
    area_tol = max(t * max(float(radii[-1]) if len(radii) else 1.0, 1.0), 1e-7)
    area_q = _quantize(total_area, area_tol)

    payload = (
        f"V={n_verts}|F={n_faces}|E={len(edge_set)}|"
        f"AR={sorted(arities.items())}|PCA={pca_q}|"
        f"RAD={radii_q}|ELEN={e_hist_q}|ESUM={e_sum_q}|AREA={area_q}"
    )
    return hashlib.sha256(payload.encode("ascii")).hexdigest()[:24]


def detect_shared_instances(
    part_records: list[dict],
    tol: float = 1e-3,
    match_material: bool = True,
    include_singletons: bool = False,
) -> list[list[str]]:
    """Group geometrically identical sub-parts so copies can share one UV island patch.

    Parameters
    ----------
    part_records : list[dict]
        Each dict contains ``"name"`` (str), plus either ``"signature"`` (str) or
        ``"verts"`` and ``"faces"``, and optional ``"material"`` (str).
    tol : float
        Quantization tolerance passed to ``canonical_mesh_signature`` when computing signatures.
    match_material : bool
        If True and ``"material"`` is present, only group parts with the same material.
    include_singletons : bool
        If False (default), return only shared groups with >= 2 copies. If True, return all
        partition groups including singletons.

    Returns
    -------
    list[list[str]]
        Grouped part names sorted by descending group size, then first part name.
    """
    buckets: dict[tuple[str, str], list[str]] = {}
    for rec in part_records:
        name = str(rec["name"])
        sig = rec.get("signature")
        if not sig:
            sig = canonical_mesh_signature(rec["verts"], rec["faces"], tol=tol)
        mat_key = str(rec.get("material") or "") if match_material else ""
        buckets.setdefault((sig, mat_key), []).append(name)

    groups = [
        names
        for names in buckets.values()
        if include_singletons or len(names) >= 2
    ]
    groups.sort(key=lambda g: (-len(g), g[0]))
    return groups


def cluster_draw_calls(
    part_records: list[dict],
    max_tris_per_group: int = 20000,
    group_by_material: bool = True,
) -> list[dict]:
    """Pack multi-part assemblies into optimal draw-call groups under a per-group triangle cap.

    Uses First-Fit Decreasing (FFD) bin packing per material bucket (with spatial
    centroid proximity tie-breaking when ``"centroid"`` is provided) to minimize
    draw-call count while keeping each group <= ``max_tris_per_group``.

    Parameters
    ----------
    part_records : list[dict]
        Each dict contains ``"name"`` (str), ``"tris"`` (int), optional ``"material"`` (str),
        and optional ``"centroid"`` (3-tuple/array).
    max_tris_per_group : int
        Per-draw-call triangle limit (default 20,000 for Roblox; e.g. 65,535+ for Godot/UE5/Unity).
    group_by_material : bool
        If True, only cluster parts sharing the same material into a draw-call group.

    Returns
    -------
    list[dict]
        Ordered list of draw-call group specs with ``group_id``, ``name``, ``material``,
        ``parts``, ``part_count``, ``tris``, ``utilization``, and ``exceeds_cap``.
    """
    cap = max(1, int(max_tris_per_group))
    if not part_records:
        return []

    by_mat: dict[str, list[dict]] = {}
    for rec in part_records:
        mat = str(rec.get("material") or "default") if group_by_material else "all"
        by_mat.setdefault(mat, []).append(rec)

    groups_out: list[dict] = []
    for mat in sorted(by_mat):
        items = sorted(by_mat[mat], key=lambda r: (-int(r["tris"]), str(r["name"])))
        bins: list[dict] = []

        for rec in items:
            name = str(rec["name"])
            tris = max(0, int(rec["tris"]))
            c_raw = rec.get("centroid")
            centroid = np.asarray(c_raw, dtype=np.float64).reshape(3) if c_raw is not None else None

            # Find all bins that fit this part; prefer spatially closest bin (or tightest fit).
            best_idx = None
            best_key = None
            for bi, b in enumerate(bins):
                if b["tris"] + tris <= cap:
                    if centroid is not None and b["centroid_sum"] is not None:
                        b_c = b["centroid_sum"] / float(b["centroid_cnt"])
                        dist = float(np.linalg.norm(centroid - b_c))
                        key = (round(dist, 4), cap - (b["tris"] + tris), bi)
                    else:
                        # Best-fit decreasing tie-breaker when no spatial centroids provided.
                        key = (0.0, cap - (b["tris"] + tris), bi)
                    if best_key is None or key < best_key:
                        best_key = key
                        best_idx = bi

            if best_idx is None:
                bins.append(
                    {
                        "material": mat,
                        "parts": [name],
                        "tris": tris,
                        "centroid_sum": centroid.copy() if centroid is not None else None,
                        "centroid_cnt": 1 if centroid is not None else 0,
                        "exceeds_cap": tris > cap,
                    }
                )
            else:
                b = bins[best_idx]
                b["parts"].append(name)
                b["tris"] += tris
                if centroid is not None:
                    if b["centroid_sum"] is None:
                        b["centroid_sum"] = centroid.copy()
                        b["centroid_cnt"] = 1
                    else:
                        b["centroid_sum"] = b["centroid_sum"] + centroid
                        b["centroid_cnt"] += 1

        for b in bins:
            gid = len(groups_out)
            groups_out.append(
                {
                    "group_id": gid,
                    "name": f"AtlasGroup_{gid:02d}",
                    "material": b["material"],
                    "parts": b["parts"],
                    "part_count": len(b["parts"]),
                    "tris": int(b["tris"]),
                    "utilization": round(float(b["tris"]) / float(cap), 4),
                    "exceeds_cap": bool(b["exceeds_cap"]),
                }
            )

    return groups_out


# ---------------------------------------------------------------------------
# Blender 5.2 Pipeline
# ---------------------------------------------------------------------------

def _ensure_object_uvs(obj) -> None:
    """Ensure mesh object has an active UV layer; unwrap cleanly if missing."""
    import bpy  # noqa: PLC0415

    me = obj.data
    if me.uv_layers and me.uv_layers.active is not None:
        return
    me.uv_layers.new(name="UVMap")
    bpy.ops.object.select_all(action="DESELECT")
    obj.select_set(True)
    bpy.context.view_layer.objects.active = obj
    bpy.ops.object.mode_set(mode="EDIT")
    bpy.ops.mesh.select_all(action="SELECT")
    bpy.ops.uv.smart_project(angle_limit=math.radians(66.0), island_margin=0.01)
    bpy.ops.object.mode_set(mode="OBJECT")
    # Blender 5.2: re-fetch mesh & UV layer after exiting Edit Mode.
    me = obj.data
    _uv = me.uv_layers.active
    me.update()


def _extract_obj_record(obj, tol: float = 1e-3) -> dict:
    """Extract canonical geometry signature, triangle count, centroid, and material name."""
    me = obj.data
    n_verts = len(me.vertices)
    verts = np.empty(n_verts * 3, dtype=np.float64)
    me.vertices.foreach_get("co", verts)
    verts = verts.reshape(-1, 3)

    # Apply non-translational linear scale (rotation-invariant under canonical_mesh_signature)
    # so differently scaled objects do not share UV patches while rotated/translated copies do.
    mw3 = np.array(obj.matrix_world.to_3x3(), dtype=np.float64)
    scaled_verts = verts @ mw3.T
    faces = [tuple(p.vertices) for p in me.polygons]
    me.calc_loop_triangles()
    n_tris = len(me.loop_triangles)

    mat_name = "default"
    if me.materials and me.materials[0] is not None:
        mat_name = me.materials[0].name

    world_pts = scaled_verts + np.array(obj.matrix_world.translation[:], dtype=np.float64)
    centroid = world_pts.mean(axis=0) if len(world_pts) else np.zeros(3, dtype=np.float64)

    return {
        "name": obj.name,
        "obj": obj,
        "signature": canonical_mesh_signature(scaled_verts, faces, tol=tol),
        "tris": n_tris,
        "material": mat_name,
        "centroid": centroid,
        "verts_world_rot": scaled_verts,
    }


def _read_tri_uvs_and_islands(obj):
    """Read (tri_loops, tri_verts, uv_tri, isl, all_uv) for a Blender mesh object."""
    me = obj.data
    uv_layer = me.uv_layers.active
    me.calc_loop_triangles()
    n_tris = len(me.loop_triangles)
    if n_tris == 0 or uv_layer is None:
        return (
            np.zeros(0, np.int64),
            np.zeros((0, 3), np.int64),
            np.zeros((0, 3, 2), np.float64),
            np.zeros(0, np.int64),
            np.zeros((0, 2), np.float64),
        )
    tri_loops = np.empty(n_tris * 3, dtype=np.int64)
    tri_verts = np.empty(n_tris * 3, dtype=np.int64)
    me.loop_triangles.foreach_get("loops", tri_loops)
    me.loop_triangles.foreach_get("vertices", tri_verts)
    tri_verts = tri_verts.reshape(-1, 3)

    all_uv = np.empty(len(me.loops) * 2, dtype=np.float64)
    uv_layer.data.foreach_get("uv", all_uv)
    all_uv_2d = all_uv.reshape(-1, 2)
    uv_tri = all_uv_2d[tri_loops.reshape(-1, 3)]
    isl = rbx_uvpack.islands(tri_verts, uv_tri)
    return tri_loops, tri_verts, uv_tri, isl, all_uv_2d


def _copy_master_uvs_to_duplicate(master_obj, dup_obj) -> None:
    """Transfer packed master UV coordinates cleanly onto a duplicate instance mesh."""
    m_me = master_obj.data
    d_me = dup_obj.data
    m_uv = m_me.uv_layers.active
    if not d_me.uv_layers:
        d_me.uv_layers.new(name="UVMap")
    d_uv = d_me.uv_layers.active
    if m_uv is None or d_uv is None:
        return

    # Fast exact path: identical loop & polygon structure (standard instanced/duplicated meshes).
    if len(m_me.loops) == len(d_me.loops) and len(m_me.polygons) == len(d_me.polygons):
        buf = np.empty(len(m_me.loops) * 2, dtype=np.float64)
        m_uv.data.foreach_get("uv", buf)
        d_uv.data.foreach_set("uv", buf)
        d_me.update()
        return

    # Fallback: match vertices via PCA-aligned nearest vertex in centered local space.
    m_co = np.empty(len(m_me.vertices) * 3, dtype=np.float64)
    m_me.vertices.foreach_get("co", m_co)
    m_co = m_co.reshape(-1, 3)
    d_co = np.empty(len(d_me.vertices) * 3, dtype=np.float64)
    d_me.vertices.foreach_get("co", d_co)
    d_co = d_co.reshape(-1, 3)

    m_buf = np.empty(len(m_me.loops) * 2, dtype=np.float64)
    m_uv.data.foreach_get("uv", m_buf)
    m_buf = m_buf.reshape(-1, 2)

    m_vert_uv = np.zeros((len(m_me.vertices), 2), dtype=np.float64)
    for li, loop in enumerate(m_me.loops):
        m_vert_uv[loop.vertex_index] = m_buf[li]

    # Align centered frames using PCA eigenvectors.
    mc = m_co - m_co.mean(axis=0)
    dc = d_co - d_co.mean(axis=0)
    _, _, vm = np.linalg.svd(mc, full_matrices=False)
    _, _, vd = np.linalg.svd(dc, full_matrices=False)
    m_aligned = mc @ vm.T
    d_aligned = dc @ vd.T

    d_buf = np.empty((len(d_me.loops), 2), dtype=np.float64)
    for li, loop in enumerate(d_me.loops):
        pt = d_aligned[loop.vertex_index]
        nearest = int(np.argmin(np.linalg.norm(m_aligned - pt, axis=1)))
        d_buf[li] = m_vert_uv[nearest]
    d_uv.data.foreach_set("uv", d_buf.ravel())
    d_me.update()


def consolidate_atlas(
    objs,
    target_res: int = 2048,
    max_tris_per_group: int = 20000,
    share_instance_uvs: bool = True,
    importance_weights=None,
    padding_px: int | None = None,
    group_by_material: bool = True,
    signature_tol: float = 1e-3,
) -> dict:
    """Consolidate multi-part meshes into a shared-UV atlas and draw-call groups.

    1. Deduplicates UVs across identical instanced sub-parts so every repeated
       copy overlaps cleanly onto its master UV island patch.
    2. Packs unique UV islands via ``rbx_uvpack.pack_best`` with mip-safe padding
       (``bake_cage.mip_safe_padding(target_res)`` or ``max(4, target_res // 128)``).
    3. Clusters objects into draw-call groups respecting ``max_tris_per_group``.

    Returns
    -------
    dict with ``before_objects``, ``after_groups``, ``draw_call_groups``,
    ``total_uv_islands``, ``unique_uv_islands``, ``shared_instance_groups``,
    ``deduplicated_objects``, ``instanced_uv_savings_pct``, ``uv_coverage``,
    ``texel_gain_factor``, ``target_res``, ``padding_px``, ``pack_scale``.
    """
    mesh_objs = [o for o in objs if o is not None and getattr(o, "type", None) == "MESH"]
    pad = int(bake_cage.mip_safe_padding(target_res) if padding_px is None else padding_px)
    if not mesh_objs:
        return {
            "before_objects": 0,
            "after_groups": 0,
            "draw_call_groups": [],
            "total_uv_islands": 0,
            "unique_uv_islands": 0,
            "shared_instance_groups": [],
            "deduplicated_objects": 0,
            "instanced_uv_savings_pct": 0.0,
            "uv_coverage": 0.0,
            "texel_gain_factor": 1.0,
            "target_res": int(target_res),
            "padding_px": pad,
            "pack_scale": 1.0,
        }

    # 1. Ensure UVs and build canonical signatures.
    for o in mesh_objs:
        _ensure_object_uvs(o)

    records = [_extract_obj_record(o, tol=signature_tol) for o in mesh_objs]
    rec_by_name = {r["name"]: r for r in records}

    # 2. Detect shared instances.
    if share_instance_uvs:
        all_groups = detect_shared_instances(
            records,
            tol=signature_tol,
            match_material=group_by_material,
            include_singletons=True,
        )
        shared_groups = [g for g in all_groups if len(g) >= 2]
    else:
        all_groups = [[r["name"]] for r in records]
        shared_groups = []

    master_names = [g[0] for g in all_groups]
    dup_to_master: dict[str, str] = {}
    for g in all_groups:
        m_name = g[0]
        for dup_name in g[1:]:
            dup_to_master[dup_name] = m_name

    # 3. Read triangle UVs & islands across all objects (for savings accounting) and masters (for packing).
    total_uv_islands = 0
    total_uv_area_all = 0.0
    for r in records:
        _tl, _tv, uv_tri, isl, _all_uv = _read_tri_uvs_and_islands(r["obj"])
        r["_island_count"] = int(isl.max()) + 1 if len(isl) else 0
        total_uv_islands += r["_island_count"]
        total_uv_area_all += rbx_uvpack.cover(uv_tri) if len(uv_tri) else 0.0

    master_uv_chunks = []
    master_isl_chunks = []
    master_meta = []
    next_isl_id = 0
    isl_weight_map: dict[int, float] = {}

    for m_name in master_names:
        m_obj = rec_by_name[m_name]["obj"]
        tri_loops, tri_verts, uv_tri, isl, all_uv = _read_tri_uvs_and_islands(m_obj)
        if not len(uv_tri):
            continue

        # Normalize each object's UV scale to its actual 3D surface area before combined packing
        # so multi-part texel density stays consistent across differently sized objects!
        me = m_obj.data
        co = np.empty(len(me.vertices) * 3, dtype=np.float64)
        me.vertices.foreach_get("co", co)
        co = co.reshape(-1, 3) @ np.array(m_obj.matrix_world.to_3x3(), dtype=np.float64).T
        p3 = co[tri_verts]
        a3 = float((0.5 * np.linalg.norm(np.cross(p3[:, 1] - p3[:, 0], p3[:, 2] - p3[:, 0]), axis=1)).sum())
        a2 = rbx_uvpack.cover(uv_tri)
        if a3 > 1e-12 and a2 > 1e-12:
            norm_scale = math.sqrt(a3 / a2)
            center = uv_tri.reshape(-1, 2).mean(axis=0)
            uv_tri = (uv_tri - center) * norm_scale + center

        n_isl = int(isl.max()) + 1
        global_isl = isl + next_isl_id

        # Resolve per-object importance weight if provided.
        w_obj = 1.0
        if importance_weights is not None:
            if callable(importance_weights):
                w_obj = float(importance_weights(m_name))
            elif isinstance(importance_weights, dict):
                w_obj = float(importance_weights.get(m_name, 1.0))
        for gid in range(next_isl_id, next_isl_id + n_isl):
            isl_weight_map[gid] = w_obj

        master_meta.append(
            {
                "name": m_name,
                "obj": m_obj,
                "tri_loops": tri_loops,
                "all_uv": all_uv,
                "n_tris": len(uv_tri),
            }
        )
        master_uv_chunks.append(uv_tri)
        master_isl_chunks.append(global_isl)
        next_isl_id += n_isl

    unique_uv_islands = next_isl_id
    if not master_uv_chunks:
        draw_groups = cluster_draw_calls(records, max_tris_per_group=max_tris_per_group, group_by_material=group_by_material)
        return {
            "before_objects": len(mesh_objs),
            "after_groups": len(draw_groups),
            "draw_call_groups": draw_groups,
            "total_uv_islands": total_uv_islands,
            "unique_uv_islands": 0,
            "shared_instance_groups": shared_groups,
            "deduplicated_objects": len(dup_to_master),
            "instanced_uv_savings_pct": 0.0,
            "uv_coverage": 0.0,
            "texel_gain_factor": 1.0,
            "target_res": int(target_res),
            "padding_px": pad,
            "pack_scale": 1.0,
        }

    combined_uv = np.concatenate(master_uv_chunks, axis=0)
    combined_isl = np.concatenate(master_isl_chunks, axis=0)

    if importance_weights is not None:
        combined_uv = bake_cage.scale_islands_by_importance(combined_uv, combined_isl, isl_weight_map)

    # 4. Pack unique master islands via rbx_uvpack.pack_best with mip-safe padding.
    packed = rbx_uvpack.pack_best(combined_uv, combined_isl, int(target_res), pad_px=float(pad))
    if packed is not None:
        packed_tri = packed["tri"]
        uv_coverage = float(packed["cover"])
        pack_scale = float(packed["scale"])
    else:
        packed_tri = combined_uv
        uv_coverage = rbx_uvpack.cover(combined_uv)
        pack_scale = 1.0

    # 5. Write packed UVs back to every master object.
    cursor = 0
    for mm in master_meta:
        n_t = mm["n_tris"]
        m_tri_uv = packed_tri[cursor : cursor + n_t]
        cursor += n_t
        out_all = mm["all_uv"].copy()
        out_all[mm["tri_loops"]] = m_tri_uv.reshape(-1, 2)
        me = mm["obj"].data
        uv_layer = me.uv_layers.active
        uv_layer.data.foreach_set("uv", out_all.ravel())
        me.update()

    # 6. Transfer master UVs cleanly onto every duplicate instance (exact master island overlap).
    for dup_name, m_name in dup_to_master.items():
        _copy_master_uvs_to_duplicate(rec_by_name[m_name]["obj"], rec_by_name[dup_name]["obj"])

    # 7. Compute savings & linear texel-density gain estimate from deduplication.
    unique_area_3d = 0.0
    total_area_3d = 0.0
    for r in records:
        me = r["obj"].data
        me.calc_loop_triangles()
        n_t = len(me.loop_triangles)
        if not n_t:
            continue
        tv = np.empty(n_t * 3, dtype=np.int64)
        me.loop_triangles.foreach_get("vertices", tv)
        p3 = r["verts_world_rot"][tv.reshape(-1, 3)]
        a3 = float((0.5 * np.linalg.norm(np.cross(p3[:, 1] - p3[:, 0], p3[:, 2] - p3[:, 0]), axis=1)).sum())
        total_area_3d += a3
        if r["name"] not in dup_to_master:
            unique_area_3d += a3

    texel_gain = math.sqrt(total_area_3d / max(unique_area_3d, 1e-12)) if unique_area_3d > 0 else 1.0
    savings_pct = (
        100.0 * (1.0 - float(unique_uv_islands) / float(total_uv_islands))
        if total_uv_islands > 0
        else 0.0
    )

    # 8. Cluster objects into draw-call groups.
    draw_groups = cluster_draw_calls(
        records,
        max_tris_per_group=max_tris_per_group,
        group_by_material=group_by_material,
    )

    return {
        "before_objects": len(mesh_objs),
        "after_groups": len(draw_groups),
        "draw_call_groups": draw_groups,
        "total_uv_islands": int(total_uv_islands),
        "unique_uv_islands": int(unique_uv_islands),
        "shared_instance_groups": shared_groups,
        "deduplicated_objects": len(dup_to_master),
        "instanced_uv_savings_pct": round(float(savings_pct), 2),
        "uv_coverage": round(float(uv_coverage), 4),
        "texel_gain_factor": round(float(texel_gain), 3),
        "target_res": int(target_res),
        "padding_px": int(pad),
        "pack_scale": round(float(pack_scale), 5),
    }
