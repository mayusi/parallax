"""impact_choreo.py — AAA anime/action impact choreography planner and validator.

Generates Roblox-parity-safe impact choreography plans from (hit_point, normal,
intensity, style) featuring:
  - Hit-point-projected radial speed lines anchored at the world strike point
  - 1-2f negative-flash / ink-silhouette inversion (capped at <= 2 frames)
  - Centralized PostStack priority request (ColorCorrection / Bloom / Exposure)
  - Glass-material shockwave refraction dome/ring (desktop high graphics)

Usage:
  python kit/vfx/impact_choreo.py plan --style anime_strike --intensity 1.0 [--out <file>]
"""

from __future__ import annotations

import argparse
import json
import math
import os
import sys
from typing import Any

MAX_FLASH_FRAMES = 2
STYLES = ("anime_strike", "heavy_crush", "blade_cleave", "energy_burst")


def _norm3(v: list[float] | tuple[float, float, float]) -> tuple[float, float, float]:
    x, y, z = float(v[0]), float(v[1]), float(v[2])
    m = math.sqrt(x * x + y * y + z * z)
    if m < 1e-8:
        return (0.0, 1.0, 0.0)
    return (x / m, y / m, z / m)


def _cross(a: tuple[float, float, float], b: tuple[float, float, float]) -> tuple[float, float, float]:
    return (
        a[1] * b[2] - a[2] * b[1],
        a[2] * b[0] - a[0] * b[2],
        a[0] * b[1] - a[1] * b[0],
    )


def _dot(a: tuple[float, float, float], b: tuple[float, float, float]) -> float:
    return a[0] * b[0] + a[1] * b[1] + a[2] * b[2]


def project_hit_to_screen(
    hit_point: list[float] | tuple[float, float, float],
    cam_pos: list[float] | tuple[float, float, float],
    cam_look: list[float] | tuple[float, float, float],
    cam_up: list[float] | tuple[float, float, float] = (0.0, 1.0, 0.0),
    fov_deg: float = 70.0,
    aspect: float = 16.0 / 9.0,
) -> tuple[float, float, bool]:
    """Project a 3D world hit point into normalized screen (u, v) in [0, 1]^2."""
    fwd = _norm3((cam_look[0] - cam_pos[0], cam_look[1] - cam_pos[1], cam_look[2] - cam_pos[2]))
    up0 = _norm3(cam_up)
    right = _norm3(_cross(fwd, up0))
    up = _norm3(_cross(right, fwd))

    rel = (float(hit_point[0]) - float(cam_pos[0]), float(hit_point[1]) - float(cam_pos[1]), float(hit_point[2]) - float(cam_pos[2]))
    z = _dot(rel, fwd)
    if z <= 1e-3:
        return (0.5, 0.5, False)
    x = _dot(rel, right)
    y = _dot(rel, up)

    tan_half_y = math.tan(math.radians(max(10.0, min(160.0, fov_deg))) * 0.5)
    tan_half_x = tan_half_y * max(0.25, aspect)
    ndc_x = x / (z * tan_half_x)
    ndc_y = y / (z * tan_half_y)
    u = max(0.0, min(1.0, 0.5 + 0.5 * ndc_x))
    v = max(0.0, min(1.0, 0.5 - 0.5 * ndc_y))
    visible = abs(ndc_x) <= 1.2 and abs(ndc_y) <= 1.2
    return (round(u, 4), round(v, 4), visible)


def plan_impact(
    hit_point: list[float] | tuple[float, float, float] = (0.0, 2.0, 0.0),
    normal: list[float] | tuple[float, float, float] = (0.0, 1.0, 0.0),
    intensity: float = 1.0,
    style: str = "anime_strike",
    duration: float = 0.35,
) -> dict[str, Any]:
    """Build a structured impact choreography plan for a strike."""
    k = max(0.2, min(3.0, float(intensity)))
    dur = max(0.15, float(duration))
    nrm = list(_norm3(normal))
    hp = [round(float(hit_point[0]), 4), round(float(hit_point[1]), 4), round(float(hit_point[2]), 4)]

    flash_mode = "invert" if style in ("anime_strike", "heavy_crush") else "ink_silhouette"
    flash_frames = 2 if k >= 1.2 else 1
    dist_shape = "shockwave_dome" if style in ("heavy_crush", "energy_burst") else "shockwave_ring"
    ray_count = int(round(18 + 14 * min(k, 2.0)))

    return {
        "schema": 1,
        "style": style if style in STYLES else "anime_strike",
        "hit_point": hp,
        "normal": [round(x, 4) for x in nrm],
        "intensity": round(k, 3),
        "duration": round(dur, 3),
        "speed_lines": {
            "enabled": True,
            "world_anchor": hp,
            "ray_count": ray_count,
            "inner_radius": round(0.10 / max(0.7, min(k, 1.5)), 4),
            "outer_stretch": round(0.85 * min(1.3, 0.8 + 0.25 * k), 4),
            "hold_frames": min(3, max(1, flash_frames + 1)),
            "color": [255, 255, 255],
        },
        "flash": {
            "mode": flash_mode,
            "frames": flash_frames,
            "contrast": 1.6 if flash_mode == "invert" else 1.35,
            "saturation": -1.0,
            "exposure": -0.35 if flash_mode == "ink_silhouette" else 0.15,
            "tint": [210, 225, 255] if flash_mode == "invert" else [245, 245, 245],
            "paper_rgb": [248, 248, 250],
            "ink_rgb": [12, 14, 22],
        },
        "post_stack": {
            "priority": int(round(80 + 20 * min(k, 1.0))),
            "bloom_intensity": round(min(1.6, 0.7 + 0.4 * k), 3),
            "bloom_threshold": 0.95,
            "color_correction_max_contrast": 1.6,
            "exposure_delta": round(-0.25 if flash_mode == "ink_silhouette" else 0.15, 3),
        },
        "distortion": {
            "enabled": True,
            "shell": dist_shape,
            "material": "Glass",
            "transparency": 0.92,
            "reflectance": 0.15,
            "desktop_high_only": True,
            "scale_start": round(0.8 * k, 3),
            "scale_end": round((7.5 if dist_shape == "shockwave_dome" else 9.5) * k, 3),
            "life": round(min(dur, 0.28), 3),
        },
    }


def validate_choreography(plan: Any) -> list[str]:
    """Validate an impact choreography plan against AAA & Roblox parity constraints."""
    problems: list[str] = []
    if not isinstance(plan, dict):
        return ["choreography plan must be a JSON object"]
    hp = plan.get("hit_point")
    if not isinstance(hp, list) or len(hp) != 3:
        problems.append("hit_point must be [x, y, z]")

    flash = plan.get("flash") or {}
    frames = flash.get("frames", 0)
    if not isinstance(frames, int) or frames < 1 or frames > MAX_FLASH_FRAMES:
        problems.append(f"flash.frames must be 1..{MAX_FLASH_FRAMES} (got {frames!r})")

    sl = plan.get("speed_lines") or {}
    if sl.get("enabled"):
        if int(sl.get("ray_count", 0)) < 6:
            problems.append("speed_lines.ray_count must be >= 6")
        if float(sl.get("inner_radius", 0.0)) <= 0.0:
            problems.append("speed_lines.inner_radius must be > 0")

    dist = plan.get("distortion") or {}
    if dist.get("enabled"):
        if dist.get("material") != "Glass":
            problems.append(f"distortion.material must be 'Glass' (got {dist.get('material')!r})")
        if float(dist.get("scale_end", 0.0)) <= float(dist.get("scale_start", 0.0)):
            problems.append("distortion.scale_end must be > scale_start")
        tr = float(dist.get("transparency", 0.0))
        if not (0.75 <= tr <= 0.98):
            problems.append(f"distortion.transparency {tr} should be in [0.75, 0.98] for Glass refraction")

    return problems


def to_v3_layers(plan: dict[str, Any], at: float = 0.0) -> list[dict[str, Any]]:
    """Convert a choreography plan into Roblox-parity-safe v3 preset layers."""
    hp = plan["hit_point"]
    flash = plan["flash"]
    dist = plan["distortion"]
    post = plan["post_stack"]
    flash_life = round(flash["frames"] / 60.0, 4)

    layers: list[dict[str, Any]] = [
        {
            "name": "impact_flash",
            "kind": "impact",
            "at": round(at, 4),
            "life": max(0.03, flash_life),
            "mode": "invert" if flash["mode"] == "invert" else "ink",
            "focus": hp,
            "paper": flash["paper_rgb"],
            "ink": flash["ink_rgb"],
        },
        {
            "name": "impact_grade",
            "kind": "screen",
            "at": round(at, 4),
            "life": max(0.05, round(flash_life * 1.5, 4)),
            "contrast": [[0, flash["contrast"]], [1, 0]],
            "saturation": [[0, flash["saturation"]], [1, 0]],
            "bloom": [[0, post["bloom_intensity"]], [1, 0]],
        },
    ]

    if dist.get("enabled"):
        s0, s1 = dist["scale_start"], dist["scale_end"]
        layers.append(
            {
                "name": "refraction_shockwave",
                "kind": "mesh",
                "shape": "dome" if dist["shell"] == "shockwave_dome" else "ring",
                "shell": dist["shell"],
                "material": "Glass",
                "point": hp,
                "at": round(at, 4),
                "life": dist["life"],
                "reflectance": dist["reflectance"],
                "scale": [[0, [s0, s0, s0]], [1, [s1, s1, s1]]],
                "transparency": [[0, dist["transparency"]], [0.7, 0.95], [1, 1.0]],
                "color": [235, 245, 255],
            }
        )
    return layers


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="impact_choreo.py")
    sub = parser.add_subparsers(dest="cmd", required=True)
    p_plan = sub.add_parser("plan", help="Generate an AAA impact choreography plan")
    p_plan.add_argument("--style", default="anime_strike", choices=STYLES)
    p_plan.add_argument("--intensity", type=float, default=1.0)
    p_plan.add_argument("--duration", type=float, default=0.35)
    p_plan.add_argument("--out", default=None)

    ns = parser.parse_args(argv)
    plan = plan_impact(intensity=ns.intensity, style=ns.style, duration=ns.duration)
    problems = validate_choreography(plan)
    layers = to_v3_layers(plan)
    if ns.out:
        os.makedirs(os.path.dirname(ns.out) or ".", exist_ok=True)
        with open(ns.out, "w", encoding="utf-8", newline="\n") as fh:
            json.dump({"plan": plan, "layers": layers}, fh, indent=2)
            fh.write("\n")
    ok = len(problems) == 0
    print(
        json.dumps(
            {
                "schema": 1,
                "status": "pass" if ok else "fail",
                "summary": f"impact_choreo ({ns.style}): {len(layers)} layers, {plan['flash']['frames']}f flash",
                "next_action": "none" if ok else problems[0],
                "problems": problems,
                "plan": plan,
                "layers": layers,
            }
        )
    )
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
