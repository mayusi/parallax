<!-- reference for the parallax-ui route card; synced with Parallax UI v9 + v10 -->

## The spec (full shape: top of `kit/lib/ui.luau`)
```json
{ "name": "RpgHud", "identity": "souls", "quality": "hero", "kind": "hud", "insets": "device",
  "scale": { "phone": 0.72, "tablet": 0.88 }, "root": { … } }
```
Node types: `panel label button image imagebutton scroll bar input canvas viewport path` + identity nodes `plate`
(`"plate": "frame"`), `divider`, `texture` (`"texture": "grain", "strength": 0.1`), `counter` (`"value": 14352`,
rolls in game), `stat` (`label`, `value`, `delta`, `plate`, `valueWidth`), `number` (drawn digit set) + components
`crosshair hitmarker ring scope keyhint ammo feed vignette marker compass damage toasts tooltip ladder` + **v10 AAA
archetypes** `radial skilltree card drum slider draggable inspect3d` (an identity's own keycap / vignette / ring / glow
replaces the kit's).

### Identity pack keys (v9 + v10 additions in `assets/ui/identities/<id>.json`)
- **`shape.family`**: architectural SVG + tactile surface 9-slice plate family — `"riveted_brass" | "deckled_washi" | "leaded_gothic" | "optical_etched" | "lacquer_wood" | "carved_stone"`. Each plate automatically measures and exports `safe_inset: [left, top, right, bottom]` into `art.json` so `preview.py` fails child ink clipping into border art.
- **`shape.material`**: physical material finish for `surface.py` & `plates.py` — `"paper" | "washi" | "parchment" | "metal" | "brass" | "steel" | "glass" | "stained_glass" | "optical" | "woodblock" | "print" | "lacquer" | "stone"` (defaults automatically from `shape.family` when omitted).
- **`lighting`**: shared screen-wide lighting rig read by `plates.py`, `surface.py`, `relight.py`, `comp.py`, and audited by `coherence.py`:
  ```json
  "lighting": { "angle": -45, "elevation": 45, "key_color": "#fff4e0", "rim_color": "#ffaa44", "ambient": "#182230", "grain": 0.04 }
  ```
- **`audio`**: procedural UI foley bank written by `lune run kit ui sound <id> --write-identity` (7 material profiles: `brass`, `paper`, `woodblock`, `glass`, `cathedral`, `optical`, `sim`) mapping the 9 events (`hover`, `press`, `confirm`, `back`, `error`, `open`, `close`, `tick`, `moment`) + `"material"` and `"manifest"`. Compiled onto `Kit_Audio_<event>` attributes and played by `Ui.playFoley` / `UiMotion`.

### v10 AAA UI Archetypes (compiler + `preview.py` + `reel.py` + `UiArchetypes`)
1. **`radial`** (polar pie / weapon wheel):
   - `"slices": [{"name": "Sword", "label": "Blade", "icon": "art:...", "color": "panel"}, ...]` (2..12 slices; each requires non-empty `name` or `label`), `"radius"` (px > 0, default 120), `"innerRadius"` (`[0, radius)`), `"startDeg"` (default -90 = 12 o'clock), `"active"` (1..N), `"centerColor"`.
   - Compiles `Slice_1..N` buttons + `Center` readout + `Kit_Archetype = "radial"`, `Kit_RadialSlices`, `Kit_RadialRadius`, `Kit_RadialInnerRadius`, `Kit_RadialActive`. Runtime: `Ui.radial(node, items, onPick)`.
2. **`skilltree`** (pan/zoom node graph with cubic Bézier edges):
   - `"nodes": [{"id": "root", "pos": [x, y], "label": "...", "icon": "art:...", "state": "locked"|"available"|"unlocked"|"maxed"}, ...]` (>= 1 node, unique alphanumeric/`_` ids), `"edges": [["fromId", "toId"], ...]`, `"panZoom": true|false`.
   - Compiles pan/zoom `CanvasGroup` + `UIDragDetector` + `Path2D` cubic Bézier edge links (`Edges`) + `Kit_Archetype = "skilltree"`, `Kit_PanZoom`. Runtime: `Ui.skilltree(node, graph, onUnlock)`.
3. **`card`** (multi-layer parallax foil card):
   - `"layers": {"bg": "art:...", "mid": "art:...", "fg": "art:...", "foil": "art:...", "frame": "art:..."}` (optional; missing layers fall back to themed panels), `"maxTilt"` (0..45 deg, default 12), `"parallax"` (0..60 px, default 10), `"rarity"` (`"common"|"uncommon"|"rare"|"epic"|"legendary"|"mythic"`).
   - Compiles clipped depth-weighted layers `Bg` (`-0.5`), `Mid` (`0.0`), `Fg` (`0.5`, receives `children`), `Foil` (`0.85`, with `FoilSheen` `UIGradient`), `Frame` (`1.0`) + `Kit_Archetype = "card"`, `Kit_CardTilt`, `Kit_CardMaxTilt`, `Kit_CardParallax`, `Kit_Rarity`. Runtime: `Ui.cardTilt(node, opts)`.
4. **`drum`** (mechanical rolling digit odometer):
   - `"digits"` (whole number 1..12; or inferred from `"format"`, e.g. `"0000"`), `"value"` (number, default 0), `"suffix"` (string, e.g. `"m"`).
   - Compiles clipped housing + `Col_1..N` vertical `0..9` digit strips with cylindrical shading + `Kit_Archetype = "drum"`, `Kit_DrumDigits`, `Kit_DrumValue`, `Kit_DrumSuffix`. Runtime: `Ui.drum(node, value, seconds?)`.
5. **`slider` & `draggable`** (native Roblox `UIDragDetector`):
   - `slider`: `"min"` (default 0), `"max"` (default 100, must exceed `min`), `"value"`, `"step"` (> 0), `"axis"` (`"x" | "y" | [ax, ay]`), `"trackColor"`, `"fill"`, `"thumbColor"`. Compiles `Track` + `Fill` + `Thumb` with `UIDragDetector` (`TranslateLine`) + `Kit_Archetype = "slider"`, `Kit_Min`, `Kit_Max`, `Kit_Value`, `Kit_Step`. Runtime: `Ui.slider(node, min, max, onChange)`.
   - `draggable`: `"snapGroup"` (string) + standard panel props (`color`, `stroke`, `radius`, `layout`, `children`). Compiles container with `UIDragDetector` (`TranslatePlane`) + `Kit_Archetype = "draggable"`, `Kit_SnapGroup`. Runtime: `Ui.drag(node, opts)`.
6. **`inspect3d`** (interactive 3D model orbit & turntable):
   - `"model"` (non-empty `ReplicatedStorage.KitModels` name, required), `"fov"` (10..120 deg, default 35), `"orbit"` (bool, default true), `"turntable"` (-360..360 deg/s, default 15), `"lightColor"`, `"ambient"`, `"lightDirection"`.
   - Compiles `ViewportFrame` + scriptable `UIDragDetector` (`Orbit`) + `Kit_Archetype = "inspect3d"`, `Kit_Model`, `Kit_Fov`, `Kit_Orbit`, `Kit_Turntable`. Runtime: `Ui.inspect3d(viewport, modelName, opts)`.

### Core node properties & systems
- Text: `"role": title|heading|body|hint|number` (+ the identity's own, e.g. `death`), `"tracking": 0.3` (letters
  set apart — YOU DIED — one auto-sized label per glyph), `textOutline`, `textGradient`, `rich`, `autosize`.
- Buttons / labels / stats / panels / imagebuttons: `"plate": "highlight"` puts the identity's piece behind the
  text (the selected row); a panel or an imagebutton with a plate IS that piece (a bubble button with an icon and
  a label inside — the simulator idiom). `"shadow": true | px` adds the dark offset copy under the plate (the
  sticker look). `"rarity": "epic"` = the `card_epic` plate + a `Kit_Rarity` attribute. A plate's colour is the
  contrast ground of the text on it (dark text on a cream pill passes; white on green needs `textOutline`).
- Counters: `"format": "short"` rolls 1.2K / 3.4M (simulators); `"full"` (default) 14,352.
- **States** (a pro screen designs every control's states, not just idle): `"states": {"hover": {...}, "pressed":
  {...}, "selected": {...}, "disabled": {...}, "locked": {...}, "new": {...}}`, each overriding `color textColor
  imageColor strokeColor` (theme names / #hex), `transparency textAlpha imageAlpha` (0..1), `image` (`art:` swap),
  `text`. A plate button's picture overrides reach its Plate and its words its Label. `kit ui` draws
  `build/ui/<Screen>.states.png` (every control, idle beside each state); a hero screen WARNS while a button has no
  states. In game: `Ui.setState(node, "disabled")` (nil = idle; selected / disabled / locked / new are sticky, hover
  and pressed are wired by Ui.bind and wait under them; disabled / locked stop the button).
- **Live 3D showcase**: a `viewport` node (`"model": "<KitModels name>"`, `"spin": 0.4` rad/s, `"lightColor"`,
  `"ambient"`) also takes `"lightDirection": [-1, -1, -0.5]` (the key light) and `"drag": true` — or use the v10
  `inspect3d` archetype above for full orbit/zoom/turntable inspection.
- **Flows** (design the way between screens, not single screens): `assets/ui/flows/<Flow>.json` — `start` + `steps`
  of `{"from", "to", "on": "<button path>", "transition": "fade" | "push" | "shared" | "wipe_mask" | "blur_cross" |
  "hit_cut", "shared": {"from": "<piece>", "to": "<piece>"}}`; `kit ui flow <Flow>` checks it (real screens, a button
  to press, shared pieces, gamepad focus memory, a way back to start) and films it (`build/ui/flows/<Flow>.gif`,
  saved in `library/ui/flows/`). In game `Ui.go(from, to, {transition = "shared", shared = {a, b}})`.
- **StyleSheets** (a game's OWN hand-made screens wearing an identity): `kit ui style <identity>` ->
  `src/ui/styles/<identity>.model.json` (tokens as `$Token` attributes, 8 rules, the hover timing as a styling
  transition); in game `Ui.link(myScreenGui, "<identity>")`; tag pieces KitTitle / KitPanel / KitPrimary / KitMuted.
  Re-run it after changing the identity. NATIVE.md has the evaluation.
- **Sound** (per-screen Sfx overrides or identity `"audio"` foley): `"sounds": {"hover": "UiHover", "press":
  "UiClick", "enter": "MenuOpen", "show": "Pop", "selected": "UiConfirm", "disabled": "UiError", ...}` — checked
  against `assets/sounds/_events.json` (or generated per identity via `kit ui sound <id> --write-identity`); Ui fires
  each on the frame its moment lands and pitch-ramps hover ticks across list rows.
- **Atlases & Budgets** (automatic): the plates step packs identity pieces into MaxRects sheets with bleed-safe 2px
  extruded padding (`atlas_<n>`, uploaded like any art; `Kit_Atlased` counts them). Flipbooks (`uifx.py`/`spin.py`
  1024x1024 sheets), digit cells and state picture swaps keep their own uploads. **Held art** (`assets/ui/upload.hold.json`)
  is never uploaded or atlased. Run `kit ui budget <Screen>` to audit texture VRAM MB, unique uploads, `CanvasGroup`
  overdraw, and `EditableImage` caps.
- **World-space UI** (nameplates, damage numbers, markers, screens ON parts): `"space": "world", "world": {"kind":
  "billboard", "offset": [0, 3, 0], "maxDistance": 140, "onTop": false, "distance": {"near": 18, "far": 110, "min":
  0.55}}` or `{"kind": "surface", "face": "Front", "light": 1}`; compiles to a BillboardGui / SurfaceGui template:
  `Ui.attach(template, part)` / `Ui.floater(template, position, "128")`.
- **UI particles**: presets on the identity (or screen) `"bursts": {"smash": {"sprite": "art:spark", "count": 22,
  "life": 0.5, "speed": [950, 1900], "spread": 360, "angle": -90, "gravity": 2200, "size": [36, 78], "spin": 360,
  "colors": ["accent", "#ffffff"], "fade": true, "shrink": true}}`; a node's `"burst": "smash"` fires on show/manual.
  For continuous ambient motes, use `Ui.ambient(screen, "embers"|"dust"|"petals"|"plankton"|"snow")`.
- **Vector lines** (`"type": "path"`, Roblox Path2D — crisp at any size, NO upload): `"points": [[x, y], ...]` or
  `"arc": {"from": 200, "to": 340, "r": 0.46}`, `"color"`, `"thickness"`, `"smooth"` (default true), `"closed"`,
  `"outline": {"color": "shadow", "px": 1}`, `"draw": {"dur": 0.6, "delay": 0}`.
- **Gamepad / console**: `"firstFocus": "<path>"` on the screen (hero screens with 2+ buttons warn without one);
  `"nav": {"up", "down", "left", "right"}` on buttons; keyhint `"glyph": {"pad": "ButtonX", "touch": "hide"}`;
  `"focusPiece"` replaces the blue selection box. `kit ui` draws `<Screen>.focus.png`; `Ui.gamepad(screen)` wires it.
- **Bitmap-font text (v7.5)**: `kit ui font <identity>/<set> --font <face> [flags]` -> label with
  `"glyphs": "<identity>/<set>"`, `Ui.write(node, "any words")`, `"glyphFx": {"kind": "wave"|"shake"|"pop", "amp", "speed"}`.
- **Menu backdrop (v7.4)**: `"backdrop": {"blur": 18, "darken": 0.35, "saturation": -0.4}` (`Ui.backdrop`).
- **HUD systems (v7.8)**: `marker` (`Ui.track`), `compass` (`"degrees": 180`), `damage` (`Ui.hurt` / `Ui.damageArc`),
  `ladder` (`Ui.streakLadder`), `Ui.fly(from, counter, {count, preset})`.
- **Menu systems (v7.9)**: `toasts` (`Ui.toast`), `tooltip` + `"tip": {"title", "lines": ["+12 ATK"]}`, `Ui.modal` /
  `Ui.back`, `Ui.loading`, `Ui.coach`.
- **Roblox's own UI (v7.10)**: `Ui.chat(screen)`, `Ui.core({health = false, backpack = false, playerList = false})`.
- **Console / phone (v7.11)**: `"console": true` enables TV checks (90% title-safe, text >= 24 px); phone sheets warn
  on top-middle controls.
- **Haptics + funnels (v7.12)**: `"haptic": {"press": "light"|"heavy", "selected": ...}` (`Ui.haptic`);
  `kit.UiAnalytics.start(...)` + `Ui.funnel(name, step)`.
- **Wipes + settings (v7.14)**: `Ui.wipe("shutter"|"slash"|"blinds", {onCovered = swap})`, `Ui.setTextScale`,
  `Ui.setHighContrast`, `Ui.setReduceFlashing`; `kit ui loc --export build/ui/loc/LocalizationTable.csv`.
- **Data + lists + budgets (v7.15)**: `"bind": "player.coins"` (`Ui.set`/`Ui.get`), `Ui.list` virtual scrolling,
  `Kit_Budget` (warns past 1500 instances / 80 distinct pictures).
- **Runtime fx** (`"fx": [{"kind": "..."}, ...]` on a picture, text, or panel):
  - Classic presets: `shimmer` (`period width alpha angle color delay`), `ping` (`period scale alpha color`), `burn_in`
    (`dur soft angle edge`), `split` (`px every dur alpha colors`), `flicker` (`every dur depth`). Picture fx uses its
    `<piece>__glint` white silhouette.
  - **v10 procedural presets**: `holo_sweep` (prismatic sheen sweep), `press_ripple` (radial press shockwave),
    `chromatic_punch` (brief RGB impact split; respects `setReduceFlashing(true)`), `scanline_drift` (subtle CRT/optical
    scanline scroll). Reduced motion keeps all fx calm/still; never sprinkle all presets on one element.
- **Bars**: `fill`, `fillGradient`, `"ghost": true`, `"caps": true` (`capSize`), `stroke`, `"core": false`,
  `"track": true`, `"fillGloss": true`.
- **Phone reflow**: `"at": {"phone": {"scale", "size", "pos", "anchor", "textSize", "visible"}, "tablet": {...}}` on
  any node (`Ui.forceViewport = "phone"` + `Ui.scale(screen)` in Studio).
- **Layout**: `{"dir", "gap", "align", "justify": start|center|end, "wrap", "flex": "fill|between|around|evenly",
  "lineAlign": "start|center|end|stretch"}` or `{"grid": [w, h]}`; child `"flex": "grow|shrink|fill" | {grow, shrink, align}`;
  slots for HUD conventions; `"100%-24"` edge positions; `aspect`; `clip`; `z`.
- **Images**: `"image": "art:<name>"` / `"art:<identity>/<name>"` / `rbxassetid://…`, `"fit": fit|crop|stretch|tile`
  (+ `tile` px), `imageColor`, `imageAlpha`, `slice`.
- **`number`** (a DIGIT SET, drawn not typed): `{"type": "number", "digits": "<identity>/<set>", "aspect": <the set's>,
  "text": "888" (widest text), "cells": 6 (optional integer >= #text and <= 24: pre-allocated digit capacity exposed as
  Kit_DigitCells and respected by fuzz.py & Ui.number), "size": [w, h], "align": center|left|right, "charset":
  "0123456789+x", "pitch": 0.78 (0.5..1.2)}`.
- **`"lettering": true | {...}`** on a label / button: bakes display art (`art:<identity>/w_<slug>`) via the words step;
  token colour names resolve through the identity.
- **`"ground": "<token or #hex>"`** on a transparent panel: contrast is measured against the art colour beneath text.
- **`"hero": "<Root>.<Node>"`**: names the hero piece when focus differs (read by composition, anti-PIL, and typed-glyph gates).
