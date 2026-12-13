"""cloth_deform.py — All-Quad Draped Cloth / Cape Builder & Multi-Pose Drape Verifier.

CPU-only (Tier 0-1 safe), zero external dependencies beyond NumPy + Blender 5.2+ (`bpy`/`bmesh`).
Pure-NumPy surface math and weight generation run without Blender for fast unit testing.

Public API:
  - ``evaluate_cape_surface_grid(shoulder_width_m=0.44, length_m=0.85, u_segs=18, v_segs=22) -> dict``
  - ``compute_cape_bone_weights(v_coords, bone_names=...) -> np.ndarray``
  - ``build_draped_cape(name="DrapedCape", shoulder_width_m=0.44, length_m=0.85, u_segs=18,
                        v_segs=22, hem_thickness_mm=3.0, ...) -> bpy.types.Object``
  - ``build_cape_armature(name="CapeRig", cape_obj=None, length_m=0.85, ...) -> bpy.types.Object``
  - ``verify_cloth_pose_drape(cape_obj, armature_obj, body_obj=None, poses_deg=(0, 35, 70), ...) -> dict``
"""

from __future__ import annotations

import math
import os
import sys
from typing import Any

import numpy as np

_HERE = os.path.dirname(os.path.abspath(__file__))
if _HERE not in sys.path:
    sys.path.insert(0, _HERE)

DEFAULT_CAPE_BONES: tuple[str, ...] = ("Cape_0", "Cape_1", "Cape_2", "Cape_3")


# ---------------------------------------------------------------------------
# Pure-NumPy Draped Cloth Geometry & Skin Weight Computation
# ---------------------------------------------------------------------------


def evaluate_cape_surface_grid(
    shoulder_width_m: float = 0.44,
    length_m: float = 0.85,
    u_segs: int = 18,
    v_segs: int = 22,
    top_z: float = 0.0,
    back_y_offset: float = -0.11,
    flare_ratio: float = 1.48,
    fold_amplitude_m: float = 0.028,
) -> dict[str, Any]:
    """Evaluate a bilaterally symmetric 100%-quad draped cape surface grid in pure NumPy.

    Coordinate convention (Blender metric, +Z up, +Y front, -Y back of wearer):
      - ``u in [-1, +1]`` across width (``-X`` to ``+X``)
      - ``v in [0, 1]`` from pinned shoulder collar (``v=0``) down to hem (``v=1``)
      - Natural catenary collar curve wrapping gently around shoulder blades
      - Harmonic hanging cloth folds growing smoothly from ``0`` at collar to rich pleats at hem
    """
    nu = max(6, int(u_segs))
    if nu % 2 != 0:
        nu += 1  # enforce exact bilateral X-symmetry across u=0
    nv = max(6, int(v_segs))
    w_sh = max(0.10, float(shoulder_width_m))
    length = max(0.15, float(length_m))

    u_lin = np.linspace(-1.0, 1.0, nu + 1, dtype=np.float64)
    v_lin = np.linspace(0.0, 1.0, nv + 1, dtype=np.float64)
    U, V = np.meshgrid(u_lin, v_lin)  # shape (nv+1, nu+1)

    # Smooth A-line flare widening gradually from shoulder collar to lower hem
    width_profile = 0.5 * w_sh * (1.0 + (float(flare_ratio) - 1.0) * (V ** 1.15))

    # Shoulder wrap angle: cape hugs rounded shoulder curve at top (v=0) and relaxes flatly at hem (v=1)
    wrap_blend = (1.0 - V) ** 1.5
    shoulder_arc_y = 0.055 * w_sh * (U ** 2) * wrap_blend
    # Subtle catenary collar droop across the center back of the neckline
    catenary_z = -0.042 * w_sh * (1.0 - U ** 2) * ((1.0 - V) ** 2.2)

    # Graceful natural hang curve sweeping slightly back (-Y) clear of torso/pelvis
    drape_sweep_y = float(back_y_offset) - 0.09 * length * (V ** 1.35)

    # Multi-harmonic symmetric cloth folds (0 at collar -> lush pleats toward hem)
    fold_env = (V ** 1.45) * (0.28 + 0.72 * (1.0 - 0.25 * (U ** 2)))
    fold_primary = np.cos(3.0 * np.pi * U)
    fold_secondary = 0.36 * np.cos(5.0 * np.pi * U)
    fold_y = -float(fold_amplitude_m) * fold_env * (fold_primary + fold_secondary)

    # Slight horizontal cloth gathering coupled to folds for physical arc-length realism
    gather_x = 1.0 - 0.035 * fold_env * (0.5 + 0.5 * np.cos(6.0 * np.pi * U))

    X = width_profile * U * gather_x
    Y = drape_sweep_y + shoulder_arc_y + fold_y
    # Slight scalloped bottom-hem curve (gently longer at center back, curved cleanly at outer corners)
    hem_curve = 1.0 - 0.045 * (U ** 2) * (V ** 1.8)
    Z = float(top_z) + catenary_z - length * V * hem_curve

    pts = np.stack([X, Y, Z], axis=2)  # (nv+1, nu+1, 3)

    # Compute outward (-Y facing) unit surface normals via finite differences
    du = np.gradient(pts, axis=1)
    dv = np.gradient(pts, axis=0)
    # du points +X, dv points -Z -> du x dv points +Y (toward body); dv x du points -Y (outward back!)
    raw_n = np.cross(dv, du)
    n_len = np.maximum(np.linalg.norm(raw_n, axis=2, keepdims=True), 1e-12)
    normals = raw_n / n_len

    return {
        "pts": pts,
        "normals": normals,
        "U": U,
        "V": V,
        "u_segs": int(nu),
        "v_segs": int(nv),
    }


def compute_cape_bone_weights(
    v_coords: np.ndarray,
    bone_names: tuple[str, ...] = DEFAULT_CAPE_BONES,
) -> np.ndarray:
    """Compute smooth, leak-free, normalized bone weights `(N, B)` along cape drape parameter `v in [0, 1]`.

    Every vertex has at most 2 active neighboring bone influences (`<= 4` GPU limit), sums to
    exactly `1.0`, and forms one contiguous region per bone (`0` detached leaks).
    """
    v = np.clip(np.asarray(v_coords, dtype=np.float64).ravel(), 0.0, 1.0)
    nb = max(1, len(bone_names))
    mat = np.zeros((len(v), nb), dtype=np.float64)
    if nb == 1:
        mat[:, 0] = 1.0
        return mat

    # Map v in [0, 1] continuously onto bone chain stations 0 .. nb-1
    s = v * float(nb - 1)
    idx0 = np.floor(s).astype(np.int64)
    idx0 = np.clip(idx0, 0, nb - 2)
    idx1 = idx0 + 1
    frac = s - idx0
    # Smoothstep blend for crease-free fabric articulation
    blend = frac * frac * (3.0 - 2.0 * frac)
    w0 = 1.0 - blend
    w1 = blend

    # Suppress tiny dust weights below 1e-3 so audit_skin_weights has zero dust and crisp bands
    w0 = np.where(w0 < 1e-3, 0.0, w0)
    w1 = np.where(w1 < 1e-3, 0.0, w1)
    tot = np.maximum(w0 + w1, 1e-12)
    w0 /= tot
    w1 /= tot

    rows = np.arange(len(v), dtype=np.int64)
    mat[rows, idx0] = w0
    mat[rows, idx1] += w1
    return mat


# ---------------------------------------------------------------------------
# Blender 5.2+ Watertight 100%-Quad Draped Cape & Armature Builders
# ---------------------------------------------------------------------------


def build_draped_cape(
    name: str = "DrapedCape",
    shoulder_width_m: float = 0.44,
    length_m: float = 0.85,
    u_segs: int = 18,
    v_segs: int = 22,
    hem_thickness_mm: float = 3.0,
    top_z: float = 0.0,
    back_y_offset: float = -0.11,
    flare_ratio: float = 1.48,
    fold_amplitude_m: float = 0.028,
    bone_names: tuple[str, ...] = DEFAULT_CAPE_BONES,
    collection=None,
):
    """Build a watertight 100%-quad draped fabric cape with chamfered border hem, clean UVs, and skin weights.

    Topology guarantees:
      - `quad_rate == 1.0` (0 triangles, 0 n-gons)
      - `0` curved star poles (`max_valence <= 4`)
      - `sharp_seam_sync == 100.0%`
      - Bilateral X-symmetry (`>= 0.99`)
      - Clean non-overlapping front/back/hem UVs
      - Normalized smooth bone weights (`max_influences <= 2 <= 4`, `0` leaks)
    """
    import bmesh  # noqa: PLC0415
    import bpy  # noqa: PLC0415

    surf = evaluate_cape_surface_grid(
        shoulder_width_m=shoulder_width_m,
        length_m=length_m,
        u_segs=u_segs,
        v_segs=v_segs,
        top_z=top_z,
        back_y_offset=back_y_offset,
        flare_ratio=flare_ratio,
        fold_amplitude_m=fold_amplitude_m,
    )
    pts = surf["pts"]
    nrm = surf["normals"]
    nu = surf["u_segs"]
    nv = surf["v_segs"]
    thick_m = max(0.0012, float(hem_thickness_mm) / 1000.0)
    half_t = 0.5 * thick_m

    bm = bmesh.new()
    uv_layer = bm.loops.layers.uv.new("UVMap")

    # 1. Outer (front/back-facing -Y) and Inner (lining +Y) grids
    outer_grid: list[list[Any]] = [[None for _ in range(nu + 1)] for _ in range(nv + 1)]
    inner_grid: list[list[Any]] = [[None for _ in range(nu + 1)] for _ in range(nv + 1)]
    vert_v_param: dict[Any, float] = {}

    for j in range(nv + 1):
        v_val = j / float(nv)
        # Slightly thicker rolled hem along bottom and side borders for tactile cloth silhouette
        is_border_v = (j == 0 or j == nv)
        for i in range(nu + 1):
            is_border_u = (i == 0 or i == nu)
            t_local = half_t * (1.28 if (is_border_u or is_border_v) else 1.0)
            p_c = pts[j, i]
            n_c = nrm[j, i]
            vo = bm.verts.new(tuple(float(c) for c in (p_c + n_c * t_local)))
            vi = bm.verts.new(tuple(float(c) for c in (p_c - n_c * t_local)))
            outer_grid[j][i] = vo
            inner_grid[j][i] = vi
            vert_v_param[vo] = v_val
            vert_v_param[vi] = v_val

    # 2. Outer face quads (UV island U=[0.02, 0.48], V=[0.04, 0.96])
    for j in range(nv):
        v0 = 0.96 - 0.92 * (j / float(nv))
        v1 = 0.96 - 0.92 * ((j + 1) / float(nv))
        for i in range(nu):
            u0 = 0.02 + 0.46 * (i / float(nu))
            u1 = 0.02 + 0.46 * ((i + 1) / float(nu))
            f = bm.faces.new((outer_grid[j][i], outer_grid[j + 1][i], outer_grid[j + 1][i + 1], outer_grid[j][i + 1]))
            f.smooth = True
            for lp, uv_pt in zip(f.loops, ((u0, v0), (u0, v1), (u1, v1), (u1, v0))):
                lp[uv_layer].uv = uv_pt

    # 3. Inner lining quads (reversed winding for outward normal, UV island U=[0.52, 0.98], V=[0.04, 0.96])
    for j in range(nv):
        v0 = 0.96 - 0.92 * (j / float(nv))
        v1 = 0.96 - 0.92 * ((j + 1) / float(nv))
        for i in range(nu):
            u0 = 0.52 + 0.46 * (i / float(nu))
            u1 = 0.52 + 0.46 * ((i + 1) / float(nu))
            f = bm.faces.new((inner_grid[j][i], inner_grid[j][i + 1], inner_grid[j + 1][i + 1], inner_grid[j + 1][i]))
            f.smooth = True
            for lp, uv_pt in zip(f.loops, ((u0, v0), (u1, v0), (u1, v1), (u0, v1))):
                lp[uv_layer].uv = uv_pt

    # 4. Chamfered rounded border hem ring around all 4 edges (2 quad strips: outer -> mid -> inner)
    # Build ordered CCW perimeter index pairs (j, i)
    perim_ji: list[tuple[int, int]] = []
    for i in range(nu):  # top collar left->right
        perim_ji.append((0, i))
    for j in range(nv):  # right edge top->bottom
        perim_ji.append((j, nu))
    for i in range(nu, 0, -1):  # bottom hem right->left
        perim_ji.append((nv, i))
    for j in range(nv, 0, -1):  # left edge bottom->top
        perim_ji.append((j, 0))

    n_per = len(perim_ji)
    mid_ring: list[Any] = []
    for idx, (j, i) in enumerate(perim_ji):
        p_c = pts[j, i]
        # Compute outward in-plane border tangent for clean rounded hem crown
        out_vec = np.zeros(3, dtype=np.float64)
        if j == 0:
            out_vec += pts[0, i] - pts[1, i]
        elif j == nv:
            out_vec += pts[nv, i] - pts[nv - 1, i]
        if i == 0:
            out_vec += pts[j, 0] - pts[j, 1]
        elif i == nu:
            out_vec += pts[j, nu] - pts[j, nu - 1]
        ln = float(np.linalg.norm(out_vec))
        if ln > 1e-9:
            out_vec /= ln
        vm = bm.verts.new(tuple(float(c) for c in (p_c + out_vec * (half_t * 0.95))))
        mid_ring.append(vm)
        vert_v_param[vm] = j / float(nv)

    for k in range(n_per):
        kn = (k + 1) % n_per
        j0, i0 = perim_ji[k]
        j1, i1 = perim_ji[kn]
        o0, o1 = outer_grid[j0][i0], outer_grid[j1][i1]
        m0, m1 = mid_ring[k], mid_ring[kn]
        n0, n1 = inner_grid[j0][i0], inner_grid[j1][i1]

        t0 = k / float(n_per)
        t1 = (k + 1) / float(n_per)
        # Strip A: outer perimeter -> mid hem crown
        f_a = bm.faces.new((o0, o1, m1, m0))
        f_a.smooth = True
        for lp, uv_pt in zip(f_a.loops, ((0.485, 0.04 + 0.92 * t0), (0.485, 0.04 + 0.92 * t1), (0.50, 0.04 + 0.92 * t1), (0.50, 0.04 + 0.92 * t0))):
            lp[uv_layer].uv = uv_pt
        # Strip B: mid hem crown -> inner perimeter
        f_b = bm.faces.new((m0, m1, n1, n0))
        f_b.smooth = True
        for lp, uv_pt in zip(f_b.loops, ((0.50, 0.04 + 0.92 * t0), (0.50, 0.04 + 0.92 * t1), (0.515, 0.04 + 0.92 * t1), (0.515, 0.04 + 0.92 * t0))):
            lp[uv_layer].uv = uv_pt

    bmesh.ops.recalc_face_normals(bm, faces=bm.faces[:])
    bm.normal_update()

    # Sync UV seams 100% along outer/inner hem borders + any sharp edge >= 30 deg
    cos_sharp = math.cos(math.radians(30.0))
    outer_set = {outer_grid[j][i] for j, i in perim_ji}
    inner_set = {inner_grid[j][i] for j, i in perim_ji}
    mid_set = set(mid_ring)
    for e in bm.edges:
        v0, v1 = e.verts
        if (v0 in outer_set and v1 in outer_set) or (v0 in inner_set and v1 in inner_set) or (v0 in mid_set and v1 in mid_set):
            e.seam = True
        if len(e.link_faces) == 2:
            na, nb = e.link_faces[0].normal, e.link_faces[1].normal
            if (not e.smooth) or (na.length > 0.5 and nb.length > 0.5 and na.dot(nb) <= cos_sharp):
                e.seam = True
        else:
            e.seam = True

    bm.verts.index_update()
    v_coords = np.array([vert_v_param[v] for v in bm.verts], dtype=np.float64)

    me = bpy.data.meshes.new(name)
    bm.to_mesh(me)
    bm.free()
    if len(me.polygons):
        me.polygons.foreach_set("use_smooth", [True] * len(me.polygons))
    me.update()

    cape_obj = bpy.data.objects.new(name, me)
    col = collection or bpy.context.scene.collection
    col.objects.link(cape_obj)

    # Assign normalized smooth multi-bone skin weights (max_influences <= 2 <= 4, 0 leaks)
    b_names = tuple(bone_names) if bone_names else DEFAULT_CAPE_BONES
    w_mat = compute_cape_bone_weights(v_coords, bone_names=b_names)
    vgroups = [cape_obj.vertex_groups.new(name=bn) for bn in b_names]
    for vi in range(len(v_coords)):
        for bi in range(len(b_names)):
            w = float(w_mat[vi, bi])
            if w > 1e-4:
                vgroups[bi].add([vi], w, "REPLACE")

    cape_obj["cloth_role"] = "draped_cape"
    cape_obj["shoulder_width_m"] = float(shoulder_width_m)
    cape_obj["length_m"] = float(length_m)
    cape_obj["hem_thickness_mm"] = float(hem_thickness_mm)
    cape_obj["cape_bones"] = list(b_names)
    return cape_obj


def build_cape_armature(
    name: str = "CapeRig",
    cape_obj=None,
    length_m: float = 0.85,
    top_z: float = 0.0,
    back_y_offset: float = -0.11,
    bone_names: tuple[str, ...] = DEFAULT_CAPE_BONES,
    bind_cape: bool = True,
    collection=None,
):
    """Build a 4-bone articulated spine/cape armature aligned to the cape's centerline drape."""
    import bpy  # noqa: PLC0415
    from mathutils import Vector  # noqa: PLC0415

    b_names = tuple(bone_names) if bone_names else DEFAULT_CAPE_BONES
    nb = len(b_names)
    arm_data = bpy.data.armatures.new(name)
    arm_obj = bpy.data.objects.new(name, arm_data)
    col = collection or bpy.context.scene.collection
    col.objects.link(arm_obj)

    # Compute centerline spline stations matching evaluate_cape_surface_grid at u=0
    vs = np.linspace(0.0, 1.0, nb + 1)
    stations = []
    for v in vs:
        y = float(back_y_offset) - 0.09 * float(length_m) * (float(v) ** 1.35)
        z = float(top_z) - float(length_m) * float(v)
        stations.append(Vector((0.0, y, z)))

    bpy.ops.object.select_all(action="DESELECT")
    arm_obj.select_set(True)
    bpy.context.view_layer.objects.active = arm_obj
    bpy.ops.object.mode_set(mode="EDIT")
    try:
        prev_eb = None
        for idx, bname in enumerate(b_names):
            eb = arm_data.edit_bones.new(bname)
            eb.head = stations[idx]
            eb.tail = stations[idx + 1]
            if prev_eb is not None:
                eb.parent = prev_eb
                eb.use_connect = True
            prev_eb = eb
    finally:
        bpy.ops.object.mode_set(mode="OBJECT")

    if bind_cape and cape_obj is not None:
        mod = cape_obj.modifiers.get("Armature") or cape_obj.modifiers.new("Armature", "ARMATURE")
        mod.object = arm_obj
        mod.use_vertex_groups = True
        mod.use_deform_preserve_volume = True

    return arm_obj


# ---------------------------------------------------------------------------
# Multi-Pose Cloth Drape Verifier (evaluated_get(depsgraph))
# ---------------------------------------------------------------------------


def _quad_aspect_ratios(
    pts: np.ndarray,
    polys: list[tuple[int, ...]],
    min_edge_filter_m: float = 0.0,
) -> np.ndarray:
    """Compute edge-length aspect ratios for quad polygons (optionally skipping thin hem bevel strips)."""
    ratios = []
    for poly in polys:
        if len(poly) != 4:
            continue
        p = pts[np.asarray(poly, dtype=np.int64)]
        lens = [float(np.linalg.norm(p[(k + 1) % 4] - p[k])) for k in range(4)]
        lo = min(lens)
        hi = max(lens)
        if min_edge_filter_m > 0.0 and lo < min_edge_filter_m:
            continue
        ratios.append(hi / max(lo, 1e-9))
    return np.asarray(ratios, dtype=np.float64) if ratios else np.ones(1, dtype=np.float64)


def _eval_mesh_world(obj, depsgraph):
    """Evaluate a Blender object via depsgraph -> `(pts (V,3), polys, areas, normals)` in world space."""
    obj_eval = obj.evaluated_get(depsgraph)
    me_eval = obj_eval.to_mesh()
    try:
        n_v = len(me_eval.vertices)
        co = np.empty(n_v * 3, dtype=np.float64)
        me_eval.vertices.foreach_get("co", co)
        mw = np.array(obj_eval.matrix_world, dtype=np.float64)
        pts = co.reshape(-1, 3) @ mw[:3, :3].T + mw[:3, 3]
        polys = [tuple(int(vi) for vi in p.vertices) for p in me_eval.polygons]
        n_p = len(polys)
        areas = np.zeros(n_p, dtype=np.float64)
        normals = np.zeros((n_p, 3), dtype=np.float64)
        for fi, poly in enumerate(polys):
            p = pts[np.asarray(poly, dtype=np.int64)]
            c = p.mean(axis=0)
            nxt = np.roll(p, -1, axis=0)
            nv = np.cross(p - c, nxt - c).sum(axis=0) * 0.5
            ln = float(np.linalg.norm(nv))
            areas[fi] = ln
            if ln > 1e-12:
                normals[fi] = nv / ln
        return pts, polys, areas, normals
    finally:
        obj_eval.to_mesh_clear()


def verify_cloth_pose_drape(
    cape_obj,
    armature_obj,
    body_obj=None,
    poses_deg: tuple[float, ...] = (0.0, 35.0, 70.0),
    bone_names: tuple[str, ...] | None = None,
    penetration_tol_m: float = 0.008,
    max_aspect_limit: float = 8.0,
    restore_pose: bool = True,
) -> dict[str, Any]:
    """Pose a rigged cape across wind/motion sweeps via `evaluated_get(depsgraph)` and verify cloth health.

    Checks across every pose angle in ``poses_deg``:
      - ``0`` inverted / inside-out faces (comparing deformed normals against bone-blended expected normals)
      - ``0`` collapsed / zero-area faces
      - ``0`` severe body penetration vertices (signed distance inside ``body_obj`` > ``penetration_tol_m``)
      - Clean quad aspect ratios (p95 aspect <= ``max_aspect_limit``)
    """
    import bmesh  # noqa: PLC0415
    import bpy  # noqa: PLC0415
    from mathutils import Vector  # noqa: PLC0415
    from mathutils.bvhtree import BVHTree  # noqa: PLC0415

    if bone_names is None:
        raw_bn = cape_obj.get("cape_bones")
        if raw_bn:
            target_bones = [str(b) for b in raw_bn if armature_obj.pose.bones.get(str(b)) is not None]
        else:
            target_bones = [
                pb.name for pb in armature_obj.pose.bones if pb.name in {vg.name for vg in cape_obj.vertex_groups}
            ]
    else:
        target_bones = [str(b) for b in bone_names if armature_obj.pose.bones.get(str(b)) is not None]

    if not target_bones:
        raise ValueError(f"No matching cape pose bones found on armature {armature_obj.name!r}")

    # Save pose state
    saved_state = {}
    for bn in target_bones:
        pb = armature_obj.pose.bones[bn]
        saved_state[bn] = (pb.rotation_mode, pb.rotation_euler.copy(), pb.rotation_quaternion.copy())

    # Build world-space BVH of optional body collider for penetration verification
    body_bvh = None
    body_bmin = None
    body_bmax = None
    if body_obj is not None and getattr(body_obj, "type", "") == "MESH":
        bm_b = bmesh.new()
        bm_b.from_mesh(body_obj.data)
        bmesh.ops.transform(bm_b, matrix=body_obj.matrix_world, verts=bm_b.verts)
        bmesh.ops.recalc_face_normals(bm_b, faces=bm_b.faces)
        bm_b.normal_update()
        b_pts = np.array([tuple(v.co) for v in bm_b.verts], dtype=np.float64)
        if len(b_pts):
            body_bmin = b_pts.min(axis=0)
            body_bmax = b_pts.max(axis=0)
            body_bvh = BVHTree.FromBMesh(bm_b)
        bm_b.free()

    gnames = [g.name for g in cape_obj.vertex_groups]

    def _set_wind_pose(deg: float):
        # Progressive billow along cape chain: collar holds anchor while lower links sweep outward (-Y)
        rad_total = math.radians(float(deg))
        nb = len(target_bones)
        weights = np.linspace(0.18, 1.0, nb)
        weights /= max(float(weights.sum()), 1e-6)
        for bn, w in zip(target_bones, weights):
            pb = armature_obj.pose.bones[bn]
            pb.rotation_mode = "XYZ"
            # Positive X rotation lifts bone pointing -Z smoothly backward toward -Y (billowing away from body)
            pb.rotation_euler = (-rad_total * float(w), 0.0, 0.0)

    try:
        # Evaluate rest pose baseline (0 deg)
        _set_wind_pose(0.0)
        bpy.context.view_layer.update()
        dg_rest = bpy.context.evaluated_depsgraph_get()
        dg_rest.update()
        pts_rest, polys_rest, areas_rest, n_rest = _eval_mesh_world(cape_obj, dg_rest)
        hem_mm = float(cape_obj.get("hem_thickness_mm", 3.0))
        hem_filter_m = (hem_mm / 1000.0) * 1.6
        rest_aspects_all = _quad_aspect_ratios(pts_rest, polys_rest, min_edge_filter_m=0.0)

        pose_reports: list[dict[str, Any]] = []
        total_inverted = 0
        total_collapsed = 0
        total_penetrations = 0
        worst_p95_aspect = 1.0
        worst_aspect_stretch = 1.0
        issues: list[str] = []

        for deg in poses_deg:
            _set_wind_pose(float(deg))
            bpy.context.view_layer.update()
            dg = bpy.context.evaluated_depsgraph_get()
            dg.update()
            pts_p, polys_p, areas_p, n_p = _eval_mesh_world(cape_obj, dg)

            # Collect evaluated bone rotation deltas for face-inversion test
            arm_eval = armature_obj.evaluated_get(dg)
            arm_mw = arm_eval.matrix_world
            bone_rots = {}
            for pb in arm_eval.pose.bones:
                delta = (arm_mw @ pb.matrix) @ (arm_mw @ pb.bone.matrix_local).inverted()
                bone_rots[pb.name] = np.array(delta.to_3x3(), dtype=np.float64)

            # Collapsed faces
            area_lim = np.maximum(areas_rest * 1e-3, 1e-9) if len(areas_rest) == len(areas_p) else 1e-9
            collapsed = int((areas_p <= area_lim).sum())

            # Inverted faces vs bone-blended rest normals
            inverted = 0
            min_dot = 1.0
            if len(n_rest) == len(n_p) and len(cape_obj.data.polygons) == len(n_p) and gnames:
                for fi, poly in enumerate(cape_obj.data.polygons):
                    if areas_p[fi] <= 1e-9:
                        continue
                    acc = np.zeros(3, dtype=np.float64)
                    for vi in poly.vertices:
                        for g in cape_obj.data.vertices[vi].groups:
                            if 0 <= g.group < len(gnames):
                                bn = gnames[g.group]
                                if bn in bone_rots:
                                    acc += g.weight * (bone_rots[bn] @ n_rest[fi])
                    ln = float(np.linalg.norm(acc))
                    if ln > 1e-8:
                        d = float(np.dot(n_p[fi], acc / ln))
                        if d < min_dot:
                            min_dot = d
                        if d < 0.0:
                            inverted += 1

            # Body penetration test via signed BVH proximity
            severe_pens = 0
            max_pen_m = 0.0
            if body_bvh is not None and body_bmin is not None and body_bmax is not None:
                for pt in pts_p:
                    # Fast AABB pre-filter
                    if (
                        pt[0] < body_bmin[0]
                        or pt[0] > body_bmax[0]
                        or pt[1] < body_bmin[1]
                        or pt[1] > body_bmax[1]
                        or pt[2] < body_bmin[2]
                        or pt[2] > body_bmax[2]
                    ):
                        continue
                    loc, bnrm, _fi, dist = body_bvh.find_nearest(Vector(pt))
                    if loc is not None and bnrm is not None:
                        signed = float((Vector(pt) - loc).dot(bnrm))
                        if signed < -float(penetration_tol_m):
                            severe_pens += 1
                            max_pen_m = max(max_pen_m, abs(signed))

            # Quad aspect ratios on cloth body panels (filtering out physical ~2mm rounded hem bevel strips)
            aspects_panel = _quad_aspect_ratios(pts_p, polys_p, min_edge_filter_m=hem_filter_m)
            aspects_all = _quad_aspect_ratios(pts_p, polys_p, min_edge_filter_m=0.0)
            p95_aspect = float(np.percentile(aspects_panel, 95.0))
            med_aspect = float(np.median(aspects_panel))
            if len(aspects_all) == len(rest_aspects_all):
                stretch = float(np.percentile(aspects_all / np.maximum(rest_aspects_all, 1e-6), 95.0))
            else:
                stretch = 1.0

            total_inverted += inverted
            total_collapsed += collapsed
            total_penetrations += severe_pens
            worst_p95_aspect = max(worst_p95_aspect, p95_aspect)
            worst_aspect_stretch = max(worst_aspect_stretch, stretch)

            pose_ok = (
                inverted == 0
                and collapsed == 0
                and severe_pens == 0
                and p95_aspect <= float(max_aspect_limit)
                and stretch <= 1.65
            )
            if inverted > 0:
                issues.append(f"pose {deg} deg: {inverted} inverted face(s)")
            if collapsed > 0:
                issues.append(f"pose {deg} deg: {collapsed} collapsed face(s)")
            if severe_pens > 0:
                issues.append(f"pose {deg} deg: {severe_pens} severe body penetration vert(s) (max {max_pen_m*1000:.2f} mm)")
            if p95_aspect > float(max_aspect_limit):
                issues.append(f"pose {deg} deg: p95 panel quad aspect {p95_aspect:.2f} > {max_aspect_limit}")
            if stretch > 1.65:
                issues.append(f"pose {deg} deg: p95 quad aspect stretch {stretch:.2f}x > 1.65x")

            pose_reports.append(
                {
                    "angle_deg": float(deg),
                    "inverted_faces": int(inverted),
                    "collapsed_faces": int(collapsed),
                    "min_normal_dot": round(float(min_dot), 4),
                    "severe_penetrations": int(severe_pens),
                    "max_penetration_mm": round(float(max_pen_m * 1000.0), 3),
                    "median_quad_aspect": round(med_aspect, 3),
                    "p95_quad_aspect": round(p95_aspect, 3),
                    "p95_aspect_stretch": round(stretch, 3),
                    "pass": bool(pose_ok),
                }
            )

        return {
            "object": cape_obj.name,
            "armature": armature_obj.name,
            "body": body_obj.name if body_obj is not None else None,
            "poses": pose_reports,
            "total_inverted_faces": int(total_inverted),
            "total_collapsed_faces": int(total_collapsed),
            "total_severe_penetrations": int(total_penetrations),
            "worst_p95_quad_aspect": round(float(worst_p95_aspect), 3),
            "worst_p95_aspect_stretch": round(float(worst_aspect_stretch), 3),
            "pass": len(issues) == 0,
            "issues": issues,
        }
    finally:
        if restore_pose:
            for bn, (rmode, reul, rquat) in saved_state.items():
                pb = armature_obj.pose.bones[bn]
                pb.rotation_mode = rmode
                pb.rotation_euler = reul
                pb.rotation_quaternion = rquat
            bpy.context.view_layer.update()
