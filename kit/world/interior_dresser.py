"""interior_dresser.py — Semantic room-role furnishing & clustered street dressing.

Transforms bare floor shells and flat street lanes into lived-in scenes by placing cohesive
wall anchors, centerpiece clusters, and curated street vignettes while strictly honoring
doorway aprons, >= 4.0-stud interior walk paths, and >= 7.5-stud street footpaths.
"""

import json
import math
import os
import random
import sys


CATALOG_PATH = os.path.join(os.path.dirname(os.path.abspath(__file__)), "furnish_catalog.json")

_DEFAULT_STYLE_PALETTES = {
    "medieval_stone": {"wood": [112, 74, 46], "metal": [72, 76, 82], "fabric": [156, 46, 46], "stone": [128, 122, 114], "fire": [255, 148, 62], "mat_wood": "WoodPlanks", "mat_stone": "Cobblestone", "mat_metal": "Metal", "mat_fabric": "Fabric", "mat_fire": "Neon"},
    "japanese_timber": {"wood": [148, 104, 62], "metal": [48, 46, 46], "fabric": [42, 74, 116], "stone": [112, 112, 108], "fire": [255, 178, 86], "mat_wood": "Wood", "mat_stone": "Slate", "mat_metal": "Metal", "mat_fabric": "Fabric", "mat_fire": "Neon"},
    "cyberpunk_concrete": {"wood": [68, 74, 82], "metal": [46, 52, 62], "fabric": [18, 198, 224], "stone": [84, 88, 96], "fire": [0, 232, 255], "mat_wood": "Metal", "mat_stone": "Concrete", "mat_metal": "Metal", "mat_fabric": "SmoothPlastic", "mat_fire": "Neon"},
    "modern_urban": {"wood": [132, 96, 66], "metal": [62, 66, 74], "fabric": [58, 104, 134], "stone": [164, 160, 154], "fire": [255, 224, 156], "mat_wood": "Wood", "mat_stone": "SmoothPlastic", "mat_metal": "Metal", "mat_fabric": "Fabric", "mat_fire": "Neon"},
    "desert_sandstone": {"wood": [126, 86, 52], "metal": [168, 128, 62], "fabric": [184, 84, 42], "stone": [196, 166, 122], "fire": [255, 164, 68], "mat_wood": "Wood", "mat_stone": "Sandstone", "mat_metal": "Metal", "mat_fabric": "Fabric", "mat_fire": "Neon"},
    "scifi_industrial": {"wood": [92, 100, 110], "metal": [64, 72, 82], "fabric": [212, 148, 38], "stone": [114, 122, 132], "fire": [86, 224, 255], "mat_wood": "Metal", "mat_stone": "DiamondPlate", "mat_metal": "Metal", "mat_fabric": "SmoothPlastic", "mat_fire": "Neon"},
}

_DEFAULT_ROOM_ROLES = {
    "tavern": {"wall": ["CounterBar", "CaskRack", "Hearth"], "center": "DiningCluster"},
    "bedroom": {"wall": ["Bed", "Wardrobe", "Chest"], "center": "RugCluster"},
    "study": {"wall": ["Desk", "Bookshelf", "Cabinet"], "center": "ReadingCluster"},
    "smithy": {"wall": ["ForgeHearth", "QuenchTrough", "WeaponRack"], "center": "AnvilCluster"},
    "shop": {"wall": ["ShopCounter", "DisplayShelf", "CrateStack"], "center": "BrowseCluster"},
    "shrine": {"wall": ["Altar", "Brazier", "BannerStand"], "center": "OfferingCluster"},
    "guardroom": {"wall": ["WeaponRack", "ArmorStand", "Locker"], "center": "BriefingCluster"},
    "kitchen": {"wall": ["PrepCounter", "Hearth", "LarderShelf"], "center": "PrepTableCluster"},
    "hall": {"wall": ["BannerStand", "Hearth", "BenchRow"], "center": "BanquetCluster"},
    "storage": {"wall": ["ShelfRack", "BarrelGroup", "CrateStack"], "center": "PalletCluster"},
    "office": {"wall": ["ExecutiveDesk", "FilingCabinet", "Bookshelf"], "center": "MeetingCluster"},
    "apartment": {"wall": ["Sofa", "Kitchenette", "Bookshelf"], "center": "CoffeeCluster"},
}

# Footprint templates: (sx, sy, sz, collide, kind_role, tone_key)
_DEFAULT_WALL_ITEMS = {
    "CounterBar": (9.0, 3.6, 2.6, True, "anchor", "wood"),
    "CaskRack": (5.5, 4.2, 2.4, True, "storage", "wood"),
    "Hearth": (6.0, 5.5, 2.6, True, "anchor", "stone"),
    "Bed": (4.6, 2.4, 6.8, True, "anchor", "fabric"),
    "Wardrobe": (4.2, 6.2, 2.2, True, "storage", "wood"),
    "Chest": (3.2, 2.0, 2.0, True, "storage", "wood"),
    "Desk": (5.2, 2.8, 2.6, True, "anchor", "wood"),
    "Bookshelf": (5.0, 6.4, 1.8, True, "storage", "wood"),
    "Cabinet": (3.8, 5.4, 2.0, True, "storage", "wood"),
    "ForgeHearth": (6.4, 5.2, 3.2, True, "anchor", "stone"),
    "QuenchTrough": (3.6, 2.2, 2.0, True, "utility", "metal"),
    "WeaponRack": (4.4, 5.0, 1.6, True, "decor", "metal"),
    "ShopCounter": (7.6, 3.4, 2.4, True, "anchor", "wood"),
    "DisplayShelf": (5.4, 5.4, 1.8, True, "storage", "wood"),
    "CrateStack": (3.8, 3.2, 2.4, True, "clutter", "wood"),
    "Altar": (6.0, 3.4, 2.8, True, "anchor", "stone"),
    "Brazier": (2.2, 3.4, 2.2, True, "light", "metal"),
    "BannerStand": (2.2, 6.2, 1.4, True, "decor", "fabric"),
    "ArmorStand": (2.0, 5.4, 1.8, True, "decor", "metal"),
    "Locker": (4.0, 6.0, 2.0, True, "storage", "metal"),
    "PrepCounter": (6.8, 3.2, 2.4, True, "anchor", "wood"),
    "LarderShelf": (4.8, 5.8, 1.8, True, "storage", "wood"),
    "BenchRow": (5.6, 1.8, 1.8, True, "seating", "wood"),
    "ShelfRack": (6.0, 6.0, 2.2, True, "storage", "wood"),
    "BarrelGroup": (3.4, 2.8, 2.2, True, "clutter", "wood"),
    "ExecutiveDesk": (6.2, 2.8, 3.0, True, "anchor", "wood"),
    "FilingCabinet": (3.2, 4.8, 2.0, True, "storage", "metal"),
    "Sofa": (6.8, 2.8, 2.8, True, "seating", "fabric"),
    "Kitchenette": (7.0, 3.4, 2.4, True, "anchor", "wood"),
}

_DEFAULT_STREET_CLUSTERS = {
    "footpath_min_width": 7.5,
    "band_margin": 2.4,
    "slot_spacing": 22.0,
    "cluster_pad": 0.4,
    "keepout_pad": 0.1,
    "zfight_min_gap": 0.02,
    "order": ["market_stall", "seating_nook", "cargo_stack", "lantern_post"],
    "clusters": {
        "market_stall": [
            {"name": "StallCounter", "offset_t": 0.0, "offset_n": 0.0, "y_offset": 1.6, "size": [5.0, 3.2, 2.2], "tone": "wood", "collide": True, "cast_shadow": True, "role": "street_vignette"},
            {"name": "StallCanopy", "offset_t": 0.0, "offset_n": 0.0, "y_offset": 5.6, "size": [5.6, 0.3, 3.0], "tone": "fabric", "collide": False, "cast_shadow": False, "role": "decor_clutter"},
            {"name": "StallCrate", "offset_t": 3.8, "offset_n": 0.0, "y_offset": 0.8, "size": [1.8, 1.6, 1.8], "tone": "wood", "collide": True, "cast_shadow": True, "role": "street_vignette"},
        ],
        "seating_nook": [
            {"name": "StreetBench", "offset_t": 0.0, "offset_n": 0.0, "y_offset": 0.9, "size": [4.2, 1.8, 1.6], "tone": "wood", "collide": True, "cast_shadow": True, "role": "street_vignette"},
            {"name": "PlanterBox", "offset_t": 3.4, "offset_n": 0.0, "y_offset": 1.0, "size": [1.6, 2.0, 1.6], "tone": "stone", "collide": True, "cast_shadow": True, "role": "street_vignette"},
        ],
        "cargo_stack": [
            {"name": "CargoCrateA", "offset_t": 0.0, "offset_n": 0.0, "y_offset": 1.1, "size": [2.4, 2.2, 2.4], "tone": "wood", "collide": True, "cast_shadow": True, "role": "street_vignette"},
            {"name": "CargoBarrel", "offset_t": 2.5, "offset_n": 0.0, "y_offset": 0.95, "size": [1.6, 1.9, 1.6], "tone": "metal", "mat_tone": "wood", "collide": True, "cast_shadow": True, "role": "street_vignette"},
            {"name": "CargoTarp", "offset_t": 0.0, "offset_n": 0.0, "y_offset": 2.31, "size": [2.0, 0.14, 2.0], "tone": "fabric", "collide": False, "cast_shadow": False, "role": "decor_clutter"},
        ],
        "lantern_post": [
            {"name": "LampPost", "offset_t": 0.0, "offset_n": 0.0, "y_offset": 5.0, "size": [1.0, 10.0, 1.0], "tone": "metal", "collide": True, "cast_shadow": True, "role": "street_vignette"},
            {"name": "LampLantern", "offset_t": 0.0, "offset_n": 0.0, "y_offset": 10.45, "size": [1.4, 0.8, 1.4], "tone": "fire", "collide": False, "cast_shadow": False, "role": "decor_clutter"},
        ],
    },
}


def load_catalog(path=None):
    """Load shared furnish catalog JSON (palettes, room roles, street clusters, prop meshes) with defaults."""
    target = path or CATALOG_PATH
    raw = {}
    if target and os.path.isfile(target):
        try:
            with open(target, encoding="utf-8") as fh:
                parsed = json.load(fh)
                if isinstance(parsed, dict):
                    raw = parsed
        except (OSError, ValueError):
            raw = {}

    styles = dict(_DEFAULT_STYLE_PALETTES)
    if isinstance(raw.get("styles"), dict):
        for k, v in raw["styles"].items():
            if isinstance(v, dict):
                merged = dict(_DEFAULT_STYLE_PALETTES.get(k, _DEFAULT_STYLE_PALETTES["medieval_stone"]))
                merged.update(v)
                styles[k] = merged

    room_roles = dict(_DEFAULT_ROOM_ROLES)
    if isinstance(raw.get("room_roles"), dict):
        for k, v in raw["room_roles"].items():
            if isinstance(v, dict) and "wall" in v and "center" in v:
                room_roles[k] = v

    wall_items = dict(_DEFAULT_WALL_ITEMS)
    if isinstance(raw.get("wall_items"), dict):
        for k, v in raw["wall_items"].items():
            if isinstance(v, dict) and isinstance(v.get("size"), list) and len(v["size"]) == 3:
                sx, sy, sz = [float(x) for x in v["size"]]
                wall_items[k] = (sx, sy, sz, bool(v.get("collide", True)), str(v.get("role", "furniture")), str(v.get("tone", "wood")))

    street_clusters = dict(_DEFAULT_STREET_CLUSTERS)
    if isinstance(raw.get("street_clusters"), dict):
        street_clusters.update(raw["street_clusters"])

    prop_meshes = raw.get("prop_meshes") if isinstance(raw.get("prop_meshes"), dict) else {}

    return {
        "styles": styles,
        "room_roles": room_roles,
        "wall_items": wall_items,
        "street_clusters": street_clusters,
        "prop_meshes": prop_meshes,
    }


_CATALOG = load_catalog()
STYLE_PALETTES = _CATALOG["styles"]
ROOM_ROLES = _CATALOG["room_roles"]
_WALL_ITEMS = _CATALOG["wall_items"]
STREET_CLUSTERS = _CATALOG["street_clusters"]
PROP_MESHES = _CATALOG["prop_meshes"]


def _yaw_matrix(deg):
    rad = math.radians(float(deg))
    c, sn = math.cos(rad), math.sin(rad)
    if float(deg) % 90.0 == 0.0:
        c, sn = float(round(c)), float(round(sn))
    return [[c, 0.0, sn], [0.0, 1.0, 0.0], [-sn, 0.0, c]]


def _rect_aabb_part(part):
    px, _, pz = part["pos"]
    sx, _, sz = part["size"]
    r = part.get("rot") or [[1, 0, 0], [0, 1, 0], [0, 0, 1]]
    hx = abs(r[0][0]) * (sx * 0.5) + abs(r[0][2]) * (sz * 0.5)
    hz = abs(r[2][0]) * (sx * 0.5) + abs(r[2][2]) * (sz * 0.5)
    return (px - hx, pz - hz, px + hx, pz + hz)


def _rects_overlap(a, b, pad=0.0):
    return (a[0] < b[2] + pad) and (a[2] > b[0] - pad) and (a[1] < b[3] + pad) and (a[3] > b[1] - pad)


def _rect_inside(inner, outer, margin=0.25):
    return (
        inner[0] >= outer[0] + margin
        and inner[2] <= outer[2] - margin
        and inner[1] >= outer[1] + margin
        and inner[3] <= outer[3] - margin
    )


def build_room_keepouts(room, walk_width=4.5, door_pad_depth=4.5):
    """Build 2D (x0, z0, x1, z1) clearance rects for doors, walk lanes, and stairs."""
    cx, cy, cz = [float(v) for v in (room.get("center") or [0.0, 0.0, 0.0])]
    rw, _, rd = [float(v) for v in (room.get("size") or [24.0, 12.0, 20.0])]
    hx, hz = rw / 2.0, rd / 2.0
    keepouts = []

    hw_lane = max(2.0, float(walk_width) * 0.5)
    for idx, door in enumerate(room.get("doors") or []):
        side = str(door.get("side") or "S").upper()
        off = float(door.get("offset") or 0.0)
        dw = float(door.get("width") or 5.0)
        pad_w = dw * 0.5 + 1.0
        if side == "N":
            apron = (cx + off - pad_w, cz - hz, cx + off + pad_w, cz - hz + door_pad_depth)
            lane = (min(cx, cx + off) - hw_lane, cz - hz, max(cx, cx + off) + hw_lane, cz + hw_lane)
        elif side == "S":
            apron = (cx + off - pad_w, cz + hz - door_pad_depth, cx + off + pad_w, cz + hz)
            lane = (min(cx, cx + off) - hw_lane, cz - hw_lane, max(cx, cx + off) + hw_lane, cz + hz)
        elif side == "W":
            apron = (cx - hx, cz + off - pad_w, cx - hx + door_pad_depth, cz + off + pad_w)
            lane = (cx - hx, min(cz, cz + off) - hw_lane, cx + hw_lane, max(cz, cz + off) + hw_lane)
        else:  # E
            apron = (cx + hx - door_pad_depth, cz + off - pad_w, cx + hx, cz + off + pad_w)
            lane = (cx - hw_lane, min(cz, cz + off) - hw_lane, cx + hx, max(cz, cz + off) + hw_lane)
        keepouts.append({"name": f"door_{idx}_apron", "rect": apron})
        keepouts.append({"name": f"door_{idx}_lane", "rect": lane})

    for idx, st in enumerate(room.get("stairs") or []):
        sp = st["pos"]
        ss = st["size"]
        keepouts.append({
            "name": f"stair_{idx}",
            "rect": (sp[0] - ss[0] * 0.5 - 1.5, sp[2] - ss[2] * 0.5 - 1.5,
                     sp[0] + ss[0] * 0.5 + 1.5, sp[2] + ss[2] * 0.5 + 1.5),
        })

    if not keepouts:
        # Always reserve a >= 4-stud primary spine across rooms without explicit doors
        keepouts.append({"name": "default_spine", "rect": (cx - hw_lane, cz - hz, cx + hw_lane, cz + hz)})

    return keepouts


def _resolve_tone(pal, tone, mat_tone=None):
    color = pal.get(tone) or pal["wood"]
    mk = mat_tone or tone
    if mk == "stone":
        mat = pal.get("mat_stone", "Cobblestone")
    elif mk == "metal":
        mat = pal.get("mat_metal", "Metal")
    elif mk in ("fabric", "cloth"):
        mat = pal.get("mat_fabric", "Fabric")
    elif mk == "fire":
        mat = pal.get("mat_fire", "Neon")
    else:
        mat = pal.get("mat_wood", "WoodPlanks")
    return mat, list(color)


def _make_part(name, pos, size, yaw, material, color, collide=True, cast_shadow=True, role="furniture", cluster=None):
    p = {
        "name": name,
        "pos": [round(float(v), 3) for v in pos],
        "size": [round(float(v), 3) for v in size],
        "rot": _yaw_matrix(yaw),
        "class": "Part",
        "material": material,
        "color": list(color),
        "collide": bool(collide),
        "canQuery": bool(collide),
        "canTouch": bool(collide),
        "castShadow": bool(cast_shadow),
        "role": role,
    }
    if cluster:
        p["cluster"] = cluster
    mesh_info = PROP_MESHES.get(name)
    if isinstance(mesh_info, dict) and mesh_info.get("mesh"):
        p["propMesh"] = mesh_info["mesh"]
    return p


def _try_place(rect, placed_rects, keepouts, room_bounds):
    if not _rect_inside(rect, room_bounds, margin=0.2):
        return False
    for k in keepouts:
        if _rects_overlap(rect, k["rect"], pad=0.15):
            return False
    for r in placed_rects:
        if _rects_overlap(rect, r, pad=0.4):
            return False
    return True


# Default semantic mapping from dressed furniture/street item names to high-craft prop3d mesh names.
# When a candidate mesh exists in the active meshes.json registry, `resolve_prop3d_meshes` binds it
# directly so interiors & streets use real sculpted/CAD 3D props instead of bare colored boxes.
PROP3D_FURNITURE_MAP = {
    "Cabinet": ("oak_cabinet_multigroup", "oak_cabinet", "display_cabinet"),
    "Wardrobe": ("oak_cabinet_multigroup", "wardrobe_prop"),
    "DisplayShelf": ("oak_cabinet_multigroup", "display_shelf"),
    "CounterBar": ("cafe_espresso_counter", "shop_counter", "bar_counter"),
    "ShopCounter": ("cafe_espresso_counter", "shop_counter"),
    "PrepCounter": ("cafe_espresso_counter", "prep_counter"),
    "Table": ("cafe_bistro_table", "bistro_table", "wood_table"),
    "Desk": ("tactical_command_console", "office_desk", "oak_desk"),
    "ExecutiveDesk": ("tactical_command_console", "executive_desk"),
    "LampPost": ("street_lantern_cad", "street_lamp"),
    "Brazier": ("street_lantern_cad", "iron_brazier"),
    "Altar": ("guardian_statue_hybrid", "stone_altar"),
}


def resolve_prop3d_meshes(parts, meshes_dir=None, overrides=None):
    """Attach registered prop3d mesh names to dressed furniture/street parts when present in meshes.json.

    Returns the number of parts upgraded with a real prop3d mesh binding.
    """
    if not meshes_dir:
        return 0
    reg_path = os.path.join(meshes_dir, "meshes.json")
    if not os.path.isfile(reg_path):
        return 0
    try:
        with open(reg_path, encoding="utf-8") as fh:
            reg = json.load(fh)
    except (OSError, ValueError):
        return 0
    if not isinstance(reg, dict):
        return 0

    # Index both exact mesh keys and multi-piece group prefixes (`foo__bar` -> `foo`)
    available = set(reg.keys())
    groups = {}
    for key in reg.keys():
        if "__" in key:
            prefix = key.split("__", 1)[0]
            groups.setdefault(prefix, []).append(key)

    mapping = dict(PROP3D_FURNITURE_MAP)
    if isinstance(overrides, dict):
        for k, v in overrides.items():
            mapping[k] = (v,) if isinstance(v, str) else tuple(v)

    upgraded = 0
    for part in parts or []:
        if not isinstance(part, dict):
            continue
        pname = str(part.get("name") or "")
        candidates = mapping.get(pname)
        if not candidates:
            continue
        for cand in candidates:
            if cand in available:
                part["mesh"] = cand
                part["propMesh"] = cand
                upgraded += 1
                break
            if cand in groups:
                part["mesh"] = cand
                part["propMesh"] = cand
                part["meshPieces"] = sorted(groups[cand])
                upgraded += 1
                break
    return upgraded


def dress_room(room, style="medieval_stone", seed=1, meshes_dir=None):
    """Populate a room semantically without blocking doorways, stairs, or walk lanes.

    Returns `{role, style, parts, keepouts, clearance}`.
    """
    pal = STYLE_PALETTES.get(style, STYLE_PALETTES["medieval_stone"])
    role_name = str(room.get("role") or "hall").lower()
    if role_name not in ROOM_ROLES:
        role_name = "hall"
    role_cfg = ROOM_ROLES[role_name]
    rng = random.Random(int(seed))

    cx, cy, cz = [float(v) for v in (room.get("center") or [0.0, 0.0, 0.0])]
    rw, _, rd = [float(v) for v in (room.get("size") or [24.0, 12.0, 20.0])]
    floor_y = float(room.get("floor_y") if room.get("floor_y") is not None else cy)
    room_bounds = (cx - rw * 0.5, cz - rd * 0.5, cx + rw * 0.5, cz + rd * 0.5)
    keepouts = build_room_keepouts(room)

    parts = []
    placed_rects = []
    wall_pad = 0.65

    # Generate candidate stations along all 4 walls
    stations = []
    for side in ("N", "E", "S", "W"):
        if side in ("N", "S"):
            xs = [cx - rw * 0.3, cx, cx + rw * 0.3]
            for x_pos in xs:
                z_edge = cz - rd * 0.5 + wall_pad if side == "N" else cz + rd * 0.5 - wall_pad
                yaw = 0.0 if side == "N" else 180.0
                sign_z = 1.0 if side == "N" else -1.0
                stations.append((side, x_pos, z_edge, yaw, 0.0, sign_z))
        else:
            zs = [cz - rd * 0.3, cz, cz + rd * 0.3]
            for z_pos in zs:
                x_edge = cx - rw * 0.5 + wall_pad if side == "W" else cx + rw * 0.5 - wall_pad
                yaw = -90.0 if side == "W" else 90.0
                sign_x = 1.0 if side == "W" else -1.0
                stations.append((side, x_edge, z_pos, yaw, sign_x, 0.0))
    rng.shuffle(stations)

    for item_name in role_cfg["wall"]:
        sx, sy, sz, col, p_role, tone = _WALL_ITEMS.get(item_name, (4.0, 3.0, 2.0, True, "furniture", "wood"))
        mat = pal["mat_stone"] if tone == "stone" else ("Metal" if tone == "metal" else pal["mat_wood"])
        for side, bx, bz, yaw, nx, nz in stations:
            px = bx + nx * (sz * 0.5)
            pz = bz + nz * (sz * 0.5)
            cand = _make_part(item_name, (px, floor_y + sy * 0.5, pz), (sx, sy, sz), yaw, mat, pal[tone],
                              collide=col, cast_shadow=True, role=p_role, cluster=f"{role_name}_wall")
            rect = _rect_aabb_part(cand)
            if _try_place(rect, placed_rects, keepouts, room_bounds):
                parts.append(cand)
                placed_rects.append(rect)
                break

    # Center / side focal furniture cluster strictly outside keepouts
    cluster_offsets = [
        (cx - rw * 0.24, cz - rd * 0.2),
        (cx + rw * 0.24, cz - rd * 0.2),
        (cx - rw * 0.24, cz + rd * 0.2),
        (cx + rw * 0.24, cz + rd * 0.2),
        (cx, cz),
    ]
    for tx, tz in cluster_offsets:
        table = _make_part("Table", (tx, floor_y + 1.35, tz), (4.6, 2.7, 3.0), 0.0,
                           pal["mat_wood"], pal["wood"], collide=True, cast_shadow=True,
                           role="cluster_anchor", cluster=role_cfg["center"])
        trect = _rect_aabb_part(table)
        if _try_place(trect, placed_rects, keepouts, room_bounds):
            # Decorative non-colliding rug lifted slightly clear of floor + tabletop candle above table top
            rug = _make_part("Rug", (tx, floor_y + 0.09, tz), (6.4, 0.12, 4.8), 0.0,
                             "Fabric", pal["fabric"], collide=False, cast_shadow=False,
                             role="decor_clutter", cluster=role_cfg["center"])
            candle = _make_part("Candle", (tx + 0.6, floor_y + 2.97, tz), (0.5, 0.5, 0.5), 0.0,
                                "Metal", [245, 200, 95], collide=False, cast_shadow=False,
                                role="decor_clutter", cluster=role_cfg["center"])
            parts.extend([rug, table, candle])
            placed_rects.append(trect)
            # Add seating bench beside table if space permits
            bench = _make_part("Bench", (tx, floor_y + 0.85, tz + 2.35), (3.6, 1.7, 1.2), 0.0,
                               pal["mat_wood"], pal["wood"], collide=True, cast_shadow=True,
                               role="cluster_seat", cluster=role_cfg["center"])
            brect = _rect_aabb_part(bench)
            if _try_place(brect, placed_rects, keepouts, room_bounds):
                parts.append(bench)
                placed_rects.append(brect)
            break

    upgraded = resolve_prop3d_meshes(parts, meshes_dir=meshes_dir)
    clearance = verify_clearance(parts, keepouts)
    return {
        "role": role_name,
        "style": style,
        "parts": parts,
        "keepouts": keepouts,
        "clearance": clearance,
        "prop3d_bound": upgraded,
    }


def dress_street(segments, style="medieval_stone", seed=1, footpath_width=7.5, meshes_dir=None):
    """Dress street edges with vignette clusters while reserving >= 7.5-stud clear footpaths."""
    pal = STYLE_PALETTES.get(style, STYLE_PALETTES["medieval_stone"])
    rng = random.Random(int(seed))
    parts = []
    keepouts = []
    placed_rects = []
    half_foot = max(3.75, float(footpath_width) * 0.5)

    # Pass 1: reserve ALL street footpaths and doorway aprons across intersecting segments first
    seg_geom = []
    for sidx, seg in enumerate(segments or []):
        a = seg["from"]
        b = seg["to"]
        width = float(seg.get("width") or 20.0)
        y = float(seg.get("y") or 0.0)
        ax, az = float(a[0]), float(a[-1])
        bx, bz = float(b[0]), float(b[-1])
        dx, dz = bx - ax, bz - az
        length = math.hypot(dx, dz)
        if length < 6.0 or width <= half_foot * 2.0 + 3.0:
            continue
        tx, tz = dx / length, dz / length
        nx, nz = -tz, tx
        yaw = math.degrees(math.atan2(-tz, tx))

        steps = max(2, int(math.ceil(length / 8.0)))
        for k in range(steps + 1):
            t = k / steps
            px, pz = ax + dx * t, az + dz * t
            keepouts.append({
                "name": f"footpath_{sidx}_{k}",
                "rect": (px - half_foot, pz - half_foot, px + half_foot, pz + half_foot),
            })
        for didx, door in enumerate(seg.get("doors") or []):
            dp = door["pos"]
            dw = float(door.get("width") or 5.0)
            keepouts.append({
                "name": f"street_{sidx}_door_{didx}",
                "rect": (dp[0] - dw * 0.5 - 1.5, dp[-1] - dw * 0.5 - 1.5,
                         dp[0] + dw * 0.5 + 1.5, dp[-1] + dw * 0.5 + 1.5),
            })
        seg_geom.append((sidx, width, y, ax, az, length, tx, tz, nx, nz, yaw))

    # Pass 2: place clustered vignettes along outer edges clear of every junction and doorway
    band_margin = float(STREET_CLUSTERS.get("band_margin", 2.4))
    slot_spacing = float(STREET_CLUSTERS.get("slot_spacing", 22.0))
    cluster_pad = float(STREET_CLUSTERS.get("cluster_pad", 0.4))
    keepout_pad = float(STREET_CLUSTERS.get("keepout_pad", 0.1))
    cluster_kinds = tuple(STREET_CLUSTERS.get("order") or ("market_stall", "seating_nook", "cargo_stack", "lantern_post"))
    cluster_defs = STREET_CLUSTERS.get("clusters") or _DEFAULT_STREET_CLUSTERS["clusters"]

    for sidx, width, y, ax, az, length, tx, tz, nx, nz, yaw in seg_geom:
        band_offset = half_foot + band_margin
        n_slots = max(1, int(length // slot_spacing))
        for slot in range(n_slots):
            s_dist = (slot + 0.5) * (length / n_slots)
            side_sgn = -1.0 if (slot % 2 == 0) else 1.0
            cx = ax + tx * s_dist + nx * side_sgn * band_offset
            cz = az + tz * s_dist + nz * side_sgn * band_offset
            kind = cluster_kinds[(slot + sidx + rng.randint(0, 1)) % len(cluster_kinds)]

            if band_offset + 1.8 > width * 0.5:
                continue

            cname = f"{kind}_{sidx}_{slot}"
            cands = []
            for tpl in cluster_defs.get(kind) or []:
                off_t = float(tpl.get("offset_t", 0.0))
                off_n = float(tpl.get("offset_n", 0.0))
                px = cx + tx * off_t + nx * side_sgn * off_n
                pz = cz + tz * off_t + nz * side_sgn * off_n
                sz = tpl["size"]
                py = y + float(tpl.get("y_offset", sz[1] * 0.5))
                mat, col = _resolve_tone(pal, tpl.get("tone", "wood"), tpl.get("mat_tone"))
                p_role = tpl.get("role", "street_vignette")
                col_flag = bool(tpl.get("collide", True)) and p_role != "decor_clutter"
                sh_flag = bool(tpl.get("cast_shadow", True)) and col_flag
                cands.append(_make_part(
                    tpl["name"], (px, py, pz), sz, yaw, mat, col,
                    col_flag, sh_flag, p_role, cname,
                ))

            # Commit cluster only if colliding pieces stay strictly outside keepouts & existing clusters
            col_rects = [_rect_aabb_part(p) for p in cands if p["collide"]]
            ok = bool(cands) and all(
                not any(_rects_overlap(cr, k["rect"], pad=keepout_pad) for k in keepouts)
                and not any(_rects_overlap(cr, pr, pad=cluster_pad) for pr in placed_rects)
                for cr in col_rects
            )
            if ok:
                parts.extend(cands)
                placed_rects.extend(col_rects)

    upgraded = resolve_prop3d_meshes(parts, meshes_dir=meshes_dir)
    clearance = verify_clearance(parts, keepouts)
    return {"style": style, "parts": parts, "keepouts": keepouts, "clearance": clearance, "prop3d_bound": upgraded}


def verify_clearance(parts, keepouts):
    """Check that zero colliding parts violate any walk lane, doorway apron, or keepout zone."""
    violations = []
    for p in parts:
        if not p.get("collide", True):
            continue
        prect = _rect_aabb_part(p)
        for k in keepouts:
            if _rects_overlap(prect, k["rect"], pad=-1e-4):
                violations.append({
                    "part": p.get("name"),
                    "pos": p.get("pos"),
                    "keepout": k.get("name"),
                })
    return {"passed": len(violations) == 0, "violations": violations}


def main(argv):
    if not argv:
        print(json.dumps({"status": "fail", "summary": "usage: interior_dresser.py <spec.json> [--out out.json]"}))
        return 1
    with open(argv[0], encoding="utf-8") as fh:
        spec = json.load(fh)
    style = spec.get("style") or "medieval_stone"
    seed = int(spec.get("seed") or 1)
    meshes_dir = spec.get("meshes_dir")
    if "--meshes" in argv:
        idx = argv.index("--meshes")
        if idx + 1 < len(argv):
            meshes_dir = argv[idx + 1]
    rooms_out = [dress_room(r, style=style, seed=seed + i, meshes_dir=meshes_dir) for i, r in enumerate(spec.get("rooms") or [])]
    streets_out = dress_street(spec.get("streets") or [], style=style, seed=seed, meshes_dir=meshes_dir) if spec.get("streets") else None
    all_parts = [p for r in rooms_out for p in r["parts"]] + (streets_out["parts"] if streets_out else [])
    passed = all(r["clearance"]["passed"] for r in rooms_out) and (streets_out is None or streets_out["clearance"]["passed"])
    bound_count = sum(r.get("prop3d_bound", 0) for r in rooms_out) + (streets_out.get("prop3d_bound", 0) if streets_out else 0)
    payload = {
        "status": "pass" if passed else "fail",
        "style": style,
        "parts": all_parts,
        "rooms": len(rooms_out),
        "part_count": len(all_parts),
        "prop3d_bound": bound_count,
    }
    if "--out" in argv:
        out_path = argv[argv.index("--out") + 1]
        os.makedirs(os.path.dirname(out_path) or ".", exist_ok=True)
        with open(out_path, "w", encoding="utf-8", newline="\n") as fh:
            json.dump(payload, fh, indent=2)
    print(json.dumps({"status": payload["status"], "rooms": len(rooms_out), "part_count": len(all_parts)}))
    return 0 if passed else 1


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
