# Optional Google Colab MCP GPU Offload ("Tier 4-Cloud")

Parallax 3D is **low-tier PC first**. Every core 3D authoring, retopology, metric UV packing, Dual-UV trim grounding, Smart PBR v3 material synthesis, CPU SDF sculpting, Craft Audit v2, 5-pass Visual Critic strip, LOD, collision hull, baking, multi-view back-projection, export profile, and perceptual verification workflow runs **100% locally on Tier 0–1 Windows CPU PCs** (integrated graphics, 8 GB RAM) with **zero mandatory GPU and zero cloud account**.

For users on low-tier PCs who *want* faster heavy GPU workloads without buying a desktop GPU, Parallax supports **optional** offloading to a free or Pro Google Colab runtime (T4 / L4 / A100) via the official open-source [Google Colab MCP server](https://github.com/googlecolab/colab-mcp).

---

## 1. What Runs 100% Locally on Tier 0–1 CPU (No Cloud Ever Required)

All core pipeline stages always execute locally on your machine:

- **Topology & Retopology:** hard-surface chamfer/weighted-normal optimization, organic quad flow, deformable 3-loop joint rings, `topo_audit.py` quality gates
- **Metric UVs & Baking:** `uv_autoseam.py` (`cylindrical_metric_uv`, `enforce_metric_uv_scale`), cage generation, Dual-UV `UV_Ground` grounding masks, and local CPU Cycles texture baking (auto-tuned tile size + OpenImageDenoise via `kit/blender/part_cache.py`)
- **Smart PBR v3 & Trim Sheets:** 16 studio presets (`pbr_smart_materials.py`), pure-NumPy 2K 8-band trim atlas (`trim_atlas_baker.py`), and offline CPU multi-view PBR back-projection (`kit/blender/multiview_pbr_project.py`)
- **Visual Craft QA:** `craft_audit.py` v2 (`lune run kit topo craft`) and 5-pass CPU diagnostic strips via `visual_critic.py` (`lune run kit topo critic`)
- **Multi-LOD & Collisions:** `lod_chain.py` LOD0–LOD3 generation, `collision_build.py` primitive fit + pure-NumPy convex decomposition (`>= 99%` coverage, `<= 35%` excess)
- **Engine Export Profiles:** `kit/core/export_profiles.py` (`roblox`, `godot4`, `unreal5`, `unity`) normal-Y swizzle, ORM packing, and naming
- **Lit PBR Perceptual Parity Gate:** `game_fidelity.py` pure-NumPy SSIM + CIE76 DeltaE + CPU/GPU Cycles studio comparison
- **Incremental Caching:** `part_cache.py` SHA-256 per-part dirty hashing so unchanged parts are skipped

---

## 2. When Optional Tier 4-Cloud (`colab-mcp`) Helps

When explicitly enabled (`colab_enabled=True`) on a Tier 0–1 PC, `kit/gen/colab_bridge.py` can offload **only** these six heavy GPU-bound tasks:

| Task Kind | What It Does | Typical Local Requirement | Colab Benefit |
|---|---|---|---|
| `trellis2_maquette` | 3D volumetric maquette generation from concept art | Tier 3 (16+ GB VRAM) | Runs on Colab T4 / L4 / A100 |
| `multiview_paint` | Depth-conditioned multi-view concept renders | Tier 3 (16+ GB VRAM) | Runs on Colab L4 / A100 |
| `cycles_gpu_bake` | Cycles GPU cage texture baking & lit PBR parity renders | Tier 2 (discrete GPU) | 10–30x faster than laptop CPU |
| `cycles_4k_bake` | 2K–4K 64-sample headless Cycles GPU 7-channel PBR + `UV_Ground` Dual-UV grounding mask + AgX turntable lookdev bake | Tier 2 (discrete GPU) | High-sample 4K bakes in seconds vs minutes on CPU |
| `multiview_pbr_project` | Multi-view conditioning sheet (Depth/Normal/Clay/Alpha) -> Colab GPU ControlNet/diffusion paint-over -> angle-weighted UV back-projection & Smart PBR v3 channel decomposition | Tier 3 (16+ GB VRAM) | AI-painted multi-view textures aligned to 100%-quad UVs |
| `perceptual_score` | Neural DINOv2 / LPIPS scoring (`torch`) | Tier 2 (CUDA GPU) | Offloads optional neural metrics |

---

## 3. CLI Front Door (`lune run kit colab ...`)

```bash
# 1. Check Tier 0-1 local CPU readiness and optional Colab MCP status
lune run kit colab status

# 2. High-res 2K-4K Cycles GPU bake (auto-falls back to local CPU when Colab MCP is unconfigured)
lune run kit colab bake4k <file.blend> --out <dir> [--res 2048] [--samples 64] [--local-fallback]

# 3. Multi-view conditioning render + PBR texture back-projection (works 100% offline on CPU or via Colab GPU)
lune run kit colab project-pbr <file.blend> --views-dir <dir> --out <dir> [--prompt "..."] [--res 512] [--local-fallback]

# 4. Generic SHA-256 job bundle creation & verified result ingest
lune run kit colab bundle <task_kind> --in <files...> --out <job.zip>
lune run kit colab ingest <result.zip> --job-id <id> --dest <dir>
```

### Opt-In Workflows & Tier 0–1 Local CPU Fallback

- **`cycles_4k_bake` (`lune run kit colab bake4k`)**:
  - **Colab GPU path:** packages the `.blend` via `colab_bridge.create_bake4k_bundle(...)` with SHA-256 manifest verification so `kit/gen/colab_worker.py` renders 2K–4K 64-sample 7-channel PBR maps, `UV_Ground` Dual-UV grounding masks, and AgX turntable lookdev on Colab GPU.
  - **Offline Tier 0–1 CPU fallback (default when Colab MCP is unconfigured or `--local-fallback` is set):** executes the headless Blender 5.2 Cycles CPU bake locally at fast CPU-safe settings (512–1024px) and prints the exact optional Colab offload bundle command if you later want to upgrade to 4K GPU speed.
- **`multiview_pbr_project` (`lune run kit colab project-pbr`)**:
  - **Offline Tier 0–1 CPU path (`kit/blender/multiview_pbr_project.py`):** renders pixel-aligned orthographic conditioning views (`Depth`, `World Normal`, `Clay`, `Silhouette Alpha`, `cameras.json`) in Blender 5.2 CPU, accepts either hand-painted/reference concept PNGs or Colab-painted sheets, back-projects them with vectorized pure-NumPy angle-weighted blending (`< 1.0s` at 512px with 6px UV gutter dilation), and harmonizes Roughness, Metalness, Normal, and AO via `pbr_smart_materials` v3 into multi-engine texture sets.
  - **Colab GPU path:** packages the `.blend`, conditioning views, and prompt via `colab_bridge.create_multiview_pbr_bundle(...)` for optional GPU ControlNet/diffusion paint-over in `colab_worker.py`, then verifies and ingests the resulting PBR bundle locally via `lune run kit colab ingest`.

---

## 4. Setup: Official Google Colab MCP Server

Install [`uv`](https://docs.astral.sh/uv/) if you do not already have it, then add the official `googlecolab/colab-mcp` server to your MCP client config (e.g. `.mcp.json`, `~/.cursor/mcp.json`, or `~/.claude/mcp.json`):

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

Authenticate interactively inside Colab when prompted by `colab-mcp`. **Never** commit tokens, cookies, or credentials into the repository.

---

## 5. Automatic Local Fallback

`kit/gen/colab_bridge.py` enforces safe, non-blocking routing:

- `colab_enabled=False` (default): **always** runs locally (`local_cpu` on Tier 0–1, `local_gpu` on Tier 2+).
- `colab_enabled=True` while offline or unconfigured: automatically falls back to local execution (`fallback=True`, `target="local_cpu"` or `"local_gpu"`) without crashing.
- Any non-offloadable core task: **always** runs locally even when `colab_enabled=True`.

---

## 6. Security & Hygiene Guarantees

Every job exchanged with Colab through `kit/gen/colab_bridge.py` and `kit/gen/colab_worker.py` is protected by:

1. **Manifest SHA-256 Verification:** Every input file in a job bundle (`create_colab_job_bundle`, `create_bake4k_bundle`, `create_multiview_pbr_bundle`) and every output file in a result bundle is hashed and verified against `manifest.json` / `result_manifest.json` before use.
2. **Strict Zip-Slip & Symlink Blocking:** `safe_extract_zip` rejects `..` path traversal, absolute paths, Windows drive prefixes (`C:\`), Unix symlinks, and oversized zip bombs before writing a single byte to disk.
3. **Job-ID Binding:** `ingest_colab_result_bundle(..., expected_job_id=...)` rejects mismatched or stale result archives.
4. **Zero Repo Credentials:** Only the public `uvx git+https://github.com/googlecolab/colab-mcp` command is referenced; no secrets live in project files.
