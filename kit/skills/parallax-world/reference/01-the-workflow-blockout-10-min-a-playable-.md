<!-- reference for the parallax-world route card: end-to-end workflow (Parallax v3.2) -->

## The workflow (blockout ~10 min, a playable lit arena ~30 min)
0. A game? It lives in `games/<Name>/` (`kit game new` / `kit game use`) — its worlds go to its `assets/worlds/`.
1. `kit new world <Pascal> [--from BattlegroundsArena]` → `assets/worlds/<Name>.json` + `<Name>.brief.md`: ASK THE
   OWNER its questions first (the source and its landmarks, routes, scale, the parts plan).
2. Terrain (optional): `kit world terrain <Name> [--size 512 --seed 3 --relief 60 --erosion 60000 --from <image>
   --flat x,z,r]` → `assets/worlds/terrain/<Name>.hm.json` + a shaded relief + `<Name>.paint.png` — LOOK at both, then
   a `heightmap` terrain op (below). How land is made (in order): gradient noise (+ `--warp` studs) or a `--design`;
   RIVERS `--stream 80 --streamK 0.015` (stream-power incision at two scales: major valleys hundreds of studs apart,
   then gullies — ranges with branching valleys and sharp ridges instead of noise cones); `--thermal 40` (slopes
   collapse to their talus angle, also after the rivers); droplet `--erosion 300000` (brush erosion: gullies, fans,
   and the flow + deposit maps); then the PAINTER writes a role per cell from what the land did — channels mud, wet
   hollows lush, fans dirt, cliffs rock / dark cliff, scree aprons under them, a noisy snowline, a sandy shore
   (`--snowline`, `--shore`, or the design's `"paint": {"snowline", "shore"}`). Designed shapes stay as designed:
   basin / plateau (with its edge) / ramp (with its shoulders) / hill cores are re-imposed after erosion (`"keep":
   false` lets the water have one); `"anchor": [x, z, height]` pins one spot (the lake bed) so a re-run never floats
   the map under the water and the buildings; `"terraces": {"step": 14, "sharp": 0.35}` = rock strata on rim / ring.
   - **Erosion protection, SDF pads & tiled heightmaps (`kit/world/terrain_stamp.py`)**: pass `--protect <spec.json>`
     to `kit world terrain <Name>` so stream/droplet erosion never undercuts planned town/building pads or roads, and
     `--stamp-spec <spec.json>` (or `kit world stamp stamp <hm.json> --spec <spec.json> --out <out.hm.json>`) to stamp
     SDF pads/roadbeds and derive hillside foundation skirts and retaining walls. For maps exceeding the untiled 250k
     column cap, slice into seamless overlapping tiles via `kit world stamp tile <hm.json> --out-dir <dir> --prefix
     <name>` and mount `<prefix>.tiles.json` with a `tiled_heightmap` terrain op (`reference/03-terrain-lighting.md`).
   - **Style-pack architecture & scanned assets**: run `kit world arch <list|build|trims|facade> [<style>]` for
     data-driven modular kits across 6 built-in styles (`medieval_stone`, `japanese_timber`, `cyberpunk_concrete`,
     `modern_urban`, `desert_sandstone`, `scifi_industrial`) with 2-sheet PBR trim atlases (`<= 6` maps), plus scanned
     surfaces (`kit materials --fetch <ids> --res 1K`) and vetted CC0 meshes (`assets/worlds/imports/<set>.json` ->
     `kit world import [<set>]`, `"split": true`, `"maxTris": 20000`, 1024 PNGs). Once uploaded into `assets/ids.json`,
     `kit/engines/roblox/world/meshpart_emitter.luau` emits native Roblox `MeshPart` + `SurfaceAppearance` nodes with
     automatic perf flags on non-colliding meshes (falling back cleanly to `KitMesh` placeholders offline). Stylised
     packs are fine for stylised worlds, never for a realistic one.
3. Blockout with the generators; add `objectives` and `checks` in the blueprint. For semantic interiors (12 room roles
   x 6 style palettes) and clustered street vignettes honoring doorway aprons, `>= 4.0`-stud interior walkways, and
   `>= 7.5`-stud street footpaths, run `kit world dress <spec.json> [--out out.json]` (`kit/world/interior_dresser.py`).
4. Playability & performance proof:
   - `kit world check <Name>` → `build/worlds/checks/<Name>.png` (reachability, exposure, camera, open room, sightlines).
     Errors: spawns that cannot meet, unreachable objectives, TRAPS (get in, never back). LOOK lint (warnings):
     parts that float or lie buried, trees through buildings, rocks / trunks on a road or trail. (Scatter, forest,
     rocks and cover keep off every road laid EARLIER in the blueprint by themselves: put roads first.) Warnings:
     unreachable platforms (named with bounds + height), unfair spawns, cramped camera, little knockback room.
   - `kit world nav <Name> [--cell 256] [--rigs r6,r15] [--out DIR]` (`kit/world/nav_audit.py`) — triangle-exact
     `WedgePart` and mesh LOS raycasts, 3D R6 + R15 capsule sweeps across stairs/ramps/doorways, and per-cell Roblox
     performance budgets (`parts <= 1500`, `tris <= 150k`, `shadow_casters <= 600`, `lights <= 24`,
     `shadow_lights <= 8`, `draw_calls_est <= 250`).
   - `kit world hlod <Name> [--out DIR] [--cell 256] [--max-tris 2000]` (`kit/world/hlod_baker.py`) — bakes merged
     per-cell HLOD proxy meshes (`<= 2000` tris, `<= 2048` studs/axis) + shared `hlod_skyline_atlas.png` +
     `hlod_manifest.json` for low-draw-call far horizons.
5. `kit world look <Name>` → `build/worlds/look/<Name>/pages/`: ONE PAGE PER STATION at 1920 x 1080 - what the
   player sees at every spawn (Roblox's camera behind the R6 rig), the blueprint's own `views`, the view back from
   each objective, an establishing shot - labelled, each under the reference still it is judged beside (same
   framing, full size). Which still goes with which station: `assets/worlds/refs/<Name>/stations.json` (`ref`,
   `ref_shows`, `ref_crop`, `"ref": "none"` + why, `never`); a station it does not name is paired by order and its
   page says so. `build/worlds/look/<Name>.png` is the index sheet. Open every page.
6. `kit world` → `src/world` (`Workspace.KitWorld`) + the build; its last lines are `LOOK: <folder> - what is in it`,
   and a world the build changed is rendered there and then (`--no-look` skips it). Then `kit world studio <Name>`:
   captures the same stations in Roblox Studio's own light using `kit/engines/roblox/world/lighting_compiler.luau`
   (compiled `Lighting`, `Atmosphere`, `Clouds`, `Sky`, `Bloom`, `ColorCorrection`, `SunRays`, `DepthOfField`, plus
   `LightingZones` crossfaded at runtime by `src/kit/ZoneMood.luau`) and `kit/world/studio_look.py` (`snippet`,
   `compare`, `watch`) -> three panes per station (reference, Blender, Studio; `build/worlds/studio/<Name>/pages/`) and
   direct Studio-vs-`REFS.md`/`identity.json` metrics. Blender's light is only a stand-in: exterior shadow values and
   interior light warmth shift markedly under Roblox Studio's `Realistic`/`Future` renderer, so Studio is always the
   visual proof. Walk it in Studio (`character_navigation`); the owner plays.
7. `kit world web <Name>` → `build/worlds/web/<Name>.html`: the whole world as ONE web page (three.js + the kit's
   own shaders: terrain layers, procedural materials, water, sky, height fog, sun shadows, HDR bloom, light shafts,
   grass, particles; orbit / fly / walk at R6 eye height; a parchment map; the graces and objectives as places).
   Show it to the owner — publish `<Name>.artifact.html` as an Artifact. It is the ART DIRECTION, not Studio's pixels.
   Each game / place keeps its own blueprints under `games/<Name>/assets/worlds/` (for example, an open-world region
   or a highland hold). Fast look: `kit world shots <Name>` (headless viewer, ~1 min) -> a contact sheet.
