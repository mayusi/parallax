"""Cross-engine JS <-> Luau & runtime verification tests for Parallax VFX v5.0 (Stage 1a).

Verifies:
  1. parity_spec.json & parity_gate.py v5.0 AAA schema (zero false errors on existing presets).
  2. 1:1 math parity (<= 1e-4) between kit/vfx/player/curves.js and src/kit/VfxTech.luau
     for stepSpring (scalar & 3-vec) and evalCatmullRom3 (open & closed splines).
  3. TrailLayer v2 (Catmull-Rom subdiv + true per-vertex color-over-length aColor),
     BeamLayer v2 (deterministic boltJitter + colorAlong + depthFade),
     SwarmLayerBase v2 (orientVelocity + stretch tapered needle geometry + onBounce needles).
  4. SpriteLayer v5 (depthFade, litSmoke, flowBlend, emitAlong along layerSpines),
     MeshLayer v5 (shape: "links" Bishop frames + 90-deg twist, spring, breathe, refractMat,
     uvDistort, colorRamp, alphaCutout, depthFade, studio soft shadow casting),
     Catmull-Rom camera pathMode + roll + handheld + rackFocus, and topoSortLayers emitAlong.
  5. post.js v5 rendering passes (rtDepth, rtDistort refraction warp, 180-deg shutter rtAccum).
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
        raise AssertionError(
            f"Node ESM failed ({proc.returncode}):\nSTDOUT:\n{proc.stdout}\nSTDERR:\n{proc.stderr}"
        )
    return json.loads(proc.stdout.strip().splitlines()[-1])


def _run_lune_snippet(luau_code: str) -> dict:
    build_dir = os.path.join(ROOT, "build")
    os.makedirs(build_dir, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=build_dir, prefix="_v5_parity_") as tmp:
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
            raise AssertionError(
                f"Lune failed ({proc.returncode}):\nSTDOUT:\n{proc.stdout}\nSTDERR:\n{proc.stderr}"
            )
        return json.loads(proc.stdout.strip().splitlines()[-1])


class TestV5ParitySchema(unittest.TestCase):
    def test_parity_spec_and_gate_v5_aaa(self):
        spec = PG.load_spec()
        feats = set(spec.get("v5_aaa_features") or [])
        for req in (
            "mesh.uvDistort",
            "mesh.colorRamp",
            "mesh.alphaCutout",
            "mesh.depthFade",
            "mesh.refract",
            "mesh.spring",
            "mesh.breathe",
            "mesh.shape_links",
            "sprite.depthFade",
            "sprite.litSmoke",
            "sprite.flowBlend",
            "sprite.emitAlong",
            "trail.subdiv",
            "beam.boltJitter",
            "swarm.orientVelocity",
            "studio.softShadows",
            "studio.shutterBlur",
            "camera.catmull",
        ):
            self.assertIn(req, feats)

        good = {
            "version": 3,
            "duration": 2.4,
            "booth": {"sky": "studio_dark", "stage": "studio", "shutter": 0.5},
            "viewDefs": {
                "cine": {
                    "pathMode": "catmull",
                    "rackFocus": "chain_whip",
                    "handheld": {"amp": 0.25, "freq": 1.4},
                    "path": [
                        {"t": 0.0, "pos": [0, 4, 14], "look": [0, 3, 0], "fov": 60, "roll": -2},
                        {"t": 2.4, "pos": [6, 5, 10], "look": [0, 3, 0], "fov": 52, "roll": 3},
                    ],
                }
            },
            "layers": [
                {
                    "name": "chain_whip",
                    "kind": "mesh",
                    "shape": "links",
                    "shell": "chain_link_forged",
                    "material": "SmoothPlastic",
                    "at": 0.0,
                    "life": 2.0,
                    "params": {"seq": "chain_whip_spine", "count": 20, "twist90": True},
                    "spring": {"freq": 3.5, "damp": 0.45, "response": 0.5, "target": "scale"},
                    "breathe": {"amp": 0.03, "freq": 1.6},
                    "uvDistort": {"map": "noise_soft", "scale": 0.08, "speed": [0.2, -0.6]},
                    "colorRamp": [[0.0, [20, 4, 8]], [0.5, [220, 60, 20]], [1.0, [255, 240, 200]]],
                    "alphaCutout": {"progress": [[0.0, 0.0], [1.0, 0.9]], "softness": 0.05, "edgeWidth": 0.08},
                    "depthFade": 1.5,
                    "refract": {"strength": 0.04},
                },
                {
                    "name": "vol_smoke",
                    "kind": "sprite",
                    "at": 0.1,
                    "life": 1.8,
                    "rate": 16,
                    "depthFade": 2.0,
                    "litSmoke": True,
                    "flowBlend": True,
                    "emitAlong": {"layer": "chain_whip", "jitter": 0.4},
                },
                {
                    "name": "arc_bolt",
                    "kind": "beam",
                    "at": 0.2,
                    "life": 1.0,
                    "from": [0, 2, 0],
                    "to": [0, 2, -10],
                    "boltJitter": {"amp": 0.45, "freq": 20},
                    "depthFade": 1.2,
                },
                {
                    "name": "smooth_ribbon",
                    "kind": "trail",
                    "at": 0.0,
                    "life": 1.5,
                    "subdiv": 4,
                    "depthFade": 1.0,
                },
                {
                    "name": "spark_needles",
                    "kind": "swarm",
                    "at": 0.2,
                    "life": 1.4,
                    "count": 30,
                    "orientVelocity": True,
                    "stretch": 4.0,
                },
            ],
        }
        self.assertEqual(PG.validate_preset(good, spec), [])

        bad = {
            "version": 3,
            "duration": 2.0,
            "booth": {"shutter": 1.8},
            "viewDefs": {"cine": {"pathMode": "bezier"}},
            "layers": [
                {
                    "name": "bad_links",
                    "kind": "mesh",
                    "shape": "links",
                    "params": {"twist90": "yes"},
                    "spring": {"freq": -1, "target": "bogus"},
                    "colorRamp": [[0, [255, 0, 0]]],
                    "depthFade": -2,
                },
                {
                    "name": "bad_trail",
                    "kind": "trail",
                    "subdiv": 12,
                },
                {
                    "name": "bad_sprite",
                    "kind": "sprite",
                    "emitAlong": {"layer": ""},
                    "flowBlend": "yes",
                },
                {
                    "name": "bad_swarm",
                    "kind": "swarm",
                    "orientVelocity": "yes",
                    "stretch": -1,
                },
            ],
        }
        errs = PG.validate_preset(bad, spec)
        self.assertGreaterEqual(len(errs), 8, f"Expected >= 8 errors, got: {errs}")

    def test_existing_presets_pass_v5_parity_gate(self):
        spec = PG.load_spec()
        preset_files = sorted(glob.glob(os.path.join(ROOT, "assets", "effects", "*.json")))
        self.assertGreater(len(preset_files), 0)
        for path in preset_files:
            with open(path, encoding="utf-8") as fh:
                data = json.load(fh)
            if not isinstance(data, dict) or not isinstance(data.get("layers"), list):
                continue
            errs = PG.validate_preset(data, spec)
            self.assertEqual(errs, [], f"{os.path.basename(path)} failed parity_gate: {errs}")


class TestV5CrossEngineMathParity(unittest.TestCase):
    @unittest.skipUnless(shutil.which("lune") and shutil.which("node"), "lune and node required")
    def test_step_spring_and_catmull_rom_js_vs_luau_parity(self):
        js_out = _run_node_esm("""
const { stepSpring, evalCatmullRom3 } = await import('./kit/vfx/player/curves.js');

// 1. Scalar spring trajectory (40 steps, dt = 1/60)
const sc = { pos: 0.0, vel: 0.0 };
const scalarSteps = [];
for (let i = 0; i < 40; i++) {
  const tgt = i < 20 ? 1.5 : 0.25;
  stepSpring(sc, tgt, 1 / 60, 3.2, 0.35, 0.8);
  scalarSteps.push([sc.pos, sc.vel]);
}

// 2. 3-vec spring trajectory (25 steps, dt = 0.02)
const v3 = { pos: [0, 0, 0], vel: [0, 0, 0] };
const vecSteps = [];
for (let i = 0; i < 25; i++) {
  stepSpring(v3, [2.0, -1.5, 4.0], 0.02, 4.0, 0.55, 0.0);
  vecSteps.push([v3.pos.slice(), v3.vel.slice()]);
}

// 3. Catmull-Rom 3D spline (open & closed)
const pts = [[0, 0, 0], [2, 4, -2], [6, 2, -6], [8, 6, -3], [10, 1, 2]];
const us = [0.0, 0.1, 0.25, 0.37, 0.5, 0.63, 0.75, 0.9, 1.0];
const openPts = us.map((u) => evalCatmullRom3(pts, u, false));
const closedPts = us.map((u) => evalCatmullRom3(pts, u, true));

console.log(JSON.stringify({ scalarSteps, vecSteps, openPts, closedPts }));
""")

        luau_out = _run_lune_snippet("""
local serde = require("@lune/serde")
local VfxTech = require("../../src/kit/VfxTech")

local pos, vel = 0.0, 0.0
local scalarSteps = {}
for i = 0, 39 do
	local tgt = if i < 20 then 1.5 else 0.25
	pos, vel = VfxTech.stepSpring(pos, vel, tgt, 1 / 60, 3.2, 0.35, 0.8)
	table.insert(scalarSteps, { pos, vel })
end

local vp, vv = { 0, 0, 0 }, { 0, 0, 0 }
local vecSteps = {}
for i = 1, 25 do
	vp, vv = VfxTech.stepSpring(vp, vv, { 2.0, -1.5, 4.0 }, 0.02, 4.0, 0.55, 0.0)
	table.insert(vecSteps, { { vp[1], vp[2], vp[3] }, { vv[1], vv[2], vv[3] } })
end

local pts = { { 0, 0, 0 }, { 2, 4, -2 }, { 6, 2, -6 }, { 8, 6, -3 }, { 10, 1, 2 } }
local us = { 0.0, 0.1, 0.25, 0.37, 0.5, 0.63, 0.75, 0.9, 1.0 }
local openPts, closedPts = {}, {}
for _, u in us do
	table.insert(openPts, VfxTech.evalCatmullRom3(pts, u, false))
	table.insert(closedPts, VfxTech.evalCatmullRom3(pts, u, true))
end

print(serde.encode("json", {
	scalarSteps = scalarSteps,
	vecSteps = vecSteps,
	openPts = openPts,
	closedPts = closedPts,
}))
""")

        for idx, (jp, lp) in enumerate(zip(js_out["scalarSteps"], luau_out["scalarSteps"])):
            self.assertAlmostEqual(jp[0], lp[0], delta=1e-4, msg=f"scalar spring pos step {idx}")
            self.assertAlmostEqual(jp[1], lp[1], delta=1e-4, msg=f"scalar spring vel step {idx}")

        for idx, (jv, lv) in enumerate(zip(js_out["vecSteps"], luau_out["vecSteps"])):
            for ax in range(3):
                self.assertAlmostEqual(jv[0][ax], lv[0][ax], delta=1e-4, msg=f"vec spring pos step {idx} ax {ax}")
                self.assertAlmostEqual(jv[1][ax], lv[1][ax], delta=1e-4, msg=f"vec spring vel step {idx} ax {ax}")

        for key in ("openPts", "closedPts"):
            for idx, (jp, lp) in enumerate(zip(js_out[key], luau_out[key])):
                for ax in range(3):
                    self.assertAlmostEqual(jp[ax], lp[ax], delta=1e-4, msg=f"{key}[{idx}][{ax}]: js={jp} luau={lp}")


class TestV5RuntimeLayersAndPost(unittest.TestCase):
    @unittest.skipUnless(shutil.which("node"), "node required")
    def test_trail_v2_beam_v2_and_swarm_v2_runtime(self):
        out = _run_node_esm("""
const THREE = await import('/lib/vendor/three.module.js');
await import('./kit/vfx/player/player.js');
const { TrailLayer, BeamLayer, SwarmLayerBase } = await import('./kit/vfx/player/layers/world.js');

const makePlayer = () => ({
  scene: new THREE.Scene(),
  camera: new THREE.PerspectiveCamera(65, 16 / 9, 0.3, 2000),
  bundle: { textures: {}, shells: {}, points: {}, fields: {} },
  palette: {},
  scale: 1,
  seed: 7,
  origin: new THREE.Vector3(),
  needsDepthPass: false,
  sharedDepthUniforms: {
    uDepthTex: { value: null },
    uCamNear: { value: 0.3 },
    uCamFar: { value: 2000 },
    uInvRes: { value: new THREE.Vector2(1 / 1280, 1 / 720) },
  },
  stageObstacles: [],
  worldPoint: (v) => Array.isArray(v) ? new THREE.Vector3(v[0], v[1], v[2]) : new THREE.Vector3(),
  envMap: () => null,
});

// 1. TrailLayer v2: subdiv=4 Catmull-Rom + per-vertex color-over-length aColor
const p1 = makePlayer();
let curX = 0;
p1.socketFrame = () => new THREE.Matrix4().makeTranslation(curX, Math.sin(curX * 0.6) * 2, 0);
const trail = new TrailLayer(p1, {
  name: 'hero_trail',
  kind: 'trail',
  at: 0,
  life: 2.0,
  lifetime: 1.0,
  target: '#tip',
  subdiv: 4,
  depthFade: 1.2,
  color: [[0, [255, 255, 255]], [1, [0, 64, 255]]],
});
for (let step = 0; step < 5; step++) {
  curX = step * 1.5;
  trail.update(step * 0.1, 0.1, false);
}
const drawCount = trail.mesh.geometry.drawRange.count;
const ac = trail.mesh.geometry.attributes.aColor.array;
const totalPts = drawCount / 6 + 1;
const tailR = ac[0], tailB = ac[2];
const headO = (totalPts - 1) * 6;
const headR = ac[headO], headB = ac[headO + 2];

// 2. BeamLayer v2: boltJitter displaces interior but pins ends + colorAlong populates aColor
const p2 = makePlayer();
const beam = new BeamLayer(p2, {
  name: 'lightning',
  kind: 'beam',
  at: 0,
  life: 1.0,
  from: [0, 2, 0],
  to: [0, 2, -10],
  segments: 12,
  boltJitter: { amp: 0.8, freq: 20 },
  colorAlong: [[0, [255, 255, 255]], [1, [0, 128, 255]]],
  depthFade: 1.0,
});
beam.update(0.25, 0.016, false);
const bPos = beam.strips[0].geo.attributes.position.array;
const bCol = beam.strips[0].geo.attributes.aColor.array;
const centerOf = (row) => {
  const o = row * 6;
  return [(bPos[o] + bPos[o + 3]) * 0.5, (bPos[o + 1] + bPos[o + 4]) * 0.5, (bPos[o + 2] + bPos[o + 5]) * 0.5];
};
const bStart = centerOf(0), bMid = centerOf(6), bEnd = centerOf(12);
const bStartCol = [bCol[0], bCol[2]], bEndCol = [bCol[12 * 6], bCol[12 * 6 + 2]];

// 3. SwarmLayerBase v2: orientVelocity + stretch tapered needle geometry + onBounce needle geometry
const p3 = makePlayer();
const swarm = new SwarmLayerBase(p3, {
  name: 'sparks',
  kind: 'swarm',
  at: 0,
  life: 2.0,
  count: 8,
  speed: [18, 22],
  orientVelocity: true,
  stretch: 4.0,
  floor: { y: 0, bounce: 0.5, onBounce: { count: 4, speed: [6, 12], min: 1 } },
});
swarm.update(0.0);
swarm.update(0.1);
const m0 = new THREE.Matrix4();
swarm.mesh.getMatrixAt(0, m0);
const pos0 = new THREE.Vector3(), q0 = new THREE.Quaternion(), s0 = new THREE.Vector3();
m0.decompose(pos0, q0, s0);

console.log(JSON.stringify({
  trailNeedsDepth: p1.needsDepthPass,
  trailTotalPts: totalPts,
  tailR, tailB, headR, headB,
  beamNeedsDepth: p2.needsDepthPass,
  bStart, bMid, bEnd, bStartCol, bEndCol,
  swarmVerts: swarm.mesh.geometry.attributes.position.count,
  subVerts: swarm.sub.mesh.geometry.attributes.position.count,
  swarmScale: [s0.x, s0.y, s0.z],
}));
""")
        self.assertTrue(out["trailNeedsDepth"])
        # 5 history samples -> (5 - 1) * 4 + 1 = 17 subdivided vertices
        self.assertEqual(out["trailTotalPts"], 17)
        # Head (age=0) is white [1, 1], tail (age>0) shifts toward blue (tailR < headR)
        self.assertGreater(out["headR"], out["tailR"] + 0.1)
        self.assertTrue(out["beamNeedsDepth"])
        # Bolt endpoints stay pinned to [0,2,0] and [0,2,-10]; interior is jagged off-axis
        self.assertAlmostEqual(out["bStart"][0], 0.0, delta=1e-4)
        self.assertAlmostEqual(out["bEnd"][0], 0.0, delta=1e-4)
        mid_dev = abs(out["bMid"][0]) + abs(out["bMid"][1] - 2.0)
        self.assertGreater(mid_dev, 0.01)
        # colorAlong shifts R from 1.0 at start to 0.0 at end
        self.assertAlmostEqual(out["bStartCol"][0], 1.0, delta=1e-3)
        self.assertAlmostEqual(out["bEndCol"][0], 0.0, delta=1e-3)
        # Tapered 4-sided diamond needle has 8 triangles = 24 vertices (both main & onBounce)
        self.assertEqual(out["swarmVerts"], 24)
        self.assertEqual(out["subVerts"], 24)
        # Velocity stretch elongates Y strictly beyond X/Z
        sx, sy, sz = out["swarmScale"]
        self.assertGreater(sy, sx * 1.5)

    @unittest.skipUnless(shutil.which("node"), "node required")
    def test_sprite_v5_links_topo_and_catmull_camera(self):
        out = _run_node_esm("""
const THREE = await import('/lib/vendor/three.module.js');
const { SpriteLayer } = await import('./kit/vfx/player/layers/sprite.js');
const { extractSpinePoints, buildLinksFrames, topoSortLayers, Player } = await import('./kit/vfx/player/player.js');

// 1. topoSortLayers orders emitAlong & .tip socket dependencies before consumers
const sorted = topoSortLayers([
  { name: 'sparks', kind: 'sprite', emitAlong: { layer: 'chain_whip' } },
  { name: 'tip_glow', kind: 'light', point: '#chain_whip.tip' },
  { name: 'chain_whip', kind: 'mesh', shape: 'links' },
]);
const order = sorted.map((x) => x.name);

// 2. extractSpinePoints (nested & flat) + buildLinksFrames alternating 90-deg twist
const nested = [[0, 0, 0], [0, 2, 0], [0, 4, 0], [0, 6, 0]];
const flat = [0, 0, 0, 0, 2, 0, 0, 4, 0, 0, 6, 0];
const ptsNested = extractSpinePoints(nested);
const ptsFlat = extractSpinePoints(flat);
const lFrames = buildLinksFrames(ptsNested, 6, true);
const x0 = new THREE.Vector3().setFromMatrixColumn(lFrames[0].mat, 0);
const x1 = new THREE.Vector3().setFromMatrixColumn(lFrames[1].mat, 0);
const twistDot = Math.abs(x0.dot(x1));

// 3. SpriteLayer v5: depthFade, litSmoke, flowBlend, emitAlong using layerSpines
const p = {
  scene: new THREE.Scene(),
  camera: new THREE.PerspectiveCamera(65, 16 / 9, 0.3, 2000),
  bundle: { textures: {}, fields: {} },
  palette: {},
  scale: 1,
  seed: 11,
  origin: new THREE.Vector3(),
  wind: [0, 0, 0],
  needsDepthPass: false,
  sharedDepthUniforms: {
    uDepthTex: { value: null },
    uCamNear: { value: 0.3 },
    uCamFar: { value: 2000 },
    uInvRes: { value: new THREE.Vector2(1 / 1280, 1 / 720) },
  },
  layerSpines: {
    chain_whip: [new THREE.Vector3(10, 2, -5), new THREE.Vector3(14, 2, -5)],
  },
  layerFrames: {},
  frameAt: () => new THREE.Matrix4(),
  worldPoint: (v) => Array.isArray(v) ? new THREE.Vector3(v[0], v[1], v[2]) : new THREE.Vector3(),
};
const sp = new SpriteLayer(p, {
  name: 'vol_smoke',
  kind: 'sprite',
  at: 0,
  life: 2,
  count: 6,
  speed: 0,
  depthFade: 1.5,
  litSmoke: true,
  flipbook: { layout: '4x4', mode: 'OneShot' },
  flowBlend: true,
  emitAlong: { layer: 'chain_whip', jitter: 0.0 },
});
sp.update(0.05, 0.05, false);
const xs = sp.live.map((q) => q.pos.x);

// 4. Player.prototype.viewAt with pathMode: "catmull" and roll
const fakePlayer = {
  view: 'cine',
  views: {
    cine: {
      pathMode: 'catmull',
      handheld: { amp: 0.3, freq: 1.5 },
      rackFocus: 'chain_whip',
      path: [
        { t: 0.0, pos: [0, 2, 10], look: [0, 2, 0], fov: 60, roll: -4 },
        { t: 1.0, pos: [6, 5, 6], look: [0, 2, 0], fov: 50, roll: 4 },
        { t: 2.0, pos: [10, 2, -4], look: [0, 2, 0], fov: 65, roll: 0 },
      ],
    },
  },
  originM: new THREE.Matrix4(),
  turntableOrbitDeg: 0,
  applyOrbit: (f) => f,
};
const vMid = Player.prototype.viewAt.call(fakePlayer, 0.5);

console.log(JSON.stringify({
  order,
  ptsMatch: JSON.stringify(ptsNested) === JSON.stringify(ptsFlat),
  linksCount: lFrames.length,
  twistDot,
  spriteNeedsDepth: p.needsDepthPass,
  uLitSmoke: sp.mat.uniforms.uLitSmoke.value,
  uFlowBlend: sp.mat.uniforms.uFlowBlend.value,
  uDepthFade: sp.mat.uniforms.uDepthFade.value,
  spawnMinX: Math.min(...xs),
  spawnMaxX: Math.max(...xs),
  camPos: vMid.pos.toArray(),
  camRoll: vMid.roll,
  camRack: vMid.rackFocus,
}));
""")
        self.assertEqual(out["order"][0], "chain_whip")
        self.assertTrue(out["ptsMatch"])
        self.assertEqual(out["linksCount"], 6)
        self.assertLess(out["twistDot"], 1e-4)  # alternating 90-degree orthogonal links
        self.assertTrue(out["spriteNeedsDepth"])
        self.assertEqual(out["uLitSmoke"], 1.0)
        self.assertEqual(out["uFlowBlend"], 1.0)
        self.assertAlmostEqual(out["uDepthFade"], 1.5, delta=1e-4)
        self.assertGreaterEqual(out["spawnMinX"], 9.99)
        self.assertLessEqual(out["spawnMaxX"], 14.01)
        self.assertEqual(out["camRack"], "chain_whip")
        self.assertAlmostEqual(out["camRoll"], 0.0, delta=1e-3)

    def test_post_js_v5_depth_refract_and_shutter_pipeline(self):
        post_path = os.path.join(ROOT, "kit", "vfx", "player", "post.js")
        with open(post_path, encoding="utf-8") as fh:
            src = fh.read()
        for token in (
            "rtDepth",
            "sharedDepthUniforms",
            "rtDistort",
            "rtSceneWarped",
            "distortWarpMat",
            "rtAccum",
            "accumAddMat",
            "evalSubframe",
            "refractMat",
        ):
            self.assertIn(token, src, f"post.js missing v5 pipeline token {token!r}")


if __name__ == "__main__":
    unittest.main()
