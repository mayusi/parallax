"""Unit tests for kit/core/export_profiles.py (Phase 7.1)."""

import os
import sys
import unittest

import numpy as np

_KIT_DIR = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", ".."))
_CORE_DIR = os.path.join(_KIT_DIR, "core")
if _CORE_DIR not in sys.path:
    sys.path.insert(0, _CORE_DIR)

import export_profiles as ep  # noqa: E402


class TestExportProfiles(unittest.TestCase):
    def test_list_and_lookup_profiles_and_aliases(self):
        names = ep.list_profiles()
        self.assertEqual(names, ["godot4", "roblox", "unity", "unreal5"])

        self.assertEqual(ep.get_profile().name, "roblox")
        self.assertEqual(ep.get_profile("rbx").name, "roblox")
        self.assertEqual(ep.get_profile("godot").name, "godot4")
        self.assertEqual(ep.get_profile("UE5").name, "unreal5")
        self.assertEqual(ep.get_profile("unity_urp").name, "unity")

        with self.assertRaises(KeyError):
            ep.get_profile("nonexistent_engine")

    def test_engine_conventions_and_scales(self):
        rbx = ep.get_profile("roblox")
        gd = ep.get_profile("godot4")
        ue = ep.get_profile("unreal5")
        uni = ep.get_profile("unity")

        self.assertEqual((rbx.unit_scale, rbx.mm_per_unit, rbx.normal_y), ("studs", 280.0, "+Y"))
        self.assertEqual((gd.unit_scale, gd.mm_per_unit, gd.normal_y, gd.default_format), ("meters", 1000.0, "+Y", "glb"))
        self.assertEqual((ue.unit_scale, ue.mm_per_unit, ue.normal_y, ue.up_axis), ("cm", 10.0, "-Y", "+Z"))
        self.assertEqual((uni.unit_scale, uni.mm_per_unit, uni.normal_y), ("meters", 1000.0, "+Y"))

        self.assertAlmostEqual(ep.scale_factor_between("roblox", "godot4"), 0.28, places=6)
        self.assertAlmostEqual(ep.scale_factor_between("godot4", "unreal5"), 100.0, places=6)
        self.assertTrue(rbx.separate_pbr_maps)
        self.assertIsNone(rbx.orm_packing)
        self.assertEqual(gd.orm_packing, {"R": "ao", "G": "roughness", "B": "metalness"})

    def test_swizzle_normal_y_uint8_and_float(self):
        # uint8 RGBA
        n_u8 = np.zeros((4, 4, 4), dtype=np.uint8)
        n_u8[..., 0] = 128
        n_u8[..., 1] = 200
        n_u8[..., 2] = 255
        n_u8[..., 3] = 255

        dx = ep.swizzle_normal_y(n_u8, from_y="+Y", to_y="-Y")
        self.assertEqual(dx.dtype, np.uint8)
        self.assertTrue(np.all(dx[..., 0] == 128))
        self.assertTrue(np.all(dx[..., 1] == 55))
        self.assertTrue(np.all(dx[..., 2] == 255))
        self.assertTrue(np.all(dx[..., 3] == 255))

        # Round-trip back to +Y
        back = ep.swizzle_normal_y(dx, from_y="-Y", to_y="+Y")
        self.assertTrue(np.array_equal(back, n_u8))

        # No-op when same convention
        same = ep.swizzle_normal_y(n_u8, from_y="+Y", to_y="+Y")
        self.assertTrue(np.array_equal(same, n_u8))

        # Float32 [0, 1]
        n_f = np.array([[[0.5, 0.25, 1.0]]], dtype=np.float32)
        dx_f = ep.swizzle_normal_y(n_f, from_y="+Y", to_y="-Y")
        self.assertAlmostEqual(float(dx_f[0, 0, 1]), 0.75, places=6)
        self.assertAlmostEqual(float(dx_f[0, 0, 0]), 0.5, places=6)

    def test_pack_orm_channels_gltf_and_unity(self):
        ao = np.full((8, 8), 0.9, dtype=np.float32)
        rough = np.full((8, 8), 0.3, dtype=np.float32)
        metal = np.full((8, 8), 0.8, dtype=np.float32)

        orm = ep.pack_orm_channels(ao, rough, metal, profile="godot4")
        self.assertEqual(orm.shape, (8, 8, 3))
        self.assertAlmostEqual(float(orm[0, 0, 0]), 0.9, places=5)
        self.assertAlmostEqual(float(orm[0, 0, 1]), 0.3, places=5)
        self.assertAlmostEqual(float(orm[0, 0, 2]), 0.8, places=5)

        orm_u8 = ep.pack_orm_channels(ao, rough, metal, profile="unreal5", as_uint8=True)
        self.assertEqual(orm_u8.dtype, np.uint8)
        self.assertEqual(tuple(int(x) for x in orm_u8[0, 0]), (230, 76, 204))

        # Unity MaskMap: R=metalness, G=ao, B=detail(1.0), A=smoothness(1-rough=0.7)
        mask = ep.pack_orm_channels(ao, rough, metal, profile="unity")
        self.assertEqual(mask.shape, (8, 8, 4))
        self.assertAlmostEqual(float(mask[0, 0, 0]), 0.8, places=5)
        self.assertAlmostEqual(float(mask[0, 0, 1]), 0.9, places=5)
        self.assertAlmostEqual(float(mask[0, 0, 2]), 1.0, places=5)
        self.assertAlmostEqual(float(mask[0, 0, 3]), 0.7, places=5)

    def test_lod_and_collision_naming(self):
        self.assertEqual(ep.format_lod_name("Crate", 0, "roblox"), "Crate_LOD0")
        self.assertEqual(ep.format_lod_name("Crate", 2, "godot4"), "Crate_LOD2")
        self.assertEqual(ep.format_lod_name("Crate", 4, "unreal5"), "Crate_LOD4")

        self.assertEqual(ep.format_collision_name("Bracket", 0, "unreal5"), "UCX_Bracket_01")
        self.assertEqual(ep.format_collision_name("Bracket", 2, "unreal5"), "UCX_Bracket_03")
        self.assertEqual(ep.format_collision_name("Bracket", 0, "godot4", single=True), "Bracket-col")
        self.assertEqual(ep.format_collision_name("Bracket", 1, "godot4", single=False), "Bracket_02-col")
        self.assertEqual(ep.format_collision_name("Bracket", 0, "roblox", single=True), "Bracket_Col")
        self.assertEqual(ep.format_collision_name("Bracket", 0, "roblox", single=False), "Bracket_Col_01")
        self.assertEqual(ep.format_collision_name("Bracket", 1, "unity", single=False), "Bracket_Col_02")


if __name__ == "__main__":
    if "blender" in os.path.basename(sys.argv[0]).lower():
        res = unittest.main(argv=[sys.argv[0], "-v"], exit=False)
        sys.exit(0 if res.result.wasSuccessful() else 1)
    unittest.main()
