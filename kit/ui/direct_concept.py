"""direct_concept.py — Painted North Star Visual Target Generator (Parallax UI v11, Pillar 1).

Turns each creative direction in a brief from a text/wireframe sketch into a real painted AAA key-art
North Star concept frame (`<key>.concept.png`) conditioned on its structural composition skeleton over
`world.png`, and composes a single-image side-by-side comparison contact sheet (`board_cover.png`).

    python kit/ui/direct_concept.py <brief> [<key>...] [--game G] [--engine flux|qwen|sdxl|auto]
                                    [--world <world.png>] [--size 1280x720] [--dry-run] [--upscale]
    (lune run kit ui direct concept <brief> [<key>...])

Engines (all local, offline, cached under ~/.cache/roblox-kit/models or $KIT_MODELS):
  - flux: FLUX.2 Klein 4B (`flux2-klein-4b`) conditioned on `<key>.guide.png`
  - qwen: Qwen-Image-Edit-2511 via `kit/gen/qwen_edit.py` (`qwen-image-edit` + `sd-cpp`)
  - sdxl: SDXL Base 1.0 + ControlNet Depth (`sdxl-base-1.0` + `controlnet-depth-sdxl`)
  - auto: selects the first locally cached engine in order `flux` -> `qwen` -> `sdxl`

Supports `--dry-run` for fast CI/offline validation: builds prompts, renders `<key>.guide.png`
skeletons, writes `<key>.concept.json` metadata sidecars, and composes `board_cover.png` without
loading GPU weights.
"""
from __future__ import annotations

import argparse
import json
import math
import os
import re
import subprocess
import sys
import tempfile
import time
from typing import Any, Dict, List, Optional, Sequence, Tuple

from PIL import Image, ImageDraw, ImageFont

HERE = os.path.dirname(os.path.abspath(__file__))
KIT = os.path.dirname(HERE)
ROOT = os.path.dirname(KIT)
if HERE not in sys.path:
    sys.path.insert(0, HERE)

import direct  # noqa: E402
import paint  # noqa: E402

CONCEPT_ENGINES = ("flux", "qwen", "sdxl")
DEFAULT_SIZE = (1280, 720)

# Human-readable spatial staging descriptions for each v11 composition archetype
ARCHETYPE_STAGING: Dict[str, str] = {
    "hero_stage_left_rail": (
        "monumental borderless center-right hero focal stage with a slim vertical navigation rail "
        "anchored along the left margin and wide atmospheric breathing room"
    ),
    "asymmetric_diagonal_stair": (
        "dynamic diagonal slash stair-stepped typography and interactive focal elements cutting "
        "asymmetrically across vast negative space"
    ),
    "diegetic_workbench": (
        "physical in-world craft table / anvil / apparatus integrated directly into the 3D scene "
        "lighting with tactile diegetic gauges and zero floating UI windows"
    ),
    "floating_atelier": (
        "borderless floating typographic clusters and sculpted emblem accents suspended freely over "
        "a rich atmospheric backdrop with zero outer frame box"
    ),
    "radial_focus_minimal": (
        "single sculpted concentric radial orbital focal mechanism around the centerpiece with "
        "whisper-quiet edge telemetry and expansive open space"
    ),
    "triptych_shutter_reveal": (
        "three asymmetrical tall atmospheric shutter panels revealing the focal hero centerpiece "
        "with crisp vertical rhythm and no boxed dashboard grid"
    ),
    "editorial_split": (
        "high-contrast Swiss editorial asymmetric split: monumental visual hero on one side, "
        "refined typographic hierarchy and negative space on the opposite side"
    ),
    "full_bleed_sanctum": (
        "full-bleed dark-sanctum theatrical centerpiece bathed in dramatic directional rim light "
        "and god-rays, with frameless floating metadata"
    ),
    "diegetic_lens_hud": (
        "optical viewfinder / world-space reticle and subtle curved periphery arcs integrated "
        "through the camera lens with an unobstructed center"
    ),
}


def emit(status: str, summary: str, next_action: str, **extra: Any) -> int:
    print(
        json.dumps(
            {"schema": 1, "status": status, "summary": summary, "next_action": next_action, **extra},
            ensure_ascii=False,
        ),
        flush=True,
    )
    return 0 if status == "pass" else 1


def parse_size(spec: Any) -> Tuple[int, int]:
    """Parse '1280x720', (1280, 720), or single int '1280' into (width, height)."""
    if isinstance(spec, (tuple, list)) and len(spec) == 2:
        return max(256, int(spec[0])), max(256, int(spec[1]))
    s = str(spec or "").strip().lower()
    m = re.fullmatch(r"(\d+)\s*[x×]\s*(\d+)", s)
    if m:
        return max(256, int(m.group(1))), max(256, int(m.group(2)))
    if s.isdigit():
        w = max(256, int(s))
        return w, max(256, int(round(w * 9 / 16)))
    return DEFAULT_SIZE


def _round16(w: int, h: int, max_side: int = 1280) -> Tuple[int, int]:
    scale = min(1.0, max_side / max(w, h, 1))
    rw = max(256, int(round((w * scale) / 16.0)) * 16)
    rh = max(256, int(round((h * scale) / 16.0)) * 16)
    return rw, rh


def resolve_engine(engine: str = "auto", models_dir: Optional[str] = None) -> Tuple[str, bool, List[str], str]:
    """Resolve requested engine ('auto'|'flux'|'qwen'|'sdxl').

    Returns (chosen_engine, cached_ok, missing_models, setup_cmd).
    """
    req = str(engine or "auto").strip().lower()
    if req == "auto":
        last_missing: List[str] = []
        last_cmd = ""
        for cand in CONCEPT_ENGINES:
            ok, missing, setup_cmd = paint.check_engine_cached(cand, mroot=models_dir)
            if ok:
                return cand, True, [], ""
            last_missing, last_cmd = missing, setup_cmd
        return "flux", False, last_missing, last_cmd or "lune run kit vision setup flux2-klein-4b"
    if req not in CONCEPT_ENGINES:
        raise ValueError(f"unsupported concept engine '{engine}'; choose flux, qwen, sdxl, or auto")
    ok, missing, setup_cmd = paint.check_engine_cached(req, mroot=models_dir)
    return req, ok, missing, setup_cmd


def build_concept_prompt(direction: Dict[str, Any], brief: Optional[Dict[str, Any]] = None) -> Dict[str, str]:
    """Build a rich art-directed prompt + negative prompt for a direction's North Star visual target.

    Encodes `world_object`, `composition.archetype`, `focal_zone`, `material`, `palette`, `mood`,
    and `what_is_removed`.
    """
    comp = direction.get("composition") if isinstance(direction.get("composition"), dict) else {}
    axes = direction.get("axes") if isinstance(direction.get("axes"), dict) else {}
    pal = direction.get("palette") if isinstance(direction.get("palette"), dict) else {}
    tv = direction.get("type_voice") if isinstance(direction.get("type_voice"), dict) else {}
    sig = direction.get("signature_moment") if isinstance(direction.get("signature_moment"), dict) else {}
    reading = (brief or {}).get("reading") if isinstance((brief or {}).get("reading"), dict) else {}

    archetype = str(comp.get("archetype") or "").strip()
    staging = ARCHETYPE_STAGING.get(archetype, archetype.replace("_", " "))
    focal_zone = str(comp.get("focal_zone") or "").strip()
    focal_share = comp.get("focal_share")
    breathing = comp.get("breathing_space")
    hierarchy = [str(h).strip() for h in (comp.get("hierarchy") or []) if str(h).strip()]
    removed = str(comp.get("what_is_removed") or "").strip()

    world_object = str(direction.get("world_object") or "").strip()
    big_idea = str(direction.get("big_idea") or "").strip()
    medium = str(direction.get("medium") or "").strip()
    process = str(direction.get("process") or "").strip()
    material = str(axes.get("material") or "").strip()
    space = str(axes.get("space") or "").strip()
    volume = str(axes.get("volume") or "").strip()
    voice = str(axes.get("voice") or "").strip()

    feelings = direction.get("feeling")
    if isinstance(feelings, list):
        mood_bits = [str(f).strip() for f in feelings if str(f).strip()]
    elif isinstance(feelings, str) and feelings.strip():
        mood_bits = [feelings.strip()]
    else:
        mood_bits = []
    if volume:
        mood_bits.append(f"{volume} presence")
    if space:
        mood_bits.append(f"{space} UI integration")
    if reading.get("fantasy"):
        mood_bits.append(str(reading["fantasy"]).strip())

    swatches = [
        f"{k} {v}"
        for k, v in pal.items()
        if k != "why" and direct.hex_rgb(v)
    ]
    pal_why = str(pal.get("why") or "").strip()

    parts: List[str] = [
        "AAA game UI key-art North Star visual target concept frame, 16:9 widescreen, museum-grade art direction",
    ]
    if world_object:
        parts.append(f"core diegetic world object: {world_object}")
    if big_idea:
        parts.append(f"concept: {big_idea}")
    if staging:
        parts.append(f"composition archetype ({archetype or 'bespoke'}): {staging}")
    if focal_zone:
        share_str = f" (~{int(round(float(focal_share) * 100))}% focal visual weight)" if isinstance(focal_share, (int, float)) else ""
        parts.append(f"dominant focal zone: {focal_zone}{share_str}")
    if isinstance(breathing, (int, float)):
        parts.append(f"generous atmospheric breathing room (~{int(round(float(breathing) * 100))}% calm negative space)")
    if hierarchy:
        parts.append("visual reading hierarchy: " + " -> ".join(hierarchy[:4]))
    mat_bits = [m for m in (material, medium, process) if m and not m.startswith("the real physical process")]
    if mat_bits:
        parts.append("tactile material craft: " + ", ".join(mat_bits))
    if swatches:
        p_txt = ", ".join(swatches[:6])
        if pal_why:
            p_txt += f" ({pal_why})"
        parts.append(f"strict harmonized color palette: {p_txt}")
    if mood_bits:
        parts.append("atmosphere and mood: " + ", ".join(mood_bits[:4]))
    if voice:
        parts.append(f"voice: {voice}")
    if tv.get("display"):
        parts.append(f"clean sculptural typographic hierarchy inspired by {tv['display']}")
    if sig.get("name"):
        parts.append(f"captured at signature moment '{sig['name']}'")
    if removed:
        parts.append(f"deliberately omitted for elegance: {removed}")
    parts.append(
        "rich physical shading, cinematic rim lighting, subtle depth of field, razor-sharp figure-ground separation, "
        "strictly follow the structural layout guide, no gibberish text, no watermarks"
    )

    nots = [str(n).strip() for n in (direction.get("not") or []) if str(n).strip()]
    neg_parts = [
        "boxed dashboard grid",
        "multi-box feature dump",
        "equal-sized dark rectangles with thin outlines",
        "programmer wireframe art",
        "cheap Flash SVG clip art",
        "cluttered debug HUD",
        "overlapping text",
        "generic neon sci-fi boxes",
        "blurry",
        "lowres",
        "watermark",
    ]
    if removed:
        neg_parts.append(removed)
    neg_parts.extend(nots[:4])

    return {
        "prompt": ", ".join(p for p in parts if p),
        "negative_prompt": ", ".join(dict.fromkeys(p for p in neg_parts if p)),
    }


def _draw_archetype_skeleton(im: Image.Image, direction: Dict[str, Any]) -> None:
    """Overlay very soft structural framing cues when a direction has a composition archetype."""
    comp = direction.get("composition")
    if not isinstance(comp, dict) or not comp.get("archetype"):
        return
    arch = str(comp.get("archetype")).strip()
    pal = direction.get("palette") or {}
    accent = direct.colour(pal, "accent", "#d9b44a")
    ink = direct.colour(pal, "ink", "#f0f0f0")
    w, h = im.size
    overlay = Image.new("RGBA", (w, h), (0, 0, 0, 0))
    d = ImageDraw.Draw(overlay)

    if arch == "hero_stage_left_rail":
        d.rectangle([int(w * 0.03), int(h * 0.14), int(w * 0.19), int(h * 0.86)], fill=ink + (18,), outline=accent + (90,), width=2)
        d.ellipse([int(w * 0.36), int(h * 0.16), int(w * 0.82), int(h * 0.84)], outline=accent + (110,), width=3)
    elif arch == "asymmetric_diagonal_stair":
        d.line([(int(w * 0.08), int(h * 0.88)), (int(w * 0.92), int(h * 0.14))], fill=accent + (110,), width=4)
        for i in range(3):
            x0 = int(w * (0.10 + i * 0.11))
            y0 = int(h * (0.24 + i * 0.17))
            d.rectangle([x0, y0, x0 + int(w * 0.24), y0 + int(h * 0.10)], fill=ink + (22,), outline=accent + (80,), width=2)
    elif arch == "diegetic_workbench":
        d.polygon(
            [(int(w * 0.08), int(h * 0.92)), (int(w * 0.22), int(h * 0.56)), (int(w * 0.78), int(h * 0.56)), (int(w * 0.92), int(h * 0.92))],
            fill=ink + (20,),
            outline=accent + (95,),
        )
        d.ellipse([int(w * 0.34), int(h * 0.18), int(w * 0.66), int(h * 0.64)], outline=accent + (115,), width=3)
    elif arch == "floating_atelier":
        d.ellipse([int(w * 0.28), int(h * 0.18), int(w * 0.72), int(h * 0.80)], outline=accent + (100,), width=2)
        d.line([(int(w * 0.07), int(h * 0.22)), (int(w * 0.25), int(h * 0.22))], fill=ink + (90,), width=2)
        d.line([(int(w * 0.74), int(h * 0.72)), (int(w * 0.93), int(h * 0.72))], fill=ink + (90,), width=2)
    elif arch == "radial_focus_minimal":
        cx, cy = w // 2, h // 2
        r1, r2 = int(h * 0.34), int(h * 0.22)
        d.ellipse([cx - r1, cy - r1, cx + r1, cy + r1], outline=accent + (120,), width=3)
        d.ellipse([cx - r2, cy - r2, cx + r2, cy + r2], outline=ink + (85,), width=2)
    elif arch == "triptych_shutter_reveal":
        for x0, x1 in ((0.06, 0.27), (0.31, 0.69), (0.73, 0.94)):
            d.rectangle([int(w * x0), int(h * 0.10), int(w * x1), int(h * 0.90)], outline=accent + (95,), width=2)
    elif arch == "editorial_split":
        d.line([(int(w * 0.58), int(h * 0.08)), (int(w * 0.58), int(h * 0.92))], fill=accent + (100,), width=2)
        d.rectangle([int(w * 0.06), int(h * 0.12), int(w * 0.54), int(h * 0.88)], outline=ink + (75,), width=2)
    elif arch == "full_bleed_sanctum":
        cx, cy = w // 2, int(h * 0.48)
        r = int(h * 0.36)
        d.ellipse([cx - r, cy - r, cx + r, cy + r], outline=accent + (115,), width=3)
        d.line([(int(w * 0.16), int(h * 0.84)), (int(w * 0.84), int(h * 0.84))], fill=ink + (90,), width=2)
    elif arch == "diegetic_lens_hud":
        cx, cy = w // 2, h // 2
        r = int(h * 0.40)
        d.arc([cx - r, cy - r, cx + r, cy + r], -45, 45, fill=accent + (115,), width=3)
        d.arc([cx - r, cy - r, cx + r, cy + r], 135, 225, fill=accent + (115,), width=3)

    im.alpha_composite(overlay)


def render_layout_guide(
    direction: Dict[str, Any],
    out_path: str,
    world_path: Optional[str] = None,
    size: Tuple[int, int] = DEFAULT_SIZE,
) -> Tuple[str, List[str]]:
    """Render a direction's clean structural layout skeleton over `world.png` (no watermark text)."""
    d_copy = json.loads(json.dumps(direction))
    fr = d_copy.setdefault("frame", {})
    if world_path and os.path.isfile(world_path):
        fr["ground"] = world_path
    pal = d_copy.get("palette") or {}
    tv = d_copy.get("type_voice") or {}

    base = direct.ground_image(d_copy, direct.W, direct.H).convert("RGBA")
    skipped: List[str] = []
    elements = fr.get("elements") or []
    for idx, el in enumerate(elements):
        try:
            layer = direct.draw_element(el, pal, tv)
        except Exception as exc:  # noqa: BLE001
            skipped.append(f"{d_copy.get('key')} element {idx + 1}: {type(exc).__name__} {exc}")
            continue
        base.alpha_composite(layer)

    if not elements or len(elements) < 2:
        _draw_archetype_skeleton(base, d_copy)

    w, h = parse_size(size)
    out_im = base.convert("RGB").resize((w, h), Image.LANCZOS)
    os.makedirs(os.path.dirname(os.path.abspath(out_path)), exist_ok=True)
    out_im.save(out_path, "PNG")
    return out_path, skipped


def _run_flux_concept(
    guide_path: str,
    prompt: str,
    out_path: str,
    size: Tuple[int, int],
    seed: int = 1,
    steps: int = 4,
    models_dir: Optional[str] = None,
) -> str:
    rw, rh = _round16(size[0], size[1], max_side=1280)
    mroot = paint.models_root(models_dir)
    with tempfile.TemporaryDirectory(prefix="kit_concept_flux_") as tmp:
        raw_out = os.path.join(tmp, "flux_out.png")
        payload = {
            "engine": "flux",
            "models_root": mroot,
            "prompt": prompt,
            "seeds": [int(seed)],
            "width": rw,
            "height": rh,
            "steps": int(steps),
            "strength": 0.65,
            "guide_path": os.path.abspath(guide_path),
            "depth_path": None,
            "has_from": True,
            "out_paths": [raw_out],
        }
        imgs = paint._run_diffusers_worker(payload, tmp)
        im = imgs[0].convert("RGB")
        if im.size != size:
            im = im.resize(size, Image.LANCZOS)
        os.makedirs(os.path.dirname(os.path.abspath(out_path)), exist_ok=True)
        im.save(out_path, "PNG")
    return out_path


def _run_qwen_concept(
    guide_path: str,
    prompt: str,
    out_path: str,
    size: Tuple[int, int],
    seed: int = 1,
    steps: Optional[int] = None,
) -> str:
    res = max(512, min(1280, max(size)))
    with tempfile.TemporaryDirectory(prefix="kit_concept_qwen_") as tmp:
        imgs = paint._run_qwen_candidates(
            guide_path=os.path.abspath(guide_path),
            prompt=prompt,
            seeds=[int(seed)],
            size=res,
            steps=steps,
            tmp_dir=tmp,
        )
        im = imgs[0].convert("RGB")
        if im.size != size:
            im = im.resize(size, Image.LANCZOS)
        os.makedirs(os.path.dirname(os.path.abspath(out_path)), exist_ok=True)
        im.save(out_path, "PNG")
    return out_path


def _run_sdxl_concept(
    guide_path: str,
    prompt: str,
    out_path: str,
    size: Tuple[int, int],
    seed: int = 1,
    steps: int = 24,
    strength: float = 0.68,
    models_dir: Optional[str] = None,
) -> str:
    rw, rh = _round16(size[0], size[1], max_side=1024)
    mroot = paint.models_root(models_dir)
    with tempfile.TemporaryDirectory(prefix="kit_concept_sdxl_") as tmp:
        guide_im = Image.open(guide_path).convert("RGBA")
        depth_im = paint._layout_depth_map(guide_im, (rw, rh))
        depth_path = os.path.join(tmp, "depth.png")
        depth_im.save(depth_path, "PNG")
        raw_out = os.path.join(tmp, "sdxl_out.png")
        payload = {
            "engine": "sdxl",
            "models_root": mroot,
            "prompt": prompt,
            "seeds": [int(seed)],
            "width": rw,
            "height": rh,
            "steps": int(steps),
            "strength": float(strength),
            "guide_path": os.path.abspath(guide_path),
            "depth_path": depth_path,
            "has_from": True,
            "out_paths": [raw_out],
        }
        imgs = paint._run_diffusers_worker(payload, tmp)
        im = imgs[0].convert("RGB")
        if im.size != size:
            im = im.resize(size, Image.LANCZOS)
        os.makedirs(os.path.dirname(os.path.abspath(out_path)), exist_ok=True)
        im.save(out_path, "PNG")
    return out_path


def _load_ui_font(size: int, bold: bool = False) -> ImageFont.ImageFont:
    """Load a crisp local font with safe headless fallback."""
    try:
        return direct.face({}, "GothamBlack" if bold else "RobotoCondensed", size)
    except Exception:  # noqa: BLE001
        pass
    candidates = (
        "C:/Windows/Fonts/segoeuib.ttf" if bold else "C:/Windows/Fonts/segoeui.ttf",
        "C:/Windows/Fonts/arialbd.ttf" if bold else "C:/Windows/Fonts/arial.ttf",
        "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf" if bold else "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf",
    )
    for fp in candidates:
        if os.path.isfile(fp):
            try:
                return ImageFont.truetype(fp, size)
            except Exception:  # noqa: BLE001
                continue
    return ImageFont.load_default()


def _truncate(text: str, max_chars: int) -> str:
    s = " ".join(str(text or "").split())
    return s if len(s) <= max_chars else s[: max(1, max_chars - 1)].rstrip() + "…"


def _pick_tile_image(out_dir: str, key: str, prefer_concept: bool = True) -> Tuple[Optional[str], str]:
    """Return (image_path, badge_label) for a direction on `board_cover.png`."""
    candidates: List[Tuple[str, str]] = []
    if prefer_concept:
        candidates.append((os.path.join(out_dir, f"{key}.concept.png"), "NORTH STAR"))
    candidates.extend(
        [
            (os.path.join(out_dir, f"{key}.jpg"), "SKETCH"),
            (os.path.join(out_dir, f"{key}.guide.png"), "LAYOUT GUIDE"),
            (os.path.join(out_dir, f"{key}.strip.jpg"), "MOMENT STRIP"),
        ]
    )
    for path, label in candidates:
        if os.path.isfile(path):
            return path, label
    return None, "UNRENDERED"


def compose_board_cover(
    brief: Dict[str, Any],
    out_dir: str,
    out_path: Optional[str] = None,
    prefer_concept: bool = True,
    tile_size: Tuple[int, int] = (640, 360),
) -> str:
    """Compose a crisp single-image side-by-side comparison sheet (`board_cover.png`).

    Shows every direction's painted North Star frame (or sketch/guide fallback) with title,
    composition archetype, focal/breathing stats, omitted clutter note, and palette color chips.
    """
    dirs = [x for x in (brief.get("directions") or []) if str(x.get("title") or "").strip()]
    target = out_path or os.path.join(out_dir, "board_cover.png")
    os.makedirs(os.path.dirname(os.path.abspath(target)), exist_ok=True)

    tw, th = tile_size
    pad = 24
    header_h = 94
    meta_h = 148
    card_w = tw
    card_h = th + meta_h
    n = max(1, len(dirs))
    cols = n if n <= 3 else (2 if n == 4 else 3)
    rows = max(1, math.ceil(n / cols))

    canvas_w = pad + cols * (card_w + pad)
    canvas_h = header_h + pad + rows * (card_h + pad)

    bg_col = (12, 13, 17)
    card_bg = (20, 22, 29)
    border_col = (44, 48, 60)
    rec_border = (217, 180, 74)
    text_hi = (242, 243, 248)
    text_mid = (176, 182, 198)
    text_dim = (128, 134, 150)

    canvas = Image.new("RGB", (canvas_w, canvas_h), bg_col)
    draw = ImageDraw.Draw(canvas)

    f_h1 = _load_ui_font(30, bold=True)
    f_ask = _load_ui_font(18, bold=False)
    f_title = _load_ui_font(22, bold=True)
    f_badge = _load_ui_font(14, bold=True)
    f_meta = _load_ui_font(15, bold=False)
    f_small = _load_ui_font(13, bold=False)

    # Header band
    draw.rectangle([0, 0, canvas_w, header_h], fill=(17, 19, 25))
    draw.line([(0, header_h - 1), (canvas_w, header_h - 1)], fill=(42, 46, 58), width=2)
    bname = str(brief.get("name") or "brief")
    game = str(brief.get("game") or "project")
    ask = _truncate(str(brief.get("ask") or ""), max(60, canvas_w // 10))
    n_painted = sum(1 for x in dirs if os.path.isfile(os.path.join(out_dir, f"{x['key']}.concept.png")))
    status_pill = f"{n_painted}/{len(dirs)} PAINTED NORTH STARS" if n_painted else f"{len(dirs)} DIRECTIONS · PREVIEW"
    draw.text((pad, 16), f"CREATIVE DIRECTION BOARD · {game.upper()} / {bname}", font=f_h1, fill=text_hi)
    draw.text((pad, 56), f"\"{ask}\"", font=f_ask, fill=text_mid)

    # Status pill top-right
    pill_w = int(draw.textlength(status_pill, font=f_badge)) + 24
    px0 = canvas_w - pad - pill_w
    pill_fill = (38, 72, 54) if n_painted else (46, 50, 66)
    pill_txt = (146, 238, 182) if n_painted else (206, 212, 228)
    draw.rounded_rectangle([px0, 22, px0 + pill_w, 50], radius=6, fill=pill_fill)
    draw.text((px0 + 12, 28), status_pill, font=f_badge, fill=pill_txt)

    rec_key = (brief.get("recommendation") or {}).get("key")

    for idx, x in enumerate(dirs):
        r, c = divmod(idx, cols)
        x0 = pad + c * (card_w + pad)
        y0 = header_h + pad + r * (card_h + pad)
        key = str(x.get("key") or "?")
        is_rec = key == rec_key

        # Card frame
        draw.rectangle([x0, y0, x0 + card_w, y0 + card_h], fill=card_bg, outline=rec_border if is_rec else border_col, width=3 if is_rec else 1)

        # Tile image
        img_path, badge = _pick_tile_image(out_dir, key, prefer_concept=prefer_concept)
        if img_path:
            try:
                tile = direct.cover(Image.open(img_path).convert("RGB"), tw, th)
            except Exception:  # noqa: BLE001
                tile = Image.new("RGB", (tw, th), direct.colour(x.get("palette"), "ground", "#1a1c22"))
        else:
            tile = Image.new("RGB", (tw, th), direct.colour(x.get("palette"), "ground", "#1a1c22"))
            td = ImageDraw.Draw(tile)
            td.text((24, th // 2 - 12), f"{key} · {x.get('title')}", font=f_title, fill=(220, 220, 225))
        canvas.paste(tile, (x0, y0))

        # Top-left badge on frame (NORTH STAR / SKETCH / LAYOUT GUIDE)
        b_col = (20, 128, 86) if badge == "NORTH STAR" else (32, 36, 46)
        b_w = int(draw.textlength(badge, font=f_badge)) + 18
        draw.rounded_rectangle([x0 + 12, y0 + 12, x0 + 12 + b_w, y0 + 36], radius=4, fill=b_col)
        draw.text((x0 + 21, y0 + 16), badge, font=f_badge, fill=(245, 248, 250))

        if is_rec:
            rec_lbl = "★ RECOMMENDED"
            rw_lbl = int(draw.textlength(rec_lbl, font=f_badge)) + 18
            draw.rounded_rectangle([x0 + card_w - 12 - rw_lbl, y0 + 12, x0 + card_w - 12, y0 + 36], radius=4, fill=(185, 146, 42))
            draw.text((x0 + card_w - 12 - rw_lbl + 9, y0 + 16), rec_lbl, font=f_badge, fill=(16, 14, 10))

        # Metadata strip below frame
        my = y0 + th + 12
        # Key pill + Title
        draw.rounded_rectangle([x0 + 14, my, x0 + 44, my + 28], radius=4, fill=(242, 243, 248))
        draw.text((x0 + 23, my + 3), key[:2], font=f_title, fill=(12, 13, 17))
        draw.text((x0 + 54, my + 2), _truncate(str(x.get("title") or key), 36), font=f_title, fill=text_hi)

        # Composition stats line
        comp = x.get("composition") if isinstance(x.get("composition"), dict) else {}
        arch = str(comp.get("archetype") or "unspecified").replace("_", " ")
        stats_bits = [f"Archetype: {arch}"]
        if isinstance(comp.get("focal_share"), (int, float)):
            stats_bits.append(f"Focal {int(round(float(comp['focal_share']) * 100))}%")
        if isinstance(comp.get("breathing_space"), (int, float)):
            stats_bits.append(f"Space {int(round(float(comp['breathing_space']) * 100))}%")
        if isinstance(comp.get("max_bordered_boxes"), (int, float)):
            stats_bits.append(f"Boxes <={int(comp['max_bordered_boxes'])}")
        draw.text((x0 + 14, my + 36), _truncate("  ·  ".join(stats_bits), 72), font=f_meta, fill=(214, 198, 136))

        # Removed / Big idea line
        removed = str(comp.get("what_is_removed") or "").strip()
        subline = f"Removed: {removed}" if removed else str(x.get("big_idea") or "")
        draw.text((x0 + 14, my + 60), _truncate(subline, 76), font=f_small, fill=text_dim)

        # Palette color chips
        pal = x.get("palette") if isinstance(x.get("palette"), dict) else {}
        swatches = [(k, v, direct.hex_rgb(v)) for k, v in pal.items() if k != "why" and direct.hex_rgb(v)]
        cx = x0 + 14
        cy = my + 88
        for role, hex_str, rgb in swatches[:5]:
            chip_w = 114
            draw.rounded_rectangle([cx, cy, cx + 28, cy + 36], radius=4, fill=rgb, outline=(72, 76, 88), width=1)
            draw.text((cx + 34, cy + 1), _truncate(role, 10), font=f_small, fill=text_mid)
            draw.text((cx + 34, cy + 18), hex_str.lower(), font=f_small, fill=text_dim)
            cx += chip_w + 8
            if cx + chip_w > x0 + card_w - 10:
                break

    canvas.save(target, "PNG")
    return target


def generate_concepts(
    name: str,
    keys: Optional[Sequence[str]] = None,
    game: Optional[str] = None,
    engine: str = "auto",
    world_path: Optional[str] = None,
    size: Any = DEFAULT_SIZE,
    dry_run: bool = False,
    upscale: bool = False,
    seed: int = 1,
    steps: Optional[int] = None,
    models_dir: Optional[str] = None,
) -> Dict[str, Any]:
    """Generate painted North Star concept frames + layout guides + `board_cover.png` for a brief.

    Clean importable API used by CLI and `direct.py`.
    """
    brief_file, brief_data = direct.load(name, game)
    out = direct.out_dir(brief_data)
    os.makedirs(out, exist_ok=True)
    target_size = parse_size(size)

    all_dirs = [x for x in (brief_data.get("directions") or []) if str(x.get("title") or "").strip()]
    if keys:
        wanted = set(keys)
        dirs = [x for x in all_dirs if x.get("key") in wanted]
        if not dirs:
            raise ValueError(f"no matching direction keys {sorted(wanted)} in brief '{name}'")
    else:
        dirs = all_dirs
    if not dirs:
        raise ValueError(f"brief '{name}' has no titled directions to conceptualize")

    chosen_engine, cached_ok, missing, setup_cmd = resolve_engine(engine, models_dir=models_dir)
    if not dry_run and not cached_ok:
        raise RuntimeError(f"concept engine '{chosen_engine}' missing local models: {', '.join(missing)} ({setup_cmd})")

    # Resolve world shot override (explicit --world, else brief.context.world_shots)
    effective_world = world_path
    if not effective_world:
        ctx_world = (brief_data.get("context") or {}).get("world_shots")
        if ctx_world and os.path.isfile(ctx_world):
            effective_world = ctx_world

    results: List[Dict[str, Any]] = []
    for idx, x in enumerate(dirs):
        key = str(x.get("key") or f"D{idx + 1}")
        guide_path = os.path.join(out, f"{key}.guide.png")
        concept_path = os.path.join(out, f"{key}.concept.png")
        meta_path = os.path.join(out, f"{key}.concept.json")

        guide_path, skipped = render_layout_guide(x, guide_path, world_path=effective_world, size=target_size)
        prompts = build_concept_prompt(x, brief_data)
        dir_seed = int(seed) + idx * 17

        painted = False
        upscaled = False
        if not dry_run:
            if chosen_engine == "flux":
                _run_flux_concept(guide_path, prompts["prompt"], concept_path, target_size, seed=dir_seed, steps=steps or 4, models_dir=models_dir)
            elif chosen_engine == "qwen":
                _run_qwen_concept(guide_path, prompts["prompt"], concept_path, target_size, seed=dir_seed, steps=steps)
            elif chosen_engine == "sdxl":
                _run_sdxl_concept(guide_path, prompts["prompt"], concept_path, target_size, seed=dir_seed, steps=steps or 24, models_dir=models_dir)
            painted = os.path.isfile(concept_path)

            if painted and upscale:
                with Image.open(concept_path) as im:
                    up_im, _up_info = paint.apply_upscale(im.convert("RGB"), factor=2)
                    up_im.convert("RGB").save(concept_path, "PNG")
                    upscaled = True

        sidecar = {
            "schema": 1,
            "brief": name,
            "game": brief_data.get("game"),
            "key": key,
            "title": x.get("title"),
            "engine": chosen_engine,
            "dry_run": bool(dry_run),
            "size": list(target_size),
            "seed": dir_seed,
            "upscaled": upscaled,
            "world": effective_world.replace("\\", "/") if effective_world else None,
            "guide": guide_path.replace("\\", "/"),
            "concept": concept_path.replace("\\", "/") if os.path.isfile(concept_path) else None,
            "prompt": prompts["prompt"],
            "negative_prompt": prompts["negative_prompt"],
            "composition": x.get("composition") if isinstance(x.get("composition"), dict) else None,
            "skipped_elements": skipped,
            "at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
        }
        with open(meta_path, "w", encoding="utf-8", newline="\n") as fh:
            json.dump(sidecar, fh, indent=2, ensure_ascii=False)
            fh.write("\n")
        results.append(sidecar)

    cover_path = compose_board_cover(brief_data, out, prefer_concept=True)
    return {
        "brief": brief_file.replace("\\", "/"),
        "out_dir": out.replace("\\", "/"),
        "engine": chosen_engine,
        "engine_cached": cached_ok,
        "dry_run": bool(dry_run),
        "size": list(target_size),
        "board_cover": cover_path.replace("\\", "/"),
        "directions": results,
    }


def main(argv: Optional[Sequence[str]] = None) -> int:
    try:
        sys.stdout.reconfigure(encoding="utf-8")
    except Exception:  # noqa: BLE001
        pass
    ap = argparse.ArgumentParser(description="Paint AAA North Star visual targets for a creative direction brief.")
    ap.add_argument("name", help="Brief name")
    ap.add_argument("keys", nargs="*", help="Optional direction keys (default: all titled directions)")
    ap.add_argument("--game", default=None, help="Optional game name")
    ap.add_argument("--engine", choices=("flux", "qwen", "sdxl", "auto"), default="auto")
    ap.add_argument("--world", default=None, help="Optional world.png backdrop override")
    ap.add_argument("--size", default="1280x720", help="Target concept resolution WxH (default 1280x720)")
    ap.add_argument("--dry-run", action="store_true", help="Validate prompts/guides and compose board_cover.png without GPU inference")
    ap.add_argument("--upscale", action="store_true", help="Run Real-ESRGAN x4plus upscale pass on painted concepts")
    ap.add_argument("--seed", type=int, default=1)
    ap.add_argument("--steps", type=int, default=None)
    a = ap.parse_args(argv)

    try:
        res = generate_concepts(
            name=a.name,
            keys=a.keys or None,
            game=a.game,
            engine=a.engine,
            world_path=a.world,
            size=a.size,
            dry_run=a.dry_run,
            upscale=a.upscale,
            seed=a.seed,
            steps=a.steps,
        )
    except (OSError, ValueError, RuntimeError, json.JSONDecodeError) as exc:
        return emit("fail", f"direct concept {a.name}: {exc}", f"check brief '{a.name}' or run with --dry-run")

    mode = "dry-run validated" if res["dry_run"] else f"painted ({res['engine']})"
    return emit(
        "pass",
        f"direct concept {a.name}: {len(res['directions'])} direction(s) {mode} -> {res['board_cover']}",
        f"lune run kit ui direct board {a.name} (or inspect {res['board_cover']})",
        **res,
    )


if __name__ == "__main__":
    sys.exit(main())
