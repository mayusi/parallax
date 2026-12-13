"""Unit tests for kit/gen/colab_bridge.py and kit/gen/colab_worker.py."""

import ast
import hashlib
import io
import json
import os
import subprocess
import sys
import tempfile
import unittest
import zipfile
from contextlib import redirect_stdout

_KIT_DIR = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", ".."))
_GEN_DIR = os.path.join(_KIT_DIR, "gen")
_TOOLS_DIR = os.path.join(_KIT_DIR, "tools")
for _p in (_KIT_DIR, _GEN_DIR, _TOOLS_DIR):
    if _p not in sys.path:
        sys.path.insert(0, _p)

import blender_path  # noqa: E402
import colab_bridge as cb  # noqa: E402
import colab_cli  # noqa: E402
import colab_worker as cw  # noqa: E402


class TestColabRoutingAndConfig(unittest.TestCase):
    def test_tier0_tier1_always_run_local_when_colab_disabled(self):
        for tier in (0, 1, "tier0", "tier1"):
            for task in ("trellis2_maquette", "multiview_paint", "cycles_gpu_bake", "perceptual_score", "retopo_hardsurface"):
                dec = cb.should_offload(task, local_tier=tier, colab_enabled=False)
                self.assertFalse(dec["offload"])
                self.assertEqual(dec["target"], "local_cpu")
                self.assertFalse(dec["fallback"])

    def test_tier0_tier1_fallback_to_local_cpu_when_colab_offline(self):
        dec = cb.should_offload(
            "cycles_gpu_bake",
            local_tier=0,
            colab_enabled=True,
            colab_available=False,
        )
        self.assertFalse(dec["offload"])
        self.assertEqual(dec["target"], "local_cpu")
        self.assertTrue(dec["fallback"])

    def test_tier0_tier1_offloads_only_heavy_gpu_tasks_when_available(self):
        dec_heavy = cb.should_offload(
            "cycles_gpu_bake",
            local_tier=1,
            colab_enabled=True,
            colab_available=True,
        )
        self.assertTrue(dec_heavy["offload"])
        self.assertEqual(dec_heavy["target"], "colab_mcp")

        # Core local tasks NEVER offload even when Colab is enabled & online
        for core_task in ("retopo_hardsurface", "collision_build", "lod_chain", "topo_audit"):
            dec_core = cb.should_offload(
                core_task,
                local_tier=0,
                colab_enabled=True,
                colab_available=True,
            )
            self.assertFalse(dec_core["offload"])
            self.assertEqual(dec_core["target"], "local_cpu")

    def test_high_tier_local_gpu_stays_local_by_default(self):
        dec = cb.should_offload("cycles_gpu_bake", local_tier=2, colab_enabled=True, colab_available=True)
        self.assertFalse(dec["offload"])
        self.assertEqual(dec["target"], "local_gpu")

        # Tier 2 still offloads Tier 3 VRAM-heavy trellis2_maquette if Colab enabled
        dec_t3 = cb.should_offload("trellis2_maquette", local_tier=2, colab_enabled=True, colab_available=True)
        self.assertTrue(dec_t3["offload"])
        self.assertEqual(dec_t3["target"], "colab_mcp")

    def test_detect_colab_mcp_config(self):
        with tempfile.TemporaryDirectory() as tmp:
            missing = os.path.join(tmp, "missing.json")
            res_none = cb.detect_colab_mcp_config(search_paths=[missing])
            self.assertFalse(res_none["configured"])
            self.assertEqual(res_none["recommended_command"], ["uvx", "git+https://github.com/googlecolab/colab-mcp"])

            cfg_path = os.path.join(tmp, "mcp.json")
            with open(cfg_path, "w", encoding="utf-8") as fh:
                json.dump({
                    "mcpServers": {
                        "colab-mcp": {
                            "command": "uvx",
                            "args": ["git+https://github.com/googlecolab/colab-mcp"],
                        }
                    }
                }, fh)
            res_ok = cb.detect_colab_mcp_config(search_paths=[cfg_path])
            self.assertTrue(res_ok["configured"])
            self.assertEqual(res_ok["server_name"], "colab-mcp")
            self.assertIn("uvx", res_ok["command"])


class TestColabBundleWorkerAndSecurity(unittest.TestCase):
    def test_bundle_bootstrap_worker_dry_run_and_ingest(self):
        with tempfile.TemporaryDirectory() as tmp:
            sample_mesh = os.path.join(tmp, "prop.obj")
            with open(sample_mesh, "w", encoding="utf-8") as fh:
                fh.write("v 0 0 0\nv 1 0 0\nv 0 1 0\nf 1 2 3\n")

            job_zip = os.path.join(tmp, "job.zip")
            meta = cb.create_colab_job_bundle(
                "cycles_gpu_bake",
                inputs={"mesh": sample_mesh},
                out_zip=job_zip,
                params={"res": 2048, "samples": 32},
                job_id="job_test_001",
            )
            self.assertTrue(os.path.isfile(job_zip))
            self.assertEqual(meta["job_id"], "job_test_001")

            # Generated Colab bootstrap script must be valid Python
            script_src = cb.generate_colab_bootstrap_script("cycles_gpu_bake", meta)
            ast.parse(script_src)
            self.assertIn("nvidia-smi", script_src)
            self.assertIn("job_test_001", script_src)
            self.assertIn(meta["bundle_sha256"], script_src)

            # Run worker in --dry-run mode and ingest verified output bundle
            result_zip = os.path.join(tmp, "result.zip")
            wres = cw.run_worker(job_zip, result_zip, dry_run=True)
            self.assertEqual(wres["status"], "ok")
            self.assertTrue(os.path.isfile(result_zip))

            dest = os.path.join(tmp, "ingested")
            ing = cb.ingest_colab_result_bundle(result_zip, dest, expected_job_id="job_test_001")
            self.assertTrue(ing["ok"])
            self.assertEqual(ing["job_id"], "job_test_001")
            self.assertIn("report", ing["outputs"])
            self.assertTrue(os.path.isfile(ing["outputs"]["report"]))

    def test_zip_slip_traversal_and_drive_paths_rejected(self):
        with tempfile.TemporaryDirectory() as tmp:
            for bad_name in ("../escape.txt", "outputs/../../escape.txt", "/abs/path.txt", "C:/Windows/win.ini"):
                bad_zip = os.path.join(tmp, "bad.zip")
                with zipfile.ZipFile(bad_zip, "w") as zf:
                    zf.writestr(bad_name, b"malicious")
                with self.assertRaises(cb.ZipSecurityError):
                    cb.ingest_colab_result_bundle(bad_zip, os.path.join(tmp, "out"))

    def test_symlink_member_rejected(self):
        with tempfile.TemporaryDirectory() as tmp:
            sym_zip = os.path.join(tmp, "sym.zip")
            with zipfile.ZipFile(sym_zip, "w") as zf:
                info = zipfile.ZipInfo("outputs/link.txt")
                info.external_attr = (0o120777 << 16)
                zf.writestr(info, "/etc/passwd")
            with self.assertRaises(cb.ZipSecurityError):
                cb.ingest_colab_result_bundle(sym_zip, os.path.join(tmp, "out"))

    def test_checksum_tamper_and_job_id_mismatch_rejected(self):
        with tempfile.TemporaryDirectory() as tmp:
            bad_sha_zip = os.path.join(tmp, "tampered.zip")
            with zipfile.ZipFile(bad_sha_zip, "w") as zf:
                zf.writestr("outputs/map.png", b"corrupted-bytes")
                zf.writestr("result_manifest.json", json.dumps({
                    "job_id": "job_abc",
                    "task_kind": "cycles_gpu_bake",
                    "outputs": {
                        "map": {"arcname": "outputs/map.png", "sha256": "0" * 64}
                    },
                }))

            with self.assertRaises(cb.ZipSecurityError):
                cb.ingest_colab_result_bundle(bad_sha_zip, os.path.join(tmp, "out1"), expected_job_id="job_abc")

            # Valid checksum but wrong job_id -> rejected
            good_bytes = b"valid-output-bytes"
            import hashlib
            valid_zip = os.path.join(tmp, "wrong_id.zip")
            with zipfile.ZipFile(valid_zip, "w") as zf:
                zf.writestr("outputs/map.png", good_bytes)
                zf.writestr("result_manifest.json", json.dumps({
                    "job_id": "job_other",
                    "task_kind": "cycles_gpu_bake",
                    "outputs": {
                        "map": {"arcname": "outputs/map.png", "sha256": hashlib.sha256(good_bytes).hexdigest()}
                    },
                }))
            with self.assertRaises(cb.ZipSecurityError):
                cb.ingest_colab_result_bundle(valid_zip, os.path.join(tmp, "out2"), expected_job_id="job_expected")


def _create_sample_blend_and_conditioning(tmp_dir: str, blender_exe: str) -> tuple[str, str]:
    """Create a tiny valid UV-mapped `.blend` asset + conditioning directory using Blender 5.2 CPU."""
    blend_path = os.path.join(tmp_dir, "sample_crate.blend")
    cond_dir = os.path.join(tmp_dir, "conditioning")
    setup_script = os.path.join(tmp_dir, "make_sample.py")
    kit_blender = os.path.join(_KIT_DIR, "blender")
    kit_core = os.path.join(_KIT_DIR, "core")
    src = f'''import math, os, sys
for _p in ({kit_blender!r}, {kit_core!r}):
    if _p not in sys.path:
        sys.path.insert(0, _p)
import bpy
import multiview_pbr_project as MVP

bpy.ops.wm.read_factory_settings(use_empty=True)
bpy.ops.mesh.primitive_cube_add(size=1.0, location=(0.0, 0.0, 0.5))
obj = bpy.context.active_object
obj.name = "SampleCrate"
bpy.ops.object.mode_set(mode="EDIT")
bpy.ops.mesh.select_all(action="SELECT")
bpy.ops.uv.smart_project(angle_limit=math.radians(66.0), island_margin=0.04)
bpy.ops.object.mode_set(mode="OBJECT")
bpy.ops.wm.save_as_mainfile(filepath={blend_path!r})

MVP.render_conditioning_views(obj, {cond_dir!r}, res=64, views=["front", "right", "back", "left"], clay_samples=2)
'''
    with open(setup_script, "w", encoding="utf-8") as fh:
        fh.write(src)
    proc = subprocess.run(
        [blender_exe, "--background", "--factory-startup", "--python", setup_script],
        capture_output=True,
        text=True,
        check=False,
    )
    if proc.returncode != 0:
        raise RuntimeError(f"Failed to create sample blend: {proc.stderr[-500:]}")
    return blend_path, cond_dir


class TestBake4KAndMultiviewPBRColab(unittest.TestCase):
    def test_offloadable_tasks_preserve_existing_and_register_new_tasks(self):
        expected = {
            "trellis2_maquette",
            "multiview_paint",
            "cycles_gpu_bake",
            "perceptual_score",
            "cycles_4k_bake",
            "multiview_pbr_project",
        }
        self.assertTrue(expected.issubset(set(cb.OFFLOADABLE_TASKS.keys())))
        for task in ("cycles_4k_bake", "multiview_pbr_project"):
            dec_off = cb.should_offload(task, local_tier=1, colab_enabled=False)
            self.assertFalse(dec_off["offload"])
            self.assertEqual(dec_off["target"], "local_cpu")

            dec_on = cb.should_offload(task, local_tier=1, colab_enabled=True, colab_available=True)
            self.assertTrue(dec_on["offload"])
            self.assertEqual(dec_on["target"], "colab_mcp")

    def test_bake4k_and_multiview_bundles_manifest_and_bootstrap(self):
        with tempfile.TemporaryDirectory() as tmp:
            fake_blend = os.path.join(tmp, "asset.blend")
            with open(fake_blend, "wb") as fh:
                fh.write(b"BLENDER-v502dummy")

            cond_dir = os.path.join(tmp, "cond")
            os.makedirs(cond_dir, exist_ok=True)
            with open(os.path.join(cond_dir, "cameras.json"), "w", encoding="utf-8") as fh:
                json.dump({"schema": 1, "views": {}}, fh)
            with open(os.path.join(cond_dir, "front_clay.png"), "wb") as fh:
                fh.write(b"\x89PNG\r\n\x1a\nfake")

            bake_zip = os.path.join(tmp, "bake4k.zip")
            bake_meta = cb.create_bake4k_bundle(
                fake_blend, bake_zip, res=4096, samples=64, include_grounding=True, job_id="job_bake4k_01"
            )
            self.assertEqual(bake_meta["task_kind"], "cycles_4k_bake")
            self.assertEqual(bake_meta["manifest"]["params"]["res"], 4096)
            self.assertEqual(bake_meta["manifest"]["params"]["samples"], 64)
            self.assertTrue(bake_meta["manifest"]["params"]["include_grounding"])
            ast.parse(cb.generate_colab_bootstrap_script("cycles_4k_bake", bake_meta))

            mv_zip = os.path.join(tmp, "mv_pbr.zip")
            mv_meta = cb.create_multiview_pbr_bundle(
                fake_blend,
                cond_dir,
                prompt="brushed anodized metal",
                out_zip=mv_zip,
                res=1024,
                style="factory_used",
                job_id="job_mv_01",
            )
            self.assertEqual(mv_meta["task_kind"], "multiview_pbr_project")
            self.assertEqual(mv_meta["manifest"]["params"]["prompt"], "brushed anodized metal")
            self.assertEqual(mv_meta["manifest"]["params"]["style"], "factory_used")
            self.assertIn("scene", mv_meta["manifest"]["inputs"])
            self.assertGreaterEqual(len(mv_meta["manifest"]["params"]["conditioning_map"]), 2)
            ast.parse(cb.generate_colab_bootstrap_script("multiview_pbr_project", mv_meta))

    def test_worker_and_cli_bake4k_and_project_pbr_local_cpu_e2e(self):
        blender_exe = blender_path.find_blender()
        if not blender_exe or not os.path.isfile(blender_exe):
            self.skipTest("Blender 5.2 executable not found on this machine")

        with tempfile.TemporaryDirectory(prefix="parallax_colab_e2e_") as tmp:
            blend_path, cond_dir = _create_sample_blend_and_conditioning(tmp, blender_exe)

            # 1. Worker execution for cycles_4k_bake + SHA-256 ingest verification
            bake_job = os.path.join(tmp, "bake4k_job.zip")
            bake_res = os.path.join(tmp, "bake4k_res.zip")
            bake_ing = os.path.join(tmp, "bake4k_ingested")
            bmeta = cb.create_bake4k_bundle(
                blend_path, bake_job, res=128, samples=4, include_grounding=True, job_id="job_b4k_e2e"
            )
            w_bake = cw.run_worker(bake_job, bake_res, dry_run=False)
            self.assertEqual(w_bake["status"], "ok")
            ing_bake = cb.ingest_colab_result_bundle(bake_res, bake_ing, expected_job_id=bmeta["job_id"])
            self.assertTrue(ing_bake["ok"])
            self.assertIn("bake4k_report", ing_bake["outputs"])
            self.assertIn("grounding_mask_uv1", ing_bake["outputs"])
            self.assertIn("lookdev_agx", ing_bake["outputs"])
            for ch in ("normal", "bent_normal", "ao", "curvature", "height", "thickness", "material_id"):
                self.assertIn(f"channel_{ch}", ing_bake["outputs"])

            # 2. Worker execution for multiview_pbr_project (offline pass-through without torch/diffusers)
            mv_job = os.path.join(tmp, "mv_job.zip")
            mv_res = os.path.join(tmp, "mv_res.zip")
            mv_ing = os.path.join(tmp, "mv_ingested")
            mmeta = cb.create_multiview_pbr_bundle(
                blend_path,
                cond_dir,
                prompt="factory used anodized steel",
                out_zip=mv_job,
                res=128,
                style="factory_used",
                job_id="job_mv_e2e",
            )
            w_mv = cw.run_worker(mv_job, mv_res, dry_run=False)
            self.assertEqual(w_mv["status"], "ok")
            ing_mv = cb.ingest_colab_result_bundle(mv_res, mv_ing, expected_job_id=mmeta["job_id"])
            self.assertTrue(ing_mv["ok"])
            self.assertIn("multiview_pbr_report", ing_mv["outputs"])
            with open(ing_mv["outputs"]["multiview_pbr_report"], encoding="utf-8") as fh:
                mv_rep = json.load(fh)
            self.assertTrue(mv_rep["ok"])
            self.assertTrue(mv_rep["blender_projected"])
            self.assertEqual(len(mv_rep["views_painted"]), 4)

            # 3. CLI `bake4k --local-fallback` runs on Tier 0-1 CPU and prints Colab offload command
            cli_bake_out = os.path.join(tmp, "cli_bake4k_out")
            buf_b = io.StringIO()
            with redirect_stdout(buf_b):
                rc_b = colab_cli.main([
                    "bake4k", blend_path, "--out", cli_bake_out, "--res", "128", "--samples", "4", "--local-fallback"
                ])
            self.assertEqual(rc_b, 0, buf_b.getvalue())
            payload_b = json.loads(buf_b.getvalue().strip().splitlines()[-1])
            self.assertEqual(payload_b["status"], "pass")
            self.assertEqual(payload_b["mode"], "local_cpu_fallback")
            self.assertIn("colab bundle cycles_4k_bake", payload_b["colab_offload_command"])
            self.assertIn("bake4k_report", payload_b["outputs"])

            # 4. CLI `project-pbr --local-fallback` auto-renders conditioning views when missing & projects PBR
            cli_views_dir = os.path.join(tmp, "cli_fresh_views")
            cli_proj_out = os.path.join(tmp, "cli_proj_out")
            buf_p = io.StringIO()
            with redirect_stdout(buf_p):
                rc_p = colab_cli.main([
                    "project-pbr",
                    blend_path,
                    "--views-dir",
                    cli_views_dir,
                    "--out",
                    cli_proj_out,
                    "--prompt",
                    "worn industrial steel",
                    "--res",
                    "128",
                    "--local-fallback",
                ])
            self.assertEqual(rc_p, 0, buf_p.getvalue())
            payload_p = json.loads(buf_p.getvalue().strip().splitlines()[-1])
            self.assertEqual(payload_p["status"], "pass")
            self.assertEqual(payload_p["mode"], "local_cpu_fallback")
            self.assertTrue(payload_p["rendered_conditioning"])
            self.assertIn("project-pbr", payload_p["colab_offload_command"])
            self.assertTrue(os.path.isfile(os.path.join(cli_views_dir, "cameras.json")))
            self.assertTrue(os.path.isfile(os.path.join(cli_proj_out, "projection_report.json")))


if __name__ == "__main__":
    if "blender" in os.path.basename(sys.argv[0]).lower():
        res = unittest.main(argv=[sys.argv[0], "-v"], exit=False)
        sys.exit(0 if res.result.wasSuccessful() else 1)
    unittest.main()
