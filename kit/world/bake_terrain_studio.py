"""bake_terrain_studio.py — Offline Roblox Studio edit-mode terrain baker snippet generator.

    python kit/world/bake_terrain_studio.py <out.luau> [--world <Name>] [--blueprint <bp.json>]
                                            [--tiles <manifest.tiles.json>] [--clear]
                                            [--max-ms <ms>] [--no-stamp-descendants]

Emits a self-contained Roblox Studio Edit-Mode Luau snippet (typically `bake_terrain.luau`) that:
  1. Verifies Studio is in Edit Mode (not Play Solo / live server).
  2. Clears any prior `KitTerrainBaked` attribute so re-baking regenerates fresh terrain voxels.
  3. Runs `Environment.applyAll()` to synthesize all terrain ops (including `tiled_heightmap` tiles,
     `contact` skirts, `paint` trails, and water) directly into `Workspace.Terrain`.
  4. Stamps `KitTerrainBaked = true` on `Workspace.KitWorld` (and each world model carrying
     `KitEnvironment`) so published places skip runtime voxel synthesis completely (0 ms join cost).
  5. Prints a voxel + tile summary (`CountCells()`, tile count, terrain op count, elapsed time).

Prints one JSON summary line on CLI execution: {status, output, world, summary, next_action, ...}.
"""

from __future__ import annotations

import argparse
import json
import os
import sys
from typing import Any


def _luau_string(value: str) -> str:
    escaped = (
        value.replace("\\", "\\\\")
        .replace('"', '\\"')
        .replace("\n", "\\n")
        .replace("\r", "\\r")
        .replace("\t", "\\t")
    )
    return f'"{escaped}"'


def inspect_tiles_manifest(manifest_path: str) -> dict[str, Any]:
    """Read a `.tiles.json` tiled heightmap manifest and return tile count + column estimate."""
    with open(manifest_path, "r", encoding="utf-8") as fh:
        data = json.load(fh)
    if not isinstance(data, dict) or not data.get("tiled") or not isinstance(data.get("tiles"), list):
        raise ValueError(f"{manifest_path}: not a tiled heightmap manifest (.tiles.json)")
    tiles = data["tiles"]
    estimated_columns = 0
    for tile in tiles:
        size = tile.get("size") if isinstance(tile, dict) else None
        if isinstance(size, list) and len(size) >= 2:
            estimated_columns += int((float(size[0]) / 4.0) * (float(size[1]) / 4.0))
    return {
        "manifest": manifest_path,
        "tile_count": len(tiles),
        "estimated_columns": estimated_columns,
        "world_size": data.get("size"),
    }


def inspect_blueprint(bp_path: str) -> dict[str, Any]:
    """Inspect a world blueprint JSON to summarize terrain ops, tiled manifests, and voxel columns."""
    with open(bp_path, "r", encoding="utf-8") as fh:
        bp = json.load(fh)
    if not isinstance(bp, dict):
        raise ValueError(f"{bp_path}: blueprint JSON must be an object")

    world_name = bp.get("name") or os.path.splitext(os.path.basename(bp_path))[0]
    terrain_ops = bp.get("terrain") if isinstance(bp.get("terrain"), list) else []
    bp_dir = os.path.dirname(os.path.abspath(bp_path))

    op_count = 0
    tile_count = 0
    estimated_columns = 0
    manifests: list[str] = []

    for item in terrain_ops:
        if not isinstance(item, dict) or not item:
            continue
        kind, spec = next(iter(item.items()))
        if not isinstance(spec, dict):
            continue
        op_count += 1
        if kind == "tiled_heightmap" or (kind == "heightmap" and spec.get("tiled") is True):
            src = spec.get("source")
            if isinstance(src, str) and src:
                candidate = src if os.path.isfile(src) else os.path.join(bp_dir, src)
                if os.path.isfile(candidate):
                    info = inspect_tiles_manifest(candidate)
                    tile_count += info["tile_count"]
                    estimated_columns += info["estimated_columns"]
                    manifests.append(candidate)
        elif kind in ("ground", "heightmap"):
            size = spec.get("size")
            if isinstance(size, list) and len(size) >= 2:
                estimated_columns += int((float(size[0]) / 4.0) * (float(size[1]) / 4.0))

    return {
        "world": world_name,
        "op_count": op_count,
        "tile_count": tile_count,
        "estimated_columns": estimated_columns,
        "manifests": manifests,
    }


def build_bake_snippet(
    world_name: str | None = None,
    *,
    clear_existing: bool = False,
    max_ms_per_frame: float = 0.0,
    tile_summary: dict[str, Any] | None = None,
    stamp_descendants: bool = True,
) -> str:
    """Build a Studio Edit-Mode Luau snippet that bakes terrain via Environment.applyAll()."""
    label = world_name or "all"
    meta_tile_count = int((tile_summary or {}).get("tile_count", 0))
    meta_est_cols = int((tile_summary or {}).get("estimated_columns", 0))
    apply_call = (
        "Environment.applyAll()"
        if max_ms_per_frame <= 0.0
        else f"Environment.applyAll({{ bake = true, stream = false, maxMsPerFrame = {max_ms_per_frame:g} }})"
    )

    lines = [
        "-- bake_terrain.luau — Generated by kit/world/bake_terrain_studio.py",
        "-- Run in Roblox Studio Edit Mode (Command Bar or MCP run_code) to bake terrain into Workspace.Terrain",
        "-- and stamp KitTerrainBaked = true on Workspace.KitWorld for 0 ms join-time published places.",
        'local HttpService = game:GetService("HttpService")',
        'local ReplicatedStorage = game:GetService("ReplicatedStorage")',
        'local RunService = game:GetService("RunService")',
        'local Workspace = game:GetService("Workspace")',
        "",
        f"local WORLD_LABEL = {_luau_string(label)}",
        f"local CLEAR_EXISTING = {'true' if clear_existing else 'false'}",
        f"local STAMP_DESCENDANTS = {'true' if stamp_descendants else 'false'}",
        f"local EXPECTED_TILES = {meta_tile_count}",
        f"local EXPECTED_COLUMNS = {meta_est_cols}",
        "",
        "if RunService:IsRunning() then",
        '\terror("[bake_terrain] Run this snippet in Roblox Studio Edit Mode, not during Play Solo / live runtime.")',
        "end",
        "",
        'local kitFolder = ReplicatedStorage:FindFirstChild("kit")',
        'local envModule = if kitFolder then kitFolder:FindFirstChild("Environment") else nil',
        "if not envModule then",
        '\terror("[bake_terrain] ReplicatedStorage.kit.Environment not found — sync the place with Rojo first.")',
        "end",
        "local Environment = require(envModule)",
        "",
        'local root = Workspace:FindFirstChild("KitWorld")',
        "if not root then",
        '\terror("[bake_terrain] Workspace.KitWorld not found — build and sync your world model first.")',
        "end",
        "",
        "local function countCells(): number",
        "\tlocal ok, cells = pcall(function()",
        "\t\treturn Workspace.Terrain:CountCells()",
        "\tend)",
        '\treturn if ok and type(cells) == "number" then cells else -1',
        "end",
        "",
        "-- Inspect KitEnvironment payloads and clear prior KitTerrainBaked stamps before re-baking.",
        "local envHolders = {}",
        "local totalTerrainOps = 0",
        "local tiledGroundOps = 0",
        'root:SetAttribute("KitTerrainBaked", nil)',
        "for _, desc in root:GetDescendants() do",
        '\tif desc:GetAttribute("KitTerrainBaked") ~= nil then',
        '\t\tdesc:SetAttribute("KitTerrainBaked", nil)',
        "\tend",
        '\tlocal raw = desc:GetAttribute("KitEnvironment")',
        '\tif type(raw) == "string" then',
        "\t\ttable.insert(envHolders, desc)",
        "\t\tlocal ok, decoded = pcall(function()",
        "\t\t\treturn HttpService:JSONDecode(raw)",
        "\t\tend)",
        '\t\tif ok and type(decoded) == "table" and type(decoded.terrain) == "table" then',
        "\t\t\tfor _, op in decoded.terrain do",
        "\t\t\t\ttotalTerrainOps += 1",
        '\t\t\t\tif type(op) == "table" and op.kind == "ground" and type(op.spec) == "table" and op.spec.tiled == true then',
        "\t\t\t\t\ttiledGroundOps += 1",
        "\t\t\t\tend",
        "\t\t\tend",
        "\t\tend",
        "\tend",
        "end",
        "",
        "if CLEAR_EXISTING then",
        "\tWorkspace.Terrain:Clear()",
        "end",
        "",
        "local cellsBefore = countCells()",
        "local started = os.clock()",
        f"local appliedWorlds = {apply_call}",
        "local elapsed = os.clock() - started",
        "local cellsAfter = countCells()",
        "",
        "-- Stamp KitTerrainBaked = true so live servers skip runtime voxel synthesis (0 ms join cost).",
        'root:SetAttribute("KitTerrainBaked", true)',
        'root:SetAttribute("KitTerrainBakedTiles", tiledGroundOps)',
        'root:SetAttribute("KitTerrainBakedCells", cellsAfter)',
        "if STAMP_DESCENDANTS then",
        "\tfor _, desc in envHolders do",
        '\t\tdesc:SetAttribute("KitTerrainBaked", true)',
        "\tend",
        "end",
        "",
        "local cellDelta = if cellsBefore >= 0 and cellsAfter >= 0 then cellsAfter - cellsBefore else -1",
        "print(",
        "\tstring.format(",
        '\t\t"[bake_terrain] world=%s worlds=%d terrainOps=%d tiledOps=%d expectedTiles=%d expectedCols=%d cells=%d (delta=%d) elapsed=%.2fs KitTerrainBaked=true",',
        "\t\tWORLD_LABEL,",
        "\t\tappliedWorlds,",
        "\t\ttotalTerrainOps,",
        "\t\ttiledGroundOps,",
        "\t\tEXPECTED_TILES,",
        "\t\tEXPECTED_COLUMNS,",
        "\t\tcellsAfter,",
        "\t\tcellDelta,",
        "\t\telapsed",
        "\t)",
        ")",
        'print("[bake_terrain] Save or publish the place now; live servers will skip runtime terrain synthesis (0 ms join-time).")',
        "",
    ]
    return "\n".join(lines)


def write_bake_snippet(
    out_path: str,
    *,
    world_name: str | None = None,
    blueprint_path: str | None = None,
    tiles_path: str | None = None,
    clear_existing: bool = False,
    max_ms_per_frame: float = 0.0,
    stamp_descendants: bool = True,
) -> dict[str, Any]:
    """Generate and write a Studio edit-mode terrain bake snippet to `out_path`."""
    summary_info: dict[str, Any] = {"tile_count": 0, "estimated_columns": 0, "op_count": 0}
    resolved_world = world_name

    if blueprint_path:
        bp_info = inspect_blueprint(blueprint_path)
        summary_info["tile_count"] += bp_info["tile_count"]
        summary_info["estimated_columns"] += bp_info["estimated_columns"]
        summary_info["op_count"] += bp_info["op_count"]
        if not resolved_world:
            resolved_world = bp_info["world"]

    if tiles_path:
        tile_info = inspect_tiles_manifest(tiles_path)
        summary_info["tile_count"] = max(summary_info["tile_count"], tile_info["tile_count"])
        summary_info["estimated_columns"] = max(summary_info["estimated_columns"], tile_info["estimated_columns"])

    code = build_bake_snippet(
        resolved_world,
        clear_existing=clear_existing,
        max_ms_per_frame=max_ms_per_frame,
        tile_summary=summary_info,
        stamp_descendants=stamp_descendants,
    )

    out_dir = os.path.dirname(os.path.abspath(out_path))
    if out_dir:
        os.makedirs(out_dir, exist_ok=True)
    with open(out_path, "w", encoding="utf-8", newline="\n") as fh:
        fh.write(code)

    label = resolved_world or "all"
    return {
        "status": "ok",
        "output": out_path,
        "world": label,
        "tile_count": summary_info["tile_count"],
        "estimated_columns": summary_info["estimated_columns"],
        "op_count": summary_info["op_count"],
        "clear_existing": clear_existing,
        "max_ms_per_frame": max_ms_per_frame,
        "summary": (
            f"Wrote Studio terrain bake snippet for '{label}' to {out_path} "
            f"(tiles={summary_info['tile_count']}, est_columns={summary_info['estimated_columns']})."
        ),
        "next_action": f"Run {out_path} in Roblox Studio Edit Mode (Command Bar or MCP run_code), then save/publish the .rbxl.",
    }


def _parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Generate a Roblox Studio Edit-Mode Luau snippet to bake terrain and stamp KitTerrainBaked = true."
    )
    parser.add_argument("out", help="Output Luau file path (e.g. build/worlds/bake_terrain.luau)")
    parser.add_argument("--world", default=None, help="Optional world label printed in the bake summary")
    parser.add_argument("--blueprint", default=None, help="Optional world blueprint JSON for tile/column metadata")
    parser.add_argument("--tiles", default=None, help="Optional .tiles.json manifest for tile/column metadata")
    parser.add_argument("--clear", action="store_true", help="Clear existing Workspace.Terrain before baking")
    parser.add_argument(
        "--max-ms",
        type=float,
        default=0.0,
        help="Optional per-frame millisecond budget passed to Environment.applyAll (0 = default sync bake)",
    )
    parser.add_argument(
        "--no-stamp-descendants",
        action="store_true",
        help="Stamp KitTerrainBaked only on Workspace.KitWorld (skip KitEnvironment descendants)",
    )
    return parser.parse_args(argv)


def main(argv: list[str] | None = None) -> int:
    try:
        args = _parse_args(argv)
        report = write_bake_snippet(
            args.out,
            world_name=args.world,
            blueprint_path=args.blueprint,
            tiles_path=args.tiles,
            clear_existing=args.clear,
            max_ms_per_frame=args.max_ms,
            stamp_descendants=not args.no_stamp_descendants,
        )
        print(json.dumps(report))
        return 0
    except (OSError, ValueError, json.JSONDecodeError) as exc:
        print(json.dumps({"status": "error", "error": str(exc)}))
        return 1


if __name__ == "__main__":
    sys.exit(main())
