"""emblem_blender.py — Sculpted 3D Relief Heraldic Crest Renderer in Blender Cycles (Parallax UI v11).

Headless Blender 5.x Cycles script invoked by ``kit/ui/emblem.py --engine cycles``:
    blender -b --factory-startup --python-exit-code 2 -P kit/ui/emblem_blender.py -- --job <job.json>

Constructs genuine multi-layer 3D sculpted beveled heraldic geometry (never flat cards):
  - Multi-tier beveled shield / rosette / octagon / wax_seal / wreath / wings backing with
    raised crowned outer frame lip, recessed concave enameled inner well, and physical
    chamfered rivets / 3D filigree scrolls / twisted helical rope cables along the bezel;
  - True 3D sculpted raised charge centerpiece (double-edged fullered broadsword with curved
    quillon crossguard, faceted 3D martial star, multi-pointed royal crown, astrolabe compass
    rose, layered cupped Tudor rose petals, or sculpted 3D relief skull);
  - Real 3D faceted octahedral/brilliant gems seated in 4-prong metallic bezel claws using
    ``lookdev.py`` refractive crystal glass + glowing emissive inner core;
  - Tier-escalated 3D curved laurel branches, swept layered feathered metallic wings, imperial
    crown finial, beveled rank stars, radiant starburst rays, and optional 3D folded scroll ribbon;
  - Shaded via ``kit/ui/lookdev.py`` (``aged_brass``, ``blued_steel``, ``hammered_gold``,
    ``cathedral_iron``, ``enamel_obsidian``, ``crystal_glass``, Bevel edge-wear + AO cavity
    patina/grime, studio key/rim/strip HDRI) on transparent RGBA Cycles film.
"""

from __future__ import annotations

import argparse
import json
import math
import os
import random
import sys
import time
from typing import Any

import bmesh  # noqa: E402
import bpy  # noqa: E402
import mathutils  # noqa: E402

HERE = os.path.dirname(os.path.abspath(__file__))
if HERE not in sys.path:
    sys.path.insert(0, HERE)

import lookdev  # noqa: E402


# --------------------------------------------------------------------------- Color & Scene Helpers
def _hex_lin(hex_str: str | None, default: tuple[float, float, float]) -> tuple[float, float, float]:
    if isinstance(hex_str, str) and hex_str.strip().startswith("#") and len(hex_str.strip()) == 7:
        try:
            return lookdev.hex_to_linear_rgb(hex_str.strip())
        except ValueError:
            pass
    return default


def _mix_rgb(
    a: tuple[float, float, float],
    b: tuple[float, float, float],
    t: float,
) -> tuple[float, float, float]:
    return (
        max(0.0, min(1.0, a[0] * (1.0 - t) + b[0] * t)),
        max(0.0, min(1.0, a[1] * (1.0 - t) + b[1] * t)),
        max(0.0, min(1.0, a[2] * (1.0 - t) + b[2] * t)),
    )


def _scale_rgb(c: tuple[float, float, float], k: float) -> tuple[float, float, float]:
    return (
        max(0.0, min(1.0, c[0] * k)),
        max(0.0, min(1.0, c[1] * k)),
        max(0.0, min(1.0, c[2] * k)),
    )


def _clear_scene() -> None:
    for ob in list(bpy.data.objects):
        bpy.data.objects.remove(ob, do_unlink=True)
    for me in list(bpy.data.meshes):
        if me.users == 0:
            bpy.data.meshes.remove(me)
    for ma in list(bpy.data.materials):
        if ma.users == 0:
            bpy.data.materials.remove(ma)


def _link_mesh(
    scene: bpy.types.Scene,
    name: str,
    bm: bmesh.types.BMesh,
    mat: bpy.types.Material,
    smooth: bool = True,
    bevel_width: float = 0.0,
    bevel_segments: int = 2,
    subsurf_levels: int = 0,
) -> bpy.types.Object:
    bmesh.ops.recalc_face_normals(bm, faces=list(bm.faces))
    me = bpy.data.meshes.new(name)
    bm.to_mesh(me)
    bm.free()
    for poly in me.polygons:
        poly.use_smooth = smooth
    ob = bpy.data.objects.new(name, me)
    scene.collection.objects.link(ob)
    if mat is not None:
        ob.data.materials.append(mat)
    if bevel_width > 1e-5:
        mod = ob.modifiers.new(name="Bevel", type="BEVEL")
        mod.width = float(bevel_width)
        mod.segments = max(1, int(bevel_segments))
        mod.limit_method = "ANGLE"
        mod.angle_limit = math.radians(32.0)
        mod.harden_normals = False
    if subsurf_levels > 0:
        sub = ob.modifiers.new(name="Subsurf", type="SUBSURF")
        sub.levels = subsurf_levels
        sub.render_levels = subsurf_levels
    return ob


# --------------------------------------------------------------------------- Lookdev Material Suite
def _build_emissive_core_material(
    name: str,
    color_lin: tuple[float, float, float],
    strength: float = 4.5,
) -> bpy.types.Material:
    mat = bpy.data.materials.new(name)
    mat.use_nodes = True
    nodes, links = mat.node_tree.nodes, mat.node_tree.links
    nodes.clear()
    out = nodes.new("ShaderNodeOutputMaterial")
    em = nodes.new("ShaderNodeEmission")
    em.inputs["Color"].default_value = (color_lin[0], color_lin[1], color_lin[2], 1.0)
    em.inputs["Strength"].default_value = float(strength)
    links.new(em.outputs["Emission"], out.inputs["Surface"])
    return mat


def _build_wax_material(name: str, base_lin: tuple[float, float, float]) -> bpy.types.Material:
    mat = bpy.data.materials.new(name)
    mat.use_nodes = True
    nodes, links = mat.node_tree.nodes, mat.node_tree.links
    bsdf = nodes["Principled BSDF"]
    bsdf.inputs["Base Color"].default_value = (base_lin[0], base_lin[1], base_lin[2], 1.0)
    bsdf.inputs["Metallic"].default_value = 0.0
    bsdf.inputs["Roughness"].default_value = 0.24
    lookdev._set_input(bsdf, "Coat Weight", 0.65)
    lookdev._set_input(bsdf, "Coat Roughness", 0.14)
    lookdev._set_input(bsdf, ("Subsurface Weight", "Subsurface"), 0.35)
    lookdev._set_input(bsdf, "Subsurface Scale", 0.06)
    tex = nodes.new("ShaderNodeTexCoord")
    noise = nodes.new("ShaderNodeTexNoise")
    noise.inputs["Scale"].default_value = 14.0
    noise.inputs["Detail"].default_value = 6.0
    links.new(tex.outputs["Object"], noise.inputs["Vector"])
    bump = nodes.new("ShaderNodeBump")
    bump.inputs["Strength"].default_value = 0.08
    bump.inputs["Distance"].default_value = 0.01
    links.new(noise.outputs["Fac"], bump.inputs["Height"])
    links.new(bump.outputs["Normal"], bsdf.inputs["Normal"])
    return mat


def _build_material_suite(
    backing: str,
    tier: str | None,
    pal: dict[str, Any],
) -> dict[str, bpy.types.Material]:
    """Build cohesive Cycles PBR materials via ``lookdev.py`` tailored to the emblem tier & palette."""
    tkey = (tier or "").strip().lower()
    metal_lin = _hex_lin(pal.get("metal"), (0.58, 0.36, 0.10))
    enamel_lin = _hex_lin(pal.get("enamel"), (0.04, 0.02, 0.04))
    accent_lin = _hex_lin(pal.get("accent"), (0.85, 0.66, 0.22))
    gem_lin = _hex_lin(pal.get("gem"), (0.85, 0.12, 0.18))

    if tkey == "bronze":
        primary_preset = "aged_brass"
        primary_ov = {
            "base": _mix_rgb(metal_lin, (0.28, 0.14, 0.055), 0.55),
            "roughness": 0.40,
            "hammered": 0.48,
            "wear_edge": 0.78,
            "edge_color": (0.68, 0.42, 0.18),
            "patina": 0.80,
            "patina_color": (0.04, 0.12, 0.09),
            "bevel_radius": 0.022,
            "ao_distance": 0.24,
        }
        accent_preset = "cathedral_iron"
        accent_ov = {"roughness": 0.46, "wear_edge": 0.72, "patina": 0.72, "bevel_radius": 0.018}
        enamel_ov = {"base": (0.025, 0.012, 0.007), "roughness": 0.22, "coat": 0.78}
        gem_glow = 1.6
    elif tkey == "silver":
        primary_preset = "blued_steel"
        primary_ov = {
            "base": (0.42, 0.48, 0.58),
            "roughness": 0.24,
            "anisotropic": 0.50,
            "wear_edge": 0.74,
            "edge_color": (0.82, 0.88, 0.96),
            "patina": 0.58,
            "patina_color": (0.02, 0.035, 0.07),
            "thin_film_thickness": 220.0,
            "bevel_radius": 0.020,
        }
        accent_preset = "aged_brass"
        accent_ov = {
            "base": (0.62, 0.66, 0.74),
            "roughness": 0.20,
            "metallic": 0.96,
            "wear_edge": 0.68,
            "edge_color": (0.94, 0.96, 1.0),
            "patina": 0.42,
        }
        enamel_ov = {"base": (0.008, 0.022, 0.068), "roughness": 0.14, "coat": 0.92}
        gem_glow = 2.4
    elif tkey == "gold":
        primary_preset = "hammered_gold"
        primary_ov = {
            "base": (0.72, 0.44, 0.09),
            "roughness": 0.25,
            "hammered": 0.52,
            "wear_edge": 0.74,
            "edge_color": (1.0, 0.82, 0.34),
            "patina": 0.68,
            "patina_color": (0.10, 0.045, 0.012),
            "bevel_radius": 0.020,
        }
        accent_preset = "aged_brass"
        accent_ov = {
            "base": (0.86, 0.58, 0.14),
            "roughness": 0.20,
            "metallic": 1.0,
            "wear_edge": 0.72,
            "edge_color": (1.0, 0.88, 0.44),
            "patina": 0.52,
            "patina_color": (0.12, 0.05, 0.015),
        }
        enamel_ov = {"base": (0.055, 0.004, 0.008), "roughness": 0.13, "coat": 0.95}
        gem_glow = 3.0
    elif tkey == "platinum":
        primary_preset = "blued_steel"
        primary_ov = {
            "base": (0.62, 0.70, 0.82),
            "roughness": 0.19,
            "metallic": 1.0,
            "anisotropic": 0.44,
            "wear_edge": 0.68,
            "edge_color": (0.96, 0.98, 1.0),
            "patina": 0.46,
            "patina_color": (0.025, 0.05, 0.12),
            "thin_film_thickness": 300.0,
            "bevel_radius": 0.018,
        }
        accent_preset = "hammered_gold"
        accent_ov = {
            "base": (0.80, 0.76, 0.64),
            "roughness": 0.19,
            "hammered": 0.34,
            "thin_film_thickness": 260.0,
        }
        enamel_ov = {"base": (0.007, 0.018, 0.072), "roughness": 0.12, "coat": 0.96}
        gem_glow = 3.4
    elif tkey == "crimson":
        primary_preset = "cathedral_iron"
        primary_ov = {
            "base": (0.09, 0.025, 0.032),
            "roughness": 0.30,
            "metallic": 0.94,
            "hammered": 0.55,
            "wear_edge": 0.78,
            "edge_color": (0.72, 0.16, 0.14),
            "patina": 0.68,
            "patina_color": (0.20, 0.012, 0.012),
            "coat": 0.35,
            "bevel_radius": 0.020,
        }
        accent_preset = "hammered_gold"
        accent_ov = {
            "base": (0.78, 0.42, 0.11),
            "roughness": 0.22,
            "wear_edge": 0.74,
            "edge_color": (1.0, 0.72, 0.30),
            "patina": 0.60,
            "patina_color": (0.18, 0.018, 0.012),
        }
        enamel_ov = {"base": (0.048, 0.003, 0.007), "roughness": 0.12, "coat": 0.96}
        gem_glow = 4.2
    elif tkey == "mythic":
        primary_preset = "hammered_gold"
        primary_ov = {
            "base": (0.82, 0.54, 0.14),
            "roughness": 0.20,
            "hammered": 0.46,
            "wear_edge": 0.74,
            "edge_color": (1.0, 0.88, 0.48),
            "patina": 0.64,
            "patina_color": (0.08, 0.025, 0.16),
            "thin_film_thickness": 340.0,
            "thin_film_ior": 1.62,
            "bevel_radius": 0.018,
        }
        accent_preset = "hammered_gold"
        accent_ov = {
            "base": (0.92, 0.66, 0.20),
            "roughness": 0.18,
            "metallic": 1.0,
            "wear_edge": 0.78,
            "edge_color": (0.68, 0.92, 1.0),
            "patina": 0.56,
            "patina_color": (0.09, 0.03, 0.22),
            "thin_film_thickness": 390.0,
        }
        enamel_ov = {"base": (0.012, 0.005, 0.048), "roughness": 0.10, "coat": 0.98}
        gem_glow = 4.8
    else:
        # Custom single emblem derived from caller palette
        warmth = metal_lin[0] - metal_lin[2]
        if warmth > 0.12:
            primary_preset = "hammered_gold" if metal_lin[0] > 0.45 else "aged_brass"
        else:
            primary_preset = "blued_steel"
        primary_ov = {
            "base": _scale_rgb(metal_lin, 0.82),
            "roughness": 0.26,
            "wear_edge": 0.72,
            "patina": 0.62,
            "bevel_radius": 0.020,
        }
        accent_preset = "hammered_gold" if primary_preset != "hammered_gold" else "aged_brass"
        accent_ov = {
            "base": _scale_rgb(_mix_rgb(metal_lin, accent_lin, 0.45), 0.88),
            "roughness": 0.22,
            "wear_edge": 0.68,
            "patina": 0.52,
        }
        enamel_ov = {"base": _scale_rgb(enamel_lin, 0.45), "roughness": 0.15, "coat": 0.92}
        gem_glow = 2.6

    primary_mat = lookdev.build_wear_material("emblem_primary", primary_preset, overrides=primary_ov)
    accent_mat = lookdev.build_wear_material("emblem_accent", accent_preset, overrides=accent_ov)
    dark_trim_mat = lookdev.build_wear_material(
        "emblem_dark_trim",
        "cathedral_iron",
        overrides={"base": (0.06, 0.055, 0.055), "roughness": 0.34, "wear_edge": 0.64, "patina": 0.74, "bevel_radius": 0.016},
    )
    enamel_mat = lookdev.build_wear_material("emblem_enamel", "enamel_obsidian", overrides=enamel_ov)

    if backing == "wax_seal":
        wax_col = _mix_rgb(_scale_rgb(enamel_lin, 0.6), (0.18, 0.012, 0.015), 0.45)
        enamel_mat = _build_wax_material("emblem_wax", wax_col)
        primary_mat = _build_wax_material("emblem_wax_rim", _scale_rgb(wax_col, 1.18))

    gem_glass = lookdev.build_glass_material(
        "emblem_gem_crystal",
        "crystal_glass",
        overrides={
            "base": _scale_rgb(gem_lin, 0.92),
            "ior": 1.77,
            "roughness": 0.016,
            "coat": 1.0,
            "thin_film_thickness": 280.0,
            "scratches": 0.04,
        },
    )
    # Enrich refractive crystal facets with rich internal gem body color & subtle inner glow
    g_bsdf = gem_glass.node_tree.nodes.get("Principled BSDF")
    if g_bsdf is not None:
        g_bsdf.inputs["Base Color"].default_value = (gem_lin[0], gem_lin[1], gem_lin[2], 1.0)
        lookdev._set_input(g_bsdf, "Emission Color", (gem_lin[0], gem_lin[1], gem_lin[2], 1.0))
        lookdev._set_input(g_bsdf, "Emission Strength", max(0.35, gem_glow * 0.22))
    gem_core = _build_emissive_core_material("emblem_gem_core", _scale_rgb(gem_lin, 0.95), strength=gem_glow)
    aura_mat = _build_emissive_core_material(
        "emblem_aura",
        _mix_rgb(accent_lin, gem_lin, 0.42),
        strength=1.8 if tkey == "mythic" else 1.4,
    )

    return {
        "primary": primary_mat,
        "accent": accent_mat,
        "dark": dark_trim_mat,
        "enamel": enamel_mat,
        "gem_glass": gem_glass,
        "gem_core": gem_core,
        "aura": aura_mat,
    }


# --------------------------------------------------------------------------- 2D Heraldic Contour Samplers
def _cubic_bezier(
    p0: tuple[float, float],
    p1: tuple[float, float],
    p2: tuple[float, float],
    p3: tuple[float, float],
    steps: int,
) -> list[tuple[float, float]]:
    pts: list[tuple[float, float]] = []
    for i in range(steps):
        t = i / float(steps)
        u = 1.0 - t
        x = u * u * u * p0[0] + 3 * u * u * t * p1[0] + 3 * u * t * t * p2[0] + t * t * t * p3[0]
        y = u * u * u * p0[1] + 3 * u * u * t * p1[1] + 3 * u * t * t * p2[1] + t * t * t * p3[1]
        pts.append((x, y))
    return pts


def _ensure_ccw(pts: list[tuple[float, float]]) -> list[tuple[float, float]]:
    area = 0.0
    n = len(pts)
    for i in range(n):
        x0, y0 = pts[i]
        x1, y1 = pts[(i + 1) % n]
        area += x0 * y1 - x1 * y0
    return list(reversed(pts)) if area < 0.0 else pts


def _shield_contour(sx: float = 1.0, sy: float = 1.0, segs: int = 16) -> list[tuple[float, float]]:
    """Classic Gothic heater shield in normalized Blender XY (+Y up, CCW)."""
    w = 0.74 * sx
    top = 0.84 * sy
    bot = -0.92 * sy
    pts: list[tuple[float, float]] = []
    # Top-center -> top-left -> bottom-tip -> top-right -> top-center (CCW)
    pts += _cubic_bezier((0.0, top + 0.05 * sy), (-w * 0.44, top + 0.05 * sy), (-w * 0.86, top - 0.02 * sy), (-w, top - 0.12 * sy), segs)
    pts += _cubic_bezier((-w, top - 0.12 * sy), (-w * 1.03, 0.10 * sy), (-w * 0.84, -0.50 * sy), (0.0, bot), segs)
    pts += _cubic_bezier((0.0, bot), (w * 0.84, -0.50 * sy), (w * 1.03, 0.10 * sy), (w, top - 0.12 * sy), segs)
    pts += _cubic_bezier((w, top - 0.12 * sy), (w * 0.86, top - 0.02 * sy), (w * 0.44, top + 0.05 * sy), (0.0, top + 0.05 * sy), segs)
    return _ensure_ccw(pts)


def _rosette_contour(r_outer: float = 0.90, r_inner: float = 0.74, lobes: int = 16, ppl: int = 6) -> list[tuple[float, float]]:
    pts: list[tuple[float, float]] = []
    total = lobes * ppl
    for i in range(total):
        a = i * (2.0 * math.pi / total)
        wave = 0.5 - 0.5 * math.cos(a * lobes)
        r = r_inner + (r_outer - r_inner) * (wave ** 0.75)
        pts.append((r * math.cos(a), r * math.sin(a)))
    return _ensure_ccw(pts)


def _octagon_contour(r: float = 0.86, chamfer: float = 0.42, subdiv: int = 6) -> list[tuple[float, float]]:
    c = r * chamfer
    corners = [
        (c, r), (-c, r), (-r, c), (-r, -c),
        (-c, -r), (c, -r), (r, -c), (r, c),
    ]
    pts: list[tuple[float, float]] = []
    for i in range(len(corners)):
        p0 = corners[i]
        p1 = corners[(i + 1) % len(corners)]
        for k in range(subdiv):
            t = k / float(subdiv)
            pts.append((p0[0] * (1.0 - t) + p1[0] * t, p0[1] * (1.0 - t) + p1[1] * t))
    return _ensure_ccw(pts)


def _wax_contour(r_base: float = 0.88, seed: int = 7, n: int = 72) -> list[tuple[float, float]]:
    rng = random.Random(seed + 41)
    ph1, ph2, ph3 = rng.uniform(0, 2 * math.pi), rng.uniform(0, 2 * math.pi), rng.uniform(0, 2 * math.pi)
    pts: list[tuple[float, float]] = []
    for i in range(n):
        th = i * (2.0 * math.pi / n)
        wob = 1.0 + 0.072 * math.sin(3 * th + ph1) + 0.044 * math.cos(5 * th + ph2) + 0.028 * math.sin(7 * th + ph3)
        r = r_base * wob
        pts.append((r * math.cos(th), r * math.sin(th)))
    return _ensure_ccw(pts)


def _circle_contour(r: float = 0.78, n: int = 64) -> list[tuple[float, float]]:
    return _ensure_ccw([(r * math.cos(i * 2.0 * math.pi / n), r * math.sin(i * 2.0 * math.pi / n)) for i in range(n)])


def _scale_contour(pts: list[tuple[float, float]], sx: float, sy: float | None = None) -> list[tuple[float, float]]:
    sy_ = sx if sy is None else sy
    return [(x * sx, y * sy_) for x, y in pts]


# --------------------------------------------------------------------------- 3D Sculpted Mesh Builders
def _make_profiled_plate(
    scene: bpy.types.Scene,
    name: str,
    pts_2d: list[tuple[float, float]],
    z_bot: float,
    z_top: float,
    mat: bpy.types.Material,
    dome: float = 0.0,
    spine_ridge: float = 0.0,
    rings: int = 4,
    bevel_width: float = 0.018,
    smooth: bool = True,
) -> bpy.types.Object:
    """Build a watertight 3D sculpted relief plate with radial quad topology, optional concave/convex dome & heraldic spine."""
    bm = bmesh.new()
    n = len(pts_2d)
    cx_p = sum(p[0] for p in pts_2d) / float(max(1, n))
    cy_p = sum(p[1] for p in pts_2d) / float(max(1, n))

    def _front_z(x: float, y: float, frac: float) -> float:
        # frac = 0 at polygon centroid, 1 at rim
        z = z_top + dome * (1.0 - frac * frac)
        if spine_ridge > 0.0:
            z += spine_ridge * max(0.0, 1.0 - abs(x - cx_p) / 0.32) * (1.0 - 0.65 * frac * frac)
        return z

    # Front surface: centroid vertex + concentric rings interpolated from centroid to perimeter
    v_fc = bm.verts.new((cx_p, cy_p, _front_z(cx_p, cy_p, 0.0)))
    front_rings: list[list[bmesh.types.BMVert]] = []
    for r_idx in range(1, rings + 1):
        f = r_idx / float(rings)
        ring: list[bmesh.types.BMVert] = []
        for x, y in pts_2d:
            px = cx_p + (x - cx_p) * f
            py = cy_p + (y - cy_p) * f
            ring.append(bm.verts.new((px, py, _front_z(px, py, f))))
        front_rings.append(ring)

    # Back surface: flat centroid + slightly inset outer back ring
    v_bc = bm.verts.new((cx_p, cy_p, z_bot))
    back_ring = [bm.verts.new((cx_p + (x - cx_p) * 0.96, cy_p + (y - cy_p) * 0.96, z_bot)) for x, y in pts_2d]

    # Front fan + quads
    for i in range(n):
        j = (i + 1) % n
        bm.faces.new((v_fc, front_rings[0][i], front_rings[0][j]))
    for r_idx in range(rings - 1):
        r0 = front_rings[r_idx]
        r1 = front_rings[r_idx + 1]
        for i in range(n):
            j = (i + 1) % n
            bm.faces.new((r0[i], r1[i], r1[j], r0[j]))

    # Side rim quads
    outer_f = front_rings[-1]
    for i in range(n):
        j = (i + 1) % n
        bm.faces.new((outer_f[i], back_ring[i], back_ring[j], outer_f[j]))

    # Back cap fan
    for i in range(n):
        j = (i + 1) % n
        bm.faces.new((v_bc, back_ring[j], back_ring[i]))

    return _link_mesh(scene, name, bm, mat, smooth=smooth, bevel_width=bevel_width, bevel_segments=3)


def _make_bezel_ring(
    scene: bpy.types.Scene,
    name: str,
    outer_pts: list[tuple[float, float]],
    inner_pts: list[tuple[float, float]],
    z_bot: float,
    z_top: float,
    crown_lift: float,
    mat: bpy.types.Material,
    bevel_width: float = 0.012,
    smooth: bool = True,
) -> bpy.types.Object:
    """Build a sculpted 3D stepped & crowned metallic bezel frame around an inner recessed well."""
    bm = bmesh.new()
    n = len(outer_pts)
    assert len(inner_pts) == n

    # 6-point closed cross-section profile per contour station (outer-bot, outer-lip, crown-outer, crown-inner, inner-lip, inner-bot)
    profile_rings: list[list[bmesh.types.BMVert]] = [[] for _ in range(6)]
    for i in range(n):
        ox, oy = outer_pts[i]
        ix, iy = inner_pts[i]
        dx, dy = ix - ox, iy - oy
        pts_prof = [
            (ox, oy, z_bot),
            (ox + dx * 0.04, oy + dy * 0.04, z_top),
            (ox + dx * 0.34, oy + dy * 0.34, z_top + crown_lift),
            (ox + dx * 0.72, oy + dy * 0.72, z_top + crown_lift * 0.82),
            (ix - dx * 0.04, iy - dy * 0.04, z_top - 0.015),
            (ix, iy, z_bot),
        ]
        for k, co in enumerate(pts_prof):
            profile_rings[k].append(bm.verts.new(co))

    m = len(profile_rings)
    for k in range(m):
        r0 = profile_rings[k]
        r1 = profile_rings[(k + 1) % m]
        for i in range(n):
            j = (i + 1) % n
            bm.faces.new((r0[i], r0[j], r1[j], r1[i]))

    return _link_mesh(scene, name, bm, mat, smooth=smooth, bevel_width=bevel_width, bevel_segments=2)


def _make_swept_tube(
    scene: bpy.types.Scene,
    name: str,
    path_3d: list[tuple[float, float, float]],
    radii: list[float],
    mat: bpy.types.Material,
    segs: int = 10,
    closed_loop: bool = False,
    smooth: bool = True,
) -> bpy.types.Object:
    """Sweep a smooth circular 3D tube along ``path_3d`` with per-station radius."""
    bm = bmesh.new()
    pts = [mathutils.Vector(p) for p in path_3d]
    n = len(pts)
    rings: list[list[bmesh.types.BMVert]] = []

    for i in range(n):
        if closed_loop:
            tang = (pts[(i + 1) % n] - pts[(i - 1) % n]).normalized()
        elif i == 0:
            tang = (pts[1] - pts[0]).normalized()
        elif i == n - 1:
            tang = (pts[-1] - pts[-2]).normalized()
        else:
            tang = (pts[i + 1] - pts[i - 1]).normalized()
        if tang.length < 1e-6:
            tang = mathutils.Vector((1.0, 0.0, 0.0))
        ref = mathutils.Vector((0.0, 0.0, 1.0)) if abs(tang.z) < 0.92 else mathutils.Vector((1.0, 0.0, 0.0))
        u = tang.cross(ref).normalized()
        v = tang.cross(u).normalized()
        rad = float(radii[i])
        ring: list[bmesh.types.BMVert] = []
        for s in range(segs):
            ang = s * (2.0 * math.pi / segs)
            offset = u * (math.cos(ang) * rad) + v * (math.sin(ang) * rad)
            ring.append(bm.verts.new(pts[i] + offset))
        rings.append(ring)

    limit = n if closed_loop else n - 1
    for i in range(limit):
        r0 = rings[i]
        r1 = rings[(i + 1) % n]
        for s in range(segs):
            s2 = (s + 1) % segs
            bm.faces.new((r0[s], r0[s2], r1[s2], r1[s]))

    if not closed_loop:
        c0 = bm.verts.new(pts[0])
        c1 = bm.verts.new(pts[-1])
        for s in range(segs):
            s2 = (s + 1) % segs
            bm.faces.new((c0, rings[0][s2], rings[0][s]))
            bm.faces.new((c1, rings[-1][s], rings[-1][s2]))

    return _link_mesh(scene, name, bm, mat, smooth=smooth)


def _make_sculpted_blade_leaf(
    scene: bpy.types.Scene,
    name: str,
    root: tuple[float, float, float],
    tip: tuple[float, float, float],
    width: float,
    thickness: float,
    arch_z: float,
    mat: bpy.types.Material,
    twist_deg: float = 0.0,
    curve_side: float = 0.0,
    stations: int = 7,
) -> bpy.types.Object:
    """Build a true 3D curved metallic laurel leaf or feathered wing blade with raised central spine ridge."""
    bm = bmesh.new()
    p0 = mathutils.Vector(root)
    p1 = mathutils.Vector(tip)
    axis = p1 - p0
    length = axis.length
    if length < 1e-5:
        bm.free()
        return None  # type: ignore[return-value]
    fwd = axis.normalized()
    up = mathutils.Vector((0.0, 0.0, 1.0))
    side = up.cross(fwd)
    if side.length < 1e-5:
        side = mathutils.Vector((1.0, 0.0, 0.0))
    else:
        side.normalize()
    up = fwd.cross(side).normalized()

    v_root = bm.verts.new(p0)
    rings: list[list[bmesh.types.BMVert]] = []
    for i in range(1, stations):
        t = i / float(stations)
        # Smooth organic lance/feather width profile (widest around t=0.38, tapers cleanly to point)
        w_t = width * math.sin(math.pi * (t ** 0.78))
        th_t = thickness * (1.0 - 0.55 * t) * math.sin(math.pi * (t ** 0.65))
        th_t = max(thickness * 0.18, th_t)
        bend = curve_side * length * math.sin(math.pi * t) * 0.25
        lift = arch_z * math.sin(math.pi * (t ** 0.85))
        center = p0 + fwd * (t * length) + side * bend + up * lift

        tw = math.radians(twist_deg * t)
        s_vec = side * math.cos(tw) + up * math.sin(tw)
        u_vec = -side * math.sin(tw) + up * math.cos(tw)

        # 6-vertex diamond-lenticular cross section (left edge, top-left shoulder, top spine ridge, top-right, right edge, bottom belly)
        cross = [
            center - s_vec * w_t,
            center - s_vec * (w_t * 0.48) + u_vec * (th_t * 0.52),
            center + u_vec * (th_t * 1.15),
            center + s_vec * (w_t * 0.48) + u_vec * (th_t * 0.52),
            center + s_vec * w_t,
            center - u_vec * (th_t * 0.65),
        ]
        rings.append([bm.verts.new(c) for c in cross])

    tip_pos = p1 + up * (arch_z * 0.25)
    v_tip = bm.verts.new(tip_pos)

    m = 6
    for s in range(m):
        s2 = (s + 1) % m
        bm.faces.new((v_root, rings[0][s2], rings[0][s]))
    for i in range(len(rings) - 1):
        r0, r1 = rings[i], rings[i + 1]
        for s in range(m):
            s2 = (s + 1) % m
            bm.faces.new((r0[s], r0[s2], r1[s2], r1[s]))
    for s in range(m):
        s2 = (s + 1) % m
        bm.faces.new((v_tip, rings[-1][s], rings[-1][s2]))

    return _link_mesh(scene, name, bm, mat, smooth=True)


def _make_rivet(
    scene: bpy.types.Scene,
    name: str,
    loc: tuple[float, float, float],
    radius: float,
    mat: bpy.types.Material,
    collar_mat: bpy.types.Material,
) -> None:
    """Place a physical 3D chamfered metallic rivet seated in a recessed collar ring."""
    cx, cy, cz = loc
    # Collar washer
    bm_c = bmesh.new()
    bmesh.ops.create_cone(
        bm_c,
        cap_ends=True,
        cap_tris=False,
        segments=12,
        radius1=radius * 1.32,
        radius2=radius * 1.18,
        depth=radius * 0.48,
        matrix=mathutils.Matrix.Translation((cx, cy, cz + radius * 0.12)),
    )
    _link_mesh(scene, f"{name}_collar", bm_c, collar_mat, smooth=True)

    # Domed chamfered rivet cap (squashed UV sphere)
    bm_r = bmesh.new()
    bmesh.ops.create_uvsphere(
        bm_r,
        u_segments=14,
        v_segments=8,
        radius=radius,
        matrix=mathutils.Matrix.Translation((cx, cy, cz + radius * 0.28)) @ mathutils.Matrix.Diagonal((1.0, 1.0, 0.58, 1.0)),
    )
    _link_mesh(scene, name, bm_r, mat, smooth=True)


def _make_faceted_gem_in_prongs(
    scene: bpy.types.Scene,
    name: str,
    loc: tuple[float, float, float],
    radius: float,
    mats: dict[str, bpy.types.Material],
    n_prongs: int = 4,
) -> None:
    """Build a real 3D faceted octahedral/brilliant gemstone with inner glow core seated in metallic bezel prongs."""
    cx, cy, cz = loc
    # 1. Machined bezel cup base
    bm_cup = bmesh.new()
    bmesh.ops.create_cone(
        bm_cup,
        cap_ends=True,
        cap_tris=False,
        segments=16,
        radius1=radius * 1.30,
        radius2=radius * 1.16,
        depth=radius * 0.65,
        matrix=mathutils.Matrix.Translation((cx, cy, cz + radius * 0.18)),
    )
    _link_mesh(scene, f"{name}_cup", bm_cup, mats["dark"], smooth=True, bevel_width=radius * 0.08)

    # 2. Faceted 8-side brilliant/octahedral crystal shell (crisp flat facets for Cycles refraction!)
    def _build_crystal(bm: bmesh.types.BMesh, rad: float, z0: float) -> None:
        n_fac = 8
        girdle_z = z0 + rad * 0.45
        table_z = z0 + rad * 1.02
        pav_z = z0 - rad * 0.22
        table_r = rad * 0.46
        v_pav = bm.verts.new((cx, cy, pav_z))
        v_top = bm.verts.new((cx, cy, table_z + rad * 0.04))
        girdle = [
            bm.verts.new((cx + rad * math.cos(i * 2 * math.pi / n_fac), cy + rad * math.sin(i * 2 * math.pi / n_fac), girdle_z))
            for i in range(n_fac)
        ]
        table = [
            bm.verts.new((
                cx + table_r * math.cos((i + 0.5) * 2 * math.pi / n_fac),
                cy + table_r * math.sin((i + 0.5) * 2 * math.pi / n_fac),
                table_z,
            ))
            for i in range(n_fac)
        ]
        for i in range(n_fac):
            j = (i + 1) % n_fac
            bm.faces.new((v_pav, girdle[j], girdle[i]))
            bm.faces.new((girdle[i], girdle[j], table[i]))
            bm.faces.new((girdle[j], table[j], table[i]))
            bm.faces.new((v_top, table[i], table[j]))

    bm_gem = bmesh.new()
    _build_crystal(bm_gem, radius, cz)
    _link_mesh(scene, f"{name}_crystal", bm_gem, mats["gem_glass"], smooth=False)

    # 3. Inner glowing crystal heart core
    bm_core = bmesh.new()
    _build_crystal(bm_core, radius * 0.58, cz + radius * 0.16)
    _link_mesh(scene, f"{name}_core", bm_core, mats["gem_core"], smooth=False)

    # 4. Sculpted metallic bezel claw prongs hugging the crystal crown
    for k in range(n_prongs):
        ang = k * (2.0 * math.pi / n_prongs) + math.pi / float(n_prongs)
        ca, sa = math.cos(ang), math.sin(ang)
        path = [
            (cx + ca * radius * 1.24, cy + sa * radius * 1.24, cz + radius * 0.05),
            (cx + ca * radius * 1.16, cy + sa * radius * 1.16, cz + radius * 0.56),
            (cx + ca * radius * 0.90, cy + sa * radius * 0.90, cz + radius * 0.94),
            (cx + ca * radius * 0.66, cy + sa * radius * 0.66, cz + radius * 0.98),
        ]
        rads = [radius * 0.18, radius * 0.16, radius * 0.13, radius * 0.08]
        _make_swept_tube(scene, f"{name}_prong_{k}", path, rads, mats["accent"], segs=7)


# --------------------------------------------------------------------------- 6 Backings & 4 Borders
def _build_backing(
    scene: bpy.types.Scene,
    backing: str,
    mats: dict[str, bpy.types.Material],
    seed: int,
) -> tuple[list[tuple[float, float, float]], float]:
    """Build the multi-layer 3D beveled heraldic backing. Returns `(bezel_anchors_3d, charge_radius)`."""
    anchors: list[tuple[float, float, float]] = []

    if backing == "shield":
        outer = _shield_contour(1.0, 1.0, segs=16)
        mid = _shield_contour(0.86, 0.87, segs=16)
        inner = _shield_contour(0.77, 0.79, segs=16)
        # Thick beveled armored chassis backplate
        _make_profiled_plate(scene, "shield_backplate", outer, -0.14, 0.01, mats["dark"], dome=0.0, bevel_width=0.022)
        # Raised crowned outer metallic frame lip
        _make_bezel_ring(scene, "shield_outer_bezel", outer, mid, -0.02, 0.10, crown_lift=0.055, mat=mats["primary"], bevel_width=0.014)
        # Secondary chamfered inner molding ring
        _make_bezel_ring(scene, "shield_inner_step", mid, inner, 0.0, 0.075, crown_lift=0.024, mat=mats["accent"], bevel_width=0.010)
        # Recessed concave enameled inner well with subtle heraldic center spine ridge
        _make_profiled_plate(
            scene, "shield_enamel_well", _shield_contour(0.79, 0.81, segs=16),
            -0.02, 0.042, mats["enamel"], dome=-0.042, spine_ridge=0.022, rings=5, bevel_width=0.008,
        )
        z_rim = 0.145
        anchors = [
            (0.0, 0.80, z_rim),
            (-0.34, 0.77, z_rim), (0.34, 0.77, z_rim),
            (-0.66, 0.65, z_rim), (0.66, 0.65, z_rim),
            (-0.68, 0.22, z_rim), (0.68, 0.22, z_rim),
            (-0.58, -0.22, z_rim), (0.58, -0.22, z_rim),
            (-0.34, -0.58, z_rim), (0.34, -0.58, z_rim),
            (0.0, -0.80, z_rim),
        ]
        return anchors, 0.56

    if backing == "rosette":
        outer = _rosette_contour(0.92, 0.76, lobes=16, ppl=6)
        inner_c = _circle_contour(0.68, n=96)
        well_c = _circle_contour(0.58, n=96)
        _make_profiled_plate(scene, "rosette_body", outer, -0.12, 0.07, mats["primary"], dome=0.04, rings=4, bevel_width=0.015)
        # 16 sculpted radial flute ribs around scallop lobes
        for i in range(16):
            ang = i * (2.0 * math.pi / 16.0)
            p0 = (0.64 * math.cos(ang), 0.64 * math.sin(ang), 0.075)
            p1 = (0.86 * math.cos(ang), 0.86 * math.sin(ang), 0.055)
            _make_swept_tube(scene, f"rosette_rib_{i}", [p0, p1], [0.022, 0.012], mats["accent"], segs=6)
        _make_bezel_ring(scene, "rosette_bezel", inner_c, well_c, 0.02, 0.11, crown_lift=0.048, mat=mats["accent"], bevel_width=0.010)
        _make_profiled_plate(scene, "rosette_well", _circle_contour(0.60, n=64), 0.0, 0.055, mats["enamel"], dome=-0.040, rings=5, bevel_width=0.008)
        for i in range(12):
            a = i * (2.0 * math.pi / 12.0) + math.pi * 0.5
            anchors.append((0.63 * math.cos(a), 0.63 * math.sin(a), 0.150))
        return anchors, 0.50

    if backing == "octagon":
        outer = _octagon_contour(0.88, 0.42, subdiv=6)
        mid = _octagon_contour(0.76, 0.42, subdiv=6)
        inner = _octagon_contour(0.66, 0.42, subdiv=6)
        _make_profiled_plate(scene, "oct_back", outer, -0.14, 0.02, mats["dark"], bevel_width=0.020, smooth=False)
        _make_bezel_ring(scene, "oct_outer_bezel", outer, mid, -0.01, 0.11, crown_lift=0.052, mat=mats["primary"], bevel_width=0.014, smooth=False)
        _make_bezel_ring(scene, "oct_inner_bezel", mid, inner, 0.01, 0.085, crown_lift=0.025, mat=mats["accent"], bevel_width=0.010, smooth=False)
        _make_profiled_plate(scene, "oct_well", _octagon_contour(0.68, 0.42, subdiv=6), 0.0, 0.048, mats["enamel"], dome=-0.036, rings=4, bevel_width=0.008)
        for i in range(8):
            a = i * (math.pi / 4.0) + math.pi / 8.0
            anchors.append((0.77 * math.cos(a), 0.77 * math.sin(a), 0.150))
        return anchors, 0.54

    if backing == "wax_seal":
        puddle = _wax_contour(0.88, seed=seed, n=72)
        _make_profiled_plate(scene, "wax_puddle", puddle, -0.10, 0.075, mats["enamel"], dome=0.035, rings=5, bevel_width=0.025)
        # Thick rounded molten wax collar ring around stamp basin
        ring_pts = [(0.68 * math.cos(i * 2 * math.pi / 64), 0.68 * math.sin(i * 2 * math.pi / 64), 0.105) for i in range(64)]
        _make_swept_tube(scene, "wax_collar", ring_pts, [0.072] * 64, mats["primary"], segs=12, closed_loop=True)
        # Inner stamped recessed basin
        _make_profiled_plate(scene, "wax_basin", _circle_contour(0.62, n=64), 0.0, 0.065, mats["enamel"], dome=-0.032, rings=4, bevel_width=0.008)
        for i in range(8):
            a = i * (2.0 * math.pi / 8.0) + math.pi * 0.5
            anchors.append((0.68 * math.cos(a), 0.68 * math.sin(a), 0.165))
        return anchors, 0.48

    if backing == "wreath":
        # Central armored medallion surrounded by full 3D twin-branch sculpted laurel wreath
        outer_c = _circle_contour(0.60, n=64)
        inner_c = _circle_contour(0.50, n=64)
        _make_profiled_plate(scene, "wreath_back", outer_c, -0.10, 0.02, mats["dark"], bevel_width=0.015)
        _make_bezel_ring(scene, "wreath_bezel", outer_c, inner_c, 0.0, 0.10, crown_lift=0.044, mat=mats["primary"], bevel_width=0.010)
        _make_profiled_plate(scene, "wreath_well", _circle_contour(0.52, n=64), 0.0, 0.048, mats["enamel"], dome=-0.034, rings=4)
        _build_3d_laurel_wreath(scene, mats["accent"], radius=0.77, span_deg=148.0, pairs=9, z_base=0.02)
        for i in range(8):
            a = i * (2.0 * math.pi / 8.0) + math.pi * 0.5
            anchors.append((0.55 * math.cos(a), 0.55 * math.sin(a), 0.138))
        return anchors, 0.44

    # wings backing: central boss shield + 3-bank swept 3D feathered wings
    _build_3d_wings(scene, mats["primary"], mats["accent"], banks=3, scale=1.0)
    outer = _shield_contour(0.72, 0.72, segs=14)
    inner = _shield_contour(0.58, 0.58, segs=14)
    _make_profiled_plate(scene, "wings_boss_back", outer, -0.06, 0.04, mats["dark"], bevel_width=0.016)
    _make_bezel_ring(scene, "wings_boss_bezel", outer, inner, 0.02, 0.12, crown_lift=0.046, mat=mats["primary"], bevel_width=0.010)
    _make_profiled_plate(scene, "wings_boss_well", _shield_contour(0.60, 0.60, segs=14), 0.02, 0.065, mats["enamel"], dome=-0.032, spine_ridge=0.016, rings=4)
    for i in range(6):
        a = i * (2.0 * math.pi / 6.0) + math.pi * 0.5
        anchors.append((0.46 * math.cos(a), 0.48 * math.sin(a), 0.155))
    return anchors, 0.42


def _build_border_ornaments(
    scene: bpy.types.Scene,
    border: str,
    backing: str,
    anchors: list[tuple[float, float, float]],
    mats: dict[str, bpy.types.Material],
    n_gems: int,
) -> None:
    """Add 3D border ornamentation (chamfered rivets, 3D filigree scrolls, twisted rope cable, or dual bevel) + pronged gems."""
    # Reserve symmetric heraldic anchors for prong-set gemstones first so rivets & gems never collide
    gem_indices: set[int] = set()
    if n_gems > 0 and anchors:
        if backing == "shield" and len(anchors) == 12:
            # Anchors layout: 0=top-center, (1,2)=upper, (3,4)=shoulders, (5,6)=upper-flanks, (7,8)=lower-flanks, (9,10)=chin, 11=bottom-tip
            sym_priority = [3, 4, 0, 11, 7, 8, 5, 6, 1, 2, 9, 10]
            gem_indices.update(sym_priority[:min(n_gems, len(sym_priority))])
        else:
            count = min(n_gems, len(anchors))
            step = max(1, len(anchors) // count)
            for i in range(count):
                gem_indices.add((i * step) % len(anchors))

    if border == "riveted":
        for idx, anc in enumerate(anchors):
            if idx in gem_indices:
                continue
            _make_rivet(scene, f"border_rivet_{idx}", anc, radius=0.032, mat=mats["accent"], collar_mat=mats["dark"])
    elif border == "filigree":
        # 3D sculpted C-scroll filigree flourishes hugging the actual bezel perimeter anchors
        for idx, anc in enumerate(anchors):
            if idx in gem_indices:
                continue
            ax, ay, az = anc
            r_pt = math.hypot(ax, ay) or 1.0
            rad_x, rad_y = ax / r_pt, ay / r_pt
            tan_x, tan_y = -rad_y, rad_x
            path = []
            for k in range(7):
                t = k / 6.0 - 0.5
                sx = ax + tan_x * (t * 0.14) + rad_x * (0.022 * math.sin(t * 2.0 * math.pi))
                sy = ay + tan_y * (t * 0.14) + rad_y * (0.022 * math.sin(t * 2.0 * math.pi))
                sz = az + 0.008 + 0.010 * math.cos(t * math.pi)
                path.append((sx, sy, sz))
            rads = [0.009 + 0.007 * math.cos((k / 6.0 - 0.5) * math.pi) for k in range(7)]
            _make_swept_tube(scene, f"filigree_scroll_{idx}", path, rads, mats["accent"], segs=7)
    elif border == "rope":
        # True 3D twin-strand helical twisted cable ring
        r_ring = 0.63 if backing in ("rosette", "wax_seal") else (0.55 if backing == "wreath" else 0.72)
        n_pts = 128
        twists = 24
        for strand in (0, 1):
            path = []
            for i in range(n_pts):
                th = i * (2.0 * math.pi / n_pts)
                ph = th * twists + strand * math.pi
                rr = r_ring + 0.018 * math.cos(ph)
                zz = 0.148 + 0.018 * math.sin(ph)
                if backing == "shield":
                    # Gently conform to shield width
                    sx = 0.90 if math.sin(th) > 0 else 0.78
                    path.append((rr * math.cos(th) * sx, rr * math.sin(th) * 1.06, zz))
                else:
                    path.append((rr * math.cos(th), rr * math.sin(th), zz))
            _make_swept_tube(scene, f"rope_strand_{strand}", path, [0.016] * n_pts, mats["accent"], segs=7, closed_loop=True)
    else:  # bevel
        # Extra crisp raised chamfered inner catch-light bead ring
        if backing == "shield":
            b_outer = _shield_contour(0.93, 0.94, segs=16)
            b_inner = _shield_contour(0.89, 0.90, segs=16)
            _make_bezel_ring(scene, "bevel_catch_lip", b_outer, b_inner, 0.10, 0.155, crown_lift=0.022, mat=mats["accent"], bevel_width=0.008)
        elif backing == "octagon":
            b_outer = _octagon_contour(0.82, 0.42, subdiv=6)
            b_inner = _octagon_contour(0.78, 0.42, subdiv=6)
            _make_bezel_ring(scene, "bevel_catch_lip", b_outer, b_inner, 0.10, 0.155, crown_lift=0.022, mat=mats["accent"], bevel_width=0.008, smooth=False)
        else:
            r_b = 0.64 if backing in ("rosette", "wax_seal") else 0.56
            ring_pts = [(r_b * math.cos(i * 2 * math.pi / 64), r_b * math.sin(i * 2 * math.pi / 64), 0.148) for i in range(64)]
            _make_swept_tube(scene, "bevel_catch_ring", ring_pts, [0.018] * 64, mats["accent"], segs=8, closed_loop=True)

    # Seat real 3D faceted gemstones in metallic claw prongs
    for idx in sorted(gem_indices):
        gx, gy, gz = anchors[idx]
        _make_faceted_gem_in_prongs(scene, f"bezel_gem_{idx}", (gx, gy, gz - 0.005), radius=0.046, mats=mats, n_prongs=4)


# --------------------------------------------------------------------------- 6 Sculpted 3D Relief Charges
def _build_charge_sword(
    scene: bpy.types.Scene,
    r: float,
    cy: float,
    mats: dict[str, bpy.types.Material],
) -> None:
    """True 3D double-edged fullered broadsword with curved quillon crossguard, ribbed grip & faceted pommel."""
    z0 = 0.055
    guard_y = cy - r * 0.34
    tip_y = cy + r * 1.12
    pommel_y = cy - r * 0.94

    # 1. Double-edged fullered 3D blade (lofted 8-vertex cross section with recessed central fuller!)
    bm = bmesh.new()
    stations = [
        (guard_y + 0.01, r * 0.175, 0.088, 0.056),
        (guard_y + r * 0.25, r * 0.165, 0.086, 0.054),
        (guard_y + r * 0.68, r * 0.145, 0.082, 0.052),
        (guard_y + r * 1.04, r * 0.118, 0.076, 0.068),  # fuller ends smoothly into central ridge
        (guard_y + r * 1.24, r * 0.072, 0.066, 0.066),
    ]
    rings: list[list[bmesh.types.BMVert]] = []
    for y_s, bw, z_ridge, z_fuller in stations:
        fw = bw * 0.28
        prof = [
            (-bw, y_s, z0 + 0.012),             # sharp left blade edge
            (-fw, y_s, z0 + z_ridge),           # left bevel ridge
            (0.0, y_s, z0 + z_fuller),          # central recessed fuller / spine
            (fw, y_s, z0 + z_ridge),            # right bevel ridge
            (bw, y_s, z0 + 0.012),              # sharp right blade edge
            (0.0, y_s, z0 - 0.015),             # rear backing spine
        ]
        rings.append([bm.verts.new(p) for p in prof])

    v_tip = bm.verts.new((0.0, tip_y, z0 + 0.022))
    v_base = bm.verts.new((0.0, guard_y + 0.01, z0 + 0.03))
    m = 6
    for s in range(m):
        s2 = (s + 1) % m
        bm.faces.new((v_base, rings[0][s2], rings[0][s]))
    for i in range(len(rings) - 1):
        r0, r1 = rings[i], rings[i + 1]
        for s in range(m):
            s2 = (s + 1) % m
            bm.faces.new((r0[s], r0[s2], r1[s2], r1[s]))
    for s in range(m):
        s2 = (s + 1) % m
        bm.faces.new((v_tip, rings[-1][s], rings[-1][s2]))
    _link_mesh(scene, "charge_sword_blade", bm, mats["accent"], smooth=False)

    # 2. Sculpted curved 3D quillon crossguard + flared tip terminals
    q_path = []
    q_rads = []
    for k in range(11):
        t = k / 10.0 - 0.5  # -0.5 .. 0.5
        qx = t * 2.0 * (r * 0.64)
        qy = guard_y + (t * t) * (r * 0.24)
        qz = z0 + 0.068 - abs(t) * 0.018
        q_path.append((qx, qy, qz))
        q_rads.append(r * (0.095 - 0.035 * abs(t * 2.0) + (0.045 if abs(t) > 0.44 else 0.0)))
    _make_swept_tube(scene, "charge_sword_crossguard", q_path, q_rads, mats["primary"], segs=10)

    # Central crossguard langet block
    bm_l = bmesh.new()
    bmesh.ops.create_cube(
        bm_l,
        size=1.0,
        matrix=mathutils.Matrix.Translation((0.0, guard_y, z0 + 0.072))
        @ mathutils.Matrix.Diagonal((r * 0.28, r * 0.22, 0.11, 1.0)),
    )
    _link_mesh(scene, "charge_sword_langet", bm_l, mats["primary"], smooth=False, bevel_width=0.014)

    # 3. Ribbed cylindrical grip
    grip_path = [(0.0, guard_y - r * 0.06, z0 + 0.055), (0.0, pommel_y + r * 0.14, z0 + 0.055)]
    _make_swept_tube(scene, "charge_sword_grip", grip_path, [r * 0.082, r * 0.072], mats["dark"], segs=12)
    for k in range(4):
        ry = guard_y - r * (0.16 + k * 0.105)
        ring_p = [
            (r * 0.092 * math.cos(i * 2 * math.pi / 14), ry, z0 + 0.055 + r * 0.075 * math.sin(i * 2 * math.pi / 14))
            for i in range(14)
        ]
        _make_swept_tube(scene, f"charge_sword_grip_ring_{k}", ring_p, [0.010] * 14, mats["accent"], segs=6, closed_loop=True)

    # 4. Faceted octagonal pommel
    bm_p = bmesh.new()
    bmesh.ops.create_icosphere(
        bm_p,
        subdivisions=1,
        radius=r * 0.155,
        matrix=mathutils.Matrix.Translation((0.0, pommel_y, z0 + 0.062))
        @ mathutils.Matrix.Diagonal((1.0, 1.15, 0.72, 1.0)),
    )
    _link_mesh(scene, "charge_sword_pommel", bm_p, mats["primary"], smooth=False, bevel_width=0.008)

    # 5. Faceted crossguard heart gem
    _make_faceted_gem_in_prongs(scene, "charge_sword_gem", (0.0, guard_y, z0 + 0.115), radius=r * 0.115, mats=mats, n_prongs=4)


def _build_charge_star(
    scene: bpy.types.Scene,
    r: float,
    cy: float,
    mats: dict[str, bpy.types.Material],
) -> None:
    """True 3D 8-point faceted martial star with raised central pyramid ridges & bezel-set heart crystal."""
    bm = bmesh.new()
    z0 = 0.055
    z_peak = 0.24
    v_top = bm.verts.new((0.0, cy, z_peak))
    v_bot = bm.verts.new((0.0, cy, z0 - 0.02))
    ring: list[bmesh.types.BMVert] = []
    n_pts = 8
    for i in range(n_pts * 2):
        ang = i * (math.pi / n_pts) + math.pi * 0.5
        if i % 2 == 0:
            rr = r * (1.04 if (i // 2) % 2 == 0 else 0.74)
            zz = z0 + 0.025
        else:
            rr = r * 0.29
            zz = z0 + 0.068
        ring.append(bm.verts.new((rr * math.cos(ang), cy + rr * math.sin(ang), zz)))

    m = len(ring)
    for i in range(m):
        j = (i + 1) % m
        bm.faces.new((v_top, ring[i], ring[j]))
        bm.faces.new((v_bot, ring[j], ring[i]))
    _link_mesh(scene, "charge_star_body", bm, mats["accent"], smooth=False)
    _make_faceted_gem_in_prongs(scene, "charge_star_gem", (0.0, cy, z_peak - 0.03), radius=r * 0.17, mats=mats, n_prongs=4)


def _build_charge_crown(
    scene: bpy.types.Scene,
    r: float,
    cy: float,
    mats: dict[str, bpy.types.Material],
    prefix: str = "charge_crown",
) -> None:
    """True 3D multi-pointed royal imperial crown with curved circlet, velvet cap, beveled spires & pronged jewels."""
    z0 = 0.055
    w = r * 0.92
    y_bot = cy - r * 0.44
    y_top = cy + r * 0.56

    # Recessed domed velvet/enamel cap
    bm_cap = bmesh.new()
    bmesh.ops.create_uvsphere(
        bm_cap,
        u_segments=20,
        v_segments=12,
        radius=1.0,
        matrix=mathutils.Matrix.Translation((0.0, cy - r * 0.06, z0 + 0.035))
        @ mathutils.Matrix.Diagonal((w * 0.66, r * 0.36, 0.085, 1.0)),
    )
    _link_mesh(scene, f"{prefix}_cap", bm_cap, mats["enamel"], smooth=True)

    # Curved 3D circlet band (arch along XY + convex forward belly in Z)
    band_top = []
    band_bot = []
    for k in range(13):
        t = k / 12.0 - 0.5
        bx = t * 2.0 * (w * 0.78)
        curve_y = -0.10 * r * (1.0 - 4.0 * t * t)
        bz = z0 + 0.115 + 0.045 * (1.0 - 4.0 * t * t)
        band_top.append((bx, y_bot + r * 0.16 + curve_y, bz))
        band_bot.append((bx, y_bot - r * 0.06 + curve_y, bz))
    _make_swept_tube(scene, f"{prefix}_band_top", band_top, [r * 0.046] * 13, mats["accent"], segs=8)
    _make_swept_tube(scene, f"{prefix}_band_bot", band_bot, [r * 0.046] * 13, mats["accent"], segs=8)
    band_mid = [((a[0] + b[0]) * 0.5, (a[1] + b[1]) * 0.5, (a[2] + b[2]) * 0.5 - 0.01) for a, b in zip(band_top, band_bot)]
    _make_swept_tube(scene, f"{prefix}_band_core", band_mid, [r * 0.11] * 13, mats["primary"], segs=8)

    # 5 sculpted beveled crown spires rising from circlet to pearl/orb finials
    spires = [
        (-w * 0.72, -w * 0.90, y_top - r * 0.08, 0.08),
        (-w * 0.36, -w * 0.38, y_top + r * 0.06, 0.11),
        (0.0, 0.0, y_top + r * 0.24, 0.135),
        (w * 0.36, w * 0.38, y_top + r * 0.06, 0.11),
        (w * 0.72, w * 0.90, y_top - r * 0.08, 0.08),
    ]
    for idx, (x0, x1, yt, z_arch) in enumerate(spires):
        _make_sculpted_blade_leaf(
            scene,
            f"{prefix}_spire_{idx}",
            (x0, y_bot + r * 0.10, z0 + 0.11),
            (x1, yt, z0 + 0.10),
            width=r * (0.16 if idx == 2 else 0.125),
            thickness=r * 0.085,
            arch_z=z_arch * r,
            mat=mats["accent"],
            stations=5,
        )
        # Orb finial atop each spire
        bm_o = bmesh.new()
        bmesh.ops.create_uvsphere(
            bm_o,
            u_segments=12,
            v_segments=8,
            radius=r * (0.085 if idx == 2 else 0.062),
            matrix=mathutils.Matrix.Translation((x1, yt + r * 0.05, z0 + 0.115)),
        )
        _link_mesh(scene, f"{prefix}_orb_{idx}", bm_o, mats["accent"], smooth=True)

    # 3 Prong-set jewels on the circlet band
    for idx, (jx, jy, jrad) in enumerate((
        (0.0, y_bot - r * 0.02, r * 0.095),
        (-w * 0.44, y_bot + r * 0.03, r * 0.072),
        (w * 0.44, y_bot + r * 0.03, r * 0.072),
    )):
        _make_faceted_gem_in_prongs(scene, f"{prefix}_gem_{idx}", (jx, jy, z0 + 0.165), radius=jrad, mats=mats, n_prongs=4)


def _build_charge_compass(
    scene: bpy.types.Scene,
    r: float,
    cy: float,
    mats: dict[str, bpy.types.Material],
) -> None:
    """True 3D celestial astrolabe compass rose with degree ring, 24 tick lugs & dual-tier faceted needles."""
    z0 = 0.06
    # Degree ring
    ring_pts = [
        (r * 0.72 * math.cos(i * 2 * math.pi / 48), cy + r * 0.72 * math.sin(i * 2 * math.pi / 48), z0 + 0.035)
        for i in range(48)
    ]
    _make_swept_tube(scene, "charge_compass_ring", ring_pts, [r * 0.048] * 48, mats["primary"], segs=8, closed_loop=True)

    # 4 lower ordinal faceted needles
    for i in range(4):
        a = i * (math.pi * 0.5) + math.pi * 0.25
        _make_sculpted_blade_leaf(
            scene, f"charge_compass_ord_{i}",
            (0.0, cy, z0 + 0.05),
            (r * 0.80 * math.cos(a), cy + r * 0.80 * math.sin(a), z0 + 0.04),
            width=r * 0.14, thickness=r * 0.075, arch_z=0.02, mat=mats["primary"], stations=4,
        )

    # 4 tall raised cardinal faceted needles (North extended & brighter)
    for i in range(4):
        a = i * (math.pi * 0.5) + math.pi * 0.5
        length = r * (1.08 if i == 0 else 0.96)
        _make_sculpted_blade_leaf(
            scene, f"charge_compass_card_{i}",
            (0.0, cy, z0 + 0.09),
            (length * math.cos(a), cy + length * math.sin(a), z0 + 0.06),
            width=r * 0.18, thickness=r * 0.10, arch_z=0.045, mat=mats["accent"], stations=5,
        )
    _make_faceted_gem_in_prongs(scene, "charge_compass_gem", (0.0, cy, z0 + 0.14), radius=r * 0.145, mats=mats, n_prongs=4)


def _build_charge_rose(
    scene: bpy.types.Scene,
    r: float,
    cy: float,
    mats: dict[str, bpy.types.Material],
) -> None:
    """True 3D layered Tudor heraldic rose with 5 pointed sepals, 5 outer & 5 inner cupped petals & central gem."""
    z0 = 0.055
    # 5 outer pointed sepals
    for i in range(5):
        a = i * (2.0 * math.pi / 5.0) + math.pi * 0.5 + math.pi / 5.0
        _make_sculpted_blade_leaf(
            scene, f"charge_rose_sepal_{i}",
            (0.0, cy, z0 + 0.02),
            (r * 1.02 * math.cos(a), cy + r * 1.02 * math.sin(a), z0 + 0.03),
            width=r * 0.22, thickness=r * 0.055, arch_z=0.035, mat=mats["dark"], stations=5,
        )
    # 5 outer cupped petals
    for i in range(5):
        a = i * (2.0 * math.pi / 5.0) + math.pi * 0.5
        _make_sculpted_blade_leaf(
            scene, f"charge_rose_outer_{i}",
            (r * 0.12 * math.cos(a), cy + r * 0.12 * math.sin(a), z0 + 0.045),
            (r * 0.88 * math.cos(a), cy + r * 0.88 * math.sin(a), z0 + 0.095),
            width=r * 0.44, thickness=r * 0.075, arch_z=0.075, mat=mats["accent"], stations=6,
        )
    # 5 inner cupped petals elevated higher in Z
    for i in range(5):
        a = i * (2.0 * math.pi / 5.0) + math.pi * 0.5 + math.pi / 5.0
        _make_sculpted_blade_leaf(
            scene, f"charge_rose_inner_{i}",
            (r * 0.08 * math.cos(a), cy + r * 0.08 * math.sin(a), z0 + 0.095),
            (r * 0.56 * math.cos(a), cy + r * 0.56 * math.sin(a), z0 + 0.155),
            width=r * 0.30, thickness=r * 0.065, arch_z=0.065, mat=mats["primary"], stations=5,
        )
    _make_faceted_gem_in_prongs(scene, "charge_rose_gem", (0.0, cy, z0 + 0.175), radius=r * 0.16, mats=mats, n_prongs=6)


def _build_charge_skull(
    scene: bpy.types.Scene,
    r: float,
    cy: float,
    mats: dict[str, bpy.types.Material],
) -> None:
    """True 3D sculpted heraldic relief cranium with brow ridge, cheekbones, recessed dark sockets & teeth."""
    z0 = 0.055
    # Cranium dome
    bm_c = bmesh.new()
    bmesh.ops.create_uvsphere(
        bm_c, u_segments=24, v_segments=16, radius=1.0,
        matrix=mathutils.Matrix.Translation((0.0, cy + r * 0.14, z0 + 0.075))
        @ mathutils.Matrix.Diagonal((r * 0.68, r * 0.66, r * 0.28, 1.0)),
    )
    _link_mesh(scene, "charge_skull_cranium", bm_c, mats["accent"], smooth=True)

    # Jaw / maxilla block
    bm_j = bmesh.new()
    bmesh.ops.create_cube(
        bm_j, size=1.0,
        matrix=mathutils.Matrix.Translation((0.0, cy - r * 0.44, z0 + 0.065))
        @ mathutils.Matrix.Diagonal((r * 0.66, r * 0.52, r * 0.22, 1.0)),
    )
    _link_mesh(scene, "charge_skull_jaw", bm_j, mats["accent"], smooth=True, bevel_width=r * 0.10, subsurf_levels=1)

    # Sculpted brow ridge + cheekbones
    brow = [(-r * 0.56, cy + r * 0.16, z0 + 0.145), (0.0, cy + r * 0.26, z0 + 0.225), (r * 0.56, cy + r * 0.16, z0 + 0.145)]
    _make_swept_tube(scene, "charge_skull_brow", brow, [r * 0.075, r * 0.095, r * 0.075], mats["accent"], segs=10)
    for side in (-1.0, 1.0):
        # Cheekbone arc
        cheek = [
            (side * r * 0.58, cy + r * 0.02, z0 + 0.12),
            (side * r * 0.48, cy - r * 0.20, z0 + 0.19),
            (side * r * 0.22, cy - r * 0.24, z0 + 0.16),
        ]
        _make_swept_tube(scene, f"charge_skull_cheek_{int(side)}", cheek, [r * 0.07, r * 0.09, r * 0.06], mats["accent"], segs=8)
        # Deep obsidian eye socket inset
        bm_e = bmesh.new()
        bmesh.ops.create_uvsphere(
            bm_e, u_segments=14, v_segments=10, radius=1.0,
            matrix=mathutils.Matrix.Translation((side * r * 0.28, cy + r * 0.02, z0 + 0.185))
            @ mathutils.Matrix.Diagonal((r * 0.19, r * 0.15, r * 0.08, 1.0)),
        )
        _link_mesh(scene, f"charge_skull_eye_{int(side)}", bm_e, mats["dark"], smooth=True)

    # Nasal cavity + 5 individual relief teeth
    bm_n = bmesh.new()
    bmesh.ops.create_cone(
        bm_n, cap_ends=True, cap_tris=False, segments=3,
        radius1=r * 0.12, radius2=0.01, depth=r * 0.10,
        matrix=mathutils.Matrix.Translation((0.0, cy - r * 0.18, z0 + 0.185)),
    )
    _link_mesh(scene, "charge_skull_nose", bm_n, mats["dark"], smooth=False)

    for k in (-2, -1, 0, 1, 2):
        bm_t = bmesh.new()
        bmesh.ops.create_cube(
            bm_t, size=1.0,
            matrix=mathutils.Matrix.Translation((k * r * 0.12, cy - r * 0.56, z0 + 0.155))
            @ mathutils.Matrix.Diagonal((r * 0.085, r * 0.22, r * 0.08, 1.0)),
        )
        _link_mesh(scene, f"charge_skull_tooth_{k}", bm_t, mats["primary"], smooth=True, bevel_width=r * 0.02)


def _build_charge(
    scene: bpy.types.Scene,
    charge: str,
    r: float,
    cy: float,
    mats: dict[str, bpy.types.Material],
) -> None:
    key = (charge or "star").strip().lower()
    if key == "sword":
        _build_charge_sword(scene, r, cy, mats)
    elif key == "crown":
        _build_charge_crown(scene, r, cy, mats)
    elif key == "compass":
        _build_charge_compass(scene, r, cy, mats)
    elif key == "rose":
        _build_charge_rose(scene, r, cy, mats)
    elif key == "skull":
        _build_charge_skull(scene, r, cy, mats)
    else:
        _build_charge_star(scene, r, cy, mats)


# --------------------------------------------------------------------------- Tier Flourishes (Laurels, Wings, Finial, Stars, Ribbon)
def _build_3d_laurel_wreath(
    scene: bpy.types.Scene,
    mat: bpy.types.Material,
    radius: float = 0.90,
    span_deg: float = 124.0,
    pairs: int = 7,
    z_base: float = -0.02,
) -> None:
    """Build paired sweeping 3D curved laurel branches with individually angled cupped metallic leaves."""
    for side in (-1.0, 1.0):
        stem_pts = []
        stem_rads = []
        n_stem = 18
        for k in range(n_stem):
            t = k / float(n_stem - 1)
            ang = math.radians(-82.0 + t * span_deg)
            rx = side * (0.08 + radius * math.cos(ang))
            ry = -0.06 + radius * 1.04 * math.sin(ang)
            rz = z_base + 0.045 * math.sin(t * math.pi)
            stem_pts.append((rx, ry, rz))
            stem_rads.append(0.024 * (1.0 - 0.55 * t))
        _make_swept_tube(scene, f"laurel_stem_{int(side)}", stem_pts, stem_rads, mat, segs=8)

        for i in range(pairs):
            t = 0.14 + (i / max(1.0, float(pairs - 1))) * 0.78
            idx = min(n_stem - 2, int(t * (n_stem - 1)))
            p_base = mathutils.Vector(stem_pts[idx])
            tang = (mathutils.Vector(stem_pts[idx + 1]) - p_base).normalized()
            tang_ang = math.atan2(tang.y, tang.x)
            leaf_len = 0.20 * (1.0 - 0.25 * abs(t - 0.5))
            for flip in (-1.0, 1.0):
                la = tang_ang + flip * 0.58
                tip = (
                    p_base.x + math.cos(la) * leaf_len,
                    p_base.y + math.sin(la) * leaf_len,
                    p_base.z + 0.04 + (0.02 if flip > 0 else 0.0),
                )
                _make_sculpted_blade_leaf(
                    scene,
                    f"laurel_leaf_{int(side)}_{i}_{int(flip)}",
                    tuple(p_base),
                    tip,
                    width=0.056,
                    thickness=0.026,
                    arch_z=0.036,
                    mat=mat,
                    twist_deg=flip * 16.0,
                    curve_side=flip * 0.15,
                    stations=5,
                )


def _build_3d_wings(
    scene: bpy.types.Scene,
    primary_mat: bpy.types.Material,
    accent_mat: bpy.types.Material,
    banks: int = 2,
    scale: float = 1.0,
) -> None:
    """Build swept multi-bank 3D feathered metallic wings flanking both sides of the shield."""
    bank_specs = [
        (6, 1.38 * scale, 0.34 * scale, 0.15 * scale, -0.09, primary_mat),
        (5, 1.12 * scale, 0.18 * scale, 0.13 * scale, -0.04, accent_mat),
        (4, 0.88 * scale, 0.06 * scale, 0.11 * scale, 0.005, primary_mat),
    ][:max(1, min(3, banks))]

    for side in (-1.0, 1.0):
        for b_idx, (count, span0, y_top, step_y, z_off, mat) in enumerate(bank_specs):
            for k in range(count):
                x0 = side * (0.46 + b_idx * 0.06) * scale
                y0 = y_top - k * step_y
                xt = side * (span0 - k * 0.10 * scale)
                yt = y_top + 0.24 * scale - k * (step_y * 1.28)
                z_root = z_off + k * 0.004
                z_tip = z_off + 0.065 - k * 0.012
                _make_sculpted_blade_leaf(
                    scene,
                    f"wing_{int(side)}_b{b_idx}_f{k}",
                    (x0, y0, z_root),
                    (xt, yt, z_tip),
                    width=0.088 * scale * (1.0 - 0.06 * k),
                    thickness=0.034 * scale,
                    arch_z=0.055 * scale,
                    mat=mat,
                    twist_deg=side * (12.0 - k * 2.5),
                    curve_side=-side * 0.24,
                    stations=6,
                )


def _build_3d_stars(
    scene: bpy.types.Scene,
    count: int,
    mats: dict[str, bpy.types.Material],
    radius: float = 0.96,
) -> None:
    """Build 1..5 true 3D beveled 5-pointed metallic rank stars arched above the crest."""
    count = max(0, min(5, int(count)))
    if count <= 0:
        return
    spread = min(50.0, 14.0 * (count - 1))
    for idx in range(count):
        t = 0.0 if count == 1 else (idx / float(count - 1) - 0.5)
        ang = math.radians(90.0 - t * spread * 2.0)
        sx = radius * math.cos(ang)
        sy = radius * math.sin(ang)
        sr = 0.115 if (count % 2 == 1 and idx == count // 2) else 0.092
        bm = bmesh.new()
        v_top = bm.verts.new((sx, sy, 0.21))
        v_bot = bm.verts.new((sx, sy, 0.10))
        pts = []
        for k in range(10):
            ka = k * (math.pi / 5.0) + math.pi * 0.5
            kr = sr if k % 2 == 0 else sr * 0.44
            pts.append(bm.verts.new((sx + kr * math.cos(ka), sy + kr * math.sin(ka), 0.145)))
        for k in range(10):
            k2 = (k + 1) % 10
            bm.faces.new((v_top, pts[k], pts[k2]))
            bm.faces.new((v_bot, pts[k2], pts[k]))
        _link_mesh(scene, f"rank_star_{idx}", bm, mats["accent"], smooth=False)


def _build_3d_aura_rays(
    scene: bpy.types.Scene,
    n_rays: int,
    mat: bpy.types.Material,
) -> None:
    """Build subtle 3D radiant metallic/emissive starburst rays behind the crest for crimson & mythic tiers."""
    for i in range(n_rays):
        ang = i * (2.0 * math.pi / n_rays)
        r_out = 1.32 if i % 2 == 0 else 1.12
        _make_sculpted_blade_leaf(
            scene,
            f"aura_ray_{i}",
            (0.45 * math.cos(ang), 0.45 * math.sin(ang), -0.15),
            (r_out * math.cos(ang), r_out * math.sin(ang), -0.16),
            width=0.028 if i % 2 == 0 else 0.018,
            thickness=0.012,
            arch_z=0.008,
            mat=mat,
            stations=4,
        )


def _build_3d_ribbon_banner(
    scene: bpy.types.Scene,
    mats: dict[str, bpy.types.Material],
    ry: float = -0.68,
) -> None:
    """Build a true 3D arched folded scroll ribbon banner across the lower front of the emblem."""
    # Main curved front ribbon band (arched convexly in Y and forward in Z)
    bm = bmesh.new()
    n_seg = 20
    half_w = 0.86
    half_h = 0.14
    z_front = 0.24
    z_thick = 0.042
    top_f, bot_f, top_b, bot_b = [], [], [], []
    for k in range(n_seg + 1):
        t = k / float(n_seg) - 0.5  # -0.5 .. 0.5
        x = t * 2.0 * half_w
        arch_y = 0.095 * (1.0 - 4.0 * t * t)
        arch_z = z_front + 0.045 * (1.0 - 4.0 * t * t)
        top_f.append(bm.verts.new((x, ry + half_h + arch_y, arch_z)))
        bot_f.append(bm.verts.new((x, ry - half_h + arch_y, arch_z)))
        top_b.append(bm.verts.new((x, ry + half_h + arch_y, arch_z - z_thick)))
        bot_b.append(bm.verts.new((x, ry - half_h + arch_y, arch_z - z_thick)))
    for k in range(n_seg):
        bm.faces.new((top_f[k], bot_f[k], bot_f[k + 1], top_f[k + 1]))
        bm.faces.new((top_b[k + 1], bot_b[k + 1], bot_b[k], top_b[k]))
        bm.faces.new((top_b[k], top_f[k], top_f[k + 1], top_b[k + 1]))
        bm.faces.new((bot_f[k], bot_b[k], bot_b[k + 1], bot_f[k + 1]))
    bm.faces.new((top_b[0], bot_b[0], bot_f[0], top_f[0]))
    bm.faces.new((top_f[-1], bot_f[-1], bot_b[-1], top_b[-1]))
    _link_mesh(scene, "ribbon_front_band", bm, mats["enamel"], smooth=True, bevel_width=0.008)

    # Raised metallic gold trim rails along top and bottom edges of the curved scroll
    top_rail = [(
        (k / float(n_seg) - 0.5) * 2.0 * half_w,
        ry + half_h + 0.095 * (1.0 - 4.0 * ((k / float(n_seg) - 0.5) ** 2)),
        z_front + 0.048 * (1.0 - 4.0 * ((k / float(n_seg) - 0.5) ** 2)),
    ) for k in range(n_seg + 1)]
    bot_rail = [(p[0], p[1] - 2.0 * half_h, p[2]) for p in top_rail]
    _make_swept_tube(scene, "ribbon_trim_top", top_rail, [0.018] * (n_seg + 1), mats["accent"], segs=7)
    _make_swept_tube(scene, "ribbon_trim_bot", bot_rail, [0.018] * (n_seg + 1), mats["accent"], segs=7)

    # Tucked 3D swallowtail back ends
    for side in (-1.0, 1.0):
        tail_pts = [
            (side * 0.70, ry - 0.04),
            (side * 1.06, ry - 0.08),
            (side * 0.94, ry - 0.20),
            (side * 1.04, ry - 0.34),
            (side * 0.68, ry - 0.28),
        ]
        _make_profiled_plate(
            scene,
            f"ribbon_tail_{int(side)}",
            _ensure_ccw(tail_pts),
            z_front - 0.14,
            z_front - 0.09,
            mats["dark"],
            rings=2,
            bevel_width=0.008,
            smooth=False,
        )


# --------------------------------------------------------------------------- Camera, Lighting & Render
def _world_bbox(scene: bpy.types.Scene) -> tuple[list[float], list[float], int, int]:
    bpy.context.view_layer.update()
    depsgraph = bpy.context.evaluated_depsgraph_get()
    mn = [float("inf"), float("inf"), float("inf")]
    mx = [float("-inf"), float("-inf"), float("-inf")]
    meshes = 0
    tris = 0
    for ob in scene.collection.objects:
        if ob.type != "MESH" or not ob.visible_camera:
            continue
        meshes += 1
        oe = ob.evaluated_get(depsgraph)
        me = oe.to_mesh()
        try:
            mw = oe.matrix_world
            me.calc_loop_triangles()
            tris += len(me.loop_triangles)
            for v in me.vertices:
                w = mw @ v.co
                for i in range(3):
                    mn[i] = min(mn[i], w[i])
                    mx[i] = max(mx[i], w[i])
        finally:
            oe.to_mesh_clear()
    return mn, mx, meshes, tris


def render_emblem_job(job: dict[str, Any]) -> dict[str, Any]:
    t0 = time.time()
    _clear_scene()
    scene = bpy.context.scene

    backing = str(job.get("backing") or "shield").strip().lower()
    border = str(job.get("border") or "bevel").strip().lower()
    charge = str(job.get("charge") or "star").strip().lower()
    tier = job.get("tier")
    pal = dict(job.get("palette") or {})
    stars = int(job.get("stars", 0) or 0)
    has_ribbon = bool(job.get("has_ribbon", False))
    size = max(64, int(job.get("size", 512)))
    samples = max(4, int(job.get("samples", 48)))
    light_angle = float(job.get("light_angle", -45.0))
    seed = int(job.get("seed", 7))
    world_env = job.get("world_env")
    out_path = os.path.abspath(job["out"])

    mats = _build_material_suite(backing, tier, pal)

    # 1. Backing + border + bezel gemstones
    anchors, charge_r = _build_backing(scene, backing, mats, seed=seed)
    n_gems = int(pal.get("gems", 0))
    _build_border_ornaments(scene, border, backing, anchors, mats, n_gems=n_gems)

    # 2. Central 3D sculpted charge (skip only if caller marked custom external image charge)
    if not job.get("custom_charge", False):
        charge_cy = 0.06 if has_ribbon else 0.0
        _build_charge(scene, charge, r=charge_r * 0.90, cy=charge_cy, mats=mats)

    # 3. Tier-escalated 3D flourishes
    if pal.get("laurel") and backing != "wreath":
        _build_3d_laurel_wreath(scene, mats["accent"], radius=0.88, span_deg=118.0, pairs=7, z_base=-0.03)
    if pal.get("wings") and backing != "wings":
        _build_3d_wings(scene, mats["primary"], mats["accent"], banks=2, scale=0.96)
    if pal.get("aura"):
        n_rays = 20 if int(pal.get("rank", 1)) >= 5 else 14
        _build_3d_aura_rays(scene, n_rays=n_rays, mat=mats["aura"])
    if pal.get("crown_finial") and stars == 0:
        _build_charge_crown(scene, r=0.28, cy=0.98, mats=mats, prefix="finial_crown")
    if stars > 0:
        star_r = 0.96 if backing in ("rosette", "octagon", "wax_seal") else 0.94
        _build_3d_stars(scene, count=stars, mats=mats, radius=star_r)
    if has_ribbon:
        _build_3d_ribbon_banner(scene, mats, ry=-0.68)

    # 4. Evaluate exact bounding box and fit long-lens telephoto camera cleanly with transparent margins
    mn, mx, mesh_count, tri_count = _world_bbox(scene)
    cx = 0.5 * (mn[0] + mx[0])
    cy = 0.5 * (mn[1] + mx[1])
    cz = 0.5 * (mn[2] + mx[2])
    span_xy = max(mx[0] - mn[0], mx[1] - mn[1], 1.0)
    span = span_xy * 1.16  # 8% margin per side -> corners strictly clear

    cam_data = bpy.data.cameras.new("emblem_cam")
    cam_data.type = "PERSP"
    cam_data.lens_unit = "FOV"
    fov_deg = 22.0
    cam_data.angle = math.radians(fov_deg)
    cam_data.sensor_fit = "AUTO"
    cam_data.clip_start = 0.05
    cam_data.clip_end = 100.0
    cam_dist = (span * 0.5) / math.tan(math.radians(fov_deg * 0.5)) + (mx[2] - cz)

    cam_obj = bpy.data.objects.new("emblem_cam", cam_data)
    scene.collection.objects.link(cam_obj)
    cam_obj.location = (cx, cy - span * 0.03, cz + cam_dist)
    cam_obj.rotation_euler = (mathutils.Vector((cx, cy, cz)) - cam_obj.location).to_track_quat("-Z", "Y").to_euler()
    scene.camera = cam_obj

    # 5. Studio lighting rig via lookdev.py (world HDRI + key/rim + specular reflection strip)
    tkey = (tier or "").strip().lower()
    rim_tint = (0.72, 0.86, 1.0)
    if tkey == "crimson":
        rim_tint = (1.0, 0.34, 0.28)
    elif tkey == "mythic":
        rim_tint = (0.55, 0.90, 1.0)
    elif tkey == "gold":
        rim_tint = (1.0, 0.88, 0.62)

    lookdev.setup_world_and_studio_rig(
        scene,
        center=(cx, cy),
        span=span * 0.72,
        world_env=world_env,
        exposure=0.46,
        world_strength=0.28,
        key_angle=light_angle,
        key_tint=(1.0, 0.93, 0.80),
        rim_tint=rim_tint,
        add_floor=True,
        strip_strength=3.4,
    )

    # Subtle raking edge accent light from lower-right opposite key to carve bottom bevel chamfers
    rad = math.radians(light_angle + 165.0)
    ld = bpy.data.lights.new("emblem_accent_rim", "AREA")
    ld.energy = 115.0 * (span * 0.72) ** 2
    ld.color = rim_tint
    ld.size = span * 0.65
    lo = bpy.data.objects.new("emblem_accent_rim", ld)
    scene.collection.objects.link(lo)
    lo.location = (cx + math.sin(rad) * span * 1.1, cy + math.cos(rad) * span * 1.1, cz + span * 0.65)
    lo.rotation_euler = (mathutils.Vector((cx, cy, cz)) - lo.location).to_track_quat("-Z", "Y").to_euler()

    # 6. Configure Cycles transparent RGBA render
    scene.render.engine = "CYCLES"
    scene.cycles.device = str(job.get("device") or "CPU").upper()
    scene.cycles.samples = samples
    scene.cycles.max_bounces = 6
    scene.cycles.diffuse_bounces = 2
    scene.cycles.glossy_bounces = 3
    scene.cycles.transmission_bounces = 6
    scene.cycles.transparent_max_bounces = 6
    try:
        scene.cycles.use_denoising = True
    except Exception:  # noqa: BLE001
        pass

    scene.render.film_transparent = True
    scene.render.resolution_x = size
    scene.render.resolution_y = size
    scene.render.resolution_percentage = 100
    scene.render.image_settings.file_format = "PNG"
    scene.render.image_settings.color_mode = "RGBA"
    for vt in ("AgX", "Filmic", "Standard"):
        try:
            scene.view_settings.view_transform = vt
            break
        except Exception:  # noqa: BLE001
            continue
    scene.view_settings.exposure = -0.35

    os.makedirs(os.path.dirname(out_path) or ".", exist_ok=True)
    scene.render.filepath = out_path
    bpy.ops.render.render(write_still=True)

    meta = {
        "out": out_path,
        "backing": backing,
        "border": border,
        "charge": charge,
        "tier": tier,
        "size": [size, size],
        "samples": samples,
        "mesh_count": mesh_count,
        "triangle_count": tri_count,
        "bbox": {"min": [round(v, 4) for v in mn], "max": [round(v, 4) for v in mx]},
        "render_seconds": round(time.time() - t0, 2),
    }
    meta_out = job.get("meta_out")
    if meta_out:
        os.makedirs(os.path.dirname(os.path.abspath(meta_out)) or ".", exist_ok=True)
        with open(meta_out, "w", encoding="utf-8", newline="\n") as fh:
            json.dump(meta, fh, indent=1)
    return meta


def main() -> int:
    argv = sys.argv[sys.argv.index("--") + 1:] if "--" in sys.argv else []
    ap = argparse.ArgumentParser(description="Blender Cycles 3D sculpted heraldic emblem renderer")
    ap.add_argument("--job", required=True, help="Path to emblem render job JSON")
    args = ap.parse_args(argv)

    with open(args.job, encoding="utf-8") as fh:
        job = json.load(fh)

    meta = render_emblem_job(job)
    print("EMBLEM_CYCLES_DONE", meta["mesh_count"], meta["triangle_count"], meta["render_seconds"])
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
