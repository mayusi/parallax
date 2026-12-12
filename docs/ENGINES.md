# Parallax beyond Roblox: Godot, Unreal Engine and Unity

Parallax ships for Roblox today. This page is the plan for the other engines: what already carries over, the seam a
second engine plugs into, and the order the work happens in. It is a roadmap, not a promise of dates.

## What already carries over

Most of Parallax is not about Roblox at all. The engine-agnostic core is roughly 70% of `kit/`:

- **Governance:** the work board, lane sessions, PROMPT-X, the cases, the quality locks, verdicts and the knowledge
  vault, the CLI and MCP gates, the git hooks.
- **Content tools:** Blender modelling, UVs, bakes, sculpt and CAD; the vision and audio tools; reference finding;
  the effect player and texture baking; animation authoring and its gates.
- **Engine-neutral outputs:** FBX and glTF models with PBR maps, animated glTF clips (`kit/anim/export_clip.py`), OGG
  sound, world blueprints as JSON, interface specs as JSON.
- **Pure runtime rules:** the `*Rules` modules, rate limiting, move data, effect budgets and validation in `src/kit/`
  hold no engine calls.

What is Roblox-specific is a thin layer: the emitters that turn the neutral data into Rojo models and places, the Luau
runtime wrappers around the DataModel, the Studio MCP bridge for playtests, and the Open Cloud uploads.

## The seam

A project names its engine in `kit.config.json` (or `parallax.config.json`):

```json
{ "engine": "roblox" }
```

`roblox` is the default and the only engine with emitters today; `godot`, `unreal` and `unity` are recognised and
answered with this roadmap. The engine seam is live for both the world and UI pipelines today, separating pure
engine-agnostic core modules from thin per-engine emitters:

```text
kit/
  core/
    world/                 engine-agnostic world core (live today):
      lights_budget.luau   shadow-casting light selection and spatial density budgeting
      math.luau            3D rotation, grid, and deterministic math helpers
      skin.luau            building skin fit validation and season expansion
      steps_arch.luau      architectural step handlers (building, room, wall, floor, stairs, arch, ruin, tower, bridge, ziggurat, city)
      steps_layout.luau    layout, road, prop, and placement steps (path, row, palisade, ring, grid, crosswalk, story, grace, spawn, fit, breakable, decal, mesh, tiles)
      steps_nature.luau    natural and environmental steps (tree, forest, rocks, cliffs, peak, horizon, fog, falls, scatter, cover)
      street_dresser.luau  2-pass junction-safe, Z-fight-free clustered street vignette dresser (furnish_catalog.json)
      style_pack.luau      loader and validator for kit/world/style_packs/*.json (shared with arch_kit.py)
      terrain_field.luau   heightmap/noise sampling, painted role lookup, and acoustic pass rules
      town_bend.luau       rigid block bend/settling and bent-lot quad projection for town plans
      town_geom.luau       2D town geometry, lot subdivision, rigid rotation, and SAT quad collision
      town_metrics.luau    street graph construction, sightline analysis, walk-time measures, and summary
      town_steps.luau      town step emission, plan record, house kit, sloped ground plates, yards/markets/lamps, and vignettes
    ui/                    engine-agnostic UI core (live today):
      tokens.luau          skin palettes, identity token resolution, colour parsing, HSV & WCAG contrast math
      layout.luau          UDim / percent / edge-expression coordinate solver, viewport reflows & slot placement
      gates.luau           screen spec validation, accessibility/contrast, safe-inset, archetype & taste gates
  engines/
    roblox/
      world/               Roblox world emitters (live today):
        lighting_compiler.luau Lighting/Atmosphere/Clouds/Sky/DepthOfField Rojo trees + LightingZone crossfades
        meshpart_emitter.luau  native MeshPart + SurfaceAppearance (or TextureID), perf flags, KitMesh offline fallback
        rojo_emitter.luau      Rojo .model.json / .rbxlx parts, streaming cells, terrain chunks, HLOD cells, scratch places
      ui/                  Roblox UI emitters (live today):
        rojo_emitter.luau      Rojo ScreenGui / BillboardGui / SurfaceGui .model.json node trees, StyleSheets & Kit_* attributes
    godot/                 planned: .tscn / .tres text compiler, glTF animation libraries, Godot CLI / MCP, GDScript/C#
    unreal/                planned: Unreal Python AssetImportTask, .umap / .uasset, Niagara / MetaSounds, Remote Control
    unity/                 planned: C# AssetPostprocessor and .meta, Prefab / UXML / USS, Unity MCP, runtime package
runtime/
  core/        pure rules and state machines (UiCombat, UiStyleRules, UiTextRules, UiArchetypes math, UiCanvasFx kernels, ...)
  roblox/      today's src/kit/ wrappers (Environment, ZoneMood, TerrainStream, WorldHlod, WorldMeshes, WorldStream, RoadBed, Ui, UiArchetypes, UiCanvasFx, ...)
  godot/       addons/parallax/
  unreal/      Plugins/Parallax/
  unity/       Packages/com.parallax.runtime/
```

Shared engine-agnostic tooling outside `kit/core/world/` and `kit/core/ui/` — governance, PROMPT-X, vault, board, DCC,
vision, audio DSP, the Python world tools (`terrain_stamp.py`, `nav_audit.py`, `check_voxels.py`, `check_lints.py`,
`check_terrain_route.py`, `arch_kit.py`, `arch_blender.py`, `trims_pbr.py`, `style_packs/`, `interior_dresser.py`,
`furnish_catalog.json`, `hlod_baker.py`, `bake_terrain_studio.py`), and the Python UI craft/GFX pipeline
(`svg_render.py`, `surface.py`, `lookdev.py`, `paint.py`, `decompose.py`, `relight.py`, `typecraft.py`, `coherence.py`,
`comp.py`, `patterns.py`, `uifx.py`, `emblem.py`, `portrait.py`, `sound.py`, `artboard.py`, `atlas.py`, `budget.py`,
`rate.py`, `preview.py`, `reel.py`, `flow.py`) — also sits above the engine boundary and feeds neutral
JSON/OBJ/FBX/PNG/OGG/MP4 artifacts into any engine driver.

## The nine drivers

Each engine implements the same nine drivers over the same neutral inputs:

| Driver | Neutral input | Roblox (today) | Godot 4 | Unreal Engine 5 | Unity |
|---|---|---|---|---|---|
| Asset | model manifests, `.glb` / `.fbx`, PBR maps, `.ogg` | `.model.json` + uploaded ids | `.glb` / `.tscn` with import settings | `AssetImportTask` → StaticMesh, Texture2D | `AssetPostprocessor` + `.meta` |
| Scene | world blueprint JSON, interface JSON | Rojo models + places | plain-text `.tscn` scenes | Python → `.umap` actors, UMG | prefabs / scenes, UXML + USS |
| Animation | clip JSON + rig + beat markers | KeyframeSequence | glTF → AnimationLibrary + method tracks | FBX / GLB → AnimSequence + notifies | AnimationClip + events |
| Material | PBR maps + the VFX layer stack | SurfaceAppearance, emitters, beams | StandardMaterial3D, GPUParticles3D | material instances, Niagara | URP / HDRP Lit, VFX Graph |
| Audio | the sound event catalog | the Sfx runtime on the Audio API | AudioServer buses | MetaSounds + modulation buses | AudioMixer snapshots |
| Engine bridge | playtest scenario + performance probe | the Studio MCP | `godot --headless` / Godot MCP + GUT | Remote Control / Unreal MCP | Unity MCP / `-executeMethod` |
| Code | remote schemas + gameplay scripts | Luau remotes, StyLua, Selene, luau-lsp | validated `@rpc` wrappers, gdlint | `UFUNCTION(Server, WithValidation)` | server RPCs, Roslyn |
| Publish | the upload jobs + the moderation gate | Open Cloud through the Studio MCP | `--export-release` → itch.io / Steam | RunUAT → Steam / Fab | Addressables → Steam |
| Runtime SDK | neutral JSON (moves, effects, sounds, UI) | `src/kit/` (Luau) | `addons/parallax/` | `UParallaxSubsystem` | `com.parallax.runtime` |

## Why Godot first

Godot's scenes and resources are plain text, just like Rojo's model files, so the kit can compile them offline and
check them in CI; Godot imports glTF natively, and the kit already exports glTF models and animation and OGG sound;
and `godot --headless` runs playtests with no editor daemon. Unreal Engine and Unity follow, behind the same MCP
server and the same gates.

## How to help

Each driver is its own piece of work with a clear input and a clear output. Ideas, prototypes and pull requests are
welcome - see [CONTRIBUTING.md](../CONTRIBUTING.md).
