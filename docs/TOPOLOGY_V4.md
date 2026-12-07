# Parallax 3D Topology & Multi-Engine Pipeline (v4.1 Handbook)

Parallax 3D v4.1 is a modular, MIT-safe 3D authoring, topology cleanup, skew-free PBR baking, smart material, and multi-engine export pipeline for Blender 5.2+ and Lune/Luau.

**Tier 0–1 CPU First Guarantee:** 100% of core Parallax 3D authoring, topology audit/optimization, UV unwrapping, skew-free baking, smart PBR synthesis, LOD/collision generation, and multi-engine export runs locally on standard CPU-only PCs (integrated graphics, 8 GB RAM) with **zero mandatory GPU or cloud dependencies**. Heavy generative or 4K GPU workloads can optionally offload to Google Colab via MCP.

---

## 1. CLI Front Door (`lune run kit ...`)

Every CLI command emits Parallax's machine-readable JSON contract (`{"schema": 1, "status": "pass"|"fail", "summary": ..., "next_action": ...}`), writes a `.verify/<cmd>.json` verdict, and supports `--help`.

### 3D-First Creative Direction (`design maquette`)
```bash
lune run kit design maquette <Piece> [--spec <json>] [--backend cpu|colab|trellis2]
```
Builds a 3D blockout maquette locally on CPU (or optional Colab/TRELLIS.2 backend), renders 5 canonical orthographic/3-quarter silhouette views, decomposes the part graph (`kit/tools/design_decompose.py`), runs 32px readability/silhouette review, and emits a starter `rbx.Asset` build script.

### Topology Audit, Optimization & Benchmarks (`topo`)
```bash
# Audit every mesh in a .blend (quad rate, n-gons, slivers, star poles, flat waste, sharp/seam sync)
lune run kit topo audit <file.blend> [--unit-scale studs|meters|cm|mm|auto] [--profile hardsurface|organic] [--json <out.json>]

# Hard-surface or organic retopology + planar hole rings + assembly segment harmony
lune run kit topo optimize <file.blend> [--mode hard|organic|auto] [--holes] [--harmony] [--target-tris <N>] [--out <file.blend>]

# Run the 5-asset v4 benchmark suite (cad_machined_bracket, electronics_mini_pcb, curved_armor_shell, organic_symmetric_bust, rigged_deform_limb)
lune run kit topo bench [--assets all|<asset1,asset2>] [--render-dir <dir>] [--json <out.json>]

# Run read-only multi-part assembly stress test & failure taxonomy
lune run kit topo stress <file.blend> [--unit-scale meters] [--out-dir <dir>] [--skip-parity]
```

### Multi-Engine Export (`export3d`)
```bash
lune run kit export3d <file.blend> --name <Asset> \
    --engine roblox|godot4|unreal5|unity|all \
    [--lods] [--collision] [--pbr-parity] [--unit-scale studs|meters] [--out <dir>]
```
Generates LOD chains (`lod_chain.py`), engine-named collision hulls (`collision_build.py`), optional CPU Cycles lit PBR parity (`game_fidelity.check_lit_pbr_parity`), and simultaneous multi-engine bundles (`kit/engines.emit_asset`).

### End-to-End Pipeline (`make`)
```bash
lune run kit make <name> "<object>" [--tier prop|complex|hero] [--engine roblox|godot4|unreal5|unity|all]
```
Stage v4 wiring inside `kit/tools/make.py` (with full backward compatibility and strict `r.mod()` coverage accounting):
- **`stage_fit`**: runs `retopo_hardsurface` + `topo_holes` + `topo_harmony` (hard-surface) or `retopo_organic` (organic), with clean fallback to legacy `make_clean.py`.
- **`stage_surface`**: wires `uv_autoseam` and `bake_cage` v2 skew-free hybrid baking options.
- **`stage_look`**: tracks `topo_audit`, `lod_chain`, `collision_build`, `game_fidelity`, and `--engine` multi-engine export.

### Optional Google Colab MCP GPU Offload (`colab`)
```bash
# Check Tier 0-1 CPU readiness and optional Colab MCP configuration
lune run kit colab status

# Package validated inputs + SHA-256 manifest.json into a job zip
lune run kit colab bundle <task_kind> --in <file1> [<file2> ...] --out <job.zip>

# Safely unpack and SHA-256-verify a Colab worker result zip (zip-slip, symlink & size guarded)
lune run kit colab ingest <result.zip> --job-id <id> --dest <dir>
```
Supported offloadable GPU tasks: `trellis2_maquette`, `multiview_paint`, `cycles_gpu_bake`, `perceptual_score`. To enable optional Colab MCP in your MCP client config:
```json
{
  "mcpServers": {
    "colab-mcp": {
      "command": "uvx",
      "args": ["git+https://github.com/googlecolab/colab-mcp"]
    }
  }
}
```
If Colab MCP is unconfigured or offline, Parallax automatically falls back to local CPU execution.

---

## 2. `rbx.Asset` v4 Authoring API (`kit/blender/rbx_v4_api.py`)

`V4AuthoringMixin` is mixed directly into `rbx.Asset`, registering created meshes into the asset's collection, material lifecycle, and export pipeline:

| Method | Underlying Module | Purpose |
| --- | --- | --- |
| `a.patch_loft(...)` | `rbx_subd_kit` | 100%-quad multi-section lofted shells |
| `a.panel_on_shell(...)` | `rbx_subd_kit` | Compound-curved armor/casing panel offset from a guide shell |
| `a.tapered_ribbon(...)` | `rbx_subd_kit` | Variable-width quad ribbon / strap / trim strip |
| `a.holding_loops(...)` | `rbx_subd_kit` | Crisp bevel/SubD support edge loops around sharp borders |
| `a.boolean_clean(...)` | `topo_boolean` | Clean quad-preserving boolean junction cleanup |
| `a.retopo_holes(...)` | `topo_holes` | Concentric quad support rings & squircle collars around planar holes |
| `a.auto_seams(...)` | `uv_autoseam` | Visibility/AO/curvature-guided Dijkstra UV seam placement & unwrap |
| `a.trim_snap(...)` | `trim_pipeline` | Snap UV islands onto calibrated trim-sheet bands |
| `a.make_lods(...)` | `lod_chain` | Screen-space-error-locked `LOD0`–`LOD3` chain preserving seams & symmetry |
| `a.make_collision(...)` | `collision_build` | Primitive-first + convex hull decomposition with engine naming |
| `a.atlas_consolidate(...)` | `atlas_consolidate` | Shared-instance deduplication & draw-call atlas clustering |
| `a.audit_topology(...)` | `topo_audit` | Gate check: quads, n-gons, slivers, star poles, flat waste, seam sync |
| `a.check_pbr_parity(...)` | `game_fidelity` | Studio Cycles SSIM & CIE76 Delta-E master-vs-game parity check |
| `a.kitbash(kind, ...)` | `rbx_assembly` | Parametric precision-machined mechanical detail placement |

---

## 3. Parametric Mechanical Kitbash Library (`kit/blender/rbx_assembly.py`)

Seven reusable, 100%-quad, pre-unwrapped, `WeightedNormal(keep_sharp=True)` mechanical primitives with radius-matched adaptive segments and LOD0–LOD2 metadata:

1. `fastener(name, kind="hex"|"socket"|"torx"|"phillips", ...)`
2. `rail_segment(name, kind="picatinny"|"mlok"|"mounting", slots=5, ...)`
3. `vent_grille(name, width_mm=60.0, height_mm=30.0, louver_count=6, ...)`
4. `pipe_run(name, points, radius_mm=6.0, collar_positions=(0.5,), flange_ends=True, ...)`
5. `hinge_latch(name, width_mm=28.0, barrel_radius_mm=4.0, ...)`
6. `heatsink_fin_array(name, width_mm=50.0, depth_mm=35.0, height_mm=18.0, fin_count=8, ...)`
7. `connector_port(name, kind="usb_c"|"rj45"|"power_barrel"|"pin_header", pins=6, ...)`

---

## 4. Topology, Baking & Smart PBR Stack

- **Hard-Surface Topology (`retopo_hardsurface.py`, `topo_holes.py` v2, `topo_harmony.py`)**: Occluded face culling, physical-radius cylinder segment stepping, coplanar quad-strip dissolution, squircle hole transition collars with 0 curved star poles, and assembly-wide family bevel/segment harmonization.
- **Organic & Rigged Topology (`retopo_organic.py` v2, `topo_deform.py`)**: Landmark & feature-curve guided symmetric quad retopology (`align_loops_to_landmarks`) plus 3-loop joint rings and weight audits (`<= 4` influences, `0` leaks) verified across multi-pose deformations.
- **Skew-Free Multi-Channel Baking (`bake_cage.py` v2)**: Hybrid planar-interior perpendicular raycast composited with a watertight averaged cage (`bake_skew_free_normal`), 7 synchronized channels (`normal`, `bent_normal`, `ao`, `curvature`, `height`, `thickness`, `material_id`), and high-poly micro-array-to-proxy transfer (`bake_micro_array_to_proxy`).
- **Procedural Smart PBR Materials (`pbr_smart_materials.py`)**: Pure-NumPy CPU-fast (`< 0.5s` at 1024px) wear masks from convex curvature + multi-octave noise, cavity grime/upward dust masks from AO + bent normals, 10 curated MIT-safe production presets (`anodized_gunmetal`, `brushed_titanium`, `hammered_brass`, `forged_steel`, `tactical_polymer`, `worn_leather`, `varnished_walnut`, `painted_armor_olive`, `pcb_soldermask`, `optical_glass`), multi-ID atlas composition, and live Blender Principled BSDF graphs.

---

## 5. Multi-Engine Export Profiles (`kit/core/export_profiles.py` & `kit/engines/`)

| Engine | Unit Scale (`mm/unit`) | Up / Forward | Normal Y | Channel Packing | Collision Naming | Format |
| --- | --- | --- | --- | --- | --- | --- |
| **Roblox Studio** (`roblox`) | Studs (`280.0`) | `+Y` / `-Z` | `+Y` (OpenGL) | Separate SurfaceAppearance maps | `<Name>_Col_01` | `.fbx` / `.glb` |
| **Godot 4** (`godot4`) | Meters (`1000.0`) | `+Y` / `-Z` | `+Y` (OpenGL) | ORM (`R=AO, G=Rough, B=Metal`) | `<Name>-col` | `.glb` + `.tres` + `.tscn` |
| **Unreal Engine 5** (`unreal5`) | Centimeters (`10.0`) | `+Z` / `+X` | `-Y` (DirectX) | ORM (`R=AO, G=Rough, B=Metal`) | `UCX_<Name>_01` | `.fbx` + manifest + `_import_ue5.py` |
| **Unity URP/HDRP** (`unity`) | Meters (`1000.0`) | `+Y` / `+Z` | `+Y` (OpenGL) | `MetallicSmoothness` (`R=Metal, A=1-Rough`) | `<Name>_Col_01` | `.fbx` + `.mat` + `.prefab` + `.meta` |

---

## 6. QA & Regression Verification

- **Fast Pure-Python QA Hook (`kit/cmd/qa.luau`)**: `3d_v4_suite` runs pure-Python v4 profile, Colab bridge security, unit-scale, and retopo/bake math checks inside `lune run kit selftest --lane 3d` (under 0.5s, cached by `.verify/selftest_cache.json`, skipped when `--fast` is passed).
- **CLI & Integration Suite (`kit/test/python/test_cli_v4.py`)**: Tests `topo_cli.py`, `export3d_cli.py`, `colab_cli.py`, `make.py` v4 stage wiring, Blender 5.2 synthetic `.blend` audit/optimize/export round-trips, and real `lune run kit ...` invocations.
- **Blender 5.2 Conventions**: Never use removed `mesh.use_auto_smooth` (use `edge.smooth = False` + `WEIGHTED_NORMAL(keep_sharp=True)`); always re-fetch `mesh.uv_layers.active` after Edit Mode; set `BevelModifier.use_clamp_overlap = True`.
