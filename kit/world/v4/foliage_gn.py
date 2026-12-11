"""foliage_gn.py -- Botanical branching street trees with recessed granite/iron tree pits,
organic curved multi-tier branching & root flare, V-folded sunlit canopies, creeping vine wall ivy,
and sparse curb-joint weeds & fallen leaves for Parallax World v4 (Blender-native).

Key realism features:
  - Recessed urban tree pit built into `build_botanical_tree(..., add_tree_pit=True)`:
    beveled segmented granite square curb coping, dark organic mulch/soil mound with scattered chips,
    and optional radial slotted cast-iron tree grate ring framing flared buttress roots.
  - Smooth parallel-transport Catmull-Rom spline branching: flared root collar + gripping buttress roots ->
    curved trunk -> primary spreading boughs -> secondary branches -> fine dark terminal twigs,
    all smooth-shaded with arc-length-accurate bark UVs and weathered dark urban bark shader.
  - Volumetric 3D V-folded arched botanical sprig clusters (not flat planes!) with multi-scale variation
    (0.7x-1.35x), airy outer crown silhouette, and sunlit translucent/vein-bumped foliage shader.
  - Wall-clinging creeping ivy with sinuous woody vine runners + mortar-hugging offshoots anchoring
    every leaf sprig directly to a stem (zero floating detached leaf discs!).
  - Optional `scatter_curb_weeds_and_leaves(...)` helper for sparse gutter fallen leaves & curb-joint tufts.
"""

from __future__ import annotations

import math
import os
import random
from typing import Any

HERE = os.path.dirname(os.path.abspath(__file__))
WORLD_DIR = os.path.dirname(HERE)
for _p in (HERE, WORLD_DIR):
    if _p not in os.sys.path:
        os.sys.path.insert(0, _p)
import arch_pbr  # noqa: E402


# ------------------------------------------------------------------ Pure Math & Spline Helpers
def _catmull_rom_point(p0, p1, p2, p3, t: float):
    """Evaluate uniform Catmull-Rom spline segment between p1 and p2 at parameter t in [0, 1]."""
    t2 = t * t
    t3 = t2 * t
    return 0.5 * (
        (2.0 * p1)
        + (-p0 + p2) * t
        + (2.0 * p0 - 5.0 * p1 + 4.0 * p2 - p3) * t2
        + (-p0 + 3.0 * p1 - 3.0 * p2 + p3) * t3
    )


def _sample_spline(ctrl_pts: list, steps_per_seg: int = 4) -> list:
    """Sample a smooth Catmull-Rom curve through 2+ Vector control points."""
    if len(ctrl_pts) < 2:
        return list(ctrl_pts)
    if len(ctrl_pts) == 2:
        p0, p1 = ctrl_pts
        return [p0.lerp(p1, i / max(1, steps_per_seg)) for i in range(steps_per_seg + 1)]
    ext = [ctrl_pts[0] + (ctrl_pts[0] - ctrl_pts[1])] + list(ctrl_pts) + [ctrl_pts[-1] + (ctrl_pts[-1] - ctrl_pts[-2])]
    out = []
    n_seg = len(ctrl_pts) - 1
    for i in range(n_seg):
        p0, p1, p2, p3 = ext[i], ext[i + 1], ext[i + 2], ext[i + 3]
        for s in range(steps_per_seg):
            out.append(_catmull_rom_point(p0, p1, p2, p3, s / steps_per_seg))
    out.append(ctrl_pts[-1].copy())
    return out


def _assign_box_uvs_faces(faces, uv_layer, tile: float = 4.0):
    """Assign clean tri-planar world-scale UVs to a list of BMesh faces."""
    inv = 1.0 / max(0.25, tile)
    for f in faces:
        n = f.normal
        ax, ay, az = abs(n.x), abs(n.y), abs(n.z)
        for lp in f.loops:
            co = lp.vert.co
            if az >= ax and az >= ay:
                lp[uv_layer].uv = (co.x * inv, co.y * inv)
            elif ax >= ay:
                lp[uv_layer].uv = (co.y * inv, co.z * inv)
            else:
                lp[uv_layer].uv = (co.x * inv, co.z * inv)


def _add_beveled_box(
    bm,
    uv_layer,
    x0: float,
    x1: float,
    y0: float,
    y1: float,
    z0: float,
    z1: float,
    bevel: float = 0.03,
    segments: int = 2,
    mat_index: int = 0,
    tile: float = 4.5,
):
    """Add a beveled axis-aligned box to `bm` with clean box UVs and material slot index."""
    import bmesh
    from mathutils import Matrix

    dx = max(1e-4, x1 - x0)
    dy = max(1e-4, y1 - y0)
    dz = max(1e-4, z1 - z0)
    cx, cy, cz = 0.5 * (x0 + x1), 0.5 * (y0 + y1), 0.5 * (z0 + z1)
    mat = Matrix.Translation((cx, cy, cz)) @ Matrix.Diagonal((dx, dy, dz, 1.0))
    res = bmesh.ops.create_cube(bm, size=1.0, matrix=mat)
    verts = res["verts"]
    edges = list({e for v in verts for e in v.link_edges})
    faces = list({f for v in verts for f in v.link_faces})
    # Build clean beveled box with crisp single chamfer (avoids displacement streak on multi-segment bevels)
    if bevel > 1e-4:
        b_amt = min(bevel, 0.30 * min(dx, dy, dz))
        bev = bmesh.ops.bevel(
            bm,
            geom=edges,
            offset=b_amt,
            segments=segments,
            profile=0.5,
            affect="EDGES",
            clamp_overlap=True,
        )
        faces = [f for f in (set(faces) | set(bev.get("faces", []))) if f.is_valid]
    for f in faces:
        f.material_index = mat_index
        f.smooth = False
    _assign_box_uvs_faces(faces, uv_layer, tile=tile)
    return faces


def _try_env_v4_material(mat_name: str, role: str, style_mode: str = "cinema_blender"):
    """Try reusing an existing Blender material or building a registered `env_materials` role."""
    import bpy

    if mat_name in bpy.data.materials:
        return bpy.data.materials[mat_name]
    try:
        import env_materials  # type: ignore

        if role in getattr(env_materials, "V4_TEXTURE_ROLES", {}):
            return env_materials.build_v4_material(mat_name, role, style_mode=style_mode)
    except Exception:
        pass
    return None


# ------------------------------------------------------------------ Botanical & Tree-Pit Materials
def build_bark_material(mat_name: str = "v4_tree_bark", style_mode: str = "cinema_blender"):
    """Weathered urban tree bark shader (2K Bark012/014 scan + rich dark tone + crevice AO + root dampness)."""
    import bpy

    if mat_name in bpy.data.materials:
        return bpy.data.materials[mat_name]
    maps = arch_pbr.resolve_scan_maps("Bark012") or arch_pbr.resolve_scan_maps("Bark014")
    mat = bpy.data.materials.new(mat_name)
    mat.use_nodes = True
    nt = mat.node_tree
    bsdf = next(n for n in nt.nodes if n.type == "BSDF_PRINCIPLED")
    tc = nt.nodes.new("ShaderNodeTexCoord")
    geo = nt.nodes.new("ShaderNodeNewGeometry")
    mp = nt.nodes.new("ShaderNodeMapping")
    mp.inputs["Scale"].default_value = (1.35, 1.35, 1.35)
    nt.links.new(tc.outputs["UV"], mp.inputs["Vector"])

    def _load(p, non_color):
        im = bpy.data.images.load(p, check_existing=True)
        try:
            im.colorspace_settings.name = "Non-Color" if non_color else "sRGB"
        except Exception:
            pass
        return im

    if maps.get("color"):
        t = nt.nodes.new("ShaderNodeTexImage")
        t.image = _load(maps["color"], False)
        nt.links.new(mp.outputs["Vector"], t.inputs["Vector"])
        col_out = t.outputs["Color"]
    else:
        rgb = nt.nodes.new("ShaderNodeRGB")
        rgb.outputs[0].default_value = (0.16, 0.12, 0.085, 1.0)
        col_out = rgb.outputs[0]

    # Deepen pale scan bark into rich weathered urban hardwood tone
    mix_tint = nt.nodes.new("ShaderNodeMix")
    mix_tint.data_type = "RGBA"
    mix_tint.blend_type = "MULTIPLY"
    mix_tint.inputs["Factor"].default_value = 1.0
    mix_tint.inputs[7].default_value = (0.56, 0.50, 0.44, 1.0) if style_mode != "stylized_aaa" else (0.64, 0.55, 0.46, 1.0)
    nt.links.new(col_out, mix_tint.inputs[6])
    col_out = mix_tint.outputs[2]

    # Subtle world-space bark mottling + mossy lichen undertone on lower trunk
    n_mac = nt.nodes.new("ShaderNodeTexNoise")
    n_mac.inputs["Scale"].default_value = 0.42
    n_mac.inputs["Detail"].default_value = 5.0
    n_mac.inputs["Roughness"].default_value = 0.65
    nt.links.new(geo.outputs["Position"], n_mac.inputs["Vector"])

    ramp_m = nt.nodes.new("ShaderNodeValToRGB")
    ramp_m.color_ramp.elements[0].position = 0.25
    ramp_m.color_ramp.elements[0].color = (0.66, 0.64, 0.58, 1.0)
    ramp_m.color_ramp.elements[1].position = 0.78
    ramp_m.color_ramp.elements[1].color = (1.08, 1.04, 0.98, 1.0)
    nt.links.new(n_mac.outputs["Fac"], ramp_m.inputs["Fac"])

    mix_m = nt.nodes.new("ShaderNodeMix")
    mix_m.data_type = "RGBA"
    mix_m.blend_type = "MULTIPLY"
    mix_m.inputs["Factor"].default_value = 0.36
    nt.links.new(col_out, mix_m.inputs[6])
    nt.links.new(ramp_m.outputs["Color"], mix_m.inputs[7])
    col_out = mix_m.outputs[2]

    # Root-collar ground dampness darkening along bottom 0.2..3.2 studs
    sep = nt.nodes.new("ShaderNodeSeparateXYZ")
    nt.links.new(geo.outputs["Position"], sep.inputs["Vector"])
    mr_z = nt.nodes.new("ShaderNodeMapRange")
    mr_z.clamp = True
    mr_z.inputs["From Min"].default_value = 0.3
    mr_z.inputs["From Max"].default_value = 3.6
    mr_z.inputs["To Min"].default_value = 0.42
    mr_z.inputs["To Max"].default_value = 0.0
    nt.links.new(sep.outputs["Z"], mr_z.inputs["Value"])

    mix_damp = nt.nodes.new("ShaderNodeMix")
    mix_damp.data_type = "RGBA"
    mix_damp.blend_type = "MULTIPLY"
    mix_damp.inputs[7].default_value = (0.44, 0.42, 0.36, 1.0)
    nt.links.new(mr_z.outputs["Result"], mix_damp.inputs["Factor"])
    nt.links.new(col_out, mix_damp.inputs[6])
    col_out = mix_damp.outputs[2]

    # Crevice AO darkening in branch crotches & root flutes
    ao = nt.nodes.new("ShaderNodeAmbientOcclusion")
    ao.samples = 8
    ao.inputs["Distance"].default_value = 1.9
    nt.links.new(col_out, ao.inputs["Color"])
    mix_ao = nt.nodes.new("ShaderNodeMix")
    mix_ao.data_type = "RGBA"
    mix_ao.blend_type = "MULTIPLY"
    mix_ao.inputs["Factor"].default_value = 0.46 if style_mode != "stylized_aaa" else 0.30
    nt.links.new(col_out, mix_ao.inputs[6])
    nt.links.new(ao.outputs["AO"], mix_ao.inputs[7])
    nt.links.new(mix_ao.outputs[2], bsdf.inputs["Base Color"])

    if maps.get("roughness"):
        tr = nt.nodes.new("ShaderNodeTexImage")
        tr.image = _load(maps["roughness"], True)
        nt.links.new(mp.outputs["Vector"], tr.inputs["Vector"])
        nt.links.new(tr.outputs["Color"], bsdf.inputs["Roughness"])
    else:
        bsdf.inputs["Roughness"].default_value = 0.88

    # High-relief bark normal + subtle procedural vertical fissure micro-bump
    n_fiss = nt.nodes.new("ShaderNodeTexNoise")
    n_fiss.inputs["Scale"].default_value = 4.5
    n_fiss.inputs["Detail"].default_value = 6.0
    n_fiss.inputs["Roughness"].default_value = 0.72
    nt.links.new(mp.outputs["Vector"], n_fiss.inputs["Vector"])

    bump = nt.nodes.new("ShaderNodeBump")
    bump.inputs["Strength"].default_value = 0.24 if style_mode != "stylized_aaa" else 0.12
    bump.inputs["Distance"].default_value = 0.04
    nt.links.new(n_fiss.outputs["Fac"], bump.inputs["Height"])

    if maps.get("normal"):
        tn = nt.nodes.new("ShaderNodeTexImage")
        tn.image = _load(maps["normal"], True)
        nt.links.new(mp.outputs["Vector"], tn.inputs["Vector"])
        nm = nt.nodes.new("ShaderNodeNormalMap")
        nm.inputs["Strength"].default_value = 1.45 if style_mode != "stylized_aaa" else 0.60
        nt.links.new(tn.outputs["Color"], nm.inputs["Color"])
        nt.links.new(nm.outputs["Normal"], bump.inputs["Normal"])

    nt.links.new(bump.outputs["Normal"], bsdf.inputs["Normal"])
    return mat


def build_leaf_material(leaf_image_path: str, mat_name: str = "v4_botanical_leaves", style_mode: str = "cinema_blender"):
    """Build translucent alpha-cutout sunlit foliage shader (delegating to `env_materials.build_botanical_leaf_material`
    when available, with full local multi-scale translucent/vein-bumped fallback)."""
    import bpy

    if mat_name in bpy.data.materials:
        return bpy.data.materials[mat_name]
    try:
        import env_materials  # type: ignore

        builder = getattr(env_materials, "build_botanical_leaf_material", None)
        if callable(builder):
            return builder(leaf_image_path, mat_name=mat_name, style_mode=style_mode)
    except Exception:
        pass

    mat = bpy.data.materials.new(mat_name)
    mat.use_nodes = True
    nt = mat.node_tree
    nt.nodes.clear()
    out = nt.nodes.new("ShaderNodeOutputMaterial")
    tex = nt.nodes.new("ShaderNodeTexImage")
    tex.image = bpy.data.images.load(leaf_image_path, check_existing=True)

    # Dual-scale world-space noise: macro crown sun/shade zones + fine per-sprig cluster variation
    geo = nt.nodes.new("ShaderNodeNewGeometry")
    n_mac = nt.nodes.new("ShaderNodeTexNoise")
    n_mac.inputs["Scale"].default_value = 0.16
    n_mac.inputs["Detail"].default_value = 3.0
    nt.links.new(geo.outputs["Position"], n_mac.inputs["Vector"])

    n_sprig = nt.nodes.new("ShaderNodeTexNoise")
    n_sprig.inputs["Scale"].default_value = 0.85
    n_sprig.inputs["Detail"].default_value = 2.0
    nt.links.new(geo.outputs["Position"], n_sprig.inputs["Vector"])

    mix_var = nt.nodes.new("ShaderNodeMix")
    mix_var.data_type = "FLOAT"
    mix_var.inputs["Factor"].default_value = 0.42
    nt.links.new(n_mac.outputs["Fac"], mix_var.inputs["A"])
    nt.links.new(n_sprig.outputs["Fac"], mix_var.inputs["B"])

    # Hue shift: warm sunlit yellow-green tips (0.455) to deep emerald shade (0.535)
    mr_h = nt.nodes.new("ShaderNodeMapRange")
    mr_h.clamp = True
    mr_h.inputs["From Min"].default_value = 0.22
    mr_h.inputs["From Max"].default_value = 0.78
    mr_h.inputs["To Min"].default_value = 0.455 if style_mode != "stylized_aaa" else 0.435
    mr_h.inputs["To Max"].default_value = 0.535
    nt.links.new(mix_var.outputs["Result"], mr_h.inputs["Value"])

    # Value shift: rich depth between shaded inner leaves and bright outer sun-kissed leaves
    mr_v = nt.nodes.new("ShaderNodeMapRange")
    mr_v.clamp = True
    mr_v.inputs["From Min"].default_value = 0.20
    mr_v.inputs["From Max"].default_value = 0.82
    mr_v.inputs["To Min"].default_value = 0.74
    mr_v.inputs["To Max"].default_value = 1.08
    nt.links.new(n_sprig.outputs["Fac"], mr_v.inputs["Value"])

    hsv = nt.nodes.new("ShaderNodeHueSaturation")
    hsv.inputs["Saturation"].default_value = 1.06 if style_mode != "stylized_aaa" else 1.24
    nt.links.new(mr_h.outputs["Result"], hsv.inputs["Hue"])
    nt.links.new(mr_v.outputs["Result"], hsv.inputs["Value"])
    nt.links.new(tex.outputs["Color"], hsv.inputs["Color"])

    # Subtle vein micro-bump derived from leaf texture luminance
    bump = nt.nodes.new("ShaderNodeBump")
    bump.inputs["Strength"].default_value = 0.16 if style_mode != "stylized_aaa" else 0.08
    bump.inputs["Distance"].default_value = 0.02
    nt.links.new(tex.outputs["Color"], bump.inputs["Height"])

    bsdf = nt.nodes.new("ShaderNodeBsdfPrincipled")
    bsdf.inputs["Roughness"].default_value = 0.42
    if "Specular IOR Level" in bsdf.inputs:
        bsdf.inputs["Specular IOR Level"].default_value = 0.48
    if "Coat Weight" in bsdf.inputs and style_mode != "stylized_aaa":
        bsdf.inputs["Coat Weight"].default_value = 0.10
        if "Coat Roughness" in bsdf.inputs:
            bsdf.inputs["Coat Roughness"].default_value = 0.34
    nt.links.new(hsv.outputs["Color"], bsdf.inputs["Base Color"])
    nt.links.new(bump.outputs["Normal"], bsdf.inputs["Normal"])

    # Warm backlit sunlight glow through translucent leaf tissue
    hsv_tl = nt.nodes.new("ShaderNodeHueSaturation")
    hsv_tl.inputs["Hue"].default_value = 0.475
    hsv_tl.inputs["Saturation"].default_value = 1.18
    hsv_tl.inputs["Value"].default_value = 1.22
    nt.links.new(hsv.outputs["Color"], hsv_tl.inputs["Color"])

    transl = nt.nodes.new("ShaderNodeBsdfTranslucent")
    nt.links.new(hsv_tl.outputs["Color"], transl.inputs["Color"])
    nt.links.new(bump.outputs["Normal"], transl.inputs["Normal"])

    mix_tl = nt.nodes.new("ShaderNodeMixShader")
    mix_tl.inputs["Fac"].default_value = 0.36
    nt.links.new(bsdf.outputs["BSDF"], mix_tl.inputs[1])
    nt.links.new(transl.outputs["BSDF"], mix_tl.inputs[2])

    transp = nt.nodes.new("ShaderNodeBsdfTransparent")
    mix_a = nt.nodes.new("ShaderNodeMixShader")
    nt.links.new(tex.outputs["Alpha"], mix_a.inputs["Fac"])
    nt.links.new(transp.outputs["BSDF"], mix_a.inputs[1])
    nt.links.new(mix_tl.outputs["Shader"], mix_a.inputs[2])
    nt.links.new(mix_a.outputs["Shader"], out.inputs["Surface"])
    return mat


def build_tree_pit_curb_material(mat_name: str = "v4_granite_curb", style_mode: str = "cinema_blender"):
    """Reuse scene granite curb material or build a weathered granite stone tree-pit coping material."""
    import bpy

    existing = _try_env_v4_material(mat_name, "granite_curb", style_mode=style_mode)
    if existing is not None:
        return existing
    if mat_name in bpy.data.materials:
        return bpy.data.materials[mat_name]
    mat = bpy.data.materials.new(mat_name)
    mat.use_nodes = True
    nt = mat.node_tree
    bsdf = next(n for n in nt.nodes if n.type == "BSDF_PRINCIPLED")
    geo = nt.nodes.new("ShaderNodeNewGeometry")
    n = nt.nodes.new("ShaderNodeTexNoise")
    n.inputs["Scale"].default_value = 6.5
    n.inputs["Detail"].default_value = 8.0
    n.inputs["Roughness"].default_value = 0.68
    nt.links.new(geo.outputs["Position"], n.inputs["Vector"])
    ramp = nt.nodes.new("ShaderNodeValToRGB")
    ramp.color_ramp.elements[0].position = 0.25
    ramp.color_ramp.elements[0].color = (0.28, 0.27, 0.25, 1.0)
    ramp.color_ramp.elements[1].position = 0.78
    ramp.color_ramp.elements[1].color = (0.50, 0.48, 0.45, 1.0)
    nt.links.new(n.outputs["Fac"], ramp.inputs["Fac"])
    nt.links.new(ramp.outputs["Color"], bsdf.inputs["Base Color"])
    bsdf.inputs["Roughness"].default_value = 0.74
    bump = nt.nodes.new("ShaderNodeBump")
    bump.inputs["Strength"].default_value = 0.22
    bump.inputs["Distance"].default_value = 0.03
    nt.links.new(n.outputs["Fac"], bump.inputs["Height"])
    nt.links.new(bump.outputs["Normal"], bsdf.inputs["Normal"])
    return mat


def build_soil_material(mat_name: str = "v4_tree_pit_soil", style_mode: str = "cinema_blender"):
    """Dark organic damp mulch/soil bed material for recessed urban tree pits."""
    import bpy

    for cand_name, cand_role in (
        (mat_name, "tree_pit_soil"),
        ("tree_pit_soil", "tree_pit_soil"),
    ):
        existing = _try_env_v4_material(cand_name, cand_role, style_mode=style_mode)
        if existing is not None:
            return existing

    mat = bpy.data.materials.new(mat_name)
    mat.use_nodes = True
    nt = mat.node_tree
    bsdf = next(n for n in nt.nodes if n.type == "BSDF_PRINCIPLED")
    geo = nt.nodes.new("ShaderNodeNewGeometry")

    # Coarse mulch clumps + fine soil humus grain
    vor = nt.nodes.new("ShaderNodeTexVoronoi")
    vor.inputs["Scale"].default_value = 14.0
    nt.links.new(geo.outputs["Position"], vor.inputs["Vector"])

    n_soil = nt.nodes.new("ShaderNodeTexNoise")
    n_soil.inputs["Scale"].default_value = 9.0
    n_soil.inputs["Detail"].default_value = 8.0
    n_soil.inputs["Roughness"].default_value = 0.78
    nt.links.new(geo.outputs["Position"], n_soil.inputs["Vector"])

    mix_h = nt.nodes.new("ShaderNodeMix")
    mix_h.data_type = "FLOAT"
    mix_h.inputs["Factor"].default_value = 0.42
    nt.links.new(n_soil.outputs["Fac"], mix_h.inputs["A"])
    nt.links.new(vor.outputs["Distance"], mix_h.inputs["B"])

    ramp = nt.nodes.new("ShaderNodeValToRGB")
    ramp.color_ramp.elements[0].position = 0.22
    ramp.color_ramp.elements[0].color = (0.045, 0.030, 0.020, 1.0)
    el_mid = ramp.color_ramp.elements.new(0.55)
    el_mid.color = (0.095, 0.062, 0.038, 1.0)
    ramp.color_ramp.elements[2].position = 0.85
    ramp.color_ramp.elements[2].color = (0.165, 0.112, 0.068, 1.0)
    nt.links.new(mix_h.outputs["Result"], ramp.inputs["Fac"])

    ao = nt.nodes.new("ShaderNodeAmbientOcclusion")
    ao.samples = 8
    ao.inputs["Distance"].default_value = 1.2
    nt.links.new(ramp.outputs["Color"], ao.inputs["Color"])
    mix_ao = nt.nodes.new("ShaderNodeMix")
    mix_ao.data_type = "RGBA"
    mix_ao.blend_type = "MULTIPLY"
    mix_ao.inputs["Factor"].default_value = 0.55
    nt.links.new(ramp.outputs["Color"], mix_ao.inputs[6])
    nt.links.new(ao.outputs["AO"], mix_ao.inputs[7])
    nt.links.new(mix_ao.outputs[2], bsdf.inputs["Base Color"])

    # Damp post-rain mulch roughness variation (0.62..0.92)
    mr_r = nt.nodes.new("ShaderNodeMapRange")
    mr_r.clamp = True
    mr_r.inputs["From Min"].default_value = 0.25
    mr_r.inputs["From Max"].default_value = 0.80
    mr_r.inputs["To Min"].default_value = 0.62
    mr_r.inputs["To Max"].default_value = 0.92
    nt.links.new(n_soil.outputs["Fac"], mr_r.inputs["Value"])
    nt.links.new(mr_r.outputs["Result"], bsdf.inputs["Roughness"])

    bump = nt.nodes.new("ShaderNodeBump")
    bump.inputs["Strength"].default_value = 0.65 if style_mode != "stylized_aaa" else 0.30
    bump.inputs["Distance"].default_value = 0.05
    nt.links.new(mix_h.outputs["Result"], bump.inputs["Height"])
    nt.links.new(bump.outputs["Normal"], bsdf.inputs["Normal"])
    return mat


def build_tree_pit_grate_material(mat_name: str = "v4_tree_pit_iron", style_mode: str = "cinema_blender"):
    """Weathered dark cast-iron tree grate material (prefers env_materials `tree_pit_iron` or `v4_iron`)."""
    import bpy

    for cand_name, cand_role in (
        (mat_name, "tree_pit_iron"),
        ("tree_pit_iron", "tree_pit_iron"),
        ("v4_iron", "iron_architectural"),
    ):
        existing = _try_env_v4_material(cand_name, cand_role, style_mode=style_mode)
        if existing is not None:
            return existing

    mat = bpy.data.materials.new(mat_name)
    mat.use_nodes = True
    nt = mat.node_tree
    bsdf = next(n for n in nt.nodes if n.type == "BSDF_PRINCIPLED")
    geo = nt.nodes.new("ShaderNodeNewGeometry")

    n_pat = nt.nodes.new("ShaderNodeTexNoise")
    n_pat.inputs["Scale"].default_value = 4.2
    n_pat.inputs["Detail"].default_value = 6.0
    nt.links.new(geo.outputs["Position"], n_pat.inputs["Vector"])

    ramp = nt.nodes.new("ShaderNodeValToRGB")
    ramp.color_ramp.elements[0].position = 0.28
    ramp.color_ramp.elements[0].color = (0.045, 0.048, 0.052, 1.0)
    ramp.color_ramp.elements[1].position = 0.78
    ramp.color_ramp.elements[1].color = (0.125, 0.112, 0.102, 1.0)
    nt.links.new(n_pat.outputs["Fac"], ramp.inputs["Fac"])
    nt.links.new(ramp.outputs["Color"], bsdf.inputs["Base Color"])
    bsdf.inputs["Metallic"].default_value = 0.86
    bsdf.inputs["Roughness"].default_value = 0.52

    bump = nt.nodes.new("ShaderNodeBump")
    bump.inputs["Strength"].default_value = 0.18
    bump.inputs["Distance"].default_value = 0.02
    nt.links.new(n_pat.outputs["Fac"], bump.inputs["Height"])
    nt.links.new(bump.outputs["Normal"], bsdf.inputs["Normal"])
    return mat


def build_fallen_leaf_material(mat_name: str = "v4_fallen_leaves", style_mode: str = "cinema_blender"):
    """Warm late-summer / early-autumn fallen leaf shader (amber-ochre, russet, dried olive)."""
    import bpy

    if mat_name in bpy.data.materials:
        return bpy.data.materials[mat_name]
    mat = bpy.data.materials.new(mat_name)
    mat.use_nodes = True
    nt = mat.node_tree
    bsdf = next(n for n in nt.nodes if n.type == "BSDF_PRINCIPLED")
    geo = nt.nodes.new("ShaderNodeNewGeometry")

    n = nt.nodes.new("ShaderNodeTexNoise")
    n.inputs["Scale"].default_value = 2.4
    n.inputs["Detail"].default_value = 3.0
    nt.links.new(geo.outputs["Position"], n.inputs["Vector"])

    ramp = nt.nodes.new("ShaderNodeValToRGB")
    ramp.color_ramp.elements[0].position = 0.20
    ramp.color_ramp.elements[0].color = (0.14, 0.085, 0.032, 1.0)  # damp dried russet brown
    el_mid = ramp.color_ramp.elements.new(0.52)
    el_mid.color = (0.28, 0.165, 0.042, 1.0)  # weathered amber-ochre
    ramp.color_ramp.elements[2].position = 0.84
    ramp.color_ramp.elements[2].color = (0.13, 0.18, 0.055, 1.0)  # damp olive-gold
    nt.links.new(n.outputs["Fac"], ramp.inputs["Fac"])
    nt.links.new(ramp.outputs["Color"], bsdf.inputs["Base Color"])
    bsdf.inputs["Roughness"].default_value = 0.38 if style_mode != "stylized_aaa" else 0.62
    return mat


def build_weed_grass_material(mat_name: str = "v4_curb_weeds", style_mode: str = "cinema_blender"):
    """Subtle urban curb-joint grass/weed tuft shader with organic green-olive variation."""
    import bpy

    if mat_name in bpy.data.materials:
        return bpy.data.materials[mat_name]
    mat = bpy.data.materials.new(mat_name)
    mat.use_nodes = True
    nt = mat.node_tree
    bsdf = next(n for n in nt.nodes if n.type == "BSDF_PRINCIPLED")
    geo = nt.nodes.new("ShaderNodeNewGeometry")

    n = nt.nodes.new("ShaderNodeTexNoise")
    n.inputs["Scale"].default_value = 1.8
    nt.links.new(geo.outputs["Position"], n.inputs["Vector"])

    ramp = nt.nodes.new("ShaderNodeValToRGB")
    ramp.color_ramp.elements[0].position = 0.25
    ramp.color_ramp.elements[0].color = (0.10, 0.18, 0.06, 1.0)
    ramp.color_ramp.elements[1].position = 0.78
    ramp.color_ramp.elements[1].color = (0.22, 0.30, 0.10, 1.0)
    nt.links.new(n.outputs["Fac"], ramp.inputs["Fac"])
    nt.links.new(ramp.outputs["Color"], bsdf.inputs["Base Color"])
    bsdf.inputs["Roughness"].default_value = 0.56
    return mat


# ------------------------------------------------------------------ Shared Geometry Primitives
def _add_smooth_tube(
    bm,
    uv_layer,
    pts: list,
    r_start: float,
    r_end: float,
    segs: int = 10,
    taper_power: float = 0.85,
    root_flare: float = 0.0,
    root_lobes: int = 5,
    root_phase: float = 0.0,
    bark_roughness: float = 0.0,
    bark_phase: float = 0.0,
    cap_tip: bool = True,
    mat_index: int = 0,
):
    """Sweep a smooth, twist-free parallel-transport tube along `pts` with arc-length UVs."""
    from mathutils import Vector

    n = len(pts)
    if n < 2:
        return

    # Compute tangents and cumulative arc lengths
    tangents: list[Vector] = []
    arc_lens: list[float] = [0.0]
    for i in range(n):
        if i > 0:
            arc_lens.append(arc_lens[-1] + (pts[i] - pts[i - 1]).length)
        if i == 0:
            d = pts[1] - pts[0]
        elif i == n - 1:
            d = pts[-1] - pts[-2]
        else:
            d = pts[i + 1] - pts[i - 1]
        if d.length < 1e-6:
            d = tangents[-1] if tangents else Vector((0.0, 0.0, 1.0))
        else:
            d = d.normalized()
        tangents.append(d)

    # Initial orthonormal frame + parallel transport along curve (eliminates tube twist/pinch!)
    d0 = tangents[0]
    ref = Vector((0.0, 0.0, 1.0)) if abs(d0.z) < 0.90 else Vector((1.0, 0.0, 0.0))
    u = d0.cross(ref).normalized()
    v = d0.cross(u).normalized()

    r_avg = 0.5 * (r_start + r_end)
    u_wraps = float(max(1, round((2.0 * math.pi * r_avg) / 2.2)))

    rings = []
    for i, p in enumerate(pts):
        if i > 0:
            rot_q = tangents[i - 1].rotation_difference(tangents[i])
            u = (rot_q @ u).normalized()
            v = tangents[i].cross(u).normalized()
            u = v.cross(tangents[i]).normalized()

        t = i / max(1, n - 1)
        # Smooth nonlinear radial taper
        rad = r_end + (r_start - r_end) * ((1.0 - t) ** taper_power)

        ring = []
        for s in range(segs):
            ang = 2.0 * math.pi * (s / segs)
            r_loc = rad
            # Sculpted root flare with sinusoidal buttress flutes at trunk base
            if root_flare > 0.0 and t < 0.28:
                ft = (1.0 - (t / 0.28)) ** 2.1
                lobe = 0.62 + 0.38 * math.cos(root_lobes * ang + root_phase)
                r_loc *= 1.0 + root_flare * ft * (0.65 + 0.55 * lobe)
            # Subtle organic bark ridge/crook irregularity
            if bark_roughness > 0.0:
                ridge = (
                    math.sin(3.0 * ang + 2.4 * t + bark_phase) * 0.55
                    + math.cos(5.0 * ang - 3.8 * t + bark_phase * 1.7) * 0.45
                )
                r_loc *= 1.0 + bark_roughness * ridge
            co = p + (u * math.cos(ang) + v * math.sin(ang)) * r_loc
            ring.append(bm.verts.new(co))
        rings.append((ring, arc_lens[i] * 0.42))

    for (r0, v0), (r1, v1) in zip(rings[:-1], rings[1:]):
        for s in range(segs):
            sn = (s + 1) % segs
            try:
                f = bm.faces.new((r0[s], r0[sn], r1[sn], r1[s]))
                f.smooth = True
                f.material_index = mat_index
                u0 = (s / segs) * u_wraps
                u1 = ((s + 1) / segs) * u_wraps
                f.loops[0][uv_layer].uv = (u0, v0)
                f.loops[1][uv_layer].uv = (u1, v0)
                f.loops[2][uv_layer].uv = (u1, v1)
                f.loops[3][uv_layer].uv = (u0, v1)
            except ValueError:
                pass

    if cap_tip and rings:
        tip_ring, v_tip = rings[-1]
        tip_co = pts[-1] + tangents[-1] * max(0.02, r_end * 0.85)
        v_apex = bm.verts.new(tip_co)
        for s in range(segs):
            sn = (s + 1) % segs
            try:
                f = bm.faces.new((tip_ring[s], tip_ring[sn], v_apex))
                f.smooth = True
                f.material_index = mat_index
                f.loops[0][uv_layer].uv = ((s / segs) * u_wraps, v_tip)
                f.loops[1][uv_layer].uv = (((s + 1) / segs) * u_wraps, v_tip)
                f.loops[2][uv_layer].uv = (0.5 * u_wraps, v_tip + 0.05)
            except ValueError:
                pass


def _add_vfolded_sprig_card(
    bm,
    uv_layer,
    tm,
    width: float,
    length: float,
    v_fold: float = 0.24,
    arch: float = 0.20,
    droop: float = 0.12,
    mat_index: int = 0,
):
    """Add a 3x3 curved, V-folded 3D botanical sprig card (4 quads, clean 0..1 UVs, smooth normals).

    Local basis:
      - Origin `(0, 0, 0)` is the woody twig petiole attachment (`V = 0`).
      - `+Z` runs along the sprig spine toward the apical leaf tip (`V = 1`).
      - `±X` spans left/right compound leaflets (`U = 0..1`), folded back in `-Y` by `v_fold`.
      - `+Y` is the gentle outward botanical arch; tip subtly droops in `-Y` for realistic hang.
    """
    from mathutils import Vector

    hw = width * 0.5
    # 3 rows along V = (0.0, 0.5, 1.0) x 3 cols along U = (0.0, 0.5, 1.0)
    v_vals = (0.0, 0.5, 1.0)
    u_vals = (0.0, 0.5, 1.0)
    grid = []
    for iv, vt in enumerate(v_vals):
        # Slightly wider across mid-sprig, gently tapered at base & tip
        w_scale = 0.78 if iv == 0 else (1.06 if iv == 1 else 0.86)
        z = vt * length
        # Smooth upward arch peaking at mid-sprig and softening/drooping at tip
        spine_y = math.sin(vt * math.pi) * (arch * length) - (vt * vt) * (droop * length)
        row = []
        for iu, ut in enumerate(u_vals):
            sx = (ut - 0.5) * 2.0  # -1, 0, +1
            x = sx * hw * w_scale
            # V-fold wings back along -Y relative to central midrib (stronger across mid/tip)
            fold_y = -abs(sx) * v_fold * hw * (0.45 + 0.55 * vt)
            row.append(bm.verts.new(tm @ Vector((x, spine_y + fold_y, z))))
        grid.append(row)

    for iv in range(2):
        for iu in range(2):
            v00 = grid[iv][iu]
            v10 = grid[iv][iu + 1]
            v11 = grid[iv + 1][iu + 1]
            v01 = grid[iv + 1][iu]
            try:
                f = bm.faces.new((v00, v10, v11, v01))
                f.smooth = True
                f.material_index = mat_index
                f.loops[0][uv_layer].uv = (u_vals[iu], v_vals[iv])
                f.loops[1][uv_layer].uv = (u_vals[iu + 1], v_vals[iv])
                f.loops[2][uv_layer].uv = (u_vals[iu + 1], v_vals[iv + 1])
                f.loops[3][uv_layer].uv = (u_vals[iu], v_vals[iv + 1])
            except ValueError:
                pass


def _build_tree_pit_mesh(
    name: str,
    location: tuple[float, float, float],
    r_base: float,
    pit_size: float,
    pit_curb_height: float,
    add_tree_grate: bool,
    curb_mat,
    soil_mat,
    grate_mat,
    collection,
    rng: random.Random,
):
    """Build recessed beveled granite square curb + organic dark mulch soil bed + slotted cast-iron grate ring."""
    import bmesh
    import bpy
    from mathutils import Euler, Matrix, Vector

    bm = bmesh.new()
    uv = bm.loops.layers.uv.verify()

    half = max(1.45, pit_size * 0.5)
    rim_w = 0.30
    half_in = half - rim_w
    z_bot = -0.06
    z_curb = max(0.18, pit_curb_height)
    # Keep recessed soil cleanly above +0.12 (pre-existing sidewalk plinth) while still recessed below z_curb!
    z_soil_edge = min(z_curb - 0.065, max(0.135, z_curb - 0.085))
    z_soil_peak = min(z_curb - 0.035, z_soil_edge + 0.036)
    z_grate_bot = z_soil_edge + 0.028
    z_grate_top = min(z_curb - 0.018, z_grate_bot + 0.036)

    # 1. Beveled segmented granite curb stones (8 cut stone blocks around perimeter with crisp corner & mid joints!)
    gap = 0.016
    # North (+Y) & South (-Y) coping stones (2 blocks each)
    for sy in (-1.0, 1.0):
        y0 = (half_in if sy > 0 else -half)
        y1 = (half if sy > 0 else -half_in)
        _add_beveled_box(bm, uv, -half, -gap * 0.5, y0, y1, z_bot, z_curb, bevel=0.022, segments=1, mat_index=0, tile=4.2)
        _add_beveled_box(bm, uv, gap * 0.5, half, y0, y1, z_bot, z_curb, bevel=0.022, segments=1, mat_index=0, tile=4.2)
    # East (+X) & West (-X) coping stones fitted cleanly between N/S blocks (2 blocks each)
    for sx in (-1.0, 1.0):
        x0 = (half_in if sx > 0 else -half)
        x1 = (half if sx > 0 else -half_in)
        _add_beveled_box(
            bm, uv, x0, x1, -half_in + gap, -gap * 0.5, z_bot, z_curb, bevel=0.022, segments=1, mat_index=0, tile=4.2
        )
        _add_beveled_box(
            bm, uv, x0, x1, gap * 0.5, half_in - gap, z_bot, z_curb, bevel=0.022, segments=1, mat_index=0, tile=4.2
        )
    # Inner stone seat ledge supporting the cast-iron tree grate cleanly
    ledge_w = 0.075
    _add_beveled_box(bm, uv, -half_in, half_in, half_in - ledge_w, half_in + 0.01, z_bot, z_grate_bot, bevel=0.008, segments=1, mat_index=0, tile=4.2)
    _add_beveled_box(bm, uv, -half_in, half_in, -half_in - 0.01, -half_in + ledge_w, z_bot, z_grate_bot, bevel=0.008, segments=1, mat_index=0, tile=4.2)
    _add_beveled_box(bm, uv, half_in - ledge_w, half_in + 0.01, -half_in + ledge_w, half_in - ledge_w, z_bot, z_grate_bot, bevel=0.008, segments=1, mat_index=0, tile=4.2)
    _add_beveled_box(bm, uv, -half_in - 0.01, -half_in + ledge_w, -half_in + ledge_w, half_in - ledge_w, z_bot, z_grate_bot, bevel=0.008, segments=1, mat_index=0, tile=4.2)

    # 2. Recessed dark organic mulch / soil bed (12x12 mounded micro-terrain + scattered bark chips!)
    gn = 12
    span = half_in + 0.02
    ph1 = rng.uniform(0.0, 6.28)
    ph2 = rng.uniform(0.0, 6.28)

    def _soil_z(x: float, y: float) -> float:
        r = math.hypot(x, y)
        mound = math.exp(-((r / max(0.55, half_in * 0.68)) ** 2))
        lump = (
            0.011 * math.sin(x * 4.8 + ph1) * math.cos(y * 5.2 + ph2)
            + 0.006 * math.sin((x + y) * 9.5 + ph2)
        )
        return z_soil_edge + (z_soil_peak - z_soil_edge) * mound + lump

    s_grid = []
    for iy in range(gn + 1):
        ty = iy / gn
        y = -span + 2.0 * span * ty
        row = []
        for ix in range(gn + 1):
            tx = ix / gn
            x = -span + 2.0 * span * tx
            row.append(bm.verts.new((x, y, _soil_z(x, y))))
        s_grid.append(row)

    for iy in range(gn):
        for ix in range(gn):
            v00 = s_grid[iy][ix]
            v10 = s_grid[iy][ix + 1]
            v11 = s_grid[iy + 1][ix + 1]
            v01 = s_grid[iy + 1][ix]
            try:
                f = bm.faces.new((v00, v10, v11, v01))
                f.smooth = True
                f.material_index = 1
                for lp in f.loops:
                    lp[uv].uv = (lp.vert.co.x * 0.72, lp.vert.co.y * 0.72)
            except ValueError:
                pass

    # Scatter subtle 3D organic mulch chips / dark bark pebbles across the soil bed
    for _ in range(26):
        ang = rng.uniform(0.0, 2.0 * math.pi)
        rad = rng.uniform(r_base * 0.95, half_in * 0.88)
        cx, cy = math.cos(ang) * rad, math.sin(ang) * rad
        if abs(cx) > half_in - 0.12 or abs(cy) > half_in - 0.12:
            continue
        cz = _soil_z(cx, cy) + 0.006
        cw = rng.uniform(0.06, 0.14)
        cd = rng.uniform(0.04, 0.09)
        ch = rng.uniform(0.02, 0.045)
        rot = Euler((rng.uniform(-0.22, 0.22), rng.uniform(-0.22, 0.22), rng.uniform(0.0, 6.28)), "XYZ")
        tm = Matrix.Translation((cx, cy, cz)) @ rot.to_matrix().to_4x4() @ Matrix.Diagonal((cw, cd, ch, 1.0))
        res = bmesh.ops.create_cube(bm, size=1.0, matrix=tm)
        c_faces = list({f for v in res["verts"] for f in v.link_faces})
        for f in c_faces:
            f.material_index = 1
            f.smooth = False
        _assign_box_uvs_faces(c_faces, uv, tile=1.5)

    # 3. Optional slotted cast-iron radial tree grate ring (cleanly clears flared roots!)
    if add_tree_grate:
        bar_w = 0.075
        g_half = half_in - 0.015
        # Outer square cast-iron frame ring resting on stone seat
        _add_beveled_box(bm, uv, -g_half, g_half, g_half - bar_w, g_half, z_grate_bot, z_grate_top, bevel=0.009, segments=1, mat_index=2, tile=3.0)
        _add_beveled_box(bm, uv, -g_half, g_half, -g_half, -g_half + bar_w, z_grate_bot, z_grate_top, bevel=0.009, segments=1, mat_index=2, tile=3.0)
        _add_beveled_box(bm, uv, g_half - bar_w, g_half, -g_half + bar_w, g_half - bar_w, z_grate_bot, z_grate_top, bevel=0.009, segments=1, mat_index=2, tile=3.0)
        _add_beveled_box(bm, uv, -g_half, -g_half + bar_w, -g_half + bar_w, g_half - bar_w, z_grate_bot, z_grate_top, bevel=0.009, segments=1, mat_index=2, tile=3.0)

        def _add_iron_ring(r_in: float, r_out: float, n_seg: int = 24):
            ring_verts_bot_in = []
            ring_verts_bot_out = []
            ring_verts_top_in = []
            ring_verts_top_out = []
            for k in range(n_seg):
                a = 2.0 * math.pi * (k / n_seg)
                ca, sa = math.cos(a), math.sin(a)
                ring_verts_bot_in.append(bm.verts.new((ca * r_in, sa * r_in, z_grate_bot)))
                ring_verts_bot_out.append(bm.verts.new((ca * r_out, sa * r_out, z_grate_bot)))
                ring_verts_top_in.append(bm.verts.new((ca * r_in, sa * r_in, z_grate_top)))
                ring_verts_top_out.append(bm.verts.new((ca * r_out, sa * r_out, z_grate_top)))
            r_faces = []
            for k in range(n_seg):
                kn = (k + 1) % n_seg
                quads = (
                    (ring_verts_top_in[k], ring_verts_top_out[k], ring_verts_top_out[kn], ring_verts_top_in[kn]),
                    (ring_verts_bot_out[k], ring_verts_bot_in[k], ring_verts_bot_in[kn], ring_verts_bot_out[kn]),
                    (ring_verts_bot_out[k], ring_verts_bot_out[kn], ring_verts_top_out[kn], ring_verts_top_out[k]),
                    (ring_verts_top_in[k], ring_verts_top_in[kn], ring_verts_bot_in[kn], ring_verts_bot_in[k]),
                )
                for q in quads:
                    try:
                        f = bm.faces.new(q)
                        f.material_index = 2
                        f.smooth = False
                        r_faces.append(f)
                    except ValueError:
                        pass
            _assign_box_uvs_faces(r_faces, uv, tile=3.0)

        # Inner trunk collar opening leaves generous dark-mulch ring for root flare & gripping buttress roots!
        r_col_in = min(g_half - 0.34, max(r_base * 1.72, 1.02))
        r_col_out = r_col_in + 0.075
        _add_iron_ring(r_col_in, r_col_out, n_seg=24)

        # Intermediate concentric slotted iron ring if pit width allows
        if g_half - bar_w - r_col_out > 0.24:
            r_mid = 0.5 * (r_col_out + (g_half - bar_w))
            _add_iron_ring(r_mid - 0.026, r_mid + 0.026, n_seg=24)

        # 12 radial cast-iron grate ribs connecting inner collar to outer square frame
        n_ribs = 12
        rib_w = 0.052
        rib_h = z_grate_top - z_grate_bot
        rib_zc = 0.5 * (z_grate_bot + z_grate_top)
        for k in range(n_ribs):
            a = 2.0 * math.pi * (k / n_ribs) + (math.pi / n_ribs)
            ca, sa = math.cos(a), math.sin(a)
            # Distance from center to inner edge of outer square frame along angle a
            r_sq = (g_half - bar_w * 0.5) / max(abs(ca), abs(sa), 1e-4)
            r0 = r_col_in + 0.03
            r1 = r_sq + 0.01
            r_len = max(0.08, r1 - r0)
            rm = 0.5 * (r0 + r1)
            tm = (
                Matrix.Translation((ca * rm, sa * rm, rib_zc))
                @ Matrix.Rotation(a, 4, "Z")
                @ Matrix.Diagonal((r_len, rib_w, rib_h, 1.0))
            )
            res = bmesh.ops.create_cube(bm, size=1.0, matrix=tm)
            r_faces = list({f for v in res["verts"] for f in v.link_faces})
            for f in r_faces:
                f.material_index = 2
                f.smooth = False
            _assign_box_uvs_faces(r_faces, uv, tile=3.0)

    bmesh.ops.recalc_face_normals(bm, faces=bm.faces)
    me = bpy.data.meshes.new(f"{name}_TreePit")
    bm.to_mesh(me)
    bm.free()
    me.materials.append(curb_mat)
    me.materials.append(soil_mat)
    if add_tree_grate:
        me.materials.append(grate_mat)
    ob_pit = bpy.data.objects.new(f"{name}_TreePit", me)
    ob_pit.location = location
    collection.objects.link(ob_pit)
    return ob_pit, z_soil_peak


# ------------------------------------------------------------------ Botanical Street & Courtyard Trees
def build_botanical_tree(
    name: str,
    location: tuple[float, float, float],
    height: float,
    bark_mat,
    leaf_mat,
    collection,
    seed: int = 7,
    add_tree_pit: bool = True,
    add_tree_grate: bool = True,
    pit_size: float = 3.7,
    pit_curb_height: float = 0.22,
    curb_mat=None,
    soil_mat=None,
    grate_mat=None,
) -> list[Any]:
    """Generate a realistic urban deciduous tree with recessed stone/iron tree pit, flared buttress roots,
    smoothly curved multi-tier branching, and airy V-folded sunlit botanical sprig clusters."""
    import bmesh
    import bpy
    from mathutils import Matrix, Vector

    rng = random.Random(seed)
    bm_wood = bmesh.new()
    bm_leaf = bmesh.new()
    uv_wood = bm_wood.loops.layers.uv.verify()
    uv_leaf = bm_leaf.loops.layers.uv.verify()

    h_scale = max(0.55, height / 24.0)
    trunk_h = height * rng.uniform(0.36, 0.42)
    r_base = max(0.44, height * 0.026)
    r_top = r_base * rng.uniform(0.56, 0.64)

    created: list[Any] = []
    soil_z_peak = 0.08
    if add_tree_pit:
        c_mat = curb_mat or build_tree_pit_curb_material()
        s_mat = soil_mat or build_soil_material()
        g_mat = grate_mat or build_tree_pit_grate_material()
        ob_pit, soil_z_peak = _build_tree_pit_mesh(
            name=name,
            location=location,
            r_base=r_base,
            pit_size=pit_size,
            pit_curb_height=pit_curb_height,
            add_tree_grate=add_tree_grate,
            curb_mat=c_mat,
            soil_mat=s_mat,
            grate_mat=g_mat,
            collection=collection,
            rng=rng,
        )
        created.append(ob_pit)

    # 1. Smooth curved trunk with organic lean, root flare & subtle bark irregularity
    lean_az = rng.uniform(0.0, 2.0 * math.pi)
    lean_dx, lean_dy = math.cos(lean_az), math.sin(lean_az)
    lean_amp = rng.uniform(0.34, 0.72) * h_scale
    sway_amp = rng.uniform(-0.42, 0.42) * h_scale
    root_lobes = rng.randint(5, 6)
    root_phase = rng.uniform(0.0, 2.0 * math.pi)

    trunk_ctrl = [
        Vector((0.0, 0.0, 0.02)),
        Vector((lean_dx * lean_amp * 0.28 - lean_dy * sway_amp * 0.45, lean_dy * lean_amp * 0.28 + lean_dx * sway_amp * 0.45, trunk_h * 0.34)),
        Vector((lean_dx * lean_amp * 0.72 + lean_dy * sway_amp * 0.35, lean_dy * lean_amp * 0.72 - lean_dx * sway_amp * 0.35, trunk_h * 0.70)),
        Vector((lean_dx * lean_amp, lean_dy * lean_amp, trunk_h)),
    ]
    trunk_pts = _sample_spline(trunk_ctrl, steps_per_seg=4)
    _add_smooth_tube(
        bm_wood,
        uv_wood,
        trunk_pts,
        r_start=r_base,
        r_end=r_top,
        segs=16,
        taper_power=0.82,
        root_flare=0.34,
        root_lobes=root_lobes,
        root_phase=root_phase,
        bark_roughness=0.048,
        bark_phase=rng.uniform(0.0, 6.28),
        cap_tip=True,
    )

    # 2. Organic flared buttress roots gripping the dark mulch soil bed (visibly sweeping out inside the iron collar!)
    g_half_eff = max(1.45, pit_size * 0.5) - 0.315
    r_pit_clear = (min(g_half_eff - 0.34, max(r_base * 1.72, 1.02)) if (add_tree_pit and add_tree_grate) else (g_half_eff - 0.18))
    root_reach_max = max(r_base * 1.55, r_pit_clear * 0.96)
    for ri in range(root_lobes):
        r_ang = (2.0 * math.pi * ri / root_lobes) + (-root_phase / root_lobes) + rng.uniform(-0.16, 0.16)
        ca, sa = math.cos(r_ang), math.sin(r_ang)
        z_emerge = soil_z_peak + rng.uniform(0.65, 1.18) * h_scale
        reach = rng.uniform(0.84, 1.02) * root_reach_max
        bend = rng.uniform(-0.15, 0.15)
        p0 = Vector((ca * (r_base * 0.58), sa * (r_base * 0.58), z_emerge))
        p1 = Vector((ca * (r_base * 1.12) - sa * bend * 0.5, sa * (r_base * 1.12) + ca * bend * 0.5, soil_z_peak + 0.24 * h_scale))
        p2 = Vector((ca * (reach * 0.80) - sa * bend, sa * (reach * 0.80) + ca * bend, soil_z_peak + 0.055))
        p3 = Vector((ca * reach, sa * reach, max(0.02, soil_z_peak - 0.06)))
        r_pts = _sample_spline([p0, p1, p2, p3], steps_per_seg=3)
        _add_smooth_tube(
            bm_wood,
            uv_wood,
            r_pts,
            r_start=r_base * rng.uniform(0.28, 0.36),
            r_end=r_base * 0.085,
            segs=7,
            taper_power=0.88,
            bark_roughness=0.05,
            bark_phase=rng.uniform(0.0, 6.28),
            cap_tip=True,
        )

    # Helper to sample trunk position & local radius at fraction t in [0, 1]
    def _trunk_at(t_frac: float) -> tuple[Vector, float]:
        idx_f = max(0.0, min(1.0, t_frac)) * (len(trunk_pts) - 1)
        i0 = int(math.floor(idx_f))
        i1 = min(len(trunk_pts) - 1, i0 + 1)
        a = idx_f - i0
        pos = trunk_pts[i0].lerp(trunk_pts[i1], a)
        rad = r_top + (r_base - r_top) * ((1.0 - t_frac) ** 0.82)
        return pos, rad

    # 3. Organic multi-tier branching: 6 Primary Boughs (+ 1 central upper leader) -> Secondary Branches -> Fine Twigs
    twig_anchors: list[tuple[Vector, Vector, float, bool]] = []  # (pos, outward_dir, tier_scale, is_outer)
    n_boughs = 6
    bough_base_az = rng.uniform(0.0, 2.0 * math.pi)

    bough_specs = []
    for bi in range(n_boughs):
        # Stagger departure heights along upper trunk so boughs don't sprout like spokes from one flat wheel!
        t_dep = 0.68 + 0.30 * ((bi * 0.618034) % 1.0)
        az = bough_base_az + (2.0 * math.pi * bi / n_boughs) + rng.uniform(-0.26, 0.26)
        elev = rng.uniform(0.46, 0.86)
        b_len = height * rng.uniform(0.31, 0.43)
        bough_specs.append((t_dep, az, elev, b_len, False))
    # Add an ascending slightly curved central leader bough seamlessly continuing the trunk into the upper crown
    bough_specs.append((0.96, rng.uniform(0.0, 2.0 * math.pi), rng.uniform(1.16, 1.34), height * rng.uniform(0.36, 0.44), True))

    for t_dep, az, elev, b_len, is_leader in bough_specs:
        p0, r_tr = _trunk_at(t_dep)
        dir0 = Vector((math.cos(az) * math.cos(elev), math.sin(az) * math.cos(elev), math.sin(elev))).normalized()
        lat = Vector((-math.sin(az), math.cos(az), 0.0)).normalized()
        crook = rng.choice((-1.0, 1.0)) * rng.uniform(0.65, 1.35) * h_scale
        arch_up = rng.uniform(0.65, 1.55) * h_scale

        # Graceful S-curved bough control points (rising organically out of crotch then sweeping outward!)
        p1 = p0 + dir0 * (b_len * 0.33) + Vector((0.0, 0.0, arch_up * 0.52)) + lat * (crook * 0.45)
        p2 = p0 + dir0 * (b_len * 0.68) + Vector((0.0, 0.0, arch_up * 0.95)) - lat * (crook * 0.38)
        # Outer tip softens slightly toward horizontal (realistic weight/phototropism)
        tip_drop = Vector((0.0, 0.0, rng.uniform(-0.45, 0.55) * h_scale)) if not is_leader else Vector((0.0, 0.0, rng.uniform(0.3, 0.8) * h_scale))
        p3 = p0 + dir0 * b_len + lat * (crook * 0.55) + tip_drop
        b_pts = _sample_spline([p0, p1, p2, p3], steps_per_seg=3)

        r_b0 = r_tr * (0.92 if is_leader else rng.uniform(0.42, 0.54))
        r_b1 = r_base * (0.14 if is_leader else 0.13)
        _add_smooth_tube(
            bm_wood,
            uv_wood,
            b_pts,
            r_start=r_b0,
            r_end=r_b1,
            segs=10,
            taper_power=0.88,
            bark_roughness=0.04,
            bark_phase=rng.uniform(0.0, 6.28),
            cap_tip=True,
        )

        # Secondary branches (3-4 per bough, alternating sides & angles)
        n_sec = 4 if is_leader else 3
        for si in range(n_sec):
            frac = 0.34 + 0.54 * (si / max(1, n_sec - 1)) + rng.uniform(-0.05, 0.05)
            frac = max(0.28, min(0.92, frac))
            idx_f = frac * (len(b_pts) - 1)
            i0 = int(math.floor(idx_f))
            i1 = min(len(b_pts) - 1, i0 + 1)
            s_origin = b_pts[i0].lerp(b_pts[i1], idx_f - i0)
            r_parent = r_b1 + (r_b0 - r_b1) * ((1.0 - frac) ** 0.88)

            side = 1.0 if (si % 2 == 0) else -1.0
            s_az = az + side * rng.uniform(0.42, 1.08) + rng.uniform(-0.18, 0.18)
            s_el = rng.uniform(0.18, 0.78) if not is_leader else rng.uniform(0.36, 0.92)
            s_len = b_len * rng.uniform(0.42, 0.64)
            s_dir = Vector((math.cos(s_az) * math.cos(s_el), math.sin(s_az) * math.cos(s_el), math.sin(s_el))).normalized()
            s_lat = Vector((-math.sin(s_az), math.cos(s_az), 0.0))
            s_mid = s_origin + s_dir * (s_len * 0.52) + s_lat * rng.uniform(-0.45, 0.45) * h_scale + Vector((0.0, 0.0, rng.uniform(0.12, 0.48) * h_scale))
            s_tip = s_origin + s_dir * s_len + s_lat * rng.uniform(-0.35, 0.35) * h_scale + Vector((0.0, 0.0, rng.uniform(-0.28, 0.35) * h_scale))
            s_pts = _sample_spline([s_origin, s_mid, s_tip], steps_per_seg=3)

            r_s0 = max(0.08 * r_base, r_parent * rng.uniform(0.54, 0.66))
            r_s1 = max(0.032, r_base * 0.055)
            _add_smooth_tube(
                bm_wood,
                uv_wood,
                s_pts,
                r_start=r_s0,
                r_end=r_s1,
                segs=7,
                taper_power=0.92,
                bark_roughness=0.03,
                bark_phase=rng.uniform(0.0, 6.28),
                cap_tip=True,
            )

            # Fine dark terminal twigs (2 per secondary branch -> visible branching texture in sunlit gaps!)
            for ti in range(2):
                tf = 0.48 + 0.46 * ti
                t_i0 = min(len(s_pts) - 2, int(tf * (len(s_pts) - 1)))
                t_orig = s_pts[t_i0].lerp(s_pts[t_i0 + 1], 0.5)
                t_az = s_az + (1.0 if ti == 0 else -1.0) * rng.uniform(0.35, 0.92)
                t_el = rng.uniform(0.06, 0.72)
                t_len = s_len * rng.uniform(0.38, 0.58)
                t_dir = Vector((math.cos(t_az) * math.cos(t_el), math.sin(t_az) * math.cos(t_el), math.sin(t_el))).normalized()
                t_mid = t_orig + t_dir * (t_len * 0.54) + Vector((0.0, 0.0, rng.uniform(0.05, 0.26) * h_scale))
                t_tip = t_orig + t_dir * t_len + Vector((0.0, 0.0, rng.uniform(-0.22, 0.18) * h_scale))
                t_pts = _sample_spline([t_orig, t_mid, t_tip], steps_per_seg=2)
                _add_smooth_tube(
                    bm_wood,
                    uv_wood,
                    t_pts,
                    r_start=max(0.032, r_s1 * 1.15),
                    r_end=max(0.014, r_base * 0.022),
                    segs=5,
                    taper_power=1.0,
                    cap_tip=True,
                )
                twig_anchors.append((t_mid, t_dir, 0.95, False))
                twig_anchors.append((t_tip, (t_tip - t_mid).normalized(), 0.85, True))

            twig_anchors.append((s_tip, (s_tip - s_mid).normalized(), 1.05, True))

        # Primary bough tip terminal twigs
        b_tip_dir = (b_pts[-1] - b_pts[-2]).normalized()
        twig_anchors.append((b_pts[-1], b_tip_dir, 1.0, True))
        for _ in range(2):
            ta = az + rng.uniform(-0.85, 0.85)
            te = rng.uniform(0.10, 0.75)
            tl = b_len * rng.uniform(0.24, 0.36)
            td = Vector((math.cos(ta) * math.cos(te), math.sin(ta) * math.cos(te), math.sin(te))).normalized()
            t_end = b_pts[-1] + td * tl
            _add_smooth_tube(
                bm_wood,
                uv_wood,
                _sample_spline([b_pts[-1], b_pts[-1].lerp(t_end, 0.5) + Vector((0, 0, 0.15 * h_scale)), t_end], steps_per_seg=2),
                r_start=max(0.035, r_b1 * 0.78),
                r_end=max(0.015, r_base * 0.024),
                segs=5,
                cap_tip=True,
            )
            twig_anchors.append((t_end, td, 0.88, True))

    # 4. Populate volumetric curved V-folded botanical sprig clusters (0.7x-1.35x natural scale variation!)
    crown_center = Vector((lean_dx * lean_amp, lean_dy * lean_amp, trunk_h + height * 0.28))

    def _add_sprig_cluster(pos: Vector, aim_dir: Vector, scale: float):
        """Place 2 crossed curved V-folded botanical sprig cards radiating from a twig node."""
        d = aim_dir.normalized() if aim_dir.length > 1e-4 else Vector((0.0, 0.0, 1.0))
        q_base = Vector((0.0, 0.0, 1.0)).rotation_difference(d)
        base_m = Matrix.Translation(pos) @ q_base.to_matrix().to_4x4()
        roll0 = rng.uniform(0.0, 2.0 * math.pi)
        cross_ang = rng.uniform(0.42 * math.pi, 0.58 * math.pi)
        for ci, twist in enumerate((roll0, roll0 + cross_ang)):
            pitch_jit = rng.uniform(-0.24, 0.24)
            tilt_jit = rng.uniform(-0.18, 0.18)
            tm = (
                base_m
                @ Matrix.Rotation(twist, 4, "Z")
                @ Matrix.Rotation(pitch_jit, 4, "X")
                @ Matrix.Rotation(tilt_jit, 4, "Y")
            )
            sc_card = scale * (1.0 if ci == 0 else rng.uniform(0.84, 1.08))
            _add_vfolded_sprig_card(
                bm_leaf,
                uv_leaf,
                tm=tm,
                width=sc_card * rng.uniform(0.62, 0.76),
                length=sc_card,
                v_fold=rng.uniform(0.20, 0.30),
                arch=rng.uniform(0.14, 0.26),
                droop=rng.uniform(0.08, 0.18),
            )

    for anchor_pos, tdir, tier_sc, is_outer in twig_anchors:
        # Leave natural airy gaps (~12% fewer clusters on inner nodes) so golden light dapples through!
        n_clusters = rng.randint(4, 6) if is_outer else rng.randint(3, 5)
        for _ in range(n_clusters):
            # Radial offset hugging twig tip so leaves visibly belong to branches (not floating clouds!)
            rad_j = rng.uniform(0.25, 1.75 if is_outer else 1.45) * h_scale
            az_j = rng.uniform(0.0, 2.0 * math.pi)
            el_j = rng.uniform(-0.55, 0.75)
            offset = Vector((math.cos(az_j) * math.cos(el_j), math.sin(az_j) * math.cos(el_j), math.sin(el_j))) * rad_j
            pos = anchor_pos + offset
            # Keep lower trunk & main fork zone cleanly visible
            if pos.z < trunk_h * 0.92:
                continue

            # Outward crown-seeking direction blended with twig vector + natural pitch variation
            out_crown = (pos - crown_center)
            if out_crown.length > 1e-3:
                out_crown.normalize()
            else:
                out_crown = Vector((0.0, 0.0, 1.0))
            aim = (
                tdir * 0.45
                + out_crown * 0.40
                + Vector((rng.uniform(-0.45, 0.45), rng.uniform(-0.45, 0.45), rng.uniform(-0.22, 0.42)))
            ).normalized()

            # Authentic 0.7x - 1.35x multi-scale botanical variation (smaller fine shoots at periphery)
            rel_scale = rng.uniform(0.70, 1.18) if is_outer else rng.uniform(0.86, 1.35)
            sc = 2.45 * tier_sc * rel_scale * h_scale
            _add_sprig_cluster(pos, aim, sc)

    bmesh.ops.recalc_face_normals(bm_wood, faces=bm_wood.faces)
    me_w = bpy.data.meshes.new(f"{name}_Trunk")
    bm_wood.to_mesh(me_w)
    bm_wood.free()
    me_w.materials.append(bark_mat)
    ob_w = bpy.data.objects.new(f"{name}_Trunk", me_w)
    ob_w.location = location
    collection.objects.link(ob_w)

    me_l = bpy.data.meshes.new(f"{name}_Canopy")
    bm_leaf.to_mesh(me_l)
    bm_leaf.free()
    me_l.materials.append(leaf_mat)
    ob_l = bpy.data.objects.new(f"{name}_Canopy", me_l)
    ob_l.location = location
    collection.objects.link(ob_l)

    return [ob_w, ob_l, *created]


# ------------------------------------------------------------------ Creeping Brick-Wall Ivy
def scatter_wall_ivy(
    name: str,
    wall_origin: tuple[float, float, float],
    wall_normal: tuple[float, float, float],
    width: float,
    height: float,
    leaf_mat,
    collection,
    count: int = 85,
    seed: int = 19,
    bark_mat=None,
):
    """Build organic creeping ivy climbing a brick wall with slender woody vine stems anchoring every leaf sprig
    (zero floating detached leaf discs and zero brick wall slicing!)."""
    import bmesh
    import bpy
    from mathutils import Matrix, Vector

    rng = random.Random(seed)
    bm = bmesh.new()
    uv_l = bm.loops.layers.uv.verify()

    orig = Vector(wall_origin)
    nrm = Vector(wall_normal).normalized()
    up_v = Vector((0.0, 0.0, 1.0))
    tang = up_v.cross(nrm)
    if tang.length < 1e-4:
        tang = Vector((1.0, 0.0, 0.0))
    else:
        tang.normalize()
    # Local wall basis: X = tang (along wall), Y = nrm (out from brick), Z = up_v (climbing up)
    wall_basis = Matrix((
        (tang.x, nrm.x, up_v.x, 0.0),
        (tang.y, nrm.y, up_v.y, 0.0),
        (tang.z, nrm.z, up_v.z, 0.0),
        (0.0, 0.0, 0.0, 1.0),
    ))

    def _wall_pt(u_pos: float, z_pos: float, out_d: float) -> Vector:
        return orig + tang * u_pos + up_v * z_pos + nrm * out_d

    # 1. Build 4-6 primary sinuous climbing woody vine runners + mortar-hugging lateral offshoots
    n_runners = max(3, min(7, int(round(width * 0.65))))
    vine_nodes: list[tuple[Vector, Vector, float]] = []  # (pos, climb_tangent, z_frac)

    for ri in range(n_runners):
        base_u = -width * 0.36 + (width * 0.72) * (ri / max(1, n_runners - 1)) + rng.uniform(-0.35, 0.35)
        runner_h = height * rng.uniform(0.58, 1.02)
        n_ctrl = 7
        ctrl = []
        u_cur = base_u
        for ci in range(n_ctrl):
            tz = ci / (n_ctrl - 1)
            z = tz * runner_h
            # Narrow slightly toward top while weaving organically along mortar courses
            u_cur = u_cur * (1.0 - 0.14 * tz) + rng.uniform(-0.68, 0.68) * (1.0 - 0.38 * tz)
            u_cur = max(-width * 0.50, min(width * 0.50, u_cur))
            out_d = rng.uniform(0.032, 0.068)
            ctrl.append(_wall_pt(u_cur, z, out_d))
        pts = _sample_spline(ctrl, steps_per_seg=3)
        _add_smooth_tube(
            bm,
            uv_l,
            pts,
            r_start=rng.uniform(0.024, 0.038),
            r_end=0.009,
            segs=5,
            taper_power=0.95,
            cap_tip=True,
            mat_index=1,
        )
        for pi in range(1, len(pts)):
            seg_dir = (pts[pi] - pts[pi - 1]).normalized()
            zf = max(0.0, min(1.0, (pts[pi].z - orig.z) / max(1.0, height)))
            vine_nodes.append((pts[pi], seg_dir, zf))

        # 2-4 lateral mortar-hugging vine offshoots per primary runner
        n_shoots = rng.randint(2, 4)
        for _ in range(n_shoots):
            p_idx = rng.randint(2, max(2, len(pts) - 3))
            p_start = pts[p_idx]
            u_start = (p_start - orig).dot(tang)
            z_start = p_start.z - orig.z
            side = rng.choice((-1.0, 1.0))
            s_u_len = side * rng.uniform(0.75, min(2.4, width * 0.36))
            s_z_len = rng.uniform(0.65, 2.8)
            # Subtle horizontal mortar-line step before climbing diagonally
            p_m1 = _wall_pt(
                max(-width * 0.52, min(width * 0.52, u_start + s_u_len * 0.45)),
                min(height, z_start + s_z_len * 0.22),
                rng.uniform(0.025, 0.052),
            )
            p_m2 = _wall_pt(
                max(-width * 0.52, min(width * 0.52, u_start + s_u_len)),
                min(height, z_start + s_z_len),
                rng.uniform(0.026, 0.058),
            )
            s_pts = _sample_spline([p_start, p_m1, p_m2], steps_per_seg=3)
            _add_smooth_tube(
                bm,
                uv_l,
                s_pts,
                r_start=0.019,
                r_end=0.008,
                segs=5,
                taper_power=1.0,
                cap_tip=True,
                mat_index=1,
            )
            for si in range(1, len(s_pts)):
                seg_dir = (s_pts[si] - s_pts[si - 1]).normalized()
                zf = max(0.0, min(1.0, (s_pts[si].z - orig.z) / max(1.0, height)))
                vine_nodes.append((s_pts[si], seg_dir, zf))

    # 2. Anchor V-folded ivy leaf sprigs evenly across EVERY woody vine node (ZERO bare poles or floating leaves!)
    n_sprigs = max(len(vine_nodes), int(count))
    leaf_verts_start = len(bm.verts)
    for i in range(n_sprigs):
        node_pos, stem_dir, zf = vine_nodes[i % len(vine_nodes)]
        # Keep sprig petiole tightly attached to the vine stem (0.02..0.07 studs along wall normal)
        attach = node_pos + nrm * rng.uniform(0.02, 0.07) + tang * rng.uniform(-0.08, 0.08) + up_v * rng.uniform(-0.08, 0.08)

        # Orient leaf sprig in wall tangent plane, tilting gently OUTWARD (+nrm) so it NEVER slices into brick!
        spin = rng.uniform(-1.35, 1.35)  # fan left/up/right along brick face
        out_pitch = rng.uniform(0.26, 0.62)  # tilts away from brick wall into light
        roll_jit = rng.uniform(-0.22, 0.22)
        tm = (
            Matrix.Translation(attach)
            @ wall_basis
            @ Matrix.Rotation(spin, 4, "Y")       # fan across wall plane (X=tang, Z=up)
            @ Matrix.Rotation(-out_pitch, 4, "X")  # tilt +Z tip outward along +Y (wall normal!)
            @ Matrix.Rotation(roll_jit, 4, "Z")
        )
        # Larger leafy sprays near base, delicate smaller shoots climbing near upper tips
        sc = rng.uniform(0.84, 1.56) * (1.12 - 0.30 * zf)
        _add_vfolded_sprig_card(
            bm,
            uv_l,
            tm=tm,
            width=sc * rng.uniform(0.56, 0.72),
            length=sc,
            v_fold=-rng.uniform(0.10, 0.18),  # cup slightly outward away from brick wall!
            arch=rng.uniform(0.12, 0.22),
            droop=rng.uniform(0.02, 0.08),
            mat_index=0,
        )

    # Guarantee zero ivy vertices penetrate behind the brick wall plane (minimum 0.015 stud clearance)
    bm.verts.ensure_lookup_table()
    for vi in range(leaf_verts_start, len(bm.verts)):
        v = bm.verts[vi]
        dist_n = (v.co - orig).dot(nrm)
        if dist_n < 0.018:
            v.co += nrm * (0.018 - dist_n)

    bmesh.ops.recalc_face_normals(bm, faces=bm.faces)
    stem_mat = bark_mat or build_bark_material("v4_ivy_vine_stem")
    me = bpy.data.meshes.new(name)
    bm.to_mesh(me)
    bm.free()
    me.materials.append(leaf_mat)
    me.materials.append(stem_mat)
    ob = bpy.data.objects.new(name, me)
    collection.objects.link(ob)
    return ob


# ------------------------------------------------------------------ Optional Curb Weeds & Fallen Leaves
def scatter_curb_weeds_and_leaves(
    name: str,
    zones: list[dict[str, Any]],
    collection,
    leaf_mat=None,
    weed_mat=None,
    seed: int = 31,
    style_mode: str = "cinema_blender",
) -> list[Any]:
    """Scatter sparse curled fallen leaves & tiny curb-joint grass tufts along gutters and tree pit borders
    without cluttering walkways.

    Supported zone dicts:
      - `{"kind": "curb_line", "start": [x0,y0,z0], "end": [x1,y1,z1], "normal": [nx,ny,0],
          "width": 0.9, "leaf_count": 22, "weed_count": 6}`
      - `{"kind": "ring", "center": [cx,cy,cz], "r_min": 1.75, "r_max": 3.2,
          "leaf_count": 16, "weed_count": 4}`
    """
    import bmesh
    import bpy
    from mathutils import Euler, Matrix, Vector

    rng = random.Random(seed)
    bm_leaves = bmesh.new()
    bm_weeds = bmesh.new()
    uv_l = bm_leaves.loops.layers.uv.verify()
    uv_w = bm_weeds.loops.layers.uv.verify()

    def _add_fallen_leaf(pos: Vector, yaw: float, size: float):
        # Natural 7-vert curved ovate fallen leaf blade (petiole -> rounded cheeks -> curled pointed tip)
        tm = Matrix.Translation(pos) @ Euler((rng.uniform(-0.07, 0.07), rng.uniform(-0.07, 0.07), yaw), "XYZ").to_matrix().to_4x4()
        w = size * 0.34
        l = size
        curl = size * rng.uniform(0.07, 0.15)
        pts = [
            Vector((0.0, 0.0, 0.015)),
            Vector((-w * 0.85, l * 0.28, 0.014 + curl * 0.75)),
            Vector((0.0, l * 0.36, 0.011)),
            Vector((w * 0.85, l * 0.28, 0.014 + curl * 0.75)),
            Vector((-w * 0.62, l * 0.68, 0.015 + curl * 0.95)),
            Vector((w * 0.62, l * 0.68, 0.015 + curl * 0.95)),
            Vector((0.0, l, 0.017 + curl * 1.15)),
        ]
        vs = [bm_leaves.verts.new(tm @ p) for p in pts]
        tris = (
            (vs[0], vs[2], vs[1]),
            (vs[0], vs[3], vs[2]),
            (vs[1], vs[2], vs[4]),
            (vs[2], vs[5], vs[4]),
            (vs[2], vs[3], vs[5]),
            (vs[4], vs[5], vs[6]),
        )
        for tri in tris:
            try:
                f = bm_leaves.faces.new(tri)
                f.smooth = True
                for lp in f.loops:
                    lp[uv_l].uv = (0.5 + lp.vert.co.x * 0.5, 0.5 + lp.vert.co.y * 0.5)
            except ValueError:
                pass

    def _add_weed_tuft(pos: Vector, n_blades: int = 7, max_h: float = 0.42):
        # Tiny natural cluster of arching grass blades emerging from curb/wall mortar seam
        for bi in range(n_blades):
            ang = (2.0 * math.pi * bi / n_blades) + rng.uniform(-0.35, 0.35)
            bh = rng.uniform(0.45, 1.0) * max_h
            bw = rng.uniform(0.022, 0.036)
            lean = rng.uniform(0.14, 0.36) * bh
            ca, sa = math.cos(ang), math.sin(ang)
            tx, ty = -sa * bw, ca * bw
            p0l = pos + Vector((-tx, -ty, -0.01))
            p0r = pos + Vector((tx, ty, -0.01))
            p1l = pos + Vector((ca * lean * 0.45 - tx * 0.6, sa * lean * 0.45 - ty * 0.6, bh * 0.52))
            p1r = pos + Vector((ca * lean * 0.45 + tx * 0.6, sa * lean * 0.45 + ty * 0.6, bh * 0.52))
            ptip = pos + Vector((ca * lean, sa * lean, bh))
            v0l, v0r = bm_weeds.verts.new(p0l), bm_weeds.verts.new(p0r)
            v1l, v1r = bm_weeds.verts.new(p1l), bm_weeds.verts.new(p1r)
            vt = bm_weeds.verts.new(ptip)
            try:
                f1 = bm_weeds.faces.new((v0l, v0r, v1r, v1l))
                f2 = bm_weeds.faces.new((v1l, v1r, vt))
                for f in (f1, f2):
                    f.smooth = True
                    for lp in f.loops:
                        lp[uv_w].uv = (0.5, min(1.0, max(0.0, (lp.vert.co.z - pos.z) / max(0.05, bh))))
            except ValueError:
                pass

    for z_cfg in zones or []:
        kind = str(z_cfg.get("kind") or "curb_line").lower()
        n_leaf = int(z_cfg.get("leaf_count", 18))
        n_weed = int(z_cfg.get("weed_count", 5))
        if kind == "curb_line":
            p_start = Vector(z_cfg["start"])
            p_end = Vector(z_cfg["end"])
            nrm = Vector(z_cfg.get("normal") or (0.0, -1.0, 0.0))
            nrm.z = 0.0
            nrm = nrm.normalized() if nrm.length > 1e-4 else Vector((0.0, -1.0, 0.0))
            width = float(z_cfg.get("width", 0.9))
            for _ in range(n_leaf):
                t = rng.random()
                # Concentrate fallen leaves tightly near gutter seam (exponential falloff outward)
                d = (rng.random() ** 1.6) * width
                pos = p_start.lerp(p_end, t) + nrm * d
                _add_fallen_leaf(pos, rng.uniform(0.0, 6.28), rng.uniform(0.18, 0.32))
            for _ in range(n_weed):
                t = rng.random()
                d = rng.uniform(0.02, min(0.14, width * 0.25))
                pos = p_start.lerp(p_end, t) + nrm * d
                _add_weed_tuft(pos, n_blades=rng.randint(5, 8), max_h=rng.uniform(0.24, 0.48))
        elif kind == "ring":
            center = Vector(z_cfg["center"])
            r_min = float(z_cfg.get("r_min", 1.85))
            r_max = float(z_cfg.get("r_max", 3.2))
            for _ in range(n_leaf):
                ang = rng.uniform(0.0, 2.0 * math.pi)
                rad = r_min + (rng.random() ** 1.4) * max(0.05, r_max - r_min)
                pos = center + Vector((math.cos(ang) * rad, math.sin(ang) * rad, 0.0))
                _add_fallen_leaf(pos, rng.uniform(0.0, 6.28), rng.uniform(0.18, 0.30))
            for _ in range(n_weed):
                ang = rng.uniform(0.0, 2.0 * math.pi)
                rad = r_min + rng.uniform(0.02, 0.14)
                pos = center + Vector((math.cos(ang) * rad, math.sin(ang) * rad, 0.0))
                _add_weed_tuft(pos, n_blades=rng.randint(5, 8), max_h=rng.uniform(0.20, 0.40))

    created: list[Any] = []
    if len(bm_leaves.faces) > 0:
        bmesh.ops.recalc_face_normals(bm_leaves, faces=bm_leaves.faces)
        me_fl = bpy.data.meshes.new(f"{name}_FallenLeaves")
        bm_leaves.to_mesh(me_fl)
        me_fl.materials.append(leaf_mat or build_fallen_leaf_material(style_mode=style_mode))
        ob_fl = bpy.data.objects.new(f"{name}_FallenLeaves", me_fl)
        collection.objects.link(ob_fl)
        created.append(ob_fl)
    bm_leaves.free()

    if len(bm_weeds.faces) > 0:
        bmesh.ops.recalc_face_normals(bm_weeds, faces=bm_weeds.faces)
        me_wd = bpy.data.meshes.new(f"{name}_CurbWeeds")
        bm_weeds.to_mesh(me_wd)
        me_wd.materials.append(weed_mat or build_weed_grass_material(style_mode=style_mode))
        ob_wd = bpy.data.objects.new(f"{name}_CurbWeeds", me_wd)
        collection.objects.link(ob_wd)
        created.append(ob_wd)
    bm_weeds.free()

    return created
