"""design_decompose.py — 3D Maquette Part-Graph Decomposition & Brief Generator (Phase 4.3).

Pure-Python + optional Blender geometry analyzer that decomposes a 3D volumetric maquette (or part
list) into a structured Part-Graph Manifest JSON + Markdown design brief stub:

  - Per-part bounding boxes in millimetres (`min_mm`, `max_mm`, `size_mm`, `center_mm`, volume, area)
  - Global symmetry axis detection (`"X"`, `"Y"`, `"Z"`, or `None`) + centered & mirrored L/R pairs
  - Automatic modeling route recommendation (`"cad"`, `"subd"`, `"organic"`, or `"cards"`)
  - Pairwise mating contact graph (touching / seated / penetrating / near-clearance pairs + contact
    axis + overlap area + disconnected/floating part detection)
  - Hero texel-density priority weights strictly bounded in `[0.5, 3.0]`

Runs 100% locally on CPU without Blender when given a part list or `maquette.py` spec, and also
accepts live Blender mesh objects via `decompose_blender_objects(...)`.
"""

import json
import math
import os
import re
import sys

import numpy as np

_HERE = os.path.dirname(os.path.abspath(__file__))
_KIT = os.path.abspath(os.path.join(_HERE, ".."))
_GEN_DIR = os.path.join(_KIT, "gen")
if _GEN_DIR not in sys.path:
    sys.path.insert(0, _GEN_DIR)

MM_PER_STUD = 280.0
_UNIT_TO_MM = {
    "mm": 1.0,
    "cm": 10.0,
    "m": 1000.0,
    "meter": 1000.0,
    "meters": 1000.0,
    "stud": MM_PER_STUD,
    "studs": MM_PER_STUD,
}

VALID_ROUTES = ("cad", "subd", "organic", "cards")
MIN_TEXEL_WEIGHT = 0.5
MAX_TEXEL_WEIGHT = 3.0

_CARDS_KEYWORDS = ("leaf", "leaves", "foliage", "hair", "feather", "fringe", "card", "fin", "blade_thin", "tuft", "lash", "fur", "ribbon", "cloth_strip")
_ORGANIC_KEYWORDS = ("sculpt", "organic", "creature", "head", "bust", "face", "skin", "muscle", "horn", "bone", "rock", "boulder", "bark", "cloth", "cape", "drape", "terrain", "moss", "flesh")
_SUBD_KEYWORDS = ("hull", "fuselage", "canopy", "dome", "helmet", "pauldron", "armor", "armour", "visor", "grip", "stock", "fairing", "cowling", "nacelle", "pod", "shell", "carapace", "seat", "saddle", "fender", "hood")
_CAD_KEYWORDS = ("chassis", "frame", "bracket", "rail", "barrel", "receiver", "plate", "bolt", "screw", "nut", "pcb", "board", "housing", "gimbal", "pylon", "strut", "skid", "nozzle", "flange", "gear", "axle", "piston", "mount", "heatsink", "crate", "beam")


def _unit_to_mm(unit_scale):
    if isinstance(unit_scale, (int, float)) and not isinstance(unit_scale, bool):
        val = float(unit_scale)
        if val <= 0.0:
            raise ValueError(f"unit_scale must be > 0, got {unit_scale!r}")
        return val
    key = str(unit_scale or "mm").strip().lower()
    if key not in _UNIT_TO_MM:
        raise ValueError(f"Unknown unit_scale={unit_scale!r}")
    return _UNIT_TO_MM[key]


def _aabb_from_part(part, scale_to_mm=1.0):
    """Extract `(min_mm, max_mm)` 3D numpy arrays from a part dictionary."""
    if "bbox_min_mm" in part and "bbox_max_mm" in part:
        lo = np.asarray(part["bbox_min_mm"], dtype=np.float64)
        hi = np.asarray(part["bbox_max_mm"], dtype=np.float64)
        return np.minimum(lo, hi), np.maximum(lo, hi)

    if "bbox_min" in part and "bbox_max" in part:
        lo = np.asarray(part["bbox_min"], dtype=np.float64) * scale_to_mm
        hi = np.asarray(part["bbox_max"], dtype=np.float64) * scale_to_mm
        return np.minimum(lo, hi), np.maximum(lo, hi)

    if "verts" in part and len(part["verts"]):
        v = np.asarray(part["verts"], dtype=np.float64).reshape(-1, 3) * scale_to_mm
        return v.min(axis=0), v.max(axis=0)

    if "location_mm" in part and "size_mm" in part:
        c = np.asarray(part["location_mm"], dtype=np.float64)
        sz = np.asarray(part["size_mm"], dtype=np.float64)
    else:
        c = np.asarray(part.get("location", [0.0, 0.0, 0.0]), dtype=np.float64) * scale_to_mm
        sz = np.asarray(part.get("size", [50.0, 50.0, 50.0]), dtype=np.float64) * scale_to_mm

    # Account for optional Euler rotation when estimating oriented box AABB.
    rot_deg = part.get("rotation_deg")
    if rot_deg and any(abs(float(a)) > 1e-4 for a in rot_deg):
        rx, ry, rz = (math.radians(float(a)) for a in rot_deg)
        cx, sx = math.cos(rx), math.sin(rx)
        cy, sy = math.cos(ry), math.sin(ry)
        cz, sz_r = math.cos(rz), math.sin(rz)
        mx = np.array([[1, 0, 0], [0, cx, -sx], [0, sx, cx]], dtype=np.float64)
        my = np.array([[cy, 0, sy], [0, 1, 0], [-sy, 0, cy]], dtype=np.float64)
        mz = np.array([[cz, -sz_r, 0], [sz_r, cz, 0], [0, 0, 1]], dtype=np.float64)
        rm = mz @ my @ mx
        half = 0.5 * sz
        ext = np.abs(rm) @ half
        return c - ext, c + ext

    half = 0.5 * sz
    return c - half, c + half


def _surface_area_and_volume(size_mm, primitive="box"):
    dx, dy, dz = (max(float(v), 1e-4) for v in size_mm)
    prim = str(primitive or "box").lower()
    if prim in ("sphere", "ellipsoid"):
        vol = (math.pi / 6.0) * dx * dy * dz
        # Knud Thomsen approximation for ellipsoid surface area
        a, b, c = 0.5 * dx, 0.5 * dy, 0.5 * dz
        p = 1.6075
        area = 4.0 * math.pi * (((a ** p * b ** p + a ** p * c ** p + b ** p * c ** p) / 3.0) ** (1.0 / p))
        return area, vol
    if prim in ("cylinder", "capsule"):
        r = 0.25 * (dx + dy)
        h = dz
        vol = math.pi * r * r * h
        area = 2.0 * math.pi * r * (r + h)
        return area, vol
    # Box-equivalent fallback
    vol = dx * dy * dz
    area = 2.0 * (dx * dy + dy * dz + dz * dx)
    return area, vol


def recommend_route(part_record):
    """Recommend modeling route (`"cad"`, `"subd"`, `"organic"`, or `"cards"`) with explanation."""
    hint = str(part_record.get("route_hint") or "").strip().lower()
    if hint in VALID_ROUTES:
        return hint, 1.0, f"explicit route_hint='{hint}'"

    name_l = str(part_record.get("name", "")).lower()
    mat_l = str(part_record.get("material", "")).lower()
    role_l = str(part_record.get("role", "")).lower()
    prim = str(part_record.get("primitive", "box")).lower()
    tokens = f"{name_l} {mat_l} {role_l}"

    sx, sy, sz = part_record["size_mm"]
    dims = sorted([max(float(sx), 1e-4), max(float(sy), 1e-4), max(float(sz), 1e-4)])
    min_dim, mid_dim, max_dim = dims[0], dims[1], dims[2]
    thinness = min_dim / max(max_dim, 1e-4)
    planar_ratio = part_record.get("planar_face_ratio")
    smooth_curved_ratio = part_record.get("smooth_curved_edge_ratio")
    curvature_var = part_record.get("curvature_variance")

    # 1. Alpha-card / ultra-thin strip detection
    if prim in ("card", "fin") or role_l == "foliage" or any(k in tokens for k in _CARDS_KEYWORDS):
        if thinness < 0.08 or min_dim <= 4.5 or prim in ("card", "fin") or role_l == "foliage":
            return "cards", 0.92, f"thin alpha/fin sheet (min_dim={min_dim:.1f}mm, thinness={thinness:.3f}, prim={prim})"
    if min_dim <= 3.5 and thinness < 0.04 and mid_dim >= 15.0:
        return "cards", 0.85, f"ultra-thin sheet geometry ({min_dim:.1f}mm thick vs {max_dim:.1f}mm span)"

    # 2. Organic sculpt/retopo detection
    if prim in ("sculpt", "organic", "metaball") or role_l == "organic" or any(k in tokens for k in _ORGANIC_KEYWORDS):
        return "organic", 0.90, f"organic form cue ({prim}/{name_l})"
    if smooth_curved_ratio is not None and curvature_var is not None:
        if float(smooth_curved_ratio) > 0.60 and float(curvature_var) > 0.35 and prim not in ("box", "cylinder", "cone", "lathe"):
            return "organic", 0.82, f"high irregular curvature (curved={smooth_curved_ratio:.2f}, curv_var={curvature_var:.2f})"

    # 3. Compound-curved SubD detection
    if prim in ("subd_box", "loft", "sphere", "ellipsoid", "capsule") or any(k in tokens for k in _SUBD_KEYWORDS):
        # Small optical/mechanical cylinders stay CAD unless named as compound shell
        if not (prim in ("cylinder", "cone", "box") and any(k in tokens for k in _CAD_KEYWORDS)):
            return "subd", 0.88, f"compound-curved shell/fairing ({prim}, name='{name_l}')"

    # 4. Precision CAD / hard-surface mechanical detection
    if prim in ("box", "cylinder", "cone", "lathe") or any(k in tokens for k in _CAD_KEYWORDS):
        return "cad", 0.90, f"prismatic/cylindrical mechanical volume ({prim})"

    if smooth_curved_ratio is not None and float(smooth_curved_ratio) > 0.45:
        return "subd", 0.78, f"predominantly smooth curved surface (smooth_curved_ratio={smooth_curved_ratio:.2f})"
    if planar_ratio is not None and float(planar_ratio) < 0.25 and (smooth_curved_ratio is None or float(smooth_curved_ratio) > 0.35):
        return "subd", 0.75, f"curved mesh geometry (planar_ratio={planar_ratio:.2f})"

    return "cad", 0.70, "default hard-surface CAD route"


def detect_symmetry(part_records, tol_mm=3.0):
    """Detect global symmetry axis (`"X"`, `"Y"`, `"Z"`, or `None`) across decomposed parts.

    Matches both self-symmetric parts centered on the plane (`|center[ax]| <= tol_mm`) and mirrored
    L/R part pairs (`center_a[ax] ~= -center_b[ax]`, matching off-axis coordinates and sizes).
    """
    if not part_records:
        return {"axis": None, "score": 0.0, "centered_parts": [], "mirrored_pairs": []}

    # Compute global centroid per axis to allow symmetry around X=0 (preferred) or global center.
    axes = (("X", 0), ("Y", 1), ("Z", 2))
    best = {"axis": None, "score": 0.0, "centered_parts": [], "mirrored_pairs": []}

    n = len(part_records)
    for ax_name, ax_i in axes:
        used = set()
        centered = []
        pairs = []
        other_axes = [k for k in range(3) if k != ax_i]

        # 1. Self-symmetric parts straddling plane=0
        for idx, p in enumerate(part_records):
            c = p["center_mm"]
            if abs(c[ax_i]) <= float(tol_mm):
                centered.append(p["name"])
                used.add(idx)

        # 2. Mirrored L/R pairs across plane=0
        for i in range(n):
            if i in used:
                continue
            pi = part_records[i]
            ci = pi["center_mm"]
            si = pi["size_mm"]
            best_j = None
            best_err = float("inf")
            for j in range(i + 1, n):
                if j in used:
                    continue
                pj = part_records[j]
                cj = pj["center_mm"]
                sj = pj["size_mm"]
                # Mirrored axis coord sums to ~0; other coords match; sizes match.
                err_ax = abs(ci[ax_i] + cj[ax_i])
                err_off = max(abs(ci[k] - cj[k]) for k in other_axes)
                err_sz = max(abs(si[k] - sj[k]) for k in range(3))
                err = max(err_ax, err_off, err_sz)
                if err <= float(tol_mm) and err < best_err:
                    best_err = err
                    best_j = j
            if best_j is not None:
                used.add(i)
                used.add(best_j)
                pairs.append([pi["name"], part_records[best_j]["name"]])

        # Favor axes that actually have mirrored pairs or high coverage; weight X slightly on ties
        # because bilateral X symmetry is the 3D pipeline convention.
        coverage = len(used) / float(n)
        tie_bias = 0.015 if ax_name == "X" else (0.005 if ax_name == "Y" else 0.0)
        pair_bonus = 0.05 if pairs else 0.0
        rank = coverage + pair_bonus + tie_bias

        best_rank = best["score"] + (0.05 if best["mirrored_pairs"] else 0.0) + (0.015 if best["axis"] == "X" else 0.0)
        if coverage >= 0.70 and rank > best_rank:
            best = {
                "axis": ax_name,
                "score": round(float(coverage), 4),
                "centered_parts": sorted(centered),
                "mirrored_pairs": pairs,
            }

    return best


def _pairwise_aabb_contact(lo_a, hi_a, lo_b, hi_b):
    """Compute signed AABB clearance (mm), dominant contact axis, and projected contact area (mm^2)."""
    # Per-axis signed gap: >0 separated, <=0 overlapping along that axis.
    gaps = np.maximum(lo_b - hi_a, lo_a - hi_b)
    overlaps = np.minimum(hi_a, hi_b) - np.maximum(lo_a, lo_b)

    if np.all(gaps <= 0.0):
        # Overlapping / penetrating or flush-touching
        # Shallowest penetration axis is the mating normal axis.
        ax_i = int(np.argmax(gaps))  # least negative gap = smallest overlap depth
        signed_clearance = float(gaps[ax_i])  # <= 0
        other = [k for k in range(3) if k != ax_i]
        area = max(0.0, float(overlaps[other[0]])) * max(0.0, float(overlaps[other[1]]))
        return signed_clearance, ("X", "Y", "Z")[ax_i], area

    # Separated on >= 1 axis: Euclidean gap distance
    pos_gaps = np.maximum(gaps, 0.0)
    dist = float(np.linalg.norm(pos_gaps))
    ax_i = int(np.argmax(pos_gaps))
    other = [k for k in range(3) if k != ax_i]
    area = max(0.0, float(overlaps[other[0]])) * max(0.0, float(overlaps[other[1]]))
    return dist, ("X", "Y", "Z")[ax_i], area


def build_mating_graph(part_records, touch_tol_mm=2.0, near_tol_mm=8.0):
    """Build pairwise mating contact graph (touching/seated/penetrating/near_clearance) + connectivity."""
    edges = []
    adj = {p["name"]: [] for p in part_records}
    n = len(part_records)

    for i in range(n):
        pa = part_records[i]
        lo_a = np.asarray(pa["bbox_min_mm"], dtype=np.float64)
        hi_a = np.asarray(pa["bbox_max_mm"], dtype=np.float64)
        for j in range(i + 1, n):
            pb = part_records[j]
            lo_b = np.asarray(pb["bbox_min_mm"], dtype=np.float64)
            hi_b = np.asarray(pb["bbox_max_mm"], dtype=np.float64)

            clearance, axis, overlap_area = _pairwise_aabb_contact(lo_a, hi_a, lo_b, hi_b)
            if clearance > float(near_tol_mm):
                continue

            if clearance < -float(touch_tol_mm):
                relation = "seated" if overlap_area > 0.0 else "penetrating"
            elif clearance <= float(touch_tol_mm):
                relation = "touching"
            else:
                relation = "near_clearance"

            edge = {
                "part_a": pa["name"],
                "part_b": pb["name"],
                "relation": relation,
                "clearance_mm": round(float(clearance), 3),
                "contact_axis": axis,
                "overlap_area_mm2": round(float(overlap_area), 2),
            }
            edges.append(edge)
            if relation in ("touching", "seated", "penetrating"):
                adj[pa["name"]].append(pb["name"])
                adj[pb["name"]].append(pa["name"])

    # Connected components over physically mating parts
    visited = set()
    components = []
    for p in part_records:
        nm = p["name"]
        if nm in visited:
            continue
        comp = []
        stack = [nm]
        visited.add(nm)
        while stack:
            cur = stack.pop()
            comp.append(cur)
            for nb in adj[cur]:
                if nb not in visited:
                    visited.add(nb)
                    stack.append(nb)
        components.append(sorted(comp))

    components.sort(key=len, reverse=True)
    disconnected = [nm for comp in components[1:] for nm in comp] if len(components) > 1 else []
    return {
        "edges": edges,
        "component_count": len(components),
        "components": components,
        "disconnected_parts": disconnected,
    }


def compute_texel_weights(part_records, global_min_mm, global_max_mm):
    """Assign hero texel-density priority weights strictly within `[0.5, 3.0]` per part."""
    if not part_records:
        return {}

    areas = np.array([max(float(p["surface_area_mm2"]), 1.0) for p in part_records], dtype=np.float64)
    median_area = float(np.median(areas))
    g_lo = np.asarray(global_min_mm, dtype=np.float64)
    g_hi = np.asarray(global_max_mm, dtype=np.float64)
    g_span = np.maximum(g_hi - g_lo, 1e-3)

    weights = {}
    for p in part_records:
        role = str(p.get("role", "structural")).lower()
        name_l = str(p["name"]).lower()
        route = p.get("route", "cad")
        area = max(float(p["surface_area_mm2"]), 1.0)
        c = np.asarray(p["center_mm"], dtype=np.float64)

        # Base weight by semantic role
        if role in ("hero", "focal", "face", "optic"):
            w = 1.85
        elif role in ("detail", "trim", "control"):
            w = 1.65
        elif role in ("internal", "occluded", "underside", "hidden"):
            w = 0.60
        elif role == "foliage":
            w = 1.25
        else:
            w = 1.05

        # Keyword refinements (hero lenses/visors/faces get extra resolution; skids/underside lower)
        if any(k in name_l for k in ("optic", "lens", "visor", "face", "head", "cockpit", "emblem", "sight", "screen", "gauge")):
            w += 0.65
        elif any(k in name_l for k in ("skid", "sole", "underside", "bottom", "bracket_inner", "core")):
            w -= 0.35

        # Small focal parts need higher texel density so tiny details/chamfers stay crisp;
        # huge bulk surfaces stay closer to baseline.
        area_ratio = area / max(median_area, 1.0)
        if area_ratio < 0.35 and role in ("hero", "detail", "focal"):
            w += 0.35
        elif area_ratio > 2.5 and role not in ("hero", "focal"):
            w -= 0.15

        # Front/upper exposure boost (z_norm high or front-facing -Y)
        z_norm = float((c[2] - g_lo[2]) / g_span[2])
        if z_norm < 0.15 and role == "structural":
            w -= 0.20
        elif z_norm > 0.65 and role == "hero":
            w += 0.15

        if route == "cards":
            w = max(w, 1.20)

        w = max(MIN_TEXEL_WEIGHT, min(MAX_TEXEL_WEIGHT, w))
        weights[p["name"]] = round(float(w), 3)

    return weights


def decompose_parts(parts, name="asset", unit_scale="mm", touch_tol_mm=2.0, near_tol_mm=8.0, sym_tol_mm=3.0):
    """Decompose a list of part dicts into a structured Part-Graph Manifest."""
    scale_to_mm = _unit_to_mm(unit_scale)
    records = []

    for idx, raw in enumerate(parts):
        pname = str(raw.get("name") or f"part_{idx:02d}")
        lo, hi = _aabb_from_part(raw, scale_to_mm=scale_to_mm)
        sz = hi - lo
        center = 0.5 * (lo + hi)
        prim = str(raw.get("primitive", "box")).lower()
        area_mm2, vol_mm3 = _surface_area_and_volume(sz, primitive=prim)

        rec = {
            "name": pname,
            "primitive": prim,
            "material": str(raw.get("material", "default")),
            "role": str(raw.get("role", "structural")),
            "route_hint": raw.get("route_hint"),
            "bbox_min_mm": [round(float(v), 3) for v in lo],
            "bbox_max_mm": [round(float(v), 3) for v in hi],
            "size_mm": [round(float(v), 3) for v in sz],
            "center_mm": [round(float(v), 3) for v in center],
            "surface_area_mm2": round(float(area_mm2), 2),
            "volume_mm3": round(float(vol_mm3), 2),
        }
        if "planar_face_ratio" in raw:
            rec["planar_face_ratio"] = float(raw["planar_face_ratio"])
        if "smooth_curved_edge_ratio" in raw:
            rec["smooth_curved_edge_ratio"] = float(raw["smooth_curved_edge_ratio"])
        if "curvature_variance" in raw:
            rec["curvature_variance"] = float(raw["curvature_variance"])

        route, conf, reason = recommend_route(rec)
        rec["route"] = route
        rec["route_confidence"] = round(float(conf), 3)
        rec["route_reason"] = reason
        records.append(rec)

    if records:
        all_lo = np.min([r["bbox_min_mm"] for r in records], axis=0)
        all_hi = np.max([r["bbox_max_mm"] for r in records], axis=0)
        g_size = all_hi - all_lo
    else:
        all_lo = np.zeros(3)
        all_hi = np.zeros(3)
        g_size = np.zeros(3)

    sym = detect_symmetry(records, tol_mm=sym_tol_mm)
    mating = build_mating_graph(records, touch_tol_mm=touch_tol_mm, near_tol_mm=near_tol_mm)
    weights = compute_texel_weights(records, all_lo, all_hi)

    # Attach texel weights & contact count to each part record.
    contact_counts = {r["name"]: 0 for r in records}
    for e in mating["edges"]:
        if e["relation"] in ("touching", "seated", "penetrating"):
            contact_counts[e["part_a"]] += 1
            contact_counts[e["part_b"]] += 1

    route_counts = {r: 0 for r in VALID_ROUTES}
    for r in records:
        r["texel_weight"] = weights[r["name"]]
        r["contact_count"] = contact_counts[r["name"]]
        route_counts[r["route"]] = route_counts.get(r["route"], 0) + 1
        r.pop("route_hint", None)

    return {
        "schema": 1,
        "asset": str(name),
        "part_count": len(records),
        "global_bbox_mm": {
            "min": [round(float(v), 3) for v in all_lo],
            "max": [round(float(v), 3) for v in all_hi],
            "size": [round(float(v), 3) for v in g_size],
        },
        "symmetry": sym,
        "route_summary": route_counts,
        "parts": records,
        "mating_graph": mating["edges"],
        "connectivity": {
            "component_count": mating["component_count"],
            "components": mating["components"],
            "disconnected_parts": mating["disconnected_parts"],
        },
    }


def decompose_maquette_spec(spec, touch_tol_mm=2.0, near_tol_mm=8.0, sym_tol_mm=3.0):
    """Expand a `maquette.py` declarative spec (resolving symmetry) and decompose into a Part-Graph."""
    import maquette as MQ  # noqa: PLC0415

    expanded = MQ.expand_spec_parts(spec)
    return decompose_parts(
        expanded,
        name=spec.get("name", "maquette"),
        unit_scale="mm",
        touch_tol_mm=touch_tol_mm,
        near_tol_mm=near_tol_mm,
        sym_tol_mm=sym_tol_mm,
    )


def decompose_blender_objects(objects, name="asset", unit_scale="mm", touch_tol_mm=2.0, near_tol_mm=8.0, sym_tol_mm=3.0):
    """Extract live world-space geometry metrics from Blender mesh objects and decompose."""
    import bmesh  # noqa: PLC0415
    from mathutils import Vector  # noqa: PLC0415

    scale_to_mm = _unit_to_mm(unit_scale)
    parts = []
    for o in objects:
        if o is None or o.type != "MESH":
            continue
        mw = o.matrix_world
        bm = bmesh.new()
        bm.from_mesh(o.data)
        bmesh.ops.transform(bm, matrix=mw, verts=bm.verts)
        bm.normal_update()

        if not len(bm.verts):
            bm.free()
            continue

        pts = np.array([tuple(v.co) for v in bm.verts], dtype=np.float64) * scale_to_mm
        lo = pts.min(axis=0)
        hi = pts.max(axis=0)

        # Estimate planar face ratio & dihedral curvature variance for automatic route detection.
        angles = [
            e.calc_face_angle(0.0)
            for e in bm.edges
            if len(e.link_faces) == 2
        ]
        if angles:
            ang_arr = np.asarray(angles, dtype=np.float64)
            planar_ratio = float(np.mean(ang_arr < math.radians(3.0)))
            smooth_curved_ratio = float(np.mean((ang_arr >= math.radians(3.0)) & (ang_arr < math.radians(28.0))))
            curv_var = float(np.std(ang_arr))
        else:
            planar_ratio = 1.0
            smooth_curved_ratio = 0.0
            curv_var = 0.0
        bm.free()

        parts.append(
            {
                "name": o.name,
                "primitive": str(o.get("maquette_primitive", "mesh")),
                "material": str(o.get("maquette_material", "default")),
                "role": str(o.get("maquette_role", "structural")),
                "route_hint": o.get("maquette_route_hint"),
                "bbox_min_mm": lo.tolist(),
                "bbox_max_mm": hi.tolist(),
                "planar_face_ratio": planar_ratio,
                "smooth_curved_edge_ratio": smooth_curved_ratio,
                "curvature_variance": curv_var,
            }
        )

    return decompose_parts(
        parts,
        name=name,
        unit_scale="mm",
        touch_tol_mm=touch_tol_mm,
        near_tol_mm=near_tol_mm,
        sym_tol_mm=sym_tol_mm,
    )


def render_brief_markdown(manifest):
    """Render a clean Markdown design brief stub from a Part-Graph Manifest dict."""
    g = manifest["global_bbox_mm"]["size"]
    sym = manifest["symmetry"]
    lines = [
        f"# {manifest['asset']} — Part-Graph Production Brief",
        "",
        "## Global Envelope & Symmetry",
        f"- **Overall Size (mm):** `{g[0]:.1f} W x {g[1]:.1f} D x {g[2]:.1f} H`",
        f"- **Parts:** `{manifest['part_count']}`",
        f"- **Symmetry Axis:** `{sym['axis'] or 'None'}` (coherence `{sym['score']:.0%}`, mirrored pairs: `{len(sym['mirrored_pairs'])}`)",
        "- **Route Split:** " + ", ".join(f"`{k}`={v}" for k, v in manifest["route_summary"].items() if v > 0),
        "",
        "## Part Table & Route Recommendations",
        "| Part | Size (mm) | Route | Texel Weight | Material | Contacts | Rationale |",
        "|---|---|---|---:|---|---:|---|",
    ]
    for p in manifest["parts"]:
        sz = p["size_mm"]
        lines.append(
            f"| `{p['name']}` | {sz[0]:.0f}x{sz[1]:.0f}x{sz[2]:.0f} | **{p['route']}** "
            f"| {p['texel_weight']:.2f}x | `{p['material']}` | {p['contact_count']} | {p['route_reason']} |"
        )

    lines.extend(["", "## Mating Contact Graph"])
    if manifest["mating_graph"]:
        lines.append("| Part A | Part B | Relation | Clearance (mm) | Axis | Overlap Area (mm^2) |")
        lines.append("|---|---|---|---:|---|---:|")
        for e in manifest["mating_graph"]:
            lines.append(
                f"| `{e['part_a']}` | `{e['part_b']}` | {e['relation']} | {e['clearance_mm']:.2f} "
                f"| {e['contact_axis']} | {e['overlap_area_mm2']:.1f} |"
            )
    else:
        lines.append("- No mating contacts detected.")

    disc = manifest["connectivity"]["disconnected_parts"]
    if disc:
        lines.extend(["", "## Warnings", f"- Disconnected / floating parts: {', '.join(f'`{d}`' for d in disc)}"])

    lines.append("")
    return "\n".join(lines)


def write_manifest_and_brief(manifest, out_dir, stem=None):
    """Write `<stem>_part_graph.json` and `<stem>_brief.md` into `out_dir`."""
    os.makedirs(out_dir, exist_ok=True)
    safe_stem = re.sub(r"[^a-zA-Z0-9_-]+", "_", str(stem or manifest.get("asset", "asset"))).strip("_") or "asset"
    json_path = os.path.join(out_dir, f"{safe_stem}_part_graph.json")
    md_path = os.path.join(out_dir, f"{safe_stem}_brief.md")

    with open(json_path, "w", encoding="utf-8") as fh:
        json.dump(manifest, fh, indent=2)
    with open(md_path, "w", encoding="utf-8") as fh:
        fh.write(render_brief_markdown(manifest))

    return {"manifest_json": os.path.abspath(json_path), "brief_md": os.path.abspath(md_path)}


def main(argv=None):
    """Pure-Python CLI to decompose a maquette spec JSON (or sample spec) into JSON + Markdown."""
    args = list(sys.argv[1:] if argv is None else argv)
    spec_path = None
    out_dir = os.path.join(os.getcwd(), "build", "decompose_out")
    i = 0
    while i < len(args):
        if args[i] == "--spec" and i + 1 < len(args):
            spec_path = args[i + 1]
            i += 2
        elif args[i] == "--out" and i + 1 < len(args):
            out_dir = args[i + 1]
            i += 2
        else:
            i += 1

    if spec_path and os.path.isfile(spec_path):
        with open(spec_path, encoding="utf-8") as fh:
            spec = json.load(fh)
    else:
        import maquette as MQ  # noqa: PLC0415

        spec = MQ.sample_maquette_spec()

    manifest = decompose_maquette_spec(spec)
    paths = write_manifest_and_brief(manifest, out_dir)
    print(json.dumps({"schema": 1, "status": "pass", **paths, "part_count": manifest["part_count"]}))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
