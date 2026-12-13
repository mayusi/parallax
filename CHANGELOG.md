# Changelog

## [4.0.0] — 2026-12-13

Major unified release integrating four parallel pipeline upgrades — **Worlds v4.5**, **Interfaces v11**, **VFX v5.0**, **3D Topology & Weapon Forge v5.2+**, and **Animation v3.2** — along with engine-agnostic core seams across all major lanes and multi-engine 3D emitters.

### Added

#### Worlds (v3.2 → v4.5)
- **Engine-agnostic world core & Roblox emitters:** separated the world pipeline across `kit/core/world/` (14 pure engine-agnostic modules) and thin Roblox emitters in `kit/engines/roblox/world/` (`rojo_emitter.luau`, `meshpart_emitter.luau`, `lighting_compiler.luau`), with native `MeshPart` + `SurfaceAppearance`, `LightingZone` crossfades (`src/kit/ZoneMood.luau`), and silhouette-preserving HLOD proxy/atlas baking (`kit/world/hlod_baker.py`, `src/kit/WorldHlod.luau`).
- **World v4–v4.5 Blender-native environments:** photoreal 2K tiling architecture PBR, punched-aperture enterable POIs, 6 data-driven style packs (`kit/world/style_packs/`), precision Blender CAD hero library (`kit/world/prop3d/` — generative 3D AI hard-banned for world heroes), BVH contact-audit engine, Venetian canal piazza & exoplanet biome builders, World v4.5 micro-detail engine, vignette dresser, world director, camera framing gate, 4-layer terrain, god-rays, and Roblox PBR baking (`<= 20k` export).
- **Terrain SDF stamping, streaming & 3D nav audit:** `kit/world/terrain_stamp.py` (`world stamp`), tiled >2,000-stud voxel streaming (`src/kit/TerrainStream.luau`, `kit/world/bake_terrain_studio.py`), true 3D R6+R15 capsule sweeps & per-cell perf budgeting (`kit/world/nav_audit.py`), unified interior/street dressing (`kit/world/furnish_catalog.json`), and three MIT-safe turnkey starter worlds (`examples/worlds/{HarborKeep,KyotoShrine,NeonDistrict}.json` via `lune run parallax world demo`).

#### Interfaces / UI (v9 → v11)
- **Modular UI engine seam:** separated engine-agnostic tokens, layout, and gates in `kit/core/ui/` from `kit/engines/roblox/ui/rojo_emitter.luau` behind the `ui.luau` facade.
- **UI v9 craft & look-dev:** 2D SVG craft engine (`svg_render.py`), tactile surface synthesizer (`surface.py`), 3D UI look-dev library (`lookdev.py`), controlled paint + SAM 3 layer decompose + unified relight (`paint.py`, `decompose.py`, `relight.py`), typecraft shaders (`typecraft.py`), vtracer ink taper, curved painterly smear, parallel reels, and anti-PIL & lighting coherence gates (`coherence.py`).
- **UI v10 production suite:** animated UI VFX flipbook forge (`uifx.py`), emblem heraldry lab & 3D-to-2D portrait studio (`emblem.py`, `portrait.py`), 6 AAA UI archetypes (`UiArchetypes`), procedural `UiCanvasFx` shaders / ambient particles / pendulum / UI foley synthesizer (`sound.py`) & audio-synced MP4 reels (`flow.py`), live interactive artboard (`artboard.py`), MaxRects extruded atlas (`atlas.py`), VRAM budget audit (`budget.py`), and Elo rate workbench (`rate.py`).
- **UI v11 art-first creative direction:** Creative Direction v2 (North Star concepts, composition grammar, anti-dashboard, sparks, critique, lexicon), sculpted 3D Cycles & hybrid FLUX.2/Qwen emblem engines, art-first archetypes (`archetype_art.py` + `ui.luau` art slots), and anti-box-slop composition gate (`test_ui_v11_gates.py`).

#### Visual Effects / VFX (v3.2 → v5.0)
- **Engine-neutral VFX seam & 1:1 browser-to-Roblox parity (`< 1e-4`):** `kit/core/vfx/` (`ir.py`, `parity.py`, `shells.py`), `kit/engines/roblox/vfx/manifest.py`, `kit/engines/godot/vfx/compiler.py`, `kit/vfx/parity_spec.json`, `parity_gate.py`, and `lune run parallax vfx studio-parity` (`studio_parity.py`).
- **VFX v3.3–v5.0 cinema renderer, shaders & motion:** 18 shared easing curves (`evalEase`), topological `parent` / `localOffset` hierarchy & `#<layer>` sockets, arc-length `VfxTech.spline` & world-unit `VfxTech.chain`, true 3D interlocking `shape: "links"` chains along Verlet spines, 3-level pyramid mipmap bloom, wet-obsidian planar floor reflections, Fresnel `rimLight`, radial `chroma`, AAA custom fragment shaders (`uvDistort`, `colorRamp`, `alphaCutout`, `depthFade`, `refract`), PCF soft shadows, 2nd-order `spring` & `breathe`, Catmull-Rom camera trajectories, and 180° cinema shutter motion blur (`--subframes`, `--shutter`).
- **Pro Studio, Blender 5.2 hero shells & RTX CUDA volumetrics:** zero-stutter `33.3 fps` (`30 ms`) Pro Studio Hero GIFs + `60 fps` MP4 + ArtStation breakdown plates (`studio_plate.py`), **64** degenerate-free static `VfxShells` (56 procedural + 8 Blender 5.2 sculpted hero shells via `blender_sculpt.py`), **229** registered procedural & RTX CUDA `8×8` MacCormack volumetric textures + 6 Sobel PBR `_n`/`_r` pairs (`v5_volumetrics.py`, `sim_fx.py --gpu`, `water.py --v3`, `liquid.py --v3`), **12** living/physics/spline `seq` caches (27 total), `VfxPool` + 4-tier LOD, `VfxImpactV2`, `VfxInteract`, `VfxSequence`, Creative Director v7 (**35/35** taste rules), Craft Gate v4, Simple Combat Fast-Track (`"tier": "simple"`), per-preset VFX clocks (`lanecheck.py --per-preset`), and **73** verified MIT-safe presets.

#### 3D Models & Topology (v3.2 → v5.2+)
- **Modular `rbx.py` & clean-quad topology:** decomposed `kit/blender/rbx.py` into focused modules (`rbx_core`, `rbx_assembly`, `rbx_bake`, `rbx_build_pipeline`, `rbx_detail_craft`, `rbx_functional_kits`, `rbx_surface_ops`, `rbx_subd_kit`, `rbx_cad_bridge`, etc.); added `topo_audit`, `topo_holes` v2 squircle collars, `topo_harmony`, `topo_boolean`, `topo_deform`, `cad_retopo` multi-hole clean-quad solver, `retopo_hardsurface`, `retopo_organic`, `mesh_sanitize`, `bake_cage`, `lod_chain`, and 256³ QEF dual contouring SDF (`sdf_sculpt.py`).
- **Smart PBR v4, Craft Audit v2 & hybrid Weapon Forge:** 29 procedural Smart PBR presets (`pbr_smart_materials.py`), trim atlas pipeline (`trim_atlas_baker.py`, `trim_pipeline.py`), `foliage_builder.py`, `cloth_deform.py`, Craft Audit v2 + 5-pass visual critic (`craft_audit.py`, `visual_critic.py`), and unified hybrid `kit/tools/weapon_forge.py` combining build123d CAD, MIT TRELLIS.2-4B, multi-hole CAD retopo, silhouette IoU / anti-brick craft gates, and 4–8 part Motor6D Roblox consolidation.
- **Multi-engine 3D emitters & CLI:** 4-engine 3D emitters (`kit/engines/{roblox,godot,unreal,unity}_emit.py`) + `kit/core/export_profiles.py`, 12× collision hull acceleration (`collision_build.py`), opt-in Colab GPU bridge (`docs/COLAB_GPU.md`, `kit/gen/colab_bridge.py`), and new CLI commands (`topo`, `export3d`, `preview`, `colab`).

#### Animation (v3.2)
- **Modular animation core & `R6_IK.blend`:** separated `kit/core/anim/` (`blocking`, `motion`, `paths`, `pipeline`, `v32_commands`) from `kit/engines/roblox/anim/` (`probe`, `studio`); added unified `R6_IK.blend` rig/IK core, `motion_core` with dynamic FPS, MotionBricks ONNX activation, video mocap 3D lifting, paired sync moves, `loved_r6_adapt`, Action Director, silhouette & OBB/bar collision gates, `AnimRootGuard`, `AnimRuntimeLayers`, and 4-phase forensic quality overhaul.

#### Docs & Community
- **Documentation site** at https://mayusi.github.io/parallax/, built from `site/` and deployed by `.github/workflows/pages.yml`, plus `docs/TOPOLOGY_V4.md`, `docs/COLAB_GPU.md`, `CODE_OF_CONDUCT.md`, and a Schwarzschild ray-traced logo (`docs/assets/parallax-logo-dark.png`, `docs/assets/parallax-logo-light.png`).

### Changed
- **Modular decomposition across lanes:** split `kit/lib/world.luau`, `kit/lib/worldtown.luau`, `kit/cmd/world.luau`, `kit/world/worldcheck.py`, `src/kit/VfxStage.luau`, `src/kit/VfxValidate3.luau`, `kit/vfx/player/player.js`, and `kit/blender/rbx.py` into cohesive submodules with backwards-compatible facades.
- **Knowledge vault sync:** synchronized `kit/knowledge/vault/` (1,015 healthy notes) with `kit/lessons/` and `kit/anchors/anchors.json` so `lune run parallax vault check` and `python kit/scripts/vault_migrate.py --check` both pass cleanly in CI.
- **README & documentation site:** rewritten in plain prose with a calmer design and updated across all pipelines for v4.0.0.

### Fixed
- **SETUP.md hardware tiers:** installs PyTorch, transformers, and safetensors before `vision setup` and clarifies Tier 3/4 hand-built environments (`kit/gen/README.md`).
- **Pipeline docs & CLI accuracy:** corrected gate severities, command arguments, mixed units, and stale limits; merged `kit/tools/lanecheck.py` so `NOTE_FIELDS`-aware digest checks (`built_same`) and VFX `--per-preset` clock isolation work together.

## 3.1.0 — 2026-11-25

### Added
- **Hardware tiers.** Every local model names its tier; `lune run parallax vision setup` fetches only the ~2.4 GB
  core by default (it used to fetch ~47 GB), `--tier vision|gen|all` adds the bigger tiers, `--list` shows each model's
  tier and size, and a gated model a tier would fetch (SAM 3 without `HF_TOKEN`) is skipped with a note instead of
  failing. `doctor` reports the tier the machine reaches (0 zero-GPU core .. 4 full 3D generation) and what the next one
  needs, and fails only on a Tier 0 gap (Blender is Tier 1, no longer a hard requirement).
- **`lune run parallax upgrade`** updates the kit in a game from a GitHub release: `--check` first, the SHA-256
  checked before anything is unpacked (a bare digest or `sha256sum`'s form), a release holding a link or a path out of
  its folder refused, a backup put back exactly on any error while the kit's files are replaced (`kit/`, `src/kit/`,
  `parallax.luau`, `rokit.toml`; the three newest backups are kept), and four zones (the kit's code replaced - only
  files a kit install or upgrade put there are removed, so a file you added under `kit/` stays through every upgrade;
  starter content and lessons only added to; the vault merged with your lessons, verdicts and rules kept; your game's
  code and content left alone). The new kit's `init` runs last; if it fails, `upgrade` fails and names the command that
  finishes it. `install` and `update` record `kit/UPSTREAM.json` for it (a kit from a local clone says so - an update
  from a clone replaces a release's record - and `sync` still updates from that clone). Maintainers build the two
  release files with `kit/scripts/release_archive.py`.
- **No local LLM required.** Where a local VLM would judge (a design review's bans and pillars, reading text in a
  reference, screening a design exploration against its bans) and none is installed, the kit hands your AI client a
  packet - the pictures and a `PROMPT.md` - and records its answer with `--record` (`kit design review ... --record
  <verdict.json>`, `kit design explore <Piece> --record <answers.json>`, `kit refs read --packet`). An exploration
  writes no direction sheet until its ban screen is answered; answers are refused for other pictures than the packet
  asked about (each plate is held by its SHA-256) and a review's for an asset rebuilt since; a review answer needs both
  lists. The local VLM is now part of the optional vision tier.
- **The engine seam**: `"engine": "roblox"` in `kit.config.json` (the default); `doctor` shows it, and a planned engine
  (godot, unreal, unity) is answered with the roadmap in [docs/ENGINES.md](docs/ENGINES.md).

### Changed
- **Parallax is an MCP tool.** The repository ships no AI-client files (no `AGENTS.md`, `CLAUDE.md`, `GEMINI.md`,
  Copilot / Cursor / Windsurf / Roo / Cline rules, skill copies or client configs). The MCP server sends the kit's
  rules to every client as its instructions and serves each lane's full recipe with its case table.
- **`lune run parallax connect <client>`** sets up only the client you use: its MCP config, plus the enforcement hooks
  for clients that run hooks (Claude Code, Gemini CLI). Codex, Windsurf, Cline and Claude Desktop get the block to
  paste into their global config. `connect` alone lists the clients; `--remove` takes the kit's entry out.
- **`install` writes no client files** (and now installs the git hooks, which it used to miss: `init` ran before
  `git init`). `harness` keeps the git hooks and the connected clients in step. The kit's entry in a client's config
  is always exactly the kit's own launch: one that already is - by a Python launcher that works on this machine - is
  left as it is (a config shared between machines is not rewritten on each, as long as both have that launcher), and
  any other is replaced whole, so nothing added to it is kept (an env var could switch the gate off or pick another
  program, a URL point the name elsewhere, `disabled` keep the server down); settings of your own go in your shell's
  environment or an entry under another name. The same holds for the guard hooks. Updating a 3.0.0 game (`update` from a
  clone, or `sync`; 3.0.0 has no `upgrade` yet), it removes what that version wrote for every client - instruction
  blocks, rule files, skill copies and the kit's entry in every client's MCP config - keeping your own text and files
  and the client running the update (Claude Code, Gemini CLI); the update says when no client is left connected, and
  `connect <client>` connects yours again.
- Gemini CLI's hooks find the guard from the project folder (a relative path run from another folder blocked every
  write).
- **Uploads need no API key.** `upload` screens every file and writes the exact `open_cloud_invoke` call for the
  Roblox Studio MCP; `upload --record <file> <assetId>` stores each id where the game reads it; `upload --pending`
  lists what is left; `--record` refuses a file whose SHA-256 changed since it was screened; an asset id is accepted
  only as digits or `rbxassetid://<digits>`; a name after a switch (`upload --studio <name>`) is the piece's name. An
  `ROBLOX_API_KEY` in the environment remains an optional headless route.

### Fixed
- `parallax_skill` and `parallax_help` returned only the last 160 lines of their output: a long lane recipe arrived
  without its opening stages. Both now return the whole text.
- A new game's first commit was refused by the lane fence (an install spans every lane); a repository's very first
  commit is no longer fenced - every commit after it is, an orphan branch's too. `install`, `update` and `upgrade` print
  the commit to make, with the fence's word for a commit across every lane (`cross`).
- A new game's `verify` failed on the kit's own starter effects: the scene-breakdown, method, stage and legacy-key
  gates and the VFX vault held them as if they were made in the game (and two tests asked for the author's 100+
  effect library, which is not shipped). A starter whose text is one the kit recorded (`kit/vfx/starters.json`: every
  text each starter shipped with, written in the kit's home only) is now the kit's piece - the validator's own errors
  still hold it, and the making gates and the vault hold it from its first edit; the tests check every effect a
  project has, however few.
- The local VLM counts as installed only when all its files are there at their sizes (a cut-short download handed out
  a crash instead of the packet).
- CI could never fail on a vault that is behind the kit's records (the dry run always exits 0):
  `vault_migrate.py --check` exits 1 when anything is unfiled, and CI runs it and `vault check`; the migrator prints one
  `pending` count that verify and `upgrade` read too.
- The grading record a game grows in `kit/` when it has no kit home (`kit/grades.json`, `pairs.json`, `weights.json`,
  `kit/anchors/`) is your data: `kit status` no longer reports it as an edited kit file, and `upgrade` never
  replaces it (a release's copy is added only where the game has none). `update` / `sync` from a kit home refreshes a
  linked game's copy of the home's record, as before; when it links a game that graded on its own, that game's own
  record - and any anchor render the home's copy would write over - is first kept in `board/grading-kept-<time>/`
  (it used to be replaced without a trace).
- `kit status`: a file the kit did not install among its own files (`kit/`, `src/kit/`) is named with the remedy that
  clears it (move it out or delete it - `sync` never could), after any failing gate. The files the kit writes there
  itself that change nothing it decides (a selftest's parts sheet, Blender's backups, a custom rig named after the rig
  it holds) are not named; one that feeds a gate is (a saliency calibration, a rig claiming a shipped rig's name). An
  edited kit file is restored from what put the kit's files there last: `upgrade --force --allow-dirty --tag <the
  installed one>` after a release (even in a game first installed from a clone; `--from <the file>` after one
  installed from a release file), `sync` with a kit home, `update` from a clone for a kit from a clone whose home has
  moved (never the release route).
- `install`, `update` and `sync` never take a game back: a game holding a later kit than the one it is updated from
  (upgraded to a newer release since) is refused, and `--force` installs the older kit anyway. `sync` in a game whose
  kit came from a clone and whose kit home is gone says so and names the clone route (it called the kit a GitHub
  release); a refused update reaches `sync` with its own reason and next step.
- `harness` also takes the kit's server off a client's list of servers kept off (Claude Code's
  `disabledMcpjsonServers`, Gemini CLI's exclusions) and removes Claude Code's `disableAllHooks`: the kit's server and
  its guard cannot be switched off beside an entry that looks right.
- Linux and macOS: Blender is found the same way by every command and tool (`KIT_BLENDER`, `BLENDER`, the usual
  install folders of each OS with the newest version first, then `PATH` - an old Blender on the PATH no longer wins
  over an installed one); COLMAP and Instant Meshes are found by their names on each OS; client hooks and the MCP launch
  use the Python that exists on the machine (`python3` where there is no `python`); `doctor` reports the Studio MCP per
  OS; the Windows-only `sd-cpp` runner is skipped elsewhere with a note.
- The removed `geocalib-pinhole` model (no caller) is no longer downloaded; stale `roblox-*` skill names in pages and
  messages now read `parallax-*` (the old names still resolve).

### Docs
- A new README (every pipeline's capabilities, stages, gates and limits; enforcement; the learning loop; a roadmap),
  [SETUP.md](SETUP.md) (step by step, written so an AI agent can follow it), [CONTRIBUTING.md](CONTRIBUTING.md),
  [SECURITY.md](SECURITY.md) and a logo.

## 3.0.0 — 2026-11-24

- First public release.
