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



# ------------------------------------------------------------------ Multi-Biome Materials (Coastal Palm & Japanese Maple)
def build_palm_trunk_material(mat_name: str = "v4_palm_trunk", style_mode: str = "cinema_blender"):
    """Sun-bleached fibrous ringed coastal palm trunk shader (Bark scan + horizontal leaf-scar wave bands + crevice AO)."""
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
    mp.inputs["Scale"].default_value = (1.6, 1.1, 1.1)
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
        rgb.outputs[0].default_value = (0.38, 0.33, 0.27, 1.0)
        col_out = rgb.outputs[0]

    # Warm sun-bleached coastal sandy-grey palm tint
    mix_t = nt.nodes.new("ShaderNodeMix")
    mix_t.data_type = "RGBA"
    mix_t.blend_type = "MULTIPLY"
    mix_t.inputs["Factor"].default_value = 1.0
    mix_t.inputs[7].default_value = (0.76, 0.70, 0.60, 1.0)
    nt.links.new(col_out, mix_t.inputs[6])
    col_out = mix_t.outputs[2]

    # Horizontal ringed leaf-scar darkening bands driven by UV V coordinate
    wave = nt.nodes.new("ShaderNodeTexWave")
    wave.wave_type = "BANDS"
    wave.bands_direction = "Y"
    wave.inputs["Scale"].default_value = 4.6
    wave.inputs["Distortion"].default_value = 1.8
    wave.inputs["Detail"].default_value = 3.0
    nt.links.new(tc.outputs["UV"], wave.inputs["Vector"])

    ramp_w = nt.nodes.new("ShaderNodeValToRGB")
    ramp_w.color_ramp.elements[0].position = 0.18
    ramp_w.color_ramp.elements[0].color = (0.58, 0.52, 0.44, 1.0)
    ramp_w.color_ramp.elements[1].position = 0.78
    ramp_w.color_ramp.elements[1].color = (1.06, 1.03, 0.98, 1.0)
    nt.links.new(wave.outputs["Fac"], ramp_w.inputs["Fac"])

    mix_w = nt.nodes.new("ShaderNodeMix")
    mix_w.data_type = "RGBA"
    mix_w.blend_type = "MULTIPLY"
    mix_w.inputs["Factor"].default_value = 0.65
    nt.links.new(col_out, mix_w.inputs[6])
    nt.links.new(ramp_w.outputs["Color"], mix_w.inputs[7])
    col_out = mix_w.outputs[2]

    ao = nt.nodes.new("ShaderNodeAmbientOcclusion")
    ao.samples = 8
    ao.inputs["Distance"].default_value = 1.6
    nt.links.new(col_out, ao.inputs["Color"])
    mix_ao = nt.nodes.new("ShaderNodeMix")
    mix_ao.data_type = "RGBA"
    mix_ao.blend_type = "MULTIPLY"
    mix_ao.inputs["Factor"].default_value = 0.44
    nt.links.new(col_out, mix_ao.inputs[6])
    nt.links.new(ao.outputs["AO"], mix_ao.inputs[7])
    nt.links.new(mix_ao.outputs[2], bsdf.inputs["Base Color"])

    bsdf.inputs["Roughness"].default_value = 0.86

    bump = nt.nodes.new("ShaderNodeBump")
    bump.inputs["Strength"].default_value = 0.42 if style_mode != "stylized_aaa" else 0.18
    bump.inputs["Distance"].default_value = 0.05
    nt.links.new(wave.outputs["Fac"], bump.inputs["Height"])
    if maps.get("normal"):
        tn = nt.nodes.new("ShaderNodeTexImage")
        tn.image = _load(maps["normal"], True)
        nt.links.new(mp.outputs["Vector"], tn.inputs["Vector"])
        nm = nt.nodes.new("ShaderNodeNormalMap")
        nm.inputs["Strength"].default_value = 1.15 if style_mode != "stylized_aaa" else 0.50
        nt.links.new(tn.outputs["Color"], nm.inputs["Color"])
        nt.links.new(nm.outputs["Normal"], bump.inputs["Normal"])
    nt.links.new(bump.outputs["Normal"], bsdf.inputs["Normal"])
    return mat


def build_palm_frond_material(mat_name: str = "v4_palm_fronds", style_mode: str = "cinema_blender"):
    """Sunlit Mediterranean coastal palm frond shader (longitudinal chlorophyll gradient, waxy cuticle, backlit translucency)."""
    import bpy

    if mat_name in bpy.data.materials:
        return bpy.data.materials[mat_name]
    mat = bpy.data.materials.new(mat_name)
    mat.use_nodes = True
    nt = mat.node_tree
    nt.nodes.clear()
    out = nt.nodes.new("ShaderNodeOutputMaterial")

    tc = nt.nodes.new("ShaderNodeTexCoord")
    geo = nt.nodes.new("ShaderNodeNewGeometry")
    sep_uv = nt.nodes.new("ShaderNodeSeparateXYZ")
    nt.links.new(tc.outputs["UV"], sep_uv.inputs["Vector"])

    # World-space variation across fronds + base-to-tip UV gradient (warmer olive petiole -> rich emerald blade -> sunlit tips)
    n_var = nt.nodes.new("ShaderNodeTexNoise")
    n_var.inputs["Scale"].default_value = 0.24
    n_var.inputs["Detail"].default_value = 3.0
    nt.links.new(geo.outputs["Position"], n_var.inputs["Vector"])

    mix_f = nt.nodes.new("ShaderNodeMix")
    mix_f.data_type = "FLOAT"
    mix_f.inputs["Factor"].default_value = 0.35
    nt.links.new(sep_uv.outputs["Y"], mix_f.inputs["A"])
    nt.links.new(n_var.outputs["Fac"], mix_f.inputs["B"])

    ramp = nt.nodes.new("ShaderNodeValToRGB")
    ramp.color_ramp.elements[0].position = 0.08
    ramp.color_ramp.elements[0].color = (0.14, 0.22, 0.06, 1.0)  # warm olive rachis/base
    el_m = ramp.color_ramp.elements.new(0.52)
    el_m.color = (0.075, 0.24, 0.065, 1.0) if style_mode != "stylized_aaa" else (0.09, 0.32, 0.08, 1.0)
    ramp.color_ramp.elements[2].position = 0.90
    ramp.color_ramp.elements[2].color = (0.19, 0.33, 0.085, 1.0)  # sun-warmed frond tips
    nt.links.new(mix_f.outputs["Result"], ramp.inputs["Fac"])

    # Fine parallel leaf-blade venation micro-bump
    vein = nt.nodes.new("ShaderNodeTexWave")
    vein.wave_type = "BANDS"
    vein.bands_direction = "X"
    vein.inputs["Scale"].default_value = 18.0
    vein.inputs["Distortion"].default_value = 0.6
    nt.links.new(tc.outputs["UV"], vein.inputs["Vector"])

    bump = nt.nodes.new("ShaderNodeBump")
    bump.inputs["Strength"].default_value = 0.14 if style_mode != "stylized_aaa" else 0.06
    bump.inputs["Distance"].default_value = 0.015
    nt.links.new(vein.outputs["Fac"], bump.inputs["Height"])

    bsdf = nt.nodes.new("ShaderNodeBsdfPrincipled")
    bsdf.inputs["Roughness"].default_value = 0.38 if style_mode != "stylized_aaa" else 0.48
    if "Specular IOR Level" in bsdf.inputs:
        bsdf.inputs["Specular IOR Level"].default_value = 0.52
    if "Coat Weight" in bsdf.inputs and style_mode != "stylized_aaa":
        bsdf.inputs["Coat Weight"].default_value = 0.16
        if "Coat Roughness" in bsdf.inputs:
            bsdf.inputs["Coat Roughness"].default_value = 0.28
    nt.links.new(ramp.outputs["Color"], bsdf.inputs["Base Color"])
    nt.links.new(bump.outputs["Normal"], bsdf.inputs["Normal"])

    # Warm sunlit tropical backlit translucency
    hsv_tl = nt.nodes.new("ShaderNodeHueSaturation")
    hsv_tl.inputs["Hue"].default_value = 0.48
    hsv_tl.inputs["Saturation"].default_value = 1.22
    hsv_tl.inputs["Value"].default_value = 1.32
    nt.links.new(ramp.outputs["Color"], hsv_tl.inputs["Color"])

    transl = nt.nodes.new("ShaderNodeBsdfTranslucent")
    nt.links.new(hsv_tl.outputs["Color"], transl.inputs["Color"])
    nt.links.new(bump.outputs["Normal"], transl.inputs["Normal"])

    mix_sh = nt.nodes.new("ShaderNodeMixShader")
    mix_sh.inputs["Fac"].default_value = 0.34
    nt.links.new(bsdf.outputs["BSDF"], mix_sh.inputs[1])
    nt.links.new(transl.outputs["BSDF"], mix_sh.inputs[2])
    nt.links.new(mix_sh.outputs["Shader"], out.inputs["Surface"])
    return mat


def build_coastal_planter_material(mat_name: str = "v4_travertine_stone", style_mode: str = "cinema_blender"):
    """Warm sun-baked Mediterranean travertine stone planter material (prefers env_materials `travertine_stone`)."""
    import bpy

    for cand_name, cand_role in (
        (mat_name, "travertine_stone"),
        ("travertine_stone", "travertine_stone"),
        ("v4_limestone", "limestone_facade"),
    ):
        existing = _try_env_v4_material(cand_name, cand_role, style_mode=style_mode)
        if existing is not None:
            return existing

    mat = bpy.data.materials.new(mat_name)
    mat.use_nodes = True
    nt = mat.node_tree
    bsdf = next(n for n in nt.nodes if n.type == "BSDF_PRINCIPLED")
    geo = nt.nodes.new("ShaderNodeNewGeometry")
    n = nt.nodes.new("ShaderNodeTexNoise")
    n.inputs["Scale"].default_value = 3.2
    n.inputs["Detail"].default_value = 6.0
    nt.links.new(geo.outputs["Position"], n.inputs["Vector"])
    ramp = nt.nodes.new("ShaderNodeValToRGB")
    ramp.color_ramp.elements[0].position = 0.25
    ramp.color_ramp.elements[0].color = (0.64, 0.58, 0.49, 1.0)
    ramp.color_ramp.elements[1].position = 0.80
    ramp.color_ramp.elements[1].color = (0.82, 0.77, 0.67, 1.0)
    nt.links.new(n.outputs["Fac"], ramp.inputs["Fac"])
    nt.links.new(ramp.outputs["Color"], bsdf.inputs["Base Color"])
    bsdf.inputs["Roughness"].default_value = 0.68
    bump = nt.nodes.new("ShaderNodeBump")
    bump.inputs["Strength"].default_value = 0.16
    bump.inputs["Distance"].default_value = 0.02
    nt.links.new(n.outputs["Fac"], bump.inputs["Height"])
    nt.links.new(bump.outputs["Normal"], bsdf.inputs["Normal"])
    return mat


def build_coastal_soil_material(mat_name: str = "v4_coastal_planter_soil", style_mode: str = "cinema_blender"):
    """Warm coastal sandy mulch / lava-pebble soil bed material for palm planters."""
    import bpy

    if mat_name in bpy.data.materials:
        return bpy.data.materials[mat_name]
    mat = bpy.data.materials.new(mat_name)
    mat.use_nodes = True
    nt = mat.node_tree
    bsdf = next(n for n in nt.nodes if n.type == "BSDF_PRINCIPLED")
    geo = nt.nodes.new("ShaderNodeNewGeometry")

    vor = nt.nodes.new("ShaderNodeTexVoronoi")
    vor.inputs["Scale"].default_value = 16.0
    nt.links.new(geo.outputs["Position"], vor.inputs["Vector"])

    n = nt.nodes.new("ShaderNodeTexNoise")
    n.inputs["Scale"].default_value = 8.0
    n.inputs["Detail"].default_value = 7.0
    nt.links.new(geo.outputs["Position"], n.inputs["Vector"])

    mix_h = nt.nodes.new("ShaderNodeMix")
    mix_h.data_type = "FLOAT"
    mix_h.inputs["Factor"].default_value = 0.40
    nt.links.new(n.outputs["Fac"], mix_h.inputs["A"])
    nt.links.new(vor.outputs["Distance"], mix_h.inputs["B"])

    ramp = nt.nodes.new("ShaderNodeValToRGB")
    ramp.color_ramp.elements[0].position = 0.22
    ramp.color_ramp.elements[0].color = (0.12, 0.085, 0.055, 1.0)
    el_m = ramp.color_ramp.elements.new(0.58)
    el_m.color = (0.28, 0.21, 0.14, 1.0)
    ramp.color_ramp.elements[2].position = 0.86
    ramp.color_ramp.elements[2].color = (0.50, 0.42, 0.30, 1.0)  # pale sandy mulch flecks
    nt.links.new(mix_h.outputs["Result"], ramp.inputs["Fac"])
    nt.links.new(ramp.outputs["Color"], bsdf.inputs["Base Color"])
    bsdf.inputs["Roughness"].default_value = 0.84

    bump = nt.nodes.new("ShaderNodeBump")
    bump.inputs["Strength"].default_value = 0.52 if style_mode != "stylized_aaa" else 0.24
    bump.inputs["Distance"].default_value = 0.04
    nt.links.new(mix_h.outputs["Result"], bump.inputs["Height"])
    nt.links.new(bump.outputs["Normal"], bsdf.inputs["Normal"])
    return mat


def build_maple_bark_material(mat_name: str = "v4_japanese_maple_bark", style_mode: str = "cinema_blender"):
    """Smooth dark silver-brown gnarled Japanese maple bark with mossy base patina and crevice AO."""
    import bpy

    if mat_name in bpy.data.materials:
        return bpy.data.materials[mat_name]
    maps = arch_pbr.resolve_scan_maps("Bark014") or arch_pbr.resolve_scan_maps("Bark012")
    mat = bpy.data.materials.new(mat_name)
    mat.use_nodes = True
    nt = mat.node_tree
    bsdf = next(n for n in nt.nodes if n.type == "BSDF_PRINCIPLED")
    tc = nt.nodes.new("ShaderNodeTexCoord")
    geo = nt.nodes.new("ShaderNodeNewGeometry")
    mp = nt.nodes.new("ShaderNodeMapping")
    mp.inputs["Scale"].default_value = (1.5, 1.5, 1.5)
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
        rgb.outputs[0].default_value = (0.14, 0.12, 0.11, 1.0)
        col_out = rgb.outputs[0]

    # Cool dark charcoal-umbral silver-brown bark characteristic of mature Acer palmatum
    mix_t = nt.nodes.new("ShaderNodeMix")
    mix_t.data_type = "RGBA"
    mix_t.blend_type = "MULTIPLY"
    mix_t.inputs["Factor"].default_value = 1.0
    mix_t.inputs[7].default_value = (0.42, 0.39, 0.37, 1.0)
    nt.links.new(col_out, mix_t.inputs[6])
    col_out = mix_t.outputs[2]

    # Subtle green velvet moss blush on lower trunk/roots in damp courtyard
    sep = nt.nodes.new("ShaderNodeSeparateXYZ")
    nt.links.new(geo.outputs["Position"], sep.inputs["Vector"])
    n_moss = nt.nodes.new("ShaderNodeTexNoise")
    n_moss.inputs["Scale"].default_value = 1.2
    n_moss.inputs["Detail"].default_value = 4.0
    nt.links.new(geo.outputs["Position"], n_moss.inputs["Vector"])

    mr_z = nt.nodes.new("ShaderNodeMapRange")
    mr_z.clamp = True
    mr_z.inputs["From Min"].default_value = 0.25
    mr_z.inputs["From Max"].default_value = 2.8
    mr_z.inputs["To Min"].default_value = 0.45
    mr_z.inputs["To Max"].default_value = 0.0
    nt.links.new(sep.outputs["Z"], mr_z.inputs["Value"])

    mul_m = nt.nodes.new("ShaderNodeMath")
    mul_m.operation = "MULTIPLY"
    mul_m.use_clamp = True
    nt.links.new(mr_z.outputs["Result"], mul_m.inputs[0])
    nt.links.new(n_moss.outputs["Fac"], mul_m.inputs[1])

    mix_moss = nt.nodes.new("ShaderNodeMix")
    mix_moss.data_type = "RGBA"
    mix_moss.blend_type = "MIX"
    mix_moss.inputs[7].default_value = (0.09, 0.16, 0.06, 1.0)
    nt.links.new(mul_m.outputs["Value"], mix_moss.inputs["Factor"])
    nt.links.new(col_out, mix_moss.inputs[6])
    col_out = mix_moss.outputs[2]

    ao = nt.nodes.new("ShaderNodeAmbientOcclusion")
    ao.samples = 8
    ao.inputs["Distance"].default_value = 1.6
    nt.links.new(col_out, ao.inputs["Color"])
    mix_ao = nt.nodes.new("ShaderNodeMix")
    mix_ao.data_type = "RGBA"
    mix_ao.blend_type = "MULTIPLY"
    mix_ao.inputs["Factor"].default_value = 0.48
    nt.links.new(col_out, mix_ao.inputs[6])
    nt.links.new(ao.outputs["AO"], mix_ao.inputs[7])
    nt.links.new(mix_ao.outputs[2], bsdf.inputs["Base Color"])

    bsdf.inputs["Roughness"].default_value = 0.72 if style_mode != "stylized_aaa" else 0.80
    if maps.get("normal"):
        tn = nt.nodes.new("ShaderNodeTexImage")
        tn.image = _load(maps["normal"], True)
        nt.links.new(mp.outputs["Vector"], tn.inputs["Vector"])
        nm = nt.nodes.new("ShaderNodeNormalMap")
        nm.inputs["Strength"].default_value = 0.85 if style_mode != "stylized_aaa" else 0.40
        nt.links.new(tn.outputs["Color"], nm.inputs["Color"])
        nt.links.new(nm.outputs["Normal"], bsdf.inputs["Normal"])
    return mat


def build_japanese_maple_leaf_material(
    leaf_image_path: str | None = None,
    mat_name: str = "v4_japanese_maple_leaves",
    style_mode: str = "cinema_blender",
    leaf_tint: tuple[float, float, float] = (0.62, 0.10, 0.05),
):
    """Crimson-amber-russet sunlit Japanese maple foliage shader.

    Uses `env_materials.build_botanical_leaf_material(..., leaf_tint=...)` whenever a leaf sprig image
    is available (either passed explicitly or already loaded in `bpy.data.images`), with a rich
    crimson/amber backlit fallback shader when run standalone.
    """
    import bpy
    import inspect

    if mat_name in bpy.data.materials:
        return bpy.data.materials[mat_name]

    img_path = leaf_image_path
    if not img_path:
        for im in bpy.data.images:
            fp = bpy.path.abspath(im.filepath) if im.filepath else ""
            if "leaf_sprig" in im.name.lower() or "leaf_sprig" in fp.lower():
                if fp and os.path.isfile(fp):
                    img_path = fp
                    break

    if img_path and os.path.isfile(img_path):
        try:
            import env_materials  # type: ignore

            builder = getattr(env_materials, "build_botanical_leaf_material", None)
            if callable(builder):
                sig = inspect.signature(builder)
                if "leaf_tint" in sig.parameters:
                    return builder(img_path, mat_name=mat_name, style_mode=style_mode, leaf_tint=leaf_tint)
        except Exception:
            pass

    # Standalone or tint-explicit rich crimson-scarlet-amber translucent maple shader!
    mat = bpy.data.materials.new(mat_name)
    mat.use_nodes = True
    nt = mat.node_tree
    nt.nodes.clear()
    out = nt.nodes.new("ShaderNodeOutputMaterial")
    geo = nt.nodes.new("ShaderNodeNewGeometry")

    # Multi-scale world-space autumn maple palette: deep burgundy -> rich crimson -> glowing amber-russet
    n_mac = nt.nodes.new("ShaderNodeTexNoise")
    n_mac.inputs["Scale"].default_value = 0.28
    n_mac.inputs["Detail"].default_value = 3.0
    nt.links.new(geo.outputs["Position"], n_mac.inputs["Vector"])

    n_fin = nt.nodes.new("ShaderNodeTexNoise")
    n_fin.inputs["Scale"].default_value = 1.15
    nt.links.new(geo.outputs["Position"], n_fin.inputs["Vector"])

    mix_v = nt.nodes.new("ShaderNodeMix")
    mix_v.data_type = "FLOAT"
    mix_v.inputs["Factor"].default_value = 0.42
    nt.links.new(n_mac.outputs["Fac"], mix_v.inputs["A"])
    nt.links.new(n_fin.outputs["Fac"], mix_v.inputs["B"])

    ramp = nt.nodes.new("ShaderNodeValToRGB")
    ramp.color_ramp.elements[0].position = 0.18
    ramp.color_ramp.elements[0].color = (0.36 * leaf_tint[0], 0.24 * leaf_tint[1], 0.24 * leaf_tint[2], 1.0)
    el_m = ramp.color_ramp.elements.new(0.54)
    el_m.color = (leaf_tint[0], leaf_tint[1], leaf_tint[2], 1.0)
    ramp.color_ramp.elements[2].position = 0.88
    ramp.color_ramp.elements[2].color = (min(1.0, leaf_tint[0] * 1.28), min(1.0, leaf_tint[1] * 2.25), leaf_tint[2] * 0.78, 1.0)
    nt.links.new(mix_v.outputs["Result"], ramp.inputs["Fac"])
    col_out = ramp.outputs["Color"]

    tex = None
    if img_path and os.path.isfile(img_path):
        tex = nt.nodes.new("ShaderNodeTexImage")
        tex.image = bpy.data.images.load(img_path, check_existing=True)
        # Preserve vein luminance variation from the compound leaf sprite while shifting fully into crimson-amber
        bw = nt.nodes.new("ShaderNodeRGBToBW")
        nt.links.new(tex.outputs["Color"], bw.inputs["Color"])
        mr_lum = nt.nodes.new("ShaderNodeMapRange")
        mr_lum.clamp = True
        mr_lum.inputs["From Min"].default_value = 0.08
        mr_lum.inputs["From Max"].default_value = 0.55
        mr_lum.inputs["To Min"].default_value = 0.62
        mr_lum.inputs["To Max"].default_value = 1.24
        nt.links.new(bw.outputs["Val"], mr_lum.inputs["Value"])
        mix_l = nt.nodes.new("ShaderNodeMix")
        mix_l.data_type = "RGBA"
        mix_l.blend_type = "MULTIPLY"
        mix_l.inputs["Factor"].default_value = 1.0
        nt.links.new(col_out, mix_l.inputs[6])
        nt.links.new(mr_lum.outputs["Result"], mix_l.inputs[7])
        col_out = mix_l.outputs[2]

    bsdf = nt.nodes.new("ShaderNodeBsdfPrincipled")
    bsdf.inputs["Roughness"].default_value = 0.40
    if "Coat Weight" in bsdf.inputs and style_mode != "stylized_aaa":
        bsdf.inputs["Coat Weight"].default_value = 0.14
        if "Coat Roughness" in bsdf.inputs:
            bsdf.inputs["Coat Roughness"].default_value = 0.30
    nt.links.new(col_out, bsdf.inputs["Base Color"])

    # Glowing backlit crimson-amber lantern/sunlight translucency
    hsv_tl = nt.nodes.new("ShaderNodeHueSaturation")
    hsv_tl.inputs["Saturation"].default_value = 1.20
    hsv_tl.inputs["Value"].default_value = 1.45
    nt.links.new(col_out, hsv_tl.inputs["Color"])

    transl = nt.nodes.new("ShaderNodeBsdfTranslucent")
    nt.links.new(hsv_tl.outputs["Color"], transl.inputs["Color"])

    mix_tl = nt.nodes.new("ShaderNodeMixShader")
    mix_tl.inputs["Fac"].default_value = 0.40
    nt.links.new(bsdf.outputs["BSDF"], mix_tl.inputs[1])
    nt.links.new(transl.outputs["BSDF"], mix_tl.inputs[2])

    if tex is not None:
        transp = nt.nodes.new("ShaderNodeBsdfTransparent")
        mix_a = nt.nodes.new("ShaderNodeMixShader")
        nt.links.new(tex.outputs["Alpha"], mix_a.inputs["Fac"])
        nt.links.new(transp.outputs["BSDF"], mix_a.inputs[1])
        nt.links.new(mix_tl.outputs["Shader"], mix_a.inputs[2])
        nt.links.new(mix_a.outputs["Shader"], out.inputs["Surface"])
    else:
        nt.links.new(mix_tl.outputs["Shader"], out.inputs["Surface"])
    return mat


def build_dark_stone_planter_material(mat_name: str = "v4_dark_stone_planter", style_mode: str = "cinema_blender"):
    """Dark dressed basalt/slate Japanese courtyard planter stonework material."""
    import bpy

    for cand_name, cand_role in (
        (mat_name, "roof_tile_slate"),
        ("v4_granite_curb", "granite_curb"),
    ):
        if cand_name == "v4_granite_curb":
            break
        existing = _try_env_v4_material(cand_name, cand_role, style_mode=style_mode)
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
    n.inputs["Scale"].default_value = 5.5
    n.inputs["Detail"].default_value = 7.0
    n.inputs["Roughness"].default_value = 0.70
    nt.links.new(geo.outputs["Position"], n.inputs["Vector"])
    ramp = nt.nodes.new("ShaderNodeValToRGB")
    ramp.color_ramp.elements[0].position = 0.25
    ramp.color_ramp.elements[0].color = (0.09, 0.095, 0.105, 1.0)
    ramp.color_ramp.elements[1].position = 0.78
    ramp.color_ramp.elements[1].color = (0.20, 0.205, 0.215, 1.0)
    nt.links.new(n.outputs["Fac"], ramp.inputs["Fac"])
    nt.links.new(ramp.outputs["Color"], bsdf.inputs["Base Color"])
    bsdf.inputs["Roughness"].default_value = 0.52 if style_mode != "stylized_aaa" else 0.68
    bump = nt.nodes.new("ShaderNodeBump")
    bump.inputs["Strength"].default_value = 0.26
    bump.inputs["Distance"].default_value = 0.03
    nt.links.new(n.outputs["Fac"], bump.inputs["Height"])
    nt.links.new(bump.outputs["Normal"], bsdf.inputs["Normal"])
    return mat


def build_mossy_soil_material(mat_name: str = "v4_mossy_courtyard_soil", style_mode: str = "cinema_blender"):
    """Rich damp Japanese courtyard humus soil patched with velvet-green garden moss."""
    import bpy

    if mat_name in bpy.data.materials:
        return bpy.data.materials[mat_name]
    mat = bpy.data.materials.new(mat_name)
    mat.use_nodes = True
    nt = mat.node_tree
    bsdf = next(n for n in nt.nodes if n.type == "BSDF_PRINCIPLED")
    geo = nt.nodes.new("ShaderNodeNewGeometry")

    n_moss = nt.nodes.new("ShaderNodeTexNoise")
    n_moss.inputs["Scale"].default_value = 1.65
    n_moss.inputs["Detail"].default_value = 6.0
    n_moss.inputs["Roughness"].default_value = 0.68
    nt.links.new(geo.outputs["Position"], n_moss.inputs["Vector"])

    n_fin = nt.nodes.new("ShaderNodeTexNoise")
    n_fin.inputs["Scale"].default_value = 12.0
    n_fin.inputs["Detail"].default_value = 8.0
    nt.links.new(geo.outputs["Position"], n_fin.inputs["Vector"])

    ramp = nt.nodes.new("ShaderNodeValToRGB")
    ramp.color_ramp.elements[0].position = 0.30
    ramp.color_ramp.elements[0].color = (0.042, 0.030, 0.022, 1.0)  # damp dark courtyard soil
    el_m = ramp.color_ramp.elements.new(0.56)
    el_m.color = (0.065, 0.115, 0.040, 1.0)  # deep shade moss
    ramp.color_ramp.elements[2].position = 0.78
    ramp.color_ramp.elements[2].color = (0.115, 0.215, 0.058, 1.0)  # lush Japanese garden moss
    nt.links.new(n_moss.outputs["Fac"], ramp.inputs["Fac"])

    ao = nt.nodes.new("ShaderNodeAmbientOcclusion")
    ao.samples = 8
    ao.inputs["Distance"].default_value = 1.1
    nt.links.new(ramp.outputs["Color"], ao.inputs["Color"])
    mix_ao = nt.nodes.new("ShaderNodeMix")
    mix_ao.data_type = "RGBA"
    mix_ao.blend_type = "MULTIPLY"
    mix_ao.inputs["Factor"].default_value = 0.50
    nt.links.new(ramp.outputs["Color"], mix_ao.inputs[6])
    nt.links.new(ao.outputs["AO"], mix_ao.inputs[7])
    nt.links.new(mix_ao.outputs[2], bsdf.inputs["Base Color"])

    bsdf.inputs["Roughness"].default_value = 0.78
    bump = nt.nodes.new("ShaderNodeBump")
    bump.inputs["Strength"].default_value = 0.58 if style_mode != "stylized_aaa" else 0.24
    bump.inputs["Distance"].default_value = 0.04
    nt.links.new(n_fin.outputs["Fac"], bump.inputs["Height"])
    nt.links.new(bump.outputs["Normal"], bsdf.inputs["Normal"])
    return mat


# ------------------------------------------------------------------ Coastal Palm Builder
def _build_octagonal_coastal_planter(
    name: str,
    origin: tuple[float, float, float],
    r_outer: float,
    curb_h: float,
    pit_mat,
    soil_mat,
    grass_mat,
    collection,
    rng: random.Random,
):
    """Build a beveled octagonal travertine coastal planter with recessed sandy soil mound, pebbles, and dune-grass accents."""
    import bmesh
    import bpy
    from mathutils import Euler, Matrix, Vector

    bm = bmesh.new()
    uv = bm.loops.layers.uv.verify()

    n_sides = 8
    rim_w = 0.38
    r_in = max(1.15, r_outer - rim_w)
    z_bot = -0.08
    z_soil_edge = curb_h * 0.56
    z_soil_peak = curb_h * 0.78

    # 1. 8 cut & beveled octagonal travertine curb blocks with stepped top coping lip!
    for i in range(n_sides):
        a0 = 2.0 * math.pi * (i / n_sides) + (math.pi / n_sides)
        a1 = 2.0 * math.pi * ((i + 1) / n_sides) + (math.pi / n_sides)
        am = 0.5 * (a0 + a1)
        # Side chord length (slight 0.018 seam gap between stone coping blocks)
        seg_len = 2.0 * r_outer * math.sin(math.pi / n_sides) - 0.022
        r_mid = 0.5 * (r_in + r_outer) * math.cos(math.pi / n_sides)
        # Main travertine curb body
        tm_body = (
            Matrix.Translation((math.cos(am) * r_mid, math.sin(am) * r_mid, 0.5 * (z_bot + curb_h - 0.08)))
            @ Matrix.Rotation(am, 4, "Z")
            @ Matrix.Diagonal((rim_w, seg_len, (curb_h - 0.08) - z_bot, 1.0))
        )
        res_b = bmesh.ops.create_cube(bm, size=1.0, matrix=tm_body)
        edges_b = list({e for v in res_b["verts"] for e in v.link_edges})
        faces_b = list({f for v in res_b["verts"] for f in v.link_faces})
        bev_b = bmesh.ops.bevel(bm, geom=edges_b, offset=0.018, segments=1, profile=0.5, affect="EDGES", clamp_overlap=True)
        faces_b = [f for f in (set(faces_b) | set(bev_b.get("faces", []))) if f.is_valid]
        for f in faces_b:
            f.material_index = 0
            f.smooth = False
        _assign_box_uvs_faces(faces_b, uv, tile=4.2)

        # Slightly overhanging beveled travertine cap coping stone (+0.04 overhang on outer/inner rim)
        tm_cap = (
            Matrix.Translation((math.cos(am) * r_mid, math.sin(am) * r_mid, curb_h - 0.04))
            @ Matrix.Rotation(am, 4, "Z")
            @ Matrix.Diagonal((rim_w + 0.07, seg_len + 0.01, 0.085, 1.0))
        )
        res_c = bmesh.ops.create_cube(bm, size=1.0, matrix=tm_cap)
        edges_c = list({e for v in res_c["verts"] for e in v.link_edges})
        faces_c = list({f for v in res_c["verts"] for f in v.link_faces})
        bev_c = bmesh.ops.bevel(bm, geom=edges_c, offset=0.018, segments=1, profile=0.5, affect="EDGES", clamp_overlap=True)
        faces_c = [f for f in (set(faces_c) | set(bev_c.get("faces", []))) if f.is_valid]
        for f in faces_c:
            f.material_index = 0
            f.smooth = False
        _assign_box_uvs_faces(faces_c, uv, tile=4.2)

    # 2. Recessed organic sandy soil / mulch mound inside the octagonal planter
    n_rad = 6
    n_ang = 16
    ph1 = rng.uniform(0.0, 6.28)
    ph2 = rng.uniform(0.0, 6.28)

    def _soil_z(x: float, y: float) -> float:
        r = math.hypot(x, y)
        mound = math.exp(-((r / max(0.65, r_in * 0.62)) ** 2))
        lump = 0.014 * math.sin(x * 4.2 + ph1) * math.cos(y * 4.5 + ph2)
        return z_soil_edge + (z_soil_peak - z_soil_edge) * mound + lump

    v_center = bm.verts.new((0.0, 0.0, _soil_z(0.0, 0.0)))
    rings = []
    for ir in range(1, n_rad + 1):
        tr = ir / n_rad
        rad = (r_in + 0.05) * tr
        ring = []
        for ia in range(n_ang):
            a = 2.0 * math.pi * (ia / n_ang)
            x, y = math.cos(a) * rad, math.sin(a) * rad
            ring.append(bm.verts.new((x, y, _soil_z(x, y))))
        rings.append(ring)

    for ia in range(n_ang):
        ian = (ia + 1) % n_ang
        try:
            f = bm.faces.new((v_center, rings[0][ia], rings[0][ian]))
            f.smooth = True
            f.material_index = 1
            for lp in f.loops:
                lp[uv].uv = (lp.vert.co.x * 0.55, lp.vert.co.y * 0.55)
        except ValueError:
            pass
    for r0, r1 in zip(rings[:-1], rings[1:]):
        for ia in range(n_ang):
            ian = (ia + 1) % n_ang
            try:
                f = bm.faces.new((r0[ia], r1[ia], r1[ian], r0[ian]))
                f.smooth = True
                f.material_index = 1
                for lp in f.loops:
                    lp[uv].uv = (lp.vert.co.x * 0.55, lp.vert.co.y * 0.55)
            except ValueError:
                pass

    # Smooth coastal lava/river pebbles nestled in the sandy mulch
    for _ in range(16):
        a = rng.uniform(0.0, 2.0 * math.pi)
        rad = rng.uniform(0.75, r_in * 0.84)
        px, py = math.cos(a) * rad, math.sin(a) * rad
        pz = _soil_z(px, py) + 0.015
        tm = (
            Matrix.Translation((px, py, pz))
            @ Euler((rng.uniform(-0.3, 0.3), rng.uniform(-0.3, 0.3), rng.uniform(0.0, 6.28)), "XYZ").to_matrix().to_4x4()
            @ Matrix.Diagonal((rng.uniform(0.11, 0.22), rng.uniform(0.08, 0.16), rng.uniform(0.05, 0.10), 1.0))
        )
        res_p = bmesh.ops.create_icosphere(bm, subdivisions=1, radius=0.5, matrix=tm)
        p_faces = list({f for v in res_p["verts"] for f in v.link_faces})
        for f in p_faces:
            f.material_index = 0
            f.smooth = True
        _assign_box_uvs_faces(p_faces, uv, tile=2.0)

    # 6 low ornamental coastal dune-grass / spiky resort accent tufts around inner planter rim
    for gi in range(6):
        ga = (2.0 * math.pi * gi / 6.0) + rng.uniform(-0.28, 0.28)
        grad = r_in * rng.uniform(0.56, 0.78)
        gx, gy = math.cos(ga) * grad, math.sin(ga) * grad
        gz = _soil_z(gx, gy) - 0.01
        for bi in range(8):
            ba = (2.0 * math.pi * bi / 8.0) + rng.uniform(-0.32, 0.32)
            bh = rng.uniform(0.45, 0.92)
            bw = rng.uniform(0.036, 0.056)
            lean = rng.uniform(0.32, 0.65) * bh
            ca, sa = math.cos(ba), math.sin(ba)
            tx, ty = -sa * bw, ca * bw
            p0l = Vector((gx - tx, gy - ty, gz))
            p0r = Vector((gx + tx, gy + ty, gz))
            p1l = Vector((gx + ca * lean * 0.48 - tx * 0.62, gy + sa * lean * 0.48 - ty * 0.62, gz + bh * 0.58))
            p1r = Vector((gx + ca * lean * 0.48 + tx * 0.62, gy + sa * lean * 0.48 + ty * 0.62, gz + bh * 0.58))
            ptip = Vector((gx + ca * lean, gy + sa * lean, gz + bh * 0.88))
            v0l, v0r = bm.verts.new(p0l), bm.verts.new(p0r)
            v1l, v1r = bm.verts.new(p1l), bm.verts.new(p1r)
            vt = bm.verts.new(ptip)
            try:
                f1 = bm.faces.new((v0l, v0r, v1r, v1l))
                f2 = bm.faces.new((v1l, v1r, vt))
                for f in (f1, f2):
                    f.smooth = True
                    f.material_index = 2
                    for lp in f.loops:
                        lp[uv].uv = (0.5, min(1.0, max(0.0, (lp.vert.co.z - gz) / max(0.1, bh))))
            except ValueError:
                pass

    bmesh.ops.recalc_face_normals(bm, faces=bm.faces)
    me = bpy.data.meshes.new(f"{name}_Planter")
    bm.to_mesh(me)
    bm.free()
    me.materials.append(pit_mat)
    me.materials.append(soil_mat)
    me.materials.append(grass_mat)
    ob = bpy.data.objects.new(f"{name}_Planter", me)
    ob.location = origin
    collection.objects.link(ob)
    return ob, z_soil_peak


def build_coastal_palm(
    name: str,
    origin: tuple[float, float, float],
    height: float,
    collection,
    trunk_mat=None,
    frond_mat=None,
    pit_mat=None,
    soil_mat=None,
    seed: int = 17,
    add_planter: bool = True,
    style_mode: str = "cinema_blender",
) -> list[Any]:
    """Generate a sculpted coastal date/coconut palm with graceful curved ringed fibrous trunk,
    swollen crownshaft, 15-18 arching 3D pinnate palm fronds in 3 vertical tiers, and optional
    beveled travertine coastal planter with sandy mulch & coastal dune grass."""
    import bmesh
    import bpy
    from mathutils import Matrix, Vector

    rng = random.Random(seed)
    h_scale = max(0.55, height / 24.0)
    trunk_h = height * rng.uniform(0.76, 0.84)
    r_base = max(0.50, height * 0.032)
    r_top = r_base * rng.uniform(0.46, 0.54)

    t_mat = trunk_mat or build_palm_trunk_material(style_mode=style_mode)
    f_mat = frond_mat or build_palm_frond_material(style_mode=style_mode)

    created: list[Any] = []
    z_start = -0.22
    if add_planter:
        p_mat = pit_mat or build_coastal_planter_material(style_mode=style_mode)
        s_mat = soil_mat or build_coastal_soil_material(style_mode=style_mode)
        g_mat = build_weed_grass_material("v4_coastal_dune_grass", style_mode=style_mode)
        ob_planter, z_soil_peak = _build_octagonal_coastal_planter(
            name=name,
            origin=origin,
            r_outer=max(2.15, 2.35 * min(1.15, h_scale)),
            curb_h=0.48,
            pit_mat=p_mat,
            soil_mat=s_mat,
            grass_mat=g_mat,
            collection=collection,
            rng=rng,
        )
        created.append(ob_planter)
        z_start = max(0.04, z_soil_peak - 0.14)

    # 1. Curved, ringed/segmented fibrous palm trunk + swollen crownshaft
    bm_trunk = bmesh.new()
    uv_trunk = bm_trunk.loops.layers.uv.verify()

    lean_az = rng.uniform(0.0, 2.0 * math.pi)
    dx, dy = math.cos(lean_az), math.sin(lean_az)
    lean_amp = rng.uniform(1.35, 2.85) * h_scale
    s_bend = rng.uniform(-0.65, 0.65) * h_scale
    ctrl = [
        Vector((0.0, 0.0, z_start)),
        Vector((dx * lean_amp * 0.42 - dy * s_bend * 0.35, dy * lean_amp * 0.42 + dx * s_bend * 0.35, z_start + trunk_h * 0.34)),
        Vector((dx * lean_amp * 0.92 + dy * s_bend * 0.25, dy * lean_amp * 0.92 - dx * s_bend * 0.25, z_start + trunk_h * 0.72)),
        Vector((dx * lean_amp * 1.04, dy * lean_amp * 1.04, z_start + trunk_h)),
    ]
    pts = _sample_spline(ctrl, steps_per_seg=13)  # ~40 rings for crisp sculpted leaf-scar bands!
    n_pts = len(pts)
    segs = 14
    n_rings = max(18, int(round(trunk_h * 1.05)))

    tangents = []
    arc_lens = [0.0]
    for i in range(n_pts):
        if i > 0:
            arc_lens.append(arc_lens[-1] + (pts[i] - pts[i - 1]).length)
        if i == 0:
            d = (pts[1] - pts[0]).normalized()
        elif i == n_pts - 1:
            d = (pts[-1] - pts[-2]).normalized()
        else:
            d = (pts[i + 1] - pts[i - 1]).normalized()
        tangents.append(d)

    d0 = tangents[0]
    ref = Vector((0.0, 0.0, 1.0)) if abs(d0.z) < 0.90 else Vector((1.0, 0.0, 0.0))
    u = d0.cross(ref).normalized()
    v = d0.cross(u).normalized()

    rings = []
    for i, p in enumerate(pts):
        if i > 0:
            rot_q = tangents[i - 1].rotation_difference(tangents[i])
            u = (rot_q @ u).normalized()
            v = tangents[i].cross(u).normalized()
            u = v.cross(tangents[i]).normalized()
        t = i / max(1, n_pts - 1)
        # Sleek coastal palm taper + swollen fibrous root collar + swollen crownshaft heart at apex
        rad = r_top + (r_base - r_top) * ((1.0 - t) ** 0.76)
        if t < 0.14:
            ft = (1.0 - t / 0.14) ** 2.0
            rad *= 1.0 + 0.36 * ft
        # Sculpted leaf-scar horizontal rings along trunk (0.08..0.88)
        scar_ridge = 0.0
        if 0.06 <= t <= 0.88:
            phase_r = (t * n_rings) % 1.0
            # Sawtooth-like overlapping leaf-base band profile
            scar_ridge = 0.075 * math.sin(phase_r * math.pi)
        # Swollen diamond-boot crownshaft directly beneath frond crown (0.86..1.00)
        if t > 0.86:
            ct = (t - 0.86) / 0.14
            crown_bulge = math.sin(ct * math.pi) * 0.28 - (ct ** 2.2) * 0.24
            rad *= 1.0 + crown_bulge

        ring = []
        for s in range(segs):
            ang = 2.0 * math.pi * (s / segs)
            diamond = 0.032 * math.cos(7.0 * ang + t * n_rings * 1.8) if t > 0.10 else 0.0
            r_loc = rad * (1.0 + scar_ridge + diamond)
            co = p + (u * math.cos(ang) + v * math.sin(ang)) * r_loc
            ring.append(bm_trunk.verts.new(co))
        rings.append((ring, arc_lens[i] * 0.45))

    for (r0, v0), (r1, v1) in zip(rings[:-1], rings[1:]):
        for s in range(segs):
            sn = (s + 1) % segs
            try:
                f = bm_trunk.faces.new((r0[s], r0[sn], r1[sn], r1[s]))
                f.smooth = True
                f.loops[0][uv_trunk].uv = (s / segs, v0)
                f.loops[1][uv_trunk].uv = ((s + 1) / segs, v0)
                f.loops[2][uv_trunk].uv = ((s + 1) / segs, v1)
                f.loops[3][uv_trunk].uv = (s / segs, v1)
            except ValueError:
                pass

    # Cap crown apex cleanly
    apex_pos = pts[-1] + tangents[-1] * (r_top * 0.65)
    v_apex = bm_trunk.verts.new(apex_pos)
    for s in range(segs):
        sn = (s + 1) % segs
        try:
            f = bm_trunk.faces.new((rings[-1][0][s], rings[-1][0][sn], v_apex))
            f.smooth = True
            for lp in f.loops:
                lp[uv_trunk].uv = (0.5, rings[-1][1])
        except ValueError:
            pass

    # Subtle cluster of 4 coastal coconuts/drupes tucked right beneath the crownshaft
    crown_base = pts[-2]
    for ci in range(4):
        ca = (2.0 * math.pi * ci / 4.0) + rng.uniform(-0.35, 0.35)
        c_pos = crown_base + Vector((math.cos(ca) * (r_top * 1.15), math.sin(ca) * (r_top * 1.15), -r_top * 0.45))
        tm_c = Matrix.Translation(c_pos) @ Matrix.Diagonal((0.36 * h_scale, 0.36 * h_scale, 0.44 * h_scale, 1.0))
        res_c = bmesh.ops.create_icosphere(bm_trunk, subdivisions=1, radius=0.5, matrix=tm_c)
        for f in {f for v in res_c["verts"] for f in v.link_faces}:
            f.smooth = True

    bmesh.ops.recalc_face_normals(bm_trunk, faces=bm_trunk.faces)
    me_t = bpy.data.meshes.new(f"{name}_Trunk")
    bm_trunk.to_mesh(me_t)
    bm_trunk.free()
    me_t.materials.append(t_mat)
    ob_t = bpy.data.objects.new(f"{name}_Trunk", me_t)
    ob_t.location = origin
    collection.objects.link(ob_t)

    # 2. 18 lush gracefully arching 3D pinnate palm fronds in 3 vertical tiers!
    bm_frond = bmesh.new()
    uv_frond = bm_frond.loops.layers.uv.verify()

    crown_origin = pts[-1]
    base_az = rng.uniform(0.0, 2.0 * math.pi)
    # (tier_count, elev_range, len_mul_range, drop_mul_range, z_off, leaflet_len_mul)
    tiers = [
        (6, (0.14, 0.36), (0.88, 1.06), (0.56, 0.78), -0.18 * h_scale, 1.02),  # lower drooping fronds
        (7, (0.48, 0.84), (0.96, 1.16), (0.40, 0.58), 0.04 * h_scale, 1.08),   # majestic mid-arch fronds
        (5, (1.00, 1.32), (0.68, 0.86), (0.18, 0.34), 0.24 * h_scale, 0.86),   # upright young crown shoots
    ]
    base_frond_len = height * rng.uniform(0.32, 0.38)

    for ti, (n_f, el_rng, len_rng, drop_rng, z_off, lf_mul) in enumerate(tiers):
        tier_az_off = base_az + ti * 0.48
        for fi in range(n_f):
            az = tier_az_off + (2.0 * math.pi * fi / n_f) + rng.uniform(-0.20, 0.20)
            elev = rng.uniform(*el_rng)
            flen = base_frond_len * rng.uniform(*len_rng)
            drop = flen * rng.uniform(*drop_rng)
            roll_frond = rng.uniform(-0.22, 0.22)

            ca, sa = math.cos(az), math.sin(az)
            fwd_h = Vector((ca, sa, 0.0))
            side_h = Vector((-sa, ca, 0.0))
            p_start = crown_origin + Vector((ca * (r_top * 0.45), sa * (r_top * 0.45), z_off))

            # Build smooth arching frond rachis spine (9 points)
            n_sp = 9
            spine_pts = []
            for k in range(n_sp):
                tk = k / (n_sp - 1)
                # Horizontal reach + initial upward arch + parabolic tip droop
                r_dist = flen * (tk ** 0.92) * math.cos(elev * (1.0 - 0.55 * tk))
                z_val = flen * math.sin(elev) * (tk * (1.0 - 0.32 * tk)) - drop * (tk ** 2.15)
                sway = math.sin(tk * math.pi) * rng.uniform(-0.08, 0.08) * flen * 0.15
                spine_pts.append(p_start + fwd_h * r_dist + side_h * sway + Vector((0.0, 0.0, z_val)))

            # Tapered 4-sided curved woody central rachis stem
            _add_smooth_tube(
                bm_frond,
                uv_frond,
                spine_pts,
                r_start=0.075 * h_scale,
                r_end=0.012 * h_scale,
                segs=4,
                taper_power=0.90,
                cap_tip=True,
                mat_index=0,
            )

            # Dense overlapping paired V-shaped pointed green leaflets along both sides of the rachis!
            n_pairs = 24
            max_lf_len = flen * 0.30 * lf_mul
            for pi in range(n_pairs):
                tf = 0.11 + 0.87 * (pi / max(1, n_pairs - 1))
                # Interpolate position and tangent along curved rachis
                idx_f = tf * (n_sp - 1)
                i0 = min(n_sp - 2, int(math.floor(idx_f)))
                frac = idx_f - i0
                base_p = spine_pts[i0].lerp(spine_pts[i0 + 1], frac)
                sp_tan = (spine_pts[i0 + 1] - spine_pts[i0]).normalized()
                sp_side = sp_tan.cross(Vector((0.0, 0.0, 1.0)))
                if sp_side.length < 1e-4:
                    sp_side = side_h.copy()
                else:
                    sp_side.normalize()
                sp_up = sp_side.cross(sp_tan).normalized()
                # Subtle roll variation along frond
                sp_side = (sp_side * math.cos(roll_frond) + sp_up * math.sin(roll_frond)).normalized()
                sp_up = sp_side.cross(sp_tan).normalized()

                env = math.sin(max(0.05, min(0.98, (tf - 0.06) / 0.94)) * math.pi) ** 0.62
                lf_len = max(0.40 * h_scale, max_lf_len * env * rng.uniform(0.90, 1.12))
                lf_w = max(0.095 * h_scale, lf_len * 0.142)

                for side_s in (-1.0, 1.0):
                    # Angled forward along rachis + lifted into V-dihedral + natural outward gravity droop!
                    s_vec = sp_side * side_s
                    dir_out = (
                        s_vec * 0.72
                        + sp_tan * rng.uniform(0.46, 0.62)
                        + sp_up * rng.uniform(0.28, 0.44)
                    ).normalized()
                    w_vec = sp_tan * (lf_w * 0.5)
                    droop_v = Vector((0.0, 0.0, -lf_len * rng.uniform(0.28, 0.48)))

                    # 5-vert arched lance-shaped pointed leaflet (3 tris, zero flat card artifacts!)
                    p0 = base_p + s_vec * (0.02 * h_scale)
                    pm = p0 + dir_out * (lf_len * 0.52) + droop_v * 0.25 + sp_up * (lf_len * 0.06)
                    pt = p0 + dir_out * lf_len + droop_v

                    v0a = bm_frond.verts.new(p0 - w_vec * 0.65)
                    v0b = bm_frond.verts.new(p0 + w_vec * 0.65)
                    vma = bm_frond.verts.new(pm - w_vec)
                    vmb = bm_frond.verts.new(pm + w_vec)
                    vt = bm_frond.verts.new(pt)
                    try:
                        f1 = bm_frond.faces.new((v0a, v0b, vmb, vma))
                        f2 = bm_frond.faces.new((vma, vmb, vt))
                        f1.smooth = True
                        f2.smooth = True
                        f1.loops[0][uv_frond].uv = (0.0, tf * 0.5)
                        f1.loops[1][uv_frond].uv = (1.0, tf * 0.5)
                        f1.loops[2][uv_frond].uv = (1.0, min(1.0, tf * 0.5 + 0.35))
                        f1.loops[3][uv_frond].uv = (0.0, min(1.0, tf * 0.5 + 0.35))
                        f2.loops[0][uv_frond].uv = (0.0, min(1.0, tf * 0.5 + 0.35))
                        f2.loops[1][uv_frond].uv = (1.0, min(1.0, tf * 0.5 + 0.35))
                        f2.loops[2][uv_frond].uv = (0.5, 1.0)
                    except ValueError:
                        pass

    bmesh.ops.recalc_face_normals(bm_frond, faces=bm_frond.faces)
    me_f = bpy.data.meshes.new(f"{name}_Canopy")
    bm_frond.to_mesh(me_f)
    bm_frond.free()
    me_f.materials.append(f_mat)
    ob_f = bpy.data.objects.new(f"{name}_Canopy", me_f)
    ob_f.location = origin
    collection.objects.link(ob_f)

    return [ob_t, ob_f, *created]


# ------------------------------------------------------------------ Japanese Courtyard Maple Builder
def _build_courtyard_stone_planter(
    name: str,
    origin: tuple[float, float, float],
    planter_size: float,
    curb_h: float,
    curb_mat,
    soil_mat,
    leaf_mat,
    collection,
    rng: random.Random,
):
    """Build a dark dressed-stone Japanese courtyard planter with mossy garden soil, river boulders & fallen crimson leaves."""
    import bmesh
    import bpy
    from mathutils import Euler, Matrix, Vector

    bm = bmesh.new()
    uv = bm.loops.layers.uv.verify()

    half = max(1.55, planter_size * 0.5)
    rim_w = 0.34
    half_in = half - rim_w
    z_bot = -0.06
    z_soil_edge = curb_h * 0.52
    z_soil_peak = curb_h * 0.80
    gap = 0.018

    # 1. 8 dark dressed-stone courtyard kerb blocks with crisp beveled top edges
    for sy in (-1.0, 1.0):
        y0 = half_in if sy > 0 else -half
        y1 = half if sy > 0 else -half_in
        _add_beveled_box(bm, uv, -half, -gap * 0.5, y0, y1, z_bot, curb_h, bevel=0.025, segments=1, mat_index=0, tile=4.0)
        _add_beveled_box(bm, uv, gap * 0.5, half, y0, y1, z_bot, curb_h, bevel=0.025, segments=1, mat_index=0, tile=4.0)
    for sx in (-1.0, 1.0):
        x0 = half_in if sx > 0 else -half
        x1 = half if sx > 0 else -half_in
        _add_beveled_box(bm, uv, x0, x1, -half_in + gap, -gap * 0.5, z_bot, curb_h, bevel=0.025, segments=1, mat_index=0, tile=4.0)
        _add_beveled_box(bm, uv, x0, x1, gap * 0.5, half_in - gap, z_bot, curb_h, bevel=0.025, segments=1, mat_index=0, tile=4.0)

    # 2. Recessed mossy dark garden soil mound (12x12 smooth organic terrain)
    gn = 12
    span = half_in + 0.03
    ph1 = rng.uniform(0.0, 6.28)
    ph2 = rng.uniform(0.0, 6.28)

    def _soil_z(x: float, y: float) -> float:
        r = math.hypot(x, y)
        mound = math.exp(-((r / max(0.65, half_in * 0.64)) ** 2))
        lump = 0.018 * math.sin(x * 3.8 + ph1) * math.cos(y * 4.1 + ph2) + 0.008 * math.sin((x - y) * 7.2)
        return z_soil_edge + (z_soil_peak - z_soil_edge) * mound + lump

    grid = []
    for iy in range(gn + 1):
        y = -span + 2.0 * span * (iy / gn)
        row = []
        for ix in range(gn + 1):
            x = -span + 2.0 * span * (ix / gn)
            row.append(bm.verts.new((x, y, _soil_z(x, y))))
        grid.append(row)

    for iy in range(gn):
        for ix in range(gn):
            try:
                f = bm.faces.new((grid[iy][ix], grid[iy][ix + 1], grid[iy + 1][ix + 1], grid[iy + 1][ix]))
                f.smooth = True
                f.material_index = 1
                for lp in f.loops:
                    lp[uv].uv = (lp.vert.co.x * 0.65, lp.vert.co.y * 0.65)
            except ValueError:
                pass

    # 3. 3 sculpted dark Zen garden river boulders nestled organically in the moss beside the maple roots
    for bi in range(3):
        ba = (2.0 * math.pi * bi / 3.0) + rng.uniform(-0.35, 0.35)
        brad = rng.uniform(0.75, half_in * 0.68)
        bx, by = math.cos(ba) * brad, math.sin(ba) * brad
        bz = _soil_z(bx, by) + 0.04
        sx = rng.uniform(0.42, 0.68)
        sy = rng.uniform(0.32, 0.54)
        sz = rng.uniform(0.20, 0.34)
        tm = (
            Matrix.Translation((bx, by, bz))
            @ Euler((rng.uniform(-0.18, 0.18), rng.uniform(-0.18, 0.18), rng.uniform(0.0, 6.28)), "XYZ").to_matrix().to_4x4()
            @ Matrix.Diagonal((sx, sy, sz, 1.0))
        )
        res_r = bmesh.ops.create_icosphere(bm, subdivisions=2, radius=0.5, matrix=tm)
        r_faces = list({f for v in res_r["verts"] for f in v.link_faces})
        for f in r_faces:
            f.material_index = 0
            f.smooth = True
        _assign_box_uvs_faces(r_faces, uv, tile=2.5)

    # 4. 16 scattered fallen crimson maple leaves resting on the moss & stone rim
    for _ in range(16):
        lx = rng.uniform(-half_in * 0.90, half_in * 0.90)
        ly = rng.uniform(-half_in * 0.90, half_in * 0.90)
        lz = _soil_z(lx, ly) + 0.015
        yaw = rng.uniform(0.0, 6.28)
        sz = rng.uniform(0.18, 0.30)
        tm = Matrix.Translation((lx, ly, lz)) @ Euler((rng.uniform(-0.12, 0.12), rng.uniform(-0.12, 0.12), yaw), "XYZ").to_matrix().to_4x4()
        w = sz * 0.38
        curl = sz * 0.10
        pts = [
            Vector((0.0, 0.0, 0.01)),
            Vector((-w, sz * 0.38, 0.01 + curl)),
            Vector((0.0, sz * 0.44, 0.008)),
            Vector((w, sz * 0.38, 0.01 + curl)),
            Vector((0.0, sz, 0.012 + curl)),
        ]
        vs = [bm.verts.new(tm @ p) for p in pts]
        for tri in ((vs[0], vs[2], vs[1]), (vs[0], vs[3], vs[2]), (vs[1], vs[2], vs[4]), (vs[2], vs[3], vs[4])):
            try:
                f = bm.faces.new(tri)
                f.smooth = True
                f.material_index = 2
                for lp in f.loops:
                    lp[uv].uv = (0.5, 0.5)
            except ValueError:
                pass

    bmesh.ops.recalc_face_normals(bm, faces=bm.faces)
    me = bpy.data.meshes.new(f"{name}_Planter")
    bm.to_mesh(me)
    bm.free()
    me.materials.append(curb_mat)
    me.materials.append(soil_mat)
    me.materials.append(leaf_mat)
    ob = bpy.data.objects.new(f"{name}_Planter", me)
    ob.location = origin
    collection.objects.link(ob)
    return ob, z_soil_peak


def build_japanese_maple(
    name: str,
    origin: tuple[float, float, float],
    height: float,
    collection,
    bark_mat=None,
    leaf_mat=None,
    curb_mat=None,
    soil_mat=None,
    seed: int = 23,
    add_planter: bool = True,
    style_mode: str = "cinema_blender",
) -> list[Any]:
    """Generate a sculptural gnarled Japanese courtyard maple (`Acer palmatum`) with low curving multi-stem
    branching, horizontal-tiered foliage clouds in warm crimson-amber-russet, exposed mossy surface roots,
    and an optional dark dressed-stone courtyard planter bed."""
    import bmesh
    import bpy
    from mathutils import Matrix, Vector

    rng = random.Random(seed)
    h_scale = max(0.50, height / 16.0)
    b_mat = bark_mat or build_maple_bark_material(style_mode=style_mode)
    l_mat = leaf_mat or build_japanese_maple_leaf_material(style_mode=style_mode)

    created: list[Any] = []
    soil_z_peak = 0.06
    planter_size = max(3.4, 3.8 * min(1.2, h_scale))
    if add_planter:
        c_mat = curb_mat or build_dark_stone_planter_material(style_mode=style_mode)
        s_mat = soil_mat or build_mossy_soil_material(style_mode=style_mode)
        fl_mat = build_fallen_leaf_material("v4_maple_fallen_leaves", style_mode=style_mode)
        ob_planter, soil_z_peak = _build_courtyard_stone_planter(
            name=name,
            origin=origin,
            planter_size=planter_size,
            curb_h=0.36,
            curb_mat=c_mat,
            soil_mat=s_mat,
            leaf_mat=fl_mat,
            collection=collection,
            rng=rng,
        )
        created.append(ob_planter)

    bm_wood = bmesh.new()
    bm_leaf = bmesh.new()
    uv_wood = bm_wood.loops.layers.uv.verify()
    uv_leaf = bm_leaf.loops.layers.uv.verify()

    r_base = max(0.36, height * 0.028)
    fork_h = height * rng.uniform(0.22, 0.30)

    # 1. Sculptural low sinuous main trunk base + exposed mossy surface roots
    lean_az = rng.uniform(0.0, 2.0 * math.pi)
    dx, dy = math.cos(lean_az), math.sin(lean_az)
    lean_a = rng.uniform(0.45, 0.95) * h_scale
    root_lobes = 5
    root_phase = rng.uniform(0.0, 6.28)

    base_ctrl = [
        Vector((0.0, 0.0, max(0.02, soil_z_peak - 0.14))),
        Vector((dx * lean_a * 0.38, dy * lean_a * 0.38, soil_z_peak + fork_h * 0.45)),
        Vector((dx * lean_a, dy * lean_a, soil_z_peak + fork_h)),
    ]
    base_pts = _sample_spline(base_ctrl, steps_per_seg=4)
    _add_smooth_tube(
        bm_wood,
        uv_wood,
        base_pts,
        r_start=r_base,
        r_end=r_base * 0.78,
        segs=14,
        taper_power=0.80,
        root_flare=0.40,
        root_lobes=root_lobes,
        root_phase=root_phase,
        bark_roughness=0.04,
        bark_phase=rng.uniform(0.0, 6.28),
        cap_tip=True,
    )

    # Exposed gnarled mossy buttress roots gripping the courtyard planter soil
    root_reach_max = max(r_base * 1.9, planter_size * 0.34)
    for ri in range(root_lobes):
        ra = (2.0 * math.pi * ri / root_lobes) + (-root_phase / root_lobes) + rng.uniform(-0.22, 0.22)
        ca, sa = math.cos(ra), math.sin(ra)
        reach = rng.uniform(0.75, 1.0) * root_reach_max
        bend = rng.uniform(-0.22, 0.22) * h_scale
        p0 = Vector((ca * r_base * 0.45, sa * r_base * 0.45, soil_z_peak + 0.45 * h_scale))
        p1 = Vector((ca * r_base * 1.15 - sa * bend * 0.5, sa * r_base * 1.15 + ca * bend * 0.5, soil_z_peak + 0.16))
        p2 = Vector((ca * reach * 0.80 - sa * bend, sa * reach * 0.80 + ca * bend, soil_z_peak + 0.04))
        p3 = Vector((ca * reach, sa * reach, max(0.02, soil_z_peak - 0.08)))
        _add_smooth_tube(
            bm_wood,
            uv_wood,
            _sample_spline([p0, p1, p2, p3], steps_per_seg=3),
            r_start=r_base * rng.uniform(0.28, 0.36),
            r_end=r_base * 0.07,
            segs=7,
            taper_power=0.88,
            cap_tip=True,
        )

    # 2. Gnarled multi-stem trunks (dominant trunk flows seamlessly out of base + 2 staggered secondary stems)
    twig_pads: list[tuple[Vector, Vector, float]] = []  # (pos, horizontal_out_dir, scale_mul)

    n_stems = 3
    stem_base_az = rng.uniform(0.0, 2.0 * math.pi)
    stem_depart_t = (0.96, 0.78, 0.66)
    for si in range(n_stems):
        s_az = stem_base_az + (2.0 * math.pi * si / n_stems) + rng.uniform(-0.32, 0.32)
        is_dominant = (si == 0)
        dt = stem_depart_t[si]
        bi0 = min(len(base_pts) - 2, int(dt * (len(base_pts) - 1)))
        stem_origin = base_pts[bi0].lerp(base_pts[bi0 + 1], (dt * (len(base_pts) - 1)) - bi0)
        s_elev = rng.uniform(0.86, 1.12) if is_dominant else rng.uniform(0.52, 0.80)
        s_len = height * (rng.uniform(0.56, 0.66) if is_dominant else rng.uniform(0.46, 0.58))
        dir_s = Vector((math.cos(s_az) * math.cos(s_elev), math.sin(s_az) * math.cos(s_elev), math.sin(s_elev))).normalized()
        lat_s = Vector((-math.sin(s_az), math.cos(s_az), 0.0))
        crook = rng.choice((-1.0, 1.0)) * rng.uniform(0.55, 1.15) * h_scale

        # Expressive gnarled S-curve Japanese maple stem
        p1 = stem_origin + dir_s * (s_len * 0.36) + lat_s * (crook * 0.55) + Vector((0.0, 0.0, 0.35 * h_scale))
        p2 = stem_origin + dir_s * (s_len * 0.72) - lat_s * (crook * 0.35) + Vector((0.0, 0.0, 0.55 * h_scale))
        p3 = stem_origin + dir_s * s_len + lat_s * (crook * 0.45) + Vector((0.0, 0.0, rng.uniform(-0.25, 0.25) * h_scale))
        s_pts = _sample_spline([stem_origin, p1, p2, p3], steps_per_seg=3)

        r_s0 = r_base * (0.78 if is_dominant else rng.uniform(0.50, 0.60))
        r_s1 = r_base * 0.14
        _add_smooth_tube(
            bm_wood,
            uv_wood,
            s_pts,
            r_start=r_s0,
            r_end=r_s1,
            segs=10,
            taper_power=0.86,
            bark_roughness=0.035,
            bark_phase=rng.uniform(0.0, 6.28),
            cap_tip=True,
        )

        # Horizontal-tiered spreading maple limbs (3-4 per stem, reaching gracefully sideways!)
        n_limbs = 4 if is_dominant else 3
        for li in range(n_limbs):
            tf = 0.38 + 0.58 * (li / max(1, n_limbs - 1))
            idx_f = tf * (len(s_pts) - 1)
            i0 = min(len(s_pts) - 2, int(math.floor(idx_f)))
            l_orig = s_pts[i0].lerp(s_pts[i0 + 1], idx_f - i0)
            r_p = r_s1 + (r_s0 - r_s1) * ((1.0 - tf) ** 0.86)

            side = 1.0 if (li % 2 == 0) else -1.0
            l_az = s_az + side * rng.uniform(0.45, 1.18) + rng.uniform(-0.20, 0.20)
            # Signature Japanese maple horizontal sweeping tier angle (low-to-gentle rise then level pad!)
            l_el = rng.uniform(0.08, 0.42)
            l_len = s_len * rng.uniform(0.48, 0.72)
            l_dir = Vector((math.cos(l_az) * math.cos(l_el), math.sin(l_az) * math.cos(l_el), math.sin(l_el))).normalized()
            l_lat = Vector((-math.sin(l_az), math.cos(l_az), 0.0))
            l_mid = l_orig + l_dir * (l_len * 0.52) + l_lat * rng.uniform(-0.45, 0.45) * h_scale + Vector((0.0, 0.0, rng.uniform(0.18, 0.45) * h_scale))
            l_tip = l_orig + l_dir * l_len + Vector((0.0, 0.0, rng.uniform(-0.22, 0.16) * h_scale))
            l_pts = _sample_spline([l_orig, l_mid, l_tip], steps_per_seg=3)

            r_l0 = max(0.055, r_p * 0.58)
            r_l1 = max(0.022, r_base * 0.052)
            _add_smooth_tube(
                bm_wood,
                uv_wood,
                l_pts,
                r_start=r_l0,
                r_end=r_l1,
                segs=7,
                taper_power=0.92,
                cap_tip=True,
            )

            # Fine horizontal forked maple twigs forming layered cloud-pad skeletons
            for ti in range(3):
                t_frac = 0.40 + 0.28 * ti
                ti0 = min(len(l_pts) - 2, int(t_frac * (len(l_pts) - 1)))
                t_orig = l_pts[ti0].lerp(l_pts[ti0 + 1], 0.5)
                t_az = l_az + ((ti - 1) * 0.58) + rng.uniform(-0.22, 0.22)
                t_el = rng.uniform(-0.08, 0.28)
                t_len = l_len * rng.uniform(0.34, 0.54)
                t_dir = Vector((math.cos(t_az) * math.cos(t_el), math.sin(t_az) * math.cos(t_el), math.sin(t_el))).normalized()
                t_mid = t_orig + t_dir * (t_len * 0.55) + Vector((0.0, 0.0, 0.08 * h_scale))
                t_tip = t_orig + t_dir * t_len + Vector((0.0, 0.0, rng.uniform(-0.14, 0.10) * h_scale))
                _add_smooth_tube(
                    bm_wood,
                    uv_wood,
                    _sample_spline([t_orig, t_mid, t_tip], steps_per_seg=2),
                    r_start=max(0.024, r_l1 * 1.1),
                    r_end=0.011,
                    segs=5,
                    cap_tip=True,
                )
                twig_pads.append((t_mid, Vector((math.cos(t_az), math.sin(t_az), 0.12)).normalized(), 0.92))
                twig_pads.append((t_tip, Vector((math.cos(t_az), math.sin(t_az), 0.05)).normalized(), 0.85))

            twig_pads.append((l_tip, Vector((math.cos(l_az), math.sin(l_az), 0.08)).normalized(), 1.0))

        # Upper stem crown apex foliage pad
        twig_pads.append((s_pts[-1], Vector((math.cos(s_az), math.sin(s_az), 0.24)).normalized(), 1.05))

    # 3. Layered horizontal crimson-amber foliage pads (open expressive lower limbs + lush airy cloud tiers!)
    min_leaf_z = soil_z_peak + fork_h + height * 0.14
    for pad_pos, out_dir, pad_sc in twig_pads:
        n_sprigs = rng.randint(5, 7)
        for _ in range(n_sprigs):
            # Flattened horizontal cloud-pad jitter (wide XY spread, tight vertical tier thickness!)
            az_j = rng.uniform(0.0, 2.0 * math.pi)
            r_xy = rng.uniform(0.18, 1.35) * h_scale
            dz = rng.uniform(-0.38, 0.48) * h_scale
            pos = pad_pos + Vector((math.cos(az_j) * r_xy, math.sin(az_j) * r_xy, dz))
            if pos.z < min_leaf_z:
                continue

            # Fan foliage horizontally outward along tiered maple branches (pitch near-horizontal!)
            fan_az = math.atan2(out_dir.y, out_dir.x) + rng.uniform(-1.15, 1.15)
            fan_el = rng.uniform(-0.18, 0.34)
            aim = Vector((math.cos(fan_az) * math.cos(fan_el), math.sin(fan_az) * math.cos(fan_el), math.sin(fan_el))).normalized()

            q_base = Vector((0.0, 0.0, 1.0)).rotation_difference(aim)
            base_m = Matrix.Translation(pos) @ q_base.to_matrix().to_4x4()
            sc = 1.85 * pad_sc * rng.uniform(0.68, 1.24) * h_scale

            # Crossed layered V-folded sprigs (gentle wide horizontal fan)
            roll0 = rng.uniform(-0.45, 0.45)
            for ci, twist in enumerate((roll0, roll0 + rng.uniform(0.36 * math.pi, 0.52 * math.pi))):
                tm = base_m @ Matrix.Rotation(twist, 4, "Z") @ Matrix.Rotation(rng.uniform(-0.18, 0.18), 4, "X")
                _add_vfolded_sprig_card(
                    bm_leaf,
                    uv_leaf,
                    tm=tm,
                    width=sc * rng.uniform(0.66, 0.82),
                    length=sc * (1.0 if ci == 0 else rng.uniform(0.84, 1.04)),
                    v_fold=rng.uniform(0.14, 0.24),
                    arch=rng.uniform(0.12, 0.22),
                    droop=rng.uniform(0.10, 0.20),
                )

    bmesh.ops.recalc_face_normals(bm_wood, faces=bm_wood.faces)
    me_w = bpy.data.meshes.new(f"{name}_Trunk")
    bm_wood.to_mesh(me_w)
    bm_wood.free()
    me_w.materials.append(b_mat)
    ob_w = bpy.data.objects.new(f"{name}_Trunk", me_w)
    ob_w.location = origin
    collection.objects.link(ob_w)

    me_l = bpy.data.meshes.new(f"{name}_Canopy")
    bm_leaf.to_mesh(me_l)
    bm_leaf.free()
    me_l.materials.append(l_mat)
    ob_l = bpy.data.objects.new(f"{name}_Canopy", me_l)
    ob_l.location = origin
    collection.objects.link(ob_l)

    return [ob_w, ob_l, *created]



# ------------------------------------------------------------------ Venetian / Mediterranean Materials
def build_olive_bark_material(mat_name: str = "v4_olive_bark", style_mode: str = "cinema_blender"):
    """Gnarled silvery-grey-brown Mediterranean olive bark shader with crevice AO and high-relief fissures."""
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
    mp.inputs["Scale"].default_value = (1.55, 1.55, 1.55)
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
        rgb.outputs[0].default_value = (0.28, 0.25, 0.22, 1.0)
        col_out = rgb.outputs[0]

    # Silvery-taupe sun-bleached Mediterranean olive bark tint
    mix_t = nt.nodes.new("ShaderNodeMix")
    mix_t.data_type = "RGBA"
    mix_t.blend_type = "MULTIPLY"
    mix_t.inputs["Factor"].default_value = 1.0
    mix_t.inputs[7].default_value = (0.64, 0.60, 0.54, 1.0)
    nt.links.new(col_out, mix_t.inputs[6])
    col_out = mix_t.outputs[2]

    ao = nt.nodes.new("ShaderNodeAmbientOcclusion")
    ao.samples = 8
    ao.inputs["Distance"].default_value = 1.5
    nt.links.new(col_out, ao.inputs["Color"])
    mix_ao = nt.nodes.new("ShaderNodeMix")
    mix_ao.data_type = "RGBA"
    mix_ao.blend_type = "MULTIPLY"
    mix_ao.inputs["Factor"].default_value = 0.50 if style_mode != "stylized_aaa" else 0.30
    nt.links.new(col_out, mix_ao.inputs[6])
    nt.links.new(ao.outputs["AO"], mix_ao.inputs[7])
    nt.links.new(mix_ao.outputs[2], bsdf.inputs["Base Color"])

    bsdf.inputs["Roughness"].default_value = 0.86
    n_f = nt.nodes.new("ShaderNodeTexNoise")
    n_f.inputs["Scale"].default_value = 5.5
    n_f.inputs["Detail"].default_value = 6.0
    nt.links.new(geo.outputs["Position"], n_f.inputs["Vector"])
    bump = nt.nodes.new("ShaderNodeBump")
    bump.inputs["Strength"].default_value = 0.28 if style_mode != "stylized_aaa" else 0.12
    bump.inputs["Distance"].default_value = 0.04
    nt.links.new(n_f.outputs["Fac"], bump.inputs["Height"])
    if maps.get("normal"):
        tn = nt.nodes.new("ShaderNodeTexImage")
        tn.image = _load(maps["normal"], True)
        nt.links.new(mp.outputs["Vector"], tn.inputs["Vector"])
        nm = nt.nodes.new("ShaderNodeNormalMap")
        nm.inputs["Strength"].default_value = 1.35 if style_mode != "stylized_aaa" else 0.55
        nt.links.new(tn.outputs["Color"], nm.inputs["Color"])
        nt.links.new(nm.outputs["Normal"], bump.inputs["Normal"])
    nt.links.new(bump.outputs["Normal"], bsdf.inputs["Normal"])
    return mat


def build_olive_leaf_material(
    leaf_image_path: str | None = None,
    mat_name: str = "v4_olive_leaves",
    style_mode: str = "cinema_blender",
    leaf_tint: tuple[float, float, float] = (0.42, 0.52, 0.36),
):
    """Silvery-sage Mediterranean olive foliage shader (`leaf_tint=(0.48, 0.56, 0.42)` via env_materials or backlit fallback)."""
    import bpy
    import inspect

    if mat_name in bpy.data.materials:
        return bpy.data.materials[mat_name]

    img_path = leaf_image_path
    if not img_path:
        for im in bpy.data.images:
            fp = bpy.path.abspath(im.filepath) if im.filepath else ""
            if "leaf_sprig" in im.name.lower() or "leaf_sprig" in fp.lower():
                if fp and os.path.isfile(fp):
                    img_path = fp
                    break

    if img_path and os.path.isfile(img_path):
        try:
            import env_materials  # type: ignore

            builder = getattr(env_materials, "build_botanical_leaf_material", None)
            if callable(builder) and "leaf_tint" in inspect.signature(builder).parameters:
                return builder(img_path, mat_name=mat_name, style_mode=style_mode, leaf_tint=leaf_tint)
        except Exception:
            pass

    mat = bpy.data.materials.new(mat_name)
    mat.use_nodes = True
    nt = mat.node_tree
    nt.nodes.clear()
    out = nt.nodes.new("ShaderNodeOutputMaterial")
    geo = nt.nodes.new("ShaderNodeNewGeometry")

    n_v = nt.nodes.new("ShaderNodeTexNoise")
    n_v.inputs["Scale"].default_value = 0.65
    nt.links.new(geo.outputs["Position"], n_v.inputs["Vector"])

    ramp = nt.nodes.new("ShaderNodeValToRGB")
    ramp.color_ramp.elements[0].position = 0.22
    ramp.color_ramp.elements[0].color = (leaf_tint[0] * 0.42, leaf_tint[1] * 0.46, leaf_tint[2] * 0.40, 1.0)
    el_m = ramp.color_ramp.elements.new(0.55)
    el_m.color = (leaf_tint[0] * 0.68, leaf_tint[1] * 0.72, leaf_tint[2] * 0.64, 1.0)
    ramp.color_ramp.elements[2].position = 0.85
    ramp.color_ramp.elements[2].color = (min(1.0, leaf_tint[0] * 1.05), min(1.0, leaf_tint[1] * 1.06), min(1.0, leaf_tint[2] * 1.02), 1.0)
    nt.links.new(n_v.outputs["Fac"], ramp.inputs["Fac"])

    bsdf = nt.nodes.new("ShaderNodeBsdfPrincipled")
    bsdf.inputs["Roughness"].default_value = 0.48
    if "Sheen Weight" in bsdf.inputs:
        bsdf.inputs["Sheen Weight"].default_value = 0.16
    nt.links.new(ramp.outputs["Color"], bsdf.inputs["Base Color"])

    transl = nt.nodes.new("ShaderNodeBsdfTranslucent")
    nt.links.new(ramp.outputs["Color"], transl.inputs["Color"])
    mix_tl = nt.nodes.new("ShaderNodeMixShader")
    mix_tl.inputs["Fac"].default_value = 0.30
    nt.links.new(bsdf.outputs["BSDF"], mix_tl.inputs[1])
    nt.links.new(transl.outputs["BSDF"], mix_tl.inputs[2])

    if img_path and os.path.isfile(img_path):
        tex = nt.nodes.new("ShaderNodeTexImage")
        tex.image = bpy.data.images.load(img_path, check_existing=True)
        transp = nt.nodes.new("ShaderNodeBsdfTransparent")
        mix_a = nt.nodes.new("ShaderNodeMixShader")
        nt.links.new(tex.outputs["Alpha"], mix_a.inputs["Fac"])
        nt.links.new(transp.outputs["BSDF"], mix_a.inputs[1])
        nt.links.new(mix_tl.outputs["Shader"], mix_a.inputs[2])
        nt.links.new(mix_a.outputs["Shader"], out.inputs["Surface"])
    else:
        nt.links.new(mix_tl.outputs["Shader"], out.inputs["Surface"])
    return mat


def build_istrian_urn_material(mat_name: str = "v4_venetian_istrian_stone", style_mode: str = "cinema_blender"):
    """Carved Venetian Istrian limestone urn material (prefers env_materials `venetian_istrian_stone` / `travertine_stone`)."""
    import bpy

    for cand_name, cand_role in (
        (mat_name, "venetian_istrian_stone"),
        ("venetian_istrian_stone", "venetian_istrian_stone"),
        ("v4_travertine_stone", "travertine_stone"),
        ("v4_limestone", "limestone_facade"),
    ):
        existing = _try_env_v4_material(cand_name, cand_role, style_mode=style_mode)
        if existing is not None:
            return existing

    mat = bpy.data.materials.new(mat_name)
    mat.use_nodes = True
    nt = mat.node_tree
    bsdf = next(n for n in nt.nodes if n.type == "BSDF_PRINCIPLED")
    geo = nt.nodes.new("ShaderNodeNewGeometry")
    n = nt.nodes.new("ShaderNodeTexNoise")
    n.inputs["Scale"].default_value = 4.2
    n.inputs["Detail"].default_value = 6.0
    nt.links.new(geo.outputs["Position"], n.inputs["Vector"])
    ramp = nt.nodes.new("ShaderNodeValToRGB")
    ramp.color_ramp.elements[0].position = 0.22
    ramp.color_ramp.elements[0].color = (0.58, 0.56, 0.51, 1.0)
    ramp.color_ramp.elements[1].position = 0.78
    ramp.color_ramp.elements[1].color = (0.82, 0.80, 0.75, 1.0)
    nt.links.new(n.outputs["Fac"], ramp.inputs["Fac"])
    ao = nt.nodes.new("ShaderNodeAmbientOcclusion")
    ao.samples = 8
    ao.inputs["Distance"].default_value = 1.2
    nt.links.new(ramp.outputs["Color"], ao.inputs["Color"])
    mix_ao = nt.nodes.new("ShaderNodeMix")
    mix_ao.data_type = "RGBA"
    mix_ao.blend_type = "MULTIPLY"
    mix_ao.inputs["Factor"].default_value = 0.45
    nt.links.new(ramp.outputs["Color"], mix_ao.inputs[6])
    nt.links.new(ao.outputs["AO"], mix_ao.inputs[7])
    nt.links.new(mix_ao.outputs[2], bsdf.inputs["Base Color"])
    bsdf.inputs["Roughness"].default_value = 0.64
    bump = nt.nodes.new("ShaderNodeBump")
    bump.inputs["Strength"].default_value = 0.18 if style_mode != "stylized_aaa" else 0.08
    bump.inputs["Distance"].default_value = 0.02
    nt.links.new(n.outputs["Fac"], bump.inputs["Height"])
    nt.links.new(bump.outputs["Normal"], bsdf.inputs["Normal"])
    return mat


def build_terracotta_pot_material(mat_name: str = "v4_venetian_terracotta_pot", style_mode: str = "cinema_blender"):
    """Warm weathered Italian fired-clay terracotta flower trough material with subtle mineral patina."""
    import bpy

    if mat_name in bpy.data.materials:
        return bpy.data.materials[mat_name]
    mat = bpy.data.materials.new(mat_name)
    mat.use_nodes = True
    nt = mat.node_tree
    bsdf = next(n for n in nt.nodes if n.type == "BSDF_PRINCIPLED")
    geo = nt.nodes.new("ShaderNodeNewGeometry")

    n = nt.nodes.new("ShaderNodeTexNoise")
    n.inputs["Scale"].default_value = 4.8
    n.inputs["Detail"].default_value = 6.0
    n.inputs["Roughness"].default_value = 0.68
    nt.links.new(geo.outputs["Position"], n.inputs["Vector"])

    ramp = nt.nodes.new("ShaderNodeValToRGB")
    ramp.color_ramp.elements[0].position = 0.22
    ramp.color_ramp.elements[0].color = (0.36, 0.14, 0.08, 1.0)
    el_m = ramp.color_ramp.elements.new(0.55)
    el_m.color = (0.56, 0.24, 0.14, 1.0)
    ramp.color_ramp.elements[2].position = 0.86
    ramp.color_ramp.elements[2].color = (0.72, 0.44, 0.30, 1.0)  # subtle chalky mineral efflorescence
    nt.links.new(n.outputs["Fac"], ramp.inputs["Fac"])

    ao = nt.nodes.new("ShaderNodeAmbientOcclusion")
    ao.samples = 8
    ao.inputs["Distance"].default_value = 0.9
    nt.links.new(ramp.outputs["Color"], ao.inputs["Color"])
    mix_ao = nt.nodes.new("ShaderNodeMix")
    mix_ao.data_type = "RGBA"
    mix_ao.blend_type = "MULTIPLY"
    mix_ao.inputs["Factor"].default_value = 0.42
    nt.links.new(ramp.outputs["Color"], mix_ao.inputs[6])
    nt.links.new(ao.outputs["AO"], mix_ao.inputs[7])
    nt.links.new(mix_ao.outputs[2], bsdf.inputs["Base Color"])

    bsdf.inputs["Roughness"].default_value = 0.78
    bump = nt.nodes.new("ShaderNodeBump")
    bump.inputs["Strength"].default_value = 0.22 if style_mode != "stylized_aaa" else 0.10
    bump.inputs["Distance"].default_value = 0.02
    nt.links.new(n.outputs["Fac"], bump.inputs["Height"])
    nt.links.new(bump.outputs["Normal"], bsdf.inputs["Normal"])
    return mat


def build_venetian_bloom_material(mat_name: str = "v4_venetian_blooms", style_mode: str = "cinema_blender"):
    """Vivid backlit Venetian balcony geranium & bougainvillea blossom shader (crimson, coral-vermilion, magenta-rose)."""
    import bpy

    if mat_name in bpy.data.materials:
        return bpy.data.materials[mat_name]
    mat = bpy.data.materials.new(mat_name)
    mat.use_nodes = True
    nt = mat.node_tree
    nt.nodes.clear()
    out = nt.nodes.new("ShaderNodeOutputMaterial")
    geo = nt.nodes.new("ShaderNodeNewGeometry")

    n = nt.nodes.new("ShaderNodeTexNoise")
    n.inputs["Scale"].default_value = 1.45
    n.inputs["Detail"].default_value = 3.0
    nt.links.new(geo.outputs["Position"], n.inputs["Vector"])

    ramp = nt.nodes.new("ShaderNodeValToRGB")
    ramp.color_ramp.elements[0].position = 0.20
    ramp.color_ramp.elements[0].color = (0.52, 0.028, 0.075, 1.0)  # deep Venetian crimson
    el_m = ramp.color_ramp.elements.new(0.54)
    el_m.color = (0.76, 0.075, 0.085, 1.0)                         # rich scarlet geranium
    ramp.color_ramp.elements[2].position = 0.84
    ramp.color_ramp.elements[2].color = (0.64, 0.038, 0.22, 1.0)   # luminous bougainvillea magenta
    nt.links.new(n.outputs["Fac"], ramp.inputs["Fac"])

    bsdf = nt.nodes.new("ShaderNodeBsdfPrincipled")
    bsdf.inputs["Roughness"].default_value = 0.44
    if "Sheen Weight" in bsdf.inputs:
        bsdf.inputs["Sheen Weight"].default_value = 0.24
    nt.links.new(ramp.outputs["Color"], bsdf.inputs["Base Color"])

    hsv_tl = nt.nodes.new("ShaderNodeHueSaturation")
    hsv_tl.inputs["Saturation"].default_value = 1.15
    hsv_tl.inputs["Value"].default_value = 1.38
    nt.links.new(ramp.outputs["Color"], hsv_tl.inputs["Color"])

    transl = nt.nodes.new("ShaderNodeBsdfTranslucent")
    nt.links.new(hsv_tl.outputs["Color"], transl.inputs["Color"])

    mix_sh = nt.nodes.new("ShaderNodeMixShader")
    mix_sh.inputs["Fac"].default_value = 0.38
    nt.links.new(bsdf.outputs["BSDF"], mix_sh.inputs[1])
    nt.links.new(transl.outputs["BSDF"], mix_sh.inputs[2])
    nt.links.new(mix_sh.outputs["Shader"], out.inputs["Surface"])
    return mat


# ------------------------------------------------------------------ Venetian Olive Tree in Classical Urn
def _build_classical_venetian_urn(
    name: str,
    origin: tuple[float, float, float],
    urn_h: float,
    r_rim: float,
    urn_mat,
    soil_mat,
    collection,
    rng: random.Random,
):
    """Build a carved classical fluted Istrian-stone Venetian piazza urn on a beveled square Attic plinth with dark mulch."""
    import bmesh
    import bpy
    from mathutils import Euler, Matrix

    bm = bmesh.new()
    uv = bm.loops.layers.uv.verify()

    # 1. Grounded beveled square Attic stone plinth base (embedded -0.04 so ZERO floating urn!)
    plinth_h = max(0.24, urn_h * 0.14)
    plinth_hw = r_rim * 0.84
    _add_beveled_box(bm, uv, -plinth_hw, plinth_hw, -plinth_hw, plinth_hw, -0.04, plinth_h, bevel=0.025, segments=1, mat_index=0, tile=3.6)
    _add_beveled_box(
        bm, uv, -plinth_hw * 0.88, plinth_hw * 0.88, -plinth_hw * 0.88, plinth_hw * 0.88, plinth_h - 0.01, plinth_h + 0.09, bevel=0.018, segments=1, mat_index=0, tile=3.6
    )

    # 2. Turned classical campana/Medici stone urn profile with sculpted vertical fluting on the belly!
    z0 = plinth_h + 0.08
    body_h = max(1.15, urn_h - z0)
    # (z_frac, r_mul, flute_amp)
    profile = [
        (0.00, 0.58, 0.00),
        (0.08, 0.50, 0.00),  # tapered pedestal waist
        (0.15, 0.64, 0.00),  # torus collar ring
        (0.21, 0.58, 0.01),
        (0.32, 0.76, 0.045),  # lower fluted belly
        (0.52, 0.90, 0.055),  # mid fluted belly
        (0.72, 0.96, 0.045),  # upper fluted shoulder
        (0.84, 0.92, 0.00),   # neck recess below lip
        (0.90, 1.07, 0.00),   # classical projecting molded rim lip
        (0.98, 1.09, 0.00),   # top rim outer edge
        (1.00, 0.92, 0.00),   # top rim inner edge
        (0.86, 0.85, 0.00),   # inner bowl wall descending to soil
    ]
    n_seg = 24
    n_flutes = 12
    rings = []
    for zf, rm, fl_amp in profile:
        z = z0 + zf * body_h
        ring = []
        for s in range(n_seg):
            ang = 2.0 * math.pi * (s / n_seg)
            flute = math.cos(n_flutes * ang) * fl_amp if fl_amp > 0.0 else 0.0
            rad = r_rim * (rm + flute)
            ring.append(bm.verts.new((math.cos(ang) * rad, math.sin(ang) * rad, z)))
        rings.append((ring, zf))

    urn_faces = []
    for (r0, v0), (r1, v1) in zip(rings[:-1], rings[1:]):
        for s in range(n_seg):
            sn = (s + 1) % n_seg
            try:
                f = bm.faces.new((r0[s], r0[sn], r1[sn], r1[s]))
                f.smooth = True
                f.material_index = 0
                f.loops[0][uv].uv = (s / n_seg * 2.0, v0 * 1.4)
                f.loops[1][uv].uv = ((s + 1) / n_seg * 2.0, v0 * 1.4)
                f.loops[2][uv].uv = ((s + 1) / n_seg * 2.0, v1 * 1.4)
                f.loops[3][uv].uv = (s / n_seg * 2.0, v1 * 1.4)
                urn_faces.append(f)
            except ValueError:
                pass

    # 3. Recessed dark organic mulch soil mound inside the urn rim
    z_soil_edge = urn_h - 0.19
    z_soil_peak = urn_h - 0.08
    r_soil = r_rim * 0.88
    n_rad = 4
    n_ang = 16
    ph = rng.uniform(0.0, 6.28)

    def _sz(x: float, y: float) -> float:
        r = math.hypot(x, y)
        mound = math.exp(-((r / max(0.35, r_soil * 0.64)) ** 2))
        return z_soil_edge + (z_soil_peak - z_soil_edge) * mound + 0.012 * math.sin(x * 6.0 + ph) * math.cos(y * 6.0)

    vc = bm.verts.new((0.0, 0.0, _sz(0.0, 0.0)))
    s_rings = []
    for ir in range(1, n_rad + 1):
        rad = r_soil * (ir / n_rad)
        s_ring = []
        for ia in range(n_ang):
            a = 2.0 * math.pi * (ia / n_ang)
            x, y = math.cos(a) * rad, math.sin(a) * rad
            s_ring.append(bm.verts.new((x, y, _sz(x, y))))
        s_rings.append(s_ring)

    for ia in range(n_ang):
        ian = (ia + 1) % n_ang
        try:
            f = bm.faces.new((vc, s_rings[0][ia], s_rings[0][ian]))
            f.smooth = True
            f.material_index = 1
            for lp in f.loops:
                lp[uv].uv = (lp.vert.co.x * 0.8, lp.vert.co.y * 0.8)
        except ValueError:
            pass
    for r0, r1 in zip(s_rings[:-1], s_rings[1:]):
        for ia in range(n_ang):
            ian = (ia + 1) % n_ang
            try:
                f = bm.faces.new((r0[ia], r1[ia], r1[ian], r0[ian]))
                f.smooth = True
                f.material_index = 1
                for lp in f.loops:
                    lp[uv].uv = (lp.vert.co.x * 0.8, lp.vert.co.y * 0.8)
            except ValueError:
                pass

    # Subtle mulch chips resting inside the urn soil
    for _ in range(14):
        a = rng.uniform(0.0, 6.28)
        rad = rng.uniform(0.28, r_soil * 0.82)
        cx, cy = math.cos(a) * rad, math.sin(a) * rad
        cz = _sz(cx, cy) + 0.008
        tm = (
            Matrix.Translation((cx, cy, cz))
            @ Euler((rng.uniform(-0.2, 0.2), rng.uniform(-0.2, 0.2), rng.uniform(0.0, 6.28)), "XYZ").to_matrix().to_4x4()
            @ Matrix.Diagonal((rng.uniform(0.06, 0.12), rng.uniform(0.04, 0.08), rng.uniform(0.02, 0.04), 1.0))
        )
        res = bmesh.ops.create_cube(bm, size=1.0, matrix=tm)
        for f in {f for v in res["verts"] for f in v.link_faces}:
            f.material_index = 1
            f.smooth = False

    bmesh.ops.recalc_face_normals(bm, faces=bm.faces)
    me = bpy.data.meshes.new(f"{name}_Planter")
    bm.to_mesh(me)
    bm.free()
    me.materials.append(urn_mat)
    me.materials.append(soil_mat)
    ob = bpy.data.objects.new(f"{name}_Planter", me)
    ob.location = origin
    collection.objects.link(ob)
    return ob, z_soil_peak


def build_olive_tree(
    name: str,
    origin: tuple[float, float, float],
    height: float,
    collection,
    bark_mat=None,
    leaf_mat=None,
    urn_mat=None,
    soil_mat=None,
    seed: int = 41,
    add_planter: bool = True,
    style_mode: str = "cinema_blender",
) -> list[Any]:
    """Generate a sculptural gnarled Mediterranean olive tree (`Olea europaea`) with twisted silvery-brown
    multi-forked trunk, airy spreading branches, delicate V-folded silvery-sage compound foliage, and an
    optional carved classical fluted Istrian-stone Venetian piazza urn filled with dark mulch soil."""
    import bmesh
    import bpy
    from mathutils import Matrix, Vector

    rng = random.Random(seed)
    b_mat = bark_mat or build_olive_bark_material(style_mode=style_mode)
    l_mat = leaf_mat or build_olive_leaf_material(style_mode=style_mode)

    created: list[Any] = []
    soil_z = 0.04
    urn_h = max(1.65, min(2.40, height * 0.21))
    r_rim = max(1.08, urn_h * 0.60)
    if add_planter:
        u_mat = urn_mat or build_istrian_urn_material(style_mode=style_mode)
        s_mat = soil_mat or build_soil_material(style_mode=style_mode)
        ob_urn, soil_z = _build_classical_venetian_urn(
            name=name,
            origin=origin,
            urn_h=urn_h,
            r_rim=r_rim,
            urn_mat=u_mat,
            soil_mat=s_mat,
            collection=collection,
            rng=rng,
        )
        created.append(ob_urn)

    bm_wood = bmesh.new()
    bm_leaf = bmesh.new()
    uv_wood = bm_wood.loops.layers.uv.verify()
    uv_leaf = bm_leaf.loops.layers.uv.verify()

    tree_h = max(5.2, height - (soil_z if add_planter else 0.0))
    h_scale = max(0.45, tree_h / 10.0)
    trunk_h = tree_h * rng.uniform(0.36, 0.43)
    r_base = max(0.28, tree_h * 0.036)
    r_top = r_base * rng.uniform(0.62, 0.72)

    # 1. Twisted gnarled olive trunk with sculpted root flare gripping the urn soil
    lean_az = rng.uniform(0.0, 2.0 * math.pi)
    dx, dy = math.cos(lean_az), math.sin(lean_az)
    gnarl_a = rng.uniform(0.24, 0.48) * h_scale
    gnarl_b = rng.uniform(-0.34, 0.34) * h_scale
    root_lobes = 5
    root_phase = rng.uniform(0.0, 6.28)

    trunk_ctrl = [
        Vector((0.0, 0.0, max(-0.08, soil_z - 0.22))),
        Vector((dx * gnarl_a * 0.45 - dy * gnarl_b * 0.55, dy * gnarl_a * 0.45 + dx * gnarl_b * 0.55, soil_z + trunk_h * 0.35)),
        Vector((dx * gnarl_a * 0.85 + dy * gnarl_b * 0.45, dy * gnarl_a * 0.85 - dx * gnarl_b * 0.45, soil_z + trunk_h * 0.72)),
        Vector((dx * gnarl_a, dy * gnarl_a, soil_z + trunk_h)),
    ]
    trunk_pts = _sample_spline(trunk_ctrl, steps_per_seg=4)
    _add_smooth_tube(
        bm_wood,
        uv_wood,
        trunk_pts,
        r_start=r_base,
        r_end=r_top,
        segs=14,
        taper_power=0.80,
        root_flare=0.40,
        root_lobes=root_lobes,
        root_phase=root_phase,
        bark_roughness=0.075,
        bark_phase=rng.uniform(0.0, 6.28),
        cap_tip=True,
    )

    # 4 low gnarled surface roots hugging the trunk collar & sinking cleanly into the dark urn mulch
    r_root_lim = (r_rim * 0.64) if add_planter else (r_base * 1.95)
    for ri in range(4):
        ra = (2.0 * math.pi * ri / 4.0) + rng.uniform(-0.24, 0.24)
        ca, sa = math.cos(ra), math.sin(ra)
        reach = rng.uniform(0.68, 0.92) * r_root_lim
        bend = rng.uniform(-0.10, 0.10)
        p0 = Vector((ca * r_base * 0.36, sa * r_base * 0.36, soil_z + 0.20 * h_scale))
        p1 = Vector((ca * r_base * 0.92 - sa * bend, sa * r_base * 0.92 + ca * bend, soil_z + 0.055))
        p2 = Vector((ca * reach, sa * reach, soil_z - 0.12))
        _add_smooth_tube(
            bm_wood,
            uv_wood,
            _sample_spline([p0, p1, p2], steps_per_seg=3),
            r_start=r_base * 0.32,
            r_end=r_base * 0.09,
            segs=6,
            cap_tip=True,
        )

    def _trunk_at(tf: float):
        idx_f = max(0.0, min(1.0, tf)) * (len(trunk_pts) - 1)
        i0 = min(len(trunk_pts) - 2, int(math.floor(idx_f)))
        return trunk_pts[i0].lerp(trunk_pts[i0 + 1], idx_f - i0), (r_top + (r_base - r_top) * ((1.0 - tf) ** 0.80))

    # 2. Multi-forked crooked Mediterranean olive boughs (5 spreading boughs + 1 central crown leader) -> twigs
    twig_nodes: list[tuple[Vector, Vector, float]] = []
    bough_az0 = rng.uniform(0.0, 6.28)
    bough_specs = []
    for bi in range(5):
        t_dep = 0.72 + 0.26 * ((bi * 0.618034) % 1.0)
        az = bough_az0 + (2.0 * math.pi * bi / 5.0) + rng.uniform(-0.28, 0.28)
        el = rng.uniform(0.42, 0.82)
        blen = tree_h * rng.uniform(0.32, 0.44)
        bough_specs.append((t_dep, az, el, blen, False))
    bough_specs.append((0.96, rng.uniform(0.0, 6.28), rng.uniform(1.12, 1.32), tree_h * rng.uniform(0.36, 0.44), True))

    for t_dep, az, el, blen, is_leader in bough_specs:
        p0, r_tr = _trunk_at(t_dep)
        d0 = Vector((math.cos(az) * math.cos(el), math.sin(az) * math.cos(el), math.sin(el))).normalized()
        lat = Vector((-math.sin(az), math.cos(az), 0.0))
        crook = rng.choice((-1.0, 1.0)) * rng.uniform(0.36, 0.72) * h_scale
        p1 = p0 + d0 * (blen * 0.36) + lat * (crook * 0.55) + Vector((0.0, 0.0, 0.24 * h_scale))
        p2 = p0 + d0 * (blen * 0.72) - lat * (crook * 0.35) + Vector((0.0, 0.0, 0.34 * h_scale))
        p3 = p0 + d0 * blen + lat * (crook * 0.35) + Vector((0.0, 0.0, rng.uniform(-0.15, 0.22) * h_scale))
        b_pts = _sample_spline([p0, p1, p2, p3], steps_per_seg=3)
        r_b0 = r_tr * (0.86 if is_leader else rng.uniform(0.44, 0.56))
        r_b1 = max(0.04, r_base * 0.16)
        _add_smooth_tube(
            bm_wood,
            uv_wood,
            b_pts,
            r_start=r_b0,
            r_end=r_b1,
            segs=8,
            taper_power=0.88,
            bark_roughness=0.05,
            bark_phase=rng.uniform(0.0, 6.28),
            cap_tip=True,
        )

        # 3 secondary crooked olive limbs per bough -> 2 fine twigs each
        for si in range(3):
            sf = 0.36 + 0.54 * (si / 2.0)
            i0 = min(len(b_pts) - 2, int(sf * (len(b_pts) - 1)))
            s_orig = b_pts[i0].lerp(b_pts[i0 + 1], 0.5)
            side = 1.0 if (si % 2 == 0) else -1.0
            s_az = az + side * rng.uniform(0.42, 1.05)
            s_el = rng.uniform(0.22, 0.78)
            s_len = blen * rng.uniform(0.44, 0.66)
            s_dir = Vector((math.cos(s_az) * math.cos(s_el), math.sin(s_az) * math.cos(s_el), math.sin(s_el))).normalized()
            s_mid = s_orig + s_dir * (s_len * 0.52) + Vector((0.0, 0.0, 0.16 * h_scale))
            s_tip = s_orig + s_dir * s_len + Vector((0.0, 0.0, rng.uniform(-0.12, 0.16) * h_scale))
            s_pts = _sample_spline([s_orig, s_mid, s_tip], steps_per_seg=2)
            _add_smooth_tube(
                bm_wood,
                uv_wood,
                s_pts,
                r_start=max(0.038, r_b0 * 0.44),
                r_end=max(0.016, r_base * 0.065),
                segs=6,
                cap_tip=True,
            )
            twig_nodes.append((s_mid, s_dir, 0.96))
            twig_nodes.append((s_tip, (s_tip - s_mid).normalized(), 0.88))

            for ti in range(2):
                t_orig = s_mid.lerp(s_tip, 0.45 + 0.45 * ti)
                t_az = s_az + (1.0 if ti == 0 else -1.0) * rng.uniform(0.40, 0.88)
                t_el = rng.uniform(0.08, 0.68)
                t_len = s_len * rng.uniform(0.38, 0.58)
                t_dir = Vector((math.cos(t_az) * math.cos(t_el), math.sin(t_az) * math.cos(t_el), math.sin(t_el))).normalized()
                t_tip = t_orig + t_dir * t_len
                _add_smooth_tube(
                    bm_wood,
                    uv_wood,
                    [t_orig, t_orig.lerp(t_tip, 0.5) + Vector((0.0, 0.0, 0.06 * h_scale)), t_tip],
                    r_start=max(0.018, r_base * 0.065),
                    r_end=0.010,
                    segs=5,
                    cap_tip=True,
                )
                twig_nodes.append((t_tip, t_dir, 0.82))

        twig_nodes.append((b_pts[-1], (b_pts[-1] - b_pts[-2]).normalized(), 1.0))

    # 3. Delicate airy V-folded silvery-sage olive foliage clusters
    crown_c = Vector((dx * gnarl_a, dy * gnarl_a, soil_z + trunk_h + tree_h * 0.28))
    min_leaf_z = soil_z + trunk_h * 0.90
    for pos_n, tdir, n_sc in twig_nodes:
        n_cl = rng.randint(4, 6)
        for _ in range(n_cl):
            rad_j = rng.uniform(0.14, 0.95) * h_scale
            az_j = rng.uniform(0.0, 6.28)
            el_j = rng.uniform(-0.48, 0.68)
            pos = pos_n + Vector((math.cos(az_j) * math.cos(el_j), math.sin(az_j) * math.cos(el_j), math.sin(el_j))) * rad_j
            if pos.z < min_leaf_z:
                continue
            out_c = pos - crown_c
            out_c = out_c.normalized() if out_c.length > 1e-3 else Vector((0.0, 0.0, 1.0))
            aim = (tdir * 0.42 + out_c * 0.42 + Vector((rng.uniform(-0.4, 0.4), rng.uniform(-0.4, 0.4), rng.uniform(-0.18, 0.36)))).normalized()
            q = Vector((0.0, 0.0, 1.0)).rotation_difference(aim)
            base_m = Matrix.Translation(pos) @ q.to_matrix().to_4x4()
            sc = 1.28 * n_sc * rng.uniform(0.68, 1.24) * h_scale
            roll0 = rng.uniform(0.0, 6.28)
            for ci, tw in enumerate((roll0, roll0 + rng.uniform(0.42 * math.pi, 0.56 * math.pi))):
                tm = base_m @ Matrix.Rotation(tw, 4, "Z") @ Matrix.Rotation(rng.uniform(-0.20, 0.20), 4, "X")
                _add_vfolded_sprig_card(
                    bm_leaf,
                    uv_leaf,
                    tm=tm,
                    width=sc * rng.uniform(0.56, 0.72),
                    length=sc * (1.0 if ci == 0 else rng.uniform(0.84, 1.06)),
                    v_fold=rng.uniform(0.18, 0.28),
                    arch=rng.uniform(0.14, 0.24),
                    droop=rng.uniform(0.06, 0.14),
                )

    bmesh.ops.recalc_face_normals(bm_wood, faces=bm_wood.faces)
    me_w = bpy.data.meshes.new(f"{name}_Trunk")
    bm_wood.to_mesh(me_w)
    bm_wood.free()
    me_w.materials.append(b_mat)
    ob_w = bpy.data.objects.new(f"{name}_Trunk", me_w)
    ob_w.location = origin
    collection.objects.link(ob_w)

    me_l = bpy.data.meshes.new(f"{name}_Canopy")
    bm_leaf.to_mesh(me_l)
    bm_leaf.free()
    me_l.materials.append(l_mat)
    ob_l = bpy.data.objects.new(f"{name}_Canopy", me_l)
    ob_l.location = origin
    collection.objects.link(ob_l)

    return [ob_w, ob_l, *created]


# ------------------------------------------------------------------ Venetian Balcony Flower Trough & Cascading Blooms
def build_balcony_flowers(
    name: str,
    origin: tuple[float, float, float],
    length: float,
    facing_normal: tuple[float, float, float],
    collection,
    trough_mat=None,
    leaf_mat=None,
    bloom_mat=None,
    seed: int = 53,
    style_mode: str = "cinema_blender",
) -> list[Any]:
    """Build a classic Venetian balcony terracotta flower trough filled with dark soil, lush upright &
    cascading leafy geranium/ivy stems, and vivid crimson/coral/magenta 3D blossom clusters draping
    naturally over the front stone balcony edge along `facing_normal` (zero floating flowers, zero wall clipping!)."""
    import bmesh
    import bpy
    from mathutils import Matrix, Vector

    rng = random.Random(seed)
    orig = Vector(origin)
    nrm = Vector((facing_normal[0], facing_normal[1], 0.0))
    nrm = nrm.normalized() if nrm.length > 1e-4 else Vector((1.0, 0.0, 0.0))
    up_v = Vector((0.0, 0.0, 1.0))
    tang = up_v.cross(nrm).normalized()

    # Local basis: X = tang (along trough length), Y = nrm (outward over balcony edge), Z = up
    basis = Matrix((
        (tang.x, nrm.x, up_v.x, 0.0),
        (tang.y, nrm.y, up_v.y, 0.0),
        (tang.z, nrm.z, up_v.z, 0.0),
        (0.0, 0.0, 0.0, 1.0),
    ))

    tr_mat = trough_mat or build_terracotta_pot_material(style_mode=style_mode)
    s_mat = build_soil_material(style_mode=style_mode)
    bl_mat = bloom_mat or build_venetian_bloom_material(style_mode=style_mode)
    stem_mat = build_bark_material("v4_ivy_vine_stem", style_mode=style_mode)

    # Resolve crisp leaf material (reusing existing v4_botanical_leaves / leaf_sprig if loaded, else olive/weed green)
    if leaf_mat is not None:
        lf_mat = leaf_mat
    else:
        lf_mat = bpy.data.materials.get("v4_botanical_leaves")
        if lf_mat is None:
            for im in bpy.data.images:
                fp = bpy.path.abspath(im.filepath) if im.filepath else ""
                if "leaf_sprig" in im.name.lower() or "leaf_sprig" in fp.lower():
                    if fp and os.path.isfile(fp):
                        lf_mat = build_leaf_material(fp, style_mode=style_mode)
                        break
        if lf_mat is None:
            lf_mat = build_weed_grass_material("v4_balcony_foliage", style_mode=style_mode)

    t_len = max(1.6, float(length))
    hl = t_len * 0.5
    depth_top = 0.88
    depth_bot = 0.66
    t_h = 0.76
    soil_z = t_h - 0.11

    # 1. Classical tapered terracotta flower trough + molded collar rim + feet + recessed soil bed
    bm_tr = bmesh.new()
    uv_tr = bm_tr.loops.layers.uv.verify()

    # Small resting plinth feet underneath trough so it sits solidly on stone balcony sills
    n_feet = 3 if t_len >= 3.6 else 2
    for fi in range(n_feet):
        fx = -hl * 0.76 + (t_len * 0.76) * (fi / max(1, n_feet - 1))
        _add_beveled_box(bm_tr, uv_tr, fx - 0.16, fx + 0.16, -depth_bot * 0.44, depth_bot * 0.44, -0.01, 0.08, bevel=0.012, segments=1, mat_index=0, tile=2.5)

    # Tapered terracotta body (8-vert frustum)
    hb_x, hb_y = hl * 0.90, depth_bot * 0.5
    ht_x, ht_y = hl * 0.98, depth_top * 0.5
    b_verts = [
        bm_tr.verts.new((-hb_x, -hb_y, 0.06)),
        bm_tr.verts.new((hb_x, -hb_y, 0.06)),
        bm_tr.verts.new((hb_x, hb_y, 0.06)),
        bm_tr.verts.new((-hb_x, hb_y, 0.06)),
    ]
    t_verts = [
        bm_tr.verts.new((-ht_x, -ht_y, t_h - 0.11)),
        bm_tr.verts.new((ht_x, -ht_y, t_h - 0.11)),
        bm_tr.verts.new((ht_x, ht_y, t_h - 0.11)),
        bm_tr.verts.new((-ht_x, ht_y, t_h - 0.11)),
    ]
    body_faces = []
    for k in range(4):
        kn = (k + 1) % 4
        body_faces.append(bm_tr.faces.new((b_verts[k], b_verts[kn], t_verts[kn], t_verts[k])))
    body_faces.append(bm_tr.faces.new((b_verts[3], b_verts[2], b_verts[1], b_verts[0])))
    for f in body_faces:
        f.material_index = 0
        f.smooth = False
    _assign_box_uvs_faces(body_faces, uv_tr, tile=3.0)

    # Projecting molded beveled terracotta upper rim collar (4 rim rails framing recessed dark soil)
    rim_t = 0.10
    r_x = hl + 0.05
    r_y = depth_top * 0.5 + 0.05
    _add_beveled_box(bm_tr, uv_tr, -r_x, r_x, r_y - rim_t, r_y, t_h - 0.13, t_h, bevel=0.018, segments=1, mat_index=0, tile=3.0)
    _add_beveled_box(bm_tr, uv_tr, -r_x, r_x, -r_y, -r_y + rim_t, t_h - 0.13, t_h, bevel=0.018, segments=1, mat_index=0, tile=3.0)
    _add_beveled_box(bm_tr, uv_tr, r_x - rim_t, r_x, -r_y + rim_t, r_y - rim_t, t_h - 0.13, t_h, bevel=0.018, segments=1, mat_index=0, tile=3.0)
    _add_beveled_box(bm_tr, uv_tr, -r_x, -r_x + rim_t, -r_y + rim_t, r_y - rim_t, t_h - 0.13, t_h, bevel=0.018, segments=1, mat_index=0, tile=3.0)

    # Recessed dark organic potting soil surface inside the trough
    nx_s, ny_s = max(4, int(round(t_len * 2.2))), 3
    s_grid = []
    for iy in range(ny_s + 1):
        ly = -(r_y - rim_t + 0.02) + 2.0 * (r_y - rim_t + 0.02) * (iy / ny_s)
        row = []
        for ix in range(nx_s + 1):
            lx = -(r_x - rim_t + 0.02) + 2.0 * (r_x - rim_t + 0.02) * (ix / nx_s)
            mound = 0.045 * (1.0 - (ly / max(0.2, r_y)) ** 2) + 0.014 * math.sin(lx * 5.2 + seed)
            row.append(bm_tr.verts.new((lx, ly, soil_z + mound)))
        s_grid.append(row)
    for iy in range(ny_s):
        for ix in range(nx_s):
            f = bm_tr.faces.new((s_grid[iy][ix], s_grid[iy][ix + 1], s_grid[iy + 1][ix + 1], s_grid[iy + 1][ix]))
            f.smooth = True
            f.material_index = 1
            for lp in f.loops:
                lp[uv_tr].uv = (lp.vert.co.x * 0.8, lp.vert.co.y * 0.8)

    bmesh.ops.recalc_face_normals(bm_tr, faces=bm_tr.faces)
    me_tr = bpy.data.meshes.new(f"{name}_Trough")
    bm_tr.to_mesh(me_tr)
    bm_tr.free()
    me_tr.materials.append(tr_mat)
    me_tr.materials.append(s_mat)
    ob_tr = bpy.data.objects.new(f"{name}_Trough", me_tr)
    ob_tr.matrix_world = Matrix.Translation(orig) @ basis
    collection.objects.link(ob_tr)

    # 2. Upright bushy geranium stems + cascading trailing ivy vines draping over +Y (facing_normal!)
    bm_fol = bmesh.new()
    uv_fol = bm_fol.loops.layers.uv.verify()
    bm_bl = bmesh.new()
    uv_bl = bm_bl.loops.layers.uv.verify()

    bloom_anchors: list[tuple[Vector, Vector, float]] = []  # (local_pos, outward_dir, umbel_scale)
    min_back_y = -(depth_top * 0.42)  # strictly prevents backward wall/railing clipping!

    def _add_foliage_sprig(pos: Vector, aim_dir: Vector, sc: float):
        d = aim_dir.normalized() if aim_dir.length > 1e-4 else Vector((0.0, 0.6, 0.8)).normalized()
        q = Vector((0.0, 0.0, 1.0)).rotation_difference(d)
        tm = Matrix.Translation(pos) @ q.to_matrix().to_4x4() @ Matrix.Rotation(rng.uniform(-0.85, 0.85), 4, "Z")
        _add_vfolded_sprig_card(
            bm_fol,
            uv_fol,
            tm=tm,
            width=sc * rng.uniform(0.62, 0.78),
            length=sc,
            v_fold=rng.uniform(0.16, 0.26),
            arch=rng.uniform(0.14, 0.22),
            droop=rng.uniform(0.06, 0.14),
            mat_index=0,
        )

    # 2a. Upright bushy mounded stems planted cleanly across the trough soil
    n_bushes = max(6, int(round(t_len * 2.6)))
    for bi in range(n_bushes):
        bx = -(hl - 0.28) + max(0.2, t_len - 0.56) * ((bi + rng.uniform(0.15, 0.85)) / n_bushes)
        by = rng.uniform(-0.12, 0.24)
        bh = rng.uniform(0.55, 1.05)
        out_y = rng.uniform(0.14, 0.48)
        p0 = Vector((bx, by, soil_z - 0.06))
        p1 = Vector((bx + rng.uniform(-0.14, 0.14), by + out_y * 0.45, soil_z + bh * 0.55))
        p2 = Vector((bx + rng.uniform(-0.22, 0.22), by + out_y, soil_z + bh))
        s_pts = _sample_spline([p0, p1, p2], steps_per_seg=2)
        _add_smooth_tube(bm_fol, uv_fol, s_pts, r_start=0.017, r_end=0.008, segs=4, cap_tip=True, mat_index=1)
        for sp in (s_pts[1], s_pts[2], s_pts[-1]):
            for _ in range(2):
                aim = Vector((rng.uniform(-0.68, 0.68), rng.uniform(0.15, 0.88), rng.uniform(0.20, 0.90)))
                _add_foliage_sprig(sp, aim, rng.uniform(0.52, 0.84))
        bloom_anchors.append((p2 + Vector((0.0, 0.04, 0.05)), Vector((rng.uniform(-0.3, 0.3), 0.55, 0.85)).normalized(), rng.uniform(0.95, 1.32)))

    # 2b. Lush sinuous cascading trailing vines draping smoothly over the front terracotta lip (+Y)!
    n_vines = max(6, int(round(t_len * 2.6)))
    for vi in range(n_vines):
        vx = -(hl - 0.22) + max(0.2, t_len - 0.44) * ((vi + rng.uniform(0.1, 0.9)) / n_vines)
        drape_drop = rng.uniform(0.75, 1.65)
        sway = rng.choice((-1.0, 1.0)) * rng.uniform(0.22, 0.52)
        p0 = Vector((vx, rng.uniform(0.08, 0.28), soil_z - 0.05))
        p1 = Vector((vx + sway * 0.18, r_y + 0.03, t_h + rng.uniform(0.02, 0.08)))   # hugs front terracotta rim smoothly!
        p2 = Vector((vx + sway * 0.75, r_y + rng.uniform(0.20, 0.40), t_h - drape_drop * 0.48))
        p3 = Vector((vx + sway * 0.35, r_y + rng.uniform(0.16, 0.38), t_h - drape_drop))
        v_pts = _sample_spline([p0, p1, p2, p3], steps_per_seg=3)
        _add_smooth_tube(bm_fol, uv_fol, v_pts, r_start=0.015, r_end=0.007, segs=4, cap_tip=True, mat_index=1)
        for pi in range(2, len(v_pts)):
            aim = Vector((rng.uniform(-0.55, 0.55), rng.uniform(0.45, 0.95), rng.uniform(-0.50, 0.22)))
            _add_foliage_sprig(v_pts[pi], aim, rng.uniform(0.48, 0.78))
        # Abundant crimson/coral flower clusters cascading right at the rim lip & mid-drape!
        bloom_anchors.append((v_pts[3], Vector((rng.uniform(-0.3, 0.3), 0.85, 0.35)).normalized(), rng.uniform(0.92, 1.24)))
        if rng.random() < 0.78:
            bloom_anchors.append((v_pts[6], Vector((rng.uniform(-0.3, 0.3), 0.92, -0.15)).normalized(), rng.uniform(0.78, 1.08)))

    # Clamp foliage vertices strictly forward of back trough plane (zero wall/balustrade clipping!)
    for v in bm_fol.verts:
        if v.co.y < min_back_y:
            v.co.y = min_back_y

    bmesh.ops.recalc_face_normals(bm_fol, faces=bm_fol.faces)
    me_fol = bpy.data.meshes.new(f"{name}_Foliage")
    bm_fol.to_mesh(me_fol)
    bm_fol.free()
    me_fol.materials.append(lf_mat)
    me_fol.materials.append(stem_mat)
    ob_fol = bpy.data.objects.new(f"{name}_Foliage", me_fol)
    ob_fol.matrix_world = Matrix.Translation(orig) @ basis
    collection.objects.link(ob_fol)

    # 3. Sculpted 3D Venetian geranium / bougainvillea blossom umbels anchored directly to stem tips!
    def _add_floret(pos: Vector, normal_dir: Vector, rad: float):
        q = Vector((0.0, 0.0, 1.0)).rotation_difference(normal_dir.normalized())
        tm = Matrix.Translation(pos) @ q.to_matrix().to_4x4() @ Matrix.Rotation(rng.uniform(0.0, 6.28), 4, "Z")
        vc = bm_bl.verts.new(tm @ Vector((0.0, 0.0, -rad * 0.12)))
        n_pet = 5
        for pi in range(n_pet):
            a = 2.0 * math.pi * (pi / n_pet)
            a_l = a - 0.44
            a_r = a + 0.44
            cup_z = rad * rng.uniform(0.24, 0.44)
            v1 = bm_bl.verts.new(tm @ Vector((math.cos(a_l) * rad * 0.72, math.sin(a_l) * rad * 0.72, cup_z * 0.65)))
            v2 = bm_bl.verts.new(tm @ Vector((math.cos(a) * rad, math.sin(a) * rad, cup_z)))
            v3 = bm_bl.verts.new(tm @ Vector((math.cos(a_r) * rad * 0.72, math.sin(a_r) * rad * 0.72, cup_z * 0.65)))
            try:
                f = bm_bl.faces.new((vc, v1, v2, v3))
                f.smooth = True
                for lp in f.loops:
                    lp[uv_bl].uv = (0.5, 0.5)
            except ValueError:
                pass

    for b_pos, b_dir, b_sc in bloom_anchors:
        n_fl = rng.randint(6, 9)
        umbel_r = 0.18 * b_sc
        for fi in range(n_fl):
            fa = (2.0 * math.pi * fi / n_fl) + rng.uniform(-0.28, 0.28)
            fe = rng.uniform(-0.35, 0.75)
            off = Vector((math.cos(fa) * math.cos(fe), math.sin(fa) * math.cos(fe), math.sin(fe))) * (umbel_r * rng.uniform(0.45, 1.0))
            fl_pos = b_pos + off
            if fl_pos.y < min_back_y + 0.05:
                fl_pos.y = min_back_y + 0.05
            fl_dir = (b_dir * 0.65 + off.normalized() * 0.35).normalized()
            _add_floret(fl_pos, fl_dir, rad=rng.uniform(0.085, 0.145) * b_sc)

    bmesh.ops.recalc_face_normals(bm_bl, faces=bm_bl.faces)
    me_bl = bpy.data.meshes.new(f"{name}_Blooms")
    bm_bl.to_mesh(me_bl)
    bm_bl.free()
    me_bl.materials.append(bl_mat)
    ob_bl = bpy.data.objects.new(f"{name}_Blooms", me_bl)
    ob_bl.matrix_world = Matrix.Translation(orig) @ basis
    collection.objects.link(ob_bl)

    return [ob_tr, ob_fol, ob_bl]



# ------------------------------------------------------------------ Alien Exoplanet Materials (Erebus-9)
def build_obsidian_rock_material(mat_name: str = "v4_obsidian_basalt_terrain", style_mode: str = "cinema_blender"):
    """Sculpted dark volcanic obsidian/basalt collar rock material (prefers env_materials `obsidian_basalt_terrain`)."""
    import bpy

    for cand_name, cand_role in (
        (mat_name, "obsidian_basalt_terrain"),
        ("obsidian_basalt_terrain", "obsidian_basalt_terrain"),
    ):
        existing = _try_env_v4_material(cand_name, cand_role, style_mode=style_mode)
        if existing is not None:
            return existing

    if mat_name in bpy.data.materials:
        return bpy.data.materials[mat_name]
    mat = bpy.data.materials.new(mat_name)
    mat.use_nodes = True
    nt = mat.node_tree
    bsdf = next(n for n in nt.nodes if n.type == "BSDF_PRINCIPLED")
    geo = nt.nodes.new("ShaderNodeNewGeometry")

    n_mac = nt.nodes.new("ShaderNodeTexNoise")
    n_mac.inputs["Scale"].default_value = 2.4
    n_mac.inputs["Detail"].default_value = 7.0
    n_mac.inputs["Roughness"].default_value = 0.68
    nt.links.new(geo.outputs["Position"], n_mac.inputs["Vector"])

    vor = nt.nodes.new("ShaderNodeTexVoronoi")
    vor.inputs["Scale"].default_value = 6.5
    nt.links.new(geo.outputs["Position"], vor.inputs["Vector"])

    mix_h = nt.nodes.new("ShaderNodeMix")
    mix_h.data_type = "FLOAT"
    mix_h.inputs["Factor"].default_value = 0.32
    nt.links.new(n_mac.outputs["Fac"], mix_h.inputs["A"])
    nt.links.new(vor.outputs["Distance"], mix_h.inputs["B"])

    ramp = nt.nodes.new("ShaderNodeValToRGB")
    ramp.color_ramp.elements[0].position = 0.22
    ramp.color_ramp.elements[0].color = (0.048, 0.052, 0.068, 1.0)
    ramp.color_ramp.elements[1].position = 0.80
    ramp.color_ramp.elements[1].color = (0.145, 0.158, 0.195, 1.0)
    nt.links.new(mix_h.outputs["Result"], ramp.inputs["Fac"])

    ao = nt.nodes.new("ShaderNodeAmbientOcclusion")
    ao.samples = 8
    ao.inputs["Distance"].default_value = 1.4
    nt.links.new(ramp.outputs["Color"], ao.inputs["Color"])
    mix_ao = nt.nodes.new("ShaderNodeMix")
    mix_ao.data_type = "RGBA"
    mix_ao.blend_type = "MULTIPLY"
    mix_ao.inputs["Factor"].default_value = 0.50
    nt.links.new(ramp.outputs["Color"], mix_ao.inputs[6])
    nt.links.new(ao.outputs["AO"], mix_ao.inputs[7])
    nt.links.new(mix_ao.outputs[2], bsdf.inputs["Base Color"])

    # Volcanic mineral sheen so sculpted facets catch twilight & cyan rim highlights cleanly
    bsdf.inputs["Roughness"].default_value = 0.52 if style_mode != "stylized_aaa" else 0.64
    if "Specular IOR Level" in bsdf.inputs:
        bsdf.inputs["Specular IOR Level"].default_value = 0.58

    bump = nt.nodes.new("ShaderNodeBump")
    bump.inputs["Strength"].default_value = 0.42 if style_mode != "stylized_aaa" else 0.18
    bump.inputs["Distance"].default_value = 0.05
    nt.links.new(mix_h.outputs["Result"], bump.inputs["Height"])
    nt.links.new(bump.outputs["Normal"], bsdf.inputs["Normal"])
    return mat


def build_alien_bark_material(mat_name: str = "v4_alien_obsidian_bark", style_mode: str = "cinema_blender"):
    """Dark obsidian-indigo twisted alien tree bark with cool specular sheen and subtle bioluminescent cyan sap veins."""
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
    mp.inputs["Scale"].default_value = (1.5, 1.5, 1.5)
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
        rgb.outputs[0].default_value = (0.14, 0.16, 0.22, 1.0)
        col_out = rgb.outputs[0]

    # Deep volcanic obsidian-slate-indigo bark tint (reads cleanly under twilight rim light, never pitch-black!)
    mix_t = nt.nodes.new("ShaderNodeMix")
    mix_t.data_type = "RGBA"
    mix_t.blend_type = "MULTIPLY"
    mix_t.inputs["Factor"].default_value = 1.0
    mix_t.inputs[7].default_value = (0.24, 0.28, 0.38, 1.0)
    nt.links.new(col_out, mix_t.inputs[6])
    col_out = mix_t.outputs[2]

    ao = nt.nodes.new("ShaderNodeAmbientOcclusion")
    ao.samples = 8
    ao.inputs["Distance"].default_value = 1.6
    nt.links.new(col_out, ao.inputs["Color"])
    mix_ao = nt.nodes.new("ShaderNodeMix")
    mix_ao.data_type = "RGBA"
    mix_ao.blend_type = "MULTIPLY"
    mix_ao.inputs["Factor"].default_value = 0.44
    nt.links.new(col_out, mix_ao.inputs[6])
    nt.links.new(ao.outputs["AO"], mix_ao.inputs[7])
    nt.links.new(mix_ao.outputs[2], bsdf.inputs["Base Color"])

    bsdf.inputs["Roughness"].default_value = 0.48 if style_mode != "stylized_aaa" else 0.62
    if "Specular IOR Level" in bsdf.inputs:
        bsdf.inputs["Specular IOR Level"].default_value = 0.56
    if "Coat Weight" in bsdf.inputs and style_mode != "stylized_aaa":
        bsdf.inputs["Coat Weight"].default_value = 0.14

    # Ultra-subtle broken longitudinal bioluminescent sap crevices (dark volcanic bark first, never neon pinstripes!)
    mp_v = nt.nodes.new("ShaderNodeMapping")
    mp_v.inputs["Scale"].default_value = (2.4, 0.32, 1.0)
    nt.links.new(tc.outputs["UV"], mp_v.inputs["Vector"])

    n_vein = nt.nodes.new("ShaderNodeTexWave")
    n_vein.wave_type = "BANDS"
    n_vein.bands_direction = "X"
    n_vein.inputs["Scale"].default_value = 1.8
    n_vein.inputs["Distortion"].default_value = 8.5
    n_vein.inputs["Detail"].default_value = 4.0
    nt.links.new(mp_v.outputs["Vector"], n_vein.inputs["Vector"])

    n_break = nt.nodes.new("ShaderNodeTexNoise")
    n_break.inputs["Scale"].default_value = 0.55
    n_break.inputs["Detail"].default_value = 3.0
    nt.links.new(geo.outputs["Position"], n_break.inputs["Vector"])

    mr_vein = nt.nodes.new("ShaderNodeMapRange")
    mr_vein.clamp = True
    mr_vein.inputs["From Min"].default_value = 0.945
    mr_vein.inputs["From Max"].default_value = 0.996
    mr_vein.inputs["To Min"].default_value = 0.0
    mr_vein.inputs["To Max"].default_value = 0.16
    nt.links.new(n_vein.outputs["Fac"], mr_vein.inputs["Value"])

    mul_v = nt.nodes.new("ShaderNodeMath")
    mul_v.operation = "MULTIPLY"
    mul_v.use_clamp = True
    nt.links.new(mr_vein.outputs["Result"], mul_v.inputs[0])
    nt.links.new(n_break.outputs["Fac"], mul_v.inputs[1])

    if "Emission Color" in bsdf.inputs and "Emission Strength" in bsdf.inputs:
        bsdf.inputs["Emission Color"].default_value = (0.04, 0.62, 0.78, 1.0)
        nt.links.new(mul_v.outputs["Value"], bsdf.inputs["Emission Strength"])

    if maps.get("normal"):
        tn = nt.nodes.new("ShaderNodeTexImage")
        tn.image = _load(maps["normal"], True)
        nt.links.new(mp.outputs["Vector"], tn.inputs["Vector"])
        nm = nt.nodes.new("ShaderNodeNormalMap")
        nm.inputs["Strength"].default_value = 1.35 if style_mode != "stylized_aaa" else 0.55
        nt.links.new(tn.outputs["Color"], nm.inputs["Color"])
        nt.links.new(nm.outputs["Normal"], bsdf.inputs["Normal"])
    return mat


def build_alien_leaf_material(
    leaf_image_path: str | None = None,
    mat_name: str = "v4_alien_biolum_leaves",
    style_mode: str = "cinema_blender",
    leaf_tint: tuple[float, float, float] = (0.04, 0.24, 0.28),
    emissive_strength: float = 0.85,
    layer: str = "outer",
):
    """Natural 2-tone dark-planet bioluminescent foliage shader:
    - `layer="outer"`: deep shadowed dark indigo-emerald outer canopy leaves with waxy night specular
      and subtle vein/underside-only shimmer (NEVER flat neon spray-paint!).
    - `layer="underside"`: luminous cyan-teal bioluminescent inner umbrella undersides glowing softly
      around the hanging spore pods.
    """
    import bpy

    if mat_name in bpy.data.materials:
        return bpy.data.materials[mat_name]

    img_path = leaf_image_path
    if not img_path:
        for im in bpy.data.images:
            fp = bpy.path.abspath(im.filepath) if im.filepath else ""
            if "leaf_sprig" in im.name.lower() or "leaf_sprig" in fp.lower():
                if fp and os.path.isfile(fp):
                    img_path = fp
                    break

    is_under = str(layer).lower() == "underside"
    mat = bpy.data.materials.new(mat_name)
    mat.use_nodes = True
    nt = mat.node_tree
    nt.nodes.clear()
    out = nt.nodes.new("ShaderNodeOutputMaterial")
    geo = nt.nodes.new("ShaderNodeNewGeometry")

    n_var = nt.nodes.new("ShaderNodeTexNoise")
    n_var.inputs["Scale"].default_value = 0.48
    n_var.inputs["Detail"].default_value = 3.0
    nt.links.new(geo.outputs["Position"], n_var.inputs["Vector"])

    # 2-tone dark indigo-emerald base color (outer) vs richer teal-cyan inner canopy (underside)
    ramp = nt.nodes.new("ShaderNodeValToRGB")
    if is_under:
        ramp.color_ramp.elements[0].position = 0.22
        ramp.color_ramp.elements[0].color = (0.015, 0.14, 0.20, 1.0)
        el_m = ramp.color_ramp.elements.new(0.56)
        el_m.color = (0.032, 0.34, 0.42, 1.0)
        ramp.color_ramp.elements[2].position = 0.88
        ramp.color_ramp.elements[2].color = (0.075, 0.62, 0.72, 1.0)
    else:
        ramp.color_ramp.elements[0].position = 0.22
        ramp.color_ramp.elements[0].color = (0.010, 0.028, 0.068, 1.0)  # deep shadowed midnight-indigo
        el_m = ramp.color_ramp.elements.new(0.58)
        el_m.color = (0.016, 0.105, 0.135, 1.0)                          # dark nocturnal emerald-teal
        ramp.color_ramp.elements[2].position = 0.88
        ramp.color_ramp.elements[2].color = (*leaf_tint, 1.0)            # muted bioluminescent teal edge
    nt.links.new(n_var.outputs["Fac"], ramp.inputs["Fac"])
    col_out = ramp.outputs["Color"]

    # Underside-facing directional mask (Normal.Z < 0 => glowing underside, Normal.Z > 0 => dark shadowed top!)
    sep_n = nt.nodes.new("ShaderNodeSeparateXYZ")
    nt.links.new(geo.outputs["Normal"], sep_n.inputs["Vector"])
    mr_under = nt.nodes.new("ShaderNodeMapRange")
    mr_under.clamp = True
    mr_under.inputs["From Min"].default_value = -0.75
    mr_under.inputs["From Max"].default_value = 0.35
    mr_under.inputs["To Min"].default_value = 1.0
    mr_under.inputs["To Max"].default_value = 0.14 if not is_under else 0.32
    nt.links.new(sep_n.outputs["Z"], mr_under.inputs["Value"])

    # Glowing bioluminescent emission tint (warmer aqua-cyan on undersides, subtle deep teal on outer veins)
    em_ramp = nt.nodes.new("ShaderNodeValToRGB")
    em_ramp.color_ramp.elements[0].position = 0.25
    em_ramp.color_ramp.elements[0].color = (0.02, 0.36, 0.48, 1.0)
    em_ramp.color_ramp.elements[1].position = 0.82
    em_ramp.color_ramp.elements[1].color = (0.08, 0.80, 0.88, 1.0) if is_under else (0.04, 0.62, 0.72, 1.0)
    nt.links.new(n_var.outputs["Fac"], em_ramp.inputs["Fac"])

    tex = None
    em_str_socket = None
    bump_out = None
    if img_path and os.path.isfile(img_path):
        tex = nt.nodes.new("ShaderNodeTexImage")
        tex.image = bpy.data.images.load(img_path, check_existing=True)
        bw = nt.nodes.new("ShaderNodeRGBToBW")
        nt.links.new(tex.outputs["Color"], bw.inputs["Color"])

        # Isolate bright leaf midribs/veins for delicate localized bioluminescence
        mr_vein = nt.nodes.new("ShaderNodeMapRange")
        mr_vein.clamp = True
        mr_vein.inputs["From Min"].default_value = 0.20
        mr_vein.inputs["From Max"].default_value = 0.56
        mr_vein.inputs["To Min"].default_value = (0.35 if is_under else 0.04) * emissive_strength
        mr_vein.inputs["To Max"].default_value = (1.10 if is_under else 0.38) * emissive_strength
        nt.links.new(bw.outputs["Val"], mr_vein.inputs["Value"])

        mul_em = nt.nodes.new("ShaderNodeMath")
        mul_em.operation = "MULTIPLY"
        nt.links.new(mr_vein.outputs["Result"], mul_em.inputs[0])
        nt.links.new(mr_under.outputs["Result"], mul_em.inputs[1])
        em_str_socket = mul_em.outputs["Value"]

        # Subtle leaf vein micro-bump so dark outer leaves catch cool moonlight/cyan speculars
        bump = nt.nodes.new("ShaderNodeBump")
        bump.inputs["Strength"].default_value = 0.18 if style_mode != "stylized_aaa" else 0.08
        bump.inputs["Distance"].default_value = 0.02
        nt.links.new(bw.outputs["Val"], bump.inputs["Height"])
        bump_out = bump.outputs["Normal"]

    bsdf = nt.nodes.new("ShaderNodeBsdfPrincipled")
    bsdf.inputs["Roughness"].default_value = 0.36
    if "Specular IOR Level" in bsdf.inputs:
        bsdf.inputs["Specular IOR Level"].default_value = 0.52
    if "Coat Weight" in bsdf.inputs and style_mode != "stylized_aaa":
        bsdf.inputs["Coat Weight"].default_value = 0.22
        if "Coat Roughness" in bsdf.inputs:
            bsdf.inputs["Coat Roughness"].default_value = 0.26
    nt.links.new(col_out, bsdf.inputs["Base Color"])
    if bump_out is not None:
        nt.links.new(bump_out, bsdf.inputs["Normal"])
    if "Emission Color" in bsdf.inputs and "Emission Strength" in bsdf.inputs:
        nt.links.new(em_ramp.outputs["Color"], bsdf.inputs["Emission Color"])
        if em_str_socket is not None:
            nt.links.new(em_str_socket, bsdf.inputs["Emission Strength"])
        else:
            bsdf.inputs["Emission Strength"].default_value = (0.55 if is_under else 0.14) * emissive_strength

    transl = nt.nodes.new("ShaderNodeBsdfTranslucent")
    nt.links.new(em_ramp.outputs["Color"], transl.inputs["Color"])
    if bump_out is not None:
        nt.links.new(bump_out, transl.inputs["Normal"])
    mix_tl = nt.nodes.new("ShaderNodeMixShader")
    mix_tl.inputs["Fac"].default_value = 0.34 if is_under else 0.24
    nt.links.new(bsdf.outputs["BSDF"], mix_tl.inputs[1])
    nt.links.new(transl.outputs["BSDF"], mix_tl.inputs[2])

    if tex is not None:
        transp = nt.nodes.new("ShaderNodeBsdfTransparent")
        mix_a = nt.nodes.new("ShaderNodeMixShader")
        nt.links.new(tex.outputs["Alpha"], mix_a.inputs["Fac"])
        nt.links.new(transp.outputs["BSDF"], mix_a.inputs[1])
        nt.links.new(mix_tl.outputs["Shader"], mix_a.inputs[2])
        nt.links.new(mix_a.outputs["Shader"], out.inputs["Surface"])
    else:
        nt.links.new(mix_tl.outputs["Shader"], out.inputs["Surface"])
    return mat


def build_alien_moss_soil_material(mat_name: str = "v4_alien_basalt_moss", style_mode: str = "cinema_blender"):
    """Dark volcanic ash-humus soil patched with moody deep emerald-teal alien moss for tree root mounds."""
    import bpy

    if mat_name in bpy.data.materials:
        return bpy.data.materials[mat_name]
    mat = bpy.data.materials.new(mat_name)
    mat.use_nodes = True
    nt = mat.node_tree
    bsdf = next(n for n in nt.nodes if n.type == "BSDF_PRINCIPLED")
    geo = nt.nodes.new("ShaderNodeNewGeometry")

    n_moss = nt.nodes.new("ShaderNodeTexNoise")
    n_moss.inputs["Scale"].default_value = 1.45
    n_moss.inputs["Detail"].default_value = 6.0
    n_moss.inputs["Roughness"].default_value = 0.72
    nt.links.new(geo.outputs["Position"], n_moss.inputs["Vector"])

    n_fin = nt.nodes.new("ShaderNodeTexNoise")
    n_fin.inputs["Scale"].default_value = 10.0
    n_fin.inputs["Detail"].default_value = 7.0
    nt.links.new(geo.outputs["Position"], n_fin.inputs["Vector"])

    ramp = nt.nodes.new("ShaderNodeValToRGB")
    ramp.color_ramp.elements[0].position = 0.28
    ramp.color_ramp.elements[0].color = (0.032, 0.036, 0.048, 1.0)  # damp dark volcanic ash soil
    el_m = ramp.color_ramp.elements.new(0.58)
    el_m.color = (0.025, 0.085, 0.090, 1.0)                          # deep twilight teal-moss
    ramp.color_ramp.elements[2].position = 0.84
    ramp.color_ramp.elements[2].color = (0.045, 0.165, 0.155, 1.0)  # subtle alien velvet moss
    nt.links.new(n_moss.outputs["Fac"], ramp.inputs["Fac"])

    ao = nt.nodes.new("ShaderNodeAmbientOcclusion")
    ao.samples = 8
    ao.inputs["Distance"].default_value = 1.4
    nt.links.new(ramp.outputs["Color"], ao.inputs["Color"])
    mix_ao = nt.nodes.new("ShaderNodeMix")
    mix_ao.data_type = "RGBA"
    mix_ao.blend_type = "MULTIPLY"
    mix_ao.inputs["Factor"].default_value = 0.52
    nt.links.new(ramp.outputs["Color"], mix_ao.inputs[6])
    nt.links.new(ao.outputs["AO"], mix_ao.inputs[7])
    nt.links.new(mix_ao.outputs[2], bsdf.inputs["Base Color"])

    bsdf.inputs["Roughness"].default_value = 0.76
    bump = nt.nodes.new("ShaderNodeBump")
    bump.inputs["Strength"].default_value = 0.52 if style_mode != "stylized_aaa" else 0.22
    bump.inputs["Distance"].default_value = 0.04
    nt.links.new(n_fin.outputs["Fac"], bump.inputs["Height"])
    nt.links.new(bump.outputs["Normal"], bsdf.inputs["Normal"])
    return mat


def build_alien_spore_pod_material(mat_name: str = "v4_alien_spore_pods", style_mode: str = "cinema_blender"):
    """Delicate hanging translucent amber/cyan bioluminescent alien spore-pod shader (saturated glow, never clipped white)."""
    import bpy

    if mat_name in bpy.data.materials:
        return bpy.data.materials[mat_name]
    mat = bpy.data.materials.new(mat_name)
    mat.use_nodes = True
    nt = mat.node_tree
    bsdf = next(n for n in nt.nodes if n.type == "BSDF_PRINCIPLED")
    geo = nt.nodes.new("ShaderNodeNewGeometry")
    lw = nt.nodes.new("ShaderNodeLayerWeight")
    lw.inputs["Blend"].default_value = 0.38

    n_col = nt.nodes.new("ShaderNodeTexNoise")
    n_col.inputs["Scale"].default_value = 0.62
    nt.links.new(geo.outputs["Position"], n_col.inputs["Vector"])

    # Alternate deeply saturated warm amber-gold pods and electric-cyan pods organically across the canopy!
    ramp = nt.nodes.new("ShaderNodeValToRGB")
    ramp.color_ramp.elements[0].position = 0.36
    ramp.color_ramp.elements[0].color = (1.0, 0.38, 0.03, 1.0)    # rich molten amber-gold spore pod
    ramp.color_ramp.elements[1].position = 0.64
    ramp.color_ramp.elements[1].color = (0.03, 0.72, 1.0, 1.0)    # rich electric-cyan spore pod
    nt.links.new(n_col.outputs["Fac"], ramp.inputs["Fac"])

    nt.links.new(ramp.outputs["Color"], bsdf.inputs["Base Color"])
    bsdf.inputs["Roughness"].default_value = 0.18
    if "Coat Weight" in bsdf.inputs:
        bsdf.inputs["Coat Weight"].default_value = 0.55

    # Calibrated jewel-like core glow (vivid amber/cyan under AgX, zero white blowout!)
    mr_em = nt.nodes.new("ShaderNodeMapRange")
    mr_em.clamp = True
    mr_em.inputs["From Min"].default_value = 0.0
    mr_em.inputs["From Max"].default_value = 1.0
    mr_em.inputs["To Min"].default_value = 2.0 if style_mode != "stylized_aaa" else 1.7
    mr_em.inputs["To Max"].default_value = 0.75
    nt.links.new(lw.outputs["Facing"], mr_em.inputs["Value"])

    if "Emission Color" in bsdf.inputs and "Emission Strength" in bsdf.inputs:
        nt.links.new(ramp.outputs["Color"], bsdf.inputs["Emission Color"])
        nt.links.new(mr_em.outputs["Result"], bsdf.inputs["Emission Strength"])
    return mat


def build_biolum_crystal_material(
    kind: str = "cyan",
    mat_name: str | None = None,
    style_mode: str = "cinema_blender",
):
    """Translucent glowing faceted alien mineral crystal shader (prefers env_materials `build_biolum_crystal_material`)."""
    import bpy

    k = "amethyst" if str(kind).lower() in ("amethyst", "purple", "violet") else "cyan"
    mname = mat_name or (f"v4_biolum_crystal_{k}")
    if mname in bpy.data.materials:
        return bpy.data.materials[mname]

    role = f"biolum_crystal_{k}"
    existing = _try_env_v4_material(mname, role, style_mode=style_mode)
    if existing is not None:
        return existing

    try:
        import env_materials  # type: ignore

        builder = getattr(env_materials, "build_biolum_crystal_material", None)
        if callable(builder):
            return builder(kind=k, mat_name=mname, style_mode=style_mode)
    except Exception:
        pass

    mat = bpy.data.materials.new(mname)
    mat.use_nodes = True
    nt = mat.node_tree
    bsdf = next(n for n in nt.nodes if n.type == "BSDF_PRINCIPLED")
    tc = nt.nodes.new("ShaderNodeTexCoord")
    sep_uv = nt.nodes.new("ShaderNodeSeparateXYZ")
    nt.links.new(tc.outputs["UV"], sep_uv.inputs["Vector"])
    lw = nt.nodes.new("ShaderNodeLayerWeight")
    lw.inputs["Blend"].default_value = 0.35

    base_col = (0.08, 0.85, 1.0, 1.0) if k == "cyan" else (0.62, 0.22, 1.0, 1.0)
    deep_col = (0.02, 0.24, 0.38, 1.0) if k == "cyan" else (0.20, 0.05, 0.38, 1.0)

    # Rich mineral gradient: deeper smoky crystalline base -> glowing luminous tip
    ramp = nt.nodes.new("ShaderNodeValToRGB")
    ramp.color_ramp.elements[0].position = 0.05
    ramp.color_ramp.elements[0].color = deep_col
    ramp.color_ramp.elements[1].position = 0.78
    ramp.color_ramp.elements[1].color = base_col
    nt.links.new(sep_uv.outputs["Y"], ramp.inputs["Fac"])

    nt.links.new(ramp.outputs["Color"], bsdf.inputs["Base Color"])
    bsdf.inputs["Roughness"].default_value = 0.10
    if "IOR" in bsdf.inputs:
        bsdf.inputs["IOR"].default_value = 1.58
    if "Coat Weight" in bsdf.inputs:
        bsdf.inputs["Coat Weight"].default_value = 0.65
        if "Coat Roughness" in bsdf.inputs:
            bsdf.inputs["Coat Roughness"].default_value = 0.04
    if "Transmission Weight" in bsdf.inputs:
        bsdf.inputs["Transmission Weight"].default_value = 0.28

    # Subtle luminous base-to-tip glow (deep jewel interior + subtle glowing tip, never cartoonish outlined edges!)
    mr_em = nt.nodes.new("ShaderNodeMapRange")
    mr_em.clamp = True
    mr_em.inputs["From Min"].default_value = 0.08
    mr_em.inputs["From Max"].default_value = 0.95
    mr_em.inputs["To Min"].default_value = 0.35
    mr_em.inputs["To Max"].default_value = 1.85 if k == "cyan" else 1.75
    nt.links.new(sep_uv.outputs["Y"], mr_em.inputs["Value"])

    if "Emission Color" in bsdf.inputs and "Emission Strength" in bsdf.inputs:
        nt.links.new(ramp.outputs["Color"], bsdf.inputs["Emission Color"])
        nt.links.new(mr_em.outputs["Result"], bsdf.inputs["Emission Strength"])
    return mat


# ------------------------------------------------------------------ Shared Volcanic Basal Rock Collar Helper
def _build_volcanic_rock_collar(
    name: str,
    origin: tuple[float, float, float],
    radius: float,
    top_h: float,
    depth_below: float,
    rock_mat,
    collection,
    rng: random.Random,
):
    """Build a sculpted dark volcanic basalt collar mound extending cleanly `depth_below` studs beneath `origin.z`
    so trees and crystal spires NEVER float on uneven sloped exoplanet terrain."""
    import bmesh
    import bpy
    from mathutils import Euler, Matrix

    bm = bmesh.new()
    uv = bm.loops.layers.uv.verify()

    # Central stepped angular volcanic mound extending deep into terrain (-depth_below .. +top_h)
    z_bot = -abs(depth_below)
    n_seg = 12
    # 3 vertical rings: buried deep skirt -> mid shoulder -> top crown
    ring_specs = [
        (z_bot, radius * 1.18, 0.14),
        (z_bot * 0.15, radius * 1.02, 0.18),
        (top_h * 0.65, radius * 0.72, 0.16),
        (top_h, radius * 0.34, 0.10),
    ]
    ph = rng.uniform(0.0, 6.28)
    rings = []
    for rz, rr, jag in ring_specs:
        ring = []
        for s in range(n_seg):
            a = 2.0 * math.pi * (s / n_seg)
            r_loc = rr * (1.0 + jag * math.sin(3.0 * a + ph) + (jag * 0.55) * math.cos(5.0 * a - ph * 1.4))
            z_jit = rng.uniform(-0.06, 0.08) * top_h if rz > z_bot + 0.05 else 0.0
            ring.append(bm.verts.new((math.cos(a) * r_loc, math.sin(a) * r_loc, rz + z_jit)))
        rings.append(ring)

    for r0, r1 in zip(rings[:-1], rings[1:]):
        for s in range(n_seg):
            sn = (s + 1) % n_seg
            try:
                f = bm.faces.new((r0[s], r0[sn], r1[sn], r1[s]))
                f.smooth = False
            except ValueError:
                pass
    # Cap top & bottom
    v_top = bm.verts.new((0.0, 0.0, top_h * 1.06))
    v_bot = bm.verts.new((0.0, 0.0, z_bot))
    for s in range(n_seg):
        sn = (s + 1) % n_seg
        try:
            f_t = bm.faces.new((rings[-1][s], rings[-1][sn], v_top))
            f_t.smooth = False
            f_b = bm.faces.new((rings[0][sn], rings[0][s], v_bot))
            f_b.smooth = False
        except ValueError:
            pass

    # 6 interlocking jagged basalt collar outcrops gripping the perimeter & plunging below z_bot
    for oi in range(6):
        a = (2.0 * math.pi * oi / 6.0) + rng.uniform(-0.30, 0.30)
        dist = radius * rng.uniform(0.48, 0.86)
        ox, oy = math.cos(a) * dist, math.sin(a) * dist
        sx = radius * rng.uniform(0.46, 0.72)
        sy = radius * rng.uniform(0.38, 0.60)
        sh = (top_h + abs(z_bot)) * rng.uniform(0.72, 0.96)
        oz = z_bot + sh * 0.44
        tm = (
            Matrix.Translation((ox, oy, oz))
            @ Euler((rng.uniform(-0.22, 0.22), rng.uniform(-0.22, 0.22), a + rng.uniform(-0.4, 0.4)), "XYZ").to_matrix().to_4x4()
            @ Matrix.Diagonal((sx, sy, sh, 1.0))
        )
        res = bmesh.ops.create_icosphere(bm, subdivisions=2, radius=0.5, matrix=tm)
        for v in res["verts"]:
            # Organic craggy volcanic basalt rock displacement
            jit = 1.0 + 0.14 * math.sin(v.co.x * 5.2 + oi) * math.cos(v.co.y * 5.6 - oi)
            v.co.x = ox + (v.co.x - ox) * jit
            v.co.y = oy + (v.co.y - oy) * jit
            if v.co.z < z_bot:
                v.co.z = z_bot
        for f in {f for v in res["verts"] for f in v.link_faces}:
            f.smooth = False

    bmesh.ops.recalc_face_normals(bm, faces=bm.faces)
    _assign_box_uvs_faces(list(bm.faces), uv, tile=3.2)
    me = bpy.data.meshes.new(name)
    bm.to_mesh(me)
    bm.free()
    me.materials.append(rock_mat)
    ob = bpy.data.objects.new(name, me)
    ob.location = origin
    collection.objects.link(ob)
    return ob


def _build_layered_basalt_moss_mound(
    name: str,
    origin: tuple[float, float, float],
    radius: float,
    top_h: float,
    depth_below: float,
    rock_mat,
    moss_mat,
    collection,
    rng: random.Random,
):
    """Build a sculpted, smooth-shaded layered dark basalt-and-moss mound extending deeply (`-depth_below..+top_h`)
    so flared alien tree trunk bases & fused buttress roots seat organically with ZERO air gaps."""
    import bmesh
    import bpy
    from mathutils import Euler, Matrix

    bm = bmesh.new()
    uv = bm.loops.layers.uv.verify()

    z_bot = -abs(depth_below)
    ph1 = rng.uniform(0.0, 6.28)
    ph2 = rng.uniform(0.0, 6.28)

    def _mound_z(x: float, y: float) -> float:
        r = math.hypot(x, y)
        a = math.atan2(y, x)
        # Organic lobed radial footprint
        r_eff = radius * (1.0 + 0.14 * math.sin(3.0 * a + ph1) + 0.08 * math.cos(5.0 * a - ph2))
        t = min(1.0, r / max(0.25, r_eff))
        # Broad terraced volcanic hill profile (stays thick underneath all fused buttress roots!)
        dome = (1.0 - t * t) ** 1.15
        terrace = 0.06 * top_h * math.sin(t * 2.0 * math.pi)
        lump = 0.055 * top_h * math.sin(x * 2.8 + ph1) * math.cos(y * 3.1 + ph2)
        return (z_bot * 0.12) + (top_h - z_bot * 0.12) * dome + terrace + lump

    # 1. Smooth-shaded sculpted mossy volcanic soil-and-rock mound (8 radial rings x 18 segments + deep skirt!)
    n_rad = 7
    n_ang = 18
    v_center = bm.verts.new((0.0, 0.0, _mound_z(0.0, 0.0)))
    rings = []
    for ir in range(1, n_rad + 1):
        tr = ir / n_rad
        ring = []
        for ia in range(n_ang):
            a = 2.0 * math.pi * (ia / n_ang)
            r_eff = radius * (1.0 + 0.14 * math.sin(3.0 * a + ph1) + 0.08 * math.cos(5.0 * a - ph2))
            rad = r_eff * tr
            x, y = math.cos(a) * rad, math.sin(a) * rad
            z = _mound_z(x, y) if ir < n_rad else z_bot  # outer skirt plunges cleanly below terrain!
            ring.append(bm.verts.new((x, y, z)))
        rings.append(ring)

    # Inner mossy cap (mat_index = 1), outer volcanic rock flank & skirt (mat_index = 0)
    for ia in range(n_ang):
        ian = (ia + 1) % n_ang
        try:
            f = bm.faces.new((v_center, rings[0][ia], rings[0][ian]))
            f.smooth = True
            f.material_index = 1
        except ValueError:
            pass
    for ri, (r0, r1) in enumerate(zip(rings[:-1], rings[1:])):
        m_idx = 1 if ri <= 2 else 0
        for ia in range(n_ang):
            ian = (ia + 1) % n_ang
            try:
                f = bm.faces.new((r0[ia], r1[ia], r1[ian], r0[ian]))
                f.smooth = True
                f.material_index = m_idx
            except ValueError:
                pass

    # 2. 6 smooth layered dark volcanic basalt shelf boulders embedded solidly around the lower perimeter
    for oi in range(6):
        a = (2.0 * math.pi * oi / 6.0) + rng.uniform(-0.28, 0.28)
        dist = radius * rng.uniform(0.52, 0.84)
        ox, oy = math.cos(a) * dist, math.sin(a) * dist
        sx = radius * rng.uniform(0.42, 0.64)
        sy = radius * rng.uniform(0.34, 0.52)
        sh = (top_h + abs(z_bot)) * rng.uniform(0.55, 0.78)
        oz = _mound_z(ox, oy) - sh * 0.34
        tm = (
            Matrix.Translation((ox, oy, oz))
            @ Euler((rng.uniform(-0.18, 0.18), rng.uniform(-0.18, 0.18), a + rng.uniform(-0.4, 0.4)), "XYZ").to_matrix().to_4x4()
            @ Matrix.Diagonal((sx, sy, sh, 1.0))
        )
        res = bmesh.ops.create_icosphere(bm, subdivisions=2, radius=0.5, matrix=tm)
        for v in res["verts"]:
            # Layered horizontal strata flattening on volcanic basalt shelf rocks
            jit = 1.0 + 0.12 * math.sin(v.co.x * 4.5 + oi) * math.cos(v.co.y * 4.8 - oi)
            v.co.x = ox + (v.co.x - ox) * jit
            v.co.y = oy + (v.co.y - oy) * jit
            if v.co.z < z_bot:
                v.co.z = z_bot
        for f in {f for v in res["verts"] for f in v.link_faces}:
            f.smooth = True
            f.material_index = 0

    bmesh.ops.recalc_face_normals(bm, faces=bm.faces)
    _assign_box_uvs_faces(list(bm.faces), uv, tile=3.4)
    me = bpy.data.meshes.new(name)
    bm.to_mesh(me)
    bm.free()
    me.materials.append(rock_mat)
    me.materials.append(moss_mat)
    ob = bpy.data.objects.new(name, me)
    ob.location = origin
    collection.objects.link(ob)
    return ob, _mound_z


# ------------------------------------------------------------------ Alien Bioluminescent Canopy Tree Builder
def build_alien_luminescent_tree(
    name: str,
    origin: tuple[float, float, float],
    height: float,
    collection,
    bark_mat=None,
    leaf_mat=None,
    pod_mat=None,
    rock_mat=None,
    seed: int = 71,
    style_mode: str = "cinema_blender",
) -> list[Any]:
    """Generate a sculptural dark-obsidian alien bioluminescent canopy tree with thick flared volcanic trunk base
    embedded deeply (`z: -0.95..+0.95`) into a smooth sculpted layered basalt-and-moss mound (zero floating
    spider-leg roots!), spiraling arching limbs, natural 2-tone organic bioluminescent canopy (shadowed dark
    indigo-emerald outer leaves + softly glowing cyan/teal undersides), and hanging translucent spore pods."""
    import bmesh
    import bpy
    from mathutils import Matrix, Vector

    rng = random.Random(seed)
    h_scale = max(0.55, height / 12.0)
    b_mat = bark_mat or build_alien_bark_material(style_mode=style_mode)
    if leaf_mat is not None:
        l_mat_outer = leaf_mat
        l_mat_under = leaf_mat
    else:
        l_mat_outer = build_alien_leaf_material(
            mat_name="v4_alien_biolum_leaves_outer", style_mode=style_mode, layer="outer"
        )
        l_mat_under = build_alien_leaf_material(
            mat_name="v4_alien_biolum_leaves_glow", style_mode=style_mode, layer="underside"
        )
    p_mat = pod_mat or build_alien_spore_pod_material(style_mode=style_mode)
    r_mat = rock_mat or build_obsidian_rock_material(style_mode=style_mode)
    m_mat = build_alien_moss_soil_material(style_mode=style_mode)

    # 1. Sculpted smooth layered dark basalt-and-moss mound extending deeply below origin.z (-0.98 .. +0.92)
    collar_r = max(1.85, height * 0.175)
    collar_h = max(0.86, height * 0.080)
    ob_rock, mound_z_fn = _build_layered_basalt_moss_mound(
        name=f"{name}_RockCollar",
        origin=origin,
        radius=collar_r,
        top_h=collar_h,
        depth_below=0.98,
        rock_mat=r_mat,
        moss_mat=m_mat,
        collection=collection,
        rng=rng,
    )

    bm_wood = bmesh.new()
    bm_leaf = bmesh.new()
    bm_pods = bmesh.new()
    uv_wood = bm_wood.loops.layers.uv.verify()
    uv_leaf = bm_leaf.loops.layers.uv.verify()
    uv_pods = bm_pods.loops.layers.uv.verify()

    trunk_h = height * rng.uniform(0.42, 0.50)
    r_base = max(0.50, height * 0.044)
    r_top = r_base * rng.uniform(0.50, 0.58)

    # 2. Thick continuously flared gnarled volcanic trunk embedded deeply (-0.95 .. trunk_h) into the basalt mound!
    spin_az = rng.uniform(0.0, 2.0 * math.pi)
    swirl_r = rng.uniform(0.42, 0.85) * h_scale
    root_lobes = 6
    root_phase = rng.uniform(0.0, 6.28)

    # Split trunk into deeply-buried flared collar (-0.95 -> collar_h+1.6) seamlessly meeting upper twisted trunk
    trunk_ctrl = [
        Vector((0.0, 0.0, -0.95)),
        Vector((0.0, 0.0, collar_h * 0.65)),
        Vector((math.cos(spin_az) * swirl_r * 0.28, math.sin(spin_az) * swirl_r * 0.28, collar_h + (trunk_h - collar_h) * 0.34)),
        Vector((math.cos(spin_az + 1.15) * swirl_r * 0.68, math.sin(spin_az + 1.15) * swirl_r * 0.68, trunk_h * 0.68)),
        Vector((math.cos(spin_az + 2.05) * swirl_r * 0.52, math.sin(spin_az + 2.05) * swirl_r * 0.52, trunk_h)),
    ]
    trunk_pts = _sample_spline(trunk_ctrl, steps_per_seg=4)
    _add_smooth_tube(
        bm_wood,
        uv_wood,
        trunk_pts,
        r_start=r_base * 1.48,
        r_end=r_top,
        segs=18,
        taper_power=1.18,
        root_flare=0.68,
        root_lobes=root_lobes,
        root_phase=root_phase,
        bark_roughness=0.075,
        bark_phase=rng.uniform(0.0, 6.28),
        cap_tip=True,
    )

    # 6 thick seamlessly-merged buttress root flutes emerging from INSIDE the flared trunk core and gripping the mound!
    for ri in range(root_lobes):
        ra = (2.0 * math.pi * ri / root_lobes) + (-root_phase / root_lobes) + rng.uniform(-0.12, 0.12)
        ca, sa = math.cos(ra), math.sin(ra)
        reach = collar_r * rng.uniform(0.72, 0.90)
        twist = rng.choice((-1.0, 1.0)) * 0.16 * h_scale
        # Start deep inside trunk axis so ZERO cylinder cap edge ever pokes out of the bark!
        x0, y0 = ca * 0.06, sa * 0.06
        x1, y1 = ca * (r_base * 0.92), sa * (r_base * 0.92)
        x2, y2 = ca * (reach * 0.64) - sa * twist * 0.6, sa * (reach * 0.64) + ca * twist * 0.6
        x3, y3 = ca * reach - sa * twist, sa * reach + ca * twist
        p0 = Vector((x0, y0, collar_h + rng.uniform(0.65, 1.05) * h_scale))
        p1 = Vector((x1, y1, mound_z_fn(x1, y1) + 0.14 * h_scale))
        p2 = Vector((x2, y2, mound_z_fn(x2, y2) - 0.02))
        p3 = Vector((x3, y3, -0.92))
        _add_smooth_tube(
            bm_wood,
            uv_wood,
            _sample_spline([p0, p1, p2, p3], steps_per_seg=3),
            r_start=r_base * rng.uniform(0.46, 0.56),
            r_end=r_base * 0.16,
            segs=8,
            taper_power=0.88,
            bark_roughness=0.06,
            bark_phase=rng.uniform(0.0, 6.28),
            cap_tip=True,
        )

    def _trunk_at(tf: float):
        idx_f = max(0.0, min(1.0, tf)) * (len(trunk_pts) - 1)
        i0 = min(len(trunk_pts) - 2, int(math.floor(idx_f)))
        return trunk_pts[i0].lerp(trunk_pts[i0 + 1], idx_f - i0), (r_top + (r_base - r_top) * ((1.0 - tf) ** 0.80))

    # 3. Spiraling umbrella-arching alien limbs -> secondary branches -> fine drooping tips
    canopy_nodes: list[tuple[Vector, Vector, float]] = []  # (pos, outward_dir, scale)
    pod_hang_pts: list[tuple[Vector, float]] = []          # (branch_underside_pos, hang_len)

    n_limbs = 6
    limb_az0 = rng.uniform(0.0, 6.28)
    limb_specs = []
    for li in range(n_limbs):
        t_dep = 0.72 + 0.26 * ((li * 0.618034) % 1.0)
        az = limb_az0 + (2.0 * math.pi * li / n_limbs) + rng.uniform(-0.24, 0.24)
        blen = height * rng.uniform(0.38, 0.50)
        limb_specs.append((t_dep, az, blen, False))
    limb_specs.append((0.97, rng.uniform(0.0, 6.28), height * rng.uniform(0.36, 0.44), True))

    for t_dep, az, blen, is_apex in limb_specs:
        p0, r_tr = _trunk_at(t_dep)
        ca, sa = math.cos(az), math.sin(az)
        fwd = Vector((ca, sa, 0.0))
        lat = Vector((-sa, ca, 0.0))
        swirl = rng.choice((-1.0, 1.0)) * rng.uniform(0.45, 0.95) * h_scale

        # Signature alien umbrella arch: rises gracefully then sweeps wide horizontally and curves gently at outer tip!
        if is_apex:
            p1 = p0 + fwd * (blen * 0.25) + lat * (swirl * 0.45) + Vector((0.0, 0.0, blen * 0.48))
            p2 = p0 + fwd * (blen * 0.62) - lat * (swirl * 0.35) + Vector((0.0, 0.0, blen * 0.82))
            p3 = p0 + fwd * (blen * 0.92) + lat * (swirl * 0.25) + Vector((0.0, 0.0, blen * 0.92))
        else:
            rise = blen * rng.uniform(0.56, 0.78)
            p1 = p0 + fwd * (blen * 0.30) + lat * (swirl * 0.42) + Vector((0.0, 0.0, rise * 0.62))
            p2 = p0 + fwd * (blen * 0.68) - lat * (swirl * 0.30) + Vector((0.0, 0.0, rise * 1.02))
            p3 = p0 + fwd * blen + lat * (swirl * 0.35) + Vector((0.0, 0.0, rise * rng.uniform(0.76, 0.96)))

        b_pts = _sample_spline([p0, p1, p2, p3], steps_per_seg=3)
        r_b0 = r_tr * (0.88 if is_apex else rng.uniform(0.44, 0.56))
        r_b1 = max(0.032, r_base * 0.12)
        _add_smooth_tube(
            bm_wood,
            uv_wood,
            b_pts,
            r_start=r_b0,
            r_end=r_b1,
            segs=9,
            taper_power=0.86,
            bark_roughness=0.045,
            bark_phase=rng.uniform(0.0, 6.28),
            cap_tip=True,
        )

        # Hang 2 delicate bioluminescent spore pods underneath the mid/outer arching bough!
        if not is_apex:
            for pf in (0.48, 0.78):
                pi0 = min(len(b_pts) - 2, int(pf * (len(b_pts) - 1)))
                pod_hang_pts.append((b_pts[pi0].lerp(b_pts[pi0 + 1], 0.5), rng.uniform(0.75, 1.55) * h_scale))

        # 3 arching secondary branches per bough -> umbrella frond tips
        for si in range(3):
            sf = 0.38 + 0.52 * (si / 2.0)
            i0 = min(len(b_pts) - 2, int(sf * (len(b_pts) - 1)))
            s_orig = b_pts[i0].lerp(b_pts[i0 + 1], 0.5)
            side = 1.0 if (si % 2 == 0) else -1.0
            s_az = az + side * rng.uniform(0.45, 1.08)
            s_len = blen * rng.uniform(0.42, 0.62)
            sfwd = Vector((math.cos(s_az), math.sin(s_az), 0.0))
            s_mid = s_orig + sfwd * (s_len * 0.55) + Vector((0.0, 0.0, s_len * rng.uniform(0.22, 0.42)))
            s_tip = s_orig + sfwd * s_len + Vector((0.0, 0.0, s_len * rng.uniform(0.05, 0.24)))
            s_pts = _sample_spline([s_orig, s_mid, s_tip], steps_per_seg=2)
            _add_smooth_tube(
                bm_wood,
                uv_wood,
                s_pts,
                r_start=max(0.035, r_b0 * 0.44),
                r_end=max(0.015, r_base * 0.05),
                segs=6,
                cap_tip=True,
            )
            canopy_nodes.append((s_mid, (sfwd + Vector((0.0, 0.0, 0.25))).normalized(), 0.96))
            canopy_nodes.append((s_tip, (sfwd + Vector((0.0, 0.0, 0.08))).normalized(), 0.88))
            if rng.random() < 0.42:
                pod_hang_pts.append((s_mid, rng.uniform(0.58, 1.18) * h_scale))

        canopy_nodes.append((b_pts[-1], (fwd + Vector((0.0, 0.0, 0.16))).normalized(), 1.05))

    # 4. Natural 2-tone umbrella-like curved V-folded bioluminescent foliage:
    #    - Outer/upper crown (mat_index=0): deep shadowed dark indigo-emerald leaves
    #    - Inner/lower underside tier (mat_index=1): luminous cyan/teal bioluminescent undersides above spore pods!
    min_leaf_z = trunk_h * 0.96
    z_canopy_mid = trunk_h + (height - trunk_h) * 0.46
    for node_pos, out_dir, n_sc in canopy_nodes:
        n_cl = rng.randint(4, 6)
        for cl_i in range(n_cl):
            az_j = rng.uniform(0.0, 6.28)
            r_xy = rng.uniform(0.16, 1.25) * h_scale
            dz = rng.uniform(-0.34, 0.46) * h_scale
            pos = node_pos + Vector((math.cos(az_j) * r_xy, math.sin(az_j) * r_xy, dz))
            if pos.z < min_leaf_z:
                continue
            # Assign lower/inner underside layer to glowing underside shader; upper/outer crown to dark indigo-emerald!
            is_inner_glow = (dz < -0.05 * h_scale) or (pos.z < z_canopy_mid and cl_i == 0)
            m_idx = 1 if (is_inner_glow and l_mat_under is not l_mat_outer) else 0

            fan_az = math.atan2(out_dir.y, out_dir.x) + rng.uniform(-1.05, 1.05)
            fan_el = rng.uniform(-0.28, 0.16) if is_inner_glow else rng.uniform(-0.14, 0.36)
            aim = Vector((math.cos(fan_az) * math.cos(fan_el), math.sin(fan_az) * math.cos(fan_el), math.sin(fan_el))).normalized()
            q = Vector((0.0, 0.0, 1.0)).rotation_difference(aim)
            base_m = Matrix.Translation(pos) @ q.to_matrix().to_4x4()
            sc = 1.68 * n_sc * rng.uniform(0.72, 1.28) * h_scale
            roll0 = rng.uniform(-0.4, 0.4)
            for ci, tw in enumerate((roll0, roll0 + rng.uniform(0.38 * math.pi, 0.54 * math.pi))):
                tm = base_m @ Matrix.Rotation(tw, 4, "Z") @ Matrix.Rotation(rng.uniform(-0.18, 0.18), 4, "X")
                _add_vfolded_sprig_card(
                    bm_leaf,
                    uv_leaf,
                    tm=tm,
                    width=sc * rng.uniform(0.64, 0.80),
                    length=sc * (1.0 if ci == 0 else rng.uniform(0.84, 1.06)),
                    v_fold=rng.uniform(0.16, 0.28),
                    arch=rng.uniform(0.16, 0.28),
                    droop=rng.uniform(0.14, 0.26),
                    mat_index=m_idx,
                )

    # 5. Delicate hanging glowing translucent spore pods suspended on slender curving tendrils!
    for attach_p, hang_len in pod_hang_pts[:18]:
        sway_x = rng.uniform(-0.16, 0.16) * h_scale
        sway_y = rng.uniform(-0.16, 0.16) * h_scale
        p_top = attach_p + Vector((0.0, 0.0, 0.02))
        p_mid = attach_p + Vector((sway_x * 0.55, sway_y * 0.55, -hang_len * 0.52))
        p_end = attach_p + Vector((sway_x, sway_y, -hang_len))
        # Slender dark tendril connecting pod solidly to branch underside (zero floating pods!)
        _add_smooth_tube(
            bm_wood,
            uv_wood,
            _sample_spline([p_top, p_mid, p_end], steps_per_seg=2),
            r_start=0.022 * h_scale,
            r_end=0.012 * h_scale,
            segs=4,
            cap_tip=False,
        )
        # Sculpted fluted teardrop lantern spore capsule hanging at p_end
        pod_r = rng.uniform(0.14, 0.23) * h_scale
        pod_h = rng.uniform(0.36, 0.58) * h_scale
        pod_prof = [
            (0.00, 0.22),
            (0.16, 0.56),
            (0.42, 0.96),
            (0.68, 1.00),
            (0.88, 0.62),
            (1.00, 0.12),
        ]
        n_ps = 10
        p_rings = []
        for pf, pr in pod_prof:
            pz = p_end.z - pf * pod_h
            pr_ring = []
            for s in range(n_ps):
                a = 2.0 * math.pi * (s / n_ps)
                flute = 1.0 + 0.10 * math.cos(5.0 * a)
                rad = pod_r * pr * flute
                pr_ring.append(bm_pods.verts.new((p_end.x + math.cos(a) * rad, p_end.y + math.sin(a) * rad, pz)))
            p_rings.append((pr_ring, pf))
        for (r0, v0), (r1, v1) in zip(p_rings[:-1], p_rings[1:]):
            for s in range(n_ps):
                sn = (s + 1) % n_ps
                try:
                    f = bm_pods.faces.new((r0[s], r0[sn], r1[sn], r1[s]))
                    f.smooth = True
                    f.loops[0][uv_pods].uv = (s / n_ps, v0)
                    f.loops[1][uv_pods].uv = ((s + 1) / n_ps, v0)
                    f.loops[2][uv_pods].uv = ((s + 1) / n_ps, v1)
                    f.loops[3][uv_pods].uv = (s / n_ps, v1)
                except ValueError:
                    pass
        v_bot_tip = bm_pods.verts.new((p_end.x, p_end.y, p_end.z - pod_h * 1.08))
        for s in range(n_ps):
            sn = (s + 1) % n_ps
            try:
                f = bm_pods.faces.new((p_rings[-1][0][s], p_rings[-1][0][sn], v_bot_tip))
                f.smooth = True
                for lp in f.loops:
                    lp[uv_pods].uv = (0.5, 1.0)
            except ValueError:
                pass

    bmesh.ops.recalc_face_normals(bm_wood, faces=bm_wood.faces)
    me_w = bpy.data.meshes.new(f"{name}_Trunk")
    bm_wood.to_mesh(me_w)
    bm_wood.free()
    me_w.materials.append(b_mat)
    ob_w = bpy.data.objects.new(f"{name}_Trunk", me_w)
    ob_w.location = origin
    collection.objects.link(ob_w)

    me_l = bpy.data.meshes.new(f"{name}_Canopy")
    bm_leaf.to_mesh(me_l)
    bm_leaf.free()
    me_l.materials.append(l_mat_outer)
    if l_mat_under is not l_mat_outer:
        me_l.materials.append(l_mat_under)
    ob_l = bpy.data.objects.new(f"{name}_Canopy", me_l)
    ob_l.location = origin
    collection.objects.link(ob_l)

    bmesh.ops.recalc_face_normals(bm_pods, faces=bm_pods.faces)
    me_p = bpy.data.meshes.new(f"{name}_SporePods")
    bm_pods.to_mesh(me_p)
    bm_pods.free()
    me_p.materials.append(p_mat)
    ob_p = bpy.data.objects.new(f"{name}_SporePods", me_p)
    ob_p.location = origin
    collection.objects.link(ob_p)

    return [ob_w, ob_l, ob_p, ob_rock]


# ------------------------------------------------------------------ Bioluminescent Hexagonal Mineral Crystal Cluster
def build_crystal_mineral_cluster(
    name: str,
    origin: tuple[float, float, float],
    scale: float,
    collection,
    crystal_mat=None,
    rock_mat=None,
    seed: int = 83,
    style_mode: str = "cinema_blender",
) -> list[Any]:
    """Generate a natural radial cluster of 9-12 beveled hexagonal faceted mineral crystal spires
    (varied heights, tilt angles 5-38 deg, crisp pyramid chisel terminations, flat faceted prism normals)
    emerging out of a sculpted dark basalt collar rock mound extending 0.78 studs below origin.z."""
    import bmesh
    import bpy
    from mathutils import Matrix, Vector

    rng = random.Random(seed)
    sc = max(0.35, float(scale))
    default_kind = "cyan" if (seed % 2 == 1) else "amethyst"
    c_mat = crystal_mat or build_biolum_crystal_material(kind=default_kind, style_mode=style_mode)
    r_mat = rock_mat or build_obsidian_rock_material(style_mode=style_mode)

    # 1. Sculpted dark basalt collar mound extending >= 0.78 studs below origin.z (zero floating crystal bases!)
    mound_r = 1.48 * sc
    mound_h = 0.64 * sc
    ob_rock = _build_volcanic_rock_collar(
        name=f"{name}_BasaltBase",
        origin=origin,
        radius=mound_r,
        top_h=mound_h,
        depth_below=max(0.78, 0.72 * sc),
        rock_mat=r_mat,
        collection=collection,
        rng=rng,
    )

    # 2. Radial cluster of 10-12 beveled hexagonal crystal spires buried cleanly into the basalt mound!
    bm = bmesh.new()
    uv = bm.loops.layers.uv.verify()

    def _add_hex_crystal_spire(base_pos: Vector, az: float, tilt_deg: float, length: float, rad: float):
        """Add a single beveled irregular hexagonal prism spire with asymmetric pyramid chisel termination."""
        tilt = math.radians(tilt_deg)
        axis = Vector((math.cos(az) * math.sin(tilt), math.sin(az) * math.sin(tilt), math.cos(tilt))).normalized()
        q = Vector((0.0, 0.0, 1.0)).rotation_difference(axis)
        spin = rng.uniform(0.0, 2.0 * math.pi)
        tm = Matrix.Translation(base_pos) @ q.to_matrix().to_4x4() @ Matrix.Rotation(spin, 4, "Z")

        # Natural slightly irregular hexagonal cross-section (authentic quartz/amethyst habit)
        face_muls = [rng.uniform(0.84, 1.16) for _ in range(6)]
        taper_top = rng.uniform(0.82, 0.96)
        z_bot = -0.45 * sc  # embedded solidly inside basalt collar rock!
        shoulder_z = length * rng.uniform(0.74, 0.84)

        bot_ring = []
        sh_ring = []
        for k in range(6):
            a = 2.0 * math.pi * (k / 6.0)
            rk = rad * face_muls[k]
            # Subtle varied shoulder heights for natural asymmetric mineral chisel facets!
            sh_z_k = shoulder_z + rad * rng.uniform(-0.28, 0.28)
            bot_ring.append(bm.verts.new(tm @ Vector((math.cos(a) * rk * 1.06, math.sin(a) * rk * 1.06, z_bot))))
            sh_ring.append(bm.verts.new(tm @ Vector((math.cos(a) * rk * taper_top, math.sin(a) * rk * taper_top, sh_z_k))))

        apex_off_x = rad * rng.uniform(-0.18, 0.18)
        apex_off_y = rad * rng.uniform(-0.18, 0.18)
        v_apex = bm.verts.new(tm @ Vector((apex_off_x, apex_off_y, length)))
        v_bcenter = bm.verts.new(tm @ Vector((0.0, 0.0, z_bot)))

        spire_verts = set(bot_ring) | set(sh_ring) | {v_apex, v_bcenter}
        spire_faces = []
        for k in range(6):
            kn = (k + 1) % 6
            try:
                f_side = bm.faces.new((bot_ring[k], bot_ring[kn], sh_ring[kn], sh_ring[k]))
                f_tip = bm.faces.new((sh_ring[k], sh_ring[kn], v_apex))
                f_bot = bm.faces.new((bot_ring[kn], bot_ring[k], v_bcenter))
                spire_faces.extend((f_side, f_tip, f_bot))
            except ValueError:
                pass

        # Razor-fine micro-bevel along prism & pyramid ridge edges for subtle gem specular highlights (no thick white outline!)
        spire_edges = list({e for v in spire_verts for e in v.link_edges if v != v_bcenter})
        bev = bmesh.ops.bevel(
            bm,
            geom=spire_edges,
            offset=min(rad * 0.045, 0.011 * sc),
            segments=1,
            profile=0.5,
            affect="EDGES",
            clamp_overlap=True,
        )
        all_faces = [f for f in (set(spire_faces) | set(bev.get("faces", []))) if f.is_valid]
        inv_tm = tm.inverted()
        for f in all_faces:
            f.smooth = False  # crisp flat faceted mineral prism normals!
            for lp in f.loops:
                lco = inv_tm @ lp.vert.co
                v_coord = max(0.0, min(1.0, (lco.z - z_bot) / max(0.1, length - z_bot)))
                u_coord = (math.atan2(lco.y, lco.x) / (2.0 * math.pi)) + 0.5
                lp[uv].uv = (u_coord, v_coord)

    # Tier 1: 2 tall dominant hero central crystal spires (tilt 5-12 deg)
    base_az = rng.uniform(0.0, 6.28)
    for hi in range(2):
        az = base_az + hi * math.pi + rng.uniform(-0.45, 0.45)
        dist = rng.uniform(0.04, 0.24) * sc
        pos = Vector((math.cos(az) * dist, math.sin(az) * dist, mound_h * 0.42))
        _add_hex_crystal_spire(
            base_pos=pos,
            az=az,
            tilt_deg=rng.uniform(5.0, 12.0),
            length=(rng.uniform(3.4, 4.5) if hi == 0 else rng.uniform(2.7, 3.6)) * sc,
            rad=rng.uniform(0.36, 0.48) * sc,
        )

    # Tier 2: 5 mid-tier radiating secondary spires (tilt 14-26 deg)
    for mi in range(5):
        az = base_az + (2.0 * math.pi * mi / 5.0) + rng.uniform(-0.28, 0.28)
        dist = rng.uniform(0.28, 0.62) * sc
        pos = Vector((math.cos(az) * dist, math.sin(az) * dist, mound_h * 0.30))
        _add_hex_crystal_spire(
            base_pos=pos,
            az=az,
            tilt_deg=rng.uniform(14.0, 26.0),
            length=rng.uniform(1.85, 2.95) * sc,
            rad=rng.uniform(0.24, 0.34) * sc,
        )

    # Tier 3: 4 smaller peripheral baby crystal points (tilt 26-38 deg) -> 11 spires total (within 7-13!)
    for bi in range(4):
        az = base_az + 0.38 + (2.0 * math.pi * bi / 4.0) + rng.uniform(-0.32, 0.32)
        dist = rng.uniform(0.55, 0.92) * sc
        pos = Vector((math.cos(az) * dist, math.sin(az) * dist, mound_h * 0.18))
        _add_hex_crystal_spire(
            base_pos=pos,
            az=az,
            tilt_deg=rng.uniform(26.0, 38.0),
            length=rng.uniform(0.95, 1.65) * sc,
            rad=rng.uniform(0.15, 0.23) * sc,
        )

    bmesh.ops.recalc_face_normals(bm, faces=bm.faces)
    me = bpy.data.meshes.new(f"{name}_Crystals")
    bm.to_mesh(me)
    bm.free()
    me.materials.append(c_mat)
    ob_c = bpy.data.objects.new(f"{name}_Crystals", me)
    ob_c.location = origin
    collection.objects.link(ob_c)

    return [ob_c, ob_rock]



# ------------------------------------------------------------------ Gothic-Botanical Conservatory Materials
def build_mossy_willow_bark_material(mat_name: str = "v4_weeping_mossy_bark", style_mode: str = "cinema_blender"):
    """Ancient gnarled weathered courtyard willow/wisteria bark with lush velvet moss creeping up trunk & boughs."""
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
    mp.inputs["Scale"].default_value = (1.45, 1.45, 1.45)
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
        rgb.outputs[0].default_value = (0.18, 0.14, 0.10, 1.0)
        col_out = rgb.outputs[0]

    # Rich ancient weathered dark-umber bark tone
    mix_t = nt.nodes.new("ShaderNodeMix")
    mix_t.data_type = "RGBA"
    mix_t.blend_type = "MULTIPLY"
    mix_t.inputs["Factor"].default_value = 1.0
    mix_t.inputs[7].default_value = (0.48, 0.44, 0.36, 1.0)
    nt.links.new(col_out, mix_t.inputs[6])
    col_out = mix_t.outputs[2]

    # Upward-facing & lower-trunk lush courtyard moss patina!
    sep_n = nt.nodes.new("ShaderNodeSeparateXYZ")
    nt.links.new(geo.outputs["Normal"], sep_n.inputs["Vector"])
    n_moss = nt.nodes.new("ShaderNodeTexNoise")
    n_moss.inputs["Scale"].default_value = 0.85
    n_moss.inputs["Detail"].default_value = 5.0
    nt.links.new(geo.outputs["Position"], n_moss.inputs["Vector"])

    mr_up = nt.nodes.new("ShaderNodeMapRange")
    mr_up.clamp = True
    mr_up.inputs["From Min"].default_value = 0.15
    mr_up.inputs["From Max"].default_value = 0.85
    mr_up.inputs["To Min"].default_value = 0.18
    mr_up.inputs["To Max"].default_value = 0.72
    nt.links.new(sep_n.outputs["Z"], mr_up.inputs["Value"])

    mul_m = nt.nodes.new("ShaderNodeMath")
    mul_m.operation = "MULTIPLY"
    mul_m.use_clamp = True
    nt.links.new(mr_up.outputs["Result"], mul_m.inputs[0])
    nt.links.new(n_moss.outputs["Fac"], mul_m.inputs[1])

    mix_moss = nt.nodes.new("ShaderNodeMix")
    mix_moss.data_type = "RGBA"
    mix_moss.blend_type = "MIX"
    mix_moss.inputs[7].default_value = (0.09, 0.19, 0.055, 1.0)
    nt.links.new(mul_m.outputs["Value"], mix_moss.inputs["Factor"])
    nt.links.new(col_out, mix_moss.inputs[6])
    col_out = mix_moss.outputs[2]

    ao = nt.nodes.new("ShaderNodeAmbientOcclusion")
    ao.samples = 8
    ao.inputs["Distance"].default_value = 1.8
    nt.links.new(col_out, ao.inputs["Color"])
    mix_ao = nt.nodes.new("ShaderNodeMix")
    mix_ao.data_type = "RGBA"
    mix_ao.blend_type = "MULTIPLY"
    mix_ao.inputs["Factor"].default_value = 0.48
    nt.links.new(col_out, mix_ao.inputs[6])
    nt.links.new(ao.outputs["AO"], mix_ao.inputs[7])
    nt.links.new(mix_ao.outputs[2], bsdf.inputs["Base Color"])

    bsdf.inputs["Roughness"].default_value = 0.86
    if maps.get("normal"):
        tn = nt.nodes.new("ShaderNodeTexImage")
        tn.image = _load(maps["normal"], True)
        nt.links.new(mp.outputs["Vector"], tn.inputs["Vector"])
        nm = nt.nodes.new("ShaderNodeNormalMap")
        nm.inputs["Strength"].default_value = 1.45 if style_mode != "stylized_aaa" else 0.55
        nt.links.new(tn.outputs["Color"], nm.inputs["Color"])
        nt.links.new(nm.outputs["Normal"], bsdf.inputs["Normal"])
    return mat


def build_weeping_leaf_material(
    leaf_image_path: str | None = None,
    mat_name: str = "v4_weeping_willow_leaves",
    style_mode: str = "cinema_blender",
):
    """Multi-tone sunlit golden-emerald weeping willow/wisteria foliage shader with warm backlit translucency."""
    import bpy

    if mat_name in bpy.data.materials:
        return bpy.data.materials[mat_name]

    img_path = leaf_image_path
    if not img_path:
        for im in bpy.data.images:
            fp = bpy.path.abspath(im.filepath) if im.filepath else ""
            if "leaf_sprig" in im.name.lower() or "leaf_sprig" in fp.lower():
                if fp and os.path.isfile(fp):
                    img_path = fp
                    break

    mat = bpy.data.materials.new(mat_name)
    mat.use_nodes = True
    nt = mat.node_tree
    nt.nodes.clear()
    out = nt.nodes.new("ShaderNodeOutputMaterial")
    geo = nt.nodes.new("ShaderNodeNewGeometry")

    n_mac = nt.nodes.new("ShaderNodeTexNoise")
    n_mac.inputs["Scale"].default_value = 0.22
    n_mac.inputs["Detail"].default_value = 3.0
    nt.links.new(geo.outputs["Position"], n_mac.inputs["Vector"])

    n_fin = nt.nodes.new("ShaderNodeTexNoise")
    n_fin.inputs["Scale"].default_value = 0.95
    nt.links.new(geo.outputs["Position"], n_fin.inputs["Vector"])

    mix_v = nt.nodes.new("ShaderNodeMix")
    mix_v.data_type = "FLOAT"
    mix_v.inputs["Factor"].default_value = 0.42
    nt.links.new(n_mac.outputs["Fac"], mix_v.inputs["A"])
    nt.links.new(n_fin.outputs["Fac"], mix_v.inputs["B"])

    # Sunlit multi-tone courtyard willow palette: deep shaded moss-emerald -> lush willow green -> warm sunlit golden-chartreuse!
    ramp = nt.nodes.new("ShaderNodeValToRGB")
    ramp.color_ramp.elements[0].position = 0.20
    ramp.color_ramp.elements[0].color = (0.045, 0.145, 0.042, 1.0)
    el_m = ramp.color_ramp.elements.new(0.54)
    el_m.color = (0.115, 0.285, 0.068, 1.0)
    ramp.color_ramp.elements[2].position = 0.86
    ramp.color_ramp.elements[2].color = (0.285, 0.410, 0.088, 1.0)  # sunlit golden-emerald tips!
    nt.links.new(mix_v.outputs["Result"], ramp.inputs["Fac"])
    col_out = ramp.outputs["Color"]

    tex = None
    bump_out = None
    if img_path and os.path.isfile(img_path):
        tex = nt.nodes.new("ShaderNodeTexImage")
        tex.image = bpy.data.images.load(img_path, check_existing=True)
        bw = nt.nodes.new("ShaderNodeRGBToBW")
        nt.links.new(tex.outputs["Color"], bw.inputs["Color"])
        mr_lum = nt.nodes.new("ShaderNodeMapRange")
        mr_lum.clamp = True
        mr_lum.inputs["From Min"].default_value = 0.10
        mr_lum.inputs["From Max"].default_value = 0.56
        mr_lum.inputs["To Min"].default_value = 0.68
        mr_lum.inputs["To Max"].default_value = 1.28
        nt.links.new(bw.outputs["Val"], mr_lum.inputs["Value"])
        mix_l = nt.nodes.new("ShaderNodeMix")
        mix_l.data_type = "RGBA"
        mix_l.blend_type = "MULTIPLY"
        mix_l.inputs["Factor"].default_value = 1.0
        nt.links.new(col_out, mix_l.inputs[6])
        nt.links.new(mr_lum.outputs["Result"], mix_l.inputs[7])
        col_out = mix_l.outputs[2]

        bump = nt.nodes.new("ShaderNodeBump")
        bump.inputs["Strength"].default_value = 0.16 if style_mode != "stylized_aaa" else 0.07
        bump.inputs["Distance"].default_value = 0.02
        nt.links.new(bw.outputs["Val"], bump.inputs["Height"])
        bump_out = bump.outputs["Normal"]

    bsdf = nt.nodes.new("ShaderNodeBsdfPrincipled")
    bsdf.inputs["Roughness"].default_value = 0.40
    if "Coat Weight" in bsdf.inputs and style_mode != "stylized_aaa":
        bsdf.inputs["Coat Weight"].default_value = 0.12
    nt.links.new(col_out, bsdf.inputs["Base Color"])
    if bump_out is not None:
        nt.links.new(bump_out, bsdf.inputs["Normal"])

    # Warm sunlit golden-emerald backlit canopy translucency
    hsv_tl = nt.nodes.new("ShaderNodeHueSaturation")
    hsv_tl.inputs["Hue"].default_value = 0.472
    hsv_tl.inputs["Saturation"].default_value = 1.18
    hsv_tl.inputs["Value"].default_value = 1.38
    nt.links.new(col_out, hsv_tl.inputs["Color"])

    transl = nt.nodes.new("ShaderNodeBsdfTranslucent")
    nt.links.new(hsv_tl.outputs["Color"], transl.inputs["Color"])
    if bump_out is not None:
        nt.links.new(bump_out, transl.inputs["Normal"])

    mix_tl = nt.nodes.new("ShaderNodeMixShader")
    mix_tl.inputs["Fac"].default_value = 0.40
    nt.links.new(bsdf.outputs["BSDF"], mix_tl.inputs[1])
    nt.links.new(transl.outputs["BSDF"], mix_tl.inputs[2])

    if tex is not None:
        transp = nt.nodes.new("ShaderNodeBsdfTransparent")
        mix_a = nt.nodes.new("ShaderNodeMixShader")
        nt.links.new(tex.outputs["Alpha"], mix_a.inputs["Fac"])
        nt.links.new(transp.outputs["BSDF"], mix_a.inputs[1])
        nt.links.new(mix_tl.outputs["Shader"], mix_a.inputs[2])
        nt.links.new(mix_a.outputs["Shader"], out.inputs["Surface"])
    else:
        nt.links.new(mix_tl.outputs["Shader"], out.inputs["Surface"])
    return mat


def build_cream_wisteria_blossom_material(mat_name: str = "v4_weeping_cream_blossoms", style_mode: str = "cinema_blender"):
    """Delicate soft ivory-cream & warm honey-gold backlit wisteria blossom shader catching golden god-rays."""
    import bpy

    if mat_name in bpy.data.materials:
        return bpy.data.materials[mat_name]
    mat = bpy.data.materials.new(mat_name)
    mat.use_nodes = True
    nt = mat.node_tree
    nt.nodes.clear()
    out = nt.nodes.new("ShaderNodeOutputMaterial")
    geo = nt.nodes.new("ShaderNodeNewGeometry")

    n = nt.nodes.new("ShaderNodeTexNoise")
    n.inputs["Scale"].default_value = 1.15
    nt.links.new(geo.outputs["Position"], n.inputs["Vector"])

    ramp = nt.nodes.new("ShaderNodeValToRGB")
    ramp.color_ramp.elements[0].position = 0.20
    ramp.color_ramp.elements[0].color = (0.86, 0.78, 0.56, 1.0)   # warm honey-champagne petal
    el_m = ramp.color_ramp.elements.new(0.55)
    el_m.color = (0.96, 0.92, 0.78, 1.0)                          # soft warm ivory cream
    ramp.color_ramp.elements[2].position = 0.86
    ramp.color_ramp.elements[2].color = (0.98, 0.84, 0.48, 1.0)   # sunlit pale golden nectar tip
    nt.links.new(n.outputs["Fac"], ramp.inputs["Fac"])

    bsdf = nt.nodes.new("ShaderNodeBsdfPrincipled")
    bsdf.inputs["Roughness"].default_value = 0.46
    if "Sheen Weight" in bsdf.inputs:
        bsdf.inputs["Sheen Weight"].default_value = 0.25
    nt.links.new(ramp.outputs["Color"], bsdf.inputs["Base Color"])

    transl = nt.nodes.new("ShaderNodeBsdfTranslucent")
    nt.links.new(ramp.outputs["Color"], transl.inputs["Color"])

    mix_sh = nt.nodes.new("ShaderNodeMixShader")
    mix_sh.inputs["Fac"].default_value = 0.48
    nt.links.new(bsdf.outputs["BSDF"], mix_sh.inputs[1])
    nt.links.new(transl.outputs["BSDF"], mix_sh.inputs[2])
    nt.links.new(mix_sh.outputs["Shader"], out.inputs["Surface"])
    return mat


def build_gothic_mound_stone_material(mat_name: str = "v4_gothic_limestone_mossy", style_mode: str = "cinema_blender"):
    """Prefer env_materials `gothic_limestone_mossy`, falling back to weathered mossy Gothic limestone."""
    for cand_name, cand_role in (
        (mat_name, "gothic_limestone_mossy"),
        ("gothic_limestone_mossy", "gothic_limestone_mossy"),
        ("v4_venetian_istrian_stone", "venetian_istrian_stone"),
        ("v4_granite_curb", "granite_curb"),
    ):
        existing = _try_env_v4_material(cand_name, cand_role, style_mode=style_mode)
        if existing is not None:
            return existing
    return build_istrian_urn_material(mat_name, style_mode=style_mode)


def build_conservatory_tropical_leaf_material(
    mat_name: str = "v4_conservatory_tropical_leaves",
    style_mode: str = "cinema_blender",
):
    """Lush glossy veined Victorian conservatory fern & tropical Monstera shader with backlit translucency."""
    import bpy

    if mat_name in bpy.data.materials:
        return bpy.data.materials[mat_name]
    mat = bpy.data.materials.new(mat_name)
    mat.use_nodes = True
    nt = mat.node_tree
    nt.nodes.clear()
    out = nt.nodes.new("ShaderNodeOutputMaterial")
    tc = nt.nodes.new("ShaderNodeTexCoord")
    geo = nt.nodes.new("ShaderNodeNewGeometry")
    sep_uv = nt.nodes.new("ShaderNodeSeparateXYZ")
    nt.links.new(tc.outputs["UV"], sep_uv.inputs["Vector"])

    n_var = nt.nodes.new("ShaderNodeTexNoise")
    n_var.inputs["Scale"].default_value = 0.75
    n_var.inputs["Detail"].default_value = 3.0
    nt.links.new(geo.outputs["Position"], n_var.inputs["Vector"])

    mix_f = nt.nodes.new("ShaderNodeMix")
    mix_f.data_type = "FLOAT"
    mix_f.inputs["Factor"].default_value = 0.36
    nt.links.new(sep_uv.outputs["Y"], mix_f.inputs["A"])
    nt.links.new(n_var.outputs["Fac"], mix_f.inputs["B"])

    ramp = nt.nodes.new("ShaderNodeValToRGB")
    ramp.color_ramp.elements[0].position = 0.14
    ramp.color_ramp.elements[0].color = (0.028, 0.135, 0.036, 1.0)  # deep lush botanical emerald
    el_m = ramp.color_ramp.elements.new(0.55)
    el_m.color = (0.058, 0.245, 0.054, 1.0)                         # rich tropical Monstera jade
    ramp.color_ramp.elements[2].position = 0.88
    ramp.color_ramp.elements[2].color = (0.145, 0.365, 0.078, 1.0)  # warm sunlit conservatory frond tips
    nt.links.new(mix_f.outputs["Result"], ramp.inputs["Fac"])

    # Delicate parallel/pinnate botanical vein micro-bump driven by UV coordinates
    vein = nt.nodes.new("ShaderNodeTexWave")
    vein.wave_type = "BANDS"
    vein.bands_direction = "DIAGONAL"
    vein.inputs["Scale"].default_value = 11.0
    vein.inputs["Distortion"].default_value = 1.2
    nt.links.new(tc.outputs["UV"], vein.inputs["Vector"])

    bump = nt.nodes.new("ShaderNodeBump")
    bump.inputs["Strength"].default_value = 0.18 if style_mode != "stylized_aaa" else 0.08
    bump.inputs["Distance"].default_value = 0.015
    nt.links.new(vein.outputs["Fac"], bump.inputs["Height"])

    bsdf = nt.nodes.new("ShaderNodeBsdfPrincipled")
    bsdf.inputs["Roughness"].default_value = 0.28 if style_mode != "stylized_aaa" else 0.44
    if "Specular IOR Level" in bsdf.inputs:
        bsdf.inputs["Specular IOR Level"].default_value = 0.56
    if "Coat Weight" in bsdf.inputs and style_mode != "stylized_aaa":
        bsdf.inputs["Coat Weight"].default_value = 0.26
        if "Coat Roughness" in bsdf.inputs:
            bsdf.inputs["Coat Roughness"].default_value = 0.22
    nt.links.new(ramp.outputs["Color"], bsdf.inputs["Base Color"])
    nt.links.new(bump.outputs["Normal"], bsdf.inputs["Normal"])

    hsv_tl = nt.nodes.new("ShaderNodeHueSaturation")
    hsv_tl.inputs["Hue"].default_value = 0.478
    hsv_tl.inputs["Saturation"].default_value = 1.18
    hsv_tl.inputs["Value"].default_value = 1.38
    nt.links.new(ramp.outputs["Color"], hsv_tl.inputs["Color"])

    transl = nt.nodes.new("ShaderNodeBsdfTranslucent")
    nt.links.new(hsv_tl.outputs["Color"], transl.inputs["Color"])
    nt.links.new(bump.outputs["Normal"], transl.inputs["Normal"])

    mix_sh = nt.nodes.new("ShaderNodeMixShader")
    mix_sh.inputs["Fac"].default_value = 0.36
    nt.links.new(bsdf.outputs["BSDF"], mix_sh.inputs[1])
    nt.links.new(transl.outputs["BSDF"], mix_sh.inputs[2])
    nt.links.new(mix_sh.outputs["Shader"], out.inputs["Surface"])
    return mat


# ------------------------------------------------------------------ Ancient Mossy Courtyard Weeping Tree
def build_weeping_courtyard_tree(
    name: str,
    origin: tuple[float, float, float],
    height: float,
    collection,
    bark_mat=None,
    leaf_mat=None,
    blossom_mat=None,
    rock_mat=None,
    seed: int = 91,
    style_mode: str = "cinema_blender",
) -> list[Any]:
    """Generate an ancient gnarled mossy courtyard weeping willow / wisteria tree (`height ~14-18` studs)
    rooted deeply (`z: -0.92..+0.82`) inside a smooth sculpted mossy stone-and-earth curb mound with broad
    arched primary boughs, cascading sunlit golden-emerald weeping foliage curtains, and hanging soft
    cream-gold backlit blossom racemes (`<= 14,000` tris total)."""
    import bmesh
    import bpy
    from mathutils import Matrix, Vector

    rng = random.Random(seed)
    h_scale = max(0.58, height / 16.0)
    b_mat = bark_mat or build_mossy_willow_bark_material(style_mode=style_mode)
    l_mat = leaf_mat or build_weeping_leaf_material(style_mode=style_mode)
    bl_mat = blossom_mat or build_cream_wisteria_blossom_material(style_mode=style_mode)
    r_mat = rock_mat or build_gothic_mound_stone_material(style_mode=style_mode)
    m_mat = build_mossy_soil_material(style_mode=style_mode)

    # 1. Smooth sculpted mossy stone-and-earth curb mound extending deeply below origin.z (-0.95..+0.84)
    mound_r = max(2.05, height * 0.155)
    mound_h = max(0.76, height * 0.052)
    ob_mound, mound_z_fn = _build_layered_basalt_moss_mound(
        name=f"{name}_RootMound",
        origin=origin,
        radius=mound_r,
        top_h=mound_h,
        depth_below=0.95,
        rock_mat=r_mat,
        moss_mat=m_mat,
        collection=collection,
        rng=rng,
    )

    bm_wood = bmesh.new()
    bm_leaf = bmesh.new()
    bm_blos = bmesh.new()
    uv_wood = bm_wood.loops.layers.uv.verify()
    uv_leaf = bm_leaf.loops.layers.uv.verify()
    uv_blos = bm_blos.loops.layers.uv.verify()

    trunk_h = height * rng.uniform(0.38, 0.45)
    r_base = max(0.56, height * 0.043)
    r_top = r_base * rng.uniform(0.52, 0.60)

    # 2. Ancient gnarled sinuous buttress trunk deeply rooted (-0.92..trunk_h) into the mossy stone mound
    lean_az = rng.uniform(0.0, 2.0 * math.pi)
    dx, dy = math.cos(lean_az), math.sin(lean_az)
    lean_a = rng.uniform(0.55, 1.05) * h_scale
    sway_a = rng.uniform(-0.55, 0.55) * h_scale
    root_lobes = 6
    root_phase = rng.uniform(0.0, 6.28)

    trunk_ctrl = [
        Vector((0.0, 0.0, -0.92)),
        Vector((0.0, 0.0, mound_h * 0.68)),
        Vector((dx * lean_a * 0.36 - dy * sway_a * 0.45, dy * lean_a * 0.36 + dx * sway_a * 0.45, mound_h + (trunk_h - mound_h) * 0.36)),
        Vector((dx * lean_a * 0.80 + dy * sway_a * 0.35, dy * lean_a * 0.80 - dx * sway_a * 0.35, trunk_h * 0.72)),
        Vector((dx * lean_a, dy * lean_a, trunk_h)),
    ]
    trunk_pts = _sample_spline(trunk_ctrl, steps_per_seg=4)
    _add_smooth_tube(
        bm_wood,
        uv_wood,
        trunk_pts,
        r_start=r_base * 1.46,
        r_end=r_top,
        segs=16,
        taper_power=1.15,
        root_flare=0.70,
        root_lobes=root_lobes,
        root_phase=root_phase,
        bark_roughness=0.07,
        bark_phase=rng.uniform(0.0, 6.28),
        cap_tip=True,
    )

    # 6 thick seamlessly-merged gnarled buttress root flutes hugging strictly along/inside the mossy mound!
    for ri in range(root_lobes):
        ra = (2.0 * math.pi * ri / root_lobes) + (-root_phase / root_lobes) + rng.uniform(-0.14, 0.14)
        ca, sa = math.cos(ra), math.sin(ra)
        reach = mound_r * rng.uniform(0.70, 0.88)
        twist = rng.choice((-1.0, 1.0)) * 0.22 * h_scale
        x0, y0 = ca * 0.06, sa * 0.06
        x1, y1 = ca * (r_base * 0.92), sa * (r_base * 0.92)
        x2, y2 = ca * (reach * 0.64) - sa * twist * 0.6, sa * (reach * 0.64) + ca * twist * 0.6
        x3, y3 = ca * reach - sa * twist, sa * reach + ca * twist
        p0 = Vector((x0, y0, mound_h + rng.uniform(0.60, 0.95) * h_scale))
        p1 = Vector((x1, y1, mound_z_fn(x1, y1) + 0.12 * h_scale))
        p2 = Vector((x2, y2, mound_z_fn(x2, y2) - 0.02))
        p3 = Vector((x3, y3, -0.90))
        _add_smooth_tube(
            bm_wood,
            uv_wood,
            _sample_spline([p0, p1, p2, p3], steps_per_seg=3),
            r_start=r_base * rng.uniform(0.46, 0.56),
            r_end=r_base * 0.16,
            segs=7,
            taper_power=0.88,
            bark_roughness=0.055,
            bark_phase=rng.uniform(0.0, 6.28),
            cap_tip=True,
        )

    def _trunk_at(tf: float):
        idx_f = max(0.0, min(1.0, tf)) * (len(trunk_pts) - 1)
        i0 = min(len(trunk_pts) - 2, int(math.floor(idx_f)))
        return trunk_pts[i0].lerp(trunk_pts[i0 + 1], idx_f - i0), (r_top + (r_base - r_top) * ((1.0 - tf) ** 0.90))

    # 3. Broad spreading overarching willow/wisteria boughs -> forked sweeping limbs -> curtain anchor nodes!
    crown_nodes: list[tuple[Vector, Vector, float]] = []       # upper airy crown dome sprigs
    curtain_anchors: list[tuple[Vector, Vector, float]] = []   # (anchor_pos, outward_h_dir, drop_len)

    n_boughs = 6
    bough_az0 = rng.uniform(0.0, 6.28)
    bough_specs = []
    for bi in range(n_boughs):
        t_dep = 0.72 + 0.26 * ((bi * 0.618034) % 1.0)
        az = bough_az0 + (2.0 * math.pi * bi / n_boughs) + rng.uniform(-0.24, 0.24)
        blen = height * rng.uniform(0.42, 0.54)
        bough_specs.append((t_dep, az, blen, False))
    # Central upper vaulted crown bough
    bough_specs.append((0.97, rng.uniform(0.0, 6.28), height * rng.uniform(0.36, 0.44), True))

    breeze_dir = Vector((math.cos(lean_az + 0.5), math.sin(lean_az + 0.5), 0.0)).normalized()

    for t_dep, az, blen, is_apex in bough_specs:
        p0, r_tr = _trunk_at(t_dep)
        ca, sa = math.cos(az), math.sin(az)
        fwd = Vector((ca, sa, 0.0))
        lat = Vector((-sa, ca, 0.0))
        crook = rng.choice((-1.0, 1.0)) * rng.uniform(0.55, 1.15) * h_scale

        if is_apex:
            p1 = p0 + fwd * (blen * 0.24) + lat * (crook * 0.38) + Vector((0.0, 0.0, blen * 0.52))
            p2 = p0 + fwd * (blen * 0.60) - lat * (crook * 0.28) + Vector((0.0, 0.0, blen * 0.86))
            p3 = p0 + fwd * (blen * 0.92) + lat * (crook * 0.25) + Vector((0.0, 0.0, blen * 0.92))
        else:
            rise = blen * rng.uniform(0.52, 0.74)
            # Sweeping weeping-willow arch: rises boldly, then arches broadly outward & slightly downward at tip!
            p1 = p0 + fwd * (blen * 0.30) + lat * (crook * 0.42) + Vector((0.0, 0.0, rise * 0.68))
            p2 = p0 + fwd * (blen * 0.68) - lat * (crook * 0.30) + Vector((0.0, 0.0, rise * 1.04))
            p3 = p0 + fwd * blen + lat * (crook * 0.32) + Vector((0.0, 0.0, rise * rng.uniform(0.62, 0.84)))

        b_pts = _sample_spline([p0, p1, p2, p3], steps_per_seg=3)
        r_b0 = r_tr * (0.86 if is_apex else rng.uniform(0.44, 0.56))
        r_b1 = max(0.036, r_base * 0.13)
        _add_smooth_tube(
            bm_wood,
            uv_wood,
            b_pts,
            r_start=r_b0,
            r_end=r_b1,
            segs=9,
            taper_power=0.86,
            bark_roughness=0.05,
            bark_phase=rng.uniform(0.0, 6.28),
            cap_tip=True,
        )

        # 3 arching secondary branches per primary bough
        for si in range(3):
            sf = 0.36 + 0.56 * (si / 2.0)
            i0 = min(len(b_pts) - 2, int(sf * (len(b_pts) - 1)))
            s_orig = b_pts[i0].lerp(b_pts[i0 + 1], 0.5)
            side = 1.0 if (si % 2 == 0) else -1.0
            s_az = az + side * rng.uniform(0.44, 1.04)
            s_len = blen * rng.uniform(0.40, 0.58)
            sfwd = Vector((math.cos(s_az), math.sin(s_az), 0.0))
            s_mid = s_orig + sfwd * (s_len * 0.52) + Vector((0.0, 0.0, s_len * rng.uniform(0.26, 0.44)))
            s_tip = s_orig + sfwd * s_len + Vector((0.0, 0.0, s_len * rng.uniform(-0.08, 0.16)))
            s_pts = _sample_spline([s_orig, s_mid, s_tip], steps_per_seg=3)
            _add_smooth_tube(
                bm_wood,
                uv_wood,
                s_pts,
                r_start=max(0.038, r_b0 * 0.42),
                r_end=max(0.016, r_base * 0.052),
                segs=6,
                cap_tip=True,
            )
            crown_nodes.append((s_orig.lerp(s_mid, 0.55), (sfwd + Vector((0.0, 0.0, 0.45))).normalized(), 1.0))
            crown_nodes.append((s_mid, (sfwd + Vector((0.0, 0.0, 0.32))).normalized(), 1.02))
            crown_nodes.append((s_tip, (sfwd + Vector((0.0, 0.0, 0.12))).normalized(), 0.94))
            curtain_anchors.append((s_mid, sfwd, rng.uniform(3.2, 5.4) * h_scale))
            curtain_anchors.append((s_tip, sfwd, rng.uniform(3.8, 6.2) * h_scale))

        crown_nodes.append((b_pts[len(b_pts) // 2], (fwd + Vector((0.0, 0.0, 0.42))).normalized(), 1.08))
        crown_nodes.append((b_pts[-1], (fwd + Vector((0.0, 0.0, 0.18))).normalized(), 1.05))
        curtain_anchors.append((b_pts[-1], fwd, rng.uniform(4.2, 6.4) * h_scale))

    # 4a. Lush sunlit upper crown dome cushions tightly anchored along the arched willow boughs (zero floating leaves!)
    for pos_n, out_d, n_sc in crown_nodes:
        for _ in range(3):
            az_j = rng.uniform(0.0, 6.28)
            r_xy = rng.uniform(0.10, 0.72) * h_scale
            pos = pos_n + Vector((math.cos(az_j) * r_xy, math.sin(az_j) * r_xy, rng.uniform(-0.12, 0.34) * h_scale))
            aim = (out_d + Vector((rng.uniform(-0.52, 0.52), rng.uniform(-0.52, 0.52), rng.uniform(-0.08, 0.36)))).normalized()
            q = Vector((0.0, 0.0, 1.0)).rotation_difference(aim)
            sc = 1.85 * n_sc * rng.uniform(0.78, 1.24) * h_scale
            roll0 = rng.uniform(0.0, 6.28)
            tm = Matrix.Translation(pos) @ q.to_matrix().to_4x4() @ Matrix.Rotation(roll0, 4, "Z")
            _add_vfolded_sprig_card(
                bm_leaf,
                uv_leaf,
                tm=tm,
                width=sc * 0.72,
                length=sc,
                v_fold=rng.uniform(0.18, 0.28),
                arch=rng.uniform(0.16, 0.26),
                droop=rng.uniform(0.16, 0.28),
                mat_index=0,
            )

    # 4b. Graceful cascading vertical weeping willow foliage curtains + lush cream-gold wisteria blossoms!
    min_walk_z = 2.9 * h_scale  # preserves clean walkable courtyard headroom beneath drooping curtains!
    rng.shuffle(curtain_anchors)
    blossom_strands: list[tuple[Vector, Vector, float]] = []

    for ci, (anc_pos, out_h, raw_drop) in enumerate(curtain_anchors[:34]):
        max_drop = max(1.4 * h_scale, anc_pos.z - min_walk_z)
        drop = min(raw_drop, max_drop)
        if drop < 1.2 * h_scale:
            continue
        out_sway = out_h * rng.uniform(0.35, 0.85) * h_scale + breeze_dir * rng.uniform(0.25, 0.72) * h_scale
        p0 = anc_pos + Vector((0.0, 0.0, 0.04))
        p1 = anc_pos + out_sway * 0.42 + Vector((0.0, 0.0, -drop * 0.34))
        p2 = anc_pos + out_sway * 0.82 + Vector((0.0, 0.0, -drop * 0.68))
        p3 = anc_pos + out_sway + Vector((0.0, 0.0, -drop))
        c_pts = _sample_spline([p0, p1, p2, p3], steps_per_seg=2)

        # Slender hanging willow stem running through the cascading curtain (mat_index=1 in canopy mesh!)
        _add_smooth_tube(bm_leaf, uv_leaf, c_pts, r_start=0.020 * h_scale, r_end=0.008 * h_scale, segs=4, cap_tip=False, mat_index=1)

        # Dress cascading strand with downward-hanging sunlit V-folded willow leaf sprigs!
        for k in range(1, len(c_pts)):
            seg_d = (c_pts[k] - c_pts[k - 1]).normalized()
            aim_down = (seg_d * 0.82 + out_h * 0.18 + Vector((rng.uniform(-0.18, 0.18), rng.uniform(-0.18, 0.18), 0.0))).normalized()
            q = Vector((0.0, 0.0, 1.0)).rotation_difference(aim_down)
            sc = rng.uniform(1.38, 2.08) * h_scale * (1.06 - 0.16 * (k / len(c_pts)))
            tm = Matrix.Translation(c_pts[k - 1]) @ q.to_matrix().to_4x4() @ Matrix.Rotation(rng.uniform(0.0, 6.28), 4, "Z")
            _add_vfolded_sprig_card(
                bm_leaf,
                uv_leaf,
                tm=tm,
                width=sc * 0.62,
                length=sc,
                v_fold=rng.uniform(0.18, 0.28),
                arch=rng.uniform(0.08, 0.16),
                droop=rng.uniform(0.04, 0.10),
                mat_index=0,
            )

        # Attach lush cream-gold hanging wisteria blossom racemes on ~78% of strands!
        if ci < 26:
            b_idx = min(len(c_pts) - 2, rng.randint(1, max(1, len(c_pts) - 3)))
            blossom_strands.append((c_pts[b_idx], out_h, rng.uniform(1.35, 2.35) * h_scale))

    # 5. Sculpted hanging cream-gold wisteria blossom racemes (tapered vertical cascades of cupped 3D florets!)
    def _add_wisteria_floret(pos: Vector, out_dir: Vector, rad: float):
        q = Vector((0.0, 0.0, 1.0)).rotation_difference(out_dir.normalized())
        tm = Matrix.Translation(pos) @ q.to_matrix().to_4x4() @ Matrix.Rotation(rng.uniform(0.0, 6.28), 4, "Z")
        vc = bm_blos.verts.new(tm @ Vector((0.0, 0.0, -rad * 0.15)))
        for pi in range(4):
            a = 2.0 * math.pi * (pi / 4.0)
            v1 = bm_blos.verts.new(tm @ Vector((math.cos(a - 0.45) * rad * 0.72, math.sin(a - 0.45) * rad * 0.72, rad * 0.24)))
            v2 = bm_blos.verts.new(tm @ Vector((math.cos(a) * rad, math.sin(a) * rad, rad * 0.42)))
            v3 = bm_blos.verts.new(tm @ Vector((math.cos(a + 0.45) * rad * 0.72, math.sin(a + 0.45) * rad * 0.72, rad * 0.24)))
            try:
                f = bm_blos.faces.new((vc, v1, v2, v3))
                f.smooth = True
                for lp in f.loops:
                    lp[uv_blos].uv = (0.5, 0.5)
            except ValueError:
                pass

    for b_top, out_h, r_len in blossom_strands:
        n_fl = 10
        for fi in range(n_fl):
            tf = fi / max(1, n_fl - 1)
            # Taper raceme gracefully from lush shoulder at top down to delicate pointed bud tip
            env = 1.0 - 0.58 * tf
            ang = fi * 2.39996 + rng.uniform(-0.22, 0.22)  # golden-angle phyllotaxis!
            rad_off = (0.18 * h_scale) * env
            sway_off = breeze_dir * (0.24 * tf * h_scale)
            fpos = b_top + sway_off + Vector((math.cos(ang) * rad_off, math.sin(ang) * rad_off, -tf * r_len))
            fdir = Vector((math.cos(ang) * 0.75, math.sin(ang) * 0.75, -0.45)).normalized()
            _add_wisteria_floret(fpos, fdir, rad=rng.uniform(0.16, 0.24) * h_scale * env)

    bmesh.ops.recalc_face_normals(bm_wood, faces=bm_wood.faces)
    me_w = bpy.data.meshes.new(f"{name}_Trunk")
    bm_wood.to_mesh(me_w)
    bm_wood.free()
    me_w.materials.append(b_mat)
    ob_w = bpy.data.objects.new(f"{name}_Trunk", me_w)
    ob_w.location = origin
    collection.objects.link(ob_w)

    me_l = bpy.data.meshes.new(f"{name}_Canopy")
    bm_leaf.to_mesh(me_l)
    bm_leaf.free()
    me_l.materials.append(l_mat)
    me_l.materials.append(b_mat)
    ob_l = bpy.data.objects.new(f"{name}_Canopy", me_l)
    ob_l.location = origin
    collection.objects.link(ob_l)

    bmesh.ops.recalc_face_normals(bm_blos, faces=bm_blos.faces)
    me_b = bpy.data.meshes.new(f"{name}_Blossoms")
    bm_blos.to_mesh(me_b)
    bm_blos.free()
    me_b.materials.append(bl_mat)
    ob_b = bpy.data.objects.new(f"{name}_Blossoms", me_b)
    ob_b.location = origin
    collection.objects.link(ob_b)

    return [ob_w, ob_l, ob_b, ob_mound]


# ------------------------------------------------------------------ Victorian Conservatory Fern & Tropical Monstera
def _build_conservatory_urn(
    name: str,
    origin: tuple[float, float, float],
    urn_h: float,
    r_rim: float,
    urn_mat,
    soil_mat,
    collection,
    rng: random.Random,
):
    """Build a carved fluted Victorian conservatory terracotta/verdigris-brass urn seated DEAD-FLUSH at local Z=0.0."""
    import bmesh
    import bpy

    bm = bmesh.new()
    uv = bm.loops.layers.uv.verify()

    # 1. Beveled square classical Attic base plinth seated at EXACT local Z = 0.0 (zero sinking, zero floating!)
    plinth_h = max(0.18, urn_h * 0.12)
    plinth_hw = r_rim * 0.80
    _add_beveled_box(bm, uv, -plinth_hw, plinth_hw, -plinth_hw, plinth_hw, 0.0, plinth_h, bevel=0.018, segments=1, mat_index=0, tile=3.2)
    _add_beveled_box(
        bm, uv, -plinth_hw * 0.86, plinth_hw * 0.86, -plinth_hw * 0.86, plinth_hw * 0.86, plinth_h - 0.005, plinth_h + 0.075, bevel=0.014, segments=1, mat_index=0, tile=3.2
    )

    # 2. Turned classical fluted campana urn body
    z0 = plinth_h + 0.065
    body_h = max(0.95, urn_h - z0)
    profile = [
        (0.00, 0.56, 0.00),
        (0.09, 0.48, 0.00),
        (0.16, 0.62, 0.00),
        (0.24, 0.58, 0.015),
        (0.42, 0.82, 0.055),
        (0.66, 0.94, 0.050),
        (0.82, 0.90, 0.00),
        (0.90, 1.07, 0.00),
        (0.98, 1.08, 0.00),
        (1.00, 0.92, 0.00),
        (0.86, 0.85, 0.00),
    ]
    n_seg = 20
    n_flutes = 10
    rings = []
    for zf, rm, fl_amp in profile:
        z = z0 + zf * body_h
        ring = []
        for s in range(n_seg):
            ang = 2.0 * math.pi * (s / n_seg)
            flute = math.cos(n_flutes * ang) * fl_amp if fl_amp > 0.0 else 0.0
            rad = r_rim * (rm + flute)
            ring.append(bm.verts.new((math.cos(ang) * rad, math.sin(ang) * rad, z)))
        rings.append((ring, zf))

    for (r0, v0), (r1, v1) in zip(rings[:-1], rings[1:]):
        for s in range(n_seg):
            sn = (s + 1) % n_seg
            try:
                f = bm.faces.new((r0[s], r0[sn], r1[sn], r1[s]))
                f.smooth = True
                f.material_index = 0
                f.loops[0][uv].uv = (s / n_seg * 2.0, v0 * 1.4)
                f.loops[1][uv].uv = ((s + 1) / n_seg * 2.0, v0 * 1.4)
                f.loops[2][uv].uv = ((s + 1) / n_seg * 2.0, v1 * 1.4)
                f.loops[3][uv].uv = (s / n_seg * 2.0, v1 * 1.4)
            except ValueError:
                pass

    # 3. Recessed dark organic potting soil bed inside the urn rim
    z_soil_edge = urn_h - 0.16 * (urn_h / 1.65)
    z_soil_peak = urn_h - 0.06 * (urn_h / 1.65)
    r_soil = r_rim * 0.87
    n_rad = 3
    n_ang = 16
    ph = rng.uniform(0.0, 6.28)

    def _sz(x: float, y: float) -> float:
        r = math.hypot(x, y)
        mound = math.exp(-((r / max(0.25, r_soil * 0.65)) ** 2))
        return z_soil_edge + (z_soil_peak - z_soil_edge) * mound + 0.01 * math.sin(x * 7.0 + ph) * math.cos(y * 7.0)

    vc = bm.verts.new((0.0, 0.0, _sz(0.0, 0.0)))
    s_rings = []
    for ir in range(1, n_rad + 1):
        rad = r_soil * (ir / n_rad)
        s_ring = []
        for ia in range(n_ang):
            a = 2.0 * math.pi * (ia / n_ang)
            x, y = math.cos(a) * rad, math.sin(a) * rad
            s_ring.append(bm.verts.new((x, y, _sz(x, y))))
        s_rings.append(s_ring)

    for ia in range(n_ang):
        ian = (ia + 1) % n_ang
        try:
            f = bm.faces.new((vc, s_rings[0][ia], s_rings[0][ian]))
            f.smooth = True
            f.material_index = 1
            for lp in f.loops:
                lp[uv].uv = (lp.vert.co.x * 0.8, lp.vert.co.y * 0.8)
        except ValueError:
            pass
    for r0, r1 in zip(s_rings[:-1], s_rings[1:]):
        for ia in range(n_ang):
            ian = (ia + 1) % n_ang
            try:
                f = bm.faces.new((r0[ia], r1[ia], r1[ian], r0[ian]))
                f.smooth = True
                f.material_index = 1
                for lp in f.loops:
                    lp[uv].uv = (lp.vert.co.x * 0.8, lp.vert.co.y * 0.8)
            except ValueError:
                pass

    bmesh.ops.recalc_face_normals(bm, faces=bm.faces)
    # Clamp exact bottom floor to >= 0.0 so min_z == origin.z with 0.000 precision!
    for v in bm.verts:
        if v.co.z < 0.0:
            v.co.z = 0.0
    me = bpy.data.meshes.new(f"{name}_Urn")
    bm.to_mesh(me)
    bm.free()
    me.materials.append(urn_mat)
    me.materials.append(soil_mat)
    ob = bpy.data.objects.new(f"{name}_Urn", me)
    ob.location = origin
    collection.objects.link(ob)
    return ob, z_soil_peak


def build_conservatory_fern_and_monstera(
    name: str,
    origin: tuple[float, float, float],
    scale: float,
    collection,
    urn_mat=None,
    soil_mat=None,
    leaf_mat=None,
    seed: int = 97,
    style_mode: str = "cinema_blender",
) -> list[Any]:
    """Generate an oversized Victorian botanical conservatory fern & tropical Monstera specimen
    (`height ~4.8-5.8 * scale` studs) rooted in a carved fluted terracotta/verdigris-brass classical urn
    (seated dead-flush at `origin.z`) with 11 arching pinnate fern fronds + 6 sculpted broad tropical
    Monstera leaves on curved petioles (`<= 6,500` tris total)."""
    import bmesh
    import bpy
    from mathutils import Matrix, Vector

    rng = random.Random(seed)
    sc = max(0.35, float(scale))

    if urn_mat is not None:
        u_mat = urn_mat
    else:
        # Alternate classical fluted terracotta and weathered verdigris-iron conservatory urns by seed parity
        if seed % 2 == 0:
            u_mat = _try_env_v4_material("v4_wrought_iron_verdigris", "wrought_iron_verdigris", style_mode=style_mode) or build_terracotta_pot_material(style_mode=style_mode)
        else:
            u_mat = build_terracotta_pot_material(style_mode=style_mode)
    s_mat = soil_mat or build_soil_material(style_mode=style_mode)
    l_mat = leaf_mat or build_conservatory_tropical_leaf_material(style_mode=style_mode)

    urn_h = 1.66 * sc
    r_rim = 0.94 * sc
    ob_urn, z_soil = _build_conservatory_urn(
        name=name,
        origin=origin,
        urn_h=urn_h,
        r_rim=r_rim,
        urn_mat=u_mat,
        soil_mat=s_mat,
        collection=collection,
        rng=rng,
    )

    bm = bmesh.new()
    uv = bm.loops.layers.uv.verify()

    # 1. 11 Gracefully Arching Victorian Sword-Fern Fronds (2 concentric arching tiers!)
    base_az = rng.uniform(0.0, 6.28)
    fern_tiers = [
        (6, (0.34, 0.54), (2.45, 3.15), (0.62, 0.85), 0.36 * r_rim),  # lower cascading fern ring
        (5, (0.68, 0.92), (2.35, 2.95), (0.46, 0.68), 0.22 * r_rim),  # mid fountain fern ring
    ]
    for ti, (n_f, el_rng, len_rng, drop_rng, r_off) in enumerate(fern_tiers):
        for fi in range(n_f):
            az = base_az + ti * 0.52 + (2.0 * math.pi * fi / n_f) + rng.uniform(-0.22, 0.22)
            elev = rng.uniform(*el_rng)
            flen = rng.uniform(*len_rng) * sc
            drop = flen * rng.uniform(*drop_rng)
            ca, sa = math.cos(az), math.sin(az)
            fwd_h = Vector((ca, sa, 0.0))
            side_h = Vector((-sa, ca, 0.0))
            p_start = Vector((ca * r_off, sa * r_off, z_soil - 0.06 * sc))

            # Curved arching midrib rachis spine (7 points, clamped cleanly >= 0.30*sc above floor!)
            n_sp = 7
            sp_pts = []
            for k in range(n_sp):
                tk = k / (n_sp - 1)
                r_d = flen * (tk ** 0.92) * math.cos(elev * (1.0 - 0.55 * tk))
                z_v = flen * math.sin(elev) * (tk * (1.0 - 0.30 * tk)) - drop * (tk ** 2.15)
                sway = math.sin(tk * math.pi) * rng.uniform(-0.10, 0.10) * flen * 0.15
                pt_sp = p_start + fwd_h * r_d + side_h * sway + Vector((0.0, 0.0, z_v))
                if pt_sp.z < 0.32 * sc:
                    pt_sp.z = 0.32 * sc
                sp_pts.append(pt_sp)

            _add_smooth_tube(
                bm,
                uv,
                sp_pts,
                r_start=0.028 * sc,
                r_end=0.007 * sc,
                segs=4,
                cap_tip=True,
                mat_index=0,
            )

            # 14 pairs of delicately arched pointed fern pinnae along both sides of the curved midrib!
            n_pairs = 14
            max_pin_len = flen * 0.24
            for pi in range(n_pairs):
                tf = 0.14 + 0.84 * (pi / max(1, n_pairs - 1))
                idx_f = tf * (n_sp - 1)
                i0 = min(n_sp - 2, int(math.floor(idx_f)))
                bp = sp_pts[i0].lerp(sp_pts[i0 + 1], idx_f - i0)
                st = (sp_pts[i0 + 1] - sp_pts[i0]).normalized()
                ss = st.cross(Vector((0.0, 0.0, 1.0)))
                ss = ss.normalized() if ss.length > 1e-4 else side_h.copy()
                su = ss.cross(st).normalized()

                env = math.sin(max(0.05, min(0.98, (tf - 0.08) / 0.92)) * math.pi) ** 0.65
                plen = max(0.14 * sc, max_pin_len * env * rng.uniform(0.92, 1.10))
                pw = max(0.042 * sc, plen * 0.24)
                for side_s in (-1.0, 1.0):
                    sv = ss * side_s
                    dout = (sv * 0.82 + st * 0.44 + su * 0.24).normalized()
                    wv = st * (pw * 0.5)
                    p0 = bp + sv * (0.012 * sc)
                    pm = p0 + dout * (plen * 0.55) + su * (plen * 0.05) + Vector((0.0, 0.0, -plen * 0.06))
                    pt = p0 + dout * plen + Vector((0.0, 0.0, -plen * 0.18))
                    v0a = bm.verts.new(p0 - wv * 0.65)
                    v0b = bm.verts.new(p0 + wv * 0.65)
                    vma = bm.verts.new(pm - wv)
                    vmb = bm.verts.new(pm + wv)
                    vt = bm.verts.new(pt)
                    try:
                        f1 = bm.faces.new((v0a, v0b, vmb, vma))
                        f2 = bm.faces.new((vma, vmb, vt))
                        f1.smooth = True
                        f2.smooth = True
                        f1.loops[0][uv].uv = (0.0, tf * 0.6)
                        f1.loops[1][uv].uv = (1.0, tf * 0.6)
                        f1.loops[2][uv].uv = (1.0, min(1.0, tf * 0.6 + 0.30))
                        f1.loops[3][uv].uv = (0.0, min(1.0, tf * 0.6 + 0.30))
                        f2.loops[0][uv].uv = (0.0, min(1.0, tf * 0.6 + 0.30))
                        f2.loops[1][uv].uv = (1.0, min(1.0, tf * 0.6 + 0.30))
                        f2.loops[2][uv].uv = (0.5, 1.0)
                    except ValueError:
                        pass

    # 2. 6 Sculptural Broad Tropical Monstera / Alocasia Leaves on Tall Arching Petioles!
    n_mon = 6
    mon_az0 = base_az + 0.32
    for mi in range(n_mon):
        az = mon_az0 + (2.0 * math.pi * mi / n_mon) + rng.uniform(-0.24, 0.24)
        ca, sa = math.cos(az), math.sin(az)
        fwd = Vector((ca, sa, 0.0))
        # Tall graceful arching petiole rising from heart of the conservatory urn, curving cleanly into leaf UNDERSIDE!
        pet_h = rng.uniform(2.05, 3.15) * sc * (1.10 if mi < 2 else 0.94)
        pet_r = rng.uniform(0.68, 1.32) * sc
        p0 = Vector((ca * 0.14 * sc, sa * 0.14 * sc, z_soil - 0.08 * sc))
        p1 = p0 + fwd * (pet_r * 0.45) + Vector((0.0, 0.0, pet_h * 0.48))
        p2 = p0 + fwd * pet_r + Vector((0.0, 0.0, pet_h))

        bl_len = rng.uniform(1.38, 1.88) * sc
        bl_w = bl_len * rng.uniform(0.76, 0.88)
        pitch = rng.uniform(0.30, 0.58)  # tilted outward to display glossy blade toward room light!
        roll = rng.uniform(-0.20, 0.20)
        tm = (
            Matrix.Translation(p2)
            @ Matrix.Rotation(az - 0.5 * math.pi, 4, "Z")
            @ Matrix.Rotation(-pitch, 4, "X")
            @ Matrix.Rotation(roll, 4, "Y")
        )
        # Terminate petiole cleanly INTO the underside midrib base (curving up from underneath -> ZERO poke-through!)
        p_attach = tm @ Vector((0.0, 0.02 * bl_len, -0.01 * sc))
        p_under = tm @ Vector((0.0, -0.06 * bl_len, -0.45 * sc))
        p1 = p0.lerp(p_under, 0.55) + Vector((0.0, 0.0, 0.25 * sc))
        pet_pts = _sample_spline([p0, p1, p_under, p_attach], steps_per_seg=3)
        _add_smooth_tube(bm, uv, pet_pts, r_start=0.040 * sc, r_end=0.018 * sc, segs=5, cap_tip=False, mat_index=0)

        # Smooth 8-station sculpted 3D cupped heart-lobed tropical Monstera/Alocasia blade!
        # Midrib starts cleanly at y=0.0 while outer heart-lobes sweep gracefully back to y=-0.12 (real sinus!)
        # (y_mid_frac, y_lobe_off, half_w_frac, midrib_z_arch, edge_cup_z, notch_pinch)
        stations = [
            (0.00, -0.12, 0.22, 0.00, 0.05, 1.00),  # rounded heart basal lobes flanking clean sinus at y=0
            (0.05, -0.06, 0.42, 0.02, 0.08, 1.00),  # lower heart curve
            (0.16,  0.00, 0.50, 0.05, 0.10, 1.00),  # widest lower shoulder
            (0.32,  0.00, 0.48, 0.07, 0.11, 0.84),  # graceful first Monstera scallop indentation
            (0.48,  0.00, 0.45, 0.07, 0.10, 0.96),  # mid broad lobe
            (0.64,  0.00, 0.38, 0.05, 0.08, 0.85),  # second graceful scallop indentation
            (0.79,  0.00, 0.27, 0.01, 0.04, 0.96),  # upper curved lobe
            (0.91,  0.00, 0.13, -0.04, -0.01, 1.00), # tapered apex shoulder
        ]
        rows = []
        for ym, yoff, hwf, mz, ez, pinch in stations:
            y_c = ym * bl_len
            y_o = (ym + yoff) * bl_len
            y_m = (ym + yoff * 0.65) * bl_len
            hw = hwf * bl_w * pinch
            row = [
                bm.verts.new(tm @ Vector((-hw, y_o, (mz + ez) * bl_len))),
                bm.verts.new(tm @ Vector((-hw * 0.50, y_m, (mz + ez * 0.55) * bl_len))),
                bm.verts.new(tm @ Vector((0.0, y_c, mz * bl_len))),
                bm.verts.new(tm @ Vector((hw * 0.50, y_m, (mz + ez * 0.55) * bl_len))),
                bm.verts.new(tm @ Vector((hw, y_o, (mz + ez) * bl_len))),
            ]
            rows.append((row, max(0.0, min(1.0, ym))))

        u_cols = (0.0, 0.25, 0.5, 0.75, 1.0)
        for (r0, v0), (r1, v1) in zip(rows[:-1], rows[1:]):
            for ci in range(4):
                try:
                    f = bm.faces.new((r0[ci], r0[ci + 1], r1[ci + 1], r1[ci]))
                    f.smooth = True
                    f.loops[0][uv].uv = (u_cols[ci], v0)
                    f.loops[1][uv].uv = (u_cols[ci + 1], v0)
                    f.loops[2][uv].uv = (u_cols[ci + 1], v1)
                    f.loops[3][uv].uv = (u_cols[ci], v1)
                except ValueError:
                    pass
        # Graceful drooping tropical drip-tip apex
        v_tip = bm.verts.new(tm @ Vector((0.0, bl_len * 1.03, -0.14 * bl_len)))
        last_row, last_v = rows[-1]
        for ci in range(4):
            try:
                f = bm.faces.new((last_row[ci], last_row[ci + 1], v_tip))
                f.smooth = True
                f.loops[0][uv].uv = (u_cols[ci], last_v)
                f.loops[1][uv].uv = (u_cols[ci + 1], last_v)
                f.loops[2][uv].uv = (0.5, 1.0)
            except ValueError:
                pass

    # Guarantee zero drooping foliage vertices poke below floor plane Z = 0.08 * sc
    for v in bm.verts:
        if v.co.z < 0.08 * sc:
            v.co.z = 0.08 * sc

    bmesh.ops.recalc_face_normals(bm, faces=bm.faces)
    me_f = bpy.data.meshes.new(f"{name}_Foliage")
    bm.to_mesh(me_f)
    bm.free()
    me_f.materials.append(l_mat)
    ob_f = bpy.data.objects.new(f"{name}_Foliage", me_f)
    ob_f.location = origin
    collection.objects.link(ob_f)

    return [ob_urn, ob_f]
