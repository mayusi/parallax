"""polyhaven_catalog.py -- Live + offline-cached 100% CC0 Poly Haven HDRI, 3D Model, and 4K PBR Texture fetcher.

Downloads and caches vetted CC0 assets into ~/.cache/roblox-kit/ (strictly outside git):
  - HDRIs    -> ~/.cache/roblox-kit/hdris/<id>_<res>.hdr
  - Models   -> ~/.cache/roblox-kit/polyhaven/<id>/<id>_<res>.gltf (+ .bin + textures/)
  - Textures -> ~/.cache/roblox-kit/materials/polyhaven/<id>/{diff,nor_gl,rough,ao,disp}

All assets on Poly Haven are CC0 (public domain), making them 100% safe for MIT repos and commercial games.
"""

from __future__ import annotations

import json
import os
import time
from typing import Any
from urllib.parse import urlparse

API_BASE = "https://api.polyhaven.com"
USER_AGENT = "ParallaxWorldV4/1.0 (+https://polyhaven.com CC0 asset cache)"
TIMEOUT_S = 30

# Curated CC0 biome manifests for fast 1-command world assembly
CURATED_PACKS: dict[str, dict[str, list[str]]] = {
    "urban_bistro": {
        "hdris": [
            "belfast_sunset_puresky",
            "qwantani_late_afternoon_puresky",
            "kloofendal_48d_partly_cloudy_puresky",
            "modern_evening_street",
        ],
        "textures": [
            "asphalt_02",
            "brick_wall_02",
            "brick_wall_04",
            "brick_pavement_02",
            "plastered_wall",
            "wood_floor",
        ],
        "models": [
            # Botanical trees & plants
            "jacaranda_tree",
            "potted_plant_01",
            "potted_plant_02",
            "potted_plant_04",
            "pachira_aquatica_01",
            "fern_02",
            "shrub_02",
            "planter_box_01",
            "planter_box_02",
            # Street & alley storytelling
            "fire_hydrant",
            "metal_trash_can",
            "exterior_aircon_unit",
            "power_box_01",
            "modular_industrial_pipes_01",
            "painted_wooden_bench",
            "outdoor_table_chair_set_01",
            "plastic_crate_01",
            "Barrel_01",
            # Cafe & apartment furniture
            "CoffeeCart_01",
            "round_wooden_table_01",
            "painted_wooden_chair_01",
            "bar_chair_round_01",
            "modern_wooden_cabinet",
            "Shelf_01",
            "sofa_03",
            "mid_century_lounge_chair",
            "modern_coffee_table_01",
            # Architectural lighting & rich interior clutter
            "hanging_industrial_lamp",
            "industrial_wall_sconce",
            "modern_ceiling_lamp_01",
            "desk_lamp_arm_01",
            "hanging_picture_frame_01",
            "hanging_picture_frame_02",
            "hanging_picture_frame_03",
            "ornate_mirror_01",
            "book_encyclopedia_set_01",
            "ceramic_vase_01",
            "mantel_clock_01",
            "classic_laptop",
        ],
    },
}


def cache_root() -> str:
    return os.environ.get("KIT_CACHE_ROOT") or os.path.join(os.path.expanduser("~"), ".cache", "roblox-kit")


def hdri_dir() -> str:
    d = os.path.join(cache_root(), "hdris")
    os.makedirs(d, exist_ok=True)
    return d


def model_dir(asset_id: str) -> str:
    d = os.path.join(cache_root(), "polyhaven", asset_id)
    os.makedirs(d, exist_ok=True)
    return d


def texture_dir(asset_id: str) -> str:
    d = os.path.join(cache_root(), "materials", "polyhaven", asset_id)
    os.makedirs(d, exist_ok=True)
    return d


def _get_json(url: str) -> dict[str, Any]:
    import requests

    resp = requests.get(url, headers={"User-Agent": USER_AGENT}, timeout=TIMEOUT_S)
    resp.raise_for_status()
    return resp.json()


def _download_file(url: str, dst_path: str) -> str:
    import requests

    if os.path.isfile(dst_path) and os.path.getsize(dst_path) > 0:
        return dst_path
    os.makedirs(os.path.dirname(dst_path), exist_ok=True)
    tmp_path = dst_path + ".part"
    with requests.get(url, headers={"User-Agent": USER_AGENT}, stream=True, timeout=60) as r:
        r.raise_for_status()
        with open(tmp_path, "wb") as fh:
            for chunk in r.iter_content(chunk_size=65536):
                if chunk:
                    fh.write(chunk)
    os.replace(tmp_path, dst_path)
    return dst_path


def search_assets(kind: str = "models", query: str = "", limit: int = 25) -> list[dict[str, Any]]:
    """Search Poly Haven catalog ('hdris', 'models', or 'textures') by substring."""
    if kind not in ("hdris", "models", "textures"):
        raise ValueError(f"Unsupported Poly Haven kind: {kind}")
    catalog = _get_json(f"{API_BASE}/assets?t={kind}")
    q = query.strip().lower()
    hits = []
    for aid, meta in sorted(catalog.items()):
        hay = " ".join([aid, str(meta.get("name", "")), " ".join(meta.get("categories") or []), " ".join(meta.get("tags") or [])]).lower()
        if not q or all(tok in hay for tok in q.split()):
            hits.append({
                "id": aid,
                "name": meta.get("name", aid),
                "categories": meta.get("categories") or [],
                "tags": meta.get("tags") or [],
            })
            if len(hits) >= limit:
                break
    return hits


def fetch_hdri(asset_id: str, res: str = "4k") -> str:
    """Download and cache a CC0 Poly Haven HDRI (.hdr or .exr), returning local path."""
    # Check existing cache first (both hdris/ and materials/polyhaven/<id>/)
    for ext in ("hdr", "exr"):
        cand = os.path.join(hdri_dir(), f"{asset_id}_{res}.{ext}")
        if os.path.isfile(cand) and os.path.getsize(cand) > 0:
            return cand
    legacy_dir = os.path.join(cache_root(), "materials", "polyhaven", asset_id)
    if os.path.isdir(legacy_dir):
        for fn in os.listdir(legacy_dir):
            if fn.lower().endswith((".hdr", ".exr")):
                return os.path.join(legacy_dir, fn)

    files = _get_json(f"{API_BASE}/files/{asset_id}")
    hdri_tree = files.get("hdri") or {}
    pick_res = res if res in hdri_tree else next(iter(hdri_tree.keys()), None)
    if not pick_res:
        raise RuntimeError(f"Poly Haven HDRI '{asset_id}' has no downloadable HDR files")
    fmt_map = hdri_tree[pick_res]
    fmt = "hdr" if "hdr" in fmt_map else ("exr" if "exr" in fmt_map else next(iter(fmt_map.keys())))
    url = fmt_map[fmt]["url"]
    dst = os.path.join(hdri_dir(), f"{asset_id}_{pick_res}.{fmt}")
    return _download_file(url, dst)


def fetch_model(asset_id: str, res: str = "2k") -> str:
    """Download and cache a CC0 Poly Haven glTF 3D model (+ .bin + PBR textures), returning .gltf path."""
    mdir = model_dir(asset_id)
    for pref in (f"{asset_id}_{res}.gltf", f"{asset_id}_2k.gltf", f"{asset_id}_1k.gltf", f"{asset_id}.gltf"):
        cand = os.path.join(mdir, pref)
        if os.path.isfile(cand) and os.path.getsize(cand) > 0:
            return cand

    files = _get_json(f"{API_BASE}/files/{asset_id}")
    gltf_tree = files.get("gltf") or {}
    pick_res = res if res in gltf_tree else ("2k" if "2k" in gltf_tree else ("1k" if "1k" in gltf_tree else next(iter(gltf_tree.keys()), None)))
    if not pick_res:
        raise RuntimeError(f"Poly Haven model '{asset_id}' has no downloadable glTF package")
    entry = gltf_tree[pick_res]["gltf"]
    main_url = entry["url"]
    main_name = os.path.basename(urlparse(main_url).path) or f"{asset_id}_{pick_res}.gltf"
    main_dst = os.path.join(mdir, main_name)
    _download_file(main_url, main_dst)

    # Download all relative includes (.bin, textures/*.jpg, textures/*.png) preserving exact relative paths!
    for rel_path, inc in (entry.get("include") or {}).items():
        inc_url = inc.get("url")
        if not inc_url:
            continue
        norm_rel = rel_path.replace("\\", "/").lstrip("/")
        inc_dst = os.path.join(mdir, *norm_rel.split("/"))
        _download_file(inc_url, inc_dst)

    return main_dst


def fetch_texture(asset_id: str, res: str = "2k") -> dict[str, str]:
    """Download and cache a CC0 Poly Haven PBR texture set (diff, nor_gl, rough, ao, disp)."""
    tdir = texture_dir(asset_id)
    meta_path = os.path.join(tdir, f"maps_{res}.json")
    if os.path.isfile(meta_path):
        try:
            cached = json.load(open(meta_path, encoding="utf-8"))
            if cached and all(os.path.isfile(p) for p in cached.values()):
                return cached
        except Exception:
            pass

    files = _get_json(f"{API_BASE}/files/{asset_id}")
    out: dict[str, str] = {}
    channel_aliases = {
        "color": ("Diffuse", "diff", "col"),
        "normal": ("nor_gl", "Normal"),
        "roughness": ("Rough", "rough"),
        "ao": ("AO", "ao"),
        "displacement": ("Displacement", "disp"),
        "metallic": ("Metal", "metal"),
        "arm": ("arm",),
    }
    for role, keys in channel_aliases.items():
        node = None
        for k in keys:
            if k in files:
                node = files[k]
                break
        if not isinstance(node, dict):
            continue
        pick_res = res if res in node else ("2k" if "2k" in node else ("1k" if "1k" in node else next(iter(node.keys()), None)))
        if not pick_res or not isinstance(node[pick_res], dict):
            continue
        fmt_map = node[pick_res]
        # Prefer jpg for color/rough/ao (fast & compact), png/jpg for normal/disp (never exr unless only option)
        fmt = "jpg" if "jpg" in fmt_map else ("png" if "png" in fmt_map else next(iter(fmt_map.keys())))
        url = fmt_map[fmt]["url"]
        fname = os.path.basename(urlparse(url).path) or f"{asset_id}_{role}_{pick_res}.{fmt}"
        out[role] = _download_file(url, os.path.join(tdir, fname))

    if out:
        with open(meta_path, "w", encoding="utf-8") as fh:
            json.dump(out, fh, indent=2)
    return out


def fetch_pack(pack_name: str, hdri_res: str = "4k", model_res: str = "2k", tex_res: str = "2k") -> dict[str, Any]:
    """Fetch an entire curated CC0 biome pack (HDRIs + textures + 3D models) into local cache."""
    pack = CURATED_PACKS.get(pack_name)
    if not pack:
        raise ValueError(f"Unknown pack '{pack_name}' (available: {', '.join(sorted(CURATED_PACKS))})")
    t0 = time.time()
    result: dict[str, Any] = {"pack": pack_name, "hdris": {}, "textures": {}, "models": {}, "errors": []}

    for hid in pack.get("hdris", []):
        try:
            result["hdris"][hid] = fetch_hdri(hid, res=hdri_res)
        except Exception as exc:
            result["errors"].append(f"hdri:{hid}: {exc}")

    for tid in pack.get("textures", []):
        try:
            result["textures"][tid] = fetch_texture(tid, res=tex_res)
        except Exception as exc:
            result["errors"].append(f"tex:{tid}: {exc}")

    for mid in pack.get("models", []):
        try:
            result["models"][mid] = fetch_model(mid, res=model_res)
        except Exception as exc:
            result["errors"].append(f"model:{mid}: {exc}")

    result["time_s"] = round(time.time() - t0, 2)
    result["status"] = "pass" if (len(result["hdris"]) > 0 and len(result["models"]) > 0) else "fail"
    return result


def list_cached_summary() -> dict[str, Any]:
    """Inspect already-cached local Poly Haven HDRIs, models, and textures (100% offline)."""
    hdris = sorted(fn for fn in os.listdir(hdri_dir()) if fn.lower().endswith((".hdr", ".exr"))) if os.path.isdir(hdri_dir()) else []
    ph_root = os.path.join(cache_root(), "polyhaven")
    models = []
    if os.path.isdir(ph_root):
        for d in sorted(os.listdir(ph_root)):
            sub = os.path.join(ph_root, d)
            if os.path.isdir(sub) and any(fn.lower().endswith((".gltf", ".glb")) for fn in os.listdir(sub)):
                models.append(d)
    tex_root = os.path.join(cache_root(), "materials", "polyhaven")
    textures = sorted(d for d in os.listdir(tex_root) if os.path.isdir(os.path.join(tex_root, d))) if os.path.isdir(tex_root) else []
    return {"hdris": hdris, "models": models, "textures": textures}
