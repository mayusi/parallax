"""Live Blender 5.2 tests for Parallax 3D v7.0 Photoreal Foliage v2 & Rocky Moss Dais.

Verifies:
  1. `build_quad_branch_skeleton(..., bark_fluting=True, root_flare=True)`:
     - Organic radial buttress root flutes near Z=0 measurably widen & flute base rings vs `root_flare=False`.
     - Subtle multi-frequency bark ridge displacement measurably displaces quad rings vs `bark_fluting=False`.
     - Automatic `flaky_pine_bark` smart PBR material assignment works cleanly.
     - 100% quads, 0 n-gons, 0 slivers, 0 star poles, 100% sharp/seam sync (`topo_audit` PASS).
  2. `populate_volumetric_canopy(..., frond_style="crossed_3d"|"single_card")`:
     - `crossed_3d` mode builds 2 intersecting curved planes + tiny woody branchlet collar per cluster.
     - Per-frond `Col_FoliageVar` vertex color attribute populated with HSV & sun-tip variation,
       read by the backlit translucent Cycles material (`BSDF_TRANSLUCENT`, `FoliageVar_Attr`).
     - Overdraw cut >= 80%, radial normal alignment >= 0.95, 100% quads, 0 n-gons, 0 non-manifold edges,
       0 floating shells (`topo_audit` PASS) on both oak & pine species and both frond styles.
  3. `build_rocky_moss_dais(name="Shrine_RockyDais", radius_m=1.2, height_m=0.22, seed=42)`:
     - Builds fractured chiseled basalt rock slabs + upward-facing mossy cap blend +
       scattered micro-pebbles + fallen pine needles.
     - EVERY SINGLE returned mesh object passes `topo_audit` (`hardsurface`, `meters`) with 100% quads!
  4. Fast Cycles CPU render check of tree + `crossed_3d` canopy + rocky moss dais confirms valid lit output.
"""

from __future__ import annotations

import json
import os
import subprocess
import sys
import tempfile
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.abspath(os.path.join(HERE, "..", "..", ".."))
sys.path.insert(0, os.path.join(ROOT, "kit", "blender"))
sys.path.insert(0, os.path.join(ROOT, "kit", "tools"))

try:
    import cad_check  # noqa: E402

    _DETECTED_BLENDER = cad_check.blender()
except Exception:
    _DETECTED_BLENDER = None

BLENDER = _DETECTED_BLENDER or r"C:\Program Files\Blender Foundation\Blender 5.2\blender.exe"


_BLENDER_DRIVER = r"""
import json
import math
import os
import sys

import bpy
import numpy as np
from mathutils import Vector

ROOT = sys.argv[sys.argv.index("--") + 1]
OUT_DIR = sys.argv[sys.argv.index("--") + 2]
sys.path.insert(0, os.path.join(ROOT, "kit", "blender"))

import foliage_builder as FB
import topo_audit as TA

bpy.ops.wm.read_factory_settings(use_empty=True)
sc = bpy.context.scene


def _audit_summary(obj):
    rep = TA.audit_object(obj, profile="hardsurface", unit_scale="meters")
    return {
        "name": obj.name,
        "pass": bool(rep["pass"]),
        "issues": rep["issues"],
        "quad_rate": float(rep["arity"]["quad_rate"]),
        "ngons": int(rep["arity"]["ngons"]),
        "tris": int(rep["arity"]["tris"]),
        "slivers": int(rep["slivers"]["count"]),
        "star_poles": int(rep["poles"]["star_pole_count"]),
        "sharp_seam_sync": float(rep["sharp_seam"]["sync_rate"]),
        "non_manifold_edges": int(rep["health"]["non_manifold_edges"]),
        "floating_shells": int(rep["health"]["floating_shells"]),
        "verts": len(obj.data.vertices),
        "faces": len(obj.data.polygons),
    }


# 1. Branch Skeleton: fluted+flared vs smooth unflared comparison
trunk_v2, tips_v2 = FB.build_quad_branch_skeleton(
    "ShrinePine_V2",
    height_m=3.4,
    trunk_radius_m=0.19,
    levels=3,
    seed=42,
    bark_fluting=True,
    root_flare=True,
    assign_bark_material=True,
)
trunk_plain, _ = FB.build_quad_branch_skeleton(
    "ShrinePine_Plain",
    height_m=3.4,
    trunk_radius_m=0.19,
    levels=3,
    seed=42,
    bark_fluting=False,
    root_flare=False,
    assign_bark_material=False,
)

# Measure base radial spread near Z=0 (root flare) & mid-trunk radial variance (bark fluting)
v2_pts = np.array([tuple(v.co) for v in trunk_v2.data.vertices], dtype=np.float64)
pl_pts = np.array([tuple(v.co) for v in trunk_plain.data.vertices], dtype=np.float64)

base_mask_v2 = v2_pts[:, 2] < 0.25
base_mask_pl = pl_pts[:, 2] < 0.25
v2_base_max_r = float(np.hypot(v2_pts[base_mask_v2, 0], v2_pts[base_mask_v2, 1]).max())
pl_base_max_r = float(np.hypot(pl_pts[base_mask_pl, 0], pl_pts[base_mask_pl, 1]).max())

# Measure vertex displacement diff along mid-trunk & primary boughs where root_flare is inactive (0.85 < Z < 2.15)
mid_mask = (pl_pts[:, 2] > 0.85) & (pl_pts[:, 2] < 2.15)
mid_diff = float(np.linalg.norm(v2_pts - pl_pts, axis=1)[mid_mask].mean())
trunk_v2_audit = _audit_summary(trunk_v2)
trunk_plain_audit = _audit_summary(trunk_plain)
trunk_mat_preset = str(trunk_v2.data.materials[0].get("pbr_preset", "")) if trunk_v2.data.materials else ""

# Remove plain comparison trunk before render
bpy.data.objects.remove(trunk_plain, do_unlink=True)

# 2. Volumetric Canopy: crossed_3d (pine + oak) and single_card (oak)
pine_atlas = FB.synthesize_leaf_cluster_atlas(res=256, species="pine", seed=42)
oak_atlas = FB.synthesize_leaf_cluster_atlas(res=256, species="oak", seed=42)

canopy_x3d = FB.populate_volumetric_canopy(
    trunk_v2, tips_v2, pine_atlas, cards_per_tip=4, seed=42, frond_style="crossed_3d"
)
canopy_x3d_audit = _audit_summary(canopy_x3d)

fvar_attr = canopy_x3d.data.color_attributes.get("Col_FoliageVar")
fvar_ok = fvar_attr is not None
fvar_std = 0.0
tip_brighter_than_base = False
if fvar_ok:
    fbuf = np.empty(len(canopy_x3d.data.vertices) * 4, dtype=np.float32)
    fvar_attr.data.foreach_get("color", fbuf)
    farr = fbuf.reshape(-1, 4)
    fvar_std = float(farr[:, :3].std())
    w_attr = canopy_x3d.data.color_attributes.get("wind_weight")
    wbuf = np.empty(len(canopy_x3d.data.vertices) * 4, dtype=np.float32)
    w_attr.data.foreach_get("color", wbuf)
    w_val = wbuf.reshape(-1, 4)[:, 0]
    hi_v = float(farr[w_val > 0.65, 2].mean())
    lo_v = float(farr[w_val < 0.25, 2].mean())
    tip_brighter_than_base = hi_v > lo_v + 0.05

canopy_mat = canopy_x3d.data.materials[0]
canopy_mat_nodes = sorted({n.type for n in canopy_mat.node_tree.nodes})
canopy_mat_reads_fvar = any(
    n.type == "ATTRIBUTE" and n.attribute_name == "Col_FoliageVar" for n in canopy_mat.node_tree.nodes
)

# Also verify single_card mode cleanly & remove temporary comparison canopy
canopy_single = FB.populate_volumetric_canopy(
    trunk_v2, tips_v2, oak_atlas, cards_per_tip=4, seed=42, frond_style="single_card"
)
canopy_single_audit = _audit_summary(canopy_single)
canopy_single_meta = {
    "frond_style": str(canopy_single.get("frond_style", "")),
    "cluster_count": int(canopy_single.get("cluster_count", 0)),
    "card_count": int(canopy_single.get("card_count", 0)),
    "overdraw_reduction_pct": float(canopy_single.get("overdraw_reduction_pct", 0.0)),
    "mean_radial_alignment": float(canopy_single.get("mean_radial_alignment", 0.0)),
}
bpy.data.objects.remove(canopy_single, do_unlink=True)

# 3. Rocky Moss Dais (fractured chiseled basalt slabs + mossy cap blend + micro-pebbles + fallen needles)
dais_objs = FB.build_rocky_moss_dais(name="Shrine_RockyDais", radius_m=1.2, height_m=0.22, seed=42)
dais_audits = [_audit_summary(o) for o in dais_objs]
dais_roles = [str(o.get("dais_role", "")) for o in dais_objs]
slab_objs = [o for o in dais_objs if o.get("dais_role") == "basalt_slab"]
slab_mat = slab_objs[0].data.materials[0] if slab_objs and slab_objs[0].data.materials else None
slab_has_moss_blend = bool(slab_mat and slab_mat.get("moss_blend", False))
slab_has_moss_mask = bool(
    slab_mat and any(n.name == "MossCapMask" for n in slab_mat.node_tree.nodes)
)
slab_has_jitter = bool(slab_objs and slab_objs[0].data.color_attributes.get("Col_BlockJitter") is not None)

# 4. Fast Cycles CPU render check of hero tree + crossed_3d canopy + rocky moss dais
cam_d = bpy.data.cameras.new("Cam")
cam = bpy.data.objects.new("Cam", cam_d)
sc.collection.objects.link(cam)
cam.location = (3.4, -3.8, 2.2)
cam.rotation_euler = (Vector((0.0, 0.0, 1.35)) - cam.location).to_track_quat("-Z", "Y").to_euler()
sc.camera = cam

ld = bpy.data.lights.new("Sun", "SUN")
ld.energy = 3.5
lo = bpy.data.objects.new("Sun", ld)
sc.collection.objects.link(lo)
lo.rotation_euler = (0.72, 0.18, 0.65)

sc.render.engine = "CYCLES"
sc.cycles.device = "CPU"
sc.cycles.samples = 4
sc.cycles.use_denoising = False
sc.render.resolution_x = 96
sc.render.resolution_y = 96
out_png = os.path.join(OUT_DIR, "v7_foliage_dais_check.png")
sc.render.filepath = out_png
bpy.ops.render.render(write_still=True)

img = bpy.data.images.load(out_png)
px = np.empty(96 * 96 * 4, dtype=np.float32)
img.pixels.foreach_get(px)
rgb = px.reshape(96, 96, 4)[..., :3]

payload = {
    "trunk_v2": trunk_v2_audit,
    "trunk_plain": trunk_plain_audit,
    "v2_base_max_r": round(v2_base_max_r, 4),
    "pl_base_max_r": round(pl_base_max_r, 4),
    "mid_fluting_diff": round(mid_diff, 5),
    "trunk_mat_preset": trunk_mat_preset,
    "canopy_x3d": canopy_x3d_audit,
    "canopy_x3d_meta": {
        "frond_style": str(canopy_x3d.get("frond_style", "")),
        "cluster_count": int(canopy_x3d.get("cluster_count", 0)),
        "card_count": int(canopy_x3d.get("card_count", 0)),
        "overdraw_reduction_pct": float(canopy_x3d.get("overdraw_reduction_pct", 0.0)),
        "mean_radial_alignment": float(canopy_x3d.get("mean_radial_alignment", 0.0)),
        "min_radial_alignment": float(canopy_x3d.get("min_radial_alignment", 0.0)),
        "fvar_ok": fvar_ok,
        "fvar_std": round(fvar_std, 4),
        "tip_brighter_than_base": tip_brighter_than_base,
        "mat_nodes": canopy_mat_nodes,
        "mat_reads_fvar": canopy_mat_reads_fvar,
    },
    "canopy_single": canopy_single_audit,
    "canopy_single_meta": canopy_single_meta,
    "dais_count": len(dais_objs),
    "dais_roles": dais_roles,
    "dais_audits": dais_audits,
    "slab_has_moss_blend": slab_has_moss_blend,
    "slab_has_moss_mask": slab_has_moss_mask,
    "slab_has_jitter": slab_has_jitter,
    "render_exists": os.path.isfile(out_png),
    "render_mean": round(float(rgb.mean()), 4),
    "render_std": round(float(rgb.std()), 4),
}
print("V7_FOLIAGE_RESULT " + json.dumps(payload))
"""


@unittest.skipUnless(BLENDER and os.path.isfile(BLENDER), "Blender 5.2 not found")
class TestV7FoliageV2Blender(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls._tmpdir = tempfile.TemporaryDirectory(prefix="parallax_v7_foliage_")
        driver = os.path.join(cls._tmpdir.name, "_v7_foliage_driver.py")
        with open(driver, "w", encoding="utf-8") as fh:
            fh.write(_BLENDER_DRIVER)
        proc = subprocess.run(
            [
                BLENDER,
                "-b",
                "--factory-startup",
                "--python-exit-code",
                "2",
                "-P",
                driver,
                "--",
                ROOT,
                cls._tmpdir.name,
            ],
            cwd=ROOT,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=180,
        )
        line = next((ln for ln in proc.stdout.splitlines() if ln.startswith("V7_FOLIAGE_RESULT ")), None)
        if line is None:
            raise AssertionError(
                f"Blender v7 foliage test failed (code {proc.returncode}):\n"
                f"STDOUT:\n{proc.stdout[-2000:]}\nSTDERR:\n{proc.stderr[-2000:]}"
            )
        cls.data = json.loads(line[len("V7_FOLIAGE_RESULT ") :])

    @classmethod
    def tearDownClass(cls):
        cls._tmpdir.cleanup()

    def test_fluted_root_flare_bark_skeleton_and_auto_material(self):
        tv2 = self.data["trunk_v2"]
        self.assertTrue(tv2["pass"], tv2["issues"])
        self.assertEqual(tv2["quad_rate"], 1.0)
        self.assertEqual(tv2["ngons"], 0)
        self.assertEqual(tv2["slivers"], 0)
        self.assertEqual(tv2["star_poles"], 0)
        self.assertEqual(tv2["non_manifold_edges"], 0)
        self.assertEqual(tv2["sharp_seam_sync"], 1.0)

        # Root flare widens Z~0 buttress significantly vs root_flare=False
        self.assertGreater(
            self.data["v2_base_max_r"],
            self.data["pl_base_max_r"] * 1.35,
            f"Expected pronounced buttress root flare: {self.data['v2_base_max_r']} vs {self.data['pl_base_max_r']}",
        )
        # Bark fluting measurably displaces upper trunk/branch quad rings
        self.assertGreater(self.data["mid_fluting_diff"], 0.001)
        # Automatic flaky_pine_bark assignment
        self.assertEqual(self.data["trunk_mat_preset"], "flaky_pine_bark")

    def test_crossed_3d_and_single_card_volumetric_canopy(self):
        cx = self.data["canopy_x3d"]
        xm = self.data["canopy_x3d_meta"]
        self.assertTrue(cx["pass"], cx["issues"])
        self.assertEqual(cx["quad_rate"], 1.0)
        self.assertEqual(cx["ngons"], 0)
        self.assertEqual(cx["non_manifold_edges"], 0)
        self.assertEqual(cx["floating_shells"], 0)
        self.assertEqual(xm["frond_style"], "crossed_3d")
        self.assertEqual(xm["card_count"], xm["cluster_count"] * 2)
        self.assertGreaterEqual(xm["overdraw_reduction_pct"], 80.0)
        self.assertGreaterEqual(xm["mean_radial_alignment"], 0.95)
        self.assertTrue(xm["fvar_ok"])
        self.assertGreater(xm["fvar_std"], 0.01)
        self.assertTrue(xm["tip_brighter_than_base"])
        self.assertIn("BSDF_TRANSLUCENT", xm["mat_nodes"])
        self.assertTrue(xm["mat_reads_fvar"])

        # single_card mode remains 100% intact and passes topo_audit
        cs = self.data["canopy_single"]
        sm = self.data["canopy_single_meta"]
        self.assertTrue(cs["pass"], cs["issues"])
        self.assertEqual(cs["ngons"], 0)
        self.assertEqual(sm["frond_style"], "single_card")
        self.assertEqual(sm["card_count"], sm["cluster_count"])
        self.assertGreaterEqual(sm["overdraw_reduction_pct"], 80.0)
        self.assertGreaterEqual(sm["mean_radial_alignment"], 0.95)
        # crossed_3d has strictly richer 3D frond + branchlet geometry than single_card
        self.assertGreater(cx["faces"], cs["faces"] * 2)

    def test_rocky_moss_dais_all_objects_topo_audit_pass(self):
        self.assertGreaterEqual(self.data["dais_count"], 8)
        roles = self.data["dais_roles"]
        self.assertGreaterEqual(roles.count("basalt_slab"), 6)
        self.assertIn("micro_pebbles", roles)
        self.assertIn("fallen_needles", roles)
        self.assertTrue(self.data["slab_has_moss_blend"])
        self.assertTrue(self.data["slab_has_moss_mask"])
        self.assertTrue(self.data["slab_has_jitter"])

        for aud in self.data["dais_audits"]:
            self.assertTrue(aud["pass"], f"{aud['name']} failed topo_audit: {aud['issues']}")
            self.assertEqual(aud["quad_rate"], 1.0, f"{aud['name']} not 100% quads")
            self.assertEqual(aud["ngons"], 0, f"{aud['name']} had n-gons")
            self.assertEqual(aud["slivers"], 0, f"{aud['name']} had slivers")
            self.assertEqual(aud["star_poles"], 0, f"{aud['name']} had star poles")
            self.assertEqual(aud["non_manifold_edges"], 0, f"{aud['name']} had non-manifold edges")
            self.assertEqual(aud["floating_shells"], 0, f"{aud['name']} had floating shells")
            self.assertEqual(aud["sharp_seam_sync"], 1.0, f"{aud['name']} sharp/seam sync < 1.0")

    def test_cycles_render_check(self):
        self.assertTrue(self.data["render_exists"])
        self.assertGreater(self.data["render_mean"], 0.02)
        self.assertGreater(self.data["render_std"], 0.02)


if __name__ == "__main__":
    unittest.main()
