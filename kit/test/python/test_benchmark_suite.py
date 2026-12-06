"""Unit and headless Blender 5.2 regression tests for the Unified 5-Asset 3D Benchmark Suite."""

import json
import os
import subprocess
import sys
import tempfile
import unittest

import numpy as np

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.abspath(os.path.join(HERE, "..", "..", ".."))
BENCH_DIR = os.path.join(ROOT, "kit", "test", "benchmarks")
TOOLS_DIR = os.path.join(ROOT, "kit", "tools")

for _p in (BENCH_DIR, TOOLS_DIR):
    if _p not in sys.path:
        sys.path.insert(0, _p)

import bench_3d_suite as BS  # noqa: E402

try:
    import cad_check  # noqa: E402

    BLENDER = cad_check.blender() or BS.DEFAULT_BLENDER
except Exception:
    BLENDER = BS.DEFAULT_BLENDER


def _make_sample_asset_metric(name: str, **overrides) -> dict:
    base = {
        "asset": name,
        "profile": "organic" if name in ("organic_symmetric_bust", "rigged_deform_limb") else "hardsurface",
        "before_tris": 2000,
        "after_tris": 600,
        "tri_reduction_pct": 70.0,
        "ngons": 0,
        "sliver_rate": 0.0,
        "quad_ratio": 0.96,
        "flat_waste": 0.02,
        "max_pole_valence": 5,
        "sharp_seam_sync": 1.0,
        "topo_audit_pass": True,
        "elapsed_s": 0.5,
        "modules_used": ["topo_audit", "bake_cage"],
        "audit_issues": [],
        "extra": {},
    }
    base.update(overrides)
    return base


def _make_sample_report(**asset_overrides) -> dict:
    assets = {}
    for name in BS.ASSET_NAMES:
        ov = asset_overrides.get(name, {})
        assets[name] = _make_sample_asset_metric(name, **ov)
    return {
        "schema_version": BS.SCHEMA_VERSION,
        "blender_version": "5.2.2",
        "unit_scale": "studs",
        "available_modules": {m: True for m in BS.TRACKED_MODULES},
        "total_elapsed_s": 2.5,
        "all_passed": all(a["topo_audit_pass"] for a in assets.values()),
        "assets": assets,
        "contact_sheet": "",
    }


class TestBenchmarkSuitePure(unittest.TestCase):
    """Fast pure-Python tests (zero Blender dependency) for CLI, schema, thresholds, and compositor."""

    def test_cli_parse_args_and_blender_separator(self):
        args = BS.parse_args(
            [
                "-b",
                "--factory-startup",
                "--",
                "--json",
                "out/bench.json",
                "--render-dir",
                "out/renders",
                "--assets",
                "cad_machined_bracket,rigged_deform_limb",
                "--unit-scale",
                "meters",
                "--tile-res",
                "320",
                "--parity",
            ]
        )
        self.assertEqual(args.json_path, "out/bench.json")
        self.assertEqual(args.render_dir, "out/renders")
        self.assertEqual(args.assets, "cad_machined_bracket,rigged_deform_limb")
        self.assertEqual(args.unit_scale, "meters")
        self.assertEqual(args.tile_res, 320)
        self.assertTrue(args.parity)

    def test_resolve_asset_list(self):
        self.assertEqual(BS.resolve_asset_list("all"), list(BS.ASSET_NAMES))
        self.assertEqual(
            BS.resolve_asset_list("cad_machined_bracket, organic_symmetric_bust, cad_machined_bracket"),
            ["cad_machined_bracket", "organic_symmetric_bust"],
        )
        with self.assertRaises(ValueError):
            BS.resolve_asset_list("nonexistent_asset")

    def test_validate_report_schema_valid_and_invalid(self):
        good = _make_sample_report()
        ok, errs = BS.validate_report_schema(good)
        self.assertTrue(ok, f"Unexpected schema errors: {errs}")
        self.assertEqual(errs, [])

        bad_missing_asset = _make_sample_report()
        del bad_missing_asset["assets"]["curved_armor_shell"]
        ok2, errs2 = BS.validate_report_schema(bad_missing_asset)
        self.assertFalse(ok2)
        self.assertTrue(any("curved_armor_shell" in e for e in errs2))

        bad_metric = _make_sample_report(cad_machined_bracket={"sliver_rate": 1.5, "ngons": -1})
        ok3, errs3 = BS.validate_report_schema(bad_metric)
        self.assertFalse(ok3)
        self.assertTrue(any("sliver_rate" in e for e in errs3))
        self.assertTrue(any("ngons" in e for e in errs3))

    def test_evaluate_regression_thresholds(self):
        good = _make_sample_report()
        reg = BS.evaluate_regression(good)
        self.assertTrue(reg["ok"], f"Expected clean pass: {reg}")

        bad = _make_sample_report(
            cad_machined_bracket={"ngons": 4, "sharp_seam_sync": 0.50},
            rigged_deform_limb={"quad_ratio": 0.60},
        )
        reg_bad = BS.evaluate_regression(bad)
        self.assertFalse(reg_bad["ok"])
        self.assertFalse(reg_bad["assets"]["cad_machined_bracket"]["ok"])
        self.assertFalse(reg_bad["assets"]["rigged_deform_limb"]["ok"])
        self.assertTrue(reg_bad["assets"]["organic_symmetric_bust"]["ok"])

    def test_format_markdown_table(self):
        rep = _make_sample_report()
        md = BS.format_markdown_table(rep)
        for name in BS.ASSET_NAMES:
            self.assertIn(f"`{name}`", md)
        self.assertIn("| Asset |", md)

    def test_contact_sheet_compositor_and_png_write(self):
        tile_res = 64
        tiles = {}
        for idx, name in enumerate(BS.ASSET_NAMES):
            wf = np.full((tile_res, tile_res, 4), (60 + idx * 15, 70, 85, 255), dtype=np.uint8)
            sh = np.full((tile_res, tile_res, 4), (110 + idx * 15, 115, 125, 255), dtype=np.uint8)
            tiles[name] = {"wireframe": wf, "shaded": sh}
        rep = _make_sample_report()
        sheet = BS.compose_contact_sheet_rgba(tiles, rep["assets"], tile_res=tile_res)
        self.assertEqual(sheet.ndim, 3)
        self.assertEqual(sheet.shape[2], 4)
        self.assertGreater(sheet.shape[1], 5 * tile_res)
        self.assertGreater(sheet.shape[0], 2 * tile_res)

        with tempfile.TemporaryDirectory() as td:
            out_png = os.path.join(td, "benchmark_5asset_sheet.png")
            BS.save_rgba_png(sheet, out_png)
            self.assertTrue(os.path.isfile(out_png))
            with open(out_png, "rb") as fh:
                hdr = fh.read(8)
            self.assertEqual(hdr, b"\x89PNG\r\n\x1a\n")


@unittest.skipUnless(BLENDER and os.path.isfile(BLENDER), "Blender 5.2 not found")
class TestBenchmarkSuiteBlender(unittest.TestCase):
    """End-to-end headless Blender 5.2 verification of all 5 synthetic benchmark assets."""

    @classmethod
    def setUpClass(cls):
        cls._tmpdir = tempfile.TemporaryDirectory(prefix="parallax_bench_test_")
        cls.out_dir = cls._tmpdir.name
        cls.json_path = os.path.join(cls.out_dir, "bench_metrics.json")
        cls.sheet_path = os.path.join(cls.out_dir, "benchmark_5asset_sheet.png")

        script_path = os.path.join(BENCH_DIR, "bench_3d_suite.py")
        proc = subprocess.run(
            [
                BLENDER,
                "--background",
                "--factory-startup",
                "--python-exit-code",
                "2",
                "--python",
                script_path,
                "--",
                "--json",
                cls.json_path,
                "--render-dir",
                cls.out_dir,
                "--tile-res",
                "256",
            ],
            capture_output=True,
            text=True,
            timeout=300,
        )
        cls.proc = proc
        if proc.returncode != 0:
            raise AssertionError(
                f"bench_3d_suite.py failed (rc={proc.returncode}):\nSTDOUT:\n{proc.stdout[-2500:]}\nSTDERR:\n{proc.stderr[-2500:]}"
            )
        with open(cls.json_path, encoding="utf-8") as fh:
            cls.report = json.load(fh)

    @classmethod
    def tearDownClass(cls):
        cls._tmpdir.cleanup()

    def test_json_schema_and_contact_sheet_png(self):
        ok, errs = BS.validate_report_schema(self.report)
        self.assertTrue(ok, f"Schema validation failed: {errs}")
        self.assertTrue(os.path.isfile(self.sheet_path), "benchmark_5asset_sheet.png was not generated")
        self.assertGreater(os.path.getsize(self.sheet_path), 10_000, "contact sheet PNG is unexpectedly tiny")
        with open(self.sheet_path, "rb") as fh:
            self.assertEqual(fh.read(8), b"\x89PNG\r\n\x1a\n")

    def test_all_five_assets_baseline_assertions(self):
        assets = self.report["assets"]
        for name in BS.ASSET_NAMES:
            with self.subTest(asset=name):
                m = assets[name]
                self.assertGreater(m["before_tris"], 0)
                self.assertGreater(m["after_tris"], 0)
                self.assertLess(m["after_tris"], m["before_tris"], f"{name} did not reduce triangles")
                self.assertEqual(m["ngons"], 0, f"{name} has {m['ngons']} n-gon(s)")
                self.assertLessEqual(m["sliver_rate"], 0.01, f"{name} sliver_rate too high: {m['sliver_rate']}")
                self.assertGreaterEqual(m["sharp_seam_sync"], 0.99, f"{name} sharp/seam sync below 0.99")
                max_waste = 0.25 if name in ("cad_machined_bracket", "electronics_mini_pcb") else 0.15
                self.assertLessEqual(m["flat_waste"], max_waste, f"{name} flat_waste too high: {m['flat_waste']}")
                min_quad = 0.85 if name in ("organic_symmetric_bust", "rigged_deform_limb") else 0.70
                self.assertGreaterEqual(m["quad_ratio"], min_quad, f"{name} quad_ratio too low: {m['quad_ratio']}")
        self.assertTrue(self.report["regression"]["ok"], f"Regression check failed: {self.report['regression']}")

    def test_organic_bust_symmetry_and_cage_bake(self):
        m = self.report["assets"]["organic_symmetric_bust"]
        self.assertTrue(m["topo_audit_pass"], f"Organic bust failed topo_audit: {m['audit_issues']}")
        self.assertTrue(m["extra"].get("symmetric"), "Organic bust symmetry was not preserved")
        cage = m["extra"].get("bake_cage", {})
        self.assertEqual(cage.get("self_intersections"), 0, f"Bake cage has self-intersections: {cage}")
        self.assertTrue(cage.get("normal_bake_ok"), f"Baked normal map failed validation: {cage}")

    def test_rigged_limb_deform_and_120_bend(self):
        m = self.report["assets"]["rigged_deform_limb"]
        self.assertTrue(m["topo_audit_pass"], f"Rigged limb failed topo_audit: {m['audit_issues']}")
        self.assertGreaterEqual(m["quad_ratio"], 0.95)
        bend = m["extra"].get("bend_120", {})
        bend_ok = bool(bend.get("ok") or bend.get("pass") or bend.get("passed"))
        self.assertTrue(bend_ok, f"120-deg bend verification failed: {bend}")


if __name__ == "__main__":
    unittest.main(verbosity=2)
