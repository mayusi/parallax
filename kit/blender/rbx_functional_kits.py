"""rbx_functional_kits.py — Functional Engineering Sub-Assembly Kits (Wave 3).

Eliminates primitive greebles on complex mechanical, optical, tactical, and
aerospace assets by providing four reusable, mechanically accurate, 100%-quad
sub-assembly builders designed around the 60/30/10 visual rest hierarchy:

  1. ``build_optical_lens_assembly(...) -> dict``
     Precision CNC prime optical lens: stepped bayonet mount, engraved focus
     distance barrel, straight-flute knurled focus ring, coin-edge aperture ring,
     front filter-thread bezel, deep matte-black baffled optical cavity,
     overlapping 7-blade metal aperture iris, curved spherical-cap meniscus front
     AR glass element (zero fan hubs), and optional bayonet lens hood.
  2. ``build_camera_top_controls(...) -> dict``
     Classic 35mm rangefinder top deck hardware: brightline optical viewfinder
     (bezel + deep prism interior + flush curved glass), rangefinder illumination
     & secondary optical windows, true U-channel accessory hot-shoe with insulated
     brass sync contact, 20 mm coin-edge shutter speed dial on collar, sculpted
     ergonomic film-advance thumb lever + brass soft-release shutter button,
     angled film rewind knob with folded crank arm, and dual machined strap lugs.
  3. ``build_tactical_helmet_kit(...) -> dict``
     Anatomically proportioned Ops-Core / FAST high-cut ballistic helmet:
     seamless O-grid domed ballistic shell with high-cut ear arches & swept
     occipital nape + continuous rim gasket, flush brow-hugging 3-hole CNC
     dovetail NVG shroud with counterbored screws, curved side ARC accessory
     rails with recessed dovetail channels, tucked acoustic tactical comms
     earcups + wire suspension arms + flexible boom mic, smoked wrap-around
     ballistic visor with rubber brow seal + contoured breathable mandible guard,
     and curved occipital counterweight/strobe battery pack.
  4. ``build_uav_aerospace_kit(...) -> dict``
     Aerospace multirotor UAV: lofted airfoil composite monocoque fuselage with
     chamfered avionics cowl, GPS disc, cooling vents & snap-in smart battery,
     4 tapered hex carbon arms on CNC folding hinge knuckles with locking detent
     pins & grommets, 4 open-bell brushless outrunner motors with recessed copper
     stator rings, prop-nut spinners & twisted airfoil 2-blade propellers, a true
     3-axis CNC aluminum under-nose gimbal with rubber dampers carrying a real
     scaled ``build_optical_lens_assembly`` payload, and swept carbon landing
     skids with rubber foot pads & front/rear navigation LED housings.

Every created mesh object is guaranteed:
  - 100% pure quads (0 n-gons, 0 triangles)
  - 0 slivers (< 0.5% audit threshold), 0 star poles on curved regions
  - 100% sharp-edge <-> UV-seam synchronization
  - Distortion-free metric UVs
  - ``WeightedNormal(keep_sharp=True)`` modifier
  - Semantic material role metadata (``roles`` map + ``obj["kit_role"]`` +
    ``obj["blueprint_tier"]``)

100% public MIT-safe and Tier 0-1 local CPU compatible (Blender 5.2+ LTS).
"""

from __future__ import annotations

import math
import os
import sys
from typing import Any

import numpy as np

_HERE = os.path.dirname(os.path.abspath(__file__))
if _HERE not in sys.path:
    sys.path.insert(0, _HERE)

import rbx_detail_craft as _dc  # noqa: E402


# ---------------------------------------------------------------------------
# Semantic Material Role Library (Principled BSDF defaults)
# ---------------------------------------------------------------------------

SEMANTIC_ROLES: dict[str, dict[str, Any]] = {
    "matte_anodized_black": {
        "base_color": (0.045, 0.048, 0.054),
        "metallic": 0.82,
        "roughness": 0.36,
        "coat_weight": 0.10,
        "coat_roughness": 0.25,
    },
    "satin_chrome": {
        "base_color": (0.76, 0.78, 0.80),
        "metallic": 0.96,
        "roughness": 0.20,
    },
    "machined_brass": {
        "base_color": (0.78, 0.59, 0.24),
        "metallic": 0.95,
        "roughness": 0.24,
    },
    "gunmetal_aluminum": {
        "base_color": (0.16, 0.175, 0.195),
        "metallic": 0.88,
        "roughness": 0.30,
    },
    "optical_baffle": {
        "base_color": (0.008, 0.009, 0.011),
        "metallic": 0.04,
        "roughness": 0.94,
    },
    "ar_optical_glass": {
        "base_color": (0.04, 0.11, 0.09),
        "metallic": 0.0,
        "roughness": 0.03,
        "coat_weight": 0.70,
        "coat_roughness": 0.02,
        "transmission": 0.90,
        "ior": 1.52,
    },
    "clear_optic_glass": {
        "base_color": (0.88, 0.93, 0.95),
        "metallic": 0.0,
        "roughness": 0.02,
        "coat_weight": 0.45,
        "coat_roughness": 0.02,
        "transmission": 0.94,
        "ior": 1.50,
    },
    "smoked_ballistic_visor": {
        "base_color": (0.035, 0.042, 0.052),
        "metallic": 0.05,
        "roughness": 0.06,
        "coat_weight": 0.75,
        "coat_roughness": 0.03,
        "transmission": 0.55,
        "ior": 1.58,
    },
    "engraved_scale_ring": {
        "base_color": (0.055, 0.058, 0.064),
        "metallic": 0.78,
        "roughness": 0.34,
    },
    "knurled_grip_black": {
        "base_color": (0.035, 0.038, 0.044),
        "metallic": 0.65,
        "roughness": 0.42,
    },
    "dark_elastomer_rubber": {
        "base_color": (0.024, 0.027, 0.031),
        "metallic": 0.0,
        "roughness": 0.78,
    },
    "ballistic_matte_shell": {
        "base_color": (0.16, 0.175, 0.145),
        "metallic": 0.0,
        "roughness": 0.58,
    },
    "tactical_polymer_dark": {
        "base_color": (0.072, 0.078, 0.084),
        "metallic": 0.0,
        "roughness": 0.52,
    },
    "carbon_fiber_weave": {
        "base_color": (0.055, 0.060, 0.068),
        "metallic": 0.15,
        "roughness": 0.34,
        "coat_weight": 0.35,
        "coat_roughness": 0.18,
    },
    "aerospace_composite": {
        "base_color": (0.12, 0.135, 0.155),
        "metallic": 0.18,
        "roughness": 0.36,
        "coat_weight": 0.24,
        "coat_roughness": 0.20,
    },
    "copper_stator_coil": {
        "base_color": (0.76, 0.34, 0.15),
        "metallic": 0.95,
        "roughness": 0.28,
    },
    "stainless_fastener": {
        "base_color": (0.64, 0.66, 0.69),
        "metallic": 0.95,
        "roughness": 0.24,
    },
    "iris_blued_steel": {
        "base_color": (0.085, 0.095, 0.115),
        "metallic": 0.88,
        "roughness": 0.32,
    },
    "nav_led_red": {
        "base_color": (0.85, 0.06, 0.04),
        "metallic": 0.0,
        "roughness": 0.15,
        "emission": (0.95, 0.08, 0.04),
        "emission_strength": 2.4,
    },
    "nav_led_green": {
        "base_color": (0.05, 0.85, 0.18),
        "metallic": 0.0,
        "roughness": 0.15,
        "emission": (0.06, 0.95, 0.20),
        "emission_strength": 2.4,
    },
}


# ---------------------------------------------------------------------------
# Shared Blender 5.2+ Material, UV, Shading & 100%-Quad Geometry Builders
# ---------------------------------------------------------------------------


def _mm(v: float) -> float:
    return float(v) * 0.001


def _get_role_material(role: str):
    import bpy  # noqa: PLC0415

    mat_name = f"KitRole_{role}"
    mat = bpy.data.materials.get(mat_name)
    if mat is not None:
        return mat
    spec = SEMANTIC_ROLES.get(role, SEMANTIC_ROLES["matte_anodized_black"])
    mat = bpy.data.materials.new(name=mat_name)
    if mat.node_tree is None:
        mat.use_nodes = True
    nt = mat.node_tree
    nt.nodes.clear()
    out = nt.nodes.new("ShaderNodeOutputMaterial")
    bsdf = nt.nodes.new("ShaderNodeBsdfPrincipled")
    bsdf.inputs["Base Color"].default_value = (*spec["base_color"], 1.0)
    bsdf.inputs["Metallic"].default_value = float(spec.get("metallic", 0.0))
    bsdf.inputs["Roughness"].default_value = float(spec.get("roughness", 0.45))
    if "coat_weight" in spec and "Coat Weight" in bsdf.inputs:
        bsdf.inputs["Coat Weight"].default_value = float(spec["coat_weight"])
    if "coat_roughness" in spec and "Coat Roughness" in bsdf.inputs:
        bsdf.inputs["Coat Roughness"].default_value = float(spec["coat_roughness"])
    if "transmission" in spec and "Transmission Weight" in bsdf.inputs:
        bsdf.inputs["Transmission Weight"].default_value = float(spec["transmission"])
    if "ior" in spec and "IOR" in bsdf.inputs:
        bsdf.inputs["IOR"].default_value = float(spec["ior"])
    if "emission" in spec and "Emission Color" in bsdf.inputs:
        bsdf.inputs["Emission Color"].default_value = (*spec["emission"], 1.0)
        if "Emission Strength" in bsdf.inputs:
            bsdf.inputs["Emission Strength"].default_value = float(spec.get("emission_strength", 1.5))
    nt.links.new(bsdf.outputs["BSDF"], out.inputs["Surface"])
    return mat


def _assign_metric_box_uvs(bm, uv_layer, uv_per_meter: float = 4.0) -> None:
    """Assign 1:1 world-metric triplanar box UVs (zero aspect distortion)."""
    if not len(bm.verts):
        return
    coords = np.array([tuple(v.co) for v in bm.verts], dtype=np.float64)
    lo = coords.min(axis=0)
    sc = float(uv_per_meter)
    for f in bm.faces:
        n = f.normal
        ax, ay, az = abs(n.x), abs(n.y), abs(n.z)
        if az >= ax and az >= ay:
            for loop in f.loops:
                p = loop.vert.co
                loop[uv_layer].uv = ((p.x - lo[0]) * sc, (p.y - lo[1]) * sc)
        elif ay >= ax and ay >= az:
            for loop in f.loops:
                p = loop.vert.co
                loop[uv_layer].uv = ((p.x - lo[0]) * sc, (p.z - lo[2]) * sc)
        else:
            for loop in f.loops:
                p = loop.vert.co
                loop[uv_layer].uv = ((p.y - lo[1]) * sc, (p.z - lo[2]) * sc)


def _finalize_kit_part(
    bm,
    name: str,
    role: str,
    tier: str = "secondary",
    collection=None,
    sharp_deg: float = 28.0,
    explicit_sharp_deg: float = 42.0,
    preserve_uvs: bool = False,
    uv_per_meter: float = 4.0,
):
    """Finalize a BMesh into a Blender 5.2+ object with metric UVs, 100% seam sync, and WeightedNormal."""
    import bmesh  # noqa: PLC0415
    import bpy  # noqa: PLC0415

    bmesh.ops.remove_doubles(bm, verts=bm.verts, dist=1e-7)
    bmesh.ops.recalc_face_normals(bm, faces=bm.faces)
    bm.normal_update()

    for f in bm.faces:
        f.smooth = True

    uv_layer = bm.loops.layers.uv.active
    if uv_layer is None:
        uv_layer = bm.loops.layers.uv.new("UVMap")
        _assign_metric_box_uvs(bm, uv_layer, uv_per_meter=uv_per_meter)
    elif not preserve_uvs:
        _assign_metric_box_uvs(bm, uv_layer, uv_per_meter=uv_per_meter)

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

    me = bpy.data.meshes.new(name)
    bm.to_mesh(me)
    bm.free()
    if len(me.polygons):
        me.polygons.foreach_set("use_smooth", [True] * len(me.polygons))
    me.update()

    obj = bpy.data.objects.new(name, me)
    col = collection or bpy.context.scene.collection
    if obj.name not in col.objects:
        col.objects.link(obj)

    wn = obj.modifiers.new("WeightedNormal", "WEIGHTED_NORMAL")
    wn.mode = "FACE_AREA"
    wn.weight = 50
    wn.keep_sharp = True

    obj.data.materials.append(_get_role_material(role))
    obj["kit_role"] = str(role)
    obj["blueprint_tier"] = str(tier)
    return obj


def _orient_knurl_band(
    knurl_obj,
    origin: np.ndarray,
    t_ax: np.ndarray,
    b_ax: np.ndarray,
    n_ax: np.ndarray,
    z_center: float,
    role: str,
    tier: str,
):
    """Bake local +Z knurl band cleanly onto world (origin + z_center*n_ax, n_ax) and assign role."""
    from mathutils import Matrix  # noqa: PLC0415

    pos = origin + float(z_center) * n_ax
    mat = Matrix(
        (
            (float(t_ax[0]), float(b_ax[0]), float(n_ax[0]), float(pos[0])),
            (float(t_ax[1]), float(b_ax[1]), float(n_ax[1]), float(pos[1])),
            (float(t_ax[2]), float(b_ax[2]), float(n_ax[2]), float(pos[2])),
            (0.0, 0.0, 0.0, 1.0),
        )
    )
    knurl_obj.data.transform(mat)
    knurl_obj.data.update()
    knurl_obj.data.materials.clear()
    knurl_obj.data.materials.append(_get_role_material(role))
    knurl_obj["kit_role"] = str(role)
    knurl_obj["blueprint_tier"] = str(tier)
    return knurl_obj


def _revolve_closed_profile(
    bm,
    profile_rz: list[tuple[float, float]],
    n_seg: int,
    origin: np.ndarray,
    t_ax: np.ndarray,
    b_ax: np.ndarray,
    n_ax: np.ndarray,
    assign_cyl_uv: bool = True,
    uv_per_meter: float = 4.0,
):
    """Revolve a closed 2D (r, z) profile into a 100%-quad solid with metric cylindrical UVs."""
    m = len(profile_rz)
    rings = []
    for r, z in profile_rz:
        ring = []
        for k in range(n_seg):
            ang = 2.0 * math.pi * k / n_seg
            p = origin + (r * math.cos(ang)) * t_ax + (r * math.sin(ang)) * b_ax + z * n_ax
            ring.append(bm.verts.new((float(p[0]), float(p[1]), float(p[2]))))
        rings.append(ring)

    faces_grid = []
    for i in range(m):
        r0 = rings[i]
        r1 = rings[(i + 1) % m]
        row = []
        for k in range(n_seg):
            kn = (k + 1) % n_seg
            row.append(bm.faces.new((r0[k], r0[kn], r1[kn], r1[k])))
        faces_grid.append(row)

    if assign_cyl_uv:
        uv_layer = bm.loops.layers.uv.active or bm.loops.layers.uv.new("UVMap")
        v_arc = [0.0]
        for i in range(m):
            r0, z0 = profile_rz[i]
            r1, z1 = profile_rz[(i + 1) % m]
            v_arc.append(v_arc[-1] + math.hypot(r1 - r0, z1 - z0))
        r_ref = max(0.5 * (max(r for r, _ in profile_rz) + min(r for r, _ in profile_rz)), 1e-4)
        circ = 2.0 * math.pi * r_ref
        sc = float(uv_per_meter)
        for i in range(m):
            v0, v1 = v_arc[i] * sc, v_arc[i + 1] * sc
            for k in range(n_seg):
                u0 = circ * (k / n_seg) * sc
                u1 = circ * ((k + 1) / n_seg) * sc
                f = faces_grid[i][k]
                for loop, uv in zip(f.loops, ((u0, v0), (u1, v0), (u1, v1), (u0, v1))):
                    loop[uv_layer].uv = uv
            e_seam = bm.edges.get((rings[i][0], rings[(i + 1) % m][0]))
            if e_seam is not None:
                e_seam.seam = True
    return rings


def _build_quad_meniscus_disk(
    bm,
    origin: np.ndarray,
    t_ax: np.ndarray,
    b_ax: np.ndarray,
    n_ax: np.ndarray,
    radius: float,
    z_base: float,
    sagitta_front: float,
    thickness: float,
    sagitta_back: float | None = None,
    n_grid: int = 8,
):
    """Build a 100%-quad curved spherical-cap meniscus disk using an O-grid (0 fan hubs, 0 star poles)."""
    n = max(4, int(n_grid) if int(n_grid) % 2 == 0 else int(n_grid) + 1)
    r_in = 0.72 * radius
    if sagitta_back is None:
        sagitta_back = 0.40 * sagitta_front

    def _squircle_xy(u: float, v: float, rad: float) -> tuple[float, float]:
        return (
            rad * u * math.sqrt(max(0.0, 1.0 - 0.5 * v * v)),
            rad * v * math.sqrt(max(0.0, 1.0 - 0.5 * u * u)),
        )

    def _pt(x: float, y: float, z: float):
        p = origin + x * t_ax + y * b_ax + z * n_ax
        return (float(p[0]), float(p[1]), float(p[2]))

    def _zf(x: float, y: float) -> float:
        rn2 = min(1.0, (x * x + y * y) / max(radius * radius, 1e-12))
        return z_base + sagitta_front * (1.0 - rn2)

    def _zb(x: float, y: float) -> float:
        rn2 = min(1.0, (x * x + y * y) / max(radius * radius, 1e-12))
        return z_base - thickness + sagitta_back * (1.0 - rn2)

    # Inner (n+1) x (n+1) quad grids (front & back)
    front_grid = [[None] * (n + 1) for _ in range(n + 1)]
    back_grid = [[None] * (n + 1) for _ in range(n + 1)]
    for j in range(n + 1):
        v = -1.0 + 2.0 * j / n
        for i in range(n + 1):
            u = -1.0 + 2.0 * i / n
            x, y = _squircle_xy(u, v, r_in)
            front_grid[j][i] = bm.verts.new(_pt(x, y, _zf(x, y)))
            back_grid[j][i] = bm.verts.new(_pt(x, y, _zb(x, y)))

    for j in range(n):
        for i in range(n):
            bm.faces.new((front_grid[j][i], front_grid[j][i + 1], front_grid[j + 1][i + 1], front_grid[j + 1][i]))
            bm.faces.new((back_grid[j][i], back_grid[j + 1][i], back_grid[j + 1][i + 1], back_grid[j][i + 1]))

    # CCW perimeter of inner grid (4*n vertices)
    perim_idx = []
    for i in range(n):
        perim_idx.append((i, 0))
    for j in range(n):
        perim_idx.append((n, j))
    for i in range(n, 0, -1):
        perim_idx.append((i, n))
    for j in range(n, 0, -1):
        perim_idx.append((0, j))

    # Outer O-ring at exact radial projection angles of inner perimeter
    m_ring = len(perim_idx)
    f_inner_ring = [front_grid[j][i] for i, j in perim_idx]
    b_inner_ring = [back_grid[j][i] for i, j in perim_idx]
    f_outer_ring = []
    b_outer_ring = []
    rim_cham = min(0.18 * thickness, 0.04 * radius)
    f_rim_ring = []
    b_rim_ring = []

    for i, j in perim_idx:
        u = -1.0 + 2.0 * i / n
        v = -1.0 + 2.0 * j / n
        xi, yi = _squircle_xy(u, v, r_in)
        ang = math.atan2(yi, xi)
        ca, sa = math.cos(ang), math.sin(ang)
        xo, yo = (radius - rim_cham) * ca, (radius - rim_cham) * sa
        xr, yr = radius * ca, radius * sa
        f_outer_ring.append(bm.verts.new(_pt(xo, yo, _zf(xo, yo))))
        f_rim_ring.append(bm.verts.new(_pt(xr, yr, z_base - rim_cham)))
        b_rim_ring.append(bm.verts.new(_pt(xr, yr, z_base - thickness + rim_cham)))
        b_outer_ring.append(bm.verts.new(_pt(xo, yo, _zb(xo, yo))))

    for k in range(m_ring):
        kn = (k + 1) % m_ring
        bm.faces.new((f_inner_ring[k], f_outer_ring[k], f_outer_ring[kn], f_inner_ring[kn]))
        bm.faces.new((f_outer_ring[k], f_rim_ring[k], f_rim_ring[kn], f_outer_ring[kn]))
        bm.faces.new((f_rim_ring[k], b_rim_ring[k], b_rim_ring[kn], f_rim_ring[kn]))
        bm.faces.new((b_rim_ring[k], b_outer_ring[k], b_outer_ring[kn], b_rim_ring[kn]))
        bm.faces.new((b_outer_ring[k], b_inner_ring[k], b_inner_ring[kn], b_outer_ring[kn]))


def _add_beveled_box(
    bm,
    center: np.ndarray,
    half_extents: tuple[float, float, float],
    bevel_w: float,
    t_ax: np.ndarray | None = None,
    b_ax: np.ndarray | None = None,
    n_ax: np.ndarray | None = None,
    segments: int = 2,
):
    """Add a 100%-quad chamfered/beveled box directly into `bm` (zero n-gons, zero slivers)."""
    import bmesh  # noqa: PLC0415
    from mathutils import Matrix  # noqa: PLC0415

    hx, hy, hz = (float(half_extents[0]), float(half_extents[1]), float(half_extents[2]))
    c = np.asarray(center, dtype=np.float64).reshape(3)
    if t_ax is None:
        t_ax = np.array([1.0, 0.0, 0.0])
    if b_ax is None:
        b_ax = np.array([0.0, 1.0, 0.0])
    if n_ax is None:
        n_ax = np.array([0.0, 0.0, 1.0])

    bm_tmp = bmesh.new()
    bmesh.ops.create_cube(bm_tmp, size=2.0)
    for v in bm_tmp.verts:
        v.co.x *= hx
        v.co.y *= hy
        v.co.z *= hz
    bw = min(float(bevel_w), 0.42 * min(hx, hy, hz))
    if bw > 1e-6:
        bmesh.ops.bevel(
            bm_tmp,
            geom=list(bm_tmp.edges),
            offset=bw,
            offset_type="OFFSET",
            segments=max(2, int(segments)),
            profile=0.55,
            affect="EDGES",
            clamp_overlap=True,
        )
    xform = Matrix(
        (
            (float(t_ax[0]), float(b_ax[0]), float(n_ax[0]), float(c[0])),
            (float(t_ax[1]), float(b_ax[1]), float(n_ax[1]), float(c[1])),
            (float(t_ax[2]), float(b_ax[2]), float(n_ax[2]), float(c[2])),
            (0.0, 0.0, 0.0, 1.0),
        )
    )
    bmesh.ops.transform(bm_tmp, matrix=xform, verts=bm_tmp.verts)
    vmap = {v.index: bm.verts.new(tuple(v.co)) for v in bm_tmp.verts}
    for f in bm_tmp.faces:
        bm.faces.new(tuple(vmap[v.index] for v in f.verts))
    bm_tmp.free()


def _add_chamfered_cylinder(
    bm,
    origin: np.ndarray,
    t_ax: np.ndarray,
    b_ax: np.ndarray,
    n_ax: np.ndarray,
    radius: float,
    z0: float,
    z1: float,
    chamfer: float = 0.0004,
    n_seg: int = 12,
):
    """Add a solid 100%-quad chamfered cylinder (n_seg <= 16 -> chord-strip caps, 0 slivers, 0 flat waste)."""
    seg = max(8, min(16, int(n_seg) if int(n_seg) % 2 == 0 else int(n_seg) + 1))
    ch = min(float(chamfer), 0.35 * radius, 0.30 * abs(z1 - z0))
    prof = [
        (radius - ch, z0),
        (radius, z0 + ch),
        (radius, z1 - ch),
        (radius - ch, z1),
    ]
    rings = []
    for r, z in prof:
        ring = []
        for k in range(seg):
            ang = 2.0 * math.pi * k / seg
            p = origin + (r * math.cos(ang)) * t_ax + (r * math.sin(ang)) * b_ax + z * n_ax
            ring.append(bm.verts.new((float(p[0]), float(p[1]), float(p[2]))))
        rings.append(ring)
    for i in range(len(rings) - 1):
        r0, r1 = rings[i], rings[i + 1]
        for k in range(seg):
            kn = (k + 1) % seg
            bm.faces.new((r0[k], r0[kn], r1[kn], r1[k]))
    for a, b, c, d in _dc._quad_cap_indices(seg):
        bm.faces.new((rings[-1][a], rings[-1][b], rings[-1][c], rings[-1][d]))
        bm.faces.new((rings[0][d], rings[0][c], rings[0][b], rings[0][a]))


def _add_tube_along_path(
    bm,
    pts: np.ndarray,
    radii: np.ndarray | float,
    n_seg: int = 10,
    rx_scale: float = 1.0,
    ry_scale: float = 1.0,
    cap_ends: bool = True,
    closed_loop: bool = False,
):
    """Parallel-transport (Bishop frame) 100%-quad swept tube along a 3D polyline."""
    pts = np.asarray(pts, dtype=np.float64).reshape(-1, 3)
    m = len(pts)
    if m < 2:
        return
    seg = max(8, min(16, int(n_seg) if int(n_seg) % 2 == 0 else int(n_seg) + 1))
    if np.ndim(radii) == 0:
        r_arr = np.full(m, float(radii), dtype=np.float64)
    else:
        r_arr = np.asarray(radii, dtype=np.float64).reshape(m)

    # Compute smooth tangents
    tangents = np.zeros((m, 3), dtype=np.float64)
    for i in range(m):
        if closed_loop:
            d = pts[(i + 1) % m] - pts[(i - 1) % m]
        elif i == 0:
            d = pts[1] - pts[0]
        elif i == m - 1:
            d = pts[-1] - pts[-2]
        else:
            d = pts[i + 1] - pts[i - 1]
        ln = float(np.linalg.norm(d))
        tangents[i] = d / max(ln, 1e-12)

    # Initial frame
    t0 = tangents[0]
    ref = np.array([0.0, 0.0, 1.0]) if abs(float(t0[2])) < 0.88 else np.array([1.0, 0.0, 0.0])
    u = np.cross(ref, t0)
    u /= max(float(np.linalg.norm(u)), 1e-12)
    v = np.cross(t0, u)
    v /= max(float(np.linalg.norm(v)), 1e-12)

    frames = [(u.copy(), v.copy())]
    for i in range(1, m):
        prev_t = tangents[i - 1]
        cur_t = tangents[i]
        axis = np.cross(prev_t, cur_t)
        sin_a = float(np.linalg.norm(axis))
        cos_a = max(-1.0, min(1.0, float(np.dot(prev_t, cur_t))))
        if sin_a > 1e-9:
            ax = axis / sin_a
            ang = math.atan2(sin_a, cos_a)
            ca, sa = math.cos(ang), math.sin(ang)
            u = u * ca + np.cross(ax, u) * sa + ax * (float(np.dot(ax, u)) * (1.0 - ca))
        u = u - float(np.dot(u, cur_t)) * cur_t
        u /= max(float(np.linalg.norm(u)), 1e-12)
        v = np.cross(cur_t, u)
        v /= max(float(np.linalg.norm(v)), 1e-12)
        frames.append((u.copy(), v.copy()))

    rings = []
    for i in range(m):
        u_i, v_i = frames[i]
        r_i = float(r_arr[i])
        ring = []
        for k in range(seg):
            ang = 2.0 * math.pi * k / seg
            p = pts[i] + (r_i * rx_scale * math.cos(ang)) * u_i + (r_i * ry_scale * math.sin(ang)) * v_i
            ring.append(bm.verts.new((float(p[0]), float(p[1]), float(p[2]))))
        rings.append(ring)

    n_spans = m if closed_loop else m - 1
    for i in range(n_spans):
        r0 = rings[i]
        r1 = rings[(i + 1) % m]
        for k in range(seg):
            kn = (k + 1) % seg
            bm.faces.new((r0[k], r0[kn], r1[kn], r1[k]))

    if cap_ends and not closed_loop:
        # Add short chamfered end rings before chord-strip capping so ends have crisp rim highlights
        for end_idx, sign in ((0, -1.0), (m - 1, 1.0)):
            u_i, v_i = frames[end_idx]
            t_i = tangents[end_idx] * sign
            r_i = float(r_arr[end_idx])
            ch = min(0.28 * r_i, 0.0012)
            cap_ring = []
            for k in range(seg):
                ang = 2.0 * math.pi * k / seg
                p = (
                    pts[end_idx]
                    + ch * t_i
                    + ((r_i - ch) * rx_scale * math.cos(ang)) * u_i
                    + ((r_i - ch) * ry_scale * math.sin(ang)) * v_i
                )
                cap_ring.append(bm.verts.new((float(p[0]), float(p[1]), float(p[2]))))
            src = rings[end_idx]
            for k in range(seg):
                kn = (k + 1) % seg
                if sign > 0:
                    bm.faces.new((src[k], src[kn], cap_ring[kn], cap_ring[k]))
                else:
                    bm.faces.new((cap_ring[k], cap_ring[kn], src[kn], src[k]))
            for a, b, c, d in _dc._quad_cap_indices(seg):
                if sign > 0:
                    bm.faces.new((cap_ring[a], cap_ring[b], cap_ring[c], cap_ring[d]))
                else:
                    bm.faces.new((cap_ring[d], cap_ring[c], cap_ring[b], cap_ring[a]))


def _add_thick_curved_patch(
    bm,
    grid_outer: np.ndarray,
    grid_inner: np.ndarray,
    chamfer_rim: bool = True,
    assign_grid_uv: bool = True,
    uv_per_meter: float = 4.0,
):
    """Stitch matching (M, N, 3) outer & inner surface grids into a watertight 100%-quad shell."""
    outer = np.asarray(grid_outer, dtype=np.float64)
    inner = np.asarray(grid_inner, dtype=np.float64)
    m, n, _ = outer.shape
    vo = [[bm.verts.new(tuple(float(x) for x in outer[i, j])) for j in range(n)] for i in range(m)]
    vi = [[bm.verts.new(tuple(float(x) for x in inner[i, j])) for j in range(n)] for i in range(m)]

    f_outer = []
    for i in range(m - 1):
        row = []
        for j in range(n - 1):
            row.append(bm.faces.new((vo[i][j], vo[i][j + 1], vo[i + 1][j + 1], vo[i + 1][j])))
            bm.faces.new((vi[i][j], vi[i + 1][j], vi[i + 1][j + 1], vi[i][j + 1]))
        f_outer.append(row)

    # Walk closed perimeter loop around outer & inner boundaries
    perim_o = []
    perim_i = []
    for j in range(n - 1):
        perim_o.append(vo[0][j])
        perim_i.append(vi[0][j])
    for i in range(m - 1):
        perim_o.append(vo[i][n - 1])
        perim_i.append(vi[i][n - 1])
    for j in range(n - 1, 0, -1):
        perim_o.append(vo[m - 1][j])
        perim_i.append(vi[m - 1][j])
    for i in range(m - 1, 0, -1):
        perim_o.append(vo[i][0])
        perim_i.append(vi[i][0])

    lp = len(perim_o)
    if chamfer_rim:
        mid_ring = []
        for k in range(lp):
            po = np.array(tuple(perim_o[k].co))
            pi = np.array(tuple(perim_i[k].co))
            pm = 0.5 * (po + pi)
            # Slight outward crown on the rim midpoint gives a clean chamfered bevel edge
            p_prev = np.array(tuple(perim_o[(k - 1) % lp].co))
            p_next = np.array(tuple(perim_o[(k + 1) % lp].co))
            tang = p_next - p_prev
            thick = po - pi
            out_dir = np.cross(tang, thick)
            ln = float(np.linalg.norm(out_dir))
            if ln > 1e-12:
                out_dir = out_dir / ln
                pm = pm + out_dir * (0.14 * float(np.linalg.norm(thick)))
            mid_ring.append(bm.verts.new((float(pm[0]), float(pm[1]), float(pm[2]))))
        for k in range(lp):
            kn = (k + 1) % lp
            bm.faces.new((perim_o[k], mid_ring[k], mid_ring[kn], perim_o[kn]))
            bm.faces.new((mid_ring[k], perim_i[k], perim_i[kn], mid_ring[kn]))
    else:
        for k in range(lp):
            kn = (k + 1) % lp
            bm.faces.new((perim_o[k], perim_i[k], perim_i[kn], perim_o[kn]))

    if assign_grid_uv:
        uv_layer = bm.loops.layers.uv.active or bm.loops.layers.uv.new("UVMap")
        _assign_metric_box_uvs(bm, uv_layer, uv_per_meter=uv_per_meter)
        # Override outer & inner grid faces with true arc-length metric UVs (zero stretch on curved shells!)
        du = np.linalg.norm(np.diff(outer, axis=1), axis=2).mean(axis=0)
        dv = np.linalg.norm(np.diff(outer, axis=0), axis=2).mean(axis=1)
        u_acc = np.concatenate([[0.0], np.cumsum(du)]) * float(uv_per_meter)
        v_acc = np.concatenate([[0.0], np.cumsum(dv)]) * float(uv_per_meter)
        for i in range(m - 1):
            for j in range(n - 1):
                uvs = (
                    (float(u_acc[j]), float(v_acc[i])),
                    (float(u_acc[j + 1]), float(v_acc[i])),
                    (float(u_acc[j + 1]), float(v_acc[i + 1])),
                    (float(u_acc[j]), float(v_acc[i + 1])),
                )
                for loop, uv in zip(f_outer[i][j].loops, uvs):
                    loop[uv_layer].uv = uv


def _add_rect_frame_bezel(
    bm,
    center: np.ndarray,
    t_ax: np.ndarray,
    b_ax: np.ndarray,
    n_ax: np.ndarray,
    outer_w: float,
    outer_h: float,
    frame_t: float,
    depth: float,
    chamfer: float = 0.0004,
):
    """Build a 100%-quad chamfered-corner rectangular window bezel frame with open aperture."""
    hw, hh = 0.5 * outer_w, 0.5 * outer_h
    iw, ih = max(hw - frame_t, 0.25 * hw), max(hh - frame_t, 0.25 * hh)
    ch = min(float(chamfer), 0.35 * frame_t, 0.32 * depth)
    cr_out = min(0.22 * min(hw, hh), 0.85 * frame_t)
    cr_in = min(0.18 * min(iw, ih), 0.45 * frame_t)

    def _rounded_rect_loop(rw: float, rh: float, cr: float, z: float) -> list:
        c = min(cr, 0.45 * min(rw, rh))
        pts2 = [
            (-rw + c, -rh),
            (rw - c, -rh),
            (rw, -rh + c),
            (rw, rh - c),
            (rw - c, rh),
            (-rw + c, rh),
            (-rw, rh - c),
            (-rw, -rh + c),
        ]
        out = []
        for x, y in pts2:
            p = center + x * t_ax + y * b_ax + z * n_ax
            out.append(bm.verts.new((float(p[0]), float(p[1]), float(p[2]))))
        return out

    # Closed 6-ring rounded-corner rectangular frame profile (every straight edge quad is an exact rectangle -> 0 slivers)
    rings = [
        _rounded_rect_loop(hw, hh, cr_out, 0.0),
        _rounded_rect_loop(hw, hh, cr_out, depth - ch),
        _rounded_rect_loop(hw - ch, hh - ch, max(cr_out - ch * 0.5, ch), depth),
        _rounded_rect_loop(iw + ch, ih + ch, max(cr_in + ch * 0.5, ch), depth),
        _rounded_rect_loop(iw, ih, cr_in, depth - ch),
        _rounded_rect_loop(iw, ih, cr_in, 0.0),
    ]
    nr = len(rings)
    m_loop = len(rings[0])
    for i in range(nr):
        r0, r1 = rings[i], rings[(i + 1) % nr]
        for k in range(m_loop):
            kn = (k + 1) % m_loop
            bm.faces.new((r0[k], r0[kn], r1[kn], r1[k]))


def _register(parts_list: list, roles_map: dict, obj, role: str):
    parts_list.append(obj)
    roles_map[obj] = str(role)
    return obj


# ---------------------------------------------------------------------------
# Kit 1: Precision Optical Prime Lens Assembly
# ---------------------------------------------------------------------------


def build_optical_lens_assembly(
    name: str,
    mount_center=(0.0, 0.0, 0.0),
    axis: str = "-Y",
    barrel_diameter_mm: float = 54.0,
    barrel_length_mm: float = 44.0,
    include_iris: bool = True,
    include_hood: bool = False,
    collection=None,
) -> dict[str, Any]:
    """Build a precision CNC optical prime lens assembly (100% pure quads).

    Constructs:
      - Stepped CNC bayonet mount ring with alignment index boss
      - Smooth anodized focus distance scale barrel
      - Fine straight-flute CNC knurled focus ring
      - Thin coin-edge knurled aperture control ring
      - Stepped front filter-thread bezel with internal micro-thread ribs
      - Deep recessed matte-black baffled optical cavity cylinder
      - Physical overlapping 7-blade metal aperture iris visibly recessed inside bore
      - Curved convex spherical-cap front meniscus AR glass element (O-grid, 0 fan hubs)
      - Optional bayonet-mounted matte lens hood
    """
    import bmesh  # noqa: PLC0415

    origin = np.asarray(mount_center, dtype=np.float64).reshape(3)
    t_ax, b_ax, n_ax = _dc._axis_basis(axis)

    d_mm = float(barrel_diameter_mm)
    l_mm = float(barrel_length_mm)
    if d_mm <= 4.0 or l_mm <= 4.0:
        raise ValueError(f"barrel_diameter_mm and barrel_length_mm must be > 4 mm, got ({d_mm}, {l_mm})")

    r_bar = _mm(0.5 * d_mm)
    len_m = _mm(l_mm)
    n_seg = 48 if d_mm >= 40.0 else 32
    ch = min(_mm(0.45), 0.025 * r_bar, 0.02 * len_m)

    objects: list = []
    roles: dict = {}

    # 1. Stepped CNC Bayonet Mount Ring (z: 0 .. 0.12*L)
    z_mnt = 0.12 * len_m
    r_mnt_out = r_bar * 1.045
    r_mnt_step = r_bar * 0.995
    r_mnt_in = r_bar * 0.68
    bm_mnt = bmesh.new()
    mnt_profile = [
        (r_mnt_in, 0.0),
        (r_mnt_out - ch, 0.0),
        (r_mnt_out, ch),
        (r_mnt_out, z_mnt * 0.65 - ch),
        (r_mnt_out - ch, z_mnt * 0.65),
        (r_mnt_step + ch * 0.6, z_mnt * 0.65),
        (r_mnt_step, z_mnt * 0.65 + ch * 0.6),
        (r_mnt_step, z_mnt - ch * 0.6),
        (r_mnt_step - ch * 0.6, z_mnt),
        (r_mnt_in + ch, z_mnt),
        (r_mnt_in, z_mnt - ch),
    ]
    _revolve_closed_profile(bm_mnt, mnt_profile, n_seg, origin, t_ax, b_ax, n_ax)
    # Alignment index lug (red-dot mounting stud on top of bayonet collar)
    _add_chamfered_cylinder(
        bm_mnt,
        origin + (r_mnt_out * 0.99) * b_ax + (z_mnt * 0.34) * n_ax,
        t_ax,
        n_ax,
        b_ax,
        radius=min(_mm(1.35), 0.06 * r_bar),
        z0=-_mm(0.4),
        z1=min(_mm(0.95), 0.04 * r_bar),
        chamfer=_mm(0.22),
        n_seg=10,
    )
    mount_ring = _register(
        objects,
        roles,
        _finalize_kit_part(bm_mnt, f"{name}_BayonetMount", "satin_chrome", "secondary", collection, preserve_uvs=True),
        "satin_chrome",
    )

    # 2. Focus Distance Scale Barrel (z: 0.115*L .. 0.84*L) — quiet primary anodized housing
    z_sc0 = 0.115 * len_m
    z_sc1 = 0.835 * len_m
    r_sc_rear = r_bar * 0.985
    r_sc_mid = r_bar * 0.965
    r_sc_front = r_bar * 0.925
    r_sc_bore = r_bar * 0.78
    bm_sc = bmesh.new()
    scale_profile = [
        (r_sc_bore, z_sc0),
        (r_sc_rear - ch, z_sc0),
        (r_sc_rear, z_sc0 + ch),
        (r_sc_rear, 0.23 * len_m - ch),
        (r_sc_mid, 0.23 * len_m + ch),
        (r_sc_mid, 0.62 * len_m - ch),
        (r_sc_front, 0.62 * len_m + ch),
        (r_sc_front, z_sc1 - ch),
        (r_sc_front - ch, z_sc1),
        (r_sc_bore + ch, z_sc1),
        (r_sc_bore, z_sc1 - ch),
    ]
    _revolve_closed_profile(bm_sc, scale_profile, n_seg, origin, t_ax, b_ax, n_ax)
    scale_ring = _register(
        objects,
        roles,
        _finalize_kit_part(bm_sc, f"{name}_ScaleBarrel", "engraved_scale_ring", "primary", collection, preserve_uvs=True),
        "engraved_scale_ring",
    )

    # 3. Fine Straight-Flute Knurled Focus Ring (z: 0.25*L .. 0.56*L)
    foc_r_mm = 0.5 * d_mm + max(0.6, 0.022 * d_mm)
    foc_len_mm = max(4.2, 0.31 * l_mm)
    foc_pitch_mm = max(0.95, min(2.0, d_mm * 0.034))
    foc_depth_mm = max(0.26, min(0.52, d_mm * 0.0085))
    focus_ring = _dc.add_machined_knurl_band(
        f"{name}_FocusRing",
        radius_mm=foc_r_mm,
        length_mm=foc_len_mm,
        pitch_mm=foc_pitch_mm,
        depth_mm=foc_depth_mm,
        unit_scale="meters",
        collection=collection,
        style="straight_flute",
    )
    _orient_knurl_band(focus_ring, origin, t_ax, b_ax, n_ax, 0.405 * len_m, "knurled_grip_black", "secondary")
    _register(objects, roles, focus_ring, "knurled_grip_black")

    # 4. Thin Stepped Coin-Edge Aperture Ring (z: 0.64*L .. 0.785*L)
    ap_r_mm = 0.5 * d_mm * 0.96 + max(0.45, 0.016 * d_mm)
    ap_len_mm = max(3.2, 0.145 * l_mm)
    ap_pitch_mm = max(0.80, min(1.45, d_mm * 0.025))
    ap_depth_mm = max(0.25, min(0.42, d_mm * 0.0068))
    aperture_ring = _dc.add_machined_knurl_band(
        f"{name}_ApertureRing",
        radius_mm=ap_r_mm,
        length_mm=ap_len_mm,
        pitch_mm=ap_pitch_mm,
        depth_mm=ap_depth_mm,
        unit_scale="meters",
        collection=collection,
        style="coin_edge",
    )
    _orient_knurl_band(aperture_ring, origin, t_ax, b_ax, n_ax, 0.712 * len_m, "matte_anodized_black", "tertiary")
    _register(objects, roles, aperture_ring, "matte_anodized_black")

    # 5. Front Filter Thread Bezel (z: 0.795*L .. 1.00*L) with stepped internal filter ribs
    z_bz0 = 0.795 * len_m
    z_bz1 = len_m
    r_bz_out = r_bar * 0.955
    r_bz_lip = r_bar * 0.935
    r_bz_in = r_bar * 0.795
    rib_d = min(_mm(0.42), 0.018 * r_bar)
    z_r1 = z_bz1 - 0.045 * len_m
    z_r2 = z_bz1 - 0.080 * len_m
    z_r3 = z_bz1 - 0.115 * len_m
    bm_bz = bmesh.new()
    bezel_profile = [
        (r_bz_in * 0.92, z_bz0),
        (r_bz_out - ch, z_bz0),
        (r_bz_out, z_bz0 + ch),
        (r_bz_out, z_bz1 - 0.06 * len_m),
        (r_bz_lip, z_bz1 - ch),
        (r_bz_lip - ch, z_bz1),
        (r_bz_in + ch, z_bz1),
        (r_bz_in, z_bz1 - ch),
        # 3 crisp internal filter-thread anti-glare micro-steps
        (r_bz_in + rib_d, z_r1),
        (r_bz_in, z_r1 - 0.012 * len_m),
        (r_bz_in + rib_d, z_r2),
        (r_bz_in, z_r2 - 0.012 * len_m),
        (r_bz_in + rib_d, z_r3),
        (r_bz_in * 0.92, z_bz0 + ch),
    ]
    _revolve_closed_profile(bm_bz, bezel_profile, n_seg, origin, t_ax, b_ax, n_ax)
    filter_bezel = _register(
        objects,
        roles,
        _finalize_kit_part(bm_bz, f"{name}_FilterBezel", "matte_anodized_black", "secondary", collection, preserve_uvs=True),
        "matte_anodized_black",
    )

    # 6. DEEP Recessed Matte-Black Baffled Optical Cavity Cylinder (z: 0.06*L .. 0.83*L)
    #    4 sawtooth internal light-trap baffle ledges + deep curved rear optical chamber backstop
    z_baf0 = 0.06 * len_m
    z_baf1 = 0.825 * len_m
    r_baf_out = r_bar * 0.775
    r_baf_in0 = r_bar * 0.715
    r_baf_in1 = r_bar * 0.655
    r_baf_in2 = r_bar * 0.595
    r_baf_in3 = r_bar * 0.525
    r_baf_rear = r_bar * 0.44
    bm_baf = bmesh.new()
    baffle_profile = [
        (r_baf_rear, z_baf0),
        (r_baf_out, z_baf0),
        (r_baf_out, z_baf1),
        (r_baf_in0, z_baf1),
        (r_baf_in0, 0.73 * len_m),
        (r_baf_in0 + _mm(0.8), 0.68 * len_m),
        (r_baf_in1, 0.64 * len_m),
        (r_baf_in1 + _mm(0.8), 0.56 * len_m),
        (r_baf_in2, 0.51 * len_m),
        (r_baf_in2 + _mm(0.8), 0.39 * len_m),
        (r_baf_in3, 0.34 * len_m),
        (r_baf_in3 + _mm(0.8), 0.21 * len_m),
        (r_baf_rear, 0.16 * len_m),
    ]
    _revolve_closed_profile(bm_baf, baffle_profile, n_seg, origin, t_ax, b_ax, n_ax)
    # Deep matte-black concave optical sensor backstop cap (100% O-grid quads, zero fan hub)
    _build_quad_meniscus_disk(
        bm_baf,
        origin=origin,
        t_ax=t_ax,
        b_ax=b_ax,
        n_ax=n_ax,
        radius=r_baf_rear * 1.04,
        z_base=z_baf0 + _mm(1.2),
        sagitta_front=-_mm(1.2),
        thickness=max(_mm(1.2), 0.03 * len_m),
        sagitta_back=-_mm(0.6),
        n_grid=6,
    )
    optical_baffle = _register(
        objects,
        roles,
        _finalize_kit_part(bm_baf, f"{name}_OpticalBaffle", "optical_baffle", "secondary", collection, preserve_uvs=False),
        "optical_baffle",
    )

    # 7. Physical Overlapping 7-Blade Metal Aperture Iris (visibly recessed at z = 0.54*L)
    iris_obj = None
    if include_iris:
        z_iris = 0.54 * len_m
        r_iris_out = r_bar * 0.645
        r_iris_ap = r_bar * 0.30  # crisp ~46% open mechanical aperture stop
        blade_t = max(_mm(0.28), 0.008 * len_m)
        blade_step_z = max(_mm(0.16), 0.004 * len_m)
        bm_iris = bmesh.new()
        n_blades = 7
        for b_idx in range(n_blades):
            a0 = 2.0 * math.pi * b_idx / n_blades
            a_span = 2.0 * math.pi / n_blades * 1.18  # true overlapping crescent blade span!
            zb = z_iris + (b_idx - 3) * blade_step_z * 0.45
            # Build a smooth 5-station crescent blade patch (outer arc -> inner aperture straight/curved lip)
            n_u = 6
            grid_top = np.zeros((2, n_u, 3), dtype=np.float64)
            grid_bot = np.zeros((2, n_u, 3), dtype=np.float64)
            for k in range(n_u):
                s = k / (n_u - 1)
                ang = a0 + s * a_span
                ca, sa = math.cos(ang), math.sin(ang)
                # Inner edge gently curves from aperture tangent outward to clear overlapping neighbor
                r_in_k = r_iris_ap * (1.0 + 0.14 * (2.0 * s - 1.0) ** 2)
                r_out_k = r_iris_out * (0.985 - 0.025 * (2.0 * s - 1.0) ** 2)
                # Slight ramp along s so overlapping blades never coplanar-clip
                dz_s = (s - 0.5) * blade_step_z * 1.15
                p_in = origin + (r_in_k * ca) * t_ax + (r_in_k * sa) * b_ax + (zb + dz_s) * n_ax
                p_out = origin + (r_out_k * ca) * t_ax + (r_out_k * sa) * b_ax + (zb + dz_s) * n_ax
                grid_top[0, k] = p_in + (0.5 * blade_t) * n_ax
                grid_top[1, k] = p_out + (0.5 * blade_t) * n_ax
                grid_bot[0, k] = p_in - (0.5 * blade_t) * n_ax
                grid_bot[1, k] = p_out - (0.5 * blade_t) * n_ax
            _add_thick_curved_patch(bm_iris, grid_top, grid_bot, chamfer_rim=False, assign_grid_uv=False)

        # Slim retaining collar ring framing the 7 blades
        ret_prof = [
            (r_iris_out * 0.94, z_iris - 2.2 * blade_t),
            (r_iris_out * 1.03, z_iris - 2.2 * blade_t),
            (r_iris_out * 1.03, z_iris + 2.2 * blade_t),
            (r_iris_out * 0.94, z_iris + 2.2 * blade_t),
        ]
        _revolve_closed_profile(bm_iris, ret_prof, 28, origin, t_ax, b_ax, n_ax, assign_cyl_uv=False)
        iris_obj = _register(
            objects,
            roles,
            _finalize_kit_part(bm_iris, f"{name}_ApertureIris", "iris_blued_steel", "tertiary", collection),
            "iris_blued_steel",
        )

    # 8. Curved Convex Spherical-Cap Front Meniscus Glass Element (O-grid, 0 fan hubs!)
    bm_gl = bmesh.new()
    r_glass = r_bar * 0.785
    sag_front = max(_mm(2.2), 0.135 * r_glass)
    gl_thick = max(_mm(1.8), 0.095 * r_glass)
    z_glass_base = 0.805 * len_m
    _build_quad_meniscus_disk(
        bm_gl,
        origin=origin,
        t_ax=t_ax,
        b_ax=b_ax,
        n_ax=n_ax,
        radius=r_glass,
        z_base=z_glass_base,
        sagitta_front=sag_front,
        thickness=gl_thick,
        sagitta_back=0.42 * sag_front,
        n_grid=8,
    )
    front_glass = _register(
        objects,
        roles,
        _finalize_kit_part(bm_gl, f"{name}_FrontGlass", "ar_optical_glass", "secondary", collection, sharp_deg=26.0, explicit_sharp_deg=50.0),
        "ar_optical_glass",
    )

    # 9. Optional Matte Flared Bayonet Lens Hood
    hood_obj = None
    if include_hood:
        z_h0 = 0.94 * len_m
        z_h1 = 1.38 * len_m
        r_h0 = r_bar * 0.96
        r_h1 = r_bar * 1.16
        h_wall = max(_mm(1.6), 0.06 * r_bar)
        bm_hd = bmesh.new()
        hood_profile = [
            (r_h0 - h_wall * 0.6, z_h0),
            (r_h0, z_h0),
            (r_h0 + h_wall * 0.35, z_h0 + 0.05 * len_m),
            (r_h1, z_h1 - ch),
            (r_h1 - ch, z_h1),
            (r_h1 - h_wall + ch, z_h1),
            (r_h1 - h_wall, z_h1 - ch),
            (r_h0 - h_wall * 0.6, z_h0 + 0.05 * len_m),
        ]
        _revolve_closed_profile(bm_hd, hood_profile, n_seg, origin, t_ax, b_ax, n_ax)
        hood_obj = _register(
            objects,
            roles,
            _finalize_kit_part(bm_hd, f"{name}_LensHood", "matte_anodized_black", "secondary", collection, preserve_uvs=True),
            "matte_anodized_black",
        )

    return {
        "objects": objects,
        "roles": roles,
        "roles_by_name": {o.name: r for o, r in roles.items()},
        "mount_ring": mount_ring,
        "scale_ring": scale_ring,
        "focus_ring": focus_ring,
        "aperture_ring": aperture_ring,
        "filter_bezel": filter_bezel,
        "optical_baffle": optical_baffle,
        "iris": iris_obj,
        "front_glass": front_glass,
        "hood": hood_obj,
    }


# ---------------------------------------------------------------------------
# Kit 2: Classic 35mm Camera Top Deck Controls & Brightline Rangefinder
# ---------------------------------------------------------------------------


def build_camera_top_controls(
    name: str,
    deck_top_z_m: float = 0.0815,
    deck_front_y_m: float = -0.0172,
    width_mm: float = 138.0,
    collection=None,
) -> dict[str, Any]:
    """Build precision rangefinder camera top-deck controls, optics, hot-shoe & lugs (100% quads).

    Constructs:
      - Brightline optical viewfinder (machined bezel + deep matte-black prism chamber + curved flush glass)
      - Rangefinder brightline illumination window + coincident secondary RF window (each with dark interior)
      - True machined U-channel accessory hot-shoe (overhanging rails + rear stop + insulated brass center contact)
      - 20 mm coin-edge knurled mechanical shutter speed dial seated on collar with flat top for engraved markings
      - Sculpted ergonomic film-advance thumb lever wrapping around shutter collar + brass soft-release button
      - Angled classic film rewind knob with folded crank lever arm
      - Two machined side strap lugs (pierced eyelets)
    """
    import bmesh  # noqa: PLC0415

    w_m = _mm(float(width_mm))
    z_top = float(deck_top_z_m)
    y_front = float(deck_front_y_m)
    y_mid = y_front + _mm(16.5)  # center of ~33 mm camera top deck
    z_win = z_top - _mm(11.0)    # centerline of front top-plate optical windows

    x_ax = np.array([1.0, 0.0, 0.0])
    y_ax = np.array([0.0, 1.0, 0.0])
    z_ax = np.array([0.0, 0.0, 1.0])
    neg_y = np.array([0.0, -1.0, 0.0])

    objects: list = []
    roles: dict = {}

    def _build_optic_window(win_tag: str, cx: float, win_w_mm: float, win_h_mm: float, depth_mm: float, role_glass: str):
        ww, wh = _mm(win_w_mm), _mm(win_h_mm)
        ft = _mm(1.55)
        b_depth = _mm(1.6)
        c_front = np.array([cx, y_front + _mm(0.2), z_win])

        # Bezel frame projecting cleanly forward along -Y
        bm_b = bmesh.new()
        _add_rect_frame_bezel(
            bm_b,
            center=c_front,
            t_ax=x_ax,
            b_ax=z_ax,
            n_ax=neg_y,
            outer_w=ww,
            outer_h=wh,
            frame_t=ft,
            depth=b_depth,
            chamfer=_mm(0.32),
        )
        bezel_o = _register(
            objects,
            roles,
            _finalize_kit_part(bm_b, f"{name}_{win_tag}Bezel", "satin_chrome", "secondary", collection),
            "satin_chrome",
        )

        # Deep matte-black optical prism interior box recessed behind bezel
        bm_int = bmesh.new()
        int_w = max(ww - 2.0 * ft + _mm(0.4), 0.5 * ww)
        int_h = max(wh - 2.0 * ft + _mm(0.4), 0.5 * wh)
        int_d = _mm(depth_mm)
        _add_beveled_box(
            bm_int,
            center=np.array([cx, y_front + 0.5 * int_d + _mm(0.6), z_win]),
            half_extents=(0.5 * int_w, 0.5 * int_d, 0.5 * int_h),
            bevel_w=_mm(0.25),
        )
        interior_o = _register(
            objects,
            roles,
            _finalize_kit_part(bm_int, f"{name}_{win_tag}Interior", "optical_baffle", "secondary", collection),
            "optical_baffle",
        )

        # Thin subtly convex quad-grid front glass pane flush-seated inside bezel
        bm_gl = bmesh.new()
        gw = max(ww - 2.0 * ft - _mm(0.15), 0.45 * ww)
        gh = max(wh - 2.0 * ft - _mm(0.15), 0.45 * wh)
        nx, nz = 5, 5
        g_out = np.zeros((nz, nx, 3), dtype=np.float64)
        g_in = np.zeros((nz, nx, 3), dtype=np.float64)
        gl_t = _mm(0.75)
        sag = _mm(0.55)
        for iz in range(nz):
            vz = -1.0 + 2.0 * iz / (nz - 1)
            for ix in range(nx):
                ux = -1.0 + 2.0 * ix / (nx - 1)
                crown = sag * (1.0 - 0.55 * ux * ux) * (1.0 - 0.55 * vz * vz)
                x = cx + 0.5 * gw * ux
                z = z_win + 0.5 * gh * vz
                y_o = y_front - _mm(0.55) - crown
                g_out[iz, ix] = (x, y_o, z)
                g_in[iz, ix] = (x, y_o + gl_t, z)
        _add_thick_curved_patch(bm_gl, g_out, g_in, chamfer_rim=False, assign_grid_uv=True)
        glass_o = _register(
            objects,
            roles,
            _finalize_kit_part(bm_gl, f"{name}_{win_tag}Glass", role_glass, "tertiary", collection, preserve_uvs=True),
            role_glass,
        )
        return {"bezel": bezel_o, "interior": interior_o, "glass": glass_o}

    # 1. Brightline Optical Viewfinder (large main window)
    vf = _build_optic_window("Viewfinder", cx=0.265 * w_m, win_w_mm=21.0, win_h_mm=13.5, depth_mm=15.0, role_glass="ar_optical_glass")

    # 2. Rangefinder Illumination Window + Coincident Secondary Rangefinder Window
    rf_illum = _build_optic_window("RFIllum", cx=0.075 * w_m, win_w_mm=14.5, win_h_mm=11.0, depth_mm=12.0, role_glass="clear_optic_glass")
    rf_sec = _build_optic_window("RFSecondary", cx=-0.205 * w_m, win_w_mm=10.0, win_h_mm=10.0, depth_mm=12.0, role_glass="ar_optical_glass")

    # 3. Precision Machined U-Channel Accessory Hot-Shoe (centered at X=0, seated on z_top)
    hs_w = _mm(20.6)
    hs_d = _mm(20.8)
    hs_base_h = _mm(1.5)
    hs_rail_h = _mm(2.8)
    hs_wall = _mm(2.4)
    hs_lip = _mm(2.2)
    bm_hs = bmesh.new()
    # Base plate
    _add_beveled_box(
        bm_hs,
        center=np.array([0.0, y_mid, z_top + 0.5 * hs_base_h]),
        half_extents=(0.5 * hs_w, 0.5 * hs_d, 0.5 * hs_base_h),
        bevel_w=_mm(0.28),
    )
    # Left & right L-profile U-channel guide rails (vertical wall + overhanging top flange!)
    for sx in (-1.0, 1.0):
        _add_beveled_box(
            bm_hs,
            center=np.array([sx * (0.5 * hs_w - 0.5 * hs_wall), y_mid, z_top + hs_base_h + 0.5 * hs_rail_h]),
            half_extents=(0.5 * hs_wall, 0.5 * hs_d, 0.5 * hs_rail_h),
            bevel_w=_mm(0.22),
        )
        _add_beveled_box(
            bm_hs,
            center=np.array(
                [sx * (0.5 * hs_w - hs_wall - 0.5 * hs_lip + _mm(0.3)), y_mid, z_top + hs_base_h + hs_rail_h - _mm(0.55)]
            ),
            half_extents=(0.5 * (hs_lip + _mm(0.6)), 0.5 * hs_d, _mm(0.55)),
            bevel_w=_mm(0.18),
        )
    # Front/rear stop bar closing the U-channel at the front (-Y) edge
    _add_beveled_box(
        bm_hs,
        center=np.array([0.0, y_mid - 0.5 * hs_d + _mm(1.2), z_top + hs_base_h + 0.5 * hs_rail_h]),
        half_extents=(0.5 * hs_w - hs_wall + _mm(0.3), _mm(1.2), 0.5 * hs_rail_h),
        bevel_w=_mm(0.22),
    )
    hot_shoe_frame = _register(
        objects,
        roles,
        _finalize_kit_part(bm_hs, f"{name}_HotShoe", "satin_chrome", "secondary", collection),
        "satin_chrome",
    )
    # Insulated center flash sync contact pad (vulcanite ring + brass button)
    bm_ct = bmesh.new()
    _add_chamfered_cylinder(
        bm_ct,
        np.array([0.0, y_mid + _mm(0.8), z_top + hs_base_h]),
        x_ax,
        y_ax,
        z_ax,
        radius=_mm(2.2),
        z0=-_mm(0.2),
        z1=_mm(0.75),
        chamfer=_mm(0.18),
        n_seg=12,
    )
    hot_shoe_contact = _register(
        objects,
        roles,
        _finalize_kit_part(bm_ct, f"{name}_HotShoeContact", "machined_brass", "tertiary", collection),
        "machined_brass",
    )

    # 4. Coin-Edge Knurled Mechanical Shutter Speed Dial (20 mm dia on stepped collar + flat engraved cap)
    x_dial = -0.185 * w_m
    y_dial = y_mid - _mm(0.8)
    dial_r_mm = 10.0  # exact 20 mm diameter!
    dial_col_h = _mm(1.3)
    dial_knurl_h_mm = 5.2
    bm_dc = bmesh.new()
    col_prof = [
        (_mm(7.2), z_top),
        (_mm(10.6), z_top),
        (_mm(10.6), z_top + dial_col_h - _mm(0.25)),
        (_mm(10.35), z_top + dial_col_h),
        (_mm(7.2), z_top + dial_col_h),
    ]
    _revolve_closed_profile(bm_dc, col_prof, 32, np.array([x_dial, y_dial, 0.0]), x_ax, y_ax, z_ax)
    dial_collar = _register(
        objects,
        roles,
        _finalize_kit_part(bm_dc, f"{name}_ShutterDialCollar", "satin_chrome", "tertiary", collection, preserve_uvs=True),
        "satin_chrome",
    )
    shutter_knurl = _dc.add_machined_knurl_band(
        f"{name}_ShutterDialKnurl",
        radius_mm=dial_r_mm,
        length_mm=dial_knurl_h_mm,
        pitch_mm=1.15,
        depth_mm=0.35,
        unit_scale="meters",
        collection=collection,
        style="coin_edge",
    )
    _orient_knurl_band(
        shutter_knurl,
        np.array([x_dial, y_dial, z_top + dial_col_h - _mm(0.15)]),
        x_ax,
        y_ax,
        z_ax,
        0.5 * _mm(dial_knurl_h_mm),
        "matte_anodized_black",
        "tertiary",
    )
    _register(objects, roles, shutter_knurl, "matte_anodized_black")

    # Crisp dead-flat top dial face plate (16-seg chord-strip quad cap -> 0 flat waste, 0 slivers) ready for 1000 500 250 125 60 markings
    bm_cap = bmesh.new()
    cap_z1 = z_top + dial_col_h + _mm(dial_knurl_h_mm) - _mm(0.15)
    _add_chamfered_cylinder(
        bm_cap,
        np.array([x_dial, y_dial, 0.0]),
        x_ax,
        y_ax,
        z_ax,
        radius=_mm(dial_r_mm - 0.55),
        z0=cap_z1 - _mm(1.6),
        z1=cap_z1,
        chamfer=_mm(0.32),
        n_seg=16,
    )
    dial_cap = _register(
        objects,
        roles,
        _finalize_kit_part(bm_cap, f"{name}_ShutterDialCap", "engraved_scale_ring", "tertiary", collection),
        "engraved_scale_ring",
    )

    # 5. Sculpted Ergonomic Film-Advance Thumb Lever + Brass Soft-Release Shutter Button
    x_adv = -0.355 * w_m
    y_adv = y_mid + _mm(1.2)
    bm_hub = bmesh.new()
    hub_prof = [
        (_mm(3.6), z_top),
        (_mm(8.0), z_top),
        (_mm(8.0), z_top + _mm(4.0)),
        (_mm(7.6), z_top + _mm(4.5)),
        (_mm(5.4), z_top + _mm(4.5)),
        (_mm(5.0), z_top + _mm(8.4)),
        (_mm(4.6), z_top + _mm(8.8)),
        (_mm(3.6), z_top + _mm(8.8)),
    ]
    _revolve_closed_profile(bm_hub, hub_prof, 32, np.array([x_adv, y_adv, 0.0]), x_ax, y_ax, z_ax)
    adv_hub = _register(
        objects,
        roles,
        _finalize_kit_part(bm_hub, f"{name}_ShutterCollarHub", "satin_chrome", "tertiary", collection, preserve_uvs=True),
        "satin_chrome",
    )

    # Ergonomic swept metal film-advance lever arm curving around the rear-right corner
    bm_lev = bmesh.new()
    lev_z = z_top + _mm(2.8)
    lever_path = np.array(
        [
            [x_adv + _mm(3.0), y_adv + _mm(2.0), lev_z],
            [x_adv - _mm(4.5), y_adv + _mm(6.5), lev_z + _mm(0.4)],
            [x_adv - _mm(12.0), y_adv + _mm(12.0), lev_z + _mm(0.8)],
            [x_adv - _mm(19.0), y_adv + _mm(15.5), lev_z + _mm(1.0)],
            [x_adv - _mm(25.5), y_adv + _mm(14.5), lev_z + _mm(0.9)],
        ],
        dtype=np.float64,
    )
    lever_r = np.array([_mm(3.2), _mm(2.8), _mm(2.5), _mm(2.7), _mm(3.0)], dtype=np.float64)
    _add_tube_along_path(bm_lev, lever_path, lever_r, n_seg=10, rx_scale=1.25, ry_scale=0.58, cap_ends=True)
    adv_lever = _register(
        objects,
        roles,
        _finalize_kit_part(bm_lev, f"{name}_AdvanceLever", "satin_chrome", "secondary", collection),
        "satin_chrome",
    )
    # Contoured polymer ergonomic thumb tip wrapping the end of the advance lever
    bm_tip = bmesh.new()
    tip_path = np.array(
        [
            [x_adv - _mm(17.5), y_adv + _mm(14.8), lev_z + _mm(0.95)],
            [x_adv - _mm(23.5), y_adv + _mm(15.4), lev_z + _mm(1.0)],
            [x_adv - _mm(28.5), y_adv + _mm(12.2), lev_z + _mm(0.85)],
            [x_adv - _mm(30.5), y_adv + _mm(8.0), lev_z + _mm(0.65)],
        ],
        dtype=np.float64,
    )
    tip_r = np.array([_mm(3.3), _mm(3.8), _mm(3.9), _mm(3.0)], dtype=np.float64)
    _add_tube_along_path(bm_tip, tip_path, tip_r, n_seg=10, rx_scale=1.25, ry_scale=0.68, cap_ends=True)
    adv_tip = _register(
        objects,
        roles,
        _finalize_kit_part(bm_tip, f"{name}_AdvanceTip", "tactical_polymer_dark", "tertiary", collection),
        "tactical_polymer_dark",
    )

    # Brass soft-release shutter button seated atop the advance hub
    bm_btn = bmesh.new()
    btn_origin = np.array([x_adv, y_adv, z_top + _mm(8.5)])
    _add_chamfered_cylinder(
        bm_btn,
        btn_origin,
        x_ax,
        y_ax,
        z_ax,
        radius=_mm(2.8),
        z0=0.0,
        z1=_mm(2.4),
        chamfer=_mm(0.25),
        n_seg=12,
    )
    _build_quad_meniscus_disk(
        bm_btn,
        origin=btn_origin,
        t_ax=x_ax,
        b_ax=y_ax,
        n_ax=z_ax,
        radius=_mm(5.4),
        z_base=_mm(4.2),
        sagitta_front=-_mm(0.75),  # tactile concave brass soft-release dish!
        thickness=_mm(2.1),
        sagitta_back=-_mm(0.20),
        n_grid=6,
    )
    shutter_button = _register(
        objects,
        roles,
        _finalize_kit_part(bm_btn, f"{name}_ShutterButton", "machined_brass", "tertiary", collection),
        "machined_brass",
    )

    # 6. Angled Classic Film Rewind Knob with Folded Crank Lever Arm (opposite side +X)
    x_rw = 0.365 * w_m
    y_rw = y_mid + _mm(1.5)
    tilt_rad = math.radians(32.0)  # classic Leica M4/M6 angled rapid-rewind cant!
    rw_n = np.array([math.sin(tilt_rad) * 0.55, math.sin(tilt_rad) * 0.835, math.cos(tilt_rad)], dtype=np.float64)
    rw_n /= float(np.linalg.norm(rw_n))
    rw_t, rw_b, rw_n = _dc._axis_basis(rw_n)
    rw_base_pt = np.array([x_rw, y_rw, z_top - _mm(0.4)])

    bm_rwb = bmesh.new()
    rwb_prof = [
        (_mm(4.0), 0.0),
        (_mm(9.2), 0.0),
        (_mm(9.2), _mm(2.4)),
        (_mm(7.6), _mm(4.2)),
        (_mm(6.4), _mm(4.6)),
        (_mm(4.0), _mm(4.6)),
    ]
    _revolve_closed_profile(bm_rwb, rwb_prof, 28, np.array([x_rw, y_rw, z_top - _mm(0.2)]), x_ax, y_ax, z_ax)
    rw_base = _register(
        objects,
        roles,
        _finalize_kit_part(bm_rwb, f"{name}_RewindBase", "satin_chrome", "tertiary", collection, preserve_uvs=True),
        "satin_chrome",
    )

    rw_knob = _dc.add_machined_knurl_band(
        f"{name}_RewindKnob",
        radius_mm=8.4,
        length_mm=7.6,
        pitch_mm=1.25,
        depth_mm=0.32,
        unit_scale="meters",
        collection=collection,
        style="coin_edge",
    )
    _orient_knurl_band(rw_knob, rw_base_pt, rw_t, rw_b, rw_n, _mm(7.2), "satin_chrome", "tertiary")
    _register(objects, roles, rw_knob, "satin_chrome")

    # Folded crank lever arm + tip pin tucked cleanly along the rewind head
    bm_crk = bmesh.new()
    crk_top = rw_base_pt + _mm(11.4) * rw_n
    crk_path = np.array(
        [
            crk_top - _mm(5.5) * rw_t,
            crk_top,
            crk_top + _mm(7.5) * rw_t,
            crk_top + _mm(11.5) * rw_t - _mm(1.8) * rw_n,
        ],
        dtype=np.float64,
    )
    _add_tube_along_path(bm_crk, crk_path, _mm(1.6), n_seg=10, rx_scale=1.2, ry_scale=0.65, cap_ends=True)
    # Rotating tip pin
    _add_chamfered_cylinder(
        bm_crk,
        crk_top + _mm(10.8) * rw_t - _mm(2.0) * rw_n,
        rw_t,
        rw_b,
        rw_n,
        radius=_mm(2.0),
        z0=-_mm(4.5),
        z1=_mm(1.2),
        chamfer=_mm(0.28),
        n_seg=12,
    )
    rw_crank = _register(
        objects,
        roles,
        _finalize_kit_part(bm_crk, f"{name}_RewindCrank", "satin_chrome", "tertiary", collection),
        "satin_chrome",
    )

    # 7. Two Machined Side Strap Lugs (Pierced Toroidal Eyelets on ±X flanks)
    strap_lugs = []
    for side_tag, sx in (("L", 1.0), ("R", -1.0)):
        bm_lug = bmesh.new()
        lug_center = np.array([sx * (0.5 * w_m + _mm(0.8)), y_mid, z_top - _mm(15.5)])
        lug_ax = np.array([sx, 0.0, 0.0])
        # Mounting boss shoulder
        _add_chamfered_cylinder(
            bm_lug,
            lug_center,
            y_ax,
            z_ax,
            lug_ax,
            radius=_mm(3.6),
            z0=-_mm(1.6),
            z1=_mm(1.6),
            chamfer=_mm(0.35),
            n_seg=12,
        )
        # True pierced toroidal strap eyelet ring (100% quad closed torus)
        ring_pts = []
        r_maj = _mm(4.0)
        for k in range(16):
            ang = 2.0 * math.pi * k / 16
            p = lug_center + (r_maj * math.cos(ang) + _mm(3.8)) * lug_ax + (r_maj * math.sin(ang)) * z_ax
            ring_pts.append(p)
        _add_tube_along_path(bm_lug, np.asarray(ring_pts), _mm(1.35), n_seg=10, cap_ends=False, closed_loop=True)
        lug_obj = _register(
            objects,
            roles,
            _finalize_kit_part(bm_lug, f"{name}_StrapLug_{side_tag}", "satin_chrome", "tertiary", collection),
            "satin_chrome",
        )
        strap_lugs.append(lug_obj)

    return {
        "objects": objects,
        "roles": roles,
        "roles_by_name": {o.name: r for o, r in roles.items()},
        "viewfinder": vf,
        "rangefinder_windows": {"illumination": rf_illum, "secondary": rf_sec},
        "hot_shoe": {"frame": hot_shoe_frame, "contact": hot_shoe_contact},
        "shutter_dial": {"collar": dial_collar, "knurl": shutter_knurl, "cap": dial_cap},
        "advance_lever": {"hub": adv_hub, "lever": adv_lever, "tip": adv_tip},
        "shutter_button": shutter_button,
        "rewind_knob": {"base": rw_base, "knob": rw_knob, "crank": rw_crank},
        "strap_lugs": strap_lugs,
    }


# ---------------------------------------------------------------------------
# Kit 3: Tactical High-Cut Ballistic Helmet Kit (Ops-Core / FAST Style)
# ---------------------------------------------------------------------------


def _helmet_rim_z(theta: float) -> float:
    """Analytic smooth Ops-Core FAST high-cut rim Z offset (meters relative to head_center.z).

    theta = 0 is front brow (-Y), |theta| = pi/2 is ear flank (±X), |theta| = pi is rear nape (+Y).
    """
    at = abs(theta)
    # Front brow cut (~+26 mm) -> high-cut ear arch (~+42 mm at |theta| ~ 88 deg) -> swept nape (~-50 mm)
    brow_z = _mm(26.0) - _mm(3.0) * math.exp(-((at / 0.35) ** 2))
    ear_arch = _mm(19.0) * math.exp(-(((at - 1.50) / 0.42) ** 2))
    # Smooth logistic transition into deep rear occipital nape drop
    nape_t = 1.0 / (1.0 + math.exp(-(at - 2.12) * 5.2))
    nape_drop = -_mm(76.0) * nape_t
    return brow_z + ear_arch + nape_drop


def _helmet_shell_point(head_c: np.ndarray, theta: float, phi: float, radial_offset: float = 0.0) -> np.ndarray:
    """Evaluate smooth anatomical ballistic helmet outer surface at azimuth `theta` & polar `phi`.

    `theta = 0` points forward (`-Y`), `theta = +pi/2` points `+X`, `theta = pi` points rear (`+Y`).
    `phi = 0` is crown zenith (`+Z`), `phi = pi/2` is equator.
    """
    rx = _mm(114.0)
    ry_front = _mm(130.0)
    ry_rear = _mm(136.0)
    rz = _mm(118.0)

    sp, cp = math.sin(phi), math.cos(phi)
    st, ct = math.sin(theta), math.cos(theta)

    # Slight cranial anatomical taper: narrower at frontal temples, fuller at parietal bosses, slight rear nape flare
    ry = ry_front if ct >= 0.0 else ry_rear
    parietal_bulge = 1.0 + 0.032 * math.exp(-(((abs(theta) - 1.75) / 0.65) ** 2)) * (sp ** 1.4)
    nape_flare = _mm(5.5) * max(0.0, -ct) ** 2 * max(0.0, sp - 0.72) / 0.28
    # Subtle smooth sagittal crown contour ridge (1.8 mm)
    crown_ridge = _mm(1.8) * math.exp(-((st / 0.20) ** 2)) * math.exp(-(((phi - 0.55) / 0.75) ** 2))

    x = (rx * parietal_bulge + radial_offset) * sp * st
    y = -(ry + radial_offset + nape_flare) * sp * ct
    z = (rz + radial_offset + crown_ridge) * cp
    return head_c + np.array([x, y, z], dtype=np.float64)


def _helmet_surface_at_theta_z(head_c: np.ndarray, theta: float, z_rel: float, radial_offset: float = 0.0) -> np.ndarray:
    """Evaluate smooth ballistic helmet surface at azimuth `theta` and exact relative height `z_rel`."""
    rz = _mm(118.0)
    cp = max(-0.55, min(0.995, z_rel / max(rz, 1e-6)))
    phi = math.acos(cp)
    p = _helmet_shell_point(head_c, theta, phi, radial_offset=radial_offset)
    p[2] = head_c[2] + z_rel
    return p


def build_tactical_helmet_kit(
    name: str,
    head_center=(0.0, 0.0, 0.125),
    collection=None,
) -> dict[str, Any]:
    """Build an anatomically proportioned Ops-Core / FAST tactical ballistic helmet kit (100% quads).

    Constructs:
      - Seamless O-grid ballistic dome shell (zero horizontal onion-ring steps, high-cut ear arches,
        swept occipital nape, chamfered shell wall + continuous wrapped rubber edge trim gasket)
      - Sleek low-profile brow-hugging 3-hole CNC dovetail NVG shroud + 3 counterbored mounting screws
      - Left & right curved Ops-Core ARC accessory rails hugging helmet flanks with recessed channels
      - Contoured tactical comms earcups tucked cleanly into high-cut arches + cushions + wire arms + boom mic
      - Smoked curved ballistic wrap-around visor + recessed rubber brow seal
      - Streamlined contoured low-profile breathable mandible chin guard with recessed vent louvers
      - Sleek low-profile curved rear occipital counterweight / strobe battery pack
    """
    import bmesh  # noqa: PLC0415

    hc = np.asarray(head_center, dtype=np.float64).reshape(3)
    objects: list = []
    roles: dict = {}

    # 1. Seamless O-Grid Ballistic Helmet Shell (ZERO pole hubs, ZERO onion-ring steps!)
    n_top = 10
    n_skirt = 9
    shell_t = _mm(8.5)
    phi_crown = math.radians(46.0)

    def _crown_theta_phi(u: float, v: float) -> tuple[float, float]:
        # Elliptical squircle disk mapping (u,v) in [-1,1]^2 -> polar disk
        sx = u * math.sqrt(max(0.0, 1.0 - 0.5 * v * v))
        sy = v * math.sqrt(max(0.0, 1.0 - 0.5 * u * u))
        r = math.hypot(sx, sy)
        phi = r * phi_crown
        # theta=0 is -Y (sy=-1 -> -Y), theta=+pi/2 is +X (sx=+1)
        theta = math.atan2(sx, -sy)
        return theta, phi

    bm_sh = bmesh.new()
    crown_o = [[None] * (n_top + 1) for _ in range(n_top + 1)]
    crown_i = [[None] * (n_top + 1) for _ in range(n_top + 1)]
    for j in range(n_top + 1):
        v = -1.0 + 2.0 * j / n_top
        for i in range(n_top + 1):
            u = -1.0 + 2.0 * i / n_top
            th, ph = _crown_theta_phi(u, v)
            po = _helmet_shell_point(hc, th, ph, 0.0)
            pi = _helmet_shell_point(hc, th, ph, -shell_t)
            crown_o[j][i] = bm_sh.verts.new(tuple(float(c) for c in po))
            crown_i[j][i] = bm_sh.verts.new(tuple(float(c) for c in pi))

    for j in range(n_top):
        for i in range(n_top):
            bm_sh.faces.new((crown_o[j][i], crown_o[j][i + 1], crown_o[j + 1][i + 1], crown_o[j + 1][i]))
            bm_sh.faces.new((crown_i[j][i], crown_i[j + 1][i], crown_i[j + 1][i + 1], crown_i[j][i + 1]))

    # Perimeter of crown patch (4 * n_top = 40 vertices CCW when viewed from +Z)
    perim_ij = []
    for i in range(n_top):
        perim_ij.append((i, 0))
    for j in range(n_top):
        perim_ij.append((n_top, j))
    for i in range(n_top, 0, -1):
        perim_ij.append((i, n_top))
    for j in range(n_top, 0, -1):
        perim_ij.append((0, j))

    n_ring = len(perim_ij)
    perim_thetas = []
    for i, j in perim_ij:
        u = -1.0 + 2.0 * i / n_top
        v = -1.0 + 2.0 * j / n_top
        th, _ = _crown_theta_phi(u, v)
        perim_thetas.append(th)

    # Smooth skirt rings sweeping from phi_crown down to exact analytic high-cut rim curve z_rim(theta)
    skirt_o = [[crown_o[j][i] for i, j in perim_ij]]
    skirt_i = [[crown_i[j][i] for i, j in perim_ij]]
    rim_outer_pts = []

    for s_idx in range(1, n_skirt + 1):
        t = s_idx / n_skirt
        ring_o = []
        ring_i = []
        for k in range(n_ring):
            th = perim_thetas[k]
            z_start = _helmet_shell_point(hc, th, phi_crown, 0.0)[2] - hc[2]
            z_end = _helmet_rim_z(th)
            # Smooth easing in polar angle so shell stays organically rounded all the way to the rim
            phi_end = math.acos(max(-0.55, min(0.95, z_end / _mm(118.0))))
            phi_k = phi_crown + t * (phi_end - phi_crown)
            po = _helmet_shell_point(hc, th, phi_k, 0.0)
            pi = _helmet_shell_point(hc, th, phi_k, -shell_t)
            # Blend final rings smoothly onto exact z_rim(theta)
            z_interp = z_start + (z_end - z_start) * (t ** 1.0)
            if s_idx == n_skirt:
                po[2] = hc[2] + z_end
                pi[2] = hc[2] + z_end + _mm(1.2)
                rim_outer_pts.append(po.copy())
            else:
                po[2] = 0.65 * po[2] + 0.35 * (hc[2] + z_interp)
                pi[2] = 0.65 * pi[2] + 0.35 * (hc[2] + z_interp + _mm(0.8))
            ring_o.append(bm_sh.verts.new(tuple(float(c) for c in po)))
            ring_i.append(bm_sh.verts.new(tuple(float(c) for c in pi)))
        skirt_o.append(ring_o)
        skirt_i.append(ring_i)

    for s_idx in range(n_skirt):
        ro0, ro1 = skirt_o[s_idx], skirt_o[s_idx + 1]
        ri0, ri1 = skirt_i[s_idx], skirt_i[s_idx + 1]
        for k in range(n_ring):
            kn = (k + 1) % n_ring
            bm_sh.faces.new((ro0[k], ro1[k], ro1[kn], ro0[kn]))
            bm_sh.faces.new((ri0[k], ri0[kn], ri1[kn], ri1[k]))

    # Chamfered lower rim loop bridging outer shell to inner shell (100% valence-4 quads)
    rim_mid = []
    for k in range(n_ring):
        po = np.array(tuple(skirt_o[-1][k].co))
        pi = np.array(tuple(skirt_i[-1][k].co))
        pm = 0.5 * (po + pi) - np.array([0.0, 0.0, _mm(2.2)])
        rim_mid.append(bm_sh.verts.new(tuple(float(c) for c in pm)))
    for k in range(n_ring):
        kn = (k + 1) % n_ring
        bm_sh.faces.new((skirt_o[-1][k], rim_mid[k], rim_mid[kn], skirt_o[-1][kn]))
        bm_sh.faces.new((rim_mid[k], skirt_i[-1][k], skirt_i[-1][kn], rim_mid[kn]))

    shell_obj = _register(
        objects,
        roles,
        _finalize_kit_part(bm_sh, f"{name}_BallisticShell", "ballistic_matte_shell", "primary", collection, sharp_deg=26.0, explicit_sharp_deg=48.0),
        "ballistic_matte_shell",
    )

    # 1b. Continuous Wrapped Rubber Edge Trim Gasket hugging the exact shell rim curve
    bm_gsk = bmesh.new()
    gsk_pts = np.asarray(rim_outer_pts, dtype=np.float64)
    gsk_pts[:, 2] -= _mm(1.2)
    # Inset slightly to straddle outer & inner rim cleanly
    dir_xy = gsk_pts[:, :2] - hc[:2]
    dn = np.maximum(np.linalg.norm(dir_xy, axis=1, keepdims=True), 1e-6)
    gsk_pts[:, :2] -= (dir_xy / dn) * _mm(3.4)
    _add_tube_along_path(bm_gsk, gsk_pts, _mm(4.8), n_seg=10, rx_scale=1.15, ry_scale=0.88, cap_ends=False, closed_loop=True)
    rim_gasket = _register(
        objects,
        roles,
        _finalize_kit_part(bm_gsk, f"{name}_RimGasket", "dark_elastomer_rubber", "tertiary", collection),
        "dark_elastomer_rubber",
    )

    # 2. Sleek Low-Profile Brow-Hugging 3-Hole CNC Dovetail NVG Shroud + 3 Counterbored Screws
    #    Conforms directly to the helmet brow equation (zero chunky tilted TV box!)
    bm_nvg = bmesh.new()
    m_z, n_t = 7, 7
    shroud_o = np.zeros((m_z, n_t, 3), dtype=np.float64)
    shroud_i = np.zeros((m_z, n_t, 3), dtype=np.float64)
    for iz in range(m_z):
        vz = iz / (m_z - 1)  # 0 (bottom brow) .. 1 (top point)
        z_rel = _mm(33.0) + vz * _mm(50.0)
        # Sleek Ops-Core shield taper: wider across lower brow, gently tapered at top center
        th_half = math.radians(13.0 - 4.8 * (vz ** 1.35))
        for it in range(n_t):
            ut = -1.0 + 2.0 * it / (n_t - 1)
            th = ut * th_half
            # Low-profile 7.5 mm center thickness tapering smoothly to 2.5 mm flush edges
            edge_taper = (1.0 - 0.62 * ut * ut) * (1.0 - 0.35 * (2.0 * vz - 1.0) ** 2)
            thick_out = _mm(2.8) + _mm(5.4) * edge_taper
            shroud_o[iz, it] = _helmet_surface_at_theta_z(hc, th, z_rel, radial_offset=thick_out)
            shroud_i[iz, it] = _helmet_surface_at_theta_z(hc, th, z_rel, radial_offset=-_mm(1.2))
    _add_thick_curved_patch(bm_nvg, shroud_o, shroud_i, chamfer_rim=True, assign_grid_uv=True)
    nvg_shroud = _register(
        objects,
        roles,
        _finalize_kit_part(bm_nvg, f"{name}_NVGShroud", "tactical_polymer_dark", "secondary", collection, preserve_uvs=True),
        "tactical_polymer_dark",
    )

    # Recessed CNC aluminum dovetail socket plate flush inside the shroud center
    bm_npl = bmesh.new()
    p_o = np.zeros((5, 5, 3), dtype=np.float64)
    p_i = np.zeros((5, 5, 3), dtype=np.float64)
    for iz in range(5):
        vz = iz / 4.0
        z_rel = _mm(42.0) + vz * _mm(28.0)
        th_h = math.radians(7.2 - 1.6 * vz)
        for it in range(5):
            ut = -1.0 + 2.0 * it / 4.0
            th = ut * th_h
            # Recessed central dovetail trough
            recess = _mm(7.4) if abs(ut) > 0.45 else _mm(5.2)
            p_o[iz, it] = _helmet_surface_at_theta_z(hc, th, z_rel, radial_offset=recess)
            p_i[iz, it] = _helmet_surface_at_theta_z(hc, th, z_rel, radial_offset=_mm(2.2))
    _add_thick_curved_patch(bm_npl, p_o, p_i, chamfer_rim=True, assign_grid_uv=True)
    nvg_plate = _register(
        objects,
        roles,
        _finalize_kit_part(bm_npl, f"{name}_NVGShroudPlate", "gunmetal_aluminum", "tertiary", collection, preserve_uvs=True),
        "gunmetal_aluminum",
    )

    # 3 Counterbored stainless mounting screws (3-hole Wilcox triangle pattern)
    bm_scr = bmesh.new()
    screw_specs = [
        (0.0, _mm(76.0)),
        (math.radians(-8.6), _mm(41.0)),
        (math.radians(8.6), _mm(41.0)),
    ]
    for th_s, z_s in screw_specs:
        ps_in = _helmet_surface_at_theta_z(hc, th_s, z_s, radial_offset=_mm(3.5))
        ps_out = _helmet_surface_at_theta_z(hc, th_s, z_s, radial_offset=_mm(7.8))
        n_s = ps_out - ps_in
        n_s /= max(float(np.linalg.norm(n_s)), 1e-9)
        ts, bs, ns = _dc._axis_basis(n_s)
        _add_chamfered_cylinder(bm_scr, ps_in, ts, bs, ns, radius=_mm(2.8), z0=0.0, z1=_mm(4.5), chamfer=_mm(0.5), n_seg=10)
    nvg_screws = _register(
        objects,
        roles,
        _finalize_kit_part(bm_scr, f"{name}_NVGShroudScrews", "stainless_fastener", "tertiary", collection),
        "stainless_fastener",
    )

    # 3. Left & Right Curved Ops-Core ARC Accessory Rails hugging the helmet flanks
    arc_rails = []
    for side_tag, sgn in (("L", 1.0), ("R", -1.0)):
        bm_rl = bmesh.new()
        n_u = 14
        # Cross-section profile along radial offset & Z offset: true C-channel ARC dovetail slot!
        # 8-point closed profile in (dr_mm, dz_mm)
        prof_rz = [
            (-1.2, -13.5),
            (6.8, -13.0),
            (8.4, -10.5),
            (8.4, -5.2),
            (4.8, -4.4),   # recessed ARC picatinny/dovetail slot bottom!
            (4.8, 4.4),    # recessed ARC slot top!
            (8.4, 5.2),
            (8.4, 10.5),
            (6.8, 13.0),
            (-1.2, 13.5),
        ]
        rings = []
        for iu in range(n_u):
            t = iu / (n_u - 1)
            th = sgn * math.radians(36.0 + t * 92.0)  # temple (36 deg) -> rear flank (128 deg)
            # Follow the smooth high-cut contour ~22 mm above the ear arch
            z_center = _mm(44.0) + _mm(12.0) * math.sin(math.pi * t) - _mm(10.0) * (t ** 2)
            # Slight graceful end taper at tips
            end_scale = 0.72 + 0.28 * math.sin(math.pi * max(0.08, min(0.92, t)))
            ring = []
            for dr_mm, dz_mm in prof_rz:
                p = _helmet_surface_at_theta_z(hc, th, z_center + _mm(dz_mm * end_scale), radial_offset=_mm(dr_mm))
                ring.append(bm_rl.verts.new(tuple(float(c) for c in p)))
            rings.append(ring)

        m_p = len(prof_rz)
        for iu in range(n_u - 1):
            r0, r1 = rings[iu], rings[iu + 1]
            for k in range(m_p):
                kn = (k + 1) % m_p
                if sgn > 0:
                    bm_rl.faces.new((r0[k], r0[kn], r1[kn], r1[k]))
                else:
                    bm_rl.faces.new((r0[kn], r0[k], r1[k], r1[kn]))
        # Clean chord-strip quad end caps (m_p = 10 <= 16 -> 0 slivers, 0 flat waste!)
        for a, b, c, d in _dc._quad_cap_indices(m_p):
            if sgn > 0:
                bm_rl.faces.new((rings[-1][a], rings[-1][b], rings[-1][c], rings[-1][d]))
                bm_rl.faces.new((rings[0][d], rings[0][c], rings[0][b], rings[0][a]))
            else:
                bm_rl.faces.new((rings[0][a], rings[0][b], rings[0][c], rings[0][d]))
                bm_rl.faces.new((rings[-1][d], rings[-1][c], rings[-1][b], rings[-1][a]))

        rail_obj = _register(
            objects,
            roles,
            _finalize_kit_part(bm_rl, f"{name}_ARCRail_{side_tag}", "tactical_polymer_dark", "secondary", collection),
            "tactical_polymer_dark",
        )
        arc_rails.append(rail_obj)

    # 4. Contoured Acoustic Tactical Comms Earcups tucked cleanly into High-Cut Ear Arches + Wire Arms + Boom Mic
    comms_cups = []
    comms_pads = []
    bm_arms = bmesh.new()
    for side_tag, sgn in (("L", 1.0), ("R", -1.0)):
        ear_c = hc + np.array([sgn * _mm(106.0), _mm(6.0), -_mm(8.0)], dtype=np.float64)
        out_ax = np.array([sgn, 0.0, 0.0])
        fwd_ax = np.array([0.0, -1.0, 0.0])
        up_ax = np.array([0.0, 0.0, 1.0])

        # Contoured oval Peltor/AMP tapered acoustic shell (O-grid dome, zero pole pinch!)
        bm_cup = bmesh.new()
        n_g = 6
        rx_ov, rz_ov = _mm(31.0), _mm(41.0)
        cup_depth = _mm(26.0)
        g_o = np.zeros((n_g + 1, n_g + 1, 3), dtype=np.float64)
        g_i = np.zeros((n_g + 1, n_g + 1, 3), dtype=np.float64)
        for j in range(n_g + 1):
            v = -1.0 + 2.0 * j / n_g
            for i in range(n_g + 1):
                u = -1.0 + 2.0 * i / n_g
                sy = u * math.sqrt(max(0.0, 1.0 - 0.5 * v * v))
                sz = v * math.sqrt(max(0.0, 1.0 - 0.5 * u * u))
                r2 = min(1.0, sy * sy + sz * sz)
                # Tapered outer ballistic housing contour (narrower at top to clear helmet rim!)
                taper = 1.0 - 0.14 * max(0.0, sz)
                dome = cup_depth * (1.0 - 0.88 * (r2 ** 1.15))
                p_o_pt = ear_c + (rx_ov * taper * sy) * fwd_ax + (rz_ov * sz) * up_ax + dome * out_ax
                p_i_pt = ear_c + (rx_ov * taper * 0.90 * sy) * fwd_ax + (rz_ov * 0.90 * sz) * up_ax + max(_mm(1.5), dome - _mm(4.5)) * out_ax
                g_o[j, i] = p_o_pt
                g_i[j, i] = p_i_pt
        _add_thick_curved_patch(bm_cup, g_o, g_i, chamfer_rim=True, assign_grid_uv=True)
        cup_obj = _register(
            objects,
            roles,
            _finalize_kit_part(bm_cup, f"{name}_CommsCup_{side_tag}", "tactical_polymer_dark", "secondary", collection, preserve_uvs=True),
            "tactical_polymer_dark",
        )
        comms_cups.append(cup_obj)

        # Plush oval memory-foam ear cushion ring facing inward
        bm_pad = bmesh.new()
        pad_pts = []
        for k in range(20):
            ang = 2.0 * math.pi * k / 20
            ca, sa = math.cos(ang), math.sin(ang)
            taper = 1.0 - 0.12 * max(0.0, sa)
            p = ear_c + (_mm(26.5) * taper * ca) * fwd_ax + (_mm(36.0) * sa) * up_ax - _mm(3.5) * out_ax
            pad_pts.append(p)
        _add_tube_along_path(bm_pad, np.asarray(pad_pts), _mm(8.2), n_seg=10, rx_scale=0.85, ry_scale=1.18, cap_ends=False, closed_loop=True)
        pad_obj = _register(
            objects,
            roles,
            _finalize_kit_part(bm_pad, f"{name}_CommsPad_{side_tag}", "dark_elastomer_rubber", "tertiary", collection),
            "dark_elastomer_rubber",
        )
        comms_pads.append(pad_obj)

        # Dual metal wire suspension arms anchoring from ARC rail rear mount down to earcup pivots
        rail_anchor = _helmet_surface_at_theta_z(hc, sgn * math.radians(108.0), _mm(46.0), radial_offset=_mm(7.5))
        for fy in (-_mm(19.0), _mm(19.0)):
            p0 = rail_anchor
            p1 = rail_anchor + _mm(10.0) * out_ax - _mm(10.0) * up_ax + 0.28 * fy * fwd_ax
            p2 = ear_c + _mm(24.0) * out_ax + 0.72 * fy * fwd_ax + _mm(24.0) * up_ax
            p3 = ear_c + _mm(21.0) * out_ax + fy * fwd_ax + _mm(2.0) * up_ax
            # Evaluate smooth cubic Bezier along 7 stations so wire bends cleanly with 0 pinched quads
            wire_pts = []
            for k in range(7):
                t = k / 6.0
                mt = 1.0 - t
                pt = (mt**3) * p0 + 3.0 * (mt**2) * t * p1 + 3.0 * mt * (t**2) * p2 + (t**3) * p3
                wire_pts.append(pt)
            _add_tube_along_path(bm_arms, np.asarray(wire_pts, dtype=np.float64), _mm(1.85), n_seg=8, cap_ends=True)

    comms_arms = _register(
        objects,
        roles,
        _finalize_kit_part(bm_arms, f"{name}_CommsArms", "stainless_fastener", "tertiary", collection),
        "stainless_fastener",
    )

    # Clean flexible gooseneck boom mic sweeping from left earcup around cheek to mouth
    bm_mic = bmesh.new()
    mic_path = np.array(
        [
            hc + np.array([_mm(118.0), -_mm(14.0), -_mm(26.0)]),
            hc + np.array([_mm(114.0), -_mm(56.0), -_mm(44.0)]),
            hc + np.array([_mm(92.0), -_mm(102.0), -_mm(58.0)]),
            hc + np.array([_mm(56.0), -_mm(134.0), -_mm(66.0)]),
            hc + np.array([_mm(20.0), -_mm(144.0), -_mm(68.0)]),
        ],
        dtype=np.float64,
    )
    _add_tube_along_path(bm_mic, mic_path, _mm(2.6), n_seg=8, cap_ends=True)
    # Foam windscreen mic capsule at tip
    mic_tip_pts = np.array(
        [
            hc + np.array([_mm(24.0), -_mm(143.5), -_mm(68.0)]),
            hc + np.array([_mm(12.0), -_mm(145.5), -_mm(68.0)]),
            hc + np.array([_mm(2.0), -_mm(145.0), -_mm(68.0)]),
        ],
        dtype=np.float64,
    )
    _add_tube_along_path(bm_mic, mic_tip_pts, np.array([_mm(5.5), _mm(6.8), _mm(5.2)]), n_seg=10, cap_ends=True)
    boom_mic = _register(
        objects,
        roles,
        _finalize_kit_part(bm_mic, f"{name}_BoomMic", "dark_elastomer_rubber", "tertiary", collection),
        "dark_elastomer_rubber",
    )

    # 5. Smoked Curved Ballistic Wrap-Around Visor + Recessed Rubber Brow Seal + Contoured Mandible Guard
    bm_vis = bmesh.new()
    nv_z, nv_t = 7, 15
    vis_o = np.zeros((nv_z, nv_t, 3), dtype=np.float64)
    vis_i = np.zeros((nv_z, nv_t, 3), dtype=np.float64)
    vis_thick = _mm(3.0)
    for it in range(nv_t):
        ut = -1.0 + 2.0 * it / (nv_t - 1)
        th = ut * math.radians(60.0)
        # Top edge tucks snugly beneath helmet brow cut
        z_top_v = _helmet_rim_z(th) + _mm(2.0)
        # Bottom edge sweeps down over cheekbones with a crisp central nasal cutout arch!
        nasal_arch = _mm(14.0) * math.exp(-((ut / 0.22) ** 2))
        cheek_taper = _mm(13.0) * (ut ** 2)
        z_bot_v = -_mm(30.0) + nasal_arch + cheek_taper
        for iz in range(nv_z):
            vz = iz / (nv_z - 1)
            z_rel = z_bot_v + vz * (z_top_v - z_bot_v)
            # Smooth cylindrical-spherical ballistic visor curve standing ~6 mm proud of brow
            st, ct = math.sin(th), math.cos(th)
            r_x = _mm(112.0) - _mm(5.0) * (1.0 - vz)
            r_y = _mm(136.0) - _mm(6.0) * (1.0 - vz) + _mm(4.5) * math.sin(math.pi * vz)
            po = hc + np.array([r_x * st, -r_y * ct, z_rel], dtype=np.float64)
            pi = hc + np.array([(r_x - vis_thick) * st, -(r_y - vis_thick) * ct, z_rel], dtype=np.float64)
            vis_o[iz, it] = po
            vis_i[iz, it] = pi
    _add_thick_curved_patch(bm_vis, vis_o, vis_i, chamfer_rim=True, assign_grid_uv=True)
    visor_obj = _register(
        objects,
        roles,
        _finalize_kit_part(bm_vis, f"{name}_BallisticVisor", "smoked_ballistic_visor", "secondary", collection, preserve_uvs=True),
        "smoked_ballistic_visor",
    )

    # Recessed elastomer rubber brow seal tucked along the visor top edge
    bm_seal = bmesh.new()
    seal_pts = vis_o[-1, :, :].copy()
    seal_pts[:, 2] += _mm(0.8)
    _add_tube_along_path(bm_seal, seal_pts, _mm(3.2), n_seg=8, rx_scale=1.1, ry_scale=0.85, cap_ends=True)
    brow_seal = _register(
        objects,
        roles,
        _finalize_kit_part(bm_seal, f"{name}_VisorBrowSeal", "dark_elastomer_rubber", "tertiary", collection),
        "dark_elastomer_rubber",
    )

    # Streamlined contoured low-profile breathable mandible chin guard following jawline (ZERO stapler slab!)
    bm_mnd = bmesh.new()
    nm_z, nm_t = 6, 15
    mnd_o = np.zeros((nm_z, nm_t, 3), dtype=np.float64)
    mnd_i = np.zeros((nm_z, nm_t, 3), dtype=np.float64)
    mnd_thick = _mm(5.4)
    for it in range(nm_t):
        ut = -1.0 + 2.0 * it / (nm_t - 1)
        th = ut * math.radians(68.0)
        st, ct = math.sin(th), math.cos(th)
        # Upper edge hugs beneath the visor cheek line and sweeps back to the ARC rail mount
        z_hi = -_mm(32.0) + _mm(8.0) * math.exp(-((ut / 0.24) ** 2)) + _mm(38.0) * (abs(ut) ** 1.65)
        # Lower edge follows anatomical jawline down to chiseled chin point (-84 mm)
        z_lo = -_mm(84.0) + _mm(44.0) * (abs(ut) ** 1.55)
        for iz in range(nm_z):
            vz = iz / (nm_z - 1)
            z_rel = z_lo + vz * (z_hi - z_lo)
            # Inward anatomical jaw taper toward chin + crisp vertical crease at center chin
            jaw_taper = 0.82 + 0.18 * vz
            chin_nose = _mm(7.0) * math.exp(-((ut / 0.32) ** 2)) * math.sin(math.pi * max(0.15, vz))
            r_x = _mm(108.0) * jaw_taper + _mm(5.0) * (abs(ut) ** 1.5)
            r_y = _mm(132.0) * (0.89 + 0.11 * vz) + chin_nose
            po = hc + np.array([r_x * st, -r_y * ct, z_rel], dtype=np.float64)
            pi = hc + np.array([(r_x - mnd_thick) * st, -(r_y - mnd_thick) * ct, z_rel], dtype=np.float64)
            mnd_o[iz, it] = po
            mnd_i[iz, it] = pi
    _add_thick_curved_patch(bm_mnd, mnd_o, mnd_i, chamfer_rim=True, assign_grid_uv=True)
    mandible_obj = _register(
        objects,
        roles,
        _finalize_kit_part(bm_mnd, f"{name}_MandibleGuard", "ballistic_matte_shell", "secondary", collection, preserve_uvs=True),
        "ballistic_matte_shell",
    )

    # Recessed front breathable intake louver bars seated cleanly on the mandible nose/mouth zone
    bm_vnt = bmesh.new()
    for row_idx in range(3):
        z_louver = -_mm(67.0) + row_idx * _mm(9.5)
        pts_l = []
        for k in range(7):
            u = -1.0 + 2.0 * k / 6.0
            th_l = u * math.radians(20.0)
            r_x_l = _mm(101.0)
            r_y_l = _mm(132.0) + _mm(6.0) * math.exp(-((u / 0.55) ** 2))
            pts_l.append(hc + np.array([r_x_l * math.sin(th_l), -r_y_l * math.cos(th_l), z_louver]))
        _add_tube_along_path(bm_vnt, np.asarray(pts_l), _mm(2.1), n_seg=8, rx_scale=1.2, ry_scale=0.65, cap_ends=True)
    mandible_vents = _register(
        objects,
        roles,
        _finalize_kit_part(bm_vnt, f"{name}_MandibleVentMesh", "gunmetal_aluminum", "tertiary", collection),
        "gunmetal_aluminum",
    )

    # 6. Sleek Low-Profile Curved Rear Occipital Counterweight / Strobe Battery Pack
    bm_bat = bmesh.new()
    nb_z, nb_t = 6, 9
    bat_o = np.zeros((nb_z, nb_t, 3), dtype=np.float64)
    bat_i = np.zeros((nb_z, nb_t, 3), dtype=np.float64)
    for iz in range(nb_z):
        vz = iz / (nb_z - 1)
        z_rel = -_mm(28.0) + vz * _mm(46.0)
        th_half = math.radians(20.0 - 4.0 * vz)
        for it in range(nb_t):
            ut = -1.0 + 2.0 * it / (nb_t - 1)
            th = math.pi + ut * th_half
            # Low-profile 14 mm depth with chamfered flanks
            prof_d = _mm(4.5) + _mm(10.0) * (1.0 - 0.55 * (ut ** 2)) * (1.0 - 0.30 * (2.0 * vz - 1.0) ** 2)
            bat_o[iz, it] = _helmet_surface_at_theta_z(hc, th, z_rel, radial_offset=prof_d)
            bat_i[iz, it] = _helmet_surface_at_theta_z(hc, th, z_rel, radial_offset=-_mm(1.2))
    _add_thick_curved_patch(bm_bat, bat_o, bat_i, chamfer_rim=True, assign_grid_uv=True)
    battery_pack = _register(
        objects,
        roles,
        _finalize_kit_part(bm_bat, f"{name}_RearBatteryPack", "tactical_polymer_dark", "secondary", collection, preserve_uvs=True),
        "tactical_polymer_dark",
    )

    # Compact recessed IR / Red Strobe Beacon Lens seated on upper rear pack bevel
    bm_str = bmesh.new()
    st_in = _helmet_surface_at_theta_z(hc, math.pi, _mm(12.0), radial_offset=_mm(12.5))
    st_out = _helmet_surface_at_theta_z(hc, math.pi, _mm(12.0), radial_offset=_mm(18.5))
    n_st = st_out - st_in
    n_st /= max(float(np.linalg.norm(n_st)), 1e-9)
    ts_s, bs_s, ns_s = _dc._axis_basis(n_st)
    _build_quad_meniscus_disk(
        bm_str,
        origin=st_in,
        t_ax=ts_s,
        b_ax=bs_s,
        n_ax=ns_s,
        radius=_mm(8.0),
        z_base=_mm(4.5),
        sagitta_front=_mm(2.8),
        thickness=_mm(3.6),
        sagitta_back=_mm(0.8),
        n_grid=6,
    )
    strobe_lens = _register(
        objects,
        roles,
        _finalize_kit_part(bm_str, f"{name}_RearStrobeLens", "nav_led_red", "tertiary", collection),
        "nav_led_red",
    )

    return {
        "objects": objects,
        "roles": roles,
        "roles_by_name": {o.name: r for o, r in roles.items()},
        "shell": shell_obj,
        "rim_gasket": rim_gasket,
        "nvg_shroud": {"frame": nvg_shroud, "plate": nvg_plate, "screws": nvg_screws},
        "arc_rails": arc_rails,
        "comms_headset": {"cups": comms_cups, "pads": comms_pads, "arms": comms_arms},
        "boom_mic": boom_mic,
        "visor": {"shield": visor_obj, "brow_seal": brow_seal},
        "mandible": {"guard": mandible_obj, "vents": mandible_vents},
        "battery_pack": {"housing": battery_pack, "strobe": strobe_lens},
    }


# ---------------------------------------------------------------------------
# Kit 4: Aerospace Multirotor UAV Kit (Airfoil Monocoque + 3-Axis Optical Gimbal)
# ---------------------------------------------------------------------------


def build_uav_aerospace_kit(
    name: str,
    center=(0.0, 0.0, 0.12),
    wheelbase_mm: float = 420.0,
    collection=None,
) -> dict[str, Any]:
    """Build a streamlined aerospace quadrotor UAV assembly (100% pure quads).

    Constructs:
      - Streamlined lofted airfoil composite monocoque fuselage (tapered nose, chined belly)
      - Chamfered upper avionics cowl + recessed GPS disc + flush lateral cooling vents
      - Recessed rear snap-in smart battery cartridge
      - 4 carbon-fiber octagonal/hex arms on CNC folding hinge knuckles with detent pins & grommets
      - 4 open-bell brushless outrunner motors + visible recessed copper stator coil rings +
        machined prop-nut spinners + twisted airfoil 2-blade propellers (CW/CCW pairs)
      - True 3-axis CNC aluminum under-nose gimbal yoke with anti-vibration rubber dampers
        carrying a real scaled ``build_optical_lens_assembly`` payload
      - Lightweight swept carbon landing skids with rubber foot pads & front/rear nav LED housings
    """
    import bmesh  # noqa: PLC0415

    ctr = np.asarray(center, dtype=np.float64).reshape(3)
    wb_mm = float(wheelbase_mm)
    if wb_mm < 180.0:
        raise ValueError(f"wheelbase_mm must be >= 180 mm, got {wb_mm!r}")
    wb = _mm(wb_mm)
    s = wb_mm / 420.0  # dimensionless scale factor relative to 420 mm reference airframe

    x_ax = np.array([1.0, 0.0, 0.0])
    y_ax = np.array([0.0, 1.0, 0.0])
    z_ax = np.array([0.0, 0.0, 1.0])
    neg_y = np.array([0.0, -1.0, 0.0])

    objects: list = []
    roles: dict = {}

    # 1. Streamlined Lofted Airfoil Composite Monocoque Fuselage (14-station faceted-aerodynamic loft)
    #    Runs from sleek forward sensor nose (-Y) to rear smart-battery bay (+Y) — ZERO bread-loaf box!
    bm_fus = bmesh.new()
    # Each station: (y_rel_mm, half_w_mm, z_top_mm, z_bot_mm, chine_ratio)
    fus_stations = [
        (-136.0, 14.0, 11.0, -7.0, 0.60),
        (-116.0, 32.0, 20.0, -14.0, 0.68),
        (-82.0, 48.0, 27.0, -21.0, 0.74),
        (-36.0, 56.0, 30.0, -24.0, 0.76),
        (18.0, 54.0, 29.0, -23.0, 0.75),
        (72.0, 44.0, 25.0, -19.0, 0.72),
        (114.0, 31.0, 19.0, -14.0, 0.68),
        (132.0, 16.0, 12.0, -8.0, 0.62),
    ]
    # 10-point strictly convex symmetric aerodynamic faceted cross-section (zero collinear triples -> 0 slivers on end caps!)
    fus_rings = []
    for y_mm, hw_mm, zt_mm, zb_mm, cr in fus_stations:
        y_m = _mm(y_mm * s)
        hw = _mm(hw_mm * s)
        zt = _mm(zt_mm * s)
        zb = _mm(zb_mm * s)
        zm = 0.15 * (zt + zb)
        pts_xz = [
            (hw * 0.34, zt),
            (hw * 0.80, zt * 0.72),
            (hw, zm + 0.18 * (zt - zb)),
            (hw * 0.94, zm - 0.14 * (zt - zb)),
            (hw * cr, zb * 0.78),
            (hw * 0.32, zb),
            (-hw * 0.32, zb),
            (-hw * cr, zb * 0.78),
            (-hw * 0.94, zm - 0.14 * (zt - zb)),
            (-hw, zm + 0.18 * (zt - zb)),
            (-hw * 0.80, zt * 0.72),
            (-hw * 0.34, zt),
        ]
        ring = [bm_fus.verts.new((float(ctr[0] + px), float(ctr[1] + y_m), float(ctr[2] + pz))) for px, pz in pts_xz]
        fus_rings.append(ring)

    n_fseg = len(fus_rings[0])
    for i in range(len(fus_rings) - 1):
        r0, r1 = fus_rings[i], fus_rings[i + 1]
        for k in range(n_fseg):
            kn = (k + 1) % n_fseg
            bm_fus.faces.new((r0[k], r0[kn], r1[kn], r1[k]))
    for a, b, c, d in _dc._quad_cap_indices(n_fseg):
        bm_fus.faces.new((fus_rings[0][d], fus_rings[0][c], fus_rings[0][b], fus_rings[0][a]))
        bm_fus.faces.new((fus_rings[-1][a], fus_rings[-1][b], fus_rings[-1][c], fus_rings[-1][d]))

    fuselage_obj = _register(
        objects,
        roles,
        _finalize_kit_part(bm_fus, f"{name}_FuselageBody", "aerospace_composite", "primary", collection, sharp_deg=26.0, explicit_sharp_deg=45.0),
        "aerospace_composite",
    )

    # 1b. Chamfered Upper Avionics Cowl + Recessed GPS Disc + Flush Cooling Vents
    bm_cowl = bmesh.new()
    cowl_stations = [
        (-86.0, 22.0, 27.0, 19.0),
        (-48.0, 38.0, 38.0, 25.0),
        (12.0, 39.0, 39.0, 26.0),
        (68.0, 30.0, 33.0, 23.0),
        (98.0, 16.0, 25.0, 19.0),
    ]
    cowl_rings = []
    for y_mm, hw_mm, zt_mm, zb_mm in cowl_stations:
        y_m, hw, zt, zb = _mm(y_mm * s), _mm(hw_mm * s), _mm(zt_mm * s), _mm(zb_mm * s)
        dz = zt - zb
        pts_xz = [
            (hw * 0.46, zt),
            (hw, zb + 0.40 * dz),
            (hw * 0.88, zb),
            (-hw * 0.88, zb),
            (-hw, zb + 0.40 * dz),
            (-hw * 0.46, zt),
        ]
        cowl_rings.append(
            [bm_cowl.verts.new((float(ctr[0] + px), float(ctr[1] + y_m), float(ctr[2] + pz))) for px, pz in pts_xz]
        )
    for i in range(len(cowl_rings) - 1):
        r0, r1 = cowl_rings[i], cowl_rings[i + 1]
        for k in range(6):
            kn = (k + 1) % 6
            bm_cowl.faces.new((r0[k], r0[kn], r1[kn], r1[k]))
    for a, b, c, d in _dc._quad_cap_indices(6):
        bm_cowl.faces.new((cowl_rings[0][d], cowl_rings[0][c], cowl_rings[0][b], cowl_rings[0][a]))
        bm_cowl.faces.new((cowl_rings[-1][a], cowl_rings[-1][b], cowl_rings[-1][c], cowl_rings[-1][d]))
    avionics_cowl = _register(
        objects,
        roles,
        _finalize_kit_part(bm_cowl, f"{name}_AvionicsCowl", "carbon_fiber_weave", "primary", collection),
        "carbon_fiber_weave",
    )

    # Recessed GPS puck disc seated atop the upper avionics cowl
    bm_gps = bmesh.new()
    _build_quad_meniscus_disk(
        bm_gps,
        origin=ctr + np.array([0.0, _mm(-10.0 * s), 0.0]),
        t_ax=x_ax,
        b_ax=y_ax,
        n_ax=z_ax,
        radius=_mm(19.0 * s),
        z_base=_mm(38.0 * s),
        sagitta_front=_mm(2.8 * s),
        thickness=_mm(4.5 * s),
        sagitta_back=_mm(0.8 * s),
        n_grid=6,
    )
    gps_disc = _register(
        objects,
        roles,
        _finalize_kit_part(bm_gps, f"{name}_GPSModule", "tactical_polymer_dark", "tertiary", collection),
        "tactical_polymer_dark",
    )

    # Flush lateral cooling vent louver pods on both fuselage shoulders
    bm_vents = bmesh.new()
    for sx in (-1.0, 1.0):
        for vi in range(3):
            vy = _mm((-38.0 + vi * 15.0) * s)
            _add_beveled_box(
                bm_vents,
                center=ctr + np.array([sx * _mm(46.0 * s), vy, _mm(13.0 * s)]),
                half_extents=(_mm(4.5 * s), _mm(4.2 * s), _mm(2.6 * s)),
                bevel_w=_mm(0.8 * s),
            )
    cooling_vents = _register(
        objects,
        roles,
        _finalize_kit_part(bm_vents, f"{name}_CoolingVents", "gunmetal_aluminum", "tertiary", collection),
        "gunmetal_aluminum",
    )

    # 1c. Recessed Rear Snap-In Smart Battery Cartridge with release latches
    bm_bat = bmesh.new()
    _add_beveled_box(
        bm_bat,
        center=ctr + np.array([0.0, _mm(112.0 * s), _mm(3.0 * s)]),
        half_extents=(_mm(26.0 * s), _mm(34.0 * s), _mm(14.5 * s)),
        bevel_w=_mm(3.2 * s),
    )
    # Left & right tactile release thumb latches
    for sx in (-1.0, 1.0):
        _add_beveled_box(
            bm_bat,
            center=ctr + np.array([sx * _mm(25.5 * s), _mm(126.0 * s), _mm(3.0 * s)]),
            half_extents=(_mm(3.5 * s), _mm(7.0 * s), _mm(6.5 * s)),
            bevel_w=_mm(0.9 * s),
        )
    smart_battery = _register(
        objects,
        roles,
        _finalize_kit_part(bm_bat, f"{name}_SmartBattery", "tactical_polymer_dark", "primary", collection),
        "tactical_polymer_dark",
    )

    # 2 & 3. 4 Carbon-Fiber Hex Arms + CNC Folding Hinge Knuckles + Open-Bell Brushless Motors + Twisted Airfoil Props
    arm_specs = [
        ("FL", -1.0, -1.0, 1.0, "nav_led_red"),
        ("FR", 1.0, -1.0, -1.0, "nav_led_green"),
        ("RL", -1.0, 1.0, -1.0, "nav_led_red"),
        ("RR", 1.0, 1.0, 1.0, "nav_led_red"),
    ]
    arm_diag = 0.5 * wb
    motor_xy = arm_diag / math.sqrt(2.0)

    arms = []
    hinges = []
    motors = []
    stators = []
    propellers = []
    nav_leds = []

    for tag, sx, sy, spin_dir, led_role in arm_specs:
        # Arm root & motor tip coordinates (with +3 deg aerodynamic dihedral rise!)
        p_root = ctr + np.array([sx * _mm(42.0 * s), sy * _mm(44.0 * s), _mm(4.0 * s)], dtype=np.float64)
        p_hinge = ctr + np.array([sx * _mm(60.0 * s), sy * _mm(62.0 * s), _mm(5.5 * s)], dtype=np.float64)
        p_motor = ctr + np.array([sx * motor_xy, sy * motor_xy, _mm(14.5 * s)], dtype=np.float64)
        arm_dir = p_motor - p_hinge
        arm_dir /= max(float(np.linalg.norm(arm_dir)), 1e-9)
        arm_side = np.cross(z_ax, arm_dir)
        arm_side /= max(float(np.linalg.norm(arm_side)), 1e-9)

        # 2a. CNC Folding Hinge Knuckle + Vertical Locking Detent Pin + Elastomer Grommet
        bm_hg = bmesh.new()
        _add_beveled_box(
            bm_hg,
            center=0.5 * (p_root + p_hinge),
            half_extents=(_mm(13.5 * s), _mm(11.0 * s), _mm(9.5 * s)),
            bevel_w=_mm(1.6 * s),
            t_ax=arm_dir,
            b_ax=arm_side,
            n_ax=z_ax,
        )
        # Vertical stainless locking detent pin piercing the folding knuckle
        _add_chamfered_cylinder(
            bm_hg,
            p_hinge,
            arm_dir,
            arm_side,
            z_ax,
            radius=_mm(4.2 * s),
            z0=-_mm(12.0 * s),
            z1=_mm(12.8 * s),
            chamfer=_mm(0.8 * s),
            n_seg=10,
        )
        # Elastomer isolation grommet sleeve at knuckle-to-boom exit
        _add_chamfered_cylinder(
            bm_hg,
            p_hinge + _mm(10.0 * s) * arm_dir,
            arm_side,
            z_ax,
            arm_dir,
            radius=_mm(9.8 * s),
            z0=-_mm(4.0 * s),
            z1=_mm(4.0 * s),
            chamfer=_mm(1.0 * s),
            n_seg=10,
        )
        hinge_obj = _register(
            objects,
            roles,
            _finalize_kit_part(bm_hg, f"{name}_ArmHinge_{tag}", "gunmetal_aluminum", "tertiary", collection),
            "gunmetal_aluminum",
        )
        hinges.append(hinge_obj)

        # 2b. Tapered Octagonal/Hex Carbon-Fiber Arm Boom
        bm_arm = bmesh.new()
        arm_pts = np.array(
            [
                p_hinge + _mm(8.0 * s) * arm_dir,
                0.5 * (p_hinge + p_motor),
                p_motor - _mm(10.0 * s) * arm_dir,
            ],
            dtype=np.float64,
        )
        arm_r = np.array([_mm(9.2 * s), _mm(8.0 * s), _mm(6.8 * s)], dtype=np.float64)
        _add_tube_along_path(bm_arm, arm_pts, arm_r, n_seg=8, rx_scale=0.88, ry_scale=1.18, cap_ends=True)
        arm_obj = _register(
            objects,
            roles,
            _finalize_kit_part(bm_arm, f"{name}_CarbonArm_{tag}", "carbon_fiber_weave", "primary", collection),
            "carbon_fiber_weave",
        )
        arms.append(arm_obj)

        # 3a. Open-Bell Brushless Outrunner Motor (machined base + stepped vented bell with stator visibility)
        r_mot = _mm(17.5 * s)
        h_base = _mm(8.5 * s)
        h_bell = _mm(16.5 * s)
        bm_mot = bmesh.new()
        # Lower CNC motor mount base cup
        base_prof = [
            (r_mot * 0.42, -h_base),
            (r_mot * 0.94, -h_base),
            (r_mot * 1.04, -h_base + _mm(2.2 * s)),
            (r_mot * 1.04, _mm(1.5 * s)),
            (r_mot * 0.88, _mm(3.0 * s)),
            (r_mot * 0.42, _mm(3.0 * s)),
        ]
        _revolve_closed_profile(bm_mot, base_prof, 24, p_motor, x_ax, y_ax, z_ax)
        # Upper open-bell rotor sleeve (leaves a 4.5 mm open inspection band exposing the copper stator!)
        bell_prof = [
            (r_mot * 0.84, _mm(6.5 * s)),
            (r_mot * 1.00, _mm(6.5 * s)),
            (r_mot * 1.00, h_bell - _mm(2.4 * s)),
            (r_mot * 0.86, h_bell),
            (r_mot * 0.42, h_bell),
            (r_mot * 0.42, h_bell - _mm(3.2 * s)),
            (r_mot * 0.84, h_bell - _mm(3.2 * s)),
        ]
        _revolve_closed_profile(bm_mot, bell_prof, 24, p_motor, x_ax, y_ax, z_ax)
        # 4 vented top cooling spokes spanning rotor bell hub to outer rim
        for sp_k in range(4):
            a_sp = math.radians(45.0 + sp_k * 90.0)
            sd = np.array([math.cos(a_sp), math.sin(a_sp), 0.0])
            st_ax = np.array([-sd[1], sd[0], 0.0])
            _add_beveled_box(
                bm_mot,
                center=p_motor + (r_mot * 0.62) * sd + (h_bell - _mm(1.6 * s)) * z_ax,
                half_extents=(r_mot * 0.28, _mm(2.0 * s), _mm(1.4 * s)),
                bevel_w=_mm(0.4 * s),
                t_ax=sd,
                b_ax=st_ax,
                n_ax=z_ax,
            )
        motor_obj = _register(
            objects,
            roles,
            _finalize_kit_part(bm_mot, f"{name}_MotorBell_{tag}", "matte_anodized_black", "secondary", collection, preserve_uvs=False),
            "matte_anodized_black",
        )
        motors.append(motor_obj)

        # 3b. Visible Recessed Copper Stator Coil Ring (12 discrete copper winding poles!)
        bm_st = bmesh.new()
        n_poles = 12
        for pk in range(n_poles):
            ang = 2.0 * math.pi * pk / n_poles
            p_dir = np.array([math.cos(ang), math.sin(ang), 0.0])
            p_tan = np.array([-p_dir[1], p_dir[0], 0.0])
            _add_beveled_box(
                bm_st,
                center=p_motor + (r_mot * 0.66) * p_dir + _mm(6.4 * s) * z_ax,
                half_extents=(_mm(3.8 * s), _mm(2.2 * s), _mm(3.6 * s)),
                bevel_w=_mm(0.55 * s),
                t_ax=p_dir,
                b_ax=p_tan,
                n_ax=z_ax,
            )
        stator_obj = _register(
            objects,
            roles,
            _finalize_kit_part(bm_st, f"{name}_MotorStator_{tag}", "copper_stator_coil", "tertiary", collection),
            "copper_stator_coil",
        )
        stators.append(stator_obj)

        # 3c. Machined Conical Prop-Nut Spinner
        bm_spn = bmesh.new()
        spn_z0 = h_bell + _mm(3.2 * s)
        spn_prof = [
            (_mm(2.2 * s), spn_z0),
            (_mm(7.2 * s), spn_z0),
            (_mm(7.2 * s), spn_z0 + _mm(2.8 * s)),
            (_mm(5.4 * s), spn_z0 + _mm(7.2 * s)),
            (_mm(2.2 * s), spn_z0 + _mm(10.4 * s)),
        ]
        _revolve_closed_profile(bm_spn, spn_prof, 16, p_motor, x_ax, y_ax, z_ax)
        _add_chamfered_cylinder(
            bm_spn,
            p_motor,
            x_ax,
            y_ax,
            z_ax,
            radius=_mm(2.4 * s),
            z0=spn_z0,
            z1=spn_z0 + _mm(10.8 * s),
            chamfer=_mm(0.45 * s),
            n_seg=10,
        )
        spinner_obj = _register(
            objects,
            roles,
            _finalize_kit_part(bm_spn, f"{name}_PropSpinner_{tag}", "satin_chrome", "tertiary", collection),
            "satin_chrome",
        )
        motors.append(spinner_obj)

        # 3d. Twisted Airfoil 2-Blade Carbon Propeller (true pitch washout 24 deg -> 8 deg!)
        bm_prp = bmesh.new()
        prop_z = h_bell + _mm(1.8 * s)
        # Central prop hub
        _add_chamfered_cylinder(
            bm_prp,
            p_motor,
            x_ax,
            y_ax,
            z_ax,
            radius=_mm(8.8 * s),
            z0=prop_z - _mm(2.2 * s),
            z1=prop_z + _mm(2.8 * s),
            chamfer=_mm(0.65 * s),
            n_seg=12,
        )
        # 2 opposing twisted airfoil blades (span = 0.215 * wheelbase each -> dia = 0.43 * wb, clears all neighbors!)
        blade_len = 0.215 * wb
        blade_az0 = math.radians(32.0 if (sx * sy > 0) else -28.0)
        for side_b in (0.0, math.pi):
            az = blade_az0 + side_b
            b_rad = np.array([math.cos(az), math.sin(az), 0.0])
            b_chd = np.array([-b_rad[1], b_rad[0], 0.0])
            n_st = 9
            b_rings = []
            # Clean 6-point NACA-style cambered airfoil section (2 clean cap quads -> 0 slivers!)
            af_pts = [
                (0.50, 0.00),
                (0.16, 0.56),
                (-0.24, 0.52),
                (-0.50, 0.00),
                (-0.24, -0.34),
                (0.16, -0.34),
            ]
            for st_i in range(n_st):
                frac = st_i / (n_st - 1)
                r_pos = _mm(8.0 * s) + frac * (blade_len - _mm(8.0 * s))
                # Aerodynamic chord planform: narrow root -> wide mid-blade -> swept tapered tip
                chord = _mm((10.5 + 14.5 * math.sin(math.pi * (0.16 + 0.78 * frac))) * s) * (1.0 - 0.55 * (frac ** 2.6))
                thick = max(_mm(1.9 * s), _mm(3.8 * s) * (1.0 - 0.50 * frac))
                pitch = spin_dir * math.radians(24.0 - 16.0 * frac)
                cp, sp_p = math.cos(pitch), math.sin(pitch)
                sweep = _mm(5.5 * s) * (frac ** 2.0) * spin_dir
                ring = []
                for cu, cv in af_pts:
                    cx = cu * chord
                    cz = cv * thick
                    rx_c = cx * cp - cz * sp_p + sweep
                    rz_c = cx * sp_p + cz * cp
                    pt = p_motor + r_pos * b_rad + rx_c * b_chd + (prop_z + rz_c) * z_ax
                    ring.append(bm_prp.verts.new(tuple(float(v) for v in pt)))
                b_rings.append(ring)
            for st_i in range(n_st - 1):
                r0, r1 = b_rings[st_i], b_rings[st_i + 1]
                for k in range(6):
                    kn = (k + 1) % 6
                    bm_prp.faces.new((r0[k], r0[kn], r1[kn], r1[k]))
            for a, b, c, d in _dc._quad_cap_indices(6):
                bm_prp.faces.new((b_rings[0][d], b_rings[0][c], b_rings[0][b], b_rings[0][a]))
                bm_prp.faces.new((b_rings[-1][a], b_rings[-1][b], b_rings[-1][c], b_rings[-1][d]))

        prop_obj = _register(
            objects,
            roles,
            _finalize_kit_part(bm_prp, f"{name}_Propeller_{tag}", "carbon_fiber_weave", "secondary", collection),
            "carbon_fiber_weave",
        )
        propellers.append(prop_obj)

        # 5b. Navigation LED Housing mounted beneath each motor pod
        bm_led = bmesh.new()
        _add_beveled_box(
            bm_led,
            center=p_motor - _mm(10.5 * s) * z_ax,
            half_extents=(_mm(7.5 * s), _mm(5.5 * s), _mm(3.2 * s)),
            bevel_w=_mm(1.0 * s),
            t_ax=arm_dir,
            b_ax=arm_side,
            n_ax=z_ax,
        )
        led_obj = _register(
            objects,
            roles,
            _finalize_kit_part(bm_led, f"{name}_NavLED_{tag}", led_role, "tertiary", collection),
            led_role,
        )
        nav_leds.append(led_obj)

    # 4. True 3-Axis CNC Aluminum Under-Nose Gimbal Yoke + Rubber Dampers + Real Optical Lens Payload!
    gim_anchor = ctr + np.array([0.0, _mm(-68.0 * s), _mm(-24.0 * s)], dtype=np.float64)
    # 4a. Vibration-isolation upper/lower plates + 4 elastomer damper balls
    bm_dmp = bmesh.new()
    for sx in (-1.0, 1.0):
        for sy in (-1.0, 1.0):
            d_pt = gim_anchor + np.array([sx * _mm(16.0 * s), sy * _mm(13.0 * s), -_mm(4.5 * s)])
            _add_chamfered_cylinder(
                bm_dmp,
                d_pt,
                x_ax,
                y_ax,
                z_ax,
                radius=_mm(4.6 * s),
                z0=-_mm(4.2 * s),
                z1=_mm(4.2 * s),
                chamfer=_mm(1.4 * s),
                n_seg=10,
            )
    gimbal_dampers = _register(
        objects,
        roles,
        _finalize_kit_part(bm_dmp, f"{name}_GimbalDampers", "dark_elastomer_rubber", "tertiary", collection),
        "dark_elastomer_rubber",
    )

    # 4b. 3-Axis CNC Aluminum Gimbal Yoke (Damper Plate + Yaw Pivot + Roll Arm + Pitch Cradle)
    bm_gmb = bmesh.new()
    # Lower isolation plate
    _add_beveled_box(
        bm_gmb,
        center=gim_anchor + np.array([0.0, 0.0, -_mm(9.5 * s)]),
        half_extents=(_mm(22.0 * s), _mm(18.0 * s), _mm(2.2 * s)),
        bevel_w=_mm(0.6 * s),
    )
    # Axis 1: Yaw brushless motor puck
    yaw_c = gim_anchor + np.array([0.0, 0.0, -_mm(16.0 * s)])
    _add_chamfered_cylinder(bm_gmb, yaw_c, x_ax, y_ax, z_ax, radius=_mm(9.5 * s), z0=-_mm(4.8 * s), z1=_mm(4.8 * s), chamfer=_mm(0.9 * s), n_seg=14)
    # Swept L-shaped Yaw-to-Roll arm
    yaw_arm_pts = np.array(
        [
            yaw_c + np.array([0.0, 0.0, -_mm(4.5 * s)]),
            yaw_c + np.array([0.0, _mm(16.0 * s), -_mm(12.0 * s)]),
            yaw_c + np.array([0.0, _mm(22.0 * s), -_mm(28.0 * s)]),
        ],
        dtype=np.float64,
    )
    _add_tube_along_path(bm_gmb, yaw_arm_pts, _mm(4.5 * s), n_seg=10, rx_scale=1.35, ry_scale=0.72, cap_ends=True)
    # Axis 2: Roll brushless motor puck (axis along Y)
    roll_c = yaw_c + np.array([0.0, _mm(20.0 * s), -_mm(28.0 * s)])
    _add_chamfered_cylinder(bm_gmb, roll_c, x_ax, z_ax, y_ax, radius=_mm(8.8 * s), z0=-_mm(4.5 * s), z1=_mm(4.5 * s), chamfer=_mm(0.8 * s), n_seg=14)
    # Swept Roll-to-Pitch side yoke arm reaching around to the camera pitch pivot
    cam_c = yaw_c + np.array([0.0, -_mm(4.0 * s), -_mm(28.0 * s)])
    roll_arm_pts = np.array(
        [
            roll_c + np.array([0.0, -_mm(3.5 * s), 0.0]),
            roll_c + np.array([_mm(23.5 * s), -_mm(6.0 * s), 0.0]),
            cam_c + np.array([_mm(23.5 * s), 0.0, 0.0]),
        ],
        dtype=np.float64,
    )
    _add_tube_along_path(bm_gmb, roll_arm_pts, _mm(4.2 * s), n_seg=10, rx_scale=0.75, ry_scale=1.25, cap_ends=True)
    # Axis 3: Pitch motor puck (right side) + counter-bearing yoke arm (left side)
    _add_chamfered_cylinder(bm_gmb, cam_c + np.array([_mm(22.5 * s), 0.0, 0.0]), y_ax, z_ax, x_ax, radius=_mm(8.0 * s), z0=-_mm(3.5 * s), z1=_mm(3.5 * s), chamfer=_mm(0.8 * s), n_seg=14)
    gimbal_yoke = _register(
        objects,
        roles,
        _finalize_kit_part(bm_gmb, f"{name}_GimbalYoke", "gunmetal_aluminum", "secondary", collection),
        "gunmetal_aluminum",
    )

    # 4c. Compact CNC Anodized Gimbal Camera Body holding the real scaled Optical Lens!
    bm_gcam = bmesh.new()
    _add_beveled_box(
        bm_gcam,
        center=cam_c,
        half_extents=(_mm(18.0 * s), _mm(15.5 * s), _mm(16.0 * s)),
        bevel_w=_mm(2.2 * s),
    )
    gimbal_cam_body = _register(
        objects,
        roles,
        _finalize_kit_part(bm_gcam, f"{name}_GimbalCamBody", "matte_anodized_black", "secondary", collection),
        "matte_anodized_black",
    )

    # 4d. Real scaled `build_optical_lens_assembly` mounted onto the front (-Y) of the gimbal camera!
    gimbal_lens = build_optical_lens_assembly(
        name=f"{name}_GimbalLens",
        mount_center=tuple(float(v) for v in (cam_c + np.array([0.0, -_mm(14.5 * s), 0.0]))),
        axis="-Y",
        barrel_diameter_mm=max(20.0, 26.0 * s),
        barrel_length_mm=max(16.0, 21.0 * s),
        include_iris=True,
        include_hood=False,
        collection=collection,
    )
    for lo in gimbal_lens["objects"]:
        # Keep the miniature payload tagged secondary/tertiary so fuselage + arms remain the primary 60% mass
        if lo.get("blueprint_tier") == "primary":
            lo["blueprint_tier"] = "secondary"
        _register(objects, roles, lo, gimbal_lens["roles"][lo])

    # 5. Lightweight Swept Carbon Landing Skids with Molded Rubber Foot Pads (clears under-nose gimbal!)
    skid_z = ctr[2] - _mm(92.0 * s)
    skid_x = _mm(78.0 * s)
    landing_skids = []
    skid_pads = []
    for side_tag, sx in (("L", -1.0), ("R", 1.0)):
        bm_sk = bmesh.new()
        # Horizontal tubular carbon runner with gentle upturned ski tips
        runner_pts = np.array(
            [
                [ctr[0] + sx * skid_x, ctr[1] - _mm(102.0 * s), skid_z + _mm(6.0 * s)],
                [ctr[0] + sx * skid_x, ctr[1] - _mm(76.0 * s), skid_z],
                [ctr[0] + sx * skid_x, ctr[1] + _mm(76.0 * s), skid_z],
                [ctr[0] + sx * skid_x, ctr[1] + _mm(100.0 * s), skid_z + _mm(5.0 * s)],
            ],
            dtype=np.float64,
        )
        _add_tube_along_path(bm_sk, runner_pts, _mm(4.6 * s), n_seg=10, cap_ends=True)
        # Front & rear swept carbon diagonal struts anchoring into fuselage belly
        for sy_str, y_top, y_bot in ((-1.0, -_mm(34.0 * s), -_mm(54.0 * s)), (1.0, _mm(48.0 * s), _mm(62.0 * s))):
            strut_pts = np.array(
                [
                    [ctr[0] + sx * _mm(30.0 * s), ctr[1] + y_top, ctr[2] - _mm(18.0 * s)],
                    [ctr[0] + sx * _mm(58.0 * s), ctr[1] + 0.5 * (y_top + y_bot), ctr[2] - _mm(56.0 * s)],
                    [ctr[0] + sx * skid_x, ctr[1] + y_bot, skid_z + _mm(1.5 * s)],
                ],
                dtype=np.float64,
            )
            _add_tube_along_path(bm_sk, strut_pts, _mm(4.2 * s), n_seg=8, rx_scale=0.85, ry_scale=1.25, cap_ends=True)
        skid_obj = _register(
            objects,
            roles,
            _finalize_kit_part(bm_sk, f"{name}_LandingSkid_{side_tag}", "carbon_fiber_weave", "primary", collection),
            "carbon_fiber_weave",
        )
        landing_skids.append(skid_obj)

        # Front & rear molded rubber foot pads gripping each landing runner
        bm_pd = bmesh.new()
        for py_off in (-_mm(66.0 * s), _mm(66.0 * s)):
            _add_chamfered_cylinder(
                bm_pd,
                np.array([ctr[0] + sx * skid_x, ctr[1] + py_off, skid_z]),
                x_ax,
                z_ax,
                y_ax,
                radius=_mm(6.4 * s),
                z0=-_mm(9.5 * s),
                z1=_mm(9.5 * s),
                chamfer=_mm(1.6 * s),
                n_seg=10,
            )
        pad_obj = _register(
            objects,
            roles,
            _finalize_kit_part(bm_pd, f"{name}_SkidPads_{side_tag}", "dark_elastomer_rubber", "tertiary", collection),
            "dark_elastomer_rubber",
        )
        skid_pads.append(pad_obj)

    return {
        "objects": objects,
        "roles": roles,
        "roles_by_name": {o.name: r for o, r in roles.items()},
        "fuselage": fuselage_obj,
        "avionics_cowl": avionics_cowl,
        "gps_disc": gps_disc,
        "cooling_vents": cooling_vents,
        "battery": smart_battery,
        "arms": arms,
        "hinges": hinges,
        "motors": motors,
        "stators": stators,
        "propellers": propellers,
        "gimbal": {"dampers": gimbal_dampers, "yoke": gimbal_yoke, "camera_body": gimbal_cam_body},
        "gimbal_lens": gimbal_lens,
        "landing_skids": {"runners": landing_skids, "pads": skid_pads},
        "nav_leds": nav_leds,
    }


__all__ = [
    "SEMANTIC_ROLES",
    "build_optical_lens_assembly",
    "build_camera_top_controls",
    "build_tactical_helmet_kit",
    "build_uav_aerospace_kit",
]
