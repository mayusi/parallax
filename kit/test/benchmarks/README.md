# Parallax 3D Topology Benchmark Regression Suite (Phase 6.4)

A permanent, 100% MIT-safe, procedural **5-asset 3D benchmark regression suite** designed to run cleanly on **Tier 0–1 CPU PCs** (integrated graphics, 8 GB RAM, zero cloud or dGPU requirements) inside headless **Blender 5.2+**.

---

## Quick Start (Tier 0–1 CPU)

### Option A — Direct Headless Blender 5.2
```powershell
& "C:\Program Files\Blender Foundation\Blender 5.2\blender.exe" `
  --background --factory-startup --python-exit-code 2 `
  --python kit/test/benchmarks/bench_3d_suite.py -- `
  --json build/bench/metrics.json `
  --render-dir build/bench
```

### Option B — System Python Auto-Launcher
```powershell
python kit/test/benchmarks/bench_3d_suite.py `
  --json build/bench/metrics.json `
  --render-dir build/bench
```

### Useful Flags
- `--json <path.json>`: writes structured JSON metrics, module availability map, and regression verdict.
- `--render-dir <dir>`: renders Workbench wireframe-over-clay + shaded views for every asset and composites `<dir>/benchmark_5asset_sheet.png` (zero PIL dependency inside Blender).
- `--assets <csv|all>`: run a subset, e.g. `--assets cad_machined_bracket,rigged_deform_limb`.
- `--unit-scale <studs|meters|cm|mm>`: physical unit scale passed to v3.2+ modules (default: `studs` = 280 mm/unit).
- `--tile-res <px>`: per-tile render resolution for the contact sheet (default: `420`).
- `--parity`: enables optional Cycles lit PBR parity sampling when `game_fidelity.check_lit_pbr_parity` is present.
- `--keep-tiles`: preserves individual per-asset PNG tiles under `<render-dir>/_tiles/`.

### Running the Automated Test Suite
```powershell
python -m unittest kit/test/python/test_benchmark_suite.py -v
```

---

## The 5 Procedural Benchmark Assets

All 5 assets are built deterministically in `bmesh` / `bpy` with zero external files or proprietary references:

| # | Asset Key | Category | Procedural Geometry | Modules Exercised |
|---|---|---|---|---|
| 1 | `cad_machined_bracket` | Hard-surface + holes + bevels | Machined L-bracket (baseplate with 4 circular bores, vertical flange with 2 bores, gusset ribs, 64-seg cylindrical bosses) | `retopo_hardsurface`, `topo_holes`, `bake_cage`, `uv_autoseam`, `lod_chain`, `collision_build`, `topo_audit` |
| 2 | `electronics_mini_pcb` | Multi-part + holes + micro-LOD + instanced UVs | Compact PCB with 6 circular mounting holes, 24 identical micro-SMD chips, 10-fin heatsink, and 2 over-tessellated capacitors | `retopo_hardsurface`, `topo_holes`, `atlas_consolidate`, `lod_chain` (`build_micro_proxy`), `collision_build`, `topo_audit` |
| 3 | `curved_armor_shell` | SubD / compound-curved hard-surface | Compound-curved helmet/pauldron dome with twin projected overlapping armor panel seams | `rbx_subd_kit` (`patch_loft`, `panel_on_guide_shell`, `insert_holding_loops`), `retopo_hardsurface`, `uv_autoseam`, `lod_chain`, `collision_build`, `topo_audit` |
| 4 | `organic_symmetric_bust` | Organic retopo + symmetry + cage bake | 5,120-tri X-symmetric sculpted creature bust (cranium, brow, snout, cheekbones, swept crests, neck) | `retopo_organic`, `bake_cage` (`unwrap_and_pack` mirror-stack, `build_bake_cage`, CPU Cycles `bake_maps`), `uv_autoseam`, `lod_chain`, `game_fidelity`, `topo_audit` |
| 5 | `rigged_deform_limb` | Deformable topology + 120° bend test | 2-bone rigged tapered limb with 3-loop elbow/knee concentric quad joint ring and normalized linear skin weights | `topo_deform` (`build_deformable_limb_fixture`, `audit_deformation_zones`, `audit_object_skin_weights`, `test_bend_deformation`), `bake_cage`, `topo_audit` |

Newly added v3.2+ modules (`lod_chain`, `topo_deform`, `topo_holes`, `topo_boolean`, `cad_retopo`, `rbx_subd_kit`, `uv_autoseam`, `atlas_consolidate`, `collision_build`, `game_fidelity`) are discovered dynamically at runtime via resilient feature detection and recorded in `available_modules` and each asset's `modules_used` + `extra` telemetry.

---

## JSON Metrics & Regression Thresholds

Each asset entry in `report["assets"][<name>]` records:

| Key | Type | Meaning |
|---|---|---|
| `before_tris` | `int` | Source triangle count prior to optimization/retopo |
| `after_tris` | `int` | Output triangle count after pipeline execution |
| `tri_reduction_pct` | `float` | `100 * (before_tris - after_tris) / before_tris` |
| `ngons` | `int` | Faces with `> 4` vertices (must be `0`) |
| `sliver_rate` | `float` | Fraction of needle/sliver triangles (`aspect > 20` and `min_angle < 8°`, excluding clean rectangular quads) |
| `quad_ratio` | `float` | Fraction of quad polygons (`4` verts) |
| `flat_waste` | `float` | Fraction of triangles spent on redundant coplanar interior vertices |
| `max_pole_valence` | `int` | Highest vertex edge valence across the mesh |
| `sharp_seam_sync` | `float` | Share of sharp edges (`>= 30°`/`35°` or marked sharp) synchronized with UV seams |
| `topo_audit_pass` | `bool` | Result of `topo_audit.audit_object(..., profile=...)` hard gates |
| `elapsed_s` | `float` | Wall-clock CPU seconds for build + pipeline + audit |

### Baseline Regression Gates (`BASELINE_THRESHOLDS`)

| Asset | `ngons` | `sliver_rate` | `quad_ratio` | `flat_waste` | `sharp_seam_sync` | `tri_reduction_pct` |
|---|---:|---:|---:|---:|---:|---:|
| `cad_machined_bracket` | `= 0` | `<= 1.0%` | `>= 70%` | `<= 25%` | `>= 99%` | `>= 10%` |
| `electronics_mini_pcb` | `= 0` | `<= 1.0%` | `>= 70%` | `<= 25%` | `>= 99%` | `>= 10%` |
| `curved_armor_shell` | `= 0` | `<= 1.0%` | `>= 75%` | `<= 15%` | `>= 99%` | `>= 5%` |
| `organic_symmetric_bust` | `= 0` | `<= 1.0%` | `>= 85%` | `<= 10%` | `>= 99%` | `>= 50%` |
| `rigged_deform_limb` | `= 0` | `<= 0.5%` | `>= 95%` | `<= 10%` | `>= 99%` | `>= 20%` |

- **Strict `topo_audit_pass`** additionally enforces `topo_audit.THRESHOLDS` (`sliver_rate <= 0.5%`, `star_pole_rate <= 2%`, `flat_waste <= 10%`, `sharp_seam_sync >= 99%`, `quad_rate >= 75%` hardsurface / `85%` organic, and `symmetry >= 90%` organic).
- Note on holed plates (`cad_machined_bracket`, `electronics_mini_pcb`): `topo_holes.retopo_planar_holes` intentionally inserts concentric quad support rings and orthogonal quad bridges around every cutout to eliminate long chord slivers (`6.88% -> 0.00%` on bracket, `4.17% -> 0.30%` on PCB). Because those ring vertices lie on the flat face plane, `rbx_topology.waste` reports `~19–23%` `flat_waste` on heavily perforated plates — hence the `<= 25%` regression ceiling for holed-plate assets.

---

## Contact Sheet Layout (`benchmark_5asset_sheet.png`)

When `--render-dir` is supplied, the runner renders a single 5-column × 2-row composite PNG:
- **Top row (`WF`)**: Blender Workbench studio clay with true polygon wireframe cage overlay.
- **Bottom row (`SH`)**: Smooth/weighted-normal shaded view showing bevel highlights, curvature continuity, and joint deformation (`rigged_deform_limb` is posed at 75° for clear visual inspection of the 3-loop joint flow).
- **Footer card**: Per-asset triangle reduction, quad/sliver/n-gon/waste/seam metrics, and green `PASS` / amber `WARN` audit badge.
