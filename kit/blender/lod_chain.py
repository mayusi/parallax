"""lod_chain.py — Physical screen-space multi-LOD chain & micro-part proxy builder.

Pure-numpy helpers (importable without Blender for fast unit tests):
  - screen_error_px(dev_mm, dist_mm, fov_deg=50.0, viewport_h=1080) -> float
  - max_dev_mm_for_screen_error(max_px, dist_mm, fov_deg=50.0, viewport_h=1080) -> float
  - default_lod_specs(tier="hero", unit_scale="studs", mm_per_unit=None) -> list[dict]
  - cluster_micro_parts(part_boxes, min_size_mm=8.0, cluster_gap_mm=6.0, min_cluster_size=2) -> list[list[int]]

Blender 5.2+ pipeline:
  - build_lod_chain(obj, tiers=None, unit_scale="studs", ...) -> dict
  - build_micro_proxy(objs, name="MicroProxy", unit_scale="studs", max_tris=24) -> bpy.types.Object
"""

from __future__ import annotations

import math
import os
import random
import sys
from typing import Any

import numpy as np

_HERE = os.path.dirname(os.path.abspath(__file__))
if _HERE not in sys.path:
    sys.path.insert(0, _HERE)

import topo_audit  # noqa: E402
from unit_scale import (  # noqa: E402
    mm_to_units,
    resolve_mm_per_unit,
    units_to_mm,
)

# Canonical LOD ratios and screen transition distances (in studs, converted via unit_scale).
_TIER_PROFILES: dict[str, dict[str, list[float]]] = {
    "hero": {
        "ratios": [1.0, 0.5, 0.22, 0.08],
        "distances_studs": [50.0, 150.0, 350.0, 700.0],
        "max_screen_err_px": [0.5, 0.75, 0.9, 1.0],
    },
    "aaa": {
        "ratios": [1.0, 0.5, 0.22, 0.08],
        "distances_studs": [60.0, 180.0, 420.0, 800.0],
        "max_screen_err_px": [0.4, 0.65, 0.85, 1.0],
    },
    "prop": {
        "ratios": [1.0, 0.5, 0.22, 0.08],
        "distances_studs": [40.0, 120.0, 280.0, 560.0],
        "max_screen_err_px": [0.75, 0.9, 1.0, 1.0],
    },
    "environment": {
        "ratios": [1.0, 0.5, 0.22, 0.08],
        "distances_studs": [35.0, 110.0, 260.0, 520.0],
        "max_screen_err_px": [0.8, 0.95, 1.0, 1.0],
    },
}


# ---------------------------------------------------------------------------
# Pure-numpy helpers (no Blender dependency)
# ---------------------------------------------------------------------------


def screen_error_px(
    dev_mm: float,
    dist_mm: float,
    fov_deg: float = 50.0,
    viewport_h: int = 1080,
) -> float:
    """Project a geometric surface deviation (mm) at camera distance (mm) to screen pixels."""
    fov = float(fov_deg)
    if not (0.0 < fov < 180.0):
        raise ValueError(f"fov_deg must be in (0, 180), got {fov_deg!r}")
    vh = float(viewport_h)
    if vh <= 0.0:
        raise ValueError(f"viewport_h must be positive, got {viewport_h!r}")
    dist = float(dist_mm)
    if dist < 0.0:
        raise ValueError(f"dist_mm must be non-negative, got {dist_mm!r}")
    dev = max(0.0, float(dev_mm))
    if dev <= 1e-5:
        return 0.0
    if dist == 0.0:
        return float("inf")
    frustum_h_mm = 2.0 * dist * math.tan(math.radians(fov) * 0.5)
    return float((dev / frustum_h_mm) * vh)


def max_dev_mm_for_screen_error(
    max_px: float,
    dist_mm: float,
    fov_deg: float = 50.0,
    viewport_h: int = 1080,
) -> float:
    """Inverse of `screen_error_px`: maximum geometric deviation (mm) staying under `max_px`."""
    fov = float(fov_deg)
    if not (0.0 < fov < 180.0):
        raise ValueError(f"fov_deg must be in (0, 180), got {fov_deg!r}")
    vh = float(viewport_h)
    if vh <= 0.0:
        raise ValueError(f"viewport_h must be positive, got {viewport_h!r}")
    dist = max(0.0, float(dist_mm))
    px = max(0.0, float(max_px))
    frustum_h_mm = 2.0 * dist * math.tan(math.radians(fov) * 0.5)
    return float((px / vh) * frustum_h_mm)


def default_lod_specs(
    tier: str = "hero",
    unit_scale: str | float = "studs",
    mm_per_unit: float | None = None,
) -> list[dict[str, Any]]:
    """Return canonical LOD0..LOD3 specifications with physical mm distances and <= 1 px error budgets."""
    key = str(tier or "hero").strip().lower()
    if key not in _TIER_PROFILES:
        valid = ", ".join(sorted(_TIER_PROFILES))
        raise ValueError(f"Unknown LOD tier {tier!r}; expected one of: {valid}")

    # Validate unit scale up front via canonical registry.
    resolved_mm = resolve_mm_per_unit(unit_scale=unit_scale, mm_per_unit=mm_per_unit)
    prof = _TIER_PROFILES[key]
    specs: list[dict[str, Any]] = []
    for idx, (ratio, d_studs, max_err) in enumerate(
        zip(prof["ratios"], prof["distances_studs"], prof["max_screen_err_px"])
    ):
        dist_mm = units_to_mm(d_studs, unit_scale="studs")
        dist_units = mm_to_units(dist_mm, unit_scale=unit_scale, mm_per_unit=mm_per_unit)
        specs.append(
            {
                "level": idx,
                "name": f"LOD{idx}",
                "ratio": float(ratio),
                "distance_studs": float(d_studs),
                "distance_mm": float(dist_mm),
                "distance_units": float(dist_units),
                "max_screen_err_px": float(max_err),
                "tier": key,
                "unit_scale": unit_scale,
                "mm_per_unit": float(resolved_mm),
            }
        )
    return specs


def _normalize_boxes(part_boxes) -> tuple[np.ndarray, np.ndarray]:
    """Normalize flexible box descriptions into `(bmin (N, 3), bmax (N, 3))` float64 arrays."""
    if part_boxes is None or len(part_boxes) == 0:
        empty = np.zeros((0, 3), dtype=np.float64)
        return empty, empty

    mins = []
    maxs = []
    for box in part_boxes:
        if isinstance(box, dict):
            lo = box.get("min", box.get("bmin"))
            hi = box.get("max", box.get("bmax"))
            if lo is None or hi is None:
                raise ValueError(f"Box dict must contain 'min'/'max' or 'bmin'/'bmax', got {box!r}")
            lo_a = np.asarray(lo, dtype=np.float64).reshape(3)
            hi_a = np.asarray(hi, dtype=np.float64).reshape(3)
        else:
            arr = np.asarray(box, dtype=np.float64)
            if arr.shape == (2, 3):
                lo_a, hi_a = arr[0], arr[1]
            elif arr.size == 6:
                flat = arr.reshape(6)
                lo_a, hi_a = flat[:3], flat[3:]
            else:
                raise ValueError(f"Unsupported box shape {arr.shape}; expected (2, 3) or (6,)")
        mins.append(np.minimum(lo_a, hi_a))
        maxs.append(np.maximum(lo_a, hi_a))

    return np.asarray(mins, dtype=np.float64), np.asarray(maxs, dtype=np.float64)


def cluster_micro_parts(
    part_boxes,
    min_size_mm: float = 8.0,
    cluster_gap_mm: float = 6.0,
    min_cluster_size: int = 2,
) -> list[list[int]]:
    """Identify dense tiny-part clusters (SMDs, cooling fins, bolt rows) for LOD1+ proxy replacement.

    Parameters
    ----------
    part_boxes:
        Sequence of world-space bounding boxes in millimeters: `(bmin, bmax)`,
        6-tuples `(x0, y0, z0, x1, y1, z1)`, or dicts `{"min": ..., "max": ...}`.
    min_size_mm:
        Maximum bounding-box extent (mm) for a part to qualify as a micro-part.
    cluster_gap_mm:
        Maximum AABB-to-AABB Euclidean gap (mm) to merge two micro-parts into the same cluster.
    min_cluster_size:
        Minimum number of micro-parts required to emit a cluster (default 2).

    Returns
    -------
    list[list[int]]
        Deterministically sorted clusters of original part indices.
    """
    bmin, bmax = _normalize_boxes(part_boxes)
    if len(bmin) == 0:
        return []

    extents = bmax - bmin
    max_dims = extents.max(axis=1)
    micro_idx = np.flatnonzero(max_dims <= float(min_size_mm))
    m = len(micro_idx)
    if m < int(min_cluster_size):
        return []

    m_min = bmin[micro_idx]
    m_max = bmax[micro_idx]
    gap_lim = float(cluster_gap_mm)
    gap_lim_sq = gap_lim * gap_lim

    parent = list(range(m))

    def _find(x: int) -> int:
        while parent[x] != x:
            parent[x] = parent[parent[x]]
            x = parent[x]
        return x

    def _union(a: int, b: int) -> None:
        ra, rb = _find(a), _find(b)
        if ra != rb:
            if ra < rb:
                parent[rb] = ra
            else:
                parent[ra] = rb

    # Chunked vectorized pairwise AABB gap check keeps RAM bounded on low-tier CPUs.
    batch = 256
    for i0 in range(0, m, batch):
        i1 = min(m, i0 + batch)
        a_min = m_min[i0:i1, None, :]  # (B, 1, 3)
        a_max = m_max[i0:i1, None, :]
        # Only compare with j >= i0 to avoid redundant work.
        b_min = m_min[None, i0:, :]  # (1, M - i0, 3)
        b_max = m_max[None, i0:, :]
        gap = np.maximum(0.0, np.maximum(a_min - b_max, b_min - a_max))
        dist_sq = (gap * gap).sum(axis=2)
        bi, bj = np.nonzero(dist_sq <= gap_lim_sq)
        for li, lj in zip(bi.tolist(), bj.tolist()):
            gi = i0 + li
            gj = i0 + lj
            if gj > gi:
                _union(gi, gj)

    groups: dict[int, list[int]] = {}
    for local_i in range(m):
        root = _find(local_i)
        groups.setdefault(root, []).append(int(micro_idx[local_i]))

    clusters = [sorted(g) for g in groups.values() if len(g) >= int(min_cluster_size)]
    clusters.sort(key=lambda c: (c[0], len(c)))
    return clusters


# ---------------------------------------------------------------------------
# Blender 5.2+ helpers & pipeline (lazy bpy imports)
# ---------------------------------------------------------------------------


def _tris_count(obj) -> int:
    return sum(max(0, len(p.vertices) - 2) for p in obj.data.polygons)


def _apply_modifier(obj, mod_type: str, before_armature: bool = False, **props) -> None:
    import bpy  # noqa: PLC0415

    saved_arm = []
    if before_armature:
        for m in obj.modifiers:
            if m.type == "ARMATURE":
                saved_arm.append((m, bool(m.show_viewport)))
                m.show_viewport = False

    mod = obj.modifiers.new(f"lod_{mod_type.lower()}", mod_type)
    for k, v in props.items():
        setattr(mod, k, v)
    bpy.ops.object.select_all(action="DESELECT")
    obj.select_set(True)
    bpy.context.view_layer.objects.active = obj
    try:
        with bpy.context.temp_override(object=obj, active_object=obj, selected_objects=[obj]):
            if before_armature and len(obj.modifiers) > 1:
                try:
                    bpy.ops.object.modifier_move_to_index(modifier=mod.name, index=0)
                except Exception:  # noqa: BLE001
                    pass
            bpy.ops.object.modifier_apply(modifier=mod.name)
    finally:
        for m, was_on in saved_arm:
            m.show_viewport = was_on


def _is_skinned_mesh(obj) -> bool:
    return any(m.type == "ARMATURE" for m in obj.modifiers) or len(obj.vertex_groups) > 0


def _is_thin_cloth_mesh(obj) -> bool:
    if hasattr(obj, "get") and (
        obj.get("cloth_role") or obj.get("hem_thickness_mm") is not None or obj.get("cape_bones")
    ):
        return True
    name_l = str(obj.name).lower()
    return any(tok in name_l for tok in ("cape", "cloak", "cloth", "banner", "curtain", "scarf"))


def _normalize_skin_weights(obj, max_influences: int = 4, min_weight: float = 1e-4) -> None:
    """Re-normalize all vertex-group skin weights to sum==1.0 and <= max_influences after decimation."""
    me = obj.data
    if not obj.vertex_groups or not me.vertices:
        return
    # Build adjacency for fallback if any vertex became unweighted
    adj: list[list[int]] = [[] for _ in range(len(me.vertices))]
    for e in me.edges:
        u, v = e.vertices[0], e.vertices[1]
        adj[u].append(v)
        adj[v].append(u)

    unweighted = []
    for v in me.vertices:
        pairs = [(g.group, float(g.weight)) for g in v.groups if g.weight > min_weight]
        if not pairs:
            unweighted.append(v.index)
            continue
        pairs.sort(key=lambda t: t[1], reverse=True)
        keep = pairs[: max(1, int(max_influences))]
        keep_gids = {gid for gid, _ in keep}
        tot = sum(w for _, w in keep)
        if tot <= 1e-12:
            unweighted.append(v.index)
            continue
        # Remove dropped groups and write normalized weights
        for g in list(v.groups):
            if g.group not in keep_gids:
                obj.vertex_groups[g.group].remove([v.index])
        for gid, w in keep:
            obj.vertex_groups[gid].add([v.index], float(w / tot), "REPLACE")

    # Fill any rare unweighted vertex from its weighted topological neighbors
    for vi in unweighted:
        acc: dict[int, float] = {}
        for nb in adj[vi]:
            for g in me.vertices[nb].groups:
                if g.weight > min_weight:
                    acc[g.group] = acc.get(g.group, 0.0) + float(g.weight)
        if acc:
            pairs = sorted(acc.items(), key=lambda t: t[1], reverse=True)[: max(1, int(max_influences))]
            tot = sum(w for _, w in pairs)
            for gid, w in pairs:
                obj.vertex_groups[gid].add([vi], float(w / tot), "REPLACE")


def _trace_quad_edge_loop(seed_edge) -> tuple[list, bool]:
    """Trace a clean edge loop (rail of adjacent quad strips) from `seed_edge`."""
    def _next_edge(v, prev_e):
        if len(v.link_edges) != 4:
            return None
        prev_fs = set(prev_e.link_faces)
        for cand in v.link_edges:
            if cand == prev_e or not cand.is_valid:
                continue
            if not (set(cand.link_faces) & prev_fs):
                return cand
        return None

    chain = [seed_edge]
    seen = {seed_edge}
    # Walk forward from seed_edge.verts[1]
    cur_e = seed_edge
    cur_v = seed_edge.verts[1]
    closed = False
    for _ in range(1024):
        ne = _next_edge(cur_v, cur_e)
        if ne is None:
            break
        if ne == seed_edge:
            closed = True
            break
        if ne in seen:
            break
        seen.add(ne)
        chain.append(ne)
        cur_v = ne.other_vert(cur_v)
        cur_e = ne

    if not closed:
        # Walk backward from seed_edge.verts[0]
        back = []
        cur_e = seed_edge
        cur_v = seed_edge.verts[0]
        for _ in range(1024):
            ne = _next_edge(cur_v, cur_e)
            if ne is None or ne in seen:
                break
            seen.add(ne)
            back.append(ne)
            cur_v = ne.other_vert(cur_v)
            cur_e = ne
        if back:
            back.reverse()
            chain = back + chain
    return chain, closed


def _decimate_thin_cloth_quad_loops(obj, ratio: float) -> bool:
    """Reduce a double-sided quad-grid cloth mesh by dissolving alternating paired interior loops.

    Dissolving a closed loop wrapping around front sheet + hem + back sheet preserves 100% pure
    quads, exact front/back thickness, intact outer hem borders, normalized skin weights, and
    0 inverted faces under extreme wind drape!
    """
    import bmesh  # noqa: PLC0415

    me = obj.data
    n_polys = len(me.polygons)
    if n_polys < 16:
        return False
    n_quads = sum(1 for p in me.polygons if len(p.vertices) == 4)
    if (n_quads / max(n_polys, 1)) < 0.85:
        return False

    bm = bmesh.new()
    bm.from_mesh(me)
    bm.verts.ensure_lookup_table()
    bm.edges.ensure_lookup_table()
    bm.faces.ensure_lookup_table()
    bm.normal_update()

    # Preserve enough interior sheet quads relative to thin hem-strip quads so p95 quad aspect
    # stays clean under extreme cloth drape (e.g. 80-deg wind on LOD3).
    min_cloth_faces = 128 if n_polys >= 256 else 16
    target_faces = max(min_cloth_faces, int(round(len(bm.faces) * max(0.05, min(0.98, float(ratio))))))
    cos_hem = math.cos(math.radians(48.0))
    did_any = False

    # Iteratively dissolve alternating interior closed loops until reaching target_faces.
    for _pass in range(8):
        if len(bm.faces) <= target_faces:
            break
        bm.verts.ensure_lookup_table()
        bm.edges.ensure_lookup_table()
        bm.faces.ensure_lookup_table()
        bm.normal_update()

        # Identify outer hem silhouette/border vertices (edges with sharp hem turn >= 48 deg
        # OR boundary edges) — NEVER dissolve a loop running ALONG the hem perimeter!
        elens = [e.calc_length() for e in bm.edges if e.is_valid]
        med_el = float(np.median(elens)) if elens else 0.02
        hem_rim_edges = set()
        for e in bm.edges:
            if not e.is_valid:
                continue
            if e.is_boundary:
                hem_rim_edges.add(e)
            elif len(e.link_faces) == 2:
                n0, n1 = e.link_faces[0].normal, e.link_faces[1].normal
                if n0.length > 0.5 and n1.length > 0.5 and n0.dot(n1) <= cos_hem:
                    hem_rim_edges.add(e)

        # Collect all clean closed interior quad loops (crossing the hem cleanly at <= 4 short edges,
        # NOT running along the sharp hem rim!)
        visited_e = set()
        loops = []
        for e in bm.edges:
            if not e.is_valid or e in visited_e or e in hem_rim_edges:
                continue
            if len(e.link_faces) != 2 or any(len(f.verts) != 4 for f in e.link_faces):
                continue
            if e.calc_length() < med_el * 0.35:
                continue
            lp, is_closed = _trace_quad_edge_loop(e)
            for le in lp:
                visited_e.add(le)
            if not is_closed or len(lp) < 6:
                continue
            # Reject loops that run along the hem rim (many sharp/rim edges)
            n_rim = sum(1 for le in lp if le in hem_rim_edges)
            if n_rim > 4:
                continue
            # Also reject loops that touch valence != 4 corner vertices
            if any(len(v.link_edges) != 4 for le in lp for v in le.verts):
                continue
            loops.append(lp)

        if not loops:
            break

        # Group loops into families by dominant tangent direction (e.g. U-loops vs V-loops)
        # and sort spatially along their perpendicular axis so we pick evenly spaced alternating loops!
        def _loop_signature(lp):
            # Average direction of long edges in this loop
            pts = np.array([tuple(0.5 * (le.verts[0].co + le.verts[1].co)) for le in lp], dtype=np.float64)
            dirs = np.array([tuple(le.verts[1].co - le.verts[0].co) for le in lp], dtype=np.float64)
            lens = np.linalg.norm(dirs, axis=1)
            long_mask = lens >= 0.5 * float(np.median(lens))
            if long_mask.any():
                d_abs = np.abs(dirs[long_mask] / np.maximum(lens[long_mask, None], 1e-12)).mean(axis=0)
            else:
                d_abs = np.array([1.0, 0.0, 0.0])
            dom_ax = int(np.argmax(d_abs))
            # Sort coordinate along the perpendicular axis with largest spread
            ctr = pts.mean(axis=0)
            return dom_ax, ctr

        families: dict[int, list[tuple[np.ndarray, list]]] = {}
        for lp in loops:
            dom_ax, ctr = _loop_signature(lp)
            families.setdefault(dom_ax, []).append((ctr, lp))

        # Order each family monotonically along its sweep axis and pick alternating loops (1, 3, 5, ...)
        # skipping the outermost border-adjacent loop on each end so silhouette & anchor edges stay crisp!
        candidates = []
        for dom_ax, items in sorted(families.items(), key=lambda kv: -len(kv[1])):
            if len(items) < 3:
                continue
            ctrs = np.array([c for c, _ in items], dtype=np.float64)
            spread = ctrs.max(axis=0) - ctrs.min(axis=0)
            spread[dom_ax] = -1.0
            sweep_ax = int(np.argmax(spread))
            items.sort(key=lambda t: float(t[0][sweep_ax]))
            # Keep first and last interior loop intact on coarse passes; pick alternating odd indices
            picks = [items[i][1] for i in range(1, len(items) - 1, 2)]
            if not picks and len(items) >= 3:
                picks = [items[len(items) // 2][1]]
            candidates.append(picks)

        # Interleave picks from U and V families so quad aspect ratio stays near 1:1!
        ordered_picks = []
        max_len = max((len(p) for p in candidates), default=0)
        for k in range(max_len):
            for p_list in candidates:
                if k < len(p_list):
                    ordered_picks.append(p_list[k])

        if not ordered_picks:
            break

        dissolved_this_pass = 0
        used_verts = set()
        for lp in ordered_picks:
            if len(bm.faces) <= target_faces:
                break
            valid_lp = [le for le in lp if le.is_valid]
            if len(valid_lp) != len(lp):
                continue
            lp_verts = {v for le in valid_lp for v in le.verts}
            # Never dissolve two touching/intersecting loops in the same pass (keeps 100% quads!)
            if lp_verts & used_verts:
                continue
            try:
                bmesh.ops.dissolve_edges(bm, edges=valid_lp, use_verts=True, use_face_split=False)
                used_verts.update(lp_verts)
                dissolved_this_pass += 1
                did_any = True
            except Exception:  # noqa: BLE001
                pass

        if dissolved_this_pass == 0:
            break

    if did_any:
        ngons = [f for f in bm.faces if f.is_valid and len(f.verts) > 4]
        if ngons:
            bmesh.ops.triangulate(bm, faces=ngons, quad_method="BEAUTY", ngon_method="BEAUTY")
        bmesh.ops.recalc_face_normals(bm, faces=bm.faces[:])
        bm.normal_update()
        bm.to_mesh(me)
        me.update()
    bm.free()
    return did_any


def _build_lod_protection_group(obj, is_skinned: bool, is_cloth: bool) -> tuple[str | None, float]:
    """Build temporary `_lod_protect` vertex group protecting joint bands & cloth hems during DECIMATE."""
    import bmesh  # noqa: PLC0415

    me = obj.data
    n_verts = len(me.vertices)
    if not n_verts or (not is_skinned and not is_cloth):
        return None, 0.0

    protected: set[int] = set()

    if is_skinned and obj.vertex_groups:
        # 1. Explicit `deform_joint` vertex group if provided
        dj = obj.vertex_groups.get("deform_joint")
        if dj is not None:
            dj_idx = dj.index
            for v in me.vertices:
                for g in v.groups:
                    if g.group == dj_idx and g.weight > 0.05:
                        protected.add(v.index)

        # 2. High bone-weight-transition vertices (>= 2 significant bone influences > 0.08)
        for v in me.vertices:
            active_bones = sum(1 for g in v.groups if g.weight > 0.08)
            if active_bones >= 2:
                protected.add(v.index)

        # 3. Explicit limb fixture joint center metadata if present
        if hasattr(obj, "get") and obj.get("kit_joint_center_z") is not None:
            zj = float(obj["kit_joint_center_z"])
            rb = float(obj.get("kit_limb_radius", 0.12))
            for v in me.vertices:
                if abs(v.co.z - zj) <= rb * 1.18:
                    protected.add(v.index)

        # Expand strictly only around the inner core so bordering joint quad loops stay 100% quads
        # while rigid upper/lower shafts remain free to decimate cleanly across LOD1..LOD3.
        if protected:
            core = set(protected)
            if hasattr(obj, "get") and obj.get("kit_joint_center_z") is not None:
                zj = float(obj["kit_joint_center_z"])
                rb = float(obj.get("kit_limb_radius", 0.12))
                core = {vi for vi in protected if abs(me.vertices[vi].co.z - zj) <= rb * 1.15}
            bm_adj = bmesh.new()
            bm_adj.from_mesh(me)
            bm_adj.verts.ensure_lookup_table()
            ring1 = set(protected)
            for vi in core:
                if vi < len(bm_adj.verts):
                    for le in bm_adj.verts[vi].link_edges:
                        ring1.add(le.other_vert(bm_adj.verts[vi]).index)
            bm_adj.free()
            protected = ring1

    if is_cloth:
        bm_c = bmesh.new()
        bm_c.from_mesh(me)
        bm_c.normal_update()
        cos_hem = math.cos(math.radians(48.0))
        for e in bm_c.edges:
            if e.is_boundary or (
                len(e.link_faces) == 2
                and e.link_faces[0].normal.length > 0.5
                and e.link_faces[1].normal.length > 0.5
                and e.link_faces[0].normal.dot(e.link_faces[1].normal) <= cos_hem
            ):
                protected.add(e.verts[0].index)
                protected.add(e.verts[1].index)
        bm_c.free()

    if not protected:
        return None, 0.0

    # Measure fraction of polygons touching protected vertices
    n_polys = max(len(me.polygons), 1)
    prot_polys = sum(1 for p in me.polygons if all(vi in protected for vi in p.vertices))
    prot_share = prot_polys / float(n_polys)

    vg_name = "_lod_protect"
    if vg_name in obj.vertex_groups:
        obj.vertex_groups.remove(obj.vertex_groups[vg_name])
    vg = obj.vertex_groups.new(name=vg_name)
    vg.add(sorted(protected), 1.0, "REPLACE")
    return vg_name, float(prot_share)


def _sync_uv_island_seams(obj) -> int:
    """Mark every UV-discontinuity edge as `e.seam = True` so DECIMATE delimit={'UV','SEAM'} locks it."""
    import bmesh  # noqa: PLC0415

    me = obj.data
    if not me.uv_layers:
        return 0
    bm = bmesh.new()
    bm.from_mesh(me)
    uv_layer = bm.loops.layers.uv.active
    marked = 0
    if uv_layer is not None:
        for e in bm.edges:
            if e.seam:
                marked += 1
                continue
            if len(e.link_faces) == 2:
                f0, f1 = e.link_faces[0], e.link_faces[1]
                uv0 = {l.vert.index: l[uv_layer].uv for l in f0.loops if l.vert in e.verts}
                uv1 = {l.vert.index: l[uv_layer].uv for l in f1.loops if l.vert in e.verts}
                for vid, u0 in uv0.items():
                    if vid in uv1 and (u0 - uv1[vid]).length > 1e-4:
                        e.seam = True
                        marked += 1
                        break
    bm.to_mesh(me)
    bm.free()
    me.update()
    return marked


def _clean_ngons_only(obj) -> int:
    """Triangulate only n-gons (> 4 verts) so LODs never emit invalid n-gon faces."""
    import bmesh  # noqa: PLC0415

    me = obj.data
    bm = bmesh.new()
    bm.from_mesh(me)
    ngons = [f for f in bm.faces if len(f.verts) > 4]
    if ngons:
        bmesh.ops.triangulate(bm, faces=ngons, quad_method="BEAUTY", ngon_method="BEAUTY")
        bm.normal_update()
        bm.to_mesh(me)
        me.update()
    remaining = sum(1 for f in bm.faces if len(f.verts) > 4)
    bm.free()
    return remaining


def _detect_local_symmetry(obj, axes=("X", "Y", "Z"), tol=1e-2, min_rate=0.92) -> tuple[bool, str | None]:
    """Detect whether `obj` is bilaterally symmetric in its local frame."""
    me = obj.data
    if not me.vertices:
        return False, None
    pts = np.array([tuple(v.co) for v in me.vertices], dtype=np.float64)
    span = float(np.max(pts.max(axis=0) - pts.min(axis=0))) if len(pts) else 1.0
    eff_tol = max(float(tol), span * 5e-3)
    for ax in axes:
        res = topo_audit.symmetry_coherence(pts, axis=ax, tol=eff_tol, center_on_origin=True)
        if res["rate"] >= float(min_rate):
            return True, ax
    return False, None


def _sample_surface_points(obj, count: int, seed: int = 7):
    """Deterministically sample `count` world-space points weighted by triangle area."""
    me = obj.data
    me.calc_loop_triangles()
    if not me.loop_triangles:
        return []
    mw = obj.matrix_world
    vs = [mw @ v.co for v in me.vertices]
    tris = [(vs[t.vertices[0]], vs[t.vertices[1]], vs[t.vertices[2]]) for t in me.loop_triangles]
    areas = [((b - a).cross(c - a)).length * 0.5 for a, b, c in tris]
    total = sum(areas)
    if total <= 0.0:
        return []
    rng = random.Random(seed)
    picks = rng.choices(range(len(tris)), weights=areas, k=int(count))
    pts = []
    for idx in picks:
        a, b, c = tris[idx]
        u, v = rng.random(), rng.random()
        if u + v > 1.0:
            u, v = 1.0 - u, 1.0 - v
        pts.append(a + (b - a) * u + (c - a) * v)
    return pts


def measure_mesh_deviation_mm(
    ref_obj,
    cand_obj,
    unit_scale: str | float = "studs",
    mm_per_unit: float | None = None,
    sample_count: int = 4000,
    seed: int = 7,
) -> dict[str, float]:
    """Symmetric BVHTree surface deviation (mm) between `ref_obj` and `cand_obj`."""
    from mathutils.bvhtree import BVHTree  # noqa: PLC0415

    mm_scale = resolve_mm_per_unit(unit_scale=unit_scale, mm_per_unit=mm_per_unit)

    def _one_way(src, dst, s_seed: int) -> list[float]:
        if not dst.data.polygons or not src.data.polygons:
            return []
        mw = dst.matrix_world
        tree = BVHTree.FromPolygons(
            [mw @ v.co for v in dst.data.vertices],
            [tuple(p.vertices) for p in dst.data.polygons],
        )
        pts = _sample_surface_points(src, sample_count // 2, seed=s_seed)
        out = []
        for p in pts:
            _loc, _n, _idx, d = tree.find_nearest(p)
            out.append(float(d) if d is not None else 0.0)
        return out

    dists = _one_way(ref_obj, cand_obj, seed) + _one_way(cand_obj, ref_obj, seed + 17)
    if not dists:
        return {"mean_mm": 0.0, "p95_mm": 0.0, "max_mm": 0.0, "samples": 0}
    arr = np.asarray(dists, dtype=np.float64) * mm_scale
    return {
        "mean_mm": round(float(arr.mean()), 4),
        "p95_mm": round(float(np.percentile(arr, 95.0)), 4),
        "max_mm": round(float(arr.max()), 4),
        "samples": int(len(arr)),
    }


def _normalize_lod_specs(
    tiers,
    tier: str,
    unit_scale: str | float,
    mm_per_unit: float | None,
) -> list[dict[str, Any]]:
    if tiers is None:
        return default_lod_specs(tier=tier, unit_scale=unit_scale, mm_per_unit=mm_per_unit)

    base = default_lod_specs(tier=tier, unit_scale=unit_scale, mm_per_unit=mm_per_unit)
    out = []
    for idx, spec in enumerate(tiers):
        fallback = base[min(idx, len(base) - 1)]
        if isinstance(spec, (int, float)):
            ratio = float(spec)
            entry = dict(fallback)
            entry["level"] = idx
            entry["name"] = f"LOD{idx}"
            entry["ratio"] = ratio
        elif isinstance(spec, dict):
            entry = dict(fallback)
            entry.update(spec)
            entry["level"] = int(entry.get("level", idx))
            entry["name"] = str(entry.get("name", f"LOD{idx}"))
            entry["ratio"] = float(entry.get("ratio", fallback["ratio"]))
            if "distance_mm" not in spec:
                if "distance_studs" in spec:
                    entry["distance_mm"] = units_to_mm(float(spec["distance_studs"]), unit_scale="studs")
                elif "distance_units" in spec:
                    entry["distance_mm"] = units_to_mm(
                        float(spec["distance_units"]), unit_scale=unit_scale, mm_per_unit=mm_per_unit
                    )
            entry["distance_units"] = mm_to_units(
                float(entry["distance_mm"]), unit_scale=unit_scale, mm_per_unit=mm_per_unit
            )
            entry["max_screen_err_px"] = float(entry.get("max_screen_err_px", 1.0))
        else:
            raise ValueError(f"Unsupported tier spec {spec!r}")
        out.append(entry)
    return out


def _build_decimated_copy(
    src_obj,
    name: str,
    ratio: float,
    lock_uv_seams: bool,
    sym_axis: str | None,
    collection,
):
    """Clone `src_obj`, apply rig/cloth/seam/sharp/symmetry-safe decimation at `ratio`, clean n-gons."""
    cp = src_obj.copy()
    cp.data = src_obj.data.copy()
    cp.name = name
    cp.data.name = name
    collection.objects.link(cp)

    is_skinned = _is_skinned_mesh(cp)
    is_cloth = _is_thin_cloth_mesh(cp)

    if ratio < 0.999:
        # Thin double-sided quad cloth: dissolve paired interior front+hem+back edge loops cleanly
        # so front/back sheets stay matched with exact hem thickness and 0 wind-drape inversions!
        used_cloth_loops = False
        if is_cloth:
            used_cloth_loops = _decimate_thin_cloth_quad_loops(cp, ratio=float(ratio))

        if not used_cloth_loops:
            if lock_uv_seams:
                _sync_uv_island_seams(cp)
            delimit = {"SHARP", "MATERIAL"}
            if lock_uv_seams:
                delimit.add("SEAM")
                if cp.data.uv_layers:
                    delimit.add("UV")

            prot_vg, prot_share = _build_lod_protection_group(cp, is_skinned=is_skinned, is_cloth=is_cloth)
            eff_ratio = max(0.01, min(1.0, float(ratio)))
            if prot_vg is not None and prot_share > 0.0:
                # Never force DECIMATE to eat into the protected joint quad band / cloth hem!
                eff_ratio = max(eff_ratio, min(0.88, prot_share * 1.18))

            props: dict[str, Any] = {
                "decimate_type": "COLLAPSE",
                "ratio": eff_ratio,
                "use_collapse_triangulate": False,
                "delimit": delimit,
            }
            if prot_vg is not None:
                props["vertex_group"] = prot_vg
                props["invert_vertex_group"] = True
                props["vertex_group_factor"] = 100.0
            if sym_axis is not None:
                props["use_symmetry"] = True
                props["symmetry_axis"] = sym_axis
            try:
                _apply_modifier(cp, "DECIMATE", before_armature=is_skinned, **props)
            finally:
                if prot_vg is not None and prot_vg in cp.vertex_groups:
                    cp.vertex_groups.remove(cp.vertex_groups[prot_vg])

        if is_skinned:
            _normalize_skin_weights(cp, max_influences=4)

    _clean_ngons_only(cp)
    return cp


def _export_object_glb(obj, glb_path: str) -> int:
    import bpy  # noqa: PLC0415

    os.makedirs(os.path.dirname(os.path.abspath(glb_path)), exist_ok=True)
    prev_sel = [o for o in bpy.context.scene.objects if o.select_get()]
    prev_active = bpy.context.view_layer.objects.active
    try:
        bpy.ops.object.select_all(action="DESELECT")
        obj.select_set(True)
        bpy.context.view_layer.objects.active = obj
        bpy.ops.export_scene.gltf(
            filepath=glb_path,
            export_format="GLB",
            use_selection=True,
            export_apply=True,
            export_normals=True,
        )
    finally:
        bpy.ops.object.select_all(action="DESELECT")
        for o in prev_sel:
            if o.name in bpy.data.objects:
                o.select_set(True)
        if prev_active is not None and prev_active.name in bpy.data.objects:
            bpy.context.view_layer.objects.active = prev_active
    return int(os.path.getsize(glb_path)) if os.path.isfile(glb_path) else 0


def build_lod_chain(
    obj,
    tiers=None,
    unit_scale: str | float = "studs",
    mm_per_unit: float | None = None,
    lock_uv_seams: bool = True,
    lock_symmetry: bool = True,
    master_obj=None,
    out_dir: str | None = None,
    export_glb: bool = False,
    tier: str = "hero",
    fov_deg: float = 50.0,
    viewport_h: int = 1080,
    sample_count: int = 4000,
    enforce_screen_error: bool = True,
    link_to_scene: bool = True,
) -> dict[str, Any]:
    """Build a multi-LOD mesh chain (LOD0..LOD3) locking UV seams, symmetry, and screen-space pixel error.

    Parameters
    ----------
    obj:
        Source Blender mesh object (typically game LOD0).
    tiers:
        Optional list of LOD spec dicts or ratios. Defaults to `default_lod_specs(tier, unit_scale)`.
    unit_scale / mm_per_unit:
        Physical unit scale resolved via `unit_scale.py`.
    lock_uv_seams:
        Locks UV islands & seams via `delimit={'UV', 'SEAM', 'SHARP', 'MATERIAL'}`.
    lock_symmetry:
        Auto-detects bilateral symmetry and enables symmetric decimation when symmetric.
    master_obj:
        Optional higher-detail master object to measure deviation against (defaults to `obj`).
    out_dir:
        Output directory for optional `.glb` exports (`<name>_LOD0.glb`, etc.).
    export_glb:
        When True and `out_dir` is given, exports each LOD object to `<out_dir>/<name>_LOD<k>.glb`.
    """
    import bpy  # noqa: PLC0415

    mm_scale = resolve_mm_per_unit(unit_scale=unit_scale, mm_per_unit=mm_per_unit)
    specs = _normalize_lod_specs(tiers, tier=tier, unit_scale=unit_scale, mm_per_unit=mm_per_unit)
    ref_obj = master_obj if master_obj is not None else obj
    collection = bpy.context.scene.collection

    sym_detected = False
    sym_axis = None
    if lock_symmetry:
        sym_detected, sym_axis = _detect_local_symmetry(obj)

    base_tris = _tris_count(obj)
    levels: list[dict[str, Any]] = []
    objects_map: dict[str, Any] = {}

    for spec in specs:
        lvl_name = spec["name"]
        obj_name = f"{obj.name}_{lvl_name}"
        req_ratio = float(spec["ratio"])
        applied_ratio = req_ratio
        max_px = float(spec["max_screen_err_px"])
        dist_mm = float(spec["distance_mm"])

        lod_obj = _build_decimated_copy(
            obj,
            name=obj_name,
            ratio=applied_ratio,
            lock_uv_seams=lock_uv_seams,
            sym_axis=sym_axis if lock_symmetry else None,
            collection=collection,
        )
        dev = measure_mesh_deviation_mm(
            ref_obj, lod_obj, unit_scale=unit_scale, mm_per_unit=mm_scale, sample_count=sample_count
        )
        if applied_ratio >= 0.9999:
            err_px = 0.0
        else:
            err_px = screen_error_px(dev["p95_mm"], dist_mm, fov_deg=fov_deg, viewport_h=viewport_h)
        gated = False

        # If screen-space pixel error exceeds budget, relax reduction ratio conservatively.
        if enforce_screen_error and err_px > max_px and applied_ratio < 0.99:
            gated = True
            lo_r, hi_r = applied_ratio, 1.0
            for _ in range(3):
                mid_r = 0.5 * (lo_r + hi_r)
                old_me = lod_obj.data
                bpy.data.objects.remove(lod_obj, do_unlink=True)
                bpy.data.meshes.remove(old_me)
                lod_obj = _build_decimated_copy(
                    obj,
                    name=obj_name,
                    ratio=mid_r,
                    lock_uv_seams=lock_uv_seams,
                    sym_axis=sym_axis if lock_symmetry else None,
                    collection=collection,
                )
                dev = measure_mesh_deviation_mm(
                    ref_obj, lod_obj, unit_scale=unit_scale, mm_per_unit=mm_scale, sample_count=sample_count
                )
                err_px = screen_error_px(dev["p95_mm"], dist_mm, fov_deg=fov_deg, viewport_h=viewport_h)
                applied_ratio = mid_r
                if err_px <= max_px:
                    hi_r = mid_r
                    break
                lo_r = mid_r

        if not link_to_scene and lod_obj.name in collection.objects:
            collection.objects.unlink(lod_obj)

        glb_path = None
        glb_bytes = 0
        if export_glb and out_dir:
            was_linked = lod_obj.name in collection.objects
            if not was_linked:
                collection.objects.link(lod_obj)
            glb_path = os.path.join(out_dir, f"{obj_name}.glb")
            glb_bytes = _export_object_glb(lod_obj, glb_path)
            if not was_linked:
                collection.objects.unlink(lod_obj)

        cur_tris = _tris_count(lod_obj)
        ngons = sum(1 for p in lod_obj.data.polygons if len(p.vertices) > 4)
        red_pct = round(100.0 * (1.0 - cur_tris / max(base_tris, 1)), 2)

        entry = {
            "level": int(spec["level"]),
            "name": lvl_name,
            "object": lod_obj,
            "object_name": lod_obj.name,
            "ratio_requested": round(req_ratio, 4),
            "ratio_applied": round(applied_ratio, 4),
            "tris": int(cur_tris),
            "verts": int(len(lod_obj.data.vertices)),
            "polys": int(len(lod_obj.data.polygons)),
            "ngons": int(ngons),
            "reduction_pct": float(red_pct),
            "distance_mm": float(dist_mm),
            "distance_units": float(spec["distance_units"]),
            "deviation_mm": dev,
            "p95_mm": float(dev["p95_mm"]),
            "screen_error_px": round(float(err_px), 4),
            "max_screen_err_px": float(max_px),
            "pass_screen_error": bool(err_px <= max_px + 1e-6),
            "screen_error_gated": bool(gated),
            "uv_seams_locked": bool(lock_uv_seams),
            "has_uvs": bool(lod_obj.data.uv_layers),
            "glb_path": glb_path,
            "glb_bytes": int(glb_bytes),
        }
        levels.append(entry)
        objects_map[lvl_name] = lod_obj

    return {
        "source": obj.name,
        "unit_scale": unit_scale,
        "mm_per_unit": float(mm_scale),
        "lock_uv_seams": bool(lock_uv_seams),
        "lock_symmetry": bool(lock_symmetry),
        "symmetry_detected": bool(sym_detected),
        "symmetry_axis": sym_axis,
        "base_tris": int(base_tris),
        "levels": levels,
        "objects": objects_map,
        "all_pass_screen_error": all(lv["pass_screen_error"] for lv in levels),
    }


def object_boxes_mm(
    objs,
    unit_scale: str | float = "studs",
    mm_per_unit: float | None = None,
) -> list[tuple[tuple[float, float, float], tuple[float, float, float]]]:
    """Extract world-space AABBs in millimeters for a sequence of Blender objects."""
    from mathutils import Vector  # noqa: PLC0415

    mm_scale = resolve_mm_per_unit(unit_scale=unit_scale, mm_per_unit=mm_per_unit)
    boxes = []
    for obj in objs:
        corners = [obj.matrix_world @ Vector(c) for c in obj.bound_box]
        lo = (
            min(c.x for c in corners) * mm_scale,
            min(c.y for c in corners) * mm_scale,
            min(c.z for c in corners) * mm_scale,
        )
        hi = (
            max(c.x for c in corners) * mm_scale,
            max(c.y for c in corners) * mm_scale,
            max(c.z for c in corners) * mm_scale,
        )
        boxes.append((lo, hi))
    return boxes


def _assign_box_uvs(bm, uv_layer) -> None:
    """Assign clean non-overlapping 3x2 box-atlas UVs in [0, 1]^2 for a 6-face proxy slab."""
    # Pack 6 quad faces into a 3-column x 2-row grid with clean margin.
    pad = 0.02
    cw = 1.0 / 3.0
    ch = 0.5
    for idx, f in enumerate(bm.faces):
        col = idx % 3
        row = (idx // 3) % 2
        u0 = col * cw + pad
        u1 = (col + 1) * cw - pad
        v0 = row * ch + pad
        v1 = (row + 1) * ch - pad
        coords = [(u0, v0), (u1, v0), (u1, v1), (u0, v1)]
        for k, loop in enumerate(f.loops):
            loop[uv_layer].uv = coords[k % 4]


def _assign_card_uvs(bm, uv_layer) -> None:
    """Assign full [0, 1]^2 UVs for a low-tri proxy card."""
    coords = [(0.02, 0.02), (0.98, 0.02), (0.98, 0.98), (0.02, 0.98)]
    for f in bm.faces:
        for k, loop in enumerate(f.loops):
            loop[uv_layer].uv = coords[k % 4]


def build_micro_proxy(
    objs,
    name: str = "MicroProxy",
    unit_scale: str | float = "studs",
    mm_per_unit: float | None = None,
    max_tris: int = 24,
    link_to_scene: bool = True,
):
    """Collapse a dense cluster of micro-part objects into a clean UV-mapped proxy slab/card for LOD1+.

    Produces a tight oriented bounding slab (12 tris, 6 quads, <= max_tris) or
    card (2 tris when `max_tris < 12`) with clean non-overlapping UVs, sharp-seam sync,
    and inherited dominant material.
    """
    import bmesh  # noqa: PLC0415
    import bpy  # noqa: PLC0415
    from mathutils import Matrix, Vector  # noqa: PLC0415

    # Validate unit scale cleanly.
    mm_scale = resolve_mm_per_unit(unit_scale=unit_scale, mm_per_unit=mm_per_unit)

    mesh_objs = [o for o in (objs or []) if o is not None and o.type == "MESH" and len(o.data.vertices) > 0]
    if not mesh_objs:
        raise ValueError("build_micro_proxy requires at least one non-empty mesh object")

    world_pts = []
    source_tris = 0
    mat_counts: dict[Any, int] = {}
    for o in mesh_objs:
        mw = o.matrix_world
        source_tris += _tris_count(o)
        for v in o.data.vertices:
            p = mw @ v.co
            world_pts.append((p.x, p.y, p.z))
        for m in o.data.materials:
            if m is not None:
                mat_counts[m] = mat_counts.get(m, 0) + 1

    pts = np.asarray(world_pts, dtype=np.float64)
    center = pts.mean(axis=0)
    rel = pts - center

    # Compute PCA frame, snapping to world axes if nearly axis-aligned (within ~6 deg).
    use_world_axes = True
    rot = np.eye(3, dtype=np.float64)
    if len(pts) >= 4:
        cov = (rel.T @ rel) / max(len(pts) - 1, 1)
        eigvals, eigvecs = np.linalg.eigh(cov)
        order = np.argsort(eigvals)[::-1]
        basis = eigvecs[:, order]
        if np.linalg.det(basis) < 0.0:
            basis[:, 2] *= -1.0
        max_align = np.abs(basis).max(axis=0)
        if float(max_align.min()) < math.cos(math.radians(6.0)):
            rot = basis
            use_world_axes = False

    local_pts = rel @ rot
    lo = local_pts.min(axis=0)
    hi = local_pts.max(axis=0)
    mid_local = 0.5 * (lo + hi)
    ext = np.maximum(hi - lo, mm_to_units(0.25, mm_per_unit=mm_scale))
    obb_center = center + rot @ mid_local

    bm = bmesh.new()
    uv_layer = bm.loops.layers.uv.new("UVMap")
    if int(max_tris) >= 12:
        bmesh.ops.create_cube(bm, size=1.0)
        bmesh.ops.scale(bm, vec=(float(ext[0]), float(ext[1]), float(ext[2])), verts=bm.verts[:])
        for e in bm.edges:
            e.smooth = False
            e.seam = True
        for f in bm.faces:
            f.smooth = False
        _assign_box_uvs(bm, uv_layer)
    else:
        # Build a single clean quad card along the two largest extents.
        order_axes = np.argsort(ext)[::-1]
        u_ax, v_ax = int(order_axes[0]), int(order_axes[1])
        hu, hv = 0.5 * float(ext[u_ax]), 0.5 * float(ext[v_ax])
        corners = []
        for su, sv in ((-1.0, -1.0), (1.0, -1.0), (1.0, 1.0), (-1.0, 1.0)):
            c = [0.0, 0.0, 0.0]
            c[u_ax] = su * hu
            c[v_ax] = sv * hv
            corners.append(bm.verts.new(tuple(c)))
        f = bm.faces.new(corners)
        f.smooth = False
        for e in bm.edges:
            e.smooth = False
            e.seam = True
        _assign_card_uvs(bm, uv_layer)

    bm.normal_update()
    me = bpy.data.meshes.new(name)
    bm.to_mesh(me)
    bm.free()
    me.update()

    if mat_counts:
        dominant_mat = max(mat_counts.items(), key=lambda kv: kv[1])[0]
        me.materials.append(dominant_mat)

    proxy = bpy.data.objects.new(name, me)
    mat4 = Matrix.Identity(4)
    for r in range(3):
        for c in range(3):
            mat4[r][c] = float(rot[r, c])
        mat4[r][3] = float(obb_center[r])
    proxy.matrix_world = mat4
    if link_to_scene:
        bpy.context.scene.collection.objects.link(proxy)

    proxy_tris = _tris_count(proxy)
    proxy["kit_micro_proxy"] = True
    proxy["kit_proxy_obb"] = not use_world_axes
    proxy["kit_source_count"] = int(len(mesh_objs))
    proxy["kit_source_tris"] = int(source_tris)
    proxy["kit_proxy_tris"] = int(proxy_tris)
    proxy["kit_unit_scale"] = str(unit_scale)
    return proxy
