# Parallax 3D Topology, Visual Craft & Multi-Engine Pipeline (v5.2 Handbook)

Parallax 3D v5.2 is a modular, MIT-safe 3D authoring, topology cleanup, metric UV unwrapping, skew-free PBR baking, smart material, dual-UV trim grounding, CPU SDF sculpting, visual craft QA, and multi-engine export pipeline for Blender 5.2+ LTS and Lune/Luau.

**Tier 0–1 CPU First Guarantee:** 100% of core Parallax 3D authoring, functional engineering kits, CPU SDF sculpting, topology audit/optimization, metric UV unwrapping, skew-free baking, Smart PBR v3 synthesis, Dual-UV trim grounding, Craft Audit v2, 5-pass Visual Critic strips, LOD/collision generation, and multi-engine export runs locally on standard CPU-only PCs (integrated graphics, 8 GB RAM) with **zero mandatory GPU or cloud dependencies**. Heavy 4K GPU bakes or multi-view AI texture projection can optionally offload to Google Colab via MCP.

---

## 1. CLI Front Door (`lune run kit ...`)

Every CLI command emits Parallax's machine-readable JSON contract (`{"schema": 1, "status": "pass"|"fail", "summary": ..., "next_action": ...}`), writes a `.verify/<cmd>.json` verdict, and supports `--help`.

### 3D-First Creative Direction (`design maquette`)
```bash
lune run kit design maquette <Piece> [--spec <json>] [--backend cpu|colab|trellis2]
```
Builds a 3D blockout maquette locally on CPU (or optional Colab/TRELLIS.2 backend), renders 5 canonical orthographic/3-quarter silhouette views, decomposes the part graph (`kit/tools/design_decompose.py`), runs 32px readability/silhouette review, and emits a starter `rbx.Asset` build script.

### Topology Audit, Craft QA, Visual Critic, Optimization & Benchmarks (`topo`)
```bash
# Audit every mesh in a .blend (quad rate, n-gons, slivers, star poles, flat waste, sharp/seam sync)
lune run kit topo audit <file.blend> [--unit-scale studs|meters|cm|mm|auto] [--profile hardsurface|organic] [--json <out.json>]

# Craft Audit v2: 5 Anti-AI visual craft pillars + UV aspect distortion, wear restraint, trim grounding & 60/30/10 rest balance
lune run kit topo craft <file.blend> [--unit-scale studs|meters] [--profile hardsurface|organic|hybrid] [--json <out.json>]

# 5-Pass CPU Visual Critic diagnostic strip (Clay Wireframe | UV Checker Grid | Base Albedo | Roughness | AgX Beauty)
lune run kit topo critic <file.blend> --out <strip.png> [--res 384] [--samples 16] [--title "..."]

# Hard-surface or organic retopology + planar hole rings + assembly segment harmony
lune run kit topo optimize <file.blend> [--mode hard|organic|auto] [--holes] [--harmony] [--target-tris <N>] [--out <file.blend>]

# Run the 5-asset benchmark suite (cad_machined_bracket, electronics_mini_pcb, curved_armor_shell, organic_symmetric_bust, rigged_deform_limb)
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
lune run kit make <name> "<object>" [--tier prop|complex|hero] [--engine roblox|godot4|unreal5|unity|all] [--no-gen] [--diagnostic]
```
Pipeline stage wiring inside `kit/tools/make.py` (with full backward compatibility and strict `r.mod()` coverage accounting):
- **`stage_candidates` (Tier 0–1 offline CPU `--no-gen` fallback)**: synthesizes a multi-part parametric asset via `build_local_make_asset(...)` with Smart PBR v3 restrained factory-used defaults (`wear=0.28, grime=0.22`) and `uv_autoseam.enforce_metric_uv_scale` metric UV locking on every generated part.
- **`stage_fit`**: runs `retopo_hardsurface` + `topo_holes` + `topo_harmony` (hard-surface) or `retopo_organic` (organic), with clean fallback to legacy `make_clean.py`.
- **`stage_surface`**: wires `uv_autoseam` (sharp/seam sync + metric UV scale lock) and `bake_cage` v2 / Smart PBR v3 surface baking options.
- **`stage_look`**: tracks `topo_audit`, Craft Audit v2 (`craft_audit.json` & `r.facts["v4_look"]["craft_audit"]` including `uv_distortion`, `trim_grounding`, and `detail_rest_balance` diagnostics), optional 5-pass `diagnostic_strip.png` emission (`emit_diagnostic=True` / `--diagnostic`), `lod_chain`, `collision_build`, `game_fidelity`, and `--engine` multi-engine export.

### Optional Google Colab MCP GPU Offload (`colab`)
```bash
# Check Tier 0-1 CPU readiness and optional Colab MCP configuration
lune run kit colab status

# Package validated inputs + SHA-256 manifest.json into a job zip
lune run kit colab bundle <task_kind> --in <file1> [<file2> ...] --out <job.zip>

# Safely unpack and SHA-256-verify a Colab worker result zip (zip-slip, symlink & size guarded)
lune run kit colab ingest <result.zip> --job-id <id> --dest <dir>

# Opt-in 2K-4K Cycles GPU bake (auto-falls back to Tier 0-1 local CPU when Colab MCP is unconfigured)
lune run kit colab bake4k <file.blend> --out <dir> [--res 2048] [--samples 64] [--local-fallback]

# Opt-in multi-view conditioning + PBR texture back-projection (auto-falls back to offline local CPU!)
lune run kit colab project-pbr <file.blend> --views-dir <dir> --out <dir> [--prompt "..."] [--res 512] [--local-fallback]
```
Supported offloadable GPU tasks: `trellis2_maquette`, `multiview_paint`, `cycles_gpu_bake`, `perceptual_score`, `cycles_4k_bake`, and `multiview_pbr_project`. See [`docs/COLAB_GPU.md`](COLAB_GPU.md) for setup, fallback behavior, and archive security guarantees.

---

## 2. `rbx.Asset` Authoring API (`kit/blender/rbx_v4_api.py`)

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

## 3. Functional Engineering Kits, Blueprint Grammar & Kitbash Library

### 4 Functional Engineering Sub-Assembly Kits (`kit/blender/rbx_functional_kits.py`)
Eliminates invented primitive greebles on complex optical, tactical, and aerospace assets with 100%-quad, sharp/seam-synced, metric-UV sub-assemblies following the 60/30/10 visual rest hierarchy:

1. **`build_optical_lens_assembly(...)`**: stepped CNC bayonet mount ring, focus distance barrel, fine straight-flute knurled focus ring, coin-edge aperture ring, front filter thread bezel, deep matte-black baffled optical cavity (`optical_baffle`), overlapping 7-blade metal aperture iris, and convex spherical-cap front meniscus glass element (`ar_optical_glass`, zero fan hubs).
2. **`build_camera_top_controls(...)`**: brightline optical viewfinder (recessed bezel + dark prism interior + flush curved glass), rangefinder optical windows, true U-channel accessory hot-shoe with insulated brass sync contact, 20 mm coin-edge shutter speed dial, ergonomic film-advance thumb lever + brass soft-release button, angled rewind crank knob, and dual machined strap lugs.
3. **`build_tactical_helmet_kit(...)`**: seamless high-cut O-grid domed ballistic shell with ear arches, swept occipital nape, and continuous rim gasket; flush brow-hugging 3-hole CNC dovetail NVG shroud with counterbored screws; curved side accessory rails with recessed channels; tucked acoustic comms earcups + wire suspension arms + flexible boom mic; smoked wrap-around ballistic visor with rubber brow seal + contoured breathable mandible guard; and curved occipital counterweight/strobe battery pack.
4. **`build_uav_aerospace_kit(...)`**: lofted airfoil composite monocoque fuselage with chamfered avionics cowl, GPS disc, cooling vents, and snap-in rear battery; 4 tapered hex carbon arms on CNC folding hinge knuckles with detent pins; 4 open-bell brushless outrunner motors with recessed copper stator rings, prop-nut spinners, and twisted airfoil 2-blade propellers; true 3-axis CNC under-nose gimbal with rubber dampers carrying a scaled `build_optical_lens_assembly`; and swept carbon landing skids with rubber pads and navigation LED housings.

### 60/30/10 Visual Rest Blueprint Grammar (`kit/gen/blueprint_guide.py`)
Pure-Python + Blender-compatible proportion and visual-rest validator (`BLUEPRINT_RULES`) covering `camera`, `helmet`, `uav`, `industrial_prop`, and `bust` archetypes:
- **`validate_asset_proportions(objs_or_bboxes, archetype, unit_scale="meters")`**: checks real-world millimeter envelopes and primary silhouette aspect ratios.
- **`measure_detail_rest_ratio(objs)`**: verifies 60% quiet primary structural mass, 30% secondary functional sub-assemblies, and 10% tertiary mechanical hardware so assets avoid both over-greebled clutter and sterile emptiness.

### Parametric Mechanical Kitbash Library (`kit/blender/rbx_assembly.py`)
Seven reusable, 100%-quad, pre-unwrapped, `WeightedNormal(keep_sharp=True)` mechanical primitives with radius-matched adaptive segments and LOD0–LOD2 metadata:
1. `fastener(name, kind="hex"|"socket"|"torx"|"phillips", ...)`
2. `rail_segment(name, kind="picatinny"|"mlok"|"mounting", slots=5, ...)`
3. `vent_grille(name, width_mm=60.0, height_mm=30.0, louver_count=6, ...)`
4. `pipe_run(name, points, radius_mm=6.0, collar_positions=(0.5,), flange_ends=True, ...)`
5. `hinge_latch(name, width_mm=28.0, barrel_radius_mm=4.0, ...)`
6. `heatsink_fin_array(name, width_mm=50.0, depth_mm=35.0, height_mm=18.0, fin_count=8, ...)`
7. `connector_port(name, kind="usb_c"|"rj45"|"power_barrel"|"pin_header", pins=6, ...)`

---

## 4. Topology, Metric UVs, Dual-UV Trim v3, Smart PBR v3 & CPU SDF Sculpting

- **Hard-Surface Topology (`retopo_hardsurface.py`, `topo_holes.py` v2, `topo_harmony.py`, `rbx_detail_craft.py`)**: Occluded face culling, physical-radius cylinder segment stepping, coplanar quad-strip dissolution, squircle hole transition collars with 0 curved star poles, calibrated knurl bands (`diamond`, `straight_flute`, `coin_edge`), and assembly-wide family bevel/segment harmonization.
- **CPU SDF Sculptor (`kit/blender/sdf_sculpt.py`) & Organic Retopo (`retopo_organic.py`, `topo_deform.py`, `sculpt_planes.py`)**: Pure-NumPy vectorized SDF primitives (`sdf_ellipsoid`, `sdf_capsule`, `sdf_rounded_box`, `sdf_cone_frustum`, `sdf_torus`, `sdf_plane`), smooth CSG (`smin`, `smax_sub`, `smax_inter`, `sym_x`), and Dual Surface Nets watertight quad extraction (`extract_surface_nets_numpy`, `sdf_to_blender_object`, `build_anatomical_bust_sdf`) running in `< 2.5s` on CPU, flowing into `sculpt_planes.carve_planar_facets` -> `retopo_organic` (landmark-guided symmetric quad flow) and `topo_deform` (3-loop joint rings, `<= 4` influences, `0` leaks).
- **Metric UV Lock (`kit/blender/uv_autoseam.py`)**:
  - `cylindrical_metric_uv(obj, axis="Z", seam_angle_rad=pi)`: true cross-section arc-length cylindrical/rounded-wrap unwrapping with `u_span = perimeter / height`, eliminating 5:1–7:1 normalized wrap stretch on camera grips, lens barrels, and sleeves.
  - `enforce_metric_uv_scale(obj, texels_per_m=1024.0, unit_scale="meters")`: computes per-island area-weighted first fundamental form `G = mean(J^T J)` and applies symmetric `G^{1/2}` normalization so every UV island has 1:1 aspect ratio (`p90_stretch <= 1.25`) and consistent real-world texel density.
- **Dual-UV Trim v3 (`kit/blender/trim_atlas_baker.py` & `kit/blender/trim_pipeline.py`)**:
  - `trim_atlas_baker.py`: pure-NumPy 8-band 2K industrial PBR trim atlas (`< 2.5s` on CPU) emitting aligned `albedo`, `normal_gl`, `normal_dx`, `roughness`, `metalness`, `ao`, `orm`, `metallic_smoothness`, and `trim_sheet_spec.json`.
  - `trim_pipeline.py` v3 Dual-UV 3D Grounding: combines tiling `UV0` trim bands with a unique non-overlapping secondary `UV_Ground` channel (`build_uv1_grounding_layout`, `synthesize_grounding_mask_from_geometry`, `bake_trim_grounding_mask`, `setup_dual_uv_trim_material`) encoding 3D Ambient Occlusion, Edge Curvature, and World-Z Gravity Grime so modular trim meshes read as physically grounded objects rather than repeating wallpaper.
- **Skew-Free Multi-Channel Baking (`bake_cage.py` v2)**: Hybrid planar-interior perpendicular raycast composited with a watertight averaged cage (`bake_skew_free_normal`), 7 synchronized channels (`normal`, `bent_normal`, `ao`, `curvature`, `height`, `thickness`, `material_id`), and high-poly micro-array-to-proxy transfer (`bake_micro_array_to_proxy`).
- **Smart PBR v3 Studio Materials (`kit/blender/pbr_smart_materials.py`)**: Pure-NumPy CPU-fast (`< 0.5s` at 1024px) material synthesis with restrained factory-used defaults (`wear=0.28..0.30, grime=0.22..0.25`), 3-layer paint wear (Topcoat -> Narrow Primer Halo -> Exposed Bare Metal), razor-sharp **edge-only Voronoi + fine-noise thresholded chipping** (eliminating mid-panel camo bleed), anisotropic UV/radial/triplanar brushed metal, RNM detail stamps, technical stencils, matte `apply_optical_baffle_material`, and **16 curated MIT-safe studio presets**:
  - Metals & Coatings: `anodized_gunmetal`, `brushed_titanium`, `hammered_brass`, `forged_steel`, `satin_chrome`, `matte_anodized_black`, `painted_armor_olive`, `baked_enamel_cream`
  - Polymers, Organics & Stone: `tactical_polymer`, `worn_leather`, `vulcanite_leatherette`, `varnished_walnut`, `honed_dark_basalt`
  - Electronics & Optics: `pcb_soldermask`, `optical_glass`, `ar_optical_glass`

---

## 5. Visual Craft QA: Craft Audit v2 & 5-Pass Visual Critic

### Craft Audit v2 (`kit/blender/craft_audit.py` & `lune run kit topo craft`)
Measures both the 5 core Anti-AI visual craft pillars (`wireframe_rhythm`, `bevel_hierarchy`, `junction_craft`, `surface_storytelling`, `silhouette_massing`) and 4 strict v2 defect diagnostics:
- **`uv_distortion`**: checks face-area-weighted UV aspect stretch (`<= 1.45x` target) and stretched area share.
- **`wear_restraint`**: flags mid-panel wear bleed and wide primer halos so paint wear stays tight to convex ridges.
- **`trim_grounding`**: verifies trim-sheet meshes carry secondary `UV_Ground` + baked AO/grime or vertex AO grounding.
- **`detail_rest_balance`**: evaluates 60/30/10 quiet primary rest zones vs secondary structure and tertiary hardware.

Returns a composite `craft_score` (0..100), honest letter `grade` (`A+..F`), `pillars`, `diagnostics`, `anti_ai_tells`, and `actionable_fixes`.

### 5-Pass Visual Critic (`kit/blender/visual_critic.py` & `lune run kit topo critic`)
Renders a single horizontal 5-panel diagnostic strip on local Cycles CPU (zero PIL dependency, full scene/material restoration):
```text
1 CLAY WIRE | 2 UV CHECKER | 3 BASE ALBEDO | 4 ROUGHNESS | 5 AGX BEAUTY
```
Immediately exposes stretched UVs, flat plastic roughness, mid-panel wear bleed, ungrounded trim repetition, and weak silhouettes before export.

---

## 6. Multi-Engine Export Profiles (`kit/core/export_profiles.py` & `kit/engines/`)

| Engine | Unit Scale (`mm/unit`) | Up / Forward | Normal Y | Channel Packing | Collision Naming | Format |
| --- | --- | --- | --- | --- | --- | --- |
| **Roblox Studio** (`roblox`) | Studs (`280.0`) | `+Y` / `-Z` | `+Y` (OpenGL) | Separate SurfaceAppearance maps | `<Name>_Col_01` | `.fbx` / `.glb` |
| **Godot 4** (`godot4`) | Meters (`1000.0`) | `+Y` / `-Z` | `+Y` (OpenGL) | ORM (`R=AO, G=Rough, B=Metal`) | `<Name>-col` | `.glb` + `.tres` + `.tscn` |
| **Unreal Engine 5** (`unreal5`) | Centimeters (`10.0`) | `+Z` / `+X` | `-Y` (DirectX) | ORM (`R=AO, G=Rough, B=Metal`) | `UCX_<Name>_01` | `.fbx` + manifest + `_import_ue5.py` |
| **Unity URP/HDRP** (`unity`) | Meters (`1000.0`) | `+Y` / `+Z` | `+Y` (OpenGL) | `MetallicSmoothness` (`R=Metal, A=1-Rough`) | `<Name>_Col_01` | `.fbx` + `.mat` + `.prefab` + `.meta` |

---

## 7. QA & Regression Verification

- **Fast Pure-Python QA Hook (`kit/cmd/qa.luau`)**: `3d_v4_suite` runs pure-Python profile, Colab bridge security, unit-scale, and retopo/bake math checks inside `lune run kit selftest --lane 3d` (under 0.5s, cached by `.verify/selftest_cache.json`, skipped when `--fast` is passed).
- **CLI & Integration Suite (`kit/test/python/test_cli_v4.py`)**: Tests `topo_cli.py` (`audit`, `optimize`, `craft`, `critic`, `stress`), `export3d_cli.py`, `colab_cli.py`, `make.py` local CPU & v5 stage wiring, Blender 5.2 synthetic `.blend` round-trips, and real `lune run kit ...` invocations.
- **Blender 5.2 Conventions**: Never use removed `mesh.use_auto_smooth` (use `edge.smooth = False` + `WEIGHTED_NORMAL(keep_sharp=True)`); always re-fetch `mesh.uv_layers.active` after Edit Mode; set `BevelModifier.use_clamp_overlap = True`.
