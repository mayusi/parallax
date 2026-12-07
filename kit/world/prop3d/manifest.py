"""manifest.py -- World 3D Asset Manifest scanner & scaffolder (kit/world/prop3d/manifest.py).

Ties World blueprints directly to the copied Parallax 3D Model Pipeline (`kit/world/prop3d/`):
  - Extracts every distinct 3D mesh referenced by a world blueprint (and optional `<World>.props.json`).
  - Audits provenance against `build/worldmeshes/meshes.json`:
      * `prop3d_rbx`         -- built & published via copied `rbx.Asset` (highest craft standard)
      * `prop3d_retopo`      -- built via `world prop make` clean + quad retopo + QA
      * `photogrammetry_scan`-- CC0 Poly Haven `rockpack` or COLMAP `world scan` (natural rocks/cliffs)
      * `legacy_unverified`  -- raw import or legacy procedural mesh (upgrade candidate)
      * `missing`            -- referenced in world but not yet crafted/published
  - `--init` scaffolds `<World>.props.json` with suggested 3D craft stacks for every custom asset.
"""

from __future__ import annotations

import json
import os
from typing import Any


def extract_world_meshes(blueprint: dict[str, Any]) -> list[str]:
    """Collect every distinct mesh name referenced across all blueprint build steps."""
    found: list[str] = []
    seen: set[str] = set()

    def _add(m: Any):
        if isinstance(m, str) and m.strip() and m not in seen:
            seen.add(m)
            found.append(m)

    for step in blueprint.get("build") or []:
        if not isinstance(step, dict):
            continue
        for kind, spec in step.items():
            if not isinstance(spec, dict):
                continue
            if kind == "mesh":
                _add(spec.get("mesh"))
            if isinstance(spec.get("mesh"), str):
                _add(spec.get("mesh"))
            if isinstance(spec.get("displayMesh"), str):
                _add(spec.get("displayMesh"))
            for key in ("meshes", "screenMeshes"):
                val = spec.get(key)
                if isinstance(val, list):
                    for item in val:
                        _add(item)
            if isinstance(spec.get("gateMesh"), str):
                _add(spec.get("gateMesh"))
    return found


def classify_mesh(name: str, entry: dict[str, Any] | None) -> str:
    if not isinstance(entry, dict):
        return "missing"
    p3d = entry.get("prop3d")
    if isinstance(p3d, dict):
        if p3d.get("source") == "rbx_asset":
            return "prop3d_rbx"
        return "prop3d_retopo"
    if entry.get("scan") or name.startswith("ph_"):
        return "photogrammetry_scan"
    return "legacy_unverified"


def suggest_route(name: str) -> str:
    low = name.lower()
    if any(k in low for k in ("rock", "cliff", "boulder", "stalact", "stalagm", "stone")):
        return "photogrammetry"
    if any(k in low for k in ("statue", "dinosaur", "creature", "monster", "bust", "suit", "armor", "hero_")):
        return "sculpt_retopo_sharpen"
    if any(k in low for k in ("car", "vehicle", "jet", "aircraft", "console", "vitrine", "turret", "lamp", "door", "chair", "table", "arch")):
        return "cad_rbx"
    return "hybrid_rbx"


def audit_world_manifest(
    blueprint_path: str,
    meshes_dir: str = "build/worldmeshes",
    props_manifest_path: str | None = None,
) -> dict[str, Any]:
    bp_abs = os.path.abspath(blueprint_path)
    bp = json.loads(open(bp_abs, encoding="utf-8-sig").read())
    world_name = str(bp.get("name") or os.path.splitext(os.path.basename(bp_abs))[0])

    reg_path = os.path.join(os.path.abspath(meshes_dir), "meshes.json")
    reg = json.loads(open(reg_path, encoding="utf-8").read()) if os.path.isfile(reg_path) else {}

    mesh_names = extract_world_meshes(bp)
    declared_props: dict[str, dict[str, Any]] = {}
    if props_manifest_path and os.path.isfile(props_manifest_path):
        pm = json.loads(open(props_manifest_path, encoding="utf-8").read())
        for item in pm.get("assets") or []:
            if isinstance(item, dict) and item.get("name"):
                declared_props[item["name"]] = item
                if item["name"] not in mesh_names:
                    mesh_names.append(item["name"])

    counts = {
        "prop3d_rbx": 0,
        "prop3d_retopo": 0,
        "photogrammetry_scan": 0,
        "legacy_unverified": 0,
        "missing": 0,
    }
    rows: list[dict[str, Any]] = []
    for mname in mesh_names:
        entry = reg.get(mname)
        cls = classify_mesh(mname, entry)
        counts[cls] += 1
        meta = declared_props.get(mname) or {}
        row = {
            "name": mname,
            "status": cls,
            "recommended_route": meta.get("route") or suggest_route(mname),
            "tier": meta.get("tier") or ("hero" if mname.startswith("hero_") else "prop"),
            "tris": entry.get("tris") if isinstance(entry, dict) else None,
            "size": entry.get("size") if isinstance(entry, dict) else None,
            "look_sheet": (entry.get("prop3d") or {}).get("look_sheet") if isinstance(entry, dict) else None,
        }
        if cls in ("missing", "legacy_unverified"):
            row["next_cmd"] = f"lune run kit world prop new {mname} --world {world_name} --tier {row['tier']}"
        rows.append(row)

    return {
        "world": world_name,
        "blueprint": bp_abs.replace("\\", "/"),
        "meshes_dir": os.path.abspath(meshes_dir).replace("\\", "/"),
        "total_assets": len(rows),
        "counts": counts,
        "assets": rows,
    }


def write_initial_manifest(audit: dict[str, Any], out_path: str) -> str:
    os.makedirs(os.path.dirname(os.path.abspath(out_path)), exist_ok=True)
    payload = {
        "schema": 1,
        "world": audit["world"],
        "blueprint": audit["blueprint"],
        "note": "Every custom 3D model in this world is crafted via the integrated Parallax 3D pipeline (lune run kit world prop ...).",
        "assets": [
            {
                "name": r["name"],
                "tier": r["tier"],
                "route": r["recommended_route"],
                "status": r["status"],
            }
            for r in audit["assets"]
            if r["recommended_route"] != "photogrammetry"
        ],
    }
    with open(out_path, "w", encoding="utf-8") as fh:
        json.dump(payload, fh, indent=2)
    return out_path
