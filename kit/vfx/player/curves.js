// curves.js — pure sequence, color, easing, and deterministic PRNG helpers shared by the browser VFX player.
import * as THREE from "/lib/vendor/three.module.js";

const BACK_C1 = 1.70158;
const ANTICIPATE_S = 2.6;

export const EASE_NAMES = Object.freeze([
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
]);

export function evalEase(t, name) {
  t = Math.min(Math.max(t, 0), 1);
  if (!name || name === "linear") return t;
  switch (name) {
    case "quadIn": return t * t;
    case "quadOut": return 1 - (1 - t) * (1 - t);
    case "quadInOut": return t < 0.5 ? 2 * t * t : 1 - Math.pow(-2 * t + 2, 2) / 2;
    case "cubicIn": return t * t * t;
    case "cubicOut": return 1 - Math.pow(1 - t, 3);
    case "cubicInOut": return t < 0.5 ? 4 * t * t * t : 1 - Math.pow(-2 * t + 2, 3) / 2;
    case "expoIn": return t <= 0 ? 0 : Math.pow(2, 10 * t - 10);
    case "expoOut": return t >= 1 ? 1 : 1 - Math.pow(2, -10 * t);
    case "expoInOut":
      if (t <= 0) return 0;
      if (t >= 1) return 1;
      return t < 0.5 ? Math.pow(2, 20 * t - 10) / 2 : (2 - Math.pow(2, -20 * t + 10)) / 2;
    case "backIn": return (BACK_C1 + 1) * t * t * t - BACK_C1 * t * t;
    case "backOut": return 1 + (BACK_C1 + 1) * Math.pow(t - 1, 3) + BACK_C1 * Math.pow(t - 1, 2);
    case "elasticOut":
      if (t <= 0 || t >= 1) return t;
      return Math.pow(2, -10 * t) * Math.sin((t * 10 - 0.75) * (2 * Math.PI / 3)) + 1;
    case "bounceOut": {
      const n = 7.5625, d = 2.75;
      if (t < 1 / d) return n * t * t;
      if (t < 2 / d) { const x = t - 1.5 / d; return n * x * x + 0.75; }
      if (t < 2.5 / d) { const x = t - 2.25 / d; return n * x * x + 0.9375; }
      const x = t - 2.625 / d;
      return n * x * x + 0.984375;
    }
    case "snap": return t >= 1 ? 1 : 1 - Math.pow(2, -18 * t);
    case "anticipate": return (ANTICIPATE_S + 1) * t * t * t - ANTICIPATE_S * t * t;
    case "settle": return t >= 1 ? 1 : 1 - Math.exp(-7 * t) * Math.cos(9 * t);
    case "smooth": return t * t * (3 - 2 * t);
    default: return t;
  }
}

function segmentEase(a, b) {
  if (typeof a[2] === "string") return a[2];
  if (typeof b[2] === "string") return b[2];
  return null;
}

export function numAt(v, u, dflt, e) {
  if (v == null) return dflt;
  if (typeof v === "number") return v;
  const at = (q) => q[1] + (e && typeof q[2] === "number" ? q[2] * e : 0);
  for (let i = 0; i < v.length - 1; i++) {
    const a = v[i], b = v[i + 1];
    if (u <= b[0]) {
      const rawK = Math.min(Math.max(b[0] > a[0] ? (u - a[0]) / (b[0] - a[0]) : 0, 0), 1);
      const ek = evalEase(rawK, segmentEase(a, b));
      return at(a) + (at(b) - at(a)) * ek;
    }
  }
  return at(v[v.length - 1]);
}

export function isSeq(v) {
  return Array.isArray(v) && Array.isArray(v[0]);
}

export function rgb(c, palette) {
  if (typeof c === "string") c = (palette && palette[c]) || [255, 0, 255];
  return new THREE.Color(c[0] / 255, c[1] / 255, c[2] / 255);
}

export function colorAt(v, u, palette) {
  if (v == null) return new THREE.Color(1, 1, 1);
  if (!isSeq(v)) return rgb(v, palette);
  for (let i = 0; i < v.length - 1; i++) {
    const a = v[i], b = v[i + 1];
    if (u <= b[0]) {
      const rawK = Math.min(Math.max(b[0] > a[0] ? (u - a[0]) / (b[0] - a[0]) : 0, 0), 1);
      const ek = Math.min(Math.max(evalEase(rawK, segmentEase(a, b)), 0), 1);
      return rgb(a[1], palette).lerp(rgb(b[1], palette), ek);
    }
  }
  return rgb(v[v.length - 1][1], palette);
}

export function vecAt(v, u) {
  const toV = (x) => (typeof x === "number" ? new THREE.Vector3(x, x, x) : new THREE.Vector3(x[0], x[1], x[2]));
  if (typeof v === "number" || (Array.isArray(v) && typeof v[0] === "number")) return toV(v);
  for (let i = 0; i < v.length - 1; i++) {
    const a = v[i], b = v[i + 1];
    if (u <= b[0]) {
      const rawK = Math.min(Math.max(b[0] > a[0] ? (u - a[0]) / (b[0] - a[0]) : 0, 0), 1);
      const ek = evalEase(rawK, segmentEase(a, b));
      return toV(a[1]).lerp(toV(b[1]), ek);
    }
  }
  return toV(v[v.length - 1][1]);
}

export function vec2At(v, u, dflt) {
  const fallback = dflt || [0, 0];
  if (v == null) return [fallback[0], fallback[1]];
  const to2 = (x) => (typeof x === "number" ? [x, x] : [x[0] == null ? 0 : x[0], x[1] == null ? 0 : x[1]]);
  if (typeof v === "number" || (Array.isArray(v) && typeof v[0] === "number")) return to2(v);
  for (let i = 0; i < v.length - 1; i++) {
    const a = v[i], b = v[i + 1];
    if (u <= b[0]) {
      const rawK = Math.min(Math.max(b[0] > a[0] ? (u - a[0]) / (b[0] - a[0]) : 0, 0), 1);
      const ek = evalEase(rawK, segmentEase(a, b));
      const pa = to2(a[1]), pb = to2(b[1]);
      return [pa[0] + (pb[0] - pa[0]) * ek, pa[1] + (pb[1] - pa[1]) * ek];
    }
  }
  return to2(v[v.length - 1][1]);
}

export function rangeRand(v, rng) {
  if (v == null) return 0;
  if (typeof v === "number") return v;
  return v[0] + (v[1] - v[0]) * rng();
}

export function ease(k, style) {
  k = Math.min(Math.max(k, 0), 1);
  if (style === "in") return k * k;
  if (style === "linear") return k;
  if (typeof style === "string" && EASE_NAMES.includes(style)) return evalEase(k, style);
  return 1 - (1 - k) * (1 - k) * (1 - k);
}

export function mulberry(seed) {
  let a = seed >>> 0;
  return () => {
    a = (a + 0x6d2b79f5) >>> 0;
    let t = a;
    t = Math.imul(t ^ (t >>> 15), t | 1);
    t ^= t + Math.imul(t ^ (t >>> 7), t | 61);
    return ((t ^ (t >>> 14)) >>> 0) / 4294967296;
  };
}
