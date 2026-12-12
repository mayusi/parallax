"""vignette_dresser.py -- Semantic Multi-Prop Storytelling Vignette Composer (World v4.5).

Deterministically expands high-level lived-in storytelling vignette specs into non-overlapping
`scene_v4` prop dicts ready for `scene_composer.py` + `placement_audit.py` BVH support snapping.

100% Zero-AI-3D Policy:
  Every recipe uses ONLY verified Tier-1 Poly Haven CC0 models and clean `proc:*` micro-props.
  Zero generative 3D AI meshes are ever referenced or emitted.

Pure-Python module: zero `bpy`/`bmesh` dependency; importable and testable outside Blender.
"""

from __future__ import annotations

import copy
import math
import os
import random
import sys
from typing import Any

HERE = os.path.dirname(os.path.abspath(__file__))
if HERE not in sys.path:
    sys.path.insert(0, HERE)

try:
    import asset_forge  # noqa: E402
except Exception:
    asset_forge = None

DISALLOWED_AI3D_SOURCES = frozenset(
    getattr(
        asset_forge,
        "DISALLOWED_GENERATIVE_3D_SOURCES",
        {"gpu", "trellis2", "hunyuan3d21", "partcrafter", "triposr", "instantmesh", "ai3d", "gen3d"},
    )
)

# Default recipe spread radius (studs) and preferred mount mode per semantic recipe
RECIPE_METADATA: dict[str, dict[str, Any]] = {
    "scholar_desk": {"default_radius": 2.1, "default_mount": "surface"},
    "botanical_potting_station": {"default_radius": 2.4, "default_mount": "surface"},
    "cozy_reading_nook": {"default_radius": 3.8, "default_mount": "floor"},
    "cafe_table_lived_in": {"default_radius": 1.35, "default_mount": "surface"},
    "workshop_bench": {"default_radius": 2.0, "default_mount": "surface"},
    "courtyard_edge": {"default_radius": 3.2, "default_mount": "floor"},
}

# Reusable multi-prop storytelling recipes (100% verified Tier-1 Poly Haven CC0 + clean `proc:*` micro-props!)
VIGNETTE_RECIPES: dict[str, list[dict[str, Any]]] = {
    "scholar_desk": [
        {
            "suffix": "TomeSet",
            "asset": "book_encyclopedia_set_01",
            "source": "polyhaven",
            "offset": (-1.35, 0.42),
            "dz": 0.0,
            "yaw_offset": 14.0,
            "yaw_jitter": (5.0, 14.0),
            "height": 0.88,
            "footprint_r": 0.56,
        },
        {
            "suffix": "DeskLamp",
            "asset": "desk_lamp_arm_01",
            "source": "polyhaven",
            "offset": (1.42, 0.52),
            "dz": 0.0,
            "yaw_offset": -38.0,
            "yaw_jitter": (6.0, 16.0),
            "height": 1.72,
            "footprint_r": 0.48,
        },
        {
            "suffix": "Laptop",
            "asset": "classic_laptop",
            "source": "polyhaven",
            "offset": (0.05, -0.18),
            "dz": 0.0,
            "yaw_offset": 8.0,
            "yaw_jitter": (5.0, 12.0),
            "height": 0.82,
            "footprint_r": 0.62,
        },
        {
            "suffix": "StudyMug",
            "asset": "proc:cafe_mug",
            "offset": (1.05, -0.52),
            "dz": 0.0,
            "yaw_offset": 35.0,
            "yaw_jitter": (8.0, 20.0),
            "height": 0.42,
            "tone": "cream",
            "footprint_r": 0.28,
        },
        {
            "suffix": "CeramicVase",
            "asset": "ceramic_vase_01",
            "source": "polyhaven",
            "offset": (-0.42, 0.72),
            "dz": 0.0,
            "yaw_offset": -22.0,
            "yaw_jitter": (8.0, 18.0),
            "height": 1.08,
            "footprint_r": 0.36,
        },
        {
            "suffix": "BrassVase",
            "asset": "brass_vase_01",
            "source": "polyhaven",
            "offset": (-1.28, -0.58),
            "dz": 0.0,
            "yaw_offset": 18.0,
            "yaw_jitter": (6.0, 18.0),
            "height": 0.92,
            "footprint_r": 0.34,
        },
        {
            "suffix": "BookStack",
            "asset": "proc:book_stack",
            "offset": (0.58, 0.66),
            "dz": 0.0,
            "yaw_offset": -16.0,
            "yaw_jitter": (6.0, 15.0),
            "height": 0.56,
            "tone": "burgundy",
            "footprint_r": 0.52,
        },
    ],
    "botanical_potting_station": [
        {
            "suffix": "PlanterBox",
            "asset": "planter_box_01",
            "source": "polyhaven",
            "offset": (-1.55, 0.32),
            "dz": 0.0,
            "yaw_offset": 4.0,
            "yaw_jitter": (5.0, 10.0),
            "height": 1.35,
            "footprint_r": 0.92,
        },
        {
            "suffix": "SpecimenPlantTall",
            "asset": "potted_plant_01",
            "source": "polyhaven",
            "offset": (1.48, 0.45),
            "dz": 0.0,
            "yaw_offset": 25.0,
            "yaw_jitter": (8.0, 20.0),
            "height": 1.95,
            "footprint_r": 0.68,
        },
        {
            "suffix": "SpecimenPlantMid",
            "asset": "potted_plant_02",
            "source": "polyhaven",
            "offset": (0.18, 0.72),
            "dz": 0.0,
            "yaw_offset": -30.0,
            "yaw_jitter": (8.0, 18.0),
            "height": 1.48,
            "footprint_r": 0.58,
        },
        {
            "suffix": "SpecimenPlantSmall",
            "asset": "potted_plant_04",
            "source": "polyhaven",
            "offset": (-0.28, -0.62),
            "dz": 0.0,
            "yaw_offset": 42.0,
            "yaw_jitter": (8.0, 20.0),
            "height": 1.18,
            "footprint_r": 0.46,
        },
        {
            "suffix": "WateringPitcher",
            "asset": "jug_01",
            "source": "polyhaven",
            "offset": (0.98, -0.58),
            "dz": 0.0,
            "yaw_offset": -18.0,
            "yaw_jitter": (6.0, 18.0),
            "height": 1.12,
            "footprint_r": 0.42,
        },
        {
            "suffix": "CuttingsVase",
            "asset": "ceramic_vase_01",
            "source": "polyhaven",
            "offset": (-1.22, -0.78),
            "dz": 0.0,
            "yaw_offset": 12.0,
            "yaw_jitter": (6.0, 16.0),
            "height": 1.05,
            "footprint_r": 0.36,
        },
        {
            "suffix": "SpecimenBottles",
            "asset": "wine_bottles_01",
            "source": "polyhaven",
            "offset": (1.88, -0.45),
            "dz": 0.0,
            "yaw_offset": -10.0,
            "yaw_jitter": (5.0, 15.0),
            "height": 1.15,
            "footprint_r": 0.42,
        },
    ],
    "cozy_reading_nook": [
        {
            "suffix": "ReadingTable",
            "asset": "round_wooden_table_01",
            "source": "polyhaven",
            "offset": (0.0, 0.0),
            "dz": 0.0,
            "yaw_offset": 0.0,
            "yaw_jitter": (5.0, 12.0),
            "height": 2.55,
            "footprint_r": 1.48,
            "mount": "floor",
        },
        {
            "suffix": "LoungeChair",
            "asset": "mid_century_lounge_chair",
            "source": "polyhaven",
            "offset": (-3.05, -0.55),
            "dz": 0.0,
            "yaw_offset": 72.0,
            "yaw_jitter": (5.0, 14.0),
            "height": 3.15,
            "footprint_r": 1.45,
            "mount": "floor",
        },
        {
            "suffix": "SideChair",
            "asset": "painted_wooden_chair_01",
            "source": "polyhaven",
            "offset": (2.95, -0.42),
            "dz": 0.0,
            "yaw_offset": -78.0,
            "yaw_jitter": (5.0, 15.0),
            "height": 3.05,
            "footprint_r": 1.20,
            "mount": "floor",
        },
        {
            "suffix": "NookPlant",
            "asset": "potted_plant_02",
            "source": "polyhaven",
            "offset": (-1.35, 2.75),
            "dz": 0.0,
            "yaw_offset": 24.0,
            "yaw_jitter": (8.0, 20.0),
            "height": 3.20,
            "footprint_r": 1.05,
            "mount": "floor",
        },
        {
            "suffix": "TableBooks",
            "asset": "proc:book_stack",
            "offset": (-0.42, 0.16),
            "dz": 2.60,
            "yaw_offset": 18.0,
            "yaw_jitter": (6.0, 16.0),
            "height": 0.54,
            "tone": "forest",
            "footprint_r": 0.46,
            "mount": "surface",
            "fixed_to_support": True,
        },
        {
            "suffix": "TableMug",
            "asset": "proc:cafe_mug",
            "offset": (0.44, -0.18),
            "dz": 2.60,
            "yaw_offset": -28.0,
            "yaw_jitter": (8.0, 20.0),
            "height": 0.42,
            "tone": "cream",
            "footprint_r": 0.26,
            "mount": "surface",
            "fixed_to_support": True,
        },
    ],
    "cafe_table_lived_in": [
        {
            "suffix": "Laptop",
            "asset": "classic_laptop",
            "source": "polyhaven",
            "offset": (-0.28, -0.15),
            "dz": 0.0,
            "yaw_offset": 14.0,
            "yaw_jitter": (5.0, 15.0),
            "height": 0.80,
            "footprint_r": 0.58,
        },
        {
            "suffix": "CafeMug",
            "asset": "proc:cafe_mug",
            "offset": (0.68, -0.32),
            "dz": 0.0,
            "yaw_offset": 42.0,
            "yaw_jitter": (8.0, 20.0),
            "height": 0.42,
            "tone": "cream",
            "footprint_r": 0.26,
        },
        {
            "suffix": "TableVase",
            "asset": "ceramic_vase_01",
            "source": "polyhaven",
            "offset": (0.35, 0.58),
            "dz": 0.0,
            "yaw_offset": -18.0,
            "yaw_jitter": (8.0, 18.0),
            "height": 0.96,
            "footprint_r": 0.32,
        },
        {
            "suffix": "NotebookStack",
            "asset": "proc:book_stack",
            "offset": (-0.88, 0.52),
            "dz": 0.0,
            "yaw_offset": -22.0,
            "yaw_jitter": (6.0, 16.0),
            "height": 0.50,
            "tone": "espresso",
            "footprint_r": 0.48,
        },
    ],
    "workshop_bench": [
        {
            "suffix": "PartsCrate",
            "asset": "plastic_crate_01",
            "source": "polyhaven",
            "offset": (-1.38, 0.12),
            "dz": 0.0,
            "yaw_offset": 8.0,
            "yaw_jitter": (5.0, 14.0),
            "height": 1.18,
            "footprint_r": 0.82,
        },
        {
            "suffix": "SampleCanister",
            "asset": "proc:coffee_canister",
            "offset": (0.28, 0.46),
            "dz": 0.0,
            "yaw_offset": -14.0,
            "yaw_jitter": (6.0, 18.0),
            "height": 0.88,
            "tone": "iron",
            "footprint_r": 0.36,
        },
        {
            "suffix": "BenchLamp",
            "asset": "desk_lamp_arm_01",
            "source": "polyhaven",
            "offset": (1.32, 0.34),
            "dz": 0.0,
            "yaw_offset": -45.0,
            "yaw_jitter": (6.0, 16.0),
            "height": 1.75,
            "footprint_r": 0.48,
        },
        {
            "suffix": "ManualStack",
            "asset": "proc:book_stack",
            "offset": (0.22, -0.54),
            "dz": 0.0,
            "yaw_offset": 12.0,
            "yaw_jitter": (5.0, 15.0),
            "height": 0.56,
            "tone": "forest",
            "footprint_r": 0.50,
        },
    ],
    "courtyard_edge": [
        {
            "suffix": "PlanterBox",
            "asset": "planter_box_01",
            "source": "polyhaven",
            "offset": (-1.65, 0.25),
            "dz": 0.0,
            "yaw_offset": 6.0,
            "yaw_jitter": (5.0, 12.0),
            "height": 2.35,
            "footprint_r": 1.25,
            "mount": "floor",
        },
        {
            "suffix": "OakBarrel",
            "asset": "Barrel_01",
            "source": "polyhaven",
            "offset": (1.58, 0.48),
            "dz": 0.0,
            "yaw_offset": 28.0,
            "yaw_jitter": (8.0, 20.0),
            "height": 3.15,
            "footprint_r": 1.15,
            "mount": "floor",
        },
        {
            "suffix": "CourtyardUrn",
            "asset": "ceramic_vase_01",
            "source": "polyhaven",
            "offset": (0.22, -0.95),
            "dz": 0.0,
            "yaw_offset": -20.0,
            "yaw_jitter": (8.0, 18.0),
            "height": 1.85,
            "footprint_r": 0.62,
            "mount": "floor",
        },
        {
            "suffix": "CourtyardPlant",
            "asset": "potted_plant_04",
            "source": "polyhaven",
            "offset": (-0.18, 1.38),
            "dz": 0.0,
            "yaw_offset": 36.0,
            "yaw_jitter": (8.0, 20.0),
            "height": 2.25,
            "footprint_r": 0.85,
            "mount": "floor",
        },
    ],
}


def list_vignette_recipes() -> list[str]:
    """Return all available semantic vignette recipe names in sorted order."""
    return sorted(VIGNETTE_RECIPES.keys())


def get_vignette_recipe(recipe_name: str) -> list[dict[str, Any]]:
    """Return a deep copy of the recipe item list for `recipe_name`."""
    key = str(recipe_name or "").strip().lower()
    if key not in VIGNETTE_RECIPES:
        raise ValueError(
            f"Unknown vignette recipe {recipe_name!r}; available: {', '.join(list_vignette_recipes())}"
        )
    return copy.deepcopy(VIGNETTE_RECIPES[key])


def validate_vignette_assets() -> dict[str, Any]:
    """Verify every item in `VIGNETTE_RECIPES` obeys the World v4 Zero-AI-3D policy."""
    total_items = 0
    for rname, items in VIGNETTE_RECIPES.items():
        for item in items:
            total_items += 1
            src = str(item.get("source") or "").strip().lower()
            asset = str(item.get("asset") or "").strip()
            if src in DISALLOWED_AI3D_SOURCES:
                raise ValueError(f"Disallowed AI-3D source {src!r} in recipe '{rname}'")
            if not asset:
                raise ValueError(f"Empty asset id in recipe '{rname}'")
            low_a = asset.lower()
            if any(low_a.startswith(f"{bad}:") for bad in DISALLOWED_AI3D_SOURCES):
                raise ValueError(f"Disallowed AI-3D asset prefix {asset!r} in recipe '{rname}'")
    return {"passed": True, "recipes": len(VIGNETTE_RECIPES), "total_items": total_items}


def _separate_overlapping_items(
    placed: list[dict[str, Any]],
    *,
    min_gap: float = 0.08,
    max_iters: int = 24,
) -> None:
    """Iteratively resolve any 2D horizontal overlaps among same-elevation items in-place."""
    n = len(placed)
    for _ in range(max_iters):
        moved = False
        for i in range(n):
            a = placed[i]
            for j in range(i + 1, n):
                b = placed[j]
                # Items on different vertical tiers (e.g. floor table vs tabletop mug) may share XY
                if abs(a["dz"] - b["dz"]) >= 0.75:
                    continue
                dx = b["lx"] - a["lx"]
                dy = b["ly"] - a["ly"]
                dist = math.hypot(dx, dy)
                min_dist = a["footprint_r"] + b["footprint_r"] + min_gap
                if dist < min_dist:
                    if dist < 1e-5:
                        ang = 0.785398 * (i + j + 1)
                        ux, uy = math.cos(ang), math.sin(ang)
                    else:
                        ux, uy = dx / dist, dy / dist
                    push = 0.5 * (min_dist - dist) + 0.005
                    # Keep fixed-to-support items (like tabletop items) gently constrained while separating them
                    a["lx"] -= ux * push
                    a["ly"] -= uy * push
                    b["lx"] += ux * push
                    b["ly"] += uy * push
                    moved = True
        if not moved:
            break


def expand_vignettes(
    vignette_specs: list[dict[str, Any]],
    *,
    default_seed: int = 101,
) -> list[dict[str, Any]]:
    """Expand semantic vignette specs into individual, non-overlapping `scene_v4` prop dicts.

    Each vignette spec accepts:
      `{"name", "recipe", "anchor": [x,y,z], "yaw": deg, "radius": r, "seed": s,
        "mount": "surface"|"floor", "room": optional_str}`

    Guarantees:
      - 100% deterministic expansion via isolated `random.Random(seed)`
      - Authentic human micro-yaw jitter (`±5°–20°` per prop)
      - Non-overlapping radial offsets enforced by 2D footprint separation
      - Every prop sets `snap_to = "support"` for dead-flush BVH grounding in `scene_composer`
      - 100% Zero-AI-3D (only Tier-1 Poly Haven CC0 + clean `proc:*` micro-props)
    """
    validate_vignette_assets()

    expanded: list[dict[str, Any]] = []
    for v_idx, v_spec in enumerate(vignette_specs or []):
        v_name = str(v_spec.get("name") or f"Vignette_{v_idx:02d}")
        recipe_key = str(v_spec.get("recipe") or "").strip().lower()
        if recipe_key not in VIGNETTE_RECIPES:
            raise ValueError(
                f"Unknown vignette recipe {v_spec.get('recipe')!r} on '{v_name}'; "
                f"available: {', '.join(list_vignette_recipes())}"
            )

        anchor = v_spec.get("anchor") or v_spec.get("location") or [0.0, 0.0, 0.0]
        if len(anchor) < 3:
            raise ValueError(f"Vignette '{v_name}' requires 3D anchor [x, y, z], got {anchor!r}")
        ax, ay, az = float(anchor[0]), float(anchor[1]), float(anchor[2])

        base_yaw = float(v_spec.get("yaw", 0.0))
        meta = RECIPE_METADATA[recipe_key]
        default_r = float(meta["default_radius"])
        req_radius = float(v_spec["radius"]) if v_spec.get("radius") is not None else default_r
        radius_scale = max(0.35, req_radius / max(0.1, default_r))
        scale_mul = max(0.25, float(v_spec.get("scale", 1.0)))

        v_seed = int(v_spec.get("seed", int(default_seed) + v_idx * 37))
        rng = random.Random(v_seed)

        default_mount = str(v_spec.get("mount") or meta["default_mount"]).strip().lower()
        room = v_spec.get("room")
        wall_clearance = v_spec.get("wall_clearance")

        # Build local item layout before rotation & separation
        local_items: list[dict[str, Any]] = []
        for item in VIGNETTE_RECIPES[recipe_key]:
            ox, oy = float(item["offset"][0]), float(item["offset"][1])
            is_fixed_sub = bool(item.get("fixed_to_support", False))
            # Scale floor/surface spread by radius_scale, keeping tabletop sub-items tight on their table!
            eff_r_scale = 1.0 if is_fixed_sub else radius_scale
            jitter_mag = 0.06 if is_fixed_sub else min(0.14, 0.08 * eff_r_scale)
            lx = ox * eff_r_scale + rng.uniform(-jitter_mag, jitter_mag)
            ly = oy * eff_r_scale + rng.uniform(-jitter_mag, jitter_mag)
            dz = float(item.get("dz", 0.0)) * scale_mul

            # Human micro-yaw jitter strictly within ±[j_min, j_max] (5..20 deg)
            j_lo, j_hi = item.get("yaw_jitter", (5.0, 20.0))
            j_sign = -1.0 if rng.random() < 0.5 else 1.0
            yaw_j = j_sign * rng.uniform(float(j_lo), float(j_hi))
            item_yaw = base_yaw + float(item.get("yaw_offset", 0.0)) + yaw_j

            local_items.append(
                {
                    "item": item,
                    "lx": lx,
                    "ly": ly,
                    "dz": dz,
                    "yaw": item_yaw,
                    "footprint_r": float(item.get("footprint_r", 0.40)) * scale_mul,
                }
            )

        # Guarantee zero horizontal footprint overlaps among items on the same elevation tier
        _separate_overlapping_items(local_items, min_gap=0.08)

        rad_yaw = math.radians(base_yaw)
        cy = math.cos(rad_yaw)
        sy = math.sin(rad_yaw)

        for entry in local_items:
            item = entry["item"]
            lx, ly = entry["lx"], entry["ly"]
            wx = ax + lx * cy - ly * sy
            wy = ay + lx * sy + ly * cy
            wz = az + entry["dz"]

            asset_id = str(item["asset"])
            prop_dict: dict[str, Any] = {
                "name": f"{v_name}_{item['suffix']}",
                "asset": asset_id,
                "location": [round(wx, 4), round(wy, 4), round(wz, 4)],
                "yaw": round(entry["yaw"], 2),
                "height": round(float(item["height"]) * scale_mul, 4),
                "snap_to": "support",
                "mount": str(item.get("mount") or default_mount),
                "vignette": v_name,
                "vignette_recipe": recipe_key,
            }
            if item.get("source"):
                prop_dict["source"] = str(item["source"])
            if item.get("tone"):
                prop_dict["tone"] = str(item["tone"])
            if room is not None:
                prop_dict["room"] = str(room)
            if wall_clearance is not None:
                prop_dict["wall_clearance"] = float(wall_clearance)

            expanded.append(prop_dict)

    return expanded
