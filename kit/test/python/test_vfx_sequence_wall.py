"""Unit & integration tests for booth.stage='wall_test', BeamLayer wall clamping, and sequence_showcase.py."""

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
sys.path.insert(0, os.path.join(HERE, "..", "..", "vfx"))

import parity_gate as PG  # noqa: E402
import sequence_showcase as SEQ  # noqa: E402


def _save_frame(dirpath: str, name: str, arr: np.ndarray) -> None:
    os.makedirs(dirpath, exist_ok=True)
    Image.fromarray(np.clip(arr, 0, 255).astype(np.uint8)).save(os.path.join(dirpath, name))


def _make_step_frame(h: int = 90, w: int = 160, peak: float = 180.0, tint: tuple[float, float, float] = (1.0, 0.7, 0.3)) -> np.ndarray:
    yy, xx = np.mgrid[0:h, 0:w]
    dist = np.sqrt(((xx - w / 2.0) / 24.0) ** 2 + ((yy - h / 2.0) / 14.0) ** 2)
    glow = np.exp(-dist * dist)
    arr = np.zeros((h, w, 3), dtype=np.float64)
    arr[..., 0] = 14.0 + glow * peak * tint[0]
    arr[..., 1] = 16.0 + glow * peak * tint[1]
    arr[..., 2] = 22.0 + glow * peak * tint[2]
    return arr


class TestWallTestStageAndBeamClamp(unittest.TestCase):
    def test_wall_test_stage_mode_allowed_in_parity_gate_and_spec(self):
        spec = PG.load_spec()
        self.assertIn("wall_test", spec.get("stage_modes") or [])
        preset = {
            "version": 3,
            "duration": 1.6,
            "booth": {"stage": "wall_test", "hideMarkers": True},
            "layers": [
                {"name": "b1", "kind": "beam", "at": 0.1, "life": 0.8, "from": [0, 3.2, -1], "to": [0, 3.2, -32], "raycast": True},
                {"name": "scorch", "kind": "decal", "at": 0.15, "life": 1.2, "point": [0, 3.2, -17.92], "rotate": [90, 0, 0], "texture": "real_scorch_decal"},
            ],
        }
        res = PG.check_preset(preset)
        self.assertEqual(res["problems"], [], res)
        self.assertEqual(res["warnings"], [], res)

    @unittest.skipIf(shutil.which("lune") is None, "lune is not installed")
    def test_wall_test_stage_passes_vfxvalidate3(self):
        preset = {
            "version": 3,
            "duration": 1.6,
            "booth": {"stage": "wall_test", "hideMarkers": True},
            "layers": [
                {
                    "name": "pierce_beam",
                    "kind": "beam",
                    "at": 0.1,
                    "life": 0.8,
                    "from": [0, 3.2, -1.0],
                    "to": [0, 3.2, -32.0],
                    "width": 1.2,
                    "color": [255, 160, 80],
                    "texture": "real_spark_streak",
                    "raycast": True,
                },
                {
                    "name": "wall_scorch",
                    "kind": "decal",
                    "at": 0.15,
                    "life": 1.2,
                    "point": [0, 3.2, -17.92],
                    "rotate": [90, 0, 0],
                    "size": [4.5, 4.5, 1.0],
                    "texture": "real_scorch_decal",
                    "color": [60, 50, 45],
                },
            ],
        }
        with tempfile.TemporaryDirectory() as tmp:
            p_json = os.path.join(tmp, "wall.json").replace("\\", "/")
            with open(p_json, "w", encoding="utf-8") as fh:
                json.dump(preset, fh)
            p_luau = os.path.join(ROOT, "build", "_test_wall_validate_tmp.luau")
            os.makedirs(os.path.dirname(p_luau), exist_ok=True)
            luau_src = (
                'local fs = require("@lune/fs")\n'
                'local serde = require("@lune/serde")\n'
                'local VfxValidate = require("../src/kit/VfxValidate3")\n'
                f'local preset = serde.decode("json", fs.readFile("{p_json}"))\n'
                'local tex = serde.decode("json", fs.readFile("assets/effects/_textures.json"))\n'
                'local issues = VfxValidate.preset("wall_test", preset, tex)\n'
                'print(serde.encode("json", issues))\n'
            )
            try:
                with open(p_luau, "w", encoding="utf-8") as fh:
                    fh.write(luau_src)
                res = subprocess.run(["lune", "run", p_luau], cwd=ROOT, capture_output=True, text=True, timeout=30)
            finally:
                if os.path.exists(p_luau):
                    os.remove(p_luau)
            self.assertEqual(res.returncode, 0, res.stderr)
            self.assertIn(res.stdout.strip(), ("[]", "{}"), res.stdout)

    @unittest.skipIf(shutil.which("node") is None, "node is not installed")
    def test_wall_test_geometry_beam_clamp_and_vertical_decal_in_node(self):
        node_src = r"""
import { registerHooks } from "node:module";
import { pathToFileURL } from "node:url";
import path from "node:path";

registerHooks({
  resolve(specifier, context, nextResolve) {
    if (specifier === "/lib/vendor/three.module.js") {
      return { url: pathToFileURL(path.resolve("./kit/vfx/player/vendor/three.module.js")).href, shortCircuit: true };
    }
    return nextResolve(specifier, context);
  },
});

const THREE = await import("./kit/vfx/player/vendor/three.module.js");
const { STAGE_MODES, buildStageSilhouettes, traceStageObstacles, BeamLayer, DecalLayer } = await import("./kit/vfx/player/layers/world.js");

if (!STAGE_MODES.includes("wall_test")) throw new Error("wall_test missing from STAGE_MODES");

const mockPlayer = {
  scene: new THREE.Scene(),
  camera: new THREE.PerspectiveCamera(50, 16 / 9, 0.1, 500),
  scale: 1,
  seed: 1,
  palette: {},
  preset: { booth: { stage: "wall_test" } },
  bundle: { textures: {} },
  worldPoint: (v) => new THREE.Vector3(...(Array.isArray(v) ? v : [0, 0, 0])),
};
mockPlayer.camera.position.set(12, 6, 8);

const built = buildStageSilhouettes(mockPlayer, "wall_test");
if (!built || !built.caster || !built.wall) throw new Error("wall_test did not build caster + wall");
if (!mockPlayer.stageObstacles || mockPlayer.stageObstacles.length !== 1) throw new Error("missing wall obstacle");
if (mockPlayer.stageObstacles[0].z !== -18.0) throw new Error("wall face must be flush at z = -18.0");
if (!mockPlayer.sceneAnchors.wall || mockPlayer.sceneAnchors.wall.z !== -18.0) throw new Error("missing @wall anchor");

const hit = traceStageObstacles(mockPlayer, new THREE.Vector3(0, 3.2, -1.5), new THREE.Vector3(0, 3.2, -40));
if (!hit || Math.abs(hit.point.z - (-18.0)) > 1e-5 || hit.normal.z !== 1) throw new Error("wall trace hit mismatch");

const missHigh = traceStageObstacles(mockPlayer, new THREE.Vector3(0, 20, -1.5), new THREE.Vector3(0, 20, -40));
if (missHigh !== null) throw new Error("beam above wall should not hit");

// BeamLayer with raycast:true stops flush at z = -18.0
const beam = new BeamLayer(mockPlayer, {
  name: "wall_beam", kind: "beam", at: 0, life: 1, from: [0, 3.2, -1.5], to: [0, 3.2, -40],
  width: 0.8, color: [255, 180, 90], raycast: true,
});
beam.update(0.3, 1 / 24, false);
const posArr = beam.strips[0].geo.attributes.position.array;
let minZ = Infinity;
for (let i = 2; i < posArr.length; i += 3) minZ = Math.min(minZ, posArr[i]);
if (minZ < -18.05) throw new Error(`beam penetrated wall: minZ=${minZ}`);
beam.dispose();

// Vertical wall decal (rotate [90, 0, 0]) vs floor decal (rotate [0, 45, 0])
const wallDecal = new DecalLayer(mockPlayer, {
  name: "wall_scorch", kind: "decal", at: 0, life: 1, point: [0, 3.2, -17.92],
  rotate: [90, 0, 0], size: [4, 4, 1], color: [40, 35, 30],
});
wallDecal.update(0.3);
if (Math.abs(wallDecal.mesh.rotation.x) > 1e-4) throw new Error(`vertical decal rotation.x=${wallDecal.mesh.rotation.x}`);
if (Math.abs(wallDecal.mesh.position.y - 3.2) > 1e-4) throw new Error("vertical decal shifted y");
wallDecal.dispose();

const floorDecal = new DecalLayer(mockPlayer, {
  name: "floor_scorch", kind: "decal", at: 0, life: 1, point: [0, 0, -5],
  rotate: [0, 45, 0], size: [4, 4, 4], color: [40, 35, 30],
});
floorDecal.update(0.3);
if (Math.abs(floorDecal.mesh.rotation.x + Math.PI / 2) > 1e-4) throw new Error("floor decal not horizontal");
floorDecal.dispose();

console.log("WALL_TEST_NODE_PASS");
"""
        res = subprocess.run(["node", "--input-type=module"], cwd=ROOT, input=node_src, capture_output=True, text=True, timeout=30)
        self.assertEqual(res.returncode, 0, res.stderr + res.stdout)
        self.assertIn("WALL_TEST_NODE_PASS", res.stdout)


class TestSequenceShowcase(unittest.TestCase):
    def test_compile_sequence_isolates_palettes_points_and_clamps_life(self):
        step_a = {
            "version": 3,
            "duration": 1.0,
            "palette": {"core": [255, 40, 40]},
            "points": {"hit": [0, 3, -4]},
            "hitstop": [{"at": 0.4, "hold": 0.06, "span": 0.04}],
            "layers": [
                {"name": "slash", "kind": "mesh", "at": 0.2, "life": 5.0, "point": "hit", "color": "core", "shape": "ring"},
            ],
        }
        step_b = {
            "version": 3,
            "duration": 1.2,
            "palette": {"core": [40, 180, 255]},
            "points": {"hit": [0, 4, -8]},
            "hitstop": [{"at": 0.5, "hold": 0.14, "span": 0.05}],
            "layers": [
                {"name": "slash", "kind": "mesh", "at": 0.1, "life": 0.9, "point": "hit", "color": [[0, "core"], [1, [255, 255, 255]]], "shape": "ring"},
            ],
        }
        comp, wins = SEQ.compile_sequence_preset(
            [
                {"at": 0.0, "preset": "alpha", "preset_doc": step_a},
                {"at": 1.2, "preset": "beta", "preset_doc": step_b, "origin": [1.0, 0.0, 0.0]},
            ],
            name="test_reel",
            stage="duel",
            use_lune_expand=False,
        )
        self.assertAlmostEqual(comp["duration"], 2.4, places=3)
        self.assertEqual(len(comp["layers"]), 2)
        self.assertEqual(comp["layers"][0]["name"], "s0__slash")
        self.assertEqual(comp["layers"][1]["name"], "s1__slash")
        # Step A life clamped to step_dur - local_at = 0.8 (no leak into Step B!)
        self.assertAlmostEqual(comp["layers"][0]["life"], 0.8, places=3)
        self.assertEqual(comp["layers"][0]["color"], [255, 40, 40])
        self.assertEqual(comp["layers"][0]["point"], [0.0, 3.0, -4.0])
        # Step B shifted by at=1.2 and origin=[1, 0, 0] with its own palette
        self.assertAlmostEqual(comp["layers"][1]["at"], 1.3, places=3)
        self.assertEqual(comp["layers"][1]["color"][0][1], [40, 180, 255])
        self.assertEqual(comp["layers"][1]["point"], [1.0, 4.0, -8.0])
        # Hitstops shifted & capped <= 0.08
        self.assertEqual(len(comp["hitstop"]), 2)
        self.assertAlmostEqual(comp["hitstop"][1]["at"], 1.7, places=3)
        self.assertLessEqual(comp["hitstop"][1]["hold"], 0.08)
        self.assertEqual(len(wins), 2)

    def test_build_timeline_2x2_and_leak_audit(self):
        with tempfile.TemporaryDirectory() as tmp:
            frames_dir = os.path.join(tmp, "reel_play")
            tints = [(0.9, 0.3, 0.2), (0.3, 0.7, 1.0), (1.0, 0.8, 0.3), (0.8, 0.5, 0.2)]
            for idx in range(1, 49):
                step_i = min(3, (idx - 1) // 12)
                _save_frame(frames_dir, f"hero_{idx:03d}.png", _make_step_frame(peak=150.0 + (idx % 12) * 6.0, tint=tints[step_i]))

            windows = [
                {"index": i, "preset": f"skill_{i}", "label": f"{i + 1}. SKILL {i}", "start": i * 0.5, "end": (i + 1) * 0.5, "duration": 0.5, "layer_count": 5}
                for i in range(4)
            ]
            preset_doc = {"duration": 2.0, "layers": []}
            audit = SEQ.audit_sequence_frames(frames_dir, windows, preset_doc, view="hero", fps=24.0)
            self.assertTrue(audit["ok"], audit)
            self.assertEqual(audit["max_leaked_clip_run"], 0)

            out_png = os.path.join(tmp, "out", "reel_timeline_2x2.png")
            tl = SEQ.build_timeline_2x2(frames_dir, windows, out_png, preset_doc=preset_doc, view="hero", fps=24.0, width=960)
            self.assertTrue(tl["ok"], tl)
            self.assertTrue(os.path.isfile(out_png))
            self.assertEqual(len(tl["frames"]), 4)
            with Image.open(out_png) as im:
                self.assertGreaterEqual(im.size[0], 950)

            # Inject a leaked 4-frame stuck whiteout outside any impact window -> audit MUST fail
            white = np.full((90, 160, 3), 255.0, dtype=np.float64)
            for idx in range(20, 24):
                _save_frame(frames_dir, f"hero_{idx:03d}.png", white)
            bad_audit = SEQ.audit_sequence_frames(frames_dir, windows, preset_doc, view="hero", fps=24.0)
            self.assertFalse(bad_audit["ok"])
            self.assertGreaterEqual(bad_audit["max_leaked_clip_run"], 4)


if __name__ == "__main__":
    unittest.main()
