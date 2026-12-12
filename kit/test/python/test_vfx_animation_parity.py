"""Cross-engine JS <-> Luau animation parity tests for Parallax VFX v3.3.

Verifies 1:1 agreement (<= 1e-4) between kit/vfx/player/curves.js and
src/kit/VfxStageMath.luau across all 18 eases, multi-segment eased curves,
animated mesh.rotate, dynamic beam (color/curve/fromMove/toMove), decal.spin,
VfxTech.orbit expansion, living seq seam normal welding, and parity_gate.py.
"""

from __future__ import annotations

import glob
import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.abspath(os.path.join(HERE, "..", "..", ".."))
sys.path.insert(0, os.path.join(ROOT, "kit", "vfx"))

import parity_gate as PG  # noqa: E402

EASE_NAMES = [
    "linear",
    "quadIn",
    "quadOut",
    "quadInOut",
    "cubicIn",
    "cubicOut",
    "cubicInOut",
    "expoIn",
    "expoOut",
    "expoInOut",
    "backIn",
    "backOut",
    "elasticOut",
    "bounceOut",
    "snap",
    "anticipate",
    "settle",
    "smooth",
]

SAMPLE_TS = [0.0, 0.05, 0.1, 0.2, 0.35, 0.5, 0.65, 0.8, 0.9, 0.95, 1.0]


def _run_node_esm(body: str) -> dict:
    script = f"""
import {{ registerHooks }} from 'node:module';
import {{ pathToFileURL }} from 'node:url';
import path from 'node:path';

const root = {json.dumps(ROOT)};
registerHooks({{
  resolve(specifier, context, nextResolve) {{
    if (specifier === '/lib/vendor/three.module.js') {{
      return {{
        url: pathToFileURL(path.join(root, 'kit/vfx/player/vendor/three.module.js')).href,
        shortCircuit: true,
      }};
    }}
    return nextResolve(specifier, context);
  }},
}});

globalThis.location = {{ href: 'http://127.0.0.1:8111/lib/index.html', search: '' }};
{body}
"""
    proc = subprocess.run(
        ["node", "--input-type=module"],
        input=script,
        text=True,
        capture_output=True,
        cwd=ROOT,
        timeout=30,
        check=False,
    )
    if proc.returncode != 0:
        raise AssertionError(f"Node ESM failed ({proc.returncode}):\nSTDOUT:\n{proc.stdout}\nSTDERR:\n{proc.stderr}")
    return json.loads(proc.stdout.strip().splitlines()[-1])


def _run_lune_snippet(luau_code: str) -> dict:
    build_dir = os.path.join(ROOT, "build")
    os.makedirs(build_dir, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=build_dir, prefix="_anim_parity_") as tmp:
        probe = os.path.join(tmp, "probe.luau")
        with open(probe, "w", encoding="utf-8", newline="\n") as fh:
            fh.write(luau_code)
        proc = subprocess.run(
            ["lune", "run", probe],
            text=True,
            capture_output=True,
            cwd=ROOT,
            timeout=30,
            check=False,
        )
        if proc.returncode != 0:
            raise AssertionError(f"Lune failed ({proc.returncode}):\nSTDOUT:\n{proc.stdout}\nSTDERR:\n{proc.stderr}")
        return json.loads(proc.stdout.strip().splitlines()[-1])


class TestAnimationParitySchema(unittest.TestCase):
    def test_parity_spec_contains_all_18_eases(self):
        spec = PG.load_spec()
        self.assertEqual(spec.get("supported_eases"), EASE_NAMES)
        for feat in (
            "per_keyframe_ease",
            "mesh.rotate_keyframes",
            "mesh.orbit",
            "beam.animated_color",
            "beam.curve_keyframes",
            "beam.fromMove",
            "beam.toMove",
            "decal.spin",
        ):
            self.assertIn(feat, spec.get("animation_features", []))

    def test_parity_gate_accepts_v33_animation_fields_and_rejects_bad_eases(self):
        good = {
            "version": 3,
            "duration": 2.0,
            "layers": [
                {
                    "name": "orbiter",
                    "kind": "mesh",
                    "shape": "ring",
                    "material": "SmoothPlastic",
                    "at": 0.0,
                    "life": 1.8,
                    "scale": [[0.0, 0.2, "anticipate"], [0.3, 1.2, "backOut"], [1.0, 0.0, "cubicIn"]],
                    "rotate": [[0.0, [0, 0, 0], "expoOut"], [0.5, [15, 180, -10], "smooth"], [1.0, [0, 360, 0]]],
                    "orbit": {"radius": [1.5, 4.0], "height": [0.5, 3.0], "turns": 1.5, "ease": "cubicInOut", "keys": 12},
                },
                {
                    "name": "dyn_beam",
                    "kind": "beam",
                    "at": 0.1,
                    "life": 1.2,
                    "from": [0, 2, 0],
                    "to": [0, 2, -10],
                    "fromMove": [[0.0, [0, 0, 0], "quadOut"], [1.0, [1.5, 0.5, 0]]],
                    "toMove": [[0.0, [0, 0, 0], "elasticOut"], [1.0, [-1.5, 2.0, 0]]],
                    "curve": [[0.0, [0, 0], "settle"], [0.5, [4.0, -4.0], "expoInOut"], [1.0, [0, 0]]],
                    "color": [[0.0, [80, 220, 255], "smooth"], [1.0, [255, 180, 90]]],
                },
                {
                    "name": "spin_decal",
                    "kind": "decal",
                    "at": 0.0,
                    "life": 1.5,
                    "size": 8,
                    "spin": [[0.0, 180, "expoOut"], [1.0, 10]],
                },
            ],
        }
        res = PG.check_preset(good)
        self.assertEqual(res["problems"], [], res)

        bad = {
            "version": 3,
            "duration": 1.0,
            "layers": [
                {
                    "name": "bad_ease",
                    "kind": "mesh",
                    "scale": [[0.0, 1.0, "turboWarp9000"], [1.0, 2.0]],
                    "rotate": "not_a_vec",
                    "orbit": {"turns": "lots", "ease": "fakeEase"},
                },
                {
                    "name": "bad_beam",
                    "kind": "beam",
                    "from": [0, 0, 0],
                    "to": [0, 1, 0],
                    "curve": [1, 2, 3],
                    "fromMove": "bad",
                },
                {
                    "name": "bad_decal",
                    "kind": "decal",
                    "spin": "fast",
                },
            ],
        }
        probs = PG.validate_preset(bad)
        self.assertTrue(any("turboWarp9000" in p for p in probs), probs)
        self.assertTrue(any("mesh.rotate" in p for p in probs), probs)
        self.assertTrue(any("mesh.orbit.ease" in p for p in probs), probs)
        self.assertTrue(any("beam.curve" in p for p in probs), probs)
        self.assertTrue(any("beam.fromMove" in p for p in probs), probs)
        self.assertTrue(any("decal.spin" in p for p in probs), probs)

    def test_all_existing_presets_still_pass_parity_gate(self):
        preset_files = sorted(glob.glob(os.path.join(ROOT, "assets", "effects", "*.json")))
        preset_files = [p for p in preset_files if not os.path.basename(p).startswith("_")]
        self.assertGreaterEqual(len(preset_files), 50)
        for path in preset_files:
            with open(path, encoding="utf-8") as fh:
                doc = json.load(fh)
            probs = PG.validate_preset(doc)
            self.assertEqual(probs, [], f"{os.path.basename(path)}: {probs}")


@unittest.skipIf(shutil.which("node") is None or shutil.which("lune") is None, "node and lune are required")
class TestJsVsLuauAnimationParity(unittest.TestCase):
    def test_18_eases_and_curves_match_js_vs_luau_within_1e4(self):
        js_out = _run_node_esm(f"""
const curves = await import(pathToFileURL(path.join(root, 'kit/vfx/player/curves.js')).href);
const names = {json.dumps(EASE_NAMES)};
const ts = {json.dumps(SAMPLE_TS)};

const eases = {{}};
for (const name of names) {{
  eases[name] = ts.map((t) => curves.evalEase(t, name));
}}

const numCurve = [[0.0, 0.0, 'anticipate'], [0.25, 2.0, 'backOut'], [0.75, 1.0, 'expoInOut'], [1.0, 0.0]];
const numFallback = [[0.0, 0.0], [1.0, 10.0, 'expoOut']];
const numJitter = [[0.0, 1.0, 0.5], [1.0, 3.0, 0.5]];
const vecCurve = [[0.0, [0, 0, 0], 'cubicInOut'], [0.4, [3, 6, -2], 'elasticOut'], [1.0, [0, 1, -8]]];
const vec2Curve = [[0.0, [0, 0], 'settle'], [0.5, [4, -4], 'smooth'], [1.0, [1, 2]]];
const colorCurve = [[0.0, [20, 40, 220], 'backOut'], [1.0, [255, 200, 80]]];

console.log(JSON.stringify({{
  eases,
  numCurve: ts.map((u) => curves.numAt(numCurve, u, 0)),
  numFallback: ts.map((u) => curves.numAt(numFallback, u, 0)),
  numJitter: ts.map((u) => curves.numAt(numJitter, u, 0, 1.0)),
  vecCurve: ts.map((u) => curves.vecAt(vecCurve, u).toArray()),
  vec2Curve: ts.map((u) => curves.vec2At(vec2Curve, u, [0, 0])),
  colorClamped: ts.map((u) => {{
    const c = curves.colorAt(colorCurve, u, {{}});
    return [c.r, c.g, c.b];
  }}),
}}));
""")

        luau_out = _run_lune_snippet(f"""
local serde = require("@lune/serde")
local Math = require("../../src/kit/VfxStageMath")
local names = {json.dumps(EASE_NAMES).replace('[', '{').replace(']', '}')}
local ts = {json.dumps(SAMPLE_TS).replace('[', '{').replace(']', '}')}

local eases = {{}}
for _, name in names do
	local row = {{}}
	for _, t in ts do
		table.insert(row, Math.evalEase(t, name))
	end
	eases[name] = row
end

local numCurve = {{ {{ 0.0, 0.0, "anticipate" }}, {{ 0.25, 2.0, "backOut" }}, {{ 0.75, 1.0, "expoInOut" }}, {{ 1.0, 0.0 }} }}
local numFallback = {{ {{ 0.0, 0.0 }}, {{ 1.0, 10.0, "expoOut" }} }}
local vecCurve = {{ {{ 0.0, {{ 0, 0, 0 }}, "cubicInOut" }}, {{ 0.4, {{ 3, 6, -2 }}, "elasticOut" }}, {{ 1.0, {{ 0, 1, -8 }} }} }}
local vec2Curve = {{ {{ 0.0, {{ 0, 0 }}, "settle" }}, {{ 0.5, {{ 4, -4 }}, "smooth" }}, {{ 1.0, {{ 1, 2 }} }} }}

local nc, nf, vc, v2c = {{}}, {{}}, {{}}, {{}}
for _, u in ts do
	table.insert(nc, Math.numAt(numCurve, u, 0))
	table.insert(nf, Math.numAt(numFallback, u, 0))
	local v = Math.vecAt(vecCurve, u)
	table.insert(vc, {{ v.X, v.Y, v.Z }})
	local a, b = Math.vec2At(vec2Curve, u, {{ 0, 0 }})
	if type(a) == "table" then
		table.insert(v2c, {{ a[1], a[2] }})
	else
		table.insert(v2c, {{ a, b }})
	end
end

print(serde.encode("json", {{
	eases = eases,
	numCurve = nc,
	numFallback = nf,
	vecCurve = vc,
	vec2Curve = v2c,
}}))
""")

        for name in EASE_NAMES:
            for t, jv, lv in zip(SAMPLE_TS, js_out["eases"][name], luau_out["eases"][name]):
                self.assertAlmostEqual(jv, lv, delta=1e-4, msg=f"ease={name} t={t}: js={jv} luau={lv}")

        for key in ("numCurve", "numFallback"):
            for u, jv, lv in zip(SAMPLE_TS, js_out[key], luau_out[key]):
                self.assertAlmostEqual(jv, lv, delta=1e-4, msg=f"{key} u={u}: js={jv} luau={lv}")

        # Envelope jitter must still work when q[2] is numeric
        self.assertAlmostEqual(js_out["numJitter"][0], 1.5, places=4)
        self.assertAlmostEqual(js_out["numJitter"][-1], 3.5, places=4)

        for u, jv, lv in zip(SAMPLE_TS, js_out["vecCurve"], luau_out["vecCurve"]):
            for axis in range(3):
                self.assertAlmostEqual(jv[axis], lv[axis], delta=1e-4, msg=f"vecCurve u={u} axis={axis}: js={jv} luau={lv}")

        for u, jv, lv in zip(SAMPLE_TS, js_out["vec2Curve"], luau_out["vec2Curve"]):
            for axis in range(2):
                self.assertAlmostEqual(jv[axis], lv[axis], delta=1e-4, msg=f"vec2Curve u={u} axis={axis}: js={jv} luau={lv}")

        # Color channels must stay strictly clamped inside [0, 1] even under overshooting backOut
        for rgb in js_out["colorClamped"]:
            for ch in rgb:
                self.assertGreaterEqual(ch, 0.0)
                self.assertLessEqual(ch, 1.0)

    def test_vfxtech_orbit_expands_in_luau_and_evaluates_1to1_in_js(self):
        luau_out = _run_lune_snippet("""
local serde = require("@lune/serde")
local VfxTech = require("../../src/kit/VfxTech")
local Math = require("../../src/kit/VfxStageMath")
local Validate = require("../../src/kit/VfxValidate3")

local preset = {
	schema = 3,
	name = "orbit_parity_test",
	duration = 2.0,
	layers = {
		{
			name = "orbit_ring",
			kind = "mesh",
			shape = "ring",
			material = "SmoothPlastic",
			color = { 255, 255, 255 },
			at = 0.0,
			life = 1.6,
			scale = 1.0,
			orbit = {
				radius = { 2.0, 5.0 },
				height = { 0.5, 3.5 },
				turns = 1.5,
				phase = 30,
				tilt = 15,
				bank = 25,
				ease = "cubicInOut",
				keys = 12,
			},
		},
	},
}

local issues = VfxTech.expand(preset)
local valIssues = Validate.preset("orbit_parity_test", preset)
local layer = preset.layers[1]
local ts = { 0.0, 0.25, 0.5, 0.75, 1.0 }
local luauMove, luauRot = {}, {}
for _, u in ts do
	local m = Math.vecAt(layer.move, u)
	local r = Math.vecAt(layer.rotate, u)
	table.insert(luauMove, { m.X, m.Y, m.Z })
	table.insert(luauRot, { r.X, r.Y, r.Z })
end

local spinCurve = { { 0.0, 360, "expoOut" }, { 1.0, 0 } }
local luauSpin = {}
for _, u in ts do
	table.insert(luauSpin, Math.decalSpinAngle(spinCurve, u * 2.0, 2.0))
end

print(serde.encode("json", {
	techIssues = #issues,
	valIssues = valIssues,
	move = layer.move,
	rotate = layer.rotate,
	luauMove = luauMove,
	luauRot = luauRot,
	luauSpin = luauSpin,
}))
""")
        self.assertEqual(luau_out["techIssues"], 0, luau_out)
        self.assertEqual(len(luau_out["valIssues"]), 0, luau_out["valIssues"])
        self.assertIsInstance(luau_out["move"], list)
        self.assertIsInstance(luau_out["rotate"], list)
        self.assertGreaterEqual(len(luau_out["move"]), 12)
        self.assertGreaterEqual(len(luau_out["rotate"]), 12)

        js_out = _run_node_esm(f"""
const curves = await import(pathToFileURL(path.join(root, 'kit/vfx/player/curves.js')).href);
const pov = await import(pathToFileURL(path.join(root, 'kit/vfx/player/pov.js')).href);
const move = {json.dumps(luau_out["move"])};
const rotate = {json.dumps(luau_out["rotate"])};
const spinCurve = [[0.0, 360, 'expoOut'], [1.0, 0]];
const ts = [0.0, 0.25, 0.5, 0.75, 1.0];
console.log(JSON.stringify({{
  jsMove: ts.map((u) => curves.vecAt(move, u).toArray()),
  jsRot: ts.map((u) => curves.vecAt(rotate, u).toArray()),
  jsSpin: ts.map((u) => pov.spinAngle(spinCurve, u * 2.0, 2.0)[1]),
}}));
""")
        for i in range(5):
            for axis in range(3):
                self.assertAlmostEqual(js_out["jsMove"][i][axis], luau_out["luauMove"][i][axis], delta=1e-4)
                self.assertAlmostEqual(js_out["jsRot"][i][axis], luau_out["luauRot"][i][axis], delta=1e-4)
            self.assertAlmostEqual(js_out["jsSpin"][i], luau_out["luauSpin"][i], delta=1e-4)


@unittest.skipIf(shutil.which("node") is None, "node is not installed")
class TestBrowserDynamicRuntimeLayers(unittest.TestCase):
    def test_beam_dynamic_color_curve_fromMove_toMove_and_decal_spin_and_seq_seam_weld(self):
        out = _run_node_esm("""
const THREE = await import('/lib/vendor/three.module.js');
const { BeamLayer, DecalLayer } = await import(pathToFileURL(path.join(root, 'kit/vfx/player/layers/world.js')).href);
const { gridGeo, stepSeqMesh } = await import(pathToFileURL(path.join(root, 'kit/vfx/player/pov.js')).href);

const scene = new THREE.Scene();
const camera = new THREE.PerspectiveCamera(60, 16 / 9, 0.1, 1000);
camera.position.set(0, 6, 18);
camera.lookAt(0, 2, 0);
const player = {
  scene,
  camera,
  scale: 1,
  seed: 7,
  palette: {},
  bundle: { textures: {} },
  stageObstacles: [],
  worldPoint: (v) => Array.isArray(v) ? new THREE.Vector3(v[0], v[1], v[2]) : new THREE.Vector3(),
};

// 1. Dynamic BeamLayer: animated color over u, animated curve, fromMove & toMove
const beam = new BeamLayer(player, {
  name: 'dyn_beam',
  kind: 'beam',
  at: 0,
  life: 2.0,
  from: [0, 1, 0],
  to: [0, 1, -10],
  fromMove: [[0, [0, 0, 0], 'quadOut'], [1, [2, 1, 0]]],
  toMove: [[0, [0, 0, 0], 'quadOut'], [1, [-2, 3, 0]]],
  curve: [[0, [0, 0], 'smooth'], [0.5, [4, -4]], [1, [0, 0]]],
  curveAxis: [1, 0, 0],
  color: [[0, [0, 0, 255]], [1, [255, 0, 0]]],
  segments: 8,
});
const centerAt = (arr, row) => {
  const o = row * 6;
  return [(arr[o] + arr[o + 3]) * 0.5, (arr[o + 1] + arr[o + 4]) * 0.5, (arr[o + 2] + arr[o + 5]) * 0.5];
};
beam.update(0.0, 0.016, false);
const colStart = [beam.strips[0].mat.color.r, beam.strips[0].mat.color.b];
const pos0Start = centerAt(beam.strips[0].geo.attributes.position.array, 0);
const pos1Start = centerAt(beam.strips[0].geo.attributes.position.array, 8);
beam.update(1.0, 0.016, false);
const midCurved = centerAt(beam.strips[0].geo.attributes.position.array, 4);
beam.update(2.0, 0.016, false);
const colEnd = [beam.strips[0].mat.color.r, beam.strips[0].mat.color.b];
const pos0End = centerAt(beam.strips[0].geo.attributes.position.array, 0);
const pos1End = centerAt(beam.strips[0].geo.attributes.position.array, 8);

// 2. DecalLayer: scalar spin & curve spin
const decalScalar = new DecalLayer(player, {
  name: 'spin_scalar',
  kind: 'decal',
  at: 0,
  life: 2.0,
  size: 6,
  spin: 90,
});
decalScalar.update(1.0);
const decalScalarRz = decalScalar.mesh.rotation.z;

const decalCurve = new DecalLayer(player, {
  name: 'spin_curve',
  kind: 'decal',
  at: 0,
  life: 2.0,
  size: 6,
  spin: [[0, 180], [1, 0]],
});
decalCurve.update(2.0);
const decalCurveRz = decalCurve.mesh.rotation.z;

// 3. stepSeqMesh seam normal welding on a closed cylinder (u=0 and u=1 share 3D positions)
const cols = 8, rows = 2;
const makeCyl = (scaleR) => {
  const arr = [];
  for (let j = 0; j <= rows; j++) {
    for (let i = 0; i <= cols; i++) {
      const a = (i / cols) * Math.PI * 2;
      arr.push(Math.cos(a) * scaleR, j, Math.sin(a) * scaleR);
    }
  }
  return arr;
};
const cylGeo = gridGeo(cols, rows, (u, v) => {
  const a = u * Math.PI * 2;
  return [Math.cos(a), v * rows, Math.sin(a)];
});
const seqLayer = {
  seq: { data: { frames: [makeCyl(1.0), makeCyl(1.6)], cols, rows }, fps: 10, loop: false },
  mesh: new THREE.Mesh(cylGeo, new THREE.MeshStandardMaterial()),
  flatShading: false,
  lastSeqF: null,
};
stepSeqMesh(seqLayer, 0.05);
const nArr = cylGeo.attributes.normal.array;
const w = cols + 1;
// Middle row seam vertices: i=0 (u=0) and i=cols (u=1) must share identical smooth welded normal!
const i0 = (1 * w + 0) * 3;
const i1 = (1 * w + cols) * 3;
const seamDot = nArr[i0] * nArr[i1] + nArr[i0 + 1] * nArr[i1 + 1] + nArr[i0 + 2] * nArr[i1 + 2];

console.log(JSON.stringify({
  colStart,
  colEnd,
  pos0Start,
  pos0End,
  pos1Start,
  pos1End,
  midCurved,
  decalScalarRz,
  decalCurveRz,
  seamDot,
}));
""")
        # Beam color must animate from blue (0, 1) -> red (1, 0) over u
        self.assertLess(out["colStart"][0], 0.05)
        self.assertGreater(out["colStart"][1], 0.95)
        self.assertGreater(out["colEnd"][0], 0.95)
        self.assertLess(out["colEnd"][1], 0.05)
        # fromMove shifts start centerline by exactly +2 X, +1 Y; toMove shifts end centerline by -2 X, +3 Y
        self.assertAlmostEqual(out["pos0End"][0] - out["pos0Start"][0], 2.0, delta=1e-4)
        self.assertAlmostEqual(out["pos0End"][1] - out["pos0Start"][1], 1.0, delta=1e-4)
        self.assertAlmostEqual(out["pos1End"][0] - out["pos1Start"][0], -2.0, delta=1e-4)
        self.assertAlmostEqual(out["pos1End"][1] - out["pos1Start"][1], 3.0, delta=1e-4)
        # Curved beam midpoint bends away from straight X=0 centerline at u=0.5 (curve=[4, -4])
        self.assertGreater(abs(out["midCurved"][0]), 0.5)
        # Decal scalar spin 90 deg/s * 1.0s = -90 deg in rad (-pi/2)
        self.assertAlmostEqual(out["decalScalarRz"], -1.5708, delta=1e-3)
        # Decal curve spin [[0, 180], [1, 0]] over life=2s integrates to avg 90 * 2 = 180 deg (-pi)
        self.assertAlmostEqual(out["decalCurveRz"], -3.14159, delta=1e-3)
        # Closed living seq mesh seam normals must weld cleanly (dot > 0.9999)
        self.assertGreater(out["seamDot"], 0.9999)


if __name__ == "__main__":
    unittest.main()
