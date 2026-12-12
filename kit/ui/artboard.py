"""artboard.py — Live Interactive HTML/CSS/SVG/JS Review Workbench (Parallax UI v10, Pillar G1).

    python kit/ui/artboard.py <Screen> [--specs assets/ui] [--models src/ui]
                                       [--ui build/ui] [--out build/ui/artboard] [--open]

Generates a sleek, dark-studio, 100% self-contained offline HTML file (`<out>/<Screen>.html`)
that opens directly in Edge/Chrome with zero server required:
  - Embedded rendered Desktop (1920x1080), Tablet (1024x768), and Phone (844x390) previews (data URIs)
  - Live interactive clickable hotspot overlays mapped from the compiled model's boxes with
    hover / press / selected / disabled state preview + interactive Slider, Radial Wheel &
    3D Parallax Foil Card-Tilt preview widgets
  - Instant viewport switcher (Desktop 1920x1080 / Tablet 1024x768 / Phone 844x390)
  - Diagnostic overlay toggles:
      * Roblox top-left 260x58 TopBar safe-zone box
      * safe_inset border-clip guides
      * Live CSS SVG <feColorMatrix> CVD simulator (Normal / Protanopia / Deuteranopia / Tritanopia)
      * Saliency / Diffmap overlay toggle + opacity control (auto-discovered in build/ui)
      * Pixel coordinate inspector, axis rulers, and drag distance ruler
  - Embedded reel player & timeline scrubber (MP4 with audio, GIF, or reel/motion filmstrip)
  - Embedded UI foley sound test pads when build/ui/sounds/<identity>/*.wav exist
"""

from __future__ import annotations

import argparse
import base64
import copy
import html
import importlib.util
import io
import json
import os
import sys
import time
import webbrowser
from typing import Any

from PIL import Image

HERE = os.path.dirname(os.path.abspath(__file__))

VIEWPORT_SPECS: tuple[tuple[str, str, int, int], ...] = (
    ("desktop", "Desktop 1920x1080", 1920, 1080),
    ("tablet", "Tablet 1024x768", 1024, 768),
    ("phone", "Phone 844x390", 844, 390),
)

TOPBAR_SAFE_ZONE = (0, 0, 260, 58)
INTERACTIVE_CLASSES = {"TextButton", "ImageButton", "TextBox"}
STATE_ORDER = ("hover", "press", "selected", "disabled")
FOLEY_ORDER = ("hover", "press", "confirm", "back", "error", "open", "close", "tick", "moment")

# Machado, Oliveira & Fernandes (2009) severity 1.0 SVG feColorMatrix values (5x4 rows)
CVD_SVG_MATRICES: dict[str, str] = {
    "protanopia": (
        "0.152286 1.052583 -0.204868 0 0 "
        "0.114503 0.786281 0.099216 0 0 "
        "-0.003882 -0.048116 1.051998 0 0 "
        "0 0 0 1 0"
    ),
    "deuteranopia": (
        "0.367322 0.860646 -0.227968 0 0 "
        "0.280085 0.672501 0.047413 0 0 "
        "-0.011820 0.042940 0.968881 0 0 "
        "0 0 0 1 0"
    ),
    "tritanopia": (
        "1.255528 -0.076749 -0.178779 0 0 "
        "-0.078411 0.930809 0.146371 0 0 "
        "0.004733 0.691367 0.303900 0 0 "
        "0 0 0 1 0"
    ),
}


def emit(status: str, summary: str, next_action: str, **extra: Any) -> int:
    print(json.dumps({"schema": 1, "status": status, "summary": summary, "next_action": next_action, **extra}))
    return 0 if status == "pass" else 1


def _load_preview_module():
    path = os.path.join(HERE, "preview.py")
    if not os.path.isfile(path):
        return None
    spec = importlib.util.spec_from_file_location("kit_ui_preview_artboard", path)
    if spec is None or spec.loader is None:
        return None
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def _image_to_data_uri(im: Image.Image, max_width: int = 1920) -> str:
    rgb = im.convert("RGBA") if im.mode in ("RGBA", "LA") else im.convert("RGB")
    if max_width and rgb.width > max_width:
        nh = max(1, int(round(rgb.height * max_width / float(rgb.width))))
        rgb = rgb.resize((max_width, nh), Image.LANCZOS)
    buf = io.BytesIO()
    rgb.save(buf, format="PNG", optimize=True)
    return "data:image/png;base64," + base64.b64encode(buf.getvalue()).decode("ascii")


def _file_to_data_uri(path: str, mime: str) -> str | None:
    if not path or not os.path.isfile(path):
        return None
    try:
        with open(path, "rb") as fh:
            raw = fh.read()
        return f"data:{mime};base64," + base64.b64encode(raw).decode("ascii")
    except OSError:
        return None


def _attr_val(inst: dict[str, Any], key: str) -> Any:
    attrs = ((inst.get("Properties") or {}).get("Attributes") or {}).get("Attributes") or {}
    v = attrs.get(key)
    if isinstance(v, dict) and len(v) == 1:
        return next(iter(v.values()))
    return v


def _all_attrs(inst: dict[str, Any]) -> dict[str, Any]:
    raw = ((inst.get("Properties") or {}).get("Attributes") or {}).get("Attributes") or {}
    out: dict[str, Any] = {}
    for k, v in raw.items():
        if isinstance(v, dict) and len(v) == 1:
            out[k] = next(iter(v.values()))
        else:
            out[k] = v
    return out


def _collect_node_catalog(model: dict[str, Any] | None) -> dict[str, dict[str, Any]]:
    """Walk compiled Rojo ScreenGui model and return metadata per dotted node path."""
    catalog: dict[str, dict[str, Any]] = {}
    if not isinstance(model, dict):
        return catalog

    def walk(inst: dict[str, Any], path: str) -> None:
        cls = str(inst.get("ClassName") or "")
        props = inst.get("Properties") or {}
        attrs = _all_attrs(inst)
        states_raw = attrs.get("Kit_States")
        states = [s for s in STATE_ORDER if states_raw and s in str(states_raw).split(",")]
        state_styles: dict[str, Any] = {}
        for st in states:
            raw_st = attrs.get(f"Kit_State_{st}")
            if isinstance(raw_st, str):
                try:
                    state_styles[st] = json.loads(raw_st)
                except ValueError:
                    pass
        archetype = None
        for ak in ("Kit_Archetype", "Kit_Kind", "Kit_Widget"):
            if attrs.get(ak):
                archetype = str(attrs[ak])
                break
        if archetype is None:
            if attrs.get("Kit_Radial") or attrs.get("Radial_Slices"):
                archetype = "radial"
            elif attrs.get("Kit_Slider") or any(c.get("ClassName") == "UIDragDetector" for c in inst.get("Children") or []):
                archetype = "slider"
            elif attrs.get("Kit_CardTilt") or attrs.get("Card_Tilt"):
                archetype = "card"
            elif attrs.get("Kit_Drum"):
                archetype = "drum"
            elif cls == "ViewportFrame":
                archetype = "inspect3d"

        safe_inset = attrs.get("Kit_SafeInset") or attrs.get("SafeInset")
        if isinstance(safe_inset, str):
            try:
                safe_inset = json.loads(safe_inset)
            except ValueError:
                safe_inset = None

        text = str(props.get("Text") or "")
        if not text:
            for c in inst.get("Children") or []:
                if c.get("Name") == "Label" and c.get("ClassName") == "TextLabel":
                    text = str((c.get("Properties") or {}).get("Text") or "")
                    break

        interactive = bool(cls in INTERACTIVE_CLASSES or states or archetype)
        catalog[path] = {
            "path": path,
            "name": str(inst.get("Name") or path.split(".")[-1]),
            "className": cls,
            "interactive": interactive,
            "text": text,
            "states": states,
            "stateStyles": state_styles,
            "archetype": archetype,
            "art": attrs.get("KitArt") or props.get("Image") or "",
            "safeInset": safe_inset,
            "motionEnter": attrs.get("Motion_enter") or None,
        }
        for c in inst.get("Children") or []:
            cname = str(c.get("Name") or c.get("ClassName") or "Node")
            walk(c, f"{path}.{cname}")

    for root in model.get("Children") or []:
        rname = str(root.get("Name") or root.get("ClassName") or "Root")
        walk(root, rname)
    return catalog


def _render_state_patches(preview_mod, model: dict[str, Any], desk_boxes: dict[str, list[float]], catalog: dict[str, dict[str, Any]]) -> dict[str, dict[str, str]]:
    """Render cropped PNG data URIs for each stated node's hover/press/selected/disabled visual states."""
    stated = [(pth, info["states"]) for pth, info in catalog.items() if info["states"] and pth in desk_boxes][:16]
    if not stated or preview_mod is None:
        return {}
    needed_states = [s for s in STATE_ORDER if any(s in sts for _, sts in stated)]
    if not needed_states:
        return {}

    stated_map = dict(stated)
    state_frames: dict[str, Image.Image] = {}
    for st in needed_states:
        m = copy.deepcopy(model)

        def walk(inst: dict[str, Any], path: str, st: str = st) -> None:
            if path in stated_map and st in stated_map[path]:
                preview_mod.apply_state(inst, st)
            for c in inst.get("Children") or []:
                walk(c, f"{path}.{c.get('Name')}")

        for r in m.get("Children") or []:
            walk(r, r.get("Name"))
        im, _ = preview_mod.draw_viewport(m, 1920, 1080, "desktop")
        state_frames[st] = im.convert("RGB")

    patches: dict[str, dict[str, str]] = {}
    for pth, sts in stated:
        x, y, w, h = desk_boxes[pth]
        x0, y0 = max(0, int(round(x))), max(0, int(round(y)))
        x1, y1 = min(1920, int(round(x + w))), min(1080, int(round(y + h)))
        if x1 <= x0 + 1 or y1 <= y0 + 1:
            continue
        patches[pth] = {}
        for st in sts:
            crop = state_frames[st].crop((x0, y0, x1, y1))
            patches[pth][st] = _image_to_data_uri(crop, max_width=640)
    return patches


def _discover_overlays(screen: str, ui_dir: str) -> dict[str, str]:
    """Discover saliency/diffmap diagnostic PNGs in build/ui or build/judge/ui."""
    overlays: dict[str, str] = {}
    candidates = [
        ("diffmap", [os.path.join(ui_dir, f"{screen}.diffmap.png")]),
        (
            "saliency",
            [
                os.path.join(ui_dir, f"{screen}.saliency.png"),
                os.path.join(ui_dir, f"{screen}.heatmap.png"),
                os.path.join("build", "judge", "ui", screen, "saliency.png"),
            ],
        ),
    ]
    for key, paths in candidates:
        for p in paths:
            if os.path.isfile(p):
                uri = _file_to_data_uri(p, "image/png")
                if uri:
                    overlays[key] = uri
                    break
    return overlays


def _discover_reel(screen: str, ui_dir: str) -> dict[str, Any]:
    """Discover reel MP4, GIF, reel strip PNG, and motion strip PNG in build/ui/reels/."""
    reels_dir = os.path.join(ui_dir, "reels")
    reel: dict[str, Any] = {"available": False}

    mp4_path = os.path.join(reels_dir, f"{screen}.mp4")
    if os.path.isfile(mp4_path):
        uri = _file_to_data_uri(mp4_path, "video/mp4")
        if uri:
            reel["mp4"] = uri
            reel["mp4Path"] = mp4_path.replace("\\", "/")
            reel["available"] = True

    gif_path = os.path.join(reels_dir, f"{screen}.gif")
    if os.path.isfile(gif_path):
        uri = _file_to_data_uri(gif_path, "image/gif")
        if uri:
            reel["gif"] = uri
            reel["gifPath"] = gif_path.replace("\\", "/")
            reel["available"] = True

    for key, p, cols, rows in (
        ("strip", os.path.join(reels_dir, f"{screen}.reel.png"), 4, 2),
        ("motionStrip", os.path.join(ui_dir, f"{screen}.motion.png"), 3, 2),
    ):
        if os.path.isfile(p):
            try:
                with Image.open(p) as im:
                    w, h = im.size
                uri = _file_to_data_uri(p, "image/png")
                if uri:
                    reel[key] = {
                        "uri": uri,
                        "path": p.replace("\\", "/"),
                        "width": w,
                        "height": h,
                        "cols": cols,
                        "rows": rows,
                        "frames": cols * rows,
                    }
                    reel["available"] = True
            except OSError:
                pass
    return reel


def _discover_foley(identity: str | None, screen: str, ui_dir: str) -> list[dict[str, Any]]:
    """Discover WAV foley pads in build/ui/sounds/<identity>/."""
    search_dirs = []
    if identity:
        search_dirs.append(os.path.join(ui_dir, "sounds", identity))
        search_dirs.append(os.path.join("build", "ui", "sounds", identity))
    search_dirs.append(os.path.join(ui_dir, "sounds", screen))

    found_dir = None
    for d in search_dirs:
        if os.path.isdir(d) and any(fn.lower().endswith(".wav") for fn in os.listdir(d)):
            found_dir = d
            break
    if not found_dir:
        return []

    wavs: dict[str, str] = {}
    for fn in sorted(os.listdir(found_dir)):
        if fn.lower().endswith(".wav"):
            ev = os.path.splitext(fn)[0]
            uri = _file_to_data_uri(os.path.join(found_dir, fn), "audio/wav")
            if uri:
                wavs[ev] = uri

    ordered = [ev for ev in FOLEY_ORDER if ev in wavs] + sorted(ev for ev in wavs if ev not in FOLEY_ORDER)
    return [{"event": ev, "uri": wavs[ev]} for ev in ordered]


def _safe_json_for_script(obj: Any) -> str:
    return json.dumps(obj, ensure_ascii=False).replace("</", "<\\/")


def _render_html(payload: dict[str, Any]) -> str:
    screen = str(payload["screen"])
    title = html.escape(f"{screen} — Parallax UI v10 Artboard")
    data_js = _safe_json_for_script(payload)

    return f"""<!doctype html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>{title}</title>
<style>
:root {{
  --bg: #0c0d11;
  --panel: #14161d;
  --panel2: #1b1e27;
  --border: #2a2f3d;
  --text: #e9ecf4;
  --muted: #8c95ab;
  --accent: #e8b85b;
  --cyan: #48d5e8;
  --danger: #f25f5c;
  --ok: #52d18c;
  --mono: ui-monospace, SFMono-Regular, Menlo, Consolas, monospace;
}}
* {{ box-sizing: border-box; }}
html, body {{
  margin: 0; padding: 0; height: 100%;
  background: var(--bg); color: var(--text);
  font: 13px/1.45 -apple-system, BlinkMacSystemFont, "Segoe UI", Roboto, sans-serif;
}}
.app {{
  display: grid;
  grid-template-rows: 52px 1fr;
  grid-template-columns: 1fr 340px;
  height: 100vh;
  overflow: hidden;
}}
header.topbar {{
  grid-column: 1 / -1;
  display: flex; align-items: center; gap: 10px;
  padding: 0 14px;
  background: var(--panel);
  border-bottom: 1px solid var(--border);
  overflow-x: auto;
}}
.brand {{
  font-weight: 700; letter-spacing: 0.04em; color: var(--accent);
  white-space: nowrap; margin-right: 6px;
}}
.brand span {{ color: var(--text); font-weight: 600; }}
.group {{
  display: inline-flex; align-items: center; gap: 4px;
  padding: 3px; background: var(--bg); border: 1px solid var(--border); border-radius: 7px;
}}
.group-label {{
  font-size: 10px; text-transform: uppercase; letter-spacing: 0.06em;
  color: var(--muted); padding: 0 6px;
}}
button.btn {{
  background: transparent; color: var(--text); border: 1px solid transparent;
  border-radius: 5px; padding: 5px 9px; font: 12px/1.1 inherit; cursor: pointer;
  white-space: nowrap; transition: background 0.12s, border-color 0.12s, color 0.12s;
}}
button.btn:hover {{ background: var(--panel2); }}
button.btn.active {{ background: var(--accent); color: #111; font-weight: 600; }}
button.btn.cyan.active {{ background: var(--cyan); color: #091318; }}
button.btn.danger.active {{ background: var(--danger); color: #fff; }}
button.btn:disabled {{ opacity: 0.38; cursor: not-allowed; }}

.stage-wrap {{
  position: relative; overflow: auto;
  display: flex; flex-direction: column; align-items: center; justify-content: flex-start;
  padding: 28px 24px 32px;
  background:
    radial-gradient(circle at 20% 0%, rgba(232,184,91,0.06), transparent 45%),
    repeating-conic-gradient(#12141a 0% 25%, #0f1116 0% 50%) 50% / 24px 24px;
}}
.stage-shell {{
  position: relative; display: inline-block;
  padding-top: 22px; padding-left: 34px;
}}
.ruler-top, .ruler-left {{
  position: absolute; pointer-events: none; display: none;
  background: rgba(12,13,17,0.92); color: var(--muted); font: 10px var(--mono);
  border-color: var(--border);
}}
.ruler-on .ruler-top, .ruler-on .ruler-left {{ display: block; }}
.ruler-top {{ top: 0; left: 34px; right: 0; height: 22px; border-bottom: 1px solid var(--border); }}
.ruler-left {{ top: 22px; left: 0; bottom: 0; width: 34px; border-right: 1px solid var(--border); }}
.stage {{
  position: relative;
  width: min(100%, 1080px);
  background: #06070a;
  border: 1px solid var(--border);
  box-shadow: 0 18px 60px rgba(0,0,0,0.65);
  overflow: hidden;
  user-select: none;
}}
.stage img.preview-img {{
  display: block; width: 100%; height: auto; pointer-events: none;
}}
.stage.cvd-protanopia .cvd-target {{ filter: url(#cvd-protanopia); }}
.stage.cvd-deuteranopia .cvd-target {{ filter: url(#cvd-deuteranopia); }}
.stage.cvd-tritanopia .cvd-target {{ filter: url(#cvd-tritanopia); }}

.overlay-layer {{
  position: absolute; inset: 0; pointer-events: none;
}}
.overlay-img {{
  position: absolute; inset: 0; width: 100%; height: 100%;
  object-fit: contain; pointer-events: none; display: none; mix-blend-mode: screen;
}}
.overlay-img.show {{ display: block; }}

.topbar-safezone {{
  position: absolute; left: 0; top: 0;
  border: 2px dashed var(--danger);
  background: rgba(242, 95, 92, 0.22);
  color: #ffd7d6; font: 600 10px var(--mono);
  padding: 2px 5px; display: none; pointer-events: none;
  z-index: 20;
}}
.topbar-safezone.show {{ display: block; }}

.safe-inset-layer {{
  position: absolute; inset: 0; display: none; pointer-events: none; z-index: 18;
}}
.safe-inset-layer.show {{ display: block; }}
.safe-guide {{
  position: absolute; border: 1px dashed rgba(72, 213, 232, 0.85);
  background: rgba(72, 213, 232, 0.05);
}}
.safe-guide-screen {{
  position: absolute; left: 5%; top: 5%; width: 90%; height: 90%;
  border: 1px dashed rgba(232, 184, 91, 0.55);
}}
.safe-guide-action {{
  position: absolute; left: 2.5%; top: 2.5%; width: 95%; height: 95%;
  border: 1px dotted rgba(72, 213, 232, 0.45);
}}

.hotspot-layer {{
  position: absolute; inset: 0; z-index: 15;
}}
.hotspot {{
  position: absolute;
  border: 1px solid rgba(232, 184, 91, 0.0);
  cursor: pointer;
  transition: transform 0.12s ease, box-shadow 0.12s ease, border-color 0.12s ease, filter 0.12s ease, opacity 0.12s ease;
}}
.hotspots-outline .hotspot {{ border-color: rgba(232, 184, 91, 0.5); background: rgba(232, 184, 91, 0.06); }}
.hotspot:hover {{ border-color: var(--accent); background: rgba(232, 184, 91, 0.14); z-index: 30; }}
.hotspot.active-node {{ border: 2px solid var(--cyan); box-shadow: 0 0 0 2px rgba(72,213,232,0.28); z-index: 35; }}
.hotspot.sim-hover {{ transform: scale(1.025); box-shadow: 0 0 14px rgba(232,184,91,0.45); border-color: var(--accent); }}
.hotspot.sim-press {{ transform: scale(0.965); filter: brightness(0.86); border-color: #fff; }}
.hotspot.sim-selected {{ border: 2px solid var(--accent); box-shadow: 0 0 16px rgba(232,184,91,0.55); }}
.hotspot.sim-disabled {{ opacity: 0.42; filter: grayscale(0.85); }}
.hotspot img.state-patch {{
  position: absolute; inset: 0; width: 100%; height: 100%; object-fit: fill; pointer-events: none;
  display: none;
}}
.hotspot.has-patch img.state-patch {{ display: block; }}
.hotspot .tag {{
  position: absolute; left: 0; top: -18px;
  background: rgba(12,13,17,0.92); color: var(--accent);
  border: 1px solid var(--border); border-radius: 3px;
  font: 10px var(--mono); padding: 1px 4px; white-space: nowrap;
  display: none; pointer-events: none;
}}
.hotspot:hover .tag, .hotspot.active-node .tag {{ display: block; }}

.crosshair-x, .crosshair-y {{
  position: absolute; pointer-events: none; display: none; z-index: 40;
  background: rgba(72, 213, 232, 0.65);
}}
.crosshair-x {{ left: 0; right: 0; height: 1px; }}
.crosshair-y {{ top: 0; bottom: 0; width: 1px; }}
.ruler-on .crosshair-x, .ruler-on .crosshair-y {{ display: block; }}
.measure-box {{
  position: absolute; pointer-events: none; display: none; z-index: 41;
  border: 1px solid var(--cyan); background: rgba(72,213,232,0.12);
}}
.coord-hud {{
  margin-top: 10px; padding: 6px 12px;
  background: var(--panel); border: 1px solid var(--border); border-radius: 7px;
  font: 11px var(--mono); color: var(--muted);
  display: flex; gap: 16px; flex-wrap: wrap; justify-content: center;
}}
.coord-hud strong {{ color: var(--text); }}

aside.sidebar {{
  background: var(--panel); border-left: 1px solid var(--border);
  overflow-y: auto; padding: 12px;
  display: flex; flex-direction: column; gap: 12px;
}}
.card {{
  background: var(--panel2); border: 1px solid var(--border); border-radius: 8px;
  padding: 10px 12px;
}}
.card h3 {{
  margin: 0 0 8px; font-size: 11px; text-transform: uppercase; letter-spacing: 0.07em;
  color: var(--accent); display: flex; justify-content: space-between; align-items: center;
}}
.kv {{ display: grid; grid-template-columns: 96px 1fr; gap: 4px 8px; font-size: 12px; }}
.kv .k {{ color: var(--muted); }}
.kv .v {{ font-family: var(--mono); word-break: break-all; }}
.state-row {{ display: flex; gap: 4px; flex-wrap: wrap; }}
.foley-grid {{ display: grid; grid-template-columns: repeat(3, 1fr); gap: 6px; }}
.pad {{
  background: var(--bg); border: 1px solid var(--border); color: var(--text);
  border-radius: 6px; padding: 8px 4px; text-align: center; cursor: pointer;
  font: 600 11px var(--mono); transition: transform 0.08s, border-color 0.12s, background 0.12s;
}}
.pad:hover {{ border-color: var(--accent); }}
.pad.playing {{ background: var(--accent); color: #111; transform: scale(0.95); }}

/* Reel Player */
.reel-box video, .reel-box img {{
  width: 100%; border-radius: 6px; border: 1px solid var(--border); background: #000;
}}
.reel-controls {{
  display: flex; align-items: center; gap: 6px; margin-top: 6px;
}}
.reel-controls input[type="range"] {{ flex: 1; accent-color: var(--accent); }}
.strip-viewport {{
  width: 100%; aspect-ratio: 16/9; overflow: hidden; border-radius: 6px;
  border: 1px solid var(--border); background: #000; position: relative;
}}
.strip-viewport canvas {{ width: 100%; height: 100%; display: block; }}

/* Interactive Archetype Lab Widgets */
.lab-slider-wrap {{ margin-bottom: 10px; }}
.lab-slider-wrap input[type="range"] {{ width: 100%; accent-color: var(--cyan); }}
.radial-wrap {{ display: flex; justify-content: center; margin: 6px 0 10px; }}
.radial-svg {{ width: 170px; height: 170px; overflow: visible; }}
.radial-wedge {{
  fill: #202532; stroke: #3a4256; stroke-width: 1.5; cursor: pointer;
  transition: transform 0.14s ease, fill 0.14s ease;
  transform-origin: 85px 85px;
}}
.radial-wedge:hover {{ fill: #2f374b; transform: scale(1.05); }}
.radial-wedge.picked {{ fill: var(--accent); stroke: #fff4d2; transform: scale(1.07); }}
.radial-label {{ pointer-events: none; font: 700 9px var(--mono); fill: #e9ecf4; text-anchor: middle; }}
.radial-wedge.picked + .radial-label {{ fill: #111; }}

.foil-scene {{ perspective: 520px; display: flex; justify-content: center; padding: 6px 0; }}
.foil-card {{
  position: relative; width: 210px; height: 120px; border-radius: 10px;
  background: linear-gradient(135deg, #242938, #141720);
  border: 1px solid #49536e;
  box-shadow: 0 12px 28px rgba(0,0,0,0.5);
  transform-style: preserve-3d;
  transition: transform 0.08s ease-out;
  overflow: hidden; cursor: grab;
  padding: 12px; display: flex; flex-direction: column; justify-content: space-between;
}}
.foil-sheen {{
  position: absolute; inset: -40%; pointer-events: none; opacity: 0.45;
  background: linear-gradient(115deg, transparent 20%, rgba(102,240,255,0.55) 42%, rgba(255,102,217,0.55) 52%, rgba(255,228,132,0.6) 62%, transparent 80%);
  mix-blend-mode: color-dodge;
  transform: translateX(0px);
}}
.foil-title {{ font-weight: 700; color: var(--accent); position: relative; z-index: 2; }}
.foil-sub {{ font: 11px var(--mono); color: var(--muted); position: relative; z-index: 2; }}
</style>
</head>
<body>
<!-- Inline SVG CVD Color-Matrix Filter Definitions (Machado et al. 2009) -->
<svg width="0" height="0" style="position:absolute" aria-hidden="true">
  <defs>
    <filter id="cvd-protanopia"><feColorMatrix type="matrix" values="{CVD_SVG_MATRICES['protanopia']}"/></filter>
    <filter id="cvd-deuteranopia"><feColorMatrix type="matrix" values="{CVD_SVG_MATRICES['deuteranopia']}"/></filter>
    <filter id="cvd-tritanopia"><feColorMatrix type="matrix" values="{CVD_SVG_MATRICES['tritanopia']}"/></filter>
  </defs>
</svg>

<div class="app">
  <header class="topbar">
    <div class="brand">PARALLAX ARTBOARD <span>/ {html.escape(screen)}</span></div>

    <div class="group" id="vp-group">
      <span class="group-label">Viewport</span>
      <button class="btn active" data-vp="desktop">Desktop 1920x1080</button>
      <button class="btn" data-vp="tablet">Tablet 1024x768</button>
      <button class="btn" data-vp="phone">Phone 844x390</button>
    </div>

    <div class="group" id="cvd-group">
      <span class="group-label">CVD</span>
      <button class="btn active" data-cvd="normal">Normal</button>
      <button class="btn" data-cvd="protanopia">Protanopia</button>
      <button class="btn" data-cvd="deuteranopia">Deuteranopia</button>
      <button class="btn" data-cvd="tritanopia">Tritanopia</button>
    </div>

    <div class="group">
      <span class="group-label">Diagnostics</span>
      <button class="btn danger" id="btn-topbar" title="Roblox Top-Left 260x58 Safe-Zone">TopBar 260x58</button>
      <button class="btn cyan" id="btn-safeinset" title="safe_inset Border-Clip Guides">safe_inset</button>
      <button class="btn cyan" id="btn-hotspots" title="Show Interactive Hotspot Outlines">Hotspots</button>
      <button class="btn cyan" id="btn-ruler" title="Pixel Coordinate Inspector & Drag Ruler">Ruler</button>
      <button class="btn" id="btn-diffmap" title="Toggle Coherence Diffmap Overlay">Diffmap</button>
      <button class="btn" id="btn-saliency" title="Toggle Saliency Heatmap Overlay">Saliency</button>
    </div>
  </header>

  <main class="stage-wrap">
    <div class="stage-shell" id="stage-shell">
      <canvas class="ruler-top" id="ruler-top"></canvas>
      <canvas class="ruler-left" id="ruler-left"></canvas>
      <div class="stage" id="stage">
        <div class="cvd-target" id="cvd-target">
          <img class="preview-img" id="preview-img" alt="Screen Preview">
          <img class="overlay-img" id="overlay-diffmap" alt="Diffmap Overlay">
          <img class="overlay-img" id="overlay-saliency" alt="Saliency Overlay">
        </div>
        <div class="topbar-safezone" id="topbar-safezone">Roblox TopBar 260x58</div>
        <div class="safe-inset-layer" id="safe-inset-layer"></div>
        <div class="hotspot-layer" id="hotspot-layer"></div>
        <div class="crosshair-x" id="ch-x"></div>
        <div class="crosshair-y" id="ch-y"></div>
        <div class="measure-box" id="measure-box"></div>
      </div>
    </div>
    <div class="coord-hud" id="coord-hud">
      <span>Viewport: <strong id="hud-vp">1920 x 1080</strong></span>
      <span>Cursor: <strong id="hud-xy">0, 0 px</strong></span>
      <span>Measure: <strong id="hud-dist">drag on stage when Ruler is on</strong></span>
      <span>Overlay Opacity: <input type="range" id="overlay-alpha" min="10" max="100" value="65" style="width:76px;vertical-align:middle"></span>
    </div>
  </main>

  <aside class="sidebar">
    <section class="card">
      <h3>Interactive State Preview <span id="node-count" style="color:var(--muted)">0 nodes</span></h3>
      <div class="state-row" id="state-buttons">
        <button class="btn active" data-state="idle">Idle</button>
        <button class="btn" data-state="hover">Hover</button>
        <button class="btn" data-state="press">Press</button>
        <button class="btn" data-state="selected">Selected</button>
        <button class="btn" data-state="disabled">Disabled</button>
      </div>
      <div class="kv" id="inspector-kv" style="margin-top:8px">
        <div class="k">Node</div><div class="v" id="ins-path">(click any hotspot)</div>
        <div class="k">Class</div><div class="v" id="ins-class">—</div>
        <div class="k">Box (px)</div><div class="v" id="ins-box">—</div>
        <div class="k">States</div><div class="v" id="ins-states">—</div>
        <div class="k">Art / Text</div><div class="v" id="ins-art">—</div>
      </div>
    </section>

    <section class="card">
      <h3>Interactive Widget Lab</h3>
      <div class="lab-slider-wrap">
        <div style="display:flex;justify-content:space-between;font-size:11px;color:var(--muted)">
          <span>Slider / Fill Control</span><strong id="lab-slider-val" style="color:var(--cyan)">72%</strong>
        </div>
        <input type="range" id="lab-slider" min="0" max="100" value="72">
      </div>
      <div class="radial-wrap">
        <svg class="radial-svg" id="lab-radial" viewBox="0 0 170 170"></svg>
      </div>
      <div class="foil-scene">
        <div class="foil-card" id="lab-foil-card">
          <div class="foil-sheen" id="lab-foil-sheen"></div>
          <div class="foil-title">Parallax Foil Card</div>
          <div class="foil-sub" id="lab-foil-readout">Tilt: 0.0°, 0.0°</div>
        </div>
      </div>
    </section>

    <section class="card" id="reel-card">
      <h3>Reel Player &amp; Timeline</h3>
      <div class="reel-box" id="reel-box">
        <div style="color:var(--muted);font-size:12px">No reel found in build/ui/reels/ yet.</div>
      </div>
    </section>

    <section class="card" id="foley-card">
      <h3>UI Foley Sound Pads <label style="font-size:10px;color:var(--muted);text-transform:none"><input type="checkbox" id="chk-hotspot-sfx" checked> Hotspot SFX</label></h3>
      <div class="foley-grid" id="foley-grid">
        <div style="grid-column:1/-1;color:var(--muted);font-size:12px">No foley WAVs found in build/ui/sounds/.</div>
      </div>
    </section>
  </aside>
</div>

<script>
const ARTBOARD = {data_js};

let currentVp = ARTBOARD.defaultViewport || 'desktop';
let currentState = 'idle';
let selectedPath = null;
let rulerOn = false;
let dragStart = null;
const foleyMap = {{}};

const stage = document.getElementById('stage');
const stageShell = document.getElementById('stage-shell');
const previewImg = document.getElementById('preview-img');
const hotspotLayer = document.getElementById('hotspot-layer');
const topbarBox = document.getElementById('topbar-safezone');
const safeInsetLayer = document.getElementById('safe-inset-layer');
const diffmapImg = document.getElementById('overlay-diffmap');
const saliencyImg = document.getElementById('overlay-saliency');

function playFoley(ev) {{
  const uri = foleyMap[ev];
  if (!uri) return;
  try {{
    const a = new Audio(uri);
    a.volume = 0.85;
    a.play().catch(() => {{}});
    const btn = document.querySelector(`.pad[data-ev="${{ev}}"]`);
    if (btn) {{
      btn.classList.add('playing');
      setTimeout(() => btn.classList.remove('playing'), 160);
    }}
  }} catch (e) {{}}
}}

function drawRulers() {{
  const vp = ARTBOARD.viewports[currentVp];
  if (!vp) return;
  const rect = stage.getBoundingClientRect();
  const topC = document.getElementById('ruler-top');
  const leftC = document.getElementById('ruler-left');
  topC.width = Math.max(1, Math.round(rect.width));
  topC.height = 22;
  leftC.width = 34;
  leftC.height = Math.max(1, Math.round(rect.height));

  const tctx = topC.getContext('2d');
  tctx.clearRect(0, 0, topC.width, topC.height);
  tctx.strokeStyle = '#556078'; tctx.fillStyle = '#8c95ab'; tctx.font = '9px monospace';
  const stepX = vp.width > 1200 ? 200 : 100;
  for (let x = 0; x <= vp.width; x += stepX) {{
    const px = (x / vp.width) * topC.width;
    tctx.beginPath(); tctx.moveTo(px, 12); tctx.lineTo(px, 22); tctx.stroke();
    tctx.fillText(String(x), px + 2, 10);
  }}

  const lctx = leftC.getContext('2d');
  lctx.clearRect(0, 0, leftC.width, leftC.height);
  lctx.strokeStyle = '#556078'; lctx.fillStyle = '#8c95ab'; lctx.font = '9px monospace';
  const stepY = vp.height > 700 ? 150 : 100;
  for (let y = 0; y <= vp.height; y += stepY) {{
    const py = (y / vp.height) * leftC.height;
    lctx.beginPath(); lctx.moveTo(24, py); lctx.lineTo(34, py); lctx.stroke();
    lctx.fillText(String(y), 2, py + 9);
  }}
}}

function updateInspector(path) {{
  selectedPath = path;
  const vp = ARTBOARD.viewports[currentVp];
  const node = ARTBOARD.nodes[path] || {{}};
  const box = (vp && vp.boxes && vp.boxes[path]) || null;
  document.getElementById('ins-path').textContent = path || '—';
  document.getElementById('ins-class').textContent = node.className || '—';
  document.getElementById('ins-box').textContent = box ? `${{Math.round(box[0])}}, ${{Math.round(box[1])}} (${{Math.round(box[2])}}x${{Math.round(box[3])}})` : '—';
  document.getElementById('ins-states').textContent = (node.states && node.states.length) ? node.states.join(', ') : 'idle only';
  document.getElementById('ins-art').textContent = node.art || node.text || '—';
  document.querySelectorAll('.hotspot').forEach(el => {{
    el.classList.toggle('active-node', el.dataset.path === path);
  }});
  applyStateClasses();
}}

function applyStateClasses() {{
  document.querySelectorAll('.hotspot').forEach(el => {{
    const pth = el.dataset.path;
    const isTarget = !selectedPath || selectedPath === pth;
    el.classList.remove('sim-hover', 'sim-press', 'sim-selected', 'sim-disabled', 'has-patch');
    const patchImg = el.querySelector('img.state-patch');
    if (patchImg) patchImg.removeAttribute('src');
    if (currentState !== 'idle' && isTarget) {{
      const patches = (ARTBOARD.statePatches && ARTBOARD.statePatches[pth]) || {{}};
      if (currentVp === 'desktop' && patches[currentState] && patchImg) {{
        patchImg.src = patches[currentState];
        el.classList.add('has-patch');
      }}
      el.classList.add('sim-' + currentState);
    }}
  }});
}}

function renderViewport(vpKey) {{
  const vp = ARTBOARD.viewports[vpKey];
  if (!vp) return;
  currentVp = vpKey;
  previewImg.src = vp.image;
  document.getElementById('hud-vp').textContent = `${{vp.width}} x ${{vp.height}}`;

  // Update Roblox 260x58 safe zone proportionally to viewport
  topbarBox.style.width = ((260 / vp.width) * 100).toFixed(3) + '%';
  topbarBox.style.height = ((58 / vp.height) * 100).toFixed(3) + '%';

  // Render safe_inset border-clip guides
  safeInsetLayer.innerHTML = '<div class="safe-guide-action"></div><div class="safe-guide-screen"></div>';
  const boxes = vp.boxes || {{}};
  Object.entries(boxes).forEach(([pth, b]) => {{
    const info = ARTBOARD.nodes[pth];
    if (!info || !info.safeInset) return;
    const ins = Array.isArray(info.safeInset) ? info.safeInset : [8, 8, 8, 8];
    const [l, t, r, bt] = ins.length === 4 ? ins : [ins[0] || 8, ins[0] || 8, ins[0] || 8, ins[0] || 8];
    const g = document.createElement('div');
    g.className = 'safe-guide';
    g.style.left = (((b[0] + l) / vp.width) * 100) + '%';
    g.style.top = (((b[1] + t) / vp.height) * 100) + '%';
    g.style.width = (Math.max(1, b[2] - l - r) / vp.width * 100) + '%';
    g.style.height = (Math.max(1, b[3] - t - bt) / vp.height * 100) + '%';
    safeInsetLayer.appendChild(g);
  }});

  // Render clickable hotspots
  hotspotLayer.innerHTML = '';
  const entries = Object.entries(boxes).filter(([_, b]) => b[2] > 2 && b[3] > 2);
  // Put smaller/interactive nodes later in DOM so they are easier to click
  entries.sort((a, b) => (b[1][2] * b[1][3]) - (a[1][2] * a[1][3]));
  document.getElementById('node-count').textContent = `${{entries.length}} boxes`;

  entries.forEach(([pth, b]) => {{
    const info = ARTBOARD.nodes[pth] || {{}};
    const el = document.createElement('div');
    el.className = 'hotspot';
    el.dataset.path = pth;
    el.style.left = ((b[0] / vp.width) * 100) + '%';
    el.style.top = ((b[1] / vp.height) * 100) + '%';
    el.style.width = ((b[2] / vp.width) * 100) + '%';
    el.style.height = ((b[3] / vp.height) * 100) + '%';
    const patch = document.createElement('img');
    patch.className = 'state-patch';
    el.appendChild(patch);
    const tag = document.createElement('span');
    tag.className = 'tag';
    tag.textContent = info.name || pth.split('.').pop();
    el.appendChild(tag);

    el.addEventListener('mouseenter', () => {{
      if (info.interactive && document.getElementById('chk-hotspot-sfx').checked) playFoley('hover');
    }});
    el.addEventListener('mousedown', () => {{
      if (info.interactive && document.getElementById('chk-hotspot-sfx').checked) playFoley('press');
    }});
    el.addEventListener('click', (e) => {{
      e.stopPropagation();
      updateInspector(pth);
      if (info.interactive && document.getElementById('chk-hotspot-sfx').checked) playFoley('confirm');
    }});
    hotspotLayer.appendChild(el);
  }});

  document.querySelectorAll('#vp-group button').forEach(b => {{
    b.classList.toggle('active', b.dataset.vp === vpKey);
    b.disabled = !ARTBOARD.viewports[b.dataset.vp];
  }});
  previewImg.onload = drawRulers;
  applyStateClasses();
  setTimeout(drawRulers, 30);
}}

// Viewport buttons
document.querySelectorAll('#vp-group button').forEach(btn => {{
  btn.addEventListener('click', () => renderViewport(btn.dataset.vp));
}});

// CVD filter buttons
document.querySelectorAll('#cvd-group button').forEach(btn => {{
  btn.addEventListener('click', () => {{
    const mode = btn.dataset.cvd;
    stage.classList.remove('cvd-protanopia', 'cvd-deuteranopia', 'cvd-tritanopia');
    if (mode !== 'normal') stage.classList.add('cvd-' + mode);
    document.querySelectorAll('#cvd-group button').forEach(b => b.classList.toggle('active', b === btn));
  }});
}});

// State buttons
document.querySelectorAll('#state-buttons button').forEach(btn => {{
  btn.addEventListener('click', () => {{
    currentState = btn.dataset.state;
    document.querySelectorAll('#state-buttons button').forEach(b => b.classList.toggle('active', b === btn));
    applyStateClasses();
  }});
}});

// Diagnostic toggles
document.getElementById('btn-topbar').addEventListener('click', function() {{
  this.classList.toggle('active');
  topbarBox.classList.toggle('show', this.classList.contains('active'));
}});
document.getElementById('btn-safeinset').addEventListener('click', function() {{
  this.classList.toggle('active');
  safeInsetLayer.classList.toggle('show', this.classList.contains('active'));
}});
document.getElementById('btn-hotspots').addEventListener('click', function() {{
  this.classList.toggle('active');
  stage.classList.toggle('hotspots-outline', this.classList.contains('active'));
}});
document.getElementById('btn-ruler').addEventListener('click', function() {{
  rulerOn = !rulerOn;
  this.classList.toggle('active', rulerOn);
  stageShell.classList.toggle('ruler-on', rulerOn);
  drawRulers();
}});

// Diffmap & Saliency overlays
const btnDiff = document.getElementById('btn-diffmap');
const btnSal = document.getElementById('btn-saliency');
if (ARTBOARD.overlays && ARTBOARD.overlays.diffmap) {{
  diffmapImg.src = ARTBOARD.overlays.diffmap;
  btnDiff.addEventListener('click', () => {{
    btnDiff.classList.toggle('active');
    diffmapImg.classList.toggle('show', btnDiff.classList.contains('active'));
  }});
}} else {{
  btnDiff.disabled = true;
}}
if (ARTBOARD.overlays && ARTBOARD.overlays.saliency) {{
  saliencyImg.src = ARTBOARD.overlays.saliency;
  btnSal.addEventListener('click', () => {{
    btnSal.classList.toggle('active');
    saliencyImg.classList.toggle('show', btnSal.classList.contains('active'));
  }});
}} else {{
  btnSal.disabled = true;
}}
document.getElementById('overlay-alpha').addEventListener('input', function() {{
  const op = Number(this.value) / 100;
  diffmapImg.style.opacity = op;
  saliencyImg.style.opacity = op;
}});
diffmapImg.style.opacity = 0.65;
saliencyImg.style.opacity = 0.65;

// Pixel Coordinate Inspector & Drag Ruler
stage.addEventListener('mousemove', (e) => {{
  const rect = stage.getBoundingClientRect();
  const vp = ARTBOARD.viewports[currentVp];
  if (!vp || rect.width <= 0 || rect.height <= 0) return;
  const rx = Math.max(0, Math.min(rect.width, e.clientX - rect.left));
  const ry = Math.max(0, Math.min(rect.height, e.clientY - rect.top));
  const vx = Math.round((rx / rect.width) * vp.width);
  const vy = Math.round((ry / rect.height) * vp.height);
  document.getElementById('hud-xy').textContent = `${{vx}}, ${{vy}} px`;
  document.getElementById('ch-x').style.top = ry + 'px';
  document.getElementById('ch-y').style.left = rx + 'px';
  if (rulerOn && dragStart) {{
    const mb = document.getElementById('measure-box');
    const x0 = Math.min(dragStart.rx, rx), y0 = Math.min(dragStart.ry, ry);
    mb.style.display = 'block';
    mb.style.left = x0 + 'px'; mb.style.top = y0 + 'px';
    mb.style.width = Math.abs(rx - dragStart.rx) + 'px';
    mb.style.height = Math.abs(ry - dragStart.ry) + 'px';
    const dx = Math.abs(vx - dragStart.vx), dy = Math.abs(vy - dragStart.vy);
    const dist = Math.hypot(dx, dy).toFixed(1);
    document.getElementById('hud-dist').textContent = `${{dx}} x ${{dy}} px (d=${{dist}} px)`;
  }}
}});
stage.addEventListener('mousedown', (e) => {{
  if (!rulerOn) return;
  const rect = stage.getBoundingClientRect();
  const vp = ARTBOARD.viewports[currentVp];
  const rx = e.clientX - rect.left, ry = e.clientY - rect.top;
  dragStart = {{ rx, ry, vx: Math.round((rx / rect.width) * vp.width), vy: Math.round((ry / rect.height) * vp.height) }};
}});
window.addEventListener('mouseup', () => {{ dragStart = null; }});

// Interactive Widget Lab: Slider + Radial Wheel + Parallax Foil Card
document.getElementById('lab-slider').addEventListener('input', function() {{
  document.getElementById('lab-slider-val').textContent = this.value + '%';
  playFoley('tick');
}});

(function initRadial() {{
  const svg = document.getElementById('lab-radial');
  const slices = ['EQUIP', 'RELIC', 'CRAFT', 'MAP', 'CODEX', 'SKILL'];
  const cx = 85, cy = 85, rOut = 74, rIn = 26;
  const step = (Math.PI * 2) / slices.length;
  const centerTxt = document.createElementNS('http://www.w3.org/2000/svg', 'text');
  centerTxt.setAttribute('x', cx); centerTxt.setAttribute('y', cy + 3);
  centerTxt.setAttribute('text-anchor', 'middle');
  centerTxt.setAttribute('fill', '#e8b85b');
  centerTxt.setAttribute('font-size', '10');
  centerTxt.setAttribute('font-family', 'monospace');
  centerTxt.textContent = slices[0];

  slices.forEach((label, i) => {{
    const a0 = i * step - Math.PI / 2;
    const a1 = (i + 1) * step - Math.PI / 2;
    const x0 = cx + rOut * Math.cos(a0), y0 = cy + rOut * Math.sin(a0);
    const x1 = cx + rOut * Math.cos(a1), y1 = cy + rOut * Math.sin(a1);
    const ix1 = cx + rIn * Math.cos(a1), iy1 = cy + rIn * Math.sin(a1);
    const ix0 = cx + rIn * Math.cos(a0), iy0 = cy + rIn * Math.sin(a0);
    const p = document.createElementNS('http://www.w3.org/2000/svg', 'path');
    p.setAttribute('d', `M${{x0}},${{y0}} A${{rOut}},${{rOut}} 0 0 1 ${{x1}},${{y1}} L${{ix1}},${{iy1}} A${{rIn}},${{rIn}} 0 0 0 ${{ix0}},${{iy0}} Z`);
    p.setAttribute('class', 'radial-wedge' + (i === 0 ? ' picked' : ''));
    p.addEventListener('mouseenter', () => playFoley('hover'));
    p.addEventListener('click', () => {{
      svg.querySelectorAll('.radial-wedge').forEach(w => w.classList.remove('picked'));
      p.classList.add('picked');
      centerTxt.textContent = label;
      playFoley('confirm');
    }});
    svg.appendChild(p);
    const mid = (a0 + a1) / 2;
    const t = document.createElementNS('http://www.w3.org/2000/svg', 'text');
    t.setAttribute('x', cx + ((rIn + rOut) / 2) * Math.cos(mid));
    t.setAttribute('y', cy + ((rIn + rOut) / 2) * Math.sin(mid) + 3);
    t.setAttribute('class', 'radial-label');
    t.textContent = label;
    svg.appendChild(t);
  }});
  svg.appendChild(centerTxt);
}})();

(function initFoilCard() {{
  const card = document.getElementById('lab-foil-card');
  const sheen = document.getElementById('lab-foil-sheen');
  const out = document.getElementById('lab-foil-readout');
  card.addEventListener('mousemove', (e) => {{
    const r = card.getBoundingClientRect();
    const nx = ((e.clientX - r.left) / r.width) * 2 - 1;
    const ny = ((e.clientY - r.top) / r.height) * 2 - 1;
    const ry = (nx * 16).toFixed(1);
    const rx = (-ny * 14).toFixed(1);
    card.style.transform = `rotateX(${{rx}}deg) rotateY(${{ry}}deg) scale(1.03)`;
    sheen.style.transform = `translateX(${{(nx * 46).toFixed(1)}}px) translateY(${{(ny * 18).toFixed(1)}}px)`;
    out.textContent = `Tilt: ${{rx}}°, ${{ry}}°`;
  }});
  card.addEventListener('mouseleave', () => {{
    card.style.transform = 'rotateX(0deg) rotateY(0deg)';
    sheen.style.transform = 'translateX(0px)';
    out.textContent = 'Tilt: 0.0°, 0.0°';
  }});
}})();

// Embedded Reel Player / Timeline Scrubber
(function initReel() {{
  const box = document.getElementById('reel-box');
  const reel = ARTBOARD.reel || {{}};
  if (!reel.available) return;
  box.innerHTML = '';
  if (reel.mp4) {{
    const vid = document.createElement('video');
    vid.src = reel.mp4; vid.controls = true; vid.loop = true; vid.playsInline = true;
    box.appendChild(vid);
    const ctrls = document.createElement('div'); ctrls.className = 'reel-controls';
    const scrub = document.createElement('input'); scrub.type = 'range'; scrub.min = 0; scrub.max = 1000; scrub.value = 0;
    const rateBtn = document.createElement('button'); rateBtn.className = 'btn'; rateBtn.textContent = '1x';
    const rates = [1, 0.5, 0.25]; let ri = 0;
    rateBtn.onclick = () => {{ ri = (ri + 1) % rates.length; vid.playbackRate = rates[ri]; rateBtn.textContent = rates[ri] + 'x'; }};
    vid.addEventListener('timeupdate', () => {{ if (vid.duration) scrub.value = Math.round((vid.currentTime / vid.duration) * 1000); }});
    scrub.addEventListener('input', () => {{ if (vid.duration) vid.currentTime = (Number(scrub.value) / 1000) * vid.duration; }});
    ctrls.appendChild(scrub); ctrls.appendChild(rateBtn);
    box.appendChild(ctrls);
  }} else if (reel.gif) {{
    const img = document.createElement('img'); img.src = reel.gif; img.alt = 'Gameplay Reel GIF';
    box.appendChild(img);
  }}
  const strip = reel.strip || reel.motionStrip;
  if (strip) {{
    const wrap = document.createElement('div'); wrap.className = 'strip-viewport'; wrap.style.marginTop = '8px';
    const canvas = document.createElement('canvas'); canvas.width = 480; canvas.height = 270;
    wrap.appendChild(canvas); box.appendChild(wrap);
    const ctrls = document.createElement('div'); ctrls.className = 'reel-controls';
    const scrub = document.createElement('input'); scrub.type = 'range'; scrub.min = 0; scrub.max = strip.frames - 1; scrub.value = 0;
    const lab = document.createElement('span'); lab.style.font = '11px monospace'; lab.textContent = `1/${{strip.frames}}`;
    ctrls.appendChild(scrub); ctrls.appendChild(lab); box.appendChild(ctrls);
    const srcImg = new Image();
    srcImg.onload = () => {{
      const drawFrame = (idx) => {{
        const ctx = canvas.getContext('2d');
        const fw = srcImg.width / strip.cols, fh = srcImg.height / strip.rows;
        const c = idx % strip.cols, r = Math.floor(idx / strip.cols);
        ctx.clearRect(0, 0, canvas.width, canvas.height);
        ctx.drawImage(srcImg, c * fw, r * fh, fw, fh, 0, 0, canvas.width, canvas.height);
        lab.textContent = `${{idx + 1}}/${{strip.frames}}`;
      }};
      scrub.addEventListener('input', () => drawFrame(Number(scrub.value)));
      drawFrame(0);
    }};
    srcImg.src = strip.uri;
  }}
}})();

// Foley Sound Test Pads
(function initFoley() {{
  const grid = document.getElementById('foley-grid');
  const pads = ARTBOARD.foley || [];
  if (!pads.length) return;
  grid.innerHTML = '';
  pads.forEach(p => {{
    foleyMap[p.event] = p.uri;
    const btn = document.createElement('button');
    btn.className = 'pad';
    btn.dataset.ev = p.event;
    btn.textContent = p.event;
    btn.addEventListener('click', () => playFoley(p.event));
    grid.appendChild(btn);
  }});
}})();

window.addEventListener('resize', drawRulers);
renderViewport(currentVp);
</script>
</body>
</html>
"""


def build_artboard(
    screen: str,
    specs: str = "assets/ui",
    models: str = "src/ui",
    ui: str = "build/ui",
    out: str = "build/ui/artboard",
    art: str | None = None,
    open_browser: bool = False,
) -> dict[str, Any]:
    """Build a self-contained offline interactive HTML artboard for `<screen>`."""
    t0 = time.time()
    model_path = os.path.join(models, f"{screen}.model.json")
    spec_path = os.path.join(specs, f"{screen}.json")

    model = None
    if os.path.isfile(model_path):
        with open(model_path, encoding="utf-8") as fh:
            model = json.load(fh)

    spec = None
    if os.path.isfile(spec_path):
        with open(spec_path, encoding="utf-8") as fh:
            spec = json.load(fh)

    identity = None
    if isinstance(spec, dict) and spec.get("identity"):
        identity = str(spec["identity"])
    elif isinstance(model, dict):
        identity = _attr_val(model, "Kit_Identity")

    viewports: dict[str, dict[str, Any]] = {}
    catalog = _collect_node_catalog(model)
    state_patches: dict[str, dict[str, str]] = {}

    preview_mod = _load_preview_module() if model is not None else None
    if model is not None and preview_mod is not None:
        preview_mod.ART_DIR = art or os.path.join(ui, "art")
        # Clear caches so fresh temp dirs in tests never collide
        preview_mod._art_cache.clear()
        preview_mod._art_meta_cache.clear()
        for key, label, sw, sh in VIEWPORT_SPECS:
            im, _ = preview_mod.draw_viewport(model, sw, sh, key)
            boxes = {k: [round(float(v), 1) for v in b] for k, b in preview_mod.ALL_BOXES.items()}
            viewports[key] = {
                "label": label,
                "width": sw,
                "height": sh,
                "image": _image_to_data_uri(im.convert("RGB"), max_width=1440),
                "boxes": boxes,
            }
            # Attach safe_inset from art_meta when available
            for pth, info in catalog.items():
                if info.get("art") and not info.get("safeInset"):
                    art_name = str(info["art"])
                    if art_name.startswith("art:"):
                        art_name = art_name[4:]
                    am = preview_mod.art_meta(art_name)
                    if isinstance(am, dict) and am.get("safe_inset"):
                        info["safeInset"] = am["safe_inset"]
        if "desktop" in viewports:
            state_patches = _render_state_patches(preview_mod, model, viewports["desktop"]["boxes"], catalog)

    # Fallback: use pre-rendered PNGs from build/ui if no model was available
    if not viewports:
        saved_boxes: dict[str, list[float]] = {}
        boxes_path = os.path.join(ui, f"{screen}.boxes.json")
        if os.path.isfile(boxes_path):
            try:
                with open(boxes_path, encoding="utf-8") as fh:
                    saved_boxes = json.load(fh).get("boxes") or {}
            except (OSError, ValueError):
                saved_boxes = {}

        fallback_map = {
            "desktop": [os.path.join(ui, f"{screen}.desktop.png"), os.path.join(ui, f"{screen}.png")],
            "tablet": [os.path.join(ui, f"{screen}.tablet.png"), os.path.join(ui, f"{screen}.desktop.png"), os.path.join(ui, f"{screen}.png")],
            "phone": [os.path.join(ui, f"{screen}.phone.png"), os.path.join(ui, f"{screen}.desktop.png"), os.path.join(ui, f"{screen}.png")],
        }
        for key, label, sw, sh in VIEWPORT_SPECS:
            for cand in fallback_map[key]:
                if os.path.isfile(cand):
                    uri = _file_to_data_uri(cand, "image/png")
                    if uri:
                        viewports[key] = {
                            "label": label,
                            "width": sw,
                            "height": sh,
                            "image": uri,
                            "boxes": saved_boxes if key == "desktop" else {},
                        }
                        break

    if not viewports:
        raise FileNotFoundError(
            f"artboard: neither compiled model ({model_path}) nor preview PNG ({ui}/{screen}.png) found"
        )

    overlays = _discover_overlays(screen, ui)
    reel = _discover_reel(screen, ui)
    foley = _discover_foley(identity, screen, ui)

    payload = {
        "schema": 1,
        "screen": screen,
        "identity": identity,
        "defaultViewport": "desktop" if "desktop" in viewports else next(iter(viewports)),
        "topbar": list(TOPBAR_SAFE_ZONE),
        "viewports": viewports,
        "nodes": catalog,
        "statePatches": state_patches,
        "overlays": overlays,
        "reel": reel,
        "foley": foley,
        "made": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
    }

    os.makedirs(out, exist_ok=True)
    out_html = os.path.join(out, f"{screen}.html")
    html_text = _render_html(payload)
    with open(out_html, "w", encoding="utf-8", newline="\n") as fh:
        fh.write(html_text)

    if open_browser:
        abs_url = "file:///" + os.path.abspath(out_html).replace("\\", "/")
        try:
            webbrowser.open(abs_url)
        except Exception:  # noqa: BLE001
            pass

    desk_boxes = viewports.get("desktop", {}).get("boxes") or {}
    return {
        "screen": screen,
        "identity": identity,
        "html": out_html.replace("\\", "/"),
        "viewports": list(viewports.keys()),
        "hotspots": len(desk_boxes),
        "stated_nodes": len(state_patches),
        "overlays": sorted(overlays.keys()),
        "has_reel": bool(reel.get("available")),
        "foley_count": len(foley),
        "seconds": round(time.time() - t0, 3),
    }


def main(argv: list[str] | None = None) -> int:
    try:
        sys.stdout.reconfigure(encoding="utf-8")
    except Exception:  # noqa: BLE001
        pass

    ap = argparse.ArgumentParser(description="Live Interactive HTML/CSS/SVG Review Workbench (Parallax UI v10)")
    ap.add_argument("screen", help="Screen name (e.g. ReliquaryReveal)")
    ap.add_argument("--specs", default="assets/ui", help="Screen specs directory")
    ap.add_argument("--models", default="src/ui", help="Compiled Rojo models directory")
    ap.add_argument("--ui", default="build/ui", help="Build UI directory (previews, reels, diffmaps, sounds)")
    ap.add_argument("--out", default="build/ui/artboard", help="Output directory for <Screen>.html")
    ap.add_argument("--art", default=None, help="Compiled art directory override (defaults to <ui>/art)")
    ap.add_argument("--open", action="store_true", help="Open generated artboard in the default browser")
    a = ap.parse_args(argv)

    try:
        res = build_artboard(
            a.screen,
            specs=a.specs,
            models=a.models,
            ui=a.ui,
            out=a.out,
            art=a.art,
            open_browser=a.open,
        )
    except FileNotFoundError as exc:
        return emit("fail", str(exc), f"compile or preview {a.screen} first")
    except Exception as exc:  # noqa: BLE001
        return emit("fail", f"artboard {a.screen}: {exc}", "check model JSON and build/ui artifacts")

    extras = []
    if res["has_reel"]:
        extras.append("reel embedded")
    if res["foley_count"]:
        extras.append(f"{res['foley_count']} foley pad(s)")
    if res["overlays"]:
        extras.append("overlays: " + ", ".join(res["overlays"]))
    extra_str = (" (" + "; ".join(extras) + ")") if extras else ""
    summary = (
        f"artboard {a.screen}: wrote {res['html']} with {len(res['viewports'])} viewport(s), "
        f"{res['hotspots']} hotspot(s){extra_str}"
    )
    return emit(
        "pass",
        summary,
        f"open {res['html']} in Edge/Chrome to test hover/click states, viewports, CVD filters, ruler, and foley",
        **res,
    )


if __name__ == "__main__":
    raise SystemExit(main())
