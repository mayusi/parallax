// player.js — the kit's browser player for version-3 VFX presets (kit vfx play). Plays a preset with the rules
// measured in Roblox (additive sprites + flipbooks, beams whose texture runs along their length, standing walls,
// runtime meshes, lights, debris, screen grades, impact frames, shake, fov, hit-stop, sounds, camera paths) at full
// frame rate in any browser, with a scrub bar, layer mutes and live METRICS (intensity curve, coverage, palette,
// live particles). Not pixel-identical to Roblox — the Studio booth stays the final truth — but seconds, not minutes.
// Record mode (?record=1&view=cine&fps=24): steps the clock deterministically and POSTs every frame + the metrics to
// the kit's local capture server, which writes the mp4, the contact sheet and <name>.metrics.json.
import * as THREE from "/lib/vendor/three.module.js";
import { numAt, colorAt, vecAt, isSeq, mulberry, stepSpring, evalCatmullRom3 } from "./curves.js";
import {
  DEG, v3, hashName, gridGeo, mergeGeo, spinAngle, arcPoint, BASE_SHAPES,
  erodeMesh, stepSeqMesh, deformMesh, sweepArcMesh,
} from "./pov.js";
import {
  CAL, applyCalibration, loadTex, texturesSettled, withMaterial, texture, SpriteLayer, configureSpriteRules,
} from "./layers/sprite.js";
import {
  ScreenLayer, ImpactLayer, ShakeLayer, SoundLayer, HighlightLayer, GlowLayer,
} from "./layers/impact.js";
import {
  configureWorldRules, BeamLayer, DecalLayer, LightLayer, DebrisLayerBase, TrailLayer,
  SwarmLayerBase, LensLayer, CraterLayerBase, WorldLayer, hideLayer, buildStageSilhouettes, updateStageSilhouettes, curl3,
} from "./layers/world.js";
import {
  configurePostRules, setupPostFor, frameDataFor, noFrameObjectsFor, envMapFor, subjectMaskFor,
  frameOnSubjectFor, frameCameraFor, blitFrameFor, warmFrameFor, drawComicFor, drawFrameFor,
  drawLensFor, drawFor, captureJpegFor, sampleMetricsFor,
} from "./post.js";

export { texturesSettled, arcPoint };

const Q = Object.fromEntries(new URL(location.href).searchParams.entries());
function readQuery() {
  try { return Object.fromEntries(new URL(location.href).searchParams.entries()); } catch (_) { return Q; }
}
// the judging skies (booth.sky): night = the original arena, day = the original daylight; overcast / sunset added
// 2026-10-18 for realism judging; studio_dark / studio_light added for Pro Studio cyclorama presentation
const SKIES = {
  night: { fog: 0x0d0a12, density: 0.0018, background: null, hemi: [0x50506a, 0x1e1a18, 0.07], sun: [0xffb070, 0.17], sunPos: [-60, 40, 60], floor: 0x3f3626, zenith: 0x05061a, horizon: 0x0e0c17, ground: 0x06050a },
  day: { fog: 0xbcd8f2, density: 0.0011, background: 0x8fc0f0, hemi: [0xcfe4ff, 0x8a7a64, 1.05], sun: [0xfff6e6, 1.5], sunPos: [-60, 90, 60], floor: 0xc2ab84, zenith: 0x2f78e0, horizon: 0xc4e2ff, ground: 0x9c8b70 },
  overcast: { fog: 0xa9adb3, density: 0.0024, background: 0x9da2a8, hemi: [0xc9ccd2, 0x6d675f, 1.15], sun: [0xe8ecf0, 0.35], sunPos: [-20, 120, 30], floor: 0x8f8574, zenith: 0x7f858e, horizon: 0xb7bbc0, ground: 0x6f685e },
  sunset: { fog: 0xc98a62, density: 0.0016, background: 0xd88a55, hemi: [0xffb98a, 0x4a3a40, 0.55], sun: [0xff9a52, 1.6], sunPos: [-120, 18, 40], floor: 0x9a7552, zenith: 0x3a4a86, horizon: 0xffa866, ground: 0x4a3830 },
  studio_dark: {
    studio: true, dark: true,
    fog: 0x090b12, density: 0.00045, background: 0x07090f,
    hemi: [0x7888a8, 0x161a24, 0.34],
    sun: [0xfff4e6, 0.95], sunPos: [-28, 42, 36],
    rim: [0x9cc4ff, 0.78], rimPos: [36, 34, -44],
    fill: [0x506488, 0.26], fillPos: [24, 12, 32],
    floor: 0x11141c, floorRoughness: 0.36, floorMetalness: 0.18, floorEnvIntensity: 0.9,
    gridColor: 0xa8b8d8, gridOpacity: 0.024, gridFadeInner: 10.0, gridFadeOuter: 22.0,
    zenith: 0x06070c, horizon: 0x10131d, ground: 0x06070c,
  },
  studio_light: {
    studio: true, dark: false,
    fog: 0xcfd4dc, density: 0.00035, background: 0xcfd4dc,
    hemi: [0xf4f6fa, 0x8c929e, 1.10],
    sun: [0xffffff, 1.25], sunPos: [-32, 64, 42],
    rim: [0xc8d8f0, 0.52], rimPos: [40, 36, -48],
    fill: [0xdce2ec, 0.24], fillPos: [26, 16, 34],
    floor: 0xcfd4dc, floorRoughness: 0.55, floorMetalness: 0.04, floorEnvIntensity: 0.65,
    gridColor: 0x5c6472, gridOpacity: 0.055, gridFadeInner: 14.0, gridFadeOuter: 26.0,
    zenith: 0xb8bec9, horizon: 0xdde1e8, ground: 0xc5cbd6,
  },
};

// SpriteLayer vertex shader in ./layers/sprite.js declares: uniform float groundLift;
// ---------------------------------------------------------------- cross-engine parity rules (shared with VfxStage.luau / selftests)
// which cell of a sheet a mesh layer shows now (VfxStage's sheetFrame, the same rule: kit/selftest/vfx/dissolve/run.py runs
// both texts on one sweep). OneShot: the cells over the layer's life u, or over "over": [u0, u1] of it; else at fps
function sheetFrame(fb, u, age, frames, start) {
  if (fb.mode === "OneShot") {
    let uu = u;
    if (Array.isArray(fb.over)) {
      const u0 = typeof fb.over[0] === "number" ? fb.over[0] : 0, u1 = typeof fb.over[1] === "number" ? fb.over[1] : 1;
      uu = Math.min(1, Math.max(0, (u - u0) / Math.max(u1 - u0, 1e-4)));
    }
    return Math.min(Math.floor(uu * frames), frames - 1);
  }
  return (Math.floor(age * (fb.fps || 24)) + start) % frames;
}
// (end of sheetFrame)

// A LENS FLARE's pictures for a light at (lx, ly) of the screen (0,0 top left): a glow on the light, a level streak
// through it, ghosts on the line from the light through the middle (VfxStage.luau `flareMarks`: the same rule;
// kit/vfx/flare.py `marks`; kit/selftest/vfx/flare/run.py parity runs all three). Sizes: shares of the screen's HEIGHT
const FLARE_K = [0.35, 0.62, 0.9, 1.25, 1.6, 1.85, 2.1, 2.4];
const FLARE_S = [0.22, 0.4, 0.16, 0.6, 0.3, 0.9, 0.25, 0.5];
const FLARE_A = [0.5, 0.35, 0.6, 0.25, 0.4, 0.18, 0.45, 0.2];
function flareMarks(lx, ly, aspect, f) {
  const size = typeof f.size === "number" ? f.size : 0.18;
  const n = Math.max(0, Math.min(8, Math.floor(typeof f.ghosts === "number" ? f.ghosts : 5)));
  const streak = typeof f.streak === "number" ? f.streak : 0;
  const squeeze = Math.max(1, Math.min(3, typeof f.squeeze === "number" ? f.squeeze : 1));
  const d = Math.max(Math.abs(lx - 0.5), Math.abs(ly - 0.5)) * 2;
  const vis = d <= 1 ? 1 : d >= 1.3 ? 0 : 1 - (d - 1) / 0.3;
  const out = [];
  if (vis <= 0) return out;
  out.push({ kind: 1, i: 0, x: lx, y: ly, w: size, h: size, a: vis, c: 0 });
  if (streak > 0) out.push({ kind: 2, i: 0, x: lx, y: ly, w: streak * aspect, h: size * 0.35, a: vis * 0.9, c: 0 });
  for (let i = 1; i <= n; i++) {
    const s = size * FLARE_S[i - 1];
    out.push({ kind: 3, i, x: lx + (0.5 - lx) * FLARE_K[i - 1], y: ly + (0.5 - ly) * FLARE_K[i - 1], w: s * squeeze, h: s, a: vis * FLARE_A[i - 1], c: i / n });
  }
  return out;
}
// (end of flareMarks)

// A PIECE THAT COMES TO REST: one step of a fracture piece's flight when its debris layer says "rest" (VfxStage.luau
// `debrisStep`: the same arithmetic; kit/vfx/settle.py `step` is the rule; kit/selftest/vfx/settle/run.py parity runs
// all three). s = [x, y, z, vx, vy, vz, tilt, yaw, tilt speed, yaw speed, at rest 0 / 1]
function debrisStep(s, dt, g, floor, hy, hw) {
  let [x, y, z, vx, vy, vz, tilt, yaw, wt, wy, rest] = s;
  if (rest === 1) return s;
  vy = vy - g * dt;
  x = x + vx * dt;
  y = y + vy * dt;
  z = z + vz * dt;
  tilt = tilt + wt * dt;
  yaw = yaw + wy * dt;
  const h = Math.abs(Math.cos(tilt)) * hy + Math.abs(Math.sin(tilt)) * hw;
  if (y <= floor + h) {
    y = floor + h;
    if (vy < 0) {
      if (-vy > g * dt * 2) { vy = -vy * 0.3; vx = vx * 0.6; vz = vz * 0.6; wt = wt * 0.5; wy = wy * 0.6; }
      else vy = 0;
    }
    if (vy === 0) {
      const k = Math.max(0, 1 - 6 * dt);
      vx = vx * k; vz = vz * k; wy = wy * k; wt = 0;
      const target = Math.floor(tilt / Math.PI + 0.5) * Math.PI;
      tilt = tilt + (target - tilt) * Math.min(1, 10 * dt);
      y = floor + Math.abs(Math.cos(tilt)) * hy + Math.abs(Math.sin(tilt)) * hw;
      if (Math.sqrt(vx * vx + vz * vz) < g * 0.004 && Math.abs(target - tilt) < 0.01) { rest = 1; tilt = target; vx = 0; vz = 0; wy = 0; y = floor + hy; }
    }
  }
  return [x, y, z, vx, vy, vz, tilt, yaw, wt, wy, rest];
}
// (end of debrisStep)

// PIECES THAT MEET (VfxStage.luau `debrisMeet`: the same arithmetic; kit/vfx/settle.py `meet` is the rule)
const DEBRIS_SKIN = 0.02, DEBRIS_PART = 8, DEBRIS_NUDGE = 0.001, DEBRIS_HITCH = 1 / 30;
function debrisLying(s, shape, turn) {
  const flip = Math.floor(s[6] / Math.PI + 0.5) % 2 !== 0, c = Math.cos(s[7] + turn), n = Math.sin(s[7] + turn), out = new Array(shape.length);
  for (let k = 0; k < shape.length; k += 2) {
    const px = shape[k]; let pz = shape[k + 1];
    if (flip) pz = -pz;
    out[k] = s[0] + px * c + pz * n; out[k + 1] = s[2] - px * n + pz * c;
  }
  return out;
}
function debrisWithin(poly, x, z) {
  let pos = false, neg = false; const n = poly.length;
  for (let k = 0; k < n; k += 2) {
    const ax = poly[k], az = poly[k + 1], bx = poly[(k + 2) % n], bz = poly[(k + 3) % n];
    const cr = (bx - ax) * (z - az) - (bz - az) * (x - ax);
    if (cr > 0) pos = true; else if (cr < 0) neg = true;
  }
  return !(pos && neg);
}
function debrisApart(a, b) {
  let best = Infinity, bx = 0, bz = 0;
  for (const poly of [a, b]) {
    const n = poly.length;
    for (let k = 0; k < n; k += 2) {
      const ex = poly[(k + 2) % n] - poly[k], ez = poly[(k + 3) % n] - poly[k + 1], ln = Math.sqrt(ex * ex + ez * ez);
      if (ln < 1e-9) continue;
      const nx = ez / ln, nz = -ex / ln;
      let a0 = Infinity, a1 = -Infinity, b0 = Infinity, b1 = -Infinity;
      for (let q = 0; q < a.length; q += 2) { const d = a[q] * nx + a[q + 1] * nz; a0 = Math.min(a0, d); a1 = Math.max(a1, d); }
      for (let q = 0; q < b.length; q += 2) { const d = b[q] * nx + b[q + 1] * nz; b0 = Math.min(b0, d); b1 = Math.max(b1, d); }
      const o = Math.min(a1, b1) - Math.max(a0, b0);
      if (o <= 0) return [0, 0, 0];
      if (o < best - 1e-9) { best = o; if (a0 + a1 < b0 + b1) { bx = -nx; bz = -nz; } else { bx = nx; bz = nz; } }
    }
  }
  return best === Infinity ? [0, 0, 0] : [best, bx, bz];
}
function debrisMeet(states, shapes, H, W, A, dt, g, base, turn, unit) {
  const n = states.length, S = states.map((s) => s.slice()), mvx = S.map(() => 0), mvz = S.map(() => 0), skin = DEBRIS_SKIN * unit, pushMost = DEBRIS_PART * unit * Math.min(dt, DEBRIS_HITCH);
  let overlapped = false;
  const lies = S.map((s) => Math.abs(s[6] - Math.floor(s[6] / Math.PI + 0.5) * Math.PI) < 0.01);
  const half = S.map((s, i) => Math.abs(Math.cos(s[6])) * H[i] + Math.abs(Math.sin(s[6])) * W[i]), poly = S.map((s, i) => debrisLying(s, shapes[i], turn));
  const reach = shapes.map((sh) => { let r = 0; for (let k = 0; k < sh.length; k += 2) r = Math.max(r, sh[k] * sh[k] + sh[k + 1] * sh[k + 1]); return Math.sqrt(r); });
  const order = S.map((_, i) => i), floor = S.map(() => base), down = S.map(() => false), pushed = S.map(() => false);
  for (let a = 1; a < n; a++) {
    const k = order[a]; let b = a - 1;
    while (b >= 0 && S[order[b]][1] > S[k][1]) { order[b + 1] = order[b]; b--; }
    order[b + 1] = k;
  }
  for (let a = 0; a < n; a++) {
    const i = order[a], bottom = S[i][1] - half[i], fell = Math.max(0, -S[i][4] * dt);
    for (let b = 0; b < a; b++) {
      const j = order[b], top = S[j][1] + half[j];
      if (down[j] && lies[j] && top > floor[i] && top <= bottom + fell + 1e-6 && debrisWithin(poly[j], S[i][0], S[i][2])) floor[i] = top;
    }
    down[i] = S[i][4] === 0 && bottom <= floor[i] + 1e-6;
    if (S[i][10] === 1 && Math.abs(bottom - floor[i]) > 1e-6) S[i][10] = 0;
  }
  for (let i = 0; i < n; i++) for (let j = i + 1; j < n; j++) {
    if (!(down[i] && down[j])) continue;
    if (Math.min(S[i][1] + half[i], S[j][1] + half[j]) - Math.max(S[i][1] - half[i], S[j][1] - half[j]) <= 1e-4) continue;
    const dx = S[i][0] - S[j][0], dz = S[i][2] - S[j][2];
    if (dx * dx + dz * dz >= (reach[i] + reach[j]) * (reach[i] + reach[j])) continue;
    const [deep, nx, nz] = debrisApart(poly[i], poly[j]);
    if (deep <= skin + 1e-9) continue;
    overlapped = true;
    const m = Math.min(deep - skin / 2, pushMost), wi = A[j] / (A[i] + A[j]), mi = m * wi, mj = m * (1 - wi);
    mvx[i] += nx * mi; mvz[i] += nz * mi; mvx[j] -= nx * mj; mvz[j] -= nz * mj;
  }
  for (let i = 0; i < n; i++) {
    const d = Math.sqrt(mvx[i] * mvx[i] + mvz[i] * mvz[i]);
    if (d > DEBRIS_NUDGE * unit) { const k = Math.min(1, pushMost / d); S[i][0] += mvx[i] * k; S[i][2] += mvz[i] * k; pushed[i] = true; S[i][10] = 0; }
  }
  return [S.map((s, i) => { const o = debrisStep(s, dt, g, floor[i], H[i], W[i]); if (pushed[i]) o[10] = 0; return o; }), floor, overlapped];
}
// (end of debrisMeet)

function debrisStart(pc, thick, scale, push) {
  const xs = pc.points.map((q) => q[0]), zs = pc.points.map((q) => q[1]);
  const ox = (Math.min(...xs) + Math.max(...xs)) / 2, oz = (Math.min(...zs) + Math.max(...zs)) / 2, k = scale * push;
  const shape = []; for (const q of pc.points) shape.push((q[0] - ox) * scale, (q[1] - oz) * scale);
  return [[(pc.centre[0] + ox) * scale, thick * scale / 2, (pc.centre[1] + oz) * scale, pc.vel[0] * k, pc.vel[1] * k, pc.vel[2] * k, 0, 0, pc.spin[0] * push, pc.spin[1] * push, 0],
    thick * scale / 2, Math.max(Math.max(...zs) - Math.min(...zs), 0.05) * scale / 2, shape];
}
// (end of debrisStart)

function frameYaw(q) { return new THREE.Euler().setFromQuaternion(q, "YXZ").y; }
// (end of frameYaw)

function fieldAt(elements, x, y, z) {
  let vx = 0, vy = 0, vz = 0;
  for (const e of elements) {
    const kind = e.kind;
    if (kind === "wind") {
      const d = e.dir, n = Math.sqrt(d[0] * d[0] + d[1] * d[1] + d[2] * d[2]);
      if (n > 1e-9) { const s = e.speed / n; vx = vx + d[0] * s; vy = vy + d[1] * s; vz = vz + d[2] * s; }
    } else if (kind === "vortex") {
      const a = e.at, ax = Array.isArray(e.axis) && e.axis.length === 3 ? e.axis : [0, 1, 0], n = Math.sqrt(ax[0] * ax[0] + ax[1] * ax[1] + ax[2] * ax[2]), rad = e.radius;
      if (n > 1e-9 && rad > 1e-9) {
        const nx = ax[0] / n, ny = ax[1] / n, nz = ax[2] / n, rx = x - a[0], ry = y - a[1], rz = z - a[2];
        const h = rx * nx + ry * ny + rz * nz, px = rx - h * nx, py = ry - h * ny, pz = rz - h * nz;
        const d = Math.sqrt(px * px + py * py + pz * pz);
        const lift = (e.lift || 0) * Math.exp(-((d / (2 * rad)) * (d / (2 * rad))));
        vx = vx + nx * lift; vy = vy + ny * lift; vz = vz + nz * lift;
        if (d > 1e-9) {
          const f = (d / rad) * Math.exp(1 - d / rad), ux = px / d, uy = py / d, uz = pz / d, turn = e.speed * f, pull = (e.pull || 0) * f;
          vx = vx + (ny * uz - nz * uy) * turn - ux * pull;
          vy = vy + (nz * ux - nx * uz) * turn - uy * pull;
          vz = vz + (nx * uy - ny * ux) * turn - uz * pull;
        }
      }
    } else if (kind === "point") {
      const a = e.at, rx = x - a[0], ry = y - a[1], rz = z - a[2], d = Math.sqrt(rx * rx + ry * ry + rz * rz), rad = e.radius;
      if (d > 1e-9 && rad > 1e-9) { const core = d / (0.25 * rad), s = e.speed * Math.exp(-((d / rad) * (d / rad))) * (1 - Math.exp(-(core * core))) / d; vx = vx + rx * s; vy = vy + ry * s; vz = vz + rz * s; }
    } else if (kind === "path") {
      const pts = e.points; let best = -1, cx = 0, cy = 0, cz = 0, tx = 0, ty = 0, tz = 0;
      for (let i = 0; i < pts.length - 1; i++) {
        const p0 = pts[i], p1 = pts[i + 1], sx = p1[0] - p0[0], sy = p1[1] - p0[1], sz = p1[2] - p0[2], ln = Math.sqrt(sx * sx + sy * sy + sz * sz);
        if (ln > 1e-9) {
          let u = ((x - p0[0]) * sx + (y - p0[1]) * sy + (z - p0[2]) * sz) / (ln * ln); u = Math.max(0, Math.min(1, u));
          const qx = p0[0] + sx * u, qy = p0[1] + sy * u, qz = p0[2] + sz * u, dd = (x - qx) * (x - qx) + (y - qy) * (y - qy) + (z - qz) * (z - qz);
          if (best < 0 || dd < best) { best = dd; cx = qx; cy = qy; cz = qz; tx = sx / ln; ty = sy / ln; tz = sz / ln; }
        }
      }
      const rad = e.radius;
      if (best >= 0 && rad > 1e-9) {
        const w = Math.exp(-(best / (rad * rad))), along = e.speed * w, pull = (e.pull || 0) / rad * w;
        vx = vx + tx * along + (cx - x) * pull; vy = vy + ty * along + (cy - y) * pull; vz = vz + tz * along + (cz - z) * pull;
      }
    }
  }
  return [vx, vy, vz];
}
// (end of fieldAt)

function cloudPull(d, v, w, dt) {
  return (v - w * w * d * dt) / (1 + 2 * w * dt + w * w * dt * dt);
}
// (end of cloudPull)

function forcedScale(dist, f) {
  const ref = f.ref, keep = typeof f.keep === "number" ? f.keep : 1, lo = typeof f.min === "number" ? f.min : 0.25, hi = typeof f.max === "number" ? f.max : 4;
  if (typeof ref !== "number" || !(ref > 1e-6)) return 1;
  const s = Math.pow(Math.max(dist, 1e-3) / ref, keep);
  return Math.max(lo, Math.min(hi, s));
}
// (end of forcedScale)

function rockRingMul32(a, b) { const lo = b % 65536, hi = (b - lo) / 65536; return ((a * hi) % 4294967296 * 65536 + a * lo) % 4294967296; }
function rockRingHash(i, k, seed) {
  let x = (i * 73856093 + k * 19349663 + seed * 83492791) % 4294967296;
  x = (x ^ (x >>> 16)) >>> 0; x = rockRingMul32(x, 0x45d9f3b);
  x = (x ^ (x >>> 16)) >>> 0; x = rockRingMul32(x, 0x45d9f3b);
  x = (x ^ (x >>> 16)) >>> 0;
  return x / 4294967296;
}
function rockRingPlan(radius, seed, count) {
  const n = (typeof count === "number" && count === count) ? Math.min(Math.max(Math.floor(count), 0), 32) : Math.min(Math.max(Math.floor(radius * 1.2 + 0.5), 6), 18);
  const out = [];
  for (let i = 1; i <= n; i++) {
    const h = (k) => rockRingHash(i, k, seed), size = radius * (0.2 + 0.18 * h(3));
    out.push({ angle: (i - 0.5 + 0.6 * (h(1) - 0.5)) / n * 2 * Math.PI, distance: radius * (0.92 + 0.2 * h(2)),
      size: [size * (0.8 + 0.5 * h(4)), size * (0.55 + 0.55 * h(5)), size * (0.7 + 0.5 * h(6))], tilt: (20 + 25 * h(7)) * Math.PI / 180, yaw: 2 * Math.PI * h(8) });
  }
  return out;
}
function rockRingRise(t, life) {
  if (t <= 0 || life <= 0 || t >= life) return 0;
  const up = Math.min(1, t / 0.08), s = 1.70158, u = up - 1, burst = 1 + (s + 1) * u * u * u + s * u * u, from = life * 0.75;
  return t <= from ? burst : burst * (1 - (t - from) / (life - from));
}
function rockRingFade(t, life) { if (life <= 0 || t >= life) return 1; const from = life * 0.75; return t <= from ? 0 : (t - from) / (life - from); }
// crater: the game carves terrain (VfxStage builders.crater) and restores it after `life`
class CraterLayer extends CraterLayerBase {
  constructor(player, el) {
    super(player, el, true);
    if (player.partFloor) { this.buildRing(player, el); return; }
    this.buildHole(player);
  }
}

function bounceBurst(s, land, used) {
  if (!s || typeof land !== "number" || land !== land) return 0;
  const min = s.min == null ? 4 : s.min, maxB = s.max == null ? 24 : s.max;
  if (land < min || used >= maxB) return 0;
  const count = s.count == null ? 4 : s.count, k = Math.max(0, Math.min(1, land / Math.max(min * 3, 1e-3)));
  return Math.max(1, Math.min(count, Math.floor(count * k + 0.5)));
}
class SwarmLayer extends SwarmLayerBase {}

class DebrisLayer extends DebrisLayerBase {
  stepRest(live, dt, g) {
    const met = debrisMeet(live.map((c) => c.st), live.map((c) => c.shape), live.map((c) => c.hy), live.map((c) => c.hw), live.map((c) => c.area), dt, g, live[0].floor, live[0].yaw0, this.p.scale); const got = met[0];
    const same = !met[2] && live.every((c, i) => got[i][10] === 1 && got[i].every((v, k) => v === c.st[k])); live.forEach((c, i) => { c.st = got[i]; }); if (dt * DEBRIS_PART > DEBRIS_NUDGE) this.stillAt = same ? live.length : null;
  }
}

class FovLayer { constructor(player, el) { this.p = player; this.el = el; } update(t) { const el = this.el, at = el.at || 0, life = Math.max(el.life || 1, 1e-3), u = (t - at) / life; if (t >= at && u <= 1) this.p.feel.fov += numAt(el.delta, u, 0) * this.p.falloff(el.radius); return 0; } dispose() {} }

// ---------------------------------------------------------------- meshes: strict parity guards, POV helpers, OBJ shell loader
function gridAlpha(p, u, v) {
  const ss = (a, b, x) => { const t = Math.min(1, Math.max(0, (x - a) / Math.max(b - a, 1e-6))); return t * t * (3 - 2 * t); };
  let a = 1;
  if (p.fadeIn) a *= ss(0, p.fadeIn, v);
  if (p.fadeOut) a *= 1 - ss(1 - p.fadeOut, 1, v);
  if (p.fadeSides) a *= Math.pow(Math.max(Math.sin(Math.PI * u), 0), p.fadeSides);
  return a;
}
function fadeGeo(g, p, strictParity = true) {
  // Roblox ignores EditableMesh per-vertex alpha; suppress fadeIn/fadeOut/fadeSides under strictParity
  if (strictParity || !(p.fadeIn || p.fadeOut || p.fadeSides) || !g.userData.uvg) return;
  const uvg = g.userData.uvg, col = [];
  for (let k = 0; k < uvg.length; k += 2) col.push(1, 1, 1, gridAlpha(p, uvg[k], uvg[k + 1]));
  g.setAttribute("color", new THREE.Float32BufferAttribute(col, 4));
}
// a crown of sharp blades (full procedural SHAPES live in ./pov.js; seq/piece kept inline for parity tests)
const SHAPES = {
  ...BASE_SHAPES,
  seq: (p) => { const d = p.data; if (!d || !d.frames || !d.frames.length) return gridGeo(1, 1, (u, v) => [(u - 0.5) * 0.01, (v - 0.5) * 0.01, 0]); const f0 = d.frames[0], w = d.cols + 1;
    const strips = typeof d.strips === "number" && d.strips > 1 ? Math.floor(d.strips) : 1, per = w * (d.rows + 1) * 3, gs = [];
    for (let s = 0; s < strips; s++) gs.push(gridGeo(d.cols, d.rows, (u, v) => { const k = s * per + (Math.round(v * d.rows) * w + Math.round(u * d.cols)) * 3; return [f0[k], f0[k + 1], f0[k + 2]]; }));
    return gs.length === 1 ? gs[0] : mergeGeo(gs); },
  piece: (p) => { const pts = p.points || [[-0.5, -0.5], [0.5, -0.5], [0.5, 0.5], [-0.5, 0.5]], n = pts.length, h = p.height == null ? 0.5 : p.height;
    const c = p.centre || [0, 0], sl = p.slab || [1, 1];
    const at = (u, v) => { const q = pts[Math.floor(u * n + 0.5) % n], row = Math.floor(v * 3 + 0.5), mid = row === 0 || row === 3; return [mid ? 0 : q[0], row >= 2 ? h / 2 : -h / 2, mid ? 0 : q[1]]; };
    return gridGeo(n, 3, at, (u, v) => { const q = at(u, v); return [0.5 + (c[0] + q[0]) / sl[0], 0.5 + (c[1] + q[2]) / sl[1]]; }); },
  rock: (p) => BASE_SHAPES.rock(p),
};

export function povEdgeFade(ndotv, edgeFade) {
  if (typeof edgeFade !== "number" || !(edgeFade > 0)) return 1;
  const hi = Math.max(0.021, Math.min(1, edgeFade));
  const t = Math.min(1, Math.max(0, (Math.abs(ndotv) - 0.02) / Math.max(hi - 0.02, 1e-6)));
  return t * t * (3 - 2 * t);
}
// Static pre-baked shell OBJ loader (matches kit/vfx/shell_library.py Wavefront OBJ output):
export function parseShellObj(raw) {
  const text = typeof raw === "string" ? raw : (raw && typeof raw === "object" ? (raw.obj || raw.text || "") : "");
  if (typeof text !== "string" || !text.trim()) return null;
  const v = [], vt = [], vn = [], pos = [], uv = [], nrm = [];
  let hasAllVn = true;
  for (const rawLine of text.split(/\r?\n/)) {
    const s = rawLine.trim();
    if (!s || s.startsWith("#")) continue;
    const parts = s.split(/\s+/);
    const tag = parts[0];
    if (tag === "v" && parts.length >= 4) {
      v.push([parseFloat(parts[1]), parseFloat(parts[2]), parseFloat(parts[3])]);
    } else if (tag === "vt" && parts.length >= 3) {
      vt.push([parseFloat(parts[1]), parseFloat(parts[2])]);
    } else if (tag === "vn" && parts.length >= 4) {
      vn.push([parseFloat(parts[1]), parseFloat(parts[2]), parseFloat(parts[3])]);
    } else if (tag === "f" && parts.length >= 4) {
      const face = [];
      for (let k = 1; k < parts.length; k++) {
        const tok = parts[k].split("/");
        let vi = parseInt(tok[0], 10);
        if (!Number.isFinite(vi)) continue;
        vi = vi < 0 ? v.length + vi : vi - 1;
        let ti = tok.length > 1 && tok[1] !== "" ? parseInt(tok[1], 10) : NaN;
        if (Number.isFinite(ti)) ti = ti < 0 ? vt.length + ti : ti - 1;
        let ni = tok.length > 2 && tok[2] !== "" ? parseInt(tok[2], 10) : NaN;
        if (Number.isFinite(ni)) ni = ni < 0 ? vn.length + ni : ni - 1;
        face.push([vi, Number.isFinite(ti) ? ti : -1, Number.isFinite(ni) ? ni : -1]);
      }
      for (let k = 1; k + 1 < face.length; k++) {
        for (const [vi, ti, ni] of [face[0], face[k], face[k + 1]]) {
          const pt = v[vi];
          if (!pt) continue;
          pos.push(pt[0], pt[1], pt[2]);
          const t = ti >= 0 && vt[ti] ? vt[ti] : [0, 0];
          uv.push(t[0], t[1]);
          const n = ni >= 0 && vn[ni] ? vn[ni] : null;
          if (n) nrm.push(n[0], n[1], n[2]); else hasAllVn = false;
        }
      }
    }
  }
  if (!pos.length) return null;
  const g = new THREE.BufferGeometry();
  g.setAttribute("position", new THREE.Float32BufferAttribute(pos, 3));
  g.setAttribute("uv", new THREE.Float32BufferAttribute(uv, 2));
  if (hasAllVn && nrm.length === pos.length) {
    g.setAttribute("normal", new THREE.Float32BufferAttribute(nrm, 3));
  } else {
    g.computeVertexNormals();
  }
  return g;
}
let TOON_RAMP = null;
function toonRamp() { if (!TOON_RAMP) { const d = new Uint8Array([70, 70, 70, 255, 160, 160, 160, 255, 255, 255, 255, 255]); TOON_RAMP = new THREE.DataTexture(d, 3, 1, THREE.RGBAFormat); TOON_RAMP.minFilter = TOON_RAMP.magFilter = THREE.NearestFilter; TOON_RAMP.needsUpdate = true; } return TOON_RAMP; }

// Smooth welded vertex normals across coincident vertex positions (eps = 1e-4) WITHOUT touching UVs or seam splits.
// Detects exact reversed-winding twin triangles on double-sided shells (e.g. shell_library.py OBJ exports) so front
// and back surfaces weld independently without cancelling each other out — smooth across curved chrome, porcelain,
// brass rings, aurora curtains, glass bells, and sharp cone tips.
export function smoothShellNormals(geo, eps = 1e-4) {
  if (!geo || !geo.attributes || !geo.attributes.position) return geo;
  const posAttr = geo.attributes.position;
  const pos = posAttr.array;
  const vCount = posAttr.count;
  if (vCount < 3) return geo;
  const idxAttr = geo.index;
  const idx = idxAttr ? idxAttr.array : null;
  const triCount = idx ? Math.floor(idx.count / 3) : Math.floor(vCount / 3);
  if (triCount < 1) return geo;

  const inv = 1 / Math.max(eps, 1e-7);
  const keys = new Array(vCount);
  const frontBuckets = new Map();
  const backBuckets = new Map();
  for (let i = 0; i < vCount; i++) {
    const o = i * 3;
    const k = `${Math.round(pos[o] * inv)},${Math.round(pos[o + 1] * inv)},${Math.round(pos[o + 2] * inv)}`;
    keys[i] = k;
    if (!frontBuckets.has(k)) frontBuckets.set(k, [0, 0, 0]);
    if (!backBuckets.has(k)) backBuckets.set(k, [0, 0, 0]);
  }

  // Classify double-sided twin triangles (identical unordered vertex position triple with opposite winding)
  const seenTri = new Map();
  const vertSide = new Int8Array(vCount);
  const faceUnit = new Float32Array(vCount * 3);
  for (let t = 0; t < triCount; t++) {
    const a = idx ? idx[t * 3] : t * 3;
    const b = idx ? idx[t * 3 + 1] : t * 3 + 1;
    const c = idx ? idx[t * 3 + 2] : t * 3 + 2;
    const ao = a * 3, bo = b * 3, co = c * 3;
    const abx = pos[bo] - pos[ao], aby = pos[bo + 1] - pos[ao + 1], abz = pos[bo + 2] - pos[ao + 2];
    const acx = pos[co] - pos[ao], acy = pos[co + 1] - pos[ao + 1], acz = pos[co + 2] - pos[ao + 2];
    const nx = aby * acz - abz * acy;
    const ny = abz * acx - abx * acz;
    const nz = abx * acy - aby * acx;
    const lenSq = nx * nx + ny * ny + nz * nz;
    if (lenSq < 1e-24) continue;
    const invLen = 1 / Math.sqrt(lenSq);
    const ux = nx * invLen, uy = ny * invLen, uz = nz * invLen;

    let k0 = keys[a], k1 = keys[b], k2 = keys[c];
    if (k0 > k1) { const tmp = k0; k0 = k1; k1 = tmp; }
    if (k1 > k2) { const tmp = k1; k1 = k2; k2 = tmp; }
    if (k0 > k1) { const tmp = k0; k0 = k1; k1 = tmp; }
    const triKey = `${k0}|${k1}|${k2}`;
    let side = 1;
    const prevN = seenTri.get(triKey);
    if (prevN) {
      if (prevN[0] * ux + prevN[1] * uy + prevN[2] * uz < 0) side = -1;
    } else {
      seenTri.set(triKey, [ux, uy, uz]);
    }
    const target = side === 1 ? frontBuckets : backBuckets;
    for (const vi of [a, b, c]) {
      const acc = target.get(keys[vi]);
      acc[0] += nx; acc[1] += ny; acc[2] += nz;
      vertSide[vi] = side;
      const vo = vi * 3;
      faceUnit[vo] = ux; faceUnit[vo + 1] = uy; faceUnit[vo + 2] = uz;
    }
  }

  const out = new Float32Array(vCount * 3);
  for (let i = 0; i < vCount; i++) {
    const o = i * 3;
    const acc = (vertSide[i] === -1 ? backBuckets : frontBuckets).get(keys[i]);
    const len = acc ? Math.hypot(acc[0], acc[1], acc[2]) : 0;
    if (len > 1e-12) {
      out[o] = acc[0] / len; out[o + 1] = acc[1] / len; out[o + 2] = acc[2] / len;
    } else {
      const fl = Math.hypot(faceUnit[o], faceUnit[o + 1], faceUnit[o + 2]);
      if (fl > 1e-12) {
        out[o] = faceUnit[o] / fl; out[o + 1] = faceUnit[o + 1] / fl; out[o + 2] = faceUnit[o + 2] / fl;
      } else {
        out[o] = 0; out[o + 1] = 1; out[o + 2] = 0;
      }
    }
  }
  geo.setAttribute("normal", new THREE.Float32BufferAttribute(out, 3));
  return geo;
}

class MeshLayer {
  constructor(player, el) {
    this.p = player; this.el = el;
    const shape = el.shape || "ring";
    const isLinks = shape === "links";
    const params = (shape === "seq" || isLinks) ? Object.assign({}, el.params, { data: (player.bundle.seq || {})[(el.params || {}).seq] }) : (el.params || {});
    const shellEntry = el.shell && player.bundle && player.bundle.shells ? player.bundle.shells[el.shell] : null;
    const shellGeo = shellEntry ? parseShellObj(shellEntry) : null;
    const geo = shellGeo || (isLinks ? new THREE.TorusGeometry(0.42, 0.14, 8, 16) : (SHAPES[shape] || SHAPES.ring)(params));
    fadeGeo(geo, params, player.strictParity);
    if (!shellGeo && shape === "seq" && params.data && params.data.frames.length > 1) this.seq = params;
    if (isLinks) {
      this.linksParams = params;
      this.linksData = params.data && Array.isArray(params.data.frames) && params.data.frames.length ? params.data : null;
      const firstPts = this.linksData ? extractSpinePoints(this.linksData.frames[0]) : [];
      const defaultCount = Math.max(2, Math.min(64, firstPts.length > 1 ? firstPts.length - 1 : 24));
      this.linksCount = typeof params.count === "number" ? Math.max(1, Math.min(128, Math.round(params.count))) : defaultCount;
    }
    geo.computeBoundingBox(); const bb = geo.boundingBox; this.native = new THREE.Vector3().subVectors(bb.max, bb.min); this.center = new THREE.Vector3().addVectors(bb.max, bb.min).multiplyScalar(0.5);
    if (!shellGeo && !isLinks && (SHAPES[shape] === SHAPES.Ball || SHAPES[shape] === SHAPES.Block || SHAPES[shape] === SHAPES.Cylinder)) this.native.set(1, 1, 1);
    const mat = el.material || "Neon";
    let tex = player.bundle.blockout ? null : texture(player.bundle, el.texture);
    const wrapMode = el.flipbook && !el.uvScroll ? THREE.ClampToEdgeWrapping : THREE.RepeatWrapping;
    if (tex && (el.uvScroll || el.flipbook)) {
      tex = loadTex(player.bundle.textures[el.texture].url); tex.colorSpace = THREE.SRGBColorSpace;
      tex.wrapS = tex.wrapT = wrapMode;
      tex.premultiplyAlpha = false;
      if (el.flipbook) {
        const n = { "2x2": 2, "4x4": 4, "8x8": 8 }[el.flipbook.layout || "4x4"] || 4;
        tex.repeat.set(1 / n, 1 / n);
        tex.generateMipmaps = false;
        tex.minFilter = THREE.LinearFilter;
        tex.magFilter = THREE.LinearFilter;
      }
    }
    this.solid = mat === "Glass" || mat === "SmoothPlastic" || mat === "Metal" || mat === "Fabric" || !!el.toon;
    // PBR companion normalMap & roughnessMap auto-binding (linear data space)
    let normalMap = null, roughnessMap = null;
    if (this.solid && !el.toon && !player.bundle.blockout && player.bundle && player.bundle.textures) {
      const texDict = player.bundle.textures;
      const baseEntry = el.texture ? texDict[el.texture] : null;
      const normUrl = (el.normalTexture && texDict[el.normalTexture] && texDict[el.normalTexture].url) || (baseEntry && baseEntry.normalUrl) || null;
      const roughUrl = (el.roughnessTexture && texDict[el.roughnessTexture] && texDict[el.roughnessTexture].url) || (baseEntry && baseEntry.roughnessUrl) || null;
      const prepDataTex = (url) => {
        const t = loadTex(url);
        t.colorSpace = THREE.NoColorSpace;
        t.wrapS = t.wrapT = wrapMode;
        t.premultiplyAlpha = false;
        if (el.flipbook) {
          const n = { "2x2": 2, "4x4": 4, "8x8": 8 }[el.flipbook.layout || "4x4"] || 4;
          t.repeat.set(1 / n, 1 / n);
          t.generateMipmaps = false;
          t.minFilter = THREE.LinearFilter;
          t.magFilter = THREE.LinearFilter;
        }
        return t;
      };
      if (normUrl) normalMap = prepDataTex(normUrl);
      if (roughUrl) roughnessMap = prepDataTex(roughUrl);
    }
    this.normalMap = normalMap;
    this.roughnessMap = roughnessMap;
    const smoothShape = shape === "seq" || isLinks || shape === "flame" || shape === "tongue" || shape === "sphere" || shape === "dome" || shape === "torus";
    const flatShading = el.smooth === false ? true : (el.smooth === true ? false : !smoothShape);
    this.flatShading = flatShading;
    if (!flatShading) smoothShellNormals(geo);
    // Roblox Future rendering never GPU additive-blends MeshParts: under strictParity, use NormalBlending + linear emissive boost into Bloom
    const useAdditive = !player.strictParity && (mat === "Neon" || mat === "ForceField") && el.surface == null;
    this.parityEmissive = !this.solid && player.strictParity && (mat === "Neon" || mat === "ForceField") && el.surface == null;
    const isClothSeq = shape === "seq" && (mat === "SmoothPlastic" || mat === "Fabric") && !(el.reflectance > 0.25);
    const isMetallic = mat === "Metal" || (this.solid && el.reflectance > 0.35);
    const stdMetal = isMetallic ? Math.min(0.85, el.reflectance > 0 ? el.reflectance : 0.78) : (el.reflectance > 0 ? Math.min(0.85, el.reflectance) : (isClothSeq ? 0.02 : 0.04));
    const stdRough = el.roughness != null ? (isMetallic ? Math.max(0.18, el.roughness) : el.roughness) : (isMetallic ? 0.32 : (isClothSeq ? 0.78 : (el.reflectance > 0 ? 0.22 : 0.62)));
    const stdEnvI = isMetallic ? 1.35 : (el.reflectance > 0 ? 1.0 : (isClothSeq ? 0.35 : 0.45));
    const tipFade = typeof el.tipFade === "number" && el.tipFade > 0 ? Math.min(1, el.tipFade) : 0;
    const rootFade = typeof el.rootFade === "number" && el.rootFade > 0 ? Math.min(1, el.rootFade) : 0;
    const fresnelFade = typeof el.fresnelFade === "number" && el.fresnelFade > 0 ? Math.min(1, el.fresnelFade) : 0;
    const hasGradFade = tipFade > 0 || rootFade > 0 || fresnelFade > 0;
    this.hasGradFade = hasGradFade;
    const hasSurfaceAlpha = el.surface != null && el.texture != null;
    this.hasSurfaceAlpha = hasSurfaceAlpha;
    this.mat = el.toon
      ? new THREE.MeshToonMaterial({ map: tex, transparent: true, depthWrite: !(hasGradFade || hasSurfaceAlpha), side: THREE.DoubleSide, color: 0xffffff, gradientMap: toonRamp(), emissive: 0x000000 })
      : mat === "Glass"
      ? new THREE.MeshStandardMaterial({ map: tex, normalMap, normalScale: normalMap ? new THREE.Vector2(0.85, 0.85) : undefined, roughnessMap, transparent: true, depthWrite: false, side: THREE.DoubleSide, color: 0xffffff, metalness: el.reflectance > 0 ? Math.min(0.85, el.reflectance) : 0.05, roughness: el.roughness == null ? 0.06 : el.roughness, envMap: player.envMap(), envMapIntensity: 0.9, flatShading, emissive: 0x000000 })
      : this.solid
      ? new THREE.MeshStandardMaterial({ map: tex, normalMap, normalScale: normalMap ? new THREE.Vector2(0.85, 0.85) : undefined, roughnessMap, transparent: true, depthWrite: !(hasGradFade || hasSurfaceAlpha), side: THREE.DoubleSide, color: 0xffffff, metalness: stdMetal, roughness: stdRough, envMap: player.envMap(), envMapIntensity: stdEnvI, flatShading, emissive: 0x000000 })
      : new THREE.MeshBasicMaterial({ map: tex, transparent: true, depthWrite: false, side: THREE.DoubleSide, color: 0xffffff, vertexColors: !!geo.attributes.color,
        blending: useAdditive ? THREE.AdditiveBlending : THREE.NormalBlending });
    this.mat.premultipliedAlpha = false;
    this.mat.alphaTest = 0;
    const forceFieldFresnel = mat === "ForceField" && el.surface == null && !this.solid;
    const glassFresnel = mat === "Glass";
    const cardGrazingFade = shape === "cards" && typeof el.edgeFade === "number" && el.edgeFade > 0;
    const suppressTexAlpha = !!(player.strictParity && el.texture != null && el.surface == null);
    const hasErodeEdge = !!(el.erodeEdge && typeof el.erodeEdge === "object");
    const ee = hasErodeEdge ? el.erodeEdge : null;
    const iridVal = el.iridescence;
    const iridStrength = typeof iridVal === "number" ? Math.max(0, Math.min(1, iridVal))
      : (iridVal && typeof iridVal === "object" ? Math.max(0, Math.min(1, iridVal.strength == null ? 0.65 : iridVal.strength)) : 0);
    const iridShift = iridVal && typeof iridVal === "object" && typeof iridVal.shift === "number" ? iridVal.shift : 1.4;
    const hasIrid = iridStrength > 1e-4;
    const rl = el.rimLight && typeof el.rimLight === "object" ? el.rimLight : (el.rimLight === true ? {} : null);
    const hasRimLight = !!rl;
    // v5.0 AAA shader options: uvDistort, colorRamp, alphaCutout, depthFade, refract
    const uvd = el.uvDistort && typeof el.uvDistort === "object" ? el.uvDistort : null;
    const distortTex = uvd ? texture(player.bundle, uvd.map || "noise_soft") : null;
    const hasUvDistort = !!(uvd && distortTex);
    const rampStops = Array.isArray(el.colorRamp) && el.colorRamp.length >= 2 ? el.colorRamp : null;
    const hasColorRamp = !!rampStops;
    const ac = el.alphaCutout && typeof el.alphaCutout === "object" ? el.alphaCutout : null;
    const hasAlphaCutout = !!ac;
    const cutTex = ac && ac.map ? texture(player.bundle, ac.map) : null;
    const depthFade = typeof el.depthFade === "number" && el.depthFade > 0 ? el.depthFade : 0;
    if (depthFade > 0) player.needsDepthPass = true;
    const hasRefract = el.refract != null && el.refract !== false && (typeof el.refract === "number" ? el.refract > 0 : typeof el.refract === "object");
    this.hasErodeEdge = hasErodeEdge;
    this.hasRimLight = hasRimLight;
    this.hasAlphaCutout = hasAlphaCutout;
    this.hasUvDistort = hasUvDistort;
    this.hasRefract = hasRefract;
    this.shUniforms = null;
    if (forceFieldFresnel || glassFresnel || cardGrazingFade || suppressTexAlpha || hasGradFade || hasErodeEdge || hasIrid || hasRimLight || hasUvDistort || hasColorRamp || hasAlphaCutout || depthFade > 0) {
      const needFres = forceFieldFresnel || glassFresnel || cardGrazingFade || fresnelFade > 0 || hasIrid || hasRimLight;
      const needGradUv = tipFade > 0 || rootFade > 0 || (hasAlphaCutout && !!cutTex);
      const needObjPos = hasErodeEdge || (hasAlphaCutout && !cutTex);
      const fadeYMin = bb ? bb.min.y : 0;
      const fadeYRange = bb ? Math.max(0, bb.max.y - bb.min.y) : 0;
      const rampCols = [new THREE.Color(0, 0, 0), new THREE.Color(0.33, 0.33, 0.33), new THREE.Color(0.66, 0.66, 0.66), new THREE.Color(1, 1, 1)];
      const rampPos = new THREE.Vector4(0, 0.33, 0.66, 1);
      if (hasColorRamp) {
        const sorted = rampStops.slice(0, 4).sort((a, b) => (a[0] || 0) - (b[0] || 0));
        for (let i = 0; i < 4; i++) {
          const s = sorted[Math.min(i, sorted.length - 1)];
          rampCols[i].copy(colorAt(s[1], 0, player.palette));
          rampPos.setComponent(i, typeof s[0] === "number" ? s[0] : i / 3);
        }
      }
      const dSpd = uvd ? (Array.isArray(uvd.speed) ? uvd.speed : [uvd.speed == null ? 0.3 : uvd.speed, uvd.speed == null ? -0.7 : uvd.speed]) : [0, 0];
      this.shUniforms = {
        uGlassOp: { value: 1.0 },
        uCardFade: { value: cardGrazingFade ? Math.max(0.09, Math.min(1.0, el.edgeFade)) : 0.0 },
        uTipFade: { value: tipFade },
        uRootFade: { value: rootFade },
        uFresFade: { value: fresnelFade },
        uFadeYMin: { value: fadeYMin },
        uFadeYRange: { value: fadeYRange },
        uErodeProg: { value: 0.0 },
        uErodeWidth: { value: ee && typeof ee.width === "number" ? Math.max(0.01, ee.width) : 0.08 },
        uErodeScale: { value: ee && typeof ee.scale === "number" ? Math.max(0.2, ee.scale) : 3.2 },
        uErodeInt: { value: ee && typeof ee.intensity === "number" ? Math.max(0, ee.intensity) : 2.6 },
        uErodeCol: { value: colorAt((ee && ee.color) || [255, 180, 60], 0, player.palette) },
        uIridStr: { value: iridStrength },
        uIridShift: { value: iridShift },
        uRimCol: { value: colorAt((rl && rl.color) || [255, 224, 150], 0, player.palette) },
        uRimPow: { value: rl && typeof rl.power === "number" ? Math.max(0.2, rl.power) : 2.6 },
        uRimInt: { value: rl && typeof rl.intensity === "number" ? Math.max(0, rl.intensity) : 1.2 },
        uTime: { value: 0.0 },
        uDistortTex: { value: distortTex },
        uDistortScale: { value: uvd && typeof uvd.scale === "number" ? uvd.scale : 0.08 },
        uDistortSpeed: { value: new THREE.Vector2(dSpd[0] || 0, dSpd[1] || 0) },
        uDistortTile: { value: uvd && typeof uvd.tile === "number" ? uvd.tile : 1.0 },
        uRampC0: { value: rampCols[0] }, uRampC1: { value: rampCols[1] }, uRampC2: { value: rampCols[2] }, uRampC3: { value: rampCols[3] },
        uRampP: { value: rampPos },
        uCutTex: { value: cutTex },
        uCutProg: { value: ac && typeof ac.progress === "number" ? ac.progress : 0.0 },
        uCutSoft: { value: ac && typeof ac.softness === "number" ? Math.max(0.005, ac.softness) : 0.06 },
        uCutEdgeW: { value: ac && typeof ac.edgeWidth === "number" ? Math.max(0.0, ac.edgeWidth) : 0.08 },
        uCutCol: { value: colorAt((ac && ac.edgeColor) || [255, 220, 140], 0, player.palette) },
        uDepthFade: { value: depthFade },
      };
      this.mat.customProgramCacheKey = () => `mesh_v5_${forceFieldFresnel ? "ff" : ""}_${glassFresnel ? "gl" : ""}_${cardGrazingFade ? "cf" : ""}_${suppressTexAlpha ? "noa" : ""}_${needGradUv ? "guv2" : ""}_${fresnelFade > 0 ? "frf" : ""}_${hasErodeEdge ? "ee" : ""}_${hasIrid ? "ir" : ""}_${hasRimLight ? "rl" : ""}_${hasUvDistort ? "uvd" : ""}_${hasColorRamp ? "cr" : ""}_${hasAlphaCutout ? (cutTex ? "act" : "ac") : ""}_${depthFade > 0 ? "df" : ""}`;
      this.mat.onBeforeCompile = (sh) => {
        if (glassFresnel) sh.uniforms.uGlassOp = this.shUniforms.uGlassOp;
        if (cardGrazingFade) sh.uniforms.uCardFade = this.shUniforms.uCardFade;
        if (tipFade > 0) sh.uniforms.uTipFade = this.shUniforms.uTipFade;
        if (rootFade > 0) sh.uniforms.uRootFade = this.shUniforms.uRootFade;
        if (fresnelFade > 0) sh.uniforms.uFresFade = this.shUniforms.uFresFade;
        if (needGradUv) {
          sh.uniforms.uFadeYMin = this.shUniforms.uFadeYMin;
          sh.uniforms.uFadeYRange = this.shUniforms.uFadeYRange;
        }
        if (hasErodeEdge) {
          sh.uniforms.uErodeProg = this.shUniforms.uErodeProg;
          sh.uniforms.uErodeWidth = this.shUniforms.uErodeWidth;
          sh.uniforms.uErodeScale = this.shUniforms.uErodeScale;
          sh.uniforms.uErodeInt = this.shUniforms.uErodeInt;
          sh.uniforms.uErodeCol = this.shUniforms.uErodeCol;
        }
        if (hasIrid) {
          sh.uniforms.uIridStr = this.shUniforms.uIridStr;
          sh.uniforms.uIridShift = this.shUniforms.uIridShift;
        }
        if (hasRimLight) {
          sh.uniforms.uRimCol = this.shUniforms.uRimCol;
          sh.uniforms.uRimPow = this.shUniforms.uRimPow;
          sh.uniforms.uRimInt = this.shUniforms.uRimInt;
        }
        if (hasUvDistort) {
          sh.uniforms.uTime = this.shUniforms.uTime;
          sh.uniforms.uDistortTex = this.shUniforms.uDistortTex;
          sh.uniforms.uDistortScale = this.shUniforms.uDistortScale;
          sh.uniforms.uDistortSpeed = this.shUniforms.uDistortSpeed;
          sh.uniforms.uDistortTile = this.shUniforms.uDistortTile;
        }
        if (hasColorRamp) {
          sh.uniforms.uRampC0 = this.shUniforms.uRampC0; sh.uniforms.uRampC1 = this.shUniforms.uRampC1;
          sh.uniforms.uRampC2 = this.shUniforms.uRampC2; sh.uniforms.uRampC3 = this.shUniforms.uRampC3;
          sh.uniforms.uRampP = this.shUniforms.uRampP;
        }
        if (hasAlphaCutout) {
          sh.uniforms.uCutProg = this.shUniforms.uCutProg; sh.uniforms.uCutSoft = this.shUniforms.uCutSoft;
          sh.uniforms.uCutEdgeW = this.shUniforms.uCutEdgeW; sh.uniforms.uCutCol = this.shUniforms.uCutCol;
          if (cutTex) sh.uniforms.uCutTex = this.shUniforms.uCutTex;
        }
        if (depthFade > 0 && player.sharedDepthUniforms) {
          sh.uniforms.uDepthFade = this.shUniforms.uDepthFade;
          sh.uniforms.uDepthTex = player.sharedDepthUniforms.uDepthTex;
          sh.uniforms.uCamNear = player.sharedDepthUniforms.uCamNear;
          sh.uniforms.uCamFar = player.sharedDepthUniforms.uCamFar;
          sh.uniforms.uInvRes = player.sharedDepthUniforms.uInvRes;
        }
        if (suppressTexAlpha || hasUvDistort) {
          const uvExpr = hasUvDistort
            ? "vMapUv + (texture2D(uDistortTex, vMapUv * uDistortTile + uTime * uDistortSpeed).rg - 0.5) * 2.0 * uDistortScale"
            : "vMapUv";
          const alphaFix = suppressTexAlpha ? "\tsampledDiffuseColor.a = 1.0;\n" : "";
          sh.fragmentShader = sh.fragmentShader.replace(
            "#include <map_fragment>",
            `#ifdef USE_MAP\n\tvec4 sampledDiffuseColor = texture2D( map, ${uvExpr} );\n${alphaFix}\tdiffuseColor *= sampledDiffuseColor;\n#endif`
          );
        }
        if (needFres || needGradUv || needObjPos || hasUvDistort || hasColorRamp || hasAlphaCutout || depthFade > 0) {
          let vertDecl = "";
          if (needFres) vertDecl += "\nvarying float vFres;";
          if (needGradUv) vertDecl += "\nuniform float uFadeYMin;\nuniform float uFadeYRange;\nvarying vec2 vFadeUv;";
          if (needObjPos) vertDecl += "\nvarying vec3 vObjPos;";
          if (vertDecl) sh.vertexShader = sh.vertexShader.replace("#include <common>", `#include <common>${vertDecl}`);
          if (needGradUv) {
            sh.vertexShader = sh.vertexShader.replace(
              "#include <uv_vertex>",
              "#include <uv_vertex>\nvFadeUv = vec2(uv.x, uFadeYRange > 1e-4 ? clamp((position.y - uFadeYMin) / uFadeYRange, 0.0, 1.0) : clamp(uv.y, 0.0, 1.0));"
            );
          }
          if (needObjPos) {
            sh.vertexShader = sh.vertexShader.replace("#include <begin_vertex>", "#include <begin_vertex>\nvObjPos = position;");
          }
          if (needFres) sh.vertexShader = sh.vertexShader.replace("#include <project_vertex>", "#include <project_vertex>\nvFres = abs(dot(normalize(normalMatrix * normal), normalize(-mvPosition.xyz)));");
          let fragDecl = "";
          let fragBody = "";
          if (needFres) fragDecl += "\nvarying float vFres;";
          if (needGradUv) fragDecl += "\nvarying vec2 vFadeUv;";
          if (hasUvDistort) fragDecl += "\nuniform float uTime;\nuniform sampler2D uDistortTex;\nuniform float uDistortScale;\nuniform vec2 uDistortSpeed;\nuniform float uDistortTile;";
          if (needObjPos) {
            fragDecl += "\nvarying vec3 vObjPos;\nfloat eHash(vec3 p){ p = fract(p * 0.3183099 + 0.1); p *= 17.0; return fract(p.x * p.y * p.z * (p.x + p.y + p.z)); }\nfloat eNoise(vec3 x){ vec3 i = floor(x), f = fract(x); f = f * f * (3.0 - 2.0 * f); return mix(mix(mix(eHash(i+vec3(0,0,0)), eHash(i+vec3(1,0,0)), f.x), mix(eHash(i+vec3(0,1,0)), eHash(i+vec3(1,1,0)), f.x), f.y), mix(mix(eHash(i+vec3(0,0,1)), eHash(i+vec3(1,0,1)), f.x), mix(eHash(i+vec3(0,1,1)), eHash(i+vec3(1,1,1)), f.x), f.y), f.z); }\nfloat erodeFbm(vec3 p){ return eNoise(p) * 0.56 + eNoise(p * 2.07 + 11.3) * 0.29 + eNoise(p * 4.19 + 23.7) * 0.15; }";
          }
          if (hasErodeEdge) {
            fragDecl += "\nuniform float uErodeProg;\nuniform float uErodeWidth;\nuniform float uErodeScale;\nuniform float uErodeInt;\nuniform vec3 uErodeCol;";
          }
          if (forceFieldFresnel) fragBody += "\n gl_FragColor.rgb *= 0.12 + 0.88 * pow(1.0 - vFres, 2.5);";
          if (glassFresnel) {
            fragDecl += "\nuniform float uGlassOp;";
            fragBody += "\n if (uGlassOp < 0.85) { float glRim = pow(1.0 - vFres, 2.6); gl_FragColor.a *= 0.10 + 0.90 * glRim; if (uGlassOp <= 0.08) { float hz = pow(1.0 - vFres, 3.2); gl_FragColor.rgb += vec3(0.45, 0.58, 0.72) * hz * 0.35; gl_FragColor.a = max(gl_FragColor.a, hz * 0.14 * clamp(uGlassOp / 0.04, 0.25, 1.0)); } }";
          }
          if (hasColorRamp) {
            fragDecl += "\nuniform vec3 uRampC0;\nuniform vec3 uRampC1;\nuniform vec3 uRampC2;\nuniform vec3 uRampC3;\nuniform vec4 uRampP;";
            fragBody += "\n { float _rl = clamp(dot(gl_FragColor.rgb, vec3(0.299, 0.587, 0.114)), 0.0, 1.0); vec3 _rc = mix(uRampC0, uRampC1, smoothstep(uRampP.x, max(uRampP.y, uRampP.x + 1e-4), _rl)); _rc = mix(_rc, uRampC2, smoothstep(uRampP.y, max(uRampP.z, uRampP.y + 1e-4), _rl)); _rc = mix(_rc, uRampC3, smoothstep(uRampP.z, max(uRampP.w, uRampP.z + 1e-4), _rl)); gl_FragColor.rgb = _rc; }";
          }
          if (hasIrid) {
            fragDecl += "\nuniform float uIridStr;\nuniform float uIridShift;";
            fragBody += "\n { float iAng = pow(1.0 - clamp(vFres, 0.0, 1.0), 1.6); vec3 iCol = 0.5 + 0.5 * cos(6.2831853 * (iAng * uIridShift + vec3(0.0, 0.33, 0.67))); gl_FragColor.rgb = mix(gl_FragColor.rgb, gl_FragColor.rgb * 0.45 + iCol * 1.15, iAng * uIridStr); }";
          }
          if (hasRimLight) {
            fragDecl += "\nuniform vec3 uRimCol;\nuniform float uRimPow;\nuniform float uRimInt;";
            fragBody += "\n gl_FragColor.rgb += uRimCol * uRimInt * pow(1.0 - clamp(vFres, 0.0, 1.0), uRimPow);";
          }
          if (cardGrazingFade) {
            fragDecl += "\nuniform float uCardFade;";
            fragBody += "\n gl_FragColor.a *= smoothstep(0.08, max(0.09, uCardFade), vFres);";
          }
          if (tipFade > 0) {
            fragDecl += "\nuniform float uTipFade;";
            fragBody += "\n gl_FragColor.a *= smoothstep(1.0, max(0.0, 1.0 - uTipFade), clamp(vFadeUv.y, 0.0, 1.0));";
          }
          if (rootFade > 0) {
            fragDecl += "\nuniform float uRootFade;";
            fragBody += "\n gl_FragColor.a *= smoothstep(0.0, max(0.001, uRootFade), clamp(vFadeUv.y, 0.0, 1.0));";
          }
          if (fresnelFade > 0) {
            fragDecl += "\nuniform float uFresFade;";
            fragBody += "\n gl_FragColor.a *= mix(1.0, smoothstep(0.0, 0.55, vFres), uFresFade);";
          }
          if (hasAlphaCutout) {
            fragDecl += `\nuniform float uCutProg;\nuniform float uCutSoft;\nuniform float uCutEdgeW;\nuniform vec3 uCutCol;${cutTex ? "\nuniform sampler2D uCutTex;" : ""}`;
            const maskExpr = cutTex ? "texture2D(uCutTex, vFadeUv).r" : "erodeFbm(vObjPos * 2.8)";
            fragBody += `\n if (uCutProg > 0.0005) { float _cm = ${maskExpr}; float _ck = smoothstep(uCutProg - uCutSoft, uCutProg + uCutSoft, _cm); if (_ck < 0.002) discard; float _ce = (1.0 - smoothstep(uCutProg, uCutProg + max(uCutEdgeW, 0.001), _cm)) * _ck; gl_FragColor.rgb += uCutCol * (_ce * 2.2); gl_FragColor.a *= _ck; }`;
          }
          if (hasErodeEdge) {
            fragBody += "\n if (uErodeProg > 0.0005) { float eN = erodeFbm(vObjPos * uErodeScale); float eCut = uErodeProg * (1.0 + uErodeWidth); if (eN < eCut - uErodeWidth) discard; float edgeBand = 1.0 - smoothstep(eCut - uErodeWidth, eCut, eN); float hotCore = pow(edgeBand, 2.2); gl_FragColor.rgb = mix(gl_FragColor.rgb, uErodeCol * uErodeInt, smoothstep(0.15, 0.92, edgeBand)); gl_FragColor.rgb += uErodeCol * (uErodeInt * 0.65) * hotCore; }";
          }
          if (depthFade > 0) {
            fragDecl += "\nuniform float uDepthFade;\nuniform sampler2D uDepthTex;\nuniform float uCamNear;\nuniform float uCamFar;\nuniform vec2 uInvRes;\nfloat _mLinZ(float z){ float ndc = z * 2.0 - 1.0; return (2.0 * uCamNear * uCamFar) / max(uCamFar + uCamNear - ndc * (uCamFar - uCamNear), 1e-4); }";
            fragBody += "\n { vec2 _sUv = gl_FragCoord.xy * uInvRes; float _sd = texture2D(uDepthTex, _sUv).r; if (_sd > 0.0 && _sd < 0.9999) { float _dz = _mLinZ(_sd) - _mLinZ(gl_FragCoord.z); gl_FragColor.a *= smoothstep(0.0, uDepthFade, max(_dz, 0.0)); } }";
          }
          sh.fragmentShader = sh.fragmentShader.replace("#include <common>", `#include <common>${fragDecl}`)
            .replace("#include <dithering_fragment>", `#include <dithering_fragment>${fragBody}`);
        }
      };
    }
    if (hasRefract) {
      const refStr = typeof el.refract === "number" ? el.refract : (typeof el.refract.strength === "number" ? el.refract.strength : 0.035);
      this.refractMat = new THREE.ShaderMaterial({
        side: THREE.DoubleSide, transparent: true, depthWrite: false, depthTest: true,
        blending: THREE.AdditiveBlending,
        uniforms: { uStrength: { value: refStr } },
        vertexShader: "varying vec3 vVN; void main(){ vVN = normalize(normalMatrix * normal); gl_Position = projectionMatrix * modelViewMatrix * vec4(position, 1.0); }",
        fragmentShader: "uniform float uStrength; varying vec3 vVN; void main(){ float rim = 1.0 - abs(vVN.z); vec2 d = vVN.xy * uStrength * (0.35 + 0.65 * rim); gl_FragColor = vec4(d, 0.0, 1.0); }",
      });
    }
    if (isLinks) {
      this.mesh = new THREE.InstancedMesh(geo, this.mat, this.linksCount);
      this.mesh.instanceMatrix.setUsage(THREE.DynamicDrawUsage);
      this.mesh.frustumCulled = false;
    } else {
      this.mesh = new THREE.Mesh(geo, this.mat);
    }
    this.mesh.visible = false; this.mesh.renderOrder = 15;
    if (player.isStudioSky && this.solid && mat !== "Glass" && !hasSurfaceAlpha && !hasGradFade && !hasRefract) {
      this.mesh.castShadow = true;
      this.mesh.receiveShadow = true;
    }
    player.scene.add(this.mesh);
    if (el.outline != null && !isLinks) {
      this.outlineMat = new THREE.MeshBasicMaterial({ color: colorAt(el.outline, 0, player.palette), side: THREE.BackSide, transparent: true, depthWrite: false });
      const o = new THREE.Mesh(geo, this.outlineMat); o.scale.setScalar(1 + (el.outlineWidth == null ? 0.06 : el.outlineWidth)); o.renderOrder = this.mesh.renderOrder - 1; this.mesh.add(o);
    }
    const shellPivot = shellEntry && typeof shellEntry === "object" && typeof shellEntry.pivot === "string" ? shellEntry.pivot : null;
    this.pivot = el.pivot || shellPivot || (shape === "tube" || shape === "crown" || shape === "cone" || shape === "spiral" || shape === "flame" || shape === "tongue" || shape === "bolt" || shape === "spikes" ? "base" : "center");
    this._spring = null;
    this._lastSpringT = null;
    if (el.wobble && !isLinks) {
      const a = geo.attributes.position.array, hy = Math.max(bb.max.y - bb.min.y, 1e-6);
      this.base = Float32Array.from(a); this.wob = [];
      for (let i = 0; i < a.length; i += 3) this.wob.push(Math.atan2(a[i + 2], a[i]), (a[i + 1] - bb.min.y) / hy);
    }
  }
  erodeAt(u) { erodeMesh(this, u); }
  seqFrame(age) { stepSeqMesh(this, age); }
  deform(age) { deformMesh(this, age); }
  sweepAt(tail, head) { sweepArcMesh(this, tail, head); }
  update(t) {
    const el = this.el, p = this.p, at = el.at || 0, life = Math.max(el.life || 1, 1e-3);
    const alive = t >= at && (t - at) / life <= 1;
    this.mesh.visible = alive;
    if (!alive) {
      this._spring = null;
      this._lastSpringT = null;
      if (el.name && p.layerFrames) { delete p.layerFrames[el.name]; delete p.layerFrames[`${el.name}.tip`]; }
      if (el.name && p.layerSpines) delete p.layerSpines[el.name];
      return 0;
    }
    const age = el.step ? Math.floor((t - at) * el.step) / el.step : t - at, u = age / life;
    const sc = vecAt(el.scale == null ? 1 : el.scale, u).multiplyScalar(p.scale);
    // Optional breathe harmonic secondary motion
    if (el.breathe) {
      const br = typeof el.breathe === "number" ? { amp: el.breathe } : el.breathe;
      const amp = typeof br.amp === "number" ? br.amp : 0.04;
      const freq = typeof br.freq === "number" ? br.freq : 1.5;
      const ax = Array.isArray(br.axis) && br.axis.length === 3 ? br.axis : [1, 1, 1];
      const wave = Math.sin(age * freq * Math.PI * 2);
      sc.set(sc.x * (1 + amp * ax[0] * wave), sc.y * (1 + amp * ax[1] * wave), sc.z * (1 + amp * ax[2] * wave));
    }
    const rotIsSeq = isSeq(el.rotate);
    let rotAfterMove = rotIsSeq ? vecAt(el.rotate, u).toArray() : null;
    let mvNow = el.move ? vecAt(el.move, u).multiplyScalar(p.scale) : null;
    // Optional 2nd-order damped spring secondary motion (1:1 with VfxTech.stepSpring)
    if (el.spring && typeof el.spring === "object") {
      const sp = el.spring;
      const freq = typeof sp.freq === "number" ? sp.freq : 3.5;
      const damp = typeof sp.damp === "number" ? sp.damp : 0.45;
      const resp = typeof sp.response === "number" ? sp.response : 0.0;
      const tgt = sp.target || "scale";
      const dtS = this._lastSpringT == null || t < this._lastSpringT ? 0 : Math.max(0, Math.min(t - this._lastSpringT, 0.05));
      if (!this._spring || t < this._lastSpringT) {
        this._spring = {
          sc: { pos: [sc.x, sc.y, sc.z], vel: [0, 0, 0] },
          mv: { pos: mvNow ? [mvNow.x, mvNow.y, mvNow.z] : [0, 0, 0], vel: [0, 0, 0] },
          rt: { pos: rotAfterMove ? rotAfterMove.slice() : [0, 0, 0], vel: [0, 0, 0] },
        };
      } else if (dtS > 1e-6) {
        if (tgt === "scale" || tgt === "all") {
          stepSpring(this._spring.sc, [sc.x, sc.y, sc.z], dtS, freq, damp, resp);
        }
        if ((tgt === "move" || tgt === "all") && mvNow) {
          stepSpring(this._spring.mv, [mvNow.x, mvNow.y, mvNow.z], dtS, freq, damp, resp);
        }
        if ((tgt === "rotate" || tgt === "all") && rotAfterMove) {
          stepSpring(this._spring.rt, rotAfterMove, dtS, freq, damp, resp);
        }
      }
      this._lastSpringT = t;
      if (tgt === "scale" || tgt === "all") sc.set(Math.max(1e-4, this._spring.sc.pos[0]), Math.max(1e-4, this._spring.sc.pos[1]), Math.max(1e-4, this._spring.sc.pos[2]));
      if ((tgt === "move" || tgt === "all") && mvNow) mvNow = new THREE.Vector3(this._spring.mv.pos[0], this._spring.mv.pos[1], this._spring.mv.pos[2]);
      if ((tgt === "rotate" || tgt === "all") && rotAfterMove) rotAfterMove = this._spring.rt.pos.slice();
    }
    const hasParent = typeof el.parent === "string";
    const parentFrame = hasParent && p.layerFrames ? p.layerFrames[el.parent] : null;
    let frame;
    if (parentFrame) {
      frame = parentFrame.clone();
      if (Array.isArray(el.localOffset) && el.localOffset.length === 3) {
        frame.multiply(new THREE.Matrix4().makeTranslation(el.localOffset[0] * p.scale, el.localOffset[1] * p.scale, el.localOffset[2] * p.scale));
      }
      if (!rotIsSeq && el.rotate) {
        frame.multiply(new THREE.Matrix4().makeRotationFromEuler(new THREE.Euler(el.rotate[0] * DEG, el.rotate[1] * DEG, el.rotate[2] * DEG, "XYZ")));
      }
    } else if (hasParent) {
      frame = p.frameAt(el.point, el.aim, rotIsSeq ? null : el.rotate);
      if (Array.isArray(el.localOffset) && el.localOffset.length === 3) {
        frame.multiply(new THREE.Matrix4().makeTranslation(el.localOffset[0] * p.scale, el.localOffset[1] * p.scale, el.localOffset[2] * p.scale));
      }
    } else {
      frame = p.frameAt(el.point, el.aim, rotIsSeq ? null : el.rotate);
    }
    const spinNow = spinAngle(el.spin, age, life);
    // Publish scale-free rigid world transform (pos + rot) into player.layerFrames[el.name] for children & #sockets
    if (el.name && p.layerFrames) {
      const pub = new THREE.Matrix4().copy(frame);
      if (mvNow) pub.multiply(new THREE.Matrix4().makeTranslation(mvNow.x, mvNow.y, mvNow.z));
      if (rotAfterMove) pub.multiply(new THREE.Matrix4().makeRotationFromEuler(new THREE.Euler(rotAfterMove[0] * DEG, rotAfterMove[1] * DEG, rotAfterMove[2] * DEG, "XYZ")));
      pub.multiply(new THREE.Matrix4().makeRotationFromEuler(new THREE.Euler(spinNow[0] * DEG, spinNow[1] * DEG, spinNow[2] * DEG, "XYZ")));
      p.layerFrames[el.name] = pub;
    }
    const camPos = p.viewAt(el.step ? at + age : t).pos;
    if (this.linksData) {
      // shape: "links" — place rigid 3D chain links along animated spine seq with Bishop frames & alternating 90° twist
      const d = this.linksData;
      const fps = this.linksParams.fps || d.fps || 30;
      const nf = d.frames.length;
      const rawF = age * fps;
      const fIdx = this.linksParams.loop ? (rawF % nf) : Math.min(rawF, nf - 1);
      const i0 = Math.max(0, Math.min(nf - 1, Math.floor(fIdx)));
      const i1 = this.linksParams.loop ? ((i0 + 1) % nf) : Math.min(nf - 1, i0 + 1);
      const frac = fIdx - Math.floor(fIdx);
      const pts0 = extractSpinePoints(d.frames[i0]);
      const pts1 = i1 === i0 ? pts0 : extractSpinePoints(d.frames[i1]);
      const baseMat = new THREE.Matrix4().copy(frame);
      if (mvNow) baseMat.multiply(new THREE.Matrix4().makeTranslation(mvNow.x, mvNow.y, mvNow.z));
      if (rotAfterMove) baseMat.multiply(new THREE.Matrix4().makeRotationFromEuler(new THREE.Euler(rotAfterMove[0] * DEG, rotAfterMove[1] * DEG, rotAfterMove[2] * DEG, "XYZ")));
      baseMat.multiply(new THREE.Matrix4().makeRotationFromEuler(new THREE.Euler(spinNow[0] * DEG, spinNow[1] * DEG, spinNow[2] * DEG, "XYZ")));
      const worldPts = [];
      const worldVecs = [];
      const tmpV = new THREE.Vector3();
      const mPts = Math.min(pts0.length, pts1.length);
      for (let i = 0; i < mPts; i++) {
        const a = pts0[i], b = pts1[i];
        tmpV.set((a[0] + (b[0] - a[0]) * frac) * sc.x, (a[1] + (b[1] - a[1]) * frac) * sc.y, (a[2] + (b[2] - a[2]) * frac) * sc.z).applyMatrix4(baseMat);
        worldPts.push([tmpV.x, tmpV.y, tmpV.z]);
        worldVecs.push(tmpV.clone());
      }
      const twist90 = this.linksParams.twist90 !== false;
      const lFrames = buildLinksFrames(worldPts, this.linksCount, twist90);
      const nativeY = Math.max(this.native.y, 1e-3);
      const lScaleMult = typeof this.linksParams.linkScale === "number" ? this.linksParams.linkScale : 1.18;
      const instM = new THREE.Matrix4(), zeroM = new THREE.Matrix4().makeScale(0, 0, 0);
      for (let i = 0; i < this.linksCount; i++) {
        const lf = lFrames[i];
        if (lf) {
          const sLink = (lf.linkLen / nativeY) * lScaleMult;
          instM.copy(lf.mat).multiply(new THREE.Matrix4().makeScale(sLink, sLink, sLink));
          this.mesh.setMatrixAt(i, instM);
        } else {
          this.mesh.setMatrixAt(i, zeroM);
        }
      }
      this.mesh.instanceMatrix.needsUpdate = true;
      if (el.name && p.layerSpines) p.layerSpines[el.name] = worldVecs;
      if (el.name && p.layerFrames && lFrames.length) {
        p.layerFrames[el.name] = lFrames[0].mat.clone();
        p.layerFrames[`${el.name}.tip`] = lFrames[lFrames.length - 1].mat.clone();
      }
      this._worldPos = worldVecs.length ? worldVecs[Math.floor(worldVecs.length / 2)].clone() : new THREE.Vector3();
      this._worldUp = new THREE.Vector3(0, 1, 0);
    } else {
      const build = (k, targetCamPos) => {
        const m = new THREE.Matrix4().copy(frame);
        if (mvNow) m.multiply(new THREE.Matrix4().makeTranslation(mvNow.x, mvNow.y, mvNow.z));
        if (rotAfterMove) m.multiply(new THREE.Matrix4().makeRotationFromEuler(new THREE.Euler(rotAfterMove[0] * DEG, rotAfterMove[1] * DEG, rotAfterMove[2] * DEG, "XYZ")));
        if (this.pivot === "base" || this.pivot === "origin") m.multiply(new THREE.Matrix4().makeTranslation(0, 0, 0)); else m.multiply(
          new THREE.Matrix4().makeTranslation(-this.center.x * k.x, -this.center.y * k.y, -this.center.z * k.z));
        m.multiply(new THREE.Matrix4().makeRotationFromEuler(new THREE.Euler(spinNow[0] * DEG, spinNow[1] * DEG, spinNow[2] * DEG, "XYZ")));
        if (typeof el.povTilt === "number" && el.povTilt > 0 && targetCamPos) {
          const meshPos = new THREE.Vector3().setFromMatrixPosition(m);
          const toCam = targetCamPos.clone().sub(meshPos);
          if (toCam.lengthSq() > 1e-8) {
            toCam.normalize();
            const up = new THREE.Vector3(0, 1, 0).transformDirection(m).normalize();
            const d = up.dot(toCam);
            const w = Math.min(0.75, Math.max(0, Math.min(1, el.povTilt)) * (1 - Math.abs(d)));
            const camSide = d >= 0 ? toCam : toCam.clone().negate();
            const targetUp = up.clone().lerp(camSide, w);
            if (targetUp.lengthSq() > 1e-8) {
              targetUp.normalize();
              const qTilt = new THREE.Quaternion().setFromUnitVectors(up, targetUp);
              const rotM = new THREE.Matrix4().makeRotationFromQuaternion(qTilt);
              m.setPosition(0, 0, 0); m.premultiply(rotM); m.setPosition(meshPos);
            }
          }
        }
        this._worldPos = new THREE.Vector3().setFromMatrixPosition(m);
        this._worldUp = new THREE.Vector3(0, 1, 0).transformDirection(m).normalize();
        m.multiply(new THREE.Matrix4().makeScale(k.x, k.y, k.z));
        return m;
      };
      const forced = el.forced && typeof el.forced === "object";
      const point = new THREE.Vector3().setFromMatrixPosition(frame);
      this.forcedRemake = forced ? (cPos) => build(sc.clone().multiplyScalar(forcedScale(cPos.distanceTo(point), el.forced)), cPos) : null;
      const used = forced ? sc.clone().multiplyScalar(forcedScale(p.viewAt(el.step ? at + age : t).pos.distanceTo(point), el.forced)) : sc;
      this.mesh.matrixAutoUpdate = false; this.mesh.matrix.copy(build(used, camPos));
    }
    let opacity = 1 - numAt(el.transparency, u, 0);
    if (el.shape !== "cards" && typeof el.edgeFade === "number" && el.edgeFade > 0 && this._worldUp && this._worldPos) {
      const toCam = camPos.clone().sub(this._worldPos);
      if (toCam.lengthSq() > 1e-8) opacity *= povEdgeFade(this._worldUp.dot(toCam.normalize()), el.edgeFade);
    }
    this.mat.opacity = opacity;
    if (this.shUniforms) {
      this.shUniforms.uGlassOp.value = opacity;
      this.shUniforms.uTime.value = age;
      if (this.hasErodeEdge && el.erodeEdge) {
        const ep = el.erodeEdge.progress == null ? u : numAt(el.erodeEdge.progress, u, u);
        this.shUniforms.uErodeProg.value = Math.min(1.05, Math.max(0.0, ep));
        if (el.erodeEdge.color) this.shUniforms.uErodeCol.value.copy(colorAt(el.erodeEdge.color, u, p.palette));
      }
      if (this.hasAlphaCutout && el.alphaCutout) {
        const cp = el.alphaCutout.progress == null ? u : numAt(el.alphaCutout.progress, u, u);
        this.shUniforms.uCutProg.value = Math.min(1.05, Math.max(0.0, cp));
        if (el.alphaCutout.edgeColor) this.shUniforms.uCutCol.value.copy(colorAt(el.alphaCutout.edgeColor, u, p.palette));
      }
      if (this.hasRimLight && el.rimLight && typeof el.rimLight === "object") {
        if (el.rimLight.color) this.shUniforms.uRimCol.value.copy(colorAt(el.rimLight.color, u, p.palette));
        if (el.rimLight.intensity != null) this.shUniforms.uRimInt.value = Math.max(0, numAt(el.rimLight.intensity, u, 1.2));
      }
    }
    if (this.refractMat && el.refract && typeof el.refract === "object" && el.refract.strength != null) {
      this.refractMat.uniforms.uStrength.value = numAt(el.refract.strength, u, 0.035) * opacity;
    }
    this.mat.color.copy(colorAt(el.color, u, p.palette));
    if (this.parityEmissive) {
      const boost = numAt(el.glow, u, (el.material || "Neon") === "ForceField" ? 1.45 : 1.85);
      this.mat.color.multiplyScalar(Math.max(1.0, boost));
    } else if (!this.solid && el.surface != null && el.glow != null) {
      this.mat.color.multiplyScalar(Math.max(1.0, numAt(el.glow, u, 1.0)));
    }
    if (this.solid) { this.mat.emissive.copy(this.mat.color).multiplyScalar(numAt(el.glow, u, 0)); this.mat.depthWrite = (el.material === "Glass" || this.hasGradFade || this.hasSurfaceAlpha) ? false : this.mat.opacity > 0.85; }
    if (this.outlineMat) this.outlineMat.opacity = this.mat.opacity;
    if (el.uvScroll && this.mat.map) {
      const ox = el.uvScroll[0] * age, oy = el.uvScroll[1] * age;
      this.mat.map.offset.set(ox, oy);
      if (this.normalMap) this.normalMap.offset.set(ox, oy);
      if (this.roughnessMap) this.roughnessMap.offset.set(ox, oy);
    }
    if (this.base) this.deform(age);
    if (this.seq) {
      this.seqFrame(age);
      // Publish seq centerline spine into p.layerSpines[el.name] for sprite emitAlong
      if (el.name && p.layerSpines && this.seq.data && this.mesh.geometry && this.mesh.geometry.attributes.position) {
        const d = this.seq.data, cols = d.cols || 1, rows = d.rows || 1, w = cols + 1;
        const pos = this.mesh.geometry.attributes.position.array;
        const spine = [];
        const vTmp = new THREE.Vector3();
        for (let r = 0; r <= rows; r++) {
          let sx = 0, sy = 0, sz = 0;
          for (let c = 0; c <= cols; c++) {
            const k = (r * w + c) * 3;
            sx += pos[k]; sy += pos[k + 1]; sz += pos[k + 2];
          }
          vTmp.set(sx / w, sy / w, sz / w).applyMatrix4(this.mesh.matrix);
          spine.push(vTmp.clone());
        }
        p.layerSpines[el.name] = spine;
      }
    }
    if (el.erode && !this.p.strictParity) this.erodeAt(u);
    if (el.sweep && (el.shape || "ring") === "arc" && this.mesh.geometry.userData.grid) this.sweepAt(numAt(el.sweep.tail, u, 0), numAt(el.sweep.head, u, 1));
    if (el.flipbook && this.mat.map) {
      const fb = el.flipbook, n = { "2x2": 2, "4x4": 4, "8x8": 8 }[fb.layout || "4x4"] || 4, frames = n * n;
      if (this.flipStart == null) this.flipStart = fb.startRandom ? Math.floor(mulberry(hashName(el.name))() * 64) : 0;
      const f = sheetFrame(fb, u, age, frames, this.flipStart);
      const col = f % n, row = Math.floor(f / n);
      this.mat.map.repeat.set(1 / n, 1 / n); this.mat.map.offset.set(col / n, 1 - (row + 1) / n);
    }
    return 0;
  }
  dispose() { this.p.scene.remove(this.mesh); this.mesh.geometry.dispose(); this.mat.dispose(); if (this.refractMat) this.refractMat.dispose(); }
}

configureWorldRules({ debrisStart, debrisMeet, frameYaw, DEBRIS_PART, DEBRIS_NUDGE, fieldAt, cloudPull, bounceBurst, rockRingPlan, rockRingHash, rockRingRise, rockRingFade, SHAPES, parseShellObj, smoothShellNormals });
configureSpriteRules({ fieldAt, curl3 });
configurePostRules({ flareMarks });

// Extract 3D polyline points from a spine seq frame: supports nested [[x,y,z], ...] (#517) and flat [x0,y0,z0,...] fallback
export function extractSpinePoints(frame) {
  if (!Array.isArray(frame) || !frame.length) return [];
  if (Array.isArray(frame[0])) {
    const out = [];
    for (let i = 0; i < frame.length; i++) {
      const p = frame[i];
      if (Array.isArray(p) && p.length >= 3) out.push([+p[0] || 0, +p[1] || 0, +p[2] || 0]);
    }
    return out;
  }
  const out = [];
  for (let i = 0; i + 2 < frame.length; i += 3) out.push([+frame[i] || 0, +frame[i + 1] || 0, +frame[i + 2] || 0]);
  return out;
}

// Arc-length resampled Parallel-Transport Bishop frames with optional alternating 90° twist for shape: "links"
export function buildLinksFrames(spinePts, count, twist90 = true) {
  const nIn = spinePts ? spinePts.length : 0;
  if (nIn < 2 || count < 1) return [];
  const cum = [0];
  let total = 0;
  for (let i = 1; i < nIn; i++) {
    const a = spinePts[i - 1], b = spinePts[i];
    total += Math.hypot(b[0] - a[0], b[1] - a[1], b[2] - a[2]);
    cum.push(total);
  }
  if (total < 1e-6) return [];
  const sampleAt = (s) => {
    const d = Math.max(0, Math.min(total, s));
    let lo = 0;
    while (lo < nIn - 2 && cum[lo + 1] < d) lo++;
    const span = Math.max(cum[lo + 1] - cum[lo], 1e-9);
    const f = Math.max(0, Math.min(1, (d - cum[lo]) / span));
    const a = spinePts[lo], b = spinePts[lo + 1];
    return new THREE.Vector3(a[0] + (b[0] - a[0]) * f, a[1] + (b[1] - a[1]) * f, a[2] + (b[2] - a[2]) * f);
  };
  const step = total / count;
  const eps = Math.max(step * 0.25, 1e-3);
  const frames = [];
  let prevT = null, prevN = null;
  for (let i = 0; i < count; i++) {
    const s = (i + 0.5) * step;
    const pos = sampleAt(s);
    const pA = sampleAt(Math.max(0, s - eps)), pB = sampleAt(Math.min(total, s + eps));
    const tang = pB.clone().sub(pA);
    if (tang.lengthSq() < 1e-10) tang.set(0, 1, 0); else tang.normalize();
    let norm;
    if (!prevT || !prevN) {
      const ref = Math.abs(tang.y) < 0.9 ? new THREE.Vector3(0, 1, 0) : new THREE.Vector3(1, 0, 0);
      norm = new THREE.Vector3().crossVectors(tang, ref).normalize();
    } else {
      const dot = Math.max(-1, Math.min(1, prevT.dot(tang)));
      const axis = new THREE.Vector3().crossVectors(prevT, tang);
      if (axis.lengthSq() > 1e-10 && dot < 0.999999) {
        const ang = Math.acos(dot);
        norm = prevN.clone().applyAxisAngle(axis.normalize(), ang);
      } else {
        norm = prevN.clone();
      }
      norm.addScaledVector(tang, -norm.dot(tang));
      if (norm.lengthSq() < 1e-10) {
        const ref = Math.abs(tang.y) < 0.9 ? new THREE.Vector3(0, 1, 0) : new THREE.Vector3(1, 0, 0);
        norm.crossVectors(tang, ref);
      }
      norm.normalize();
    }
    prevT = tang.clone();
    prevN = norm.clone();
    const binorm = new THREE.Vector3().crossVectors(tang, norm).normalize();
    const odd = twist90 && (i % 2 === 1);
    const xAxis = odd ? binorm : norm;
    const zAxis = odd ? norm.clone().negate() : binorm;
    const mat = new THREE.Matrix4().makeBasis(xAxis, tang, zAxis);
    mat.setPosition(pos);
    frames.push({ pos, tang, mat, linkLen: step });
  }
  return frames;
}

// Stable Kahn topological sort so every parent mesh updates BEFORE children referencing `parent` or `#<layer_name>` sockets
export function topoSortLayers(rawLayers) {
  if (!Array.isArray(rawLayers) || rawLayers.length <= 1) return Array.isArray(rawLayers) ? rawLayers.slice() : [];
  const nameToIdx = new Map();
  rawLayers.forEach((el, idx) => {
    if (el && typeof el.name === "string" && el.name && !nameToIdx.has(el.name)) nameToIdx.set(el.name, idx);
  });
  const extractSocket = (v) => {
    if (typeof v !== "string" || !v.startsWith("#")) return null;
    const m = /^#([A-Za-z0-9_.-]+)/.exec(v);
    return m ? m[1] : null;
  };
  const n = rawLayers.length;
  const indeg = new Array(n).fill(0);
  const adj = Array.from({ length: n }, () => []);
  for (let i = 0; i < n; i++) {
    const el = rawLayers[i];
    if (!el || typeof el !== "object") continue;
    const deps = new Set();
    if (typeof el.parent === "string") {
      const baseP = el.parent.replace(/\.tip$/, "");
      if (nameToIdx.has(baseP)) deps.add(nameToIdx.get(baseP));
    }
    if (el.emitAlong && typeof el.emitAlong === "object" && typeof el.emitAlong.layer === "string") {
      const baseE = el.emitAlong.layer.replace(/\.tip$/, "");
      if (nameToIdx.has(baseE)) deps.add(nameToIdx.get(baseE));
    }
    for (const k of ["point", "from", "to", "target", "aim"]) {
      const sn = extractSocket(el[k]);
      if (sn) {
        const baseS = sn.replace(/\.tip$/, "");
        if (nameToIdx.has(baseS)) deps.add(nameToIdx.get(baseS));
      }
    }
    deps.delete(i);
    for (const d of deps) {
      adj[d].push(i);
      indeg[i]++;
    }
  }
  // Min-index ready queue preserves original authoring order among independent layers
  const ready = [];
  for (let i = 0; i < n; i++) if (indeg[i] === 0) ready.push(i);
  const order = [];
  while (ready.length) {
    ready.sort((a, b) => a - b);
    const cur = ready.shift();
    order.push(cur);
    for (const nxt of adj[cur]) {
      indeg[nxt]--;
      if (indeg[nxt] === 0) ready.push(nxt);
    }
  }
  if (order.length < n) {
    const seen = new Set(order);
    for (let i = 0; i < n; i++) if (!seen.has(i)) order.push(i);
  }
  return order.map((i) => rawLayers[i]);
}

let softSparkTexCache = null;
function softSparkTexture() {
  if (softSparkTexCache) return softSparkTexCache;
  const n = 64, data = new Uint8Array(n * n * 4);
  for (let y = 0; y < n; y++) for (let x = 0; x < n; x++) {
    const dx = ((x + 0.5) / n - 0.5) * 2, dy = ((y + 0.5) / n - 0.5) * 2, r = Math.hypot(dx, dy);
    const k = r >= 0.96 ? 0 : Math.pow(Math.max(0, 1 - r / 0.96), 1.85);
    const i = (y * n + x) * 4;
    data[i] = 255; data[i + 1] = 255; data[i + 2] = 255; data[i + 3] = Math.round(k * 255);
  }
  const t = new THREE.DataTexture(data, n, n, THREE.RGBAFormat);
  t.colorSpace = THREE.SRGBColorSpace; t.magFilter = THREE.LinearFilter; t.minFilter = THREE.LinearFilter; t.needsUpdate = true;
  softSparkTexCache = t; return t;
}
function maxNumOf(v) {
  if (typeof v === "number") return v;
  if (Array.isArray(v)) return v.reduce((m, x) => Math.max(m, Array.isArray(x) ? maxNumOf(x[1]) : (typeof x === "number" ? x : 0)), 0);
  return 0;
}
class SoftSpriteLayer extends SpriteLayer {
  constructor(player, el) {
    super(player, el);
    const noTex = !this.mat.uniforms.map.value;
    if (noTex) this.mat.uniforms.map.value = softSparkTexture();
    const smallGlow = !el.flipbook && (noTex || (maxNumOf(el.size == null ? 1 : el.size) <= 0.35 && (el.lightEmission == null || el.lightEmission >= 0.4)));
    if (smallGlow && typeof this.mat.fragmentShader === "string" && !this.mat.fragmentShader.includes("smoothstep(1.0, 0.58")) {
      this.mat.fragmentShader = this.mat.fragmentShader.replace(
        "float a = t.a * vColor.a;",
        "float a = t.a * vColor.a * smoothstep(1.0, 0.58, length(vUv - vec2(0.5)) * 2.0);"
      );
      this.mat.needsUpdate = true;
    }
  }
}

const KINDS = { sprite: SoftSpriteLayer, beam: BeamLayer, mesh: MeshLayer, decal: DecalLayer, light: LightLayer, debris: DebrisLayer, screen: ScreenLayer, impact: ImpactLayer, shake: ShakeLayer, fov: FovLayer, sound: SoundLayer, glow: GlowLayer, trail: TrailLayer, highlight: HighlightLayer, world: WorldLayer, crater: CraterLayer, lens: LensLayer, swarm: SwarmLayer };

// ---------------------------------------------------------------- detail tiers (VfxBudget.luau parity)
const TIER_RANK = { Low: 1, Medium: 2, High: 3 };
const TIER_CORE = { sound: 1, shake: 1, screen: 1, fov: 1, impact: 1, world: 1, lens: 1, highlight: 1, glow: 1, crater: 1, decal: 1, beam: 1, trail: 1 };
const TIER_EMITS = { sprite: 1, swarm: 1, debris: 1 };
function tierAmount(v) { return typeof v === "number" ? v : (Array.isArray(v) && typeof v[0] === "number" && typeof v[1] === "number" ? Math.max(v[0], v[1]) : 0); }
function tierSize(scale) {
  if (typeof scale === "number") return Math.abs(scale);
  let most = 0;
  if (scale && typeof scale === "object" && !Array.isArray(scale) && (scale.from != null || scale.to != null)) {
    for (const v of [scale.from, scale.to]) { if (typeof v === "number") most = Math.max(most, Math.abs(v)); else if (Array.isArray(v)) for (const x of v) if (typeof x === "number") most = Math.max(most, Math.abs(x)); }
    return most > 0 ? most : 1;
  }
  if (!Array.isArray(scale)) return 1;
  for (const v of scale) {
    if (typeof v === "number") most = Math.max(most, Math.abs(v));
    else if (Array.isArray(v)) {
      const inner = v[1];
      if (typeof inner === "number") most = Math.max(most, Math.abs(inner));
      else if (Array.isArray(inner)) { for (const x of inner) if (typeof x === "number") most = Math.max(most, Math.abs(x)); }
      else for (const x of v) if (typeof x === "number") most = Math.max(most, Math.abs(x));
    }
  }
  return most > 0 ? most : 1;
}
function tierMoment(el) { const at = el.at; if (typeof at === "string") return at; if (typeof at !== "number" || at !== at) return "0"; return String(Math.floor(at * 10 + 0.5)); }
function tierLeast(v, d) {
  if (typeof v === "number") return v;
  if (!Array.isArray(v)) return d;
  let least = null;
  for (const k of v) { const x = Array.isArray(k) ? k[1] : k; if (typeof x === "number" && (least === null || x < least)) least = x; }
  return least === null ? d : least;
}
function tierMost(v, d) {
  if (typeof v === "number") return v;
  if (!Array.isArray(v)) return d;
  let most = null;
  for (const k of v) { const x = Array.isArray(k) ? k[1] : k; if (typeof x === "number" && (most === null || x > most)) most = x; }
  return most === null ? d : most;
}
function tierVec(v) {
  if (!Array.isArray(v)) return "";
  const out = [];
  for (let i = 0; i < 3; i++) {
    const x = v[i];
    let n = typeof x === "number" && x === x ? Math.floor(x * 100 + 0.5) : 0;
    n = Math.min(Math.max(n, -1e9), 1e9);
    if (n === 0) n = 0;
    out.push(String(n));
  }
  return out.join(",");
}
function tierElement(el) {
  const seq = el.params && typeof el.params === "object" && typeof el.params.seq === "string" ? el.params.seq : "";
  return [tierMoment(el), typeof el.shape === "string" ? el.shape : "", tierVec(el.point), tierVec(el.aim), seq].join("|");
}
export function autoTiers(layers) {
  const plan = {};
  if (!Array.isArray(layers)) return plan;
  const lights = {}, lightOrder = [], elements = {}, order = [];
  layers.forEach((el, i) => {
    if (!el || typeof el !== "object" || TIER_CORE[el.kind]) return;
    const own = el.tier != null || el.tierCount != null || el.critical === true;
    if (TIER_EMITS[el.kind]) {
      if (own) return;
      const n = Math.max(tierAmount(el.count), tierAmount(el.rate));
      if (n >= 6) plan[i] = { tierCount: { Low: 0.4, Medium: 0.7 } }; else if (n >= 3) plan[i] = { tierCount: { Low: 0.6 } };
    } else if (el.kind === "light") {
      const m = tierMoment(el); if (!lights[m]) { lights[m] = []; lightOrder.push(m); }
      lights[m].push({ i, own, solid: 0, much: tierMost(el.range, 0) * tierMost(el.brightness, 0) });
    } else if (el.kind === "mesh") {
      const key = tierElement(el); if (!elements[key]) { elements[key] = []; order.push(key); }
      const life = typeof el.life === "number" && el.life > 0 ? el.life : 1;
      elements[key].push({ i, own, solid: 1 - Math.min(Math.max(tierLeast(el.transparency, 0), 0), 1), much: life * tierSize(el.scale) });
    }
  });
  const ranked = (group) => group.sort((a, b) => (a.solid !== b.solid ? b.solid - a.solid : a.much !== b.much ? b.much - a.much : a.i - b.i));
  for (const m of lightOrder) ranked(lights[m]).forEach((g, r) => { if (r + 1 > 1 && !g.own) plan[g.i] = { tier: "Medium" }; });
  for (const key of order) {
    const group = ranked(elements[key]);
    const n = group.length, core = Math.max(1, Math.floor(n * 0.4 + 0.5)), mid = Math.max(core, Math.ceil(n * 0.75));
    group.forEach((g, r) => { if (g.own) return; if (r + 1 > mid) plan[g.i] = { tier: "High" }; else if (r + 1 > core) plan[g.i] = { tier: "Medium" }; });
  }
  return plan;
}
function tierScaled(v, f) {
  if (typeof v === "number") return v <= 0 ? v : Math.max(1, Math.floor(v * f + 0.5));
  if (Array.isArray(v) && v.length === 2 && typeof v[0] === "number" && typeof v[1] === "number") return [Math.max(1, Math.floor(v[0] * f + 0.5)), Math.max(1, Math.floor(v[1] * f + 0.5))];
  return v;
}
export function layerAtLevel(el, level, given) {
  if (!el || typeof el !== "object") return el;
  const have = TIER_RANK[level];
  const tier = el.tier != null ? el.tier : (given ? given.tier : undefined), share = el.tierCount != null ? el.tierCount : (given ? given.tierCount : undefined);
  if (have && TIER_RANK[tier] && have < TIER_RANK[tier]) return null;
  let f = 1;
  if (have && share && typeof share === "object" && typeof share[level] === "number" && share[level] === share[level]) f = Math.min(Math.max(share[level], 0), 1);
  if (f >= 1) return el;
  const c = { ...el, count: tierScaled(el.count, f), rate: tierScaled(el.rate, f) };
  if (el.count === undefined) delete c.count;
  if (el.rate === undefined) delete c.rate;
  if (el.twin && typeof el.twin === "object" && el.twin.count != null) c.twin = { ...el.twin, count: tierScaled(el.twin.count, f) };
  return c;
}
// (end of the tier rule)

export function previewNotes(el) {
  const notes = [];
  if (!el || typeof el !== "object") return notes;
  if (el.kind === "debris") notes.push(el.pieces && el.rest === true
    ? "pieces land on ONE flat floor at the effect's origin (the game's rule is the same): no walls, slopes or moving floors, they do not meet in the air - not proof of a collision"
    : "chunks bounce on ONE flat floor at the effect's origin: no walls, slopes or moving floors - not proof of a collision");
  if (el.kind === "mesh" && el.haze != null) notes.push("haze is drawn PLAIN here: the game bends the picture behind it (Glass), on desktop at high graphics only");
  if (el.kind === "mesh" && el.erode != null) notes.push("erode shows HERE only: the game does not show a mesh breaking up");
  if (el.kind === "mesh" && el.shape === "seq" && el.pivot === "base") notes.push('pivot "base" on a mesh sequence is another place in the game: use "origin"');
  if (el.kind === "mesh" && el.shape === "seq" && el.pivot !== "origin" && el.pivot !== "base" && el.spin != null) notes.push("a spinning mesh sequence with no pivot turns about its point here and about its first frame's middle in the game");
  return notes;
}
// (end of previewNotes)

// ---------------------------------------------------------------- Player stage facade
export class Player {
  constructor(canvas, bundle, opts = {}) {
    const Q = readQuery();
    this._q = Q;
    if (Q.res && +Q.res > 1) { const k = Math.min(3, +Q.res); canvas.width = Math.round(1280 * k); canvas.height = Math.round(720 * k); }
    this.canvas = canvas; this.bundle = bundle; this.preset = bundle.preset; this.palette = this.preset.palette || {}; this.points = this.preset.points || {};
    this.scale = opts.scale || 1; this.seed = opts.seed || 7; this.muteSound = !!opts.muteSound; this.strictParity = Q.strictParity !== "0";
    this.studioMode = Q.studio === "1" || Q.studio === "true" || opts.studio === true;
    const withActor = Q.withActor === "1" || Q.withActor === "true" || opts.withActor === true;
    const presetStage = ((this.preset || {}).booth || {}).stage || "clean";
    this.hideActors = Q.noactor === "1" || Q.noactor === "true" || opts.noactor === true || ((this.studioMode || presetStage === "studio") && !withActor);
    this.cleanMode = !!opts.clean || Q.clean === "1" || Q.clean === "true" || this.studioMode || presetStage === "studio" || !!(((this.preset || {}).booth || {}).hideMarkers);
    const orbitDeg = opts.orbit != null ? Number(opts.orbit) : Number(Q.orbit || 0);
    this.turntableOrbitDeg = Number.isFinite(orbitDeg) ? orbitDeg : 0;
    const wantAA = this.studioMode || Q.aa === "1" || Q.aa === "true" || opts.aa === true;
    this.renderer = new THREE.WebGLRenderer({ canvas, antialias: wantAA, preserveDrawingBuffer: true, alpha: false });
    this.renderer.setPixelRatio(1); this.renderer.outputColorSpace = THREE.SRGBColorSpace; this.renderer.toneMapping = THREE.NoToneMapping;
    this.scene = new THREE.Scene(); this.scene.background = new THREE.Color(0x07081a);
    this.camera = new THREE.PerspectiveCamera(70, 16 / 9, 0.3, 2000);
    this.origin = new THREE.Vector3(0, 0, 0); this.originM = new THREE.Matrix4();
    this.views = bundle.views || {};
    const boothSky = ((this.preset || {}).booth || {}).sky;
    this.resolvedSky = Q.sky || opts.sky || (this.studioMode ? "studio_dark" : (boothSky || "night"));
    const calSky = this.resolvedSky === "studio_dark" ? "night" : (this.resolvedSky === "studio_light" ? "day" : this.resolvedSky);
    this.calFrom = applyCalibration(bundle.calibration, calSky);
    this.buildArena(); this.buildActor();
    this.time = 0; this.timeScale = 1; this.frozen = false; this.holdUntil = null; this.finished = false;
    this.muted = new Set(opts.mute || []);
    this.layers = []; this.layerFrames = {}; this.layerSpines = {}; this.needsDepthPass = false;
    this.sharedDepthUniforms = {
      uDepthTex: { value: null },
      uCamNear: { value: this.camera.near },
      uCamFar: { value: this.camera.far },
      uInvRes: { value: new THREE.Vector2(1 / Math.max(canvas.width, 1), 1 / Math.max(canvas.height, 1)) },
    };
    const boothShutter = ((this.preset || {}).booth || {}).shutter;
    this.subframes = Math.max(1, Math.min(8, parseInt(Q.subframes || opts.subframes || "1", 10) || 1));
    this.shutter = Math.max(0, Math.min(1, Number(Q.shutter != null ? Q.shutter : (opts.shutter != null ? opts.shutter : (boothShutter != null ? boothShutter : 0.5)))));
    this.recordFps = Math.max(1, Number(Q.fps || opts.fps || 33.333) || 33.333);
    this.feel = { shake: 0, fov: 0, kickX: 0, kickY: 0 }; this.post = this.freshPost(); this.world = this.freshWorld();
    this.view = opts.view || "hero";
    this.metrics = { frames: [], view: this.view, cal: { ...CAL }, cal_from: this.calFrom, scene: this.sceneInfo || null, sky: this.skyName, studio: this.studioMode };
    this.buildLayers();
    this.setupPost();
    this.noise = mulberry(99);
  }
  applyWorld() {
    const e = this.env, w = this.world; if (!e || !w) return;
    const ex = Math.pow(2, w.exposure);
    e.fog.density = e.density * w.fog;
    e.fog.color.copy(e.fogColor); if (w.fogColor) e.fog.color.lerp(w.fogColor, Math.min(w.fogMix, 1));
    e.hemi.intensity = e.hemiI * w.ambient * ex; e.sun.intensity = e.sunI * w.sun * ex;
    const u = e.skyMat.uniforms; u.zenith.value.copy(e.zenith); u.horizon.value.copy(e.horizon);
    if (w.sky) { u.horizon.value.lerp(w.sky, Math.min(w.skyMix, 1)); u.zenith.value.lerp(w.sky, Math.min(w.skyMix, 1) * 0.6); }
    if (w.fogColor) u.horizon.value.lerp(w.fogColor, Math.min(w.fogMix, 1) * 0.5);
    if (e.background && this.scene.background) this.scene.background.copy(u.horizon.value);
    this.post.brightness += w.exposure * 0.18;
    this.post.bloom += w.rays * 1.4;
  }
  freshWorld() { return { exposure: 0, fog: 1, fogColor: null, fogMix: 0, sky: null, skyMix: 0, sun: 1, ambient: 1, rays: 0, dof: 0, dofFocus: 30 }; }
  freshPost() { return { brightness: 0, contrast: 0, saturation: 0, tint: new THREE.Color(1, 1, 1), bloom: 0, blur: 0, chroma: 0 }; }
  buildArena() {
    const s = this.scene;
    const q = this._q || Q;
    const skyName = this.resolvedSky || q.sky || (((this.preset || {}).booth || {}).sky || "night");
    const K = SKIES[skyName] || SKIES.night;
    const isStudio = !!K.studio;
    const day = isStudio ? !K.dark : skyName !== "night";
    this.day = day; this.skyName = skyName; this.isStudioSky = isStudio;
    this.wind = ((this.preset || {}).booth || {}).wind || [6, 0, 2];
    s.fog = new THREE.FogExp2(K.fog, K.density);
    if (K.background != null) s.background = new THREE.Color(K.background);
    const hemi = new THREE.HemisphereLight(
      isStudio ? K.hemi[0] : (day ? K.hemi[0] : 0x6a7898),
      isStudio ? K.hemi[1] : (day ? K.hemi[1] : 0x28242c),
      isStudio ? K.hemi[2] : (day ? K.hemi[2] : 0.24)
    );
    s.add(hemi);
    const sun = new THREE.DirectionalLight(K.sun[0], K.sun[1]); sun.position.set(K.sunPos[0], K.sunPos[1], K.sunPos[2]); s.add(sun);
    if (isStudio) {
      if (this.renderer && this.renderer.shadowMap) {
        this.renderer.shadowMap.enabled = true;
        this.renderer.shadowMap.type = THREE.PCFSoftShadowMap;
      }
      sun.castShadow = true;
      sun.shadow.mapSize.set(1024, 1024);
      sun.shadow.camera.near = 2;
      sun.shadow.camera.far = 140;
      sun.shadow.camera.left = -26;
      sun.shadow.camera.right = 26;
      sun.shadow.camera.top = 26;
      sun.shadow.camera.bottom = -26;
      sun.shadow.bias = -0.0006;
      sun.shadow.radius = 3.5;
      if (K.rim) { const rim = new THREE.DirectionalLight(K.rim[0], K.rim[1]); rim.position.set(K.rimPos[0], K.rimPos[1], K.rimPos[2]); s.add(rim); }
      if (K.fill) { const fill = new THREE.DirectionalLight(K.fill[0], K.fill[1]); fill.position.set(K.fillPos[0], K.fillPos[1], K.fillPos[2]); s.add(fill); }
    } else if (!day) {
      const rim = new THREE.DirectionalLight(0x9ec0ff, 0.46); rim.position.set(45, 52, -72); s.add(rim);
      const fill = new THREE.DirectionalLight(0xd8ccb8, 0.20); fill.position.set(35, 22, 48); s.add(fill);
    }

    const skyMat = isStudio
      ? new THREE.ShaderMaterial({
        side: THREE.BackSide, depthWrite: false, fog: false,
        uniforms: { zenith: { value: new THREE.Color(K.zenith) }, horizon: { value: new THREE.Color(K.horizon) }, ground: { value: new THREE.Color(K.ground) } },
        vertexShader: "varying vec3 vW; void main(){ vW = (modelMatrix * vec4(position, 1.0)).xyz; gl_Position = projectionMatrix * modelViewMatrix * vec4(position, 1.0); }",
        fragmentShader: "uniform vec3 zenith; uniform vec3 horizon; uniform vec3 ground; varying vec3 vW; void main(){ vec3 d = normalize(vW); float y = d.y; float cove = exp(-pow((y - 0.10) * 2.4, 2.0)); vec3 base = y >= 0.0 ? mix(horizon, zenith, pow(min(y * 1.35, 1.0), 0.72)) : mix(horizon, ground, smoothstep(0.0, 0.38, -y)); vec3 c = mix(base, horizon, cove * 0.45); gl_FragColor = vec4(c, 1.0); }",
      })
      : new THREE.ShaderMaterial({
        side: THREE.BackSide, depthWrite: false, fog: false,
        uniforms: { zenith: { value: new THREE.Color(K.zenith) }, horizon: { value: new THREE.Color(K.horizon) }, ground: { value: new THREE.Color(K.ground) } },
        vertexShader: "varying vec3 vW; void main(){ vW = (modelMatrix * vec4(position, 1.0)).xyz; gl_Position = projectionMatrix * modelViewMatrix * vec4(position, 1.0); }",
        fragmentShader: "uniform vec3 zenith; uniform vec3 horizon; uniform vec3 ground; varying vec3 vW; void main(){ float y = normalize(vW).y; vec3 c = y > 0.0 ? mix(horizon, zenith, pow(min(y * 1.6, 1.0), 0.55)) : mix(horizon, ground, min(-y * 6.0, 1.0)); gl_FragColor = vec4(c, 1.0); }",
      });
    s.add(new THREE.Mesh(new THREE.SphereGeometry(900, 24, 12), skyMat));
    this.env = { fog: s.fog, density: K.density, fogColor: new THREE.Color(K.fog), hemi, hemiI: K.hemi[2], sun, sunI: K.sun[1], skyMat,
      zenith: new THREE.Color(K.zenith), horizon: new THREE.Color(K.horizon), ground: new THREE.Color(K.ground == null ? 0x302820 : K.ground), background: s.background ? s.background.clone() : null };

    if (isStudio) {
      const floorMat = new THREE.MeshStandardMaterial({
        color: K.floor,
        roughness: K.floorRoughness != null ? K.floorRoughness : 0.36,
        metalness: K.floorMetalness != null ? K.floorMetalness : 0.18,
        envMap: this.envMap(),
        envMapIntensity: K.floorEnvIntensity != null ? K.floorEnvIntensity : 0.9,
        fog: false,
      });
      // Seamlessly dissolve studio floor perimeter into cyclorama backdrop + Wet-Obsidian planar reflection (studio_dark only!)
      const edgeCol = new THREE.Color(K.horizon);
      const isDarkStudio = !!K.dark;
      const reflectUniforms = isDarkStudio ? {
        uReflectTex: { value: null },
        uRefVP: { value: new THREE.Matrix4() },
        uRefStrength: { value: 0.22 },
      } : null;
      floorMat.customProgramCacheKey = () => `studio_floor_v45_${isDarkStudio ? "dark" : "light"}`;
      floorMat.onBeforeCompile = (sh) => {
        sh.uniforms.uStudioEdge = { value: edgeCol };
        if (reflectUniforms) {
          sh.uniforms.uReflectTex = reflectUniforms.uReflectTex;
          sh.uniforms.uRefVP = reflectUniforms.uRefVP;
          sh.uniforms.uRefStrength = reflectUniforms.uRefStrength;
        }
        sh.vertexShader = sh.vertexShader
          .replace("#include <common>", "#include <common>\nvarying vec3 vStudioW;")
          .replace("#include <worldpos_vertex>", "#include <worldpos_vertex>\nvStudioW = (modelMatrix * vec4(transformed, 1.0)).xyz;");
        const refDecl = reflectUniforms ? "\nuniform sampler2D uReflectTex;\nuniform mat4 uRefVP;\nuniform float uRefStrength;" : "";
        const refBody = reflectUniforms
          ? "\nvec4 refClip = uRefVP * vec4(vStudioW, 1.0); if (refClip.w > 0.001) { vec2 rUv = refClip.xy / refClip.w * 0.5 + 0.5; if (rUv.x > 0.0 && rUv.x < 1.0 && rUv.y > 0.0 && rUv.y < 1.0) { vec2 px = vec2(0.0022, 0.0038); vec3 rCol = texture2D(uReflectTex, rUv).rgb * 0.40 + (texture2D(uReflectTex, clamp(rUv + vec2(px.x, 0.0), 0.0, 1.0)).rgb + texture2D(uReflectTex, clamp(rUv - vec2(px.x, 0.0), 0.0, 1.0)).rgb + texture2D(uReflectTex, clamp(rUv + vec2(0.0, px.y), 0.0, 1.0)).rgb + texture2D(uReflectTex, clamp(rUv - vec2(0.0, px.y), 0.0, 1.0)).rgb) * 0.15; vec3 viewD = normalize(cameraPosition - vStudioW); float fMask = 0.28 + 0.72 * pow(1.0 - clamp(abs(viewD.y), 0.0, 1.0), 2.4); float rFade = smoothstep(22.0, 8.0, stR); gl_FragColor.rgb += max(rCol - uStudioEdge, vec3(0.0)) * (uRefStrength * fMask * rFade); } }"
          : "";
        sh.fragmentShader = sh.fragmentShader
          .replace("#include <common>", `#include <common>\nuniform vec3 uStudioEdge;\nvarying vec3 vStudioW;${refDecl}`)
          .replace("#include <opaque_fragment>", `#include <opaque_fragment>\nfloat stR = length(vStudioW.xz);${refBody}\nfloat stKeep = smoothstep(70.0, 22.0, stR); gl_FragColor.rgb = mix(uStudioEdge, gl_FragColor.rgb, stKeep);`);
      };
      const floor = new THREE.Mesh(new THREE.PlaneGeometry(900, 900, 1, 1), floorMat);
      floor.rotation.x = -Math.PI / 2; floor.position.set(0, 0, 0);
      floor.receiveShadow = true;
      floor.userData.reflectUniforms = reflectUniforms;
      this.studioFloor = floor;
      s.add(floor);
      // Shader-faded hairline studio grid fading smoothly to 0 across r = 10..22 (dark) or 14..26 (light)
      const gp = [];
      for (let i = -14; i <= 14; i++) {
        const x = i * 2;
        gp.push(x, 0.015, -28, x, 0.015, 28);
        gp.push(-28, 0.015, x, 28, 0.015, x);
      }
      const gGeo = new THREE.BufferGeometry();
      gGeo.setAttribute("position", new THREE.Float32BufferAttribute(gp, 3));
      const gridMat = new THREE.ShaderMaterial({
        transparent: true, depthWrite: false, fog: false,
        uniforms: {
          uColor: { value: new THREE.Color(K.gridColor || 0xa8b8d8) },
          uOpacity: { value: K.gridOpacity != null ? K.gridOpacity : 0.024 },
          uFadeInner: { value: K.gridFadeInner != null ? K.gridFadeInner : 10.0 },
          uFadeOuter: { value: K.gridFadeOuter != null ? K.gridFadeOuter : 22.0 },
        },
        vertexShader: "varying vec3 vPos; void main(){ vPos = (modelMatrix * vec4(position, 1.0)).xyz; gl_Position = projectionMatrix * modelViewMatrix * vec4(position, 1.0); }",
        fragmentShader: "uniform vec3 uColor; uniform float uOpacity; uniform float uFadeInner; uniform float uFadeOuter; varying vec3 vPos; void main(){ float r = length(vPos.xz); float fade = smoothstep(uFadeOuter, uFadeInner, r); if (fade <= 0.001) discard; gl_FragColor = vec4(uColor, uOpacity * fade); }",
      });
      this.studioGrid = new THREE.LineSegments(gGeo, gridMat);
      s.add(this.studioGrid);
    } else {
      const floor = new THREE.Mesh(new THREE.PlaneGeometry(900, 900, 1, 1), new THREE.MeshLambertMaterial({ color: K.floor })); floor.rotation.x = -Math.PI / 2; floor.position.set(0, 0, -200); s.add(floor);
      const rng = mulberry(7), rock = new THREE.MeshLambertMaterial({ color: 0x76685c }), lime = new THREE.MeshLambertMaterial({ color: 0xb0a28c });
      const camPts = []; for (const v of Object.values(this.views || {})) { if (v.pos) camPts.push(v3(v.pos)); for (const k of v.path || []) if (k.pos) camPts.push(v3(k.pos)); }
      const bare = ((this.preset || {}).booth || {}).scene === "bare" || !!(this.bundle && this.bundle.scene);
      if (!bare) for (let i = 1; i <= 26; i++) { const z = -(30 + rng() * 300), x = (26 + rng() * 44) * (i % 2 === 0 ? 1 : -1), sz = 3 + rng() * 6; const bx = rng() * 0.6 - 0.3, by = rng() * 6, bz = rng() * 0.6 - 0.3; if (camPts.some((c) => c.distanceTo(new THREE.Vector3(x, sz * 0.3, z)) < 40)) continue; const m = new THREE.Mesh(new THREE.BoxGeometry(sz, sz * (0.5 + rng() * 0.7), sz * (0.7 + rng() * 0.6)), rock); m.position.set(x, sz * 0.3, z); m.rotation.set(bx, by, bz); s.add(m); }
      if (!bare) for (let i = 1; i <= 6; i++) { const z = -70 - i * 38; for (const side of [-1, 1]) { const h = 26 + i * 2; const m = new THREE.Mesh(new THREE.BoxGeometry(5, h, 5), lime); m.position.set(side * (34 + i * 3), h / 2, z); s.add(m); } }
      const wall = new THREE.Mesh(new THREE.BoxGeometry(70, 30, 8), new THREE.MeshLambertMaterial({ color: 0x8c7e6e })); wall.position.set(0, 15, -300); if (!bare) s.add(wall);
      const gridMat = new THREE.LineBasicMaterial({ color: 0x5a5146, transparent: true, opacity: 0.1, fog: true });
      const gp = []; for (let i = -40; i <= 40; i++) { const x = i * 4; gp.push(x, 0.02, 60, x, 0.02, -340); gp.push(-160, 0.02, -x - 140, 160, 0.02, -x - 140); }
      const gGeo = new THREE.BufferGeometry(); gGeo.setAttribute("position", new THREE.Float32BufferAttribute(gp, 3)); s.add(new THREE.LineSegments(gGeo, gridMat));
      if (!this.cleanMode) {
        const ringPts = []; for (let i = 0; i <= 64; i++) { const a = (i / 64) * Math.PI * 2; ringPts.push(Math.cos(a) * 10, 0.03, Math.sin(a) * 10); }
        const ringGeo = new THREE.BufferGeometry(); ringGeo.setAttribute("position", new THREE.Float32BufferAttribute(ringPts, 3));
        s.add(new THREE.Line(ringGeo, new THREE.LineBasicMaterial({ color: 0x8a7a5c, transparent: true, opacity: 0.5 })));
        const axisGeo = new THREE.BufferGeometry(); axisGeo.setAttribute("position", new THREE.Float32BufferAttribute([0, 0.03, 0, 0, 0.03, -20], 3));
        s.add(new THREE.Line(axisGeo, new THREE.LineBasicMaterial({ color: 0x8a7a5c, transparent: true, opacity: 0.5 })));
      }
      const moon = new THREE.Mesh(new THREE.SphereGeometry(10, 16, 12), new THREE.MeshBasicMaterial({ color: 0x8c8c9c, fog: false })); moon.position.set(-250, 160, -500); if (!day && !this.cleanMode) s.add(moon);
    }

    const shadow = new THREE.Mesh(new THREE.CircleGeometry(1.6, 24), new THREE.MeshBasicMaterial({ color: 0x000000, transparent: true, opacity: 0.45, depthWrite: false }));
    shadow.rotation.x = -Math.PI / 2; shadow.position.set(0, 0.04, 0);
    if (!this.hideActors && (((this.preset || {}).booth || {}).motion || {}).actor !== false) s.add(shadow);
    this.victim = null; this.sceneAnchors = {};
    if (this.bundle && this.bundle.scene && !isStudio) this.buildScene(this.bundle.scene);
    this.stageMode = q.stage || (((this.preset || {}).booth || {}).stage || "clean");
    if (!this.hideActors && this.stageMode !== "clean" && this.stageMode !== "studio") buildStageSilhouettes(this, this.stageMode);
  }
  buildScene(sc) {
    const s = this.scene, a = sc.arena || {}, size = a.size || 24, c = a.center || [0, 0, 0], curb = a.curb || {};
    const rgbC = (v, d) => (Array.isArray(v) ? new THREE.Color(v[0] / 255, v[1] / 255, v[2] / 255) : new THREE.Color(d));
    const plate = new THREE.Mesh(new THREE.BoxGeometry(size, 0.2, size), new THREE.MeshLambertMaterial({ color: rgbC((a.floor || {}).color, 0x767068) }));
    plate.position.set(c[0], -0.08, c[2]); s.add(plate);
    this.partFloor = plate.material.color.clone();
    const ch = curb.height || 0, cw = curb.width || 0;
    if (ch > 0 && cw > 0) {
      const cm = new THREE.MeshLambertMaterial({ color: rgbC(a.curbColor, 0x56504a) });
      for (const [w, d, x, z] of [[size, cw, 0, -(size - cw) / 2], [size, cw, 0, (size - cw) / 2], [cw, size - 2 * cw, -(size - cw) / 2, 0], [cw, size - 2 * cw, (size - cw) / 2, 0]]) {
        const b = new THREE.Mesh(new THREE.BoxGeometry(w, ch, d), cm); b.position.set(c[0] + x, ch / 2, c[2] + z); s.add(b);
      }
    }
    const v = (sc.fighters || []).find((f) => f.role === "victim");
    if (v) {
      const g = new THREE.Group(), col = v.colors || {};
      const limb = new THREE.MeshLambertMaterial({ color: rgbC(col.body, 0x5c2a26) }), torso = new THREE.MeshLambertMaterial({ color: rgbC(col.torso, 0x96928a) }), skin = new THREE.MeshLambertMaterial({ color: rgbC(col.head, 0xf0d6be) });
      const box = (w, h, d, m, x, y, z) => { const b = new THREE.Mesh(new THREE.BoxGeometry(w, h, d), m); b.position.set(x, y, z); g.add(b); return b; };
      box(1, 2, 1, limb, -0.5, 1, 0); box(1, 2, 1, limb, 0.5, 1, 0); box(2, 2, 1, torso, 0, 3, 0); box(1, 2, 1, limb, -1.5, 3, 0); box(1, 2, 1, limb, 1.5, 3, 0); box(1.2, 1.2, 1.2, skin, 0, 4.6, 0);
      const f = v.face || [0, 0, 1]; g.rotation.y = Math.atan2(-f[0], -f[2]);
      g.position.set(v.pos[0], v.pos[1], v.pos[2]); s.add(g); g.updateMatrixWorld(true);
      const sh = new THREE.Mesh(new THREE.CircleGeometry(1.6, 24), new THREE.MeshBasicMaterial({ color: 0x000000, transparent: true, opacity: 0.45, depthWrite: false }));
      sh.rotation.x = -Math.PI / 2; sh.position.set(v.pos[0], 0.04, v.pos[2]); s.add(sh);
      this.victim = g;
    }
    for (const [k, p] of Object.entries(sc.anchors || {})) if (Array.isArray(p)) this.sceneAnchors[k] = new THREE.Vector3(p[0], p[1], p[2]);
    this.sceneInfo = { name: sc.name || "?", arena: size, fighters: (sc.fighters || []).length, victim: v ? v.pos : null };
  }
  buildActor() {
    const g = new THREE.Group(); this.scene.add(g);
    const cloth = new THREE.MeshLambertMaterial({ color: 0x263a8c }), armor = new THREE.MeshLambertMaterial({ color: 0xc4c8d2 }), skin = new THREE.MeshLambertMaterial({ color: 0xf0d6be });
    const box = (w, h, d, m, x, y, z) => { const b = new THREE.Mesh(new THREE.BoxGeometry(w, h, d), m); b.position.set(x, y, z); g.add(b); return b; };
    box(0.9, 2, 0.9, cloth, -0.5, 1, 0); box(0.9, 2, 0.9, cloth, 0.5, 1, 0.3); box(1.9, 1.9, 1, armor, 0, 3.2, 0); box(1.2, 1.2, 1.2, skin, 0, 4.75, 0);
    const arms = new THREE.Group(); arms.position.set(0, 3.9, 0); g.add(arms);
    const mk = (w, h, d, m, x, y, z) => { const b = new THREE.Mesh(new THREE.BoxGeometry(w, h, d), m); b.position.set(x, y, z); arms.add(b); return b; };
    mk(0.6, 2.2, 0.6, cloth, -0.55, 1.0, -0.15); mk(0.6, 2.2, 0.6, cloth, 0.55, 1.0, -0.15);
    mk(1.3, 0.22, 0.3, new THREE.MeshLambertMaterial({ color: 0xdcb446 }), 0, 2.75, -0.3); mk(0.22, 0.75, 0.22, new THREE.MeshLambertMaterial({ color: 0x283c96 }), 0, 2.3, -0.3);
    const blade = mk(0.34, 4.6, 0.09, new THREE.MeshLambertMaterial({ color: 0xe2e6f0, emissive: 0xffd080, emissiveIntensity: 0 }), 0, 5.15, -0.3);
    this.actor = { group: g, arms, blade };
    if (this.victim) this.actor.victim = this.victim;
    const m = (this.bundle.motion || {});
    if (m.actor === false || this.hideActors) { g.visible = false; g.userData.hidden = true; }
    if (m.weapon === false) { blade.visible = false; for (const c of arms.children) if (c !== blade && c.geometry && c.geometry.parameters.height < 1) c.visible = false; }
    this.motion = { raise: m.raise || 0.6, swingAt: m.swingAt || 2.5, swingTime: m.swingTime || 0.14, rest: (m.rest == null ? 150 : m.rest) * DEG, up: (m.up || 0) * DEG, down: (m.down == null ? 105 : m.down) * DEG };
  }
  pose(t) {
    const m = this.motion; let a;
    if (t < m.raise) { const k = t / m.raise; a = m.rest + (m.up - m.rest) * (1 - (1 - k) * (1 - k)); }
    else if (t < m.swingAt) a = m.up; else { let k = Math.min(Math.max((t - m.swingAt) / m.swingTime, 0), 1); k = k * k * (3 - 2 * k); a = m.up + (m.down - m.up) * k; }
    this.actor.arms.rotation.x = -a;
  }
  anchor(name) {
    const m = /^([A-Za-z0-9_]+)\^(-?[\d.]+)$/.exec(name); const along = m ? parseFloat(m[2]) * this.scale : 0; if (m) name = m[1];
    const b = this.actor.blade; const local = { blade: 0, bladeMid: 0, tip: 2.3, hilt: -2.3 }[name];
    if (local == null) { const sa = this.sceneAnchors && this.sceneAnchors[name]; return sa ? sa.clone().multiplyScalar(this.scale).add(new THREE.Vector3(0, along, 0)) : null; }
    return new THREE.Vector3(0, local + along, 0).applyMatrix4(b.matrixWorld);
  }
  localPoint(v) {
    if (Array.isArray(v)) return v3(v).multiplyScalar(this.scale);
    if (v === "target" && this.target) return this.target.clone();
    const named = this.points[v]; if (named) return v3(named).multiplyScalar(this.scale);
    return new THREE.Vector3();
  }
  socketFrame(ref) {
    if (typeof ref !== "string" || !ref.startsWith("#")) return null;
    const m = /^#([A-Za-z0-9_.-]+)(?:\^(-?[\d.]+))?$/.exec(ref);
    if (!m) return null;
    const f = this.layerFrames && this.layerFrames[m[1]];
    if (!f) return null;
    const along = m[2] ? parseFloat(m[2]) * this.scale : 0;
    return along ? f.clone().multiply(new THREE.Matrix4().makeTranslation(0, along, 0)) : f.clone();
  }
  layerFrameFor(el, rotOverride) {
    const rot = rotOverride !== undefined ? rotOverride : el.rotate;
    const pf = typeof el.parent === "string" && this.layerFrames ? this.layerFrames[el.parent] : null;
    const sf = !pf && typeof el.point === "string" && el.point.startsWith("#") ? this.socketFrame(el.point) : null;
    const base = pf || sf;
    if (base) {
      const m = base.clone();
      if (Array.isArray(el.localOffset) && el.localOffset.length === 3) {
        m.multiply(new THREE.Matrix4().makeTranslation(el.localOffset[0] * this.scale, el.localOffset[1] * this.scale, el.localOffset[2] * this.scale));
      }
      if (rot && !isSeq(rot)) {
        m.multiply(new THREE.Matrix4().makeRotationFromEuler(new THREE.Euler(rot[0] * DEG, rot[1] * DEG, rot[2] * DEG, "XYZ")));
      }
      return m;
    }
    const m = this.frameAt(el.point, el.aim, isSeq(rot) ? null : rot);
    if (Array.isArray(el.localOffset) && el.localOffset.length === 3) {
      m.multiply(new THREE.Matrix4().makeTranslation(el.localOffset[0] * this.scale, el.localOffset[1] * this.scale, el.localOffset[2] * this.scale));
    }
    return m;
  }
  worldPoint(v) {
    if (typeof v === "string" && v.startsWith("#")) { const sf = this.socketFrame(v); if (sf) return new THREE.Vector3().setFromMatrixPosition(sf); return this.origin.clone(); }
    if (typeof v === "string" && v.startsWith("@")) { const a = this.anchor(v.slice(1)); if (a) return a; return this.origin.clone(); }
    return this.localPoint(v || [0, 0, 0]).applyMatrix4(this.originM);
  }
  frameAt(point, aim, rot) {
    const p = this.worldPoint(point);
    let m;
    if (aim != null) { const a = this.worldPoint(aim); if (a.distanceTo(p) > 1e-3) { const look = new THREE.Matrix4().lookAt(p, a, new THREE.Vector3(0, 1, 0)); m = new THREE.Matrix4().makeRotationFromEuler(new THREE.Euler(-Math.PI / 2, 0, 0)); m.premultiply(look); } else m = new THREE.Matrix4(); }
    else m = new THREE.Matrix4();
    if (rot) m.multiply(new THREE.Matrix4().makeRotationFromEuler(new THREE.Euler(rot[0] * DEG, rot[1] * DEG, rot[2] * DEG, "XYZ")));
    m.setPosition(p);
    return m;
  }
  falloff(radius) { if (!radius) return 1; return Math.min(Math.max(1 - this.camera.position.distanceTo(this.origin) / radius, 0), 1); }
  buildLayers() {
    for (const l of this.layers) l.dispose(); this.layers = [];
    this.layerFrames = {}; this.layerSpines = {}; this.needsDepthPass = false;
    const ground = ((this.preset || {}).booth || {}).ground || "Ground";
    const level = TIER_RANK[Q.detail] ? Q.detail : null, tiers = level ? autoTiers(this.preset.layers) : {};
    const active = [];
    let index = -1;
    for (const raw of this.preset.layers || []) {
      index += 1;
      const el = layerAtLevel(withMaterial(raw, ground), level, tiers[index]); if (!el) continue;
      if (this.isMuted(el.name)) continue;
      active.push(el);
    }
    for (const el of topoSortLayers(active)) {
      const K = KINDS[el.kind]; if (K) this.layers.push(new K(this, el));
    }
  }
  isMuted(name) { if (!name) return false; for (const m of this.muted) { if (m.endsWith("*") ? name.startsWith(m.slice(0, -1)) : name === m) return true; } return false; }
  orbitState() { if (!this.orbits) this.orbits = {}; return this.orbits[this.view] || (this.orbits[this.view] = { yaw: 0, pitch: 0, dolly: 1, pan: new THREE.Vector3() }); }
  orbit(dYaw, dPitch) { const o = this.orbitState(); o.yaw += dYaw; o.pitch = Math.max(-1.4, Math.min(1.4, o.pitch + dPitch)); }
  dolly(k) { const o = this.orbitState(); o.dolly = Math.max(0.15, Math.min(6, o.dolly * k)); }
  pan(dx, dy) { const o = this.orbitState(); const right = new THREE.Vector3().setFromMatrixColumn(this.camera.matrixWorld, 0), up = new THREE.Vector3().setFromMatrixColumn(this.camera.matrixWorld, 1); o.pan.addScaledVector(right, dx).addScaledVector(up, dy); }
  resetOrbit() { if (this.orbits) delete this.orbits[this.view]; }
  applyOrbit(f) {
    const o = this.orbits && this.orbits[this.view]; if (!o || (o.yaw === 0 && o.pitch === 0 && o.dolly === 1 && o.pan.lengthSq() === 0)) return f;
    const look = f.look.clone().add(o.pan); const rel = f.pos.clone().sub(f.look);
    const r = rel.length() * o.dolly; const sph = new THREE.Spherical().setFromVector3(rel);
    sph.theta += o.yaw; sph.phi = Math.max(0.05, Math.min(Math.PI - 0.05, sph.phi + o.pitch)); sph.radius = r;
    return { pos: look.clone().add(new THREE.Vector3().setFromSpherical(sph)), look, fov: f.fov, roll: f.roll || 0, handheld: f.handheld || null, rackFocus: f.rackFocus || null };
  }
  enterFree() {
    const cur = this.viewAt(this.time);
    const dir = cur.look.clone().sub(cur.pos).normalize();
    this.free = { pos: cur.pos.clone(), yaw: Math.atan2(dir.x, dir.z), pitch: Math.asin(Math.max(-1, Math.min(1, dir.y))), fov: cur.fov, speed: 40 };
    this.view = "free";
  }
  freeLook(dYaw, dPitch) { if (!this.free) return; this.free.yaw += dYaw; this.free.pitch = Math.max(-1.5, Math.min(1.5, this.free.pitch + dPitch)); }
  freeMove(keys, dt) {
    const f = this.free; if (!f) return false;
    const sp = f.speed * (keys.fast ? 3 : 1) * dt;
    const fwd = new THREE.Vector3(Math.sin(f.yaw) * Math.cos(f.pitch), Math.sin(f.pitch), Math.cos(f.yaw) * Math.cos(f.pitch));
    const right = new THREE.Vector3().crossVectors(fwd, new THREE.Vector3(0, 1, 0)).normalize();
    let moved = false;
    if (keys.w) { f.pos.addScaledVector(fwd, sp); moved = true; } if (keys.s) { f.pos.addScaledVector(fwd, -sp); moved = true; }
    if (keys.d) { f.pos.addScaledVector(right, sp); moved = true; } if (keys.a) { f.pos.addScaledVector(right, -sp); moved = true; }
    if (keys.e) { f.pos.y += sp; moved = true; } if (keys.q) { f.pos.y -= sp; moved = true; }
    return moved;
  }
  viewAt(t) {
    if (this.view === "free" && this.free) {
      const f = this.free; const dir = new THREE.Vector3(Math.sin(f.yaw) * Math.cos(f.pitch), Math.sin(f.pitch), Math.cos(f.yaw) * Math.cos(f.pitch));
      return { pos: f.pos.clone(), look: f.pos.clone().add(dir), fov: f.fov, roll: 0, handheld: null, rackFocus: null };
    }
    const v = this.views[this.view] || this.views.hero || { pos: [-15, 5, -24], look: [0, 7, 0], fov: 66 };
    const applyTurntable = (f) => {
      const deg = this.turntableOrbitDeg;
      if (!deg) return f;
      const dur = Math.max((this.preset && this.preset.duration) || 5, 1e-3);
      const u = Math.min(1, Math.max(0, t / dur));
      const ease = u * u * (3 - 2 * u);
      const yaw = (ease - 0.5) * deg * DEG;
      const rel = f.pos.clone().sub(f.look).applyAxisAngle(new THREE.Vector3(0, 1, 0), yaw);
      return { pos: f.look.clone().add(rel), look: f.look, fov: f.fov, roll: f.roll || 0, handheld: f.handheld || null, rackFocus: f.rackFocus || null };
    };
    const frame = (pos, look, fov, roll) => this.applyOrbit(applyTurntable({
      pos: v3(pos).applyMatrix4(this.originM),
      look: v3(look).applyMatrix4(this.originM),
      fov: fov || 70,
      roll: roll || 0,
      handheld: v.handheld || null,
      rackFocus: v.rackFocus || null,
    }));
    if (!v.path) return frame(v.pos, v.look, v.fov, v.roll || 0);
    const k = v.path; if (t <= k[0].t) return frame(k[0].pos, k[0].look, k[0].fov, k[0].roll || 0);
    if (t >= k[k.length - 1].t) { const l = k[k.length - 1]; return frame(l.pos, l.look, l.fov, l.roll || 0); }
    for (let i = 0; i < k.length - 1; i++) {
      const a = k[i], b = k[i + 1];
      if (t <= b.t) {
        const rawU = (t - a.t) / Math.max(b.t - a.t, 1e-3);
        const smU = rawU * rawU * (3 - 2 * rawU);
        const fovNow = (a.fov || 70) + ((b.fov || 70) - (a.fov || 70)) * smU;
        const rollNow = (a.roll || 0) + ((b.roll || 0) - (a.roll || 0)) * smU;
        if (v.pathMode === "catmull" && k.length >= 2) {
          const uGlob = (i + rawU) / (k.length - 1);
          const posPts = k.map((kp) => kp.pos);
          const lookPts = k.map((kp) => kp.look);
          return frame(evalCatmullRom3(posPts, uGlob, false), evalCatmullRom3(lookPts, uGlob, false), fovNow, rollNow);
        }
        return frame(v3(a.pos).lerp(v3(b.pos), smU).toArray(), v3(a.look).lerp(v3(b.look), smU).toArray(), fovNow, rollNow);
      }
    }
    const l = k[k.length - 1]; return frame(l.pos, l.look, l.fov, l.roll || 0);
  }
  applyCamera(t) {
    const v = this.viewAt(t);
    this.camera.position.copy(v.pos); this.camera.lookAt(v.look); this.camera.fov = v.fov + this.feel.fov; this.camera.updateProjectionMatrix();
    if (v.roll) this.camera.rotateZ(v.roll * DEG);
    if (v.handheld) {
      const hh = v.handheld;
      const amp = (typeof hh === "number" ? hh : (hh.amp == null ? 0.35 : hh.amp)) * DEG;
      const freq = (hh && typeof hh === "object" && typeof hh.freq === "number") ? hh.freq : 1.6;
      this.camera.rotateX(this.noiseAt(t * freq, 1.7) * amp);
      this.camera.rotateY(this.noiseAt(t * freq, 5.3) * amp);
      this.camera.rotateZ(this.noiseAt(t * freq, 8.9) * amp * 0.45);
    }
    if (typeof v.rackFocus === "string" && this.layerFrames && this.layerFrames[v.rackFocus]) {
      const targetPos = new THREE.Vector3().setFromMatrixPosition(this.layerFrames[v.rackFocus]);
      if (this.world) this.world.dofFocus = Math.max(1, this.camera.position.distanceTo(targetPos));
    }
    if (this.feel.kickX || this.feel.kickY) { this.camera.rotateX(this.feel.kickY * DEG); this.camera.rotateY(this.feel.kickX * DEG); }
    if (this.feel.shake > 0.001) { const s = this.feel.shake * DEG, tt = t * 22; this.camera.rotateX(this.noiseAt(tt, 0.3) * s); this.camera.rotateY(this.noiseAt(tt, 4.1) * s); this.camera.rotateZ(this.noiseAt(tt, 9.7) * s * 0.6); }
    this.camera.aspect = this.canvas.width / this.canvas.height; this.camera.updateProjectionMatrix();
  }
  evalSubframe(subT) {
    const prevT = this.time;
    this.time = subT;
    this.pose(subT); this.actor.group.updateMatrixWorld(true); updateStageSilhouettes(this, subT);
    this.feel.shake = 0; this.feel.fov = 0; this.feel.kickX = 0; this.feel.kickY = 0;
    this.post = this.freshPost(); this.world = this.freshWorld(); this.lensOverlays = []; this.lensFlares = [];
    for (const l of this.layers) l.update(subT, 0, true);
    this.applyWorld();
    if (this.peek) for (const l of this.layers) if (l.el && l.el.name !== this.peek) hideLayer(l);
    this.applyCamera(subT);
    this.time = prevT;
  }
  noiseAt(x, y) { return Math.sin(x * 1.3 + y * 7.1) * 0.5 + Math.sin(x * 2.9 + y * 3.3) * 0.3 + Math.sin(x * 5.7 + y) * 0.2; }
  warpAt(t) {
    const w = this.preset.timewarp; if (!Array.isArray(w) || w.length === 0) return 1;
    if (t <= w[0][0]) return w[0][0] > 0 && t < w[0][0] ? 1 : w[0][1];
    for (let i = 0; i < w.length - 1; i++) { const a = w[i], b = w[i + 1]; if (t <= b[0]) return a[1] + (b[1] - a[1]) * ((t - a[0]) / Math.max(1e-6, b[0] - a[0])); }
    return t > w[w.length - 1][0] ? 1 : w[w.length - 1][1];
  }
  step(dt) {
    if (this.finished) return;
    if (this.holdLeft > 0) {
      this.holdLeft -= dt / (this.record ? 1 : (this.holdScale || 1));
      this.frameTime = this.time + Math.min(this.holdSpan, (this.holdLen - Math.max(0, this.holdLeft)) * this.holdSpan / this.holdLen);
      this.render(0, true);
      if (this.holdLeft > 0) return;
      this.holdUntil = null; this.frameTime = null;
    }
    this.frameTime = null;
    let d = this.frozen ? 0 : dt * this.timeScale * this.warpAt(this.time);
    let t = this.time + d;
    if (this.target != null && t >= this.target) { d = Math.max(0, this.target - this.time); t = this.target; this.target = null; this.frozen = true; }
    for (const h of this.preset.hitstop || []) { if (this.time < h.at && t >= h.at) { t = h.at; d = h.at - this.time; this.holdLen = h.hold || 0.08; this.holdSpan = Math.min(this.holdLen, h.span || this.holdLen); this.holdLeft = this.holdLen; this.holdUntil = 1;
      (this.heldWindows = this.heldWindows || []).push({ at: h.at, len: this.holdSpan }); break; } }
    this.time = t;
    this.render(d, false);
    if (t >= (this.preset.duration || 5)) this.finished = true;
  }
  render(d, frozen) {
    const t = this.time;
    this.pose(t); this.actor.group.updateMatrixWorld(true); updateStageSilhouettes(this, t);
    this.feel.shake = 0; this.feel.fov = 0; this.feel.kickX = 0; this.feel.kickY = 0; this.post = this.freshPost(); this.plate = null; this.frame = null;
    this.world = this.freshWorld(); this.lensOverlays = []; this.lensFlares = [];
    let alive = 0;
    for (const l of this.layers) alive += l.update(t, d, frozen || this.frozen) || 0;
    this.alive = alive;
    this.applyWorld();
    if (this.peek) for (const l of this.layers) if (l.el && l.el.name !== this.peek) hideLayer(l);
    this.applyCamera(t, d);
    this.draw();
  }
  layersAt(px, py, radius = 70) {
    const w = this.canvas.width, h = this.canvas.height; const out = [];
    for (const l of this.layers) {
      const el = l.el; if (!el) continue;
      const kind = el.kind; let p = null;
      if (kind === "beam" || kind === "trail") { const a = this.worldPoint(el.from || el.target || [0, 0, 0]), b = this.worldPoint(el.to || [0, 1, 0]); p = a.clone().lerp(b, 0.5); }
      else if (["sprite", "light", "mesh", "decal", "debris", "sound"].includes(kind)) p = this.worldPoint(el.point || [0, 0, 0]);
      if (!p) continue;
      const live = l.live ? l.live.length > 0 : (l.mesh ? l.mesh.visible : (l.light ? l.light.visible : (l.strips ? l.strips.some((s) => s.mesh.visible) : false)));
      const v = p.clone().project(this.camera); if (v.z > 1) continue;
      const sx = (v.x + 1) / 2 * w, sy = (1 - v.y) / 2 * h; const dpx = Math.hypot(sx - px, sy - py);
      if (dpx <= radius) out.push({ name: el.name, kind, dist: Math.round(dpx), live, x: Math.round(sx), y: Math.round(sy) });
    }
    return out.sort((a, b) => (b.live - a.live) || (a.dist - b.dist));
  }
  reload(bundle) {
    const t = this.time, wasFrozen = this.frozen;
    this.bundle = bundle; this.preset = bundle.preset; this.palette = this.preset.palette || {}; this.points = this.preset.points || {};
    if (bundle.views) this.views = bundle.views;
    const reloadSky = this.resolvedSky || ((this.preset || {}).booth || {}).sky || "night";
    const reloadCalSky = reloadSky === "studio_dark" ? "night" : (reloadSky === "studio_light" ? "day" : reloadSky);
    this.calFrom = applyCalibration(bundle.calibration, reloadCalSky);
    this.metrics.cal = { ...CAL }; this.metrics.cal_from = this.calFrom;
    for (const l of this.layers) l.dispose(); this.layers = [];
    this.seek(Math.min(t, this.preset.duration || 5)); this.frozen = wasFrozen; if (!wasFrozen) this.render(0, false);
  }
  seek(t) {
    this.time = 0; this.finished = false; this.holdUntil = null; this.holdLeft = 0; this.frameTime = null; this.heldWindows = []; this.target = null; this.frozen = false;
    this.buildLayers();
    const dt = 1 / 60; const wasMute = this.muteSound; this.muteSound = true;
    const sub = (d) => { this.time += d; this.pose(this.time); this.actor.group.updateMatrixWorld(true); updateStageSilhouettes(this, this.time); this.feel.shake = 0; this.feel.fov = 0; this.feel.kickX = 0; this.feel.kickY = 0; this.post = this.freshPost(); this.world = this.freshWorld(); this.lensOverlays = []; this.lensFlares = []; for (const l of this.layers) l.update(this.time, d, false); };
    while (this.time + dt <= t) sub(dt);
    if (t - this.time > 1e-4) sub(t - this.time);
    this.muteSound = wasMute; this.frozen = true; this.render(0, true);
  }
  setupPost() { setupPostFor(this); }
  frameData(f) { return frameDataFor(this, f); }
  noFrameObjects() { return noFrameObjectsFor(this); }
  envMap() {
    if (this.envTex) return this.envTex;
    if (!this.isStudioSky || typeof document === "undefined") return envMapFor(this);
    // Museum-grade studio softbox PMREM v2: dual cool-key + warm-fill overhead strips + subtle horizon rim
    // for tactile brass, 24k gold, obsidian basalt, liquid chrome, and glazed porcelain reflections.
    const dark = this.skyName === "studio_dark";
    const c = document.createElement("canvas"); c.width = 512; c.height = 256;
    const g = c.getContext("2d");
    const gr = g.createLinearGradient(0, 0, 0, 256);
    if (dark) {
      gr.addColorStop(0.0, "#080b14");
      gr.addColorStop(0.28, "#131a2c");
      gr.addColorStop(0.47, "#283654");
      gr.addColorStop(0.50, "#3a4c72");
      gr.addColorStop(0.53, "#121724");
      gr.addColorStop(1.0, "#06080d");
    } else {
      gr.addColorStop(0.0, "#c2cbd8");
      gr.addColorStop(0.32, "#edf2f9");
      gr.addColorStop(0.49, "#ffffff");
      gr.addColorStop(0.54, "#b8c1ce");
      gr.addColorStop(1.0, "#949dab");
    }
    g.fillStyle = gr; g.fillRect(0, 0, 512, 256);
    const softStrip = (x, y, w, h, rgb, peakA) => {
      const sg = g.createLinearGradient(x, y, x + w, y);
      sg.addColorStop(0.0, `rgba(${rgb},0)`);
      sg.addColorStop(0.18, `rgba(${rgb},${peakA})`);
      sg.addColorStop(0.82, `rgba(${rgb},${peakA})`);
      sg.addColorStop(1.0, `rgba(${rgb},0)`);
      g.fillStyle = sg;
      g.fillRect(x, y, w, h);
    };
    if (dark) {
      // Crisp cool-key overhead softbox + warm-fill overhead softbox for dual-temperature metallic highlights
      softStrip(36, 22, 168, 22, "236,246,255", 0.96);   // crisp cool-white key softbox
      softStrip(276, 28, 164, 22, "255,238,208", 0.90);  // warm champagne-gold fill softbox
      softStrip(160, 62, 140, 12, "185,216,255", 0.56);  // secondary zenith kicker
      // Subtle horizon specular rim ribbons with negative-fill breaks for liquid chrome & porcelain curvature
      softStrip(18, 118, 146, 10, "176,204,248", 0.68);
      softStrip(220, 118, 152, 10, "255,226,188", 0.54);
      softStrip(404, 120, 96, 8, "152,186,238", 0.58);
      // Soft glossy studio floor bounce so downward-facing curves retain sculptural form
      softStrip(30, 174, 452, 18, "76,94,132", 0.34);
    } else {
      softStrip(42, 18, 192, 26, "255,255,255", 0.98);   // bright cool overhead cove
      softStrip(284, 26, 176, 24, "255,248,236", 0.92);  // warm ivory architectural fill
      softStrip(120, 114, 150, 12, "235,244,255", 0.72); // crisp horizon specular ribbon
      // Studio negative-fill contrast flags (gives porcelain & brass sharp dark reflection edges)
      softStrip(206, 84, 62, 46, "56,64,78", 0.42);
      softStrip(434, 88, 54, 42, "62,70,84", 0.36);
    }
    const t = new THREE.CanvasTexture(c);
    t.mapping = THREE.EquirectangularReflectionMapping;
    t.colorSpace = THREE.SRGBColorSpace;
    const pm = new THREE.PMREMGenerator(this.renderer);
    this.envTex = pm.fromEquirectangular(t).texture;
    pm.dispose(); t.dispose();
    return this.envTex;
  }
  subjectMask(energy, sil) { return subjectMaskFor(this, energy, sil); }
  frameOnSubject(f, energy, sil) { frameOnSubjectFor(this, f, energy, sil); }
  frameCamera(f, data) { frameCameraFor(this, f, data); }
  blitFrame() { blitFrameFor(this); }
  warmFrame() { warmFrameFor(this); }
  drawComic() { drawComicFor(this); }
  drawFrame() { drawFrameFor(this); }
  drawLens() { drawLensFor(this); }
  draw() { drawFor(this); }
  capturePng() { return this.captureJpeg(1, "image/png"); }
  captureJpeg(quality = 0.92, type = "image/jpeg") { return captureJpegFor(this, quality, type); }
  sampleMetrics() { sampleMetricsFor(this); }
}

// ---------------------------------------------------------------- metrics summary + gate
export function summarize(frames, preset, viewName, moving) {
  const raw = frames.map((f) => f.mean);
  const means = raw.map((_, i) => { let s = 0, n = 0; for (let k = -2; k <= 2; k++) { const j = i + k; if (j >= 0 && j < raw.length) { s += raw[j]; n++; } } return s / n; });
  const peakI = means.indexOf(Math.max(...means)); const peak = means[peakI] || 0;
  const hits = preset.hits || (preset.hitstop || []).map((h) => h.at);
  const extraPeaks = [];
  let valley = means[0] || 0;
  for (let i = 1; i < means.length - 1; i++) {
    valley = Math.min(valley, means[i]);
    const isMax = means[i] > means[i - 1] && means[i] >= means[i + 1];
    let after = means[i], j = i + 1;
    for (; j < means.length && means[j] <= means[i]; j++) if (!hits.some((h) => frames[j].t >= h - 0.4 && frames[j].t < h)) after = Math.min(after, means[j]);
    const falls = j >= means.length || means[i] - after > 0.12 * peak;
    if (isMax && falls && means[i] - valley > 0.12 * peak && i !== peakI) {
      const t = frames[i].t;
      const explained = hits.some((h) => t >= h - 0.1 && t <= h + 0.7) || Math.abs(frames[peakI].t - t) < 0.7 || means[i] < 0.5 * peak;
      if (!explained && (!extraPeaks.length || t - extraPeaks[extraPeaks.length - 1] > 0.3)) extraPeaks.push(+t.toFixed(2));
      valley = means[i];
    }
    if (isMax) valley = means[i];
  }
  const maxCov = Math.max(...frames.map((f) => f.coverage));
  const flashWindows = (preset.layers || []).filter((l) => l.kind === "impact").map((l) => [l.at || 0, (l.at || 0) + (l.life || 0.1) + 0.05]);
  const inFlash = (t) => flashWindows.some(([a, b]) => t >= a && t <= b);
  const huePresence = new Array(12).fill(0); for (const f of frames) if (!inFlash(f.t)) f.hues.forEach((v, i) => { huePresence[i] = Math.max(huePresence[i], v); });
  const hueCount = huePresence.filter((v) => v > 0.08).length;
  const maxHot = Math.max(...frames.filter((f) => !inFlash(f.t)).map((f) => f.hot), 0);
  const frameLayers = (preset.layers || []).filter((l) => l.kind === "impact" && (l.style === "frame" || l.style === "comic" || l.style === "anime" || l.image));
  const stops = preset.hitstop || [];
  const impactHits = stops.length ? stops.map((s) => s.at) : hits;
  const seqStarts = frameLayers.filter((l) => !frameLayers.some((o) => o !== l && Math.abs((o.at || 0) + (o.life || 0.08) - (l.at || 0)) < 0.011)).map((l) => l.at || 0);
  const framesOffHit = seqStarts.filter((t) => !impactHits.some((h) => t >= h - 0.06 && t <= h + 0.12)).map((t) => +t.toFixed(2));
  const framesOutside = frameLayers.filter((l) => !stops.some((s) => (l.at || 0) >= s.at - 0.06 && (l.at || 0) + (l.life || 0.08) <= s.at + (s.span || s.hold || 0.08) + 0.06)).map((l) => l.name);
  const calm = frames.filter((f) => !inFlash(f.t));
  const base = calm.length ? Math.min(...calm.map((f) => f.mean)) : 0, bgCov = calm.length ? Math.min(...calm.map((f) => f.coverage)) : 0;
  const cov = (f) => (f.fpx != null ? f.fpx / (64 * 36) : Math.max(0, f.coverage - bgCov));
  const live = calm.filter((f) => cov(f) > 0.004);
  let fadeAt = null, popAt = null;
  if (live.length >= 8) {
    const t0 = live[0].t, t1 = live[live.length - 1].t, tail = live.filter((f) => f.t >= t0 + 0.7 * (t1 - t0));
    if (tail.length >= 4) {
      const m0 = Math.max(tail[0].mean - base, 1e-3), c0 = Math.max(cov(tail[0]), 1e-4);
      for (const f of tail) if (fadeAt == null && (f.mean - base) / m0 < 0.5 && cov(f) / c0 > 0.8) fadeAt = +f.t.toFixed(2);
      const after = calm.filter((f) => f.t >= tail[0].t);
      for (let i = 1; i < after.length; i++) if (popAt == null && cov(after[i - 1]) - cov(after[i]) > 0.6 * c0 && cov(after[i - 1]) > 0.01) popAt = +after[i].t.toFixed(2);
    }
  }
  const fx = calm.filter((f) => f.focal != null), fmax = Math.max(0, ...fx.map((f) => f.fpx || 0));
  const big = fx.filter((f) => (f.fpx || 0) >= 0.5 * fmax).map((f) => f.focal).sort((a, b) => a - b);
  const focalMed = big.length ? big[Math.floor(big.length / 2)] : null;
  const slow = [];
  for (const h of hits) {
    let held = 0;
    const mine = flashWindows.filter(([a]) => a >= h - 0.06 && a <= h + 0.12);
    if (mine.length) {
      let end = Math.min(...mine.map(([a]) => a)); for (const [a, b] of [...flashWindows].sort((x, y) => x[0] - y[0])) if (a <= end + 0.02 && b > end) end = b;
      held = Math.max(0, end - h);
    }
    const nextHit = Math.min(...hits.filter((x) => x > h + 0.02), Infinity), stop = Math.min(h + 0.35 + held, nextHit - 0.02);
    const pre = calm.filter((f) => f.t >= h - 0.4 && f.t <= h - 0.02), post = calm.filter((f) => f.t >= h && f.t <= stop);
    if (pre.length < 2 || post.length < 2) continue;
    const lo = Math.min(...pre.map((f) => f.mean)), hi = Math.max(...post.map((f) => f.mean)); if (hi - lo < 4) continue;
    const ramp = calm.filter((f) => f.t >= h - 0.4 && f.t <= stop);
    const t90 = ramp.find((f) => f.mean >= lo + 0.9 * (hi - lo)); if (!t90) continue;
    const below = ramp.filter((f) => f.t < t90.t && f.mean < lo + 0.1 * (hi - lo)), t10 = below.length ? below[below.length - 1] : null;
    const hidden = t10 && held > 0 ? Math.max(0, Math.min(t90.t, h + held) - Math.max(t10.t, h)) : 0;
    const late = t10 ? t90.t - t10.t - hidden : 0;
    if (t10 && late > 0.15) slow.push(`${+h.toFixed(2)}: ${+late.toFixed(2)} s` + (hidden > 0 ? ` (+${+hidden.toFixed(2)} s under frames)` : ""));
  }
  const cutFrames = frames.filter((f) => f.cut && f.cut.samples >= 4);
  const cutMiss = [...new Set(cutFrames.filter((f) => f.cut.on < 0.6).map((f) => `${f.cut.frame} ${f.cut.on}`))];
  const cutSeen = [...new Set(cutFrames.map((f) => f.cut.frame))].length;
  const sfs = frames.filter((f) => f.sf != null).map((f) => f.sf).sort((a, b) => a - b);
  const fillMed = sfs.length ? sfs[Math.floor(sfs.length / 2)] : null;
  const FRAMES_FILL_MIN = 0.2;
  const FRAMES_ON_SCREEN_MIN = 0.03;
  const boothViews = ((preset.booth || {}).views || []);
  const askView = !boothViews.length || boothViews.includes("hero") ? "hero" : boothViews[0];
  const onScreenAsked = viewName === askView && !moving;
  const seenCov = (f) => cov(f) + (f.dpx != null ? f.dpx / (64 * 36) : 0);
  const offScreen = [];
  if (onScreenAsked) {
    for (const t0 of seqStarts) {
      const seq = frameLayers.filter((l) => (l.at || 0) >= t0 - 0.011 && (l.at || 0) <= t0 + 0.6);
      if (!seq.some((l) => (l.camera || "closeup") !== "none")) continue;
      const pre = calm.filter((f) => f.t >= t0 - 1.0 && f.t <= t0 - 0.02).map(seenCov);
      const seen = pre.length ? Math.max(...pre) : 0;
      if (seen < FRAMES_ON_SCREEN_MIN) offScreen.push(`${+t0.toFixed(2)}: ${+seen.toFixed(3)}`);
    }
  }
  const checks = [
    { name: "frames_at_hits", ok: framesOffHit.length === 0, value: framesOffHit, limit: "impact frames are optional; a frame sequence starts ON a hit (a hitstop's, else a declared hit)", fix: "move the sequence to its hit's time - or drop it: not every hit needs frames (the owner, 2026-10-25)" },
    { name: "frames_in_hitstop", ok: framesOutside.length === 0, value: framesOutside, limit: "every impact frame inside a hitstop window", fix: "the clock holds on an impact frame: add hitstop {at, hold} covering the frames" },
    { name: "one_peak_per_hit", ok: moving || extraPeaks.length === 0, value: moving ? "n/a (moving camera)" : extraPeaks, limit: "intensity only falls after a hit (declare the hits in preset.hits); judged from static views only", fix: "a layer brightens with no hit there: move it earlier, shorten it, or declare the hit" },
    { name: "readable", ok: maxCov >= 0.03, value: maxCov, limit: ">= 3% of the frame at its biggest", fix: "too small from this camera: scale the hit's flash / body up, or bring it closer" },
    { name: "palette", ok: hueCount <= 4, value: hueCount, limit: "<= 4 hues on screen", fix: "a colour outside the palette: use palette names, drop the stray hue" },
    { name: "frames_draw_cut", ok: cutMiss.length === 0, value: cutMiss.length ? cutMiss : cutSeen, limit: ">= 60% of the slash's centreline drawn (white core / accent) in every frame that strokes the cut", fix: "the frame camera loses the arc or the stroke is under something: camera \"cut\", draw.slash >= 1, the arc alive and full size at the hit" },
    { name: "dissipates", ok: moving || (fadeAt == null && popAt == null), value: moving ? "n/a (moving camera)" : { fade: fadeAt, pop: popAt }, limit: "the tail breaks down (coverage falls with the light), never a plain opacity fade or a one-frame pop; judged from static views", fix: "dissolve instead of fading: erode [start, 1] on meshes (or kit vfx animepass), sprites shrinking / scattering at the end, a sweep tail on arcs; a pop: overlap the last layers' ends" },
    { name: "focal", ok: moving || focalMed == null || focalMed >= 0.45, value: moving ? "n/a (moving camera)" : focalMed, limit: "in its biggest moments >= 45 % of the effect in ONE connected shape (a clear focal point); judged from static views", fix: "scattered clutter: fewer, bigger shapes; group the particles round the main form; drop layers that compete with it" },
    { name: "strike_snap", ok: slow.length === 0, value: slow, limit: "at each hit the light climbs 10 -> 90 % within 0.15 s (prepare long, STRIKE in a frame)", fix: "a slow ramp into the hit: start the hit layers AT the hit with their peak in the first 1-3 frames (front-loaded curves), move the build-up before it" },
    { name: "frames_fill", ok: fillMed == null || fillMed >= FRAMES_FILL_MIN, value: fillMed, limit: `impact frames: the subject spans >= ${FRAMES_FILL_MIN} of the frame (median)`, fix: "a speck in an empty frame: this hit is too small on screen for frames - drop them (the owner, 2026-10-25: not every hit needs frames), or make the strike itself bigger in the shot; a re-framed close-up no longer lines up with the attack" },
    { name: "frames_on_screen", ok: offScreen.length === 0, value: onScreenAsked ? offScreen : viewName === askView ? "n/a (moving camera)" : `n/a (${askView} view only)`, limit: `frames that re-frame the shot cut away from a strike ON screen: the live effect (brighter or darker than the scene) >= ${FRAMES_ON_SCREEN_MIN} of the ${askView} view in the second before them`, fix: "the strike is a speck when the frames cut in (the owner, 2026-10-24: 'bad impact frames' x4): drop the frames - not every hit needs them - or draw them from the live shot (camera \"none\"), or make the strike itself big on screen before cutting away" },
    { name: "not_blown_out", ok: maxHot <= 0.35, value: maxHot, limit: "<= 35% of the frame pure white (outside declared impact frames)", fix: "additive layers stack to white: fewer / dimmer sprites near the camera, shorter flood" },
  ];
  return { view: viewName, peak: { t: frames[peakI] ? frames[peakI].t : 0, mean: +peak.toFixed(1) }, maxCoverage: maxCov, hues: huePresence.map((v) => +v.toFixed(2)), checks, frames };
}
