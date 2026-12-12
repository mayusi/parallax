"""world_director.py -- Declarative High-Level World v4.5 Blueprint Compiler.

Compiles a concise, human-readable declarative world blueprint dict or JSON file into a
complete, validated `scene_v4` specification ready for `scene_composer.py`:
  - Resolves biome defaults (`ground_mode`, `lighting_mood`, `atmosphere.hdri`, `resolution`, `samples`)
  - Resolves `terrain_sculpt.sample_height(x, y, terrain_config)` automatically for ANY entity
    with `"ground_auto": true` (or `z = None / "auto"`) across buildings, hero_props, props,
    vignettes, trees, crystals, decals, foundation_skirts, cables, light_shafts, lights, POIs,
    and cameras
  - Expands semantic `"vignettes"` via `vignette_dresser.expand_vignettes(...)` cleanly into
    `spec["props"]` (marking `vignettes_expanded = True` so `scene_composer` never duplicates them)
  - Auto-propagates `must_see` camera validation targets onto `views` & `audit_cameras` (keeping
    `must_see` as clean `list[str]` object names/prefixes for `placement_audit.audit_camera_framing`)
  - Enforces strict World v4 Zero-AI-3D policy before returning the compiled spec

Pure-Python module: zero `bpy`/`bmesh` dependency; importable and testable outside Blender.
"""

from __future__ import annotations

import copy
import json
import os
import sys
from pathlib import Path
from typing import Any

HERE = os.path.dirname(os.path.abspath(__file__))
if HERE not in sys.path:
    sys.path.insert(0, HERE)

import terrain_sculpt  # noqa: E402
import vignette_dresser  # noqa: E402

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

_DISALLOWED_AI3D_PATH_MARKERS = (
    "build/worldprops/make/",
    ".trellis.",
    ".hunyuan.",
    ".partcrafter.",
    ".triposr.",
    ".instantmesh.",
)

# Sensible biome defaults when blueprint omits ground_mode / lighting_mood / hdri
BIOME_DEFAULTS: dict[str, dict[str, Any]] = {
    "urban_bistro": {
        "ground_mode": "urban_street",
        "lighting_mood": "golden_hour",
        "hdri": "belfast_sunset_puresky",
        "flat_ground_z": 0.52,
    },
    "coastal_pavilion": {
        "ground_mode": "coastal_waterfront",
        "lighting_mood": "coastal_sun",
        "hdri": "qwantani_late_afternoon_puresky",
        "flat_ground_z": 1.60,
    },
    "twilight_alley": {
        "ground_mode": "twilight_alley",
        "lighting_mood": "twilight_neon",
        "hdri": "modern_evening_street",
        "flat_ground_z": 0.44,
    },
    "venetian_piazza": {
        "ground_mode": "venetian_canal",
        "lighting_mood": "venetian_twilight",
        "hdri": "venice_sunset",
        "flat_ground_z": 2.60,
    },
    "dark_exoplanet": {
        "ground_mode": "dark_exoplanet",
        "lighting_mood": "exoplanet_dark",
        "hdri": "rogland_clear_night",
        "flat_ground_z": 0.80,
    },
    "gothic_conservatory": {
        "ground_mode": "gothic_cliff_cloister",
        "lighting_mood": "solstice_golden",
        "hdri": "qwantani_late_afternoon_puresky",
        "flat_ground_z": 1.00,
    },
}


def _is_disallowed_path(path: Any) -> bool:
    if not path:
        return False
    if asset_forge is not None and hasattr(asset_forge, "is_disallowed_ai3d_path"):
        return bool(asset_forge.is_disallowed_ai3d_path(str(path)))
    norm = str(path).replace("\\", "/").strip().lower()
    if norm.endswith("/build/worldprops/make") or norm == "build/worldprops/make":
        return True
    return any(tok in norm for tok in _DISALLOWED_AI3D_PATH_MARKERS)


def validate_blueprint_no_ai3d(spec: dict[str, Any]) -> None:
    """Strict Zero-AI-3D validator covering props, hero_props, vignettes, and nested paths."""
    prop_lists = [
        ("props", spec.get("props") or []),
        ("hero_props", spec.get("hero_props") or []),
    ]
    for group_name, items in prop_lists:
        for idx, p_cfg in enumerate(items):
            if not isinstance(p_cfg, dict):
                continue
            label = str(p_cfg.get("name") or p_cfg.get("asset") or f"{group_name}[{idx}]")
            src = str(p_cfg.get("source") or "").strip().lower()
            if src in DISALLOWED_AI3D_SOURCES:
                raise ValueError(
                    f"Generative 3D AI source '{src}' is banned in Parallax World v4 "
                    f"(prop '{label}'); use Tier-1 'polyhaven', Tier-2 'cad', 'proc:*', or vetted 'local'."
                )
            asset_s = str(p_cfg.get("asset") or "").strip().lower()
            for bad in DISALLOWED_AI3D_SOURCES:
                if asset_s.startswith(f"{bad}:"):
                    raise ValueError(
                        f"Generative 3D AI asset prefix '{asset_s}' is banned in Parallax World v4 "
                        f"(prop '{label}'); use Tier-1 'polyhaven', Tier-2 'cad', or 'proc:*'."
                    )
            p_path = p_cfg.get("path")
            if _is_disallowed_path(p_path):
                raise ValueError(
                    f"Disallowed generative AI-3D mesh path '{p_path}' on prop '{label}'; "
                    "use Tier-1 'polyhaven' CC0 scans or Tier-2 'cad' Blender assemblies."
                )

    # Also validate custom paths on decals/buildings if any exist
    for b_cfg in spec.get("buildings") or []:
        if isinstance(b_cfg, dict) and _is_disallowed_path(b_cfg.get("path")):
            raise ValueError(f"Disallowed generative AI-3D mesh path on building '{b_cfg.get('name')}'")


def _needs_auto_z(entry: dict[str, Any], coord_key: str) -> bool:
    if bool(entry.get("ground_auto", False)):
        return True
    pt = entry.get(coord_key)
    if isinstance(pt, (list, tuple)):
        if len(pt) == 2:
            return True
        if len(pt) >= 3 and (pt[2] is None or str(pt[2]).strip().lower() == "auto"):
            return True
    return False


def _sample_ground_z(
    x: float,
    y: float,
    terrain_cfg: dict[str, Any] | None,
    *,
    use_terrain_sampler: bool,
    flat_ground_z: float,
) -> float:
    if use_terrain_sampler:
        return float(terrain_sculpt.sample_height(float(x), float(y), terrain_cfg))
    return float(flat_ground_z)


def _resolve_point_ground(
    entry: dict[str, Any],
    coord_key: str,
    terrain_cfg: dict[str, Any] | None,
    *,
    use_terrain_sampler: bool,
    flat_ground_z: float,
    set_base_z: bool = False,
) -> None:
    pt = entry.get(coord_key)
    if not isinstance(pt, (list, tuple)) or len(pt) < 2:
        return
    if not _needs_auto_z(entry, coord_key):
        return

    x = float(pt[0])
    y = float(pt[1])
    z_offset = float(entry.get("ground_offset", 0.0))
    z_val = _sample_ground_z(
        x,
        y,
        terrain_cfg,
        use_terrain_sampler=use_terrain_sampler,
        flat_ground_z=flat_ground_z,
    ) + z_offset
    z_round = round(z_val, 4)
    entry[coord_key] = [round(x, 4), round(y, 4), z_round]
    if set_base_z and ("base_z" not in entry or entry.get("base_z") in (None, "auto") or entry.get("ground_auto")):
        entry["base_z"] = z_round


def _resolve_cable_ground(
    route: dict[str, Any],
    terrain_cfg: dict[str, Any] | None,
    *,
    use_terrain_sampler: bool,
    flat_ground_z: float,
) -> None:
    z_off = float(route.get("ground_offset", 0.0))
    for key in ("p0", "p1"):
        pt = route.get(key)
        if isinstance(pt, (list, tuple)) and len(pt) >= 2:
            if bool(route.get("ground_auto", False)) or len(pt) == 2 or pt[2] is None or str(pt[2]).lower() == "auto":
                x, y = float(pt[0]), float(pt[1])
                z = _sample_ground_z(
                    x, y, terrain_cfg, use_terrain_sampler=use_terrain_sampler, flat_ground_z=flat_ground_z
                ) + z_off
                route[key] = [round(x, 4), round(y, 4), round(z, 4)]
    if isinstance(route.get("waypoints"), list):
        new_wps = []
        for wp in route["waypoints"]:
            if isinstance(wp, (list, tuple)) and len(wp) >= 2:
                if bool(route.get("ground_auto", False)) or len(wp) == 2 or wp[2] is None or str(wp[2]).lower() == "auto":
                    x, y = float(wp[0]), float(wp[1])
                    z = _sample_ground_z(
                        x, y, terrain_cfg, use_terrain_sampler=use_terrain_sampler, flat_ground_z=flat_ground_z
                    ) + z_off
                    new_wps.append([round(x, 4), round(y, 4), round(z, 4)])
                else:
                    new_wps.append([float(wp[0]), float(wp[1]), float(wp[2])])
        route["waypoints"] = new_wps


def _strip_ground_auto_flags(entry: dict[str, Any]) -> None:
    entry.pop("ground_auto", None)
    entry.pop("ground_offset", None)


def _extract_entity_point(entry: dict[str, Any]) -> list[float] | None:
    for k in ("location", "anchor", "origin", "center", "p0"):
        pt = entry.get(k)
        if isinstance(pt, (list, tuple)) and len(pt) >= 3:
            try:
                return [float(pt[0]), float(pt[1]), float(pt[2])]
            except (TypeError, ValueError):
                continue
    return None


def _propagate_must_see_targets(
    compiled: dict[str, Any],
    raw_vignettes: list[dict[str, Any]],
    entity_flags: list[dict[str, Any]],
) -> None:
    """Propagate and normalize `must_see` validation targets on all cameras (`views` & `audit_cameras`).

    Keeps `cam["must_see"]` as a clean deduplicated `list[str]` (exact object name or prefix)
    matching `placement_audit.audit_camera_framing(...)`, and also populates
    `compiled["camera_validation"]` with resolved entity metadata.
    """
    entity_index: dict[str, dict[str, Any]] = {}
    for group_key in ("buildings", "props", "trees", "pois", "decals", "foundation_skirts", "cables", "light_shafts"):
        for item in compiled.get(group_key) or []:
            if isinstance(item, dict) and item.get("name"):
                nm = str(item["name"])
                entity_index[nm] = {"name": nm, "kind": group_key, "point": _extract_entity_point(item)}
    for vig in raw_vignettes:
        if isinstance(vig, dict) and vig.get("name"):
            nm = str(vig["name"])
            entity_index[nm] = {"name": nm, "kind": "vignette", "point": _extract_entity_point(vig)}

    # Collect entity-level must_see declarations: `must_see: True` or `must_see_cameras: [...]`
    global_must_see: list[str] = []
    cam_targeted_must_see: dict[str, list[str]] = {}
    for flag_ent in entity_flags:
        nm = str(flag_ent.get("name") or "").strip()
        if not nm:
            continue
        target_cams = flag_ent.get("must_see_cameras")
        if isinstance(target_cams, (list, tuple)):
            for cname in target_cams:
                cam_targeted_must_see.setdefault(str(cname), []).append(nm)
        elif flag_ent.get("must_see") is True:
            global_must_see.append(nm)

    all_cams: list[dict[str, Any]] = []
    for cam in compiled.get("views") or []:
        if isinstance(cam, dict):
            all_cams.append(cam)
    for cam in compiled.get("audit_cameras") or []:
        if isinstance(cam, dict):
            all_cams.append(cam)

    cam_validation: dict[str, list[dict[str, Any]]] = {}
    for cam in all_cams:
        cname = str(cam.get("name") or "")
        raw_ms = cam.get("must_see") or []
        if isinstance(raw_ms, str):
            raw_ms = [raw_ms]

        names: list[str] = []
        seen: set[str] = set()

        def _add_name(val: Any) -> None:
            if isinstance(val, dict):
                s = str(val.get("name") or "").strip()
            else:
                s = str(val or "").strip()
            if s and s not in seen:
                seen.add(s)
                names.append(s)

        for entry in raw_ms:
            _add_name(entry)

        # Auto-add explicitly camera-targeted entities
        for nm in cam_targeted_must_see.get(cname, ()):
            _add_name(nm)

        # Auto-add camera's named `target_entity` if provided
        if cam.get("target_entity"):
            _add_name(cam["target_entity"])

        # Auto-propagate global `must_see: True` entities to hero views whose sightline faces them
        if global_must_see and cam in (compiled.get("views") or []):
            at_pt = cam.get("at")
            tgt_pt = cam.get("target")
            if isinstance(at_pt, (list, tuple)) and isinstance(tgt_pt, (list, tuple)) and len(at_pt) >= 3 and len(tgt_pt) >= 3:
                fx = float(tgt_pt[0]) - float(at_pt[0])
                fy = float(tgt_pt[1]) - float(at_pt[1])
                fz = float(tgt_pt[2]) - float(at_pt[2])
                flen = (fx * fx + fy * fy + fz * fz) ** 0.5
                if flen > 1e-5:
                    fx /= flen
                    fy /= flen
                    fz /= flen
                    for nm in global_must_see:
                        info = entity_index.get(nm)
                        pt = info.get("point") if info else None
                        if pt is None:
                            continue
                        dx = pt[0] - float(at_pt[0])
                        dy = pt[1] - float(at_pt[1])
                        dz = pt[2] - float(at_pt[2])
                        dlen = (dx * dx + dy * dy + dz * dz) ** 0.5
                        if dlen > 1e-4:
                            dot = (dx * fx + dy * fy + dz * fz) / dlen
                            # Within ~35-degree cone of camera forward axis
                            if dot >= 0.82:
                                _add_name(nm)

        if names:
            cam["must_see"] = names
            cam_validation[cname] = [
                entity_index.get(nm, {"name": nm, "kind": "unknown", "point": None}) for nm in names
            ]

    if cam_validation:
        compiled["camera_validation"] = cam_validation


def compile_world_blueprint(blueprint: dict[str, Any]) -> dict[str, Any]:
    """Compile a declarative World v4.5 blueprint dict into a full validated `scene_v4` spec dict.

    Supported top-level blueprint fields:
      `name`, `biome`, `ground_mode`, `lighting_mood`, `style_mode`, `hdri`, `atmosphere`,
      `terrain_config` (or `terrain`), `buildings`, `hero_props`, `props`, `vignettes`,
      `decals`, `foundation_skirts`, `cables`, `light_shafts`, `trees`, `cameras` (or `views`),
      `audit_cameras`, `pois`, plus any standard `scene_v4` fields (`rooms`, `lights`, `rugs`,
      `ivy`, `crystals`, `string_lights`, `catwalk_bridges`, `airlock_tunnels`, `bridges`, etc.).
    """
    if not isinstance(blueprint, dict):
        raise TypeError(f"Expected blueprint dict, got {type(blueprint).__name__}")

    bp = copy.deepcopy(blueprint)

    # 1. Fail-fast Zero-AI-3D check on raw blueprint inputs
    validate_blueprint_no_ai3d(bp)

    name = str(bp.get("name") or "WorldV45Scene").strip()
    biome = str(bp.get("biome") or "urban_bistro").strip().lower()
    b_defaults = BIOME_DEFAULTS.get(biome, BIOME_DEFAULTS["urban_bistro"])

    ground_mode = str(bp.get("ground_mode") or b_defaults["ground_mode"]).strip().lower()
    lighting_mood = str(bp.get("lighting_mood") or b_defaults["lighting_mood"]).strip().lower()
    style_mode = str(bp.get("style_mode") or "cinema_blender").strip().lower()

    # Atmosphere & HDRI folding
    atmosphere = copy.deepcopy(bp.get("atmosphere") or {})
    if bp.get("hdri") and not atmosphere.get("hdri"):
        atmosphere["hdri"] = str(bp["hdri"])
    elif not atmosphere.get("hdri"):
        atmosphere["hdri"] = str(b_defaults["hdri"])

    # Terrain configuration: `terrain_config` (preferred blueprint field) or `terrain`
    raw_terrain = bp.get("terrain_config") if bp.get("terrain_config") is not None else bp.get("terrain")
    terrain_cfg: dict[str, Any] | None = copy.deepcopy(raw_terrain) if isinstance(raw_terrain, dict) else None
    if ground_mode == "gothic_cliff_cloister":
        terrain_cfg = dict(terrain_cfg or {})
        terrain_cfg.setdefault("biome_profile", "gothic_cliff_valley")
    use_terrain_sampler = (terrain_cfg is not None) or ground_mode in ("dark_exoplanet", "gothic_cliff_cloister")
    flat_ground_z = float(bp.get("flat_ground_z", b_defaults["flat_ground_z"]))

    # Track entity-level `must_see` flags before stripping metadata
    entity_flags: list[dict[str, Any]] = []

    def _capture_must_see(ent: dict[str, Any]) -> None:
        if ent.get("must_see") is True or ent.get("must_see_cameras"):
            entity_flags.append(
                {
                    "name": ent.get("name"),
                    "must_see": ent.get("must_see"),
                    "must_see_cameras": ent.get("must_see_cameras"),
                }
            )

    # 2. Resolve `ground_auto` across all spatial entity collections
    buildings = [dict(b) for b in (bp.get("buildings") or [])]
    for b in buildings:
        _resolve_point_ground(
            b,
            "location",
            terrain_cfg,
            use_terrain_sampler=use_terrain_sampler,
            flat_ground_z=flat_ground_z,
            set_base_z=True,
        )
        _capture_must_see(b)
        _strip_ground_auto_flags(b)

    hero_props = [dict(p) for p in (bp.get("hero_props") or [])]
    direct_props = [dict(p) for p in (bp.get("props") or [])]
    all_props: list[dict[str, Any]] = []
    for p in hero_props + direct_props:
        _resolve_point_ground(
            p,
            "location",
            terrain_cfg,
            use_terrain_sampler=use_terrain_sampler,
            flat_ground_z=flat_ground_z,
        )
        _capture_must_see(p)
        _strip_ground_auto_flags(p)
        all_props.append(p)

    # Resolve vignette anchors BEFORE expanding via vignette_dresser!
    raw_vignettes = [dict(v) for v in (bp.get("vignettes") or [])]
    for v in raw_vignettes:
        coord_k = "anchor" if "anchor" in v else "location"
        _resolve_point_ground(
            v,
            coord_k,
            terrain_cfg,
            use_terrain_sampler=use_terrain_sampler,
            flat_ground_z=flat_ground_z,
        )
        _capture_must_see(v)
        _strip_ground_auto_flags(v)

    expanded_vignette_props = vignette_dresser.expand_vignettes(
        raw_vignettes,
        default_seed=int(bp.get("vignette_seed", 101)),
    )
    all_props.extend(expanded_vignette_props)

    trees = [dict(t) for t in (bp.get("trees") or [])]
    for t in trees:
        _resolve_point_ground(
            t,
            "location",
            terrain_cfg,
            use_terrain_sampler=use_terrain_sampler,
            flat_ground_z=flat_ground_z,
        )
        _capture_must_see(t)
        _strip_ground_auto_flags(t)

    crystals = [dict(c) for c in (bp.get("crystals") or [])]
    for c in crystals:
        _resolve_point_ground(
            c,
            "location",
            terrain_cfg,
            use_terrain_sampler=use_terrain_sampler,
            flat_ground_z=flat_ground_z,
        )
        _strip_ground_auto_flags(c)

    decals = [dict(d) for d in (bp.get("decals") or [])]
    for d in decals:
        _resolve_point_ground(
            d,
            "origin",
            terrain_cfg,
            use_terrain_sampler=use_terrain_sampler,
            flat_ground_z=flat_ground_z,
        )
        _strip_ground_auto_flags(d)

    foundation_skirts = [dict(s) for s in (bp.get("foundation_skirts") or [])]
    for s in foundation_skirts:
        if s.get("ground_auto") and isinstance(s.get("center"), (list, tuple)) and len(s["center"]) >= 2:
            cx, cy = float(s["center"][0]), float(s["center"][1])
            cz = _sample_ground_z(
                cx, cy, terrain_cfg, use_terrain_sampler=use_terrain_sampler, flat_ground_z=flat_ground_z
            ) + float(s.get("ground_offset", 0.0))
            s["base_z"] = round(cz, 4)
        _strip_ground_auto_flags(s)

    cables = [dict(c) for c in (bp.get("cables") or [])]
    for c in cables:
        _resolve_cable_ground(
            c,
            terrain_cfg,
            use_terrain_sampler=use_terrain_sampler,
            flat_ground_z=flat_ground_z,
        )
        _strip_ground_auto_flags(c)

    light_shafts = [dict(ls) for ls in (bp.get("light_shafts") or [])]
    for ls in light_shafts:
        coord_k = "origin" if "origin" in ls else "location"
        _resolve_point_ground(
            ls,
            coord_k,
            terrain_cfg,
            use_terrain_sampler=use_terrain_sampler,
            flat_ground_z=flat_ground_z,
        )
        _strip_ground_auto_flags(ls)

    lights = [dict(lt) for lt in (bp.get("lights") or [])]
    for lt in lights:
        _resolve_point_ground(
            lt,
            "location",
            terrain_cfg,
            use_terrain_sampler=use_terrain_sampler,
            flat_ground_z=flat_ground_z,
        )
        _strip_ground_auto_flags(lt)

    pois = [dict(p) for p in (bp.get("pois") or [])]
    for p in pois:
        _resolve_point_ground(
            p,
            "location",
            terrain_cfg,
            use_terrain_sampler=use_terrain_sampler,
            flat_ground_z=flat_ground_z,
        )
        _capture_must_see(p)
        _strip_ground_auto_flags(p)

    # Cameras: accept `cameras` (declarative blueprint) and/or `views` (native scene_v4)
    raw_views = list(bp.get("cameras") or []) + list(bp.get("views") or [])
    views: list[dict[str, Any]] = []
    for cam in raw_views:
        c = dict(cam)
        _resolve_point_ground(
            c,
            "at",
            terrain_cfg,
            use_terrain_sampler=use_terrain_sampler,
            flat_ground_z=flat_ground_z,
        )
        _strip_ground_auto_flags(c)
        views.append(c)

    audit_cameras: list[dict[str, Any]] = []
    for acam in bp.get("audit_cameras") or []:
        ac = dict(acam)
        _resolve_point_ground(
            ac,
            "at",
            terrain_cfg,
            use_terrain_sampler=use_terrain_sampler,
            flat_ground_z=flat_ground_z,
        )
        _strip_ground_auto_flags(ac)
        audit_cameras.append(ac)

    # 3. Assemble compiled `scene_v4` spec dict
    compiled: dict[str, Any] = {
        "schema_version": 4.5,
        "name": name,
        "biome": biome,
        "ground_mode": ground_mode,
        "lighting_mood": lighting_mood,
        "style_mode": style_mode,
        "resolution": list(bp.get("resolution") or [1920, 1080]),
        "samples": int(bp.get("samples", 64)),
        "atmosphere": atmosphere,
        "buildings": buildings,
        "props": all_props,
        "trees": trees,
        "decals": decals,
        "foundation_skirts": foundation_skirts,
        "cables": cables,
        "light_shafts": light_shafts,
        "lights": lights,
        "views": views,
        "audit_cameras": audit_cameras,
        "pois": pois,
        # Vignettes are already deterministically expanded into `props` above; keep `vignettes: []`
        # so downstream `scene_composer` never double-expands them!
        "vignettes": [],
        "vignettes_expanded": True,
        "vignette_count": len(raw_vignettes),
    }

    if terrain_cfg is not None:
        compiled["terrain"] = terrain_cfg
    elif ground_mode in ("dark_exoplanet", "gothic_cliff_cloister"):
        compiled["terrain"] = {}

    if crystals:
        compiled["crystals"] = crystals

    # Pass through optional World v4 / v4.5 scene fields cleanly
    for passthrough_key in (
        "out_dir",
        "sign_title",
        "sign_subtitle",
        "rooms",
        "rugs",
        "ivy",
        "balcony_flowers",
        "curb_foliage",
        "string_lights",
        "catwalk_bridges",
        "airlock_tunnels",
        "bridges",
        "fountains",
        "gondolas",
        "campaniles",
        "mooring_poles",
        "quay_lamps",
        "aqueducts",
        "waterfalls",
        "promenade_z",
        "shoreline_y",
        "canal_half_width",
        "skip_audit_cameras",
    ):
        if passthrough_key in bp and bp[passthrough_key] is not None:
            compiled[passthrough_key] = copy.deepcopy(bp[passthrough_key])

    # 4. Auto-propagate `must_see` camera validation targets
    _propagate_must_see_targets(compiled, raw_vignettes, entity_flags)

    # 5. Final strict Zero-AI-3D enforcement on the compiled spec
    validate_blueprint_no_ai3d(compiled)

    return compiled


def compile_blueprint_file(in_json: str | os.PathLike[str], out_json: str | os.PathLike[str] | None = None) -> dict[str, Any]:
    """Read a declarative blueprint JSON file, compile it, and optionally write `scene_v4.json`."""
    in_path = Path(in_json)
    if not in_path.is_file():
        raise FileNotFoundError(f"Blueprint JSON file not found: {in_path}")

    with in_path.open("r", encoding="utf-8") as fh:
        blueprint = json.load(fh)

    compiled = compile_world_blueprint(blueprint)

    if out_json is not None:
        out_path = Path(out_json)
        out_path.parent.mkdir(parents=True, exist_ok=True)
        with out_path.open("w", encoding="utf-8") as fh:
            json.dump(compiled, fh, indent=2)

    return compiled


def main(argv: list[str] | None = None) -> int:
    import argparse

    parser = argparse.ArgumentParser(description="Compile a World v4.5 declarative blueprint JSON into scene_v4.json")
    parser.add_argument("blueprint_json", help="Path to input declarative blueprint JSON")
    parser.add_argument("--out", "-o", dest="out_json", default=None, help="Optional output scene_v4.json path")
    args = parser.parse_args(argv)

    compiled = compile_blueprint_file(args.blueprint_json, out_json=args.out_json)
    summary = {
        "status": "pass",
        "name": compiled["name"],
        "biome": compiled["biome"],
        "buildings": len(compiled["buildings"]),
        "props": len(compiled["props"]),
        "vignettes_expanded": compiled["vignette_count"],
        "decals": len(compiled["decals"]),
        "foundation_skirts": len(compiled["foundation_skirts"]),
        "cables": len(compiled["cables"]),
        "views": len(compiled["views"]),
        "audit_cameras": len(compiled["audit_cameras"]),
        "pois": len(compiled["pois"]),
        "out_json": str(args.out_json) if args.out_json else None,
    }
    print(json.dumps(summary, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
