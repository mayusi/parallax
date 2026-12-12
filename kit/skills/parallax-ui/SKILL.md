---
name: parallax-ui
description: Build Roblox screens (HUDs, menus, shops, death screens, status sheets, dialogs) that look like ONE game and no other — identity-first. An identity pack (assets/ui/identities/<name>.json) decides tokens, type, shape/material family, lighting, audio foley, drawn plates, motion and bans BEFORE any screen; screens are JSON specs compiled to Rojo models, gated (readability, touch, anti-PIL coherence, safe_inset, VRAM budget), previewed with REAL fonts at phone/tablet/desktop + interactive HTML artboard + audio-synced motion reels, judged for bugs and by the OWNER for quality, and driven in game by ReplicatedStorage.kit.Ui (springs, choreographed enters, v10 archetypes, real-time EditableImage UiCanvasFx, ambient particles, and foley). Use for any UI/GUI task.
---

# parallax-ui — the route card (the detail is in `reference/`; the record is in `kit/knowledge/vault/ui/`)

Start: `lune run kit status --dept ui`, then `lune run kit ui plan <Screen>` — the stage board; `kit help --stage
ui:<stage>` prints the stage's ≤ 5 commands. Start from proof: `kit examples screen` (the owner's scores beside each;
Arcade5Title / Arcade5Menu / Arcade5Health 9.2, WitchGauge 8.5, FieldHud 8, WitchSmearCard 8).

## The clock and the route (the owner, 2026-11-10: "Yes, same budgets" - card b6m2)
- **The clock**: a piece gets 3D's budgets - 10 minutes simple, 30 complex, 60 hero (its spec's `"tier"`, a UI
  screen's `"quality"`; a screen is simple unless its `"quality"` says; hero only with `kit approve`). `kit ui <Screen>` starts it; `kit ui` (every screen) starts the clock of any screen new or changed since the last such build.
  A change is a change to what the piece is made of (its spec, the assets it names, a dossier's clip sources) -
  never a look's own output. Past the budget NO CHANGE builds (the piece as it was may still be played, looked
  at, rebuilt): show the owner what there is and its open cards; only his words reopen it: `kit clock ui
  <name> --extend <minutes> "<his words>"` or `--restart "<his words>"`.
- **The route**: its pieces' routes (`svg`, `paint`, `typecraft`, `comp`, `uifx`, `emblem`, `portrait`, `render`,
  `trace`, `ink`, `letter`, `smear`, `surface`, `decompose`, `relight`, `pattern`, `digits`, `spin`, `icon` ...) and its
  identity pack. A piece made a NEW way (a way gained, not one dropped) refuses its build until
  `kit answer ui <name> --reroute` and every lesson is answered again for the new route (a copied answer
  does not count).

## Owner faults that are gates now (card qfab, 2026-11-10)
- **A HUD written as game code** (Sample Game's ChamberHud sizes itself at runtime, where no spec, compile or gauge
  sees it) keeps a size contract, `<root>assets/ui/huds/<Hud>.json`: its code's path, its own block helper and
  resize function, the reference's measured size of each block (the owner-approved round, with his words) and a
  floor. `kit ui hudsize` (and `kit verify`) runs the HUD's own code at 1920x1080 and desktop sizes and FAILS a
  block under floor x its reference. The owner's sg_hud5 3/10 ("what the hell, I told you not this small": R2 put
  every block at 0.58 of the 1080p design) is its selftest bad example. A smaller HUD only on his words, then
  re-measure the reference.
- **A realistic identity's bans as words**: `"banned_components"` fails a node whose TYPE is a banned word (a HUD
  component, or a base type such as `plate`) or whose NAME holds one inside one of its words (camel humps, `_` and
  digits split words: "map" is in Minimap, "hp" is not in FlashPrompt; "feed" is still in HitFeedback - name such a
  node otherwise); `"banned_components_grandfather"` keeps a listed screen at a warning. The field identity's words come from its own bans[] and the owner's FieldHud_v1
  verdict (he chose them, 2026-11-10): plate cutout chrome glow halo pill gloss + map feed hp rounds reserve. The
  real FieldHud_v1 (1/10, "AI slop, I asked realistic") is the selftest bad example. An identity's words are the
  owner's: show him the list before writing it.

## The owner's rules (every one has a date and a verdict behind it)
0. DIRECTION before identity (2026-10-24: "take my bullshit prompting and turn it into something out of this
   world"): `kit ui direct new <name> --ask "<their words, verbatim>" [--game G]` -> 3-5 directions, each an OBJECT of
   the game's world with a verb and one signature moment -> `check` -> `board` (sketch frames on the world shot) -> the
   OWNER picks (`pick ... --by owner` drafts the identity). A new identity is locked until then. `reference/12-*`.
1. Identity FIRST: tokens sampled from real stills by script, a font trio, `shape.family` + `shape.material`, unified
   `lighting`, `audio` foley, motion, bans, minimums.
2. **NO raw PIL hero drawings (HARD BAN)**: flat `PIL.ImageDraw` boxes/polygons or ad-hoc `make_*.py` scripts are
   BANNED for hero/featured pieces (`routes.json` `drawn` is `hero_banned: true`; `kit ui coherence` fails flat-primitive
   fingerprints). Always use real v9+v10 craft engines (`svg`, `surface`, `render` lookdev/AOVs, `paint`->`decompose`->`relight`,
   `typecraft`, `comp`, `patterns`, `uifx`, `emblem`, `portrait`, `ink --mode cel --taper`, `trace`, `smear`).
3. Real sources beat blind prompts; the source is the ceiling: a 3D render through halftone is a splat; official
   2D key art through `kit ui ink --mode cel --taper` reads at once; `kit ui paint` is ALWAYS structure-locked
   (`--layout` or `--from` + identity tokens), never blind text-to-image.
4. Type is the grammar (material-native `typecraft`: `woodblock_ink`, `engraved_metal`, `cathedral_foil`,
   `optical_phosphor`, `painted_brush`, `scissor_cut`; Persona = face per glyph, mixed case, tilt, overlap; realistic =
   condensed type with a soft edge); shapes carry the style (architectural plate families + `safe_inset`).
5. Realistic means ABSENCE: report only what the player cannot feel; when the references show an absence, it is the design.
6. Measure, never guess (1:1 stills ≥ 1080p; judges read 50% sheets as screen pixels); the owner's eye outranks the
   median by 30-45 points; change the MEDIUM before polishing; show every round.
7. The library rule: everything the pipeline makes is saved in `library/ui/` (`kit verify` fails otherwise).

## v9 + v10 Human Craft & GFX Engines (use the right craft tool — never raw PIL)
- **Vector & Tactile Surface**: `kit ui svg` (Bézier ornaments + SVG filters) + `kit ui surface` (13 physical finishes)
  + `plates.py` architectural families (`riveted_brass`, `deckled_washi`, `leaded_gothic`, `optical_etched`,
  `lacquer_wood`, `carved_stone`) with automatic `safe_inset` border contracts.
- **3D Look-Dev & Portraits**: `kit ui render` (`lookdev.py` Cycles PBR wear/patina presets, world-matched HDRI, gauge
  profiles `spike|straight_riveted|curved_arch|segmented_tube|beveled_drum`, multi-pass AOVs `_base`/`_glass`/`_shadow`/`_emissive`)
  and `kit ui portrait` (3D models/rigs -> rim-lit stylized 2D UI portraits & inventory icons).
- **Controlled Paint -> Split -> Relight**: `kit ui paint` (structure-locked `--layout`/`--from` + multi-candidate
  scoring) -> `kit ui decompose` (SAM 3 / heuristic interactive sub-layers + `.anchors.json`) -> `kit ui relight`
  (single directional key/rim/ambient light + micro-grain across every piece).
- **Material Typography**: `kit ui typecraft` (6 physical lettering shaders) + `kit ui letter` (glyph sets & scissor cuts).
- **GFX Finishing, Patterns, Flipbooks & Heraldry**: `kit ui comp` (background light-wrap, directional cast shadows,
  HDR optical bloom/halation, god-rays, chromatic split, 6 LUTs) · `kit ui patterns` (13 seamless tileable micro-patterns
  & dissolve masks) · `kit ui uifx` (6 living animated flipbooks / 1024x1024 sheets: `fluid`, `holofoil`, `dissolve`,
  `impact`, `glass_fx`, `ambient`) · `kit ui emblem` (heraldry/crest/wax-seal lab + `--tiers` rank ladders).
- **Audio Foley, Craft Gates & Studio Workbench**: `kit ui sound` (7-material procedural UI foley bank + `kit ui reel --mp4`
  audio-synced reels) · `kit ui coherence` (anti-PIL detector + key-light spread <= 75° + reference diffmap) ·
  `kit ui artboard` (live interactive HTML/SVG/CVD/viewport/audio workbench) · `kit ui budget` (Roblox VRAM, unique
  assets, flipbooks, `CanvasGroup` & `EditableImage` caps).

## The hero route (7 stages; `kit ui plan` locks each)
| # | Stage | Its gate | Read |
|---|---|---|---|
| 0 | direct | a NEW look: the owner picked one of 3-5 checked directions on `kit ui direct board` (older identities exempt) | `reference/12-*` |
| 1 | refs | ≥ 2 real stills of the EXACT screen type at ≥ 1080p, measured at 1:1 into REFS.md (never a gallery sheet, never a pasted contact sheet) | `reference/05-*` step 1 |
| 2 | identity | `kit ui identity <id> --from refs`: sampled tokens, fonts, `shape.family`/`material`, `lighting`, `audio`, motion, bans, minimums | `reference/05-*` step 2 |
| 3 | pieces | every hero piece made on a golden route (`svg`, `paint`, `typecraft`, `comp`, `uifx`, `emblem`, `portrait`, `render`, `trace`, `ink`, `letter`, `smear`) — NEVER raw PIL or a typed glyph; run `relight` + `comp` so pieces share one light | `reference/05-*` steps 3-4 |
| 4 | assemble | from anchors (`kit ui gauge`); `crest_width` sets scale; v10 archetypes (`radial`, `skilltree`, `card`, `drum`, `slider`/`draggable`, `inspect3d`); passes compile + `safe_inset` + `coherence` + `budget` gates | `reference/06-*`, `07-*` |
| 5 | look | phone / tablet / desktop sheets + motion strip + `kit ui artboard` LOOKED at, numbers sampled; `kit ui look` recorded (no look, no judge, no promote) | `reference/05-*` step 6 |
| 6 | judge | two fresh judges for BUGS (wrong state, empty flip face, "1 HITS"); verifier diff + Elo `rate.py`; OWNER's verdict (`kit verdict screen`) | `reference/05-*` step 7 |
| 7 | promote | `kit upload` (art not uploaded shows BLANK in game); `kit ui vault check`; `kit promote` only on an owner verdict ≥ 7 with golden craft routes + anchors + REFS | `reference/05-*` step 8 |

Gameplay motion: `kit ui reel <Screen> [--mp4]` renders `<Screen>.reel.json` to a GIF + strip (+ audio-synced MP4 with
`sfx` tracks); engine proof is `kit ui booth <Screen>` (Studio). Spec shape: `reference/07-*`; runtime
(`ReplicatedStorage.kit.Ui`, `UiCanvasFx`, `UiArchetypes`): `reference/09-*`; gates: `reference/10-*`; fonts: `reference/11-*`.

## What never worked (`kit/knowledge/vault/ui/graveyard.md`)
Raw PIL rectangles/polygons or ad-hoc `make_*.py` hero art ("the drawings are not it") · typed glyphs + flat tints as a
HUD ("genuine AI slop") · blind text-to-image stand-ins for known characters · 3D renders through halftone ink · uniform
black-outline `letter.py` stamped on non-cartoon genres · pasted cutouts with conflicting light angles and no light-wrap
· one display face for a Persona screen · ransom lettering for a LIST · torn plates for P5 (scissor cuts instead) ·
re-scaling on a judge's word · tracing from a 760x940 gallery sheet (plateau 57-67) · the arcade checklist in muted paint
for "realistic" · PIL polish past a plateau.

## Traps (the full list: `lune run kit lessons ui`)
`imageAlpha` is TRANSPARENCY (0.85 = faint) · `size_x` is a scale share · plate names are reserved (frame, rays,
ribbon, grain, glow, vignette) · lettering keeps desktop pixels (one `at.<vp>.scale` per group; LOOK at phone +
tablet) · TextSize caps at 100 · a UIGradient tints children · keep the top-left 260x58 clear · no TTF, no
letter-spacing (glyph lists) · the preview's textGradient draws its first stop · a derived screen drops new nodes ·
a converted curve carries its own UV layer (bind a named UV Map; cards want `--exposure -0.8`) · SigLIP cannot find
faces in ink art · `EditableImage` (`UiCanvasFx`) must stay purely procedural (never read pixels from external asset IDs)
· never carry an owner verdict onto a changed build (sha-keyed).

## Read next
`reference/02-the-owner-s-taste-*.md` · `reference/03-start-from-proof-*.md` · `reference/04-commands-at-a-glance-*.md`
· `reference/07-the-spec-full-shape-*.md` · `reference/09-in-game-replicatedstorage-kit-ui-client.md` ·
`kit/knowledge/vault/ui/index.md` · `docs/ENGINES.md` · `[[shared/images]]`.
