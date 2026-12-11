"""topo_deform.py — Deformation-ready topology, joint-loop insertion, skinning audit & bend testing.

Pure-numpy helpers (importable without Blender for fast unit tests):
  - audit_skin_weights(vertex_weights, max_influences=4, tol=1e-3, polys=None, edges=None) -> dict

Blender 5.2+ rigging & deformation pipeline:
  - insert_joint_loops(obj, joint_centers, axis="Z", band_radius=None, rings=3) -> dict
  - build_deformable_limb_fixture(name="DeformLimb", radius=0.12, length=1.2, rings_per_joint=3) -> (obj, armature)
  - audit_deformation_zones(obj, joint_centers, band_radius) -> dict
  - audit_object_skin_weights(obj, max_influences=4, tol=1e-3) -> dict
  - test_bend_deformation(obj, armature_obj, bone_name, angle_deg=120.0) -> dict
"""

from __future__ import annotations

import math
import os
import sys
from collections import deque
from typing import Any

import numpy as np

_HERE = os.path.dirname(os.path.abspath(__file__))
if _HERE not in sys.path:
    sys.path.insert(0, _HERE)


# ---------------------------------------------------------------------------
# Pure-numpy skin-weight audit (no Blender dependency)
# ---------------------------------------------------------------------------


def _normalize_weight_matrix(vertex_weights) -> tuple[np.ndarray, list[Any]]:
    """Convert flexible vertex-weight representations into a dense `(V, B)` float64 matrix.

    Accepts:
      - 2D numpy array / nested sequence of shape `(V, B)`
      - Sequence of dicts `{bone_id: weight, ...}` per vertex
      - Sequence of lists of `(bone_id, weight)` pairs per vertex
    """
    if isinstance(vertex_weights, np.ndarray):
        arr = np.asarray(vertex_weights, dtype=np.float64)
        if arr.ndim == 1:
            arr = arr.reshape(-1, 1)
        if arr.ndim != 2:
            raise ValueError(f"Expected 2D weight array, got shape {arr.shape}")
        return arr, list(range(arr.shape[1]))

    rows = list(vertex_weights)
    if not rows:
        return np.zeros((0, 0), dtype=np.float64), []

    first = rows[0]
    # Dense 2D list of numbers
    if isinstance(first, (list, tuple)) and (not first or isinstance(first[0], (int, float, np.number))):
        arr = np.asarray(rows, dtype=np.float64)
        if arr.ndim != 2:
            raise ValueError(f"Expected 2D weight matrix, got shape {arr.shape}")
        return arr, list(range(arr.shape[1]))

    # Sparse per-vertex dicts or (bone_key, weight) pair lists
    bone_map: dict[Any, int] = {}
    parsed: list[list[tuple[int, float]]] = []
    for row in rows:
        items = row.items() if isinstance(row, dict) else list(row)
        p_row: list[tuple[int, float]] = []
        for bone_key, w in items:
            if bone_key not in bone_map:
                bone_map[bone_key] = len(bone_map)
            p_row.append((bone_map[bone_key], float(w)))
        parsed.append(p_row)

    mat = np.zeros((len(rows), len(bone_map)), dtype=np.float64)
    for vi, p_row in enumerate(parsed):
        for bi, w in p_row:
            mat[vi, bi] += w
    bone_names = [k for k, _ in sorted(bone_map.items(), key=lambda kv: kv[1])]
    return mat, bone_names


def _build_adjacency(n_verts: int, polys=None, edges=None) -> list[set[int]]:
    adj: list[set[int]] = [set() for _ in range(n_verts)]
    if polys is not None:
        for poly in polys:
            m = len(poly)
            for k in range(m):
                u = int(poly[k])
                v = int(poly[(k + 1) % m])
                if 0 <= u < n_verts and 0 <= v < n_verts and u != v:
                    adj[u].add(v)
                    adj[v].add(u)
    if edges is not None:
        for u, v in edges:
            ui, vi = int(u), int(v)
            if 0 <= ui < n_verts and 0 <= vi < n_verts and ui != vi:
                adj[ui].add(vi)
                adj[vi].add(ui)
    return adj


def audit_skin_weights(
    vertex_weights,
    max_influences: int = 4,
    tol: float = 1e-3,
    polys=None,
    edges=None,
    min_weight: float = 1e-4,
) -> dict[str, Any]:
    """Audit vertex skinning weights for GPU influence limits, normalization, zero-weight verts, and detached leaks.

    Parameters
    ----------
    vertex_weights:
        `(V, B)` ndarray, list of `{bone: weight}` dicts, or list of `[(bone, weight), ...]`.
    max_influences:
        Maximum allowed non-zero bone influences per vertex (standard real-time GPU limit: 4).
    tol:
        Tolerance for weight normalization (`abs(sum(w) - 1.0) <= tol`) and zero-weight detection.
    polys / edges:
        Optional mesh connectivity used to detect detached weight leaks (vertices weighted to a bone
        that are topologically disconnected from that bone's primary weighted region).
    min_weight:
        Threshold below which positive non-zero weights are flagged as dust/stray leaks.
    """
    mat, bone_names = _normalize_weight_matrix(vertex_weights)
    nv, nb = mat.shape
    tol_f = float(tol)
    min_w = float(min_weight)
    max_inf = int(max_influences)

    if nv == 0:
        return {
            "vert_count": 0,
            "bone_count": int(nb),
            "max_influences_limit": max_inf,
            "max_influences_found": 0,
            "over_influence_verts": [],
            "unnormalized_verts": [],
            "zero_weight_verts": [],
            "negative_weight_verts": [],
            "dust_weight_verts": [],
            "detached_leak_verts": [],
            "detached_leaks_by_bone": {},
            "pass": True,
            "issues": [],
        }

    # Negative weights
    neg_mask = (mat < -1e-9).any(axis=1)
    negative_verts = np.flatnonzero(neg_mask).tolist()

    # Active influences (> min_w) and tiny dust weights (0 < w <= min_w)
    active_mask = mat > min_w
    dust_mask = (mat > 1e-12) & (mat <= min_w)
    dust_verts = np.flatnonzero(dust_mask.any(axis=1)).tolist()

    inf_counts = active_mask.sum(axis=1)
    max_inf_found = int(inf_counts.max()) if nv else 0
    over_inf_verts = np.flatnonzero(inf_counts > max_inf).tolist()

    # Normalization & zero-weight checks
    sums = mat.sum(axis=1)
    zero_mask = sums <= tol_f
    zero_verts = np.flatnonzero(zero_mask).tolist()
    unnorm_mask = (~zero_mask) & (np.abs(sums - 1.0) > tol_f)
    unnorm_verts = np.flatnonzero(unnorm_mask).tolist()

    # Detached weight leak detection via mesh connectivity (when polys or edges are supplied)
    detached_set: set[int] = set()
    leaks_by_bone: dict[str, list[int]] = {}
    if polys is not None or edges is not None:
        adj = _build_adjacency(nv, polys=polys, edges=edges)
        for bi in range(nb):
            weighted = set(np.flatnonzero(mat[:, bi] > tol_f).tolist())
            if len(weighted) <= 1:
                continue
            visited: set[int] = set()
            components: list[list[int]] = []
            for start in weighted:
                if start in visited:
                    continue
                comp = []
                q = deque([start])
                visited.add(start)
                while q:
                    cur = q.popleft()
                    comp.append(cur)
                    for nxt in adj[cur]:
                        if nxt in weighted and nxt not in visited:
                            visited.add(nxt)
                            q.append(nxt)
                components.append(sorted(comp))
            if len(components) > 1:
                # Primary component has the highest total bone weight; secondary islands are leaks.
                components.sort(key=lambda c: (-float(mat[c, bi].sum()), -len(c), c[0]))
                leaks = sorted(v for comp in components[1:] for v in comp)
                if leaks:
                    detached_set.update(leaks)
                    leaks_by_bone[str(bone_names[bi])] = leaks

    detached_verts = sorted(detached_set)

    issues: list[str] = []
    if over_inf_verts:
        issues.append(
            f"{len(over_inf_verts)} vert(s) exceed max_influences={max_inf} (max found {max_inf_found})"
        )
    if unnorm_verts:
        issues.append(f"{len(unnorm_verts)} vert(s) have unnormalized weight sums (tol={tol_f})")
    if zero_verts:
        issues.append(f"{len(zero_verts)} vert(s) have zero skin weight")
    if negative_verts:
        issues.append(f"{len(negative_verts)} vert(s) have negative skin weight")
    if detached_verts:
        issues.append(
            f"{len(detached_verts)} vert(s) have detached bone weight leaks across {len(leaks_by_bone)} bone(s)"
        )

    return {
        "vert_count": int(nv),
        "bone_count": int(nb),
        "max_influences_limit": max_inf,
        "max_influences_found": max_inf_found,
        "over_influence_verts": over_inf_verts,
        "unnormalized_verts": unnorm_verts,
        "zero_weight_verts": zero_verts,
        "negative_weight_verts": negative_verts,
        "dust_weight_verts": dust_verts,
        "detached_leak_verts": detached_verts,
        "detached_leaks_by_bone": leaks_by_bone,
        "pass": len(issues) == 0,
        "issues": issues,
    }


# ---------------------------------------------------------------------------
# Blender 5.2+ joint-loop insertion, fixture builder, audit & bend test
# ---------------------------------------------------------------------------


def _axis_index(axis: str) -> int:
    ax = str(axis).strip().upper()
    if ax not in ("X", "Y", "Z"):
        raise ValueError(f"axis must be X, Y, or Z, got {axis!r}")
    return {"X": 0, "Y": 1, "Z": 2}[ax]


def _normalize_joint_centers(joint_centers, axis: str = "Z") -> list[tuple[float, float, float]]:
    ax = _axis_index(axis)
    out = []
    for jc in joint_centers:
        if isinstance(jc, (int, float, np.number)):
            pt = [0.0, 0.0, 0.0]
            pt[ax] = float(jc)
            out.append(tuple(pt))
        else:
            arr = np.asarray(jc, dtype=np.float64).reshape(3)
            out.append((float(arr[0]), float(arr[1]), float(arr[2])))
    return out


def _estimate_local_radius(bm, jc: tuple[float, float, float], ax: int) -> float:
    other = [i for i in range(3) if i != ax]
    near_r = []
    all_r = []
    for v in bm.verts:
        dx = v.co[other[0]] - jc[other[0]]
        dy = v.co[other[1]] - jc[other[1]]
        r = math.hypot(dx, dy)
        all_r.append(r)
        if abs(v.co[ax] - jc[ax]) <= max(r * 2.5, 0.25):
            near_r.append(r)
    vals = near_r if near_r else all_r
    if not vals:
        return 0.1
    return max(float(np.median(vals)), 1e-3)


def insert_joint_loops(
    obj,
    joint_centers,
    axis: str = "Z",
    band_radius: float | None = None,
    rings: int = 3,
    bend_axis_sign: tuple[int, float] | None = None,
    fan_ratio: float = 0.16,
) -> dict[str, Any]:
    """Insert concentric quad joint rings (collapse/fan/expand) around joint centers.

    Preserves pure quad flow with 0 triangles, 0 n-gons, and 0 valence >= 5 poles
    inside every deformation band, while linearly interpolating vertex group weights
    and UV coordinates via BMesh custom data layers.
    """
    import bmesh  # noqa: PLC0415
    from mathutils import Vector  # noqa: PLC0415

    ax = _axis_index(axis)
    other = [i for i in range(3) if i != ax]
    centers = _normalize_joint_centers(joint_centers, axis=axis)
    n_rings = max(1, int(rings))
    if not centers:
        return {"joints_processed": 0, "rings_inserted": 0, "band_radius": 0.0, "quad_count": 0}

    me = obj.data
    bm = bmesh.new()
    bm.from_mesh(me)
    bm.verts.ensure_lookup_table()
    bm.edges.ensure_lookup_table()
    bm.faces.ensure_lookup_table()

    # Work in object local space so joint_centers can be given in world space cleanly.
    inv_mw = obj.matrix_world.inverted()
    local_centers = [tuple(inv_mw @ Vector(c)) for c in centers]

    eff_radius = (
        float(band_radius)
        if band_radius is not None
        else max(_estimate_local_radius(bm, lc, ax) * 1.15 for lc in local_centers)
    )
    plane_no = Vector((1.0 if ax == 0 else 0.0, 1.0 if ax == 1 else 0.0, 1.0 if ax == 2 else 0.0))

    # Choose radial fan axis perpendicular to limb axis for subtle collapse/expand elbow/knee flow.
    fan_ax = bend_axis_sign[0] if bend_axis_sign is not None else other[1]
    fan_dir = float(bend_axis_sign[1]) if bend_axis_sign is not None else 1.0

    rings_inserted = 0
    ring_positions: list[list[float]] = []

    for lc in local_centers:
        c_ax = lc[ax]
        local_r = _estimate_local_radius(bm, lc, ax)
        radial_scope = max(local_r * 3.5, eff_radius * 2.5)

        if n_rings == 1:
            offsets = [0.0]
        else:
            half_span = 0.52 * min(eff_radius, local_r * 1.15)
            offsets = [float(x) for x in np.linspace(-half_span, half_span, n_rings)]

        snap_tol = max((offsets[-1] - offsets[0]) / max(n_rings * 3.0, 1.0), 1e-4) if n_rings > 1 else 0.05 * eff_radius
        joint_cuts: list[float] = []

        # Collect existing axial ring coordinates near the joint to avoid sliver cuts.
        for off in offsets:
            target_z = c_ax + off
            joint_cuts.append(target_z)

            # Check if an existing clean circumferential ring already lies near target_z.
            near_verts = [
                v
                for v in bm.verts
                if v.is_valid
                and abs(v.co[ax] - target_z) <= snap_tol
                and math.hypot(v.co[other[0]] - lc[other[0]], v.co[other[1]] - lc[other[1]]) <= radial_scope
            ]
            if len(near_verts) >= 6:
                # Gently align existing ring to exact target_z instead of making a sliver cut.
                for v in near_verts:
                    v.co[ax] = target_z
                continue

            # Gather faces/edges spanning across target_z within radial_scope.
            cut_faces = set()
            cut_edges = set()
            cut_verts = set()
            for e in bm.edges:
                if not e.is_valid:
                    continue
                v0, v1 = e.verts
                z0, z1 = v0.co[ax] - target_z, v1.co[ax] - target_z
                if (z0 < -1e-6 and z1 > 1e-6) or (z1 < -1e-6 and z0 > 1e-6):
                    mx = 0.5 * (v0.co[other[0]] + v1.co[other[0]]) - lc[other[0]]
                    my = 0.5 * (v0.co[other[1]] + v1.co[other[1]]) - lc[other[1]]
                    if math.hypot(mx, my) <= radial_scope:
                        cut_edges.add(e)
                        cut_verts.add(v0)
                        cut_verts.add(v1)
                        for f in e.link_faces:
                            cut_faces.add(f)
                            for fv in f.verts:
                                cut_verts.add(fv)
                            for fe in f.edges:
                                cut_edges.add(fe)

            if not cut_edges:
                continue

            plane_co = Vector(
                (
                    target_z if ax == 0 else lc[0],
                    target_z if ax == 1 else lc[1],
                    target_z if ax == 2 else lc[2],
                )
            )
            geom = list(cut_verts) + list(cut_edges) + list(cut_faces)
            res = bmesh.ops.bisect_plane(
                bm,
                geom=geom,
                dist=1e-5,
                plane_co=plane_co,
                plane_no=plane_no,
                clear_inner=False,
                clear_outer=False,
            )
            cut_new_verts = [g for g in res.get("geom_cut", []) if isinstance(g, bmesh.types.BMVert) and g.is_valid]
            if cut_new_verts:
                rings_inserted += 1

        # Apply subtle collapse/fan/expand spacing to outer rings (keeps 100% quads & valence 4).
        if n_rings >= 3 and fan_ratio > 0.0 and local_r > 1e-5:
            half_span = abs(offsets[-1])
            for off in (offsets[0], offsets[-1]):
                target_z = c_ax + off
                sign_off = 1.0 if off > 0 else -1.0
                for v in bm.verts:
                    if not v.is_valid:
                        continue
                    if abs(v.co[ax] - target_z) <= snap_tol * 0.5:
                        r_dist = math.hypot(v.co[other[0]] - lc[other[0]], v.co[other[1]] - lc[other[1]])
                        if r_dist <= radial_scope:
                            # Side toward bend_dir compresses slightly; opposite side expands slightly.
                            side = (v.co[fan_ax] - lc[fan_ax]) / max(local_r, 1e-5)
                            delta = -sign_off * fan_dir * side * float(fan_ratio) * half_span
                            v.co[ax] += delta

        ring_positions.append(joint_cuts)

    # Ensure any accidental triangles inside the joint bands are rejoined to quads.
    band_tris = [
        f
        for f in bm.faces
        if f.is_valid
        and len(f.verts) == 3
        and any(abs(f.calc_center_median()[ax] - lc[ax]) <= eff_radius * 1.2 for lc in local_centers)
    ]
    if band_tris:
        bmesh.ops.join_triangles(
            bm,
            faces=band_tris,
            cmp_seam=False,
            cmp_sharp=False,
            cmp_uvs=False,
            cmp_materials=True,
            angle_face_threshold=math.radians(45.0),
            angle_shape_threshold=math.radians(60.0),
        )

    bm.normal_update()
    cos_sharp = math.cos(math.radians(30.0))
    for e in bm.edges:
        if not e.is_valid:
            continue
        if len(e.link_faces) == 2:
            n0, n1 = e.link_faces[0].normal, e.link_faces[1].normal
            if (not e.smooth) or (n0.length > 0.5 and n1.length > 0.5 and n0.dot(n1) <= cos_sharp):
                e.seam = True
        else:
            e.seam = True

    quad_count = sum(1 for f in bm.faces if f.is_valid and len(f.verts) == 4)
    tri_count = sum(1 for f in bm.faces if f.is_valid and len(f.verts) == 3)
    ngon_count = sum(1 for f in bm.faces if f.is_valid and len(f.verts) > 4)
    bm.to_mesh(me)
    bm.free()
    me.update()

    return {
        "joints_processed": len(local_centers),
        "rings_requested": n_rings,
        "rings_inserted": int(rings_inserted),
        "band_radius": round(float(eff_radius), 5),
        "ring_positions": ring_positions,
        "quad_count": int(quad_count),
        "tri_count": int(tri_count),
        "ngon_count": int(ngon_count),
    }


def _cap_loop_with_quads(bm, ring_verts, z_cap: float, dome_sign: float, radius: float) -> None:
    """Cap a `4*m`-vertex circular ring with a watertight Coons-patch quad grid (0 tris, max valence 4)."""
    n = len(ring_verts)
    if n < 4 or n % 4 != 0:
        raise ValueError(f"Quad grid cap requires vertex count divisible by 4, got {n}")
    m = n // 4

    # Map perimeter slots of an (m+1) x (m+1) grid counter-clockwise to ring_verts.
    grid: list[list[Any]] = [[None for _ in range(m + 1)] for _ in range(m + 1)]
    idx = 0
    for i in range(m):
        grid[i][0] = ring_verts[idx]
        idx += 1
    for j in range(m):
        grid[m][j] = ring_verts[idx]
        idx += 1
    for i in range(m, 0, -1):
        grid[i][m] = ring_verts[idx]
        idx += 1
    for j in range(m, 0, -1):
        grid[0][j] = ring_verts[idx]
        idx += 1

    # Coons-patch interpolation for smooth, distortion-free interior quad vertices.
    c00 = grid[0][0].co
    c10 = grid[m][0].co
    c01 = grid[0][m].co
    c11 = grid[m][m].co
    for i in range(1, m):
        s = i / m
        for j in range(1, m):
            t = j / m
            p = (
                (1.0 - t) * grid[i][0].co
                + t * grid[i][m].co
                + (1.0 - s) * grid[0][j].co
                + s * grid[m][j].co
                - (
                    (1.0 - s) * (1.0 - t) * c00
                    + s * (1.0 - t) * c10
                    + (1.0 - s) * t * c01
                    + s * t * c11
                )
            )
            r_norm = min(1.0, math.hypot(p.x, p.y) / max(radius, 1e-6))
            dome = math.sqrt(max(0.0, 1.0 - r_norm * r_norm)) * radius * 0.45
            grid[i][j] = bm.verts.new((p.x, p.y, z_cap + dome_sign * dome))

    for i in range(m):
        for j in range(m):
            v00 = grid[i][j]
            v10 = grid[i + 1][j]
            v11 = grid[i + 1][j + 1]
            v01 = grid[i][j + 1]
            verts = (v00, v10, v11, v01) if dome_sign > 0 else (v00, v01, v11, v10)
            f = bm.faces.new(verts)
            f.smooth = True


def build_deformable_limb_fixture(
    name: str = "DeformLimb",
    radius: float = 0.12,
    length: float = 1.2,
    rings_per_joint: int = 3,
    segments: int = 16,
    shaft_rings: int = 8,
    preserve_volume: bool = True,
    link_to_scene: bool = True,
):
    """Build a 100%-quad deformable limb mesh + 2-bone armature with smooth weights & 3-loop joint ring.

    The limb runs along +Z from `0.0` to `length` with its elbow/knee joint centered at
    `(0, 0, length * 0.5)`. Caps use all-quad grid fill (zero triangles, zero valence >= 5 poles).
    Returns `(mesh_obj, armature_obj)`.
    """
    import bmesh  # noqa: PLC0415
    import bpy  # noqa: PLC0415
    from mathutils import Vector  # noqa: PLC0415

    seg = max(8, int(segments))
    if seg % 4 != 0:
        seg = ((seg + 3) // 4) * 4
    r_base = max(1e-3, float(radius))
    total_len = max(r_base * 4.0, float(length))
    z_joint = total_len * 0.5

    # Build clean shaft z-stations leaving room for insert_joint_loops to place the exact 3-loop joint.
    half_seg = max(2, int(shaft_rings) // 2)
    joint_clear = r_base * 0.95
    lower_zs = np.linspace(0.0, z_joint - joint_clear, half_seg + 1).tolist()
    upper_zs = np.linspace(z_joint + joint_clear, total_len, half_seg + 1).tolist()
    z_levels = lower_zs + upper_zs

    bm = bmesh.new()
    rings_verts: list[list[Any]] = []
    for z in z_levels:
        u = z / total_len
        # Subtle anatomical taper (upper arm/thigh slightly fuller, wrist/ankle slightly slimmer).
        taper = 1.06 - 0.16 * u + 0.04 * math.sin(math.pi * u)
        r = r_base * taper
        ring = []
        for k in range(seg):
            ang = 2.0 * math.pi * k / seg
            x = r * math.cos(ang)
            y = r * math.sin(ang)
            ring.append(bm.verts.new((x, y, z)))
        rings_verts.append(ring)

    # Connect rings with pure quads (outward normals).
    for ri in range(len(rings_verts) - 1):
        r0 = rings_verts[ri]
        r1 = rings_verts[ri + 1]
        for k in range(seg):
            kn = (k + 1) % seg
            f = bm.faces.new((r0[k], r0[kn], r1[kn], r1[k]))
            f.smooth = True

    # All-quad domed end caps (0 triangles, 0 valence >= 5 poles).
    n_shaft_faces = len(bm.faces)
    _cap_loop_with_quads(bm, rings_verts[0], 0.0, -1.0, r_base * 1.06)
    n_after_bot_cap = len(bm.faces)
    _cap_loop_with_quads(bm, rings_verts[-1], total_len, 1.0, r_base * 0.90)

    bmesh.ops.recalc_face_normals(bm, faces=bm.faces[:])
    bm.normal_update()
    bm.faces.ensure_lookup_table()
    for f in bm.faces:
        f.smooth = True

    # Clean non-overlapping UVs: unwrapped cylindrical shaft + separate planar cap islands.
    uv_layer = bm.loops.layers.uv.new("UVMap")
    ring_k_map: dict[int, int] = {}
    bm.verts.ensure_lookup_table()
    for ring in rings_verts:
        for k, v in enumerate(ring):
            ring_k_map[v.index] = k

    for fi, f in enumerate(bm.faces):
        if fi < n_shaft_faces:
            # Shaft quad: place in U=[0.02, 0.72], V=[0.04, 0.96] with seam along k=0 -> seg
            ks = [ring_k_map.get(lp.vert.index, 0) for lp in f.loops]
            wraps = (max(ks) - min(ks)) > (seg // 2)
            for lp in f.loops:
                k = ring_k_map.get(lp.vert.index, 0)
                k_eff = seg if (wraps and k == 0) else k
                u_coord = 0.02 + 0.70 * (k_eff / float(seg))
                v_coord = 0.04 + 0.92 * max(0.0, min(1.0, lp.vert.co.z / total_len))
                lp[uv_layer].uv = (u_coord, v_coord)
        elif fi < n_after_bot_cap:
            # Bottom cap planar disk island in U=[0.76, 0.98], V=[0.04, 0.46]
            r_cap = max(r_base * 1.06, 1e-6)
            for lp in f.loops:
                co = lp.vert.co
                u_coord = 0.87 + 0.10 * (co.x / r_cap)
                v_coord = 0.25 + 0.18 * (co.y / r_cap)
                lp[uv_layer].uv = (u_coord, v_coord)
        else:
            # Top cap planar disk island in U=[0.76, 0.98], V=[0.54, 0.96]
            r_cap = max(r_base * 0.90, 1e-6)
            for lp in f.loops:
                co = lp.vert.co
                u_coord = 0.87 + 0.10 * (co.x / r_cap)
                v_coord = 0.75 + 0.18 * (co.y / r_cap)
                lp[uv_layer].uv = (u_coord, v_coord)

    # Mark explicit UV seams along the shaft meridian, both cap borders, and any sharp edge (>= 30 deg)
    # so `topo_audit` guarantees 100.0% sharp/seam synchronization.
    cos_sharp = math.cos(math.radians(30.0))
    for e in bm.edges:
        v0_k = ring_k_map.get(e.verts[0].index)
        v1_k = ring_k_map.get(e.verts[1].index)
        if v0_k == 0 and v1_k == 0:
            e.seam = True
        if len(e.link_faces) == 2:
            f0, f1 = e.link_faces[0], e.link_faces[1]
            # Cap-to-shaft border seam
            f0_cap = f0.index >= n_shaft_faces
            f1_cap = f1.index >= n_shaft_faces
            if f0_cap != f1_cap:
                e.seam = True
            n0, n1 = f0.normal, f1.normal
            if (not e.smooth) or (n0.length > 0.5 and n1.length > 0.5 and n0.dot(n1) <= cos_sharp):
                e.seam = True
        else:
            e.seam = True

    me = bpy.data.meshes.new(name)
    bm.to_mesh(me)
    bm.free()
    me.update()

    mesh_obj = bpy.data.objects.new(name, me)
    if link_to_scene:
        bpy.context.scene.collection.objects.link(mesh_obj)

    # Insert the concentric 3-loop collapse/fan/expand quad joint rings at z_joint.
    # Bending +X rotates +Z toward -Y, so -Y is inner compression and +Y is outer expansion.
    insert_joint_loops(
        mesh_obj,
        joint_centers=[(0.0, 0.0, z_joint)],
        axis="Z",
        band_radius=r_base * 1.15,
        rings=int(rings_per_joint),
        bend_axis_sign=(1, -1.0),
        fan_ratio=0.14,
    )

    # Build 2-bone armature (Upper + Lower).
    arm_name = f"{name}_Armature"
    arm_data = bpy.data.armatures.new(arm_name)
    arm_obj = bpy.data.objects.new(arm_name, arm_data)
    if link_to_scene:
        bpy.context.scene.collection.objects.link(arm_obj)

    bpy.ops.object.select_all(action="DESELECT")
    arm_obj.select_set(True)
    bpy.context.view_layer.objects.active = arm_obj
    bpy.ops.object.mode_set(mode="EDIT")
    try:
        eb_upper = arm_data.edit_bones.new("Upper")
        eb_upper.head = Vector((0.0, 0.0, 0.0))
        eb_upper.tail = Vector((0.0, 0.0, z_joint))

        eb_lower = arm_data.edit_bones.new("Lower")
        eb_lower.head = Vector((0.0, 0.0, z_joint))
        eb_lower.tail = Vector((0.0, 0.0, total_len))
        eb_lower.parent = eb_upper
        eb_lower.use_connect = True
    finally:
        bpy.ops.object.mode_set(mode="OBJECT")

    # Assign smooth linear-blended skin weights across a curvature-safe joint band
    # (half-width 2.0 * radius ensures bend radius R_bend > radius even at 120 deg -> zero fold-over).
    vg_upper = mesh_obj.vertex_groups.new(name="Upper")
    vg_lower = mesh_obj.vertex_groups.new(name="Lower")
    w_band = r_base * 2.0

    for v in mesh_obj.data.vertices:
        t = (v.co.z - (z_joint - w_band)) / (2.0 * w_band)
        if t <= 0.0:
            vg_upper.add([v.index], 1.0, "REPLACE")
        elif t >= 1.0:
            vg_lower.add([v.index], 1.0, "REPLACE")
        else:
            smooth = t * t * (3.0 - 2.0 * t)
            s = 0.5 * t + 0.5 * smooth
            w_u = 1.0 - s
            w_l = s
            if w_u > 1e-4:
                vg_upper.add([v.index], float(w_u), "REPLACE")
            if w_l > 1e-4:
                vg_lower.add([v.index], float(w_l), "REPLACE")

    # Normalize defensively so every vertex sums to 1.000000.
    for v in mesh_obj.data.vertices:
        tot = sum(g.weight for g in v.groups)
        if tot > 0.0:
            for g in v.groups:
                g.weight /= tot

    mod = mesh_obj.modifiers.new("Armature", "ARMATURE")
    mod.object = arm_obj
    mod.use_vertex_groups = True
    mod.use_deform_preserve_volume = bool(preserve_volume)

    mesh_obj["kit_joint_center_z"] = float(z_joint)
    mesh_obj["kit_limb_radius"] = float(r_base)
    mesh_obj["kit_limb_length"] = float(total_len)
    return mesh_obj, arm_obj


def audit_object_skin_weights(
    obj,
    max_influences: int = 4,
    tol: float = 1e-3,
    min_weight: float = 1e-4,
) -> dict[str, Any]:
    """Extract vertex-group skin weights and mesh connectivity from a Blender object and run `audit_skin_weights`."""
    me = obj.data
    n_verts = len(me.vertices)
    n_groups = len(obj.vertex_groups)
    mat = np.zeros((n_verts, n_groups), dtype=np.float64)
    for v in me.vertices:
        for g in v.groups:
            if 0 <= g.group < n_groups:
                mat[v.index, g.group] = float(g.weight)
    polys = [tuple(int(vi) for vi in p.vertices) for p in me.polygons]
    report = audit_skin_weights(
        mat,
        max_influences=max_influences,
        tol=tol,
        polys=polys,
        min_weight=min_weight,
    )
    report["object"] = obj.name
    return report


def audit_deformation_zones(
    obj,
    joint_centers,
    band_radius: float,
    max_valence: int = 4,
) -> dict[str, Any]:
    """Audit topology inside joint deformation bands.

    Verifies:
      - `quad_ratio == 1.0`
      - `tris == 0`
      - `ngons == 0`
      - `pole_ge5_count == 0` (no valence >= 5 poles inside deformation bands)
    """
    import bmesh  # noqa: PLC0415
    from mathutils import Vector  # noqa: PLC0415

    centers = _normalize_joint_centers(joint_centers)
    r_band = max(1e-6, float(band_radius))
    mw = obj.matrix_world

    bm = bmesh.new()
    bm.from_mesh(obj.data)
    bm.verts.ensure_lookup_table()
    bm.edges.ensure_lookup_table()
    bm.faces.ensure_lookup_table()

    world_co = [mw @ v.co for v in bm.verts]
    in_band_verts: set[int] = set()
    per_joint: list[dict[str, Any]] = []

    for j_idx, jc in enumerate(centers):
        jc_vec = Vector(jc)
        jv = {v.index for v in bm.verts if (world_co[v.index] - jc_vec).length <= r_band}
        jf = [f for f in bm.faces if any(v.index in jv for v in f.verts)]
        j_tris = sum(1 for f in jf if len(f.verts) == 3)
        j_quads = sum(1 for f in jf if len(f.verts) == 4)
        j_ngons = sum(1 for f in jf if len(f.verts) > 4)
        j_poles = sorted(v_idx for v_idx in jv if len(bm.verts[v_idx].link_edges) > int(max_valence))
        j_max_val = max((len(bm.verts[v_idx].link_edges) for v_idx in jv), default=0)
        in_band_verts.update(jv)
        per_joint.append(
            {
                "joint_index": j_idx,
                "center": list(jc),
                "verts": len(jv),
                "faces": len(jf),
                "quads": j_quads,
                "tris": j_tris,
                "ngons": j_ngons,
                "quad_ratio": round(j_quads / len(jf), 6) if jf else 0.0,
                "poles_ge5": j_poles,
                "pole_ge5_count": len(j_poles),
                "max_valence": int(j_max_val),
            }
        )

    band_faces = [f for f in bm.faces if any(v.index in in_band_verts for v in f.verts)]
    total_faces = len(band_faces)
    quads = sum(1 for f in band_faces if len(f.verts) == 4)
    tris = sum(1 for f in band_faces if len(f.verts) == 3)
    ngons = sum(1 for f in band_faces if len(f.verts) > 4)
    quad_ratio = round(quads / total_faces, 6) if total_faces else 0.0
    poles_ge5 = sorted(vi for vi in in_band_verts if len(bm.verts[vi].link_edges) > int(max_valence))
    max_val = max((len(bm.verts[vi].link_edges) for vi in in_band_verts), default=0)
    bm.free()

    issues: list[str] = []
    if total_faces == 0:
        issues.append("No faces found inside deformation band(s); check joint_centers and band_radius")
    if tris > 0:
        issues.append(f"{tris} triangle(s) inside deformation band(s)")
    if ngons > 0:
        issues.append(f"{ngons} n-gon(s) inside deformation band(s)")
    if quad_ratio < 1.0 and total_faces > 0:
        issues.append(f"quad_ratio={quad_ratio} < 1.0 inside deformation band(s)")
    if poles_ge5:
        issues.append(f"{len(poles_ge5)} pole(s) with valence >= {max_valence + 1} inside deformation band(s)")

    return {
        "object": obj.name,
        "band_radius": float(r_band),
        "zone_verts": int(len(in_band_verts)),
        "total_faces": int(total_faces),
        "quads": int(quads),
        "tris": int(tris),
        "ngons": int(ngons),
        "quad_ratio": float(quad_ratio),
        "poles_ge5": poles_ge5,
        "pole_ge5_count": int(len(poles_ge5)),
        "max_valence": int(max_val),
        "per_joint": per_joint,
        "pass": len(issues) == 0,
        "issues": issues,
    }


def _signed_volume_and_faces(me, mw) -> tuple[float, np.ndarray, np.ndarray, np.ndarray]:
    """Compute signed closed volume, per-face areas, centroids, and outward normals in world space."""
    me.calc_loop_triangles()
    n_v = len(me.vertices)
    if n_v == 0 or not me.polygons:
        empty = np.zeros((0, 3), dtype=np.float64)
        return 0.0, np.zeros(0, dtype=np.float64), empty, empty

    co = np.empty(n_v * 3, dtype=np.float64)
    me.vertices.foreach_get("co", co)
    m = np.array(mw, dtype=np.float64)
    pts = co.reshape(-1, 3) @ m[:3, :3].T + m[:3, 3]

    # Exact signed volume via divergence theorem on triangulated surface.
    n_t = len(me.loop_triangles)
    t_idx = np.empty(n_t * 3, dtype=np.int64)
    me.loop_triangles.foreach_get("vertices", t_idx)
    tri_pts = pts[t_idx.reshape(-1, 3)]
    v0, v1, v2 = tri_pts[:, 0], tri_pts[:, 1], tri_pts[:, 2]
    signed_vol = float(np.einsum("ij,ij->i", v0, np.cross(v1, v2)).sum() / 6.0)

    # Per-polygon area, centroid, and Newell normal.
    n_p = len(me.polygons)
    areas = np.zeros(n_p, dtype=np.float64)
    centroids = np.zeros((n_p, 3), dtype=np.float64)
    normals = np.zeros((n_p, 3), dtype=np.float64)
    for fi, poly in enumerate(me.polygons):
        p = pts[np.asarray(poly.vertices, dtype=np.int64)]
        c = p.mean(axis=0)
        centroids[fi] = c
        nxt = np.roll(p, -1, axis=0)
        n_vec = np.cross(p - c, nxt - c).sum(axis=0) * 0.5
        length = float(np.linalg.norm(n_vec))
        areas[fi] = length
        if length > 1e-12:
            normals[fi] = n_vec / length

    return signed_vol, areas, centroids, normals


def _closest_point_on_segments(points: np.ndarray, seg_starts: np.ndarray, seg_ends: np.ndarray):
    """For each point (N, 3), find closest point on bone segments (S, 3)->(S, 3) -> (closest, dists, t_param)."""
    n = len(points)
    best_dist = np.full(n, np.inf, dtype=np.float64)
    best_pt = np.zeros((n, 3), dtype=np.float64)
    best_t = np.zeros(n, dtype=np.float64)
    for a, b in zip(seg_starts, seg_ends):
        ab = b - a
        ab_len2 = float(np.dot(ab, ab))
        if ab_len2 <= 1e-12:
            continue
        t = np.clip(((points - a) @ ab) / ab_len2, 0.0, 1.0)
        proj = a[None, :] + t[:, None] * ab[None, :]
        d = np.linalg.norm(points - proj, axis=1)
        better = d < best_dist
        best_dist[better] = d[better]
        best_pt[better] = proj[better]
        best_t[better] = t[better]
    return best_pt, best_dist, best_t


def _pose_bone_segments_world(armature_obj):
    mw = armature_obj.matrix_world
    starts = []
    ends = []
    for pb in armature_obj.pose.bones:
        starts.append(tuple(mw @ pb.head))
        ends.append(tuple(mw @ pb.tail))
    return np.asarray(starts, dtype=np.float64), np.asarray(ends, dtype=np.float64)


def test_bend_deformation(
    obj,
    armature_obj,
    bone_name: str,
    angle_deg: float = 120.0,
    axis: str = "X",
    min_volume_ratio: float = 0.75,
    min_radius_ratio: float = 0.30,
    restore_pose: bool = True,
    check_self_penetration: bool = True,
    max_self_penetration_pairs: int = 0,
) -> dict[str, Any]:
    """Pose `bone_name` at `angle_deg`, evaluate deformed mesh via depsgraph, and verify deformation quality.

    Checks:
      - Volume retention (`abs(vol_bent) / abs(vol_rest) >= min_volume_ratio`)
      - Zero inverted / inside-out faces relative to the deformed skeleton centerline
      - Zero collapsed / zero-area faces and zero candy-wrapper cross-section collapse
      - Upper/lower segment BVH self-penetration overlap pairs (`self_penetration_pairs`)
    """
    import bpy  # noqa: PLC0415
    from mathutils import Vector  # noqa: PLC0415
    from mathutils.bvhtree import BVHTree  # noqa: PLC0415

    ax_idx = _axis_index(axis)
    pbone = armature_obj.pose.bones.get(bone_name)
    if pbone is None:
        raise ValueError(f"Pose bone {bone_name!r} not found in armature {armature_obj.name!r}")

    saved_mode = pbone.rotation_mode
    saved_euler = pbone.rotation_euler.copy()
    saved_quat = pbone.rotation_quaternion.copy()

    def _eval_snapshot():
        bpy.context.view_layer.update()
        depsgraph = bpy.context.evaluated_depsgraph_get()
        depsgraph.update()
        obj_eval = obj.evaluated_get(depsgraph)
        me_eval = obj_eval.to_mesh()
        try:
            vol, areas, centroids, normals = _signed_volume_and_faces(me_eval, obj_eval.matrix_world)
            n_v = len(me_eval.vertices)
            co = np.empty(n_v * 3, dtype=np.float64)
            me_eval.vertices.foreach_get("co", co)
            m = np.array(obj_eval.matrix_world, dtype=np.float64)
            pts = co.reshape(-1, 3) @ m[:3, :3].T + m[:3, 3]
        finally:
            obj_eval.to_mesh_clear()
        arm_eval = armature_obj.evaluated_get(depsgraph)
        starts, ends = _pose_bone_segments_world(arm_eval)
        arm_mw = arm_eval.matrix_world
        bone_rots = {}
        for pb in arm_eval.pose.bones:
            delta = (arm_mw @ pb.matrix) @ (arm_mw @ pb.bone.matrix_local).inverted()
            bone_rots[pb.name] = np.array(delta.to_3x3(), dtype=np.float64)
        return vol, areas, centroids, normals, pts, starts, ends, bone_rots

    try:
        # 1. Rest pose evaluation (0 deg)
        pbone.rotation_mode = "XYZ"
        pbone.rotation_euler = (0.0, 0.0, 0.0)
        vol_rest, areas_rest, _c_rest, n_rest, pts_rest, starts_rest, ends_rest, _r_rest = _eval_snapshot()
        _, rest_vert_r, _ = _closest_point_on_segments(pts_rest, starts_rest, ends_rest)
        rest_median_r = float(np.median(rest_vert_r)) if len(rest_vert_r) else 0.1

        # 2. Bent pose evaluation (`angle_deg`)
        rot = [0.0, 0.0, 0.0]
        rot[ax_idx] = math.radians(float(angle_deg))
        pbone.rotation_euler = tuple(rot)
        vol_bent, areas_bent, c_bent, n_bent, pts_bent, starts_bent, ends_bent, bone_rots = _eval_snapshot()

        # 3. Compute deformation quality metrics
        abs_rest = abs(vol_rest)
        abs_bent = abs(vol_bent)
        vol_ratio = (abs_bent / abs_rest) if abs_rest > 1e-12 else 0.0
        sign_flipped = (vol_rest * vol_bent) < 0.0

        # Collapsed / degenerate faces
        area_thresh = np.maximum(areas_rest * 1e-3, 1e-9) if len(areas_rest) == len(areas_bent) else 1e-9
        collapsed_mask = areas_bent <= area_thresh
        collapsed_faces = int(collapsed_mask.sum())

        # Face inversion check: compare deformed face normal against bone-blended expected normal.
        gnames = [g.name for g in obj.vertex_groups]
        inverted_faces = 0
        min_normal_dot = 1.0
        if len(n_rest) == len(n_bent) and len(obj.data.polygons) == len(n_bent) and gnames:
            for fi, poly in enumerate(obj.data.polygons):
                if areas_bent[fi] <= 1e-9:
                    continue
                acc = np.zeros(3, dtype=np.float64)
                for vi in poly.vertices:
                    for g in obj.data.vertices[vi].groups:
                        if 0 <= g.group < len(gnames):
                            bn = gnames[g.group]
                            if bn in bone_rots:
                                acc += g.weight * (bone_rots[bn] @ n_rest[fi])
                ln = float(np.linalg.norm(acc))
                if ln > 1e-8:
                    d = float(np.dot(n_bent[fi], acc / ln))
                    if d < min_normal_dot:
                        min_normal_dot = d
                    if d < 0.0:
                        inverted_faces += 1
        if sign_flipped and inverted_faces == 0:
            inverted_faces = len(areas_bent)

        # Candy-wrapper pinch check near the joint pivot (pbone.head in world space)
        arm_eval_head = np.array(armature_obj.matrix_world @ pbone.head, dtype=np.float64)
        _, bent_vert_r, _ = _closest_point_on_segments(pts_bent, starts_bent, ends_bent)
        near_joint_mask = np.linalg.norm(pts_bent - arm_eval_head[None, :], axis=1) <= rest_median_r * 2.2
        if near_joint_mask.any() and rest_median_r > 1e-9:
            joint_min_r = float(bent_vert_r[near_joint_mask].min())
            obs_min_radius_ratio = joint_min_r / rest_median_r
        else:
            obs_min_radius_ratio = 1.0

        self_collapse = (
            collapsed_faces > 0
            or sign_flipped
            or obs_min_radius_ratio < float(min_radius_ratio)
        )

        # Upper/lower segment BVH self-penetration check in bent pose
        self_penetration_pairs = 0
        if check_self_penetration and len(pts_bent) == len(obj.data.vertices) and len(obj.data.polygons) > 0:
            # Collect `bone_name` and all descendant bone names as the lower/child segment
            lower_bone_names = {bone_name}
            root_bone = armature_obj.data.bones.get(bone_name)
            if root_bone is not None:
                stack_b = list(root_bone.children)
                while stack_b:
                    cb = stack_b.pop()
                    lower_bone_names.add(cb.name)
                    stack_b.extend(cb.children)
            lower_gids = {g.index for g in obj.vertex_groups if g.name in lower_bone_names}

            if lower_gids:
                pivot_rest = np.array(armature_obj.matrix_world @ pbone.bone.head_local, dtype=np.float64)
                dist_piv = np.linalg.norm(pts_rest - pivot_rest[None, :], axis=1)
                clear_r = max(rest_median_r * 1.15, 1e-4)
                w_lower = np.zeros(len(obj.data.vertices), dtype=np.float64)
                for v in obj.data.vertices:
                    w_lower[v.index] = sum(g.weight for g in v.groups if g.group in lower_gids)

                upper_v = set(np.flatnonzero((w_lower <= 0.05) & (dist_piv > clear_r)).tolist())
                lower_v = set(np.flatnonzero((w_lower >= 0.95) & (dist_piv > clear_r)).tolist())
                if upper_v and lower_v:
                    bent_vecs = [Vector((float(p[0]), float(p[1]), float(p[2]))) for p in pts_bent]
                    upper_polys = [
                        tuple(int(vi) for vi in poly.vertices)
                        for poly in obj.data.polygons
                        if all(int(vi) in upper_v for vi in poly.vertices)
                    ]
                    lower_polys = [
                        tuple(int(vi) for vi in poly.vertices)
                        for poly in obj.data.polygons
                        if all(int(vi) in lower_v for vi in poly.vertices)
                    ]
                    if upper_polys and lower_polys:
                        bvh_u = BVHTree.FromPolygons(bent_vecs, upper_polys)
                        bvh_l = BVHTree.FromPolygons(bent_vecs, lower_polys)
                        self_penetration_pairs = len(bvh_u.overlap(bvh_l))

        self_penetration_detected = bool(self_penetration_pairs > int(max_self_penetration_pairs))

        issues: list[str] = []
        if vol_ratio < float(min_volume_ratio):
            issues.append(f"volume_ratio={vol_ratio:.4f} < min_volume_ratio={min_volume_ratio}")
        if collapsed_faces > 0:
            issues.append(f"{collapsed_faces} collapsed/zero-area face(s) at {angle_deg} deg")
        if inverted_faces > 0:
            issues.append(f"{inverted_faces} inverted face(s) at {angle_deg} deg (min_normal_dot={min_normal_dot:.3f})")
        if obs_min_radius_ratio < float(min_radius_ratio):
            issues.append(
                f"joint cross-section pinched to {obs_min_radius_ratio:.3f}x rest radius "
                f"(< {min_radius_ratio})"
            )
        if check_self_penetration and self_penetration_detected:
            issues.append(
                f"{self_penetration_pairs} upper/lower self-penetration face overlap pair(s) at {angle_deg} deg"
            )

        return {
            "object": obj.name,
            "armature": armature_obj.name,
            "bone": bone_name,
            "angle_deg": float(angle_deg),
            "axis": axis.upper(),
            "volume_rest": round(float(abs_rest), 6),
            "volume_bent": round(float(abs_bent), 6),
            "volume_ratio": round(float(vol_ratio), 4),
            "min_volume_ratio": float(min_volume_ratio),
            "collapsed_faces": int(collapsed_faces),
            "inverted_faces": int(inverted_faces),
            "min_normal_dot": round(float(min_normal_dot), 4),
            "min_radius_ratio": round(float(obs_min_radius_ratio), 4),
            "self_collapse": bool(self_collapse),
            "self_penetration_pairs": int(self_penetration_pairs),
            "self_penetration_detected": bool(self_penetration_detected),
            "pass": len(issues) == 0,
            "issues": issues,
        }
    finally:
        if restore_pose:
            pbone.rotation_mode = saved_mode
            pbone.rotation_euler = saved_euler
            pbone.rotation_quaternion = saved_quat
            bpy.context.view_layer.update()
