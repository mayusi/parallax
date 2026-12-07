"""arch_pbr.py -- Real-world tiling 2K CC0 PBR architectural material library for Parallax World.

Binds locally cached AmbientCG 2K/1K PBR scans (`~/.cache/roblox-kit/materials/`) directly onto
architectural meshes at true world-space texel density (256-512 px/m, zero stretched 1024 prop-atlas
blur), enhanced with Cycles Ambient Occlusion crevice darkening and subtle base-of-wall dampness/grime.
"""

from __future__ import annotations

import glob
import os
from typing import Any

CACHE_MATS_DIR = os.path.join(os.path.expanduser("~"), ".cache", "roblox-kit", "materials")

# Architectural role -> {scan, tile_studs, tint (linear RGB), rough_mul, metal, normal_strength, grime}
ARCH_ROLES: dict[str, dict[str, Any]] = {
    "brick_red": {
        "scan": "Bricks104",
        "tile_studs": 4.2,
        "tint": (0.86, 0.78, 0.72),
        "rough_mul": 1.0,
        "metal": 0.0,
        "normal_strength": 1.25,
        "grime": 0.28,
    },
    "brick_dark": {
        "scan": "Bricks104",
        "tile_studs": 4.2,
        "tint": (0.48, 0.44, 0.42),
        "rough_mul": 1.05,
        "metal": 0.0,
        "normal_strength": 1.30,
        "grime": 0.32,
    },
    "concrete_weathered": {
        "scan": "Concrete034",
        "tile_studs": 10.0,
        "tint": (0.88, 0.87, 0.85),
        "rough_mul": 1.0,
        "metal": 0.0,
        "normal_strength": 0.95,
        "grime": 0.30,
    },
    "concrete_panel": {
        "scan": "Concrete034",
        "tile_studs": 12.0,
        "tint": (0.94, 0.94, 0.93),
        "rough_mul": 0.88,
        "metal": 0.0,
        "normal_strength": 0.70,
        "grime": 0.16,
    },
    "plaster_warm": {
        "scan": "Concrete034",
        "tile_studs": 9.0,
        "tint": (0.95, 0.90, 0.82),
        "rough_mul": 0.95,
        "metal": 0.0,
        "normal_strength": 0.45,
        "grime": 0.10,
    },
    "plaster_white": {
        "scan": "Concrete034",
        "tile_studs": 11.0,
        "tint": (0.94, 0.94, 0.95),
        "rough_mul": 0.75,
        "metal": 0.0,
        "normal_strength": 0.35,
        "grime": 0.06,
    },
    "stone_granite": {
        "scan": "Granite001A@1K",
        "tile_studs": 8.0,
        "tint": (0.86, 0.85, 0.84),
        "rough_mul": 0.95,
        "metal": 0.0,
        "normal_strength": 1.05,
        "grime": 0.26,
    },
    "stone_dark": {
        "scan": "Granite003A@1K",
        "tile_studs": 8.0,
        "tint": (0.68, 0.68, 0.70),
        "rough_mul": 0.92,
        "metal": 0.0,
        "normal_strength": 1.10,
        "grime": 0.24,
    },
    "travertine": {
        "scan": "Granite007A@1K",
        "tile_studs": 9.5,
        "tint": (0.94, 0.89, 0.80),
        "rough_mul": 0.82,
        "metal": 0.0,
        "normal_strength": 0.55,
        "grime": 0.12,
    },
    "wood_floor": {
        "scan": "WoodFloor043",
        "tile_studs": 6.5,
        "tint": (0.92, 0.88, 0.82),
        "rough_mul": 0.85,
        "metal": 0.0,
        "normal_strength": 0.85,
        "grime": 0.08,
    },
    "wood_plank": {
        "scan": "Wood066",
        "tile_studs": 6.0,
        "tint": (0.90, 0.86, 0.80),
        "rough_mul": 0.95,
        "metal": 0.0,
        "normal_strength": 0.90,
        "grime": 0.16,
    },
    "timber_dark": {
        "scan": "Wood096",
        "tile_studs": 6.5,
        "tint": (0.58, 0.52, 0.46),
        "rough_mul": 0.95,
        "metal": 0.0,
        "normal_strength": 0.95,
        "grime": 0.18,
    },
    "slate_roof": {
        "scan": "Rock064",
        "tile_studs": 8.0,
        "tint": (0.42, 0.45, 0.50),
        "rough_mul": 0.92,
        "metal": 0.0,
        "normal_strength": 1.15,
        "grime": 0.14,
    },
    "metal_brushed": {
        "scan": "Metal049A",
        "tile_studs": 6.0,
        "tint": (0.94, 0.95, 0.96),
        "rough_mul": 0.78,
        "metal": 0.92,
        "normal_strength": 0.50,
        "grime": 0.08,
    },
    "metal_dark": {
        "scan": "Metal027",
        "tile_studs": 6.0,
        "tint": (0.34, 0.36, 0.40),
        "rough_mul": 0.88,
        "metal": 0.85,
        "normal_strength": 0.65,
        "grime": 0.18,
    },
    "rust_steel": {
        "scan": "Rust009",
        "tile_studs": 6.5,
        "tint": (0.92, 0.88, 0.84),
        "rough_mul": 1.0,
        "metal": 0.35,
        "normal_strength": 1.15,
        "grime": 0.22,
    },
    "fabric_awning": {
        "scan": "Fabric030",
        "tile_studs": 4.5,
        "tint": (0.28, 0.42, 0.34),
        "rough_mul": 1.05,
        "metal": 0.0,
        "normal_strength": 0.75,
        "grime": 0.10,
    },
    "asphalt_dark": {
        "scan": "Gravel023@1K",
        "tile_studs": 9.0,
        "tint": (0.26, 0.27, 0.29),
        "rough_mul": 0.85,
        "metal": 0.0,
        "normal_strength": 0.85,
        "grime": 0.12,
    },
    "glazing_blue": {
        "scan": "Metal049A",
        "tile_studs": 14.0,
        "tint": (0.14, 0.32, 0.48),
        "rough_mul": 0.18,
        "metal": 0.35,
        "normal_strength": 0.08,
        "grime": 0.0,
    },
}


def resolve_scan_maps(scan_name: str, cache_dir: str | None = None) -> dict[str, str]:
    """Return {color, normal, roughness, ao, metalness} absolute paths for a cached AmbientCG scan."""
    root = cache_dir or CACHE_MATS_DIR
    cands = [os.path.join(root, scan_name)]
    if "@" not in scan_name:
        cands.extend(sorted(glob.glob(os.path.join(root, f"{scan_name}@*"))))
    folder = next((c for c in cands if os.path.isdir(c)), None)
    if not folder:
        return {}

    found: dict[str, str] = {}
    for fn in sorted(os.listdir(folder)):
        low = fn.lower()
        if not (low.endswith(".jpg") or low.endswith(".png")):
            continue
        full = os.path.join(folder, fn)
        if "_color." in low:
            found["color"] = full
        elif "_normalgl." in low:
            found["normal"] = full
        elif "_normaldx." in low and "normal" not in found:
            found["normal"] = full
        elif "_roughness." in low:
            found["roughness"] = full
        elif "_ambientocclusion." in low or "_ao." in low:
            found["ao"] = full
        elif "_metalness." in low:
            found["metalness"] = full
    return found


def list_roles() -> list[str]:
    """Return sorted list of supported architectural PBR material role names."""
    return sorted(ARCH_ROLES.keys())


def resolve_role_spec(role_or_cfg: str | dict[str, Any], cache_dir: str | None = None) -> dict[str, Any]:
    """Resolve an architectural role name or dict override into full spec + local scan map paths."""
    if isinstance(role_or_cfg, dict):
        role_name = str(role_or_cfg.get("role") or "concrete_weathered")
        base = dict(ARCH_ROLES.get(role_name, ARCH_ROLES["concrete_weathered"]))
        base.update(role_or_cfg)
    else:
        role_name = str(role_or_cfg)
        base = dict(ARCH_ROLES.get(role_name, ARCH_ROLES["concrete_weathered"]))
    base["role"] = role_name
    base["maps"] = resolve_scan_maps(str(base.get("scan") or "Concrete034"), cache_dir=cache_dir)
    return base


def build_cycles_tiling_material(
    mat_name: str,
    role_or_cfg: str | dict[str, Any],
    load_img_fn=None,
    cache_dir: str | None = None,
):
    """Build a Cycles/EEVEE world-scale tiling 2K PBR material with crevice AO and base-of-wall grime."""
    import bpy

    spec = resolve_role_spec(role_or_cfg, cache_dir=cache_dir)
    maps = spec["maps"]
    tile_studs = max(0.5, float(spec.get("tile_studs", 8.0)))
    tint = tuple(float(c) for c in (spec.get("tint") or (1.0, 1.0, 1.0))[:3])
    rough_mul = float(spec.get("rough_mul", 1.0))
    metal_val = float(spec.get("metal", 0.0))
    norm_str = float(spec.get("normal_strength", 1.0))
    grime_amt = float(spec.get("grime", 0.22))

    mat = bpy.data.materials.new(mat_name)
    mat.use_nodes = True
    nt = mat.node_tree
    bsdf = next(n for n in nt.nodes if n.type == "BSDF_PRINCIPLED")

    def _load(path: str, non_color: bool):
        if load_img_fn is not None:
            return load_img_fn(path, non_color=non_color)
        im = bpy.data.images.load(path, check_existing=True)
        try:
            im.colorspace_settings.name = "Non-Color" if non_color else "sRGB"
        except Exception:
            pass
        return im

    # Use mesh UV coordinates scaled by 1/tile_studs (building_shell.py authors world-scale UVs directly in studs),
    # or triplanar world-scale BOX projection when `uv_mode == "box"` (ideal for large sculpted landmarks!).
    use_box = str(spec.get("uv_mode") or "uv").lower() == "box"
    tc = nt.nodes.new("ShaderNodeTexCoord")
    mp = nt.nodes.new("ShaderNodeMapping")
    mp.inputs["Scale"].default_value = (1.0 / tile_studs, 1.0 / tile_studs, 1.0 / tile_studs)
    if use_box:
        geo_uv = nt.nodes.new("ShaderNodeNewGeometry")
        nt.links.new(geo_uv.outputs["Position"], mp.inputs["Vector"])
    else:
        nt.links.new(tc.outputs["UV"], mp.inputs["Vector"])

    def _cfg_tex(tex_node):
        if use_box:
            tex_node.projection = "BOX"
            tex_node.projection_blend = 0.22
        return tex_node

    # Base color + tint + scan AO + Cycles geometric crevice AO + subtle base-of-wall dampness gradient
    if maps.get("color"):
        t_col = _cfg_tex(nt.nodes.new("ShaderNodeTexImage"))
        t_col.image = _load(maps["color"], non_color=False)
        nt.links.new(mp.outputs["Vector"], t_col.inputs["Vector"])
        col_out = t_col.outputs["Color"]

        # Apply subtle architectural tint multiply
        mix_tint = nt.nodes.new("ShaderNodeMix")
        mix_tint.data_type = "RGBA"
        mix_tint.blend_type = "MULTIPLY"
        mix_tint.inputs["Factor"].default_value = 1.0
        mix_tint.inputs[7].default_value = (*tint, 1.0)
        nt.links.new(col_out, mix_tint.inputs[6])
        col_out = mix_tint.outputs[2]

        # Multiply scan AmbientOcclusion map if present
        if maps.get("ao"):
            t_ao = _cfg_tex(nt.nodes.new("ShaderNodeTexImage"))
            t_ao.image = _load(maps["ao"], non_color=True)
            nt.links.new(mp.outputs["Vector"], t_ao.inputs["Vector"])
            mix_sao = nt.nodes.new("ShaderNodeMix")
            mix_sao.data_type = "RGBA"
            mix_sao.blend_type = "MULTIPLY"
            mix_sao.inputs["Factor"].default_value = 0.55
            nt.links.new(col_out, mix_sao.inputs[6])
            nt.links.new(t_ao.outputs["Color"], mix_sao.inputs[7])
            col_out = mix_sao.outputs[2]
    else:
        col_out = None
        bsdf.inputs["Base Color"].default_value = (*tint, 1.0)

    if col_out is not None:
        # Geometric crevice Ambient Occlusion (grounds window reveals, cornices, plinths, and corners)
        ao = nt.nodes.new("ShaderNodeAmbientOcclusion")
        ao.samples = 8
        ao.inputs["Distance"].default_value = 2.4
        nt.links.new(col_out, ao.inputs["Color"])
        mix_ao = nt.nodes.new("ShaderNodeMix")
        mix_ao.data_type = "RGBA"
        mix_ao.blend_type = "MULTIPLY"
        mix_ao.inputs["Factor"].default_value = 0.42
        nt.links.new(col_out, mix_ao.inputs[6])
        nt.links.new(ao.outputs["AO"], mix_ao.inputs[7])
        col_out = mix_ao.outputs[2]

        # Subtle world-Z base-of-wall grime/dampness weathering (bottom 3 studs above ground)
        if grime_amt > 0.01:
            geo = nt.nodes.new("ShaderNodeNewGeometry")
            sep = nt.nodes.new("ShaderNodeSeparateXYZ")
            nt.links.new(geo.outputs["Position"], sep.inputs["Vector"])
            mr = nt.nodes.new("ShaderNodeMapRange")
            mr.clamp = True
            mr.inputs["From Min"].default_value = 0.0
            mr.inputs["From Max"].default_value = 3.2
            mr.inputs["To Min"].default_value = grime_amt
            mr.inputs["To Max"].default_value = 0.0
            nt.links.new(sep.outputs["Z"], mr.inputs["Value"])
            mix_grime = nt.nodes.new("ShaderNodeMix")
            mix_grime.data_type = "RGBA"
            mix_grime.blend_type = "MULTIPLY"
            mix_grime.inputs[7].default_value = (0.42, 0.40, 0.37, 1.0)
            nt.links.new(mr.outputs["Result"], mix_grime.inputs["Factor"])
            nt.links.new(col_out, mix_grime.inputs[6])
            col_out = mix_grime.outputs[2]

        nt.links.new(col_out, bsdf.inputs["Base Color"])

    if maps.get("roughness"):
        t_r = _cfg_tex(nt.nodes.new("ShaderNodeTexImage"))
        t_r.image = _load(maps["roughness"], non_color=True)
        nt.links.new(mp.outputs["Vector"], t_r.inputs["Vector"])
        mul_r = nt.nodes.new("ShaderNodeMath")
        mul_r.operation = "MULTIPLY"
        mul_r.use_clamp = True
        mul_r.inputs[1].default_value = rough_mul
        nt.links.new(t_r.outputs["Color"], mul_r.inputs[0])
        nt.links.new(mul_r.outputs["Value"], bsdf.inputs["Roughness"])
    else:
        bsdf.inputs["Roughness"].default_value = max(0.05, min(0.95, 0.55 * rough_mul))

    if maps.get("metalness") and metal_val > 0.05:
        t_m = _cfg_tex(nt.nodes.new("ShaderNodeTexImage"))
        t_m.image = _load(maps["metalness"], non_color=True)
        nt.links.new(mp.outputs["Vector"], t_m.inputs["Vector"])
        nt.links.new(t_m.outputs["Color"], bsdf.inputs["Metallic"])
    else:
        bsdf.inputs["Metallic"].default_value = metal_val

    if maps.get("normal"):
        t_n = _cfg_tex(nt.nodes.new("ShaderNodeTexImage"))
        t_n.image = _load(maps["normal"], non_color=True)
        nt.links.new(mp.outputs["Vector"], t_n.inputs["Vector"])
        nm = nt.nodes.new("ShaderNodeNormalMap")
        nm.inputs["Strength"].default_value = norm_str
        nt.links.new(t_n.outputs["Color"], nm.inputs["Color"])
        nt.links.new(nm.outputs["Normal"], bsdf.inputs["Normal"])

    return mat
