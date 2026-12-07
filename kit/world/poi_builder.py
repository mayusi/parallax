"""poi_builder.py -- Enterable Building & Area POI Interactivity Compiler.

Compiles interactive Points of Interest (doors, elevators, light switches, terminals, seats,
and area triggers) for enterable buildings (using `building_shell.py` `<name>.layout.json`) or
outdoor areas into blueprint-compatible `part` steps carrying Roblox `attributes` and `tags`
consumed by `src/kit/PoiInteract.luau`, `ZoneMood`, and `Acoustics`.

Usage:
    python kit/world/poi_builder.py compile <poi_spec.json> [--out out.json]
    python kit/world/poi_builder.py validate <poi_spec.json>
"""

from __future__ import annotations

import argparse
import json
import math
import os
import sys
from typing import Any


TAG_BY_TYPE: dict[str, str] = {
    "door": "KitPoiDoor",
    "elevator": "KitPoiElevator",
    "switch": "KitPoiSwitch",
    "terminal": "KitPoiTerminal",
    "seat": "KitPoiSeat",
    "area_trigger": "KitPoiArea",
}

DEFAULT_PROMPTS: dict[str, str] = {
    "door": "Open / Close Door",
    "elevator": "Use Elevator",
    "switch": "Toggle Lights",
    "terminal": "Inspect Terminal",
    "seat": "Sit",
    "area_trigger": "Enter Area",
}

MIN_DOOR_WIDTH = 4.5
MIN_DOOR_HEIGHT = 8.5


def _rotate_xz(x: float, z: float, yaw_deg: float) -> tuple[float, float]:
    rad = math.radians(yaw_deg)
    c = math.cos(rad)
    s = math.sin(rad)
    # Matches world.luau Y-rotation convention
    return (x * c + z * s, -x * s + z * c)


def validate_poi_spec(spec: dict[str, Any]) -> list[str]:
    issues: list[str] = []
    if not isinstance(spec, dict):
        return ["POI spec must be a JSON object"]
    poi_id = str(spec.get("id") or spec.get("name") or "").strip()
    if not poi_id:
        issues.append("POI spec requires a non-empty 'id' or 'name'")
    interactions = spec.get("interactions")
    if not isinstance(interactions, list) or len(interactions) == 0:
        issues.append("POI spec requires a non-empty 'interactions' list")
        return issues

    seen_ids: set[str] = set()
    for idx, item in enumerate(interactions):
        if not isinstance(item, dict):
            issues.append(f"interactions[{idx}] must be an object")
            continue
        itype = str(item.get("type") or "").strip().lower()
        if itype not in TAG_BY_TYPE:
            issues.append(f"interactions[{idx}]: unknown type '{itype}' (valid: {', '.join(sorted(TAG_BY_TYPE))})")
            continue
        iid = str(item.get("id") or f"{poi_id}_{itype}_{idx}")
        if iid in seen_ids:
            issues.append(f"interactions[{idx}]: duplicate interaction id '{iid}'")
        seen_ids.add(iid)

        cd = float(item.get("cooldown", 0.5))
        if cd < 0.0:
            issues.append(f"interactions[{idx}]: cooldown must be >= 0 (got {cd})")
        rng = float(item.get("range", 9.0))
        if rng < 2.0 or rng > 40.0:
            issues.append(f"interactions[{idx}]: range must be in [2, 40] studs (got {rng})")

        if itype == "door":
            style = str(item.get("style") or "hinged").lower()
            if style not in ("hinged", "sliding"):
                issues.append(f"interactions[{idx}]: door style must be 'hinged' or 'sliding' (got '{style}')")
            sz = item.get("size")
            if isinstance(sz, list) and len(sz) == 3:
                w, h = float(sz[0]), float(sz[1])
                if w < MIN_DOOR_WIDTH or h < MIN_DOOR_HEIGHT:
                    issues.append(
                        f"interactions[{idx}]: door size {w}x{h} fails R6/R15 clearance (>= {MIN_DOOR_WIDTH}x{MIN_DOOR_HEIGHT})"
                    )
        elif itype == "elevator":
            stops = item.get("stops")
            if not isinstance(stops, list) or len(stops) < 2:
                issues.append(f"interactions[{idx}]: elevator requires 'stops' with >= 2 floors")
        elif itype == "switch":
            if not str(item.get("target") or "").strip():
                issues.append(f"interactions[{idx}]: switch requires a non-empty 'target' light group name")
        elif itype == "area_trigger":
            if not item.get("bounds") and not item.get("size") and not spec.get("layout"):
                issues.append(f"interactions[{idx}]: area_trigger requires 'size', 'bounds', or a building 'layout'")
    return issues


def _load_layout(spec: dict[str, Any], spec_dir: str = "") -> dict[str, Any] | None:
    layout_ref = spec.get("layout")
    if isinstance(layout_ref, dict):
        return layout_ref
    if isinstance(layout_ref, str) and layout_ref.strip():
        cand = layout_ref
        if not os.path.isabs(cand) and not os.path.isfile(cand) and spec_dir:
            cand = os.path.join(spec_dir, layout_ref)
        if os.path.isfile(cand):
            with open(cand, encoding="utf-8") as fh:
                return json.load(fh)
    return None


def _door_from_layout(
    layout: dict[str, Any],
    door_index: int,
    origin: tuple[float, float, float],
    yaw_deg: float,
) -> tuple[list[float], list[float], float]:
    doors = layout.get("doors") or []
    if door_index < 0 or door_index >= len(doors):
        raise IndexError(f"door_index {door_index} out of range (layout has {len(doors)} door(s))")
    d = doors[door_index]
    facade = str(d.get("facade") or "front").lower()
    off = float(d.get("offset") or 0.0)
    dw = float(d.get("width") or 6.0)
    dh = float(d.get("height") or 9.6)
    floor_idx = int(d.get("floor") or 0)
    fh = float(layout.get("floor_height") or 13.0)
    plinth = float(layout.get("plinth_height") or 0.6)
    bw = float(layout.get("width") or 28.0)
    bd = float(layout.get("depth") or 22.0)

    # building_shell.py places front facade at local Z = -bd/2, back at +bd/2, left at -bw/2, right at +bw/2
    if facade == "front":
        lx, lz, local_yaw = off, -bd * 0.5 + 0.35, 0.0
    elif facade == "back":
        lx, lz, local_yaw = off, bd * 0.5 - 0.35, 180.0
    elif facade == "right":
        lx, lz, local_yaw = bw * 0.5 - 0.35, off, 90.0
    else:  # left
        lx, lz, local_yaw = -bw * 0.5 + 0.35, off, -90.0

    rx, rz = _rotate_xz(lx, lz, yaw_deg)
    wy = origin[1] + plinth + floor_idx * fh + dh * 0.5
    pos = [round(origin[0] + rx, 3), round(wy, 3), round(origin[2] + rz, 3)]
    # Slightly inset inside jambs so door swings/slides cleanly without Z-fighting stone frame
    size = [round(max(MIN_DOOR_WIDTH, dw - 0.3), 3), round(max(MIN_DOOR_HEIGHT, dh - 0.2), 3), 0.36]
    return pos, size, round((yaw_deg + local_yaw) % 360.0, 2)


def compile_poi(spec: dict[str, Any], spec_dir: str = "") -> dict[str, Any]:
    """Compile a POI specification into blueprint-ready interactive `part` steps & metadata."""
    issues = validate_poi_spec(spec)
    if issues:
        return {"status": "fail", "issues": issues, "parts": [], "steps": []}

    poi_id = str(spec.get("id") or spec.get("name"))
    origin_raw = spec.get("origin") or [0.0, 0.0, 0.0]
    origin = (float(origin_raw[0]), float(origin_raw[1]), float(origin_raw[2]))
    yaw_deg = float(spec.get("yaw") or 0.0)
    layout = _load_layout(spec, spec_dir=spec_dir)

    steps: list[dict[str, Any]] = []
    parts_meta: list[dict[str, Any]] = []

    for idx, item in enumerate(spec.get("interactions") or []):
        itype = str(item["type"]).strip().lower()
        tag = TAG_BY_TYPE[itype]
        iid = str(item.get("id") or f"{poi_id}_{itype}_{idx}")
        prompt = str(item.get("prompt") or DEFAULT_PROMPTS[itype])
        action = str(item.get("action") or itype)
        rng = float(item.get("range", 9.0))
        cooldown = float(item.get("cooldown", 0.5))

        attrs: dict[str, Any] = {
            "KitPoiType": itype,
            "KitPoiId": iid,
            "KitPoiGroup": poi_id,
            "KitPoiPrompt": prompt,
            "KitPoiAction": action,
            "KitPoiRange": rng,
            "KitPoiCooldown": cooldown,
            "KitPoiTags": tag,
        }
        if item.get("target"):
            attrs["KitPoiTarget"] = str(item["target"])
        if item.get("mood"):
            attrs["KitPoiMood"] = str(item["mood"])
        if item.get("acoustics"):
            attrs["KitPoiAcoustics"] = str(item["acoustics"])

        part_spec: dict[str, Any]
        if itype == "door":
            style = str(item.get("style") or "hinged").lower()
            attrs["KitPoiDoorStyle"] = style
            attrs["KitPoiOpenAngle"] = float(item.get("open_angle", 92.0))
            attrs["KitPoiSlideStuds"] = float(item.get("slide_studs", 5.2))
            attrs["KitPoiStartsOpen"] = bool(item.get("starts_open", False))

            if item.get("pos") and item.get("size"):
                pos = [float(v) for v in item["pos"]]
                size = [float(v) for v in item["size"]]
                pyaw = float(item.get("yaw", yaw_deg))
            elif layout is not None:
                pos, size, pyaw = _door_from_layout(layout, int(item.get("door_index", 0)), origin, yaw_deg)
            else:
                pos = [origin[0], origin[1] + 4.8, origin[2]]
                size = [5.4, 9.4, 0.36]
                pyaw = yaw_deg

            # Keep start-open doors visually recessed or ajar when requested, default solid wood/glass door leaf
            part_spec = {
                "name": f"PoiDoor_{iid}",
                "pos": pos,
                "size": size,
                "mat": str(item.get("mat") or "door_wood"),
                "collide": not bool(item.get("starts_open", False)),
                "transparency": float(item.get("transparency", 0.0)),
                "tags": [tag],
                "attributes": attrs,
            }
            if abs(pyaw) > 1e-3:
                part_spec["yaw"] = pyaw

        elif itype == "elevator":
            stops = item["stops"]
            attrs["KitPoiStops"] = json.dumps(stops)
            pos = [float(v) for v in (item.get("pos") or [origin[0], origin[1] + 0.5, origin[2]])]
            size = [float(v) for v in (item.get("size") or [6.0, 0.8, 6.0])]
            part_spec = {
                "name": f"PoiElevator_{iid}",
                "pos": pos,
                "size": size,
                "mat": str(item.get("mat") or "metal_trim"),
                "collide": True,
                "tags": [tag],
                "attributes": attrs,
            }

        elif itype == "switch":
            pos = [float(v) for v in (item.get("pos") or [origin[0] + 2.0, origin[1] + 4.6, origin[2]])]
            size = [float(v) for v in (item.get("size") or [0.55, 0.85, 0.22])]
            part_spec = {
                "name": f"PoiSwitch_{iid}",
                "pos": pos,
                "size": size,
                "mat": str(item.get("mat") or "brass_accent"),
                "collide": False,
                "tags": [tag],
                "attributes": attrs,
            }

        elif itype == "terminal":
            pos = [float(v) for v in (item.get("pos") or [origin[0], origin[1] + 3.2, origin[2]])]
            size = [float(v) for v in (item.get("size") or [2.6, 2.2, 1.4])]
            part_spec = {
                "name": f"PoiTerminal_{iid}",
                "pos": pos,
                "size": size,
                "mat": str(item.get("mat") or "metal_trim"),
                "collide": False,
                "transparency": float(item.get("transparency", 1.0)),
                "tags": [tag],
                "attributes": attrs,
            }

        elif itype == "seat":
            pos = [float(v) for v in (item.get("pos") or [origin[0], origin[1] + 1.8, origin[2]])]
            size = [float(v) for v in (item.get("size") or [2.2, 0.5, 2.2])]
            part_spec = {
                "name": f"PoiSeat_{iid}",
                "pos": pos,
                "size": size,
                "mat": str(item.get("mat") or "wood_trim"),
                "collide": False,
                "transparency": float(item.get("transparency", 1.0)),
                "tags": [tag],
                "attributes": attrs,
            }

        else:  # area_trigger
            if item.get("pos") and item.get("size"):
                pos = [float(v) for v in item["pos"]]
                size = [float(v) for v in item["size"]]
            elif layout is not None:
                bw = float(layout.get("width") or 28.0) - 2.4
                bd = float(layout.get("depth") or 22.0) - 2.4
                bh = float(layout.get("floors") or 2) * float(layout.get("floor_height") or 13.0)
                plinth = float(layout.get("plinth_height") or 0.6)
                pos = [round(origin[0], 3), round(origin[1] + plinth + bh * 0.5, 3), round(origin[2], 3)]
                size = [round(bw, 3), round(bh, 3), round(bd, 3)]
            else:
                bounds = item.get("bounds") or [20.0, 12.0, 20.0]
                pos = [origin[0], origin[1] + float(bounds[1]) * 0.5, origin[2]]
                size = [float(v) for v in bounds]

            part_spec = {
                "name": f"PoiArea_{iid}",
                "pos": pos,
                "size": size,
                "mat": str(item.get("mat") or "glass_clear"),
                "collide": False,
                "query": False,
                "castShadow": False,
                "transparency": 1.0,
                "tags": [tag],
                "attributes": attrs,
            }

        steps.append({"part": part_spec})
        parts_meta.append({
            "id": iid,
            "type": itype,
            "tag": tag,
            "prompt": prompt,
            "pos": part_spec["pos"],
            "size": part_spec["size"],
        })

    return {
        "status": "pass",
        "poi_id": poi_id,
        "count": len(steps),
        "interactions": parts_meta,
        "steps": steps,
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="world poi", description="Enterable Building & Area POI Compiler")
    sub = parser.add_subparsers(dest="cmd", required=True)

    p_val = sub.add_parser("validate", help="Validate a POI specification JSON")
    p_val.add_argument("spec")

    p_cmp = sub.add_parser("compile", help="Compile a POI spec into Roblox-ready blueprint part steps")
    p_cmp.add_argument("spec")
    p_cmp.add_argument("--out", default=None)

    args = parser.parse_args(argv)
    if not os.path.isfile(args.spec):
        print(json.dumps({"status": "fail", "summary": f"POI spec not found: {args.spec}"}))
        return 1

    with open(args.spec, encoding="utf-8") as fh:
        spec = json.load(fh)
    spec_dir = os.path.dirname(os.path.abspath(args.spec))

    if args.cmd == "validate":
        issues = validate_poi_spec(spec)
        out = {
            "status": "pass" if not issues else "fail",
            "issues": issues,
            "summary": "POI spec valid" if not issues else f"{len(issues)} issue(s) found",
        }
        print(json.dumps(out))
        return 0 if not issues else 1

    res = compile_poi(spec, spec_dir=spec_dir)
    if args.out and res["status"] == "pass":
        os.makedirs(os.path.dirname(os.path.abspath(args.out)), exist_ok=True)
        with open(args.out, "w", encoding="utf-8", newline="\n") as fh:
            json.dump(res, fh, indent=2)
    print(json.dumps({
        "status": res["status"],
        "poi_id": res.get("poi_id"),
        "count": res.get("count", 0),
        "issues": res.get("issues", []),
        "out": args.out,
        "summary": f"POI '{res.get('poi_id')}': {res.get('count', 0)} interactable(s) compiled"
        if res["status"] == "pass"
        else f"POI validation failed ({len(res.get('issues', []))} issue(s))",
    }))
    return 0 if res["status"] == "pass" else 1


if __name__ == "__main__":
    sys.exit(main())
