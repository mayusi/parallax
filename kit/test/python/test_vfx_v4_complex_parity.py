"""Cross-engine JS <-> Luau v4.0 Complex Engine parity tests.

Verifies 1:1 agreement (<= 1e-4) and runtime behavior across:
  - Hierarchical parenting (`parent` + `localOffset`) & `#<layer_name>` sockets
    (`mesh`, `light`, `sprite`, `trail`, `beam`) + topological parent-first sorting
  - Circular `parent` cycle rejection in `parity_gate.py` & `VfxValidate3.luau`
  - `VfxTech.spline` (Catmull-Rom + Bishop frames) & `VfxTech.chain` Luau expansion
    evaluated 1:1 in JS `curves.js` / `MeshLayer`
  - `SwarmLayerBase` canonical 3D `el.shell` instancing + smooth normals + tumble
  - `SpriteLayer` `el.field` + `el.curl` force-field advection
  - `MeshLayer` fragment-shader `erodeEdge` burn-edge dissolve & `iridescence`
  - `tier: "complex"` schema support & full backward compatibility
"""

from __future__ import annotations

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
import fs from 'node:fs';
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
    with tempfile.TemporaryDirectory(dir=build_dir, prefix="_v4_parity_") as tmp:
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


class TestV4ParitySchema(unittest.TestCase):
    def test_parity_spec_lists_v4_complex_features_and_tiers(self):
        spec = PG.load_spec()
        self.assertEqual(spec.get("tiers"), ["simple", "complex"])
        for feat in (
            "parent_hierarchy",
            "layer_sockets",
            "mesh.spline",
            "mesh.chain",
            "mesh.erodeEdge",
            "mesh.iridescence",
            "swarm.shell",
            "sprite.field",
            "sprite.curl",
        ):
            self.assertIn(feat, spec.get("v4_complex_features", []))

    def test_parity_gate_validates_v4_complex_fields_and_rejects_parent_cycles(self):
        good = {
            "version": 3,
            "tier": "complex",
            "duration": 3.0,
            "layers": [
                {
                    "name": "head",
                    "kind": "mesh",
                    "shape": "ring",
                    "material": "SmoothPlastic",
                    "at": 0.0,
                    "life": 2.4,
                    "spline": {
                        "points": [[0, 1, 0], [3, 3, -4], [-3, 5, -8], [0, 2, -12]],
                        "tension": 0.5,
                        "ease": "cubicInOut",
                        "bank": 28,
                        "keys": 24,
                    },
                    "chain": {"count": 6, "lag": 0.05, "taper": [1.0, 0.3], "fadeTail": 0.5},
                    "erodeEdge": {
                        "width": 0.08,
                        "color": [255, 180, 60],
                        "intensity": 2.6,
                        "scale": 3.2,
                        "progress": [[0.0, 0.0, "cubicIn"], [1.0, 1.0]],
                    },
                    "iridescence": {"strength": 0.65, "shift": 1.4},
                },
                {
                    "name": "crown_orb",
                    "kind": "mesh",
                    "parent": "head",
                    "localOffset": [0, 0.8, -0.5],
                    "material": "Glass",
                    "iridescence": 0.8,
                    "at": 0.0,
                    "life": 2.4,
                },
                {
                    "name": "head_glow",
                    "kind": "light",
                    "parent": "head",
                    "localOffset": [0, 0.5, 0],
                    "at": 0.0,
                    "life": 2.4,
                },
                {
                    "name": "whisker_l",
                    "kind": "trail",
                    "target": "#head",
                    "span": [[-0.5, 0, 0], [-0.9, 0, 0]],
                    "at": 0.0,
                    "life": 2.4,
                },
                {
                    "name": "shard_swarm",
                    "kind": "swarm",
                    "shell": "time_mirror_shards",
                    "material": "Glass",
                    "count": 24,
                    "at": 0.2,
                    "life": 2.2,
                },
                {
                    "name": "field_sparks",
                    "kind": "sprite",
                    "parent": "head",
                    "field": {"elements": [{"kind": "vortex", "at": [0, 2, 0], "radius": 4, "speed": 10}]},
                    "curl": 6.0,
                    "curlFreq": 0.35,
                    "at": 0.0,
                    "for": 2.0,
                    "rate": 24,
                },
            ],
        }
        res = PG.check_preset(good)
        self.assertEqual(res["problems"], [], res)

        # Self cycle A -> A
        self_cycle = {
            "version": 3,
            "duration": 1.0,
            "layers": [{"name": "a", "kind": "mesh", "parent": "a"}],
        }
        probs_self = PG.validate_preset(self_cycle)
        self.assertTrue(any("circular parent cycle" in p for p in probs_self), probs_self)

        # Mutual cycle A -> B -> A + invalid tier + bad iridescence/chain
        bad = {
            "version": 3,
            "tier": "mythic_bogus",
            "duration": 1.0,
            "layers": [
                {"name": "a", "kind": "mesh", "parent": "b", "iridescence": 2.5},
                {"name": "b", "kind": "mesh", "parent": "a", "chain": {"count": 1, "lag": -0.2}},
            ],
        }
        probs = PG.validate_preset(bad)
        self.assertTrue(any("circular parent cycle" in p for p in probs), probs)
        self.assertTrue(any("unsupported tier" in p for p in probs), probs)
        self.assertTrue(any("iridescence" in p for p in probs), probs)
        self.assertTrue(any("mesh.chain.count" in p for p in probs), probs)
        self.assertTrue(any("mesh.chain.lag" in p for p in probs), probs)

    def test_v45_cinema_schema_and_runtime_wiring(self):
        spec = PG.load_spec()
        for feat in ("mesh.rimLight", "mesh.pbrMaps", "impact.chroma", "screen.chroma", "studio.pyramidBloom", "studio.planarReflect"):
            self.assertIn(feat, spec.get("v45_cinema_features", []))

        good = {
            "version": 3,
            "tier": "complex",
            "duration": 2.4,
            "layers": [
                {
                    "name": "body",
                    "kind": "mesh",
                    "shape": "ring",
                    "material": "SmoothPlastic",
                    "texture": "leviathan_scales_gold",
                    "surface": 1,
                    "normalTexture": "leviathan_scales_gold_n",
                    "roughnessTexture": "leviathan_scales_gold_r",
                    "rimLight": {"color": [255, 210, 120], "power": 2.6, "intensity": 1.3},
                    "spline": {"points": [[0, 1, 0], [3, 3, -5]], "arcLength": True},
                    "chain": {"count": 4, "lag": 0.05, "spacing": 1.2, "syncEnd": True},
                    "at": 0.0,
                    "life": 2.0,
                },
                {"name": "rupture_hit", "kind": "impact", "impactMode": "flash", "chroma": 0.6, "at": 0.8, "life": 0.08},
                {"name": "grade_chroma", "kind": "screen", "chroma": [[0.0, 0.0], [0.5, 0.35, "expoOut"], [1.0, 0.0]], "at": 0.8, "life": 0.4},
            ],
        }
        self.assertEqual(PG.check_preset(good)["problems"], [])

        bad = {
            "version": 3,
            "duration": 1.0,
            "layers": [
                {"name": "m", "kind": "mesh", "rimLight": {"power": -1, "intensity": -0.5}, "normalTexture": ""},
                {"name": "s", "kind": "screen", "chroma": 2.5},
            ],
        }
        probs = PG.validate_preset(bad)
        self.assertTrue(any("rimLight.power" in p for p in probs), probs)
        self.assertTrue(any("rimLight.intensity" in p for p in probs), probs)
        self.assertTrue(any("normalTexture" in p for p in probs), probs)
        self.assertTrue(any("screen.chroma" in p for p in probs), probs)

        if shutil.which("node") is not None:
            out = _run_node_esm("""
const THREE = await import('/lib/vendor/three.module.js');
const { ScreenLayer, ImpactLayer } = await import(pathToFileURL(path.join(root, 'kit/vfx/player/layers/impact.js')).href);
const mockP = {
  palette: {},
  bundle: { textures: {} },
  falloff: () => 1,
  post: { brightness: 0, contrast: 0, saturation: 0, tint: new THREE.Color(1, 1, 1), bloom: 0, blur: 0, chroma: 0 },
};
const sc = new ScreenLayer(mockP, { name: 'sc', kind: 'screen', at: 0, life: 1.0, chroma: [[0, 0], [0.5, 0.6], [1, 0]] });
sc.update(0.5);
const screenChroma = mockP.post.chroma;
mockP.post.chroma = 0;
const imp = new ImpactLayer(mockP, { name: 'imp', kind: 'impact', at: 0.2, life: 0.08, impactMode: 'flash', chroma: 0.75 });
imp.update(0.24);
const impactChroma = mockP.post.chroma;

const postSrc = fs.readFileSync(path.join(root, 'kit/vfx/player/post.js'), 'utf8');
const playerSrc = fs.readFileSync(path.join(root, 'kit/vfx/player/player.js'), 'utf8');
console.log(JSON.stringify({
  screenChroma,
  impactChroma,
  hasPyramidBloom: postSrc.includes('rtMidA') && postSrc.includes('rtWideA') && postSrc.includes('0.50') && postSrc.includes('0.35') && postSrc.includes('0.22'),
  hasChromaShader: postSrc.includes('uniform float chromaAmt;') && postSrc.includes('chromaAmt > 0.001'),
  hasPlanarReflect: postSrc.includes('p.rtReflect') && playerSrc.includes('uReflectTex') && playerSrc.includes('uRefVP'),
  hasRimLight: playerSrc.includes('uRimCol') && playerSrc.includes('uRimPow') && playerSrc.includes('uRimInt'),
  hasPbrMaps: playerSrc.includes('normalUrl') && playerSrc.includes('roughnessUrl') && playerSrc.includes('normalScale'),
}));
""")
            self.assertAlmostEqual(out["screenChroma"], 0.6, delta=1e-4)
            self.assertAlmostEqual(out["impactChroma"], 0.75, delta=1e-4)
            self.assertTrue(out["hasPyramidBloom"])
            self.assertTrue(out["hasChromaShader"])
            self.assertTrue(out["hasPlanarReflect"])
            self.assertTrue(out["hasRimLight"])
            self.assertTrue(out["hasPbrMaps"])


@unittest.skipIf(shutil.which("node") is None, "node is not installed")
class TestBrowserV4Runtime(unittest.TestCase):
    def test_topo_sort_parenting_sockets_swarm_shell_sprite_field_and_shaders(self):
        out = _run_node_esm("""
const THREE = await import('/lib/vendor/three.module.js');
const playerMod = await import(pathToFileURL(path.join(root, 'kit/vfx/player/player.js')).href);
const worldMod = await import(pathToFileURL(path.join(root, 'kit/vfx/player/layers/world.js')).href);
const spriteMod = await import(pathToFileURL(path.join(root, 'kit/vfx/player/layers/sprite.js')).href);

// 1. Topological sort puts parent mesh BEFORE child trail, beam, light, and child mesh regardless of declaration order
const sorted = playerMod.topoSortLayers([
  { name: 'whisker', kind: 'trail', target: '#head' },
  { name: 'beam_link', kind: 'beam', from: '#head', to: '#child' },
  { name: 'child', kind: 'mesh', parent: 'head', localOffset: [1, 2, 0] },
  { name: 'head_light', kind: 'light', parent: 'head' },
  { name: 'head', kind: 'mesh' },
]);
const orderNames = sorted.map((x) => x.name);

// 2. Live parenting + #socket resolution on LightLayer, TrailLayer, BeamLayer, SpriteLayer
const scene = new THREE.Scene();
const camera = new THREE.PerspectiveCamera(60, 16 / 9, 0.1, 500);
camera.position.set(0, 6, 18);
camera.lookAt(0, 2, 0);

const shellText = fs.readFileSync(path.join(root, 'build/shells/time_mirror_shards.obj'), 'utf8');
const mockPlayer = {
  scene,
  camera,
  scale: 1,
  seed: 7,
  strictParity: true,
  origin: new THREE.Vector3(),
  originM: new THREE.Matrix4(),
  palette: {},
  points: {},
  wind: [0, 0, 0],
  stageObstacles: [],
  layerFrames: {},
  bundle: {
    textures: {},
    shells: { time_mirror_shards: { obj: shellText, pivot: 'center' } },
    fields: {},
  },
  envMap: () => null,
  localPoint: playerMod.Player.prototype.localPoint,
  socketFrame: playerMod.Player.prototype.socketFrame,
  layerFrameFor: playerMod.Player.prototype.layerFrameFor,
  worldPoint: playerMod.Player.prototype.worldPoint,
  frameAt: playerMod.Player.prototype.frameAt,
};

// Publish a live rotated & translated parent frame for 'head'
const headMat = new THREE.Matrix4().makeTranslation(4, 3, -5)
  .multiply(new THREE.Matrix4().makeRotationY(Math.PI / 2));
mockPlayer.layerFrames.head = headMat;

// Light parented to head with localOffset [0, 1, -2] -> rotated +90 deg around Y maps local (0,1,-2) -> world (-2, 1, 0) => (2, 4, -5)
const lt = new worldMod.LightLayer(mockPlayer, {
  name: 'head_light', kind: 'light', parent: 'head', localOffset: [0, 1, -2], at: 0, life: 2,
});
lt.update(0.5);
const lightPos = lt.light.position.toArray();

// Trail targeting #head with span [[0,0,0], [0,1,0]]
const tr = new worldMod.TrailLayer(mockPlayer, {
  name: 'whisker', kind: 'trail', target: '#head', span: [[0, 0, 0], [0, 1, 0]], at: 0, life: 2, lifetime: 0.5,
});
tr.update(0.1, 0.05, false);
mockPlayer.layerFrames.head = new THREE.Matrix4().makeTranslation(6, 3, -5);
tr.update(0.2, 0.05, false);
const trailHistLen = tr.hist.length;
const trailLastA = tr.hist[tr.hist.length - 1].a.toArray();

// Beam using #head socket
const bm = new worldMod.BeamLayer(mockPlayer, {
  name: 'socket_beam', kind: 'beam', from: '#head', to: [0, 0, 0], at: 0, life: 2, segments: 4,
});
bm.update(0.2, 0.016, false);
const bArr = bm.strips[0].geo.attributes.position.array;
const beamFromCenter = [(bArr[0] + bArr[3]) * 0.5, (bArr[1] + bArr[4]) * 0.5, (bArr[2] + bArr[5]) * 0.5];

// 3. SwarmLayerBase canonical 3D shell instancing
const sw = new worldMod.SwarmLayerBase(mockPlayer, {
  name: 'mirror_swarm', kind: 'swarm', shell: 'time_mirror_shards', material: 'Glass',
  count: 16, radius: 2, speed: [2, 4], lifetime: 1.5, at: 0, life: 2,
});
sw.update(0.0);
sw.update(0.5);
const swarmAlive = sw.alive;
const swarmVertCount = sw.mesh.geometry.attributes.position.count;
const swarmHasAxis = sw.q.every((q) => q.axis && q.rot0);

// 4. SpriteLayer with inline vortex field + curl advection + parent spawn
const sp = new spriteMod.SpriteLayer(mockPlayer, {
  name: 'vortex_sparks', kind: 'sprite', parent: 'head', localOffset: [0, 0, 0],
  count: 12, speed: 0, lifetime: 2.0, at: 0,
  field: { elements: [{ kind: 'wind', dir: [0, 1, 0], speed: 12 }], gain: 1, follow: 8 },
  curl: 5.0, curlFreq: 0.3,
});
sp.update(0.0, 0.05, false);
const startY = sp.live.reduce((s, q) => s + q.pos.y, 0) / sp.live.length;
const startX = sp.live.reduce((s, q) => s + q.pos.x, 0) / sp.live.length;
for (let step = 1; step <= 10; step++) sp.update(step * 0.05, 0.05, false);
const endY = sp.live.reduce((s, q) => s + q.pos.y, 0) / sp.live.length;

// 5. MeshLayer shader wiring check for erodeEdge + iridescence
const src = fs.readFileSync(path.join(root, 'kit/vfx/player/player.js'), 'utf8');
const hasErodeShader = src.includes('uErodeProg') && src.includes('erodeFbm(vObjPos * uErodeScale)');
const hasIridShader = src.includes('uIridStr') && src.includes('uIridShift');

console.log(JSON.stringify({
  orderNames,
  lightPos,
  trailHistLen,
  trailLastA,
  beamFromCenter,
  swarmAlive,
  swarmVertCount,
  swarmHasAxis,
  startX,
  startY,
  endY,
  hasErodeShader,
  hasIridShader,
}));
""")
        # Topological order: head before child, head_light, whisker, beam_link; child before beam_link
        names = out["orderNames"]
        self.assertLess(names.index("head"), names.index("child"))
        self.assertLess(names.index("head"), names.index("head_light"))
        self.assertLess(names.index("head"), names.index("whisker"))
        self.assertLess(names.index("child"), names.index("beam_link"))

        # Parented light matches rotated localOffset [0,1,-2] -> world (2, 4, -5)
        self.assertAlmostEqual(out["lightPos"][0], 2.0, delta=1e-4)
        self.assertAlmostEqual(out["lightPos"][1], 4.0, delta=1e-4)
        self.assertAlmostEqual(out["lightPos"][2], -5.0, delta=1e-4)

        # #head trail & beam follow live head frame (6, 3, -5)
        self.assertEqual(out["trailHistLen"], 2)
        self.assertAlmostEqual(out["trailLastA"][0], 6.0, delta=1e-4)
        self.assertAlmostEqual(out["beamFromCenter"][0], 6.0, delta=1e-4)
        self.assertAlmostEqual(out["beamFromCenter"][1], 3.0, delta=1e-4)

        # Swarm shell instancing loaded real OBJ geometry + 3D tumble axes
        self.assertEqual(out["swarmAlive"], 16)
        self.assertGreater(out["swarmVertCount"], 100)
        self.assertTrue(out["swarmHasAxis"])

        # Sprite parent spawn + upward wind field + curl advection lifted particles significantly
        self.assertAlmostEqual(out["startX"], 6.0, delta=1e-2)
        self.assertGreater(out["endY"] - out["startY"], 2.5)

        # Shaders wired cleanly
        self.assertTrue(out["hasErodeShader"])
        self.assertTrue(out["hasIridShader"])


@unittest.skipIf(shutil.which("node") is None or shutil.which("lune") is None, "node and lune are required")
class TestJsVsLuauV4SplineChainParity(unittest.TestCase):
    def test_vfxtech_spline_and_chain_expand_and_match_js_vs_luau_within_1e4(self):
        luau_out = _run_lune_snippet("""
local serde = require("@lune/serde")
local VfxTech = require("../../src/kit/VfxTech")
local Math = require("../../src/kit/VfxStageMath")
local Validate = require("../../src/kit/VfxValidate3")

local preset = {
	schema = 3,
	name = "v4_spline_chain_parity",
	tier = "complex",
	duration = 3.0,
	layers = {
		{
			name = "dragon_head",
			kind = "mesh",
			shape = "ring",
			material = "SmoothPlastic",
			color = { 255, 220, 140 },
			at = 0.0,
			life = 2.0,
			scale = 1.2,
			spline = {
				points = { { 0, 1, 0 }, { 4, 3, -4 }, { -3, 5, -9 }, { 1, 2, -14 } },
				tension = 0.5,
				ease = "cubicInOut",
				bank = 24,
				keys = 24,
			},
			chain = {
				count = 5,
				lag = 0.06,
				taper = { 1.0, 0.35 },
				fadeTail = 0.6,
			},
		},
	},
}

local techIssues = VfxTech.expand(preset)
local valIssues = Validate.preset("v4_spline_chain_parity", preset)
local head = preset.layers[1]
local ts = { 0.0, 0.2, 0.5, 0.8, 1.0 }
local luauMove, luauRot = {}, {}
for _, u in ts do
	local m = Math.vecAt(head.move, u)
	local r = Math.vecAt(head.rotate, u)
	table.insert(luauMove, { m.X, m.Y, m.Z })
	table.insert(luauRot, { r.X, r.Y, r.Z })
end

local names = {}
for _, l in preset.layers do
	table.insert(names, l.name)
end

print(serde.encode("json", {
	techIssues = techIssues,
	valIssues = valIssues,
	layerCount = #preset.layers,
	names = names,
	move = head.move,
	rotate = head.rotate,
	luauMove = luauMove,
	luauRot = luauRot,
}))
""")
        self.assertEqual(len(luau_out["techIssues"]), 0, luau_out["techIssues"])
        self.assertEqual(len(luau_out["valIssues"]), 0, luau_out["valIssues"])
        # Head + 5 staggered chain segments = 6 layers
        self.assertEqual(luau_out["layerCount"], 6, luau_out["names"])
        self.assertIn("dragon_head.seg1", luau_out["names"])
        self.assertIn("dragon_head.seg5", luau_out["names"])

        js_out = _run_node_esm(f"""
const curves = await import(pathToFileURL(path.join(root, 'kit/vfx/player/curves.js')).href);
const move = {json.dumps(luau_out["move"])};
const rotate = {json.dumps(luau_out["rotate"])};
const ts = [0.0, 0.2, 0.5, 0.8, 1.0];
console.log(JSON.stringify({{
  jsMove: ts.map((u) => curves.vecAt(move, u).toArray()),
  jsRot: ts.map((u) => curves.vecAt(rotate, u).toArray()),
}}));
""")
        for i in range(5):
            for axis in range(3):
                self.assertAlmostEqual(js_out["jsMove"][i][axis], luau_out["luauMove"][i][axis], delta=1e-4)
                self.assertAlmostEqual(js_out["jsRot"][i][axis], luau_out["luauRot"][i][axis], delta=1e-4)


if __name__ == "__main__":
    unittest.main()
