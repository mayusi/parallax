// layers/sprite.js — texture loading, calibration state, material overrides, and instanced SpriteLayer.
import * as THREE from "/lib/vendor/three.module.js";
import { numAt, colorAt, rangeRand, mulberry } from "../curves.js";
import { DEG, v3, hashName } from "../pov.js";

// calibration multipliers (brightness curves measured against the Roblox booth; see kit/vfx/calibrate.py)
export const CAL_DEFAULT = Object.freeze({ sprite: 0.4, beam: 0.7, light: 18 }); // rounds 3-9 (hand-set): the charge phase follows sprites, the hit follows beams, the base is the arena
export const CAL = { ...CAL_DEFAULT };
const spriteRules = { fieldAt: null, curl3: null };
export function configureSpriteRules(rules) { Object.assign(spriteRules, rules); }

// MEASURED CALIBRATION (LIMITATIONS_FIXES_V4 VFX-X / Phase 1 item 3): assets/effects/_calibrated.json rides in the bundle
// (bundle.calibration: kit/vfx/calibrate.py fit - a least-squares fit of the Studio booth against this player under
// each judging sky). Its "all" multipliers, then the preset's own sky's, laid over the hand-set ones; none: the hand-set
// ones, said in the metrics -> where the numbers came from
export function applyCalibration(cal, sky) {
  Object.assign(CAL, CAL_DEFAULT);
  if (!cal || typeof cal !== "object") return "hand-set (no assets/effects/_calibrated.json)";
  const pick = (o) => { for (const k of Object.keys(CAL_DEFAULT)) if (o && typeof o[k] === "number" && isFinite(o[k]) && o[k] > 0) CAL[k] = o[k]; };
  pick(cal.all);
  const own = cal.skies && cal.skies[sky];
  pick(own);
  return own ? `measured (${sky})` : (cal.all ? "measured (all skies)" : "hand-set (the calibration names no multipliers)");
}

// ---------------------------------------------------------------- textures
const texCache = new Map();
// every texture load in flight: a recording must not draw frame 1 before its pictures arrive (a layer in the first
// fraction of a second recorded invisible - flame_arc's ignition licks, 2026-10-16)
const texPending = new Set();
export function loadTex(url) {
  let done;
  const pr = new Promise((r) => { done = r; });
  texPending.add(pr);
  const settle = () => { texPending.delete(pr); done(); };
  return new THREE.TextureLoader().load(url, settle, undefined, settle);
}
export async function texturesSettled(ms = 8000) { // resolves when every texture asked for so far has loaded (or failed), or after ms
  const until = performance.now() + ms;
  while (texPending.size && performance.now() < until) await Promise.race([Promise.all([...texPending]), new Promise((r) => setTimeout(r, 100))]);
  return texPending.size === 0;
}
// view variants (impostors): the texture whose yaw is nearest the camera's angle round the effect (VfxStage.pickView)
export function pickView(views, p) {
  const c = p.camera.position.clone().sub(p.origin || new THREE.Vector3());
  const yaw = ((Math.atan2(-c.x, c.z) * 180 / Math.PI) % 360 + 360) % 360;
  let best = null, bestD = Infinity;
  for (const [k, tex] of Object.entries(views)) { const d = Math.abs(((yaw - Number(k)) + 540) % 360 - 180); if (d < bestD) { best = tex; bestD = d; } }
  return best;
}
// surface-aware layers: `onMaterial` overrides picked by the ground material (VfxStage withMaterial: same rule)
export function withMaterial(el, mat) {
  const om = el.onMaterial; if (!om) return el;
  let pick = null;
  for (const [pattern, over] of Object.entries(om)) if (pattern !== "*" && pattern.split("|").includes(mat)) pick = over;
  pick = pick || om["*"]; if (!pick) return el;
  if (pick.mute) return null;
  const c = Object.assign({}, el, pick); delete c.onMaterial; return c;
}
// lit variants (a sprite's `lit` = { left, right, top, back, front }): the texture whose baked key light matches where the
// scene's sun is seen from the camera - the same rule as VfxStage.pickLit (sun high = top)
export function pickLit(lit, p) {
  const want = (() => {
    const sun = p.env && p.env.sun ? p.env.sun.position.clone().normalize() : new THREE.Vector3(0, 1, 0);
    if (sun.y >= 0.6) return "top"; // a sun above ~37 degrees lights the top (VfxStage.pickLit: same rule)
    const travel = new THREE.Vector3(-sun.x, 0, -sun.z);
    const right = new THREE.Vector3(1, 0, 0).applyQuaternion(p.camera.quaternion);
    const look = new THREE.Vector3(0, 0, -1).applyQuaternion(p.camera.quaternion); look.y = 0; if (look.lengthSq() > 1e-6) look.normalize();
    const dr = travel.dot(right), df = travel.dot(look);
    return Math.abs(dr) >= Math.abs(df) ? (dr > 0 ? "left" : "right") : (df > 0 ? "front" : "back");
  })();
  if (lit[want]) return lit[want];
  for (const k of ["top", "left", "right", "front", "back"]) if (lit[k]) return lit[k];
  return null;
}
// blockout (kit vfx play --blockout): every texture becomes one soft blob and meshes go plain, so an effect's TIMING
// and SHAPES are judged before any texture work (the pros block in, in context, first: GDC 2023 VFX roundtable)
let blockTex = null;
export function blockoutTexture() {
  if (blockTex) return blockTex;
  const c = document.createElement("canvas"); c.width = c.height = 64; const g = c.getContext("2d");
  const r = g.createRadialGradient(32, 32, 0, 32, 32, 32); r.addColorStop(0, "rgba(255,255,255,1)"); r.addColorStop(0.55, "rgba(255,255,255,0.85)"); r.addColorStop(1, "rgba(255,255,255,0)");
  g.fillStyle = r; g.fillRect(0, 0, 64, 64);
  blockTex = new THREE.CanvasTexture(c); blockTex.colorSpace = THREE.SRGBColorSpace; return blockTex;
}
export function texture(bundle, key) {
  if (!key) return null;
  if (bundle.blockout) return blockoutTexture();
  const e = bundle.textures[key];
  if (!e) return null;
  if (!texCache.has(key)) {
    const t = loadTex(e.url);
    t.colorSpace = THREE.SRGBColorSpace;
    t.wrapS = t.wrapT = THREE.RepeatWrapping;
    texCache.set(key, t);
  }
  return texCache.get(key);
}
export function gridOf(bundle, key) { const e = bundle.textures[key]; return e ? (Array.isArray(e.grid) ? e.grid : [e.grid || 1, e.grid || 1]) : [1, 1]; }
export function maxLife(v) { return v == null ? 1 : (typeof v === "number" ? v : v[1]); }

// ---------------------------------------------------------------- sprites: one instanced quad mesh per layer, CPU sim
export const SPRITE_VS = `
attribute vec3 iPos; attribute vec3 iVel; attribute vec4 iMisc; // size, rot(rad), squash, alpha
attribute vec4 iColor; attribute vec3 iFrame; // frame a, frame b, crossfade t (Roblox FlipbookBlendFrames)
uniform int orientation; uniform float cells; uniform vec2 grid; uniform float zOff;
uniform float floorY; uniform float groundLift;
varying vec2 vUv; varying vec2 vUv2; varying float vMix; varying vec4 vColor; varying vec2 vQuadUv;
vec2 cellUv(float f) { float col = mod(f, grid.x); float row = floor(f / grid.x); return vec2((uv.x + col) / grid.x, 1.0 - (1.0 - uv.y + row) / grid.y); }
void main() {
  vec2 corner = position.xy; // -0.5..0.5
  vQuadUv = uv;
  float s = iMisc.x; float rot = iMisc.y; float sq = iMisc.z;
  vec2 sz = vec2(s / (1.0 + max(sq, 0.0)), s * (1.0 + max(sq, 0.0)));
  if (sq < 0.0) sz = vec2(s * (1.0 - sq), s / (1.0 - sq));
  vec2 c = corner * sz;
  float cr = cos(rot), sr = sin(rot);
  vec2 r = vec2(c.x * cr - c.y * sr, c.x * sr + c.y * cr);
  vec3 right, up;
  vec3 toCamRaw = cameraPosition - iPos;
  vec3 toCam = length(toCamRaw) > 1e-4 ? normalize(toCamRaw) : vec3(0.0, 0.0, 1.0);
  if (orientation == 2) { // VelocityParallel: like Roblox, the texture's UP runs along the velocity (streak textures are
    // drawn vertical; squash stretches along it). The quad's X along it drew every spark as a bar across its path (2026-10-15)
    vec3 d = length(iVel) > 1e-4 ? normalize(iVel) : vec3(0.0, 1.0, 0.0);
    up = d; vec3 rAxis = cross(d, toCam); right = length(rAxis) > 1e-4 ? normalize(rAxis) : vec3(1.0, 0.0, 0.0);
  } else if (orientation == 3) { // VelocityPerpendicular: the quad lies across the velocity (its normal = velocity)
    vec3 n = length(iVel) > 1e-4 ? normalize(iVel) : vec3(0.0, 1.0, 0.0);
    vec3 a = abs(n.y) < 0.9 ? vec3(0.0, 1.0, 0.0) : vec3(1.0, 0.0, 0.0);
    right = normalize(cross(a, n)); up = cross(n, right);
  } else if (orientation == 1) { // FacingCameraWorldUp (ground-safe: avoids NaN when camera is straight overhead)
    up = vec3(0.0, 1.0, 0.0); vec3 rAxis = cross(up, toCam); right = length(rAxis) > 1e-4 ? normalize(rAxis) : vec3(1.0, 0.0, 0.0);
  } else { // FacingCamera
    vec3 rAxis = cross(vec3(0.0, 1.0, 0.0), toCam); right = length(rAxis) > 1e-4 ? normalize(rAxis) : vec3(1.0, 0.0, 0.0); up = cross(toCam, right);
  }
  vec3 world = iPos + right * r.x + up * r.y + toCam * zOff; // ZOffset: Roblox pushes the sprite toward the camera (studs)
  if (groundLift > 0.0) { // keep ground-lifted flipbooks cleanly above the floor at steep/overhead camera angles
    float halfExtentY = abs(right.y) * 0.5 * sz.x + abs(up.y) * 0.5 * sz.y;
    float minY = iPos.y - halfExtentY;
    if (minY < floorY + 0.02) world.y += (floorY + 0.02 - minY);
  }
  gl_Position = projectionMatrix * viewMatrix * vec4(world, 1.0);
  vUv = cellUv(iFrame.x); vUv2 = cellUv(iFrame.y); vMix = iFrame.z;
  vColor = vec4(iColor.rgb, iColor.a * iMisc.w); // iMisc.w = 1 - the transparency curve: written since the player's first version, never READ until 2026-10-22 (every sprite showed no fade in / out)
}`;
export const SPRITE_FS = `
uniform sampler2D map; uniform float lightEmission; uniform float brightness; uniform float dimming;
uniform float uFlowBlend; uniform float uLitSmoke; uniform vec3 uKeyCol; uniform vec3 uShadowCol; uniform vec3 uRimCol; uniform float uRimStr;
uniform float uDepthFade; uniform sampler2D uDepthTex; uniform float uCamNear; uniform float uCamFar; uniform vec2 uInvRes;
varying vec2 vUv; varying vec2 vUv2; varying float vMix; varying vec4 vColor; varying vec2 vQuadUv;
float linDepth(float d) { float z = d * 2.0 - 1.0; return (2.0 * uCamNear * uCamFar) / max(uCamFar + uCamNear - z * (uCamFar - uCamNear), 1e-4); }
void main() {
  vec4 t;
  if (vMix > 0.0 && uFlowBlend > 0.001) {
    vec4 t0 = texture2D(map, vUv);
    vec4 t1 = texture2D(map, vUv2);
    vec2 flow = (t1.rg - t0.rg) * (0.032 * uFlowBlend);
    t = mix(texture2D(map, vUv + flow * vMix), texture2D(map, vUv2 - flow * (1.0 - vMix)), vMix);
  } else {
    t = texture2D(map, vUv);
    if (vMix > 0.0) t = mix(t, texture2D(map, vUv2), vMix);
  }
  float a = t.a * vColor.a;
  vec3 c = t.rgb * vColor.rgb * brightness * dimming;
  if (uLitSmoke > 0.5) {
    vec2 q = vQuadUv * 2.0 - 1.0;
    float r2 = clamp(dot(q, q), 0.0, 1.0);
    vec3 n = normalize(vec3(q.x, q.y, sqrt(max(0.04, 1.0 - r2))));
    float keyN = clamp(dot(n, normalize(vec3(-0.45, 0.72, 0.52))) * 0.5 + 0.5, 0.0, 1.0);
    float rimN = pow(1.0 - clamp(n.z, 0.0, 1.0), 2.2) * uRimStr;
    vec3 litTint = mix(uShadowCol, uKeyCol, keyN) + uRimCol * rimN;
    c *= litTint;
  }
  if (uDepthFade > 0.001) {
    float sd = texture2D(uDepthTex, gl_FragCoord.xy * uInvRes).r;
    if (sd > 0.0 && sd < 0.9999) {
      float zScene = linDepth(sd);
      float zFrag = linDepth(gl_FragCoord.z);
      a *= clamp((zScene - zFrag) / uDepthFade, 0.0, 1.0);
    }
  }
  // Roblox: LightEmission 1 = additive, 0 = alpha blend; in between = a mix. Premultiplied output with ONE blend
  // mode (src + dst * (1 - src.a)): additive = colour kept, alpha 0.
  float le = clamp(lightEmission, 0.0, 1.0);
  gl_FragColor = vec4(c * a, a * (1.0 - le));
}`;

export class SpriteLayer {
  constructor(player, el) {
    this.p = player; this.el = el; this.rng = mulberry(player.seed + hashName(el.name));
    const b = player.bundle;
    const max = Math.min(1500, (el.count || 0) + Math.ceil((el.rate || 0) * ((el.for || 0) + maxLife(el.lifetime))) + 2);
    this.max = max;
    const geo = new THREE.InstancedBufferGeometry();
    const base = new THREE.PlaneGeometry(1, 1);
    geo.index = base.index; geo.attributes.position = base.attributes.position; geo.attributes.uv = base.attributes.uv;
    this.pos = new Float32Array(max * 3); this.vel = new Float32Array(max * 3); this.misc = new Float32Array(max * 4);
    this.col = new Float32Array(max * 4); this.frame = new Float32Array(max * 3);
    geo.setAttribute("iPos", new THREE.InstancedBufferAttribute(this.pos, 3));
    geo.setAttribute("iVel", new THREE.InstancedBufferAttribute(this.vel, 3));
    geo.setAttribute("iMisc", new THREE.InstancedBufferAttribute(this.misc, 4));
    geo.setAttribute("iColor", new THREE.InstancedBufferAttribute(this.col, 4));
    geo.setAttribute("iFrame", new THREE.InstancedBufferAttribute(this.frame, 3));
    const orient = { FacingCamera: 0, FacingCameraWorldUp: 1, VelocityParallel: 2, VelocityPerpendicular: 3 }[el.orientation || "FacingCamera"];
    const grid = el.flipbook && !b.blockout ? gridOf(b, el.texture) : [1, 1];
    const le = el.lightEmission || 0;
    const glift = typeof el.groundLift === "number" && el.groundLift > 0 ? el.groundLift : 0;
    this.groundLift = glift;
    const dfVal = typeof el.depthFade === "number" && el.depthFade > 0 ? el.depthFade * player.scale : 0;
    if (dfVal > 0) player.needsDepthPass = true;
    const ls = el.litSmoke && typeof el.litSmoke === "object" ? el.litSmoke : (el.litSmoke === true ? {} : null);
    const sdu = player.sharedDepthUniforms || { uDepthTex: { value: null }, uCamNear: { value: 0.3 }, uCamFar: { value: 2000 }, uInvRes: { value: new THREE.Vector2(1 / 1280, 1 / 720) } };
    this.mat = new THREE.ShaderMaterial({
      uniforms: { map: { value: texture(b, el.texture) }, orientation: { value: orient }, grid: { value: new THREE.Vector2(grid[0], grid[1]) }, cells: { value: grid[0] * grid[1] },
        zOff: { value: el.zOffset || 0 }, floorY: { value: player.origin ? player.origin.y : 0 }, groundLift: { value: glift * player.scale },
        lightEmission: { value: le }, brightness: { value: (1 + (CAL.sprite - 1) * Math.min(Math.max(le, 0), 1)) * (el.brightness == null ? 1 : el.brightness) }, dimming: { value: 1 - 0.6 * (el.lightInfluence || 0) },
        uFlowBlend: { value: el.flowBlend === true ? 1.0 : (typeof el.flowBlend === "number" ? Math.max(0, Math.min(1, el.flowBlend)) : 0) },
        uLitSmoke: { value: ls ? 1.0 : 0.0 },
        uKeyCol: { value: colorAt((ls && ls.keyColor) || [255, 248, 238], 0, player.palette) },
        uShadowCol: { value: colorAt((ls && ls.shadowColor) || [54, 62, 82], 0, player.palette) },
        uRimCol: { value: colorAt((ls && ls.rimColor) || [220, 232, 255], 0, player.palette) },
        uRimStr: { value: ls && typeof ls.rimStrength === "number" ? Math.max(0, ls.rimStrength) : 0.65 },
        uDepthFade: { value: dfVal },
        uDepthTex: sdu.uDepthTex, uCamNear: sdu.uCamNear, uCamFar: sdu.uCamFar, uInvRes: sdu.uInvRes },
      vertexShader: SPRITE_VS, fragmentShader: SPRITE_FS, transparent: true, depthWrite: false, depthTest: true,
      blending: THREE.CustomBlending, blendSrc: THREE.OneFactor, blendDst: THREE.OneMinusSrcAlphaFactor, blendEquation: THREE.AddEquation,
    });
    this.mesh = new THREE.Mesh(geo, this.mat); this.mesh.frustumCulled = false; this.mesh.renderOrder = 10 + (el.zOffset || 0);
    player.scene.add(this.mesh);
    this.live = []; this.emitted = false; this.acc = 0; this.grid = grid; this.lastT = 0;
    this.fieldElements = null;
    if (typeof el.field === "string") {
      const f = (b.fields || {})[el.field];
      if (f && Array.isArray(f.elements) && f.elements.length > 0) this.fieldElements = f.elements;
    } else if (el.field && typeof el.field === "object") {
      if (Array.isArray(el.field.elements) && el.field.elements.length > 0) this.fieldElements = el.field.elements;
      else if (typeof el.field.name === "string") {
        const f = (b.fields || {})[el.field.name];
        if (f && Array.isArray(f.elements) && f.elements.length > 0) this.fieldElements = f.elements;
      }
    }
    this.twin = el.twin ? Object.assign({}, el, el.twin, { name: el.name + "_twin", twin: null, count: el.twin.count != null ? el.twin.count : el.count, rate: el.twin.rate != null ? el.twin.rate : el.rate }) : null;
    if (this.twin) this.twinLayer = new SpriteLayer(player, Object.assign(this.twin, { zOffset: (el.zOffset || 0) + (el.twin.zOffset || 0) }));
  }
  spawn(n, t) {
    const el = this.el, p = this.p;
    const frame = p.layerFrameFor ? p.layerFrameFor(el) : p.frameAt(el.point, el.aim, el.rotate);
    for (let i = 0; i < n && this.live.length < this.max; i++) {
      const r = this.rng;
      let local = new THREE.Vector3(0, 0, 0);
      let dir;
      const dirMap = { Top: [0, 1, 0], Bottom: [0, -1, 0], Left: [-1, 0, 0], Right: [1, 0, 0], Front: [0, 0, -1], Back: [0, 0, 1] };
      const nrm = v3(dirMap[el.direction || "Top"]);
      if (el.shape) {
        const sz = v3(el.shape.size || [10, 10, 10]).multiplyScalar(p.scale);
        const type = el.shape.type || "Sphere";
        const surface = el.shape.style === "Surface";
        if (type === "Box") {
          local.set((r() - 0.5) * sz.x, (r() - 0.5) * sz.y, (r() - 0.5) * sz.z);
          if (surface) { const ax = Math.floor(r() * 3); const s = r() < 0.5 ? -0.5 : 0.5; if (ax === 0) local.x = s * sz.x; else if (ax === 1) local.y = s * sz.y; else local.z = s * sz.z; }
          dir = nrm.clone();
        } else if (type === "Cylinder" || type === "Disc") {
          const a = r() * Math.PI * 2, rad = surface ? 0.5 : Math.sqrt(r()) * 0.5;
          local.set(Math.cos(a) * rad * sz.x, type === "Disc" ? 0 : (r() - 0.5) * sz.y, Math.sin(a) * rad * sz.z);
          dir = new THREE.Vector3(Math.cos(a), 0, Math.sin(a));
        } else { // Sphere
          const u = r() * 2 - 1, a = r() * Math.PI * 2, rr = surface ? 0.5 : Math.cbrt(r()) * 0.5, q = Math.sqrt(1 - u * u);
          local.set(q * Math.cos(a) * rr * sz.x, u * rr * sz.y, q * Math.sin(a) * rr * sz.z);
          dir = new THREE.Vector3(q * Math.cos(a), u, q * Math.sin(a));
        }
        if ((el.shape.inOut || "Outward") === "Inward") dir.negate();
      } else {
        dir = nrm.clone();
      }
      // spread: a cone around dir
      const spread = el.spread == null ? 0 : (typeof el.spread === "number" ? el.spread : el.spread[0]);
      if (spread > 0) {
        const ang = r() * spread * DEG, yaw = r() * Math.PI * 2;
        const a = Math.abs(dir.y) < 0.9 ? new THREE.Vector3(0, 1, 0) : new THREE.Vector3(1, 0, 0);
        const side = new THREE.Vector3().crossVectors(dir, a).normalize(), up2 = new THREE.Vector3().crossVectors(side, dir);
        dir = dir.clone().multiplyScalar(Math.cos(ang)).addScaledVector(side, Math.sin(ang) * Math.cos(yaw)).addScaledVector(up2, Math.sin(ang) * Math.sin(yaw)).normalize();
      }
      const localOff = local.clone();
      let worldPos = local.applyMatrix4(frame);
      if (el.emitAlong && typeof el.emitAlong === "object" && typeof el.emitAlong.layer === "string") {
        const spPts = p.layerSpines && p.layerSpines[el.emitAlong.layer];
        const mode = el.emitAlong.mode || "spine";
        const ptToVec = (pt) => (Array.isArray(pt) ? new THREE.Vector3(pt[0] || 0, pt[1] || 0, pt[2] || 0) : new THREE.Vector3(pt.x || 0, pt.y || 0, pt.z || 0));
        if (Array.isArray(spPts) && spPts.length > 0) {
          let basePos;
          if (mode === "head" || spPts.length === 1) basePos = ptToVec(spPts[0]);
          else if (mode === "tail") basePos = ptToVec(spPts[spPts.length - 1]);
          else {
            const f = r() * (spPts.length - 1);
            const i0 = Math.min(spPts.length - 1, Math.floor(f));
            const i1 = Math.min(spPts.length - 1, i0 + 1);
            basePos = ptToVec(spPts[i0]).lerp(ptToVec(spPts[i1]), f - i0);
          }
          const jit = typeof el.emitAlong.jitter === "number" ? el.emitAlong.jitter * p.scale : 0;
          if (jit > 0) basePos.add(new THREE.Vector3((r() * 2 - 1) * jit, (r() * 2 - 1) * jit, (r() * 2 - 1) * jit));
          worldPos = basePos.add(localOff);
        } else if (p.layerFrames && p.layerFrames[el.emitAlong.layer]) {
          worldPos = localOff.applyMatrix4(p.layerFrames[el.emitAlong.layer]);
        }
      }
      if (this.groundLift > 0) worldPos.y += this.groundLift * p.scale;
      const worldDir = dir.transformDirection(frame);
      const speed = rangeRand(el.speed || 0, r) * p.scale;
      const life = rangeRand(el.lifetime || 1, r) * (el.lifeScale || 1);
      this.live.push({ born: t, life, pos: worldPos, vel: worldDir.multiplyScalar(speed), rot: rangeRand(el.rotation || 0, r) * DEG, rotSpeed: rangeRand(el.rotSpeed || 0, r) * DEG,
        seed: r(), locked: el.lockedToPart ? frame.clone() : null, local: el.lockedToPart ? local.clone() : null });
    }
  }
  update(t, dt, frozen) {
    if (this.el.views && !this.litPicked) { this.litPicked = true; const k = pickView(this.el.views, this.p); const tx = k ? texture(this.p.bundle, k) : null; if (tx) this.mat.uniforms.map.value = tx; this.litKey = k; } // impostors: the view the camera is on
    if (this.el.lit && !this.litPicked) { this.litPicked = true; const k = pickLit(this.el.lit, this.p); const tx = k ? texture(this.p.bundle, k) : null; if (tx) this.mat.uniforms.map.value = tx; this.litKey = k; } // lit variants: the one the scene's sun matches
    const el = this.el, p = this.p;
    const at = el.at || 0;
    if (!frozen && t >= at) {
      if (!this.emitted && (el.count || 0) > 0) { this.emitted = true; this.spawn(el.count, t); }
      const on = (el.rate || 0) > 0 && t < at + (el.for || 0);
      if (on && dt > 0) { this.acc += el.rate * dt; const n = Math.floor(this.acc); if (n > 0) { this.acc -= n; this.spawn(n, t); } }
    }
    const ts = (el.timeScale || 1);
    const acc = v3(el.acceleration || [0, 0, 0]).multiplyScalar(p.scale);
    const drag = el.drag || 0;
    const dragK = drag > 0 ? Math.exp(-dt * ts * drag * 0.693) : 1; // Roblox Drag = half-life of speed (s)
    const wind = el.wind && drag > 0 ? v3(p.wind).multiplyScalar(p.scale) : null; // the game uses Workspace.GlobalWind; the player booth.wind
    let n = 0;
    for (let i = this.live.length - 1; i >= 0; i--) {
      const q = this.live[i];
      const age = (t - q.born) * ts;
      if (age >= q.life) { this.live.splice(i, 1); continue; }
      if (dt > 0) {
        const stepDt = dt * ts;
        q.vel.addScaledVector(acc, stepDt);
        if (this.fieldElements && spriteRules.fieldAt) {
          const lu = Math.max(0, Math.min(1, (t - at) / Math.max(el.life || el["for"] || 1, 1e-3)));
          const fCfg = typeof el.field === "object" ? el.field : {};
          const base = p.worldPoint(fCfg.point || el.point || [0, 0, 0]);
          const fv = spriteRules.fieldAt(this.fieldElements, (q.pos.x - base.x) / p.scale, (q.pos.y - base.y) / p.scale, (q.pos.z - base.z) / p.scale);
          const gain = p.scale * numAt(fCfg.gain, lu, 1);
          const follow = typeof fCfg.follow === "number" ? fCfg.follow : 6;
          const fk = 1 - Math.exp(-follow * stepDt);
          q.vel.x += (fv[0] * gain - q.vel.x) * fk;
          q.vel.y += (fv[1] * gain - q.vel.y) * fk;
          q.vel.z += (fv[2] * gain - q.vel.z) * fk;
        }
        if (el.curl && spriteRules.curl3) {
          const cObj = typeof el.curl === "object" ? el.curl : { strength: el.curl };
          const lu = Math.max(0, Math.min(1, age / Math.max(q.life, 1e-3)));
          const str = numAt(cObj.strength == null ? 8 : cObj.strength, lu, 8);
          const freq = typeof el.curlFreq === "number" && el.curlFreq > 0 ? el.curlFreq : (1 / Math.max(cObj.scale || 4, 1e-3));
          const spd = cObj.speed == null ? 0.35 : cObj.speed;
          const cVec = spriteRules.curl3(
            q.pos.x * freq / p.scale + q.seed * 0.7,
            q.pos.y * freq / p.scale + t * spd,
            q.pos.z * freq / p.scale
          );
          q.vel.addScaledVector(cVec, str * p.scale * stepDt);
        }
        if (wind) q.vel.sub(wind).multiplyScalar(dragK).add(wind); else q.vel.multiplyScalar(dragK); // wind: drag pulls toward the wind (Roblox WindAffectsDrag)
        q.pos.addScaledVector(q.vel, stepDt);
        q.rot += q.rotSpeed * stepDt;
      }
      if (q.locked) { const f = p.layerFrameFor ? p.layerFrameFor(el) : p.frameAt(el.point, el.aim, el.rotate); q.pos.copy(q.local).applyMatrix4(f); if (this.groundLift > 0) q.pos.y += this.groundLift * p.scale; }
      const u = age / q.life;
      const size = Math.max(0, numAt(el.size == null ? 1 : el.size, u, 1, ((q.seed * 7919.37) % 1) * 2 - 1)) * p.scale; // the envelope from the particle's own seed (no new random draw)
      const tr = numAt(el.transparency == null ? 0 : el.transparency, u, 0);
      const sq = numAt(el.squash == null ? 0 : el.squash, u, 0);
      const c = colorAt(el.color, u, p.palette);
      const fb = el.flipbook;
      let fa = 0, fbn = 0, mixT = 0;
      if (fb) { // frame a, the next frame b, and how far between them: the game crossfades (FlipbookBlendFrames, the kit's default)
        const cells = this.grid[0] * this.grid[1];
        const fps = typeof fb.fps === "number" ? fb.fps : 24;
        const mode = fb.mode || "OneShot";
        let x = age * fps + (fb.startRandom ? q.seed * cells : 0);
        if (mode === "OneShot") { x = Math.min(cells - 1, u * cells); fa = Math.floor(x); fbn = Math.min(cells - 1, fa + 1); }
        else if (mode === "PingPong") { const m = x % (2 * cells), seq = (i) => (i < cells ? i : 2 * cells - 1 - i); fa = seq(Math.floor(m)); fbn = seq((Math.floor(m) + 1) % (2 * cells)); x = m; }
        else { if (mode === "Random") x = q.seed * 1000 + age * fps; fa = Math.floor(x) % cells; fbn = (fa + 1) % cells; }
        mixT = fb.blend === false ? 0 : x - Math.floor(x);
      }
      this.pos.set([q.pos.x, q.pos.y, q.pos.z], n * 3);
      this.vel.set([q.vel.x, q.vel.y, q.vel.z], n * 3);
      this.misc.set([size, q.rot, sq, 1 - tr], n * 4);
      this.col.set([c.r, c.g, c.b, 1], n * 4);
      this.frame.set([fa, fbn, mixT], n * 3);
      n++;
    }
    this.mesh.count = n;
    const g = this.mesh.geometry;
    g.instanceCount = n; // an InstancedBufferGeometry draws instanceCount (default: ALL): without this a dead layer kept drawing its last particles as ghosts
    this.mesh.visible = n > 0;
    for (const k of ["iPos", "iVel", "iMisc", "iColor", "iFrame"]) g.attributes[k].needsUpdate = true;
    this.alive = n;
    if (this.twinLayer) this.twinLayer.update(t, dt, frozen);
    return n + (this.twinLayer ? this.twinLayer.alive : 0);
  }
  dispose() { this.p.scene.remove(this.mesh); this.mesh.geometry.dispose(); this.mat.dispose(); if (this.twinLayer) this.twinLayer.dispose(); }
}
