"""flow1_survey_quadcopter.py — Wave D Gauntlet Model #1 (Flow 1: 3D Maquette -> Ortho -> Part-Graph -> Hero Build).

Builds a senior AAA-grade **Industrial Field Survey Quad-Copter** ("Parallax PX-Q42") born
directly from Flow 1:
  1. Volumetric 3D maquette (`kit/gen/maquette.py`) + mathematically consistent ortho sheet
  2. Automatic part-graph decomposition (`kit/tools/design_decompose.py`)
  3. Detailed hard-surface + SubD hero assembly using Wave B craft tools:
     - Compound-curved beveled carapace with recessed panel shadow-gap seam (`rbx_detail_craft`)
       and 3-layer worn survey livery + chipped `"PX-Q42"` stencil & hazard chevron markings
       (`pbr_smart_materials` v2 `stamp_technical_decal`)
     - 4 diagonal carbon-fiber-styled beveled arms wrapped with machined chassis root collars
       & elastomer gaskets (`add_mating_collar_gasket`)
     - 4 precision brushless motor pods with stepped cooling rings, bolted flange collars,
       machined spinner hubs, and sculpted twin-blade airfoil propellers
     - Front stabilized 2-axis gimbal optic: titanium yoke, stepped lens barrel, 100%-quad
       45-deg diamond-knurl focus collar (`add_machined_knurl_band`), and multi-element
       coated cyan/emerald optical glass
     - Underslung hot-swap telemetry battery bay, top RTK/GPS antenna puck mast, and twin
       angled landing skids with chamfered rubber foot pads
  4. Full `topo_audit` (0 n-gons, <0.5% slivers, 100% sharp/seam sync) + `craft_audit >= 82`
     and Marmoset-grade AgX HDRI Cycles lookdev (`rbx_lookdev.setup_studio_hdri_rig`).
"""

from __future__ import annotations

import json
import math
import os
import sys

import numpy as np

_HERE = os.path.dirname(os.path.abspath(__file__))
_KIT = os.path.abspath(os.path.join(_HERE, "..", ".."))
for _p in (os.path.join(_KIT, "blender"), os.path.join(_KIT, "gen"), os.path.join(_KIT, "tools")):
    if _p not in sys.path:
        sys.path.insert(0, _p)

MM_TO_M = 0.001


def survey_quadcopter_maquette_spec(name: str = "px_q42_survey_quadcopter") -> dict:
    """Return the Flow 1 volumetric maquette spec (in mm) for the Field Survey Quad-Copter."""
    return {
        "name": name,
        "unit": "mm",
        "symmetry": "X",
        "parts": [
            {"name": "carapace_shell", "primitive": "subd_box", "size": [146.0, 210.0, 58.0],
             "location": [0.0, 0.0, 128.0], "subdiv_levels": 2, "material": "ceramic_white", "role": "hero"},
            {"name": "avionics_chassis", "primitive": "box", "size": [116.0, 174.0, 34.0],
             "location": [0.0, 4.0, 82.0], "material": "anodized_slate", "role": "structural"},
            {"name": "rtk_gps_mast", "primitive": "cylinder", "size": [48.0, 48.0, 26.0],
             "location": [0.0, 32.0, 172.0], "material": "signal_amber", "role": "detail"},
            {"name": "gimbal_optic_pod", "primitive": "cylinder", "size": [52.0, 52.0, 56.0],
             "location": [0.0, -124.0, 90.0], "rotation_deg": [90.0, 0.0, 0.0],
             "material": "titanium", "role": "hero"},
            {"name": "front_arm", "primitive": "box", "size": [140.0, 22.0, 20.0],
             "location": [126.0, -96.0, 118.0], "rotation_deg": [0.0, 0.0, -34.0],
             "symmetry": "X", "material": "matte_polymer", "role": "structural"},
            {"name": "rear_arm", "primitive": "box", "size": [140.0, 22.0, 20.0],
             "location": [126.0, 102.0, 118.0], "rotation_deg": [0.0, 0.0, 34.0],
             "symmetry": "X", "material": "matte_polymer", "role": "structural"},
            {"name": "front_motor_pod", "primitive": "cylinder", "size": [44.0, 44.0, 36.0],
             "location": [186.0, -138.0, 136.0], "symmetry": "X", "material": "titanium", "role": "hero"},
            {"name": "rear_motor_pod", "primitive": "cylinder", "size": [44.0, 44.0, 36.0],
             "location": [186.0, 144.0, 136.0], "symmetry": "X", "material": "titanium", "role": "hero"},
            {"name": "landing_skid", "primitive": "box", "size": [16.0, 188.0, 16.0],
             "location": [84.0, 2.0, 10.0], "symmetry": "X", "material": "rubber_grip", "role": "structural"},
            {"name": "skid_strut", "primitive": "box", "size": [14.0, 20.0, 62.0],
             "location": [74.0, 2.0, 48.0], "symmetry": "X", "material": "matte_polymer", "role": "structural"},
        ],
    }


def _coons_cap_ring(bm, ring_end, flip=False):
    """Fill an even-N boundary ring with a hub-free Coons quad patch (0 fan hubs, 0 slivers)."""
    n_seg = len(ring_end)
    su = max(1, n_seg // 4)
    sv = max(1, (n_seg // 2) - su)
    pts = np.array([tuple(v.co) for v in ring_end], dtype=np.float64)
    B = pts[0 : su + 1]
    R = pts[su : su + sv + 1]
    T = pts[su + sv : 2 * su + sv + 1][::-1]
    L = np.vstack([pts[2 * su + sv :], pts[0:1]])[::-1]
    grid = {}
    for ii in range(su + 1):
        grid[(ii, 0)] = ring_end[ii]
        grid[(ii, sv)] = ring_end[2 * su + sv - ii]
    for jj in range(1, sv):
        grid[(su, jj)] = ring_end[su + jj]
        grid[(0, jj)] = ring_end[(2 * su + 2 * sv - jj) % n_seg]
    for ii in range(1, su):
        s = ii / float(su)
        for jj in range(1, sv):
            t = jj / float(sv)
            pt = (
                (1.0 - t) * B[ii] + t * T[ii] + (1.0 - s) * L[jj] + s * R[jj]
                - ((1.0 - s) * (1.0 - t) * B[0] + s * (1.0 - t) * B[-1] + s * t * T[-1] + (1.0 - s) * t * T[0])
            )
            grid[(ii, jj)] = bm.verts.new((float(pt[0]), float(pt[1]), float(pt[2])))
    for ii in range(su):
        for jj in range(sv):
            vs_q = (grid[(ii, jj)], grid[(ii + 1, jj)], grid[(ii + 1, jj + 1)], grid[(ii, jj + 1)])
            bm.faces.new(vs_q[::-1] if flip else vs_q)


def _make_lathe(name, profile_rz_mm, n_seg=24, axis="Z", center_mm=(0.0, 0.0, 0.0), closed_loop=False, collection=None):
    import bmesh  # noqa: PLC0415
    import maquette as MQ  # noqa: PLC0415
    import rbx_detail_craft as DC  # noqa: PLC0415

    bm = bmesh.new()
    t_ax, b_ax, n_ax = DC._axis_basis(axis)
    orig = np.asarray(center_mm, dtype=np.float64) * MM_TO_M
    rings = []
    for r_mm, z_mm in profile_rz_mm:
        r_u = max(1e-5, float(r_mm) * MM_TO_M)
        z_u = float(z_mm) * MM_TO_M
        ring = []
        for k in range(n_seg):
            ang = 2.0 * math.pi * k / n_seg
            p = orig + (r_u * math.cos(ang)) * t_ax + (r_u * math.sin(ang)) * b_ax + z_u * n_ax
            ring.append(bm.verts.new((float(p[0]), float(p[1]), float(p[2]))))
        rings.append(ring)

    m = len(rings)
    lim = m if closed_loop else (m - 1)
    for i in range(lim):
        r0, r1 = rings[i], rings[(i + 1) % m]
        for k in range(n_seg):
            kn = (k + 1) % n_seg
            bm.faces.new((r0[k], r0[kn], r1[kn], r1[k]))
    if not closed_loop:
        _coons_cap_ring(bm, rings[-1], flip=False)
        _coons_cap_ring(bm, rings[0], flip=True)

    bmesh.ops.recalc_face_normals(bm, faces=bm.faces[:])
    bm.normal_update()
    obj, _ = DC._finalize_new_object(bm, name, collection=collection, sharp_deg=30.0, explicit_sharp_deg=30.0)
    MQ.enforce_sharp_seams(obj, sharp_deg=30.0, weighted_normal=True)
    return obj


def _make_beveled_box(name, size_mm, center_mm=(0.0, 0.0, 0.0), rot_deg=(0.0, 0.0, 0.0), bevel_mm=1.6, segs=2, collection=None):
    import bmesh  # noqa: PLC0415
    import maquette as MQ  # noqa: PLC0415
    import rbx_detail_craft as DC  # noqa: PLC0415
    from mathutils import Euler, Matrix  # noqa: PLC0415

    bm = bmesh.new()
    ret = bmesh.ops.create_cube(bm, size=1.0)
    sx, sy, sz = (float(v) * MM_TO_M for v in size_mm)
    bmesh.ops.scale(bm, vec=(sx, sy, sz), verts=ret["verts"])
    bev_u = min(float(bevel_mm) * MM_TO_M, min(sx, sy, sz) * 0.28)
    if bev_u > 1e-6:
        bmesh.ops.bevel(
            bm,
            geom=bm.edges[:],
            offset=bev_u,
            offset_type="OFFSET",
            segments=max(1, int(segs)),
            profile=0.55,
            affect="EDGES",
            clamp_overlap=True,
        )
    rot_m = Euler(tuple(math.radians(float(a)) for a in rot_deg), "XYZ").to_matrix().to_4x4()
    tr_m = Matrix.Translation(tuple(float(v) * MM_TO_M for v in center_mm))
    bmesh.ops.transform(bm, matrix=tr_m @ rot_m, verts=bm.verts[:])
    bmesh.ops.recalc_face_normals(bm, faces=bm.faces[:])
    bm.normal_update()
    obj, _ = DC._finalize_new_object(bm, name, collection=collection, sharp_deg=30.0, explicit_sharp_deg=30.0)
    MQ.enforce_sharp_seams(obj, sharp_deg=30.0, weighted_normal=True)
    return obj


def _make_swept_arm(name, p0_mm, p1_mm, width_mm=20.0, height_mm=17.0, bevel_mm=2.4, collection=None):
    """Build a chamfered octagonal-section tubular carbon-fiber boom arm between two 3D points."""
    import bmesh  # noqa: PLC0415
    import maquette as MQ  # noqa: PLC0415
    import rbx_detail_craft as DC  # noqa: PLC0415

    a = np.asarray(p0_mm, dtype=np.float64) * MM_TO_M
    b = np.asarray(p1_mm, dtype=np.float64) * MM_TO_M
    d = b - a
    length = float(np.linalg.norm(d))
    fwd = d / max(length, 1e-9)
    up_ref = np.array([0.0, 0.0, 1.0])
    side = np.cross(up_ref, fwd)
    side /= max(float(np.linalg.norm(side)), 1e-9)
    up = np.cross(fwd, side)
    up /= max(float(np.linalg.norm(up)), 1e-9)

    hw = 0.5 * width_mm * MM_TO_M
    hh = 0.5 * height_mm * MM_TO_M
    ch = min(bevel_mm * MM_TO_M, hw * 0.42, hh * 0.42)
    # 8-vertex chamfered octagonal cross-section (pure quads, crisp specular bevel rails!)
    sec_2d = [
        (-hw + ch, -hh),
        (hw - ch, -hh),
        (hw, -hh + ch),
        (hw, hh - ch),
        (hw - ch, hh),
        (-hw + ch, hh),
        (-hw, hh - ch),
        (-hw, -hh + ch),
    ]
    n_seg = len(sec_2d)
    # 7 evenly spaced axial stations with chamfered end caps (no >3.5x edge jumps!)
    ch_end = min(1.8 * MM_TO_M, length * 0.04)
    ts = [0.0, ch_end / length, 0.22, 0.50, 0.78, 1.0 - ch_end / length, 1.0]
    scales = [0.84, 1.0, 0.96, 0.92, 0.88, 0.86, 0.74]

    bm = bmesh.new()
    rings = []
    for t, sc in zip(ts, scales):
        c_pt = a + fwd * (t * length)
        ring = []
        for sx, sy in sec_2d:
            p = c_pt + (sx * sc) * side + (sy * sc) * up
            ring.append(bm.verts.new((float(p[0]), float(p[1]), float(p[2]))))
        rings.append(ring)

    for i in range(len(rings) - 1):
        r0, r1 = rings[i], rings[i + 1]
        for k in range(n_seg):
            kn = (k + 1) % n_seg
            bm.faces.new((r0[k], r0[kn], r1[kn], r1[k]))
    _coons_cap_ring(bm, rings[-1], flip=False)
    _coons_cap_ring(bm, rings[0], flip=True)

    bmesh.ops.recalc_face_normals(bm, faces=bm.faces[:])
    bm.normal_update()
    obj, _ = DC._finalize_new_object(bm, name, collection=collection, sharp_deg=30.0, explicit_sharp_deg=30.0)
    MQ.enforce_sharp_seams(obj, sharp_deg=30.0, weighted_normal=True)
    return obj


def _make_propeller_pair(name, hub_mm, blade_radius_mm=92.0, twist_deg=14.0, yaw_deg=25.0, collection=None):
    """Build a sculpted all-quad twin-blade airfoil propeller (hub boss + 2 twisted tapered blades)."""
    import bmesh  # noqa: PLC0415
    import maquette as MQ  # noqa: PLC0415
    import rbx_detail_craft as DC  # noqa: PLC0415

    bm = bmesh.new()
    cx, cy, cz = (float(v) * MM_TO_M for v in hub_mm)
    yaw_rad = math.radians(float(yaw_deg))
    cyaw, syaw = math.cos(yaw_rad), math.sin(yaw_rad)

    for sign in (-1.0, 1.0):
        # 6 stations from hub collar (r=11mm) to tip (r=blade_radius_mm)
        stations = [
            (10.5, 11.0, 3.2, 0.25),
            (22.0, 15.5, 3.0, 0.65),
            (44.0, 17.0, 2.5, 0.95),
            (68.0, 15.0, 2.0, 1.00),
            (84.0, 10.5, 1.6, 0.85),
            (blade_radius_mm, 5.2, 1.1, 0.70),
        ]
        rings = []
        for r_mm, chord_mm, thick_mm, twist_frac in stations:
            hc = 0.5 * chord_mm * MM_TO_M
            ht = 0.5 * thick_mm * MM_TO_M
            ch = min(hc * 0.25, ht * 0.45)
            # 8-vert beveled airfoil cross-section
            prof = [
                (-hc + ch, -ht),
                (hc - ch, -ht),
                (hc, -ht + ch),
                (hc, ht - ch),
                (hc - ch, ht),
                (-hc + ch, ht),
                (-hc, ht - ch),
                (-hc, -ht + ch),
            ]
            tw = math.radians(float(twist_deg) * twist_frac * sign)
            ctw, stw = math.cos(tw), math.sin(tw)
            r_u = r_mm * MM_TO_M * sign
            ring = []
            for lx, lz in prof:
                # Twist blade chord around span axis
                ry_local = lx * ctw - lz * stw
                rz_local = lx * stw + lz * ctw
                # Apply blade yaw around Z
                wx = cx + r_u * cyaw - ry_local * syaw
                wy = cy + r_u * syaw + ry_local * cyaw
                wz = cz + rz_local
                ring.append(bm.verts.new((wx, wy, wz)))
            rings.append(ring)

        n_s = len(rings[0])
        for i in range(len(rings) - 1):
            r0, r1 = rings[i], rings[i + 1]
            for k in range(n_s):
                kn = (k + 1) % n_s
                bm.faces.new((r0[k], r0[kn], r1[kn], r1[k]))
        _coons_cap_ring(bm, rings[-1], flip=(sign < 0))
        _coons_cap_ring(bm, rings[0], flip=(sign > 0))

    bmesh.ops.recalc_face_normals(bm, faces=bm.faces[:])
    bm.normal_update()
    obj, _ = DC._finalize_new_object(bm, name, collection=collection, sharp_deg=30.0, explicit_sharp_deg=30.0)
    MQ.enforce_sharp_seams(obj, sharp_deg=30.0, weighted_normal=True)
    return obj


def build_survey_quadcopter(out_dir=None, run_maquette_stage=True, render_ortho=False):
    """Build the complete Flow 1 Gauntlet Model #1 inside Blender 5.2 and return full audit results."""
    import bmesh  # noqa: PLC0415
    import bpy  # noqa: PLC0415
    import craft_audit as CA  # noqa: PLC0415
    import design_decompose as DD  # noqa: PLC0415
    import maquette as MQ  # noqa: PLC0415
    import pbr_smart_materials as PSM  # noqa: PLC0415
    import rbx_detail_craft as DC  # noqa: PLC0415
    import rbx_lookdev as LD  # noqa: PLC0415
    import topo_audit as TA  # noqa: PLC0415

    bpy.ops.wm.read_factory_settings(use_empty=True)

    # ------------------------------------------------------------------
    # Stage 1: Flow 1 Maquette -> Ortho Sheet -> Part-Graph Decomposition
    # ------------------------------------------------------------------
    flow1_info = {}
    if run_maquette_stage:
        spec = survey_quadcopter_maquette_spec()
        maq_col = bpy.data.collections.new("Flow1_Maquette_Ref")
        bpy.context.scene.collection.children.link(maq_col)
        built_maq = MQ.build_maquette(spec, unit_scale="mm", backend="local", collection=maq_col)
        pg = DD.decompose_blender_objects(built_maq["objects"], name=spec["name"], unit_scale="mm")
        flow1_info["maquette_parts"] = len(built_maq["objects"])
        flow1_info["part_graph_symmetry"] = pg["symmetry"]["axis"]
        flow1_info["part_graph_routes"] = pg["route_summary"]
        if render_ortho and out_dir:
            ortho_dir = os.path.join(out_dir, "flow1_maquette_ortho")
            ortho_res = MQ.render_maquette_views(
                built_maq["objects"],
                out_dir=ortho_dir,
                views=("front", "side", "top", "three_quarter"),
                res=256,
                unit_scale="mm",
                title="PX-Q42 SURVEY QUADCOPTER MAQUETTE",
            )
            flow1_info["ortho_sheet"] = ortho_res.get("sheet_path")
            flow1_info["ortho_consistency"] = ortho_res.get("consistency")
        # Clear maquette stage before constructing the production AAA hero build
        bpy.ops.wm.read_factory_settings(use_empty=True)

    # ------------------------------------------------------------------
    # Stage 2: AAA Production Build (PX-Q42 Industrial Field Survey Quad-Copter)
    # ------------------------------------------------------------------
    col = bpy.data.collections.new("PX_Q42_Survey_Quadcopter")
    bpy.context.scene.collection.children.link(col)
    parts = []

    # Prepare composed chipped-stencil PBR texture for the hero upper carapace!
    import tempfile  # noqa: PLC0415

    tex_dir = os.path.join(out_dir, "flow1_quadcopter_pbr") if out_dir else os.path.join(tempfile.gettempdir(), "parallax_f1_pbr")
    os.makedirs(tex_dir, exist_ok=True)
    res_t = 512
    yy_t, xx_t = np.mgrid[0:res_t, 0:res_t].astype(np.float32) / float(res_t)
    # Realistic carapace AO (darker around panel borders) + ridge curvature
    edge_d = np.minimum(np.minimum(xx_t, 1.0 - xx_t), np.minimum(yy_t, 1.0 - yy_t))
    ao_c = np.clip(0.55 + 0.45 * np.clip(edge_d / 0.14, 0.0, 1.0), 0.35, 1.0).astype(np.float32)
    curv_c = np.clip(0.50 + 0.34 * np.clip((0.12 - edge_d) / 0.12, 0.0, 1.0), 0.0, 1.0).astype(np.float32)
    carapace_preset = {
        "base_preset": "painted_armor_olive",
        "name": "survey_ceramic_amber_coat",
        "base_color": (0.76, 0.74, 0.68),      # field expedition ceramic sand-white
        "primer_color": (0.58, 0.54, 0.36),    # zinc-chromate primer halo
        "wear_color": (0.64, 0.67, 0.71),      # bare aluminum alloy chips on edges
        "wear_metallic": 0.94,
        "wear_roughness": 0.24,
        "grime_color": (0.14, 0.12, 0.09),     # field dust & crevice oil
        "roughness": 0.38,
        "coat_weight": 0.24,
    }
    cara_maps = PSM.compose_smart_pbr_maps(carapace_preset, {"ao": ao_c, "curvature": curv_c}, wear=0.48, grime=0.38, seed=42)
    # Stamp bold industrial orange/amber survey stripe + chipped serial "PX-Q42" + hazard chevrons!
    cara_maps = PSM.stamp_technical_decal(
        cara_maps,
        kind="hazard_chevrons",
        uv_box=(0.08, 0.74, 0.92, 0.84),
        color=(0.86, 0.46, 0.08),
        opacity=0.92,
        wear_chipping=0.65,
        opts={"stripes": 12, "border": True},
    )
    cara_maps = PSM.stamp_technical_decal(
        cara_maps,
        kind="serial_text",
        uv_box=(0.18, 0.42, 0.82, 0.58),
        text="PX-Q42",
        color=(0.14, 0.16, 0.19),
        opacity=0.94,
        wear_chipping=0.72,
        engrave_depth=-0.08,
        opts={"frame": True},
    )
    cara_maps = PSM.stamp_technical_decal(
        cara_maps,
        kind="warning_arrow",
        uv_box=(0.40, 0.16, 0.60, 0.28),
        color=(0.86, 0.44, 0.08),
        opacity=0.92,
        wear_chipping=0.55,
        opts={"direction": "up"},
    )
    saved_cara = PSM.save_smart_pbr_set(cara_maps, tex_dir, "px_q42_carapace", engine="roblox")

    # 1. Hero Compound-Curved Armored Carapace Shell (chamfered multi-station loft + real recessed shadow-gap seam!)
    carapace = _make_beveled_box(
        "Q42_Upper_Carapace",
        size_mm=(136.0, 196.0, 46.0),
        center_mm=(0.0, 0.0, 124.0),
        bevel_mm=4.2,
        segs=2,
        collection=col,
    )
    # Gently taper nose & crown for aerodynamic industrial UAV silhouette (keeping pure-quad edge flow!)
    bm_c = bmesh.new()
    bm_c.from_mesh(carapace.data)
    for v in bm_c.verts:
        yn = v.co.y / (0.098)  # [-1 front, +1 rear]
        zn = (v.co.z - 0.124) / 0.023  # [-1 bot, +1 top]
        taper_x = 1.0 - 0.16 * max(0.0, -yn) - 0.10 * max(0.0, yn) - 0.12 * max(0.0, zn)
        v.co.x *= taper_x
        if zn > 0.0:
            v.co.z += 0.006 * (1.0 - min(1.0, (v.co.x / 0.068) ** 2)) * (1.0 - 0.35 * abs(yn))
    bmesh.ops.recalc_face_normals(bm_c, faces=bm_c.faces[:])
    bm_c.normal_update()
    # Planar top UV for crisp chipped stencil readability on carapace crown!
    uv_c = bm_c.loops.layers.uv.active or bm_c.loops.layers.uv.new("UVMap")
    for f in bm_c.faces:
        for lp in f.loops:
            u = 0.5 + (lp.vert.co.x / 0.15)
            v_uv = 0.5 + (lp.vert.co.y / 0.21)
            lp[uv_c].uv = (max(0.02, min(0.98, u)), max(0.02, min(0.98, v_uv)))
    bm_c.to_mesh(carapace.data)
    bm_c.free()
    carapace.data.update()
    MQ.enforce_sharp_seams(carapace, sharp_deg=30.0, weighted_normal=True)
    PSM.apply_smart_material(carapace, carapace_preset, baked_paths=saved_cara["files"], wear=0.48, grime=0.38, name="Q42_CarapaceMat")
    # Cut a real physical 1.0mm recessed clamshell panel shadow-gap seam along carapace!
    DC.add_shadow_gap_seam(
        carapace,
        plane_point=(0.0, -0.022, 0.124),
        plane_normal=(0.0, 1.0, 0.0),
        gap_mm=1.1,
        depth_mm=1.4,
        bevel_mm=0.30,
        unit_scale="meters",
    )
    MQ.enforce_sharp_seams(carapace, sharp_deg=30.0, weighted_normal=True)
    parts.append(carapace)

    # 2. Lower Machined Avionics Chassis Spine (seated cleanly below carapace with 0.8mm shadow gap!)
    chassis = _make_beveled_box(
        "Q42_Avionics_Chassis",
        size_mm=(108.0, 168.0, 30.0),
        center_mm=(0.0, 2.0, 85.2),
        bevel_mm=2.2,
        segs=2,
        collection=col,
    )
    PSM.apply_smart_material(chassis, "anodized_gunmetal", wear=0.45, grime=0.40, name="Q42_ChassisGunmetal")
    parts.append(chassis)

    # 3. Rear Hot-Swap LiPo Battery Module + Chamfered Latch Ribs (seated cleanly behind chassis & below carapace!)
    battery = _make_beveled_box(
        "Q42_Battery_Pack",
        size_mm=(78.0, 42.0, 28.0),
        center_mm=(0.0, 107.8, 85.2),
        bevel_mm=2.0,
        segs=2,
        collection=col,
    )
    PSM.apply_smart_material(battery, "tactical_polymer", wear=0.40, grime=0.36, name="Q42_BatteryPolymer")
    parts.append(battery)

    # Emissive cyan telemetry status bar seated cleanly on rear battery face
    led_bar = _make_beveled_box(
        "Q42_Telemetry_LED",
        size_mm=(34.0, 4.0, 6.0),
        center_mm=(0.0, 131.6, 87.0),
        bevel_mm=0.5,
        segs=2,
        collection=col,
    )
    PSM.apply_smart_material(
        led_bar,
        "optical_glass",
        wear=0.10,
        grime=0.05,
        name="Q42_StatusCyanLED",
        emission_color=(0.12, 0.78, 0.96),
        emission_strength=3.2,
    )
    parts.append(led_bar)

    # 4. Top RTK/GPS Survey Antenna Mast Collar + Signal-Amber Dome Puck (seated on carapace crown!)
    gps_collar = DC.add_mating_collar_gasket(
        name="Q42_RTK_Collar",
        center=(0.0, 0.032, 0.1525),
        axis="Z",
        radius_mm=14.0,
        flange_width_mm=5.0,
        collar_height_mm=5.0,
        gasket_mm=1.1,
        bolts=4,
        unit_scale="meters",
        collection=col,
    )
    for hw in gps_collar["objects"]:
        if "Gasket" not in hw.name:
            PSM.apply_smart_material(hw, "brushed_titanium", wear=0.42, grime=0.32, name="Q42_RTKCollarTi")
        parts.append(hw)

    rtk_stem = _make_lathe(
        "Q42_RTK_Stem",
        [(8.2, 159.2), (9.2, 160.2), (9.2, 174.0), (8.2, 175.0)],
        n_seg=16,
        axis="Z",
        collection=col,
    )
    PSM.apply_smart_material(rtk_stem, "anodized_gunmetal", wear=0.40, grime=0.30, name="Q42_RTKStemMat")
    parts.append(rtk_stem)

    rtk_puck = _make_lathe(
        "Q42_RTK_Antenna_Puck",
        [(20.0, 175.6), (25.5, 177.2), (27.0, 179.6), (27.0, 187.0), (24.5, 191.5), (18.0, 193.5)],
        n_seg=24,
        axis="Z",
        center_mm=(0.0, 32.0, 0.0),
        collection=col,
    )
    amber_preset = {
        "base_preset": "painted_armor_olive",
        "name": "survey_signal_amber",
        "base_color": (0.86, 0.44, 0.08),
        "primer_color": (0.62, 0.45, 0.24),
        "wear_color": (0.72, 0.74, 0.77),
        "roughness": 0.36,
    }
    PSM.apply_smart_material(rtk_puck, amber_preset, wear=0.42, grime=0.28, name="Q42_RTKAmber")
    parts.append(rtk_puck)

    # 5. Four Diagonal Carbon-Fiber Arms + Machined Root Collars + 4 Brushless Motor Pods + Twisted Props!
    arm_configs = [
        ("FL", (-58.0, -58.0, 114.0), (-178.0, -142.0, 128.0), 22.0),
        ("FR", (58.0, -58.0, 114.0), (178.0, -142.0, 128.0), -22.0),
        ("RL", (-58.0, 62.0, 114.0), (-178.0, 148.0, 128.0), -32.0),
        ("RR", (58.0, 62.0, 114.0), (178.0, 148.0, 128.0), 32.0),
    ]
    for tag, p_root, p_tip, prop_yaw in arm_configs:
        arm_dir = np.asarray(p_tip) - np.asarray(p_root)
        arm_dir = arm_dir / float(np.linalg.norm(arm_dir))
        # Machined chassis root socket collar wrapping the arm root junction
        root_col = DC.add_mating_collar_gasket(
            name=f"Q42_ArmRoot_Collar_{tag}",
            center=(np.asarray(p_root) * MM_TO_M).tolist(),
            axis=arm_dir.tolist(),
            radius_mm=11.0,
            flange_width_mm=4.5,
            collar_height_mm=6.0,
            gasket_mm=1.0,
            bolts=4,
            unit_scale="meters",
            collection=col,
        )
        for hw in root_col["objects"]:
            if "Gasket" not in hw.name:
                PSM.apply_smart_material(hw, "brushed_titanium", wear=0.46, grime=0.34, name=f"Q42_RootTi_{tag}")
            parts.append(hw)

        # Carbon-fiber beveled boom arm starting cleanly at collar exit and ending cleanly at motor collar
        p_a = np.asarray(p_root) + arm_dir * 7.5
        p_b = np.asarray(p_tip) - arm_dir * 23.5
        arm_obj = _make_swept_arm(f"Q42_Carbon_Arm_{tag}", p_a, p_b, width_mm=20.0, height_mm=17.0, bevel_mm=2.4, collection=col)
        PSM.apply_smart_material(arm_obj, "tactical_polymer", wear=0.38, grime=0.32, name=f"Q42_CarbonMat_{tag}")
        parts.append(arm_obj)

        # Motor mount base collar + gasket seated beneath motor pod
        mx, my, mz = p_tip
        mot_col = DC.add_mating_collar_gasket(
            name=f"Q42_Motor_Collar_{tag}",
            center=(mx * MM_TO_M, my * MM_TO_M, (mz - 10.5) * MM_TO_M),
            axis="Z",
            radius_mm=18.0,
            flange_width_mm=5.2,
            collar_height_mm=5.5,
            gasket_mm=1.1,
            bolts=4,
            unit_scale="meters",
            collection=col,
        )
        for hw in mot_col["objects"]:
            if "Gasket" not in hw.name:
                PSM.apply_smart_material(hw, "brushed_titanium", wear=0.48, grime=0.35, name=f"Q42_MotColTi_{tag}")
            parts.append(hw)

        # Stepped Brushless Motor Bell with chamfered heatsink ribs
        mot_prof = [
            (18.0, mz - 3.5),
            (20.5, mz - 2.0),
            (20.5, mz + 3.0),
            (22.2, mz + 4.4),
            (22.2, mz + 8.6),
            (20.5, mz + 10.0),
            (20.5, mz + 14.5),
            (22.2, mz + 15.8),
            (22.2, mz + 19.6),
            (20.0, mz + 21.8),
            (15.0, mz + 23.0),
        ]
        motor = _make_lathe(f"Q42_Motor_Pod_{tag}", mot_prof, n_seg=24, axis="Z", center_mm=(mx, my, 0.0), collection=col)
        PSM.apply_smart_material(motor, "anodized_gunmetal", wear=0.52, grime=0.36, name=f"Q42_MotGun_{tag}")
        parts.append(motor)

        # Brass/Amber Propeller Spinner Hub Cap seated atop motor bell
        spin_prof = [
            (10.0, mz + 23.6),
            (11.6, mz + 25.0),
            (11.6, mz + 30.0),
            (8.6, mz + 35.0),
            (4.8, mz + 36.8),
        ]
        spinner = _make_lathe(f"Q42_Prop_Spinner_{tag}", spin_prof, n_seg=16, axis="Z", center_mm=(mx, my, 0.0), collection=col)
        PSM.apply_smart_material(spinner, amber_preset if tag.startswith("F") else "hammered_brass", wear=0.45, grime=0.25, name=f"Q42_Spin_{tag}")
        parts.append(spinner)

        # Twisted Twin-Blade Airfoil Propeller seated around spinner waist
        prop = _make_propeller_pair(
            f"Q42_Propeller_{tag}",
            hub_mm=(mx, my, mz + 27.6),
            blade_radius_mm=86.0,
            twist_deg=14.0,
            yaw_deg=prop_yaw,
            collection=col,
        )
        PSM.apply_smart_material(prop, "tactical_polymer", wear=0.42, grime=0.28, name=f"Q42_PropCarbon_{tag}")
        parts.append(prop)

    # 6. Front Stabilized Multi-Element Gimbal Optic (mount collar + yoke + stepped barrel + knurl ring + optical glass!)
    gim_col = DC.add_mating_collar_gasket(
        name="Q42_Gimbal_Mount_Collar",
        center=(0.0, -0.088, 0.085),
        axis="-Y",
        radius_mm=16.0,
        flange_width_mm=5.0,
        collar_height_mm=5.0,
        gasket_mm=1.1,
        bolts=4,
        unit_scale="meters",
        collection=col,
    )
    for hw in gim_col["objects"]:
        if "Gasket" not in hw.name:
            PSM.apply_smart_material(hw, "brushed_titanium", wear=0.45, grime=0.35, name="Q42_GimbalColTi")
        parts.append(hw)

    # Stepped Gimbal Optic Barrel seated ahead of gimbal mount collar
    bar_prof = [
        (20.0, 95.0),
        (23.5, 97.0),
        (23.5, 114.0),
        (25.2, 115.8),
        (25.2, 126.0),
        (23.5, 128.0),
        (23.5, 138.0),
        (21.2, 140.5),
        (17.5, 140.5),
    ]
    barrel = _make_lathe("Q42_Gimbal_Barrel", bar_prof, n_seg=24, axis="-Y", center_mm=(0.0, 0.0, 85.0), collection=col)
    PSM.apply_smart_material(barrel, "anodized_gunmetal", wear=0.50, grime=0.36, name="Q42_GimbalBarrelMat")
    parts.append(barrel)

    # 100%-Quad 45-deg Diamond-Knurl Focus Collar Ring wrapped cleanly around the optic barrel!
    knurl = DC.add_machined_knurl_band(
        name="Q42_Optic_Knurl_Ring",
        radius_mm=26.2,
        length_mm=12.0,
        pitch_mm=2.6,
        depth_mm=0.55,
        unit_scale="meters",
        collection=col,
    )
    knurl.rotation_euler = (math.radians(90.0), 0.0, 0.0)
    knurl.location = (0.0, -0.121, 0.085)
    # Bake transform into mesh vertices so world-space audits read exact coordinates
    bpy.context.view_layer.update()
    bm_k = bmesh.new()
    bm_k.from_mesh(knurl.data)
    bmesh.ops.transform(bm_k, matrix=knurl.matrix_world, verts=bm_k.verts[:])
    bm_k.to_mesh(knurl.data)
    bm_k.free()
    knurl.location = (0.0, 0.0, 0.0)
    knurl.rotation_euler = (0.0, 0.0, 0.0)
    MQ.enforce_sharp_seams(knurl, sharp_deg=24.0, weighted_normal=True)
    PSM.apply_smart_material(knurl, "brushed_titanium", wear=0.55, grime=0.30, name="Q42_KnurlTi")
    parts.append(knurl)

    # Front Multi-Element Coated Optical Lens Glass seated cleanly at front of barrel!
    lens = _make_lathe(
        "Q42_Optic_Glass",
        [(16.2, 141.2), (18.2, 142.2), (18.2, 144.2), (15.0, 146.0), (10.0, 146.8)],
        n_seg=24,
        axis="-Y",
        center_mm=(0.0, 0.0, 85.0),
        collection=col,
    )
    PSM.apply_smart_material(lens, "optical_glass", wear=0.14, grime=0.12, name="Q42_CoatedGlass")
    parts.append(lens)

    # 7. Twin Angled Carbon Landing Skids + Diagonal Struts + Rubber Foot Caps (exact X symmetry!)
    for side_tag, sx_sign in (("R", 1.0), ("L", -1.0)):
        # Upper chassis skid mount bracket
        brk = _make_beveled_box(
            f"Q42_Skid_Bracket_{side_tag}",
            size_mm=(16.0, 84.0, 10.0),
            center_mm=(sx_sign * 46.0, 2.0, 64.5),
            bevel_mm=1.2,
            segs=2,
            collection=col,
        )
        PSM.apply_smart_material(brk, "brushed_titanium", wear=0.45, grime=0.35, name=f"Q42_SkidBrkTi_{side_tag}")
        parts.append(brk)

        # Front & rear diagonal skid struts seated between bracket and skid rail
        for leg_tag, y_off in (("F", -30.0), ("R", 34.0)):
            strut = _make_swept_arm(
                f"Q42_Skid_Strut_{side_tag}_{leg_tag}",
                (sx_sign * 49.0, y_off, 58.8),
                (sx_sign * 82.0, y_off, 17.5),
                width_mm=10.0,
                height_mm=10.0,
                bevel_mm=1.4,
                collection=col,
            )
            PSM.apply_smart_material(strut, "tactical_polymer", wear=0.36, grime=0.34, name=f"Q42_StrutMat_{side_tag}_{leg_tag}")
            parts.append(strut)

        # Horizontal landing skid rail (seated cleanly at Z = 9.0 mm -> rests right on floor Z=0!)
        skid = _make_swept_arm(
            f"Q42_Landing_Skid_{side_tag}",
            (sx_sign * 82.0, -96.0, 8.5),
            (sx_sign * 82.0, 98.0, 8.5),
            width_mm=14.0,
            height_mm=15.0,
            bevel_mm=2.2,
            collection=col,
        )
        PSM.apply_smart_material(skid, "tactical_polymer", wear=0.52, grime=0.48, name=f"Q42_SkidRubber_{side_tag}")
        parts.append(skid)

    bpy.context.view_layer.update()

    # Final 100% sharp/seam sync check on every object
    for o in parts:
        MQ.enforce_sharp_seams(o, sharp_deg=30.0, weighted_normal=True)

    # Full topo_audit + craft_audit
    total_tris = 0
    total_ngons = 0
    total_slivers = 0
    min_sync = 1.0
    quad_rates = []
    for o in parts:
        aud = TA.audit_object(o, profile="hardsurface", sharp_deg=30.0)
        total_tris += int(aud["counts"]["tris"])
        total_ngons += int(aud["arity"]["ngons"])
        total_slivers += int(aud["slivers"]["count"])
        min_sync = min(min_sync, float(aud["sharp_seam"]["sync_rate"]))
        quad_rates.append(float(aud["arity"]["quad_rate"]))

    topo_summary = {
        "pass": (total_ngons == 0 and (total_slivers / max(total_tris, 1)) < 0.005 and min_sync >= 0.999),
        "part_count": len(parts),
        "total_tris": total_tris,
        "total_ngons": total_ngons,
        "total_slivers": total_slivers,
        "sliver_share": round(total_slivers / max(total_tris, 1), 6),
        "mean_quad_rate": round(float(np.mean(quad_rates)) if quad_rates else 0.0, 4),
        "min_sharp_seam_sync": round(min_sync, 6),
    }
    craft_res = CA.audit_asset_craft(parts, unit_scale="meters", profile="hardsurface")

    # Configure AgX HDRI Studio Lookdev Rig
    lo, hi = MQ._scene_bounds(parts)
    ext = hi - lo
    rig_info = LD.setup_studio_hdri_rig(
        bpy.context.scene,
        preset="dark_showcase",
        floor_z=float(lo.z),
        target_radius=max(0.18, float(ext.length) * 0.5),
        turntable_floor=True,
    )

    blend_path = None
    if out_dir:
        os.makedirs(out_dir, exist_ok=True)
        blend_path = os.path.join(out_dir, "flow1_survey_quadcopter.blend")
        bpy.ops.wm.save_as_mainfile(filepath=blend_path)

    return {
        "asset": "PX-Q42 Industrial Field Survey Quad-Copter",
        "flow": "Flow 1",
        "objects": parts,
        "flow1_stage": flow1_info,
        "topo_audit": topo_summary,
        "craft_audit": craft_res,
        "lookdev": {"preset": rig_info["preset"], "view_transform": rig_info["view_transform"], "hdri_source": rig_info["hdri_source"]},
        "blend_path": blend_path,
    }


if __name__ == "__main__":
    out_d = sys.argv[sys.argv.index("--") + 1] if "--" in sys.argv and len(sys.argv) > sys.argv.index("--") + 1 else None
    res = build_survey_quadcopter(out_dir=out_d, run_maquette_stage=True, render_ortho=False)
    print(
        "GAUNTLET_FLOW1 "
        + json.dumps(
            {
                "asset": res["asset"],
                "flow1_stage": res["flow1_stage"],
                "topo_audit": res["topo_audit"],
                "craft_score": res["craft_audit"]["craft_score"],
                "grade": res["craft_audit"]["grade"],
                "pillars": {k: v["score"] for k, v in res["craft_audit"]["pillars"].items()},
                "tells": res["craft_audit"]["anti_ai_tells"],
            }
        )
    )
