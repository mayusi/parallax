"""showcase.py — 1-command deterministic 4-POV VFX showcase builder for Parallax.

Runs all static parity/validation/taste gates, records all configured POVs
(`hero`, `side`, `front`, `top`) via an ephemeral `capture.py serve` + headless
Edge/Chrome (supporting `--clean` to hide booth debug markers), enforces
`look_gate.py` on every recorded view, and outputs:
  - <out>/<preset>_hero.gif              (smooth animated hero GIF)
  - <out>/<preset>_4pov_grid.gif         (synchronized 2x2 4-POV animated GIF)
  - <out>/<preset>_4pov_peak.png         (high-res static 2x2 4-POV detonation peak)
  - <out>/<preset>_hero_showcase_2x2.png (labeled 4-beat progression montage)
  - <out>/pack_banner_2x2.png            (optional --banner p1,p2,p3,p4 pack montage)

Usage:
  python kit/vfx/showcase.py <preset> [--port 8111] [--out <dir>] [--clean] [--fps 24]
                                      [--skip-record] [--banner p1,p2,p3,p4]
"""

from __future__ import annotations

import argparse
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import time
import urllib.error
import urllib.request
from typing import Any

from PIL import Image, ImageDraw

HERE = os.path.dirname(os.path.abspath(__file__))
if HERE not in sys.path:
    sys.path.insert(0, HERE)

import craft_gate as CG  # noqa: E402
import gif_showcase as GS  # noqa: E402
import judge as JG  # noqa: E402
import look_gate as LG  # noqa: E402
import parity_gate as PG  # noqa: E402
import studio_plate as SP  # noqa: E402

BROWSERS = [
    r"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe",
    r"C:\Program Files\Microsoft\Edge\Application\msedge.exe",
    r"C:\Program Files\Google\Chrome\Application\chrome.exe",
    "/usr/bin/google-chrome",
    "/usr/bin/chromium",
    "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome",
]

DEFAULT_VIEWS = ["hero", "side", "front", "top"]
VIEW_LABELS = {
    "hero": "HERO 3/4",
    "side": "SIDE PROFILE",
    "front": "FRONT BARREL",
    "top": "TOP OVERHEAD",
    "cine": "CINEMATIC",
    "player": "PLAYER POV",
}


def find_browser() -> str | None:
    """Auto-detect local Edge/Chrome/Chromium executable for headless WebGL recording."""
    for path in BROWSERS:
        if os.path.isfile(path):
            return path
    return shutil.which("msedge") or shutil.which("chrome") or shutil.which("chromium")


def _kill_browser(proc: subprocess.Popen[Any], profile_dir: str) -> None:
    try:
        if os.name == "nt":
            subprocess.run(["taskkill", "/F", "/T", "/PID", str(proc.pid)], capture_output=True, check=False)
        else:
            proc.kill()
    except Exception:  # noqa: BLE001
        pass
    tag = os.path.basename(profile_dir)
    if os.name == "nt":
        ps = (
            f"Get-CimInstance Win32_Process | Where-Object {{ $_.CommandLine -like '*{tag}*' -and $_.ProcessId -ne $PID }} | "
            "ForEach-Object { taskkill /F /T /PID $_.ProcessId 2>$null | Out-Null }"
        )
        subprocess.run(["powershell", "-NoProfile", "-NonInteractive", "-Command", ps], capture_output=True, check=False)
    else:
        subprocess.run(["pkill", "-f", tag], capture_output=True, check=False)


def _preset_stem(preset_arg: str) -> str:
    base = os.path.basename(preset_arg)
    return base[:-5] if base.lower().endswith(".json") else base


def _resolve_preset_path(preset_arg: str, effects_dir: str = os.path.join("assets", "effects")) -> str:
    if os.path.isfile(preset_arg):
        return preset_arg
    stem = _preset_stem(preset_arg)
    return os.path.join(effects_dir, f"{stem}.json")


def resolve_views(preset_doc: dict[str, Any]) -> list[str]:
    """Return ordered list of views to record for the preset."""
    booth = preset_doc.get("booth") if isinstance(preset_doc, dict) else None
    if isinstance(booth, dict):
        views = booth.get("views")
        if isinstance(views, list) and views:
            cleaned = [str(v).strip() for v in views if isinstance(v, str) and v.strip()]
            if cleaned:
                return cleaned
        vdefs = booth.get("viewDefs")
        if isinstance(vdefs, dict) and vdefs:
            preferred = [v for v in DEFAULT_VIEWS if v in vdefs]
            if preferred:
                return preferred
            return [str(k) for k in vdefs]
    return list(DEFAULT_VIEWS)


def build_record_url(
    preset_name: str,
    views: list[str],
    port: int,
    fps: int,
    clean: bool = False,
    sky: str | None = None,
    stage: str | None = None,
    studio: bool = False,
    noactor: bool = False,
    orbit: float | None = None,
    subframes: int | None = None,
    shutter: float | None = None,
) -> str:
    """Build the headless browser player recording URL."""
    view_list = ",".join(views)
    first = views[0] if views else "hero"
    url = (
        f"http://127.0.0.1:{port}/lib/index.html"
        f"?name={preset_name}&view={first}&record=1&views={view_list}&fps={fps}"
    )
    if sky:
        url += f"&sky={sky}"
    if stage and stage != "clean":
        url += f"&stage={stage}"
    if clean:
        url += "&clean=1"
    if studio:
        url += "&studio=1"
    if noactor:
        url += "&noactor=1"
    if orbit is not None:
        orbit_val = float(orbit)
        orbit_str = str(int(round(orbit_val))) if abs(orbit_val - round(orbit_val)) < 1e-6 else f"{orbit_val:g}"
        url += f"&orbit={orbit_str}"
    if subframes is not None and int(subframes) > 1:
        sf_val = max(1, int(subframes))
        sh_val = 0.5 if shutter is None else max(0.0, min(1.0, float(shutter)))
        url += f"&subframes={sf_val}&shutter={sh_val:g}"
    return url


def pick_beat_timestamps(preset_doc: dict[str, Any]) -> list[tuple[str, float]]:
    """Select 4 labeled beat timestamps for the 2x2 hero progression showcase."""
    duration = float(preset_doc.get("duration") or 3.0)
    beats_raw = preset_doc.get("beats")
    parsed: list[tuple[float, str, float]] = []

    if isinstance(beats_raw, dict):
        for name, val in beats_raw.items():
            t0: float | None = None
            span = 0.35
            if isinstance(val, (int, float)) and not isinstance(val, bool):
                t0 = float(val)
            elif isinstance(val, list) and val and isinstance(val[0], (int, float)):
                t0 = float(val[0])
                if len(val) >= 2 and isinstance(val[1], (int, float)):
                    span = max(0.05, float(val[1]))
            if t0 is not None:
                parsed.append((t0, str(name), span))
    elif isinstance(beats_raw, list):
        for idx, row in enumerate(beats_raw):
            if isinstance(row, dict) and isinstance(row.get("t"), (int, float)):
                span = float(row.get("len") or 0.35)
                parsed.append((float(row["t"]), str(row.get("beat") or f"beat_{idx + 1}"), span))

    parsed.sort(key=lambda item: item[0])
    if parsed:
        # Pick up to 4 evenly distributed beats, sampling slightly into each beat so action is visible.
        if len(parsed) > 4:
            picks = [round(k * (len(parsed) - 1) / 3) for k in range(4)]
            chosen = [parsed[i] for i in picks]
        else:
            chosen = list(parsed)
        out: list[tuple[str, float]] = []
        for idx, (t0, name, span) in enumerate(chosen):
            next_t = chosen[idx + 1][0] if idx + 1 < len(chosen) else duration
            window = max(0.1, min(span, next_t - t0)) if next_t > t0 else max(0.1, span)
            sample_t = min(max(0.0, t0 + window * 0.45), max(0.0, duration - 0.05))
            pretty = re.sub(r"[_-]+", " ", name).strip().upper()
            out.append((f"BEAT {idx + 1}: {pretty}", round(sample_t, 3)))
        while len(out) < 4:
            frac = (len(out) + 0.5) / 4.0
            t_fill = round(duration * frac, 3)
            out.append((f"BEAT {len(out) + 1}", t_fill))
        return out[:4]

    defaults = [("BEAT 1: ANTICIPATION", 0.15), ("BEAT 2: BUILDUP", 0.38), ("BEAT 3: PEAK", 0.55), ("BEAT 4: AFTERGLOW", 0.80)]
    return [(lbl, round(duration * frac, 3)) for lbl, frac in defaults]


def _closest_frame_path(frame_map: dict[int, str], target_t: float, fps: float) -> tuple[int, str]:
    indices = sorted(frame_map)
    want_idx = max(1, int(round(target_t * max(fps, 1.0))) + 1)
    best = min(indices, key=lambda idx: abs(idx - want_idx))
    return best, frame_map[best]


def build_hero_beats_2x2(
    frames_dir: str,
    preset_doc: dict[str, Any],
    out_path: str,
    view: str = "hero",
    fps: float = 24.0,
    width: int = 1280,
) -> dict[str, Any]:
    """Compose a sleek labeled 4-beat 2x2 showcase PNG from recorded frames."""
    frame_map = GS._collect_view_frames(frames_dir, view)
    if not frame_map:
        return {"ok": False, "error": f"no {view}_NNN frames in {frames_dir}"}
    beats = pick_beat_timestamps(preset_doc)
    tile_paths: list[str] = []
    labels: list[str] = []
    picked_frames: list[int] = []
    for title, t_val in beats:
        idx, path = _closest_frame_path(frame_map, t_val, fps)
        picked_frames.append(idx)
        tile_paths.append(path)
        actual_t = max(0.0, (idx - 1) / max(fps, 1.0))
        labels.append(f"{title}  (t={actual_t:.2f}s)")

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


def _find_peak_image_for_item(item: str, booth_dir: str, showcase_root: str) -> tuple[str, str] | None:
    """Resolve a banner item (image path or preset name) -> (image_path, badge_label)."""
    if os.path.isfile(item) and item.lower().endswith((".png", ".jpg", ".jpeg")):
        stem = os.path.splitext(os.path.basename(item))[0]
        label = re.sub(r"[_-]+", " ", stem).strip().upper()
        return item, label

    stem = _preset_stem(item)
    label = re.sub(r"[_-]+", " ", stem).strip().upper()

    # Prefer recorded peak hero frame (clean single shot per cell) if present.
    play_frames = os.path.join(booth_dir, f"{stem}_play")
    fmap = GS._collect_view_frames(play_frames, "hero")
    if fmap:
        best_path = None
        best_score = -2.0
        for idx in sorted(fmap):
            with Image.open(fmap[idx]) as im:
                score = GS._energy_score(im.convert("RGB"))
            if score > best_score:
                best_score = score
                best_path = fmap[idx]
        if best_path:
            return best_path, label

    # Fallback: showcase peak PNG if present.
    for cand in (
        os.path.join(showcase_root, stem, f"{stem}_4pov_peak.png"),
        os.path.join(showcase_root, f"{stem}_4pov_peak.png"),
    ):
        if os.path.isfile(cand):
            return cand, label
    return None


def _pick_peak_frame_path(
    frames_dir: str,
    view: str = "hero",
    exclude_windows: list[tuple[float, float]] | None = None,
    fps: float = 24.0,
    allowed_indices: set[int] | None = None,
) -> tuple[int, str] | None:
    """Pick the highest-energy (non-impact-flash) frame path for a recorded view."""
    fmap = GS._collect_view_frames(frames_dir, view)
    if not fmap:
        return None
    indices = sorted(fmap)
    if allowed_indices:
        common = [idx for idx in indices if idx in allowed_indices]
        if common:
            indices = common
    if exclude_windows:
        calm = [idx for idx in indices if not LG._in_windows(max(0.0, (idx - 1) / max(fps, 1.0)), exclude_windows)]
        if calm:
            indices = calm
    best_idx = None
    best_path = None
    best_score = -2.0
    for idx in indices:
        with Image.open(fmap[idx]) as im:
            score = GS._energy_score(im.convert("RGB"))
        if score > best_score:
            best_score = score
            best_idx = idx
            best_path = fmap[idx]
    if best_idx is None or best_path is None:
        return None
    return best_idx, best_path


def build_night_vs_day_strip(
    night_frames_dir: str,
    day_frames_dir: str,
    out_path: str,
    view: str = "hero",
    left_label: str = "NIGHT SKY",
    right_label: str = "DAYLIGHT SKY",
    width: int = 1280,
    preset_doc: dict[str, Any] | None = None,
    fps: float = 24.0,
) -> dict[str, Any]:
    """Compose a sleek labeled side-by-side Night vs. Daylight strip synced to the exact same non-impact peak frame."""
    day_map = GS._collect_view_frames(day_frames_dir, view)
    if not day_map:
        return {"ok": False, "error": f"no {view}_NNN frames in {day_frames_dir}"}
    exclude_windows = LG._impact_flash_windows(preset_doc) if isinstance(preset_doc, dict) else None
    night_pick = _pick_peak_frame_path(
        night_frames_dir,
        view=view,
        exclude_windows=exclude_windows,
        fps=fps,
        allowed_indices=set(day_map),
    )
    if not night_pick:
        return {"ok": False, "error": f"no {view}_NNN frames in {night_frames_dir}"}
    peak_idx, night_path = night_pick
    day_idx = peak_idx if peak_idx in day_map else min(day_map, key=lambda idx: abs(idx - peak_idx))
    day_path = day_map[day_idx]

    pad = 8
    tile_w = max(160, (int(width) - pad * 3) // 2)
    with Image.open(night_path) as im_n, Image.open(day_path) as im_d:
        n_rgb = im_n.convert("RGB")
        d_rgb = im_d.convert("RGB")
        aspect = n_rgb.size[1] / max(n_rgb.size[0], 1)
        tile_h = max(90, int(round(tile_w * aspect)))
        n_res = n_rgb.resize((tile_w, tile_h), Image.Resampling.LANCZOS)
        d_res = d_rgb.resize((tile_w, tile_h), Image.Resampling.LANCZOS)

    total_w = tile_w * 2 + pad * 3
    total_h = tile_h + pad * 2
    canvas = Image.new("RGB", (total_w, total_h), (12, 13, 18))
    canvas.paste(n_res, (pad, pad))
    canvas.paste(d_res, (pad * 2 + tile_w, pad))

    draw = ImageDraw.Draw(canvas, "RGBA")
    font = GS._load_font(max(14, total_w // 68))
    t_sync = max(0.0, (peak_idx - 1) / max(fps, 1.0))
    for x0, lbl in ((pad, f"{left_label}  (t={t_sync:.2f}s)"), (pad * 2 + tile_w, f"{right_label}  (t={t_sync:.2f}s)")):
        bbox = draw.textbbox((0, 0), lbl, font=font)
        tw = bbox[2] - bbox[0]
        th = bbox[3] - bbox[1]
        bx0, by0 = x0 + 10, pad + 10
        draw.rounded_rectangle(
            [bx0, by0, bx0 + tw + 18, by0 + th + 12],
            radius=6,
            fill=(10, 12, 18, 195),
            outline=(235, 240, 255, 110),
            width=1,
        )
        draw.text((bx0 + 9, by0 + 5), lbl, fill=(245, 248, 255, 255), font=font)

    os.makedirs(os.path.dirname(os.path.abspath(out_path)), exist_ok=True)
    canvas.save(out_path, format="PNG")
    return {
        "ok": True,
        "out": out_path.replace("\\", "/"),
        "synced_frame": peak_idx,
        "night_frame": peak_idx,
        "day_frame": day_idx,
        "width": canvas.size[0],
        "height": canvas.size[1],
    }


def build_pack_banner(
    items: list[str],
    out_path: str,
    booth_dir: str = os.path.join("build", "vfx", "booth"),
    showcase_root: str = os.path.join("build", "vfx", "showcase"),
    width: int = 1600,
) -> dict[str, Any]:
    """Compose a 2x2 pack banner PNG from 4 preset names or image paths."""
    if len(items) != 4:
        return {"ok": False, "error": f"--banner requires exactly 4 presets/images (got {len(items)})"}
    tile_paths: list[str] = []
    labels: list[str] = []
    for item in items:
        found = _find_peak_image_for_item(item, booth_dir=booth_dir, showcase_root=showcase_root)
        if not found:
            return {"ok": False, "error": f"could not locate frames or image for banner item {item!r}"}
        tile_paths.append(found[0])
        labels.append(found[1])

    font = GS._load_font(max(16, width // 68))
    grid = GS._compose_quad(tile_paths, labels, total_width=width, font=font)
    os.makedirs(os.path.dirname(os.path.abspath(out_path)), exist_ok=True)
    grid.save(out_path, format="PNG")
    return {
        "ok": True,
        "out": out_path.replace("\\", "/"),
        "labels": labels,
        "width": grid.size[0],
        "height": grid.size[1],
    }


def _run_lune_expand(preset_name: str, check: bool = False) -> tuple[bool, str]:
    lune_bin = shutil.which("lune") or "lune"
    args = [lune_bin, "run", "kit", "vfx", "expand", preset_name]
    if check:
        args.append("--check")
    try:
        res = subprocess.run(args, capture_output=True, text=True, timeout=120, encoding="utf-8", errors="replace")
    except (OSError, subprocess.SubprocessError) as exc:
        return False, str(exc)
    out_text = (res.stdout or "").strip()
    err_text = (res.stderr or "").strip()
    if res.returncode != 0:
        detail = err_text if err_text else out_text
        if err_text and out_text and err_text not in out_text:
            detail = f"{err_text}\n{out_text}"
        return False, detail
    return True, out_text or err_text


def _run_director_lint(preset_name: str) -> tuple[bool, dict[str, Any]]:
    director_py = os.path.join(HERE, "director.py")
    try:
        res = subprocess.run(
            [sys.executable, director_py, "lint", preset_name],
            capture_output=True,
            text=True,
            timeout=120,
            encoding="utf-8",
            errors="replace",
        )
    except (OSError, subprocess.SubprocessError) as exc:
        return False, {"status": "fail", "summary": str(exc)}
    lines = [ln for ln in (res.stdout or "").splitlines() if ln.strip()]
    if lines:
        try:
            verdict = json.loads(lines[-1])
            return res.returncode == 0 and verdict.get("status") != "fail", verdict
        except ValueError:
            pass
    return res.returncode == 0, {"status": "pass" if res.returncode == 0 else "fail", "summary": (res.stderr or res.stdout or "").strip()[-300:]}


def _load_scene_doc(scene_name: Any) -> dict[str, Any] | None:
    """Load kit/vfx/scenes/<name>.json for named booth.scene values (ignoring 'bare')."""
    if not isinstance(scene_name, str):
        return None
    clean_name = scene_name.strip()
    if not clean_name or clean_name == "bare":
        return None
    scene_path = os.path.join(HERE, "scenes", f"{clean_name}.json")
    if not os.path.isfile(scene_path):
        return None
    try:
        doc = json.load(open(scene_path, encoding="utf-8"))
        return doc if isinstance(doc, dict) else None
    except (OSError, ValueError):
        return None


def find_missing_bundle_assets(bundle: dict[str, Any]) -> list[str]:
    """Return sorted list of referenced fractures/seq/fields/points/shells missing from a play bundle."""
    preset = bundle.get("preset") if isinstance(bundle, dict) else None
    layers = preset.get("layers") if isinstance(preset, dict) else None
    if not isinstance(layers, list):
        return []
    have_fractures = bundle.get("fractures") if isinstance(bundle.get("fractures"), dict) else {}
    have_seq = bundle.get("seq") if isinstance(bundle.get("seq"), dict) else {}
    have_fields = bundle.get("fields") if isinstance(bundle.get("fields"), dict) else {}
    have_points = bundle.get("points") if isinstance(bundle.get("points"), dict) else {}
    have_shells = bundle.get("shells") if isinstance(bundle.get("shells"), dict) else {}

    missing: set[str] = set()
    for el in layers:
        if not isinstance(el, dict):
            continue
        sh_name = el.get("shell")
        if isinstance(sh_name, str) and sh_name and sh_name not in have_shells:
            missing.add(f"shells/{sh_name}.obj")
        pieces_name = el.get("pieces")
        if isinstance(pieces_name, str) and pieces_name and pieces_name not in have_fractures:
            missing.add(f"fractures/{pieces_name}.json")
        params = el.get("params")
        seq_name = None
        if el.get("shape") in ("seq", "links"):
            if isinstance(params, dict) and isinstance(params.get("seq"), str):
                seq_name = params["seq"]
            elif isinstance(el.get("seq"), str):
                seq_name = el["seq"]
        if seq_name and seq_name not in have_seq:
            missing.add(f"seq/{seq_name}.json")
        fld = el.get("field")
        fname = fld.get("name") if isinstance(fld, dict) else (fld if isinstance(fld, str) else None)
        if isinstance(fname, str) and fname and fname not in have_fields:
            missing.add(f"fields/{fname}.json")
        cloud = el.get("cloud")
        cname = cloud.get("name") if isinstance(cloud, dict) else (cloud if isinstance(cloud, str) else None)
        if isinstance(cname, str) and cname and cname not in have_points:
            missing.add(f"points/{cname}.json")
    return sorted(missing)


def build_play_bundle(
    preset_name: str,
    expanded_preset: dict[str, Any],
    effects_dir: str = os.path.join("assets", "effects"),
    play_dir: str = os.path.join("build", "vfx", "play"),
    build_root: str = "build",
    strict: bool = False,
) -> str:
    """Write build/vfx/play/<preset>.json with textures, views, scene, motion, calibration, shells, fractures, seq, fields, and points."""
    os.makedirs(play_dir, exist_ok=True)
    textures: dict[str, Any] = {}
    tex_reg_path = os.path.join(effects_dir, "_textures.json")
    if os.path.isfile(tex_reg_path):
        try:
            reg = json.load(open(tex_reg_path, encoding="utf-8"))
            if isinstance(reg, dict):
                tex_dir = os.path.join(build_root, "textures")
                for key, val in reg.items():
                    if key.startswith("_") or not isinstance(val, dict):
                        continue
                    tex_entry: dict[str, Any] = {"url": f"/textures/{key}.png", "grid": val.get("grid", 1)}
                    nf = val.get("normal_file")
                    if isinstance(nf, str) and nf.strip():
                        nf_base = os.path.basename(nf.strip())
                        if os.path.isfile(os.path.join(tex_dir, nf_base)) or os.path.isfile(nf.strip()):
                            tex_entry["normalUrl"] = f"/textures/{nf_base}"
                    rf = val.get("roughness_file")
                    if isinstance(rf, str) and rf.strip():
                        rf_base = os.path.basename(rf.strip())
                        if os.path.isfile(os.path.join(tex_dir, rf_base)) or os.path.isfile(rf.strip()):
                            tex_entry["roughnessUrl"] = f"/textures/{rf_base}"
                    textures[key] = tex_entry
        except (OSError, ValueError):
            pass

    # Ensure any shader utility texture referenced via uvDistort.map / refract.map / alphaCutout.map is served in bundle
    tex_dir = os.path.join(build_root, "textures")
    for el in expanded_preset.get("layers") or []:
        if not isinstance(el, dict):
            continue
        for shader_key in ("uvDistort", "refract", "alphaCutout"):
            cfg = el.get(shader_key)
            if isinstance(cfg, dict):
                mkey = cfg.get("map")
                if isinstance(mkey, str) and mkey.strip() and mkey.strip() not in textures:
                    mk = mkey.strip()
                    if os.path.isfile(os.path.join(tex_dir, f"{mk}.png")):
                        textures[mk] = {"url": f"/textures/{mk}.png", "grid": 1}

    views: dict[str, Any] = {}
    views_path = os.path.join(HERE, "views.json")
    if os.path.isfile(views_path):
        try:
            raw_views = json.load(open(views_path, encoding="utf-8"))
            if isinstance(raw_views, dict):
                views.update({k: v for k, v in raw_views.items() if not k.startswith("_")})
        except (OSError, ValueError):
            pass
    booth = expanded_preset.get("booth") if isinstance(expanded_preset.get("booth"), dict) else {}
    scene_doc = _load_scene_doc(booth.get("scene"))
    if isinstance(scene_doc, dict) and isinstance(scene_doc.get("views"), dict):
        views.update(scene_doc["views"])
    if isinstance(booth.get("viewDefs"), dict):
        views.update(booth["viewDefs"])

    shells: dict[str, Any] = {}
    shell_reg_path = os.path.join(effects_dir, "_shells.json")
    shell_reg: dict[str, Any] = {}
    if os.path.isfile(shell_reg_path):
        try:
            doc = json.load(open(shell_reg_path, encoding="utf-8"))
            if isinstance(doc, dict) and isinstance(doc.get("shells"), dict):
                shell_reg = doc["shells"]
        except (OSError, ValueError):
            pass

    needed_shells = {
        el.get("shell")
        for el in (expanded_preset.get("layers") or [])
        if isinstance(el, dict) and isinstance(el.get("shell"), str) and el.get("shell")
    }
    for sh_name in sorted(needed_shells):
        entry = shell_reg.get(sh_name) if isinstance(shell_reg.get(sh_name), dict) else {}
        raw_cands: list[str] = []
        for k in ("obj", "file"):
            if isinstance(entry.get(k), str) and entry[k]:
                raw_cands.append(entry[k])
        raw_cands.extend([
            os.path.join(build_root, "vfxshells", f"{sh_name}.obj"),
            os.path.join(build_root, "shells", f"{sh_name}.obj"),
        ])
        seen_cands: set[str] = set()
        for cand in raw_cands:
            norm = os.path.normpath(cand)
            if norm in seen_cands:
                continue
            seen_cands.add(norm)
            if os.path.isfile(cand):
                try:
                    obj_text = open(cand, encoding="utf-8").read()
                    shells[sh_name] = {"obj": obj_text, "pivot": entry.get("pivot")}
                    break
                except OSError:
                    continue

    calibration = None
    cal_path = os.path.join(effects_dir, "_calibrated.json")
    if os.path.isfile(cal_path):
        try:
            calibration = json.load(open(cal_path, encoding="utf-8"))
        except (OSError, ValueError):
            calibration = None

    # Bundle referenced fracture.py Voronoi slabs, meshseq/cloth/sand/soft/geonodes sequences, point clouds, and vector fields
    fractures: dict[str, Any] = {}
    seq_meshes: dict[str, Any] = {}
    points_clouds: dict[str, Any] = {}
    fields_map: dict[str, Any] = {}

    def _load_first_valid_json(candidates: list[str], validator: Any) -> Any | None:
        for cand in candidates:
            if os.path.isfile(cand):
                try:
                    doc = json.load(open(cand, encoding="utf-8"))
                except (OSError, ValueError):
                    continue
                if validator(doc):
                    return doc
        return None

    for el in expanded_preset.get("layers") or []:
        if not isinstance(el, dict):
            continue
        pieces_name = el.get("pieces")
        if isinstance(pieces_name, str) and pieces_name and pieces_name not in fractures:
            doc = _load_first_valid_json(
                [
                    os.path.join(effects_dir, "fractures", f"{pieces_name}.json"),
                    os.path.join(effects_dir, "meshes", f"{pieces_name}.json"),
                    os.path.join(build_root, "vfx", "fracture", f"{pieces_name}.json"),
                    os.path.join(build_root, "meshes", f"{pieces_name}.json"),
                ],
                lambda d: isinstance(d, dict) and isinstance(d.get("pieces"), list),
            )
            if doc is not None:
                fractures[pieces_name] = doc

        params = el.get("params")
        sname = None
        if el.get("shape") in ("seq", "links"):
            if isinstance(params, dict) and isinstance(params.get("seq"), str):
                sname = params["seq"]
            elif isinstance(el.get("seq"), str):
                sname = el["seq"]
        if sname and sname not in seq_meshes:
            doc = _load_first_valid_json(
                [
                    os.path.join(effects_dir, "seq", f"{sname}.json"),
                    os.path.join(effects_dir, "meshes", f"{sname}.json"),
                    os.path.join(build_root, "meshes", f"{sname}.json"),
                    os.path.join(build_root, "vfx", "seq", f"{sname}.json"),
                ],
                lambda d: isinstance(d, dict) and isinstance(d.get("frames"), list),
            )
            if doc is not None:
                seq_meshes[sname] = doc

        cloud = el.get("cloud")
        cname = cloud.get("name") if isinstance(cloud, dict) else (cloud if isinstance(cloud, str) else None)
        if isinstance(cname, str) and cname and cname not in points_clouds:
            doc = _load_first_valid_json(
                [
                    os.path.join(effects_dir, "points", f"{cname}.json"),
                    os.path.join(build_root, "vfx", "points", f"{cname}.json"),
                ],
                lambda d: isinstance(d, dict) and isinstance(d.get("points"), list) and len(d["points"]) > 0,
            )
            if doc is not None:
                points_clouds[cname] = doc

        fld = el.get("field")
        fname = fld.get("name") if isinstance(fld, dict) else (fld if isinstance(fld, str) else None)
        if isinstance(fname, str) and fname and fname not in fields_map:
            doc = _load_first_valid_json(
                [
                    os.path.join(effects_dir, "fields", f"{fname}.json"),
                    os.path.join(build_root, "vfx", "fields", f"{fname}.json"),
                ],
                lambda d: isinstance(d, dict) and isinstance(d.get("elements"), list) and len(d["elements"]) > 0,
            )
            if doc is not None:
                fields_map[fname] = doc

    bundle: dict[str, Any] = {
        "name": preset_name,
        "preset": expanded_preset,
        "textures": textures,
        "sounds": {},
        "views": views,
        "motion": booth.get("motion") or {},
        "shells": shells,
        "fractures": fractures,
        "seq": seq_meshes,
        "points": points_clouds,
        "fields": fields_map,
        "calibration": calibration,
        "sky": str(booth.get("sky") or "night").strip().lower(),
    }
    if scene_doc is not None:
        bundle["scene"] = scene_doc
    if strict:
        missing = find_missing_bundle_assets(bundle)
        if missing:
            raise FileNotFoundError(f"missing bundle asset(s) for {preset_name}: {', '.join(missing)}")
    out_path = os.path.join(play_dir, f"{preset_name}.json")
    with open(out_path, "w", encoding="utf-8", newline="\n") as fh:
        json.dump(bundle, fh)
    return out_path


def _wait_for_ping(port: int, proc: subprocess.Popen[Any], timeout: float = 30.0) -> bool:
    deadline = time.time() + timeout
    url = f"http://127.0.0.1:{port}/ping"
    while time.time() < deadline:
        if proc.poll() is not None:
            return False
        try:
            with urllib.request.urlopen(url, timeout=1.5) as resp:
                if resp.status == 200:
                    return True
        except (OSError, urllib.error.URLError):
            pass
        time.sleep(0.25)
    return False


def record_views(
    preset_name: str,
    views: list[str],
    port: int = 8111,
    fps: int = 24,
    clean: bool = False,
    booth_dir: str = os.path.join("build", "vfx", "booth"),
    timeout: int = 300,
    sky: str | None = None,
    run_name: str | None = None,
    stage: str | None = None,
    studio: bool = False,
    noactor: bool = False,
    orbit: float | None = None,
    subframes: int | None = None,
    shutter: float | None = None,
) -> dict[str, Any]:
    """Start ephemeral capture.py serve and record all views via headless Edge/Chrome."""
    browser_bin = find_browser()
    if not browser_bin:
        return {"ok": False, "error": "no headless Edge/Chrome browser found"}

    capture_py = os.path.join(HERE, "capture.py")
    actual_run = run_name or f"{preset_name}_play"
    srv = subprocess.Popen(
        [
            sys.executable,
            capture_py,
            "serve",
            "--name",
            actual_run,
            "--preset",
            preset_name,
            "--port",
            str(port),
            "--out",
            booth_dir,
            "--fps",
            str(fps),
        ],
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
        encoding="utf-8",
        errors="replace",
    )
    if not _wait_for_ping(port, srv):
        err = ""
        try:
            _, stderr = srv.communicate(timeout=5)
            err = (stderr or "").strip()[-300:]
        except Exception:  # noqa: BLE001
            srv.kill()
        return {"ok": False, "error": f"capture server failed to start on port {port}: {err}"}

    url = build_record_url(
        preset_name,
        views,
        port=port,
        fps=fps,
        clean=clean,
        sky=sky,
        stage=stage,
        studio=studio,
        noactor=noactor,
        orbit=orbit,
        subframes=subframes,
        shutter=shutter,
    )
    prof = tempfile.mkdtemp(prefix="showcase_br_")
    br = subprocess.Popen(
        [
            browser_bin,
            "--headless=new",
            "--ignore-gpu-blocklist",
            "--enable-webgl",
            "--use-angle=d3d11",
            "--enable-unsafe-swiftshader",
            "--window-size=1280,720",
            "--autoplay-policy=no-user-gesture-required",
            "--mute-audio",
            "--no-first-run",
            "--disable-background-timer-throttling",
            "--disable-renderer-backgrounding",
            "--disable-backgrounding-occluded-windows",
            f"--user-data-dir={prof}",
            url,
        ],
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )
    try:
        stdout, stderr = srv.communicate(timeout=timeout)
    except subprocess.TimeoutExpired:
        if os.name == "nt":
            subprocess.run(["taskkill", "/F", "/T", "/PID", str(srv.pid)], capture_output=True, check=False)
        else:
            srv.kill()
        return {"ok": False, "error": f"recording timed out after {timeout}s for {url}"}
    finally:
        _kill_browser(br, prof)
        time.sleep(0.5)
        shutil.rmtree(prof, ignore_errors=True)

    lines = [ln for ln in (stdout or "").splitlines() if ln.strip()]
    capture_verdict = None
    if lines:
        try:
            capture_verdict = json.loads(lines[-1])
        except ValueError:
            pass
    ok = srv.returncode == 0 and (capture_verdict is None or capture_verdict.get("status") == "pass")
    return {
        "ok": ok,
        "url": url,
        "frames_dir": os.path.join(booth_dir, actual_run).replace("\\", "/"),
        "capture": capture_verdict,
        "error": None if ok else ((stderr or stdout or "capture failed").strip()[-300:]),
    }


def build_details_1to1(
    frames_dir: str,
    preset_doc: dict[str, Any],
    out_path: str,
    view: str = "hero",
    fps: float = 24.0,
    cell: int = 640,
) -> dict[str, Any]:
    """Compose a 2x2 1:1 zoomed detail crop sheet of the 4 key beats using judge.detail_crop."""
    fmap = GS._collect_view_frames(frames_dir, view)
    if not fmap:
        return {"ok": False, "error": f"no {view}_NNN frames in {frames_dir}"}
    indices = sorted(fmap)
    n = len(indices)
    fracs = (("BEAT 1 (20%)", 0.20), ("BEAT 2 (45%)", 0.45), ("BEAT 3 (70%)", 0.70), ("BEAT 4 (90%)", 0.90))
    picks: list[tuple[str, float, str]] = []
    for lbl, f in fracs:
        idx = indices[max(0, min(n - 1, int(round(f * (n - 1)))))]
        t_s = max(0.0, (idx - 1) / max(fps, 1.0))
        picks.append((lbl, t_s, fmap[idx]))

    pad = 8
    tile_w = int(cell)
    tile_h = int(round(tile_w * 9 / 16))
    canvas = Image.new("RGB", (tile_w * 2 + pad * 3, tile_h * 2 + pad * 3), (12, 13, 18))
    draw = ImageDraw.Draw(canvas, "RGBA")
    font = GS._load_font(max(14, tile_w // 38))

    with tempfile.TemporaryDirectory(prefix="vfx_detail1to1_") as tmp:
        for i, (lbl, t_s, src_path) in enumerate(picks):
            dst = os.path.join(tmp, f"d_{i}.png")
            cropped_name = JG.detail_crop(src_path, dst, size=tile_w)
            crop_path = os.path.join(tmp, cropped_name) if cropped_name else src_path
            with Image.open(crop_path) as im:
                rgb = im.convert("RGB")
                k = min(tile_w / max(rgb.width, 1), tile_h / max(rgb.height, 1))
                res = rgb.resize((max(1, int(round(rgb.width * k))), max(1, int(round(rgb.height * k)))), Image.Resampling.LANCZOS)
            col, row = i % 2, i // 2
            x0 = pad + col * (tile_w + pad)
            y0 = pad + row * (tile_h + pad)
            canvas.paste(res, (x0 + (tile_w - res.width) // 2, y0 + (tile_h - res.height) // 2))
            tag = f"{lbl}  t={t_s:.2f}s (1:1 ZOOM)"
            bbox = draw.textbbox((0, 0), tag, font=font)
            tw, th = bbox[2] - bbox[0], bbox[3] - bbox[1]
            draw.rounded_rectangle([x0 + 8, y0 + 8, x0 + tw + 22, y0 + th + 18], radius=5, fill=(10, 12, 18, 200), outline=(235, 240, 255, 110), width=1)
            draw.text((x0 + 15, y0 + 12), tag, fill=(245, 248, 255, 255), font=font)

    os.makedirs(os.path.dirname(os.path.abspath(out_path)), exist_ok=True)
    canvas.save(out_path, format="PNG")
    return {"ok": True, "out": out_path.replace("\\", "/"), "width": canvas.width, "height": canvas.height}


def _pick_studio_beats(
    dark_frames_dir: str,
    light_frames_dir: str | None,
    preset_doc: dict[str, Any],
    view: str = "hero",
    fps: float = 24.0,
) -> dict[str, Any]:
    """Select studio hero peak, onset/climax/resolve dark beats, and synced studio light frame."""
    dark_map = GS._collect_view_frames(dark_frames_dir, view)
    if not dark_map:
        return {"ok": False, "error": f"no {view}_NNN frames in {dark_frames_dir}"}

    light_map = GS._collect_view_frames(light_frames_dir, view) if light_frames_dir else {}
    indices = sorted(dark_map)
    n = len(indices)

    exclude_windows = LG._impact_flash_windows(preset_doc) if isinstance(preset_doc, dict) else None
    peak_pick = SP.select_climax_hero_frame(
        dark_map,
        preset_doc=preset_doc,
        fps=fps,
        exclude_windows=exclude_windows,
    )
    if not peak_pick:
        peak_pick = _pick_peak_frame_path(
            dark_frames_dir,
            view=view,
            exclude_windows=exclude_windows,
            fps=fps,
        )
    if peak_pick:
        climax_idx, hero_path = peak_pick
    else:
        climax_idx = indices[n // 2]
        hero_path = dark_map[climax_idx]

    peak_pos = indices.index(climax_idx) if climax_idx in indices else (n // 2)
    if n >= 3:
        onset_pos = max(0, min(peak_pos - 1, int(round(peak_pos * 0.42)))) if peak_pos >= 1 else 0
        if onset_pos == 0 and peak_pos >= 2:
            onset_pos = max(1, int(round(peak_pos * 0.45)))
        resolve_pos = min(n - 1, max(peak_pos + 1, int(round(peak_pos + (n - 1 - peak_pos) * 0.58))))
    else:
        onset_pos = 0
        resolve_pos = n - 1

    onset_idx = indices[onset_pos]
    resolve_idx = indices[resolve_pos]

    if light_map:
        light_idx = climax_idx if climax_idx in light_map else min(light_map, key=lambda i: abs(i - climax_idx))
        light_path: str | None = light_map[light_idx]
    else:
        light_path = None

    return {
        "ok": True,
        "hero_path": hero_path,
        "ordered_paths": [dark_map[i] for i in indices],
        "beat_entries": [
            ("01 · ONSET", dark_map[onset_idx]),
            ("02 · CLIMAX", dark_map[climax_idx]),
            ("03 · RESOLVE", dark_map[resolve_idx]),
        ],
        "light_path": light_path,
        "indices": {"onset": onset_idx, "climax": climax_idx, "resolve": resolve_idx},
    }


def _has_hero_camera_path(preset_doc: dict[str, Any] | None, view: str = "hero") -> bool:
    """Return True when the preset authors a dynamic cinematic camera `path` for `view` (or `hero`)."""
    if not isinstance(preset_doc, dict):
        return False
    booth = preset_doc.get("booth")
    if not isinstance(booth, dict):
        return False
    vdefs = booth.get("viewDefs")
    if not isinstance(vdefs, dict):
        return False
    for key in (view, "hero"):
        vd = vdefs.get(key)
        if isinstance(vd, dict):
            path = vd.get("path")
            if (isinstance(path, list) and len(path) >= 2) or (isinstance(path, dict) and bool(path)):
                return True
    return False


def _studio_plate_copy(preset_name: str, preset_doc: dict[str, Any], n_frames: int, fps: float, orbit_deg: float) -> tuple[str, str, str]:
    """Format clean ArtStation title, metaphor-driven subtitle, and technical telemetry line for a studio plate."""
    raw_title = preset_doc.get("title") if isinstance(preset_doc, dict) else None
    title = str(raw_title).strip() if isinstance(raw_title, str) and raw_title.strip() else re.sub(r"[_-]+", " ", preset_name).strip()
    subtitle = SP.resolve_plate_subtitle(preset_doc)
    dur = float(preset_doc.get("duration") or 0.0)
    n_layers = len(preset_doc.get("layers") or []) if isinstance(preset_doc, dict) else 0
    orbit_str = str(int(round(orbit_deg))) if abs(orbit_deg - round(orbit_deg)) < 1e-6 else f"{orbit_deg:g}"
    fps_val = float(fps)
    fps_str = str(int(round(fps_val))) if abs(fps_val - round(fps_val)) < 0.05 else f"{fps_val:.1f}"
    metrics = f"DUR {dur:.2f}s  ·  {n_layers} LAYERS  ·  {n_frames} FRAMES @ {fps_str} FPS  ·  ORBIT {orbit_str}°  ·  ROBLOX PARITY"
    return title.upper(), subtitle, metrics


def run_showcase(
    preset_arg: str | None,
    port: int = 8111,
    out_dir: str | None = None,
    clean: bool = False,
    fps: int = 24,
    skip_record: bool = False,
    banner: list[str] | None = None,
    effects_dir: str = os.path.join("assets", "effects"),
    booth_dir: str = os.path.join("build", "vfx", "booth"),
    skies: list[str] | None = None,
    craft_gate: bool = True,
    studio: bool = False,
    orbit: float | None = None,
    studio_fps: float | None = None,
    shutter: float | None = None,
    subframes: int | None = None,
    studio_gallery: list[str] | None = None,
    gallery_cols: int = 3,
    gallery_title: str | None = None,
    gallery_subtitle: str | None = None,
    gallery_size: tuple[int, int] | None = None,
) -> dict[str, Any]:
    """Run full 4-POV showcase build + gate verification for one preset (or banner / Pro Studio gallery)."""
    if not preset_arg:
        if studio_gallery:
            if out_dir and out_dir.lower().endswith(".png"):
                gallery_path = out_dir
            else:
                target_out = out_dir or os.path.join("build", "vfx", "showcase")
                gallery_path = os.path.join(target_out, "studio_gallery.png")
            res = SP.build_gallery_from_inputs(
                studio_gallery,
                out_png=gallery_path,
                cols=gallery_cols,
                title=gallery_title or "PARALLAX VFX — PRO STUDIO GALLERY",
                subtitle=gallery_subtitle or "Pure-VFX Studio Captures · Zero R6 Rig · 100% Roblox Parity",
                size=gallery_size,
                effects_dir=effects_dir,
            )
            ok = bool(res.get("ok"))
            return {
                "schema": 1,
                "status": "pass" if ok else "fail",
                "summary": (
                    f"showcase studio gallery ({res.get('count', 0)} items, {res.get('width')}x{res.get('height')}): {res.get('out')}"
                    if ok
                    else f"showcase studio gallery failed: {res.get('error')}"
                ),
                "gates": {},
                "pov_metrics": {},
                "outputs": {"studio_gallery_png": res.get("out")} if ok else {},
                "gallery": res,
            }
        if banner:
            target_out = out_dir or os.path.join("build", "vfx", "showcase")
            banner_path = os.path.join(target_out, "pack_banner_2x2.png")
            res = build_pack_banner(banner, banner_path, booth_dir=booth_dir, showcase_root=target_out)
            ok = bool(res.get("ok"))
            return {
                "schema": 1,
                "status": "pass" if ok else "fail",
                "summary": f"showcase banner: {banner_path.replace(chr(92), '/')}" if ok else f"showcase banner failed: {res.get('error')}",
                "gates": {},
                "pov_metrics": {},
                "outputs": {"pack_banner_2x2": res.get("out")} if ok else {},
            }
        return {
            "schema": 1,
            "status": "fail",
            "summary": "showcase: provide <preset>, --banner p1,p2,p3,p4, or --studio-gallery <plates/dirs>",
            "gates": {},
            "pov_metrics": {},
            "outputs": {},
        }

    preset_name = _preset_stem(preset_arg)
    preset_path = _resolve_preset_path(preset_arg, effects_dir=effects_dir)
    if not os.path.isfile(preset_path):
        return {
            "schema": 1,
            "status": "fail",
            "preset": preset_name,
            "summary": f"showcase: preset not found at {preset_path}",
            "gates": {},
            "pov_metrics": {},
            "outputs": {},
        }

    with open(preset_path, encoding="utf-8") as fh:
        preset_doc = json.load(fh)

    target_out = out_dir or os.path.join("build", "vfx", "showcase", preset_name)
    os.makedirs(target_out, exist_ok=True)
    gates: dict[str, Any] = {}
    pov_metrics: dict[str, Any] = {}
    outputs: dict[str, Any] = {}

    # 1. Static parity, VfxValidate3 (expand --check), and director taste lint gates
    parity_res = PG.check_preset(preset_doc)
    parity_ok = len(parity_res["problems"]) == 0
    gates["parity_gate"] = {"ok": parity_ok, **parity_res}

    expand_ok, expand_msg = _run_lune_expand(preset_name, check=True)
    gates["vfx_validate3"] = {"ok": expand_ok, "detail": expand_msg[:300]}

    director_ok, director_verdict = _run_director_lint(preset_name)
    gates["director_lint"] = {"ok": director_ok, "summary": director_verdict.get("summary", "")}

    if not (parity_ok and expand_ok and director_ok):
        failed = [k for k, v in gates.items() if not v.get("ok")]
        return {
            "schema": 1,
            "status": "fail",
            "preset": preset_name,
            "summary": f"showcase {preset_name}: pre-record gate(s) failed: {', '.join(failed)}",
            "gates": gates,
            "pov_metrics": pov_metrics,
            "outputs": outputs,
        }

    # Resolve expanded preset for bundle & look_gate (skip any leading vault banner lines before JSON)
    expanded_preset = preset_doc
    exp_ok, exp_stdout = _run_lune_expand(preset_name, check=False)
    if exp_ok and exp_stdout:
        json_text = exp_stdout.lstrip()
        if not json_text.startswith("{"):
            brace = exp_stdout.find("\n{")
            json_text = exp_stdout[brace + 1:] if brace >= 0 else ""
        if json_text.startswith("{"):
            try:
                expanded_preset = json.loads(json_text)
            except ValueError:
                expanded_preset = preset_doc

    # Preserve booth and editorial metadata fields if stripped by lune expand
    raw_booth = preset_doc.get("booth") if isinstance(preset_doc.get("booth"), dict) else {}
    if raw_booth:
        exp_booth = expanded_preset.setdefault("booth", {})
        if isinstance(exp_booth, dict):
            for key in ("stage", "targetPos", "actorAnim", "animTimes", "targetAnim", "targetAnimTimes", "sky", "viewDefs", "shutter"):
                if key in raw_booth and key not in exp_booth:
                    exp_booth[key] = raw_booth[key]
            # Preserve authored camera paths & v5.0 camera keys inside booth.viewDefs[v] if expand stripped them
            if isinstance(raw_booth.get("viewDefs"), dict) and isinstance(exp_booth.get("viewDefs"), dict):
                for vname, vdef in raw_booth["viewDefs"].items():
                    if isinstance(vdef, dict):
                        exp_vdef = exp_booth["viewDefs"].setdefault(vname, {})
                        if isinstance(exp_vdef, dict):
                            for cam_key in ("path", "pathMode", "handheld", "rackFocus", "roll"):
                                if cam_key in vdef and cam_key not in exp_vdef:
                                    exp_vdef[cam_key] = vdef[cam_key]
    for meta_key in ("meta", "title", "vfx_category", "category", "family", "tier"):
        if meta_key in preset_doc and meta_key not in expanded_preset:
            expanded_preset[meta_key] = preset_doc[meta_key]

    views = resolve_views(expanded_preset)
    stage_mode = str(((expanded_preset.get("booth") or {}).get("stage") or "clean")).strip()
    frames_dir = os.path.join(booth_dir, f"{preset_name}_play")

    # Pro Studio Presentation Mode (--studio): pure-VFX dark + daylight studio captures, 30ms zero-stutter GIF, ArtStation plate & 8-beat motion strip
    if studio:
        primary_view = "hero" if "hero" in views else views[0]
        has_cam_path = _has_hero_camera_path(expanded_preset, primary_view)
        if orbit is None:
            orbit_deg = 0.0 if has_cam_path else 14.0
        else:
            orbit_deg = float(orbit)
        # Default Pro Studio cadence: 33 fps capture -> exact 30 ms (33.333 fps) GIF frame delay (zero centisecond stutter)
        studio_fps_eff = SP.STUDIO_GIF_FPS if studio_fps is None else max(1.0, float(studio_fps))
        rec_fps = max(1, int(round(studio_fps_eff)))
        gif_duration_ms = SP.STUDIO_GIF_FRAME_MS if studio_fps is None else None
        booth_shutter = (expanded_preset.get("booth") or {}).get("shutter") if isinstance(expanded_preset.get("booth"), dict) else None
        studio_shutter = (
            float(shutter)
            if shutter is not None
            else (float(booth_shutter) if isinstance(booth_shutter, (int, float)) and not isinstance(booth_shutter, bool) else 0.5)
        )
        studio_subframes = 4 if subframes is None else max(1, int(subframes))
        dark_run_name = f"{preset_name}_studio_dark_play"
        light_run_name = f"{preset_name}_studio_light_play"
        dark_frames_dir = os.path.join(booth_dir, dark_run_name)
        light_frames_dir = os.path.join(booth_dir, light_run_name)

        if not skip_record:
            try:
                build_play_bundle(preset_name, expanded_preset, effects_dir=effects_dir, strict=True)
            except FileNotFoundError as exc:
                gates["bundle"] = {"ok": False, "error": str(exc)}
                return {
                    "schema": 1,
                    "status": "fail",
                    "preset": preset_name,
                    "summary": f"showcase {preset_name}: {exc}",
                    "gates": gates,
                    "pov_metrics": pov_metrics,
                    "outputs": outputs,
                }
            rec_dark = record_views(
                preset_name,
                [primary_view],
                port=port,
                fps=rec_fps,
                clean=True,
                booth_dir=booth_dir,
                sky="studio_dark",
                run_name=dark_run_name,
                stage=None,
                studio=True,
                noactor=True,
                orbit=orbit_deg,
                subframes=studio_subframes,
                shutter=studio_shutter,
            )
            gates["record_studio_dark"] = {
                "ok": rec_dark["ok"],
                "views": [primary_view],
                "sky": "studio_dark",
                "orbit": orbit_deg,
                "camera_path_active": has_cam_path,
                "fps": rec_fps,
                "subframes": studio_subframes,
                "shutter": studio_shutter,
                "url": rec_dark.get("url"),
                "error": rec_dark.get("error"),
            }
            gates["record"] = gates["record_studio_dark"]
            if not rec_dark["ok"]:
                return {
                    "schema": 1,
                    "status": "fail",
                    "preset": preset_name,
                    "summary": f"showcase {preset_name}: studio_dark recording failed — {rec_dark.get('error')}",
                    "gates": gates,
                    "pov_metrics": pov_metrics,
                    "outputs": outputs,
                }

            rec_light = record_views(
                preset_name,
                [primary_view],
                port=port,
                fps=rec_fps,
                clean=True,
                booth_dir=booth_dir,
                sky="studio_light",
                run_name=light_run_name,
                stage=None,
                studio=True,
                noactor=True,
                orbit=0.0,
                subframes=studio_subframes,
                shutter=studio_shutter,
            )
            gates["record_studio_light"] = {
                "ok": rec_light["ok"],
                "views": [primary_view],
                "sky": "studio_light",
                "orbit": 0.0,
                "fps": rec_fps,
                "url": rec_light.get("url"),
                "error": rec_light.get("error"),
            }
            if not rec_light["ok"]:
                return {
                    "schema": 1,
                    "status": "fail",
                    "preset": preset_name,
                    "summary": f"showcase {preset_name}: studio_light recording failed — {rec_light.get('error')}",
                    "gates": gates,
                    "pov_metrics": pov_metrics,
                    "outputs": outputs,
                }
        else:
            gates["record"] = {
                "ok": True,
                "skipped": True,
                "studio": True,
                "orbit": orbit_deg,
                "fps": rec_fps,
                "views": [primary_view],
            }
            if not GS._collect_view_frames(dark_frames_dir, primary_view) and GS._collect_view_frames(frames_dir, primary_view):
                dark_frames_dir = frames_dir

        # Evaluate look_gate on studio_dark (strict dark-backdrop evaluation) and studio_light (bright cyclorama baseline)
        dark_preset = json.loads(json.dumps(expanded_preset))
        dark_preset.setdefault("booth", {})["sky"] = "night"
        lg_dark = LG.evaluate(dark_preset, frames_dir=dark_frames_dir, view=primary_view, fps=float(rec_fps))
        checks_dark = {c["name"]: c for c in lg_dark.get("checks") or []}
        pov_metrics[f"{primary_view}_studio_dark"] = {
            "status": lg_dark["status"],
            "sky": "studio_dark",
            "problems": lg_dark["problems"],
            "max_global_clip": checks_dark.get("anti_whiteout", {}).get("max_global_clip"),
            "max_bbox_clip": checks_dark.get("anti_whiteout", {}).get("max_bbox_clip"),
            "max_washout_frac": checks_dark.get("saturation_burn", {}).get("max_washout_frac"),
            "min_dynamic_range": checks_dark.get("value_contrast", {}).get("min_dynamic_range"),
            "min_fg_bg_separation": checks_dark.get("value_contrast", {}).get("min_fg_bg_separation"),
        }
        look_failures: list[str] = []
        if lg_dark["status"] != "pass":
            look_failures.append(f"{primary_view}(studio_dark): {lg_dark['summary']}")

        has_light_frames = bool(GS._collect_view_frames(light_frames_dir, primary_view))
        if has_light_frames:
            light_preset = json.loads(json.dumps(expanded_preset))
            light_preset.setdefault("booth", {})["sky"] = "studio_light"
            lg_light = LG.evaluate(light_preset, frames_dir=light_frames_dir, view=primary_view, fps=float(rec_fps))
            checks_light = {c["name"]: c for c in lg_light.get("checks") or []}
            pov_metrics[f"{primary_view}_studio_light"] = {
                "status": lg_light["status"],
                "sky": "studio_light",
                "problems": lg_light["problems"],
                "max_global_clip": checks_light.get("anti_whiteout", {}).get("max_global_clip"),
                "max_bbox_clip": checks_light.get("anti_whiteout", {}).get("max_bbox_clip"),
                "max_washout_frac": checks_light.get("saturation_burn", {}).get("max_washout_frac"),
                "min_dynamic_range": checks_light.get("value_contrast", {}).get("min_dynamic_range"),
                "min_fg_bg_separation": checks_light.get("value_contrast", {}).get("min_fg_bg_separation"),
            }
            if lg_light["status"] != "pass":
                look_failures.append(f"{primary_view}(studio_light): {lg_light['summary']}")

        gates["look_gate"] = {"ok": len(look_failures) == 0, "failures": look_failures}
        if look_failures:
            return {
                "schema": 1,
                "status": "fail",
                "preset": preset_name,
                "summary": f"showcase {preset_name}: studio look_gate failed — {look_failures[0]}",
                "gates": gates,
                "pov_metrics": pov_metrics,
                "outputs": outputs,
            }

        craft_report_path = os.path.join(target_out, f"{preset_name}_craft_report.json")
        cg_res = CG.evaluate(
            expanded_preset,
            frames_dir=dark_frames_dir,
            view=primary_view,
            fps=float(rec_fps),
            report_out=craft_report_path,
        )
        outputs["craft_report"] = craft_report_path.replace("\\", "/")
        cg_ok = (cg_res.get("status") == "pass") or (not craft_gate)
        gates["craft_gate"] = {
            "ok": cg_ok,
            "enforced": craft_gate,
            "status": cg_res.get("status"),
            "problems": cg_res.get("problems", []),
            "warnings": cg_res.get("warnings", []),
            "metrics": cg_res.get("metrics", {}),
        }
        if craft_gate and cg_res.get("status") != "pass":
            return {
                "schema": 1,
                "status": "fail",
                "preset": preset_name,
                "summary": f"showcase {preset_name}: {cg_res.get('summary')}",
                "gates": gates,
                "pov_metrics": pov_metrics,
                "outputs": outputs,
            }

        beats = _pick_studio_beats(
            dark_frames_dir,
            light_frames_dir if has_light_frames else None,
            expanded_preset,
            view=primary_view,
            fps=float(rec_fps),
        )
        if not beats.get("ok"):
            return {
                "schema": 1,
                "status": "fail",
                "preset": preset_name,
                "summary": f"showcase {preset_name}: studio frame selection failed — {beats.get('error')}",
                "gates": gates,
                "pov_metrics": pov_metrics,
                "outputs": outputs,
            }

        studio_gif_path = os.path.join(target_out, f"{preset_name}_studio_hero.gif")
        gif_res = SP.build_studio_hero_gif(
            beats["ordered_paths"],
            studio_gif_path,
            size=(960, 540),
            fps=studio_fps_eff,
            duration_ms=gif_duration_ms,
        )
        if not gif_res.get("ok"):
            return {
                "schema": 1,
                "status": "fail",
                "preset": preset_name,
                "summary": f"showcase {preset_name}: studio hero GIF failed — {gif_res.get('error')}",
                "gates": gates,
                "pov_metrics": pov_metrics,
                "outputs": outputs,
            }
        outputs["studio_hero_gif"] = gif_res["out"]

        plate_title, plate_sub, plate_meta = _studio_plate_copy(
            preset_name,
            expanded_preset,
            len(beats["ordered_paths"]),
            gif_res.get("fps") or studio_fps_eff,
            orbit_deg,
        )
        studio_plate_path = os.path.join(target_out, f"{preset_name}_studio_plate.png")
        plate_res = SP.build_studio_plate(
            hero_path=beats["hero_path"],
            beat_paths=beats["beat_entries"],
            light_path=beats["light_path"],
            out_png=studio_plate_path,
            title=plate_title,
            subtitle=plate_sub,
            metrics_line=plate_meta,
            preset_doc=expanded_preset,
        )
        if not plate_res.get("ok"):
            return {
                "schema": 1,
                "status": "fail",
                "preset": preset_name,
                "summary": f"showcase {preset_name}: studio plate failed — {plate_res.get('error')}",
                "gates": gates,
                "pov_metrics": pov_metrics,
                "outputs": outputs,
            }
        outputs["studio_plate_png"] = plate_res["out"]

        motion_strip_path = os.path.join(target_out, f"{preset_name}_motion_strip.png")
        strip_res = SP.build_motion_strip(
            beats["ordered_paths"],
            motion_strip_path,
            count=8,
            title=f"{plate_title} — MOTION STRIP",
            subtitle=plate_sub,
            fps=float(gif_res.get("fps") or studio_fps_eff),
        )
        if strip_res.get("ok"):
            outputs["motion_strip_png"] = strip_res["out"]

        studio_mp4_path = os.path.join(target_out, f"{preset_name}_studio_hero.mp4")
        mp4_res = SP.export_mp4_if_available(
            beats["ordered_paths"],
            studio_mp4_path,
            fps=float(gif_res.get("fps") or studio_fps_eff),
            size=(1280, 720),
            target_fps=60,
        )
        if mp4_res.get("ok"):
            outputs["studio_hero_mp4"] = mp4_res["out"]

        return {
            "schema": 1,
            "status": "pass",
            "preset": preset_name,
            "studio": True,
            "orbit": orbit_deg,
            "camera_path_active": has_cam_path,
            "studio_fps": gif_res.get("fps"),
            "gif_duration_ms": gif_res.get("duration_ms"),
            "subframes": studio_subframes,
            "shutter": studio_shutter,
            "summary": f"showcase {preset_name} (studio): gates, plate & motion strip passed -> {target_out.replace(chr(92), '/')}",
            "gates": gates,
            "pov_metrics": pov_metrics,
            "outputs": outputs,
        }

    # 2. Record all configured views (unless --skip-record)
    if not skip_record:
        try:
            build_play_bundle(preset_name, expanded_preset, effects_dir=effects_dir, strict=True)
        except FileNotFoundError as exc:
            gates["bundle"] = {"ok": False, "error": str(exc)}
            return {
                "schema": 1,
                "status": "fail",
                "preset": preset_name,
                "summary": f"showcase {preset_name}: {exc}",
                "gates": gates,
                "pov_metrics": pov_metrics,
                "outputs": outputs,
            }
        rec = record_views(preset_name, views, port=port, fps=fps, clean=clean, booth_dir=booth_dir, stage=stage_mode)
        gates["record"] = {"ok": rec["ok"], "views": views, "clean": clean, "url": rec.get("url"), "error": rec.get("error")}
        if not rec["ok"]:
            return {
                "schema": 1,
                "status": "fail",
                "preset": preset_name,
                "summary": f"showcase {preset_name}: recording failed — {rec.get('error')}",
                "gates": gates,
                "pov_metrics": pov_metrics,
                "outputs": outputs,
            }
    else:
        gates["record"] = {"ok": True, "skipped": True, "views": views, "clean": clean}

    # 3. Look gate across every recorded view — fail loudly if any view fails
    look_failures: list[str] = []
    for v in views:
        lg = LG.evaluate(expanded_preset, frames_dir=frames_dir, view=v, fps=float(fps))
        checks_by = {c["name"]: c for c in lg.get("checks") or []}
        pov_metrics[v] = {
            "status": lg["status"],
            "problems": lg["problems"],
            "max_global_clip": checks_by.get("anti_whiteout", {}).get("max_global_clip"),
            "max_bbox_clip": checks_by.get("anti_whiteout", {}).get("max_bbox_clip"),
            "max_washout_frac": checks_by.get("saturation_burn", {}).get("max_washout_frac"),
            "min_dynamic_range": checks_by.get("value_contrast", {}).get("min_dynamic_range"),
            "min_fg_bg_separation": checks_by.get("value_contrast", {}).get("min_fg_bg_separation"),
        }
        if lg["status"] != "pass":
            look_failures.append(f"{v}: {lg['summary']}")
    gates["look_gate"] = {"ok": len(look_failures) == 0, "failures": look_failures}
    if look_failures:
        return {
            "schema": 1,
            "status": "fail",
            "preset": preset_name,
            "summary": f"showcase {preset_name}: look_gate failed on {len(look_failures)} view(s) — {look_failures[0]}",
            "gates": gates,
            "pov_metrics": pov_metrics,
            "outputs": outputs,
        }

    # 3b. Creative Director v3 Craft Gate + 1:1 zoomed details sheet (always emitted for inspection)
    primary_view = "hero" if "hero" in views else views[0]
    craft_report_path = os.path.join(target_out, f"{preset_name}_craft_report.json")
    cg_res = CG.evaluate(
        expanded_preset,
        frames_dir=frames_dir,
        view=primary_view,
        fps=float(fps),
        report_out=craft_report_path,
    )
    outputs["craft_report"] = craft_report_path.replace("\\", "/")
    details_1to1_path = os.path.join(target_out, f"{preset_name}_details_1to1.png")
    det_res = build_details_1to1(frames_dir, expanded_preset, details_1to1_path, view=primary_view, fps=float(fps))
    if det_res.get("ok"):
        outputs["details_1to1_png"] = det_res["out"]
    cg_ok = (cg_res.get("status") == "pass") or (not craft_gate)
    gates["craft_gate"] = {
        "ok": cg_ok,
        "enforced": craft_gate,
        "status": cg_res.get("status"),
        "problems": cg_res.get("problems", []),
        "warnings": cg_res.get("warnings", []),
        "metrics": cg_res.get("metrics", {}),
    }
    if craft_gate and cg_res.get("status") != "pass":
        return {
            "schema": 1,
            "status": "fail",
            "preset": preset_name,
            "summary": f"showcase {preset_name}: {cg_res.get('summary')}",
            "gates": gates,
            "pov_metrics": pov_metrics,
            "outputs": outputs,
        }

    # 4. Generate animated GIFs, 4-POV peak PNG, and 4-beat hero showcase PNG
    hero_gif_path = os.path.join(target_out, f"{preset_name}_hero.gif")
    hero_gif_res = GS.build_single_gif(frames_dir, view=primary_view, out_path=hero_gif_path, width=720, fps=20.0)
    if hero_gif_res.get("status") != "pass":
        return {
            "schema": 1,
            "status": "fail",
            "preset": preset_name,
            "summary": f"showcase {preset_name}: hero GIF failed — {hero_gif_res.get('summary')}",
            "gates": gates,
            "pov_metrics": pov_metrics,
            "outputs": outputs,
        }
    outputs["hero_gif"] = hero_gif_res["out"]

    if len(views) >= 4:
        quad_views = [v for v in DEFAULT_VIEWS if v in views]
        if len(quad_views) < 4:
            quad_views = views[:4]
        quad_labels = [VIEW_LABELS.get(v, v.upper()) for v in quad_views]
        quad_gif_path = os.path.join(target_out, f"{preset_name}_4pov_grid.gif")
        quad_peak_path = os.path.join(target_out, f"{preset_name}_4pov_peak.png")
        quad_res = GS.build_quad_gif(
            frames_dir,
            views=quad_views,
            labels=quad_labels,
            out_path=quad_gif_path,
            width=960,
            fps=18.0,
            peak_out=quad_peak_path,
        )
        if quad_res.get("status") != "pass":
            return {
                "schema": 1,
                "status": "fail",
                "preset": preset_name,
                "summary": f"showcase {preset_name}: 4-POV GIF failed — {quad_res.get('summary')}",
                "gates": gates,
                "pov_metrics": pov_metrics,
                "outputs": outputs,
            }
        outputs["quad_gif"] = quad_res["out"]
        outputs["quad_peak_png"] = quad_res.get("peak_out")

    beats_png_path = os.path.join(target_out, f"{preset_name}_hero_showcase_2x2.png")
    beats_res = build_hero_beats_2x2(frames_dir, expanded_preset, beats_png_path, view=primary_view, fps=float(fps))
    if beats_res.get("ok"):
        outputs["hero_beats_2x2"] = beats_res["out"]

    # 5. Optional multi-sky verification (e.g. --skies night,day): record hero under extra skies, run look_gate, emit night_vs_day strip
    sky_list = [s.strip().lower() for s in (skies or []) if s and s.strip()]
    base_sky = str(((expanded_preset.get("booth") or {}).get("sky") or "night")).strip().lower()
    extra_skies = [s for s in sky_list if s != base_sky]
    sky_frames_dirs: dict[str, str] = {base_sky: frames_dir}
    sky_failures: list[str] = []
    for sky_name in extra_skies:
        sky_bundle_name = f"{preset_name}_sky_{sky_name}"
        sky_frames_dir = os.path.join(booth_dir, f"{sky_bundle_name}_play")
        sky_frames_dirs[sky_name] = sky_frames_dir
        sky_preset = json.loads(json.dumps(expanded_preset))
        sky_booth = sky_preset.setdefault("booth", {})
        if isinstance(sky_booth, dict):
            sky_booth["sky"] = sky_name
        if not skip_record:
            build_play_bundle(sky_bundle_name, sky_preset, effects_dir=effects_dir)
            srec = record_views(
                sky_bundle_name,
                [primary_view],
                port=port,
                fps=fps,
                clean=clean,
                booth_dir=booth_dir,
                sky=sky_name,
                run_name=f"{sky_bundle_name}_play",
                stage=stage_mode,
            )
            gates[f"record_{sky_name}"] = {"ok": srec["ok"], "sky": sky_name, "url": srec.get("url"), "error": srec.get("error")}
            if not srec["ok"]:
                sky_failures.append(f"{sky_name} record: {srec.get('error')}")
                continue
        lg_sky = LG.evaluate(sky_preset, frames_dir=sky_frames_dir, view=primary_view, fps=float(fps))
        checks_sky = {c["name"]: c for c in lg_sky.get("checks") or []}
        pov_metrics[f"{primary_view}_{sky_name}"] = {
            "status": lg_sky["status"],
            "sky": sky_name,
            "problems": lg_sky["problems"],
            "max_global_clip": checks_sky.get("anti_whiteout", {}).get("max_global_clip"),
            "max_bbox_clip": checks_sky.get("anti_whiteout", {}).get("max_bbox_clip"),
            "max_washout_frac": checks_sky.get("saturation_burn", {}).get("max_washout_frac"),
            "min_dynamic_range": checks_sky.get("value_contrast", {}).get("min_dynamic_range"),
            "min_fg_bg_separation": checks_sky.get("value_contrast", {}).get("min_fg_bg_separation"),
        }
        if lg_sky["status"] != "pass":
            sky_failures.append(f"{primary_view}({sky_name}): {lg_sky['summary']}")

    if extra_skies:
        gates["skies_look_gate"] = {"ok": len(sky_failures) == 0, "skies": sky_list, "failures": sky_failures}
        if "night" in sky_frames_dirs and "day" in sky_frames_dirs:
            nvd_path = os.path.join(target_out, f"{preset_name}_night_vs_day.png")
            nvd_res = build_night_vs_day_strip(
                sky_frames_dirs["night"],
                sky_frames_dirs["day"],
                nvd_path,
                view=primary_view,
                preset_doc=expanded_preset,
                fps=float(fps),
            )
            if nvd_res.get("ok"):
                outputs["night_vs_day_png"] = nvd_res["out"]
        if sky_failures:
            return {
                "schema": 1,
                "status": "fail",
                "preset": preset_name,
                "summary": f"showcase {preset_name}: multi-sky check failed — {sky_failures[0]}",
                "gates": gates,
                "pov_metrics": pov_metrics,
                "outputs": outputs,
            }

    if banner:
        banner_path = os.path.join(target_out, "pack_banner_2x2.png")
        banner_res = build_pack_banner(banner, banner_path, booth_dir=booth_dir, showcase_root=os.path.dirname(target_out) or target_out)
        if not banner_res.get("ok"):
            return {
                "schema": 1,
                "status": "fail",
                "preset": preset_name,
                "summary": f"showcase {preset_name}: pack banner failed — {banner_res.get('error')}",
                "gates": gates,
                "pov_metrics": pov_metrics,
                "outputs": outputs,
            }
        outputs["pack_banner_2x2"] = banner_res["out"]

    return {
        "schema": 1,
        "status": "pass",
        "preset": preset_name,
        "summary": f"showcase {preset_name}: all gates & {len(views)} POV(s) passed -> {target_out.replace(chr(92), '/')}",
        "gates": gates,
        "pov_metrics": pov_metrics,
        "outputs": outputs,
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="showcase.py", description="1-command deterministic 4-POV VFX showcase builder.")
    parser.add_argument("preset", nargs="?", default=None, help="Preset name or path (e.g. pulsar_star)")
    parser.add_argument("--port", type=int, default=8111, help="Ephemeral capture server port (default: 8111)")
    parser.add_argument("--out", "--out-dir", dest="out", default=None, help="Output directory (or PNG path for --studio-gallery)")
    parser.add_argument("--clean", action="store_true", help="Hide booth moon/debug markers during recording (?clean=1)")
    parser.add_argument("--fps", type=int, default=24, help="Recording frame rate (default: 24)")
    parser.add_argument("--skip-record", action="store_true", help="Skip headless recording and reuse existing booth frames")
    parser.add_argument("--skies", default="night", help="Comma-separated skies to verify (e.g. night,day; default: night)")
    parser.add_argument("--banner", default=None, help="Optional comma-separated 4 presets/images for a 2x2 pack banner PNG")
    parser.add_argument("--effects", default=os.path.join("assets", "effects"), help="Effects folder (default: assets/effects)")
    parser.add_argument("--booth", default=os.path.join("build", "vfx", "booth"), help="Booth frames folder (default: build/vfx/booth)")
    parser.add_argument("--no-craft-gate", action="store_true", help="Report craft_gate metrics without blocking showcase build (legacy comparison)")
    parser.add_argument("--studio", action="store_true", help="Pro Studio presentation mode: pure-VFX cyclorama captures, full-bleed 960x540 hero GIF (30ms exact / 33.3fps), 2400x1350 ArtStation breakdown plate, and 8-beat motion strip")
    parser.add_argument("--orbit", type=float, default=None, help="Smooth turntable camera orbit sweep in degrees for --studio mode (default: 14.0 when --studio is set)")
    parser.add_argument("--studio-fps", type=float, default=None, help="Override Pro Studio capture FPS (default: 33.333 fps / exact 30 ms GIF cadence; legacy non-studio --fps 24 untouched)")
    parser.add_argument("--shutter", type=float, default=None, help="Cinema shutter angle fraction for sub-frame motion blur (default: 0.5 = 180 deg in --studio mode)")
    parser.add_argument("--subframes", type=int, default=None, help="Sub-frame accumulation samples per recorded frame (default: 4 in --studio mode, 1 in legacy mode)")
    parser.add_argument("--studio-gallery", nargs="+", default=None, help="Compose an ArtStation gallery sheet (2400x1080 3x2 or 2400x1500 3x3) from studio plate PNGs or showcase directories")
    parser.add_argument("--gallery-cols", type=int, default=3, help="Column count for --studio-gallery (default: 3)")
    parser.add_argument("--gallery-title", default=None, help="Optional header title for --studio-gallery")
    parser.add_argument("--gallery-subtitle", default=None, help="Optional header subtitle for --studio-gallery")
    parser.add_argument("--gallery-size", default=None, help="Optional WxH canvas size for --studio-gallery (e.g. 2400x1080 or 2400x1500)")
    ns = parser.parse_args(argv)

    banner_items = [s.strip() for s in ns.banner.split(",") if s.strip()] if ns.banner else None
    sky_items = [s.strip() for s in ns.skies.split(",") if s.strip()] if ns.skies else ["night"]
    gallery_items: list[str] | None = None
    if ns.studio_gallery:
        gallery_items = []
        for tok in ns.studio_gallery:
            for piece in str(tok).split(","):
                piece = piece.strip()
                if piece:
                    gallery_items.append(piece)
    gallery_size = SP._parse_size_arg(ns.gallery_size) if ns.gallery_size else None

    res = run_showcase(
        preset_arg=ns.preset,
        port=ns.port,
        out_dir=ns.out,
        clean=ns.clean,
        fps=ns.fps,
        skip_record=ns.skip_record,
        banner=banner_items,
        effects_dir=ns.effects,
        booth_dir=ns.booth,
        skies=sky_items,
        craft_gate=not ns.no_craft_gate,
        studio=ns.studio,
        orbit=ns.orbit,
        studio_fps=ns.studio_fps,
        shutter=ns.shutter,
        subframes=ns.subframes,
        studio_gallery=gallery_items,
        gallery_cols=ns.gallery_cols,
        gallery_title=ns.gallery_title,
        gallery_subtitle=ns.gallery_subtitle,
        gallery_size=gallery_size,
    )
    print(json.dumps(res))
    return 0 if res.get("status") == "pass" else 1


if __name__ == "__main__":
    sys.exit(main())
