"""Pure-Python + Blender 5.2 tests for kit/blender/topo_cards.py (Phase 3.4)."""

import json
import os
import subprocess
import sys
import tempfile
import unittest

import numpy as np

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.abspath(os.path.join(HERE, "..", "..", ".."))
sys.path.insert(0, os.path.join(ROOT, "kit", "blender"))

import topo_cards as TC  # noqa: E402

BLENDER = r"C:\Program Files\Blender Foundation\Blender 5.2\blender.exe"


def _make_leaf_alpha(size=256):
    """Synthetic tapered botanical leaf silhouette with large wasted transparent corners."""
    yy, xx = np.mgrid[0:size, 0:size].astype(np.float64)
    u = xx / float(size - 1)
    v = 1.0 - yy / float(size - 1)
    # Tapered almond/lanceolate leaf along vertical spine with subtle sway
    sway = 0.04 * np.sin(np.pi * v)
    half_w = 0.28 * np.sin(np.pi * np.clip((v - 0.06) / 0.88, 0.0, 1.0)) ** 0.85
    in_leaf = (v >= 0.06) & (v <= 0.94) & (np.abs(u - (0.5 + sway)) <= half_w)
    alpha = np.zeros((size, size), dtype=np.float32)
    alpha[in_leaf] = 1.0
    return alpha


def _make_diagonal_feather_alpha(size=256):
    """Diagonal feather card leaving massive empty triangles in two opposing corners."""
    yy, xx = np.mgrid[0:size, 0:size].astype(np.float64)
    u = xx / float(size - 1)
    v = 1.0 - yy / float(size - 1)
    # Rotate coordinates 35 degrees
    ang = np.radians(35.0)
    du = u - 0.5
    dv = v - 0.5
    s = du * np.sin(ang) + dv * np.cos(ang)
    t = du * np.cos(ang) - dv * np.sin(ang)
    half_w = 0.14 * np.cos(np.clip(s / 0.44, -1.0, 1.0) * 0.5 * np.pi)
    mask = (np.abs(s) <= 0.44) & (np.abs(t) <= half_w)
    alpha = np.zeros((size, size), dtype=np.float32)
    alpha[mask] = 1.0
    return alpha


class TestTopoCardsPure(unittest.TestCase):
    def test_leaf_alpha_overdraw_reduction_and_full_coverage(self):
        alpha = _make_leaf_alpha(256)
        poly = TC.tight_trim_alpha_hull(alpha, max_verts=8, pad_px=2)
        self.assertGreaterEqual(len(poly), 4)
        self.assertLessEqual(len(poly), 8)

        m = TC.overdraw_metrics(alpha, poly)
        # Must cut transparent GPU overdraw by >= 30% while covering ~100% of opaque pixels.
        self.assertGreaterEqual(m["overdraw_reduction_pct"], 30.0, m)
        self.assertGreaterEqual(m["opaque_coverage_pct"], 99.5, m)
        self.assertLess(m["poly_area"], 0.65, m)

    def test_diagonal_feather_overdraw_reduction_and_rgba_input(self):
        alpha = _make_diagonal_feather_alpha(256)
        rgba = np.zeros((256, 256, 4), dtype=np.uint8)
        rgba[:, :, 3] = (alpha * 255).astype(np.uint8)
        poly = TC.tight_trim_alpha_hull(rgba, max_verts=6, pad_px=2)
        self.assertLessEqual(len(poly), 6)

        m = TC.overdraw_metrics(rgba, poly)
        self.assertGreaterEqual(m["overdraw_reduction_pct"], 50.0, m)
        self.assertGreaterEqual(m["opaque_coverage_pct"], 99.5, m)

    def test_slice_card_mesh_tri_fan_free_and_wind_gradient(self):
        alpha = _make_leaf_alpha(128)
        poly = TC.tight_trim_alpha_hull(alpha, max_verts=8, pad_px=2)
        verts, uvs, weights, faces = TC.slice_card_mesh_data(
            poly, width=0.3, height=0.5, bend_deg=25.0, twist_deg=15.0, segments_v=4
        )
        self.assertGreater(len(faces), 2)
        # No N-gons, and majority of faces are clean horizontal quads (zero star/tri-fans).
        self.assertTrue(all(len(f) in (3, 4) for f in faces))
        quad_count = sum(1 for f in faces if len(f) == 4)
        self.assertGreaterEqual(quad_count, len(faces) - 2)
        self.assertAlmostEqual(float(weights.min()), 0.0, places=4)
        self.assertAlmostEqual(float(weights.max()), 1.0, places=4)
        # Bend produces positive Y curvature away from flat XZ plane
        self.assertGreater(float(verts[:, 1].max() - verts[:, 1].min()), 0.03)


_BLENDER_DRIVER = r"""
import json
import math
import os
import sys

import bpy
import numpy as np
from mathutils import Euler

ROOT = sys.argv[sys.argv.index("--") + 1]
OUT_JSON = sys.argv[sys.argv.index("--") + 2]
sys.path.insert(0, os.path.join(ROOT, "kit", "blender"))

import topo_cards as TC

bpy.ops.wm.read_factory_settings(use_empty=True)

# Build synthetic leaf alpha mask and tight-trim it
size = 128
yy, xx = np.mgrid[0:size, 0:size].astype(np.float64)
u = xx / float(size - 1)
v = 1.0 - yy / float(size - 1)
half_w = 0.28 * np.sin(np.pi * np.clip((v - 0.06) / 0.88, 0.0, 1.0)) ** 0.85
alpha = (((v >= 0.06) & (v <= 0.94) & (np.abs(u - 0.5) <= half_w))).astype(np.float32)

poly_uv = TC.tight_trim_alpha_hull(alpha, max_verts=8, pad_px=2)
od = TC.overdraw_metrics(alpha, poly_uv)

# Spawn a 6-card foliage cluster arranged radially around a crown center
cards = []
for i in range(6):
    ang = 2.0 * math.pi * i / 6.0
    c = TC.build_curved_card(
        f"LeafCard_{i}",
        poly_uv,
        width=0.30,
        height=0.50,
        bend_deg=28.0,
        twist_deg=12.0,
        wind_gradient=True,
    )
    c.location = (0.18 * math.cos(ang), 0.18 * math.sin(ang), 0.05 * (i % 2))
    c.rotation_euler = Euler((math.radians(22.0), 0.0, ang + math.pi * 0.5), "XYZ")
    cards.append(c)

bpy.context.view_layer.update()

# Check wind_weight attribute on card 0
me0 = cards[0].data
wind_attr = me0.color_attributes.get("wind_weight")
wind_vals = [float(wind_attr.data[i].color[0]) for i in range(len(wind_attr.data))] if wind_attr else []

# Transfer radial sphere normals across the foliage cluster
sphere_rep = TC.transfer_radial_normals(cards, center=(0.0, 0.0, 0.10), mode="SPHERE")
# Also test CYLINDER mode on a single card copy
cyl_rep = TC.transfer_radial_normals([cards[0]], mode="CYLINDER")

payload = {
    "overdraw": od,
    "card0_faces": len(me0.polygons),
    "card0_ngons": sum(1 for p in me0.polygons if len(p.vertices) > 4),
    "card0_quads": sum(1 for p in me0.polygons if len(p.vertices) == 4),
    "card0_has_uv": me0.uv_layers.active is not None,
    "wind_min": min(wind_vals) if wind_vals else None,
    "wind_max": max(wind_vals) if wind_vals else None,
    "has_custom_normals": bool(me0.has_custom_normals),
    "sphere_transfer": sphere_rep,
    "cylinder_transfer": cyl_rep,
}
with open(OUT_JSON, "w", encoding="utf-8") as fh:
    json.dump(payload, fh, indent=2)
"""


@unittest.skipUnless(os.path.isfile(BLENDER), "Blender 5.2 binary not found")
class TestTopoCardsBlender(unittest.TestCase):
    def test_blender_curved_cards_and_radial_normals(self):
        with tempfile.TemporaryDirectory() as tmp:
            driver_py = os.path.join(tmp, "driver_cards.py")
            out_json = os.path.join(tmp, "out_cards.json")
            with open(driver_py, "w", encoding="utf-8") as fh:
                fh.write(_BLENDER_DRIVER)

            proc = subprocess.run(
                [BLENDER, "-b", "--factory-startup", "-P", driver_py, "--", ROOT, out_json],
                capture_output=True,
                text=True,
                timeout=120,
            )
            self.assertEqual(proc.returncode, 0, f"Blender failed:\nSTDOUT:\n{proc.stdout}\nSTDERR:\n{proc.stderr}")
            with open(out_json, encoding="utf-8") as fh:
                res = json.load(fh)

            self.assertGreaterEqual(res["overdraw"]["overdraw_reduction_pct"], 30.0)
            self.assertEqual(res["card0_ngons"], 0)
            self.assertGreaterEqual(res["card0_quads"], 2)
            self.assertTrue(res["card0_has_uv"])
            self.assertAlmostEqual(res["wind_min"], 0.0, places=4)
            self.assertAlmostEqual(res["wind_max"], 1.0, places=4)
            self.assertTrue(res["has_custom_normals"])
            self.assertEqual(res["sphere_transfer"]["objects_processed"], 6)
            self.assertGreater(res["sphere_transfer"]["mean_radial_alignment"], 0.99)
            self.assertGreater(res["cylinder_transfer"]["mean_radial_alignment"], 0.99)


if __name__ == "__main__":
    unittest.main()
