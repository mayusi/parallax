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


class TestPlayerStrictParityAndShells(unittest.TestCase):
    def test_player_strict_parity_guards_are_wired(self):
        src = open(PLAYER_JS, encoding="utf-8").read()
        self.assertIn("fadeGeo(geo, params, player.strictParity)", src)
        self.assertIn("const useAdditive = !player.strictParity", src)
        self.assertIn("this.parityEmissive", src)
        self.assertIn("const suppressTexAlpha = !!(player.strictParity && el.texture != null && el.surface == null)", src)
        self.assertIn("sampledDiffuseColor.a = 1.0;", src)
        self.assertIn("parseShellObj(shellEntry)", src)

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


if __name__ == "__main__":
    unittest.main()
