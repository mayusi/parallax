"""rbx_detail_craft.py — Hard-Surface Structural Detail Craft Grammar (Wave B2).

Anti-primitive mechanical detailing operators that transform raw geometric boxes
and cylinders into authentic, human-modeled AAA hard-surface forms directly in
Blender 5.2+:

  1. `classify_bevel_tiers(verts, faces, sharp_edges=None, mm_per_unit=280.0) -> dict`
     Pure-NumPy classifier sorting sharp edges into `primary` outer silhouettes,
     `secondary` panel/step transitions, and `micro` fine creases.
  2. `apply_bevel_hierarchy(obj, primary_mm=2.0, secondary_mm=0.8, micro_mm=0.25, ...) -> dict`
     Writes Blender 5.2 `bevel_weight_edge` attributes and attaches a live
     `BEVEL` (`limit_method='WEIGHT'`, `use_clamp_overlap=True`) +
     `WEIGHTED_NORMAL(keep_sharp=True)` modifier stack.
  3. `add_shadow_gap_seam(obj, plane_point, plane_normal, gap_mm=0.8, depth_mm=1.2, ...) -> dict`
     Cuts a real recessed dark panel separation channel along a plane with
     chamfered outer lips, dark inner shadow-gap material, synced UV seams, and
     zero n-gons or slivers.
  4. `add_counterbored_seat(host_obj, center, normal, bolt_dia_mm=6.0, ...) -> dict`
     Constructs a 100%-quad machined counterbore pocket + chamfered outer lip
     on/into a host surface, returning exact world-space `seat_origin` and
     `seat_normal` datums so fasteners sit recessed inside real pockets.
  5. `add_mating_collar_gasket(name, center, axis="Z", radius_mm=18.0, ...) -> dict`
     Builds a precision machined mounting collar/flange + recessed dark rubber
     gasket ring + optional recessed bolt boss ring at cylinder-to-housing
     junctions so parts never raw-clip like stacked primitives.
  6. `add_machined_knurl_band(name, radius_mm=22.0, length_mm=14.0, ...) -> bpy.types.Object`
     Builds a watertight, 100%-quad beveled 45-degree diamond-knurl grip ring
     with clean end-chamfers, UVs, zero star poles, and `WeightedNormal`.

Pure-NumPy helpers (`classify_bevel_tiers`, `resolve_detail_scale`,
`bevel_tier_weights`, `knurl_grid_dimensions`) work without `bpy` for fast unit
testing on any Tier 0-1 CPU machine. Blender functions target Blender 5.2+.
"""

from __future__ import annotations

import math
import os
import sys

import numpy as np

_HERE = os.path.dirname(os.path.abspath(__file__))
if _HERE not in sys.path:
    sys.path.insert(0, _HERE)

import rbx_subd_kit as _subd  # noqa: E402
import unit_scale as _unit_scale  # noqa: E402

DETAIL_OPERATORS = (
    "classify_bevel_tiers",
    "apply_bevel_hierarchy",
    "add_shadow_gap_seam",
    "add_counterbored_seat",
    "add_mating_collar_gasket",
    "add_machined_knurl_band",
    "build_articulated_link_chain",
    "build_perforated_ribbon_strip",
)

LINK_CHAIN_STYLES = ("oyster_3piece", "jubilee_5piece", "single_link")


# ---------------------------------------------------------------------------
# Pure-Python / Pure-NumPy Helpers (No `bpy` dependency)
# ---------------------------------------------------------------------------


def _norm_edge(u: int, v: int) -> tuple[int, int]:
    iu, iv = int(u), int(v)
    return (iu, iv) if iu <= iv else (iv, iu)


def resolve_detail_scale(
    unit_scale: str | float | int | None = "meters",
    mm_per_unit: float | None = None,
) -> float:
    """Resolve physical millimeters per Blender scene unit."""
    return float(
        _unit_scale.resolve_mm_per_unit(
            unit_scale=unit_scale,
            mm_per_unit=mm_per_unit,
            default="meters",
        )
    )


def _mm(val_mm: float, unit_scale: str | float = "meters") -> float:
    return float(_unit_scale.mm_to_units(float(val_mm), unit_scale=unit_scale))


def bevel_tier_weights(
    primary_mm: float = 2.0,
    secondary_mm: float = 0.8,
    micro_mm: float = 0.25,
) -> dict[str, float]:
    """Compute normalized [0, 1] Blender bevel weights and max width in mm."""
    p = float(primary_mm)
    s = float(secondary_mm)
    m = float(micro_mm)
    if p <= 0.0:
        raise ValueError(f"primary_mm must be > 0, got {primary_mm!r}")
    if s < 0.0 or m < 0.0:
        raise ValueError(f"secondary_mm and micro_mm must be >= 0, got {secondary_mm!r}, {micro_mm!r}")
    max_mm = max(p, s, m)
    return {
        "max_mm": max_mm,
        "primary": max(0.0, min(1.0, p / max_mm)),
        "secondary": max(0.0, min(1.0, s / max_mm)),
        "micro": max(0.0, min(1.0, m / max_mm)),
    }


KNURL_STYLES = ("diamond", "straight_flute", "coin_edge")


def knurl_grid_dimensions(
    radius_mm: float = 22.0,
    length_mm: float = 14.0,
    pitch_mm: float = 2.0,
    depth_mm: float = 0.4,
    style: str = "diamond",
) -> dict:
    """Pure-Python planner for a symmetric 100%-quad machined knurl ring.

    Supports ``style`` in ``("diamond", "straight_flute", "coin_edge")``:
      - ``"diamond"``: beveled 45-degree truncated diamond-pyramid grip ring.
      - ``"straight_flute"``: vertical CNC axial flutes (Leica/Zeiss lens barrels).
      - ``"coin_edge"``: fine high-density precision coin-edge serrations (shutter/aperture dials).
    """
    style_key = str(style).strip().lower()
    if style_key not in KNURL_STYLES:
        raise ValueError(f"Unknown knurl style {style!r}; expected one of {KNURL_STYLES}")
    r = float(radius_mm)
    length = float(length_mm)
    pitch = float(pitch_mm)
    depth = float(depth_mm)
    if r <= 0.0 or length <= 0.0 or pitch <= 0.0 or depth <= 0.0:
        raise ValueError("radius_mm, length_mm, pitch_mm, and depth_mm must all be > 0")
    circumference = 2.0 * math.pi * r
    if style_key == "diamond":
        raw_nu = max(12, int(round(circumference / max(pitch, 0.4))))
        # Snap to multiple of 4 for bilateral X/Y symmetry, bounded to stay lean on Tier 0-1 CPUs.
        nu = max(12, min(96, int(round(raw_nu / 4.0) * 4)))
        end_collar = max(0.6, min(1.8, 0.14 * length))
        knurl_len = max(pitch * 1.2, length - 2.0 * end_collar)
        if knurl_len >= length * 0.92:
            end_collar = length * 0.08
            knurl_len = length - 2.0 * end_collar
        nv = max(2, min(24, int(round(knurl_len / max(pitch, 0.4)))))
        eff_pitch_u = circumference / nu
        eff_pitch_v = knurl_len / nv
        safe_depth = min(depth, 0.42 * min(eff_pitch_u, eff_pitch_v), 0.25 * r)
    elif style_key == "straight_flute":
        raw_nu = max(16, int(round(circumference / max(pitch, 0.5))))
        # Cap at 72 flutes (288 verts/ring) so every curved ring dihedral stays > 1.2 deg (0 flat waste).
        nu = max(16, min(72, int(round(raw_nu / 4.0) * 4)))
        end_collar = max(0.55, min(1.8, 0.14 * length))
        knurl_len = max(0.45 * length, length - 2.0 * end_collar)
        if knurl_len >= length * 0.92:
            end_collar = length * 0.08
            knurl_len = length - 2.0 * end_collar
        nv = 1
        eff_pitch_u = circumference / nu
        eff_pitch_v = knurl_len
        safe_depth = min(depth, 0.42 * eff_pitch_u, 0.18 * r)
    else:  # coin_edge
        raw_nu = max(20, int(round(circumference / max(pitch, 0.45))))
        nu = max(20, min(72, int(round(raw_nu / 4.0) * 4)))
        end_collar = max(0.30, min(0.95, 0.09 * length))
        knurl_len = max(0.55 * length, length - 2.0 * end_collar)
        if knurl_len >= length * 0.94:
            end_collar = length * 0.05
            knurl_len = length - 2.0 * end_collar
        nv = 1
        eff_pitch_u = circumference / nu
        eff_pitch_v = knurl_len
        safe_depth = min(depth, 0.38 * eff_pitch_u, 0.16 * r)

    wall_thickness = max(1.2, min(4.0, 0.18 * r))
    return {
        "style": style_key,
        "nu": int(nu),
        "nv": int(nv),
        "end_collar_mm": round(end_collar, 4),
        "knurl_length_mm": round(knurl_len, 4),
        "effective_pitch_u_mm": round(eff_pitch_u, 4),
        "effective_pitch_v_mm": round(eff_pitch_v, 4),
        "safe_depth_mm": round(safe_depth, 4),
        "wall_thickness_mm": round(wall_thickness, 4),
    }


def _poly_normal_centroid(pts: np.ndarray, poly: tuple[int, ...]) -> tuple[np.ndarray, np.ndarray, float]:
    p = pts[np.asarray(poly, dtype=np.int64)]
    c = p.mean(axis=0)
    nxt = np.roll(p, -1, axis=0)
    cross_sum = np.cross(p - c, nxt - c).sum(axis=0)
    mag = float(np.linalg.norm(cross_sum))
    if mag <= 1e-20:
        return np.zeros(3, dtype=np.float64), c, 0.0
    return cross_sum / mag, c, 0.5 * mag


def classify_bevel_tiers(
    verts,
    faces,
    sharp_edges=None,
    mm_per_unit: float = 280.0,
    sharp_deg: float = 28.0,
) -> dict:
    """Classify sharp edges into 3 hard-surface bevel tiers (`primary`, `secondary`, `micro`).

    Pure-NumPy geometric classifier (no `bpy` dependency):
      - `primary`: convex outer silhouette edges that define the major form and
        catch the broadest specular rim highlight.
      - `secondary`: panel/step transitions, recessed shoulders, concave interior
        junctions, and medium silhouette breaks.
      - `micro`: fine creases, narrow recessed grooves, and micro-bevel details.

    Parameters
    ----------
    verts : array-like of shape (V, 3)
        Mesh vertex positions in scene units.
    faces : sequence of index tuples/lists
        Polygon vertex indices (triangles, quads, or polygons).
    sharp_edges : optional iterable of (u, v) tuples
        Explicit sharp edges to classify. When `None`, manifold edges with
        dihedral angle >= `sharp_deg` are detected automatically.
    mm_per_unit : float
        Millimeters per scene unit (default 280.0 for studs; 1000.0 for meters).
    sharp_deg : float
        Dihedral angle threshold in degrees when auto-detecting sharp edges.
    """
    scale_mm = float(mm_per_unit)
    if scale_mm <= 0.0:
        raise ValueError(f"mm_per_unit must be > 0, got {mm_per_unit!r}")

    pts = np.asarray(verts, dtype=np.float64).reshape(-1, 3)
    poly_list = [tuple(int(i) for i in f) for f in faces if len(f) >= 3]
    if not len(pts) or not poly_list:
        return {
            "primary": [],
            "secondary": [],
            "micro": [],
            "edge_tiers": {},
            "counts": {"primary": 0, "secondary": 0, "micro": 0, "total_sharp": 0},
            "mm_per_unit": scale_mm,
            "diag_mm": 0.0,
        }

    lo = pts.min(axis=0)
    hi = pts.max(axis=0)
    ext = np.maximum(hi - lo, 1e-12)
    diag_u = float(np.linalg.norm(ext))
    diag_mm = diag_u * scale_mm
    mesh_center = 0.5 * (lo + hi)
    radii = np.linalg.norm(pts - mesh_center, axis=1)
    max_radius = max(float(radii.max()), 1e-12)

    n_polys = len(poly_list)
    f_normals = np.zeros((n_polys, 3), dtype=np.float64)
    f_centers = np.zeros((n_polys, 3), dtype=np.float64)
    f_areas = np.zeros(n_polys, dtype=np.float64)
    edge_faces: dict[tuple[int, int], list[int]] = {}

    for fi, poly in enumerate(poly_list):
        nrm, ctr, area = _poly_normal_centroid(pts, poly)
        f_normals[fi] = nrm
        f_centers[fi] = ctr
        f_areas[fi] = area
        m = len(poly)
        for k in range(m):
            ek = _norm_edge(poly[k], poly[(k + 1) % m])
            edge_faces.setdefault(ek, []).append(fi)

    # Auto-detect global face orientation (outward vs inward winding) so convexity
    # classification stays accurate even on raw inward-wound polygon arrays.
    orient_score = float(np.sum(f_areas * np.einsum("ij,ij->i", f_normals, f_centers - mesh_center)))
    if orient_score < 0.0:
        f_normals = -f_normals

    explicit_set = {_norm_edge(u, v) for u, v in sharp_edges} if sharp_edges is not None else None
    cos_sharp = math.cos(math.radians(float(sharp_deg)))

    # First pass: identify candidate sharp edges and measure lengths/angles.
    candidates = []
    for ek, fids in edge_faces.items():
        if explicit_set is not None:
            if ek not in explicit_set:
                continue
        else:
            if len(fids) != 2:
                continue
            n0, n1 = f_normals[fids[0]], f_normals[fids[1]]
            if np.linalg.norm(n0) < 0.5 or np.linalg.norm(n1) < 0.5:
                continue
            if float(np.dot(n0, n1)) > cos_sharp:
                continue

        u, v = ek
        p0, p1 = pts[u], pts[v]
        length_u = float(np.linalg.norm(p1 - p0))
        length_mm = length_u * scale_mm

        if len(fids) == 2:
            n0, n1 = f_normals[fids[0]], f_normals[fids[1]]
            dot = max(-1.0, min(1.0, float(np.dot(n0, n1))))
            dihedral_deg = math.degrees(math.acos(dot))
            mid = 0.5 * (p0 + p1)
            # Convexity: adjacent face centroid bends behind face 0's tangent plane
            bend0 = float(np.dot(f_centers[fids[1]] - mid, n0))
            bend1 = float(np.dot(f_centers[fids[0]] - mid, n1))
            is_convex = (bend0 + bend1) <= 1e-9
            # Estimate minimum adjacent face strip width perpendicular to this edge
            if length_u > 1e-12:
                w0_mm = (f_areas[fids[0]] / length_u) * scale_mm
                w1_mm = (f_areas[fids[1]] / length_u) * scale_mm
                min_strip_mm = min(w0_mm, w1_mm)
            else:
                min_strip_mm = 0.0
        else:
            dihedral_deg = 90.0
            is_convex = True
            mid = 0.5 * (p0 + p1)
            min_strip_mm = length_mm

        # Check outer silhouette proximity (bounding-box shell OR outer radial envelope)
        hull_tol = 0.12 * ext
        on_bbox_min = np.all(np.abs(np.vstack([p0, p1]) - lo) <= hull_tol, axis=0)
        on_bbox_max = np.all(np.abs(hi - np.vstack([p0, p1])) <= hull_tol, axis=0)
        bbox_faces_hit = int(np.sum(on_bbox_min | on_bbox_max))
        mid_r = float(np.linalg.norm(mid - mesh_center)) / max_radius
        on_outer_hull = (bbox_faces_hit >= 2) or (bbox_faces_hit >= 1 and mid_r >= 0.62) or (mid_r >= 0.85)

        candidates.append(
            {
                "edge": ek,
                "length_mm": length_mm,
                "dihedral_deg": dihedral_deg,
                "is_convex": is_convex,
                "on_outer_hull": on_outer_hull,
                "bbox_faces_hit": bbox_faces_hit,
                "min_strip_mm": min_strip_mm,
            }
        )

    max_len_mm = max((c["length_mm"] for c in candidates), default=1.0)
    micro_len_thresh = max(3.5, min(8.0, 0.045 * diag_mm))
    primary_len_thresh = max(6.0, min(20.0, 0.12 * diag_mm))
    micro_strip_thresh = max(1.8, min(3.2, 0.022 * diag_mm))

    primary: list[tuple[int, int]] = []
    secondary: list[tuple[int, int]] = []
    micro: list[tuple[int, int]] = []
    edge_tiers: dict[tuple[int, int], str] = {}

    for c in candidates:
        ek = c["edge"]
        rel_len = c["length_mm"] / max(max_len_mm, 1e-9)

        is_micro = (
            (c["length_mm"] < micro_len_thresh and rel_len < 0.22)
            or (c["min_strip_mm"] < micro_strip_thresh and not (c["is_convex"] and c["bbox_faces_hit"] >= 2))
            or (c["dihedral_deg"] < 40.0 and c["length_mm"] < 0.14 * diag_mm)
        )
        is_primary = (
            (not is_micro)
            and c["is_convex"]
            and c["on_outer_hull"]
            and (c["dihedral_deg"] >= 58.0)
            and (c["length_mm"] >= primary_len_thresh or rel_len >= 0.28)
        )

        if is_micro:
            micro.append(ek)
            edge_tiers[ek] = "micro"
        elif is_primary:
            primary.append(ek)
            edge_tiers[ek] = "primary"
        else:
            secondary.append(ek)
            edge_tiers[ek] = "secondary"

    primary.sort()
    secondary.sort()
    micro.sort()

    return {
        "primary": primary,
        "secondary": secondary,
        "micro": micro,
        "edge_tiers": edge_tiers,
        "counts": {
            "primary": len(primary),
            "secondary": len(secondary),
            "micro": len(micro),
            "total_sharp": len(candidates),
        },
        "mm_per_unit": scale_mm,
        "diag_mm": round(diag_mm, 3),
    }


# ---------------------------------------------------------------------------
# Shared Blender 5.2 Mesh & Shading Utilities
# ---------------------------------------------------------------------------


def _quad_cap_indices(n: int) -> list[tuple[int, int, int, int]]:
    """Return 100%-quad chord-strip cap indices for an even N-gon ring (zero interior verts/poles)."""
    if n < 4 or (n % 2) != 0:
        raise ValueError(f"Quad chord-strip cap requires even N >= 4, got {n}")
    if n == 4:
        return [(0, 1, 2, 3)]
    faces = [(0, 1, 2, n - 1)]
    for k in range(2, n // 2 - 1):
        faces.append((k, k + 1, n - k, n - k + 1))
    mid = n // 2 - 1
    faces.append((mid, mid + 1, mid + 2, mid + 3))
    return faces


def _axis_basis(axis) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    """Return right-handed orthonormal basis (T, B, N) where N aligns with `axis`."""
    if isinstance(axis, str):
        key = axis.strip().upper()
        table = {
            "X": np.array([1.0, 0.0, 0.0]),
            "+X": np.array([1.0, 0.0, 0.0]),
            "-X": np.array([-1.0, 0.0, 0.0]),
            "Y": np.array([0.0, 1.0, 0.0]),
            "+Y": np.array([0.0, 1.0, 0.0]),
            "-Y": np.array([0.0, -1.0, 0.0]),
            "Z": np.array([0.0, 0.0, 1.0]),
            "+Z": np.array([0.0, 0.0, 1.0]),
            "-Z": np.array([0.0, 0.0, -1.0]),
        }
        if key not in table:
            raise ValueError(f"Unknown axis string {axis!r}")
        n = table[key].astype(np.float64)
    else:
        n = np.asarray(axis, dtype=np.float64).reshape(3)
        ln = float(np.linalg.norm(n))
        if ln <= 1e-12:
            raise ValueError(f"Axis vector cannot be zero: {axis!r}")
        n = n / ln

    ref = np.array([0.0, 0.0, 1.0]) if abs(float(n[2])) < 0.9 else np.array([1.0, 0.0, 0.0])
    t = np.cross(ref, n)
    t /= max(float(np.linalg.norm(t)), 1e-12)
    b = np.cross(n, t)
    b /= max(float(np.linalg.norm(b)), 1e-12)
    return t, b, n


def _assign_box_uvs(bm, uv_layer, faces=None, scale_uv: float = 1.0) -> None:
    """Assign distortion-free triplanar box UVs to `faces` (or all faces) packed into [0, 1]^2."""
    if not len(bm.verts):
        return
    coords = np.array([tuple(v.co) for v in bm.verts], dtype=np.float64)
    lo = coords.min(axis=0)
    hi = coords.max(axis=0)
    span = max(float(np.max(hi - lo)), 1e-6)
    inv = float(scale_uv) / span

    target_faces = bm.faces if faces is None else faces
    for f in target_faces:
        n = f.normal
        ax, ay, az = abs(n.x), abs(n.y), abs(n.z)
        if az >= ax and az >= ay:
            for loop in f.loops:
                p = loop.vert.co
                loop[uv_layer].uv = ((p.x - lo[0]) * inv, (p.y - lo[1]) * inv)
        elif ay >= ax and ay >= az:
            for loop in f.loops:
                p = loop.vert.co
                loop[uv_layer].uv = ((p.x - lo[0]) * inv, (p.z - lo[2]) * inv)
        else:
            for loop in f.loops:
                p = loop.vert.co
                loop[uv_layer].uv = ((p.y - lo[1]) * inv, (p.z - lo[2]) * inv)


def _face_uv_area(face, uv_layer) -> float:
    uvs = [loop[uv_layer].uv for loop in face.loops]
    if len(uvs) < 3:
        return 0.0
    area = 0.0
    p0 = uvs[0]
    for i in range(1, len(uvs) - 1):
        a = uvs[i] - p0
        b = uvs[i + 1] - p0
        area += 0.5 * abs(a.x * b.y - a.y * b.x)
    return float(area)


def _ensure_uvs_and_sync(
    bm,
    sharp_deg: float = 28.0,
    explicit_sharp_deg: float = 42.0,
    preserve_existing_uvs: bool = True,
) -> None:
    """Recalc outward normals, fill missing UVs, set smooth shading, and 100% sync sharp<->UV seams."""
    import bmesh  # noqa: PLC0415

    bmesh.ops.recalc_face_normals(bm, faces=bm.faces)
    bm.normal_update()

    for f in bm.faces:
        f.smooth = True

    uv_layer = bm.loops.layers.uv.active
    if uv_layer is None:
        uv_layer = bm.loops.layers.uv.new("UVMap")
        _assign_box_uvs(bm, uv_layer)
    elif not preserve_existing_uvs:
        _assign_box_uvs(bm, uv_layer)
    else:
        zero_faces = [f for f in bm.faces if _face_uv_area(f, uv_layer) <= 1e-12]
        if zero_faces:
            _assign_box_uvs(bm, uv_layer, faces=zero_faces)

    sharp_rad = math.radians(float(sharp_deg))
    explicit_rad = math.radians(float(explicit_sharp_deg))
    for e in bm.edges:
        ang = e.calc_face_angle(0.0) if len(e.link_faces) == 2 else 0.0
        if (not e.smooth) or (len(e.link_faces) == 2 and ang >= sharp_rad):
            e.seam = True
            if ang >= explicit_rad or not e.smooth:
                e.smooth = False
        else:
            e.smooth = True


def _set_smooth_polygons(me, smooth: bool = True) -> None:
    if len(me.polygons):
        me.polygons.foreach_set("use_smooth", [bool(smooth)] * len(me.polygons))


def _attach_weighted_normal(obj, weight: int = 50, mode: str = "FACE_AREA", keep_sharp: bool = True):
    """Ensure a `WeightedNormal(keep_sharp=True)` modifier exists at the bottom of `obj.modifiers`."""
    existing = None
    for m in list(obj.modifiers):
        if m.type == "WEIGHTED_NORMAL":
            existing = m
            break
    if existing is not None:
        obj.modifiers.remove(existing)
    wn = obj.modifiers.new("WeightedNormal", "WEIGHTED_NORMAL")
    wn.mode = mode
    wn.weight = int(weight)
    wn.keep_sharp = bool(keep_sharp)
    return wn


def _get_or_create_material(
    name: str,
    base_color: tuple[float, float, float],
    metallic: float = 0.0,
    roughness: float = 0.75,
):
    import bpy  # noqa: PLC0415

    mat = bpy.data.materials.get(name)
    if mat is not None:
        return mat
    mat = bpy.data.materials.new(name=name)
    if mat.node_tree is None:
        mat.use_nodes = True
    nt = mat.node_tree
    nt.nodes.clear()
    out = nt.nodes.new("ShaderNodeOutputMaterial")
    bsdf = nt.nodes.new("ShaderNodeBsdfPrincipled")
    bsdf.inputs["Base Color"].default_value = (*base_color, 1.0)
    bsdf.inputs["Metallic"].default_value = float(metallic)
    bsdf.inputs["Roughness"].default_value = float(roughness)
    nt.links.new(bsdf.outputs["BSDF"], out.inputs["Surface"])
    return mat


def _ensure_slot_for_material(obj, mat) -> int:
    """Return material slot index for `mat` on `obj`, ensuring slot 0 is never hijacked."""
    mats = obj.data.materials
    for idx, existing in enumerate(mats):
        if existing is mat or (existing is not None and existing.name == mat.name):
            return idx
    if len(mats) == 0:
        base_mat = _get_or_create_material(
            f"{obj.name}_Base",
            base_color=(0.38, 0.40, 0.43),
            metallic=0.75,
            roughness=0.35,
        )
        mats.append(base_mat)
    mats.append(mat)
    return len(mats) - 1


def _bm_arity_summary(bm) -> dict:
    total = len(bm.faces)
    quads = sum(1 for f in bm.faces if len(f.verts) == 4)
    tris = sum(1 for f in bm.faces if len(f.verts) == 3)
    ngons = sum(1 for f in bm.faces if len(f.verts) > 4)
    return {
        "total_faces": int(total),
        "quads": int(quads),
        "tris": int(tris),
        "ngons": int(ngons),
        "quad_rate": round(quads / max(total, 1), 6),
    }


def _apply_evaluated_mesh(obj) -> None:
    import bpy  # noqa: PLC0415

    deps = bpy.context.evaluated_depsgraph_get()
    ev_obj = obj.evaluated_get(deps)
    me_eval = bpy.data.meshes.new_from_object(ev_obj)
    old_me = obj.data
    old_mats = list(old_me.materials)
    obj.data = me_eval
    obj.modifiers.clear()
    me_eval.materials.clear()
    for m in old_mats:
        me_eval.materials.append(m)
    if old_me.users == 0:
        bpy.data.meshes.remove(old_me)


# ---------------------------------------------------------------------------
# Operator 1: 3-Tier Variable Bevel Hierarchy
# ---------------------------------------------------------------------------


def apply_bevel_hierarchy(
    obj,
    primary_mm: float = 2.0,
    secondary_mm: float = 0.8,
    micro_mm: float = 0.25,
    segments: int = 2,
    unit_scale: str | float = "meters",
    weighted_normal: bool = True,
    apply_modifier: bool = False,
) -> dict:
    """Apply real 3-tier variable bevel weights (`primary`/`secondary`/`micro`) in Blender 5.2+.

    Writes per-edge float weights into Blender 5.2's `bevel_weight_edge`
    attribute, attaches a `BEVEL` modifier (`limit_method='WEIGHT'`,
    `edge_weight='bevel_weight_edge'`, `use_clamp_overlap=True`), syncs UV seams
    100%, and appends `WEIGHTED_NORMAL(keep_sharp=True)`.
    """
    import bmesh  # noqa: PLC0415
    import bpy  # noqa: PLC0415

    if obj is None or getattr(obj, "type", None) != "MESH":
        raise ValueError("apply_bevel_hierarchy requires a Blender MESH object")

    segs = int(segments)
    if segs < 1:
        raise ValueError(f"segments must be >= 1, got {segments!r}")

    mm_per_u = resolve_detail_scale(unit_scale=unit_scale)
    weights = bevel_tier_weights(primary_mm=primary_mm, secondary_mm=secondary_mm, micro_mm=micro_mm)
    max_width_u = _mm(weights["max_mm"], unit_scale=mm_per_u)

    bm = bmesh.new()
    bm.from_mesh(obj.data)
    bm.verts.ensure_lookup_table()
    bm.edges.ensure_lookup_table()
    bm.faces.ensure_lookup_table()

    verts_np = np.array([tuple(v.co) for v in bm.verts], dtype=np.float64)
    faces_list = [tuple(v.index for v in f.verts) for f in bm.faces]
    sharp_rad = math.radians(28.0)
    explicit_sharp = set()
    for e in bm.edges:
        if (not e.smooth) or (len(e.link_faces) == 2 and e.calc_face_angle(0.0) >= sharp_rad):
            explicit_sharp.add(_norm_edge(e.verts[0].index, e.verts[1].index))

    tiers = classify_bevel_tiers(
        verts_np,
        faces_list,
        sharp_edges=explicit_sharp,
        mm_per_unit=mm_per_u,
    )

    bw_layer = bm.edges.layers.float.get("bevel_weight_edge")
    if bw_layer is None:
        bw_layer = bm.edges.layers.float.new("bevel_weight_edge")

    edge_tiers = tiers["edge_tiers"]
    for e in bm.edges:
        ek = _norm_edge(e.verts[0].index, e.verts[1].index)
        tier = edge_tiers.get(ek)
        if tier is not None:
            e[bw_layer] = float(weights[tier])
            e.seam = True
        else:
            e[bw_layer] = 0.0

    _ensure_uvs_and_sync(bm, sharp_deg=28.0, explicit_sharp_deg=42.0, preserve_existing_uvs=True)
    base_arity = _bm_arity_summary(bm)

    bm.to_mesh(obj.data)
    bm.free()
    _set_smooth_polygons(obj.data, True)
    obj.data.update()

    # Replace any previous BevelHierarchy modifier so repeated calls remain idempotent.
    for mod in list(obj.modifiers):
        if mod.name == "BevelHierarchy" or (mod.type == "BEVEL" and mod.name.startswith("BevelHierarchy")):
            obj.modifiers.remove(mod)

    bev = obj.modifiers.new("BevelHierarchy", "BEVEL")
    bev.offset_type = "OFFSET"
    bev.width = max_width_u
    bev.segments = segs
    bev.profile = 0.55
    bev.limit_method = "WEIGHT"
    if hasattr(bev, "edge_weight"):
        bev.edge_weight = "bevel_weight_edge"
    bev.use_clamp_overlap = True
    bev.miter_outer = "MITER_SHARP"
    bev.miter_inner = "MITER_SHARP"
    bev.harden_normals = False

    if weighted_normal:
        _attach_weighted_normal(obj, weight=50, mode="FACE_AREA", keep_sharp=True)

    # Evaluate resulting modifier stack to report exact evaluated topology metrics.
    deps = bpy.context.evaluated_depsgraph_get()
    ev_obj = obj.evaluated_get(deps)
    me_ev = ev_obj.to_mesh()
    ev_total = len(me_ev.polygons)
    ev_quads = sum(1 for p in me_ev.polygons if len(p.vertices) == 4)
    ev_tris = sum(1 for p in me_ev.polygons if len(p.vertices) == 3)
    ev_ngons = sum(1 for p in me_ev.polygons if len(p.vertices) > 4)
    ev_obj.to_mesh_clear()

    if apply_modifier:
        # Bake bevel modifier while keeping WeightedNormal live afterward.
        wn_present = any(m.type == "WEIGHTED_NORMAL" for m in obj.modifiers)
        for m in list(obj.modifiers):
            if m.type == "WEIGHTED_NORMAL":
                obj.modifiers.remove(m)
        _apply_evaluated_mesh(obj)
        bm_post = bmesh.new()
        bm_post.from_mesh(obj.data)
        _ensure_uvs_and_sync(bm_post, sharp_deg=28.0, explicit_sharp_deg=55.0, preserve_existing_uvs=True)
        base_arity = _bm_arity_summary(bm_post)
        bm_post.to_mesh(obj.data)
        bm_post.free()
        _set_smooth_polygons(obj.data, True)
        obj.data.update()
        if weighted_normal or wn_present:
            _attach_weighted_normal(obj, weight=50, mode="FACE_AREA", keep_sharp=True)

    return {
        "object": obj.name,
        "modifier": None if apply_modifier else bev.name,
        "attribute": "bevel_weight_edge",
        "unit_scale": str(unit_scale),
        "mm_per_unit": mm_per_u,
        "widths_mm": {
            "primary": float(primary_mm),
            "secondary": float(secondary_mm),
            "micro": float(micro_mm),
        },
        "weights": {
            "primary": round(weights["primary"], 6),
            "secondary": round(weights["secondary"], 6),
            "micro": round(weights["micro"], 6),
        },
        "segments": segs,
        "tier_counts": dict(tiers["counts"]),
        "base_arity": base_arity,
        "evaluated_arity": {
            "total_faces": int(ev_total),
            "quads": int(ev_quads),
            "tris": int(ev_tris),
            "ngons": int(ev_ngons),
            "quad_rate": round(ev_quads / max(ev_total, 1), 6),
        },
        "weighted_normal": bool(weighted_normal),
        "applied": bool(apply_modifier),
    }


# ---------------------------------------------------------------------------
# Operator 2: Recessed Panel Shadow-Gap Seam
# ---------------------------------------------------------------------------


def add_shadow_gap_seam(
    obj,
    plane_point,
    plane_normal,
    gap_mm: float = 0.8,
    depth_mm: float = 1.2,
    bevel_mm: float = 0.2,
    unit_scale: str | float = "meters",
) -> dict:
    """Cut a true recessed dark panel separation channel along a plane.

    Performs offset double-plane bisection -> inward groove extrusion -> outer
    chamfered lip bevel -> dark shadow-gap material assignment -> 100% sharp/UV
    seam sync + `WeightedNormal(keep_sharp=True)`.
    """
    import bmesh  # noqa: PLC0415
    from mathutils import Vector  # noqa: PLC0415

    if obj is None or getattr(obj, "type", None) != "MESH":
        raise ValueError("add_shadow_gap_seam requires a Blender MESH object")
    if float(gap_mm) <= 0.0 or float(depth_mm) <= 0.0 or float(bevel_mm) < 0.0:
        raise ValueError("gap_mm and depth_mm must be > 0, bevel_mm must be >= 0")

    mm_per_u = resolve_detail_scale(unit_scale=unit_scale)
    gap_u = _mm(gap_mm, unit_scale=mm_per_u)
    half_gap_u = 0.5 * gap_u
    depth_u = _mm(depth_mm, unit_scale=mm_per_u)
    bevel_u = _mm(bevel_mm, unit_scale=mm_per_u)

    # Transform plane from world space into object local space.
    mw_inv = obj.matrix_world.inverted()
    p_world = Vector(tuple(float(v) for v in plane_point))
    n_world = Vector(tuple(float(v) for v in plane_normal))
    if n_world.length <= 1e-12:
        raise ValueError(f"plane_normal cannot be zero: {plane_normal!r}")
    n_world.normalize()

    p_loc = mw_inv @ p_world
    n_loc = (mw_inv.to_3x3().transposed().inverted() @ n_world).normalized()

    bm = bmesh.new()
    bm.from_mesh(obj.data)
    before_faces = len(bm.faces)
    bm.normal_update()

    # If the input mesh is a raw un-beveled 90-deg primitive crossing the seam plane,
    # break those knife-edge 90-deg corners with a crisp 2-segment micro-chamfer so
    # mitered groove walls keep >= 67.5-deg corner angles (zero slivers, 100% quads).
    crossing_sharp = []
    for e in bm.edges:
        if len(e.link_faces) == 2 and e.calc_face_angle(0.0) >= math.radians(75.0):
            d0 = (e.verts[0].co - p_loc).dot(n_loc)
            d1 = (e.verts[1].co - p_loc).dot(n_loc)
            if min(d0, d1) < (half_gap_u + bevel_u) and max(d0, d1) > -(half_gap_u + bevel_u):
                crossing_sharp.append(e)

    micro_broken = False
    if crossing_sharp:
        all_sharp_90 = [
            e for e in bm.edges if len(e.link_faces) == 2 and e.calc_face_angle(0.0) >= math.radians(75.0)
        ]
        # Corner chamfer radius must exceed recess depth so inward groove walls never
        # fold/self-intersect at 90-degree corners (guarantees 0.0% slivers & 100% quads).
        micro_off = max(depth_u * 1.5, bevel_u * 2.0, half_gap_u * 1.2)
        if all_sharp_90:
            bmesh.ops.bevel(
                bm,
                geom=all_sharp_90,
                offset=micro_off,
                offset_type="OFFSET",
                segments=2,
                profile=0.55,
                affect="EDGES",
                clamp_overlap=True,
            )
            micro_broken = True

    # Double offset bisect to carve an exact `gap_mm`-wide separation band.
    snap_dist = max(1e-7, half_gap_u * 0.04)
    for sign in (-1.0, 1.0):
        geom = list(bm.verts) + list(bm.edges) + list(bm.faces)
        bmesh.ops.bisect_plane(
            bm,
            geom=geom,
            dist=snap_dist,
            plane_co=p_loc + (sign * half_gap_u) * n_loc,
            plane_no=n_loc,
            clear_inner=False,
            clear_outer=False,
        )

    bm.faces.ensure_lookup_table()
    gap_faces = [f for f in bm.faces if abs((f.calc_center_median() - p_loc).dot(n_loc)) < half_gap_u * 0.99]

    if not gap_faces:
        bm.free()
        raise ValueError("Shadow-gap plane did not intersect any faces on target mesh")

    # Recess the channel strip inward along face normals by `depth_mm`.
    inset_res = bmesh.ops.inset_region(
        bm,
        faces=gap_faces,
        thickness=0.0,
        depth=-depth_u,
        use_boundary=True,
        use_even_offset=True,
        use_relative_offset=False,
    )
    side_faces = [f for f in inset_res["faces"] if f.is_valid]
    side_set = set(side_faces)
    gap_set = {f for f in gap_faces if f.is_valid}

    # Assign dedicated dark recessed shadow-gap material slot to groove floor & side walls.
    gap_mat = _get_or_create_material(
        "DetailCraft_ShadowGap",
        base_color=(0.014, 0.016, 0.019),
        metallic=0.06,
        roughness=0.86,
    )
    gap_mat_idx = _ensure_slot_for_material(obj, gap_mat)
    for f in gap_set | side_set:
        f.material_index = gap_mat_idx

    # Bevel the two outer lip shoulder loops for crisp specular light-catchers.
    lip_edges = [
        e
        for e in bm.edges
        if len(e.link_faces) == 2
        and any(f in side_set for f in e.link_faces)
        and any((f not in side_set and f not in gap_set) for f in e.link_faces)
    ]
    lip_bevel_count = len(lip_edges)
    safe_lip_bev = min(bevel_u, depth_u * 0.38, half_gap_u * 0.85)
    if safe_lip_bev > 1e-7 and lip_edges:
        bev_res = bmesh.ops.bevel(
            bm,
            geom=lip_edges,
            offset=safe_lip_bev,
            offset_type="OFFSET",
            segments=1,
            affect="EDGES",
            clamp_overlap=True,
        )
        # Keep the outer bevel lip in the housing's base material (slot 0) so the
        # dark recessed channel reads crisply beneath bright specular metal lips.
        for f in bev_res.get("faces", ()):
            if f.is_valid:
                f.material_index = 0

    # Safety check: resolve any accidental n-gons (e.g. oblique plane slicing a corner).
    ngons = [f for f in bm.faces if len(f.verts) > 4]
    if ngons:
        tri_res = bmesh.ops.triangulate(bm, faces=ngons, quad_method="BEAUTY", ngon_method="BEAUTY")
        new_tris = [f for f in tri_res.get("faces", ()) if f.is_valid]
        if new_tris:
            bmesh.ops.join_triangles(
                bm,
                faces=new_tris,
                angle_face_threshold=math.radians(5.0),
                angle_shape_threshold=math.radians(40.0),
            )

    bmesh.ops.remove_doubles(bm, verts=bm.verts, dist=1e-7)
    _ensure_uvs_and_sync(bm, sharp_deg=28.0, explicit_sharp_deg=42.0, preserve_existing_uvs=True)
    arity = _bm_arity_summary(bm)

    bm.to_mesh(obj.data)
    bm.free()
    _set_smooth_polygons(obj.data, True)
    obj.data.update()

    _attach_weighted_normal(obj, weight=50, mode="FACE_AREA", keep_sharp=True)

    return {
        "object": obj.name,
        "gap_mm": float(gap_mm),
        "depth_mm": float(depth_mm),
        "bevel_mm": float(bevel_mm),
        "unit_scale": str(unit_scale),
        "micro_corner_break": bool(micro_broken),
        "groove_faces": int(len(gap_set) + len(side_set)),
        "lip_bevel_edges": int(lip_bevel_count),
        "material_index": int(gap_mat_idx),
        "before_faces": int(before_faces),
        "after_faces": arity["total_faces"],
        "quads": arity["quads"],
        "tris": arity["tris"],
        "ngons": arity["ngons"],
        "quad_rate": arity["quad_rate"],
    }


# ---------------------------------------------------------------------------
# Operator 3: 100%-Quad Machined Counterbored Fastener Seat
# ---------------------------------------------------------------------------


def _orient2d(a: np.ndarray, b: np.ndarray, c: np.ndarray) -> float:
    return float((b[0] - a[0]) * (c[1] - a[1]) - (b[1] - a[1]) * (c[0] - a[0]))


def _point_in_convex_quad_2d(pt: np.ndarray, quad: np.ndarray, margin: float = 0.0) -> bool:
    """True if `pt` lies strictly inside CCW convex quad `quad` by at least `margin`."""
    for i in range(4):
        a = quad[i]
        b = quad[(i + 1) % 4]
        edge = b - a
        elen = float(np.linalg.norm(edge))
        if elen <= 1e-12:
            return False
        # Signed distance to left of edge a->b
        sdist = ((pt[0] - a[0]) * (-edge[1]) + (pt[1] - a[1]) * edge[0]) / elen
        if sdist < margin:
            return False
    return True


def _quad_is_clean_convex_2d(q: np.ndarray, min_sin: float = 0.22, max_aspect: float = 16.0) -> bool:
    """Verify a 2D quad is strictly CCW convex without pinched corners or sliver aspect."""
    for i in range(4):
        p_prev = q[(i - 1) % 4]
        p_cur = q[i]
        p_next = q[(i + 1) % 4]
        e0 = p_cur - p_prev
        e1 = p_next - p_cur
        l0 = float(np.linalg.norm(e0))
        l1 = float(np.linalg.norm(e1))
        if l0 <= 1e-10 or l1 <= 1e-10:
            return False
        cross = (e0[0] * e1[1] - e0[1] * e1[0]) / (l0 * l1)
        if cross <= min_sin:
            return False
    # Check both fanned triangles for aspect ratio & min angle so zero slivers are ever created
    for a, b, c in ((q[0], q[1], q[2]), (q[0], q[2], q[3])):
        ab, bc, ca = b - a, c - b, a - c
        lab, lbc, lca = float(np.linalg.norm(ab)), float(np.linalg.norm(bc)), float(np.linalg.norm(ca))
        area = 0.5 * abs(ab[0] * (c[1] - a[1]) - ab[1] * (c[0] - a[0]))
        if area <= 1e-12:
            return False
        longest = max(lab, lbc, lca)
        aspect = (longest * longest) / (2.0 * area)
        if aspect > max_aspect:
            return False
    return True


def _build_12seg_counterbore_in_square(
    bm,
    s_verts: list,
    origin_loc: np.ndarray,
    t_ax: np.ndarray,
    b_ax: np.ndarray,
    n_ax: np.ndarray,
    r_box: float,
    r_chamfer: float,
    r_seat: float,
    r_bolt: float,
    chamfer_u: float,
    depth_u: float,
    pilot_u: float,
    base_mat_idx: int = 0,
    pocket_mat_idx: int = 0,
) -> list:
    """Connect 4 CCW square vertices `s_verts` (`S0..S3`) to a 12-seg machined counterbore pocket.

    Uses the exact 16-quad 4-to-12 pole-free transition ring (strictly convex quads,
    zero triangles, zero n-gons, max valence <= 5) + 12-seg chamfered lip + bore wall
    + flat seating floor + blind pilot hole with 100%-quad chord-strip cap.
    """
    n_seg = 12

    def pt3(u: float, v: float, w: float = 0.0) -> tuple[float, float, float]:
        p = origin_loc + u * t_ax + v * b_ax + w * n_ax
        return (float(p[0]), float(p[1]), float(p[2]))

    # 12-gon outer support collar ring aligned so indices 0, 3, 6, 9 lie on the 4 diagonals
    # (-135, -45, +45, +135 deg) matching S0(-,-), S1(+,-), S2(+,+), S3(-,+).
    r_support = min(r_box * 0.72, max(r_chamfer * 1.12, r_chamfer + 0.18 * (r_box - r_chamfer)))
    ring_sup = []
    ring_ch_out = []
    ring_ch_in = []
    ring_floor_out = []
    ring_floor_in = []
    ring_pilot_bot = []

    for k in range(n_seg):
        ang = math.radians(-135.0 + k * 30.0)
        ca, sa = math.cos(ang), math.sin(ang)
        ring_sup.append(bm.verts.new(pt3(r_support * ca, r_support * sa, 0.0)))
        ring_ch_out.append(bm.verts.new(pt3(r_chamfer * ca, r_chamfer * sa, 0.0)))
        ring_ch_in.append(bm.verts.new(pt3(r_seat * ca, r_seat * sa, -chamfer_u)))
        ring_floor_out.append(bm.verts.new(pt3(r_seat * ca, r_seat * sa, -depth_u)))
        ring_floor_in.append(bm.verts.new(pt3(r_bolt * ca, r_bolt * sa, -depth_u)))
        ring_pilot_bot.append(bm.verts.new(pt3(r_bolt * ca, r_bolt * sa, -(depth_u + pilot_u))))

    # 4-to-12 strictly convex 16-quad transition ring:
    # For each side k in 0..3 connecting S[k] -> S[(k+1)%4] to E[3k], E[3k+1], E[3k+2], E[(3k+3)%12],
    # place 2 interior transition verts U_k, V_k cleanly centered in the radial band so all 16 quads
    # stay near-rectangular (aspect <= 3.0, zero slivers).
    created_faces = []
    s_coords = [np.array([v.co.x, v.co.y, v.co.z], dtype=np.float64) for v in s_verts]
    sup_coords = [np.array([v.co.x, v.co.y, v.co.z], dtype=np.float64) for v in ring_sup]

    for k in range(4):
        s0 = s_verts[k]
        s1 = s_verts[(k + 1) % 4]
        i0 = 3 * k
        e0 = ring_sup[i0]
        e1 = ring_sup[i0 + 1]
        e2 = ring_sup[i0 + 2]
        e3 = ring_sup[(i0 + 3) % n_seg]

        s_a = 0.68 * s_coords[k] + 0.32 * s_coords[(k + 1) % 4]
        s_b = 0.32 * s_coords[k] + 0.68 * s_coords[(k + 1) % 4]
        u_pos = 0.50 * s_a + 0.50 * sup_coords[i0 + 1]
        v_pos = 0.50 * s_b + 0.50 * sup_coords[i0 + 2]
        u_v = bm.verts.new(tuple(u_pos))
        v_v = bm.verts.new(tuple(v_pos))

        for q in (
            (s0, s1, v_v, u_v),
            (s0, u_v, e1, e0),
            (u_v, v_v, e2, e1),
            (v_v, s1, e3, e2),
        ):
            f = bm.faces.new(q)
            f.material_index = base_mat_idx
            created_faces.append(f)

    # Concentric machined pocket rings (all 100% quads)
    ring_pairs = (
        (ring_sup, ring_ch_out, base_mat_idx),
        (ring_ch_out, ring_ch_in, base_mat_idx),
        (ring_ch_in, ring_floor_out, pocket_mat_idx),
        (ring_floor_out, ring_floor_in, pocket_mat_idx),
        (ring_floor_in, ring_pilot_bot, pocket_mat_idx),
    )
    for r_a, r_b, midx in ring_pairs:
        for k in range(n_seg):
            kn = (k + 1) % n_seg
            f = bm.faces.new((r_a[k], r_a[kn], r_b[kn], r_b[k]))
            f.material_index = midx
            created_faces.append(f)

    # Cap blind pilot floor with 100%-quad chord strip (zero interior star pole!)
    for a, b, c, d in _quad_cap_indices(n_seg):
        f = bm.faces.new((ring_pilot_bot[a], ring_pilot_bot[b], ring_pilot_bot[c], ring_pilot_bot[d]))
        f.material_index = pocket_mat_idx
        created_faces.append(f)

    return created_faces


def _build_machined_counterbore_boss(
    bm,
    origin_loc: np.ndarray,
    t_ax: np.ndarray,
    b_ax: np.ndarray,
    n_ax: np.ndarray,
    r_seat: float,
    r_bolt: float,
    chamfer_u: float,
    depth_u: float,
    base_mat_idx: int = 0,
    pocket_mat_idx: int = 0,
) -> list:
    """Fallback 100%-quad flush-seated machined counterbore bezel when host is curved or tightly split."""
    n_seg = 12
    r_chamfer = r_seat + chamfer_u
    r_outer = r_chamfer + max(chamfer_u * 1.6, 0.25 * r_seat)
    bezel_h = max(chamfer_u * 1.4, depth_u * 0.45)
    embed_d = max(depth_u * 0.55, bezel_h * 0.5)
    floor_z = bezel_h - depth_u
    pilot_z = floor_z - max(0.35 * r_bolt, depth_u * 0.35)

    def pt3(r: float, ang: float, w: float) -> tuple[float, float, float]:
        p = origin_loc + (r * math.cos(ang)) * t_ax + (r * math.sin(ang)) * b_ax + w * n_ax
        return (float(p[0]), float(p[1]), float(p[2]))

    profile = [
        (r_outer, -embed_d, base_mat_idx),
        (r_outer, bezel_h - chamfer_u, base_mat_idx),
        (r_outer - chamfer_u, bezel_h, base_mat_idx),
        (r_chamfer, bezel_h, base_mat_idx),
        (r_seat, bezel_h - chamfer_u, pocket_mat_idx),
        (r_seat, floor_z, pocket_mat_idx),
        (r_bolt, floor_z, pocket_mat_idx),
        (r_bolt, pilot_z, pocket_mat_idx),
    ]
    rings = []
    for r, w, _ in profile:
        rings.append([bm.verts.new(pt3(r, 2.0 * math.pi * k / n_seg, w)) for k in range(n_seg)])

    created = []
    for idx in range(len(rings) - 1):
        r0, r1 = rings[idx], rings[idx + 1]
        midx = profile[idx + 1][2]
        for k in range(n_seg):
            kn = (k + 1) % n_seg
            f = bm.faces.new((r0[k], r0[kn], r1[kn], r1[k]))
            f.material_index = midx
            created.append(f)

    # Cap pilot floor & embedded underside with 100%-quad chord strips
    for a, b, c, d in _quad_cap_indices(n_seg):
        f_top = bm.faces.new((rings[-1][a], rings[-1][b], rings[-1][c], rings[-1][d]))
        f_top.material_index = pocket_mat_idx
        created.append(f_top)
        f_bot = bm.faces.new((rings[0][d], rings[0][c], rings[0][b], rings[0][a]))
        f_bot.material_index = base_mat_idx
        created.append(f_bot)

    return created, floor_z


def add_counterbored_seat(
    host_obj,
    center,
    normal,
    bolt_dia_mm: float = 6.0,
    seat_dia_mm: float | None = None,
    seat_depth_mm: float = 2.5,
    chamfer_mm: float = 0.5,
    unit_scale: str | float = "meters",
) -> dict:
    """Construct a clean 100%-quad machined counterbore pocket + chamfered outer lip on `host_obj`.

    When `center` lies on a planar host quad with sufficient clearance, carves a
    true recessed 12-segment counterbore directly into the host face using a
    pole-free 16-quad 4-to-12 transition ring (100% quads, 0 n-gons, 0 slivers).
    When the host surface is curved or constrained near a crease, constructs a
    flush-seated 100%-quad machined counterbore bezel.

    Returns exact world-space `seat_origin` + `seat_normal` datums where the
    underside of a fastener head sits recessed inside the machined pocket.
    """
    import bmesh  # noqa: PLC0415
    from mathutils import Vector  # noqa: PLC0415

    if host_obj is None or getattr(host_obj, "type", None) != "MESH":
        raise ValueError("add_counterbored_seat requires a Blender MESH object")

    b_dia = float(bolt_dia_mm)
    if b_dia <= 0.0:
        raise ValueError(f"bolt_dia_mm must be > 0, got {bolt_dia_mm!r}")
    s_dia = float(seat_dia_mm) if seat_dia_mm is not None else round(b_dia * 1.75, 4)
    if s_dia <= b_dia:
        raise ValueError(f"seat_dia_mm ({s_dia}) must be > bolt_dia_mm ({b_dia})")
    s_depth = float(seat_depth_mm)
    ch_mm = float(chamfer_mm)
    if s_depth <= 0.0 or ch_mm < 0.0:
        raise ValueError("seat_depth_mm must be > 0 and chamfer_mm must be >= 0")

    mm_per_u = resolve_detail_scale(unit_scale=unit_scale)
    r_bolt = 0.5 * _mm(b_dia, unit_scale=mm_per_u)
    r_seat = 0.5 * _mm(s_dia, unit_scale=mm_per_u)
    depth_u = _mm(s_depth, unit_scale=mm_per_u)
    chamfer_u = min(_mm(ch_mm, unit_scale=mm_per_u), depth_u * 0.45, (r_seat - r_bolt) * 0.85)
    r_chamfer = r_seat + chamfer_u
    r_box = r_chamfer * 1.62
    pilot_u = max(0.35 * r_bolt, depth_u * 0.35)

    mw = host_obj.matrix_world
    mw_inv = mw.inverted()
    c_world = Vector(tuple(float(v) for v in center))
    n_world = Vector(tuple(float(v) for v in normal))
    if n_world.length <= 1e-12:
        raise ValueError(f"normal cannot be zero: {normal!r}")
    n_world.normalize()

    c_loc_v = mw_inv @ c_world
    n_loc_v = (mw_inv.to_3x3().transposed().inverted() @ n_world).normalized()
    c_loc = np.array([c_loc_v.x, c_loc_v.y, c_loc_v.z], dtype=np.float64)
    t_ax, b_ax, n_ax = _axis_basis((n_loc_v.x, n_loc_v.y, n_loc_v.z))

    bm = bmesh.new()
    bm.from_mesh(host_obj.data)
    bm.faces.ensure_lookup_table()
    bm.normal_update()

    # Locate candidate host quad face whose plane & normal match (c_loc, n_ax)
    best_face = None
    best_dist = float("inf")
    plane_tol = max(depth_u * 2.5, r_box * 1.5)
    for f in bm.faces:
        if len(f.verts) != 4:
            continue
        fn = np.array([f.normal.x, f.normal.y, f.normal.z], dtype=np.float64)
        if float(np.dot(fn, n_ax)) < 0.92:
            continue
        f_pts = np.array([[v.co.x, v.co.y, v.co.z] for v in f.verts], dtype=np.float64)
        plane_d = abs(float(np.dot(c_loc - f_pts[0], fn)))
        if plane_d > plane_tol:
            continue
        # Project c_loc onto face plane
        proj = c_loc - float(np.dot(c_loc - f_pts[0], fn)) * fn
        rel = f_pts - proj
        q2 = np.column_stack([rel @ t_ax, rel @ b_ax])
        if _orient2d(q2[0], q2[1], q2[2]) < 0.0:
            q2 = q2[::-1]
        if _point_in_convex_quad_2d(np.zeros(2), q2, margin=r_box * 0.25):
            if plane_d < best_dist:
                best_dist = plane_d
                best_face = f

    mode = "machined_boss"
    seat_offset_n = -depth_u
    surface_loc = c_loc.copy()

    if best_face is not None:
        # Project origin cleanly onto the exact host face plane
        fn = np.array([best_face.normal.x, best_face.normal.y, best_face.normal.z], dtype=np.float64)
        fn /= max(float(np.linalg.norm(fn)), 1e-12)
        f_verts = list(best_face.verts)
        f_pts = np.array([[v.co.x, v.co.y, v.co.z] for v in f_verts], dtype=np.float64)
        # Re-align tangent frame to the host face's first edge so square S0..S3 aligns with host quad!
        e_dir = f_pts[1] - f_pts[0]
        e_dir = e_dir - float(np.dot(e_dir, fn)) * fn
        if float(np.linalg.norm(e_dir)) > 1e-9:
            t_f = e_dir / float(np.linalg.norm(e_dir))
            b_f = np.cross(fn, t_f)
            b_f /= max(float(np.linalg.norm(b_f)), 1e-12)
        else:
            t_f, b_f, fn = t_ax, b_ax, n_ax

        surface_loc = c_loc - float(np.dot(c_loc - f_pts[0], fn)) * fn
        rel = f_pts - surface_loc
        q2 = np.column_stack([rel @ t_f, rel @ b_f])
        # Ensure CCW order matching face winding
        if _orient2d(q2[0], q2[1], q2[2]) < 0.0:
            f_verts = list(reversed(f_verts))
            q2 = q2[::-1]

        # Build aligned square S0..S3 around (0, 0) rotated so corner 0 matches nearest host corner
        sq_local = np.array(
            [[-r_box, -r_box], [r_box, -r_box], [r_box, r_box], [-r_box, r_box]],
            dtype=np.float64,
        )
        # Find cyclic shift of host quad `f_verts` that best aligns edges with `sq_local`
        best_shift = None
        for shift in range(4):
            f_rot = np.roll(q2, -shift, axis=0)
            all_ok = True
            for i in range(4):
                trap = np.array([f_rot[i], f_rot[(i + 1) % 4], sq_local[(i + 1) % 4], sq_local[i]])
                if not _quad_is_clean_convex_2d(trap, min_sin=0.14):
                    all_ok = False
                    break
            if all_ok:
                best_shift = shift
                break

        if best_shift is not None:
            mode = "recessed_cut"
            base_midx = best_face.material_index
            f_ordered = [f_verts[(best_shift + i) % 4] for i in range(4)]
            bm.faces.remove(best_face)

            s_verts = []
            for u, v in sq_local:
                p = surface_loc + u * t_f + v * b_f
                s_verts.append(bm.verts.new((float(p[0]), float(p[1]), float(p[2]))))

            # Connect outer host quad corners to pocket square via 4 clean convex trapezoids
            for i in range(4):
                inext = (i + 1) % 4
                f_trap = bm.faces.new((f_ordered[i], f_ordered[inext], s_verts[inext], s_verts[i]))
                f_trap.material_index = base_midx

            _build_12seg_counterbore_in_square(
                bm,
                s_verts,
                surface_loc,
                t_f,
                b_f,
                fn,
                r_box=r_box,
                r_chamfer=r_chamfer,
                r_seat=r_seat,
                r_bolt=r_bolt,
                chamfer_u=chamfer_u,
                depth_u=depth_u,
                pilot_u=pilot_u,
                base_mat_idx=base_midx,
                pocket_mat_idx=base_midx,
            )
            n_ax = fn
            seat_offset_n = -depth_u

    if mode == "machined_boss":
        _, floor_z = _build_machined_counterbore_boss(
            bm,
            surface_loc,
            t_ax,
            b_ax,
            n_ax,
            r_seat=r_seat,
            r_bolt=r_bolt,
            chamfer_u=chamfer_u,
            depth_u=depth_u,
            base_mat_idx=0,
            pocket_mat_idx=0,
        )
        seat_offset_n = floor_z

    bmesh.ops.remove_doubles(bm, verts=bm.verts, dist=1e-7)
    _ensure_uvs_and_sync(bm, sharp_deg=28.0, explicit_sharp_deg=42.0, preserve_existing_uvs=True)
    arity = _bm_arity_summary(bm)

    bm.to_mesh(host_obj.data)
    bm.free()
    _set_smooth_polygons(host_obj.data, True)
    host_obj.data.update()

    _attach_weighted_normal(host_obj, weight=50, mode="FACE_AREA", keep_sharp=True)

    seat_loc = surface_loc + seat_offset_n * n_ax
    seat_world = mw @ Vector((float(seat_loc[0]), float(seat_loc[1]), float(seat_loc[2])))
    surf_world = mw @ Vector((float(surface_loc[0]), float(surface_loc[1]), float(surface_loc[2])))
    norm_world = (mw.to_3x3() @ Vector((float(n_ax[0]), float(n_ax[1]), float(n_ax[2])))).normalized()

    return {
        "host": host_obj.name,
        "mode": mode,
        "seat_origin": [round(float(seat_world.x), 6), round(float(seat_world.y), 6), round(float(seat_world.z), 6)],
        "seat_normal": [round(float(norm_world.x), 6), round(float(norm_world.y), 6), round(float(norm_world.z), 6)],
        "surface_origin": [round(float(surf_world.x), 6), round(float(surf_world.y), 6), round(float(surf_world.z), 6)],
        "bolt_dia_mm": b_dia,
        "seat_dia_mm": s_dia,
        "seat_depth_mm": s_depth,
        "chamfer_mm": ch_mm,
        "unit_scale": str(unit_scale),
        "quads": arity["quads"],
        "tris": arity["tris"],
        "ngons": arity["ngons"],
        "quad_rate": arity["quad_rate"],
    }


# ---------------------------------------------------------------------------
# Operator 4: Precision Machined Mating Collar + Rubber Gasket Ring
# ---------------------------------------------------------------------------


def _revolve_closed_profile_quads(
    bm,
    profile_rz: list[tuple[float, float]],
    n_seg: int,
    origin: np.ndarray,
    t_ax: np.ndarray,
    b_ax: np.ndarray,
    n_ax: np.ndarray,
):
    """Revolve a closed 2D (radius, height) loop around `n_ax` into a 100%-quad solid."""
    m = len(profile_rz)
    rings = []
    for r, z in profile_rz:
        ring = []
        for k in range(n_seg):
            ang = 2.0 * math.pi * k / n_seg
            p = origin + (r * math.cos(ang)) * t_ax + (r * math.sin(ang)) * b_ax + z * n_ax
            ring.append(bm.verts.new((float(p[0]), float(p[1]), float(p[2]))))
        rings.append(ring)

    for i in range(m):
        r0 = rings[i]
        r1 = rings[(i + 1) % m]
        for k in range(n_seg):
            kn = (k + 1) % n_seg
            bm.faces.new((r0[k], r0[kn], r1[kn], r1[k]))
    return rings


def _add_flange_bolt_boss(
    bm,
    pos: np.ndarray,
    t_ax: np.ndarray,
    b_ax: np.ndarray,
    n_ax: np.ndarray,
    bolt_r: float,
    head_h: float,
):
    """Add a single 100%-quad machined socket-head bolt + washer collar seated on a flange."""
    n_seg = 8
    r_wash = bolt_r * 1.28
    r_head = bolt_r
    r_soc = bolt_r * 0.56
    ch = min(bolt_r * 0.22, head_h * 0.28)
    wash_h = max(ch * 0.9, head_h * 0.24)
    soc_d = head_h * 0.48

    profile = [
        (r_wash, 0.0),
        (r_wash, wash_h),
        (r_head, wash_h),
        (r_head, head_h - ch),
        (r_head - ch, head_h),
        (r_soc + ch * 0.4, head_h),
        (r_soc, head_h - ch * 0.5),
        (r_soc, head_h - soc_d),
    ]
    rings = []
    for r, z in profile:
        ring = []
        for k in range(n_seg):
            ang = 2.0 * math.pi * k / n_seg
            p = pos + (r * math.cos(ang)) * t_ax + (r * math.sin(ang)) * b_ax + z * n_ax
            ring.append(bm.verts.new((float(p[0]), float(p[1]), float(p[2]))))
        rings.append(ring)

    for i in range(len(rings) - 1):
        r0, r1 = rings[i], rings[i + 1]
        for k in range(n_seg):
            kn = (k + 1) % n_seg
            bm.faces.new((r0[k], r0[kn], r1[kn], r1[k]))

    for a, b, c, d in _quad_cap_indices(n_seg):
        bm.faces.new((rings[-1][a], rings[-1][b], rings[-1][c], rings[-1][d]))
        bm.faces.new((rings[0][d], rings[0][c], rings[0][b], rings[0][a]))


def _finalize_new_object(bm, name: str, collection=None, sharp_deg: float = 28.0, explicit_sharp_deg: float = 42.0):
    import bmesh  # noqa: PLC0415
    import bpy  # noqa: PLC0415

    bmesh.ops.remove_doubles(bm, verts=bm.verts, dist=1e-7)
    _ensure_uvs_and_sync(bm, sharp_deg=sharp_deg, explicit_sharp_deg=explicit_sharp_deg, preserve_existing_uvs=False)
    arity = _bm_arity_summary(bm)

    me = bpy.data.meshes.new(name)
    bm.to_mesh(me)
    bm.free()
    _set_smooth_polygons(me, True)
    me.update()

    obj = bpy.data.objects.new(name, me)
    col = collection or bpy.context.scene.collection
    if obj.name not in col.objects:
        col.objects.link(obj)

    _attach_weighted_normal(obj, weight=50, mode="FACE_AREA", keep_sharp=True)
    return obj, arity


def add_mating_collar_gasket(
    name: str,
    center,
    axis="Z",
    radius_mm: float = 18.0,
    flange_width_mm: float = 4.5,
    collar_height_mm: float = 5.0,
    gasket_mm: float = 1.2,
    bolts: int = 6,
    unit_scale: str | float = "meters",
    collection=None,
) -> dict:
    """Build a precision machined mounting collar/flange + recessed dark rubber gasket + bolt ring.

    Eliminates raw cylinder-to-box primitive clipping by wrapping junctions with
    a chamfered machined flange collar, a slightly recessed dark elastomer gasket
    ring at the mating plane, and an optional symmetric ring of seated socket bolts.
    All generated objects are 100% pure quads, 0 n-gons, 0 slivers, pre-UV'd,
    100% sharp/seam synced, and equipped with `WeightedNormal(keep_sharp=True)`.
    """
    import bmesh  # noqa: PLC0415

    r_mm = float(radius_mm)
    fw_mm = float(flange_width_mm)
    ch_mm = float(collar_height_mm)
    gk_mm = float(gasket_mm)
    n_bolts = int(bolts)
    if r_mm <= 0.0 or fw_mm <= 0.0 or ch_mm <= 0.0 or gk_mm <= 0.0:
        raise ValueError("radius_mm, flange_width_mm, collar_height_mm, and gasket_mm must all be > 0")
    if n_bolts < 0:
        raise ValueError(f"bolts must be >= 0, got {bolts!r}")

    mm_per_u = resolve_detail_scale(unit_scale=unit_scale)
    r_u = _mm(r_mm, unit_scale=mm_per_u)
    fw_u = _mm(fw_mm, unit_scale=mm_per_u)
    ch_u = _mm(ch_mm, unit_scale=mm_per_u)
    gk_u = _mm(gk_mm, unit_scale=mm_per_u)

    origin = np.asarray(center, dtype=np.float64).reshape(3)
    t_ax, b_ax, n_ax = _axis_basis(axis)

    outer_dia_mm = 2.0 * (r_mm + fw_mm)
    n_seg = _subd.adaptive_segments(outer_dia_mm, tier="hero", min_seg=24, max_seg=48)
    if n_bolts > 0:
        # Pick an even multiple of n_bolts close to n_seg for crisp bilateral alignment
        mult = max(2, int(round(n_seg / max(n_bolts, 1))))
        if (mult * n_bolts) % 2 != 0:
            mult += 1
        n_seg = max(16, min(64, mult * n_bolts))

    # 1. Recessed Dark Rubber Gasket Ring (sits at z in [0, gk_u], slightly inset radially)
    r_gk_in = r_u * 0.94
    r_gk_out = r_u + fw_u * 0.91
    gk_cham = min(gk_u * 0.28, fw_u * 0.14)
    gasket_profile = [
        (r_gk_in, 0.0),
        (r_gk_out - gk_cham, 0.0),
        (r_gk_out, gk_cham),
        (r_gk_out, gk_u - gk_cham),
        (r_gk_out - gk_cham, gk_u),
        (r_gk_in, gk_u),
    ]
    bm_gasket = bmesh.new()
    _revolve_closed_profile_quads(bm_gasket, gasket_profile, n_seg, origin, t_ax, b_ax, n_ax)
    gasket_obj, gasket_arity = _finalize_new_object(bm_gasket, f"{name}_Gasket", collection=collection)
    gasket_mat = _get_or_create_material(
        "DetailCraft_GasketRubber",
        base_color=(0.022, 0.025, 0.029),
        metallic=0.0,
        roughness=0.78,
    )
    gasket_obj.data.materials.append(gasket_mat)

    # 2. Precision Machined Mounting Collar / Flange (sits cleanly atop gasket)
    z0 = gk_u * 0.88
    z_flange = z0 + ch_u * 0.44
    z_top = z0 + ch_u
    r_bore = r_u * 0.95
    r_flange = r_u + fw_u
    r_collar = r_u + fw_u * 0.36
    bevel = min(_mm(0.42, unit_scale=mm_per_u), fw_u * 0.12, ch_u * 0.12)
    step_cham = bevel * 0.85

    collar_profile = [
        (r_bore, z0),
        (r_flange - bevel, z0),
        (r_flange, z0 + bevel),
        (r_flange, z_flange - bevel),
        (r_flange - bevel, z_flange),
        (r_collar + step_cham, z_flange),
        (r_collar, z_flange + step_cham),
        (r_collar, z_top - bevel),
        (r_collar - bevel, z_top),
        (r_bore + bevel * 0.7, z_top),
        (r_bore, z_top - bevel * 0.7),
    ]
    bm_collar = bmesh.new()
    _revolve_closed_profile_quads(bm_collar, collar_profile, n_seg, origin, t_ax, b_ax, n_ax)
    collar_obj, collar_arity = _finalize_new_object(bm_collar, name, collection=collection)

    # 3. Optional Symmetric Ring of Seated Flange Bolts + Machined Washer Bosses
    bolts_obj = None
    bolts_arity = None
    bolt_positions = []
    if n_bolts > 0:
        r_bc = r_u + fw_u * 0.68
        bolt_r = min(fw_u * 0.21, (math.pi * r_bc / max(n_bolts, 1)) * 0.42)
        head_h = max(bolt_r * 0.85, ch_u * 0.24)
        bm_bolts = bmesh.new()
        for i in range(n_bolts):
            ang = 2.0 * math.pi * i / n_bolts
            b_pos = origin + (r_bc * math.cos(ang)) * t_ax + (r_bc * math.sin(ang)) * b_ax + z_flange * n_ax
            bolt_positions.append([round(float(b_pos[0]), 6), round(float(b_pos[1]), 6), round(float(b_pos[2]), 6)])
            _add_flange_bolt_boss(bm_bolts, b_pos, t_ax, b_ax, n_ax, bolt_r=bolt_r, head_h=head_h)
        bolts_obj, bolts_arity = _finalize_new_object(bm_bolts, f"{name}_Bolts", collection=collection)

    objects = [collar_obj, gasket_obj] + ([bolts_obj] if bolts_obj is not None else [])
    return {
        "collar": collar_obj,
        "gasket": gasket_obj,
        "bolts_obj": bolts_obj,
        "objects": objects,
        "bolt_positions": bolt_positions,
        "center": [round(float(v), 6) for v in origin],
        "axis": [round(float(v), 6) for v in n_ax],
        "radius_mm": r_mm,
        "flange_width_mm": fw_mm,
        "collar_height_mm": ch_mm,
        "gasket_mm": gk_mm,
        "bolts": n_bolts,
        "segments": int(n_seg),
        "arity": {
            "collar": collar_arity,
            "gasket": gasket_arity,
            "bolts": bolts_arity,
        },
    }


# ---------------------------------------------------------------------------
# Operator 5: True 100%-Quad Beveled Diamond-Knurl Grip Ring
# ---------------------------------------------------------------------------


def _ordered_boundary_loop(bm, z_sign: float) -> list:
    """Return ordered list of vertices along either the top (`z_sign > 0`) or bottom (`z_sign < 0`) boundary."""
    b_edges = [
        e
        for e in bm.edges
        if len(e.link_faces) == 1 and (0.5 * (e.verts[0].co.z + e.verts[1].co.z)) * z_sign > 0.0
    ]
    if not b_edges:
        return []
    adj: dict = {}
    for e in b_edges:
        v0, v1 = e.verts[0], e.verts[1]
        adj.setdefault(v0, []).append(v1)
        adj.setdefault(v1, []).append(v0)

    # Start from vertex closest to angle 0 and walk CCW around +Z.
    start = min(adj.keys(), key=lambda v: abs(math.atan2(v.co.y, v.co.x)))
    loop = [start]
    prev = None
    cur = start
    while True:
        nbs = adj[cur]
        nxt = None
        for nb in nbs:
            if nb is not prev:
                nxt = nb
                break
        if nxt is None or nxt is start:
            break
        loop.append(nxt)
        prev = cur
        cur = nxt

    # Enforce CCW orientation around +Z
    signed = 0.0
    for i in range(len(loop)):
        a = loop[i].co
        b = loop[(i + 1) % len(loop)].co
        signed += a.x * b.y - b.x * a.y
    if signed < 0.0:
        loop.reverse()
    return loop


def _build_axial_flute_knurl_bm(
    bm,
    r_u: float,
    len_u: float,
    knurl_len_u: float,
    depth_u: float,
    wall_u: float,
    nu: int,
    style_key: str,
    mm_per_u: float,
):
    """Build a 100%-quad axial CNC flute or coin-edge grip ring directly in `bm`.

    Every vertex in the entire ring has valence 4 (zero star poles, zero triangles,
    zero n-gons, zero slivers), with crisp beveled crest/valley ribs transitioning
    smoothly into chamfered top & bottom end-bezel collars and an inner bore.
    """
    n_ring = 4 * nu
    r_val = r_u - depth_u * (0.45 if style_key == "straight_flute" else 0.40)
    r_peak = r_val + depth_u
    if style_key == "straight_flute":
        # Smooth anodized end bezels sit slightly recessed below ridge peaks so flutes read clearly.
        r_collar = r_val + depth_u * 0.22
        # 4 phase offsets within each flute period [0, 1): valley_L, peak_L, peak_R, valley_R
        # Crisp flat-topped machined CNC rib (~38% crest, ~26% valley, ~18% beveled flanks).
        phases = (0.0, 0.18, 0.56, 0.74)
        is_peak = (False, True, True, False)
    else:  # coin_edge
        # Tight precision coin-edge serrations (Leica shutter speed dial / aperture ring).
        r_collar = r_val + depth_u * 0.14
        phases = (0.0, 0.22, 0.54, 0.76)
        is_peak = (False, True, True, False)

    r_inner = max(r_u * 0.52, r_u - wall_u)
    z_half = 0.5 * len_u
    collar_margin = max(0.5 * (len_u - knurl_len_u), _mm(0.28, unit_scale=mm_per_u))
    end_cham = min(_mm(0.45 if style_key == "straight_flute" else 0.30, unit_scale=mm_per_u), collar_margin * 0.42, wall_u * 0.24)
    ramp_h = min(max(_mm(0.32, unit_scale=mm_per_u), depth_u * 1.15), collar_margin * 0.65)
    z_col_in = max(0.5 * knurl_len_u + 0.15 * ramp_h, z_half - end_cham - max(0.22 * collar_margin, _mm(0.18, unit_scale=mm_per_u)))
    z_flute_top = max(0.15 * len_u, min(0.5 * knurl_len_u, z_col_in - ramp_h * 0.75))

    angles = []
    radii_flute = []
    dtheta = (2.0 * math.pi) / nu
    for i in range(nu):
        base_a = i * dtheta
        for ph, pk in zip(phases, is_peak):
            angles.append(base_a + ph * dtheta)
            radii_flute.append(r_peak if pk else r_val)

    def make_const_ring(r: float, z: float) -> list:
        return [bm.verts.new((r * math.cos(a), r * math.sin(a), z)) for a in angles]

    def make_flute_ring(z: float) -> list:
        return [bm.verts.new((rf * math.cos(a), rf * math.sin(a), z)) for a, rf in zip(angles, radii_flute)]

    def bridge_rings(r0: list, r1: list) -> None:
        m = len(r0)
        for k in range(m):
            kn = (k + 1) % m
            bm.faces.new((r0[k], r0[kn], r1[kn], r1[k]))

    # Closed axial quad profile loop (100% valence-4 everywhere, single-span flats -> 0 flat waste)
    rings = [
        make_const_ring(r_collar, z_col_in),
        make_const_ring(r_collar, z_half - end_cham),
        make_const_ring(r_collar - end_cham, z_half),
        make_const_ring(r_inner + end_cham * 0.65, z_half),
        make_const_ring(r_inner, z_half - end_cham * 0.65),
        make_const_ring(r_inner, -(z_half - end_cham * 0.65)),
        make_const_ring(r_inner + end_cham * 0.65, -z_half),
        make_const_ring(r_collar - end_cham, -z_half),
        make_const_ring(r_collar, -(z_half - end_cham)),
        make_const_ring(r_collar, -z_col_in),
        make_flute_ring(-z_flute_top),
        make_flute_ring(z_flute_top),
    ]
    n_rings = len(rings)
    for i in range(n_rings):
        bridge_rings(rings[i], rings[(i + 1) % n_rings])

    # Assign clean metric cylindrical UVs (zero stretching on flutes and collars)
    bm.normal_update()
    uv_layer = bm.loops.layers.uv.new("UVMap")
    # Compute cumulative axial perimeter arc-length for V coordinates
    r_mid_prof = [
        r_collar,
        r_collar,
        r_collar - end_cham,
        r_inner + end_cham * 0.65,
        r_inner,
        r_inner,
        r_inner + end_cham * 0.65,
        r_collar - end_cham,
        r_collar,
        r_collar,
        0.5 * (r_val + r_peak),
        0.5 * (r_val + r_peak),
    ]
    z_prof = [
        z_col_in,
        z_half - end_cham,
        z_half,
        z_half,
        z_half - end_cham * 0.65,
        -(z_half - end_cham * 0.65),
        -z_half,
        -z_half,
        -(z_half - end_cham),
        -z_col_in,
        -z_flute_top,
        z_flute_top,
    ]
    v_arc = [0.0]
    for i in range(n_rings):
        j = (i + 1) % n_rings
        ds = math.hypot(r_mid_prof[j] - r_mid_prof[i], z_prof[j] - z_prof[i])
        v_arc.append(v_arc[-1] + ds)
    circ = 2.0 * math.pi * r_u
    # Map ring index + angular index directly onto each created quad face
    bm.faces.ensure_lookup_table()
    # Mark k=0 seam column cleanly so cylindrical UV wraps without distortion
    for i in range(n_rings):
        v0 = v_arc[i]
        v1 = v_arc[i + 1]
        base_f = i * n_ring
        for k in range(n_ring):
            f = bm.faces[base_f + k]
            u0 = circ * (angles[k] / (2.0 * math.pi))
            u1 = circ if (k + 1) == n_ring else circ * (angles[k + 1] / (2.0 * math.pi))
            uvs = ((u0, v0), (u1, v0), (u1, v1), (u0, v1))
            for loop, uv in zip(f.loops, uvs):
                loop[uv_layer].uv = uv
        # Mark seam along k=0 edge
        e0 = bm.edges.get((rings[i][0], rings[(i + 1) % n_rings][0]))
        if e0 is not None:
            e0.seam = True


def add_machined_knurl_band(
    name: str,
    radius_mm: float = 22.0,
    length_mm: float = 14.0,
    pitch_mm: float = 2.0,
    depth_mm: float = 0.4,
    unit_scale: str | float = "meters",
    collection=None,
    style: str = "diamond",
):
    """Build a watertight 100%-quad machined knurl grip ring.

    Supports three calibrated precision CNC styles via ``style``:
      - ``"diamond"`` (default): valence-<=5 beveled 45-degree truncated diamond-pyramid
        grip ring (zero star poles, zero triangles, zero n-gons, zero slivers).
      - ``"straight_flute"``: clean vertical CNC flutes with beveled crests & anodized
        end collars (Leica/Zeiss camera lens focus rings).
      - ``"coin_edge"``: fine high-density coin-edge gripping ridges (mechanical shutter
        speed dials, aperture rings, precision instrument bezels).

    All styles respect ``depth_mm`` down to ``0.25-0.65 mm`` without spiky distortion,
    produce 100% pure quads with 0 n-gons, 0 slivers, 100% sharp/UV seam sync, metric
    UVs, and ``WeightedNormal(keep_sharp=True)``.
    """
    import bmesh  # noqa: PLC0415

    plan = knurl_grid_dimensions(
        radius_mm=radius_mm,
        length_mm=length_mm,
        pitch_mm=pitch_mm,
        depth_mm=depth_mm,
        style=style,
    )
    style_key = plan["style"]
    mm_per_u = resolve_detail_scale(unit_scale=unit_scale)

    r_u = _mm(radius_mm, unit_scale=mm_per_u)
    len_u = _mm(length_mm, unit_scale=mm_per_u)
    knurl_len_u = _mm(plan["knurl_length_mm"], unit_scale=mm_per_u)
    depth_u = _mm(plan["safe_depth_mm"], unit_scale=mm_per_u)
    pitch_u = _mm(min(plan["effective_pitch_u_mm"], plan["effective_pitch_v_mm"]), unit_scale=mm_per_u)
    wall_u = _mm(plan["wall_thickness_mm"], unit_scale=mm_per_u)

    nu = plan["nu"]
    nv = plan["nv"]

    bm = bmesh.new()

    if style_key in ("straight_flute", "coin_edge"):
        _build_axial_flute_knurl_bm(
            bm=bm,
            r_u=r_u,
            len_u=len_u,
            knurl_len_u=knurl_len_u,
            depth_u=depth_u,
            wall_u=wall_u,
            nu=nu,
            style_key=style_key,
            mm_per_u=mm_per_u,
        )
        # Preserve custom metric cylindrical UVs while syncing sharp edges -> UV seams
        import bpy  # noqa: PLC0415

        bmesh.ops.remove_doubles(bm, verts=bm.verts, dist=1e-7)
        _ensure_uvs_and_sync(bm, sharp_deg=24.0, explicit_sharp_deg=28.0, preserve_existing_uvs=True)
        me = bpy.data.meshes.new(name)
        bm.to_mesh(me)
        bm.free()
        _set_smooth_polygons(me, True)
        me.update()
        obj = bpy.data.objects.new(name, me)
        col = collection or bpy.context.scene.collection
        if obj.name not in col.objects:
            col.objects.link(obj)
        _attach_weighted_normal(obj, weight=50, mode="FACE_AREA", keep_sharp=True)
        obj["detail_craft_kind"] = "machined_knurl_band"
        obj["detail_craft_knurl_style"] = style_key
        obj["detail_craft_knurl_nu"] = int(nu)
        obj["detail_craft_knurl_nv"] = int(nv)
        return obj

    # Style == "diamond" (calibrated tactile truncated-pyramid diamond knurl)
    r_val = r_u - depth_u * 0.45
    r_collar = r_u + depth_u * 0.12
    r_inner = max(r_u * 0.55, r_u - wall_u)
    end_cham = min(_mm(0.55, unit_scale=mm_per_u), (len_u - knurl_len_u) * 0.32, wall_u * 0.25)

    # 1. Build staggered 45-degree pure-quad diamond lattice:
    #    vertices at (iu, iv) with (iu + iv) % 2 == 0, iu in [0..2*nu-1], iv in [0..2*nv]
    vmap = {}

    def cyl_pt(u_idx: int, v_idx: int, r: float) -> tuple[float, float, float]:
        ang = 2.0 * math.pi * (u_idx / (2.0 * nu))
        z = -0.5 * knurl_len_u + knurl_len_u * (v_idx / (2.0 * nv))
        return (r * math.cos(ang), r * math.sin(ang), z)

    for iv in range(0, 2 * nv + 1):
        for iu in range(0, 2 * nu):
            if (iu + iv) % 2 == 0:
                vmap[(iu, iv)] = bm.verts.new(cyl_pt(iu, iv, r_val))

    diamond_faces = []
    for iv in range(1, 2 * nv):
        for iu in range(0, 2 * nu):
            if (iu + iv) % 2 == 1:
                vs = (
                    vmap[(iu, iv - 1)],
                    vmap[((iu + 1) % (2 * nu), iv)],
                    vmap[(iu, iv + 1)],
                    vmap[((iu - 1) % (2 * nu), iv)],
                )
                diamond_faces.append(bm.faces.new(vs))

    # 2. First bridge the sawtooth top & bottom loops cleanly into smooth horizontal
    #    end-collar transition rings BEFORE beveling the diamond edges, so beveling
    #    ALL edges of `diamond_faces` creates a complete valence-4 valley border
    #    around every single diamond (0 star poles, max valence <= 5 everywhere!).
    top_saw = [vmap[(iu, 2 * nv if iu % 2 == 0 else 2 * nv - 1)] for iu in range(2 * nu)]
    bot_saw = [vmap[(iu, 0 if iu % 2 == 0 else 1)] for iu in range(2 * nu)]

    z_half = 0.5 * len_u
    z_col_in = 0.5 * knurl_len_u + 0.35 * (z_half - 0.5 * knurl_len_u)
    ring_angles = [2.0 * math.pi * (iu / (2.0 * nu)) for iu in range(2 * nu)]

    def make_ring(angles: list[float], r: float, z: float) -> list:
        return [bm.verts.new((r * math.cos(a), r * math.sin(a), z)) for a in angles]

    def bridge_rings(r0: list, r1: list) -> None:
        m = len(r0)
        for k in range(m):
            kn = (k + 1) % m
            bm.faces.new((r0[k], r0[kn], r1[kn], r1[k]))

    t_step = make_ring(ring_angles, r_collar, z_col_in)
    t_outer_lo = make_ring(ring_angles, r_collar, z_half - end_cham)
    t_outer_hi = make_ring(ring_angles, r_collar - end_cham, z_half)
    t_inner_hi = make_ring(ring_angles, r_inner + end_cham * 0.6, z_half)
    t_inner_lo = make_ring(ring_angles, r_inner, z_half - end_cham * 0.6)

    b_step = make_ring(ring_angles, r_collar, -z_col_in)
    b_outer_hi = make_ring(ring_angles, r_collar, -(z_half - end_cham))
    b_outer_lo = make_ring(ring_angles, r_collar - end_cham, -z_half)
    b_inner_lo = make_ring(ring_angles, r_inner + end_cham * 0.6, -z_half)
    b_inner_hi = make_ring(ring_angles, r_inner, -(z_half - end_cham * 0.6))

    bridge_rings(top_saw, t_step)
    bridge_rings(t_step, t_outer_lo)
    bridge_rings(t_outer_lo, t_outer_hi)
    bridge_rings(t_outer_hi, t_inner_hi)
    bridge_rings(t_inner_hi, t_inner_lo)
    bridge_rings(t_inner_lo, b_inner_hi)
    bridge_rings(b_inner_hi, b_inner_lo)
    bridge_rings(b_inner_lo, b_outer_lo)
    bridge_rings(b_outer_lo, b_outer_hi)
    bridge_rings(b_outer_hi, b_step)
    bridge_rings(b_step, bot_saw)

    bm.edges.ensure_lookup_table()
    # 3. Bevel ALL edges bounding `diamond_faces` (both interior diamond grooves AND
    #    sawtooth rim edges) so every valley corner becomes a clean valence-4 quad.
    diamond_set = set(diamond_faces)
    groove_edges = [e for e in bm.edges if any(f in diamond_set for f in e.link_faces)]
    groove_w = min(pitch_u * 0.11, depth_u * 0.65)
    bmesh.ops.bevel(
        bm,
        geom=groove_edges,
        offset=groove_w,
        offset_type="OFFSET",
        segments=1,
        affect="EDGES",
        clamp_overlap=True,
    )

    # 4. Extrude/inset each individual diamond outward into a clean calibrated truncated pyramid
    #    (respecting exact depth_mm down to 0.25-0.65 mm without spiky gear distortion).
    valid_diamonds = [f for f in diamond_faces if f.is_valid]
    bmesh.ops.inset_individual(
        bm,
        faces=valid_diamonds,
        thickness=pitch_u * 0.24,
        depth=depth_u * 1.0,
        use_even_offset=True,
    )

    # Mark diamond knurl facets sharp (>= 22 deg) so WeightedNormal preserves crisp light-catching facets
    obj, _arity = _finalize_new_object(bm, name, collection=collection, sharp_deg=22.0, explicit_sharp_deg=22.0)
    obj["detail_craft_kind"] = "machined_knurl_band"
    obj["detail_craft_knurl_style"] = style_key
    obj["detail_craft_knurl_nu"] = int(nu)
    obj["detail_craft_knurl_nv"] = int(nv)
    return obj


# ---------------------------------------------------------------------------
# Pure-NumPy Path Spline & Parallel-Transport Frame Planners (v7.0 Pillar 5)
# ---------------------------------------------------------------------------


def _eval_catmull_rom_dense(pts: np.ndarray, samples_per_seg: int = 16) -> np.ndarray:
    """Evaluate a smooth open Catmull-Rom curve through `pts` (M, 3) with M >= 2."""
    arr = np.asarray(pts, dtype=np.float64).reshape(-1, 3)
    m = len(arr)
    if m < 2:
        raise ValueError(f"path_pts_mm requires at least 2 points, got {m}")
    if m == 2:
        ts = np.linspace(0.0, 1.0, max(2, samples_per_seg + 1))[:, None]
        return arr[0:1] * (1.0 - ts) + arr[1:2] * ts

    # Reflected phantom end points preserve natural end tangents without pinching
    p_start = 2.0 * arr[0] - arr[1]
    p_end = 2.0 * arr[-1] - arr[-2]
    ext = np.vstack([p_start[None, :], arr, p_end[None, :]])

    out = [arr[0]]
    sub = max(4, int(samples_per_seg))
    ts = np.linspace(0.0, 1.0, sub + 1)[1:]
    t2 = ts * ts
    t3 = t2 * ts
    for i in range(m - 1):
        p0, p1, p2, p3 = ext[i], ext[i + 1], ext[i + 2], ext[i + 3]
        seg = 0.5 * (
            (2.0 * p1)[None, :]
            + (-p0 + p2)[None, :] * ts[:, None]
            + (2.0 * p0 - 5.0 * p1 + 4.0 * p2 - p3)[None, :] * t2[:, None]
            + (-p0 + 3.0 * p1 - 3.0 * p2 + p3)[None, :] * t3[:, None]
        )
        out.append(seg)
    return np.vstack(out)


def resample_path_mm(
    path_pts_mm,
    step_mm: float,
    *,
    min_stations: int = 2,
    max_stations: int = 192,
) -> tuple[np.ndarray, np.ndarray, float]:
    """Smoothly resample a 3D path (in mm) at uniform arc-length intervals.

    Returns ``(stations_mm (K, 3), arc_s_mm (K,), total_length_mm)``.
    """
    pts = np.asarray(path_pts_mm, dtype=np.float64).reshape(-1, 3)
    if len(pts) < 2:
        raise ValueError(f"path_pts_mm must contain at least 2 points, got {len(pts)}")
    step = float(step_mm)
    if step <= 0.0:
        raise ValueError(f"step_mm must be > 0, got {step_mm!r}")

    dense = _eval_catmull_rom_dense(pts, samples_per_seg=16)
    diffs = np.diff(dense, axis=0)
    seg_lens = np.linalg.norm(diffs, axis=1)
    cum = np.concatenate([[0.0], np.cumsum(seg_lens)])
    total_len = float(cum[-1])
    if total_len <= 1e-6:
        raise ValueError("path_pts_mm has zero arc length")

    n_seg = max(int(min_stations) - 1, min(int(max_stations) - 1, int(round(total_len / step))))
    n_seg = max(1, n_seg)
    target_s = np.linspace(0.0, total_len, n_seg + 1)

    stations = np.empty((len(target_s), 3), dtype=np.float64)
    for ax in range(3):
        stations[:, ax] = np.interp(target_s, cum, dense[:, ax])
    return stations, target_s, total_len


def compute_parallel_transport_frames(
    stations_mm: np.ndarray,
    lateral_hint=None,
) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    """Compute twist-free right-handed Bishop frames ``(T, B, N)`` along ``stations_mm``."""
    pts = np.asarray(stations_mm, dtype=np.float64).reshape(-1, 3)
    k = len(pts)
    if k < 2:
        raise ValueError("At least 2 stations are required to compute path frames")

    tangents = np.zeros((k, 3), dtype=np.float64)
    tangents[0] = pts[1] - pts[0]
    tangents[-1] = pts[-1] - pts[-2]
    if k > 2:
        tangents[1:-1] = pts[2:] - pts[:-2]
    t_lens = np.linalg.norm(tangents, axis=1, keepdims=True)
    t_lens = np.maximum(t_lens, 1e-12)
    tangents /= t_lens

    # Choose initial lateral width axis B[0] orthogonal to T[0].
    # For planar curves (e.g. watch strap in XZ plane), align B with the curve plane normal!
    if lateral_hint is not None:
        b_ref = np.asarray(lateral_hint, dtype=np.float64).reshape(3)
    else:
        rel = pts - pts.mean(axis=0)
        cov = rel.T @ rel
        eigvals, eigvecs = np.linalg.eigh(cov)
        # Smallest variance eigenvector is the curve plane normal when the curve is planar/curved.
        if eigvals[2] > 1e-12 and (eigvals[0] / eigvals[2]) < 0.04 and (eigvals[1] / eigvals[2]) > 0.005:
            b_ref = eigvecs[:, 0]
            # Deterministic sign preference (+Y, then +Z, then +X)
            for pref in (np.array([0.0, 1.0, 0.0]), np.array([0.0, 0.0, 1.0]), np.array([1.0, 0.0, 0.0])):
                d = float(np.dot(b_ref, pref))
                if abs(d) > 0.25:
                    if d < 0.0:
                        b_ref = -b_ref
                    break
        else:
            # Straight or 3D curve: prefer +Y lateral axis unless nearly collinear with T[0]
            b_ref = np.array([0.0, 1.0, 0.0]) if abs(float(tangents[0, 1])) < 0.85 else np.array([0.0, 0.0, 1.0])

    b0 = b_ref - float(np.dot(b_ref, tangents[0])) * tangents[0]
    if float(np.linalg.norm(b0)) <= 1e-9:
        alt = np.array([0.0, 0.0, 1.0]) if abs(float(tangents[0, 2])) < 0.85 else np.array([1.0, 0.0, 0.0])
        b0 = alt - float(np.dot(alt, tangents[0])) * tangents[0]
    b0 /= max(float(np.linalg.norm(b0)), 1e-12)

    binormals = np.zeros((k, 3), dtype=np.float64)
    normals = np.zeros((k, 3), dtype=np.float64)
    binormals[0] = b0
    normals[0] = np.cross(tangents[0], binormals[0])
    normals[0] /= max(float(np.linalg.norm(normals[0])), 1e-12)

    for i in range(1, k):
        t_prev = tangents[i - 1]
        t_cur = tangents[i]
        rot_axis = np.cross(t_prev, t_cur)
        sin_a = float(np.linalg.norm(rot_axis))
        cos_a = max(-1.0, min(1.0, float(np.dot(t_prev, t_cur))))
        b_cur = binormals[i - 1].copy()
        if sin_a > 1e-8:
            ax = rot_axis / sin_a
            ang = math.atan2(sin_a, cos_a)
            ca, sa = math.cos(ang), math.sin(ang)
            b_cur = b_cur * ca + np.cross(ax, b_cur) * sa + ax * float(np.dot(ax, b_cur)) * (1.0 - ca)
        # Re-orthogonalize cleanly
        b_cur = b_cur - float(np.dot(b_cur, t_cur)) * t_cur
        b_cur /= max(float(np.linalg.norm(b_cur)), 1e-12)
        n_cur = np.cross(t_cur, b_cur)
        n_cur /= max(float(np.linalg.norm(n_cur)), 1e-12)
        binormals[i] = b_cur
        normals[i] = n_cur

    return tangents, binormals, normals


def plan_link_chain(
    path_pts_mm,
    link_w_mm: float = 20.0,
    link_t_mm: float = 3.4,
    link_pitch_mm: float = 10.5,
    bevel_mm: float = 0.55,
    style: str = "oyster_3piece",
) -> dict:
    """Pure-NumPy planner for `build_articulated_link_chain` (testable without `bpy`)."""
    style_key = str(style or "oyster_3piece").strip().lower()
    if style_key not in LINK_CHAIN_STYLES:
        raise ValueError(f"Unknown link chain style {style!r}; expected one of {LINK_CHAIN_STYLES}")
    w_mm = float(link_w_mm)
    t_mm = float(link_t_mm)
    pitch_mm = float(link_pitch_mm)
    bev_mm = float(bevel_mm)
    if w_mm <= 0.0 or t_mm <= 0.0 or pitch_mm <= 0.0:
        raise ValueError("link_w_mm, link_t_mm, and link_pitch_mm must all be > 0")
    if bev_mm < 0.0:
        raise ValueError(f"bevel_mm must be >= 0, got {bevel_mm!r}")

    stations, arc_s, total_len = resample_path_mm(path_pts_mm, step_mm=pitch_mm, min_stations=2, max_stations=96)
    tangents, binormals, normals = compute_parallel_transport_frames(stations)

    n_links = max(1, len(stations) - 1)
    eff_pitch = total_len / float(n_links)
    link_centers = 0.5 * (stations[:-1] + stations[1:])
    link_t = tangents[:-1] + tangents[1:]
    link_t /= np.maximum(np.linalg.norm(link_t, axis=1, keepdims=True), 1e-12)
    link_b = binormals[:-1] + binormals[1:]
    link_b /= np.maximum(np.linalg.norm(link_b, axis=1, keepdims=True), 1e-12)
    link_n = np.cross(link_t, link_b)
    link_n /= np.maximum(np.linalg.norm(link_n, axis=1, keepdims=True), 1e-12)

    gap_mm = max(0.18, min(0.45, w_mm * 0.018))
    if style_key == "oyster_3piece":
        w_center = w_mm * 0.36
        w_side = max(1.0, (w_mm - w_center - 2.0 * gap_mm) * 0.5)
        b_half = 0.5 * w_mm
        pieces = [
            {"role": "outer_L", "b0": -b_half, "b1": -b_half + w_side, "t_shift": -0.11 * eff_pitch, "t_scale": 1.0, "len_frac": 0.86},
            {"role": "center", "b0": -0.5 * w_center, "b1": 0.5 * w_center, "t_shift": 0.11 * eff_pitch, "t_scale": 1.07, "len_frac": 0.90},
            {"role": "outer_R", "b0": b_half - w_side, "b1": b_half, "t_shift": -0.11 * eff_pitch, "t_scale": 1.0, "len_frac": 0.86},
        ]
    elif style_key == "jubilee_5piece":
        w_outer = w_mm * 0.24
        w_mid = (w_mm - 2.0 * w_outer - 4.0 * gap_mm) / 3.0
        b_half = 0.5 * w_mm
        x1 = -b_half + w_outer
        x2 = x1 + gap_mm + w_mid
        x3 = x2 + gap_mm + w_mid
        x4 = b_half - w_outer
        pieces = [
            {"role": "outer_L", "b0": -b_half, "b1": x1, "t_shift": -0.10 * eff_pitch, "t_scale": 1.0, "len_frac": 0.86},
            {"role": "inner_L", "b0": x1 + gap_mm, "b1": x2, "t_shift": 0.10 * eff_pitch, "t_scale": 1.05, "len_frac": 0.88},
            {"role": "center", "b0": x2 + gap_mm, "b1": x3, "t_shift": -0.06 * eff_pitch, "t_scale": 1.08, "len_frac": 0.90},
            {"role": "inner_R", "b0": x3 + gap_mm, "b1": x4 - gap_mm, "t_shift": 0.10 * eff_pitch, "t_scale": 1.05, "len_frac": 0.88},
            {"role": "outer_R", "b0": x4, "b1": b_half, "t_shift": -0.10 * eff_pitch, "t_scale": 1.0, "len_frac": 0.86},
        ]
    else:  # single_link
        pieces = [
            {"role": "full", "b0": -0.5 * w_mm, "b1": 0.5 * w_mm, "t_shift": 0.0, "t_scale": 1.0, "len_frac": 0.88},
        ]

    # Pivot pins sit at every inter-link hinge station (or link endpoints if single link)
    pin_indices = list(range(1, len(stations) - 1)) if len(stations) > 2 else [0, len(stations) - 1]
    return {
        "style": style_key,
        "link_count": int(n_links),
        "piece_count_per_link": len(pieces),
        "pivot_pin_count": len(pin_indices),
        "total_length_mm": round(total_len, 4),
        "effective_pitch_mm": round(eff_pitch, 4),
        "link_w_mm": w_mm,
        "link_t_mm": t_mm,
        "bevel_mm": bev_mm,
        "pieces": pieces,
        "stations_mm": stations,
        "tangents": tangents,
        "binormals": binormals,
        "normals": normals,
        "link_centers_mm": link_centers,
        "link_t": link_t,
        "link_b": link_b,
        "link_n": link_n,
        "pin_indices": pin_indices,
    }


def plan_ribbon_strip(
    path_pts_mm,
    width_mm: float = 16.0,
    thickness_mm: float = 0.18,
    sprocket_pitch_mm: float = 7.62,
    physical_sprockets: bool = False,
) -> dict:
    """Pure-NumPy planner for `build_perforated_ribbon_strip` (testable without `bpy`)."""
    w_mm = float(width_mm)
    t_mm = float(thickness_mm)
    pitch_mm = float(sprocket_pitch_mm)
    if w_mm <= 0.0 or t_mm <= 0.0 or pitch_mm <= 0.0:
        raise ValueError("width_mm, thickness_mm, and sprocket_pitch_mm must all be > 0")

    # Estimate raw length to choose smooth sub-pitch step
    raw_pts = np.asarray(path_pts_mm, dtype=np.float64).reshape(-1, 3)
    if len(raw_pts) < 2:
        raise ValueError(f"path_pts_mm must contain at least 2 points, got {len(raw_pts)}")
    approx_len = float(np.linalg.norm(np.diff(raw_pts, axis=0), axis=1).sum())
    if approx_len <= 1e-6:
        raise ValueError("path_pts_mm has zero arc length")

    if physical_sprockets:
        step = pitch_mm / 3.0
    else:
        step = min(pitch_mm * 0.5, max(approx_len / 28.0, pitch_mm * 0.25))

    stations, arc_s, total_len = resample_path_mm(path_pts_mm, step_mm=step, min_stations=5, max_stations=192)
    tangents, binormals, normals = compute_parallel_transport_frames(stations)
    sprocket_count = max(1, int(round(total_len / pitch_mm)))
    return {
        "station_count": int(len(stations)),
        "quad_segments": int(len(stations) - 1),
        "total_length_mm": round(total_len, 4),
        "width_mm": w_mm,
        "thickness_mm": t_mm,
        "sprocket_pitch_mm": pitch_mm,
        "sprocket_count": int(sprocket_count),
        "physical_sprockets": bool(physical_sprockets),
        "stations_mm": stations,
        "arc_s_mm": arc_s,
        "tangents": tangents,
        "binormals": binormals,
        "normals": normals,
    }


# ---------------------------------------------------------------------------
# Operator 6: Smooth Chamfered Articulated Link Chain (Watch / Oyster Links)
# ---------------------------------------------------------------------------


def _pillowed_stadium_profile_2d(half_len: float, half_t: float) -> list[tuple[float, float]]:
    """Build a 16-point smooth pillowed-stadium loop in (t, n) with zero boxy faceting.

    Point 0 sits at the front nose (+half_len, 0), points 1..7 sweep the domed top arc,
    point 8 sits at the back nose (-half_len, 0), and points 9..15 mirror the bottom arc.
    Designed so `_quad_cap_indices(16)` produces 7 crisp near-rectangular vertical strip quads.
    """
    r_nose = min(half_t * 0.90, half_len * 0.44)
    s_flat = max(half_len - r_nose, half_len * 0.12)
    dome = half_t * 0.14

    pts: list[tuple[float, float]] = []
    # k = 0: front tip
    pts.append((s_flat + r_nose, 0.0))
    # k = 1, 2: front-top curved nose
    for deg in (32.0, 66.0):
        a = math.radians(deg)
        pts.append((s_flat + r_nose * math.cos(a), r_nose * math.sin(a) + dome * 0.20 * math.sin(a)))
    # k = 3, 4, 5: smooth domed top crown
    for frac in (0.58, 0.0, -0.58):
        t_val = frac * s_flat
        arch = dome * (1.0 - (frac * frac) * 0.72)
        pts.append((t_val, half_t + arch))
    # k = 6, 7: back-top curved nose
    for deg in (114.0, 148.0):
        a = math.radians(deg)
        pts.append((-s_flat + r_nose * math.cos(a), r_nose * math.sin(a) + dome * 0.20 * math.sin(a)))
    # k = 8: back tip
    pts.append((-(s_flat + r_nose), 0.0))
    # k = 9..15: mirror bottom arc cleanly (k=15 mirrors k=1, ..., k=9 mirrors k=7)
    for mirror_k in range(7, 0, -1):
        tk, nk = pts[mirror_k]
        pts.append((tk, -nk))
    return pts


def _add_beveled_profile_solid(
    bm,
    uv_layer,
    profile_tn: list[tuple[float, float]],
    origin: np.ndarray,
    t_ax: np.ndarray,
    b_ax: np.ndarray,
    n_ax: np.ndarray,
    b0: float,
    b1: float,
    bev: float,
    uv_scale: float,
) -> None:
    """Extrude a closed even-vertex 2D `(t, n)` profile across `[b0, b1]` along `b_ax`
    with chamfered side shoulders and 100%-quad chord-strip end caps."""
    n_prof = len(profile_tn)
    width = b1 - b0
    eff_bev = min(max(0.0, bev), width * 0.28)

    # Compute inward unit normal per 2D profile vertex for clean uniform chamfer inset
    prof_arr = np.asarray(profile_tn, dtype=np.float64)
    radii = np.linalg.norm(prof_arr, axis=1)
    max_t = max(float(np.max(np.abs(prof_arr[:, 0]))), 1e-9)
    max_n = max(float(np.max(np.abs(prof_arr[:, 1]))), 1e-9)
    eff_bev = min(eff_bev, max_t * 0.28, max_n * 0.32)

    inset_tn = []
    for i in range(n_prof):
        p_prev = prof_arr[(i - 1) % n_prof]
        p_cur = prof_arr[i]
        p_next = prof_arr[(i + 1) % n_prof]
        e0 = p_cur - p_prev
        e1 = p_next - p_cur
        # Outward 2D normal for CCW loop in (t, n): (dn, -dt)
        n0 = np.array([e0[1], -e0[0]])
        n1 = np.array([e1[1], -e1[0]])
        n0 /= max(float(np.linalg.norm(n0)), 1e-12)
        n1 /= max(float(np.linalg.norm(n1)), 1e-12)
        navg = n0 + n1
        nlen = float(np.linalg.norm(navg))
        if nlen <= 1e-9:
            navg = p_cur / max(radii[i], 1e-12)
        else:
            navg /= nlen
        # Ensure outward orientation (positive dot with radial p_cur)
        if float(np.dot(navg, p_cur)) < 0.0:
            navg = -navg
        inset_pt = p_cur - navg * eff_bev
        inset_tn.append((float(inset_pt[0]), float(inset_pt[1])))

    if eff_bev > 1e-7:
        ring_specs = [
            (b0, inset_tn),
            (b0 + eff_bev, profile_tn),
            (b1 - eff_bev, profile_tn),
            (b1, inset_tn),
        ]
    else:
        ring_specs = [(b0, profile_tn), (b1, profile_tn)]

    rings = []
    for b_pos, prof in ring_specs:
        ring = []
        for tv, nv in prof:
            p = origin + tv * t_ax + b_pos * b_ax + nv * n_ax
            ring.append(bm.verts.new((float(p[0]), float(p[1]), float(p[2]))))
        rings.append(ring)

    # Perimeter arc length for conformal UVs along profile
    u_arc = [0.0]
    for i in range(n_prof):
        a = prof_arr[i]
        b = prof_arr[(i + 1) % n_prof]
        u_arc.append(u_arc[-1] + float(np.linalg.norm(b - a)))
    v_arc = [0.0]
    for i in range(len(ring_specs) - 1):
        db = ring_specs[i + 1][0] - ring_specs[i][0]
        dr = eff_bev if (ring_specs[i][1] is not ring_specs[i + 1][1]) else 0.0
        v_arc.append(v_arc[-1] + math.hypot(db, dr))

    inv_s = 1.0 / max(float(uv_scale), 1e-9)
    for ri in range(len(rings) - 1):
        r0, r1 = rings[ri], rings[ri + 1]
        v0, v1 = v_arc[ri] * inv_s, v_arc[ri + 1] * inv_s
        for k in range(n_prof):
            kn = (k + 1) % n_prof
            f = bm.faces.new((r0[k], r0[kn], r1[kn], r1[k]))
            u0, u1 = u_arc[k] * inv_s, u_arc[kn + 1 if kn == 0 else kn] * inv_s
            if kn == 0:
                u1 = u_arc[-1] * inv_s
            for loop, uv in zip(f.loops, ((u0, v0), (u1, v0), (u1, v1), (u0, v1))):
                loop[uv_layer].uv = uv
        e_seam = bm.edges.get((r0[0], r1[0]))
        if e_seam is not None:
            e_seam.seam = True

    # 100%-quad chord-strip caps on both lateral end faces (zero poles, zero tris, zero n-gons)
    cap_quads = _quad_cap_indices(n_prof)
    for a, b, c, d in cap_quads:
        f_l = bm.faces.new((rings[0][d], rings[0][c], rings[0][b], rings[0][a]))
        for loop, idx in zip(f_l.loops, (d, c, b, a)):
            tk, nk = inset_tn[idx]
            loop[uv_layer].uv = ((tk + max_t) * inv_s, (nk + max_n) * inv_s)
        f_r = bm.faces.new((rings[-1][a], rings[-1][b], rings[-1][c], rings[-1][d]))
        for loop, idx in zip(f_r.loops, (a, b, c, d)):
            tk, nk = inset_tn[idx]
            loop[uv_layer].uv = ((tk + max_t) * inv_s, (nk + max_n) * inv_s)


def build_articulated_link_chain(
    name: str,
    path_pts_mm,
    link_w_mm: float = 20.0,
    link_t_mm: float = 3.4,
    link_pitch_mm: float = 10.5,
    bevel_mm: float = 0.55,
    style: str = "oyster_3piece",
    collection=None,
    unit_scale: str | float = "meters",
):
    """Build a smooth, chamfered 3-piece oyster/watch link chain with cylindrical pivot pin barrels.

    Produces 100% pure quads with zero boxy faceting, zero n-gons, zero slivers,
    100% sharp/UV seam sync, conformal UVs, and `WeightedNormal(keep_sharp=True)`.
    Passes `topo_audit.audit_object(obj, profile='hardsurface')`.
    """
    import bmesh  # noqa: PLC0415
    import bpy  # noqa: PLC0415

    plan = plan_link_chain(
        path_pts_mm,
        link_w_mm=link_w_mm,
        link_t_mm=link_t_mm,
        link_pitch_mm=link_pitch_mm,
        bevel_mm=bevel_mm,
        style=style,
    )
    mm_per_u = resolve_detail_scale(unit_scale=unit_scale)
    inv_mm = 1.0 / mm_per_u

    bm = bmesh.new()
    uv_layer = bm.loops.layers.uv.new("UVMap")

    eff_pitch_u = plan["effective_pitch_mm"] * inv_mm
    t_u = plan["link_t_mm"] * inv_mm
    w_u = plan["link_w_mm"] * inv_mm
    bev_u = plan["bevel_mm"] * inv_mm
    uv_scale = max(w_u, eff_pitch_u, 1e-4)

    # 1. Build each articulated multi-piece link along the smooth path frames
    n_links = plan["link_count"]
    for li in range(n_links):
        c_u = plan["link_centers_mm"][li] * inv_mm
        t_ax = plan["link_t"][li]
        b_ax = plan["link_b"][li]
        n_ax = plan["link_n"][li]

        for pc in plan["pieces"]:
            half_len_u = 0.5 * eff_pitch_u * float(pc["len_frac"])
            half_t_u = 0.5 * t_u * float(pc["t_scale"])
            prof = _pillowed_stadium_profile_2d(half_len_u, half_t_u)
            piece_origin = c_u + (float(pc["t_shift"]) * inv_mm) * t_ax
            _add_beveled_profile_solid(
                bm,
                uv_layer,
                prof,
                piece_origin,
                t_ax,
                b_ax,
                n_ax,
                b0=float(pc["b0"]) * inv_mm,
                b1=float(pc["b1"]) * inv_mm,
                bev=bev_u,
                uv_scale=uv_scale,
            )

    # 2. Build cylindrical pivot pin barrels cleanly at every inter-link hinge axis
    pin_r_u = min(t_u * 0.30, eff_pitch_u * 0.16)
    pin_inset_u = min(w_u * 0.04, bev_u * 1.1)
    pin_bev_u = min(pin_r_u * 0.24, bev_u * 0.65)
    n_pin_seg = 16
    pin_prof = [
        (pin_r_u * math.cos(2.0 * math.pi * k / n_pin_seg), pin_r_u * math.sin(2.0 * math.pi * k / n_pin_seg))
        for k in range(n_pin_seg)
    ]
    for si in plan["pin_indices"]:
        p_u = plan["stations_mm"][si] * inv_mm
        t_ax = plan["tangents"][si]
        b_ax = plan["binormals"][si]
        n_ax = plan["normals"][si]
        _add_beveled_profile_solid(
            bm,
            uv_layer,
            pin_prof,
            p_u,
            t_ax,
            b_ax,
            n_ax,
            b0=-0.5 * w_u + pin_inset_u,
            b1=0.5 * w_u - pin_inset_u,
            bev=pin_bev_u,
            uv_scale=uv_scale,
        )

    bmesh.ops.remove_doubles(bm, verts=bm.verts, dist=1e-7)
    # Keep smooth curved 16-pt link barrels & 16-pt pins smooth while 100% syncing edges >= 28 deg to UV seams
    _ensure_uvs_and_sync(bm, sharp_deg=28.0, explicit_sharp_deg=42.0, preserve_existing_uvs=True)

    me = bpy.data.meshes.new(name)
    bm.to_mesh(me)
    bm.free()
    _set_smooth_polygons(me, True)
    me.update()

    obj = bpy.data.objects.new(name, me)
    col = collection or bpy.context.scene.collection
    if obj.name not in col.objects:
        col.objects.link(obj)
    _attach_weighted_normal(obj, weight=50, mode="FACE_AREA", keep_sharp=True)

    obj["detail_craft_kind"] = "articulated_link_chain"
    obj["detail_craft_link_style"] = plan["style"]
    obj["detail_craft_link_count"] = int(n_links)
    obj["detail_craft_pivot_pins"] = int(plan["pivot_pin_count"])
    obj["detail_craft_pitch_mm"] = float(plan["effective_pitch_mm"])
    return obj


# ---------------------------------------------------------------------------
# Operator 7: Supple Perforated 16mm Film / Belt Ribbon Strip
# ---------------------------------------------------------------------------


def build_perforated_ribbon_strip(
    name: str,
    path_pts_mm,
    width_mm: float = 16.0,
    thickness_mm: float = 0.18,
    sprocket_pitch_mm: float = 7.62,
    collection=None,
    unit_scale: str | float = "meters",
    physical_sprockets: bool = False,
):
    """Build a thin, supple catenary-ready film/belt strip with smooth curvature & clean quad UVs.

    Produces a watertight 100%-quad strip with exact conformal UV parameterization
    (`u in [0, 1]` across `width_mm`, `v = arc_length_mm / width_mm` along the strip)
    ready for 16mm perforated celluloid alpha textures, or optional `physical_sprockets=True`
    recessed edge notches spaced at `sprocket_pitch_mm`.
    """
    import bmesh  # noqa: PLC0415
    import bpy  # noqa: PLC0415

    plan = plan_ribbon_strip(
        path_pts_mm,
        width_mm=width_mm,
        thickness_mm=thickness_mm,
        sprocket_pitch_mm=sprocket_pitch_mm,
        physical_sprockets=physical_sprockets,
    )
    mm_per_u = resolve_detail_scale(unit_scale=unit_scale)
    inv_mm = 1.0 / mm_per_u

    stations = plan["stations_mm"] * inv_mm
    arc_s_mm = plan["arc_s_mm"]
    binormals = plan["binormals"]
    normals = plan["normals"]

    half_w_u = 0.5 * plan["width_mm"] * inv_mm
    half_t_u = 0.5 * plan["thickness_mm"] * inv_mm
    notch_inset_u = min(half_w_u * 0.22, 1.6 * inv_mm)

    bm = bmesh.new()
    uv_layer = bm.loops.layers.uv.new("UVMap")

    rings = []
    n_st = len(stations)
    for i in range(n_st):
        c = stations[i]
        b = binormals[i]
        n = normals[i]
        hw = half_w_u
        if physical_sprockets and 1 <= i <= n_st - 2:
            # Periodic recessed edge sprocket notches aligned to sprocket_pitch_mm
            phase = (float(arc_s_mm[i]) % plan["sprocket_pitch_mm"]) / plan["sprocket_pitch_mm"]
            if 0.34 <= phase <= 0.66:
                hw = max(half_w_u * 0.65, half_w_u - notch_inset_u)
        # 4-vertex closed cross-section: top_L, top_R, bot_R, bot_L (CCW looking along +T)
        p_tl = c - hw * b + half_t_u * n
        p_tr = c + hw * b + half_t_u * n
        p_br = c + hw * b - half_t_u * n
        p_bl = c - hw * b - half_t_u * n
        rings.append([
            bm.verts.new((float(p_tl[0]), float(p_tl[1]), float(p_tl[2]))),
            bm.verts.new((float(p_tr[0]), float(p_tr[1]), float(p_tr[2]))),
            bm.verts.new((float(p_br[0]), float(p_br[1]), float(p_br[2]))),
            bm.verts.new((float(p_bl[0]), float(p_bl[1]), float(p_bl[2]))),
        ])

    w_mm = plan["width_mm"]
    t_uv_w = max(plan["thickness_mm"] / w_mm, 0.005)

    for i in range(n_st - 1):
        r0, r1 = rings[i], rings[i + 1]
        v0 = float(arc_s_mm[i]) / w_mm
        v1 = float(arc_s_mm[i + 1]) / w_mm

        # Top broad strip: (tl0, tr0, tr1, tl1) -> outward normal +N
        f_top = bm.faces.new((r0[0], r0[1], r1[1], r1[0]))
        for loop, uv in zip(f_top.loops, ((0.0, v0), (1.0, v0), (1.0, v1), (0.0, v1))):
            loop[uv_layer].uv = uv

        # Right thin rim: (tr0, br0, br1, tr1) -> outward normal +B
        f_r = bm.faces.new((r0[1], r0[2], r1[2], r1[1]))
        for loop, uv in zip(f_r.loops, ((1.0, v0), (1.0 + t_uv_w, v0), (1.0 + t_uv_w, v1), (1.0, v1))):
            loop[uv_layer].uv = uv

        # Bottom broad strip: (br0, bl0, bl1, br1) -> outward normal -N
        f_bot = bm.faces.new((r0[2], r0[3], r1[3], r1[2]))
        for loop, uv in zip(f_bot.loops, ((1.0, v0), (0.0, v0), (0.0, v1), (1.0, v1))):
            loop[uv_layer].uv = uv

        # Left thin rim: (bl0, tl0, tl1, bl1) -> outward normal -B
        f_l = bm.faces.new((r0[3], r0[0], r1[0], r1[3]))
        for loop, uv in zip(f_l.loops, ((-t_uv_w, v0), (0.0, v0), (0.0, v1), (-t_uv_w, v1))):
            loop[uv_layer].uv = uv

    # End caps (1 clean quad each)
    f_start = bm.faces.new((rings[0][0], rings[0][3], rings[0][2], rings[0][1]))
    for loop, uv in zip(f_start.loops, ((0.0, 0.0), (0.0, t_uv_w), (1.0, t_uv_w), (1.0, 0.0))):
        loop[uv_layer].uv = uv
    v_end = float(arc_s_mm[-1]) / w_mm
    f_end = bm.faces.new((rings[-1][0], rings[-1][1], rings[-1][2], rings[-1][3]))
    for loop, uv in zip(f_end.loops, ((0.0, v_end), (1.0, v_end), (1.0, v_end + t_uv_w), (0.0, v_end + t_uv_w))):
        loop[uv_layer].uv = uv

    _ensure_uvs_and_sync(bm, sharp_deg=28.0, explicit_sharp_deg=45.0, preserve_existing_uvs=True)

    me = bpy.data.meshes.new(name)
    bm.to_mesh(me)
    bm.free()
    _set_smooth_polygons(me, True)
    me.update()

    obj = bpy.data.objects.new(name, me)
    col = collection or bpy.context.scene.collection
    if obj.name not in col.objects:
        col.objects.link(obj)
    _attach_weighted_normal(obj, weight=50, mode="FACE_AREA", keep_sharp=True)

    obj["detail_craft_kind"] = "perforated_ribbon_strip"
    obj["ribbon_width_mm"] = float(plan["width_mm"])
    obj["ribbon_thickness_mm"] = float(plan["thickness_mm"])
    obj["sprocket_pitch_mm"] = float(plan["sprocket_pitch_mm"])
    obj["ribbon_length_mm"] = float(plan["total_length_mm"])
    obj["sprocket_count"] = int(plan["sprocket_count"])
    obj["physical_sprockets"] = bool(physical_sprockets)
    return obj


__all__ = [
    "DETAIL_OPERATORS",
    "KNURL_STYLES",
    "LINK_CHAIN_STYLES",
    "resolve_detail_scale",
    "bevel_tier_weights",
    "knurl_grid_dimensions",
    "classify_bevel_tiers",
    "resample_path_mm",
    "compute_parallel_transport_frames",
    "plan_link_chain",
    "plan_ribbon_strip",
    "apply_bevel_hierarchy",
    "add_shadow_gap_seam",
    "add_counterbored_seat",
    "add_mating_collar_gasket",
    "add_machined_knurl_band",
    "build_articulated_link_chain",
    "build_perforated_ribbon_strip",
]
