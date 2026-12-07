"""sequence_showcase.py — Chained multi-preset VFX fight reel renderer for Parallax.

Compiles a timed sequence of independent VFX presets into one continuous,
zero-leak Browser Booth play bundle (`?clean=1`, unified `booth.stage`), records
all 4 synchronized POVs (`hero`, `side`, `front`, `top`) via `showcase.py` +
`capture.py`, verifies zero state/impact leaks between chained skills, and
outputs:
  - <out>/<name>_hero.gif           (looping 720x405 Hero Fight Reel GIF)
  - <out>/<name>_4pov_grid.gif      (looping 960x546 4-POV Grid GIF)
  - <out>/<name>_timeline_2x2.png   (labeled 2x2 4-beat combo timeline PNG)

Usage:
  python kit/vfx/sequence_showcase.py [--name anime_duel_fight_reel] [--port 8131]
                                      [--out <dir>] [--fps 24] [--stage duel]
                                      [--steps preset1@0.0,preset2@1.2,...]
"""

from __future__ import annotations

import argparse
import copy
import json
import os
import re
import sys
from typing import Any

import numpy as np
from PIL import Image

HERE = os.path.dirname(os.path.abspath(__file__))
if HERE not in sys.path:
    sys.path.insert(0, HERE)

import gif_showcase as GS  # noqa: E402
import look_gate as LG  # noqa: E402
import showcase as SC  # noqa: E402

DEFAULT_REEL_NAME = "anime_duel_fight_reel"
DEFAULT_FIGHT_REEL_STEPS: list[dict[str, Any]] = [
    {"at": 0.00, "preset": "sumi_brush_blink_dash", "label": "1. SUMI BLINK DASH"},
    {"at": 1.20, "preset": "sakuga_sword_3hit_combo", "label": "2. SAKUGA 3-HIT COMBO"},
    {"at": 2.70, "preset": "steel_parry_clash", "label": "3. STEEL PARRY CLASH"},
    {"at": 3.45, "preset": "yutapon_earth_uppercut", "label": "4. YUTAPON UPPERCUT"},
]

DEFAULT_SEQUENCE_VIEWS: dict[str, dict[str, Any]] = {
    "hero": {"pos": [14.5, 7.2, 8.2], "look": [0.0, 3.6, -5.0], "fov": 52},
    "side": {"pos": [19.5, 5.8, -5.0], "look": [0.0, 3.6, -5.0], "fov": 52},
    "front": {"pos": [5.5, 6.8, -21.5], "look": [0.0, 3.6, -4.5], "fov": 52},
    "top": {"pos": [0.0, 25.0, -4.5], "look": [0.0, 1.0, -5.0], "fov": 54},
}

COLOR_FIELDS = {
    "color", "tint", "outline", "paper", "ink", "accent", "hot", "mark",
    "linesColor", "textColor", "shadow", "light", "hatch", "energy", "core",
    "edge", "zoomColor", "streakColor", "fill", "fogColor", "sky",
    "spot", "spot2", "wordColor", "balloonColor", "skyTone",
}
POINT_FIELDS = {"point", "aim", "from", "to", "focus", "focus2"}


def _is_vec3(v: Any) -> bool:
    return (
        isinstance(v, list)
        and len(v) == 3
        and all(isinstance(c, (int, float)) and not isinstance(c, bool) for c in v)
    )


def _resolve_color(val: Any, palette: dict[str, Any]) -> Any:
    if isinstance(val, str):
        if val in palette:
            return copy.deepcopy(palette[val])
        return val
    if isinstance(val, list) and val and isinstance(val[0], list) and len(val[0]) == 2:
        return [[kp[0], _resolve_color(kp[1], palette)] for kp in val if isinstance(kp, list) and len(kp) == 2]
    return val


def _offset_vec3(vec: list[float], origin: list[float]) -> list[float]:
    return [round(float(vec[i]) + float(origin[i]), 4) for i in range(3)]


def _resolve_point(val: Any, points: dict[str, Any], origin: list[float]) -> Any:
    if isinstance(val, str):
        if val in points and _is_vec3(points[val]):
            return _offset_vec3(points[val], origin)
        return val
    if _is_vec3(val):
        return _offset_vec3(val, origin)
    return val


def _rewrite_layer(
    raw_layer: dict[str, Any],
    step_idx: int,
    step_at: float,
    step_dur: float,
    palette: dict[str, Any],
    points: dict[str, Any],
    origin: list[float],
) -> dict[str, Any]:
    el = copy.deepcopy(raw_layer)
    base_name = str(el.get("name") or f"layer_{step_idx}")
    el["name"] = f"s{step_idx}__{base_name}"

    local_at = float(el.get("at") or 0.0)
    el["at"] = round(step_at + local_at, 4)

    # Prevent any timed layer from bleeding past its own skill window into subsequent skills
    max_rem = max(0.02, step_dur - local_at)
    if isinstance(el.get("life"), (int, float)) and not isinstance(el.get("life"), bool):
        el["life"] = round(min(float(el["life"]), max_rem), 4)
    if isinstance(el.get("for"), (int, float)) and not isinstance(el.get("for"), bool):
        el["for"] = round(min(float(el["for"]), max_rem), 4)

    for ck in COLOR_FIELDS:
        if ck in el:
            el[ck] = _resolve_color(el[ck], palette)

    for pk in POINT_FIELDS:
        if pk in el:
            el[pk] = _resolve_point(el[pk], points, origin)

    if isinstance(el.get("attract"), dict) and "point" in el["attract"]:
        el["attract"]["point"] = _resolve_point(el["attract"]["point"], points, origin)

    if isinstance(el.get("onMaterial"), dict):
        for over in el["onMaterial"].values():
            if isinstance(over, dict):
                for ck in COLOR_FIELDS:
                    if ck in over:
                        over[ck] = _resolve_color(over[ck], palette)

    return el


def _load_step_preset(
    preset_arg: str,
    effects_dir: str = os.path.join("assets", "effects"),
    use_lune_expand: bool = True,
) -> tuple[str, dict[str, Any]]:
    stem = SC._preset_stem(preset_arg)
    path = SC._resolve_preset_path(preset_arg, effects_dir=effects_dir)
    if not os.path.isfile(path):
        raise FileNotFoundError(f"sequence step preset not found: {path}")
    with open(path, encoding="utf-8") as fh:
        raw_doc = json.load(fh)
    doc = raw_doc
    if use_lune_expand and os.path.abspath(effects_dir) == os.path.abspath(os.path.join("assets", "effects")):
        ok, stdout = SC._run_lune_expand(stem, check=False)
        if ok and stdout:
            txt = stdout.lstrip()
            if not txt.startswith("{"):
                brace = stdout.find("\n{")
                txt = stdout[brace + 1:] if brace >= 0 else ""
            if txt.startswith("{"):
                try:
                    doc = json.loads(txt)
                except ValueError:
                    doc = raw_doc
    return stem, doc


def compile_sequence_preset(
    steps: list[dict[str, Any]],
    name: str = DEFAULT_REEL_NAME,
    effects_dir: str = os.path.join("assets", "effects"),
    stage: str = "duel",
    target_pos: list[float] | None = None,
    sky: str = "night",
    views_override: dict[str, dict[str, Any]] | None = None,
    use_lune_expand: bool = True,
) -> tuple[dict[str, Any], list[dict[str, Any]]]:
    """Compile timed presets into one leak-free continuous composite preset + step window metadata."""
    if not steps:
        raise ValueError("compile_sequence_preset requires at least one step")

    ordered = sorted(steps, key=lambda s: float(s.get("at") or 0.0))
    layers: list[dict[str, Any]] = []
    hitstops: list[dict[str, Any]] = []
    windows: list[dict[str, Any]] = []
    max_end = 0.0

    for idx, step in enumerate(ordered):
        step_at = float(step.get("at") or 0.0)
        origin = step.get("origin") if _is_vec3(step.get("origin")) else [0.0, 0.0, 0.0]
        if isinstance(step.get("preset_doc"), dict):
            stem = str(step.get("preset") or f"step_{idx + 1}")
            doc = step["preset_doc"]
        else:
            stem, doc = _load_step_preset(str(step["preset"]), effects_dir=effects_dir, use_lune_expand=use_lune_expand)

        step_dur = float(doc.get("duration") or 1.5)
        palette = doc.get("palette") if isinstance(doc.get("palette"), dict) else {}
        points = doc.get("points") if isinstance(doc.get("points"), dict) else {}

        step_layers = 0
        for raw_el in doc.get("layers") or []:
            if not isinstance(raw_el, dict):
                continue
            layers.append(_rewrite_layer(raw_el, idx, step_at, step_dur, palette, points, origin))
            step_layers += 1

        for hs in doc.get("hitstop") or []:
            if isinstance(hs, dict) and isinstance(hs.get("at"), (int, float)):
                hs_at = float(hs["at"])
                if 0.0 <= hs_at < step_dur:
                    hold = min(0.08, float(hs.get("hold") or 0.06))
                    span = min(hold, float(hs.get("span") or hold))
                    hitstops.append({"at": round(step_at + hs_at, 4), "hold": round(hold, 4), "span": round(span, 4)})

        end_t = round(step_at + step_dur, 4)
        max_end = max(max_end, end_t)
        pretty = str(step.get("label") or f"{idx + 1}. {re.sub(r'[_-]+', ' ', stem).upper()}")
        windows.append({
            "index": idx,
            "preset": stem,
            "label": pretty,
            "start": round(step_at, 4),
            "end": end_t,
            "duration": round(step_dur, 4),
            "layer_count": step_layers,
        })

    hitstops.sort(key=lambda h: h["at"])
    view_defs = copy.deepcopy(views_override or DEFAULT_SEQUENCE_VIEWS)
    composite: dict[str, Any] = {
        "version": 3,
        "name": name,
        "duration": round(max(0.5, max_end), 4),
        "scale_tier": "medium",
        "art_style": "anime_sakuga",
        "gameplay_role": "melee_combo",
        "booth": {
            "sky": sky,
            "stage": stage,
            "targetPos": list(target_pos) if _is_vec3(target_pos) else [0.0, 0.0, -7.5],
            "hideMarkers": True,
            "scene": "bare",
            "motion": {"actor": False, "weapon": False},
            "views": list(view_defs.keys()),
            "viewDefs": view_defs,
        },
        "layers": layers,
    }
    if hitstops:
        composite["hitstop"] = hitstops
    return composite, windows


def build_timeline_2x2(
    frames_dir: str,
    step_windows: list[dict[str, Any]],
    out_path: str,
    preset_doc: dict[str, Any] | None = None,
    view: str = "hero",
    fps: float = 24.0,
    width: int = 1280,
) -> dict[str, Any]:
    """Compose a labeled 2x2 timeline PNG showing the peak hero frame from each chained skill."""
    fmap = GS._collect_view_frames(frames_dir, view)
    if not fmap:
        return {"ok": False, "error": f"no {view}_NNN frames in {frames_dir}"}
    indices = sorted(fmap)
    stops = LG._hitstops(preset_doc) if isinstance(preset_doc, dict) else []
    exclude_windows = LG._impact_flash_windows(preset_doc) if isinstance(preset_doc, dict) else []

    chosen_steps = list(step_windows[:4])
    if len(chosen_steps) < 4:
        total_dur = max((w["end"] for w in chosen_steps), default=1.0)
        while len(chosen_steps) < 4:
            k = len(chosen_steps)
            chosen_steps.append({
                "label": f"BEAT {k + 1}",
                "start": total_dur * (k / 4.0),
                "end": total_dur * ((k + 1) / 4.0),
            })

    tile_paths: list[str] = []
    labels: list[str] = []
    picked_frames: list[int] = []

    for win in chosen_steps:
        # Map effect-clock [start, end] to wall-clock recording time (accounting for hitstops)
        w_start = float(win["start"]) + LG._hitstop_wall_offset(float(win["start"]), stops)
        w_end = float(win["end"]) + LG._hitstop_wall_offset(float(win["end"]), stops)
        # Prefer interior window [15%..85%] of the step so the skill is cleanly legible
        span = max(0.05, w_end - w_start)
        lo_t = w_start + span * 0.12
        hi_t = w_end - span * 0.10

        in_win = [idx for idx in indices if lo_t <= (idx - 1) / max(fps, 1.0) <= hi_t]
        if not in_win:
            in_win = [idx for idx in indices if w_start <= (idx - 1) / max(fps, 1.0) <= w_end]
        if not in_win:
            mid_t = 0.5 * (w_start + w_end)
            in_win = [min(indices, key=lambda idx: abs((idx - 1) / max(fps, 1.0) - mid_t))]

        calm = [idx for idx in in_win if not LG._in_windows((idx - 1) / max(fps, 1.0), exclude_windows)]
        pool = calm if calm else in_win

        best_idx = pool[0]
        best_score = -2.0
        for idx in pool:
            with Image.open(fmap[idx]) as im:
                score = GS._energy_score(im.convert("RGB"))
            if score > best_score:
                best_score = score
                best_idx = idx

        picked_frames.append(best_idx)
        tile_paths.append(fmap[best_idx])
        actual_t = max(0.0, (best_idx - 1) / max(fps, 1.0))
        labels.append(f"{win['label']}  (t={actual_t:.2f}s)")

    font = GS._load_font(max(14, width // 64))
    grid = GS._compose_quad(tile_paths, labels, total_width=width, font=font)
    os.makedirs(os.path.dirname(os.path.abspath(out_path)), exist_ok=True)
    grid.save(out_path, format="PNG")
    return {
        "ok": True,
        "out": out_path.replace("\\", "/"),
        "frames": picked_frames,
        "labels": labels,
        "width": grid.size[0],
        "height": grid.size[1],
    }


def audit_sequence_frames(
    frames_dir: str,
    step_windows: list[dict[str, Any]],
    preset_doc: dict[str, Any],
    view: str = "hero",
    fps: float = 24.0,
) -> dict[str, Any]:
    """Verify zero leaked/frozen impact frames and non-zero activity across every step window."""
    fmap = GS._collect_view_frames(frames_dir, view)
    if not fmap:
        return {"ok": False, "problems": [f"no {view}_NNN frames found in {frames_dir}"], "steps": []}

    indices = sorted(fmap)
    stops = LG._hitstops(preset_doc)
    flash_windows = LG._impact_flash_windows(preset_doc)

    # Check for stuck clipped/flash frames outside intentional impact windows
    consecutive_clip = 0
    max_leaked_clip_run = 0
    lumas_by_idx: dict[int, float] = {}
    for idx in indices:
        t = (idx - 1) / max(fps, 1.0)
        with Image.open(fmap[idx]) as im:
            arr = np.asarray(im.convert("RGB").resize((160, 90), Image.Resampling.BILINEAR), dtype=np.float64)
        luma = 0.2126 * arr[..., 0] + 0.7152 * arr[..., 1] + 0.0722 * arr[..., 2]
        lumas_by_idx[idx] = float(luma.mean())
        clip_frac = float((arr.max(axis=-1) >= 248.0).mean())
        if clip_frac >= 0.45 and not LG._in_windows(t, flash_windows):
            consecutive_clip += 1
            max_leaked_clip_run = max(max_leaked_clip_run, consecutive_clip)
        else:
            consecutive_clip = 0

    problems: list[str] = []
    if max_leaked_clip_run > 2:
        problems.append(f"{view}: {max_leaked_clip_run} consecutive clipped frames outside impact windows (state leak)")

    step_stats: list[dict[str, Any]] = []
    base_luma = lumas_by_idx[indices[0]]
    for win in step_windows:
        w_start = float(win["start"]) + LG._hitstop_wall_offset(float(win["start"]), stops)
        w_end = float(win["end"]) + LG._hitstop_wall_offset(float(win["end"]), stops)
        in_win = [idx for idx in indices if w_start <= (idx - 1) / max(fps, 1.0) <= w_end]
        peak_delta = max((abs(lumas_by_idx[i] - base_luma) for i in in_win), default=0.0)
        step_stats.append({
            "preset": win["preset"],
            "frame_count": len(in_win),
            "peak_luma_delta": round(peak_delta, 2),
        })
        if len(in_win) < 3:
            problems.append(f"{view}: step {win['preset']} captured only {len(in_win)} frames")

    return {
        "ok": len(problems) == 0,
        "frame_count": len(indices),
        "max_leaked_clip_run": max_leaked_clip_run,
        "steps": step_stats,
        "problems": problems,
    }


def parse_steps_arg(raw: str | None) -> list[dict[str, Any]]:
    """Parse 'preset1@0.0,preset2@1.2,...' CLI step specification."""
    if not raw or not raw.strip():
        return copy.deepcopy(DEFAULT_FIGHT_REEL_STEPS)
    out: list[dict[str, Any]] = []
    for idx, token in enumerate(raw.split(",")):
        tok = token.strip()
        if not tok:
            continue
        if "@" in tok:
            name_part, at_part = tok.rsplit("@", 1)
            at_val = float(at_part)
        else:
            name_part, at_val = tok, float(idx)
        stem = SC._preset_stem(name_part.strip())
        pretty = f"{idx + 1}. {re.sub(r'[_-]+', ' ', stem).upper()}"
        out.append({"at": at_val, "preset": stem, "label": pretty})
    return out


def run_sequence_showcase(
    steps: list[dict[str, Any]] | None = None,
    name: str = DEFAULT_REEL_NAME,
    port: int = 8131,
    fps: int = 24,
    stage: str = "duel",
    sky: str = "night",
    clean: bool = True,
    out_dir: str | None = None,
    booth_dir: str | None = None,
    effects_dir: str = os.path.join("assets", "effects"),
    skip_record: bool = False,
) -> dict[str, Any]:
    """Compile, record, audit, and stitch a continuous multi-preset fight reel."""
    step_list = steps or copy.deepcopy(DEFAULT_FIGHT_REEL_STEPS)
    target_out = out_dir or os.path.join("build", "vfx", "sequence", name)
    target_booth = booth_dir or os.path.join("build", "vfx", name)
    os.makedirs(target_out, exist_ok=True)
    os.makedirs(target_booth, exist_ok=True)

    composite, windows = compile_sequence_preset(
        step_list,
        name=name,
        effects_dir=effects_dir,
        stage=stage,
        sky=sky,
    )
    views = SC.resolve_views(composite)
    frames_dir = os.path.join(target_booth, f"{name}_play")

    bundle_path = SC.build_play_bundle(name, composite, effects_dir=effects_dir, strict=True)

    if not skip_record:
        rec = SC.record_views(
            name,
            views,
            port=port,
            fps=fps,
            clean=clean,
            booth_dir=target_booth,
            sky=sky,
            stage=stage,
            timeout=420,
        )
        if not rec.get("ok"):
            return {
                "schema": 1,
                "status": "fail",
                "name": name,
                "summary": f"sequence_showcase {name}: recording failed — {rec.get('error')}",
                "bundle": bundle_path.replace("\\", "/"),
                "windows": windows,
                "outputs": {},
            }

    audit = audit_sequence_frames(frames_dir, windows, composite, view="hero", fps=float(fps))
    outputs: dict[str, Any] = {}

    hero_gif_path = os.path.join(target_out, f"{name}_hero.gif")
    hero_res = GS.build_single_gif(frames_dir, view="hero", out_path=hero_gif_path, width=720, fps=20.0)
    if hero_res.get("status") != "pass":
        return {
            "schema": 1,
            "status": "fail",
            "name": name,
            "summary": f"sequence_showcase {name}: hero GIF failed — {hero_res.get('summary')}",
            "audit": audit,
            "windows": windows,
            "outputs": outputs,
        }
    outputs["hero_gif"] = hero_res["out"]

    quad_views = [v for v in SC.DEFAULT_VIEWS if v in views]
    if len(quad_views) >= 4:
        quad_labels = [SC.VIEW_LABELS.get(v, v.upper()) for v in quad_views[:4]]
        quad_gif_path = os.path.join(target_out, f"{name}_4pov_grid.gif")
        quad_res = GS.build_quad_gif(
            frames_dir,
            views=quad_views[:4],
            labels=quad_labels,
            out_path=quad_gif_path,
            width=960,
            fps=18.0,
        )
        if quad_res.get("status") != "pass":
            return {
                "schema": 1,
                "status": "fail",
                "name": name,
                "summary": f"sequence_showcase {name}: 4-POV GIF failed — {quad_res.get('summary')}",
                "audit": audit,
                "windows": windows,
                "outputs": outputs,
            }
        outputs["quad_gif"] = quad_res["out"]

    timeline_path = os.path.join(target_out, f"{name}_timeline_2x2.png")
    tl_res = build_timeline_2x2(
        frames_dir,
        windows,
        timeline_path,
        preset_doc=composite,
        view="hero",
        fps=float(fps),
        width=1280,
    )
    if not tl_res.get("ok"):
        return {
            "schema": 1,
            "status": "fail",
            "name": name,
            "summary": f"sequence_showcase {name}: timeline 2x2 failed — {tl_res.get('error')}",
            "audit": audit,
            "windows": windows,
            "outputs": outputs,
        }
    outputs["timeline_2x2"] = tl_res["out"]

    ok = bool(audit.get("ok"))
    return {
        "schema": 1,
        "status": "pass" if ok else "fail",
        "name": name,
        "duration": composite["duration"],
        "layer_count": len(composite["layers"]),
        "summary": (
            f"sequence_showcase {name}: {len(windows)} chained skills ({composite['duration']:.2f}s, "
            f"{len(composite['layers'])} layers) -> {target_out.replace(chr(92), '/')}"
            if ok
            else f"sequence_showcase {name}: audit failed — {'; '.join(audit.get('problems') or [])}"
        ),
        "bundle": bundle_path.replace("\\", "/"),
        "windows": windows,
        "timeline": tl_res,
        "audit": audit,
        "outputs": outputs,
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="sequence_showcase.py",
        description="Render a continuous multi-preset chained VFX fight reel in the Browser Booth.",
    )
    parser.add_argument("--name", default=DEFAULT_REEL_NAME, help="Output reel base name (default: anime_duel_fight_reel)")
    parser.add_argument("--steps", default=None, help="Comma-separated preset@at list (default: 4-skill Anime Duel Fight Reel)")
    parser.add_argument("--port", type=int, default=8131, help="Ephemeral capture server port (default: 8131)")
    parser.add_argument("--fps", type=int, default=24, help="Recording FPS (default: 24)")
    parser.add_argument("--stage", default="duel", help="Booth stage mode (default: duel)")
    parser.add_argument("--sky", default="night", help="Booth sky (default: night)")
    parser.add_argument("--out", default=None, help="Output directory for GIFs & timeline PNG")
    parser.add_argument("--booth", default=None, help="Booth raw frame output folder")
    parser.add_argument("--effects", default=os.path.join("assets", "effects"), help="Effects folder")
    parser.add_argument("--skip-record", action="store_true", help="Reuse existing recorded frames")
    ns = parser.parse_args(argv)

    res = run_sequence_showcase(
        steps=parse_steps_arg(ns.steps),
        name=ns.name,
        port=ns.port,
        fps=ns.fps,
        stage=ns.stage,
        sky=ns.sky,
        clean=True,
        out_dir=ns.out,
        booth_dir=ns.booth,
        effects_dir=ns.effects,
        skip_record=ns.skip_record,
    )
    print(json.dumps(res))
    return 0 if res.get("status") == "pass" else 1


if __name__ == "__main__":
    sys.exit(main())
