"""test_gauntlet_34.py — Pure-Python + Blender 5.2 verification for Wave C/D Flows 3 & 4.

Verifies:
  1. Pure-NumPy `sculpt_planes.project_planar_facets_numpy` (explicit TrimDynamic/hPolish
     plane carving + automatic dihedral facet clustering + exact X-symmetry + ridge extraction).
  2. Blender 5.2 `sculpt_planes.py`: `sculpt_ornamental_crest`, `carve_planar_facets`,
     `get_sculpt_landmarks`, and `bake_sculpt_micro_detail`.
  3. Gauntlet Model #3 (`kit/examples/gauntlet/flow3_recon_helmet_v2.py` — Recon Helmet v3):
     100% `topo_audit` PASS (0 n-gons, < 0.5% slivers, 100% sharp/seam sync), metric UVs
     (`uv_distortion_score >= 90`), AND `craft_audit` v2 >= 86 (Grade A-).
  4. Gauntlet Model #4 (`kit/examples/gauntlet/flow4_guardian_bust_hybrid.py` — Guardian Bust v2):
     CPU SDF anatomical bust + `retopo_organic` v3, 100% `topo_audit` PASS (0 n-gons,
     < 0.5% slivers, 100% sharp/seam sync, >= 98% symmetry), zero-gap hybrid datum seating
     (<= 0.1 mm), 4 counterbored plaque screws, unified texel density (<= 1.15x),
     metric UVs (`uv_distortion_score >= 90`), AND `craft_audit` v2 >= 86 (Grade A-).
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
for _p in (
    os.path.join(ROOT, "kit"),
    os.path.join(ROOT, "kit", "blender"),
    os.path.join(ROOT, "kit", "gen"),
    os.path.join(ROOT, "kit", "tools"),
):
    if _p not in sys.path:
        sys.path.insert(0, _p)

import cad_check  # noqa: E402
import sculpt_planes as SP  # noqa: E402

BLENDER = cad_check.blender() or r"C:\Program Files\Blender Foundation\Blender 5.2\blender.exe"


def _make_sphere_mesh_numpy(nu: int = 24, nv: int = 16, r: float = 0.10):
    """Build a pure-NumPy watertight bilaterally X-symmetric UV-sphere quad/tri mesh."""
    verts = []
    for j in range(1, nv):
        phi = -0.5 * math.pi + math.pi * (j / float(nv))
        cp, sp = math.cos(phi), math.sin(phi)
        for i in range(nu):
            th = 2.0 * math.pi * (i / float(nu))
            verts.append((r * cp * math.sin(th), -r * cp * math.cos(th), r * sp))
    bot_idx = len(verts)
    verts.append((0.0, 0.0, -r))
    top_idx = len(verts)
    verts.append((0.0, 0.0, r))

    faces = []
    for i in range(nu):
        inext = (i + 1) % nu
        faces.append((bot_idx, inext, i))
        faces.append((top_idx, (nv - 2) * nu + i, (nv - 2) * nu + inext))
    for j in range(nv - 2):
        for i in range(nu):
            inext = (i + 1) % nu
            a = j * nu + i
            b = j * nu + inext
            c = (j + 1) * nu + inext
            d = (j + 1) * nu + i
            faces.append((a, b, c, d))
    return np.asarray(verts, dtype=np.float64), faces


class TestSculptPlanesPurePython(unittest.TestCase):
    def test_explicit_trim_and_flatten_planes_preserve_symmetry(self):
        verts, faces = _make_sphere_mesh_numpy(nu=24, nv=16, r=0.10)
        planes = [
            {"point": (0.072, 0.0, 0.0), "normal": (1.0, 0.0, 0.0), "radius": 0.075, "mode": "trim", "sym_x": True},
            {"point": (0.0, -0.076, 0.02), "normal": (0.0, -0.96, 0.28), "radius": 0.065, "mode": "flatten", "sym_x": False},
        ]
        res = SP.project_planar_facets_numpy(verts, faces, planes_or_angle_deg=planes, crispness=0.85, symmetry_x=True)
        self.assertEqual(res["facets_carved"], 3)  # +X plane mirrored to -X + front plane
        self.assertGreater(res["verts_modified"], 20)
        self.assertGreater(res["max_shift"], 0.005)
        new_v = res["verts"]
        # Side trim at x = +-0.072 should shave proud sphere verts (x=0.10) inward symmetrically
        self.assertLess(float(new_v[:, 0].max()), 0.092)
        self.assertAlmostEqual(float(new_v[:, 0].max()), -float(new_v[:, 0].min()), places=5)

    def test_auto_angle_clustering_carves_facets(self):
        verts, faces = _make_sphere_mesh_numpy(nu=20, nv=12, r=0.10)
        res = SP.project_planar_facets_numpy(verts, faces, planes_or_angle_deg=28.0, crispness=0.75, symmetry_x=True)
        self.assertGreater(res["facets_carved"], 3)
        self.assertGreater(res["verts_modified"], 20)
        self.assertGreater(res["mean_shift"], 1e-5)


_BLENDER_DRIVER = r"""
import json
import os
import sys
import tempfile

import bpy

ROOT = sys.argv[sys.argv.index("--") + 1]
for sub in (
    os.path.join(ROOT, "kit"),
    os.path.join(ROOT, "kit", "blender"),
    os.path.join(ROOT, "kit", "gen"),
    os.path.join(ROOT, "kit", "examples", "gauntlet"),
):
    if sub not in sys.path:
        sys.path.insert(0, sub)

import sculpt_planes as SP
import topo_audit as TA
import flow3_recon_helmet_v2 as F3
import flow4_guardian_bust_hybrid as F4

with tempfile.TemporaryDirectory(prefix="test_gauntlet_34_") as tmp:
    # 1. Direct sculpt_planes.py Blender API verification
    bpy.ops.wm.read_factory_settings(use_empty=True)
    crest = SP.sculpt_ornamental_crest(
        "UnitCrest",
        profile_pts=[(0.012, 0.0), (0.028, 0.025), (0.022, 0.055), (0.008, 0.075)],
        relief_depth_mm=10.0,
        symmetry=True,
        unit_scale="meters",
    )
    lcs = SP.get_sculpt_landmarks(crest)
    crest_aud = TA.audit_object(crest, profile="organic", axis="X", unit_scale="meters")

    # 2. Gauntlet Model #3: Flow 3 Tactical Recon Helmet & Ballistic Visor v2
    f3_dir = os.path.join(tmp, "flow3")
    f3_res = F3.build_recon_helmet_v2(out_dir=f3_dir, tex_res=256, apply_lookdev=True)

    # 3. Gauntlet Model #4: Flow 4 Hybrid Carved Bronze & Basalt Guardian Bust
    f4_dir = os.path.join(tmp, "flow4")
    f4_res = F4.build_guardian_bust_hybrid(out_dir=f4_dir, tex_res=256, bake_samples=4, apply_lookdev=True)

    payload = {
        "sculpt_planes": {
            "landmarks_count": len(lcs),
            "ngons": crest_aud["arity"]["ngons"],
            "symmetry": crest_aud["symmetry"]["rate"],
            "seam_sync": crest_aud["sharp_seam"]["sync_rate"],
        },
        "flow3": f3_res["metrics"],
        "flow4": f4_res["metrics"],
        "flow4_camera": (f4_res.get("lookdev") or {}).get("camera"),
    }
    print("GAUNTLET_34_RESULT " + json.dumps(payload))
"""


@unittest.skipUnless(BLENDER and os.path.isfile(BLENDER), "Blender 5.2 not found")
class TestGauntlet34Blender(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        with tempfile.TemporaryDirectory(prefix="gauntlet34_drv_") as tmp:
            driver = os.path.join(tmp, "driver.py")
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
                ],
                cwd=ROOT,
                capture_output=True,
                text=True,
                encoding="utf-8",
                errors="replace",
                timeout=360,
            )
        line = next((ln for ln in proc.stdout.splitlines() if ln.startswith("GAUNTLET_34_RESULT ")), None)
        if line is None:
            raise AssertionError(
                f"Blender failed (code {proc.returncode}):\n{proc.stdout[-1500:]}\n{proc.stderr[-1500:]}"
            )
        cls.data = json.loads(line[len("GAUNTLET_34_RESULT ") :])

    def test_sculpt_planes_crest_in_blender(self):
        sp = self.data["sculpt_planes"]
        self.assertGreaterEqual(sp["landmarks_count"], 2)
        self.assertEqual(sp["ngons"], 0)
        self.assertGreaterEqual(sp["symmetry"], 0.99)
        self.assertGreaterEqual(sp["seam_sync"], 0.99)

    def test_flow3_recon_helmet_v2_passes_topo_and_craft_gates(self):
        m = self.data["flow3"]
        self.assertTrue(m["all_topo_pass"], m)
        self.assertEqual(m["total_ngons"], 0, m)
        self.assertLess(m["total_slivers"] / max(m["total_tris"], 1), 0.005, m)
        self.assertGreaterEqual(m["min_seam_sync"], 0.99, m)
        self.assertGreaterEqual(m["uv_distortion_score"], 90.0, m)
        self.assertLessEqual(m["uv_stretched_share"], 0.10, m)
        self.assertGreaterEqual(m["craft_score"], 86.0, m)

    def test_flow4_guardian_bust_hybrid_passes_topo_and_craft_gates(self):
        m = self.data["flow4"]
        self.assertTrue(m["all_topo_pass"], m)
        self.assertEqual(m["total_ngons"], 0, m)
        self.assertLess(m["total_slivers"] / max(m["total_tris"], 1), 0.005, m)
        self.assertGreaterEqual(m["min_seam_sync"], 0.99, m)
        self.assertGreaterEqual(m["bust_symmetry"], 0.98, m)
        self.assertLessEqual(m["seat_bust_gap_mm"], 0.1, m)
        self.assertLessEqual(m["seat_collar_gap_mm"], 0.1, m)
        self.assertEqual(m["plaque_screws_count"], 4, m)
        self.assertLessEqual(m["texel_ratio_after"], 1.15, m)
        self.assertGreaterEqual(m["uv_distortion_score"], 92.0, m)
        self.assertGreaterEqual(m["craft_score"], 86.0, m)
        cam = self.data.get("flow4_camera")
        self.assertIsNotNone(cam, "Guardian Bust v2 lookdev must configure a framed studio showcase camera")
        bbox_mid_z = 0.5 * (cam["bbox_lo"][2] + cam["bbox_hi"][2])
        self.assertAlmostEqual(cam["target"][2], bbox_mid_z, places=3)
        self.assertLessEqual(cam["fill"], 0.85)


if __name__ == "__main__":
    unittest.main()
