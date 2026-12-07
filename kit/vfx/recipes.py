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
