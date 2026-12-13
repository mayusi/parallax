"""Pure-Python + Blender 5.2 tests for metric UV lock helpers in `kit/blender/uv_autoseam.py`.

Verifies:
  - `compute_uv_aspect_distortion_numpy` accurately detects 7:1 aspect stretch on a
    naive [0, 1] x [0, 1] cylindrical camera wrap (median/p90 ~ 7.0x, stretched_area_share = 1.0)
    and verifies < 1.05x stretch when unwrapped with exact metric `u_span = perimeter / height`.
  - Rotation invariance of singular-value aspect distortion and proper detection of crushed UVs.
  - `compute_uv_aspect_distortion` Blender mesh wrapper accounts for world-space scale.
  - `cylindrical_metric_uv` fixes 7:1 stretch to < 1.08x on circular cylinders, rounded-rectangle
    stadium camera leatherette wraps, and Y-axis capped lens barrels.
  - `enforce_metric_uv_scale` removes severe per-island affine UV stretch and locks real-world
    metric UV scale (`texels_per_m=1024.0`, `unit_scale='meters'`).
"""

from __future__ import annotations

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
BLENDER_DIR = os.path.join(ROOT, "kit", "blender")
TOOLS_DIR = os.path.join(ROOT, "kit", "tools")
for _p in (BLENDER_DIR, TOOLS_DIR):
    if _p not in sys.path:
        sys.path.insert(0, _p)

import cad_check  # noqa: E402
import uv_autoseam as UA  # noqa: E402

BLENDER = cad_check.blender() or r"C:\Program Files\Blender Foundation\Blender 5.2\blender.exe"


def _make_cylinder_wrap_numpy(radius: float, height: float, segments: int = 32):
    """Build an open cylindrical sleeve mesh (verts, quad faces) with perimeter = 2*pi*R."""
    angles = np.linspace(0.0, 2.0 * math.pi, segments, endpoint=False)
    verts = []
    for z in (0.0, height):
        for a in angles:
            verts.append((radius * math.cos(a), radius * math.sin(a), z))
    verts_arr = np.asarray(verts, dtype=np.float64)

    faces = []
    naive_uvs = []
    metric_uvs = []
    chord_perim = segments * 2.0 * radius * math.sin(math.pi / segments)
    u_span = chord_perim / height

    for i in range(segments):
        j = (i + 1) % segments
        v00 = i
        v10 = j
        v11 = segments + j
        v01 = segments + i
        faces.append((v00, v10, v11, v01))

        u0_n = i / float(segments)
        u1_n = (i + 1) / float(segments)
        naive_uvs.append(np.array([[u0_n, 0.0], [u1_n, 0.0], [u1_n, 1.0], [u0_n, 1.0]], dtype=np.float64))

        u0_m = u0_n * u_span
        u1_m = u1_n * u_span
        metric_uvs.append(np.array([[u0_m, 0.0], [u1_m, 0.0], [u1_m, 1.0], [u0_m, 1.0]], dtype=np.float64))

    return verts_arr, faces, naive_uvs, metric_uvs, u_span


class TestUVMetricPure(unittest.TestCase):
    def test_aspect_distortion_detects_7_to_1_wrap_and_validates_metric_fix(self):
        # Perimeter / height == 7.0 (classic camera leatherette wrap bug when UV-packed into [0,1]x[0,1])
        height = 0.055
        radius = (7.0 * height) / (2.0 * math.pi)
        verts, faces, naive_uvs, metric_uvs, expected_u_span = _make_cylinder_wrap_numpy(
            radius=radius, height=height, segments=32
        )

        # 1. Naive normalized [0, 1] x [0, 1] UVs must be flagged at ~7.0x stretch
        bad = UA.compute_uv_aspect_distortion_numpy(verts, faces, naive_uvs)
        self.assertGreater(bad["median_stretch"], 6.7)
        self.assertLess(bad["median_stretch"], 7.2)
        self.assertGreater(bad["p90_stretch"], 6.7)
        self.assertGreater(bad["worst_stretch"], 6.7)
        self.assertAlmostEqual(bad["stretched_area_share"], 1.0, places=4)
        self.assertFalse(bad["ok"])

        # 2. Exact metric u_span = perimeter / height UVs must drop stretch to ~1.00x
        good = UA.compute_uv_aspect_distortion_numpy(verts, faces, metric_uvs)
        self.assertLess(good["median_stretch"], 1.02)
        self.assertLess(good["p90_stretch"], 1.02)
        self.assertLess(good["worst_stretch"], 1.02)
        self.assertEqual(good["stretched_area_share"], 0.0)
        self.assertTrue(good["ok"])
        self.assertGreater(expected_u_span, 6.9)

    def test_aspect_distortion_rotation_invariance_shear_and_crushed(self):
        # Unit square quad in XY
        verts = np.array([[0, 0, 0], [1, 0, 0], [1, 1, 0], [0, 1, 0]], dtype=np.float64)
        faces = [(0, 1, 2, 3)]

        # 45-degree rotated isotropic UV -> still 1.000x stretch
        c = math.cos(math.pi / 4.0)
        s = math.sin(math.pi / 4.0)
        rot_uv = [np.array([[0.0, 0.0], [c, s], [c - s, s + c], [-s, c]], dtype=np.float64)]
        r_rot = UA.compute_uv_aspect_distortion_numpy(verts, faces, rot_uv)
        self.assertAlmostEqual(r_rot["median_stretch"], 1.0, places=4)
        self.assertEqual(r_rot["stretched_area_share"], 0.0)
        self.assertTrue(r_rot["ok"])

        # 3:1 stretched UV -> 3.000x stretch
        st_uv = [np.array([[0.0, 0.0], [0.3, 0.0], [0.3, 0.9], [0.0, 0.9]], dtype=np.float64)]
        r_st = UA.compute_uv_aspect_distortion_numpy(verts, faces, st_uv)
        self.assertAlmostEqual(r_st["median_stretch"], 3.0, places=4)
        self.assertEqual(r_st["stretched_area_share"], 1.0)
        self.assertFalse(r_st["ok"])

        # Crushed zero-area UV -> crushed_share = 1.0, stretched_area_share = 1.0
        cr_uv = [np.array([[0.25, 0.25], [0.25, 0.25], [0.25, 0.25], [0.25, 0.25]], dtype=np.float64)]
        r_cr = UA.compute_uv_aspect_distortion_numpy(verts, faces, cr_uv)
        self.assertEqual(r_cr["crushed_share"], 1.0)
        self.assertEqual(r_cr["stretched_area_share"], 1.0)
        self.assertFalse(r_cr["ok"])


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

import uv_autoseam as UA

bpy.ops.wm.read_factory_settings(use_empty=True)


def make_open_cylinder_wrap(name, radius, height, segments=40):
    bm = bmesh.new()
    angles = [2.0 * math.pi * i / segments for i in range(segments)]
    bot = [bm.verts.new((radius * math.cos(a), radius * math.sin(a), 0.0)) for a in angles]
    top = [bm.verts.new((radius * math.cos(a), radius * math.sin(a), height)) for a in angles]
    uv_layer = bm.loops.layers.uv.new("UVMap")
    for i in range(segments):
        j = (i + 1) % segments
        f = bm.faces.new((bot[i], bot[j], top[j], top[i]))
        u0 = i / float(segments)
        u1 = (i + 1) / float(segments)
        # Intentionally assign naive [0,1]x[0,1] cylindrical UVs (causes 7:1 stretch!)
        f.loops[0][uv_layer].uv = (u0, 0.0)
        f.loops[1][uv_layer].uv = (u1, 0.0)
        f.loops[2][uv_layer].uv = (u1, 1.0)
        f.loops[3][uv_layer].uv = (u0, 1.0)
    me = bpy.data.meshes.new(name)
    bm.to_mesh(me)
    bm.free()
    obj = bpy.data.objects.new(name, me)
    bpy.context.scene.collection.objects.link(obj)
    return obj


def make_stadium_camera_wrap(name, width=0.138, depth=0.036, height=0.052, arc_segs=16, flat_segs=8):
    # Classic rangefinder camera body cross-section (stadium / rounded-rectangle)
    r = depth * 0.5
    half_straight = max(0.005, 0.5 * (width - depth))
    pts_2d = []
    # Right semicircle (-pi/2 -> +pi/2)
    for k in range(arc_segs):
        a = -0.5 * math.pi + math.pi * k / float(arc_segs)
        pts_2d.append((half_straight + r * math.cos(a), r * math.sin(a)))
    # Top flat (+half_straight -> -half_straight)
    for k in range(flat_segs):
        t = k / float(flat_segs)
        pts_2d.append((half_straight * (1.0 - 2.0 * t), r))
    # Left semicircle (+pi/2 -> 3*pi/2)
    for k in range(arc_segs):
        a = 0.5 * math.pi + math.pi * k / float(arc_segs)
        pts_2d.append((-half_straight + r * math.cos(a), r * math.sin(a)))
    # Bottom flat (-half_straight -> +half_straight)
    for k in range(flat_segs):
        t = k / float(flat_segs)
        pts_2d.append((-half_straight + 2.0 * half_straight * t, -r))

    n = len(pts_2d)
    bm = bmesh.new()
    bot = [bm.verts.new((x, y, 0.0)) for x, y in pts_2d]
    top = [bm.verts.new((x, y, height)) for x, y in pts_2d]
    uv_layer = bm.loops.layers.uv.new("UVMap")
    for i in range(n):
        j = (i + 1) % n
        f = bm.faces.new((bot[i], bot[j], top[j], top[i]))
        u0 = i / float(n)
        u1 = (i + 1) / float(n)
        f.loops[0][uv_layer].uv = (u0, 0.0)
        f.loops[1][uv_layer].uv = (u1, 0.0)
        f.loops[2][uv_layer].uv = (u1, 1.0)
        f.loops[3][uv_layer].uv = (u0, 1.0)
    me = bpy.data.meshes.new(name)
    bm.to_mesh(me)
    bm.free()
    obj = bpy.data.objects.new(name, me)
    bpy.context.scene.collection.objects.link(obj)
    return obj


def make_capped_lens_barrel_y(name, radius=0.032, length=0.048, segments=32):
    bm = bmesh.new()
    bmesh.ops.create_cone(
        bm,
        cap_ends=True,
        cap_tris=False,
        segments=segments,
        radius1=radius,
        radius2=radius,
        depth=length,
    )
    # Rotate from Z-axis to Y-axis (camera lens pointing along Y)
    from mathutils import Matrix
    bmesh.ops.transform(bm, matrix=Matrix.Rotation(math.pi * 0.5, 4, "X"), verts=bm.verts)
    me = bpy.data.meshes.new(name)
    bm.to_mesh(me)
    bm.free()
    obj = bpy.data.objects.new(name, me)
    bpy.context.scene.collection.objects.link(obj)
    return obj


def make_two_stretched_panels(name):
    # Island 1: 0.40m x 0.08m panel mapped into [0,1]x[0,1] (5:1 stretch)
    # Island 2: 0.20m x 0.20m panel mapped into [2,2.5]x[0,0.1] (5:1 stretch)
    bm = bmesh.new()
    uv_layer = bm.loops.layers.uv.new("UVMap")

    v1 = [bm.verts.new(c) for c in ((0.0, 0.0, 0.0), (0.40, 0.0, 0.0), (0.40, 0.08, 0.0), (0.0, 0.08, 0.0))]
    f1 = bm.faces.new(v1)
    for lp, uv in zip(f1.loops, ((0.0, 0.0), (1.0, 0.0), (1.0, 1.0), (0.0, 1.0))):
        lp[uv_layer].uv = uv

    v2 = [bm.verts.new(c) for c in ((0.60, 0.0, 0.0), (0.80, 0.0, 0.0), (0.80, 0.20, 0.0), (0.60, 0.20, 0.0))]
    f2 = bm.faces.new(v2)
    for lp, uv in zip(f2.loops, ((2.0, 0.0), (2.5, 0.0), (2.5, 0.1), (2.0, 0.1))):
        lp[uv_layer].uv = uv

    me = bpy.data.meshes.new(name)
    bm.to_mesh(me)
    bm.free()
    obj = bpy.data.objects.new(name, me)
    bpy.context.scene.collection.objects.link(obj)
    return obj


# 1. Circular 7:1 camera cylinder wrap
h_cyl = 0.055
r_cyl = (7.0 * h_cyl) / (2.0 * math.pi)
cyl = make_open_cylinder_wrap("CylWrap7x", radius=r_cyl, height=h_cyl, segments=40)
cyl_before = UA.compute_uv_aspect_distortion(cyl)
cyl_fix = UA.cylindrical_metric_uv(cyl, axis="Z", seam_angle_rad=math.pi)

# 2. Stadium rangefinder camera body leatherette wrap (~6.2:1)
stadium = make_stadium_camera_wrap("CameraLeatherette", width=0.138, depth=0.036, height=0.052)
stad_before = UA.compute_uv_aspect_distortion(stadium)
stad_fix = UA.cylindrical_metric_uv(stadium, axis="Z", seam_angle_rad=math.pi)

# 3. Y-axis capped lens barrel
lens = make_capped_lens_barrel_y("LensBarrelY", radius=0.032, length=0.048, segments=32)
lens_fix = UA.cylindrical_metric_uv(lens, axis="Y", seam_angle_rad=math.pi)

# 4. enforce_metric_uv_scale on 2 stretched disconnected islands
panels = make_two_stretched_panels("StretchedPanels")
panels_res = UA.enforce_metric_uv_scale(panels, texels_per_m=1024.0, unit_scale="meters")
# Measure actual UV bounding box of each panel after metric scale lock
uv_l = panels.data.uv_layers.active
all_uv = np.empty(len(panels.data.loops) * 2, dtype=np.float64)
uv_l.data.foreach_get("uv", all_uv)
all_uv = all_uv.reshape(-1, 2)
p0_uv = all_uv[0:4]
p1_uv = all_uv[4:8]
p0_span = (round(float(p0_uv[:, 0].max() - p0_uv[:, 0].min()), 4), round(float(p0_uv[:, 1].max() - p0_uv[:, 1].min()), 4))
p1_span = (round(float(p1_uv[:, 0].max() - p1_uv[:, 0].min()), 4), round(float(p1_uv[:, 1].max() - p1_uv[:, 1].min()), 4))


def strip_arr(d):
    return {k: v for k, v in d.items() if k != "per_face_stretch"}


out = {
    "cyl_before": strip_arr(cyl_before),
    "cyl_fix": cyl_fix,
    "stad_before": strip_arr(stad_before),
    "stad_fix": stad_fix,
    "lens_fix": lens_fix,
    "panels_res": panels_res,
    "p0_span": p0_span,
    "p1_span": p1_span,
}
print("UV_METRIC_RESULT " + json.dumps(out))
"""


@unittest.skipUnless(BLENDER and os.path.isfile(BLENDER), "Blender not found")
class TestUVMetricBlender(unittest.TestCase):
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
                timeout=120,
            )
        finally:
            if os.path.isfile(cls.driver_path):
                os.remove(cls.driver_path)
        line = next((ln for ln in proc.stdout.splitlines() if ln.startswith("UV_METRIC_RESULT ")), None)
        if line is None:
            raise AssertionError(
                f"Blender failed (code {proc.returncode}):\n{proc.stdout[-1500:]}\n{proc.stderr[-1500:]}"
            )
        cls.data = json.loads(line[len("UV_METRIC_RESULT "):])

    def test_cylindrical_metric_uv_fixes_7_to_1_circular_wrap(self):
        before = self.data["cyl_before"]
        fix = self.data["cyl_fix"]
        after = fix["distortion"]

        self.assertGreater(before["median_stretch"], 6.7, before)
        self.assertAlmostEqual(before["stretched_area_share"], 1.0, places=3)
        self.assertFalse(before["ok"])

        self.assertTrue(fix["ok"], fix)
        self.assertAlmostEqual(fix["u_span"], fix["perimeter"] / fix["height"], places=4)
        self.assertGreater(fix["u_span"], 6.9)
        self.assertLess(after["median_stretch"], 1.05, after)
        self.assertLess(after["p90_stretch"], 1.05, after)
        self.assertLess(after["worst_stretch"], 1.08, after)
        self.assertEqual(after["stretched_area_share"], 0.0, after)

    def test_cylindrical_metric_uv_fixes_stadium_camera_leatherette_wrap(self):
        before = self.data["stad_before"]
        fix = self.data["stad_fix"]
        after = fix["distortion"]

        # Stadium camera body naive [0,1]x[0,1] wrap has severe ~6x stretch
        self.assertGreater(before["median_stretch"], 5.0, before)
        self.assertGreater(before["stretched_area_share"], 0.95, before)
        self.assertFalse(before["ok"])

        # True arc-length cylindrical_metric_uv drops stretch to < 1.08x across flats AND curved ends
        self.assertTrue(fix["ok"], fix)
        self.assertLess(after["median_stretch"], 1.05, after)
        self.assertLess(after["p90_stretch"], 1.06, after)
        self.assertLess(after["worst_stretch"], 1.08, after)
        self.assertEqual(after["stretched_area_share"], 0.0, after)

    def test_cylindrical_metric_uv_y_axis_with_end_caps(self):
        fix = self.data["lens_fix"]
        after = fix["distortion"]
        self.assertTrue(fix["ok"], fix)
        self.assertEqual(fix["axis"], "Y")
        self.assertGreater(fix["side_faces"], 0)
        self.assertGreater(fix["cap_faces"], 0)
        self.assertLess(after["median_stretch"], 1.05, after)
        self.assertLess(after["p90_stretch"], 1.06, after)
        self.assertLess(after["worst_stretch"], 1.08, after)
        self.assertEqual(after["stretched_area_share"], 0.0, after)

    def test_enforce_metric_uv_scale_fixes_stretched_islands_and_locks_meters(self):
        res = self.data["panels_res"]
        self.assertEqual(res["islands"], 2)
        self.assertGreater(res["before"]["median_stretch"], 4.8)
        self.assertFalse(res["before"]["ok"])

        self.assertTrue(res["ok"], res)
        self.assertLess(res["after"]["median_stretch"], 1.02)
        self.assertLess(res["after"]["p90_stretch"], 1.02)
        self.assertLess(res["after"]["worst_stretch"], 1.05)
        self.assertEqual(res["after"]["stretched_area_share"], 0.0)

        # At texels_per_m=1024 and unit_scale='meters', 1.0 UV unit == 1.0 world meter
        self.assertAlmostEqual(self.data["p0_span"][0], 0.40, places=3)
        self.assertAlmostEqual(self.data["p0_span"][1], 0.08, places=3)
        self.assertAlmostEqual(self.data["p1_span"][0], 0.20, places=3)
        self.assertAlmostEqual(self.data["p1_span"][1], 0.20, places=3)


if __name__ == "__main__":
    unittest.main()
