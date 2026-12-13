// post.js — bloom/ACES post-processing, comic/anime/manga impact-frame renderers, lens overlays, capture, and metrics sampling.
import * as THREE from "/lib/vendor/three.module.js";
import { numAt, colorAt, mulberry } from "./curves.js";
import { DEG, hashName } from "./pov.js";
import { texture } from "./layers/sprite.js";

const postRules = { flareMarks: () => [] };
export function configurePostRules(rules) { Object.assign(postRules, rules); }

// an onomatopoeia plate: big jagged letters drawn on a canvas (white on transparent; the shader colours them)
export function onomatopoeia(text, font, L) { // the word as a GRAPHIC: a heavy scaffold face, skewed, cut by the blade, staggered; a small subline
  L = L || {};
  const cv = document.createElement("canvas"); cv.width = 1024; cv.height = 512; const g = cv.getContext("2d");
  g.clearRect(0, 0, cv.width, cv.height); g.textAlign = "center"; g.textBaseline = "middle";
  const fam = font || "Impact, 'Arial Black', sans-serif"; const chars = Array.from(String(text).toUpperCase());
  const skew = L.skew == null ? -0.22 : L.skew, stagger = L.stagger || 0, cut = L.cut == null ? true : !!L.cut;
  let size = 400; const widthOf = () => { g.font = `900 ${size}px ${fam}`; return chars.reduce((w, ch) => w + g.measureText(ch).width + size * 0.03, 0); };
  while (widthOf() > 900 && size > 60) size -= 20;
  const rng = mulberry(hashName(text)); const cy = L.sub ? 300 : 262; const total = widthOf(); let x = 512 - total / 2;
  const drawWord = (dx, dy) => { let xx = x; let i = 0;
    for (const ch of chars) { const w = g.measureText(ch).width; const cx = xx + w / 2;
      const lag = stagger * (chars.length - 1 - i) * size * 0.16; // the trailing letters lag behind on the entry frame
      const jitter = 1 + (rng() - 0.5) * 0.08;
      g.save(); g.translate(cx + dx - lag, cy + dy + (rng() - 0.5) * size * 0.04); g.transform(1, 0, skew, 1, 0, 0); g.scale(jitter, 1 / jitter * (1 + (rng() - 0.5) * 0.06)); g.fillText(ch, 0, 0); g.restore();
      xx += w + size * 0.03; i++; } };
  g.fillStyle = "#0f0"; // the letters live in the green channel (the ghost word in red)
  if (cut) { // the blade cut: the word sliced along a diagonal, the upper half shifted a step along the cut
    const y0 = cy + size * 0.1, slope = -0.18;
    g.save(); g.beginPath(); g.moveTo(-200, y0 + slope * (-200 - 512)); g.lineTo(1300, y0 + slope * (1300 - 512)); g.lineTo(1300, -200); g.lineTo(-200, -200); g.closePath(); g.clip(); drawWord(size * 0.05, -size * 0.03); g.restore();
    g.save(); g.beginPath(); g.moveTo(-200, y0 + slope * (-200 - 512) + size * 0.035); g.lineTo(1300, y0 + slope * (1300 - 512) + size * 0.035); g.lineTo(1300, 800); g.lineTo(-200, 800); g.closePath(); g.clip(); drawWord(0, 0); g.restore();
  } else drawWord(0, 0);
  if (L.ghost) { // a ghost word (kanji, a second word) hollow behind the band, in the red channel; the shader hatches it
    const gf = L.ghostFont || "'Yu Gothic', 'Meiryo', 'MS Gothic', sans-serif"; let gs = 300; g.font = `900 ${gs}px ${gf}`;
    while (g.measureText(L.ghost).width > 980 && gs > 80) { gs -= 20; g.font = `900 ${gs}px ${gf}`; }
    g.save(); g.globalCompositeOperation = "destination-over"; g.strokeStyle = "#f00"; g.lineWidth = 10; g.lineJoin = "round"; g.strokeText(String(L.ghost), 512, 262); g.restore(); }
  if (L.sub) { // the subline: small spaced capitals above the name
    const sub = String(L.sub).toUpperCase(); const ss = Math.round(size * 0.17); g.font = `700 ${ss}px ${fam}`; const sp = ss * 0.5; g.fillStyle = "#0f0";
    const sw = Array.from(sub).reduce((w, ch) => w + g.measureText(ch).width + sp, 0); let sx = 512 - sw / 2;
    for (const ch of Array.from(sub)) { const w = g.measureText(ch).width; g.fillText(ch, sx + w / 2, cy - size * 0.62); sx += w + sp; } }
  const t = new THREE.CanvasTexture(cv); t.colorSpace = THREE.NoColorSpace; t.wrapS = t.wrapT = THREE.ClampToEdgeWrapping; t.needsUpdate = true; t.userData.mid = (512 - cy) / 512; return t;
}

// the drawing knobs of an impact frame (impact style "frame" -> draw {}); `x` = exaggeration, the master over the shape work
export function frameDraw(d, x) {
  const n = (v, def) => (v == null ? def : v);
  return { warp: n(d.warp, 1) * x, grow: n(d.grow, 1) * x, smear: n(d.smear, 1) * x, outline: n(d.outline, 1), hatch: n(d.hatch, 0), splatter: n(d.splatter, 1) * x,
    zoom: n(d.zoom, 0.04), shake: n(d.shake, 0.008), flash: n(d.flash, 0), lineart: !!d.lineart, boil: d.boil == null ? true : !!d.boil, rim: n(d.rim, 1), soot: n(d.soot, 1), mass: n(d.mass, 0), wedge: n(d.wedge, 1), star: n(d.star, 0), void: n(d.void, 0), crack: n(d.crack, 0), bolts: n(d.bolts, 0), specks: n(d.specks, 1), smoke: n(d.smoke, 0), semantic: d.semantic == null ? true : !!d.semantic, abstract: !!d.abstract,
    // the SLASH, drawn from the effect's arc meshes (impact frames v4, 2026-10-23): slash = the cut as a calligraphic
    // stroke along the arc (white core, accent body, ink edge, dry-brush breaks); split = the frame cut in two along
    // it, the far side tone-inverted; slide = that side slid along the cut (screen heights); cutSmear = the energy
    // smeared along the cut instead of away from the hit
    slash: n(d.slash, 0), split: n(d.split, 0), slide: n(d.slide, 0), cutSmear: n(d.cutSmear, 0),
    // the KANADA FLARE (research 2026-10-23: Kanada's "straight speedlines, light flares and minimalist impact frames"):
    // razor-straight lines through the hit - a long cross, short diagonals, tapering from the centre - and ghost rings
    // along one axis; white on dark paper, ink on light paper. flare = its size (screen heights)
    flare: n(d.flare, 0),
    // SELECTIVE COLOUR (R2, research: Raiden's ultimate desaturates everything but her - impossible in-engine, where
    // colour correction is global; a baked frame can): the world stays flat grey paper / ink, the effect is drawn in its
    // REAL rendered colour instead of being thresholded to ink. selective = how much of its colour comes through (0-1)
    selective: n(d.selective, 0) };
}

export const ANIME_FS = `
uniform sampler2D scene; uniform sampler2D mask; uniform float aspect; uniform vec2 focus; uniform vec2 px;
uniform float look; uniform vec3 shadowC; uniform vec3 lightC; uniform vec3 hatchC; uniform vec3 energyC; uniform vec3 coreC;
uniform vec3 edgeC; uniform vec3 linesC; uniform float zoom; uniform float linesK; uniform float coreSize; uniform float expose; uniform float seed;
varying vec2 vUv;
float hash21(vec2 p){ p = fract(p * vec2(123.34, 456.21)); p += dot(p, p + 45.32); return fract(p.x * p.y); }
vec3 tmc(vec3 c){ c *= expose; return c / (1.0 + c); }
float lum(vec3 c){ return dot(c, vec3(0.3, 0.59, 0.11)); }
// tapered radial speed lines converging on the focus: 1 inside a line
float rays(vec2 dv, float n, float r0, float width) {
  float dl = length(dv); float a = atan(dv.y, dv.x) / 6.2831853 + 0.5; float sl = a * n; float slot = floor(sl); float fr = fract(sl);
  float start = r0 + 0.25 * hash21(vec2(slot, seed));
  if (hash21(vec2(slot, seed + 5.0)) < 0.38 || dl < start) return 0.0;
  float w = width * (0.4 + hash21(vec2(slot, seed + 9.0))) * smoothstep(start, start + 0.35, dl);
  return abs(fr - 0.5) < w ? 1.0 : 0.0;
}
void main() {
  vec2 uv = vUv; vec2 dv = vec2((uv.x - focus.x) * aspect, uv.y - focus.y); float dl = length(dv);
  vec3 col;
  if (look < 0.5) { // TONE: the shot, duotoned, hatched, line-art, energy glowing in its own colour
    vec2 su = focus + (uv - focus) / zoom;
    vec3 c = tmc(texture2D(scene, su).rgb); float L = lum(c);
    col = mix(shadowC, lightC, smoothstep(0.08, 0.75, L));
    vec2 q = vec2(uv.x * aspect, uv.y) * 140.0;
    if (L < 0.42 && fract((q.x + q.y) * 0.5) < 0.35 * (1.0 - L / 0.42)) col = hatchC;
    if (L < 0.2 && fract((q.x - q.y) * 0.5) < 0.3 * (1.0 - L / 0.2)) col = hatchC;
    // line art: luminance edges, thin and dark
    vec2 st = px * 1.2 / zoom;
    float gx = lum(tmc(texture2D(scene, su + vec2(st.x, 0.0)).rgb)) - lum(tmc(texture2D(scene, su - vec2(st.x, 0.0)).rgb));
    float gy = lum(tmc(texture2D(scene, su + vec2(0.0, st.y)).rgb)) - lum(tmc(texture2D(scene, su - vec2(0.0, st.y)).rgb));
    if (length(vec2(gx, gy)) > 0.16) col = hatchC * 0.55;
    // the energy: anything bright and coloured keeps its own hue, white at the core, and glows across the frame
    float glow = 0.0; vec3 gcol = vec3(0.0);
    for (int k = 0; k < 12; k++) { float a = float(k) * 0.5236; vec2 o = su + vec2(cos(a), sin(a)) * 0.022 / zoom * (1.0 + float(k / 6));
      vec3 e = tmc(texture2D(scene, o).rgb); float ch = max(e.r, max(e.g, e.b)) - min(e.r, min(e.g, e.b)); float w = smoothstep(0.45, 0.85, lum(e)) * smoothstep(0.1, 0.35, ch + lum(e) * 0.3);
      glow += w; gcol += e * w; }
    glow /= 12.0;
    float chc = max(c.r, max(c.g, c.b)) - min(c.r, min(c.g, c.b));
    if (L > 0.5 && (chc > 0.18 || L > 0.85)) col = mix(energyC, vec3(1.0), smoothstep(0.7, 0.95, L));
    col += energyC * glow * 1.4;
    if (linesK > 0.0 && rays(dv, 120.0, 0.25, 0.08 * linesK) > 0.5) col = mix(col, linesC, 0.75);
  } else if (look < 1.5) { // BURST: a radial colour field, tapered speed lines, a white-hot core blooming out
    col = mix(coreC, edgeC, smoothstep(0.02, 0.85, dl));
    if (rays(dv, 90.0, coreSize * 0.6, 0.16 * linesK) > 0.5) col = linesC;
    float core = exp(-pow(dl / max(coreSize, 1e-3), 2.0) * 2.2);
    col = mix(col, vec3(1.0), clamp(core * 1.4, 0.0, 1.0));
    // the subject's shape, a darker cut-out inside the light (the figure in the blast)
    vec2 su = focus + (uv - focus) / zoom; vec3 m = texture2D(mask, su).rgb;
    if (max(m.r, max(m.g, m.b)) > 0.004 && core < 0.6) col = mix(col, edgeC * 0.35, 0.65);
  } else { // SKY: a sky gradient, white radial lines, a white starburst at the hit
    col = mix(lightC, shadowC, smoothstep(0.0, 1.0, uv.y));
    if (rays(dv, 70.0, coreSize * 0.5, 0.11 * linesK) > 0.5) col = linesC;
    float a = atan(dv.y, dv.x) / 6.2831853 * 14.0; float tri = abs(fract(a) - 0.5) * 2.0;
    float R = coreSize * (0.55 + 0.6 * tri * hash21(vec2(floor(a), seed + 2.0)));
    if (dl < R) col = vec3(1.0); else if (dl < R + 0.012) col = mix(col, vec3(1.0), 0.6);
  }
  gl_FragColor = vec4(col, 1.0);
}`;

export const COMIC_FS = `
uniform sampler2D scene; uniform sampler2D word; uniform float aspect; uniform vec2 focus; uniform vec2 focus2;
uniform vec3 paper; uniform vec3 ink; uniform vec3 spot; uniform vec3 spot2; uniform vec3 wordColor; uniform vec3 balloonColor;
uniform float panels; uniform float slant; uniform vec3 zoom; uniform float cell; uniform float misreg; uniform float linesMode;
uniform float wordOn; uniform vec2 wordPos; uniform float wordSize; uniform float wordRot; uniform float balloon; uniform float invert;
uniform float seed; uniform vec2 px; uniform float push; uniform vec2 shakeOff;
uniform sampler2D mask; uniform float expose; uniform vec3 skyTone;
varying vec2 vUv;
float hash21(vec2 p){ p = fract(p * vec2(123.34, 456.21)); p += dot(p, p + 45.32); return fract(p.x * p.y); }
vec3 tmc(vec3 c){ c *= expose; return c / (1.0 + c); }
float lumAt(vec2 u){ return dot(tmc(texture2D(scene, u).rgb), vec3(0.3, 0.59, 0.11)); }
float mk(vec2 u){ vec3 m = texture2D(mask, u).rgb; return max(m.r, max(m.g, m.b)) > 0.004 ? 1.0 : 0.0; }
void main() {
  vec2 uv = vUv + shakeOff; vec2 q = vec2(uv.x * aspect, uv.y);
  float sl = tan(slant); float s = q.x + (uv.y - 0.5) * sl;
  float b1 = aspect * (panels > 2.5 ? 0.37 : 0.55), b2 = aspect * 0.71;
  float pid = 0.0; float ed = 10.0;
  if (panels > 1.5) { pid = s > b1 ? 1.0 : 0.0; ed = abs(s - b1); if (panels > 2.5) { if (s > b2) pid = 2.0; ed = min(ed, abs(s - b2)); } }
  float gut = 0.011, bw = 0.0055;
  float margin = min(min(q.x, aspect - q.x), min(uv.y, 1.0 - uv.y));
  vec3 col;
  // which shot this panel shows: its centre on screen, what it frames, how close
  float zz = (pid < 0.5 ? zoom.x : pid < 1.5 ? zoom.y : zoom.z) * push;
  vec2 tgt = pid > 1.5 ? focus2 : focus;
  vec2 pc;
  if (panels < 1.5) pc = focus;
  else { float cs = pid < 0.5 ? b1 * 0.5 : (pid < 1.5 ? (panels > 2.5 ? (b1 + b2) * 0.5 : (b1 + aspect) * 0.5) : (b2 + aspect) * 0.5); pc = vec2(cs / aspect, 0.5); }
  vec2 su = tgt + (uv - pc) / zz;
  if (su.x < 0.0 || su.x > 1.0 || su.y < 0.0 || su.y > 1.0) col = paper;
  else {
    vec3 c = tmc(texture2D(scene, su).rgb); float L = dot(c, vec3(0.3, 0.59, 0.11));
    // Ben-Day halftone at 45 degrees: the darker, the bigger the ink dot
    vec2 hp = mat2(0.7071, -0.7071, 0.7071, 0.7071) * (q / cell); vec2 hc = floor(hp) + 0.5; float d = length(hp - hc);
    float obj = mk(su);
    col = paper;
    if (obj < 0.5) { // the empty page: paper, a light screen-tone of sky up top
      if (su.y > 0.45 && d < 0.26 * smoothstep(0.45, 1.0, su.y)) col = skyTone;
    } else {
      float dark = 1.0 - smoothstep(0.06, 0.5, L); // three printed tones: solid ink, Ben-Day dots, clean paper
      if (L < 0.04) col = ink; else if (d < dark * 0.64) col = ink;
    }
    // the energy printed in flat spot inks, off-register (the spot plate sampled a little to the side)
    vec2 so = su + vec2(misreg, -misreg * 0.6) / zz;
    vec3 ce = tmc(texture2D(scene, so).rgb); float Le = dot(ce, vec3(0.3, 0.59, 0.11)); float ch = max(ce.r, max(ce.g, ce.b)) - min(ce.r, min(ce.g, ce.b));
    if (Le > 0.42 && (ch > 0.16 || Le > 0.8)) {
      vec3 nc = normalize(ce + 1e-4); float a1 = dot(nc, normalize(spot + 1e-4)), a2 = dot(nc, normalize(spot2 + 1e-4));
      vec3 sp = a1 >= a2 ? spot : spot2;
      col = Le > 0.86 ? vec3(1.0) : sp;
      if (Le > 0.86 && fract((hp.x + hp.y) * 0.5) < 0.18) col = sp; // a hatch of spot through the white-hot core
    }
    // ink outlines (edges of the luminance)
    vec2 st = px * 1.6 / zz;
    float gx = -lumAt(su + vec2(-st.x, -st.y)) - 2.0 * lumAt(su + vec2(-st.x, 0.0)) - lumAt(su + vec2(-st.x, st.y)) + lumAt(su + vec2(st.x, -st.y)) + 2.0 * lumAt(su + vec2(st.x, 0.0)) + lumAt(su + vec2(st.x, st.y));
    float gy = -lumAt(su + vec2(-st.x, -st.y)) - 2.0 * lumAt(su + vec2(0.0, -st.y)) - lumAt(su + vec2(st.x, -st.y)) + lumAt(su + vec2(-st.x, st.y)) + 2.0 * lumAt(su + vec2(0.0, st.y)) + lumAt(su + vec2(st.x, st.y));
    if (length(vec2(gx, gy)) > 0.32) col = ink;
    // the silhouette: a heavy ink line where an object meets the empty page
    vec2 st2 = px * 2.6 / zz;
    float ms = mk(su + vec2(st2.x, 0.0)) + mk(su - vec2(st2.x, 0.0)) + mk(su + vec2(0.0, st2.y)) + mk(su - vec2(0.0, st2.y));
    if (ms > 0.5 && ms < 3.5) col = ink;
    // comic action lines over the shot
    vec2 dv = vec2((uv.x - pc.x) * aspect, uv.y - pc.y); float dl = length(dv);
    if (linesMode > 0.5 && linesMode < 1.5) {
      float ang = atan(dv.y, dv.x) / 6.2831853 + 0.5; float sl2 = ang * 110.0; float slot = floor(sl2); float fr = fract(sl2);
      float r0 = 0.16 + 0.22 * hash21(vec2(slot, seed));
      if (hash21(vec2(slot, seed + 3.0)) > 0.42 && dl > r0 && fr < 0.28 * min(1.0, (dl - r0) * 3.0)) col = ink;
    } else if (linesMode > 1.5) {
      vec2 r2 = mat2(cos(slant), -sin(slant), sin(slant), cos(slant)) * dv; float band = floor(r2.y * 140.0);
      float x0 = hash21(vec2(band, seed)) * 1.4 - 0.7;
      if (hash21(vec2(band, seed + 7.0)) > 0.55 && fract(r2.y * 140.0) < 0.3 && r2.x > x0 && r2.x < x0 + 0.5 + 0.6 * hash21(vec2(band, seed + 9.0))) col = ink;
    }
    if (invert > 0.5) col = vec3(1.0) - col;
  }
  // gutters and the page margin
  if (panels > 1.5) { if (ed < gut) col = paper; else if (ed < gut + bw) col = ink;
    if (margin < 0.016) col = paper; else if (margin < 0.016 + bw) col = ink; }
  // the SFX word in a spiky burst balloon, a thick outline and a block shadow
  if (wordOn > 0.5) {
    vec2 wq = vec2((uv.x - wordPos.x) * aspect, uv.y - wordPos.y); float cr = cos(wordRot), sr = sin(wordRot); wq = vec2(cr * wq.x - sr * wq.y, sr * wq.x + cr * wq.y);
    if (balloon > 0.5) {
      vec2 bq = vec2(wq.x / 2.1, wq.y); float ba = atan(bq.y, bq.x) / 6.2831853 * 18.0; float tri = abs(fract(ba) - 0.5) * 2.0;
      float R = wordSize * (0.78 + 0.34 * tri + 0.12 * hash21(vec2(floor(ba), seed + 1.0)));
      float rr = length(bq);
      if (rr < R + 0.012) col = ink; if (rr < R) col = balloonColor;
    }
    vec2 tuv = vec2(wq.x / (wordSize * 2.0), wq.y / wordSize) + 0.5; vec2 tp = vec2(0.006, 0.012) / wordSize;
    if (tuv.x > -0.1 && tuv.x < 1.1 && tuv.y > -0.2 && tuv.y < 1.2) {
      float sh = 0.0; for (int k = 1; k <= 7; k++) { vec2 o = tuv - vec2(0.9, -1.4) * tp * float(k); if (o.x > 0.0 && o.x < 1.0 && o.y > 0.0 && o.y < 1.0) sh = max(sh, texture2D(word, o).g); }
      float ol = 0.0; for (int k = 0; k < 12; k++) { float a = float(k) * 0.5236; vec2 o = tuv + vec2(cos(a), sin(a)) * tp * 1.6; if (o.x > 0.0 && o.x < 1.0 && o.y > 0.0 && o.y < 1.0) ol = max(ol, texture2D(word, o).g); }
      float g0 = (tuv.x > 0.0 && tuv.x < 1.0 && tuv.y > 0.0 && tuv.y < 1.0) ? texture2D(word, tuv).g : 0.0;
      if (sh > 0.5 || ol > 0.5) col = ink;
      if (g0 > 0.5) { col = wordColor; if (tuv.y > 0.6) col = mix(wordColor, vec3(1.0), 0.45); if (abs(tuv.x * 0.6 + tuv.y - 1.05) < 0.03) col = vec3(1.0); }
    }
  }
  col *= 0.965 + 0.035 * hash21(floor(vUv * vec2(520.0, 300.0)));
  gl_FragColor = vec4(col, 1.0);
}`;

const FRAME_FS = `uniform sampler2D sil; uniform sampler2D energy; uniform sampler2D lines; uniform vec3 paper; uniform vec3 ink; uniform vec3 hot; uniform vec3 mark; uniform vec3 linesColor;
        uniform float hotT; uniform float markT; uniform float linesMode; uniform float linesScale; uniform float linesStrength; uniform float hole; uniform float aspect; uniform vec2 focus; uniform float seed;
        uniform float warp; uniform float grow; uniform float smear; uniform float outline; uniform float hatch; uniform float splatter; uniform float zoom; uniform float shake; uniform float flash; uniform float lineart; uniform float rim; uniform float soot; uniform float mass;
        uniform vec4 segs[4]; uniform float segW[4]; uniform float segN; uniform vec2 specks[48]; uniform float speckN;
        uniform float wedge; uniform float star; uniform float voidK; uniform float crackK; uniform float boltsK; uniform float speckK; uniform float smoke; uniform float abstractK; uniform vec2 vanish; uniform float hasVanish;
        uniform sampler2D textTex; uniform float textOn; uniform vec2 textPos; uniform float textSize; uniform float textRot; uniform vec3 textColor;
        uniform float textStretch; uniform float textSquash; uniform float textOffset; uniform float bandOn; uniform float bandLines; uniform vec3 bandColor;
        uniform float textSplit; uniform float textGlint; uniform float textTrail; uniform float textMid; uniform vec3 accentColor; uniform float bandOffset;
        uniform float coverOn; uniform float cutAngle; uniform float sliceGap; uniform float sliceSlide; uniform float cutFlash; uniform vec3 cardPaper; uniform vec3 cardInk; uniform float rough; uniform float drips; uniform vec3 blood; uniform float spin; uniform float claws; uniform float clawSpacing; uniform float jag; uniform float shatter; uniform float crawl; uniform float distort; uniform float fTime; uniform float spot; uniform float reveal;
        uniform vec2 cutPts[24]; uniform float cutW[24]; uniform float cutN; uniform vec2 cutDir; uniform float slashK; uniform float splitK; uniform float splitSlide; uniform float cutSmearK; uniform float flareK; uniform float selectiveK;
        varying vec2 vUv;
        vec2 segDist(vec2 p, vec2 a, vec2 b){ vec2 ab = b - a; float t = clamp(dot(p - a, ab) / max(dot(ab, ab), 1e-6), 0.0, 1.0); return vec2(length(p - (a + ab * t)), t); }
        float hash21(vec2 p){ p = fract(p * vec2(123.34, 456.21)); p += dot(p, p + 45.32); return fract(p.x * p.y); }
        float vnoise(vec2 p){ vec2 i = floor(p), f = fract(p); vec2 u = f * f * (3.0 - 2.0 * f); float a = hash21(i), b = hash21(i + vec2(1.0, 0.0)), c = hash21(i + vec2(0.0, 1.0)), d = hash21(i + vec2(1.0, 1.0)); return mix(mix(a, b, u.x), mix(c, d, u.x), u.y); }
        float eAt(vec2 uv){ vec3 c = texture2D(energy, uv).rgb; return max(c.r, max(c.g, c.b)); }
        float sAt(vec2 uv){ return texture2D(sil, uv).r; }
        // THE CUT (impact frames v4): the slash's arc projected to the screen - cutPts carry it already extended past both
        // tips along their tangents (zero width there), so its line divides the whole frame. -> (distance, index along,
        // side +-1, the stroke's half-width there), in aspect-corrected screen units
        vec4 cutField(vec2 qw){ float best = 1e9, bi = 0.0, side = -1.0, bw = 0.0;
          for (int i = 0; i < 23; i++) { if (float(i) >= cutN - 1.0) break;
            vec2 a = vec2(cutPts[i].x * aspect, cutPts[i].y), b = vec2(cutPts[i + 1].x * aspect, cutPts[i + 1].y); vec2 sd = segDist(qw, a, b);
            if (sd.x < best) { best = sd.x; bi = float(i) + sd.y; vec2 ab = b - a; side = sign(ab.x * (qw.y - a.y) - ab.y * (qw.x - a.x)); bw = mix(cutW[i], cutW[i + 1], sd.y); } }
          return vec4(best, bi, side, bw); }
        // the full-screen name card: paper, streaks, the ghost word hatched, the name huge with a hard shadow and a split-tone face
        vec3 cardAt(vec2 p) {
          vec3 col = cardPaper;
          if (fract(p.y * 55.0 + hash21(vec2(floor(p.x * 2.5), floor(p.y * 55.0))) * 7.0) < 0.06 && hash21(vec2(floor(p.y * 55.0), floor(p.x * 4.0) + seed)) > 0.55) col = mix(cardPaper, cardInk, 0.55);
          vec2 dd = p - vec2(0.5 * aspect, 0.5); float cr = cos(textRot), sr = sin(textRot); vec2 tq = vec2(cr * dd.x - sr * dd.y, sr * dd.x + cr * dd.y);
          if (spot > 0.0) { // pull: ink speed lines converge on the word from the screen edges, the edges crushed to black
            float ang = atan(dd.y, dd.x); float K = 150.0; float slotI = floor((ang / 6.2831853 + 0.5) * K); float fs = fract((ang / 6.2831853 + 0.5) * K) - 0.5;
            float r = length(dd / vec2(1.0, 0.62)); float r0 = 0.42 + 0.22 * hash21(vec2(slotI, 7.0)); float wdt = 0.5 * clamp((r - r0) / 0.6, 0.0, 1.0) * (0.4 + hash21(vec2(slotI, 9.0)));
            if (r > r0 && abs(fs) < wdt * 0.5 && hash21(vec2(slotI, floor(fTime * 12.0))) > 0.25) col = mix(col, cardInk, 0.85 * min(1.0, spot));
            float vig = smoothstep(0.55, 1.05, length(dd / vec2(aspect * 0.5, 0.5))); col = mix(col, cardPaper, vig * min(1.0, spot)); }
          if (distort > 0.0) { // the word is alive: a heat ripple runs through it, rows glitch sideways, the whole word breathes
            tq.x += sin(tq.y * 34.0 + fTime * 46.0) * 0.006 * distort + sin(tq.y * 9.0 - fTime * 21.0) * 0.004 * distort;
            tq.y += sin(tq.x * 22.0 + fTime * 31.0) * 0.004 * distort;
            float row = floor(tq.y * 14.0 + 7.0); float tick = floor(fTime * 18.0);
            float gl = hash21(vec2(row, tick)); if (gl > 0.78) tq.x += (hash21(vec2(row, tick + 3.0)) - 0.5) * 0.11 * distort;
            tq *= 1.0 + sin(fTime * 9.0) * 0.012 * distort; }
          tq = vec2((tq.x - textOffset) / textStretch, tq.y / textSquash);
          vec2 tuv = tq / vec2(textSize * 2.0, textSize) + 0.5; vec2 tpx = vec2(0.006, 0.012) / textSize;
          tuv += (vec2(vnoise(tuv * 38.0 + seed), vnoise(tuv * 38.0 + 9.0 + seed)) - 0.5) * 0.012 * rough; // torn letter edges
          // blood: splatter flecks around the word, drips running down off the letters
          if (drips > 0.0 && tuv.x > 0.02 && tuv.x < min(0.98, reveal >= 1.0 ? 2.0 : mix(0.05, 0.95, reveal)) && tuv.y > 0.0 && tuv.y < 1.0) {
            vec2 cl = floor(tuv * vec2(90.0, 45.0)); vec2 cc = cl + vec2(hash21(cl + 3.1), hash21(cl + 7.7)); float hb = hash21(cl + 1.9);
            if (hb > 0.93 && distance(tuv * vec2(90.0, 45.0), cc) < 0.18 + 0.45 * hash21(cl + 5.3)) col = blood;
            float colx = floor(tuv.x * 110.0); float hc = hash21(vec2(colx, 4.2)); float fx = fract(tuv.x * 110.0);
            if (hc > 0.55 && abs(fx - 0.5) < 0.18 + 0.12 * hc) { float L = (0.06 + 0.3 * hash21(vec2(colx, 8.8))) * drips; float hit = 0.0;
              for (int k = 1; k <= 8; k++) { vec2 up = vec2(tuv.x, tuv.y + L * float(k) / 8.0); if (up.y < 1.0 && texture2D(textTex, up).g > 0.5) hit = 1.0; }
              if (hit > 0.5) col = blood; } }
          if (tuv.x > 0.0 && tuv.x < 1.0 && tuv.y > 0.0 && tuv.y < 1.0) {
            vec4 g0 = texture2D(textTex, tuv);
            float front = reveal >= 1.0 ? 2.0 : mix(0.05, 0.95, reveal); bool hidden = tuv.x > front; // the stamp-in: letters land left to right
            if (hidden) g0.g = 0.0;
            if (g0.r > 0.5 && g0.g < 0.5 && fract(tq.y * 160.0) < 0.5) col = mix(cardPaper, cardInk, 0.4);
            float sh = texture2D(textTex, clamp(tuv - vec2(1.2, -1.8) * tpx, 0.0, 1.0)).g;
            float ol = 0.0; for (int k = 0; k < 8; k++) { float a2 = float(k) * 0.785398; ol = max(ol, texture2D(textTex, clamp(tuv + vec2(cos(a2), sin(a2)) * tpx * 0.6, 0.0, 1.0)).g); }
            if (hidden) { sh = 0.0; ol = 0.0; }
            if (sh > 0.5) col = cardInk; if (ol > 0.5) col = cardPaper;
            if (distort > 0.0) { float echo = texture2D(textTex, clamp(tuv + vec2(0.012 * sin(fTime * 27.0) + 0.008, -0.006) * distort, 0.0, 1.0)).g; // a blood echo trailing the letters
              if (echo > 0.5 && g0.g < 0.5 && !hidden) col = blood; }
            if (g0.g > 0.5) { bool top = textSplit > 0.5 && tuv.y > textMid + 0.05 + 0.02 * sin(tuv.x * 9.0); col = top ? mix(textColor, vec3(1.0), 0.55) : textColor;
              if (!top && textGlint >= 0.0 && abs((tuv.x + tuv.y * 0.35) - textGlint) < 0.018) col = vec3(1.0);
              if (reveal < 1.0 && tuv.x > front - 0.09) col = vec3(1.0); // the letter that just landed burns white
              // dry brush: ragged horizontal gaps dragged through the strokes, blood soaking the lower edge
              float drag = fract(tuv.y * 52.0 + vnoise(vec2(tuv.x * 6.0, tuv.y * 52.0)) * 2.0);
              if (rough > 0.0 && drag < 0.11 * rough && vnoise(vec2(tuv.x * 14.0 + seed, floor(tuv.y * 52.0))) > 0.45) col = cardPaper;
              if (drips > 0.0 && texture2D(textTex, tuv - vec2(0.0, 0.035)).g < 0.5 && vnoise(vec2(tuv.x * 30.0, seed)) > 0.4) col = blood; } }
          return col;
        }
        // focus lines (shuuchuusen) drawn in polar space: K slots around the hit; groups of 8 with gaps; each line its own
        // start radius, length and weight; thin toward the centre, thick at the outer end (the ray rule); a hand wobble
        float focusLines(float ang, float d, float K, float w0, float sd, float keep) {
          float u = (ang / 6.2831853 + 0.5) * K; float i = floor(u); float fr = fract(u) - 0.5;
          float g = floor(i / 8.0);
          float present = step(1.0 - keep, hash21(vec2(g, sd))) * step(0.22, hash21(vec2(i, sd + 3.0)));
          float r0 = hole + 0.02 + 0.28 * hash21(vec2(i, sd + 7.0));
          float len = 0.22 + 0.7 * hash21(vec2(i, sd + 11.0));
          float t = clamp((d - r0) / len, 0.0, 1.0);
          float width = w0 * (0.15 + 0.85 * t) * (0.5 + 1.0 * hash21(vec2(i, sd + 13.0)));
          float dist = abs(fr) * (6.2831853 / K) * d;
          float wob = (vnoise(vec2(d * 26.0, i * 0.37 + sd)) - 0.5) * 0.0035;
          return step(dist + wob, width) * step(r0, d) * step(d, r0 + len) * present;
        }
        void main(){
          // 1 the zoom punch toward the hit and the per-frame jitter
          // 0 the SPLIT: the frame cut in two along the slash; the far side is slid along the cut (and inverted at the end)
          vec2 uv = focus + (vUv - focus) * (1.0 - zoom);
          vec4 cf0 = cutN > 1.5 ? cutField(vec2(uv.x * aspect, uv.y)) : vec4(1e9, 0.0, -1.0, 0.0);
          bool farSide = splitK > 0.0 && cf0.z > 0.0;
          if (farSide) uv -= vec2(cutDir.x / aspect, cutDir.y) * splitSlide;
          uv += (vec2(hash21(vec2(seed, 1.7)), hash21(vec2(2.3, seed))) - 0.5) * shake;
          vec2 q = vec2(uv.x * aspect, uv.y);
          // 2 the hand: a slow sway plus a fine jag, re-rolled every frame (line boil)
          vec2 w = (vec2(vnoise(q * 6.0 + seed * 7.1), vnoise(q * 6.0 + 31.7 + seed * 7.1)) - 0.5) * 0.02
                 + (vec2(vnoise(q * 40.0 + seed * 3.3), vnoise(q * 40.0 + 17.0 + seed * 3.3)) - 0.5) * 0.006;
          vec2 uvw = uv + w * warp;
          float s = abstractK > 0.5 ? 0.0 : sAt(uvw);
          // 3 the energy, exaggerated: grown and SMEARED away from the hit
          float e = abstractK > 0.5 ? 0.0 : eAt(uvw);
          vec2 px = vec2(1.0 / aspect, 1.0) * 0.004 * grow;
          e = max(e, max(max(eAt(uvw + vec2(px.x, 0.0)), eAt(uvw - vec2(px.x, 0.0))), max(eAt(uvw + vec2(0.0, px.y)), eAt(uvw - vec2(0.0, px.y)))));
          vec2 dq = vec2((uvw.x - focus.x) * aspect, uvw.y - focus.y); float d = length(dq); vec2 dir = dq / max(d, 1e-4); vec2 duv = vec2(dir.x / aspect, dir.y);
          float ang = atan(dir.y, dir.x);
          for (int i = 1; i <= 6; i++) { float t = float(i) / 6.0; e = max(e, eAt(uvw - duv * t * 0.08 * smear) * (1.0 - t * 0.6)); }
          if (cutSmearK > 0.0) { vec2 cdu = vec2(cutDir.x / aspect, cutDir.y); // the energy dragged ALONG the cut (a slash's smear runs with the blade)
            for (int i = 1; i <= 8; i++) { float t = float(i) / 8.0; e = max(e, max(eAt(uvw - cdu * t * 0.14 * cutSmearK), eAt(uvw + cdu * t * 0.05 * cutSmearK)) * (1.0 - t * 0.55)); } }
          float hotM = step(hotT, e), markM = step(markT, e), core = step(0.97, e);
          // 4 the outline: a sobel of the silhouette + hot masks
          float o = 0.0;
          if (outline > 0.0) { vec2 ow = vec2(1.0 / aspect, 1.0) * 0.0035 * outline;
            float mx = abs(max(sAt(uvw + vec2(ow.x, 0.0)), step(hotT, eAt(uvw + vec2(ow.x, 0.0)))) - max(sAt(uvw - vec2(ow.x, 0.0)), step(hotT, eAt(uvw - vec2(ow.x, 0.0)))));
            float my = abs(max(sAt(uvw + vec2(0.0, ow.y)), step(hotT, eAt(uvw + vec2(0.0, ow.y)))) - max(sAt(uvw - vec2(0.0, ow.y)), step(hotT, eAt(uvw - vec2(0.0, ow.y)))));
            o = step(0.5, max(mx, my)); }
          // 5 compose: paper, the silhouettes (filled, or line art hatched inside), the marks, the energy as a drawn form
          vec3 c = paper;
          float hl = step(0.5, fract((q.x + q.y) * 52.0 + seed));
          if (s > 0.5) { c = lineart > 0.5 ? mix(paper, ink, hl * 0.6) : ink; }
          if (markM > 0.5) { c = (hatch > 0.0 && hotM < 0.5) ? mix(mark, paper, hl * hatch) : mark; }
          if (hotM > 0.5) c = hot;
          if (core > 0.5) c = vec3(1.0);
          if (selectiveK > 0.0) { vec3 ec = texture2D(energy, uvw).rgb; float el = max(ec.r, max(ec.g, ec.b));
            c = vec3(dot(c, vec3(0.3, 0.59, 0.11))); // the world: grey
            if (e > markT * 0.6 && el > 0.06) c = mix(c, ec / el * min(1.0, 0.35 + el) * 1.15, selectiveK * smoothstep(markT * 0.6, markT * 1.4, e)); } // the energy: its own hue (the halo without one stays grey)
          vec2 qw = vec2(uvw.x * aspect, uvw.y); vec2 fq = vec2(focus.x * aspect, focus.y);
          // CLOUDS: ink smoke as a cluster of carved ellipses around the hit, a white core inside (drawn under everything else)
          if (smoke > 0.0) { float body = 0.0, coreC = 0.0;
            for (int k = 0; k < 9; k++) { float fk = float(k); float a2 = 6.2831853 * hash21(vec2(fk, seed + 41.0)); float rr = (0.04 + 0.16 * hash21(vec2(fk, seed + 43.0))) * smoke;
              vec2 cc = fq + vec2(cos(a2), sin(a2) * 0.6) * rr; float rad = (0.05 + 0.1 * hash21(vec2(fk, seed + 47.0))) * smoke; vec2 dv = qw - cc; float an = atan(dv.y, dv.x);
              float carved = rad * (1.0 + 0.3 * (vnoise(vec2(an * 2.2 + fk, seed)) - 0.5) * 2.0);
              if (length(dv * vec2(1.0, 1.25)) < carved) body = 1.0; if (length(dv * vec2(1.0, 1.25)) < carved * 0.45) coreC = 1.0; }
            if (body > 0.5 && s < 0.5) c = ink; if (coreC > 0.5 && s < 0.5) c = vec3(1.0); }
          // WEDGE: every alive beam / tube drawn as a wedge from the hit outward: white core, accent body, jagged edge, motion strokes
          if (wedge > 0.0) for (int i = 0; i < 4; i++) { if (float(i) >= segN) break;
            vec2 a = vec2(segs[i].x * aspect, segs[i].y), b = vec2(segs[i].z * aspect, segs[i].w); vec2 sd = segDist(qw, a, b);
            float wdt = segW[i] * mix(1.0, 0.3, sd.t) * (1.0 + 0.5 * (vnoise(vec2(sd.t * 28.0, float(i) * 7.0 + seed)) - 0.5)) * wedge;
            if (sd.x < wdt + 0.005) c = ink; if (sd.x < wdt) c = hot; if (sd.x < wdt * 0.42) c = vec3(1.0);
            float band = (sd.x - wdt) / 0.016; float cellT = floor(sd.t * 14.0); float hb = hash21(vec2(floor(band) + float(i) * 9.0, cellT + seed));
            if (sd.x > wdt * 1.15 && sd.x < wdt * 2.4 && fract(band) > 0.8 && hb > 0.62 && hash21(vec2(cellT, floor(band) + seed + 3.0)) > 0.35) c = ink; }
          // STAR: the flash at the hit as a spiky star
          float starR = 0.0;
          if (star > 0.0) { // nine bold spikes of random length around a white core (the flash of refs 13 / 10d), a thick ink rim
            float slot = floor((ang / 6.2831853 + 0.5) * 9.0 + seed * 0.0); float fs = fract((ang / 6.2831853 + 0.5) * 9.0) - 0.5;
            float spike = star * (0.06 + 0.3 * hash21(vec2(slot, seed + 21.0))) * max(0.0, 1.0 - abs(fs) * 1.7); starR = star * 0.07 + spike;
            if (d < starR + 0.016 && s < 0.5) c = ink; if (d < starR && s < 0.5) c = vec3(1.0); }
          // KANADA FLARE: straight razor lines through the hit (a long cross, short diagonals, each thickest at the centre),
          // two ghost rings along the long axis, a hot centre - straight and angular, never soft
          if (flareK > 0.0) { vec3 fc = dot(paper, vec3(0.3, 0.59, 0.11)) > 0.5 ? ink : vec3(1.0); float rot = 0.35 + 0.5 * hash21(vec2(7.0, floor(seed / 97.0)));
            for (int k = 0; k < 4; k++) { float a = rot + float(k) * 0.7853982; vec2 dir = vec2(cos(a), sin(a));
              float len = flareK * (mod(float(k), 2.0) < 0.5 ? 0.62 : 0.24); float along = abs(dot(dq, dir)), acr = abs(dq.x * dir.y - dq.y * dir.x);
              if (along < len && acr < 0.0045 * flareK * (1.0 - along / len) + 0.0006) c = fc; }
            for (int k = 1; k <= 2; k++) { vec2 cc = vec2(cos(rot), sin(rot)) * 0.2 * float(k) * flareK; float rr = 0.022 * float(k) * flareK;
              if (abs(length(dq - cc) - rr) < 0.0022) c = fc; }
            if (d < 0.011 * flareK) c = vec3(1.0); }
          // VOID: the black hole at the hit (back half of its disc, the core, the photon ring, the lensed arc, the front half)
          // BOLTS: lightning tearing out of the hit (One For All): forked zig-zags, white-hot core, accent glow, ink edge
          if (boltsK > 0.0) {
            float nB = floor(5.0 + 4.0 * boltsK);
            for (int k = 0; k < 17; k++) { if (float(k) >= nB) break;
              float a0 = hash21(vec2(float(k), seed + 31.0)) * 6.2831853; float reach = 0.25 + 0.55 * hash21(vec2(float(k), seed + 37.0));
              vec2 dirB = vec2(cos(a0), sin(a0)); vec2 nrmB = vec2(-dirB.y, dirB.x);
              float along = dot(dq, dirB); if (along < 0.0 || along > reach) continue;
              float seg = along * 26.0; float sI = floor(seg); float sf = fract(seg);
              float o0 = (hash21(vec2(sI, float(k) + seed)) - 0.5), o1 = (hash21(vec2(sI + 1.0, float(k) + seed)) - 0.5);
              float off = mix(o0, o1, sf) * 0.05 * (0.4 + along * 2.0);
              float dB = abs(dot(dq, nrmB) - off); float wB = 0.006 * boltsK * (1.0 - along / reach) + 0.0015;
              // a fork off every few segments
              float fk = hash21(vec2(sI, float(k) + seed + 9.0)); float dF = 10.0;
              if (fk > 0.72) { vec2 fdir = normalize(dirB + nrmB * (fk - 0.86) * 4.0); vec2 fo = dirB * (sI / 26.0) + nrmB * off;
                vec2 rel = dq - fo; float fa = dot(rel, fdir); if (fa > 0.0 && fa < 0.06) dF = abs(dot(rel, vec2(-fdir.y, fdir.x))); }
              float dd2 = min(dB, dF);
              if (dd2 < wB * 2.6) c = ink; if (dd2 < wB * 1.8) c = hot; if (dd2 < wB * 0.8) c = vec3(1.0); }
          }
          if (voidK > 0.0) {
            float vR = 0.085 * voidK; float ca = cos(-0.21), sa = sin(-0.21);
            vec2 e = vec2(ca * dq.x - sa * dq.y, sa * dq.x + ca * dq.y);
            float ell = length(vec2(e.x / (2.8 * vR), e.y / (0.40 * vR)));
            float stripe = fract(atan(e.y, e.x) * 3.0 / 6.2831853 + ell * 2.5 + vnoise(vec2(ell * 9.0, seed)) * 0.4);
            vec3 discC = stripe < 0.45 ? hot : vec3(1.0);
            if (ell < 1.0 && ell > 0.5 && e.y > 0.0) c = ell < 0.56 ? ink : discC;              // the far half, behind
            if (d > vR * 1.16 && d < vR * 1.42 && dq.y > 0.0 && abs(dq.x) < vR * 1.3) c = d < vR * 1.22 ? ink : hot; // the lensed arc
            if (d < vR + 0.014) c = ink; if (d < vR + 0.009) c = vec3(1.0); if (d < vR) c = vec3(0.0);            // rim, photon ring, core
            if (crackK > 0.0 && d < vR * (1.0 + 2.6 * crackK)) { // the hole bursting: jagged white fissures out of the core
              float sl = floor((ang / 6.2831853 + 0.5) * 7.0); float fa = fract((ang / 6.2831853 + 0.5) * 7.0) - 0.5;
              float jag = (vnoise(vec2(d * 40.0, sl + seed)) - 0.5) * 0.35;
              float w = 0.09 * (1.0 - d / (vR * (1.0 + 2.6 * crackK)));
              if (abs(fa + jag) < w + 0.03 && hash21(vec2(sl, seed + 4.0)) > 0.25) c = ink;
              if (abs(fa + jag) < w && hash21(vec2(sl, seed + 4.0)) > 0.25) c = vec3(1.0); }
            if (ell < 1.0 && ell > 0.5 && e.y <= 0.0) c = ell < 0.56 ? ink : discC; }            // the near half, in front
          // SPECKS: live particles as tapered V marks flying away from the hit
          if (speckK > 0.0) for (int k = 0; k < 48; k++) { if (float(k) >= speckN) break;
            vec2 sp = vec2(specks[k].x * aspect, specks[k].y); vec2 dd = sp - fq; float dl = length(dd); if (dl < 1e-4) continue; dd /= dl;
            float len = (0.015 + 0.035 * hash21(vec2(float(k), seed + 5.0))) * speckK; vec2 sdk = segDist(qw, sp, sp + dd * len);
            if (sdk.x < 0.0045 * speckK * (1.0 - sdk.t) && d > starR) c = ink; }
          // soot: short radial ink strokes inside the energy's edge (the manga explosion: soot on the light bulb)
          if (soot > 0.0 && hotM > 0.5) { float bodyOut = step(hotT, eAt(uvw + duv * 0.02 * soot)); float strokes = step(0.55, fract(ang * 70.0 + d * 6.0 + seed)) * step(0.5, hash21(vec2(floor(ang * 70.0), seed)));
            if (bodyOut < 0.5 && strokes > 0.5 && core < 0.5) c = ink; }
          if (o > 0.5) c = ink;
          // rim light: the silhouettes carry a light edge on the side facing the hit
          if (rim > 0.0 && s > 0.5) { float sIn = sAt(uvw - duv * 0.008 * rim); if (sIn < 0.5) c = vec3(1.0); }
          // 6 splatter: ink drops around the energy and the hit
          if (splatter > 0.0) { vec2 g = q * 28.0; vec2 cell = floor(g); float h1 = hash21(cell + seed);
            vec2 cc = cell + vec2(hash21(cell + 1.3 + seed), hash21(cell + 7.9 + seed)); float rad = 0.12 + 0.3 * hash21(cell + 3.1 + seed);
            float near = max(markM, 1.0 - smoothstep(0.1, 0.5, d));
            if (h1 < 0.35 * splatter * near && distance(g, cc) < rad) c = ink; }
          // 7 the lines converging on the hit: drawn focus lines (fine / bold / both) or a texture, with a clean hole
          if (linesMode > 0.5 && linesMode < 3.5) {
            float on = 0.0;
            if (linesMode < 1.5 || linesMode > 2.5) on = max(on, focusLines(ang, d, 230.0, 0.0022 * linesStrength, seed, 0.55));
            if (linesMode > 1.5) on = max(on, focusLines(ang, d, 54.0, 0.0075 * linesStrength, seed + 50.0, 0.45));
            if (on > 0.5 && d > max(hole, starR + 0.012)) c = linesColor; }
          else if (linesMode > 3.5 && linesMode < 4.5) { vec2 luv = dq / linesScale + 0.5;
            if (luv.x >= 0.0 && luv.x <= 1.0 && luv.y >= 0.0 && luv.y <= 1.0) { vec4 ls = texture2D(lines, luv);
              float a = max(ls.r, max(ls.g, ls.b)) * linesStrength * smoothstep(hole * 0.5, hole, d);
              float br = step(0.15, hash21(vec2(floor(ang * 20.0), floor(d * 16.0)) + seed));
              c = mix(c, linesColor, step(0.35, a) * br); } }
          if (linesMode > 4.5 && linesMode < 5.5) { // perspective: fine lines converging on the beam's far end, plus bold ones on the hit
            float on = focusLines(ang, d, 54.0, 0.0075 * linesStrength, seed + 50.0, 0.45);
            if (hasVanish > 0.5) { vec2 dv = vec2((uvw.x - vanish.x) * aspect, uvw.y - vanish.y); float dvl = length(dv); float angv = atan(dv.y, dv.x);
              on = max(on, focusLines(angv, dvl, 200.0, 0.0022 * linesStrength, seed + 90.0, 0.6) * step(0.03, dvl)); }
            if (on > 0.5 && d > max(hole, starR + 0.012)) c = linesColor; }
          vec4 cf = cutN > 1.5 ? cutField(qw) : vec4(1e9, 0.0, -1.0, 0.0);
          if (linesMode > 5.5) { // CUT lines: parallel speed lines running WITH the slash (not at the hit), broken, tapered, each its own reach
            vec2 nq = vec2(-cutDir.y, cutDir.x); float along = dot(qw - fq, cutDir), acr = dot(qw - fq, nq);
            float slot = floor(acr * 120.0), fr = fract(acr * 120.0) - 0.5;
            float pres = step(0.5, hash21(vec2(slot, seed + 61.0))) * step(0.3, hash21(vec2(floor(slot / 6.0), seed + 62.0)));
            float st = (hash21(vec2(slot, seed + 63.0)) - 0.6) * 2.6, ln = 0.3 + 1.1 * hash21(vec2(slot, seed + 67.0));
            float tt = clamp((along - st) / ln, 0.0, 1.0), wl = (0.08 + 0.42 * hash21(vec2(slot, seed + 71.0))) * sin(3.14159 * tt) * linesStrength;
            float clearOf = cutN > 1.5 ? step(cf.w * max(slashK, 1.0) * 1.8 + 0.012, cf.x) : 1.0;
            if (pres * step(abs(fr), wl) * step(st, along) * step(along, st + ln) * clearOf > 0.5) c = linesColor; }
          if (farSide) c = vec3(1.0) - c; // the far side of the cut: the tones inverted
          if (splitK > 0.0 && cutN > 1.5 && cf.x < 0.0022 * splitK && cf.w <= 0.0) c = vec3(1.0); // the cut's hairline beyond the stroke, across the frame
          if (slashK > 0.0 && cf.w > 0.0) { // THE STROKE: the cut drawn with a brush - ink edge, accent body, white core; its outer part breaks into bristles
            float w = cf.w * slashK, across = cf.x / max(w, 1e-4);
            float dry = step(0.6, across) * step(hash21(vec2(floor(across * 9.0), floor(cf.y * 2.5) + seed)), 0.42);
            if (cf.x < w + 0.007 && dry < 0.5) c = ink;
            if (cf.x < w && dry < 0.5) c = hot;
            if (cf.x < w * 0.42) c = vec3(1.0); }
          // the onomatopoeia: big jagged letters at the hit, tilted
          if (textOn > 0.5 && coverOn < 0.5) { float cr = cos(textRot), sr = sin(textRot); vec2 tq = vec2((vUv.x - textPos.x) * aspect, vUv.y - textPos.y); tq = vec2(cr * tq.x - sr * tq.y, sr * tq.x + cr * tq.y);
            // the band the word sits on: a diagonal stripe across the frame with torn edges and streaks along it
            vec2 guv = tq / vec2(textSize * 2.0, textSize) + 0.5; // the ghost word, hollow and hatched, behind everything of the card
            float bandDark = step(dot(bandColor, vec3(0.3, 0.59, 0.11)), 0.5); vec3 ghostCol = bandOn > 0.5 ? mix(vec3(0.0), vec3(1.0), bandDark) : ink;
            if (bandOn > 0.5) { float bh0 = textSize * 0.36 * (1.0 + 0.3 * (vnoise(vec2(tq.x * 5.0 + seed, seed * 1.3)) - 0.5) * 2.0); // (the band is laid first; the ghost watermark goes over it, under the word)
              float bx = tq.x - bandOffset; // the band's own slide: it whips in, the word follows
              if (abs(abs(tq.y) - bh0) < 0.007 && bx > -1.5 && bx < 1.5) c = accentColor;
              if (abs(tq.y) < bh0 && bx > -1.5) { c = bandColor;
                if (bandLines > 0.0) { float st = fract(tq.y * 40.0 + hash21(vec2(floor(tq.x * 14.0), seed)) * 3.0); float gap = hash21(vec2(floor(tq.x * 14.0), floor(tq.y * 40.0) + seed));
                  if (st < 0.08 * bandLines && gap > 0.55 && abs(tq.y) > bh0 * 0.55) c = paper; } }
              else if (abs(tq.y) < bh0 + 0.09 && hash21(vec2(floor(tq.y * 90.0), floor(tq.x * 3.0) + seed)) > 0.72 && fract(tq.y * 90.0) < 0.25 && abs(tq.x) < 1.2) c = bandColor; }
            if (guv.x > 0.0 && guv.x < 1.0 && guv.y > 0.0 && guv.y < 1.0) { vec4 gt = texture2D(textTex, guv); if (gt.r > 0.5 && gt.g < 0.5 && fract(tq.y * 140.0) < 0.5) c = ghostCol; }
            tq = vec2((tq.x - textOffset) / textStretch, tq.y / textSquash); // the slam: offset along the band, the smear, the squash on contact
            vec2 tuv = tq / vec2(textSize * 2.0, textSize) + 0.5; vec2 tpx = vec2(0.012, 0.024) / textSize; // one outline step in the plate's uv
            if (tuv.x > -0.1 && tuv.x < 1.1 && tuv.y > -0.1 && tuv.y < 1.1) {
              float ta = texture2D(textTex, clamp(tuv, 0.0, 1.0)).g;
              float sh = texture2D(textTex, clamp(tuv - vec2(0.9, -1.4) * tpx, 0.0, 1.0)).g; // the hard shadow: the word lifted off the paper
              float ol = 0.0, halo = 0.0; for (int k = 0; k < 8; k++) { float a2 = float(k) * 0.785398; vec2 dk = vec2(cos(a2), sin(a2)) * tpx;
                ol = max(ol, texture2D(textTex, clamp(tuv + dk * 0.55, 0.0, 1.0)).g); halo = max(halo, texture2D(textTex, clamp(tuv + dk * 1.25, 0.0, 1.0)).g); }
              // trails: motion lines streaming off the letters on the entry frame
              if (textTrail > 0.0 && ta < 0.5) { float ahead = 0.0; for (int k = 1; k <= 6; k++) ahead = max(ahead, texture2D(textTex, clamp(tuv + vec2(float(k) * 0.04 * textTrail, 0.0), 0.0, 1.0)).g);
                if (ahead > 0.5 && fract(tuv.y * 36.0 + hash21(vec2(floor(tuv.y * 36.0), seed))) < 0.35 && hash21(vec2(floor(tuv.y * 36.0), seed + 2.0)) > 0.3) c = paper; }
              // halo (the band / paper) isolates the word, then the hard shadow and the outline, then the face: split-tone (white top, accent bottom), a glint sweeping across on the contact frame
              if (halo > 0.5) c = bandOn > 0.5 ? bandColor : paper; if (sh > 0.5) c = vec3(0.0); if (ol > 0.5) c = vec3(0.0);
              if (ta > 0.5) { bool top = textSplit > 0.5 && tuv.y > textMid + 0.05 + 0.02 * sin(tuv.x * 9.0); c = top ? mix(textColor, vec3(1.0), 0.55) : textColor;
                if (!top && textGlint >= 0.0 && abs((tuv.x + tuv.y * 0.35) - textGlint) < 0.022) c = vec3(1.0); } } }
          // 8 the white mass around the hit (the silhouettes and the energy survive inside it)
          if (flash > 0.0) { float fr2 = flash * (0.75 + 0.5 * vnoise(vec2(ang * 2.5 + seed, seed * 0.7)));
            if (d < fr2 && s < 0.5 && hotM < 0.5) c = paper; }
          // 9 black masses from the frame edges (the calligraphy frame)
          if (mass > 0.0) { float edge = max(abs(vUv.x - 0.5) * 2.0, abs(vUv.y - 0.5) * 2.0); float n = vnoise(q * 3.0 + seed) * 0.6 + vnoise(q * 9.0 + seed * 2.0) * 0.4;
            if (edge * edge * mass * 0.8 + n * 0.7 > 1.28 && hotM < 0.5) c = ink; }
          // 10 the name card over the whole frame, clawed open: parallel jagged slashes crawl across it, then it breaks apart
          if (coverOn > 0.5 && textOn > 0.5) {
            vec2 cuv = vUv + (vec2(hash21(vec2(seed, 1.7)), hash21(vec2(2.3, seed))) - 0.5) * shake; // centred on the screen, not on the hit
            vec2 qq = vec2(cuv.x * aspect, cuv.y); vec2 ctr = vec2(0.5 * aspect, 0.5);
            vec2 tdir = vec2(cos(cutAngle), sin(cutAngle)); vec2 nrm = vec2(-tdir.y, tdir.x);
            float along = dot(qq - ctr, tdir); float sd0 = dot(qq - ctr, nrm);
            float zz = (abs(fract(along * 7.0 + vnoise(vec2(along * 2.5, seed)) * 0.9) - 0.5) - 0.25) * 0.07 * jag; // the zig-zag of a crack
            float sd = sd0 + zz + (vnoise(vec2(along * 26.0, 3.0)) - 0.5) * 0.03 * rough;
            float n = max(1.0, claws); float hw = sliceGap * 0.5 / n;
            float strip = 0.0; bool inGap = false; float edge = 10.0; float lineD = 10.0;
            for (int i = 0; i < 4; i++) { if (float(i) >= n) break;
              float oi = (float(i) - (n - 1.0) * 0.5) * clawSpacing;
              float ci = oi + (float(i) - (n - 1.0) * 0.5) * 2.0 * hw;
              float zi = zz * (1.0 + 0.6 * sin(float(i) * 2.3)); float sdi = sd0 + zi + (vnoise(vec2(along * 26.0, 3.0 + float(i))) - 0.5) * 0.03 * rough;
              if (sdi > ci + hw) strip = float(i) + 1.0;
              if (abs(sdi - ci) < hw) inGap = true;
              edge = min(edge, abs(abs(sdi - ci) - hw)); lineD = min(lineD, abs(sdi - oi)); }
            float crawlEdge = -0.5 * aspect - 0.2 + crawl * (aspect + 0.6); // the cracks run across the card from one side
            if (inGap && sliceGap > 0.001) { // the gap: sparks, blood chips
              vec2 gcl = floor(qq * 70.0); if (hash21(gcl + seed) > 0.982) c = hash21(gcl + 2.0) > 0.5 ? accentColor : vec3(1.0);
              if (hash21(gcl + seed + 5.0) > 0.992) c = blood; }
            else {
              float mid = strip - n * 0.5; float dj = mid * 2.0 * hw;
              float sgn = mod(strip, 2.0) < 0.5 ? -1.0 : 1.0; float slideJ = sliceSlide * sgn * (1.0 + 0.45 * abs(mid));
              // shards: each strip breaks into chunks along the cut, every chunk flung its own way, cracks between them
              float chunkU = along * 4.0 + strip * 1.7 + vnoise(vec2(sd0 * 9.0, strip)) * 0.6; float chunk = floor(chunkU);
              float eT = (hash21(vec2(chunk, strip + 11.0)) - 0.5) * 0.35 * shatter * min(1.0, sliceGap * 2.0);
              float eN = (hash21(vec2(chunk, strip + 23.0)) - 0.2) * 0.25 * shatter * min(1.0, sliceGap * 2.0) * (mid >= 0.0 ? 1.0 : -1.0);
              float crack = fract(chunkU); bool inCrack = shatter > 0.0 && sliceGap > 0.001 && (crack < 0.03 * shatter * min(1.0, sliceGap * 2.0) || crack > 1.0 - 0.03 * shatter * min(1.0, sliceGap * 2.0));
              if (!inCrack) {
                vec2 piv = ctr + nrm * dj; float ra = -spin * mid / max(0.5, n * 0.5) * (1.0 + 0.5 * hash21(vec2(chunk, strip)) * shatter);
                vec2 src = ctr + tdir * (along - slideJ - eT) + nrm * (sd0 - dj - eN); vec2 rel = src - piv;
                src = piv + vec2(cos(ra) * rel.x - sin(ra) * rel.y, sin(ra) * rel.x + cos(ra) * rel.y);
                c = cardAt(src);
                if (sliceGap > 0.001 && edge < 0.008) c = vec3(1.0); if (sliceGap > 0.001 && edge < 0.003) c = accentColor; } }
            // before it opens: the cracks crawl across the card, white-hot with a blood core, branching off as they go
            if (sliceGap < 0.001 && cutFlash > 0.0 && along < crawlEdge) {
              if (lineD < 0.0035 + 0.004 * cutFlash) c = vec3(1.0); if (lineD < 0.0015 * cutFlash) c = blood;
              float br = fract(along * 5.0 + 0.3); if (lineD < 0.08 && abs(lineD - br * 0.08) < 0.002 * cutFlash && hash21(vec2(floor(along * 5.0), seed)) > 0.35) c = vec3(1.0); }
          }
          gl_FragColor = vec4(pow(clamp(c, 0.0, 1.0), vec3(1.0 / 2.2)), 1.0); }`;

// post: bloom + grade ------------------------------------------------------------------------------------
export function setupPostFor(p) {
  const w = p.canvas.width, h = p.canvas.height;
  const mk = (sw, sh) => new THREE.WebGLRenderTarget(sw, sh, { type: THREE.HalfFloatType, minFilter: THREE.LinearFilter, magFilter: THREE.LinearFilter, depthBuffer: true, stencilBuffer: true }); // stencil: highlight rims
  // the depth of field reads the scene's depth; depth + STENCIL (the highlight rims need the stencil)
  p.rtScene = mk(w, h); { const dt = new THREE.DepthTexture(w, h); dt.format = THREE.DepthStencilFormat; dt.type = THREE.UnsignedInt248Type; p.rtScene.depthTexture = dt; }
  // rtA / rtB: the bloom blur; rtC / rtD: the screen blur + depth of field (R1, R6)
  p.rtA = mk(w >> 2, h >> 2); p.rtB = mk(w >> 2, h >> 2); p.rtC = mk(w >> 2, h >> 2); p.rtD = mk(w >> 2, h >> 2); p.rtMetrics = new THREE.WebGLRenderTarget(64, 36, { type: THREE.UnsignedByteType });
  // Pro Studio v4.5/v5.0: 3-level progressive bloom pyramid (w>>2, w>>3, w>>4), half-res planar reflection,
  // opaque depth pre-pass (rtDepth), screen-space refraction distortion (rtDistort), and 180-deg shutter accumulation (rtAccum)
  const wMid = Math.max(16, w >> 3), hMid = Math.max(16, h >> 3);
  const wWide = Math.max(8, w >> 4), hWide = Math.max(8, h >> 4);
  p.rtMidA = mk(wMid, hMid); p.rtMidB = mk(wMid, hMid);
  p.rtWideA = mk(wWide, hWide); p.rtWideB = mk(wWide, hWide);
  p.rtBloomOut = mk(w >> 2, h >> 2);
  p.rtDepth = new THREE.WebGLRenderTarget(w, h, { type: THREE.UnsignedByteType, minFilter: THREE.NearestFilter, magFilter: THREE.NearestFilter, depthBuffer: true, stencilBuffer: true });
  { const ddt = new THREE.DepthTexture(w, h); ddt.format = THREE.DepthStencilFormat; ddt.type = THREE.UnsignedInt248Type; p.rtDepth.depthTexture = ddt; }
  p.sharedDepthUniforms = p.sharedDepthUniforms || {
    uDepthTex: { value: p.rtDepth.depthTexture },
    uCamNear: { value: 0.3 },
    uCamFar: { value: 2000.0 },
    uInvRes: { value: new THREE.Vector2(1 / Math.max(w, 1), 1 / Math.max(h, 1)) },
  };
  p.sharedDepthUniforms.uDepthTex.value = p.rtDepth.depthTexture;
  p.sharedDepthUniforms.uInvRes.value.set(1 / Math.max(w, 1), 1 / Math.max(h, 1));
  p.rtDistort = new THREE.WebGLRenderTarget(Math.max(64, w >> 1), Math.max(36, h >> 1), { type: THREE.HalfFloatType, minFilter: THREE.LinearFilter, magFilter: THREE.LinearFilter, depthBuffer: false });
  p.rtSceneWarped = mk(w, h);
  p.rtAccum = mk(w, h);
  p.rtReflect = new THREE.WebGLRenderTarget(Math.max(64, w >> 1), Math.max(36, h >> 1), { type: THREE.HalfFloatType, minFilter: THREE.LinearFilter, magFilter: THREE.LinearFilter, depthBuffer: true });
  p.refCam = new THREE.PerspectiveCamera(70, w / Math.max(h, 1), 0.3, 2000);
  if (p.studioFloor && p.studioFloor.userData && p.studioFloor.userData.reflectUniforms) {
    p.studioFloor.userData.reflectUniforms.uReflectTex.value = p.rtReflect.texture;
  }
  const quad = new THREE.PlaneGeometry(2, 2); p.postScene = new THREE.Scene(); p.postCam = new THREE.OrthographicCamera(-1, 1, 1, -1, 0, 1);
  p.bloomMixMat = new THREE.ShaderMaterial({
    uniforms: { tTight: { value: null }, tMid: { value: null }, tWide: { value: null } },
    vertexShader: "varying vec2 vUv; void main(){ vUv = uv; gl_Position = vec4(position.xy, 0.0, 1.0); }",
    fragmentShader: "uniform sampler2D tTight; uniform sampler2D tMid; uniform sampler2D tWide; varying vec2 vUv; void main(){ vec3 c = texture2D(tTight, vUv).rgb * 0.50 + texture2D(tMid, vUv).rgb * 0.35 + texture2D(tWide, vUv).rgb * 0.22; gl_FragColor = vec4(c, 1.0); }",
  });
  p.distortWarpMat = new THREE.ShaderMaterial({
    uniforms: { tex: { value: null }, distort: { value: null } },
    vertexShader: "varying vec2 vUv; void main(){ vUv = uv; gl_Position = vec4(position.xy, 0.0, 1.0); }",
    fragmentShader: "uniform sampler2D tex; uniform sampler2D distort; varying vec2 vUv; void main(){ vec2 off = texture2D(distort, vUv).rg * 0.045; vec2 uv = clamp(vUv + off, 0.0, 1.0); gl_FragColor = vec4(texture2D(tex, uv).rgb, 1.0); }",
  });
  p.accumAddMat = new THREE.ShaderMaterial({
    uniforms: { tex: { value: null }, weight: { value: 1.0 } },
    transparent: true, depthTest: false, depthWrite: false,
    blending: THREE.CustomBlending, blendSrc: THREE.OneFactor, blendDst: THREE.OneFactor, blendEquation: THREE.AddEquation,
    vertexShader: "varying vec2 vUv; void main(){ vUv = uv; gl_Position = vec4(position.xy, 0.0, 1.0); }",
    fragmentShader: "uniform sampler2D tex; uniform float weight; varying vec2 vUv; void main(){ gl_FragColor = vec4(texture2D(tex, vUv).rgb * weight, 1.0); }",
  });
  p.threshMat = new THREE.ShaderMaterial({ uniforms: { tex: { value: null }, threshold: { value: 1.0 } }, vertexShader: "varying vec2 vUv; void main(){ vUv = uv; gl_Position = vec4(position.xy, 0.0, 1.0); }",
    fragmentShader: "uniform sampler2D tex; uniform float threshold; varying vec2 vUv; void main(){ vec3 c = texture2D(tex, vUv).rgb; float l = max(c.r, max(c.g, c.b)); gl_FragColor = vec4(c * smoothstep(threshold * 0.6, threshold * 1.4, l), 1.0); }" });
  p.blurMat = new THREE.ShaderMaterial({ uniforms: { tex: { value: null }, dir: { value: new THREE.Vector2(1, 0) }, px: { value: new THREE.Vector2(1 / (w >> 2), 1 / (h >> 2)) }, spread: { value: 1.0 } }, vertexShader: "varying vec2 vUv; void main(){ vUv = uv; gl_Position = vec4(position.xy, 0.0, 1.0); }",
    fragmentShader: "uniform sampler2D tex; uniform vec2 dir; uniform vec2 px; uniform float spread; varying vec2 vUv; void main(){ vec3 s = vec3(0.0); float w[5]; w[0]=0.227; w[1]=0.194; w[2]=0.121; w[3]=0.054; w[4]=0.016; s += texture2D(tex, vUv).rgb * w[0]; for (int i = 1; i < 5; i++) { vec2 o = dir * px * float(i) * spread; s += texture2D(tex, vUv + o).rgb * w[i]; s += texture2D(tex, vUv - o).rgb * w[i]; } gl_FragColor = vec4(s, 1.0); }" });
  p.finalMat = new THREE.ShaderMaterial({ uniforms: { tex: { value: null }, bloom: { value: null }, blurTex: { value: null }, blurMix: { value: 0 }, depthTex: { value: null }, camNear: { value: 0.1 }, camFar: { value: 2000 }, dofK: { value: 0 }, dofFocus: { value: 30 }, dofRadius: { value: 30 }, bloomK: { value: 0.85 }, brightness: { value: 0 }, contrast: { value: 0 }, saturation: { value: 0 }, tint: { value: new THREE.Color(1, 1, 1) }, impactMode: { value: 0 }, impactAmt: { value: 0 }, chromaAmt: { value: 0 } },
    vertexShader: "varying vec2 vUv; void main(){ vUv = uv; gl_Position = vec4(position.xy, 0.0, 1.0); }",
    fragmentShader: `uniform sampler2D tex; uniform sampler2D bloom; uniform sampler2D blurTex; uniform float blurMix; uniform sampler2D depthTex; uniform float camNear; uniform float camFar; uniform float dofK; uniform float dofFocus; uniform float dofRadius; uniform float bloomK; uniform float brightness; uniform float contrast; uniform float saturation; uniform vec3 tint; uniform float impactMode; uniform float impactAmt; uniform float chromaAmt; varying vec2 vUv;
        vec3 acesFilmic(vec3 x){ return clamp((x * (2.51 * x + 0.03)) / (x * (2.43 * x + 0.59) + 0.14), 0.0, 1.0); }
        void main(){ float bm = blurMix;
          if (dofK > 0.0) { float z = texture2D(depthTex, vUv).x * 2.0 - 1.0; float zl = 2.0 * camNear * camFar / (camFar + camNear - z * (camFar - camNear));
            bm = max(bm, dofK * smoothstep(dofFocus + dofRadius, dofFocus + dofRadius + 60.0, zl)); } // the far field blurs past the in-focus range
          vec2 sUv = vUv;
          if (impactMode > 3.5 && impactAmt > 0.0) { // slash_split: crisp diagonal opposing UV shear across cut line
            float cutD0 = vUv.y - 0.65 * vUv.x - 0.175;
            vec2 cutTan = normalize(vec2(1.0, 0.65));
            sUv = clamp(vUv + cutTan * (cutD0 >= 0.0 ? 1.0 : -1.0) * (0.014 * impactAmt), 0.0, 1.0);
          }
          vec3 baseCol = texture2D(tex, sUv).rgb;
          if (chromaAmt > 0.001) {
            vec2 cOff = (sUv - vec2(0.5)) * (0.012 * chromaAmt);
            baseCol = vec3(
              texture2D(tex, clamp(sUv + cOff, 0.0, 1.0)).r,
              baseCol.g,
              texture2D(tex, clamp(sUv - cOff, 0.0, 1.0)).b
            );
          }
          vec3 c = mix(baseCol, texture2D(blurTex, sUv).rgb, bm) + texture2D(bloom, sUv).rgb * bloomK; c = acesFilmic(max(c, 0.0)); c = pow(clamp(c, 0.0, 1.0), vec3(1.0 / 2.2));
          if (impactMode > 3.5 && impactAmt > 0.0) { // slash_split: 1-2f diagonal anime blade-cut bisecting the frame
            float cutD = vUv.y - 0.65 * vUv.x - 0.175;
            float cutDist = abs(cutD) / 1.1927;
            vec3 punch = clamp((c - 0.5) * 1.45 + 0.5, 0.0, 1.0);
            if (cutD > 0.0) punch = mix(punch, vec3(1.0) - punch, 0.35 * impactAmt);
            float glowBand = smoothstep(0.022, 0.003, cutDist);
            float coreLine = smoothstep(0.0055, 0.001, cutDist);
            vec3 cutCol = mix(punch, mix(tint, vec3(1.0), 0.35), glowBand * 0.85);
            cutCol = mix(cutCol, vec3(1.0), coreLine);
            c = mix(c, cutCol, impactAmt);
          } else if (impactMode > 2.5 && impactAmt > 0.0) { // bw_ink: 1-2f crisp monochrome anime ink-silhouette threshold
            float ml = dot(c, vec3(0.2126, 0.7152, 0.0722));
            float inkVal = smoothstep(0.26, 0.42, ml);
            c = mix(c, vec3(inkVal) * tint, impactAmt);
          } else if (impactMode > 1.5 && impactAmt > 0.0) { // invert: 1-2f negative-contrast anime flash (Roblox ColorCorrection parity)
            vec3 inv = clamp((vec3(1.0) - c - 0.5) * 1.35 + 0.5, 0.0, 1.0);
            float il = dot(inv, vec3(0.2126, 0.7152, 0.0722));
            inv = mix(vec3(il), inv, 0.65);
            c = mix(c, inv * tint, impactAmt);
          } else if (impactMode > 0.5 && impactAmt > 0.0) { // flash: crisp multiplicative highlight exposure pop (preserves dark contrast)
            vec3 pop = clamp(c * (1.0 + 1.8 * impactAmt) + 0.12 * impactAmt * tint, 0.0, 1.0);
            c = mix(c, pop, impactAmt);
          } else {
            c = c * tint; float l = dot(c, vec3(0.3, 0.59, 0.11)); c = mix(vec3(l), c, 1.0 + saturation); c = (c - 0.5) * (1.0 + contrast) + 0.5 + brightness;
          }
          gl_FragColor = vec4(clamp(c, 0.0, 1.0), 1.0); }` });
  p.postMesh = new THREE.Mesh(quad, p.finalMat); p.postScene.add(p.postMesh);
  p.plateMat = new THREE.ShaderMaterial({ uniforms: { tex: { value: null }, alpha: { value: 1 }, uvScale: { value: new THREE.Vector2(1, 1) }, uvOff: { value: new THREE.Vector2(0, 0) } }, transparent: true, depthTest: false, depthWrite: false,
    vertexShader: "varying vec2 vUv; void main(){ vUv = uv; gl_Position = vec4(position.xy, 0.0, 1.0); }",
    fragmentShader: "uniform sampler2D tex; uniform float alpha; uniform vec2 uvScale; uniform vec2 uvOff; varying vec2 vUv; void main(){ vec4 c = texture2D(tex, vUv * uvScale + uvOff); gl_FragColor = vec4(pow(clamp(c.rgb, 0.0, 1.0), vec3(1.0 / 2.2)), c.a * alpha); }" });
  p.plateMesh = new THREE.Mesh(quad, p.plateMat); p.plateScene = new THREE.Scene(); p.plateScene.add(p.plateMesh);
  // lens overlays (LensLayer -> p.lensOverlays): full-screen images ALPHA-blended over the frame like Roblox
  // ImageLabels (no additive in Roblox UI), tinted, scaled about the centre
  p.lensMat = new THREE.ShaderMaterial({ uniforms: { tex: { value: null }, alpha: { value: 1 }, tint: { value: new THREE.Color(1, 1, 1) }, scale: { value: 1 }, rot: { value: 0 }, offset: { value: new THREE.Vector2() }, aspect: { value: 16 / 9 }, squareK: { value: 0 }, uvOff: { value: 0 }, stretch: { value: new THREE.Vector2(1, 1) } }, transparent: true, depthTest: false, depthWrite: false,
    // rot turns the overlay in PIXEL space (aspect-corrected, as a rotated ImageLabel); offset slides it (clip units)
    vertexShader: "uniform float scale; uniform float rot; uniform vec2 offset; uniform float aspect; uniform float squareK; uniform float uvOff; uniform vec2 stretch; varying vec2 vUv; void main(){ vUv = squareK > 0.5 ? vec2(uv.x * 0.5 + uvOff, uv.y) : uv; vec2 q = squareK > 0.5 ? position.xy * sqrt(aspect * aspect + 1.0) * 1.02 : position.xy * scale * stretch; if (squareK < 0.5) q.x *= aspect; q = vec2(cos(rot) * q.x - sin(rot) * q.y, sin(rot) * q.x + cos(rot) * q.y); q.x /= aspect; gl_Position = vec4(q + offset, 0.0, 1.0); }",
    fragmentShader: "uniform sampler2D tex; uniform float alpha; uniform vec3 tint; varying vec2 vUv; void main(){ vec4 c = texture2D(tex, vUv); gl_FragColor = vec4(pow(clamp(c.rgb, 0.0, 1.0), vec3(1.0 / 2.2)) * tint, c.a * alpha); }" });
  p.lensMesh = new THREE.Mesh(quad, p.lensMat); p.lensScene = new THREE.Scene(); p.lensScene.add(p.lensMesh);
  p.inkMat = new THREE.MeshBasicMaterial({ color: 0x000000, fog: false });
  p.warmFrameShaders = true; // the frame composite compiles on first use: do it at load, not at the first hit (a visible hitch)
  p.rtFrame = new THREE.WebGLRenderTarget(p.canvas.width, p.canvas.height, { type: THREE.UnsignedByteType, minFilter: THREE.LinearFilter, magFilter: THREE.LinearFilter }); // the held-frame cache, allocated now
  p.frameMat = new THREE.ShaderMaterial({ uniforms: { sil: { value: null }, energy: { value: null }, lines: { value: null }, paper: { value: new THREE.Color(1, 1, 1) }, ink: { value: new THREE.Color(0, 0, 0) }, hot: { value: new THREE.Color(0, 0, 0) }, mark: { value: new THREE.Color(0, 0, 0) }, linesColor: { value: new THREE.Color(0, 0, 0) },
      hotT: { value: 0.8 }, markT: { value: 0.22 }, linesMode: { value: 0 }, linesScale: { value: 1.6 }, linesStrength: { value: 1 }, hole: { value: 0.08 }, aspect: { value: 16 / 9 }, focus: { value: new THREE.Vector2(0.5, 0.5) }, seed: { value: 0 },
      warp: { value: 1 }, grow: { value: 1 }, smear: { value: 1 }, outline: { value: 1 }, hatch: { value: 0 }, splatter: { value: 1 }, zoom: { value: 0.04 }, shake: { value: 0.008 }, flash: { value: 0 }, lineart: { value: 0 }, rim: { value: 0 }, soot: { value: 0 }, mass: { value: 0 },
      segs: { value: [new THREE.Vector4(), new THREE.Vector4(), new THREE.Vector4(), new THREE.Vector4()] }, segW: { value: [0, 0, 0, 0] }, segN: { value: 0 }, specks: { value: Array.from({ length: 48 }, () => new THREE.Vector2()) }, speckN: { value: 0 },
      wedge: { value: 1 }, star: { value: 0 }, voidK: { value: 0 }, crackK: { value: 0 }, boltsK: { value: 0 }, speckK: { value: 1 }, smoke: { value: 0 }, abstractK: { value: 0 }, vanish: { value: new THREE.Vector2(0.5, 0.5) }, hasVanish: { value: 0 },
      textTex: { value: null }, textOn: { value: 0 }, textPos: { value: new THREE.Vector2(0.5, 0.5) }, textSize: { value: 0.5 }, textRot: { value: 0 }, textColor: { value: new THREE.Color(0, 0, 0) },
      textStretch: { value: 1 }, textSquash: { value: 1 }, textOffset: { value: 0 }, bandOn: { value: 0 }, bandLines: { value: 1 }, bandColor: { value: new THREE.Color(0, 0, 0) },
      textSplit: { value: 1 }, textGlint: { value: -1 }, textTrail: { value: 0 }, textMid: { value: 0.49 }, accentColor: { value: new THREE.Color(1, 1, 1) }, bandOffset: { value: 0 },
      coverOn: { value: 0 }, cutAngle: { value: 0 }, sliceGap: { value: 0 }, sliceSlide: { value: 0 }, cutFlash: { value: 0 }, cardPaper: { value: new THREE.Color(0, 0, 0) }, cardInk: { value: new THREE.Color(1, 1, 1) },
      rough: { value: 0 }, drips: { value: 0 }, blood: { value: new THREE.Color(0.5, 0, 0) }, spin: { value: 0 }, claws: { value: 1 }, clawSpacing: { value: 0.16 }, jag: { value: 0 }, shatter: { value: 0 }, crawl: { value: 1 }, distort: { value: 0 }, fTime: { value: 0 }, spot: { value: 0 }, reveal: { value: 1 },
      cutPts: { value: Array.from({ length: 24 }, () => new THREE.Vector2()) }, cutW: { value: new Array(24).fill(0) }, cutN: { value: 0 }, cutDir: { value: new THREE.Vector2(1, 0) },
      slashK: { value: 0 }, splitK: { value: 0 }, splitSlide: { value: 0 }, cutSmearK: { value: 0 }, flareK: { value: 0 }, selectiveK: { value: 0 } },
    vertexShader: "varying vec2 vUv; void main(){ vUv = uv; gl_Position = vec4(position.xy, 0.0, 1.0); }",
    fragmentShader: FRAME_FS });
}

// the effect's data at this instant: every alive beam / tube as a world axis (from -> to, width), live particles
export function frameDataFor(p, f) {
  const F = p.worldPoint(f.focus); const axes = []; const pts = [];
  for (const l of p.layers) {
    const el = l.el; if (!el || el.frames === false) continue; // an opted-out layer seeds no axes / specks either
    if (l.strips && l.strips.length && l.strips[0].mesh.visible) { const a = p.worldPoint(el.from || el.target || [0, 0, 0]), b = p.worldPoint(el.to || [0, 1, 0]); const w = (typeof el.width === "number" ? el.width : numAt(el.width, 0.5, 1)) * p.scale; axes.push({ a, b, w }); }
    else if (l.mesh && l.mesh.visible && l.native && (el.shape === "tube" || el.shape === "cone") && el.aim != null) { const a = p.worldPoint(el.point || [0, 0, 0]), b = p.worldPoint(el.aim); const ws = new THREE.Vector3(); l.mesh.getWorldScale(ws); axes.push({ a, b, w: Math.max(0.5, (l.native ? l.native.x : 1) * Math.max(ws.x, ws.z) * 0.5) }); }
    if (l.live && l.live.length) { for (let i = 0; i < l.live.length && pts.length < 48; i += Math.max(1, Math.floor(l.live.length / 12))) pts.push(l.live[i].pos); }
  }
  // the SLASH (impact frames v4): every visible arc mesh's centreline (row 1 of its 2-row grid: v = 0.5) and its band's
  // edges (rows 0 and 2) in the world, 20 samples; a point the sweep / erode has hidden (vertex alpha) carries no stroke.
  // The arc nearest the hit is the frame's cut.
  let cut = null;
  for (const l of p.layers) {
    const el = l.el; if (!el || el.shape !== "arc" || !l.mesh || !l.mesh.visible) continue;
    const g = l.mesh.geometry, gr = g.userData.grid; if (!gr || gr.rows % 2) continue;
    const pos = g.attributes.position, col = g.attributes.color, w = gr.cols + 1, n = gr.strands || 1, cr = gr.rows / 2, per = w * (gr.rows + 1);
    const c0 = Math.floor(n / 2) * per, c1 = n % 2 ? c0 : c0 - per; // an even count: the mean of the two central strands
    l.mesh.updateMatrixWorld(true);
    const at = (k) => new THREE.Vector3().fromBufferAttribute(pos, c1 + k).add(new THREE.Vector3().fromBufferAttribute(pos, c0 + k)).multiplyScalar(0.5).applyMatrix4(l.mesh.matrixWorld);
    const cp = [];
    for (let k = 0; k < 20; k++) { const i = Math.round((k / 19) * gr.cols); cp.push({ mid: at(cr * w + i), lo: at(i), hi: at(gr.rows * w + i), vis: !col || col.getW(c0 + cr * w + i) > 0.15 }); }
    const dmin = Math.min(...cp.map((c) => c.mid.distanceTo(F)));
    if (!cut || dmin < cut.d) cut = { d: dmin, pts: cp, name: el.name };
  }
  // the axis nearest the hit first; the hit end first on each
  for (const x of axes) { if (x.b.distanceTo(F) < x.a.distanceTo(F)) { const t = x.a; x.a = x.b; x.b = t; } x.dist = x.a.distanceTo(F); }
  axes.sort((a, b) => a.dist - b.dist);
  return { F, axes: axes.slice(0, 4), pts, cut };
}

// the scene objects of every layer with `frames: false` - kept out of every impact-frame style (review 2026-10-25: the
// comic / anime styles and debris chunks ignored it at first)
export function noFrameObjectsFor(p) {
  const set = new Set();
  for (const l of p.layers) {
    if (!l.el || l.el.frames !== false) continue;
    if (l.mesh) set.add(l.mesh); if (l.meshes) for (const m of l.meshes) set.add(m); if (l.twinLayer && l.twinLayer.mesh) set.add(l.twinLayer.mesh);
    if (l.strips) for (const st of l.strips) set.add(st.mesh);
    if (l.chunks) for (const c of l.chunks) if (c.mesh) set.add(c.mesh);
  }
  return set;
}

// the environment a mirror reflects (reflectance): the booth's sky as an equirect gradient - zenith, a slightly brighter
// horizon, the ground below - prefiltered once (PMREM) and shared by every reflective mesh
export function envMapFor(p) {
  if (p.envTex) return p.envTex;
  const e = p.env || {}, c = document.createElement("canvas"); c.width = 256; c.height = 128; const g = c.getContext("2d");
  const css = (v, d) => "#" + (v && v.isColor ? v : new THREE.Color(v == null ? d : v)).getHexString();
  const hz = (e.horizon && e.horizon.isColor ? e.horizon.clone() : new THREE.Color(e.horizon == null ? 0x8090a0 : e.horizon)).multiplyScalar(1.6);
  const gr = g.createLinearGradient(0, 0, 0, 128);
  gr.addColorStop(0, css(e.zenith, 0x203050)); gr.addColorStop(0.46, css(e.horizon, 0x8090a0)); gr.addColorStop(0.5, "#" + hz.getHexString());
  gr.addColorStop(0.54, css(e.ground, 0x302820)); gr.addColorStop(1, css(e.ground, 0x302820));
  g.fillStyle = gr; g.fillRect(0, 0, 256, 128);
  const t = new THREE.CanvasTexture(c); t.mapping = THREE.EquirectangularReflectionMapping; t.colorSpace = THREE.SRGBColorSpace;
  const pm = new THREE.PMREMGenerator(p.renderer); p.envTex = pm.fromEquirectangular(t).texture; pm.dispose(); t.dispose();
  return p.envTex;
}

// the SUBJECT of an impact frame, from the current camera: what the frame will draw (its energy by brightness - lights
// stay on for lit layers - and its silhouettes as ink) as a 128x72 mask -> the box holding 3-97 % of its pixels, in NDC
// (cx, cy, half spans hx, hy) + the share of the frame it covers. Sprites draw with their own instanced shader, so the
// energy pass renders normally; only the silhouettes take the ink override. null when nothing is drawn.
export function subjectMaskFor(p, energy, sil) {
  const r = p.renderer, s = p.scene, cam = p.camera, W = 128, H = 72;
  const rt = p.rtSubj || (p.rtSubj = new THREE.WebGLRenderTarget(W, H, { type: THREE.UnsignedByteType }));
  const buf = p.subjBuf || (p.subjBuf = new Uint8Array(W * H * 4)); const mask = new Uint8Array(W * H);
  const vis = s.children.map((o) => [o, o.visible]); const was = new Map(vis); const bg = s.background, ov = s.overrideMaterial, fog = s.fog, fogD = fog ? fog.density : 0;
  s.background = null; if (fog) fog.density = 0; r.setClearColor(0x000000, 1);
  const pass = (objs, override) => {
    for (const [o] of vis) if (!o.isLight) o.visible = false;
    for (const o of objs) if (was.get(o)) o.visible = true; // only what was showing (review: dead layers' meshes are hidden)
    s.overrideMaterial = override; r.setRenderTarget(rt); r.clear(); r.render(s, cam); r.readRenderTargetPixels(rt, 0, 0, W, H, buf);
    for (let i = 0; i < W * H; i++) if (Math.max(buf[i * 4], buf[i * 4 + 1], buf[i * 4 + 2]) > 24) mask[i] = 1;
  };
  pass(energy, null);
  if (sil.length) { p.inkMat.color.setRGB(1, 1, 1); pass(sil, p.inkMat); }
  for (const [o, v] of vis) o.visible = v; s.overrideMaterial = ov; s.background = bg; if (fog) fog.density = fogD; r.setRenderTarget(null);
  // particles smaller than a mask pixel never rasterize (noctiluca's 0.27-stud plankton: an empty mask, an unaimed
  // camera): splat every live particle's projected position too - sprite instances (iPos) and swarm instances
  const pv = new THREE.Vector3(), mtx = new THREE.Matrix4();
  const splat = () => { if (pv.z < -1 || pv.z > 1 || Math.abs(pv.x) > 1 || Math.abs(pv.y) > 1) return; const x = Math.min(W - 1, ((pv.x + 1) / 2 * W) | 0), y = Math.min(H - 1, ((pv.y + 1) / 2 * H) | 0); mask[y * W + x] = 1; };
  for (const o of energy) {
    if (!was.get(o)) continue;
    const g = o.geometry;
    if (o.isInstancedMesh) { for (let k = 0; k < o.count; k++) { o.getMatrixAt(k, mtx); pv.setFromMatrixPosition(mtx).applyMatrix4(o.matrixWorld).project(cam); splat(); } }
    else if (g && g.attributes && g.attributes.iPos) { const a = g.attributes.iPos.array, c = g.instanceCount || 0; for (let k = 0; k < c; k++) { pv.set(a[k * 3], a[k * 3 + 1], a[k * 3 + 2]).project(cam); splat(); } }
  }
  const cols = new Float64Array(W), rows = new Float64Array(H); let n = 0;
  for (let y = 0; y < H; y++) for (let x = 0; x < W; x++) if (mask[y * W + x]) { cols[x]++; rows[y]++; n++; }
  if (n < 6) return null;
  const span = (h) => { let acc = 0, lo = 0, hi = h.length - 1; for (let i = 0; i < h.length; i++) { acc += h[i]; if (acc >= n * 0.03) { lo = i; break; } }
    acc = 0; for (let i = h.length - 1; i >= 0; i--) { acc += h[i]; if (acc >= n * 0.03) { hi = i; break; } } return [lo, hi + 1]; };
  const [x0, x1] = span(cols), [y0, y1] = span(rows); // readPixels rows run bottom-up: row 0 = NDC y -1
  return { cx: ((x0 + x1) / W) - 1, cy: ((y0 + y1) / H) - 1, hx: (x1 - x0) / W, hy: (y1 - y0) / H, share: n / (W * H) };
}

// camera "subject" (2026-10-24, the owner on nine originals: "bad impact frames" - the frames kept the wide shot, the
// effect a speck in an empty frame): aim at the subject's box and zoom until it fills `fill` (0.8) of the frame, then
// roll (-9 degrees: a dutch angle). A crop, not a dolly: a telephoto close-up of the effect itself.
export function frameOnSubjectFor(p, f, energy, sil) {
  const m = p.subjectMask(energy, sil); if (!m) return;
  const cam = p.camera, fill = f.fill || 0.8, fov0 = cam.fov, pos0 = cam.position.clone(), quat0 = cam.quaternion.clone();
  const ctr = new THREE.Vector3(m.cx, m.cy, 0.5).unproject(cam);
  const tanH = Math.tan((fov0 * DEG) / 2) * Math.max(m.hx, m.hy, 0.02) / fill;
  cam.lookAt(ctr); cam.rotateZ((f.roll == null ? -9 : f.roll) * DEG);
  const clampFov = (v) => Math.min(Math.min(100, fov0 * 1.6), Math.max(6, v));
  cam.fov = clampFov((2 * Math.atan(tanH)) / DEG); cam.updateProjectionMatrix();
  // once more from where it now looks (review 2026-10-25: a box near the frame's edge came out ~0.55 instead of 0.82)
  // a subject lost after aiming (a few just-spawned particles zoomed into empty space - noctiluca's first beat) -> the
  // frame keeps the view it had
  const m2 = p.subjectMask(energy, sil); if (!m2) { cam.position.copy(pos0); cam.quaternion.copy(quat0); cam.fov = fov0; cam.updateProjectionMatrix(); return; }
  const got = Math.max(m2.hx, m2.hy); if (got < 0.02) return;
  // bounded (a sparse subject - a few particles - re-measures far smaller from close up: unbounded, noctiluca zoomed
  // 62 -> 44 -> 6 degrees and lost it), and kept only if the subject is still in the frame
  const fov1 = cam.fov, want = (2 * Math.atan(Math.tan((fov1 * DEG) / 2) * got / fill)) / DEG;
  cam.fov = clampFov(Math.min(fov1 * 1.4, Math.max(fov1 * 0.6, want))); cam.updateProjectionMatrix();
  if (!p.subjectMask(energy, sil)) { cam.fov = fov1; cam.updateProjectionMatrix(); }
}

export function frameCameraFor(p, f, data) {
  const cam = p.camera;
  const F = p.worldPoint(f.focus); const A = p.actor.group.position.clone().add(new THREE.Vector3(0, 3, 0));
  if (f.camera === "cut" && data && data.cut) { // impact frames v4: SQUARE to the slash (on its arc's plane normal, the side the camera
    // already watches from), the whole cut and the figure in frame, a dutch roll - the cut reads as the shape it is
    const P = data.cut.pts.map((c) => c.mid), a = P[0], b = P[P.length - 1], m = P[Math.floor(P.length / 2)];
    const nrm = new THREE.Vector3().subVectors(b, a).cross(new THREE.Vector3().subVectors(m, a)); if (nrm.lengthSq() < 1e-8) nrm.set(1, 0, 0); nrm.normalize();
    if (nrm.dot(cam.position.clone().sub(m)) < 0) nrm.negate();
    const box = new THREE.Box3().setFromPoints([...P, p.actor.group.position.clone(), A.clone().add(new THREE.Vector3(0, 2, 0))]);
    const ctr = box.getCenter(new THREE.Vector3()), ext = box.getSize(new THREE.Vector3()).length(), fov = 52;
    cam.position.copy(ctr).addScaledVector(nrm, (ext * 0.5 * 1.15) / Math.tan((fov * DEG) / 2)); if (cam.position.y < 0.6) cam.position.y = 0.6;
    cam.lookAt(ctr); cam.rotateZ(-8 * DEG); cam.fov = fov; cam.updateProjectionMatrix(); return;
  }
  const axis = data && data.axes.length && data.axes[0].dist < 6 ? data.axes[0] : null;
  if (axis && (f.camera === "closeup" || f.camera === "low" || f.camera === "wide")) {
    const bd = axis.b.clone().sub(axis.a); bd.y *= 0.3; if (bd.lengthSq() < 1e-4) bd.set(0, 0, -1); bd.normalize();
    const side = new THREE.Vector3().crossVectors(new THREE.Vector3(0, 1, 0), bd); if (side.lengthSq() < 1e-6) side.set(1, 0, 0); side.normalize();
    const P = { closeup: { back: 9, side: 5, up: 3.5, ahead: 12, fov: 66, roll: -7, mixA: 0.5 }, low: { back: 7.5, side: 4, up: 1.0, ahead: 10, fov: 76, roll: 9, mixA: 0.45 }, wide: { back: 18, side: 12, up: 7, ahead: 26, fov: 58, roll: -11, mixA: 0.4 } }[f.camera];
    const pos = F.clone().sub(bd.clone().multiplyScalar(P.back)).add(side.multiplyScalar(P.side)).add(new THREE.Vector3(0, P.up, 0)); if (pos.y < 0.6) pos.y = 0.6;
    const look = F.clone().add(bd.multiplyScalar(P.ahead)).add(new THREE.Vector3(0, 1, 0)).lerp(A, P.mixA);
    cam.position.copy(pos); cam.lookAt(look); cam.rotateZ(P.roll * DEG); cam.fov = P.fov; cam.updateProjectionMatrix();
    // fit: the figure whole (feet, head, the blade tip) stays inside 90 % of the frame — widen the lens if it does not
    const marks = [p.actor.group.position.clone(), A.clone().add(new THREE.Vector3(0, 2.5, 0)), p.anchor("tip") || A];
    for (let k = 0; k < 6; k++) { let over = 0; for (const m of marks) { const v = m.clone().project(cam); over = Math.max(over, Math.abs(v.x) - 0.9, Math.abs(v.y) - 0.9); } if (over <= 0) break; cam.fov = Math.min(100, cam.fov * (1 + over * 0.6 + 0.05)); cam.updateProjectionMatrix(); }
    return;
  }
  const presets = { closeup: { az: 40, el: -12, k: 0.9, min: 7, fov: 62, roll: -6, look: 0.45 }, low: { az: 25, el: -32, k: 0.7, min: 6.5, fov: 72, roll: 8, look: 0.4 }, wide: { az: 70, el: 16, k: 1.5, min: 14, fov: 56, roll: -10, look: 0.5 } };
  const pr = typeof f.camera === "object" ? Object.assign({}, presets.closeup, f.camera) : (presets[f.camera] || presets.closeup);
  const FA = A.clone().sub(F); let dist = FA.length();
  const curFwd = new THREE.Vector3(); cam.getWorldDirection(curFwd); curFwd.y = 0; if (curFwd.lengthSq() < 1e-6) curFwd.set(0, 0, -1); curFwd.normalize();
  let fdir, L, r;
  if (dist > 40 || dist < 0.5) { // the hit is its own subject (a landing point far from the rig): frame the hit from the current side
    fdir = curFwd.clone().negate(); L = F.clone().add(new THREE.Vector3(0, 5, 0)); r = pr.min * 2.4;
  } else { fdir = FA.clone().normalize(); L = F.clone().lerp(A, pr.look); r = Math.max(pr.min, dist * pr.k); }
  const azR = pr.az * DEG, elR = pr.el * DEG;
  const side = new THREE.Vector3().crossVectors(new THREE.Vector3(0, 1, 0), fdir); if (side.lengthSq() < 1e-6) side.set(1, 0, 0); side.normalize();
  const dirH = fdir.clone().multiplyScalar(Math.cos(azR)).add(side.multiplyScalar(Math.sin(azR))); dirH.y = 0; dirH.normalize();
  const pos = L.clone().add(dirH.multiplyScalar(r * Math.cos(elR))).add(new THREE.Vector3(0, r * Math.sin(elR), 0));
  if (pos.y < 0.6) pos.y = 0.6;
  cam.position.copy(pos); cam.lookAt(L); cam.rotateZ(pr.roll * DEG); cam.fov = pr.fov; cam.updateProjectionMatrix();
}

// impact style "frame": the frame built from the scene — pass A the subjects as a mask, pass B the effect's energy over
// black, then the composite (the drawing). The result goes to the screen, the metrics target and the record target.
export function blitFrameFor(p) { // the composed frame from the cache to the screen, the metrics target and the record target
  const r = p.renderer; r.outputColorSpace = THREE.LinearSRGBColorSpace;
  if (!p.blitMat) p.blitMat = new THREE.ShaderMaterial({ uniforms: { tex: { value: null } }, depthTest: false, depthWrite: false,
    vertexShader: "varying vec2 vUv; void main(){ vUv = uv; gl_Position = vec4(position.xy, 0.0, 1.0); }",
    fragmentShader: "uniform sampler2D tex; varying vec2 vUv; void main(){ gl_FragColor = texture2D(tex, vUv); }" });
  p.blitMat.uniforms.tex.value = p.rtFrame.texture; p.postMesh.material = p.blitMat;
  r.setRenderTarget(null); r.render(p.postScene, p.postCam);
  r.setRenderTarget(p.rtMetrics); r.render(p.postScene, p.postCam); r.setRenderTarget(null); p.sampleMetrics();
  if (p.record) {
    if (!p.rtFinal) p.rtFinal = new THREE.WebGLRenderTarget(p.canvas.width, p.canvas.height, { type: THREE.UnsignedByteType, minFilter: THREE.LinearFilter, magFilter: THREE.LinearFilter });
    r.setRenderTarget(p.rtFinal); r.render(p.postScene, p.postCam); r.setRenderTarget(null);
  }
}

export function warmFrameFor(p) { // compile the frame composite + the blit once, off-screen, so the first impact frame does not stall
  if (!p.warmFrameShaders) return; p.warmFrameShaders = false;
  const r = p.renderer; const u = p.frameMat.uniforms; u.sil.value = p.rtA.texture; u.energy.value = p.rtScene.texture; u.lines.value = p.rtA.texture; u.textTex.value = p.rtA.texture;
  for (const [lm, tx] of [[1, 0], [2, 1], [5, 1], [4, 0]]) { u.linesMode.value = lm; u.textOn.value = tx; u.smoke.value = 1; u.segN.value = 1; u.speckN.value = 1; u.star.value = 1; p.postMesh.material = p.frameMat; r.setRenderTarget(p.rtMetrics); r.render(p.postScene, p.postCam); }
  u.smoke.value = 0; u.segN.value = 0; u.speckN.value = 0; u.textOn.value = 0; r.setRenderTarget(null);
}

export function drawComicFor(p) { // impact style "comic": the real lit scene printed as a comic page (panels, halftone, spot inks, action lines, an SFX balloon)
  p.frameSubject = null; // (review 2026-10-25) a comic frame measures no subject: no stale sf from an earlier frame
  const r = p.renderer, f = p.frame, s = p.scene, C = f.comic;
  const cp = p.camera.position; const W = p.canvas.width, H = p.canvas.height;
  const ft = p.frameTime == null ? p.time : p.frameTime;
  const key = `${f.name}|${p.view}|${Math.floor(ft * 24)}|${W}x${H}|${cp.x.toFixed(1)},${cp.y.toFixed(1)},${cp.z.toFixed(1)}|comic`;
  if (p.rtFrame && (p.rtFrame.width !== W || p.rtFrame.height !== H)) { p.rtFrame.dispose(); p.rtFrame = null; p.frameKey = null; }
  if (!p.rtFrame) p.rtFrame = new THREE.WebGLRenderTarget(W, H, { type: THREE.UnsignedByteType, minFilter: THREE.LinearFilter, magFilter: THREE.LinearFilter });
  if (p.frameKey === key) { p.blitFrame(); return; }
  if (!p.comicMat) p.comicMat = new THREE.ShaderMaterial({ depthTest: false, depthWrite: false,
    uniforms: { scene: { value: null }, word: { value: null }, aspect: { value: 1 }, focus: { value: new THREE.Vector2(0.5, 0.5) }, focus2: { value: new THREE.Vector2(0.5, 0.5) },
      paper: { value: new THREE.Color() }, ink: { value: new THREE.Color() }, spot: { value: new THREE.Color() }, spot2: { value: new THREE.Color() }, wordColor: { value: new THREE.Color() }, balloonColor: { value: new THREE.Color() },
      panels: { value: 1 }, slant: { value: 0 }, zoom: { value: new THREE.Vector3(1, 1, 1) }, cell: { value: 0.012 }, misreg: { value: 0.004 }, linesMode: { value: 1 },
      wordOn: { value: 0 }, wordPos: { value: new THREE.Vector2(0.5, 0.5) }, wordSize: { value: 0.3 }, wordRot: { value: 0 }, balloon: { value: 0 }, invert: { value: 0 },
      seed: { value: 1 }, px: { value: new THREE.Vector2(1 / W, 1 / H) }, push: { value: 1 }, shakeOff: { value: new THREE.Vector2() },
      mask: { value: null }, expose: { value: 1.6 }, skyTone: { value: new THREE.Color(0.55, 0.75, 1.0) } },
    vertexShader: "varying vec2 vUv; void main(){ vUv = uv; gl_Position = vec4(position.xy, 0.0, 1.0); }",
    fragmentShader: COMIC_FS });
  const noFrame = p.noFrameObjects(); // `frames: false` layers stay out of comic / anime frames too
  const saved = []; for (const o of s.children) { if (o.isLine || o.isLineSegments || noFrame.has(o)) { saved.push([o, o.visible]); o.visible = false; } }
  const cam = p.camera; const camSaved = { pos: cam.position.clone(), quat: cam.quaternion.clone(), fov: cam.fov };
  const data = p.frameData(f);
  if (f.camera && f.camera !== "none") p.frameCamera(f, data);
  const reforced = []; if (f.camera && f.camera !== "none") for (const l of p.layers) if (l.forcedRemake && l.mesh && l.mesh.visible) { reforced.push([l.mesh, l.mesh.matrix.clone()]); l.mesh.matrix.copy(l.forcedRemake(cam.position)); } // (a forced layer at THIS camera's size)
  const lin = (c) => c.clone().convertSRGBToLinear();
  r.outputColorSpace = THREE.LinearSRGBColorSpace; r.setClearColor(0x000000, 1);
  r.setRenderTarget(p.rtScene); r.clear(); r.render(s, cam);
  // the object mask: the same shot without the backdrop (sky, floor, decals, the moon): what is drawn vs the empty page
  // (an InstancedMesh is never backdrop: a swarm's Ball particles are SphereGeometry and were erased from every frame -
  // ember_murmuration's embers, 2026-10-24)
  const hid = []; for (const o of s.children) { const gt = o.geometry && o.geometry.type; if (o.visible && !o.isInstancedMesh && (gt === "PlaneGeometry" || gt === "SphereGeometry" || gt === "CircleGeometry")) { hid.push(o); o.visible = false; } }
  const bg = s.background, fogD = s.fog ? s.fog.density : 0; s.background = null; if (s.fog) s.fog.density = 0;
  if (!p.rtMask || p.rtMask.width !== W >> 1) { if (p.rtMask) p.rtMask.dispose(); p.rtMask = new THREE.WebGLRenderTarget(W >> 1, H >> 1, { type: THREE.HalfFloatType }); }
  r.setRenderTarget(p.rtMask); r.clear(); r.render(s, cam);
  for (const o of hid) o.visible = true; s.background = bg; if (s.fog) s.fog.density = fogD;
  const u = p.comicMat.uniforms; u.scene.value = p.rtScene.texture; u.mask.value = p.rtMask.texture; u.expose.value = C.expose;
  if (!C.anime) u.skyTone.value.copy(lin(C.skyTone)); u.aspect.value = W / H; u.px.value.set(1 / W, 1 / H);
  const toUv = (pt) => { const v = pt.clone().project(cam); return [(v.x + 1) / 2, (v.y + 1) / 2]; };
  const f1 = toUv(p.worldPoint(f.focus)); u.focus.value.set(f1[0], f1[1]);
  const f2 = f.focus2 != null ? toUv(p.worldPoint(f.focus2)) : f1; u.focus2.value.set(f2[0], f2[1]);
  if (!C.anime) for (const k of ["paper", "ink", "spot", "spot2", "wordColor", "balloonColor"]) u[k].value.copy(lin(C[k]));
  if (!C.anime) { u.panels.value = C.panels; u.slant.value = C.slant * DEG; u.zoom.value.set(C.zoom[0], C.zoom[1], C.zoom[2]); u.cell.value = C.halftone; u.misreg.value = C.misreg; }
  if (!C.anime) { u.linesMode.value = C.lines; u.balloon.value = C.balloon ? 1 : 0; u.invert.value = C.invert ? 1 : 0; u.push.value = C.push; }
  u.seed.value = Math.floor(ft * 24) + 1; const sk = C.shake || 0; u.shakeOff.value.set((Math.sin(ft * 157.0) * 0.5) * sk, (Math.cos(ft * 131.0) * 0.5) * sk);
  u.wordOn.value = C.word ? 1 : 0; if (C.word) { u.word.value = C.word; u.wordPos.value.set(C.wordPos[0], C.wordPos[1]); u.wordSize.value = C.wordSize; u.wordRot.value = C.wordRot * DEG; } else u.word.value = p.rtA.texture;
  if (C.anime) { // the anime cut-in: its own shader over the same scene render + mask
    if (!p.animeMat) p.animeMat = new THREE.ShaderMaterial({ depthTest: false, depthWrite: false,
      uniforms: { scene: { value: null }, mask: { value: null }, aspect: { value: 1 }, focus: { value: new THREE.Vector2(0.5, 0.5) }, px: { value: new THREE.Vector2() },
        look: { value: 0 }, shadowC: { value: new THREE.Color() }, lightC: { value: new THREE.Color() }, hatchC: { value: new THREE.Color() }, energyC: { value: new THREE.Color() },
        coreC: { value: new THREE.Color() }, edgeC: { value: new THREE.Color() }, linesC: { value: new THREE.Color() }, zoom: { value: 1 }, linesK: { value: 1 }, coreSize: { value: 0.18 },
        expose: { value: 2.2 }, seed: { value: 1 } },
      vertexShader: "varying vec2 vUv; void main(){ vUv = uv; gl_Position = vec4(position.xy, 0.0, 1.0); }", fragmentShader: ANIME_FS });
    const a = p.animeMat.uniforms; a.scene.value = p.rtScene.texture; a.mask.value = p.rtMask.texture; a.aspect.value = W / H; a.px.value.set(1 / W, 1 / H);
    a.focus.value.copy(u.focus.value); a.look.value = C.look; a.zoom.value = C.zoom; a.linesK.value = C.linesK; a.coreSize.value = C.coreSize; a.expose.value = C.expose; a.seed.value = Math.floor(ft * 24) + 1;
    for (const [k2, v] of [["shadowC", C.shadow], ["lightC", C.light], ["hatchC", C.hatch], ["energyC", C.energy], ["coreC", C.core], ["edgeC", C.edge], ["linesC", C.lines]]) a[k2].value.copy(lin(v));
    p.postMesh.material = p.animeMat;
  } else p.postMesh.material = p.comicMat;
  r.setRenderTarget(p.rtFrame); r.render(p.postScene, p.postCam); r.setRenderTarget(null); p.frameKey = key;
  for (const [o, v] of saved) o.visible = v;
  for (const [mesh, mx] of reforced) mesh.matrix.copy(mx);
  cam.position.copy(camSaved.pos); cam.quaternion.copy(camSaved.quat); cam.fov = camSaved.fov; cam.updateProjectionMatrix();
  p.blitFrame();
}

export function drawFrameFor(p) {
  const r = p.renderer, f = p.frame, s = p.scene;
  const cp = p.camera.position; const W = p.canvas.width, H = p.canvas.height;
  const ft = p.frameTime == null ? p.time : p.frameTime;
  const key = `${f.name}|${p.view}|${Math.floor(ft * 24)}|${W}x${H}|${cp.x.toFixed(1)},${cp.y.toFixed(1)},${cp.z.toFixed(1)}`;
  if (p.rtFrame && (p.rtFrame.width !== W || p.rtFrame.height !== H)) { p.rtFrame.dispose(); p.rtFrame = null; p.frameKey = null; }
  if (!p.rtFrame) p.rtFrame = new THREE.WebGLRenderTarget(W, H, { type: THREE.UnsignedByteType, minFilter: THREE.LinearFilter, magFilter: THREE.LinearFilter });
  if (p.frameKey === key) { p.blitFrame(); return; } // the clock stands still on a held frame: draw it once
  const saved = []; const sil = []; const energy = [];
  // a layer with `frames: false` stays out of the impact frames (2026-10-25: quenchstrike's heat-shimmer dome and water ring
  // inked as a giant dark dome over the strike, and took the subject camera's box)
  const noFrame = p.noFrameObjects();
  for (const o of s.children) {
    saved.push([o, o.visible]);
    if (noFrame.has(o)) { o.visible = false; continue; }
    if (o === p.actor.group) { if (!o.userData.hidden) sil.push(o); continue; }
    if (o.isLight) continue; // lights stay: hiding them changes every lit material's program (a hitch on the way back)
    if (o.isLine || o.isLineSegments) { o.visible = false; continue; }
    // a swarm (InstancedMesh) is never backdrop: its lit rocks are ink figures, its Neon embers are energy (both were
    // erased - Ball swarms as "sky spheres", Block swarms as non-debris boxes: ember_murmuration, gravity_lance 2026-10-24)
    if (o.isInstancedMesh) { if (o.material && o.material.isMeshLambertMaterial) sil.push(o); else energy.push(o); continue; }
    const gt = o.geometry && o.geometry.type;
    if (gt === "PlaneGeometry" || gt === "SphereGeometry" || gt === "CircleGeometry") { o.visible = false; continue; } // floor, sky, moon, decals, the contact shadow: paper
    if (gt === "BoxGeometry" && o.material && o.material.isMeshLambertMaterial) { if (f.subject === "all" || o.userData.debris) sil.push(o); else o.visible = false; continue; }
    energy.push(o);
  }
  const cam = p.camera; const camSaved = { pos: cam.position.clone(), quat: cam.quaternion.clone(), fov: cam.fov };
  const data = p.frameData(f);
  if (f.draw.semantic) { // the beams and tubes are drawn as wedges from their axes: their renders leave the energy pass
    const drawn = new Set(); for (const l of p.layers) { if (l.strips) for (const st of l.strips) drawn.add(st.mesh); if (l.native && l.mesh) drawn.add(l.mesh); }
    for (let i = energy.length - 1; i >= 0; i--) if (drawn.has(energy[i])) { energy[i].visible = false; energy.splice(i, 1); }
  }
  if (f.camera === "subject") p.frameOnSubject(f, energy, sil);
  else if (f.camera && f.camera !== "none") p.frameCamera(f, data);
  const reforced = []; if (f.camera && f.camera !== "none") for (const l of p.layers) if (l.forcedRemake && l.mesh && l.mesh.visible) { reforced.push([l.mesh, l.mesh.matrix.clone()]); l.mesh.matrix.copy(l.forcedRemake(cam.position)); } // (a forced layer at THIS camera's size)
  // how much of the frame its subject fills (the box's larger half span in NDC: 1 = edge to edge), whatever the camera
  const sm = p.subjectMask(energy, sil); p.frameSubject = { fill: sm ? +Math.max(sm.hx, sm.hy).toFixed(3) : 0, share: sm ? +sm.share.toFixed(3) : 0 };
  const lin = (c) => c.clone().convertSRGBToLinear();
  // the fog stays an object with density 0 (removing it would switch every material to its fog-less program
  // variant and back: a ~500 ms hitch on the first normal frame after the sequence)
  const prevOverride = s.overrideMaterial, prevBg = s.background, prevFog = s.fog, prevDensity = s.fog ? s.fog.density : 0; s.background = null; if (s.fog) s.fog.density = 0;
  r.outputColorSpace = THREE.LinearSRGBColorSpace;
  for (const o of energy) o.visible = false; for (const o of sil) o.visible = true;
  // an instanced swarm's per-particle colours multiply even an override material: grey rocks drew their white ink at
  // ~0.36, under the 0.5 ink threshold, and vanished (gravity_lance's frozen rubble) - drop them for the ink pass
  const instCol = sil.filter((o) => o.isInstancedMesh && o.instanceColor).map((o) => [o, o.instanceColor]); for (const [o] of instCol) o.instanceColor = null;
  s.overrideMaterial = p.inkMat; p.inkMat.color.setRGB(1, 1, 1);
  r.setClearColor(0x000000, 1); r.setRenderTarget(p.rtA); r.clear(); r.render(s, cam);
  for (const [o, c] of instCol) o.instanceColor = c;
  for (const o of sil) o.visible = false; for (const [o, v] of saved) if (energy.includes(o)) o.visible = v;
  s.overrideMaterial = null; r.setClearColor(0x000000, 1); r.setRenderTarget(p.rtScene); r.clear(); r.render(s, cam);
  const u = p.frameMat.uniforms; u.sil.value = p.rtA.texture; u.energy.value = p.rtScene.texture; u.paper.value.copy(lin(f.paper)); u.ink.value.copy(lin(f.ink)); u.hot.value.copy(lin(f.hot)); u.mark.value.copy(lin(f.mark)); u.linesColor.value.copy(lin(f.linesColor));
  const dw = f.draw; u.seed.value = dw.boil ? Math.floor(ft * 24) + 1 : 1; u.warp.value = dw.warp; u.grow.value = dw.grow; u.smear.value = dw.smear; u.outline.value = dw.outline; u.hatch.value = dw.hatch; u.splatter.value = dw.splatter; u.zoom.value = dw.zoom; u.shake.value = dw.shake; u.flash.value = dw.flash; u.lineart.value = dw.lineart ? 1 : 0; u.rim.value = dw.rim; u.soot.value = dw.soot; u.mass.value = dw.mass;
  u.hotT.value = f.hotT; u.markT.value = f.markT; u.linesMode.value = f.linesMode; u.lines.value = f.lines; u.linesScale.value = f.linesScale; u.linesStrength.value = f.linesStrength; u.hole.value = f.hole; u.aspect.value = p.canvas.width / p.canvas.height;
  const fp = p.worldPoint(f.focus).project(cam); u.focus.value.set((fp.x + 1) / 2, (fp.y + 1) / 2);
  const toUv = (pt) => { const v = pt.clone().project(cam); return v.z < 1 && v.z > -1 ? [(v.x + 1) / 2, (v.y + 1) / 2] : null; };
  let ns = 0; for (const x of data.axes) { const a = toUv(x.a), b = toUv(x.b); if (!a || !b || ns >= 4) continue; u.segs.value[ns].set(a[0], a[1], b[0], b[1]);
    const mid = x.a.clone().lerp(x.b, 0.15); const dcam = cam.position.distanceTo(mid); u.segW.value[ns] = Math.min(0.25, Math.max(0.012, (x.w * 1.2) / (2 * dcam * Math.tan(cam.fov * DEG / 2)))); ns++; }
  u.segN.value = ns; let np = 0; for (const pt of data.pts) { const v = toUv(pt); if (!v || np >= 48) continue; u.specks.value[np].set(v[0], v[1]); np++; } u.speckN.value = np;
  u.wedge.value = dw.abstract ? 0 : dw.wedge; u.star.value = dw.star; u.voidK.value = dw.void; u.crackK.value = dw.crack; u.boltsK.value = dw.bolts; u.speckK.value = dw.abstract ? 0 : dw.specks; u.smoke.value = dw.smoke; u.abstractK.value = dw.abstract ? 1 : 0;
  // the cut on screen: its centreline extended past both tips along their tangents (zero width there) so the line
  // divides the frame; the stroke's half-width = half the projected band (at least a hair), 0 where hidden
  let cn = 0; let cutMids = null; let cutWs = [];
  if (data.cut && (dw.slash > 0 || dw.split > 0 || f.linesMode === 6 || dw.cutSmear > 0)) {
    const A = p.canvas.width / p.canvas.height, Qv = (v) => new THREE.Vector2(v[0] * A, v[1]);
    const P = data.cut.pts.map((c) => ({ m: toUv(c.mid), lo: toUv(c.lo), hi: toUv(c.hi), vis: c.vis })).filter((c) => c.m);
    if (P.length >= 2) {
      const mids = P.map((c) => Qv(c.m)), ws = P.map((c) => (c.vis && c.lo && c.hi ? Math.max(0.006, Qv(c.lo).distanceTo(Qv(c.hi)) / 2) : 0));
      const n = mids.length, t0 = mids[0].clone().sub(mids[1]).normalize(), t1 = mids[n - 1].clone().sub(mids[n - 2]).normalize();
      const ext = [mids[0].clone().addScaledVector(t0, 3), ...mids, mids[n - 1].clone().addScaledVector(t1, 3)], wx = [0, ...ws, 0];
      cn = Math.min(24, ext.length); for (let i = 0; i < cn; i++) { u.cutPts.value[i].set(ext[i].x / A, ext[i].y); u.cutW.value[i] = wx[i]; }
      u.cutDir.value.set(1, 0); const dir = mids[n - 1].clone().sub(mids[0]); if (dir.lengthSq() > 1e-8) u.cutDir.value.copy(dir.normalize());
      cutMids = P.map((c, i) => (ws[i] > 0 ? c.m : null)).filter(Boolean); cutWs = ws.filter((x) => x > 0);
    }
  }
  if (!cn) u.cutDir.value.set(1, 0); // no arc this frame: cut lines run level, nothing is smeared along a stale cut
  u.flareK.value = dw.flare; u.selectiveK.value = dw.selective; u.cutN.value = cn; u.slashK.value = dw.slash; u.splitK.value = dw.split; u.splitSlide.value = dw.slide; u.cutSmearK.value = cn ? dw.cutSmear : 0;
  u.hasVanish.value = 0; if (data.axes.length) { const vp = toUv(data.axes[0].b); if (vp) { u.vanish.value.set(vp[0], vp[1]); u.hasVanish.value = 1; } }
  u.textOn.value = f.text && f.text.tex ? 1 : 0; if (f.text && f.text.tex) { u.textTex.value = f.text.tex; u.textSize.value = f.text.size; u.textRot.value = f.text.rot * DEG; u.textColor.value.copy(lin(f.text.color));
    const tp = f.text.at === "center" ? [0.5, 0.56] : f.text.at === "band" ? [0.5, u.focus.value.y < 0.5 ? 0.7 : 0.3] : (f.text.at ? toUv(p.worldPoint(f.text.at)) : null);
    u.textPos.value.set(tp ? tp[0] : u.focus.value.x, tp ? ((f.text.at === "center" || f.text.at === "band") ? tp[1] : Math.min(0.78, tp[1] + 0.22)) : Math.min(0.78, u.focus.value.y + 0.22));
    u.textStretch.value = f.text.stretch; u.textSquash.value = f.text.squash; u.textOffset.value = f.text.offset; u.bandOn.value = f.text.band ? 1 : 0; u.bandLines.value = f.text.bandLines; u.bandColor.value.copy(lin(f.text.bandColor));
    u.textSplit.value = f.text.split; u.textGlint.value = f.text.glint; u.textTrail.value = f.text.trail; u.textMid.value = f.text.mid; u.accentColor.value.copy(lin(f.hot)); u.bandOffset.value = f.text.bandOffset;
    u.rough.value = f.text.rough; u.drips.value = f.text.drips; u.blood.value.copy(lin(f.text.blood)); u.spin.value = f.text.spin * DEG;
    u.distort.value = f.text.distort; u.fTime.value = ft; u.spot.value = f.text.spot; u.reveal.value = f.text.reveal;
    u.claws.value = f.text.claws; u.clawSpacing.value = f.text.clawSpacing; u.jag.value = f.text.jag; u.shatter.value = f.text.shatter; u.crawl.value = f.text.crawl;
    u.coverOn.value = f.text.cover ? 1 : 0; u.cutAngle.value = f.text.cutAngle * DEG; u.sliceGap.value = f.text.gap; u.sliceSlide.value = f.text.slide; u.cutFlash.value = f.text.cutFlash;
    const cp2 = f.text.cardColor; u.cardPaper.value.copy(lin(cp2)); const lum = cp2.r * 0.3 + cp2.g * 0.59 + cp2.b * 0.11; u.cardInk.value.set(lum > 0.5 ? 0 : 1, lum > 0.5 ? 0 : 1, lum > 0.5 ? 0 : 1); }
  else u.coverOn.value = 0;
  p.postMesh.material = p.frameMat;
  r.setRenderTarget(p.rtFrame); r.render(p.postScene, p.postCam); r.setRenderTarget(null); p.frameKey = key;
  // the proof the frame DRAWS the cut (frames_draw_cut), by a CONTROL: the same frame drawn again with the stroke off
  // (slash 0, everything else identical) and both read across the cut where the zoom punch puts it. Only the stroke
  // differs between the two, so a pixel that CHANGED is the stroke - the arc's own glow, the split's inverted half or
  // the paper can never pass for it (two reviews broke every colour rule). Only for a frame that asks for the stroke.
  p.cutCheck = null;
  if (dw.slash > 0 && cutMids && cutMids.length > 2) {
    if (!p.rtFrameCtl || p.rtFrameCtl.width !== W || p.rtFrameCtl.height !== H) { if (p.rtFrameCtl) p.rtFrameCtl.dispose(); p.rtFrameCtl = new THREE.WebGLRenderTarget(W, H, { type: THREE.UnsignedByteType }); }
    u.slashK.value = 0; r.setRenderTarget(p.rtFrameCtl); r.render(p.postScene, p.postCam); r.setRenderTarget(null); u.slashK.value = dw.slash;
    const pa = new Uint8Array(4), pb = new Uint8Array(4), zoom = dw.zoom, F2 = u.focus.value, A = W / H;
    const changed = (x, y) => { if (x < 0.01 || x > 0.99 || y < 0.01 || y > 0.99) return null; const X = Math.floor(x * W), Y = Math.floor(y * H);
      r.readRenderTargetPixels(p.rtFrame, X, Y, 1, 1, pa); r.readRenderTargetPixels(p.rtFrameCtl, X, Y, 1, 1, pb);
      return Math.abs(pa[0] - pb[0]) + Math.abs(pa[1] - pb[1]) + Math.abs(pa[2] - pb[2]) > 60; };
    const toScreen = (m) => [F2.x + (m[0] - F2.x) / (1 - zoom), F2.y + (m[1] - F2.y) / (1 - zoom)]; // where the zoom punch draws m
    let on = 0, n = 0;
    for (let i = 1; i < cutMids.length - 1; i++) {
      const m = toScreen(cutMids[i]), a = toScreen(cutMids[i - 1]), b = toScreen(cutMids[i + 1]);
      let tx = (b[0] - a[0]) * A, ty = b[1] - a[1]; const tl = Math.hypot(tx, ty) || 1; tx /= tl; ty /= tl;
      const w = Math.max(0.004, (cutWs[i] || 0.006) * dw.slash) / (1 - zoom), nx = -ty / A, ny = tx;
      // across the stroke (the hand warp moves a drawn line ~1-2 % of the screen): any CHANGED pixel within the half-width
      const probes = [0, 0.3, -0.3, 0.6, -0.6, 0.9, -0.9].map((k) => changed(m[0] + nx * k * w, m[1] + ny * k * w)).filter((v) => v !== null);
      if (!probes.length) continue; n++;
      if (probes.some(Boolean)) on++;
    }
    p.cutCheck = { frame: f.name, on: n ? +(on / n).toFixed(2) : 0, samples: n };
  }
  for (const [o, v] of saved) o.visible = v; s.overrideMaterial = prevOverride; s.background = prevBg; s.fog = prevFog; if (s.fog) s.fog.density = prevDensity;
  for (const [mesh, mx] of reforced) mesh.matrix.copy(mx);
  cam.position.copy(camSaved.pos); cam.quaternion.copy(camSaved.quat); cam.fov = camSaved.fov; cam.updateProjectionMatrix();
  p.blitFrame();
}

export function drawLensFor(p) { // the lens layers' overlays, back to front (zoom, fringe, dirt, vignette)
  const all = (p.lensOverlays || []).slice(), A = p.canvas.width / Math.max(p.canvas.height, 1);
  for (const fl of p.lensFlares || []) { // a flare's marks, from where its light falls on the screen NOW
    p.camera.updateMatrixWorld(); const v = fl.at.clone();
    if (!(A > 0) || v.clone().applyMatrix4(p.camera.matrixWorldInverse).z >= 0) continue; // behind the camera: nothing
    v.project(p.camera);
    for (const m of postRules.flareMarks((v.x + 1) / 2, (1 - v.y) / 2, A, fl.f)) { const tex = texture(p.bundle, m.kind === 1 ? "lens_glow" : m.kind === 2 ? "lens_streak" : "lens_ghost");
      if (tex) all.push({ tex, alpha: Math.max(0, Math.min(1, m.a * fl.s)), tint: colorAt(fl.f.color || [255, 240, 220], m.c, p.palette), scale: 1, z: 5, rot: 0, offset: [2 * m.x - 1, 1 - 2 * m.y], stretch: [m.w / A, m.h] }); } }
  const list = all.filter((o) => o.alpha > 0.001 && o.tex); if (!list.length) return;
  const r = p.renderer, u = p.lensMat.uniforms; r.autoClear = false;
  for (const o of list.sort((a, b) => a.z - b.z)) { u.tex.value = o.tex; u.alpha.value = Math.min(o.alpha, 1); u.tint.value.copy(o.tint); u.scale.value = o.scale; u.rot.value = o.rot || 0; u.offset.value.set((o.offset || [0, 0])[0], (o.offset || [0, 0])[1]); u.aspect.value = p.canvas.width / p.canvas.height; u.squareK.value = o.square ? 1 : 0; u.uvOff.value = o.uvOff || 0; u.stretch.value.set((o.stretch || [1, 1])[0], (o.stretch || [1, 1])[1]); /* (a flare's mark: its own width and height, shares of the screen) */ if (o.square) o.tex.wrapS = THREE.RepeatWrapping; r.render(p.lensScene, p.postCam); }
  r.autoClear = true;
}

export function drawFor(p) {
  if (p.warmFrameShaders) p.warmFrame();
  if (!p.frame) p.cutCheck = null;
  if (p.frame) { if (p.frame.comic) p.drawComic(); else p.drawFrame(); return; }
  const r = p.renderer; r.outputColorSpace = THREE.LinearSRGBColorSpace;
  const renderSingleHDR = () => {
    // 1. Wet-Obsidian Studio Floor Planar Reflection Pass (studio_dark only, mirrored camera across y=0)
    if (p.skyName === "studio_dark" && p.studioFloor && p.studioFloor.userData && p.studioFloor.userData.reflectUniforms && p.rtReflect && p.refCam) {
      const ru = p.studioFloor.userData.reflectUniforms;
      const cam = p.camera, rc = p.refCam;
      cam.updateMatrixWorld(true);
      const fwd = new THREE.Vector3(0, 0, -1).applyQuaternion(cam.quaternion);
      const lookPt = cam.position.clone().addScaledVector(fwd, 10);
      rc.fov = cam.fov; rc.aspect = cam.aspect; rc.near = cam.near; rc.far = cam.far;
      rc.position.set(cam.position.x, -cam.position.y, cam.position.z);
      rc.up.set(0, 1, 0);
      rc.lookAt(lookPt.x, -lookPt.y, lookPt.z);
      rc.updateProjectionMatrix(); rc.updateMatrixWorld(true);
      ru.uRefVP.value.multiplyMatrices(rc.projectionMatrix, rc.matrixWorldInverse);
      ru.uReflectTex.value = p.rtReflect.texture;
      const prevFloorVis = p.studioFloor.visible;
      const prevGridVis = p.studioGrid ? p.studioGrid.visible : false;
      p.studioFloor.visible = false;
      if (p.studioGrid) p.studioGrid.visible = false;
      r.setRenderTarget(p.rtReflect); r.clear(); r.render(p.scene, rc);
      p.studioFloor.visible = prevFloorVis;
      if (p.studioGrid) p.studioGrid.visible = prevGridVis;
    }
    // 2. Opaque Depth Pre-Pass (ONLY when any layer uses depthFade > 0)
    if (p.needsDepthPass && p.rtDepth && p.sharedDepthUniforms) {
      p.sharedDepthUniforms.uCamNear.value = p.camera.near;
      p.sharedDepthUniforms.uCamFar.value = p.camera.far;
      const hidden = [];
      for (const o of p.scene.children) {
        if (o.visible && o.isMesh && o.material && (o.material.transparent && !o.material.depthWrite)) {
          o.visible = false; hidden.push(o);
        }
      }
      r.setRenderTarget(p.rtDepth); r.clear(); r.render(p.scene, p.camera);
      for (const o of hidden) o.visible = true;
    }
    // 3. Main HDR Scene Render
    r.setRenderTarget(p.rtScene); r.clear(); r.render(p.scene, p.camera);
    // 4. Screen-Space Refraction Distortion Pass (ONLY when visible refract meshes exist)
    const activeRefract = (p.layers || []).filter((l) => l.refractMat && l.mesh && l.mesh.visible);
    if (activeRefract.length > 0 && p.rtDistort && p.rtSceneWarped && p.distortWarpMat) {
      const savedVis = [];
      for (const o of p.scene.children) { if (o.visible && !o.isLight) { savedVis.push(o); o.visible = false; } }
      const savedMats = [];
      for (const l of activeRefract) { savedMats.push([l.mesh, l.mesh.material]); l.mesh.visible = true; l.mesh.material = l.refractMat; }
      const prevBg = p.scene.background;
      p.scene.background = null;
      r.setClearColor(0x000000, 1);
      r.setRenderTarget(p.rtDistort); r.clear(); r.render(p.scene, p.camera);
      p.scene.background = prevBg;
      for (const [m, mat] of savedMats) m.material = mat;
      for (const o of savedVis) o.visible = true;
      p.postMesh.material = p.distortWarpMat;
      p.distortWarpMat.uniforms.tex.value = p.rtScene.texture;
      p.distortWarpMat.uniforms.distort.value = p.rtDistort.texture;
      r.setRenderTarget(p.rtSceneWarped); r.clear(); r.render(p.postScene, p.postCam);
      return p.rtSceneWarped.texture;
    }
    return p.rtScene.texture;
  };

  // 180-deg Cinema Shutter Sub-Frame Motion Blur (record mode + subframes > 1)
  let sceneTex;
  if (p.record && p.subframes > 1 && p.shutter > 0 && p.rtAccum && p.accumAddMat && typeof p.evalSubframe === "function") {
    const N = p.subframes;
    const frameDt = 1 / Math.max(p.recordFps || 33.333, 1);
    const span = frameDt * p.shutter;
    const savedT = p.time;
    r.setClearColor(0x000000, 1);
    r.setRenderTarget(p.rtAccum); r.clear();
    for (let k = 0; k < N; k++) {
      const subT = Math.max(0, savedT - span * 0.5 + span * ((k + 0.5) / N));
      p.evalSubframe(subT);
      const subTex = renderSingleHDR();
      p.postMesh.material = p.accumAddMat;
      p.accumAddMat.uniforms.tex.value = subTex;
      p.accumAddMat.uniforms.weight.value = 1 / N;
      r.autoClear = false;
      r.setRenderTarget(p.rtAccum); r.render(p.postScene, p.postCam);
      r.autoClear = true;
    }
    p.evalSubframe(savedT);
    sceneTex = p.rtAccum.texture;
  } else {
    sceneTex = renderSingleHDR();
  }

  p.postMesh.material = p.threshMat; p.threshMat.uniforms.tex.value = sceneTex; p.threshMat.uniforms.threshold.value = 1.0 / (1 + p.post.bloom * 0.8);
  r.setRenderTarget(p.rtA); r.render(p.postScene, p.postCam);
  p.postMesh.material = p.blurMat;
  const w0 = p.rtA.width, h0 = p.rtA.height;
  let bloomTex = p.rtA.texture;
  if ((p.studioMode || p.isStudioSky) && p.rtMidA && p.rtWideA && p.rtBloomOut && p.bloomMixMat) {
    // 3-level progressive mip pyramid bloom (w>>2 tight, w>>3 mid, w>>4 wide) composited 0.50*tight + 0.35*mid + 0.22*wide
    p.blurMat.uniforms.px.value.set(1 / w0, 1 / h0);
    for (const sp of [1.0, 1.2]) {
      p.blurMat.uniforms.spread.value = sp;
      p.blurMat.uniforms.tex.value = p.rtA.texture; p.blurMat.uniforms.dir.value.set(1, 0); r.setRenderTarget(p.rtB); r.render(p.postScene, p.postCam);
      p.blurMat.uniforms.tex.value = p.rtB.texture; p.blurMat.uniforms.dir.value.set(0, 1); r.setRenderTarget(p.rtA); r.render(p.postScene, p.postCam);
    }
    p.blurMat.uniforms.px.value.set(1 / p.rtMidA.width, 1 / p.rtMidA.height);
    p.blurMat.uniforms.spread.value = 1.15;
    p.blurMat.uniforms.tex.value = p.rtA.texture; p.blurMat.uniforms.dir.value.set(1, 0); r.setRenderTarget(p.rtMidB); r.render(p.postScene, p.postCam);
    p.blurMat.uniforms.tex.value = p.rtMidB.texture; p.blurMat.uniforms.dir.value.set(0, 1); r.setRenderTarget(p.rtMidA); r.render(p.postScene, p.postCam);
    p.blurMat.uniforms.spread.value = 1.3;
    p.blurMat.uniforms.tex.value = p.rtMidA.texture; p.blurMat.uniforms.dir.value.set(1, 0); r.setRenderTarget(p.rtMidB); r.render(p.postScene, p.postCam);
    p.blurMat.uniforms.tex.value = p.rtMidB.texture; p.blurMat.uniforms.dir.value.set(0, 1); r.setRenderTarget(p.rtMidA); r.render(p.postScene, p.postCam);

    p.blurMat.uniforms.px.value.set(1 / p.rtWideA.width, 1 / p.rtWideA.height);
    p.blurMat.uniforms.spread.value = 1.2;
    p.blurMat.uniforms.tex.value = p.rtMidA.texture; p.blurMat.uniforms.dir.value.set(1, 0); r.setRenderTarget(p.rtWideB); r.render(p.postScene, p.postCam);
    p.blurMat.uniforms.tex.value = p.rtWideB.texture; p.blurMat.uniforms.dir.value.set(0, 1); r.setRenderTarget(p.rtWideA); r.render(p.postScene, p.postCam);
    p.blurMat.uniforms.spread.value = 1.35;
    p.blurMat.uniforms.tex.value = p.rtWideA.texture; p.blurMat.uniforms.dir.value.set(1, 0); r.setRenderTarget(p.rtWideB); r.render(p.postScene, p.postCam);
    p.blurMat.uniforms.tex.value = p.rtWideB.texture; p.blurMat.uniforms.dir.value.set(0, 1); r.setRenderTarget(p.rtWideA); r.render(p.postScene, p.postCam);

    p.blurMat.uniforms.px.value.set(1 / w0, 1 / h0);
    p.postMesh.material = p.bloomMixMat;
    p.bloomMixMat.uniforms.tTight.value = p.rtA.texture;
    p.bloomMixMat.uniforms.tMid.value = p.rtMidA.texture;
    p.bloomMixMat.uniforms.tWide.value = p.rtWideA.texture;
    r.setRenderTarget(p.rtBloomOut); r.render(p.postScene, p.postCam);
    bloomTex = p.rtBloomOut.texture;
    p.postMesh.material = p.blurMat;
  } else {
    // Legacy non-studio bloom: two tight passes (spread 1.0 then 1.35) kept 100% identical
    p.blurMat.uniforms.px.value.set(1 / w0, 1 / h0);
    for (const sp of [1.0, 1.35]) {
      p.blurMat.uniforms.spread.value = sp;
      p.blurMat.uniforms.tex.value = p.rtA.texture; p.blurMat.uniforms.dir.value.set(1, 0); r.setRenderTarget(p.rtB); r.render(p.postScene, p.postCam);
      p.blurMat.uniforms.tex.value = p.rtB.texture; p.blurMat.uniforms.dir.value.set(0, 1); r.setRenderTarget(p.rtA); r.render(p.postScene, p.postCam);
    }
  }
  // SCREEN BLUR (R1 2026-10-23; it was tracked, never drawn): the whole frame blurred like Roblox's BlurEffect - `blur` is
  // its Size (pixels, 0-56): the kernel spreads with it and the blurred copy takes over the frame by ~Size 12
  const blurSize = Math.max(0, p.post.blur), dofK = Math.min(1, Math.max(0, p.world.dof || 0));
  if (blurSize > 0.05 || dofK > 0.001) {
    // repeated SMALL passes (spread 1.5) instead of one wide kernel: a spread over ~2 drew ghost copies (review 3)
    const passes = Math.max(1, Math.min(6, Math.ceil(Math.max(blurSize, dofK * 24) / 8))); p.blurMat.uniforms.spread.value = 1.5;
    let src = p.rtScene.texture;
    for (let k = 0; k < passes; k++) {
      p.blurMat.uniforms.tex.value = src; p.blurMat.uniforms.dir.value.set(1, 0); r.setRenderTarget(p.rtC); r.render(p.postScene, p.postCam);
      p.blurMat.uniforms.tex.value = p.rtC.texture; p.blurMat.uniforms.dir.value.set(0, 1); r.setRenderTarget(p.rtD); r.render(p.postScene, p.postCam);
      src = p.rtD.texture; }
    p.blurMat.uniforms.spread.value = 1.0;
  }
  p.postMesh.material = p.finalMat; const u = p.finalMat.uniforms; u.tex.value = sceneTex; u.bloom.value = bloomTex; u.bloomK.value = 0.85 + p.post.bloom;
  u.blurTex.value = p.rtD.texture; u.blurMix.value = Math.min(1, blurSize / 12);
  u.depthTex.value = p.rtScene.depthTexture; u.camNear.value = p.camera.near; u.camFar.value = p.camera.far; u.dofK.value = dofK; u.dofFocus.value = p.world.dofFocus || 30; u.dofRadius.value = 30;
  u.brightness.value = p.post.brightness; u.contrast.value = p.post.contrast; u.saturation.value = p.post.saturation; u.tint.value.copy(p.post.tint);
  u.chromaAmt.value = Math.min(1, Math.max(0, p.post.chroma || 0));
  const imCode = p.post.impactMode === "flash" ? 1 : p.post.impactMode === "invert" ? 2 : p.post.impactMode === "bw_ink" ? 3 : p.post.impactMode === "slash_split" ? 4 : 0;
  u.impactMode.value = imCode;
  u.impactAmt.value = imCode ? Math.min(1, Math.max(0, p.post.impactAmt == null ? 1 : p.post.impactAmt)) : 0;
  r.setRenderTarget(null); r.render(p.postScene, p.postCam);
  if (p.plate) { // a drawn impact plate over the whole frame (cover-fit: the picture's centre fills the view)
    const img = p.plate.tex.image; const ia = img && img.width ? img.width / img.height : 1, ca = p.canvas.width / p.canvas.height;
    const pu = p.plateMat.uniforms; pu.tex.value = p.plate.tex; pu.alpha.value = p.plate.alpha;
    if (ca > ia) { pu.uvScale.value.set(1, ia / ca); pu.uvOff.value.set(0, (1 - ia / ca) / 2); } else { pu.uvScale.value.set(ca / ia, 1); pu.uvOff.value.set((1 - ca / ia) / 2, 0); }
    r.autoClear = false; r.render(p.plateScene, p.postCam); r.autoClear = true;
  }
  p.drawLens();
  // metrics: a 64x36 read-back of the final frame
  r.setRenderTarget(p.rtMetrics); r.render(p.postScene, p.postCam); if (p.plate) { r.autoClear = false; r.render(p.plateScene, p.postCam); r.autoClear = true; } p.drawLens(); r.setRenderTarget(null);
  p.sampleMetrics();
  if (p.record) { // record mode: the frame is read back from our own target (a hidden tab's screen buffer stops updating — measured: 40 identical frames)
    if (!p.rtFinal) p.rtFinal = new THREE.WebGLRenderTarget(p.canvas.width, p.canvas.height, { type: THREE.UnsignedByteType, minFilter: THREE.LinearFilter, magFilter: THREE.LinearFilter });
    r.setRenderTarget(p.rtFinal); r.render(p.postScene, p.postCam); if (p.plate) { r.autoClear = false; r.render(p.plateScene, p.postCam); r.autoClear = true; } p.drawLens(); r.setRenderTarget(null); // the lens too (review 3: recordings never showed it)
  }
}

export function captureJpegFor(p, quality = 0.92, type = "image/jpeg") { // the current frame as a JPEG data url, independent of the page's visibility
  const w = p.canvas.width, h = p.canvas.height;
  if (!p.rtFinal) return p.canvas.toDataURL(type, quality);
  const buf = p.captureBuf || (p.captureBuf = new Uint8Array(w * h * 4));
  p.renderer.readRenderTargetPixels(p.rtFinal, 0, 0, w, h, buf);
  if (!p.capCanvas) { p.capCanvas = document.createElement("canvas"); p.capCanvas.width = w; p.capCanvas.height = h; p.capCtx = p.capCanvas.getContext("2d"); p.capImg = p.capCtx.createImageData(w, h); }
  const d = p.capImg.data, row = w * 4; // WebGL rows run bottom-up
  for (let y = 0; y < h; y++) d.set(buf.subarray((h - 1 - y) * row, (h - y) * row), y * row);
  for (let i = 3; i < d.length; i += 4) d[i] = 255;
  p.capCtx.putImageData(p.capImg, 0, 0);
  return p.capCanvas.toDataURL(type, quality);
}

export function sampleMetricsFor(p) {
  const buf = p.metricsBuf || (p.metricsBuf = new Uint8Array(64 * 36 * 4));
  p.renderer.readRenderTargetPixels(p.rtMetrics, 0, 0, 64, 36, buf);
  let sum = 0, bright = 0, hot = 0; const hues = new Array(12).fill(0); let lit = 0;
  for (let i = 0; i < 64 * 36; i++) { const R = buf[i * 4], G = buf[i * 4 + 1], B = buf[i * 4 + 2]; const mx = Math.max(R, G, B), mn = Math.min(R, G, B); const l = (R + G + B) / 3; sum += l; if (mx > 110) { bright++; if (mx - mn > 40) { lit++; let h; if (mx === R) h = ((G - B) / (mx - mn)) % 6; else if (mx === G) h = (B - R) / (mx - mn) + 2; else h = (R - G) / (mx - mn) + 4; hues[((Math.round(h * 2) % 12) + 12) % 12]++; } } if (mn > 235) hot++; }
  const n = 64 * 36;
  // FOCAL POINT (R5 2026-10-23, the research's "a clear focal point, readable even during intense moments"): the
  // pixels clearly brighter than this view's first frame (the scene before the effect) are the effect; `focal` = the
  // share of them in the LARGEST connected region (1 = one clear shape, low = scattered clutter); fpx = how many
  if (!p.metricsBase || p.time < (p.metricsBaseT == null ? 0 : p.metricsBaseT)) { // a 3x3 max: shake / kick moves edges a pixel or two
    const mx0 = new Uint8Array(n); for (let i = 0; i < n; i++) mx0[i] = Math.max(buf[i * 4], buf[i * 4 + 1], buf[i * 4 + 2]);
    p.metricsBaseMin = new Uint8Array(n); for (let y = 0; y < 36; y++) for (let x = 0; x < 64; x++) { let m = 255; for (let dy = -1; dy <= 1; dy++) for (let dx = -1; dx <= 1; dx++) { const xx = x + dx, yy = y + dy; if (xx >= 0 && yy >= 0 && xx < 64 && yy < 36) m = Math.min(m, mx0[yy * 64 + xx]); } p.metricsBaseMin[y * 64 + x] = m; }
    p.metricsBase = new Uint8Array(n); for (let y = 0; y < 36; y++) for (let x = 0; x < 64; x++) { let m = 0; for (let dy = -1; dy <= 1; dy++) for (let dx = -1; dx <= 1; dx++) { const xx = x + dx, yy = y + dy; if (xx >= 0 && yy >= 0 && xx < 64 && yy < 36) m = Math.max(m, mx0[yy * 64 + xx]); } p.metricsBase[y * 64 + x] = m; } }
  p.metricsBaseT = p.time;
  const on = new Uint8Array(n); let fpx = 0, dpx = 0;
  // dpx (2026-11-10): pixels clearly DARKER than the scene before (a void, ink, a dark core on a day sky) - fpx sees only
  // brighter ones, so a dark strike filling the shot measured as nothing (frames_on_screen reads both)
  for (let i = 0; i < n; i++) { const mx = Math.max(buf[i * 4], buf[i * 4 + 1], buf[i * 4 + 2]); if (mx > 110 && mx > p.metricsBase[i] + 40) { on[i] = 1; fpx++; } else if (p.metricsBaseMin && mx < p.metricsBaseMin[i] - 40) dpx++; }
  let biggest = 0; const seen = new Uint8Array(n), stack = [];
  for (let i = 0; i < n; i++) { if (!on[i] || seen[i]) continue; let size = 0; stack.push(i); seen[i] = 1;
    while (stack.length) { const j = stack.pop(); size++; const x = j % 64, y = (j / 64) | 0;
      for (const [dx, dy] of [[1, 0], [-1, 0], [0, 1], [0, -1]]) { const xx = x + dx, yy = y + dy; if (xx < 0 || yy < 0 || xx >= 64 || yy >= 36) continue; const k = yy * 64 + xx; if (on[k] && !seen[k]) { seen[k] = 1; stack.push(k); } } }
    biggest = Math.max(biggest, size); }
  p.frameMetrics = { t: +p.time.toFixed(3), mean: +(sum / n).toFixed(1), coverage: +(bright / n).toFixed(3), hot: +(hot / n).toFixed(3), hues: hues.map((x) => +(x / Math.max(lit, 1)).toFixed(3)), alive: p.alive, cut: p.cutCheck || undefined,
    fpx, dpx, focal: fpx >= 12 ? +(biggest / fpx).toFixed(2) : undefined, sf: p.frame && p.frameSubject ? p.frameSubject.fill : undefined };
}
