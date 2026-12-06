// curves.js — pure sequence, color, easing, and deterministic PRNG helpers shared by the browser VFX player.
import * as THREE from "/lib/vendor/three.module.js";

export function numAt(v, u, dflt, e) {
  if (v == null) return dflt;
  if (typeof v === "number") return v;
  const at = (q) => q[1] + (e && q[2] ? q[2] * e : 0);
  for (let i = 0; i < v.length - 1; i++) {
    const a = v[i], b = v[i + 1];
    if (u <= b[0]) {
      const k = b[0] > a[0] ? (u - a[0]) / (b[0] - a[0]) : 0;
      return at(a) + (at(b) - at(a)) * Math.min(Math.max(k, 0), 1);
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
      const k = b[0] > a[0] ? (u - a[0]) / (b[0] - a[0]) : 0;
      return rgb(a[1], palette).lerp(rgb(b[1], palette), Math.min(Math.max(k, 0), 1));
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
      const k = b[0] > a[0] ? (u - a[0]) / (b[0] - a[0]) : 0;
      return toV(a[1]).lerp(toV(b[1]), Math.min(Math.max(k, 0), 1));
    }
  }
  return toV(v[v.length - 1][1]);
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
