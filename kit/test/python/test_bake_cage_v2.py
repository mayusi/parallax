"""Pure-Python + Blender 5.2 unit & integration tests for bake_cage.py v2 (Track A3 / Phase 5.4).

Verifies:
  1. Pure-numpy planar face classification, UV planar-interior mask, normal compositing,
     OpenGL (+Y) <-> DirectX (-Y) swizzle, skew circularity metric, and 7-channel validation.
  2. Skew-free hybrid normal baking in Blender 5.2: > 75% reduction in bolt centroid shift
     and cleaner circularity vs naive averaged-normal cage on a beveled plate.
  3. Full 7-channel synced PBR suite (normal, bent_normal, ao, curvature, height, thickness,
     material_id) + exact +Y/-Y normal swizzle.
  4. Micro-array detail transfer: 28 high-poly SMD chips/bolts/louvers (2,000+ tris) baked
     onto a clean 12-triangle proxy slab with crisp skew-free maps.
"""

import json
import math
import os
import subprocess
import sys
import unittest

import numpy as np

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.abspath(os.path.join(HERE, "..", "..", ".."))
sys.path.insert(0, os.path.join(ROOT, "kit", "blender"))
sys.path.insert(0, os.path.join(ROOT, "kit", "core"))
sys.path.insert(0, os.path.join(ROOT, "kit", "tools"))

import bake_cage as BC  # noqa: E402
import cad_check  # noqa: E402
import export_profiles as EP  # noqa: E402

BLENDER = cad_check.blender() or r"C:\Program Files\Blender Foundation\Blender 5.2\blender.exe"
OUT_DIR = os.path.join(ROOT, "build", "_verify_bake_v2")


def _make_beveled_box_data(sx=1.6, sy=1.0, sz=0.4, b=0.05):
    """Build pure-numpy vertices & polygons of an octagonal-beveled box (6 flat panels + bevel strips)."""
    hx, hy, hz = sx * 0.5, sy * 0.5, sz * 0.5
    # 6 inset planar panel quads + 12 bevel quads + 8 corner tris
    verts = []
    polys = []

    def add_quad(pts):
        base = len(verts)
        verts.extend(pts)
        polys.append((base, base + 1, base + 2, base + 3))

    # Top (+Z) and Bottom (-Z) large flat panels
    add_quad([(-hx + b, -hy + b, hz), (hx - b, -hy + b, hz), (hx - b, hy - b, hz), (-hx + b, hy - b, hz)])
    add_quad([(-hx + b, hy - b, -hz), (hx - b, hy - b, -hz), (hx - b, -hy + b, -hz), (-hx + b, -hy + b, -hz)])
    # Front/Back (+/-Y)
    add_quad([(-hx + b, -hy, -hz + b), (hx - b, -hy, -hz + b), (hx - b, -hy, hz - b), (-hx + b, -hy, hz - b)])
    add_quad([(hx - b, hy, -hz + b), (-hx + b, hy, -hz + b), (-hx + b, hy, hz - b), (hx - b, hy, hz - b)])
    # Left/Right (-/+X)
    add_quad([(-hx, hy - b, -hz + b), (-hx, -hy + b, -hz + b), (-hx, -hy + b, hz - b), (-hx, hy - b, hz - b)])
    add_quad([(hx, -hy + b, -hz + b), (hx, hy - b, -hz + b), (hx, hy - b, hz - b), (hx, -hy + b, hz - b)])

    # Add 4 thin top bevel strips connecting top panel (z=hz) to sides (z=hz-b)
    add_quad([(-hx + b, -hy + b, hz), (hx - b, -hy + b, hz), (hx - b, -hy, hz - b), (-hx + b, -hy, hz - b)])
    add_quad([(hx - b, hy - b, hz), (-hx + b, hy - b, hz), (-hx + b, hy, hz - b), (hx - b, hy, hz - b)])
    add_quad([(-hx + b, hy - b, hz), (-hx + b, -hy + b, hz), (-hx, -hy + b, hz - b), (-hx, hy - b, hz - b)])
    add_quad([(hx - b, -hy + b, hz), (hx - b, hy - b, hz), (hx, hy - b, hz - b), (hx, -hy + b, hz - b)])

    # Weld identical vertices so adjacency works cleanly
    raw = np.asarray(verts, dtype=np.float64)
    q = np.round(raw, 6)
    uniq, inv = np.unique(q, axis=0, return_inverse=True)
    welded_polys = [tuple(int(inv[vi]) for vi in p) for p in polys]
    return uniq, welded_polys


class TestBakeCageV2Pure(unittest.TestCase):
    def test_classify_planar_faces_separates_panels_from_bevels(self):
        verts, polys = _make_beveled_box_data(sx=1.6, sy=1.0, sz=0.4, b=0.03)
        info = BC.classify_planar_faces(verts, polys, flat_angle_deg=5.0)
        mask = info["planar_face_mask"]
        self.assertEqual(len(mask), len(polys))
        # First 6 faces are the large flat panels -> True; last 4 are thin bevel strips -> False
        self.assertTrue(bool(mask[:6].all()), f"Expected all 6 main panels planar: {mask}")
        self.assertFalse(bool(mask[6:].any()), f"Expected thin bevel strips non-planar: {mask}")
        self.assertGreater(len(info["non_coplanar_edges"]), 8)

    def test_rasterize_planar_interior_mask_ramps_smoothly(self):
        uv_tris = np.array(
            [
                [[0.1, 0.1], [0.9, 0.1], [0.9, 0.9]],
                [[0.1, 0.1], [0.9, 0.9], [0.1, 0.9]],
            ],
            dtype=np.float64,
        )
        tri_is_planar = np.array([True, True], dtype=bool)
        # Outer 4 edges are non-coplanar boundaries; shared diagonal is internal coplanar (False)
        tri_edge_bd = np.array(
            [
                [True, True, False],
                [False, True, True],
            ],
            dtype=bool,
        )
        mask = BC.rasterize_planar_interior_mask(uv_tris, tri_is_planar, tri_edge_bd, tex_size=128, margin_px=8.0)
        self.assertEqual(mask.shape, (128, 128))
        # Center of planar quad is well inside margin -> 1.0
        self.assertAlmostEqual(float(mask[64, 64]), 1.0, places=4)
        # Outside quad -> 0.0
        self.assertAlmostEqual(float(mask[2, 2]), 0.0, places=4)
        # Right on boundary edge (u=0.1 -> px ~ 12) -> 0.0
        self.assertAlmostEqual(float(mask[64, 12]), 0.0, places=4)
        # Halfway through 8 px ramp (px 16) -> strictly between 0.15 and 0.85
        ramp_val = float(mask[64, 16])
        self.assertGreater(ramp_val, 0.15)
        self.assertLess(ramp_val, 0.85)

    def test_composite_skew_free_normal_blends_and_falls_back_on_miss(self):
        h, w = 32, 32
        avg = np.zeros((h, w, 4), dtype=np.float32)
        avg[..., 0] = 0.70  # tilted +X
        avg[..., 1] = 0.50
        avg[..., 2] = 0.90
        avg[..., 3] = 1.0

        flt = np.zeros((h, w, 4), dtype=np.float32)
        flt[..., 0] = 0.50  # straight +Z
        flt[..., 1] = 0.50
        flt[..., 2] = 1.00
        flt[..., 3] = 1.0
        # Simulate a flat ray miss at (5, 5)
        flt[5, 5, 3] = 0.0

        mask = np.zeros((h, w), dtype=np.float32)
        mask[4:28, 4:28] = 1.0

        comp = BC.composite_skew_free_normal(avg, flt, mask, normal_y="+Y")
        # Exterior uses avg (tilted X > 0.65)
        self.assertGreater(float(comp[1, 1, 0]), 0.65)
        # Interior uses flat (straight X == 0.5)
        self.assertAlmostEqual(float(comp[16, 16, 0]), 0.5, places=4)
        self.assertAlmostEqual(float(comp[16, 16, 2]), 1.0, places=4)
        # Ray miss at (5, 5) safely falls back to avg!
        self.assertGreater(float(comp[5, 5, 0]), 0.65)

        # DirectX -Y swizzle flips green channel
        avg_y = avg.copy()
        avg_y[..., 1] = 0.80
        flt_y = flt.copy()
        flt_y[..., 1] = 0.25
        c_gl = BC.composite_skew_free_normal(avg_y, flt_y, mask, normal_y="+Y")
        c_dx = BC.composite_skew_free_normal(avg_y, flt_y, mask, normal_y="-Y")
        np.testing.assert_allclose(c_dx[..., 1], 1.0 - c_gl[..., 1], atol=1e-5)

    def test_swizzle_normal_map_parity_with_export_profiles(self):
        rng = np.random.default_rng(7)
        arr_f = rng.uniform(0.0, 1.0, size=(16, 16, 4)).astype(np.float32)
        dx_bc = BC.swizzle_normal_map(arr_f, from_y="+Y", to_y="-Y")
        dx_ep = EP.swizzle_normal_y(arr_f, from_y="+Y", to_y="-Y")
        np.testing.assert_allclose(dx_bc, dx_ep, atol=1e-6)
        back = BC.swizzle_normal_map(dx_bc, from_y="-Y", to_y="+Y")
        np.testing.assert_allclose(back, arr_f, atol=1e-6)

        arr_u8 = rng.integers(0, 256, size=(16, 16, 3), dtype=np.uint8)
        dx_u8 = BC.swizzle_normal_map(arr_u8, from_y="+Y", to_y="-Y")
        np.testing.assert_array_equal(dx_u8[..., 1], 255 - arr_u8[..., 1])

    def test_measure_normal_detail_skew_circle_vs_oval(self):
        h, w = 128, 128
        yy, xx = np.mgrid[0:h, 0:w].astype(np.float64) + 0.5
        # Circular bolt centered at (64, 64), radius 10
        circ = np.zeros((h, w, 4), dtype=np.float64)
        circ[..., 0] = 0.5
        circ[..., 1] = 0.5
        circ[..., 2] = 1.0
        circ[..., 3] = 1.0
        r_c = np.hypot(xx - 64.0, yy - 64.0)
        m_c = (r_c >= 6.0) & (r_c <= 11.0)
        circ[m_c, 0] = 0.5 + 0.35 * (xx[m_c] - 64.0) / np.maximum(r_c[m_c], 1e-6)
        circ[m_c, 1] = 0.5 + 0.35 * (yy[m_c] - 64.0) / np.maximum(r_c[m_c], 1e-6)

        # Skewed oval shifted by +7 px in X and stretched 2x along X
        oval = np.zeros((h, w, 4), dtype=np.float64)
        oval[..., 0] = 0.5
        oval[..., 1] = 0.5
        oval[..., 2] = 1.0
        oval[..., 3] = 1.0
        r_o = np.hypot((xx - 71.0) / 2.0, yy - 64.0)
        m_o = (r_o >= 4.0) & (r_o <= 8.0)
        oval[m_o, 0] = 0.85
        oval[m_o, 1] = 0.55

        res_c = BC.measure_normal_detail_skew(circ, [(64.0, 64.0)], roi_radius_px=28)
        res_o = BC.measure_normal_detail_skew(oval, [(64.0, 64.0)], roi_radius_px=28)
        self.assertLess(res_c["mean_centroid_shift_px"], 0.5)
        self.assertLess(res_c["mean_eccentricity"], 0.15)
        self.assertGreater(res_o["mean_centroid_shift_px"], 5.0)
        self.assertGreater(res_o["mean_eccentricity"], 0.70)

    def test_validate_baked_channel_all_seven_types(self):
        h, w = 32, 32
        grad = np.linspace(0.2, 0.8, w)[None, :] * np.ones((h, 1))
        for ch in BC.ALL_PBR_CHANNELS:
            img = np.zeros((h, w, 4), dtype=np.float32)
            img[..., 3] = 1.0
            if ch in ("normal", "bent_normal"):
                img[..., 0] = 0.4 + 0.2 * grad
                img[..., 1] = 0.5
                img[..., 2] = 0.92
            elif ch == "material_id":
                img[:, :16, :3] = (0.9, 0.2, 0.2)
                img[:, 16:, :3] = (0.2, 0.6, 0.9)
            else:
                img[..., 0] = grad
                img[..., 1] = grad
                img[..., 2] = grad
            v = BC.validate_baked_channel(ch, img)
            self.assertTrue(v["ok"], f"{ch} failed: {v}")
            # NaN must fail
            bad = img.copy()
            bad[0, 0, 0] = np.nan
            self.assertFalse(BC.validate_baked_channel(ch, bad)["ok"])


_BLENDER_DRIVER = r"""
import json
import math
import os
import sys

import bmesh
import bpy
import numpy as np
from mathutils import Vector

ROOT = sys.argv[sys.argv.index("--") + 1]
OUT_DIR = sys.argv[sys.argv.index("--") + 2]
sys.path.insert(0, os.path.join(ROOT, "kit", "blender"))

import bake_cage as BC
import retopo_hardsurface as RHS


def clear_scene():
    bpy.ops.wm.read_factory_settings(use_empty=True)
    world = bpy.data.worlds.new("World")
    world.use_nodes = True
    bg = world.node_tree.nodes.get("Background")
    if bg:
        bg.inputs[0].default_value = (1.0, 1.0, 1.0, 1.0)
        bg.inputs[1].default_value = 1.0
    bpy.context.scene.world = world


def build_skew_test_panel():
    # Low-poly hard-surface armor housing (12-tri game box baking beveled high-poly plate + proud bolts).
    # Chunky 1.2 x 0.9 x 0.72 proportions give ~44 deg corner normal tilt on an averaged cage, skewing near-edge bolts!
    bm_lo = bmesh.new()
    bmesh.ops.create_cube(bm_lo, size=1.0)
    bmesh.ops.scale(bm_lo, vec=(1.2, 0.9, 0.72), verts=bm_lo.verts[:])
    for f in bm_lo.faces:
        f.smooth = False
    me_lo = bpy.data.meshes.new("Plate_Low")
    bm_lo.to_mesh(me_lo)
    bm_lo.free()
    low_obj = bpy.data.objects.new("Plate_Low", me_lo)
    bpy.context.scene.collection.objects.link(low_obj)
    BC.unwrap_and_pack(low_obj, tex=512, angle_deg=30.0, mirror_stack=False)

    # High-poly beveled armor housing with 3 materials: steel plate, 8 proud circular bolts near corners, center trim
    m_plate = bpy.data.materials.new("Mat_SteelPlate")
    m_bolt = bpy.data.materials.new("Mat_BronzeBolt")
    m_trim = bpy.data.materials.new("Mat_DarkTrim")

    bm_hi = bmesh.new()
    bmesh.ops.create_cube(bm_hi, size=1.0)
    bmesh.ops.scale(bm_hi, vec=(1.2, 0.9, 0.72), verts=bm_hi.verts[:])
    bmesh.ops.bevel(bm_hi, geom=bm_hi.edges[:], offset=0.045, segments=3, affect="EDGES", clamp_overlap=True)
    for f in bm_hi.faces:
        f.material_index = 0

    bolt_xy = [
        (-0.43, -0.29), (0.0, -0.29), (0.43, -0.29),
        (-0.43,  0.00),               (0.43,  0.00),
        (-0.43,  0.29), (0.0,  0.29), (0.43,  0.29),
    ]
    z_top = 0.36
    for bx, by in bolt_xy:
        # Proud circular beveled bolts standing 0.085 units above plate -> exposes averaged-cage skew strongly!
        ret_b = bmesh.ops.create_cone(
            bm_hi, cap_ends=True, cap_tris=False, segments=32, radius1=0.062, radius2=0.046, depth=0.085
        )
        bmesh.ops.translate(bm_hi, verts=ret_b["verts"], vec=(bx, by, z_top + 0.0425))
        b_set = set(ret_b["verts"])
        for f in bm_hi.faces:
            if all(v in b_set for v in f.verts):
                f.material_index = 1
                f.smooth = True

    # Center raised trim bar (slot 2)
    ret_t = bmesh.ops.create_cube(bm_hi, size=1.0)
    bmesh.ops.scale(bm_hi, vec=(0.42, 0.16, 0.05), verts=ret_t["verts"])
    bmesh.ops.translate(bm_hi, verts=ret_t["verts"], vec=(0.0, 0.0, z_top + 0.025))
    t_set = set(ret_t["verts"])
    for f in bm_hi.faces:
        if all(v in t_set for v in f.verts):
            f.material_index = 2

    bm_hi.normal_update()
    me_hi = bpy.data.meshes.new("Plate_High")
    bm_hi.to_mesh(me_hi)
    bm_hi.free()
    for m in (m_plate, m_bolt, m_trim):
        me_hi.materials.append(m)
    high_obj = bpy.data.objects.new("Plate_High", me_hi)
    bpy.context.scene.collection.objects.link(high_obj)
    return high_obj, low_obj, bolt_xy


def map_top_xy_to_uv_px(low_obj, bolt_xy, tex):
    # Map exact 3D (x, y) points on the top +Z planar face to UV pixel coordinates.
    me = low_obj.data
    uv_layer = me.uv_layers.active
    top_poly = max(
        (p for p in me.polygons if p.normal.z > 0.99),
        key=lambda p: p.area,
    )
    # Fit exact 2D affine mapping from (x, y, 1) -> (u, v) on top face corners
    pts_xy = np.array([[me.vertices[vi].co.x, me.vertices[vi].co.y, 1.0] for vi in top_poly.vertices], dtype=np.float64)
    pts_uv = np.array([[uv_layer.data[li].uv.x, uv_layer.data[li].uv.y] for li in top_poly.loop_indices], dtype=np.float64)
    coeff, *_ = np.linalg.lstsq(pts_xy, pts_uv, rcond=None)
    centers_px = []
    for bx, by in bolt_xy:
        uv = np.array([bx, by, 1.0], dtype=np.float64) @ coeff
        centers_px.append((float(uv[0] * tex), float(uv[1] * tex)))
    return centers_px


def build_micro_array_cluster():
    # Build 28 high-poly micro-parts: 16 SMD chips + 8 micro-bolts + 4 louvers (> 2,500 tris).
    m_chip = bpy.data.materials.new("Micro_SMD_IC")
    m_bolt = bpy.data.materials.new("Micro_HexBolt")
    m_louver = bpy.data.materials.new("Micro_Louver")
    objs = []

    # 16 beveled SMD chips (4x4 grid on left/center)
    idx = 0
    for gx in range(4):
        for gy in range(4):
            bm = bmesh.new()
            bmesh.ops.create_cube(bm, size=1.0)
            bmesh.ops.scale(bm, vec=(0.14, 0.09, 0.045), verts=bm.verts[:])
            bmesh.ops.bevel(bm, geom=bm.edges[:], offset=0.008, segments=2, affect="EDGES", clamp_overlap=True)
            # 2 solder pads on ends
            for sx in (-0.078, 0.078):
                r = bmesh.ops.create_cube(bm, size=1.0)
                bmesh.ops.scale(bm, vec=(0.024, 0.075, 0.028), verts=r["verts"])
                bmesh.ops.translate(bm, verts=r["verts"], vec=(sx, 0.0, -0.008))
            me = bpy.data.meshes.new(f"SMD_{idx}")
            bm.to_mesh(me)
            bm.free()
            me.materials.append(m_chip)
            o = bpy.data.objects.new(f"SMD_{idx}", me)
            o.location = (-0.52 + gx * 0.24, -0.36 + gy * 0.24, 0.0225)
            bpy.context.scene.collection.objects.link(o)
            objs.append(o)
            idx += 1

    # 8 circular flanged micro-bolts along perimeter
    for bi, (bx, by) in enumerate([
        (-0.68, -0.45), (-0.20, -0.45), (0.28, -0.45), (0.68, -0.45),
        (-0.68,  0.45), (-0.20,  0.45), (0.28,  0.45), (0.68,  0.45),
    ]):
        bm = bmesh.new()
        bmesh.ops.create_cone(bm, cap_ends=True, cap_tris=False, segments=24, radius1=0.042, radius2=0.032, depth=0.045)
        for f in bm.faces:
            f.smooth = True
        me = bpy.data.meshes.new(f"MicroBolt_{bi}")
        bm.to_mesh(me)
        bm.free()
        me.materials.append(m_bolt)
        o = bpy.data.objects.new(f"MicroBolt_{bi}", me)
        o.location = (bx, by, 0.0225)
        bpy.context.scene.collection.objects.link(o)
        objs.append(o)

    # 4 cooling louver fins on right side
    for li in range(4):
        bm = bmesh.new()
        bmesh.ops.create_cube(bm, size=1.0)
        bmesh.ops.scale(bm, vec=(0.24, 0.055, 0.05), verts=bm.verts[:])
        bmesh.ops.bevel(bm, geom=bm.edges[:], offset=0.008, segments=2, affect="EDGES", clamp_overlap=True)
        me = bpy.data.meshes.new(f"Louver_{li}")
        bm.to_mesh(me)
        bm.free()
        me.materials.append(m_louver)
        o = bpy.data.objects.new(f"Louver_{li}", me)
        o.location = (0.55, -0.27 + li * 0.18, 0.025)
        bpy.context.scene.collection.objects.link(o)
        objs.append(o)

    bpy.context.view_layer.update()
    return objs


clear_scene()
os.makedirs(OUT_DIR, exist_ok=True)

# 1. Skew-Free vs Naive Averaged Cage Test
high_obj, low_obj, bolt_xy = build_skew_test_panel()
bundle = BC.build_skew_free_cage(low_obj, high_obj, flat_angle_deg=5.0, edge_margin_px=4.0, max_mm=60.0)
sf_res = BC.bake_skew_free_normal(
    high_obj,
    low_obj,
    bundle,
    out_path=os.path.join(OUT_DIR, "panel_skew_free_normal.png"),
    tex=512,
    samples=8,
    normal_y="+Y",
    save_debug_maps=True,
)
expected_px = map_top_xy_to_uv_px(low_obj, bolt_xy, 512)
skew_avg = BC.measure_normal_detail_skew(sf_res["avg_pixels"], expected_px, roi_radius_px=15)
skew_sf = BC.measure_normal_detail_skew(sf_res["pixels"], expected_px, roi_radius_px=15)
shift_reduction = 1.0 - (skew_sf["mean_centroid_shift_px"] / max(skew_avg["mean_centroid_shift_px"], 1e-6))

# 2. All 7 Synced PBR Channels + DirectX -Y Swizzle Check
pbr_gl = BC.bake_pbr_channels(
    high_obj,
    low_obj,
    cage_obj=bundle,
    out_dir=OUT_DIR,
    name="panel_gl",
    tex=256,
    samples=8,
    channels=BC.ALL_PBR_CHANNELS,
    normal_y="+Y",
    skew_free=True,
)
pbr_dx = BC.bake_pbr_channels(
    high_obj,
    low_obj,
    cage_obj=bundle,
    out_dir=OUT_DIR,
    name="panel_dx",
    tex=256,
    samples=8,
    channels=("normal",),
    normal_y="-Y",
    skew_free=True,
)
# Read saved PNGs via Blender to verify exact -Y green channel flip on disk
img_gl = bpy.data.images.load(pbr_gl["paths"]["normal"])
img_dx = bpy.data.images.load(pbr_dx["paths"]["normal"])
px_gl = np.empty(256 * 256 * 4, dtype=np.float32)
px_dx = np.empty(256 * 256 * 4, dtype=np.float32)
img_gl.pixels.foreach_get(px_gl)
img_dx.pixels.foreach_get(px_dx)
px_gl = px_gl.reshape(256, 256, 4)
px_dx = px_dx.reshape(256, 256, 4)
act = px_gl[..., 3] > 0.5
swizzle_max_err = float(np.abs(px_dx[..., 1][act] - (1.0 - px_gl[..., 1][act])).max()) if act.any() else 1.0
bpy.data.images.remove(img_gl)
bpy.data.images.remove(img_dx)
BC.cleanup_skew_free_cage(bundle, remove_avg_cage=True)

# 3. Micro-Array Detail Transfer Test (28 micro-parts -> 12-tri proxy slab)
high_obj.hide_render = True
low_obj.hide_render = True
micro_objs = build_micro_array_cluster()
micro_res = BC.bake_micro_array_to_proxy(
    micro_objs,
    proxy_obj=None,
    out_dir=OUT_DIR,
    name="smd_micro",
    tex=256,
    samples=8,
    channels=("normal", "ao", "height", "material_id"),
    normal_y="+Y",
)

payload = {
    "cage": {
        "self_intersections": bundle["self_intersections"],
        "planar_face_count": bundle["planar_face_count"],
        "planar_ratio": bundle["planar_ratio"],
    },
    "skew_avg": {
        "mean_centroid_shift_px": skew_avg["mean_centroid_shift_px"],
        "max_centroid_shift_px": skew_avg["max_centroid_shift_px"],
        "mean_eccentricity": skew_avg["mean_eccentricity"],
        "mean_aspect_ratio": skew_avg["mean_aspect_ratio"],
    },
    "skew_sf": {
        "mean_centroid_shift_px": skew_sf["mean_centroid_shift_px"],
        "max_centroid_shift_px": skew_sf["max_centroid_shift_px"],
        "mean_eccentricity": skew_sf["mean_eccentricity"],
        "mean_aspect_ratio": skew_sf["mean_aspect_ratio"],
    },
    "shift_reduction": round(float(shift_reduction), 4),
    "sf_normal_validation": sf_res["validation"],
    "pbr_gl": {
        "paths": pbr_gl["paths"],
        "validation": pbr_gl["validation"],
        "metadata": pbr_gl["metadata"],
        "normal_y": pbr_gl["normal_y"],
        "skew_free": pbr_gl["skew_free"],
    },
    "pbr_dx_normal_y": pbr_dx["normal_y"],
    "swizzle_max_err": round(swizzle_max_err, 5),
    "micro": {
        "micro_part_count": micro_res["micro_part_count"],
        "tris_high": micro_res["tris_high"],
        "tris_proxy": micro_res["tris_proxy"],
        "reduction_ratio": micro_res["reduction_ratio"],
        "paths": micro_res["paths"],
        "validation": micro_res["validation"],
    },
}
print("BAKE_V2_RESULT " + json.dumps(payload))
"""


@unittest.skipUnless(BLENDER and os.path.isfile(BLENDER), "Blender not found")
class TestBakeCageV2Blender(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        os.makedirs(OUT_DIR, exist_ok=True)
        driver_path = os.path.join(OUT_DIR, "_bake_v2_driver.py")
        with open(driver_path, "w", encoding="utf-8") as fh:
            fh.write(_BLENDER_DRIVER)
        proc = subprocess.run(
            [
                BLENDER,
                "-b",
                "--factory-startup",
                "--python-exit-code",
                "2",
                "-P",
                driver_path,
                "--",
                ROOT,
                OUT_DIR,
            ],
            cwd=ROOT,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=300,
        )
        cls.proc = proc
        line = next((ln for ln in proc.stdout.splitlines() if ln.startswith("BAKE_V2_RESULT ")), None)
        if line is None:
            raise AssertionError(
                f"Blender failed (code {proc.returncode}):\n{proc.stdout[-1500:]}\n{proc.stderr[-1500:]}"
            )
        cls.data = json.loads(line[len("BAKE_V2_RESULT ") :])

    def test_skew_free_normal_reduces_bolt_skew_over_75_percent(self):
        cage = self.data["cage"]
        self.assertEqual(cage["self_intersections"], 0)
        self.assertGreaterEqual(cage["planar_face_count"], 6)

        avg = self.data["skew_avg"]
        sf = self.data["skew_sf"]
        self.assertTrue(self.data["sf_normal_validation"]["ok"], self.data["sf_normal_validation"])
        # Naive averaged cage visibly shifts & stretches corner bolts; skew-free cuts shift by > 75% (typically > 90%)!
        self.assertGreater(avg["mean_centroid_shift_px"], 0.75, f"Avg cage shift unexpectedly small: {avg}")
        self.assertGreater(self.data["shift_reduction"], 0.75, f"Expected >75% shift reduction: avg={avg}, sf={sf}")
        self.assertLess(sf["mean_centroid_shift_px"], 0.25, f"Skew-free shift should be sub-quarter-pixel: {sf}")
        self.assertLess(sf["mean_eccentricity"], avg["mean_eccentricity"] * 0.55, f"Expected rounder bolts: avg={avg}, sf={sf}")
        self.assertLess(sf["mean_eccentricity"], 0.22, f"Bolts should stay circular: {sf}")

    def test_all_seven_pbr_channels_and_normal_swizzle(self):
        pbr = self.data["pbr_gl"]
        self.assertTrue(pbr["skew_free"])
        self.assertEqual(pbr["normal_y"], "+Y")
        self.assertEqual(self.data["pbr_dx_normal_y"], "-Y")
        # DirectX -Y green channel equals 1 - OpenGL +Y green channel within 8-bit quantization (<= 0.015)
        self.assertLessEqual(self.data["swizzle_max_err"], 0.015)

        for ch in BC.ALL_PBR_CHANNELS:
            self.assertIn(ch, pbr["paths"])
            self.assertTrue(os.path.isfile(pbr["paths"][ch]), pbr["paths"][ch])
            self.assertGreater(os.path.getsize(pbr["paths"][ch]), 512, pbr["paths"][ch])
            val = pbr["validation"][ch]
            self.assertTrue(val["ok"], f"Channel {ch} invalid: {val}")
        # 3 distinct materials on Plate_High -> material_id must detect >= 3 unique colors
        self.assertGreaterEqual(pbr["validation"]["material_id"]["unique_ids"], 3)
        self.assertGreater(pbr["metadata"].get("height_range_mm", 0.0), 1.0)

    def test_micro_array_proxy_transfer_reduces_thousands_to_12_tris(self):
        m = self.data["micro"]
        self.assertGreaterEqual(m["micro_part_count"], 24)
        self.assertGreaterEqual(m["tris_high"], 2000)
        self.assertEqual(m["tris_proxy"], 12)
        self.assertGreaterEqual(m["reduction_ratio"], 0.99)
        for ch in ("normal", "ao", "height", "material_id"):
            self.assertTrue(os.path.isfile(m["paths"][ch]), m["paths"][ch])
            self.assertTrue(m["validation"][ch]["ok"], f"Micro channel {ch} failed: {m['validation'][ch]}")


if __name__ == "__main__":
    unittest.main()
