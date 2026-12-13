"""topo_cards.py — Low-overdraw foliage, hair, feather, and cloth-fringe alpha-card builder (Phase 3.4).

Complements `rbx_card.py` (flow-ribbon hair cards) with alpha-mask-driven card trimming,
tri-fan-free curved card geometry with wind-weight vertex gradients, and radial/proxy-volume
normal transfer so foliage and hair clusters shade as cohesive 3D volumes instead of flat cutouts:

  - `tight_trim_alpha_hull(alpha_mask, max_verts=8, pad_px=2) -> list[tuple[float, float]]`
      Pure-numpy optimal enclosing convex polygon cutter that trims transparent corners to reduce
      GPU alpha overdraw by 40–60% without clipping opaque pixels.
  - `overdraw_metrics(alpha_mask, polygon_uv, threshold=0.05) -> dict`
      Measures opaque coverage, full-quad vs trimmed overdraw area, and overdraw reduction %.
  - `build_curved_card(name, polygon_uv, width=0.3, height=0.5, bend_deg=25.0, twist_deg=10.0,
                       wind_gradient=True) -> bpy.types.Object`
      Builds a tightly trimmed, tri-fan-free, quad-strip curved card mesh with UVs and a
      `wind_weight` vertex color gradient (0.0 at root -> 1.0 at tip).
  - `transfer_radial_normals(card_objs, center=None, mode="SPHERE") -> dict`
      Applies smooth radial/proxy-volume custom split normals (Blender 5.2 API, no `use_auto_smooth`)
      onto card clusters for unified volumetric shading.

Pure-numpy functions (`tight_trim_alpha_hull`, `overdraw_metrics`, `polygon_area_2d`,
`slice_card_mesh_data`) run without Blender on any CPU machine.
"""

import math

import numpy as np


def _normalize_alpha(alpha_mask):
    """Return a 2D float64 alpha image in [0, 1] from (H, W) or (H, W, 4) array."""
    arr = np.asarray(alpha_mask)
    if arr.ndim == 3:
        if arr.shape[2] >= 4:
            arr = arr[:, :, 3]
        elif arr.shape[2] == 1:
            arr = arr[:, :, 0]
        else:
            raise ValueError(f"Expected (H, W) or (H, W, 4) alpha mask, got shape {arr.shape}")
    elif arr.ndim != 2:
        raise ValueError(f"Expected 2D or 3D alpha mask, got shape {arr.shape}")

    arr = arr.astype(np.float64, copy=False)
    if arr.size == 0:
        raise ValueError("alpha_mask cannot be empty")
    if float(arr.max()) > 1.0:
        arr = arr / 255.0
    return np.clip(arr, 0.0, 1.0)


def polygon_area_2d(pts):
    """Unsigned area of a simple 2D polygon."""
    p = np.asarray(pts, dtype=np.float64)
    if len(p) < 3:
        return 0.0
    x = p[:, 0]
    y = p[:, 1]
    return 0.5 * abs(float(np.sum(x * np.roll(y, -1) - np.roll(x, -1) * y)))


def _cross2(o, a, b):
    return (a[0] - o[0]) * (b[1] - o[1]) - (a[1] - o[1]) * (b[0] - o[0])


def _convex_hull_2d(points):
    """Andrew's monotone chain 2D convex hull -> CCW array of vertices."""
    pts = np.asarray(points, dtype=np.float64)
    if len(pts) <= 1:
        return pts.copy()

    # Lexicographical sort by (x, y) and deduplicate
    order = np.lexsort((pts[:, 1], pts[:, 0]))
    pts = pts[order]
    keep = np.ones(len(pts), dtype=bool)
    keep[1:] = np.any(np.abs(pts[1:] - pts[:-1]) > 1e-9, axis=1)
    pts = pts[keep]
    if len(pts) <= 2:
        return pts.copy()

    lower = []
    for p in pts:
        while len(lower) >= 2 and _cross2(lower[-2], lower[-1], p) <= 1e-12:
            lower.pop()
        lower.append(p)

    upper = []
    for p in pts[::-1]:
        while len(upper) >= 2 and _cross2(upper[-2], upper[-1], p) <= 1e-12:
            upper.pop()
        upper.append(p)

    hull = lower[:-1] + upper[:-1]
    return np.asarray(hull, dtype=np.float64)


def _clip_polygon_to_box(poly, xmin, ymin, xmax, ymax):
    """Sutherland-Hodgman clip of a CCW 2D polygon against an axis-aligned rectangle."""
    pts = [np.asarray(p, dtype=np.float64) for p in poly]
    if not pts:
        return np.zeros((0, 2), dtype=np.float64)

    def _clip_half(ring, inside_fn, intersect_fn):
        if not ring:
            return []
        out = []
        s = ring[-1]
        s_in = inside_fn(s)
        for e in ring:
            e_in = inside_fn(e)
            if e_in:
                if not s_in:
                    out.append(intersect_fn(s, e))
                out.append(e)
            elif s_in:
                out.append(intersect_fn(s, e))
            s, s_in = e, e_in
        return out

    def _ix_x(a, b, xval):
        dx = b[0] - a[0]
        t = (xval - a[0]) / dx if abs(dx) > 1e-12 else 0.0
        return np.array([xval, a[1] + t * (b[1] - a[1])], dtype=np.float64)

    def _ix_y(a, b, yval):
        dy = b[1] - a[1]
        t = (yval - a[1]) / dy if abs(dy) > 1e-12 else 0.0
        return np.array([a[0] + t * (b[0] - a[0]), yval], dtype=np.float64)

    pts = _clip_half(pts, lambda p: p[0] >= xmin, lambda a, b: _ix_x(a, b, xmin))
    pts = _clip_half(pts, lambda p: p[0] <= xmax, lambda a, b: _ix_x(a, b, xmax))
    pts = _clip_half(pts, lambda p: p[1] >= ymin, lambda a, b: _ix_y(a, b, ymin))
    pts = _clip_half(pts, lambda p: p[1] <= ymax, lambda a, b: _ix_y(a, b, ymax))
    if not pts:
        return np.zeros((0, 2), dtype=np.float64)
    return _convex_hull_2d(np.asarray(pts, dtype=np.float64))


def _pad_convex_hull(hull, pad_px, width, height):
    """Expand a CCW convex hull outward by `pad_px` pixels using half-plane offsets."""
    n = len(hull)
    if n < 3 or pad_px <= 0.0:
        return _clip_polygon_to_box(hull, 0.0, 0.0, float(width), float(height))

    # Build shifted lines (p_i + pad * n_out, dir e_i)
    lines = []
    for i in range(n):
        a = hull[i]
        b = hull[(i + 1) % n]
        e = b - a
        ln = float(np.linalg.norm(e))
        if ln <= 1e-12:
            continue
        e /= ln
        # For CCW hull, outward normal is (e_y, -e_x).
        n_out = np.array([e[1], -e[0]], dtype=np.float64)
        lines.append((a + n_out * float(pad_px), e))

    if len(lines) < 3:
        return _clip_polygon_to_box(hull, 0.0, 0.0, float(width), float(height))

    # Intersect consecutive shifted edge lines; bevel very sharp spikes naturally via box clip.
    padded = []
    m = len(lines)
    for i in range(m):
        p0, d0 = lines[(i - 1) % m]
        p1, d1 = lines[i]
        det = d0[0] * d1[1] - d0[1] * d1[0]
        if abs(det) <= 1e-9:
            padded.append(0.5 * (p0 + p1))
        else:
            diff = p1 - p0
            t = (diff[0] * d1[1] - diff[1] * d1[0]) / det
            ix = p0 + t * d0
            # Guard against extreme acute miter spikes by capping extension to 2.5 * pad_px.
            orig = hull[i % len(hull)]
            delta = ix - orig
            dist = float(np.linalg.norm(delta))
            max_ext = float(pad_px) * 2.5
            if dist > max_ext and dist > 1e-12:
                ix = orig + delta * (max_ext / dist)
            padded.append(ix)

    return _clip_polygon_to_box(np.asarray(padded, dtype=np.float64), 0.0, 0.0, float(width), float(height))


def _line_intersect_2d(p0, p1, p2, p3):
    """Intersection of infinite lines (p0->p1) and (p2->p3), or None if parallel."""
    d1 = p1 - p0
    d2 = p3 - p2
    det = d1[0] * d2[1] - d1[1] * d2[0]
    if abs(det) <= 1e-10:
        return None
    diff = p2 - p0
    t = (diff[0] * d2[1] - diff[1] * d2[0]) / det
    return p0 + t * d1


def _reduce_enclosing_convex_hull(hull, max_verts, width, height):
    """Reduce a CCW convex polygon to <= `max_verts` via minimum-added-area enclosing edge collapse.

    Removing edge `(v_i, v_{i+1})` extends its neighbors `(v_{i-1} -> v_i)` and
    `(v_{i+2} -> v_{i+1})` to their outer intersection `P`, strictly enclosing the original hull
    while adding minimal transparent overdraw.
    """
    pts = [np.asarray(p, dtype=np.float64) for p in hull]
    max_v = max(3, int(max_verts))
    box_area = max(float(width) * float(height), 1.0)

    while len(pts) > max_v:
        n = len(pts)
        best_idx = None
        best_pt = None
        best_cost = float("inf")

        for i in range(n):
            p_prev = pts[(i - 1) % n]
            v_i = pts[i]
            v_next = pts[(i + 1) % n]
            p_after = pts[(i + 2) % n]

            ix = _line_intersect_2d(p_prev, v_i, p_after, v_next)
            if ix is None:
                continue

            # Ensure `ix` lies strictly outside edge (v_i -> v_next) for CCW hull: cross(v_i, v_next, ix) < 0.
            tri_signed = _cross2(v_i, v_next, ix)
            if tri_signed >= -1e-9:
                continue

            added_area = 0.5 * abs(tri_signed)
            # Soft penalty if intersection extends outside image bounds (it will be clamped later).
            overshoot = (
                max(0.0, -ix[0]) + max(0.0, ix[0] - width)
                + max(0.0, -ix[1]) + max(0.0, ix[1] - height)
            )
            cost = added_area + overshoot * math.sqrt(box_area) * 0.25
            if cost < best_cost:
                best_cost = cost
                best_idx = i
                best_pt = ix

        if best_idx is None:
            # Fallback: drop vertex with smallest interior triangle if all neighbor pairs are parallel.
            areas = [
                abs(_cross2(pts[(i - 1) % n], pts[i], pts[(i + 1) % n]))
                for i in range(n)
            ]
            drop = int(np.argmin(areas))
            pts.pop(drop)
        else:
            j = (best_idx + 1) % n
            clamped = np.array(
                [max(0.0, min(float(width), best_pt[0])), max(0.0, min(float(height), best_pt[1]))],
                dtype=np.float64,
            )
            if j > best_idx:
                pts[best_idx:j + 1] = [clamped]
            else:
                # Wrap-around edge (n-1, 0)
                pts[0] = clamped
                pts.pop()

    return np.asarray(pts, dtype=np.float64)


def tight_trim_alpha_hull(alpha_mask, max_verts=8, pad_px=2, threshold=0.05):
    """Compute a tight enclosing convex UV polygon around an alpha mask's opaque silhouette.

    Parameters
    ----------
    alpha_mask : np.ndarray
        2D `(H, W)` alpha image (`0..1` float or `0..255` uint8) or 3D `(H, W, 4)` RGBA image.
    max_verts : int
        Maximum vertex count for the trimmed polygon (typically 4..8, minimum 3).
    pad_px : float
        Outward safety padding in pixels so soft alpha edges are never clipped.
    threshold : float
        Alpha cutoff (`0..1`) separating foreground from transparent background.

    Returns
    -------
    list[tuple[float, float]]
        CCW list of `(u, v)` vertices in `[0.0, 1.0]^2` where `u=0` is left, `v=0` is bottom
        (root), and `v=1` is top (tip).
    """
    alpha = _normalize_alpha(alpha_mask)
    h, w = alpha.shape
    max_v = max(3, int(max_verts))
    mask = alpha > float(threshold)

    if not np.any(mask):
        return [(0.0, 0.0), (1.0, 0.0), (1.0, 1.0), (0.0, 1.0)]

    # O(H) extreme-point extraction: only leftmost and rightmost foreground pixel per row can be on the hull.
    row_has = np.any(mask, axis=1)
    rows = np.flatnonzero(row_has)
    pts_px = []
    for r in rows:
        cols = np.flatnonzero(mask[r])
        c_lo = int(cols[0])
        c_hi = int(cols[-1])
        # Convert image row r (0=top) to UV-oriented pixel Y (0=bottom, H=top), enclosing pixel cells.
        y_bot = float(h - 1 - r)
        y_top = float(h - r)
        pts_px.append((float(c_lo), y_bot))
        pts_px.append((float(c_lo), y_top))
        pts_px.append((float(c_hi + 1), y_bot))
        pts_px.append((float(c_hi + 1), y_top))

    hull = _convex_hull_2d(np.asarray(pts_px, dtype=np.float64))
    if len(hull) < 3:
        return [(0.0, 0.0), (1.0, 0.0), (1.0, 1.0), (0.0, 1.0)]

    padded = _pad_convex_hull(hull, float(pad_px), w, h)
    reduced = _reduce_enclosing_convex_hull(padded, max_v, w, h)
    # Re-hull once in case clamping made two points collinear, while keeping <= max_v.
    reduced = _convex_hull_2d(reduced)
    if len(reduced) > max_v:
        reduced = _reduce_enclosing_convex_hull(reduced, max_v, w, h)

    uvs = [
        (round(float(np.clip(p[0] / float(w), 0.0, 1.0)), 6),
         round(float(np.clip(p[1] / float(h), 0.0, 1.0)), 6))
        for p in reduced
    ]
    return uvs


def _points_in_convex_poly_2d(pts, poly):
    """Vectorized point-in-CCW-convex-polygon test -> bool array (N,)."""
    p = np.asarray(poly, dtype=np.float64)
    n = len(p)
    inside = np.ones(len(pts), dtype=bool)
    for i in range(n):
        a = p[i]
        b = p[(i + 1) % n]
        e = b - a
        cross = e[0] * (pts[:, 1] - a[1]) - e[1] * (pts[:, 0] - a[0])
        inside &= cross >= -1e-6
    return inside


def overdraw_metrics(alpha_mask, polygon_uv, threshold=0.05):
    """Evaluate GPU alpha-overdraw savings and opaque-pixel coverage for a trimmed UV polygon."""
    alpha = _normalize_alpha(alpha_mask)
    h, w = alpha.shape
    mask = alpha > float(threshold)
    total_px = float(h * w)
    opaque_px = int(mask.sum())
    opaque_area = opaque_px / total_px

    poly_area = float(polygon_area_2d(polygon_uv))
    full_overdraw = max(0.0, 1.0 - opaque_area)
    trimmed_overdraw = max(0.0, poly_area - opaque_area)
    if full_overdraw > 1e-9:
        overdraw_reduction_pct = 100.0 * (1.0 - trimmed_overdraw / full_overdraw)
    else:
        overdraw_reduction_pct = 0.0
    area_reduction_pct = 100.0 * (1.0 - poly_area)

    # Check percentage of opaque pixel centers enclosed by polygon_uv
    if opaque_px > 0:
        rr, cc = np.nonzero(mask)
        uv_pts = np.stack([(cc + 0.5) / float(w), (h - 0.5 - rr) / float(h)], axis=1)
        covered = int(_points_in_convex_poly_2d(uv_pts, polygon_uv).sum())
        coverage_pct = 100.0 * covered / float(opaque_px)
    else:
        coverage_pct = 100.0

    return {
        "vertex_count": int(len(polygon_uv)),
        "opaque_area": round(opaque_area, 6),
        "poly_area": round(poly_area, 6),
        "full_overdraw_area": round(full_overdraw, 6),
        "trimmed_overdraw_area": round(trimmed_overdraw, 6),
        "overdraw_reduction_pct": round(overdraw_reduction_pct, 2),
        "area_reduction_pct": round(area_reduction_pct, 2),
        "opaque_coverage_pct": round(coverage_pct, 2),
    }


def _slice_convex_uv_horizontal(poly, v_val):
    """Return `(u_left, u_right)` spanning convex polygon `poly` at height `v_val`."""
    p = np.asarray(poly, dtype=np.float64)
    n = len(p)
    us = []
    eps = 1e-7
    for i in range(n):
        a = p[i]
        b = p[(i + 1) % n]
        vmin_e = min(a[1], b[1])
        vmax_e = max(a[1], b[1])
        if v_val < vmin_e - eps or v_val > vmax_e + eps:
            continue
        dy = b[1] - a[1]
        if abs(dy) <= eps:
            us.append(float(a[0]))
            us.append(float(b[0]))
        else:
            t = max(0.0, min(1.0, (v_val - a[1]) / dy))
            us.append(float(a[0] + t * (b[0] - a[0])))
    if not us:
        u_mean = float(p[:, 0].mean())
        return u_mean, u_mean
    return min(us), max(us)


def slice_card_mesh_data(polygon_uv, width=0.3, height=0.5, bend_deg=25.0, twist_deg=10.0, segments_v=4):
    """Pure-numpy tri-fan-free curved card builder from a convex UV polygon.

    Slices the convex polygon into horizontal quad strips along `v` (with single-triangle caps
    only when a tip/root narrows to a single vertex), then bends and twists smoothly along the
    vertical spine.

    Returns `(verts (N, 3), uvs (N, 2), wind_weights (N,), faces [tuple[int, ...]])`.
    """
    poly = _convex_hull_2d(np.asarray(polygon_uv, dtype=np.float64))
    if len(poly) < 3:
        raise ValueError("polygon_uv must contain at least 3 non-collinear (u, v) vertices")

    v_min = float(poly[:, 1].min())
    v_max = float(poly[:, 1].max())
    v_span = max(v_max - v_min, 1e-6)

    # Combine polygon vertex V-levels with uniform bend subdivisions so bend_deg curves smoothly.
    seg_v = max(2, int(segments_v))
    raw_vs = list(poly[:, 1].tolist()) + np.linspace(v_min, v_max, seg_v + 1).tolist()
    raw_vs.sort()
    v_levels = [raw_vs[0]]
    for v_val in raw_vs[1:]:
        if v_val - v_levels[-1] > 1e-3 * v_span:
            v_levels.append(v_val)
    if v_max - v_levels[-1] > 1e-6:
        v_levels[-1] = v_max

    # Build vertex rows: either 1 vertex (pointed tip/root) or 2 vertices (left, right).
    rows_idx = []
    uvs_list = []
    weights_list = []
    verts_list = []

    bend_rad = math.radians(float(bend_deg))
    twist_rad = math.radians(float(twist_deg))
    w_scale = float(width)
    h_scale = float(height)

    def _eval_3d(u, v):
        t = max(0.0, min(1.0, (v - v_min) / v_span))
        x_flat = (u - 0.5) * w_scale
        s_len = t * h_scale

        # Twist around local spine axis
        tw = twist_rad * t
        x_tw = x_flat * math.cos(tw)
        y_tw = x_flat * math.sin(tw)

        # Constant-curvature longitudinal arc bend in YZ plane (keeps arc length exact!)
        if abs(bend_rad) > 1e-5:
            radius = h_scale / bend_rad
            ang = bend_rad * t
            y_arc = radius * (1.0 - math.cos(ang))
            z_arc = radius * math.sin(ang)
            # Local normal along arc points in (0, -cos(ang), sin(ang))
            # Offset y_tw perpendicular to the bent spine tangent (0, sin(ang), cos(ang))
            y_pos = y_arc + y_tw * math.cos(ang)
            z_pos = z_arc - y_tw * math.sin(ang)
        else:
            y_pos = y_tw
            z_pos = s_len

        return (x_tw, y_pos, z_pos), t

    for v_val in v_levels:
        u_l, u_r = _slice_convex_uv_horizontal(poly, v_val)
        if (u_r - u_l) <= 1e-4:
            u_m = 0.5 * (u_l + u_r)
            co, t = _eval_3d(u_m, v_val)
            idx = len(verts_list)
            verts_list.append(co)
            uvs_list.append((u_m, v_val))
            weights_list.append(t)
            rows_idx.append((idx,))
        else:
            co_l, t_l = _eval_3d(u_l, v_val)
            co_r, t_r = _eval_3d(u_r, v_val)
            idx_l = len(verts_list)
            verts_list.append(co_l)
            uvs_list.append((u_l, v_val))
            weights_list.append(t_l)
            idx_r = len(verts_list)
            verts_list.append(co_r)
            uvs_list.append((u_r, v_val))
            weights_list.append(t_r)
            rows_idx.append((idx_l, idx_r))

    # Stitch consecutive rows into clean quads (or single end-cap triangles at pointed tips/roots).
    faces = []
    for k in range(len(rows_idx) - 1):
        r0 = rows_idx[k]
        r1 = rows_idx[k + 1]
        if len(r0) == 2 and len(r1) == 2:
            faces.append((r0[0], r0[1], r1[1], r1[0]))
        elif len(r0) == 1 and len(r1) == 2:
            faces.append((r0[0], r1[1], r1[0]))
        elif len(r0) == 2 and len(r1) == 1:
            faces.append((r0[0], r0[1], r1[0]))

    return (
        np.asarray(verts_list, dtype=np.float64),
        np.asarray(uvs_list, dtype=np.float64),
        np.asarray(weights_list, dtype=np.float64),
        faces,
    )


# ---------------------------------------------------------------------------
# Blender 5.2+ Card & Radial Normal Functions
# ---------------------------------------------------------------------------


def build_curved_card(
    name,
    polygon_uv,
    width=0.3,
    height=0.5,
    bend_deg=25.0,
    twist_deg=10.0,
    wind_gradient=True,
    segments_v=4,
    collection=None,
):
    """Build a tightly trimmed curved quad/tri-fan-free alpha card mesh in Blender.

    Attaches `"UVMap"` matching `polygon_uv` and, when `wind_gradient=True`, a `"wind_weight"`
    vertex color attribute grading linearly from `0.0` at the root (`v_min`) to `1.0` at the tip
    (`v_max`).
    """
    import bmesh  # noqa: PLC0415
    import bpy  # noqa: PLC0415

    verts, uvs, weights, faces = slice_card_mesh_data(
        polygon_uv,
        width=width,
        height=height,
        bend_deg=bend_deg,
        twist_deg=twist_deg,
        segments_v=segments_v,
    )

    bm = bmesh.new()
    uv_layer = bm.loops.layers.uv.new("UVMap")
    bm_verts = [bm.verts.new(tuple(p)) for p in verts]
    bm.verts.ensure_lookup_table()

    for poly_ids in faces:
        f = bm.faces.new(tuple(bm_verts[i] for i in poly_ids))
        f.smooth = True
        for loop, vid in zip(f.loops, poly_ids):
            loop[uv_layer].uv = (float(uvs[vid, 0]), float(uvs[vid, 1]))

    bmesh.ops.recalc_face_normals(bm, faces=bm.faces)
    bm.normal_update()

    me = bpy.data.meshes.new(name)
    bm.to_mesh(me)
    bm.free()
    if len(me.polygons):
        me.polygons.foreach_set("use_smooth", [True] * len(me.polygons))

    if wind_gradient:
        attr = me.color_attributes.new("wind_weight", "FLOAT_COLOR", "POINT")
        me.color_attributes.active_color = attr
        rgba = np.zeros((len(me.vertices), 4), dtype=np.float32)
        rgba[:, 0] = weights.astype(np.float32)
        rgba[:, 1] = weights.astype(np.float32)
        rgba[:, 2] = weights.astype(np.float32)
        rgba[:, 3] = 1.0
        attr.data.foreach_set("color", rgba.ravel())

    me.update()
    obj = bpy.data.objects.new(name, me)
    obj["topo_card"] = True
    col = collection or bpy.context.scene.collection
    col.objects.link(obj)
    return obj


def transfer_radial_normals(card_objs, center=None, mode="SPHERE", proxy_obj=None):
    """Apply smooth radial or proxy-volume custom normals onto foliage/hair card clusters.

    Uses Blender 5.2 custom split normals (`mesh.normals_split_custom_set_from_vertices`)
    without relying on the removed `use_auto_smooth` property.

    Parameters
    ----------
    card_objs : bpy.types.Object | Iterable[bpy.types.Object]
        One or more card mesh objects to shade as a cohesive 3D volume.
    center : tuple[float, float, float] | None
        Optional world-space origin of the radial field. Auto-computed from cluster bounds if None.
    mode : str
        `"SPHERE"` (full 3D radial outward), `"HEMISPHERE"` (upward-biased tree crown),
        `"CYLINDER"` (horizontal XY radial for hair grooms/trunks), or `"PROXY"` (nearest normal
        from `proxy_obj` or an auto-generated convex hull of the cluster).
    proxy_obj : bpy.types.Object | None
        Optional smooth proxy mesh when `mode == "PROXY"`.
    """
    import bmesh  # noqa: PLC0415
    import bpy  # noqa: PLC0415
    from mathutils import Vector  # noqa: PLC0415
    from mathutils.bvhtree import BVHTree  # noqa: PLC0415

    if hasattr(card_objs, "type"):
        objs = [card_objs]
    else:
        objs = [o for o in card_objs if o is not None and o.type == "MESH"]
    if not objs:
        raise ValueError("transfer_radial_normals requires at least one MESH object")

    mode_u = str(mode).strip().upper()
    if mode_u not in ("SPHERE", "HEMISPHERE", "CYLINDER", "PROXY"):
        raise ValueError(f"Unsupported mode={mode!r}; expected SPHERE, HEMISPHERE, CYLINDER, or PROXY")

    # Gather world-space vertices to compute cluster center (and proxy hull if needed).
    all_world_pts = []
    for o in objs:
        mw = o.matrix_world
        for v in o.data.vertices:
            all_world_pts.append(mw @ v.co)
    if not all_world_pts:
        raise ValueError("Card objects have zero vertices")

    if center is None:
        lo = Vector((
            min(p.x for p in all_world_pts),
            min(p.y for p in all_world_pts),
            min(p.z for p in all_world_pts),
        ))
        hi = Vector((
            max(p.x for p in all_world_pts),
            max(p.y for p in all_world_pts),
            max(p.z for p in all_world_pts),
        ))
        c_vec = 0.5 * (lo + hi)
        if mode_u == "HEMISPHERE":
            c_vec.z = lo.z + 0.25 * (hi.z - lo.z)
    else:
        c_vec = Vector((float(center[0]), float(center[1]), float(center[2])))

    proxy_bvh = None
    if mode_u == "PROXY":
        bm_p = bmesh.new()
        if proxy_obj is not None and proxy_obj.type == "MESH":
            bm_p.from_mesh(proxy_obj.data)
            bmesh.ops.transform(bm_p, matrix=proxy_obj.matrix_world, verts=bm_p.verts)
        else:
            for p in all_world_pts:
                bm_p.verts.new(p)
            bmesh.ops.convex_hull(bm_p, input=bm_p.verts)
        bmesh.ops.recalc_face_normals(bm_p, faces=bm_p.faces)
        bm_p.normal_update()
        proxy_bvh = BVHTree.FromBMesh(bm_p)
        bm_p.free()

    verts_updated = 0
    alignments = []

    for o in objs:
        me = o.data
        if len(me.polygons):
            me.polygons.foreach_set("use_smooth", [True] * len(me.polygons))

        mw = o.matrix_world
        # World normal -> local normal matrix: (M_world^T) for inverse-transpose inverse = M_world.to_3x3().transposed()
        # Wait: if v_world = M * v_local, then n_world = (M^-1)^T * n_local => n_local = M^T * n_world!
        world_to_local_nrm = mw.to_3x3().transposed()

        local_normals = []
        target_world_normals = []
        for v in me.vertices:
            wp = mw @ v.co
            if mode_u == "PROXY" and proxy_bvh is not None:
                _loc, pn, _fi, _dist = proxy_bvh.find_nearest(wp)
                wn = pn.normalized() if (pn is not None and pn.length > 1e-8) else Vector((0.0, 0.0, 1.0))
            else:
                d = wp - c_vec
                if mode_u == "CYLINDER":
                    d.z = 0.0
                elif mode_u == "HEMISPHERE":
                    d.z = max(d.z, 0.15 * max(d.length, 1e-3))
                wn = d.normalized() if d.length > 1e-8 else Vector((0.0, 0.0, 1.0))

            ln = (world_to_local_nrm @ wn)
            if ln.length > 1e-8:
                ln.normalize()
            else:
                ln = Vector((0.0, 0.0, 1.0))
            local_normals.append(tuple(ln))
            target_world_normals.append(wn)

        me.normals_split_custom_set_from_vertices(local_normals)
        me.update()
        verts_updated += len(local_normals)

        # Verify actual loop normals on the mesh align with the target radial field.
        nrm_to_world = mw.inverted_safe().transposed().to_3x3()
        for loop in me.loops:
            actual_w = (nrm_to_world @ loop.normal)
            if actual_w.length > 1e-8:
                actual_w.normalize()
            tgt = target_world_normals[loop.vertex_index]
            alignments.append(float(actual_w.dot(tgt)))

    mean_align = float(np.mean(alignments)) if alignments else 1.0
    min_align = float(np.min(alignments)) if alignments else 1.0

    return {
        "objects_processed": len(objs),
        "verts_updated": int(verts_updated),
        "center": [round(float(c_vec.x), 5), round(float(c_vec.y), 5), round(float(c_vec.z), 5)],
        "mode": mode_u,
        "mean_radial_alignment": round(mean_align, 6),
        "min_radial_alignment": round(min_align, 6),
    }
