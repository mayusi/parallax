// layers/world.js — beam, decal, light, debris, trail, swarm, lens, crater, and world environment layers.
import * as THREE from "/lib/vendor/three.module.js";
import { numAt, colorAt, vecAt, vec2At, isSeq, rangeRand, ease, mulberry, evalCatmullRom3 } from "../curves.js";
import { TAU, DEG, v3, hashName, BASE_SHAPES, toonRamp, spinAngle } from "../pov.js";
import { CAL, texture } from "./sprite.js";

const worldRules = { SHAPES: BASE_SHAPES };
export function configureWorldRules(rules) { Object.assign(worldRules, rules); }

export function traceStageObstacles(player, p0, p1) {
  const obs = player && Array.isArray(player.stageObstacles) ? player.stageObstacles : null;
  if (!obs || !obs.length) return null;
  let bestT = 2, bestHit = null;
  for (const w of obs) {
    if (!w || w.kind !== "wall") continue;
    const dz = p1.z - p0.z;
    if (Math.abs(dz) < 1e-6) continue;
    const t = (w.z - p0.z) / dz;
    if (t <= 0 || t > 1 || t >= bestT) continue;
    const hx = p0.x + (p1.x - p0.x) * t;
    const hy = p0.y + (p1.y - p0.y) * t;
    if (hx >= w.minX && hx <= w.maxX && hy >= w.minY && hy <= w.maxY) {
      bestT = t;
      bestHit = { point: new THREE.Vector3(hx, hy, w.z), normal: w.normal.clone(), t };
    }
  }
  return bestHit;
}

// Shared v5.0 AAA shader helper for BeamLayer & TrailLayer (uvDistort, colorRamp, alphaCutout, depthFade)
function buildRibbonV5Config(player, el) {
  const uvd = el.uvDistort && typeof el.uvDistort === "object" ? el.uvDistort : null;
  const distortTex = uvd ? texture(player.bundle, uvd.map || "noise_soft") : null;
  const hasDistort = !!(uvd && distortTex);
  const rampStops = Array.isArray(el.colorRamp) && el.colorRamp.length >= 2 ? el.colorRamp : null;
  const hasRamp = !!rampStops;
  const ac = el.alphaCutout && typeof el.alphaCutout === "object" ? el.alphaCutout : null;
  const hasCutout = !!ac;
  const cutTex = ac && ac.map ? texture(player.bundle, ac.map) : null;
  const depthFade = typeof el.depthFade === "number" && el.depthFade > 0 ? el.depthFade : 0;
  if (depthFade > 0 && player) player.needsDepthPass = true;

  const rampCols = [new THREE.Color(0, 0, 0), new THREE.Color(0.33, 0.33, 0.33), new THREE.Color(0.66, 0.66, 0.66), new THREE.Color(1, 1, 1)];
  const rampPos = new THREE.Vector4(0, 0.33, 0.66, 1);
  if (hasRamp) {
    const sorted = rampStops.slice(0, 4).sort((a, b) => (a[0] || 0) - (b[0] || 0));
    for (let i = 0; i < 4; i++) {
      const s = sorted[Math.min(i, sorted.length - 1)];
      rampCols[i].copy(colorAt(s[1], 0, player.palette));
      rampPos.setComponent(i, typeof s[0] === "number" ? s[0] : i / 3);
    }
  }
  const dSpd = uvd ? (Array.isArray(uvd.speed) ? uvd.speed : [uvd.speed == null ? 0.3 : uvd.speed, uvd.speed == null ? -0.7 : uvd.speed]) : [0, 0];
  const uniforms = {
    uTime: { value: 0 },
    uDistortTex: { value: distortTex },
    uDistortScale: { value: uvd && typeof uvd.scale === "number" ? uvd.scale : 0.08 },
    uDistortSpeed: { value: new THREE.Vector2(dSpd[0] || 0, dSpd[1] || 0) },
    uDistortTile: { value: uvd && typeof uvd.tile === "number" ? uvd.tile : 1.0 },
    uRampC0: { value: rampCols[0] }, uRampC1: { value: rampCols[1] }, uRampC2: { value: rampCols[2] }, uRampC3: { value: rampCols[3] },
    uRampP: { value: rampPos },
    uCutTex: { value: cutTex },
    uCutProg: { value: ac && typeof ac.progress === "number" ? ac.progress : 0 },
    uCutSoft: { value: ac && typeof ac.softness === "number" ? Math.max(0.005, ac.softness) : 0.06 },
    uCutEdgeW: { value: ac && typeof ac.edgeWidth === "number" ? Math.max(0.0, ac.edgeWidth) : 0.08 },
    uCutCol: { value: colorAt((ac && ac.edgeColor) || [255, 220, 140], 0, player.palette) },
    uDepthFade: { value: depthFade },
  };
  const key = `${hasDistort ? "d" : ""}${hasRamp ? "r" : ""}${hasCutout ? (cutTex ? "ct" : "c") : ""}${depthFade > 0 ? "z" : ""}`;
  return {
    hasDistort, hasRamp, hasCutout, hasCutTex: !!cutTex, depthFade, uniforms, key,
    patchShader(sh, uvVar) {
      if (hasDistort) {
        sh.uniforms.uTime = uniforms.uTime;
        sh.uniforms.uDistortTex = uniforms.uDistortTex;
        sh.uniforms.uDistortScale = uniforms.uDistortScale;
        sh.uniforms.uDistortSpeed = uniforms.uDistortSpeed;
        sh.uniforms.uDistortTile = uniforms.uDistortTile;
        sh.fragmentShader = sh.fragmentShader.replace(
          "#include <map_fragment>",
          `#ifdef USE_MAP\n\tvec2 _dUv = vMapUv * uDistortTile + uTime * uDistortSpeed;\n\tvec2 _dOff = (texture2D(uDistortTex, _dUv).rg - 0.5) * 2.0 * uDistortScale;\n\tvec4 sampledDiffuseColor = texture2D( map, vMapUv + _dOff );\n\tdiffuseColor *= sampledDiffuseColor;\n#endif`
        );
      }
      if (hasRamp) {
        sh.uniforms.uRampC0 = uniforms.uRampC0; sh.uniforms.uRampC1 = uniforms.uRampC1;
        sh.uniforms.uRampC2 = uniforms.uRampC2; sh.uniforms.uRampC3 = uniforms.uRampC3;
        sh.uniforms.uRampP = uniforms.uRampP;
      }
      if (hasCutout) {
        sh.uniforms.uCutProg = uniforms.uCutProg; sh.uniforms.uCutSoft = uniforms.uCutSoft;
        sh.uniforms.uCutEdgeW = uniforms.uCutEdgeW; sh.uniforms.uCutCol = uniforms.uCutCol;
        if (cutTex) sh.uniforms.uCutTex = uniforms.uCutTex;
      }
      if (depthFade > 0 && player && player.sharedDepthUniforms) {
        sh.uniforms.uDepthFade = uniforms.uDepthFade;
        sh.uniforms.uDepthTex = player.sharedDepthUniforms.uDepthTex;
        sh.uniforms.uCamNear = player.sharedDepthUniforms.uCamNear;
        sh.uniforms.uCamFar = player.sharedDepthUniforms.uCamFar;
        sh.uniforms.uInvRes = player.sharedDepthUniforms.uInvRes;
      }
      let fDecl = "";
      let fPre = "";
      if (hasDistort) fDecl += "\nuniform float uTime; uniform sampler2D uDistortTex; uniform float uDistortScale; uniform vec2 uDistortSpeed; uniform float uDistortTile;";
      if (hasRamp) {
        fDecl += "\nuniform vec3 uRampC0; uniform vec3 uRampC1; uniform vec3 uRampC2; uniform vec3 uRampC3; uniform vec4 uRampP;";
        fPre += "\n { float _rl = clamp(dot(gl_FragColor.rgb, vec3(0.299, 0.587, 0.114)), 0.0, 1.0); vec3 _rc = mix(uRampC0, uRampC1, smoothstep(uRampP.x, max(uRampP.y, uRampP.x + 1e-4), _rl)); _rc = mix(_rc, uRampC2, smoothstep(uRampP.y, max(uRampP.z, uRampP.y + 1e-4), _rl)); _rc = mix(_rc, uRampC3, smoothstep(uRampP.z, max(uRampP.w, uRampP.z + 1e-4), _rl)); gl_FragColor.rgb = _rc; }";
      }
      if (hasCutout) {
        fDecl += `\nuniform float uCutProg; uniform float uCutSoft; uniform float uCutEdgeW; uniform vec3 uCutCol;${cutTex ? " uniform sampler2D uCutTex;" : ""}`;
        const maskExpr = cutTex ? `texture2D(uCutTex, ${uvVar}).r` : "dot(gl_FragColor.rgb, vec3(0.299, 0.587, 0.114))";
        fPre += `\n if (uCutProg > 0.0005) { float _cm = ${maskExpr}; float _ck = smoothstep(uCutProg - uCutSoft, uCutProg + uCutSoft, _cm); if (_ck < 0.002) discard; float _ce = (1.0 - smoothstep(uCutProg, uCutProg + max(uCutEdgeW, 0.001), _cm)) * _ck; gl_FragColor.rgb += uCutCol * (_ce * 2.0); a *= _ck; }`;
      }
      if (depthFade > 0) {
        fDecl += "\nuniform float uDepthFade; uniform sampler2D uDepthTex; uniform float uCamNear; uniform float uCamFar; uniform vec2 uInvRes;\nfloat _linZ(float z){ float ndc = z * 2.0 - 1.0; return (2.0 * uCamNear * uCamFar) / max(uCamFar + uCamNear - ndc * (uCamFar - uCamNear), 1e-4); }";
        fPre += "\n { vec2 _sUv = gl_FragCoord.xy * uInvRes; float _sd = texture2D(uDepthTex, _sUv).r; if (_sd > 0.0 && _sd < 0.9999) { float _dz = _linZ(_sd) - _linZ(gl_FragCoord.z); a *= smoothstep(0.0, uDepthFade, max(_dz, 0.0)); } }";
      }
      return { fDecl, fPre };
    },
    updateUniforms(age, u) {
      uniforms.uTime.value = age;
      if (hasCutout) {
        uniforms.uCutProg.value = ac.progress == null ? u : numAt(ac.progress, u, u);
        if (ac.edgeColor) uniforms.uCutCol.value.copy(colorAt(ac.edgeColor, u, player.palette));
      }
    },
  };
}

// ---------------------------------------------------------------- beams: a ribbon strip; texture V runs along the beam
export class BeamLayer {
  constructor(player, el) {
    this.p = player; this.el = el; this.rng = mulberry(player.seed + hashName(el.name));
    const copies = Math.max(1, el.copies || 1), plane = el.plane || "camera";
    this.plane = plane; this.copies = copies;
    this.strips = [];
    this.v5 = buildRibbonV5Config(player, el);
    const tex = texture(player.bundle, el.texture);
    for (let c = 0; c < copies; c++) {
      const jitter = (el.jitter || 0) * player.scale;
      const off = new THREE.Vector3(this.rng() * 2 - 1, this.rng() * 2 - 1, this.rng() * 2 - 1).multiplyScalar(jitter);
      const speed = rangeRand(el.textureSpeed == null ? 1 : el.textureSpeed, this.rng);
      const faces = plane === "camera" ? [0] : [1, -1];
      for (const face of faces) {
        // soft ends fade the vertex rows near each end: a 1-segment strip has ONLY end rows, so it drew nothing at all
        // (Roblox fades along the length with a sequence, whatever the segments: a straight beam gets >= 8 rows here)
        // (only a STRAIGHT beam: a curved one keeps its segments - Roblox's Beam.Segments draws that polyline in game)
        const straight = !el.curve || (!isSeq(el.curve) && el.curve[0] === 0 && el.curve[1] === 0);
        const segs = Math.max(el.segments || 10, (el.softEnds === 0 || !straight) && !el.boltJitter ? 1 : 8);
        const geo = new THREE.BufferGeometry();
        const n = (segs + 1) * 2;
        geo.setAttribute("position", new THREE.BufferAttribute(new Float32Array(n * 3), 3));
        geo.setAttribute("uv", new THREE.BufferAttribute(new Float32Array(n * 2), 2));
        const aColArr = new Float32Array(n * 3);
        aColArr.fill(1.0);
        geo.setAttribute("aColor", new THREE.BufferAttribute(aColArr, 3));
        const idx = [];
        for (let i = 0; i < segs; i++) { const a = i * 2; idx.push(a, a + 1, a + 2, a + 1, a + 3, a + 2); }
        geo.setIndex(idx);
        const mat = new THREE.MeshBasicMaterial({ map: tex, transparent: true, depthWrite: false, side: THREE.DoubleSide,
          blending: THREE.CustomBlending, blendSrc: THREE.OneFactor, blendDst: THREE.OneMinusSrcAlphaFactor, color: 0xffffff });
        mat.customProgramCacheKey = () => `beam_v5_${this.v5.key}`;
        mat.onBeforeCompile = (sh) => { // premultiplied output + per-vertex alpha & color along length + v5 shaders + brightness
          sh.uniforms.uBright = this.uBright = this.uBright || { value: 1 };
          sh.uniforms.uLE = { value: el.lightEmission == null ? 1 : el.lightEmission };
          const { fDecl, fPre } = this.v5.patchShader(sh, "vBeamUv");
          sh.vertexShader = sh.vertexShader
            .replace("#include <common>", "#include <common>\nattribute float aAlpha; attribute vec3 aColor; varying float vAlpha; varying vec3 vVertCol; varying vec2 vBeamUv;")
            .replace("#include <uv_vertex>", "#include <uv_vertex>\nvAlpha = aAlpha; vVertCol = aColor; vBeamUv = uv;");
          sh.fragmentShader = sh.fragmentShader
            .replace("#include <common>", `#include <common>\nuniform float uBright; uniform float uLE; varying float vAlpha; varying vec3 vVertCol; varying vec2 vBeamUv;${fDecl}`)
            .replace("#include <dithering_fragment>", `#include <dithering_fragment>\n gl_FragColor.rgb *= vVertCol; float a = gl_FragColor.a * vAlpha;${fPre} gl_FragColor = vec4(gl_FragColor.rgb * uBright * a, a * (1.0 - clamp(uLE, 0.0, 1.0)));`);
        };
        geo.setAttribute("aAlpha", new THREE.BufferAttribute(new Float32Array(n), 1));
        const mesh = new THREE.Mesh(geo, mat); mesh.frustumCulled = false; mesh.renderOrder = 20 + (el.zOffset || 0) + c * (el.zStep || 0.05);
        mesh.visible = false; player.scene.add(mesh);
        this.strips.push({ mesh, geo, mat, off, face, copy: c, speed, segs, scroll: 0 });
      }
    }
  }
  update(t, dt, frozen) {
    const el = this.el, p = this.p;
    const at = el.at || 0, life = Math.max(el.life || 1, 1e-3);
    const u = (t - at) / life, alive = t >= at && u <= 1;
    for (const s of this.strips) s.mesh.visible = alive;
    if (!alive) return 0;
    this.v5.updateUniforms(t - at, u);
    const p0 = p.worldPoint(el.from).clone();
    if (el.fromMove) p0.add(vecAt(el.fromMove, u).multiplyScalar(p.scale));
    let p1 = p.worldPoint(el.to).clone();
    if (el.toMove) p1.add(vecAt(el.toMove, u).multiplyScalar(p.scale));
    if (el.raycast === true || el.clampToWall === true) {
      const hit = traceStageObstacles(p, p0, p1);
      if (hit) p1 = hit.point;
    }
    const grow = el.grow ? ease((t - at) / el.grow, el.growEase) : 1;
    const w = numAt(el.width == null ? 1 : el.width, u, 1) * p.scale;
    const vis = 1 - numAt(el.fade, u, 0);
    const bright = numAt(el.brightness, u, 1);
    const taper = el.taper || [1, 1];
    const useColorAlong = el.colorAlong != null || el.colorMode === "length";
    const col = (el.colorMode === "length" && el.colorAlong == null) ? new THREE.Color(1, 1, 1) : colorAt(el.color, u, p.palette);
    const alongSpec = el.colorAlong != null ? el.colorAlong : (el.colorMode === "length" ? el.color : null);
    let dir = new THREE.Vector3().subVectors(p1, p0); if (dir.length() < 1e-4) dir.set(0, 0, 1); dir.normalize();
    const camDir = new THREE.Vector3();
    const bj = el.boltJitter;
    const boltAmp = typeof bj === "number" ? bj : (bj && typeof bj === "object" ? (bj.amp == null ? 0.45 : bj.amp) : 0);
    const boltFreq = bj && typeof bj === "object" && typeof bj.freq === "number" ? bj.freq : 20;
    const boltBucket = boltAmp > 0 ? Math.floor((t - at) * boltFreq) : 0;
    const perpA = new THREE.Vector3(Math.abs(dir.y) < 0.9 ? 0 : 1, Math.abs(dir.y) < 0.9 ? 1 : 0, 0).cross(dir).normalize();
    const perpB = new THREE.Vector3().crossVectors(dir, perpA).normalize();
    for (const s of this.strips) {
      const k = this.copies > 1 ? s.copy / (this.copies - 1) : 0;
      const wk = 1 + (el.widthSpread || 0) * (k - 0.5) * 2;
      const q0 = p0.clone().addScaledVector(s.off, 0.25), q1 = p0.clone().lerp(p1, grow).add(s.off);
      // width direction: camera-facing ribbon, or the wall's vY (up) / flat (sideways)
      let wdir;
      if (this.plane === "camera") { camDir.subVectors(p.camera.position, q0.clone().lerp(q1, 0.5)); wdir = new THREE.Vector3().crossVectors(dir, camDir).normalize(); if (wdir.length() < 1e-4) wdir.set(0, 1, 0); }
      else if (this.plane === "flat") { wdir = new THREE.Vector3().crossVectors(dir, new THREE.Vector3(0, 1, 0)); if (wdir.length() < 1e-4) wdir.set(1, 0, 0); wdir.normalize(); }
      else { const w0 = Math.abs(dir.y) < 0.95 ? new THREE.Vector3(0, 1, 0) : new THREE.Vector3(1, 0, 0); wdir = w0.clone().addScaledVector(dir, -dir.dot(w0)).normalize(); }
      const pos = s.geo.attributes.position.array, uv = s.geo.attributes.uv.array, al = s.geo.attributes.aAlpha.array, vc = s.geo.attributes.aColor.array;
      const len = q0.distanceTo(q1);
      if (!frozen) s.scroll += s.speed * dt;
      const reps = (el.textureMode || "Wrap") === "Wrap" ? len / ((el.textureLength || 10) * p.scale) : 1;
      const cv = vec2At(el.curve, u, [0, 0]), cax = el.curveAxis ? new THREE.Vector3(el.curveAxis[0], el.curveAxis[1], el.curveAxis[2]).normalize() : (s.face === 0 ? new THREE.Vector3(1, 0, 0) : dir.clone());
      const b1 = q0.clone().addScaledVector(cax, cv[0] * p.scale), b2 = q1.clone().addScaledVector(cax, -cv[1] * p.scale), curved = cv[0] !== 0 || cv[1] !== 0;
      for (let i = 0; i <= s.segs; i++) {
        const f = i / s.segs;
        const c = curved ? q0.clone().multiplyScalar((1 - f) ** 3).addScaledVector(b1, 3 * (1 - f) ** 2 * f).addScaledVector(b2, 3 * (1 - f) * f * f).addScaledVector(q1, f ** 3) : q0.clone().lerp(q1, f);
        if (boltAmp > 0 && i > 0 && i < s.segs) {
          const env = Math.sin(Math.PI * f);
          const ja = (hash3(i * 13.7 + s.copy * 31.1, boltBucket * 7.3, 1.9) * 2 - 1) * boltAmp * p.scale * env;
          const jb = (hash3(i * 19.3 + s.copy * 17.7, boltBucket * 11.1, 5.3) * 2 - 1) * boltAmp * p.scale * env;
          c.addScaledVector(perpA, ja).addScaledVector(perpB, jb);
        }
        const ww = w * (taper[0] + (taper[1] - taper[0]) * f) * wk;
        const a = c.clone().addScaledVector(wdir, -ww / 2), b = c.clone().addScaledVector(wdir, ww / 2);
        pos.set([a.x, a.y, a.z, b.x, b.y, b.z], i * 6);
        // Roblox: the texture's vertical axis runs along the beam (TextureSpeed scrolls it)
        const v = f * reps - s.scroll;
        uv.set([0, v, 1, v], i * 4);
        const tr = numAt(el.transparency == null ? 0 : el.transparency, f, 0);
        const se = el.softEnds == null ? 0.12 : el.softEnds; // soft ends: no flat cap at either end of a beam
        const endK = se > 0 ? Math.min(1, f / se) * Math.min(1, (1 - f) / se) : 1;
        al[i * 2] = al[i * 2 + 1] = (1 - tr) * vis * endK * endK * (3 - 2 * endK);
        if (useColorAlong && alongSpec != null) {
          const cf = colorAt(alongSpec, f, p.palette);
          vc.set([cf.r, cf.g, cf.b, cf.r, cf.g, cf.b], i * 6);
        } else {
          vc.set([1, 1, 1, 1, 1, 1], i * 6);
        }
      }
      s.geo.attributes.position.needsUpdate = s.geo.attributes.uv.needsUpdate = s.geo.attributes.aAlpha.needsUpdate = s.geo.attributes.aColor.needsUpdate = true;
      s.mat.color.copy(col);
      if (this.uBright) this.uBright.value = bright * CAL.beam;
    }
    return 0;
  }
  dispose() { for (const s of this.strips) { this.p.scene.remove(s.mesh); s.geo.dispose(); s.mat.dispose(); } }
}

// ---------------------------------------------------------------- decals, lights, debris, trail, swarm, lens, crater, world
export class DecalLayer {
  constructor(player, el) {
    this.p = player; this.el = el;
    this.mat = new THREE.MeshBasicMaterial({
      map: texture(player.bundle, el.texture), transparent: true, depthWrite: false, side: THREE.DoubleSide,
      blending: THREE.NormalBlending, premultipliedAlpha: false, alphaTest: 0,
      polygonOffset: true, polygonOffsetFactor: -2, polygonOffsetUnits: -2, color: 0xffffff,
    });
    this.mesh = new THREE.Mesh(new THREE.PlaneGeometry(1, 1), this.mat); this.mesh.rotation.x = -Math.PI / 2; this.mesh.visible = false; this.mesh.renderOrder = 5; player.scene.add(this.mesh);
  }
  update(t) {
    const el = this.el, p = this.p, at = el.at || 0, life = Math.max(el.life || 1, 1e-3), u = (t - at) / life, alive = t >= at && u <= 1;
    this.mesh.visible = alive; if (!alive) return 0;
    const sz = vecAt(el.size == null ? 10 : el.size, u).multiplyScalar(p.scale);
    if (el.scale != null) {
      const sc = vecAt(el.scale, u);
      sz.multiply(sc);
    }
    const rot = isSeq(el.rotate) ? vecAt(el.rotate, u).toArray() : (el.rotate || [0, 0, 0]);
    const spinY = el.spin != null ? spinAngle(el.spin, t - at, life)[1] : 0;
    const pos = p.worldPoint(el.point || [0, 0, 0]);
    const rx = rot[0] || 0, ry = (rot[1] || 0) + spinY, rz = rot[2] || 0;
    if (rx === 0 && rz === 0) {
      this.mesh.position.set(pos.x, Math.max(pos.y, 0) + 0.04, pos.z);
      this.mesh.rotation.set(-Math.PI / 2, 0, -ry * DEG);
      this.mesh.scale.set(sz.x, sz.z, 1);
    } else {
      this.mesh.position.set(pos.x, pos.y, pos.z);
      this.mesh.rotation.set((-90 + rx) * DEG, ry * DEG, rz * DEG);
      this.mesh.scale.set(sz.x, sz.y > 0.01 ? sz.y : sz.z, 1);
    }
    const g = numAt(el.glow, u, 1);
    this.mat.color.copy(colorAt(el.color, u, p.palette)).multiplyScalar(Math.min(g, 6));
    let op = 1 - numAt(el.transparency, u, 0);
    if (typeof el.fadeIn === "number" && el.fadeIn > 0) {
      const fi = Math.min(1, Math.max(0, u / Math.min(1, el.fadeIn)));
      op *= fi * fi * (3 - 2 * fi);
    }
    if (typeof el.fadeOut === "number" && el.fadeOut > 0) {
      const fo = Math.min(1, Math.max(0, (1 - u) / Math.min(1, el.fadeOut)));
      op *= fo * fo * (3 - 2 * fo);
    }
    this.mat.opacity = Math.max(0, Math.min(1, op));
    return 0;
  }
  dispose() { this.p.scene.remove(this.mesh); this.mat.dispose(); }
}

export class LightLayer { // type point | spot (a cone along the layer's +Y, aim / rotate) | surface (a wide cone from a panel)
  constructor(player, el) {
    this.p = player; this.el = el; this.type = el.type || "point";
    if (this.type === "point") this.light = new THREE.PointLight(0xffffff, 0, 16, 1.5);
    else { const half = Math.min(89, (el.angle || (this.type === "surface" ? 90 : 60)) / 2) * DEG; this.light = new THREE.SpotLight(0xffffff, 0, 16, half, this.type === "surface" ? 0.9 : 0.35, 1.5); player.scene.add(this.light.target); }
    this.light.visible = false; player.scene.add(this.light);
  }
  update(t) {
    const el = this.el, p = this.p, at = el.at || 0, life = Math.max(el.life || 1, 1e-3), u = (t - at) / life, alive = t >= at && u <= 1;
    this.light.visible = alive; if (!alive) return 0;
    const hasParent = typeof el.parent === "string";
    const frame = (hasParent || (typeof el.point === "string" && el.point.startsWith("#"))) && p.layerFrameFor
      ? p.layerFrameFor(el)
      : p.frameAt(el.point || [0, 0, 0], el.aim, el.rotate);
    const pos = new THREE.Vector3().setFromMatrixPosition(frame); this.light.position.copy(pos);
    if (this.type !== "point") { const up = new THREE.Vector3(0, 1, 0).transformDirection(frame); this.light.target.position.copy(pos).add(up.multiplyScalar(10)); this.light.target.updateMatrixWorld(); }
    this.light.distance = Math.min(numAt(el.range, u, 16) * p.scale, 60); this.light.intensity = numAt(el.brightness, u, 1) * CAL.light; this.light.color.copy(colorAt(el.color, u, p.palette));
    return 0;
  }
  dispose() { this.p.scene.remove(this.light); if (this.light.target) this.p.scene.remove(this.light.target); }
}

export class DebrisLayerBase {
  constructor(player, el) { this.p = player; this.el = el; this.rng = mulberry(player.seed + hashName(el.name)); this.chunks = null; }
  stepRest(live, dt, g) {
    const met = worldRules.debrisMeet(live.map((c) => c.st), live.map((c) => c.shape), live.map((c) => c.hy), live.map((c) => c.hw), live.map((c) => c.area), dt, g, live[0].floor, live[0].yaw0, this.p.scale);
    const got = met[0];
    const same = !met[2] && live.every((c, i) => got[i][10] === 1 && got[i].every((v, k) => v === c.st[k]));
    live.forEach((c, i) => { c.st = got[i]; });
    if (dt * worldRules.DEBRIS_PART > worldRules.DEBRIS_NUDGE) this.stillAt = same ? live.length : null;
  }
  update(t, dt) {
    const el = this.el, p = this.p, at = el.at || 0, life = Math.max(el.life || 1, 1e-3);
    if (t < at) return 0;
    const SHAPES = worldRules.SHAPES || BASE_SHAPES;
    if (!this.chunks) {
      this.chunks = [];
      const frame = p.frameAt(el.point, el.aim, el.rotate), size = typeof el.size === "number" ? [el.size, el.size] : (el.size || [0.5, 1.5]), speed = typeof el.speed === "number" ? [el.speed, el.speed] : (el.speed || [20, 40]);
      const spread = (el.spread || 60) * DEG, style = el.style || "", yutapon = style === "yutapon", shard = style === "shard", rock = !yutapon && (el.shape === "rock" || style === "rock" || shard), hot = el.material === "Neon";
      // "pieces": a fracture plan's own pieces (VfxStage: the same rule) - each starts where it sat in the slab, is
      // pushed as the plan says and leaves when the break reaches it
      const plan = typeof el.pieces === "string" ? (p.bundle.fractures || {})[el.pieces] : null;
      if (plan && Array.isArray(plan.pieces)) {
        const thick = plan.size[2], made = plan.made && typeof plan.made.speed === "number" ? plan.made.speed : 0, push = typeof el.speed === "number" && made > 0 ? el.speed / made : 1;
        const origin = new THREE.Vector3().setFromMatrixPosition(frame), turn = new THREE.Quaternion().setFromRotationMatrix(frame);
        for (const pc of plan.pieces) {
          const col = colorAt(el.color || [70, 60, 52], this.rng(), p.palette), glass = el.material === "Glass" || el.material === "Ice";
          const mat = hot ? new THREE.MeshBasicMaterial({ color: col, side: THREE.DoubleSide })
            : (el.toon || yutapon) ? new THREE.MeshToonMaterial({ color: col, gradientMap: toonRamp(), side: THREE.DoubleSide, emissive: col.clone().multiplyScalar(0.18) })
            : new THREE.MeshLambertMaterial({ color: col, flatShading: true, side: THREE.DoubleSide, transparent: glass, opacity: glass ? 0.85 : 1, emissive: glass ? col.clone().multiplyScalar(0.3) : 0x000000 });
          // (the game's MeshPart sits and TURNS on the middle of its mesh's box, not on the piece's own centre: the same here)
          const xs = pc.points.map((q) => q[0]), zs = pc.points.map((q) => q[1]), ox = (Math.min(...xs) + Math.max(...xs)) / 2, oz = (Math.min(...zs) + Math.max(...zs)) / 2;
          const mesh = new THREE.Mesh(SHAPES.piece({ points: pc.points, height: thick, centre: pc.centre, slab: [plan.size[0], plan.size[1]] }).translate(-ox, 0, -oz), mat); p.scene.add(mesh);
          if (el.outline != null || yutapon) { const oCol = el.outline != null ? colorAt(el.outline, 0, p.palette) : new THREE.Color(0x0a0810); const o = new THREE.Mesh(mesh.geometry, new THREE.MeshBasicMaterial({ color: oCol, side: THREE.BackSide, depthWrite: false })); o.scale.setScalar(yutapon ? 1.07 : 1.1); o.renderOrder = -1; mesh.add(o); }
          mesh.userData.base = new THREE.Vector3(p.scale, p.scale, p.scale); mesh.userData.debris = true; mesh.quaternion.copy(turn); mesh.scale.copy(mesh.userData.base);
          const [s0, hy0, hw0, s0shape] = worldRules.debrisStart(pc, thick, p.scale, push); // (the piece as it sits in the slab: VfxStage the same)
          const pos = new THREE.Vector3(s0[0], s0[1], s0[2]).applyQuaternion(turn).add(origin);
          mesh.position.copy(pos);
          this.chunks.push({ mesh, pos, vel: new THREE.Vector3(s0[3], s0[4], s0[5]).applyQuaternion(turn), spin: new THREE.Vector3(pc.spin[0], pc.spin[1], pc.spin[2]).multiplyScalar(push), floor: p.origin.y, h: thick * p.scale / 2, wait: pc.delay });
          if (el.rest === true) { const c = this.chunks[this.chunks.length - 1]; // comes to rest (debrisStep)
            c.st = [c.pos.x, c.pos.y, c.pos.z, c.vel.x, c.vel.y, c.vel.z, 0, 0, s0[8], s0[9], 0]; c.hy = hy0; c.turn = turn.clone();
            c.hw = hw0; mat.transparent = true; c.opacity = mat.opacity; // (it tips about its own X: the side that stands up is its Z)
            c.shape = s0shape; // its flat outline in its OWN axes (debrisStart; debrisMeet turns it by the frame's yaw)
            c.yaw0 = worldRules.frameYaw(turn);
            c.area = Math.max(typeof pc.area === "number" ? pc.area : 0, 1e-6);
            for (const o of mesh.children) o.material.transparent = true; }
        }
      } else if (typeof el.pieces === "string") {
        console.warn(`debris layer "${el.name}": no fracture plan "${el.pieces}" in this bundle (kit vfx fracture, then kit vfx play again) - nothing flies`); // (VfxStage: the same)
      } else for (let i = 0; i < (el.count || 6); i++) {
        const s = rangeRand(size, this.rng) * p.scale;
        const col = colorAt(el.color || [70, 60, 52], this.rng(), p.palette); // a colour per chunk, picked along the sequence (as the engine does)
        const glass = el.material === "Glass" || el.material === "Ice";
        const mat = hot ? new THREE.MeshBasicMaterial({ color: col })
          : (el.toon || yutapon) ? new THREE.MeshToonMaterial({ color: col, gradientMap: toonRamp(), emissive: col.clone().multiplyScalar(yutapon ? 0.14 : 0.25) })
          : new THREE.MeshLambertMaterial({ color: col, flatShading: rock || yutapon, transparent: glass, opacity: glass ? 0.85 : 1, emissive: glass ? col.clone().multiplyScalar(0.3) : 0x000000 });
        const sy = yutapon ? (0.72 + 0.55 * this.rng()) : (0.5 + 0.5 * this.rng()), sz = yutapon ? (0.72 + 0.55 * this.rng()) : (0.6 + 0.6 * this.rng());
        const geo = rock
          ? SHAPES.rock({ seed: i + 1 + (el.seed || 0) * 37, cuts: el.cuts, jag: el.jag, spike: shard && el.spike == null ? 0.65 : el.spike, flat: shard && el.flat == null ? 1.4 : el.flat })
          : new THREE.BoxGeometry(s, s * sy, s * sz);
        const mesh = new THREE.Mesh(geo, mat); p.scene.add(mesh);
        mesh.userData.base = rock ? new THREE.Vector3(s / 2, s * sy / 2, s * sz / 2) : new THREE.Vector3(1, 1, 1);
        if (el.outline != null || yutapon) { const oCol = el.outline != null ? colorAt(el.outline, 0, p.palette) : new THREE.Color(0x0a0810); const o = new THREE.Mesh(geo, new THREE.MeshBasicMaterial({ color: oCol, side: THREE.BackSide, depthWrite: false })); o.scale.setScalar(yutapon ? 1.07 : 1.1); o.renderOrder = -1; mesh.add(o); }
        const yaw = this.rng() * TAU, tilt = this.rng() * spread;
        const dir = new THREE.Vector3(Math.sin(tilt) * Math.cos(yaw), Math.cos(tilt), Math.sin(tilt) * Math.sin(yaw)).transformDirection(frame);
        const origin = new THREE.Vector3().setFromMatrixPosition(frame);
        mesh.userData.debris = true; this.chunks.push({ mesh, pos: origin.clone(), vel: dir.multiplyScalar(rangeRand(speed, this.rng) * p.scale), spin: new THREE.Vector3(this.rng() * 12 - 6, this.rng() * 12 - 6, this.rng() * 12 - 6), floor: el.floor === "world" ? 0 : p.origin.y, h: s / 2 }); // floor "world" = the engine's real physics; here the stage's ground (y 0)
      }
    }
    const u = (t - at) / life, g = (el.gravity || 120) * p.scale;
    if (el.rest === true && u <= 1) { // "rest": the pieces that have left the slab take ONE step together (debrisMeet; VfxStage: the same)
      const live = this.chunks.filter((c) => c.st && !(c.wait && t - at < c.wait));
      if (live.length && this.stillAt !== live.length) this.stepRest(live, dt, g);
    }
    for (const c of this.chunks) {
      if (u > 1) { c.mesh.visible = false; continue; }
      if (c.wait && t - at < c.wait) continue; // the break has not reached this piece
      if (c.st) { // "rest": lands, slides, tips flat and lies there; fades over the last 15 % of the life (VfxStage: the same)
        const st = c.st; // (stepped above, all together)
        c.mesh.position.set(st[0], st[1], st[2]); c.mesh.quaternion.copy(c.turn).multiply(new THREE.Quaternion().setFromAxisAngle(new THREE.Vector3(0, 1, 0), st[7])).multiply(new THREE.Quaternion().setFromAxisAngle(new THREE.Vector3(1, 0, 0), st[6]));
        const seen = 1 - Math.min(Math.max((u - 0.85) / 0.15, 0), 1); c.mesh.material.opacity = c.opacity * seen; for (const o of c.mesh.children) o.material.opacity = seen; continue; }
      c.vel.y -= g * dt; c.pos.addScaledVector(c.vel, dt);
      if (c.pos.y < c.floor + c.h) { c.pos.y = c.floor + c.h; c.vel.set(c.vel.x * 0.5, -c.vel.y * 0.25, c.vel.z * 0.5); }
      c.mesh.rotation.x += c.spin.x * dt; c.mesh.rotation.y += c.spin.y * dt; c.mesh.rotation.z += c.spin.z * dt;
      const shrink = 1 - Math.min(Math.max((u - 0.7) / 0.3, 0), 1);
      c.mesh.scale.copy(c.mesh.userData.base).multiplyScalar(Math.max(shrink, 0.01)); c.mesh.position.copy(c.pos);
    }
    return 0;
  }
  dispose() { if (this.chunks) for (const c of this.chunks) { this.p.scene.remove(c.mesh); c.mesh.geometry.dispose(); } }
}

// trail v2: smooth Catmull-Rom subdivided ribbon + per-vertex color-over-length + v5 shaders
export class TrailLayer {
  constructor(player, el) {
    this.p = player; this.el = el; this.hist = []; this.maxSamples = 120;
    this.subdiv = typeof el.subdiv === "number" ? Math.max(1, Math.min(8, Math.round(el.subdiv))) : 4;
    this.maxPts = this.maxSamples * this.subdiv;
    this.v5 = buildRibbonV5Config(player, el);
    const geo = new THREE.BufferGeometry();
    const n = this.maxPts * 2;
    geo.setAttribute("position", new THREE.BufferAttribute(new Float32Array(n * 3), 3));
    geo.setAttribute("uv", new THREE.BufferAttribute(new Float32Array(n * 2), 2));
    geo.setAttribute("aAlpha", new THREE.BufferAttribute(new Float32Array(n), 1));
    const aCol = new Float32Array(n * 3);
    aCol.fill(1.0);
    geo.setAttribute("aColor", new THREE.BufferAttribute(aCol, 3));
    const idx = []; for (let i = 0; i < this.maxPts - 1; i++) { const a = i * 2; idx.push(a, a + 1, a + 2, a + 1, a + 3, a + 2); }
    geo.setIndex(idx); geo.setDrawRange(0, 0);
    this.mat = new THREE.MeshBasicMaterial({ map: texture(player.bundle, el.texture), transparent: true, depthWrite: false, side: THREE.DoubleSide, color: 0xffffff, blending: THREE.CustomBlending, blendSrc: THREE.OneFactor, blendDst: THREE.OneMinusSrcAlphaFactor });
    const hasTrailTex = !!this.mat.map;
    this.mat.customProgramCacheKey = () => `trail_v5_${hasTrailTex ? "tex" : "soft"}_${this.v5.key}`;
    this.mat.onBeforeCompile = (sh) => {
      // "mesh": true = the engine's RIBBON (VfxMesh.ribbon): a SurfaceAppearance part - it blends (no LightEmission add),
      // its colour is the texture's, its fade along the trail only the texture's alpha (the engine ignores vertex alpha)
      sh.uniforms.uBright = { value: el.mesh ? 1 : (el.brightness == null ? 1 : el.brightness) * CAL.beam }; sh.uniforms.uLE = { value: el.mesh ? 0 : (el.lightEmission == null ? 1 : el.lightEmission) };
      const { fDecl, fPre } = this.v5.patchShader(sh, "vTrailUv");
      sh.vertexShader = sh.vertexShader
        .replace("#include <common>", "#include <common>\nattribute float aAlpha; attribute vec3 aColor; varying float vAlpha; varying vec3 vVertCol; varying vec2 vTrailUv;")
        .replace("#include <uv_vertex>", "#include <uv_vertex>\nvAlpha = aAlpha; vVertCol = aColor; vTrailUv = uv;");
      const crossEdge = hasTrailTex ? "" : " a *= smoothstep(0.0, 0.24, vTrailUv.y) * smoothstep(1.0, 0.76, vTrailUv.y);";
      sh.fragmentShader = sh.fragmentShader
        .replace("#include <common>", `#include <common>\nuniform float uBright; uniform float uLE; varying float vAlpha; varying vec3 vVertCol; varying vec2 vTrailUv;${fDecl}`)
        .replace("#include <dithering_fragment>", `#include <dithering_fragment>\n gl_FragColor.rgb *= vVertCol; float a = gl_FragColor.a * vAlpha;${crossEdge}${fPre} gl_FragColor = vec4(gl_FragColor.rgb * uBright * a, a * (1.0 - clamp(uLE, 0.0, 1.0)));`);
    };
    this.mesh = new THREE.Mesh(geo, this.mat); this.mesh.frustumCulled = false; this.mesh.renderOrder = 22; this.mesh.visible = false; player.scene.add(this.mesh);
  }
  ends() {
    const el = this.el, p = this.p;
    if (typeof el.target === "string" && el.target.startsWith("#")) {
      const sf = p.socketFrame ? p.socketFrame(el.target) : null;
      if (!sf) return null;
      const span = el.span || [[0, -1, 0], [0, 1, 0]];
      return [v3(span[0]).multiplyScalar(p.scale).applyMatrix4(sf), v3(span[1]).multiplyScalar(p.scale).applyMatrix4(sf)];
    }
    if (typeof el.target === "string" && el.target.startsWith("@")) {
      const span = el.span || [[0, -1, 0], [0, 1, 0]];
      const useStageBlade = !!(p.stageKatanaBlade && p.actor && p.actor.group && p.actor.group.userData && p.actor.group.userData.hidden);
      const b = useStageBlade ? p.stageKatanaBlade : p.actor.blade;
      return [v3(span[0]).multiplyScalar(p.scale).applyMatrix4(b.matrixWorld), v3(span[1]).multiplyScalar(p.scale).applyMatrix4(b.matrixWorld)];
    }
    return [p.worldPoint(el.from || [0, -1, 0]), p.worldPoint(el.to || [0, 1, 0])];
  }
  update(t, dt, frozen) {
    const el = this.el, p = this.p, at = el.at || 0, life = Math.max(el.life || 1, 1e-3), u = (t - at) / life, alive = t >= at && u <= 1;
    const lifetime = el.lifetime || 0.5;
    if (alive && !frozen && dt > 0) { const ends = this.ends(); if (ends) { this.hist.push({ t, a: ends[0], b: ends[1] }); if (this.hist.length > this.maxSamples) this.hist.shift(); } }
    this.hist = this.hist.filter((h) => t - h.t <= lifetime);
    const nRaw = this.hist.length;
    this.mesh.visible = nRaw >= 2;
    if (nRaw < 2) return 0;
    this.v5.updateUniforms(Math.max(0, t - at), Math.max(0, Math.min(1, u)));
    const sub = nRaw >= 3 ? this.subdiv : 1;
    const totalPts = Math.min(this.maxPts, (nRaw - 1) * sub + 1);
    const ptsA = sub > 1 ? this.hist.map((h) => [h.a.x, h.a.y, h.a.z]) : null;
    const ptsB = sub > 1 ? this.hist.map((h) => [h.b.x, h.b.y, h.b.z]) : null;
    const pos = this.mesh.geometry.attributes.position.array, uv = this.mesh.geometry.attributes.uv.array, al = this.mesh.geometry.attributes.aAlpha.array, vc = this.mesh.geometry.attributes.aColor.array;
    const va = new THREE.Vector3(), vb = new THREE.Vector3(), mid = new THREE.Vector3();
    for (let i = 0; i < totalPts; i++) {
      const f = totalPts > 1 ? i / (totalPts - 1) : 0;
      let sampleT;
      if (sub > 1) {
        const qa = evalCatmullRom3(ptsA, f, false);
        const qb = evalCatmullRom3(ptsB, f, false);
        va.set(qa[0], qa[1], qa[2]);
        vb.set(qb[0], qb[1], qb[2]);
        const fi = f * (nRaw - 1), i0 = Math.min(nRaw - 1, Math.floor(fi)), i1 = Math.min(nRaw - 1, i0 + 1), fr = fi - i0;
        sampleT = this.hist[i0].t + (this.hist[i1].t - this.hist[i0].t) * fr;
      } else {
        const h = this.hist[i];
        va.copy(h.a); vb.copy(h.b); sampleT = h.t;
      }
      const age = Math.max(0, Math.min(1, (t - sampleT) / lifetime));
      const tr = el.mesh ? numAt(el.transparency == null ? 0 : el.transparency, Math.min(Math.max(u, 0), 1), 0) : numAt(el.transparency == null ? 0 : el.transparency, age, 0);
      const ws = numAt(el.widthScale == null ? 1 : el.widthScale, age, 1);
      mid.copy(va).lerp(vb, 0.5);
      const a = mid.clone().lerp(va, ws), b = mid.clone().lerp(vb, ws);
      const endK = Math.min(1, f / 0.14) * Math.min(1, (1 - f) / 0.08);
      const softCap = endK * endK * (3 - 2 * endK);
      pos.set([a.x, a.y, a.z, b.x, b.y, b.z], i * 6);
      uv.set([f, 0, f, 1], i * 4);
      al[i * 2] = al[i * 2 + 1] = (1 - tr) * softCap;
      // True color-over-length: f=0 (oldest tail) -> f=1 (newest head); age = 1 - f matches Roblox Trail.Color (0=head, 1=tail)
      const cAt = el.mesh ? new THREE.Color(1, 1, 1) : colorAt(el.color, age, p.palette);
      vc.set([cAt.r, cAt.g, cAt.b, cAt.r, cAt.g, cAt.b], i * 6);
    }
    const g = this.mesh.geometry;
    g.attributes.position.needsUpdate = g.attributes.uv.needsUpdate = g.attributes.aAlpha.needsUpdate = g.attributes.aColor.needsUpdate = true;
    g.setDrawRange(0, (totalPts - 1) * 6);
    this.mat.color.setRGB(1, 1, 1); // vertex attribute aColor carries true color-over-length gradient
    return 0;
  }
  dispose() { this.p.scene.remove(this.mesh); this.mesh.geometry.dispose(); this.mat.dispose(); }
}

export function hideLayer(l) { // peek: everything but one layer goes invisible for this frame (the next update restores it)
  if (l.mesh) l.mesh.visible = false;
  if (l.meshes) for (const m of l.meshes) m.visible = false; // (a swarm of stones draws by eight meshes)
  if (l.strips) for (const s of l.strips) s.mesh.visible = false;
  if (l.light) l.light.visible = false;
  if (l.chunks) for (const c of l.chunks) c.mesh.visible = false;
  if (l.twinLayer && l.twinLayer.mesh) l.twinLayer.mesh.visible = false;
}

// swarm: scripted particles (VfxStage builders.swarm, the same maths): curl-noise swirl, attraction / vortex, gravity,
// drag, a floor to bounce on, a trail behind each. Spheres (or boxes) in one instanced mesh; trails as fading lines
export function hash3(i, j, k) { const x = Math.sin(i * 127.1 + j * 311.7 + k * 74.7) * 43758.5453; return x - Math.floor(x); }
export function noise3(x, y, z) {
  const i = Math.floor(x), j = Math.floor(y), k = Math.floor(z), fx = x - i, fy = y - j, fz = z - k;
  const ux = fx * fx * (3 - 2 * fx), uy = fy * fy * (3 - 2 * fy), uz = fz * fz * (3 - 2 * fz), L = (a, b, t) => a + (b - a) * t;
  const x00 = L(hash3(i, j, k), hash3(i + 1, j, k), ux), x10 = L(hash3(i, j + 1, k), hash3(i + 1, j + 1, k), ux);
  const x01 = L(hash3(i, j, k + 1), hash3(i + 1, j, k + 1), ux), x11 = L(hash3(i, j + 1, k + 1), hash3(i + 1, j + 1, k + 1), ux);
  return L(L(x00, x10, uy), L(x01, x11, uy), uz) * 2 - 1;
}
export function curl3(x, y, z) {
  const e = 0.1, psi = (px, py, pz) => [noise3(px, py, pz), noise3(px + 31.4, py + 7.1, pz + 2.9), noise3(px + 11.3, py + 53.7, pz + 17.2)];
  const dx1 = psi(x + e, y, z), dx0 = psi(x - e, y, z), dy1 = psi(x, y + e, z), dy0 = psi(x, y - e, z), dz1 = psi(x, y, z + e), dz0 = psi(x, y, z - e), k = 1 / (2 * e);
  return new THREE.Vector3(((dy1[2] - dy0[2]) - (dz1[1] - dz0[1])) * k, ((dz1[0] - dz0[0]) - (dx1[2] - dx0[2])) * k, ((dx1[1] - dx0[1]) - (dy1[0] - dy0[0])) * k);
}

// Tapered 4-sided anisotropic spark needle aligned along +Y (replaces chunky round balls for velocity-stretched sparks)
function taperedSparkGeo() {
  const r = 0.14, ym = 0.16;
  const pts = [
    [0, 0.5, 0], [0, -0.5, 0],
    [r, ym, 0], [0, ym, r], [-r, ym, 0], [0, ym, -r],
  ];
  const tris = [
    0, 2, 3,  0, 3, 4,  0, 4, 5,  0, 5, 2,
    1, 3, 2,  1, 4, 3,  1, 5, 4,  1, 2, 5,
  ];
  const pos = [];
  for (const idx of tris) pos.push(...pts[idx]);
  const g = new THREE.BufferGeometry();
  g.setAttribute("position", new THREE.Float32BufferAttribute(pos, 3));
  g.computeVertexNormals();
  return g;
}

export class SwarmLayerBase {
  constructor(player, el) {
    this.p = player; this.el = el;
    const hasShell = typeof el.shell === "string" && el.shell.length > 0;
    const maxCap = el.shape === "Rock" ? 40 : (hasShell ? 120 : 150);
    const n = this.n = Math.max(1, Math.min(maxCap, el.count || 40));
    const r = mulberry((el.seed || 1) * 7919 + hashName(el.name));
    const lt = el.lifetime == null ? [1, 1] : (typeof el.lifetime === "number" ? [el.lifetime, el.lifetime] : el.lifetime);
    const sp = el.speed == null ? [4, 8] : (typeof el.speed === "number" ? [el.speed, el.speed] : el.speed);
    this.q = [];
    for (let i = 0; i < n; i++) {
      const u = r() * 2 - 1, th = r() * Math.PI * 2, s = Math.sqrt(1 - u * u), dir = new THREE.Vector3(s * Math.cos(th), u, s * Math.sin(th));
      this.q.push({ born: (el.at || 0) + (el.spawn || 0) * i / Math.max(n - 1, 1), life: lt[0] + (lt[1] - lt[0]) * r(), off: dir.clone().multiplyScalar((el.radius || 1) * Math.cbrt(r()) * player.scale),
        vel0: dir.clone().multiplyScalar((sp[0] + (sp[1] - sp[0]) * r()) * player.scale), seed: r() * 100, pos: null, vel: null, hist: [] });
    }
    const SHAPES = worldRules.SHAPES || BASE_SHAPES;
    // "shell": canonical 3D sculpted shell instanced mesh (normalized longest side to 1, smooth normals, full 3D tumble)
    const shellEntry = hasShell && player.bundle && player.bundle.shells ? player.bundle.shells[el.shell] : null;
    const shellGeo = shellEntry && worldRules.parseShellObj ? worldRules.parseShellObj(shellEntry) : null;
    // "shape": "Rock" - MESH PARTICLES: every particle a faceted stone that tumbles (VfxStage: the same; there each
    // particle is its own stone of EIGHT, cycled; here the same eight, each drawn as instances of itself)
    const rocky = !shellGeo && el.shape === "Rock", rk = (rocky && el.rock && typeof el.rock === "object") ? el.rock : {};
    this.orientVelocity = !!(el.orientVelocity && !rocky);
    this.stretchFactor = typeof el.stretch === "number" ? Math.max(0, el.stretch) : 3.5;
    let geo = this.orientVelocity && !shellGeo
      ? taperedSparkGeo()
      : (el.shape === "Block" ? new THREE.BoxGeometry(1, 1, 1) : new THREE.SphereGeometry(0.5, 10, 8));
    const stone = (k) => { const g = SHAPES.rock({ seed: 500 + k + (el.seed || 0) * 37, cuts: rk.cuts, jag: rk.jag, spike: rk.spike, flat: rk.flat }); g.computeBoundingBox(); // (VfxStage: seed 500 + (i - 1) % 8 + ...)
      const bb = g.boundingBox, side = Math.max(bb.max.x - bb.min.x, bb.max.y - bb.min.y, bb.max.z - bb.min.z, 1e-3); // `size` is the stone's LONGEST side
      g.translate(-(bb.max.x + bb.min.x) / 2, -(bb.max.y + bb.min.y) / 2, -(bb.max.z + bb.min.z) / 2); g.scale(1 / side, 1 / side, 1 / side); return g; };
    if (shellGeo) {
      shellGeo.computeBoundingBox();
      const bb = shellGeo.boundingBox, side = Math.max(bb.max.x - bb.min.x, bb.max.y - bb.min.y, bb.max.z - bb.min.z, 1e-3);
      shellGeo.translate(-(bb.max.x + bb.min.x) / 2, -(bb.max.y + bb.min.y) / 2, -(bb.max.z + bb.min.z) / 2);
      shellGeo.scale(1 / side, 1 / side, 1 / side);
      if (el.smooth !== false && worldRules.smoothShellNormals) worldRules.smoothShellNormals(shellGeo);
      geo = shellGeo;
    } else if (rocky) {
      geo = stone(0);
    }
    if (rocky || shellGeo || el.tumble != null) {
      const tum = Array.isArray(el.tumble) ? el.tumble : (typeof el.tumble === "number" ? [el.tumble, el.tumble] : [2, 6]);
      for (const q of this.q) {
        const u = r() * 2 - 1, th = r() * Math.PI * 2, s = Math.sqrt(1 - u * u);
        q.axis = new THREE.Vector3(s * Math.cos(th), u, s * Math.sin(th));
        q.rate = tum[0] + (tum[1] - tum[0]) * r();
        if (shellGeo) q.rot0 = new THREE.Quaternion().setFromAxisAngle(q.axis, r() * TAU);
      }
    }
    const matName = el.material || (rocky ? "Slate" : (shellGeo ? "SmoothPlastic" : "Neon"));
    const neon = matName === "Neon";
    const shellTex = shellGeo && el.texture ? texture(player.bundle, el.texture) : null;
    if (shellGeo) {
      const flatS = el.smooth === false;
      const isGlass = matName === "Glass", isMetal = matName === "Metal";
      this.mat = neon
        ? new THREE.MeshBasicMaterial({ map: shellTex, transparent: true, depthWrite: false, side: THREE.DoubleSide, blending: player.strictParity ? THREE.NormalBlending : THREE.AdditiveBlending })
        : new THREE.MeshStandardMaterial({
          map: shellTex, transparent: true, depthWrite: !isGlass, side: THREE.DoubleSide, flatShading: flatS,
          metalness: isMetal ? Math.min(0.88, el.reflectance > 0 ? el.reflectance : 0.82) : (el.reflectance > 0 ? Math.min(0.85, el.reflectance) : (isGlass ? 0.1 : 0.08)),
          roughness: el.roughness == null ? (isGlass ? 0.08 : (isMetal ? 0.22 : 0.44)) : el.roughness,
          envMap: player.envMap(), envMapIntensity: isMetal ? 1.35 : (isGlass ? 1.15 : 0.85),
        });
    } else {
      this.mat = neon ? new THREE.MeshBasicMaterial({ transparent: true, depthWrite: false, blending: THREE.AdditiveBlending })
        : el.reflectance > 0 // mirror beads (liquid metal): the meshes' metal on the booth sky; the engine sets Part.Reflectance
        ? new THREE.MeshStandardMaterial({ transparent: true, flatShading: rocky, metalness: Math.min(1, el.reflectance), roughness: el.roughness == null ? 0.12 : el.roughness, envMap: player.envMap() })
        : new THREE.MeshLambertMaterial({ transparent: true, flatShading: rocky }); // (a stone's facets show: the debris layer's stones the same)
    }
    this.mesh = new THREE.InstancedMesh(geo, this.mat, n); this.mesh.instanceMatrix.setUsage(THREE.DynamicDrawUsage); this.mesh.frustumCulled = false;
    this.mesh.instanceColor = new THREE.InstancedBufferAttribute(new Float32Array(n * 3), 3); player.scene.add(this.mesh);
    // the meshes a particle is drawn by: one for a swarm of balls or blocks; EIGHT for stones (particle i is stone i % 8, as
    // the game cycles them) - every mesh holds a place for every particle, at no size where the particle is another's
    this.meshes = [this.mesh];
    if (rocky) { for (let k = 1; k < Math.min(8, n); k++) { const im = new THREE.InstancedMesh(stone(k), this.mat, n); im.instanceMatrix.setUsage(THREE.DynamicDrawUsage); im.frustumCulled = false;
        im.instanceColor = new THREE.InstancedBufferAttribute(new Float32Array(n * 3), 3); player.scene.add(im); this.meshes.push(im); }
      const none = new THREE.Matrix4().makeScale(0, 0, 0); for (const im of this.meshes) for (let i = 0; i < n; i++) im.setMatrixAt(i, none); }
    if (el.trail) { this.trailMat = new THREE.LineBasicMaterial({ transparent: true, opacity: 0.6, blending: neon ? THREE.AdditiveBlending : THREE.NormalBlending, vertexColors: false }); this.trails = []; }
    this.last = null; this.alive = 0;
    // F1b: the bounce's own burst - velocity-stretched tapered additive spark needles (VfxStage: ONE ParticleEmitter, Emit(n) at contact)
    const ob = (el.floor && typeof el.floor === "object") ? el.floor.onBounce : null;
    if (ob && typeof ob === "object") {
      const cap = Math.min(600, (ob.max == null ? 24 : ob.max) * (ob.count == null ? 4 : ob.count));
      this.sub = { spec: ob, used: 0, cap, live: [], rng: mulberry((el.seed || 1) * 104729 + 7),
        mesh: new THREE.InstancedMesh(taperedSparkGeo(), new THREE.MeshBasicMaterial({ transparent: true, depthWrite: false, blending: THREE.AdditiveBlending,
          color: new THREE.Color(...(ob.color || [255, 236, 190]).map((c) => c / 255)) }), cap) };
      this.sub.mesh.instanceMatrix.setUsage(THREE.DynamicDrawUsage); this.sub.mesh.frustumCulled = false; player.scene.add(this.sub.mesh);
      const none = new THREE.Matrix4().makeScale(0, 0, 0); for (let i = 0; i < cap; i++) this.sub.mesh.setMatrixAt(i, none);
    }
    // "field": an AUTHORED vector field (kit vfx field; the bundle's fields) - VfxStage: the same rule
    // "cloud": a POINT CLOUD (kit vfx points; the bundle's points) - VfxStage: the same rule
    this.cloud = null;
    if (el.cloud && typeof el.cloud === "object" && typeof el.cloud.name === "string") { const c = (player.bundle.points || {})[el.cloud.name];
      if (c && Array.isArray(c.points) && c.points.length > 0) this.cloud = c.points; else console.warn(`swarm layer "${el.name}": no cloud "${el.cloud.name}" in this bundle (kit vfx points, then kit vfx play again)`); }
    this.field = null;
    if (typeof el.field === "string") {
      const f = (player.bundle.fields || {})[el.field];
      if (f && Array.isArray(f.elements) && f.elements.length > 0) this.field = f.elements;
    } else if (el.field && typeof el.field === "object") {
      if (Array.isArray(el.field.elements) && el.field.elements.length > 0) this.field = el.field.elements;
      else if (typeof el.field.name === "string") {
        const f = (player.bundle.fields || {})[el.field.name];
        if (f && Array.isArray(f.elements) && f.elements.length > 0) this.field = f.elements; else console.warn(`swarm layer "${el.name}": no field "${el.field.name}" in this bundle (kit vfx field, then kit vfx play again)`);
      }
    }
  }
  update(t) {
    const el = this.el, p = this.p, dt = this.last == null ? 0 : Math.max(0, Math.min(t - this.last, 1 / 15)); this.last = t;
    // drag may be a curve over the LAYER's life like attract (VfxStage: the same): held in a shell, then a free fall
    const m = new THREE.Matrix4(), curl = el.curl, att = el.attract, grav = (el.gravity || 0) * p.scale, floor = el.floor;
    const drag = numAt(el.drag || 0, Math.max(0, Math.min(1, (t - (el.at || 0)) / Math.max(el.life || 1, 1e-3))), 0);
    let alive = 0, opacity = 0;
    for (let i = 0; i < this.n; i++) {
      const q = this.q[i], age = t - q.born;
      if (age < 0 || age > q.life) { if (age < 0) q.pos = null; q.hist = []; q.dead = age > q.life; m.makeScale(0, 0, 0); this.meshes[i % this.meshes.length].setMatrixAt(i, m); continue; } q.dead = false; // a dead particle's trail goes with it (it drew on the ground for the rest of the effect)
      if (!q.pos) { q.pos = p.worldPoint(el.point || [0, 0, 0]).add(q.off); q.vel = q.vel0.clone(); }
      const v = q.vel, pos = q.pos;
      if (curl) { const sc = (curl.scale || 4) * p.scale; v.addScaledVector(curl3(pos.x / sc + q.seed * 0.01, pos.y / sc + t * (curl.speed == null ? 0.3 : curl.speed), pos.z / sc), (curl.strength == null ? 10 : curl.strength) * p.scale * dt); }
      // attract strength / swirl may be curves over the LAYER's life (VfxStage: the same): an implosion that lets go
      if (att) { const lu = Math.max(0, Math.min(1, (t - (el.at || 0)) / Math.max(el.life || 1, 1e-3))), str = numAt(att.strength == null ? 20 : att.strength, lu, 20), sw = numAt(att.swirl || 0, lu, 0);
        const to = p.worldPoint(att.point || el.point || [0, 0, 0]).sub(pos); const d = Math.max(to.length(), 0.5); to.normalize(); v.addScaledVector(to, str * p.scale * dt);
        if (sw) v.addScaledVector(new THREE.Vector3().crossVectors(to, new THREE.Vector3(0, 1, 0)), sw * p.scale / Math.sqrt(d) * dt); }
      if (this.field) { const lu = Math.max(0, Math.min(1, (t - (el.at || 0)) / Math.max(el.life || 1, 1e-3))), base = p.worldPoint(el.point || [0, 0, 0]);
        const f = worldRules.fieldAt(this.field, (pos.x - base.x) / p.scale, (pos.y - base.y) / p.scale, (pos.z - base.z) / p.scale), g = p.scale * numAt(el.field.gain, lu, 1), k = 1 - Math.exp(-(typeof el.field.follow === "number" ? el.field.follow : 6) * dt); // (the same at any frame rate)
        v.x += (f[0] * g - v.x) * k; v.y += (f[1] * g - v.y) * k; v.z += (f[2] * g - v.z) * k; }
      v.y -= grav * dt; if (drag > 0) v.multiplyScalar(Math.exp(-drag * 0.693 * dt));
      /* the cloud's pull LAST, on the speed everything else has made (VfxStage: the same place) */
      if (this.cloud) { const lu = Math.max(0, Math.min(1, (t - (el.at || 0)) / Math.max(el.life || 1, 1e-3))), w = numAt(el.cloud.pull, lu, 8); /* a curve over the LAYER's life: 0 lets go */
        if (w > 0) { const pt = this.cloud[i % this.cloud.length], reach = (typeof el.cloud.size === "number" ? el.cloud.size : 4) * p.scale, base = p.worldPoint(el.point || [0, 0, 0]);
          v.set(worldRules.cloudPull(pos.x - (base.x + pt[0] * reach), v.x, w, dt), worldRules.cloudPull(pos.y - (base.y + pt[1] * reach), v.y, w, dt), worldRules.cloudPull(pos.z - (base.z + pt[2] * reach), v.z, w, dt)); } }
      pos.addScaledVector(v, dt);
      if (floor) { const fy = p.worldPoint([0, floor.y || 0, 0]).y; if (pos.y < fy) { const land = Math.max(-v.y, 0); pos.y = fy; v.set(v.x * 0.8, -v.y * (floor.bounce == null ? 0.4 : floor.bounce), v.z * 0.8);
        if (this.sub) { const sb = this.sub, ob = sb.spec, nB = worldRules.bounceBurst(ob, land / p.scale, sb.used);
          if (nB > 0) { sb.used++; const sp2 = ob.speed || [4, 10], spread = (ob.spread == null ? 35 : ob.spread) * DEG, life = ob.life == null ? 0.35 : ob.life;
            for (let k = 0; k < nB && sb.live.length < sb.cap; k++) { const th = sb.rng() * Math.PI * 2, ph = spread * Math.sqrt(sb.rng()), spd = (sp2[0] + (sp2[1] - sp2[0]) * sb.rng()) * p.scale;
              sb.live.push({ pos: pos.clone(), vel: new THREE.Vector3(Math.sin(ph) * Math.cos(th), Math.cos(ph), Math.sin(ph) * Math.sin(th)).multiplyScalar(spd), born: t, life: life * (0.7 + 0.3 * sb.rng()) }); } } } } }
      const u = age / q.life, size = Math.max(numAt(el.size == null ? 0.3 : el.size, u, 0.3) * p.scale, 0.05), c = colorAt(el.color, u, p.palette);
      opacity = Math.max(opacity, 1 - numAt(el.transparency, u, 0));
      if (this.orientVelocity) {
        const vLen = v.length();
        const quat = new THREE.Quaternion();
        if (vLen > 1e-4) quat.setFromUnitVectors(new THREE.Vector3(0, 1, 0), v.clone().multiplyScalar(1 / vLen));
        const stretchL = size * Math.min(18, 1 + (vLen / Math.max(p.scale, 1e-3)) * this.stretchFactor * 0.12);
        m.compose(pos, quat, new THREE.Vector3(size, stretchL, size));
      } else if (q.axis) {
        const quat = new THREE.Quaternion().setFromAxisAngle(q.axis, q.rate * age);
        if (q.rot0) quat.multiply(q.rot0);
        m.compose(pos, quat, new THREE.Vector3(size, size, size));
      } else { m.makeScale(size, size, size); m.setPosition(pos); }
      const im = this.meshes[i % this.meshes.length]; im.setMatrixAt(i, m); im.setColorAt(i, c);
      if (this.trails) { q.hist.push(pos.clone()); const keep = Math.max(2, Math.round((el.trail.lifetime || 0.25) * 60)); if (q.hist.length > keep) q.hist.shift(); }
      alive++;
    }
    if (this.sub) { const sb = this.sub, g2 = (sb.spec.gravity == null ? 40 : sb.spec.gravity) * p.scale, sz = (sb.spec.size == null ? 0.15 : sb.spec.size) * p.scale, mm = new THREE.Matrix4();
      const upY = new THREE.Vector3(0, 1, 0), qSub = new THREE.Quaternion(), scSub = new THREE.Vector3();
      const subStretch = typeof sb.spec.stretch === "number" ? sb.spec.stretch : 4.2;
      sb.live = sb.live.filter((s2) => t - s2.born <= s2.life);
      for (const s2 of sb.live) { s2.vel.y -= g2 * dt; s2.pos.addScaledVector(s2.vel, dt); }
      for (let i = 0; i < sb.cap; i++) {
        const s2 = sb.live[i];
        if (s2) {
          const k2 = Math.max(0.001, sz * (1 - (t - s2.born) / s2.life));
          const vl = s2.vel.length();
          if (vl > 1e-4) qSub.setFromUnitVectors(upY, s2.vel.clone().multiplyScalar(1 / vl)); else qSub.identity();
          const lenK = k2 * Math.min(16, 1.5 + (vl / Math.max(p.scale, 1e-3)) * subStretch * 0.14);
          scSub.set(k2, lenK, k2);
          mm.compose(s2.pos, qSub, scSub);
        } else mm.makeScale(0, 0, 0);
        sb.mesh.setMatrixAt(i, mm);
      }
      sb.mesh.instanceMatrix.needsUpdate = true; alive += sb.live.length; }
    this.mat.opacity = opacity; for (const im of this.meshes) { im.visible = true; im.instanceMatrix.needsUpdate = true; if (im.instanceColor) im.instanceColor.needsUpdate = true; }
    if (this.trails) {
      for (const l of this.trails) { this.p.scene.remove(l); l.geometry.dispose(); } this.trails = [];
      for (const q of this.q) if (q.pos && !q.dead && q.hist.length > 1) { const g = new THREE.BufferGeometry().setFromPoints(q.hist); const l = new THREE.Line(g, this.trailMat); this.p.scene.add(l); this.trails.push(l); }
    }
    this.alive = alive; return alive;
  }
  dispose() { if (this.sub) { this.p.scene.remove(this.sub.mesh); this.sub.mesh.geometry.dispose(); this.sub.mesh.material.dispose(); } for (const im of this.meshes) { this.p.scene.remove(im); im.geometry.dispose(); } this.mat.dispose(); if (this.trails) for (const l of this.trails) { this.p.scene.remove(l); l.geometry.dispose(); } }
}

// lens: the camera's marks on a huge hit, as full-screen images (VfxStage builders.lens: ImageLabels): vignette,
// aberration (lens_fringe red + cyan at two sizes), dirt (tinted by color), zoom (radial streaks rushing in)
export class LensLayer {
  constructor(player, el) { this.p = player; this.el = el; }
  update(t) {
    const el = this.el, p = this.p, at = el.at || 0, life = Math.max(el.life || 1, 1e-3), u = (t - at) / life;
    if (t < at || u > 1) return 0;
    const k = p.falloff(el.radius), add = (key, alpha, tint, scale, z, rot, offset) => { const tex = texture(p.bundle, key); if (tex) p.lensOverlays.push({ tex, alpha: Math.max(0, Math.min(1, alpha * k)), tint, scale, z, rot: rot || 0, offset: offset || [0, 0] }); };
    const white = new THREE.Color(1, 1, 1);
    if (el.zoom != null) add("lens_zoom", numAt(el.zoom, u, 0), el.zoomColor ? colorAt(el.zoomColor, u, p.palette) : white, 1.25 - 0.25 * u, 1);
    if (el.aberration != null) { const ab = Math.max(0, Math.min(1, numAt(el.aberration, u, 0))); add("lens_fringe", ab, new THREE.Color(1, 50 / 255, 40 / 255), 1 + 0.03 * ab, 2); add("lens_fringe", ab, new THREE.Color(40 / 255, 210 / 255, 1), 1 - 0.015 * ab, 2); }
    if (el.dirt != null) add(el.dirtTexture || "lens_dirt", numAt(el.dirt, u, 0), colorAt(el.color || [255, 240, 220], u, p.palette), 1, 3);
    if (el.vignette != null) add("lens_vignette", numAt(el.vignette, u, 0), white, 1, 4);
    // STREAKS (research 2026-10-23: directional speed lines / motion streaks): parallel lines across the screen at
    // `streakAngle` degrees (0 = level, counter-clockwise), sliding along it at `streakSpeed` screen widths a second;
    // drawn oversized (1.6) so a turned overlay never shows its edge. VfxStage: a rotated ImageLabel, same numbers
    if (el.streaks != null) { const a = (el.streakAngle || 0) * DEG, A = p.canvas.width / p.canvas.height, side = Math.sqrt(A * A + 1) * 1.02;
      // streakSpeed screen widths a second -> the texture's u (the square spans `side` x the half-width; it shows half the sheet)
      const uOff = ((((el.streakSpeed == null ? 1.5 : el.streakSpeed) * (t - at) * A) / side) * 0.5) % 0.5;
      add("lens_streaks", numAt(el.streaks, u, 0), el.streakColor ? colorAt(el.streakColor, u, p.palette) : white, 1, 0.5, a, [0, 0]);
      const o = p.lensOverlays[p.lensOverlays.length - 1]; if (o && o.tex && o.z === 0.5) { o.square = true; o.uvOff = uOff; } }
    // FLARE: the lens answering a light at the layer's `point` (VfxStage: the same marks, as ImageLabels) - nothing
    // when the point is behind the camera
    // (the light is put on the screen in drawLens, with the camera THIS frame is drawn through: here the camera is
    // still last frame's, and a shake or a fast turn would slide the glow off its light)
    if (el.flare && typeof el.flare === "object") p.lensFlares.push({ f: el.flare, at: new THREE.Vector3().setFromMatrixPosition(p.frameAt(el.point, el.aim, el.rotate)), s: Math.max(0, Math.min(1, numAt(el.flare.strength, u, 1) * k)) });
    return 0;
  }
  dispose() {}
}

// crater: the game carves terrain (VfxStage builders.crater) and restores it after `life`; the player shows the hole as a
// dark sunken disc with a lighter torn rim on its floor. On a PART floor (a scene file's plate, G2) the game lays the
// rock ring instead, and so does the player (the same plan, the rock_ring mark, chunks in the floor's colour)
export class CraterLayerBase {
  constructor(player, el, skipInit = false) {
    this.p = player; this.el = el;
    if (skipInit) return;
    if (player.partFloor) { this.buildRing(player, el); return; }
    this.buildHole(player);
  }
  buildHole(player) {
    const c = document.createElement("canvas"); c.width = c.height = 128; const g = c.getContext("2d");
    const rg = g.createRadialGradient(64, 64, 0, 64, 64, 64);
    rg.addColorStop(0, "rgba(18,14,12,0.95)"); rg.addColorStop(0.62, "rgba(34,27,22,0.9)"); rg.addColorStop(0.78, "rgba(120,104,86,0.85)"); rg.addColorStop(0.9, "rgba(70,60,50,0.5)"); rg.addColorStop(1, "rgba(0,0,0,0)");
    g.fillStyle = rg; g.fillRect(0, 0, 128, 128);
    const tex = new THREE.CanvasTexture(c); tex.colorSpace = THREE.SRGBColorSpace;
    this.mesh = new THREE.Mesh(new THREE.CircleGeometry(1, 48), new THREE.MeshLambertMaterial({ map: tex, transparent: true, depthWrite: false }));
    this.mesh.rotation.x = -Math.PI / 2; this.mesh.visible = false; this.mesh.renderOrder = 1; player.scene.add(this.mesh);
  }
  buildRing(player, el) {
    const seed = el.seed || 1, floor = player.partFloor;
    this.ring = new THREE.Group(); this.ring.visible = false; player.scene.add(this.ring);
    this.markMat = new THREE.MeshLambertMaterial({ map: texture(player.bundle, el.texture || "rock_ring"), color: floor.clone(), transparent: true, depthWrite: false });
    this.mark = new THREE.Mesh(new THREE.PlaneGeometry(1, 1), this.markMat); this.mark.rotation.x = -Math.PI / 2; this.mark.renderOrder = 1; this.ring.add(this.mark);
    this.chunks = []; this.planned = null; this.seed = seed;
  }
  layRing(r) { // the game's chunks at their rest frame (VfxStage layRing: frame = fromMatrix(hit, side, up), flat floor: side +Z)
    const p = this.p, seed = this.seed, frame = new THREE.Matrix4().makeBasis(new THREE.Vector3(0, 0, 1), new THREE.Vector3(0, 1, 0), new THREE.Vector3(-1, 0, 0));
    worldRules.rockRingPlan(r, seed, this.el.rocks).forEach((rock, idx) => {
      const out = new THREE.Vector3(Math.cos(rock.angle), 0, Math.sin(rock.angle));
      const rest = frame.clone().multiply(new THREE.Matrix4().makeTranslation(out.x * rock.distance, 0, out.z * rock.distance))
        .multiply(new THREE.Matrix4().makeRotationAxis(new THREE.Vector3(-out.z, 0, out.x).normalize(), -rock.tilt))
        .multiply(new THREE.Matrix4().makeRotationY(rock.yaw));
      const m = new THREE.Mesh(new THREE.BoxGeometry(rock.size[0], rock.size[1], rock.size[2]),
        new THREE.MeshLambertMaterial({ color: p.partFloor.clone().lerp(new THREE.Color(0, 0, 0), 0.06 + 0.12 * worldRules.rockRingHash(idx + 1, 9, seed)) }));
      m.matrixAutoUpdate = false; this.ring.add(m); this.chunks.push({ mesh: m, rest, height: rock.size[1] });
    });
    this.planned = r;
  }
  update(t) {
    const el = this.el, p = this.p, at = el.at || 0, life = Math.max(el.life || 1, 1e-3);
    if (this.ring) {
      const alive = t >= at && t <= at + life; this.ring.visible = alive; if (!alive) return 0;
      const pos = p.worldPoint(el.point || [0, 0, 0]), r = (el.radius || 6) * p.scale;
      if (this.planned !== r) { for (const c of this.chunks) { this.ring.remove(c.mesh); c.mesh.geometry.dispose(); c.mesh.material.dispose(); } this.chunks = []; this.layRing(r); }
      this.ring.position.set(pos.x, 0.02, pos.z);
      const w = r / 0.32; this.mark.scale.set(w, w, 1); this.mark.position.y = 0.03;
      const lt = t - at, up = worldRules.rockRingRise(lt, life);
      for (const c of this.chunks) c.mesh.matrix.copy(c.rest).multiply(new THREE.Matrix4().makeTranslation(0, c.height * (up * 0.85 - 0.5), 0));
      this.markMat.opacity = 1 - worldRules.rockRingFade(lt, life);
      return 0;
    }
    const alive = t >= at && t <= at + life; this.mesh.visible = alive; if (!alive) return 0;
    const pos = p.worldPoint(el.point || [0, 0, 0]); const r = (el.radius || 6) * p.scale * 1.15;
    this.mesh.position.set(pos.x, 0.05, pos.z); this.mesh.scale.set(r, r, 1);
    return 0;
  }
  dispose() {
    if (this.ring) {
      for (const c of this.chunks) { c.mesh.geometry.dispose(); c.mesh.material.dispose(); }
      this.mark.geometry.dispose(); this.markMat.dispose(); this.p.scene.remove(this.ring); return;
    }
    this.p.scene.remove(this.mesh); this.mesh.geometry.dispose(); this.mesh.material.dispose();
  }
}

// world: the whole scene reacts (exposure, fog / atmosphere, sky, sun, ambient, sun rays, depth of field). The game
// drives Lighting / Atmosphere / SunRaysEffect / DepthOfFieldEffect (VfxStage builders.world); here the same curves move
// the arena's fog, sky dome, hemisphere + sun lights and the post pass. Several world layers add up.
export class WorldLayer {
  constructor(player, el) { this.p = player; this.el = el; }
  update(t) {
    const el = this.el, p = this.p, at = el.at || 0, life = Math.max(el.life || 1, 1e-3), u = (t - at) / life;
    if (t < at || u > 1) return 0;
    const k = p.falloff(el.radius), w = p.world;
    w.exposure += numAt(el.exposure, u, 0) * k;
    w.fog *= 1 + (numAt(el.fog, u, 1) - 1) * k;
    if (el.fogColor != null) { w.fogColor = colorAt(el.fogColor, u, p.palette); w.fogMix = Math.max(w.fogMix, numAt(el.fogAmount, u, 1) * k); }
    if (el.sky != null) { w.sky = colorAt(el.sky, u, p.palette); w.skyMix = Math.max(w.skyMix, numAt(el.skyAmount, u, 1) * k); }
    w.sun *= 1 + (numAt(el.sun, u, 1) - 1) * k;
    w.ambient *= 1 + (numAt(el.ambient, u, 1) - 1) * k;
    w.rays += numAt(el.sunRays, u, 0) * k;
    w.dof += numAt(el.dof, u, 0) * k;
    // the game's DepthOfFieldEffect: FocusDistance = focus x scale, else the camera's distance to the effect (VfxStage)
    if (el.dof != null) w.dofFocus = el.focus != null ? el.focus * p.scale : p.camera.position.length();
    return 0;
  }
  dispose() {}
}

// Minimalist Roblox-scale (5.2-stud) fighter & target silhouettes for `booth.stage`:
// "clean" (none), "combat" (1 caster at origin), "duel" (caster + target at booth.targetPos), "colossal_scale" (tiny grounded rig under colossal camera).
export const STAGE_MODES = Object.freeze(["clean", "combat", "duel", "colossal_scale", "wall_test"]);
export function buildStageSilhouettes(player, stageMode) {
  player.stageObstacles = [];
  player.stageKatanaBlade = null;
  if (!stageMode || stageMode === "clean") return null;
  const s = player.scene;
  const makeRig = (pos, yaw, accentHex, addRim, withKatana = false) => {
    const g = new THREE.Group();
    const bodyMat = new THREE.MeshStandardMaterial({ color: accentHex, roughness: 0.74, metalness: 0.12, emissive: 0x0c0f18, emissiveIntensity: 0.42, transparent: true, opacity: 1.0 });
    const headMat = new THREE.MeshStandardMaterial({ color: 0x2a3040, roughness: 0.70, metalness: 0.1, emissive: 0x111522, emissiveIntensity: 0.42, transparent: true, opacity: 1.0 });
    const rimMat = addRim ? new THREE.MeshBasicMaterial({ color: 0x090b12, side: THREE.BackSide, transparent: true, opacity: 1.0 }) : null;
    const part = (parent, geo, mat, x, y, z, rx = 0, rz = 0) => {
      const m = new THREE.Mesh(geo, mat);
      m.position.set(x, y, z);
      m.rotation.set(rx, 0, rz);
      if (rimMat) {
        const rim = new THREE.Mesh(geo, rimMat);
        rim.scale.setScalar(1.06);
        m.add(rim);
      }
      parent.add(m);
      return m;
    };
    // Exact ~5.2 Roblox stud R15 proportion (legs 0..2.1, torso 2.1..3.95, head 4.05..5.2) with articulated waist & shoulder pivots
    const legL = part(g, new THREE.BoxGeometry(0.72, 2.05, 0.78), bodyMat, -0.44, 1.025, 0.08, 0.06, 0.04);
    const legR = part(g, new THREE.BoxGeometry(0.72, 2.05, 0.78), bodyMat, 0.44, 1.025, -0.08, -0.06, -0.04);
    const upperBody = new THREE.Group();
    upperBody.position.set(0, 2.05, 0);
    g.add(upperBody);
    const torso = part(upperBody, new THREE.BoxGeometry(1.72, 1.85, 0.92), bodyMat, 0, 0.95, 0);
    const head = part(upperBody, new THREE.SphereGeometry(0.56, 14, 10), headMat, 0, 2.57, 0);
    const armL = new THREE.Group();
    armL.position.set(-1.2, 1.72, 0);
    armL.rotation.set(0.18, 0, 0.12);
    upperBody.add(armL);
    part(armL, new THREE.BoxGeometry(0.56, 1.75, 0.62), bodyMat, 0, -0.82, -0.08);
    const armR = new THREE.Group();
    armR.position.set(1.2, 1.72, 0);
    armR.rotation.set(0.18, 0, -0.12);
    upperBody.add(armR);
    part(armR, new THREE.BoxGeometry(0.56, 1.75, 0.62), bodyMat, 0, -0.82, -0.08);

    // Optional sleek dark-steel katana prop attached cleanly to right hand pivot (visible ONLY on blade_draw / blade_combo)
    let katana = null;
    let katanaBlade = null;
    if (withKatana) {
      katana = new THREE.Group();
      katana.position.set(0, -1.62, -0.18);
      const hiltMat = new THREE.MeshStandardMaterial({ color: 0x161820, roughness: 0.85, metalness: 0.15 });
      const guardMat = new THREE.MeshStandardMaterial({ color: 0x363d4d, roughness: 0.42, metalness: 0.72 });
      const bladeMat = new THREE.MeshStandardMaterial({ color: 0xc2cde0, roughness: 0.24, metalness: 0.82, emissive: 0x182030, emissiveIntensity: 0.28 });
      const hilt = new THREE.Mesh(new THREE.BoxGeometry(0.11, 0.13, 0.82), hiltMat);
      hilt.position.set(0, 0, 0.22);
      katana.add(hilt);
      const tsuba = new THREE.Mesh(new THREE.CylinderGeometry(0.22, 0.22, 0.06, 12), guardMat);
      tsuba.rotation.x = Math.PI / 2;
      tsuba.position.set(0, 0, -0.20);
      katana.add(tsuba);
      const bladeLower = new THREE.Mesh(new THREE.BoxGeometry(0.04, 0.13, 2.0), bladeMat);
      bladeLower.position.set(0, 0.01, -1.22);
      katana.add(bladeLower);
      const bladeTip = new THREE.Mesh(new THREE.BoxGeometry(0.032, 0.095, 1.45), bladeMat);
      bladeTip.position.set(0, 0.055, -2.92);
      bladeTip.rotation.x = 0.05;
      katana.add(bladeTip);
      katanaBlade = bladeLower;
      armR.add(katana);
    }

    const shMat = new THREE.MeshBasicMaterial({ color: 0x000000, transparent: true, opacity: 0.36, depthWrite: false });
    const sh = new THREE.Mesh(new THREE.CircleGeometry(1.45, 24), shMat);
    sh.rotation.x = -Math.PI / 2; sh.position.set(0, 0.03, 0); g.add(sh);
    g.userData.rig = {
      bodyMat, headMat, rimMat, shMat, sh, upperBody, legL, legR, torso, armL, armR, head, katana, katanaBlade,
      baseBodyCol: bodyMat.color.clone(), baseHeadCol: headMat.color.clone(),
      baseBodyEm: bodyMat.emissive.clone(), baseHeadEm: headMat.emissive.clone(),
    };
    g.position.set(pos[0], pos[1], pos[2]);
    g.rotation.y = yaw;
    s.add(g);
    g.updateMatrixWorld(true);
    return g;
  };

  const booth = (player.preset || {}).booth || {};
  const tgt = Array.isArray(booth.targetPos) && booth.targetPos.length === 3 ? booth.targetPos : [0, 0, -14];
  const actorAnim = typeof booth.actorAnim === "string" && booth.actorAnim !== "none" ? booth.actorAnim : null;
  const targetAnim = typeof booth.targetAnim === "string" && booth.targetAnim !== "none" ? booth.targetAnim : null;
  const defaultTimesMap = {
    stealth_cloak: [0.35, 1.05, 1.85, 2.25],
    blade_draw: [0.25, 0.45, 1.05, 1.55],
    blade_combo: [0.20, 0.70, 1.25, 1.80],
    ground_slam: [0.15, 0.55, 1.35, 1.95],
    cast_thrust: [0.20, 0.55, 1.35, 1.85],
  };
  const defaultTimes = defaultTimesMap[actorAnim] || [0.72, 0.94, 1.72, 2.02];
  const animTimes = Array.isArray(booth.animTimes) && booth.animTimes.length === 4 && booth.animTimes.every((x) => typeof x === "number" && Number.isFinite(x))
    ? booth.animTimes.slice() : defaultTimes;
  const defaultTargetTimesMap = {
    guard_brace: [0.15, 0.55, 1.35, 1.90],
    hit_stagger: [0.35, 0.70, 1.45, 1.95],
    knockback_slide: [0.30, 0.65, 1.35, 1.90],
    shatter_recoil: [0.30, 0.70, 1.40, 1.95],
    marionette_lift: [0.25, 0.70, 1.65, 2.15],
    void_pull: [0.20, 0.85, 1.55, 2.05],
  };
  const defaultTargetTimes = defaultTargetTimesMap[targetAnim] || [0.30, 0.65, 1.35, 1.90];
  const targetAnimTimes = Array.isArray(booth.targetAnimTimes) && booth.targetAnimTimes.length === 4 && booth.targetAnimTimes.every((x) => typeof x === "number" && Number.isFinite(x))
    ? booth.targetAnimTimes.slice() : defaultTargetTimes;
  const casterYaw = stageMode === "duel" ? Math.atan2(-tgt[0], -tgt[2]) : 0;
  const showKatana = actorAnim === "blade_draw" || actorAnim === "blade_combo";
  const caster = makeRig([0, 0, 0], casterYaw, 0x1e222e, stageMode === "colossal_scale", showKatana);
  if (showKatana && caster.userData.rig && caster.userData.rig.katanaBlade) {
    player.stageKatanaBlade = caster.userData.rig.katanaBlade;
  }
  let target = null;
  let wall = null;
  if ((stageMode === "duel" || actorAnim === "spin_lock" || targetAnim != null) && actorAnim !== "sandwich_vanish") {
    target = makeRig(tgt, Math.atan2(tgt[0], tgt[2]), 0x2b1f26, false);
    if (!player.victim) player.victim = target;
    player.sceneAnchors = player.sceneAnchors || {};
    if (!player.sceneAnchors.target) player.sceneAnchors.target = new THREE.Vector3(tgt[0], tgt[1] + 3.0, tgt[2]);
  } else if (stageMode === "wall_test") {
    // Matte dark-concrete architectural test wall: 24w x 14h x 2d centered at [0, 7, -19] -> front face flush at z = -18.0 facing +Z.
    const wg = new THREE.Group();
    const slabMat = new THREE.MeshStandardMaterial({ color: 0x323640, roughness: 0.88, metalness: 0.08, emissive: 0x0b0d14, emissiveIntensity: 0.35 });
    const trimMat = new THREE.MeshStandardMaterial({ color: 0x464b58, roughness: 0.82, metalness: 0.1, emissive: 0x0f121b, emissiveIntensity: 0.35 });
    const seamMat = new THREE.MeshStandardMaterial({ color: 0x20242d, roughness: 0.92, metalness: 0.05, emissive: 0x07090e, emissiveIntensity: 0.25 });
    const addBox = (w, h, d, mat, x, y, z) => {
      const m = new THREE.Mesh(new THREE.BoxGeometry(w, h, d), mat);
      m.position.set(x, y, z);
      wg.add(m);
      return m;
    };
    addBox(24, 14, 2, slabMat, 0, 7, -19);
    addBox(24.4, 0.5, 2.3, trimMat, 0, 14.1, -19);
    addBox(24.4, 0.6, 2.4, seamMat, 0, 0.3, -19);
    addBox(0.45, 13.6, 2.12, seamMat, -8, 7, -19);
    addBox(0.45, 13.6, 2.12, seamMat, 8, 7, -19);
    addBox(23.8, 0.14, 2.08, seamMat, 0, 7, -19);
    s.add(wg);
    wg.updateMatrixWorld(true);
    wall = wg;
    player.stageObstacles.push({ kind: "wall", minX: -12, maxX: 12, minY: 0, maxY: 14, z: -18.0, normal: new THREE.Vector3(0, 0, 1) });
    player.sceneAnchors = player.sceneAnchors || {};
    if (!player.sceneAnchors.wall) player.sceneAnchors.wall = new THREE.Vector3(0, 3.2, -18.0);
  }
  player.stageSilhouettes = { mode: stageMode, caster, target, wall, actorAnim, animTimes, targetAnim, targetAnimTimes, targetPos: tgt.slice(), casterYaw };
  return player.stageSilhouettes;
}

export function updateStageSilhouettes(player, t) {
  const st = player && player.stageSilhouettes;
  if (!st || (!st.actorAnim && !st.targetAnim)) return;
  const tgt = st.targetPos || [0, 0, -14];
  const setRigOpacity = (g, op) => {
    const r = g && g.userData && g.userData.rig;
    if (!r) return;
    const o = Math.min(1, Math.max(0, op));
    r.bodyMat.opacity = o; r.bodyMat.depthWrite = o > 0.85;
    r.headMat.opacity = o; r.headMat.depthWrite = o > 0.85;
    if (r.rimMat) r.rimMat.opacity = o;
    r.shMat.opacity = 0.36 * o;
  };
  const setLimbTuck = (g, tuck) => {
    const r = g && g.userData && g.userData.rig;
    if (!r) return;
    const k = Math.min(1, Math.max(0, tuck));
    r.armL.position.set(-1.2 + 0.48 * k, 1.72 - 0.12 * k, 0.08 * k);
    r.armR.position.set(1.2 - 0.48 * k, 1.72 - 0.12 * k, 0.08 * k);
    r.armL.rotation.set(0.18 * (1 - k), 0, 0.12 - 0.28 * k);
    r.armR.rotation.set(0.18 * (1 - k), 0, -0.12 + 0.28 * k);
  };
  const ss = (x) => { const k = Math.min(1, Math.max(0, x)); return k * k * (3 - 2 * k); };
  const lerp = (a, b, k) => a + (b - a) * k;
  if (st.actorAnim === "sandwich_vanish") {
    if (st.target) st.target.visible = false;
    const c = st.caster;
    if (!c) return;
    const [t0, t1, t2, t3] = st.animTimes || [0.72, 0.94, 1.72, 2.02];
    const leadIn = Math.max(0.0, t0 - 0.28);
    if (t < t0) {
      const preTuck = t > leadIn ? Math.min(1, (t - leadIn) / Math.max(0.05, t0 - leadIn)) : 0;
      c.visible = true;
      c.position.set(0, 0, 0);
      c.scale.set(1 - 0.14 * preTuck, 1 - 0.06 * preTuck, 1 - 0.14 * preTuck);
      setLimbTuck(c, 0.65 * preTuck);
      setRigOpacity(c, 1);
    } else if (t < t1) {
      const k = Math.min(1, Math.max(0, (t - t0) / Math.max(0.02, t1 - t0)));
      const s = k * k * (3 - 2 * k);
      c.visible = true;
      c.position.set(0, 0, 0);
      // Tuck limbs inward as fighter collapses under the cloth so zero arm corners puncture through
      c.scale.set(0.86 - 0.24 * s, 0.94 - 0.91 * s, 0.86 - 0.24 * s);
      setLimbTuck(c, 0.65 + 0.35 * s);
      setRigOpacity(c, 1 - 0.65 * s);
    } else if (t < t2) {
      c.visible = false;
      c.position.set(tgt[0], tgt[1], tgt[2]);
      c.scale.set(0.62, 0.03, 0.62);
      setLimbTuck(c, 1);
      setRigOpacity(c, 0);
    } else if (t < t3) {
      const k = Math.min(1, Math.max(0, (t - t2) / Math.max(0.02, t3 - t2)));
      const s = k * k * (3 - 2 * k);
      c.visible = true;
      c.position.set(tgt[0], tgt[1], tgt[2]);
      c.scale.set(0.76 + 0.24 * s, 0.03 + 0.97 * s, 0.76 + 0.24 * s);
      setLimbTuck(c, 1 - s);
      setRigOpacity(c, 0.35 + 0.65 * s);
    } else {
      c.visible = true;
      c.position.set(tgt[0], tgt[1], tgt[2]);
      c.scale.set(1, 1, 1);
      setLimbTuck(c, 0);
      setRigOpacity(c, 1);
    }
    c.updateMatrixWorld(true);
  } else if (st.actorAnim === "stealth_cloak") {
    const c = st.caster;
    if (!c) return;
    const [t0, t1, t2, t3] = st.animTimes || [0.35, 1.05, 1.85, 2.25];
    const shadowCol = new THREE.Color(0x07050c);
    const shadowEm = new THREE.Color(0x040208);
    const applyShadowMix = (mix) => {
      const r = c.userData && c.userData.rig;
      if (!r || !r.baseBodyCol) return;
      const m = Math.min(1, Math.max(0, mix));
      r.bodyMat.color.copy(r.baseBodyCol).lerp(shadowCol, m);
      r.headMat.color.copy(r.baseHeadCol).lerp(shadowCol, m);
      r.bodyMat.emissive.copy(r.baseBodyEm).lerp(shadowEm, m);
      r.headMat.emissive.copy(r.baseHeadEm).lerp(shadowEm, m);
    };
    if (t < t0) {
      c.visible = true;
      c.position.set(0, 0, 0);
      c.scale.set(1, 1, 1);
      setRigOpacity(c, 1);
      applyShadowMix(0);
    } else if (t < t1) {
      const k = Math.min(1, Math.max(0, (t - t0) / Math.max(0.02, t1 - t0)));
      const s = k * k * (3 - 2 * k);
      c.visible = true;
      c.position.set(0, -0.15 * s, 0);
      c.scale.set(1 - 0.04 * s, 1 - 0.03 * s, 1 - 0.04 * s);
      setRigOpacity(c, Math.pow(1 - s, 1.15));
      applyShadowMix(Math.min(1, s * 1.25));
    } else if (t < t2) {
      c.visible = false;
      c.position.set(0, -0.15, 0);
      c.scale.set(0.96, 0.97, 0.96);
      setRigOpacity(c, 0);
      applyShadowMix(1);
    } else if (t < t3) {
      const k = Math.min(1, Math.max(0, (t - t2) / Math.max(0.02, t3 - t2)));
      const s = k * k * (3 - 2 * k);
      c.visible = true;
      c.position.set(0, -0.15 * (1 - s), 0);
      c.scale.set(0.96 + 0.04 * s, 0.97 + 0.03 * s, 0.96 + 0.04 * s);
      setRigOpacity(c, Math.pow(s, 1.1));
      applyShadowMix(1 - s);
    } else {
      c.visible = true;
      c.position.set(0, 0, 0);
      c.scale.set(1, 1, 1);
      setRigOpacity(c, 1);
      applyShadowMix(0);
    }
    c.updateMatrixWorld(true);
  } else if (st.actorAnim === "flame_stance") {
    const c = st.caster;
    if (!c) return;
    const hover = 0.175 * (1 - Math.cos(t * 2.6));
    const breath = 0.02 * Math.sin(t * 5.2);
    c.visible = true;
    c.position.set(0, hover, 0);
    c.scale.set(1.03 + breath, 0.985 - breath * 0.5, 1.03 + breath);
    setRigOpacity(c, 1);
    const r = c.userData && c.userData.rig;
    if (r) {
      r.armL.rotation.set(-0.28, 0, 0.28 + breath * 1.5);
      r.armR.rotation.set(-0.28, 0, -0.28 - breath * 1.5);
    }
    c.updateMatrixWorld(true);
  } else if (st.actorAnim === "blade_draw") {
    const c = st.caster, r = c && c.userData && c.userData.rig;
    if (!c || !r) return;
    const [t0, t1, t2, t3] = st.animTimes || [0.25, 0.45, 1.05, 1.55];
    const baseYaw = st.casterYaw || 0;
    c.visible = true; setRigOpacity(c, 1); c.scale.set(1, 1, 1);
    let z = 0, crouch = 0, ubRx = 0, ubRy = 0, aLx = 0.18, aLz = 0.12, aRx = 0.18, aRy = 0, aRz = -0.12;
    if (t < t0) {
      const s = ss(t / Math.max(0.02, t0));
      crouch = 0.42 * s; ubRx = -0.45 * s; ubRy = -0.38 * s;
      aLx = lerp(0.18, 0.65, s); aLz = lerp(0.12, -0.45, s);
      aRx = lerp(0.18, 0.55, s); aRy = -0.95 * s; aRz = lerp(-0.12, 0.55, s);
    } else if (t < t1) {
      const k = Math.min(1, Math.max(0, (t - t0) / Math.max(0.02, t1 - t0)));
      const s = 1 - Math.pow(1 - k, 3); // snappy explosive lunge
      z = lerp(0, -2.2, s); crouch = lerp(0.42, 0.34, s);
      ubRx = lerp(-0.45, -0.32, s); ubRy = lerp(-0.38, 0.88, s);
      aLx = lerp(0.65, -0.45, s); aLz = lerp(-0.45, 0.55, s);
      aRx = lerp(0.55, 1.48, s); aRy = lerp(-0.95, 1.35, s); aRz = lerp(0.55, -1.18, s);
    } else if (t < t2) {
      const settle = ss((t - t1) / Math.max(0.05, t2 - t1)) * 0.08;
      z = -2.2; crouch = 0.34 - settle * 0.4;
      ubRx = -0.32 + settle; ubRy = 0.88;
      aLx = -0.45; aLz = 0.55;
      aRx = 1.48; aRy = 1.35; aRz = -1.18;
    } else if (t < t3) {
      const s = ss((t - t2) / Math.max(0.02, t3 - t2));
      z = lerp(-2.2, -1.8, s); crouch = lerp(0.31, 0, s);
      ubRx = lerp(-0.24, 0, s); ubRy = lerp(0.88, 0, s);
      aLx = lerp(-0.45, 0.18, s); aLz = lerp(0.55, 0.12, s);
      aRx = lerp(1.48, 0.25, s); aRy = lerp(1.35, 0, s); aRz = lerp(-1.18, -0.14, s);
    } else {
      z = -1.8; aRx = 0.25; aRz = -0.14;
    }
    c.position.set(0, -crouch * 0.35, z);
    c.rotation.set(0, baseYaw, 0);
    r.upperBody.position.set(0, 2.05 - crouch * 0.65, 0);
    r.upperBody.rotation.set(ubRx, ubRy, 0);
    r.legL.rotation.set(0.06 + crouch * 0.55, 0, 0.04);
    r.legR.rotation.set(-0.06 - crouch * 0.55, 0, -0.04);
    r.armL.rotation.set(aLx, 0, aLz);
    r.armR.rotation.set(aRx, aRy, aRz);
    c.updateMatrixWorld(true);
  } else if (st.actorAnim === "blade_combo") {
    const c = st.caster, r = c && c.userData && c.userData.rig;
    if (!c || !r) return;
    const [t0, t1, t2, t3] = st.animTimes || [0.20, 0.70, 1.25, 1.80];
    const baseYaw = st.casterYaw || 0;
    c.visible = true; setRigOpacity(c, 1); c.scale.set(1, 1, 1);
    let z = 0, spinY = 0, crouch = 0, ubRx = 0, ubRy = 0, aLx = 0.18, aLz = 0.12, aRx = 0.18, aRy = 0, aRz = -0.12;
    if (t < t0) {
      const s = ss(t / Math.max(0.02, t0));
      crouch = 0.18 * s; ubRx = -0.12 * s; ubRy = -0.58 * s;
      aLx = lerp(0.18, 0.75, s); aLz = lerp(0.12, 0.35, s);
      aRx = lerp(0.18, 2.55, s); aRy = -0.35 * s; aRz = lerp(-0.12, -0.52, s);
    } else if (t < t1) {
      const s = ss((t - t0) / Math.max(0.02, t1 - t0));
      z = lerp(0, -1.5, s); crouch = lerp(0.18, 0.28, s);
      ubRx = lerp(-0.12, -0.32, s); ubRy = lerp(-0.58, 0.78, s);
      aLx = lerp(0.75, -0.42, s); aLz = lerp(0.35, 0.45, s);
      aRx = lerp(2.55, 0.38, s); aRy = lerp(-0.35, 0.85, s); aRz = lerp(-0.52, 0.78, s);
    } else if (t < t2) {
      const s = ss((t - t1) / Math.max(0.02, t2 - t1));
      z = lerp(-1.5, -3.0, s); spinY = TAU * s; crouch = lerp(0.28, 0.22, s);
      ubRx = lerp(-0.32, -0.18, s); ubRy = lerp(0.78, -0.55, s);
      aLx = lerp(-0.42, 0.65, s); aLz = lerp(0.45, 0.65, s);
      aRx = lerp(0.38, 2.25, s); aRy = lerp(0.85, -0.65, s); aRz = lerp(0.78, -1.08, s);
    } else if (t < t3) {
      const s = ss((t - t2) / Math.max(0.02, t3 - t2));
      z = -3.0; crouch = lerp(0.22, 0, s);
      ubRx = lerp(-0.18, 0, s); ubRy = lerp(-0.55, 0, s);
      aLx = lerp(0.65, 0.18, s); aLz = lerp(0.65, 0.12, s);
      aRx = lerp(2.25, 0.35, s); aRy = lerp(-0.65, 0, s); aRz = lerp(-1.08, -0.16, s);
    } else {
      z = -3.0; aRx = 0.35; aRz = -0.16;
    }
    c.position.set(0, -crouch * 0.25, z);
    c.rotation.set(0, baseYaw + spinY, 0);
    r.upperBody.position.set(0, 2.05 - crouch * 0.5, 0);
    r.upperBody.rotation.set(ubRx, ubRy, 0);
    r.legL.rotation.set(0.06 + crouch * 0.45, 0, 0.04);
    r.legR.rotation.set(-0.06 - crouch * 0.45, 0, -0.04);
    r.armL.rotation.set(aLx, 0, aLz);
    r.armR.rotation.set(aRx, aRy, aRz);
    c.updateMatrixWorld(true);
  } else if (st.actorAnim === "ground_slam") {
    const c = st.caster, r = c && c.userData && c.userData.rig;
    if (!c || !r) return;
    const [t0, t1, t2, t3] = st.animTimes || [0.15, 0.55, 1.35, 1.95];
    const baseYaw = st.casterYaw || 0;
    c.visible = true; setRigOpacity(c, 1); c.scale.set(1, 1, 1);
    let y = 0, ubY = 2.05, ubRx = 0, aLx = 0.18, aLz = 0.12, aRx = 0.18, aRz = -0.12, legAng = 0.06;
    if (t < t0) {
      const s = ss(t / Math.max(0.02, t0));
      y = -0.4 * s; ubY = 2.05 - 0.25 * s; ubRx = -0.42 * s; legAng = 0.06 + 0.55 * s;
      aLx = lerp(0.18, -0.55, s); aRx = lerp(0.18, -0.55, s);
    } else if (t < t1) {
      const u = Math.min(1, Math.max(0, (t - t0) / Math.max(0.02, t1 - t0)));
      if (u < 0.62) {
        const upK = ss(u / 0.62);
        y = lerp(-0.4, 3.2, upK); ubRx = lerp(-0.42, 0.18, upK); legAng = lerp(0.61, -0.25, upK);
        aLx = lerp(-0.55, 2.75, upK); aLz = 0.22 * upK;
        aRx = lerp(-0.55, 2.75, upK); aRz = -0.22 * upK;
      } else {
        const dnK = (u - 0.62) / 0.38;
        const slam = dnK * dnK; // accelerating gravity slam
        y = lerp(3.2, 0.0, slam); ubY = lerp(2.05, 1.72, slam); ubRx = lerp(0.18, -0.58, slam);
        legAng = lerp(-0.25, 0.65, slam);
        aLx = lerp(2.75, -0.65, slam); aLz = lerp(0.22, 0.45, slam);
        aRx = lerp(2.75, 1.08, slam); aRz = lerp(-0.22, -0.12, slam);
      }
    } else if (t < t2) {
      const settle = ss((t - t1) / Math.max(0.05, t2 - t1));
      y = lerp(-0.48, -0.42, settle); ubY = 1.72; ubRx = -0.58; legAng = 0.65;
      aLx = -0.65; aLz = 0.45; aRx = 1.08; aRz = -0.12;
    } else if (t < t3) {
      const s = ss((t - t2) / Math.max(0.02, t3 - t2));
      y = lerp(-0.42, 0, s); ubY = lerp(1.72, 2.05, s); ubRx = lerp(-0.58, 0, s); legAng = lerp(0.65, 0.06, s);
      aLx = lerp(-0.65, 0.18, s); aLz = lerp(0.45, 0.12, s);
      aRx = lerp(1.08, 0.18, s); aRz = lerp(-0.12, -0.12, s);
    }
    c.position.set(0, y, 0);
    c.rotation.set(0, baseYaw, 0);
    r.upperBody.position.set(0, ubY, 0);
    r.upperBody.rotation.set(ubRx, 0, 0);
    r.legL.rotation.set(legAng, 0, 0.04);
    r.legR.rotation.set(-legAng, 0, -0.04);
    r.armL.rotation.set(aLx, 0, aLz);
    r.armR.rotation.set(aRx, 0, aRz);
    c.updateMatrixWorld(true);
  } else if (st.actorAnim === "cast_thrust") {
    const c = st.caster, r = c && c.userData && c.userData.rig;
    if (!c || !r) return;
    const [t0, t1, t2, t3] = st.animTimes || [0.20, 0.55, 1.35, 1.85];
    const baseYaw = st.casterYaw || 0;
    c.visible = true; setRigOpacity(c, 1); c.scale.set(1, 1, 1);
    let z = 0, ubRx = 0, aX = 0.18, aZ = 0.12;
    if (t < t0) {
      const s = ss(t / Math.max(0.02, t0));
      z = 0.45 * s; ubRx = 0.16 * s; aX = lerp(0.18, -0.58, s); aZ = lerp(0.12, 0.34, s);
    } else if (t < t1) {
      const k = Math.min(1, Math.max(0, (t - t0) / Math.max(0.02, t1 - t0)));
      const s = 1 - Math.pow(1 - k, 3);
      z = lerp(0.45, -0.68, s); ubRx = lerp(0.16, -0.32, s);
      aX = lerp(-0.58, 1.54, s); aZ = lerp(0.34, 0.08, s);
    } else if (t < t2) {
      const s = ss((t - t1) / Math.max(0.05, t2 - t1));
      z = lerp(-0.68, -0.54, s); ubRx = lerp(-0.32, -0.24, s);
      aX = lerp(1.54, 1.44, s); aZ = 0.08;
    } else if (t < t3) {
      const s = ss((t - t2) / Math.max(0.02, t3 - t2));
      z = lerp(-0.54, 0, s); ubRx = lerp(-0.24, 0, s);
      aX = lerp(1.44, 0.18, s); aZ = lerp(0.08, 0.12, s);
    }
    c.position.set(0, 0, z);
    c.rotation.set(0, baseYaw, 0);
    r.upperBody.position.set(0, 2.05, 0);
    r.upperBody.rotation.set(ubRx, 0, 0);
    r.legL.rotation.set(0.06 - z * 0.25, 0, 0.04);
    r.legR.rotation.set(-0.06 + z * 0.25, 0, -0.04);
    r.armL.rotation.set(aX, 0, aZ);
    r.armR.rotation.set(aX, 0, -aZ);
    c.updateMatrixWorld(true);
  } else if (st.actorAnim === "spin_lock") {
    const opp = st.target;
    if (!opp) return;
    const baseYaw = Math.atan2(tgt[0], tgt[2]);
    if (t < 1.50) {
      opp.position.set(tgt[0], tgt[1], tgt[2]);
      opp.rotation.set(0, baseYaw, 0);
      opp.scale.set(1, 1, 1);
    } else if (t <= 3.15) {
      const dt = t - 1.50;
      const ramp = Math.min(1, dt / 0.18);
      const ang = dt * 18.0;
      opp.rotation.set(0, baseYaw + ang, 0);
      opp.position.set(
        tgt[0] + Math.cos(ang) * 0.25 * ramp,
        tgt[1] - 0.35 * Math.abs(Math.sin(dt * 4.5)) * ramp,
        tgt[2] + Math.sin(ang) * 0.25 * ramp
      );
    } else {
      opp.position.set(tgt[0], tgt[1], tgt[2]);
      opp.rotation.set(0, baseYaw + (3.15 - 1.50) * 18.0, 0);
    }
    opp.updateMatrixWorld(true);
  }

  // Independent Duel Target Reaction Animations (`booth.targetAnim` & `booth.targetAnimTimes`)
  if (st.targetAnim && st.target && st.actorAnim !== "spin_lock") {
    const opp = st.target, r = opp.userData && opp.userData.rig;
    if (r) {
      const baseYaw = Math.atan2(tgt[0], tgt[2]);
      const distXZ = Math.hypot(tgt[0], tgt[2]);
      const awayX = distXZ > 1e-4 ? tgt[0] / distXZ : 0;
      const awayZ = distXZ > 1e-4 ? tgt[2] / distXZ : -1;
      const [t0, t1, t2, t3] = st.targetAnimTimes || [0.30, 0.65, 1.35, 1.90];
      opp.visible = true; setRigOpacity(opp, 1); opp.scale.set(1, 1, 1);
      let back = 0, liftY = 0, crouch = 0, ubRx = 0, ubRy = 0, ubRz = 0;
      let headRx = 0, headRz = 0;
      let aLx = 0.18, aLz = 0.12, aRx = 0.18, aRz = -0.12;
      let legLx = 0.06, legLz = 0.04, legRx = -0.06, legRz = -0.04;
      let legAng = null;

      if (st.targetAnim === "guard_brace") {
        if (t < t0) {
          const s = ss(t / Math.max(0.02, t0));
          crouch = 0.14 * s; ubRx = -0.14 * s; legAng = 0.06 + 0.18 * s;
          aLx = lerp(0.18, 1.38, s); aLz = lerp(0.12, -0.58, s);
          aRx = lerp(0.18, 1.38, s); aRz = lerp(-0.12, 0.58, s);
        } else if (t < t1) {
          const k = Math.min(1, Math.max(0, (t - t0) / Math.max(0.02, t1 - t0)));
          const hit = Math.pow(k, 3); // crisp recoil right as bolt strikes buckler at t1
          back = 0.35 * hit; crouch = 0.14 + 0.08 * hit;
          ubRx = lerp(-0.14, 0.10, hit); legAng = 0.24 + 0.12 * hit;
          aLx = 1.38 + 0.08 * hit; aLz = -0.58;
          aRx = 1.38 + 0.08 * hit; aRz = 0.58;
        } else if (t < t2) {
          const s = ss((t - t1) / Math.max(0.05, t2 - t1));
          back = lerp(0.35, 0.28, s); crouch = lerp(0.22, 0.16, s);
          ubRx = lerp(0.10, -0.10, s); legAng = lerp(0.36, 0.24, s);
          aLx = 1.40; aLz = -0.56; aRx = 1.40; aRz = 0.56;
        } else if (t < t3) {
          const s = ss((t - t2) / Math.max(0.02, t3 - t2));
          back = lerp(0.28, 0, s); crouch = lerp(0.16, 0, s);
          ubRx = lerp(-0.10, 0, s); legAng = lerp(0.24, 0.06, s);
          aLx = lerp(1.40, 0.18, s); aLz = lerp(-0.56, 0.12, s);
          aRx = lerp(1.40, 0.18, s); aRz = lerp(0.56, -0.12, s);
        }
      } else if (st.targetAnim === "hit_stagger") {
        if (t < t0) {
          // Alert neutral at tgt
        } else if (t < t1) {
          const k = Math.min(1, Math.max(0, (t - t0) / Math.max(0.02, t1 - t0)));
          const s = 1 - Math.pow(1 - k, 3);
          back = 0.55 * s; crouch = 0.12 * s; ubRx = 0.44 * s; ubRy = 0.18 * s; legAng = 0.06 + 0.22 * s;
          aLx = lerp(0.18, 0.55, s); aLz = lerp(0.12, 0.72, s);
          aRx = lerp(0.18, 0.45, s); aRz = lerp(-0.12, -0.78, s);
        } else if (t < t2) {
          back = 0.55; crouch = 0.12; ubRx = 0.44; ubRy = 0.18; legAng = 0.28;
          aLx = 0.55; aLz = 0.72; aRx = 0.45; aRz = -0.78;
        } else if (t < t3) {
          const s = ss((t - t2) / Math.max(0.02, t3 - t2));
          back = lerp(0.55, 0, s); crouch = lerp(0.12, 0, s);
          ubRx = lerp(0.44, 0, s); ubRy = lerp(0.18, 0, s); legAng = lerp(0.28, 0.06, s);
          aLx = lerp(0.55, 0.18, s); aLz = lerp(0.72, 0.12, s);
          aRx = lerp(0.45, 0.18, s); aRz = lerp(-0.78, -0.12, s);
        }
      } else if (st.targetAnim === "knockback_slide") {
        if (t < t0) {
          // Alert neutral at tgt
        } else if (t < t1) {
          const k = Math.min(1, Math.max(0, (t - t0) / Math.max(0.02, t1 - t0)));
          const s = 1 - Math.pow(1 - k, 3);
          back = 2.8 * s; crouch = 0.24 * s; ubRx = 0.48 * s; legAng = 0.06 + 0.38 * s;
          aLx = lerp(0.18, 0.65, s); aLz = lerp(0.12, 0.85, s);
          aRx = lerp(0.18, 0.65, s); aRz = lerp(-0.12, -0.85, s);
        } else if (t < t2) {
          const s = ss((t - t1) / Math.max(0.05, t2 - t1));
          back = 2.8; crouch = lerp(0.24, 0.30, s); ubRx = lerp(0.48, -0.24, s); legAng = lerp(0.44, 0.36, s);
          aLx = lerp(0.65, 0.85, s); aLz = lerp(0.85, 0.35, s);
          aRx = lerp(0.65, 0.85, s); aRz = lerp(-0.85, -0.35, s);
        } else if (t < t3) {
          const s = ss((t - t2) / Math.max(0.02, t3 - t2));
          back = lerp(2.8, 0, s); crouch = lerp(0.30, 0, s);
          ubRx = lerp(-0.24, 0, s); legAng = lerp(0.36, 0.06, s);
          aLx = lerp(0.85, 0.18, s); aLz = lerp(0.35, 0.12, s);
          aRx = lerp(0.85, 0.18, s); aRz = lerp(-0.35, -0.12, s);
        }
      } else if (st.targetAnim === "shatter_recoil") {
        if (t < t0) {
          // Alert neutral at tgt
        } else if (t < t1) {
          const k = Math.min(1, Math.max(0, (t - t0) / Math.max(0.02, t1 - t0)));
          const s = 1 - Math.pow(1 - k, 3);
          back = 0.65 * s; crouch = 0.18 * s; ubRx = 0.26 * s; ubRy = -0.68 * s; legAng = 0.06 + 0.24 * s;
          aLx = lerp(0.18, 1.45, s); aLz = lerp(0.12, -0.52, s);
          aRx = lerp(0.18, 1.15, s); aRz = lerp(-0.12, 0.35, s);
        } else if (t < t2) {
          const s = ss((t - t1) / Math.max(0.05, t2 - t1));
          back = lerp(0.65, 0.55, s); crouch = lerp(0.18, 0.14, s);
          ubRx = lerp(0.26, 0.16, s); ubRy = lerp(-0.68, -0.52, s); legAng = lerp(0.30, 0.22, s);
          aLx = lerp(1.45, 1.28, s); aLz = -0.48;
          aRx = lerp(1.15, 1.02, s); aRz = 0.30;
        } else if (t < t3) {
          const s = ss((t - t2) / Math.max(0.02, t3 - t2));
          back = lerp(0.55, 0, s); crouch = lerp(0.14, 0, s);
          ubRx = lerp(0.16, 0, s); ubRy = lerp(-0.52, 0, s); legAng = lerp(0.22, 0.06, s);
          aLx = lerp(1.28, 0.18, s); aLz = lerp(-0.48, 0.12, s);
          aRx = lerp(1.02, 0.18, s); aRz = lerp(0.30, -0.12, s);
        }
      } else if (st.targetAnim === "marionette_lift") {
        if (t < t0) {
          // Alert neutral at ground (y=0)
        } else if (t < t1) {
          // Hooked by overhead strings: yanked 3.2 studs straight UP, limbs pulled taut overhead, head tilted, legs dangling
          const k = Math.min(1, Math.max(0, (t - t0) / Math.max(0.02, t1 - t0)));
          const s = 1 - Math.pow(1 - k, 3);
          liftY = 3.2 * s;
          ubRx = 0.14 * s; ubRz = -0.10 * s;
          headRx = -0.42 * s; headRz = 0.32 * s;
          aLx = lerp(0.18, 2.55, s); aLz = lerp(0.12, -0.42, s);
          aRx = lerp(0.18, 2.38, s); aRz = lerp(-0.12, 0.48, s);
          legLx = lerp(0.06, 0.26, s); legLz = lerp(0.04, 0.14, s);
          legRx = lerp(-0.06, -0.22, s); legRz = lerp(-0.04, -0.10, s);
        } else if (t < t2) {
          // Suspended helplessly in midair with two crisp plucked-string jerks (+/-0.35 stud vertical twitch + torso twist)
          const u = Math.min(1, Math.max(0, (t - t1) / Math.max(0.05, t2 - t1)));
          const pluck = (center, span) => {
            const w = (u - (center - span * 0.5)) / span;
            if (w <= 0 || w >= 1) return 0;
            return Math.sin(w * Math.PI * 2) * Math.sin(w * Math.PI);
          };
          const p1 = pluck(0.28, 0.24);
          const p2 = pluck(0.70, 0.24);
          const jerk = p1 + p2; // crisp bipolar pulse peaking cleanly at +/-0.35 studs
          liftY = 3.2 + 0.455 * jerk;
          ubRx = 0.14 + 0.10 * Math.abs(jerk);
          ubRy = 0.44 * p1 - 0.48 * p2;
          ubRz = -0.10 + 0.18 * (p1 - p2);
          headRx = -0.42 - 0.16 * jerk;
          headRz = 0.32 + 0.28 * (p1 - p2);
          aLx = 2.55 + 0.28 * p1; aLz = -0.42 - 0.12 * p1;
          aRx = 2.38 + 0.28 * p2; aRz = 0.48 + 0.12 * p2;
          legLx = 0.26 + 0.14 * Math.sin(u * Math.PI * 4); legLz = 0.14;
          legRx = -0.22 - 0.14 * Math.sin(u * Math.PI * 4); legRz = -0.10;
        } else if (t < t3) {
          // Strings snap: drop cleanly back down to y=0 with a brief landing crouch, then recover
          const u = Math.min(1, Math.max(0, (t - t2) / Math.max(0.02, t3 - t2)));
          if (u < 0.46) {
            const dk = u / 0.46;
            const fall = dk * dk;
            liftY = 3.2 * (1 - fall);
            ubRx = lerp(0.14, -0.18, fall); ubRz = lerp(-0.10, 0, fall);
            headRx = lerp(-0.42, 0, fall); headRz = lerp(0.32, 0, fall);
            aLx = lerp(2.55, 0.55, fall); aLz = lerp(-0.42, 0.32, fall);
            aRx = lerp(2.38, 0.55, fall); aRz = lerp(0.48, -0.32, fall);
            legLx = lerp(0.26, 0.32, fall); legLz = lerp(0.14, 0.04, fall);
            legRx = lerp(-0.22, -0.32, fall); legRz = lerp(-0.10, -0.04, fall);
          } else if (u < 0.74) {
            const ck = (u - 0.46) / 0.28;
            const cBell = Math.sin(ck * Math.PI);
            crouch = 0.38 * cBell;
            ubRx = -0.36 * cBell;
            aLx = lerp(0.55, 0.32, ck); aLz = lerp(0.32, 0.24, ck);
            aRx = lerp(0.55, 0.32, ck); aRz = lerp(-0.32, -0.24, ck);
            legLx = 0.06 + 0.44 * cBell; legRx = -0.06 - 0.44 * cBell;
          } else {
            const rk = ss((u - 0.74) / 0.26);
            aLx = lerp(0.32, 0.18, rk); aLz = lerp(0.24, 0.12, rk);
            aRx = lerp(0.32, 0.18, rk); aRz = lerp(-0.24, -0.12, rk);
          }
        }
      } else if (st.targetAnim === "void_pull") {
        if (t < t0) {
          // Alert neutral at tgt
        } else if (t < t1) {
          // Violently pulled INWARD toward caster/origin (~2.4 studs), lifting 0.6 studs weightless and pitching forward
          const k = Math.min(1, Math.max(0, (t - t0) / Math.max(0.02, t1 - t0)));
          const s = 1 - Math.pow(1 - k, 3);
          back = -2.4 * s;
          liftY = 0.6 * s;
          ubRx = -0.48 * s;
          headRx = -0.18 * s;
          aLx = lerp(0.18, 1.08, s); aLz = lerp(0.12, -0.24, s);
          aRx = lerp(0.18, 1.08, s); aRz = lerp(-0.12, 0.24, s);
          legLx = lerp(0.06, 0.42, s); legRx = lerp(-0.06, 0.28, s);
        } else if (t < t2) {
          // Eerie weightless frozen hover during silent void compression hold
          back = -2.4;
          liftY = 0.6;
          ubRx = -0.48;
          headRx = -0.18;
          aLx = 1.08; aLz = -0.24;
          aRx = 1.08; aRz = 0.24;
          legLx = 0.42; legRx = 0.28;
        } else if (t < t3) {
          // Snapped cleanly back down to standing on the monochrome shock-cut
          const k = Math.min(1, Math.max(0, (t - t2) / Math.max(0.02, t3 - t2)));
          const s = 1 - Math.pow(1 - k, 3);
          back = lerp(-2.4, 0, s);
          liftY = lerp(0.6, 0, s);
          ubRx = lerp(-0.48, 0, s);
          headRx = lerp(-0.18, 0, s);
          aLx = lerp(1.08, 0.18, s); aLz = lerp(-0.24, 0.12, s);
          aRx = lerp(1.08, 0.18, s); aRz = lerp(0.24, -0.12, s);
          legLx = lerp(0.42, 0.06, s); legRx = lerp(0.28, -0.06, s);
        }
      }

      if (legAng !== null) {
        legLx = legAng;
        legRx = -legAng;
      }
      const posY = tgt[1] + liftY - crouch * 0.3;
      opp.position.set(tgt[0] + awayX * back, posY, tgt[2] + awayZ * back);
      opp.rotation.set(0, baseYaw, 0);
      r.upperBody.position.set(0, 2.05 - crouch * 0.5, 0);
      r.upperBody.rotation.set(ubRx, ubRy, ubRz);
      if (r.head) r.head.rotation.set(headRx, 0, headRz);
      r.legL.rotation.set(legLx, 0, legLz);
      r.legR.rotation.set(legRx, 0, legRz);
      r.armL.rotation.set(aLx, 0, aLz);
      r.armR.rotation.set(aRx, 0, aRz);
      if (r.sh) {
        r.sh.position.y = 0.03 - (posY - tgt[1]);
        const liftClamp = Math.min(3.5, Math.max(0, liftY));
        const shScale = 1 - 0.10 * liftClamp;
        r.sh.scale.setScalar(shScale);
        r.shMat.opacity = 0.36 * (1 - 0.14 * liftClamp);
      }
      opp.updateMatrixWorld(true);
    }
  }
}
