"""vlm_critic.py — Multimodal VLM visual review critic + deterministic sheet pre-screen.

Evaluates rendered `look_sheet.py` pose sheets (or `visual_review.py` strips) against the
user's exact brief using a strict visual rejection checklist so animations with missing
weapons, awkward dab/touchdown/starfish poses, hip poke-through, or broken endings never
get rubber-stamped by scalar heuristics.

Modes:
  - `auto` (default): runs deterministic sheet/contract pre-screen; if `GEMINI_API_KEY` or
    `OPENAI_API_KEY` is configured and `PARALLAX_DISABLE_VLM != "1"`, calls the multimodal
    vision API with the rendered sheet + checklist and enforces its verdict; otherwise emits
    `status="pass"` (if pre-screen clean) with `vlm_called=False` and attaches the exact
    `review_prompt` for agentic/owner visual inspection.
  - `offline`: deterministic pre-screen + structured checklist payload only (zero network).
  - `strict-vlm`: requires an actual multimodal VLM verdict (`FAIL` if API unavailable).

CLI:
    python kit/anim/vlm_critic.py --sheet <pose_sheet.png> --clip <clip.json> --brief "<brief>"
        [--category combat|locomotion|acrobatic|idle_emote] [--dossier <name>]
        [--mode auto|offline|strict-vlm] [--out <verdict.json>]
"""

from __future__ import annotations

import base64
import json
import os
import sys
import urllib.request
from typing import Any

import numpy as np

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.abspath(os.path.join(HERE, "..", ".."))
if HERE not in sys.path:
    sys.path.insert(0, HERE)

import structural_contracts as SC  # noqa: E402


def _connected_boxes(mask: np.ndarray, min_area: int = 20) -> list[tuple[int, int, int, int, int]]:
    """Return [(x0, y0, x1, y1, area), ...] for connected True components in a 2D boolean mask."""
    if not bool(mask.any()):
        return []
    try:
        from scipy.ndimage import find_objects, label as nd_label  # noqa: PLC0415

        lbl, n_comp = nd_label(mask)
        if n_comp <= 0:
            return []
        slices = find_objects(lbl)
        boxes: list[tuple[int, int, int, int, int]] = []
        for cid, sl in enumerate(slices, start=1):
            if sl is None:
                continue
            ys, xs = sl
            area = int((lbl[sl] == cid).sum())
            if area >= min_area:
                boxes.append((int(xs.start), int(ys.start), int(xs.stop - 1), int(ys.stop - 1), area))
        return boxes
    except Exception:
        ys, xs = np.where(mask)
        if len(xs) < min_area:
            return []
        return [(int(xs.min()), int(ys.min()), int(xs.max()), int(ys.max()), int(len(xs)))]


def _label_figures(body_mask: np.ndarray, *, strip_thin_lines: bool = False):
    """Label isolated R6 figures (optionally stripping 1-2px overlay/motion-path lines first)."""
    try:
        from scipy.ndimage import binary_closing, binary_dilation, binary_opening, find_objects, label as nd_label  # noqa: PLC0415

        if strip_thin_lines:
            cleaned = binary_closing(binary_opening(body_mask, iterations=1), iterations=2)
        else:
            cleaned = binary_dilation(body_mask, iterations=1)
        lbl, n_comp = nd_label(cleaned)
        if n_comp <= 0:
            return None, []
        return lbl, find_objects(lbl)
    except Exception:
        ys, xs = np.where(body_mask)
        if len(xs) < 20:
            return None, []
        sl = (slice(int(ys.min()), int(ys.max()) + 1), slice(int(xs.min()), int(xs.max()) + 1))
        return body_mask.astype(np.int32), [sl]


def analyze_sheet_pixels(
    sheet_path: str,
    *,
    requires_weapon: bool = False,
    category: str = "combat",
) -> dict[str, Any]:
    """Deterministic computer-vision pixel critic for rendered pose sheets and review strips.

    Checks:
      1. Edge-crop check: flags when R6 figure pixels clip against render borders.
      2. Per-figure silhouette & arm-splay width check: detects empty/collapsed silhouettes and
         abnormally splayed T-pose/starfish arms across single renders, 3x6 review strips, and
         multi-row pose_sheet grids.
      3. Visible weapon pixels on armed clips: masks out HUD/caption bars and pose_sheet reference
         panes (including amber 'NO REFERENCE FRAME' text) and verifies blade/arc pixels are
         visibly rendered in the character render panels when `requires_weapon=True`.
    """
    from PIL import Image  # noqa: PLC0415

    with Image.open(sheet_path) as im:
        rgb = im.convert("RGB")
        orig_w, orig_h = rgb.size
        # Stride-subsample large sheets without bilinear color blending so thin BladeTip arcs,
        # 3D silver weapon meshes, and HUD borders preserve exact RGB values.
        target_w = 1024.0 if orig_w >= 1200 else 640.0
        step = max(1, int(round(orig_w / target_w))) if orig_w > target_w else 1
        arr_full = np.asarray(rgb, dtype=np.float32)
        arr = arr_full[::step, ::step] if step > 1 else arr_full

    h, w, _ = arr.shape
    r, g, b = arr[:, :, 0], arr[:, :, 1], arr[:, :, 2]

    # Estimate canvas background from outer border pixels
    border_px = np.concatenate([arr[0, :], arr[-1, :], arr[:, 0], arr[:, -1]], axis=0)
    bg = np.median(border_px, axis=0)
    dist_bg = np.linalg.norm(arr - bg[None, None, :], axis=2)

    # Detect dark HUD / caption banner rows (e.g. pose_sheet header/key bars and review_strip labels)
    # and expand vertically by a few pixels so caption text never bleeds into checks.
    row_med_val = np.median(arr.max(axis=2), axis=1)
    row_med_sat = np.median(arr.max(axis=2) - arr.min(axis=2), axis=1)
    hud_row_raw = (row_med_val < 52.0) & (row_med_sat < 22.0)
    non_hud_frac = float((~hud_row_raw).mean())
    hud_mask = np.zeros((h, w), dtype=bool)
    if 0.01 < float(hud_row_raw.mean()) < 0.45 and non_hud_frac > 0.55:
        pad_y = max(2, int(round(h * 0.004)))
        hud_rows = hud_row_raw.copy()
        for dy in range(1, pad_y + 1):
            hud_rows[dy:] |= hud_row_raw[:-dy]
            hud_rows[:-dy] |= hud_row_raw[dy:]
        hud_mask[hud_rows, :] = True

    # Detect pose_sheet.png layout (tall multi-row sheet with left Reference / "NO REFERENCE FRAME" column)
    is_pose_sheet = False
    render_x0 = 0
    if orig_h > orig_w * 1.05 and orig_w >= 1200:
        q_x = int(round(w * 0.24))
        left_zone = arr[~hud_mask[:, 0], : max(8, q_x)] if (~hud_mask[:, 0]).any() else arr[:, : max(8, q_x)]
        right_zone = arr[~hud_mask[:, 0], q_x:] if (~hud_mask[:, 0]).any() else arr[:, q_x:]
        if left_zone.size and right_zone.size:
            left_dark_frac = float((left_zone.max(axis=2) < 58.0).mean())
            right_med_val = float(np.median(right_zone.max(axis=2)))
            if left_dark_frac > 0.35 and right_med_val > 75.0:
                is_pose_sheet = True
                gx_lo = int(round(w * 0.16))
                gx_hi = min(w - 1, int(round(w * 0.33)))
                col_bright = np.median(arr[:, gx_lo:gx_hi].max(axis=2), axis=0)
                col_dark_end = np.where(col_bright > 75.0)[0]
                if len(col_dark_end) > 0:
                    render_x0 = min(gx_hi, gx_lo + int(col_dark_end[0]) + 4)
                else:
                    render_x0 = min(w - 1, q_x + 4)
                hud_mask[:, :render_x0] = True

    # R6 canonical figure color masks:
    #   - Noob palette (visual_review / review_strip): blue torso, yellow head/arms, olive-green legs
    #   - Directional look_r6 palette (pose_sheet): blue torso/back, red/green directional arms/legs
    torso_mask = (b > r + 35.0) & (b > 95.0) & (g > 45.0) & (~hud_mask)
    yellow_mask = (r > 165.0) & (g > 125.0) & (b < 115.0) & ((r - b) > 65.0) & (~hud_mask)
    leg_mask = (g > b + 28.0) & (r > 80.0) & (g > 110.0) & (b < 125.0) & (r < g + 25.0) & (~hud_mask)
    dir_red_mask = (r > g + 35.0) & (r > b + 35.0) & (r > 100.0) & (r < 215.0) & (~hud_mask)
    dir_green_mask = (g > r + 25.0) & (g > b + 25.0) & (g > 85.0) & (g < 175.0) & (~hud_mask)
    # Directional look_r6 Left-face orange (excludes vivid gold BladeTip and amber OFF floor polygons)
    dir_orange_mask = (
        (r > 125.0) & (r < 218.0) & (g > 65.0) & (g < 155.0) & (b < 48.0) & ((r - g) > 35.0) & (~hud_mask)
    )
    is_look_r6_palette = is_pose_sheet or (
        int(dir_red_mask.sum()) >= max(30, int(0.0008 * h * w))
        and int(dir_green_mask.sum()) >= max(30, int(0.0008 * h * w))
        and int(yellow_mask.sum()) < int(dir_red_mask.sum())
    )
    if is_look_r6_palette:
        r6_body = torso_mask | dir_red_mask | dir_green_mask | dir_orange_mask
        arm_mask = dir_red_mask | dir_green_mask | dir_orange_mask
    else:
        r6_body = torso_mask | yellow_mask | leg_mask
        arm_mask = yellow_mask
    has_r6_palette = int(r6_body.sum()) >= max(40, int(0.0012 * h * w))

    # Fall back to general foreground mask if grayscale/custom shaded render
    fg_mask = r6_body if has_r6_palette else ((dist_bg > 26.0) & (~hud_mask))

    # Ignore top/bottom banner margins when evaluating interior occupancy
    y0_c = max(0, int(round(h * 0.04))) if is_pose_sheet else max(0, int(round(h * 0.06)))
    y1_c = min(h, int(round(h * 0.98))) if is_pose_sheet else min(h, int(round(h * 0.94)))
    content_fg = fg_mask[y0_c:y1_c, render_x0:]
    ch, cw = content_fg.shape

    defects: list[str] = []
    warnings: list[str] = []

    fg_ratio = float(content_fg.mean()) if content_fg.size else 0.0
    if fg_ratio < 0.003:
        defects.append(f"PIXEL_SILHOUETTE_COLLAPSED: foreground occupancy {fg_ratio:.4f} < 0.003")

    # 1. Edge-crop check: figure pixels pressed directly against the actual outer image borders
    edge_band = max(2, int(round(min(h, w) * 0.012)))
    if h > 2 * edge_band and w > 2 * edge_band:
        left_touch = float(fg_mask[:, :edge_band].mean())
        right_touch = float(fg_mask[:, -edge_band:].mean())
        top_touch = float(fg_mask[:edge_band, :].mean())
        bot_touch = float(fg_mask[-edge_band:, :].mean())
        max_edge_touch = max(left_touch, right_touch, top_touch, bot_touch)
    else:
        left_touch = right_touch = top_touch = bot_touch = max_edge_touch = 0.0

    # High density of R6 figure pixels right on the outer border indicates framing crop
    if max_edge_touch > 0.25:
        defects.append(
            f"PIXEL_EDGE_CROP: figure clipped at render edge (L={left_touch:.2f}, R={right_touch:.2f}, T={top_touch:.2f}, B={bot_touch:.2f})"
        )

    # 2. Per-figure silhouette bounding-box & arm-splay width check using isolated connected R6 figures
    #    (measures every rendered figure individually without bleeding across adjacent grid panels).
    max_splay_ratio = 0.0
    max_bbox_aspect = 0.0
    cat_low = str(category or "combat").strip().lower()

    if has_r6_palette:
        sub_body = r6_body[y0_c:y1_c, render_x0:]
        sub_torso_all = torso_mask[y0_c:y1_c, render_x0:]
        sub_arm_all = arm_mask[y0_c:y1_c, render_x0:]
        lbl, slices = _label_figures(sub_body, strip_thin_lines=is_look_r6_palette)
        if lbl is not None:
            valid_cands = []
            for cid, sl in enumerate(slices, start=1):
                if sl is None:
                    continue
                ys_sl, xs_sl = sl
                fw = int(xs_sl.stop - xs_sl.start)
                fh = int(ys_sl.stop - ys_sl.start)
                if fw < 10 or fh < 12:
                    continue
                # On multi-panel grids, skip merged cross-panel blobs and the top-down 'ABOVE' column
                is_multi_grid = len(slices) >= 4
                if is_multi_grid and fw > cw * 0.45:
                    continue
                if (not is_pose_sheet) and len(slices) >= 10 and fw > cw * 0.25:
                    continue
                if is_pose_sheet and (render_x0 + xs_sl.start) > int(round(w * 0.66)):
                    continue
                valid_cands.append((cid, sl, fw, fh))
            p80_fh = float(np.percentile([c[3] for c in valid_cands], 80)) if valid_cands else 0.0
            for cid, sl, fw, fh in valid_cands:
                aspect = float(fw) / max(1.0, float(fh))
                if aspect > max_bbox_aspect:
                    max_bbox_aspect = aspect
                comp = lbl[sl] == cid
                if is_look_r6_palette:
                    # On look_r6 directional renders, all 6 R6 parts share blue/red/green/orange faces;
                    # in SIDE views the blue BACK face can be an edge-on 4px sliver. Measure the upper-body
                    # shoulder/arm band (15%..58% of full-figure height) against the R6 torso scale (0.40 * fh).
                    if len(valid_cands) >= 4 and fh < max(28.0, 0.72 * p80_fh):
                        continue
                    band_y0 = int(round(fh * 0.15))
                    band_y1 = max(band_y0 + 4, int(round(fh * 0.58)))
                    band_body = (sub_body[sl] & comp)[band_y0:band_y1, :]
                    _, bxs = np.where(band_body)
                    if len(bxs) >= 12:
                        span_w = float(int(bxs.max()) - int(bxs.min()) + 1)
                        ref_w = max(0.40 * float(fh), 12.0)
                        ratio = span_w / ref_w
                        if ratio > max_splay_ratio:
                            max_splay_ratio = ratio
                    continue
                sub_t = sub_torso_all[sl] & comp
                tys, txs = np.where(sub_t)
                if len(txs) < 12:
                    continue
                ty_lo, ty_hi = int(np.percentile(tys, 5)), int(np.percentile(tys, 95))
                tw = float(np.percentile(txs, 95) - np.percentile(txs, 5) + 1.0)
                th = float(ty_hi - ty_lo + 1.0)
                if tw < 4.0:
                    continue
                # R6 torso is 2x2 studs; guard against side-profile arm occlusion shrinking visible tw
                ref_w = max(tw, 0.72 * th, 0.30 * min(float(fw), float(fh)))
                band_y0 = max(0, ty_lo - 2)
                band_y1 = min(fh, ty_hi + 3)
                sub_a = (sub_arm_all[sl] & comp)[band_y0:band_y1, :]
                _, axs = np.where(sub_a)
                if len(axs) >= 10:
                    x_lo = min(int(np.percentile(txs, 5)), int(axs.min()))
                    x_hi = max(int(np.percentile(txs, 95)), int(axs.max()))
                    span_w = float(x_hi - x_lo + 1)
                    ratio = span_w / ref_w
                    if ratio > max_splay_ratio:
                        max_splay_ratio = ratio
    else:
        ys, xs = np.where(content_fg)
        if len(xs) >= 20:
            max_bbox_aspect = float(xs.max() - xs.min() + 1) / max(1.0, float(ys.max() - ys.min() + 1))

    # On non-acrobatic renders, a starfish T-pose stretches arms > 3.6x torso width;
    # on acrobatic renders still catch extreme scarecrow T-poses (> 4.2x torso width).
    splay_cap = 4.2 if cat_low == "acrobatic" else 3.6
    if max_splay_ratio > splay_cap:
        defects.append(
            f"PIXEL_ARM_SPLAY_WIDE: arm horizontal span is {max_splay_ratio:.2f}x torso width (> {splay_cap:.1f}x)"
        )

    # 3. Visible weapon pixel check on armed clips (strictly inside render panels; never HUD/ref panes)
    weapon_pixels = 0
    weapon_visible: bool | None = None
    if requires_weapon:
        valid_region = (~hud_mask).copy()
        valid_region[:y0_c, :] = False
        valid_region[y1_c:, :] = False
        if render_x0 > 0:
            valid_region[:, :render_x0] = False

        white_pane_ratio = float(((r >= 238.0) & (g >= 240.0) & (b >= 245.0)).mean())
        is_vision_sheet = (
            os.path.basename(str(sheet_path)).lower().endswith(".vision.png")
            or (float(bg.max()) <= 35.0 and white_pane_ratio >= 0.08)
        )

        if is_look_r6_palette:
            # On pose_sheet.png renders, armed clips draw the vivid gold BladeTip path (255, 214, 40)
            # across the 3D render panes; unarmed pose_sheets never draw BladeTip gold (their paths are
            # green/pink/purple, and amber OFF support / NO REFERENCE FRAME is masked out or has g < 165).
            gold_arc_px = (
                valid_region
                & (~r6_body)
                & (r >= 220.0)
                & (g >= 180.0)
                & (g <= 238.0)
                & (b <= 78.0)
            )
            weapon_pixels = int(gold_arc_px.sum())
            weapon_visible = weapon_pixels >= 4
        elif is_vision_sheet:
            # On anim_vision.py .vision.png sheets, light-gray subplot borders/panels ([185..210], low sat)
            # and the bottom speed/bar charts are NOT weapons; actual blades are rasterized strictly in
            # PART_COLORS[7] vivid violet [155, 81, 224].
            violet_blade_px = (
                valid_region
                & (r >= 135.0)
                & (r <= 185.0)
                & (g >= 60.0)
                & (g <= 110.0)
                & (b >= 200.0)
                & (b <= 245.0)
            )
            weapon_pixels = int(violet_blade_px.sum())
            weapon_visible = weapon_pixels >= 4
        else:
            sat = arr.max(axis=2) - arr.min(axis=2)
            val = arr.max(axis=2)
            mid_slice = arr[valid_region]
            panel_bg = np.median(mid_slice, axis=0) if mid_slice.size else bg
            dist_panel = np.linalg.norm(arr - panel_bg[None, None, :], axis=2)
            not_white_text = ~((val > 235.0) & (sat <= 18.0))
            steel_px = (
                valid_region
                & (dist_bg > 38.0)
                & (dist_panel > 34.0)
                & (~r6_body)
                & not_white_text
                & (val >= 168.0)
                & (val <= 235.0)
                & (sat <= 34.0)
            )
            arc_px = (
                valid_region
                & (dist_bg > 40.0)
                & (dist_panel > 34.0)
                & (~r6_body)
                & (
                    ((r > 210.0) & (g > 155.0) & (b < 85.0))  # bright gold swing flash
                    | ((b > 185.0) & (g > 155.0) & (r < 115.0))  # cyan blade arc
                )
            )
            # Filter isolated 1-2px border/anti-aliasing speckles while preserving thin 3D silver blades
            steel_count = sum(box[4] for box in _connected_boxes(steel_px, min_area=5))
            arc_count = int(arc_px.sum())
            weapon_pixels = steel_count + arc_count
            weapon_visible = weapon_pixels >= 4
        if not weapon_visible:
            defects.append(
                f"PIXEL_NO_VISIBLE_WEAPON: armed brief/clip has only {weapon_pixels} visible blade/arc pixel(s) (< 4)"
            )

    return {
        "pass": len(defects) == 0,
        "has_r6_palette": has_r6_palette,
        "fg_ratio": round(fg_ratio, 4),
        "edge_touch": {
            "left": round(left_touch, 4),
            "right": round(right_touch, 4),
            "top": round(top_touch, 4),
            "bottom": round(bot_touch, 4),
            "max": round(max_edge_touch, 4),
        },
        "max_bbox_aspect": round(max_bbox_aspect, 3),
        "max_arm_splay_ratio": round(max_splay_ratio, 3),
        "weapon_pixels": weapon_pixels,
        "weapon_visible": weapon_visible,
        "defects": defects,
        "warnings": warnings,
    }


def build_visual_checklist(brief: str, category: str, requires_weapon: bool, expected_hits: int) -> list[str]:
    cat = str(category or "combat").strip().lower()
    items = [
        f"Intent match: do the rendered key poses genuinely read as '{brief}' across start, climax, and recovery?",
        "Limb attachment & R6 readability: are arms/legs cleanly connected to the torso with no floating gaps or broken hinge poke-through?",
        "Zero awkward/silly poses: no unintentional dabbing, 'touchdown' arms-overhead cheer, starfish splits, T-pose, or robotic mannequin freeze?",
        "Boundary stances & endings: do the first and last frames read as grounded, intentional game-ready poses (no abrupt snap or dead meander)?",
    ]
    if requires_weapon:
        items.append("Weapon & grip: is the sword/katana visibly held in hand(s) with a clean sweeping blade-tip arc and zero chest/floor stabbing?")
    if expected_hits >= 2:
        items.append(f"Multi-hit cadence: are all {expected_hits} distinct strikes clearly differentiated in angle, footwork, and follow-through?")
    if cat == "locomotion":
        items.append("Locomotion legs & twist: on back-swinging legs, does the top hip corner stay tucked cleanly (no leg poking out behind the torso) with live torso twist?")
    elif cat == "acrobatic":
        items.append("Acrobatic contact & recovery: does the roll/flip stay compact and grounded through inversion and land cleanly on planted feet?")
    return items


def build_vlm_prompt(brief: str, category: str, checklist: list[str]) -> str:
    bullets = "\n".join(f"{idx + 1}. {c}" for idx, c in enumerate(checklist))
    return (
        "You are a ruthless Roblox R6 animation director auditing a rendered key-pose sheet.\n"
        f"Requested brief: {brief}\n"
        f"Category: {category}\n\n"
        "Audit EVERY item below strictly. Do NOT grade generously — reject if any major defect appears:\n"
        f"{bullets}\n\n"
        "Respond ONLY with valid JSON matching:\n"
        '{"pass": true|false, "score": 0..100, "defects": ["frame/key + concrete visual issue"], "summary": "1-2 sentences"}'
    )


def _call_gemini_vlm(image_path: str, prompt: str, api_key: str) -> dict[str, Any] | None:
    model = os.environ.get("PARALLAX_VLM_MODEL", "gemini-2.5-flash")
    url = f"https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent?key={api_key}"
    with open(image_path, "rb") as fh:
        b64 = base64.b64encode(fh.read()).decode("ascii")
    payload = {
        "contents": [
            {
                "parts": [
                    {"text": prompt},
                    {"inline_data": {"mime_type": "image/png", "data": b64}},
                ]
            }
        ],
        "generationConfig": {"temperature": 0.1, "responseMimeType": "application/json"},
    }
    req = urllib.request.Request(
        url,
        data=json.dumps(payload).encode("utf-8"),
        headers={"Content-Type": "application/json"},
        method="POST",
    )
    with urllib.request.urlopen(req, timeout=45) as resp:
        data = json.loads(resp.read().decode("utf-8"))
    txt = data["candidates"][0]["content"]["parts"][0]["text"]
    return json.loads(txt)


def _call_openai_vlm(image_path: str, prompt: str, api_key: str) -> dict[str, Any] | None:
    model = os.environ.get("PARALLAX_VLM_MODEL", "gpt-4o-mini")
    url = "https://api.openai.com/v1/chat/completions"
    with open(image_path, "rb") as fh:
        b64 = base64.b64encode(fh.read()).decode("ascii")
    payload = {
        "model": model,
        "temperature": 0.1,
        "response_format": {"type": "json_object"},
        "messages": [
            {
                "role": "user",
                "content": [
                    {"type": "text", "text": prompt},
                    {"type": "image_url", "image_url": {"url": f"data:image/png;base64,{b64}"}},
                ],
            }
        ],
    }
    req = urllib.request.Request(
        url,
        data=json.dumps(payload).encode("utf-8"),
        headers={"Content-Type": "application/json", "Authorization": f"Bearer {api_key}"},
        method="POST",
    )
    with urllib.request.urlopen(req, timeout=45) as resp:
        data = json.loads(resp.read().decode("utf-8"))
    txt = data["choices"][0]["message"]["content"]
    return json.loads(txt)


def _find_local_siglip2() -> str | None:
    """Locate already-vetted local SigLIP 2 weights (zero network downloads)."""
    home = os.path.expanduser("~")
    for base in (
        os.path.join(home, ".cache", "roblox-kit", "models", "siglip2-base-patch16-224"),
        os.path.join(home, ".cache", "huggingface", "hub", "models--google--siglip2-base-patch16-224"),
    ):
        if os.path.isdir(base):
            for dirpath, _, files in os.walk(base):
                if any(f.endswith(".safetensors") for f in files) and "config.json" in files:
                    return dirpath
    return None


_SIGLIP2_CACHE: dict[str, tuple[Any, Any]] = {}


def _load_local_siglip2(model_dir: str) -> tuple[Any, Any]:
    """Load and cache local SigLIP 2 processor + model (zero network)."""
    if model_dir not in _SIGLIP2_CACHE:
        from transformers import AutoModel, AutoProcessor  # noqa: PLC0415

        proc = AutoProcessor.from_pretrained(model_dir, local_files_only=True)
        model = AutoModel.from_pretrained(model_dir, local_files_only=True)
        model.eval()
        _SIGLIP2_CACHE[model_dir] = (proc, model)
    return _SIGLIP2_CACHE[model_dir]


def _eval_local_siglip2(sheet_path: str, brief: str, requires_weapon: bool) -> dict[str, Any] | None:
    """Zero-network local SigLIP 2 visual critic. Allowed to return 'uncertain' instead of guessing."""
    model_dir = _find_local_siglip2()
    if not model_dir:
        return None
    try:
        import torch  # noqa: PLC0415
        from PIL import Image  # noqa: PLC0415

        proc, model = _load_local_siglip2(model_dir)
        pos_prompt = f"clean Roblox blocky R6 character performing {brief or 'action'} with balanced stance"
        if requires_weapon:
            pos_prompt += " holding a visible weapon"
        neg_prompt = "broken detached limbs T-pose starfish floating figure missing weapon glitch"
        with Image.open(sheet_path) as im:
            rgb = im.convert("RGB")
            inputs = proc(text=[pos_prompt, neg_prompt], images=[rgb], padding="max_length", return_tensors="pt")
        with torch.no_grad():
            logits = model(**inputs).logits_per_image[0].float().cpu().numpy()
        pos_s, neg_s = float(logits[0]), float(logits[1])
        margin = pos_s - neg_s
        vlm_licensed = False
        try:
            import score_license as SL  # noqa: PLC0415

            vlm_licensed = SL.is_licensed("vlm_critic", root=ROOT)
        except Exception:
            vlm_licensed = False
        if margin <= -1.2:
            status = "fail"
        elif margin >= 1.2 and vlm_licensed:
            status = "pass"
        else:
            status = "uncertain"
        return {
            "backend": "local_siglip2",
            "pass": status == "pass",
            "status": status,
            "calibrated_licensed": vlm_licensed,
            "margin": round(margin, 3),
            "pos_logit": round(pos_s, 3),
            "neg_logit": round(neg_s, 3),
            "defects": [f"LOCAL_VISION_REJECT: sheet scored below defect baseline (margin={margin:.2f})"] if status == "fail" else [],
            "summary": f"local SigLIP2 verdict={status} (margin={margin:+.2f}, licensed={vlm_licensed})",
        }
    except Exception:
        return None


def calibrate_against_history(
    *,
    root: str = ROOT,
    max_per_class: int = 10,
    use_siglip2: bool = True,
    sheet_pairs: list[tuple[str, str]] | None = None,
) -> dict[str, Any]:
    """Honestly calibrate vlm_critic (pixel audit + local SigLIP2) against real historical verdicts.

    Never inflates or fakes a pass: reports exact measured pairwise accuracy/AUC and keeps
    `licensed=False` whenever accuracy < 0.70 or fewer than 5 untied within-move A/B votes exist.
    """
    import datetime  # noqa: PLC0415
    import tempfile  # noqa: PLC0415

    now_iso = datetime.datetime.now(datetime.timezone.utc).isoformat().replace("+00:00", "Z")
    has_siglip = bool(use_siglip2 and _find_local_siglip2())

    def _sheet_score(path: str) -> tuple[float, bool]:
        px = analyze_sheet_pixels(path, requires_weapon=False, category="combat")
        px_ok = bool(px.get("pass"))
        if has_siglip:
            res = _eval_local_siglip2(path, "combat action", False)
            if isinstance(res, dict) and res.get("margin") is not None:
                return float(res["margin"]), px_ok
        return (1.0 if px_ok else 0.0), px_ok

    if sheet_pairs is not None:
        wins = 0
        untied = 0
        for wp, lp in sheet_pairs:
            if not (os.path.isfile(wp) and os.path.isfile(lp)):
                continue
            vw, _ = _sheet_score(wp)
            vl, _ = _sheet_score(lp)
            if abs(vw - vl) > 1e-6:
                untied += 1
                if vw > vl:
                    wins += 1
        acc = round(wins / untied, 4) if untied > 0 else None
        licensed = bool(acc is not None and untied >= 5 and acc >= 0.70)
        return {
            "schema": 1,
            "backend": "local_siglip2" if has_siglip else "pixel_audit_only",
            "mode": "sheet_pairs",
            "pairs": len(sheet_pairs),
            "untied": untied,
            "untied_accuracy": acc,
            "auc": acc,
            "licensed": licensed,
            "calibrated_at": now_iso,
        }

    # Evaluate on real owner-rated loved_lib combat clips (loved vs bad/laggy)
    try:
        import anim_vision as AV  # noqa: PLC0415
        import clip as C  # noqa: PLC0415
        import loved_lib as LL  # noqa: PLC0415
        import owner_judge as OJ  # noqa: PLC0415

        if not LL.available():
            return {
                "schema": 1,
                "backend": "local_siglip2" if has_siglip else "pixel_audit_only",
                "mode": "loved_lib_sheets",
                "loved_clips": 0,
                "bad_clips": 0,
                "pairs": 0,
                "untied": 0,
                "untied_accuracy": None,
                "auc": None,
                "licensed": False,
                "calibrated_at": now_iso,
                "reason": "loved_lib not available locally",
            }

        rig = C.load_rig("R6", root=root)
        jl = OJ.judged_library()
        loved_c: list[tuple[str, dict[str, Any]]] = []
        bad_c: list[tuple[str, dict[str, Any]]] = []
        for cid, y in jl:
            try:
                c = LL.loved_clip(cid)[0]
            except OSError:
                continue
            if not OJ.usable(c):
                continue
            if y == 1 and len(loved_c) < max_per_class:
                loved_c.append((str(cid), c))
            elif y == 0 and len(bad_c) < max_per_class:
                bad_c.append((str(cid), c))
            if len(loved_c) >= max_per_class and len(bad_c) >= max_per_class:
                break

        pos_scores: list[float] = []
        neg_scores: list[float] = []
        pos_px_ok = 0
        neg_px_ok = 0
        with tempfile.TemporaryDirectory() as td:
            for cid, c in loved_c:
                sp = os.path.join(td, f"loved_{cid}.vision.png")
                rep = AV.score_clip(c, rig=rig, category="combat", root=root)
                AV.render_vision_sheet(c, rep, sp, rig=rig)
                sc, ok = _sheet_score(sp)
                pos_scores.append(sc)
                pos_px_ok += 1 if ok else 0
            for cid, c in bad_c:
                sp = os.path.join(td, f"bad_{cid}.vision.png")
                rep = AV.score_clip(c, rig=rig, category="combat", root=root)
                AV.render_vision_sheet(c, rep, sp, rig=rig)
                sc, ok = _sheet_score(sp)
                neg_scores.append(sc)
                neg_px_ok += 1 if ok else 0

        total = len(pos_scores) * len(neg_scores)
        wins = sum(1 for a in pos_scores for b in neg_scores if a > b + 1e-6)
        ties = sum(1 for a in pos_scores for b in neg_scores if abs(a - b) <= 1e-6)
        untied = total - ties
        auc = round((wins + 0.5 * ties) / total, 4) if total > 0 else None
        untied_acc = round(wins / untied, 4) if untied > 0 else None
        return {
            "schema": 1,
            "backend": "local_siglip2" if has_siglip else "pixel_audit_only",
            "mode": "loved_lib_sheets",
            "loved_clips": len(pos_scores),
            "bad_clips": len(neg_scores),
            "pairs": total,
            "untied": untied,
            "untied_accuracy": untied_acc,
            "auc": auc,
            "pos_mean_score": round(sum(pos_scores) / len(pos_scores), 4) if pos_scores else None,
            "neg_mean_score": round(sum(neg_scores) / len(neg_scores), 4) if neg_scores else None,
            "pixel_pass_rate_loved": round(pos_px_ok / len(pos_scores), 4) if pos_scores else None,
            "pixel_pass_rate_bad": round(neg_px_ok / len(neg_scores), 4) if neg_scores else None,
            "licensed": False,
            "calibrated_at": now_iso,
        }
    except Exception as exc:
        return {
            "schema": 1,
            "backend": "local_siglip2" if has_siglip else "pixel_audit_only",
            "mode": "loved_lib_sheets",
            "pairs": 0,
            "untied": 0,
            "untied_accuracy": None,
            "auc": None,
            "licensed": False,
            "calibrated_at": now_iso,
            "error": str(exc)[:200],
        }


def evaluate_visual_sheet(
    sheet_path: str,
    brief: str,
    clip_path: str | None = None,
    category: str = "combat",
    dossier: str | None = None,
    mode: str = "local",
    allow_cloud: bool = False,
    root: str = ROOT,
) -> dict[str, Any]:
    """Run structural pre-screen + pixel critic + local-only vision critic (cloud disabled by default).

    Cloud VLM APIs (Gemini/OpenAI) NEVER fire unless explicit `allow_cloud=True` or
    `PARALLAX_ALLOW_CLOUD_VLM=1` is set. When no local vision model is available, reports
    `vlm_status="uncertain"` and `needs_owner_eye=True` rather than rubber-stamping as VLM-verified.
    """
    defects: list[str] = []
    warnings: list[str] = []

    if not sheet_path or not os.path.isfile(sheet_path) or os.path.getsize(sheet_path) < 1024:
        defects.append(f"MISSING_OR_EMPTY_SHEET: {sheet_path}")
        img_meta: dict[str, Any] = {"exists": False}
    else:
        try:
            from PIL import Image  # noqa: PLC0415

            with Image.open(sheet_path) as im:
                w, h = im.size
                arr_std = float(im.convert("L").getextrema()[1] - im.convert("L").getextrema()[0])
                img_meta = {"exists": True, "width": w, "height": h, "dynamic_range": arr_std}
                if w < 256 or h < 200:
                    defects.append(f"LOW_RES_SHEET: {w}x{h} too small for visual audit")
                if arr_std < 10.0:
                    defects.append("BLANK_OR_FLAT_SHEET: rendered sheet has near-zero contrast")
        except Exception as exc:
            defects.append(f"CORRUPT_SHEET: {exc}")
            img_meta = {"exists": True, "error": str(exc)}

    contracts_res: dict[str, Any] | None = None
    req_weapon = SC.brief_requires_weapon(brief)
    exp_hits = SC.expected_hit_count(brief)
    if clip_path and os.path.isfile(clip_path):
        contracts_res = SC.evaluate_contracts(
            clip_path,
            brief=brief,
            dossier=dossier,
            category=category,
            root=root,
            allow_dossier_duration_warn=(exp_hits >= 2),
        )
        req_weapon = bool(contracts_res["checks"].get("requires_weapon", req_weapon))
        exp_hits = int(contracts_res["checks"].get("expected_hits", exp_hits))
        for fl in contracts_res.get("failures") or []:
            defects.append(fl)

    pixel_audit: dict[str, Any] | None = None
    if img_meta.get("exists") and not img_meta.get("error") and not any(
        d.startswith(("MISSING_OR_EMPTY_SHEET", "LOW_RES_SHEET", "BLANK_OR_FLAT_SHEET", "CORRUPT_SHEET")) for d in defects
    ):
        try:
            pixel_audit = analyze_sheet_pixels(sheet_path, requires_weapon=req_weapon, category=category)
            for pf in pixel_audit.get("defects") or []:
                defects.append(pf)
            for pw in pixel_audit.get("warnings") or []:
                warnings.append(pw)
        except Exception as exc:
            warnings.append(f"pixel_audit skipped: {exc}")

    checklist = build_visual_checklist(brief, category, req_weapon, exp_hits)
    prompt = build_vlm_prompt(brief, category, checklist)

    cloud_opted_in = bool(allow_cloud) or (os.environ.get("PARALLAX_ALLOW_CLOUD_VLM") == "1")
    vlm_called = False
    vlm_backend = "none"
    vlm_status = "uncertain"
    vlm_verdict: dict[str, Any] | None = None
    want_vlm = mode in ("local", "auto", "strict-vlm") and os.environ.get("PARALLAX_DISABLE_VLM") != "1" and not defects

    if want_vlm:
        # 1. Local-first: try local SigLIP 2 (zero network) unless explicitly running strict cloud
        local_res = _eval_local_siglip2(sheet_path, brief, req_weapon)
        if local_res is not None:
            vlm_verdict = local_res
            vlm_called = True
            vlm_backend = "local_siglip2"
            vlm_status = str(local_res.get("status") or "uncertain")
            if vlm_status == "uncertain":
                warnings.append("local SigLIP2 verdict is uncertain; owner eye review required")
        elif cloud_opted_in:
            g_key = os.environ.get("GEMINI_API_KEY") or os.environ.get("GOOGLE_API_KEY")
            o_key = os.environ.get("OPENAI_API_KEY")
            try:
                if g_key:
                    vlm_verdict = _call_gemini_vlm(sheet_path, prompt, g_key)
                    vlm_called = True
                    vlm_backend = "cloud_gemini_opt_in"
                elif o_key:
                    vlm_verdict = _call_openai_vlm(sheet_path, prompt, o_key)
                    vlm_called = True
                    vlm_backend = "cloud_openai_opt_in"
                elif mode == "strict-vlm":
                    defects.append("VLM_UNAVAILABLE: strict-vlm requested with --allow-cloud but no API key is set")
            except Exception as exc:
                if mode == "strict-vlm":
                    defects.append(f"VLM_CALL_FAILED: {exc}")
                else:
                    warnings.append(f"opt-in cloud VLM failed ({exc}); owner visual inspection required")
        else:
            if mode == "strict-vlm":
                defects.append("VLM_UNAVAILABLE: strict-vlm requested, local SigLIP2 not ready, and cloud calls disabled by local-only policy (pass --allow-cloud to opt in)")
            else:
                warnings.append("local vision model unavailable & cloud VLM disabled (local-only rule); deterministic pre-screen only — owner eye required")

    if isinstance(vlm_verdict, dict):
        if vlm_backend.startswith("cloud_"):
            vlm_status = "pass" if bool(vlm_verdict.get("pass")) else "fail"
        if vlm_status == "fail":
            v_defs = vlm_verdict.get("defects") or [vlm_verdict.get("summary") or "Vision critic rejected visual quality"]
            for vd in v_defs:
                defects.append(f"VLM_REJECT: {vd}")

    has_defects = len(defects) > 0
    needs_owner_eye = (not vlm_called) or (vlm_status == "uncertain")
    if has_defects:
        final_status = "fail"
        passed = False
        eff_vlm_status = "fail"
    elif mode == "offline":
        # Explicit offline deterministic pre-screen only (no VLM requested)
        final_status = "pass"
        passed = True
        eff_vlm_status = "offline"
    elif (not vlm_called) or (vlm_status == "uncertain"):
        # Keep SigLIP2 / unavailable VLM `uncertain` honestly `uncertain` (never coerced to PASS)
        final_status = "uncertain"
        passed = False
        eff_vlm_status = "uncertain"
    else:
        final_status = "pass"
        passed = True
        eff_vlm_status = vlm_status
    return {
        "schema": 1,
        "status": final_status,
        "pass": passed,
        "sheet": sheet_path,
        "clip": clip_path,
        "brief": brief,
        "category": category,
        "image": img_meta,
        "pixel_audit": pixel_audit,
        "vlm_called": vlm_called,
        "vlm_backend": vlm_backend,
        "vlm_status": eff_vlm_status,
        "needs_owner_eye": needs_owner_eye,
        "cloud_opted_in": cloud_opted_in,
        "vlm_verdict": vlm_verdict,
        "checklist": checklist,
        "review_prompt": prompt,
        "contracts": contracts_res,
        "defects": defects,
        "warnings": warnings,
        "summary": (
            f"vlm_critic PASS (backend={vlm_backend}, vlm_status={eff_vlm_status}, needs_owner_eye={needs_owner_eye})"
            if final_status == "pass"
            else (
                f"vlm_critic UNCERTAIN (backend={vlm_backend}, vlm_status={eff_vlm_status}, needs_owner_eye=True)"
                if final_status == "uncertain"
                else f"vlm_critic FAIL ({len(defects)} defect(s)): " + "; ".join(defects[:3])
            )
        ),
    }


def main(argv: list[str] | None = None) -> int:
    args = list(sys.argv[1:] if argv is None else argv)
    if not args or args[0] in ("-h", "--help"):
        print(__doc__ or "")
        return 0
    indent = 1 if "--pretty" in args else None
    if args[0] == "calibrate":
        max_n = int(args[args.index("--max-per-class") + 1]) if "--max-per-class" in args else 10
        res = calibrate_against_history(root=ROOT, max_per_class=max_n, use_siglip2="--no-siglip2" not in args)
        print(json.dumps(res, indent=indent))
        return 0
    sheet = ""
    clip = None
    brief = ""
    category = "combat"
    dossier = None
    mode = "local"
    allow_cloud = False
    out_path = None
    i = 0
    while i < len(args):
        if args[i] == "--sheet" and i + 1 < len(args):
            sheet = args[i + 1]
            i += 2
        elif args[i] == "--clip" and i + 1 < len(args):
            clip = args[i + 1]
            i += 2
        elif args[i] == "--brief" and i + 1 < len(args):
            brief = args[i + 1]
            i += 2
        elif args[i] == "--category" and i + 1 < len(args):
            category = args[i + 1]
            i += 2
        elif args[i] == "--dossier" and i + 1 < len(args):
            dossier = args[i + 1]
            i += 2
        elif args[i] == "--mode" and i + 1 < len(args):
            mode = args[i + 1]
            i += 2
        elif args[i] == "--allow-cloud":
            allow_cloud = True
            i += 1
        elif args[i] == "--out" and i + 1 < len(args):
            out_path = args[i + 1]
            i += 2
        else:
            i += 1
    res = evaluate_visual_sheet(sheet, brief=brief, clip_path=clip, category=category, dossier=dossier, mode=mode, allow_cloud=allow_cloud)
    if out_path:
        os.makedirs(os.path.dirname(os.path.abspath(out_path)), exist_ok=True)
        with open(out_path, "w", encoding="utf-8", newline="\n") as fh:
            fh.write(json.dumps(res, indent=1) + "\n")
    print(json.dumps(res, indent=indent))
    return 0 if res["pass"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
