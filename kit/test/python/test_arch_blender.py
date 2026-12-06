"""test_arch_blender.py — Tests for hybrid CC0 PBR scan trim compiler (`trims_pbr.py`),
Blender bmesh hero builder (`arch_blender.py`), and `meshes_blender.py` `"arch_module"` dispatch.
"""

import base64
import copy
import json
import os
import shutil
import struct
import subprocess
import sys
import tempfile
import unittest

import numpy as np

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.abspath(os.path.join(HERE, "..", "..", ".."))
WORLD_DIR = os.path.join(ROOT, "kit", "world")
KIT_DIR = os.path.join(ROOT, "kit")

if KIT_DIR not in sys.path:
    sys.path.insert(0, KIT_DIR)
if WORLD_DIR not in sys.path:
    sys.path.insert(0, WORLD_DIR)

import arch_kit  # noqa: E402
import blender_path  # noqa: E402
import trims_pbr  # noqa: E402

ARCH_BLENDER = os.path.join(WORLD_DIR, "arch_blender.py")
MESHES_BLENDER = os.path.join(WORLD_DIR, "meshes_blender.py")
BLENDER = blender_path.find_blender() or shutil.which("blender")


def _parse_verdict(stdout):
    for line in reversed(stdout.splitlines()):
        s = line.strip()
        if s.startswith("{") and '"status"' in s:
            return json.loads(s)
    return None


def _run_blender(script_path, extra_args, timeout=240):
    cmd = [
        BLENDER,
        "-b",
        "--factory-startup",
        "--python-exit-code",
        "2",
        "-P",
        script_path,
        "--",
    ] + list(extra_args)
    return subprocess.run(
        cmd,
        cwd=ROOT,
        capture_output=True,
        text=True,
        timeout=timeout,
        encoding="utf-8",
        errors="replace",
    )


class TrimsPbrTests(unittest.TestCase):
    def test_offline_procedural_trims_valid_png_and_budget(self):
        with tempfile.TemporaryDirectory() as td:
            # 1024x1024 full resolution check on japanese_timber
            out_jt = os.path.join(td, "jt")
            res = trims_pbr.compile_trim_sheets(
                "japanese_timber",
                out_dir=out_jt,
                size=1024,
                materials_dir=os.path.join(td, "empty_cache"),
            )
            self.assertEqual(res["style"], "japanese_timber")
            self.assertEqual(res["size"], 1024)
            self.assertLessEqual(res["map_count"], 6)
            self.assertEqual(set(res["sheets"].keys()), {"primary", "secondary"})

            for skey, sdata in res["sheets"].items():
                self.assertEqual(sdata["color"].shape, (1024, 1024, 3))
                self.assertEqual(sdata["normal"].shape, (1024, 1024, 3))
                self.assertEqual(sdata["roughness"].shape, (1024, 1024))
                # Tangent-space normal Z channel must point outward (> 128 on average)
                self.assertGreater(float(sdata["normal"][:, :, 2].mean()), 180.0)
                for sname, src in sdata["sources"].items():
                    self.assertEqual(src["mode"], "procedural", (skey, sname))
                for mname, fpath in sdata["paths"].items():
                    self.assertTrue(os.path.isfile(fpath), (skey, mname))
                    with open(fpath, "rb") as fh:
                        self.assertEqual(fh.read(8), b"\x89PNG\r\n\x1a\n")
                    decoded = trims_pbr.read_png(fpath)
                    expected_shape = (1024, 1024) if mname == "roughness" else (1024, 1024, 3)
                    self.assertEqual(decoded.shape, expected_shape)

            # Quick check on cyberpunk_concrete ensure_trim_sheets caching
            out_cp = os.path.join(td, "cp")
            paths1, wrote1 = trims_pbr.ensure_trim_sheets(
                "cyberpunk_concrete",
                out_dir=out_cp,
                size=256,
                materials_dir=os.path.join(td, "empty_cache"),
            )
            paths2, wrote2 = trims_pbr.ensure_trim_sheets(
                "cyberpunk_concrete",
                out_dir=out_cp,
                size=256,
                materials_dir=os.path.join(td, "empty_cache"),
            )
            self.assertTrue(wrote1)
            self.assertFalse(wrote2)
            self.assertEqual(paths1, paths2)
            self.assertEqual(sum(len(v) for v in paths1.values()), 6)

    def test_mock_cached_scan_compositing_and_dx_normal_flip_and_fallback(self):
        with tempfile.TemporaryDirectory() as td:
            cache_dir = os.path.join(td, "materials")

            # Mock scan 1: OpenGL normal + distinct teal color + low roughness
            s1_dir = os.path.join(cache_dir, "MockStone01")
            os.makedirs(s1_dir, exist_ok=True)
            col1 = np.full((64, 64, 3), [40, 190, 210], dtype=np.uint8)
            nrm1 = np.full((64, 64, 3), [128, 170, 250], dtype=np.uint8)
            rgh1 = np.full((64, 64), 60, dtype=np.uint8)
            trims_pbr.write_png(os.path.join(s1_dir, "MockStone01_1K_Color.png"), col1)
            trims_pbr.write_png(os.path.join(s1_dir, "MockStone01_1K_NormalGL.png"), nrm1)
            trims_pbr.write_png(os.path.join(s1_dir, "MockStone01_1K_Roughness.png"), rgh1)

            # Mock scan 2: DirectX normal (green=40 -> flipped GL green ~215) + warm copper color
            s2_dir = os.path.join(cache_dir, "MockMetal02@1K")
            os.makedirs(s2_dir, exist_ok=True)
            col2 = np.full((64, 64, 3), [210, 110, 45], dtype=np.uint8)
            nrm2_dx = np.full((64, 64, 3), [128, 40, 245], dtype=np.uint8)
            rgh2 = np.full((64, 64), 95, dtype=np.uint8)
            trims_pbr.write_png(os.path.join(s2_dir, "MockMetal02_1K_Color.png"), col2)
            trims_pbr.write_png(os.path.join(s2_dir, "MockMetal02_1K_NormalDX.png"), nrm2_dx)
            trims_pbr.write_png(os.path.join(s2_dir, "MockMetal02_1K_Roughness.png"), rgh2)

            # Custom style pack referencing cached scans + one missing scan for fallback check
            pack = copy.deepcopy(arch_kit.load_style("medieval_stone"))
            for st in pack["trim_sheets"]["primary"]["strips"]:
                if st["name"] == "wall":
                    st["scan"] = "MockStone01"
                elif st["name"] == "plinth":
                    st["scan"] = "MissingOfflineScan999"
            for st in pack["trim_sheets"]["secondary"]["strips"]:
                if st["name"] == "metal":
                    st["scan_id"] = "MockMetal02"

            out_dir = os.path.join(td, "out")
            old_env = os.environ.get("KIT_MATERIALS")
            os.environ["KIT_MATERIALS"] = cache_dir
            try:
                res = trims_pbr.compile_trim_sheets(pack, out_dir=out_dir, size=256)
            finally:
                if old_env is None:
                    os.environ.pop("KIT_MATERIALS", None)
                else:
                    os.environ["KIT_MATERIALS"] = old_env

            self.assertLessEqual(res["map_count"], 6)
            p_sheet = res["sheets"]["primary"]
            s_sheet = res["sheets"]["secondary"]

            # Verify scan vs fallback status
            self.assertEqual(p_sheet["sources"]["wall"]["mode"], "scan")
            self.assertEqual(p_sheet["sources"]["wall"]["scan_id"], "MockStone01")
            self.assertFalse(p_sheet["sources"]["wall"]["normal_is_dx"])
            self.assertEqual(p_sheet["sources"]["plinth"]["mode"], "procedural")
            self.assertTrue(p_sheet["sources"]["plinth"]["fallback"])
            self.assertEqual(s_sheet["sources"]["metal"]["mode"], "scan")
            self.assertTrue(s_sheet["sources"]["metal"]["normal_is_dx"])

            # Verify composited pixels in wall strip match MockStone01
            w_info = p_sheet["layout"]["wall"]
            wt, wh = w_info["top_px"], w_info["height_px"]
            wall_col = p_sheet["color"][wt : wt + wh]
            wall_rgh = p_sheet["roughness"][wt : wt + wh]
            self.assertAlmostEqual(float(wall_col[:, :, 0].mean()), 40.0, delta=2.0)
            self.assertAlmostEqual(float(wall_col[:, :, 1].mean()), 190.0, delta=2.0)
            self.assertAlmostEqual(float(wall_col[:, :, 2].mean()), 210.0, delta=2.0)
            self.assertAlmostEqual(float(wall_rgh.mean()), 60.0, delta=2.0)

            # Verify MockMetal02 DX normal green channel was flipped (40 -> ~215, > 170)
            m_info = s_sheet["layout"]["metal"]
            mt, mh = m_info["top_px"], m_info["height_px"]
            metal_col = s_sheet["color"][mt : mt + mh]
            metal_nrm = s_sheet["normal"][mt : mt + mh]
            self.assertAlmostEqual(float(metal_col[:, :, 0].mean()), 210.0, delta=2.0)
            self.assertGreater(float(metal_nrm[:, :, 1].mean()), 170.0)

            # All 6 output PNGs readable without PIL
            for skey in ("primary", "secondary"):
                for mname, fpath in res["sheets"][skey]["paths"].items():
                    arr = trims_pbr.read_png(fpath)
                    self.assertEqual(arr.shape[:2], (256, 256))


@unittest.skipUnless(BLENDER and os.path.isfile(BLENDER), "Blender executable not found")
class ArchBlenderHeadlessTests(unittest.TestCase):
    def _assert_mesh_json_valid(self, mj_path, min_span=None):
        self.assertTrue(os.path.isfile(mj_path), f"Missing mesh.json: {mj_path}")
        with open(mj_path, encoding="utf-8") as fh:
            data = json.load(fh)
        tris = int(data["tris"])
        self.assertGreater(tris, 0, mj_path)
        self.assertLess(tris, arch_kit.MAX_TRIS, mj_path)

        pos = struct.unpack(f"<{tris * 9}f", base64.b64decode(data["position"]))
        nrm = struct.unpack(f"<{tris * 9}f", base64.b64decode(data["normal"]))
        uvs = struct.unpack(f"<{tris * 6}f", base64.b64decode(data["uv"]))
        self.assertEqual(len(pos), tris * 9)
        self.assertEqual(len(nrm), tris * 9)
        self.assertEqual(len(uvs), tris * 6)
        self.assertTrue(all(np.isfinite(pos)))
        self.assertTrue(all(np.isfinite(nrm)))
        self.assertTrue(all(0.0 <= v <= 1.0 for v in uvs[1::2]), f"UV v out of [0,1] in {mj_path}")

        lo, hi = data["min"], data["max"]
        for axis in range(3):
            self.assertGreater(hi[axis], lo[axis], (mj_path, axis, lo, hi))
        if min_span:
            for axis, expected in enumerate(min_span):
                if expected is not None:
                    self.assertGreaterEqual(hi[axis] - lo[axis], expected - 0.05, (mj_path, axis, lo, hi))
        return data

    def _assert_portal_open_center(self, mj_path, cx, cy):
        """Verify no exported triangle blocks a ray straight through the doorway center (cx, cy)."""
        with open(mj_path, encoding="utf-8") as fh:
            data = json.load(fh)
        tris = int(data["tris"])
        pos = np.frombuffer(base64.b64decode(data["position"]), dtype="<f4").reshape(tris, 3, 3)
        eye = np.array([cx, cy, 4.0], dtype=np.float64)
        direction = np.array([0.0, 0.0, -1.0], dtype=np.float64)
        for tri in pos:
            a, b, c = tri[0].astype(np.float64), tri[1].astype(np.float64), tri[2].astype(np.float64)
            e1, e2 = b - a, c - a
            h = np.cross(direction, e2)
            det = float(e1 @ h)
            if abs(det) < 1e-10:
                continue
            s = eye - a
            u = float(s @ h) / det
            if u < 0.0 or u > 1.0:
                continue
            q = np.cross(s, e1)
            v = float(direction @ q) / det
            if v < 0.0 or u + v > 1.0:
                continue
            t = float(e2 @ q) / det
            if 0.0 < t < 10.0:
                self.fail(f"Portal doorway blocked at ({cx}, {cy}) by triangle {tri.tolist()} in {mj_path}")

    def test_arch_blender_cli_multiple_styles_and_modules(self):
        with tempfile.TemporaryDirectory() as td:
            # 1. japanese_timber: portal_8 (with preview) + window_4 + roof_4
            jt_out = os.path.join(td, "japanese_timber")
            r_jt = _run_blender(
                ARCH_BLENDER,
                [
                    "--style", "japanese_timber",
                    "--modules", "portal_8,window_4,roof_4",
                    "--out", jt_out,
                    "--size", "512",
                    "--preview-res", "128",
                    "--preview-samples", "4",
                ],
            )
            self.assertEqual(r_jt.returncode, 0, (r_jt.stderr or r_jt.stdout)[-1000:])
            v_jt = _parse_verdict(r_jt.stdout)
            self.assertIsNotNone(v_jt, r_jt.stdout[-600:])
            self.assertEqual(v_jt["status"], "pass", v_jt)
            self.assertEqual(v_jt["count"], 3)

            # Verify <= 6 trim maps written for japanese_timber
            trim_pngs = [f for f in os.listdir(jt_out) if f.startswith("arch_japanese_timber_") and f.endswith(".png") and not f.endswith(".preview.png")]
            self.assertEqual(len(trim_pngs), 6, trim_pngs)

            pack_jt = arch_kit.load_style("japanese_timber")
            for mod_res in v_jt["modules"]:
                self.assertLess(mod_res["tris"], arch_kit.MAX_TRIS)
                self.assertGreater(mod_res["tris"], 0)
                self.assertGreater(mod_res["beveled_edge_ratio"], 0.2)
                self.assertTrue(35.0 <= mod_res["px_per_stud"] <= 70.0)
                self.assertTrue(os.path.isfile(mod_res["preview"]))
                with open(mod_res["preview"], "rb") as fh:
                    self.assertEqual(fh.read(8), b"\x89PNG\r\n\x1a\n")
                for pname, pinfo in mod_res["parts"].items():
                    self.assertTrue(os.path.isfile(pinfo["fbx"]), pname)
                    with open(pinfo["fbx"], "rb") as fh:
                        self.assertTrue(fh.read(18).startswith(b"Kaydara FBX Binary"), pname)
                    min_span = (
                        [2.0 * pack_jt["grid"], pack_jt["floor_height"], pack_jt["wall_thickness"]]
                        if mod_res["module"] == "portal_8" and pname == mod_res["name"]
                        else None
                    )
                    self._assert_mesh_json_valid(pinfo["mesh_json"], min_span=min_span)
                    if mod_res["module"] == "portal_8":
                        self._assert_portal_open_center(pinfo["mesh_json"], pack_jt["grid"], 4.0)

            # 2. cyberpunk_concrete + medieval_stone (no-preview for fast coverage of all 8 core modules)
            cp_out = os.path.join(td, "cyberpunk_concrete")
            r_cp = _run_blender(
                ARCH_BLENDER,
                [
                    "--style", "cyberpunk_concrete",
                    "--modules", "portal_8,window_4,parapet_4,wall_4",
                    "--out", cp_out,
                    "--size", "512",
                    "--no-preview",
                ],
            )
            self.assertEqual(r_cp.returncode, 0, (r_cp.stderr or r_cp.stdout)[-1000:])
            v_cp = _parse_verdict(r_cp.stdout)
            self.assertEqual(v_cp["status"], "pass", v_cp)
            for mod_res in v_cp["modules"]:
                self.assertLess(mod_res["tris"], arch_kit.MAX_TRIS)
                self.assertGreater(mod_res["beveled_edge_ratio"], 0.2)
                for pinfo in mod_res["parts"].values():
                    self.assertTrue(os.path.isfile(pinfo["fbx"]))
                    self._assert_mesh_json_valid(pinfo["mesh_json"])

            ms_out = os.path.join(td, "medieval_stone")
            r_ms = _run_blender(
                ARCH_BLENDER,
                [
                    "--style", "medieval_stone",
                    "--modules", "portal_8,plinth_4,cornice_4,pilaster_1",
                    "--out", ms_out,
                    "--size", "512",
                    "--no-preview",
                ],
            )
            self.assertEqual(r_ms.returncode, 0, (r_ms.stderr or r_ms.stdout)[-1000:])
            v_ms = _parse_verdict(r_ms.stdout)
            self.assertEqual(v_ms["status"], "pass", v_ms)
            for mod_res in v_ms["modules"]:
                self.assertLess(mod_res["tris"], arch_kit.MAX_TRIS)
                self.assertGreater(mod_res["beveled_edge_ratio"], 0.2)
                for pinfo in mod_res["parts"].values():
                    self.assertTrue(os.path.isfile(pinfo["fbx"]))
                    self._assert_mesh_json_valid(pinfo["mesh_json"])

    def test_meshes_blender_arch_module_recipe_dispatch_and_existing_kind_parity(self):
        with tempfile.TemporaryDirectory() as td:
            recipes = [
                {
                    "name": "sand_wall",
                    "kind": "arch_module",
                    "style": "desert_sandstone",
                    "module": "wall_4",
                    "sheet_size": 512,
                },
                {
                    "name": "scifi_portal",
                    "kind": "arch_module",
                    "style": "scifi_industrial",
                    "module": "portal_8",
                    "sheet_size": 512,
                },
                {
                    "name": "modern_win",
                    "kind": "arch_module",
                    "style": "modern_urban",
                    "module": "window_4",
                    "sheet_size": 512,
                },
                {
                    "name": "boulder_smoke",
                    "kind": "rock",
                    "size": [6, 4, 5],
                    "seed": 3,
                },
            ]
            rec_path = os.path.join(td, "recipes.json")
            out_dir = os.path.join(td, "out")
            with open(rec_path, "w", encoding="utf-8") as fh:
                json.dump(recipes, fh)

            r = _run_blender(MESHES_BLENDER, [rec_path, out_dir])
            self.assertEqual(r.returncode, 0, (r.stderr or r.stdout)[-1200:])
            verdict = _parse_verdict(r.stdout)
            self.assertIsNotNone(verdict, r.stdout[-600:])
            self.assertEqual(verdict["status"], "pass", verdict)

            reg_path = os.path.join(out_dir, "meshes.json")
            self.assertTrue(os.path.isfile(reg_path))
            with open(reg_path, encoding="utf-8") as fh:
                reg = json.load(fh)

            # All 3 arch_module assets + rock registered cleanly
            for name, style, mod in (
                ("sand_wall", "desert_sandstone", "wall_4"),
                ("scifi_portal", "scifi_industrial", "portal_8"),
                ("modern_win", "modern_urban", "window_4"),
            ):
                self.assertIn(name, reg)
                entry = reg[name]
                self.assertEqual(entry["kind"], "arch_module")
                self.assertEqual(entry["style"], style)
                self.assertEqual(entry["module"], mod)
                self.assertLess(entry["total_tris"], arch_kit.MAX_TRIS)
                self.assertGreater(entry["beveled_edge_ratio"], 0.2)
                self.assertTrue(35.0 <= entry["px_per_stud"] <= 70.0)
                self.assertTrue(os.path.isfile(os.path.join(out_dir, name + ".fbx")))
                self.assertTrue(os.path.isfile(os.path.join(out_dir, name + ".preview.png")))
                self.assertFalse(os.path.isdir(os.path.join(out_dir, name + ".fbm")))
                self._assert_mesh_json_valid(os.path.join(out_dir, name + ".mesh.json"))
                for extra_part in entry.get("parts") or []:
                    self.assertIn(extra_part, reg)
                    self.assertEqual(reg[extra_part]["kind"], "arch_module_part")
                    self.assertTrue(os.path.isfile(os.path.join(out_dir, extra_part + ".fbx")))
                    self._assert_mesh_json_valid(os.path.join(out_dir, extra_part + ".mesh.json"))

            # Existing rock kind unbroken
            self.assertIn("boulder_smoke", reg)
            self.assertEqual(reg["boulder_smoke"]["kind"], "rock")
            self.assertTrue(os.path.isfile(os.path.join(out_dir, "boulder_smoke.fbx")))
            self.assertTrue(os.path.isfile(os.path.join(out_dir, "boulder_smoke.preview.png")))


if __name__ == "__main__":
    unittest.main()
