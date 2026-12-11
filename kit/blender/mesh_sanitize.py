"""mesh_sanitize.py — Pre-retopology mesh sanitizer for raw AI triangle soups & noisy scans.

Prepares adversarial raw meshes (Tripo/TRELLIS triangle soups, marching-cubes outputs,
noisy 300k-tri photogrammetry scans) for fast, deterministic, low-RAM QuadriFlow retopology
on Tier 0-1 local CPU hardware (Blender 5.2.2 LTS):

  1. Welds coincident vertices and dissolves zero-area / needle degenerate faces.
  2. Strips tiny disconnected floating noise shells (< strip_floating_ratio of total faces).
  3. Resolves non-manifold edges (len(link_faces) > 2) by pruning interior fins & stitched
     slivers while preserving the main outer shell, then recalculates outward normals.
  4. Closes small scan holes cleanly (and optionally closes all holes + builds a clean
     watertight manifold voxel proxy when input exceeds max_proxy_tris so QuadriFlow stays
     fast and under < 1.2 GB RAM on 300k-tri scans).
"""

from __future__ import annotations

import math
from collections import deque
from typing import Any


def _apply_modifier(obj, mod_type: str, **props) -> None:
    import bpy  # noqa: PLC0415

    mod = obj.modifiers.new(f"san_{mod_type.lower()}", mod_type)
    for k, v in props.items():
        setattr(mod, k, v)
    bpy.ops.object.select_all(action="DESELECT")
    obj.select_set(True)
    bpy.context.view_layer.objects.active = obj
    with bpy.context.temp_override(object=obj, active_object=obj, selected_objects=[obj]):
        bpy.ops.object.modifier_apply(modifier=mod.name)


def _delete_loose_geom(bm) -> tuple[int, int]:
    """Delete wire edges (0 faces) and loose vertices (0 faces)."""
    import bmesh  # noqa: PLC0415

    wire_e = [e for e in bm.edges if e.is_valid and not e.link_faces]
    if wire_e:
        bmesh.ops.delete(bm, geom=wire_e, context="EDGES")
    loose_v = [v for v in bm.verts if v.is_valid and not v.link_faces]
    if loose_v:
        bmesh.ops.delete(bm, geom=loose_v, context="VERTS")
    return len(wire_e), len(loose_v)


def _face_components(bm) -> list[list]:
    """Return face connected components sorted descending by face count."""
    bm.faces.ensure_lookup_table()
    visited = set()
    comps: list[list] = []
    for seed in bm.faces:
        if not seed.is_valid or seed in visited:
            continue
        comp = []
        q = deque([seed])
        visited.add(seed)
        while q:
            f = q.popleft()
            comp.append(f)
            for e in f.edges:
                for nf in e.link_faces:
                    if nf.is_valid and nf not in visited:
                        visited.add(nf)
                        q.append(nf)
        comps.append(comp)
    comps.sort(key=len, reverse=True)
    return comps


def _strip_floating_shells_bm(bm, strip_floating_ratio: float = 0.01) -> tuple[int, int]:
    """Remove tiny disconnected noise shells (< strip_floating_ratio of total faces)."""
    import bmesh  # noqa: PLC0415

    if strip_floating_ratio <= 0.0:
        return 0, 0
    comps = _face_components(bm)
    if len(comps) <= 1:
        return 0, 0

    total_faces = sum(len(c) for c in comps)
    min_keep = max(4, int(math.ceil(float(strip_floating_ratio) * total_faces)))
    del_faces = []
    shells_removed = 0
    for comp in comps[1:]:
        if len(comp) < min_keep:
            del_faces.extend(comp)
            shells_removed += 1
    if del_faces:
        bmesh.ops.delete(bm, geom=del_faces, context="FACES")
        _delete_loose_geom(bm)
    return shells_removed, len(del_faces)


def _face_is_degenerate_or_needle(f, min_area: float = 1e-10, max_aspect: float = 200.0) -> bool:
    """True if a BMesh face has zero/near-zero area or is an extreme stitched needle sliver."""
    area = f.calc_area()
    if area <= min_area:
        return True
    elens = [e.calc_length() for e in f.edges]
    if not elens:
        return True
    longest = max(elens)
    if longest <= 1e-12:
        return True
    # Altitude = 2*area/longest for triangle; aspect = longest^2 / (2*area)
    aspect = (longest * longest) / max(2.0 * area, 1e-24)
    return aspect > max_aspect and (2.0 * area / longest) < 5e-4


def _repair_non_manifold_edges_bm(bm, max_passes: int = 8) -> int:
    """Resolve edges with len(link_faces) > 2 by pruning interior fins & stitched slivers."""
    import bmesh  # noqa: PLC0415

    total_removed = 0
    for _ in range(int(max_passes)):
        bm.edges.ensure_lookup_table()
        bm.faces.ensure_lookup_table()
        bm.normal_update()
        nm_edges = [e for e in bm.edges if e.is_valid and len(e.link_faces) > 2]
        if not nm_edges:
            break

        to_del = set()
        for e in nm_edges:
            fs = [f for f in e.link_faces if f.is_valid and f not in to_del]
            if len(fs) <= 2:
                continue

            # Score each incident face: prefer non-boundary, non-needle, well-shaped shell faces.
            def _shell_score(f):
                n_bnd = sum(1 for fe in f.edges if fe.is_valid and len(fe.link_faces) == 1)
                is_degen = 1 if _face_is_degenerate_or_needle(f) else 0
                area = f.calc_area()
                return (-n_bnd, -is_degen, area)

            ranked = sorted(fs, key=_shell_score, reverse=True)
            # If the top 3+ faces all have 0 boundary edges & are non-degenerate (internal bulkhead),
            # choose the pair with the smoothest dihedral continuation as the outer shell.
            zero_bnd = [f for f in ranked if sum(1 for fe in f.edges if len(fe.link_faces) == 1) == 0 and not _face_is_degenerate_or_needle(f)]
            if len(zero_bnd) >= 3:
                best_pair = (zero_bnd[0], zero_bnd[1])
                best_dot = -2.0
                for i in range(len(zero_bnd)):
                    for j in range(i + 1, len(zero_bnd)):
                        fa, fb = zero_bnd[i], zero_bnd[j]
                        if fa.normal.length > 0.5 and fb.normal.length > 0.5:
                            d = abs(fa.normal.dot(fb.normal))
                            if d > best_dot:
                                best_dot = d
                                best_pair = (fa, fb)
                keep_set = set(best_pair)
            else:
                keep_set = {ranked[0], ranked[1]}

            for f in fs:
                if f not in keep_set:
                    to_del.add(f)

        if not to_del:
            break
        bmesh.ops.delete(bm, geom=list(to_del), context="FACES")
        total_removed += len(to_del)
        _delete_loose_geom(bm)

    # Also prune isolated non-manifold pinch faces (vertices with >1 disconnected face fan)
    # where one fan is a tiny 1-2 face fin.
    bm.verts.ensure_lookup_table()
    bm.faces.ensure_lookup_table()
    extra_del = set()
    for v in bm.verts:
        if not v.is_valid or len(v.link_faces) < 2:
            continue
        # Partition incident faces around v into edge-connected fans
        v_faces = [f for f in v.link_faces if f.is_valid and f not in extra_del]
        if len(v_faces) < 2:
            continue
        v_fset = set(v_faces)
        seen = set()
        fans = []
        for sf in v_faces:
            if sf in seen:
                continue
            fan = []
            q = deque([sf])
            seen.add(sf)
            while q:
                cf = q.popleft()
                fan.append(cf)
                for fe in cf.edges:
                    if v in fe.verts:
                        for nf in fe.link_faces:
                            if nf in v_fset and nf not in seen:
                                seen.add(nf)
                                q.append(nf)
            fans.append(fan)
        if len(fans) > 1:
            fans.sort(key=len, reverse=True)
            for small_fan in fans[1:]:
                if len(small_fan) <= 2 and all(any(fe.is_boundary for fe in sf.edges) for sf in small_fan):
                    extra_del.update(small_fan)
    if extra_del:
        bmesh.ops.delete(bm, geom=list(extra_del), context="FACES")
        total_removed += len(extra_del)
        _delete_loose_geom(bm)

    return total_removed


def _extract_boundary_edge_loops(bm) -> list[list]:
    """Walk open boundary edges into connected boundary loops/chains."""
    bnd_edges = [e for e in bm.edges if e.is_valid and e.is_boundary]
    if not bnd_edges:
        return []
    v_to_e: dict = {}
    for e in bnd_edges:
        v_to_e.setdefault(e.verts[0], []).append(e)
        v_to_e.setdefault(e.verts[1], []).append(e)

    visited = set()
    loops: list[list] = []
    for seed in bnd_edges:
        if seed in visited:
            continue
        comp = []
        q = deque([seed])
        visited.add(seed)
        while q:
            ce = q.popleft()
            comp.append(ce)
            for v in ce.verts:
                for ne in v_to_e.get(v, ()):
                    if ne not in visited:
                        visited.add(ne)
                        q.append(ne)
        loops.append(comp)
    return loops


def _fill_boundary_holes_bm(bm, max_sides: int = 64) -> int:
    """Close open boundary loops with <= max_sides edges using clean triangulated fills."""
    import bmesh  # noqa: PLC0415

    if max_sides <= 0:
        return 0
    loops = _extract_boundary_edge_loops(bm)
    if not loops:
        return 0

    filled = 0
    for loop_edges in loops:
        valid_e = [e for e in loop_edges if e.is_valid and e.is_boundary]
        if len(valid_e) < 3 or len(valid_e) > int(max_sides):
            continue
        before_f = len(bm.faces)
        try:
            res = bmesh.ops.triangle_fill(bm, edges=valid_e, use_beauty=True)
            new_fs = [f for f in res.get("geom", []) if isinstance(f, bmesh.types.BMFace) and f.is_valid]
            if not new_fs and len(bm.faces) == before_f:
                res2 = bmesh.ops.holes_fill(bm, edges=valid_e, sides=int(max_sides))
                new_fs = [f for f in res2.get("faces", []) if f.is_valid]
                ngons = [f for f in new_fs if len(f.verts) > 4]
                if ngons:
                    bmesh.ops.triangulate(bm, faces=ngons, quad_method="BEAUTY", ngon_method="BEAUTY")
            if len(bm.faces) > before_f:
                filled += 1
        except Exception:  # noqa: BLE001
            pass

    if filled > 0:
        bmesh.ops.recalc_face_normals(bm, faces=bm.faces[:])
        bm.normal_update()
    return filled


def build_clean_voxel_manifold(
    obj,
    target_tris: int = 24000,
    fill_all_holes: bool = True,
) -> dict[str, Any]:
    """Rebuild `obj` in-place as a clean, watertight, 0-non-manifold voxel-remeshed solid.

    Caps any open scan holes first so Voxel Remesh never hollows out open shells, then calibrates
    `voxel_size` from surface area to hit ~`target_tris` cleanly with minimal CPU time and RAM.
    """
    import bmesh  # noqa: PLC0415

    bm = bmesh.new()
    bm.from_mesh(obj.data)
    bm.normal_update()
    holes_capped = 0
    if fill_all_holes:
        holes_capped = _fill_boundary_holes_bm(bm, max_sides=100000)

    area = sum(f.calc_area() for f in bm.faces if f.is_valid)
    bm.to_mesh(obj.data)
    bm.free()
    obj.data.update()

    diag = max(float(obj.dimensions.length), 1e-4)
    tgt = max(2000, int(target_tris))
    if area > 1e-8:
        # Voxel remesh produces ~1.15 * area / h^2 quads (~2.3 * area / h^2 tris)
        voxel_size = math.sqrt(2.3 * area / float(tgt))
    else:
        voxel_size = diag / 48.0
    voxel_size = max(diag / 220.0, min(diag / 16.0, voxel_size))

    _apply_modifier(obj, "REMESH", mode="VOXEL", voxel_size=float(voxel_size), adaptivity=0.0)

    # Strip any tiny detached voxel dust shells & verify manifoldness
    bm2 = bmesh.new()
    bm2.from_mesh(obj.data)
    _strip_floating_shells_bm(bm2, strip_floating_ratio=0.02)
    _delete_loose_geom(bm2)
    if len(bm2.faces):
        bmesh.ops.recalc_face_normals(bm2, faces=bm2.faces[:])
    bm2.normal_update()
    tris_after = sum(max(0, len(f.verts) - 2) for f in bm2.faces)
    nm_after = sum(1 for e in bm2.edges if len(e.link_faces) > 2)
    bm2.to_mesh(obj.data)
    bm2.free()
    obj.data.update()

    return {
        "voxel_size": round(float(voxel_size), 6),
        "holes_capped": int(holes_capped),
        "tris_after": int(tris_after),
        "non_manifold_edges": int(nm_after),
    }


def sanitize_mesh_for_retopo(
    obj,
    strip_floating_ratio: float = 0.01,
    repair_non_manifold: bool = True,
    weld_tol: float = 1e-5,
    fill_small_holes_max_sides: int = 64,
    max_proxy_tris: int = 40000,
) -> dict[str, Any]:
    """Sanitize a raw mesh object in-place before QuadriFlow retopology.

    Parameters
    ----------
    obj:
        Blender mesh object to clean in-place.
    strip_floating_ratio:
        Remove disconnected shells with fewer than `strip_floating_ratio * total_faces` faces.
    repair_non_manifold:
        Prune non-manifold interior fins & stitched slivers (`len(e.link_faces) > 2`).
    weld_tol:
        Coincident vertex merge tolerance in object units.
    fill_small_holes_max_sides:
        Close open boundary loops with <= this many edges.
    max_proxy_tris:
        If the sanitized mesh still exceeds `max_proxy_tris`, convert this working mesh into a
        clean watertight manifold voxel proxy (~`min(max_proxy_tris, 28000)` tris) so QuadriFlow
        runs fast & under < 1.2 GB RAM (caller shrinkwraps result back to original high-res scan).
    """
    import bmesh  # noqa: PLC0415

    bm = bmesh.new()
    bm.from_mesh(obj.data)
    bm.verts.ensure_lookup_table()
    bm.edges.ensure_lookup_table()
    bm.faces.ensure_lookup_table()
    bm.normal_update()

    tris_before = sum(max(0, len(f.verts) - 2) for f in bm.faces)
    nm_before = sum(1 for e in bm.edges if len(e.link_faces) > 2)
    bnd_before = sum(1 for e in bm.edges if e.is_boundary)

    # 1. Weld coincident vertices
    diag = max(float(obj.dimensions.length), 1e-4)
    eff_weld = max(float(weld_tol), diag * 1e-7) if float(weld_tol) > 0.0 else 0.0
    if eff_weld > 0.0 and len(bm.verts):
        bmesh.ops.remove_doubles(bm, verts=bm.verts[:], dist=eff_weld)

    # 2. Dissolve degenerate edges & delete zero-area faces
    faces_pre_degen = len(bm.faces)
    if len(bm.edges):
        bmesh.ops.dissolve_degenerate(bm, dist=max(eff_weld, 1e-6), edges=bm.edges[:])
    zero_fs = [f for f in bm.faces if f.is_valid and f.calc_area() <= 1e-10]
    if zero_fs:
        bmesh.ops.delete(bm, geom=zero_fs, context="FACES")
    _delete_loose_geom(bm)
    degen_removed = max(0, faces_pre_degen - len(bm.faces))

    # 3. Strip tiny disconnected floating AI noise shells
    shells_removed, shell_faces_removed = _strip_floating_shells_bm(
        bm, strip_floating_ratio=float(strip_floating_ratio)
    )

    # 4. Repair non-manifold edges (len(link_faces) > 2) & re-strip any newly detached fins
    nm_faces_removed = 0
    if repair_non_manifold:
        nm_faces_removed = _repair_non_manifold_edges_bm(bm, max_passes=8)
        extra_shells, extra_sf = _strip_floating_shells_bm(
            bm, strip_floating_ratio=float(strip_floating_ratio)
        )
        shells_removed += extra_shells
        shell_faces_removed += extra_sf

    # Remove any remaining stitched zero-altitude needle faces on boundaries
    bm.normal_update()
    needle_bnd = [
        f
        for f in bm.faces
        if f.is_valid
        and _face_is_degenerate_or_needle(f)
        and any(e.is_boundary for e in f.edges)
    ]
    if needle_bnd:
        bmesh.ops.delete(bm, geom=needle_bnd, context="FACES")
        degen_removed += len(needle_bnd)
        _delete_loose_geom(bm)

    # 5. Recalc consistent outward normals & close small scan holes
    if len(bm.faces):
        bmesh.ops.recalc_face_normals(bm, faces=bm.faces[:])
    bm.normal_update()
    holes_filled = _fill_boundary_holes_bm(bm, max_sides=int(fill_small_holes_max_sides))

    if len(bm.faces):
        bmesh.ops.recalc_face_normals(bm, faces=bm.faces[:])
    bm.normal_update()

    tris_mid = sum(max(0, len(f.verts) - 2) for f in bm.faces)
    nm_mid = sum(1 for e in bm.edges if len(e.link_faces) > 2)
    bnd_mid = sum(1 for e in bm.edges if e.is_boundary)

    bm.to_mesh(obj.data)
    bm.free()
    obj.data.update()

    # 6. Build clean watertight manifold proxy when mesh exceeds max_proxy_tris
    #    (or if severe non-manifold edges still persisted after local fin pruning).
    proxy_applied = False
    proxy_method = None
    proxy_info = None
    needs_proxy = (
        (max_proxy_tris is not None and int(max_proxy_tris) > 0 and tris_mid > int(max_proxy_tris))
        or (repair_non_manifold and nm_mid > 0)
    )
    if needs_proxy and tris_mid > 0:
        target_proxy = min(int(max_proxy_tris) if max_proxy_tris else 28000, 28000)
        if tris_mid < target_proxy:
            target_proxy = max(4000, tris_mid)
        proxy_info = build_clean_voxel_manifold(obj, target_tris=target_proxy, fill_all_holes=True)
        proxy_applied = True
        proxy_method = "voxel_remesh"
        holes_filled += int(proxy_info.get("holes_capped", 0))

    # Final structural check
    bm_end = bmesh.new()
    bm_end.from_mesh(obj.data)
    tris_after = sum(max(0, len(f.verts) - 2) for f in bm_end.faces)
    nm_after = sum(1 for e in bm_end.edges if len(e.link_faces) > 2)
    bnd_after = sum(1 for e in bm_end.edges if e.is_boundary)
    comps_after = len(_face_components(bm_end))
    bm_end.free()

    return {
        "tris_before": int(tris_before),
        "tris_after": int(tris_after),
        "floating_shells_removed": int(shells_removed),
        "floating_shell_faces_removed": int(shell_faces_removed),
        "degenerate_faces_removed": int(degen_removed),
        "non_manifold_faces_removed": int(nm_faces_removed),
        "non_manifold_edges_before": int(nm_before),
        "non_manifold_edges_after": int(nm_after),
        "boundary_edges_before": int(bnd_before),
        "boundary_edges_after": int(bnd_after),
        "holes_filled": int(holes_filled),
        "connected_components_after": int(comps_after),
        "proxy_applied": bool(proxy_applied),
        "proxy_method": proxy_method,
        "proxy_info": proxy_info,
        "is_manifold": bool(nm_after == 0),
    }
