"""topo_harmony.py — Assembly-wide edge-flow, cylinder-segment, and bevel-rhythm harmonizer.

Prevents erratic per-part tessellation across multi-part hard-surface assemblies
(e.g. matching screws, standoffs, cylindrical capacitors, header pins, heatsinks,
and mating plates):

  1. `classify_assembly_families(part_metrics)` (pure-Python):
     Groups fasteners, cylindrical barrels/pins/capacitors, heatsinks, and
     mating plates by physical millimeter diameter and geometric shape signature.
  2. `plan_harmonized_segments(families, tier="hero")` (pure-Python):
     Assigns uniform circumferential segment counts and chamfer widths per family
     so identical or sibling parts share a coherent visual and topological rhythm.
  3. `harmonize_assembly(objs, unit_scale="studs", tier="hero", align_chamfers=True)`:
     Extracts physical metrics from Blender mesh objects, applies consistent
     longitudinal cylinder segment stepping per family, evaluates bevel/chamfer
     width consistency across mating parts, and emits a structured harmony report.

Zero GPU or cloud dependencies; runs cleanly on Tier 0-1 CPUs.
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

import unit_scale as unit_scale_mod  # noqa: E402

# Tier segment tables: (max_diameter_mm, target_segments)
_TIER_DIAMETER_STEPS: dict[str, list[tuple[float, int]]] = {
    "aaa": [
        (3.0, 12),
        (8.0, 16),
        (20.0, 20),
        (60.0, 24),
        (float("inf"), 32),
    ],
    "hero": [
        (3.0, 8),
        (8.0, 12),
        (22.0, 16),
        (60.0, 20),
        (float("inf"), 24),
    ],
    "prop": [
        (3.0, 8),
        (8.0, 8),
        (20.0, 12),
        (60.0, 16),
        (float("inf"), 24),
    ],
    "low": [
        (3.0, 6),
        (8.0, 8),
        (20.0, 12),
        (60.0, 16),
        (float("inf"), 20),
    ],
    "environment": [
        (3.0, 6),
        (8.0, 8),
        (20.0, 12),
        (60.0, 16),
        (float("inf"), 20),
    ],
}

_TIER_BEVEL_RATIO: dict[str, float] = {
    "aaa": 0.045,
    "hero": 0.04,
    "prop": 0.035,
    "low": 0.03,
    "environment": 0.03,
}


# ---------------------------------------------------------------------------
# Pure-Python Classification, Segment Planning & Harmony Metrics
# ---------------------------------------------------------------------------


def _resolve_tier(tier: str) -> str:
    key = str(tier or "hero").strip().lower()
    if key not in _TIER_DIAMETER_STEPS:
        valid = ", ".join(sorted(_TIER_DIAMETER_STEPS))
        raise ValueError(f"Unknown harmony tier {tier!r}; expected one of: {valid}")
    return key


def _tier_segments_for_diameter(diameter_mm: float, tier: str = "hero") -> int:
    key = _resolve_tier(tier)
    d = max(0.0, float(diameter_mm))
    for lim, segs in _TIER_DIAMETER_STEPS[key]:
        if d <= lim:
            return int(segs)
    return 16


def _extract_sorted_dims_mm(metric: dict) -> tuple[float, float, float]:
    """Return sorted physical dimensions (d_min, d_mid, d_max) in millimeters."""
    raw = metric.get("dims_mm")
    if raw is None:
        raw = metric.get("extents_mm")
    if raw is not None:
        arr = sorted(max(0.0, float(x)) for x in raw)
        if len(arr) == 3:
            return (arr[0], arr[1], arr[2])
    d = float(metric.get("diameter_mm", 0.0) or 0.0)
    if d <= 0.0 and metric.get("cylinder_radius_mm"):
        d = 2.0 * float(metric["cylinder_radius_mm"])
    length = float(metric.get("length_mm", metric.get("height_mm", d)) or d)
    arr = sorted([max(0.0, d), max(0.0, d), max(0.0, length)])
    return (arr[0], arr[1], arr[2])


def _infer_diameter_mm(metric: dict, dims_sorted: tuple[float, float, float]) -> float:
    """Infer physical cylindrical diameter in mm from explicit metric or matching axis pair."""
    if metric.get("diameter_mm") is not None and float(metric["diameter_mm"]) > 0.0:
        return float(metric["diameter_mm"])
    if metric.get("cylinder_radius_mm") is not None and float(metric["cylinder_radius_mm"]) > 0.0:
        return 2.0 * float(metric["cylinder_radius_mm"])
    d0, d1, d2 = dims_sorted
    # Check which two axes match most closely (circular cross-section)
    if d1 > 1e-6 and abs(d0 - d1) / d1 <= 0.12:
        return 0.5 * (d0 + d1)
    if d2 > 1e-6 and abs(d1 - d2) / d2 <= 0.12:
        return 0.5 * (d1 + d2)
    return d1


def _infer_archetype(metric: dict, dims_sorted: tuple[float, float, float], diameter_mm: float) -> str:
    """Classify a single part into fastener, cylindrical, heatsink, mating_plate, or housing."""
    hint = str(metric.get("archetype") or metric.get("category") or metric.get("role_hint") or "").strip().lower()
    if hint in ("fastener", "screw", "bolt", "nut", "standoff"):
        return "fastener"
    if hint in ("cylindrical", "capacitor", "barrel", "pin", "shaft", "pipe"):
        return "cylindrical"
    if hint in ("heatsink", "fin_array", "cooler", "radiator"):
        return "heatsink"
    if hint in ("mating_plate", "plate", "pcb", "bracket", "panel"):
        return "mating_plate"

    d0, d1, d2 = dims_sorted
    is_cyl = bool(metric.get("is_cylindrical", False))
    segs = metric.get("cylinder_segments")
    if segs is not None and int(segs) >= 6:
        is_cyl = True
    if metric.get("cylinder_radius_mm") is not None and float(metric["cylinder_radius_mm"]) > 0.0:
        is_cyl = True

    fin_count = int(metric.get("fin_count", 0) or 0)
    if fin_count >= 3:
        return "heatsink"

    if bool(metric.get("has_holes", False)) and d2 > 1e-6 and (d0 / d2) <= 0.22:
        return "mating_plate"

    if is_cyl and diameter_mm > 1e-6:
        # Distinguish short/small fasteners (screws, standoffs, nuts) from barrels/pins/capacitors
        # Axial height is the dimension furthest from diameter_mm
        axial = max(dims_sorted, key=lambda x: abs(x - diameter_mm))
        if diameter_mm <= 9.0 and (axial / diameter_mm) <= 2.6:
            # Tiny wide-head/short cylinder -> fastener if explicit or head-like,
            # while thin long pins (axial / d > 2.6) or larger capacitors stay cylindrical.
            if bool(metric.get("has_recess", False)) or (axial / diameter_mm) <= 1.25:
                return "fastener"
        return "cylindrical"

    # Heatsink heuristic: medium/large block with elevated polygon complexity and sharp rib ratio
    polys = int(metric.get("face_count", metric.get("tris", 0)) or 0)
    if d2 >= 18.0 and d0 >= 4.0 and polys >= 120 and not is_cyl and (d0 / max(d2, 1e-6)) >= 0.08:
        sharp_ratio = float(metric.get("sharp_edge_ratio", 0.0) or 0.0)
        if sharp_ratio >= 0.25:
            return "heatsink"

    # Thin structural plate
    if d2 > 1e-6 and (d0 / d2) <= 0.12 and (d1 / d2) >= 0.20:
        return "mating_plate"

    return "housing"


def _log_quantize(val: float, rel_tol: float) -> int:
    """Log-scale bucket quantization so values within `rel_tol` map cleanly to matching bins."""
    v = max(float(val), 1e-4)
    step = max(math.log(1.0 + max(float(rel_tol), 1e-3)), 1e-4)
    return int(round(math.log(v) / step))


def _within_family_variance(values: list[int | float]) -> float:
    if len(values) < 2:
        return 0.0
    arr = np.asarray(values, dtype=np.float64)
    return float(np.var(arr))


def compute_bevel_consistency_score(bevel_widths_by_family: dict[str, list[float]]) -> float:
    """Compute assembly bevel/chamfer consistency score in [0.0, 1.0] (1.0 = perfectly uniform rhythm)."""
    scores: list[float] = []
    weights: list[float] = []
    for widths in bevel_widths_by_family.values():
        pos = [float(w) for w in widths if w is not None and float(w) > 1e-9]
        if len(pos) < 2:
            continue
        arr = np.asarray(pos, dtype=np.float64)
        mean = float(arr.mean())
        std = float(arr.std())
        cv = std / max(mean, 1e-9)
        fam_score = math.exp(-2.0 * cv)
        scores.append(fam_score)
        weights.append(float(len(pos)))
    if not scores:
        return 1.0
    w_arr = np.asarray(weights, dtype=np.float64)
    s_arr = np.asarray(scores, dtype=np.float64)
    return round(float(np.sum(s_arr * w_arr) / np.sum(w_arr)), 4)


def _cluster_within_tol(items: list[dict], key_fn, tol_pct: float) -> list[list[dict]]:
    """Cluster items deterministically when consecutive sorted feature vectors lie within `tol_pct`."""
    if not items:
        return []
    ordered = sorted(items, key=lambda it: (key_fn(it), it["_name"]))
    clusters: list[list[dict]] = [[ordered[0]]]
    ref_vec = key_fn(ordered[0])
    tol = max(float(tol_pct), 1e-4)

    for it in ordered[1:]:
        vec = key_fn(it)
        same = True
        for a, b in zip(ref_vec, vec):
            if isinstance(a, str) or isinstance(b, str):
                if a != b:
                    same = False
                    break
            elif isinstance(a, int) and isinstance(b, int):
                if a != b:
                    same = False
                    break
            else:
                denom = max(abs(float(a)), abs(float(b)), 1e-6)
                if abs(float(a) - float(b)) / denom > tol:
                    same = False
                    break
        if same:
            clusters[-1].append(it)
        else:
            clusters.append([it])
            ref_vec = vec
    return clusters


def classify_assembly_families(
    part_metrics: list[dict],
    diameter_tol_pct: float = 0.08,
    size_tol_pct: float = 0.14,
) -> dict[str, Any]:
    """Group assembly parts into geometric families by archetype, physical diameter, and shape signature.

    Args:
        part_metrics: Sequence of per-part metric dicts with at least ``name`` and
            ``dims_mm`` (or ``diameter_mm`` / ``cylinder_radius_mm``). Optional keys:
            ``cylinder_segments``, ``bevel_width_mm``, ``is_cylindrical``, ``has_holes``,
            ``fin_count``, ``shape_signature``, ``archetype`` / ``category``.
        diameter_tol_pct: Relative diameter tolerance for grouping cylindrical/fastener parts.
        size_tol_pct: Relative dimension tolerance for grouping heatsinks, plates, and housings.

    Returns:
        Dict with ``families``, ``part_to_family``, ``archetype_counts``,
        ``total_parts``, ``total_families``, and ``multi_member_families``.
    """
    by_arch: dict[str, list[dict]] = {}
    archetype_counts: dict[str, int] = {}

    for idx, raw in enumerate(part_metrics or []):
        m = dict(raw)
        name = str(m.get("name", f"part_{idx}"))
        dims_sorted = _extract_sorted_dims_mm(m)
        diam = _infer_diameter_mm(m, dims_sorted)
        arch = _infer_archetype(m, dims_sorted, diam)
        archetype_counts[arch] = archetype_counts.get(arch, 0) + 1
        m["_name"] = name
        m["_dims_sorted"] = dims_sorted
        m["_diameter_mm"] = diam
        m["_archetype"] = arch
        by_arch.setdefault(arch, []).append(m)

    all_groups: list[list[dict]] = []
    for arch, items in by_arch.items():
        if arch in ("fastener", "cylindrical"):
            def _cyl_key(it):
                d = float(it["_diameter_mm"])
                axial = max(it["_dims_sorted"], key=lambda x: abs(x - d))
                aspect = axial / max(d, 1e-4)
                asp_bin = 0 if aspect < 1.5 else (1 if aspect < 5.0 else 2)
                return (asp_bin, d)

            all_groups.extend(_cluster_within_tol(items, _cyl_key, diameter_tol_pct))
        elif arch == "heatsink":
            def _hs_key(it):
                ds = it["_dims_sorted"]
                return (int(it.get("fin_count", 0) or 0) // 4, float(ds[2]), float(ds[1]))

            all_groups.extend(_cluster_within_tol(items, _hs_key, size_tol_pct))
        elif arch == "mating_plate":
            def _pl_key(it):
                ds = it["_dims_sorted"]
                return (float(ds[0]), float(ds[2]))

            all_groups.extend(_cluster_within_tol(items, _pl_key, max(size_tol_pct, 0.18)))
        else:
            with_sig = [it for it in items if it.get("shape_signature")]
            no_sig = [it for it in items if not it.get("shape_signature")]
            if with_sig:
                sig_map: dict[str, list[dict]] = {}
                for it in with_sig:
                    sig_map.setdefault(str(it["shape_signature"]), []).append(it)
                all_groups.extend(sig_map.values())
            if no_sig:
                all_groups.extend(
                    _cluster_within_tol(
                        no_sig,
                        lambda it: (float(it["_dims_sorted"][0]), float(it["_dims_sorted"][1]), float(it["_dims_sorted"][2])),
                        size_tol_pct,
                    )
                )

    families: dict[str, dict[str, Any]] = {}
    part_to_family: dict[str, str] = {}
    arch_seq: dict[str, int] = {}

    # Deterministic ordering: archetype -> descending member count -> descending mean size -> first name
    ordered_groups = sorted(
        all_groups,
        key=lambda grp: (
            grp[0]["_archetype"],
            -len(grp),
            -float(np.mean([g["_diameter_mm"] for g in grp])),
            grp[0]["_name"],
        ),
    )

    for grp in ordered_groups:
        arch = grp[0]["_archetype"]
        arch_seq[arch] = arch_seq.get(arch, 0) + 1
        fid = f"{arch}_{arch_seq[arch]:02d}"
        members = [g["_name"] for g in grp]
        mean_dims = np.mean([g["_dims_sorted"] for g in grp], axis=0)
        mean_diam = float(np.mean([g["_diameter_mm"] for g in grp]))
        seg_counts: dict[str, int] = {}
        bevel_widths: dict[str, float] = {}
        for g in grp:
            part_to_family[g["_name"]] = fid
            if g.get("cylinder_segments") is not None and int(g["cylinder_segments"]) > 0:
                seg_counts[g["_name"]] = int(g["cylinder_segments"])
            if g.get("bevel_width_mm") is not None and float(g["bevel_width_mm"]) > 0.0:
                bevel_widths[g["_name"]] = round(float(g["bevel_width_mm"]), 4)

        families[fid] = {
            "family_id": fid,
            "archetype": arch,
            "diameter_mm": round(mean_diam, 4),
            "mean_dims_mm": [round(float(x), 4) for x in mean_dims],
            "members": members,
            "member_count": len(members),
            "segment_counts": seg_counts,
            "bevel_widths_mm": bevel_widths,
        }

    multi_member = sum(1 for f in families.values() if f["member_count"] >= 2)
    return {
        "families": families,
        "part_to_family": part_to_family,
        "archetype_counts": archetype_counts,
        "total_parts": sum(f["member_count"] for f in families.values()),
        "total_families": len(families),
        "multi_member_families": multi_member,
    }


def plan_harmonized_segments(
    families: dict[str, Any],
    tier: str = "hero",
) -> dict[str, Any]:
    """Compute uniform per-family segment counts and chamfer widths across the assembly.

    Ensures all members of a cylindrical/fastener family receive one identical target
    segment count (capped at the cleanest step-down achievable by all members without
    requiring upsampling) and computes expected before/after within-family variance.

    Args:
        families: Either the dict returned by `classify_assembly_families` or its inner
            ``families`` dict mapping ``family_id -> family_spec``.
        tier: Quality tier (``"aaa"``, ``"hero"``, ``"prop"``, ``"low"``, ``"environment"``).

    Returns:
        Dict with ``tier``, ``family_plans``, ``part_targets``,
        ``segment_variance_before``, ``segment_variance_planned``,
        ``harmonized_families_count``.
    """
    tier_key = _resolve_tier(tier)
    fam_map = families["families"] if isinstance(families, dict) and "families" in families else families
    if not isinstance(fam_map, dict):
        raise ValueError("families must be a dict or output of classify_assembly_families()")

    bevel_ratio = _TIER_BEVEL_RATIO[tier_key]
    family_plans: dict[str, dict[str, Any]] = {}
    part_targets: dict[str, dict[str, Any]] = {}

    var_before_weighted = 0.0
    var_planned_weighted = 0.0
    var_weight_total = 0.0
    harmonized_families_count = 0

    for fid, spec in fam_map.items():
        arch = str(spec.get("archetype", "housing"))
        diam_mm = float(spec.get("diameter_mm", 0.0) or 0.0)
        mean_dims = spec.get("mean_dims_mm") or [diam_mm, diam_mm, diam_mm]
        members = list(spec.get("members", []))
        seg_map = dict(spec.get("segment_counts", {}) or {})
        bevel_map = dict(spec.get("bevel_widths_mm", {}) or {})
        existing_segs = [int(s) for s in seg_map.values() if s is not None and int(s) > 0]

        is_cyl_family = arch in ("fastener", "cylindrical") or bool(existing_segs)
        target_segs: int | None = None
        planned_segs_list: list[int] = []

        if is_cyl_family:
            tier_segs = _tier_segments_for_diameter(diam_mm, tier=tier_key)
            if existing_segs:
                min_ex = min(existing_segs)
                # Harmonize down to a uniform even segment count achievable by all members
                # (prefer tier_segs if all members >= tier_segs; otherwise step down to min_ex).
                if min_ex >= tier_segs:
                    target_segs = tier_segs
                elif min_ex >= 8:
                    target_segs = max(8, (min_ex // 2) * 2)
                else:
                    target_segs = max(6, min_ex)
                # Resulting segment count per member after stepping (we only step down, never subdivide up)
                planned_segs_list = [min(s, target_segs) if s > target_segs else s for s in existing_segs]
            else:
                target_segs = tier_segs
                planned_segs_list = [target_segs] * len(members)

            if len(existing_segs) >= 2:
                w = float(len(existing_segs))
                var_before_weighted += _within_family_variance(existing_segs) * w
                var_planned_weighted += _within_family_variance(planned_segs_list) * w
                var_weight_total += w

            if len(members) >= 2 or (existing_segs and any(s > (target_segs or 0) for s in existing_segs)):
                harmonized_families_count += 1

        # Harmonized chamfer/bevel width target (mm) for mating parts & plates
        min_dim_mm = max(float(min(mean_dims)) if mean_dims else 1.0, 0.2)
        if bevel_map:
            target_bevel_mm = round(float(np.median(list(bevel_map.values()))), 4)
        else:
            target_bevel_mm = round(max(0.08, min(1.5, min_dim_mm * bevel_ratio)), 4)

        family_plans[fid] = {
            "family_id": fid,
            "archetype": arch,
            "diameter_mm": round(diam_mm, 4),
            "target_segments": target_segs,
            "target_bevel_mm": target_bevel_mm,
            "members": members,
            "member_count": len(members),
            "before_segments": existing_segs,
            "planned_segments": planned_segs_list,
        }
        for name in members:
            part_targets[name] = {
                "family_id": fid,
                "archetype": arch,
                "target_segments": target_segs,
                "target_bevel_mm": target_bevel_mm,
            }

    var_before = round(var_before_weighted / var_weight_total, 4) if var_weight_total > 0.0 else 0.0
    var_planned = round(var_planned_weighted / var_weight_total, 4) if var_weight_total > 0.0 else 0.0

    return {
        "tier": tier_key,
        "family_plans": family_plans,
        "part_targets": part_targets,
        "segment_variance_before": var_before,
        "segment_variance_planned": var_planned,
        "harmonized_families_count": harmonized_families_count,
    }


# ---------------------------------------------------------------------------
# Blender 5.2 Assembly Metrics Extraction & Harmonization Pipeline
# ---------------------------------------------------------------------------


def _detect_object_cylinders_and_bevels(obj, mm_per_unit: float, max_edges_scan: int = 12000) -> dict[str, Any]:
    """Inspect a Blender mesh object for cylindrical loops, bevel strips, and physical dimensions."""
    import bmesh  # noqa: PLC0415
    import retopo_hardsurface  # noqa: PLC0415

    me = obj.data
    mw = obj.matrix_world
    dims_world = np.array(
        [
            float(obj.dimensions.x),
            float(obj.dimensions.y),
            float(obj.dimensions.z),
        ],
        dtype=np.float64,
    )
    dims_mm = sorted((dims_world * float(mm_per_unit)).tolist())

    if not len(me.polygons):
        return {
            "name": obj.name,
            "dims_mm": dims_mm,
            "face_count": 0,
            "is_cylindrical": False,
            "cylinder_segments": None,
            "cylinder_radius_mm": None,
            "bevel_width_mm": None,
            "sharp_edge_ratio": 0.0,
            "has_holes": False,
        }

    bm = bmesh.new()
    bm.from_mesh(me)
    bm.verts.ensure_lookup_table()
    bm.edges.ensure_lookup_table()
    bm.faces.ensure_lookup_table()
    bm.normal_update()

    scale_vec = mw.to_scale()
    avg_scale = float((abs(scale_vec.x) + abs(scale_vec.y) + abs(scale_vec.z)) / 3.0)
    if avg_scale <= 1e-9:
        avg_scale = 1.0

    # Measure sharp edge ratio and narrow bevel-strip widths
    cos_sharp = math.cos(math.radians(30.0))
    sharp_cnt = 0
    total_edges = len(bm.edges)
    for e in bm.edges:
        if not e.smooth or e.is_boundary:
            sharp_cnt += 1
        elif len(e.link_faces) == 2:
            n0, n1 = e.link_faces[0].normal, e.link_faces[1].normal
            if n0.length > 0.5 and n1.length > 0.5 and n0.dot(n1) <= cos_sharp:
                sharp_cnt += 1
    sharp_ratio = float(sharp_cnt) / max(float(total_edges), 1.0)

    # Detect bevel/chamfer strips: narrow quads whose two flanking faces are substantially wider
    # than the chamfer strip and meet it at ~20-65 deg (excludes uniform cylinder barrel quads).
    bevel_widths_mm: list[float] = []
    if len(bm.faces) <= max_edges_scan:
        for f in bm.faces:
            if len(f.verts) != 4:
                continue
            es = list(f.edges)
            lens = [e.calc_length() * avg_scale * mm_per_unit for e in es]
            e_min, e_max = min(lens), max(lens)
            if e_min <= 1e-4 or e_max <= 1e-4:
                continue
            if e_max / e_min >= 2.2 and e_min <= max(dims_mm[2] * 0.12, 3.0):
                long_es = [e for e, ln in zip(es, lens) if ln >= 0.7 * e_max]
                if len(long_es) == 2:
                    bev_ok = True
                    f_area = f.calc_area()
                    for le in long_es:
                        if len(le.link_faces) != 2:
                            bev_ok = False
                            break
                        other = le.link_faces[1] if le.link_faces[0] == f else le.link_faces[0]
                        if f.normal.length < 0.5 or other.normal.length < 0.5:
                            bev_ok = False
                            break
                        # Flanking face must be wider than the bevel strip itself (rules out cylinder barrels)
                        if other.calc_area() <= f_area * 1.45:
                            bev_ok = False
                            break
                        dot = max(-1.0, min(1.0, float(f.normal.dot(other.normal))))
                        ang = math.degrees(math.acos(dot))
                        if not (15.0 <= ang <= 70.0):
                            bev_ok = False
                            break
                    if bev_ok:
                        bevel_widths_mm.append(e_min)

    # Detect circular quad-ring cylinders (largest radius ring defines outer barrel/screw diameter)
    best_segs = None
    best_r_mm = 0.0
    visited_e = set()
    if len(bm.edges) <= max_edges_scan:
        for seed in bm.edges:
            if seed in visited_e or not seed.smooth or len(seed.link_faces) != 2:
                continue
            ring = retopo_hardsurface._trace_quad_ring(seed)
            if not ring:
                continue
            for re_e in ring:
                visited_e.add(re_e)
            circ = retopo_hardsurface._is_circular_edge_loop(ring)
            if circ is None:
                continue
            _ctr, rad_local, _ax = circ
            rad_mm = float(rad_local) * avg_scale * float(mm_per_unit)
            if rad_mm > best_r_mm:
                best_r_mm = rad_mm
                best_segs = len(ring)

    face_count = len(bm.faces)
    bm.free()

    bevel_med = round(float(np.median(bevel_widths_mm)), 4) if bevel_widths_mm else None
    return {
        "name": obj.name,
        "dims_mm": [round(float(x), 4) for x in dims_mm],
        "face_count": face_count,
        "is_cylindrical": best_segs is not None,
        "cylinder_segments": best_segs,
        "cylinder_radius_mm": round(best_r_mm, 4) if best_segs is not None else None,
        "diameter_mm": round(2.0 * best_r_mm, 4) if best_segs is not None else None,
        "bevel_width_mm": bevel_med,
        "sharp_edge_ratio": round(sharp_ratio, 4),
        "has_holes": False,
    }


def _topo_opposite_edge_at_val4(v, e):
    """Return the unique edge at a manifold 4-valent vertex sharing no face with `e`."""
    if len(v.link_edges) != 4 or len(v.link_faces) != 4:
        return None
    ef = set(e.link_faces)
    cands = [cand for cand in v.link_edges if cand != e and not (set(cand.link_faces) & ef)]
    return cands[0] if len(cands) == 1 else None


def _is_convex_planar_poly(vs, normal_vec) -> bool:
    """Return True if ordered BMVert loop `vs` forms a strictly convex planar polygon."""
    import topo_holes  # noqa: PLC0415

    m = len(vs)
    if m < 4 or normal_vec.length < 0.5:
        return False
    pts = np.array([tuple(v.co) for v in vs], dtype=np.float64)
    nv = np.array(tuple(normal_vec.normalized()), dtype=np.float64)
    ref = np.array([1.0, 0.0, 0.0]) if abs(nv[0]) < 0.8 else np.array([0.0, 1.0, 0.0])
    ux = np.cross(nv, ref)
    un = float(np.linalg.norm(ux))
    if un <= 1e-12:
        return False
    ux /= un
    vx = np.cross(nv, ux)
    p2 = np.column_stack([(pts - pts[0]) @ ux, (pts - pts[0]) @ vx])
    if topo_holes._signed_area_2d(p2) < 0.0:
        vx = -vx
        p2 = np.column_stack([(pts - pts[0]) @ ux, (pts - pts[0]) @ vx])
    span = max(float(np.linalg.norm(p2.max(axis=0) - p2.min(axis=0))), 1e-9)
    return all(
        topo_holes._orient2d(p2[(i - 1) % m], p2[i], p2[(i + 1) % m]) >= -1e-6 * span * span
        for i in range(m)
    )


def _step_object_cylinder_to_target(obj, target_segs: int, sharp_deg: float = 30.0) -> dict[str, int]:
    """Step circular quad-ring cylinders on `obj` cleanly down to exact `target_segs`.

    1. Merges interior edges of circular, hole-free convex disk caps (triangle-fan or Grid-Fill)
       so cap rims drop to valence 3 before stepping.
    2. Propagates longitudinal rib dissolution topologically across adjacent barrel, bevel,
       chamfer, and concentric flange quad rings (via opposite-edge traversal at valence-4 verts).
    3. Re-fills resulting convex even-sided disk caps with zero-pole, zero-sliver parallel quad
       strips (100% quads, 0 interior flat waste).
    4. Guards the mesh commit against any sliver, star-pole, or n-gon regression (preserving
       complex recessed fastener heads intact).
    """
    import bmesh  # noqa: PLC0415
    import retopo_hardsurface  # noqa: PLC0415
    import topo_audit  # noqa: PLC0415
    import topo_holes  # noqa: PLC0415

    tgt = max(6, int(target_segs))
    bm = bmesh.new()
    bm.from_mesh(obj.data)
    bm.verts.ensure_lookup_table()
    bm.edges.ensure_lookup_table()
    bm.faces.ensure_lookup_table()
    bm.normal_update()

    # Pre-check if any circular quad ring actually needs stepping BEFORE touching caps!
    cos_flat = math.cos(math.radians(1.0))
    visited_pre = set()
    needs_step = False
    for seed in bm.edges:
        if not seed.is_valid or seed in visited_pre:
            continue
        ring = retopo_hardsurface._trace_quad_ring(seed)
        if not ring:
            continue
        for e in ring:
            visited_pre.add(e)
        circ = retopo_hardsurface._is_circular_edge_loop(ring)
        if circ is not None and len(ring) > tgt and (len(ring) - tgt) >= 2:
            needs_step = True
            break

    if not needs_step:
        bm.free()
        return {"cylinders_stepped": 0, "edges_dissolved": 0}

    # Only merge interior edges of circular, hole-free CONVEX disk caps (never hollow annular
    # rings or non-circular recessed slots).
    bm.verts.index_update()
    bm.faces.index_update()
    bm.verts.ensure_lookup_table()
    bm.faces.ensure_lookup_table()
    pts_pre = np.array([tuple(v.co) for v in bm.verts], dtype=np.float64)
    polys_pre = [tuple(v.index for v in f.verts) for f in bm.faces]
    mats_pre = [f.material_index for f in bm.faces]
    nf_pre = len(polys_pre)
    f_normals = np.array(
        [tuple(f.normal.normalized()) if f.normal.length > 0.5 else (0.0, 0.0, 0.0) for f in bm.faces],
        dtype=np.float64,
    )
    ef_map: dict[tuple[int, int], list[int]] = {}
    for fi, poly in enumerate(polys_pre):
        m_p = len(poly)
        for k in range(m_p):
            u, v = poly[k], poly[(k + 1) % m_p]
            ef_map.setdefault((u, v) if u <= v else (v, u), []).append(fi)
    f_adj: list[list[int]] = [[] for _ in range(nf_pre)]
    for fids in ef_map.values():
        if len(fids) == 2 and mats_pre[fids[0]] == mats_pre[fids[1]]:
            f_adj[fids[0]].append(fids[1])
            f_adj[fids[1]].append(fids[0])

    vis_f = [False] * nf_pre
    convex_cap_face_sets: list[set[int]] = []
    for seed_f in range(nf_pre):
        if vis_f[seed_f] or np.linalg.norm(f_normals[seed_f]) < 0.5:
            continue
        n0 = f_normals[seed_f]
        mat0 = mats_pre[seed_f]
        q = [seed_f]
        vis_f[seed_f] = True
        cl = []
        while q:
            c = q.pop()
            cl.append(c)
            for nb in f_adj[c]:
                if not vis_f[nb] and mats_pre[nb] == mat0 and float(np.dot(f_normals[nb], n0)) >= cos_flat:
                    vis_f[nb] = True
                    q.append(nb)
        if len(cl) < 2:
            continue
        loops = topo_holes._extract_oriented_loops(cl, polys_pre)
        if len(loops) != 1 or len(loops[0]) < 8:
            continue
        ol = loops[0]
        org, ux, vx, _nn = topo_holes._dominant_plane_frame(pts_pre, cl, polys_pre, ol)
        o2 = np.column_stack([(pts_pre[ol] - org) @ ux, (pts_pre[ol] - org) @ vx])
        if topo_holes._signed_area_2d(o2) < 0.0:
            vx = -vx
            o2 = np.column_stack([(pts_pre[ol] - org) @ ux, (pts_pre[ol] - org) @ vx])
        n_ol = len(o2)
        if not all(topo_holes._orient2d(o2[(i - 1) % n_ol], o2[i], o2[(i + 1) % n_ol]) >= -1e-7 for i in range(n_ol)):
            continue
        ctr2 = o2.mean(axis=0)
        rs = np.linalg.norm(o2 - ctr2, axis=1)
        if rs.mean() > 1e-9 and (rs.max() - rs.min()) / rs.mean() <= 0.22:
            convex_cap_face_sets.append(set(cl))

    cap_edges = []
    if convex_cap_face_sets:
        for e in bm.edges:
            if not e.is_valid or e.is_boundary or len(e.link_faces) != 2:
                continue
            i0, i1 = e.link_faces[0].index, e.link_faces[1].index
            if any((i0 in fset and i1 in fset) for fset in convex_cap_face_sets):
                cap_edges.append(e)
    if cap_edges:
        bmesh.ops.dissolve_edges(bm, edges=cap_edges, use_verts=True, use_face_split=False)
        bm.normal_update()

    visited_edges = set()
    cylinders_stepped = 0
    edges_dissolved = 0

    for seed in bm.edges[:]:
        if not seed.is_valid or seed in visited_edges:
            continue
        ring = retopo_hardsurface._trace_quad_ring(seed)
        if not ring:
            continue
        for e in ring:
            visited_edges.add(e)
        circ = retopo_hardsurface._is_circular_edge_loop(ring)
        if circ is None:
            continue
        n_segs = len(ring)
        if n_segs <= tgt or n_segs - tgt < 2:
            continue

        keep_indices = {int(round(k * n_segs / tgt)) % n_segs for k in range(tgt)}
        dissolve_set = set()
        for idx, rib in enumerate(ring):
            if idx in keep_indices:
                continue
            dissolve_set.add(rib)
            for end_vert in (rib.verts[0], rib.verts[1]):
                cur_v = end_vert
                cur_e = rib
                for _ in range(256):
                    nxt_e = _topo_opposite_edge_at_val4(cur_v, cur_e)
                    if nxt_e is None or nxt_e in dissolve_set:
                        break
                    dissolve_set.add(nxt_e)
                    cur_v = nxt_e.other_vert(cur_v)
                    cur_e = nxt_e

        valid_dissolve = [e for e in dissolve_set if e.is_valid]
        if valid_dissolve:
            bmesh.ops.dissolve_edges(bm, edges=valid_dissolve, use_verts=True, use_face_split=False)
            cylinders_stepped += 1
            edges_dissolved += len(valid_dissolve)

    if edges_dissolved or cap_edges:
        bm.normal_update()
        # Re-fill convex even-sided cap n-gons (<= 24 verts) cleanly with parallel quad strips
        # (100% quads, 0 slivers, 0 star poles, 0 interior flat waste).
        ng_faces = [f for f in bm.faces if f.is_valid and len(f.verts) > 4]
        for nf_f in ng_faces:
            if not nf_f.is_valid or len(nf_f.verts) <= 4:
                continue
            vs = list(nf_f.verts)
            m_v = len(vs)
            if 6 <= m_v <= 24 and m_v % 2 == 0 and _is_convex_planar_poly(vs, nf_f.normal):
                mat_i = nf_f.material_index
                sm_i = nf_f.smooth
                new_polys = [(vs[m_v - 1], vs[0], vs[1], vs[2])]
                for t in range(1, m_v // 2 - 2):
                    new_polys.append((vs[m_v - t], vs[t + 1], vs[t + 2], vs[m_v - t - 1]))
                t_last = m_v // 2 - 2
                if t_last >= 1:
                    new_polys.append((vs[m_v - t_last], vs[t_last + 1], vs[t_last + 2], vs[t_last + 3]))
                bmesh.ops.delete(bm, geom=[nf_f], context="FACES_ONLY")
                for qp in new_polys:
                    try:
                        fnew = bm.faces.new(qp)
                        fnew.material_index = mat_i
                        fnew.smooth = sm_i
                    except ValueError:
                        pass

        bm.normal_update()
        diag = max(obj.dimensions.length, 1e-4)
        retopo_hardsurface._fix_ngons_and_slivers(bm, angle_deg=1.0, min_edge=min(1e-5, diag * 1e-4))
        retopo_hardsurface._mark_sharp_and_seams(bm, sharp_deg=sharp_deg)

        # Quality guard: verify stepping didn't introduce slivers, star poles, n-gons, or low quad rate.
        bm.verts.index_update()
        v_chk = np.array([tuple(v.co) for v in bm.verts], dtype=np.float64)
        p_chk = [tuple(v.index for v in f.verts) for f in bm.faces]
        t_chk, ow_chk = topo_audit._fan_polys(p_chk)
        ar_chk = topo_audit.face_arity_stats(p_chk)
        sl_chk = topo_audit.sliver_triangles(v_chk, t_chk)
        gq_chk = topo_audit._good_quad_polys(v_chk, p_chk)
        bad_sl = sum(1 for i in np.flatnonzero(sl_chk["mask"]) if int(ow_chk[i]) not in gq_chk)
        sl_share = bad_sl / max(len(t_chk), 1)
        po_chk = topo_audit.pole_valence(v_chk, p_chk)
        if ar_chk["ngons"] == 0 and sl_share <= 0.005 and po_chk["star_pole_rate"] <= 0.02 and ar_chk["quad_rate"] >= 0.78:
            bm.to_mesh(obj.data)
            obj.data.update()
        else:
            cylinders_stepped = 0
            edges_dissolved = 0
    bm.free()
    return {"cylinders_stepped": cylinders_stepped, "edges_dissolved": edges_dissolved}


def harmonize_assembly(
    objs,
    unit_scale: str | float | None = "studs",
    tier: str = "hero",
    align_chamfers: bool = True,
    mm_per_unit: float | None = None,
    sharp_deg: float = 30.0,
) -> dict[str, Any]:
    """Harmonize cylinder segment rhythm and bevel consistency across a multi-part Blender assembly.

    Args:
        objs: Iterable of Blender mesh objects.
        unit_scale: Physical unit scale (``"studs"``, ``"meters"``, ``"cm"``, ``"mm"``, or float).
        tier: Quality tier (``"aaa"``, ``"hero"``, ``"prop"``, ``"low"``).
        align_chamfers: Whether to record & align chamfer/bevel rhythm metadata across mating parts.
        mm_per_unit: Optional explicit millimeter-per-unit override.
        sharp_deg: Sharp edge threshold in degrees.

    Returns:
        Structured harmony report dict including ``families_harmonized``,
        ``segment_variance_before``, ``segment_variance_after``, and
        ``bevel_consistency_score``.
    """
    import bpy  # noqa: PLC0415

    tier_key = _resolve_tier(tier)
    if unit_scale is None and mm_per_unit is None:
        scale_name, resolved_mm = unit_scale_mod.detect_blender_unit_scale(bpy.context.scene)
    else:
        resolved_mm = unit_scale_mod.resolve_mm_per_unit(unit_scale=unit_scale, mm_per_unit=mm_per_unit)
        scale_name = str(unit_scale) if isinstance(unit_scale, str) else "custom"

    mesh_objs = [o for o in (objs or []) if o is not None and getattr(o, "type", None) == "MESH"]
    if not mesh_objs:
        return {
            "unit_scale": scale_name,
            "mm_per_unit": resolved_mm,
            "tier": tier_key,
            "total_objects": 0,
            "families_detected": 0,
            "families_harmonized": 0,
            "objects_stepped": 0,
            "edges_dissolved": 0,
            "segment_variance_before": 0.0,
            "segment_variance_after": 0.0,
            "bevel_consistency_score": 1.0,
            "bevel_families_checked": 0,
            "families": {},
            "plan": {},
        }

    obj_by_name = {o.name: o for o in mesh_objs}
    before_metrics = [_detect_object_cylinders_and_bevels(o, mm_per_unit=resolved_mm) for o in mesh_objs]
    classified = classify_assembly_families(before_metrics)
    plan = plan_harmonized_segments(classified, tier=tier_key)

    objects_stepped = 0
    total_edges_dissolved = 0
    harmonized_fids: set[str] = set()

    for name, tgt_info in plan["part_targets"].items():
        obj = obj_by_name.get(name)
        if obj is None or obj.data.users != 1:
            continue
        tgt_segs = tgt_info.get("target_segments")
        if tgt_segs is not None and int(tgt_segs) >= 6:
            res = _step_object_cylinder_to_target(obj, target_segs=int(tgt_segs), sharp_deg=sharp_deg)
            if res["cylinders_stepped"] > 0:
                objects_stepped += 1
                total_edges_dissolved += res["edges_dissolved"]
                harmonized_fids.add(tgt_info["family_id"])
        if align_chamfers and tgt_info.get("target_bevel_mm") is not None:
            obj["parallax_harmony_family"] = str(tgt_info["family_id"])
            obj["parallax_target_bevel_mm"] = float(tgt_info["target_bevel_mm"])

    # Re-measure cylindrical segments & bevel widths after harmonization
    after_segs_by_family: dict[str, list[int]] = {}
    after_bevels_by_family: dict[str, list[float]] = {}
    for o in mesh_objs:
        fid = classified["part_to_family"].get(o.name)
        if not fid:
            continue
        m_after = _detect_object_cylinders_and_bevels(o, mm_per_unit=resolved_mm)
        if m_after["cylinder_segments"] is not None:
            after_segs_by_family.setdefault(fid, []).append(int(m_after["cylinder_segments"]))
        if m_after["bevel_width_mm"] is not None:
            after_bevels_by_family.setdefault(fid, []).append(float(m_after["bevel_width_mm"]))

    var_after_w = 0.0
    var_after_tot = 0.0
    for fid, segs in after_segs_by_family.items():
        if len(segs) >= 2:
            w = float(len(segs))
            var_after_w += _within_family_variance(segs) * w
            var_after_tot += w
            if _within_family_variance(segs) == 0.0:
                harmonized_fids.add(fid)

    var_after = round(var_after_w / var_after_tot, 4) if var_after_tot > 0.0 else 0.0
    bevel_score = compute_bevel_consistency_score(after_bevels_by_family)
    bevel_fams_checked = sum(1 for ws in after_bevels_by_family.values() if len(ws) >= 2)

    return {
        "unit_scale": scale_name,
        "mm_per_unit": resolved_mm,
        "tier": tier_key,
        "total_objects": len(mesh_objs),
        "families_detected": classified["total_families"],
        "multi_member_families": classified["multi_member_families"],
        "families_harmonized": len(harmonized_fids),
        "objects_stepped": objects_stepped,
        "edges_dissolved": total_edges_dissolved,
        "segment_variance_before": plan["segment_variance_before"],
        "segment_variance_after": var_after,
        "bevel_consistency_score": bevel_score,
        "bevel_families_checked": bevel_fams_checked,
        "archetype_counts": classified["archetype_counts"],
        "families": classified["families"],
        "plan": plan,
    }
