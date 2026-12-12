"""asset_forge.py -- 3-Tier Zero-AI-3D Asset Sourcing Engine for Parallax World v4.

Resolves semantic scene assets strictly through three deterministic, production-grade tiers
(generative 3D AI model synthesis is hard-banned in World v4 — NEVER melted clay meshes or primitive boxes!):
  Tier 1: Real CC0 Poly Haven photogrammetry / studio-scanned glTF 3D models (`polyhaven_catalog.py`)
  Tier 2: Precision Blender hard-surface CAD hero assemblies (`hero_props.py` — `source="cad"`)
  Tier 3: Vetted artist local FBX/OBJ/glTF/GLB assets (`source="local"`, strictly excluding AI-3D outputs)

Every resolved asset returns `{id, tier, format, license, ...}` ready for native Blender import or build.
"""

from __future__ import annotations

import os
import sys
from typing import Any

HERE = os.path.dirname(os.path.abspath(__file__))
WORLD_DIR = os.path.dirname(HERE)
REPO_ROOT = os.path.abspath(os.path.join(WORLD_DIR, "..", ".."))

if HERE not in sys.path:
    sys.path.insert(0, HERE)
import polyhaven_catalog as PH  # noqa: E402

DISALLOWED_GENERATIVE_3D_SOURCES = frozenset({
    "gpu",
    "trellis2",
    "hunyuan3d21",
    "partcrafter",
    "triposr",
    "instantmesh",
    "ai3d",
    "gen3d",
})

_DISALLOWED_AI3D_PATH_MARKERS = (
    "build/worldprops/make/",
    ".trellis.",
    ".hunyuan.",
    ".partcrafter.",
    ".triposr.",
    ".instantmesh.",
)

_FALLBACK_CAD_BUILDERS = frozenset({
    "exo_rover_6x6",
    "crystalline_containment_core",
    "sci_fi_console",
    "cryo_rack",
})


def is_disallowed_ai3d_path(path: str) -> bool:
    """Return True if a local mesh path points to a banned generative-3D AI artifact."""
    norm = str(path or "").replace("\\", "/").strip().lower()
    if not norm:
        return False
    if norm.endswith("/build/worldprops/make") or norm == "build/worldprops/make":
        return True
    return any(marker in norm for marker in _DISALLOWED_AI3D_PATH_MARKERS)


def _registered_cad_builders() -> set[str]:
    try:
        import hero_props  # noqa: E402

        reg = getattr(hero_props, "CAD_HERO_BUILDERS", None)
        if isinstance(reg, dict) and reg:
            return set(reg.keys())
    except ImportError:
        pass
    return set(_FALLBACK_CAD_BUILDERS)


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


def resolve_tier2_cad(builder_kind: str) -> dict[str, Any]:
    """Resolve a precision Blender hard-surface CAD hero builder from `hero_props.py`."""
    raw = str(builder_kind or "").strip()
    kind = raw.split(":", 1)[1].strip() if raw.lower().startswith("cad:") else raw
    avail = _registered_cad_builders()
    if kind not in avail:
        raise ValueError(
            f"Unknown Tier-2 CAD hero builder '{kind}' (available: {', '.join(sorted(avail))})"
        )
    return {
        "id": kind,
        "tier": "tier2_blender_cad",
        "builder": kind,
        "format": "blender_cad",
        "license": "MIT",
    }


def resolve_asset(spec: dict[str, Any]) -> dict[str, Any]:
    """Resolve an asset descriptor dict `{id, source, ...}` across Tier 1 / Tier 2 CAD / Tier 3 Local."""
    source = str(spec.get("source") or "polyhaven").strip().lower()
    if source in DISALLOWED_GENERATIVE_3D_SOURCES:
        raise ValueError(
            "Generative 3D AI model synthesis is disabled in Parallax World v4; "
            "use Tier-1 'polyhaven', Tier-2 'cad', or vetted artist 'local' meshes."
        )
    if source == "polyhaven":
        return resolve_tier1_polyhaven(str(spec["id"]), res=str(spec.get("res", "2k")))
    if source == "cad":
        return resolve_tier2_cad(str(spec.get("builder") or spec["id"]))
    if source == "local":
        raw_p = str(spec["path"])
        if is_disallowed_ai3d_path(raw_p):
            raise ValueError(
                f"Generative 3D AI mesh path is disallowed in Parallax World v4: '{raw_p}'. "
                "Use Tier-1 'polyhaven', Tier-2 'cad', or vetted artist 'local' meshes."
            )
        p = raw_p if os.path.isabs(raw_p) else os.path.join(REPO_ROOT, raw_p)
        if is_disallowed_ai3d_path(p):
            raise ValueError(
                f"Generative 3D AI mesh path is disallowed in Parallax World v4: '{p}'. "
                "Use Tier-1 'polyhaven', Tier-2 'cad', or vetted artist 'local' meshes."
            )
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
