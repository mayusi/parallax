"""Unit tests for kit/vfx/parity_gate.py and kit/vfx/parity_spec.json."""

import contextlib
import io
import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest

import numpy as np
from PIL import Image

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.abspath(os.path.join(HERE, "..", "..", ".."))
PLAYER_JS = os.path.join(ROOT, "kit", "vfx", "player", "player.js")
sys.path.insert(0, os.path.join(HERE, "..", "..", "vfx"))
import gif_showcase as GS  # noqa: E402
import parity_gate as PG  # noqa: E402


def _save_frame(dirpath: str, name: str, arr: np.ndarray) -> None:
    os.makedirs(dirpath, exist_ok=True)
    Image.fromarray(np.clip(arr, 0, 255).astype(np.uint8)).save(os.path.join(dirpath, name))


def _make_scene_frame(h: int = 90, w: int = 160, peak: float = 180.0) -> np.ndarray:
    yy, xx = np.mgrid[0:h, 0:w]
    cy, cx = h / 2.0, w / 2.0
    dist = np.sqrt(((xx - cx) / 28.0) ** 2 + ((yy - cy) / 18.0) ** 2)
    glow = np.exp(-dist * dist)
    arr = np.zeros((h, w, 3), dtype=np.float64)
    arr[..., 0] = 18.0 + glow * peak
    arr[..., 1] = 20.0 + glow * (peak * 0.72)
    arr[..., 2] = 28.0 + glow * (peak * 0.35)
    return arr


class TestParityPreset(unittest.TestCase):
    def test_valid_preset_with_static_shell_passes(self):
        preset = {
            "version": 3,
            "duration": 1.2,
            "layers": [
                {"name": "slash", "kind": "mesh", "shape": "arc", "shell": "slash_crescent", "material": "Neon", "life": 0.4},
                {"name": "sparks", "kind": "sprite", "at": 0.1, "life": 0.5},
            ],
        }
        self.assertEqual(PG.validate_preset(preset), [])

    def test_erode_is_hard_banned(self):
        preset = {
            "version": 3,
            "duration": 1.0,
            "layers": [{"name": "dissolving_ring", "kind": "mesh", "shape": "ring", "erode": [0.5, 1.0], "life": 0.5}],
        }
        problems = PG.validate_preset(preset)
        self.assertEqual(len(problems), 1)
        self.assertIn("mesh.erode", problems[0])

    def test_seq_pivot_base_and_bad_material_are_banned(self):
        preset = {
            "version": 3,
            "duration": 1.0,
            "layers": [
                {"name": "seq_bad", "kind": "mesh", "shape": "seq", "pivot": "base", "material": "Wood", "surface": 1},
            ],
        }
        problems = PG.validate_preset(preset)
        self.assertTrue(any("mesh.seq_pivot_base" in p for p in problems), problems)
        self.assertTrue(any("unsupported mesh material" in p for p in problems), problems)
        self.assertTrue(any("surface requires a texture" in p for p in problems), problems)

    def test_vertex_fade_keys_in_mesh_params_are_banned(self):
        preset = {
            "version": 3,
            "duration": 1.0,
            "layers": [
                {
                    "name": "faded_shell",
                    "kind": "mesh",
                    "shape": "flame",
                    "params": {"fadeIn": 0.2, "fadeSides": 1.5},
                    "life": 0.6,
                },
                {
                    "name": "zero_fade_ok",
                    "kind": "mesh",
                    "shape": "ring",
                    "params": {"fadeIn": 0, "fadeOut": 0},
                    "life": 0.4,
                },
                {
                    "name": "sfx",
                    "kind": "sound",
                    "fadeIn": 0.1,
                    "fadeOut": 0.2,
                },
            ],
        }
        problems = PG.validate_preset(preset)
        self.assertEqual(len(problems), 1, problems)
        self.assertIn("mesh.vertex_fade", problems[0])
        self.assertIn("fadeIn", problems[0])
        self.assertIn("fadeSides", problems[0])

    def test_textured_mesh_without_surface_emits_parity_warning(self):
        bare_tex = {
            "version": 3,
            "duration": 1.0,
            "layers": [
                {"name": "ring_tex", "kind": "mesh", "shape": "ring", "texture": "streaks", "life": 0.5},
            ],
        }
        checked = PG.check_preset(bare_tex)
        self.assertEqual(checked["problems"], [])
        self.assertEqual(len(checked["warnings"]), 1)
        self.assertIn("mesh.texture_without_surface", checked["warnings"][0])

        with_surface = {
            "version": 3,
            "duration": 1.0,
            "layers": [
                {"name": "ring_tex", "kind": "mesh", "shape": "ring", "texture": "streaks", "surface": 1, "life": 0.5},
            ],
        }
        checked_ok = PG.check_preset(with_surface)
        self.assertEqual(checked_ok["problems"], [])
        self.assertEqual(checked_ok["warnings"], [])

    def test_cli_preset_reports_warnings_and_exits_zero_without_violations(self):
        with tempfile.TemporaryDirectory() as tmp:
            p = os.path.join(tmp, "warn.json")
            with open(p, "w", encoding="utf-8") as fh:
                json.dump({"layers": [{"name": "m", "kind": "mesh", "texture": "fire"}]}, fh)
            buf = io.StringIO()
            with contextlib.redirect_stdout(buf):
                rc = PG.main(["preset", p])
            self.assertEqual(rc, 0)
            verdict = json.loads(buf.getvalue().strip().splitlines()[-1])
            self.assertEqual(verdict["status"], "pass")
            self.assertEqual(verdict["problems"], [])
            self.assertEqual(len(verdict["warnings"]), 1)
            self.assertIn("mesh.texture_without_surface", verdict["warnings"][0])

    def test_cli_preset_exits_nonzero_on_vertex_fade(self):
        with tempfile.TemporaryDirectory() as tmp:
            p = os.path.join(tmp, "fade.json")
            with open(p, "w", encoding="utf-8") as fh:
                json.dump({"layers": [{"name": "m", "kind": "mesh", "params": {"fadeOut": 0.3}}]}, fh)
            buf = io.StringIO()
            with contextlib.redirect_stdout(buf):
                rc = PG.main(["preset", p])
            self.assertEqual(rc, 1)
            verdict = json.loads(buf.getvalue().strip().splitlines()[-1])
            self.assertEqual(verdict["status"], "fail")
            self.assertTrue(any("mesh.vertex_fade" in msg for msg in verdict["problems"]))

    def test_pov_keys_are_recognized_and_range_validated(self):
        good = {
            "version": 3,
            "duration": 1.0,
            "layers": [
                {
                    "name": "ring_pov",
                    "kind": "mesh",
                    "shape": "ring",
                    "edgeFade": 0.25,
                    "povTilt": 0.35,
                    "life": 0.5,
                },
                {
                    "name": "cards_fb",
                    "kind": "mesh",
                    "shape": "cards",
                    "texture": "plasma_fb",
                    "surface": 1,
                    "flipbook": {"layout": "4x4", "mode": "OneShot", "fps": 18},
                    "life": 0.5,
                },
                {
                    "name": "ground_smoke",
                    "kind": "sprite",
                    "orientation": "FacingCameraWorldUp",
                    "groundLift": 2.5,
                    "life": 0.6,
                },
            ],
        }
        checked = PG.check_preset(good)
        self.assertEqual(checked["problems"], [], checked)
        self.assertEqual(checked["warnings"], [], checked)

        bad = {
            "version": 3,
            "duration": 1.0,
            "layers": [
                {"name": "m_bad", "kind": "mesh", "edgeFade": 1.5, "povTilt": -0.2},
                {"name": "s_bad", "kind": "sprite", "groundLift": -1.0},
                {"name": "s_bool", "kind": "sprite", "groundLift": True},
            ],
        }
        problems = PG.validate_preset(bad)
        self.assertTrue(any("edgeFade" in p for p in problems), problems)
        self.assertTrue(any("povTilt" in p for p in problems), problems)
        self.assertEqual(sum("groundLift" in p for p in problems), 2, problems)

    def test_slash_split_yutapon_debris_and_stage_modes_validated(self):
        good = {
            "version": 3,
            "duration": 1.4,
            "booth": {"stage": "duel", "targetPos": [0, 0, -14]},
            "layers": [
                {"name": "cut", "kind": "impact", "impactMode": "slash_split", "at": 0.6, "life": 0.08},
                {"name": "cubes", "kind": "debris", "style": "yutapon", "at": 0.6, "life": 0.7, "count": 12},
                {"name": "shards", "kind": "debris", "style": "shard", "at": 0.65, "life": 0.6, "count": 8},
            ],
        }
        checked = PG.check_preset(good)
        self.assertEqual(checked["problems"], [], checked)
        self.assertEqual(checked["warnings"], [], checked)

        bad = {
            "version": 3,
            "duration": 1.0,
            "booth": {"stage": "stadium_bogus"},
            "layers": [
                {"name": "cubes", "kind": "debris", "style": "jelly"},
            ],
        }
        probs = PG.validate_preset(bad)
        self.assertTrue(any("booth.stage" in p for p in probs), probs)
        self.assertTrue(any("unsupported debris style" in p for p in probs), probs)

    def test_studio_stage_and_skies_validated(self):
        for sky in ("night", "day", "overcast", "sunset", "studio_dark", "studio_light"):
            good = {
                "version": 3,
                "duration": 1.6,
                "booth": {"stage": "studio", "sky": sky},
                "layers": [{"name": "core", "kind": "mesh", "shape": "ring", "life": 0.8}],
            }
            checked = PG.check_preset(good)
            self.assertEqual(checked["problems"], [], f"sky={sky}: {checked}")
            self.assertEqual(checked["warnings"], [], f"sky={sky}: {checked}")

        bad = {
            "version": 3,
            "duration": 1.0,
            "booth": {"stage": "studio", "sky": "neon_void_bogus"},
            "layers": [{"name": "core", "kind": "mesh", "shape": "ring", "life": 0.5}],
        }
        probs = PG.validate_preset(bad)
        self.assertTrue(any("booth.sky" in p for p in probs), probs)


class TestPlayerStrictParityAndShells(unittest.TestCase):
    def test_player_strict_parity_guards_are_wired(self):
        src = open(PLAYER_JS, encoding="utf-8").read()
        self.assertIn("fadeGeo(geo, params, player.strictParity)", src)
        self.assertIn("const useAdditive = !player.strictParity", src)
        self.assertIn("this.parityEmissive", src)
        self.assertIn("const suppressTexAlpha = !!(player.strictParity && el.texture != null && el.surface == null)", src)
        self.assertIn("sampledDiffuseColor.a = 1.0;", src)
        self.assertIn("parseShellObj(shellEntry)", src)
        self.assertIn("export function povEdgeFade(", src)
        self.assertIn("typeof el.povTilt === \"number\"", src)
        self.assertIn("typeof el.edgeFade === \"number\"", src)
        self.assertIn("uniform float groundLift;", src)
        self.assertIn("ClampToEdgeWrapping", src)
        self.assertIn("studio_dark:", src)
        self.assertIn("studio_light:", src)
        self.assertIn("this.hideActors", src)
        self.assertIn("this.turntableOrbitDeg", src)
        self.assertIn("antialias: wantAA", src)
        self.assertIn("export function smoothShellNormals(", src)
        self.assertIn("if (!flatShading) smoothShellNormals(geo);", src)
        self.assertIn("gridOpacity: 0.024", src)
        self.assertIn("gridFadeInner: 10.0", src)
        self.assertIn("gridFadeOuter: 22.0", src)

    @unittest.skipIf(shutil.which("node") is None, "node is not installed")
    def test_pov_edge_fade_math_in_node(self):
        src = open(PLAYER_JS, encoding="utf-8").read()
        a = src.index("export function povEdgeFade(")
        b = src.index("// Static pre-baked shell OBJ loader", a)
        prog_src = (
            src[a:b].replace("export function povEdgeFade", "function povEdgeFade")
            + "\nconsole.log(JSON.stringify({"
            + "edge0: povEdgeFade(0.0, 0.25),"
            + "edgeLow: povEdgeFade(0.02, 0.25),"
            + "mid: povEdgeFade(0.135, 0.25),"
            + "face: povEdgeFade(0.5, 0.25),"
            + "neg: povEdgeFade(-0.5, 0.25),"
            + "off: povEdgeFade(0.0, 0),"
            + "}));\n"
        )
        with tempfile.TemporaryDirectory() as tmp:
            prog = os.path.join(tmp, "check_pov.cjs")
            with open(prog, "w", encoding="utf-8", newline="\n") as fh:
                fh.write(prog_src)
            r = subprocess.run(["node", prog], capture_output=True, text=True, timeout=30, check=False)
            self.assertEqual(r.returncode, 0, r.stderr)
            got = json.loads(r.stdout.strip().splitlines()[-1])
            self.assertEqual(got["edge0"], 0.0)
            self.assertEqual(got["edgeLow"], 0.0)
            self.assertAlmostEqual(got["mid"], 0.5, places=4)
            self.assertEqual(got["face"], 1.0)
            self.assertEqual(got["neg"], 1.0)
            self.assertEqual(got["off"], 1.0)

    @unittest.skipIf(shutil.which("node") is None, "node is not installed")
    def test_fade_geo_and_parse_shell_obj_runtime_behavior(self):
        src = open(PLAYER_JS, encoding="utf-8").read()
        a_fade = src.index("function gridAlpha(")
        b_fade = src.index("// a crown of sharp blades", a_fade)
        a_obj = src.index("export function parseShellObj(")
        b_obj = src.index("let TOON_RAMP", a_obj)
        snippet = (
            "class Float32BufferAttribute { constructor(arr, itemSize) { this.array = Float32Array.from(arr); this.itemSize = itemSize; this.count = arr.length / itemSize; } }\n"
            "class BufferGeometry { constructor() { this.attributes = {}; this.userData = {}; this.normalsComputed = false; } setAttribute(k, v) { this.attributes[k] = v; } computeVertexNormals() { this.normalsComputed = true; } }\n"
            "const THREE = { Float32BufferAttribute, BufferGeometry };\n"
            + src[a_fade:b_fade]
            + "\n"
            + src[a_obj:b_obj].replace("export function parseShellObj", "function parseShellObj")
            + """
const gStrict = new BufferGeometry();
gStrict.userData.uvg = [0, 0, 0.5, 0.5, 1, 1];
fadeGeo(gStrict, { fadeIn: 0.2, fadeOut: 0.2, fadeSides: 1.5 }, true);

const gLegacy = new BufferGeometry();
gLegacy.userData.uvg = [0, 0, 0.5, 0.5, 1, 1];
fadeGeo(gLegacy, { fadeIn: 0.2, fadeOut: 0.2, fadeSides: 1.5 }, false);

const obj = [
  "# test shell",
  "o slash_crescent",
  "v 0 0 0",
  "v 1 0 0",
  "v 1 1 0",
  "v 0 1 0",
  "vt 0 0",
  "vt 1 0",
  "vt 1 1",
  "vt 0 1",
  "f 1/1 2/2 3/3 4/4",
].join("\\n");
const parsedStr = parseShellObj(obj);
const parsedWrap = parseShellObj({ obj, pivot: "base" });
const parsedEmpty = parseShellObj("");

console.log(JSON.stringify({
  strictHasColor: !!gStrict.attributes.color,
  legacyHasColor: !!gLegacy.attributes.color,
  parsedStrCount: parsedStr ? parsedStr.attributes.position.count : 0,
  parsedStrUvCount: parsedStr ? parsedStr.attributes.uv.count : 0,
  parsedStrNormals: !!(parsedStr && parsedStr.normalsComputed),
  parsedWrapCount: parsedWrap ? parsedWrap.attributes.position.count : 0,
  parsedEmptyIsNull: parsedEmpty === null,
}));
"""
        )
        with tempfile.TemporaryDirectory() as tmp:
            prog = os.path.join(tmp, "check_parity.cjs")
            with open(prog, "w", encoding="utf-8", newline="\n") as fh:
                fh.write(snippet)
            r = subprocess.run(["node", prog], capture_output=True, text=True, timeout=30, check=False)
            self.assertEqual(r.returncode, 0, r.stderr)
            got = json.loads(r.stdout.strip().splitlines()[-1])
            self.assertFalse(got["strictHasColor"])
            self.assertTrue(got["legacyHasColor"])
            self.assertEqual(got["parsedStrCount"], 6)
            self.assertEqual(got["parsedStrUvCount"], 6)
            self.assertTrue(got["parsedStrNormals"])
            self.assertEqual(got["parsedWrapCount"], 6)
            self.assertTrue(got["parsedEmptyIsNull"])

    @unittest.skipIf(shutil.which("node") is None, "node is not installed")
    def test_smooth_shell_normals_welds_coincident_positions_preserving_uv_seams(self):
        src = open(PLAYER_JS, encoding="utf-8").read()
        a_sm = src.index("export function smoothShellNormals(")
        b_sm = src.index("class MeshLayer {", a_sm)
        snippet = (
            "class Float32BufferAttribute { constructor(arr, itemSize) { this.array = Float32Array.from(arr); this.itemSize = itemSize; this.count = arr.length / itemSize; } }\n"
            "class BufferGeometry { constructor() { this.attributes = {}; this.index = null; } setAttribute(k, v) { this.attributes[k] = v; } }\n"
            "const THREE = { Float32BufferAttribute, BufferGeometry };\n"
            + src[a_sm:b_sm].replace("export function smoothShellNormals", "function smoothShellNormals")
            + """
// Non-indexed 2-triangle curved fold sharing edge (0,0,0)-(0,1,0) with DIFFERENT UV seam coordinates (u=0 vs u=1)
const g = new BufferGeometry();
const pos = [
  // tri 0 (facing +Z, +X tilted)
  0, 0, 0,   1, 0, 0,   0, 1, 0,
  // tri 1 (angled 90 deg: facing +X, -Z) with tiny 1e-5 jitter on shared seam vertex
  0.00001, 0, 0,   0, 1, 0,   0, 0, 1,
];
const uv = [
  0, 0,  0.5, 0,  0, 1,
  1, 0,  1, 1,    0.5, 0,
];
g.setAttribute("position", new Float32BufferAttribute(pos, 3));
g.setAttribute("uv", new Float32BufferAttribute(uv, 2));
smoothShellNormals(g, 1e-4);
const n = g.attributes.normal.array;
const uvAfter = Array.from(g.attributes.uv.array);
const hasNaN = Array.from(n).some((x) => !Number.isFinite(x));
console.log(JSON.stringify({
  count: g.attributes.normal.count,
  hasNaN,
  n0: [n[0], n[1], n[2]],
  n3: [n[9], n[10], n[11]],
  uvUnchanged: uvAfter.every((v, i) => Math.abs(v - uv[i]) < 1e-6),
}));
"""
        )
        with tempfile.TemporaryDirectory() as tmp:
            prog = os.path.join(tmp, "check_smooth.cjs")
            with open(prog, "w", encoding="utf-8", newline="\n") as fh:
                fh.write(snippet)
            r = subprocess.run(["node", prog], capture_output=True, text=True, timeout=30, check=False)
            self.assertEqual(r.returncode, 0, r.stderr)
            got = json.loads(r.stdout.strip().splitlines()[-1])
            self.assertEqual(got["count"], 6)
            self.assertFalse(got["hasNaN"])
            self.assertTrue(got["uvUnchanged"])
            # Both triangles share edge (0,0,0)-(0,1,0): tri 0 normal (0,0,1), tri 1 normal (1,0,0) -> welded ~(0.707, 0, 0.707)
            for c0, c3 in zip(got["n0"], got["n3"]):
                self.assertAlmostEqual(c0, c3, places=4)
            self.assertAlmostEqual(got["n0"][0], 0.7071, places=3)
            self.assertAlmostEqual(got["n0"][2], 0.7071, places=3)


class TestParityCompare(unittest.TestCase):
    def test_matched_frames_pass_and_write_diff_strip(self):
        with tempfile.TemporaryDirectory() as tmp:
            br_dir = os.path.join(tmp, "browser")
            st_dir = os.path.join(tmp, "studio")
            diff_path = os.path.join(tmp, "diff.png")
            for idx in range(1, 5):
                base = _make_scene_frame(peak=170.0 + idx * 5.0)
                _save_frame(br_dir, f"cine_{idx:03d}.png", base)
                _save_frame(st_dir, f"cine_{idx:03d}.png", base * 0.96 + 2.0)
            res = PG.compare_frames(br_dir, st_dir, view="cine", diff_out=diff_path)
            self.assertEqual(res["problems"], [], res)
            self.assertGreaterEqual(res["metrics"]["mean_ssim"], 0.95)
            self.assertTrue(os.path.isfile(diff_path))

    def test_drifted_and_clipped_frames_fail(self):
        with tempfile.TemporaryDirectory() as tmp:
            br_dir = os.path.join(tmp, "browser")
            st_dir = os.path.join(tmp, "studio")
            for idx in range(1, 4):
                st = _make_scene_frame(peak=130.0)
                br = np.full_like(st, 255.0)  # blown-out white screen in browser
                _save_frame(br_dir, f"cine_{idx:03d}.png", br)
                _save_frame(st_dir, f"cine_{idx:03d}.png", st)
            res = PG.compare_frames(br_dir, st_dir, view="cine")
            self.assertTrue(len(res["problems"]) >= 2, res)

    def test_cli_preset_exits_nonzero_on_erode(self):
        with tempfile.TemporaryDirectory() as tmp:
            p = os.path.join(tmp, "bad.json")
            with open(p, "w", encoding="utf-8") as fh:
                json.dump({"layers": [{"name": "m", "kind": "mesh", "erode": [0.2, 0.9]}]}, fh)
            self.assertEqual(PG.main(["preset", p]), 1)


class TestGifShowcase(unittest.TestCase):
    def test_single_view_gif_builds_animated_looping_gif(self):
        with tempfile.TemporaryDirectory() as tmp:
            frames_dir = os.path.join(tmp, "frames")
            out_gif = os.path.join(tmp, "hero.gif")
            for idx in range(1, 7):
                _save_frame(frames_dir, f"hero_{idx:03d}.png", _make_scene_frame(peak=90.0 + idx * 24.0))
            buf = io.StringIO()
            with contextlib.redirect_stdout(buf):
                rc = GS.main(["--single", frames_dir, "--view", "hero", "--out", out_gif, "--width", "320", "--fps", "20"])
            self.assertEqual(rc, 0)
            verdict = json.loads(buf.getvalue().strip().splitlines()[-1])
            self.assertEqual(verdict["status"], "pass")
            self.assertEqual(verdict["frames"], 6)
            self.assertTrue(os.path.isfile(out_gif))
            with Image.open(out_gif) as im:
                self.assertTrue(getattr(im, "is_animated", False))
                self.assertEqual(im.n_frames, 6)
                self.assertEqual(im.info.get("loop"), 0)
                self.assertEqual(im.size[0], 320)

    def test_quad_pov_gif_and_peak_png_build_cleanly(self):
        with tempfile.TemporaryDirectory() as tmp:
            frames_dir = os.path.join(tmp, "frames")
            quad_gif = os.path.join(tmp, "quad_pov.gif")
            peak_png = os.path.join(tmp, "quad_peak.png")
            views = ["hero", "side", "front", "top"]
            for idx in range(1, 6):
                for vi, v in enumerate(views):
                    if idx == 3:
                        arr = np.full((90, 160, 3), 255.0)  # 1-frame white flash: skipped by peak auto-picker
                    elif idx == 4:
                        arr = _make_scene_frame(peak=220.0)  # true colorful detonation peak
                    else:
                        arr = _make_scene_frame(peak=60.0 + idx * 15.0 + vi * 5.0)
                    _save_frame(frames_dir, f"{v}_{idx:03d}.png", arr)
            buf = io.StringIO()
            with contextlib.redirect_stdout(buf):
                rc = GS.main([
                    "--quad", frames_dir,
                    "--views", "hero,side,front,top",
                    "--labels", "HERO 3/4,SIDE PROFILE,FRONT BARREL,TOP OVERHEAD",
                    "--out", quad_gif,
                    "--peak-out", peak_png,
                    "--width", "480",
                    "--fps", "18",
                ])
            self.assertEqual(rc, 0)
            verdict = json.loads(buf.getvalue().strip().splitlines()[-1])
            self.assertEqual(verdict["status"], "pass")
            self.assertEqual(verdict["frames"], 5)
            self.assertEqual(verdict["peak_frame"], 4)
            self.assertTrue(os.path.isfile(quad_gif))
            self.assertTrue(os.path.isfile(peak_png))
            with Image.open(quad_gif) as im:
                self.assertTrue(getattr(im, "is_animated", False))
                self.assertEqual(im.n_frames, 5)
                self.assertEqual(im.info.get("loop"), 0)
            with Image.open(peak_png) as pk:
                self.assertGreaterEqual(pk.size[0], 1280)


if __name__ == "__main__":
    unittest.main()
