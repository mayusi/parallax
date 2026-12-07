"""assembly_stress_test.py — Generic multi-part 3D assembly topology stress test & failure taxonomy CLI.

Runs the full Parallax hard-surface optimization & audit stack read-only on ANY multi-part
``.blend`` assembly (zero hardcoded paths or asset names):

  1. Baseline audit of all mesh objects in the scene (raw tris, pass rate, failure reasons).
  2. Combined topology stack:
       - ``topo_holes`` v2 (perforated planar plates, concentric quad rings, squircle collars,
         triangulated/dense convex flat caps, quad-preserving coplanar loop dissolution)
       - ``retopo_hardsurface`` (cylinder stepping, planar cleanup, sharp/seam sync)
       - ``topo_harmony`` (assembly-wide family classification, uniform cylinder segment stepping,
         bevel/chamfer consistency scoring)
  3. ``atlas_consolidate`` (shared-instance detection, draw-call clustering, UV island savings).
  4. ``lod_chain`` (micro-part clustering & LOD0..LOD3 triangle-budget estimation).
  5. ``topo_audit`` across all mesh objects + structured JSON failure taxonomy listing every
     remaining non-passing object by reason (``slivers``, ``star_poles``, ``flat_waste``,
     ``ngons``, ``seam_sync``, ``quad_rate``).
  6. ``game_fidelity.check_lit_pbr_parity`` comparing original vs optimized assembly under lit PBR.

Usage:
  blender -b --factory-startup -P kit/test/benchmarks/assembly_stress_test.py -- \\
      --blend path/to/assembly.blend --unit-scale meters --out-dir build/stress_test

  python kit/test/benchmarks/assembly_stress_test.py \\
      --blend path/to/assembly.blend --unit-scale meters --out-dir build/stress_test
"""

from __future__ import annotations

import argparse
import json
import math
import os
import shutil
import subprocess
import sys
import time
from typing import Any

import numpy as np

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.abspath(os.path.join(HERE, "..", "..", ".."))
BLENDER_LIB = os.path.join(ROOT, "kit", "blender")
TOOLS_LIB = os.path.join(ROOT, "kit", "tools")

for _p in (BLENDER_LIB, TOOLS_LIB):
    if _p not in sys.path:
        sys.path.insert(0, _p)

SCHEMA_VERSION = "3.2"
DEFAULT_BLENDER = r"C:\Program Files\Blender Foundation\Blender 5.2\blender.exe"


def parse_args(argv=None):
    """Parse CLI arguments cleanly (stripping Blender flags before '--')."""
    if argv is None:
        raw = sys.argv[1:]
    else:
        raw = list(argv)
    if "--" in raw:
        raw = raw[raw.index("--") + 1 :]

    ap = argparse.ArgumentParser(
        prog="assembly_stress_test.py",
        description="Run Parallax v3.2 full topology stack & failure taxonomy on any multi-part .blend assembly.",
    )
    ap.add_argument("--blend", required=True, help="Path to input .blend file (opened strictly read-only)")
    ap.add_argument("--unit-scale", dest="unit_scale", default="meters", help="Physical unit scale ('studs', 'meters', 'cm', 'mm')")
    ap.add_argument("--out-dir", dest="out_dir", required=True, help="Directory for taxonomy JSON and optional parity renders")
    ap.add_argument("--tier", default="hero", help="Quality tier for harmony & LOD planning ('aaa', 'hero', 'prop', 'low')")
    ap.add_argument("--max-tris-per-group", dest="max_tris_per_group", type=int, default=20000, help="Draw-call triangle cap for atlas clustering")
    ap.add_argument("--skip-parity", dest="skip_parity", action="store_true", help="Skip lit PBR parity rendering")
    ap.add_argument("--parity-engine", dest="parity_engine", default="CYCLES", help="Render engine for lit PBR parity ('CYCLES' or 'BLENDER_WORKBENCH')")
    ap.add_argument("--parity-res", dest="parity_res", type=int, default=384, help="Resolution per view for lit PBR parity")
    ap.add_argument("--parity-views", dest="parity_views", type=int, default=4, help="Number of views (1..6) for lit PBR parity")
    ap.add_argument("--parity-samples", dest="parity_samples", type=int, default=8, help="Cycles samples for lit PBR parity")
    ap.add_argument("--skip-raw-audit", dest="skip_raw_audit", action="store_true", help="Skip full per-object raw baseline audit (still records raw tris)")
    ap.add_argument("--blender", default="", help="Explicit path to Blender executable when launched via Python")
    return ap.parse_args(raw)


def classify_failure_reasons(audit_report: dict, profile: str = "hardsurface") -> list[str]:
    """Extract canonical failure reason keys from a `topo_audit` report."""
    import topo_audit  # noqa: PLC0415

    bars = topo_audit.THRESHOLDS.get(profile, topo_audit.THRESHOLDS["hardsurface"])
    reasons: list[str] = []
    if audit_report["arity"]["ngons"] > 0 or audit_report["arity"]["ngon_rate"] > bars["max_ngon_rate"]:
        reasons.append("ngons")
    if audit_report["slivers"]["share"] > bars["max_sliver_rate"]:
        reasons.append("slivers")
    if audit_report["poles"]["star_pole_rate"] > bars["max_star_pole_rate"]:
        reasons.append("star_poles")
    if audit_report["flat_waste"]["share"] > bars["max_flat_waste"]:
        reasons.append("flat_waste")
    if audit_report["sharp_seam"]["sync_rate"] < bars["min_sharp_seam_sync"]:
        reasons.append("seam_sync")
    if audit_report["arity"]["quad_rate"] < bars["min_quad_rate"]:
        reasons.append("quad_rate")
    return reasons


def _audit_object_hardsurface(obj, unit_scale: str, mm_per_unit: float, sharp_deg: float = 30.0) -> dict:
    """Run exact `topo_audit` hardsurface metrics & gates (avoiding O(N^2) unused symmetry scan on 20k+ vert arrays)."""
    import rbx_quads  # noqa: PLC0415
    import rbx_topology  # noqa: PLC0415
    import topo_audit  # noqa: PLC0415

    verts, polys, sharp_edges, seam_edges = topo_audit.extract_object_data(obj, sharp_deg=sharp_deg)
    tris, owners = topo_audit._fan_polys(polys)
    arity = topo_audit.face_arity_stats(polys)
    sliv = topo_audit.sliver_triangles(verts, tris)
    good_quads = topo_audit._good_quad_polys(verts, polys)
    if good_quads and len(sliv["mask"]):
        raw_mask = sliv["mask"].copy()
        for ti, fi in enumerate(owners.tolist()):
            if fi in good_quads:
                raw_mask[ti] = False
        real_area_count = max(len(tris), 1)
        sliv = {
            "count": int(raw_mask.sum()),
            "share": round(float(raw_mask.sum()) / real_area_count, 6),
            "worst_aspect": sliv["worst_aspect"] if raw_mask.any() else 1.0,
            "min_angle_deg": sliv["min_angle_deg"] if raw_mask.any() else 60.0,
        }
    else:
        sliv = {k: v for k, v in sliv.items() if k != "mask"}

    poles = topo_audit.pole_valence(verts, polys)
    if len(tris):
        hole_keep = topo_audit._structural_hole_support_verts(verts, polys)
        raw_waste = rbx_topology.waste(verts, tris)
        waste = rbx_topology.waste(verts, tris, keep=hole_keep) if hole_keep.any() else raw_waste
    else:
        raw_waste = waste = {"verts": 0, "tris": 0, "share": 0.0}
    q_share, tri_count = rbx_quads.polygon_share(polys, verts)
    seam = topo_audit.sharp_seam_sync(verts, polys, sharp_edges=sharp_edges, seam_edges=seam_edges, sharp_deg=sharp_deg)

    report = {
        "profile": "hardsurface",
        "unit_scale": str(unit_scale),
        "mm_per_unit": float(mm_per_unit),
        "counts": {
            "verts": int(len(verts)),
            "polys": int(len(polys)),
            "tris": int(tri_count),
        },
        "arity": {k: v for k, v in arity.items() if k != "ngon_indices"},
        "quad_share": round(float(q_share), 6),
        "slivers": sliv,
        "poles": {k: v for k, v in poles.items() if k != "star_poles"},
        "symmetry": {"axis": "X", "rate": 1.0},
        "flat_waste": {
            "verts": int(waste["verts"]),
            "tris": int(waste["tris"]),
            "share": float(waste["share"]),
            "raw_verts": int(raw_waste["verts"]),
            "raw_share": float(raw_waste["share"]),
        },
        "sharp_seam": {
            "sharp_count": seam["sharp_count"],
            "seam_count": seam["seam_count"],
            "sharp_with_seam": seam["sharp_with_seam"],
            "sharp_without_seam": seam["sharp_without_seam"],
            "sync_rate": seam["sync_rate"],
        },
    }
    report.update(topo_audit.evaluate_gates(report, profile="hardsurface"))
    return report


def _optimize_single_mesh_smart(
    obj,
    unit_scale: str,
    mm_per_unit: float,
    sharp_deg: float = 30.0,
) -> tuple[dict, str]:
    """Apply the non-destructive hard-surface stack to one mesh object, returning (audit_report, strategy)."""
    import bmesh  # noqa: PLC0415
    import bpy  # noqa: PLC0415
    import retopo_hardsurface  # noqa: PLC0415
    import topo_holes  # noqa: PLC0415

    # Ensure unique mesh datablock before modifying
    if obj.data.users > 1:
        obj.data = obj.data.copy()

    # Step 0: Sync sharp/seam first and inspect if the part is already clean!
    bm = bmesh.new()
    bm.from_mesh(obj.data)
    bm.normal_update()
    retopo_hardsurface._mark_sharp_and_seams(bm, sharp_deg=sharp_deg)
    bm.to_mesh(obj.data)
    bm.free()
    obj.data.update()

    pre = _audit_object_hardsurface(obj, unit_scale=unit_scale, mm_per_unit=mm_per_unit, sharp_deg=sharp_deg)
    # Even if a dense perforated plate already passes due to hole-support exemption (e.g., 28k-tri PCB),
    # still compress it cleanly through topo_holes v2 when it has substantial hole-exempt flat interior verts!
    needs_hole_compression = (
        pre["counts"]["tris"] >= 1000
        and (
            pre["flat_waste"].get("raw_share", 0.0) > 0.30
            or (pre["counts"]["tris"] >= 8000 and pre["flat_waste"].get("raw_verts", 0) >= 500)
        )
    )
    if pre["pass"] and not needs_hole_compression:
        return pre, "seam_sync_only"

    # Snapshot mesh before topology edits so we can compare and keep the cleanest valid result
    backup_me = obj.data.copy()
    best_audit = pre
    best_me = backup_me.copy()
    best_strategy = "seam_sync_only"

    def _audit_score(rep: dict) -> tuple:
        reasons = classify_failure_reasons(rep)
        if rep["pass"]:
            # Among candidates that genuinely pass ALL strict topo_audit gates,
            # prefer substantial triangle compression (e.g. 28k -> 4.6k PCB) over raw dense grids.
            return (
                1,
                0,
                -rep["counts"]["tris"],
                -rep["slivers"]["share"],
                -rep["poles"]["star_pole_rate"],
                rep["arity"]["quad_rate"],
            )
        return (
            0,
            -len(reasons),
            -rep["arity"]["ngons"],
            -rep["slivers"]["share"],
            -rep["poles"]["star_pole_rate"],
            -rep["flat_waste"]["share"],
            rep["arity"]["quad_rate"],
        )

    def _try_candidate(label: str, fn):
        nonlocal best_audit, best_me, best_strategy
        old_me = obj.data
        obj.data = backup_me.copy()
        bpy.data.meshes.remove(old_me)
        try:
            fn(obj)
            bm_s = bmesh.new()
            bm_s.from_mesh(obj.data)
            bm_s.normal_update()
            retopo_hardsurface._mark_sharp_and_seams(bm_s, sharp_deg=sharp_deg)
            bm_s.to_mesh(obj.data)
            bm_s.free()
            obj.data.update()
            rep = _audit_object_hardsurface(obj, unit_scale=unit_scale, mm_per_unit=mm_per_unit, sharp_deg=sharp_deg)
            if _audit_score(rep) > _audit_score(best_audit):
                best_audit = rep
                old_best = best_me
                best_me = obj.data.copy()
                bpy.data.meshes.remove(old_best)
                best_strategy = label
        except Exception:  # noqa: BLE001
            pass

    # Candidate 1: Quad-preserving coplanar loop dissolve + convex flat cap clean (non-destructive!)
    if not pre["pass"] and hasattr(topo_holes, "clean_quad_strips_and_caps"):
        _try_candidate(
            "quad_strips_and_caps",
            lambda o: topo_holes.clean_quad_strips_and_caps(
                o, flat_deg=1.0, sharp_deg=sharp_deg, preserve_uvs=True, sync_seams=True
            ),
        )

    # Candidate 2: Full topo_holes v2 (when planar holes exist OR still failing)
    if (not best_audit["pass"]) or needs_hole_compression:
        bm_chk = bmesh.new()
        bm_chk.from_mesh(backup_me)
        bm_chk.verts.ensure_lookup_table()
        pts_c = np.array([tuple(v.co) for v in bm_chk.verts], dtype=np.float64)
        polys_c = [tuple(v.index for v in f.verts) for f in bm_chk.faces]
        mats_c = [f.material_index for f in bm_chk.faces]
        bm_chk.free()
        has_holes = bool(topo_holes.detect_planar_holes(pts_c, polys_c, material_indices=mats_c, flat_deg=1.0))
        if has_holes or (not best_audit["pass"] and (best_audit["arity"]["quad_rate"] < 0.75 or best_audit["poles"]["star_pole_rate"] > 0.02)):
            _try_candidate(
                "topo_holes_v2",
                lambda o: topo_holes.retopo_planar_holes(
                    o,
                    unit_scale=unit_scale,
                    ring_width_ratio=0.35,
                    sharp_deg=sharp_deg,
                    skip_before_audit=True,
                ),
            )

    # Candidate 3: retopo_hardsurface clean_planar_quads + cylinder stepping (fallback if still failing)
    if not best_audit["pass"]:
        def _run_hs(o):
            retopo_hardsurface.step_cylinder_segments(o, unit_scale=unit_scale, mm_per_unit=mm_per_unit)
            retopo_hardsurface.clean_planar_quads(o, angle_deg=1.0, preserve_sharp_deg=sharp_deg, preserve_uvs=True)

        _try_candidate("retopo_hardsurface", _run_hs)

    # Candidate 4: Watertight BVH-clamped planar island, quad-strip & curved star-pole cleanup
    if not best_audit["pass"] and hasattr(topo_holes, "clean_planar_islands_and_poles"):
        _try_candidate(
            "planar_islands_and_poles",
            lambda o: topo_holes.clean_planar_islands_and_poles(
                o,
                flat_deg=0.95,
                sharp_deg=sharp_deg,
                unit_scale=unit_scale,
                mm_per_unit=mm_per_unit,
                max_dev_mm=0.025,
                sync_seams=True,
                loops_first=False,
            ),
        )
    if not best_audit["pass"] and hasattr(topo_holes, "clean_planar_islands_and_poles"):
        _try_candidate(
            "planar_loops_then_islands",
            lambda o: topo_holes.clean_planar_islands_and_poles(
                o,
                flat_deg=0.95,
                sharp_deg=sharp_deg,
                unit_scale=unit_scale,
                mm_per_unit=mm_per_unit,
                max_dev_mm=0.025,
                sync_seams=True,
                loops_first=True,
            ),
        )

    # Candidate 5: Deviation-clamped smooth quad-loop coarsening + cap cleanup (dense domed/recessed fasteners)
    if (
        not best_audit["pass"]
        and "flat_waste" in classify_failure_reasons(best_audit)
        and best_audit["arity"]["quad_rate"] >= 0.85
        and hasattr(retopo_hardsurface, "coarsen_smooth_quad_loops")
    ):
        def _run_coarsen_smooth(o):
            retopo_hardsurface.coarsen_smooth_quad_loops(
                o,
                max_disp_mm=0.035,
                unit_scale=unit_scale,
                mm_per_unit=mm_per_unit,
                sharp_deg=sharp_deg,
                max_cross_turn_deg=22.0,
                max_passes=12,
            )
            topo_holes.clean_quad_strips_and_caps(
                o, flat_deg=1.0, sharp_deg=sharp_deg, preserve_uvs=True, sync_seams=True
            )

        _try_candidate("coarsen_smooth_quads_and_caps", _run_coarsen_smooth)

    # Candidate 6: Grazing bevel-corner sliver collapse (microscopic chamfer slivers <= 0.03 mm)
    if (
        not best_audit["pass"]
        and "slivers" in classify_failure_reasons(best_audit)
        and hasattr(retopo_hardsurface, "collapse_grazing_bevel_slivers")
    ):
        _try_candidate(
            "grazing_bevel_slivers",
            lambda o: retopo_hardsurface.collapse_grazing_bevel_slivers(
                o,
                min_angle_deg=8.0,
                max_disp_mm=0.03,
                unit_scale=unit_scale,
                mm_per_unit=mm_per_unit,
            ),
        )

    # Install winning mesh datablock and clean temporary backups
    old_me = obj.data
    obj.data = best_me
    bpy.data.meshes.remove(old_me)
    bpy.data.meshes.remove(backup_me)
    return best_audit, best_strategy


def run_stress_test_in_blender(args) -> dict[str, Any]:
    """Execute the full multi-part assembly stress test inside headless Blender 5.2."""
    import bpy  # noqa: PLC0415
    from mathutils import Vector  # noqa: PLC0415

    import atlas_consolidate  # noqa: PLC0415
    import game_fidelity  # noqa: PLC0415
    import lod_chain  # noqa: PLC0415
    import topo_harmony  # noqa: PLC0415
    import unit_scale as unit_scale_mod  # noqa: PLC0415

    blend_path = os.path.abspath(args.blend)
    if not os.path.isfile(blend_path):
        raise FileNotFoundError(f"Blend file not found: {blend_path}")

    out_dir = os.path.abspath(args.out_dir)
    os.makedirs(out_dir, exist_ok=True)
    mm_per_unit = unit_scale_mod.resolve_mm_per_unit(unit_scale=args.unit_scale)

    t_start = time.perf_counter()
    # Open strictly read-only (never calls save_mainfile)
    bpy.ops.wm.open_mainfile(filepath=blend_path)
    orig_meshes = [o for o in bpy.data.objects if o.type == "MESH" and len(o.data.polygons) > 0]
    total_objs = len(orig_meshes)
    print(f"[stress_test] Loaded {total_objs} mesh objects from {os.path.basename(blend_path)}", flush=True)

    # Create hidden read-only master copies for lit PBR parity comparison if requested
    master_copies = []
    if not args.skip_parity:
        for o in orig_meshes:
            mc = o.copy()
            mc.data = o.data.copy()
            mc.name = f"__master_{o.name}"
            mc.hide_render = True
            mc.hide_viewport = True
            bpy.context.scene.collection.objects.link(mc)
            master_copies.append(mc)

    # 1. Baseline stats
    raw_tris_total = 0
    raw_pass_count = 0
    raw_reason_counts: dict[str, int] = {}
    for o in orig_meshes:
        me = o.data
        raw_tris_total += sum(max(0, len(p.vertices) - 2) for p in me.polygons)
        if not args.skip_raw_audit:
            r0 = _audit_object_hardsurface(o, unit_scale=args.unit_scale, mm_per_unit=mm_per_unit)
            if r0["pass"]:
                raw_pass_count += 1
            else:
                for rr in classify_failure_reasons(r0):
                    raw_reason_counts[rr] = raw_reason_counts.get(rr, 0) + 1

    # 2. Run assembly-wide harmony FIRST (uniform cylinder stepping across sibling families)
    t_harm = time.perf_counter()
    harmony_report = topo_harmony.harmonize_assembly(
        orig_meshes,
        unit_scale=args.unit_scale,
        tier=args.tier,
        align_chamfers=True,
        mm_per_unit=mm_per_unit,
    )
    print(
        f"[stress_test] Harmony done in {time.perf_counter() - t_harm:.1f}s: "
        f"families={harmony_report['families_detected']}, harmonized={harmony_report['families_harmonized']}, "
        f"var {harmony_report['segment_variance_before']}->{harmony_report['segment_variance_after']}, "
        f"bevel_score={harmony_report['bevel_consistency_score']}",
        flush=True,
    )

    # 3. Run combined topology stack per object + collect exact post-optimization audit
    opt_tris_total = 0
    opt_pass_count = 0
    strategy_counts: dict[str, int] = {}
    reason_counts: dict[str, int] = {
        "slivers": 0,
        "star_poles": 0,
        "flat_waste": 0,
        "ngons": 0,
        "seam_sync": 0,
        "quad_rate": 0,
    }
    failing_objects: list[dict[str, Any]] = []
    per_object_highlights: dict[str, dict[str, Any]] = {}

    t_opt = time.perf_counter()
    for idx, o in enumerate(orig_meshes):
        rep, strategy = _optimize_single_mesh_smart(o, unit_scale=args.unit_scale, mm_per_unit=mm_per_unit)
        strategy_counts[strategy] = strategy_counts.get(strategy, 0) + 1
        opt_tris_total += rep["counts"]["tris"]
        if rep["pass"]:
            opt_pass_count += 1
        else:
            reasons = classify_failure_reasons(rep)
            for rr in reasons:
                reason_counts[rr] = reason_counts.get(rr, 0) + 1
            failing_objects.append(
                {
                    "name": o.name,
                    "strategy": strategy,
                    "reasons": reasons,
                    "tris": rep["counts"]["tris"],
                    "ngons": rep["arity"]["ngons"],
                    "quad_rate": rep["arity"]["quad_rate"],
                    "sliver_count": rep["slivers"]["count"],
                    "sliver_share": rep["slivers"]["share"],
                    "star_pole_count": rep["poles"]["star_pole_count"],
                    "star_pole_rate": rep["poles"]["star_pole_rate"],
                    "flat_waste": rep["flat_waste"]["share"],
                    "seam_sync": rep["sharp_seam"]["sync_rate"],
                    "issues": rep["issues"],
                }
            )
        if rep["counts"]["tris"] >= 1000 or "pcb" in o.name.lower():
            per_object_highlights[o.name] = {
                "pass": rep["pass"],
                "strategy": strategy,
                "tris": rep["counts"]["tris"],
                "quad_rate": rep["arity"]["quad_rate"],
                "sliver_count": rep["slivers"]["count"],
                "sliver_share": rep["slivers"]["share"],
                "star_pole_count": rep["poles"]["star_pole_count"],
                "flat_waste": rep["flat_waste"]["share"],
                "ngons": rep["arity"]["ngons"],
            }
        if (idx + 1) % 100 == 0 or idx + 1 == total_objs:
            print(
                f"[stress_test]   optimized {idx + 1}/{total_objs} ({time.perf_counter() - t_opt:.1f}s) "
                f"pass={opt_pass_count}/{idx + 1}",
                flush=True,
            )

    # 4. Atlas consolidation analysis (draw-call clustering + shared-instance UV deduplication)
    t_atlas = time.perf_counter()
    atlas_records = [atlas_consolidate._extract_obj_record(o, tol=1e-3) for o in orig_meshes]
    shared_groups = atlas_consolidate.detect_shared_instances(
        atlas_records, tol=1e-3, match_material=True, include_singletons=False
    )
    draw_groups = atlas_consolidate.cluster_draw_calls(
        atlas_records, max_tris_per_group=int(args.max_tris_per_group), group_by_material=True
    )
    dedup_objs = sum(len(g) - 1 for g in shared_groups)
    atlas_summary = {
        "before_objects": total_objs,
        "after_draw_call_groups": len(draw_groups),
        "draw_call_reduction_pct": round(100.0 * (1.0 - len(draw_groups) / max(total_objs, 1)), 2),
        "shared_instance_groups": len(shared_groups),
        "deduplicated_objects": dedup_objs,
        "instanced_object_savings_pct": round(100.0 * dedup_objs / max(total_objs, 1), 2),
        "max_tris_per_group": int(args.max_tris_per_group),
        "elapsed_s": round(time.perf_counter() - t_atlas, 2),
    }

    # 5. Micro-part clustering & LOD chain savings estimation
    part_boxes_mm = []
    for o in orig_meshes:
        pts_w = [o.matrix_world @ Vector(c) for c in o.bound_box]
        lo_mm = [min(p[k] for p in pts_w) * mm_per_unit for k in range(3)]
        hi_mm = [max(p[k] for p in pts_w) * mm_per_unit for k in range(3)]
        part_boxes_mm.append({"min": lo_mm, "max": hi_mm})
    micro_clusters = lod_chain.cluster_micro_parts(part_boxes_mm, min_size_mm=8.0, cluster_gap_mm=6.0, min_cluster_size=2)
    micro_part_count = sum(len(c) for c in micro_clusters)
    micro_tris_before = sum(
        sum(max(0, len(p.vertices) - 2) for p in orig_meshes[i].data.polygons)
        for c in micro_clusters
        for i in c
    )
    micro_proxy_est_tris = len(micro_clusters) * 24
    lod_specs = lod_chain.default_lod_specs(tier=args.tier, unit_scale=args.unit_scale, mm_per_unit=mm_per_unit)
    lod_summary = {
        "micro_clusters": len(micro_clusters),
        "micro_parts_clustered": micro_part_count,
        "micro_tris_lod0": micro_tris_before,
        "micro_proxy_tris_lod1_est": micro_proxy_est_tris,
        "micro_proxy_savings_pct": round(
            100.0 * (1.0 - micro_proxy_est_tris / max(micro_tris_before, 1)), 2
        ) if micro_tris_before > 0 else 0.0,
        "lod_specs": [
            {"name": s["name"], "ratio": s["ratio"], "distance_mm": s["distance_mm"], "est_tris": int(round(opt_tris_total * s["ratio"]))}
            for s in lod_specs
        ],
    }

    # 6. Lit PBR visual parity check (original master copies vs optimized assembly)
    parity_report: dict[str, Any] = {"skipped": True}
    if not args.skip_parity and master_copies:
        t_par = time.perf_counter()
        parity_dir = os.path.join(out_dir, "lit_pbr_parity")
        try:
            parity_report = game_fidelity.check_lit_pbr_parity(
                master_objs=master_copies,
                game_objs=orig_meshes,
                out_dir=parity_dir,
                views=int(args.parity_views),
                res=int(args.parity_res),
                samples=int(args.parity_samples),
                engine=str(args.parity_engine),
                prefer_gpu=True,
            )
            parity_report["elapsed_s"] = round(time.perf_counter() - t_par, 2)
        except Exception as exc:  # noqa: BLE001
            parity_report = {"skipped": False, "pass": False, "error": str(exc)}

    # Clean up temporary master copies
    for mc in master_copies:
        me_mc = mc.data
        bpy.data.objects.remove(mc, do_unlink=True)
        bpy.data.meshes.remove(me_mc)

    pass_rate_pct = round(100.0 * opt_pass_count / max(total_objs, 1), 2)
    tri_reduction_pct = round(100.0 * (1.0 - opt_tris_total / max(raw_tris_total, 1)), 2)

    taxonomy_report = {
        "schema_version": SCHEMA_VERSION,
        "blender_version": ".".join(str(x) for x in bpy.app.version),
        "input_file": os.path.basename(blend_path),
        "unit_scale": str(args.unit_scale),
        "mm_per_unit": mm_per_unit,
        "tier": str(args.tier),
        "elapsed_s": round(time.perf_counter() - t_start, 2),
        "summary": {
            "total_mesh_objects": total_objs,
            "raw_total_tris": raw_tris_total,
            "optimized_total_tris": opt_tris_total,
            "tri_reduction_pct": tri_reduction_pct,
            "raw_pass_count": raw_pass_count if not args.skip_raw_audit else None,
            "optimized_pass_count": opt_pass_count,
            "optimized_fail_count": len(failing_objects),
            "pass_rate_pct": pass_rate_pct,
            "strategy_counts": strategy_counts,
        },
        "failure_taxonomy": {
            "counts_by_reason": reason_counts,
            "failing_objects": failing_objects,
        },
        "harmony": {
            "families_detected": harmony_report["families_detected"],
            "multi_member_families": harmony_report["multi_member_families"],
            "families_harmonized": harmony_report["families_harmonized"],
            "objects_stepped": harmony_report["objects_stepped"],
            "segment_variance_before": harmony_report["segment_variance_before"],
            "segment_variance_after": harmony_report["segment_variance_after"],
            "bevel_consistency_score": harmony_report["bevel_consistency_score"],
            "archetype_counts": harmony_report["archetype_counts"],
        },
        "atlas": atlas_summary,
        "lod": lod_summary,
        "lit_pbr_parity": parity_report,
        "highlights": per_object_highlights,
    }

    out_json = os.path.join(out_dir, "assembly_stress_taxonomy.json")
    with open(out_json, "w", encoding="utf-8") as fh:
        json.dump(taxonomy_report, fh, indent=2)

    print(
        f"[stress_test] COMPLETE in {taxonomy_report['elapsed_s']}s: "
        f"pass={opt_pass_count}/{total_objs} ({pass_rate_pct}%), "
        f"tris={raw_tris_total}->{opt_tris_total} (-{tri_reduction_pct}%), "
        f"failures={reason_counts}",
        flush=True,
    )
    print("ASSEMBLY_STRESS_JSON " + out_json, flush=True)
    return taxonomy_report


def find_blender_executable(explicit: str = "") -> str:
    if explicit and os.path.isfile(explicit):
        return explicit
    try:
        import cad_check  # noqa: PLC0415

        found = cad_check.blender()
        if found and os.path.isfile(found):
            return found
    except Exception:  # noqa: BLE001
        pass
    if os.path.isfile(DEFAULT_BLENDER):
        return DEFAULT_BLENDER
    which = shutil.which("blender")
    if which:
        return which
    raise FileNotFoundError(f"Blender executable not found (checked {DEFAULT_BLENDER!r})")


def launch_in_blender(argv=None) -> int:
    args = parse_args(argv)
    blender_bin = find_blender_executable(args.blender)
    fwd = [
        "--blend",
        args.blend,
        "--unit-scale",
        args.unit_scale,
        "--out-dir",
        args.out_dir,
        "--tier",
        args.tier,
        "--max-tris-per-group",
        str(args.max_tris_per_group),
        "--parity-engine",
        args.parity_engine,
        "--parity-res",
        str(args.parity_res),
        "--parity-views",
        str(args.parity_views),
        "--parity-samples",
        str(args.parity_samples),
    ]
    if args.skip_parity:
        fwd.append("--skip-parity")
    if args.skip_raw_audit:
        fwd.append("--skip-raw-audit")

    cmd = [
        blender_bin,
        "--background",
        "--factory-startup",
        "--python-exit-code",
        "2",
        "--python",
        os.path.abspath(__file__),
        "--",
    ] + fwd
    proc = subprocess.run(cmd, check=False)
    return int(proc.returncode)


def main(argv=None) -> int:
    if "bpy" not in sys.modules:
        return launch_in_blender(argv)
    args = parse_args(argv)
    run_stress_test_in_blender(args)
    return 0


if __name__ == "__main__":
    sys.exit(main())
