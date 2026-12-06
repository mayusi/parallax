# Parallax Starter Worlds

Three MIT-licensed, turnkey world blueprints showcasing the Parallax v3.2 world pipeline end to end: data-driven style packs, terraced terrain stamping, Sitte turbine towns, R6+R15 verified stairs and ramps, compiled Roblox `Future` / `Realistic` lighting with `DepthOfField` and `lightingZones`, automatic shadow-light budgeting, and per-cell HLOD baking.

## Included Worlds

| Blueprint | Style Pack | Setting & Architecture | Lighting & Atmosphere | Traversal & Interiors | HLOD Budget |
|---|---|---|---|---|---|
| [`HarborKeep.json`](HarborKeep.json) | `medieval_stone` | River-carved hillside plateau, retaining walls, harbor quay, and Sitte turbine market town (`rooms`, `yards`, `market`, `lamps`, `terrace`) | `golden` preset + `dof` + `MarketSquare` / `HarborQuay` `lightingZones`, `shadows.most = 6` | Quay stone staircase, town streets & alleys, partitioned house rooms, custom house | `256` stud cells, `<= 1800` tris/cell, `384` stud swap |
| [`KyotoShrine.json`](KyotoShrine.json) | `japanese_timber` | Three-tier terraced mountain sanctuary with Torii gate, mid-level tea house, and two-storey main shrine | Misty dawn `overcast` + custom `atmosphere` + `dof` + `CedarGate` / `SanctuaryHeights` `lightingZones`, `shadows.most = 4` | Stamped stone staircases, playable `21.8°` `WedgePart` stone ramp (`<= 38°`), furnished shrine & partitioned tea-house interiors | `256` stud cells, `<= 1600` tris/cell, `350` stud swap |
| [`NeonDistrict.json`](NeonDistrict.json) | `cyberpunk_concrete` | Multi-level vertical plaza and elevated skywalk arena framed by four brutalist concrete towers with neon signage | `neon_night` (`LightingStyle = Realistic`) + `dof` + `CyanArcade` / `MagentaConcourse` / `SkywalkOverlook` `lightingZones`, `shadows.most = 6` | Wide R6/R15 footpaths (`14` studs), dual staircases, and a `26.6°` `WedgePart` skywalk ramp | `256` stud cells, `<= 1800` tris/cell, `400` stud swap |

## Prerequisites

From the repository root:

```powershell
rokit install
wally install
```

Ensure `lune`, `rojo`, and Python 3.11+ (with `numpy` and `pytest`) are on your `PATH`. Blender is only needed if you want offline eye-level renders via `world look`.

## Build, Preview, Audit, and Open in Roblox Studio

Parallax pipeline CLI subcommands check for an active world session before running. Start one first:

```powershell
lune run parallax start world --prompt "inspect and preview starter worlds" --game none
```

### 1. Audit R6 & R15 Traversal and Performance Budgets

Compile any blueprint and run triangle-exact `WedgePart` raycasts, 3D R6 + R15 capsule sweeps (stairs, ramps, doorways), and per-cell Roblox instance/shadow/light budget checks:

```powershell
lune run kit world nav examples/worlds/HarborKeep.json
lune run kit world nav examples/worlds/KyotoShrine.json
lune run kit world nav examples/worlds/NeonDistrict.json
```

For full jump-arc reachability and top-down check maps:

```powershell
lune run kit world check examples/worlds/HarborKeep.json
```

### 2. Bake Per-Cell HLOD Proxies and PBR Skyline Atlases

Generate merged per-cell HLOD proxy meshes (`<= 2000` tris/cell, `<= 2048` studs/axis) plus shared color, normal, and roughness skyline atlases:

```powershell
lune run kit world hlod examples/worlds/HarborKeep.json --out build/worlds/hlod/HarborKeep
lune run kit world hlod examples/worlds/KyotoShrine.json --out build/worlds/hlod/KyotoShrine
lune run kit world hlod examples/worlds/NeonDistrict.json --out build/worlds/hlod/NeonDistrict
```

### 3. Build Modular Style-Pack Kits and PBR Trim Sheets

Inspect or build the 2-sheet PBR trim maps and modular architectural pieces referenced by any starter world's `style`:

```powershell
lune run kit world arch list
lune run kit world arch build medieval_stone
lune run kit world arch trims japanese_timber
```

### 4. Preview Offline Renders (Optional, Requires Blender)

Render eye-level station sheets lit by each blueprint's compiled lighting and atmosphere:

```powershell
lune run kit world look examples/worlds/KyotoShrine.json
```

### 5. Build a `.rbxlx` Scratch Place and Open in Roblox Studio

Compile a starter world with its `Lighting`, `Atmosphere`, `DepthOfField`, `Clouds`, and `KitEnvironment` metadata into a standalone Roblox Studio place via `rojo build`:

```powershell
lune run kit world studio examples/worlds/HarborKeep.json
lune run kit world studio examples/worlds/KyotoShrine.json
lune run kit world studio examples/worlds/NeonDistrict.json
```

This writes `build/worlds/studio/<Name>/KitWorldScratch_<Name>.rbxlx`. Double-click the `.rbxlx` file (or open it from **File -> Open from File...** in Roblox Studio) to walk the world in Play Solo or inspect it in Edit Mode. To apply runtime terrain and lighting zones inside Edit Mode, run:

```luau
require(game.ReplicatedStorage.kit.Environment).applyAll()
```

To copy a starter world into your own game project for editing, copy any JSON file into `assets/worlds/<YourWorld>.json` and run `lune run kit world` to emit it into `src/world/`.

## Automated Verification

Run the Luau and Python starter-world verification suites directly (no session required):

```powershell
lune run kit/test/run --spec kit/test/spec/starter_worlds.spec.luau
python -m pytest -v kit/test/python/test_starter_worlds.py
```

These tests verify:
- Zero `World.compile` errors across all 3 blueprints
- Valid `StylePack` loading (`medieval_stone`, `japanese_timber`, `cyberpunk_concrete`)
- Valid `LightingCompiler`, `ZoneMood`, `extras.hlod`, `extras.stampSpec`, `RojoEmitter`, and `MeshPartEmitter` outputs
- Live `rojo build` -> `.rbxlx` generation and `@lune/roblox` place deserialization
- Passing `nav_audit` (R6 + R15 capsule sweeps and per-cell perf budgets) and `hlod_baker` (`<= 2000` tris/cell, `<= 2048` studs/axis) on compiled world output
