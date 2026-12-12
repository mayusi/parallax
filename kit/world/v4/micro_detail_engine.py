"""micro_detail_engine.py -- Blender-Native Small-Detail Decals, Foundation Skirts & Cables (World v4.5).

Provides reusable micro-detail geometry and Cycles PBR builders that eliminate raw CG seams,
blank flat walls, and sterile architectural transitions across all World v4.5 biomes:
  - `project_surface_decals`: BVHTree-raycast alpha-blended surface decals (`grime_streak`,
    `moss_patch`, `hazard_stripe`, `rust_stain`, `poster_sheet`) seated strictly flush at
    `hit_pos + hit_normal * 0.008` with `visible_shadow = False` and `obj["v4_decal"] = True`.
  - `build_foundation_transition_skirts`: BVH-grounded organic perimeter scree, pebbles,
    mossy earth collars, and fallen leaf beds embedded `-0.08` studs into sloped terrain.
  - `route_cables_and_conduits`: multi-wire catenary cable bundles with wall-mounted
    cylindrical insulators AND swept metallic wall conduits with smooth 90-degree elbows,
    bolted wall saddle clamps, and beveled steel junction boxes.

Pure-Python math helpers (`compute_catenary_points`, `compute_conduit_polyline`,
`compute_skirt_ring_samples`) have zero `bpy`/`bmesh` dependencies and are testable outside Blender.
"""

from __future__ import annotations

import math
import os
import random
import sys
from typing import Any, Iterable, Sequence

HERE = os.path.dirname(os.path.abspath(__file__))
if HERE not in sys.path:
    sys.path.insert(0, HERE)

import placement_audit  # noqa: E402

DECAL_KINDS = frozenset({
    "grime_streak",
    "moss_patch",
    "hazard_stripe",
    "rust_stain",
    "poster_sheet",
})

SKIRT_STYLES = frozenset({
    "moss_scree",
    "pebble_gravel",
    "fallen_leaves",
})

ROUTE_KINDS = frozenset({
    "catenary_cable",
    "wall_conduit",
})

DECAL_SURFACE_OFFSET = 0.008
DEFAULT_SKIRT_EMBED_DEPTH = 0.08

Vec3 = tuple[float, float, float]


# ---------------------------------------------------------------------------
# Pure-Python Math & Sampling Helpers (Importable/Testable Outside Blender)
# ---------------------------------------------------------------------------


def _as_vec3(pt: Sequence[float]) -> Vec3:
    if len(pt) < 3:
        raise ValueError(f"Expected 3D point [x, y, z], got {pt!r}")
    return (float(pt[0]), float(pt[1]), float(pt[2]))


def _v_sub(a: Vec3, b: Vec3) -> Vec3:
    return (a[0] - b[0], a[1] - b[1], a[2] - b[2])


def _v_add(a: Vec3, b: Vec3) -> Vec3:
    return (a[0] + b[0], a[1] + b[1], a[2] + b[2])


def _v_scale(a: Vec3, s: float) -> Vec3:
    return (a[0] * s, a[1] * s, a[2] * s)


def _v_len(a: Vec3) -> float:
    return math.sqrt(a[0] * a[0] + a[1] * a[1] + a[2] * a[2])


def _v_norm(a: Vec3, fallback: Vec3 = (0.0, 0.0, 1.0)) -> Vec3:
    l = _v_len(a)
    if l < 1e-9:
        return fallback
    return (a[0] / l, a[1] / l, a[2] / l)


def _v_dot(a: Vec3, b: Vec3) -> float:
    return a[0] * b[0] + a[1] * b[1] + a[2] * b[2]


def compute_catenary_points(
    p0: Sequence[float],
    p1: Sequence[float],
    sag: float,
    steps: int = 12,
) -> list[Vec3]:
    """Compute a physically shaped 3D sagging catenary polyline from `p0` to `p1`.

    Returns `steps + 1` points with exact endpoints (`pts[0] == p0`, `pts[-1] == p1`)
    and exact vertical drop `sag` in `-Z` at midpoint `t = 0.5`.
    """
    a = _as_vec3(p0)
    b = _as_vec3(p1)
    n = max(2, int(steps))
    s = float(sag)

    # Catenary shape factor (smoothly approaches parabolic 4t(1-t) as c -> 0,
    # with authentic catenary tension profile at c = 1.25).
    c = 1.25
    denom = math.cosh(c) - 1.0

    pts: list[Vec3] = []
    for k in range(n + 1):
        t = k / float(n)
        x = a[0] + (b[0] - a[0]) * t
        y = a[1] + (b[1] - a[1]) * t
        z_lin = a[2] + (b[2] - a[2]) * t
        if k == 0 or k == n or abs(s) < 1e-12:
            drop = 0.0
        else:
            drop = s * ((math.cosh(c) - math.cosh(c * (2.0 * t - 1.0))) / denom)
        pts.append((x, y, z_lin - drop))
    return pts


def compute_conduit_polyline(
    waypoints: Sequence[Sequence[float]],
    elbow_radius: float = 0.32,
    elbow_segments: int = 5,
) -> list[Vec3]:
    """Round sharp corners of a 3D conduit waypoint polyline into smooth beveled elbows."""
    raw = [_as_vec3(w) for w in waypoints]
    if len(raw) <= 2:
        return raw

    # Remove consecutive duplicate waypoints
    clean: list[Vec3] = [raw[0]]
    for pt in raw[1:]:
        if _v_len(_v_sub(pt, clean[-1])) > 1e-5:
            clean.append(pt)
    if len(clean) <= 2:
        return clean

    r_req = max(0.02, float(elbow_radius))
    segs = max(2, int(elbow_segments))
    out: list[Vec3] = [clean[0]]

    for i in range(1, len(clean) - 1):
        prev_p = clean[i - 1]
        curr_p = clean[i]
        next_p = clean[i + 1]

        d_in = _v_sub(curr_p, prev_p)
        d_out = _v_sub(next_p, curr_p)
        len_in = _v_len(d_in)
        len_out = _v_len(d_out)
        if len_in < 1e-5 or len_out < 1e-5:
            continue

        u_in = _v_scale(d_in, 1.0 / len_in)
        u_out = _v_scale(d_out, 1.0 / len_out)
        cos_ang = _v_dot(u_in, u_out)
        if cos_ang > 0.998:
            # Collinear — keep straight
            out.append(curr_p)
            continue

        trim = min(r_req, len_in * 0.42, len_out * 0.42)
        p_entry = _v_sub(curr_p, _v_scale(u_in, trim))
        p_exit = _v_add(curr_p, _v_scale(u_out, trim))

        for k in range(segs + 1):
            t = k / float(segs)
            om = 1.0 - t
            # Quadratic Bezier arc from p_entry through curr_p to p_exit
            px = om * om * p_entry[0] + 2.0 * om * t * curr_p[0] + t * t * p_exit[0]
            py = om * om * p_entry[1] + 2.0 * om * t * curr_p[1] + t * t * p_exit[1]
            pz = om * om * p_entry[2] + 2.0 * om * t * curr_p[2] + t * t * p_exit[2]
            pt = (px, py, pz)
            if _v_len(_v_sub(pt, out[-1])) > 1e-5:
                out.append(pt)

    if _v_len(_v_sub(clean[-1], out[-1])) > 1e-5:
        out.append(clean[-1])
    return out


def compute_skirt_ring_samples(
    center: Sequence[float],
    rx: float,
    ry: float,
    count: int = 28,
    seed: int = 17,
    *,
    shape: str = "box",
    band_width: float = 1.35,
) -> list[dict[str, Any]]:
    """Deterministically sample clustered perimeter points around a building foundation."""
    cx = float(center[0])
    cy = float(center[1])
    hx = max(0.5, float(rx))
    hy = max(0.5, float(ry))
    n = max(4, int(count))
    bw = max(0.15, float(band_width))
    sh = str(shape or "box").strip().lower()
    rng = random.Random(int(seed))

    samples: list[dict[str, Any]] = []
    # Create organic cluster hubs around the perimeter so scree/pebbles group naturally
    n_clusters = max(3, min(10, n // 4))
    cluster_angles = sorted(rng.uniform(0.0, 2.0 * math.pi) for _ in range(n_clusters))

    for i in range(n):
        base_t = (i + rng.uniform(-0.32, 0.32)) / float(n)
        ang = (base_t % 1.0) * 2.0 * math.pi

        # Pull ~45% of samples slightly toward nearest organic cluster hub
        if i % 2 == 1 and cluster_angles:
            hub = cluster_angles[i % len(cluster_angles)]
            diff = ((hub - ang + math.pi) % (2.0 * math.pi)) - math.pi
            ang = (ang + diff * rng.uniform(0.28, 0.62)) % (2.0 * math.pi)

        ca = math.cos(ang)
        sa = math.sin(ang)

        if sh == "ellipse":
            bx = cx + ca * hx
            by = cy + sa * hy
            out_nx, out_ny = ca / hx, sa / hy
            nl = math.hypot(out_nx, out_ny) or 1.0
            out_nx /= nl
            out_ny /= nl
        else:
            # Superellipse (n=6) hugs rectangular foundations with softly rounded corners
            p_exp = 6.0
            denom = (abs(ca) ** p_exp + abs(sa) ** p_exp) ** (1.0 / p_exp)
            denom = max(denom, 1e-6)
            sx = ca / denom
            sy = sa / denom
            bx = cx + sx * hx
            by = cy + sy * hy
            out_nx, out_ny = sx, sy
            nl = math.hypot(out_nx, out_ny) or 1.0
            out_nx /= nl
            out_ny /= nl

        # Radial band offset: hugs the wall closely (-0.15 inside edge .. +band_width outside)
        radial_off = rng.uniform(-0.12, bw)
        px = bx + out_nx * radial_off
        py = by + out_ny * radial_off

        samples.append(
            {
                "x": px,
                "y": py,
                "angle": ang,
                "out_normal_xy": (out_nx, out_ny),
                "radial_offset": radial_off,
                "size_scale": rng.uniform(0.55, 1.45),
                "yaw": rng.uniform(0.0, 2.0 * math.pi),
                "tilt_jitter": rng.uniform(-0.14, 0.14),
            }
        )
    return samples


# ---------------------------------------------------------------------------
# Blender-Native Decal, Skirt & Conduit Material Helpers
# ---------------------------------------------------------------------------


def _ensure_decal_material(kind: str, opacity: float, mats: dict[str, Any] | None = None, image_path: str | None = None):
    """Build or retrieve a procedural alpha-blended Cycles PBR decal material."""
    import bpy

    k = str(kind or "grime_streak").strip().lower()
    op = max(0.05, min(1.0, float(opacity)))
    op_tag = int(round(op * 100))
    mat_name = f"v4_decal_{k}_{op_tag}"
    if image_path:
        mat_name = f"{mat_name}_{abs(hash(os.path.abspath(image_path))) % 99991}"

    existing = bpy.data.materials.get(mat_name)
    if existing is not None:
        return existing

    mat = bpy.data.materials.new(mat_name)
    mat.use_nodes = True
    if hasattr(mat, "blend_method"):
        try:
            mat.blend_method = "BLEND"
        except Exception:
            pass
    if hasattr(mat, "shadow_method"):
        try:
            mat.shadow_method = "NONE"
        except Exception:
            pass

    nt = mat.node_tree
    nt.nodes.clear()
    out = nt.nodes.new("ShaderNodeOutputMaterial")
    bsdf = nt.nodes.new("ShaderNodeBsdfPrincipled")
    nt.links.new(bsdf.outputs["BSDF"], out.inputs["Surface"])

    tc = nt.nodes.new("ShaderNodeTexCoord")
    sep_uv = nt.nodes.new("ShaderNodeSeparateXYZ")
    nt.links.new(tc.outputs["UV"], sep_uv.inputs["Vector"])

    # Soft rectangular edge feathering in UV space so decals NEVER show hard quad borders
    def _edge_feather(margin: float = 0.14):
        sub_u = nt.nodes.new("ShaderNodeMath")
        sub_u.operation = "SUBTRACT"
        sub_u.inputs[1].default_value = 0.5
        nt.links.new(sep_uv.outputs["X"], sub_u.inputs[0])

        abs_u = nt.nodes.new("ShaderNodeMath")
        abs_u.operation = "ABSOLUTE"
        nt.links.new(sub_u.outputs["Value"], abs_u.inputs[0])

        mr_u = nt.nodes.new("ShaderNodeMapRange")
        mr_u.clamp = True
        mr_u.inputs["From Min"].default_value = max(0.05, 0.5 - margin)
        mr_u.inputs["From Max"].default_value = 0.5
        mr_u.inputs["To Min"].default_value = 1.0
        mr_u.inputs["To Max"].default_value = 0.0
        nt.links.new(abs_u.outputs["Value"], mr_u.inputs["Value"])

        sub_v = nt.nodes.new("ShaderNodeMath")
        sub_v.operation = "SUBTRACT"
        sub_v.inputs[1].default_value = 0.5
        nt.links.new(sep_uv.outputs["Y"], sub_v.inputs[0])

        abs_v = nt.nodes.new("ShaderNodeMath")
        abs_v.operation = "ABSOLUTE"
        nt.links.new(sub_v.outputs["Value"], abs_v.inputs[0])

        mr_v = nt.nodes.new("ShaderNodeMapRange")
        mr_v.clamp = True
        mr_v.inputs["From Min"].default_value = max(0.05, 0.5 - margin)
        mr_v.inputs["From Max"].default_value = 0.5
        mr_v.inputs["To Min"].default_value = 1.0
        mr_v.inputs["To Max"].default_value = 0.0
        nt.links.new(abs_v.outputs["Value"], mr_v.inputs["Value"])

        mul = nt.nodes.new("ShaderNodeMath")
        mul.operation = "MULTIPLY"
        nt.links.new(mr_u.outputs["Result"], mul.inputs[0])
        nt.links.new(mr_v.outputs["Result"], mul.inputs[1])
        return mul.outputs["Value"]

    alpha_mul = nt.nodes.new("ShaderNodeMath")
    alpha_mul.operation = "MULTIPLY"
    alpha_mul.inputs[1].default_value = op

    if k == "grime_streak":
        mp = nt.nodes.new("ShaderNodeMapping")
        mp.inputs["Scale"].default_value = (14.0, 2.2, 1.0)
        nt.links.new(tc.outputs["UV"], mp.inputs["Vector"])

        noise = nt.nodes.new("ShaderNodeTexNoise")
        noise.inputs["Scale"].default_value = 2.8
        noise.inputs["Detail"].default_value = 6.0
        noise.inputs["Roughness"].default_value = 0.65
        nt.links.new(mp.outputs["Vector"], noise.inputs["Vector"])

        # Top-down runoff gradient (strongest near V=0.85, tapering to drips at V=0.05)
        grad = nt.nodes.new("ShaderNodeMapRange")
        grad.clamp = True
        grad.inputs["From Min"].default_value = 0.06
        grad.inputs["From Max"].default_value = 0.92
        grad.inputs["To Min"].default_value = 0.15
        grad.inputs["To Max"].default_value = 1.0
        nt.links.new(sep_uv.outputs["Y"], grad.inputs["Value"])

        m1 = nt.nodes.new("ShaderNodeMath")
        m1.operation = "MULTIPLY"
        nt.links.new(noise.outputs["Fac"], m1.inputs[0])
        nt.links.new(grad.outputs["Result"], m1.inputs[1])

        ramp = nt.nodes.new("ShaderNodeValToRGB")
        ramp.color_ramp.elements[0].position = 0.22
        ramp.color_ramp.elements[0].color = (0.0, 0.0, 0.0, 1.0)
        ramp.color_ramp.elements[1].position = 0.68
        ramp.color_ramp.elements[1].color = (1.0, 1.0, 1.0, 1.0)
        nt.links.new(m1.outputs["Value"], ramp.inputs["Fac"])

        edge = _edge_feather(0.18)
        m_edge = nt.nodes.new("ShaderNodeMath")
        m_edge.operation = "MULTIPLY"
        nt.links.new(ramp.outputs["Color"], m_edge.inputs[0])
        nt.links.new(edge, m_edge.inputs[1])
        nt.links.new(m_edge.outputs["Value"], alpha_mul.inputs[0])

        bsdf.inputs["Base Color"].default_value = (0.075, 0.068, 0.060, 1.0)
        bsdf.inputs["Roughness"].default_value = 0.86

    elif k == "moss_patch":
        noise = nt.nodes.new("ShaderNodeTexNoise")
        noise.inputs["Scale"].default_value = 5.5
        noise.inputs["Detail"].default_value = 8.0
        noise.inputs["Roughness"].default_value = 0.72
        nt.links.new(tc.outputs["UV"], noise.inputs["Vector"])

        vor = nt.nodes.new("ShaderNodeTexVoronoi")
        vor.inputs["Scale"].default_value = 12.0
        nt.links.new(tc.outputs["UV"], vor.inputs["Vector"])

        # Organic color breakup (deep forest emerald -> warm sunlit olive)
        col_ramp = nt.nodes.new("ShaderNodeValToRGB")
        col_ramp.color_ramp.elements[0].position = 0.25
        col_ramp.color_ramp.elements[0].color = (0.055, 0.115, 0.032, 1.0)
        col_ramp.color_ramp.elements[1].position = 0.78
        col_ramp.color_ramp.elements[1].color = (0.145, 0.235, 0.058, 1.0)
        nt.links.new(noise.outputs["Fac"], col_ramp.inputs["Fac"])
        nt.links.new(col_ramp.outputs["Color"], bsdf.inputs["Base Color"])
        bsdf.inputs["Roughness"].default_value = 0.90

        # Radial organic blotch alpha mask
        sub_u = nt.nodes.new("ShaderNodeMath")
        sub_u.operation = "SUBTRACT"
        sub_u.inputs[1].default_value = 0.5
        nt.links.new(sep_uv.outputs["X"], sub_u.inputs[0])
        sq_u = nt.nodes.new("ShaderNodeMath")
        sq_u.operation = "MULTIPLY"
        nt.links.new(sub_u.outputs["Value"], sq_u.inputs[0])
        nt.links.new(sub_u.outputs["Value"], sq_u.inputs[1])

        sub_v = nt.nodes.new("ShaderNodeMath")
        sub_v.operation = "SUBTRACT"
        sub_v.inputs[1].default_value = 0.5
        nt.links.new(sep_uv.outputs["Y"], sub_v.inputs[0])
        sq_v = nt.nodes.new("ShaderNodeMath")
        sq_v.operation = "MULTIPLY"
        nt.links.new(sub_v.outputs["Value"], sq_v.inputs[0])
        nt.links.new(sub_v.outputs["Value"], sq_v.inputs[1])

        add_r2 = nt.nodes.new("ShaderNodeMath")
        add_r2.operation = "ADD"
        nt.links.new(sq_u.outputs["Value"], add_r2.inputs[0])
        nt.links.new(sq_v.outputs["Value"], add_r2.inputs[1])

        rad_fall = nt.nodes.new("ShaderNodeMapRange")
        rad_fall.clamp = True
        rad_fall.inputs["From Min"].default_value = 0.04
        rad_fall.inputs["From Max"].default_value = 0.24
        rad_fall.inputs["To Min"].default_value = 1.0
        rad_fall.inputs["To Max"].default_value = 0.0
        nt.links.new(add_r2.outputs["Value"], rad_fall.inputs["Value"])

        m_moss = nt.nodes.new("ShaderNodeMath")
        m_moss.operation = "MULTIPLY"
        nt.links.new(rad_fall.outputs["Result"], m_moss.inputs[0])
        nt.links.new(noise.outputs["Fac"], m_moss.inputs[1])

        mask_ramp = nt.nodes.new("ShaderNodeValToRGB")
        mask_ramp.color_ramp.elements[0].position = 0.16
        mask_ramp.color_ramp.elements[0].color = (0.0, 0.0, 0.0, 1.0)
        mask_ramp.color_ramp.elements[1].position = 0.44
        mask_ramp.color_ramp.elements[1].color = (1.0, 1.0, 1.0, 1.0)
        nt.links.new(m_moss.outputs["Value"], mask_ramp.inputs["Fac"])
        nt.links.new(mask_ramp.outputs["Color"], alpha_mul.inputs[0])

        bump = nt.nodes.new("ShaderNodeBump")
        bump.inputs["Strength"].default_value = 0.22
        bump.inputs["Distance"].default_value = 0.02
        nt.links.new(vor.outputs["Distance"], bump.inputs["Height"])
        nt.links.new(bump.outputs["Normal"], bsdf.inputs["Normal"])

    elif k == "hazard_stripe":
        # Crisp 45-degree industrial yellow/black diagonal hazard stripes with subtle edge wear
        add_uv = nt.nodes.new("ShaderNodeMath")
        add_uv.operation = "ADD"
        nt.links.new(sep_uv.outputs["X"], add_uv.inputs[0])
        nt.links.new(sep_uv.outputs["Y"], add_uv.inputs[1])

        mul_freq = nt.nodes.new("ShaderNodeMath")
        mul_freq.operation = "MULTIPLY"
        mul_freq.inputs[1].default_value = 6.0
        nt.links.new(add_uv.outputs["Value"], mul_freq.inputs[0])

        mod = nt.nodes.new("ShaderNodeMath")
        mod.operation = "FRACT"
        nt.links.new(mul_freq.outputs["Value"], mod.inputs[0])

        stripe_ramp = nt.nodes.new("ShaderNodeValToRGB")
        stripe_ramp.color_ramp.interpolation = "CONSTANT"
        stripe_ramp.color_ramp.elements[0].position = 0.0
        stripe_ramp.color_ramp.elements[0].color = (0.04, 0.04, 0.045, 1.0)
        stripe_ramp.color_ramp.elements[1].position = 0.50
        stripe_ramp.color_ramp.elements[1].color = (0.86, 0.56, 0.03, 1.0)
        nt.links.new(mod.outputs["Value"], stripe_ramp.inputs["Fac"])
        nt.links.new(stripe_ramp.outputs["Color"], bsdf.inputs["Base Color"])
        bsdf.inputs["Roughness"].default_value = 0.52

        wear = nt.nodes.new("ShaderNodeTexNoise")
        wear.inputs["Scale"].default_value = 14.0
        wear.inputs["Detail"].default_value = 5.0
        nt.links.new(tc.outputs["UV"], wear.inputs["Vector"])

        wear_ramp = nt.nodes.new("ShaderNodeValToRGB")
        wear_ramp.color_ramp.elements[0].position = 0.18
        wear_ramp.color_ramp.elements[0].color = (0.25, 0.25, 0.25, 1.0)
        wear_ramp.color_ramp.elements[1].position = 0.42
        wear_ramp.color_ramp.elements[1].color = (1.0, 1.0, 1.0, 1.0)
        nt.links.new(wear.outputs["Fac"], wear_ramp.inputs["Fac"])

        edge = _edge_feather(0.04)
        m_edge = nt.nodes.new("ShaderNodeMath")
        m_edge.operation = "MULTIPLY"
        nt.links.new(wear_ramp.outputs["Color"], m_edge.inputs[0])
        nt.links.new(edge, m_edge.inputs[1])
        nt.links.new(m_edge.outputs["Value"], alpha_mul.inputs[0])

    elif k == "rust_stain":
        mp = nt.nodes.new("ShaderNodeMapping")
        mp.inputs["Scale"].default_value = (7.5, 2.0, 1.0)
        nt.links.new(tc.outputs["UV"], mp.inputs["Vector"])

        noise = nt.nodes.new("ShaderNodeTexNoise")
        noise.inputs["Scale"].default_value = 3.5
        noise.inputs["Detail"].default_value = 7.0
        noise.inputs["Roughness"].default_value = 0.70
        nt.links.new(mp.outputs["Vector"], noise.inputs["Vector"])

        col_ramp = nt.nodes.new("ShaderNodeValToRGB")
        col_ramp.color_ramp.elements[0].position = 0.25
        col_ramp.color_ramp.elements[0].color = (0.16, 0.045, 0.015, 1.0)
        col_ramp.color_ramp.elements[1].position = 0.75
        col_ramp.color_ramp.elements[1].color = (0.42, 0.125, 0.032, 1.0)
        nt.links.new(noise.outputs["Fac"], col_ramp.inputs["Fac"])
        nt.links.new(col_ramp.outputs["Color"], bsdf.inputs["Base Color"])
        bsdf.inputs["Roughness"].default_value = 0.88

        edge = _edge_feather(0.20)
        m_r = nt.nodes.new("ShaderNodeMath")
        m_r.operation = "MULTIPLY"
        nt.links.new(noise.outputs["Fac"], m_r.inputs[0])
        nt.links.new(edge, m_r.inputs[1])

        a_ramp = nt.nodes.new("ShaderNodeValToRGB")
        a_ramp.color_ramp.elements[0].position = 0.18
        a_ramp.color_ramp.elements[0].color = (0.0, 0.0, 0.0, 1.0)
        a_ramp.color_ramp.elements[1].position = 0.62
        a_ramp.color_ramp.elements[1].color = (1.0, 1.0, 1.0, 1.0)
        nt.links.new(m_r.outputs["Value"], a_ramp.inputs["Fac"])
        nt.links.new(a_ramp.outputs["Color"], alpha_mul.inputs[0])

    else:
        # "poster_sheet": aged paper bulletin/flyer (or custom image texture if provided)
        if image_path and os.path.isfile(image_path):
            img_node = nt.nodes.new("ShaderNodeTexImage")
            img_node.image = bpy.data.images.load(image_path, check_existing=True)
            nt.links.new(tc.outputs["UV"], img_node.inputs["Vector"])
            nt.links.new(img_node.outputs["Color"], bsdf.inputs["Base Color"])
        else:
            # Procedural vintage notice/poster with header band + aged cream paper + subtle text lines
            wave = nt.nodes.new("ShaderNodeTexWave")
            wave.wave_type = "BANDS"
            wave.bands_direction = "Y"
            wave.inputs["Scale"].default_value = 7.5
            wave.inputs["Distortion"].default_value = 0.35
            nt.links.new(tc.outputs["UV"], wave.inputs["Vector"])

            p_ramp = nt.nodes.new("ShaderNodeValToRGB")
            p_ramp.color_ramp.elements[0].position = 0.25
            p_ramp.color_ramp.elements[0].color = (0.22, 0.18, 0.15, 1.0)
            p_ramp.color_ramp.elements[1].position = 0.55
            p_ramp.color_ramp.elements[1].color = (0.82, 0.76, 0.64, 1.0)
            nt.links.new(wave.outputs["Fac"], p_ramp.inputs["Fac"])
            nt.links.new(p_ramp.outputs["Color"], bsdf.inputs["Base Color"])
        bsdf.inputs["Roughness"].default_value = 0.74
        edge = _edge_feather(0.03)
        nt.links.new(edge, alpha_mul.inputs[0])

    nt.links.new(alpha_mul.outputs["Value"], bsdf.inputs["Alpha"])
    return mat


def _ensure_skirt_materials(style: str, mats: dict[str, Any] | None = None) -> tuple[Any, Any]:
    """Return `(primary_rock_or_leaf_mat, base_earth_or_moss_mat)` for a foundation skirt style."""
    import bpy

    mats_d = mats or {}
    st = str(style or "moss_scree").strip().lower()

    def _make_simple_pbr(name: str, color: tuple[float, float, float], rough: float, bump_str: float = 0.18):
        existing = bpy.data.materials.get(name)
        if existing is not None:
            return existing
        m = bpy.data.materials.new(name)
        m.use_nodes = True
        nt = m.node_tree
        nt.nodes.clear()
        out = nt.nodes.new("ShaderNodeOutputMaterial")
        bsdf = nt.nodes.new("ShaderNodeBsdfPrincipled")
        nt.links.new(bsdf.outputs["BSDF"], out.inputs["Surface"])

        tc = nt.nodes.new("ShaderNodeTexCoord")
        noise = nt.nodes.new("ShaderNodeTexNoise")
        noise.inputs["Scale"].default_value = 6.0
        noise.inputs["Detail"].default_value = 6.0
        noise.inputs["Roughness"].default_value = 0.68
        nt.links.new(tc.outputs["Object"], noise.inputs["Vector"])

        ramp = nt.nodes.new("ShaderNodeValToRGB")
        ramp.color_ramp.elements[0].position = 0.25
        ramp.color_ramp.elements[0].color = (color[0] * 0.68, color[1] * 0.68, color[2] * 0.68, 1.0)
        ramp.color_ramp.elements[1].position = 0.78
        ramp.color_ramp.elements[1].color = (min(1.0, color[0] * 1.18), min(1.0, color[1] * 1.18), min(1.0, color[2] * 1.18), 1.0)
        nt.links.new(noise.outputs["Fac"], ramp.inputs["Fac"])
        nt.links.new(ramp.outputs["Color"], bsdf.inputs["Base Color"])
        bsdf.inputs["Roughness"].default_value = rough

        if bump_str > 0.0:
            bump = nt.nodes.new("ShaderNodeBump")
            bump.inputs["Strength"].default_value = bump_str
            bump.inputs["Distance"].default_value = 0.04
            nt.links.new(noise.outputs["Fac"], bump.inputs["Height"])
            nt.links.new(bump.outputs["Normal"], bsdf.inputs["Normal"])
        return m

    if st == "moss_scree":
        m_rock = mats_d.get("obsidian_basalt_terrain") or mats_d.get("curb") or mats_d.get("plinth") or _make_simple_pbr(
            "v4_skirt_scree_stone", (0.24, 0.24, 0.22), rough=0.84, bump_str=0.28
        )
        m_moss = _make_simple_pbr("v4_skirt_moss_collar", (0.11, 0.19, 0.055), rough=0.92, bump_str=0.24)
        return (m_rock, m_moss)
    if st == "pebble_gravel":
        m_peb = mats_d.get("curb") or mats_d.get("sidewalk") or _make_simple_pbr(
            "v4_skirt_pebble_stone", (0.36, 0.35, 0.32), rough=0.78, bump_str=0.22
        )
        m_gravel = _make_simple_pbr("v4_skirt_gravel_bed", (0.22, 0.20, 0.18), rough=0.90, bump_str=0.30)
        return (m_peb, m_gravel)
    # fallen_leaves
    m_leaf = _make_simple_pbr("v4_skirt_fallen_leaves", (0.34, 0.16, 0.045), rough=0.76, bump_str=0.14)
    m_mulch = _make_simple_pbr("v4_skirt_mulch_earth", (0.12, 0.09, 0.06), rough=0.94, bump_str=0.26)
    return (m_leaf, m_mulch)


def _ensure_cable_materials(mats: dict[str, Any] | None = None) -> tuple[Any, Any, Any]:
    """Return `(cable_jacket_mat, conduit_metal_mat, hardware_brass_mat)`."""
    import bpy

    mats_d = mats or {}

    def _fallback_mat(name: str, color: tuple[float, float, float], metallic: float, rough: float):
        existing = bpy.data.materials.get(name)
        if existing is not None:
            return existing
        m = bpy.data.materials.new(name)
        m.use_nodes = True
        bsdf = m.node_tree.nodes.get("Principled BSDF")
        if bsdf is not None:
            bsdf.inputs["Base Color"].default_value = (*color, 1.0)
            bsdf.inputs["Metallic"].default_value = metallic
            bsdf.inputs["Roughness"].default_value = rough
        return m

    m_cable = mats_d.get("rubber_tire_tread") or _fallback_mat("v4_cable_rubber", (0.045, 0.048, 0.052), 0.05, 0.58)
    m_metal = mats_d.get("iron") or mats_d.get("titanium_hull_dark") or _fallback_mat("v4_conduit_steel", (0.28, 0.30, 0.34), 0.78, 0.38)
    m_brass = mats_d.get("brass") or mats_d.get("titanium_trim_light") or _fallback_mat("v4_conduit_brass", (0.68, 0.52, 0.24), 0.85, 0.30)
    return (m_cable, m_metal, m_brass)


# ---------------------------------------------------------------------------
# 1. Surface Decal Projection (`project_surface_decals`)
# ---------------------------------------------------------------------------


def _raycast_target_objs(
    origin,
    direction,
    max_dist: float,
    target_objs: Iterable,
    cache: placement_audit.BVHCache,
):
    """Find closest BVHTree ray hit across `target_objs`. Returns `(hit_pos, hit_normal, entry)` or `(None, None, None)`."""
    best_dist = float(max_dist) + 1.0
    best = (None, None, None)
    for obj in target_objs or ():
        if obj is None or getattr(obj, "type", None) != "MESH":
            continue
        if hasattr(obj, "get") and obj.get("v4_decal", False):
            continue
        entry = cache.get(obj)
        if entry is None:
            continue
        loc, norm, _idx, dist = entry["bvh"].ray_cast(origin, direction, float(max_dist))
        if loc is not None and dist is not None and dist < best_dist:
            best_dist = float(dist)
            best = (loc.copy(), norm.copy(), entry)
    return best


def _find_nearest_target_objs(
    point,
    max_dist: float,
    target_objs: Iterable,
    cache: placement_audit.BVHCache,
):
    """Find closest surface point across `target_objs` within `max_dist`."""
    best_dist = float(max_dist) + 1.0
    best = (None, None, None)
    for obj in target_objs or ():
        if obj is None or getattr(obj, "type", None) != "MESH":
            continue
        if hasattr(obj, "get") and obj.get("v4_decal", False):
            continue
        entry = cache.get(obj)
        if entry is None:
            continue
        loc, norm, _idx, dist = entry["bvh"].find_nearest(point, float(max_dist))
        if loc is not None and dist is not None and dist < best_dist:
            best_dist = float(dist)
            best = (loc.copy(), norm.copy(), entry)
    return best


def project_surface_decals(
    decal_specs: list[dict[str, Any]],
    target_objs: list[Any],
    mats: dict[str, Any] | None,
    collection,
    *,
    bvh_cache: placement_audit.BVHCache | None = None,
) -> list[Any]:
    """Raycast alpha-blended surface decals flush onto `target_objs` at `hit_pos + hit_normal * 0.008`.

    Each spec dict accepts:
      `{"name", "kind": "grime_streak"|"moss_patch"|"hazard_stripe"|"rust_stain"|"poster_sheet",
        "origin": [x,y,z], "normal": [nx,ny,nz], "width": w, "height": h, "yaw": deg, "opacity": 0.75}`

    Every generated decal object has `visible_shadow = False` and `obj["v4_decal"] = True` so it
    never casts quad shadow artifacts or blocks collision / placement BVH checks.
    """
    import bmesh
    import bpy
    from mathutils import Matrix, Vector

    cache = bvh_cache if bvh_cache is not None else placement_audit.BVHCache()
    placement_audit._ensure_view_layer_updated()

    created: list[Any] = []
    target_col = collection or bpy.context.scene.collection

    for idx, spec in enumerate(decal_specs or []):
        name = str(spec.get("name") or f"Decal_{idx:02d}")
        kind = str(spec.get("kind") or "grime_streak").strip().lower()
        if kind not in DECAL_KINDS:
            raise ValueError(f"Unsupported decal kind {kind!r} on '{name}'; expected one of {sorted(DECAL_KINDS)}")

        orig_v = Vector(_as_vec3(spec.get("origin") or (0.0, 0.0, 0.0)))
        req_norm = Vector(_as_vec3(spec.get("normal") or (0.0, -1.0, 0.0)))
        if req_norm.length < 1e-6:
            req_norm = Vector((0.0, -1.0, 0.0))
        else:
            req_norm.normalize()

        width = max(0.05, float(spec.get("width", 2.0)))
        height = max(0.05, float(spec.get("height", 2.0)))
        yaw_deg = float(spec.get("yaw", 0.0))
        opacity = float(spec.get("opacity", 0.75))
        surface_offset = float(spec.get("offset", DECAL_SURFACE_OFFSET))
        ray_backoff = max(0.05, float(spec.get("ray_backoff", 1.2)))
        ray_dist = max(ray_backoff + 0.5, float(spec.get("ray_dist", 6.0)))
        subdiv = max(1, min(8, int(spec.get("subdiv", 2))))

        # Raycast along -normal from slightly in front of origin onto target_objs
        ray_start = orig_v + req_norm * ray_backoff
        ray_dir = -req_norm
        hit_pos, hit_norm, hit_entry = _raycast_target_objs(ray_start, ray_dir, ray_dist, target_objs, cache)

        if hit_pos is None:
            # Fallback: short nearest-surface lookup in case origin sits slightly beside target
            hit_pos, hit_norm, hit_entry = _find_nearest_target_objs(orig_v, 2.5, target_objs, cache)

        if hit_pos is None:
            if spec.get("require_hit", False):
                continue
            hit_pos = orig_v.copy()
            hit_norm = req_norm.copy()
            hit_entry = None
        else:
            if hit_norm.length < 1e-6:
                hit_norm = req_norm.copy()
            else:
                hit_norm.normalize()
            # Ensure decal faces outward in the requested hemisphere
            if hit_norm.dot(req_norm) < 0.0:
                hit_norm = -hit_norm

        # Build orthonormal tangent frame (u_axis right, v_axis up, hit_norm out) + in-plane yaw
        world_up = Vector((0.0, 0.0, 1.0)) if abs(hit_norm.z) < 0.92 else Vector((0.0, 1.0, 0.0))
        u_base = world_up.cross(hit_norm)
        if u_base.length < 1e-6:
            u_base = Vector((1.0, 0.0, 0.0))
        else:
            u_base.normalize()
        v_base = hit_norm.cross(u_base).normalized()

        rot_m = Matrix.Rotation(math.radians(yaw_deg), 3, hit_norm)
        u_axis = (rot_m @ u_base).normalized()
        v_axis = (rot_m @ v_base).normalized()

        # Construct conformed decal quad strictly flush at `hit_pos + hit_normal * 0.008`
        bm = bmesh.new()
        uv_layer = bm.loops.layers.uv.verify()
        grid_verts: list[list[Any]] = []
        hw = 0.5 * width
        hh = 0.5 * height

        for iy in range(subdiv + 1):
            tv = iy / float(subdiv)
            row = []
            for ix in range(subdiv + 1):
                tu = ix / float(subdiv)
                base_pt = hit_pos + u_axis * ((tu - 0.5) * 2.0 * hw) + v_axis * ((tv - 0.5) * 2.0 * hh)
                seated_pt = base_pt + hit_norm * surface_offset

                # If we hit a real mesh, conform each grid vertex directly onto that target surface
                # (keeps flat walls exact at `hit_pos + hit_norm * 0.008` AND wraps curved domes/terrain flush!)
                if hit_entry is not None and subdiv > 1:
                    v_loc, v_nrm, _vi, _vd = hit_entry["bvh"].ray_cast(
                        base_pt + hit_norm * 0.55,
                        -hit_norm,
                        1.10,
                    )
                    if v_loc is not None and v_nrm is not None:
                        vn = v_nrm.normalized() if v_nrm.length > 1e-6 else hit_norm
                        if vn.dot(hit_norm) < 0.0:
                            vn = -vn
                        if vn.dot(hit_norm) > 0.65:
                            seated_pt = v_loc + vn * surface_offset

                row.append((bm.verts.new(seated_pt), tu, tv))
            grid_verts.append(row)

        for iy in range(subdiv):
            for ix in range(subdiv):
                v00, u00, w00 = grid_verts[iy][ix]
                v10, u10, w10 = grid_verts[iy][ix + 1]
                v11, u11, w11 = grid_verts[iy + 1][ix + 1]
                v01, u01, w01 = grid_verts[iy + 1][ix]
                f = bm.faces.new((v00, v10, v11, v01))
                f.smooth = True
                for lp, uv_c in zip(f.loops, ((u00, w00), (u10, w10), (u11, w11), (u01, w01))):
                    lp[uv_layer].uv = uv_c

        me = bpy.data.meshes.new(name)
        bm.to_mesh(me)
        bm.free()
        me.update()

        mat_override = spec.get("mat")
        decal_img_path = spec.get("image_path")
        if not decal_img_path and isinstance(mats, dict):
            # Support pre-generated decal texture paths in mats["decal_paths"] or mats[f"decal_{kind}_path"]
            dpaths = mats.get("decal_paths")
            if isinstance(dpaths, dict):
                decal_img_path = dpaths.get(f"decal_{kind}") or dpaths.get(kind)
            if not decal_img_path:
                cand_p = mats.get(f"decal_{kind}_path")
                if isinstance(cand_p, str):
                    decal_img_path = cand_p

        dmat = None
        if isinstance(mat_override, str) and mats and mat_override in mats:
            dmat = mats[mat_override]
        elif decal_img_path and os.path.isfile(str(decal_img_path)):
            try:
                import env_materials  # noqa: E402

                if hasattr(env_materials, "build_decal_material"):
                    dmat = env_materials.build_decal_material(str(decal_img_path), kind, opacity=opacity)
            except Exception:
                dmat = None
        elif isinstance(mats, dict) and f"decal_{kind}" in mats and hasattr(mats[f"decal_{kind}"], "use_nodes"):
            dmat = mats[f"decal_{kind}"]

        if dmat is None:
            dmat = _ensure_decal_material(kind, opacity, mats=mats, image_path=decal_img_path)
        me.materials.append(dmat)

        ob = bpy.data.objects.new(name, me)
        if hasattr(ob, "visible_shadow"):
            ob.visible_shadow = False
        ob["v4_decal"] = True
        ob["v4_decal_kind"] = kind
        ob["v4_decal_hit_pos"] = [round(float(hit_pos.x), 4), round(float(hit_pos.y), 4), round(float(hit_pos.z), 4)]
        ob["v4_decal_hit_normal"] = [round(float(hit_norm.x), 4), round(float(hit_norm.y), 4), round(float(hit_norm.z), 4)]
        target_col.objects.link(ob)
        created.append(ob)

    return created


# ---------------------------------------------------------------------------
# 2. Foundation-to-Terrain Transition Skirts (`build_foundation_transition_skirts`)
# ---------------------------------------------------------------------------


def _sample_terrain_z_normal(
    x: float,
    y: float,
    terrain_objs: Iterable,
    cache: placement_audit.BVHCache,
    fallback_z: float = 0.0,
) -> tuple[float, tuple[float, float, float]]:
    """Cast straight down onto `terrain_objs` to find exact ground `(z, normal)` at `(x, y)`."""
    from mathutils import Vector

    best_z: float | None = None
    best_n = (0.0, 0.0, 1.0)
    origin = Vector((float(x), float(y), 120.0))
    direction = Vector((0.0, 0.0, -1.0))

    for obj in terrain_objs or ():
        if obj is None or getattr(obj, "type", None) != "MESH":
            continue
        if hasattr(obj, "get") and (obj.get("v4_decal", False) or obj.get("v4_skirt", False)):
            continue
        entry = cache.get(obj)
        if entry is None:
            continue
        lo, hi = entry["aabb"]
        if x < lo[0] - 0.05 or x > hi[0] + 0.05 or y < lo[1] - 0.05 or y > hi[1] + 0.05:
            continue
        z_start = max(hi[2] + 2.0, fallback_z + 20.0)
        span = max(10.0, z_start - (lo[2] - 2.0))
        loc, norm, _idx, _dist = entry["bvh"].ray_cast(Vector((float(x), float(y), z_start)), direction, span)
        if loc is not None:
            hz = float(loc.z)
            if best_z is None or hz > best_z:
                best_z = hz
                if norm is not None and norm.length > 1e-6:
                    nn = norm.normalized()
                    if nn.z < 0.0:
                        nn = -nn
                    best_n = (float(nn.x), float(nn.y), float(nn.z))

    if best_z is None:
        return (float(fallback_z), best_n)
    return (best_z, best_n)


def _add_organic_stone_to_bmesh(
    bm,
    center,
    rx: float,
    ry: float,
    rz: float,
    yaw: float,
    normal_vec,
    mat_idx: int,
    rng: random.Random,
    subdiv: int = 2,
) -> None:
    """Create a smooth beveled/organic noise-perturbed rock or pebble in `bm`."""
    import bmesh
    from mathutils import Matrix, Vector

    ret = bmesh.ops.create_icosphere(bm, subdivisions=subdiv, radius=1.0)
    verts = ret["verts"]
    n_v = Vector(normal_vec).normalized()
    align_q = Vector((0.0, 0.0, 1.0)).rotation_difference(n_v)
    rot_m = align_q.to_matrix().to_4x4() @ Matrix.Rotation(yaw, 4, "Z")

    # Deterministic organic facet perturbation per stone
    p1 = rng.uniform(0.0, 6.28)
    p2 = rng.uniform(0.0, 6.28)
    p3 = rng.uniform(0.0, 6.28)
    c_vec = Vector(center)
    for v in verts:
        p = v.co
        # Flatten bottom slightly so rock seats solidly, gently facet top/sides
        z_mod = p.z * (0.68 if p.z < 0.0 else 1.0)
        disp = (
            1.0
            + 0.14 * math.sin(p.x * 2.7 + p1) * math.cos(p.y * 2.5 + p2)
            + 0.09 * math.sin(p.z * 3.4 + p3)
        )
        local_p = Vector((p.x * rx * disp, p.y * ry * disp, z_mod * rz * disp))
        v.co = c_vec + (rot_m @ local_p)

    for f in {f for v in verts if v.is_valid for f in v.link_faces}:
        f.material_index = mat_idx
        f.smooth = True


def _add_curled_leaf_to_bmesh(
    bm,
    center,
    length: float,
    width: float,
    yaw: float,
    normal_vec,
    mat_idx: int,
    curl: float = 0.04,
) -> None:
    """Create a gently curled 6-vert organic fallen leaf blade."""
    from mathutils import Matrix, Vector

    n_v = Vector(normal_vec).normalized()
    align_q = Vector((0.0, 0.0, 1.0)).rotation_difference(n_v)
    rot_m = align_q.to_matrix().to_4x4() @ Matrix.Rotation(yaw, 4, "Z")
    c_vec = Vector(center)

    hl = 0.5 * length
    hw = 0.5 * width
    pts_local = [
        Vector((-hl, 0.0, curl * 0.6)),
        Vector((-hl * 0.25, -hw, curl * 0.15)),
        Vector((hl * 0.35, -hw * 0.72, 0.0)),
        Vector((hl, 0.0, curl)),
        Vector((hl * 0.35, hw * 0.72, 0.0)),
        Vector((-hl * 0.25, hw, curl * 0.15)),
    ]
    bverts = [bm.verts.new(c_vec + (rot_m @ p)) for p in pts_local]
    try:
        f = bm.faces.new(bverts)
        f.material_index = mat_idx
        f.smooth = True
    except ValueError:
        pass


def _assign_box_uvs_local(bm) -> None:
    uv_layer = bm.loops.layers.uv.verify()
    bm.faces.ensure_lookup_table()
    for f in bm.faces:
        n = f.normal
        ax, ay, az = abs(n.x), abs(n.y), abs(n.z)
        for lp in f.loops:
            co = lp.vert.co
            if az >= ax and az >= ay:
                lp[uv_layer].uv = (co.x * 0.25, co.y * 0.25)
            elif ax >= ay:
                lp[uv_layer].uv = (co.y * 0.25, co.z * 0.25)
            else:
                lp[uv_layer].uv = (co.x * 0.25, co.z * 0.25)


def build_foundation_transition_skirts(
    skirt_specs: list[dict[str, Any]],
    terrain_objs: list[Any],
    mats: dict[str, Any] | None,
    collection,
    *,
    bvh_cache: placement_audit.BVHCache | None = None,
) -> list[Any]:
    """Generate BVH-grounded organic scree/pebble/leaf foundation skirts embedded `-0.08` into terrain.

    Each spec dict accepts:
      `{"name", "center": [cx,cy], "rx": rx, "ry": ry,
        "style": "moss_scree"|"pebble_gravel"|"fallen_leaves", "count": 28, "seed": 17}`
    """
    import bmesh
    import bpy

    cache = bvh_cache if bvh_cache is not None else placement_audit.BVHCache()
    placement_audit._ensure_view_layer_updated()

    created: list[Any] = []
    target_col = collection or bpy.context.scene.collection

    for idx, spec in enumerate(skirt_specs or []):
        name = str(spec.get("name") or f"FoundationSkirt_{idx:02d}")
        center = spec.get("center") or [0.0, 0.0]
        fallback_z = float(center[2]) if len(center) >= 3 else float(spec.get("base_z", 0.0))
        rx = max(0.5, float(spec.get("rx", 6.0)))
        ry = max(0.5, float(spec.get("ry", 6.0)))
        style = str(spec.get("style") or "moss_scree").strip().lower()
        if style not in SKIRT_STYLES:
            raise ValueError(f"Unsupported skirt style {style!r} on '{name}'; expected one of {sorted(SKIRT_STYLES)}")

        count = max(4, int(spec.get("count", 28)))
        seed = int(spec.get("seed", 17))
        shape = str(spec.get("shape") or "box").strip().lower()
        band_width = float(spec.get("band_width", 1.35))
        embed_depth = abs(float(spec.get("embed_depth", DEFAULT_SKIRT_EMBED_DEPTH)))
        scale_mul = max(0.25, float(spec.get("scale", 1.0)))

        samples = compute_skirt_ring_samples(
            center,
            rx,
            ry,
            count=count,
            seed=seed,
            shape=shape,
            band_width=band_width,
        )

        m_primary, m_base = _ensure_skirt_materials(style, mats=mats)
        bm = bmesh.new()
        rng = random.Random(seed + 7919)

        # Material slot 0 = primary (scree rock / pebbles / fallen leaves)
        # Material slot 1 = secondary base collar (mossy earth mound / gravel bed / mulch)
        for s_i, smp in enumerate(samples):
            px, py = smp["x"], smp["y"]
            gz, gnorm = _sample_terrain_z_normal(px, py, terrain_objs, cache, fallback_z=fallback_z)
            sc = smp["size_scale"] * scale_mul

            if style == "moss_scree":
                # 1. Soft mossy earth transition mound hugging the base, embedded `-embed_depth`
                mound_rx = 0.72 * sc
                mound_ry = 0.56 * sc
                mound_rz = 0.28 * sc
                mound_z = gz - embed_depth + mound_rz * 0.42
                _add_organic_stone_to_bmesh(
                    bm,
                    (px, py, mound_z),
                    mound_rx,
                    mound_ry,
                    mound_rz,
                    smp["yaw"],
                    gnorm,
                    mat_idx=1,
                    rng=rng,
                    subdiv=2,
                )
                # 2. Primary beveled scree rock nestled into the mossy earth mound (embedded `-embed_depth`)
                rock_rx = 0.42 * sc
                rock_ry = 0.34 * sc
                rock_rz = 0.30 * sc
                ox = rng.uniform(-0.24, 0.24) * sc
                oy = rng.uniform(-0.24, 0.24) * sc
                rz_hit, rn_hit = _sample_terrain_z_normal(px + ox, py + oy, terrain_objs, cache, fallback_z=gz)
                rock_z = rz_hit - embed_depth + rock_rz * 0.48
                _add_organic_stone_to_bmesh(
                    bm,
                    (px + ox, py + oy, rock_z),
                    rock_rx,
                    rock_ry,
                    rock_rz,
                    smp["yaw"] + rng.uniform(-0.8, 0.8),
                    rn_hit,
                    mat_idx=0,
                    rng=rng,
                    subdiv=2,
                )
                # 3. Companion small scree pebble chip beside larger stone
                if s_i % 2 == 0:
                    sx = px + rng.uniform(-0.48, 0.48) * sc
                    sy = py + rng.uniform(-0.48, 0.48) * sc
                    sz_hit, sn_hit = _sample_terrain_z_normal(sx, sy, terrain_objs, cache, fallback_z=gz)
                    chip_r = 0.17 * sc
                    _add_organic_stone_to_bmesh(
                        bm,
                        (sx, sy, sz_hit - embed_depth + chip_r * 0.52),
                        chip_r * 1.15,
                        chip_r * 0.92,
                        chip_r * 0.72,
                        rng.uniform(0.0, 6.28),
                        sn_hit,
                        mat_idx=0,
                        rng=rng,
                        subdiv=1,
                    )

            elif style == "pebble_gravel":
                # Low compacted gravel collar mound + 2-3 rounded pebbles embedded `-embed_depth`
                bed_rx = 0.65 * sc
                bed_ry = 0.48 * sc
                bed_rz = 0.18 * sc
                _add_organic_stone_to_bmesh(
                    bm,
                    (px, py, gz - embed_depth + bed_rz * 0.38),
                    bed_rx,
                    bed_ry,
                    bed_rz,
                    smp["yaw"],
                    gnorm,
                    mat_idx=1,
                    rng=rng,
                    subdiv=1,
                )
                for p_k in range(3):
                    ox = rng.uniform(-0.42, 0.42) * sc
                    oy = rng.uniform(-0.42, 0.42) * sc
                    pz_hit, pn_hit = _sample_terrain_z_normal(px + ox, py + oy, terrain_objs, cache, fallback_z=gz)
                    pr = (0.20 if p_k == 0 else rng.uniform(0.10, 0.16)) * sc
                    _add_organic_stone_to_bmesh(
                        bm,
                        (px + ox, py + oy, pz_hit - embed_depth + pr * 0.54),
                        pr * rng.uniform(0.95, 1.35),
                        pr * rng.uniform(0.80, 1.15),
                        pr * rng.uniform(0.55, 0.78),
                        rng.uniform(0.0, 6.28),
                        pn_hit,
                        mat_idx=0,
                        rng=rng,
                        subdiv=1,
                    )

            else:
                # "fallen_leaves": damp mulch earth mound embedded `-embed_depth` + curled fallen leaf cluster
                mulch_rx = 0.68 * sc
                mulch_ry = 0.52 * sc
                mulch_rz = 0.16 * sc
                _add_organic_stone_to_bmesh(
                    bm,
                    (px, py, gz - embed_depth + mulch_rz * 0.35),
                    mulch_rx,
                    mulch_ry,
                    mulch_rz,
                    smp["yaw"],
                    gnorm,
                    mat_idx=1,
                    rng=rng,
                    subdiv=1,
                )
                for l_k in range(4):
                    ox = rng.uniform(-0.55, 0.55) * sc
                    oy = rng.uniform(-0.55, 0.55) * sc
                    lz_hit, ln_hit = _sample_terrain_z_normal(px + ox, py + oy, terrain_objs, cache, fallback_z=gz)
                    # Seat leaves snugly across terrain/mulch surface (zero floating gap)
                    leaf_z = lz_hit + rng.uniform(0.008, 0.032)
                    _add_curled_leaf_to_bmesh(
                        bm,
                        (px + ox, py + oy, leaf_z),
                        length=rng.uniform(0.24, 0.40) * sc,
                        width=rng.uniform(0.14, 0.24) * sc,
                        yaw=rng.uniform(0.0, 6.28),
                        normal_vec=ln_hit,
                        mat_idx=0,
                        curl=rng.uniform(0.015, 0.045) * sc,
                    )

        if len(bm.faces) == 0:
            bm.free()
            continue

        bmesh.ops.recalc_face_normals(bm, faces=bm.faces)
        _assign_box_uvs_local(bm)
        me = bpy.data.meshes.new(name)
        bm.to_mesh(me)
        bm.free()
        me.update()
        me.materials.append(m_primary)
        me.materials.append(m_base)

        ob = bpy.data.objects.new(name, me)
        ob["v4_skirt"] = True
        ob["v4_skirt_style"] = style
        ob["v4_skirt_embed_depth"] = round(embed_depth, 4)
        target_col.objects.link(ob)
        created.append(ob)

    return created


# ---------------------------------------------------------------------------
# 3. Overhead Catenary Cables & Metallic Wall Conduits (`route_cables_and_conduits`)
# ---------------------------------------------------------------------------


def _sweep_tube_bmesh(bm, pts: Sequence[Vec3], radius: float, mat_idx: int, segs: int = 10) -> None:
    """Sweep a smooth-shaded cylindrical tube along 3D polyline `pts` with parallel-transport framing."""
    from mathutils import Vector

    vecs = [Vector(p) for p in pts]
    if len(vecs) < 2:
        return
    r = max(0.005, float(radius))
    n_s = max(6, int(segs))

    # Build continuous parallel-transport orthonormal frames so elbows never twist/pinch
    t0 = (vecs[1] - vecs[0]).normalized()
    up_ref = Vector((0.0, 0.0, 1.0)) if abs(t0.z) < 0.92 else Vector((1.0, 0.0, 0.0))
    u_prev = t0.cross(up_ref).normalized()
    v_prev = t0.cross(u_prev).normalized()

    rings: list[list[Any]] = []
    for idx, p in enumerate(vecs):
        if idx == 0:
            t = (vecs[1] - vecs[0]).normalized()
        elif idx == len(vecs) - 1:
            t = (vecs[-1] - vecs[-2]).normalized()
        else:
            d1 = (vecs[idx] - vecs[idx - 1]).normalized()
            d2 = (vecs[idx + 1] - vecs[idx]).normalized()
            t_sum = d1 + d2
            t = t_sum.normalized() if t_sum.length > 1e-6 else d2

        if idx == 0:
            u, v = u_prev, v_prev
        else:
            # Project previous u onto plane perpendicular to new tangent t
            u = u_prev - t * u_prev.dot(t)
            if u.length < 1e-6:
                ref = Vector((0.0, 0.0, 1.0)) if abs(t.z) < 0.92 else Vector((1.0, 0.0, 0.0))
                u = t.cross(ref).normalized()
            else:
                u.normalize()
            v = t.cross(u).normalized()
            u_prev, v_prev = u, v

        ring = []
        for s in range(n_s):
            ang = 2.0 * math.pi * (s / float(n_s))
            co = p + (u * math.cos(ang) + v * math.sin(ang)) * r
            ring.append(bm.verts.new(co))
        rings.append(ring)

    for r0, r1 in zip(rings[:-1], rings[1:]):
        for s in range(n_s):
            sn = (s + 1) % n_s
            try:
                f = bm.faces.new((r0[s], r0[sn], r1[sn], r1[s]))
                f.material_index = mat_idx
                f.smooth = True
            except ValueError:
                pass

    for cap in (list(reversed(rings[0])), rings[-1]):
        try:
            f = bm.faces.new(cap)
            f.material_index = mat_idx
        except ValueError:
            pass


def _add_oriented_box(bm, center, x_axis, y_axis, z_axis, sx: float, sy: float, sz: float, mat_idx: int, bevel: float = 0.0) -> None:
    import bmesh
    from mathutils import Matrix, Vector

    c = Vector(center)
    xa = Vector(x_axis).normalized()
    ya = Vector(y_axis).normalized()
    za = Vector(z_axis).normalized()
    rot = Matrix((
        (xa.x, ya.x, za.x, 0.0),
        (xa.y, ya.y, za.y, 0.0),
        (xa.z, ya.z, za.z, 0.0),
        (0.0, 0.0, 0.0, 1.0),
    ))
    xf = Matrix.Translation(c) @ rot @ Matrix.Diagonal((sx, sy, sz, 1.0))
    ret = bmesh.ops.create_cube(bm, size=1.0, matrix=xf)
    verts = set(ret["verts"])
    if bevel > 0.002:
        edges = [e for e in bm.edges if e.verts[0] in verts and e.verts[1] in verts]
        bev = bmesh.ops.bevel(
            bm,
            geom=edges,
            offset=min(bevel, min(sx, sy, sz) * 0.22),
            segments=2,
            affect="EDGES",
            clamp_overlap=True,
        )
        verts |= set(bev.get("verts", []))
    for f in {f for v in verts if v.is_valid for f in v.link_faces}:
        f.material_index = mat_idx


def _add_oriented_cyl(bm, p_start, p_end, r1: float, r2: float, mat_idx: int, segs: int = 12) -> None:
    import bmesh
    from mathutils import Matrix, Vector

    a = Vector(p_start)
    b = Vector(p_end)
    diff = b - a
    length = diff.length
    if length < 1e-5:
        return
    z_axis = diff.normalized()
    q = Vector((0.0, 0.0, 1.0)).rotation_difference(z_axis)
    xf = Matrix.Translation(0.5 * (a + b)) @ q.to_matrix().to_4x4()
    ret = bmesh.ops.create_cone(
        bm,
        cap_ends=True,
        cap_tris=False,
        segments=max(6, int(segs)),
        radius1=max(0.004, float(r1)),
        radius2=max(0.004, float(r2)),
        depth=length,
        matrix=xf,
    )
    for f in {f for v in ret["verts"] if v.is_valid for f in v.link_faces}:
        f.material_index = mat_idx
        f.smooth = True


def _add_insulator_mount(bm, anchor, mount_dir, radius: float, mat_metal_idx: int, mat_brass_idx: int) -> None:
    """Build a ribbed cylindrical insulator & bolted steel wall-mount flange at a catenary endpoint."""
    from mathutils import Vector

    a = Vector(anchor)
    d = Vector(mount_dir).normalized()
    up = Vector((0.0, 0.0, 1.0)) if abs(d.z) < 0.92 else Vector((1.0, 0.0, 0.0))
    u = d.cross(up).normalized()
    v = d.cross(u).normalized()

    r_base = max(0.08, radius * 2.1)
    # Wall mounting steel plate (behind anchor along -d)
    _add_oriented_box(
        bm,
        a - d * 0.03,
        u,
        v,
        d,
        r_base * 2.8,
        r_base * 2.8,
        0.06,
        mat_metal_idx,
        bevel=0.012,
    )
    # 2 corner bolts
    for su, sv in ((-1.0, -1.0), (1.0, 1.0), (-1.0, 1.0), (1.0, -1.0)):
        bp = a + u * (su * r_base * 0.95) + v * (sv * r_base * 0.95)
        _add_oriented_cyl(bm, bp - d * 0.02, bp + d * 0.05, 0.024, 0.024, mat_brass_idx, segs=6)
    # Standoff neck + 3 stepped porcelain/brass insulator shed discs
    _add_oriented_cyl(bm, a, a + d * 0.34, r_base * 0.55, r_base * 0.48, mat_metal_idx, segs=12)
    for k in range(3):
        t0 = 0.08 + k * 0.08
        _add_oriented_cyl(bm, a + d * t0, a + d * (t0 + 0.045), r_base * 0.92, r_base * 0.85, mat_brass_idx, segs=14)


def _add_wall_saddle_clamp(
    bm,
    center,
    pipe_dir,
    wall_norm,
    pipe_radius: float,
    mat_metal_idx: int,
    mat_brass_idx: int,
) -> None:
    """Build a bolted steel saddle clamp strapping a wall conduit cleanly against masonry/titanium."""
    from mathutils import Vector

    c = Vector(center)
    t = Vector(pipe_dir).normalized()
    n = Vector(wall_norm).normalized()
    # Orthonormalize n against t
    n_perp = n - t * n.dot(t)
    if n_perp.length < 1e-5:
        ref = Vector((0.0, 0.0, 1.0)) if abs(t.z) < 0.92 else Vector((1.0, 0.0, 0.0))
        n_perp = t.cross(ref).normalized()
    else:
        n_perp.normalize()
    s_lat = t.cross(n_perp).normalized()

    r_clamp = pipe_radius + 0.032
    strap_w = max(0.11, pipe_radius * 1.15)
    # Cylindrical wrap collar around conduit
    _add_oriented_cyl(bm, c - t * (strap_w * 0.5), c + t * (strap_w * 0.5), r_clamp, r_clamp, mat_metal_idx, segs=14)
    # Mounting saddle plate seated behind conduit toward wall (-n_perp)
    back_c = c - n_perp * (pipe_radius + 0.04)
    plate_span = max(0.42, pipe_radius * 4.4)
    _add_oriented_box(
        bm,
        back_c,
        s_lat,
        t,
        n_perp,
        plate_span,
        strap_w * 1.15,
        0.06,
        mat_metal_idx,
        bevel=0.01,
    )
    # Twin side hex bolts anchoring the saddle ears
    for side in (-1.0, 1.0):
        bolt_base = back_c + s_lat * (side * plate_span * 0.36)
        _add_oriented_cyl(bm, bolt_base - n_perp * 0.02, bolt_base + n_perp * 0.075, 0.028, 0.028, mat_brass_idx, segs=6)


def _add_junction_box(
    bm,
    center,
    pipe_dir,
    wall_norm,
    pipe_radius: float,
    mat_metal_idx: int,
    mat_brass_idx: int,
) -> None:
    """Build a beveled industrial steel junction box with recessed bolted cover & brass gland nuts."""
    from mathutils import Vector

    c = Vector(center)
    t = Vector(pipe_dir).normalized()
    n = Vector(wall_norm).normalized()
    n_perp = n - t * n.dot(t)
    if n_perp.length < 1e-5:
        ref = Vector((0.0, 0.0, 1.0)) if abs(t.z) < 0.92 else Vector((1.0, 0.0, 0.0))
        n_perp = t.cross(ref).normalized()
    else:
        n_perp.normalize()
    s_lat = t.cross(n_perp).normalized()

    bw = max(0.58, pipe_radius * 5.8)
    bh = max(0.68, pipe_radius * 6.8)
    bd = max(0.32, pipe_radius * 3.2)

    # Main beveled enclosure body
    _add_oriented_box(bm, c, s_lat, t, n_perp, bw, bh, bd, mat_metal_idx, bevel=0.032)
    # Slightly raised front cover lid
    _add_oriented_box(
        bm,
        c + n_perp * (bd * 0.5 + 0.022),
        s_lat,
        t,
        n_perp,
        bw * 0.92,
        bh * 0.92,
        0.048,
        mat_metal_idx,
        bevel=0.016,
    )
    # 4 corner lid bolts
    for su in (-1.0, 1.0):
        for sv in (-1.0, 1.0):
            bp = c + n_perp * (bd * 0.5 + 0.03) + s_lat * (su * bw * 0.36) + t * (sv * bh * 0.36)
            _add_oriented_cyl(bm, bp, bp + n_perp * 0.045, 0.026, 0.026, mat_brass_idx, segs=6)
    # Brass conduit gland nuts entering & exiting top/bottom of box along pipe_dir
    for side in (-1.0, 1.0):
        gp0 = c + t * (side * bh * 0.5)
        gp1 = c + t * (side * (bh * 0.5 + 0.14))
        _add_oriented_cyl(bm, gp0, gp1, pipe_radius * 1.48, pipe_radius * 1.38, mat_brass_idx, segs=8)


def route_cables_and_conduits(
    routes: list[dict[str, Any]],
    wall_objs: list[Any],
    mats: dict[str, Any] | None,
    collection,
    *,
    bvh_cache: placement_audit.BVHCache | None = None,
) -> list[Any]:
    """Build overhead multi-wire catenary cable bundles and swept metallic wall conduits.

    Supported `kind` values:
      - `"catenary_cable"`: `{"name", "kind": "catenary_cable", "p0", "p1", "sag": 1.6, "wires": 2}`
        with cylindrical insulator wall mounts at `p0`/`p1`.
      - `"wall_conduit"`: `{"name", "kind": "wall_conduit", "waypoints": [...], "radius": 0.09,
        "clamp_spacing": 4.0, "junction_box": True}` with smooth 90-degree beveled elbows,
        bolted wall saddle clamps every ~4 studs, and a beveled steel junction box.
    """
    import bmesh
    import bpy
    from mathutils import Vector

    cache = bvh_cache if bvh_cache is not None else placement_audit.BVHCache()
    placement_audit._ensure_view_layer_updated()

    m_cable, m_metal, m_brass = _ensure_cable_materials(mats=mats)
    created: list[Any] = []
    target_col = collection or bpy.context.scene.collection

    def _infer_wall_normal(pt_v: Vector, fallback: Vector) -> Vector:
        if wall_objs:
            _loc, nrm, _ent = _find_nearest_target_objs(pt_v, 2.4, wall_objs, cache)
            if nrm is not None and nrm.length > 1e-6:
                nn = nrm.normalized()
                if nn.dot(fallback) < 0.0 and fallback.length > 1e-6:
                    # Prefer outward face toward route point
                    if _loc is not None and (pt_v - _loc).dot(nn) < 0.0:
                        nn = -nn
                return nn
        return fallback.normalized() if fallback.length > 1e-6 else Vector((0.0, -1.0, 0.0))

    for idx, route in enumerate(routes or []):
        name = str(route.get("name") or f"Route_{idx:02d}")
        kind = str(route.get("kind") or "catenary_cable").strip().lower()
        if kind not in ROUTE_KINDS:
            raise ValueError(f"Unsupported route kind {kind!r} on '{name}'; expected one of {sorted(ROUTE_KINDS)}")

        bm = bmesh.new()
        # Material slots: 0 = cable rubber, 1 = steel/iron conduit & mounts, 2 = brass hardware/insulators
        if kind == "catenary_cable":
            p0 = _as_vec3(route["p0"])
            p1 = _as_vec3(route["p1"])
            sag = float(route.get("sag", 1.6))
            wires = max(1, int(route.get("wires", 2)))
            radius = max(0.015, float(route.get("radius", 0.045)))
            steps = max(4, int(route.get("steps", 14)))
            spread = float(route.get("spread", max(0.14, radius * 3.2)))
            mount_insulators = bool(route.get("mount_insulators", True))

            v0 = Vector(p0)
            v1 = Vector(p1)
            span_v = v1 - v0
            if span_v.length < 1e-4:
                bm.free()
                continue
            dir_v = span_v.normalized()
            lat_v = dir_v.cross(Vector((0.0, 0.0, 1.0)))
            if lat_v.length < 1e-5:
                lat_v = Vector((1.0, 0.0, 0.0))
            else:
                lat_v.normalize()

            # Compute outward insulator normals at p0 and p1 (wall-aware when wall_objs provided)
            n0 = _infer_wall_normal(v0, dir_v)
            n1 = _infer_wall_normal(v1, -dir_v)

            for w_i in range(wires):
                frac = 0.0 if wires == 1 else (w_i / float(wires - 1)) - 0.5
                lat_off = lat_v * (frac * spread)
                z_off = Vector((0.0, 0.0, -abs(frac) * 0.12))
                w_sag = sag * (1.0 + 0.14 * frac + 0.08 * (w_i % 2))

                end0 = v0 + lat_off + z_off
                end1 = v1 + lat_off + z_off
                wire_p0 = end0 + (n0 * 0.28 if mount_insulators else Vector((0.0, 0.0, 0.0)))
                wire_p1 = end1 + (n1 * 0.28 if mount_insulators else Vector((0.0, 0.0, 0.0)))

                pts = compute_catenary_points(
                    (wire_p0.x, wire_p0.y, wire_p0.z),
                    (wire_p1.x, wire_p1.y, wire_p1.z),
                    sag=w_sag,
                    steps=steps,
                )
                _sweep_tube_bmesh(bm, pts, radius=radius, mat_idx=0, segs=8)

                if mount_insulators:
                    _add_insulator_mount(bm, end0, n0, radius=radius, mat_metal_idx=1, mat_brass_idx=2)
                    _add_insulator_mount(bm, end1, n1, radius=radius, mat_metal_idx=1, mat_brass_idx=2)

        else:
            # "wall_conduit"
            raw_wps = route.get("waypoints") or []
            if len(raw_wps) < 2:
                bm.free()
                continue
            radius = max(0.025, float(route.get("radius", 0.09)))
            elbow_radius = max(radius * 2.0, float(route.get("elbow_radius", 0.34)))
            elbow_segs = max(3, int(route.get("elbow_segments", 5)))
            clamp_spacing = max(1.0, float(route.get("clamp_spacing", 4.0)))
            add_junction = bool(route.get("junction_box", True))

            explicit_wn = route.get("wall_normal")
            default_wn = Vector(_as_vec3(explicit_wn)).normalized() if explicit_wn else Vector((0.0, -1.0, 0.0))

            wps = [_as_vec3(w) for w in raw_wps]
            # Optional gentle wall seating when requested
            if route.get("snap_to_wall", False) and wall_objs:
                snapped_wps: list[Vec3] = []
                for wp in wps:
                    loc_w, nrm_w, _ent = _find_nearest_target_objs(Vector(wp), 1.8, wall_objs, cache)
                    if loc_w is not None and nrm_w is not None and nrm_w.length > 1e-6:
                        nn = nrm_w.normalized()
                        if (Vector(wp) - loc_w).dot(nn) < 0.0:
                            nn = -nn
                        seated = loc_w + nn * (radius + 0.05)
                        snapped_wps.append((float(seated.x), float(seated.y), float(seated.z)))
                    else:
                        snapped_wps.append(wp)
                wps = snapped_wps

            smooth_pts = compute_conduit_polyline(wps, elbow_radius=elbow_radius, elbow_segments=elbow_segs)
            _sweep_tube_bmesh(bm, smooth_pts, radius=radius, mat_idx=1, segs=12)

            # Place bolted wall saddle clamps every ~clamp_spacing studs along each straight segment
            for seg_i in range(len(wps) - 1):
                pa = Vector(wps[seg_i])
                pb = Vector(wps[seg_i + 1])
                seg_vec = pb - pa
                seg_len = seg_vec.length
                if seg_len < 1.2:
                    continue
                seg_dir = seg_vec / seg_len
                # Keep clamps clear of elbows/endpoints
                margin = min(elbow_radius + 0.45, seg_len * 0.25)
                usable = seg_len - 2.0 * margin
                if usable <= 0.2:
                    positions = [0.5 * seg_len]
                else:
                    n_clamps = max(1, int(math.floor(usable / clamp_spacing)) + 1)
                    if n_clamps == 1:
                        positions = [0.5 * seg_len]
                    else:
                        positions = [margin + usable * (k / float(n_clamps - 1)) for k in range(n_clamps)]

                for dist_along in positions:
                    cp = pa + seg_dir * dist_along
                    wn = default_wn if explicit_wn else _infer_wall_normal(cp, default_wn)
                    _add_wall_saddle_clamp(
                        bm,
                        cp,
                        seg_dir,
                        wn,
                        pipe_radius=radius,
                        mat_metal_idx=1,
                        mat_brass_idx=2,
                    )

            # Place beveled steel junction box along route (default: midpoint of longest straight run or junction_index)
            if add_junction:
                j_idx = route.get("junction_index")
                if j_idx is not None and 0 <= int(j_idx) < len(wps) - 1:
                    si = int(j_idx)
                    ja = Vector(wps[si])
                    jb = Vector(wps[si + 1])
                    j_pos = 0.5 * (ja + jb)
                    j_dir = (jb - ja).normalized() if (jb - ja).length > 1e-5 else Vector((0.0, 0.0, 1.0))
                else:
                    # Choose midpoint of the longest segment so the junction box never collides with an elbow
                    best_si = max(
                        range(len(wps) - 1),
                        key=lambda i: (Vector(wps[i + 1]) - Vector(wps[i])).length,
                    )
                    ja = Vector(wps[best_si])
                    jb = Vector(wps[best_si + 1])
                    j_pos = ja.lerp(jb, 0.42)
                    j_dir = (jb - ja).normalized() if (jb - ja).length > 1e-5 else Vector((0.0, 0.0, 1.0))

                wn_j = default_wn if explicit_wn else _infer_wall_normal(j_pos, default_wn)
                _add_junction_box(
                    bm,
                    j_pos,
                    j_dir,
                    wn_j,
                    pipe_radius=radius,
                    mat_metal_idx=1,
                    mat_brass_idx=2,
                )

        if len(bm.faces) == 0:
            bm.free()
            continue

        bmesh.ops.recalc_face_normals(bm, faces=bm.faces)
        _assign_box_uvs_local(bm)
        me = bpy.data.meshes.new(name)
        bm.to_mesh(me)
        bm.free()
        me.update()

        mat_override = route.get("mat")
        primary_mat = mats[mat_override] if (isinstance(mat_override, str) and mats and mat_override in mats) else m_metal
        me.materials.append(m_cable)
        me.materials.append(primary_mat)
        me.materials.append(m_brass)

        ob = bpy.data.objects.new(name, me)
        ob["v4_micro_detail"] = True
        ob["v4_route_kind"] = kind
        target_col.objects.link(ob)
        created.append(ob)

    return created
