---
name: parallax-world
description: Build Roblox levels and maps (battlegrounds arenas, lobbies, obbies, towns, interiors, open terrain) from JSON blueprints with generators — rooms, parametric buildings with stairs, multi-style modular architecture kits, semantic interior/street dressing, cover, paths, breakables, walls, rings, scatter, spawns — stream-carved and SDF-stamped/tiled terrain, native MeshPart + SurfaceAppearance emission, compiled Lighting + LightingZones, HLOD proxy baking; PROVEN to play by numbers (R6+R15 reachability & capsule sweeps, triangle-exact WedgePart LOS, per-cell perf budgets, traps, spawn fairness, camera clearance, sightlines) and LOOKED AT from a player's eyes beside measured references, then walked in Studio. Use for any building / level / map task.
---

# parallax-world — the route card (the detail is in `reference/`; the record is in `kit/knowledge/vault/world/`)

Start: `lune run kit status --dept world`, then `kit help --stage world:<stage>`. A world lives in its game:
`games/<Name>/assets/worlds/<World>.json` (`kit game new` / `--game <Name>`; `games/.active` is shared — never flip it).

## The clock and the route
- **The clock**: a piece gets 3D's budgets — 10 minutes simple, 30 complex, 60 hero (its spec's `"tier"`, a UI
  screen's `"quality"`; a world is complex unless it says; hero only with `kit approve`). `kit world` starts the clock
  of any blueprint new or changed since the last build. A change is a change to what the piece is made of (its spec,
  the assets it names) — never a look's own output. Past the budget NO CHANGE builds (the piece as it was may still be
  played, looked at, rebuilt): show the owner what there is and its open cards; only the owner's words reopen it:
  `kit clock world <name> --extend <minutes> "<words>"` or `--restart "<words>"`.
- **The route**: terrain (heightmap or `tiled_heightmap` land) and/or mesh skins on its generators. A piece made a NEW
  way (a way gained, not one dropped) refuses its build until `kit answer world <name> --reroute` and every lesson is
  answered again for the new route (a copied answer does not count).

## The owner's rules
1. Quality, not quantity: ONE world pushed to impressive beside its references; five mediocre worlds missed the point.
   New worlds only when the owner asks.
2. Land is made by RIVERS (stream-power incision), the painter, SDF pads/roadbeds, and real elevation data — never
   noise + thermal erosion alone (talus-angle cones).
3. Real meshes are the jump — and EVERY custom 3D model in a world is crafted with the integrated Parallax 3D pipeline
   (`kit world prop`, copied under `kit/world/prop3d/`): `rbx.Asset` + `build123d` CAD + stamps/wear/PBR for machined,
   architectural, tech, furniture, and vehicle props; clean + pure-quad Instant Meshes/QuadriFlow retopo + 4-map PBR
   bake for sculpted organics; CC0 Poly Haven `rockpack` for natural rocks/cliffs; `world arch` modular style kits for
   buildings. **BANNED:** raw world-side one-shot AI `.glb` dumps without retopo/QA, and primitive-part box stand-ins
   for hero props. Stylised packs never in a realistic world. (`reference/06-world-3d-prop-pipeline.md`)
4. Words make generic maps: references first (game maps, real places, stills measured by script into `REFS.md` /
   `identity.json`).
5. A top-down render cannot judge a world: eye-level shots beside the references; Studio under compiled lighting is the
   proof.
6. Direction before building: every original piece gets `kit world direction <Piece> --new` — intent, ONE idea, >= 6
   references from >= 3 media (take / leave), 3 pillars, bans, three directions that differ on >= 2 axes, each a
   `kit world frame` render from the kit's real pieces; `kit world board` shows the owner; build only to the pick.
   `kit world colorscript` lays places out in journey order (palette, value, warmth) and feeds `LightingZones`.

## The route (direction + 8 stages)
| # | Stage | Its gate | Read |
|---|---|---|---|
| 0 | direction | `kit world direction <Piece>` ready -> the owner's pick in `## Pick` (frames: `kit world frame <scene.frame.json>`; board: `kit world board`) | `kit/direction.py` |
| 1 | refs | >= 6 real stills measured (horizon line, value structure, haze, palette, landmark placement) into `REFS.md` + `identity.json`; a world identity from the numbers | `reference/01-*` |
| 1b | lessons | `kit world lessons <Name>`: ranked world lessons sheet (`<worlds>/<Name>.lessons.md`); each ANSWER lesson (up to 5) applied (how) or skipped (why), 6+ words, before building; re-run to verify (`board/answers.json` records passed answers); town/interior plans also surface past layouts (`*.layout.json`) as examples | `kit world lessons <Name> --show` |
| 2 | terrain | `kit world terrain <Name>` (`--stream`, `--thermal`, `--erosion`, painter, keep masks, `anchor`, `--dem`, plus `--protect <spec.json>` and `--stamp-spec <spec.json>` via `terrain_stamp.py`); `kit world stamp <stamp\|mask\|tile>` for SDF building pads, foundation skirts, retaining walls, roadbeds, and seamless `tiled_heightmap` (`<prefix>.tiles.json`); LOOK at relief and paint | `reference/03-*` |
| 3 | materials | painter roles as `MaterialVariant`s from scans (`kit materials --fetch <ids> --res 1K`) and 2-sheet PBR trim atlases (`Color`/`Normal`/`Roughness`, <= 6 maps) via `kit world arch trims <style>` | `reference/03-*` |
| 4 | 3D assets & meshes | **Every custom 3D model** via integrated Parallax 3D (`kit world prop manifest <World> --init` -> `world prop new/build/optimize/look sheet/publish` for `rbx.Asset`/CAD/hybrid props, `world prop make` + retopo/QA for sculpted organics, `world rockpack` for CC0 rocks/cliffs, `world arch` for 6 modular architectural style packs) -> uploaded IDs emit native `MeshPart` + `SurfaceAppearance` (`meshpart_emitter.luau`); `kit world hlod <Name>` bakes per-cell HLOD proxies (`<= 2000` tris) | `reference/06-world-3d-prop-pipeline.md`, `reference/02-*` |
| 5 | dressing | roads FIRST (scatter, cover, breakables keep off them); `kit world dress <spec.json>` (`interior_dresser.py`) for semantic room furnishing (12 roles x 6 styles, `>= 4.0`-stud interior walk) and clustered street vignettes (`>= 7.5`-stud footpaths, clear doorway aprons); set dressing by story | `reference/02-*` |
| 6 | check & nav | `kit world check <Name>`: 0 errors (reachability with jump arc, traps, spawn fairness, camera, knockback, sightlines, look lint clean) AND `kit world nav <Name>` (`nav_audit.py`): triangle-exact `WedgePart`/mesh LOS raycasts, 3D R6+R15 capsule sweeps (stairs/ramps/doorways), and per-cell Roblox perf budgets (`parts <= 1500`, `tris <= 150k`, `shadow_casters <= 600`, `lights <= 24`, `shadow_lights <= 8`, `draw_calls_est <= 250`) | `reference/04-*` |
| 7 | look | `kit world look <Name>`: every STATION at 1920 x 1080 (each spawn behind rig, `views`, objective backs, establishing), labelled, ONE PAGE each beside its reference (`build/worlds/look/<Name>/pages/`, paired via `refs/<Name>/stations.json`). Open EVERY page: one difference + one edit per station. `kit world` renders changed worlds automatically (`LOOK:`). `kit world shots` fast; `kit world web` = art direction, not proof | `reference/01-*` |
| 8 | studio | `kit world studio <Name>`: SAME stations under real compiled Roblox `Lighting` (`lighting_compiler.luau` + `LightingZones` via `ZoneMood.luau` + `studio_look.py` `snippet`/`compare`/`watch`, measuring Studio PNGs directly against `REFS.md`/`identity.json`, with `Atmosphere`, `Clouds`, `Sky`, `DepthOfField`, and native `MeshPart`s). Run capture script ONCE via MCP (`--capture` in background) -> three panes per station (reference, Blender, Studio). Then `rojo serve games/<Name>/default.project.json`; MCP walks stations with 0 console errors; owner walks it; `kit verdict world` | `[[shared/studio-mcp]]` |

## Modern v3.4 World + Integrated 3D CLI Quick Reference
- `lune run kit world prop <new|build|optimize|look|publish|manifest> ...` — **Full copied Parallax 3D Model Engine inside World (`kit/world/prop3d/builder/rbx.py`)**: scaffold `build_<Name>.py` (`world prop new`), iterate fast geometry (`world prop build <Name> --geo`), bake PBR + validate (`world prop build`), high-to-low Roblox game optimize (`world prop optimize`), inspect 6-panel studio/Roblox Day/Night/Clay/Wire/Texels sheet (`world prop look <Name> sheet`), publish multi-group FBX + 5-channel PBR into `build/worldmeshes/meshes.json` (`world prop publish`), and audit all world 3D assets (`world prop manifest <World> --init`). See `reference/06-world-3d-prop-pipeline.md`.
- `lune run kit world prop <make|clean|retopo|sharpen|lookdev|check|cad> ...` — Multi-engine 3D synthesis (`TRELLIS.2`, `Hunyuan3D-2`, `PartCrafter`, `Pixal3D`, `FLUX.2`), guided hard-surface clean/denoise/lathe (`make_clean`), **Instant Meshes / QuadriFlow pure-quad retopology + 4-map PBR high-to-low baking**, multi-view FLUX.2 texture sharpening (`--sharpen`), `--rbx-wrap` bridge into `rbx.Asset`, precision `build123d` CAD props (`world prop cad`), CoACD convex collision hulls (`--hulls`), and Roblox QA gates (`world prop check`).
- `lune run kit world rockpack [--list] [--only ...] [--out DIR] [--max-tris 10000]` — `polyhaven_pack.py`: import locally cached CC0 Poly Haven 2K photogrammetry rocks/cliffs with full Color+Normal+Roughness PBR maps.
- `lune run kit world stamp <stamp|mask|tile> ...` — `terrain_stamp.py`: SDF building pads, foundation skirts, retaining walls, roadbeds, erosion protection masks (`--protect`, `--stamp-spec`), and seamless tiled heightmaps (`<prefix>.tiles.json` for `tiled_heightmap`).
- `lune run kit world nav <Name|blueprint.json> [--cell 256] [--rigs r6,r15] [--out DIR]` — `nav_audit.py`: triangle-exact `WedgePart`/mesh LOS, 3D R6+R15 capsule sweeps, and per-cell Roblox perf budgets.
- `lune run kit world arch <list|build|trims|facade> [<style>] [--out DIR] [--bays N] [--floors N]` — `arch_kit.py`: 6 built-in style packs (`medieval_stone`, `japanese_timber`, `cyberpunk_concrete`, `modern_urban`, `desert_sandstone`, `scifi_industrial`), 2-sheet PBR trim maps, bevelled modular kits, and facade composition.
- `lune run kit world dress <spec.json> [--out out.json]` — `interior_dresser.py`: semantic room furnishing (12 roles) and clustered street vignettes honoring doorway aprons and R6/R15 footpaths.
- `lune run kit world hlod <Name|blueprint.json> [--out DIR] [--cell 256] [--max-tris 2000]` — `hlod_baker.py`: per-cell merged HLOD proxy meshes + shared `hlod_skyline_atlas.png` + `hlod_manifest.json`.

Generators (studs; rot = degrees like CFrame.Angles; N = -Z, S = +Z, E = +X, W = -X): rooms, buildings with stairs,
cover, paths, breakables, walls, rings, scatter, forest, ruin, tower, bridge, grace, pine, palm, palisade, peak,
dunes, city, crosswalk, row — every parameter in `reference/02-*`. A TOWN is planned, not typed: a `town` step lays
out a square entered at its corners, streets that end on house fronts, blocks of terraced lots on a 4-stud grid and
one landmark on the main gate's line of sight; `kit world town <Name>` draws the plan from above with its numbers
and its kit of house types — open it before dressing anything; `kit world town <Name> --kit` writes house mesh recipes
for `"skins"`, then `kit world meshes --set town_<World>` builds them (`reference/05-town-plan.md`).

**Methods the lane holds you to** (enforced at build and check time in `kit/lib/lanelocks.luau` and `kit/world/worldcheck.py`):
- a place of houses is laid out by its plan: the build refuses 12 or more `building` steps typed one by one (one
  `town` step instead; the owner alone may waive it: `kit approve world <Name> "<words>" --by owner --waive layout`);
- `kit world check` fails a `city` grid, a `town` with no `"skins"`, and a typed `building` with no `"skin"`; a skin
  that does not fit its house fails the compile (`kit world town <Name> --kit` cuts every recipe to fit);
- every build of a world with a town ends on its plan page (a `LOOK:` line): read it before dressing;
- a road, row, palisade, or wall along points turning > 20 degrees declares `"curve": true` or `"curve": false`
  (river shapes in `kit world terrain` take `"curve": true` too);
- any step stands on any angle with `"turn": <degrees>` (`reference/02-*`); `kit world check` measures off-axis lanes
  directly on the parts;
- a town declares `"bend": <3..8>` (blocks turned and settled around the square; use `"spawns": 2` for gate spawns)
  or `"bend": 0` (straight, meant) (`reference/05-town-plan.md`);
- a world whose played footprint exceeds 1,024 studs declares `"streaming": { "cell": 256, "speed": <st/s>, "fall": <studs> }`
  and matches Workspace `StreamingEnabled: true` in the game's `default.project.json`; every landmark declares
  `"stream": "always"` or `"area"` (`reference/04-*`);
- houses large enough for two rooms (`building` >= 20 studs on a side; a town's `"house"`) declare `"rooms": true`
  or `"rooms": false`;
- a town declares `"slope": { "rise": 4, "toward": "N" }` or `"slope": false`, `"yards": true | false`,
  `"market": true | false`, and `"facade": true | false` (when skinned);
- a town's lamps come from `"lamps": true` (gates, square mouths, crossings), never from a `row` along its streets:
  `kit world check` fails a world whose middle lamp has 3 others within 80 studs.

## What never worked (`kit/knowledge/vault/world/graveyard.md`)
Five showcase worlds instead of one · terrain from noise + thermal erosion alone · a backdrop range from long
straight ridges (reads as a wall; peaks = two short ridges crossed, lower than the hero landmark, far land under
them) · primitive-part trees / buildings / rocks · un-protected erosion undercutting building pads.

## Traps (the full list: `lune run kit lessons world`)
Erosion moves the min height (anchor the lake bed; use `--protect` / keep masks for towns and pads) · a far-terrain
ring's middle sinks (centre y) · water lit by coloured light goes muddy (light by strength, keep its hue) · Rojo model
JSON `Content` properties are implicit strings · web shaders unroll loops (`textureLod`, one call site) · headless Edge
hands the page to a child (kill by profile dir; timers not rAF) · the jump arc is real (`v = sqrt(2gJ)`) · R15 needs
wider/taller clearance than R6 (`world nav --rigs r6,r15`) · heightmap pixel edges terrace (blur) · ring gaps must be
fewer than segments.

## Read next
`reference/01-the-workflow-blockout-10-min-a-playable-.md` · `reference/02-generators-studs-rot-degrees-like-cframe.md` ·
`reference/03-terrain-lighting.md` · `reference/04-gates-kit-world.md` · `reference/05-town-plan.md` ·
`reference/06-world-3d-prop-pipeline.md` · `kit/knowledge/vault/world/index.md` · `docs/ENGINES.md` · `[[shared/reference-tools]]` · `[[shared/studio-mcp]]`.
