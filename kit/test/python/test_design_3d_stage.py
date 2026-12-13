"""test_design_3d_stage.py — Pure-Python + Blender 5.2 tests for `kit/tools/design.py` Phase 4.2 & 4.4.

Covers:
  - 3D Multi-View Silhouette & Massing Coherence Review (`review_3d_silhouette_coherence`)
  - Depth/Normal-conditioned paint job manifest prep (`prepare_conditioned_paint_jobs`)
    for both local Tier 0-1 CPU and optional Colab MCP offload
  - Auto-generated runnable starter build script skeleton (`generate_starter_build_script`)
  - End-to-end `run_maquette_stage` + `kit design maquette` CLI (pure-Python and Blender 5.2)
"""

import json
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
    os.path.join(ROOT, "kit", "tools"),
    os.path.join(ROOT, "kit", "gen"),
):
    if _p not in sys.path:
        sys.path.insert(0, _p)

import design as D  # noqa: E402
import design_decompose as DD  # noqa: E402
import maquette as MQ  # noqa: E402

BLENDER = os.environ.get("BLENDER") or r"C:\Program Files\Blender Foundation\Blender 5.2\blender.exe"


def _make_clean_silhouette(h=256, w=256, bw=110, bh=150):
    """Create a bold, readable synthetic multi-scale silhouette (primary body + secondary wings + tertiary fin)."""
    m = np.zeros((h, w), dtype=bool)
    cy, cx = h // 2, w // 2
    # Primary body
    m[cy - bh // 2:cy + bh // 2, cx - bw // 2:cx + bw // 2] = True
    # Secondary side pods
    m[cy - bh // 6:cy + bh // 6, cx - bw // 2 - 22:cx + bw // 2 + 22] = True
    # Tertiary top crest
    m[cy - bh // 2 - 14:cy - bh // 2, cx - 12:cx + 12] = True
    return m


def _make_noisy_spiky_silhouette(h=256, w=256):
    """Create a fragile 2px-thin lattice silhouette that breaks down at 32px thumbnail scale."""
    m = np.zeros((h, w), dtype=bool)
    m[40:216:8, 40:216] = True
    m[40:216, 40:216:8] = True
    return m


class TestDesign3DSilhouetteReview(unittest.TestCase):
    def test_clean_5view_silhouette_passes(self):
        views = {
            "front": _make_clean_silhouette(bw=104, bh=152),
            "side": _make_clean_silhouette(bw=120, bh=152),
            "top": _make_clean_silhouette(bw=104, bh=120),
            "back": _make_clean_silhouette(bw=104, bh=152),
            "3-4": _make_clean_silhouette(bw=116, bh=148),
        }
        spec = MQ.sample_maquette_spec("test_recon_prop")
        pg = DD.decompose_maquette_spec(spec)
        rep = D.review_3d_silhouette_coherence(views, part_graph=pg)

        self.assertTrue(rep["pass"], rep)
        self.assertGreaterEqual(rep["min_readability_32px"], 0.80)
        self.assertGreaterEqual(rep["overall_score"], 0.80)
        self.assertTrue(rep["massing_balance"]["balanced"])
        self.assertIn("part_volume_hierarchy", rep["massing_balance"])
        self.assertGreaterEqual(rep["rest_area_ratio"], 0.45)
        self.assertIn("three_quarter", rep["views"])
        self.assertAlmostEqual(rep["coherence"]["front_side_height_err_ratio"], 0.0, places=3)
        self.assertAlmostEqual(rep["coherence"]["front_top_width_err_ratio"], 0.0, places=3)

    def test_noisy_thin_silhouette_fails_readability(self):
        views = {
            "front": _make_noisy_spiky_silhouette(),
            "side": _make_noisy_spiky_silhouette(),
        }
        rep = D.review_3d_silhouette_coherence(views)
        self.assertFalse(rep["pass"])
        self.assertLess(rep["min_readability_32px"], 0.75)
        self.assertTrue(any("readability" in i for i in rep["issues"]))

    def test_cross_view_height_mismatch_flagged(self):
        views = {
            "front": _make_clean_silhouette(bw=100, bh=160),
            "side": _make_clean_silhouette(bw=100, bh=96),
            "top": _make_clean_silhouette(bw=100, bh=100),
        }
        rep = D.review_3d_silhouette_coherence(views)
        self.assertFalse(rep["pass"])
        self.assertGreater(rep["coherence"]["front_side_height_err_ratio"], 0.25)
        self.assertTrue(any("height mismatch" in i for i in rep["issues"]))


class TestDesignPaintJobsAndStarterCodegen(unittest.TestCase):
    def test_prepare_conditioned_paint_jobs_local_cpu_and_colab(self):
        with tempfile.TemporaryDirectory() as tmp:
            # Create lightweight dummy conditioning maps
            dummy_paths = {}
            for v in ("front", "side", "top", "back", "three_quarter"):
                dummy_paths[v] = {}
                for kind in ("beauty", "depth", "normal", "silhouette"):
                    p = os.path.join(tmp, f"{v}_{kind}.png")
                    with open(p, "wb") as fh:
                        fh.write(b"\x89PNG\r\n\x1a\n" + f"{v}_{kind}".encode("utf-8"))
                    dummy_paths[v][kind] = p

            # 1. Low-tier PC (Tier 1 CPU, Colab disabled -> local_cpu, no GPU required)
            man_local = D.prepare_conditioned_paint_jobs(
                "ExpeditionLantern",
                dummy_paths,
                os.path.join(tmp, "local_out"),
                prompt="weathered brass field lantern",
                local_tier=1,
                colab_enabled=False,
            )
            self.assertFalse(man_local["gpu_required"])
            self.assertEqual(man_local["execution"]["target"], "local_cpu")
            self.assertFalse(man_local["execution"]["offload"])
            self.assertEqual(len(man_local["jobs"]), 5)
            self.assertTrue(os.path.isfile(man_local["manifest_path"]))
            self.assertEqual(man_local["jobs"][0]["diffusers_pipeline"]["controlnets"], ["depth", "normal"])

            # 2. Tier 1 PC with Colab enabled + available -> prepares verified Colab bundle + bootstrap
            man_colab = D.prepare_conditioned_paint_jobs(
                "ExpeditionLantern",
                dummy_paths,
                os.path.join(tmp, "colab_out"),
                prompt="weathered brass field lantern",
                local_tier=1,
                colab_enabled=True,
                colab_available=True,
            )
            self.assertTrue(man_colab["execution"]["offload"])
            self.assertEqual(man_colab["execution"]["target"], "colab_mcp")
            self.assertIsNotNone(man_colab["colab_bundle"])
            self.assertTrue(os.path.isfile(man_colab["colab_bundle"]["bundle_path"]))
            self.assertTrue(os.path.isfile(man_colab["colab_bundle"]["bootstrap_script"]))

            # 3. Tier 1 PC with Colab enabled but offline -> clean local fallback!
            man_fb = D.prepare_conditioned_paint_jobs(
                "ExpeditionLantern",
                dummy_paths,
                os.path.join(tmp, "fb_out"),
                local_tier=1,
                colab_enabled=True,
                colab_available=False,
            )
            self.assertFalse(man_fb["execution"]["offload"])
            self.assertTrue(man_fb["execution"]["fallback"])
            self.assertEqual(man_fb["execution"]["target"], "local_cpu")

    def test_generate_starter_build_script_is_valid_and_runnable(self):
        spec = MQ.sample_maquette_spec("StarCompass")
        pg = DD.decompose_maquette_spec(spec)
        with tempfile.TemporaryDirectory() as tmp:
            out_py = os.path.join(tmp, "star_compass_starter.py")
            res = D.generate_starter_build_script(pg, out_path=out_py)
            self.assertTrue(os.path.isfile(out_py))
            self.assertEqual(res["part_count"], pg["part_count"])
            self.assertEqual(res["symmetry_axis"], "X")

            # Run the generated starter script directly in pure Python -> must exit 0 and emit valid JSON
            proc = subprocess.run([sys.executable, out_py], capture_output=True, text=True, timeout=30)
            self.assertEqual(proc.returncode, 0, proc.stderr)
            payload = json.loads(proc.stdout.strip().splitlines()[-1])
            self.assertEqual(payload["status"], "pass")
            self.assertEqual(payload["part_count"], pg["part_count"])
            self.assertEqual(payload["symmetry_axis"], "X")

    def test_run_maquette_stage_no_render_pure_python(self):
        with tempfile.TemporaryDirectory() as tmp:
            out = D.run_maquette_stage(
                "FieldCompass",
                out_dir=tmp,
                render_in_blender=False,
                prompt="machined brass expedition compass",
            )
            self.assertTrue(os.path.isfile(out["part_graph_json"]))
            self.assertTrue(os.path.isfile(out["brief_md"]))
            self.assertTrue(os.path.isfile(out["starter_script"]))
            self.assertTrue(os.path.isfile(out["paint_jobs_manifest"]))
            self.assertTrue(os.path.isfile(out["stage_json"]))
            self.assertGreaterEqual(out["part_graph"]["part_count"], 10)


@unittest.skipUnless(os.path.isfile(BLENDER), "Blender 5.2 binary not found")
class TestDesign3DStageBlender(unittest.TestCase):
    def test_end_to_end_design_maquette_cli_and_3d_review(self):
        with tempfile.TemporaryDirectory() as tmp:
            res = D.run_maquette_stage(
                "AegisRecon",
                out_dir=tmp,
                res=256,
                render_in_blender=True,
                blender_bin=BLENDER,
                prompt="matte ceramic and amber anodized recon drone",
            )
            self.assertTrue(res["sheet_path"] and os.path.isfile(res["sheet_path"]))
            self.assertEqual(set(res["views"].keys()), {"front", "side", "top", "back", "three_quarter"})
            rev = res["silhouette_review"]
            self.assertIsNotNone(rev)
            self.assertTrue(rev["pass"], rev)
            self.assertGreaterEqual(rev["min_readability_32px"], 0.75)
            self.assertLessEqual(res["consistency"].get("front_side_z_err_px", 99), 2)
            self.assertLessEqual(res["consistency"].get("front_top_x_err_px", 99), 2)

            # Verify generated starter build script also runs cleanly inside Blender 5.2!
            proc = subprocess.run(
                [BLENDER, "-b", "--factory-startup", "--python-exit-code", "2", "-P", res["starter_script"]],
                capture_output=True,
                text=True,
                timeout=120,
                encoding="utf-8",
                errors="replace",
            )
            self.assertEqual(proc.returncode, 0, proc.stderr[-500:])
            json_line = next(
                (ln for ln in reversed(proc.stdout.splitlines()) if ln.strip().startswith('{"schema"')),
                None,
            )
            self.assertIsNotNone(json_line, proc.stdout[-500:])
            data = json.loads(json_line)
            self.assertEqual(data["status"], "pass")
            self.assertEqual(data["part_count"], res["part_graph"]["part_count"])


if __name__ == "__main__":
    unittest.main()
