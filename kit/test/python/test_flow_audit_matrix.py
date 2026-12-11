"""Unit and live headless Blender 5.2 tests for kit/test/benchmarks/flow_audit_matrix.py."""

from __future__ import annotations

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

import flow_audit_matrix as FAM  # noqa: E402

try:
    import cad_check  # noqa: E402

    BLENDER = cad_check.blender() or FAM.DEFAULT_BLENDER
except Exception:
    BLENDER = FAM.DEFAULT_BLENDER


def _sample_flow_entry(fid: str, **overrides) -> dict:
    base = {
        "flow_id": fid,
        "title": FAM.FLOW_TITLES[fid],
        "status": "ok",
        "topo_score": 88.0,
        "topo_grade": "A-",
        "craft_score": 78.0,
        "craft_grade": "B",
        "speed_score": 96.0,
        "speed_grade": "A+",
        "overall_score": 84.2,
        "overall_grade": "B+",
        "elapsed_s": 2.1,
        "top_bottleneck": "Single uniform bevel width across mesh",
        "anti_ai_tells": ["Single uniform bevel width across mesh"],
        "modules_probed": ["topo_audit", "craft_audit"],
        "metrics": {"parts": 2, "tris": 420},
    }
    base.update(overrides)
    return base


def _sample_report() -> dict:
    flows = {fid: _sample_flow_entry(fid) for fid in FAM.FLOW_IDS}
    return {
        "schema_version": FAM.SCHEMA_VERSION,
        "blender_version": "5.2.0",
        "unit_scale": "studs",
        "total_elapsed_s": 16.8,
        "scorecard_png": "",
        "summary": {
            "flows_evaluated": len(FAM.FLOW_IDS),
            "avg_topo_score": 88.0,
            "avg_topo_grade": "A-",
            "avg_craft_score": 78.0,
            "avg_craft_grade": "B",
            "avg_speed_score": 96.0,
            "avg_speed_grade": "A+",
            "avg_overall_score": 84.2,
            "avg_overall_grade": "B+",
            "weakest_flow": FAM.FLOW_IDS[0],
            "strongest_flow": FAM.FLOW_IDS[-1],
        },
        "flows": flows,
    }


class TestFlowAuditMatrixPure(unittest.TestCase):
    """Pure-Python tests for CLI parsing, schema validation, grading, and PNG compositor."""

    def test_cli_parse_args_and_blender_separator(self):
        args = FAM.parse_args(
            [
                "-b",
                "--factory-startup",
                "--",
                "--json",
                "out/all_8.json",
                "--render-dir",
                "out/renders",
                "--flows",
                "flow1_design_maquette,flow5_kit_make_auto",
                "--tile-res",
                "256",
                "--unit-scale",
                "meters",
            ]
        )
        self.assertEqual(args.json_path, "out/all_8.json")
        self.assertEqual(args.render_dir, "out/renders")
        self.assertEqual(args.flows, "flow1_design_maquette,flow5_kit_make_auto")
        self.assertEqual(args.tile_res, 256)
        self.assertEqual(args.unit_scale, "meters")

    def test_resolve_flow_list(self):
        self.assertEqual(FAM.resolve_flow_list("all"), list(FAM.FLOW_IDS))
        self.assertEqual(len(FAM.FLOW_IDS), 8)
        self.assertEqual(
            FAM.resolve_flow_list("flow2_cad_retopo, flow6_surfacing_pbr, flow2_cad_retopo"),
            ["flow2_cad_retopo", "flow6_surfacing_pbr"],
        )
        with self.assertRaises(ValueError):
            FAM.resolve_flow_list("flow99_unknown")

    def test_validate_scorecard_schema_valid_and_invalid(self):
        rep = _sample_report()
        ok, errs = FAM.validate_scorecard_schema(rep)
        self.assertTrue(ok, f"Unexpected schema errors: {errs}")
        self.assertEqual(errs, [])

        bad = _sample_report()
        del bad["flows"]["flow5_kit_make_auto"]
        ok2, errs2 = FAM.validate_scorecard_schema(bad)
        self.assertFalse(ok2)
        self.assertTrue(any("flow5_kit_make_auto" in e for e in errs2))

        bad_grade = _sample_report()
        bad_grade["flows"]["flow1_design_maquette"]["craft_grade"] = "SSS"
        ok3, errs3 = FAM.validate_scorecard_schema(bad_grade)
        self.assertFalse(ok3)
        self.assertTrue(any("invalid grade" in e for e in errs3))

    def test_honest_topo_and_speed_scorers(self):
        clean_topo = {
            "passed": True,
            "arity": {"ngons": 0, "ngon_rate": 0.0, "quad_rate": 1.0},
            "quad_share": 1.0,
            "slivers": {"share": 0.0},
            "poles": {"star_pole_rate": 0.0},
            "flat_waste": {"share": 0.01},
            "sharp_seam": {"sync_rate": 1.0},
        }
        broken_topo = {
            "passed": False,
            "arity": {"ngons": 14, "ngon_rate": 0.25, "quad_rate": 0.35},
            "quad_share": 0.35,
            "slivers": {"share": 0.04},
            "poles": {"star_pole_rate": 0.08},
            "flat_waste": {"share": 0.35},
            "sharp_seam": {"sync_rate": 0.50},
        }
        self.assertGreaterEqual(FAM.score_topo_audit(clean_topo), 95.0)
        self.assertLessEqual(FAM.score_topo_audit(broken_topo), 30.0)
        self.assertGreater(FAM.score_speed(1.5), FAM.score_speed(30.0))

    def test_markdown_and_png_scorecard_compositor(self):
        rep = _sample_report()
        md = FAM.format_markdown_scorecard(rep)
        for fid in FAM.FLOW_IDS:
            self.assertIn(fid, md)

        tiles = {
            fid: np.full((120, 120, 4), (72, 84, 102, 255), dtype=np.uint8)
            for fid in FAM.FLOW_IDS
        }
        sheet = FAM.compose_scorecard_sheet_rgba(tiles, rep["flows"], tile_res=120)
        self.assertEqual(sheet.ndim, 3)
        self.assertEqual(sheet.shape[2], 4)
        self.assertGreater(sheet.shape[0], 300)
        self.assertGreater(sheet.shape[1], 500)

        with tempfile.TemporaryDirectory() as td:
            out_png = os.path.join(td, "scorecard_test.png")
            FAM.save_rgba_png(sheet, out_png)
            self.assertTrue(os.path.isfile(out_png))
            with open(out_png, "rb") as fh:
                sig = fh.read(8)
            self.assertEqual(sig, b"\x89PNG\r\n\x1a\n")


class TestFlowAuditMatrixLiveBlender(unittest.TestCase):
    """End-to-end live execution across ALL 8 Parallax 3D workflow flows in headless Blender 5.2."""

    @unittest.skipUnless(os.path.isfile(BLENDER), "Blender 5.2 executable not available")
    def test_live_all_8_flows_execution_and_scorecard(self):
        with tempfile.TemporaryDirectory() as td:
            json_path = os.path.join(td, "all_8_flows_test.json")
            render_dir = os.path.join(td, "renders")
            script_path = os.path.join(BENCH_DIR, "flow_audit_matrix.py")
            proc = subprocess.run(
                [
                    sys.executable,
                    script_path,
                    "--json",
                    json_path,
                    "--render-dir",
                    render_dir,
                    "--tile-res",
                    "160",
                    "--blender",
                    BLENDER,
                ],
                capture_output=True,
                text=True,
                timeout=300,
                check=False,
            )
            self.assertEqual(
                proc.returncode,
                0,
                f"flow_audit_matrix.py failed (rc={proc.returncode}):\nSTDERR:\n{proc.stderr}\nSTDOUT:\n{proc.stdout[-2000:]}",
            )
            self.assertTrue(os.path.isfile(json_path), "JSON scorecard was not written")
            with open(json_path, encoding="utf-8") as fh:
                report = json.load(fh)

            ok, errs = FAM.validate_scorecard_schema(report)
            self.assertTrue(ok, f"Live 8-flow JSON failed schema validation: {errs}")
            self.assertEqual(len(report["flows"]), 8)

            # Every flow must execute cleanly (no unhandled Python crashes)
            for fid, fdata in report["flows"].items():
                self.assertNotEqual(
                    fdata["status"],
                    "error",
                    f"Flow {fid} crashed during live probe: {fdata.get('top_bottleneck')} | {fdata.get('metrics')}",
                )

            # Verify v5.2 Craft Audit v2 bar: Flow 5 (`make.py --no-gen`) produces a real offline Tier 0-1 CPU mesh,
            # Flow 6 uses genuine Dual-UV Trim v3 grounding (UV_Ground + 0 ungrounded), ZERO C/D/F overall grades,
            # and overall 8-flow average hits >= 85.0 (A-)!
            f5 = report["flows"]["flow5_kit_make_auto"]
            self.assertEqual(f5["status"], "ok", f"Flow 5 offline build should succeed cleanly: {f5}")
            self.assertTrue(f5["metrics"].get("produced_mesh_offline"), f"Flow 5 must produce a local mesh offline: {f5}")
            self.assertGreaterEqual(f5["craft_score"], 75.0, f"Flow 5 craft score regressed below B-: {f5}")

            f6 = report["flows"]["flow6_surfacing_pbr"]
            self.assertTrue(f6["metrics"].get("uv1_grounding_ok"), f"Flow 6 must build & bake genuine UV_Ground: {f6}")
            f6_v2 = f6["metrics"].get("craft_v2_diagnostics", {})
            self.assertEqual(f6_v2.get("trim_ungrounded_count", -1), 0, f"Flow 6 has ungrounded trim meshes: {f6_v2}")
            self.assertGreaterEqual(f6_v2.get("uv_distortion_score", 0.0), 92.0, f"Flow 6 UV distortion failed: {f6_v2}")

            for fid, fdata in report["flows"].items():
                self.assertNotIn(
                    fdata["overall_grade"],
                    ("C", "D", "F"),
                    f"Flow {fid} regressed to C/D/F overall grade: {fdata}",
                )

            self.assertGreaterEqual(
                report["summary"]["avg_overall_score"],
                85.0,
                f"8-flow average overall score regressed below 85.0 (A-): {report['summary']}",
            )

            # Verify PNG scorecard exists and is valid non-trivial PNG
            png_path = os.path.join(render_dir, "all_8_flows_baseline_scorecard.png")
            self.assertTrue(os.path.isfile(png_path), "all_8_flows_baseline_scorecard.png not generated")
            self.assertGreater(os.path.getsize(png_path), 10_000)


if __name__ == "__main__":
    unittest.main()
