// layers/impact.js — screen grade, impact frames, camera shake/FOV, sound, actor highlight, and weapon glow layers.
import * as THREE from "/lib/vendor/three.module.js";
import { numAt, rgb, colorAt } from "../curves.js";
import { texture } from "./sprite.js";
import { onomatopoeia, frameDraw } from "../post.js";

export const IMPACT_MODES = Object.freeze(["flash", "invert", "bw_ink", "slash_split"]);
// Hard cap on stylized full-screen impactMode bursts (<= 2 frames at 24fps, matching VfxImpactV2.MAX_FLASH_FRAMES)
export const MAX_IMPACT_MODE_SEC = 0.085;

function applyImpactMode(p, el, t, at, k = 1) {
  const im = el.impactMode;
  if (!im || !IMPACT_MODES.includes(im)) return false;
  const dur = Math.min(Math.max(el.life || MAX_IMPACT_MODE_SEC, 1e-3), MAX_IMPACT_MODE_SEC);
  const age = t - at;
  if (age < 0 || age > dur) return true;
  const amt = Math.min(1, Math.max(0, k));
  p.post.impactMode = im;
  p.post.impactAmt = Math.max(p.post.impactAmt || 0, amt);
  if (el.tint && amt > 0) p.post.tint.lerp(rgb(el.tint, p.palette), amt);
  return true;
}

export class ScreenLayer { // feeds the post pass: brightness / contrast / saturation / tint / bloom boost
  constructor(player, el) { this.p = player; this.el = el; }
  update(t) {
    const el = this.el, p = this.p, at = el.at || 0, life = Math.max(el.life || 1, 1e-3), u = (t - at) / life;
    if (!(t >= at && u <= 1)) return 0;
    const k = p.falloff(el.radius);
    if (el.chroma != null) {
      p.post.chroma = Math.max(p.post.chroma || 0, Math.min(1, Math.max(0, numAt(el.chroma, u, 0) * k)));
    }
    if (el.impactMode && applyImpactMode(p, el, t, at, k)) return 0;
    p.post.brightness += numAt(el.brightness, u, 0) * k; p.post.contrast += numAt(el.contrast, u, 0) * k; p.post.saturation += numAt(el.saturation, u, 0) * k;
    const amt = numAt(el.tintAmount, u, 1) * k; if (el.tint && amt > 0) { p.post.tint.lerp(colorAt(el.tint, u, p.palette), amt); }
    p.post.bloom += numAt(el.bloom, u, 0) * k; p.post.blur += numAt(el.blur, u, 0) * k;
    return 0;
  }
  dispose() {}
}

export class ImpactLayer {
  constructor(player, el) {
    this.p = player; this.el = el; this.plate = el.image ? texture(player.bundle, el.image) : null;
    if (this.plate) { this.plate.wrapS = this.plate.wrapT = THREE.ClampToEdgeWrapping; }
    // a lines TEXTURE (a motif) is loaded NOW, at build time (2026-10-25: loaded on first use, the first frame of every
    // sequence drew before its texture arrived - no motif on the strike frame, only on the later beats)
    const procLines = { none: 1, fine: 1, bold: 1, both: 1, perspective: 1, cut: 1 };
    if (el.style === "frame" && typeof el.lines === "string" && !procLines[el.lines] && !el.lines.startsWith("#")) {
      this.linesTex = this.linesTex || {};
      if (!this.linesTex[el.lines]) { const t = texture(player.bundle, el.lines); if (t) t.wrapS = t.wrapT = THREE.ClampToEdgeWrapping; this.linesTex[el.lines] = t; }
    }
    if (el.text) { this.textTex = onomatopoeia(el.text, el.textFont, el.lettering || {}); player.renderer.initTexture(this.textTex); }
  }
  update(t0) {
    const el = this.el, p = this.p, at = el.at || 0, life = Math.max(el.life || 1, 1e-3);
    const t = p.frameTime == null ? t0 : p.frameTime; // impact frames run on the held clock inside a hit-stop
    if (!(t >= at && t <= at + life)) return 0;
    if (p.frameTime == null && p.heldWindows && p.heldWindows.some((w) => at >= w.at - 1e-3 && at < w.at + w.len)) return 0; // already shown during the hold
    if (this.plate) { p.plate = { tex: this.plate, alpha: 1 - (el.imageTransparency || 0) }; }
    if (el.style === "anime") { // TV-anime cut-in frames from the real scene: tone (duotone + hatch + glowing energy) | burst | sky
      const named = (v, d) => v == null ? d : v === "white" ? new THREE.Color(1, 1, 1) : v === "black" ? new THREE.Color(0, 0, 0) : rgb(v, p.palette);
      const u = Math.min(1, Math.max(0, (t - at) / life)); const k = (v, d) => (v == null ? d : numAt(v, u, d));
      p.frame = { name: el.name, comic: { anime: true, look: { tone: 0, burst: 1, sky: 2 }[el.look || "tone"] || 0,
          shadow: named(el.shadow, new THREE.Color(0.05, 0.08, 0.22)), light: named(el.light, new THREE.Color(0.62, 0.78, 1.0)), hatch: named(el.hatch, new THREE.Color(0.02, 0.03, 0.12)),
          energy: named(el.energy, new THREE.Color(1, 0.2, 0.15)), core: named(el.core, new THREE.Color(1, 0.95, 0.85)), edge: named(el.edge, new THREE.Color(0.75, 0.04, 0.06)),
          lines: named(el.linesColor, new THREE.Color(1, 1, 1)), zoom: k(el.zoom, 1) * k(el.push, 1), linesK: k(el.linesK, 1), coreSize: k(el.coreSize, 0.18),
          expose: el.expose == null ? 2.2 : el.expose },
        camera: el.camera || "closeup", focus: el.focus || [0, 0, 0], focus2: null, draw: frameDraw({}, 1) };
      return 0;
    }
    if (el.style === "comic") { // the real lit scene printed as a comic page (see drawComic)
      const named = (v, d) => v == null ? d : v === "white" ? new THREE.Color(1, 1, 1) : v === "black" ? new THREE.Color(0, 0, 0) : rgb(v, p.palette);
      if (el.text && !this.textTex) this.textTex = onomatopoeia(el.text, el.textFont, el.lettering || { band: false });
      const u = Math.min(1, Math.max(0, (t - at) / life)); const k = (v, d) => (v == null ? d : numAt(v, u, d));
      const z = Array.isArray(el.zoom) ? el.zoom : [el.zoom == null ? 1 : el.zoom, 1, 1];
      p.frame = { name: el.name, comic: { panels: Math.max(1, Math.min(3, Math.round(el.panels || 1))), slant: k(el.slant, 8), zoom: [z[0] || 1, z[1] || 1, z[2] || 1],
          halftone: el.halftone == null ? 0.011 : el.halftone, misreg: el.misreg == null ? 0.004 : el.misreg, lines: { none: 0, radial: 1, speed: 2 }[el.lines || "radial"] || 0,
          paper: named(el.paper, new THREE.Color(0.97, 0.95, 0.88)), ink: named(el.ink, new THREE.Color(0.04, 0.04, 0.06)), spot: named(el.spot, new THREE.Color(0.3, 1, 0.45)),
          spot2: named(el.spot2, new THREE.Color(1, 0.15, 0.12)), wordColor: named(el.wordColor, new THREE.Color(1, 0.86, 0.1)), balloonColor: named(el.balloonColor, new THREE.Color(1, 1, 1)),
          word: el.text ? this.textTex : null, wordPos: el.wordPos || [0.5, 0.5], wordSize: k(el.wordSize, 0.3), wordRot: k(el.wordRot, -10), balloon: !!el.balloon,
          invert: !!el.invert, push: k(el.push, 1), shake: k(el.shake, 0), expose: el.expose == null ? (p.day ? 2.0 : 3.0) : el.expose,
          skyTone: named(el.skyTone, new THREE.Color(0.55, 0.75, 1.0)) },
        camera: el.camera || "closeup", focus: el.focus || [0, 0, 0], focus2: el.focus2 == null ? null : el.focus2, draw: frameDraw({}, 1) };
      return 0;
    }
    if (el.style === "frame") { // the frame built from the scene: paper, ink silhouettes, energy as hot / marks, radial lines at the focus
      const named = (v, d) => v == null ? d : v === "white" ? new THREE.Color(1, 1, 1) : v === "black" ? new THREE.Color(0, 0, 0) : rgb(v, p.palette);
      const paper = named(el.paper, new THREE.Color(1, 1, 1)); const light = (paper.r * 0.3 + paper.g * 0.59 + paper.b * 0.11) > 0.5;
      const ink = named(el.ink, light ? new THREE.Color(0, 0, 0) : new THREE.Color(1, 1, 1));
      const accent = named(el.accent, null);
      const en = Array.isArray(el.energy) ? el.energy : [0.22, 0.8];
      const lm = el.lines == null ? "fine" : el.lines; const procedural = { none: 0, fine: 1, bold: 2, both: 3, perspective: 5, cut: 6 };
      if (el.text && !this.textTex) this.textTex = onomatopoeia(el.text, el.textFont, el.lettering || {}); // (normally made in the constructor)
      // a lines TEXTURE per key (2026-10-25: one cached texture served every frame - an effect's second motif drew its first)
      if (!(lm in procedural)) { this.linesTex = this.linesTex || {}; if (!this.linesTex[lm]) { const t = texture(p.bundle, lm); if (t) t.wrapS = t.wrapT = THREE.ClampToEdgeWrapping; this.linesTex[lm] = t; } this.lines = this.linesTex[lm]; }
      p.frame = { name: el.name, fill: el.fill, roll: el.roll, paper, ink, hot: named(el.hot, accent || ink), mark: named(el.mark, ink), lines: lm in procedural ? null : this.lines, linesMode: lm in procedural ? procedural[lm] : 4, camera: el.camera || "closeup", linesColor: named(el.linesColor, ink),
        text: el.text ? (() => { const L = el.lettering || {}; const u = Math.min(1, Math.max(0, (t - at) / life)); const k = (v, d) => (v == null ? d : numAt(v, u, d)); // a knob may be a curve over the frame's life
          return { tex: this.textTex, size: (el.textSize == null ? 0.55 : el.textSize) * k(L.scale, 1), rot: (el.textRot == null ? -12 : el.textRot) + k(L.tilt, 0), color: named(el.textColor, accent || paper), at: el.textPos === "center" || el.textPos === "band" ? el.textPos : (el.textAt || null),
          stretch: k(L.stretch, 1), squash: k(L.squash, 1), offset: k(L.offset, 0), band: L.band == null ? true : !!L.band, bandLines: k(L.bandLines, 1), bandColor: named(L.bandColor, ink), bandOffset: k(L.bandOffset, 0),
          distort: k(L.distort, 0), spot: k(L.spot, 0), reveal: k(L.reveal, 1), claws: L.claws == null ? 1 : L.claws, clawSpacing: k(L.clawSpacing, 0.16), jag: k(L.jag, 0), shatter: k(L.shatter, 0), crawl: k(L.crawl, 1),
          rough: k(L.rough, 0), drips: k(L.drips, 0), blood: named(L.blood, new THREE.Color(0.55, 0.02, 0.03)), spin: k(L.spin, 0),
          cover: !!L.cover, cutAngle: k(L.cutAngle, -18), gap: k(L.gap, 0), slide: k(L.slide, 0), cutFlash: k(L.cutFlash, 0), cardColor: named(L.cardColor, new THREE.Color(0, 0, 0)),
          split: k(L.split, 1), glint: k(L.glint, -1), trail: k(L.trail, 0), mid: this.textTex && this.textTex.userData.mid != null ? this.textTex.userData.mid : 0.49 }; })() : null, draw: frameDraw(el.draw || {}, el.exaggeration == null ? 1 : el.exaggeration), linesScale: el.linesScale == null ? 1.6 : el.linesScale, linesStrength: el.linesStrength == null ? 1 : el.linesStrength, hole: el.linesHole == null ? 0.08 : el.linesHole, focus: el.focus || el.point || "target", subject: el.subject || "actor", markT: en[0], hotT: en[1] };
      if (!el.mode) return 0;
    }
    if (el.chroma != null) {
      const cu = Math.min(1, Math.max(0, (t - at) / life));
      p.post.chroma = Math.max(p.post.chroma || 0, Math.min(1, Math.max(0, numAt(el.chroma, cu, 0))));
    }
    if (el.impactMode && applyImpactMode(p, el, t, at, 1)) return 0;
    const mode = el.mode || (el.image || el.style ? "none" : "white");
    if (mode === "none") return 0;
    if (mode === "flash") { p.post.brightness += 1; } // a flat white-out, as the engine's ColorCorrection at brightness 1
    else if (mode === "ink") { p.post.brightness += -1; p.post.contrast += 2.5; } // the anime ink frame: black world, only the hottest light stays (colour kept: the strokes carry the tint)
    else if (mode === "black") { p.post.brightness += -0.6; p.post.contrast += 3; p.post.saturation += -1; }
    else if (mode === "mono") { p.post.brightness += 0.1; p.post.contrast += 2.5; p.post.saturation += -1; }
    else if (mode === "invert") { p.post.contrast += -2; } // the negative frame: (c - 0.5) * (1 - 2) + 0.5 = 1 - c
    else { p.post.brightness += 0.9; p.post.contrast += 1.5; p.post.saturation += -0.6; }
    if (el.tint) p.post.tint.copy(rgb(el.tint, p.palette));
    return 0;
  }
  dispose() {}
}

// shake: noise of `amplitude` degrees + the KICK (VfxStage, same rule): `kick` [x, y] degrees the PICTURE jolts with the
// strike (x right, y up) under `kickCurve` (default a 0.06-of-life punch eased home) - the camera turns the other way
export const KICK_CURVE = [[0, 0], [0.06, 1], [0.35, 0.3], [1, 0]];
export class ShakeLayer {
  constructor(player, el) { this.p = player; this.el = el; }
  update(t) {
    const el = this.el, at = el.at || 0, life = Math.max(el.life || 1, 1e-3), u = (t - at) / life;
    if (t >= at && u <= 1) {
      const fall = this.p.falloff(el.radius); this.p.feel.shake += numAt(el.amplitude, u, 0) * fall;
      if (Array.isArray(el.kick)) { const k = numAt(el.kickCurve || KICK_CURVE, u, 0) * fall; this.p.feel.kickX += (el.kick[0] || 0) * k; this.p.feel.kickY -= (el.kick[1] || 0) * k; }
    }
    return 0;
  }
  dispose() {}
}

export class FovLayer {
  constructor(player, el) { this.p = player; this.el = el; }
  update(t) { const el = this.el, at = el.at || 0, life = Math.max(el.life || 1, 1e-3), u = (t - at) / life; if (t >= at && u <= 1) this.p.feel.fov += numAt(el.delta, u, 0) * this.p.falloff(el.radius); return 0; }
  dispose() {}
}

export class SoundLayer {
  constructor(player, el) { this.p = player; this.el = el; this.played = false; }
  update(t) {
    const el = this.el, p = this.p;
    if (this.played || t < (el.at || 0)) return 0;
    this.played = true;
    const url = p.bundle.sounds[el.sound]; if (!url || p.muteSound) return 0;
    try { const a = new Audio(url); a.volume = Math.min(1, (el.volume || 1) / 3); a.playbackRate = typeof el.pitch === "number" ? el.pitch : (el.pitch ? (el.pitch[0] + el.pitch[1]) / 2 : 1); a.play().catch(() => {}); } catch (e) { /* no audio */ }
    return 0;
  }
  dispose() {}
}

// highlight: Roblox's Highlight on the actor ("@body"): a flat fill blended over the body + a rim round its SILHOUETTE.
// The rim is an inflated back-face shell per part, drawn only where the body did not mark the stencil — so the joins
// between parts get no line, like Roblox's screen-space outline of the whole model.
export class HighlightLayer {
  constructor(player, el) {
    this.p = player; this.el = el; this.parts = [];
    const target = String(el.target || "").slice(1);
    const root = target === "body" ? player.actor && player.actor.group : (player.actor && player.actor[target]);
    if (!root) return;
    const meshes = []; root.traverse((o) => { if (o.isMesh && o.visible && !o.userData.hl) meshes.push(o); });
    for (const m of meshes) { const bm = m.material; bm.stencilWrite = true; bm.stencilRef = 1; bm.stencilFunc = THREE.AlwaysStencilFunc; bm.stencilZPass = THREE.ReplaceStencilOp; }
    for (const m of meshes) {
      const fill = new THREE.Mesh(m.geometry, new THREE.MeshBasicMaterial({ color: 0xffffff, transparent: true, depthWrite: false, polygonOffset: true, polygonOffsetFactor: -1, polygonOffsetUnits: -4 }));
      const rim = new THREE.Mesh(m.geometry, new THREE.MeshBasicMaterial({ color: 0xffffff, transparent: true, depthWrite: false, side: THREE.BackSide,
        stencilWrite: true, stencilRef: 1, stencilFunc: THREE.NotEqualStencilFunc, stencilFail: THREE.KeepStencilOp, stencilZFail: THREE.KeepStencilOp, stencilZPass: THREE.KeepStencilOp }));
      const sz = new THREE.Vector3(); if (!m.geometry.boundingBox) m.geometry.computeBoundingBox(); m.geometry.boundingBox.getSize(sz);
      rim.scale.set(1 + 0.14 / Math.max(sz.x, 0.05), 1 + 0.14 / Math.max(sz.y, 0.05), 1 + 0.14 / Math.max(sz.z, 0.05));
      fill.userData.hl = rim.userData.hl = true; fill.renderOrder = 12; rim.renderOrder = 11; fill.visible = rim.visible = false;
      m.add(fill); m.add(rim); this.parts.push({ fill, rim });
    }
  }
  update(t) {
    const el = this.el, p = this.p, at = el.at || 0, life = Math.max(el.life || 1, 1e-3), u = (t - at) / life, on = t >= at && u <= 1;
    for (const { fill, rim } of this.parts) {
      fill.visible = rim.visible = on; if (!on) continue;
      fill.material.color.copy(colorAt(el.fill, u, p.palette)); fill.material.opacity = 1 - numAt(el.fillTransparency, u, 0.6);
      rim.material.color.copy(colorAt(el.outline, u, p.palette)); rim.material.opacity = 1 - numAt(el.outlineTransparency, u, 0);
    }
    return 0;
  }
  dispose() { for (const { fill, rim } of this.parts) { fill.parent && fill.parent.remove(fill); rim.parent && rim.parent.remove(rim); fill.material.dispose(); rim.material.dispose(); } }
}

export class GlowLayer { // the actor's blade turns to light
  constructor(player, el) { this.p = player; this.el = el; }
  update(t) {
    const el = this.el, p = this.p, at = el.at || 0, life = Math.max(el.life || 1, 1e-3), u = (t - at) / life;
    const blade = p.actor && p.actor.blade; if (!blade) return 0;
    if (t >= at && u <= 1) { blade.material.emissive.copy(colorAt(el.color, u, p.palette)); blade.material.emissiveIntensity = 2.5; blade.material.color.set(0xffffff); }
    else { blade.material.emissiveIntensity = 0; blade.material.color.set(0xe2e6f0); }
    return 0;
  }
  dispose() { const blade = this.p.actor && this.p.actor.blade; if (blade) blade.material.emissiveIntensity = 0; }
}
