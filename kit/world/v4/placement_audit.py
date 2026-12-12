"""placement_audit.py -- Blender-Native Contact Grounding & Penetration Audit Engine (World v4).

Prevents and automatically detects physical placement defects across World v4 scenes:
  - Vertical contact snapping (`snap_prop_to_support`): multi-point BVHTree raycasting onto real
    support meshes (shelves, tabletops, counters, floors, sidewalks, curbs, stacked props) so
    `prop_min_z == support_top_z` with 0.000 gap and 0.000 shelf/tabletop phasing.
  - Wall-clearance push-out (`wall_objs`): shifts floor/table/shelf props along wall normals by the
    minimal offset needed to clear wall geometry while staying supported on their shelf/table.
  - Flush wall-mount snapping (`wall_snap_axis`): casts horizontally onto wall geometry so frames,
    mirrors, AC units, sconces, and power boxes sit dead-flush against brick/plaster walls.
  - Full-scene contact audit (`audit_scene_contacts`): checks every placed prop for:
      1. `floating`          -- gap > 0.03 studs above highest support mesh under footprint
      2. `sunk_into_support` -- prop_min_z < support_top_z - 0.02 AND intersects support mesh
      3. `wall_penetration`  -- non-wall-mounted prop penetrates wall geometry by > 0.04 studs
      4. `sibling_overlap`   -- two separate props collide in 3D beyond tolerance (allowing
                                legitimate vertical stacking and flat rug-under-furniture)

Pure-Python schema, AABB, footprint-sampling, elevation-selection, and report-building helpers are
importable and testable outside Blender without `bpy`.
"""

from __future__ import annotations

import json
import math
from pathlib import Path
from typing import Any, Iterable

SCHEMA_VERSION = 1

DEFAULT_THRESHOLDS: dict[str, float] = {
    "floating_gap": 0.03,
    "sunk_depth": 0.02,
    "wall_penetration": 0.04,
    "wall_clearance": 0.02,
    "wall_mount_flush_eps": 0.002,
    "overlap_volume": 0.15,
    "overlap_min_axis": 0.05,
    "overlap_min_rel": 0.12,
    "vertical_stack_tol": 0.08,
    "rug_max_height": 0.15,
    "band_tol": 0.08,
}

WALL_MOUNT_AXES: dict[str, tuple[int, float]] = {
    "+X": (0, 1.0),
    "X+": (0, 1.0),
    "-X": (0, -1.0),
    "X-": (0, -1.0),
    "+Y": (1, 1.0),
    "Y+": (1, 1.0),
    "-Y": (1, -1.0),
    "Y-": (1, -1.0),
}

_CARDINAL_AXES: tuple[tuple[str, int, float], ...] = (
    ("+X", 0, 1.0),
    ("-X", 0, -1.0),
    ("+Y", 1, 1.0),
    ("-Y", 1, -1.0),
)

_CEILING_ASSET_TOKENS = ("hanging_industrial_lamp", "ceiling_lamp", "chandelier", "pendant")
_WATER_ASSET_TOKENS = ("gondola", "mooring_pole", "pali_da_casada")
_WALL_ASSET_TOKENS = (
    "wall_sconce",
    "picture_frame",
    "ornate_mirror",
    "aircon_unit",
    "power_box",
    "industrial_pipes",
)

AABB = tuple[tuple[float, float, float], tuple[float, float, float]]


# ---------------------------------------------------------------------------
# Pure-Python Geometry, Selection & Schema Helpers (usable outside Blender)
# ---------------------------------------------------------------------------


def parse_axis(axis: str) -> tuple[int, float]:
    """Parse a cardinal horizontal axis string (`'+X'`, `'-X'`, `'+Y'`, `'-Y'`) -> `(index, sign)`."""
    key = str(axis).strip().upper()
    if key not in WALL_MOUNT_AXES:
        raise ValueError(f"Unsupported wall_snap_axis {axis!r}; expected one of '+X', '-X', '+Y', '-Y'")
    return WALL_MOUNT_AXES[key]


def canonical_axis_name(axis_idx: int, sign: float) -> str:
    """Return canonical axis label (`'+X'`, `'-X'`, `'+Y'`, `'-Y'`)."""
    letter = "X" if axis_idx == 0 else "Y"
    return f"{'+' if sign >= 0.0 else '-'}{letter}"


def aabb_size(aabb: AABB) -> tuple[float, float, float]:
    lo, hi = aabb
    return (max(0.0, hi[0] - lo[0]), max(0.0, hi[1] - lo[1]), max(0.0, hi[2] - lo[2]))


def aabb_center(aabb: AABB) -> tuple[float, float, float]:
    lo, hi = aabb
    return (0.5 * (lo[0] + hi[0]), 0.5 * (lo[1] + hi[1]), 0.5 * (lo[2] + hi[2]))


def aabb_volume(aabb: AABB) -> float:
    sx, sy, sz = aabb_size(aabb)
    return sx * sy * sz


def aabb_overlap_extents(aabb_a: AABB, aabb_b: AABB) -> tuple[float, float, float]:
    """Return per-axis overlap extents `(ox, oy, oz)` clamped to >= 0."""
    alo, ahi = aabb_a
    blo, bhi = aabb_b
    ox = max(0.0, min(ahi[0], bhi[0]) - max(alo[0], blo[0]))
    oy = max(0.0, min(ahi[1], bhi[1]) - max(alo[1], blo[1]))
    oz = max(0.0, min(ahi[2], bhi[2]) - max(alo[2], blo[2]))
    return (ox, oy, oz)


def aabb_intersection_volume(aabb_a: AABB, aabb_b: AABB) -> float:
    ox, oy, oz = aabb_overlap_extents(aabb_a, aabb_b)
    return ox * oy * oz


def aabb_intersects_xy(aabb_a: AABB, aabb_b: AABB, pad: float = 0.0) -> bool:
    alo, ahi = aabb_a
    blo, bhi = aabb_b
    return (
        alo[0] <= bhi[0] + pad
        and blo[0] <= ahi[0] + pad
        and alo[1] <= bhi[1] + pad
        and blo[1] <= ahi[1] + pad
    )


def aabb_intersects_3d(aabb_a: AABB, aabb_b: AABB, pad: float = 0.0) -> bool:
    alo, ahi = aabb_a
    blo, bhi = aabb_b
    return (
        alo[0] <= bhi[0] + pad
        and blo[0] <= ahi[0] + pad
        and alo[1] <= bhi[1] + pad
        and blo[1] <= ahi[1] + pad
        and alo[2] <= bhi[2] + pad
        and blo[2] <= ahi[2] + pad
    )


def aabb_to_list(aabb: AABB) -> list[list[float]]:
    lo, hi = aabb
    return [
        [round(float(lo[0]), 4), round(float(lo[1]), 4), round(float(lo[2]), 4)],
        [round(float(hi[0]), 4), round(float(hi[1]), 4), round(float(hi[2]), 4)],
    ]


def sample_footprint_xy(aabb: AABB, inset_ratio: float = 0.65) -> list[tuple[float, float]]:
    """Return a 9-point footprint grid: center + 4 inset corners + 4 inset edge midpoints."""
    lo, hi = aabb
    cx = 0.5 * (lo[0] + hi[0])
    cy = 0.5 * (lo[1] + hi[1])
    hx = max(0.0, 0.5 * (hi[0] - lo[0]) * inset_ratio)
    hy = max(0.0, 0.5 * (hi[1] - lo[1]) * inset_ratio)
    pts: list[tuple[float, float]] = [(cx, cy)]
    if hx > 1e-4 and hy > 1e-4:
        pts.extend(
            [
                (cx - hx, cy - hy),
                (cx + hx, cy - hy),
                (cx + hx, cy + hy),
                (cx - hx, cy + hy),
                (cx - hx, cy),
                (cx + hx, cy),
                (cx, cy - hy),
                (cx, cy + hy),
            ]
        )
    elif hx > 1e-4:
        pts.extend([(cx - hx, cy), (cx + hx, cy)])
    elif hy > 1e-4:
        pts.extend([(cx, cy - hy), (cx, cy + hy)])
    return pts


def cluster_elevations(hits: list[dict[str, Any]], band_tol: float = 0.08) -> list[dict[str, Any]]:
    """Cluster vertical ray hits into elevation bands (sorted by `max_z` ascending).

    Each input hit dict has keys: `z` (float), `support` (str), `penetrated` (bool, optional),
    `is_center` (bool, optional).
    """
    if not hits:
        return []
    ordered = sorted(hits, key=lambda h: float(h["z"]))
    bands: list[list[dict[str, Any]]] = [[ordered[0]]]
    for h in ordered[1:]:
        if float(h["z"]) - float(bands[-1][-1]["z"]) <= band_tol:
            bands[-1].append(h)
        else:
            bands.append([h])

    out: list[dict[str, Any]] = []
    for grp in bands:
        top_hit = max(grp, key=lambda h: float(h["z"]))
        out.append(
            {
                "max_z": float(top_hit["z"]),
                "min_z": float(min(h["z"] for h in grp)),
                "count": len(grp),
                "support": str(top_hit.get("support") or ""),
                "penetrated": any(bool(h.get("penetrated", False)) for h in grp),
                "has_center": any(bool(h.get("is_center", False)) for h in grp),
            }
        )
    return out


def select_support_elevation(
    prop_min_z: float,
    prop_max_z: float,
    hits: list[dict[str, Any]],
    *,
    band_tol: float = 0.08,
    rest_tol: float = 0.03,
) -> dict[str, Any] | None:
    """Select the intended support surface band for a prop at `[prop_min_z, prop_max_z]`.

    Rules:
      1. Cluster footprint hits into distinct elevation bands.
      2. An elevation band strictly ABOVE `prop_min_z + rest_tol` is eligible ONLY when the prop
         is actually sunk into / penetrating that support (`penetrated=True` or
         `z <= prop_max_z + 0.02` with penetration verified). This prevents a prop floating in
         open air below an upper shelf or ceiling from jumping upward onto the ceiling.
      3. Among eligible bands:
         - If a band is already within `rest_tol` of `prop_min_z`, prefer it (prevents tall
           props seated on a lower shelf from snapping up to a higher shelf they graze).
         - Otherwise choose the band closest to `prop_min_z` (breaking near-ties in favor of
           penetrated supports, then center coverage, then higher elevation).
    """
    bands = cluster_elevations(hits, band_tol=band_tol)
    if not bands:
        return None

    eligible: list[dict[str, Any]] = []
    for b in bands:
        z = b["max_z"]
        if z <= prop_min_z + rest_tol:
            eligible.append(b)
        elif b["penetrated"]:
            eligible.append(b)

    if not eligible:
        return None

    # Already cleanly seated on a surface within rest_tol: keep highest seated band
    seated = [b for b in eligible if abs(b["max_z"] - prop_min_z) <= rest_tol]
    if seated:
        return max(seated, key=lambda b: (b["has_center"], b["count"], b["max_z"]))

    # Otherwise pick closest eligible band (preferring penetrated support when distance is similar)
    def _rank(b: dict[str, Any]) -> tuple[float, int, int, float]:
        dist = abs(b["max_z"] - prop_min_z)
        return (round(dist, 3), 0 if b["penetrated"] else 1, 0 if b["has_center"] else 1, -b["max_z"])

    return min(eligible, key=_rank)


def check_aabb_sibling_overlap(
    aabb_a: AABB,
    aabb_b: AABB,
    *,
    volume_tol: float = DEFAULT_THRESHOLDS["overlap_volume"],
    min_axis_tol: float = DEFAULT_THRESHOLDS["overlap_min_axis"],
    min_rel_tol: float = DEFAULT_THRESHOLDS["overlap_min_rel"],
    vertical_stack_tol: float = DEFAULT_THRESHOLDS["vertical_stack_tol"],
    rug_max_height: float = DEFAULT_THRESHOLDS["rug_max_height"],
) -> dict[str, Any]:
    """Pure-Python 3D AABB sibling overlap check allowing vertical stacking and flat rugs."""
    ox, oy, oz = aabb_overlap_extents(aabb_a, aabb_b)
    vol = ox * oy * oz
    if ox <= min_axis_tol or oy <= min_axis_tol or oz <= min_axis_tol:
        return {"overlaps": False, "volume": vol, "extents": [ox, oy, oz], "rel_ratio": 0.0, "reason": "disjoint_or_grazing"}

    # Legitimate vertical stacking (e.g. table under laptop, crate on crate)
    alo, ahi = aabb_a
    blo, bhi = aabb_b
    if alo[2] >= bhi[2] - vertical_stack_tol or blo[2] >= ahi[2] - vertical_stack_tol:
        return {"overlaps": False, "volume": vol, "extents": [ox, oy, oz], "rel_ratio": 0.0, "reason": "vertical_stack"}

    # Legitimate flat floor covering (e.g. woven rug underneath table/chairs/sofa)
    ha = ahi[2] - alo[2]
    hb = bhi[2] - blo[2]
    if ha <= rug_max_height and ahi[2] <= blo[2] + rug_max_height + 0.04:
        return {"overlaps": False, "volume": vol, "extents": [ox, oy, oz], "rel_ratio": 0.0, "reason": "flat_rug_under_prop"}
    if hb <= rug_max_height and bhi[2] <= alo[2] + rug_max_height + 0.04:
        return {"overlaps": False, "volume": vol, "extents": [ox, oy, oz], "rel_ratio": 0.0, "reason": "flat_rug_under_prop"}

    min_vol = max(1e-6, min(aabb_volume(aabb_a), aabb_volume(aabb_b)))
    rel_ratio = vol / min_vol
    exceeds = (vol > volume_tol) or (vol > 0.02 and rel_ratio > min_rel_tol)
    return {
        "overlaps": bool(exceeds),
        "volume": round(vol, 4),
        "extents": [round(ox, 4), round(oy, 4), round(oz, 4)],
        "rel_ratio": round(rel_ratio, 4),
        "reason": "aabb_volume_exceeded" if exceeds else "below_tolerance",
    }


def infer_prop_mount(prop_spec: dict[str, Any]) -> str:
    """Infer prop mount category from explicit spec fields or well-known asset tokens.

    Returns one of: `'floor'`, `'surface'`, `'shelf'`, `'table'`, `'wall'`, `'ceiling'`, `'inset'`, `'water'`.
    """
    explicit = prop_spec.get("mount")
    if explicit:
        return str(explicit).strip().lower()
    snap_to = str(prop_spec.get("snap_to") or "").strip().lower()
    if snap_to == "water":
        return "water"
    if prop_spec.get("wall_snap_axis") or prop_spec.get("wall_axis") or snap_to == "wall":
        return "wall"
    asset = str(prop_spec.get("asset") or "").lower()
    name = str(prop_spec.get("name") or "").lower()
    if any(tok in asset or tok in name for tok in _CEILING_ASSET_TOKENS):
        return "ceiling"
    if any(tok in asset or tok in name for tok in _WATER_ASSET_TOKENS):
        return "water"
    if any(tok in asset for tok in _WALL_ASSET_TOKENS):
        return "wall"
    return "surface"


def build_audit_report(
    issues: list[dict[str, Any]],
    checked_props: int,
    snapped: list[dict[str, Any]] | None = None,
    *,
    interior_density: dict[str, Any] | None = None,
    terrain_grounding: dict[str, Any] | None = None,
    camera_framing: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Construct the canonical `contact_audit.json` payload."""
    err_count = sum(1 for i in issues if i.get("severity", "error") == "error")
    warn_count = sum(1 for i in issues if i.get("severity") == "warning")
    payload: dict[str, Any] = {
        "schema_version": SCHEMA_VERSION,
        "passed": err_count == 0,
        "error_count": err_count,
        "warning_count": warn_count,
        "checked_props": int(checked_props),
        "issues": list(issues),
        "snapped": list(snapped or []),
    }
    if interior_density is not None:
        payload["interior_density"] = interior_density
    if terrain_grounding is not None:
        payload["terrain_grounding"] = terrain_grounding
    if camera_framing is not None:
        payload["camera_framing"] = camera_framing
    return payload


def project_point_to_camera_ndc(
    point: tuple[float, float, float],
    cam_at: tuple[float, float, float],
    cam_target: tuple[float, float, float],
    *,
    fov_deg: float = 48.0,
    aspect: float = 16.0 / 9.0,
) -> tuple[float, float, float] | None:
    """Project a 3D world point into camera NDC `(ndc_x, ndc_y, depth)` where `[0..1, 0..1]` is in-frame.

    Matches Blender's horizontal `FOV` camera (`to_track_quat('-Z', 'Y')`). Returns `None` if camera
    at/target coincide.
    """
    fx = float(cam_target[0]) - float(cam_at[0])
    fy = float(cam_target[1]) - float(cam_at[1])
    fz = float(cam_target[2]) - float(cam_at[2])
    flen = math.sqrt(fx * fx + fy * fy + fz * fz)
    if flen < 1e-8:
        return None
    fx, fy, fz = fx / flen, fy / flen, fz / flen

    # World up = +Z (fallback +Y if looking straight up/down)
    ux, uy, uz = (0.0, 0.0, 1.0) if abs(fz) < 0.99 else (0.0, 1.0, 0.0)
    # right = normalize(fwd x world_up)
    rx = fy * uz - fz * uy
    ry = fz * ux - fx * uz
    rz = fx * uy - fy * ux
    rlen = math.sqrt(rx * rx + ry * ry + rz * rz)
    if rlen < 1e-8:
        return None
    rx, ry, rz = rx / rlen, ry / rlen, rz / rlen
    # cam_up = right x fwd
    cux = ry * fz - rz * fy
    cuy = rz * fx - rx * fz
    cuz = rx * fy - ry * fx

    dx = float(point[0]) - float(cam_at[0])
    dy = float(point[1]) - float(cam_at[1])
    dz = float(point[2]) - float(cam_at[2])
    depth = dx * fx + dy * fy + dz * fz
    if depth <= 1e-5:
        return (0.5, 0.5, depth)

    x_cam = dx * rx + dy * ry + dz * rz
    y_cam = dx * cux + dy * cuy + dz * cuz
    tan_hx = max(1e-5, math.tan(0.5 * math.radians(float(fov_deg))))
    tan_hy = max(1e-5, tan_hx / max(1e-4, float(aspect)))
    ndc_x = 0.5 + 0.5 * (x_cam / (depth * tan_hx))
    ndc_y = 0.5 + 0.5 * (y_cam / (depth * tan_hy))
    return (ndc_x, ndc_y, depth)


def audit_interior_density(
    rooms_meta: list[dict[str, Any]],
    prop_records: list[dict[str, Any]],
    *,
    min_props_per_room: int = 6,
    aabb_pad: float = 0.25,
    bvh_cache: Any = None,
) -> dict[str, Any]:
    """Verify every enterable room contains at least `min_props_per_room` furnished props.

    Pure-Python + Blender-compatible:
      - `rooms_meta`: list of `{"name": str, "min": [x0,y0,z0], "max": [x1,y1,z1], "min_props": optional_int}`
      - `prop_records`: list of prop dicts containing `"aabb"`, `"center"`, `"location"`, or live Blender `"obj"`.

    Emits `defect: "empty_interior"`, `severity: "error"` for any under-furnished room so bare empty
    buildings become a hard pipeline failure.
    """
    prop_centers: list[tuple[str, tuple[float, float, float]]] = []
    for idx, rec in enumerate(prop_records or []):
        if not isinstance(rec, dict) or rec.get("exclude_from_density"):
            continue
        pname = str(rec.get("name") or f"prop_{idx}")
        pt: tuple[float, float, float] | None = None

        if rec.get("aabb") is not None:
            aabb_raw = rec["aabb"]
            lo, hi = aabb_raw[0], aabb_raw[1]
            pt = (
                0.5 * (float(lo[0]) + float(hi[0])),
                0.5 * (float(lo[1]) + float(hi[1])),
                0.5 * (float(lo[2]) + float(hi[2])),
            )
        elif rec.get("center") is not None:
            c = rec["center"]
            pt = (float(c[0]), float(c[1]), float(c[2]))
        elif rec.get("obj") is not None:
            obj = rec["obj"]
            pname = str(rec.get("name") or getattr(obj, "name", pname))
            if bvh_cache is not None:
                entry = bvh_cache.get(obj)
                if entry is not None:
                    pt = aabb_center(entry["aabb"])
            if pt is None:
                try:
                    pt = aabb_center(get_world_aabb(obj, update_scene=False))
                except Exception:
                    loc = getattr(obj, "location", None)
                    if loc is not None:
                        pt = (float(loc[0]), float(loc[1]), float(loc[2]))
        elif rec.get("location") is not None:
            loc = rec["location"]
            pt = (float(loc[0]), float(loc[1]), float(loc[2]))

        if pt is not None:
            prop_centers.append((pname, pt))

    pad = float(aabb_pad)
    issues: list[dict[str, Any]] = []
    room_summaries: list[dict[str, Any]] = []

    for ridx, room in enumerate(rooms_meta or []):
        if not isinstance(room, dict):
            continue
        rname = str(room.get("name") or f"Room_{ridx}")
        rmin_raw = room.get("min")
        rmax_raw = room.get("max")
        if rmin_raw is None or rmax_raw is None:
            continue
        rmin = (float(rmin_raw[0]), float(rmin_raw[1]), float(rmin_raw[2]))
        rmax = (float(rmax_raw[0]), float(rmax_raw[1]), float(rmax_raw[2]))
        req = int(room.get("min_props", min_props_per_room))

        matched: list[str] = []
        for pname, (px, py, pz) in prop_centers:
            if (
                rmin[0] - pad <= px <= rmax[0] + pad
                and rmin[1] - pad <= py <= rmax[1] + pad
                and rmin[2] - pad <= pz <= rmax[2] + pad
            ):
                matched.append(pname)

        cnt = len(matched)
        ok = cnt >= req
        room_summaries.append(
            {
                "name": rname,
                "prop_count": cnt,
                "min_props": req,
                "passed": ok,
                "props": matched,
                "aabb": aabb_to_list((rmin, rmax)),
            }
        )
        if not ok:
            issues.append(
                {
                    "prop": rname,
                    "other": None,
                    "defect": "empty_interior",
                    "severity": "error",
                    "delta_studs": float(cnt - req),
                    "overlap_volume": None,
                    "prop_aabb": aabb_to_list((rmin, rmax)),
                    "room": rname,
                    "prop_count": cnt,
                    "min_props": req,
                    "message": (
                        f"Enterable room '{rname}' is under-furnished/empty: "
                        f"found {cnt} prop(s), requires >= {req}."
                    ),
                }
            )

    return {
        "passed": len(issues) == 0,
        "error_count": len(issues),
        "checked_rooms": len(room_summaries),
        "min_props_per_room": int(min_props_per_room),
        "rooms": room_summaries,
        "issues": issues,
    }


def compute_horizontal_pca_frame(
    points_xy: Iterable[tuple[float, float]],
) -> tuple[tuple[float, float], tuple[float, float], tuple[float, float]]:
    """Compute centroid `(cx, cy)` and orthonormal 2D principal axes `(axis_major, axis_minor)`.

    Works identically regardless of object yaw or whether transforms were baked into vertices.
    """
    pts = [(float(x), float(y)) for x, y in points_xy]
    if not pts:
        return ((0.0, 0.0), (1.0, 0.0), (0.0, 1.0))
    n = float(len(pts))
    cx = sum(x for x, _ in pts) / n
    cy = sum(y for _, y in pts) / n
    cxx = sum((x - cx) * (x - cx) for x, _ in pts) / n
    cyy = sum((y - cy) * (y - cy) for _, y in pts) / n
    cxy = sum((x - cx) * (y - cy) for x, y in pts) / n
    theta = 0.5 * math.atan2(2.0 * cxy, cxx - cyy)
    ax_l = (math.cos(theta), math.sin(theta))
    ax_t = (-ax_l[1], ax_l[0])
    return ((cx, cy), ax_l, ax_t)


def evaluate_mesh_craft_telemetry(
    name: str,
    verts: int,
    polys: int,
    tris: int,
    smooth_polys: int,
    axis_aligned_ratio: float = 0.0,
    *,
    min_smooth_verts: int = 40,
) -> dict[str, Any]:
    """Pure-Python hero-mesh craft evaluator flagging crude blocky primitive regressions."""
    v_cnt = int(verts)
    p_cnt = int(polys)
    t_cnt = int(tris)
    s_cnt = int(smooth_polys)
    smooth_ratio = round(s_cnt / max(1, p_cnt), 4)
    has_smooth = s_cnt > 0
    warnings: list[str] = []

    if v_cnt < int(min_smooth_verts):
        warnings.append(f"low_vertex_count({v_cnt} < {int(min_smooth_verts)})")
    if not has_smooth and t_cnt <= 24:
        warnings.append(f"flat_boxy_primitive(tris={t_cnt}, smooth_polys=0)")
    if axis_aligned_ratio >= 0.99 and v_cnt < max(int(min_smooth_verts), 64):
        warnings.append(f"all_axis_aligned_faces(verts={v_cnt})")

    return {
        "object": str(name),
        "verts": v_cnt,
        "polys": p_cnt,
        "tris": t_cnt,
        "smooth_polys": s_cnt,
        "smooth_ratio": smooth_ratio,
        "has_smooth_shading": has_smooth,
        "boxy_primitive_warning": len(warnings) > 0,
        "warnings": warnings,
    }


# ---------------------------------------------------------------------------
# Blender-Native Geometry & BVHTree Engine
# ---------------------------------------------------------------------------


def _ensure_view_layer_updated() -> None:
    import bpy

    if bpy.context is not None and getattr(bpy.context, "view_layer", None) is not None:
        bpy.context.view_layer.update()


def _extract_world_mesh_data(obj, depsgraph=None) -> tuple[list, list[tuple[int, ...]]]:
    """Extract evaluated world-space vertex positions and polygon vertex-index tuples."""
    import bpy

    if obj is None or obj.type != "MESH" or obj.data is None:
        return ([], [])

    use_eval = bool(getattr(obj, "modifiers", None))
    if use_eval:
        dg = depsgraph or bpy.context.evaluated_depsgraph_get()
        eval_obj = obj.evaluated_get(dg)
        me = eval_obj.to_mesh()
        try:
            mw = eval_obj.matrix_world.copy()
            verts = [mw @ v.co for v in me.vertices]
            polys = [tuple(p.vertices) for p in me.polygons]
            return (verts, polys)
        finally:
            eval_obj.to_mesh_clear()

    me = obj.data
    mw = obj.matrix_world.copy()
    verts = [mw @ v.co for v in me.vertices]
    polys = [tuple(p.vertices) for p in me.polygons]
    return (verts, polys)


def get_world_aabb(obj, *, depsgraph=None, update_scene: bool = True) -> AABB:
    """Compute exact evaluated world-space `(min_xyz, max_xyz)` AABB from transformed mesh vertices.

    Handles joined meshes, parent hierarchies, rotations, scales, and active modifiers accurately.
    """
    from mathutils import Vector

    if update_scene:
        _ensure_view_layer_updated()

    if obj is None:
        raise ValueError("get_world_aabb requires a valid Blender object")

    verts, _ = _extract_world_mesh_data(obj, depsgraph=depsgraph)
    if verts:
        xs = [v.x for v in verts]
        ys = [v.y for v in verts]
        zs = [v.z for v in verts]
        return ((min(xs), min(ys), min(zs)), (max(xs), max(ys), max(zs)))

    # Fallback for empties or zero-vertex objects
    mw = obj.matrix_world.copy()
    if getattr(obj, "bound_box", None):
        pts = [mw @ Vector(corner) for corner in obj.bound_box]
        xs = [p.x for p in pts]
        ys = [p.y for p in pts]
        zs = [p.z for p in pts]
        return ((min(xs), min(ys), min(zs)), (max(xs), max(ys), max(zs)))

    loc = mw.translation
    t = (float(loc.x), float(loc.y), float(loc.z))
    return (t, t)


class BVHCache:
    """Caches world-space `BVHTree` and AABB data per Blender mesh object for fast batch snapping/auditing."""

    def __init__(self) -> None:
        self._entries: dict[int, dict[str, Any]] = {}

    def invalidate(self, obj) -> None:
        if obj is not None:
            self._entries.pop(id(obj), None)

    def clear(self) -> None:
        self._entries.clear()

    def get(self, obj, *, update_scene: bool = False) -> dict[str, Any] | None:
        from mathutils import Vector
        from mathutils.bvhtree import BVHTree

        if obj is None or obj.type != "MESH" or obj.data is None:
            return None
        key = id(obj)
        cached = self._entries.get(key)
        if cached is not None:
            return cached

        if update_scene:
            _ensure_view_layer_updated()
        verts, polys = _extract_world_mesh_data(obj)
        if not verts or not polys:
            return None

        xs = [v.x for v in verts]
        ys = [v.y for v in verts]
        zs = [v.z for v in verts]
        aabb: AABB = ((min(xs), min(ys), min(zs)), (max(xs), max(ys), max(zs)))

        # Fan-triangulate quads/n-gons so BVHTree.overlap & ray_cast are exact on all Blender versions
        tris: list[tuple[int, int, int]] = []
        for poly in polys:
            if len(poly) == 3:
                tris.append((poly[0], poly[1], poly[2]))
            elif len(poly) > 3:
                p0 = poly[0]
                for k in range(1, len(poly) - 1):
                    tris.append((p0, poly[k], poly[k + 1]))
        if not tris:
            return None

        bvh = BVHTree.FromPolygons(verts, tris, all_triangles=True)

        # Precompute triangle world normals & centroids for exact wall-plane penetration depth
        poly_normals: list[Vector] = []
        poly_centers: list[Vector] = []
        for tri in tris:
            v0, v1, v2 = verts[tri[0]], verts[tri[1]], verts[tri[2]]
            n = (v1 - v0).cross(v2 - v0)
            if n.length > 1e-9:
                n.normalize()
            else:
                n = Vector((0.0, 0.0, 1.0))
            c = (v0 + v1 + v2) / 3.0
            poly_normals.append(n)
            poly_centers.append(c)

        entry = {
            "obj": obj,
            "name": obj.name,
            "bvh": bvh,
            "aabb": aabb,
            "verts": verts,
            "polys": tris,
            "poly_normals": poly_normals,
            "poly_centers": poly_centers,
        }
        self._entries[key] = entry
        return entry


def _raycast_vertical_hits(
    bvh,
    x: float,
    y: float,
    z_top: float,
    z_bot: float,
    *,
    max_hits: int = 32,
) -> list[tuple[float, float]]:
    """Cast downward from `(x, y, z_top)` to `z_bot`, returning all `(hit_z, normal_z)` tuples."""
    from mathutils import Vector

    hits: list[tuple[float, float]] = []
    direction = Vector((0.0, 0.0, -1.0))
    cur_z = float(z_top)
    eps = 1e-3
    for _ in range(max_hits):
        rem = cur_z - z_bot
        if rem <= eps:
            break
        loc, normal, _idx, _dist = bvh.ray_cast(Vector((x, y, cur_z)), direction, rem)
        if loc is None:
            break
        hits.append((float(loc.z), float(normal.z)))
        cur_z = float(loc.z) - eps
    return hits


def _is_point_inside_bvh_vertically(
    bvh,
    x: float,
    y: float,
    z: float,
    search_up: float,
    search_down: float = 4.0,
) -> tuple[bool, float | None]:
    """Check if `(x, y, z)` lies strictly inside a closed support slab by casting `+Z` and `-Z`.

    Inside a closed mesh, going `+Z` hits the interior of the top face (`normal.z > 0.5`) and going
    `-Z` hits the interior of the bottom face (`normal.z < -0.5`). Requiring both prevents false
    positives beneath single-sided planes or ceilings.
    """
    from mathutils import Vector

    loc_up, norm_up, _idx_u, _dist_u = bvh.ray_cast(
        Vector((x, y, z + 1e-4)), Vector((0.0, 0.0, 1.0)), max(0.05, search_up)
    )
    if loc_up is None or float(norm_up.z) <= 0.5:
        return (False, None)
    loc_dn, norm_dn, _idx_d, _dist_d = bvh.ray_cast(
        Vector((x, y, z - 1e-4)), Vector((0.0, 0.0, -1.0)), max(0.05, search_down)
    )
    if loc_dn is not None and float(norm_dn.z) < -0.5:
        return (True, float(loc_up.z))
    return (False, None)


def _collect_vertical_support_hits(
    prop_obj,
    prop_aabb: AABB,
    support_objs: Iterable,
    cache: BVHCache,
    *,
    max_search_up: float,
    max_search_down: float,
    prop_entry: dict[str, Any] | None = None,
) -> list[dict[str, Any]]:
    """Trace a 9-point footprint grid across `support_objs` to find all candidate top surfaces."""
    pts = sample_footprint_xy(prop_aabb)
    prop_min_z = prop_aabb[0][2]
    prop_max_z = prop_aabb[1][2]
    z_top = prop_min_z + max(0.05, float(max_search_up))
    z_bot = prop_min_z - max(0.05, float(max_search_down))

    all_hits: list[dict[str, Any]] = []
    seen_ids: set[int] = set()
    for sup in support_objs or ():
        if sup is None or sup is prop_obj or id(sup) in seen_ids:
            continue
        seen_ids.add(id(sup))
        entry = cache.get(sup)
        if entry is None:
            continue
        saabb = entry["aabb"]
        if not aabb_intersects_xy(prop_aabb, saabb, pad=0.02):
            continue
        if saabb[1][2] < z_bot - 0.05 or saabb[0][2] > z_top + 0.05:
            continue

        bvh = entry["bvh"]
        # Determine exact Z intervals where prop triangles actually overlap this support mesh
        overlap_z_ranges: list[tuple[float, float]] = []
        if prop_entry is not None and aabb_intersects_3d(prop_aabb, saabb, pad=0.01):
            ov_pairs = prop_entry["bvh"].overlap(bvh)
            if ov_pairs:
                s_polys = entry["polys"]
                s_verts = entry["verts"]
                z_vals = []
                for _pi, si in ov_pairs:
                    for vi in s_polys[si]:
                        z_vals.append(float(s_verts[vi].z))
                if z_vals:
                    overlap_z_ranges.append((min(z_vals), max(z_vals)))

        for idx_pt, (px, py) in enumerate(pts):
            is_center = idx_pt == 0
            raw_hits = _raycast_vertical_hits(bvh, px, py, z_top, z_bot)
            inside_solid, inside_top_z = _is_point_inside_bvh_vertically(
                bvh, px, py, prop_min_z, max_search_up, max_search_down
            )

            for hz, nz in raw_hits:
                if nz <= 0.5:
                    continue
                penetrated = False
                if hz > prop_min_z + 1e-3:
                    # Strictly inside solid below top face -> definitely sunk into this support
                    if inside_solid and inside_top_z is not None and abs(hz - inside_top_z) <= 0.06:
                        penetrated = True
                    # Support top slices through prop height AND (BVH triangles overlap near hz or
                    # no bottom-face-above-prop separation)
                    elif hz <= prop_max_z + 0.02:
                        if overlap_z_ranges:
                            for oz0, oz1 in overlap_z_ranges:
                                if oz0 - 0.15 <= hz <= oz1 + 0.15:
                                    penetrated = True
                                    break
                        elif prop_entry is None:
                            penetrated = True
                all_hits.append(
                    {
                        "z": hz,
                        "support": entry["name"],
                        "support_obj": sup,
                        "penetrated": penetrated,
                        "is_center": is_center,
                    }
                )
    return all_hits


def _probe_wall_along_axis(
    prop_aabb: AABB,
    wall_objs: Iterable,
    prop_obj,
    cache: BVHCache,
    axis_idx: int,
    sign: float,
    *,
    search_dist: float,
    start_back_pad: float = 0.5,
) -> tuple[float | None, str | None]:
    """Cast a 5-point horizontal grid along `(axis_idx, sign)` onto `wall_objs`.

    Returns `(wall_coord, wall_name)` for the closest wall face whose outward normal opposes the
    cast direction (`normal[axis_idx] * sign < -0.5`).
    """
    from mathutils import Vector

    lo, hi = prop_aabb
    other_h = 1 - axis_idx
    c_h = 0.5 * (lo[other_h] + hi[other_h])
    h_half = max(0.0, 0.5 * (hi[other_h] - lo[other_h]) * 0.65)
    c_z = 0.5 * (lo[2] + hi[2])
    z_half = max(0.0, 0.5 * (hi[2] - lo[2]) * 0.65)

    sample_offsets = [(0.0, 0.0)]
    if h_half > 1e-4 and z_half > 1e-4:
        sample_offsets.extend(
            [(-h_half, -z_half), (h_half, -z_half), (h_half, z_half), (-h_half, z_half)]
        )
    elif z_half > 1e-4:
        sample_offsets.extend([(0.0, -z_half), (0.0, z_half)])
    elif h_half > 1e-4:
        sample_offsets.extend([(-h_half, 0.0), (h_half, 0.0)])

    start_coord = (lo[axis_idx] - start_back_pad) if sign > 0.0 else (hi[axis_idx] + start_back_pad)
    span = (hi[axis_idx] - lo[axis_idx]) + start_back_pad + max(0.05, search_dist)
    direction = Vector((sign, 0.0, 0.0)) if axis_idx == 0 else Vector((0.0, sign, 0.0))

    best_coord: float | None = None
    best_wall: str | None = None
    seen_ids: set[int] = set()

    for wobj in wall_objs or ():
        if wobj is None or wobj is prop_obj or id(wobj) in seen_ids:
            continue
        seen_ids.add(id(wobj))
        entry = cache.get(wobj)
        if entry is None:
            continue
        waabb = entry["aabb"]
        # Fast perpendicular + Z bounds filter
        if waabb[1][2] < lo[2] - 0.05 or waabb[0][2] > hi[2] + 0.05:
            continue
        if waabb[1][other_h] < lo[other_h] - 0.05 or waabb[0][other_h] > hi[other_h] + 0.05:
            continue

        bvh = entry["bvh"]
        for dh, dz in sample_offsets:
            origin = [0.0, 0.0, c_z + dz]
            origin[axis_idx] = start_coord
            origin[other_h] = c_h + dh
            cur_origin = Vector(origin)
            rem = span
            for _ in range(12):
                if rem <= 1e-4:
                    break
                loc, normal, _idx, dist = bvh.ray_cast(cur_origin, direction, rem)
                if loc is None:
                    break
                n_comp = float(normal[axis_idx])
                if n_comp * sign < -0.5:
                    coord = float(loc[axis_idx])
                    # Choose the face closest to the room side so backplate never slices brick/trim
                    if best_coord is None or (sign > 0.0 and coord < best_coord) or (sign < 0.0 and coord > best_coord):
                        best_coord = coord
                        best_wall = entry["name"]
                    break
                step = float(dist) + 1e-3
                cur_origin = cur_origin + direction * step
                rem -= step

    return (best_coord, best_wall)


def _measure_wall_penetration(
    prop_entry: dict[str, Any],
    wall_objs: Iterable,
    cache: BVHCache,
) -> list[dict[str, Any]]:
    """Measure exact horizontal wall penetrations for `prop_entry` against `wall_objs`.

    Uses `BVHTree.overlap` to eliminate false positives inside hollow building AABBs, then
    computes penetration depth and push-out direction along the opposing wall normal.
    """
    prop_obj = prop_entry["obj"]
    paabb = prop_entry["aabb"]
    plo, phi = paabb
    penetrations: list[dict[str, Any]] = []
    seen_ids: set[int] = set()

    for wobj in wall_objs or ():
        if wobj is None or wobj is prop_obj or id(wobj) in seen_ids:
            continue
        seen_ids.add(id(wobj))
        wentry = cache.get(wobj)
        if wentry is None:
            continue
        if not aabb_intersects_3d(paabb, wentry["aabb"], pad=0.01):
            continue

        ov_pairs = prop_entry["bvh"].overlap(wentry["bvh"])
        if not ov_pairs:
            continue

        # Method 1: Cardinal raycast penetration across the prop AABB into this wall.
        # Pick the MINIMAL escape penetration (so a thin wall pulls back instead of pushing through).
        cardinal_candidates: list[tuple[float, int, float]] = []
        for _ax_name, ax_idx, cast_sign in _CARDINAL_AXES:
            w_coord, _ = _probe_wall_along_axis(
                paabb,
                [wobj],
                prop_obj,
                cache,
                ax_idx,
                cast_sign,
                search_dist=0.05,
                start_back_pad=0.08,
            )
            if w_coord is None:
                continue
            pen = (phi[ax_idx] - w_coord) if cast_sign > 0.0 else (w_coord - plo[ax_idx])
            if 0.0 < pen < (phi[ax_idx] - plo[ax_idx]) + 0.05:
                cardinal_candidates.append((float(pen), ax_idx, -cast_sign))

        best_depth = 0.0
        best_axis_idx: int | None = None
        best_push_sign = 0.0

        if cardinal_candidates:
            best_depth, best_axis_idx, best_push_sign = min(cardinal_candidates, key=lambda c: c[0])
        else:
            # Method 2 fallback: Vertex depth behind intersecting vertical wall face planes
            # (handles corner-only or angled walls that missed the 5-point cardinal grid)
            p_verts = prop_entry["verts"]
            p_polys = prop_entry["polys"]
            w_normals = wentry["poly_normals"]
            w_centers = wentry["poly_centers"]
            seen_w_faces: set[int] = set()
            for pi, wi in ov_pairs:
                if wi in seen_w_faces:
                    continue
                seen_w_faces.add(wi)
                wn = w_normals[wi]
                if abs(float(wn.z)) > 0.35:
                    continue  # horizontal face (floor/ceiling/sill), not a vertical wall face
                wc = w_centers[wi]
                if abs(float(wn.x)) >= abs(float(wn.y)):
                    ax_i = 0
                    push_s = 1.0 if float(wn.x) >= 0.0 else -1.0
                else:
                    ax_i = 1
                    push_s = 1.0 if float(wn.y) >= 0.0 else -1.0

                max_v_pen = 0.0
                for vi in p_polys[pi]:
                    d = float((wc - p_verts[vi]).dot(wn))
                    if d > max_v_pen:
                        max_v_pen = d
                max_v_pen = min(max_v_pen, float(phi[ax_i] - plo[ax_i]))
                if max_v_pen > best_depth:
                    best_depth = max_v_pen
                    best_axis_idx = ax_i
                    best_push_sign = push_s

        if best_depth > 1e-4 and best_axis_idx is not None:
            penetrations.append(
                {
                    "wall": wentry["name"],
                    "wall_obj": wobj,
                    "axis_idx": best_axis_idx,
                    "push_sign": best_push_sign,
                    "push_axis": canonical_axis_name(best_axis_idx, best_push_sign),
                    "depth": round(float(best_depth), 4),
                }
            )

    return penetrations


def _is_overlap_center_inside_both(entry_a: dict[str, Any], entry_b: dict[str, Any]) -> bool:
    """Return True if the center of the 3D AABB intersection lies inside both closed solids."""
    alo, ahi = entry_a["aabb"]
    blo, bhi = entry_b["aabb"]
    ix0, ix1 = max(alo[0], blo[0]), min(ahi[0], bhi[0])
    iy0, iy1 = max(alo[1], blo[1]), min(ahi[1], bhi[1])
    iz0, iz1 = max(alo[2], blo[2]), min(ahi[2], bhi[2])
    if ix1 <= ix0 or iy1 <= iy0 or iz1 <= iz0:
        return False
    cx, cy, cz = 0.5 * (ix0 + ix1), 0.5 * (iy0 + iy1), 0.5 * (iz0 + iz1)
    span_a = max(1.0, ahi[2] - alo[2] + 1.0)
    span_b = max(1.0, bhi[2] - blo[2] + 1.0)
    in_a, _ = _is_point_inside_bvh_vertically(entry_a["bvh"], cx, cy, cz, span_a, span_a)
    if not in_a:
        return False
    in_b, _ = _is_point_inside_bvh_vertically(entry_b["bvh"], cx, cy, cz, span_b, span_b)
    return in_b


def _is_prop_strictly_inside(inner_entry: dict[str, Any], outer_entry: dict[str, Any]) -> bool:
    """Detect when one solid prop is strictly nested inside another without surface triangles crossing."""
    from mathutils import Vector

    ilo, ihi = inner_entry["aabb"]
    olo, ohi = outer_entry["aabb"]
    if not (
        ilo[0] >= olo[0] - 1e-3
        and ihi[0] <= ohi[0] + 1e-3
        and ilo[1] >= olo[1] - 1e-3
        and ihi[1] <= ohi[1] + 1e-3
        and ilo[2] >= olo[2] - 1e-3
        and ihi[2] <= ohi[2] + 1e-3
    ):
        return False
    cx, cy, cz = aabb_center(inner_entry["aabb"])
    # Cast +Z from center; if first hit on outer_entry has normal.z > 0, center is inside outer solid
    loc, normal, _idx, _dist = outer_entry["bvh"].ray_cast(
        Vector((cx, cy, cz)), Vector((0.0, 0.0, 1.0)), (ohi[2] - olo[2]) + 1.0
    )
    return loc is not None and float(normal.z) > 0.2


def snap_prop_to_support(
    prop_obj,
    support_objs: list,
    max_search_up: float = 2.5,
    max_search_down: float = 4.0,
    wall_objs: list | None = None,
    wall_clearance: float = 0.02,
    wall_snap_axis: str | None = None,
    *,
    bvh_cache: BVHCache | None = None,
) -> dict[str, Any]:
    """Snap `prop_obj` cleanly onto real Blender support or wall geometry using BVHTree raycasts.

    Modes:
      - `wall_snap_axis` is None (default): casts a 9-point footprint grid vertically against
        `support_objs` to find the true highest support top surface Z under the prop and translates
        `prop_obj.location.z` so `prop_min_z == support_top_z` (0.000 gap, 0.000 sinking).
        If `wall_objs` is supplied and the prop penetrates a wall behind a shelf/counter, pushes
        the prop along the wall normal by the minimal offset to clear the wall while remaining
        supported on its shelf/table.
      - `wall_snap_axis` in `{'+X', '-X', '+Y', '-Y'}`: casts horizontally toward the wall along
        `wall_snap_axis` onto `wall_objs` (falling back to `support_objs` if `wall_objs` is None)
        so the prop backplate sits dead-flush against the wall surface.
    """
    cache = bvh_cache if bvh_cache is not None else BVHCache()
    _ensure_view_layer_updated()
    cache.invalidate(prop_obj)

    before_aabb = get_world_aabb(prop_obj, update_scene=False)
    start_loc = (float(prop_obj.location.x), float(prop_obj.location.y), float(prop_obj.location.z))

    # --- Mode A: Flush horizontal wall-mount snapping ---
    if wall_snap_axis is not None:
        axis_idx, sign = parse_axis(wall_snap_axis)
        targets = wall_objs if wall_objs is not None else support_objs
        flush_eps = DEFAULT_THRESHOLDS["wall_mount_flush_eps"]
        wall_coord, wall_name = _probe_wall_along_axis(
            before_aabb,
            targets,
            prop_obj,
            cache,
            axis_idx,
            sign,
            search_dist=max(float(max_search_down), float(max_search_up)),
            start_back_pad=max(0.5, float(max_search_up)),
        )
        snapped = False
        if wall_coord is not None:
            if sign > 0.0:
                delta = (wall_coord - flush_eps) - before_aabb[1][axis_idx]
            else:
                delta = (wall_coord + flush_eps) - before_aabb[0][axis_idx]
            if axis_idx == 0:
                prop_obj.location.x += delta
            else:
                prop_obj.location.y += delta
            _ensure_view_layer_updated()
            cache.invalidate(prop_obj)
            snapped = True

        after_aabb = get_world_aabb(prop_obj, update_scene=False)
        delta_xyz = [
            round(float(prop_obj.location.x) - start_loc[0], 5),
            round(float(prop_obj.location.y) - start_loc[1], 5),
            round(float(prop_obj.location.z) - start_loc[2], 5),
        ]
        return {
            "prop": prop_obj.name,
            "snapped": snapped,
            "mode": "wall",
            "support": wall_name,
            "support_z": None,
            "wall_coord": round(float(wall_coord), 5) if wall_coord is not None else None,
            "wall_snap_axis": canonical_axis_name(axis_idx, sign),
            "delta_xyz": delta_xyz,
            "before_aabb": aabb_to_list(before_aabb),
            "after_aabb": aabb_to_list(after_aabb),
            "wall_adjustment": None,
        }

    # --- Mode B: Vertical support contact snapping (+ optional wall clearance push-out) ---
    prop_entry = cache.get(prop_obj)
    hits = _collect_vertical_support_hits(
        prop_obj,
        before_aabb,
        support_objs,
        cache,
        max_search_up=max_search_up,
        max_search_down=max_search_down,
        prop_entry=prop_entry,
    )
    chosen = select_support_elevation(
        before_aabb[0][2],
        before_aabb[1][2],
        hits,
        band_tol=DEFAULT_THRESHOLDS["band_tol"],
    )

    snapped = False
    support_name: str | None = None
    support_z: float | None = None
    if chosen is not None:
        support_z = float(chosen["max_z"])
        support_name = str(chosen["support"])
        dz = support_z - before_aabb[0][2]
        if abs(dz) > 1e-6:
            prop_obj.location.z += dz
            _ensure_view_layer_updated()
            cache.invalidate(prop_obj)
        snapped = True

    # Optional wall-clearance push-out while staying supported on the same shelf/table/floor
    wall_adjustment: dict[str, Any] | None = None
    if wall_objs:
        for _pass in range(2):
            cur_entry = cache.get(prop_obj)
            if cur_entry is None:
                break
            pens = _measure_wall_penetration(cur_entry, wall_objs, cache)
            if not pens:
                break
            worst = max(pens, key=lambda p: p["depth"])
            if worst["depth"] <= 1e-4:
                break

            ax_idx = worst["axis_idx"]
            push_sign = worst["push_sign"]
            desired_shift = push_sign * (worst["depth"] + float(wall_clearance))
            orig_coord = float(prop_obj.location[ax_idx])

            def _apply_shift(shift_val: float) -> bool:
                prop_obj.location[ax_idx] = orig_coord + shift_val
                _ensure_view_layer_updated()
                cache.invalidate(prop_obj)
                if support_z is None:
                    return True
                cand_aabb = get_world_aabb(prop_obj, update_scene=False)
                cand_hits = _collect_vertical_support_hits(
                    prop_obj,
                    cand_aabb,
                    support_objs,
                    cache,
                    max_search_up=0.25,
                    max_search_down=0.35,
                    prop_entry=None,
                )
                # Confirm at least center or 2 footprint points stay on the same support elevation
                on_sup = [h for h in cand_hits if abs(h["z"] - support_z) <= 0.12]
                return any(h["is_center"] for h in on_sup) or len(on_sup) >= 2

            clamped = False
            applied_shift = desired_shift
            if not _apply_shift(desired_shift):
                # Binary-search largest push that keeps the prop supported on its shelf/table
                lo_t, hi_t = 0.0, 1.0
                best_t = 0.0
                for _ in range(8):
                    mid_t = 0.5 * (lo_t + hi_t)
                    if _apply_shift(desired_shift * mid_t):
                        best_t = mid_t
                        lo_t = mid_t
                    else:
                        hi_t = mid_t
                applied_shift = desired_shift * best_t
                _apply_shift(applied_shift)
                clamped = True

            # Re-level Z cleanly if the shifted footprint sits on a slightly sloped/crowned surface
            if support_z is not None and abs(applied_shift) > 1e-5:
                shifted_aabb = get_world_aabb(prop_obj, update_scene=False)
                re_hits = _collect_vertical_support_hits(
                    prop_obj,
                    shifted_aabb,
                    support_objs,
                    cache,
                    max_search_up=0.25,
                    max_search_down=0.35,
                    prop_entry=cache.get(prop_obj),
                )
                re_chosen = select_support_elevation(
                    shifted_aabb[0][2],
                    shifted_aabb[1][2],
                    re_hits,
                    band_tol=DEFAULT_THRESHOLDS["band_tol"],
                )
                if re_chosen is not None and abs(re_chosen["max_z"] - support_z) <= 0.20:
                    support_z = float(re_chosen["max_z"])
                    dz2 = support_z - shifted_aabb[0][2]
                    if abs(dz2) > 1e-6:
                        prop_obj.location.z += dz2
                        _ensure_view_layer_updated()
                        cache.invalidate(prop_obj)

            wall_adjustment = {
                "wall": worst["wall"],
                "axis": worst["push_axis"],
                "delta": round(float(applied_shift), 5),
                "penetration_before": worst["depth"],
                "clamped_to_support": clamped,
            }
            if clamped or abs(applied_shift) <= 1e-5:
                break

    after_aabb = get_world_aabb(prop_obj, update_scene=False)
    delta_xyz = [
        round(float(prop_obj.location.x) - start_loc[0], 5),
        round(float(prop_obj.location.y) - start_loc[1], 5),
        round(float(prop_obj.location.z) - start_loc[2], 5),
    ]
    return {
        "prop": prop_obj.name,
        "snapped": snapped,
        "mode": "vertical",
        "support": support_name,
        "support_z": round(float(support_z), 5) if support_z is not None else None,
        "wall_coord": None,
        "wall_snap_axis": None,
        "delta_xyz": delta_xyz,
        "before_aabb": aabb_to_list(before_aabb),
        "after_aabb": aabb_to_list(after_aabb),
        "wall_adjustment": wall_adjustment,
    }


def audit_scene_contacts(
    prop_records: list[dict[str, Any]],
    support_objs: list,
    wall_objs: list,
    output_json: Path | str | None = None,
    *,
    bvh_cache: BVHCache | None = None,
    include_props_as_supports: bool = True,
    thresholds: dict[str, float] | None = None,
    rooms_meta: list[dict[str, Any]] | None = None,
    foundation_objs: list | None = None,
    terrain_objs: list | None = None,
    min_props_per_room: int = 6,
    max_corner_gap: float = 0.08,
    cameras_spec: list[dict[str, Any]] | None = None,
    scene_objs: list | None = None,
    near_clearance: float = 0.45,
) -> dict[str, Any]:
    """Audit EVERY placed prop in a Blender scene for floating, support sinking, wall penetration,
    and sibling prop overlap. Optionally writes `contact_audit.json`.

    Each item in `prop_records` is a dict containing at minimum `{"obj": bpy_obj}` (or `{"name": str}`
    matching an object in `bpy.data.objects`), plus optional keys:
      - `name`: display name (defaults to `obj.name`)
      - `mount`: `'floor' | 'surface' | 'shelf' | 'table' | 'wall' | 'ceiling' | 'inset'`
      - `wall_snap_axis`: `'+X' | '-X' | '+Y' | '-Y'` (implies `mount='wall'` if `mount` omitted)
      - `ignore_overlap`: bool (skip sibling overlap checks for rugs / intentional planter foliage)
      - `snapped`: optional dict returned by `snap_prop_to_support()`
    """
    import bpy

    cfg = dict(DEFAULT_THRESHOLDS)
    if thresholds:
        cfg.update(thresholds)

    cache = bvh_cache if bvh_cache is not None else BVHCache()
    _ensure_view_layer_updated()

    # Resolve live Blender objects for each record
    resolved: list[dict[str, Any]] = []
    snapped_log: list[dict[str, Any]] = []
    for rec in prop_records or []:
        obj = rec.get("obj")
        if obj is None and rec.get("name"):
            obj = bpy.data.objects.get(str(rec["name"]))
        if obj is None or obj.type != "MESH":
            continue
        entry = cache.get(obj)
        if entry is None:
            continue
        name = str(rec.get("name") or obj.name)
        wall_axis = rec.get("wall_snap_axis") or rec.get("wall_axis")
        mount = str(rec.get("mount") or ("wall" if wall_axis else "surface")).strip().lower()
        if rec.get("snapped"):
            snapped_log.append(rec["snapped"])
        resolved.append(
            {
                "name": name,
                "obj": obj,
                "entry": entry,
                "mount": mount,
                "wall_snap_axis": wall_axis,
                "ignore_overlap": bool(rec.get("ignore_overlap", False)),
            }
        )

    # Candidate support objects: explicit supports + optionally other floor/surface props
    all_supports = list(support_objs or [])
    if include_props_as_supports:
        seen_sup = {id(o) for o in all_supports if o is not None}
        for r in resolved:
            if r["mount"] not in ("wall", "ceiling", "water") and id(r["obj"]) not in seen_sup:
                all_supports.append(r["obj"])
                seen_sup.add(id(r["obj"]))

    issues: list[dict[str, Any]] = []
    float_tol = float(cfg["floating_gap"])
    sunk_tol = float(cfg["sunk_depth"])
    wall_pen_tol = float(cfg["wall_penetration"])

    # --- Per-prop checks: floating, sunk_into_support, wall_penetration ---
    for r in resolved:
        obj = r["obj"]
        entry = r["entry"]
        aabb = entry["aabb"]
        aabb_json = aabb_to_list(aabb)
        mount = r["mount"]
        prop_min_z = aabb[0][2]
        prop_max_z = aabb[1][2]

        # 1) Wall-mounted item flushness check (when wall_snap_axis is explicitly provided)
        if mount == "wall":
            if r["wall_snap_axis"]:
                ax_idx, sign = parse_axis(r["wall_snap_axis"])
                targets = wall_objs if wall_objs else support_objs
                w_coord, w_name = _probe_wall_along_axis(
                    aabb,
                    targets,
                    obj,
                    cache,
                    ax_idx,
                    sign,
                    search_dist=4.0,
                    start_back_pad=1.5,
                )
                if w_coord is None:
                    issues.append(
                        {
                            "prop": r["name"],
                            "other": None,
                            "defect": "floating",
                            "severity": "error",
                            "delta_studs": None,
                            "overlap_volume": None,
                            "prop_aabb": aabb_json,
                            "message": f"Wall-mounted prop '{r['name']}' has no wall geometry along {r['wall_snap_axis']}.",
                        }
                    )
                else:
                    gap = (w_coord - aabb[1][ax_idx]) if sign > 0.0 else (aabb[0][ax_idx] - w_coord)
                    if gap > float_tol:
                        issues.append(
                            {
                                "prop": r["name"],
                                "other": w_name,
                                "defect": "floating",
                                "severity": "error",
                                "delta_studs": round(float(gap), 4),
                                "overlap_volume": None,
                                "prop_aabb": aabb_json,
                                "message": (
                                    f"Wall-mounted prop '{r['name']}' floats {gap:.3f} studs off "
                                    f"wall '{w_name}' along {r['wall_snap_axis']}."
                                ),
                            }
                        )
            continue

        # 2) Ceiling-hung items and water-mounted craft/mooring poles skip solid-ground contact checks
        if mount in ("ceiling", "water"):
            continue

        # 3) Vertical contact check: sunk_into_support & floating
        hits = _collect_vertical_support_hits(
            obj,
            aabb,
            all_supports,
            cache,
            max_search_up=2.5,
            max_search_down=8.0,
            prop_entry=entry,
        )

        # Check for sinking into any penetrated support surface first
        pen_hits = [h for h in hits if h["penetrated"] and h["z"] > prop_min_z + sunk_tol]
        seated_hits = [h for h in hits if abs(h["z"] - prop_min_z) <= float_tol]
        sunk_flagged = False
        if pen_hits and mount != "inset":
            # Choose the penetrated band closest to prop_min_z
            pen_bands = cluster_elevations(pen_hits, band_tol=cfg["band_tol"])
            worst_pen = min(pen_bands, key=lambda b: abs(b["max_z"] - prop_min_z))
            # If prop is NOT cleanly seated at its own base, OR the penetrated support cuts right across its base
            base_sunk = (not seated_hits) or (worst_pen["max_z"] - prop_min_z < max(0.35, 0.5 * (prop_max_z - prop_min_z)))
            if base_sunk:
                delta = prop_min_z - worst_pen["max_z"]  # negative = sunk depth
                issues.append(
                    {
                        "prop": r["name"],
                        "other": worst_pen["support"],
                        "defect": "sunk_into_support",
                        "severity": "error",
                        "delta_studs": round(float(delta), 4),
                        "overlap_volume": None,
                        "prop_aabb": aabb_json,
                        "message": (
                            f"Prop '{r['name']}' is sunk {abs(delta):.3f} studs into support "
                            f"'{worst_pen['support']}' (prop_min_z={prop_min_z:.3f}, support_top_z={worst_pen['max_z']:.3f})."
                        ),
                    }
                )
                sunk_flagged = True

        # Check for floating above highest support below prop_min_z
        if not sunk_flagged:
            below_hits = [h for h in hits if h["z"] <= prop_min_z + sunk_tol]
            if not below_hits:
                issues.append(
                    {
                        "prop": r["name"],
                        "other": None,
                        "defect": "floating",
                        "severity": "error",
                        "delta_studs": None,
                        "overlap_volume": None,
                        "prop_aabb": aabb_json,
                        "message": f"Prop '{r['name']}' has no support mesh underneath its footprint.",
                    }
                )
            else:
                highest_below = max(below_hits, key=lambda h: float(h["z"]))
                gap = prop_min_z - float(highest_below["z"])
                if gap > float_tol:
                    issues.append(
                        {
                            "prop": r["name"],
                            "other": highest_below["support"],
                            "defect": "floating",
                            "severity": "error",
                            "delta_studs": round(float(gap), 4),
                            "overlap_volume": None,
                            "prop_aabb": aabb_json,
                            "message": (
                                f"Prop '{r['name']}' floats {gap:.3f} studs above support "
                                f"'{highest_below['support']}' (prop_min_z={prop_min_z:.3f}, support_top_z={highest_below['z']:.3f})."
                            ),
                        }
                    )

        # 4) Wall penetration check (non-wall-mounted, non-inset props)
        if wall_objs and mount != "inset":
            pens = _measure_wall_penetration(entry, wall_objs, cache)
            for p in pens:
                if p["depth"] > wall_pen_tol:
                    issues.append(
                        {
                            "prop": r["name"],
                            "other": p["wall"],
                            "defect": "wall_penetration",
                            "severity": "error",
                            "delta_studs": round(float(p["depth"]), 4),
                            "overlap_volume": None,
                            "prop_aabb": aabb_json,
                            "message": (
                                f"Prop '{r['name']}' penetrates wall '{p['wall']}' by {p['depth']:.3f} studs "
                                f"(push along {p['push_axis']})."
                            ),
                        }
                    )

    # --- Pairwise check: sibling_overlap ---
    n = len(resolved)
    for i in range(n):
        ra = resolved[i]
        if ra["ignore_overlap"] or ra["mount"] in ("wall", "ceiling", "inset", "water"):
            continue
        ea = ra["entry"]
        for j in range(i + 1, n):
            rb = resolved[j]
            if rb["ignore_overlap"] or rb["mount"] in ("wall", "ceiling", "inset", "water"):
                continue
            eb = rb["entry"]
            if not aabb_intersects_3d(ea["aabb"], eb["aabb"]):
                continue

            chk = check_aabb_sibling_overlap(
                ea["aabb"],
                eb["aabb"],
                volume_tol=cfg["overlap_volume"],
                min_axis_tol=cfg["overlap_min_axis"],
                min_rel_tol=cfg["overlap_min_rel"],
                vertical_stack_tol=cfg["vertical_stack_tol"],
                rug_max_height=cfg["rug_max_height"],
            )
            if not chk["overlaps"]:
                continue

            # Confirm real 3D mesh intersection or containment (prevents false positives for chairs tucked under tables!)
            mesh_hit = (
                bool(ea["bvh"].overlap(eb["bvh"]))
                or _is_overlap_center_inside_both(ea, eb)
                or _is_prop_strictly_inside(ea, eb)
                or _is_prop_strictly_inside(eb, ea)
            )
            if not mesh_hit:
                continue

            issues.append(
                {
                    "prop": ra["name"],
                    "other": rb["name"],
                    "defect": "sibling_overlap",
                    "severity": "error",
                    "delta_studs": round(float(min(chk["extents"])), 4),
                    "overlap_volume": chk["volume"],
                    "prop_aabb": aabb_to_list(ea["aabb"]),
                    "message": (
                        f"Props '{ra['name']}' and '{rb['name']}' overlap in 3D "
                        f"(volume={chk['volume']:.3f} studs^3, extents={chk['extents']})."
                    ),
                }
            )

    interior_res: dict[str, Any] | None = None
    if rooms_meta:
        interior_res = audit_interior_density(
            rooms_meta,
            prop_records,
            min_props_per_room=min_props_per_room,
            bvh_cache=cache,
        )
        issues.extend(interior_res["issues"])

    terrain_res: dict[str, Any] | None = None
    if foundation_objs:
        terrains = list(terrain_objs) if terrain_objs is not None else list(support_objs or [])
        terrain_res = audit_terrain_grounding(
            foundation_objs,
            terrains,
            max_corner_gap=max_corner_gap,
            bvh_cache=cache,
        )
        issues.extend(terrain_res["issues"])

    cam_res: dict[str, Any] | None = None
    if cameras_spec:
        if scene_objs is not None:
            cam_scene_objs = list(scene_objs)
        else:
            cam_scene_objs = list(bpy.data.objects)
        cam_res = audit_camera_framing(
            cameras_spec,
            cam_scene_objs,
            bvh_cache=cache,
            near_clearance=near_clearance,
        )
        issues.extend(cam_res["issues"])

    report = build_audit_report(
        issues,
        checked_props=len(resolved),
        snapped=snapped_log,
        interior_density=interior_res,
        terrain_grounding=terrain_res,
        camera_framing=cam_res,
    )
    if output_json is not None:
        out_path = Path(output_json)
        out_path.parent.mkdir(parents=True, exist_ok=True)
        out_path.write_text(json.dumps(report, indent=2), encoding="utf-8")
    return report


def classify_scene_objects(
    objects: Iterable,
    *,
    prop_objs: Iterable | None = None,
    include_water_as_support: bool = False,
) -> tuple[list, list]:
    """Convenience helper that partitions World v4 Blender mesh objects into `(support_objs, wall_objs)`.

    Supports all World v4 biomes (urban street, coastal waterfront pavilion, twilight lantern alley).
    Excludes atmosphere volumes, prototypes, distant skyline, glass panes, bulbs, wires, lights, and
    ocean/water planes (unless `include_water_as_support=True`).

    Explicit Blender custom properties take highest precedence:
      - `obj["v4_wall_role"]` (any truthy value) -> `wall_objs`
      - `obj["v4_support_role"]` in `{"shelf", "counter", "floor", "terrace", "ground", "support",
        "table", "deck", "promenade", "boardwalk", "steps"}` -> `support_objs`
    """
    prop_set = {id(o) for o in (prop_objs or []) if o is not None}
    support_objs: list = []
    wall_objs: list = []

    skip_tokens = ("atmosphere", "proto_", "skyline_", "_bulbs", "_wire", "_signface", "_chalkboard")
    wall_suffixes = ("_exterior", "_interior")
    wall_substrings = ("_glasswall", "_seawall")
    support_roles = {
        "shelf",
        "counter",
        "floor",
        "terrace",
        "ground",
        "support",
        "table",
        "deck",
        "promenade",
        "boardwalk",
        "steps",
        "plinth",
        "piazza",
        "quay",
        "riva",
        "bridge",
        "loggia",
        "palazzo",
        "fountain",
        "pedestal",
        "terrain",
        "catwalk",
        "mezzanine",
        "workbench",
        "holotable",
        "grotto",
        "conservatory",
        "cloister",
        "aqueduct",
        "podium",
        "orrerypodium",
        "library",
        "poolrim",
    }
    support_tokens = (
        "_floor",
        "_plinth",
        "_shelf",
        "_shelves",
        "_barcounter",
        "_counter",
        "_deck",
        "_terrace",
        "_promenade",
        "_boardwalk",
        "_steps",
        "_wooddark",
        "_roof",
        "street_sidewalk",
        "street_alley",
        "street_wetasphalt",
        "street_granitecurb",
        "street_irongrate",
        "coastal_",
        "alleycobble_",
        "yokocho_",
        "piazza",
        "quay",
        "riva",
        "bridge",
        "loggia",
        "palazzo",
        "fountain",
        "pedestal",
        "basaltterrain",
        "terrain",
        "biodome",
        "roverbay",
        "cantina",
        "catwalk",
        "tunnel",
        "mezzanine",
        "holotable",
        "workbench",
        "relicpedestal",
        "crystalgrotto",
        "conservatory",
        "cloister",
        "aqueduct",
        "orrerypodium",
        "library",
        "terrace",
        "poolrim",
        "rover_",
        "containment_",
        "console_",
        "cryorack_",
        "rug_",
    )
    sky_backdrop_tokens = ("skybackdrop", "gasgiant", "planetring", "starfield", "moon")
    non_support_v45_tokens = ("lightshaft", "decal", "waterfall", "poolwater", "reflectingpool")

    for obj in objects or ():
        if obj is None or getattr(obj, "type", None) != "MESH":
            continue
        nm = str(obj.name).lower()
        if any(tok in nm for tok in skip_tokens):
            continue

        # Explicit non-solid v4.5 custom properties ALWAYS exclude from solid supports/walls
        if hasattr(obj, "get") and (
            obj.get("v4_sky_backdrop", False)
            or obj.get("v4_decal", False)
            or obj.get("v4_light_shaft", False)
            or (obj.get("v4_water", False) and not include_water_as_support)
        ):
            continue

        # Explicit custom-property role overrides
        wall_role = obj.get("v4_wall_role", None) if hasattr(obj, "get") else None
        sup_role = str(obj.get("v4_support_role", "") or "").strip().lower() if hasattr(obj, "get") else ""

        if wall_role or sup_role == "wall":
            wall_objs.append(obj)
            continue
        if sup_role in support_roles:
            support_objs.append(obj)
            continue

        # Exclude planetary sky backdrop, decals, light shafts, waterfalls, and glowing magma/lava floors
        if any(tok in nm for tok in sky_backdrop_tokens):
            continue
        if any(tok in nm for tok in non_support_v45_tokens):
            if include_water_as_support and any(tok in nm for tok in ("waterfall", "poolwater", "reflectingpool")):
                support_objs.append(obj)
            continue
        is_magma = ("magma" in nm or "lava" in nm) and not any(
            tok in nm for tok in ("bridge", "catwalk", "tunnel", "_deck", "walkway")
        )
        if is_magma:
            continue

        # Exclude ocean/canal/fountain water planes from solid prop supports unless explicitly requested
        # (guard against architectural names containing "waterfront" or explicit support/wall suffixes)
        is_water = (
            "canalwater" in nm
            or "fountainwater" in nm
            or "ocean" in nm
            or (
                "water" in nm
                and "waterfront" not in nm
                and not any(
                    tok in nm
                    for tok in (
                        "_barcounter",
                        "_counter",
                        "_shelf",
                        "_deck",
                        "_terrace",
                        "_promenade",
                        "_boardwalk",
                        "_steps",
                        "_plinth",
                        "_floor",
                        "_seawall",
                        "poolrim",
                    )
                )
            )
        )
        if is_water:
            if include_water_as_support:
                support_objs.append(obj)
            continue

        # Wall classification (checked before broad biome tokens, and before _glass skip)
        is_biome_wall = ("wall" in nm) and (
            "shophouse" in nm
            or "pavilion" in nm
            or "palazzo" in nm
            or "biodome" in nm
            or "roverbay" in nm
            or "cantina" in nm
            or "conservatory" in nm
            or "cloister" in nm
            or "library" in nm
            or "aqueduct" in nm
        )
        if nm.endswith(wall_suffixes) or any(tok in nm for tok in wall_substrings) or is_biome_wall:
            wall_objs.append(obj)
            continue

        # Skip non-wall thin architectural glass panes (window panes, skylight glass)
        if "_glass" in nm:
            continue

        if id(obj) in prop_set or any(tok in nm for tok in support_tokens):
            support_objs.append(obj)

    return (support_objs, wall_objs)


def audit_hull_containment(
    hull_obj,
    interior_objs,
    *,
    tolerance: float = 0.02,
    bvh_cache: BVHCache | None = None,
) -> dict[str, Any]:
    """Verify every vertex of each interior mesh stays within the XY cross-section envelope of `hull_obj`
    at that vertex's Z height (catching flat decks/seats/floorboards poking through curved boat hulls).

    Works at any world-space yaw (auto-aligns via 2D horizontal PCA) and handles both elongated curved
    hulls (gondolas, boats) and circular/octagonal basins via exact Blender `BVHTree` raycasts.
    """
    from mathutils import Vector

    cache = bvh_cache if bvh_cache is not None else BVHCache()
    _ensure_view_layer_updated()

    hull_entry = cache.get(hull_obj)
    if hull_entry is None:
        raise ValueError("audit_hull_containment requires a valid Blender MESH hull_obj")

    h_verts = hull_entry["verts"]
    h_bvh = hull_entry["bvh"]
    (cx, cy), ax_l, ax_t = compute_horizontal_pca_frame((v.x, v.y) for v in h_verts)

    # Project hull vertices into principal (s, t, z) coordinates
    h_proj: list[tuple[float, float, float]] = []
    for v in h_verts:
        dx, dy = float(v.x) - cx, float(v.y) - cy
        s = dx * ax_l[0] + dy * ax_l[1]
        t = dx * ax_t[0] + dy * ax_t[1]
        h_proj.append((s, t, float(v.z)))

    s_min = min(p[0] for p in h_proj)
    s_max = max(p[0] for p in h_proj)
    t_abs_max = max(abs(p[1]) for p in h_proj)
    r_max = max(math.hypot(p[0], p[1]) for p in h_proj)
    hull_z_min = min(p[2] for p in h_proj)
    hull_z_max = max(p[2] for p in h_proj)
    s_span = max(1e-4, s_max - s_min)
    aspect_ratio = s_span / max(1e-4, 2.0 * t_abs_max)
    slice_ds = max(0.55, s_span / 16.0)

    # Precompute local Z bounds per longitudinal bin for fast O(1) gunwale/keel checks
    n_bins = 48
    bin_z_min = [hull_z_max] * n_bins
    bin_z_max = [hull_z_min] * n_bins
    bin_has = [False] * n_bins
    for s, _t, z in h_proj:
        bi = min(n_bins - 1, max(0, int(((s - s_min) / s_span) * n_bins)))
        if z < bin_z_min[bi]:
            bin_z_min[bi] = z
        if z > bin_z_max[bi]:
            bin_z_max[bi] = z
        bin_has[bi] = True

    def _local_z_span(s_val: float) -> tuple[float, float]:
        bi = min(n_bins - 1, max(0, int(((s_val - s_min) / s_span) * n_bins)))
        z0, z1 = hull_z_max, hull_z_min
        found = False
        for off in (-1, 0, 1):
            k = bi + off
            if 0 <= k < n_bins and bin_has[k]:
                z0 = min(z0, bin_z_min[k])
                z1 = max(z1, bin_z_max[k])
                found = True
        if found:
            return (z0, z1)
        near = [p[2] for p in h_proj if abs(p[0] - s_val) <= slice_ds]
        if near:
            return (min(near), max(near))
        return (hull_z_min, hull_z_max)

    far_t = t_abs_max + 2.0
    ray_len = 2.0 * far_t
    dir_pos_t = Vector((ax_t[0], ax_t[1], 0.0))
    dir_neg_t = Vector((-ax_t[0], -ax_t[1], 0.0))

    def _lateral_envelope_at(s_val: float, z_val: float) -> tuple[float | None, float | None]:
        sx = cx + s_val * ax_l[0]
        sy = cy + s_val * ax_l[1]
        for z_try in (z_val, z_val + 0.025, z_val - 0.025):
            o_pos = Vector((sx + far_t * ax_t[0], sy + far_t * ax_t[1], z_try))
            o_neg = Vector((sx - far_t * ax_t[0], sy - far_t * ax_t[1], z_try))
            loc_p, _np, _ip, _dp = h_bvh.ray_cast(o_pos, dir_neg_t, ray_len)
            loc_n, _nn, _in, _dn = h_bvh.ray_cast(o_neg, dir_pos_t, ray_len)
            if loc_p is not None and loc_n is not None:
                tp = (float(loc_p.x) - cx) * ax_t[0] + (float(loc_p.y) - cy) * ax_t[1]
                tn = (float(loc_n.x) - cx) * ax_t[0] + (float(loc_n.y) - cy) * ax_t[1]
                if tn > tp:
                    tn, tp = tp, tn
                return (tn, tp)
        return (None, None)

    if hasattr(interior_objs, "type"):
        obj_list = [interior_objs]
    else:
        obj_list = list(interior_objs or [])

    tol = float(tolerance)
    checked_objects = 0
    checked_vertices = 0
    total_violation_verts = 0
    global_max_overshoot = 0.0
    violations: list[dict[str, Any]] = []

    for iobj in obj_list:
        if iobj is None or iobj is hull_obj or getattr(iobj, "type", None) != "MESH":
            continue
        ientry = cache.get(iobj)
        if ientry is None:
            continue
        iverts = ientry["verts"]
        checked_objects += 1
        checked_vertices += len(iverts)

        obj_viol_count = 0
        obj_max_over = 0.0
        obj_worst_pt: list[float] | None = None
        obj_worst_reason = ""

        for v in iverts:
            vx, vy, vz = float(v.x), float(v.y), float(v.z)
            dx, dy = vx - cx, vy - cy
            overshoot = 0.0
            reason = ""

            if aspect_ratio >= 1.35:
                s_p = dx * ax_l[0] + dy * ax_l[1]
                t_p = dx * ax_t[0] + dy * ax_t[1]
                if s_p < s_min - tol:
                    overshoot = s_min - s_p
                    reason = "longitudinal_overshoot"
                elif s_p > s_max + tol:
                    overshoot = s_p - s_max
                    reason = "longitudinal_overshoot"
                else:
                    lz0, lz1 = _local_z_span(s_p)
                    if vz < lz0 - tol:
                        overshoot = lz0 - vz
                        reason = "below_keel"
                    elif vz <= lz1 + tol:
                        tn, tp = _lateral_envelope_at(s_p, vz)
                        if tn is not None and tp is not None:
                            if t_p > tp + tol:
                                overshoot = t_p - tp
                                reason = "lateral_poke_through"
                            elif t_p < tn - tol:
                                overshoot = tn - t_p
                                reason = "lateral_poke_through"
                        elif vz <= lz1 - 0.05:
                            # Fallback near sharp tapered bow/stern tips
                            near_t = [abs(p[1]) for p in h_proj if abs(p[0] - s_p) <= slice_ds and abs(p[2] - vz) <= 0.35]
                            lim_t = max(near_t) if near_t else 0.0
                            if abs(t_p) > lim_t + tol:
                                overshoot = abs(t_p) - lim_t
                                reason = "lateral_poke_through"
            else:
                r_p = math.hypot(dx, dy)
                if r_p > 1e-4 and (hull_z_min - tol <= vz <= hull_z_max + tol):
                    ux, uy = dx / r_p, dy / r_p
                    far_r = r_max + 2.0
                    o_rad = Vector((cx + far_r * ux, cy + far_r * uy, vz))
                    loc_r, _nr, _ir, _dr = h_bvh.ray_cast(o_rad, Vector((-ux, -uy, 0.0)), far_r * 2.0)
                    if loc_r is not None:
                        r_out = math.hypot(float(loc_r.x) - cx, float(loc_r.y) - cy)
                        if r_p > r_out + tol:
                            overshoot = r_p - r_out
                            reason = "radial_poke_through"

            if overshoot > 0.0:
                obj_viol_count += 1
                if overshoot > obj_max_over:
                    obj_max_over = overshoot
                    obj_worst_pt = [round(vx, 4), round(vy, 4), round(vz, 4)]
                    obj_worst_reason = reason

        if obj_viol_count > 0:
            total_violation_verts += obj_viol_count
            global_max_overshoot = max(global_max_overshoot, obj_max_over)
            violations.append(
                {
                    "object": iobj.name,
                    "violation_verts": obj_viol_count,
                    "total_verts": len(iverts),
                    "max_overshoot": round(float(obj_max_over), 4),
                    "worst_vertex_world": obj_worst_pt,
                    "reason": obj_worst_reason,
                }
            )

    return {
        "passed": len(violations) == 0,
        "hull": hull_obj.name,
        "checked_objects": checked_objects,
        "checked_vertices": checked_vertices,
        "violation_count": len(violations),
        "violation_vertices": total_violation_verts,
        "max_overshoot": round(float(global_max_overshoot), 4),
        "tolerance": tol,
        "violations": violations,
    }


def audit_hero_mesh_craft(obj, *, min_smooth_verts: int = 40) -> dict[str, Any]:
    """Report mesh craftsmanship telemetry (`verts`, `tris`, `has_smooth_shading`, `boxy_primitive_warning`)
    for a Blender hero mesh so procedural assets never regress to crude 8-vert primitive cubes.
    """
    import bpy

    if obj is None or getattr(obj, "type", None) != "MESH" or obj.data is None:
        raise ValueError("audit_hero_mesh_craft requires a valid Blender MESH object")

    use_eval = bool(getattr(obj, "modifiers", None))
    eval_obj = None
    if use_eval:
        dg = bpy.context.evaluated_depsgraph_get()
        eval_obj = obj.evaluated_get(dg)
        me = eval_obj.to_mesh()
    else:
        me = obj.data

    try:
        verts = len(me.vertices)
        polys = len(me.polygons)
        tris = 0
        smooth_polys = 0
        axis_aligned = 0
        for p in me.polygons:
            tris += max(1, len(p.vertices) - 2)
            if getattr(p, "use_smooth", False):
                smooth_polys += 1
            n = p.normal
            if max(abs(float(n.x)), abs(float(n.y)), abs(float(n.z))) > 0.995:
                axis_aligned += 1
        axis_ratio = axis_aligned / max(1, polys)
    finally:
        if eval_obj is not None:
            eval_obj.to_mesh_clear()

    return evaluate_mesh_craft_telemetry(
        obj.name,
        verts=verts,
        polys=polys,
        tris=tris,
        smooth_polys=smooth_polys,
        axis_aligned_ratio=axis_ratio,
        min_smooth_verts=min_smooth_verts,
    )


def _mesh_island_aabbs(verts: list, polys: list[tuple[int, ...]]) -> list[AABB]:
    """Split a mesh's triangles into connected vertex components and return each island's world AABB.

    Prevents false positives when a single foundation object joins multiple separate bridge piers
    spanning an open canyon.
    """
    n_v = len(verts)
    if n_v == 0:
        return []
    parent = list(range(n_v))

    def _find(i: int) -> int:
        while parent[i] != i:
            parent[i] = parent[parent[i]]
            i = parent[i]
        return i

    for poly in polys:
        if len(poly) < 2:
            continue
        r0 = _find(poly[0])
        for vi in poly[1:]:
            rv = _find(vi)
            if rv != r0:
                parent[rv] = r0

    groups: dict[int, list[int]] = {}
    for i in range(n_v):
        groups.setdefault(_find(i), []).append(i)

    aabbs: list[AABB] = []
    for idxs in groups.values():
        xs = [float(verts[i].x) for i in idxs]
        ys = [float(verts[i].y) for i in idxs]
        zs = [float(verts[i].z) for i in idxs]
        aabbs.append(((min(xs), min(ys), min(zs)), (max(xs), max(ys), max(zs))))
    return aabbs


def audit_terrain_grounding(
    foundation_objs: list,
    terrain_objs: list,
    *,
    max_corner_gap: float = 0.08,
    max_search_up: float = 6.0,
    max_search_down: float = 18.0,
    bvh_cache: BVHCache | None = None,
) -> dict[str, Any]:
    """Verify every structural foundation/pier/stair mesh is solidly anchored into sculpted terrain.

    Casts downward BVH rays from the 4 bottom corners + center of each foundation island onto
    `terrain_objs`. Embedded bases (`z_bottom <= terrain_z`) and flush bases (`gap <= max_corner_gap`)
    pass cleanly; any corner floating above sloped terrain (`z_bottom - terrain_z > max_corner_gap`)
    or hanging over void emits `defect: "floating_foundation"`, `severity: "error"`.
    """
    cache = bvh_cache if bvh_cache is not None else BVHCache()
    _ensure_view_layer_updated()

    terrain_entries: list[dict[str, Any]] = []
    seen_t: set[int] = set()
    for tobj in terrain_objs or ():
        if tobj is None or id(tobj) in seen_t:
            continue
        seen_t.add(id(tobj))
        te = cache.get(tobj)
        if te is not None:
            terrain_entries.append(te)

    def _terrain_height_at(px: float, py: float, z_ref: float) -> tuple[float | None, str | None]:
        best_z: float | None = None
        best_name: str | None = None
        z_top = z_ref + float(max_search_up)
        z_bot = z_ref - float(max_search_down)
        for te in terrain_entries:
            taabb = te["aabb"]
            if px < taabb[0][0] - 0.05 or px > taabb[1][0] + 0.05 or py < taabb[0][1] - 0.05 or py > taabb[1][1] + 0.05:
                continue
            raw = _raycast_vertical_hits(te["bvh"], px, py, z_top, z_bot)
            for hz, nz in raw:
                if nz > 0.25 and (best_z is None or hz > best_z):
                    best_z = hz
                    best_name = te["name"]
        return (best_z, best_name)

    tol = float(max_corner_gap)
    issues: list[dict[str, Any]] = []
    foundation_summaries: list[dict[str, Any]] = []
    checked = 0

    for fobj in foundation_objs or ():
        if fobj is None or getattr(fobj, "type", None) != "MESH":
            continue
        fentry = cache.get(fobj)
        if fentry is None:
            continue
        checked += 1

        islands = _mesh_island_aabbs(fentry["verts"], fentry["polys"]) or [fentry["aabb"]]
        floating_corners: list[dict[str, Any]] = []
        worst_gap: float | None = None
        worst_terrain: str | None = None

        for iaabb in islands:
            (x0, y0, z0), (x1, y1, _z1) = iaabb
            cx, cy = 0.5 * (x0 + x1), 0.5 * (y0 + y1)
            ex = min(0.02, 0.05 * max(0.0, x1 - x0))
            ey = min(0.02, 0.05 * max(0.0, y1 - y0))
            sample_pts = [
                ("corner_sw", x0 + ex, y0 + ey),
                ("corner_se", x1 - ex, y0 + ey),
                ("corner_ne", x1 - ex, y1 - ey),
                ("corner_nw", x0 + ex, y1 - ey),
                ("center", cx, cy),
            ]
            for label, px, py in sample_pts:
                tz, tname = _terrain_height_at(px, py, z0)
                if tz is None:
                    floating_corners.append(
                        {"corner": label, "xy": [round(px, 3), round(py, 3)], "z_bottom": round(z0, 4), "terrain_z": None, "gap": None}
                    )
                else:
                    gap = z0 - tz
                    if gap > tol:
                        floating_corners.append(
                            {
                                "corner": label,
                                "xy": [round(px, 3), round(py, 3)],
                                "z_bottom": round(z0, 4),
                                "terrain_z": round(tz, 4),
                                "gap": round(float(gap), 4),
                            }
                        )
                        if worst_gap is None or gap > worst_gap:
                            worst_gap = float(gap)
                            worst_terrain = tname

        passed_f = len(floating_corners) == 0
        foundation_summaries.append(
            {
                "object": fobj.name,
                "islands": len(islands),
                "passed": passed_f,
                "floating_corner_count": len(floating_corners),
                "max_gap": round(float(worst_gap), 4) if worst_gap is not None else None,
            }
        )
        if not passed_f:
            gap_txt = f"{worst_gap:.3f} studs" if worst_gap is not None else "no terrain underneath"
            issues.append(
                {
                    "prop": fobj.name,
                    "other": worst_terrain,
                    "defect": "floating_foundation",
                    "severity": "error",
                    "delta_studs": round(float(worst_gap), 4) if worst_gap is not None else None,
                    "overlap_volume": None,
                    "prop_aabb": aabb_to_list(fentry["aabb"]),
                    "floating_corners": floating_corners,
                    "message": (
                        f"Foundation '{fobj.name}' has {len(floating_corners)} floating corner(s) "
                        f"above terrain ({gap_txt}; max_corner_gap={tol:.3f})."
                    ),
                }
            )

    return {
        "passed": len(issues) == 0,
        "error_count": len(issues),
        "checked_foundations": checked,
        "max_corner_gap": tol,
        "foundations": foundation_summaries,
        "issues": issues,
    }


def _is_camera_occluder(obj) -> bool:
    """Return True if `obj` is an opaque physical mesh that can block or clip a camera lens."""
    if obj is None or getattr(obj, "type", None) != "MESH" or getattr(obj, "data", None) is None:
        return False
    if getattr(obj, "hide_render", False):
        return False
    if hasattr(obj, "get") and (
        obj.get("v4_decal", False)
        or obj.get("v4_light_shaft", False)
        or obj.get("v4_water", False)
        or obj.get("v4_sky_backdrop", False)
    ):
        return False
    nm = str(obj.name).lower()
    non_occluder_tokens = (
        "atmosphere",
        "proto_",
        "lightshaft",
        "decal",
        "waterfall",
        "poolwater",
        "reflectingpool",
        "canalwater",
        "fountainwater",
        "ocean",
        "skybackdrop",
        "gasgiant",
        "planetring",
        "starfield",
        "_glass",
        "stained_glass",
        "_bulbs",
        "_wire",
    )
    if any(tok in nm for tok in non_occluder_tokens):
        return False
    mats = getattr(obj.data, "materials", None)
    if mats:
        valid_mats = [m for m in mats if m is not None]
        if valid_mats and all(
            any(tok in m.name.lower() for tok in ("glass", "water", "ocean", "atmosphere", "decal", "light_shaft"))
            for m in valid_mats
        ):
            return False
    return True


def audit_camera_framing(
    cameras_spec: list[dict[str, Any]],
    scene_objs: list,
    *,
    bvh_cache: BVHCache | None = None,
    near_clearance: float = 0.45,
    aspect_ratio: float = 16.0 / 9.0,
) -> dict[str, Any]:
    """Pre-render camera sightline & framing validator (runs in seconds before Cycles rendering).

    For each camera spec `{"name", "at", "target", "fov", "must_see": [obj_name_or_prefix, ...]}`:
      1. `camera_inside_geometry`: checks short-radius rays (`<= near_clearance`) around `at` against
         opaque structural meshes (excluding glass, decals, light shafts, water, sky backdrop).
      2. `hero_cropped`: projects each `must_see` landmark's world AABB into camera NDC `[0..1, 0..1]`
         and flags landmarks completely outside frame or >50% clipped off frame edges.
      3. `camera_obstructed`: casts a 5-point BVH sightline bundle from `at` to each `must_see`
         landmark and flags when unrelated opaque geometry blocks all sightlines.
    """
    from mathutils import Vector

    cache = bvh_cache if bvh_cache is not None else BVHCache()
    _ensure_view_layer_updated()

    all_meshes = [o for o in (scene_objs or ()) if o is not None and getattr(o, "type", None) == "MESH"]
    occluders: list[dict[str, Any]] = []
    seen_occ: set[int] = set()
    for o in all_meshes:
        if id(o) in seen_occ or not _is_camera_occluder(o):
            continue
        seen_occ.add(id(o))
        entry = cache.get(o)
        if entry is not None:
            occluders.append(entry)

    # 14 unit probe directions around camera origin for near_clearance check
    inv_s3 = 1.0 / math.sqrt(3.0)
    probe_dirs = [
        Vector((1.0, 0.0, 0.0)),
        Vector((-1.0, 0.0, 0.0)),
        Vector((0.0, 1.0, 0.0)),
        Vector((0.0, -1.0, 0.0)),
        Vector((0.0, 0.0, 1.0)),
        Vector((0.0, 0.0, -1.0)),
        Vector((inv_s3, inv_s3, inv_s3)),
        Vector((-inv_s3, inv_s3, inv_s3)),
        Vector((inv_s3, -inv_s3, inv_s3)),
        Vector((-inv_s3, -inv_s3, inv_s3)),
        Vector((inv_s3, inv_s3, -inv_s3)),
        Vector((-inv_s3, inv_s3, -inv_s3)),
        Vector((inv_s3, -inv_s3, -inv_s3)),
        Vector((-inv_s3, -inv_s3, -inv_s3)),
    ]

    def _ray_hits_opaque_before(
        origin: Vector,
        direction: Vector,
        max_dist: float,
        ignore_ids: set[int],
        ignore_parents: set[int],
    ) -> tuple[str | None, float | None]:
        best_dist: float | None = None
        best_name: str | None = None
        end = origin + direction * max_dist
        ray_aabb: AABB = (
            (min(origin.x, end.x), min(origin.y, end.y), min(origin.z, end.z)),
            (max(origin.x, end.x), max(origin.y, end.y), max(origin.z, end.z)),
        )
        for entry in occluders:
            obj = entry["obj"]
            if id(obj) in ignore_ids:
                continue
            par = getattr(obj, "parent", None)
            if par is not None and id(par) in ignore_parents:
                continue
            if not aabb_intersects_3d(ray_aabb, entry["aabb"], pad=0.05):
                continue
            loc, _n, _idx, dist = entry["bvh"].ray_cast(origin, direction, max_dist)
            if loc is not None and dist is not None:
                d = float(dist)
                if best_dist is None or d < best_dist:
                    best_dist = d
                    best_name = entry["name"]
        return (best_name, best_dist)

    def _match_landmark(pattern: str) -> list:
        pat_l = str(pattern).strip().lower()
        if not pat_l:
            return []
        exact = [o for o in all_meshes if o.name.lower() == pat_l]
        if exact:
            return exact
        return [o for o in all_meshes if o.name.lower().startswith(pat_l)]

    issues: list[dict[str, Any]] = []
    cam_summaries: list[dict[str, Any]] = []
    clearance = float(near_clearance)

    for idx_c, cam in enumerate(cameras_spec or []):
        if not isinstance(cam, dict) or not cam.get("at") or not cam.get("target"):
            continue
        cam_name = str(cam.get("name") or f"Camera_{idx_c}")
        at_t = (float(cam["at"][0]), float(cam["at"][1]), float(cam["at"][2]))
        tgt_t = (float(cam["target"][0]), float(cam["target"][1]), float(cam["target"][2]))
        at_v = Vector(at_t)
        fov = float(cam.get("fov", 48.0))
        cam_aspect = float(cam.get("aspect", aspect_ratio))
        if cam.get("resolution") and len(cam["resolution"]) >= 2 and float(cam["resolution"][1]) > 0:
            cam_aspect = float(cam["resolution"][0]) / float(cam["resolution"][1])

        cam_issues_start = len(issues)

        # 1) camera_inside_geometry check: (a) strictly inside any closed opaque solid, or (b) within near_clearance
        cam_box: AABB = (
            (at_t[0] - clearance, at_t[1] - clearance, at_t[2] - clearance),
            (at_t[0] + clearance, at_t[1] + clearance, at_t[2] + clearance),
        )
        nearest_hit_dist: float | None = None
        nearest_hit_name: str | None = None
        for entry in occluders:
            eaabb = entry["aabb"]
            if not aabb_intersects_3d(cam_box, eaabb, pad=0.02):
                continue
            bvh = entry["bvh"]
            # (a) Strictly inside closed solid (e.g. buried inside a thick wall, pillar, or cliff)
            if (
                eaabb[0][0] <= at_t[0] <= eaabb[1][0]
                and eaabb[0][1] <= at_t[1] <= eaabb[1][1]
                and eaabb[0][2] <= at_t[2] <= eaabb[1][2]
            ):
                span_max = max(
                    eaabb[1][0] - eaabb[0][0],
                    eaabb[1][1] - eaabb[0][1],
                    eaabb[1][2] - eaabb[0][2],
                    1.0,
                ) + 1.0
                for axis_vec, comp_idx in (
                    (Vector((1.0, 0.0, 0.0)), 0),
                    (Vector((0.0, 1.0, 0.0)), 1),
                    (Vector((0.0, 0.0, 1.0)), 2),
                ):
                    lp, np_, _ip, _dp = bvh.ray_cast(at_v, axis_vec, span_max)
                    ln, nn_, _in, _dn = bvh.ray_cast(at_v, -axis_vec, span_max)
                    if (
                        lp is not None
                        and ln is not None
                        and float(np_[comp_idx]) > 0.25
                        and float(nn_[comp_idx]) < -0.25
                    ):
                        nearest_hit_dist = 0.0
                        nearest_hit_name = entry["name"]
                        break
                if nearest_hit_dist == 0.0:
                    break
            # (b) Short-radius clearance rays around lens origin
            for pdir in probe_dirs:
                loc, _n, _i, dist = bvh.ray_cast(at_v, pdir, clearance)
                if loc is not None and dist is not None:
                    d = float(dist)
                    if nearest_hit_dist is None or d < nearest_hit_dist:
                        nearest_hit_dist = d
                        nearest_hit_name = entry["name"]

        if nearest_hit_dist is not None:
            issues.append(
                {
                    "prop": cam_name,
                    "other": nearest_hit_name,
                    "defect": "camera_inside_geometry",
                    "severity": "error",
                    "delta_studs": round(float(nearest_hit_dist), 4),
                    "overlap_volume": None,
                    "prop_aabb": None,
                    "camera": cam_name,
                    "message": (
                        f"Camera '{cam_name}' is inside or too close ({nearest_hit_dist:.3f} < {clearance:.3f} studs) "
                        f"to opaque geometry '{nearest_hit_name}'."
                    ),
                }
            )

        # 2) must_see landmark framing (hero_cropped) & sightline (camera_obstructed) checks
        must_see_results: list[dict[str, Any]] = []
        for pat in cam.get("must_see") or []:
            pat_s = str(pat)
            matched = _match_landmark(pat_s)
            if not matched:
                issues.append(
                    {
                        "prop": cam_name,
                        "other": pat_s,
                        "defect": "hero_cropped",
                        "severity": "error",
                        "delta_studs": None,
                        "overlap_volume": None,
                        "prop_aabb": None,
                        "camera": cam_name,
                        "landmark": pat_s,
                        "message": f"Camera '{cam_name}' must_see landmark '{pat_s}' was not found in scene objects.",
                    }
                )
                must_see_results.append({"landmark": pat_s, "found": False, "cropped": True, "obstructed": False})
                continue

            # Combined world AABB across all matched landmark meshes
            entries = [e for e in (cache.get(m) for m in matched) if e is not None]
            if not entries:
                continue
            lo = (
                min(e["aabb"][0][0] for e in entries),
                min(e["aabb"][0][1] for e in entries),
                min(e["aabb"][0][2] for e in entries),
            )
            hi = (
                max(e["aabb"][1][0] for e in entries),
                max(e["aabb"][1][1] for e in entries),
                max(e["aabb"][1][2] for e in entries),
            )
            lm_aabb: AABB = (lo, hi)
            lm_center = aabb_center(lm_aabb)

            corners = [
                (x, y, z)
                for x in (lo[0], hi[0])
                for y in (lo[1], hi[1])
                for z in (lo[2], hi[2])
            ] + [lm_center]
            projected = [
                project_point_to_camera_ndc(pt, at_t, tgt_t, fov_deg=fov, aspect=cam_aspect)
                for pt in corners
            ]
            in_front = [p for p in projected if p is not None and p[2] > 0.1]

            cropped = False
            vis_frac = 0.0
            if not in_front:
                cropped = True
            else:
                u0 = min(p[0] for p in in_front)
                u1 = max(p[0] for p in in_front)
                v0 = min(p[1] for p in in_front)
                v1 = max(p[1] for p in in_front)
                vis_w = max(0.0, min(1.0, u1) - max(0.0, u0))
                vis_h = max(0.0, min(1.0, v1) - max(0.0, v0))
                screen_fill = vis_w * vis_h
                box_area = max(1e-6, (u1 - u0) * (v1 - v0))
                vis_frac = screen_fill / box_area
                # Flag if completely outside frame OR >50% clipped off frame (unless landmark fills the viewport)
                if screen_fill <= 1e-6 or (vis_frac < 0.50 and screen_fill < 0.35):
                    cropped = True

            if cropped:
                issues.append(
                    {
                        "prop": cam_name,
                        "other": pat_s,
                        "defect": "hero_cropped",
                        "severity": "error",
                        "delta_studs": round(float(1.0 - vis_frac), 4),
                        "overlap_volume": None,
                        "prop_aabb": aabb_to_list(lm_aabb),
                        "camera": cam_name,
                        "landmark": pat_s,
                        "visible_fraction": round(float(vis_frac), 4),
                        "message": (
                            f"Camera '{cam_name}' crops must_see landmark '{pat_s}' "
                            f"(visible_fraction={vis_frac:.2f} < 0.50)."
                        ),
                    }
                )

            # Sightline occlusion check: 5 sample targets inside landmark AABB
            sx, sy, sz = aabb_size(lm_aabb)
            cx, cy, cz = lm_center
            sample_targets = [
                Vector((cx, cy, cz)),
                Vector((cx, cy, cz + 0.28 * sz)),
                Vector((cx, cy, cz - 0.20 * sz)),
                Vector((cx + 0.25 * sx, cy + 0.25 * sy, cz)),
                Vector((cx - 0.25 * sx, cy - 0.25 * sy, cz)),
            ]
            ignore_ids = {id(m) for m in matched}
            ignore_parents = {id(m.parent) for m in matched if getattr(m, "parent", None) is not None}

            clear_rays = 0
            blockers: dict[str, float] = {}
            for st in sample_targets:
                vec = st - at_v
                dist_st = float(vec.length)
                if dist_st < 1e-4:
                    clear_rays += 1
                    continue
                rdir = vec / dist_st
                # Find nearest hit on landmark itself so we only flag blockers strictly IN FRONT of landmark
                lm_dist = dist_st
                for e in entries:
                    loc_lm, _nl, _il, d_lm = e["bvh"].ray_cast(at_v, rdir, dist_st + 2.0)
                    if loc_lm is not None and d_lm is not None and float(d_lm) < lm_dist:
                        lm_dist = float(d_lm)
                check_dist = max(0.05, lm_dist - 0.12)
                b_name, b_dist = _ray_hits_opaque_before(at_v, rdir, check_dist, ignore_ids, ignore_parents)
                if b_name is None:
                    clear_rays += 1
                else:
                    if b_name not in blockers or (b_dist is not None and b_dist < blockers[b_name]):
                        blockers[b_name] = float(b_dist or 0.0)

            obstructed = clear_rays == 0 and bool(blockers)
            if obstructed:
                blocker_name, blocker_dist = min(blockers.items(), key=lambda kv: kv[1])
                issues.append(
                    {
                        "prop": cam_name,
                        "other": blocker_name,
                        "defect": "camera_obstructed",
                        "severity": "error",
                        "delta_studs": round(float(blocker_dist), 4),
                        "overlap_volume": None,
                        "prop_aabb": aabb_to_list(lm_aabb),
                        "camera": cam_name,
                        "landmark": pat_s,
                        "message": (
                            f"Camera '{cam_name}' sightline to '{pat_s}' is obstructed by "
                            f"'{blocker_name}' at distance {blocker_dist:.2f} studs."
                        ),
                    }
                )

            must_see_results.append(
                {
                    "landmark": pat_s,
                    "found": True,
                    "visible_fraction": round(float(vis_frac), 4),
                    "cropped": cropped,
                    "clear_rays": clear_rays,
                    "obstructed": obstructed,
                }
            )

        cam_summaries.append(
            {
                "name": cam_name,
                "passed": len(issues) == cam_issues_start,
                "must_see": must_see_results,
            }
        )

    err_count = sum(1 for i in issues if i.get("severity", "error") == "error")
    warn_count = sum(1 for i in issues if i.get("severity") == "warning")
    return {
        "passed": err_count == 0,
        "error_count": err_count,
        "warning_count": warn_count,
        "checked_cameras": len(cam_summaries),
        "cameras": cam_summaries,
        "issues": issues,
    }
