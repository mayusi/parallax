"""budget.py — Roblox UI VRAM, Texture & Draw-Call Auditor (Parallax UI v10, Pillar G1).

    python kit/ui/budget.py <Screen> [--models src/ui] [--art build/ui/art]
                                     [--specs assets/ui] [--tier mobile|console|desktop]
                                     [--out build/ui]

Walks the compiled Rojo model (<models>/<Screen>.model.json) alongside art.json / PNG dimensions
and optional screen specs / flipbooks to audit GPU memory and overdraw budgets:
  - Uncompressed RGBA GPU texture VRAM in MB: (width * height * 4 * 1.33) / (1024 * 1024)
    (accounts for 4 bytes/px RGBA + 1.33x mipmap chain overhead; deduplicates atlased pieces
    onto their shared atlas sheet so atlas packing is accurately credited)
  - Unique uploaded texture/asset count & animated flipbook memory footprint
  - CanvasGroup overdraw count (flags mobile GPU risk if > 4 active CanvasGroups)
  - EditableImage & ViewportFrame instance counts
  - Tier caps:
      mobile  : <= 24.0 MB VRAM, <= 4 active CanvasGroups
      console : <= 48.0 MB VRAM, <= 8 active CanvasGroups (warns > 4 mobile risk)
      desktop : <= 64.0 MB VRAM, <= 12 active CanvasGroups (warns > 4 mobile risk)

Writes <out>/<Screen>.budget.json and emits standard Parallax JSON (`pass` | `warn` | `fail`).
"""

from __future__ import annotations

import argparse
import json
import os
import re
import sys
import time
from typing import Any

from PIL import Image

MIPMAP_FACTOR = 1.33
BYTES_PER_PIXEL = 4
ROBLOX_MAX_TEX_SIDE = 1024
MOBILE_CANVASGROUP_RISK = 4

TIER_CAPS: dict[str, dict[str, Any]] = {
    "mobile": {
        "max_vram_mb": 24.0,
        "max_canvas_groups": 4,
        "max_editable_images": 4,
        "max_viewports": 2,
        "max_textures": 48,
    },
    "console": {
        "max_vram_mb": 48.0,
        "max_canvas_groups": 8,
        "max_editable_images": 8,
        "max_viewports": 4,
        "max_textures": 96,
    },
    "desktop": {
        "max_vram_mb": 64.0,
        "max_canvas_groups": 12,
        "max_editable_images": 12,
        "max_viewports": 6,
        "max_textures": 128,
    },
}

_FLIPBOOK_FRAME_RE = re.compile(r"^(.+)_f(\d{2,4})$")


def emit(status: str, summary: str, next_action: str, **extra: Any) -> int:
    print(json.dumps({"schema": 1, "status": status, "summary": summary, "next_action": next_action, **extra}))
    return 0 if status in ("pass", "warn") else 1


def rgba_vram_bytes(width: int, height: int, mipmap_factor: float = MIPMAP_FACTOR) -> float:
    """Return uncompressed RGBA GPU texture footprint in bytes (4 B/px * mipmap_factor)."""
    return max(0, int(width)) * max(0, int(height)) * BYTES_PER_PIXEL * float(mipmap_factor)


def rgba_vram_mb(width: int, height: int, mipmap_factor: float = MIPMAP_FACTOR) -> float:
    """Return uncompressed RGBA GPU texture footprint in MiB."""
    return rgba_vram_bytes(width, height, mipmap_factor=mipmap_factor) / (1024.0 * 1024.0)


def _attr_value(attrs: dict[str, Any], key: str) -> Any:
    v = attrs.get(key)
    if isinstance(v, dict) and len(v) == 1:
        return next(iter(v.values()))
    return v


def _load_art_manifest(art_root: str, identity: str | None) -> dict[str, Any]:
    candidates = []
    if identity:
        candidates.append(os.path.join(art_root, identity, "art.json"))
    candidates.append(os.path.join(art_root, "art.json"))
    for path in candidates:
        if os.path.isfile(path):
            try:
                with open(path, encoding="utf-8") as fh:
                    data = json.load(fh)
                if isinstance(data, dict):
                    return data
            except (OSError, ValueError):
                pass
    return {}


def _parse_size_field(size: Any) -> tuple[int, int] | None:
    if isinstance(size, (int, float)) and size > 0:
        s = int(round(size))
        return (s, s)
    if isinstance(size, (list, tuple)) and len(size) >= 2:
        try:
            w, h = int(round(float(size[0]))), int(round(float(size[1])))
            if w > 0 and h > 0:
                return (w, h)
        except (TypeError, ValueError):
            pass
    return None


def _png_size(path: str) -> tuple[int, int] | None:
    if not path or not os.path.isfile(path):
        return None
    try:
        with Image.open(path) as im:
            return int(im.width), int(im.height)
    except OSError:
        return None


def _normalize_art_ref(raw: str | None) -> str | None:
    if not raw or not isinstance(raw, str):
        return None
    s = raw.strip()
    if not s:
        return None
    if s.startswith("art:"):
        return s[4:].strip()
    return s


def _find_uifx_sidecar(art_roots: list[str], ref: str) -> tuple[dict[str, Any] | None, str | None]:
    """Locate `<piece>.uifx.json` for a texture ref like `<identity>/<piece>` or `<identity>/<piece>_f000`."""
    if "/" not in ref:
        return None, None
    ident, piece = ref.split("/", 1)
    base_piece = piece
    m = _FLIPBOOK_FRAME_RE.match(piece)
    if m:
        base_piece = m.group(1)
    elif base_piece.endswith("_sheet"):
        base_piece = base_piece[: -len("_sheet")]

    for root in art_roots:
        sidecar = os.path.join(root, ident, f"{base_piece}.uifx.json")
        if os.path.isfile(sidecar):
            try:
                with open(sidecar, encoding="utf-8") as fh:
                    return json.load(fh), os.path.dirname(sidecar)
            except (OSError, ValueError):
                pass
    return None, None


def _collect_spec_refs(spec: dict[str, Any] | None, identity_hint: str | None) -> tuple[set[str], int, int]:
    """Collect art refs and any flipbook / editable_image hints declared in the screen spec."""
    refs: set[str] = set()
    spec_editables = 0
    spec_viewports = 0
    if not isinstance(spec, dict):
        return refs, spec_editables, spec_viewports

    ident = spec.get("identity") or identity_hint

    def _add_ref(val: Any) -> None:
        if not isinstance(val, str) or not val.strip():
            return
        s = val.strip()
        if s.startswith("art:"):
            refs.add(s)
        elif "/" in s and not s.startswith(("http://", "https://", "rbxassetid://", "rbxasset://")):
            refs.add("art:" + s)
        elif ident and s and " " not in s and not s.startswith("#"):
            refs.add(f"art:{ident}/{s}")

    def walk(node: Any) -> None:
        nonlocal spec_editables, spec_viewports
        if isinstance(node, list):
            for item in node:
                walk(item)
            return
        if not isinstance(node, dict):
            return
        ntype = str(node.get("type") or "").lower()
        if ntype in ("inspect3d", "viewport"):
            spec_viewports += 1
        if ntype in ("editable_image", "canvas_fx") or node.get("canvas_fx") or node.get("editable_image"):
            spec_editables += 1
        for k in ("image", "art", "plate", "flipbook", "sheet"):
            if isinstance(node.get(k), str):
                _add_ref(node[k])
        if isinstance(node.get("states"), dict):
            for st in node["states"].values():
                if isinstance(st, dict):
                    for k in ("art", "image"):
                        if isinstance(st.get(k), str):
                            _add_ref(st[k])
        for child_key in ("children", "nodes", "items", "slices", "layers"):
            if child_key in node:
                walk(node[child_key])

    walk(spec)
    return refs, spec_editables, spec_viewports


def _collect_reel_refs(specs_dir: str, screen: str) -> set[str]:
    """Collect any flipbook `art` frame refs declared in `<specs>/<Screen>.reel.json`."""
    refs: set[str] = set()
    reel_path = os.path.join(specs_dir, f"{screen}.reel.json")
    if not os.path.isfile(reel_path):
        return refs
    try:
        with open(reel_path, encoding="utf-8") as fh:
            reel = json.load(fh)
    except (OSError, ValueError):
        return refs
    for tr in reel.get("tracks") or []:
        if not isinstance(tr, dict):
            continue
        if tr.get("macro") in ("flipbook", "cycle") and isinstance(tr.get("frames"), str):
            tpl = tr["frames"]
            count = int(tr.get("count") or 0)
            for k in range(max(0, count)):
                try:
                    refs.add("art:" + tpl.format(k=k))
                except (KeyError, ValueError, IndexError):
                    break
        elif tr.get("prop") == "art":
            for key in tr.get("keys") or []:
                if isinstance(key, list) and len(key) >= 2 and isinstance(key[1], str):
                    val = key[1]
                    refs.add(val if val.startswith("art:") else "art:" + val)
    return refs


def audit_budget(
    screen: str,
    models: str = "src/ui",
    art: str = "build/ui/art",
    specs: str = "assets/ui",
    tier: str = "mobile",
    out: str = "build/ui",
    write_report: bool = True,
) -> dict[str, Any]:
    """Audit a screen's Roblox GPU VRAM, texture count, flipbook footprint, CanvasGroup overdraw,
    EditableImage, and ViewportFrame usage against `tier` caps."""
    tier_key = str(tier).lower()
    if tier_key not in TIER_CAPS:
        raise ValueError(f"budget: unknown tier '{tier}' (choose from {', '.join(TIER_CAPS)})")
    caps = TIER_CAPS[tier_key]

    model_path = os.path.join(models, f"{screen}.model.json")
    if not os.path.isfile(model_path):
        raise FileNotFoundError(f"budget: no compiled model at {model_path}")

    with open(model_path, encoding="utf-8") as fh:
        model = json.load(fh)

    spec_path = os.path.join(specs, f"{screen}.json")
    spec = None
    if os.path.isfile(spec_path):
        try:
            with open(spec_path, encoding="utf-8") as fh:
                spec = json.load(fh)
        except (OSError, ValueError):
            spec = None

    root_attrs = ((model.get("Properties") or {}).get("Attributes") or {}).get("Attributes") or {}
    identity = _attr_value(root_attrs, "Kit_Identity") or (spec.get("identity") if isinstance(spec, dict) else None)

    art_roots = [art]
    src_art = os.path.join(specs, "art")
    if os.path.normpath(src_art) != os.path.normpath(art):
        art_roots.append(src_art)

    # Walk Rojo model tree
    total_instances = 0
    canvas_groups: list[dict[str, Any]] = []
    viewport_frames: list[str] = []
    editable_images: list[str] = []
    raw_refs: list[tuple[str, str, tuple[int, int] | None]] = []  # (ref_str, node_path, hint_size)

    def _udim_hint(props: dict[str, Any]) -> tuple[int, int] | None:
        sz = (props.get("Size") or {}).get("UDim2")
        if isinstance(sz, list) and len(sz) == 2:
            try:
                w = int(round(float(sz[0][0]) * 1920 + float(sz[0][1])))
                h = int(round(float(sz[1][0]) * 1080 + float(sz[1][1])))
                if w > 0 and h > 0:
                    return (min(w, 2048), min(h, 2048))
            except (TypeError, ValueError, IndexError):
                pass
        return None

    def walk(inst: dict[str, Any], path: str, parent_visible: bool = True) -> None:
        nonlocal total_instances
        total_instances += 1
        cls = str(inst.get("ClassName") or "")
        props = inst.get("Properties") or {}
        attrs = (props.get("Attributes") or {}).get("Attributes") or {}
        vis = parent_visible and (props.get("Visible", True) is not False)

        if cls == "CanvasGroup":
            g_trans = float(props.get("GroupTransparency") or 0.0)
            active = bool(vis and g_trans < 0.99)
            canvas_groups.append({"path": path, "active": active, "group_transparency": round(g_trans, 3)})
        elif cls == "ViewportFrame":
            viewport_frames.append(path)
        elif cls == "EditableImage":
            editable_images.append(path)

        # Detect runtime EditableImage / CanvasFx bindings via attributes
        if cls != "EditableImage":
            for ek in ("Kit_CanvasFx", "Kit_EditableImage", "EditableImage", "CanvasFx_Mode"):
                if _attr_value(attrs, ek):
                    editable_images.append(path)
                    break

        hint_sz = _udim_hint(props)
        kit_art = _attr_value(attrs, "KitArt")
        if isinstance(kit_art, str) and kit_art.strip():
            raw_refs.append(("art:" + _normalize_art_ref(kit_art), path, hint_sz))

        img_prop = props.get("Image")
        if isinstance(img_prop, str) and img_prop.strip():
            # Avoid double-counting when Image is empty/placeholder and KitArt already points to the piece
            if not (kit_art and img_prop.startswith("art:") and _normalize_art_ref(img_prop) == _normalize_art_ref(kit_art)):
                raw_refs.append((img_prop.strip(), path, hint_sz))

        # Flipbook / state art attributes
        for ak, av in attrs.items():
            val = _attr_value(attrs, ak)
            if ak in ("Kit_Flipbook", "Kit_Fx_Flipbook", "Flipbook_Sheet") and isinstance(val, str) and val.strip():
                r = val.strip()
                raw_refs.append((r if r.startswith(("art:", "rbxassetid://")) else "art:" + r, path, hint_sz))
            elif ak.startswith("Kit_State_") and isinstance(val, str):
                try:
                    st_obj = json.loads(val)
                    if isinstance(st_obj, dict) and isinstance(st_obj.get("art"), str):
                        r = st_obj["art"].strip()
                        raw_refs.append((r if r.startswith("art:") else "art:" + r, path, hint_sz))
                except ValueError:
                    pass

        for child in inst.get("Children") or []:
            cname = str(child.get("Name") or child.get("ClassName") or "Node")
            walk(child, f"{path}.{cname}", vis)

    walk(model, str(model.get("Name") or screen), True)

    # Supplement with spec & reel flipbook references (without duplicating already counted instances)
    spec_refs, spec_editables, spec_viewports = _collect_spec_refs(spec, identity)
    reel_refs = _collect_reel_refs(specs, screen)
    existing_ref_keys = {r for r, _, _ in raw_refs}
    for r in sorted(spec_refs | reel_refs):
        if r not in existing_ref_keys:
            raw_refs.append((r, "<spec/reel>", None))
            existing_ref_keys.add(r)

    if not editable_images and spec_editables > 0:
        editable_images = [f"<spec:editable_{i}>" for i in range(spec_editables)]
    if not viewport_frames and spec_viewports > 0:
        viewport_frames = [f"<spec:viewport_{i}>" for i in range(spec_viewports)]

    # Resolve unique GPU textures (deduplicating atlas sheets and tracking flipbooks)
    manifest_cache: dict[str, dict[str, Any]] = {}

    def get_manifest(ident_key: str) -> dict[str, Any]:
        if ident_key not in manifest_cache:
            manifest_cache[ident_key] = _load_art_manifest(art, ident_key or None)
        return manifest_cache[ident_key]

    unique_textures: dict[str, dict[str, Any]] = {}
    flipbook_seen: set[str] = set()
    oversized_textures: list[dict[str, Any]] = []

    for ref_str, node_path, hint_sz in raw_refs:
        if ref_str.startswith("art:"):
            norm = _normalize_art_ref(ref_str) or ""
            ident_part, piece_part = (norm.split("/", 1) if "/" in norm else (identity or "", norm))
            manifest = get_manifest(ident_part)
            entry = manifest.get(piece_part) or manifest.get(norm) or {}

            # If packed into an atlas sheet, charge the shared sheet ONCE
            atlas_info = entry.get("atlas")
            if isinstance(atlas_info, list) and len(atlas_info) >= 5:
                sheet_name = str(atlas_info[0])
                tex_key = f"art:{ident_part}/{sheet_name}" if ident_part else f"art:{sheet_name}"
                sheet_meta = manifest.get(sheet_name) or {}
                dims = _parse_size_field(sheet_meta.get("size"))
                if dims is None:
                    for root in art_roots:
                        p = os.path.join(root, ident_part, f"{sheet_name}.png") if ident_part else os.path.join(root, f"{sheet_name}.png")
                        dims = _png_size(p)
                        if dims:
                            break
                w, h = dims or (1024, 1024)
                if tex_key not in unique_textures:
                    unique_textures[tex_key] = {
                        "id": tex_key,
                        "kind": "atlas_sheet",
                        "width": w,
                        "height": h,
                        "vram_mb": round(rgba_vram_mb(w, h), 4),
                        "estimated": dims is None,
                        "pieces": [piece_part],
                        "nodes": [node_path],
                    }
                else:
                    if piece_part not in unique_textures[tex_key]["pieces"]:
                        unique_textures[tex_key]["pieces"].append(piece_part)
                    if node_path not in unique_textures[tex_key]["nodes"]:
                        unique_textures[tex_key]["nodes"].append(node_path)
                continue

            # Check if this piece is part of a uifx flipbook
            uifx_meta, uifx_dir = _find_uifx_sidecar(art_roots, f"{ident_part}/{piece_part}" if ident_part else piece_part)
            is_flipbook = bool(uifx_meta or _FLIPBOOK_FRAME_RE.match(piece_part) or piece_part.endswith("_sheet"))

            tex_key = f"art:{ident_part}/{piece_part}" if ident_part else f"art:{piece_part}"
            if tex_key in unique_textures:
                if node_path not in unique_textures[tex_key]["nodes"]:
                    unique_textures[tex_key]["nodes"].append(node_path)
                continue

            dims = _parse_size_field(entry.get("size"))
            resolved_path = None
            if dims is None:
                for root in art_roots:
                    candidates_p = [
                        os.path.join(root, ident_part, f"{piece_part}.png") if ident_part else os.path.join(root, f"{piece_part}.png"),
                        os.path.join(root, f"{norm}.png"),
                    ]
                    for p in candidates_p:
                        d = _png_size(p)
                        if d:
                            dims = d
                            resolved_path = p
                            break
                    if dims:
                        break
            if dims is None and uifx_meta:
                if uifx_meta.get("sheet") and uifx_dir:
                    dims = _png_size(os.path.join(uifx_dir, uifx_meta["sheet"]))
                if dims is None:
                    dims = _parse_size_field(uifx_meta.get("frame_size"))

            estimated = dims is None
            w, h = dims or hint_sz or (256, 256)
            kind = "flipbook" if is_flipbook else "texture"
            unique_textures[tex_key] = {
                "id": tex_key,
                "kind": kind,
                "width": w,
                "height": h,
                "vram_mb": round(rgba_vram_mb(w, h), 4),
                "estimated": estimated,
                "path": resolved_path.replace("\\", "/") if resolved_path else None,
                "nodes": [node_path],
            }
            if is_flipbook:
                base_fb = _FLIPBOOK_FRAME_RE.match(piece_part).group(1) if _FLIPBOOK_FRAME_RE.match(piece_part) else piece_part
                flipbook_seen.add(f"{ident_part}/{base_fb}")
        else:
            # rbxassetid:// or other remote asset
            tex_key = ref_str
            if tex_key in unique_textures:
                if node_path not in unique_textures[tex_key]["nodes"]:
                    unique_textures[tex_key]["nodes"].append(node_path)
                continue
            w, h = hint_sz or (256, 256)
            unique_textures[tex_key] = {
                "id": tex_key,
                "kind": "remote_asset",
                "width": w,
                "height": h,
                "vram_mb": round(rgba_vram_mb(w, h), 4),
                "estimated": True,
                "nodes": [node_path],
            }

    # Add EditableImage dynamic buffer VRAM (default 128x128 RGBA per EditableImage if procedural)
    editable_vram_mb = round(len(editable_images) * rgba_vram_mb(128, 128, mipmap_factor=1.0), 4)

    texture_list = sorted(unique_textures.values(), key=lambda t: (-t["vram_mb"], t["id"]))
    for t in texture_list:
        if t["width"] > ROBLOX_MAX_TEX_SIDE or t["height"] > ROBLOX_MAX_TEX_SIDE:
            oversized_textures.append({"id": t["id"], "width": t["width"], "height": t["height"]})

    texture_vram_mb = sum(t["vram_mb"] for t in texture_list)
    flipbook_vram_mb = sum(t["vram_mb"] for t in texture_list if t["kind"] == "flipbook")
    total_vram_mb = round(texture_vram_mb + editable_vram_mb, 4)

    active_cg = sum(1 for cg in canvas_groups if cg["active"])
    total_cg = len(canvas_groups)
    unique_count = len(texture_list)

    failures: list[str] = []
    warnings: list[str] = []

    if total_vram_mb > caps["max_vram_mb"]:
        failures.append(
            f"VRAM {total_vram_mb:.2f} MB exceeds {tier_key} cap ({caps['max_vram_mb']:.1f} MB)"
        )
    elif total_vram_mb > 0.80 * caps["max_vram_mb"]:
        warnings.append(
            f"VRAM {total_vram_mb:.2f} MB is above 80% of {tier_key} cap ({caps['max_vram_mb']:.1f} MB)"
        )

    if tier_key == "mobile" and active_cg > caps["max_canvas_groups"]:
        failures.append(
            f"CanvasGroup overdraw: {active_cg} active CanvasGroups exceed mobile cap (<= {caps['max_canvas_groups']})"
        )
    elif active_cg > MOBILE_CANVASGROUP_RISK:
        warnings.append(
            f"Mobile GPU overdraw risk: {active_cg} active CanvasGroups (> {MOBILE_CANVASGROUP_RISK})"
        )
    if active_cg > caps["max_canvas_groups"] and tier_key != "mobile":
        warnings.append(
            f"CanvasGroup count {active_cg} exceeds {tier_key} guideline (<= {caps['max_canvas_groups']})"
        )

    if len(editable_images) > caps["max_editable_images"]:
        warnings.append(
            f"EditableImage count {len(editable_images)} exceeds {tier_key} guideline (<= {caps['max_editable_images']})"
        )
    if len(viewport_frames) > caps["max_viewports"]:
        warnings.append(
            f"ViewportFrame count {len(viewport_frames)} exceeds {tier_key} guideline (<= {caps['max_viewports']})"
        )
    if unique_count > caps["max_textures"]:
        warnings.append(
            f"Unique texture uploads ({unique_count}) exceed {tier_key} guideline (<= {caps['max_textures']})"
        )
    if oversized_textures:
        names = ", ".join(f"{o['id']} ({o['width']}x{o['height']})" for o in oversized_textures[:3])
        warnings.append(f"{len(oversized_textures)} texture(s) exceed Roblox 1024px side cap: {names}")

    if failures:
        status = "fail"
    elif warnings:
        status = "warn"
    else:
        status = "pass"

    report: dict[str, Any] = {
        "schema": 1,
        "kind": "ui_budget",
        "screen": screen,
        "tier": tier_key,
        "status": status,
        "caps": dict(caps),
        "mipmap_factor": MIPMAP_FACTOR,
        "vram_mb": total_vram_mb,
        "texture_vram_mb": round(texture_vram_mb, 4),
        "flipbook_vram_mb": round(flipbook_vram_mb, 4),
        "editable_image_vram_mb": editable_vram_mb,
        "unique_textures": unique_count,
        "flipbook_count": len(flipbook_seen),
        "canvas_groups": total_cg,
        "active_canvas_groups": active_cg,
        "editable_images": len(editable_images),
        "viewport_frames": len(viewport_frames),
        "total_instances": total_instances,
        "oversized_textures": oversized_textures,
        "warnings": warnings,
        "failures": failures,
        "textures": texture_list,
        "canvas_group_nodes": canvas_groups,
        "editable_image_nodes": editable_images,
        "viewport_frame_nodes": viewport_frames,
        "made": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
    }

    report_path = None
    if write_report and out:
        os.makedirs(out, exist_ok=True)
        report_path = os.path.join(out, f"{screen}.budget.json")
        with open(report_path, "w", encoding="utf-8", newline="\n") as fh:
            json.dump(report, fh, indent=1)
        report["report"] = report_path.replace("\\", "/")

    return report


def main(argv: list[str] | None = None) -> int:
    try:
        sys.stdout.reconfigure(encoding="utf-8")
    except Exception:  # noqa: BLE001
        pass

    ap = argparse.ArgumentParser(description="Roblox UI VRAM, Texture & Draw-Call Auditor (Parallax UI v10)")
    ap.add_argument("screen", help="Screen name (matches <models>/<Screen>.model.json)")
    ap.add_argument("--models", default="src/ui", help="Directory containing compiled Rojo .model.json files")
    ap.add_argument("--art", default="build/ui/art", help="Compiled UI art root directory (with art.json)")
    ap.add_argument("--specs", default="assets/ui", help="Screen specs directory")
    ap.add_argument("--tier", default="mobile", choices=list(TIER_CAPS.keys()), help="Target hardware budget tier")
    ap.add_argument("--out", default="build/ui", help="Output directory for <Screen>.budget.json")
    a = ap.parse_args(argv)

    try:
        rep = audit_budget(
            a.screen,
            models=a.models,
            art=a.art,
            specs=a.specs,
            tier=a.tier,
            out=a.out,
            write_report=True,
        )
    except FileNotFoundError as exc:
        return emit("fail", str(exc), f"compile {a.screen} first or verify --models path")
    except Exception as exc:  # noqa: BLE001
        return emit("fail", f"budget {a.screen}: {exc}", "check model JSON and art directory")

    summary = (
        f"budget {a.screen} [{rep['tier']}]: {rep['vram_mb']:.2f}/{rep['caps']['max_vram_mb']:.0f} MB VRAM, "
        f"{rep['unique_textures']} unique texture(s) (flipbooks {rep['flipbook_vram_mb']:.2f} MB), "
        f"{rep['active_canvas_groups']} active CanvasGroup(s), "
        f"{rep['editable_images']} EditableImage(s), {rep['viewport_frames']} ViewportFrame(s)"
    )
    if rep["failures"]:
        summary += " — FAIL: " + "; ".join(rep["failures"])
        nxt = "downscale large textures, pack small icons into atlas sheets, or flatten excess CanvasGroups"
    elif rep["warnings"]:
        summary += " — WARN: " + "; ".join(rep["warnings"])
        nxt = rep["warnings"][0]
    else:
        nxt = f"budget green for {rep['tier']} — report at {rep.get('report', a.out)}"

    return emit(
        rep["status"],
        summary,
        nxt,
        screen=rep["screen"],
        tier=rep["tier"],
        vram_mb=rep["vram_mb"],
        flipbook_vram_mb=rep["flipbook_vram_mb"],
        unique_textures=rep["unique_textures"],
        canvas_groups=rep["canvas_groups"],
        active_canvas_groups=rep["active_canvas_groups"],
        editable_images=rep["editable_images"],
        viewport_frames=rep["viewport_frames"],
        warnings=rep["warnings"],
        failures=rep["failures"],
        report=rep.get("report"),
    )


if __name__ == "__main__":
    raise SystemExit(main())
