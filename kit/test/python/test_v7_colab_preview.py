"""Unit & integration tests for Parallax v7.0 Pillar 4C (Colab T4 mesh-gen bridge)
and Branch B (Interactive Local HTML/Three.js 3D Turntable Viewer).
"""

from __future__ import annotations

import ast
import base64
import io
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import unittest
import zipfile
from contextlib import redirect_stdout

_TEST_DIR = os.path.dirname(os.path.abspath(__file__))
_KIT_DIR = os.path.abspath(os.path.join(_TEST_DIR, "..", ".."))
_REPO_DIR = os.path.abspath(os.path.join(_KIT_DIR, ".."))
_GEN_DIR = os.path.join(_KIT_DIR, "gen")
_TOOLS_DIR = os.path.join(_KIT_DIR, "tools")

for _p in (_KIT_DIR, _GEN_DIR, _TOOLS_DIR):
    if _p not in sys.path:
        sys.path.insert(0, _p)

import blender_path  # noqa: E402
import colab_bridge as cb  # noqa: E402
import colab_cli  # noqa: E402
import colab_worker as cw  # noqa: E402
import preview_viewer as pv  # noqa: E402


class TestColabMeshGenRoundTrip(unittest.TestCase):
    def test_job_type_registered_and_routing_tier_safe(self):
        self.assertIn("colab_mesh_gen", cb.JOB_TYPES)
        self.assertIn("colab_mesh_gen", cb.OFFLOADABLE_TASKS)
        self.assertIs(cb.JOB_TYPES["colab_mesh_gen"], cb.OFFLOADABLE_TASKS["colab_mesh_gen"])

        dec_disabled = cb.should_offload("colab_mesh_gen", local_tier=1, colab_enabled=False)
        self.assertFalse(dec_disabled["offload"])
        self.assertEqual(dec_disabled["target"], "local_cpu")

        dec_offline = cb.should_offload(
            "colab_mesh_gen", local_tier=1, colab_enabled=True, colab_available=False
        )
        self.assertFalse(dec_offline["offload"])
        self.assertTrue(dec_offline["fallback"])

        dec_online = cb.should_offload(
            "colab_mesh_gen", local_tier=1, colab_enabled=True, colab_available=True
        )
        self.assertTrue(dec_online["offload"])
        self.assertEqual(dec_online["target"], "colab_mcp")

    def test_bundle_validation_and_bootstrap_script(self):
        with tempfile.TemporaryDirectory(prefix="parallax_v7_meshgen_val_") as tmp:
            ref_png = os.path.join(tmp, "concept_ref.png")
            with open(ref_png, "wb") as fh:
                fh.write(b"\x89PNG\r\n\x1a\nstubref")

            job_zip = os.path.join(tmp, "meshgen_job.zip")
            meta = cb.create_mesh_gen_bundle(
                prompt="weathered sci-fi fuel canister",
                out_zip=job_zip,
                ref_image=ref_png,
                backend="trellis2",
                target_tris=6000,
                seed=77,
                job_id="job_meshgen_val",
            )
            self.assertTrue(os.path.isfile(job_zip))
            self.assertEqual(meta["task_kind"], "colab_mesh_gen")
            self.assertEqual(meta["manifest"]["params"]["backend"], "trellis2")
            self.assertEqual(meta["manifest"]["params"]["target_tris"], 6000)
            self.assertEqual(meta["manifest"]["params"]["seed"], 77)
            self.assertTrue(meta["manifest"]["params"]["has_ref_image"])
            self.assertIn("ref_image", meta["manifest"]["inputs"])

            bootstrap = cb.generate_colab_bootstrap_script("colab_mesh_gen", meta)
            ast.parse(bootstrap)
            self.assertIn("colab_mesh_gen", bootstrap)
            self.assertIn("job_meshgen_val", bootstrap)
            self.assertIn(meta["bundle_sha256"], bootstrap)
            self.assertIn("nvidia-smi", bootstrap)

            with self.assertRaises(ValueError):
                cb.create_mesh_gen_bundle(prompt="crate", out_zip=job_zip, backend="nonexistent_backend")
            with self.assertRaises(ValueError):
                cb.create_mesh_gen_bundle(prompt="   ", out_zip=job_zip, ref_image=None)

    def test_full_bundle_worker_offline_fallback_and_sha256_ingest(self):
        with tempfile.TemporaryDirectory(prefix="parallax_v7_meshgen_rt_") as tmp:
            job_zip = os.path.join(tmp, "job.zip")
            result_zip = os.path.join(tmp, "result.zip")
            ingest_raw_dir = os.path.join(tmp, "ingested_raw")

            meta = cb.create_mesh_gen_bundle(
                prompt="stylized bronze lantern",
                out_zip=job_zip,
                backend="auto",
                target_tris=4000,
                seed=42,
                job_id="job_meshgen_rt_01",
            )

            # Force offline CPU fallback mode so test is 100% deterministic with or without GPU
            with zipfile.ZipFile(job_zip, "r") as zin:
                manifest = json.loads(zin.read("manifest.json").decode("utf-8"))
            manifest["params"]["force_fallback"] = True
            with zipfile.ZipFile(job_zip, "w", compression=zipfile.ZIP_DEFLATED) as zout:
                zout.writestr("manifest.json", json.dumps(manifest, indent=2, sort_keys=True))

            wres = cw.run_worker(job_zip, result_zip, dry_run=False)
            self.assertEqual(wres["status"], "ok")
            self.assertEqual(wres["task_kind"], "colab_mesh_gen")
            self.assertTrue(os.path.isfile(result_zip))

            ing = cb.ingest_mesh_gen_result(
                result_zip,
                ingest_raw_dir,
                auto_clean=False,
                expected_job_id=meta["job_id"],
            )
            self.assertTrue(ing["ok"])
            self.assertEqual(ing["job_id"], "job_meshgen_rt_01")
            self.assertEqual(ing["mode"], "offline_cpu_fallback")
            self.assertFalse(ing["auto_clean_applied"])
            self.assertIsNotNone(ing["raw_mesh"])
            self.assertTrue(os.path.isfile(ing["raw_mesh"]))
            self.assertTrue(ing["raw_mesh"].lower().endswith(".glb"))

            with open(ing["raw_mesh"], "rb") as fh:
                glb_bytes = fh.read()
            self.assertEqual(glb_bytes[:4], b"glTF")
            stats = pv.inspect_glb_stats(glb_bytes)
            self.assertGreater(stats["triangles"], 0)
            self.assertGreater(stats["vertices"], 0)

            # Tampered SHA-256 in result zip MUST be rejected
            tampered_zip = os.path.join(tmp, "tampered_result.zip")
            with zipfile.ZipFile(result_zip, "r") as zin, zipfile.ZipFile(tampered_zip, "w") as zout:
                for info in zin.infolist():
                    data = zin.read(info)
                    if info.filename.endswith(".glb"):
                        data = data[:-1] + bytes([data[-1] ^ 0xFF])
                    zout.writestr(info, data)
            with self.assertRaises(cb.ZipSecurityError):
                cb.ingest_mesh_gen_result(
                    tampered_zip, os.path.join(tmp, "bad_out"), auto_clean=False, expected_job_id=meta["job_id"]
                )

            # Optional local CPU auto_clean pipeline with Blender 5.2 (sanitize -> retopo -> uv -> smart pbr)
            blender_exe = blender_path.find_blender()
            if blender_exe and os.path.isfile(blender_exe):
                ingest_clean_dir = os.path.join(tmp, "ingested_clean")
                ing_clean = cb.ingest_mesh_gen_result(
                    result_zip,
                    ingest_clean_dir,
                    auto_clean=True,
                    expected_job_id=meta["job_id"],
                    retopo_mode="organic",
                    target_tris=1200,
                    preset="anodized_gunmetal",
                    blender_bin=blender_exe,
                )
                self.assertTrue(ing_clean["ok"])
                self.assertTrue(ing_clean["auto_clean_applied"], ing_clean.get("auto_clean_report"))
                self.assertIsNotNone(ing_clean["cleaned_blend"])
                self.assertTrue(os.path.isfile(ing_clean["cleaned_blend"]))
                self.assertIsNotNone(ing_clean["cleaned_glb"])
                self.assertTrue(os.path.isfile(ing_clean["cleaned_glb"]))
                stages = (ing_clean.get("auto_clean_report") or {}).get("stages") or {}
                self.assertTrue(stages.get("mesh_sanitize", {}).get("ok"))
                self.assertTrue(stages.get("uv_autoseam", {}).get("ok"))
                self.assertTrue(stages.get("pbr_smart_materials", {}).get("ok"))

    def test_colab_cli_generate_mesh_bundle_and_local_fallback(self):
        with tempfile.TemporaryDirectory(prefix="parallax_v7_cli_gen_") as tmp:
            out_zip = os.path.join(tmp, "gen_cli.zip")
            buf = io.StringIO()
            with redirect_stdout(buf):
                rc = colab_cli.main([
                    "generate-mesh",
                    "--prompt",
                    "ceramic tea pot",
                    "--backend",
                    "triposr",
                    "--target-tris",
                    "5000",
                    "--seed",
                    "19",
                    "--out",
                    out_zip,
                ])
            self.assertEqual(rc, 0, buf.getvalue())
            payload = json.loads(buf.getvalue().strip().splitlines()[-1])
            self.assertEqual(payload["status"], "pass")
            self.assertEqual(payload["task_kind"], "colab_mesh_gen")
            self.assertEqual(payload["backend"], "triposr")
            self.assertTrue(os.path.isfile(out_zip))
            self.assertIn("colab_worker.py", payload["bootstrap_script"])

            # Also verify --run-local-fallback --no-auto-clean end-to-end via CLI
            ingest_dir = os.path.join(tmp, "cli_ingested")
            buf2 = io.StringIO()
            with redirect_stdout(buf2):
                rc2 = colab_cli.main([
                    "generate-mesh",
                    "--prompt",
                    "ceramic tea pot",
                    "--backend",
                    "auto",
                    "--out",
                    os.path.join(tmp, "gen_cli_fb.zip"),
                    "--run-local-fallback",
                    "--ingest-dir",
                    ingest_dir,
                    "--no-auto-clean",
                ])
            self.assertEqual(rc2, 0, buf2.getvalue())
            payload2 = json.loads(buf2.getvalue().strip().splitlines()[-1])
            self.assertEqual(payload2["status"], "pass")
            self.assertTrue(os.path.isfile(payload2["raw_mesh"]))


class TestPreviewViewerBranchB(unittest.TestCase):
    def test_preview_html_from_real_glb_controls_payload_and_zero_personal_paths(self):
        with tempfile.TemporaryDirectory(prefix="parallax_v7_preview_glb_") as tmp:
            stub = cw._build_procedural_stub_mesh("preview lantern", seed=123, target_tris=800, out_dir=tmp)
            glb_path = stub["glb_path"]
            with open(glb_path, "rb") as fh:
                orig_glb_bytes = fh.read()
            self.assertEqual(orig_glb_bytes[:4], b"glTF")

            out_html = os.path.join(tmp, "turntable_preview.html")
            buf = io.StringIO()
            with redirect_stdout(buf):
                rc = pv.main([glb_path, "--out", out_html, "--no-open"])
            self.assertEqual(rc, 0, buf.getvalue())
            payload = json.loads(buf.getvalue().strip().splitlines()[-1])
            self.assertEqual(payload["status"], "pass")
            self.assertFalse(payload["opened_browser"])
            self.assertEqual(payload["format"], "glb")
            self.assertTrue(os.path.isfile(out_html))

            with open(out_html, encoding="utf-8") as fh:
                html_text = fh.read()

            # 1. Verify embedded base64 GLB payload matches original binary GLB byte-for-byte
            m = re.search(r'glbBase64:\s*"([A-Za-z0-9+/=]+)"', html_text)
            self.assertIsNotNone(m, "Embedded glbBase64 payload missing in preview.html")
            decoded_glb = base64.b64decode(m.group(1))
            self.assertEqual(decoded_glb, orig_glb_bytes)
            self.assertIn("data:model/gltf-binary;base64,", html_text)

            # 2. Verify interactive Orbit / Auto-Spin / Wireframe / Matcap / UV Checker / Lighting / HUD / Offline fallback
            for required_token in (
                "OrbitControls",
                "GLTFLoader",
                'id="btn-autospin"',
                'id="btn-wireframe"',
                'id="btn-matcap"',
                'id="btn-uvchecker"',
                'id="slider-azimuth"',
                'id="hud-stats"',
                'id="hud-tris"',
                'id="hud-meshes"',
                'id="offline-canvas"',
                'id="offline-banner"',
                "drawOfflineFallbackCanvas",
                "makeClayMatcapTexture",
                "makeUvCheckerTexture",
                "updateLightAzimuth",
            ):
                self.assertIn(required_token, html_text, f"Missing viewer UI control/token: {required_token}")

            # 3. Verify ZERO personal host paths leaked into generated HTML
            self.assertNotIn(tmp, html_text)
            self.assertNotIn(tmp.replace("\\", "/"), html_text)
            home_dir = os.path.expanduser("~")
            self.assertNotIn(home_dir, html_text)
            self.assertNotIn(home_dir.replace("\\", "/"), html_text)
            self.assertIsNone(re.search(r"[A-Za-z]:[/\\]Users[/\\]", html_text))

    def test_preview_from_obj_and_blend(self):
        with tempfile.TemporaryDirectory(prefix="parallax_v7_preview_multi_") as tmp:
            # Pure-Python OBJ -> GLB -> HTML
            obj_path = os.path.join(tmp, "tetra.obj")
            with open(obj_path, "w", encoding="utf-8") as fh:
                fh.write(
                    "v 0 0 0\nv 1 0 0\nv 0 1 0\nv 0 0 1\n"
                    "f 1 3 2\nf 1 2 4\nf 2 3 4\nf 3 1 4\n"
                )
            obj_html = os.path.join(tmp, "tetra_preview.html")
            res_obj = pv.generate_preview(obj_path, out_html=obj_html, open_browser=False)
            self.assertTrue(res_obj["ok"])
            self.assertEqual(res_obj["format"], "obj")
            self.assertEqual(res_obj["stats"]["triangles"], 4)
            self.assertTrue(os.path.isfile(obj_html))

            # Optional Blender 5.2 .blend -> temporary .glb -> HTML
            blender_exe = blender_path.find_blender()
            if blender_exe and os.path.isfile(blender_exe):
                blend_path = os.path.join(tmp, "cube_scene.blend")
                mk = os.path.join(tmp, "mk_cube.py")
                with open(mk, "w", encoding="utf-8") as fh:
                    fh.write(
                        "import bpy\n"
                        "bpy.ops.wm.read_factory_settings(use_empty=True)\n"
                        "bpy.ops.mesh.primitive_cube_add(size=1.0, location=(0, 0, 0.5))\n"
                        f"bpy.ops.wm.save_as_mainfile(filepath={blend_path!r})\n"
                    )
                p = subprocess.run(
                    [blender_exe, "--background", "--factory-startup", "--python", mk],
                    capture_output=True,
                    text=True,
                    check=False,
                )
                self.assertEqual(p.returncode, 0, p.stderr)

                blend_html = os.path.join(tmp, "cube_preview.html")
                res_blend = pv.generate_preview(
                    blend_path, out_html=blend_html, open_browser=False, blender_bin=blender_exe
                )
                self.assertTrue(res_blend["ok"])
                self.assertEqual(res_blend["format"], "blend")
                self.assertGreaterEqual(res_blend["stats"]["triangles"], 12)
                self.assertTrue(os.path.isfile(blend_html))


class TestLiveLuneCLISmokeAndStylua(unittest.TestCase):
    def test_python_cli_help_flags(self):
        p1 = subprocess.run(
            [sys.executable, os.path.join(_TOOLS_DIR, "colab_cli.py"), "generate-mesh", "--help"],
            cwd=_REPO_DIR,
            capture_output=True,
            text=True,
            check=False,
        )
        self.assertEqual(p1.returncode, 0, p1.stderr)
        self.assertIn("--prompt", p1.stdout)
        self.assertIn("--image", p1.stdout)
        self.assertIn("--backend", p1.stdout)
        self.assertIn("--out", p1.stdout)

        p2 = subprocess.run(
            [sys.executable, os.path.join(_TOOLS_DIR, "preview_viewer.py"), "--help"],
            cwd=_REPO_DIR,
            capture_output=True,
            text=True,
            check=False,
        )
        self.assertEqual(p2.returncode, 0, p2.stderr)
        self.assertIn("--out", p2.stdout)
        self.assertIn("--no-open", p2.stdout)

    def test_lune_cli_help_and_live_preview_smoke(self):
        lune_bin = shutil.which("lune")
        if not lune_bin:
            self.skipTest("lune executable not found on PATH")

        p_colab = subprocess.run(
            [lune_bin, "run", "kit", "colab", "generate-mesh", "--help"],
            cwd=_REPO_DIR,
            capture_output=True,
            text=True,
            check=False,
        )
        self.assertEqual(p_colab.returncode, 0, p_colab.stdout + p_colab.stderr)
        self.assertIn("generate-mesh", p_colab.stdout)

        p_prev = subprocess.run(
            [lune_bin, "run", "kit", "preview", "--help"],
            cwd=_REPO_DIR,
            capture_output=True,
            text=True,
            check=False,
        )
        self.assertEqual(p_prev.returncode, 0, p_prev.stdout + p_prev.stderr)
        self.assertIn("preview", p_prev.stdout)

        # Live Lune CLI preview execution on a real .glb with --no-open
        with tempfile.TemporaryDirectory(prefix="parallax_v7_lune_prev_") as tmp:
            stub = cw._build_procedural_stub_mesh("lune cli test", seed=7, target_tris=400, out_dir=tmp)
            out_html = os.path.join(tmp, "lune_preview.html")
            p_run = subprocess.run(
                [lune_bin, "run", "kit", "preview", stub["glb_path"], "--out", out_html, "--no-open"],
                cwd=_REPO_DIR,
                capture_output=True,
                text=True,
                check=False,
            )
            self.assertEqual(p_run.returncode, 0, p_run.stdout + p_run.stderr)
            self.assertTrue(os.path.isfile(out_html))

    def test_stylua_check_kit(self):
        stylua_bin = shutil.which("stylua")
        if not stylua_bin:
            self.skipTest("stylua executable not found on PATH")

        p = subprocess.run(
            [stylua_bin, "--check", "kit"],
            cwd=_REPO_DIR,
            capture_output=True,
            text=True,
            check=False,
        )
        self.assertEqual(p.returncode, 0, p.stdout + p.stderr)


if __name__ == "__main__":
    unittest.main()
