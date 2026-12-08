"""asset_forge.py -- 3-Tier Hybrid Asset Sourcing Engine for Parallax World v4.

Resolves semantic scene assets through three quality tiers (NEVER primitive boxes for hero/organic props!):
  Tier 1: Real CC0 Poly Haven photogrammetry / studio-scanned glTF 3D models (`polyhaven_catalog.py`)
  Tier 2: Local GPU generative 3D synthesis (`FLUX.2` concept -> `BiRefNet` -> `TRELLIS.2` / `Hunyuan3D 2.1`)
          via self-contained `kit/world/prop3d/pipeline.py` (strictly zero edits to standalone 3D lane!)
  Tier 3: Published local `build/worldmeshes/` prop3d FBX/OBJ/glTF assets

Every resolved asset returns `{id, tier, path, format, license}` ready for native Blender import.
"""

from __future__ import annotations

import json
import os
import subprocess
import sys
from typing import Any

HERE = os.path.dirname(os.path.abspath(__file__))
WORLD_DIR = os.path.dirname(HERE)
REPO_ROOT = os.path.abspath(os.path.join(WORLD_DIR, "..", ".."))
PROP3D_PIPELINE = os.path.join(WORLD_DIR, "prop3d", "pipeline.py")

if HERE not in sys.path:
    sys.path.insert(0, HERE)
import polyhaven_catalog as PH  # noqa: E402


def resolve_tier1_polyhaven(asset_id: str, res: str = "2k") -> dict[str, Any]:
    """Resolve a real CC0 Poly Haven 3D glTF model from local cache (or download if missing)."""
    path = PH.fetch_model(asset_id, res=res)
    return {
        "id": asset_id,
        "tier": "tier1_polyhaven_cc0",
        "path": path,
        "format": "gltf",
        "license": "CC0",
    }


def forge_tier2_gpu(
    name: str,
    prompt: str,
    height_studs: float = 4.0,
    engine: str = "trellis2",
    work_dir: str | None = None,
    out_meshes_dir: str | None = None,
) -> dict[str, Any]:
    """Generate a bespoke 3D hero asset using local GPU FLUX.2 + BiRefNet + TRELLIS.2/Hunyuan3D via kit/world/prop3d."""
    work = os.path.abspath(work_dir or os.path.join(REPO_ROOT, "build", "worldprops"))
    out_m = os.path.abspath(out_meshes_dir or os.path.join(REPO_ROOT, "build", "worldmeshes"))

    # Reuse already-forged GLB/FBX in work dir if present!
    cand_glb = os.path.join(work, "make", name, f"{name}.glb")
    if os.path.isfile(cand_glb) and os.path.getsize(cand_glb) > 1024:
        return {
            "id": name,
            "tier": f"tier2_gpu_{engine}",
            "path": cand_glb,
            "format": "glb",
            "license": "generated_local",
            "cached": True,
        }

    cmd = [
        sys.executable,
        PROP3D_PIPELINE,
        "make",
        name,
        "--prompt",
        prompt,
        "--engine",
        engine,
        "--height",
        str(height_studs),
        "--work",
        work,
        "--out",
        out_m,
    ]
    proc = subprocess.run(cmd, capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=420, check=False)
    if proc.returncode != 0:
        tail = ((proc.stderr or "") + "\n" + (proc.stdout or "")).strip().splitlines()[-15:]
        raise RuntimeError(f"Tier 2 GPU forge failed for '{name}' (exit {proc.returncode}):\n" + "\n".join(tail))

    # Locate generated glb or fbx
    for cand in (
        os.path.join(work, "make", name, f"{name}.glb"),
        os.path.join(work, "make", name, "mesh.glb"),
        os.path.join(out_m, f"{name}.fbx"),
    ):
        if os.path.isfile(cand):
            return {
                "id": name,
                "tier": f"tier2_gpu_{engine}",
                "path": cand,
                "format": os.path.splitext(cand)[1].lstrip(".").lower(),
                "license": "generated_local",
                "cached": False,
            }
    raise FileNotFoundError(f"Tier 2 GPU forge succeeded for '{name}' but no GLB/FBX artifact found under {work}")


def resolve_asset(spec: dict[str, Any]) -> dict[str, Any]:
    """Resolve an asset descriptor dict `{id, source, ...}` across Tier 1 / Tier 2 / Tier 3."""
    source = str(spec.get("source") or "polyhaven").lower()
    if source == "polyhaven":
        return resolve_tier1_polyhaven(str(spec["id"]), res=str(spec.get("res", "2k")))
    if source in ("gpu", "trellis2", "hunyuan3d21", "partcrafter"):
        eng = "trellis2" if source == "gpu" else source
        return forge_tier2_gpu(
            name=str(spec["id"]),
            prompt=str(spec["prompt"]),
            height_studs=float(spec.get("height", 4.0)),
            engine=eng,
        )
    if source == "local":
        p = str(spec["path"])
        if not os.path.isabs(p):
            p = os.path.join(REPO_ROOT, p)
        if not os.path.isfile(p):
            raise FileNotFoundError(f"Local asset not found: {p}")
        return {
            "id": str(spec.get("id") or os.path.basename(p)),
            "tier": "tier3_local",
            "path": os.path.abspath(p),
            "format": os.path.splitext(p)[1].lstrip(".").lower(),
            "license": "local",
        }
    raise ValueError(f"Unknown asset source '{source}' in spec {spec}")


def resolve_manifest(specs: list[dict[str, Any]]) -> dict[str, dict[str, Any]]:
    """Resolve a batch of asset specs into `{alias_or_id: resolved_info}`."""
    out: dict[str, dict[str, Any]] = {}
    for sp in specs:
        alias = str(sp.get("alias") or sp["id"])
        out[alias] = resolve_asset(sp)
    return out
