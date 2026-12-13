// pov.js — POV resilience helpers, procedural mesh builders, static OBJ shell loader, and mesh deformation helpers.
import * as THREE from "/lib/vendor/three.module.js";
import { vecAt } from "./curves.js";

export const TAU = Math.PI * 2;
export const DEG = Math.PI / 180;
export const v3 = (a) => new THREE.Vector3(a[0], a[1], a[2]);
export function hashName(s) { let h = 7; for (const ch of String(s || "")) h = (h * 31 + ch.charCodeAt(0)) >>> 0; return h; }

// ---------------------------------------------------------------- meshes (the shapes of VfxMesh.luau)
export function gridGeo(cols, rows, at, uvAt) { // uvAt(u, v) -> [s, t] overrides the grid's own (u, v) texture mapping
  const pos = [], uv = [], idx = [];
  for (let j = 0; j <= rows; j++) for (let i = 0; i <= cols; i++) { const u = i / cols, v = j / rows; const p = at(u, v); pos.push(p[0], p[1], p[2]); if (uvAt) { const q = uvAt(u, v); uv.push(q[0], q[1]); } else uv.push(u, v); }
  const w = cols + 1;
  for (let j = 0; j < rows; j++) for (let i = 0; i < cols; i++) { const a = j * w + i, b = a + 1, c = a + w + 1, d = a + w; idx.push(a, b, c, a, c, d); }
  const g = new THREE.BufferGeometry();
  g.setAttribute("position", new THREE.Float32BufferAttribute(pos, 3)); g.setAttribute("uv", new THREE.Float32BufferAttribute(uv, 2)); g.setIndex(idx); g.computeVertexNormals();
  g.userData.grid = { cols, rows };
  const uvg = []; for (let j = 0; j <= rows; j++) for (let i = 0; i <= cols; i++) uvg.push(i / cols, j / rows);
  g.userData.uvg = uvg; // each vertex's own (u, v) on its grid: the fades read it (merged strips keep theirs)
  return g;
}

// several grids as ONE mesh (a shape made of separate strips: a crown of spikes). Same as VfxMesh's list of grids.
export function mergeGeo(list) {
  const pos = [], uv = [], idx = [], uvg = []; let base = 0;
  for (const g of list) {
    pos.push(...g.attributes.position.array); uv.push(...g.attributes.uv.array); uvg.push(...g.userData.uvg);
    for (const k of g.index.array) idx.push(k + base);
    base += g.attributes.position.count; g.dispose();
  }
  const m = new THREE.BufferGeometry();
  m.setAttribute("position", new THREE.Float32BufferAttribute(pos, 3)); m.setAttribute("uv", new THREE.Float32BufferAttribute(uv, 2)); m.setIndex(idx); m.computeVertexNormals();
  m.userData.uvg = uvg; return m;
}

// per-vertex alpha from the grid's (u, v): fadeIn / fadeOut ramp the shape in from v = 0 and out to v = 1 (a flame
// shell's feet and tips), fadeSides = sin(pi u)^k (a tongue's edges). Same rule as VfxMesh.alphaAt.
export function gridAlpha(p, u, v) {
  const ss = (a, b, x) => { const t = Math.min(1, Math.max(0, (x - a) / Math.max(b - a, 1e-6))); return t * t * (3 - 2 * t); };
  let a = 1;
  if (p.fadeIn) a *= ss(0, p.fadeIn, v);
  if (p.fadeOut) a *= 1 - ss(1 - p.fadeOut, 1, v);
  if (p.fadeSides) a *= Math.pow(Math.max(Math.sin(Math.PI * u), 0), p.fadeSides);
  return a;
}

export function fadeGeo(g, p, strictParity = true) {
  // Roblox ignores EditableMesh per-vertex alpha; suppress fadeIn/fadeOut/fadeSides under strictParity
  if (strictParity || !(p.fadeIn || p.fadeOut || p.fadeSides) || !g.userData.uvg) return;
  const uvg = g.userData.uvg, col = [];
  for (let k = 0; k < uvg.length; k += 2) col.push(1, 1, 1, gridAlpha(p, uvg[k], uvg[k + 1]));
  g.setAttribute("color", new THREE.Float32BufferAttribute(col, 4));
}

// a crown of sharp blades round an axis (an anime aura's strands): `count` blades on a ring of `radius` (+-`spread`),
// heights h0..h1, leaning OUT by `lean` (x height) and curving, `width` (thin at the root, widest low, a point at the tip); `cross` 1 = each
// blade is two crossed planes (seen from every side). `seed` picks the layout. Same rule as VfxMesh spikes.
export function spikeGrids(p, grid) {
  const n = Math.max(1, Math.round(p.count || 24)), R = p.radius == null ? 1.4 : p.radius, sp = p.spread == null ? 0.4 : p.spread;
  const h0 = p.h0 == null ? 3 : p.h0, h1 = p.h1 == null ? 7 : p.h1, lean = p.lean == null ? 0.5 : p.lean, W = p.width == null ? 0.35 : p.width;
  const rings = p.rings || 4, sd = p.seed || 0, cross = p.cross == null ? 1 : p.cross;
  const curve = p.curve || 0, twist = p.twist || 0, cup = p.cup || 0, cols = cup > 0 ? 2 : 1;
  const h = (i) => { const x = Math.sin(i * 12.9898 + sd * 78.233) * 43758.5453; return x - Math.floor(x); };
  const out = [];
  for (let i = 0; i < n; i++) {
    const a = (i + h(4 * i) * 0.8) / n * TAU, r = R + (h(4 * i + 1) - 0.5) * 2 * sp, H = h0 + (h1 - h0) * h(4 * i + 2), w = W * (0.7 + 0.6 * h(4 * i + 3));
    const ox = Math.cos(a), oz = Math.sin(a), tx = -oz, tz = ox;
    const planes = cross ? [[-oz, ox], [ox, oz]] : [[-oz, ox]];
    for (const [px, pz] of planes) out.push(grid(cols, rings, (u, v) => {
      const o = r + lean * H * Math.pow(v, 1.5), s = (u - 0.5) * w * Math.pow(1 - v, 0.9) * Math.min(1, v / 0.18 + 0.15);
      const tang = curve ? curve * H * Math.pow(v, 1.8) : 0;
      const rot = twist ? twist * v : 0, cr = Math.cos(rot), sr = Math.sin(rot);
      const nx = -pz, nz = px, qx = px * cr + nx * sr, qz = pz * cr + nz * sr;
      const ridge = cup > 0 ? cup * w * (1 - Math.abs(2 * u - 1)) * Math.pow(1 - v, 0.7) : 0;
      const rx = -qz, rz = qx;
      return [ox * o + tx * tang + qx * s + rx * ridge, H * v, oz * o + tz * tang + qz * s + rz * ridge];
    }));
  }
  return out;
}

// a mesh's spin angles (degrees) at `age`: spin is [x, y, z] degrees per second, or keys [[u, [x, y, z]], ...] of that
// SPEED over the layer's life - the angle is its integral (exact: the speed is linear between keys), so a whirl can
// spin UP and wind down. VfxStage.spinAngle does the same.
export function spinAngle(spin, age, life) {
  if (!spin) return [0, 0, 0];
  if (typeof spin === "number") return [0, spin * age, 0];
  if (typeof spin[0] === "number") return [(spin[0] || 0) * age, (spin[1] || 0) * age, (spin[2] || 0) * age];
  const u = life > 0 ? Math.min(Math.max(age / life, 0), 1) : 0, pts = [0], out = [0, 0, 0];
  for (const k of spin) if (k[0] > 0 && k[0] < u) pts.push(k[0]);
  pts.push(u);
  let hasEase = false;
  for (let i = 0; i < spin.length - 1; i++) {
    const en = typeof spin[i][2] === "string" ? spin[i][2] : (typeof spin[i + 1][2] === "string" ? spin[i + 1][2] : null);
    if (en && en !== "linear") { hasEase = true; break; }
  }
  const subSteps = hasEase ? 8 : 1;
  for (let i = 0; i < pts.length - 1; i++) {
    const u0 = pts[i], u1 = pts[i + 1];
    for (let s = 0; s < subSteps; s++) {
      const sa = u0 + (u1 - u0) * (s / subSteps);
      const sb = u0 + (u1 - u0) * ((s + 1) / subSteps);
      const a = vecAt(spin, sa), b = vecAt(spin, sb), w = (sb - sa) * life / 2;
      out[0] += (a.x + b.x) * w; out[1] += (a.y + b.y) * w; out[2] += (a.z + b.z) * w;
    }
  }
  return out;
}

// a flame shell's radius at height v (0 feet .. 1 tip): `base` at the feet, `tip` at the top, 1 at the belly, lobed
// round its axis (more at the top). Same rule as VfxMesh.flameRadius.
export function flameRadius(p, u, v) {
  const base = p.base == null ? 0.55 : p.base, tip = p.tip == null ? 0.12 : p.tip, lobes = p.lobes || 5, lobe = p.lobe == null ? 0.12 : p.lobe;
  const r = base * (1 - v) + tip * v + (1 - 0.5 * (base + tip)) * Math.pow(Math.sin(Math.PI * v), 0.9);
  return r * (1 + lobe * Math.sin(lobes * u * TAU + (p.seed || 0)) * v);
}

// the slash ARC's geometry: a line-for-line mirror of src/kit/VfxArc.luau (arc v2, 2026-10-23: torn edges `jag`, a bowed
// cross-section `ridge`, `twist`, layered `strands`, and the SWEEP window [tail, head] the slash draws itself over).
// Returns [x, y, z, ua] - ua = where on the full arc the vertex sits (the texture stays pinned there as it sweeps).
export function arcRows(p) { return p.ridge ? 6 : 2; }
export function arcStrands(p) { return Math.min(5, Math.max(1, Math.floor(p.strands || 1))); }
export function arcEdge(ua, f, s) { const t = ua * f * 2 * Math.PI; return 0.5 * Math.sin(t + s) + 0.3 * Math.sin(2.3 * t + 1.7 * s) + 0.2 * Math.sin(4.1 * t + 2.9 * s); }
export function arcPoint(p, u, v, k, tail, head) {
  const r = p.radius == null ? 1 : p.radius, wd = p.width == null ? 0.35 : p.width, span = (p.arc || 160) * DEG;
  const sk = Math.min(0.95, Math.max(0.05, p.skew == null ? 0.5 : p.skew));
  const t0 = tail == null ? 0 : tail, t1 = head == null ? 1 : head, ua = t0 + (t1 - t0) * u, a = (ua - 0.5) * span;
  const w = u < sk ? 0.5 * u / sk : 0.5 + 0.5 * (u - sk) / (1 - sk);
  const taper = Math.pow(Math.max(Math.sin(Math.PI * w), 0), p.taper == null ? 0.7 : p.taper);
  const n = arcStrands(p), off = k - (n - 1) / 2;
  const rk = r + off * (p.strandSpread == null ? 0.6 : p.strandSpread) * wd * 0.5, wk = wd * (1 - 0.35 * Math.abs(off) / n), zk = -Math.abs(off) * wd * 0.15;
  let vv = v - 0.5; const jag = p.jag || 0;
  if (jag) { const s = (p.seed == null ? 1 : p.seed) + k * 3.1, f = p.jagFreq == null ? 9 : p.jagFreq; const e = v >= 0.5 ? 0.6 * arcEdge(ua, f, s) : arcEdge(ua, f * 1.4, s + 5.3); vv *= 1 + 2 * jag * e * Math.abs(2 * v - 1); }
  const across = vv * wk * taper, bulge = (p.ridge || 0) * wk * taper * (1 - Math.pow(2 * v - 1, 2)), th = (p.twist || 0) * DEG * (ua - 0.5);
  const radial = across * Math.cos(th) - bulge * Math.sin(th), normal = across * Math.sin(th) + bulge * Math.cos(th) + zk, rr = rk + radial;
  return p.vertical ? [Math.cos(a) * rr, Math.sin(a) * rr, normal, ua] : [Math.sin(a) * rr, normal, -Math.cos(a) * rr, ua];
}

export const BASE_SHAPES = {
  seq: (p) => { const d = p.data; if (!d || !d.frames || !d.frames.length) return gridGeo(1, 1, (u, v) => [(u - 0.5) * 0.01, (v - 0.5) * 0.01, 0]); const f0 = d.frames[0], w = d.cols + 1;
    const strips = typeof d.strips === "number" && d.strips > 1 ? Math.floor(d.strips) : 1, per = w * (d.rows + 1) * 3, gs = [];
    for (let s = 0; s < strips; s++) gs.push(gridGeo(d.cols, d.rows, (u, v) => { const k = s * per + (Math.round(v * d.rows) * w + Math.round(u * d.cols)) * 3; return [f0[k], f0[k + 1], f0[k + 2]]; }));
    return gs.length === 1 ? gs[0] : mergeGeo(gs); },
  ring: (p) => { const i0 = p.inner == null ? 0.8 : p.inner, o = p.outer == null ? 1 : p.outer; return gridGeo(p.segments || 48, 1, (u, v) => { const r = i0 + (o - i0) * v; return [Math.cos(u * TAU) * r, 0, Math.sin(u * TAU) * r]; },
    p.planar ? (u, v) => { const r = (i0 + (o - i0) * v) / o; return [0.5 + 0.5 * Math.cos(u * TAU) * r, 0.5 + 0.5 * Math.sin(u * TAU) * r]; } : null); },
  disc: (p) => gridGeo(p.segments || 48, p.rings || 4, (u, v) => [Math.cos(u * TAU) * v, 0, Math.sin(u * TAU) * v], p.planar ? (u, v) => [0.5 + 0.5 * Math.cos(u * TAU) * v, 0.5 + 0.5 * Math.sin(u * TAU) * v] : null),
  piece: (p) => { const pts = p.points || [[-0.5, -0.5], [0.5, -0.5], [0.5, 0.5], [-0.5, 0.5]], n = pts.length, h = p.height == null ? 0.5 : p.height;
    const c = p.centre || [0, 0], sl = p.slab || [1, 1];
    const at = (u, v) => { const q = pts[Math.floor(u * n + 0.5) % n], row = Math.floor(v * 3 + 0.5), mid = row === 0 || row === 3; return [mid ? 0 : q[0], row >= 2 ? h / 2 : -h / 2, mid ? 0 : q[1]]; };
    return gridGeo(n, 3, at, (u, v) => { const q = at(u, v); return [0.5 + (c[0] + q[0]) / sl[0], 0.5 + (c[1] + q[2]) / sl[1]]; }); },
  rock: (p) => { const sd = p.seed == null ? 1 : p.seed, cuts = p.cuts || 9, jag = p.jag == null ? 0.38 : p.jag, flat = p.flat == null ? 0.72 : p.flat, spike = p.spike || 0;
    const h = (i) => { const x = Math.sin(i * 12.9898 + sd * 78.233) * 43758.5453; return x - Math.floor(x); };
    const pl = []; for (let k = 0; k < cuts; k++) { let nx = h(3 * k) * 2 - 1, ny = h(3 * k + 1) * 2 - 1, nz = h(3 * k + 2) * 2 - 1; const L = Math.hypot(nx, ny, nz) || 1; pl.push([nx / L, ny / L, nz / L, 1 - jag * h(100 + k)]); }
    return gridGeo(p.segments || 12, p.rings || 8, (u, v) => { const lat = (v - 0.5) * Math.PI; const d = [Math.cos(u * TAU) * Math.cos(lat), Math.sin(lat), Math.sin(u * TAU) * Math.cos(lat)];
      let r = 1; for (const q of pl) { const dn = d[0] * q[0] + d[1] * q[1] + d[2] * q[2]; if (dn > 1e-3) r = Math.min(r, q[3] / dn); }
      const tp = 1 - spike * Math.max(0, d[1] * r); return [d[0] * r * tp, d[1] * r * flat, d[2] * r * tp]; }); }, // spike: the top narrows to a point (a crystal, a shard)
  // a liquid CROWN (Edgerton's coronet): a thin wall flaring base -> radius, its rim rolled into a lip, scalloped (VfxMesh.crown)
  crown: (p) => { const R = p.radius == null ? 1.75 : p.radius, b = p.base == null ? 1 : p.base, h = p.height == null ? 1.6 : p.height, lip = p.lip == null ? 0.18 : p.lip, n = p.scallops == null ? 18 : p.scallops, sc = p.scallop == null ? 0.12 : p.scallop;
    return gridGeo(p.segments || 64, p.rings || 20, (u, v) => { let r, y;
      if (v < 0.8) { const t = v / 0.8; r = b + (R - b) * Math.pow(t, 1.6); y = h * t; } else { const th = (v - 0.8) / 0.2 * 1.25 * Math.PI; r = R + lip - lip * Math.cos(th); y = h + lip * Math.sin(th); }
      r *= 1 + sc * Math.sin(n * u * TAU) * Math.max(0, (v - 0.6) / 0.4); return [Math.cos(u * TAU) * r, y, Math.sin(u * TAU) * r]; }); },
  tube: (p) => { const r0 = p.radiusBottom == null ? 1 : p.radiusBottom, r1 = p.radiusTop == null ? 1 : p.radiusTop, h = p.height == null ? 1 : p.height; return gridGeo(p.segments || 32, p.rings || 8, (u, v) => { const r = r0 + (r1 - r0) * v; return [Math.cos(u * TAU) * r, v * h, Math.sin(u * TAU) * r]; }); },
  cone: (p) => { const r0 = p.radius == null ? 1 : p.radius, h = p.height == null ? 1 : p.height; return gridGeo(p.segments || 32, p.rings || 8, (u, v) => { const r = r0 * (1 - v); return [Math.cos(u * TAU) * r, v * h, Math.sin(u * TAU) * r]; }); },
  // a torus in XZ: u around the ring, v around the tube (VfxMesh torus, same rule) - a uvScroll along v rolls it
  torus: (p) => { const R = p.radius == null ? 1 : p.radius, r = p.tube == null ? 0.3 : p.tube; return gridGeo(p.segments || 48, p.rings || 16, (u, v) => { const c = R + r * Math.cos(v * TAU); return [Math.cos(u * TAU) * c, r * Math.sin(v * TAU), Math.sin(u * TAU) * c]; }); },
  sphere: (p) => gridGeo(p.segments || 32, p.rings || 16, (u, v) => { const lat = (v - 0.5) * Math.PI; return [Math.cos(u * TAU) * Math.cos(lat), Math.sin(lat), Math.sin(u * TAU) * Math.cos(lat)]; }),
  dome: (p) => { const h = p.height == null ? 1 : p.height; return gridGeo(p.segments || 32, p.rings || 10, (u, v) => { const lat = v * Math.PI / 2; return [Math.cos(u * TAU) * Math.cos(lat), Math.sin(lat) * h, Math.sin(u * TAU) * Math.cos(lat)]; }); },
  spiral: (p) => { const r = p.radius == null ? 1 : p.radius, h = p.height == null ? 2 : p.height, turns = p.turns || 2, wd = p.width == null ? 0.3 : p.width; return gridGeo(p.segments || 96, 1, (u, v) => { const a = u * turns * TAU; const rr = r * (p.flare ? 1 + (p.flare - 1) * u : 1); return [Math.cos(a) * rr, u * h + (v - 0.5) * wd, Math.sin(a) * rr]; }); },
  arc: (p) => { // the slash crescent (arc v2: VfxArc's maths); vertical 1 = standing in XY, bulging +X (a wave flying along +X)
    const cols = p.segments || 48, rows = arcRows(p), n = arcStrands(p), gs = [];
    for (let k = 0; k < n; k++) gs.push(gridGeo(cols, rows, (u, v) => arcPoint(p, u, v, k, 0, 1).slice(0, 3)));
    const g = n === 1 ? gs[0] : mergeGeo(gs); g.userData.grid = { cols, rows, strands: n }; return g; },
  // a flame shell round a body: a lathe from the feet (y 0) to the tip (y height), lobed; u around x `tiles`, v up x `vtiles`
  flame: (p) => { const R = p.radius == null ? 1 : p.radius, h = p.height == null ? 2 : p.height, tu = p.tiles || 2, tv = p.vtiles || 1;
    const tw = (p.twist || 0) * DEG, pinch = p.pinch || 0, jagged = p.jagged || 0, curl = p.curl || 0, lobes = p.lobes || 5, sd = p.seed || 0;
    return gridGeo(p.segments || 40, p.rings || 16, (u, v) => {
      let r = R * flameRadius(p, u, v);
      if (pinch) r *= 1 - pinch * Math.sin(Math.PI * v) * (1 - v);
      if (curl) r *= 1 + 0.15 * Math.abs(curl) * v * v;
      const a = u * TAU + tw * v + curl * v * v;
      const hMod = jagged ? 1 + jagged * (0.6 * Math.sin(lobes * u * TAU + sd) + 0.4 * Math.sin((lobes * 2 - 1) * u * TAU + sd * 1.7)) * Math.pow(v, 1.4) : 1;
      return [Math.cos(a) * r, v * h * hMod, Math.sin(a) * r];
    }, (u, v) => [u * tu, v * tv]); },
  // one flame tongue: a curved vertical ribbon on a cylinder of `radius`, `arc` degrees wide at the bottom, narrowing
  // by `taper` and leaning out by `lean` studs at the top; u across, v up
  tongue: (p) => { const R = p.radius == null ? 1 : p.radius, h = p.height == null ? 2 : p.height, span = (p.arc == null ? 40 : p.arc) * DEG, taper = p.taper == null ? 0.7 : p.taper, lean = p.lean || 0;
    const curl = p.curl || 0, cup = p.cup || 0;
    return gridGeo(p.segments || 8, p.rings || 12, (u, v) => {
      const a = (u - 0.5) * span * (1 - taper * v) + curl * 0.5 * v * v;
      const wLocal = p.width == null ? R * span * (1 - taper * v) : p.width;
      const r = R + lean * v * v + curl * 0.35 * v * v * h + (cup ? cup * (1 - Math.abs(2 * u - 1)) * wLocal : 0);
      return [Math.sin(a) * r, v * h, -Math.cos(a) * r];
    }); },
  // lightning: a thin jagged tube along +Y from 0 to `length`, `kinks` random bends `amp` studs off the line (3D, so it
  // reads as a zig-zag from every side), thinner at both ends; `seed` picks the bends. Same rule as VfxMesh boltAt.
  bolt: (p) => { const K = Math.max(2, Math.round(p.kinks || 8)), L = p.length == null ? 4 : p.length, A = p.amp == null ? 0.35 : p.amp, W = p.width == null ? 0.06 : p.width, sd = p.seed || 0;
    const h = (i) => { const x = Math.sin(i * 12.9898 + sd * 78.233) * 43758.5453; return x - Math.floor(x); };
    const pts = []; for (let j = 0; j <= K; j++) { const end = j === 0 || j === K; pts.push([end ? 0 : (h(2 * j) - 0.5) * 2 * A, j / K * L, end ? 0 : (h(2 * j + 1) - 0.5) * 2 * A]); }
    return gridGeo(p.segments || 5, K * 2, (u, v) => { const sv = Math.min(v * K, K - 1e-6), j = Math.floor(sv), f = sv - j, a = pts[j], c = pts[j + 1];
      const r = W * (0.35 + 0.65 * Math.pow(Math.sin(Math.PI * v), 0.5));
      return [a[0] + (c[0] - a[0]) * f + Math.cos(u * TAU) * r, a[1] + (c[1] - a[1]) * f, a[2] + (c[2] - a[2]) * f + Math.sin(u * TAU) * r]; }); },
  spikes: (p) => mergeGeo(spikeGrids(p, (c, r, at) => gridGeo(c, r, at))),
  // a CORONA: `count` sharp crossed blades pointing OUT of a sphere of `radius` in every direction (spread evenly on a
  // golden spiral), lengths l0..l1, base `width`; a sun's corona, an energy ball's spiky rim, a starburst. Same rule as VfxMesh.
  corona: (p) => { const n = Math.max(1, Math.round(p.count || 60)), R = p.radius == null ? 1 : p.radius, l0 = p.l0 == null ? 0.3 : p.l0, l1 = p.l1 == null ? 0.8 : p.l1;
    const W = p.width == null ? 0.15 : p.width, sd = p.seed || 0, rings = p.rings || 3, list = [];
    const h = (i) => { const x = Math.sin(i * 12.9898 + sd * 78.233) * 43758.5453; return x - Math.floor(x); };
    for (let i = 0; i < n; i++) {
      const y = 1 - 2 * (i + 0.5) / n, r = Math.sqrt(Math.max(0, 1 - y * y)), ph = i * 2.399963 + sd;
      const d = [Math.cos(ph) * r, y, Math.sin(ph) * r];
      let a = [d[2], 0, -d[0]]; let la = Math.hypot(a[0], a[1], a[2]); if (la < 1e-4) { a = [1, 0, 0]; la = 1; } a = a.map((x) => x / la);
      const b2 = [d[1] * a[2] - d[2] * a[1], d[2] * a[0] - d[0] * a[2], d[0] * a[1] - d[1] * a[0]];
      const L = l0 + (l1 - l0) * h(4 * i + 2), w = W * (0.7 + 0.6 * h(4 * i + 3));
      for (const q of [a, b2]) list.push(gridGeo(1, rings, (u, v) => { const o = R + L * v, sw = (u - 0.5) * w * Math.pow(1 - v, 0.9);
        return [d[0] * o + q[0] * sw, d[1] * o + q[1] * sw, d[2] * o + q[2] * sw]; }));
    }
    return mergeGeo(list); },
  // crossed vertical cards through the axis (a flipbook drawing given depth): `count` planes, width x height, centred,
  // each carrying the whole image upright. Same rule as VfxMesh cards.
  cards: (p) => { const n = Math.max(1, Math.round(p.count || 3)), W = p.width == null ? 1 : p.width, H = p.height == null ? 1 : p.height, list = [];
    for (let i = 0; i < n; i++) { const a = Math.PI * i / n, cx = Math.cos(a), cz = Math.sin(a); list.push(gridGeo(1, 1, (u, v) => [cx * (u - 0.5) * W, (v - 0.5) * H, cz * (u - 0.5) * W])); }
    return mergeGeo(list); },
  Ball: () => new THREE.SphereGeometry(0.5, 24, 12), Block: () => new THREE.BoxGeometry(1, 1, 1), Cylinder: () => new THREE.CylinderGeometry(0.5, 0.5, 1, 24),
};

// POV resilience helpers (1:1 parity with src/kit/VfxStage.luau):
// edgeFade fades flat rings/discs/slashes smoothly as |dot(worldUp, toCam)| approaches 0 so edge-on views never
// collapse into harsh 1px razor lines.
export function povEdgeFade(ndotv, edgeFade) {
  if (typeof edgeFade !== "number" || !(edgeFade > 0)) return 1;
  const hi = Math.max(0.021, Math.min(1, edgeFade));
  const t = Math.min(1, Math.max(0, (Math.abs(ndotv) - 0.02) / Math.max(hi - 0.02, 1e-6)));
  return t * t * (3 - 2 * t);
}

// Static pre-baked shell OBJ loader (matches kit/vfx/shell_library.py Wavefront OBJ output):
// accepts raw OBJ text or an object { obj | text } from bundle.shells[el.shell].
export function parseShellObj(raw) {
  const text = typeof raw === "string" ? raw : (raw && typeof raw === "object" ? (raw.obj || raw.text || "") : "");
  if (typeof text !== "string" || !text.trim()) return null;
  const v = [], vt = [], pos = [], uv = [];
  for (const rawLine of text.split(/\r?\n/)) {
    const s = rawLine.trim();
    if (!s || s.startsWith("#")) continue;
    const parts = s.split(/\s+/);
    const tag = parts[0];
    if (tag === "v" && parts.length >= 4) {
      v.push([parseFloat(parts[1]), parseFloat(parts[2]), parseFloat(parts[3])]);
    } else if (tag === "vt" && parts.length >= 3) {
      vt.push([parseFloat(parts[1]), parseFloat(parts[2])]);
    } else if (tag === "f" && parts.length >= 4) {
      const face = [];
      for (let k = 1; k < parts.length; k++) {
        const tok = parts[k].split("/");
        let vi = parseInt(tok[0], 10);
        if (!Number.isFinite(vi)) continue;
        vi = vi < 0 ? v.length + vi : vi - 1;
        let ti = tok.length > 1 && tok[1] !== "" ? parseInt(tok[1], 10) : NaN;
        if (Number.isFinite(ti)) ti = ti < 0 ? vt.length + ti : ti - 1;
        face.push([vi, Number.isFinite(ti) ? ti : -1]);
      }
      for (let k = 1; k + 1 < face.length; k++) {
        for (const [vi, ti] of [face[0], face[k], face[k + 1]]) {
          const pt = v[vi];
          if (!pt) continue;
          pos.push(pt[0], pt[1], pt[2]);
          const t = ti >= 0 && vt[ti] ? vt[ti] : [0, 0];
          uv.push(t[0], t[1]);
        }
      }
    }
  }
  if (!pos.length) return null;
  const g = new THREE.BufferGeometry();
  g.setAttribute("position", new THREE.Float32BufferAttribute(pos, 3));
  g.setAttribute("uv", new THREE.Float32BufferAttribute(uv, 2));
  g.computeVertexNormals();
  return g;
}

let TOON_RAMP = null; // three flat tone bands for cel-shaded solids
export function toonRamp() {
  if (!TOON_RAMP) {
    const d = new Uint8Array([70, 70, 70, 255, 160, 160, 160, 255, 255, 255, 255, 255]);
    TOON_RAMP = new THREE.DataTexture(d, 3, 1, THREE.RGBAFormat);
    TOON_RAMP.minFilter = TOON_RAMP.magFilter = THREE.NearestFilter;
    TOON_RAMP.needsUpdate = true;
  }
  return TOON_RAMP;
}

// Runtime mesh modifiers used by MeshLayer (erode, sequence playback, wobble deform, arc sweep)
export function erodeMesh(layer, u) {
  const g = layer.mesh.geometry;
  if (!layer.erodeN) {
    const pos = layer.base || g.attributes.position.array, n = pos.length / 3; let sd = 0; // the UNWOBBLED points (as VfxMesh)
    if (!g.attributes.color) { const c = new Float32Array(n * 4).fill(1); g.setAttribute("color", new THREE.BufferAttribute(c, 4)); layer.mat.vertexColors = true; layer.mat.needsUpdate = true; }
    const col = g.attributes.color.array; layer.erodeBase = new Float32Array(n); layer.erodeN = new Float32Array(n);
    for (let k = 0; k < n; k++) {
      const x = pos[3 * k], y = pos[3 * k + 1], z = pos[3 * k + 2], a = col[4 * k + 3];
      const nz = 0.5 + 0.25 * Math.sin(1.7 * x + 2.3 * z + sd) * Math.cos(1.3 * y + sd * 1.7) + 0.25 * Math.sin(2.9 * y + 1.1 * x - sd * 0.7);
      layer.erodeBase[k] = a; layer.erodeN[k] = nz * 0.65 + a * 0.35;
    }
  }
  const [e0, e1, soft] = [layer.el.erode[0], layer.el.erode[1], layer.el.erode[2] == null ? 0.15 : layer.el.erode[2]];
  const th = Math.min(1.2, Math.max(0, (u - e0) / Math.max(e1 - e0, 1e-4))) * (1 + soft), col = g.attributes.color.array;
  for (let k = 0; k < layer.erodeN.length; k++) {
    const x = Math.min(1, Math.max(0, (th - layer.erodeN[k]) / Math.max(soft, 1e-4)));
    col[4 * k + 3] = layer.erodeBase[k] * (1 - x * x * (3 - 2 * x));
  }
  g.attributes.color.needsUpdate = true;
}

export function sanitizeNormals(g) {
  const n = g && g.attributes && g.attributes.normal;
  if (!n) return;
  const arr = n.array;
  for (let i = 0; i < arr.length; i += 3) {
    const x = arr[i], y = arr[i + 1], z = arr[i + 2];
    const m = x * x + y * y + z * z;
    if (!Number.isFinite(m) || m < 1e-8) { arr[i] = 0; arr[i + 1] = 1; arr[i + 2] = 0; }
  }
  n.needsUpdate = true;
}

export function weldSeamNormals(geo, eps = 1e-4) {
  const posAttr = geo && geo.attributes && geo.attributes.position;
  const normAttr = geo && geo.attributes && geo.attributes.normal;
  if (!posAttr || !normAttr) return;
  const pos = posAttr.array, nrm = normAttr.array, vCount = posAttr.count;
  const inv = 1 / Math.max(eps, 1e-7);
  const groups = new Map();
  for (let i = 0; i < vCount; i++) {
    const o = i * 3;
    const k = `${Math.round(pos[o] * inv)},${Math.round(pos[o + 1] * inv)},${Math.round(pos[o + 2] * inv)}`;
    let g = groups.get(k);
    if (g) g.push(i); else groups.set(k, [i]);
  }
  for (const verts of groups.values()) {
    if (verts.length < 2) continue;
    const orig = verts.map((vi) => { const o = vi * 3; return [nrm[o], nrm[o + 1], nrm[o + 2]]; });
    for (let a = 0; a < verts.length; a++) {
      const [fx, fy, fz] = orig[a];
      let sx = 0, sy = 0, sz = 0;
      for (let b = 0; b < verts.length; b++) {
        const [nx, ny, nz] = orig[b];
        if (nx * fx + ny * fy + nz * fz > -0.5) { sx += nx; sy += ny; sz += nz; }
      }
      const len = Math.hypot(sx, sy, sz);
      if (len > 1e-12) { const vo = verts[a] * 3; nrm[vo] = sx / len; nrm[vo + 1] = sy / len; nrm[vo + 2] = sz / len; }
    }
  }
  normAttr.needsUpdate = true;
}

export function stepSeqMesh(layer, age) { // the baked frames at fps (lerped; loop wraps, else the last frame holds)
  const d = layer.seq.data, n = d.frames.length, fps = layer.seq.fps || 24, loop = layer.seq.loop === true;
  let f = age * fps; f = loop ? f % n : Math.min(Math.max(f, 0), n - 1);
  if (Math.abs(f - (layer.lastSeqF == null ? -1 : layer.lastSeqF)) < 1e-3) return; layer.lastSeqF = f;
  const a = Math.floor(f), b = loop ? (a + 1) % n : Math.min(a + 1, n - 1), t = f - a, fa = d.frames[a], fb = d.frames[b];
  const attr = layer.mesh.geometry.attributes.position, arr = attr.array;
  for (let i = 0; i < arr.length; i++) arr[i] = fa[i] + (fb[i] - fa[i]) * t;
  attr.needsUpdate = true;
  layer.mesh.geometry.computeVertexNormals();
  sanitizeNormals(layer.mesh.geometry);
  if (!layer.flatShading) weldSeamNormals(layer.mesh.geometry);
}

export function deformMesh(layer, age) { // wobble [amp, freq, speed]: each point moves out from the axis by amp * h^1.5 * sin(freq*angle + speed*age + 4h)
  const [amp, freq, speed] = layer.el.wobble, a = layer.mesh.geometry.attributes.position, arr = a.array, b = layer.base;
  for (let k = 0, i = 0; i < arr.length; i += 3, k += 2) {
    const ang = layer.wob[k], h = layer.wob[k + 1], d = amp * Math.pow(h, 1.5) * Math.sin(freq * ang + speed * age + 4 * h);
    arr[i] = b[i] + Math.cos(ang) * d; arr[i + 1] = b[i + 1]; arr[i + 2] = b[i + 2] + Math.sin(ang) * d;
  }
  a.needsUpdate = true;
  layer.mesh.geometry.computeVertexNormals(); sanitizeNormals(layer.mesh.geometry);
}

export function sweepArcMesh(layer, tail, head) {
  tail = Math.min(1, Math.max(0, tail)); head = Math.min(1, Math.max(0, head)); if (head < tail) { const x = tail; tail = head; head = x; }
  if (layer.lastSweep && Math.abs(layer.lastSweep[0] - tail) < 1e-4 && Math.abs(layer.lastSweep[1] - head) < 1e-4) return; layer.lastSweep = [tail, head];
  const g = layer.mesh.geometry, gr = g.userData.grid, pos = g.attributes.position.array, uv = g.attributes.uv.array, p = layer.el.params || {};
  let idx = 0;
  for (let k = 0; k < (gr.strands || 1); k++) for (let j = 0; j <= gr.rows; j++) for (let i = 0; i <= gr.cols; i++, idx++) {
    const q = arcPoint(p, i / gr.cols, j / gr.rows, k, tail, head); pos[idx * 3] = q[0]; pos[idx * 3 + 1] = q[1]; pos[idx * 3 + 2] = q[2]; uv[idx * 2] = q[3]; uv[idx * 2 + 1] = j / gr.rows; }
  g.attributes.position.needsUpdate = true; g.attributes.uv.needsUpdate = true;
}
