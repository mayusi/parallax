"""animepass.py — Roblox-parity-safe anime / sakuga pass on any v3 VFX preset.

Converts a preset into a crisp 100% Roblox-parity `anime_sakuga` version WITHOUT ever emitting
banned browser-only `erode` vertex alpha:
  - Sets `step: 12` (animating on twos) on non-flipbook mesh layers.
  - Sets `toon: true` and crisp dark `outline: [10, 8, 16]` (when absent) on solid meshes
    (SmoothPlastic / Plastic / Metal / Rock / Slate / etc.), leaving Glass distortion untouched.
  - Strips any legacy banned `erode` keys.
  - Optionally (`--dissolve-tex dissolve_smoke_curl_fb`) swaps linear fade-out `cards` / `sprite`
    layers to a baked 4x4 alpha-erosion dissolve flipbook (`surface: 1` on meshes, dropping `uvScroll`).
  - Sets `art_style: "anime_sakuga"`.

Usage:
    python kit/vfx/animepass.py <preset> [--as <new>] [--step 12] [--dissolve-tex dissolve_smoke_curl_fb] [--min-fade 0.12]

The original is never touched (default output `<preset>_anime`). Prints one JSON line.
"""

from __future__ import annotations

import copy
import json
import os
import re
import sys
from typing import Any

SOLID_MATERIALS = frozenset(
    {
        "SmoothPlastic",
        "Plastic",
        "Metal",
        "Slate",
        "Rock",
        "Basalt",
        "Concrete",
        "Ice",
        "Cobblestone",
        "Sand",
        "Granite",
        "Marble",
    }
)
DEFAULT_OUTLINE_COLOR = [10, 8, 16]


def fade_start(tr: Any) -> tuple[float, float, int] | None:
    """Where the final fade to 1 begins (life fraction), or None when the layer does not fade out at its end."""
    if not (isinstance(tr, list) and len(tr) >= 2 and isinstance(tr[0], list)):
        return None
    last = tr[-1]
    if not (isinstance(last, list) and len(last) >= 2 and isinstance(last[1], (int, float))):
        return None
    if last[1] < 0.98:
        return None
    for i in range(len(tr) - 2, -1, -1):
        kp = tr[i]
        if isinstance(kp, list) and len(kp) >= 2 and isinstance(kp[1], (int, float)) and kp[1] < 0.9:
            return float(kp[0]), float(kp[1]), i
    return None


def apply_anime_pass(
    src: dict[str, Any],
    step: float = 12.0,
    dissolve_tex: str | None = None,
    min_fade: float = 0.12,
    outline_color: list[int] | None = None,
    preset_label: str = "preset",
) -> tuple[dict[str, Any], dict[str, int]]:
    """Return a parity-safe sakuga copy of `src` plus summary counters (never emits banned `erode`)."""
    out = copy.deepcopy(src)
    ink = list(outline_color) if outline_color is not None else list(DEFAULT_OUTLINE_COLOR)
    stats = {"stepped": 0, "tooned": 0, "outlined": 0, "dissolved": 0, "erode_removed": 0}

    for el in out.get("layers", []):
        if not isinstance(el, dict):
            continue
        kind = el.get("kind")

        if "erode" in el:
            el.pop("erode", None)
            stats["erode_removed"] += 1

        if kind == "mesh":
            if not el.get("flipbook"):
                el["step"] = int(step) if float(step).is_integer() else float(step)
                stats["stepped"] += 1

            mat = el.get("material")
            if mat != "Glass" and mat in SOLID_MATERIALS:
                if not el.get("toon"):
                    el["toon"] = True
                    stats["tooned"] += 1
                if el.get("outline") is None:
                    el["outline"] = list(ink)
                    stats["outlined"] += 1

            if dissolve_tex and el.get("shape") == "cards" and not el.get("flipbook"):
                f = fade_start(el.get("transparency"))
                if f is not None and (1.0 - f[0]) >= min_fade:
                    t0, v0, idx = f
                    el["texture"] = dissolve_tex
                    el["surface"] = 1
                    el.pop("uvScroll", None)
                    el["flipbook"] = {"layout": "4x4", "mode": "OneShot", "over": [round(t0, 4), 1.0]}
                    tr = el["transparency"][: idx + 1]
                    el["transparency"] = tr + [[0.999, round(v0, 3)], [1.0, 1.0]]
                    stats["dissolved"] += 1

        elif kind == "sprite" and dissolve_tex and not el.get("flipbook") and not el.get("lit"):
            f = fade_start(el.get("transparency"))
            if f is not None and (1.0 - f[0]) >= min_fade:
                el["texture"] = dissolve_tex
                el["flipbook"] = {"layout": "4x4", "fps": 16, "mode": "OneShot"}
                stats["dissolved"] += 1

    out["art_style"] = "anime_sakuga"
    note = (
        f"{preset_label} with parity-safe anime pass (kit/vfx/animepass.py: "
        f"{stats['stepped']} mesh(es) on {step:g} fps, {stats['tooned']} toon, "
        f"{stats['outlined']} outlined, {stats['dissolved']} baked dissolve flipbook(s)). "
    )
    out["about"] = note + str(src.get("about", ""))
    return out, stats


def main(argv: list[str]) -> int:
    if not argv:
        print(
            json.dumps(
                {
                    "schema": 1,
                    "status": "fail",
                    "summary": "animepass: needs a preset",
                    "next_action": "python kit/vfx/animepass.py <preset> [--as <new>] [--step 12] [--dissolve-tex dissolve_smoke_curl_fb]",
                }
            )
        )
        return 2
    preset, opts, i = argv[0], {}, 1
    while i < len(argv) - 1:
        opts[argv[i]] = argv[i + 1]
        i += 2
    new = opts.get("--as", f"{preset}_anime")
    if new == preset or not re.fullmatch(r"[A-Za-z0-9_-]{1,80}", new):
        print(
            json.dumps(
                {
                    "schema": 1,
                    "status": "fail",
                    "summary": "animepass: --as must be a new valid name",
                    "next_action": "--as <new>",
                }
            )
        )
        return 2
    step = float(opts.get("--step", 12))
    min_fade = float(opts.get("--min-fade", 0.12))
    dissolve_tex = opts.get("--dissolve-tex")
    effects_dir = opts.get("--effects", os.path.join("assets", "effects"))
    src_path = preset if os.path.isfile(preset) else os.path.join(effects_dir, f"{preset}.json")
    with open(src_path, encoding="utf-8") as fh:
        src = json.load(fh)
    out, stats = apply_anime_pass(
        src,
        step=step,
        dissolve_tex=dissolve_tex,
        min_fade=min_fade,
        preset_label=os.path.splitext(os.path.basename(src_path))[0],
    )
    out_path = os.path.join(effects_dir, f"{new}.json")
    os.makedirs(os.path.dirname(out_path) or ".", exist_ok=True)
    with open(out_path, "w", encoding="utf-8", newline="\n") as fh:
        json.dump(out, fh, indent=1)
        fh.write("\n")
    print(
        json.dumps(
            {
                "schema": 1,
                "status": "pass",
                "summary": (
                    f"animepass {preset} -> {new}: {stats['stepped']} mesh layer(s) on {step:g}fps, "
                    f"{stats['tooned']} toon, {stats['outlined']} outlined, {stats['dissolved']} baked dissolve(s)"
                ),
                "next_action": f"python kit/vfx/parity_gate.py preset {out_path}",
                "stats": stats,
                "out": out_path.replace("\\", "/"),
            }
        )
    )
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
