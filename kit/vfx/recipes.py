"""recipes.py — Composable, 100% Roblox-parity, POV-safe VFX recipe builders for Parallax v3.

Every helper returns a list of JSON-serializable v3 layer dicts that satisfy:
  - Strict Roblox parity (`surface: 1` on every textured mesh, zero `erode`,
    zero per-vertex `fadeIn`/`fadeOut`/`fadeSides`, valid `impactMode` values)
  - Multi-POV resilience (`edgeFade`, `povTilt`, `groundLift`,
    `FacingCameraWorldUp`, `VelocityParallel`, 3D crossed `cards`)
  - Zero external dependencies (standard library only)

Recipes can be concatenated directly into a preset's `"layers"` list:

    layers = []
    layers += magic_circle_tier("circle_lo", "magic_circle_arcane", 0.25, 10.0, 0.0, 1.4, "#5CE1FF")
    layers += slash_arc_hit("slash_1", "slash_crescent", "blade_slash_streak", 0.85, 0.45, 14.0, [0, 35, 18], "#FF2E63")
    layers += impact_choreo_beat("hit_1", 1.15, mode="bw_ink", color="#FFFFFF", shake=1.4)
"""

from __future__ import annotations

import math
from typing import Any, Sequence

VALID_IMPACT_MODES = ("flash", "invert", "bw_ink")


def normalize_color(color: Any) -> Any:
    """Convert `#RRGGBB` / `#RGB` hex strings into `[r, g, b]` triples; pass palette keys, RGB lists, and curves through."""
    if isinstance(color, str):
        s = color.strip()
        if s.startswith("#"):
            hx = s[1:]
            if len(hx) == 3:
                return [int(ch * 2, 16) for ch in hx]
            if len(hx) == 6:
                return [int(hx[0:2], 16), int(hx[2:4], 16), int(hx[4:6], 16)]
            raise ValueError(f"invalid hex color {color!r}")
        return s
    if isinstance(color, tuple) and len(color) == 3 and all(isinstance(v, (int, float)) for v in color):
        return [int(round(v)) for v in color]
    if isinstance(color, list):
        if len(color) == 3 and all(isinstance(v, (int, float)) for v in color):
            return [int(round(v)) for v in color]
        return [[float(k[0]), normalize_color(k[1])] if isinstance(k, (list, tuple)) and len(k) >= 2 else k for k in color]
    return [255, 255, 255]


def _vec3(val: Sequence[float] | float, default: tuple[float, float, float] = (0.0, 0.0, 0.0)) -> list[float]:
    if isinstance(val, (int, float)):
        v = round(float(val), 4)
        return [v, v, v]
    if isinstance(val, (list, tuple)) and len(val) == 3:
        return [round(float(val[0]), 4), round(float(val[1]), 4), round(float(val[2]), 4)]
    return [float(default[0]), float(default[1]), float(default[2])]


def _scale_curve(target: Sequence[float] | float, peak_u: float = 0.22, start_k: float = 0.2, end_k: float = 1.08) -> list[list[Any]]:
    v = _vec3(target)
    s0 = [round(c * start_k, 4) for c in v]
    s1 = [round(c * end_k, 4) for c in v]
    return [[0.0, s0], [round(peak_u, 4), v], [1.0, s1]]


def _clamp_glow(val: float, default: float = 0.9) -> float:
    """Clamp mesh glow to [0.0, 1.0] for strict VfxValidate3 compliance."""
    try:
        g = float(val)
    except (TypeError, ValueError):
        g = default
    return round(min(1.0, max(0.0, g)), 4)


def magic_circle_tier(
    name: str,
    tex: str,
    y: float,
    radius: float,
    at: float,
    life: float,
    color: Any,
    spin: float = 36.0,
    *,
    pos: Sequence[float] = (0.0, 0.0, 0.0),
    rim_color: Any | None = None,
    rim_tex: str = "pulsar_ring_skin",
    pillar_tex: str | None = None,
    pillar_height: float = 0.0,
    edge_fade: float = 0.2,
    glow: float = 0.9,
    shell_disc: str = "ground_crack_disc",
    shell_rim: str = "shockwave_torus",
) -> list[dict[str, Any]]:
    """Horizontal arcane magic-circle disc + 3D torus rim + optional rotating rune pillar wall."""
    col = normalize_color(color)
    rcol = normalize_color(rim_color) if rim_color is not None else col
    base_pos = _vec3(pos)
    center = [base_pos[0], round(base_pos[1] + float(y), 4), base_pos[2]]
    r = max(0.1, float(radius))
    at_f = round(float(at), 4)
    life_f = max(0.05, round(float(life), 4))
    ef = max(0.0, min(1.0, float(edge_fade)))
    g_val = _clamp_glow(glow, 0.9)

    layers: list[dict[str, Any]] = [
        {
            "name": f"{name}_disc",
            "kind": "mesh",
            "shape": "disc",
            "shell": shell_disc,
            "texture": tex,
            "surface": 1,
            "material": "Neon",
            "point": center,
            "at": at_f,
            "life": life_f,
            "scale": _scale_curve([r, 1.0, r], peak_u=0.18, start_k=0.15, end_k=1.06),
            "spin": [0.0, round(float(spin), 3), 0.0],
            "color": col,
            "glow": g_val,
            "edgeFade": ef,
            "transparency": [[0.0, 1.0], [0.12, 0.08], [0.78, 0.14], [1.0, 1.0]],
        },
        {
            "name": f"{name}_rim",
            "kind": "mesh",
            "shape": "torus",
            "shell": shell_rim,
            "texture": rim_tex,
            "surface": 1,
            "material": "Neon",
            "point": center,
            "at": at_f,
            "life": life_f,
            "scale": _scale_curve([r * 1.02, max(0.35, r * 0.12), r * 1.02], peak_u=0.2, start_k=0.2, end_k=1.1),
            "spin": [0.0, round(-float(spin) * 0.7, 3), 0.0],
            "color": rcol,
            "glow": _clamp_glow(g_val * 1.05, 0.95),
            "edgeFade": round(max(0.0, min(1.0, ef * 0.8)), 3),
            "transparency": [[0.0, 1.0], [0.15, 0.18], [0.8, 0.25], [1.0, 1.0]],
        },
    ]

    if pillar_tex or pillar_height > 0.0:
        ph = max(2.0, float(pillar_height) if pillar_height > 0.0 else r * 0.9)
        layers.append(
            {
                "name": f"{name}_pillar",
                "kind": "mesh",
                "shape": "tube",
                "shell": "beam_cylinder_ribbed",
                "texture": pillar_tex or "magic_rune_pillar_band",
                "surface": 1,
                "material": "Neon",
                "pivot": "base",
                "point": center,
                "at": at_f,
                "life": life_f,
                "scale": _scale_curve([r * 0.92, ph, r * 0.92], peak_u=0.2, start_k=0.35, end_k=1.05),
                "spin": [0.0, round(float(spin) * 0.5, 3), 0.0],
                "uvScroll": [0.35, -0.45],
                "color": rcol,
                "glow": g_val,
                "transparency": [[0.0, 1.0], [0.16, 0.28], [0.76, 0.36], [1.0, 1.0]],
            }
        )
    return layers


def slash_arc_hit(
    name: str,
    shell: str,
    tex: str,
    at: float,
    life: float,
    scale: Sequence[float] | float,
    rot: Sequence[float],
    color: Any,
    *,
    pos: Sequence[float] = (0.0, 4.5, 0.0),
    edge_fade: float = 0.18,
    pov_tilt: float = 0.3,
    uv_scroll: Sequence[float] = (1.6, 0.0),
    spin: Sequence[float] = (0.0, 220.0, 0.0),
    glow: float = 0.95,
    spark_tex: str = "blade_impact_burst_fb",
    spark_color: Any | None = None,
    spark_count: int = 16,
) -> list[dict[str, Any]]:
    """3D crescent/claw slash arc mesh + trailing 3D crossed-card dissolve burst + directional spark streaks."""
    col = normalize_color(color)
    scol = normalize_color(spark_color) if spark_color is not None else col
    pt = _vec3(pos)
    sc = _vec3(scale)
    r_xyz = _vec3(rot)
    at_f = round(float(at), 4)
    life_f = max(0.05, round(float(life), 4))
    max_s = max(sc)
    g_val = _clamp_glow(glow, 0.95)

    layers: list[dict[str, Any]] = [
        {
            "name": f"{name}_arc",
            "kind": "mesh",
            "shape": "arc",
            "shell": shell,
            "texture": tex,
            "surface": 1,
            "material": "Neon",
            "point": pt,
            "rotate": r_xyz,
            "at": at_f,
            "life": life_f,
            "scale": _scale_curve(sc, peak_u=0.14, start_k=0.55, end_k=1.18),
            "spin": _vec3(spin),
            "uvScroll": [round(float(uv_scroll[0]), 4), round(float(uv_scroll[1]), 4)],
            "color": col,
            "glow": g_val,
            "edgeFade": max(0.0, min(1.0, float(edge_fade))),
            "povTilt": max(0.0, min(1.0, float(pov_tilt))),
            "transparency": [[0.0, 0.4], [0.1, 0.0], [0.62, 0.12], [1.0, 1.0]],
        },
        *dissolve_burst_cards(
            name=f"{name}_flash",
            tex=spark_tex,
            at=round(at_f + life_f * 0.12, 4),
            life=round(max(0.18, life_f * 0.78), 4),
            pos=pt,
            scale=round(max_s * 0.55, 4),
            color=scol,
            glow=_clamp_glow(g_val * 0.95, 0.9),
            edge_fade=0.1,
            pov_tilt=0.25,
        ),
        {
            "name": f"{name}_sparks",
            "kind": "sprite",
            "texture": spark_tex,
            "flipbook": {"layout": "4x4", "mode": "OneShot", "fps": 22},
            "orientation": "VelocityParallel",
            "groundLift": 0.6,
            "point": pt,
            "at": round(at_f + life_f * 0.08, 4),
            "count": max(1, int(spark_count)),
            "lifetime": [round(life_f * 0.55, 4), round(life_f * 0.95, 4)],
            "speed": [round(max_s * 1.1, 3), round(max_s * 2.2, 3)],
            "spread": 70,
            "drag": 2.4,
            "lightEmission": 0.9,
            "size": [[0.0, round(max(0.35, max_s * 0.11), 3)], [0.3, round(max(0.25, max_s * 0.08), 3)], [1.0, 0.02]],
            "squash": 0.85,
            "color": scol,
            "transparency": [[0.0, 0.1], [0.65, 0.25], [1.0, 1.0]],
        },
    ]
    return layers


def advancing_ground_line(
    prefix: str,
    shell: str,
    tex: str | None,
    start_z: float,
    end_z: float,
    count: int,
    start_at: float,
    step_dt: float,
    scale: Sequence[float] | float,
    color: Any,
    *,
    x: float = 0.0,
    y: float = 0.15,
    life: float = 0.65,
    burst_tex: str | None = None,
    ring_tex: str = "pulsar_ring_skin",
    glow: float = 0.95,
) -> list[dict[str, Any]]:
    """Ground-crawling sequential eruptions stepping cleanly from start_z -> end_z."""
    n = max(1, int(count))
    col = normalize_color(color)
    sc = _vec3(scale)
    max_s = max(sc)
    g_val = _clamp_glow(glow, 0.95)
    layers: list[dict[str, Any]] = []

    for i in range(n):
        frac = 0.0 if n == 1 else i / float(n - 1)
        z = round(float(start_z) + (float(end_z) - float(start_z)) * frac, 4)
        t_i = round(float(start_at) + i * float(step_dt), 4)
        pt = [round(float(x), 4), round(float(y), 4), z]
        growth = 0.78 + 0.42 * frac
        sc_i = [round(c * growth, 4) for c in sc]

        pillar: dict[str, Any] = {
            "name": f"{prefix}_erupt_{i + 1}",
            "kind": "mesh",
            "shape": "cone",
            "shell": shell,
            "texture": tex or "pulsar_ring_skin",
            "surface": 1,
            "material": "Neon",
            "pivot": "base",
            "point": pt,
            "at": t_i,
            "life": max(0.08, round(float(life), 4)),
            "scale": _scale_curve(sc_i, peak_u=0.16, start_k=0.15, end_k=0.92),
            "rotate": [0.0, round((i * 47) % 360, 2), 0.0],
            "color": col,
            "glow": g_val,
            "edgeFade": 0.14,
            "transparency": [[0.0, 0.5], [0.14, 0.05], [0.72, 0.2], [1.0, 1.0]],
        }
        layers.append(pillar)

        layers.append(
            {
                "name": f"{prefix}_ring_{i + 1}",
                "kind": "mesh",
                "shape": "torus",
                "shell": "shockwave_torus",
                "texture": ring_tex,
                "surface": 1,
                "material": "Neon",
                "point": [pt[0], round(pt[1] + 0.08, 4), pt[2]],
                "at": t_i,
                "life": round(max(0.12, float(life) * 0.72), 4),
                "scale": _scale_curve([round(max_s * 0.9 * growth, 4), 0.45, round(max_s * 0.9 * growth, 4)], peak_u=0.25, start_k=0.2, end_k=1.35),
                "color": col,
                "glow": _clamp_glow(g_val * 0.9, 0.85),
                "edgeFade": 0.22,
                "transparency": [[0.0, 0.3], [0.2, 0.1], [1.0, 1.0]],
            }
        )

        if burst_tex:
            layers.append(
                {
                    "name": f"{prefix}_puff_{i + 1}",
                    "kind": "sprite",
                    "texture": burst_tex,
                    "flipbook": {"layout": "4x4", "mode": "OneShot", "fps": 20},
                    "orientation": "FacingCameraWorldUp",
                    "groundLift": round(max(0.8, max_s * 0.28), 3),
                    "point": pt,
                    "at": t_i,
                    "count": 3,
                    "lifetime": [round(life * 0.65, 4), round(life * 1.0, 4)],
                    "speed": [2.0, 6.0],
                    "spread": 38,
                    "drag": 2.0,
                    "lightEmission": 0.75,
                    "size": [[0.0, round(max_s * 0.55, 3)], [0.4, round(max_s * 0.95, 3)], [1.0, round(max_s * 1.15, 3)]],
                    "color": col,
                    "transparency": [[0.0, 0.35], [0.25, 0.15], [1.0, 1.0]],
                }
            )
    return layers


def sky_drop_barrage(
    prefix: str,
    shell: str,
    tex: str | None,
    count: int,
    radius: float,
    drop_height: float,
    start_at: float,
    step_dt: float,
    color: Any,
    *,
    fall_time: float = 0.22,
    stick_life: float = 0.85,
    portal_tex: str = "magic_arcane_burst_fb",
    ring_tex: str = "pulsar_ring_skin",
    center: Sequence[float] = (0.0, 0.0, 0.0),
    scale: Sequence[float] | float = 2.4,
    glow: float = 0.95,
) -> list[dict[str, Any]]:
    """Sky portals + falling blades/meteors sticking into the ground + ground impact shockwave rings."""
    n = max(1, int(count))
    col = normalize_color(color)
    ctr = _vec3(center)
    sc = _vec3(scale)
    max_s = max(sc)
    rad = max(0.5, float(radius))
    dh = max(2.0, float(drop_height))
    fall_s = max(0.06, float(fall_time))
    total_life = round(fall_s + max(0.15, float(stick_life)), 4)
    hit_u = round(min(0.85, max(0.08, fall_s / total_life)), 4)
    g_val = _clamp_glow(glow, 0.95)

    layers: list[dict[str, Any]] = []
    golden = 2.399963229728653
    for i in range(n):
        ang = i * golden
        r_i = rad * (0.28 + 0.72 * math.sqrt((i + 0.5) / n)) if n > 1 else 0.0
        gx = round(ctr[0] + math.cos(ang) * r_i, 4)
        gz = round(ctr[2] + math.sin(ang) * r_i, 4)
        gy = round(ctr[1] + 0.1, 4)
        t_i = round(float(start_at) + i * float(step_dt), 4)
        t_hit = round(t_i + fall_s, 4)

        layers.append(
            {
                "name": f"{prefix}_portal_{i + 1}",
                "kind": "mesh",
                "shape": "disc",
                "shell": "ground_crack_disc",
                "texture": portal_tex,
                "surface": 1,
                "material": "Neon",
                "point": [gx, round(gy + dh, 4), gz],
                "at": round(max(0.0, t_i - 0.1), 4),
                "life": round(fall_s + 0.25, 4),
                "scale": _scale_curve([round(max_s * 1.4, 4), 1.0, round(max_s * 1.4, 4)], peak_u=0.25, start_k=0.1, end_k=0.2),
                "spin": [0.0, 90.0, 0.0],
                "color": col,
                "glow": g_val,
                "edgeFade": 0.2,
                "transparency": [[0.0, 1.0], [0.2, 0.08], [0.75, 0.2], [1.0, 1.0]],
            }
        )

        # Because `rotate.x = 180` flips local +Y downward, `move` starts at -dh in local space
        # so the falling blade begins at world y = gy + dh (inside the sky portal) and drops DOWN to gy.
        drop_mesh: dict[str, Any] = {
            "name": f"{prefix}_drop_{i + 1}",
            "kind": "mesh",
            "shape": "cone",
            "shell": shell,
            "texture": tex or "blade_slash_streak",
            "surface": 1,
            "material": "Neon",
            "pivot": "base",
            "point": [gx, gy, gz],
            "move": [[0.0, [0.0, -dh, 0.0]], [hit_u, [0.0, 0.0, 0.0]], [1.0, [0.0, 0.0, 0.0]]],
            "rotate": [180.0, round((ang * 180.0 / math.pi) % 360.0, 2), 0.0],
            "at": t_i,
            "life": total_life,
            "scale": sc,
            "color": col,
            "glow": g_val,
            "edgeFade": 0.1,
            "transparency": [[0.0, 0.25], [hit_u, 0.0], [0.85, 0.15], [1.0, 1.0]],
        }
        layers.append(drop_mesh)

        layers.append(
            {
                "name": f"{prefix}_impact_{i + 1}",
                "kind": "mesh",
                "shape": "torus",
                "shell": "shockwave_torus",
                "texture": ring_tex,
                "surface": 1,
                "material": "Neon",
                "point": [gx, round(gy + 0.12, 4), gz],
                "at": t_hit,
                "life": round(max(0.22, float(stick_life) * 0.55), 4),
                "scale": _scale_curve([round(max_s * 1.9, 4), 0.45, round(max_s * 1.9, 4)], peak_u=0.2, start_k=0.18, end_k=1.4),
                "color": col,
                "glow": _clamp_glow(g_val, 0.95),
                "edgeFade": 0.22,
                "transparency": [[0.0, 0.2], [0.18, 0.08], [1.0, 1.0]],
            }
        )
    return layers


def homing_missile_fan(
    prefix: str,
    count: int,
    start_pos: Sequence[float],
    target_pos: Sequence[float],
    spread_x: float,
    arc_y: float,
    start_at: float,
    travel_s: float,
    color: Any,
    *,
    stagger_dt: float = 0.045,
    shell: str = "energy_sphere_layered",
    tex: str | None = None,
    beam_tex: str = "blade_slash_streak",
    burst_tex: str = "blade_impact_burst_fb",
    scale: float = 1.35,
    glow: float = 0.95,
) -> list[dict[str, Any]]:
    """Arcing homing missile fan with curved glowing ribbons converging on target_pos + staggered impact bursts."""
    n = max(1, int(count))
    col = normalize_color(color)
    p0 = _vec3(start_pos)
    p1 = _vec3(target_pos)
    dx = p1[0] - p0[0]
    dy = p1[1] - p0[1]
    dz = p1[2] - p0[2]
    dur = max(0.08, float(travel_s))
    sc = max(0.2, float(scale))
    g_val = _clamp_glow(glow, 0.95)

    layers: list[dict[str, Any]] = []
    for i in range(n):
        lane = 0.0 if n == 1 else (i / float(n - 1)) * 2.0 - 1.0
        off_x = round(lane * float(spread_x) * 0.5, 4)
        off_y = round(float(arc_y) * (1.0 - 0.35 * abs(lane)), 4)
        t0 = round(float(start_at) + i * float(stagger_dt), 4)
        t_hit = round(t0 + dur, 4)

        mid1 = [round(dx * 0.35 + off_x, 4), round(dy * 0.35 + off_y, 4), round(dz * 0.35, 4)]
        mid2 = [round(dx * 0.72 + off_x * 0.45, 4), round(dy * 0.72 + off_y * 0.55, 4), round(dz * 0.72, 4)]

        proj: dict[str, Any] = {
            "name": f"{prefix}_orb_{i + 1}",
            "kind": "mesh",
            "shape": "sphere",
            "shell": shell,
            "texture": tex or "pulsar_ring_skin",
            "surface": 1,
            "material": "Neon",
            "point": p0,
            "move": [[0.0, [0.0, 0.0, 0.0]], [0.35, mid1], [0.72, mid2], [1.0, [round(dx, 4), round(dy, 4), round(dz, 4)]]],
            "at": t0,
            "life": round(dur, 4),
            "scale": [[0.0, [round(sc * 0.4, 4)] * 3], [0.2, [sc, sc, sc]], [0.95, [sc, sc, sc]], [1.0, [round(sc * 0.2, 4)] * 3]],
            "color": col,
            "glow": g_val,
            "transparency": [[0.0, 0.2], [0.15, 0.0], [0.95, 0.05], [1.0, 1.0]],
        }
        layers.append(proj)

        layers.append(
            {
                "name": f"{prefix}_ribbon_{i + 1}",
                "kind": "beam",
                "texture": beam_tex,
                "from": p0,
                "to": p1,
                "curve": [round(off_x * 1.4, 3), round(off_y * 1.2, 3)],
                "curveAxis": [round(lane, 3), 0.85, 0.0],
                "segments": 14,
                "width": [[0.0, round(sc * 0.75, 3)], [0.6, round(sc * 0.5, 3)], [1.0, 0.05]],
                "taper": [0.4, 1.0],
                "grow": round(dur * 0.85, 4),
                "at": t0,
                "life": round(dur + 0.16, 4),
                "brightness": 1.4,
                "lightEmission": 0.9,
                "textureSpeed": 2.4,
                "color": col,
                "fade": [[0.0, 0.15], [0.7, 0.2], [1.0, 1.0]],
            }
        )

        layers.extend(
            dissolve_burst_cards(
                name=f"{prefix}_burst_{i + 1}",
                tex=burst_tex,
                at=t_hit,
                life=0.34,
                pos=p1,
                scale=round(sc * 2.8, 4),
                color=col,
                glow=float(glow),
                edge_fade=0.1,
                pov_tilt=0.25,
            )
        )
    return layers


def impact_choreo_beat(
    prefix: str,
    at: float,
    mode: str = "bw_ink",
    color: Any = "#FFFFFF",
    shake: float = 1.2,
    *,
    fov_delta: float = -9.0,
    dome_scale: float = 16.0,
    dome_life: float = 0.36,
    lines_strength: float = 0.85,
    pos: Sequence[float] = (0.0, 4.0, 0.0),
) -> list[dict[str, Any]]:
    """Complete 1-2f stylized impact burst: impactMode flash + radial lens streaks + Glass shockwave dome + shake/FOV."""
    if mode not in VALID_IMPACT_MODES:
        raise ValueError(f"unsupported impactMode {mode!r}; expected one of {VALID_IMPACT_MODES}")
    col = normalize_color(color)
    at_f = round(float(at), 4)
    pt = _vec3(pos)
    ds = max(1.0, float(dome_scale))

    return [
        {
            "name": f"{prefix}_impact_flash",
            "kind": "impact",
            "impactMode": mode,
            "at": at_f,
            "life": 0.075,
            "tint": col,
        },
        {
            "name": f"{prefix}_lens_punch",
            "kind": "lens",
            "at": at_f,
            "life": 0.18,
            "zoom": [[0.0, float(lines_strength)], [1.0, 0.0]],
            "aberration": [[0.0, 0.55], [1.0, 0.0]],
            "streaks": [[0.0, round(float(lines_strength) * 0.8, 3)], [1.0, 0.0]],
            "streakSpeed": 2.4,
            "zoomColor": col,
        },
        {
            "name": f"{prefix}_shock_dome",
            "kind": "mesh",
            "shape": "dome",
            "shell": "shockwave_dome",
            "material": "Glass",
            "point": pt,
            "at": at_f,
            "life": max(0.12, round(float(dome_life), 4)),
            "scale": _scale_curve([ds, round(ds * 0.75, 4), ds], peak_u=0.22, start_k=0.15, end_k=1.35),
            "color": col,
            "glow": 0.35,
            "edgeFade": 0.14,
            "transparency": [[0.0, 0.45], [0.22, 0.32], [1.0, 1.0]],
        },
        {
            "name": f"{prefix}_shake",
            "kind": "shake",
            "at": at_f,
            "life": 0.28,
            "amplitude": [[0.0, round(float(shake), 3)], [0.35, round(float(shake) * 0.45, 3)], [1.0, 0.0]],
            "kick": [0.75, -0.55],
        },
        {
            "name": f"{prefix}_fov",
            "kind": "fov",
            "at": at_f,
            "life": 0.26,
            "delta": [[0.0, round(float(fov_delta), 3)], [0.25, round(float(fov_delta) * 0.5, 3)], [1.0, 0.0]],
        },
    ]


def floating_rubble_ring(
    prefix: str,
    at: float,
    life: float,
    radius: float,
    count: int = 12,
    *,
    color: Any = (86, 78, 72),
    ring_color: Any = (255, 168, 88),
    pos: Sequence[float] = (0.0, 0.0, 0.0),
    size: Sequence[float] = (0.7, 1.45),
    speed: Sequence[float] = (10.0, 22.0),
    gravity: float = 34.0,
    crater_radius: float | None = None,
    dust_tex: str = "magic_shock_cloud_fb_lit_top",
    ring_tex: str = "pulsar_ring_skin",
) -> list[dict[str, Any]]:
    """Levitating/erupting faceted rock debris + ground crater + dust shockwave ring for auras & heavy slams."""
    col = normalize_color(color)
    rcol = normalize_color(ring_color)
    pt = _vec3(pos)
    r = max(1.0, float(radius))
    at_f = round(float(at), 4)
    life_f = max(0.25, round(float(life), 4))

    return [
        {
            "name": f"{prefix}_debris",
            "kind": "debris",
            "shape": "rock",
            "material": "SmoothPlastic",
            "point": [pt[0], round(pt[1] + 0.35, 4), pt[2]],
            "at": at_f,
            "life": life_f,
            "count": max(2, int(count)),
            "size": [round(float(size[0]), 3), round(float(size[1]), 3)],
            "speed": [round(float(speed[0]), 3), round(float(speed[1]), 3)],
            "spread": 58,
            "gravity": round(float(gravity), 3),
            "color": col,
        },
        {
            "name": f"{prefix}_crater",
            "kind": "crater",
            "point": pt,
            "at": at_f,
            "life": life_f,
            "radius": round(float(crater_radius) if crater_radius is not None else r * 0.85, 3),
        },
        {
            "name": f"{prefix}_ring",
            "kind": "mesh",
            "shape": "torus",
            "shell": "shockwave_torus",
            "texture": ring_tex,
            "surface": 1,
            "material": "Neon",
            "point": [pt[0], round(pt[1] + 0.2, 4), pt[2]],
            "at": at_f,
            "life": round(life_f * 0.75, 4),
            "scale": _scale_curve([r, round(max(0.4, r * 0.14), 4), r], peak_u=0.22, start_k=0.25, end_k=1.22),
            "color": rcol,
            "glow": 0.9,
            "edgeFade": 0.22,
            "transparency": [[0.0, 0.35], [0.2, 0.18], [1.0, 1.0]],
        },
        {
            "name": f"{prefix}_dust",
            "kind": "sprite",
            "texture": dust_tex,
            "flipbook": {"layout": "4x4", "mode": "OneShot", "fps": 18},
            "orientation": "FacingCameraWorldUp",
            "groundLift": round(max(1.0, r * 0.18), 3),
            "point": pt,
            "shape": {"type": "Disc", "size": [round(r * 1.6, 3), 1.0, round(r * 1.6, 3)], "style": "Surface"},
            "at": at_f,
            "count": max(4, min(20, int(count))),
            "lifetime": [round(life_f * 0.55, 4), round(life_f * 0.95, 4)],
            "speed": [2.5, 6.5],
            "spread": 45,
            "drag": 2.2,
            "lightEmission": 0.15,
            "size": [[0.0, round(max(1.5, r * 0.28), 3)], [0.5, round(max(2.4, r * 0.45), 3)], [1.0, round(max(2.8, r * 0.55), 3)]],
            "color": col,
            "transparency": [[0.0, 0.45], [0.25, 0.28], [1.0, 1.0]],
        },
    ]


def dissolve_burst_cards(
    name: str,
    tex: str,
    at: float,
    life: float,
    pos: Sequence[float],
    scale: Sequence[float] | float,
    color: Any,
    *,
    layout: str = "4x4",
    fps: int = 20,
    count: int = 3,
    material: str = "Neon",
    glow: float = 0.95,
    edge_fade: float = 0.12,
    pov_tilt: float = 0.25,
    rot: Sequence[float] = (0.0, 0.0, 0.0),
) -> list[dict[str, Any]]:
    """3D crossed-card 4x4 alpha-erosion flipbook burst (zero `erode`, 100% Roblox SurfaceAppearance parity)."""
    col = normalize_color(color)
    sc = _vec3(scale)
    pt = _vec3(pos)
    r_xyz = _vec3(rot)
    at_f = round(float(at), 4)
    life_f = max(0.06, round(float(life), 4))

    return [
        {
            "name": name,
            "kind": "mesh",
            "shape": "cards",
            "params": {"count": max(2, int(count)), "width": 1.0, "height": 1.0},
            "texture": tex,
            "surface": 1,
            "flipbook": {"layout": layout, "mode": "OneShot", "fps": int(fps)},
            "material": material,
            "point": pt,
            "rotate": r_xyz,
            "at": at_f,
            "life": life_f,
            "scale": _scale_curve(sc, peak_u=0.22, start_k=0.35, end_k=1.18),
            "color": col,
            "glow": _clamp_glow(glow, 0.95),
            "edgeFade": max(0.0, min(1.0, float(edge_fade))),
            "povTilt": max(0.0, min(1.0, float(pov_tilt))),
            "transparency": [[0.0, 0.15], [0.15, 0.0], [0.85, 0.12], [1.0, 1.0]],
        }
    ]


# ==============================================================================
# Clean Reset Family Recipe Builders (Families 1-9, strictly restrained <= 22 layers)
# ==============================================================================
CLEAN_RESET_MAX_LAYERS = 22


def _clean_reset_preset(
    *,
    family: str,
    visual_read: str,
    vfx_category: str,
    scale_tier: str,
    art_style: str,
    gameplay_role: str,
    duration: float,
    palette: dict[str, list[int]],
    beats: dict[str, float],
    booth: dict[str, Any],
    layers: list[dict[str, Any]],
    hits: list[float] | None = None,
    points: dict[str, list[float]] | None = None,
    layers_only: bool = False,
) -> dict[str, Any] | list[dict[str, Any]]:
    if len(layers) > CLEAN_RESET_MAX_LAYERS:
        raise ValueError(f"Clean Reset recipe '{family}' exceeded {CLEAN_RESET_MAX_LAYERS} layers ({len(layers)})")
    if layers_only:
        return layers
    preset: dict[str, Any] = {
        "version": 3,
        "tier": "simple",
        "mode": "burst",
        "vfx_category": vfx_category,
        "scale_tier": scale_tier,
        "art_style": art_style,
        "gameplay_role": gameplay_role,
        "duration": round(float(duration), 4),
        "meta": {
            "clean_reset_family": family,
            "visual_read": visual_read,
        },
        "palette": {k: normalize_color(v) for k, v in palette.items()},
        "beats": {k: round(float(v), 4) for k, v in beats.items()},
        "booth": booth,
        "layers": layers,
    }
    if hits:
        preset["hits"] = [round(float(h), 4) for h in hits]
    if points:
        preset["points"] = {k: _vec3(v) for k, v in points.items()}
    return preset


def shader_phase_veil(
    prefix: str = "phase",
    *,
    duration: float = 2.2,
    stage: str = "combat",
    actor_anim: str = "stealth_cloak",
    anim_times: Sequence[float] = (0.30, 0.85, 1.50, 1.98),
    layers_only: bool = False,
) -> dict[str, Any] | list[dict[str, Any]]:
    """Family 1 (Shader-Style Looks): 3D shader-eroded shadow veil + seamless ink pool + drifting curl wisps."""
    layers: list[dict[str, Any]] = [
        {
            "name": f"{prefix}_shadow_pool_decal",
            "kind": "decal",
            "at": 0.0,
            "life": round(duration - 0.04, 4),
            "point": [0.0, 0.04, 0.0],
            "texture": "shader_shadow_pool_decal",
            "size": [[0.0, [2.2, 1.0, 2.2]], [0.18, [7.4, 1.0, 7.4]], [0.82, [7.6, 1.0, 7.6]], [1.0, [3.0, 1.0, 3.0]]],
            "color": "obsidian_violet",
            "transparency": [[0.0, 0.92], [0.16, 0.14], [0.80, 0.18], [1.0, 1.0]],
        },
        {
            "name": f"{prefix}_rising_rim_veil",
            "kind": "mesh",
            "shape": "tube",
            "material": "SmoothPlastic",
            "texture": "shader_rim_streak",
            "surface": 1,
            "at": 0.06,
            "life": 0.72,
            "point": [0.0, 2.6, 0.0],
            "params": {"radiusTop": 1.25, "radiusBottom": 1.85, "height": 5.4, "segments": 28},
            "scale": [[0.0, [0.85, 0.45, 0.85]], [0.45, [1.0, 1.0, 1.0]], [1.0, [1.08, 1.06, 1.08]]],
            "uvScroll": [0.18, -0.85],
            "tipFade": 0.45,
            "rootFade": 0.35,
            "fresnelFade": 0.45,
            "color": "royal_violet",
            "glow": 0.55,
            "transparency": [[0.0, 0.88], [0.22, 0.18], [0.78, 0.28], [1.0, 1.0]],
        },
        {
            "name": f"{prefix}_hero_erode_veil",
            "kind": "mesh",
            "shape": "tube",
            "material": "SmoothPlastic",
            "texture": "shader_erode_veil_fb",
            "surface": 1,
            "flipbook": {"layout": "4x4", "mode": "OneShot", "fps": 20},
            "at": 0.42,
            "life": 0.82,
            "point": [0.0, 2.65, 0.0],
            "params": {"radiusTop": 1.35, "radiusBottom": 1.95, "height": 5.6, "segments": 28},
            "scale": [[0.0, [0.95, 0.92, 0.95]], [0.55, [1.05, 1.04, 1.05]], [1.0, [1.14, 1.08, 1.14]]],
            "tipFade": 0.35,
            "rootFade": 0.25,
            "fresnelFade": 0.32,
            "color": "burn_lavender",
            "glow": 0.65,
            "transparency": [[0.0, 0.55], [0.15, 0.06], [0.82, 0.14], [1.0, 1.0]],
        },
        {
            "name": f"{prefix}_erode_ribbon_left",
            "kind": "mesh",
            "shape": "cards",
            "material": "SmoothPlastic",
            "texture": "shader_erode_ribbon_fb",
            "surface": 1,
            "flipbook": {"layout": "4x4", "mode": "OneShot", "fps": 22},
            "at": 0.62,
            "life": 0.62,
            "point": [-2.1, 2.8, 0.0],
            "rotate": [0.0, 20.0, 42.0],
            "params": {"count": 2, "width": 2.3, "height": 2.3},
            "scale": [[0.0, [0.75, 0.75, 0.75]], [0.5, [1.05, 1.1, 1.05]], [1.0, [1.15, 1.18, 1.15]]],
            "edgeFade": 0.25,
            "color": "burn_lavender",
            "glow": 0.6,
            "transparency": [[0.0, 0.5], [0.2, 0.1], [1.0, 1.0]],
        },
        {
            "name": f"{prefix}_void_flow_wisps",
            "kind": "sprite",
            "texture": "shader_flow_wisp_fb",
            "flipbook": {"layout": "4x4", "mode": "Loop", "fps": 14},
            "orientation": "FacingCameraWorldUp",
            "groundLift": 1.1,
            "at": 0.95,
            "life": 0.9,
            "point": [0.0, 2.2, 0.0],
            "count": 4,
            "lifetime": [0.65, 0.9],
            "speed": [0.8, 1.8],
            "spread": 24,
            "drag": 1.6,
            "lightEmission": 0.35,
            "size": [[0.0, 1.6], [0.5, 2.3], [1.0, 1.9]],
            "color": "royal_violet",
            "transparency": [[0.0, 0.72], [0.3, 0.28], [1.0, 1.0]],
        },
        {
            "name": f"{prefix}_sparks",
            "kind": "sprite",
            "texture": "ember_spark_soft",
            "orientation": "VelocityParallel",
            "at": 0.52,
            "point": [0.0, 2.5, 0.0],
            "count": 14,
            "lifetime": [0.4, 0.75],
            "speed": [2.2, 5.4],
            "spread": 65,
            "drag": 2.4,
            "lightEmission": 0.9,
            "size": [[0.0, 0.24], [0.5, 0.16], [1.0, 0.02]],
            "color": "burn_lavender",
            "transparency": [[0.0, 0.1], [0.7, 0.25], [1.0, 1.0]],
        },
        {
            "name": f"{prefix}_reform_veil",
            "kind": "mesh",
            "shape": "tube",
            "material": "SmoothPlastic",
            "texture": "shader_rim_streak",
            "surface": 1,
            "at": 1.46,
            "life": 0.66,
            "point": [0.0, 2.6, 0.0],
            "params": {"radiusTop": 1.15, "radiusBottom": 1.7, "height": 5.3, "segments": 28},
            "scale": [[0.0, [1.18, 0.8, 1.18]], [0.55, [0.96, 1.02, 0.96]], [1.0, [0.78, 0.9, 0.78]]],
            "uvScroll": [-0.22, 0.75],
            "tipFade": 0.5,
            "rootFade": 0.4,
            "fresnelFade": 0.5,
            "color": "royal_violet",
            "glow": 0.5,
            "transparency": [[0.0, 0.85], [0.3, 0.22], [1.0, 1.0]],
        },
        {
            "name": f"{prefix}_void_light",
            "kind": "light",
            "at": 0.15,
            "life": 1.85,
            "point": [0.0, 3.2, 0.0],
            "color": "royal_violet",
            "brightness": [[0.0, 0.0], [0.35, 3.2], [0.75, 2.2], [1.0, 0.0]],
            "range": 14.0,
        },
    ]
    return _clean_reset_preset(
        family="shader_looks",
        visual_read="Warrior melts smoothly into a swirling dark-violet shadow pool via eroding 3D shadow veils, vanishes cleanly, then reforms.",
        vfx_category="dissolve_stealth",
        scale_tier="small",
        art_style="anime_sakuga",
        gameplay_role="mobility_dash",
        duration=duration,
        palette={
            "obsidian_violet": [26, 14, 48],
            "royal_violet": [118, 48, 212],
            "burn_lavender": [232, 204, 255],
        },
        beats={"pool_veil": 0.05, "erode_dissolve": 0.45, "shadow_hold": 1.1, "reform": 1.5},
        booth={"stage": stage, "actorAnim": actor_anim, "animTimes": [round(float(x), 4) for x in anim_times], "hideMarkers": True},
        layers=layers,
        layers_only=layers_only,
    )


def ocean_wave_arc(
    prefix: str = "wave",
    *,
    duration: float = 2.4,
    stage: str = "combat",
    actor_anim: str = "cast_thrust",
    anim_times: Sequence[float] = (0.18, 0.55, 1.50, 2.05),
    layers_only: bool = False,
) -> dict[str, Any] | list[dict[str, Any]]:
    """Family 2 (Water & Liquid): Sculpted translucent crescent wave shell + wet caustic trail + seafoam spray (0% Neon)."""
    layers: list[dict[str, Any]] = [
        {
            "name": f"{prefix}_wet_trail_decal",
            "kind": "decal",
            "at": 0.18,
            "life": 2.05,
            "point": [0.0, 0.04, -4.2],
            "texture": "water_wet_trail_decal",
            "size": [[0.0, [2.6, 1.0, 3.0]], [0.35, [5.6, 1.0, 10.5]], [0.85, [5.8, 1.0, 11.2]], [1.0, [5.2, 1.0, 10.0]]],
            "color": "ocean_teal",
            "transparency": [[0.0, 0.9], [0.22, 0.18], [0.8, 0.25], [1.0, 1.0]],
        },
        {
            "name": f"{prefix}_crescent_body",
            "kind": "mesh",
            "shape": "shell",
            "shell": "water_crescent_wave",
            "material": "SmoothPlastic",
            "texture": "water_caustic_flow",
            "surface": 1,
            "at": 0.24,
            "life": 1.55,
            "point": [0.0, 0.15, -1.6],
            "move": [[0.0, [0.0, 0.0, 0.0]], [0.65, [0.0, 0.0, -7.2]], [1.0, [0.0, -0.3, -9.8]]],
            "scale": [[0.0, [0.55, 0.35, 0.55]], [0.28, [1.45, 1.35, 1.45]], [0.78, [1.65, 1.22, 1.65]], [1.0, [1.75, 0.55, 1.75]]],
            "uvScroll": [0.12, -0.75],
            "tipFade": 0.16,
            "rootFade": 0.28,
            "fresnelFade": 0.38,
            "reflectance": 0.28,
            "color": "ocean_teal",
            "glow": 0.0,
            "transparency": [[0.0, 0.85], [0.16, 0.16], [0.78, 0.26], [1.0, 1.0]],
        },
        {
            "name": f"{prefix}_crescent_glass_sheen",
            "kind": "mesh",
            "shape": "shell",
            "shell": "water_crescent_wave",
            "material": "Glass",
            "texture": "water_crest_foam_streak",
            "surface": 1,
            "at": 0.26,
            "life": 1.5,
            "point": [0.0, 0.22, -1.55],
            "move": [[0.0, [0.0, 0.0, 0.0]], [0.65, [0.0, 0.0, -7.25]], [1.0, [0.0, -0.25, -9.85]]],
            "scale": [[0.0, [0.58, 0.38, 0.58]], [0.28, [1.5, 1.4, 1.5]], [0.78, [1.7, 1.26, 1.7]], [1.0, [1.78, 0.58, 1.78]]],
            "uvScroll": [0.25, -1.1],
            "tipFade": 0.12,
            "rootFade": 0.35,
            "fresnelFade": 0.48,
            "color": "seafoam_white",
            "glow": 0.0,
            "transparency": [[0.0, 0.88], [0.18, 0.28], [0.78, 0.4], [1.0, 1.0]],
        },
        {
            "name": f"{prefix}_splash_arcs",
            "kind": "sprite",
            "texture": "water_splash_arc_fb",
            "flipbook": {"layout": "4x4", "mode": "OneShot", "fps": 22},
            "orientation": "FacingCameraWorldUp",
            "groundLift": 0.9,
            "at": 0.42,
            "point": [0.0, 1.4, -4.8],
            "count": 6,
            "lifetime": [0.55, 0.85],
            "speed": [3.0, 6.2],
            "spread": 55,
            "drag": 2.2,
            "lightEmission": 0.2,
            "size": [[0.0, 1.2], [0.45, 2.2], [1.0, 1.6]],
            "color": "seafoam_white",
            "transparency": [[0.0, 0.4], [0.25, 0.12], [1.0, 1.0]],
        },
        {
            "name": f"{prefix}_foam_wisp_spray",
            "kind": "sprite",
            "texture": "water_foam_wisp",
            "orientation": "FacingCameraWorldUp",
            "groundLift": 0.65,
            "at": 0.52,
            "point": [0.0, 0.9, -6.2],
            "count": 10,
            "lifetime": [0.65, 1.15],
            "speed": [1.8, 4.6],
            "spread": 68,
            "drag": 2.6,
            "lightEmission": 0.15,
            "size": [[0.0, 0.9], [0.5, 1.8], [1.0, 2.1]],
            "color": "seafoam_white",
            "transparency": [[0.0, 0.55], [0.3, 0.24], [1.0, 1.0]],
        },
        {
            "name": f"{prefix}_caustic_light",
            "kind": "light",
            "at": 0.25,
            "life": 1.6,
            "point": [0.0, 3.6, -5.2],
            "color": "aqua_crest",
            "brightness": [[0.0, 0.0], [0.35, 3.4], [0.8, 1.8], [1.0, 0.0]],
            "range": 16.0,
        },
    ]
    return _clean_reset_preset(
        family="water_liquid",
        visual_read="Translucent sculpted ocean crescent wave sweeps forward from the caster over a glowing caustic wet trail, cresting in lacy seafoam.",
        vfx_category="liquid_water",
        scale_tier="medium",
        art_style="realistic_pbr",
        gameplay_role="line_advance",
        duration=duration,
        palette={
            "deep_ocean": [12, 62, 98],
            "ocean_teal": [28, 152, 198],
            "aqua_crest": [104, 218, 244],
            "seafoam_white": [228, 248, 255],
        },
        beats={"gather": 0.18, "crest_sweep": 0.52, "break_foam": 1.25, "settle": 1.95},
        booth={"stage": stage, "actorAnim": actor_anim, "animTimes": [round(float(x), 4) for x in anim_times], "hideMarkers": True},
        layers=layers,
        layers_only=layers_only,
    )


def sculpted_vortex_lance(
    prefix: str = "lance",
    *,
    duration: float = 2.3,
    stage: str = "combat",
    actor_anim: str = "cast_thrust",
    anim_times: Sequence[float] = (0.22, 0.58, 1.45, 1.95),
    layers_only: bool = False,
) -> dict[str, Any] | list[dict[str, Any]]:
    """Family 3 (Mesh & Silhouettes): Sculpted golden vortex_lance_helix + crescent_slash_blade wake collar."""
    layers: list[dict[str, Any]] = [
        {
            "name": f"{prefix}_outer_helix",
            "kind": "mesh",
            "shape": "shell",
            "shell": "vortex_lance_helix",
            "material": "SmoothPlastic",
            "texture": "mesh_golden_vortex_flow",
            "surface": 1,
            "at": 0.42,
            "life": 1.38,
            "point": [0.0, 2.8, -1.8],
            "rotate": [-90.0, 0.0, 0.0],
            "move": [[0.0, [0.0, 0.0, 0.0]], [0.28, [0.0, 0.0, -2.6]], [1.0, [0.0, 0.0, -5.4]]],
            "scale": [[0.0, [0.45, 0.35, 0.45]], [0.22, [1.35, 1.6, 1.35]], [0.8, [1.45, 1.75, 1.45]], [1.0, [1.1, 1.3, 1.1]]],
            "spin": [0.0, 0.0, 320.0],
            "uvScroll": [0.0, -1.6],
            "tipFade": 0.25,
            "rootFade": 0.35,
            "fresnelFade": 0.32,
            "reflectance": 0.35,
            "color": "royal_gold",
            "glow": 0.72,
            "transparency": [[0.0, 0.78], [0.16, 0.06], [0.78, 0.14], [1.0, 1.0]],
        },
        {
            "name": f"{prefix}_core_helix",
            "kind": "mesh",
            "shape": "shell",
            "shell": "vortex_lance_helix",
            "material": "Neon",
            "texture": "mesh_golden_vortex_flow",
            "surface": 1,
            "at": 0.46,
            "life": 1.25,
            "point": [0.0, 2.8, -2.0],
            "rotate": [-90.0, 0.0, 45.0],
            "move": [[0.0, [0.0, 0.0, 0.0]], [0.3, [0.0, 0.0, -2.6]], [1.0, [0.0, 0.0, -5.2]]],
            "scale": [[0.0, [0.25, 0.25, 0.25]], [0.22, [0.75, 1.45, 0.75]], [0.82, [0.82, 1.55, 0.82]], [1.0, [0.45, 1.1, 0.45]]],
            "spin": [0.0, 0.0, -420.0],
            "uvScroll": [0.0, -2.1],
            "tipFade": 0.22,
            "rootFade": 0.3,
            "fresnelFade": 0.28,
            "color": "ivory_core",
            "glow": 0.9,
            "transparency": [[0.0, 0.72], [0.16, 0.08], [0.8, 0.18], [1.0, 1.0]],
        },
        {
            "name": f"{prefix}_wake_collar",
            "kind": "mesh",
            "shape": "shell",
            "shell": "crescent_slash_blade",
            "material": "SmoothPlastic",
            "texture": "mesh_slash_energy_arc",
            "surface": 1,
            "at": 0.56,
            "life": 1.05,
            "point": [0.0, 2.8, -5.4],
            "rotate": [90.0, 0.0, 0.0],
            "scale": [[0.0, [0.6, 0.6, 0.6]], [0.25, [1.55, 1.55, 1.55]], [1.0, [2.05, 2.05, 1.35]]],
            "spin": [0.0, 260.0, 0.0],
            "tipFade": 0.24,
            "rootFade": 0.24,
            "fresnelFade": 0.35,
            "color": "royal_gold",
            "glow": 0.68,
            "transparency": [[0.0, 0.75], [0.18, 0.1], [0.76, 0.24], [1.0, 1.0]],
        },
        {
            "name": f"{prefix}_axis_beam",
            "kind": "beam",
            "texture": "mesh_golden_vortex_flow",
            "from": [0.0, 2.8, -1.2],
            "to": [0.0, 2.8, -10.4],
            "width": [[0.0, 0.15], [0.25, 0.85], [0.75, 0.6], [1.0, 0.05]],
            "taper": [0.35, 1.0],
            "grow": 0.24,
            "at": 0.52,
            "life": 1.15,
            "brightness": 1.35,
            "lightEmission": 0.9,
            "textureSpeed": 2.6,
            "color": "ivory_core",
            "fade": [[0.0, 0.2], [0.75, 0.25], [1.0, 1.0]],
        },
        {
            "name": f"{prefix}_gold_sparks",
            "kind": "sprite",
            "texture": "ember_spark_soft",
            "orientation": "VelocityParallel",
            "at": 0.54,
            "point": [0.0, 2.8, -4.2],
            "count": 16,
            "lifetime": [0.45, 0.85],
            "speed": [4.0, 9.5],
            "spread": 42,
            "drag": 2.0,
            "lightEmission": 0.9,
            "size": [[0.0, 0.3], [0.5, 0.18], [1.0, 0.02]],
            "color": "royal_gold",
            "transparency": [[0.0, 0.1], [0.7, 0.25], [1.0, 1.0]],
        },
        {
            "name": f"{prefix}_key_light",
            "kind": "light",
            "at": 0.42,
            "life": 1.45,
            "point": [0.0, 4.2, -4.5],
            "color": "royal_gold",
            "brightness": [[0.0, 0.0], [0.28, 3.8], [0.75, 2.4], [1.0, 0.0]],
            "range": 16.0,
        },
    ]
    return _clean_reset_preset(
        family="mesh_silhouettes",
        visual_read="Sculpted golden helical lance spirals forward from the caster's thrust, framed by a spinning crescent shock collar.",
        vfx_category="mesh_aura",
        scale_tier="medium",
        art_style="anime_sakuga",
        gameplay_role="projectile",
        duration=duration,
        palette={
            "ivory_core": [255, 248, 225],
            "royal_gold": [245, 184, 46],
            "obsidian_indigo": [24, 18, 56],
        },
        beats={"coil_charge": 0.08, "lance_thrust": 0.46, "apex_collar": 1.12, "unwind": 1.75},
        booth={"stage": stage, "actorAnim": actor_anim, "animTimes": [round(float(x), 4) for x in anim_times], "hideMarkers": True},
        hits=[0.72, 1.32],
        layers=layers,
        layers_only=layers_only,
    )


def sakuga_ink_slash(
    prefix: str = "sakuga",
    *,
    duration: float = 1.6,
    stage: str = "combat",
    actor_anim: str = "blade_draw",
    anim_times: Sequence[float] = (0.14, 0.42, 0.88, 1.35),
    layers_only: bool = False,
) -> dict[str, Any] | list[dict[str, Any]]:
    """Family 4 (2D Anime / Sakuga): Hand-inked stepped cel slash arc + Kanada star sparks + inked puff."""
    layers: list[dict[str, Any]] = [
        {
            "name": f"{prefix}_draw_slash_arc",
            "kind": "mesh",
            "shape": "shell",
            "shell": "crescent_slash_blade",
            "material": "SmoothPlastic",
            "texture": "sakuga_draw_slash_fb",
            "surface": 1,
            "flipbook": {"layout": "4x4", "mode": "OneShot", "fps": 24},
            "step": 12,
            "toon": True,
            "outline": [18, 12, 22],
            "at": 0.34,
            "life": 0.56,
            "point": [0.0, 2.75, -1.6],
            "rotate": [16.0, 12.0, -24.0],
            "scale": [[0.0, [0.7, 0.7, 0.7]], [0.22, [2.15, 2.15, 2.15]], [1.0, [2.35, 2.35, 2.35]]],
            "tipFade": 0.16,
            "rootFade": 0.16,
            "color": "crimson_slash",
            "glow": 0.45,
            "transparency": [[0.0, 0.2], [0.15, 0.0], [0.75, 0.12], [1.0, 1.0]],
        },
        {
            "name": f"{prefix}_speed_cut_line",
            "kind": "mesh",
            "shape": "cards",
            "material": "SmoothPlastic",
            "texture": "sakuga_speed_slash_cut",
            "surface": 1,
            "step": 12,
            "at": 0.40,
            "life": 0.28,
            "point": [0.0, 2.8, -2.1],
            "rotate": [0.0, 0.0, -18.0],
            "params": {"count": 2, "width": 5.8, "height": 1.1},
            "scale": [[0.0, [0.35, 0.6, 0.35]], [0.2, [1.25, 1.0, 1.25]], [1.0, [1.55, 0.25, 1.55]]],
            "edgeFade": 0.2,
            "color": "sakuga_ivory",
            "glow": 0.6,
            "transparency": [[0.0, 0.15], [0.25, 0.0], [1.0, 1.0]],
        },
        {
            "name": f"{prefix}_cel_sparks",
            "kind": "sprite",
            "texture": "sakuga_cel_sparks_fb",
            "flipbook": {"layout": "4x4", "mode": "OneShot", "fps": 20},
            "orientation": "FacingCameraWorldUp",
            "step": 12,
            "at": 0.42,
            "point": [0.0, 2.75, -1.8],
            "count": 8,
            "lifetime": [0.28, 0.52],
            "speed": [4.5, 9.5],
            "spread": 72,
            "drag": 2.8,
            "lightEmission": 0.75,
            "size": [[0.0, 1.05], [0.45, 1.35], [1.0, 0.2]],
            "color": "kanada_gold",
            "transparency": [[0.0, 0.05], [0.75, 0.2], [1.0, 1.0]],
        },
        {
            "name": f"{prefix}_ink_burst_puff",
            "kind": "sprite",
            "texture": "sakuga_ink_burst_fb",
            "flipbook": {"layout": "4x4", "mode": "OneShot", "fps": 18},
            "orientation": "FacingCameraWorldUp",
            "groundLift": 0.75,
            "step": 12,
            "at": 0.46,
            "point": [-0.8, 1.8, -1.5],
            "count": 3,
            "lifetime": [0.55, 0.85],
            "speed": [1.8, 3.6],
            "spread": 40,
            "drag": 2.4,
            "lightEmission": 0.1,
            "size": [[0.0, 1.5], [0.45, 2.4], [1.0, 2.7]],
            "color": "ink_charcoal",
            "transparency": [[0.0, 0.2], [0.65, 0.3], [1.0, 1.0]],
        },
        {
            "name": f"{prefix}_impact_flash",
            "kind": "impact",
            "impactMode": "slash_split",
            "at": 0.42,
            "life": 0.065,
            "tint": "sakuga_ivory",
        },
        {
            "name": f"{prefix}_hit_light",
            "kind": "light",
            "at": 0.38,
            "life": 0.42,
            "point": [0.0, 3.4, -1.8],
            "color": "crimson_slash",
            "brightness": [[0.0, 0.0], [0.22, 3.2], [1.0, 0.0]],
            "range": 12.0,
        },
    ]
    return _clean_reset_preset(
        family="anime_sakuga",
        visual_read="Hand-inked crimson cel slash cuts cleanly across the warrior's draw with golden Kanada star sparks and bold ink smoke.",
        vfx_category="pure_slash",
        scale_tier="small",
        art_style="anime_sakuga",
        gameplay_role="melee_combo",
        duration=duration,
        palette={
            "crimson_slash": [238, 52, 86],
            "sakuga_ivory": [255, 244, 240],
            "kanada_gold": [252, 212, 68],
            "ink_charcoal": [28, 22, 30],
        },
        beats={"sheathe_glint": 0.08, "draw_cut": 0.38, "ink_aftermath": 0.82},
        booth={"stage": stage, "actorAnim": actor_anim, "animTimes": [round(float(x), 4) for x in anim_times], "hideMarkers": True},
        hits=[0.42],
        layers=layers,
        layers_only=layers_only,
    )


def blade_combo_trail(
    prefix: str = "blade",
    *,
    duration: float = 2.0,
    stage: str = "combat",
    actor_anim: str = "blade_combo",
    anim_times: Sequence[float] = (0.20, 0.70, 1.25, 1.80),
    layers_only: bool = False,
) -> dict[str, Any] | list[dict[str, Any]]:
    """Family 5 (Trails & Character-Attached): Dual @blade welded ribbons + sculpted crescent slash + storm sparks."""
    layers: list[dict[str, Any]] = [
        {
            "name": f"{prefix}_main_ribbon",
            "kind": "trail",
            "target": "@blade",
            "span": [[0.0, 0.0, 0.45], [0.0, 0.0, -2.55]],
            "texture": "pulsar_ribbon_skin",
            "at": 0.14,
            "life": 1.48,
            "lifetime": 0.34,
            "softCap": 0.25,
            "lightEmission": 0.85,
            "color": "storm_cyan",
            "transparency": [[0.0, 0.08], [0.65, 0.22], [1.0, 1.0]],
        },
        {
            "name": f"{prefix}_edge_streak",
            "kind": "trail",
            "target": "@blade",
            "span": [[0.0, 0.0, -1.05], [0.0, 0.0, -2.62]],
            "texture": "blade_slash_streak",
            "at": 0.16,
            "life": 1.44,
            "lifetime": 0.26,
            "softCap": 0.3,
            "lightEmission": 0.95,
            "color": "arc_white",
            "transparency": [[0.0, 0.04], [0.6, 0.18], [1.0, 1.0]],
        },
        {
            "name": f"{prefix}_hit1_crescent",
            "kind": "mesh",
            "shape": "shell",
            "shell": "crescent_slash_blade",
            "material": "SmoothPlastic",
            "texture": "pulsar_ribbon_skin",
            "surface": 1,
            "at": 0.44,
            "life": 0.42,
            "point": [0.0, 2.7, -1.8],
            "rotate": [14.0, 22.0, -26.0],
            "scale": [[0.0, [0.75, 0.75, 0.75]], [0.25, [1.85, 1.85, 1.85]], [1.0, [2.15, 2.15, 2.15]]],
            "tipFade": 0.22,
            "rootFade": 0.22,
            "fresnelFade": 0.32,
            "color": "storm_cyan",
            "glow": 0.62,
            "transparency": [[0.0, 0.4], [0.18, 0.06], [1.0, 1.0]],
        },
        {
            "name": f"{prefix}_hit2_spin_crescent",
            "kind": "mesh",
            "shape": "shell",
            "shell": "crescent_slash_blade",
            "material": "SmoothPlastic",
            "texture": "blade_slash_streak",
            "surface": 1,
            "at": 0.96,
            "life": 0.48,
            "point": [0.0, 2.9, -2.0],
            "rotate": [-18.0, -24.0, 32.0],
            "scale": [[0.0, [0.8, 0.8, 0.8]], [0.22, [2.1, 2.1, 2.1]], [1.0, [2.4, 2.4, 2.4]]],
            "tipFade": 0.2,
            "rootFade": 0.2,
            "fresnelFade": 0.35,
            "color": "electric_cobalt",
            "glow": 0.65,
            "transparency": [[0.0, 0.35], [0.16, 0.05], [1.0, 1.0]],
        },
        {
            "name": f"{prefix}_storm_sparks",
            "kind": "sprite",
            "texture": "ember_spark_soft",
            "orientation": "VelocityParallel",
            "at": 0.48,
            "point": [0.0, 2.6, -1.6],
            "count": 18,
            "lifetime": [0.35, 0.75],
            "speed": [4.0, 9.5],
            "spread": 75,
            "drag": 2.4,
            "lightEmission": 0.95,
            "size": [[0.0, 0.26], [0.5, 0.16], [1.0, 0.02]],
            "color": "storm_cyan",
            "transparency": [[0.0, 0.08], [0.7, 0.25], [1.0, 1.0]],
        },
        {
            "name": f"{prefix}_combo_light",
            "kind": "light",
            "at": 0.42,
            "life": 1.15,
            "point": [0.0, 3.6, -1.8],
            "color": "storm_cyan",
            "brightness": [[0.0, 0.0], [0.18, 3.2], [0.55, 3.6], [1.0, 0.0]],
            "range": 14.0,
        },
    ]
    return _clean_reset_preset(
        family="trails_character",
        visual_read="Live electric-cyan ribbons weld to the swinging katana across a 2-hit storm combo, accented by crescent arcs and sparks.",
        vfx_category="pure_slash",
        scale_tier="small",
        art_style="anime_sakuga",
        gameplay_role="melee_combo",
        duration=duration,
        palette={
            "arc_white": [235, 250, 255],
            "storm_cyan": [76, 206, 255],
            "electric_cobalt": [42, 112, 245],
        },
        beats={"ignite": 0.14, "forehand_slash": 0.48, "spin_finisher": 1.02, "recovery": 1.55},
        booth={"stage": stage, "actorAnim": actor_anim, "animTimes": [round(float(x), 4) for x in anim_times], "hideMarkers": True},
        hits=[0.50, 1.04],
        layers=layers,
        layers_only=layers_only,
    )


def daylight_kinetic_shatter(
    prefix: str = "shatter",
    *,
    duration: float = 2.4,
    stage: str = "combat",
    actor_anim: str = "ground_slam",
    anim_times: Sequence[float] = (0.18, 0.52, 1.35, 2.00),
    layers_only: bool = False,
) -> dict[str, Any] | list[dict[str, Any]]:
    """Family 6 (Physics & Daylight PBR): Voronoi crater + matte dust plume + flying gravel chunks (0% Neon)."""
    layers: list[dict[str, Any]] = [
        {
            "name": f"{prefix}_crater_decal",
            "kind": "decal",
            "at": 0.48,
            "life": 1.85,
            "point": [0.0, 0.04, -1.6],
            "texture": "pbr_ground_crater_decal",
            "size": [[0.0, [2.0, 1.0, 2.0]], [0.14, [8.6, 1.0, 8.6]], [0.85, [8.8, 1.0, 8.8]], [1.0, [8.8, 1.0, 8.8]]],
            "color": "charcoal_crack",
            "transparency": [[0.0, 0.8], [0.1, 0.06], [0.82, 0.14], [1.0, 1.0]],
        },
        {
            "name": f"{prefix}_voronoi_crater",
            "kind": "crater",
            "at": 0.50,
            "life": 1.75,
            "point": [0.0, 0.0, -1.6],
            "radius": 4.4,
            "material": "Concrete",
            "color": "limestone_slab",
        },
        {
            "name": f"{prefix}_slab_debris",
            "kind": "debris",
            "shape": "rock",
            "style": "yutapon",
            "material": "Concrete",
            "at": 0.50,
            "life": 1.55,
            "point": [0.0, 0.35, -1.6],
            "count": 14,
            "size": [0.45, 1.05],
            "speed": [9.0, 19.5],
            "spread": 62,
            "gravity": 38.0,
            "color": "limestone_slab",
        },
        {
            "name": f"{prefix}_matte_dust_plume",
            "kind": "sprite",
            "texture": "pbr_matte_dust_plume_fb",
            "flipbook": {"layout": "4x4", "mode": "OneShot", "fps": 14},
            "orientation": "FacingCameraWorldUp",
            "groundLift": 1.25,
            "at": 0.52,
            "point": [0.0, 0.6, -1.6],
            "shape": {"type": "Disc", "size": [5.2, 1.0, 5.2], "style": "Surface"},
            "count": 10,
            "lifetime": [1.05, 1.55],
            "speed": [2.2, 5.4],
            "spread": 48,
            "drag": 2.4,
            "lightEmission": 0.0,
            "size": [[0.0, 2.2], [0.4, 3.8], [1.0, 4.4]],
            "color": "warm_loam_dust",
            "transparency": [[0.0, 0.45], [0.22, 0.16], [0.78, 0.36], [1.0, 1.0]],
        },
        {
            "name": f"{prefix}_gravel_spray",
            "kind": "sprite",
            "texture": "pbr_gravel_debris_spray",
            "orientation": "VelocityParallel",
            "at": 0.50,
            "point": [0.0, 0.45, -1.6],
            "count": 18,
            "lifetime": [0.55, 1.05],
            "speed": [7.5, 15.0],
            "spread": 68,
            "drag": 1.6,
            "lightEmission": 0.0,
            "size": [[0.0, 0.45], [0.5, 0.35], [1.0, 0.12]],
            "color": "charcoal_crack",
            "transparency": [[0.0, 0.08], [0.75, 0.25], [1.0, 1.0]],
        },
        {
            "name": f"{prefix}_camera_shake",
            "kind": "shake",
            "at": 0.50,
            "life": 0.32,
            "amplitude": [[0.0, 1.15], [0.4, 0.45], [1.0, 0.0]],
            "kick": [0.45, -0.8],
        },
    ]
    return _clean_reset_preset(
        family="physics_daylight_pbr",
        visual_read="Warrior slams the ground in broad daylight, heaving cracked limestone slabs and a billowing matte earthen dust cloud with zero Neon.",
        vfx_category="impact_explosion",
        scale_tier="medium",
        art_style="realistic_pbr",
        gameplay_role="tactical_breach",
        duration=duration,
        palette={
            "limestone_slab": [172, 164, 150],
            "warm_loam_dust": [148, 122, 92],
            "charcoal_crack": [58, 52, 46],
        },
        beats={"slam_windup": 0.12, "crater_impact": 0.50, "dust_billow": 1.15, "settle": 1.9},
        booth={"stage": stage, "sky": "day", "ground": "Sand", "actorAnim": actor_anim, "animTimes": [round(float(x), 4) for x in anim_times], "hideMarkers": True},
        hits=[0.50],
        layers=layers,
        layers_only=layers_only,
    )


def aegis_hex_shield(
    prefix: str = "aegis",
    *,
    duration: float = 2.2,
    stage: str = "duel",
    actor_anim: str = "cast_thrust",
    anim_times: Sequence[float] = (0.15, 0.48, 1.35, 1.85),
    target_anim: str = "guard_brace",
    target_anim_times: Sequence[float] = (0.15, 0.55, 1.35, 1.90),
    target_pos: Sequence[float] = (0.0, 0.0, -10.0),
    layers_only: bool = False,
) -> dict[str, Any] | list[dict[str, Any]]:
    """Family 7 (Shield & Parry): Sculpted hex_aegis_buckler + hex impact ripple + golden parry deflect sparks."""
    tp = _vec3(target_pos)
    shield_pt = [tp[0], round(tp[1] + 2.8, 4), round(tp[2] + 1.45, 4)]
    layers: list[dict[str, Any]] = [
        {
            "name": f"{prefix}_incoming_bolt",
            "kind": "beam",
            "texture": "blade_slash_streak",
            "from": [0.0, 2.85, -1.2],
            "to": shield_pt,
            "width": [[0.0, 0.45], [0.65, 0.52], [1.0, 0.08]],
            "taper": [0.3, 1.0],
            "grow": 0.24,
            "at": 0.26,
            "life": 0.42,
            "brightness": 1.4,
            "lightEmission": 0.9,
            "textureSpeed": 3.0,
            "color": "parry_gold",
            "fade": [[0.0, 0.1], [0.7, 0.2], [1.0, 1.0]],
        },
        {
            "name": f"{prefix}_buckler_shell",
            "kind": "mesh",
            "shape": "shell",
            "shell": "hex_aegis_buckler",
            "material": "Glass",
            "texture": "shield_hex_grid_flow",
            "surface": 1,
            "at": 0.14,
            "life": 1.72,
            "point": shield_pt,
            "scale": [[0.0, [0.4, 0.4, 0.4]], [0.16, [1.2, 1.2, 1.2]], [0.85, [1.22, 1.22, 1.22]], [1.0, [0.75, 0.75, 0.75]]],
            "uvScroll": [0.12, 0.28],
            "fresnelFade": 0.35,
            "color": "aegis_cyan",
            "glow": 0.55,
            "transparency": [[0.0, 0.88], [0.14, 0.22], [0.82, 0.28], [1.0, 1.0]],
        },
        {
            "name": f"{prefix}_hex_ripple_hit",
            "kind": "mesh",
            "shape": "shell",
            "shell": "hex_aegis_buckler",
            "material": "Neon",
            "texture": "shield_hex_ripple_fb",
            "surface": 1,
            "flipbook": {"layout": "4x4", "mode": "OneShot", "fps": 22},
            "at": 0.52,
            "life": 0.72,
            "point": [shield_pt[0], shield_pt[1], round(shield_pt[2] + 0.08, 4)],
            "scale": [[0.0, [0.95, 0.95, 0.95]], [0.35, [1.28, 1.28, 1.28]], [1.0, [1.34, 1.34, 1.34]]],
            "fresnelFade": 0.25,
            "color": "parry_gold",
            "glow": 0.85,
            "transparency": [[0.0, 0.3], [0.18, 0.06], [1.0, 1.0]],
        },
        {
            "name": f"{prefix}_deflect_sparks",
            "kind": "sprite",
            "texture": "parry_deflect_spark_fb",
            "flipbook": {"layout": "4x4", "mode": "OneShot", "fps": 24},
            "orientation": "VelocityParallel",
            "at": 0.54,
            "point": [shield_pt[0], shield_pt[1], round(shield_pt[2] + 0.15, 4)],
            "count": 12,
            "lifetime": [0.32, 0.58],
            "speed": [5.0, 11.0],
            "spread": 68,
            "drag": 2.4,
            "lightEmission": 0.95,
            "size": [[0.0, 0.95], [0.45, 0.65], [1.0, 0.12]],
            "color": "parry_gold",
            "transparency": [[0.0, 0.05], [0.7, 0.2], [1.0, 1.0]],
        },
        {
            "name": f"{prefix}_shield_light",
            "kind": "light",
            "at": 0.18,
            "life": 1.65,
            "point": [shield_pt[0], round(shield_pt[1] + 0.6, 4), round(shield_pt[2] + 0.8, 4)],
            "color": "aegis_cyan",
            "brightness": [[0.0, 0.0], [0.22, 2.6], [0.36, 4.0], [0.8, 1.8], [1.0, 0.0]],
            "range": 14.0,
        },
    ]
    return _clean_reset_preset(
        family="shield_parry",
        visual_read="Defender raises a glowing hexagonal cyan buckler that blocks an incoming bolt with a crisp golden hex-ripple and deflect sparks.",
        vfx_category="mesh_aura",
        scale_tier="small",
        art_style="scifi_holo",
        gameplay_role="shield_counter",
        duration=duration,
        palette={
            "aegis_cyan": [64, 212, 252],
            "deep_cobalt": [24, 68, 152],
            "parry_gold": [255, 224, 112],
        },
        beats={"guard_raise": 0.14, "bolt_impact": 0.52, "ripple_hold": 1.1, "guard_lower": 1.75},
        booth={
            "stage": stage,
            "targetPos": tp,
            "actorAnim": actor_anim,
            "animTimes": [round(float(x), 4) for x in anim_times],
            "targetAnim": target_anim,
            "targetAnimTimes": [round(float(x), 4) for x in target_anim_times],
            "hideMarkers": True,
        },
        hits=[0.54],
        layers=layers,
        layers_only=layers_only,
    )


def lotus_heal_sanctuary(
    prefix: str = "heal",
    *,
    duration: float = 2.6,
    stage: str = "combat",
    actor_anim: str = "flame_stance",
    anim_times: Sequence[float] = (0.20, 0.70, 1.80, 2.35),
    layers_only: bool = False,
) -> dict[str, Any] | list[dict[str, Any]]:
    """Family 8 (Healing & Support): Sculpted lotus_petal_bloom + emerald ribbon veil + drifting lotus petals."""
    layers: list[dict[str, Any]] = [
        {
            "name": f"{prefix}_botanical_decal",
            "kind": "decal",
            "at": 0.05,
            "life": 2.45,
            "point": [0.0, 0.04, 0.0],
            "texture": "heal_botanical_decal",
            "size": [[0.0, [2.4, 1.0, 2.4]], [0.22, [7.6, 1.0, 7.6]], [0.82, [7.8, 1.0, 7.8]], [1.0, [4.8, 1.0, 4.8]]],
            "color": "jade_emerald",
            "transparency": [[0.0, 0.92], [0.18, 0.14], [0.8, 0.22], [1.0, 1.0]],
        },
        {
            "name": f"{prefix}_lotus_crown",
            "kind": "mesh",
            "shape": "shell",
            "shell": "lotus_petal_bloom",
            "material": "SmoothPlastic",
            "texture": "heal_ribbon_flow",
            "surface": 1,
            "at": 0.16,
            "life": 2.15,
            "point": [0.0, 0.12, 0.0],
            "scale": [[0.0, [0.45, 0.25, 0.45]], [0.24, [1.55, 1.25, 1.55]], [0.82, [1.72, 1.3, 1.72]], [1.0, [1.85, 0.75, 1.85]]],
            "spin": [0.0, 28.0, 0.0],
            "tipFade": 0.36,
            "rootFade": 0.28,
            "fresnelFade": 0.38,
            "color": "jade_emerald",
            "glow": 0.58,
            "transparency": [[0.0, 0.88], [0.18, 0.16], [0.8, 0.28], [1.0, 1.0]],
        },
        {
            "name": f"{prefix}_ascending_ribbon_veil",
            "kind": "mesh",
            "shape": "tube",
            "material": "SmoothPlastic",
            "texture": "heal_ribbon_flow",
            "surface": 1,
            "at": 0.34,
            "life": 1.85,
            "point": [0.0, 2.7, 0.0],
            "params": {"radiusTop": 1.55, "radiusBottom": 1.85, "height": 5.4, "segments": 28},
            "scale": [[0.0, [0.85, 0.5, 0.85]], [0.3, [1.02, 1.0, 1.02]], [1.0, [1.14, 1.08, 1.14]]],
            "uvScroll": [0.14, -0.65],
            "tipFade": 0.46,
            "rootFade": 0.36,
            "fresnelFade": 0.44,
            "color": "warm_gold",
            "glow": 0.55,
            "transparency": [[0.0, 0.9], [0.22, 0.24], [0.78, 0.36], [1.0, 1.0]],
        },
        {
            "name": f"{prefix}_drifting_petals",
            "kind": "sprite",
            "texture": "heal_petal_drift_fb",
            "flipbook": {"layout": "4x4", "mode": "Loop", "fps": 16},
            "orientation": "FacingCameraWorldUp",
            "groundLift": 0.8,
            "at": 0.32,
            "point": [0.0, 1.2, 0.0],
            "shape": {"type": "Disc", "size": [4.2, 1.0, 4.2], "style": "Surface"},
            "count": 14,
            "lifetime": [1.0, 1.65],
            "speed": [1.4, 3.2],
            "spread": 30,
            "drag": 1.2,
            "lightEmission": 0.75,
            "size": [[0.0, 0.45], [0.45, 0.68], [1.0, 0.28]],
            "color": "mint_blossom",
            "transparency": [[0.0, 0.6], [0.2, 0.08], [0.8, 0.2], [1.0, 1.0]],
        },
        {
            "name": f"{prefix}_sanctuary_light",
            "kind": "light",
            "at": 0.14,
            "life": 2.25,
            "point": [0.0, 3.8, 0.0],
            "color": "jade_emerald",
            "brightness": [[0.0, 0.0], [0.28, 3.0], [0.78, 2.2], [1.0, 0.0]],
            "range": 15.0,
        },
    ]
    return _clean_reset_preset(
        family="healing_support",
        visual_read="Emerald botanical lotus unfurls beneath the channeling hero as golden healing streams and drifting petals rise gently upward.",
        vfx_category="mesh_aura",
        scale_tier="medium",
        art_style="anime_sakuga",
        gameplay_role="heal_buff",
        duration=duration,
        palette={
            "jade_emerald": [46, 204, 132],
            "mint_blossom": [156, 248, 204],
            "warm_gold": [248, 218, 126],
        },
        beats={"seal_bloom": 0.08, "lotus_unfurl": 0.35, "petal_rise": 1.25, "calm_fade": 2.1},
        booth={"stage": stage, "actorAnim": actor_anim, "animTimes": [round(float(x), 4) for x in anim_times], "hideMarkers": True},
        layers=layers,
        layers_only=layers_only,
    )


def glacial_spire_freeze(
    prefix: str = "frost",
    *,
    duration: float = 2.4,
    stage: str = "duel",
    actor_anim: str = "cast_thrust",
    anim_times: Sequence[float] = (0.15, 0.48, 1.35, 1.90),
    target_anim: str = "hit_stagger",
    target_anim_times: Sequence[float] = (0.35, 0.70, 1.50, 2.05),
    target_pos: Sequence[float] = (0.0, 0.0, -10.0),
    layers_only: bool = False,
) -> dict[str, Any] | list[dict[str, Any]]:
    """Family 9 (Ice & Crystallization): Sculpted glacial_crystal_cluster + dendritic frost rime + glittering frost vapor."""
    tp = _vec3(target_pos)
    layers: list[dict[str, Any]] = [
        {
            "name": f"{prefix}_rime_ground_decal",
            "kind": "decal",
            "at": 0.22,
            "life": 2.05,
            "point": [tp[0], round(tp[1] + 0.04, 4), tp[2]],
            "texture": "frost_ground_rime_decal",
            "size": [[0.0, [1.8, 1.0, 1.8]], [0.18, [7.8, 1.0, 7.8]], [0.85, [8.2, 1.0, 8.2]], [1.0, [6.2, 1.0, 6.2]]],
            "color": "glacial_cyan",
            "transparency": [[0.0, 0.9], [0.14, 0.12], [0.82, 0.2], [1.0, 1.0]],
        },
        {
            "name": f"{prefix}_crystal_cluster",
            "kind": "mesh",
            "shape": "shell",
            "shell": "glacial_crystal_cluster",
            "material": "Glass",
            "texture": "frost_crystal_refract",
            "surface": 1,
            "at": 0.34,
            "life": 1.68,
            "point": [tp[0], round(tp[1] + 0.05, 4), tp[2]],
            "scale": [[0.0, [0.45, 0.12, 0.45]], [0.16, [1.35, 1.32, 1.35]], [0.82, [1.38, 1.35, 1.38]], [1.0, [1.1, 0.65, 1.1]]],
            "tipFade": 0.14,
            "rootFade": 0.18,
            "fresnelFade": 0.32,
            "reflectance": 0.35,
            "color": "glacial_cyan",
            "glow": 0.35,
            "transparency": [[0.0, 0.8], [0.12, 0.16], [0.82, 0.22], [1.0, 1.0]],
        },
        {
            "name": f"{prefix}_mist_shards",
            "kind": "sprite",
            "texture": "frost_mist_shard_fb",
            "flipbook": {"layout": "4x4", "mode": "OneShot", "fps": 18},
            "orientation": "FacingCameraWorldUp",
            "groundLift": 0.9,
            "at": 0.38,
            "point": [tp[0], round(tp[1] + 2.2, 4), tp[2]],
            "count": 8,
            "lifetime": [0.75, 1.25],
            "speed": [1.8, 4.6],
            "spread": 58,
            "drag": 2.2,
            "lightEmission": 0.45,
            "size": [[0.0, 1.4], [0.45, 2.3], [1.0, 2.0]],
            "color": "frost_white",
            "transparency": [[0.0, 0.5], [0.22, 0.18], [1.0, 1.0]],
        },
        {
            "name": f"{prefix}_arctic_light",
            "kind": "light",
            "at": 0.30,
            "life": 1.75,
            "point": [tp[0], round(tp[1] + 4.0, 4), round(tp[2] + 1.5, 4)],
            "color": "glacial_cyan",
            "brightness": [[0.0, 0.0], [0.2, 3.4], [0.78, 2.0], [1.0, 0.0]],
            "range": 15.0,
        },
    ]
    return _clean_reset_preset(
        family="ice_crystallization",
        visual_read="Dendritic frost rime races across the floor as razor-faceted glacial crystal spires erupt around the staggered target in cold diamond mist.",
        vfx_category="mesh_aura",
        scale_tier="medium",
        art_style="realistic_pbr",
        gameplay_role="tactical_breach",
        duration=duration,
        palette={
            "arctic_cobalt": [28, 86, 168],
            "glacial_cyan": [116, 218, 250],
            "frost_white": [234, 248, 255],
        },
        beats={"rime_spread": 0.22, "crystal_erupt": 0.38, "freeze_hold": 1.15, "thaw_fade": 1.9},
        booth={
            "stage": stage,
            "targetPos": tp,
            "actorAnim": actor_anim,
            "animTimes": [round(float(x), 4) for x in anim_times],
            "targetAnim": target_anim,
            "targetAnimTimes": [round(float(x), 4) for x in target_anim_times],
            "hideMarkers": True,
        },
        hits=[0.42],
        layers=layers,
        layers_only=layers_only,
    )


CLEAN_RESET_FAMILY_BUILDERS: dict[str, Any] = {
    "shader_looks": shader_phase_veil,
    "water_liquid": ocean_wave_arc,
    "mesh_silhouettes": sculpted_vortex_lance,
    "anime_sakuga": sakuga_ink_slash,
    "trails_character": blade_combo_trail,
    "physics_daylight_pbr": daylight_kinetic_shatter,
    "shield_parry": aegis_hex_shield,
    "healing_support": lotus_heal_sanctuary,
    "ice_crystallization": glacial_spire_freeze,
}
