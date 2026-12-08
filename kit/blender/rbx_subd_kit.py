"""rbx_subd_kit.py — Artist-grade compound-curve SubD & quad-patch authoring primitives (Phase 3.1).

Complements `rbx_subd.py` (which applies crease-weighted Catmull-Clark subdivision to an existing
bmesh) with higher-level quad-topology builders designed for curved hard-surface and armor forms:

  - `adaptive_segments(diameter_mm, tier="hero", min_seg=8, max_seg=64) -> int`
      Pure-Python sagitta-driven radius-matched segment count sizer (always symmetric-friendly).
  - `patch_loft(name, sections, closed_u=False, closed_v=False, subdiv_levels=0) -> bpy.types.Object`
      100%-quad multi-section loft with consistent outward winding and clean UV grid parameterization.
  - `panel_on_guide_shell(name, guide_obj, outline_3d_or_uv, ...) -> bpy.types.Object`
      Projects clean structured quad panel topology onto a smooth guide shell, solidifies, inserts
      holding bevels, syncs UV seams, and applies `WeightedNormal(keep_sharp=True)` for crisp panel
      gaps and zero shading ripples.
  - `tapered_ribbon(name, spine_pts, widths, twist_deg=None) -> bpy.types.Object`
      Clean parallel-transport quad ribbon/strap/trim strip along a 3D curve with UVs.
  - `insert_holding_loops(obj, angle_deg=35.0, offset_mm=1.2, unit_scale="studs") -> dict`
      Inserts real 2-segment `profile=1.0` holding/support bevel loops around sharp edges instead
      of crease-only shortcuts, preserving clean quad subdivision cages.

Pure-Python helpers (`adaptive_segments`, `mm_to_units`, `resample_polyline`, `coons_quad_grid`,
`ribbon_geometry`) work without `bpy` for fast unit testing on any CPU machine.
Blender functions target Blender 5.2+ (no `use_auto_smooth`, `use_clamp_overlap=True`,
`WEIGHTED_NORMAL` with `keep_sharp=True`, re-fetching `me.uv_layers.active` after mode switches).
"""

import math

import numpy as np

MM_PER_STUD = 280.0

_UNIT_MM = {
    "stud": MM_PER_STUD,
    "studs": MM_PER_STUD,
    "m": 1000.0,
    "meter": 1000.0,
    "meters": 1000.0,
    "cm": 10.0,
    "mm": 1.0,
}

# Maximum allowable chord sagitta (mm) by asset tier for radius-matched cylindrical/curved resolution.
_TIER_SAGITTA_MM = {
    "hero": 0.35,
    "closeup": 0.25,
    "first_person": 0.30,
    "standard": 0.85,
    "mid": 0.85,
    "prop": 1.60,
    "background": 2.20,
    "low": 2.50,
    "micro": 3.50,
}


def mm_to_units(mm, unit_scale="studs"):
    """Convert millimetres to Blender scene units according to `unit_scale`.

    `unit_scale` may be `"studs"` (280 mm/unit), `"meters"` / `"m"` (1000 mm/unit),
    `"cm"` (10 mm/unit), `"mm"` (1 mm/unit), or a positive numeric `mm_per_unit`.
    """
    val = float(mm)
    if isinstance(unit_scale, (int, float)) and not isinstance(unit_scale, bool):
        scale = float(unit_scale)
        if scale <= 0.0:
            raise ValueError(f"unit_scale must be > 0, got {unit_scale!r}")
        return val / scale
    key = str(unit_scale).strip().lower()
    if key not in _UNIT_MM:
        raise ValueError(f"Unknown unit_scale={unit_scale!r}; expected one of {sorted(_UNIT_MM)} or mm_per_unit float")
    return val / _UNIT_MM[key]


def adaptive_segments(diameter_mm, tier="hero", min_seg=8, max_seg=64):
    """Radius-matched segment count for cylinders, pipes, collars, and curved profiles.

    Uses a chord-error (sagitta) criterion `s = R * (1 - cos(pi / N))` tuned per asset tier so
    small fasteners stay lean while large silhouettes stay smooth, snapped to symmetry-friendly
    multiples of 4 (or even integers when tightly bounded).
    """
    if isinstance(diameter_mm, bool) or not isinstance(diameter_mm, (int, float)):
        raise ValueError(f"diameter_mm must be numeric, got {diameter_mm!r}")
    d = float(diameter_mm)
    if not math.isfinite(d) or d <= 0.0:
        raise ValueError(f"diameter_mm must be > 0, got {diameter_mm!r}")
    lo = int(min_seg)
    hi = int(max_seg)
    if lo < 3 or hi < lo:
        raise ValueError(f"Invalid segment bounds min_seg={min_seg}, max_seg={max_seg}")

    key = str(tier).strip().lower()
    if key not in _TIER_SAGITTA_MM:
        raise ValueError(f"Unknown tier={tier!r}; expected one of {sorted(_TIER_SAGITTA_MM)}")
    sagitta = _TIER_SAGITTA_MM[key]
    radius = 0.5 * d

    if sagitta >= radius:
        raw = float(lo)
    else:
        cos_val = max(-1.0, min(1.0, 1.0 - sagitta / radius))
        angle = math.acos(cos_val)
        raw = math.pi / max(angle, 1e-6)

    # Snap to nearest multiple of 4 for bilateral X/Y quad symmetry whenever bounds permit.
    step = 4 if (hi - lo) >= 4 else 2
    snapped = int(round(raw / step) * step)
    snapped = max(lo, min(hi, snapped))
    if snapped < lo:
        snapped = lo
    return int(snapped)


def resample_polyline(points, count, closed=False):
    """Arc-length resample a 2D or 3D polyline to `count` points."""
    pts = np.asarray(points, dtype=np.float64)
    if pts.ndim != 2 or len(pts) < 2:
        raise ValueError("resample_polyline requires an (N, D) array with N >= 2")
    count = int(count)
    if count < 2:
        raise ValueError(f"count must be >= 2, got {count}")

    work = np.vstack([pts, pts[0:1]]) if closed else pts
    seg = np.linalg.norm(np.diff(work, axis=0), axis=1)
    run = np.concatenate([[0.0], np.cumsum(seg)])
    total = float(run[-1])
    if total <= 1e-12:
        return np.repeat(pts[0:1], count, axis=0)

    if closed:
        targets = np.linspace(0.0, total, count, endpoint=False)
    else:
        targets = np.linspace(0.0, total, count, endpoint=True)

    cols = [np.interp(targets, run, work[:, k]) for k in range(pts.shape[1])]
    return np.stack(cols, axis=1)


def _signed_area_2d(pts2):
    x = pts2[:, 0]
    y = pts2[:, 1]
    return 0.5 * float(np.sum(x * np.roll(y, -1) - np.roll(x, -1) * y))


def _inset_polygon_2d(pts2, inset_dist):
    """Inward offset a simple 2D polygon by `inset_dist` using mitered edge-normal shifts."""
    p = np.asarray(pts2, dtype=np.float64)
    n = len(p)
    if n < 3 or inset_dist <= 1e-12:
        return p.copy()

    # Ensure CCW winding so inward normal is (-dy, dx).
    flipped = False
    if _signed_area_2d(p) < 0.0:
        p = p[::-1].copy()
        flipped = True

    centroid = p.mean(axis=0)
    # Clamp inset so we never collapse past 45% of min centroid distance.
    min_r = float(np.min(np.linalg.norm(p - centroid, axis=1)))
    d = min(float(inset_dist), max(0.0, min_r * 0.45))
    if d <= 1e-12:
        return p[::-1].copy() if flipped else p.copy()

    out = np.empty_like(p)
    for i in range(n):
        prev_p = p[(i - 1) % n]
        cur_p = p[i]
        next_p = p[(i + 1) % n]

        e0 = cur_p - prev_p
        e1 = next_p - cur_p
        l0 = float(np.linalg.norm(e0))
        l1 = float(np.linalg.norm(e1))
        if l0 <= 1e-12 or l1 <= 1e-12:
            out[i] = cur_p
            continue
        e0 /= l0
        e1 /= l1
        n0 = np.array([-e0[1], e0[0]], dtype=np.float64)
        n1 = np.array([-e1[1], e1[0]], dtype=np.float64)

        # Intersect shifted lines (cur_p + d*n0 + t*e0) and (cur_p + d*n1 + s*e1)
        bis = n0 + n1
        bn = float(np.linalg.norm(bis))
        if bn <= 1e-9:
            out[i] = cur_p + d * n0
        else:
            bis /= bn
            denom = max(float(np.dot(bis, n0)), 0.35)
            out[i] = cur_p + (d / denom) * bis

    return out[::-1].copy() if flipped else out


def _split_outline_four_sides(pts, nu, nv):
    """Map an arbitrary closed loop of 2D/3D points onto the 4 boundary curves of a Coons patch.

    When `len(pts) == 4`, uses the 4 corners directly (bottom, right, top, left) so rectangular
    and quad outlines preserve crisp corner vertices. For N != 4, walks the closed perimeter by
    arc length into 4 equal-parameter spans.
    """
    arr = np.asarray(pts, dtype=np.float64)
    n = len(arr)
    if n < 3:
        raise ValueError("Outline must have at least 3 points")

    if n == 4:
        c0, c1, c2, c3 = arr[0], arr[1], arr[2], arr[3]
        tu = np.linspace(0.0, 1.0, nu + 1)[:, None]
        tv = np.linspace(0.0, 1.0, nv + 1)[:, None]
        bottom = (1.0 - tu) * c0 + tu * c1
        top = (1.0 - tu) * c3 + tu * c2
        left = (1.0 - tv) * c0 + tv * c3
        right = (1.0 - tv) * c1 + tv * c2
        return bottom, top, left, right

    # Resample perimeter into 2*(nu + nv) uniform steps around the loop.
    total_steps = 2 * (nu + nv)
    ring = resample_polyline(arr, total_steps, closed=True)
    # Partition CCW ring into bottom (0..nu), right (nu..nu+nv), top (nu+nv..2*nu+nv), left (2*nu+nv..end->0)
    idx_b = list(range(0, nu + 1))
    idx_r = list(range(nu, nu + nv + 1))
    idx_t = list(range(nu + nv, 2 * nu + nv + 1))
    idx_l = [i % total_steps for i in range(2 * nu + nv, total_steps + 1)]

    bottom = ring[idx_b]
    right = ring[idx_r]
    top = ring[idx_t][::-1]   # left-to-right to match bottom
    left = ring[idx_l][::-1]  # bottom-to-top to match right
    return bottom, top, left, right


def coons_quad_grid(outline, nu=6, nv=6):
    """Generate a structured 100%-quad Coons patch grid inside a closed 2D or 3D outline.

    Returns `(grid_pts (nv+1, nu+1, D), uv_grid (nv+1, nu+1, 2), faces [(a, b, c, d), ...])`.
    Every interior vertex has valence 4; zero triangles, zero n-gons, zero star poles.
    """
    nu = max(2, int(nu))
    nv = max(2, int(nv))
    bottom, top, left, right = _split_outline_four_sides(outline, nu, nv)
    c00 = bottom[0]
    c10 = bottom[-1]
    c01 = top[0]
    c11 = top[-1]

    u = np.linspace(0.0, 1.0, nu + 1)
    v = np.linspace(0.0, 1.0, nv + 1)
    dim = bottom.shape[1]
    grid = np.zeros((nv + 1, nu + 1, dim), dtype=np.float64)
    uv = np.zeros((nv + 1, nu + 1, 2), dtype=np.float64)

    for j in range(nv + 1):
        vj = v[j]
        for i in range(nu + 1):
            ui = u[i]
            # Standard bilinearly blended Coons patch
            p_lin_v = (1.0 - vj) * bottom[i] + vj * top[i]
            p_lin_u = (1.0 - ui) * left[j] + ui * right[j]
            p_bilin = (
                (1.0 - ui) * (1.0 - vj) * c00
                + ui * (1.0 - vj) * c10
                + (1.0 - ui) * vj * c01
                + ui * vj * c11
            )
            grid[j, i] = p_lin_v + p_lin_u - p_bilin
            uv[j, i] = (ui, vj)

    faces = []
    stride = nu + 1
    for j in range(nv):
        for i in range(nu):
            a = j * stride + i
            b = a + 1
            c = a + stride + 1
            d = a + stride
            faces.append((a, b, c, d))

    return grid, uv, faces


def _rodrigues(vec, axis, rad):
    c = math.cos(rad)
    s = math.sin(rad)
    return vec * c + np.cross(axis, vec) * s + axis * float(np.dot(axis, vec)) * (1.0 - c)


def ribbon_geometry(spine_pts, widths, twist_deg=None, across=2):
    """Pure-numpy parallel-transport quad ribbon along a 3D spine.

    Returns `(verts (N, 3), uvs (N, 2), faces [(a, b, c, d), ...])`.
    """
    pts = np.asarray(spine_pts, dtype=np.float64)
    if pts.ndim != 2 or pts.shape[1] != 3 or len(pts) < 2:
        raise ValueError("spine_pts must be an (M, 3) sequence with M >= 2")
    across = max(1, int(across))
    m = len(pts)

    seg = np.linalg.norm(np.diff(pts, axis=0), axis=1)
    run = np.concatenate([[0.0], np.cumsum(seg)])
    total_len = float(run[-1])
    if total_len <= 1e-12:
        raise ValueError("spine_pts has zero total length")
    s = run / total_len

    # Resolve per-station widths
    if isinstance(widths, (int, float)):
        w_arr = np.full(m, float(widths), dtype=np.float64)
    else:
        w_seq = np.asarray(widths, dtype=np.float64).ravel()
        if len(w_seq) == 2 and m != 2:
            w_arr = (1.0 - s) * w_seq[0] + s * w_seq[1]
        elif len(w_seq) == m:
            w_arr = w_seq
        else:
            src_s = np.linspace(0.0, 1.0, len(w_seq))
            w_arr = np.interp(s, src_s, w_seq)
    if np.any(w_arr <= 0.0):
        raise ValueError("All ribbon widths must be > 0")

    # Resolve per-station twist angles (degrees)
    if twist_deg is None:
        tw_arr = np.zeros(m, dtype=np.float64)
    elif isinstance(twist_deg, (int, float)):
        tw_arr = s * float(twist_deg)
    else:
        tw_seq = np.asarray(twist_deg, dtype=np.float64).ravel()
        if len(tw_seq) == m:
            tw_arr = tw_seq
        else:
            src_s = np.linspace(0.0, 1.0, len(tw_seq))
            tw_arr = np.interp(s, src_s, tw_seq)

    # Compute unit tangents
    tangents = np.zeros_like(pts)
    for i in range(m):
        if i == 0:
            t = pts[1] - pts[0]
        elif i == m - 1:
            t = pts[-1] - pts[-2]
        else:
            t = pts[i + 1] - pts[i - 1]
        ln = float(np.linalg.norm(t))
        tangents[i] = t / ln if ln > 1e-12 else np.array([0.0, 1.0, 0.0])

    # Initial reference normal perpendicular to tangents[0]
    ref_up = np.array([0.0, 0.0, 1.0]) if abs(tangents[0][2]) < 0.9 else np.array([1.0, 0.0, 0.0])
    side = np.cross(tangents[0], ref_up)
    side /= max(float(np.linalg.norm(side)), 1e-12)

    # Parallel transport (Bishop frame) along spine
    sides = [side]
    for i in range(1, m):
        t_prev = tangents[i - 1]
        t_cur = tangents[i]
        axis = np.cross(t_prev, t_cur)
        ax_len = float(np.linalg.norm(axis))
        if ax_len > 1e-9:
            axis /= ax_len
            ang = math.acos(max(-1.0, min(1.0, float(np.dot(t_prev, t_cur)))))
            sd = _rodrigues(sides[-1], axis, ang)
        else:
            sd = sides[-1].copy()
        sd = sd - t_cur * float(np.dot(sd, t_cur))
        sd /= max(float(np.linalg.norm(sd)), 1e-12)
        sides.append(sd)

    verts = []
    uvs = []
    for i in range(m):
        sd = _rodrigues(sides[i], tangents[i], math.radians(float(tw_arr[i])))
        w = float(w_arr[i])
        for j in range(across + 1):
            u = j / float(across)
            offset = (u - 0.5) * w
            verts.append(pts[i] + sd * offset)
            uvs.append((u, float(s[i])))

    stride = across + 1
    faces = []
    for i in range(m - 1):
        for j in range(across):
            a = i * stride + j
            b = a + 1
            c = a + stride + 1
            d = a + stride
            faces.append((a, b, c, d))

    return np.asarray(verts, dtype=np.float64), np.asarray(uvs, dtype=np.float64), faces


# ---------------------------------------------------------------------------
# Blender 5.2+ Authoring Primitives
# ---------------------------------------------------------------------------


def _link_object(obj, collection=None):
    import bpy  # noqa: PLC0415

    col = collection or bpy.context.scene.collection
    if obj.name not in col.objects:
        col.objects.link(obj)
    return obj


def _set_smooth_polygons(me, smooth=True):
    if len(me.polygons):
        me.polygons.foreach_set("use_smooth", [bool(smooth)] * len(me.polygons))


def _sync_sharp_seams_bmesh(bm, sharp_deg=30.0, mark_sharp_edges=True):
    """Ensure every dihedral edge >= sharp_deg has UV seam set (and optionally edge.smooth=False)."""
    limit = math.radians(float(sharp_deg))
    sharp_count = 0
    for e in bm.edges:
        is_sharp = not e.smooth
        if not is_sharp and len(e.link_faces) == 2:
            if e.calc_face_angle(0.0) >= limit:
                is_sharp = True
        if is_sharp:
            sharp_count += 1
            e.seam = True
            if mark_sharp_edges:
                e.smooth = False
    return sharp_count


def _apply_evaluated_mesh(obj):
    """Evaluate obj's modifier stack via depsgraph and bake back into obj.data cleanly."""
    import bpy  # noqa: PLC0415

    dg = bpy.context.evaluated_depsgraph_get()
    dg.update()
    eval_obj = obj.evaluated_get(dg)
    new_me = bpy.data.meshes.new_from_object(eval_obj)
    old_me = obj.data
    obj.modifiers.clear()
    obj.data = new_me
    new_me.name = old_me.name
    if old_me.users == 0:
        bpy.data.meshes.remove(old_me)
    return obj


def patch_loft(name, sections, closed_u=False, closed_v=False, subdiv_levels=0, collection=None):
    """Build a clean 100%-quad lofted surface across multi-section profile curves.

    Parameters
    ----------
    name : str
        Name of the created Blender object and mesh.
    sections : Sequence[Sequence[tuple[float, float, float]]]
        M >= 2 profile curves, each with N >= 2 3D points. If sections have differing point counts,
        they are arc-length resampled to the maximum count across sections.
    closed_u : bool
        Close each profile curve into a ring (e.g., helmet, hull, fuselage, grip).
    closed_v : bool
        Close the last profile curve back to the first (torus / continuous loop).
    subdiv_levels : int
        Optional Catmull-Clark subdivision levels (0..4) evaluated cleanly into the quad mesh.
    """
    import bmesh  # noqa: PLC0415
    import bpy  # noqa: PLC0415

    if len(sections) < 2:
        raise ValueError("patch_loft requires at least 2 profile sections")
    parsed = [np.asarray(sec, dtype=np.float64) for sec in sections]
    for idx, sec in enumerate(parsed):
        if sec.ndim != 2 or sec.shape[1] != 3 or len(sec) < 2:
            raise ValueError(f"Section {idx} must have shape (N, 3) with N >= 2")

    n_u = max(len(sec) for sec in parsed)
    if closed_u and n_u < 3:
        raise ValueError("closed_u=True requires at least 3 points per section")
    if closed_v and len(parsed) < 3:
        raise ValueError("closed_v=True requires at least 3 sections")

    uniform = [
        sec if len(sec) == n_u else resample_polyline(sec, n_u, closed=bool(closed_u))
        for sec in parsed
    ]
    n_v = len(uniform)

    bm = bmesh.new()
    uv_layer = bm.loops.layers.uv.new("UVMap")

    grid_verts = []
    for i in range(n_v):
        row = [bm.verts.new(tuple(uniform[i][j])) for j in range(n_u)]
        grid_verts.append(row)
    bm.verts.ensure_lookup_table()

    v_steps = n_v if closed_v else (n_v - 1)
    u_steps = n_u if closed_u else (n_u - 1)
    u_denom = float(u_steps)
    v_denom = float(v_steps)

    for i in range(v_steps):
        i_next = (i + 1) % n_v
        v0 = i / v_denom
        v1 = (i + 1) / v_denom
        for j in range(u_steps):
            j_next = (j + 1) % n_u
            u0 = j / u_denom
            u1 = (j + 1) / u_denom
            v_a = grid_verts[i][j]
            v_b = grid_verts[i][j_next]
            v_c = grid_verts[i_next][j_next]
            v_d = grid_verts[i_next][j]
            try:
                f = bm.faces.new((v_a, v_b, v_c, v_d))
            except ValueError:
                continue
            f.smooth = True
            uvs = ((u0, v0), (u1, v0), (u1, v1), (u0, v1))
            for loop, uv in zip(f.loops, uvs):
                loop[uv_layer].uv = uv

    # Mark UV seam along periodic wrap lines so UVs never fold across 0..1.
    bm.edges.ensure_lookup_table()
    if closed_u:
        for i in range(v_steps):
            i_next = (i + 1) % n_v
            e = bm.edges.get((grid_verts[i][0], grid_verts[i_next][0]))
            if e is not None:
                e.seam = True
    if closed_v:
        for j in range(u_steps):
            j_next = (j + 1) % n_u
            e = bm.edges.get((grid_verts[0][j], grid_verts[0][j_next]))
            if e is not None:
                e.seam = True

    bmesh.ops.recalc_face_normals(bm, faces=bm.faces)
    bm.normal_update()

    # For closed rings whose centroid lies inside, ensure normals point outward away from centroid.
    if closed_u and len(bm.faces):
        center = np.mean([np.array(v.co) for v in bm.verts], axis=0)
        dots = [
            float(np.dot(np.array(f.calc_center_median()) - center, np.array(f.normal)))
            for f in bm.faces
        ]
        if sum(dots) < 0.0:
            bmesh.ops.reverse_faces(bm, faces=bm.faces)
            bm.normal_update()

    _sync_sharp_seams_bmesh(bm, sharp_deg=30.0, mark_sharp_edges=False)

    me = bpy.data.meshes.new(name)
    bm.to_mesh(me)
    bm.free()
    _set_smooth_polygons(me, True)
    me.update()

    obj = bpy.data.objects.new(name, me)
    _link_object(obj, collection=collection)

    lvl = int(subdiv_levels or 0)
    if lvl > 0:
        if lvl > 4:
            raise ValueError(f"subdiv_levels must be 0..4, got {lvl}")
        mod = obj.modifiers.new("Subsurf", "SUBSURF")
        mod.levels = lvl
        mod.render_levels = lvl
        mod.subdivision_type = "CATMULL_CLARK"
        if hasattr(mod, "use_limit_surface"):
            mod.use_limit_surface = False
        _apply_evaluated_mesh(obj)
        _set_smooth_polygons(obj.data, True)
        # Re-sync sharp seams after subdivision if any edges remain steep.
        bm2 = bmesh.new()
        bm2.from_mesh(obj.data)
        _sync_sharp_seams_bmesh(bm2, sharp_deg=30.0, mark_sharp_edges=False)
        bm2.to_mesh(obj.data)
        bm2.free()
        obj.data.update()

    return obj


def _uv_lookup_on_guide(guide_obj, uv_pts_2d):
    """Map 2D (u, v) points onto `guide_obj` world-space surface using its active UV layer.

    Falls back to spherical/bounding-box projection if a UV point lies outside UV islands or
    `guide_obj` has no UV layer.
    """
    from mathutils import Vector  # noqa: PLC0415
    from mathutils.geometry import barycentric_transform, intersect_point_tri_2d  # noqa: PLC0415

    me = guide_obj.data
    mw = guide_obj.matrix_world
    uv_layer = me.uv_layers.active
    tris_uv = []
    if uv_layer is not None:
        me.calc_loop_triangles()
        uv_data = uv_layer.data
        verts = me.vertices
        for lt in me.loop_triangles:
            u0 = uv_data[lt.loops[0]].uv.to_3d()
            u1 = uv_data[lt.loops[1]].uv.to_3d()
            u2 = uv_data[lt.loops[2]].uv.to_3d()
            # Skip degenerate UV triangles
            if ((u1 - u0).cross(u2 - u0)).length <= 1e-12:
                continue
            p0 = mw @ verts[lt.vertices[0]].co
            p1 = mw @ verts[lt.vertices[1]].co
            p2 = mw @ verts[lt.vertices[2]].co
            umin = min(u0.x, u1.x, u2.x)
            umax = max(u0.x, u1.x, u2.x)
            vmin = min(u0.y, u1.y, u2.y)
            vmax = max(u0.y, u1.y, u2.y)
            tris_uv.append((umin, umax, vmin, vmax, u0, u1, u2, p0, p1, p2))

    # Bounding sphere fallback for UV points outside UV islands
    corners = [mw @ Vector(c) for c in guide_obj.bound_box]
    lo = Vector((min(c.x for c in corners), min(c.y for c in corners), min(c.z for c in corners)))
    hi = Vector((max(c.x for c in corners), max(c.y for c in corners), max(c.z for c in corners)))
    center = 0.5 * (lo + hi)
    radius = max((hi - lo).length * 0.6, 1e-3)

    out = []
    for uv in uv_pts_2d:
        u, v = float(uv[0]), float(uv[1])
        q2 = Vector((u, v))
        hit = None
        for umin, umax, vmin, vmax, u0, u1, u2, p0, p1, p2 in tris_uv:
            if u < umin - 1e-5 or u > umax + 1e-5 or v < vmin - 1e-5 or v > vmax + 1e-5:
                continue
            if intersect_point_tri_2d(q2, u0.to_2d(), u1.to_2d(), u2.to_2d()):
                hit = barycentric_transform(Vector((u, v, 0.0)), u0, u1, u2, p0, p1, p2)
                break
        if hit is None:
            # Map (u, v) in [0, 1]^2 to upper-front dome sphere point, then nearest-surface snap.
            az = (u - 0.5) * math.pi
            el = (v - 0.5) * math.pi * 0.85
            direction = Vector((math.sin(az) * math.cos(el), -math.cos(az) * math.cos(el), math.sin(el)))
            hit = center + direction * radius
        out.append(np.array([hit.x, hit.y, hit.z], dtype=np.float64))
    return np.asarray(out, dtype=np.float64)


def _project_points_to_bvh(bvh, pts_world):
    """Project an (N, 3) array of world-space points onto a BVHTree, returning `(pos, normals)`."""
    from mathutils import Vector  # noqa: PLC0415

    proj = np.empty_like(pts_world)
    nrms = np.empty_like(pts_world)
    for idx, p in enumerate(pts_world):
        loc, nrm, _face_idx, _dist = bvh.find_nearest(Vector((float(p[0]), float(p[1]), float(p[2]))))
        if loc is not None:
            proj[idx] = (loc.x, loc.y, loc.z)
            nrms[idx] = (nrm.x, nrm.y, nrm.z)
        else:
            proj[idx] = p
            nrms[idx] = (0.0, 0.0, 1.0)
    return proj, nrms


def _relax_grid_on_bvh(grid_3d, bvh, iterations=3):
    """Tangential Laplacian relaxation on interior grid vertices with BVH surface re-projection."""
    nv_p1, nu_p1, _ = grid_3d.shape
    g = grid_3d.copy()
    for _ in range(int(iterations)):
        nxt = g.copy()
        for j in range(1, nv_p1 - 1):
            for i in range(1, nu_p1 - 1):
                avg = 0.25 * (g[j - 1, i] + g[j + 1, i] + g[j, i - 1] + g[j, i + 1])
                nxt[j, i] = 0.5 * g[j, i] + 0.5 * avg
        flat, _ = _project_points_to_bvh(bvh, nxt.reshape(-1, 3))
        g = flat.reshape(nv_p1, nu_p1, 3)
    return g


def panel_on_guide_shell(
    name,
    guide_obj,
    outline_3d_or_uv,
    thickness_mm=3.0,
    bevel_mm=0.6,
    unit_scale="studs",
    gap_mm=0.5,
    grid_res=8,
    collection=None,
):
    """Project clean 100%-quad panel topology onto a smooth guide shell with crisp panel gaps.

    Parameters
    ----------
    name : str
        Name of the created panel object.
    guide_obj : bpy.types.Object
        Smooth guide surface mesh (helmet dome, armor chest, vehicle body shell).
    outline_3d_or_uv : Sequence
        Either:
          - A 2D UV rectangle `((u0, v0), (u1, v1))`
          - A list of N >= 3 2D `(u, v)` vertices in UV space
          - A list of N >= 3 3D `(x, y, z)` vertices on or near `guide_obj`
    thickness_mm : float
        Outward shell thickness in millimetres.
    bevel_mm : float
        Perimeter holding/chamfer bevel width in millimetres (clamped safely to <= 35% of thickness).
    unit_scale : str | float
        Scene unit scale (`"studs"`, `"meters"`, `"mm"`, or `mm_per_unit`).
    gap_mm : float
        Panel gap clearance in millimetres; the outline is inset inward by `0.5 * gap_mm` along the
        guide surface so neighboring panels meeting at a shared seam curve retain a uniform gap.
    grid_res : int
        Structured quad grid density per panel side (minimum 2).
    """
    import bmesh  # noqa: PLC0415
    import bpy  # noqa: PLC0415
    from mathutils import Vector  # noqa: PLC0415
    from mathutils.bvhtree import BVHTree  # noqa: PLC0415

    if guide_obj is None or guide_obj.type != "MESH":
        raise ValueError("guide_obj must be a Blender MESH object")

    thickness_u = max(mm_to_units(thickness_mm, unit_scale), 1e-5)
    bevel_u = max(0.0, mm_to_units(bevel_mm, unit_scale))
    gap_u = max(0.0, mm_to_units(gap_mm, unit_scale))
    res = max(2, int(grid_res))

    # Build world-space BVHTree of evaluated guide shell.
    dg = bpy.context.evaluated_depsgraph_get()
    dg.update()
    eval_guide = guide_obj.evaluated_get(dg)
    bm_guide = bmesh.new()
    bm_guide.from_mesh(eval_guide.to_mesh())
    bmesh.ops.transform(bm_guide, matrix=guide_obj.matrix_world, verts=bm_guide.verts)
    bm_guide.normal_update()
    bvh = BVHTree.FromBMesh(bm_guide)
    bm_guide.free()
    eval_guide.to_mesh_clear()

    raw = np.asarray(outline_3d_or_uv, dtype=np.float64)
    if raw.ndim != 2 or raw.shape[1] not in (2, 3):
        raise ValueError("outline_3d_or_uv must be an (N, 2) UV sequence or (N, 3) 3D sequence")

    is_uv = raw.shape[1] == 2
    if is_uv:
        if len(raw) == 2:
            # Rect shorthand: ((u0, v0), (u1, v1))
            u0, v0 = float(min(raw[0, 0], raw[1, 0])), float(min(raw[0, 1], raw[1, 1]))
            u1, v1 = float(max(raw[0, 0], raw[1, 0])), float(max(raw[0, 1], raw[1, 1]))
            outline_2d = np.array([(u0, v0), (u1, v0), (u1, v1), (u0, v1)], dtype=np.float64)
        else:
            outline_2d = raw.copy()

        # Estimate UV-to-world scale so `gap_mm` insets accurately in world units.
        probe_3d = _uv_lookup_on_guide(guide_obj, outline_2d)
        uv_perim = float(np.sum(np.linalg.norm(np.diff(np.vstack([outline_2d, outline_2d[0:1]]), axis=0), axis=1)))
        w_perim = float(np.sum(np.linalg.norm(np.diff(np.vstack([probe_3d, probe_3d[0:1]]), axis=0), axis=1)))
        uv_per_unit = uv_perim / max(w_perim, 1e-6)
        inset_uv = 0.5 * gap_u * uv_per_unit
        inset_outline_2d = _inset_polygon_2d(outline_2d, inset_uv)
        grid_2d, grid_uv, quad_faces = coons_quad_grid(inset_outline_2d, nu=res, nv=res)
        pts_init = _uv_lookup_on_guide(guide_obj, grid_2d.reshape(-1, 2))
        pts_proj, nrms_proj = _project_points_to_bvh(bvh, pts_init)
        grid_3d = pts_proj.reshape(res + 1, res + 1, 3)
    else:
        if len(raw) < 3:
            raise ValueError("3D outline requires at least 3 points")
        # Project to local tangent plane for clean 2D inset by 0.5 * gap_u.
        origin = raw.mean(axis=0)
        centered = raw - origin
        _u_s, _s_s, vt = np.linalg.svd(centered, full_matrices=False)
        basis_u, basis_v = vt[0], vt[1]
        pts2 = np.stack([centered @ basis_u, centered @ basis_v], axis=1)
        pts2_in = _inset_polygon_2d(pts2, 0.5 * gap_u)
        outline_3d_in = origin + pts2_in[:, 0:1] * basis_u + pts2_in[:, 1:2] * basis_v
        grid_raw, grid_uv, quad_faces = coons_quad_grid(outline_3d_in, nu=res, nv=res)
        pts_proj, nrms_proj = _project_points_to_bvh(bvh, grid_raw.reshape(-1, 3))
        grid_3d = pts_proj.reshape(res + 1, res + 1, 3)

    # Relax interior grid vertices tangentially onto the guide shell for uniform distortion-free quads.
    grid_3d = _relax_grid_on_bvh(grid_3d, bvh, iterations=3)
    flat_pts, flat_nrms = _project_points_to_bvh(bvh, grid_3d.reshape(-1, 3))

    # Build base skin mesh in bmesh with guaranteed outward winding matching guide normals.
    bm = bmesh.new()
    uv_layer = bm.loops.layers.uv.new("UVMap")
    bm_verts = [bm.verts.new(tuple(p)) for p in flat_pts]
    bm.verts.ensure_lookup_table()
    flat_uv = grid_uv.reshape(-1, 2)

    for a, b, c, d in quad_faces:
        f = bm.faces.new((bm_verts[a], bm_verts[b], bm_verts[c], bm_verts[d]))
        f.smooth = True
        for loop, vid in zip(f.loops, (a, b, c, d)):
            loop[uv_layer].uv = (float(flat_uv[vid, 0]), float(flat_uv[vid, 1]))

    bmesh.ops.recalc_face_normals(bm, faces=bm.faces)
    bm.normal_update()

    # Check face normals against guide surface normals; flip if pointing inward.
    align = 0.0
    for f in bm.faces:
        c = f.calc_center_median()
        _loc, gn, _fi, _dist = bvh.find_nearest(c)
        if gn is not None:
            align += float(f.normal.dot(gn))
    if align < 0.0:
        bmesh.ops.reverse_faces(bm, faces=bm.faces)
        bm.normal_update()

    # Small micro-lift off the guide shell to guarantee zero z-fighting with guide surface.
    micro_lift = min(thickness_u * 0.05, max(gap_u * 0.15, 1e-5))
    for v, n in zip(bm.verts, flat_nrms):
        v.co += Vector((float(n[0]), float(n[1]), float(n[2]))) * micro_lift

    me = bpy.data.meshes.new(name)
    bm.to_mesh(me)
    bm.free()
    _set_smooth_polygons(me, True)
    me.update()

    obj = bpy.data.objects.new(name, me)
    _link_object(obj, collection=collection)

    # 1. Solidify outward to create clean watertight all-quad armor thickness.
    sol = obj.modifiers.new("Solidify", "SOLIDIFY")
    sol.thickness = thickness_u
    sol.offset = 1.0
    sol.use_even_offset = True
    sol.use_rim = True
    sol.use_rim_only = False
    _apply_evaluated_mesh(obj)

    # 2. Insert perimeter holding/chamfer bevels (clamped safely to avoid overlap or slivers).
    if bevel_u > 1e-6:
        safe_bevel = min(bevel_u, thickness_u * 0.35)
        bev = obj.modifiers.new("HoldingBevel", "BEVEL")
        bev.offset_type = "OFFSET"
        bev.width = safe_bevel
        bev.segments = 2
        bev.profile = 0.72
        bev.limit_method = "ANGLE"
        bev.angle_limit = math.radians(35.0)
        bev.use_clamp_overlap = True
        bev.miter_outer = "MITER_SHARP"
        bev.harden_normals = False
        _apply_evaluated_mesh(obj)

    # 3. Ensure consistent outward normals, zero n-gons, smooth shading, and 100% sharp<->UV seam sync.
    bm_fin = bmesh.new()
    bm_fin.from_mesh(obj.data)
    ngons = [f for f in bm_fin.faces if len(f.verts) > 4]
    if ngons:
        tri_res = bmesh.ops.triangulate(bm_fin, faces=ngons, quad_method="BEAUTY", ngon_method="BEAUTY")
        new_tris = [f for f in tri_res.get("faces", []) if f.is_valid]
        if new_tris:
            bmesh.ops.join_triangles(
                bm_fin,
                faces=new_tris,
                cmp_seam=True,
                cmp_sharp=True,
                cmp_uvs=True,
                cmp_materials=True,
                angle_face_threshold=math.radians(35.0),
                angle_shape_threshold=math.radians(145.0),
            )
    bmesh.ops.recalc_face_normals(bm_fin, faces=bm_fin.faces)
    bm_fin.normal_update()
    for f in bm_fin.faces:
        f.smooth = True
    # Mark UV seams on all dihedral edges >= 28 deg so topo_audit sharp_seam_sync == 1.0.
    _sync_sharp_seams_bmesh(bm_fin, sharp_deg=28.0, mark_sharp_edges=False)
    # Mark explicit sharp crease only on truly crisp edges (>= 55 deg, e.g. when bevel_mm == 0).
    for e in bm_fin.edges:
        if len(e.link_faces) == 2 and e.calc_face_angle(0.0) >= math.radians(55.0):
            e.smooth = False
            e.seam = True
    bm_fin.to_mesh(obj.data)
    bm_fin.free()
    _set_smooth_polygons(obj.data, True)
    obj.data.update()

    # 4. Keep WeightedNormal(keep_sharp=True) on the modifier stack for zero shading ripples
    #    across curved panel faces and narrow holding bevel strips (Blender 5.2 safe).
    wn = obj.modifiers.new("WeightedNormal", "WEIGHTED_NORMAL")
    wn.mode = "FACE_AREA"
    wn.weight = 50
    wn.keep_sharp = True

    return obj


def tapered_ribbon(name, spine_pts, widths, twist_deg=None, across=2, collection=None):
    """Build a clean 100%-quad edge-flow ribbon/strap/trim strip along a 3D curve with UVs."""
    import bmesh  # noqa: PLC0415
    import bpy  # noqa: PLC0415

    verts, uvs, faces = ribbon_geometry(spine_pts, widths, twist_deg=twist_deg, across=across)

    bm = bmesh.new()
    uv_layer = bm.loops.layers.uv.new("UVMap")
    bm_verts = [bm.verts.new(tuple(p)) for p in verts]
    bm.verts.ensure_lookup_table()

    for a, b, c, d in faces:
        f = bm.faces.new((bm_verts[a], bm_verts[b], bm_verts[c], bm_verts[d]))
        f.smooth = True
        for loop, vid in zip(f.loops, (a, b, c, d)):
            loop[uv_layer].uv = (float(uvs[vid, 0]), float(uvs[vid, 1]))

    bmesh.ops.recalc_face_normals(bm, faces=bm.faces)
    bm.normal_update()
    _sync_sharp_seams_bmesh(bm, sharp_deg=30.0, mark_sharp_edges=False)

    me = bpy.data.meshes.new(name)
    bm.to_mesh(me)
    bm.free()
    _set_smooth_polygons(me, True)
    me.update()

    obj = bpy.data.objects.new(name, me)
    _link_object(obj, collection=collection)
    return obj


def insert_holding_loops(obj, angle_deg=35.0, offset_mm=1.2, unit_scale="studs"):
    """Insert real 2-segment `profile=1.0` holding/support bevel loops around sharp edges.

    Replaces crease-only SubD shortcuts with real quad support loops on both sides of sharp edges
    so Catmull-Clark subdivision holds crisp industrial corners without shading pinches or n-gons.
    """
    import bmesh  # noqa: PLC0415

    if obj is None or obj.type != "MESH":
        raise ValueError("insert_holding_loops requires a Blender MESH object")

    offset_u = mm_to_units(offset_mm, unit_scale)
    if offset_u <= 0.0:
        raise ValueError(f"offset_mm must be > 0, got {offset_mm!r}")

    bm = bmesh.new()
    bm.from_mesh(obj.data)
    bm.edges.ensure_lookup_table()
    before_faces = len(bm.faces)
    limit_rad = math.radians(float(angle_deg))

    sharp_edges = [
        e for e in bm.edges
        if len(e.link_faces) == 2 and (not e.smooth or e.calc_face_angle(0.0) >= limit_rad)
    ]
    sharp_count = len(sharp_edges)
    bm.free()

    if sharp_count > 0:
        bev = obj.modifiers.new("_HoldingLoops", "BEVEL")
        bev.offset_type = "OFFSET"
        bev.width = offset_u
        bev.segments = 2
        bev.profile = 1.0
        bev.limit_method = "ANGLE"
        bev.angle_limit = limit_rad
        bev.use_clamp_overlap = True
        bev.miter_outer = "MITER_SHARP"
        bev.harden_normals = False
        _apply_evaluated_mesh(obj)

    bm_after = bmesh.new()
    bm_after.from_mesh(obj.data)
    bmesh.ops.recalc_face_normals(bm_after, faces=bm_after.faces)
    bm_after.normal_update()
    for f in bm_after.faces:
        f.smooth = True
    _sync_sharp_seams_bmesh(bm_after, sharp_deg=min(30.0, float(angle_deg)), mark_sharp_edges=False)

    after_faces = len(bm_after.faces)
    quads = sum(1 for f in bm_after.faces if len(f.verts) == 4)
    tris = sum(1 for f in bm_after.faces if len(f.verts) == 3)
    ngons = sum(1 for f in bm_after.faces if len(f.verts) > 4)

    bm_after.to_mesh(obj.data)
    bm_after.free()
    _set_smooth_polygons(obj.data, True)
    obj.data.update()

    return {
        "sharp_edges_found": int(sharp_count),
        "angle_deg": float(angle_deg),
        "offset_mm": float(offset_mm),
        "offset_units": round(float(offset_u), 6),
        "segments": 2,
        "profile": 1.0,
        "before_faces": int(before_faces),
        "after_faces": int(after_faces),
        "quads": int(quads),
        "tris": int(tris),
        "ngons": int(ngons),
        "quad_rate": round(quads / max(after_faces, 1), 6),
    }
