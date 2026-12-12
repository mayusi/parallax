"""craft_audit.py — Anti-AI Visual Craft & Human Wireframe Rhythm Gate.

Complements ``topo_audit.py`` (mesh correctness) and ``rbx_critic.py`` (assembly
sanity) by measuring the craft signals that separate authentic human-modeled
AAA assets from procedural/AI-looking CG meshes:

  1. ``audit_human_wireframe_rhythm`` — jagged radial step-downs / irregular
     diagonal fan quads on flat/domed caps, abrupt adjacent-quad edge-length
     jumps (> 3.5x), unaligned collinear loop jogs on strips, and scattered
     isolated valence-3/5 pole noise vs clean deliberate redirects.
  2. ``audit_bevel_hierarchy`` — fraction of major mechanical sharp silhouettes
     carrying physical light-catching chamfers (0.2–4.0 mm) vs raw 90-degree
     razor CG knife-edges, plus multi-tier bevel hierarchy detection.
  3. ``audit_junction_craft`` — part-to-part contact analysis separating raw
     primitive-into-primitive clipping without collars/gaskets/seats from clean
     flush datum seating or 0.4–1.5 mm recessed shadow gaps.
  4. ``audit_surface_storytelling`` — multi-scale PBR spatial frequency richness
     detecting flat uniform CG plastic (roughness_std < 0.03, albedo_std < 0.02)
     AND uniform procedural noise static lacking macro-vs-micro contrast.
  5. ``audit_silhouette_massing`` — 32px thumbnail readability, Primary /
     Secondary / Tertiary contour frequency distribution, and 70/30 rest-area
     visual hierarchy ratio.
  6. ``audit_asset_craft`` — weighted composite ``craft_score`` (0..100), strict
     letter ``grade`` (A+..F), concise ``anti_ai_tells``, and ``actionable_fixes``.

Pure-NumPy core (importable without Blender for fast unit tests) with optional
Blender 5.2 extraction wrappers. CPU-only (Tier 0–1 safe), zero external deps
beyond NumPy.
"""

from __future__ import annotations

import math
import os
import re
import struct
import sys
import zlib
from collections import defaultdict

import numpy as np

_HERE = os.path.dirname(os.path.abspath(__file__))
if _HERE not in sys.path:
    sys.path.insert(0, _HERE)

import unit_scale as _unit_scale  # noqa: E402

# ---------------------------------------------------------------------------
# Constants & Grading Scale
# ---------------------------------------------------------------------------

EDGE_JUMP_RATIO_LIMIT = 3.5
LOOP_JOG_DEG_LIMIT = 15.0
RAZOR_DIHEDRAL_DEG = 55.0
SHARP_DIHEDRAL_DEG = 30.0
BEVEL_MIN_MM = 0.15
BEVEL_MAX_MM = 4.5
SHADOW_GAP_MIN_MM = 0.35
SHADOW_GAP_MAX_MM = 1.65
FLUSH_SEAT_MAX_MM = 0.40
RAW_CLIP_DEPTH_MM = 1.50

PROFILE_WEIGHTS = {
    "hardsurface": {
        "wireframe_rhythm": 0.25,
        "bevel_hierarchy": 0.25,
        "junction_craft": 0.20,
        "surface_storytelling": 0.15,
        "silhouette_massing": 0.15,
    },
    "organic": {
        "wireframe_rhythm": 0.35,
        "bevel_hierarchy": 0.05,
        "junction_craft": 0.15,
        "surface_storytelling": 0.20,
        "silhouette_massing": 0.25,
    },
    "deformable": {
        "wireframe_rhythm": 0.35,
        "bevel_hierarchy": 0.05,
        "junction_craft": 0.15,
        "surface_storytelling": 0.20,
        "silhouette_massing": 0.25,
    },
    "hybrid": {
        "wireframe_rhythm": 0.25,
        "bevel_hierarchy": 0.20,
        "junction_craft": 0.20,
        "surface_storytelling": 0.20,
        "silhouette_massing": 0.15,
    },
    "rig_fixture": {
        "wireframe_rhythm": 0.35,
        "bevel_hierarchy": 0.05,
        "junction_craft": 0.25,
        "surface_storytelling": 0.25,
        "silhouette_massing": 0.10,
    },
}

_MATING_NAME_HINTS = (
    "collar",
    "flange",
    "gasket",
    "seal",
    "seat",
    "bezel",
    "socket",
    "boss",
    "washer",
    "ring",
    "cuff",
    "mount",
    "bracket",
    "rim",
    "lug",
)


def score_to_grade(score: float) -> str:
    """Convert a numeric 0..100 score to an honest letter grade (A+ through F)."""
    s = float(score)
    if s >= 95.0:
        return "A+"
    if s >= 90.0:
        return "A"
    if s >= 86.0:
        return "A-"
    if s >= 82.0:
        return "B+"
    if s >= 77.0:
        return "B"
    if s >= 72.0:
        return "B-"
    if s >= 60.0:
        return "C"
    if s >= 45.0:
        return "D"
    return "F"


# ---------------------------------------------------------------------------
# Low-level Geometry Helpers (Pure NumPy)
# ---------------------------------------------------------------------------

def _norm_edge(u: int, v: int) -> tuple[int, int]:
    return (int(u), int(v)) if u <= v else (int(v), int(u))


def _poly_normal(pts: np.ndarray, poly) -> np.ndarray:
    p = pts[np.asarray(poly, dtype=np.int64)]
    c = p.mean(axis=0)
    nxt = np.roll(p, -1, axis=0)
    n = np.cross(p - c, nxt - c).sum(axis=0)
    ln = float(np.linalg.norm(n))
    if ln <= 1e-18:
        return np.zeros(3, dtype=np.float64)
    return n / ln


def _poly_area(pts: np.ndarray, poly) -> float:
    p = pts[np.asarray(poly, dtype=np.int64)]
    if len(p) < 3:
        return 0.0
    p0 = p[0]
    area = 0.0
    for k in range(1, len(p) - 1):
        area += 0.5 * float(np.linalg.norm(np.cross(p[k] - p0, p[k + 1] - p0)))
    return area


def _build_topology_tables(verts, faces, sharp_edges=None, sharp_deg=SHARP_DIHEDRAL_DEG):
    """Build face normals, edge-to-face adjacency, vertex adjacency, and sharp set."""
    pts = np.asarray(verts, dtype=np.float64).reshape(-1, 3)
    polys = [tuple(int(i) for i in f) for f in faces if len(f) >= 3]
    nf = len(polys)
    nv = len(pts)

    normals = np.zeros((nf, 3), dtype=np.float64)
    areas = np.zeros(nf, dtype=np.float64)
    edge_faces: dict[tuple[int, int], list[int]] = defaultdict(list)
    vert_faces: list[list[int]] = [[] for _ in range(nv)]
    vert_neighbors: list[set[int]] = [set() for _ in range(nv)]

    for fi, poly in enumerate(polys):
        normals[fi] = _poly_normal(pts, poly)
        areas[fi] = _poly_area(pts, poly)
        m = len(poly)
        for k in range(m):
            u, v = poly[k], poly[(k + 1) % m]
            ek = _norm_edge(u, v)
            edge_faces[ek].append(fi)
            vert_faces[u].append(fi)
            vert_neighbors[u].add(v)
            vert_neighbors[v].add(u)

    edge_dihedrals: dict[tuple[int, int], float] = {}
    inferred_sharp: set[tuple[int, int]] = set()
    if sharp_edges is not None:
        for e in sharp_edges:
            inferred_sharp.add(_norm_edge(int(e[0]), int(e[1])))

    for ek, fids in edge_faces.items():
        if len(fids) == 2:
            n0, n1 = normals[fids[0]], normals[fids[1]]
            l0, l1 = float(np.linalg.norm(n0)), float(np.linalg.norm(n1))
            if l0 > 0.5 and l1 > 0.5:
                cos_a = max(-1.0, min(1.0, float(np.dot(n0, n1))))
                ang = math.degrees(math.acos(cos_a))
            else:
                ang = 0.0
            edge_dihedrals[ek] = ang
            if sharp_edges is None and ang >= float(sharp_deg):
                inferred_sharp.add(ek)
        else:
            edge_dihedrals[ek] = 0.0

    return {
        "pts": pts,
        "polys": polys,
        "normals": normals,
        "areas": areas,
        "edge_faces": edge_faces,
        "edge_dihedrals": edge_dihedrals,
        "vert_faces": vert_faces,
        "vert_neighbors": vert_neighbors,
        "sharp_edges": inferred_sharp,
    }


def _quad_metrics(pts: np.ndarray, poly: tuple[int, ...]):
    """Compute edge lengths, interior corner angles, and diagonal ratio for a quad."""
    p = pts[np.asarray(poly, dtype=np.int64)]
    edges = np.array([p[(k + 1) % 4] - p[k] for k in range(4)], dtype=np.float64)
    lens = np.linalg.norm(edges, axis=1)
    angles = []
    for k in range(4):
        e_prev = p[(k - 1) % 4] - p[k]
        e_next = p[(k + 1) % 4] - p[k]
        lp = float(np.linalg.norm(e_prev))
        ln = float(np.linalg.norm(e_next))
        if lp <= 1e-12 or ln <= 1e-12:
            angles.append(0.0)
        else:
            c = max(-1.0, min(1.0, float(np.dot(e_prev / lp, e_next / ln))))
            angles.append(math.degrees(math.acos(c)))
    d0 = float(np.linalg.norm(p[2] - p[0]))
    d1 = float(np.linalg.norm(p[3] - p[1]))
    d_ratio = max(d0, d1) / max(min(d0, d1), 1e-12)
    return lens, angles, d_ratio


def _is_bevel_strip_quad(fi: int, topo: dict, mm_per_unit: float) -> tuple[bool, float, int]:
    """Check if quad `fi` acts as a narrow physical chamfer/bevel strip.

    Returns ``(is_bevel, width_mm, long_axis_pair)`` where ``long_axis_pair`` is
    0 if edges (0,2) are the long edges and (1,3) are the short bevel width, or
    1 if edges (1,3) are long and (0,2) are the short bevel width.
    """
    poly = topo["polys"][fi]
    if len(poly) != 4:
        return False, 0.0, -1
    pts = topo["pts"]
    lens, angles, _ = _quad_metrics(pts, poly)
    if min(lens) <= 1e-12:
        return False, 0.0, -1

    pair0 = 0.5 * (lens[0] + lens[2])
    pair1 = 0.5 * (lens[1] + lens[3])
    if pair0 <= pair1:
        short_len, long_len = pair0, pair1
        long_pair = 1
        long_edge_idxs = (1, 3)
    else:
        short_len, long_len = pair1, pair0
        long_pair = 0
        long_edge_idxs = (0, 2)

    width_mm = short_len * float(mm_per_unit)
    if width_mm < BEVEL_MIN_MM * 0.45 or width_mm > BEVEL_MAX_MM * 1.4:
        return False, width_mm, long_pair

    if min(angles) < 22.0 or max(angles) > 158.0:
        return False, width_mm, long_pair

    edge_faces = topo["edge_faces"]
    edge_dih = topo["edge_dihedrals"]
    normals = topo["normals"]
    areas = topo["areas"]

    flank_normals = []
    flank_bigger = False
    long_dihs = []
    for ei in long_edge_idxs:
        ek = _norm_edge(poly[ei], poly[(ei + 1) % 4])
        fids = edge_faces.get(ek, [])
        long_dihs.append(edge_dih.get(ek, 0.0))
        if len(fids) == 2:
            other = fids[0] if fids[1] == fi else fids[1]
            flank_normals.append(normals[other])
            if areas[other] > areas[fi] * 1.30:
                flank_bigger = True

    if len(flank_normals) < 2:
        return False, width_mm, long_pair

    cos_flank = max(-1.0, min(1.0, float(np.dot(flank_normals[0], flank_normals[1]))))
    flank_turn_deg = math.degrees(math.acos(cos_flank))

    max_long_dih = max(long_dihs) if long_dihs else 0.0
    min_long_dih = min(long_dihs) if long_dihs else 0.0
    if flank_turn_deg >= 20.0 and min_long_dih >= 8.0 and max_long_dih <= 72.0 and (flank_bigger or long_len >= short_len * 2.2):
        return True, width_mm, long_pair
    return False, width_mm, long_pair


def _detect_bevel_strip_set(topo: dict, mm_per_unit: float) -> dict[int, tuple[float, int]]:
    """Detect 1-segment, 2-segment, and multi-segment bevel strips on a mesh."""
    polys = topo["polys"]
    edge_faces = topo["edge_faces"]
    edge_dih = topo["edge_dihedrals"]
    normals = topo["normals"]
    pts = topo["pts"]

    found: dict[int, tuple[float, int]] = {}
    for fi, poly in enumerate(polys):
        if len(poly) != 4:
            continue
        ok, w_mm, lp = _is_bevel_strip_quad(fi, topo, mm_per_unit=mm_per_unit)
        if ok:
            found[fi] = (w_mm, lp)

    # Second pass: catch interior strips of 3+ segment bevel chains bordering Pass-1 bevel strips
    changed = True
    iters = 0
    while changed and iters < 3:
        changed = False
        iters += 1
        for fi, poly in enumerate(polys):
            if fi in found or len(poly) != 4:
                continue
            lens, angles, _ = _quad_metrics(pts, poly)
            if min(lens) <= 1e-12 or min(angles) < 22.0 or max(angles) > 158.0:
                continue
            pair0 = 0.5 * (lens[0] + lens[2])
            pair1 = 0.5 * (lens[1] + lens[3])
            if pair0 <= pair1:
                short_len, long_pair, long_idxs = pair0, 1, (1, 3)
            else:
                short_len, long_pair, long_idxs = pair1, 0, (0, 2)
            w_mm = short_len * float(mm_per_unit)
            if w_mm < BEVEL_MIN_MM * 0.45 or w_mm > BEVEL_MAX_MM * 1.4:
                continue
            flanks = []
            touches_bevel = False
            dihs = []
            for ei in long_idxs:
                ek = _norm_edge(poly[ei], poly[(ei + 1) % 4])
                dihs.append(edge_dih.get(ek, 0.0))
                fids = edge_faces.get(ek, [])
                if len(fids) == 2:
                    other = fids[0] if fids[1] == fi else fids[1]
                    flanks.append(normals[other])
                    if other in found:
                        touches_bevel = True
            if touches_bevel and len(flanks) == 2:
                turn = math.degrees(math.acos(max(-1.0, min(1.0, float(np.dot(flanks[0], flanks[1]))))))
                if turn >= 14.0 and max(dihs) <= 65.0:
                    found[fi] = (w_mm, long_pair)
                    changed = True
    return found


# ---------------------------------------------------------------------------
# 1. Human Wireframe Rhythm Audit
# ---------------------------------------------------------------------------

def audit_human_wireframe_rhythm(verts, faces, sharp_edges=None) -> dict:
    """Detect algorithmic wireframe tells even when ``topo_audit`` passes.

    Checks:
      - Jagged radial step-downs & irregular diagonal fan quads on flat/domed caps
      - Abrupt adjacent-quad edge-length jumps (> 3.5x ratio on smooth surfaces/loops)
      - Unaligned collinear loop jogs / zigzags on quad strips
      - Scattered isolated valence-3/5 pole noise vs clean deliberate redirects
    """
    topo = _build_topology_tables(verts, faces, sharp_edges=sharp_edges)
    pts = topo["pts"]
    polys = topo["polys"]
    normals = topo["normals"]
    edge_faces = topo["edge_faces"]
    edge_dih = topo["edge_dihedrals"]
    vert_faces = topo["vert_faces"]
    vert_neighbors = topo["vert_neighbors"]
    sharp_set = topo["sharp_edges"]

    nf = len(polys)
    nv = len(pts)
    if nf == 0 or nv == 0:
        return {
            "score": 0.0,
            "tells": ["Empty mesh — no wireframe geometry to evaluate"],
            "total_faces": 0,
            "total_quads": 0,
            "cap_irregular_quads": 0,
            "cap_irregular_rate": 0.0,
            "radial_fan_hubs": 0,
            "edge_jump_count": 0,
            "edge_jump_rate": 0.0,
            "max_edge_jump_ratio": 1.0,
            "loop_jog_count": 0,
            "loop_jog_rate": 0.0,
            "max_jog_deg": 0.0,
            "scattered_pole_count": 0,
            "scattered_pole_rate": 0.0,
            "deliberate_redirect_pairs": 0,
        }

    quad_indices = [fi for fi, p in enumerate(polys) if len(p) == 4]
    n_quads = len(quad_indices)
    tri_count = sum(1 for p in polys if len(p) == 3)
    ngon_count = sum(1 for p in polys if len(p) > 4)

    # Identify boundary vertices
    boundary_verts = set()
    for ek, fids in edge_faces.items():
        if len(fids) == 1:
            boundary_verts.add(ek[0])
            boundary_verts.add(ek[1])

    # Identify sharp corner vertices (>= 2 sharp edges meeting -> deliberate corner)
    vert_sharp_deg = defaultdict(int)
    for u, v in sharp_set:
        vert_sharp_deg[u] += 1
        vert_sharp_deg[v] += 1

    # Pre-tag legitimate bevel strips & tiny bevel-corner quads so deliberate chamfers
    # next to large macro faces are NOT misread as erratic remesher edge jumps or cap fans.
    areas = topo["areas"]
    med_area = float(np.median(areas[areas > 1e-12])) if np.any(areas > 1e-12) else 0.0
    bevel_like_quads = set()
    for fi in quad_indices:
        poly = polys[fi]
        dihs = [edge_dih.get(_norm_edge(poly[k], poly[(k + 1) % 4]), 0.0) for k in range(4)]
        # A bevel strip turns the surface normal across its opposite long edges
        if (dihs[0] >= 10.0 and dihs[2] >= 10.0) or (dihs[1] >= 10.0 and dihs[3] >= 10.0):
            bevel_like_quads.add(fi)
    # Also tag tiny 3-way bevel corner quads whose edges touch >= 2 bevel strips
    bevel_corner_quads = set()
    for fi in quad_indices:
        if fi in bevel_like_quads:
            continue
        poly = polys[fi]
        bev_nbs = 0
        for k in range(4):
            ek = _norm_edge(poly[k], poly[(k + 1) % 4])
            fids = edge_faces.get(ek, [])
            if len(fids) == 2:
                other = fids[0] if fids[1] == fi else fids[1]
                if other in bevel_like_quads:
                    bev_nbs += 1
        if bev_nbs >= 2 and (med_area <= 1e-12 or areas[fi] <= med_area * 1.5):
            bevel_corner_quads.add(fi)
    bevel_zone_quads = bevel_like_quads | bevel_corner_quads

    # --- A. Irregular / skewed diagonal fan quads on flat & domed caps ---
    cap_irregular_quads = 0
    quad_skewed = set()
    quad_edge_lens: dict[int, np.ndarray] = {}

    for fi in quad_indices:
        poly = polys[fi]
        lens, angles, d_ratio = _quad_metrics(pts, poly)
        quad_edge_lens[fi] = lens

        # Skip deliberate tiny bevel-corner patches (3-way corner miters on 2-seg bevels)
        if fi in bevel_zone_quads:
            continue

        # Check if quad lies on a flat/gently curved cap or smooth patch
        smooth_nb_count = 0
        total_nb_count = 0
        for k in range(4):
            ek = _norm_edge(poly[k], poly[(k + 1) % 4])
            if len(edge_faces[ek]) == 2:
                total_nb_count += 1
                if edge_dih[ek] < 18.0:
                    smooth_nb_count += 1

        max_dev = max(abs(a - 90.0) for a in angles)
        is_skewed = (max_dev > 28.0) or (d_ratio > 1.55)
        if is_skewed:
            quad_skewed.add(fi)
            if total_nb_count == 0 or smooth_nb_count >= 2:
                cap_irregular_quads += 1

    # Radial fan hubs on flat/low-curvature regions (e.g. cap centers with >= 5 edges
    # or step-down hubs surrounded by skewed quads / triangles)
    radial_fan_hubs = 0
    for vi in range(nv):
        if vi in boundary_verts or vert_sharp_deg[vi] >= 2:
            continue
        inc = vert_faces[vi]
        if len(inc) < 3:
            continue
        val = len(vert_neighbors[vi])
        # Flat or gently domed patch check
        inc_norms = normals[inc]
        mean_n = inc_norms.mean(axis=0)
        mn_len = float(np.linalg.norm(mean_n))
        if mn_len < 0.85:
            continue
        mean_n /= mn_len
        min_dot = float(np.min(inc_norms @ mean_n))
        if min_dot < math.cos(math.radians(20.0)):
            continue

        tri_inc = sum(1 for fi in inc if len(polys[fi]) == 3)
        skew_inc = sum(1 for fi in inc if fi in quad_skewed)
        # Triangle fan hub on flat cap OR high-valence star hub on cap OR step-down hub with >= 2 skewed quads
        if (val >= 5 and tri_inc >= 3) or (val >= 6 and (skew_inc >= 2 or tri_inc >= 2)) or (val != 4 and skew_inc >= 2):
            radial_fan_hubs += 1

    cap_irregular_rate = cap_irregular_quads / max(n_quads, 1)

    # --- B. Abrupt adjacent-quad edge-length jumps (> 3.5x) ---
    edge_jump_count = 0
    edge_jump_checks = 0
    max_edge_jump_ratio = 1.0

    # B1: Collinear opposite-edge jumps across interior valence-4 vertices
    # (catches sudden spacing jumps along the SAME smooth loop, excluding bevel transitions!)
    for vi in range(nv):
        if vi in boundary_verts or len(vert_neighbors[vi]) != 4:
            continue
        # Skip vertices lying on a bevel/chamfer zone (where a narrow bevel meets a macro face)
        if any(fi in bevel_zone_quads for fi in vert_faces[vi]):
            continue
        nbs = list(vert_neighbors[vi])
        vecs = np.array([pts[nb] - pts[vi] for nb in nbs], dtype=np.float64)
        lens = np.linalg.norm(vecs, axis=1)
        if np.min(lens) <= 1e-12:
            continue
        dirs = vecs / lens[:, None]
        best_pair = None
        best_dot = 1.0
        for j in range(1, 4):
            d = float(np.dot(dirs[0], dirs[j]))
            if d < best_dot:
                best_dot = d
                best_pair = (0, j)
        if best_pair is None:
            continue
        other = [k for k in range(4) if k not in best_pair]
        pairs = (best_pair, (other[0], other[1]))
        for a, b in pairs:
            ek_a = _norm_edge(vi, nbs[a])
            ek_b = _norm_edge(vi, nbs[b])
            if (ek_a in sharp_set) != (ek_b in sharp_set):
                continue
            if float(np.dot(dirs[a], dirs[b])) > math.cos(math.radians(125.0)):
                continue
            edge_jump_checks += 1
            ratio = max(lens[a], lens[b]) / max(min(lens[a], lens[b]), 1e-12)
            if ratio > max_edge_jump_ratio:
                max_edge_jump_ratio = ratio
            if ratio > EDGE_JUMP_RATIO_LIMIT:
                edge_jump_count += 1

    # B2: Smooth-neighbor quad transverse span jumps across shared smooth edges
    for ek, fids in edge_faces.items():
        if len(fids) != 2 or ek in sharp_set or edge_dih[ek] >= 12.0:
            continue
        f0, f1 = fids
        if len(polys[f0]) != 4 or len(polys[f1]) != 4:
            continue
        if f0 in bevel_zone_quads or f1 in bevel_zone_quads:
            continue
        # Compare transverse edge lengths perpendicular to shared edge ek
        def _transverse_span(fi_idx, shared_ek):
            poly = polys[fi_idx]
            el = quad_edge_lens[fi_idx]
            for k in range(4):
                if _norm_edge(poly[k], poly[(k + 1) % 4]) == shared_ek:
                    return 0.5 * (el[(k + 1) % 4] + el[(k + 3) % 4])
            return 0.0

        s0 = _transverse_span(f0, ek)
        s1 = _transverse_span(f1, ek)
        if s0 > 1e-12 and s1 > 1e-12:
            edge_jump_checks += 1
            ratio = max(s0, s1) / min(s0, s1)
            if ratio > max_edge_jump_ratio:
                max_edge_jump_ratio = ratio
            if ratio > EDGE_JUMP_RATIO_LIMIT:
                edge_jump_count += 1

    edge_jump_rate = edge_jump_count / max(edge_jump_checks, 1)

    # --- C. Unaligned collinear loop jogs on smooth quad strips ---
    loop_jog_count = 0
    loop_jog_checks = 0
    max_jog_deg = 0.0

    for vi in range(nv):
        if vi in boundary_verts or len(vert_neighbors[vi]) != 4 or vert_sharp_deg[vi] >= 1:
            continue
        inc = vert_faces[vi]
        if len(inc) != 4 or not all(len(polys[fi]) == 4 for fi in inc):
            continue
        # Local vertex normal
        vnorm = normals[inc].mean(axis=0)
        vn_len = float(np.linalg.norm(vnorm))
        if vn_len < 0.7:
            continue
        vnorm /= vn_len
        # Only inspect smooth/flat regions (not sharp creases)
        if float(np.min(normals[inc] @ vnorm)) < math.cos(math.radians(22.0)):
            continue

        nbs = list(vert_neighbors[vi])
        # Project outgoing edge vectors onto tangent plane perpendicular to vnorm
        tvecs = []
        ok = True
        for nb in nbs:
            dv = pts[nb] - pts[vi]
            tv = dv - float(np.dot(dv, vnorm)) * vnorm
            tl = float(np.linalg.norm(tv))
            if tl <= 1e-12:
                ok = False
                break
            tvecs.append(tv / tl)
        if not ok:
            continue

        # Pair opposite edges in tangent plane
        best_j = min(range(1, 4), key=lambda j: float(np.dot(tvecs[0], tvecs[j])))
        other = [k for k in range(4) if k not in (0, best_j)]
        for a, b in ((0, best_j), (other[0], other[1])):
            loop_jog_checks += 1
            # For a straight collinear loop, tvecs[a] and tvecs[b] point 180 deg apart -> dot == -1.
            # Deflection from straight is acos(clamp(-dot(tvecs[a], tvecs[b]), -1, 1)).
            cos_def = max(-1.0, min(1.0, -float(np.dot(tvecs[a], tvecs[b]))))
            def_deg = math.degrees(math.acos(cos_def))
            if def_deg > max_jog_deg:
                max_jog_deg = def_deg
            if def_deg > LOOP_JOG_DEG_LIMIT:
                # Check whether this is a smooth circular arc (same-direction bend at neighbors)
                # vs an unaligned jog/kink (alternating sign or isolated spike).
                # Compute tangential bend sign using vnorm . (tvecs[a] x tvecs[b]).
                # If def_deg > 18 deg on a smooth flat patch, it's always a strong jog unless
                # it's a low-seg circular ring (where all 4 edges form a curved surface).
                flat_patch = float(np.min(normals[inc] @ vnorm)) >= math.cos(math.radians(6.0))
                if flat_patch or def_deg > 22.0:
                    loop_jog_count += 1

    loop_jog_rate = loop_jog_count / max(loop_jog_checks, 1)

    # --- D. Scattered isolated valence-3/5 pole noise vs clean deliberate redirects ---
    smooth_interior_verts = []
    poles_3 = set()
    poles_5 = set()
    poles_6p = set()

    for vi in range(nv):
        if vi in boundary_verts or vert_sharp_deg[vi] >= 2:
            continue
        inc = vert_faces[vi]
        if not inc:
            continue
        val = len(vert_neighbors[vi])
        smooth_interior_verts.append(vi)
        if val == 3:
            poles_3.add(vi)
        elif val == 5:
            poles_5.add(vi)
        elif val >= 6:
            poles_6p.add(vi)

    # Deliberate clean redirect pairs: an adjacent 3-pole + 5-pole pair (1-edge or 2-edge apart)
    # on a quad mesh is a classic clean 2-to-1 / 3-to-1 loop redirect.
    paired_3 = set()
    paired_5 = set()
    for p3 in poles_3:
        for nb in vert_neighbors[p3]:
            if nb in poles_5 and nb not in paired_5:
                paired_3.add(p3)
                paired_5.add(nb)
                break
    deliberate_redirect_pairs = len(paired_3)
    unpaired_3 = poles_3 - paired_3
    unpaired_5 = poles_5 - paired_5

    # Scattered isolated pole noise = unpaired valence-3/5 poles + valence-6+ star poles
    # plus excessive redirect density (> 8% of interior verts even if paired).
    scattered_pole_count = len(unpaired_3) + len(unpaired_5) + len(poles_6p)
    n_smooth_int = max(len(smooth_interior_verts), 1)
    scattered_pole_rate = scattered_pole_count / n_smooth_int

    # --- Scoring (0..100, honest & strict) ---
    score = 100.0
    tells: list[str] = []

    # Penalize n-gons or heavy unstructured triangulation
    ngon_rate = ngon_count / max(nf, 1)
    tri_rate = tri_count / max(nf, 1)
    if ngon_count > 0:
        score -= min(35.0, 12.0 + ngon_rate * 80.0)
        tells.append(f"{ngon_count} n-gon faces ({ngon_rate * 100:.1f}%) — breaks human quad-loop flow")
    if tri_rate > 0.20:
        score -= min(28.0, (tri_rate - 0.15) * 45.0)
        tells.append(f"Heavy triangulation ({tri_rate * 100:.1f}% tris) — reads as auto-triangulated/CAD soup")

    # Penalize irregular/skewed cap quads & radial fan hubs
    if cap_irregular_quads > 0:
        pen = min(32.0, cap_irregular_rate * 85.0 + min(cap_irregular_quads, 12) * 0.7)
        score -= pen
        if cap_irregular_rate > 0.04 or cap_irregular_quads >= 4:
            tells.append(
                f"Irregular/diagonal fan quads on flat/domed caps ({cap_irregular_quads} quads, "
                f"{cap_irregular_rate * 100:.1f}%)"
            )
    if radial_fan_hubs > 0:
        score -= min(22.0, radial_fan_hubs * 4.5)
        tells.append(f"{radial_fan_hubs} radial step-down / cap fan hub(s) — replace with clean grid/collar caps")

    # Penalize abrupt >3.5x edge-length jumps
    if edge_jump_count > 0:
        pen = min(28.0, edge_jump_rate * 110.0 + min(edge_jump_count, 10) * 1.2)
        score -= pen
        tells.append(
            f"Abrupt >3.5x adjacent-quad edge jumps ({edge_jump_count} locations, max {max_edge_jump_ratio:.1f}x)"
        )

    # Penalize collinear loop jogs
    if loop_jog_count > 0:
        pen = min(25.0, loop_jog_rate * 95.0 + min(loop_jog_count, 10) * 0.9)
        score -= pen
        tells.append(
            f"Unaligned collinear loop jogs on quad strips ({loop_jog_count} kinks, max {max_jog_deg:.1f} deg)"
        )

    # Penalize scattered pole noise
    if scattered_pole_rate > 0.03 and scattered_pole_count >= 2:
        pen = min(25.0, (scattered_pole_rate - 0.02) * 120.0 + len(poles_6p) * 1.5)
        score -= pen
        tells.append(
            f"Scattered isolated pole noise ({scattered_pole_count} unpaired 3/5/6+ poles, "
            f"{scattered_pole_rate * 100:.1f}% of smooth interior verts)"
        )
    elif len(poles_6p) >= 2:
        score -= min(18.0, len(poles_6p) * 2.5)
        tells.append(f"{len(poles_6p)} high-valence (6+) star poles disrupting smooth shading flow")

    score = round(max(0.0, min(100.0, score)), 2)
    return {
        "score": score,
        "tells": tells,
        "total_faces": int(nf),
        "total_quads": int(n_quads),
        "tri_count": int(tri_count),
        "ngon_count": int(ngon_count),
        "cap_irregular_quads": int(cap_irregular_quads),
        "cap_irregular_rate": round(float(cap_irregular_rate), 4),
        "radial_fan_hubs": int(radial_fan_hubs),
        "edge_jump_count": int(edge_jump_count),
        "edge_jump_rate": round(float(edge_jump_rate), 4),
        "max_edge_jump_ratio": round(float(max_edge_jump_ratio), 2),
        "loop_jog_count": int(loop_jog_count),
        "loop_jog_rate": round(float(loop_jog_rate), 4),
        "max_jog_deg": round(float(max_jog_deg), 2),
        "scattered_pole_count": int(scattered_pole_count),
        "scattered_pole_rate": round(float(scattered_pole_rate), 4),
        "deliberate_redirect_pairs": int(deliberate_redirect_pairs),
    }


# ---------------------------------------------------------------------------
# 2. Bevel Hierarchy & Light-Catching Chamfer Audit
# ---------------------------------------------------------------------------

def audit_bevel_hierarchy(verts, faces, sharp_edges=None, mm_per_unit: float = 280.0) -> dict:
    """Measure physical light-catching chamfers (0.2–4.0 mm) vs raw 90-deg razor edges."""
    topo = _build_topology_tables(verts, faces, sharp_edges=sharp_edges)
    pts = topo["pts"]
    polys = topo["polys"]
    edge_faces = topo["edge_faces"]
    edge_dih = topo["edge_dihedrals"]

    if not polys or not len(pts):
        return {
            "score": 0.0,
            "chamfered_ratio": 0.0,
            "raw_razor_edges": 0,
            "chamfered_edge_count": 0,
            "bevel_strip_faces": 0,
            "median_bevel_mm": None,
            "bevel_tiers": {"micro": 0, "secondary": 0, "primary": 0, "tier_count": 0},
            "tells": ["Empty mesh — no edges to audit for bevel hierarchy"],
        }

    # 1. Detect all narrow physical bevel/chamfer strip quads (1-seg, 2-seg, multi-seg)
    bevel_detected = _detect_bevel_strip_set(topo, mm_per_unit=mm_per_unit)
    bevel_faces: dict[int, float] = {fi: info[0] for fi, info in bevel_detected.items()}

    # Compute effective corner length represented by bevel faces:
    # A multi-segment bevel of K segments across the width multiplies face count by K;
    # detect transverse neighbor count to normalize corner length cleanly.
    bevel_transverse_mult = {}
    for fi, (_w_mm, long_pair) in bevel_detected.items():
        poly = polys[fi]
        long_idxs = (1, 3) if long_pair == 1 else (0, 2)
        trans_nbs = 0
        for ei in long_idxs:
            ek = _norm_edge(poly[ei], poly[(ei + 1) % 4])
            fids = edge_faces.get(ek, [])
            if len(fids) == 2:
                other = fids[0] if fids[1] == fi else fids[1]
                if other in bevel_faces:
                    trans_nbs += 1
        bevel_transverse_mult[fi] = 1.0 + 0.75 * trans_nbs

    effective_chamfer_len_mm = 0.0
    effective_widths_mm = []
    for fi, (w_mm, long_pair) in bevel_detected.items():
        poly = polys[fi]
        lens, _, _ = _quad_metrics(pts, poly)
        long_len_mm = (0.5 * (lens[1] + lens[3]) if long_pair == 1 else 0.5 * (lens[0] + lens[2])) * float(mm_per_unit)
        mult = bevel_transverse_mult[fi]
        effective_chamfer_len_mm += long_len_mm / mult
        effective_widths_mm.append(w_mm * (1.0 if mult <= 1.0 else min(mult, 2.5)))

    # 2. Detect raw razor CG knife-edges (dihedral >= 55 deg NOT adjacent to any bevel strip)
    raw_razor_edges = 0
    raw_razor_len_mm = 0.0
    for ek, fids in edge_faces.items():
        if len(fids) != 2:
            continue
        dih = edge_dih.get(ek, 0.0)
        if dih < RAZOR_DIHEDRAL_DEG:
            continue
        # If either adjacent face is a bevel strip, this edge is part of a chamfer transition, not a raw razor edge
        if fids[0] in bevel_faces or fids[1] in bevel_faces:
            continue
        # Check if edge is a tiny micro-step (< 0.15 mm) — still razor if long enough
        elen_mm = float(np.linalg.norm(pts[ek[1]] - pts[ek[0]])) * float(mm_per_unit)
        if elen_mm < 0.05:
            continue
        raw_razor_edges += 1
        raw_razor_len_mm += elen_mm

    # 3. Classify bevel width tiers (micro: 0.15-0.6 mm, secondary: 0.6-1.6 mm, primary: 1.6-4.5 mm)
    micro_n = sum(1 for w in effective_widths_mm if 0.15 <= w < 0.6)
    sec_n = sum(1 for w in effective_widths_mm if 0.6 <= w < 1.6)
    pri_n = sum(1 for w in effective_widths_mm if 1.6 <= w <= 5.0)
    tier_count = int(micro_n > 0) + int(sec_n > 0) + int(pri_n > 0)
    median_bevel_mm = round(float(np.median(effective_widths_mm)), 3) if effective_widths_mm else None

    total_corner_len = effective_chamfer_len_mm + raw_razor_len_mm
    tells: list[str] = []

    if total_corner_len <= 1e-6:
        # Purely smooth / organic curved mesh with no sharp mechanical edges at all
        return {
            "score": 82.0,
            "chamfered_ratio": 1.0,
            "raw_razor_edges": 0,
            "chamfered_edge_count": 0,
            "bevel_strip_faces": 0,
            "median_bevel_mm": None,
            "bevel_tiers": {"micro": 0, "secondary": 0, "primary": 0, "tier_count": 0},
            "tells": [],
        }

    chamfered_ratio = effective_chamfer_len_mm / total_corner_len

    # Honest scoring:
    # - 0% chamfered (raw 90-deg razor box) -> score ~ 12-18 (F)
    # - 50% chamfered -> score ~ 52 (D)
    # - 85% chamfered (single uniform tier) -> score ~ 82 (B+)
    # - >=95% chamfered with physical 0.2-4.0 mm width -> score ~ 90-98 (A / A+)
    base_score = 12.0 + 78.0 * (chamfered_ratio ** 0.9)

    # Multi-tier bevel hierarchy bonus (human AAA hard-surface has primary + secondary/micro widths)
    if tier_count >= 2 and chamfered_ratio >= 0.65:
        base_score += min(8.0, 4.0 * (tier_count - 1))
    elif tier_count == 1 and chamfered_ratio >= 0.70 and len(bevel_faces) >= 16:
        # Uniform single-width bevel across whole asset: good, slightly below multi-tier AAA
        base_score += 2.0

    # Physical width sanity check
    in_sweet_spot = [w for w in effective_widths_mm if 0.2 <= w <= 4.0]
    if effective_widths_mm:
        sweet_ratio = len(in_sweet_spot) / len(effective_widths_mm)
        if sweet_ratio < 0.5:
            base_score -= 10.0
            tells.append(
                f"Bevel widths outside 0.2–4.0 mm physical rim-catch range (median {median_bevel_mm:.2f} mm)"
            )

    if raw_razor_edges > 0 and chamfered_ratio < 0.85:
        tells.append(
            f"Raw 90-deg razor CG knife-edges ({raw_razor_edges} edges, "
            f"only {chamfered_ratio * 100:.0f}% silhouette corners chamfered)"
        )
    elif raw_razor_edges > 0 and chamfered_ratio < 0.95:
        tells.append(f"{raw_razor_edges} un-beveled razor edge(s) remain ({chamfered_ratio * 100:.0f}% chamfered)")

    if tier_count == 1 and chamfered_ratio >= 0.65 and len(bevel_faces) >= 20:
        tells.append("Single uniform bevel width across entire mesh — add primary/secondary/micro bevel hierarchy")

    score = round(max(0.0, min(100.0, base_score)), 2)
    return {
        "score": score,
        "chamfered_ratio": round(float(chamfered_ratio), 4),
        "raw_razor_edges": int(raw_razor_edges),
        "chamfered_edge_count": int(len(bevel_faces)),
        "bevel_strip_faces": int(len(bevel_faces)),
        "median_bevel_mm": median_bevel_mm,
        "bevel_tiers": {
            "micro": int(micro_n),
            "secondary": int(sec_n),
            "primary": int(pri_n),
            "tier_count": int(tier_count),
        },
        "tells": tells,
    }


# ---------------------------------------------------------------------------
# 3. Junction & Part-to-Part Contact Craft Audit
# ---------------------------------------------------------------------------

def _extract_part_record(item, idx: int):
    """Normalize a Blender object or pure-Python mesh dict/tuple into a part record."""
    if isinstance(item, dict):
        name = str(item.get("name", f"part_{idx}"))
        verts = np.asarray(item["verts"], dtype=np.float64).reshape(-1, 3)
        faces = [tuple(int(i) for i in f) for f in item["faces"] if len(f) >= 3]
        rec = {"name": name, "verts": verts, "faces": faces, "obj": None}
        if "materials" in item and item["materials"] is not None:
            raw_m = item["materials"]
            if isinstance(raw_m, str):
                rec["materials"] = [raw_m] if raw_m.strip() else []
            elif isinstance(raw_m, (list, tuple, set)):
                rec["materials"] = [str(m) for m in raw_m if m is not None and str(m).strip()]
        elif item.get("material") or item.get("mat"):
            rec["materials"] = [str(item.get("material") or item.get("mat"))]
        if "material_slots" in item and item["material_slots"] is not None:
            rec["material_slots"] = item["material_slots"]
        if "unique_material_slots" in item and item["unique_material_slots"] is not None:
            rec["unique_material_slots"] = int(item["unique_material_slots"])
        return rec
    if isinstance(item, (tuple, list)) and len(item) >= 3 and isinstance(item[0], str):
        name = item[0]
        verts = np.asarray(item[1], dtype=np.float64).reshape(-1, 3)
        faces = [tuple(int(i) for i in f) for f in item[2] if len(f) >= 3]
        return {"name": name, "verts": verts, "faces": faces, "obj": None}
    # Blender object
    if hasattr(item, "data") and hasattr(item, "matrix_world") and getattr(item, "type", "MESH") == "MESH":
        mw = item.matrix_world
        me = item.data
        verts = np.array([tuple(mw @ v.co) for v in me.vertices], dtype=np.float64).reshape(-1, 3)
        faces = [tuple(int(i) for i in p.vertices) for p in me.polygons if len(p.vertices) >= 3]
        mats = [str(m.name) for m in (getattr(me, "materials", None) or []) if m is not None]
        return {
            "name": str(item.name),
            "verts": verts,
            "faces": faces,
            "obj": item,
            "materials": mats,
            "material_slots": len(mats),
        }
    raise TypeError(f"Unsupported part mesh entry: {type(item)!r}")


def _fan_tris_arr(faces):
    tris = []
    for f in faces:
        p0 = f[0]
        for k in range(1, len(f) - 1):
            tris.append((p0, f[k], f[k + 1]))
    if not tris:
        return np.zeros((0, 3), dtype=np.int64)
    return np.asarray(tris, dtype=np.int64)


def _point_to_tris_min_dist(points: np.ndarray, tri_verts: np.ndarray) -> np.ndarray:
    """Pure-NumPy vectorized exact point-to-triangle distance (chunked for low RAM)."""
    if len(points) == 0 or len(tri_verts) == 0:
        return np.full(len(points), np.inf, dtype=np.float64)
    a = tri_verts[:, 0, :]
    b = tri_verts[:, 1, :]
    c = tri_verts[:, 2, :]
    ab = b - a
    ac = c - a
    ab_ab = np.sum(ab * ab, axis=1)
    ab_ac = np.sum(ab * ac, axis=1)
    ac_ac = np.sum(ac * ac, axis=1)
    denom = np.maximum(ab_ab * ac_ac - ab_ac * ab_ac, 1e-24)

    out = np.full(len(points), np.inf, dtype=np.float64)
    # Chunk points to stay cache-friendly on Tier 0-1 CPUs
    chunk = 64
    for s in range(0, len(points), chunk):
        p = points[s : s + chunk]  # (C, 3)
        ap = p[:, None, :] - a[None, :, :]  # (C, T, 3)
        d1 = np.sum(ap * ab[None, :, :], axis=2)
        d2 = np.sum(ap * ac[None, :, :], axis=2)
        v = (ac_ac[None, :] * d1 - ab_ac[None, :] * d2) / denom[None, :]
        w = (ab_ab[None, :] * d2 - ab_ac[None, :] * d1) / denom[None, :]
        u = 1.0 - v - w
        # Clamp barycentric coordinates onto triangle simplex
        v_c = np.clip(v, 0.0, 1.0)
        w_c = np.clip(w, 0.0, 1.0)
        s_vw = v_c + w_c
        over = s_vw > 1.0
        v_c = np.where(over, v_c / np.maximum(s_vw, 1e-12), v_c)
        w_c = np.where(over, w_c / np.maximum(s_vw, 1e-12), w_c)
        closest = a[None, :, :] + v_c[:, :, None] * ab[None, :, :] + w_c[:, :, None] * ac[None, :, :]
        diff = p[:, None, :] - closest
        dist2 = np.sum(diff * diff, axis=2)
        out[s : s + chunk] = np.sqrt(np.min(dist2, axis=1))
    return out


def _points_inside_closed_mesh_numpy(points: np.ndarray, tri_verts: np.ndarray) -> np.ndarray:
    """Pure-NumPy Möller–Trumbore ray-parity inside test along +X skewed direction."""
    if len(points) == 0 or len(tri_verts) == 0:
        return np.zeros(len(points), dtype=bool)
    ray_dir = np.array([0.57735, 0.57791, 0.57678], dtype=np.float64)
    ray_dir /= np.linalg.norm(ray_dir)

    v0 = tri_verts[:, 0, :]
    e1 = tri_verts[:, 1, :] - v0
    e2 = tri_verts[:, 2, :] - v0
    h = np.cross(ray_dir[None, :], e2)  # (T, 3)
    det = np.sum(e1 * h, axis=1)  # (T,)
    valid = np.abs(det) > 1e-12
    v0 = v0[valid]
    e1 = e1[valid]
    e2 = e2[valid]
    h = h[valid]
    inv_det = 1.0 / det[valid]
    if len(v0) == 0:
        return np.zeros(len(points), dtype=bool)

    inside = np.zeros(len(points), dtype=bool)
    chunk = 64
    for s in range(0, len(points), chunk):
        p = points[s : s + chunk]
        sv = p[:, None, :] - v0[None, :, :]  # (C, T, 3)
        u = inv_det[None, :] * np.sum(sv * h[None, :, :], axis=2)
        q = np.cross(sv, e1[None, :, :])
        v = inv_det[None, :] * np.sum(ray_dir[None, None, :] * q, axis=2)
        t = inv_det[None, :] * np.sum(e2[None, :, :] * q, axis=2)
        hits = (u >= 0.0) & (v >= 0.0) & (u + v <= 1.0) & (t > 1e-7)
        inside[s : s + chunk] = (hits.sum(axis=1) % 2) == 1
    return inside


def _sample_part_points(verts: np.ndarray, faces, max_pts: int = 160) -> np.ndarray:
    """Sample vertices + face centroids from a part mesh for contact probing."""
    pts = [verts]
    if faces:
        centers = np.array([verts[np.asarray(f, dtype=np.int64)].mean(axis=0) for f in faces], dtype=np.float64)
        pts.append(centers)
    all_p = np.vstack(pts)
    if len(all_p) <= max_pts:
        return all_p
    step = max(1, len(all_p) // max_pts)
    return all_p[::step][:max_pts]


def _is_mating_hardware_part(rec: dict, mm_per_unit: float) -> bool:
    """Detect whether a part is a collar, gasket, flange, bezel, or recessed seat ring."""
    lname = rec["name"].lower()
    if any(tok in lname for tok in _MATING_NAME_HINTS):
        return True
    # Geometric heuristic: thin ring / collar / washer (hollow center or compact flange ratio)
    verts = rec["verts"]
    if len(verts) < 8:
        return False
    ext = (verts.max(axis=0) - verts.min(axis=0)) * float(mm_per_unit)
    ext_s = sorted(ext.tolist())
    # Thin flange/gasket/collar: smallest axis <= 12 mm and aspect ratio >= 2.2
    if ext_s[0] <= 12.0 and ext_s[2] >= ext_s[0] * 2.2 and len(rec["faces"]) >= 16:
        return True
    return False


def _pair_contact_metrics(a: dict, b: dict, mm_per_unit: float, use_bvh: bool = False):
    """Measure surface gap and penetration depth (in mm) between two parts."""
    a_lo, a_hi = a["lo"], a["hi"]
    b_lo, b_hi = b["lo"], b["hi"]
    # AABB overlap extents in mm
    ov = np.minimum(a_hi, b_hi) - np.maximum(a_lo, b_lo)
    aabb_gap_mm = float(np.linalg.norm(np.maximum(-ov, 0.0))) * float(mm_per_unit)
    aabb_overlap_min_mm = float(np.min(ov)) * float(mm_per_unit) if np.all(ov > 0.0) else 0.0

    # Sample points of A against B and B against A
    pa = a["sample"]
    pb = b["sample"]

    if use_bvh and a.get("bvh") is not None and b.get("bvh") is not None:
        from mathutils import Vector  # noqa: PLC0415

        def _bvh_inside(pt_vec, bvh):
            d = Vector((0.57735, 0.57791, 0.57678)).normalized()
            orig = pt_vec.copy()
            hits = 0
            for _ in range(32):
                loc, _, _, _ = bvh.ray_cast(orig, d)
                if loc is None:
                    break
                hits += 1
                orig = loc + d * 1e-5
            return (hits % 2) == 1

        def _probe_bvh(pts_arr, other_bvh):
            dists = []
            in_depths = []
            for pt in pts_arr:
                v = Vector((float(pt[0]), float(pt[1]), float(pt[2])))
                loc, _, _, d = other_bvh.find_nearest(v)
                if loc is None:
                    continue
                dists.append(float(d))
                if _bvh_inside(v, other_bvh):
                    in_depths.append(float(d))
            min_d = min(dists) if dists else float("inf")
            max_in = max(in_depths) if in_depths else 0.0
            in_frac = len(in_depths) / max(len(pts_arr), 1)
            return min_d, max_in, in_frac

        min_ab, pen_ab, frac_ab = _probe_bvh(pa, b["bvh"])
        min_ba, pen_ba, frac_ba = _probe_bvh(pb, a["bvh"])
        bvh_overlaps = bool(a["bvh"].overlap(b["bvh"]))
    else:
        # Pure-NumPy narrowphase
        da_to_b = _point_to_tris_min_dist(pa, b["tri_verts"])
        db_to_a = _point_to_tris_min_dist(pb, a["tri_verts"])
        in_a_of_b = _points_inside_closed_mesh_numpy(pa, b["tri_verts"])
        in_b_of_a = _points_inside_closed_mesh_numpy(pb, a["tri_verts"])
        min_ab = float(np.min(da_to_b)) if len(da_to_b) else float("inf")
        min_ba = float(np.min(db_to_a)) if len(db_to_a) else float("inf")
        pen_ab = float(np.max(da_to_b[in_a_of_b])) if np.any(in_a_of_b) else 0.0
        pen_ba = float(np.max(db_to_a[in_b_of_a])) if np.any(in_b_of_a) else 0.0
        frac_ab = float(np.mean(in_a_of_b)) if len(in_a_of_b) else 0.0
        frac_ba = float(np.mean(in_b_of_a)) if len(in_b_of_a) else 0.0
        bvh_overlaps = bool(np.any(in_a_of_b) or np.any(in_b_of_a) or min(min_ab, min_ba) * mm_per_unit <= 0.05)

    min_dist_mm = min(min_ab, min_ba) * float(mm_per_unit)
    pen_depth_mm = max(pen_ab, pen_ba) * float(mm_per_unit)
    # Also catch deep cross-intersection where a cylinder passes right through a box face
    # without vertices landing deep inside (e.g., long thin primitive piercing through)
    if bvh_overlaps and pen_depth_mm < 0.25 and aabb_overlap_min_mm > RAW_CLIP_DEPTH_MM:
        # Probe midpoint of overlap AABB
        ov_mid = 0.5 * (np.maximum(a_lo, b_lo) + np.minimum(a_hi, b_hi))
        mid_arr = ov_mid.reshape(1, 3)
        if not use_bvh:
            if _points_inside_closed_mesh_numpy(mid_arr, a["tri_verts"])[0] and _points_inside_closed_mesh_numpy(
                mid_arr, b["tri_verts"]
            )[0]:
                pen_depth_mm = max(pen_depth_mm, 0.5 * aabb_overlap_min_mm)

    return {
        "aabb_gap_mm": round(aabb_gap_mm, 3),
        "min_dist_mm": round(min_dist_mm, 3),
        "pen_depth_mm": round(pen_depth_mm, 3),
        "inside_frac": round(max(frac_ab, frac_ba), 4),
        "overlaps": bool(bvh_overlaps),
    }


def audit_junction_craft(objs_or_part_meshes, mm_per_unit: float = 280.0) -> dict:
    """Analyze part-to-part contacts to flag raw primitive clipping vs seated junctions."""
    if objs_or_part_meshes is None:
        items = []
    elif isinstance(objs_or_part_meshes, (list, tuple)):
        items = list(objs_or_part_meshes)
    else:
        items = [objs_or_part_meshes]

    parts = []
    for i, it in enumerate(items):
        rec = _extract_part_record(it, i)
        if len(rec["verts"]) == 0 or len(rec["faces"]) == 0:
            continue
        rec["lo"] = rec["verts"].min(axis=0)
        rec["hi"] = rec["verts"].max(axis=0)
        rec["ext_mm"] = (rec["hi"] - rec["lo"]) * float(mm_per_unit)
        rec["tris"] = _fan_tris_arr(rec["faces"])
        rec["tri_verts"] = rec["verts"][rec["tris"]] if len(rec["tris"]) else np.zeros((0, 3, 3))
        rec["sample"] = _sample_part_points(rec["verts"], rec["faces"], max_pts=140)
        rec["is_mating_hw"] = _is_mating_hardware_part(rec, mm_per_unit)
        rec["bvh"] = None
        parts.append(rec)

    if not parts:
        return {
            "score": 0.0,
            "raw_clipping_pairs": [],
            "clean_seated_pairs": [],
            "contact_pairs_checked": 0,
            "tells": ["No valid part meshes provided for junction craft audit"],
        }

    # Single-part monolithic mesh diagnostic
    if len(parts) == 1:
        p = parts[0]
        # Check whether the monolithic mesh has internal recessed seams / stepped features
        # (a bare 6-face box has <= 12 tris and zero recessed details)
        nf = len(p["faces"])
        if nf <= 14:
            return {
                "score": 55.0,
                "raw_clipping_pairs": [],
                "clean_seated_pairs": [],
                "contact_pairs_checked": 0,
                "tells": ["Single bare primitive mesh with no assembled junctions or recessed panel seams"],
            }
        return {
            "score": 78.0,
            "raw_clipping_pairs": [],
            "clean_seated_pairs": [],
            "contact_pairs_checked": 0,
            "tells": [],
        }

    # Optionally build Blender BVHTrees for fast exact queries when running inside Blender
    use_bvh = False
    try:
        from mathutils import Vector  # noqa: PLC0415
        from mathutils.bvhtree import BVHTree  # noqa: PLC0415

        for p in parts:
            bverts = [Vector((float(v[0]), float(v[1]), float(v[2]))) for v in p["verts"]]
            p["bvh"] = BVHTree.FromPolygons(bverts, p["faces"], epsilon=1e-6)
        use_bvh = True
    except Exception:
        use_bvh = False

    # Broadphase proximity threshold: 3.0 mm
    tol_u = 3.0 / max(float(mm_per_unit), 1e-6)

    # First pass: collect contacting pairs & note which pairs are bridged by a mating collar/gasket
    pair_metrics = {}
    bridged_by_hw: set[tuple[int, int]] = set()
    hw_neighbors: dict[int, set[int]] = defaultdict(set)

    for i in range(len(parts)):
        for j in range(i + 1, len(parts)):
            a, b = parts[i], parts[j]
            if not np.all(a["lo"] - tol_u <= b["hi"]) or not np.all(b["lo"] - tol_u <= a["hi"]):
                continue
            cm = _pair_contact_metrics(a, b, mm_per_unit=mm_per_unit, use_bvh=use_bvh)
            if cm["min_dist_mm"] <= 2.5 or cm["overlaps"]:
                pair_metrics[(i, j)] = cm
                if a["is_mating_hw"]:
                    hw_neighbors[i].add(j)
                if b["is_mating_hw"]:
                    hw_neighbors[j].add(i)

    # If a mating hardware part (collar/gasket/flange/seat) touches BOTH i and j at their junction,
    # then the junction between i and j is framed by real mounting hardware!
    for hw_idx, nbs in hw_neighbors.items():
        nb_list = sorted(nbs)
        for p_idx in range(len(nb_list)):
            for q_idx in range(p_idx + 1, len(nb_list)):
                a_i, b_i = nb_list[p_idx], nb_list[q_idx]
                bridged_by_hw.add((a_i, b_i))

    raw_clipping_pairs = []
    clean_seated_pairs = []

    for (i, j), cm in pair_metrics.items():
        a, b = parts[i], parts[j]
        pair_label = {
            "part_a": a["name"],
            "part_b": b["name"],
            "pen_depth_mm": cm["pen_depth_mm"],
            "min_dist_mm": cm["min_dist_mm"],
        }
        has_hw = a["is_mating_hw"] or b["is_mating_hw"] or ((i, j) in bridged_by_hw)
        min_dim_mm = min(float(np.min(a["ext_mm"])), float(np.min(b["ext_mm"])))
        deep_clip = cm["pen_depth_mm"] > RAW_CLIP_DEPTH_MM or (
            min_dim_mm > 2.0 and cm["pen_depth_mm"] > max(0.8, 0.08 * min_dim_mm)
        )

        if SHADOW_GAP_MIN_MM <= cm["min_dist_mm"] <= SHADOW_GAP_MAX_MM and not cm["overlaps"]:
            pair_label["kind"] = "shadow_gap_seam"
            clean_seated_pairs.append(pair_label)
        elif not deep_clip and (cm["min_dist_mm"] <= FLUSH_SEAT_MAX_MM or cm["pen_depth_mm"] <= 0.65):
            pair_label["kind"] = "flush_seated"
            clean_seated_pairs.append(pair_label)
        elif has_hw and cm["pen_depth_mm"] <= max(4.0, 0.25 * min_dim_mm):
            pair_label["kind"] = "collar_or_gasket_framed"
            clean_seated_pairs.append(pair_label)
        elif deep_clip and not has_hw:
            pair_label["kind"] = "raw_primitive_clipping"
            raw_clipping_pairs.append(pair_label)
        elif cm["min_dist_mm"] <= 2.2:
            # Slight loose clearance > 1.65 mm
            pair_label["kind"] = "loose_clearance"
            clean_seated_pairs.append(pair_label)

    n_clean = len(clean_seated_pairs)
    n_clip = len(raw_clipping_pairs)
    n_total = n_clean + n_clip
    tells: list[str] = []

    if n_total == 0:
        # Parts are completely disconnected / floating from each other
        return {
            "score": 35.0,
            "raw_clipping_pairs": [],
            "clean_seated_pairs": [],
            "contact_pairs_checked": 0,
            "tells": [f"No seated part-to-part contacts found across {len(parts)} parts (floating assembly)"],
        }

    clean_ratio = n_clean / n_total
    score = 100.0 * clean_ratio - min(25.0, n_clip * 8.0)

    # Bonus for explicit shadow gaps or mating collars/gaskets
    framed_count = sum(1 for p in clean_seated_pairs if p["kind"] in ("shadow_gap_seam", "collar_or_gasket_framed"))
    if framed_count > 0 and n_clip == 0:
        score = min(100.0, score + 4.0)
    elif n_clip == 0 and framed_count == 0:
        # Clean flush seating without explicit collars/shadow gaps: solid B+/A-
        score = min(88.0, score)

    if n_clip > 0:
        ex = ", ".join(f"{p['part_a']}<->{p['part_b']} ({p['pen_depth_mm']:.1f}mm)" for p in raw_clipping_pairs[:3])
        tells.append(
            f"Raw primitive-into-primitive clipping without collars/seats ({n_clip} pair(s): {ex})"
        )

    return {
        "score": round(max(0.0, min(100.0, score)), 2),
        "raw_clipping_pairs": raw_clipping_pairs,
        "clean_seated_pairs": clean_seated_pairs,
        "contact_pairs_checked": int(len(pair_metrics)),
        "tells": tells,
    }


# ---------------------------------------------------------------------------
# 4. Multi-Scale PBR Surface Storytelling Audit
# ---------------------------------------------------------------------------

def _to_unit_float(arr: np.ndarray) -> np.ndarray:
    a = np.asarray(arr, dtype=np.float64)
    if a.size == 0:
        return a
    if a.max() > 1.5:
        a = a / 255.0
    return np.clip(a, 0.0, 1.0)


def _box_blur_2d(img: np.ndarray, radius: int) -> np.ndarray:
    """Fast pure-NumPy separable 2D box blur (integral image / cumsum)."""
    r = max(1, int(radius))
    h, w = img.shape
    # Pad by edge replication
    pad_y = np.pad(img, ((r, r), (0, 0)), mode="edge")
    cs_y = np.cumsum(np.pad(pad_y, ((1, 0), (0, 0)), mode="constant"), axis=0)
    blur_y = (cs_y[2 * r + 1 :] - cs_y[:h]) / float(2 * r + 1)

    pad_x = np.pad(blur_y, ((0, 0), (r, r)), mode="edge")
    cs_x = np.cumsum(np.pad(pad_x, ((0, 0), (1, 0)), mode="constant"), axis=1)
    blur_xy = (cs_x[:, 2 * r + 1 :] - cs_x[:, :w]) / float(2 * r + 1)
    return blur_xy


def audit_surface_storytelling(albedo_rgb, roughness, normal_rgb=None, mask=None) -> dict:
    """Measure multi-scale PBR spatial frequency richness.

    Flags:
      - Flat uniform CG plastic (roughness_std < 0.03)
      - Flat single-tone albedo (albedo_std < 0.02)
      - Uniform noisy Perlin/white static lacking macro-vs-micro storytelling contrast
    """
    alb = _to_unit_float(albedo_rgb)
    if alb.ndim == 2:
        alb = np.stack([alb, alb, alb], axis=-1)
    if alb.ndim != 3 or alb.shape[2] < 3:
        raise ValueError(f"albedo_rgb must be (H, W, 3+), got {alb.shape}")
    alb = alb[:, :, :3]

    rgh = _to_unit_float(roughness)
    if rgh.ndim == 3:
        rgh = rgh[:, :, 0]
    if rgh.shape[:2] != alb.shape[:2]:
        # Nearest resize roughness to match albedo if needed
        ys = np.linspace(0, rgh.shape[0] - 1, alb.shape[0]).astype(np.int64)
        xs = np.linspace(0, rgh.shape[1] - 1, alb.shape[1]).astype(np.int64)
        rgh = rgh[np.ix_(ys, xs)]

    h, w = alb.shape[:2]
    # Downsample very large textures (>256px) for fast CPU execution
    if max(h, w) > 256:
        step = max(1, max(h, w) // 256)
        alb = alb[::step, ::step, :]
        rgh = rgh[::step, ::step]
        if normal_rgb is not None:
            n_tmp = _to_unit_float(normal_rgb)
            normal_rgb = n_tmp[::step, ::step, :]
        if mask is not None:
            mask = np.asarray(mask)[::step, ::step]
        h, w = alb.shape[:2]

    if mask is not None:
        m = np.asarray(mask, dtype=bool)
        if m.ndim == 3:
            m = m[:, :, 0]
        if not np.any(m):
            m = np.ones((h, w), dtype=bool)
    else:
        m = np.ones((h, w), dtype=bool)

    lum = 0.2126 * alb[:, :, 0] + 0.7152 * alb[:, :, 1] + 0.0722 * alb[:, :, 2]
    albedo_std = float(np.sqrt(np.mean(np.var(alb[m], axis=0))))
    roughness_std = float(np.std(rgh[m]))

    # Multi-scale frequency decomposition (Macro vs Meso vs Micro)
    r_macro = max(4, min(h, w) // 12)
    r_meso = max(1, min(h, w) // 48)

    lum_macro = _box_blur_2d(lum, r_macro)
    lum_meso = _box_blur_2d(lum, r_meso)
    rgh_macro = _box_blur_2d(rgh, r_macro)
    rgh_meso = _box_blur_2d(rgh, r_meso)

    # Energy in macro (low-freq storytelling) vs micro (high-freq pixel grain)
    lum_macro_std = float(np.std(lum_macro[m]))
    lum_micro_std = float(np.std((lum - lum_meso)[m]))
    rgh_macro_std = float(np.std(rgh_macro[m]))
    rgh_micro_std = float(np.std((rgh - rgh_meso)[m]))

    macro_energy = 0.5 * (lum_macro_std + rgh_macro_std)
    micro_energy = 0.5 * (lum_micro_std + rgh_micro_std)
    macro_micro_ratio = macro_energy / max(micro_energy, 1e-6)

    normal_detail_std = None
    if normal_rgb is not None:
        nrm = _to_unit_float(normal_rgb)
        if nrm.ndim == 3 and nrm.shape[2] >= 2:
            # Deviation of X/Y tangent channels from neutral 0.5
            nx = nrm[:, :, 0] - 0.5
            ny = nrm[:, :, 1] - 0.5
            normal_detail_std = round(float(np.sqrt(np.mean((nx[m] ** 2 + ny[m] ** 2)))), 5)

    # --- Honest Scoring (0..100) ---
    score = 100.0
    tells: list[str] = []

    # 1. Flat uniform CG plastic roughness check
    if roughness_std < 0.01:
        score -= 42.0
        tells.append(f"Flat uniform CG plastic roughness (std={roughness_std:.4f} < 0.03)")
    elif roughness_std < 0.03:
        score -= 28.0 + (0.03 - roughness_std) / 0.02 * 14.0
        tells.append(f"Low roughness variation (std={roughness_std:.4f} < 0.03) — reads like uniform CG plastic")
    elif roughness_std < 0.05:
        score -= 8.0

    # 2. Flat single-tone albedo check
    if albedo_std < 0.008:
        score -= 36.0
        tells.append(f"Flat single-tone CG albedo (std={albedo_std:.4f} < 0.02)")
    elif albedo_std < 0.02:
        score -= 22.0 + (0.02 - albedo_std) / 0.012 * 14.0
        tells.append(f"Weak albedo tonal variation (std={albedo_std:.4f} < 0.02) — lacks edge wear & crevice breakup")
    elif albedo_std < 0.035:
        score -= 7.0

    # 3. Uniform Perlin/white-noise static vs true multi-scale storytelling
    has_variation = (roughness_std >= 0.025) or (albedo_std >= 0.02)
    if has_variation:
        if macro_micro_ratio < 0.35:
            score -= 38.0
            tells.append(
                f"Uniform procedural noise static lacking macro storytelling (macro/micro={macro_micro_ratio:.2f} < 0.45)"
            )
        elif macro_micro_ratio < 0.55:
            score -= 18.0
            tells.append(
                f"Weak macro-vs-micro material contrast (macro/micro={macro_micro_ratio:.2f}) — add AO grime & edge wear"
            )
        elif micro_energy < 0.0035 and macro_energy > 0.02:
            # Smooth airbrushed gradient with zero micro grain
            score -= 12.0
            tells.append("Overly smooth airbrushed gradient lacking fine micro-surface grain")

    # 4. Optional flat normal map check
    if normal_detail_std is not None and normal_detail_std < 0.004:
        score -= 10.0
        tells.append("Flat neutral normal map (zero surface relief/micro-normal storytelling)")

    score = round(max(0.0, min(100.0, score)), 2)
    return {
        "score": score,
        "roughness_std": round(roughness_std, 5),
        "albedo_std": round(albedo_std, 5),
        "macro_micro_ratio": round(float(macro_micro_ratio), 3),
        "macro_energy": round(float(macro_energy), 5),
        "micro_energy": round(float(micro_energy), 5),
        "normal_detail_std": normal_detail_std,
        "tells": tells,
    }


# ---------------------------------------------------------------------------
# 5. Silhouette & Massing Readability Audit
# ---------------------------------------------------------------------------

def _extract_alpha_and_luma(view: np.ndarray) -> tuple[np.ndarray, np.ndarray | None]:
    """Extract binary foreground mask (H, W) and optional luma (H, W) from a view array."""
    arr = np.asarray(view)
    if arr.ndim == 2:
        a = _to_unit_float(arr)
        return a > 0.5, None
    if arr.ndim == 3 and arr.shape[2] >= 4:
        rgba = _to_unit_float(arr)
        alpha = rgba[:, :, 3]
        # If alpha channel is all 1.0 (opaque studio render), fall back to border bg key
        if float(alpha.min()) > 0.98:
            rgb = rgba[:, :, :3]
            bg = np.median(
                np.vstack([rgb[0, :, :], rgb[-1, :, :], rgb[:, 0, :], rgb[:, -1, :]]),
                axis=0,
            )
            diff = np.linalg.norm(rgb - bg[None, None, :], axis=2)
            mask = diff > 0.06
        else:
            mask = alpha > 0.5
        lum = 0.2126 * rgba[:, :, 0] + 0.7152 * rgba[:, :, 1] + 0.0722 * rgba[:, :, 2]
        return mask, lum
    if arr.ndim == 3 and arr.shape[2] == 3:
        rgb = _to_unit_float(arr)
        bg = np.median(
            np.vstack([rgb[0, :, :], rgb[-1, :, :], rgb[:, 0, :], rgb[:, -1, :]]),
            axis=0,
        )
        diff = np.linalg.norm(rgb - bg[None, None, :], axis=2)
        mask = diff > 0.06
        lum = 0.2126 * rgb[:, :, 0] + 0.7152 * rgb[:, :, 1] + 0.0722 * rgb[:, :, 2]
        return mask, lum
    raise ValueError(f"Unsupported silhouette view shape: {arr.shape}")


def _downsample_mask_32(mask: np.ndarray) -> np.ndarray:
    """Area-average binary mask into a 32x32 thumbnail."""
    h, w = mask.shape
    f = mask.astype(np.float64)
    ys = np.linspace(0, h, 33).astype(np.int64)
    xs = np.linspace(0, w, 33).astype(np.int64)
    out = np.zeros((32, 32), dtype=np.float64)
    for r in range(32):
        y0, y1 = ys[r], max(ys[r] + 1, ys[r + 1])
        for c in range(32):
            x0, x1 = xs[c], max(xs[c] + 1, xs[c + 1])
            out[r, c] = float(f[y0:y1, x0:x1].mean())
    return out


def _radial_contour_spectrum(mask: np.ndarray, n_angles: int = 128) -> tuple[float, float, float]:
    """Compute Primary/Secondary/Tertiary harmonic energy split of silhouette contour."""
    ys, xs = np.nonzero(mask)
    if len(ys) < 16:
        return 1.0, 0.0, 0.0
    cy, cx = float(ys.mean()), float(xs.mean())
    # Boundary pixels: foreground with at least one background 4-neighbor
    padded = np.pad(mask, 1, mode="constant", constant_values=False)
    eroded = padded[1:-1, 1:-1] & padded[:-2, 1:-1] & padded[2:, 1:-1] & padded[1:-1, :-2] & padded[1:-1, 2:]
    border = mask & (~eroded)
    by, bx = np.nonzero(border)
    if len(by) < 12:
        return 1.0, 0.0, 0.0

    dy = by.astype(np.float64) - cy
    dx = bx.astype(np.float64) - cx
    ang = np.arctan2(dy, dx)  # [-pi, pi]
    rad = np.sqrt(dx * dx + dy * dy)
    bins = np.floor((ang + math.pi) / (2.0 * math.pi) * n_angles).astype(np.int64) % n_angles

    # Take outer silhouette radius in each angular bin
    r_sig = np.zeros(n_angles, dtype=np.float64)
    counts = np.zeros(n_angles, dtype=np.int64)
    for b_i, rv in zip(bins.tolist(), rad.tolist()):
        if rv > r_sig[b_i]:
            r_sig[b_i] = rv
        counts[b_i] += 1
    # Interpolate any empty bins
    valid = counts > 0
    if not np.all(valid) and np.any(valid):
        idx = np.arange(n_angles)
        r_sig = np.interp(idx, idx[valid], r_sig[valid])

    r_mean = float(np.mean(r_sig))
    if r_mean <= 1e-6:
        return 1.0, 0.0, 0.0
    sig = (r_sig - r_mean) / r_mean
    spec = np.abs(np.fft.rfft(sig)) ** 2
    # Ignore DC (index 0)
    p_e = float(np.sum(spec[1:5]))
    s_e = float(np.sum(spec[5:17]))
    t_e = float(np.sum(spec[17:65]))
    tot = p_e + s_e + t_e
    if tot <= 1e-10:
        # Pure featureless circle (constant radius!)
        return 1.0, 0.0, 0.0
    return p_e / tot, s_e / tot, t_e / tot


def _evaluate_single_silhouette(view: np.ndarray) -> dict:
    mask, lum = _extract_alpha_and_luma(view)
    h, w = mask.shape
    fg_count = int(mask.sum())
    if fg_count < 16:
        return {
            "thumb32_readability": 0.0,
            "primary_ratio": 1.0,
            "secondary_ratio": 0.0,
            "tertiary_ratio": 0.0,
            "rest_area_ratio": 1.0,
            "fill_ratio": 0.0,
            "bbox_fill": 1.0,
        }

    # Crop tightly with 12% padding so framing doesn't skew 32px thumbnail test
    ys, xs = np.nonzero(mask)
    y0, y1 = int(ys.min()), int(ys.max()) + 1
    x0, x1 = int(xs.min()), int(xs.max()) + 1
    bh, bw = max(1, y1 - y0), max(1, x1 - x0)
    side = int(max(bh, bw) * 1.25)
    cy, cx = (y0 + y1) // 2, (x0 + x1) // 2
    crop_mask = np.zeros((side, side), dtype=bool)
    sy0 = max(0, side // 2 - bh // 2)
    sx0 = max(0, side // 2 - bw // 2)
    crop_mask[sy0 : sy0 + bh, sx0 : sx0 + bw] = mask[y0:y1, x0:x1]

    # 1. 32px thumbnail readability
    t32 = _downsample_mask_32(crop_mask)
    # Shape distinctness: bbox_fill close to 1.0 means a raw un-stepped rectangle!
    bbox_fill = fg_count / float(bh * bw)
    # Open-frame / slender silhouettes (chairs, swords, lampposts with bbox_fill < 0.42)
    # remain visually legible at 32px down to ~0.25 pixel coverage; solid blocks keep strict 0.45.
    cov_thresh = 0.24 if bbox_fill < 0.42 else 0.45
    t32_bin = t32 >= cov_thresh
    # Upsample back to crop_mask to measure silhouette survival IoU at 32px
    uy = np.linspace(0, 31, side).astype(np.int64)
    ux = np.linspace(0, 31, side).astype(np.int64)
    up_mask = t32_bin[np.ix_(uy, ux)]
    inter = int((up_mask & crop_mask).sum())
    union = max(int((up_mask | crop_mask).sum()), 1)
    iou_32 = inter / union

    # Mild penalty if silhouette is a solid 100% brick (bbox_fill > 0.94)
    shape_interest = 1.0 if bbox_fill < 0.88 else max(0.35, 1.0 - (bbox_fill - 0.88) * 5.0)
    thumb32_readability = float(np.clip(iou_32 * shape_interest, 0.0, 1.0))

    # 2. Primary / Secondary / Tertiary contour spectrum
    pri, sec, ter = _radial_contour_spectrum(crop_mask)

    # 3. 70/30 rest-area ratio
    if lum is not None:
        crop_lum = np.zeros((side, side), dtype=np.float64)
        crop_lum[sy0 : sy0 + bh, sx0 : sx0 + bw] = lum[y0:y1, x0:x1]
        gy = np.abs(np.diff(crop_lum, axis=0, append=crop_lum[-1:, :]))
        gx = np.abs(np.diff(crop_lum, axis=1, append=crop_lum[:, -1:]))
        grad = np.sqrt(gx * gx + gy * gy)
        # Smooth gradient magnitude over local patch to map busy vs calm rest zones
        r_loc = max(2, side // 28)
        busy = _box_blur_2d(grad, r_loc)
        fg_busy = busy[crop_mask]
        # Rest pixels have low local gradient activity (< 0.025)
        rest_area_ratio = float(np.mean(fg_busy < 0.025))
    else:
        # Alpha-only: estimate rest area via interior core vs intricate boundary band
        # Clean slender/open-frame silhouettes (low bbox_fill and low high-frequency tertiary noise)
        # use a proportional erosion band so thin sword blades/lampposts aren't misread as cluttered blobs.
        r_band = max(1, side // 48) if (bbox_fill < 0.42 and ter < 0.26) else max(2, side // 20)
        soft = _box_blur_2d(crop_mask.astype(np.float64), r_band)
        fg_vals = soft[crop_mask]
        thresh_soft = 0.52 if (bbox_fill < 0.42 and ter < 0.26) else 0.72
        rest_area_ratio = float(np.mean(fg_vals > thresh_soft))

    return {
        "thumb32_readability": round(thumb32_readability, 4),
        "primary_ratio": round(float(pri), 4),
        "secondary_ratio": round(float(sec), 4),
        "tertiary_ratio": round(float(ter), 4),
        "rest_area_ratio": round(float(rest_area_ratio), 4),
        "fill_ratio": round(fg_count / float(h * w), 4),
        "bbox_fill": round(float(bbox_fill), 4),
    }


def _rasterize_ortho_silhouettes(parts: list[dict], res: int = 128) -> list[np.ndarray]:
    """Pure-NumPy fast orthographic silhouette rasterizer (front, side, 3/4 views)."""
    all_v = np.vstack([p["verts"] for p in parts if len(p["verts"]) > 0])
    if len(all_v) == 0:
        return []
    center = 0.5 * (all_v.min(axis=0) + all_v.max(axis=0))
    span = float(np.linalg.norm(all_v.max(axis=0) - all_v.min(axis=0)))
    if span <= 1e-9:
        return []

    # 3 canonical views: Front (+Y), Side (+X), 3/4 oblique
    view_dirs = [
        np.array([0.0, -1.0, 0.0]),
        np.array([1.0, 0.0, 0.0]),
        np.array([0.75, -0.80, 0.52]),
    ]
    up_ref = np.array([0.0, 0.0, 1.0])
    masks = []

    # Merge triangle list (subsampled if huge to keep CPU fast)
    tri_list = []
    for p in parts:
        tris = _fan_tris_arr(p["faces"])
        if len(tris) > 0:
            tv = p["verts"][tris]
            if len(tv) > 4000:
                step = max(1, len(tv) // 4000)
                tv = tv[::step]
            tri_list.append(tv)
    if not tri_list:
        return []
    all_tv = np.concatenate(tri_list, axis=0) - center[None, None, :]

    for vd in view_dirs:
        fwd = vd / np.linalg.norm(vd)
        right = np.cross(up_ref, fwd)
        if np.linalg.norm(right) < 1e-6:
            right = np.array([1.0, 0.0, 0.0])
        else:
            right /= np.linalg.norm(right)
        up = np.cross(fwd, right)
        up /= np.linalg.norm(up)

        px = np.sum(all_tv * right[None, None, :], axis=2)
        py = np.sum(all_tv * up[None, None, :], axis=2)
        scale = (res * 0.78) / max(span, 1e-9)
        u = (px * scale + res * 0.5).astype(np.float64)
        v = (-py * scale + res * 0.5).astype(np.float64)

        mask = np.zeros((res, res), dtype=np.float32)
        # Rasterize triangle bounding boxes with edge function
        x0 = np.clip(np.floor(np.min(u, axis=1)).astype(np.int64), 0, res - 1)
        x1 = np.clip(np.ceil(np.max(u, axis=1)).astype(np.int64), 0, res - 1)
        y0 = np.clip(np.floor(np.min(v, axis=1)).astype(np.int64), 0, res - 1)
        y1 = np.clip(np.ceil(np.max(v, axis=1)).astype(np.int64), 0, res - 1)

        for ti in range(len(all_tv)):
            ix0, ix1, iy0, iy1 = int(x0[ti]), int(x1[ti]), int(y0[ti]), int(y1[ti])
            if ix1 < ix0 or iy1 < iy0:
                continue
            if ix1 - ix0 <= 1 and iy1 - iy0 <= 1:
                mask[iy0 : iy1 + 1, ix0 : ix1 + 1] = 1.0
                continue
            u0, u1, u2 = u[ti, 0], u[ti, 1], u[ti, 2]
            v0, v1, v2 = v[ti, 0], v[ti, 1], v[ti, 2]
            area = (u1 - u0) * (v2 - v0) - (v1 - v0) * (u2 - u0)
            if abs(area) < 1e-6:
                continue
            gx = np.arange(ix0, ix1 + 1, dtype=np.float64)[None, :] + 0.5
            gy = np.arange(iy0, iy1 + 1, dtype=np.float64)[:, None] + 0.5
            w0 = (u1 - gx) * (v2 - gy) - (v1 - gy) * (u2 - gx)
            w1 = (u2 - gx) * (v0 - gy) - (v2 - gy) * (u0 - gx)
            w2 = (u0 - gx) * (v1 - gy) - (v0 - gy) * (u1 - gx)
            if area > 0:
                inside = (w0 >= 0) & (w1 >= 0) & (w2 >= 0)
            else:
                inside = (w0 <= 0) & (w1 <= 0) & (w2 <= 0)
            mask[iy0 : iy1 + 1, ix0 : ix1 + 1] = np.maximum(mask[iy0 : iy1 + 1, ix0 : ix1 + 1], inside)
        masks.append(mask)
    return masks


def audit_silhouette_massing(rendered_alpha_views) -> dict:
    """Evaluate 32px thumbnail readability, P/S/T contour spectrum, and 70/30 rest ratio."""
    if isinstance(rendered_alpha_views, dict):
        views = list(rendered_alpha_views.values())
    elif isinstance(rendered_alpha_views, (list, tuple)):
        views = list(rendered_alpha_views)
    elif rendered_alpha_views is not None:
        views = [rendered_alpha_views]
    else:
        views = []

    if not views:
        return {
            "score": 0.0,
            "thumb32_readability": 0.0,
            "primary_ratio": 0.0,
            "secondary_ratio": 0.0,
            "tertiary_ratio": 0.0,
            "rest_area_ratio": 0.0,
            "views_evaluated": 0,
            "tells": ["No silhouette views provided"],
        }

    per_view = [_evaluate_single_silhouette(v) for v in views]
    thumb = float(np.mean([p["thumb32_readability"] for p in per_view]))
    pri = float(np.mean([p["primary_ratio"] for p in per_view]))
    sec = float(np.mean([p["secondary_ratio"] for p in per_view]))
    ter = float(np.mean([p["tertiary_ratio"] for p in per_view]))
    rest = float(np.mean([p["rest_area_ratio"] for p in per_view]))
    bbox_fill = float(np.mean([p["bbox_fill"] for p in per_view]))

    score = 100.0
    tells: list[str] = []

    # 1. 32px thumbnail readability
    if thumb < 0.55:
        score -= 35.0
        tells.append(f"Poor 32px thumbnail silhouette readability ({thumb:.2f}) — shape reads as a generic block/blob")
    elif thumb < 0.72:
        score -= (0.72 - thumb) * 90.0
        tells.append(f"Weak 32px thumbnail silhouette readability ({thumb:.2f}) — strengthen primary massing silhouette")

    # 2. Primary / Secondary / Tertiary contour balance
    if bbox_fill > 0.93 and sec < 0.08:
        score -= 22.0
        tells.append("Primitive box/slab silhouette lacking secondary functional cutouts or massing steps")
    elif sec < 0.05 and ter < 0.02:
        score -= 18.0
        tells.append(
            f"Overly sterile contour (Primary {pri*100:.0f}%, Secondary {sec*100:.0f}%) — add secondary breakups"
        )
    elif ter > 0.35:
        score -= 22.0
        tells.append(
            f"Noisy high-frequency silhouette clutter (Tertiary {ter*100:.0f}%) — consolidate primary/secondary forms"
        )

    # 3. 70/30 rest-area ratio (sweet spot: 0.55..0.85)
    if rest > 0.93:
        score -= 16.0
        tells.append(f"Bare silhouette ({rest*100:.0f}% rest area, >92%) — needs focal secondary/tertiary detail zones")
    elif rest < 0.38:
        score -= 20.0
        tells.append(f"Cluttered silhouette ({rest*100:.0f}% rest area, <40%) — violates 70/30 rest-to-detail rule")

    score = round(max(0.0, min(100.0, score)), 2)
    return {
        "score": score,
        "thumb32_readability": round(thumb, 4),
        "primary_ratio": round(pri, 4),
        "secondary_ratio": round(sec, 4),
        "tertiary_ratio": round(ter, 4),
        "rest_area_ratio": round(rest, 4),
        "views_evaluated": int(len(per_view)),
        "tells": tells,
    }


# ---------------------------------------------------------------------------
# Blender Material / Mesh Extraction Helpers
# ---------------------------------------------------------------------------

def _extract_blender_pbr_probe(objs) -> dict | None:
    """Inspect Blender materials on `objs` to extract PBR maps or detect flat CG plastic."""
    try:
        import bpy  # noqa: PLC0415
    except Exception:
        return None

    mats = []
    for o in objs:
        if hasattr(o, "data") and getattr(o, "type", "") == "MESH" and hasattr(o.data, "materials"):
            for m in o.data.materials:
                if m is not None and m not in mats:
                    mats.append(m)
    if not mats:
        # Untextured default clay -> flat uniform CG!
        return {
            "albedo_rgb": np.full((64, 64, 3), 0.72, dtype=np.float32),
            "roughness": np.full((64, 64), 0.5, dtype=np.float32),
            "source": "no_materials_flat_clay",
        }

    # Check if any material has image textures or procedural node graphs connected to Base Color / Roughness
    albedo_img = None
    rough_img = None
    normal_img = None
    has_proc_color = False
    has_proc_rough = False
    base_colors = []
    rough_vals = []

    for m in mats:
        if not m.use_nodes or not m.node_tree:
            continue
        for node in m.node_tree.nodes:
            if node.type == "BSDF_PRINCIPLED":
                bc_in = node.inputs.get("Base Color")
                rg_in = node.inputs.get("Roughness")
                if bc_in is not None:
                    if bc_in.is_linked:
                        has_proc_color = True
                    else:
                        c = tuple(bc_in.default_value)[:3]
                        base_colors.append(c)
                if rg_in is not None:
                    if rg_in.is_linked:
                        has_proc_rough = True
                    else:
                        rough_vals.append(float(rg_in.default_value))
            elif node.type == "TEX_IMAGE" and node.image is not None and node.image.size[0] > 0:
                iname = (node.image.name + " " + node.name).lower()
                if any(k in iname for k in ("albedo", "basecolor", "base_color", "color", "diffuse")) and albedo_img is None:
                    albedo_img = node.image
                elif any(k in iname for k in ("rough", "orm", "arm")) and rough_img is None:
                    rough_img = node.image
                elif any(k in iname for k in ("norm", "nrm")) and normal_img is None:
                    normal_img = node.image

    def _img_to_arr(img):
        w, h = img.size[0], img.size[1]
        if w <= 0 or h <= 0:
            return None
        buf = np.empty(w * h * 4, dtype=np.float32)
        img.pixels.foreach_get(buf)
        arr = buf.reshape(h, w, 4)[::-1, :, :]
        step = max(1, max(h, w) // 128)
        return arr[::step, ::step, :3].copy()

    if albedo_img is not None and rough_img is not None:
        a_arr = _img_to_arr(albedo_img)
        r_arr = _img_to_arr(rough_img)
        n_arr = _img_to_arr(normal_img) if normal_img is not None else None
        if a_arr is not None and r_arr is not None:
            return {
                "albedo_rgb": a_arr,
                "roughness": r_arr[:, :, 0] if r_arr.ndim == 3 else r_arr,
                "normal_rgb": n_arr,
                "source": "blender_image_textures",
            }

    # If procedural PBR node graphs are wired (e.g. pbr_smart_materials live Cycles shaders),
    # distinguish multi-scale procedural node graphs (Noise + AO/Geometry/Bevel/ColorRamp)
    # from flat Principled BSDF constants!
    if has_proc_color or has_proc_rough:
        proc_node_types = set()
        for m in mats:
            if m.use_nodes and m.node_tree:
                for n in m.node_tree.nodes:
                    proc_node_types.add(n.type)
        has_macro = bool(proc_node_types & {"AMBIENT_OCCLUSION", "NEW_GEOMETRY", "TEX_WAVE", "TEX_VORONOI", "TEX_GRADIENT", "VALTORGB"})
        has_micro = bool(proc_node_types & {"TEX_NOISE", "TEX_MUSGRAVE", "BUMP", "NORMAL_MAP"})
        # Build an honest synthetic spectral proxy matching the wired shader complexity
        rng = np.random.default_rng(42)
        yy, xx = np.mgrid[0:64, 0:64].astype(np.float64) / 64.0
        macro = 0.08 * np.sin(2.0 * math.pi * xx) * np.cos(2.0 * math.pi * yy) if has_macro else 0.0
        micro = rng.normal(0.0, 0.025, size=(64, 64)) if has_micro else 0.0
        base_r = float(np.mean(rough_vals)) if rough_vals else 0.45
        r_map = np.clip(base_r + (macro * 1.1 if has_proc_rough else 0.0) + (micro * 0.8 if has_proc_rough else 0.0), 0.02, 0.98)
        base_c = np.mean(base_colors, axis=0) if base_colors else np.array([0.45, 0.48, 0.52])
        a_map = np.clip(
            base_c[None, None, :] + ((macro * 0.9 + micro * 0.5) if has_proc_color else 0.0)[:, :, None],
            0.02,
            0.98,
        )
        return {
            "albedo_rgb": a_map,
            "roughness": r_map,
            "source": "blender_procedural_nodes",
        }

    # Purely constant Principled BSDF materials (even if multiple parts have slightly different flat colors)
    grid = np.zeros((64, 64, 3), dtype=np.float32)
    rgrid = np.zeros((64, 64), dtype=np.float32)
    n_m = max(len(base_colors), 1)
    for idx in range(n_m):
        c0 = int(idx * 64 / n_m)
        c1 = int((idx + 1) * 64 / n_m)
        col = base_colors[idx] if idx < len(base_colors) else (0.7, 0.7, 0.7)
        rv = rough_vals[idx] if idx < len(rough_vals) else 0.5
        grid[:, c0:c1, :] = col
        rgrid[:, c0:c1] = rv
    return {
        "albedo_rgb": grid,
        "roughness": rgrid,
        "source": "blender_flat_bsdf",
    }


def _merge_parts_for_mesh_audit(parts: list[dict]):
    """Merge multiple part meshes into one combined (verts, faces, sharp_edges) for aggregate audits."""
    v_chunks = []
    f_all = []
    s_all = set()
    offset = 0
    for p in parts:
        v = p["verts"]
        if len(v) == 0:
            continue
        v_chunks.append(v)
        for f in p["faces"]:
            f_all.append(tuple(int(i) + offset for i in f))
        if p.get("sharp_edges"):
            for e in p["sharp_edges"]:
                s_all.add(_norm_edge(int(e[0]) + offset, int(e[1]) + offset))
        offset += len(v)
    if not v_chunks:
        return np.zeros((0, 3), dtype=np.float64), [], None
    return np.vstack(v_chunks), f_all, (s_all if s_all else None)


def _extract_sharp_edges_if_blender(obj):
    """Extract explicit sharp edges from a Blender object if available."""
    try:
        import bmesh  # noqa: PLC0415

        bm = bmesh.new()
        bm.from_mesh(obj.data)
        bm.verts.ensure_lookup_table()
        sharp = set()
        cos_30 = math.cos(math.radians(SHARP_DIHEDRAL_DEG))
        for e in bm.edges:
            is_s = not e.smooth
            if not is_s and len(e.link_faces) == 2:
                n0, n1 = e.link_faces[0].normal, e.link_faces[1].normal
                if n0.length > 0.5 and n1.length > 0.5 and n0.dot(n1) <= cos_30:
                    is_s = True
            if is_s:
                sharp.add(_norm_edge(e.verts[0].index, e.verts[1].index))
        bm.free()
        return sharp
    except Exception:
        return None


# ---------------------------------------------------------------------------
# 6. Craft Audit v2: UV Distortion, Wear Restraint, Trim Grounding & 60/30/10 Balance
# ---------------------------------------------------------------------------

UV_STRETCH_LIMIT = 1.45
UV_STRETCH_AREA_SHARE_LIMIT = 0.10
WEAR_FLAT_CURVATURE_LIMIT = 0.56
WEAR_FLAT_BLEED_LIMIT = 0.08
PRIMER_BARE_RATIO_LIMIT = 1.80

_TRIM_MATERIAL_TOKENS = (
    "trim",
    "tiling",
    "tile_",
    "_tile",
    "decal_strip",
    "atlas_strip",
    "trimsheet",
    "trim_sheet",
)

_GROUND_UV_TOKENS = (
    "uv_ground",
    "ground",
    "ao",
    "lightmap",
    "uv1",
    "uv_1",
    "bake",
)

_GROUND_IMG_TOKENS = (
    "ao",
    "ambient",
    "occlusion",
    "ground",
    "cavity",
    "dirt",
    "orm",
    "arm",
    "curv",
)


def _extract_uv_triangles(item) -> tuple[np.ndarray, np.ndarray, bool]:
    """Return ``(tri_3d (T,3,3), tri_uv (T,3,2), has_uvs)`` from a Blender object or dict."""
    # Pure-Python dict input
    if isinstance(item, dict):
        if "tri_3d" in item and "tri_uv" in item:
            t3 = np.asarray(item["tri_3d"], dtype=np.float64).reshape(-1, 3, 3)
            tu = np.asarray(item["tri_uv"], dtype=np.float64).reshape(-1, 3, 2)
            return t3, tu, len(t3) > 0 and len(tu) == len(t3)

        verts = np.asarray(item.get("verts", []), dtype=np.float64).reshape(-1, 3)
        faces = [tuple(int(i) for i in f) for f in item.get("faces", []) if len(f) >= 3]
        face_uvs = item.get("face_uvs")
        uvs = item.get("uvs")
        if face_uvs is not None and len(faces) == len(face_uvs):
            t3_list = []
            tu_list = []
            for poly, fuv in zip(faces, face_uvs):
                p = verts[np.asarray(poly, dtype=np.int64)]
                u = np.asarray(fuv, dtype=np.float64).reshape(-1, 2)
                if len(u) != len(poly):
                    continue
                for k in range(1, len(poly) - 1):
                    t3_list.append((p[0], p[k], p[k + 1]))
                    tu_list.append((u[0], u[k], u[k + 1]))
            if t3_list:
                return np.asarray(t3_list, dtype=np.float64), np.asarray(tu_list, dtype=np.float64), True
            return np.zeros((0, 3, 3)), np.zeros((0, 3, 2)), False

        if uvs is None or len(verts) == 0 or len(faces) == 0:
            return np.zeros((0, 3, 3)), np.zeros((0, 3, 2)), False

        uv_arr = np.asarray(uvs, dtype=np.float64).reshape(-1, 2)
        total_loops = sum(len(f) for f in faces)
        t3_list = []
        tu_list = []
        if len(uv_arr) == len(verts):
            # Per-vertex UVs
            for poly in faces:
                p = verts[np.asarray(poly, dtype=np.int64)]
                u = uv_arr[np.asarray(poly, dtype=np.int64)]
                for k in range(1, len(poly) - 1):
                    t3_list.append((p[0], p[k], p[k + 1]))
                    tu_list.append((u[0], u[k], u[k + 1]))
        elif len(uv_arr) == total_loops:
            # Per-loop UVs
            off = 0
            for poly in faces:
                m = len(poly)
                p = verts[np.asarray(poly, dtype=np.int64)]
                u = uv_arr[off : off + m]
                off += m
                for k in range(1, m - 1):
                    t3_list.append((p[0], p[k], p[k + 1]))
                    tu_list.append((u[0], u[k], u[k + 1]))
        else:
            return np.zeros((0, 3, 3)), np.zeros((0, 3, 2)), False

        if not t3_list:
            return np.zeros((0, 3, 3)), np.zeros((0, 3, 2)), False
        return np.asarray(t3_list, dtype=np.float64), np.asarray(tu_list, dtype=np.float64), True

    # Blender mesh object
    if hasattr(item, "data") and hasattr(item, "matrix_world") and getattr(item, "type", "MESH") == "MESH":
        me = item.data
        uv_layers = getattr(me, "uv_layers", None)
        if not uv_layers or len(uv_layers) == 0:
            return np.zeros((0, 3, 3)), np.zeros((0, 3, 2)), False
        # For Dual-UV grounded trim meshes, evaluate unique metric aspect distortion on UV_Ground
        # (UVMap is intentionally snapped to narrow horizontal trim strips while UV_Ground is 1:1 metric).
        uv_layer = uv_layers.get("UV_Ground") if (item.get("trim_role") and "UV_Ground" in uv_layers) else None
        if uv_layer is None:
            uv_layer = uv_layers.active or uv_layers[0]
        if uv_layer is None or len(uv_layer.data) == 0:
            return np.zeros((0, 3, 3)), np.zeros((0, 3, 2)), False

        mw = item.matrix_world
        verts = np.array([tuple(mw @ v.co) for v in me.vertices], dtype=np.float64).reshape(-1, 3)
        loop_uvs = np.empty(len(me.loops) * 2, dtype=np.float32)
        uv_layer.data.foreach_get("uv", loop_uvs)
        loop_uvs = loop_uvs.reshape(-1, 2).astype(np.float64)

        t3_list = []
        tu_list = []
        for poly in me.polygons:
            lstart = poly.loop_start
            ltotal = poly.loop_total
            if ltotal < 3:
                continue
            v_ids = [me.loops[lstart + k].vertex_index for k in range(ltotal)]
            p = verts[v_ids]
            u = loop_uvs[lstart : lstart + ltotal]
            for k in range(1, ltotal - 1):
                t3_list.append((p[0], p[k], p[k + 1]))
                tu_list.append((u[0], u[k], u[k + 1]))
        if not t3_list:
            return np.zeros((0, 3, 3)), np.zeros((0, 3, 2)), False
        return np.asarray(t3_list, dtype=np.float64), np.asarray(tu_list, dtype=np.float64), True

    return np.zeros((0, 3, 3)), np.zeros((0, 3, 2)), False


def _weighted_quantile(values: np.ndarray, weights: np.ndarray, q: float) -> float:
    if len(values) == 0:
        return 1.0
    order = np.argsort(values)
    v = values[order]
    w = weights[order]
    cw = np.cumsum(w)
    tot = float(cw[-1])
    if tot <= 1e-18:
        return float(np.quantile(v, q))
    idx = int(np.searchsorted(cw, q * tot, side="left"))
    return float(v[min(idx, len(v) - 1)])


def audit_uv_distortion(objs_or_uv_data) -> dict:
    """Measure area-weighted per-face UV aspect stretch ``max(su/sv, sv/su)``.

    Flags >10% surface area exceeding 1.45x stretch (immediately catches stretched
    leatherette/wood/trim projections such as 7:1 aspect distortion).
    """
    if objs_or_uv_data is None:
        items = []
    elif isinstance(objs_or_uv_data, (list, tuple)):
        items = list(objs_or_uv_data)
    else:
        items = [objs_or_uv_data]

    t3_chunks = []
    tu_chunks = []
    any_uvs = False
    for it in items:
        t3, tu, has_uv = _extract_uv_triangles(it)
        if has_uv and len(t3) > 0:
            any_uvs = True
            t3_chunks.append(t3)
            tu_chunks.append(tu)

    if not any_uvs:
        return {
            "score": 100.0,
            "has_uvs": False,
            "triangles_evaluated": 0,
            "stretched_area_share": 0.0,
            "severe_stretch_area_share": 0.0,
            "degenerate_uv_area_share": 0.0,
            "p50_stretch": 1.0,
            "p90_stretch": 1.0,
            "max_stretch": 1.0,
            "tells": [],
        }

    tri3 = np.concatenate(t3_chunks, axis=0)
    triu = np.concatenate(tu_chunks, axis=0)

    e1 = tri3[:, 1, :] - tri3[:, 0, :]
    e2 = tri3[:, 2, :] - tri3[:, 0, :]
    cross = np.cross(e1, e2)
    area3 = 0.5 * np.linalg.norm(cross, axis=1)
    valid = area3 > 1e-12
    if not np.any(valid):
        return {
            "score": 100.0,
            "has_uvs": True,
            "triangles_evaluated": 0,
            "stretched_area_share": 0.0,
            "severe_stretch_area_share": 0.0,
            "degenerate_uv_area_share": 0.0,
            "p50_stretch": 1.0,
            "p90_stretch": 1.0,
            "max_stretch": 1.0,
            "tells": [],
        }

    e1 = e1[valid]
    e2 = e2[valid]
    area3 = area3[valid]
    du1 = triu[valid, 1, :] - triu[valid, 0, :]
    du2 = triu[valid, 2, :] - triu[valid, 0, :]

    # Orthonormal 2D local coordinates of each 3D triangle: (x1, 0) and (x2, y2)
    x1 = np.linalg.norm(e1, axis=1)
    t1 = e1 / np.maximum(x1[:, None], 1e-12)
    x2 = np.sum(e2 * t1, axis=1)
    e2_perp = e2 - x2[:, None] * t1
    y2 = np.linalg.norm(e2_perp, axis=1)

    ok_geom = (x1 > 1e-12) & (y2 > 1e-12)
    area3 = area3[ok_geom]
    x1 = x1[ok_geom]
    x2 = x2[ok_geom]
    y2 = y2[ok_geom]
    du1 = du1[ok_geom]
    du2 = du2[ok_geom]

    # Columns of 2x2 Jacobian J = d(u,v)/d(x,y)
    j0 = du1 / x1[:, None]
    j1 = (du2 - (x2 / x1)[:, None] * du1) / y2[:, None]

    # Singular values su, sv of 2x2 Jacobian J via eigenvalues of J^T J
    a = np.sum(j0 * j0, axis=1)
    b = np.sum(j1 * j1, axis=1)
    c = np.sum(j0 * j1, axis=1)
    tr = a + b
    disc = np.sqrt(np.maximum((a - b) ** 2 + 4.0 * c * c, 0.0))
    l1 = np.maximum(0.5 * (tr + disc), 0.0)
    l2 = np.maximum(0.5 * (tr - disc), 0.0)
    su = np.sqrt(l1)
    sv = np.sqrt(l2)

    uv_area2 = 0.5 * np.abs(du1[:, 0] * du2[:, 1] - du1[:, 1] * du2[:, 0])
    degen_uv = (uv_area2 < 1e-12) | (sv < 1e-9) | (su < 1e-9)
    stretch = np.where(degen_uv, 50.0, np.clip(su / np.maximum(sv, 1e-12), 1.0, 50.0))

    tot_area = float(np.sum(area3))
    stretched_share = float(np.sum(area3[stretch > UV_STRETCH_LIMIT]) / max(tot_area, 1e-18))
    severe_share = float(np.sum(area3[stretch > 2.5]) / max(tot_area, 1e-18))
    degen_share = float(np.sum(area3[degen_uv]) / max(tot_area, 1e-18))
    p50 = _weighted_quantile(stretch, area3, 0.50)
    p90 = _weighted_quantile(stretch, area3, 0.90)
    max_s = float(np.max(stretch))

    score = 100.0
    tells: list[str] = []

    if stretched_share > UV_STRETCH_AREA_SHARE_LIMIT:
        # Strict penalty proportional to stretched surface share & severity
        excess = stretched_share - UV_STRETCH_AREA_SHARE_LIMIT
        score -= min(55.0, 14.0 + excess * 75.0)
        if p90 > 2.0:
            score -= min(28.0, (p90 - 1.45) * 7.5)
        tells.append(
            f"UV aspect stretch distortion ({stretched_share * 100:.1f}% of surface area > {UV_STRETCH_LIMIT:.2f}x, "
            f"p90={p90:.2f}x, max={max_s:.1f}x) — re-unwrap with conformal seams / cube projection"
        )
    elif p90 > 1.85:
        score -= min(18.0, (p90 - 1.45) * 18.0)
        tells.append(f"Localized UV stretch spikes (p90={p90:.2f}x, max={max_s:.1f}x)")

    if degen_share > 0.02:
        score -= min(25.0, degen_share * 120.0)
        tells.append(f"Collapsed/zero-area UV faces ({degen_share * 100:.1f}% of surface area)")

    score = round(max(0.0, min(100.0, score)), 2)
    return {
        "score": score,
        "has_uvs": True,
        "triangles_evaluated": int(len(stretch)),
        "stretched_area_share": round(stretched_share, 4),
        "severe_stretch_area_share": round(severe_share, 4),
        "degenerate_uv_area_share": round(degen_share, 4),
        "p50_stretch": round(p50, 3),
        "p90_stretch": round(p90, 3),
        "max_stretch": round(max_s, 3),
        "tells": tells,
    }


def _resize_2d_nearest(arr: np.ndarray, target_hw: tuple[int, int]) -> np.ndarray:
    h, w = target_hw
    if arr.shape[:2] == (h, w):
        return arr
    ys = np.linspace(0, arr.shape[0] - 1, h).astype(np.int64)
    xs = np.linspace(0, arr.shape[1] - 1, w).astype(np.int64)
    if arr.ndim == 3:
        return arr[np.ix_(ys, xs, np.arange(arr.shape[2]))]
    return arr[np.ix_(ys, xs)]


def audit_wear_restraint(
    albedo_rgb,
    wear_mask,
    curvature=None,
    primer_mask=None,
    bare_mask=None,
) -> dict:
    """Detect mid-panel camo wear bleed and primer band dominance.

    Flags:
      - >8% of wear occurring on flat/low-curvature regions (``curvature < 0.56``)
        or >8% of flat area covered by wear bleed
      - Primer band dominance where ``primer_area > 1.8 * bare_area``
      - Excessive global wear coverage (>45% of surface looks like camo blotches)
    """
    alb = _to_unit_float(albedo_rgb)
    if alb.ndim == 2:
        alb = np.stack([alb, alb, alb], axis=-1)
    if alb.ndim != 3 or alb.shape[2] < 3:
        raise ValueError(f"albedo_rgb must be (H, W, 3+), got {alb.shape}")
    alb = alb[:, :, :3]

    wm = _to_unit_float(wear_mask)
    if wm.ndim == 3:
        wm = wm[:, :, 0]
    hw = wm.shape[:2]
    if alb.shape[:2] != hw:
        alb = _resize_2d_nearest(alb, hw)

    wear_bin = wm > 0.25
    wear_coverage = float(np.mean(wear_bin))
    wear_sum = float(np.sum(wm))

    flat_wear_bleed_ratio = 0.0
    flat_area_wear_share = 0.0
    curvature_provided = curvature is not None

    if curvature is not None:
        curv = _to_unit_float(curvature)
        if curv.ndim == 3:
            curv = curv[:, :, 0]
        if curv.shape[:2] != hw:
            curv = _resize_2d_nearest(curv, hw)
        flat_mask = curv < WEAR_FLAT_CURVATURE_LIMIT
        n_flat = int(np.sum(flat_mask))
        if wear_sum > 1e-8:
            flat_wear_bleed_ratio = float(np.sum(wm * flat_mask) / wear_sum)
        if n_flat > 0:
            flat_area_wear_share = float(np.sum(wear_bin & flat_mask) / float(n_flat))

    primer_area = None
    bare_area = None
    primer_to_bare_ratio = None
    if primer_mask is not None and bare_mask is not None:
        pm = _to_unit_float(primer_mask)
        bm = _to_unit_float(bare_mask)
        if pm.ndim == 3:
            pm = pm[:, :, 0]
        if bm.ndim == 3:
            bm = bm[:, :, 0]
        if pm.shape[:2] != hw:
            pm = _resize_2d_nearest(pm, hw)
        if bm.shape[:2] != hw:
            bm = _resize_2d_nearest(bm, hw)
        primer_area = float(np.mean(pm > 0.25))
        bare_area = float(np.mean(bm > 0.25))
        if bare_area > 1e-6:
            primer_to_bare_ratio = primer_area / bare_area
        elif primer_area > 1e-4:
            primer_to_bare_ratio = 99.0
        else:
            primer_to_bare_ratio = 0.0

    # Albedo contrast check between worn and unworn regions
    albedo_wear_delta = 0.0
    if np.any(wear_bin) and np.any(~wear_bin):
        albedo_wear_delta = float(np.linalg.norm(alb[wear_bin].mean(axis=0) - alb[~wear_bin].mean(axis=0)))

    score = 100.0
    tells: list[str] = []

    if curvature_provided:
        bleed_metric = max(flat_wear_bleed_ratio, flat_area_wear_share)
        if bleed_metric > WEAR_FLAT_BLEED_LIMIT:
            excess = bleed_metric - WEAR_FLAT_BLEED_LIMIT
            score -= min(48.0, 14.0 + excess * 75.0)
            tells.append(
                f"Mid-panel camo wear bleed ({flat_wear_bleed_ratio * 100:.1f}% of wear on flat curv<{WEAR_FLAT_CURVATURE_LIMIT:.2f}, "
                f"{flat_area_wear_share * 100:.1f}% flat area affected) — tighten curvature mask onto convex edges"
            )

    if primer_to_bare_ratio is not None and primer_area is not None and primer_area > 0.005:
        if primer_to_bare_ratio > PRIMER_BARE_RATIO_LIMIT:
            score -= min(34.0, 12.0 + (primer_to_bare_ratio - PRIMER_BARE_RATIO_LIMIT) * 10.0)
            tells.append(
                f"Primer band dominance (primer/bare ratio={primer_to_bare_ratio:.2f}x > {PRIMER_BARE_RATIO_LIMIT:.1f}x) "
                f"— narrow primer halo around bare metal edge chips"
            )

    if wear_coverage > 0.45:
        score -= min(30.0, (wear_coverage - 0.45) * 70.0)
        tells.append(
            f"Over-weathered surface ({wear_coverage * 100:.1f}% wear coverage) — reads as noisy camo instead of restrained edge wear"
        )

    score = round(max(0.0, min(100.0, score)), 2)
    return {
        "score": score,
        "wear_coverage": round(wear_coverage, 4),
        "curvature_provided": bool(curvature_provided),
        "flat_wear_bleed_ratio": round(flat_wear_bleed_ratio, 4),
        "flat_area_wear_share": round(flat_area_wear_share, 4),
        "primer_area": round(primer_area, 4) if primer_area is not None else None,
        "bare_area": round(bare_area, 4) if bare_area is not None else None,
        "primer_to_bare_ratio": round(primer_to_bare_ratio, 3) if primer_to_bare_ratio is not None else None,
        "albedo_wear_delta": round(albedo_wear_delta, 4),
        "tells": tells,
    }


def _inspect_trim_grounding_item(item, idx: int) -> dict | None:
    """Inspect a Blender mesh object or descriptor dict for trim-sheet UVs & grounding AO."""
    # Pure-Python descriptor dict (for fast unit tests & offline checks)
    if isinstance(item, dict):
        name = str(item.get("name", f"part_{idx}"))
        trim_prop = bool(item.get("trim_role"))
        mat_names = [str(m).lower() for m in item.get("materials", [])]
        mat_is_trim = any(any(tok in mn for tok in _TRIM_MATERIAL_TOKENS) for mn in mat_names)
        uv_arr = item.get("uvs")
        uv_outside = False
        if uv_arr is not None:
            u = np.asarray(uv_arr, dtype=np.float64).reshape(-1, 2)
            if len(u) > 0:
                uv_outside = bool(np.any(u < -0.02) or np.any(u > 1.02))
        if not (trim_prop or mat_is_trim or uv_outside):
            return None

        uv_layers = [str(n) for n in item.get("uv_layers", [])]
        has_ground_uv = len(uv_layers) >= 2 or any(
            any(tok in ln.lower() for tok in _GROUND_UV_TOKENS) for ln in uv_layers
        )
        has_ground_img = bool(item.get("has_ground_ao_image") or item.get("has_baked_ao"))
        has_vcol = bool(item.get("has_vertex_ao") or item.get("color_attributes"))
        return {
            "name": name,
            "is_trim": True,
            "uv_outside_01": uv_outside,
            "has_ground_uv": has_ground_uv,
            "has_ground_img": has_ground_img,
            "has_vcol": has_vcol,
            "grounded": bool(has_ground_uv or has_ground_img or has_vcol),
        }

    # Blender object
    if not (hasattr(item, "data") and getattr(item, "type", "") == "MESH" and item.data is not None):
        return None
    me = item.data
    name = str(item.name)

    # 1. Detect trim usage: custom prop `trim_role`, trim-named material, or UVs outside [0, 1]
    trim_prop = bool(item.get("trim_role")) if hasattr(item, "get") else False
    mats = [m for m in getattr(me, "materials", []) if m is not None]
    mat_is_trim = any(any(tok in m.name.lower() for tok in _TRIM_MATERIAL_TOKENS) for m in mats)

    uv_layers = list(getattr(me, "uv_layers", []))
    uv_outside = False
    if uv_layers and len(me.loops) > 0:
        uv0 = me.uv_layers.active or uv_layers[0]
        buf = np.empty(len(me.loops) * 2, dtype=np.float32)
        uv0.data.foreach_get("uv", buf)
        if len(buf) > 0:
            uv_outside = bool(np.any(buf < -0.02) or np.any(buf > 1.02))

    if not (trim_prop or mat_is_trim or uv_outside):
        return None

    # 2. Check grounding channels: UV_Ground / 2+ UV layers, baked AO image/node, or vertex color AO
    uv_names = [u.name.lower() for u in uv_layers]
    has_ground_uv = len(uv_layers) >= 2 or any(
        any(tok in un for tok in _GROUND_UV_TOKENS) for un in uv_names
    )

    has_ground_img = False
    for m in mats:
        if not (m.use_nodes and m.node_tree):
            continue
        for node in m.node_tree.nodes:
            if node.type == "TEX_IMAGE" and node.image is not None:
                lbl = (node.image.name + " " + node.name + " " + getattr(node, "label", "")).lower()
                if any(tok in lbl for tok in _GROUND_IMG_TOKENS):
                    has_ground_img = True
                    break
            elif node.type == "AMBIENT_OCCLUSION":
                # Live AO node wired into shader counts as grounding only if linked out
                if any(out.is_linked for out in node.outputs):
                    has_ground_img = True
                    break
        if has_ground_img:
            break

    color_attrs = list(getattr(me, "color_attributes", []))
    has_vcol = len(color_attrs) > 0

    return {
        "name": name,
        "is_trim": True,
        "uv_outside_01": uv_outside,
        "has_ground_uv": has_ground_uv,
        "has_ground_img": has_ground_img,
        "has_vcol": has_vcol,
        "grounded": bool(has_ground_uv or has_ground_img or has_vcol),
    }


def audit_trim_grounding(objs) -> dict:
    """Verify meshes using repeating/trim-sheet UVs carry secondary UV1 AO/grounding."""
    if objs is None:
        items = []
    elif isinstance(objs, (list, tuple)):
        items = list(objs)
    else:
        items = [objs]

    trim_records = []
    for i, it in enumerate(items):
        rec = _inspect_trim_grounding_item(it, i)
        if rec is not None:
            trim_records.append(rec)

    if not trim_records:
        return {
            "score": 100.0,
            "trim_meshes_checked": 0,
            "ungrounded_trim_meshes": [],
            "grounded_trim_meshes": [],
            "tells": [],
        }

    ungrounded = [r["name"] for r in trim_records if not r["grounded"]]
    grounded = [r["name"] for r in trim_records if r["grounded"]]
    ratio = len(grounded) / float(len(trim_records))
    score = round(100.0 * ratio, 2)
    tells: list[str] = []
    if ungrounded:
        sample = ", ".join(ungrounded[:4])
        tells.append(
            f"Ungrounded repeating trim wallpaper on {len(ungrounded)}/{len(trim_records)} mesh(es) ({sample}) "
            f"— add secondary UV_Ground + baked AO/grime or vertex AO grounding"
        )
    return {
        "score": score,
        "trim_meshes_checked": int(len(trim_records)),
        "ungrounded_trim_meshes": ungrounded,
        "grounded_trim_meshes": grounded,
        "tells": tells,
    }


def audit_detail_rest_balance(objs) -> dict:
    """Measure 60/30/10 primary quiet surface area vs secondary forms vs small greeble clutter."""
    if objs is None:
        items = []
    elif isinstance(objs, (list, tuple)):
        items = list(objs)
    else:
        items = [objs]

    parts = []
    for i, it in enumerate(items):
        rec = _extract_part_record(it, i)
        if len(rec["verts"]) > 0 and len(rec["faces"]) > 0:
            parts.append(rec)

    if not parts:
        return {
            "score": 0.0,
            "primary_quiet_ratio": 0.0,
            "secondary_ratio": 0.0,
            "tertiary_greeble_ratio": 0.0,
            "greeble_part_count": 0,
            "total_parts": 0,
            "tells": ["No valid geometry provided for 60/30/10 detail/rest balance audit"],
        }

    all_v = np.vstack([p["verts"] for p in parts])
    total_span = float(np.linalg.norm(all_v.max(axis=0) - all_v.min(axis=0)))
    total_span = max(total_span, 1e-9)

    primary_area = 0.0
    secondary_area = 0.0
    tertiary_area = 0.0
    greeble_part_count = 0

    for p in parts:
        verts = p["verts"]
        faces = p["faces"]
        topo = _build_topology_tables(verts, faces)
        areas = topo["areas"]
        p_area = float(np.sum(areas))
        if p_area <= 1e-12:
            continue

        span = float(np.linalg.norm(verts.max(axis=0) - verts.min(axis=0)))
        rel_span = span / total_span

        # Face-level quiet vs busy classification on this part
        edge_dih = topo["edge_dihedrals"]
        med_face_area = float(np.median(areas[areas > 1e-12])) if np.any(areas > 1e-12) else p_area
        quiet_face_area = 0.0
        busy_face_area = 0.0
        for fi, poly in enumerate(topo["polys"]):
            m = len(poly)
            max_dih = max(
                (edge_dih.get(_norm_edge(poly[k], poly[(k + 1) % m]), 0.0) for k in range(m)),
                default=0.0,
            )
            # Small high-crease facets read as high-frequency detail; broad low-crease faces read as quiet rest
            if max_dih >= 35.0 and areas[fi] <= med_face_area * 0.65:
                busy_face_area += float(areas[fi])
            else:
                quiet_face_area += float(areas[fi])

        if len(parts) == 1:
            # Monolithic mesh: classify purely by face area tiers & crease busyness
            big_thresh = med_face_area * 1.4
            small_thresh = med_face_area * 0.45
            pri_f = float(np.sum(areas[areas >= big_thresh]))
            ter_f = float(np.sum(areas[areas <= small_thresh]))
            sec_f = max(0.0, p_area - pri_f - ter_f)
            # Blend with face quietness
            primary_area += 0.5 * (pri_f + quiet_face_area)
            tertiary_area += 0.5 * (ter_f + busy_face_area)
            secondary_area += max(0.0, p_area - 0.5 * (pri_f + quiet_face_area) - 0.5 * (ter_f + busy_face_area))
        else:
            if rel_span < 0.12:
                greeble_part_count += 1
                tertiary_area += p_area
            elif rel_span < 0.34:
                secondary_area += quiet_face_area * 0.85
                tertiary_area += busy_face_area + quiet_face_area * 0.15
            else:
                primary_area += quiet_face_area
                secondary_area += busy_face_area * 0.70
                tertiary_area += busy_face_area * 0.30

    tot_area = max(primary_area + secondary_area + tertiary_area, 1e-12)
    pri_r = primary_area / tot_area
    sec_r = secondary_area / tot_area
    ter_r = tertiary_area / tot_area

    # Also detect sheer greeble-count spam (e.g., >16 tiny scattered greebles dominating part count)
    greeble_count_share = greeble_part_count / float(len(parts))

    score = 100.0
    tells: list[str] = []

    if ter_r > 0.30 or pri_r < 0.38 or (greeble_part_count >= 12 and greeble_count_share > 0.75 and pri_r < 0.55):
        pen = min(45.0, max(0.0, ter_r - 0.25) * 90.0 + max(0.0, 0.42 - pri_r) * 80.0 + (10.0 if greeble_part_count >= 12 else 0.0))
        score -= max(18.0, pen)
        tells.append(
            f"Over-greebled detail clutter (Primary quiet {pri_r * 100:.0f}% / Secondary {sec_r * 100:.0f}% / "
            f"Tertiary {ter_r * 100:.0f}%, {greeble_part_count} tiny greeble parts) — restore 60/30/10 visual rest zones"
        )
    elif pri_r > 0.92 and ter_r < 0.015 and len(parts) <= 2:
        score -= 14.0
        tells.append(
            f"Overly bare massing ({pri_r * 100:.0f}% quiet surface, <2% focal detail) — add deliberate secondary/tertiary accents"
        )

    score = round(max(0.0, min(100.0, score)), 2)
    return {
        "score": score,
        "primary_quiet_ratio": round(pri_r, 4),
        "secondary_ratio": round(sec_r, 4),
        "tertiary_greeble_ratio": round(ter_r, 4),
        "greeble_part_count": int(greeble_part_count),
        "total_parts": int(len(parts)),
        "tells": tells,
    }


_GENERIC_FALLBACK_ARCHETYPES = frozenset({
    "mechanical_prop",
    "generic",
    "generic_box",
    "generic_prop",
    "box",
    "fallback",
    "unknown",
})

_PART_GRAPH_FALLBACK_ARCHETYPES = frozenset({
    "part_graph",
    "part_graph_fallback",
    "ood_part_graph",
})

_SPECIFIC_PROMPT_DOMAINS: tuple[tuple[str, tuple[str, ...]], ...] = (
    ("street_lamp", ("street lamp", "streetlamp", "lamppost", "lamp post", "streetlight", "street light")),
    ("bladed_weapon", ("broadsword", "longsword", "greatsword", "shortsword", "sword", "dagger", "katana", "scimitar", "rapier", "blade", "battleaxe", "battle axe", "halberd", "spear", "axe", "mace")),
    ("seating_furniture", ("armchair", "chair", "stool", "bench", "throne", "barstool", "taboret", "seat")),
    ("ranged_weapon", ("plasma rifle", "laser rifle", "assault rifle", "sniper rifle", "rifle", "blaster", "carbine", "shotgun", "pistol", "handgun", "revolver", "smg", "crossbow")),
    ("architectural_arch", ("archway", "arch", "portal", "doorway", "gateway", "gate", "colonnade")),
    ("vessel_bottle", ("apothecary bottle", "potion bottle", "bottle", "flask", "potion", "apothecary", "vase", "jar", "amphora", "jug", "decanter", "carafe", "vial")),
    ("articulated_hand", ("robotic hand", "mechanical hand", "cybernetic hand", "prosthetic hand", "gauntlet", "prosthetic", "hand")),
    ("industrial_vehicle", ("forklift", "fork lift", "skid steer", "loader", "tractor", "rover", "hand truck", "cart", "bulldozer", "excavator")),
    ("optical_instrument", ("telescope", "spyglass", "monocular", "binoculars", "microscope", "refractor", "scope")),
    ("pack_container", ("backpack", "rucksack", "knapsack", "satchel", "duffel", "field pack", "messenger bag", "bag", "pack")),
    ("pressure_gauge", ("pressure gauge", "manometer", "barometer", "gauge", "dial")),
    ("lantern", ("oil lantern", "field lantern", "hand lantern", "camp lantern", "lantern", "hurricane lamp", "table lamp", "desk lamp", "lamp")),
)

_GENERIC_PROMPT_HINTS = (
    "generic",
    "mechanical prop",
    "test box",
    "cube",
    "junction box",
    "control box",
    "housing unit",
    "placeholder",
)


def _match_prompt_domain(prompt_text: str | None) -> str | None:
    """Return the specific semantic domain implied by `prompt_text`, or None if genuinely generic."""
    if not prompt_text:
        return None
    import re  # noqa: PLC0415

    text = " " + re.sub(r"[^a-z0-9]+", " ", str(prompt_text).lower()).strip() + " "
    if not text.strip():
        return None
    for domain, phrases in _SPECIFIC_PROMPT_DOMAINS:
        for phrase in phrases:
            if " " in phrase and f" {phrase} " in text:
                return domain
    for domain, phrases in _SPECIFIC_PROMPT_DOMAINS:
        for phrase in phrases:
            if " " not in phrase and f" {phrase} " in text:
                return domain
    return None


def audit_archetype_coherence(
    archetype_used: str | None,
    prompt_text: str | None = None,
    fallback_mode: str | None = None,
) -> dict:
    """Detect semantic collapse when a specific user prompt falls back to a generic box or OOD part_graph.

    Closes the blind spot where identical beveled `mechanical_prop` boxes posing as a sword,
    chair, archway, forklift, or backpack previously passed with Grade A (90+), while also
    recognizing `fallback_mode='part_graph'` OOD synthesis honestly (capped <= 64.0 C- rather
    than faking an A, yet distinctly above identical generic box collapse <= 54.0 D).
    """
    arch = str(archetype_used or "").strip().lower()
    prompt = str(prompt_text or "").strip()
    fb_mode = str(fallback_mode or "").strip().lower()
    is_part_graph = (fb_mode == "part_graph") or (arch in _PART_GRAPH_FALLBACK_ARCHETYPES)

    if not arch and not prompt and not is_part_graph:
        return {
            "score": 100.0,
            "coherent": True,
            "fallback_collapsed": False,
            "part_graph_fallback": False,
            "fallback_mode": fb_mode or "none",
            "mismatch": False,
            "archetype_used": arch,
            "expected_domain": None,
            "prompt_text": prompt,
            "tells": [],
        }

    expected = _match_prompt_domain(prompt)
    prompt_low = prompt.lower()
    is_generic_prompt = (expected is None) and (
        not prompt or any(h in prompt_low for h in _GENERIC_PROMPT_HINTS)
    )
    is_fallback = arch in _GENERIC_FALLBACK_ARCHETYPES

    tells: list[str] = []
    coherent = True
    fallback_collapsed = False
    part_graph_fallback = False
    mismatch = False
    score = 100.0

    if is_part_graph:
        coherent = False
        part_graph_fallback = True
        if expected is not None:
            mismatch = True
            score = 58.0
            tells.append(
                f"Part-graph fallback on known domain: prompt {prompt!r} used part_graph fallback "
                f"instead of dedicated {expected!r} archetype — route to domain synthesizer (capped <= 64.0)"
            )
        else:
            score = 62.0
            tells.append(
                f"Out-of-distribution part_graph fallback: prompt {prompt!r} synthesized via multi-part "
                f"part_graph without a dedicated archetype — honest OOD cap (<= 64.0)"
            )
    elif is_fallback and not is_generic_prompt:
        coherent = False
        fallback_collapsed = True
        score = 25.0
        target_hint = f" (expected {expected!r})" if expected else ""
        tells.append(
            f"Semantic archetype collapse: prompt {prompt!r} fell back to generic {arch!r} box{target_hint} "
            f"— synthesize a recognizable domain silhouette instead of a generic placeholder"
        )
    elif expected is not None and arch and expected != arch:
        # Allow legitimate sibling compatibility (e.g. a crate prompt routed to pack_container)
        compatible_pairs = {
            ("pack_container", "crate"),
            ("bladed_weapon", "sword"),
            ("seating_furniture", "chair"),
            ("ranged_weapon", "rifle"),
            ("architectural_arch", "arch"),
            ("vessel_bottle", "bottle"),
            ("articulated_hand", "hand"),
            ("industrial_vehicle", "forklift"),
            ("optical_instrument", "telescope"),
        }
        if (expected, arch) not in compatible_pairs:
            coherent = False
            mismatch = True
            score = 45.0
            tells.append(
                f"Archetype mismatch: prompt {prompt!r} routed to {arch!r} instead of expected {expected!r}"
            )

    resolved_mode = (
        "part_graph"
        if part_graph_fallback
        else ("generic_box" if fallback_collapsed else (fb_mode or "none"))
    )
    return {
        "score": round(float(score), 2),
        "coherent": bool(coherent),
        "fallback_collapsed": bool(fallback_collapsed),
        "part_graph_fallback": bool(part_graph_fallback),
        "fallback_mode": resolved_mode,
        "mismatch": bool(mismatch),
        "archetype_used": arch,
        "expected_domain": expected,
        "prompt_text": prompt,
        "tells": tells,
    }


# ---------------------------------------------------------------------------
# 6b. v8.0 Honest Anti-Brick & Reference Silhouette Gates
# ---------------------------------------------------------------------------

REF_SILHOUETTE_IOU_PASS = 0.72
REF_SILHOUETTE_IOU_SEVERE = 0.55
REF_SILHOUETTE_CAP_MODERATE = 62.0
REF_SILHOUETTE_CAP_SEVERE = 50.0

ANTI_BRICK_FLAT_SLAB_AREA_LIMIT = 0.85
ANTI_BRICK_MIN_PART_AREA_SHARE = 0.06
ANTI_BRICK_FRAGMENTATION_LIMIT = 40
ANTI_BRICK_ENV_FRAGMENTATION_LIMIT = 200
SINGLE_BLOB_AI_SOUP_TRIS_MIN = 8000
SINGLE_BLOB_AI_SOUP_QUAD_RATE_MAX = 0.15
SINGLE_BLOB_AI_SOUP_HARD_CAP = 52.0

_ERGONOMIC_PART_TOKENS = (
    "pistol_grip",
    "foregrip",
    "handguard",
    "hand_guard",
    "grip",
    "handle",
    "stock",
    "hilt",
)

_ERGONOMIC_HARDWARE_EXCLUDE_TOKENS = (
    "boss",
    "collar",
    "ring",
    "pin",
    "screw",
    "bolt",
    "cap",
    "ferrule",
    "washer",
    "bezel",
)

_ERGONOMIC_HARDWARE_SUBSTR_EXCLUDES = (
    "boss",
    "collar",
    "ferrule",
    "washer",
    "bezel",
    "screw",
    "endcap",
)

_ENVIRONMENT_ASSET_KINDS = frozenset({
    "environment",
    "scene",
    "architecture",
    "building",
    "level",
    "world",
    "room",
    "interior",
    "exterior",
})


def _read_png_rgba_pure(path: str) -> np.ndarray:
    """Read a PNG into a uint8 numpy array (PIL when available -> pure-NumPy/zlib -> bpy)."""
    try:
        from PIL import Image  # type: ignore  # noqa: PLC0415

        with Image.open(path) as im:
            return np.asarray(im)
    except Exception:
        pass

    try:
        with open(path, "rb") as fh:
            blob = fh.read()
        if blob.startswith(b"\x89PNG\r\n\x1a\n"):
            pos = 8
            w = h = bit_depth = color_type = interlace = 0
            idat = bytearray()
            while pos + 8 <= len(blob):
                length = struct.unpack(">I", blob[pos : pos + 4])[0]
                ctype = blob[pos + 4 : pos + 8]
                cdata = blob[pos + 8 : pos + 8 + length]
                pos += 12 + length
                if ctype == b"IHDR":
                    w, h, bit_depth, color_type, _, _, interlace = struct.unpack(">IIBBBBB", cdata)
                elif ctype == b"IDAT":
                    idat.extend(cdata)
                elif ctype == b"IEND":
                    break
            if bit_depth == 8 and interlace == 0 and color_type in (0, 2, 4, 6):
                bpp = {0: 1, 2: 3, 4: 2, 6: 4}[color_type]
                raw = zlib.decompress(bytes(idat))
                stride = w * bpp
                out = np.zeros((h, stride), dtype=np.uint8)
                idx = 0
                for y in range(h):
                    flt = raw[idx]
                    idx += 1
                    row = np.frombuffer(raw[idx : idx + stride], dtype=np.uint8).astype(np.int32)
                    idx += stride
                    prev = out[y - 1].astype(np.int32) if y > 0 else np.zeros(stride, dtype=np.int32)
                    if flt == 0:
                        recon = row
                    elif flt == 1:
                        recon = row.copy()
                        for i in range(bpp, stride):
                            recon[i] = (recon[i] + recon[i - bpp]) & 0xFF
                    elif flt == 2:
                        recon = (row + prev) & 0xFF
                    elif flt == 3:
                        recon = row.copy()
                        for i in range(stride):
                            left = recon[i - bpp] if i >= bpp else 0
                            recon[i] = (recon[i] + ((left + prev[i]) >> 1)) & 0xFF
                    elif flt == 4:
                        recon = row.copy()
                        for i in range(stride):
                            a = recon[i - bpp] if i >= bpp else 0
                            b = prev[i]
                            c = prev[i - bpp] if i >= bpp else 0
                            p = a + b - c
                            pa, pb, pc = abs(p - a), abs(p - b), abs(p - c)
                            pr = a if (pa <= pb and pa <= pc) else (b if pb <= pc else c)
                            recon[i] = (recon[i] + pr) & 0xFF
                    else:
                        raise ValueError(f"Unsupported PNG filter type {flt}")
                    out[y] = recon.astype(np.uint8)
                if bpp == 1:
                    return out.reshape(h, w)
                if bpp == 2:
                    ga = out.reshape(h, w, 2)
                    return np.stack([ga[:, :, 0], ga[:, :, 0], ga[:, :, 0], ga[:, :, 1]], axis=-1)
                return out.reshape(h, w, bpp)
    except Exception:
        pass

    try:
        import bpy  # type: ignore  # noqa: PLC0415

        img = bpy.data.images.load(os.path.abspath(path), check_existing=False)
        try:
            w, h = int(img.size[0]), int(img.size[1])
            ch = int(img.channels)
            buf = np.empty(w * h * ch, dtype=np.float32)
            img.pixels.foreach_get(buf)
            arr = buf.reshape(h, w, ch)[::-1]
            return np.clip(np.rint(arr * 255.0), 0, 255).astype(np.uint8)
        finally:
            bpy.data.images.remove(img)
    except Exception as exc:
        raise ValueError(f"Unable to read reference PNG '{path}': {exc}") from exc


def _canonicalize_silhouette_mask(mask: np.ndarray, canvas: int = 128, pad_frac: float = 0.08) -> tuple[np.ndarray, float]:
    """Scale-and-translation center a binary silhouette mask onto a canonical square canvas.

    Preserves true aspect ratio so a mismatched brick/box silhouette cannot cheat IoU
    by stretching onto a sleek reference profile. Returns ``(centered_bool_mask, aspect_ratio)``.
    """
    m = np.asarray(mask, dtype=bool)
    ys, xs = np.nonzero(m)
    if len(ys) == 0:
        return np.zeros((canvas, canvas), dtype=bool), 0.0
    y0, y1 = int(ys.min()), int(ys.max()) + 1
    x0, x1 = int(xs.min()), int(xs.max()) + 1
    bh = max(1, y1 - y0)
    bw = max(1, x1 - x0)
    aspect_ratio = float(bw) / float(bh)

    inner = max(8, int(round(canvas * (1.0 - 2.0 * pad_frac))))
    scale = float(inner) / float(max(bh, bw))
    th = max(1, min(canvas, int(round(bh * scale))))
    tw = max(1, min(canvas, int(round(bw * scale))))

    crop = m[y0:y1, x0:x1]
    sy = np.clip(np.floor((np.arange(th, dtype=np.float64) + 0.5) * (bh / float(th))).astype(np.int64), 0, bh - 1)
    sx = np.clip(np.floor((np.arange(tw, dtype=np.float64) + 0.5) * (bw / float(tw))).astype(np.int64), 0, bw - 1)
    resized = crop[np.ix_(sy, sx)]

    out = np.zeros((canvas, canvas), dtype=bool)
    oy = (canvas - th) // 2
    ox = (canvas - tw) // 2
    out[oy : oy + th, ox : ox + tw] = resized
    return out, aspect_ratio


def _rasterize_canonical_ortho_views(parts: list[dict], res: int = 128) -> list[np.ndarray]:
    """Rasterize canonical Front (-Y), Side (+X), and Top (+Z) orthographic silhouettes."""
    all_v = np.vstack([p["verts"] for p in parts if len(p["verts"]) > 0])
    if len(all_v) == 0:
        return []
    center = 0.5 * (all_v.min(axis=0) + all_v.max(axis=0))
    span = float(np.linalg.norm(all_v.max(axis=0) - all_v.min(axis=0)))
    if span <= 1e-9:
        return []

    tri_list = []
    for p in parts:
        tris = _fan_tris_arr(p["faces"])
        if len(tris) > 0:
            tv = p["verts"][tris]
            if len(tv) > 6000:
                step = max(1, len(tv) // 6000)
                tv = tv[::step]
            tri_list.append(tv)
    if not tri_list:
        return []
    all_tv = np.concatenate(tri_list, axis=0) - center[None, None, :]

    # Canonical ortho basis triples: (right, up) for Front (X,Z), Side (Y,Z), Top (X,Y)
    bases = [
        (np.array([1.0, 0.0, 0.0]), np.array([0.0, 0.0, 1.0])),  # Front / Rear (XZ)
        (np.array([0.0, 1.0, 0.0]), np.array([0.0, 0.0, 1.0])),  # Side (YZ)
        (np.array([1.0, 0.0, 0.0]), np.array([0.0, 1.0, 0.0])),  # Top / Plan (XY)
    ]
    masks: list[np.ndarray] = []
    for right, up in bases:
        px = np.sum(all_tv * right[None, None, :], axis=2)
        py = np.sum(all_tv * up[None, None, :], axis=2)
        px_min, px_max = float(px.min()), float(px.max())
        py_min, py_max = float(py.min()), float(py.max())
        view_span = max(px_max - px_min, py_max - py_min, 1e-9)
        cx_v = 0.5 * (px_min + px_max)
        cy_v = 0.5 * (py_min + py_max)
        scale = (res * 0.84) / view_span
        u = (px - cx_v) * scale + res * 0.5
        v = -(py - cy_v) * scale + res * 0.5

        mask = np.zeros((res, res), dtype=np.float32)
        x0 = np.clip(np.floor(np.min(u, axis=1)).astype(np.int64), 0, res - 1)
        x1 = np.clip(np.ceil(np.max(u, axis=1)).astype(np.int64), 0, res - 1)
        y0 = np.clip(np.floor(np.min(v, axis=1)).astype(np.int64), 0, res - 1)
        y1 = np.clip(np.ceil(np.max(v, axis=1)).astype(np.int64), 0, res - 1)

        for ti in range(len(all_tv)):
            ix0, ix1, iy0, iy1 = int(x0[ti]), int(x1[ti]), int(y0[ti]), int(y1[ti])
            if ix1 < ix0 or iy1 < iy0:
                continue
            if ix1 - ix0 <= 1 and iy1 - iy0 <= 1:
                mask[iy0 : iy1 + 1, ix0 : ix1 + 1] = 1.0
                continue
            u0, u1, u2 = u[ti, 0], u[ti, 1], u[ti, 2]
            v0, v1, v2 = v[ti, 0], v[ti, 1], v[ti, 2]
            area = (u1 - u0) * (v2 - v0) - (v1 - v0) * (u2 - u0)
            if abs(area) < 1e-6:
                continue
            gx = np.arange(ix0, ix1 + 1, dtype=np.float64)[None, :] + 0.5
            gy = np.arange(iy0, iy1 + 1, dtype=np.float64)[:, None] + 0.5
            w0 = (u1 - gx) * (v2 - gy) - (v1 - gy) * (u2 - gx)
            w1 = (u2 - gx) * (v0 - gy) - (v2 - gy) * (u0 - gx)
            w2 = (u0 - gx) * (v1 - gy) - (v0 - gy) * (u1 - gx)
            if area > 0:
                inside = (w0 >= 0) & (w1 >= 0) & (w2 >= 0)
            else:
                inside = (w0 <= 0) & (w1 <= 0) & (w2 <= 0)
            mask[iy0 : iy1 + 1, ix0 : ix1 + 1] = np.maximum(mask[iy0 : iy1 + 1, ix0 : ix1 + 1], inside)
        masks.append(mask)
    return masks


def _rasterize_points_to_ortho_masks(pts: np.ndarray, res: int = 128) -> list[np.ndarray]:
    """Rasterize a (N, 2) or (N, 3) point cloud into orthographic binary silhouette masks."""
    arr = np.asarray(pts, dtype=np.float64)
    if arr.ndim != 2 or len(arr) == 0:
        return []
    pairs = [(0, 1)] if arr.shape[1] == 2 else [(0, 2), (1, 2), (0, 1)]
    masks: list[np.ndarray] = []
    for ax_u, ax_v in pairs:
        pu = arr[:, ax_u]
        pv = arr[:, ax_v]
        u0, u1 = float(pu.min()), float(pu.max())
        v0, v1 = float(pv.min()), float(pv.max())
        span = max(u1 - u0, v1 - v0, 1e-9)
        scale = (res * 0.84) / span
        iu = np.clip(np.rint((pu - 0.5 * (u0 + u1)) * scale + res * 0.5).astype(np.int64), 0, res - 1)
        iv = np.clip(np.rint(-(pv - 0.5 * (v0 + v1)) * scale + res * 0.5).astype(np.int64), 0, res - 1)
        m = np.zeros((res, res), dtype=bool)
        m[iv, iu] = True
        # 3x3 dilation so sparse point clouds form a solid readable silhouette
        pad = np.pad(m, 1, mode="constant", constant_values=False)
        dil = (
            pad[:-2, :-2] | pad[:-2, 1:-1] | pad[:-2, 2:]
            | pad[1:-1, :-2] | pad[1:-1, 1:-1] | pad[1:-1, 2:]
            | pad[2:, :-2] | pad[2:, 1:-1] | pad[2:, 2:]
        )
        masks.append(dil.astype(np.float32))
    return masks


def _extract_candidate_silhouette_masks(render_alpha_or_pts, res: int = 128) -> list[np.ndarray]:
    """Normalize flexible candidate input (alpha mask, RGBA render, PNG path, parts, verts/faces, pts) into binary masks."""
    if render_alpha_or_pts is None:
        return []

    if isinstance(render_alpha_or_pts, (str, os.PathLike)):
        arr = _read_png_rgba_pure(str(render_alpha_or_pts))
        mask, _ = _extract_alpha_and_luma(arr)
        return [mask]

    if isinstance(render_alpha_or_pts, np.ndarray):
        arr = render_alpha_or_pts
        if arr.ndim == 2 and arr.shape[1] in (2, 3) and arr.shape[0] > 3 and arr.dtype.kind == "f" and float(np.nanmax(np.abs(arr))) > 1.001:
            return [m > 0.5 for m in _rasterize_points_to_ortho_masks(arr, res=res)]
        if arr.ndim == 2 and arr.shape[1] in (2, 3) and arr.shape[0] >= 8 and arr.shape[0] != arr.shape[1]:
            return [m > 0.5 for m in _rasterize_points_to_ortho_masks(arr, res=res)]
        mask, _ = _extract_alpha_and_luma(arr)
        return [mask]

    # Tuple of (verts, faces)
    if (
        isinstance(render_alpha_or_pts, tuple)
        and len(render_alpha_or_pts) == 2
        and isinstance(render_alpha_or_pts[1], (list, tuple))
        and not isinstance(render_alpha_or_pts[0], (dict, str, os.PathLike))
        and not hasattr(render_alpha_or_pts[0], "data")
    ):
        v_arr = np.asarray(render_alpha_or_pts[0], dtype=np.float64)
        if v_arr.ndim == 2 and v_arr.shape[1] == 3:
            rec = {"name": "candidate", "verts": v_arr, "faces": list(render_alpha_or_pts[1])}
            return [m > 0.5 for m in _rasterize_canonical_ortho_views([rec], res=res)]

    # Single dict or Blender mesh object
    if isinstance(render_alpha_or_pts, dict) or (
        hasattr(render_alpha_or_pts, "data") and getattr(render_alpha_or_pts, "type", None) == "MESH"
    ):
        rec = _extract_part_record(render_alpha_or_pts, 0)
        if len(rec["verts"]) > 0 and len(rec["faces"]) > 0:
            return [m > 0.5 for m in _rasterize_canonical_ortho_views([rec], res=res)]
        if len(rec["verts"]) > 0:
            return [m > 0.5 for m in _rasterize_points_to_ortho_masks(rec["verts"], res=res)]
        return []

    if isinstance(render_alpha_or_pts, (list, tuple)):
        if len(render_alpha_or_pts) == 0:
            return []
        first = render_alpha_or_pts[0]
        # List of part dicts or Blender mesh objects
        if isinstance(first, dict) or (hasattr(first, "data") and getattr(first, "type", None) == "MESH"):
            parts = []
            for i, it in enumerate(render_alpha_or_pts):
                rec = _extract_part_record(it, i)
                if len(rec["verts"]) > 0 and len(rec["faces"]) > 0:
                    parts.append(rec)
            if parts:
                return [m > 0.5 for m in _rasterize_canonical_ortho_views(parts, res=res)]
            return []
        # List of 2D/3D image views or paths
        if isinstance(first, (np.ndarray, str, os.PathLike)):
            out: list[np.ndarray] = []
            for item in render_alpha_or_pts:
                if isinstance(item, (str, os.PathLike)):
                    m, _ = _extract_alpha_and_luma(_read_png_rgba_pure(str(item)))
                else:
                    m, _ = _extract_alpha_and_luma(np.asarray(item))
                out.append(m)
            return out
        # Point list [[x,y,z], ...] or [[x,y], ...]
        arr = np.asarray(render_alpha_or_pts, dtype=np.float64)
        if arr.ndim == 2 and arr.shape[1] in (2, 3):
            return [m > 0.5 for m in _rasterize_points_to_ortho_masks(arr, res=res)]

    return []


def audit_reference_silhouette(
    render_alpha_or_pts,
    ref_rgba_path,
    *,
    canvas: int = 128,
    allow_horizontal_flip: bool = True,
) -> dict:
    """Compare orthographic 3D silhouette (or rendered alpha mask) against a reference cutout PNG.

    Reads ``ref_rgba_path`` cleanly via PIL when available or pure-NumPy/zlib PNG decoding
    (zero PIL requirement for Blender 5.2 Python 3.13). Computes exact scale-and-translation
    centered **Silhouette IoU** and **Aspect-Ratio Parity**, applying honest hard caps when
    the 3D model drifts from the concept silhouette:
      - ``silhouette_iou < 0.72`` -> cap ``<= 62.0`` (C-)
      - ``silhouette_iou < 0.55`` -> cap ``<= 50.0`` (D)
    """
    if isinstance(ref_rgba_path, (str, os.PathLike)):
        ref_arr = _read_png_rgba_pure(str(ref_rgba_path))
        ref_label = os.path.basename(str(ref_rgba_path))
    else:
        ref_arr = np.asarray(ref_rgba_path)
        ref_label = "<array>"

    ref_raw_mask, _ = _extract_alpha_and_luma(ref_arr)
    ref_canon, ref_ar = _canonicalize_silhouette_mask(ref_raw_mask, canvas=int(canvas))

    if not np.any(ref_canon):
        return {
            "score": 0.0,
            "silhouette_iou": 0.0,
            "aspect_ratio_parity": 0.0,
            "ref_aspect_ratio": 0.0,
            "cand_aspect_ratio": 0.0,
            "matched_view_index": -1,
            "flipped_horizontal": False,
            "passed": False,
            "hard_cap": REF_SILHOUETTE_CAP_SEVERE,
            "ref_source": ref_label,
            "tells": [f"Reference silhouette cutout '{ref_label}' has empty foreground alpha"],
        }

    cand_masks = _extract_candidate_silhouette_masks(render_alpha_or_pts, res=int(canvas))
    if not cand_masks:
        return {
            "score": 0.0,
            "silhouette_iou": 0.0,
            "aspect_ratio_parity": 0.0,
            "ref_aspect_ratio": round(ref_ar, 4),
            "cand_aspect_ratio": 0.0,
            "matched_view_index": -1,
            "flipped_horizontal": False,
            "passed": False,
            "hard_cap": REF_SILHOUETTE_CAP_SEVERE,
            "ref_source": ref_label,
            "tells": ["No valid 3D geometry or silhouette mask provided for reference silhouette audit"],
        }

    best_iou = -1.0
    best_ar_parity = 0.0
    best_cand_ar = 0.0
    best_view_idx = 0
    best_flipped = False

    flip_options = (False, True) if allow_horizontal_flip else (False,)
    for v_idx, cmask in enumerate(cand_masks):
        cand_canon, cand_ar = _canonicalize_silhouette_mask(cmask, canvas=int(canvas))
        if not np.any(cand_canon):
            continue
        ar_parity = min(cand_ar, ref_ar) / max(cand_ar, ref_ar, 1e-9)
        for do_flip in flip_options:
            cmp_mask = np.fliplr(cand_canon) if do_flip else cand_canon
            inter = int(np.sum(cmp_mask & ref_canon))
            union = int(np.sum(cmp_mask | ref_canon))
            iou = float(inter) / float(max(union, 1))
            if iou > best_iou:
                best_iou = iou
                best_ar_parity = ar_parity
                best_cand_ar = cand_ar
                best_view_idx = v_idx
                best_flipped = do_flip

    if best_iou < 0.0:
        best_iou = 0.0

    tells: list[str] = []
    hard_cap: float | None = None
    passed = best_iou >= REF_SILHOUETTE_IOU_PASS

    if best_iou < REF_SILHOUETTE_IOU_SEVERE:
        hard_cap = REF_SILHOUETTE_CAP_SEVERE
        score = max(0.0, min(REF_SILHOUETTE_CAP_SEVERE, best_iou / REF_SILHOUETTE_IOU_SEVERE * 48.0))
        tells.append(
            f"Severe silhouette mismatch vs reference '{ref_label}' (IoU={best_iou:.3f} < {REF_SILHOUETTE_IOU_SEVERE:.2f}, "
            f"aspect parity={best_ar_parity:.2f}) — reads as programmer-art brick/wrong proportions (capped <= 50.0 D)"
        )
    elif best_iou < REF_SILHOUETTE_IOU_PASS:
        hard_cap = REF_SILHOUETTE_CAP_MODERATE
        frac = (best_iou - REF_SILHOUETTE_IOU_SEVERE) / max(REF_SILHOUETTE_IOU_PASS - REF_SILHOUETTE_IOU_SEVERE, 1e-6)
        score = 50.0 + frac * (REF_SILHOUETTE_CAP_MODERATE - 50.0)
        tells.append(
            f"Reference silhouette drift vs '{ref_label}' (IoU={best_iou:.3f} < {REF_SILHOUETTE_IOU_PASS:.2f}, "
            f"aspect parity={best_ar_parity:.2f}) — match primary profile proportions to concept (capped <= 62.0 C-)"
        )
    else:
        # 0.72..1.00 -> 76..100 with mild weighting on aspect parity
        frac = min(1.0, (best_iou - REF_SILHOUETTE_IOU_PASS) / (1.0 - REF_SILHOUETTE_IOU_PASS))
        score = 76.0 + frac * 24.0
        if best_ar_parity < 0.80:
            score -= min(10.0, (0.80 - best_ar_parity) * 35.0)
            tells.append(
                f"Reference aspect-ratio drift (parity={best_ar_parity:.2f}, cand AR={best_cand_ar:.2f} vs ref AR={ref_ar:.2f})"
            )

    return {
        "score": round(max(0.0, min(100.0, score)), 2),
        "silhouette_iou": round(float(best_iou), 4),
        "aspect_ratio_parity": round(float(best_ar_parity), 4),
        "ref_aspect_ratio": round(float(ref_ar), 4),
        "cand_aspect_ratio": round(float(best_cand_ar), 4),
        "matched_view_index": int(best_view_idx),
        "flipped_horizontal": bool(best_flipped),
        "passed": bool(passed),
        "hard_cap": hard_cap,
        "ref_source": ref_label,
        "tells": tells,
    }


def _analyze_planar_normal_collapse(verts: np.ndarray, faces, angle_tol_deg: float = 6.0) -> dict:
    """Measure what fraction of a part's surface area collapses onto <= 6 planar face normal directions."""
    topo = _build_topology_tables(verts, faces)
    normals = topo["normals"]
    areas = topo["areas"]
    nf = len(topo["polys"])
    if nf == 0:
        return {"top6_area_share": 0.0, "dominant_dirs": 0, "total_clusters": 0, "face_count": 0}

    norms_len = np.linalg.norm(normals, axis=1)
    valid = (areas > 1e-12) & (norms_len > 0.5)
    if not np.any(valid):
        return {"top6_area_share": 0.0, "dominant_dirs": 0, "total_clusters": 0, "face_count": int(nf)}

    v_normals = normals[valid] / norms_len[valid, None]
    v_areas = areas[valid]
    tot_area = float(np.sum(v_areas))
    if tot_area <= 1e-12:
        return {"top6_area_share": 0.0, "dominant_dirs": 0, "total_clusters": 0, "face_count": int(nf)}

    order = np.argsort(-v_areas)
    cos_tol = math.cos(math.radians(float(angle_tol_deg)))
    clusters: list[list] = []  # [rep_normal_vec, area_sum]

    for idx in order.tolist():
        n = v_normals[idx]
        a = float(v_areas[idx])
        matched = False
        for c in clusters:
            if float(np.dot(n, c[0])) >= cos_tol:
                c[1] += a
                matched = True
                break
        if not matched:
            clusters.append([n, a])

    clusters.sort(key=lambda c: c[1], reverse=True)
    top6_area = sum(c[1] for c in clusters[:6])
    top6_share = top6_area / tot_area
    dominant_dirs = sum(1 for c in clusters if c[1] >= 0.015 * tot_area)

    return {
        "top6_area_share": round(float(top6_share), 4),
        "dominant_dirs": int(dominant_dirs),
        "total_clusters": int(len(clusters)),
        "face_count": int(nf),
    }


def _mesh_surface_area(verts: np.ndarray, faces) -> float:
    """Compute total triangle-fanned surface area of a mesh part."""
    tris = _fan_tris_arr(faces)
    if len(tris) == 0:
        return 0.0
    tv = np.asarray(verts, dtype=np.float64)[tris]
    cross = np.cross(tv[:, 1, :] - tv[:, 0, :], tv[:, 2, :] - tv[:, 0, :])
    return float(0.5 * np.sum(np.linalg.norm(cross, axis=1)))


def _is_ergonomic_part_name(name: str) -> bool:
    raw = str(name or "").strip()
    low = raw.lower()
    if not low or not any(tok in low for tok in _ERGONOMIC_PART_TOKENS):
        return False
    if any(tok in low for tok in _ERGONOMIC_HARDWARE_SUBSTR_EXCLUDES):
        return False
    words = {w.lower() for w in re.findall(r"[A-Z]+(?=[A-Z][a-z]|[^A-Za-z]|$)|[A-Z]?[a-z]+", raw)}
    if words.intersection(_ERGONOMIC_HARDWARE_EXCLUDE_TOKENS):
        return False
    return True


def audit_anti_brick_craft(parts, asset_kind: str | None = None) -> dict:
    """Catch flat-slab ergonomic parts (wedge/plank grips/stocks/handguards/hilts) & excessive part fragmentation.

    Checks:
      1. **Flat-slab ergonomic parts**: Any primary ergonomic body named ``grip``, ``handle``,
         ``pistol_grip``, ``stock``, ``handguard``, ``hilt``, or ``foregrip`` (excluding small
         decorative/mounting hardware such as ``boss``, ``collar``, ``ring``, ``pin``, ``screw``,
         ``bolt``, ``cap``, ``ferrule``, ``washer``, ``bezel`` and tiny sub-parts representing
         ``< 6%`` of the asset's total surface area) whose face normals collapse onto ``<= 6``
         planar directions (``> 85%`` of surface area on flat slab faces).
      2. **Excessive unmerged fragmentation**: A single hand weapon/prop split into ``> 40``
         disconnected objects (e.g., 111 or 149 loose MeshParts) incurs an honest draw-call /
         consolidation penalty (``part_fragmentation_penalty``).
    """
    if parts is None:
        raw_items = []
    elif isinstance(parts, (list, tuple)):
        raw_items = list(parts)
    else:
        raw_items = [parts]

    records = []
    for i, it in enumerate(raw_items):
        rec = _extract_part_record(it, i)
        if len(rec["verts"]) > 0 and len(rec["faces"]) > 0:
            records.append(rec)

    kind_low = str(asset_kind or "").strip().lower()
    frag_limit = ANTI_BRICK_ENV_FRAGMENTATION_LIMIT if kind_low in _ENVIRONMENT_ASSET_KINDS else ANTI_BRICK_FRAGMENTATION_LIMIT
    part_count = len(records)

    part_areas = [_mesh_surface_area(rec["verts"], rec["faces"]) for rec in records]
    total_asset_area = float(sum(part_areas))

    ergonomic_checked: list[str] = []
    flat_slab_parts: list[dict] = []

    for rec, part_area in zip(records, part_areas):
        if not _is_ergonomic_part_name(rec["name"]):
            continue
        if total_asset_area > 1e-12 and (part_area / total_asset_area) < ANTI_BRICK_MIN_PART_AREA_SHARE:
            continue
        ergonomic_checked.append(rec["name"])
        stats = _analyze_planar_normal_collapse(rec["verts"], rec["faces"])
        if stats["top6_area_share"] > ANTI_BRICK_FLAT_SLAB_AREA_LIMIT:
            flat_slab_parts.append({
                "name": rec["name"],
                "top6_normal_area_share": stats["top6_area_share"],
                "area_share": round(part_area / total_asset_area, 4) if total_asset_area > 1e-12 else 1.0,
                "dominant_normal_dirs": stats["dominant_dirs"],
                "total_normal_clusters": stats["total_clusters"],
                "face_count": stats["face_count"],
            })

    excessive_fragmentation = part_count > frag_limit
    part_fragmentation_penalty = 0.0
    if excessive_fragmentation:
        part_fragmentation_penalty = round(min(30.0, 10.0 + (part_count - frag_limit) * 0.25), 2)

    # 3. v9.0 Single-blob AI triangle-soup detection (catches melted whole-gun/prop AI blobs)
    total_polys = sum(len(rec["faces"]) for rec in records)
    total_tris = sum(max(0, len(f) - 2) for rec in records for f in rec["faces"])
    total_quads = sum(1 for rec in records for f in rec["faces"] if len(f) == 4)
    quad_rate = float(total_quads) / float(max(total_polys, 1)) if total_polys > 0 else 0.0

    mat_names: set[str] = set()
    explicit_slots = 0
    for rec in records:
        rmats = rec.get("materials")
        if isinstance(rmats, (list, tuple, set)):
            for m in rmats:
                if m is not None and str(m).strip():
                    mat_names.add(str(m).strip())
        elif isinstance(rmats, str) and rmats.strip():
            mat_names.add(rmats.strip())
        ums = rec.get("unique_material_slots")
        if isinstance(ums, (int, float)):
            explicit_slots = max(explicit_slots, int(ums))
        mslots = rec.get("material_slots")
        if isinstance(mslots, (int, float)):
            explicit_slots = max(explicit_slots, int(mslots))
        elif isinstance(mslots, (list, tuple, set)):
            for m in mslots:
                if m is not None and str(m).strip():
                    mat_names.add(str(m).strip())

    unique_material_slots = max(len(mat_names), explicit_slots)
    if unique_material_slots == 0 and part_count > 0:
        unique_material_slots = 1 if part_count == 1 else part_count

    single_blob_ai_soup = bool(
        kind_low not in _ENVIRONMENT_ASSET_KINDS
        and kind_low != "organic_ornament"
        and 0 < part_count <= 1
        and total_tris > SINGLE_BLOB_AI_SOUP_TRIS_MIN
        and quad_rate < SINGLE_BLOB_AI_SOUP_QUAD_RATE_MAX
        and unique_material_slots <= 1
    )

    score = 100.0
    tells: list[str] = []
    hard_cap: float | None = None

    if flat_slab_parts:
        slab_pen = min(45.0, 26.0 + max(0, len(flat_slab_parts) - 1) * 10.0)
        score -= slab_pen
        sample = ", ".join(
            f"{p['name']} ({p['top6_normal_area_share'] * 100:.0f}% on <=6 planes)"
            for p in flat_slab_parts[:4]
        )
        tells.append(
            f"Flat-slab ergonomic brick geometry on {len(flat_slab_parts)} part(s): {sample} "
            f"— replace extruded plank/wedge with contoured lofted superellipse/palm-swell geometry"
        )
        hard_cap = 76.0

    if excessive_fragmentation:
        score -= part_fragmentation_penalty
        tells.append(
            f"Excessive unmerged part fragmentation ({part_count} separate objects > {frag_limit} limit, "
            f"penalty={part_fragmentation_penalty:.1f}) — consolidate into 4-8 riggable animation sub-assemblies"
        )
        hard_cap = 68.0 if flat_slab_parts else 78.0

    if single_blob_ai_soup:
        score = min(score - 48.0, SINGLE_BLOB_AI_SOUP_HARD_CAP)
        tells.append("Whole-asset single-material decimated triangle soup detected (melted AI blob route)")
        hard_cap = SINGLE_BLOB_AI_SOUP_HARD_CAP if hard_cap is None else min(hard_cap, SINGLE_BLOB_AI_SOUP_HARD_CAP)

    score = round(max(0.0, min(100.0, score)), 2)
    return {
        "score": score,
        "asset_kind": kind_low or "default",
        "part_count": int(part_count),
        "total_tris": int(total_tris),
        "quad_rate": round(float(quad_rate), 4),
        "unique_material_slots": int(unique_material_slots),
        "fragmentation_limit": int(frag_limit),
        "excessive_fragmentation": bool(excessive_fragmentation),
        "part_fragmentation_penalty": float(part_fragmentation_penalty),
        "ergonomic_parts_checked": ergonomic_checked,
        "flat_slab_parts": flat_slab_parts,
        "flat_slab_count": int(len(flat_slab_parts)),
        "single_blob_ai_soup": bool(single_blob_ai_soup),
        "hard_cap": hard_cap,
        "passed": bool((not flat_slab_parts) and (not excessive_fragmentation) and (not single_blob_ai_soup)),
        "tells": tells,
    }


# ---------------------------------------------------------------------------
# 7. Composite Anti-AI Asset Craft Gate
# ---------------------------------------------------------------------------

def _suggest_fixes(pillars: dict, profile: str, diagnostics: dict | None = None) -> list[str]:
    """Generate concise, actionable engineering fixes from detected craft tells."""
    fixes: list[str] = []
    wf = pillars.get("wireframe_rhythm", {})
    if wf.get("cap_irregular_quads", 0) > 0 or wf.get("radial_fan_hubs", 0) > 0:
        fixes.append("Run topo_holes.retopo_planar_holes / grid-fill caps to eliminate irregular fan quads")
    if wf.get("edge_jump_count", 0) > 0 or wf.get("loop_jog_count", 0) > 0:
        fixes.append("Equalize strip loop spacing and straighten collinear loops (retopo_hardsurface / topo_harmony)")
    if wf.get("scattered_pole_count", 0) >= 3:
        fixes.append("Clean scattered valence-3/5/6+ poles into deliberate paired redirects (retopo_organic.cleanup_poles)")

    bv = pillars.get("bevel_hierarchy", {})
    if profile != "organic" and bv.get("raw_razor_edges", 0) > 0 and bv.get("chamfered_ratio", 1.0) < 0.85:
        fixes.append("Apply 3-tier physical light-catching chamfers (0.25/0.8/2.0 mm) + WeightedNormal(keep_sharp=True)")

    jn = pillars.get("junction_craft", {})
    if len(jn.get("raw_clipping_pairs", [])) > 0:
        fixes.append("Replace raw primitive clipping with mating collars/gaskets, counterbored seats, or 0.8 mm shadow gaps")

    sf = pillars.get("surface_storytelling", {})
    if sf.get("roughness_std", 1.0) < 0.03 or sf.get("albedo_std", 1.0) < 0.02:
        fixes.append("Apply pbr_smart_materials with curvature edge-wear + AO grime roughness/albedo variation")
    elif sf.get("macro_micro_ratio", 1.0) < 0.45:
        fixes.append("Layer macro AO crevice grime and directional edge wear over micro grain to break uniform noise")

    sil = pillars.get("silhouette_massing", {})
    if sil.get("score", 100.0) < 75.0:
        fixes.append("Strengthen primary silhouette massing and 70/30 detail-to-rest hierarchy at 32px thumbnail scale")

    if diagnostics:
        uv_d = diagnostics.get("uv_distortion", {})
        if uv_d.get("has_uvs") and uv_d.get("stretched_area_share", 0.0) > UV_STRETCH_AREA_SHARE_LIMIT:
            fixes.append("Re-unwrap stretched UV islands with conformal seams/cube projection to keep aspect stretch < 1.45x")

        wr_d = diagnostics.get("wear_restraint", {})
        if wr_d and wr_d.get("tells"):
            fixes.append("Restrict edge wear strictly to convex curvature >= 0.56 and keep primer halo narrower than 1.8x bare metal")

        tr_d = diagnostics.get("trim_grounding", {})
        if tr_d.get("ungrounded_trim_meshes"):
            fixes.append("Add secondary UV_Ground + baked AO/grime or vertex AO grounding on repeating trim-sheet meshes")

        dr_d = diagnostics.get("detail_rest_balance", {})
        if dr_d.get("score", 100.0) < 75.0:
            fixes.append("Rebalance primary quiet rest zones vs small greeble clusters toward a 60/30/10 hierarchy")

        ac_d = diagnostics.get("archetype_coherence", {})
        if ac_d and not ac_d.get("coherent", True):
            exp = ac_d.get("expected_domain")
            if ac_d.get("part_graph_fallback") and not exp:
                fixes.append("Author a dedicated domain archetype if this out-of-distribution category recurs")
            elif exp:
                fixes.append(f"Route prompt to dedicated {exp!r} archetype synthesizer instead of {ac_d.get('archetype_used')!r}")
            else:
                fixes.append("Replace generic mechanical_prop fallback box with a domain-matched silhouette synthesizer")

        rs_d = diagnostics.get("reference_silhouette", {})
        if rs_d and not rs_d.get("passed", True):
            fixes.append(
                "Align primary 3D silhouette proportions to the reference cutout PNG (target Silhouette IoU >= 0.72, ideal >= 0.85)"
            )

        ab_d = diagnostics.get("anti_brick_craft", {})
        if ab_d:
            if ab_d.get("flat_slab_parts"):
                fixes.append(
                    "Replace flat-slab plank grips/stocks/hilts with multi-station contoured lofted superellipse geometry (cad_parts.loft_sections)"
                )
            if ab_d.get("excessive_fragmentation"):
                fixes.append(
                    "Consolidate loose fasteners/rail-teeth/sub-parts into 4-8 riggable animation sub-assemblies (roblox_emit.consolidate_weapon_subassemblies)"
                )
            if ab_d.get("single_blob_ai_soup"):
                fixes.append(
                    "Rebuild hard-surface weapon/prop via Parallax's rbx.Asset(..., low=True) Golden Route (a.cad + a.pillow + per-material texture groups) instead of single-blob AI generation"
                )

    return fixes


def audit_asset_craft(
    objs,
    rendered_views=None,
    pbr_maps=None,
    unit_scale: str = "studs",
    profile: str = "hardsurface",
    mm_per_unit: float | None = None,
    prompt: str | None = None,
    archetype: str | None = None,
    fallback_mode: str | None = None,
    ref_rgba_path: str | None = None,
    asset_kind: str | None = None,
) -> dict:
    """Run all 5 Anti-AI visual craft pillars + v2 diagnostics and return composite craft_score + grade."""
    mm_u = _unit_scale.resolve_mm_per_unit(unit_scale=unit_scale, mm_per_unit=mm_per_unit)
    prof = str(profile or "hardsurface").strip().lower()
    if prof not in PROFILE_WEIGHTS:
        prof = "hardsurface"

    items = list(objs) if isinstance(objs, (list, tuple)) else [objs]
    parts = []
    blender_objs = []
    for i, it in enumerate(items):
        rec = _extract_part_record(it, i)
        if rec["obj"] is not None:
            blender_objs.append(rec["obj"])
            rec["sharp_edges"] = _extract_sharp_edges_if_blender(rec["obj"])
        elif isinstance(it, dict) and "sharp_edges" in it:
            rec["sharp_edges"] = it["sharp_edges"]
        else:
            rec["sharp_edges"] = None
        if len(rec["verts"]) > 0 and len(rec["faces"]) > 0:
            parts.append(rec)

    if not parts:
        return {
            "craft_score": 0.0,
            "grade": "F",
            "profile": prof,
            "unit_scale": str(unit_scale),
            "mm_per_unit": float(mm_u),
            "pillars": {},
            "diagnostics": {},
            "weights_used": {},
            "anti_ai_tells": ["No valid mesh geometry provided to audit_asset_craft"],
            "actionable_fixes": ["Provide one or more non-empty mesh objects or part dicts"],
        }

    m_verts, m_faces, m_sharp = _merge_parts_for_mesh_audit(parts)

    # 1. Human wireframe rhythm
    wf_res = audit_human_wireframe_rhythm(m_verts, m_faces, sharp_edges=m_sharp)

    # 2. Bevel hierarchy
    bv_res = audit_bevel_hierarchy(m_verts, m_faces, sharp_edges=m_sharp, mm_per_unit=mm_u)

    # 3. Junction craft
    jn_res = audit_junction_craft(items, mm_per_unit=mm_u)

    # 4. Surface storytelling
    pbr_in = pbr_maps
    if pbr_in is None and blender_objs:
        pbr_in = _extract_blender_pbr_probe(blender_objs)
    if pbr_in is not None and "albedo_rgb" in pbr_in and "roughness" in pbr_in:
        sf_res = audit_surface_storytelling(
            pbr_in["albedo_rgb"],
            pbr_in["roughness"],
            normal_rgb=pbr_in.get("normal_rgb"),
            mask=pbr_in.get("mask"),
        )
        if "source" in pbr_in:
            sf_res["source"] = pbr_in["source"]
    else:
        sf_res = None

    # 5. Silhouette massing (use provided renders, or rasterize 3 ortho views from mesh)
    views_in = rendered_views
    if views_in is None:
        views_in = _rasterize_ortho_silhouettes(parts, res=128)
    sil_res = audit_silhouette_massing(views_in) if views_in else None

    # 6. Craft Audit v2 + v8 diagnostics (UV distortion, wear restraint, trim grounding, 60/30/10 detail/rest, anti-brick, ref silhouette)
    uv_res = audit_uv_distortion(items)
    trim_res = audit_trim_grounding(items)
    dr_res = audit_detail_rest_balance(items)
    anti_brick_res = audit_anti_brick_craft(parts, asset_kind=asset_kind)
    wear_res = None
    if pbr_in is not None and "wear_mask" in pbr_in and "albedo_rgb" in pbr_in:
        wear_res = audit_wear_restraint(
            pbr_in["albedo_rgb"],
            pbr_in["wear_mask"],
            curvature=pbr_in.get("curvature"),
            primer_mask=pbr_in.get("primer_mask"),
            bare_mask=pbr_in.get("bare_mask"),
        )

    ref_sil_res = None
    if ref_rgba_path is not None:
        sil_input = rendered_views if rendered_views is not None else parts
        ref_sil_res = audit_reference_silhouette(sil_input, ref_rgba_path)

    diagnostics = {
        "uv_distortion": uv_res,
        "trim_grounding": trim_res,
        "detail_rest_balance": dr_res,
        "anti_brick_craft": anti_brick_res,
    }
    if wear_res is not None:
        diagnostics["wear_restraint"] = wear_res
    if ref_sil_res is not None:
        diagnostics["reference_silhouette"] = ref_sil_res

    # Optional semantic archetype coherence check (explicit kwargs or Blender/dict metadata)
    resolved_arch = archetype
    resolved_prompt = prompt
    resolved_fb_mode = fallback_mode
    for it in items:
        if resolved_arch is None:
            if isinstance(it, dict) and it.get("archetype"):
                resolved_arch = str(it["archetype"])
            elif hasattr(it, "get") and it.get("make_archetype"):
                resolved_arch = str(it.get("make_archetype"))
        if resolved_prompt is None:
            if isinstance(it, dict) and it.get("prompt"):
                resolved_prompt = str(it["prompt"])
            elif hasattr(it, "get") and it.get("make_prompt"):
                resolved_prompt = str(it.get("make_prompt"))
        if resolved_fb_mode is None:
            if isinstance(it, dict) and it.get("fallback_mode"):
                resolved_fb_mode = str(it["fallback_mode"])
            elif hasattr(it, "get") and (it.get("fallback_mode") or it.get("make_fallback_mode")):
                resolved_fb_mode = str(it.get("fallback_mode") or it.get("make_fallback_mode"))
    coh_res = None
    if resolved_arch is not None or resolved_prompt is not None or resolved_fb_mode is not None:
        coh_res = audit_archetype_coherence(
            resolved_arch,
            prompt_text=resolved_prompt,
            fallback_mode=resolved_fb_mode,
        )
        diagnostics["archetype_coherence"] = coh_res

    pillars = {
        "wireframe_rhythm": wf_res,
        "bevel_hierarchy": bv_res,
        "junction_craft": jn_res,
    }
    if sf_res is not None:
        pillars["surface_storytelling"] = sf_res
    if sil_res is not None:
        pillars["silhouette_massing"] = sil_res

    base_weights = PROFILE_WEIGHTS[prof]
    active_w = {k: base_weights[k] for k in pillars if k in base_weights}
    w_sum = sum(active_w.values()) or 1.0
    norm_w = {k: round(v / w_sum, 4) for k, v in active_w.items()}

    craft_score = sum(pillars[k]["score"] * (active_w[k] / w_sum) for k in active_w)

    # Hard honesty cap: a hard-surface asset with completely flat plastic AND raw 90-deg
    # razor edges cannot hide behind a high wireframe score!
    if prof == "hardsurface":
        if bv_res["chamfered_ratio"] < 0.15 and bv_res["raw_razor_edges"] >= 8:
            craft_score = min(craft_score, 62.0)
        if sf_res is not None and sf_res["roughness_std"] < 0.015 and sf_res["albedo_std"] < 0.015:
            craft_score = min(craft_score, 68.0)

    # Craft Audit v2 severe-defect penalties (honest deductions only when real defects are detected)
    if uv_res["has_uvs"] and uv_res["stretched_area_share"] > UV_STRETCH_AREA_SHARE_LIMIT:
        craft_score -= min(18.0, (100.0 - uv_res["score"]) * 0.28)
        if uv_res["stretched_area_share"] > 0.25 and uv_res["p90_stretch"] > 2.5:
            craft_score = min(craft_score, 72.0)

    if wear_res is not None and wear_res["score"] < 80.0:
        craft_score -= min(15.0, (100.0 - wear_res["score"]) * 0.25)

    if trim_res["trim_meshes_checked"] > 0 and trim_res["ungrounded_trim_meshes"]:
        craft_score -= min(14.0, (100.0 - trim_res["score"]) * 0.18)

    if dr_res["score"] < 70.0 and (dr_res["tertiary_greeble_ratio"] > 0.30 or dr_res["primary_quiet_ratio"] < 0.38):
        craft_score -= min(12.0, (100.0 - dr_res["score"]) * 0.22)

    if coh_res is not None and not coh_res["coherent"]:
        if coh_res["fallback_collapsed"]:
            craft_score = min(craft_score - 35.0, 54.0)
        elif coh_res.get("part_graph_fallback"):
            craft_score = min(craft_score - 20.0, 64.0)
        else:
            craft_score = min(craft_score - 22.0, 68.0)

    # v8.0 Anti-brick ergonomic & part-fragmentation honest caps (never award B+ to brick grips or 100+ loose parts!)
    if anti_brick_res["flat_slab_parts"]:
        craft_score -= min(18.0, 10.0 + max(0, len(anti_brick_res["flat_slab_parts"]) - 1) * 4.0)
    if anti_brick_res["excessive_fragmentation"]:
        craft_score -= min(16.0, anti_brick_res["part_fragmentation_penalty"] * 0.5)
    if anti_brick_res["hard_cap"] is not None:
        craft_score = min(craft_score, float(anti_brick_res["hard_cap"]))

    # v8.0 Reference silhouette IoU honest hard cap (kills false B+ on mismatched brick geometry!)
    if ref_sil_res is not None and ref_sil_res["hard_cap"] is not None:
        craft_score = min(craft_score, float(ref_sil_res["hard_cap"]))

    craft_score = round(max(0.0, min(100.0, craft_score)), 2)
    grade = score_to_grade(craft_score)

    anti_ai_tells = []
    for k in ("wireframe_rhythm", "bevel_hierarchy", "junction_craft", "surface_storytelling", "silhouette_massing"):
        if k in pillars:
            anti_ai_tells.extend(pillars[k].get("tells", []))
    for dk in (
        "uv_distortion",
        "wear_restraint",
        "trim_grounding",
        "detail_rest_balance",
        "archetype_coherence",
        "anti_brick_craft",
        "reference_silhouette",
    ):
        if dk in diagnostics:
            # Only surface severe detail/rest tells into top-level anti_ai_tells (avoid nagging minimal 2-box fixtures)
            if dk == "detail_rest_balance" and diagnostics[dk]["score"] >= 75.0:
                continue
            anti_ai_tells.extend(diagnostics[dk].get("tells", []))

    actionable_fixes = _suggest_fixes(pillars, prof, diagnostics=diagnostics)

    return {
        "craft_score": craft_score,
        "grade": grade,
        "profile": prof,
        "unit_scale": str(unit_scale),
        "mm_per_unit": float(mm_u),
        "pillars": pillars,
        "diagnostics": diagnostics,
        "weights_used": norm_w,
        "anti_ai_tells": anti_ai_tells,
        "actionable_fixes": actionable_fixes,
    }
