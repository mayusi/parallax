"""Unit + Blender 5.2 integration tests for Phase 0.3, 1.1, 1.2, and 1.5:
  - Modular rbx.py extraction (rbx_core, rbx_export, rbx_bake, rbx_cad_bridge, rbx_primitives,
    rbx_matops, rbx_surface_ops, rbx_build_pipeline) & facade parity (< 2,500 lines)
  - Opt-in Asset.cut(..., clean=True) -> topo_boolean and Asset._unwrap(..., auto_seams=True) -> uv_autoseam
  - unit_scale ("studs" vs "meters") across topo_audit, retopo_hardsurface, retopo_organic, bake_cage
  - rbx_optimize v3.2 defaults (retopo_hardsurface / retopo_organic) + legacy=True fallback + lod_chain delegation
  - rbx_quality tiered hard/warn topology gating (hero/aaa game builds vs prop/draft/--geo/master)
"""

import ast
import json
import os
import subprocess
import sys
import tempfile
import unittest

import numpy as np

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.abspath(os.path.join(HERE, "..", "..", ".."))
BLENDER_DIR = os.path.join(ROOT, "kit", "blender")
sys.path.insert(0, BLENDER_DIR)
sys.path.insert(0, os.path.join(ROOT, "kit", "tools"))

import bake_cage as BC  # noqa: E402
import cad_check  # noqa: E402
import rbx_bake  # noqa: E402
import rbx_build_pipeline  # noqa: E402
import rbx_cad_bridge  # noqa: E402
import rbx_core  # noqa: E402
import rbx_export  # noqa: E402
import rbx_matops  # noqa: E402
import rbx_primitives  # noqa: E402
import rbx_surface_ops  # noqa: E402
import retopo_hardsurface as RHS  # noqa: E402
import retopo_organic as RO  # noqa: E402
import topo_audit as TA  # noqa: E402
import unit_scale as US  # noqa: E402

BLENDER = cad_check.blender() or r"C:\Program Files\Blender Foundation\Blender 5.2\blender.exe"


def _load_evaluate_topology_gate():
    """Lift pure `evaluate_topology_gate` out of rbx_quality.py for standalone Python 3.11 tests."""
    with open(os.path.join(BLENDER_DIR, "rbx_quality.py"), encoding="utf-8") as fh:
        src = fh.read()
    tree = ast.parse(src)
    fn = next(n for n in tree.body if isinstance(n, ast.FunctionDef) and n.name == "evaluate_topology_gate")
    ns = {}
    exec(compile(ast.Module([fn], []), "rbx_quality_gate", "exec"), ns)
    return ns["evaluate_topology_gate"]


evaluate_topology_gate = _load_evaluate_topology_gate()


class TestModularExtractionPure(unittest.TestCase):
    def test_extracted_modules_import_and_expose_expected_symbols(self):
        for mod in (
            rbx_core,
            rbx_export,
            rbx_bake,
            rbx_cad_bridge,
            rbx_primitives,
            rbx_matops,
            rbx_surface_ops,
            rbx_build_pipeline,
        ):
            self.assertTrue(hasattr(mod, "__all__"))
            self.assertGreater(len(mod.__all__), 5)

        # rbx_core shared constants & pure helpers
        self.assertTrue(callable(rbx_core.calm_normals))
        self.assertTrue(callable(rbx_core.grain_axis))
        self.assertTrue(callable(rbx_core.resolve_mm_per_unit))
        self.assertIn("PATTERNS", rbx_core.__all__)
        self.assertIn("GAME_GATES", rbx_core.__all__)
        self.assertEqual(rbx_core.resolve_mm_per_unit("studs"), 280.0)
        self.assertEqual(rbx_core.resolve_mm_per_unit("meters"), 1000.0)

        # rbx_cad_bridge
        self.assertTrue(callable(rbx_cad_bridge._cad_python))
        self.assertTrue(hasattr(rbx_cad_bridge, "CadBridgeMixin"))
        for name in ("cad", "cage", "pillow", "cast", "_cast_cad", "_ride", "_generator_record"):
            self.assertTrue(hasattr(rbx_cad_bridge.CadBridgeMixin, name), name)
            self.assertTrue(hasattr(rbx_cad_bridge, name), name)

        # rbx_export
        self.assertTrue(hasattr(rbx_export, "ExportMixin"))
        for name in ("also_gltf", "_export_glb", "_export", "_fbx", "_preview", "_studio", "_sheet"):
            self.assertTrue(hasattr(rbx_export.ExportMixin, name), name)
            self.assertTrue(hasattr(rbx_export, name), name)

        # rbx_bake
        self.assertTrue(hasattr(rbx_bake, "BakeMixin"))
        for name in ("bake_cage", "_bake", "_bake_inner", "_bake_pass", "_bake_parts", "_apply_baked"):
            self.assertTrue(hasattr(rbx_bake.BakeMixin, name), name)
            self.assertTrue(hasattr(rbx_bake, name), name)
        self.assertTrue(callable(rbx_bake.build_v32_bake_cage))
        self.assertTrue(callable(rbx_bake.bake_v32_maps))

        # rbx_primitives
        self.assertTrue(hasattr(rbx_primitives, "PrimitivesMixin"))
        for name in (
            "box", "wedge", "extrude", "carve", "cylinder", "sphere", "loft",
            "tube", "sweep", "moulding", "slab", "mesh", "adaptive_segments",
        ):
            self.assertTrue(hasattr(rbx_primitives.PrimitivesMixin, name), name)
            self.assertTrue(hasattr(rbx_primitives, name), name)

        # rbx_matops
        self.assertTrue(hasattr(rbx_matops, "MaterialOpsMixin"))
        for name in (
            "material", "_scan_material", "_stamp_bump", "stamp", "ornament",
            "contact", "mask", "vertex_paint", "trim_sheet", "decal", "_wood_attrs",
            "CONTACT_KINDS",
        ):
            self.assertTrue(hasattr(rbx_matops.MaterialOpsMixin, name), name)
            self.assertTrue(hasattr(rbx_matops, name), name)

        # rbx_surface_ops
        self.assertTrue(hasattr(rbx_surface_ops, "SurfaceOpsMixin"))
        for name in (
            "cut", "_cut_out", "_unwrap", "flow", "cloth", "sculpt", "fracture",
            "relief", "kitbash", "import_mesh", "PRIVATE_ONLY_ENGINES",
        ):
            self.assertTrue(hasattr(rbx_surface_ops.SurfaceOpsMixin, name), name)
            self.assertTrue(hasattr(rbx_surface_ops, name), name)

        # rbx_build_pipeline
        self.assertTrue(hasattr(rbx_build_pipeline, "BuildPipelineMixin"))
        for name in (
            "build", "_topology_check", "_seam_check", "_exploded", "_emit",
            "_sheet_finish", "_join", "GEN_QUAD_BAR", "GEN_TOPO_MIN",
        ):
            self.assertTrue(hasattr(rbx_build_pipeline.BuildPipelineMixin, name), name)
            self.assertTrue(hasattr(rbx_build_pipeline, name), name)

    def test_rbx_py_declares_mixin_inheritance_and_keeps_ast_hooks(self):
        with open(os.path.join(BLENDER_DIR, "rbx.py"), encoding="utf-8") as fh:
            src = fh.read()
        line_count = len(src.splitlines())
        self.assertLess(line_count, 2500, f"rbx.py must stay strictly < 2500 lines (got {line_count})")
        tree = ast.parse(src)
        asset_cls = next(n for n in tree.body if isinstance(n, ast.ClassDef) and n.name == "Asset")
        bases = [ast.unparse(b) for b in asset_cls.bases]
        for expected_base in (
            "rbx_primitives.PrimitivesMixin",
            "rbx_matops.MaterialOpsMixin",
            "rbx_surface_ops.SurfaceOpsMixin",
            "rbx_build_pipeline.BuildPipelineMixin",
            "rbx_cad_bridge.CadBridgeMixin",
            "rbx_bake.BakeMixin",
            "rbx_export.ExportMixin",
            "rbx_v4_api.V4AuthoringMixin",
        ):
            self.assertIn(expected_base, bases)
        # SurfaceOpsMixin must precede V4AuthoringMixin so Asset.kitbash handles both legacy and v4 dispatch
        self.assertLess(bases.index("rbx_surface_ops.SurfaceOpsMixin"), bases.index("rbx_v4_api.V4AuthoringMixin"))
        # Ensure AST/regex compatibility hooks remain in rbx.py
        self.assertTrue(any(isinstance(n, ast.FunctionDef) and n.name == "grain_axis" for n in tree.body))
        self.assertTrue(any(isinstance(n, ast.FunctionDef) and n.name == "_count_calls" for n in tree.body))
        self.assertIn("PATTERNS = (", src)
        self.assertIn("PRIVATE_ONLY_ENGINES", src)


class TestUnitScalePure(unittest.TestCase):
    def test_topo_audit_unit_scale_meters_vs_studs(self):
        # Asymmetric offset of 0.5 mm:
        # In studs: 0.5 / 280.0 = 0.0017857 studs -> > default 0.28 mm (0.001 studs)
        # In meters: 0.5 / 1000.0 = 0.0005 m -> > default 0.28 mm (0.00028 m)
        # Both should report the EXACT same physical max_error_mm (~0.5 mm) and detect asymmetry!
        verts_studs = np.array(
            [(-1.0, 0.0, 0.0), (1.0 + 0.5 / 280.0, 0.0, 0.0), (0.0, 1.0, 0.0), (0.0, 0.0, 1.0)],
            dtype=float,
        )
        verts_meters = verts_studs * (280.0 / 1000.0)
        polys = [(0, 1, 2), (0, 2, 3), (1, 3, 2), (0, 3, 1)]

        rep_studs = TA.audit_mesh_data(verts_studs, polys, unit_scale="studs")
        rep_meters = TA.audit_mesh_data(verts_meters, polys, unit_scale="meters")

        self.assertEqual(rep_studs["mm_per_unit"], 280.0)
        self.assertEqual(rep_meters["mm_per_unit"], 1000.0)
        self.assertAlmostEqual(rep_studs["symmetry"]["max_error_mm"], rep_meters["symmetry"]["max_error_mm"], places=3)
        self.assertEqual(rep_studs["symmetry"]["rate"], rep_meters["symmetry"]["rate"])

        # Same physical tolerance in mm (1.0 mm) passes both studs and meters!
        rep_s_ok = TA.audit_mesh_data(verts_studs, polys, unit_scale="studs", sym_tol_mm=1.0)
        rep_m_ok = TA.audit_mesh_data(verts_meters, polys, unit_scale="meters", sym_tol_mm=1.0)
        self.assertEqual(rep_s_ok["symmetry"]["rate"], 1.0)
        self.assertEqual(rep_m_ok["symmetry"]["rate"], 1.0)

    def test_target_cylinder_segments_matches_physical_mm_across_scales(self):
        # 10 mm radius (20 mm diameter) -> 8 segs in BOTH studs and meters
        self.assertEqual(RHS.target_cylinder_segments(US.mm_to_units(10.0, "studs"), unit_scale="studs"), 8)
        self.assertEqual(RHS.target_cylinder_segments(US.mm_to_units(10.0, "meters"), unit_scale="meters"), 8)
        # 30 mm radius -> 12 segs
        self.assertEqual(RHS.target_cylinder_segments(US.mm_to_units(30.0, "studs"), unit_scale="studs"), 12)
        self.assertEqual(RHS.target_cylinder_segments(US.mm_to_units(30.0, "meters"), unit_scale="meters"), 12)
        # 80 mm radius -> 16 segs
        self.assertEqual(RHS.target_cylinder_segments(US.mm_to_units(80.0, "studs"), unit_scale="studs"), 16)
        self.assertEqual(RHS.target_cylinder_segments(US.mm_to_units(80.0, "meters"), unit_scale="meters"), 16)
        # 200 mm radius -> 24 segs
        self.assertEqual(RHS.target_cylinder_segments(US.mm_to_units(200.0, "studs"), unit_scale="studs"), 24)
        self.assertEqual(RHS.target_cylinder_segments(US.mm_to_units(200.0, "meters"), unit_scale="meters"), 24)
        # 400 mm radius -> 32 segs
        self.assertEqual(RHS.target_cylinder_segments(US.mm_to_units(400.0, "studs"), unit_scale="studs"), 32)
        self.assertEqual(RHS.target_cylinder_segments(US.mm_to_units(400.0, "meters"), unit_scale="meters"), 32)

    def test_flat_waste_exempts_holed_plate_quad_support_rings_but_flags_unholed_grid(self):
        # 1. Unholed 4x4 flat quad grid: 9 redundant interior vertices -> NOT exempted
        nx, nz = 4, 4
        grid_v = np.array([(float(x), 0.0, float(z)) for z in range(nz + 1) for x in range(nx + 1)], dtype=float)
        grid_p = [
            (z * (nx + 1) + x, z * (nx + 1) + x + 1, (z + 1) * (nx + 1) + x + 1, (z + 1) * (nx + 1) + x)
            for z in range(nz)
            for x in range(nx)
        ]
        rep_grid = TA.audit_mesh_data(grid_v, grid_p, profile="hardsurface")
        self.assertEqual(rep_grid["flat_waste"]["verts"], 9)
        self.assertEqual(rep_grid["flat_waste"]["raw_verts"], 9)
        self.assertEqual(rep_grid["flat_waste"]["hole_support_exempt_verts"], 0)

        # 2. Perforated planar plate with concentric quad support ring around a center hole (3 radial rings:
        # inner hole rim r=0.5, middle quad support collar r=0.8, outer perimeter r=1.5 -> 8 interior valence-4 verts)
        n = 8
        verts = []
        for r in (0.5, 0.8, 1.5):
            for k in range(n):
                ang = 2.0 * np.pi * k / n
                verts.append((r * np.cos(ang), r * np.sin(ang), 0.0))
        polys = []
        for ring in range(2):
            base0 = ring * n
            base1 = (ring + 1) * n
            for k in range(n):
                kn = (k + 1) % n
                polys.append((base0 + k, base0 + kn, base1 + kn, base1 + k))
        rep_hole = TA.audit_mesh_data(np.array(verts, dtype=float), polys, profile="hardsurface")
        self.assertEqual(rep_hole["flat_waste"]["raw_verts"], n)
        self.assertEqual(rep_hole["flat_waste"]["hole_support_exempt_verts"], n)
        self.assertEqual(rep_hole["flat_waste"]["verts"], 0)
        self.assertEqual(rep_hole["flat_waste"]["share"], 0.0)
        self.assertTrue(rep_hole["gates"]["flat_waste"]["ok"])


class TestTieredTopologyGatePure(unittest.TestCase):
    def _clean_topo(self):
        return {
            "profile": "hardsurface",
            "ngons": 0,
            "ngon_rate": 0.0,
            "quad_rate": 0.95,
            "sliver_rate": 0.0,
            "star_pole_rate": 0.0,
            "flat_waste": 0.02,
            "sharp_count": 12,
            "has_uvs": True,
            "sharp_seam_sync": 1.0,
            "pass": True,
            "issues": [],
        }

    def test_hero_and_aaa_game_builds_enforce_hard_errors(self):
        for tier in ("hero", "aaa"):
            # Clean mesh passes
            clean = evaluate_topology_gate(self._clean_topo(), tier=tier, stage="game")
            self.assertTrue(clean["ok"])
            self.assertTrue(clean["hard_gated"])

            # 1. ngons > 0 -> hard error
            bad_ngon = {**self._clean_topo(), "ngons": 2, "ngon_rate": 0.02, "pass": False}
            res = evaluate_topology_gate(bad_ngon, tier=tier, stage="game")
            self.assertFalse(res["ok"])
            self.assertEqual(res["severity"], "error")

            # 2. sliver_rate > 0.01 -> hard error
            bad_sliv = {**self._clean_topo(), "sliver_rate": 0.025, "pass": False}
            res = evaluate_topology_gate(bad_sliv, tier=tier, stage="game")
            self.assertFalse(res["ok"])
            self.assertEqual(res["severity"], "error")

            # 3. sharp_seam_sync < 0.95 (with UVs and sharp edges) -> hard error
            bad_seam = {**self._clean_topo(), "sharp_seam_sync": 0.80, "has_uvs": True, "sharp_count": 10, "pass": False}
            res = evaluate_topology_gate(bad_seam, tier=tier, stage="game")
            self.assertFalse(res["ok"])
            self.assertEqual(res["severity"], "error")

            # Without UVs, sharp_seam_sync is NOT a hard error
            no_uv = {**self._clean_topo(), "sharp_seam_sync": 0.0, "has_uvs": False, "sharp_count": 10, "pass": True}
            res_nouv = evaluate_topology_gate(no_uv, tier=tier, stage="game")
            self.assertTrue(res_nouv["ok"])

            # 4. flat_waste > 0.20 -> hard error
            bad_flat = {**self._clean_topo(), "flat_waste": 0.35, "pass": False}
            res = evaluate_topology_gate(bad_flat, tier=tier, stage="game")
            self.assertFalse(res["ok"])
            self.assertEqual(res["severity"], "error")

    def test_prop_draft_geo_master_stay_warn_only(self):
        bad = {**self._clean_topo(), "ngons": 5, "ngon_rate": 0.10, "sliver_rate": 0.05, "flat_waste": 0.40, "pass": False}

        for kwargs in (
            {"tier": "prop", "stage": "game"},
            {"tier": "hero", "stage": "master"},
            {"tier": "aaa", "stage": "master"},
            {"tier": "hero", "stage": "game", "draft": True},
            {"tier": "aaa", "stage": "draft"},
            {"tier": "hero", "stage": "game", "geo": True},
        ):
            res = evaluate_topology_gate(bad, **kwargs)
            self.assertFalse(res["ok"], kwargs)
            self.assertEqual(res["severity"], "warn", kwargs)
            self.assertFalse(res["hard_gated"], kwargs)


_BLENDER_DRIVER = r"""
import json
import math
import os
import sys

import bmesh
import bpy
from mathutils import Matrix

ROOT = sys.argv[sys.argv.index("--") + 1]
sys.path.insert(0, os.path.join(ROOT, "kit", "blender"))

import bake_cage as BC
import rbx
import rbx_bake
import rbx_build_pipeline
import rbx_cad_bridge
import rbx_core
import rbx_export
import rbx_matops
import rbx_optimize as O
import rbx_primitives
import rbx_quality as Q
import rbx_surface_ops
import retopo_hardsurface as RHS
import retopo_organic as RO
import topo_audit as TA
import unit_scale as US


def clear_scene():
    bpy.ops.wm.read_factory_settings(use_empty=True)


def make_hs_box_cyl(name, scale=1.0):
    bm = bmesh.new()
    ret_box = bmesh.ops.create_cube(bm, size=1.0 * scale)
    edges = list({e for v in ret_box["verts"] for e in v.link_edges})
    bmesh.ops.subdivide_edges(bm, edges=edges, cuts=4, use_grid_fill=True)
    ret_cyl = bmesh.ops.create_cone(
        bm, cap_ends=True, cap_tris=True, segments=48, radius1=0.10 * scale, radius2=0.10 * scale, depth=0.8 * scale
    )
    bmesh.ops.translate(bm, verts=ret_cyl["verts"], vec=(0.8 * scale, 0.0, 0.0))
    me = bpy.data.meshes.new(name)
    bm.to_mesh(me)
    bm.free()
    obj = bpy.data.objects.new(name, me)
    bpy.context.scene.collection.objects.link(obj)
    return obj


def make_organic_mesh(name, scale=1.0):
    bm = bmesh.new()
    bmesh.ops.create_icosphere(bm, subdivisions=4, radius=0.8 * scale)
    for v in bm.verts:
        p = v.co.normalized()
        v.co = p * (0.8 * scale * (1.0 + 0.12 * math.cos(3.0 * p.y) + 0.08 * math.sin(2.0 * p.z)))
    for f in bm.faces:
        f.smooth = True
    me = bpy.data.meshes.new(name)
    bm.to_mesh(me)
    bm.free()
    obj = bpy.data.objects.new(name, me)
    bpy.context.scene.collection.objects.link(obj)
    return obj


clear_scene()

# 1. Verify rbx facade parity with extracted modules
facade_checks = {
    "bl_from_rbx": rbx.BL_FROM_RBX is rbx_core.BL_FROM_RBX,
    "calm_normals": rbx.calm_normals is rbx_core.calm_normals,
    "cad_python": rbx._cad_python is rbx_cad_bridge._cad_python,
    "is_cad_mixin": issubclass(rbx.Asset, rbx_cad_bridge.CadBridgeMixin),
    "is_bake_mixin": issubclass(rbx.Asset, rbx_bake.BakeMixin),
    "is_export_mixin": issubclass(rbx.Asset, rbx_export.ExportMixin),
    "is_primitives_mixin": issubclass(rbx.Asset, rbx_primitives.PrimitivesMixin),
    "is_matops_mixin": issubclass(rbx.Asset, rbx_matops.MaterialOpsMixin),
    "is_surface_ops_mixin": issubclass(rbx.Asset, rbx_surface_ops.SurfaceOpsMixin),
    "is_build_pipeline_mixin": issubclass(rbx.Asset, rbx_build_pipeline.BuildPipelineMixin),
    "asset_has_cad": hasattr(rbx.Asset, "cad"),
    "asset_has_cast": hasattr(rbx.Asset, "cast"),
    "asset_has_pillow": hasattr(rbx.Asset, "pillow"),
    "asset_has_fbx": hasattr(rbx.Asset, "_fbx"),
    "asset_has_export_glb": hasattr(rbx.Asset, "_export_glb"),
    "asset_has_bake_inner": hasattr(rbx.Asset, "_bake_inner"),
    "asset_has_bake_cage": hasattr(rbx.Asset, "bake_cage"),
    "asset_has_box": hasattr(rbx.Asset, "box"),
    "asset_has_sweep": hasattr(rbx.Asset, "sweep"),
    "asset_has_adaptive_segments": hasattr(rbx.Asset, "adaptive_segments"),
    "asset_has_material": hasattr(rbx.Asset, "material"),
    "asset_has_scan_material": hasattr(rbx.Asset, "_scan_material"),
    "asset_has_stamp_bump": hasattr(rbx.Asset, "_stamp_bump"),
    "asset_has_cut": hasattr(rbx.Asset, "cut"),
    "asset_has_cut_out": hasattr(rbx.Asset, "_cut_out"),
    "asset_has_unwrap": hasattr(rbx.Asset, "_unwrap"),
    "asset_has_kitbash": hasattr(rbx.Asset, "kitbash"),
    "asset_has_build": hasattr(rbx.Asset, "build"),
    "asset_has_topology_check": hasattr(rbx.Asset, "_topology_check"),
    "asset_has_seam_check": hasattr(rbx.Asset, "_seam_check"),
    "asset_has_exploded": hasattr(rbx.Asset, "_exploded"),
    "asset_has_emit": hasattr(rbx.Asset, "_emit"),
    "asset_has_sheet_finish": hasattr(rbx.Asset, "_sheet_finish"),
    "all_primitives_bound": all(hasattr(rbx.Asset, n) for n in rbx_primitives.__all__ if n != "PrimitivesMixin"),
    "all_matops_bound": all(hasattr(rbx.Asset, n) for n in rbx_matops.__all__ if n != "MaterialOpsMixin"),
    "all_surface_ops_bound": all(hasattr(rbx.Asset, n) for n in rbx_surface_ops.__all__ if n != "SurfaceOpsMixin"),
    "all_build_pipeline_bound": all(hasattr(rbx.Asset, n) for n in rbx_build_pipeline.__all__ if n != "BuildPipelineMixin"),
}

# 1b. Verify opt-in Asset.cut(..., clean=True) and Asset._unwrap(..., auto_seams=True) in Blender 5.2
a_opt = rbx.Asset("_selftest_modular_optin", wipe=True)
a_opt.material("steel", color=(0.55, 0.57, 0.60), metal=0.9, rough=0.35)
a_opt.material("dark", color=(0.10, 0.10, 0.12), metal=0.0, rough=0.6)
body = a_opt.box("CutBlock", size=(2.0, 1.0, 2.0), pos=(0.0, 0.5, 0.0), mat="steel", bevel=0.0)
cutter = a_opt.cylinder("CutHole", radius=0.35, length=2.0, pos=(0.0, 0.5, 0.0), mat="dark", axis="Y")
cut_obj = a_opt.cut("CutBlock", cutter, clean=True)
cut_audit = TA.audit_object(cut_obj, profile="hardsurface")
cut_clean_entries = list(a_opt.design.get("boolean_clean") or [])

cyl_uv = a_opt.cylinder("AutoSeamCyl", radius=0.4, length=1.6, pos=(3.0, 0.8, 0.0), mat="steel", axis="Y")
autoseam_rep = a_opt._unwrap(cyl_uv, group="main", auto_seams=True)
autoseam_has_uvs = bool(cyl_uv.data.uv_layers and len(cyl_uv.data.uv_layers.active.data) == len(cyl_uv.data.loops))
autoseam_seams_marked = sum(1 for e in cyl_uv.data.edges if e.use_seam)
adaptive_segs_studs = a_opt.adaptive_segments(US.mm_to_units(30.0, "studs"), unit_scale="studs")
adaptive_segs_meters = a_opt.adaptive_segments(US.mm_to_units(30.0, "meters"), unit_scale="meters")
clear_scene()

# 2. Verify rbx_optimize v3.2 defaults & legacy fallback
hs_default = make_hs_box_cyl("HS_Default", scale=1.0)
tris_hs_def = O.reduce(hs_default, 300)
method_hs_def = hs_default.get("kit_reduce")

hs_legacy = make_hs_box_cyl("HS_Legacy", scale=1.0)
tris_hs_leg = O.reduce(hs_legacy, 300, legacy=True)
method_hs_leg = hs_legacy.get("kit_reduce")

org_default = make_organic_mesh("Org_Default", scale=1.0)
tris_org_def = O.reduce(org_default, 800, form="organic")
method_org_def = org_default.get("kit_reduce")

org_retopo = make_organic_mesh("Org_Retopo", scale=1.0)
tris_org_retopo = O.retopo(org_retopo, 800)

# 3. Verify lod_chain delegation in build_lods & lod_preview
lod_src = make_organic_mesh("LOD_Src", scale=1.0)
lod_chain_res = O.build_lods(lod_src, unit_scale="studs", link_to_scene=False)
lod_prev_chain = O.lod_preview(lod_src, mm_per_stud=280.0, use_lod_chain=True)
# Clean up temporary LOD objects
for lo in lod_chain_res.get("objects", {}).values():
    me = lo.data
    bpy.data.objects.remove(lo, do_unlink=True)
    if me and me.users == 0:
        bpy.data.meshes.remove(me)

# 4. Verify unit_scale="meters" vs "studs" across retopo_hardsurface, retopo_organic, bake_cage
# Studs object at scale 1.0 vs identical physical object in meters at scale 0.28!
s_hs = make_hs_box_cyl("Scale_Studs_HS", scale=1.0)
m_hs = make_hs_box_cyl("Scale_Meters_HS", scale=0.28)
res_s_hs = RHS.optimize_hardsurface(s_hs, 400, bevel_width_mm=5.6, unit_scale="studs")
res_m_hs = RHS.optimize_hardsurface(m_hs, 400, bevel_width_mm=5.6, unit_scale="meters")

# Bake cage studs vs meters on identical physical geometry (high proud by 14 mm on +Z)
def make_cage_pair(prefix, scale):
    bm_lo = bmesh.new()
    bmesh.ops.create_cube(bm_lo, size=1.0 * scale)
    me_lo = bpy.data.meshes.new(prefix + "_Low")
    bm_lo.to_mesh(me_lo)
    bm_lo.free()
    lo = bpy.data.objects.new(prefix + "_Low", me_lo)
    bpy.context.scene.collection.objects.link(lo)

    bm_hi = bmesh.new()
    bmesh.ops.create_cube(bm_hi, size=1.0 * scale)
    ret = bmesh.ops.create_cube(bm_hi, size=0.3 * scale)
    # Offset proud by 0.05 studs = 14 mm
    bmesh.ops.translate(bm_hi, verts=ret["verts"], vec=(0.0, 0.0, 0.40 * scale))
    me_hi = bpy.data.meshes.new(prefix + "_High")
    bm_hi.to_mesh(me_hi)
    bm_hi.free()
    hi = bpy.data.objects.new(prefix + "_High", me_hi)
    bpy.context.scene.collection.objects.link(hi)
    return lo, hi

lo_s, hi_s = make_cage_pair("CageStuds", 1.0)
lo_m, hi_m = make_cage_pair("CageMeters", 0.28)
cage_s = BC.build_bake_cage(lo_s, hi_s, unit_scale="studs")
cage_m = BC.build_bake_cage(lo_m, hi_m, unit_scale="meters")
# Also verify rbx_bake.build_v32_bake_cage delegation
cage_via_rbx_bake = rbx_bake.build_v32_bake_cage(lo_m, hi_m, unit_scale="meters")

# Organic project_to_master reports max_dev_mm using resolved mm_per_unit
org_hi_m = make_organic_mesh("OrgHi_Meters", scale=0.28)
org_lo_m = org_hi_m.copy()
org_lo_m.data = org_hi_m.data.copy()
bpy.context.scene.collection.objects.link(org_lo_m)
org_m_res = RO.retopo_organic(org_lo_m, org_hi_m, target_tris=600, unit_scale="meters")

# 5. Verify rbx_quality._topology_audit includes ngons, has_uvs, sharp_count
bm_bad = bmesh.new()
vs = [bm_bad.verts.new(c) for c in [(0, 0, 0), (1, 0, 0), (1.3, 0.7, 0), (0.5, 1.2, 0), (-0.3, 0.7, 0)]]
bm_bad.faces.new(vs)  # 5-gon
me_bad = bpy.data.meshes.new("BadNgon")
bm_bad.to_mesh(me_bad)
bm_bad.free()
bad_obj = bpy.data.objects.new("BadNgon", me_bad)
bpy.context.scene.collection.objects.link(bad_obj)
topo_agg = Q._topology_audit([bad_obj])
gate_hero = Q.evaluate_topology_gate(topo_agg, tier="hero", stage="game")
gate_prop = Q.evaluate_topology_gate(topo_agg, tier="prop", stage="game")

out = {
    "facade": facade_checks,
    "optin_ops": {
        "cut_clean_count": len(cut_clean_entries),
        "cut_ngons": cut_audit["arity"]["ngons"],
        "cut_clean_ok": bool(cut_clean_entries and isinstance(cut_clean_entries[0].get("result"), dict)),
        "autoseam_ok": bool(isinstance(autoseam_rep, dict) and autoseam_rep.get("seam_edges", 0) > 0),
        "autoseam_seam_edges": int(autoseam_rep.get("seam_edges", 0)) if isinstance(autoseam_rep, dict) else 0,
        "autoseam_has_uvs": autoseam_has_uvs,
        "autoseam_seams_marked": autoseam_seams_marked,
        "adaptive_segs_studs": adaptive_segs_studs,
        "adaptive_segs_meters": adaptive_segs_meters,
    },
    "optimize": {
        "hs_default_method": method_hs_def,
        "hs_default_tris": tris_hs_def,
        "hs_legacy_method": method_hs_leg,
        "hs_legacy_tris": tris_hs_leg,
        "org_default_method": method_org_def,
        "org_default_tris": tris_org_def,
        "org_retopo_tris": tris_org_retopo,
    },
    "lod": {
        "levels_count": len(lod_chain_res["levels"]),
        "has_lod1_screen_err": "screen_error_px" in lod_prev_chain["lod1"],
        "render_fidelity": lod_prev_chain["render_fidelity"],
    },
    "scale_hs": {
        "studs_bevel_u": res_s_hs["normals"]["bevel_width_units"],
        "meters_bevel_u": res_m_hs["normals"]["bevel_width_units"],
        "studs_bevel_mm": res_s_hs["normals"]["bevel_width_mm"],
        "meters_bevel_mm": res_m_hs["normals"]["bevel_width_mm"],
        "studs_cyl_stepped": res_s_hs["cylinders_stepped"],
        "meters_cyl_stepped": res_m_hs["cylinders_stepped"],
        "studs_edges_dissolved": res_s_hs["edges_dissolved"],
        "meters_edges_dissolved": res_m_hs["edges_dissolved"],
        "studs_tris": res_s_hs["tris_after"],
        "meters_tris": res_m_hs["tris_after"],
    },
    "scale_cage": {
        "studs_max_mm": cage_s["max_depth_mm"],
        "meters_max_mm": cage_m["max_depth_mm"],
        "studs_mean_mm": cage_s["mean_depth_mm"],
        "meters_mean_mm": cage_m["mean_depth_mm"],
        "rbx_bake_delegate_mm": cage_via_rbx_bake["max_depth_mm"],
        "studs_si": cage_s["self_intersections"],
        "meters_si": cage_m["self_intersections"],
    },
    "scale_organic": {
        "ok": org_m_res["ok"],
        "mm_per_unit": org_m_res["mm_per_unit"],
        "max_dev_mm": org_m_res["max_dev_mm"],
        "proj_mm_per_unit": org_m_res["projection"]["mm_per_unit"],
    },
    "topo_gate": {
        "ngons": topo_agg["ngons"],
        "hero_ok": gate_hero["ok"],
        "hero_sev": gate_hero["severity"],
        "prop_ok": gate_prop["ok"],
        "prop_sev": gate_prop["severity"],
    },
}
print("MODULAR_RESULT " + json.dumps(out))
"""


@unittest.skipUnless(BLENDER and os.path.isfile(BLENDER), "Blender not found")
class TestModularAndScaleBlender(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        fd, driver = tempfile.mkstemp(suffix="_rbx_modular_driver.py")
        os.close(fd)
        with open(driver, "w", encoding="utf-8") as fh:
            fh.write(_BLENDER_DRIVER)
        try:
            proc = subprocess.run(
                [BLENDER, "-b", "--factory-startup", "--python-exit-code", "2", "-P", driver, "--", ROOT],
                cwd=ROOT,
                capture_output=True,
                text=True,
                encoding="utf-8",
                errors="replace",
                timeout=300,
            )
        finally:
            if os.path.isfile(driver):
                os.remove(driver)
        line = next((ln for ln in proc.stdout.splitlines() if ln.startswith("MODULAR_RESULT ")), None)
        if line is None:
            raise AssertionError(f"Blender failed (code {proc.returncode}):\n{proc.stdout[-1500:]}\n{proc.stderr[-1500:]}")
        cls.data = json.loads(line[len("MODULAR_RESULT "):])

    def test_rbx_facade_matches_extracted_modules(self):
        for k, v in self.data["facade"].items():
            self.assertTrue(v, f"Facade check failed: {k}")

    def test_optin_cut_clean_and_unwrap_autoseams_in_blender(self):
        op = self.data["optin_ops"]
        self.assertEqual(op["cut_clean_count"], 1)
        self.assertTrue(op["cut_clean_ok"])
        self.assertEqual(op["cut_ngons"], 0)
        self.assertTrue(op["autoseam_ok"])
        self.assertGreater(op["autoseam_seam_edges"], 0)
        self.assertTrue(op["autoseam_has_uvs"])
        self.assertGreater(op["autoseam_seams_marked"], 0)
        self.assertEqual(op["adaptive_segs_studs"], 12)
        self.assertEqual(op["adaptive_segs_meters"], 12)

    def test_rbx_optimize_v32_defaults_and_legacy_fallback(self):
        opt = self.data["optimize"]
        self.assertEqual(opt["hs_default_method"], "hardsurface")
        self.assertEqual(opt["hs_legacy_method"], "decimate")
        self.assertEqual(opt["org_default_method"], "organic")
        self.assertIsNotNone(opt["org_retopo_tris"])
        self.assertGreater(opt["org_retopo_tris"], 0)

    def test_lod_chain_delegation(self):
        lod = self.data["lod"]
        self.assertGreaterEqual(lod["levels_count"], 2)
        self.assertTrue(lod["has_lod1_screen_err"])
        self.assertIn(lod["render_fidelity"], ("Automatic", "Precise"))

    def test_unit_scale_meters_vs_studs_parity_in_blender(self):
        hs = self.data["scale_hs"]
        # 5.6 mm = 0.02 studs = 0.0056 meters
        self.assertAlmostEqual(hs["studs_bevel_u"], 5.6 / 280.0, places=5)
        self.assertAlmostEqual(hs["meters_bevel_u"], 5.6 / 1000.0, places=5)
        self.assertAlmostEqual(hs["studs_bevel_mm"], 5.6, places=3)
        self.assertAlmostEqual(hs["meters_bevel_mm"], 5.6, places=3)
        self.assertEqual(hs["studs_cyl_stepped"], hs["meters_cyl_stepped"])
        self.assertEqual(hs["studs_edges_dissolved"], hs["meters_edges_dissolved"])
        self.assertLessEqual(abs(hs["studs_tris"] - hs["meters_tris"]), 12)

        cage = self.data["scale_cage"]
        self.assertEqual(cage["studs_si"], 0)
        self.assertEqual(cage["meters_si"], 0)
        self.assertAlmostEqual(cage["studs_max_mm"], cage["meters_max_mm"], delta=0.25)
        self.assertAlmostEqual(cage["studs_mean_mm"], cage["meters_mean_mm"], delta=0.25)
        self.assertAlmostEqual(cage["rbx_bake_delegate_mm"], cage["meters_max_mm"], delta=0.01)

        org = self.data["scale_organic"]
        self.assertTrue(org["ok"])
        self.assertEqual(org["mm_per_unit"], 1000.0)
        self.assertEqual(org["proj_mm_per_unit"], 1000.0)
        self.assertGreaterEqual(org["max_dev_mm"], 0.0)

    def test_tiered_topology_gate_on_real_blender_mesh(self):
        tg = self.data["topo_gate"]
        self.assertEqual(tg["ngons"], 1)
        self.assertFalse(tg["hero_ok"])
        self.assertEqual(tg["hero_sev"], "error")
        self.assertFalse(tg["prop_ok"])
        self.assertEqual(tg["prop_sev"], "warn")


if __name__ == "__main__":
    unittest.main()
