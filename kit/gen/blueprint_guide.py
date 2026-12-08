"""blueprint_guide.py — 60/30/10 Visual Rest Hierarchy & Silhouette Blueprint Grammar.

Pure-Python + Blender-compatible proportion and visual-rest validator inspired by
industrial design and AAA hard-surface craft standards (e.g. Leica optical cameras,
Ops-Core FAST ballistic helmets, aerospace multirotor UAVs, machined brass gauges,
and heroic anatomical busts).

Provides:
  - ``BLUEPRINT_RULES``: 60/30/10 quiet-vs-detail ratio bands and real-world metric
    silhouette proportion envelopes for ``camera``, ``helmet``, ``uav``,
    ``industrial_prop``, and ``bust``.
  - ``validate_asset_proportions(objs_or_bboxes, archetype, unit_scale='meters') -> dict``:
    checks real-world bounding dimensions (mm) and primary silhouette aspect ratios
    against the chosen archetype blueprint envelope.
  - ``measure_detail_rest_ratio(objs) -> dict``:
    measures primary quiet mass vs secondary functional structure vs tertiary hardware
    surface-area shares so assets maintain clean 60/30/10 visual rest without
    over-greebled clutter or sterile primitive emptiness.

Zero external dependencies beyond NumPy (and optional Blender ``bpy``/``bmesh`` when
evaluating live Blender objects). 100% Tier 0-1 CPU compatible.
"""

from __future__ import annotations

import math
import os
import sys
from typing import Any

import numpy as np

_HERE = os.path.dirname(os.path.abspath(__file__))
_BLENDER_DIR = os.path.abspath(os.path.join(_HERE, "..", "blender"))
if _BLENDER_DIR not in sys.path and os.path.isdir(_BLENDER_DIR):
    sys.path.insert(0, _BLENDER_DIR)

try:
    import unit_scale as _unit_scale  # noqa: E402
except ImportError:  # pragma: no cover
    _unit_scale = None


_FALLBACK_UNIT_MM = {
    "m": 1000.0,
    "meter": 1000.0,
    "meters": 1000.0,
    "cm": 10.0,
    "mm": 1.0,
    "stud": 280.0,
    "studs": 280.0,
}


def _resolve_mm_per_unit(unit_scale: str | float | int = "meters") -> float:
    if _unit_scale is not None:
        return float(_unit_scale.resolve_mm_per_unit(unit_scale=unit_scale, default="meters"))
    if isinstance(unit_scale, (int, float)) and not isinstance(unit_scale, bool):
        val = float(unit_scale)
        if val <= 0.0:
            raise ValueError(f"unit_scale must be > 0, got {unit_scale!r}")
        return val
    key = str(unit_scale).strip().lower()
    if key not in _FALLBACK_UNIT_MM:
        raise ValueError(f"Unknown unit_scale {unit_scale!r}")
    return _FALLBACK_UNIT_MM[key]


# ---------------------------------------------------------------------------
# 60/30/10 Blueprint Grammar & Real-World Archetype Proportion Envelopes
# ---------------------------------------------------------------------------

BLUEPRINT_RULES: dict[str, Any] = {
    "visual_rest_hierarchy": {
        "target_ratio": (0.60, 0.30, 0.10),
        "primary_quiet_range": (0.46, 0.76),
        "secondary_structure_range": (0.16, 0.42),
        "tertiary_hardware_range": (0.03, 0.22),
        "min_quiet_rest_share": 0.42,
        "max_greeble_clutter_share": 0.24,
        "notes": (
            "60% quiet primary structural mass for eye rest, 30% functional secondary "
            "sub-assemblies (bezels, barrels, rails, collars, visors, gimbals), 10% "
            "high-frequency tertiary mechanical hardware (knurls, dials, screws, lugs)."
        ),
    },
    "archetypes": {
        "camera": {
            "label": "35mm Optical Rangefinder / SLR Camera",
            "width_mm": (105.0, 170.0),
            "depth_mm": (48.0, 145.0),
            "height_mm": (62.0, 125.0),
            "width_to_height": (1.15, 2.20),
            "depth_to_width": (0.35, 1.05),
            "primary_mass": "body chassis & grip wrap",
            "secondary_structure": "optical lens barrel, brightline viewfinder deck, hot-shoe",
            "tertiary_hardware": "knurled focus/aperture rings, shutter dial, advance lever, rewind knob, lugs",
        },
        "helmet": {
            "label": "Tactical High-Cut Ballistic Helmet (Ops-Core / FAST)",
            "width_mm": (205.0, 320.0),
            "depth_mm": (235.0, 355.0),
            "height_mm": (170.0, 295.0),
            "width_to_height": (0.82, 1.60),
            "depth_to_width": (0.88, 1.50),
            "primary_mass": "seamless anatomically contoured ballistic dome shell",
            "secondary_structure": "curved visor, mandible guard, comms earcups, ARC rails, battery pack",
            "tertiary_hardware": "brow-hugging NVG shroud, counterbored screws, suspension wires, boom mic, rim gasket",
        },
        "uav": {
            "label": "Aerospace Multirotor Tactical / Cinema UAV",
            "width_mm": (240.0, 820.0),
            "depth_mm": (240.0, 820.0),
            "height_mm": (75.0, 280.0),
            "width_to_height": (1.50, 6.20),
            "depth_to_width": (0.68, 1.42),
            "primary_mass": "lofted airfoil monocoque fuselage & carbon-fiber arms",
            "secondary_structure": "3-axis CNC gimbal payload, open-bell motors, airfoil propellers, landing skids",
            "tertiary_hardware": "folding hinge knuckles, detent pins, rubber dampers, copper stators, spinners, nav LEDs",
        },
        "industrial_prop": {
            "label": "Precision Machined Industrial Instrument / Prop",
            "width_mm": (40.0, 650.0),
            "depth_mm": (22.0, 550.0),
            "height_mm": (40.0, 700.0),
            "width_to_height": (0.35, 2.50),
            "depth_to_width": (0.18, 1.80),
            "primary_mass": "machined main body / pressure housing / drum",
            "secondary_structure": "mounting collars, flanges, bezels, pipe stems, glass lenses",
            "tertiary_hardware": "socket bolts, knurled rings, gaskets, valve knobs, rivets",
        },
        "bust": {
            "label": "Heroic Anatomical Portrait Bust",
            "width_mm": (150.0, 500.0),
            "depth_mm": (120.0, 360.0),
            "height_mm": (190.0, 540.0),
            "width_to_height": (0.58, 1.25),
            "depth_to_width": (0.52, 1.08),
            "primary_mass": "cranial vault, facial planes, neck & broad shoulder mass",
            "secondary_structure": "brow ridge, jawline, collar drapery, integrated plinth",
            "tertiary_hardware": "eyelids, crest trim, clasps & micro-relief accents",
        },
    },
}

_PRIMARY_HINTS = (
    "shell",
    "body",
    "fuselage",
    "chassis",
    "housing",
    "dome",
    "torso",
    "bust",
    "scalebarrel",
    "scale_barrel",
    "carbonarm",
    "carbon_arm",
    "arm_",
    "plinth",
)

_TERTIARY_HINTS = (
    "bolt",
    "screw",
    "pin",
    "lug",
    "button",
    "knob",
    "lever",
    "crank",
    "knurl",
    "dial",
    "led",
    "strobe",
    "spinner",
    "nut",
    "damper",
    "gasket",
    "seal",
    "mic",
    "wire",
    "arm_wire",
    "commsarms",
    "hinge",
    "contact",
    "iris",
    "stator",
    "pad",
    "foot",
    "tip",
    "collar",
    "aperture",
    "bezel",
)


# ---------------------------------------------------------------------------
# Bounding-Box Extraction & Proportion Validation
# ---------------------------------------------------------------------------


def _is_blender_obj(item: Any) -> bool:
    return hasattr(item, "type") and hasattr(item, "bound_box") and hasattr(item, "matrix_world")


def _extract_world_bbox(item: Any) -> tuple[np.ndarray, np.ndarray] | None:
    """Extract (min_xyz, max_xyz) from a Blender object, bbox tuple, or dict descriptor."""
    if item is None:
        return None
    if _is_blender_obj(item):
        if getattr(item, "type", None) != "MESH" or getattr(item, "data", None) is None:
            return None
        if len(item.data.vertices) == 0:
            return None
        mw = item.matrix_world
        corners = np.array([tuple(mw @ _vec3(c)) for c in item.bound_box], dtype=np.float64)
        return corners.min(axis=0), corners.max(axis=0)
    if isinstance(item, dict):
        if "width_mm" in item and "depth_mm" in item and "height_mm" in item:
            w = float(item["width_mm"])
            d = float(item["depth_mm"])
            h = float(item["height_mm"])
            return np.array([-0.5 * w, -0.5 * d, 0.0], dtype=np.float64), np.array(
                [0.5 * w, 0.5 * d, h], dtype=np.float64
            )
        lo = item.get("min", item.get("bbox_min"))
        hi = item.get("max", item.get("bbox_max"))
        if lo is not None and hi is not None:
            return np.asarray(lo, dtype=np.float64).reshape(3), np.asarray(hi, dtype=np.float64).reshape(3)
        if "bbox" in item and item["bbox"] is not None:
            return _extract_world_bbox(item["bbox"])
        return None
    if isinstance(item, (tuple, list)):
        if len(item) == 2 and not _is_blender_obj(item[0]):
            try:
                lo = np.asarray(item[0], dtype=np.float64).reshape(3)
                hi = np.asarray(item[1], dtype=np.float64).reshape(3)
                return np.minimum(lo, hi), np.maximum(lo, hi)
            except (ValueError, TypeError):
                return None
    return None


def _vec3(c):
    from mathutils import Vector  # noqa: PLC0415

    return Vector((float(c[0]), float(c[1]), float(c[2])))


def _range_score(val: float, lo: float, hi: float) -> tuple[bool, float]:
    """Return (in_range, 0..100 score) with graceful falloff outside [lo, hi]."""
    if lo <= val <= hi:
        return True, 100.0
    if val < lo:
        rel_err = (lo - val) / max(lo, 1e-9)
    else:
        rel_err = (val - hi) / max(hi, 1e-9)
    score = max(0.0, 100.0 * (1.0 - min(1.0, rel_err * 1.6)))
    return False, round(score, 2)


def validate_asset_proportions(
    objs_or_bboxes: Any,
    archetype: str,
    unit_scale: str | float = "meters",
) -> dict[str, Any]:
    """Validate an asset's real-world bounding proportions against ``BLUEPRINT_RULES``.

    Parameters
    ----------
    objs_or_bboxes : Blender object(s), bbox tuple(s) ``(min_xyz, max_xyz)``, or dict(s)
        Objects or bounding boxes comprising the asset.
    archetype : str
        One of ``"camera"``, ``"helmet"``, ``"uav"``, ``"industrial_prop"``, ``"bust"``.
    unit_scale : str or float
        Scene unit scale (default ``"meters"`` = 1000 mm/unit; ``"studs"`` = 280 mm/unit).
        Note: dict inputs carrying explicit ``width_mm``/``depth_mm``/``height_mm`` keys
        are treated as already in millimetres.
    """
    arch_key = str(archetype).strip().lower()
    archetypes = BLUEPRINT_RULES["archetypes"]
    if arch_key not in archetypes:
        raise ValueError(f"Unknown archetype {archetype!r}; expected one of {sorted(archetypes)}")
    spec = archetypes[arch_key]

    already_mm = isinstance(objs_or_bboxes, dict) and all(
        k in objs_or_bboxes for k in ("width_mm", "depth_mm", "height_mm")
    )
    mm_per_u = 1.0 if already_mm else _resolve_mm_per_unit(unit_scale)

    # Normalize single item vs iterable of items
    single = _extract_world_bbox(objs_or_bboxes)
    if single is not None:
        bboxes = [single]
    elif isinstance(objs_or_bboxes, (list, tuple, set)):
        bboxes = []
        for it in objs_or_bboxes:
            bb = _extract_world_bbox(it)
            if bb is not None:
                bboxes.append(bb)
    else:
        bboxes = []

    if not bboxes:
        raise ValueError("validate_asset_proportions received no valid objects or bounding boxes")

    lo = np.min(np.stack([b[0] for b in bboxes], axis=0), axis=0)
    hi = np.max(np.stack([b[1] for b in bboxes], axis=0), axis=0)
    ext_mm = np.maximum((hi - lo) * mm_per_u, 1e-6)
    width_mm, depth_mm, height_mm = float(ext_mm[0]), float(ext_mm[1]), float(ext_mm[2])

    w_to_h = width_mm / max(height_mm, 1e-6)
    d_to_w = depth_mm / max(width_mm, 1e-6)

    checks: dict[str, dict[str, Any]] = {}
    issues: list[str] = []
    scores: list[float] = []

    for metric_name, val, bounds, unit in (
        ("width_mm", width_mm, spec["width_mm"], "mm"),
        ("depth_mm", depth_mm, spec["depth_mm"], "mm"),
        ("height_mm", height_mm, spec["height_mm"], "mm"),
        ("width_to_height", w_to_h, spec["width_to_height"], "ratio"),
        ("depth_to_width", d_to_w, spec["depth_to_width"], "ratio"),
    ):
        ok, sc = _range_score(val, float(bounds[0]), float(bounds[1]))
        checks[metric_name] = {
            "ok": ok,
            "value": round(val, 3),
            "range": [float(bounds[0]), float(bounds[1])],
            "score": sc,
        }
        scores.append(sc)
        if not ok:
            suffix = f" {unit}" if unit == "mm" else ""
            issues.append(
                f"{metric_name}={val:.2f}{suffix} outside {arch_key} envelope "
                f"[{bounds[0]:.2f}, {bounds[1]:.2f}]{suffix}"
            )

    overall_score = round(float(np.mean(scores)), 2)
    return {
        "pass": len(issues) == 0,
        "archetype": arch_key,
        "label": spec["label"],
        "unit_scale": "mm" if already_mm else str(unit_scale),
        "dimensions_mm": {
            "width": round(width_mm, 3),
            "depth": round(depth_mm, 3),
            "height": round(height_mm, 3),
        },
        "ratios": {
            "width_to_height": round(w_to_h, 4),
            "depth_to_width": round(d_to_w, 4),
        },
        "checks": checks,
        "issues": issues,
        "score": overall_score,
    }


# ---------------------------------------------------------------------------
# 60/30/10 Visual Rest Ratio Analyzer
# ---------------------------------------------------------------------------


def _blender_mesh_surface_area(obj) -> tuple[float, float]:
    """Return (world_surface_area, bbox_diagonal) for a Blender MESH object."""
    import bmesh  # noqa: PLC0415

    bm = bmesh.new()
    bm.from_mesh(obj.data)
    bm.transform(obj.matrix_world)
    area = float(sum(f.calc_area() for f in bm.faces))
    if len(bm.verts):
        coords = np.array([tuple(v.co) for v in bm.verts], dtype=np.float64)
        diag = float(np.linalg.norm(coords.max(axis=0) - coords.min(axis=0)))
    else:
        diag = 0.0
    bm.free()
    return max(area, 0.0), max(diag, 0.0)


def _single_mesh_rest_breakdown(obj) -> dict[str, float]:
    """Estimate primary/secondary/tertiary surface share for a single monolithic mesh."""
    import bmesh  # noqa: PLC0415

    bm = bmesh.new()
    bm.from_mesh(obj.data)
    bm.transform(obj.matrix_world)
    bm.normal_update()
    if not len(bm.faces):
        bm.free()
        return {"primary": 1.0, "secondary": 0.0, "tertiary": 0.0, "total_area": 0.0}

    areas = np.array([max(float(f.calc_area()), 0.0) for f in bm.faces], dtype=np.float64)
    total = float(areas.sum())
    if total <= 1e-18:
        bm.free()
        return {"primary": 1.0, "secondary": 0.0, "tertiary": 0.0, "total_area": 0.0}

    # Classify faces by local maximum dihedral bend angle + relative face scale:
    # smooth broad faces -> primary quiet rest; medium bevel/step faces -> secondary;
    # tiny high-angle detail facets -> tertiary.
    med_area = float(np.median(areas))
    p_area = 0.0
    s_area = 0.0
    t_area = 0.0
    for f, a in zip(bm.faces, areas):
        max_ang = 0.0
        for e in f.edges:
            if len(e.link_faces) == 2:
                ang = math.degrees(e.calc_face_angle(0.0))
                if ang > max_ang:
                    max_ang = ang
        if max_ang < 24.0 and a >= 0.45 * med_area:
            p_area += a
        elif max_ang >= 42.0 and a < 0.35 * med_area:
            t_area += a
        else:
            s_area += a
    bm.free()
    return {
        "primary": p_area / total,
        "secondary": s_area / total,
        "tertiary": t_area / total,
        "total_area": total,
    }


def _classify_part_tier(
    name: str,
    area_share: float,
    rel_diag: float,
    explicit_tier: str | None = None,
) -> str:
    if explicit_tier is not None:
        t = str(explicit_tier).strip().lower()
        if t in ("primary", "secondary", "tertiary"):
            return t
    lname = str(name).strip().lower()
    if any(h in lname for h in _TERTIARY_HINTS) and area_share < 0.22:
        return "tertiary"
    if any(h in lname for h in _PRIMARY_HINTS) and area_share >= 0.06:
        return "primary"
    if area_share >= 0.14 and rel_diag >= 0.35:
        return "primary"
    if area_share < 0.032 or rel_diag < 0.15:
        return "tertiary"
    return "secondary"


def measure_detail_rest_ratio(objs: Any) -> dict[str, Any]:
    """Measure primary quiet mass vs secondary structure vs tertiary hardware share.

    Accepts either:
      - A list/sequence of Blender ``MESH`` objects (honoring optional custom property
        ``obj["blueprint_tier"]`` in ``{"primary", "secondary", "tertiary"}``), OR
      - A list of pure-Python part descriptors ``{"name", "area", "tier"?, "diag"?}``
        or ``(name, area)`` tuples for fast standalone unit tests.

    Evaluates the resulting ``(primary, secondary, tertiary)`` surface-area ratios
    against the 60/30/10 visual rest hierarchy in ``BLUEPRINT_RULES``.
    """
    if objs is None:
        raise ValueError("measure_detail_rest_ratio requires a non-empty list of objects or part descriptors")

    items = [objs] if (_is_blender_obj(objs) or isinstance(objs, dict)) else list(objs)
    if not items:
        raise ValueError("measure_detail_rest_ratio received an empty list")

    rules = BLUEPRINT_RULES["visual_rest_hierarchy"]

    # Special case: single monolithic Blender mesh without explicit multi-part breakdown
    if len(items) == 1 and _is_blender_obj(items[0]) and not items[0].get("blueprint_tier"):
        bd = _single_mesh_rest_breakdown(items[0])
        p_sh, s_sh, t_sh = bd["primary"], bd["secondary"], bd["tertiary"]
        total_area = bd["total_area"]
        tier_parts = {"primary": [items[0].name], "secondary": [], "tertiary": []}
        part_count = 1
    else:
        records = []
        for idx, it in enumerate(items):
            if _is_blender_obj(it):
                if getattr(it, "type", None) != "MESH" or getattr(it, "data", None) is None:
                    continue
                area, diag = _blender_mesh_surface_area(it)
                records.append(
                    {
                        "name": it.name,
                        "area": area,
                        "diag": diag,
                        "tier": it.get("blueprint_tier"),
                    }
                )
            elif isinstance(it, dict):
                area = max(float(it.get("area", 0.0)), 0.0)
                diag = max(float(it.get("diag", math.sqrt(max(area, 0.0)))), 0.0)
                records.append(
                    {
                        "name": str(it.get("name", f"part_{idx}")),
                        "area": area,
                        "diag": diag,
                        "tier": it.get("tier"),
                    }
                )
            elif isinstance(it, (tuple, list)) and len(it) >= 2:
                area = max(float(it[1]), 0.0)
                tier = it[2] if len(it) >= 3 else None
                records.append(
                    {
                        "name": str(it[0]),
                        "area": area,
                        "diag": math.sqrt(max(area, 0.0)),
                        "tier": tier,
                    }
                )

        if not records:
            raise ValueError("measure_detail_rest_ratio found no valid mesh objects or part descriptors")

        total_area = sum(r["area"] for r in records)
        max_diag = max((r["diag"] for r in records), default=1.0)
        denom_area = max(total_area, 1e-18)
        denom_diag = max(max_diag, 1e-12)

        tier_areas = {"primary": 0.0, "secondary": 0.0, "tertiary": 0.0}
        tier_parts: dict[str, list[str]] = {"primary": [], "secondary": [], "tertiary": []}
        for r in records:
            sh = r["area"] / denom_area
            rd = r["diag"] / denom_diag
            tier = _classify_part_tier(r["name"], sh, rd, explicit_tier=r["tier"])
            tier_areas[tier] += r["area"]
            tier_parts[tier].append(r["name"])

        p_sh = tier_areas["primary"] / denom_area
        s_sh = tier_areas["secondary"] / denom_area
        t_sh = tier_areas["tertiary"] / denom_area
        part_count = len(records)

    issues: list[str] = []
    p_lo, p_hi = rules["primary_quiet_range"]
    s_lo, s_hi = rules["secondary_structure_range"]
    t_lo, t_hi = rules["tertiary_hardware_range"]

    p_ok, p_sc = _range_score(p_sh, p_lo, p_hi)
    s_ok, s_sc = _range_score(s_sh, s_lo, s_hi)
    t_ok, t_sc = _range_score(t_sh, t_lo, t_hi)

    if p_sh < rules["min_quiet_rest_share"]:
        issues.append(
            f"Primary quiet rest share {p_sh:.1%} is too low (< {rules['min_quiet_rest_share']:.0%}); "
            "asset lacks visual rest areas"
        )
    elif not p_ok:
        issues.append(f"Primary quiet rest share {p_sh:.1%} outside target [{p_lo:.0%}, {p_hi:.0%}]")

    if not s_ok:
        issues.append(f"Secondary functional share {s_sh:.1%} outside target [{s_lo:.0%}, {s_hi:.0%}]")

    if t_sh > rules["max_greeble_clutter_share"]:
        issues.append(
            f"Tertiary hardware share {t_sh:.1%} exceeds greeble clutter ceiling ({rules['max_greeble_clutter_share']:.0%})"
        )
    elif not t_ok:
        issues.append(f"Tertiary hardware share {t_sh:.1%} outside target [{t_lo:.0%}, {t_hi:.0%}]")

    if t_sh > rules["max_greeble_clutter_share"] or p_sh < rules["min_quiet_rest_share"]:
        status = "over_greebled"
    elif t_sh < t_lo and p_sh > p_hi:
        status = "under_detailed"
    elif not issues:
        status = "balanced"
    else:
        status = "imbalanced"

    score = round(0.45 * p_sc + 0.30 * s_sc + 0.25 * t_sc, 2)
    return {
        "pass": len(issues) == 0,
        "primary_share": round(float(p_sh), 4),
        "secondary_share": round(float(s_sh), 4),
        "tertiary_share": round(float(t_sh), 4),
        "target_ratio": rules["target_ratio"],
        "total_area": round(float(total_area), 6),
        "part_count": int(part_count),
        "tier_parts": tier_parts,
        "status": status,
        "score": score,
        "issues": issues,
    }


__all__ = [
    "BLUEPRINT_RULES",
    "validate_asset_proportions",
    "measure_detail_rest_ratio",
]
