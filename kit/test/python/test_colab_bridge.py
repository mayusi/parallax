"""Unit tests for kit/gen/colab_bridge.py and kit/gen/colab_worker.py."""

import ast
import json
import os
import sys
import tempfile
import unittest
import zipfile

_KIT_DIR = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", ".."))
_GEN_DIR = os.path.join(_KIT_DIR, "gen")
if _GEN_DIR not in sys.path:
    sys.path.insert(0, _GEN_DIR)

import colab_bridge as cb  # noqa: E402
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


if __name__ == "__main__":
    if "blender" in os.path.basename(sys.argv[0]).lower():
        res = unittest.main(argv=[sys.argv[0], "-v"], exit=False)
        sys.exit(0 if res.result.wasSuccessful() else 1)
    unittest.main()
