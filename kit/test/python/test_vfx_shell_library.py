"""Unit tests for kit/vfx/shell_library.py static MeshPart shell generator."""

import json
import os
import sys
import tempfile
import unittest
from unittest import mock

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.abspath(os.path.join(HERE, "..", "..", ".."))
sys.path.insert(0, os.path.join(HERE, "..", "..", "vfx"))
import shell_library as SL  # noqa: E402


EXPECTED_SHELLS = (
    "slash_crescent",
    "slash_double_arc",
    "slash_thrust_lance",
    "beam_cone",
    "beam_cylinder_ribbed",
    "shockwave_ring",
    "shockwave_dome",
    "shockwave_torus",
    "vortex_spiral",
    "lightning_bolt",
    "aura_crown",
    "ground_crack_disc",
    "ground_crater_bowl",
    "impact_starburst",
    "energy_sphere_layered",
    "wind_ribbon_wrap",
)


class TestShellLibrary(unittest.TestCase):
    def test_build_and_verify_all_16_canonical_shells(self):
        self.assertEqual(len(EXPECTED_SHELLS), 16)
        self.assertEqual(tuple(SL.SHELL_DEFS.keys()), EXPECTED_SHELLS)
        with tempfile.TemporaryDirectory() as tmp:
            out_dir = os.path.join(tmp, "shells")
            reg_path = os.path.join(tmp, "_shells.json")
            res = SL.build_shells(out_dir=out_dir, registry_path=reg_path)
            self.assertEqual(res["status"], "pass", res)
            self.assertEqual(len(res["shells"]), 16)

            ver = SL.verify_registry(registry_path=reg_path)
            self.assertEqual(ver["status"], "pass", ver)

            with open(reg_path, encoding="utf-8") as fh:
                manifest = json.load(fh)
            for name in EXPECTED_SHELLS:
                entry = manifest["shells"][name]
                self.assertTrue(entry["doubleSided"])
                self.assertGreater(entry["tris"], 0)
                self.assertLessEqual(entry["tris"], 10000)
                self.assertEqual(len(entry["native"]), 3)
                self.assertTrue(all(d > 0 for d in entry["native"]))
                self.assertTrue(os.path.isfile(entry["file"]))
                # Parse OBJ to validate vertex/UV bounds and triangle indices
                verts, uvs, faces = 0, [], 0
                with open(entry["file"], encoding="utf-8") as obj:
                    for line in obj:
                        if line.startswith("v "):
                            verts += 1
                        elif line.startswith("vt "):
                            _, su, sv = line.split()
                            u, v = float(su), float(sv)
                            self.assertGreaterEqual(u, 0.0)
                            self.assertLessEqual(u, 1.0)
                            self.assertGreaterEqual(v, 0.0)
                            self.assertLessEqual(v, 1.0)
                            uvs.append((u, v))
                        elif line.startswith("f "):
                            faces += 1
                self.assertEqual(verts, entry["verts"])
                self.assertEqual(len(uvs), verts)
                self.assertEqual(faces, entry["tris"])

    def test_unknown_shell_fails_cleanly(self):
        with tempfile.TemporaryDirectory() as tmp:
            res = SL.build_shells(["nonexistent_shell"], out_dir=tmp, registry_path=os.path.join(tmp, "_shells.json"))
            self.assertEqual(res["status"], "fail")

    def test_blender_fbx_flag_graceful_without_blender_and_records_fbx_when_present(self):
        with tempfile.TemporaryDirectory() as tmp:
            out_dir = os.path.join(tmp, "shells")
            reg_path = os.path.join(tmp, "_shells.json")
            with mock.patch.object(SL, "find_blender", return_value=None):
                res = SL.build_shells(["slash_crescent"], out_dir=out_dir, registry_path=reg_path, use_blender=True)
                self.assertEqual(res["status"], "pass")
                self.assertEqual(res["fbx_exported"], [])
                self.assertTrue(any("blender not found" in w for w in res["warnings"]))

            def fake_export(obj_p, fbx_p, blender_exe=None):
                with open(fbx_p, "wb") as fh:
                    fh.write(b"Kaydara FBX Binary  \x00")
                return True, fbx_p

            with mock.patch.object(SL, "find_blender", return_value="/fake/blender"), mock.patch.object(
                SL, "export_fbx_via_blender", side_effect=fake_export
            ):
                res2 = SL.build_shells(["slash_crescent"], out_dir=out_dir, registry_path=reg_path, use_blender=True)
                self.assertEqual(res2["status"], "pass")
                self.assertEqual(len(res2["fbx_exported"]), 1)
                self.assertTrue(os.path.isfile(res2["fbx_exported"][0]))
                with open(reg_path, encoding="utf-8") as fh:
                    manifest = json.load(fh)
                self.assertEqual(manifest["shells"]["slash_crescent"]["fbx"], res2["fbx_exported"][0])

    def test_repo_registry_contains_all_16_verified_shells(self):
        reg_path = os.path.join(ROOT, "assets", "effects", "_shells.json")
        self.assertTrue(os.path.isfile(reg_path))
        with open(reg_path, encoding="utf-8") as fh:
            manifest = json.load(fh)
        for name in EXPECTED_SHELLS:
            self.assertIn(name, manifest["shells"])


if __name__ == "__main__":
    unittest.main()
