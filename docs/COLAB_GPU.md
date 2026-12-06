# Optional Google Colab MCP GPU Offload ("Tier 4-Cloud")

Parallax 3D is **low-tier PC first**. Every core 3D authoring, retopology, UV packing, LOD, collision hull, baking, export profile, and perceptual verification workflow runs **100% locally on Tier 0–1 Windows CPU PCs** (integrated graphics, 8 GB RAM) with **zero mandatory GPU and zero cloud account**.

For users on low-tier PCs who *want* faster heavy GPU workloads without buying a desktop GPU, Parallax supports **optional** offloading to a free or Pro Google Colab runtime (T4 / L4 / A100) via the official open-source [Google Colab MCP server](https://github.com/googlecolab/colab-mcp).

---

## 1. What Runs 100% Locally on Tier 0–1 CPU (No Cloud Ever Required)

All core pipeline stages always execute locally on your machine:

- **Topology & Retopology:** hard-surface chamfer/weighted-normal optimization, organic quad flow, deformable 3-loop joint rings, `topo_audit.py` quality gates
- **UVs & Baking:** deterministic UV packing, cage generation, CPU Cycles texture baking (auto-tuned tile size + OpenImageDenoise via `kit/blender/part_cache.py`)
- **Multi-LOD & Collisions:** `lod_chain.py` LOD0–LOD3 generation, `collision_build.py` primitive fit + pure-NumPy convex decomposition (`>= 99%` coverage, `<= 35%` excess)
- **Engine Export Profiles:** `kit/core/export_profiles.py` (`roblox`, `godot4`, `unreal5`, `unity`) normal-Y swizzle, ORM packing, and naming
- **Lit PBR Perceptual Parity Gate:** `game_fidelity.py` pure-NumPy SSIM + CIE76 DeltaE + CPU/GPU Cycles studio comparison
- **Incremental Caching:** `part_cache.py` SHA-256 per-part dirty hashing so unchanged parts are skipped

---

## 2. When Optional Tier 4-Cloud (`colab-mcp`) Helps

When explicitly enabled (`colab_enabled=True`) on a Tier 0–1 PC, `kit/gen/colab_bridge.py` can offload **only** these four heavy GPU-bound tasks:

| Task Kind | What It Does | Typical Local Requirement | Colab Benefit |
|---|---|---|---|
| `trellis2_maquette` | 3D volumetric maquette generation from concept art | Tier 3 (16+ GB VRAM) | Runs on Colab T4 / L4 / A100 |
| `multiview_paint` | Depth-conditioned FLUX / Qwen multi-view renders | Tier 3 (16+ GB VRAM) | Runs on Colab L4 / A100 |
| `cycles_gpu_bake` | 4K Cycles GPU cage baking & lit PBR parity renders | Tier 2 (discrete GPU) | 10–30x faster than laptop CPU |
| `perceptual_score` | Neural DINOv2 / LPIPS scoring (`torch`) | Tier 2 (CUDA GPU) | Offloads optional neural metrics |

---

## 3. Setup: Official Google Colab MCP Server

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

## 4. Automatic Local Fallback

`kit/gen/colab_bridge.py` enforces safe, non-blocking routing:

- `colab_enabled=False` (default): **always** runs locally (`local_cpu` on Tier 0–1, `local_gpu` on Tier 2+).
- `colab_enabled=True` while offline or unconfigured: automatically falls back to local execution (`fallback=True`, `target="local_cpu"` or `"local_gpu"`) without crashing.
- Any non-offloadable core task: **always** runs locally even when `colab_enabled=True`.

---

## 5. Security & Hygiene Guarantees

Every job exchanged with Colab through `kit/gen/colab_bridge.py` and `kit/gen/colab_worker.py` is protected by:

1. **Manifest SHA-256 Verification:** Every input file in a job bundle and every output file in a result bundle is hashed and verified against `manifest.json` / `result_manifest.json` before use.
2. **Strict Zip-Slip & Symlink Blocking:** `safe_extract_zip` rejects `..` path traversal, absolute paths, Windows drive prefixes (`C:\`), Unix symlinks, and oversized zip bombs before writing a single byte to disk.
3. **Job-ID Binding:** `ingest_colab_result_bundle(..., expected_job_id=...)` rejects mismatched or stale result archives.
4. **Zero Repo Credentials:** Only the public `uvx git+https://github.com/googlecolab/colab-mcp` command is referenced; no secrets live in project files.
