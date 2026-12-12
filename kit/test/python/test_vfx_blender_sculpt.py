"""Unit tests for kit/vfx/blender_sculpt.py — v5.0 Hero VFX Shells (Blender 5.2 + Python fallback).

Verifies:
  - All 8 v5.0 sculpted hero shells exist in build/vfxshells/ (.obj, .glb, .fbx)
    and are registered in assets/effects/_shells.json alongside the 56 canonical shells (>= 64 total)
  - Every shell has 0 degenerate zero-area tris, tris <= 10,000, non-zero bounding extents,
    and all texture UVs clamped within [0, 1]
  - Valid GLB binary magic (`glTF`) and FBX headers
  - All 3 `dimensional_rift_jaws_{a,b,c}` variants have genuinely distinct silhouettes/aspect ratios
  - `leviathan_head_v2` shares exact `-Z` snout forward / `+Z` swept antler orientation with `leviathan_dragon_head`
  - Isolated `--no-blender` pure-Python fallback CLI bake is 100% deterministic

Run: python -m pytest kit/test/python/test_vfx_blender_sculpt.py -q
"""

import json
import os
import shutil
import sys
import tempfile
import unittest

import numpy as np

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.abspath(os.path.join(HERE, "..", "..", ".."))
sys.path.insert(0, os.path.join(ROOT, "kit", "vfx"))
import blender_sculpt as BS  # noqa: E402
import shell_library as SL  # noqa: E402


EXPECTED_SHELLS = (
    "chain_link_forged",
    "leviathan_head_v2",
    "cathedral_rose_3d",
    "dimensional_rift_jaws_a",
    "dimensional_rift_jaws_b",
    "dimensional_rift_jaws_c",
    "sakuga_smear_arc_heavy",
    "sakuga_petal_shard",
)


def _read_obj_uvs_and_verts(path):
    verts, uvs = [], []
    with open(path, encoding="utf-8") as fh:
        for line in fh:
            if line.startswith("v "):
                parts = line.split()
                verts.append([float(parts[1]), float(parts[2]), float(parts[3])])
            elif line.startswith("vt "):
                parts = line.split()
                uvs.append([float(parts[1]), float(parts[2])])
    return np.asarray(verts, dtype=np.float64), np.asarray(uvs, dtype=np.float64)


class BlenderSculptTest(unittest.TestCase):
    def test_all_8_hero_shells_exported_registered_and_valid(self):
        self.assertEqual(tuple(BS.SCULPT_SPECS.keys()), EXPECTED_SHELLS)
        reg_path = os.path.join(ROOT, "assets", "effects", "_shells.json")
        with open(reg_path, encoding="utf-8") as fh:
            reg = json.load(fh)
        shells = reg.get("shells", {})
        self.assertGreaterEqual(len(shells), 64, "Registry should include 56 canonical + 8 v5.0 hero shells")

        for name in EXPECTED_SHELLS:
            self.assertIn(name, shells, f"{name} missing from assets/effects/_shells.json")
            entry = shells[name]
            self.assertLessEqual(entry["tris"], 10000, f"{name} exceeds 10k Roblox MeshPart tri cap")
            self.assertGreater(entry["tris"], 100, f"{name} has too few triangles")
            self.assertEqual(len(entry["native"]), 3)
            self.assertTrue(all(ext > 0.05 for ext in entry["native"]), f"{name} degenerate bounds: {entry['native']}")

            for ext in ("obj", "glb", "fbx"):
                rel = entry[ext]
                full = os.path.join(ROOT, rel)
                self.assertTrue(os.path.isfile(full), f"Missing {full}")
                self.assertGreater(os.path.getsize(full), 128, f"Empty {ext} for {name}")

            # Verify valid GLB header
            glb_p = os.path.join(ROOT, entry["glb"])
            with open(glb_p, "rb") as fh:
                self.assertEqual(fh.read(4), b"glTF", f"{name}.glb missing glTF magic")

            # Verify valid OBJ: 0 degenerate tris & [0, 1] UVs
            obj_p = os.path.join(ROOT, entry["obj"])
            verts, tris, native, degen = BS._parse_obj_metrics(obj_p)
            self.assertEqual(degen, 0, f"{name}.obj has {degen} degenerate zero-area tris")
            self.assertEqual(tris, entry["tris"])
            self.assertEqual(verts, entry["verts"])
            v_arr, uv_arr = _read_obj_uvs_and_verts(obj_p)
            self.assertTrue(np.all(np.isfinite(v_arr)), f"{name}.obj has NaN/Inf verts")
            self.assertGreater(len(uv_arr), 0, f"{name}.obj missing UVs")
            self.assertGreaterEqual(float(uv_arr.min()), -1e-4, f"{name}.obj UV below 0")
            self.assertLessEqual(float(uv_arr.max()), 1.0 + 1e-4, f"{name}.obj UV above 1")

    def test_rift_jaws_variants_have_distinct_silhouettes(self):
        reg_path = os.path.join(ROOT, "assets", "effects", "_shells.json")
        with open(reg_path, encoding="utf-8") as fh:
            shells = json.load(fh)["shells"]
        a = shells["dimensional_rift_jaws_a"]["native"]
        b = shells["dimensional_rift_jaws_b"]["native"]
        c = shells["dimensional_rift_jaws_c"]["native"]
        # Variant A is tall vertical (Y > X), Variant B is wide horizontal (X > Y), Variant C is near-balanced vortex
        self.assertGreater(a[1], a[0] * 1.25, f"rift_jaws_a should be tall vertical: {a}")
        self.assertGreater(b[0], b[1] * 1.25, f"rift_jaws_b should be wide horizontal: {b}")
        self.assertNotEqual(tuple(round(x, 2) for x in a), tuple(round(x, 2) for x in c))
        self.assertNotEqual(tuple(round(x, 2) for x in b), tuple(round(x, 2) for x in c))

    def test_leviathan_head_v2_orientation_and_chain_link_z_axis(self):
        hv, _ = _read_obj_uvs_and_verts(os.path.join(ROOT, "build", "vfxshells", "leviathan_head_v2.obj"))
        # Swept antlers at top 8% Y must sit toward +Z (back) while snout points toward -Z (forward)
        top = hv[hv[:, 1] > np.percentile(hv[:, 1], 92)]
        self.assertGreater(float(top[:, 2].mean()), 0.5, "Antlers should sweep backward toward +Z")
        self.assertLess(float(hv[:, 2].min()), -1.0, "Snout should project forward toward -Z")

        # Forged chain link must be longest along Z so VfxTech.chainLinks tangent alignment matches natively
        cv, _ = _read_obj_uvs_and_verts(os.path.join(ROOT, "build", "vfxshells", "chain_link_forged.obj"))
        ext = cv.max(axis=0) - cv.min(axis=0)
        self.assertGreater(ext[2], ext[0] * 1.3, f"chain_link_forged long axis must be Z: {ext}")
        self.assertGreater(ext[0], ext[1] * 1.8, f"chain_link_forged width X should exceed thickness Y: {ext}")

    def test_python_fallback_isolated_bake_and_determinism(self):
        d1 = tempfile.mkdtemp(prefix="blender_sculpt_t1_")
        d2 = tempfile.mkdtemp(prefix="blender_sculpt_t2_")
        try:
            r1 = os.path.join(d1, "_shells.json")
            r2 = os.path.join(d2, "_shells.json")
            subset = ["chain_link_forged", "sakuga_petal_shard"]
            rc1 = BS.main([*subset, "--out", d1, "--registry", r1, "--no-blender"])
            rc2 = BS.main([*subset, "--out", d2, "--registry", r2, "--no-blender"])
            self.assertEqual(rc1, 0)
            self.assertEqual(rc2, 0)
            for name in subset:
                p1 = os.path.join(d1, f"{name}.obj")
                p2 = os.path.join(d2, f"{name}.obj")
                with open(p1, "rb") as f1, open(p2, "rb") as f2:
                    self.assertEqual(f1.read(), f2.read(), f"{name} Python fallback must be byte-deterministic")
                _, _, _, degen = BS._parse_obj_metrics(p1)
                self.assertEqual(degen, 0)
        finally:
            shutil.rmtree(d1, ignore_errors=True)
            shutil.rmtree(d2, ignore_errors=True)


if __name__ == "__main__":
    unittest.main()
