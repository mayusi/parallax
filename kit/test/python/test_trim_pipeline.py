"""Pure-Python + Blender 5.2 tests for kit/blender/trim_pipeline.py (Phase 5.3)."""

import json
import math
import os
import subprocess
import sys
import tempfile
import unittest

import numpy as np

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.abspath(os.path.join(HERE, "..", "..", ".."))
sys.path.insert(0, os.path.join(ROOT, "kit", "blender"))
sys.path.insert(0, os.path.join(ROOT, "kit", "tools"))

import cad_check  # noqa: E402
import trim_pipeline as TP  # noqa: E402

BLENDER = cad_check.blender() or r"C:\Program Files\Blender Foundation\Blender 5.2\blender.exe"


class TestTrimPipelinePure(unittest.TestCase):
    def test_trim_sheet_spec_presets_and_validation(self):
        hs = TP.TrimSheetSpec.default_hard_surface(tex_res=2048)
        val = hs.validate()
        self.assertTrue(val["ok"], val)
        self.assertEqual(val["errors"], [])
        self.assertGreaterEqual(val["band_count"], 5)
        self.assertGreater(val["coverage"], 0.80)

        # Lookup by name and by material_role
        self.assertEqual(hs.get_band("rivet_row").material_role, "rivet_row")
        self.assertEqual(hs.get_band("vent").name, "vent_louvers")

        arch = TP.TrimSheetSpec.default_architectural(tex_res=2048)
        self.assertTrue(arch.validate()["ok"])
        self.assertEqual(arch.get_band("wood_plank").name, "wood_plank_broad")
        self.assertEqual(arch.get_band("fabric_hem").material_role, "fabric_hem")

        # Overlapping bands fail validation
        bad = TP.TrimSheetSpec(
            name="BadOverlap",
            bands=[
                TP.TrimBand("a", 0.0, 0.5),
                TP.TrimBand("b", 0.45, 0.9),
            ],
        )
        self.assertFalse(bad.validate()["ok"])

        # Duplicate names fail validation
        dup = TP.TrimSheetSpec(
            name="BadDup",
            bands=[
                TP.TrimBand("same", 0.0, 0.3),
                TP.TrimBand("same", 0.4, 0.7),
            ],
        )
        self.assertFalse(dup.validate()["ok"])

    def test_rectify_open_curved_quad_strip_world_scale_and_zero_bleed(self):
        # Curved 8-segment ribbon in meters: 8 quads, each 0.5m long -> 4.0m total length
        verts = []
        quads = []
        n_seg = 8
        for i in range(n_seg + 1):
            ang = 0.25 * math.pi * (i / n_seg)
            x = (4.0 / (0.25 * math.pi)) * math.sin(ang)
            y = (4.0 / (0.25 * math.pi)) * (1.0 - math.cos(ang))
            verts.append([x, y, 0.0])
            verts.append([x, y, 0.2])
        for i in range(n_seg):
            b0, t0 = 2 * i, 2 * i + 1
            b1, t1 = 2 * (i + 1), 2 * (i + 1) + 1
            quads.append((b0, b1, t1, t0))

        band = TP.TrimBand("chamfer_wide", v0=0.75, v1=0.875, tile_u=True, material_role="chamfer")
        # At 512 px/m on a 2048px sheet -> 0.25 U per meter -> ~4.0m strip => ~1.0 U span
        res_m = TP.rectify_quad_strip_uvs(
            verts, quads, band, texel_density_px_per_m=512.0, tex_res=2048, unit_scale="meters"
        )
        self.assertEqual(res_m["strips"], 1)
        self.assertEqual(res_m["v_bleed"], 0.0)
        self.assertGreaterEqual(res_m["v_min"], band.v0)
        self.assertLessEqual(res_m["v_max"], band.v1)
        self.assertAlmostEqual(res_m["strip_length_m"], 4.0, delta=0.05)
        self.assertAlmostEqual(res_m["u_span"], 1.0, delta=0.02)

        # Verify studs scale (1 stud = 0.28 m): same numerical coords => 0.28x physical length
        res_s = TP.rectify_quad_strip_uvs(
            verts, quads, band, texel_density_px_per_m=512.0, tex_res=2048, unit_scale="studs"
        )
        self.assertAlmostEqual(res_s["strip_length_m"], res_m["strip_length_m"] * 0.28, delta=0.01)

        # Non-tiling band clamps U span exactly to 1.0 regardless of physical length
        band_clamp = TP.TrimBand("fixed_panel", v0=0.2, v1=0.4, tile_u=False)
        res_c = TP.rectify_quad_strip_uvs(
            verts, quads, band_clamp, texel_density_px_per_m=1024.0, tex_res=2048, unit_scale="meters"
        )
        self.assertAlmostEqual(res_c["u_span"], 1.0, places=4)
        self.assertEqual(res_c["v_bleed"], 0.0)

    def test_rectify_closed_ring_quad_strip_and_vertical_band(self):
        # Closed circular bezel of radius 1.0m, 16 quads -> circumference ~ 6.28m
        n_seg = 16
        verts = []
        for i in range(n_seg):
            ang = 2.0 * math.pi * i / n_seg
            verts.append([math.cos(ang), math.sin(ang), 0.0])
            verts.append([math.cos(ang), math.sin(ang), 0.15])
        quads = []
        for i in range(n_seg):
            inxt = (i + 1) % n_seg
            quads.append((2 * i, 2 * inxt, 2 * inxt + 1, 2 * i + 1))

        vband = TP.TrimBand("vert_rib", v0=0.10, v1=0.25, tile_u=True, orientation="vertical")
        res = TP.rectify_quad_strip_uvs(
            verts, quads, vband, texel_density_px_per_m=512.0, tex_res=2048, unit_scale="meters"
        )
        self.assertEqual(res["strips"], 1)
        self.assertEqual(res["v_bleed"], 0.0)
        expected_circ = n_seg * 2.0 * math.sin(math.pi / n_seg)
        self.assertAlmostEqual(res["strip_length_m"], expected_circ, delta=0.02)
        self.assertAlmostEqual(res["u_span"], expected_circ * (512.0 / 2048.0), delta=0.02)

    def test_industrial_8band_spec_json_and_mitered_frame_uvs(self):
        spec = TP.TrimSheetSpec.default_industrial_8band(tex_res=2048)
        val = spec.validate()
        self.assertTrue(val["ok"], val)
        self.assertEqual(val["band_count"], 8)
        self.assertAlmostEqual(val["coverage"], 1.0, places=4)

        # JSON roundtrip
        with tempfile.TemporaryDirectory() as td:
            jp = spec.to_json(os.path.join(td, "trim_spec.json"))
            loaded = TP.TrimSheetSpec.from_json(jp)
            self.assertEqual(loaded.name, spec.name)
            self.assertEqual(len(loaded.bands), 8)
            self.assertEqual(loaded.get_band("treadplate").name, "treadplate_deck")
            self.assertEqual(loaded.get_band("hazard").name, "hazard_stencil")

        # Pure-NumPy mitered rectangular frame (4 trapezoidal mitered quads, outer 2.0m x 2.0m, inner 1.6m x 1.6m)
        verts = [
            [-1.0, 0.0, 0.0], [1.0, 0.0, 0.0], [1.0, 0.0, 2.0], [-1.0, 0.0, 2.0],
            [-0.8, 0.0, 0.2], [0.8, 0.0, 0.2], [0.8, 0.0, 1.8], [-0.8, 0.0, 1.8],
        ]
        quads = [
            (0, 1, 5, 4),
            (1, 2, 6, 5),
            (2, 3, 7, 6),
            (3, 0, 4, 7),
        ]
        band = spec.get_band("weld_flange")
        rect = TP.rectify_frame_quads_uvs(
            verts, quads, band, texel_density_px_per_m=512.0, tex_res=2048, unit_scale="meters", miter_compensate=True
        )
        self.assertEqual(rect["strips"], 1)
        self.assertEqual(rect["v_bleed"], 0.0)
        self.assertGreaterEqual(rect["v_min"], band.v0)
        self.assertLessEqual(rect["v_max"], band.v1)
        self.assertTrue(rect["miter_compensated"])
        # Outer perimeter is 8.0m -> at 512/2048 = 0.25 U/m => u_span == 2.0
        self.assertAlmostEqual(rect["u_span"], 2.0, delta=0.02)

    def test_v3_synthesize_grounding_mask_from_geometry_pure_numpy(self):
        # Build a 2-part 3D assembly in meters:
        # Part A: Vertical armor slab (2.0m wide x 0.1m thick x 2.0m tall, Z in [0, 2.0])
        # Part B: Protruding bolted hardware boss seated flush on the slab front face (Y = -0.05 -> -0.20)
        def _box_verts_faces(cx, cy, cz, sx, sy, sz, v_off):
            hx, hy, hz = sx * 0.5, sy * 0.5, sz * 0.5
            vs = [
                [cx - hx, cy - hy, cz - hz],
                [cx + hx, cy - hy, cz - hz],
                [cx + hx, cy + hy, cz - hz],
                [cx - hx, cy + hy, cz - hz],
                [cx - hx, cy - hy, cz + hz],
                [cx + hx, cy - hy, cz + hz],
                [cx + hx, cy + hy, cz + hz],
                [cx - hx, cy + hy, cz + hz],
            ]
            fs = [
                (0, 3, 2, 1),  # bottom -Z
                (4, 5, 6, 7),  # top +Z
                (0, 1, 5, 4),  # front -Y
                (2, 3, 7, 6),  # back +Y
                (1, 2, 6, 5),  # right +X
                (3, 0, 4, 7),  # left -X
            ]
            return vs, [tuple(i + v_off for i in f) for f in fs]

        va, fa = _box_verts_faces(0.0, 0.0, 1.0, 2.0, 0.10, 2.0, 0)
        vb, fb = _box_verts_faces(0.0, -0.125, 1.0, 0.45, 0.15, 0.45, len(va))
        verts = np.array(va + vb, dtype=np.float64)
        faces = fa + fb

        # Lay out all 12 faces non-overlapping on a clean 4x3 grid in UV1 [0, 1]^2
        uv1_faces = []
        cols, rows = 4, 3
        pad = 0.02
        cw = (1.0 - (cols + 1) * pad) / cols
        ch = (1.0 - (rows + 1) * pad) / rows
        for idx in range(len(faces)):
            c, r = idx % cols, idx // cols
            u0 = pad + c * (cw + pad)
            v0 = pad + r * (ch + pad)
            uv1_faces.append(
                np.array(
                    [[u0, v0], [u0 + cw, v0], [u0 + cw, v0 + ch], [u0, v0 + ch]],
                    dtype=np.float64,
                )
            )

        res = TP.synthesize_grounding_mask_from_geometry(
            verts, faces, uv1_faces, res=256, unit_scale="meters", ao_radius_m=0.35
        )
        self.assertTrue(res["ok"], res)
        self.assertEqual(res["mask"].shape, (256, 256, 3))
        st = res["stats"]
        self.assertGreater(st["coverage"], 0.40)
        # R: Real 3D contact AO where protruding boss meets front armor panel
        self.assertLess(st["ao_min"], 0.85, st)
        self.assertGreater(st["ao_std"], 0.015, st)
        # G: Sharp 3D convex edges (>0.65) localized on actual 3D edges while flat panel centers stay neutral (~0.50)
        self.assertGreater(st["curvature_p95"], 0.65, st)
        self.assertGreater(st["curvature_edge_share"], 0.02, st)
        self.assertGreater(st["curvature_flat_share"], 0.45, st)
        # B: World-Z gravity grime stronger near kickplate (Z=0) than upper top (Z=2.0)
        self.assertGreater(st["grime_max"], 0.40, st)
        self.assertGreater(st["grime_std"], 0.02, st)
        # Specifically verify bottom face (idx 0, Z=0) has much higher grime than top face (idx 1, Z=2)
        g_map = res["grime"]
        # Bottom face is col 0, row 0 (v near 0 -> bottom rows of image); top face is col 1, row 0
        y_bot = int((1.0 - (pad + 0.5 * ch)) * 256)
        x_f0 = int((pad + 0.5 * cw) * 256)
        x_f1 = int((pad + 1 * (cw + pad) + 0.5 * cw) * 256)
        self.assertGreater(float(g_map[y_bot, x_f0]), float(g_map[y_bot, x_f1]) + 0.25)


_BLENDER_DRIVER = r"""
import json
import math
import os
import sys

import bmesh
import bpy
import numpy as np

ROOT = sys.argv[sys.argv.index("--") + 1]
sys.path.insert(0, os.path.join(ROOT, "kit", "blender"))

import trim_pipeline as TP


def clear_scene():
    bpy.ops.wm.read_factory_settings(use_empty=True)


clear_scene()
spec = TP.TrimSheetSpec.default_hard_surface(tex_res=2048)
band_rivet = spec.get_band("rivet_row")
band_chamfer = spec.get_band("chamfer_wide")

# 1. Build an open cylinder sleeve (16-quad closed ring strip) in meters (R=0.5m -> circ ~ 3.14m)
bm = bmesh.new()
bmesh.ops.create_cone(bm, cap_ends=False, cap_tris=False, segments=16, radius1=0.5, radius2=0.5, depth=0.2)
me = bpy.data.meshes.new("TrimRing")
bm.to_mesh(me)
bm.free()
ring_obj = bpy.data.objects.new("TrimRing", me)
bpy.context.scene.collection.objects.link(ring_obj)

snap_ring = TP.snap_quad_strip_to_trim(
    ring_obj,
    list(range(len(ring_obj.data.polygons))),
    band_rivet,
    texel_density_px_per_m=512.0,
    tex_res=2048,
    unit_scale="meters",
)

# Verify UVs actually written to active UV layer
uv_buf = np.empty(len(ring_obj.data.loops) * 2, dtype=np.float64)
ring_obj.data.uv_layers.active.data.foreach_get("uv", uv_buf)
uv_2d = uv_buf.reshape(-1, 2)
ring_v_min = float(uv_2d[:, 1].min())
ring_v_max = float(uv_2d[:, 1].max())
ring_u_max = float(uv_2d[:, 0].max())

# 2. Build a 6-quad curved trim strip in studs
bm2 = bmesh.new()
prev_pair = None
for i in range(7):
    x = i * 1.0  # 6 studs long -> 6 * 0.28 = 1.68 m
    y = 0.2 * math.sin(i * 0.5)
    v0 = bm2.verts.new((x, y, 0.0))
    v1 = bm2.verts.new((x, y, 0.35))
    if prev_pair is not None:
        bm2.faces.new((prev_pair[0], v0, v1, prev_pair[1]))
    prev_pair = (v0, v1)
me2 = bpy.data.meshes.new("TrimStrip")
bm2.to_mesh(me2)
bm2.free()
strip_obj = bpy.data.objects.new("TrimStrip", me2)
bpy.context.scene.collection.objects.link(strip_obj)

snap_strip = TP.snap_quad_strip_to_trim(
    strip_obj,
    None,
    band_chamfer,
    texel_density_px_per_m=512.0,
    tex_res=2048,
    unit_scale="studs",
)

# 3. Detail normal attachment: procedural on plain material
mat_plain = bpy.data.materials.new("Mat_PlainTrim")
mat_plain.use_nodes = True
det_plain = TP.attach_detail_normal_node(mat_plain, detail_strength=0.35, detail_scale=8.0)

# 4. Detail normal attachment: procedural preserving existing base Normal Map + Roughness link, + idempotency!
mat_base = bpy.data.materials.new("Mat_WithBaseMaps")
mat_base.use_nodes = True
nt = mat_base.node_tree
bsdf = next(n for n in nt.nodes if n.type == "BSDF_PRINCIPLED")
base_nm = nt.nodes.new("ShaderNodeNormalMap")
base_nm.name = "BaseNormalMap"
nt.links.new(base_nm.outputs["Normal"], bsdf.inputs["Normal"])
base_val = nt.nodes.new("ShaderNodeValue")
base_val.name = "BaseRoughVal"
base_val.outputs[0].default_value = 0.35
nt.links.new(base_val.outputs[0], bsdf.inputs["Roughness"])

det_preserved_1 = TP.attach_detail_normal_node(mat_base, detail_strength=0.4, detail_scale=12.0)
node_count_1 = len(mat_base.node_tree.nodes)
# Re-attach idempotently
det_preserved_2 = TP.attach_detail_normal_node(mat_base, detail_strength=0.25, detail_scale=16.0)
node_count_2 = len(mat_base.node_tree.nodes)

# 5. Detail normal attachment: image-based micro-normal map
img = bpy.data.images.new("MicroDetailNormal", width=64, height=64)
mat_img = bpy.data.materials.new("Mat_ImageDetail")
mat_img.use_nodes = True
nt_i = mat_img.node_tree
bsdf_i = next(n for n in nt_i.nodes if n.type == "BSDF_PRINCIPLED")
base_nm_i = nt_i.nodes.new("ShaderNodeNormalMap")
nt_i.links.new(base_nm_i.outputs["Normal"], bsdf_i.inputs["Normal"])
det_img = TP.attach_detail_normal_node(mat_img, detail_strength=0.30, detail_scale=10.0, detail_normal_image=img)

# 6. v2 Sliver-free mitered frame snapping: intentionally inject 4 corner sliver tris on a mitered frame!
bm_sliv = bmesh.new()
outer_pts = [(-1.0, 0.0, 0.0), (1.0, 0.0, 0.0), (1.0, 0.0, 2.0), (-1.0, 0.0, 2.0)]
inner_pts = [(-0.82, 0.0, 0.18), (0.82, 0.0, 0.18), (0.82, 0.0, 1.82), (-0.82, 0.0, 1.82)]
ov = [bm_sliv.verts.new(p) for p in outer_pts]
iv = [bm_sliv.verts.new(p) for p in inner_pts]
# Create 4 mitered quads + 4 needle corner sliver triangles (aspect > 40) matching the Wave A failure case!
sliv_v = [
    bm_sliv.verts.new((-0.998, 0.0, 0.002)),
    bm_sliv.verts.new((0.998, 0.0, 0.002)),
    bm_sliv.verts.new((0.998, 0.0, 1.998)),
    bm_sliv.verts.new((-0.998, 0.0, 1.998)),
]
for k in range(4):
    kn = (k + 1) % 4
    bm_sliv.faces.new((sliv_v[k], ov[kn], iv[kn], iv[k]))
    bm_sliv.faces.new((ov[k], sliv_v[k], iv[k]))  # corner sliver tri!
me_sliv = bpy.data.meshes.new("SliverFrame")
bm_sliv.to_mesh(me_sliv)
bm_sliv.free()
sliv_obj = bpy.data.objects.new("SliverFrame", me_sliv)
bpy.context.scene.collection.objects.link(sliv_obj)

ind_spec = TP.TrimSheetSpec.default_industrial_8band(tex_res=2048)
snap_frame_res = TP.snap_frame_to_trim_band(
    sliv_obj,
    None,
    ind_spec.get_band("weld_flange"),
    texel_density_px_per_m=512.0,
    tex_res=2048,
    unit_scale="meters",
    clean_corner_slivers=True,
)

# 7. v2 build_mitered_trim_frame + auto_assign_trim_bands on multi-part assembly
miter_frame_obj = TP.build_mitered_trim_frame(
    "OctaFrame",
    width_m=2.0,
    height_m=2.2,
    frame_width_m=0.20,
    depth_m=0.24,
    corner_chamfer_m=0.32,
    primary_bevel_mm=3.5,
    secondary_bevel_mm=1.2,
)
bm_vent = bmesh.new()
bmesh.ops.create_cube(bm_vent, size=0.4)
me_vent = bpy.data.meshes.new("CoolingVent_Panel")
bm_vent.to_mesh(me_vent)
bm_vent.free()
vent_obj = bpy.data.objects.new("CoolingVent_Panel", me_vent)
bpy.context.scene.collection.objects.link(vent_obj)

bm_deck = bmesh.new()
bmesh.ops.create_cube(bm_deck, size=0.5)
me_deck = bpy.data.meshes.new("Threshold_TreadDeck")
bm_deck.to_mesh(me_deck)
bm_deck.free()
deck_obj = bpy.data.objects.new("Threshold_TreadDeck", me_deck)
bpy.context.scene.collection.objects.link(deck_obj)

auto_assign_res = TP.auto_assign_trim_bands(
    [miter_frame_obj, vent_obj, deck_obj],
    ind_spec,
    unit_scale="meters",
    texel_density_px_per_m=512.0,
)
import topo_audit as TA
miter_topo = TA.audit_object(miter_frame_obj, profile="hardsurface", unit_scale="meters")

# 8. v3 Dual-UV Grounding Layout (UV1), 3D Grounding Mask Bake (Cycles + Analytical), and Dual-UV Material Wiring!
import tempfile
import trim_atlas_baker as TAB

# Build a multi-part assembly: armored door panel + protruding lock bar seated flush on front face + miter_frame_obj
bm_door = bmesh.new()
bmesh.ops.create_cube(bm_door, size=1.0)
for v in bm_door.verts:
    v.co.x *= 1.50
    v.co.y *= 0.10
    v.co.z = (v.co.z + 0.5) * 1.90
me_door = bpy.data.meshes.new("ArmorDoor_Leaf")
bm_door.to_mesh(me_door)
bm_door.free()
door_obj = bpy.data.objects.new("ArmorDoor_Leaf", me_door)
bpy.context.scene.collection.objects.link(door_obj)

bm_bar = bmesh.new()
bmesh.ops.create_cube(bm_bar, size=1.0)
for v in bm_bar.verts:
    v.co.x *= 0.90
    v.co.y = (v.co.y - 0.5) * 0.14 - 0.045
    v.co.z = (v.co.z + 0.5) * 0.18 + 0.85
me_bar = bpy.data.meshes.new("LockBar_Rail")
bm_bar.to_mesh(me_bar)
bm_bar.free()
bar_obj = bpy.data.objects.new("LockBar_Rail", me_bar)
bpy.context.scene.collection.objects.link(bar_obj)

dual_objs = [miter_frame_obj, door_obj, bar_obj]
TP.auto_assign_trim_bands(dual_objs, ind_spec, unit_scale="meters", texel_density_px_per_m=512.0)

# Snapshot UV0 (UVMap) before building UV1 so we can prove 0.0 bit-exact preservation!
uv0_before = {}
for o in dual_objs:
    buf = np.empty(len(o.data.loops) * 2, dtype=np.float64)
    o.data.uv_layers["UVMap"].data.foreach_get("uv", buf)
    uv0_before[o.name] = buf.copy()

uv1_res = TP.build_uv1_grounding_layout(dual_objs, uv_name="UV_Ground", island_margin=0.025)

max_uv0_diff = 0.0
active_uv_names = {}
uv1_present_all = True
for o in dual_objs:
    buf = np.empty(len(o.data.loops) * 2, dtype=np.float64)
    o.data.uv_layers["UVMap"].data.foreach_get("uv", buf)
    max_uv0_diff = max(max_uv0_diff, float(np.max(np.abs(buf - uv0_before[o.name]))))
    active_uv_names[o.name] = o.data.uv_layers.active.name if o.data.uv_layers.active else ""
    if "UV_Ground" not in o.data.uv_layers:
        uv1_present_all = False

with tempfile.TemporaryDirectory() as td_dual:
    mask_cycles_path = os.path.join(td_dual, "grounding_cycles.png")
    mask_ana_path = os.path.join(td_dual, "grounding_analytical.png")

    bake_cycles = TP.bake_trim_grounding_mask(
        dual_objs, mask_cycles_path, res=256, samples=8, uv_name="UV_Ground", unit_scale="meters"
    )
    bake_ana = TP.bake_trim_grounding_mask(
        dual_objs, mask_ana_path, res=256, samples=8, uv_name="UV_Ground", unit_scale="meters", fast_analytical=True
    )

    # Bake 512px trim atlas & build Dual-UV material (both baked mask mode & live fallback mode)
    atlas_dir = os.path.join(td_dual, "trim_atlas")
    atlas_512 = TAB.build_industrial_trim_atlas(res=512, out_dir=atlas_dir, wear=0.45, grime=0.35, seed=42)

    dual_mat = TP.setup_dual_uv_trim_material(
        dual_objs,
        atlas_512["files"],
        grounding_mask_path=mask_cycles_path,
        uv_trim="UVMap",
        uv_ground="UV_Ground",
        ao_strength=0.68,
        edge_wear_strength=0.35,
        grime_strength=0.32,
        name="DualUV_AirlockMat",
    )
    live_mat = TP.setup_dual_uv_trim_material(
        None,
        atlas_512,
        grounding_mask_path=None,
        uv_trim="UVMap",
        uv_ground="UV_Ground",
        name="DualUV_LiveFallbackMat",
    )

    nt_d = dual_mat.node_tree
    bsdf_d = next(n for n in nt_d.nodes if n.type == "BSDF_PRINCIPLED")
    uv_trim_node = nt_d.nodes.get("DualUV_TrimUV")
    uv_ground_node = nt_d.nodes.get("DualUV_GroundUV")
    ground_tex_node = nt_d.nodes.get("DualUV_GroundMaskTex")
    nmap_node = nt_d.nodes.get("DualUV_TrimNormalMap")

    nt_l = live_mat.node_tree
    dual_mat_check = {
        "name": dual_mat.name,
        "assigned_all": all(len(o.data.materials) > 0 and o.data.materials[0] == dual_mat for o in dual_objs),
        "uv_trim_map": uv_trim_node.uv_map if uv_trim_node else "",
        "uv_ground_map": uv_ground_node.uv_map if uv_ground_node else "",
        "ground_tex_linked_to_uv1": bool(
            ground_tex_node
            and ground_tex_node.inputs["Vector"].is_linked
            and ground_tex_node.inputs["Vector"].links[0].from_node == uv_ground_node
        ),
        "nmap_uv_map": nmap_node.uv_map if nmap_node else "",
        "base_color_linked": bool(bsdf_d.inputs["Base Color"].is_linked),
        "roughness_linked": bool(bsdf_d.inputs["Roughness"].is_linked),
        "metallic_linked": bool(bsdf_d.inputs["Metallic"].is_linked),
        "normal_linked": bool(bsdf_d.inputs["Normal"].is_linked),
        "spec_ao_linked": bool("Specular IOR Level" in bsdf_d.inputs and bsdf_d.inputs["Specular IOR Level"].is_linked),
        "has_curv_threshold": nt_d.nodes.get("DualUV_CurvThreshold") is not None,
        "has_grime_albedo": nt_d.nodes.get("DualUV_GrimeAlbedo") is not None,
        "live_has_ao": nt_l.nodes.get("DualUV_LiveAO") is not None,
        "live_has_bevel": nt_l.nodes.get("DualUV_LiveBevel") is not None,
        "live_has_grime": nt_l.nodes.get("DualUV_LiveGrime") is not None,
    }
    cycles_png_exists = os.path.isfile(mask_cycles_path)
    ana_png_exists = os.path.isfile(mask_ana_path)

payload = {
    "snap_ring": snap_ring,
    "ring_uv_check": {"v_min": round(ring_v_min, 6), "v_max": round(ring_v_max, 6), "u_max": round(ring_u_max, 5)},
    "band_rivet": band_rivet.to_dict(),
    "snap_strip": snap_strip,
    "det_plain": det_plain,
    "det_preserved_1": det_preserved_1,
    "det_preserved_2": det_preserved_2,
    "idempotent_node_counts": [node_count_1, node_count_2],
    "det_img": det_img,
    "snap_frame_res": snap_frame_res,
    "auto_assign_res": auto_assign_res,
    "miter_topo": {
        "pass": miter_topo["pass"],
        "quad_rate": miter_topo["arity"]["quad_rate"],
        "ngons": miter_topo["arity"]["ngons"],
        "sliver_rate": miter_topo["slivers"]["share"],
        "sharp_seam_sync": miter_topo["sharp_seam"]["sync_rate"],
    },
    "v3_dual_uv": {
        "uv1_res": uv1_res,
        "max_uv0_diff": max_uv0_diff,
        "active_uv_names": active_uv_names,
        "uv1_present_all": uv1_present_all,
        "bake_cycles": bake_cycles,
        "bake_ana": bake_ana,
        "cycles_png_exists": cycles_png_exists,
        "ana_png_exists": ana_png_exists,
        "dual_mat_check": dual_mat_check,
    },
}
print("TRIM_PIPELINE_RESULT " + json.dumps(payload))
"""


@unittest.skipUnless(BLENDER and os.path.isfile(BLENDER), "Blender not found")
class TestTrimPipelineBlender(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        with tempfile.NamedTemporaryFile("w", suffix=".py", delete=False, encoding="utf-8") as fh:
            fh.write(_BLENDER_DRIVER)
            cls.driver_path = fh.name
        try:
            proc = subprocess.run(
                [
                    BLENDER,
                    "-b",
                    "--factory-startup",
                    "--python-exit-code",
                    "2",
                    "-P",
                    cls.driver_path,
                    "--",
                    ROOT,
                ],
                cwd=ROOT,
                capture_output=True,
                text=True,
                encoding="utf-8",
                errors="replace",
                timeout=180,
            )
        finally:
            if os.path.isfile(cls.driver_path):
                os.remove(cls.driver_path)
        line = next((ln for ln in proc.stdout.splitlines() if ln.startswith("TRIM_PIPELINE_RESULT ")), None)
        if line is None:
            raise AssertionError(
                f"Blender failed (code {proc.returncode}):\n{proc.stdout[-1500:]}\n{proc.stderr[-1500:]}"
            )
        cls.data = json.loads(line[len("TRIM_PIPELINE_RESULT "):])

    def test_quad_strip_and_ring_snap_zero_bleed(self):
        sr = self.data["snap_ring"]
        band = self.data["band_rivet"]
        uv = self.data["ring_uv_check"]
        self.assertTrue(sr["ok"], sr)
        self.assertEqual(sr["faces_snapped"], 16)
        self.assertEqual(sr["v_bleed"], 0.0)
        self.assertGreaterEqual(uv["v_min"], band["v0"])
        self.assertLessEqual(uv["v_max"], band["v1"])
        # Circumference of R=0.5m 16-gon is ~3.12m -> at 512/2048 = 0.25 U/m -> ~0.78 U
        self.assertAlmostEqual(uv["u_max"], 0.78, delta=0.03)

        ss = self.data["snap_strip"]
        self.assertTrue(ss["ok"], ss)
        self.assertEqual(ss["faces_snapped"], 6)
        self.assertEqual(ss["v_bleed"], 0.0)
        self.assertGreater(ss["strip_length_m"], 1.6)

    def test_detail_normal_node_wiring_preservation_and_idempotency(self):
        dp = self.data["det_plain"]
        self.assertEqual(dp["mode"], "procedural")
        self.assertTrue(dp["normal_linked"])
        self.assertTrue(dp["roughness_linked"])
        self.assertFalse(dp["preserved_base_normal"])

        p1 = self.data["det_preserved_1"]
        p2 = self.data["det_preserved_2"]
        self.assertTrue(p1["preserved_base_normal"])
        self.assertTrue(p1["preserved_base_roughness"])
        self.assertTrue(p2["preserved_base_normal"])
        self.assertTrue(p2["preserved_base_roughness"])
        self.assertEqual(self.data["idempotent_node_counts"][0], self.data["idempotent_node_counts"][1])

        di = self.data["det_img"]
        self.assertEqual(di["mode"], "image")
        self.assertTrue(di["normal_linked"])
        self.assertTrue(di["preserved_base_normal"])

    def test_v2_sliver_free_frame_snap_and_auto_assign_bands(self):
        sf = self.data["snap_frame_res"]
        self.assertTrue(sf["ok"], sf)
        self.assertGreaterEqual(sf["initial_slivers"], 4)
        self.assertEqual(sf["remaining_slivers"], 0)
        self.assertEqual(sf["sliver_rate"], 0.0)
        self.assertEqual(sf["quad_rate"], 1.0)
        self.assertEqual(sf["ngon_count"], 0)
        self.assertEqual(sf["v_bleed"], 0.0)

        mt = self.data["miter_topo"]
        self.assertTrue(mt["pass"], mt)
        self.assertEqual(mt["quad_rate"], 1.0)
        self.assertEqual(mt["ngons"], 0)
        self.assertEqual(mt["sliver_rate"], 0.0)
        self.assertEqual(mt["sharp_seam_sync"], 1.0)

        aa = self.data["auto_assign_res"]
        self.assertTrue(aa["ok"], aa)
        self.assertEqual(aa["objects_processed"], 3)
        self.assertEqual(aa["max_v_bleed"], 0.0)
        self.assertIn("louver_vent", aa["band_assignments"])
        self.assertIn("treadplate_deck", aa["band_assignments"])
        self.assertGreaterEqual(len(aa["band_assignments"]), 4)

    def test_v3_dual_uv_grounding_layout_bake_and_shader_wiring(self):
        v3 = self.data["v3_dual_uv"]
        uv1 = v3["uv1_res"]
        self.assertTrue(uv1["ok"], uv1)
        self.assertEqual(uv1["uv_name"], "UV_Ground")
        self.assertEqual(uv1["objects_processed"], 3)
        self.assertGreaterEqual(uv1["island_count"], 12)
        self.assertTrue(v3["uv1_present_all"])
        # UV0 (UVMap) must be 100% bit-exact untouched and remain active on every object!
        self.assertEqual(v3["max_uv0_diff"], 0.0, "build_uv1_grounding_layout modified UV0 coordinates!")
        for oname, act_uv in v3["active_uv_names"].items():
            self.assertEqual(act_uv, "UVMap", f"{oname} active UV changed to {act_uv}")
        # UV1 bounds must stay strictly inside [0, 1]^2
        u0, v0, u1, v1 = uv1["uv_bounds"]
        self.assertGreaterEqual(u0, 0.0)
        self.assertGreaterEqual(v0, 0.0)
        self.assertLessEqual(u1, 1.0)
        self.assertLessEqual(v1, 1.0)

        # Cycles CPU 3D grounding bake produces real non-trivial AO/Curvature/Grime channels
        bc = v3["bake_cycles"]
        self.assertTrue(bc["ok"], bc)
        self.assertTrue(v3["cycles_png_exists"])
        self.assertEqual(bc["mode"], "cycles", bc)
        st_c = bc["stats"]
        self.assertLess(st_c["ao_min"], 0.85, st_c)
        self.assertGreater(st_c["ao_std"], 0.015, st_c)
        self.assertGreater(st_c["curvature_max"], 0.65, st_c)
        self.assertGreater(st_c["grime_max"], 0.30, st_c)
        self.assertGreater(st_c["grime_std"], 0.02, st_c)

        # Analytical fallback bake also produces real non-trivial channels
        ba = v3["bake_ana"]
        self.assertTrue(ba["ok"], ba)
        self.assertTrue(v3["ana_png_exists"])
        self.assertEqual(ba["mode"], "analytical")
        self.assertTrue(ba["stats"]["non_trivial_channels"], ba["stats"])

        # Dual-UV Cycles material wires both UVMap (UV0) and UV_Ground (UV1) cleanly + live fallback works
        dm = v3["dual_mat_check"]
        self.assertTrue(dm["assigned_all"])
        self.assertEqual(dm["uv_trim_map"], "UVMap")
        self.assertEqual(dm["uv_ground_map"], "UV_Ground")
        self.assertTrue(dm["ground_tex_linked_to_uv1"])
        self.assertEqual(dm["nmap_uv_map"], "UVMap")
        self.assertTrue(dm["base_color_linked"])
        self.assertTrue(dm["roughness_linked"])
        self.assertTrue(dm["metallic_linked"])
        self.assertTrue(dm["normal_linked"])
        self.assertTrue(dm["spec_ao_linked"])
        self.assertTrue(dm["has_curv_threshold"])
        self.assertTrue(dm["has_grime_albedo"])
        self.assertTrue(dm["live_has_ao"])
        self.assertTrue(dm["live_has_bevel"])
        self.assertTrue(dm["live_has_grime"])


if __name__ == "__main__":
    unittest.main()
