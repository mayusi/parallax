"""hero_props.py -- Tier 2: Precision Blender Hard-Surface CAD Hero Prop Library (World v4).

Replaces melted-clay generative AI 3D meshes with museum-grade, razor-sharp beveled,
smooth-shaded, multi-material mechanical & scientific CAD assemblies in Blender coordinates
(X right, Y depth/forward, Z up; 1 Blender unit = 1 Roblox stud = 0.28 m):

  1. `build_cad_exo_rover` (`exo_rover_6x6`):
       Armored 6x6 dark-titanium planetary exploration rover (~11.5 x 6.4 x 5.8, <= 17,500 tris)
       with faceted skid-plate hull, sculpted raised trapezoidal wheel-arch fenders, sloped
       transparent glass canopy revealing a lit interior cab (cyan telemetry dashboard, steering
       yoke, dual contoured seats), 6 deep-treaded off-road wheels seated flush at Z=0.0 with
       articulated double-wishbone A-arms & chrome coil-over shocks, front bull-bar + warm LED
       headlights, roof rack with amber strobe & gimbaled parabolic comms dish, and rear modular
       cargo bay carrying 3 strapped pressurized O2 cylinders + brass valve manifolds.

  2. `build_cad_crystalline_containment` (`crystalline_containment_core`):
       Stepped hexagonal brushed-titanium containment unit (~3.8 x 3.8 x 6.2, <= 11,000 tris)
       with 12 perimeter hex bolts, cyan diagnostic ring, angled keypad flange, 32-segment clear
       armored glass cylinder framed by 6 dark-titanium struts & finned magnetic emitter crown,
       and a suspended multi-faceted obsidian-cyan crystal spire inside 2 tilted concentric brass
       magnetic gimbal rings locked by 3 ultra-thin cyan laser containment beams.

  3. `build_cad_sci_fi_console` (`sci_fi_console`):
       Sculpted dual-bay aerospace command workstation (~4.4 x 2.1 x 3.8, <= 5,000 tris) with
       chamfered twin pedestal legs flush at Z=0.0, sloped titanium keyboard & toggle-switch deck
       (individual beveled key clusters + glowing cyan/amber status LEDs), and dual angled framed
       widescreen telemetry displays mapped right-way-round to `panel_telemetry`.

  4. `build_cad_cryo_rack` (`cryo_rack`):
       Vertical brushed-titanium scientific specimen rack (~3.6 x 1.5 x 5.4, <= 6,500 tris) with
       bolted top/bottom manifold headers, 6 vertical transparent glass containment tubes filled
       with glowing cyan/amber fluid & suspended faceted mineral samples, curved cryogenic copper
       side pressure pipes, and machined analog pressure gauges.

Pure-Python import safe (all `bpy`/`bmesh`/`mathutils` imports are lazy inside builders).
"""

from __future__ import annotations

import math
from typing import Any, Callable


# ---------------------------------------------------------------------------
# Material Resolution & Calibrated PBR Fallbacks
# ---------------------------------------------------------------------------


def _pick_existing_mat(mats: dict[str, Any] | None, keys: tuple[str, ...], bpy_names: tuple[str, ...] = ()):
    import bpy

    if isinstance(mats, dict):
        for k in keys:
            m = mats.get(k)
            if m is not None:
                return m
    for bn in bpy_names:
        m = bpy.data.materials.get(bn)
        if m is not None:
            return m
    return None


def _make_pbr_mat(
    mat_name: str,
    base_color: tuple[float, float, float],
    *,
    metallic: float = 0.0,
    roughness: float = 0.4,
    coat_weight: float = 0.0,
    coat_roughness: float = 0.15,
    emit_color: tuple[float, float, float] | None = None,
    emit_strength: float = 0.0,
    alpha: float = 1.0,
    transmission: float = 0.0,
    ior: float = 1.45,
):
    import bpy

    existing = bpy.data.materials.get(mat_name)
    if existing is not None:
        return existing
    mat = bpy.data.materials.new(mat_name)
    mat.use_nodes = True
    bsdf = mat.node_tree.nodes.get("Principled BSDF")
    if bsdf is not None:
        bsdf.inputs["Base Color"].default_value = (*base_color, 1.0)
        bsdf.inputs["Metallic"].default_value = float(metallic)
        bsdf.inputs["Roughness"].default_value = float(roughness)
        if "IOR" in bsdf.inputs:
            bsdf.inputs["IOR"].default_value = float(ior)
        if "Coat Weight" in bsdf.inputs and coat_weight > 0.0:
            bsdf.inputs["Coat Weight"].default_value = float(coat_weight)
            if "Coat Roughness" in bsdf.inputs:
                bsdf.inputs["Coat Roughness"].default_value = float(coat_roughness)
        if "Transmission Weight" in bsdf.inputs and transmission > 0.0:
            bsdf.inputs["Transmission Weight"].default_value = float(transmission)
        if "Alpha" in bsdf.inputs and alpha < 1.0:
            bsdf.inputs["Alpha"].default_value = float(alpha)
        if emit_color is not None and emit_strength > 0.0:
            if "Emission Color" in bsdf.inputs:
                bsdf.inputs["Emission Color"].default_value = (*emit_color, 1.0)
            if "Emission Strength" in bsdf.inputs:
                bsdf.inputs["Emission Strength"].default_value = float(emit_strength)
    return mat


def _make_thin_glass_mat(mat_name: str = "v4_arch_glass", tint=(0.82, 0.91, 0.96), roughness: float = 0.03):
    """Cycles/EEVEE thin Fresnel architectural glass with shadow-ray bypass (reveals lit interiors cleanly)."""
    import bpy

    existing = bpy.data.materials.get(mat_name)
    if existing is not None:
        return existing
    mat = bpy.data.materials.new(mat_name)
    mat.use_nodes = True
    nt = mat.node_tree
    nt.nodes.clear()
    out = nt.nodes.new("ShaderNodeOutputMaterial")
    lp = nt.nodes.new("ShaderNodeLightPath")
    transp = nt.nodes.new("ShaderNodeBsdfTransparent")
    transp.inputs["Color"].default_value = (0.94, 0.97, 0.99, 1.0)
    glossy = nt.nodes.new("ShaderNodeBsdfGlossy")
    glossy.inputs["Color"].default_value = (*tint, 1.0)
    glossy.inputs["Roughness"].default_value = roughness
    fresnel = nt.nodes.new("ShaderNodeLayerWeight")
    fresnel.inputs["Blend"].default_value = 0.16
    mix_vis = nt.nodes.new("ShaderNodeMixShader")
    nt.links.new(fresnel.outputs["Fresnel"], mix_vis.inputs["Fac"])
    nt.links.new(transp.outputs["BSDF"], mix_vis.inputs[1])
    nt.links.new(glossy.outputs["BSDF"], mix_vis.inputs[2])
    mix_sh = nt.nodes.new("ShaderNodeMixShader")
    nt.links.new(lp.outputs["Is Shadow Ray"], mix_sh.inputs["Fac"])
    nt.links.new(mix_vis.outputs["Shader"], mix_sh.inputs[1])
    nt.links.new(transp.outputs["BSDF"], mix_sh.inputs[2])
    nt.links.new(mix_sh.outputs["Shader"], out.inputs["Surface"])
    return mat


def _make_translucent_fluid_mat(
    mat_name: str,
    color: tuple[float, float, float],
    emit_strength: float = 0.85,
    opacity: float = 0.34,
):
    """Translucent glowing cryogenic specimen fluid revealing suspended mineral crystals inside."""
    import bpy

    existing = bpy.data.materials.get(mat_name)
    if existing is not None:
        return existing
    mat = bpy.data.materials.new(mat_name)
    mat.use_nodes = True
    nt = mat.node_tree
    nt.nodes.clear()
    out = nt.nodes.new("ShaderNodeOutputMaterial")
    lp = nt.nodes.new("ShaderNodeLightPath")
    transp = nt.nodes.new("ShaderNodeBsdfTransparent")
    transp.inputs["Color"].default_value = (
        0.55 + 0.45 * color[0],
        0.55 + 0.45 * color[1],
        0.55 + 0.45 * color[2],
        1.0,
    )
    emit = nt.nodes.new("ShaderNodeEmission")
    emit.inputs["Color"].default_value = (*color, 1.0)
    emit.inputs["Strength"].default_value = float(emit_strength)
    lw = nt.nodes.new("ShaderNodeLayerWeight")
    lw.inputs["Blend"].default_value = float(opacity)
    mix_vis = nt.nodes.new("ShaderNodeMixShader")
    nt.links.new(lw.outputs["Facing"], mix_vis.inputs["Fac"])
    nt.links.new(transp.outputs["BSDF"], mix_vis.inputs[1])
    nt.links.new(emit.outputs["Emission"], mix_vis.inputs[2])
    mix_sh = nt.nodes.new("ShaderNodeMixShader")
    nt.links.new(lp.outputs["Is Shadow Ray"], mix_sh.inputs["Fac"])
    nt.links.new(mix_vis.outputs["Shader"], mix_sh.inputs[1])
    nt.links.new(transp.outputs["BSDF"], mix_sh.inputs[2])
    nt.links.new(mix_sh.outputs["Shader"], out.inputs["Surface"])
    return mat


def _make_organic_botanical_mat(
    mat_name: str,
    color_stops: list[tuple[float, tuple[float, float, float]]],
    *,
    noise_scale_a: float = 12.0,
    noise_scale_b: float = 44.0,
    noise_detail: float = 8.0,
    roughness_base: float = 0.84,
    roughness_span: float = 0.14,
    bump_strength: float = 0.65,
    bump_distance: float = 0.035,
    sheen_weight: float = 0.0,
    subsurface_weight: float = 0.0,
    coat_weight: float = 0.0,
    coat_roughness: float = 0.22,
):
    """Build a multi-octave procedural Cycles/EEVEE organic shader (soil, moss, fern foliage, wet pebbles)."""
    import bpy

    existing = bpy.data.materials.get(mat_name)
    if existing is not None:
        return existing
    mat = bpy.data.materials.new(mat_name)
    mat.use_nodes = True
    nt = mat.node_tree
    nt.nodes.clear()

    out = nt.nodes.new("ShaderNodeOutputMaterial")
    bsdf = nt.nodes.new("ShaderNodeBsdfPrincipled")
    nt.links.new(bsdf.outputs["BSDF"], out.inputs["Surface"])

    tex_coord = nt.nodes.new("ShaderNodeTexCoord")

    n_a = nt.nodes.new("ShaderNodeTexNoise")
    n_a.inputs["Scale"].default_value = float(noise_scale_a)
    n_a.inputs["Detail"].default_value = float(noise_detail)
    n_a.inputs["Roughness"].default_value = 0.68
    nt.links.new(tex_coord.outputs["Object"], n_a.inputs["Vector"])

    n_b = nt.nodes.new("ShaderNodeTexNoise")
    n_b.inputs["Scale"].default_value = float(noise_scale_b)
    n_b.inputs["Detail"].default_value = float(noise_detail)
    n_b.inputs["Roughness"].default_value = 0.72
    nt.links.new(tex_coord.outputs["Object"], n_b.inputs["Vector"])

    mix_f = nt.nodes.new("ShaderNodeMath")
    mix_f.operation = "MULTIPLY_ADD"
    mix_f.inputs[1].default_value = 0.62
    nt.links.new(n_a.outputs["Fac"], mix_f.inputs[0])
    mul_b = nt.nodes.new("ShaderNodeMath")
    mul_b.operation = "MULTIPLY"
    mul_b.inputs[1].default_value = 0.38
    nt.links.new(n_b.outputs["Fac"], mul_b.inputs[0])
    nt.links.new(mul_b.outputs["Value"], mix_f.inputs[2])

    ramp = nt.nodes.new("ShaderNodeValToRGB")
    elems = ramp.color_ramp.elements
    while len(elems) > 2:
        elems.remove(elems[-1])
    for idx_s, (pos, col) in enumerate(color_stops):
        if idx_s < 2:
            e = elems[idx_s]
            e.position = float(pos)
        else:
            e = elems.new(float(pos))
        e.color = (*col, 1.0)
    nt.links.new(mix_f.outputs["Value"], ramp.inputs["Fac"])
    nt.links.new(ramp.outputs["Color"], bsdf.inputs["Base Color"])

    # Roughness variation from macro noise
    map_r = nt.nodes.new("ShaderNodeMapRange")
    map_r.inputs["From Min"].default_value = 0.25
    map_r.inputs["From Max"].default_value = 0.75
    map_r.inputs["To Min"].default_value = max(0.05, float(roughness_base) - float(roughness_span) * 0.5)
    map_r.inputs["To Max"].default_value = min(0.98, float(roughness_base) + float(roughness_span) * 0.5)
    nt.links.new(mix_f.outputs["Value"], map_r.inputs["Value"])
    nt.links.new(map_r.outputs["Result"], bsdf.inputs["Roughness"])

    # Tactile organic surface bump
    if bump_strength > 1e-3:
        bump = nt.nodes.new("ShaderNodeBump")
        bump.inputs["Strength"].default_value = float(bump_strength)
        bump.inputs["Distance"].default_value = float(bump_distance)
        nt.links.new(mix_f.outputs["Value"], bump.inputs["Height"])
        nt.links.new(bump.outputs["Normal"], bsdf.inputs["Normal"])

    if "Sheen Weight" in bsdf.inputs and sheen_weight > 0.0:
        bsdf.inputs["Sheen Weight"].default_value = float(sheen_weight)
    if "Subsurface Weight" in bsdf.inputs and subsurface_weight > 0.0:
        bsdf.inputs["Subsurface Weight"].default_value = float(subsurface_weight)
        if "Subsurface Scale" in bsdf.inputs:
            bsdf.inputs["Subsurface Scale"].default_value = 0.025
    if "Coat Weight" in bsdf.inputs and coat_weight > 0.0:
        bsdf.inputs["Coat Weight"].default_value = float(coat_weight)
        if "Coat Roughness" in bsdf.inputs:
            bsdf.inputs["Coat Roughness"].default_value = float(coat_roughness)
    return mat


def _resolve_cad_materials(mats: dict[str, Any] | None) -> dict[str, Any]:
    """Resolve all materials used by Tier-2 CAD hero props, falling back to rich PBR shaders."""
    m_dark = _pick_existing_mat(
        mats,
        ("v4_titanium_hull_dark", "titanium_hull_dark", "iron"),
        ("v4_titanium_hull_dark",),
    ) or _make_pbr_mat(
        "v4_titanium_hull_dark",
        (0.11, 0.13, 0.17),
        metallic=0.86,
        roughness=0.34,
        coat_weight=0.14,
        coat_roughness=0.22,
    )

    m_trim = _pick_existing_mat(
        mats,
        ("v4_titanium_trim_light", "titanium_trim_light", "grated_steel_catwalk"),
        ("v4_titanium_trim_light",),
    ) or _make_pbr_mat(
        "v4_titanium_trim_light",
        (0.54, 0.58, 0.66),
        metallic=0.90,
        roughness=0.24,
        coat_weight=0.10,
        coat_roughness=0.18,
    )

    m_wheel_alloy = _pick_existing_mat(
        mats,
        ("alloy_wheel_metal", "v4_alloy_wheel_metal", "v4_titanium_trim_light", "titanium_trim_light"),
        ("v4_alloy_wheel_metal", "alloy_wheel_metal", "v4_titanium_trim_light"),
    ) or _make_pbr_mat(
        "v4_alloy_wheel_metal",
        (0.68, 0.72, 0.78),
        metallic=0.93,
        roughness=0.20,
        coat_weight=0.12,
        coat_roughness=0.14,
    )

    m_chrome = _pick_existing_mat(
        mats,
        ("v4_cad_chrome_piston", "chrome_piston"),
        ("v4_cad_chrome_piston",),
    ) or _make_pbr_mat(
        "v4_cad_chrome_piston",
        (0.84, 0.88, 0.92),
        metallic=0.98,
        roughness=0.09,
        coat_weight=0.20,
        coat_roughness=0.05,
    )

    m_rubber = _pick_existing_mat(
        mats,
        ("rubber_tire_tread", "v4_rubber_tire_tread", "rubber"),
        ("rubber_tire_tread",),
    ) or _make_pbr_mat(
        "rubber_tire_tread",
        (0.036, 0.038, 0.044),
        metallic=0.0,
        roughness=0.84,
    )

    m_glass = _pick_existing_mat(
        mats,
        ("v4_arch_glass", "glass"),
        ("v4_arch_glass",),
    ) or _make_thin_glass_mat("v4_arch_glass")

    m_brass = _pick_existing_mat(
        mats,
        ("brass", "v4_brass", "bronze_arch", "bronze"),
        ("v4_cad_brass_gimbal", "v4_brass"),
    ) or _make_pbr_mat(
        "v4_cad_brass_gimbal",
        (0.76, 0.56, 0.24),
        metallic=0.92,
        roughness=0.22,
        coat_weight=0.15,
    )

    m_copper = _pick_existing_mat(
        mats,
        ("v4_cad_copper_pipe", "copper", "bronze"),
        ("v4_cad_copper_pipe",),
    ) or _make_pbr_mat(
        "v4_cad_copper_pipe",
        (0.76, 0.36, 0.19),
        metallic=0.92,
        roughness=0.24,
        coat_weight=0.12,
    )

    m_seat = _pick_existing_mat(
        mats,
        ("v4_cad_cockpit_seat", "cockpit_seat"),
        ("v4_cad_cockpit_seat",),
    ) or _make_pbr_mat(
        "v4_cad_cockpit_seat",
        (0.075, 0.082, 0.098),
        metallic=0.04,
        roughness=0.72,
    )

    m_crystal = _pick_existing_mat(
        mats,
        ("biolum_crystal_cyan", "v4_biolum_crystal_cyan"),
        ("v4_biolum_crystal_cyan", "v4_cad_obsidian_crystal"),
    ) or _make_pbr_mat(
        "v4_cad_obsidian_crystal",
        (0.015, 0.08, 0.13),
        metallic=0.22,
        roughness=0.06,
        coat_weight=0.95,
        coat_roughness=0.03,
        emit_color=(0.06, 0.78, 0.96),
        emit_strength=0.45,
        ior=1.64,
    )

    m_cyan = _pick_existing_mat(
        mats,
        ("reactor_core_cyan", "holo_cyan_display", "v4_reactor_core_cyan", "v4_holo_cyan_display"),
        ("v4_reactor_core_cyan", "v4_holo_cyan_display", "v4_cad_cyan_emit"),
    ) or _make_pbr_mat(
        "v4_cad_cyan_emit",
        (0.08, 0.88, 1.0),
        metallic=0.0,
        roughness=0.14,
        emit_color=(0.08, 0.88, 1.0),
        emit_strength=4.2,
    )

    m_amber = _pick_existing_mat(
        mats,
        ("beacon_amber_strip", "v4_beacon_amber_strip"),
        ("v4_beacon_amber_strip", "v4_cad_amber_emit"),
    ) or _make_pbr_mat(
        "v4_cad_amber_emit",
        (1.0, 0.48, 0.06),
        metallic=0.0,
        roughness=0.18,
        emit_color=(1.0, 0.48, 0.06),
        emit_strength=4.0,
    )

    m_headlight = _pick_existing_mat(
        mats,
        ("v4_cad_headlight_led", "tungsten_interior_strip"),
        ("v4_cad_headlight_led",),
    ) or _make_pbr_mat(
        "v4_cad_headlight_led",
        (1.0, 0.95, 0.82),
        metallic=0.0,
        roughness=0.08,
        emit_color=(1.0, 0.94, 0.78),
        emit_strength=7.5,
    )

    m_telemetry = _pick_existing_mat(
        mats,
        ("panel_telemetry", "v4_panel_telemetry", "telemetry_mat", "holo_cyan_display"),
        ("v4_panel_telemetry", "v4_holo_cyan_display"),
    ) or m_cyan

    m_fluid_cyan = _pick_existing_mat(
        mats,
        ("v4_cad_cryo_fluid_cyan",),
        ("v4_cad_cryo_fluid_cyan",),
    ) or _make_translucent_fluid_mat(
        "v4_cad_cryo_fluid_cyan",
        (0.06, 0.84, 1.0),
        emit_strength=1.15,
        opacity=0.36,
    )

    m_fluid_amber = _pick_existing_mat(
        mats,
        ("v4_cad_cryo_fluid_amber",),
        ("v4_cad_cryo_fluid_amber",),
    ) or _make_translucent_fluid_mat(
        "v4_cad_cryo_fluid_amber",
        (1.0, 0.50, 0.08),
        emit_strength=1.10,
        opacity=0.36,
    )

    # Gothic-Botanical Conservatory & Library Hero Roles (World v4.5)
    m_gothic_stone = _pick_existing_mat(
        mats,
        ("gothic_limestone_mossy", "v4_gothic_limestone_mossy", "istrian", "limestone", "plinth"),
        ("v4_gothic_limestone_mossy", "v4_venetian_istrian_stone", "v4_limestone"),
    ) or _make_pbr_mat(
        "v4_cad_gothic_limestone",
        (0.56, 0.54, 0.48),
        metallic=0.0,
        roughness=0.64,
    )

    m_dark_oak = _pick_existing_mat(
        mats,
        ("dark_oak_library", "v4_dark_oak_library", "wood_dark", "gondola_mahogany", "cantina_warm_oak"),
        ("v4_dark_oak_library", "v4_wood_espresso", "v4_gondola_mahogany"),
    ) or _make_pbr_mat(
        "v4_cad_dark_oak_library",
        (0.14, 0.082, 0.044),
        metallic=0.0,
        roughness=0.36,
        coat_weight=0.22,
        coat_roughness=0.18,
    )

    m_verdigris_iron = _pick_existing_mat(
        mats,
        ("wrought_iron_verdigris", "v4_wrought_iron_verdigris", "verdigris_bronze", "iron"),
        ("v4_wrought_iron_verdigris", "v4_verdigris_bronze", "v4_iron"),
    ) or _make_pbr_mat(
        "v4_cad_wrought_iron_verdigris",
        (0.10, 0.155, 0.138),
        metallic=0.86,
        roughness=0.36,
        coat_weight=0.10,
    )

    m_antique_brass = _pick_existing_mat(
        mats,
        ("antique_brass_burnished", "v4_antique_brass_burnished", "brass", "v4_brass", "bronze_arch"),
        ("v4_antique_brass_burnished", "v4_brass", "v4_cad_brass_gimbal"),
    ) or _make_pbr_mat(
        "v4_cad_antique_brass",
        (0.79, 0.59, 0.24),
        metallic=0.94,
        roughness=0.20,
        coat_weight=0.15,
        coat_roughness=0.12,
    )

    m_sun_gold = _pick_existing_mat(
        mats,
        ("v4_cad_orrery_sun_gold",),
        ("v4_cad_orrery_sun_gold",),
    ) or _make_pbr_mat(
        "v4_cad_orrery_sun_gold",
        (1.0, 0.80, 0.30),
        metallic=0.32,
        roughness=0.14,
        coat_weight=0.35,
        emit_color=(1.0, 0.74, 0.24),
        emit_strength=4.6,
    )

    m_lantern_amber = _pick_existing_mat(
        mats,
        ("venetian_lantern_glass", "lantern_glass", "v4_venetian_lantern_glass", "lantern_warm", "bulb"),
        ("v4_venetian_lantern_glass", "v4_lantern_warm", "v4_cad_lantern_amber_glass"),
    ) or _make_pbr_mat(
        "v4_cad_lantern_amber_glass",
        (1.0, 0.76, 0.36),
        metallic=0.0,
        roughness=0.18,
        coat_weight=0.30,
        emit_color=(1.0, 0.68, 0.24),
        emit_strength=4.4,
    )

    m_soil = _pick_existing_mat(
        mats,
        ("v4_cad_organic_soil", "organic_soil"),
        ("v4_cad_organic_soil",),
    ) or _make_organic_botanical_mat(
        "v4_cad_organic_soil",
        [
            (0.24, (0.020, 0.013, 0.008)),
            (0.54, (0.048, 0.031, 0.018)),
            (0.82, (0.088, 0.058, 0.034)),
        ],
        noise_scale_a=10.5,
        noise_scale_b=42.0,
        noise_detail=9.0,
        roughness_base=0.89,
        roughness_span=0.14,
        bump_strength=0.78,
        bump_distance=0.048,
    )

    m_pebble = _pick_existing_mat(
        mats,
        ("v4_cad_river_pebble",),
        ("v4_cad_river_pebble",),
    ) or _make_organic_botanical_mat(
        "v4_cad_river_pebble",
        [
            (0.22, (0.065, 0.072, 0.074)),
            (0.56, (0.125, 0.132, 0.128)),
            (0.84, (0.210, 0.215, 0.200)),
        ],
        noise_scale_a=8.0,
        noise_scale_b=28.0,
        noise_detail=6.0,
        roughness_base=0.34,
        roughness_span=0.18,
        bump_strength=0.30,
        bump_distance=0.018,
        coat_weight=0.28,
        coat_roughness=0.16,
    )

    m_botanical_fern = _pick_existing_mat(
        mats,
        ("v4_cad_botanical_fern", "conservatory_fern_leaf"),
        ("v4_cad_botanical_fern",),
    ) or _make_organic_botanical_mat(
        "v4_cad_botanical_fern",
        [
            (0.22, (0.022, 0.095, 0.020)),
            (0.55, (0.058, 0.195, 0.038)),
            (0.84, (0.125, 0.285, 0.062)),
        ],
        noise_scale_a=7.0,
        noise_scale_b=26.0,
        noise_detail=6.0,
        roughness_base=0.36,
        roughness_span=0.14,
        bump_strength=0.22,
        bump_distance=0.012,
        subsurface_weight=0.24,
        coat_weight=0.16,
        coat_roughness=0.22,
    )

    m_botanical_moss = _pick_existing_mat(
        mats,
        ("v4_cad_botanical_moss", "conservatory_moss"),
        ("v4_cad_botanical_moss",),
    ) or _make_organic_botanical_mat(
        "v4_cad_botanical_moss",
        [
            (0.24, (0.012, 0.048, 0.010)),
            (0.55, (0.036, 0.112, 0.020)),
            (0.84, (0.085, 0.175, 0.032)),
        ],
        noise_scale_a=16.0,
        noise_scale_b=72.0,
        noise_detail=10.0,
        roughness_base=0.88,
        roughness_span=0.10,
        bump_strength=0.92,
        bump_distance=0.045,
        sheen_weight=0.0,
    )

    return {
        "dark": m_dark,
        "trim": m_trim,
        "wheel_alloy": m_wheel_alloy,
        "chrome": m_chrome,
        "rubber": m_rubber,
        "glass": m_glass,
        "brass": m_brass,
        "copper": m_copper,
        "seat": m_seat,
        "crystal": m_crystal,
        "cyan": m_cyan,
        "amber": m_amber,
        "headlight": m_headlight,
        "telemetry": m_telemetry,
        "fluid_cyan": m_fluid_cyan,
        "fluid_amber": m_fluid_amber,
        "gothic_stone": m_gothic_stone,
        "dark_oak": m_dark_oak,
        "verdigris_iron": m_verdigris_iron,
        "antique_brass": m_antique_brass,
        "sun_gold": m_sun_gold,
        "lantern_amber": m_lantern_amber,
        "soil": m_soil,
        "pebble": m_pebble,
        "botanical_fern": m_botanical_fern,
        "botanical_moss": m_botanical_moss,
    }


# ---------------------------------------------------------------------------
# Precision Hard-Surface BMesh CAD Kernel
# ---------------------------------------------------------------------------


def _assign_box_uvs(bm, uv_scale: float = 0.35) -> None:
    uv_layer = bm.loops.layers.uv.verify()
    bm.faces.ensure_lookup_table()
    s = float(uv_scale)
    for f in bm.faces:
        n = f.normal
        ax, ay, az = abs(n.x), abs(n.y), abs(n.z)
        for lp in f.loops:
            co = lp.vert.co
            if az >= ax and az >= ay:
                lp[uv_layer].uv = (co.x * s, co.y * s)
            elif ax >= ay:
                lp[uv_layer].uv = (co.y * s, co.z * s)
            else:
                lp[uv_layer].uv = (co.x * s, co.z * s)


def _mark_sharp_edges_by_angle(bm, angle_deg: float = 38.0) -> None:
    """Split normals cleanly along machined hard creases while keeping curves & bevels silky smooth."""
    thresh = math.radians(float(angle_deg))
    bm.edges.ensure_lookup_table()
    for e in bm.edges:
        if len(e.link_faces) == 2:
            ang = e.calc_face_angle(0.0)
            e.smooth = ang <= thresh
        else:
            e.smooth = False


class _CADPart:
    """Precision hard-surface BMesh accumulator with bevels, lofts, revolves, tubes & sharp-angle normals."""

    def __init__(self, name: str, mat, *, sharp_angle_deg: float = 38.0, preserve_uvs: bool = False):
        import bmesh

        self.name = name
        self.mat = mat
        self.sharp_angle_deg = float(sharp_angle_deg)
        self.preserve_uvs = bool(preserve_uvs)
        self.bm = bmesh.new()

    def box(
        self,
        x0: float,
        x1: float,
        y0: float,
        y1: float,
        z0: float,
        z1: float,
        *,
        bevel: float = 0.0,
        bevel_segs: int = 2,
        xform=None,
    ) -> None:
        import bmesh
        from mathutils import Matrix

        sx, sy, sz = abs(x1 - x0), abs(y1 - y0), abs(z1 - z0)
        if sx < 1e-4 or sy < 1e-4 or sz < 1e-4:
            return
        cx, cy, cz = 0.5 * (x0 + x1), 0.5 * (y0 + y1), 0.5 * (z0 + z1)
        m = Matrix.Translation((cx, cy, cz)) @ Matrix.Diagonal((sx, sy, sz, 1.0))
        if xform is not None:
            m = xform @ m
        ret = bmesh.ops.create_cube(self.bm, size=1.0, matrix=m)
        if bevel > 1e-4:
            verts = set(ret["verts"])
            edges = [e for e in self.bm.edges if e.verts[0] in verts and e.verts[1] in verts]
            bmesh.ops.bevel(
                self.bm,
                geom=edges,
                offset=min(float(bevel), min(sx, sy, sz) * 0.28),
                segments=max(1, int(bevel_segs)),
                affect="EDGES",
                clamp_overlap=True,
            )

    def tapered_block(
        self,
        x0: float,
        x1: float,
        y0: float,
        y1: float,
        z0: float,
        z1: float,
        *,
        top_inset_x: float = 0.02,
        top_inset_y: float = 0.02,
        xform=None,
    ) -> None:
        """Crisp 12-tri chamfered trapezoidal frustum block (ideal for tread lugs & sculpted keycaps)."""
        from mathutils import Vector

        sx, sy = abs(x1 - x0), abs(y1 - y0)
        ix = min(float(top_inset_x), sx * 0.35)
        iy = min(float(top_inset_y), sy * 0.35)
        xa, xb = (x0, x1) if x0 < x1 else (x1, x0)
        ya, yb = (y0, y1) if y0 < y1 else (y1, y0)
        za, zb = (z0, z1) if z0 < z1 else (z1, z0)
        pts = [
            Vector((xa, ya, za)),
            Vector((xb, ya, za)),
            Vector((xb, yb, za)),
            Vector((xa, yb, za)),
            Vector((xa + ix, ya + iy, zb)),
            Vector((xb - ix, ya + iy, zb)),
            Vector((xb - ix, yb - iy, zb)),
            Vector((xa + ix, yb - iy, zb)),
        ]
        if xform is not None:
            pts = [xform @ p for p in pts]
        vs = [self.bm.verts.new(p) for p in pts]
        for face_idx in (
            (0, 3, 2, 1),
            (4, 5, 6, 7),
            (0, 1, 5, 4),
            (1, 2, 6, 5),
            (2, 3, 7, 6),
            (3, 0, 4, 7),
        ):
            try:
                self.bm.faces.new(tuple(vs[i] for i in face_idx))
            except ValueError:
                pass

    def prism_y(
        self,
        profile_xz: list[tuple[float, float]],
        y0: float,
        y1: float,
        *,
        bevel: float = 0.0,
        bevel_segs: int = 1,
        xform=None,
    ) -> None:
        """Extrude a closed 2D (x, z) cross-section along Y from y0 to y1 with optional edge chamfer."""
        import bmesh
        from mathutils import Vector

        n = len(profile_xz)
        if n < 3 or abs(y1 - y0) < 1e-4:
            return
        ya, yb = (y0, y1) if y0 < y1 else (y1, y0)
        r0 = [self.bm.verts.new(Vector((x, ya, z))) for x, z in profile_xz]
        r1 = [self.bm.verts.new(Vector((x, yb, z))) for x, z in profile_xz]
        if xform is not None:
            for v in r0 + r1:
                v.co = xform @ v.co
        created_verts = set(r0 + r1)
        for i in range(n):
            inext = (i + 1) % n
            try:
                self.bm.faces.new((r0[i], r0[inext], r1[inext], r1[i]))
            except ValueError:
                pass
        try:
            self.bm.faces.new(list(reversed(r0)))
            self.bm.faces.new(r1)
        except ValueError:
            pass
        if bevel > 1e-4:
            edges = [e for e in self.bm.edges if e.verts[0] in created_verts and e.verts[1] in created_verts]
            bmesh.ops.bevel(
                self.bm,
                geom=edges,
                offset=float(bevel),
                segments=max(1, int(bevel_segs)),
                affect="EDGES",
                clamp_overlap=True,
            )

    def tapered_block(
        self,
        x0: float,
        x1: float,
        y0: float,
        y1: float,
        z0: float,
        z1: float,
        *,
        top_inset_x: float = 0.02,
        top_inset_y: float = 0.02,
        xform=None,
    ) -> None:
        """Crisp 12-tri chamfered trapezoidal frustum block (ideal for tread lugs & sculpted keycaps)."""
        from mathutils import Vector

        sx, sy = abs(x1 - x0), abs(y1 - y0)
        ix = min(float(top_inset_x), sx * 0.35)
        iy = min(float(top_inset_y), sy * 0.35)
        xa, xb = (x0, x1) if x0 < x1 else (x1, x0)
        ya, yb = (y0, y1) if y0 < y1 else (y1, y0)
        za, zb = (z0, z1) if z0 < z1 else (z1, z0)
        pts = [
            Vector((xa, ya, za)),
            Vector((xb, ya, za)),
            Vector((xb, yb, za)),
            Vector((xa, yb, za)),
            Vector((xa + ix, ya + iy, zb)),
            Vector((xb - ix, ya + iy, zb)),
            Vector((xb - ix, yb - iy, zb)),
            Vector((xa + ix, yb - iy, zb)),
        ]
        if xform is not None:
            pts = [xform @ p for p in pts]
        vs = [self.bm.verts.new(p) for p in pts]
        for face_idx in (
            (0, 3, 2, 1),
            (4, 5, 6, 7),
            (0, 1, 5, 4),
            (1, 2, 6, 5),
            (2, 3, 7, 6),
            (3, 0, 4, 7),
        ):
            try:
                self.bm.faces.new(tuple(vs[i] for i in face_idx))
            except ValueError:
                pass

    def prism_x(
        self,
        profile_yz: list[tuple[float, float]],
        x0: float,
        x1: float,
        *,
        bevel: float = 0.0,
        bevel_segs: int = 1,
        xform=None,
    ) -> None:
        """Extrude a closed 2D (y, z) cross-section along X from x0 to x1 with optional edge chamfer."""
        import bmesh
        from mathutils import Vector

        n = len(profile_yz)
        if n < 3 or abs(x1 - x0) < 1e-4:
            return
        xa, xb = (x0, x1) if x0 < x1 else (x1, x0)
        r0 = [self.bm.verts.new(Vector((xa, y, z))) for y, z in profile_yz]
        r1 = [self.bm.verts.new(Vector((xb, y, z))) for y, z in profile_yz]
        if xform is not None:
            for v in r0 + r1:
                v.co = xform @ v.co
        created_verts = set(r0 + r1)
        for i in range(n):
            inext = (i + 1) % n
            try:
                self.bm.faces.new((r0[i], r1[i], r1[inext], r0[inext]))
            except ValueError:
                pass
        try:
            self.bm.faces.new(r0)
            self.bm.faces.new(list(reversed(r1)))
        except ValueError:
            pass
        if bevel > 1e-4:
            edges = [e for e in self.bm.edges if e.verts[0] in created_verts and e.verts[1] in created_verts]
            bmesh.ops.bevel(
                self.bm,
                geom=edges,
                offset=float(bevel),
                segments=max(1, int(bevel_segs)),
                affect="EDGES",
                clamp_overlap=True,
            )

    def tapered_block(
        self,
        x0: float,
        x1: float,
        y0: float,
        y1: float,
        z0: float,
        z1: float,
        *,
        top_inset_x: float = 0.02,
        top_inset_y: float = 0.02,
        xform=None,
    ) -> None:
        """Crisp 12-tri chamfered trapezoidal frustum block (ideal for tread lugs & sculpted keycaps)."""
        from mathutils import Vector

        sx, sy = abs(x1 - x0), abs(y1 - y0)
        ix = min(float(top_inset_x), sx * 0.35)
        iy = min(float(top_inset_y), sy * 0.35)
        xa, xb = (x0, x1) if x0 < x1 else (x1, x0)
        ya, yb = (y0, y1) if y0 < y1 else (y1, y0)
        za, zb = (z0, z1) if z0 < z1 else (z1, z0)
        pts = [
            Vector((xa, ya, za)),
            Vector((xb, ya, za)),
            Vector((xb, yb, za)),
            Vector((xa, yb, za)),
            Vector((xa + ix, ya + iy, zb)),
            Vector((xb - ix, ya + iy, zb)),
            Vector((xb - ix, yb - iy, zb)),
            Vector((xa + ix, yb - iy, zb)),
        ]
        if xform is not None:
            pts = [xform @ p for p in pts]
        vs = [self.bm.verts.new(p) for p in pts]
        for face_idx in (
            (0, 3, 2, 1),
            (4, 5, 6, 7),
            (0, 1, 5, 4),
            (1, 2, 6, 5),
            (2, 3, 7, 6),
            (3, 0, 4, 7),
        ):
            try:
                self.bm.faces.new(tuple(vs[i] for i in face_idx))
            except ValueError:
                pass

    def loft_rings(self, rings_pts: list[list[tuple[float, float, float]]], *, cap_start: bool = True, cap_end: bool = True) -> None:
        """Loft a closed manifold surface across a sequence of equal-length 3D cross-section rings."""
        if len(rings_pts) < 2:
            return
        n_ring = len(rings_pts[0])
        if n_ring < 3:
            return
        rings = [[self.bm.verts.new(p) for p in rp] for rp in rings_pts]
        for r0, r1 in zip(rings[:-1], rings[1:]):
            for i in range(n_ring):
                inext = (i + 1) % n_ring
                try:
                    self.bm.faces.new((r0[i], r0[inext], r1[inext], r1[i]))
                except ValueError:
                    pass
        if cap_start:
            try:
                self.bm.faces.new(list(reversed(rings[0])))
            except ValueError:
                pass
        if cap_end:
            try:
                self.bm.faces.new(rings[-1])
            except ValueError:
                pass

    def cyl_z(
        self,
        cx: float,
        cy: float,
        z0: float,
        z1: float,
        r1: float,
        r2: float | None = None,
        *,
        segs: int = 16,
        phase_deg: float = 0.0,
        bevel: float = 0.0,
        cap_ends: bool = True,
    ) -> None:
        import bmesh
        from mathutils import Matrix

        h = abs(z1 - z0)
        ra = max(1e-4, float(r1))
        rb = max(1e-4, float(r1 if r2 is None else r2))
        if h < 1e-4:
            return
        m = Matrix.Translation((cx, cy, 0.5 * (z0 + z1))) @ Matrix.Rotation(math.radians(phase_deg), 4, "Z")
        ret = bmesh.ops.create_cone(
            self.bm,
            cap_ends=cap_ends,
            cap_tris=False,
            segments=max(3, int(segs)),
            radius1=ra,
            radius2=rb,
            depth=h,
            matrix=m,
        )
        if bevel > 1e-4 and cap_ends:
            verts = set(ret["verts"])
            edges = [
                e
                for e in self.bm.edges
                if e.verts[0] in verts and e.verts[1] in verts and abs(e.verts[0].co.z - e.verts[1].co.z) < 1e-3
            ]
            if edges:
                bmesh.ops.bevel(
                    self.bm,
                    geom=edges,
                    offset=min(float(bevel), h * 0.25, min(ra, rb) * 0.25),
                    segments=1,
                    affect="EDGES",
                    clamp_overlap=True,
                )

    def lathe_z(
        self,
        cx: float,
        cy: float,
        profile_rz: list[tuple[float, float]],
        *,
        segs: int = 24,
        phase_deg: float = 0.0,
        cap_bottom: bool = True,
        cap_top: bool = True,
        xform=None,
    ) -> None:
        """Revolve (radius, z) profile around vertical axis (cx, cy)."""
        from mathutils import Vector

        if len(profile_rz) < 2:
            return
        ph = math.radians(phase_deg)
        rings = []
        for r, z in profile_rz:
            rr = max(1e-4, float(r))
            ring = []
            for s in range(segs):
                a = ph + 2.0 * math.pi * (s / segs)
                co = Vector((cx + rr * math.cos(a), cy + rr * math.sin(a), float(z)))
                if xform is not None:
                    co = xform @ co
                ring.append(self.bm.verts.new(co))
            rings.append(ring)
        for r0, r1 in zip(rings[:-1], rings[1:]):
            for s in range(segs):
                sn = (s + 1) % segs
                try:
                    self.bm.faces.new((r0[s], r0[sn], r1[sn], r1[s]))
                except ValueError:
                    pass
        if cap_bottom and profile_rz[0][0] > 2e-3:
            try:
                self.bm.faces.new(list(reversed(rings[0])))
            except ValueError:
                pass
        if cap_top and profile_rz[-1][0] > 2e-3:
            try:
                self.bm.faces.new(rings[-1])
            except ValueError:
                pass

    def lathe_axis_x(
        self,
        cy: float,
        cz: float,
        profile_rx: list[tuple[float, float]],
        *,
        segs: int = 24,
        phase_rad: float = -math.pi * 0.5,
        cap_ends: bool = True,
    ) -> None:
        """Revolve (radius, x) profile around an X-parallel axle at (cy, cz).

        Default `phase_rad = -pi/2` places vertex index 0 at exact bottom `(cy, cz - r)`
        so wheel bottoms sit dead-flush at `local Z = 0.0000` with zero polygon-chord error!
        """
        if len(profile_rx) < 2:
            return
        rings = []
        for r, x in profile_rx:
            rr = max(1e-4, float(r))
            ring = []
            for s in range(segs):
                a = phase_rad + 2.0 * math.pi * (s / segs)
                ring.append(self.bm.verts.new((float(x), cy + rr * math.cos(a), cz + rr * math.sin(a))))
            rings.append(ring)
        for r0, r1 in zip(rings[:-1], rings[1:]):
            for s in range(segs):
                sn = (s + 1) % segs
                try:
                    self.bm.faces.new((r0[s], r1[s], r1[sn], r0[sn]))
                except ValueError:
                    pass
        if cap_ends:
            if profile_rx[0][0] > 2e-3:
                try:
                    self.bm.faces.new(rings[0])
                except ValueError:
                    pass
            if profile_rx[-1][0] > 2e-3:
                try:
                    self.bm.faces.new(list(reversed(rings[-1])))
                except ValueError:
                    pass

    def lathe_axis_y(
        self,
        cx: float,
        cz: float,
        profile_ry: list[tuple[float, float]],
        *,
        segs: int = 18,
        cap_ends: bool = True,
    ) -> None:
        """Revolve (radius, y) profile around a Y-parallel axis at (cx, cz)."""
        if len(profile_ry) < 2:
            return
        rings = []
        for r, y in profile_ry:
            rr = max(1e-4, float(r))
            ring = []
            for s in range(segs):
                a = 2.0 * math.pi * (s / segs)
                ring.append(self.bm.verts.new((cx + rr * math.cos(a), float(y), cz + rr * math.sin(a))))
            rings.append(ring)
        for r0, r1 in zip(rings[:-1], rings[1:]):
            for s in range(segs):
                sn = (s + 1) % segs
                try:
                    self.bm.faces.new((r0[s], r0[sn], r1[sn], r1[s]))
                except ValueError:
                    pass
        if cap_ends:
            if profile_ry[0][0] > 2e-3:
                try:
                    self.bm.faces.new(list(reversed(rings[0])))
                except ValueError:
                    pass
            if profile_ry[-1][0] > 2e-3:
                try:
                    self.bm.faces.new(rings[-1])
                except ValueError:
                    pass

    def hollow_cyl_z(
        self,
        cx: float,
        cy: float,
        z0: float,
        z1: float,
        r_inner: float,
        r_outer: float,
        *,
        segs: int = 32,
    ) -> None:
        """Build a watertight thick-walled cylindrical shell (e.g. armored glass tube or ring)."""
        if abs(z1 - z0) < 1e-4 or r_outer <= r_inner + 1e-4:
            return
        za, zb = (z0, z1) if z0 < z1 else (z1, z0)
        ob, ot, ib, it = [], [], [], []
        for s in range(segs):
            a = 2.0 * math.pi * (s / segs)
            ca, sa = math.cos(a), math.sin(a)
            ob.append(self.bm.verts.new((cx + r_outer * ca, cy + r_outer * sa, za)))
            ot.append(self.bm.verts.new((cx + r_outer * ca, cy + r_outer * sa, zb)))
            ib.append(self.bm.verts.new((cx + r_inner * ca, cy + r_inner * sa, za)))
            it.append(self.bm.verts.new((cx + r_inner * ca, cy + r_inner * sa, zb)))
        for s in range(segs):
            sn = (s + 1) % segs
            try:
                self.bm.faces.new((ob[s], ob[sn], ot[sn], ot[s]))
                self.bm.faces.new((ib[sn], ib[s], it[s], it[sn]))
                self.bm.faces.new((ot[s], ot[sn], it[sn], it[s]))
                self.bm.faces.new((ib[s], ib[sn], ob[sn], ob[s]))
            except ValueError:
                pass

    def torus(
        self,
        center: tuple[float, float, float],
        r_major: float,
        r_minor: float,
        *,
        major_segs: int = 32,
        minor_segs: int = 10,
        rot_euler_deg: tuple[float, float, float] = (0.0, 0.0, 0.0),
        profile_aspect_z: float = 1.0,
    ) -> None:
        """Build a smooth machined torus / gimbal ring with optional rectangular-chamfered aspect."""
        from mathutils import Euler, Matrix, Vector

        c = Vector(center)
        rot = Euler(tuple(math.radians(a) for a in rot_euler_deg), "XYZ").to_matrix().to_4x4()
        xf = Matrix.Translation(c) @ rot
        rings = []
        for i in range(major_segs):
            theta = 2.0 * math.pi * (i / major_segs)
            ct, st = math.cos(theta), math.sin(theta)
            ring = []
            for j in range(minor_segs):
                phi = 2.0 * math.pi * (j / minor_segs)
                rr = r_major + r_minor * math.cos(phi)
                zz = r_minor * profile_aspect_z * math.sin(phi)
                ring.append(self.bm.verts.new(xf @ Vector((rr * ct, rr * st, zz))))
            rings.append(ring)
        for i in range(major_segs):
            inext = (i + 1) % major_segs
            r0, r1 = rings[i], rings[inext]
            for j in range(minor_segs):
                jnext = (j + 1) % minor_segs
                try:
                    self.bm.faces.new((r0[j], r1[j], r1[jnext], r0[jnext]))
                except ValueError:
                    pass

    def tube(
        self,
        pts: list[tuple[float, float, float]],
        r: float | list[float],
        *,
        segs: int = 10,
        cap_ends: bool = True,
        closed: bool = False,
    ) -> None:
        """Extrude a smooth cylindrical tube along a 3D polyline using parallel-transport frames."""
        from mathutils import Vector

        if len(pts) < 2:
            return
        vecs = [Vector(p) for p in pts]
        rads = [float(r)] * len(vecs) if isinstance(r, (int, float)) else [float(x) for x in r]
        if len(rads) != len(vecs):
            return
        rings = []
        prev_u = None
        n_pts = len(vecs)
        for idx, (p, rad) in enumerate(zip(vecs, rads)):
            rr = max(1e-4, rad)
            if closed:
                t = vecs[(idx + 1) % n_pts] - vecs[(idx - 1) % n_pts]
            elif idx == 0:
                t = vecs[1] - vecs[0]
            elif idx == n_pts - 1:
                t = vecs[-1] - vecs[-2]
            else:
                t = vecs[idx + 1] - vecs[idx - 1]
            if t.length < 1e-6:
                t = Vector((0.0, 0.0, 1.0))
            else:
                t.normalize()
            if prev_u is None:
                up = Vector((0.0, 0.0, 1.0)) if abs(t.z) < 0.92 else Vector((1.0, 0.0, 0.0))
                u = t.cross(up).normalized()
            else:
                u = prev_u - t * prev_u.dot(t)
                if u.length < 1e-4:
                    up = Vector((0.0, 0.0, 1.0)) if abs(t.z) < 0.92 else Vector((1.0, 0.0, 0.0))
                    u = t.cross(up)
                u.normalize()
            v = t.cross(u).normalized()
            prev_u = u
            ring = []
            for s in range(segs):
                a = 2.0 * math.pi * (s / segs)
                ring.append(self.bm.verts.new(p + (u * math.cos(a) + v * math.sin(a)) * rr))
            rings.append(ring)
        pairs = list(zip(rings[:-1], rings[1:]))
        if closed:
            pairs.append((rings[-1], rings[0]))
        for r0, r1 in pairs:
            for s in range(segs):
                sn = (s + 1) % segs
                try:
                    self.bm.faces.new((r0[s], r0[sn], r1[sn], r1[s]))
                except ValueError:
                    pass
        if cap_ends and not closed:
            try:
                self.bm.faces.new(list(reversed(rings[0])))
                self.bm.faces.new(rings[-1])
            except ValueError:
                pass

    def strut(
        self,
        p0: tuple[float, float, float],
        p1: tuple[float, float, float],
        r0: float,
        r1: float | None = None,
        *,
        segs: int = 10,
    ) -> None:
        self.tube([p0, p1], [float(r0), float(r0 if r1 is None else r1)], segs=segs, cap_ends=True)

    def coil_spring(
        self,
        p0: tuple[float, float, float],
        p1: tuple[float, float, float],
        coil_r: float,
        wire_r: float,
        *,
        turns: float = 5.5,
        steps_per_turn: int = 8,
        wire_segs: int = 6,
    ) -> None:
        """Build a realistic helical coil-over suspension spring wrapping axis p0 -> p1."""
        from mathutils import Vector

        v0, v1 = Vector(p0), Vector(p1)
        axis = v1 - v0
        length = axis.length
        if length < 1e-4:
            return
        t = axis.normalized()
        up = Vector((0.0, 0.0, 1.0)) if abs(t.z) < 0.92 else Vector((1.0, 0.0, 0.0))
        u = t.cross(up).normalized()
        v = t.cross(u).normalized()
        n_steps = max(12, int(round(turns * steps_per_turn)))
        pts = []
        for i in range(n_steps + 1):
            frac = i / n_steps
            ang = 2.0 * math.pi * turns * frac
            p = v0 + axis * frac + (u * math.cos(ang) + v * math.sin(ang)) * coil_r
            pts.append((p.x, p.y, p.z))
        self.tube(pts, wire_r, segs=wire_segs, cap_ends=True)

    def sphere(self, center: tuple[float, float, float], r: float, *, u_segs: int = 12, v_segs: int = 8) -> None:
        import bmesh
        from mathutils import Matrix

        bmesh.ops.create_uvsphere(
            self.bm,
            u_segments=u_segs,
            v_segments=v_segs,
            radius=float(r),
            matrix=Matrix.Translation(center),
        )

    def hex_bolt(
        self,
        center: tuple[float, float, float],
        r: float,
        h: float,
        *,
        normal_axis: str = "Z",
    ) -> None:
        """Machined 6-sided hex bolt head with thin circular washer collar."""
        import bmesh
        from mathutils import Matrix

        c = center
        if normal_axis == "Z":
            rot = Matrix.Identity(4)
        elif normal_axis == "-Y":
            rot = Matrix.Rotation(math.radians(90.0), 4, "X")
        elif normal_axis == "Y":
            rot = Matrix.Rotation(math.radians(-90.0), 4, "X")
        elif normal_axis == "X":
            rot = Matrix.Rotation(math.radians(90.0), 4, "Y")
        else:
            rot = Matrix.Rotation(math.radians(-90.0), 4, "Y")
        m_wash = Matrix.Translation(c) @ rot @ Matrix.Translation((0.0, 0.0, h * 0.16))
        m_head = Matrix.Translation(c) @ rot @ Matrix.Translation((0.0, 0.0, h * 0.62))
        bmesh.ops.create_cone(
            self.bm, cap_ends=True, cap_tris=False, segments=10, radius1=r * 1.28, radius2=r * 1.24, depth=h * 0.32, matrix=m_wash
        )
        bmesh.ops.create_cone(
            self.bm, cap_ends=True, cap_tris=False, segments=6, radius1=r, radius2=r * 0.94, depth=h * 0.72, matrix=m_head
        )

    def min_local_z(self) -> float | None:
        if len(self.bm.verts) == 0:
            return None
        return min(float(v.co.z) for v in self.bm.verts)

    def shift_local_z(self, dz: float) -> None:
        if abs(dz) < 1e-8:
            return
        for v in self.bm.verts:
            v.co.z += dz

    def finalize(
        self,
        collection,
        location: tuple[float, float, float],
        yaw_deg: float,
        scale: float,
    ):
        import bmesh
        import bpy

        if len(self.bm.faces) == 0:
            self.bm.free()
            return None
        if not self.preserve_uvs:
            bmesh.ops.recalc_face_normals(self.bm, faces=self.bm.faces)
            _assign_box_uvs(self.bm)
        _mark_sharp_edges_by_angle(self.bm, self.sharp_angle_deg)
        me = bpy.data.meshes.new(self.name)
        self.bm.to_mesh(me)
        self.bm.free()
        if len(me.polygons) > 0:
            me.polygons.foreach_set("use_smooth", [True] * len(me.polygons))
        me.update()
        if self.mat is not None:
            me.materials.append(self.mat)
        obj = bpy.data.objects.new(self.name, me)
        obj.location = (float(location[0]), float(location[1]), float(location[2]))
        obj.rotation_euler = (0.0, 0.0, math.radians(float(yaw_deg)))
        s = float(scale)
        obj.scale = (s, s, s)
        collection.objects.link(obj)
        return obj


def _finalize_cad_assembly(
    parts: list[_CADPart],
    collection,
    location: tuple[float, float, float],
    yaw_deg: float,
    scale: float,
) -> list:
    """Zero-drift ground-seat all assembly parts at exact local Z=0.0, finalize meshes, and update view layer."""
    import bpy

    z_mins = [z for p in parts if (z := p.min_local_z()) is not None]
    if z_mins:
        global_min_z = min(z_mins)
        if abs(global_min_z) > 1e-6:
            for p in parts:
                p.shift_local_z(-global_min_z)

    objs = []
    for p in parts:
        ob = p.finalize(collection, location=location, yaw_deg=yaw_deg, scale=scale)
        if ob is not None:
            objs.append(ob)

    if bpy.context is not None and getattr(bpy.context, "view_layer", None) is not None:
        bpy.context.view_layer.update()
    return objs


# ---------------------------------------------------------------------------
# 1. Precision CAD 6x6 Armored Exo-Rover (`exo_rover_6x6`)
# ---------------------------------------------------------------------------


def build_cad_exo_rover(
    name: str,
    location: tuple[float, float, float],
    yaw_deg: float,
    mats: dict[str, Any],
    collection,
    scale: float = 1.0,
) -> list:
    """Build a precision hard-surface 6x6 dark-titanium planetary Exo-Rover (~11.5 x 6.4 x 5.8, <= 17,500 tris).

    Local coordinate convention:
      +Y = Forward (bull-bar, LED headlights, sloped glass cockpit canopy)
      -Y = Rear (modular cargo flatbed with 3 strapped horizontal O2 cylinders)
      +Z = Up, with all 6 deep-treaded off-road tire bottoms seated dead-flush at local Z = 0.000.
    """
    from mathutils import Euler, Matrix, Vector

    M = _resolve_cad_materials(mats)

    g_hull = _CADPart(f"{name}_HullArmor", M["dark"], sharp_angle_deg=36.0)
    g_trim = _CADPart(f"{name}_BrushedAlloy", M["trim"], sharp_angle_deg=38.0)
    g_rims = _CADPart(f"{name}_WheelRims", M["wheel_alloy"], sharp_angle_deg=38.0)
    g_tires = _CADPart(f"{name}_OffroadTires", M["rubber"], sharp_angle_deg=44.0)
    g_chrome = _CADPart(f"{name}_HydraulicHardware", M["chrome"], sharp_angle_deg=40.0)
    g_glass = _CADPart(f"{name}_CanopyGlass", M["glass"], sharp_angle_deg=32.0)
    g_seats = _CADPart(f"{name}_CockpitInterior", M["seat"], sharp_angle_deg=45.0)
    g_cyan = _CADPart(f"{name}_TelemetryGlow", M["cyan"], sharp_angle_deg=40.0)
    g_amber = _CADPart(f"{name}_AmberSignals", M["amber"], sharp_angle_deg=40.0)
    g_lights = _CADPart(f"{name}_LEDHeadlights", M["headlight"], sharp_angle_deg=45.0)

    # ------------------------------------------------------------------
    # A. 6 Deep-Treaded Off-Road Wheels & Articulated Double-Wishbone Suspension
    # ------------------------------------------------------------------
    axles_y = (3.55, -0.15, -3.45)
    x_wheel = 2.68  # outer face = 2.68 + 0.50 = 3.18 -> total width ~6.36 (target ~6.4)
    r_tire = 1.22
    r_outer = 1.28  # tread lug crest radius
    z_axle = r_outer  # exact Z=1.28 so bottom lug sits dead-flush at local Z = 0.000!
    half_w = 0.50

    for y_ax in axles_y:
        # Differential gear housing between left & right half-shafts
        g_hull.lathe_axis_x(
            y_ax,
            z_axle,
            [
                (0.28, -1.48),
                (0.36, -1.32),
                (0.36, 1.32),
                (0.28, 1.48),
            ],
            segs=12,
            cap_ends=True,
        )
        for sgn in (-1.0, 1.0):
            xc = sgn * x_wheel
            x_in = xc - sgn * half_w
            x_out = xc + sgn * half_w

            # 1) Smooth 24-segment profiled thick off-road rubber tire carcass (rounded shoulders & deep bead)
            if sgn > 0:
                tire_prof = [
                    (0.70, x_in + 0.04),
                    (0.92, x_in),
                    (1.18, x_in + 0.08),
                    (1.225, xc),
                    (1.18, x_out - 0.08),
                    (0.92, x_out),
                    (0.70, x_out - 0.04),
                ]
            else:
                tire_prof = [
                    (0.70, x_out + 0.04),
                    (0.92, x_out),
                    (1.18, x_out + 0.08),
                    (1.225, xc),
                    (1.18, x_in - 0.08),
                    (0.92, x_in),
                    (0.70, x_in - 0.04),
                ]
            g_tires.lathe_axis_x(y_ax, z_axle, tire_prof, segs=24, phase_rad=-math.pi * 0.5, cap_ends=False)

            # 2) 12 Sculpted Radial Off-Road Tread Lugs (including exact bottom at -pi/2 so min_z == 0.000!)
            n_lugs = 12
            for il in range(n_lugs):
                ang = -math.pi * 0.5 + 2.0 * math.pi * (il / n_lugs)
                ca, sa = math.cos(ang), math.sin(ang)
                skew = 0.05 if (il % 2 == 0) else -0.05
                ly = y_ax + (r_tire + 0.025) * ca
                lz = z_axle + (r_tire + 0.025) * sa
                rot_x = Matrix.Rotation(ang - math.pi * 0.5, 4, "X")
                xf_lug = Matrix.Translation((xc + skew * 0.35, ly, lz)) @ rot_x
                # Outer lug face sits at local +0.035 -> radial distance = (r_tire + 0.025) + 0.035 = 1.280 exact!
                g_tires.tapered_block(
                    -0.38,
                    0.38,
                    -0.145,
                    0.145,
                    -0.045,
                    0.035,
                    top_inset_x=0.05,
                    top_inset_y=0.04,
                    xform=xf_lug,
                )

            # 3) Recessed 6-Spoke Bolted Brushed-Alloy Wheel Rim + Beadlock Ring + Center Hubcap
            x_lip = x_out - sgn * 0.05
            x_dish = x_out - sgn * 0.24
            x_back = x_in + sgn * 0.08
            if sgn > 0:
                rim_prof = [
                    (0.72, x_back),
                    (0.73, x_lip),
                    (0.60, x_lip),
                    (0.56, x_dish),
                    (0.24, x_dish),
                    (0.22, x_lip + 0.02),
                ]
            else:
                rim_prof = [
                    (0.22, x_lip - 0.02),
                    (0.24, x_dish),
                    (0.56, x_dish),
                    (0.60, x_lip),
                    (0.73, x_lip),
                    (0.72, x_back),
                ]
            g_rims.lathe_axis_x(y_ax, z_axle, rim_prof, segs=16, phase_rad=-math.pi * 0.5, cap_ends=True)

            # 6 Tapered Alloy Wheel Spokes & Recessed Lug Bolts
            for sp in range(6):
                sa_rad = 2.0 * math.pi * (sp / 6.0)
                p_hub = (x_dish + sgn * 0.05, y_ax + 0.22 * math.cos(sa_rad), z_axle + 0.22 * math.sin(sa_rad))
                p_rim = (x_lip - sgn * 0.06, y_ax + 0.62 * math.cos(sa_rad), z_axle + 0.62 * math.sin(sa_rad))
                g_rims.strut(p_hub, p_rim, 0.075, 0.052, segs=6)
                bx = x_lip - sgn * 0.01
                by = y_ax + 0.30 * math.cos(sa_rad + math.pi / 6.0)
                bz = z_axle + 0.30 * math.sin(sa_rad + math.pi / 6.0)
                g_chrome.strut((bx - sgn * 0.07, by, bz), (bx + sgn * 0.02, by, bz), 0.026, 0.022, segs=5)

            # 4) Articulated Double-Wishbone Suspension A-Arms + Wheel Knuckle + CV Axle + Hydraulic Coil-Over Shock
            x_chassis_lo = sgn * 1.46
            x_chassis_hi = sgn * 1.48
            x_knuckle = sgn * 2.10

            # Wheel upright / steering knuckle housing bridging into wheel barrel
            g_hull.box(
                min(x_knuckle - 0.08, x_knuckle + 0.08),
                max(x_knuckle - 0.08, x_knuckle + 0.08),
                y_ax - 0.20,
                y_ax + 0.20,
                z_axle - 0.32,
                z_axle + 0.32,
                bevel=0.04,
                bevel_segs=1,
            )
            # CV Half-shaft connecting differential to wheel hub
            g_chrome.strut((sgn * 1.42, y_ax, z_axle), (xc - sgn * 0.20, y_ax, z_axle), 0.075, 0.075, segs=8)

            # Lower V-Wishbone Steel A-Arm (2 splayed tubular arms + ball-joint knuckle boss)
            p_lo_ball = (x_knuckle, y_ax, z_axle - 0.26)
            g_trim.strut((x_chassis_lo, y_ax - 0.46, z_axle - 0.16), p_lo_ball, 0.058, 0.052, segs=6)
            g_trim.strut((x_chassis_lo, y_ax + 0.46, z_axle - 0.16), p_lo_ball, 0.058, 0.052, segs=6)
            g_trim.strut((x_chassis_lo + sgn * 0.24, y_ax - 0.24, z_axle - 0.20), (x_chassis_lo + sgn * 0.24, y_ax + 0.24, z_axle - 0.20), 0.042, 0.042, segs=6)

            # Upper V-Wishbone Steel A-Arm
            p_hi_ball = (x_knuckle - sgn * 0.02, y_ax, z_axle + 0.28)
            g_trim.strut((x_chassis_hi, y_ax - 0.40, z_axle + 0.34), p_hi_ball, 0.050, 0.046, segs=6)
            g_trim.strut((x_chassis_hi, y_ax + 0.40, z_axle + 0.34), p_hi_ball, 0.050, 0.046, segs=6)

            # Hydraulic Coil-Over Shock Absorber (chassis upper tower -> lower wishbone clevis)
            p_sh_top = (sgn * 1.56, y_ax, 2.34)
            p_sh_mid = (sgn * 1.78, y_ax, 1.66)
            p_sh_bot = (sgn * 1.96, y_ax, z_axle - 0.20)
            g_trim.strut(p_sh_top, p_sh_mid, 0.082, 0.078, segs=8)  # anodized shock reservoir cylinder
            g_chrome.strut(p_sh_mid, p_sh_bot, 0.040, 0.040, segs=8)  # mirror chrome hydraulic piston rod
            g_chrome.coil_spring(
                (sgn * 1.62, y_ax, 2.18),
                (sgn * 1.90, y_ax, 1.32),
                coil_r=0.115,
                wire_r=0.024,
                turns=4.0,
                steps_per_turn=5,
                wire_segs=5,
            )

    # ------------------------------------------------------------------
    # B. Armored Faceted Chassis Tub, Skid Plate, Side Armor & Raised Trapezoidal Wheel-Arch Fenders
    # ------------------------------------------------------------------
    # 1) Lower Chassis Subframe & Armored Belly Skid Plate (strictly |X| <= 1.50 between suspension bays!)
    skid_prof_yz = [
        (-5.05, 1.88),
        (-4.15, 1.12),
        (4.18, 1.12),
        (5.16, 1.90),
        (5.06, 2.18),
        (-4.95, 2.18),
    ]
    g_hull.prism_x(skid_prof_yz, -1.48, 1.48, bevel=0.08, bevel_segs=1)
    # Brushed-alloy front & rear belly bash skid plates bolted underneath approach/departure slopes
    g_trim.prism_x(
        [(4.18, 1.07), (5.14, 1.84), (5.05, 1.94), (4.12, 1.19)],
        -1.22,
        1.22,
        bevel=0.025,
        bevel_segs=1,
    )
    g_trim.prism_x(
        [(-5.02, 1.82), (-4.12, 1.07), (-4.06, 1.19), (-4.94, 1.92)],
        -1.22,
        1.22,
        bevel=0.025,
        bevel_segs=1,
    )

    # 2) Upper Faceted Armored Hull Tub (widening cleanly above wheels at Z = 2.05..2.92, with open cockpit bay!)
    # Nose section forward of cockpit (Y = +3.55 .. +5.15)
    nose_rings = [
        [(-1.76, 3.55, 2.02), (1.76, 3.55, 2.02), (1.94, 3.55, 2.48), (1.72, 3.55, 2.94), (-1.72, 3.55, 2.94), (-1.94, 3.55, 2.48)],
        [(-1.66, 4.65, 2.04), (1.66, 4.65, 2.04), (1.82, 4.65, 2.46), (1.58, 4.65, 2.86), (-1.58, 4.65, 2.86), (-1.82, 4.65, 2.46)],
        [(-1.46, 5.18, 1.98), (1.46, 5.18, 1.98), (1.58, 5.18, 2.38), (1.36, 5.18, 2.66), (-1.36, 5.18, 2.66), (-1.58, 5.18, 2.38)],
    ]
    g_hull.loft_rings(nose_rings, cap_start=True, cap_end=True)

    # Cockpit lower floor & armored side sills (Y = +0.10 .. +3.65) — OPEN interior bay so seats & dash are visible!
    g_hull.box(-1.78, 1.78, 0.08, 3.65, 2.02, 2.46, bevel=0.05, bevel_segs=1)  # armored cabin floor
    for sgn in (-1.0, 1.0):
        # Angled faceted side door armor sills flanking the cockpit
        xa = sgn * 1.56
        xb = sgn * 1.94
        xc = sgn * 1.72
        prof_sill = [(xa, 2.42), (xb, 2.48), (xc, 2.96), (xa, 2.96)] if sgn > 0 else [(xa, 2.96), (xc, 2.96), (xb, 2.48), (xa, 2.42)]
        g_hull.prism_y(prof_sill, 0.08, 3.62, bevel=0.035, bevel_segs=1)
        # Brushed-alloy side beltline trim rail flush with straight hull sides (no nose/tail poke-out!)
        g_trim.box(
            min(sgn * 1.70, sgn * 1.94),
            max(sgn * 1.70, sgn * 1.94),
            -4.55,
            3.62,
            2.62,
            2.76,
            bevel=0.03,
            bevel_segs=1,
        )

    # Rear armored bulkhead & modular cargo hull deck (Y = -5.12 .. +0.14)
    rear_rings = [
        [(-1.78, 0.14, 2.02), (1.78, 0.14, 2.02), (1.96, 0.14, 2.48), (1.76, 0.14, 2.90), (-1.76, 0.14, 2.90), (-1.96, 0.14, 2.48)],
        [(-1.76, -4.60, 2.02), (1.76, -4.60, 2.02), (1.94, -4.60, 2.48), (1.74, -4.60, 2.86), (-1.74, -4.60, 2.86), (-1.94, -4.60, 2.48)],
        [(-1.54, -5.12, 1.96), (1.54, -5.12, 1.96), (1.70, -5.12, 2.44), (1.52, -5.12, 2.78), (-1.52, -5.12, 2.78), (-1.70, -5.12, 2.44)],
    ]
    g_hull.loft_rings(rear_rings, cap_start=True, cap_end=True)

    # Solid armored rear cabin bulkhead wall separating cockpit from cargo bay (Y = -0.10 .. +0.18, Z = 2.46 .. 4.66)
    g_hull.prism_y(
        [(-1.68, 2.88), (1.68, 2.88), (1.30, 4.66), (-1.30, 4.66)],
        -0.12,
        0.16,
        bevel=0.04,
        bevel_segs=1,
    )

    # 3) Sculpted Raised Trapezoidal Wheel-Arch Fenders (ZERO tire clipping: arch underside Z=2.76 vs tire top Z=2.56!)
    # Front trapezoidal wheel-arch flare (over front axle Y = +3.55)
    f_arch_yz = [
        (2.04, 2.38),
        (2.58, 2.96),
        (4.52, 2.96),
        (5.02, 2.42),
        (4.84, 2.34),
        (4.42, 2.76),
        (2.68, 2.76),
        (2.20, 2.28),
    ]
    # Rear tandem trapezoidal wheel-arch flare (over mid Y=-0.15 & rear Y=-3.45 axles)
    r_arch_yz = [
        (-4.92, 2.40),
        (-4.42, 2.96),
        (0.84, 2.96),
        (1.34, 2.38),
        (1.18, 2.28),
        (0.74, 2.76),
        (-4.32, 2.76),
        (-4.76, 2.32),
    ]
    for sgn in (-1.0, 1.0):
        xa, xb = (1.84, 3.12) if sgn > 0 else (-3.12, -1.84)
        g_hull.prism_x(f_arch_yz, xa, xb, bevel=0.045, bevel_segs=1)
        g_hull.prism_x(r_arch_yz, xa, xb, bevel=0.045, bevel_segs=1)

        # Brushed-alloy fender edge trim rails crowning each trapezoidal arch
        xta, xtb = (2.94, 3.16) if sgn > 0 else (-3.16, -2.94)
        g_trim.prism_x(
            [(2.56, 2.95), (4.54, 2.95), (4.50, 3.04), (2.60, 3.04)],
            xta,
            xtb,
            bevel=0.018,
            bevel_segs=1,
        )
        g_trim.prism_x(
            [(-4.44, 2.95), (0.86, 2.95), (0.82, 3.04), (-4.40, 3.04)],
            xta,
            xtb,
            bevel=0.018,
            bevel_segs=1,
        )

        # Side armored equipment locker & intake louvers filling gap between front and mid fenders (Y = +1.36 .. +2.04)
        g_hull.box(
            min(sgn * 1.72, sgn * 2.18),
            max(sgn * 1.72, sgn * 2.18),
            1.36,
            2.04,
            1.78,
            2.68,
            bevel=0.04,
            bevel_segs=1,
        )
        for lv in range(3):
            zl = 1.94 + lv * 0.22
            g_trim.box(
                min(sgn * 2.14, sgn * 2.24),
                max(sgn * 2.14, sgn * 2.24),
                1.46,
                1.94,
                zl,
                zl + 0.08,
                bevel=0.015,
                bevel_segs=1,
            )

    # 4) Front & Rear Bolted Recovery Tow Hooks (shackle mounts + curved D-rings + hex bolts)
    for y_end, y_dir in ((5.18, 1.0), (-5.26, -1.0)):
        for sx in (-0.98, 0.98):
            g_trim.box(sx - 0.16, sx + 0.16, y_end - 0.08, y_end + 0.08, 1.88, 2.22, bevel=0.025, bevel_segs=1)
            g_trim.torus(
                (sx, y_end + y_dir * 0.20, 2.02),
                r_major=0.14,
                r_minor=0.042,
                major_segs=10,
                minor_segs=6,
                rot_euler_deg=(90.0, 0.0, 0.0),
            )
            g_chrome.hex_bolt((sx - 0.09, y_end + y_dir * 0.08, 2.14), 0.032, 0.04, normal_axis=("Y" if y_dir > 0 else "-Y"))
            g_chrome.hex_bolt((sx + 0.09, y_end + y_dir * 0.08, 2.14), 0.032, 0.04, normal_axis=("Y" if y_dir > 0 else "-Y"))

    # ------------------------------------------------------------------
    # C. Sloped Glass Cockpit Canopy & Visible Lit Interior Driver Cab
    # ------------------------------------------------------------------
    # 1) Sculpted Interior Driver Cab (dual contoured seats, glowing cyan dashboard, steering yoke, center console)
    for sx in (-0.64, 0.64):
        # Seat rail pedestal
        g_trim.box(sx - 0.34, sx + 0.34, 0.92, 1.84, 2.46, 2.66, bevel=0.025, bevel_segs=1)
        # Contoured bucket seat cushion + raised side thigh bolsters
        g_seats.box(sx - 0.42, sx + 0.42, 0.94, 1.92, 2.64, 2.86, bevel=0.06, bevel_segs=2)
        for bs in (-1.0, 1.0):
            g_seats.box(
                sx + bs * 0.36 - 0.09,
                sx + bs * 0.36 + 0.09,
                0.96,
                1.84,
                2.80,
                3.02,
                bevel=0.045,
                bevel_segs=2,
            )
        # Reclined ergonomic backrest shell + headrest
        xf_back = Matrix.Translation((sx, 0.96, 3.42)) @ Matrix.Rotation(math.radians(-16.0), 4, "X")
        g_seats.box(-0.40, 0.40, -0.11, 0.11, -0.58, 0.56, bevel=0.065, bevel_segs=2, xform=xf_back)
        xf_head = Matrix.Translation((sx, 0.78, 4.10)) @ Matrix.Rotation(math.radians(-10.0), 4, "X")
        g_seats.box(-0.24, 0.24, -0.09, 0.09, -0.18, 0.20, bevel=0.055, bevel_segs=2, xform=xf_head)

    # Center console tunnel & throttle lever
    g_hull.box(-0.20, 0.20, 0.78, 2.75, 2.46, 3.06, bevel=0.04, bevel_segs=1)
    g_chrome.strut((0.0, 1.82, 3.04), (0.0, 2.04, 3.30), 0.032, 0.026, segs=8)
    g_trim.box(-0.10, 0.10, 1.98, 2.12, 3.26, 3.36, bevel=0.02, bevel_segs=1)
    g_cyan.box(-0.12, 0.12, 1.24, 1.66, 3.05, 3.09, bevel=0.008, bevel_segs=1)

    # Angled Illuminated Telemetry Dashboard (sloped toward seats, clearly visible through sloped front glass!)
    g_hull.prism_x(
        [(2.46, 2.86), (3.58, 2.86), (3.62, 3.32), (2.78, 3.54), (2.42, 3.32)],
        -1.52,
        1.52,
        bevel=0.045,
        bevel_segs=1,
    )
    # 3 Illuminated Glowing Cyan Dashboard Telemetry Screens (driver, center nav, co-pilot) + HUD brow glow strip
    for sc_x, sc_w in ((-0.88, 0.66), (0.0, 0.72), (0.88, 0.66)):
        xf_sc = Matrix.Translation((sc_x, 2.66, 3.32)) @ Matrix.Rotation(math.radians(34.0), 4, "X")
        g_cyan.box(-sc_w * 0.5, sc_w * 0.5, -0.03, 0.03, -0.18, 0.18, bevel=0.015, bevel_segs=1, xform=xf_sc)
    # Forward-visible glowing cyan HUD holo-strip along upper instrument binnacle
    g_cyan.box(-1.26, 1.26, 2.84, 3.06, 3.48, 3.56, bevel=0.015, bevel_segs=1)
    # Subtle glowing amber master-caution strip across upper dashboard hood
    g_amber.box(-0.42, 0.42, 2.74, 2.82, 3.51, 3.56, bevel=0.01, bevel_segs=1)

    # Aerospace Twin-Grip Steering Yoke (driver side X = -0.64)
    g_chrome.strut((-0.64, 2.68, 3.16), (-0.64, 2.26, 3.34), 0.055, 0.048, segs=10)
    g_trim.box(-0.92, -0.36, 2.20, 2.30, 3.29, 3.39, bevel=0.025, bevel_segs=1)
    for ys in (-0.90, -0.38):
        g_seats.strut((ys, 2.24, 3.22), (ys, 2.20, 3.52), 0.042, 0.036, segs=8)

    # 2) Smooth Beveled Aerospace Canopy Frame (A-pillars, B-pillars, C-pillars, Roof Cap & Mullion)
    # Armored sloped roof cap (Y = +0.05 .. +2.64, Z = 4.54 .. 4.72)
    g_hull.prism_y(
        [(-1.32, 4.54), (1.32, 4.54), (1.18, 4.72), (-1.18, 4.72)],
        0.04,
        2.64,
        bevel=0.04,
        bevel_segs=1,
    )
    # A-pillars, B-pillars, C-pillars & central windshield spine
    for sgn in (-1.0, 1.0):
        # Swept front A-pillar
        g_hull.strut((sgn * 1.66, 3.88, 2.90), (sgn * 1.28, 2.60, 4.62), 0.105, 0.095, segs=8)
        # Side roof cant-rail
        g_hull.strut((sgn * 1.28, 2.60, 4.62), (sgn * 1.28, 0.08, 4.62), 0.095, 0.095, segs=8)
        # Mid B-pillar
        g_hull.strut((sgn * 1.68, 1.48, 2.90), (sgn * 1.28, 1.44, 4.62), 0.085, 0.080, segs=8)
        # Rear C-pillar bracing into rear bulkhead
        g_hull.strut((sgn * 1.68, 0.12, 2.90), (sgn * 1.28, 0.10, 4.62), 0.11, 0.10, segs=8)
        # Lower window sill frame rail
        g_trim.strut((sgn * 1.68, 0.12, 2.92), (sgn * 1.66, 3.88, 2.92), 0.065, 0.065, segs=8)
    # Central aerodynamic windshield mullion spine + brow rail
    g_hull.strut((0.0, 4.02, 2.86), (0.0, 2.68, 4.64), 0.062, 0.058, segs=8)
    g_trim.strut((-1.28, 2.62, 4.64), (1.28, 2.62, 4.64), 0.068, 0.068, segs=8)

    # 3) Panoramic Sloped Transparent Canopy Glass (multi-segment smooth panes revealing interior cleanly!)
    # Gently curved subdivided front windshield (left & right bays separated by central spine)
    def _add_curved_glass_pane(p00, p10, p11, p01, bulge_vec, nx=4, nz=4):
        v00, v10, v11, v01 = Vector(p00), Vector(p10), Vector(p11), Vector(p01)
        bv = Vector(bulge_vec)
        grid = []
        for iz in range(nz + 1):
            tz = iz / nz
            row = []
            for ix in range(nx + 1):
                tx = ix / nx
                p = (
                    v00 * ((1 - tx) * (1 - tz))
                    + v10 * (tx * (1 - tz))
                    + v11 * (tx * tz)
                    + v01 * ((1 - tx) * tz)
                )
                crown = math.sin(math.pi * tx) * math.sin(math.pi * tz)
                row.append(g_glass.bm.verts.new(p + bv * crown))
            grid.append(row)
        for iz in range(nz):
            for ix in range(nx):
                try:
                    g_glass.bm.faces.new((grid[iz][ix], grid[iz][ix + 1], grid[iz + 1][ix + 1], grid[iz + 1][ix]))
                except ValueError:
                    pass

    # Left & Right panoramic windshield panes
    _add_curved_glass_pane((-1.60, 3.85, 2.94), (-0.04, 3.98, 2.90), (-0.04, 2.68, 4.58), (-1.24, 2.60, 4.58), (0.0, 0.09, 0.05))
    _add_curved_glass_pane((0.04, 3.98, 2.90), (1.60, 3.85, 2.94), (1.24, 2.60, 4.58), (0.04, 2.68, 4.58), (0.0, 0.09, 0.05))
    # Left & Right forward & aft side viewport windows
    for sgn in (-1.0, 1.0):
        # Forward side glass (A-pillar to B-pillar)
        _add_curved_glass_pane(
            (sgn * 1.63, 1.52, 2.96),
            (sgn * 1.62, 3.80, 2.96),
            (sgn * 1.26, 2.58, 4.56),
            (sgn * 1.26, 1.48, 4.56),
            (sgn * 0.05, 0.0, 0.02),
            nx=3,
            nz=3,
        )
        # Rear side glass (B-pillar to C-pillar)
        _add_curved_glass_pane(
            (sgn * 1.64, 0.18, 2.96),
            (sgn * 1.63, 1.42, 2.96),
            (sgn * 1.26, 1.40, 4.56),
            (sgn * 1.26, 0.18, 4.56),
            (sgn * 0.04, 0.0, 0.02),
            nx=3,
            nz=3,
        )

    # ------------------------------------------------------------------
    # D. Front Bull-Bar, Recessed Circular LED Headlights, Roof Rack + Strobe + Comms Dish
    # ------------------------------------------------------------------
    # 1) Tubular Brushed-Steel Front Bull-Bar Bumper (Y = +5.02 .. +5.86 -> total length ~11.46!)
    g_trim.tube(
        [
            (-1.62, 4.98, 2.12),
            (-1.54, 5.66, 2.18),
            (-0.92, 5.84, 2.22),
            (0.92, 5.84, 2.22),
            (1.54, 5.66, 2.18),
            (1.62, 4.98, 2.12),
        ],
        0.078,
        segs=8,
    )
    g_trim.tube(
        [
            (-1.38, 5.10, 2.66),
            (-1.26, 5.66, 2.74),
            (-0.78, 5.78, 2.78),
            (0.78, 5.78, 2.78),
            (1.26, 5.66, 2.74),
            (1.38, 5.10, 2.66),
        ],
        0.064,
        segs=8,
    )
    for sx in (-0.82, 0.82):
        g_trim.strut((sx, 5.80, 2.18), (sx * 0.96, 5.76, 2.82), 0.065, 0.060, segs=6)
        g_trim.strut((sx, 5.72, 2.18), (sx, 4.92, 1.72), 0.058, 0.058, segs=6)

    # 2) Dual Recessed Circular Warm-White LED Headlights + Front Amber Marker Bars
    for sx in (-1.12, 1.12):
        g_trim.lathe_axis_y(
            sx,
            2.46,
            [(0.24, 4.94), (0.28, 5.16), (0.22, 5.20), (0.20, 5.04)],
            segs=16,
            cap_ends=False,
        )
        g_lights.lathe_axis_y(
            sx,
            2.46,
            [(0.01, 5.21), (0.14, 5.18), (0.20, 5.12), (0.20, 5.04)],
            segs=14,
            cap_ends=True,
        )
        g_amber.box(sx - 0.24, sx + 0.24, 5.08, 5.18, 2.12, 2.20, bevel=0.015, bevel_segs=1)

    # 3) Roof Equipment Rack + Sleek Amber Strobe Lightbar + Gimbaled Parabolic Comms Dish (Z up to ~5.80)
    for sx in (-1.08, 1.08):
        for sy in (0.34, 2.34):
            g_trim.strut((sx, sy, 4.66), (sx, sy, 4.92), 0.045, 0.042, segs=6)
    g_trim.tube(
        [
            (-1.08, 0.34, 4.92),
            (1.08, 0.34, 4.92),
            (1.08, 2.34, 4.92),
            (-1.08, 2.34, 4.92),
        ],
        0.045,
        segs=6,
        closed=True,
    )
    for sy_bar in (0.95, 1.65):
        g_trim.strut((-1.08, sy_bar, 4.92), (1.08, sy_bar, 4.92), 0.035, 0.035, segs=6)

    # Sleek Roof Amber Strobe Lightbar (mounted cleanly on front roof rail)
    g_hull.box(-0.96, 0.96, 2.26, 2.52, 4.92, 5.08, bevel=0.032, bevel_segs=1)
    g_amber.box(-0.88, -0.08, 2.28, 2.54, 4.96, 5.07, bevel=0.02, bevel_segs=1)
    g_amber.box(0.08, 0.88, 2.28, 2.54, 4.96, 5.07, bevel=0.02, bevel_segs=1)
    # Auxiliary roof LED floodlights flanking the strobe bar
    for sx in (-1.08, 1.08):
        g_hull.lathe_axis_y(sx, 5.02, [(0.11, 2.24), (0.12, 2.46), (0.09, 2.48)], segs=12, cap_ends=True)
        g_lights.lathe_axis_y(sx, 5.02, [(0.01, 2.49), (0.085, 2.46), (0.085, 2.40)], segs=12, cap_ends=True)

    # Articulated Circular Parabolic Satellite Comms Dish on Gimbal Mount (X = +0.46, Y = +0.92, top Z = ~5.80!)
    dx_c, dy_c = 0.46, 0.92
    g_trim.cyl_z(dx_c, dy_c, 4.70, 4.96, 0.22, 0.18, segs=14)
    g_hull.cyl_z(dx_c, dy_c, 4.94, 5.10, 0.14, 0.13, segs=12)
    g_trim.tube(
        [(dx_c - 0.18, dy_c, 5.22), (dx_c - 0.16, dy_c, 5.06), (dx_c + 0.16, dy_c, 5.06), (dx_c + 0.18, dy_c, 5.22)],
        0.042,
        segs=6,
    )
    dish_xf = Matrix.Translation((dx_c, dy_c, 5.24)) @ Euler((math.radians(-38.0), math.radians(10.0), math.radians(-18.0)), "XYZ").to_matrix().to_4x4()
    dish_prof = []
    n_dr = 4
    r_dish = 0.62
    for ir in range(n_dr + 1):
        t = ir / n_dr
        rr = 0.04 + (r_dish - 0.04) * t
        zz = 0.23 * (t * t)
        dish_prof.append((rr, zz))
    for ir in range(n_dr, -1, -1):
        t = ir / n_dr
        rr = 0.04 + (r_dish - 0.04) * t
        zz = 0.23 * (t * t) - 0.042
        dish_prof.append((rr, zz))
    g_trim.lathe_z(0.0, 0.0, dish_prof, segs=18, cap_bottom=False, cap_top=False, xform=dish_xf)
    feed_tip = dish_xf @ Vector((0.0, 0.0, 0.42))
    g_chrome.strut(tuple(dish_xf @ Vector((0.0, 0.0, 0.02))), tuple(feed_tip), 0.028, 0.048, segs=8)
    for fi in range(3):
        fa = 2.0 * math.pi * (fi / 3.0)
        p_rim = dish_xf @ Vector((0.50 * math.cos(fa), 0.50 * math.sin(fa), 0.16))
        g_chrome.strut(tuple(p_rim), tuple(feed_tip), 0.015, 0.013, segs=5)

    # ------------------------------------------------------------------
    # E. Rear Modular Flatbed Cargo Rack & 3 Strapped Horizontal O2 Cylinders + Valve Manifolds
    # ------------------------------------------------------------------
    for sx in (-1.58, 1.58):
        g_hull.box(sx - 0.08, sx + 0.08, -4.82, -0.20, 2.86, 3.24, bevel=0.025, bevel_segs=1)
        g_trim.strut((sx, -4.80, 3.44), (sx, -0.18, 3.44), 0.048, 0.048, segs=6)
        for sy_p in (-4.76, -3.26, -1.76, -0.24):
            g_trim.strut((sx, sy_p, 3.20), (sx, sy_p, 3.46), 0.042, 0.042, segs=6)
    g_trim.strut((-1.58, -4.80, 3.44), (1.58, -4.80, 3.44), 0.048, 0.048, segs=6)

    # 3 Horizontal Pressurized Titanium/Amber O2 Cylinders on Cradle Saddles (X = -0.96, 0.0, +0.96)
    z_tank = 3.44
    r_tank = 0.40
    for tx in (-0.96, 0.0, 0.96):
        tank_prof = []
        for k in range(4):
            a = math.pi * 0.5 * (k / 3.0)
            tank_prof.append((max(0.02, r_tank * math.sin(a)), -4.02 - 0.38 * math.cos(a)))
        for k in range(4):
            a = math.pi * 0.5 * (k / 3.0)
            tank_prof.append((max(0.02, r_tank * math.cos(a)), -1.18 + 0.38 * math.sin(a)))
        g_trim.lathe_axis_y(tx, z_tank, tank_prof, segs=14, cap_ends=True)

        for y_band in (-3.55, -1.65):
            g_amber.lathe_axis_y(
                tx,
                z_tank,
                [(r_tank + 0.012, y_band - 0.14), (r_tank + 0.018, y_band), (r_tank + 0.012, y_band + 0.14)],
                segs=14,
                cap_ends=False,
            )

        for y_st in (-3.80, -1.40):
            g_hull.box(tx - 0.44, tx + 0.44, y_st - 0.12, y_st + 0.12, 2.86, 3.16, bevel=0.02, bevel_segs=1)
            strap_pts = []
            for iseg in range(9):
                ang = math.radians(-18.0 + 216.0 * (iseg / 8.0))
                strap_pts.append((tx + (r_tank + 0.036) * math.cos(ang), y_st, z_tank + (r_tank + 0.036) * math.sin(ang)))
            g_hull.tube(strap_pts, 0.036, segs=5, cap_ends=True)

        g_chrome.strut((tx, -0.80, z_tank), (tx, -0.44, z_tank), 0.082, 0.068, segs=8)
        g_chrome.torus((tx, -0.52, z_tank + 0.16), 0.095, 0.020, major_segs=10, minor_segs=6)
        g_chrome.strut((tx, -0.52, z_tank + 0.04), (tx, -0.52, z_tank + 0.16), 0.024, 0.024, segs=6)

    g_chrome.strut((-0.96, -0.46, z_tank), (0.96, -0.46, z_tank), 0.048, 0.048, segs=8)
    g_chrome.strut((0.0, -0.46, z_tank), (0.0, -0.06, z_tank), 0.056, 0.056, segs=8)

    for sx in (-1.22, 1.22):
        g_hull.box(sx - 0.34, sx + 0.34, -5.16, -5.04, 2.32, 2.54, bevel=0.022, bevel_segs=1)
        g_amber.box(sx - 0.28, sx + 0.28, -5.18, -5.10, 2.36, 2.50, bevel=0.015, bevel_segs=1)

    return _finalize_cad_assembly(
        [g_hull, g_trim, g_rims, g_tires, g_chrome, g_glass, g_seats, g_cyan, g_amber, g_lights],
        collection=collection,
        location=location,
        yaw_deg=yaw_deg,
        scale=scale,
    )


# ---------------------------------------------------------------------------
# 2. Precision CAD Crystalline Containment Core (`crystalline_containment_core`)
# ---------------------------------------------------------------------------


def build_cad_crystalline_containment(
    name: str,
    location: tuple[float, float, float],
    yaw_deg: float,
    mats: dict[str, Any],
    collection,
    scale: float = 1.0,
) -> list:
    """Build a precision hard-surface Crystalline Containment Core (~3.8 x 3.8 x 6.2, <= 11,000 tris).

    Local Z = 0.000 sits dead-flush under the stepped hexagonal brushed-titanium containment base.
    """
    from mathutils import Euler, Matrix, Vector

    M = _resolve_cad_materials(mats)

    g_dark = _CADPart(f"{name}_BaseAndStruts", M["dark"], sharp_angle_deg=35.0)
    g_trim = _CADPart(f"{name}_MachinedTitanium", M["trim"], sharp_angle_deg=36.0)
    g_glass = _CADPart(f"{name}_ArmoredGlass", M["glass"], sharp_angle_deg=38.0)
    g_brass = _CADPart(f"{name}_MagneticGimbals", M["brass"], sharp_angle_deg=38.0)
    g_crystal = _CADPart(f"{name}_ObsidianCrystal", M["crystal"], sharp_angle_deg=22.0)
    g_cyan = _CADPart(f"{name}_CyanContainment", M["cyan"], sharp_angle_deg=40.0)

    # ------------------------------------------------------------------
    # A. Stepped Hexagonal Brushed-Titanium Containment Base (local Z = 0.00 .. 1.40)
    # ------------------------------------------------------------------
    # Lower chamfered hexagonal plinth seated dead-flush at Z = 0.000
    g_dark.cyl_z(0.0, 0.0, 0.0, 0.44, 1.90, 1.80, segs=6, phase_deg=30.0, bevel=0.055)
    # Mid stepped hexagonal brushed-titanium collar (Z = 0.42 .. 1.06)
    g_trim.cyl_z(0.0, 0.0, 0.42, 1.06, 1.62, 1.54, segs=6, phase_deg=30.0, bevel=0.048)
    # Upper machined circular containment deck (Z = 1.04 .. 1.40)
    g_dark.lathe_z(
        0.0,
        0.0,
        [
            (1.48, 1.04),
            (1.48, 1.24),
            (1.40, 1.38),
            (1.22, 1.40),
            (1.10, 1.40),
            (1.06, 1.30),
            (0.68, 1.30),
            (0.56, 1.18),
            (0.02, 1.18),
        ],
        segs=24,
        cap_bottom=True,
        cap_top=False,
    )
    # 12 Perimeter Machined Hex Bolts arrayed symmetrically around the hexagonal plinth flange
    for k in range(6):
        ang_c = math.radians(30.0 + 60.0 * k)
        for off_deg in (-16.0, 16.0):
            a = ang_c + math.radians(off_deg)
            g_trim.hex_bolt((1.58 * math.cos(a), 1.58 * math.sin(a), 0.43), 0.068, 0.075, normal_axis="Z")

    # Recessed Glowing Electric-Cyan Diagnostic Ring & Lower Magnetic Emitter Ring
    g_cyan.hollow_cyl_z(0.0, 0.0, 1.37, 1.42, 1.23, 1.34, segs=32)
    g_cyan.hollow_cyl_z(0.0, 0.0, 1.28, 1.34, 0.62, 0.78, segs=24)

    # Angled Front Control Keypad Flange (protruding cleanly from front -Y hex facet)
    xf_kp_arm = Matrix.Translation((0.0, -1.78, 0.74)) @ Matrix.Rotation(math.radians(24.0), 4, "X")
    g_dark.box(-0.46, 0.46, -0.26, 0.24, -0.10, 0.14, bevel=0.03, bevel_segs=1, xform=xf_kp_arm)
    xf_kp = Matrix.Translation((0.0, -1.96, 1.04)) @ Matrix.Rotation(math.radians(38.0), 4, "X")
    g_trim.box(-0.56, 0.56, -0.34, 0.34, -0.06, 0.08, bevel=0.025, bevel_segs=1, xform=xf_kp)
    # Illuminated cyan diagnostic strip + beveled keypad buttons on angled flange
    g_cyan.box(-0.44, 0.44, 0.10, 0.24, 0.07, 0.10, bevel=0.008, bevel_segs=1, xform=xf_kp)
    for row in range(2):
        for col in range(5):
            kx = -0.36 + col * 0.18
            ky = -0.20 + row * 0.16
            g_dark.box(kx - 0.06, kx + 0.06, ky - 0.05, ky + 0.05, 0.07, 0.115, bevel=0.01, bevel_segs=1, xform=xf_kp)

    # ------------------------------------------------------------------
    # B. Armored Glass Containment Cylinder (32-seg), 6 Structural Struts & Finned Emitter Crown
    # ------------------------------------------------------------------
    # Smooth 32-segment thick-walled armored glass containment cylinder (Z = 1.36 .. 5.26, R = 1.12..1.18)
    g_glass.hollow_cyl_z(0.0, 0.0, 1.36, 5.26, 1.12, 1.18, segs=32)

    # 6 Slender Chamfered Dark-Titanium Vertical Structural Struts (strictly outside glass R = 1.25..1.42!)
    for k in range(6):
        ang = math.radians(30.0 + 60.0 * k)
        rot_z = Matrix.Rotation(ang, 4, "Z")
        # Chamfered vertical strut spar
        xf_st = rot_z @ Matrix.Translation((1.31, 0.0, 3.30))
        g_dark.box(-0.085, 0.105, -0.072, 0.072, -2.06, 2.06, bevel=0.022, bevel_segs=1, xform=xf_st)
        # Lower & upper bolted clevis mounting brackets gripping base and crown
        for zb in (1.28, 5.34):
            xf_br = rot_z @ Matrix.Translation((1.35, 0.0, zb))
            g_trim.box(-0.14, 0.14, -0.12, 0.12, -0.14, 0.14, bevel=0.024, bevel_segs=1, xform=xf_br)
        # Mid-height clamping bosses at Z = 2.60 and Z = 4.00
        for zm in (2.60, 4.00):
            xf_cl = rot_z @ Matrix.Translation((1.27, 0.0, zm))
            g_trim.box(-0.08, 0.12, -0.11, 0.11, -0.07, 0.07, bevel=0.018, bevel_segs=1, xform=xf_cl)

    # Two thin brushed-alloy external tension bands tying the 6 struts together outside the glass
    g_trim.hollow_cyl_z(0.0, 0.0, 2.57, 2.63, 1.22, 1.27, segs=30)
    g_trim.hollow_cyl_z(0.0, 0.0, 3.97, 4.03, 1.22, 1.27, segs=30)

    # Upper Machined Circular Magnetic Emitter Crown Cap (Z = 5.20 .. 6.20)
    g_dark.lathe_z(
        0.0,
        0.0,
        [
            (1.10, 5.20),
            (1.48, 5.22),
            (1.52, 5.44),
            (1.40, 5.66),
            (1.18, 5.92),
            (0.86, 6.08),
            (0.42, 6.14),
            (0.28, 6.20),
        ],
        segs=28,
        cap_bottom=True,
        cap_top=True,
    )
    # Upper recessed downward-facing glowing cyan magnetic emitter ring
    g_cyan.hollow_cyl_z(0.0, 0.0, 5.16, 5.22, 0.70, 0.88, segs=24)
    # 18 Radial Machined Cooling Fins around the magnetic emitter crown
    for fi in range(18):
        fa = 2.0 * math.pi * (fi / 18.0)
        xf_fin = Matrix.Rotation(fa, 4, "Z") @ Matrix.Translation((1.34, 0.0, 5.64))
        g_trim.box(-0.18, 0.22, -0.024, 0.024, -0.24, 0.28, bevel=0.008, bevel_segs=1, xform=xf_fin)
    # Crown top emitter cap collar ring
    g_trim.cyl_z(0.0, 0.0, 6.04, 6.18, 0.56, 0.44, segs=18, bevel=0.02)

    # ------------------------------------------------------------------
    # C. Suspended Faceted Obsidian-Cyan Crystal Shard, 2 Tilted Brass Gimbal Rings & 3 Cyan Lasers
    # ------------------------------------------------------------------
    z_core = 3.30

    # 1) Multi-Faceted Sharp Obsidian-Cyan Crystal Spire (main bipyramid + 4 angled crystal prongs)
    def _add_crystal_shard(origin, dir_vec, length, radius, n_sides=6):
        d = Vector(dir_vec).normalized()
        up = Vector((0.0, 0.0, 1.0)) if abs(d.z) < 0.92 else Vector((1.0, 0.0, 0.0))
        u = d.cross(up).normalized()
        v = d.cross(u).normalized()
        o = Vector(origin)
        # Asymmetric sharp faceted crystal profile: lower point -> waist -> shoulder -> razor apex
        stations = [
            (-0.46 * length, 0.008),
            (-0.16 * length, 0.88 * radius),
            (0.18 * length, 1.00 * radius),
            (0.36 * length, 0.72 * radius),
            (0.54 * length, 0.006),
        ]
        rings = []
        for idx_s, (dist, rad) in enumerate(stations):
            # Subtle organic facet twist & eccentricity for natural mineral sharpness
            ring = []
            for s in range(n_sides):
                a = 2.0 * math.pi * (s / n_sides) + idx_s * 0.05
                ecc = 1.0 + 0.16 * math.cos(2.0 * a + 0.4)
                p = o + d * dist + (u * math.cos(a) + v * math.sin(a)) * (rad * ecc)
                ring.append((p.x, p.y, p.z))
            rings.append(ring)
        g_crystal.loft_rings(rings, cap_start=True, cap_end=True)

    _add_crystal_shard((0.0, 0.0, z_core), (0.04, -0.03, 1.0), length=2.16, radius=0.33, n_sides=6)
    _add_crystal_shard((0.16, 0.08, z_core - 0.08), (0.42, 0.24, 0.88), length=1.18, radius=0.17, n_sides=5)
    _add_crystal_shard((-0.18, 0.10, z_core + 0.05), (-0.45, 0.22, 0.86), length=1.06, radius=0.16, n_sides=5)
    _add_crystal_shard((0.05, -0.17, z_core - 0.14), (0.14, -0.48, 0.86), length=0.98, radius=0.15, n_sides=5)
    _add_crystal_shard((-0.10, -0.12, z_core + 0.10), (-0.30, -0.34, -0.88), length=0.92, radius=0.14, n_sides=5)

    # 2) Two Tilted Concentric Machined Brass Magnetic Gimbal Rings (strictly clear of glass R=1.12 & crystal R<=0.62!)
    g_brass.torus(
        (0.0, 0.0, z_core),
        r_major=0.94,
        r_minor=0.052,
        major_segs=32,
        minor_segs=10,
        rot_euler_deg=(24.0, 16.0, 0.0),
        profile_aspect_z=1.35,
    )
    g_brass.torus(
        (0.0, 0.0, z_core),
        r_major=0.75,
        r_minor=0.042,
        major_segs=28,
        minor_segs=10,
        rot_euler_deg=(-28.0, 34.0, 12.0),
        profile_aspect_z=1.25,
    )
    # 4 Machined Emitter Pods on outer gimbal ring + 4 on inner gimbal ring
    for r_ring, eul, pod_s in (
        (0.94, (24.0, 16.0, 0.0), 0.095),
        (0.75, (-28.0, 34.0, 12.0), 0.075),
    ):
        rot_m = Euler(tuple(math.radians(a) for a in eul), "XYZ").to_matrix().to_4x4()
        for pk in range(4):
            pa = 0.5 * math.pi * pk
            xf_p = Matrix.Translation((0.0, 0.0, z_core)) @ rot_m @ Matrix.Rotation(pa, 4, "Z") @ Matrix.Translation((r_ring, 0.0, 0.0))
            g_brass.box(-pod_s, pod_s, -pod_s * 0.72, pod_s * 0.72, -pod_s * 0.85, pod_s * 0.85, bevel=0.015, bevel_segs=1, xform=xf_p)

    # 3) 3 Ultra-Thin Glowing Cyan Laser Containment Beams locking onto the floating crystal spire
    for bi in range(3):
        ang = math.radians(30.0 + 120.0 * bi)
        # Emitter nozzle mounted cleanly at inner glass wall perimeter
        z_emit = 4.62 if (bi % 2 == 0) else 2.02
        p_noz = (1.06 * math.cos(ang), 1.06 * math.sin(ang), z_emit)
        p_out = (1.24 * math.cos(ang), 1.24 * math.sin(ang), z_emit)
        p_tgt = (0.08 * math.cos(ang), 0.08 * math.sin(ang), z_core + (0.18 if bi == 0 else -0.14 if bi == 1 else 0.04))
        g_trim.strut(p_out, p_noz, 0.068, 0.042, segs=8)
        g_cyan.strut(p_noz, p_tgt, 0.018, 0.014, segs=8)

    return _finalize_cad_assembly(
        [g_dark, g_trim, g_glass, g_brass, g_crystal, g_cyan],
        collection=collection,
        location=location,
        yaw_deg=yaw_deg,
        scale=scale,
    )


# ---------------------------------------------------------------------------
# 3. Precision CAD Aerospace Sci-Fi Command Console (`sci_fi_console`)
# ---------------------------------------------------------------------------


def build_cad_sci_fi_console(
    name: str,
    location: tuple[float, float, float],
    yaw_deg: float,
    mats: dict[str, Any],
    collection,
    scale: float = 1.0,
) -> list:
    """Build a sculpted angled dual-bay aerospace command workstation (~4.4 x 2.1 x 3.8, <= 5,000 tris).

    Operator faces +Y (standing at -Y); dual angled framed widescreen displays face -Y and are
    mapped cleanly right-way-round to `panel_telemetry`. Twin pedestal legs seat dead-flush at Z = 0.000.
    """
    from mathutils import Euler, Matrix, Vector

    M = _resolve_cad_materials(mats)

    g_dark = _CADPart(f"{name}_ChassisFrame", M["dark"], sharp_angle_deg=35.0)
    g_trim = _CADPart(f"{name}_TitaniumDeck", M["trim"], sharp_angle_deg=36.0)
    g_screens = _CADPart(f"{name}_TelemetryDisplays", M["telemetry"], sharp_angle_deg=45.0, preserve_uvs=True)
    g_cyan = _CADPart(f"{name}_CyanStatusLEDs", M["cyan"], sharp_angle_deg=42.0)
    g_amber = _CADPart(f"{name}_AmberIndicators", M["amber"], sharp_angle_deg=42.0)

    # ------------------------------------------------------------------
    # A. Chamfered Twin Pedestal Legs & Structural Under-Deck Tie-Beam (Z = 0.00 .. 2.04)
    # ------------------------------------------------------------------
    for sgn in (-1.0, 1.0):
        lx = sgn * 1.56
        # Wide chamfered pedestal footplate seated dead-flush at Z = 0.000
        g_dark.box(lx - 0.34, lx + 0.34, -0.78, 0.86, 0.0, 0.14, bevel=0.032, bevel_segs=1)
        # 4 corner machined leveling bolt pads per foot
        for fx in (-0.24, 0.24):
            for fy in (-0.64, 0.72):
                g_trim.hex_bolt((lx + fx, fy, 0.13), 0.042, 0.045, normal_axis="Z")
        # Angled forward-cantilevered aerospace pedestal leg column
        leg_prof_yz = [
            (-0.46, 0.12),
            (0.68, 0.12),
            (0.74, 0.86),
            (0.58, 2.06),
            (-0.18, 2.06),
            (-0.34, 1.12),
        ]
        g_dark.prism_x(leg_prof_yz, lx - 0.24, lx + 0.24, bevel=0.042, bevel_segs=1)
        # Brushed-titanium decorative outer leg rib plate
        g_trim.prism_x(
            [(-0.22, 0.34), (0.54, 0.34), (0.48, 1.88), (-0.08, 1.88)],
            lx + (0.21 if sgn > 0 else -0.27),
            lx + (0.27 if sgn > 0 else -0.21),
            bevel=0.015,
            bevel_segs=1,
        )

    # Horizontal lower crossbar + central recessed power/compute bay module
    g_dark.box(-1.38, 1.38, 0.24, 0.68, 0.56, 0.94, bevel=0.035, bevel_segs=1)
    g_trim.box(-0.76, 0.76, 0.18, 0.70, 0.62, 0.88, bevel=0.022, bevel_segs=1)
    # Dual rear armored cable conduit pipes rising from compute bay into console deck
    for cx in (-0.28, 0.28):
        g_trim.tube([(cx, 0.52, 0.88), (cx, 0.58, 1.48), (cx, 0.42, 2.12)], 0.062, segs=10)

    # ------------------------------------------------------------------
    # B. Sloped Brushed-Titanium Keyboard & Toggle-Switch Deck (X = -2.20 .. +2.20, Z = 1.98 .. 2.52)
    # ------------------------------------------------------------------
    # Main sculpted command desk housing (cantilevered slightly forward at -Y, sloped 14 deg toward operator)
    deck_prof_yz = [
        (-1.02, 2.04),
        (0.78, 2.04),
        (0.84, 2.50),
        (0.18, 2.50),
        (-0.98, 2.22),
    ]
    g_dark.prism_x(deck_prof_yz, -2.18, 2.18, bevel=0.055, bevel_segs=1)
    # Brushed-titanium upper sloped control faceplate & padded ergonomic wrist-rest rail
    xf_deck = Matrix.Translation((0.0, -0.34, 2.38)) @ Matrix.Rotation(math.radians(13.8), 4, "X")
    g_trim.box(-2.06, 2.06, -0.56, 0.58, -0.04, 0.04, bevel=0.022, bevel_segs=1, xform=xf_deck)
    g_trim.box(-2.20, 2.20, -1.04, -0.84, 2.08, 2.24, bevel=0.042, bevel_segs=2)

    # Twin recessed beveled key clusters (2 bays x 3 rows x 6 individual crisp beveled keys = 36 keys!)
    for bay_x in (-1.18, 1.18):
        # Recessed dark key-well tray
        g_dark.box(bay_x - 0.68, bay_x + 0.68, -0.36, 0.24, 0.02, 0.055, bevel=0.012, bevel_segs=1, xform=xf_deck)
        for r_idx in range(3):
            for c_idx in range(6):
                kx = bay_x - 0.52 + c_idx * 0.208
                ky = -0.24 + r_idx * 0.165
                g_trim.tapered_block(
                    kx - 0.074,
                    kx + 0.074,
                    ky - 0.058,
                    ky + 0.058,
                    0.045,
                    0.095,
                    top_inset_x=0.014,
                    top_inset_y=0.012,
                    xform=xf_deck,
                )
        # Row of glowing cyan status indicator LEDs along upper lip of each bay
        for li in range(5):
            lx_i = bay_x - 0.48 + li * 0.24
            g_cyan.box(lx_i - 0.065, lx_i + 0.065, 0.34, 0.44, 0.035, 0.068, bevel=0.01, bevel_segs=1, xform=xf_deck)

    # Central Tactical Control Pod: rotary encoder dial + 4 toggle switches + glowing amber alert switches
    g_dark.box(-0.38, 0.38, -0.34, 0.36, 0.02, 0.075, bevel=0.018, bevel_segs=1, xform=xf_deck)
    # Machined rotary jog-dial knob
    p_dial_0 = xf_deck @ Vector((0.0, -0.06, 0.06))
    p_dial_1 = xf_deck @ Vector((0.0, -0.06, 0.17))
    g_trim.strut(tuple(p_dial_0), tuple(p_dial_1), 0.13, 0.115, segs=16)
    # 4 Toggle switch stalks + amber status indicators
    for ti in range(4):
        tx = -0.24 + ti * 0.16
        p_t0 = xf_deck @ Vector((tx, 0.20, 0.06))
        p_t1 = xf_deck @ Vector((tx, 0.22, 0.17))
        g_trim.strut(tuple(p_t0), tuple(p_t1), 0.022, 0.016, segs=6)
        g_amber.box(tx - 0.045, tx + 0.045, 0.30, 0.38, 0.035, 0.068, bevel=0.008, bevel_segs=1, xform=xf_deck)

    # Sleek cyan & amber side accent strips along outer console wing bumpers
    for sgn in (-1.0, 1.0):
        g_cyan.box(sgn * 2.16 - 0.03, sgn * 2.16 + 0.03, -0.78, 0.56, 2.26, 2.34, bevel=0.01, bevel_segs=1)
        g_amber.box(sgn * 2.16 - 0.03, sgn * 2.16 + 0.03, -0.78, -0.44, 2.14, 2.21, bevel=0.01, bevel_segs=1)

    # ------------------------------------------------------------------
    # C. Dual Angled Framed Widescreen Telemetry Displays (`panel_telemetry`, Z = 2.48 .. 3.80)
    # ------------------------------------------------------------------
    # Two symmetrically angled monitor wings (ergonomic ±10 deg inward wrap, tilted 10 deg back)
    uv_layer = g_screens.bm.loops.layers.uv.verify()
    for sgn in (-1.0, 1.0):
        mx = sgn * 1.06
        yaw_m = -sgn * 10.0  # inward ergonomic wrap around operator at -Y
        # Articulated brushed-alloy monitor riser arm
        g_trim.tube([(mx, 0.46, 2.44), (mx, 0.62, 2.86), (mx, 0.42, 3.16)], 0.075, segs=10)

        xf_mon = (
            Matrix.Translation((mx, 0.34, 3.16))
            @ Euler((math.radians(10.0), 0.0, math.radians(yaw_m)), "XYZ").to_matrix().to_4x4()
        )
        # Chamfered dark-titanium monitor bezel frame (outer W=1.96, H=1.24, top reaches Z ~3.80!)
        g_dark.box(-0.98, 0.98, -0.05, 0.14, -0.62, 0.62, bevel=0.045, bevel_segs=1, xform=xf_mon)
        # Beveled front perimeter bezel lips framing the recessed display viewport
        g_trim.box(-0.98, 0.98, -0.10, -0.03, 0.54, 0.63, bevel=0.016, bevel_segs=1, xform=xf_mon)  # top visor hood
        g_trim.box(-0.98, 0.98, -0.09, -0.03, -0.62, -0.54, bevel=0.014, bevel_segs=1, xform=xf_mon)  # bottom chin
        g_trim.box(-0.98, -0.90, -0.09, -0.03, -0.56, 0.56, bevel=0.014, bevel_segs=1, xform=xf_mon)  # left frame
        g_trim.box(0.90, 0.98, -0.09, -0.03, -0.56, 0.56, bevel=0.014, bevel_segs=1, xform=xf_mon)  # right frame
        # Rear cooling vent ribs on monitor back housing
        for vr in range(4):
            vz = -0.30 + vr * 0.20
            g_trim.box(-0.62, 0.62, 0.12, 0.18, vz - 0.03, vz + 0.03, bevel=0.008, bevel_segs=1, xform=xf_mon)

        # Gently Curved 6x4 Subdivided Widescreen Display Panel mapped cleanly right-way-round (u: 0->1 L->R, v: 0->1 B->T)!
        # Facing -Y toward the operator: normal points in local -Y direction (`(v00, v10, v11, v01)` with +X right, +Z up -> (-X x +Z) = +Y? Wait:
        # Let's check cross product! (v10 - v00) = (+X), (v01 - v00) = (+Z). (+X) x (+Z) = (-Y)!!
        # YES! Winding (v00, v10, v11, v01) where u increases along +X and v increases along +Z has exact outward normal -Y (facing the operator)!
        nx_s, nz_s = 6, 4
        w_sc, h_sc = 1.76, 1.04
        grid = []
        for iz in range(nz_s + 1):
            tv = iz / nz_s
            lz = -h_sc * 0.5 + h_sc * tv
            row = []
            for ix in range(nx_s + 1):
                tu = ix / nx_s
                lx = -w_sc * 0.5 + w_sc * tu
                # Subtle ergonomic curvature strictly IN FRONT OF bezel backplane (y = -0.05 -> screen y in [-0.078, -0.062]!)
                ly = -0.078 + 0.016 * math.sin(math.pi * tu) * (0.4 + 0.6 * math.sin(math.pi * tv))
                v_bm = g_screens.bm.verts.new(xf_mon @ Vector((lx, ly, lz)))
                row.append((v_bm, tu, tv))
            grid.append(row)
        for iz in range(nz_s):
            for ix in range(nx_s):
                v00, u00, w00 = grid[iz][ix]
                v10, u10, w10 = grid[iz][ix + 1]
                v11, u11, w11 = grid[iz + 1][ix + 1]
                v01, u01, w01 = grid[iz + 1][ix]
                try:
                    f = g_screens.bm.faces.new((v00, v10, v11, v01))
                    for lp, uv_c in zip(f.loops, ((u00, w00), (u10, w10), (u11, w11), (u01, w01))):
                        lp[uv_layer].uv = uv_c
                except ValueError:
                    pass

    return _finalize_cad_assembly(
        [g_dark, g_trim, g_screens, g_cyan, g_amber],
        collection=collection,
        location=location,
        yaw_deg=yaw_deg,
        scale=scale,
    )


# ---------------------------------------------------------------------------
# 4. Precision CAD Scientific Cryogenic Specimen Rack (`cryo_rack`)
# ---------------------------------------------------------------------------


def build_cad_cryo_rack(
    name: str,
    location: tuple[float, float, float],
    yaw_deg: float,
    mats: dict[str, Any],
    collection,
    scale: float = 1.0,
) -> list:
    """Build a vertical brushed-titanium scientific Cryo Specimen Rack (~3.6 x 1.5 x 5.4, <= 6,500 tris).

    Features bolted top/bottom manifold headers seated dead-flush at Z = 0.000, 6 vertical transparent
    glass containment tubes filled with glowing cyan/amber cryo fluid & suspended faceted mineral
    samples, curved cryogenic copper side pressure pipes, and machined analog pressure gauges.
    """
    from mathutils import Vector

    M = _resolve_cad_materials(mats)

    g_dark = _CADPart(f"{name}_RackFrame", M["dark"], sharp_angle_deg=35.0)
    g_trim = _CADPart(f"{name}_TitaniumManifolds", M["trim"], sharp_angle_deg=36.0)
    g_glass = _CADPart(f"{name}_SpecimenTubesGlass", M["glass"], sharp_angle_deg=38.0)
    g_copper = _CADPart(f"{name}_CryoCopperPipes", M["copper"], sharp_angle_deg=42.0)
    g_f_cyan = _CADPart(f"{name}_CryoFluidCyan", M["fluid_cyan"], sharp_angle_deg=42.0)
    g_f_amber = _CADPart(f"{name}_CryoFluidAmber", M["fluid_amber"], sharp_angle_deg=42.0)
    g_minerals = _CADPart(f"{name}_MineralSamples", M["crystal"], sharp_angle_deg=24.0)

    # ------------------------------------------------------------------
    # A. Bolted Lower Chiller Plinth, Outer Frame Stanchions & Upper Distribution Header (Z = 0.00 .. 5.40)
    # ------------------------------------------------------------------
    # 4 corner wide leveling footpads dead-flush at Z = 0.000
    for fx in (-1.48, 1.48):
        for fy in (-0.52, 0.52):
            g_dark.cyl_z(fx, fy, 0.0, 0.14, 0.21, 0.18, segs=10)
            g_trim.cyl_z(fx, fy, 0.12, 0.22, 0.13, 0.13, segs=8)

    # Lower bolted cryogenic chiller manifold plinth (Z = 0.16 .. 0.88)
    g_dark.box(-1.66, 1.66, -0.62, 0.62, 0.16, 0.86, bevel=0.05, bevel_segs=1)
    g_trim.box(-1.58, 1.58, -0.66, -0.56, 0.28, 0.74, bevel=0.025, bevel_segs=1)  # front brushed faceplate
    # Recessed cooling vent slots across lower plinth front
    for vi in range(3):
        vz = 0.38 + vi * 0.12
        g_dark.box(-1.26, 1.26, -0.68, -0.62, vz - 0.025, vz + 0.025, bevel=0.008, bevel_segs=1)

    # Upper bolted cryogenic distribution manifold header (Z = 4.66 .. 5.32) + top relief vent cap (Z = 5.40)
    g_dark.box(-1.66, 1.66, -0.60, 0.60, 4.66, 5.30, bevel=0.05, bevel_segs=1)
    g_trim.box(-1.56, 1.56, -0.64, -0.54, 4.76, 5.20, bevel=0.024, bevel_segs=1)
    g_trim.box(-0.92, 0.92, -0.34, 0.34, 5.28, 5.40, bevel=0.028, bevel_segs=1)

    # 12 Perimeter Machined Hex Flange Bolts across top & bottom headers
    for bx in (-1.44, -0.86, -0.28, 0.28, 0.86, 1.44):
        g_trim.lathe_axis_y(bx, 0.78, [(0.040, -0.65), (0.038, -0.69)], segs=6, cap_ends=True)
        g_trim.lathe_axis_y(bx, 5.12, [(0.040, -0.63), (0.038, -0.67)], segs=6, cap_ends=True)

    # Left & Right chamfered structural vertical stanchions + rear slotted spine + mid stabilizer bar
    for sx in (-1.54, 1.54):
        g_dark.box(sx - 0.10, sx + 0.10, -0.32, 0.54, 0.82, 4.72, bevel=0.03, bevel_segs=1)
    g_dark.box(-1.46, 1.46, 0.42, 0.54, 0.86, 4.68, bevel=0.025, bevel_segs=1)
    g_trim.box(-1.52, 1.52, 0.24, 0.44, 2.70, 2.84, bevel=0.022, bevel_segs=1)

    # ------------------------------------------------------------------
    # B. 6 Vertical Transparent Glass Containment Tubes, Glowing Cyan/Amber Fluid & Suspended Minerals
    # ------------------------------------------------------------------
    tube_xs = (-1.18, -0.71, -0.24, 0.24, 0.71, 1.18)
    tube_styles = ("cyan", "cyan", "amber", "cyan", "amber", "cyan")
    fill_tops = (4.24, 4.02, 4.30, 4.14, 3.94, 4.20)
    sample_zs = (2.48, 3.12, 2.76, 2.26, 3.04, 2.66)

    for idx, (tx, t_kind, z_fill, z_samp) in enumerate(zip(tube_xs, tube_styles, fill_tops, sample_zs)):
        # Machined lower & upper chamfered bayonet socket collars gripping each glass tube
        g_trim.lathe_z(
            tx,
            -0.06,
            [(0.232, 0.84), (0.232, 0.96), (0.208, 1.02)],
            segs=14,
            cap_bottom=False,
            cap_top=True,
        )
        g_trim.lathe_z(
            tx,
            -0.06,
            [(0.208, 4.50), (0.232, 4.56), (0.232, 4.68)],
            segs=14,
            cap_bottom=True,
            cap_top=False,
        )
        # Mid-height titanium C-clamp ring embracing each tube cleanly outside glass (R=0.194..0.220)
        g_trim.hollow_cyl_z(tx, -0.06, 2.72, 2.82, 0.194, 0.220, segs=14)

        # Smooth 14-segment armored transparent glass tube (Z = 0.98 .. 4.54, R = 0.165..0.188)
        g_glass.hollow_cyl_z(tx, -0.06, 0.98, 4.54, 0.165, 0.188, segs=14)

        # Glowing cyan or amber cryogenic specimen fluid column with smooth meniscus dome
        grp_fl = g_f_cyan if t_kind == "cyan" else g_f_amber
        grp_fl.lathe_z(
            tx,
            -0.06,
            [
                (0.142, 1.04),
                (0.148, 1.12),
                (0.148, z_fill - 0.06),
                (0.132, z_fill),
                (0.060, z_fill + 0.026),
            ],
            segs=12,
            cap_bottom=True,
            cap_top=True,
        )

        # Slender machined titanium sample suspension pin hanging from top manifold collar
        g_trim.strut((tx, -0.06, 4.52), (tx, -0.06, z_samp + 0.28), 0.014, 0.014, segs=6)

        # Suspended multi-faceted mineral/crystal specimen floating inside the glowing fluid
        ang_s = idx * 1.15
        d_vec = Vector((0.18 * math.cos(ang_s), 0.18 * math.sin(ang_s), 1.0)).normalized()
        u_vec = d_vec.cross(Vector((1.0, 0.0, 0.0))).normalized()
        v_vec = d_vec.cross(u_vec).normalized()
        o_vec = Vector((tx, -0.06, z_samp))
        m_rings = []
        for dist, rad, twist in (
            (-0.34, 0.010, 0.0),
            (-0.14, 0.105, 0.15),
            (0.12, 0.118, 0.30),
            (0.36, 0.008, 0.45),
        ):
            ring = []
            for s in range(6):
                a = 2.0 * math.pi * (s / 6.0) + twist + ang_s
                ecc = 1.0 + 0.18 * math.cos(2.0 * a)
                p = o_vec + d_vec * dist + (u_vec * math.cos(a) + v_vec * math.sin(a)) * (rad * ecc)
                ring.append((p.x, p.y, p.z))
            m_rings.append(ring)
        g_minerals.loft_rings(m_rings, cap_start=True, cap_end=True)

    # ------------------------------------------------------------------
    # C. Curved Cryogenic Copper Side Pressure Pipes & Machined Analog Pressure Gauges
    # ------------------------------------------------------------------
    for sgn in (-1.0, 1.0):
        xp = sgn * 1.71
        # Primary curved copper vertical pressure manifold feeding top & bottom headers
        g_copper.tube(
            [
                (sgn * 1.56, 0.02, 0.52),
                (xp, 0.02, 0.52),
                (xp, 0.02, 0.68),
                (xp, 0.02, 4.82),
                (xp, 0.02, 4.98),
                (sgn * 1.56, 0.02, 4.98),
            ],
            0.052,
            segs=8,
        )
        # Secondary return copper line running parallel slightly aft
        g_copper.tube(
            [
                (sgn * 1.56, 0.24, 0.68),
                (sgn * 1.68, 0.24, 0.68),
                (sgn * 1.68, 0.24, 4.78),
                (sgn * 1.56, 0.24, 4.78),
            ],
            0.034,
            segs=8,
        )
        # Brushed-titanium pipe mounting clamp brackets at 3 heights
        for z_cl in (1.45, 2.77, 4.05):
            g_trim.box(
                min(sgn * 1.56, sgn * 1.77),
                max(sgn * 1.56, sgn * 1.77),
                -0.06,
                0.30,
                z_cl - 0.05,
                z_cl + 0.05,
                bevel=0.012,
                bevel_segs=1,
            )

    # Top transverse copper cross-pressure equalization line behind relief cap
    g_copper.tube(
        [(-1.18, 0.34, 5.26), (-1.18, 0.34, 5.38), (1.18, 0.34, 5.38), (1.18, 0.34, 5.26)],
        0.040,
        segs=8,
    )

    # 3 Machined Analog Pressure Gauges (2 on right manifold pipe + 1 on front upper header)
    gauge_specs = [
        (1.72, -0.10, 3.72, "cyan", 28.0),
        (1.72, -0.10, 3.24, "amber", -35.0),
        (1.12, -0.66, 4.98, "cyan", 14.0),
    ]
    for gx, gy, gz, g_col, needle_deg in gauge_specs:
        g_copper.strut((gx, gy + 0.14, gz), (gx, gy + 0.01, gz), 0.026, 0.026, segs=6)
        g_trim.lathe_axis_y(
            gx,
            gz,
            [(0.135, gy + 0.02), (0.140, gy - 0.06), (0.110, gy - 0.065), (0.110, gy - 0.02)],
            segs=12,
            cap_ends=True,
        )
        grp_dial = g_f_cyan if g_col == "cyan" else g_f_amber
        grp_dial.lathe_axis_y(gx, gz, [(0.108, gy - 0.022), (0.108, gy - 0.032)], segs=12, cap_ends=True)
        na = math.radians(needle_deg)
        g_dark.strut(
            (gx, gy - 0.042, gz),
            (gx + 0.084 * math.cos(na), gy - 0.042, gz + 0.084 * math.sin(na)),
            0.011,
            0.005,
            segs=6,
        )
        g_glass.lathe_axis_y(gx, gz, [(0.114, gy - 0.056), (0.114, gy - 0.064)], segs=12, cap_ends=True)

    return _finalize_cad_assembly(
        [g_dark, g_trim, g_glass, g_copper, g_f_cyan, g_f_amber, g_minerals],
        collection=collection,
        location=location,
        yaw_deg=yaw_deg,
        scale=scale,
    )


# ---------------------------------------------------------------------------
# 5. Precision CAD Celestial Armillary Orrery (`celestial_armillary_orrery`)
# ---------------------------------------------------------------------------


def build_cad_celestial_armillary_orrery(
    name: str,
    location: tuple[float, float, float],
    yaw_deg: float,
    mats: dict[str, Any],
    collection,
    scale: float = 1.0,
) -> list:
    """Build a museum-grade Celestial Armillary Orrery (~4.5 x 4.5 x 8.2, <= 16,000 tris).

    Features a stepped octagonal stone & dark-oak pedestal with 8 brass corner pilasters & compass
    rose tabletop (Z = 0.0..2.2), sweeping S-scroll brass cradle supporting 4 concentric beveled
    brass celestial rings (horizon with 24 degree ticks, tilted meridian, wide ecliptic zodiac band,
    equatorial ring), pierced polar axis spindle with luminous golden Sun + 5 geared brass planets
    (including a ringed gas planet), crowned by an astrolabe finial arrow & crescent pointer.
    """
    from mathutils import Euler, Matrix, Vector

    M = _resolve_cad_materials(mats)

    g_stone = _CADPart(f"{name}_StonePlinth", M["gothic_stone"], sharp_angle_deg=34.0)
    g_oak = _CADPart(f"{name}_OakPedestal", M["dark_oak"], sharp_angle_deg=36.0)
    g_brass = _CADPart(f"{name}_BrassArmillary", M["antique_brass"], sharp_angle_deg=38.0)
    g_iron = _CADPart(f"{name}_IronMechanism", M["verdigris_iron"], sharp_angle_deg=36.0)
    g_sun = _CADPart(f"{name}_GoldenSunCore", M["sun_gold"], sharp_angle_deg=45.0)

    # ------------------------------------------------------------------
    # A. Stepped Octagonal Stone & Dark-Oak Pedestal (Z = 0.00 .. 2.22)
    # ------------------------------------------------------------------
    # Carved stepped octagonal limestone plinth seated dead-flush at Z = 0.000
    g_stone.lathe_z(
        0.0,
        0.0,
        [
            (1.64, 0.00),
            (1.64, 0.24),
            (1.54, 0.34),
            (1.44, 0.36),
            (1.44, 0.56),
            (1.34, 0.64),
        ],
        segs=8,
        phase_deg=22.5,
        cap_bottom=True,
        cap_top=True,
    )
    # Dark-walnut waisted octagonal drum (Z = 0.62 .. 1.94)
    g_oak.lathe_z(
        0.0,
        0.0,
        [
            (1.32, 0.62),
            (1.26, 0.78),
            (1.10, 0.96),
            (1.02, 1.28),
            (1.08, 1.62),
            (1.24, 1.80),
            (1.34, 1.94),
        ],
        segs=8,
        phase_deg=22.5,
        cap_bottom=True,
        cap_top=True,
    )
    # Molded octagonal dark-oak cornice tabletop & brass bezel rim (Z = 1.92 .. 2.20)
    g_oak.lathe_z(
        0.0,
        0.0,
        [
            (1.36, 1.92),
            (1.50, 2.02),
            (1.54, 2.14),
            (1.48, 2.18),
        ],
        segs=8,
        phase_deg=22.5,
        cap_bottom=True,
        cap_top=True,
    )
    # 8 Turned Burnished-Brass Corner Pilasters flanking the octagonal oak drum
    for k in range(8):
        ang = math.radians(22.5 + 45.0 * k)
        px, py = 1.24 * math.cos(ang), 1.24 * math.sin(ang)
        g_brass.lathe_z(
            px,
            py,
            [
                (0.11, 0.62),
                (0.11, 0.72),
                (0.068, 0.78),
                (0.060, 1.28),
                (0.068, 1.78),
                (0.105, 1.84),
                (0.11, 1.94),
            ],
            segs=10,
            cap_bottom=True,
            cap_top=True,
        )
        # Decorative recessed iron/brass panel medallion on each octagonal face
        ang_m = math.radians(45.0 * k)
        xf_med = Matrix.Rotation(ang_m, 4, "Z") @ Matrix.Translation((1.03, 0.0, 1.28))
        g_iron.box(-0.04, 0.04, -0.26, 0.26, -0.34, 0.34, bevel=0.018, bevel_segs=1, xform=xf_med)

    # Molded Octagonal Brass Tabletop Ring + Engraved Compass Rose Star (Z = 2.16 .. 2.24)
    g_brass.hollow_cyl_z(0.0, 0.0, 2.16, 2.24, 1.18, 1.46, segs=8)
    g_brass.hollow_cyl_z(0.0, 0.0, 2.18, 2.23, 0.96, 1.08, segs=24)
    for ck in range(8):
        ca = math.radians(45.0 * ck)
        r_tip = 1.14 if (ck % 2 == 0) else 0.92
        w_sp = 0.095 if (ck % 2 == 0) else 0.065
        xf_sp = Matrix.Rotation(ca, 4, "Z")
        g_brass.tapered_block(
            0.34,
            r_tip,
            -w_sp,
            w_sp,
            2.18,
            2.235,
            top_inset_x=0.08,
            top_inset_y=w_sp * 0.72,
            xform=xf_sp,
        )

    # ------------------------------------------------------------------
    # B. Sweeping S-Scroll Brass Cradle & 4 Concentric Celestial Rings (Z = 2.20 .. 7.20, Z_c = 4.95)
    # ------------------------------------------------------------------
    z_c = 4.95

    # Turned central chalice base pedestal beneath the armillary cradle (Z = 2.18 .. 3.04)
    g_brass.lathe_z(
        0.0,
        0.0,
        [
            (0.46, 2.18),
            (0.42, 2.30),
            (0.24, 2.44),
            (0.16, 2.66),
            (0.26, 2.86),
            (0.20, 3.04),
        ],
        segs=18,
        cap_bottom=True,
        cap_top=True,
    )

    # 4 Sweeping Cubic-Bezier S-Scroll Brass Cradle Arms supporting the Horizon Ring (Z = 2.20 -> 4.92)
    for k in range(4):
        ang = math.radians(45.0 + 90.0 * k)
        ca, sa = math.cos(ang), math.sin(ang)
        # Cubic Bezier profile in (r, z) sweeping gracefully out & up into horizon ring underside
        p0 = (0.34, 2.74)
        p1 = (1.18, 2.52)
        p2 = (2.18, 3.45)
        p3 = (2.12, 4.90)
        pts_arm = []
        rads_arm = []
        n_s = 14
        for i in range(n_s + 1):
            t = i / n_s
            mt = 1.0 - t
            rr = (mt ** 3) * p0[0] + 3 * (mt ** 2) * t * p1[0] + 3 * mt * (t ** 2) * p2[0] + (t ** 3) * p3[0]
            zz = (mt ** 3) * p0[1] + 3 * (mt ** 2) * t * p1[1] + 3 * mt * (t ** 2) * p2[1] + (t ** 3) * p3[1]
            pts_arm.append((rr * ca, rr * sa, zz))
            rads_arm.append(0.068 - 0.018 * t)
        g_brass.tube(pts_arm, rads_arm, segs=8, cap_ends=True)
        # Lower counter-scroll strut anchoring each cradle bracket cleanly ON the Bezier curve (t=0.38 -> zero gap!)
        t_j = 0.38
        mt_j = 1.0 - t_j
        r_j = (mt_j ** 3) * p0[0] + 3 * (mt_j ** 2) * t_j * p1[0] + 3 * mt_j * (t_j ** 2) * p2[0] + (t_j ** 3) * p3[0]
        z_j = (mt_j ** 3) * p0[1] + 3 * (mt_j ** 2) * t_j * p1[1] + 3 * mt_j * (t_j ** 2) * p2[1] + (t_j ** 3) * p3[1]
        g_brass.tube(
            [
                (1.16 * ca, 1.16 * sa, 2.20),
                (1.38 * ca, 1.38 * sa, 2.58),
                (r_j * ca, r_j * sa, z_j),
            ],
            [0.056, 0.048, 0.046],
            segs=8,
        )

    # Ring 1: Horizontal Horizon Ring (R = 2.00..2.22, Z = 4.88..5.02) + 24 Beveled Degree Tick Notches
    g_brass.hollow_cyl_z(0.0, 0.0, z_c - 0.065, z_c + 0.065, 2.00, 2.22, segs=36)
    g_iron.hollow_cyl_z(0.0, 0.0, z_c + 0.060, z_c + 0.075, 2.04, 2.18, segs=36)
    for ti in range(24):
        ta = 2.0 * math.pi * (ti / 24.0)
        is_major = (ti % 6 == 0)
        xf_tk = Matrix.Rotation(ta, 4, "Z")
        g_brass.tapered_block(
            2.02,
            2.20 if is_major else 2.15,
            -0.028 if is_major else -0.016,
            0.028 if is_major else 0.016,
            z_c + 0.064,
            z_c + (0.112 if is_major else 0.094),
            top_inset_x=0.012,
            top_inset_y=0.008,
            xform=xf_tk,
        )

    # Ring 2: Tilted Primary Meridian Ring (R = 1.90, strictly inside horizon ring R_in = 2.00!)
    g_brass.torus(
        (0.0, 0.0, z_c),
        r_major=1.90,
        r_minor=0.055,
        major_segs=36,
        minor_segs=8,
        rot_euler_deg=(90.0, 0.0, 12.0),
        profile_aspect_z=1.30,
    )

    # Ring 3: Wide Angled Ecliptic Zodiac Band (R = 1.66..1.73, height 0.36, 23.5 deg obliquity!)
    xf_ecl = Matrix.Translation((0.0, 0.0, z_c)) @ Euler((math.radians(23.5), 0.0, math.radians(12.0)), "XYZ").to_matrix().to_4x4()
    # Build tilted hollow ecliptic band via 36-segment inner/outer rings
    n_ec = 36
    r_ec_in, r_ec_out, h_ec = 1.66, 1.73, 0.18
    e_ob, e_ot, e_ib, e_it = [], [], [], []
    for s in range(n_ec):
        a = 2.0 * math.pi * (s / n_ec)
        ca, sa = math.cos(a), math.sin(a)
        e_ob.append(g_brass.bm.verts.new(xf_ecl @ Vector((r_ec_out * ca, r_ec_out * sa, -h_ec))))
        e_ot.append(g_brass.bm.verts.new(xf_ecl @ Vector((r_ec_out * ca, r_ec_out * sa, h_ec))))
        e_ib.append(g_brass.bm.verts.new(xf_ecl @ Vector((r_ec_in * ca, r_ec_in * sa, -h_ec))))
        e_it.append(g_brass.bm.verts.new(xf_ecl @ Vector((r_ec_in * ca, r_ec_in * sa, h_ec))))
    for s in range(n_ec):
        sn = (s + 1) % n_ec
        try:
            g_brass.bm.faces.new((e_ob[s], e_ob[sn], e_ot[sn], e_ot[s]))
            g_brass.bm.faces.new((e_ib[sn], e_ib[s], e_it[s], e_it[sn]))
            g_brass.bm.faces.new((e_ot[s], e_ot[sn], e_it[sn], e_it[s]))
            g_brass.bm.faces.new((e_ib[s], e_ib[sn], e_ob[sn], e_ob[s]))
        except ValueError:
            pass
    # 12 Engraved Zodiac Medallion Bosses around the outer ecliptic band
    for zi in range(12):
        za = 2.0 * math.pi * (zi / 12.0)
        xf_z = xf_ecl @ Matrix.Rotation(za, 4, "Z") @ Matrix.Translation((r_ec_out + 0.012, 0.0, 0.0))
        g_iron.tapered_block(-0.02, 0.025, -0.095, 0.095, -0.075, 0.075, top_inset_x=0.005, top_inset_y=0.02, xform=xf_z)

    # Ring 4: Equatorial Celestial Ring (R = 1.54) + Inner Colure Meridian Ring (R = 1.44)
    g_brass.torus(
        (0.0, 0.0, z_c),
        r_major=1.54,
        r_minor=0.044,
        major_segs=32,
        minor_segs=8,
        rot_euler_deg=(-23.5, 0.0, 12.0),
    )
    g_iron.torus(
        (0.0, 0.0, z_c),
        r_major=1.44,
        r_minor=0.032,
        major_segs=28,
        minor_segs=6,
        rot_euler_deg=(90.0, 0.0, 102.0),
    )

    # ------------------------------------------------------------------
    # C. Polar Axis Spindle, Luminous Golden Sun, 5 Geared Planets & Celestial Arrow Finial (Z -> 8.20)
    # ------------------------------------------------------------------
    xf_pole = Matrix.Translation((0.0, 0.0, z_c)) @ Euler((math.radians(-23.5), 0.0, math.radians(12.0)), "XYZ").to_matrix().to_4x4()
    # Continuous pierced polar axis rod extending from South Pole tail (-2.25) to North Pole tip (+2.75)
    p_south = xf_pole @ Vector((0.0, 0.0, -2.25))
    p_north = xf_pole @ Vector((0.0, 0.0, 2.75))
    g_brass.strut(tuple(p_south), tuple(p_north), 0.044, 0.038, segs=10)

    # Central Luminous Golden Sun Sphere (R = 0.36) + Scalloped Brass Solar Corona Collar
    g_sun.sphere((0.0, 0.0, z_c), 0.36, u_segs=18, v_segs=12)
    g_brass.torus((0.0, 0.0, z_c), 0.43, 0.024, major_segs=20, minor_segs=6, rot_euler_deg=(-23.5, 0.0, 12.0))

    # Central Geared Drive Hub stacked along polar axis below the Sun
    for gi, (gz_off, g_rad) in enumerate(((-0.52, 0.24), (-0.64, 0.28), (-0.76, 0.22))):
        g_iron.lathe_z(
            0.0,
            0.0,
            [(g_rad, gz_off - 0.032), (g_rad, gz_off + 0.032)],
            segs=16,
            cap_bottom=True,
            cap_top=True,
            xform=xf_pole,
        )

    # 5 Sculpted Planetary Spheres on Curved Radial Brass Geared Arms (strictly inside R <= 1.28!)
    planet_specs = [
        # (orbit_r, angle_deg, z_offset_along_pole, planet_r, has_ring, has_moon)
        (0.62, 22.0, -0.10, 0.075, False, False),
        (0.78, 128.0, 0.14, 0.105, False, False),
        (0.95, 225.0, -0.06, 0.120, False, True),
        (1.12, 310.0, 0.20, 0.095, False, False),
        (1.22, 68.0, -0.18, 0.150, True, False),  # Miniature Ringed Gas Planet!
    ]
    for idx_p, (r_orb, ang_d, zp_off, r_pl, has_ring, has_moon) in enumerate(planet_specs):
        pa = math.radians(ang_d)
        ca, sa = math.cos(pa), math.sin(pa)
        z_hub = -0.50 - 0.065 * idx_p
        # Graceful curved radial brass arm from geared spindle hub out & up to planet
        arm_local = [
            Vector((0.18 * ca, 0.18 * sa, z_hub)),
            Vector((r_orb * 0.52 * ca, r_orb * 0.52 * sa, z_hub - 0.04)),
            Vector((r_orb * 0.96 * ca, r_orb * 0.96 * sa, zp_off - r_pl - 0.10)),
            Vector((r_orb * ca, r_orb * sa, zp_off - r_pl * 0.65)),
        ]
        g_brass.tube([tuple(xf_pole @ v) for v in arm_local], 0.022, segs=6, cap_ends=True)
        p_center = xf_pole @ Vector((r_orb * ca, r_orb * sa, zp_off))
        # Alternate brass & dark verdigris-iron planetary spheres for visual richness
        (g_iron if (idx_p % 2 == 1) else g_brass).sphere(tuple(p_center), r_pl, u_segs=14, v_segs=10)
        if has_ring:
            # Tilted miniature brass planetary ring encircling the ringed gas planet!
            xf_pr = Matrix.Translation(p_center) @ Euler((math.radians(22.0), math.radians(-18.0), pa), "XYZ").to_matrix().to_4x4()
            g_brass.lathe_z(
                0.0,
                0.0,
                [(0.20, -0.008), (0.31, -0.006), (0.31, 0.006), (0.20, 0.008)],
                segs=20,
                cap_bottom=False,
                cap_top=False,
                xform=xf_pr,
            )
        if has_moon:
            # Tiny brass moon on miniature angled arm orbiting Planet 3
            m_pos = xf_pole @ Vector((r_orb * ca + 0.20 * math.cos(pa + 1.2), r_orb * sa + 0.20 * math.sin(pa + 1.2), zp_off + 0.10))
            g_brass.strut(tuple(p_center), tuple(m_pos), 0.012, 0.010, segs=5)
            g_brass.sphere(tuple(m_pos), 0.044, u_segs=10, v_segs=8)

    # Intricate Finial Arrow Spearhead, South Fletching Tail & Crescent Celestial Pointer (reaching Z ~8.20!)
    # Vertical crown pedestal finial rising from top of Meridian Ring (Z = 6.85 .. 8.20)
    g_brass.lathe_z(
        0.0,
        0.0,
        [
            (0.18, 6.84),
            (0.14, 6.96),
            (0.22, 7.08),
            (0.09, 7.22),
            (0.055, 7.64),
            (0.16, 7.76),
            (0.008, 8.20),
        ],
        segs=16,
        cap_bottom=True,
        cap_top=False,
    )
    # Sculpted Brass Crescent Moon Celestial Pointer cradling the crown finial (Z = 7.12 .. 7.72)
    cresc_pts, cresc_rads = [], []
    for ic in range(13):
        tc = ic / 12.0
        ca_c = math.radians(-145.0 + 290.0 * tc)
        cresc_pts.append((0.36 * math.cos(ca_c), 0.0, 7.42 + 0.36 * math.sin(ca_c)))
        cresc_rads.append(0.014 + 0.048 * math.sin(math.pi * tc))
    g_brass.tube(cresc_pts, cresc_rads, segs=8, cap_ends=True)
    # Faceted Astrolabe Arrowhead Tip & Fletching Tail on Polar Axis Rod
    g_brass.lathe_z(
        0.0,
        0.0,
        [(0.042, 2.48), (0.14, 2.66), (0.008, 3.06)],
        segs=6,
        cap_bottom=True,
        cap_top=False,
        xform=xf_pole,
    )
    for fk in (-1.0, 1.0):
        xf_fl = xf_pole @ Matrix.Translation((0.0, 0.0, -2.02)) @ Matrix.Rotation(math.radians(fk * 16.0), 4, "Y")
        g_brass.tapered_block(-0.15, 0.15, -0.016, 0.016, -0.22, 0.22, top_inset_x=0.06, top_inset_y=0.004, xform=xf_fl)

    return _finalize_cad_assembly(
        [g_stone, g_oak, g_brass, g_iron, g_sun],
        collection=collection,
        location=location,
        yaw_deg=yaw_deg,
        scale=scale,
    )


# ---------------------------------------------------------------------------
# 6. Precision CAD Double-Tier Gothic Library Chandelier (`gothic_library_chandelier`)
# ---------------------------------------------------------------------------


def build_cad_gothic_chandelier(
    name: str,
    location: tuple[float, float, float],
    yaw_deg: float,
    mats: dict[str, Any],
    collection,
    scale: float = 1.0,
) -> list:
    """Build a forged verdigris-iron & burnished-brass double-tier Gothic Wheel Chandelier
    (~6.8 diameter x 6.2 height, <= 13,500 tris).

    Local Z = 0.000 sits at the lowest drop finial tip; ceiling rosette top sits at Z = 6.200.
    """
    from mathutils import Matrix

    M = _resolve_cad_materials(mats)

    g_iron = _CADPart(f"{name}_ForgedIronFrame", M["verdigris_iron"], sharp_angle_deg=36.0)
    g_brass = _CADPart(f"{name}_BurnishedBrass", M["antique_brass"], sharp_angle_deg=38.0)
    g_globes = _CADPart(f"{name}_AmberLanternGlobes", M["lantern_amber"], sharp_angle_deg=44.0)

    # ------------------------------------------------------------------
    # A. Ceiling Rosette, Forged Suspension Chain & Turned Baluster Spine (Z = 0.00 .. 6.20)
    # ------------------------------------------------------------------
    # Sculpted Ceiling Canopy Rosette (Z = 5.82 .. 6.20)
    g_iron.lathe_z(
        0.0,
        0.0,
        [
            (0.18, 5.82),
            (0.32, 5.94),
            (0.58, 6.04),
            (0.66, 6.14),
            (0.62, 6.20),
        ],
        segs=18,
        cap_bottom=True,
        cap_top=True,
    )
    g_brass.torus((0.0, 0.0, 5.80), 0.11, 0.028, major_segs=12, minor_segs=6, rot_euler_deg=(90.0, 0.0, 0.0))

    # 9 Alternating Forged-Iron Oval Suspension Chain Links (Z = 3.92 .. 5.80)
    for li in range(9):
        zc_l = 4.02 + li * 0.21
        rot_z = 90.0 if (li % 2 == 1) else 0.0
        g_iron.torus(
            (0.0, 0.0, zc_l),
            r_major=0.11,
            r_minor=0.026,
            major_segs=12,
            minor_segs=6,
            rot_euler_deg=(90.0, 0.0, rot_z),
            profile_aspect_z=1.0,
        )

    # Central Turned Gothic Baluster Column & Pendant Acorn Finial (Z = 0.00 .. 3.96)
    g_iron.lathe_z(
        0.0,
        0.0,
        [
            (0.010, 0.00),
            (0.12, 0.16),
            (0.19, 0.36),
            (0.11, 0.56),
            (0.28, 0.80),
            (0.28, 1.02),
            (0.12, 1.18),
            (0.095, 2.06),
            (0.24, 2.22),
            (0.24, 2.40),
            (0.11, 2.58),
            (0.090, 3.46),
            (0.28, 3.64),
            (0.24, 3.82),
            (0.12, 3.96),
        ],
        segs=16,
        cap_bottom=False,
        cap_top=True,
    )
    # Burnished brass collar rings highlighting central spine hubs & pendant finial
    for zb_h, rb_h in ((0.36, 0.205), (0.91, 0.305), (2.31, 0.265), (3.72, 0.305)):
        g_brass.torus((0.0, 0.0, zb_h), rb_h, 0.036, major_segs=16, minor_segs=6)

    # ------------------------------------------------------------------
    # B. Pierced Double-Tier Gothic Wheel Rings & 6 Curved Forged-Iron Suspension Struts
    # ------------------------------------------------------------------
    # Lower Main Pierced Gothic Wheel Ring (R = 3.06..3.20, Z = 1.04 .. 1.48 -> outer span w/ sconces ~6.80!)
    r_lo = 3.14
    z_lo_b, z_lo_t = 1.04, 1.48
    g_iron.hollow_cyl_z(0.0, 0.0, z_lo_b, z_lo_b + 0.09, r_lo - 0.075, r_lo + 0.075, segs=36)
    g_iron.hollow_cyl_z(0.0, 0.0, z_lo_t - 0.09, z_lo_t, r_lo - 0.075, r_lo + 0.075, segs=36)
    g_brass.hollow_cyl_z(0.0, 0.0, 1.22, 1.30, r_lo - 0.045, r_lo + 0.088, segs=36)
    # 24 Pierced Gothic Pointed-Arch Lattice Struts spanning between lower & upper hoop bands
    for gi in range(24):
        a0 = 2.0 * math.pi * (gi / 24.0)
        a1 = 2.0 * math.pi * ((gi + 0.5) / 24.0)
        a2 = 2.0 * math.pi * ((gi + 1.0) / 24.0)
        p_b0 = (r_lo * math.cos(a0), r_lo * math.sin(a0), z_lo_b + 0.07)
        p_peak = (r_lo * math.cos(a1), r_lo * math.sin(a1), z_lo_t - 0.06)
        p_b2 = (r_lo * math.cos(a2), r_lo * math.sin(a2), z_lo_b + 0.07)
        g_iron.strut(p_b0, p_peak, 0.026, 0.022, segs=5)
        g_iron.strut(p_peak, p_b2, 0.022, 0.026, segs=5)

    # Upper Tier Pierced Gothic Wheel Ring (R = 1.76, Z = 2.46 .. 2.78)
    r_hi = 1.76
    z_hi_b, z_hi_t = 2.46, 2.78
    g_iron.hollow_cyl_z(0.0, 0.0, z_hi_b, z_hi_b + 0.075, r_hi - 0.06, r_hi + 0.06, segs=28)
    g_iron.hollow_cyl_z(0.0, 0.0, z_hi_t - 0.075, z_hi_t, r_hi - 0.06, r_hi + 0.06, segs=28)
    g_brass.hollow_cyl_z(0.0, 0.0, 2.59, 2.65, r_hi - 0.035, r_hi + 0.072, segs=28)
    for gi in range(12):
        a0 = 2.0 * math.pi * (gi / 12.0)
        a1 = 2.0 * math.pi * ((gi + 0.5) / 12.0)
        a2 = 2.0 * math.pi * ((gi + 1.0) / 12.0)
        p_b0 = (r_hi * math.cos(a0), r_hi * math.sin(a0), z_hi_b + 0.06)
        p_peak = (r_hi * math.cos(a1), r_hi * math.sin(a1), z_hi_t - 0.05)
        p_b2 = (r_hi * math.cos(a2), r_hi * math.sin(a2), z_hi_b + 0.06)
        g_iron.strut(p_b0, p_peak, 0.022, 0.020, segs=5)
        g_iron.strut(p_peak, p_b2, 0.020, 0.022, segs=5)

    # 6 Gracefully Curved Forged-Iron Main Suspension Struts + Lower Radial Scroll Spokes + Upper Tier Brackets
    for k in range(6):
        ang = 2.0 * math.pi * (k / 6.0)
        ca, sa = math.cos(ang), math.sin(ang)
        # Main sweeping upper suspension strut (crown Z=3.70 -> lower wheel Z=1.46)
        s_pts = []
        for i in range(11):
            t = i / 10.0
            mt = 1.0 - t
            # Cubic Bezier graceful S-sweep
            rr = (mt ** 3) * 0.26 + 3 * (mt ** 2) * t * 1.15 + 3 * mt * (t ** 2) * 2.55 + (t ** 3) * r_lo
            zz = (mt ** 3) * 3.72 + 3 * (mt ** 2) * t * 3.55 + 3 * mt * (t ** 2) * 2.18 + (t ** 3) * (z_lo_t - 0.02)
            s_pts.append((rr * ca, rr * sa, zz))
        g_iron.tube(s_pts, 0.044, segs=6, cap_ends=True)

        # Lower radial brace spoke with graceful downward scroll dip (hub Z=0.90 -> lower wheel Z=1.08)
        l_pts = []
        for i in range(9):
            t = i / 8.0
            rr = 0.26 + (r_lo - 0.26) * t
            zz = 0.90 + 0.18 * t - 0.16 * math.sin(math.pi * t)
            l_pts.append((rr * ca, rr * sa, zz))
        g_iron.tube(l_pts, 0.036, segs=6, cap_ends=True)

        # Upper tier radial bracket (mid hub Z=2.30 -> upper wheel Z=2.50)
        u_pts = []
        for i in range(8):
            t = i / 7.0
            rr = 0.24 + (r_hi - 0.24) * t
            zz = 2.30 + 0.20 * t - 0.12 * math.sin(math.pi * t)
            u_pts.append((rr * ca, rr * sa, zz))
        g_iron.tube(u_pts, 0.032, segs=6, cap_ends=True)

    # ------------------------------------------------------------------
    # C. 12 Turned Brass Candle Sconces & Glowing Warm Fluted Frosted-Amber Lantern Globes
    # ------------------------------------------------------------------
    sconce_positions = []
    # 8 sconces evenly arrayed around lower wheel ring
    for i in range(8):
        a = 2.0 * math.pi * (i / 8.0) + math.pi / 8.0
        sconce_positions.append((r_lo, r_lo + 0.16, a, z_lo_t))
    # 4 sconces evenly arrayed around upper wheel ring
    for i in range(4):
        a = 2.0 * math.pi * (i / 4.0) + math.pi / 4.0
        sconce_positions.append((r_hi, r_hi + 0.14, a, z_hi_t))

    for r_ring, r_sc, ang, z_top in sconce_positions:
        ca, sa = math.cos(ang), math.sin(ang)
        sx, sy = r_sc * ca, r_sc * sa
        # Forged-iron scroll bracket arm supporting sconce cleanly from wheel ring
        g_iron.tube(
            [
                (r_ring * ca, r_ring * sa, z_top - 0.22),
                ((r_ring + 0.14) * ca, (r_ring + 0.14) * sa, z_top - 0.10),
                (sx, sy, z_top + 0.06),
            ],
            0.032,
            segs=6,
        )
        # Turned burnished-brass bobeche drip cup & candle gallery collar
        g_brass.lathe_z(
            sx,
            sy,
            [
                (0.065, z_top + 0.02),
                (0.185, z_top + 0.10),
                (0.195, z_top + 0.15),
                (0.135, z_top + 0.18),
                (0.145, z_top + 0.24),
            ],
            segs=14,
            cap_bottom=True,
            cap_top=True,
        )
        # Glowing Warm Fluted Frosted-Amber Glass Lantern Globe (14-seg sculpted tulip profile with vertical flutes!)
        z_g0 = z_top + 0.22
        globe_prof = [
            (0.125, z_g0),
            (0.185, z_g0 + 0.12),
            (0.205, z_g0 + 0.26),
            (0.175, z_g0 + 0.42),
            (0.120, z_g0 + 0.54),
        ]
        n_gs = 14
        g_rings = []
        for rr, zz in globe_prof:
            ring = []
            for s in range(n_gs):
                a_f = 2.0 * math.pi * (s / n_gs)
                flute = 1.0 + 0.045 * math.cos(7.0 * a_f)
                ring.append(g_globes.bm.verts.new((sx + rr * flute * math.cos(a_f), sy + rr * flute * math.sin(a_f), zz)))
            g_rings.append(ring)
        for r0, r1 in zip(g_rings[:-1], g_rings[1:]):
            for s in range(n_gs):
                sn = (s + 1) % n_gs
                try:
                    g_globes.bm.faces.new((r0[s], r0[sn], r1[sn], r1[s]))
                except ValueError:
                    pass
        try:
            g_globes.bm.faces.new(list(reversed(g_rings[0])))
            g_globes.bm.faces.new(g_rings[-1])
        except ValueError:
            pass
        # Turned brass crown vent ring capping each amber lantern globe
        g_brass.lathe_z(
            sx,
            sy,
            [(0.128, z_g0 + 0.52), (0.145, z_g0 + 0.57), (0.095, z_g0 + 0.62)],
            segs=12,
            cap_bottom=False,
            cap_top=True,
        )

    return _finalize_cad_assembly(
        [g_iron, g_brass, g_globes],
        collection=collection,
        location=location,
        yaw_deg=yaw_deg,
        scale=scale,
    )


# ---------------------------------------------------------------------------
# 7. Precision CAD Victorian Wardian Botanical Terrarium Case (`botanical_terrarium_case`)
# ---------------------------------------------------------------------------


def build_cad_botanical_terrarium(
    name: str,
    location: tuple[float, float, float],
    yaw_deg: float,
    mats: dict[str, Any],
    collection,
    scale: float = 1.0,
) -> list:
    """Build a Victorian wrought-iron & beveled glass Wardian Botanical Terrarium Case
    (~4.8 W x 3.2 D x 5.2 H, <= 10,500 tris).

    Features 4 gracefully tapered turned dark-oak legs with brass ferrule feet seated dead-flush
    at Z = 0.000, lower brass stretcher shelf, copper-lined planting tray with dark organic soil,
    slender verdigris-iron Gothic-arched glass frame & pitched hip-roof skylight (`v4_arch_glass`),
    a hinged side ventilation sash slightly propped open on a brass stay-rod, and lush miniature
    curved fern & cushion moss specimens strictly contained inside the glass.
    """
    from mathutils import Matrix, Vector

    M = _resolve_cad_materials(mats)

    g_oak = _CADPart(f"{name}_OakStand", M["dark_oak"], sharp_angle_deg=36.0)
    g_iron = _CADPart(f"{name}_VerdigrisIronFrame", M["verdigris_iron"], sharp_angle_deg=35.0)
    g_brass = _CADPart(f"{name}_BrassHardware", M["antique_brass"], sharp_angle_deg=38.0)
    g_copper = _CADPart(f"{name}_CopperPlantTray", M["copper"], sharp_angle_deg=38.0)
    g_glass = _CADPart(f"{name}_WardianGlass", M["glass"], sharp_angle_deg=32.0)
    g_soil = _CADPart(f"{name}_OrganicSoil", M["soil"], sharp_angle_deg=52.0)
    g_pebbles = _CADPart(f"{name}_RiverPebbles", M["pebble"], sharp_angle_deg=52.0)
    g_moss = _CADPart(f"{name}_MossCushions", M["botanical_moss"], sharp_angle_deg=52.0)
    g_ferns = _CADPart(f"{name}_BotanicalFerns", M["botanical_fern"], sharp_angle_deg=52.0)

    # ------------------------------------------------------------------
    # A. 4 Gracefully Tapered Turned Dark-Oak Legs, Brass Stretcher Shelf & Apron (Z = 0.00 .. 2.02)
    # ------------------------------------------------------------------
    hw_leg, hd_leg = 2.12, 1.32
    for sx in (-1.0, 1.0):
        for sy in (-1.0, 1.0):
            lx, ly = sx * hw_leg, sy * hd_leg
            # Brass foot ferrule cup dead-flush at Z = 0.000
            g_brass.lathe_z(
                lx,
                ly,
                [(0.072, 0.00), (0.088, 0.04), (0.068, 0.16)],
                segs=12,
                cap_bottom=True,
                cap_top=False,
            )
            # Gracefully tapered classical turned dark-oak leg (Z = 0.14 .. 1.72)
            g_oak.lathe_z(
                lx,
                ly,
                [
                    (0.066, 0.14),
                    (0.084, 0.56),
                    (0.112, 0.64),
                    (0.086, 0.72),
                    (0.106, 1.28),
                    (0.126, 1.56),
                    (0.108, 1.66),
                    (0.125, 1.74),
                ],
                segs=14,
                cap_bottom=False,
                cap_top=True,
            )
            # Upper square chamfered leg knee block meeting apron cleanly
            g_oak.box(lx - 0.135, lx + 0.135, ly - 0.135, ly + 0.135, 1.66, 1.98, bevel=0.02, bevel_segs=1)
            # Brass decorative corner escutcheon L-bracket on outer apron corner
            g_brass.box(
                lx + (0.06 if sx > 0 else -0.155),
                lx + (0.155 if sx > 0 else -0.06),
                ly + (0.06 if sy > 0 else -0.155),
                ly + (0.155 if sy > 0 else -0.06),
                1.70,
                1.94,
                bevel=0.012,
                bevel_segs=1,
            )

    # Lower Stretcher Frame (Z = 0.56 .. 0.68) & 7 Burnished-Brass Gallery Shelf Rods
    for sy in (-1.0, 1.0):
        g_oak.box(-hw_leg, hw_leg, sy * hd_leg - 0.065, sy * hd_leg + 0.065, 0.56, 0.68, bevel=0.018, bevel_segs=1)
    for sx in (-1.0, 1.0):
        g_oak.box(sx * hw_leg - 0.065, sx * hw_leg + 0.065, -hd_leg, hd_leg, 0.56, 0.68, bevel=0.018, bevel_segs=1)
    for ri in range(7):
        ry = -1.08 + ri * 0.36
        g_brass.strut((-hw_leg + 0.04, ry, 0.62), (hw_leg - 0.04, ry, 0.62), 0.026, 0.026, segs=8)

    # Molded Dark-Oak Apron Table Frame (X = -2.40..+2.40, Y = -1.60..+1.60, Z = 1.68..2.02)
    g_oak.box(-2.34, 2.34, -1.54, 1.54, 1.68, 1.94, bevel=0.032, bevel_segs=1)
    # Stepped outer molding rim cradling the copper planting tray
    for sy in (-1.0, 1.0):
        g_oak.box(-2.40, 2.40, sy * 1.48 - 0.12, sy * 1.48 + 0.12, 1.90, 2.04, bevel=0.025, bevel_segs=1)
    for sx in (-1.0, 1.0):
        g_oak.box(sx * 2.28 - 0.12, sx * 2.28 + 0.12, -1.58, 1.58, 1.90, 2.04, bevel=0.025, bevel_segs=1)

    # ------------------------------------------------------------------
    # B. Copper-Lined Planting Tray & Undulating Dark Organic Soil Bed (Z = 1.94 .. 2.44)
    # ------------------------------------------------------------------
    # Rolled beveled copper tray walls & inner base pan (X = -2.18..+2.18, Y = -1.38..+1.38)
    g_copper.box(-2.18, 2.18, -1.38, 1.38, 1.94, 2.04, bevel=0.015, bevel_segs=1)
    for sy in (-1.0, 1.0):
        g_copper.box(-2.18, 2.18, sy * 1.33 - 0.05, sy * 1.33 + 0.05, 2.02, 2.34, bevel=0.018, bevel_segs=1)
    for sx in (-1.0, 1.0):
        g_copper.box(sx * 2.13 - 0.05, sx * 2.13 + 0.05, -1.36, 1.36, 2.02, 2.34, bevel=0.018, bevel_segs=1)

    # Bumpy Multi-Frequency Dark Organic Loam Soil Surface strictly inside copper tray (|X|<=2.08, |Y|<=1.28)
    nx_sl, ny_sl = 18, 12
    soil_grid = []
    crown_mounds = ((-1.02, -0.06, 0.15), (0.06, 0.14, 0.19), (1.10, -0.08, 0.14))

    def _soil_z(x: float, y: float) -> float:
        tx = max(0.0, min(1.0, (x + 2.08) / 4.16))
        ty = max(0.0, min(1.0, (y + 1.28) / 2.56))
        edge_fade = (math.sin(math.pi * tx) * math.sin(math.pi * ty)) ** 0.72
        mound = 0.09 * edge_fade
        for cx_m, cy_m, h_m in crown_mounds:
            d2 = (x - cx_m) ** 2 + (y - cy_m) ** 2
            mound += h_m * math.exp(-d2 / 0.42) * edge_fade
        clods = (
            0.036 * math.sin(x * 3.4 + 0.6) * math.cos(y * 3.8 - 0.3)
            + 0.022 * math.sin(x * 7.8 - y * 6.4 + 1.1)
            + 0.014 * math.cos(x * 13.0 + y * 11.5)
        ) * edge_fade
        return 2.25 + mound + clods

    for iy in range(ny_sl + 1):
        ty = iy / ny_sl
        y = -1.28 + 2.56 * ty
        row = []
        for ix in range(nx_sl + 1):
            tx = ix / nx_sl
            x = -2.08 + 4.16 * tx
            row.append(g_soil.bm.verts.new((x, y, _soil_z(x, y))))
        soil_grid.append(row)
    for iy in range(ny_sl):
        for ix in range(nx_sl):
            try:
                g_soil.bm.faces.new(
                    (soil_grid[iy][ix], soil_grid[iy][ix + 1], soil_grid[iy + 1][ix + 1], soil_grid[iy + 1][ix])
                )
            except ValueError:
                pass

    # ------------------------------------------------------------------
    # C. Verdigris-Iron Gothic-Arched Glass Case, Pitched Hip-Roof & Hinged Vent Sash (Z = 2.02 .. 5.20)
    # ------------------------------------------------------------------
    hw, hd = 2.22, 1.42
    z_base, z_eave, z_ridge = 2.02, 4.16, 4.98
    ridge_hw = 0.80  # hip roof ridge length 1.60 along X!

    # Lower sill & upper eave perimeter verdigris-iron frame rails
    for z_rail in (z_base + 0.04, z_eave):
        g_iron.tube([(-hw, -hd, z_rail), (hw, -hd, z_rail), (hw, hd, z_rail), (-hw, hd, z_rail)], 0.044, segs=6, closed=True)

    # 4 Corner vertical iron mullions + intermediate bay mullions (3 bays front/back, 2 bays left/right)
    long_xs = (-hw, -hw / 3.0, hw / 3.0, hw)
    short_ys = (-hd, 0.0, hd)
    for x in long_xs:
        for sy in (-1.0, 1.0):
            g_iron.strut((x, sy * hd, z_base + 0.04), (x, sy * hd, z_eave), 0.040 if abs(x) > 2.0 else 0.028, 0.040 if abs(x) > 2.0 else 0.028, segs=6)
    for sx in (-1.0, 1.0):
        g_iron.strut((sx * hw, 0.0, z_base + 0.04), (sx * hw, 0.0, z_eave), 0.028, 0.028, segs=6)

    # Pointed Gothic Arch Tracery Headers inside every vertical bay (Z = 3.58 .. 4.14)
    def _add_gothic_arch_bay(p_left, p_right, z_spring, z_apex):
        v_l, v_r = Vector(p_left), Vector(p_right)
        span = (v_r - v_l).length
        mid = 0.5 * (v_l + v_r)
        # Left & right curved pointed-arch lancet ribs meeting at sharp Gothic apex
        for side_v in (v_l, v_r):
            pts_a = []
            for k in range(6):
                t = k / 5.0
                # Smooth parabolic arch curve toward apex
                p = side_v * (1.0 - t) + mid * t
                zz = z_spring + (z_apex - z_spring) * (math.sin(0.5 * math.pi * t) ** 0.82)
                pts_a.append((p.x, p.y, zz))
            g_iron.tube(pts_a, 0.022, segs=5, cap_ends=True)
        # Small burnished brass spandrel boss above the Gothic arch cusp
        g_brass.sphere((mid.x, mid.y, z_apex + 0.03), 0.040, u_segs=8, v_segs=6)

    for sy in (-1.0, 1.0):
        for i in range(3):
            _add_gothic_arch_bay((long_xs[i], sy * hd, 0.0), (long_xs[i + 1], sy * hd, 0.0), 3.60, 4.11)
    for sx in (-1.0, 1.0):
        for i in range(2):
            _add_gothic_arch_bay((sx * hw, short_ys[i], 0.0), (sx * hw, short_ys[i + 1], 0.0), 3.60, 4.11)

    # Pitched Hip-Roof Frame (4 corner hip rafters + intermediate glazing bars + ridge beam + brass cresting to Z=5.20!)
    g_iron.strut((-ridge_hw, 0.0, z_ridge), (ridge_hw, 0.0, z_ridge), 0.046, 0.046, segs=6)
    for sx in (-1.0, 1.0):
        r_pt = (sx * ridge_hw, 0.0, z_ridge)
        for sy in (-1.0, 1.0):
            g_iron.strut((sx * hw, sy * hd, z_eave), r_pt, 0.040, 0.038, segs=6)
        # Short end center hip glazing bar (note +X side uses hinged vent sash!)
        if sx < 0:
            g_iron.strut((sx * hw, 0.0, z_eave), r_pt, 0.026, 0.026, segs=6)
    for sy in (-1.0, 1.0):
        for x_bar in (-hw / 3.0, hw / 3.0):
            g_iron.strut((x_bar, sy * hd, z_eave), (x_bar * (ridge_hw / hw), 0.0, z_ridge), 0.026, 0.026, segs=6)

    # Victorian Pierced Burnished-Brass Roof Ridge Cresting & Twin Turned Ball Finials (reaching exact Z = 5.20!)
    g_brass.strut((-ridge_hw, 0.0, z_ridge + 0.12), (ridge_hw, 0.0, z_ridge + 0.12), 0.018, 0.018, segs=6)
    for ci in range(7):
        cx_c = -ridge_hw + 0.12 + ci * ((2.0 * ridge_hw - 0.24) / 6.0)
        g_brass.strut((cx_c, 0.0, z_ridge + 0.02), (cx_c, 0.0, z_ridge + 0.15), 0.014, 0.010, segs=5)
    for sx in (-1.0, 1.0):
        g_brass.lathe_z(
            sx * ridge_hw,
            0.0,
            [(0.055, z_ridge), (0.032, z_ridge + 0.07), (0.068, z_ridge + 0.14), (0.010, 5.20)],
            segs=10,
            cap_bottom=False,
            cap_top=False,
        )

    # Subdivided Clear Glass Wall & Hip-Roof Skylight Panes (`v4_arch_glass`)
    def _add_glass_quad(p00, p10, p11, p01, nx=2, ny=2):
        v00, v10, v11, v01 = Vector(p00), Vector(p10), Vector(p11), Vector(p01)
        grid = []
        for iy in range(ny + 1):
            ty = iy / ny
            row = []
            for ix in range(nx + 1):
                tx = ix / nx
                p = v00 * ((1 - tx) * (1 - ty)) + v10 * (tx * (1 - ty)) + v11 * (tx * ty) + v01 * ((1 - tx) * ty)
                row.append(g_glass.bm.verts.new(p))
            grid.append(row)
        for iy in range(ny):
            for ix in range(nx):
                try:
                    g_glass.bm.faces.new((grid[iy][ix], grid[iy][ix + 1], grid[iy + 1][ix + 1], grid[iy + 1][ix]))
                except ValueError:
                    pass

    # Front (-Y) and Back (+Y) glass walls + Left (-X) and Right (+X) glass walls
    _add_glass_quad((-hw, -hd, z_base + 0.06), (hw, -hd, z_base + 0.06), (hw, -hd, z_eave - 0.02), (-hw, -hd, z_eave - 0.02), nx=6, ny=3)
    _add_glass_quad((hw, hd, z_base + 0.06), (-hw, hd, z_base + 0.06), (-hw, hd, z_eave - 0.02), (hw, hd, z_eave - 0.02), nx=6, ny=3)
    _add_glass_quad((-hw, hd, z_base + 0.06), (-hw, -hd, z_base + 0.06), (-hw, -hd, z_eave - 0.02), (-hw, hd, z_eave - 0.02), nx=4, ny=3)
    _add_glass_quad((hw, -hd, z_base + 0.06), (hw, hd, z_base + 0.06), (hw, hd, z_eave - 0.02), (hw, -hd, z_eave - 0.02), nx=4, ny=3)

    # 3 Fixed Hip-Roof Skylight Slopes (-Y front, +Y back, -X left)
    _add_glass_quad((-hw, -hd, z_eave), (hw, -hd, z_eave), (ridge_hw, 0.0, z_ridge), (-ridge_hw, 0.0, z_ridge), nx=4, ny=2)
    _add_glass_quad((hw, hd, z_eave), (-hw, hd, z_eave), (-ridge_hw, 0.0, z_ridge), (ridge_hw, 0.0, z_ridge), nx=4, ny=2)
    _add_glass_quad((-hw, hd, z_eave), (-hw, -hd, z_eave), (-ridge_hw, 0.0, z_ridge), (-ridge_hw, 0.0, z_ridge + 1e-3), nx=2, ny=2)

    # Hinged Side Ventilation Sash on +X Roof Slope — Propped Open 24 deg on a Brass Stay-Rod!
    # Pivoted cleanly around top ridge point `(ridge_hw, 0.0, z_ridge)` rotating upward/outward around Y axis!
    piv = Vector((ridge_hw, 0.0, z_ridge))
    xf_vent = Matrix.Translation(piv) @ Matrix.Rotation(math.radians(-24.0), 4, "Y") @ Matrix.Translation(-piv)
    v_fl = xf_vent @ Vector((hw - 0.04, -hd + 0.14, z_eave + 0.03))
    v_fr = xf_vent @ Vector((hw - 0.04, hd - 0.14, z_eave + 0.03))
    v_top_l = xf_vent @ Vector((ridge_hw + 0.04, -0.18, z_ridge - 0.02))
    v_top_r = xf_vent @ Vector((ridge_hw + 0.04, 0.18, z_ridge - 0.02))
    g_iron.tube([tuple(v_fl), tuple(v_fr), tuple(v_top_r), tuple(v_top_l)], 0.030, segs=6, closed=True)
    _add_glass_quad(tuple(v_fl), tuple(v_fr), tuple(v_top_r), tuple(v_top_l), nx=2, ny=2)
    # Hinged Burnished-Brass Stay-Rod Propping Open the Ventilation Sash!
    v_mid_sash = 0.5 * (v_fl + v_fr)
    g_brass.strut((hw - 0.02, 0.0, z_eave + 0.02), tuple(v_mid_sash), 0.020, 0.018, segs=6)

    # ------------------------------------------------------------------
    # D. Lush Delicate Curved Pinnate Fern Fronds, Velvety Moss Tufts & Dark Pebbles (Strictly Inside Glass!)
    # ------------------------------------------------------------------
    # 12 Compact, Irregular, Knobby Velvety Emerald Moss Hummocks clustered tightly around fern crowns
    moss_tufts = [
        (-1.24, -0.26, 0.28, 0.24, 0.16),
        (-0.92, -0.02, 0.30, 0.25, 0.22),
        (-1.12, 0.22, 0.24, 0.22, 0.15),
        (-0.74, -0.28, 0.22, 0.19, 0.13),
        (0.06, 0.18, 0.34, 0.28, 0.25),
        (-0.24, -0.08, 0.26, 0.23, 0.17),
        (0.36, -0.04, 0.26, 0.22, 0.18),
        (0.12, 0.44, 0.24, 0.20, 0.15),
        (1.08, -0.14, 0.30, 0.25, 0.20),
        (1.32, 0.14, 0.25, 0.21, 0.15),
        (0.84, 0.18, 0.23, 0.20, 0.14),
        (1.24, -0.38, 0.22, 0.18, 0.13),
    ]
    for idx_m, (mx, my, rx, ry, rz) in enumerate(moss_tufts):
        nm_u, nm_v = 10, 4
        m_rings = []
        for iv in range(nm_v + 1):
            tv = iv / nm_v
            phi = 0.5 * math.pi * tv
            rr_f = math.cos(phi)
            ring = []
            for iu in range(nm_u):
                a = 2.0 * math.pi * (iu / nm_u)
                wob = 1.0 + 0.24 * math.sin(3.0 * a + idx_m * 1.4) + 0.12 * math.cos(5.0 * a - idx_m * 0.9)
                x = max(-1.92, min(1.92, mx + rx * rr_f * wob * math.cos(a)))
                y = max(-1.12, min(1.12, my + ry * rr_f * wob * math.sin(a)))
                knobby = 0.022 * math.sin(4.0 * a + idx_m) * math.sin(math.pi * tv)
                # Hug exact soil contour underneath so cushions never bury or float!
                z_surf = _soil_z(x, y) - 0.025 + rz * (math.sin(phi) ** 0.85) + knobby
                ring.append((x, y, z_surf))
            m_rings.append(ring)
        g_moss.loft_rings(m_rings, cap_start=False, cap_end=True)

    # 12 Sculptural Wet Dark River Pebbles nestled naturally along bare loam & moss borders
    pebble_specs = [
        (-0.56, -0.58, 0.16, 0.11, 0.09, 0.3),
        (-0.38, -0.48, 0.10, 0.08, 0.07, 1.1),
        (0.58, -0.54, 0.14, 0.10, 0.08, -0.5),
        (0.76, -0.44, 0.09, 0.07, 0.06, 0.9),
        (-1.54, -0.64, 0.13, 0.10, 0.08, 0.6),
        (-1.42, 0.62, 0.14, 0.11, 0.08, -0.8),
        (1.54, -0.58, 0.15, 0.11, 0.09, 0.4),
        (1.48, 0.56, 0.12, 0.09, 0.07, 1.4),
        (0.08, -0.68, 0.15, 0.12, 0.08, -0.2),
        (-0.18, 0.72, 0.16, 0.12, 0.09, 0.7),
        (0.46, 0.68, 0.11, 0.08, 0.07, -1.0),
        (-0.74, 0.56, 0.13, 0.09, 0.07, 0.2),
    ]
    for px_r, py_r, rx_p, ry_p, rz_p, rot_p in pebble_specs:
        c_p, s_p = math.cos(rot_p), math.sin(rot_p)
        z_peb = _soil_z(px_r, py_r) + 0.01
        p_rings = []
        for iv in range(4):
            phi = math.radians(-18.0 + 36.0 * iv)
            rr_f = math.cos(phi)
            zz = z_peb + rz_p * math.sin(phi)
            ring = []
            for iu in range(8):
                a = 2.0 * math.pi * (iu / 8.0)
                lx = rx_p * rr_f * math.cos(a) * (1.0 + 0.12 * math.sin(3.0 * a + rot_p))
                ly = ry_p * rr_f * math.sin(a)
                wx = max(-1.94, min(1.94, px_r + lx * c_p - ly * s_p))
                wy = max(-1.14, min(1.14, py_r + lx * s_p + ly * c_p))
                ring.append((wx, wy, zz))
            p_rings.append(ring)
        g_pebbles.loft_rings(p_rings, cap_start=False, cap_end=True)

    # 18 Finely Detailed Gracefully Curved Pinnate Fern Fronds (slender rachis + 9 pairs of curved 2-segment lance pinnae!)
    def _clamp_in_case(v_in):
        return Vector((max(-1.95, min(1.95, v_in.x)), max(-1.15, min(1.15, v_in.y)), max(2.34, min(3.96, v_in.z))))

    rosettes = [
        (-1.02, -0.06, _soil_z(-1.02, -0.06) + 0.02, 6, 1.06, 0.92),
        (0.06, 0.14, _soil_z(0.06, 0.14) + 0.02, 7, 1.38, 1.08),
        (1.10, -0.08, _soil_z(1.10, -0.08) + 0.02, 5, 1.00, 0.86),
    ]
    for rx_c, ry_c, rz_c, n_fronds, h_max, r_reach in rosettes:
        # 2 Curled Spiral Fiddlehead Shoots emerging from each rosette center
        for fh_i in range(2):
            fa = rx_c * 2.1 + fh_i * 2.8
            fca, fsa = math.cos(fa), math.sin(fa)
            f_pts = []
            for fk in range(8):
                ft = fk / 7.0
                if ft < 0.55:
                    f_pts.append((rx_c + 0.06 * fca * ft, ry_c + 0.06 * fsa * ft, rz_c + 0.36 * (ft / 0.55)))
                else:
                    # Tight botanical fiddlehead curl at apex
                    ct = (ft - 0.55) / 0.45
                    ang_c = math.pi * 1.45 * ct
                    rc = 0.075 * (1.0 - 0.55 * ct)
                    f_pts.append((
                        rx_c + (0.04 + rc * (1.0 - math.cos(ang_c))) * fca,
                        ry_c + (0.04 + rc * (1.0 - math.cos(ang_c))) * fsa,
                        rz_c + 0.36 + rc * math.sin(ang_c),
                    ))
            g_ferns.tube(f_pts, [0.014 * (1.0 - 0.4 * (k / 7.0)) for k in range(8)], segs=4, cap_ends=True)

        for fi in range(n_fronds):
            ang = 2.0 * math.pi * (fi / n_fronds) + rx_c * 1.3 + 0.25
            ca, sa = math.cos(ang), math.sin(ang)
            nx_p, ny_p = -sa, ca
            tier = 0.74 + 0.26 * ((fi % 3) / 2.0)
            fh = h_max * tier
            fr = r_reach * (0.76 + 0.24 * ((fi + 1) % 2))
            # Graceful 9-station sweeping S-arch rachis stem
            n_seg = 9
            stem_pts = []
            for k in range(n_seg + 1):
                t = k / n_seg
                rad_d = fr * (t ** 0.90)
                zz = rz_c + fh * (1.26 * math.sin(0.64 * math.pi * t) - 0.28 * (t ** 2.3))
                stem_pts.append(_clamp_in_case(Vector((rx_c + ca * rad_d, ry_c + sa * rad_d, zz))))
            g_ferns.tube(
                [tuple(p) for p in stem_pts],
                [0.013 * (1.0 - 0.72 * (k / n_seg)) for k in range(n_seg + 1)],
                segs=4,
                cap_ends=True,
            )

            # 9 Pairs of Slender Gracefully Curved 2-Segment Lance-Shaped Pinnae along each frond!
            for k in range(1, n_seg + 1):
                t = k / n_seg
                p_cur = stem_pts[k]
                tang = (stem_pts[k] - stem_pts[k - 1]).normalized()
                # Authentic fern lanceolate envelope (longest at t~0.42, tapering smoothly to delicate tip!)
                pinna_len = 0.29 * (math.sin(math.pi * (0.08 + 0.88 * t)) ** 0.68) * (1.0 - 0.20 * t)
                pinna_w = 0.042 * (1.0 - 0.38 * t)
                if pinna_len < 0.035:
                    continue
                for side in (-1.0, 1.0):
                    lat = Vector((nx_p * side, ny_p * side, 0.0))
                    # Sweep gracefully forward & arch gently downward at mid + tip (2-segment curved lance blade!)
                    d1 = (lat * 0.86 + tang * 0.46 + Vector((0.0, 0.0, -0.06))).normalized()
                    d2 = (lat * 0.78 + tang * 0.54 + Vector((0.0, 0.0, -0.28))).normalized()
                    p_m1 = p_cur + d1 * (pinna_len * 0.48)
                    p_tip = p_m1 + d2 * (pinna_len * 0.54)
                    # Base-to-mid quad + mid-to-tip tapered point (curved lance silhouette, zero boxy triangles!)
                    vb_a = g_ferns.bm.verts.new(_clamp_in_case(p_cur + tang * (pinna_w * 0.42)))
                    vb_b = g_ferns.bm.verts.new(_clamp_in_case(p_cur - tang * (pinna_w * 0.42)))
                    vm_a = g_ferns.bm.verts.new(_clamp_in_case(p_m1 + tang * pinna_w + Vector((0.0, 0.0, 0.008))))
                    vm_b = g_ferns.bm.verts.new(_clamp_in_case(p_m1 - tang * pinna_w + Vector((0.0, 0.0, 0.008))))
                    vt_tip = g_ferns.bm.verts.new(_clamp_in_case(p_tip))
                    try:
                        g_ferns.bm.faces.new((vb_b, vb_a, vm_a, vm_b))
                        g_ferns.bm.faces.new((vm_b, vm_a, vt_tip))
                    except ValueError:
                        pass

    return _finalize_cad_assembly(
        [g_oak, g_iron, g_brass, g_copper, g_glass, g_soil, g_pebbles, g_moss, g_ferns],
        collection=collection,
        location=location,
        yaw_deg=yaw_deg,
        scale=scale,
    )


# ---------------------------------------------------------------------------
# Public Registry & Dispatcher
# ---------------------------------------------------------------------------

CAD_HERO_BUILDERS: dict[str, Callable[..., list]] = {
    "exo_rover_6x6": build_cad_exo_rover,
    "crystalline_containment_core": build_cad_crystalline_containment,
    "sci_fi_console": build_cad_sci_fi_console,
    "cryo_rack": build_cad_cryo_rack,
    "celestial_armillary_orrery": build_cad_celestial_armillary_orrery,
    "gothic_library_chandelier": build_cad_gothic_chandelier,
    "botanical_terrarium_case": build_cad_botanical_terrarium,
}


def build_cad_hero_prop(
    kind: str,
    name: str,
    location: tuple[float, float, float],
    yaw_deg: float,
    mats: dict[str, Any],
    collection,
    scale: float = 1.0,
) -> list:
    """Dispatch a Tier-2 Precision Blender Hard-Surface CAD hero prop by canonical `kind`."""
    key = str(kind or "").strip().lower()
    builder = CAD_HERO_BUILDERS.get(key)
    if builder is None:
        valid = ", ".join(sorted(CAD_HERO_BUILDERS.keys()))
        raise ValueError(f"Unknown CAD hero prop kind '{kind}'. Valid kinds: {valid}")
    return builder(
        name=name,
        location=location,
        yaw_deg=yaw_deg,
        mats=mats,
        collection=collection,
        scale=scale,
    )
