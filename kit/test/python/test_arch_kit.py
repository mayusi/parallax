"""test_arch_kit.py — Tests for data-driven style packs, procedural PBR trim sheets,
modular architectural pieces, R6/R15 doorway clearances, facade assembly, and OBJ export.
"""

import importlib.util
import os
import tempfile
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
ARCH_PATH = os.path.join(HERE, "..", "..", "world", "arch_kit.py")

_spec = importlib.util.spec_from_file_location("kit_world_arch_kit_test", ARCH_PATH)
AK = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(AK)

EXPECTED_STYLES = {
    "medieval_stone",
    "japanese_timber",
    "cyberpunk_concrete",
    "modern_urban",
    "desert_sandstone",
    "scifi_industrial",
}


class StylePackAndTrimTests(unittest.TestCase):
    def test_all_six_builtin_styles_discoverable_and_valid(self):
        styles = set(AK.list_styles())
        self.assertTrue(EXPECTED_STYLES.issubset(styles))
        for name in sorted(EXPECTED_STYLES):
            pack = AK.load_style(name)
            self.assertEqual(AK.validate_style(pack), [])
            self.assertGreaterEqual(pack["door"]["width"], 4.5)
            self.assertGreaterEqual(pack["door"]["height"], 8.5)

    def test_compile_trim_sheets_writes_valid_pngs_under_budget(self):
        with tempfile.TemporaryDirectory() as td:
            for name in ("japanese_timber", "cyberpunk_concrete", "desert_sandstone"):
                sub = os.path.join(td, name)
                res = AK.compile_trim_sheets(name, out_dir=sub, size=256)
                self.assertEqual(res["style"], name)
                self.assertLessEqual(res["map_count"], 6)
                self.assertEqual(set(res["sheets"].keys()), {"primary", "secondary"})
                for skey, sdata in res["sheets"].items():
                    self.assertEqual(sdata["color"].shape, (256, 256, 3))
                    self.assertEqual(sdata["normal"].shape, (256, 256, 3))
                    self.assertEqual(sdata["roughness"].shape, (256, 256))
                    for mname, path in sdata["paths"].items():
                        self.assertTrue(os.path.isfile(path), (name, skey, mname))
                        with open(path, "rb") as fh:
                            self.assertEqual(fh.read(8), b"\x89PNG\r\n\x1a\n")

    def test_build_kit_modules_and_facade_and_obj_export(self):
        with tempfile.TemporaryDirectory() as td:
            for name in sorted(EXPECTED_STYLES):
                kit = AK.build_kit(name, sheet_px=1024)
                self.assertGreaterEqual(len(kit["modules"]), 10)
                portal = kit["modules"]["portal_8"]
                self.assertGreaterEqual(portal["aperture"]["width"], 4.5)
                self.assertGreaterEqual(portal["aperture"]["height"], 8.5)

                for mname, mod in kit["modules"].items():
                    self.assertLess(mod["tri_count"], AK.MAX_TRIS, (name, mname))
                    self.assertGreater(mod["tri_count"], 0, (name, mname))
                    self.assertTrue(35.0 <= mod["px_per_stud"] <= 70.0)
                    for part in mod["parts"]:
                        for _, v_uv in part["uvs"]:
                            self.assertTrue(0.0 <= v_uv <= 1.0, (name, mname, v_uv))

                facade = AK.assemble_facade(name, width_bays=5, floors=3, seed=2)
                self.assertEqual(facade["floors"], 3)
                mods_placed = [inst["module"] for inst in facade["instances"]]
                self.assertIn("portal_8", mods_placed)
                self.assertIn("plinth_4", mods_placed)
                self.assertIn("cornice_4", mods_placed)

            # OBJ export smoke
            obj_out = os.path.join(td, "portal.obj")
            AK.export_obj(AK.build_kit("scifi_industrial")["modules"]["portal_8"], obj_out)
            with open(obj_out, encoding="utf-8") as fh:
                txt = fh.read()
            self.assertIn("v ", txt)
            self.assertIn("vt ", txt)
            self.assertIn("f ", txt)


if __name__ == "__main__":
    unittest.main()
