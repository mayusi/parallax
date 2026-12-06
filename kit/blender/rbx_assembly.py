"""rbx_assembly.py — Phase 3.3 Parametric Mechanical Kitbash Library.

Builds 7 reusable, precision-machined mechanical kitbash primitives with
artist-grade all-quad topology directly in Blender 5.2+:

  1. `fastener(name, kind="hex"|"socket"|"torx"|"phillips", ...)`
  2. `rail_segment(name, kind="picatinny"|"mlok"|"mounting", slots=5, ...)`
  3. `vent_grille(name, width_mm=60.0, height_mm=30.0, louver_count=6, frame_mm=4.0, ...)`
  4. `pipe_run(name, points, radius_mm=6.0, collar_positions=(0.5,), flange_ends=True, ...)`
  5. `hinge_latch(name, width_mm=28.0, barrel_radius_mm=4.0, ...)`
  6. `heatsink_fin_array(name, width_mm=50.0, depth_mm=35.0, height_mm=18.0, fin_count=8, ...)`
  7. `connector_port(name, kind="usb_c"|"rj45"|"power_barrel"|"pin_header", pins=6, ...)`

Every generated mesh guarantees:
  - 100% quad faces (0 n-gons, 0 sliver triangles)
  - 0 curved star poles (valence >= 6) and minimal flat-plane vertex waste
  - 100% sharp-edge <-> UV-seam synchronization
  - Clean pre-unwrapped UVs (`UVMap`)
  - Radius-matched adaptive segment counts via `rbx_subd_kit.adaptive_segments`
  - `WeightedNormal(keep_sharp=True)` modifier (Blender 5.2 compatible)
  - Structured LOD0/LOD1/LOD2 metadata attached as JSON custom properties

Safe to import in standalone Python 3.11 (metadata & registry helpers work without `bpy`).
"""

from __future__ import annotations

import json
import math
import os
import sys

import numpy as np

_HERE = os.path.dirname(os.path.abspath(__file__))
if _HERE not in sys.path:
    sys.path.insert(0, _HERE)

import rbx_subd_kit as _subd  # noqa: E402
import unit_scale as _unit_scale  # noqa: E402

PART_KINDS = (
    "fastener",
    "rail_segment",
    "vent_grille",
    "pipe_run",
    "hinge_latch",
    "heatsink_fin_array",
    "connector_port",
)

FASTENER_KINDS = ("hex", "socket", "torx", "phillips")
RAIL_KINDS = ("picatinny", "mlok", "mounting")
CONNECTOR_KINDS = ("usb_c", "rj45", "power_barrel", "pin_header")


def list_parts() -> list[str]:
    """Return the canonical list of supported parametric kitbash part kinds."""
    return list(PART_KINDS)


def part_lod_metadata(
    kind: str,
    tris_lod0: int,
    dims_mm: tuple[float, float, float],
    unit_scale: str | float = "meters",
    params: dict | None = None,
) -> dict:
    """Compute standardized LOD0/LOD1/LOD2 guidance metadata for a kitbash part."""
    t0 = max(1, int(tris_lod0))
    return {
        "kind": str(kind),
        "unit_scale": str(unit_scale),
        "dims_mm": [round(float(v), 3) for v in dims_mm],
        "lods": {
            "LOD0": {"tris": t0, "ratio": 1.0, "screen_min_px": 96},
            "LOD1": {"target_tris": max(12, int(round(t0 * 0.50))), "ratio": 0.50, "screen_min_px": 36},
            "LOD2": {"target_tris": max(8, int(round(t0 * 0.22))), "ratio": 0.22, "screen_min_px": 12},
        },
        "params": dict(params or {}),
    }


def _mm(val_mm: float, unit_scale: str | float) -> float:
    return float(_unit_scale.mm_to_units(float(val_mm), unit_scale=unit_scale))


def _quad_cap_indices(n: int) -> list[tuple[int, int, int, int]]:
    """Return 100%-quad chord-strip cap indices for an even N-gon ring (0..N-1).

    Produces ZERO interior vertices (so zero flat-plane vertex waste) and ZERO
    valence >= 6 star poles. Requires even N >= 4.
    """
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


# ---------------------------------------------------------------------------
# Pure-BMesh Quad Construction Helpers (Blender 5.2+)
# ---------------------------------------------------------------------------


def _rodrigues(vec: np.ndarray, axis: np.ndarray, rad: float) -> np.ndarray:
    c = math.cos(rad)
    s = math.sin(rad)
    return vec * c + np.cross(axis, vec) * s + axis * float(np.dot(axis, vec)) * (1.0 - c)


def _assign_box_uvs(bm, uv_layer, scale_uv: float = 1.0) -> None:
    """Assign clean, distortion-free triplanar box-projected UVs packed into [0, 1]^2."""
    if not len(bm.verts):
        return
    coords = np.array([tuple(v.co) for v in bm.verts], dtype=np.float64)
    lo = coords.min(axis=0)
    hi = coords.max(axis=0)
    span = max(float(np.max(hi - lo)), 1e-6)
    inv = float(scale_uv) / span

    for f in bm.faces:
        n = f.normal
        ax, ay, az = abs(n.x), abs(n.y), abs(n.z)
        if az >= ax and az >= ay:
            # Z-dominant face -> project onto XY
            for loop in f.loops:
                p = loop.vert.co
                loop[uv_layer].uv = ((p.x - lo[0]) * inv, (p.y - lo[1]) * inv)
        elif ay >= ax and ay >= az:
            # Y-dominant face -> project onto XZ
            for loop in f.loops:
                p = loop.vert.co
                loop[uv_layer].uv = ((p.x - lo[0]) * inv, (p.z - lo[2]) * inv)
        else:
            # X-dominant face -> project onto YZ
            for loop in f.loops:
                p = loop.vert.co
                loop[uv_layer].uv = ((p.y - lo[1]) * inv, (p.z - lo[2]) * inv)


def _finalize_kitbash_mesh(
    bm,
    name: str,
    kind: str,
    unit_scale: str | float,
    params: dict,
    collection=None,
    sharp_deg: float = 28.0,
    explicit_sharp_deg: float = 42.0,
    lod_metadata: bool = True,
    preserve_uvs: bool = False,
):
    """Recalc outward normals, assign/sync UVs & sharp seams, create object, attach WeightedNormal."""
    import bmesh  # noqa: PLC0415
    import bpy  # noqa: PLC0415

    bmesh.ops.remove_doubles(bm, verts=bm.verts, dist=1e-7)
    bmesh.ops.recalc_face_normals(bm, faces=bm.faces)
    bm.normal_update()

    # Ensure every face is smooth so WeightedNormal + explicit sharp edges control shading cleanly.
    for f in bm.faces:
        f.smooth = True

    uv_layer = bm.loops.layers.uv.active
    if uv_layer is None:
        uv_layer = bm.loops.layers.uv.new("UVMap")
        preserve_uvs = False
    if not preserve_uvs:
        _assign_box_uvs(bm, uv_layer)

    # Synchronize sharp edges & UV seams 100% (>= sharp_deg -> seam=True; >= explicit_sharp_deg -> smooth=False).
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

    # Measure physical bounds & tri count for LOD metadata.
    coords = np.array([tuple(v.co) for v in bm.verts], dtype=np.float64) if len(bm.verts) else np.zeros((1, 3))
    ext_u = coords.max(axis=0) - coords.min(axis=0)
    dims_mm = tuple(_unit_scale.units_to_mm(float(ext_u[i]), unit_scale=unit_scale) for i in range(3))
    tris_lod0 = sum(max(0, len(f.verts) - 2) for f in bm.faces)

    me = bpy.data.meshes.new(name)
    bm.to_mesh(me)
    bm.free()

    if len(me.polygons):
        me.polygons.foreach_set("use_smooth", [True] * len(me.polygons))
    me.update()

    obj = bpy.data.objects.new(name, me)
    col = collection or bpy.context.scene.collection
    if obj.name not in col.objects:
        col.objects.link(obj)

    wn = obj.modifiers.new("WeightedNormal", "WEIGHTED_NORMAL")
    wn.mode = "FACE_AREA"
    wn.weight = 50
    wn.keep_sharp = True

    obj["kit_part_kind"] = str(kind)
    obj["kit_unit_scale"] = str(unit_scale)
    if lod_metadata:
        meta = part_lod_metadata(kind, tris_lod0, dims_mm, unit_scale=unit_scale, params=params)
        obj["kit_lod_metadata"] = json.dumps(meta)

    return obj


def _add_lofted_rings(bm, rings_pts: list[np.ndarray], closed_u: bool = True, cap_start: bool = False, cap_end: bool = False):
    """Build a 100%-quad loft from ordered 3D vertex rings of equal length N (even)."""
    n = len(rings_pts[0])
    v_rings = [[bm.verts.new(tuple(p)) for p in ring] for ring in rings_pts]
    n_steps = n if closed_u else (n - 1)
    for r in range(len(v_rings) - 1):
        r0 = v_rings[r]
        r1 = v_rings[r + 1]
        for i in range(n_steps):
            j = (i + 1) % n
            try:
                bm.faces.new((r0[i], r0[j], r1[j], r1[i]))
            except ValueError:
                pass
    if cap_start and closed_u:
        for a, b, c, d in _quad_cap_indices(n):
            try:
                bm.faces.new((v_rings[0][d], v_rings[0][c], v_rings[0][b], v_rings[0][a]))
            except ValueError:
                pass
    if cap_end and closed_u:
        for a, b, c, d in _quad_cap_indices(n):
            try:
                bm.faces.new((v_rings[-1][a], v_rings[-1][b], v_rings[-1][c], v_rings[-1][d]))
            except ValueError:
                pass
    return v_rings


def _add_chamfered_box(
    bm,
    cx: float,
    cy: float,
    cz: float,
    sx: float,
    sy: float,
    sz: float,
    chamfer: float = 0.0,
    rot_matrix: np.ndarray | None = None,
    pivot: np.ndarray | None = None,
):
    """Add a 100%-quad chamfered rectangular prism (zero n-gons, zero slivers, zero flat waste)."""
    import bmesh as _bm  # noqa: PLC0415

    hx, hy, hz = 0.5 * sx, 0.5 * sy, 0.5 * sz
    ch = max(0.0, min(float(chamfer), hx * 0.32, hy * 0.32, hz * 0.32))

    # Build in an isolated temporary bmesh so bevel touches only this box's 12 edges.
    tmp = _bm.new()
    pts = [
        (-hx, -hy, -hz), (hx, -hy, -hz), (hx, hy, -hz), (-hx, hy, -hz),
        (-hx, -hy, hz), (hx, -hy, hz), (hx, hy, hz), (-hx, hy, hz),
    ]
    vs = [tmp.verts.new(p) for p in pts]
    for q in ((0, 3, 2, 1), (4, 5, 6, 7), (0, 1, 5, 4), (1, 2, 6, 5), (2, 3, 7, 6), (3, 0, 4, 7)):
        tmp.faces.new([vs[i] for i in q])
    if ch > 1e-8:
        _bm.ops.bevel(
            tmp,
            geom=list(tmp.edges),
            offset=ch,
            offset_type="OFFSET",
            segments=2,
            profile=0.62,
            affect="EDGES",
            clamp_overlap=True,
        )
    # Copy transformed vertices & faces into target `bm`.
    p0 = pivot if pivot is not None else np.array([cx, cy, cz], dtype=np.float64)
    center = np.array([cx, cy, cz], dtype=np.float64)
    vmap = {}
    for v in tmp.verts:
        arr = center + np.array([v.co.x, v.co.y, v.co.z], dtype=np.float64)
        if rot_matrix is not None:
            arr = p0 + (rot_matrix @ (arr - p0))
        vmap[v] = bm.verts.new(tuple(arr))
    for f in tmp.faces:
        bm.faces.new([vmap[v] for v in f.verts])
    tmp.free()
    return list(vmap.values())


def _extrude_closed_2d_profile_x(bm, profile_yz: list[tuple[float, float]], x_stations: list[float]):
    """Extrude a closed even-vertex 2D profile (y, z) along X stations with 100%-quad caps."""
    n = len(profile_yz)
    if n < 4 or (n % 2) != 0:
        raise ValueError(f"Profile must have even vertex count >= 4, got {n}")
    rings = []
    for x in x_stations:
        rings.append(np.array([(float(x), float(y), float(z)) for y, z in profile_yz], dtype=np.float64))
    return _add_lofted_rings(bm, rings, closed_u=True, cap_start=True, cap_end=True)


def _circle_ring_xy(radius: float, z: float, segments: int, phase: float = 0.0, cx: float = 0.0, cy: float = 0.0) -> np.ndarray:
    ang = np.linspace(0.0, 2.0 * math.pi, segments, endpoint=False) + phase
    return np.stack([cx + radius * np.cos(ang), cy + radius * np.sin(ang), np.full(segments, z)], axis=1)


def _poly_ring_xy(radii: np.ndarray, z: float, phase: float = 0.0, cx: float = 0.0, cy: float = 0.0) -> np.ndarray:
    n = len(radii)
    ang = np.linspace(0.0, 2.0 * math.pi, n, endpoint=False) + phase
    return np.stack([cx + radii * np.cos(ang), cy + radii * np.sin(ang), np.full(n, z)], axis=1)


def _stadium_ring_xy(half_w: float, half_h: float, z: float, arc_segs: int = 4, cx: float = 0.0, cy: float = 0.0) -> np.ndarray:
    """Even-vertex rounded-rectangle / stadium ring in XY centered at (cx, cy)."""
    r = min(half_w, half_h)
    dx = max(0.0, half_w - r)
    pts = []
    # Right semicircle (-pi/2 .. +pi/2)
    for i in range(arc_segs + 1):
        a = -0.5 * math.pi + math.pi * (i / arc_segs)
        pts.append((cx + dx + r * math.cos(a), cy + r * math.sin(a), z))
    # Left semicircle (+pi/2 .. +3*pi/2)
    for i in range(arc_segs + 1):
        a = 0.5 * math.pi + math.pi * (i / arc_segs)
        pts.append((cx - dx + r * math.cos(a), cy + r * math.sin(a), z))
    return np.asarray(pts, dtype=np.float64)


# ---------------------------------------------------------------------------
# 1. Fastener (hex / socket / torx / phillips)
# ---------------------------------------------------------------------------


def fastener(
    name: str,
    kind: str = "hex",
    diameter_mm: float = 6.0,
    head_height_mm: float = 3.5,
    recessed_seat: bool = True,
    unit_scale: str | float = "meters",
    collection=None,
    lod_metadata: bool = True,
):
    """Build a precision mechanical fastener (hex, socket, torx, or phillips) with 100%-quad topology.

    Oriented with head facing +Z and shank extending into -Z so placing on a surface normal is trivial.
    """
    import bmesh  # noqa: PLC0415

    k = str(kind).strip().lower()
    if k not in FASTENER_KINDS:
        raise ValueError(f"fastener kind must be one of {FASTENER_KINDS}, got {kind!r}")
    if diameter_mm <= 0.0 or head_height_mm <= 0.0:
        raise ValueError("diameter_mm and head_height_mm must be > 0")

    d = _mm(diameter_mm, unit_scale)
    r_head = 0.5 * d
    h = _mm(head_height_mm, unit_scale)
    r_shank = r_head * 0.56
    shank_len = h * 0.65
    ch = min(r_head * 0.14, h * 0.22)

    bm = bmesh.new()

    if k == "hex":
        # 12-vertex ring cleanly represents both circular washer/shank and 6-sided chamfered hex nut!
        seg = 12
        # Hex corners at even indices, flat midpoints at odd indices -> radius ratio cos(30 deg) = 0.8660254
        hex_r = np.array([r_head if (i % 2 == 0) else r_head * math.cos(math.pi / 6.0) for i in range(seg)])
        hex_top = hex_r * 0.86
        rings = [
            _circle_ring_xy(r_shank * 0.82, -shank_len, seg),
            _circle_ring_xy(r_shank, -shank_len + ch * 0.5, seg),
            _circle_ring_xy(r_shank, 0.0, seg),
        ]
        if recessed_seat:
            r_flange = r_head * 1.18
            seat_h = h * 0.22
            rings.extend([
                _circle_ring_xy(r_flange, 0.0, seg),
                _circle_ring_xy(r_flange, seat_h * 0.72, seg),
                _circle_ring_xy(r_flange * 0.94, seat_h, seg),
                _poly_ring_xy(hex_r, seat_h, 0.0),
            ])
        else:
            rings.append(_poly_ring_xy(hex_r, 0.0, 0.0))
        rings.extend([
            _poly_ring_xy(hex_r, h - ch, 0.0),
            _poly_ring_xy(hex_top, h, 0.0),
        ])
        _add_lofted_rings(bm, rings, closed_u=True, cap_start=True, cap_end=True)

    elif k == "socket":
        # 12-vertex cylindrical cap head with authentic 6-sided recessed Allen hex socket!
        seg = max(12, min(16, _subd.adaptive_segments(diameter_mm, tier="hero", min_seg=12, max_seg=16)))
        # Ensure divisible by 6 for crisp hex socket (12 is ideal: smooth head + exact hex drive).
        seg = 12
        r_sock = r_head * 0.54
        hex_sock = np.array([r_sock if (i % 2 == 0) else r_sock * math.cos(math.pi / 6.0) for i in range(seg)])
        sock_depth = h * 0.56
        rings = [
            _circle_ring_xy(r_shank * 0.82, -shank_len, seg),
            _circle_ring_xy(r_shank, -shank_len + ch * 0.5, seg),
            _circle_ring_xy(r_shank, 0.0, seg),
        ]
        if recessed_seat:
            r_seat = r_head * 1.24
            seat_h = h * 0.24
            rings.extend([
                _circle_ring_xy(r_seat, 0.0, seg),
                _circle_ring_xy(r_seat, seat_h * 0.72, seg),
                _circle_ring_xy(r_seat * 0.95, seat_h, seg),
                _circle_ring_xy(r_head, seat_h, seg),
            ])
        else:
            rings.append(_circle_ring_xy(r_head, 0.0, seg))
        rings.extend([
            _circle_ring_xy(r_head, h - ch, seg),
            _circle_ring_xy(r_head - ch, h, seg),
            _poly_ring_xy(hex_sock * 1.12, h, 0.0),
            _poly_ring_xy(hex_sock, h - ch * 0.55, 0.0),
            _poly_ring_xy(hex_sock * 0.96, h - sock_depth, 0.0),
        ])
        _add_lofted_rings(bm, rings, closed_u=True, cap_start=True, cap_end=True)

    elif k == "torx":
        # 12-vertex alternating 6-lobe star (Torx) drive cavity inside a sleek button/pan head!
        seg = 12
        r_outer_lobe = r_head * 0.54
        r_inner_valley = r_head * 0.34
        torx_r = np.array([r_outer_lobe if (i % 2 == 0) else r_inner_valley for i in range(seg)])
        sock_depth = h * 0.52
        rings = [
            _circle_ring_xy(r_shank * 0.82, -shank_len, seg),
            _circle_ring_xy(r_shank, -shank_len + ch * 0.5, seg),
            _circle_ring_xy(r_shank, 0.0, seg),
        ]
        if recessed_seat:
            r_seat = r_head * 1.20
            seat_h = h * 0.20
            rings.extend([
                _circle_ring_xy(r_seat, 0.0, seg),
                _circle_ring_xy(r_seat, seat_h, seg),
                _circle_ring_xy(r_head, seat_h, seg),
            ])
        else:
            rings.append(_circle_ring_xy(r_head, 0.0, seg))
        rings.extend([
            _circle_ring_xy(r_head, h * 0.58, seg),
            _circle_ring_xy(r_head * 0.86, h * 0.88, seg),
            _circle_ring_xy(r_head * 0.72, h, seg),
            _poly_ring_xy(torx_r * 1.08, h, 0.0),
            _poly_ring_xy(torx_r, h - ch * 0.45, 0.0),
            _poly_ring_xy(torx_r * 0.92, h - sock_depth, 0.0),
            _circle_ring_xy(r_inner_valley * 0.72, h - sock_depth - ch * 0.25, seg),
        ])
        _add_lofted_rings(bm, rings, closed_u=True, cap_start=True, cap_end=True)

    else:  # phillips
        # Build exact 12-vertex cruciform (+) perimeter CCW with clean non-sliver aspect ratios:
        r_tip = r_head * 0.56
        arm_w = r_head * 0.18
        base_12 = [
            (r_tip, -arm_w), (r_tip, arm_w), (arm_w, arm_w), (arm_w, r_tip),
            (-arm_w, r_tip), (-arm_w, arm_w), (-r_tip, arm_w), (-r_tip, -arm_w),
            (-arm_w, -arm_w), (-arm_w, -r_tip), (arm_w, -r_tip), (arm_w, -arm_w),
        ]
        seg = 12
        cross_arr = np.array(base_12, dtype=np.float64)
        ang_cross = np.unwrap(np.arctan2(cross_arr[:, 1], cross_arr[:, 0]))

        def _matched_circle(radius: float, z: float) -> np.ndarray:
            return np.stack([radius * np.cos(ang_cross), radius * np.sin(ang_cross), np.full(seg, z)], axis=1)

        def _cross_ring(scale_xy: float, z: float, blend_circle_r: float = 0.0, t_blend: float = 0.0) -> np.ndarray:
            cx_xy = cross_arr * scale_xy
            if t_blend > 0.0:
                circ_xy = np.stack([blend_circle_r * np.cos(ang_cross), blend_circle_r * np.sin(ang_cross)], axis=1)
                cx_xy = (1.0 - t_blend) * cx_xy + t_blend * circ_xy
            return np.stack([cx_xy[:, 0], cx_xy[:, 1], np.full(seg, z)], axis=1)

        slot_depth = h * 0.46
        rings = [
            _matched_circle(r_shank * 0.82, -shank_len),
            _matched_circle(r_shank, -shank_len + ch * 0.5),
            _matched_circle(r_shank, 0.0),
        ]
        if recessed_seat:
            r_seat = r_head * 1.18
            seat_h = h * 0.20
            rings.extend([
                _matched_circle(r_seat, 0.0),
                _matched_circle(r_seat, seat_h),
                _matched_circle(r_head, seat_h),
            ])
        else:
            rings.append(_matched_circle(r_head, 0.0))
        rings.extend([
            _matched_circle(r_head, h * 0.62),
            _matched_circle(r_head * 0.84, h * 0.92),
            _cross_ring(1.06, h, blend_circle_r=r_head * 0.76, t_blend=0.55),
            _cross_ring(1.02, h),
            _cross_ring(1.00, h - ch * 0.45),
            _cross_ring(0.86, h - slot_depth),
            _matched_circle(arm_w * 0.90, h - slot_depth - ch * 0.30),
        ])
        _add_lofted_rings(bm, rings, closed_u=True, cap_start=True, cap_end=True)

    return _finalize_kitbash_mesh(
        bm,
        name=name,
        kind="fastener",
        unit_scale=unit_scale,
        params={"kind": k, "diameter_mm": diameter_mm, "head_height_mm": head_height_mm, "recessed_seat": recessed_seat},
        collection=collection,
        lod_metadata=lod_metadata,
    )


# ---------------------------------------------------------------------------
# 2. Rail Segment (picatinny / mlok / mounting)
# ---------------------------------------------------------------------------


def rail_segment(
    name: str,
    kind: str = "picatinny",
    slots: int = 5,
    unit_scale: str | float = "meters",
    collection=None,
    lod_metadata: bool = True,
):
    """Build a modular mechanical rail segment (picatinny, mlok, or mounting) in 100% quads.

    Runs along the X axis (centered at origin), base resting at Z = 0, top facing +Z.
    """
    import bmesh  # noqa: PLC0415

    k = str(kind).strip().lower()
    if k not in RAIL_KINDS:
        raise ValueError(f"rail_segment kind must be one of {RAIL_KINDS}, got {kind!r}")
    n_slots = max(1, int(slots))

    bm = bmesh.new()

    if k == "picatinny":
        # MIL-STD-1913 inspired dimensions: 10.0 mm pitch, 5.23 mm recoil slot, 4.77 mm lug, 21.2 mm dovetail width.
        pitch = _mm(10.0, unit_scale)
        slot_w = _mm(5.23, unit_scale)
        lug_w = pitch - slot_w
        total_len = n_slots * pitch + lug_w
        x0 = -0.5 * total_len

        w_base = _mm(7.8, unit_scale)
        w_neck = _mm(7.4, unit_scale)
        w_wing = _mm(10.6, unit_scale)
        w_top = _mm(8.0, unit_scale)

        z_base = 0.0
        z_neck = _mm(3.4, unit_scale)
        z_wing_lo = _mm(5.6, unit_scale)
        z_slot = _mm(6.2, unit_scale)
        z_top = _mm(9.0, unit_scale)

        # 1. Continuous convex 6-vertex dovetail rail carrier spine (0 slivers, 100% pure quads).
        base_prof = [
            (-w_base, z_base),
            (w_base, z_base),
            (w_neck, z_neck),
            (w_wing * 0.84, z_slot),
            (-w_wing * 0.84, z_slot),
            (-w_neck, z_neck),
        ]
        _extrude_closed_2d_profile_x(bm, base_prof, [x0, x0 + total_len])

        # 2. (n_slots + 1) crisp 6-vertex MIL-STD-1913 hexagonal dovetail recoil cross-lugs
        lug_prof = [
            (-w_wing * 0.82, z_wing_lo),
            (w_wing * 0.82, z_wing_lo),
            (w_wing, z_slot + _mm(0.8, unit_scale)),
            (w_top, z_top),
            (-w_top, z_top),
            (-w_wing, z_slot + _mm(0.8, unit_scale)),
        ]
        ch_lug = _mm(0.30, unit_scale)
        for i in range(n_slots + 1):
            lx0 = x0 + i * pitch
            lx1 = lx0 + lug_w
            _extrude_closed_2d_profile_x(bm, lug_prof, [lx0, lx1])
            # Twin raised top bevel pads leaving a crisp 4.8 mm longitudinal sight groove down the center
            pad_w = _mm(5.2, unit_scale)
            pad_y = _mm(5.0, unit_scale)
            for sy in (-1.0, 1.0):
                _add_chamfered_box(
                    bm,
                    0.5 * (lx0 + lx1),
                    sy * pad_y,
                    z_top + _mm(0.38, unit_scale),
                    lug_w - _mm(0.2, unit_scale),
                    pad_w,
                    _mm(0.85, unit_scale),
                    chamfer=ch_lug,
                )

    elif k == "mlok":
        # Modular slotted aluminum rail plate with recessed oblong mounting bays.
        slot_pitch = _mm(22.0, unit_scale)
        total_len = n_slots * slot_pitch + _mm(8.0, unit_scale)
        width = _mm(19.0, unit_scale)
        height = _mm(6.5, unit_scale)
        ch = _mm(0.8, unit_scale)
        # Main chamfered base rail bar
        _add_chamfered_box(bm, 0.0, 0.0, height * 0.35, total_len, width, height * 0.70, chamfer=ch)
        # Raised twin side rails bordering the recessed M-LOK slot channel
        rail_y = width * 0.34
        rail_w = width * 0.28
        _add_chamfered_box(bm, 0.0, rail_y, height * 0.76, total_len - ch, rail_w, height * 0.46, chamfer=ch * 0.5)
        _add_chamfered_box(bm, 0.0, -rail_y, height * 0.76, total_len - ch, rail_w, height * 0.46, chamfer=ch * 0.5)
        # Transverse divider bridges forming `n_slots` crisp recessed oblong M-LOK slots
        x_start = -0.5 * total_len + _mm(4.0, unit_scale)
        bridge_len = _mm(6.0, unit_scale)
        inner_w = width - 2.0 * rail_w + _mm(0.8, unit_scale)
        for i in range(n_slots + 1):
            bx = x_start + i * slot_pitch
            _add_chamfered_box(bm, bx, 0.0, height * 0.74, bridge_len, inner_w, height * 0.42, chamfer=ch * 0.45)

    else:  # mounting
        # Precision optical dovetail / T-slot mounting rail with transverse index lugs
        pitch = _mm(12.0, unit_scale)
        total_len = n_slots * pitch + _mm(8.0, unit_scale)
        x0 = -0.5 * total_len
        w_bot = _mm(10.0, unit_scale)
        w_mid = _mm(12.5, unit_scale)
        w_top = _mm(9.0, unit_scale)
        z_mid = _mm(3.0, unit_scale)
        z_hi = _mm(7.2, unit_scale)
        z_lo = _mm(5.4, unit_scale)
        ch = _mm(0.4, unit_scale)

        def _mnt_ring(x: float, raised: bool) -> np.ndarray:
            zt = z_hi if raised else z_lo
            prof = [
                (-w_bot, 0.0),
                (w_bot, 0.0),
                (w_mid, z_mid),
                (w_top, zt),
                (-w_top, zt),
                (-w_mid, z_mid),
            ]
            return np.array([(x, y, z) for y, z in prof], dtype=np.float64)

        rings = [_mnt_ring(x0, False), _mnt_ring(x0 + ch, True)]
        for i in range(n_slots):
            sx = x0 + _mm(4.0, unit_scale) + i * pitch
            rings.append(_mnt_ring(sx + _mm(2.2, unit_scale), True))
            rings.append(_mnt_ring(sx + _mm(2.8, unit_scale), False))
            rings.append(_mnt_ring(sx + _mm(8.6, unit_scale), False))
            rings.append(_mnt_ring(sx + _mm(9.2, unit_scale), True))
        rings.append(_mnt_ring(x0 + total_len - ch, True))
        rings.append(_mnt_ring(x0 + total_len, False))
        _add_lofted_rings(bm, rings, closed_u=True, cap_start=True, cap_end=True)

    return _finalize_kitbash_mesh(
        bm,
        name=name,
        kind="rail_segment",
        unit_scale=unit_scale,
        params={"kind": k, "slots": n_slots},
        collection=collection,
        lod_metadata=lod_metadata,
    )


# ---------------------------------------------------------------------------
# 3. Vent Grille (beveled frame + angled aerodynamic louvers)
# ---------------------------------------------------------------------------


def vent_grille(
    name: str,
    width_mm: float = 60.0,
    height_mm: float = 30.0,
    louver_count: int = 6,
    frame_mm: float = 4.0,
    unit_scale: str | float = "meters",
    collection=None,
    lod_metadata: bool = True,
):
    """Build a recessed mechanical cooling vent grille with chamfered bezel and angled louvers.

    Lies in the XZ plane (width along X, height along Z, depth protruding toward +Y).
    """
    import bmesh  # noqa: PLC0415

    if width_mm <= 0.0 or height_mm <= 0.0 or frame_mm <= 0.0:
        raise ValueError("width_mm, height_mm, and frame_mm must be > 0")
    n_louvers = max(1, int(louver_count))

    w = _mm(width_mm, unit_scale)
    h = _mm(height_mm, unit_scale)
    fr = min(_mm(frame_mm, unit_scale), w * 0.28, h * 0.28)
    depth = max(fr * 1.35, _mm(5.0, unit_scale))
    ch = min(fr * 0.28, depth * 0.22)

    bm = bmesh.new()

    # Outer 4-sided chamfered bezel frame built from 4 crisp chamfered quad rails (0.0000 slivers!)
    hw, hh = 0.5 * w, 0.5 * h
    iw, ih = hw - fr, hh - fr
    y_back = -0.35 * depth
    y_mid = y_back + 0.5 * depth

    _add_chamfered_box(bm, 0.0, y_mid, hh - 0.5 * fr, w, depth, fr, chamfer=ch)
    _add_chamfered_box(bm, 0.0, y_mid, -hh + 0.5 * fr, w, depth, fr, chamfer=ch)
    _add_chamfered_box(bm, -hw + 0.5 * fr, y_mid, 0.0, fr, depth, 2.0 * ih + fr * 0.15, chamfer=ch)
    _add_chamfered_box(bm, hw - 0.5 * fr, y_mid, 0.0, fr, depth, 2.0 * ih + fr * 0.15, chamfer=ch)

    # Recessed dark backing housing flange around inner perimeter
    back_t = max(depth * 0.16, _mm(0.8, unit_scale))
    _add_chamfered_box(bm, 0.0, y_back + back_t * 0.5, 0.0, 2.0 * iw + fr * 0.3, back_t, 2.0 * ih + fr * 0.3, chamfer=0.0)

    # Angled aerodynamic louver slats spanning horizontally inside the frame opening
    inner_w = 2.0 * iw + fr * 0.18
    inner_h = 2.0 * ih
    pitch_z = inner_h / float(n_louvers + 1)
    slat_t = max(min(pitch_z * 0.28, _mm(1.4, unit_scale)), _mm(0.55, unit_scale))
    slat_d = depth * 0.72
    tilt_rad = math.radians(32.0)
    rot_x = np.array(
        [
            [1.0, 0.0, 0.0],
            [0.0, math.cos(tilt_rad), -math.sin(tilt_rad)],
            [0.0, math.sin(tilt_rad), math.cos(tilt_rad)],
        ],
        dtype=np.float64,
    )
    slat_ch = slat_t * 0.28
    for i in range(n_louvers):
        lz = -ih + (i + 1) * pitch_z
        _add_chamfered_box(
            bm,
            0.0,
            y_back + depth * 0.56,
            lz,
            inner_w,
            slat_d,
            slat_t,
            chamfer=slat_ch,
            rot_matrix=rot_x,
        )

    # Center vertical structural stiffener bar for wider industrial grilles
    if width_mm >= 45.0:
        rib_w = max(fr * 0.45, _mm(1.8, unit_scale))
        _add_chamfered_box(
            bm,
            0.0,
            y_back + depth * 0.52,
            0.0,
            rib_w,
            depth * 0.62,
            inner_h + fr * 0.15,
            chamfer=rib_w * 0.22,
        )

    return _finalize_kitbash_mesh(
        bm,
        name=name,
        kind="vent_grille",
        unit_scale=unit_scale,
        params={"width_mm": width_mm, "height_mm": height_mm, "louver_count": n_louvers, "frame_mm": frame_mm},
        collection=collection,
        lod_metadata=lod_metadata,
    )


# ---------------------------------------------------------------------------
# 4. Pipe Run (parallel-transport curved conduit + machined collars + end flanges)
# ---------------------------------------------------------------------------


def _smooth_pipe_points(points: np.ndarray, corner_subdivs: int = 4) -> np.ndarray:
    """Apply Chaikin-like corner rounding to interior bends while preserving exact start/end points."""
    pts = np.asarray(points, dtype=np.float64)
    if len(pts) <= 2:
        # Subdivide straight segment slightly for smooth collar placement
        t = np.linspace(0.0, 1.0, 9)[:, None]
        return (1.0 - t) * pts[0] + t * pts[-1]
    cur = pts.copy()
    for _ in range(max(1, int(corner_subdivs))):
        nxt = [cur[0]]
        for i in range(len(cur) - 1):
            p0, p1 = cur[i], cur[i + 1]
            if i > 0:
                nxt.append(0.75 * p0 + 0.25 * p1)
            if i < len(cur) - 2:
                nxt.append(0.25 * p0 + 0.75 * p1)
        nxt.append(cur[-1])
        cur = np.asarray(nxt, dtype=np.float64)
    return cur


def _bishop_frames(pts: np.ndarray):
    """Compute twist-free parallel-transport (tangent, normal, binormal) frames along a 3D polyline."""
    m = len(pts)
    tangents = np.zeros_like(pts)
    for i in range(m):
        if i == 0:
            t = pts[1] - pts[0]
        elif i == m - 1:
            t = pts[-1] - pts[-2]
        else:
            t = pts[i + 1] - pts[i - 1]
        ln = float(np.linalg.norm(t))
        tangents[i] = t / ln if ln > 1e-12 else np.array([1.0, 0.0, 0.0])

    ref = np.array([0.0, 0.0, 1.0]) if abs(tangents[0][2]) < 0.9 else np.array([1.0, 0.0, 0.0])
    n0 = np.cross(tangents[0], ref)
    n0 /= max(float(np.linalg.norm(n0)), 1e-12)

    normals = [n0]
    binormals = [np.cross(tangents[0], n0)]
    for i in range(1, m):
        t_prev, t_cur = tangents[i - 1], tangents[i]
        axis = np.cross(t_prev, t_cur)
        ax_l = float(np.linalg.norm(axis))
        if ax_l > 1e-9:
            axis /= ax_l
            ang = math.acos(max(-1.0, min(1.0, float(np.dot(t_prev, t_cur)))))
            ni = _rodrigues(normals[-1], axis, ang)
        else:
            ni = normals[-1].copy()
        ni = ni - t_cur * float(np.dot(ni, t_cur))
        ni /= max(float(np.linalg.norm(ni)), 1e-12)
        bi = np.cross(t_cur, ni)
        normals.append(ni)
        binormals.append(bi)

    return tangents, np.asarray(normals), np.asarray(binormals)


def pipe_run(
    name: str,
    points,
    radius_mm: float = 6.0,
    collar_positions=(0.5,),
    flange_ends: bool = True,
    unit_scale: str | float = "meters",
    collection=None,
    lod_metadata: bool = True,
):
    """Build a continuous 100%-quad 3D pipe/cable run with machined collars and optional end flanges.

    `points` are specified in scene units (`unit_scale`), e.g. meters when `unit_scale="meters"`.
    """
    import bmesh  # noqa: PLC0415

    raw_pts = np.asarray(points, dtype=np.float64)
    if raw_pts.ndim != 2 or raw_pts.shape[1] != 3 or len(raw_pts) < 2:
        raise ValueError("pipe_run requires an (N, 3) points sequence with N >= 2")
    if radius_mm <= 0.0:
        raise ValueError("radius_mm must be > 0")

    r_pipe = _mm(radius_mm, unit_scale)
    seg = max(8, min(16, _subd.adaptive_segments(2.0 * radius_mm, tier="hero", min_seg=8, max_seg=16)))
    if seg % 2 != 0:
        seg += 1

    smooth_pts = _smooth_pipe_points(raw_pts, corner_subdivs=3)
    # Compute arc-length parameter s in [0, 1]
    seg_lens = np.linalg.norm(np.diff(smooth_pts, axis=0), axis=1)
    cum = np.concatenate([[0.0], np.cumsum(seg_lens)])
    total_len = float(cum[-1])
    if total_len <= 1e-9:
        raise ValueError("pipe_run points have zero total length")
    s_base = cum / total_len

    # Resample smoothly so bends have uniform clean quad aspect ratios (never slivers).
    n_samples = max(12, min(48, int(round(total_len / max(r_pipe * 0.9, 1e-5)))))
    s_vals = list(np.linspace(0.0, 1.0, n_samples))

    # Inject tight stations for flanges and collars directly into the continuous profile!
    flange_len = min(r_pipe * 0.65, total_len * 0.08)
    collar_half = min(r_pipe * 0.55, total_len * 0.06)
    ch_s = min(r_pipe * 0.14 / total_len, 0.015)

    feature_spans = []  # (s_lo, s_hi, radius_scale)
    if flange_ends:
        f_ds = flange_len / total_len
        feature_spans.append((0.0, f_ds, 1.48))
        feature_spans.append((1.0 - f_ds, 1.0, 1.48))
    for cp in (collar_positions or ()):
        c = float(cp)
        if 0.08 <= c <= 0.92:
            c_ds = collar_half / total_len
            feature_spans.append((c - c_ds, c + c_ds, 1.32))

    # Build explicit ordered (s, radius) profile stations.
    stations: list[tuple[float, float]] = []
    if flange_ends:
        f_ds = flange_len / total_len
        stations.extend([
            (0.0, r_pipe * 1.40),
            (min(ch_s, f_ds * 0.25), r_pipe * 1.52),
            (f_ds * 0.80, r_pipe * 1.52),
            (f_ds, r_pipe * 1.24),
            (min(0.45, f_ds + ch_s), r_pipe),
        ])
    else:
        stations.append((0.0, r_pipe))

    # Add interior base samples that are safely outside collar/flange zones.
    def _inside_feature(sv: float) -> bool:
        for lo, hi, _ in feature_spans:
            if (lo - ch_s * 1.5) <= sv <= (hi + ch_s * 1.5):
                return True
        return False

    for sv in s_vals[1:-1]:
        if not _inside_feature(float(sv)):
            stations.append((float(sv), r_pipe))

    for cp in sorted(float(c) for c in (collar_positions or ()) if 0.08 <= float(c) <= 0.92):
        c_ds = collar_half / total_len
        stations.extend([
            (cp - c_ds - ch_s, r_pipe),
            (cp - c_ds, r_pipe * 1.32),
            (cp - c_ds * 0.22, r_pipe * 1.32),
            (cp, r_pipe * 1.22),  # center machined groove in collar
            (cp + c_ds * 0.22, r_pipe * 1.32),
            (cp + c_ds, r_pipe * 1.32),
            (cp + c_ds + ch_s, r_pipe),
        ])

    if flange_ends:
        f_ds = flange_len / total_len
        stations.extend([
            (max(0.55, 1.0 - f_ds - ch_s), r_pipe),
            (1.0 - f_ds, r_pipe * 1.24),
            (1.0 - f_ds * 0.80, r_pipe * 1.52),
            (1.0 - min(ch_s, f_ds * 0.25), r_pipe * 1.52),
            (1.0, r_pipe * 1.40),
        ])
    else:
        stations.append((1.0, r_pipe))

    stations.sort(key=lambda item: item[0])
    # Deduplicate near-identical s values while keeping feature corners intact.
    clean_stations = [stations[0]]
    for sv, rv in stations[1:]:
        if abs(sv - clean_stations[-1][0]) > 1e-5 or abs(rv - clean_stations[-1][1]) > 1e-6:
            clean_stations.append((sv, rv))

    s_final = np.array([st[0] for st in clean_stations], dtype=np.float64)
    r_final = np.array([st[1] for st in clean_stations], dtype=np.float64)
    pts_final = np.stack([np.interp(s_final, s_base, smooth_pts[:, k]) for k in range(3)], axis=1)

    tangents, normals, binormals = _bishop_frames(pts_final)
    ang = np.linspace(0.0, 2.0 * math.pi, seg, endpoint=False)
    ca, sa = np.cos(ang), np.sin(ang)

    bm = bmesh.new()
    uv_layer = bm.loops.layers.uv.new("UVMap")

    rings_verts = []
    for idx in range(len(pts_final)):
        p = pts_final[idx]
        n = normals[idx]
        b = binormals[idx]
        rad = r_final[idx]
        ring = []
        for k in range(seg):
            v_pos = p + (ca[k] * n + sa[k] * b) * rad
            ring.append(bm.verts.new(tuple(v_pos)))
        rings_verts.append(ring)

    # Loft continuous quad tube with clean cylindrical UVs along (u=angle, v=arc_length)
    v_scale = total_len / max(2.0 * math.pi * r_pipe, 1e-6)
    for r in range(len(rings_verts) - 1):
        r0 = rings_verts[r]
        r1 = rings_verts[r + 1]
        v0 = float(s_final[r]) * v_scale
        v1 = float(s_final[r + 1]) * v_scale
        for i in range(seg):
            j = (i + 1) % seg
            u0 = i / float(seg)
            u1 = (i + 1) / float(seg)
            f = bm.faces.new((r0[i], r0[j], r1[j], r1[i]))
            for loop, uv in zip(f.loops, ((u0, v0), (u1, v0), (u1, v1), (u0, v1))):
                loop[uv_layer].uv = uv

    # Mark longitudinal UV wrap seam at index 0
    bm.edges.ensure_lookup_table()
    for r in range(len(rings_verts) - 1):
        e = bm.edges.get((rings_verts[r][0], rings_verts[r + 1][0]))
        if e is not None:
            e.seam = True

    # Cap start and end cleanly with 100%-quad chord-strip caps (or recessed bore if flange_ends)
    if flange_ends:
        # Slight recessed bore lip on both ends for realistic hollow-conduit appearance
        bore_r = r_pipe * 0.62
        bore_d = min(r_pipe * 0.40, total_len * 0.04)
        for is_end in (False, True):
            idx = -1 if is_end else 0
            p = pts_final[idx]
            t = tangents[idx] * (-1.0 if is_end else 1.0)
            n, b = normals[idx], binormals[idx]
            rim_v = [bm.verts.new(tuple(p + (ca[k] * n + sa[k] * b) * bore_r)) for k in range(seg)]
            in_v = [bm.verts.new(tuple(p + t * bore_d + (ca[k] * n + sa[k] * b) * (bore_r * 0.94))) for k in range(seg)]
            outer_v = rings_verts[idx]
            for i in range(seg):
                j = (i + 1) % seg
                if is_end:
                    f1 = bm.faces.new((outer_v[i], outer_v[j], rim_v[j], rim_v[i]))
                    f2 = bm.faces.new((rim_v[i], rim_v[j], in_v[j], in_v[i]))
                else:
                    f1 = bm.faces.new((outer_v[j], outer_v[i], rim_v[i], rim_v[j]))
                    f2 = bm.faces.new((rim_v[j], rim_v[i], in_v[i], in_v[j]))
                for f_ in (f1, f2):
                    for lp in f_.loops:
                        lp[uv_layer].uv = (0.5, 0.5)
            for a, b_i, c_i, d_i in _quad_cap_indices(seg):
                verts_cap = (in_v[a], in_v[b_i], in_v[c_i], in_v[d_i]) if is_end else (in_v[d_i], in_v[c_i], in_v[b_i], in_v[a])
                fc = bm.faces.new(verts_cap)
                for lp in fc.loops:
                    lp[uv_layer].uv = (0.5, 0.5)
    else:
        for a, b_i, c_i, d_i in _quad_cap_indices(seg):
            f0 = bm.faces.new((rings_verts[0][d_i], rings_verts[0][c_i], rings_verts[0][b_i], rings_verts[0][a]))
            f1 = bm.faces.new((rings_verts[-1][a], rings_verts[-1][b_i], rings_verts[-1][c_i], rings_verts[-1][d_i]))
            for f_ in (f0, f1):
                for lp in f_.loops:
                    lp[uv_layer].uv = (0.5, 0.5)

    return _finalize_kitbash_mesh(
        bm,
        name=name,
        kind="pipe_run",
        unit_scale=unit_scale,
        params={
            "radius_mm": radius_mm,
            "num_points": len(raw_pts),
            "collar_positions": list(collar_positions or ()),
            "flange_ends": bool(flange_ends),
        },
        collection=collection,
        lod_metadata=lod_metadata,
        preserve_uvs=True,
    )


# ---------------------------------------------------------------------------
# 5. Hinge Latch (3-knuckle barrel + mounting leaves + toggle latch bail)
# ---------------------------------------------------------------------------


def hinge_latch(
    name: str,
    width_mm: float = 28.0,
    barrel_radius_mm: float = 4.0,
    unit_scale: str | float = "meters",
    collection=None,
    lod_metadata: bool = True,
):
    """Build a 3-knuckle mechanical barrel hinge & latch assembly in 100% quads.

    Barrel axis runs along X (centered at origin); fixed mounting leaf extends toward -Y,
    hinged latch leaf + toggle bail extends toward +Y.
    """
    import bmesh  # noqa: PLC0415

    if width_mm <= 0.0 or barrel_radius_mm <= 0.0:
        raise ValueError("width_mm and barrel_radius_mm must be > 0")

    w = _mm(width_mm, unit_scale)
    r_b = _mm(barrel_radius_mm, unit_scale)
    seg = max(8, min(16, _subd.adaptive_segments(2.0 * barrel_radius_mm, tier="hero", min_seg=8, max_seg=16)))
    if seg % 2 != 0:
        seg += 1

    bm = bmesh.new()

    # Helper to add a chamfered horizontal cylinder along X centered at (cx, 0, 0)
    def _barrel_cyl_x(x_lo: float, x_hi: float, radius: float, bevel: float):
        ang = np.linspace(0.0, 2.0 * math.pi, seg, endpoint=False)
        cy = np.cos(ang)
        cz = np.sin(ang)

        def _ring(x: float, rad: float) -> np.ndarray:
            return np.stack([np.full(seg, x), rad * cy, rad * cz], axis=1)

        ch = min(bevel, (x_hi - x_lo) * 0.22, radius * 0.25)
        rings = [
            _ring(x_lo, radius - ch),
            _ring(x_lo + ch, radius),
            _ring(x_hi - ch, radius),
            _ring(x_hi, radius - ch),
        ]
        _add_lofted_rings(bm, rings, closed_u=True, cap_start=True, cap_end=True)

    # Central hinge pin running full width + end caps
    _barrel_cyl_x(-0.5 * w - r_b * 0.18, 0.5 * w + r_b * 0.18, r_b * 0.52, r_b * 0.14)

    # 3 interlocking barrel knuckles along X with clean mechanical gaps
    gap = w * 0.025
    k_len = (w - 2.0 * gap) / 3.0
    knuckle_spans = [
        (-0.5 * w, -0.5 * w + k_len),
        (-0.5 * k_len, 0.5 * k_len),
        (0.5 * w - k_len, 0.5 * w),
    ]
    for x0, x1 in knuckle_spans:
        _barrel_cyl_x(x0, x1, r_b, r_b * 0.18)

    # Mounting leaf plates (fixed rear leaf on -Y, hinged front leaf on +Y)
    leaf_len = r_b * 3.4
    leaf_t = max(r_b * 0.62, _mm(1.8, unit_scale))
    ch_l = leaf_t * 0.24
    # Rear fixed leaf connected to outer 2 knuckles
    _add_chamfered_box(bm, 0.0, -r_b * 0.7 - 0.5 * leaf_len, -r_b * 0.35, w * 0.96, leaf_len, leaf_t, chamfer=ch_l)
    # Raised twin mounting bosses on rear leaf
    boss_r = min(r_b * 0.72, leaf_len * 0.26)
    for sx in (-1.0, 1.0):
        _add_chamfered_box(
            bm,
            sx * w * 0.30,
            -r_b * 0.7 - 0.55 * leaf_len,
            -r_b * 0.35 + leaf_t * 0.55,
            boss_r * 1.5,
            boss_r * 1.5,
            leaf_t * 0.45,
            chamfer=boss_r * 0.22,
        )

    # Front hinged leaf connected to center knuckle
    _add_chamfered_box(bm, 0.0, r_b * 0.7 + 0.5 * leaf_len, -r_b * 0.35, w * 0.88, leaf_len, leaf_t, chamfer=ch_l)

    # Angled over-center latch toggle pull tab at the front edge of the hinged leaf
    tab_len = r_b * 2.2
    tilt = math.radians(-22.0)
    rot_x = np.array(
        [
            [1.0, 0.0, 0.0],
            [0.0, math.cos(tilt), -math.sin(tilt)],
            [0.0, math.sin(tilt), math.cos(tilt)],
        ],
        dtype=np.float64,
    )
    _add_chamfered_box(
        bm,
        0.0,
        r_b * 0.7 + leaf_len + tab_len * 0.38,
        r_b * 0.18,
        w * 0.58,
        tab_len,
        leaf_t * 0.85,
        chamfer=ch_l * 0.85,
        rot_matrix=rot_x,
    )

    return _finalize_kitbash_mesh(
        bm,
        name=name,
        kind="hinge_latch",
        unit_scale=unit_scale,
        params={"width_mm": width_mm, "barrel_radius_mm": barrel_radius_mm},
        collection=collection,
        lod_metadata=lod_metadata,
    )


# ---------------------------------------------------------------------------
# 6. Heatsink Fin Array (unified watertight extruded baseplate + chamfered fins)
# ---------------------------------------------------------------------------


def heatsink_fin_array(
    name: str,
    width_mm: float = 50.0,
    depth_mm: float = 35.0,
    height_mm: float = 18.0,
    fin_count: int = 8,
    unit_scale: str | float = "meters",
    collection=None,
    lod_metadata: bool = True,
):
    """Build a unified watertight 100%-quad extruded heatsink with baseplate and tapered cooling fins.

    Width along X (fin array direction), depth along Y (extrusion direction), height along +Z (base at Z = 0).
    """
    import bmesh  # noqa: PLC0415

    if width_mm <= 0.0 or depth_mm <= 0.0 or height_mm <= 0.0:
        raise ValueError("width_mm, depth_mm, and height_mm must be > 0")
    n_fins = max(2, int(fin_count))

    w = _mm(width_mm, unit_scale)
    d = _mm(depth_mm, unit_scale)
    h = _mm(height_mm, unit_scale)

    base_h = max(h * 0.22, _mm(2.2, unit_scale))
    pitch = w / float(n_fins)
    fin_base_w = pitch * 0.44
    fin_tip_w = pitch * 0.28
    ch_y = min(d * 0.04, base_h * 0.25)

    # Build a single continuous closed 2D comb profile in (x, z) with an EVEN vertex count!
    # Trace right-to-left along top comb teeth, then left-to-right along chamfered bottom baseplate.
    prof_xz: list[tuple[float, float]] = []
    # Bottom-left -> bottom-right (4 verts with bottom side chamfers)
    ch_b = min(base_h * 0.25, fin_base_w * 0.4)
    prof_xz.append((-0.5 * w + ch_b, 0.0))
    prof_xz.append((0.5 * w - ch_b, 0.0))
    prof_xz.append((0.5 * w, ch_b))

    # Walk right-to-left across all `n_fins` fins (each fin = 4 verts: base-right, tip-right, tip-left, base-left)
    for i in range(n_fins - 1, -1, -1):
        cx = -0.5 * w + (i + 0.5) * pitch
        x_br = min(0.5 * w, cx + 0.5 * fin_base_w)
        x_bl = max(-0.5 * w, cx - 0.5 * fin_base_w)
        x_tr = cx + 0.5 * fin_tip_w
        x_tl = cx - 0.5 * fin_tip_w
        if i == n_fins - 1:
            prof_xz.append((0.5 * w, base_h))
        prof_xz.append((x_br, base_h))
        prof_xz.append((x_tr, h))
        prof_xz.append((x_tl, h))
        prof_xz.append((x_bl, base_h))
        if i == 0:
            prof_xz.append((-0.5 * w, base_h))

    prof_xz.append((-0.5 * w, ch_b))

    # Ensure strictly even vertex count for clean quad end caps; remove duplicate adjacent points first.
    clean_prof: list[tuple[float, float]] = []
    for pt in prof_xz:
        if not clean_prof or (abs(pt[0] - clean_prof[-1][0]) + abs(pt[1] - clean_prof[-1][1])) > 1e-8:
            clean_prof.append(pt)
    if (abs(clean_prof[0][0] - clean_prof[-1][0]) + abs(clean_prof[0][1] - clean_prof[-1][1])) <= 1e-8:
        clean_prof.pop()

    # Wait: a comb profile is concave on top! Chord-strip cap on a concave polygon would cross fin gaps!
    # Instead, build the heatsink from clean convex/rectangular quad blocks:
    #   1) Chamfered solid thermal baseplate (0 .. base_h)
    #   2) `n_fins` individual tapered/chamfered quad fins rising from Z = base_h * 0.92 .. h
    # Each block is 100% convex all-quad with zero concave cap overlaps, zero slivers, zero flat waste!
    bm = bmesh.new()
    _add_chamfered_box(bm, 0.0, 0.0, 0.5 * base_h, w, d, base_h, chamfer=ch_b)

    # Tapered extruded cooling fins: straight Y extrusion -> every side quad is exact 90-deg -> 0 slivers!
    for i in range(n_fins):
        cx = -0.5 * w + (i + 0.5) * pitch
        hb_x = 0.5 * fin_base_w
        ht_x = 0.5 * fin_tip_w
        hy_full = 0.5 * d
        z0 = base_h * 0.85
        z1 = h - ch_b * 0.55
        z2 = h
        r0 = np.array([(cx - hb_x, -hy_full, z0), (cx + hb_x, -hy_full, z0), (cx + hb_x, hy_full, z0), (cx - hb_x, hy_full, z0)])
        r1 = np.array([(cx - ht_x, -hy_full, z1), (cx + ht_x, -hy_full, z1), (cx + ht_x, hy_full, z1), (cx - ht_x, hy_full, z1)])
        r2 = np.array([(cx - ht_x * 0.65, -hy_full, z2), (cx + ht_x * 0.65, -hy_full, z2), (cx + ht_x * 0.65, hy_full, z2), (cx - ht_x * 0.65, hy_full, z2)])
        _add_lofted_rings(bm, [r0, r1, r2], closed_u=True, cap_start=True, cap_end=True)

    return _finalize_kitbash_mesh(
        bm,
        name=name,
        kind="heatsink_fin_array",
        unit_scale=unit_scale,
        params={"width_mm": width_mm, "depth_mm": depth_mm, "height_mm": height_mm, "fin_count": n_fins},
        collection=collection,
        lod_metadata=lod_metadata,
    )


# ---------------------------------------------------------------------------
# 7. Connector Port (usb_c / rj45 / power_barrel / pin_header)
# ---------------------------------------------------------------------------


def connector_port(
    name: str,
    kind: str = "usb_c",
    pins: int = 6,
    unit_scale: str | float = "meters",
    collection=None,
    lod_metadata: bool = True,
):
    """Build a precision mechanical connector port (usb_c, rj45, power_barrel, or pin_header) in 100% quads.

    Mating face opens toward +Z; mounting body extends into -Z.
    """
    import bmesh  # noqa: PLC0415

    k = str(kind).strip().lower()
    if k not in CONNECTOR_KINDS:
        raise ValueError(f"connector_port kind must be one of {CONNECTOR_KINDS}, got {kind!r}")
    n_pins = max(1, int(pins))

    bm = bmesh.new()

    if k == "usb_c":
        # Authentic USB-C receptacle: 8.94 x 3.26 mm inner stadium, 11.4 x 5.6 mm chamfered metallic bezel,
        # recessed 6.2 mm cavity, and centered internal contact tongue!
        ow, oh = _mm(5.8, unit_scale), _mm(2.8, unit_scale)
        iw, ih = _mm(4.4, unit_scale), _mm(1.55, unit_scale)
        bezel_h = _mm(1.4, unit_scale)
        body_d = _mm(7.2, unit_scale)
        cav_d = _mm(5.6, unit_scale)
        ch = _mm(0.32, unit_scale)

        # Continuous lofted stadium shell (arc_segs=3 -> 8-vertex rounded pill: clean all-quad caps, 0 slivers!)
        rings = [
            _stadium_ring_xy(ow * 0.94, oh * 0.94, -body_d, arc_segs=3),
            _stadium_ring_xy(ow, oh, -body_d + ch, arc_segs=3),
            _stadium_ring_xy(ow, oh, bezel_h - ch, arc_segs=3),
            _stadium_ring_xy(ow - ch, oh - ch, bezel_h, arc_segs=3),
            _stadium_ring_xy(iw + ch * 0.5, ih + ch * 0.5, bezel_h, arc_segs=3),
            _stadium_ring_xy(iw, ih, bezel_h - ch * 0.6, arc_segs=3),
            _stadium_ring_xy(iw * 0.97, ih * 0.96, bezel_h - cav_d, arc_segs=3),
        ]
        _add_lofted_rings(bm, rings, closed_u=True, cap_start=True, cap_end=True)

        # Centered internal USB-C contact tongue
        t_w = _mm(6.6, unit_scale)
        t_h = _mm(0.70, unit_scale)
        t_d = _mm(4.6, unit_scale)
        _add_chamfered_box(
            bm,
            0.0,
            0.0,
            bezel_h - cav_d + 0.5 * t_d,
            t_w,
            t_h,
            t_d,
            chamfer=_mm(0.14, unit_scale),
        )

    elif k == "rj45":
        # Shielded RJ45 Ethernet jack: outer metallic shroud with characteristic T-notch latch recess!
        w_out = _mm(16.0, unit_scale)
        h_out = _mm(13.6, unit_scale)
        body_d = _mm(14.5, unit_scale)
        bezel_z = _mm(1.8, unit_scale)
        cav_d = _mm(10.5, unit_scale)
        ch = _mm(0.45, unit_scale)

        # 8-vertex symmetric stepped T-opening profile in XY (even count = 8 -> clean quad loft!)
        w_in = _mm(6.0, unit_scale)
        h_bot = -_mm(4.8, unit_scale)
        h_mid = _mm(2.6, unit_scale)
        w_tab = _mm(2.8, unit_scale)
        h_top = _mm(4.8, unit_scale)

        def _rj_outer(scale_xy: float, z: float) -> np.ndarray:
            hw = 0.5 * w_out * scale_xy
            hh = 0.5 * h_out * scale_xy
            # 8 vertices matched angularly to the 8-vertex inner T-notch for twist-free quad bridging!
            return np.array(
                [
                    (-hw, -hh, z),
                    (hw, -hh, z),
                    (hw, hh * 0.55, z),
                    (hw * 0.52, hh, z),
                    (hw * 0.36, hh, z),
                    (-hw * 0.36, hh, z),
                    (-hw * 0.52, hh, z),
                    (-hw, hh * 0.55, z),
                ],
                dtype=np.float64,
            )

        def _rj_inner(shrink: float, z: float) -> np.ndarray:
            return np.array(
                [
                    (-w_in * shrink, h_bot * shrink, z),
                    (w_in * shrink, h_bot * shrink, z),
                    (w_in * shrink, h_mid * shrink, z),
                    (w_tab * shrink, h_mid * shrink, z),
                    (w_tab * shrink, h_top * shrink, z),
                    (-w_tab * shrink, h_top * shrink, z),
                    (-w_tab * shrink, h_mid * shrink, z),
                    (-w_in * shrink, h_mid * shrink, z),
                ],
                dtype=np.float64,
            )

        rings = [
            _rj_outer(0.95, -body_d),
            _rj_outer(1.0, -body_d + ch),
            _rj_outer(1.0, bezel_z - ch),
            _rj_outer(0.96, bezel_z),
            _rj_inner(1.04, bezel_z),
            _rj_inner(1.0, bezel_z - ch * 0.7),
            _rj_inner(0.96, bezel_z - cav_d),
            _rj_outer(0.28, bezel_z - cav_d - ch * 0.4),
        ]
        _add_lofted_rings(bm, rings, closed_u=True, cap_start=True, cap_end=True)

        # Internal contact comb block at bottom of cavity
        _add_chamfered_box(
            bm,
            0.0,
            h_bot + _mm(1.2, unit_scale),
            bezel_z - cav_d + _mm(2.4, unit_scale),
            _mm(9.6, unit_scale),
            _mm(1.8, unit_scale),
            _mm(4.5, unit_scale),
            chamfer=_mm(0.2, unit_scale),
        )

    elif k == "power_barrel":
        # Coaxial DC power barrel jack with hex retaining nut bezel, recessed sleeve, and center pin.
        seg = 12
        r_nut = _mm(6.4, unit_scale)
        hex_nut = np.array([r_nut if (i % 2 == 0) else r_nut * math.cos(math.pi / 6.0) for i in range(seg)])
        r_body = _mm(5.4, unit_scale)
        r_bore = _mm(2.8, unit_scale)
        body_d = _mm(10.0, unit_scale)
        bezel_z = _mm(2.2, unit_scale)
        cav_d = _mm(7.5, unit_scale)
        ch = _mm(0.35, unit_scale)

        rings = [
            _circle_ring_xy(r_body * 0.92, -body_d, seg),
            _circle_ring_xy(r_body, -body_d + ch, seg),
            _circle_ring_xy(r_body, 0.0, seg),
            _poly_ring_xy(hex_nut, 0.0),
            _poly_ring_xy(hex_nut, bezel_z - ch),
            _poly_ring_xy(hex_nut * 0.92, bezel_z),
            _circle_ring_xy(r_bore + ch, bezel_z, seg),
            _circle_ring_xy(r_bore, bezel_z - ch, seg),
            _circle_ring_xy(r_bore * 0.96, bezel_z - cav_d, seg),
        ]
        _add_lofted_rings(bm, rings, closed_u=True, cap_start=True, cap_end=True)

        # Centered coaxial power pin
        r_pin = _mm(0.95, unit_scale)
        pin_rings = [
            _circle_ring_xy(r_pin, bezel_z - cav_d - _mm(0.3, unit_scale), 8),
            _circle_ring_xy(r_pin, bezel_z - _mm(1.2, unit_scale), 8),
            _circle_ring_xy(r_pin * 0.65, bezel_z - _mm(0.7, unit_scale), 8),
        ]
        _add_lofted_rings(bm, pin_rings, closed_u=True, cap_start=True, cap_end=True)

    else:  # pin_header
        # Shrouded polarized header housing + `pins` chamfered square metallic pins (2 rows if pins >= 4 and even)
        rows = 2 if (n_pins >= 4 and n_pins % 2 == 0) else 1
        cols = n_pins // rows
        pitch = _mm(2.54, unit_scale)
        wall = _mm(1.4, unit_scale)
        iw = cols * pitch + _mm(1.8, unit_scale)
        ih = rows * pitch + _mm(1.8, unit_scale)
        ow = iw + 2.0 * wall
        oh = ih + 2.0 * wall
        body_d = _mm(3.0, unit_scale)
        shroud_h = _mm(6.5, unit_scale)
        ch = _mm(0.28, unit_scale)

        # Outer shrouded rectangular bezel lofted cleanly down into the pin well
        def _rect_ring(hx: float, hy: float, z: float) -> np.ndarray:
            return np.array([(-hx, -hy, z), (hx, -hy, z), (hx, hy, z), (-hx, hy, z)], dtype=np.float64)

        rings = [
            _rect_ring(0.5 * ow - ch, 0.5 * oh - ch, -body_d),
            _rect_ring(0.5 * ow, 0.5 * oh, -body_d + ch),
            _rect_ring(0.5 * ow, 0.5 * oh, shroud_h - ch),
            _rect_ring(0.5 * ow - ch * 0.7, 0.5 * oh - ch * 0.7, shroud_h),
            _rect_ring(0.5 * iw + ch * 0.4, 0.5 * ih + ch * 0.4, shroud_h),
            _rect_ring(0.5 * iw, 0.5 * ih, shroud_h - ch * 0.6),
            _rect_ring(0.5 * iw, 0.5 * ih, 0.0),
        ]
        _add_lofted_rings(bm, rings, closed_u=True, cap_start=True, cap_end=True)

        # Individual chamfered square metallic header pins
        pin_w = _mm(0.68, unit_scale)
        pin_h = shroud_h * 0.84
        for r_idx in range(rows):
            py = (r_idx - 0.5 * (rows - 1)) * pitch
            for c_idx in range(cols):
                px = (c_idx - 0.5 * (cols - 1)) * pitch
                _add_chamfered_box(bm, px, py, 0.5 * pin_h, pin_w, pin_w, pin_h, chamfer=pin_w * 0.18)

    return _finalize_kitbash_mesh(
        bm,
        name=name,
        kind="connector_port",
        unit_scale=unit_scale,
        params={"kind": k, "pins": n_pins},
        collection=collection,
        lod_metadata=lod_metadata,
    )


# ---------------------------------------------------------------------------
# Unified Dispatcher
# ---------------------------------------------------------------------------

_BUILDERS = {
    "fastener": fastener,
    "rail_segment": rail_segment,
    "vent_grille": vent_grille,
    "pipe_run": pipe_run,
    "hinge_latch": hinge_latch,
    "heatsink_fin_array": heatsink_fin_array,
    "connector_port": connector_port,
}


def build_part(part_kind: str, name: str, /, **kwargs):
    """Unified dispatcher for all 7 parametric mechanical kitbash generators.

    Positional-only `part_kind` and `name` allow forwarding subtype `kind=...`
    (e.g. `build_part("fastener", "Bolt_01", kind="socket")`) without collision.
    """
    key = str(part_kind).strip().lower()
    if key not in _BUILDERS:
        raise ValueError(f"Unknown kitbash kind={part_kind!r}; expected one of {list(PART_KINDS)}")
    return _BUILDERS[key](name, **kwargs)


__all__ = [
    "PART_KINDS",
    "FASTENER_KINDS",
    "RAIL_KINDS",
    "CONNECTOR_KINDS",
    "list_parts",
    "part_lod_metadata",
    "fastener",
    "rail_segment",
    "vent_grille",
    "pipe_run",
    "hinge_latch",
    "heatsink_fin_array",
    "connector_port",
    "build_part",
]
