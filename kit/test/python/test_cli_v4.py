"""test_cli_v4.py — End-to-end tests for Parallax v4 CLI front doors, make.py v4 wiring, and Lune commands.

Covers:
  1. `kit/tools/colab_cli.py`: --help, JSON contract, real `status`, real `bundle -> colab_worker -> ingest` round-trip,
     and security rejection on mismatched job_id.
  2. `kit/tools/topo_cli.py`: --help, argument validation, real Blender 5.2 `audit` & `optimize --mode hard --holes --harmony`
     on a synthetic .blend fixture.
  3. `kit/tools/export3d_cli.py`: --help, argument validation, real Blender 5.2 `--engine all --lods --collision` export
     verifying Roblox, Godot 4, Unreal 5, and Unity outputs simultaneously.
  4. `kit/tools/make.py`: v4 stage helpers (`v4_topo_plan`, `stage_fit_v4`, `stage_surface_v4`, `stage_look_v4`),
     strict `r.mod()` module coverage accounting, and `--engine` validation.
  5. Real `lune run kit ...` CLI invocations (`colab status`, `design maquette --help`, `export3d --help`,
     `topo bench --assets cad_machined_bracket`) when `lune` is installed.
"""

from __future__ import annotations

import contextlib
import io
import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from unittest import mock

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.abspath(os.path.join(HERE, "..", "..", ".."))
TOOLS_DIR = os.path.join(ROOT, "kit", "tools")
GEN_DIR = os.path.join(ROOT, "kit", "gen")
KIT_DIR = os.path.join(ROOT, "kit")

for _p in (TOOLS_DIR, GEN_DIR, KIT_DIR):
    if _p not in sys.path:
        sys.path.insert(0, _p)

import colab_cli  # noqa: E402
import colab_worker  # noqa: E402
import export3d_cli  # noqa: E402
import make as MK  # noqa: E402
import topo_cli  # noqa: E402
from blender_path import find_blender  # noqa: E402


def _capture_main(fn, argv):
    buf = io.StringIO()
    err = io.StringIO()
    with contextlib.redirect_stdout(buf), contextlib.redirect_stderr(err):
        code = fn(argv)
    return code, buf.getvalue(), err.getvalue()


def _parse_contract_json(stdout: str) -> dict:
    for line in reversed(stdout.splitlines()):
        s = line.strip()
        if s.startswith("{") and s.endswith("}"):
            return json.loads(s)
    raise AssertionError(f"No JSON contract line found in stdout:\n{stdout}")


def _create_synthetic_blend(blend_path: str, blender_exe: str) -> None:
    """Create a clean 100%-quad, sharp/seam-synced, UV-unwrapped cube fixture in Blender 5.2."""
    script = (
        "import math, bpy, bmesh\n"
        "bpy.ops.wm.read_factory_settings(use_empty=True)\n"
        "bm = bmesh.new()\n"
        "bmesh.ops.create_cube(bm, size=1.0)\n"
        "uv_layer = bm.loops.layers.uv.new('UVMap')\n"
        "bm.edges.ensure_lookup_table()\n"
        "for e in bm.edges:\n"
        "    e.smooth = False\n"
        "    e.seam = True\n"
        "for fi, f in enumerate(bm.faces):\n"
        "    f.smooth = False\n"
        "    u0 = (fi % 3) * 0.3\n"
        "    v0 = (fi // 3) * 0.45\n"
        "    coords = [(u0, v0), (u0 + 0.25, v0), (u0 + 0.25, v0 + 0.25), (u0, v0 + 0.25)]\n"
        "    for loop, uv in zip(f.loops, coords):\n"
        "        loop[uv_layer].uv = uv\n"
        "me = bpy.data.meshes.new('CleanCubeMesh')\n"
        "bm.to_mesh(me)\n"
        "bm.free()\n"
        "obj = bpy.data.objects.new('CleanCube', me)\n"
        "bpy.context.scene.collection.objects.link(obj)\n"
        f"bpy.ops.wm.save_as_mainfile(filepath={os.path.abspath(blend_path)!r})\n"
    )
    proc = subprocess.run(
        [blender_exe, "-b", "--factory-startup", "--python-expr", script],
        capture_output=True,
        text=True,
        timeout=120,
    )
    if proc.returncode != 0 or not os.path.isfile(blend_path):
        raise RuntimeError(f"Failed to build synthetic fixture .blend: {proc.stderr[-400:]}")


def _create_crafted_blend(blend_path: str, blender_exe: str) -> None:
    """Create a beveled, metric-UV, Smart PBR v3 fixture in Blender 5.2 that passes Craft Audit v2."""
    blender_dir = os.path.join(ROOT, "kit", "blender")
    script = (
        "import sys, bpy, bmesh\n"
        f"sys.path.insert(0, {blender_dir!r})\n"
        "import pbr_smart_materials as PSM\n"
        "import uv_autoseam as UA\n"
        "bpy.ops.wm.read_factory_settings(use_empty=True)\n"
        "bm = bmesh.new()\n"
        "bmesh.ops.create_cube(bm, size=0.16)\n"
        "bmesh.ops.bevel(bm, geom=bm.edges[:], offset=0.0025, offset_type='OFFSET', segments=2, profile=0.55, affect='EDGES', clamp_overlap=True)\n"
        "uv_layer = bm.loops.layers.uv.new('UVMap')\n"
        "for f in bm.faces:\n"
        "    f.smooth = True\n"
        "    n = f.normal\n"
        "    ax, ay, az = abs(n.x), abs(n.y), abs(n.z)\n"
        "    for lp in f.loops:\n"
        "        p = lp.vert.co\n"
        "        if az >= ax and az >= ay:\n"
        "            lp[uv_layer].uv = (p.x + 0.08, p.y + 0.08)\n"
        "        elif ay >= ax and ay >= az:\n"
        "            lp[uv_layer].uv = (p.x + 0.08, p.z + 0.08)\n"
        "        else:\n"
        "            lp[uv_layer].uv = (p.y + 0.08, p.z + 0.08)\n"
        "me = bpy.data.meshes.new('CraftedBlockMesh')\n"
        "bm.to_mesh(me)\n"
        "bm.free()\n"
        "obj = bpy.data.objects.new('CraftedBlock', me)\n"
        "bpy.context.scene.collection.objects.link(obj)\n"
        "UA.enforce_metric_uv_scale(obj, texels_per_m=1024.0, unit_scale='meters')\n"
        "PSM.apply_smart_material(obj, 'anodized_gunmetal', wear=0.28, grime=0.22, name='CraftedGunmetal')\n"
        f"bpy.ops.wm.save_as_mainfile(filepath={os.path.abspath(blend_path)!r})\n"
    )
    proc = subprocess.run(
        [blender_exe, "-b", "--factory-startup", "--python-expr", script],
        capture_output=True,
        text=True,
        timeout=120,
    )
    if proc.returncode != 0 or not os.path.isfile(blend_path):
        raise RuntimeError(f"Failed to build crafted fixture .blend: {proc.stderr[-400:]}")


class TestColabCli(unittest.TestCase):
    def test_help_and_missing_subcommand(self):
        code, out, _ = _capture_main(colab_cli.main, ["--help"])
        self.assertEqual(code, 0)
        self.assertIn("colab_cli.py", out)

        code2, out2, _ = _capture_main(colab_cli.main, [])
        self.assertNotEqual(code2, 0)
        payload = _parse_contract_json(out2)
        self.assertEqual(payload["schema"], 1)
        self.assertEqual(payload["status"], "fail")
        self.assertIn("summary", payload)
        self.assertIn("next_action", payload)

    def test_status_json_contract_and_cpu_readiness(self):
        code, out, _ = _capture_main(colab_cli.main, ["status"])
        self.assertEqual(code, 0)
        payload = _parse_contract_json(out)
        self.assertEqual(payload["schema"], 1)
        self.assertEqual(payload["status"], "pass")
        self.assertTrue(payload["local_readiness"]["tier_0_1_cpu_ready"])
        self.assertFalse(payload["local_readiness"]["gpu_required"])
        self.assertEqual(payload["uvx_snippet"], "uvx git+https://github.com/googlecolab/colab-mcp")
        self.assertIn("configured", payload["colab_mcp"])
        self.assertIn("cycles_gpu_bake", payload["offloadable_tasks"])

    def test_bundle_worker_ingest_roundtrip(self):
        with tempfile.TemporaryDirectory() as tmp:
            in_file = os.path.join(tmp, "sample.txt")
            with open(in_file, "w", encoding="utf-8") as fh:
                fh.write("parallax v4 colab test payload\n")
            job_zip = os.path.join(tmp, "job.zip")
            result_zip = os.path.join(tmp, "result.zip")
            dest_dir = os.path.join(tmp, "ingested")

            # 1. Bundle via colab_cli
            code_b, out_b, _ = _capture_main(
                colab_cli.main,
                ["bundle", "cycles_gpu_bake", "--in", in_file, "--out", job_zip, "--job-id", "job_cli_rt1"],
            )
            self.assertEqual(code_b, 0, out_b)
            pb = _parse_contract_json(out_b)
            self.assertEqual(pb["status"], "pass")
            self.assertEqual(pb["job_id"], "job_cli_rt1")
            self.assertTrue(os.path.isfile(job_zip))

            # 2. Produce a genuine verified result zip via colab_worker dry-run
            wcode = colab_worker.main(["--job", job_zip, "--out", result_zip, "--dry-run"])
            self.assertEqual(wcode, 0)
            self.assertTrue(os.path.isfile(result_zip))

            # 3. Ingest with matching job_id -> PASS
            code_i, out_i, _ = _capture_main(
                colab_cli.main,
                ["ingest", result_zip, "--job-id", "job_cli_rt1", "--dest", dest_dir],
            )
            self.assertEqual(code_i, 0, out_i)
            pi = _parse_contract_json(out_i)
            self.assertEqual(pi["status"], "pass")
            self.assertEqual(pi["job_id"], "job_cli_rt1")
            self.assertTrue(pi["outputs"])

            # 4. Ingest with wrong job_id -> FAIL cleanly
            code_bad, out_bad, _ = _capture_main(
                colab_cli.main,
                ["ingest", result_zip, "--job-id", "wrong_id", "--dest", os.path.join(tmp, "bad")],
            )
            self.assertNotEqual(code_bad, 0)
            pbad = _parse_contract_json(out_bad)
            self.assertEqual(pbad["status"], "fail")


class TestTopoAndExport3dParsing(unittest.TestCase):
    def test_topo_cli_help_and_error_schema(self):
        code, out, _ = _capture_main(topo_cli.main, ["--help"])
        self.assertEqual(code, 0)
        self.assertIn("audit", out)
        self.assertIn("optimize", out)
        self.assertIn("bench", out)
        self.assertIn("stress", out)
        self.assertIn("craft", out)
        self.assertIn("critic", out)

        for argv in (
            ["audit", "nonexistent_fixture_xyz.blend"],
            ["craft", "nonexistent_fixture_xyz.blend"],
            ["critic", "nonexistent_fixture_xyz.blend", "--out", "strip.png"],
        ):
            code2, out2, _ = _capture_main(topo_cli.main, argv)
            self.assertNotEqual(code2, 0)
            p = _parse_contract_json(out2)
            self.assertEqual(p["schema"], 1)
            self.assertEqual(p["status"], "fail")

    def test_export3d_cli_help_and_error_schema(self):
        code, out, _ = _capture_main(export3d_cli.main, ["--help"])
        self.assertEqual(code, 0)
        self.assertIn("--engine", out)
        self.assertIn("--lods", out)
        self.assertIn("--collision", out)
        self.assertIn("--pbr-parity", out)

        code2, out2, _ = _capture_main(export3d_cli.main, ["missing.blend", "--name", "Foo", "--engine", "all"])
        self.assertNotEqual(code2, 0)
        p = _parse_contract_json(out2)
        self.assertEqual(p["schema"], 1)
        self.assertEqual(p["status"], "fail")


class TestBlenderCliIntegration(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.blender = find_blender()
        if not cls.blender or not os.path.isfile(cls.blender):
            raise unittest.SkipTest("Blender 5.2+ not installed")
        cls.tmp = tempfile.TemporaryDirectory()
        cls.fixture_blend = os.path.join(cls.tmp.name, "clean_cube.blend")
        _create_synthetic_blend(cls.fixture_blend, cls.blender)
        cls.crafted_blend = os.path.join(cls.tmp.name, "crafted_block.blend")
        _create_crafted_blend(cls.crafted_blend, cls.blender)

    @classmethod
    def tearDownClass(cls):
        if hasattr(cls, "tmp"):
            cls.tmp.cleanup()

    def test_topo_audit_and_optimize_on_synthetic_blend(self):
        audit_json = os.path.join(self.tmp.name, "audit.json")
        code, out, _ = _capture_main(
            topo_cli.main,
            ["audit", self.fixture_blend, "--unit-scale", "meters", "--json", audit_json, "--blender", self.blender],
        )
        self.assertEqual(code, 0, out)
        pa = _parse_contract_json(out)
        self.assertEqual(pa["schema"], 1)
        self.assertEqual(pa["status"], "pass")
        self.assertEqual(pa["passed_objects"], 1)
        self.assertEqual(pa["total_ngons"], 0)
        self.assertTrue(os.path.isfile(audit_json))

        opt_blend = os.path.join(self.tmp.name, "clean_cube_opt.blend")
        code_o, out_o, _ = _capture_main(
            topo_cli.main,
            [
                "optimize",
                self.fixture_blend,
                "--mode",
                "hard",
                "--holes",
                "--harmony",
                "--unit-scale",
                "meters",
                "--out",
                opt_blend,
                "--blender",
                self.blender,
            ],
        )
        self.assertEqual(code_o, 0, out_o)
        po = _parse_contract_json(out_o)
        self.assertEqual(po["status"], "pass")
        self.assertTrue(os.path.isfile(opt_blend))
        self.assertIn("retopo_hardsurface", po["modules_used"])

        stress_dir = os.path.join(self.tmp.name, "stress_out")
        code_s, out_s, _ = _capture_main(
            topo_cli.main,
            [
                "stress",
                self.fixture_blend,
                "--unit-scale",
                "meters",
                "--out-dir",
                stress_dir,
                "--skip-parity",
                "--blender",
                self.blender,
            ],
        )
        self.assertEqual(code_s, 0, out_s)
        ps = _parse_contract_json(out_s)
        self.assertEqual(ps["schema"], 1)
        self.assertEqual(ps["status"], "pass")
        self.assertEqual(ps["total_objects"], 1)
        self.assertEqual(ps["passed_objects"], 1)
        self.assertTrue(os.path.isfile(ps["taxonomy_json"]))

    def test_export3d_all_engines_lods_and_collision(self):
        exp_out = os.path.join(self.tmp.name, "exports_all")
        code, out, _ = _capture_main(
            export3d_cli.main,
            [
                self.fixture_blend,
                "--name",
                "TestCubeAsset",
                "--engine",
                "all",
                "--lods",
                "--collision",
                "--unit-scale",
                "meters",
                "--out",
                exp_out,
                "--blender",
                self.blender,
            ],
        )
        self.assertEqual(code, 0, out)
        pe = _parse_contract_json(out)
        self.assertEqual(pe["schema"], 1)
        self.assertEqual(pe["status"], "pass")
        self.assertEqual(sorted(pe["engines_emitted"]), ["godot4", "roblox", "unity", "unreal5"])
        self.assertTrue(os.path.isfile(pe["report_path"]))
        self.assertIsNotNone(pe["lods"])
        self.assertIsNotNone(pe["collision"])
        self.assertGreaterEqual(pe["collision"]["total_hulls"], 1)
        for sub in ("roblox", "godot4", "unreal5", "unity"):
            self.assertTrue(os.path.isdir(os.path.join(exp_out, sub)), f"Missing {sub} export dir")

    def test_topo_craft_and_critic_on_crafted_blend(self):
        craft_json = os.path.join(self.tmp.name, "craft_v2.json")
        code_c, out_c, _ = _capture_main(
            topo_cli.main,
            [
                "craft",
                self.crafted_blend,
                "--unit-scale",
                "meters",
                "--profile",
                "hardsurface",
                "--json",
                craft_json,
                "--blender",
                self.blender,
            ],
        )
        self.assertEqual(code_c, 0, out_c)
        pc = _parse_contract_json(out_c)
        self.assertEqual(pc["schema"], 1)
        self.assertEqual(pc["status"], "pass")
        self.assertGreaterEqual(pc["craft_score"], 75.0)
        self.assertIn(pc["grade"], ("A+", "A", "A-", "B+", "B", "B-"))
        self.assertIn("pillars", pc)
        self.assertIn("diagnostics", pc)
        self.assertIn("uv_distortion", pc["diagnostics"])
        self.assertIn("trim_grounding", pc["diagnostics"])
        self.assertIn("detail_rest_balance", pc["diagnostics"])
        self.assertIn("anti_ai_tells", pc)
        self.assertGreaterEqual(pc["diagnostics"]["uv_distortion"]["score"], 90.0)
        self.assertTrue(os.path.isfile(craft_json))

        strip_png = os.path.join(self.tmp.name, "critic_strip.png")
        code_v, out_v, _ = _capture_main(
            topo_cli.main,
            [
                "critic",
                self.crafted_blend,
                "--out",
                strip_png,
                "--res",
                "128",
                "--samples",
                "4",
                "--title",
                "CLI CRITIC TEST",
                "--blender",
                self.blender,
            ],
        )
        self.assertEqual(code_v, 0, out_v)
        pv = _parse_contract_json(out_v)
        self.assertEqual(pv["schema"], 1)
        self.assertEqual(pv["status"], "pass")
        self.assertTrue(os.path.isfile(strip_png))
        self.assertGreater(os.path.getsize(strip_png), 1024)
        self.assertEqual(pv["width"], 128 * 5 + 3 * 4)
        self.assertEqual(len(pv["panels"]), 5)

    def test_make_local_cpu_v52_pbr_uv_and_craft_diagnostics(self):
        local_dir = os.path.join(self.tmp.name, "local_gauge")
        res = MK.build_local_make_asset(
            "zz_v52_gauge",
            "industrial brass pressure gauge",
            local_dir,
            tier="prop",
            emit_diagnostic=False,
        )
        self.assertTrue(res.get("ok"), res)
        self.assertEqual(res.get("pbr_defaults"), {"wear": 0.28, "grime": 0.22})
        self.assertTrue(res.get("uv_metric_enforced"))
        self.assertIsNone(res.get("diagnostic_strip_path"))
        ca = res.get("craft_audit") or {}
        self.assertGreaterEqual(float(ca.get("craft_score", 0.0)), 75.0)
        diags = ca.get("diagnostics") or {}
        for dk in ("uv_distortion", "trim_grounding", "detail_rest_balance"):
            self.assertIn(dk, diags)
        self.assertGreaterEqual(float(diags["uv_distortion"]["score"]), 90.0)

        # Verify stage_look_v4 records Craft Audit v2 diagnostics into craft_audit.json & r.facts["v4_look"]["craft_audit"]
        run_dir = os.path.join(self.tmp.name, "make_look_run")
        os.makedirs(run_dir, exist_ok=True)
        r = MK.Run.__new__(MK.Run)
        r.name, r.obj, r.tier, r.private, r.fresh = "zz_v52_gauge", "industrial brass pressure gauge", "prop", False, False
        r.engine = None
        r.emit_diagnostic = False
        r.budget, r.t0 = 600, __import__("time").time()
        r.dir = run_dir
        r.stages, r.facts = {}, {"category": "generic", "local_asset": res}
        r.log = open(os.path.join(run_dir, "make.log"), "w", encoding="utf-8")
        try:
            with contextlib.redirect_stdout(io.StringIO()):
                MK.stage_look_v4(r, built=False)
        finally:
            r.log.close()
        craft_json = os.path.join(run_dir, "craft_audit.json")
        self.assertTrue(os.path.isfile(craft_json))
        with open(craft_json, encoding="utf-8") as fh:
            saved_ca = json.load(fh)
        for dk in ("uv_distortion", "trim_grounding", "detail_rest_balance"):
            self.assertIn(dk, saved_ca.get("diagnostics") or {})
            self.assertIn(dk, r.facts["v4_look"]["craft_audit"].get("diagnostics") or {})
        self.assertTrue(r.stages["look"]["modules"]["craft_audit"]["ran"])


class TestMakeV4Wiring(unittest.TestCase):
    def _make_run(self, tmp, obj="a wooden chair", category="generic", engine=None):
        r = MK.Run.__new__(MK.Run)
        r.name, r.obj, r.tier, r.private, r.fresh = "zz_v4_test", obj, "prop", False, False
        r.engine = engine
        r.budget, r.t0 = 600, __import__("time").time()
        r.dir = tmp
        r.stages, r.facts = {}, {"category": category}
        r.log = open(os.path.join(tmp, "make.log"), "w", encoding="utf-8")
        return r

    def test_v4_topo_plan_hard_vs_organic_and_fallback(self):
        with tempfile.TemporaryDirectory() as tmp:
            r_hard = self._make_run(tmp, obj="Glock 17", category="pistol")
            plan_hard = MK.v4_topo_plan(r_hard)
            self.assertEqual(plan_hard["mode"], "hard")
            self.assertIn("retopo_hardsurface", plan_hard["modules"])
            self.assertIn("topo_holes", plan_hard["modules"])
            self.assertIn("topo_harmony", plan_hard["modules"])
            self.assertFalse(plan_hard["fallback"])

            r_org = self._make_run(tmp, obj="a wooden chair", category="generic")
            plan_org = MK.v4_topo_plan(r_org)
            self.assertEqual(plan_org["mode"], "organic")
            self.assertIn("retopo_organic", plan_org["modules"])

            with mock.patch.object(MK, "v4_module_available", return_value=False):
                plan_fb = MK.v4_topo_plan(r_hard)
                self.assertTrue(plan_fb["fallback"])
            r_hard.log.close()
            r_org.log.close()

    def test_v4_stages_maintain_100pct_module_coverage(self):
        with tempfile.TemporaryDirectory() as tmp:
            r = self._make_run(tmp, engine="all")
            with contextlib.redirect_stdout(io.StringIO()):
                # Cover know, gather, candidates, tournament, mechanism as skipped
                for st in ("know", "gather", "candidates", "tournament", "mechanism"):
                    for m in MK.MODULES[st]:
                        r.mod(st, m, False, "unit test stub")
                # Exercise real stage_fit (no winner), stage_surface_all, stage_look (no mesh)
                MK.stage_fit(r)
                MK.stage_surface_all(r)
                MK.stage_look(r)
                rep = r.write(True, "v4 coverage check")
            r.log.close()
            self.assertTrue(rep["ok"], rep["uncovered"])
            self.assertEqual(rep["uncovered"], [])

    def test_stage_look_v4_invokes_topo_and_export3d_when_built(self):
        with tempfile.TemporaryDirectory() as tmp:
            r = self._make_run(tmp, engine="all")
            calls = []
            r.kit = lambda args, timeout=0: (calls.append(args) or (True, [{"summary": "ok"}], 0.1))
            orig_repo = MK.REPO
            MK.REPO = tmp
            try:
                blend_dir = os.path.join(tmp, "build", "models")
                os.makedirs(blend_dir, exist_ok=True)
                with open(os.path.join(blend_dir, f"{r.name}.blend"), "wb") as fh:
                    fh.write(b"BLENDER")
                with mock.patch.object(MK, "v4_module_available", return_value=True):
                    with contextlib.redirect_stdout(io.StringIO()):
                        MK.stage_look_v4(r, built=True)
            finally:
                MK.REPO = orig_repo
                r.log.close()
            cmds = [c[0] for c in calls]
            self.assertIn("topo", cmds)
            self.assertIn("export3d", cmds)
            self.assertTrue(r.stages["look"]["modules"]["topo_audit"]["ran"])
            self.assertTrue(r.stages["look"]["modules"]["engine_export"]["ran"])
            self.assertTrue(r.stages["look"]["modules"]["lod_chain"]["ran"])
            self.assertTrue(r.stages["look"]["modules"]["collision_build"]["ran"])

    def test_make_rejects_invalid_engine(self):
        code, out, _ = _capture_main(MK.main, ["zz_eng_bad", "a wooden chair", "--engine", "invalid_engine"])
        self.assertNotEqual(code, 0)
        p = _parse_contract_json(out)
        self.assertEqual(p["status"], "fail")
        self.assertIn("--engine", p["summary"])


class TestLuneCliCommands(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.lune = shutil.which("lune")
        if not cls.lune:
            raise unittest.SkipTest("lune CLI not found on PATH")

    def _run_lune(self, *args, timeout=300):
        return subprocess.run(
            [self.lune, "run", "kit", *args],
            cwd=ROOT,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=timeout,
        )

    def test_lune_colab_status(self):
        proc = self._run_lune("colab", "status")
        self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
        self.assertIn("Tier 0-1 local CPU ready", proc.stdout)

    def test_lune_design_maquette_help(self):
        proc = self._run_lune("design", "maquette", "--help")
        self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
        self.assertIn("design maquette", proc.stdout)
        self.assertIn("--backend cpu|colab|trellis2", proc.stdout)

    def test_lune_export3d_help(self):
        proc = self._run_lune("export3d", "--help")
        self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
        self.assertIn("export3d", proc.stdout)
        self.assertIn("roblox|godot4|unreal5|unity|all", proc.stdout)

    def test_lune_topo_help(self):
        proc = self._run_lune("topo", "--help")
        self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
        self.assertIn("topo craft", proc.stdout)
        self.assertIn("topo critic", proc.stdout)

    def test_lune_topo_bench_single_asset(self):
        blender = find_blender()
        if not blender or not os.path.isfile(blender):
            self.skipTest("Blender 5.2+ not installed")
        proc = self._run_lune("topo", "bench", "--assets", "cad_machined_bracket", timeout=300)
        self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
        self.assertIn("1/1 benchmark asset(s) passed", proc.stdout)


if __name__ == "__main__":
    unittest.main()
