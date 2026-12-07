# 06 — World 3D Model Pipeline (`kit/world/prop3d/`)

**Core Architecture:**
- **The World Building pipeline owns the world experience:** direction, measured references, stream-carved / SDF-stamped terrain, towns & architecture layout, interior/street dressing, compiled `Lighting` + `LightingZones`, R6+R15 traversal, per-cell perf budgets, HLOD, eye-level Cycles renders (`world look`), and Roblox Studio proof (`world studio`).
- **The copied Parallax 3D Model Engine (`kit/world/prop3d/`) owns EVERY custom 3D model placed inside a world:** hero vehicles, furniture, consoles, vitrines, statues, machines, doors, pillars, street fixtures, weapons/trophies, and set-dressing props.
- **Zero interference:** `kit/world/prop3d/` is a completely self-contained copy inside the World lane. Never edit or disturb the standalone 3D lane (`kit/blender/`, `kit/gen/`, `kit/tools/`, `kit/vision/`, `kit/refs/`, `kit/skills/parallax-3d/`).

---

## 1. Hard Quality Rules (World + 3D Together)

1. **No naive world-side one-shot AI meshes:** Never drop a raw AI-generated `.glb` straight into a world blueprint without cleaning, pure-quad retopology, PBR baking, and visual lookdev inspection.
2. **No primitive box stand-ins for hero props:** Never build hero vehicles, furniture, consoles, statues, or centerpieces out of stacked `Part`/`WedgePart` blocks. Craft them through `kit world prop`.
3. **Every custom 3D asset passes its own look sheet BEFORE entering the world:** Run `lune run kit world prop look <Name> sheet` (6 panels: Owner HDRI, Roblox Day, Roblox Night, Clay, Wireframe, Texel Checker) and inspect the rendered PNG before calling `world prop publish <Name>`.
4. **Stud <-> mm scale contract:** Roblox worlds run at **1 stud = 0.28 m (280 mm)**. `rbx.Asset` authors natively in studs (Y up, `-Z` front, `+X` right). `world prop publish` preserves your authored stud scale by default (or pass `--height <studs>` only when normalizing an external scan/sculpt).

---

## 2. Craft-Stack Decision Matrix

Choose the exact `kit/world/prop3d/` craft route that matches each world asset's physical construction:

| Asset Class | Examples | Primary Craft Stack | CLI Path |
|---|---|---|---|
| **Machined / Architectural / Vehicles / Tech / Furniture** | Vehicles, computer consoles, display vitrines, workbenches, streetlamps, iron gates, turrets, ornate doors | **Copied `rbx.Asset` + `a.cad(...)` (`build123d`)** + bevels, `a.stamp(...)` vents/bolts/rivets, `rbx.real`/`rbx.finish`/`rbx.look`, `rbx.layer(...)` wear/dust/grime, `rbx_optimize` | `world prop new <Name> --route cad` -> `build` -> `optimize` -> `look sheet` -> `publish` |
| **Organic / Sculpted / Statues / Armor / Creatures** | Statues, fossil skeletons, display suits, foliage trunks, gargoyles, soft drapes | **Multi-engine synth (`TRELLIS.2` / `Hunyuan3D-2` / `PartCrafter`)** -> `make_clean` -> **Instant Meshes / QuadriFlow pure-quad retopo + 4-map PBR bake** -> optional FLUX.2 `sharpen` -> wrap in `rbx.Asset` (`--rbx-wrap`) for plinths/frames/wear | `world prop make <Name> --route organic --quads 7000 --rbx-wrap` -> `look` -> `publish` |
| **Hybrid Hero Props** | Trophy statue on machined brass pedestal, armored vehicle with sculpted canopy, neon sign on riveted frame | **Both combined inside one `build_<Name>.py`:** `a.import_mesh(retopo_glb, high=high_glb)` + `a.cad(...)` / `a.box` / `a.stamp` + unified PBR bake & wear | `world prop new <Name> --route hybrid --tier hero` -> `build` -> `optimize` -> `look sheet` -> `publish` |
| **Natural Rocks, Boulders & Cliffs** | Cave walls, canyon cliffs, river boulders, talus piles | **CC0 Poly Haven 2K Photogrammetry (`rockpack`)** or local COLMAP `world scan` | `lune run kit world rockpack --only ...` |

---

## 3. End-to-End World Prop Workflow

### Step A — Audit the World's 3D Asset Manifest
Inspect every 3D mesh referenced by your world blueprint and scaffold `<World>.props.json`:
```powershell
lune run kit world prop manifest <World> --init
```
Every asset is classified as:
- `prop3d_rbx` — built & published via copied `rbx.Asset` (target standard)
- `prop3d_retopo` — built via `world prop make` clean + quad retopo + QA
- `photogrammetry_scan` — CC0 `rockpack` / COLMAP scan (natural rocks/cliffs)
- `legacy_unverified` / `missing` — craft or upgrade via `world prop new`

### Step B — Scaffold & Craft with `rbx.Asset`
```powershell
lune run kit world prop new <Name> --world <World> --tier hero --route cad
```
This creates `assets/worlds/props/<Name>/build_<Name>.py` (importing `kit/world/prop3d/builder/rbx.py`) and `<Name>.brief.md`.

Iterate fast on silhouette & proportions before baking textures:
```powershell
lune run kit world prop build <Name> --geo
lune run kit world prop build <Name> --geo --only Chassis
```
Run the full PBR bake & export:
```powershell
lune run kit world prop build <Name>
```
For `tier=hero` (`stage="master"`), run high-to-low game optimization (`rbx_optimize`: Roblox 20k tri cap, 1024 baked maps, deviation + game-fidelity gate):
```powershell
lune run kit world prop optimize <Name>
```

### Step C — Inspect the Presentation Look Sheet (Mandatory)
```powershell
lune run kit world prop look <Name> sheet
lune run kit world prop look <Name> closeup --part Chassis --view three-quarter
lune run kit world prop look <Name> lookdev
```
Open the generated PNG (`build/worldprops/renders/<Name>_sheet.png`) and inspect all 6 panels:
1. **Owner HDRI** — overall materials and silhouette
2. **Roblox Day** — calibrated Studio midday lighting
3. **Roblox Night** — calibrated Studio night/moon lighting
4. **Clay** — pure 18% grey form check (catch pinching, lumpy faces, weak bevels)
5. **Wireframe** — triangle density and distribution
6. **Texel Checker** — even UV squares with zero stretching

### Step D — Publish into the World Mesh Registry
```powershell
lune run kit world prop publish <Name>
```
`world_bridge.py` reads `build/worldprops/models/<Name>[_game].manifest.json`, exports bottom-center-aligned FBX + `.mesh.json` for every group (undoing and cleanly re-applying Roblox's 180-deg upload turn), copies all 5 PBR maps (`color`, `normal`, `roughness`, `metallic`, `emissive`), and registers parent + pieces in `build/worldmeshes/meshes.json` with full `"prop3d": {"source": "rbx_asset", ...}` provenance.

### Step E — Place in World Blueprint & Verify at World Scale
Place in `assets/worlds/<World>.json`:
```json
{ "mesh": { "mesh": "<Name>", "pos": [0, 0, 0], "rot": [0, 45, 0], "collide": true } }
```
Then run the World lane's gates as usual:
1. `lune run kit world check <World>` (verifies traversal + reports `stats.prop3d_audit`)
2. `lune run kit world nav <World>` (triangle-exact LOS, R6+R15 capsule sweeps, per-cell `tris <= 150k` / `draw_calls <= 250`)
3. `lune run kit world look <World>` (1920x1080 Cycles GPU eye-level renders beside references)
4. `lune run kit world studio <World>` (compiled Roblox Lighting + native `MeshPart` + `SurfaceAppearance` Studio proof)
