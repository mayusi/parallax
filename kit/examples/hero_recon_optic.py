"""hero_recon_optic.py — Track B5 Hero #1: Parallax MK-IV Modular Field Recon Optic.

100% original MIT-safe hard-surface / compound-curved portfolio hero asset built
from scratch using the first-class `rbx.Asset` v4 Authoring API:
  - Compound-curved optical chassis (`a.patch_loft`) + 4 armored outer shroud
    panels with real 1.4 mm panel gaps & holding bevels (`a.panel_on_shell`)
  - Machined multi-step objective lens barrel + ribbed rubber focus collar +
    recessed multi-coated emerald/cyan meniscus glass + slanted sunshade hood +
    flip-up hood hinge latch (`a.kitbash("hinge_latch", ...)`)
  - Top MIL-STD modular mounting rail (`a.kitbash("rail_segment", kind="picatinny")`)
  - Side louvered cooling vent grille (`a.kitbash("vent_grille", ...)`) and
    vertical extruded heatsink fin array (`a.kitbash("heatsink_fin_array", ...)`)
  - Armored rear eyepiece + telemetry bay with USB-C (`a.kitbash("connector_port", kind="usb_c")`),
    power barrel (`kind="power_barrel"`), and emissive cyan status LED
  - Braided external sensor cable with 2 collars & bolted end flanges (`a.kitbash("pipe_run", ...)`)
  - Under-slung laser rangefinder pod + tripod mount base with clean boolean
    indexing slot (`a.boolean_clean`) + side accent trim (`a.tapered_ribbon`)
  - 8 instanced recessed socket-head fasteners (`a.kitbash("fastener", kind="socket")`)
    collapsed onto 1 shared master UV island via `a.atlas_consolidate()`

Runs full verification (`audit_topology`, `atlas_consolidate`, `make_lods`,
`make_collision`) and optionally renders a 4-panel studio presentation sheet
(Cycles Beauty Front 3/4, Cycles Beauty Rear/Side 3/4, Clean Quad Wireframe over
Clay, Topology Quality Heatmap + live metrics banner).
"""

from __future__ import annotations

import json
import math
import os
import sys
import tempfile

import numpy as np

_HERE = os.path.dirname(os.path.abspath(__file__))
_BLENDER_DIR = os.path.abspath(os.path.join(_HERE, "..", "blender"))
if _BLENDER_DIR not in sys.path:
    sys.path.insert(0, _BLENDER_DIR)


# ---------------------------------------------------------------------------
# Procedural Studio PBR Materials (Cycles + Eevee + Blender 5.2 Principled)
# ---------------------------------------------------------------------------


def _make_pbr_material(
    name: str,
    base_color: tuple[float, float, float],
    metallic: float = 0.0,
    roughness: float = 0.45,
    coat_weight: float = 0.0,
    coat_roughness: float = 0.05,
    emission_color: tuple[float, float, float] | None = None,
    emission_strength: float = 0.0,
    bump_scale: float = 0.0,
    bump_strength: float = 0.0,
    ior: float = 1.45,
):
    import bpy  # noqa: PLC0415

    mat = bpy.data.materials.new(name=name)
    if mat.node_tree is None:
        mat.use_nodes = True
    nt = mat.node_tree
    nt.nodes.clear()

    out = nt.nodes.new("ShaderNodeOutputMaterial")
    bsdf = nt.nodes.new("ShaderNodeBsdfPrincipled")
    bsdf.inputs["Base Color"].default_value = (*base_color, 1.0)
    bsdf.inputs["Metallic"].default_value = float(metallic)
    bsdf.inputs["Roughness"].default_value = float(roughness)
    if "IOR" in bsdf.inputs:
        bsdf.inputs["IOR"].default_value = float(ior)
    if "Coat Weight" in bsdf.inputs and coat_weight > 0.0:
        bsdf.inputs["Coat Weight"].default_value = float(coat_weight)
        bsdf.inputs["Coat Roughness"].default_value = float(coat_roughness)
    if emission_color is not None and emission_strength > 0.0:
        if "Emission Color" in bsdf.inputs:
            bsdf.inputs["Emission Color"].default_value = (*emission_color, 1.0)
        if "Emission Strength" in bsdf.inputs:
            bsdf.inputs["Emission Strength"].default_value = float(emission_strength)

    if bump_scale > 0.0 and bump_strength > 0.0:
        tc = nt.nodes.new("ShaderNodeTexCoord")
        noise = nt.nodes.new("ShaderNodeTexNoise")
        noise.inputs["Scale"].default_value = float(bump_scale)
        noise.inputs["Detail"].default_value = 6.0
        noise.inputs["Roughness"].default_value = 0.65
        bump = nt.nodes.new("ShaderNodeBump")
        bump.inputs["Strength"].default_value = float(bump_strength)
        bump.inputs["Distance"].default_value = 0.0005
        nt.links.new(tc.outputs["Object"], noise.inputs["Vector"])
        nt.links.new(noise.outputs["Fac"], bump.inputs["Height"])
        nt.links.new(bump.outputs["Normal"], bsdf.inputs["Normal"])
        # Subtle roughness micro-variation from the same procedural grain
        mr = nt.nodes.new("ShaderNodeMapRange")
        mr.inputs["From Min"].default_value = 0.25
        mr.inputs["From Max"].default_value = 0.75
        mr.inputs["To Min"].default_value = max(0.04, float(roughness) - 0.06)
        mr.inputs["To Max"].default_value = min(0.95, float(roughness) + 0.06)
        nt.links.new(noise.outputs["Fac"], mr.inputs["Value"])
        nt.links.new(mr.outputs["Result"], bsdf.inputs["Roughness"])

    nt.links.new(bsdf.outputs["BSDF"], out.inputs["Surface"])
    return mat


def _build_materials(asset) -> dict:
    mats = {
        "gunmetal": _make_pbr_material(
            "Recon_Gunmetal",
            base_color=(0.13, 0.15, 0.18),
            metallic=0.86,
            roughness=0.33,
            coat_weight=0.12,
            coat_roughness=0.22,
            bump_scale=280.0,
            bump_strength=0.04,
        ),
        "polymer": _make_pbr_material(
            "Recon_Polymer",
            base_color=(0.065, 0.072, 0.080),
            metallic=0.04,
            roughness=0.50,
            bump_scale=420.0,
            bump_strength=0.06,
        ),
        "rubber": _make_pbr_material(
            "Recon_Rubber",
            base_color=(0.032, 0.035, 0.039),
            metallic=0.0,
            roughness=0.72,
            bump_scale=520.0,
            bump_strength=0.09,
        ),
        "titanium": _make_pbr_material(
            "Recon_Titanium",
            base_color=(0.56, 0.59, 0.62),
            metallic=0.94,
            roughness=0.24,
            bump_scale=240.0,
            bump_strength=0.03,
        ),
        "accent_bronze": _make_pbr_material(
            "Recon_AccentBronze",
            base_color=(0.36, 0.27, 0.17),
            metallic=0.78,
            roughness=0.30,
            coat_weight=0.15,
            coat_roughness=0.18,
            bump_scale=260.0,
            bump_strength=0.03,
        ),
        "lens_glass": _make_pbr_material(
            "Recon_OpticalGlass",
            base_color=(0.02, 0.36, 0.34),
            metallic=0.42,
            roughness=0.04,
            coat_weight=1.0,
            coat_roughness=0.02,
            ior=1.54,
        ),
        "lens_ruby": _make_pbr_material(
            "Recon_LaserRuby",
            base_color=(0.45, 0.03, 0.05),
            metallic=0.40,
            roughness=0.05,
            coat_weight=1.0,
            coat_roughness=0.02,
            ior=1.52,
        ),
        "led_cyan": _make_pbr_material(
            "Recon_StatusLED",
            base_color=(0.08, 0.90, 0.78),
            metallic=0.0,
            roughness=0.12,
            emission_color=(0.08, 0.96, 0.84),
            emission_strength=6.0,
        ),
    }
    for k, m in mats.items():
        asset.mats[k] = {"mat": m}
    return mats


# ---------------------------------------------------------------------------
# Clean All-Quad Loft & Cap Helpers
# ---------------------------------------------------------------------------


def _sync_mesh_seams_and_wn(obj, sharp_deg: float = 28.0, explicit_sharp_deg: float = 42.0, add_wn: bool = True):
    """Ensure 100% sharp<->UV seam sync, smooth shading, and WeightedNormal(keep_sharp=True)."""
    import bmesh  # noqa: PLC0415

    bm = bmesh.new()
    bm.from_mesh(obj.data)
    bmesh.ops.recalc_face_normals(bm, faces=bm.faces)
    bm.normal_update()
    for f in bm.faces:
        f.smooth = True
    sharp_rad = math.radians(float(sharp_deg))
    explicit_rad = math.radians(float(explicit_sharp_deg))
    for e in bm.edges:
        ang = e.calc_face_angle(0.0) if len(e.link_faces) == 2 else 0.0
        if (not e.smooth) or (len(e.link_faces) == 2 and ang >= sharp_rad):
            e.seam = True
            if ang >= explicit_rad or not e.smooth:
                e.smooth = False
        else:
            e.smooth = True
    bm.to_mesh(obj.data)
    bm.free()
    if len(obj.data.polygons):
        obj.data.polygons.foreach_set("use_smooth", [True] * len(obj.data.polygons))
    obj.data.update()

    if add_wn and not any(m.type == "WEIGHTED_NORMAL" for m in obj.modifiers):
        wn = obj.modifiers.new("WeightedNormal", "WEIGHTED_NORMAL")
        wn.mode = "FACE_AREA"
        wn.weight = 50
        wn.keep_sharp = True
    return obj


def _cap_open_loft_rings(obj, cap_start: bool = True, cap_end: bool = True):
    """Close the open boundary loop(s) of a patch_loft tube with 100%-quad chord-strip caps."""
    import bmesh  # noqa: PLC0415
    import rbx_assembly as RA  # noqa: PLC0415

    bm = bmesh.new()
    bm.from_mesh(obj.data)
    uv_layer = bm.loops.layers.uv.active or bm.loops.layers.uv.new("UVMap")

    # Find boundary edge loops ordered around each open end.
    b_edges = [e for e in bm.edges if len(e.link_faces) == 1]
    adj = {}
    for e in b_edges:
        u, v = e.verts[0], e.verts[1]
        adj.setdefault(u, []).append(v)
        adj.setdefault(v, []).append(u)

    visited = set()
    loops = []
    for start in adj:
        if start in visited:
            continue
        ring = [start]
        visited.add(start)
        cur = start
        while True:
            nbs = [nb for nb in adj.get(cur, ()) if nb not in visited]
            if not nbs:
                break
            nxt = nbs[0]
            ring.append(nxt)
            visited.add(nxt)
            cur = nxt
        if len(ring) >= 4 and len(ring) % 2 == 0:
            loops.append(ring)

    # Sort loops by average Y coordinate so start = front (-Y), end = rear (+Y)
    loops.sort(key=lambda r: sum(v.co.y for v in r) / len(r))
    targets = []
    if len(loops) == 1:
        targets = loops
    elif len(loops) >= 2:
        if cap_start:
            targets.append(loops[0])
        if cap_end:
            targets.append(loops[-1])

    for ring in targets:
        n = len(ring)
        for a, b, c, d in RA._quad_cap_indices(n):
            try:
                f = bm.faces.new((ring[a], ring[b], ring[c], ring[d]))
                f.smooth = True
                for lp in f.loops:
                    lp[uv_layer].uv = (0.5, 0.5)
            except ValueError:
                pass

    bmesh.ops.recalc_face_normals(bm, faces=bm.faces)
    bm.normal_update()
    bm.to_mesh(obj.data)
    bm.free()
    obj.data.update()
    return _sync_mesh_seams_and_wn(obj)


def _hull_section_ring(y: float, rx: float, rz_top: float, rz_bot: float, cz: float = 0.056, seg: int = 16, shoulder_sq: float = 0.22):
    """Sculpted armored electro-optical hull cross-section in XZ at longitudinal station `y`."""
    ang = np.linspace(0.0, 2.0 * math.pi, seg, endpoint=False)
    pts = []
    for a in ang:
        ca, sa = math.cos(a), math.sin(a)
        # Squircle-blended superellipse for crisp industrial armored bevels + smooth compound curves
        p = 2.0 + 1.4 * shoulder_sq
        sx = math.copysign(abs(ca) ** (2.0 / p), ca)
        sz = math.copysign(abs(sa) ** (2.0 / p), sa)
        # Subtle armored waist pinch near the bottom flanks
        rz = rz_top if sz >= 0.0 else rz_bot
        width_mod = 1.0 - (0.08 * (1.0 - abs(sz)) if sz < -0.15 else 0.0)
        pts.append((rx * sx * width_mod, float(y), cz + rz * sz))
    return pts


def _circle_y_section(y: float, radius: float, cz: float = 0.056, cx: float = 0.0, seg: int = 16, flute_amp: float = 0.0, flute_count: int = 16):
    """Circular or fluted radial cross-section in XZ centered at (cx, y, cz)."""
    ang = np.linspace(0.0, 2.0 * math.pi, seg, endpoint=False)
    pts = []
    for i, a in enumerate(ang):
        r = radius
        if flute_amp > 0.0:
            r += flute_amp * (1.0 if (i % 2 == 0) else -1.0)
        pts.append((cx + r * math.cos(a), float(y), cz + r * math.sin(a)))
    return pts


def _rect_chamfer_section_y(y: float, hx: float, z_lo: float, z_hi: float, ch: float, cx: float = 0.0):
    """8-vertex chamfered rectangle section in XZ at station `y`."""
    c = min(ch, hx * 0.35, (z_hi - z_lo) * 0.35)
    return [
        (cx - hx + c, y, z_lo),
        (cx + hx - c, y, z_lo),
        (cx + hx, y, z_lo + c),
        (cx + hx, y, z_hi - c),
        (cx + hx - c, y, z_hi),
        (cx - hx + c, y, z_hi),
        (cx - hx, y, z_hi - c),
        (cx - hx, y, z_lo + c),
    ]


# ---------------------------------------------------------------------------
# Hero Model Assembly
# ---------------------------------------------------------------------------


def build_hero_recon_optic(
    name: str = "parallax_recon_optic",
    run_pipeline: bool = True,
    render_sheet_path: str | None = None,
    out_dir: str | None = None,
    cycles_samples: int = 24,
    panel_res: int = 720,
) -> dict:
    """Build the complete Modular Field Recon Optic hero model via `rbx.Asset` v4 API."""
    import bmesh  # noqa: PLC0415
    import bpy  # noqa: PLC0415
    import rbx  # noqa: PLC0415
    import rbx_assembly as RA  # noqa: PLC0415

    # 1. Create v4 rbx.Asset in meters
    a = rbx.Asset(name, wipe=True, stage="master", quality="hero")
    a.v4_unit_scale = "meters"
    _build_materials(a)

    cz = 0.056  # Optical centerline height (56 mm above Z=0 floor)

    # ------------------------------------------------------------------
    # A. Compound-Curved Optical Chassis Core (`a.patch_loft`)
    # ------------------------------------------------------------------
    hull_stations = [
        # (y,     rx,     rz_top, rz_bot, shoulder_sq)
        (-0.058, 0.0275, 0.0275, 0.0265, 0.12),
        (-0.053, 0.0320, 0.0305, 0.0285, 0.32),
        (-0.042, 0.0355, 0.0325, 0.0305, 0.52),
        (-0.022, 0.0365, 0.0335, 0.0310, 0.60),
        (0.004,  0.0350, 0.0328, 0.0298, 0.58),
        (0.032,  0.0355, 0.0325, 0.0302, 0.56),
        (0.052,  0.0330, 0.0305, 0.0295, 0.44),
        (0.062,  0.0285, 0.0265, 0.0265, 0.28),
        (0.065,  0.0245, 0.0235, 0.0235, 0.16),
    ]
    chassis_sections = [_hull_section_ring(y, rx, rzt, rzb, cz=cz, seg=16, shoulder_sq=sq) for y, rx, rzt, rzb, sq in hull_stations]
    chassis = a.patch_loft("ChassisCore", chassis_sections, closed_u=True, mat="polymer")
    _cap_open_loft_rings(chassis, cap_start=True, cap_end=True)

    # Smooth hidden guide shell for compound-curved armor shroud projection (`a.panel_on_shell`)
    guide_sections = [_hull_section_ring(y, rx + 0.0008, rzt + 0.0008, rzb + 0.0008, cz=cz, seg=16, shoulder_sq=sq) for y, rx, rzt, rzb, sq in hull_stations[1:-1]]
    guide_shell = a.patch_loft("_ShroudGuideShell", guide_sections, closed_u=True, subdiv_levels=1, register=False)
    guide_shell.hide_render = True
    guide_shell.hide_viewport = True

    # ------------------------------------------------------------------
    # B. 4 Compound-Curved Armored Outer Shroud Panels (`a.panel_on_shell`)
    # ------------------------------------------------------------------
    # UV parameter on patch_loft: u in [0, 1] wraps angle 0..2pi (0=+X right, 0.25=+Z top, 0.50=-X left, 0.75=-Z bot)
    # v in [0, 1] runs front (-Y) -> rear (+Y).
    shroud_defs = [
        ("ShroudUpperRight", ((0.06, 0.08), (0.21, 0.90)), "gunmetal", 3.2, 0.65),
        ("ShroudUpperLeft",  ((0.29, 0.08), (0.44, 0.90)), "gunmetal", 3.2, 0.65),
        ("ShroudCheekRight", ((0.81, 0.14), (0.95, 0.86)), "accent_bronze", 2.6, 0.55),
        ("ShroudCheekLeft",  ((0.55, 0.14), (0.69, 0.86)), "accent_bronze", 2.6, 0.55),
    ]
    for pname, uv_rect, pmat, thk, bev in shroud_defs:
        p_obj = a.panel_on_shell(
            pname,
            guide_shell,
            uv_rect,
            mat=pmat,
            thickness_mm=thk,
            bevel_mm=bev,
            unit_scale="meters",
            gap_mm=1.4,
            grid_res=6,
        )
        _sync_mesh_seams_and_wn(p_obj, sharp_deg=28.0)

    # ------------------------------------------------------------------
    # C. Machined Multi-Step Objective Barrel + Focus Knurl Ring + Lens + Sunshade Hood
    # ------------------------------------------------------------------
    barrel_steps = [
        (-0.054, 0.0315),
        (-0.057, 0.0326),
        (-0.062, 0.0326),
        (-0.064, 0.0300),
        (-0.084, 0.0300),
        (-0.086, 0.0312),
        (-0.094, 0.0312),
        (-0.096, 0.0294),
        (-0.106, 0.0294),
        (-0.107, 0.0282),
        (-0.107, 0.0252),
        (-0.105, 0.0246),
        (-0.092, 0.0242),
        (-0.090, 0.0228),
    ]
    barrel_secs = [_circle_y_section(y, r, cz=cz, seg=16) for y, r in barrel_steps]
    barrel = a.patch_loft("ObjectiveBarrel", barrel_secs, closed_u=True, mat="gunmetal")
    _cap_open_loft_rings(barrel, cap_start=True, cap_end=True)

    # Anodized bronze optical accent band around the objective barrel step
    accent_ring_secs = [
        _circle_y_section(-0.0865, 0.0308, cz=cz, seg=16),
        _circle_y_section(-0.0872, 0.0319, cz=cz, seg=16),
        _circle_y_section(-0.0902, 0.0319, cz=cz, seg=16),
        _circle_y_section(-0.0909, 0.0308, cz=cz, seg=16),
    ]
    accent_ring = a.patch_loft("ObjectiveAccentRing", accent_ring_secs, closed_u=True, mat="accent_bronze")
    _cap_open_loft_rings(accent_ring, cap_start=True, cap_end=True)

    # Tactile ribbed rubberized focus collar (32 verts -> 16 crisp alternating grip flutes!)
    focus_secs = [
        _circle_y_section(-0.0645, 0.0302, cz=cz, seg=32, flute_amp=0.0),
        _circle_y_section(-0.0660, 0.0322, cz=cz, seg=32, flute_amp=0.0010),
        _circle_y_section(-0.0820, 0.0322, cz=cz, seg=32, flute_amp=0.0010),
        _circle_y_section(-0.0835, 0.0302, cz=cz, seg=32, flute_amp=0.0),
    ]
    focus_ring = a.patch_loft("FocusKnurlRing", focus_secs, closed_u=True, mat="rubber")
    _sync_mesh_seams_and_wn(focus_ring, sharp_deg=26.0)

    # Recessed convex meniscus coated emerald/cyan objective optical lens
    lens_secs = [
        _circle_y_section(-0.0905, 0.0242, cz=cz, seg=16),
        _circle_y_section(-0.0932, 0.0212, cz=cz, seg=16),
        _circle_y_section(-0.0956, 0.0145, cz=cz, seg=16),
        _circle_y_section(-0.0970, 0.0068, cz=cz, seg=16),
    ]
    obj_lens = a.patch_loft("ObjectiveLens", lens_secs, closed_u=True, mat="lens_glass")
    _cap_open_loft_rings(obj_lens, cap_start=True, cap_end=True)

    # Slanted cutaway tactical sunshade hood (longer over top crown, sloped back below)
    def _hood_ring(y_base: float, slant: float, rad: float, seg: int = 16):
        ang = np.linspace(0.0, 2.0 * math.pi, seg, endpoint=False)
        return [(rad * math.cos(th), y_base - slant * max(-0.4, math.sin(th)), cz + rad * math.sin(th)) for th in ang]

    hood_secs = [
        _hood_ring(-0.098, 0.000, 0.0282, 16),
        _hood_ring(-0.098, 0.000, 0.0318, 16),
        _hood_ring(-0.115, 0.011, 0.0322, 16),
        _hood_ring(-0.116, 0.011, 0.0312, 16),
        _hood_ring(-0.116, 0.011, 0.0286, 16),
        _hood_ring(-0.115, 0.011, 0.0280, 16),
    ]
    hood = a.patch_loft("LensHoodSunshade", hood_secs, closed_u=True, closed_v=True, mat="gunmetal")
    _sync_mesh_seams_and_wn(hood, sharp_deg=28.0)

    # Flip-up hood hinge latch at 12 o'clock on barrel collar (`a.kitbash("hinge_latch")`)
    a.kitbash(
        "hinge_latch",
        "HoodHingeLatch",
        width_mm=20.0,
        barrel_radius_mm=3.0,
        mat="titanium",
        pos=(0.0, -0.095, cz + 0.0325),
        rot=(0.0, 0.0, 0.0),
    )

    # ------------------------------------------------------------------
    # D. Top Modular Picatinny Mounting Rail & Riser Saddle Bridge
    # ------------------------------------------------------------------
    bridge_bm = bmesh.new()
    RA._add_chamfered_box(bridge_bm, 0.0, 0.0, cz + 0.0322, 0.025, 0.088, 0.0085, chamfer=0.0016)
    bridge = RA._finalize_kitbash_mesh(
        bridge_bm,
        name="TopRailBridge",
        kind="custom_bridge",
        unit_scale="meters",
        params={},
        collection=a.collection,
        lod_metadata=False,
    )
    a._v4_register_part(bridge, mat="polymer", group="main")

    a.kitbash(
        "rail_segment",
        "TopPicatinnyRail",
        kind="picatinny",
        slots=7,
        mat="gunmetal",
        pos=(0.0, 0.0, cz + 0.0355),
        rot=(0.0, 0.0, 90.0),
    )

    # ------------------------------------------------------------------
    # E. Side Cooling Vent Grille (+X), Extruded Heatsink (-X), & Rotary Gain Turret
    # ------------------------------------------------------------------
    a.kitbash(
        "vent_grille",
        "SideVentGrille",
        width_mm=52.0,
        height_mm=20.0,
        louver_count=6,
        frame_mm=3.0,
        mat="gunmetal",
        pos=(0.0362, 0.003, cz + 0.001),
        rot=(0.0, 0.0, -90.0),
    )

    a.kitbash(
        "heatsink_fin_array",
        "SideHeatsink",
        width_mm=44.0,
        depth_mm=20.0,
        height_mm=8.5,
        fin_count=7,
        mat="titanium",
        pos=(-0.0342, 0.005, cz + 0.001),
        rot=(90.0, 0.0, -90.0),
    )

    # Precision rotary mode/gain turret on upper-right flank
    turret_secs = [
        _circle_y_section(0.0, 0.0112, cz=0.0, seg=16),
        _circle_y_section(0.003, 0.0112, cz=0.0, seg=16),
        _circle_y_section(0.004, 0.0098, cz=0.0, seg=16),
        _circle_y_section(0.006, 0.0108, cz=0.0, seg=16),
        _circle_y_section(0.012, 0.0108, cz=0.0, seg=16),
        _circle_y_section(0.0135, 0.0092, cz=0.0, seg=16),
    ]
    turret = a.patch_loft(
        "GainSelectorTurret",
        turret_secs,
        closed_u=True,
        mat="titanium",
        pos=(0.029, -0.028, cz + 0.023),
        rot=(0.0, 42.0, -90.0),
    )
    _cap_open_loft_rings(turret, cap_start=True, cap_end=True)

    # ------------------------------------------------------------------
    # F. Armored Rear Eyepiece, Ocular Glass, Telemetry I/O Ports & Status LED
    # ------------------------------------------------------------------
    eye_collar_secs = [
        _circle_y_section(0.062, 0.0235, cz=cz + 0.003, seg=16),
        _circle_y_section(0.066, 0.0242, cz=cz + 0.003, seg=16),
        _circle_y_section(0.074, 0.0242, cz=cz + 0.003, seg=16),
        _circle_y_section(0.076, 0.0220, cz=cz + 0.003, seg=16),
        _circle_y_section(0.080, 0.0220, cz=cz + 0.003, seg=16),
        _circle_y_section(0.081, 0.0175, cz=cz + 0.003, seg=16),
        _circle_y_section(0.074, 0.0170, cz=cz + 0.003, seg=16),
    ]
    eye_collar = a.patch_loft("DiopterCollar", eye_collar_secs, closed_u=True, mat="gunmetal")
    _cap_open_loft_rings(eye_collar, cap_start=True, cap_end=True)

    # Ergonomic flared soft-touch rubber eyecup
    eyecup_secs = [
        _circle_y_section(0.078, 0.0212, cz=cz + 0.003, seg=16),
        _circle_y_section(0.079, 0.0226, cz=cz + 0.003, seg=16),
        _circle_y_section(0.092, 0.0218, cz=cz + 0.003, seg=16),
        _circle_y_section(0.104, 0.0246, cz=cz + 0.003, seg=16),
        _circle_y_section(0.106, 0.0236, cz=cz + 0.003, seg=16),
        _circle_y_section(0.106, 0.0212, cz=cz + 0.003, seg=16),
        _circle_y_section(0.103, 0.0202, cz=cz + 0.003, seg=16),
        _circle_y_section(0.082, 0.0182, cz=cz + 0.003, seg=16),
    ]
    eyecup = a.patch_loft("RubberEyecup", eyecup_secs, closed_u=True, closed_v=True, mat="rubber")
    _sync_mesh_seams_and_wn(eyecup, sharp_deg=28.0)

    ocular_secs = [
        _circle_y_section(0.075, 0.0170, cz=cz + 0.003, seg=16),
        _circle_y_section(0.077, 0.0130, cz=cz + 0.003, seg=16),
        _circle_y_section(0.0785, 0.0065, cz=cz + 0.003, seg=16),
    ]
    ocular = a.patch_loft("OcularLens", ocular_secs, closed_u=True, mat="lens_glass")
    _cap_open_loft_rings(ocular, cap_start=True, cap_end=True)

    # Lower-rear telemetry I/O bezel housing (chamfered all-quad prism -> 0 slivers!)
    io_bm = bmesh.new()
    RA._add_chamfered_box(io_bm, 0.0, 0.062, 0.030, 0.046, 0.016, 0.018, chamfer=0.0018)
    io_bezel = RA._finalize_kitbash_mesh(
        io_bm,
        name="RearTelemetryBay",
        kind="custom_bezel",
        unit_scale="meters",
        params={},
        collection=a.collection,
        lod_metadata=False,
    )
    a._v4_register_part(io_bezel, mat="polymer", group="main")

    # USB-C data port & Power Barrel port facing rear (+Y -> rot X = -90 deg)
    a.kitbash(
        "connector_port",
        "RearUsbCPort",
        kind="usb_c",
        mat="titanium",
        pos=(-0.010, 0.0695, 0.030),
        rot=(-90.0, 0.0, 0.0),
    )
    a.kitbash(
        "connector_port",
        "RearPowerPort",
        kind="power_barrel",
        mat="titanium",
        pos=(0.011, 0.0695, 0.030),
        rot=(-90.0, 0.0, 0.0),
    )

    # Glowing emerald-cyan telemetry status LED
    led_secs = [
        _circle_y_section(0.0690, 0.0026, cz=0.0355, cx=0.0, seg=8),
        _circle_y_section(0.0708, 0.0024, cz=0.0355, cx=0.0, seg=8),
        _circle_y_section(0.0715, 0.0016, cz=0.0355, cx=0.0, seg=8),
    ]
    led_obj = a.patch_loft("StatusLED", led_secs, closed_u=True, mat="led_cyan")
    _cap_open_loft_rings(led_obj, cap_start=True, cap_end=True)

    # ------------------------------------------------------------------
    # G. Under-Slung Laser Rangefinder Pod + Quick-Detach Tripod Mount + `boolean_clean`
    # ------------------------------------------------------------------
    lrf_cz = 0.022
    lrf_secs = [
        _circle_y_section(-0.044, 0.0128, cz=lrf_cz, seg=12),
        _circle_y_section(-0.052, 0.0134, cz=lrf_cz, seg=12),
        _circle_y_section(-0.088, 0.0134, cz=lrf_cz, seg=12),
        _circle_y_section(-0.094, 0.0122, cz=lrf_cz, seg=12),
        _circle_y_section(-0.095, 0.0102, cz=lrf_cz, seg=12),
        _circle_y_section(-0.088, 0.0098, cz=lrf_cz, seg=12),
    ]
    lrf_pod = a.patch_loft("LaserRangefinderPod", lrf_secs, closed_u=True, mat="gunmetal")
    _cap_open_loft_rings(lrf_pod, cap_start=True, cap_end=True)

    lrf_glass_secs = [
        _circle_y_section(-0.089, 0.0098, cz=lrf_cz, seg=12),
        _circle_y_section(-0.0915, 0.0072, cz=lrf_cz, seg=12),
        _circle_y_section(-0.0925, 0.0036, cz=lrf_cz, seg=12),
    ]
    lrf_glass = a.patch_loft("LaserEmitterWindow", lrf_glass_secs, closed_u=True, mat="lens_ruby")
    _cap_open_loft_rings(lrf_glass, cap_start=True, cap_end=True)

    # Quick-detach tripod mount foot resting at Z=0.000 with clean boolean tripod recess (`a.boolean_clean`)
    foot_bm = bmesh.new()
    RA._add_chamfered_box(foot_bm, 0.0, 0.004, 0.012, 0.046, 0.086, 0.024, chamfer=0.0022)
    foot_obj = RA._finalize_kitbash_mesh(
        foot_bm,
        name="TripodMountFoot",
        kind="custom_mount",
        unit_scale="meters",
        params={},
        collection=a.collection,
        lod_metadata=False,
    )
    a._v4_register_part(foot_obj, mat="gunmetal", group="main")

    # Cut clean indexing notch on bottom underside of TripodMountFoot via `a.boolean_clean`!
    cut_bm = bmesh.new()
    RA._add_chamfered_box(cut_bm, 0.0, 0.004, 0.001, 0.018, 0.036, 0.009, chamfer=0.0)
    cut_obj = RA._finalize_kitbash_mesh(
        cut_bm,
        name="_TripodRecessCutter",
        kind="cutter",
        unit_scale="meters",
        params={},
        collection=a.collection,
        lod_metadata=False,
    )
    a.boolean_clean(foot_obj, cut_obj, operation="DIFFERENCE", unit_scale="meters", remove_cutter=True)
    _sync_mesh_seams_and_wn(foot_obj, sharp_deg=28.0)

    # ------------------------------------------------------------------
    # H. Braided External Sensor Telemetry Cable (`a.kitbash("pipe_run")`)
    # ------------------------------------------------------------------
    cable_pts = [
        (-0.033, 0.040, 0.038),
        (-0.045, 0.036, 0.032),
        (-0.047, 0.004, 0.024),
        (-0.042, -0.038, 0.022),
        (-0.030, -0.062, 0.022),
        (-0.012, -0.064, 0.022),
    ]
    a.kitbash(
        "pipe_run",
        "SensorTelemetryCable",
        points=cable_pts,
        radius_mm=3.6,
        collar_positions=(0.30, 0.72),
        flange_ends=True,
        mat="rubber",
    )

    # ------------------------------------------------------------------
    # I. Curved Tactical Side Accent Trim Band (`a.tapered_ribbon`)
    # ------------------------------------------------------------------
    ribbon_spine = [
        (0.0355, -0.034, 0.034),
        (0.0378, -0.014, 0.032),
        (0.0380,  0.012, 0.032),
        (0.0355,  0.038, 0.035),
    ]
    rib = a.tapered_ribbon(
        "SideAccentTrim",
        ribbon_spine,
        widths=[0.006, 0.010, 0.009, 0.006],
        twist_deg=[85.0, 90.0, 90.0, 85.0],
        across=2,
        mat="accent_bronze",
    )
    _sync_mesh_seams_and_wn(rib, sharp_deg=28.0)

    # ------------------------------------------------------------------
    # J. 8 Instanced Recessed Socket-Head Fasteners (identical local mesh -> 1 shared UV island!)
    # ------------------------------------------------------------------
    fastener_placements = [
        ("Bolt_CheekR_Front", (0.0365, -0.028, 0.041), (0.0, 90.0, 0.0)),
        ("Bolt_CheekR_Rear",  (0.0365,  0.034, 0.041), (0.0, 90.0, 0.0)),
        ("Bolt_CheekL_Front", (-0.0365, -0.028, 0.041), (0.0, -90.0, 0.0)),
        ("Bolt_CheekL_Rear",  (-0.0365,  0.034, 0.041), (0.0, -90.0, 0.0)),
        ("Bolt_TopR_Front",   (0.0225, -0.034, 0.0835), (0.0, 32.0, 0.0)),
        ("Bolt_TopL_Front",   (-0.0225, -0.034, 0.0835), (0.0, -32.0, 0.0)),
        ("Bolt_Rear_Right",   (0.0205,  0.0675, 0.056), (-90.0, 0.0, 0.0)),
        ("Bolt_Rear_Left",    (-0.0205, 0.0675, 0.056), (-90.0, 0.0, 0.0)),
    ]
    bolt_objs = []
    for bname, bpos, brot in fastener_placements:
        b_obj = a.kitbash(
            "fastener",
            bname,
            kind="socket",
            diameter_mm=5.2,
            head_height_mm=2.5,
            recessed_seat=True,
            mat="titanium",
            pos=bpos,
            rot=brot,
        )
        bolt_objs.append(b_obj)

    # Remove hidden guide shell so scene stays clean
    bpy.data.objects.remove(guide_shell, do_unlink=True)

    # ------------------------------------------------------------------
    # Full v4 Pipeline Verification: topo_audit, atlas_consolidate, LODs, collision
    # ------------------------------------------------------------------
    mesh_parts = [o for o, _ in a.parts if o is not None and o.type == "MESH"]
    result = {
        "name": name,
        "part_count": len(mesh_parts),
        "bolt_count": len(bolt_objs),
        "asset": a,
        "parts": mesh_parts,
    }

    if run_pipeline:
        audit = a.audit_topology(profile="hardsurface", unit_scale="meters")
        atlas = a.atlas_consolidate(objs=mesh_parts, target_res=2048, share_instance_uvs=True)

        # Build a temporary joined proxy of the complete hero assembly for whole-asset LODs & collision
        joined_proxy = _build_joined_copy(mesh_parts, name=f"{name}_Combined", collection=a.collection)
        lods = a.make_lods(
            joined_proxy,
            unit_scale="meters",
            tier="hero",
            link_to_scene=False,
        )
        collision = a.make_collision(joined_proxy, profile="roblox", max_hulls=8)

        # Hide temporary collision & joined proxy objects so they never obstruct beauty renders
        for c_obj in collision.get("collider_objects", []):
            if c_obj is not None and c_obj.name in bpy.data.objects:
                c_obj.hide_render = True
                c_obj.hide_viewport = True
        joined_proxy.hide_render = True
        joined_proxy.hide_viewport = True

        levels = lods.get("levels", [])
        result["audit"] = audit
        result["atlas"] = atlas
        result["lods"] = {
            "lod_count": len(levels),
            "all_pass_screen_error": bool(lods.get("all_pass_screen_error", True)),
            "tiers": [
                {
                    "name": item.get("name") or item.get("level") or f"LOD{idx}",
                    "tris": int(item.get("tris", 0)),
                    "ratio": round(float(item.get("actual_ratio", item.get("ratio", 1.0))), 4),
                }
                for idx, item in enumerate(levels)
            ],
        }
        result["collision"] = {
            "profile": collision.get("profile"),
            "hull_count": collision.get("hull_count", len(collision.get("collider_objects", []))),
            "coverage": collision.get("audit", {}).get("coverage", 1.0),
            "excess_volume_ratio": collision.get("audit", {}).get("excess_volume", 0.0),
        }

    if render_sheet_path:
        sheet_out = render_hero_presentation_sheet(
            mesh_parts,
            out_path=render_sheet_path,
            audit_report=result.get("audit"),
            atlas_report=result.get("atlas"),
            lod_report=result.get("lods"),
            collision_report=result.get("collision"),
            cycles_samples=cycles_samples,
            panel_res=panel_res,
        )
        result["sheet_path"] = sheet_out

    return result


def _build_joined_copy(objs, name: str, collection=None):
    """Build an evaluated, world-space joined mesh copy of `objs` without modifying originals."""
    import bmesh  # noqa: PLC0415
    import bpy  # noqa: PLC0415

    dg = bpy.context.evaluated_depsgraph_get()
    dg.update()
    bm_all = bmesh.new()
    for o in objs:
        ev = o.evaluated_get(dg)
        me_ev = ev.to_mesh()
        bm_tmp = bmesh.new()
        bm_tmp.from_mesh(me_ev)
        ev.to_mesh_clear()
        bmesh.ops.transform(bm_tmp, matrix=o.matrix_world, verts=bm_tmp.verts)
        vmap = {v: bm_all.verts.new(v.co) for v in bm_tmp.verts}
        for f in bm_tmp.faces:
            try:
                nf = bm_all.faces.new([vmap[v] for v in f.verts])
                nf.smooth = f.smooth
            except ValueError:
                pass
        bm_tmp.free()

    me = bpy.data.meshes.new(name)
    bm_all.to_mesh(me)
    bm_all.free()
    me.update()
    obj = bpy.data.objects.new(name, me)
    col = collection or bpy.context.scene.collection
    col.objects.link(obj)
    return obj


# ---------------------------------------------------------------------------
# 4-Panel Studio Presentation Sheet Renderer (Cycles Beauty + Wireframe + Heatmap)
# ---------------------------------------------------------------------------


def _bounds_of_objects(objs):
    from mathutils import Vector  # noqa: PLC0415

    xs, ys, zs = [], [], []
    for o in objs:
        for c in o.bound_box:
            w = o.matrix_world @ Vector(c)
            xs.append(w.x)
            ys.append(w.y)
            zs.append(w.z)
    lo = Vector((min(xs), min(ys), min(zs)))
    hi = Vector((max(xs), max(ys), max(zs)))
    return lo, hi


def _load_rgba_topdown(path: str) -> np.ndarray:
    import bpy  # noqa: PLC0415

    img = bpy.data.images.load(path, check_existing=False)
    w, h = img.size[0], img.size[1]
    arr = np.array(img.pixels[:], dtype=np.float32).reshape(h, w, 4)
    bpy.data.images.remove(img)
    return np.flipud(arr).copy()


def _save_rgba_topdown(path: str, topdown: np.ndarray) -> None:
    import bpy  # noqa: PLC0415

    os.makedirs(os.path.dirname(os.path.abspath(path)), exist_ok=True)
    h, w, _ = topdown.shape
    flipped = np.flipud(np.clip(topdown, 0.0, 1.0)).astype(np.float32)
    img = bpy.data.images.new("_sheet_out", width=w, height=h, alpha=True)
    img.pixels.foreach_set(flipped.ravel())
    img.filepath_raw = path
    img.file_format = "PNG"
    img.save()
    bpy.data.images.remove(img)


def render_hero_presentation_sheet(
    objs,
    out_path: str,
    audit_report: dict | None = None,
    atlas_report: dict | None = None,
    lod_report: dict | None = None,
    collision_report: dict | None = None,
    cycles_samples: int = 24,
    panel_res: int = 720,
) -> str:
    """Render a 4-panel studio presentation sheet for the Hero Recon Optic.

    Panels:
      - Top-Left:     Cycles Beauty (3/4 Front Objective Hero View)
      - Top-Right:    Cycles Beauty (3/4 Rear/Side Telemetry & Ports View)
      - Bottom-Left:  Clean Quad Wireframe over Clay (3/4 Front View)
      - Bottom-Right: Topology Quality Heatmap (All-Green Clean Quads)
      + Bottom metrics HUD strip!
    """
    import bpy  # noqa: PLC0415
    import game_fidelity as GF  # noqa: PLC0415
    import topo_audit as TA  # noqa: PLC0415
    from mathutils import Vector  # noqa: PLC0415

    sc = bpy.context.scene
    lo, hi = _bounds_of_objects(objs)
    center = 0.5 * (lo + hi)
    span = hi - lo
    radius = max(span.length * 0.5, 0.05)

    # Studio backdrop floor plane (subtle matte dark studio slate)
    floor_mesh = bpy.data.meshes.new("_StudioFloor")
    s_fl = radius * 6.0
    floor_mesh.from_pydata(
        [(-s_fl, -s_fl, lo.z - 0.0005), (s_fl, -s_fl, lo.z - 0.0005), (s_fl, s_fl, lo.z - 0.0005), (-s_fl, s_fl, lo.z - 0.0005)],
        [],
        [(0, 1, 2, 3)],
    )
    floor_obj = bpy.data.objects.new("_StudioFloor", floor_mesh)
    sc.collection.objects.link(floor_obj)
    floor_mat = _make_pbr_material("_StudioFloorMat", base_color=(0.055, 0.062, 0.074), metallic=0.05, roughness=0.58)
    floor_obj.data.materials.append(floor_mat)

    # 3-point softbox studio light rig
    lights = []

    def _add_area_light(lname: str, rel_pos: tuple[float, float, float], energy: float, color: tuple[float, float, float], size: float):
        ld = bpy.data.lights.new(lname, type="AREA")
        ld.energy = energy
        ld.color = color
        ld.shape = "RECTANGLE"
        ld.size = size
        ld.size_y = size * 0.65
        lo_obj = bpy.data.objects.new(lname, ld)
        sc.collection.objects.link(lo_obj)
        lo_obj.location = center + Vector(rel_pos) * radius
        lo_obj.rotation_euler = (center - lo_obj.location).to_track_quat("-Z", "Y").to_euler()
        lights.append((lo_obj, ld))

    # Physically-calibrated tabletop studio softbox rig (for ~22 cm hero optic)
    _add_area_light("_KeyLight", (2.3, -2.5, 2.2), energy=5.2, color=(1.0, 0.96, 0.90), size=radius * 2.2)
    _add_area_light("_FillLight", (-2.6, -1.6, 1.3), energy=1.9, color=(0.74, 0.88, 1.0), size=radius * 2.8)
    _add_area_light("_RimLight", (-1.3, 2.7, 1.8), energy=6.2, color=(0.82, 0.94, 1.0), size=radius * 1.8)
    _add_area_light("_TopSoft", (0.2, 0.0, 3.2), energy=1.6, color=(0.94, 0.97, 1.0), size=radius * 2.5)
    _add_area_light("_RearFill", (-1.8, 2.8, 0.7), energy=2.8, color=(0.96, 0.95, 0.98), size=radius * 1.9)

    # Isolate ONLY our hero mesh objects (+ studio floor) during rendering
    hero_set = set(objs)
    extra_hidden = []
    for o in sc.objects:
        if o.type in ("MESH", "CURVE", "FONT") and o not in hero_set and o is not floor_obj and not o.hide_render:
            o.hide_render = True
            extra_hidden.append(o)

    # Studio dark slate world ambient
    if not sc.world:
        sc.world = bpy.data.worlds.new("_StudioWorld")
    if sc.world.node_tree is None:
        sc.world.use_nodes = True
    bg = sc.world.node_tree.nodes.get("Background")
    if bg:
        bg.inputs[0].default_value = (0.028, 0.034, 0.045, 1.0)
        bg.inputs[1].default_value = 0.45

    cam_data = bpy.data.cameras.new("_HeroCam")
    cam = bpy.data.objects.new("_HeroCam", cam_data)
    sc.collection.objects.link(cam)
    sc.camera = cam
    cam.data.lens = 58.0
    cam.data.clip_start = 0.005
    cam.data.clip_end = 50.0

    def _aim_cam(direction: tuple[float, float, float], dist_mult: float = 2.65, target_offset=(0.0, 0.0, 0.0)):
        tgt = center + Vector(target_offset) * radius
        vdir = Vector(direction).normalized()
        cam.location = tgt + vdir * (radius * dist_mult)
        cam.rotation_euler = (tgt - cam.location).to_track_quat("-Z", "Y").to_euler()

    # Configure Cycles CPU (Tier 0-1 compatible, fast denoising)
    sc.render.engine = "CYCLES"
    sc.cycles.device = "CPU"
    sc.cycles.samples = int(cycles_samples)
    sc.cycles.use_adaptive_sampling = True
    if hasattr(sc.cycles, "use_denoising"):
        sc.cycles.use_denoising = True
    sc.cycles.max_bounces = 6
    sc.cycles.diffuse_bounces = 3
    sc.cycles.glossy_bounces = 3
    sc.render.resolution_x = int(panel_res)
    sc.render.resolution_y = int(panel_res)
    sc.render.film_transparent = False
    sc.view_settings.view_transform = "AgX" if "AgX" in [i.identifier for i in sc.view_settings.bl_rna.properties["view_transform"].enum_items] else "Filmic"
    sc.view_settings.exposure = 0.0

    tmp_dir = tempfile.mkdtemp(prefix="parallax_hero1_")
    p_front = os.path.join(tmp_dir, "front_beauty.png")
    p_rear = os.path.join(tmp_dir, "rear_beauty.png")
    p_wire = os.path.join(tmp_dir, "wireframe_clay.png")
    p_heat = os.path.join(tmp_dir, "topo_heatmap.png")

    # 1. Cycles Beauty — 3/4 Front Hero (showing objective lens, focus ring, hood, rail, vent, bolts)
    _aim_cam((1.22, -1.48, 0.68), dist_mult=2.55, target_offset=(0.0, -0.04, 0.04))
    sc.render.filepath = p_front
    bpy.ops.render.render(write_still=True)

    # 2. Cycles Beauty — 3/4 Rear/Left Telemetry View (showing eyepiece, USB-C, power port, LED, heatsink fins, braided cable!)
    _aim_cam((-1.05, 1.52, 0.50), dist_mult=2.55, target_offset=(0.0, 0.04, 0.01))
    sc.render.filepath = p_rear
    bpy.ops.render.render(write_still=True)

    # 3 & 4. Wireframe-over-Clay + Topology Quality Heatmap (Workbench, super crisp quad edges!)
    floor_obj.hide_render = True
    wire_objs = []
    heat_objs = []
    orig_colors = {}

    for o in objs:
        orig_colors[o] = tuple(o.color)
        o.color = (0.74, 0.77, 0.81, 1.0)

        # Wireframe overlay duplicate
        wo = o.copy()
        wo.data = o.data.copy()
        wo.name = f"_wf_{o.name}"
        sc.collection.objects.link(wo)
        wo.modifiers.clear()
        wfm = wo.modifiers.new("_wf", "WIREFRAME")
        wfm.thickness = max(0.00018, radius * 0.0022)
        wfm.offset = 0.0004
        wfm.use_replace = True
        wfm.use_boundary = True
        wfm.use_even_offset = True
        wo.color = (0.05, 0.07, 0.10, 1.0)
        # Vertex color dark for heatmap overlay compatibility
        while wo.data.color_attributes:
            wo.data.color_attributes.remove(wo.data.color_attributes[0])
        wa = wo.data.color_attributes.new("_topo_heat", "BYTE_COLOR", "CORNER")
        wo.data.color_attributes.active_color = wa
        if len(wo.data.loops):
            dark = np.tile(np.array([0.05, 0.06, 0.08, 1.0], dtype=np.float32), (len(wo.data.loops), 1))
            wa.data.foreach_set("color", dark.ravel())
        wire_objs.append(wo)

        # Topology Heatmap duplicate (green = clean quad, yellow = tri, orange = ngon, red = sliver, magenta = pole)
        verts, polys, sharp_edges, seam_edges = TA.extract_object_data(o, sharp_deg=TA.SHARP_ANGLE_DEG)
        tris, tri_owners = TA._fan_polys(polys)
        sliv = TA.sliver_triangles(verts, tris)
        good_q = TA._good_quad_polys(verts, polys)
        poles = TA.pole_valence(verts, polys)
        seam_info = TA.sharp_seam_sync(verts, polys, sharp_edges=sharp_edges, seam_edges=seam_edges)
        sliv_polys = {int(tri_owners[i]) for i in np.flatnonzero(sliv["mask"]) if int(tri_owners[i]) not in good_q}
        star_set = set(poles["star_poles"])
        miss_edges = {TA._norm_edge(u, v) for u, v in seam_info["missing_edges"]}

        ho = o.copy()
        ho.data = o.data.copy()
        ho.name = f"_hm_{o.name}"
        sc.collection.objects.link(ho)
        ho.modifiers.clear()
        me_h = ho.data
        while me_h.color_attributes:
            me_h.color_attributes.remove(me_h.color_attributes[0])
        ha = me_h.color_attributes.new("_topo_heat", "BYTE_COLOR", "CORNER")
        me_h.color_attributes.active_color = ha
        cols = np.zeros((len(me_h.loops), 4), dtype=np.float32)
        for fi, poly in enumerate(me_h.polygons):
            vids = [int(v) for v in poly.vertices]
            m = len(vids)
            pedges = {TA._norm_edge(vids[k], vids[(k + 1) % m]) for k in range(m)}
            if fi in sliv_polys:
                rgba = (0.98, 0.08, 0.12, 1.0)
            elif m > 4:
                rgba = (0.95, 0.35, 0.10, 1.0)
            elif any(v in star_set for v in vids):
                rgba = (0.85, 0.15, 0.85, 1.0)
            elif pedges & miss_edges:
                rgba = (0.10, 0.85, 0.95, 1.0)
            elif m == 3:
                rgba = (0.92, 0.78, 0.18, 1.0)
            else:
                rgba = (0.16, 0.72, 0.32, 1.0)
            for li in range(poly.loop_start, poly.loop_start + poly.loop_total):
                cols[li] = rgba
        ha.data.foreach_set("color", cols.ravel())
        ho.hide_render = True
        heat_objs.append(ho)

    # Workbench settings for crisp wireframe & heatmap
    sc.render.engine = "BLENDER_WORKBENCH"
    sc.view_settings.view_transform = "Standard"
    sc.view_settings.exposure = 0.0
    if bg:
        bg.inputs[0].default_value = (0.12, 0.135, 0.16, 1.0)
    sh = sc.display.shading
    sh.light = "STUDIO"
    sh.color_type = "OBJECT"
    sh.show_cavity = True
    sh.cavity_type = "BOTH"
    sh.show_object_outline = True

    _aim_cam((1.22, -1.48, 0.68), dist_mult=2.55, target_offset=(0.0, -0.04, 0.04))
    sc.render.filepath = p_wire
    bpy.ops.render.render(write_still=True)

    # Panel 4: Topology Heatmap (flat shaded green quads + crisp dark wireframe)
    for o in objs:
        o.hide_render = True
    for ho in heat_objs:
        ho.hide_render = False
    sh.light = "FLAT"
    sh.color_type = "VERTEX"
    sh.show_cavity = False
    sc.render.filepath = p_heat
    bpy.ops.render.render(write_still=True)

    # Restore visibility & clean up temporary render objects
    for o in extra_hidden:
        o.hide_render = False
    for o in objs:
        o.hide_render = False
        o.color = orig_colors[o]
    for tmp_o in (*wire_objs, *heat_objs, floor_obj, cam):
        me = tmp_o.data
        bpy.data.objects.remove(tmp_o, do_unlink=True)
        if isinstance(me, bpy.types.Mesh) and me.users == 0:
            bpy.data.meshes.remove(me)
        elif isinstance(me, bpy.types.Camera) and me.users == 0:
            bpy.data.cameras.remove(me)
    for lo_obj, ld in lights:
        bpy.data.objects.remove(lo_obj, do_unlink=True)
        if ld.users == 0:
            bpy.data.lights.remove(ld)

    # Compose 2x2 Presentation Sheet with crisp headers & bottom metrics HUD bar
    im_fl = _load_rgba_topdown(p_front)
    im_fr = _load_rgba_topdown(p_rear)
    im_bl = _load_rgba_topdown(p_wire)
    im_br = _load_rgba_topdown(p_heat)

    gap = 12
    header_h = 56
    footer_h = 68
    pw = im_fl.shape[1]
    ph = im_fl.shape[0]
    W = pw * 2 + gap * 3
    H = header_h + ph * 2 + gap * 3 + footer_h

    canvas = np.zeros((H, W, 4), dtype=np.float32)
    canvas[:, :, 0] = 0.075
    canvas[:, :, 1] = 0.084
    canvas[:, :, 2] = 0.102
    canvas[:, :, 3] = 1.0

    def _blit(img, x0, y0, title):
        canvas[y0:y0 + ph, x0:x0 + pw] = img
        # Translucent dark title pill top-left of panel
        canvas[y0 + 10:y0 + 40, x0 + 10:x0 + min(pw - 10, 440), :3] *= 0.25
        GF._draw_text_rgb(canvas[:, :, :3], x0 + 20, y0 + 18, title, color=(0.94, 0.97, 1.0), scale=2)

    _blit(im_fl, gap, header_h + gap, "CYCLES BEAUTY - FRONT 3/4 HERO")
    _blit(im_fr, gap * 2 + pw, header_h + gap, "CYCLES BEAUTY - REAR TELEMETRY + PORTS")
    _blit(im_bl, gap, header_h + gap * 2 + ph, "CLEAN QUAD WIREFRAME OVER CLAY")
    _blit(im_br, gap * 2 + pw, header_h + gap * 2 + ph, "TOPOLOGY HEATMAP (GREEN = CLEAN QUADS)")

    # Top title banner
    GF._draw_text_rgb(
        canvas[:, :, :3],
        gap + 6,
        16,
        "PARALLAX V4 HERO 01 - MODULAR FIELD RECON OPTIC (ORIGINAL MIT-SAFE ASSET)",
        color=(0.96, 0.98, 1.0),
        scale=2,
    )

    # Bottom metrics HUD bar
    fy = H - footer_h + 12
    parts_txt = f"PARTS: {len(objs)}"
    if audit_report:
        s = audit_report["summary"]
        parts_txt += (
            f" | AUDIT: {'PASS' if audit_report['pass'] else 'FAIL'}"
            f" ({audit_report['passed_parts']}/{audit_report['part_count']})"
            f" | TRIS: {s['total_tris']}"
            f" | NGONS: {s['total_ngons']}"
            f" | SLIVERS: {s['worst_sliver_rate'] * 100:.2f}%"
            f" | SEAM SYNC: {s['min_sharp_seam_sync'] * 100:.0f}%"
        )
    GF._draw_text_rgb(canvas[:, :, :3], gap + 6, fy, parts_txt, color=(0.35, 0.94, 0.62), scale=2)

    line2_bits = []
    if atlas_report:
        uv_save = atlas_report.get("instanced_uv_savings_pct", 0.0)
        dedup = atlas_report.get("deduplicated_objects", 0)
        groups = atlas_report.get("after_groups", len(atlas_report.get("draw_call_groups", [])))
        before_o = atlas_report.get("before_objects", len(objs))
        line2_bits.append(f"ATLAS: {before_o}->{groups} GRPS, {dedup} DEDUP ({uv_save:.1f}% UV SAVED)")
    if lod_report:
        t_str = "/".join(str(t["tris"]) for t in lod_report.get("tiers", []))
        line2_bits.append(f"LOD0-3: {t_str}T")
    if collision_report:
        line2_bits.append(
            f"COL: {collision_report.get('hull_count')} HULLS ({collision_report.get('coverage', 0.0) * 100:.1f}%)"
        )
    if line2_bits:
        GF._draw_text_rgb(canvas[:, :, :3], gap + 6, fy + 26, " | ".join(line2_bits), color=(0.76, 0.88, 1.0), scale=2)

    _save_rgba_topdown(out_path, canvas)
    return out_path


def main(argv=None):
    args = argv if argv is not None else (sys.argv[sys.argv.index("--") + 1:] if "--" in sys.argv else [])
    sheet_path = None
    samples = 24
    panel_res = 720
    i = 0
    while i < len(args):
        if args[i] == "--sheet" and i + 1 < len(args):
            sheet_path = args[i + 1]
            i += 2
        elif args[i] == "--samples" and i + 1 < len(args):
            samples = int(args[i + 1])
            i += 2
        elif args[i] == "--res" and i + 1 < len(args):
            panel_res = int(args[i + 1])
            i += 2
        else:
            i += 1

    res = build_hero_recon_optic(
        run_pipeline=True,
        render_sheet_path=sheet_path,
        cycles_samples=samples,
        panel_res=panel_res,
    )
    printable = {k: v for k, v in res.items() if k not in ("asset", "parts")}
    print(json.dumps(printable, indent=2, default=str))
    if not res.get("audit", {}).get("pass", False):
        sys.exit(1)


if __name__ == "__main__":
    main()
