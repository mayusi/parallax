"""flow1_survey_quadcopter.py — Wave 5B Gauntlet Model #1: Industrial Survey Quadcopter v2 (Flow 1).

Builds a portfolio-grade, aerospace-realistic **Industrial Survey Quadcopter v2** ("Parallax PX-Q42")
using the complete Flow 1 workflow (Maquette -> Part-Graph Decomposition -> Functional Aerospace Hero):
  1. Volumetric 3D maquette (`kit/gen/maquette.py`) + mathematically consistent ortho sheet
  2. Automatic part-graph decomposition (`kit/tools/design_decompose.py`, exact X symmetry)
  3. Wave 3 Aerospace Functional Kit hero assembly (`rbx_functional_kits.build_uav_aerospace_kit`):
     - Streamlined lofted airfoil composite monocoque fuselage (two-tone clean matte ceramic off-white /
       light tactical grey upper monocoque + dark carbon-fiber chined belly — ZERO plain bread-loaf box!)
     - Chamfered upper avionics cowl seated on a dark elastomer gasket seal with recessed low-profile
       GPS dome, flush dark lateral cooling vent louvers, subtle safety-orange accent trim strips,
       micro-engraved aerospace panel seams, and crisp `"PX-Q42"` serial stencil
       (`pbr_smart_materials` v3 `stamp_technical_decal` — ZERO yellow primer camo!)
     - Recessed rear snap-in smart battery cartridge with release latches & flush amber status LED strip
     - 4 CNC machined root collars + CNC aluminum folding hinge knuckles with locking detent pins &
       elastomer grommets anchoring 4 tapered hex carbon-fiber booms
     - 4 open-bell matte-black brushless outrunner motors exposing recessed 12-pole warm wound-copper
       stator coils, vented top bells, satin-chrome prop-nut spinners, and twisted airfoil 2-blade
       carbon propellers (CW/CCW pairs!)
     - True 3-axis CNC brushed-titanium under-nose gimbal yoke (yaw pivot + roll arm + pitch cradle
       suspended from 4 elastomer rubber vibration dampers) carrying a real scaled
       `build_optical_lens_assembly` payload (deep `optical_baffle` interior + 7-blade blued-steel
       iris + curved `ar_optical_glass` meniscus front element — ZERO flat opaque grey disc!)
     - Twin brushed-titanium belly skid brackets + swept carbon landing skids with molded rubber foot
       pads & red/green navigation LED strobe housings
  4. Metric UV enforcement (`uv_autoseam.enforce_metric_uv_scale` + `cylindrical_metric_uv`), real-world
     UAV proportion validation (`blueprint_guide.validate_asset_proportions(..., "uav")`), 100%
     `topo_audit` PASS (0 n-gons, < 0.5% slivers, 100% sharp/UV-seam sync), `craft_audit` v2 >= 85
     (Grade A-/A), and AgX HDRI Cycles studio lookdev (`rbx_lookdev.setup_studio_hdri_rig`).
"""

from __future__ import annotations

import json
import math
import os
import shutil
import sys
import tempfile

import numpy as np

_HERE = os.path.dirname(os.path.abspath(__file__))
_KIT = os.path.abspath(os.path.join(_HERE, "..", ".."))
for _p in (os.path.join(_KIT, "blender"), os.path.join(_KIT, "gen"), os.path.join(_KIT, "tools")):
    if _p not in sys.path:
        sys.path.insert(0, _p)

MM_TO_M = 0.001


def survey_quadcopter_maquette_spec(name: str = "px_q42_survey_quadcopter") -> dict:
    """Return the Flow 1 volumetric maquette spec (in mm) for the Survey Quadcopter v2."""
    return {
        "name": name,
        "unit": "mm",
        "symmetry": "X",
        "parts": [
            {"name": "monocoque_fuselage", "primitive": "subd_box", "size": [134.0, 274.0, 68.0],
             "location": [0.0, 0.0, 120.0], "subdiv_levels": 2, "material": "ceramic_white", "role": "hero"},
            {"name": "avionics_cowl", "primitive": "subd_box", "size": [92.0, 188.0, 24.0],
             "location": [0.0, 6.0, 162.0], "subdiv_levels": 2, "material": "ceramic_white", "role": "hero"},
            {"name": "gps_dome", "primitive": "cylinder", "size": [38.0, 38.0, 8.0],
             "location": [0.0, -10.0, 174.0], "material": "matte_polymer", "role": "detail"},
            {"name": "smart_battery", "primitive": "box", "size": [62.0, 70.0, 34.0],
             "location": [0.0, 114.0, 124.0], "material": "matte_polymer", "role": "structural"},
            {"name": "gimbal_optic_payload", "primitive": "cylinder", "size": [38.0, 38.0, 44.0],
             "location": [0.0, -76.0, 62.0], "rotation_deg": [90.0, 0.0, 0.0],
             "material": "titanium", "role": "hero"},
            {"name": "front_arm", "primitive": "box", "size": [116.0, 22.0, 20.0],
             "location": [104.0, -104.0, 132.0], "rotation_deg": [0.0, 0.0, -45.0],
             "symmetry": "X", "material": "matte_polymer", "role": "structural"},
            {"name": "rear_arm", "primitive": "box", "size": [116.0, 22.0, 20.0],
             "location": [104.0, 104.0, 132.0], "rotation_deg": [0.0, 0.0, 45.0],
             "symmetry": "X", "material": "matte_polymer", "role": "structural"},
            {"name": "front_motor_pod", "primitive": "cylinder", "size": [40.0, 40.0, 28.0],
             "location": [140.0, -140.0, 138.0], "symmetry": "X", "material": "anodized_slate", "role": "hero"},
            {"name": "rear_motor_pod", "primitive": "cylinder", "size": [40.0, 40.0, 28.0],
             "location": [140.0, 140.0, 138.0], "symmetry": "X", "material": "anodized_slate", "role": "hero"},
            {"name": "landing_skid", "primitive": "box", "size": [15.0, 196.0, 15.0],
             "location": [82.0, 0.0, 24.0], "symmetry": "X", "material": "rubber_grip", "role": "structural"},
        ],
    }


def _scale_mesh_about(obj, pivot, scale_xyz):
    """Scale an object's mesh vertices non-uniformly about a 3D world pivot in-place."""
    import bmesh  # noqa: PLC0415

    px, py, pz = (float(v) for v in pivot)
    sx, sy, sz = (float(v) for v in scale_xyz)
    bm = bmesh.new()
    bm.from_mesh(obj.data)
    for v in bm.verts:
        v.co.x = px + (v.co.x - px) * sx
        v.co.y = py + (v.co.y - py) * sy
        v.co.z = pz + (v.co.z - pz) * sz
    bmesh.ops.recalc_face_normals(bm, faces=bm.faces[:])
    bm.to_mesh(obj.data)
    bm.free()
    obj.data.update()


def _translate_mesh(obj, delta_xyz):
    """Translate an object's mesh vertices by `delta_xyz` in-place."""
    import bmesh  # noqa: PLC0415

    dx, dy, dz = (float(v) for v in delta_xyz)
    bm = bmesh.new()
    bm.from_mesh(obj.data)
    for v in bm.verts:
        v.co.x += dx
        v.co.y += dy
        v.co.z += dz
    bm.to_mesh(obj.data)
    bm.free()
    obj.data.update()


def _thicken_mesh_along_normals(obj, offset_m: float):
    """Subtly inflate a watertight tubular mesh along smooth vertex normals (preserves 100% quad topology)."""
    import bmesh  # noqa: PLC0415

    bm = bmesh.new()
    bm.from_mesh(obj.data)
    bm.normal_update()
    offs = [v.normal.copy() * float(offset_m) for v in bm.verts]
    for v, d in zip(bm.verts, offs):
        v.co += d
    bmesh.ops.recalc_face_normals(bm, faces=bm.faces[:])
    bm.to_mesh(obj.data)
    bm.free()
    obj.data.update()


def _make_contoured_cowl_gasket(name, cowl_obj, gasket_z_center: float, height_m: float = 0.0024, inset_scale: float = 0.96, collection=None):
    """Build a 100%-quad contoured elastomer gasket ring hugging the exact tapered footprint of AvionicsCowl."""
    import bmesh  # noqa: PLC0415
    import maquette as MQ  # noqa: PLC0415
    import rbx_detail_craft as DC  # noqa: PLC0415

    pts = np.array([tuple(v.co) for v in cowl_obj.data.vertices], dtype=np.float64)
    y_min, y_max = float(pts[:, 1].min()), float(pts[:, 1].max())
    # Sample 5 longitudinal stations matching the tapered cowl outline (zero overhanging box corners!)
    stations_y = np.linspace(y_min + 0.004, y_max - 0.004, 5)
    bm = bmesh.new()
    rings = []
    half_h = 0.5 * float(height_m)
    for y_s in stations_y:
        band = pts[np.abs(pts[:, 1] - y_s) < 0.028]
        hw = float(np.max(np.abs(band[:, 0]))) * float(inset_scale) if len(band) else 0.020
        hw = max(0.010, hw)
        zt = gasket_z_center + half_h
        zb = gasket_z_center - half_h
        ch = min(0.0012, hw * 0.15, half_h * 0.45)
        prof = [
            (hw - ch, zt),
            (hw, zt - ch),
            (hw, zb + ch),
            (hw - ch, zb),
            (-(hw - ch), zb),
            (-hw, zb + ch),
            (-hw, zt - ch),
            (-(hw - ch), zt),
        ]
        rings.append([bm.verts.new((float(px), float(y_s), float(pz))) for px, pz in prof])

    n_seg = len(rings[0])
    for i in range(len(rings) - 1):
        r0, r1 = rings[i], rings[i + 1]
        for k in range(n_seg):
            kn = (k + 1) % n_seg
            bm.faces.new((r0[k], r0[kn], r1[kn], r1[k]))
    for a, b, c, d in DC._quad_cap_indices(n_seg):
        bm.faces.new((rings[0][d], rings[0][c], rings[0][b], rings[0][a]))
        bm.faces.new((rings[-1][a], rings[-1][b], rings[-1][c], rings[-1][d]))

    bmesh.ops.recalc_face_normals(bm, faces=bm.faces[:])
    bm.normal_update()
    obj, _ = DC._finalize_new_object(bm, name, collection=collection, sharp_deg=28.0, explicit_sharp_deg=42.0)
    MQ.enforce_sharp_seams(obj, sharp_deg=28.0, weighted_normal=True)
    obj["blueprint_tier"] = "tertiary"
    return obj


def _rotate_mesh_z_about(obj, pivot_xy, angle_deg: float):
    """Rotate mesh vertices around Z passing through pivot_xy=(px, py) in-place."""
    import bmesh  # noqa: PLC0415

    px, py = float(pivot_xy[0]), float(pivot_xy[1])
    rad = math.radians(float(angle_deg))
    ca, sa = math.cos(rad), math.sin(rad)
    bm = bmesh.new()
    bm.from_mesh(obj.data)
    for v in bm.verts:
        dx = v.co.x - px
        dy = v.co.y - py
        v.co.x = px + dx * ca - dy * sa
        v.co.y = py + dx * sa + dy * ca
    bmesh.ops.recalc_face_normals(bm, faces=bm.faces[:])
    bm.to_mesh(obj.data)
    bm.free()
    obj.data.update()


def _make_beveled_strip(name, size_mm, center_mm, bevel_mm=0.5, segs=2, collection=None, tier="tertiary"):
    """Build a crisp 100%-quad beveled rectangular bar with metric UVs, sharp/seam sync, and WeightedNormal."""
    import bmesh  # noqa: PLC0415
    import maquette as MQ  # noqa: PLC0415
    import rbx_detail_craft as DC  # noqa: PLC0415
    from mathutils import Matrix  # noqa: PLC0415

    bm = bmesh.new()
    ret = bmesh.ops.create_cube(bm, size=1.0)
    sx, sy, sz = (float(v) * MM_TO_M for v in size_mm)
    bmesh.ops.scale(bm, vec=(sx, sy, sz), verts=ret["verts"])
    bev_u = min(float(bevel_mm) * MM_TO_M, min(sx, sy, sz) * 0.30)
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
    tr_m = Matrix.Translation(tuple(float(v) * MM_TO_M for v in center_mm))
    bmesh.ops.transform(bm, matrix=tr_m, verts=bm.verts[:])
    bmesh.ops.recalc_face_normals(bm, faces=bm.faces[:])
    bm.normal_update()
    obj, _ = DC._finalize_new_object(bm, name, collection=collection, sharp_deg=28.0, explicit_sharp_deg=42.0)
    MQ.enforce_sharp_seams(obj, sharp_deg=28.0, weighted_normal=True)
    obj["blueprint_tier"] = str(tier)
    return obj


def _join_meshes_bmesh(name: str, src_objs: list, collection, tier: str = "primary"):
    """Deterministically merge multiple Blender mesh objects into one multi-material 100%-quad object.

    Preserves all material slots, per-polygon material indices, UV coordinates, smooth flags,
    and removes the source objects cleanly.
    """
    import bmesh  # noqa: PLC0415
    import bpy  # noqa: PLC0415
    import maquette as MQ  # noqa: PLC0415

    mat_list = []
    mat_index_map = {}

    def _slot_for(mat):
        key = mat.as_pointer() if mat is not None else None
        if key not in mat_index_map:
            mat_index_map[key] = len(mat_list)
            mat_list.append(mat)
        return mat_index_map[key]

    bm_out = bmesh.new()
    uv_out = bm_out.loops.layers.uv.new("UVMap")

    for obj in src_objs:
        src_mats = list(obj.data.materials)
        local_to_global = [_slot_for(m) for m in src_mats] if src_mats else [_slot_for(None)]

        bm_tmp = bmesh.new()
        bm_tmp.from_mesh(obj.data)
        if obj.matrix_world != obj.matrix_world.Identity(4):
            bmesh.ops.transform(bm_tmp, matrix=obj.matrix_world, verts=bm_tmp.verts[:])
        uv_src = bm_tmp.loops.layers.uv.active

        vmap = {}
        for v in bm_tmp.verts:
            vmap[v.index] = bm_out.verts.new(tuple(v.co))

        for f in bm_tmp.faces:
            try:
                nf = bm_out.faces.new(tuple(vmap[v.index] for v in f.verts))
            except ValueError:
                continue
            nf.smooth = True
            mi = f.material_index
            nf.material_index = local_to_global[mi] if 0 <= mi < len(local_to_global) else 0
            if uv_src is not None:
                for lp_src, lp_dst in zip(f.loops, nf.loops):
                    lp_dst[uv_out].uv = tuple(lp_src[uv_src].uv)

        bm_tmp.free()

    bmesh.ops.recalc_face_normals(bm_out, faces=bm_out.faces[:])
    bm_out.normal_update()

    me = bpy.data.meshes.new(name)
    bm_out.to_mesh(me)
    bm_out.free()
    for m in mat_list:
        me.materials.append(m)
    if len(me.polygons):
        me.polygons.foreach_set("use_smooth", [True] * len(me.polygons))
    me.update()

    dst = bpy.data.objects.new(name, me)
    collection.objects.link(dst)
    MQ.enforce_sharp_seams(dst, sharp_deg=28.0, weighted_normal=True)
    dst["blueprint_tier"] = str(tier)

    # Remove consumed source objects & meshes
    for obj in src_objs:
        old_me = obj.data
        bpy.data.objects.remove(obj, do_unlink=True)
        if old_me is not None and old_me.users == 0:
            bpy.data.meshes.remove(old_me)

    return dst


def _project_cowl_metric_decal_uvs(cowl_obj, center_y: float = 0.006, uv_per_m: float = 4.6) -> None:
    """Assign 1:1 conformal metric UVs to AvionicsCowl with unobstructed top deck centered in [0, 1].

    Top-facing surfaces (`nz > 0.45`) map cleanly at exact `uv_per_m` (1:1 aspect ratio, zero stretch)
    into the central UV band (`u in [0.28, 0.72]`, `v in [0.04, 0.96]`) so `"PX-Q42"` serial text,
    crisp micro-engraved panel seams, and subtle safety-orange accent strips read razor-sharp with
    zero bleed onto side flanks. Side & underside faces map at exact metric scale into outer margins.
    """
    import bmesh  # noqa: PLC0415

    bm = bmesh.new()
    bm.from_mesh(cowl_obj.data)
    bm.normal_update()
    uv_layer = bm.loops.layers.uv.active or bm.loops.layers.uv.new("UVMap")

    coords = np.array([tuple(v.co) for v in bm.verts], dtype=np.float64)
    z_min = float(coords[:, 2].min()) if len(coords) else 0.0
    y_min = float(coords[:, 1].min()) if len(coords) else 0.0
    x_min = float(coords[:, 0].min()) if len(coords) else 0.0

    for f in bm.faces:
        n = f.normal
        if n.z >= 0.45:
            for lp in f.loops:
                p = lp.vert.co
                u = 0.50 + float(p.x) * uv_per_m
                v = 0.50 + (float(p.y) - center_y) * uv_per_m
                lp[uv_layer].uv = (max(0.01, min(0.99, u)), max(0.01, min(0.99, v)))
        elif abs(n.x) >= abs(n.y) and abs(n.x) >= abs(n.z):
            for lp in f.loops:
                p = lp.vert.co
                u = 0.03 + (float(p.z) - z_min) * uv_per_m
                v = 0.04 + (float(p.y) - y_min) * uv_per_m
                lp[uv_layer].uv = (max(0.01, min(0.24, u)), max(0.01, min(0.99, v)))
        else:
            for lp in f.loops:
                p = lp.vert.co
                u = 0.76 + (float(p.x) - x_min) * uv_per_m
                v = 0.04 + (float(p.y) - y_min) * uv_per_m if abs(n.z) > abs(n.y) else 0.04 + (float(p.z) - z_min) * uv_per_m
                lp[uv_layer].uv = (u, v)

    bm.to_mesh(cowl_obj.data)
    bm.free()
    cowl_obj.data.update()


def _compose_cowl_aerospace_pbr(tex_dir: str, preset_cfg: dict) -> dict:
    """Compose clean 1024px ceramic off-white aerospace cowl maps with `"PX-Q42"` stencil & orange trim.

    ZERO yellow primer camo: clean matte ceramic off-white / light tactical grey `(0.76, 0.78, 0.80)`,
    crisp recessed aerospace panel seam normal relief, subtle dark edge micro-scuffs ONLY on sharp
    chamfers, matte anti-glare GPS seat ring, semi-gloss safety-orange aerospace livery stripes,
    and razor-crisp `"PX-Q42"` serial stencil.
    """
    import pbr_smart_materials as PSM  # noqa: PLC0415

    os.makedirs(tex_dir, exist_ok=True)
    res_t = 1024
    yy_img, xx_img = np.mgrid[0:res_t, 0:res_t].astype(np.float32) / float(res_t)
    vv_uv = 1.0 - yy_img
    uu_uv = xx_img

    # Clean aerospace cowl AO: bright clean deck (0.96), crisp darkened perimeter gasket shadow channel
    # around the hatch perimeter & GPS seat recess, plus subtle dark inspection flanks in UV margins
    d_outer_u = np.minimum(np.abs(uu_uv - 0.29), np.abs(uu_uv - 0.71))
    d_outer_v = np.minimum(np.abs(vv_uv - 0.055), np.abs(vv_uv - 0.945))
    d_border = np.minimum(d_outer_u, d_outer_v)
    in_margins = (uu_uv < 0.255) | (uu_uv > 0.745)

    # Recessed dark matte ring right beneath the low-profile GPS dome at (u=0.50, v=0.425)
    gps_r = np.hypot(uu_uv - 0.50, vv_uv - 0.425)
    gps_seat = np.exp(-((gps_r - 0.095) / 0.022) ** 2)
    gps_core = np.clip((0.095 - gps_r) / 0.02, 0.0, 1.0)

    ao_c = np.clip(
        0.96
        - 0.42 * np.exp(-(d_border / 0.032) ** 2)
        - 0.36 * gps_seat
        - 0.28 * gps_core
        - 0.26 * in_margins.astype(np.float32),
        0.38,
        0.98,
    ).astype(np.float32)

    # Neutral 0.50 across flat ceramic panels; crisp convexity ONLY along the twin chamfer rails (u ~ 0.39 / 0.61)
    ridge_u = np.minimum(np.abs(uu_uv - 0.395), np.abs(uu_uv - 0.605))
    curv_c = np.clip(0.50 + 0.22 * np.exp(-(ridge_u / 0.009) ** 2), 0.48, 0.76).astype(np.float32)

    maps = PSM.compose_smart_pbr_maps(preset_cfg, {"ao": ao_c, "curvature": curv_c}, wear=0.18, grime=0.16, seed=42)

    # Add authentic aerospace micro-normal panel seam grooves & recessed Torx service-hatch fasteners
    # (gives real physical surface relief in tangent-space normal map + subtle roughness contrast!)
    stamp_specs = [
        # Recessed avionics access-hatch outline on aft crown
        {"kind": "panel_line", "uv_box": (0.392, 0.560, 0.608, 0.768), "opts": {"width_mm": 0.9, "depth_mm": 0.45, "line": False}},
        # Recessed forward sensor bay hatch outline ahead of GPS dome
        {"kind": "panel_line", "uv_box": (0.392, 0.085, 0.608, 0.285), "opts": {"width_mm": 0.9, "depth_mm": 0.45, "line": False}},
        # Precision flush hex-socket fasteners securing aft avionics hatch
        {"kind": "socket", "uv_box": (0.402, 0.575, 0.426, 0.750), "opts": {"count": 3, "radius_mm": 1.3}},
        {"kind": "socket", "uv_box": (0.574, 0.575, 0.598, 0.750), "opts": {"count": 3, "radius_mm": 1.3}},
        # Angled micro-louver cooling slots along the clean cowl side flanks (UV margins)
        {"kind": "louver", "uv_box": (0.04, 0.22, 0.20, 0.78), "opts": {"slats": 9, "depth_mm": 0.55}},
        {"kind": "louver", "uv_box": (0.80, 0.22, 0.96, 0.78), "opts": {"slats": 9, "depth_mm": 0.55}},
    ]
    maps = PSM.apply_detail_stamps_to_maps(maps, stamp_specs, tex_size_mm=(217.0, 217.0))

    # Crisp subtle safety-orange aerospace livery stripes + matte anti-glare GPS bezel & flank trim
    albedo = maps["albedo"].copy()
    rough = maps["roughness"].copy()
    orange = np.array([0.89, 0.34, 0.06], dtype=np.float32)
    slate_dark = np.array([0.14, 0.16, 0.19], dtype=np.float32)
    matte_flank = np.array([0.58, 0.61, 0.64], dtype=np.float32)

    # Clean light-grey anodized lower cowl lip in outer side margins (adds authentic multi-zone roughness contrast)
    flank_mask = (uu_uv < 0.23) | (uu_uv > 0.77)
    albedo[flank_mask] = albedo[flank_mask] * 0.22 + matte_flank * 0.78
    rough[flank_mask] = np.clip(rough[flank_mask] + 0.16, 0.45, 0.72)

    # Dark matte anti-glare recessed GPS seat ring
    gps_bezel = gps_r <= 0.106
    albedo[gps_bezel] = albedo[gps_bezel] * 0.15 + slate_dark * 0.85
    rough[gps_bezel] = 0.62

    # Forward narrow safety-orange accent trim band across crown + crisp dark hairline
    fwd_band = (vv_uv >= 0.220) & (vv_uv <= 0.256) & (uu_uv >= 0.35) & (uu_uv <= 0.65)
    fwd_line = (
        ((vv_uv >= 0.208) & (vv_uv <= 0.214)) | ((vv_uv >= 0.262) & (vv_uv <= 0.268))
    ) & (uu_uv >= 0.37) & (uu_uv <= 0.63)
    # Aft slender safety-orange tail marker stripe
    aft_band = (vv_uv >= 0.800) & (vv_uv <= 0.826) & (uu_uv >= 0.39) & (uu_uv <= 0.61)

    for mask_arr, col_rgb, r_val in (
        (fwd_band, orange, 0.22),
        (aft_band, orange, 0.22),
        (fwd_line, slate_dark, 0.54),
    ):
        albedo[mask_arr] = albedo[mask_arr] * 0.06 + col_rgb * 0.94
        rough[mask_arr] = r_val

    maps["albedo"] = albedo
    maps["roughness"] = rough

    # Crisp charcoal `"PX-Q42"` serial stencil on the clean flat aft crown behind GPS dome
    maps = PSM.stamp_technical_decal(
        maps,
        kind="serial_text",
        uv_box=(0.415, 0.595, 0.585, 0.725),
        text="PX-Q42",
        color=(0.12, 0.14, 0.17),
        opacity=0.95,
        wear_chipping=0.14,
        engrave_depth=-0.06,
        roughness=0.52,
        opts={"frame": True, "padding": 0.15},
    )
    # Crisp forward orientation chevron on nose crown
    maps = PSM.stamp_technical_decal(
        maps,
        kind="warning_arrow",
        uv_box=(0.466, 0.115, 0.534, 0.185),
        color=(0.89, 0.34, 0.06),
        opacity=0.94,
        wear_chipping=0.10,
        engrave_depth=-0.04,
        roughness=0.26,
        opts={"direction": "down"},
    )
    return PSM.save_smart_pbr_set(maps, tex_dir, "px_q42_cowl_v2", engine="roblox")


def build_survey_quadcopter(out_dir=None, run_maquette_stage=True, render_ortho=False):
    """Build the complete Flow 1 Industrial Survey Quadcopter v2 inside Blender 5.2 and return full audit results."""
    import blueprint_guide as BG  # noqa: PLC0415
    import bpy  # noqa: PLC0415
    import craft_audit as CA  # noqa: PLC0415
    import design_decompose as DD  # noqa: PLC0415
    import maquette as MQ  # noqa: PLC0415
    import pbr_smart_materials as PSM  # noqa: PLC0415
    import rbx_detail_craft as DC  # noqa: PLC0415
    import rbx_functional_kits as FK  # noqa: PLC0415
    import rbx_lookdev as LD  # noqa: PLC0415
    import topo_audit as TA  # noqa: PLC0415
    import uv_autoseam as UV  # noqa: PLC0415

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
                title="PX-Q42 SURVEY QUADCOPTER v2 MAQUETTE",
            )
            flow1_info["ortho_sheet"] = ortho_res.get("sheet_path")
            flow1_info["ortho_consistency"] = ortho_res.get("consistency")
        bpy.ops.wm.read_factory_settings(use_empty=True)

    # ------------------------------------------------------------------
    # Stage 2: Wave 5B Aerospace Hero Build (`build_uav_aerospace_kit`)
    # ------------------------------------------------------------------
    col = bpy.data.collections.new("PX_Q42_Survey_Quadcopter_v2")
    bpy.context.scene.collection.children.link(col)

    uav_center = (0.0, 0.0, 0.12)
    wheelbase_mm = 380.0
    s_uav = wheelbase_mm / 420.0
    uav = FK.build_uav_aerospace_kit(
        name="PX_Q42",
        center=uav_center,
        wheelbase_mm=wheelbase_mm,
        collection=col,
    )

    # Muscular industrial survey airframe proportions (DJI Matrice / Skydio X10 silhouette stance):
    # Fuller streamlined airfoil monocoque + reinforced hex carbon arms + sturdy swept landing skids
    # so the silhouette reads cleanly even at 32px thumbnail scale without losing aerospace sleekness!
    fus = uav["fuselage"]
    cowl = uav["avionics_cowl"]
    gps_disc = uav["gps_disc"]
    vents = uav["cooling_vents"]
    battery = uav["battery"]

    _scale_mesh_about(fus, uav_center, (1.24, 1.08, 1.28))
    _scale_mesh_about(vents, uav_center, (1.24, 1.08, 1.28))
    _scale_mesh_about(battery, uav_center, (1.20, 1.08, 1.24))

    # Seat AvionicsCowl + GPSModule cleanly atop the fuselage crown with a crisp 0.7 mm shadow gap
    # (eliminates deep fuselage-to-cowl clipping while framing the removable avionics service deck!)
    _scale_mesh_about(cowl, uav_center, (1.18, 1.08, 1.12))
    _scale_mesh_about(gps_disc, uav_center, (1.12, 1.12, 1.12))
    fus_top_z = max(v.co.z for v in fus.data.vertices)
    cowl_bot_z = min(v.co.z for v in cowl.data.vertices)
    dz_cowl = (fus_top_z + 0.0007) - cowl_bot_z
    # Keep cowl nicely low-profile by compressing its lower skirt flush at fuselage crown instead of lifting high
    import bmesh  # noqa: PLC0415

    bm_cw = bmesh.new()
    bm_cw.from_mesh(cowl.data)
    target_skirt_z = fus_top_z - 0.0025
    lift_cowl = (fus_top_z + 0.0008) - min(v.co.z for v in bm_cw.verts)
    # Trim skirt gently so cowl sits sleekly on the crown (~12 mm proud, 0.7 mm shadow gap)
    z_lo_cw = min(v.co.z for v in bm_cw.verts)
    z_hi_cw = max(v.co.z for v in bm_cw.verts)
    z_span_cw = max(z_hi_cw - z_lo_cw, 1e-6)
    new_lo_cw = fus_top_z + 0.0007
    new_hi_cw = fus_top_z + 0.0155
    for v in bm_cw.verts:
        t_z = (v.co.z - z_lo_cw) / z_span_cw
        v.co.z = new_lo_cw + t_z * (new_hi_cw - new_lo_cw)
    bmesh.ops.recalc_face_normals(bm_cw, faces=bm_cw.faces[:])
    bm_cw.to_mesh(cowl.data)
    bm_cw.free()
    cowl.data.update()

    # Seat GPS dome cleanly on the new avionics cowl top deck (0.2 mm flush seat)
    gps_bot_z = min(v.co.z for v in gps_disc.data.vertices)
    _translate_mesh(gps_disc, (0.0, 0.0, (new_hi_cw - 0.0008) - gps_bot_z))

    # Add flush rear smart-battery status LED telemetry strip seated cleanly on rear battery face
    bat_max_y = max(v.co.y for v in battery.data.vertices)
    bat_ctr_z = 0.5 * (min(v.co.z for v in battery.data.vertices) + max(v.co.z for v in battery.data.vertices))
    bat_led = _make_beveled_strip(
        "PX_Q42_BatteryStatusLED",
        size_mm=(28.0, 2.0, 3.4),
        center_mm=(0.0, bat_max_y * 1000.0 + 1.1, bat_ctr_z * 1000.0 + 4.0),
        bevel_mm=0.45,
        segs=2,
        collection=col,
        tier="tertiary",
    )

    # Reinforce carbon arm booms & landing skid tubes slightly for industrial survey structural presence
    for arm_obj in uav["arms"]:
        _thicken_mesh_along_normals(arm_obj, 0.0022)
    for sk_obj in uav["landing_skids"]["runners"]:
        _thicken_mesh_along_normals(sk_obj, 0.0020)

    # Shift the 4 folding arm assemblies cleanly outward so each CNC folding hinge seats flush at the
    # widened monocoque shoulder inside a real machined titanium root collar (ZERO deep fuselage clipping!)
    arm_tags = [("FL", -1.0, -1.0), ("FR", 1.0, -1.0), ("RL", -1.0, 1.0), ("RR", 1.0, 1.0)]
    # Keep rotating propeller + spinner tightly seated on motor shaft (flush 0.5 mm clearance above bell,
    # with an integrated satin-chrome prop-adapter shaft boss bridging motor bell to prop hub cleanly!)
    motor_bells = [m for m in uav["motors"] if "Spinner" not in m.name]
    prop_spinners = [m for m in uav["motors"] if "Spinner" in m.name]
    arm_root_collars = []
    outward_mm = 11.5
    # Ideal hero blade yaw offsets so front propellers sweep sleekly across arms without blocking macro view
    prop_yaw_tweaks = {"FL": 22.0, "FR": 42.0, "RL": -18.0, "RR": 18.0}
    for idx, (tag, sx, sy) in enumerate(arm_tags):
        diag_dir = np.array([sx, sy, 0.0], dtype=np.float64) / math.sqrt(2.0)
        shift_m = diag_dir * (outward_mm * MM_TO_M)
        for part_o in (uav["hinges"][idx], uav["arms"][idx], motor_bells[idx], uav["stators"][idx], uav["nav_leds"][idx]):
            _translate_mesh(part_o, shift_m)

        bell_pts = np.array([tuple(v.co) for v in motor_bells[idx].data.vertices], dtype=np.float64)
        bell_ctr_xy = (float(bell_pts[:, 0].mean()), float(bell_pts[:, 1].mean()))
        bell_top_z = float(bell_pts[:, 2].max())

        # Shift propeller + spinner so blade root/hub clears bell top cleanly by 0.6 mm (no floating gap!)
        prop_bot_z = min(v.co.z for v in uav["propellers"][idx].data.vertices)
        dz_prop_clear = (bell_top_z + 0.0005) - prop_bot_z
        prop_shift = np.array([shift_m[0], shift_m[1], dz_prop_clear], dtype=np.float64)
        _translate_mesh(uav["propellers"][idx], prop_shift)
        _translate_mesh(prop_spinners[idx], prop_shift)
        _rotate_mesh_z_about(uav["propellers"][idx], bell_ctr_xy, prop_yaw_tweaks[tag])

        # Add a machined satin-chrome motor shaft spacer collar seated cleanly on top of motor bell
        # right under the prop hub so the shaft assembly reads 100% solid and mechanically grounded!
        shaft_bm = bmesh.new()
        r_sh = 0.0068
        z0_sh = bell_top_z + 0.0003
        z1_sh = bell_top_z + 0.0036
        n_sh = 12
        sh_rings = []
        for r_v, z_v in ((r_sh - 0.0006, z0_sh), (r_sh, z0_sh + 0.0005), (r_sh, z1_sh - 0.0005), (r_sh - 0.0006, z1_sh)):
            sh_rings.append(
                [
                    shaft_bm.verts.new(
                        (bell_ctr_xy[0] + r_v * math.cos(2.0 * math.pi * k / n_sh),
                         bell_ctr_xy[1] + r_v * math.sin(2.0 * math.pi * k / n_sh),
                         z_v)
                    )
                    for k in range(n_sh)
                ]
            )
        for ri in range(len(sh_rings) - 1):
            for k in range(n_sh):
                kn = (k + 1) % n_sh
                shaft_bm.faces.new((sh_rings[ri][k], sh_rings[ri][kn], sh_rings[ri + 1][kn], sh_rings[ri + 1][k]))
        for a, b, c, d in DC._quad_cap_indices(n_sh):
            shaft_bm.faces.new((sh_rings[0][d], sh_rings[0][c], sh_rings[0][b], sh_rings[0][a]))
            shaft_bm.faces.new((sh_rings[-1][a], sh_rings[-1][b], sh_rings[-1][c], sh_rings[-1][d]))
        bmesh.ops.recalc_face_normals(shaft_bm, faces=shaft_bm.faces[:])
        shaft_bm.normal_update()
        shaft_obj, _ = DC._finalize_new_object(shaft_bm, f"_tmp_shaft_{tag}", collection=col, sharp_deg=28.0, explicit_sharp_deg=42.0)
        # Join shaft collar directly into spinner so spinner+hub seats visually flush onto the bell!
        uav["motors"].append(shaft_obj)
        prop_spinners[idx] = (prop_spinners[idx], shaft_obj)

        # Machined titanium chassis root collar + elastomer gasket framing each folding hinge socket!
        hinge_pts = np.array([tuple(v.co) for v in uav["hinges"][idx].data.vertices], dtype=np.float64)
        h_ctr = hinge_pts.mean(axis=0)
        collar_ctr = h_ctr - diag_dir * 0.011
        col_res = DC.add_mating_collar_gasket(
            name=f"_tmp_arm_collar_{tag}",
            center=tuple(float(v) for v in collar_ctr),
            axis=tuple(float(v) for v in diag_dir),
            radius_mm=10.5,
            flange_width_mm=3.6,
            collar_height_mm=4.6,
            gasket_mm=0.9,
            bolts=4,
            unit_scale="meters",
            collection=col,
        )
        arm_root_collars.append((tag, col_res["objects"]))

    # Seat the 3-axis optical gimbal cleanly below the deepened monocoque belly via the 4 elastomer dampers
    fus_bot_z = min(v.co.z for v in fus.data.vertices)
    dmp = uav["gimbal"]["dampers"]
    dmp_top_z = max(v.co.z for v in dmp.data.vertices)
    dz_gimbal = (fus_bot_z + 0.0004) - dmp_top_z
    for go in (dmp, uav["gimbal"]["yoke"], uav["gimbal"]["camera_body"], *uav["gimbal_lens"]["objects"]):
        _translate_mesh(go, (0.0, 0.0, dz_gimbal))

    # Seat twin swept landing skids slightly below deepened belly & frame each belly anchor with machined brackets!
    skid_brackets = []
    for side_idx, (side_tag, sx) in enumerate((("L", -1.0), ("R", 1.0))):
        sk_run = uav["landing_skids"]["runners"][side_idx]
        sk_pad = uav["landing_skids"]["pads"][side_idx]
        sk_top_z = max(v.co.z for v in sk_run.data.vertices)
        dz_sk = (fus_bot_z - 0.0012) - sk_top_z
        _translate_mesh(sk_run, (sx * 0.006, 0.0, dz_sk))
        _translate_mesh(sk_pad, (sx * 0.006, 0.0, dz_sk))
        brk = _make_beveled_strip(
            f"PX_Q42_Skid_Mount_Bracket_{side_tag}",
            size_mm=(16.0, 96.0, 7.5),
            center_mm=(sx * 36.0, 6.0, (fus_bot_z - 0.0022) * 1000.0),
            bevel_mm=1.2,
            segs=2,
            collection=col,
            tier="tertiary",
        )
        skid_brackets.append(brk)

    # Contoured dark elastomer cowl gasket seal hugging the exact tapered footprint of AvionicsCowl
    # (zero overhanging rectangular slab corners!)
    cowl_gasket = _make_contoured_cowl_gasket(
        "PX_Q42_Cowl_Gasket_Seal",
        cowl_obj=cowl,
        gasket_z_center=fus_top_z - 0.0002,
        height_m=0.0024,
        inset_scale=0.95,
        collection=col,
    )

    # ------------------------------------------------------------------
    # Stage 3: Smart PBR v3 — Clean Industrial Aerospace Palette (ZERO Yellow Camo!)
    # ------------------------------------------------------------------
    tex_dir = os.path.join(out_dir, "flow1_quadcopter_v2_pbr") if out_dir else os.path.join(tempfile.gettempdir(), "parallax_f1_v2_pbr")

    ceramic_composite_preset = {
        "base_preset": "tactical_polymer",
        "name": "aerospace_ceramic_offwhite",
        "base_color": (0.76, 0.78, 0.80),
        "metallic": 0.0,
        "roughness": 0.38,
        "wear_color": (0.24, 0.26, 0.29),     # subtle dark composite edge micro-scuffs ONLY on sharp edges
        "wear_metallic": 0.0,
        "wear_roughness": 0.48,
        "primer_color": None,                 # ZERO yellow primer camo!
        "grime_color": (0.14, 0.15, 0.16),
        "grime_roughness": 0.76,
        "coat_weight": 0.14,
        "coat_roughness": 0.26,
        "bump_strength": 0.08,
        "albedo_variation": 0.020,
        "roughness_variation": 0.055,
        "edge_strength": 0.62,
        "cavity_strength": 0.60,
        "dust_up_strength": 0.08,
    }

    carbon_composite_preset = {
        "base_preset": "tactical_polymer",
        "name": "aerospace_carbon_weave",
        "base_color": (0.09, 0.10, 0.11),
        "metallic": 0.14,
        "roughness": 0.36,
        "wear_color": (0.22, 0.24, 0.27),
        "wear_metallic": 0.22,
        "wear_roughness": 0.28,
        "primer_color": None,
        "grime_color": (0.035, 0.038, 0.042),
        "grime_roughness": 0.74,
        "coat_weight": 0.24,
        "coat_roughness": 0.20,
        "micro_grain_scale": 160.0,
        "micro_grain_aniso": 2.4,
        "bump_strength": 0.09,
        "albedo_variation": 0.025,
        "roughness_variation": 0.055,
        "edge_strength": 0.65,
        "cavity_strength": 0.62,
        "dust_up_strength": 0.10,
    }

    elastomer_rubber_preset = {
        "base_preset": "tactical_polymer",
        "name": "aerospace_elastomer_rubber",
        "base_color": (0.042, 0.045, 0.049),
        "metallic": 0.0,
        "roughness": 0.78,
        "wear_color": (0.11, 0.115, 0.12),
        "wear_roughness": 0.58,
        "primer_color": None,
        "grime_color": (0.024, 0.026, 0.028),
        "coat_weight": 0.0,
        "bump_strength": 0.12,
        "albedo_variation": 0.02,
        "roughness_variation": 0.06,
    }

    copper_stator_preset = {
        "base_preset": "hammered_brass",
        "name": "wound_copper_stator",
        "base_color": (0.78, 0.38, 0.18),
        "metallic": 0.96,
        "roughness": 0.26,
        "wear_color": (0.90, 0.56, 0.32),
        "wear_metallic": 1.0,
        "wear_roughness": 0.16,
        "grime_color": (0.16, 0.08, 0.04),
        "grime_roughness": 0.68,
        "micro_grain_scale": 140.0,
        "micro_grain_aniso": 8.0,
        "grain_type": "brushed",
        "bump_strength": 0.14,
        "albedo_variation": 0.04,
        "roughness_variation": 0.05,
        "coat_weight": 0.16,
        "coat_roughness": 0.18,
    }

    mat_ceramic = PSM.apply_smart_material(
        None, ceramic_composite_preset, wear=0.18, grime=0.16, name="Q42_UpperMonocoqueCeramic"
    )
    mat_carbon = PSM.apply_smart_material(
        None, carbon_composite_preset, wear=0.20, grime=0.15, name="Q42_CarbonFiberWeave"
    )
    mat_anodized_black = PSM.apply_smart_material(
        None, "matte_anodized_black", wear=0.20, grime=0.15, name="Q42_MatteAnodizedBlack"
    )
    mat_titanium = PSM.apply_smart_material(
        None, "brushed_titanium", wear=0.20, grime=0.14, name="Q42_CNCBrushedTitanium"
    )
    mat_satin_chrome = PSM.apply_smart_material(
        None, "satin_chrome", wear=0.18, grime=0.12, name="Q42_CNCSatinChrome"
    )
    mat_copper = PSM.apply_smart_material(
        None, copper_stator_preset, wear=0.18, grime=0.16, name="Q42_CopperStatorCoils"
    )
    mat_rubber = PSM.apply_smart_material(
        None, elastomer_rubber_preset, wear=0.14, grime=0.16, name="Q42_ElastomerRubber"
    )
    mat_ar_glass = PSM.apply_smart_material(
        None, "ar_optical_glass", wear=0.05, grime=0.04, name="Q42_GimbalARGlass"
    )
    mat_iris_steel = PSM.apply_smart_material(
        None, "anodized_gunmetal", wear=0.15, grime=0.12, name="Q42_IrisBluedSteel"
    )
    mat_baffle = PSM.apply_optical_baffle_material(None, name="Q42_OpticalBaffle")
    mat_led_red = PSM.apply_smart_material(
        None, "tactical_polymer", wear=0.05, grime=0.04, name="Q42_NavLEDRed",
        emission_color=(0.95, 0.08, 0.04), emission_strength=2.4,
    )
    mat_led_green = PSM.apply_smart_material(
        None, "tactical_polymer", wear=0.05, grime=0.04, name="Q42_NavLEDGreen",
        emission_color=(0.06, 0.92, 0.22), emission_strength=2.4,
    )
    mat_led_amber = PSM.apply_smart_material(
        None, "tactical_polymer", wear=0.05, grime=0.04, name="Q42_BatteryLEDAmber",
        emission_color=(0.96, 0.50, 0.06), emission_strength=2.2,
    )

    def _assign_mat(obj, mat):
        obj.data.materials.clear()
        obj.data.materials.append(mat)

    # Two-tone aerospace composite monocoque fuselage (ceramic off-white upper + dark carbon chined belly)
    fus.data.materials.clear()
    fus.data.materials.append(mat_ceramic)
    fus.data.materials.append(mat_carbon)
    chine_z = float(uav_center[2]) - 0.0015
    for poly in fus.data.polygons:
        poly.material_index = 0 if float(poly.center.z) >= chine_z else 1
    fus.data.update()

    # Avionics Cowl with 1:1 conformal metric UVs + composed `"PX-Q42"` stencil & safety-orange trim
    _project_cowl_metric_decal_uvs(cowl, center_y=0.006, uv_per_m=4.6)
    saved_cowl = _compose_cowl_aerospace_pbr(tex_dir, ceramic_composite_preset)
    PSM.apply_smart_material(
        cowl,
        ceramic_composite_preset,
        baked_paths=saved_cowl["files"],
        wear=0.18,
        grime=0.16,
        name="Q42_AvionicsCowlCeramic",
    )

    _assign_mat(gps_disc, mat_carbon)
    _assign_mat(vents, mat_anodized_black)
    _assign_mat(battery, mat_carbon)
    _assign_mat(bat_led, mat_led_amber)
    _assign_mat(cowl_gasket, mat_rubber)

    for arm_obj in uav["arms"]:
        _assign_mat(arm_obj, mat_carbon)
    for hinge_obj in uav["hinges"]:
        _assign_mat(hinge_obj, mat_titanium)
    for mot_obj in motor_bells:
        _assign_mat(mot_obj, mat_anodized_black)
    for spn_pair in prop_spinners:
        for spn_obj in spn_pair:
            _assign_mat(spn_obj, mat_satin_chrome)
    for st_obj in uav["stators"]:
        _assign_mat(st_obj, mat_copper)
    for prop_obj in uav["propellers"]:
        _assign_mat(prop_obj, mat_carbon)
    for tag, col_objs in arm_root_collars:
        for hw in col_objs:
            _assign_mat(hw, mat_rubber if "Gasket" in hw.name else mat_titanium)

    _assign_mat(dmp, mat_rubber)
    _assign_mat(uav["gimbal"]["yoke"], mat_titanium)
    _assign_mat(uav["gimbal"]["camera_body"], mat_anodized_black)
    gim_lens = uav["gimbal_lens"]
    for lo in gim_lens["objects"]:
        role = gim_lens["roles"].get(lo, "")
        if role == "optical_baffle" or lo == gim_lens.get("optical_baffle"):
            _assign_mat(lo, mat_baffle)
        elif role == "ar_optical_glass" or lo == gim_lens.get("front_glass"):
            _assign_mat(lo, mat_ar_glass)
        elif role == "iris_blued_steel" or lo == gim_lens.get("iris"):
            _assign_mat(lo, mat_iris_steel)
        elif role == "satin_chrome":
            _assign_mat(lo, mat_satin_chrome)
        elif role == "gunmetal_aluminum":
            _assign_mat(lo, mat_titanium)
        else:
            _assign_mat(lo, mat_anodized_black)

    for sk_obj in uav["landing_skids"]["runners"]:
        _assign_mat(sk_obj, mat_carbon)
    for pad_obj in uav["landing_skids"]["pads"]:
        _assign_mat(pad_obj, mat_rubber)
    for brk in skid_brackets:
        _assign_mat(brk, mat_titanium)
    for led_obj in uav["nav_leds"]:
        role = uav["roles"].get(led_obj, "nav_led_red")
        _assign_mat(led_obj, mat_led_green if role == "nav_led_green" else mat_led_red)

    # Pre-normalize cylindrical UV islands on turned optical lens rings before sub-assembly joining
    for lo in gim_lens["objects"]:
        if any(k in lo.name for k in ("FocusRing", "ApertureRing", "ScaleBarrel", "FilterBezel", "Bayonet")):
            UV.cylindrical_metric_uv(lo, axis="Y")
        UV.enforce_metric_uv_scale(lo, texels_per_m=1024.0, unit_scale="meters")
    for tag, col_objs in arm_root_collars:
        for hw in col_objs:
            UV.enforce_metric_uv_scale(hw, texels_per_m=1024.0, unit_scale="meters")

    # ------------------------------------------------------------------
    # Stage 4: Clean Rig-Ready Mechanical Sub-Assembly Hierarchy
    # (Preserves every multi-material slot, removes raw internal sub-clips & tiny-part greeble spam!)
    # ------------------------------------------------------------------
    parts = []

    # 4a. Primary Airframe Monocoque (two-tone fuselage + flush lateral vents + rear smart battery + amber LED)
    airframe = _join_meshes_bmesh(
        "PX_Q42_Fuselage_Monocoque",
        [fus, vents, battery, bat_led],
        collection=col,
        tier="primary",
    )
    parts.append(airframe)

    # 4b. Upper Avionics Cowl (ceramic stencil deck + recessed dark GPS dome) + Elastomer Cowl Seal Gasket
    cowl_assy = _join_meshes_bmesh(
        "PX_Q42_Avionics_Cowl",
        [cowl, gps_disc],
        collection=col,
        tier="primary",
    )
    parts.append(cowl_assy)
    parts.append(cowl_gasket)

    # 4c. Four Articulated Folding Boom Arms + Machined Titanium Root Collars + Four Rotating Rotor Units
    for idx, (tag, _, _) in enumerate(arm_tags):
        collar_assy = _join_meshes_bmesh(
            f"PX_Q42_Arm_Root_Collar_{tag}",
            arm_root_collars[idx][1],
            collection=col,
            tier="tertiary",
        )
        parts.append(collar_assy)

        boom_assy = _join_meshes_bmesh(
            f"PX_Q42_Boom_Arm_{tag}",
            [uav["hinges"][idx], uav["arms"][idx], motor_bells[idx], uav["stators"][idx], uav["nav_leds"][idx]],
            collection=col,
            tier="primary",
        )
        parts.append(boom_assy)

        rotor_assy = _join_meshes_bmesh(
            f"PX_Q42_Propeller_Assy_{tag}",
            [uav["propellers"][idx], *prop_spinners[idx]],
            collection=col,
            tier="secondary",
        )
        parts.append(rotor_assy)

    # 4d. Under-Nose Elastomer Damper Mount + Complete 3-Axis CNC Optical Gimbal Payload
    dmp.name = "PX_Q42_Gimbal_Damper_Mount"
    dmp["blueprint_tier"] = "tertiary"
    parts.append(dmp)

    gimbal_payload = _join_meshes_bmesh(
        "PX_Q42_Optical_Gimbal_Payload",
        [uav["gimbal"]["yoke"], uav["gimbal"]["camera_body"], *gim_lens["objects"]],
        collection=col,
        tier="secondary",
    )
    parts.append(gimbal_payload)

    # 4e. Twin Brushed-Titanium Skid Mount Brackets + Swept Carbon Landing Skids with Molded Rubber Foot Pads
    for side_idx, side_tag in enumerate(("L", "R")):
        parts.append(skid_brackets[side_idx])
        skid_assy = _join_meshes_bmesh(
            f"PX_Q42_Landing_Skid_{side_tag}",
            [uav["landing_skids"]["runners"][side_idx], uav["landing_skids"]["pads"][side_idx]],
            collection=col,
            tier="secondary",
        )
        parts.append(skid_assy)

    bpy.context.view_layer.update()

    # ------------------------------------------------------------------
    # Stage 5: Metric UV Enforcement + 100% Sharp/Seam Sync + Full Audits
    # ------------------------------------------------------------------
    uv_p90_max = 1.0
    uv_stretch_max = 0.0
    for o in parts:
        # Preserve conformal 4.6 UV/m decal layout on Avionics_Cowl while normalizing every other assembly
        if o == cowl_assy:
            uv_after = UV.compute_uv_aspect_distortion(o)
        else:
            uv_res = UV.enforce_metric_uv_scale(o, texels_per_m=1024.0, unit_scale="meters")
            uv_after = uv_res["after"]
        uv_p90_max = max(uv_p90_max, float(uv_after["p90_stretch"]))
        uv_stretch_max = max(uv_stretch_max, float(uv_after["stretched_area_share"]))
        MQ.enforce_sharp_seams(o, sharp_deg=28.0, weighted_normal=True)

    bpy.context.view_layer.update()

    uv_metric_summary = {
        "max_p90_stretch": round(uv_p90_max, 4),
        "max_stretched_area_share": round(uv_stretch_max, 4),
        "pass": bool(uv_p90_max <= 1.35 and uv_stretch_max <= 0.10),
    }

    # Blueprint UAV Proportion & 60/30/10 Visual Rest validation
    bp_prop = BG.validate_asset_proportions(parts, "uav", unit_scale="meters")
    bp_rest = BG.measure_detail_rest_ratio(parts)

    # Full topo_audit + craft_audit v2
    total_tris = 0
    total_ngons = 0
    total_slivers = 0
    min_sync = 1.0
    quad_rates = []
    for o in parts:
        aud = TA.audit_object(o, profile="hardsurface", sharp_deg=28.0)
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
    uv_diag = craft_res["diagnostics"]["uv_distortion"]
    uv_metric_summary = {
        "asset_p90_stretch": float(uv_diag["p90_stretch"]),
        "asset_stretched_area_share": float(uv_diag["stretched_area_share"]),
        "max_part_p90_stretch": round(uv_p90_max, 4),
        "pass": bool(uv_diag["score"] >= 90.0 and uv_diag["p90_stretch"] <= 1.35 and uv_diag["stretched_area_share"] <= 0.10),
    }

    # Configure AgX HDRI Studio Lookdev Rig
    lo, hi = MQ._scene_bounds(parts)
    ext = hi - lo
    rig_info = LD.setup_studio_hdri_rig(
        bpy.context.scene,
        preset="dark_showcase",
        floor_z=float(lo.z),
        target_radius=max(0.22, float(ext.length) * 0.55),
        turntable_floor=True,
    )

    blend_path = None
    if out_dir:
        os.makedirs(out_dir, exist_ok=True)
        blend_path = os.path.join(out_dir, "flow1_survey_quadcopter.blend")
        bpy.ops.wm.save_as_mainfile(filepath=blend_path)

    return {
        "asset": "PX-Q42 Industrial Survey Quadcopter v2",
        "flow": "Flow 1",
        "objects": parts,
        "flow1_stage": flow1_info,
        "blueprint_proportions": bp_prop,
        "detail_rest_ratio": bp_rest,
        "uv_metric": uv_metric_summary,
        "topo_audit": topo_summary,
        "craft_audit": craft_res,
        "lookdev": {
            "preset": rig_info["preset"],
            "view_transform": rig_info["view_transform"],
            "hdri_source": rig_info["hdri_source"],
        },
        "blend_path": blend_path,
    }


# ---------------------------------------------------------------------------
# Wave 5B Hero Proof Sheet + 5-Pass Diagnostic Strip Renderer (CPU Cycles)
# ---------------------------------------------------------------------------


def _load_rgb_u8(bpy, path: str) -> np.ndarray:
    img = bpy.data.images.load(os.path.abspath(path), check_existing=False)
    try:
        w, h = int(img.size[0]), int(img.size[1])
        ch = int(img.channels)
        buf = np.empty(w * h * ch, dtype=np.float32)
        img.pixels.foreach_get(buf)
        arr = buf.reshape(h, w, ch)[::-1, :, :3]
        return np.clip(np.rint(arr * 255.0), 0, 255).astype(np.uint8)
    finally:
        bpy.data.images.remove(img)


def _aim_camera(cam_obj, loc, target, lens_mm: float = 55.0):
    from mathutils import Vector  # noqa: PLC0415

    cam_obj.location = Vector(loc)
    cam_obj.data.lens = float(lens_mm)
    direction = Vector(target) - cam_obj.location
    cam_obj.rotation_euler = direction.to_track_quat("-Z", "Y").to_euler()


def render_v51_proofs(res: dict, proofs_dir: str, panel_res: int = 512, samples: int = 40) -> dict:
    """Render `v51_survey_drone_sheet.png` (3-panel hero sheet) + `v51_survey_drone_diag.png`."""
    import bpy  # noqa: PLC0415
    import maquette as MQ  # noqa: PLC0415
    import visual_critic as VC  # noqa: PLC0415

    os.makedirs(proofs_dir, exist_ok=True)
    parts = list(res["objects"])
    sc = bpy.context.scene
    vl = bpy.context.view_layer

    # 1. Render 5-pass diagnostic strip first (it cleanly restores all materials & scene settings)
    diag_path = os.path.join(proofs_dir, "v51_survey_drone_diag.png")
    diag_res = VC.render_diagnostic_strip(
        parts,
        diag_path,
        res=384,
        samples=24,
        cam_dir=(1.05, -1.25, 0.62),
        title="PX-Q42 INDUSTRIAL SURVEY QUADCOPTER V2 | 5-PASS DIAGNOSTIC",
    )

    # 2. Render 3-Panel Hero Showcase Sheet:
    #    [1] AgX HDRI Cycles Beauty 3/4  |  [2] Clean Quad Wireframe Over Clay  |  [3] Macro Detail
    lo, hi = MQ._scene_bounds(parts)
    ctr = 0.5 * (lo + hi)
    ext = hi - lo
    radius = max(0.18, float(ext.length) * 0.5)

    sc.render.engine = "CYCLES"
    sc.cycles.device = "CPU"
    sc.cycles.use_denoising = True
    try:
        sc.cycles.denoiser = "OPENIMAGEDENOISE"
    except Exception:
        pass
    sc.render.resolution_x = int(panel_res)
    sc.render.resolution_y = int(panel_res)
    sc.render.resolution_percentage = 100
    sc.render.image_settings.file_format = "PNG"
    sc.render.image_settings.color_mode = "RGB"

    cam_data = bpy.data.cameras.new("V51_HeroCam")
    cam_obj = bpy.data.objects.new("V51_HeroCam", cam_data)
    sc.collection.objects.link(cam_obj)
    sc.camera = cam_obj

    tmp_dir = tempfile.mkdtemp(prefix="v51_drone_sheet_")
    clay_mat = None
    try:
        # Panel 1: AgX HDRI Cycles Beauty 3/4 (sleek elevated front-right 3/4 framing full quadcopter + cowl stencil)
        cam_dir = np.array([0.96, -1.24, 0.74], dtype=np.float64)
        cam_dir /= float(np.linalg.norm(cam_dir))
        dist = radius * 2.48
        hero_pos = np.array([ctr.x, ctr.y, ctr.z]) + cam_dir * dist
        _aim_camera(cam_obj, tuple(hero_pos), (ctr.x, ctr.y, ctr.z - 0.006), lens_mm=58.0)
        sc.cycles.samples = int(samples)
        vl.material_override = None
        p1_path = os.path.join(tmp_dir, "beauty.png")
        sc.render.filepath = p1_path
        bpy.ops.render.render(write_still=True)
        img_beauty = _load_rgb_u8(bpy, p1_path)

        # Panel 2: Clean Quad Wireframe Over Clay (same 3/4 camera)
        clay_mat = bpy.data.materials.new("V51_ClayWireMat")
        if clay_mat.node_tree is None:
            clay_mat.use_nodes = True
        nt = clay_mat.node_tree
        nt.nodes.clear()
        out_n = nt.nodes.new("ShaderNodeOutputMaterial")
        bsdf_n = nt.nodes.new("ShaderNodeBsdfPrincipled")
        bsdf_n.inputs["Roughness"].default_value = 0.56
        wf_n = nt.nodes.new("ShaderNodeWireframe")
        wf_n.use_pixel_size = True
        wf_n.inputs["Size"].default_value = 1.05
        mix_n = nt.nodes.new("ShaderNodeMix")
        mix_n.data_type = "RGBA"
        mix_n.inputs["A"].default_value = (0.58, 0.60, 0.63, 1.0)
        mix_n.inputs["B"].default_value = (0.045, 0.055, 0.075, 1.0)
        nt.links.new(wf_n.outputs["Fac"], mix_n.inputs["Factor"])
        nt.links.new(mix_n.outputs["Result"], bsdf_n.inputs["Base Color"])
        nt.links.new(bsdf_n.outputs["BSDF"], out_n.inputs["Surface"])

        vl.material_override = clay_mat
        sc.cycles.samples = max(16, int(samples) // 2)
        p2_path = os.path.join(tmp_dir, "clay_wire.png")
        sc.render.filepath = p2_path
        bpy.ops.render.render(write_still=True)
        img_wire = _load_rgb_u8(bpy, p2_path)

        # Panel 3: Hero Macro Detail framing the sleek nose + stenciled avionics cowl + CNC folding hinge knuckle
        # + open-bell copper stator motor (FR) + 3-axis AR-coated optical gimbal!
        vl.material_override = None
        sc.cycles.samples = int(samples) + 8
        macro_target = (0.046, -0.058, 0.112)
        macro_pos = (0.218, -0.282, 0.212)
        _aim_camera(cam_obj, macro_pos, macro_target, lens_mm=58.0)
        p3_path = os.path.join(tmp_dir, "macro.png")
        sc.render.filepath = p3_path
        bpy.ops.render.render(write_still=True)
        img_macro = _load_rgb_u8(bpy, p3_path)

        # Composite 3-panel hero sheet with clean dark studio header & audit badges
        pad = 12
        header_h = 62
        sub_h = 26
        W = panel_res * 3 + pad * 4
        H = header_h + sub_h + panel_res + pad * 2
        sheet = np.full((H, W, 3), (22, 25, 31), dtype=np.uint8)
        sheet[:header_h, :] = np.array([15, 18, 24], dtype=np.uint8)
        sheet[header_h - 1 : header_h, :] = np.array([52, 60, 74], dtype=np.uint8)

        ta = res["topo_audit"]
        ca = res["craft_audit"]
        bp = res["blueprint_proportions"]
        uv_d = ca["diagnostics"]["uv_distortion"]

        VC.draw_text_numpy(
            sheet,
            "FLOW 1 | PX-Q42 INDUSTRIAL SURVEY QUADCOPTER V2 (AEROSPACE HERO REBUILD)",
            16,
            12,
            color=(242, 246, 252),
            scale=2,
        )
        sub_line = (
            f"{ta['part_count']} PARTS | {ta['total_tris']} TRIS | {ta['mean_quad_rate']*100:.1f}% QUADS | "
            f"{ta['total_ngons']} NGONS | {ta['sliver_share']*100:.2f}% SLIVERS | "
            f"UV P90 {uv_d['p90_stretch']:.2f}X | UAV PROP {'PASS' if bp['pass'] else 'FAIL'}"
        )
        VC.draw_text_numpy(sheet, sub_line, 16, 38, color=(158, 172, 194), scale=1)

        topo_lbl = "TOPO AUDIT: PASS" if ta["pass"] else "TOPO AUDIT: FAIL"
        craft_lbl = f"CRAFT V2: {ca['craft_score']:.1f} ({ca['grade']})"
        VC._draw_badge_numpy(sheet, topo_lbl, W - 470, 16, accent_rgb=(46, 152, 232), scale=2)
        VC._draw_badge_numpy(sheet, craft_lbl, W - 238, 16, accent_rgb=(54, 196, 118), scale=2)

        panels = [
            (img_beauty, "AGX HDRI CYCLES BEAUTY (3/4)"),
            (img_wire, "CLEAN QUAD WIREFRAME OVER CLAY"),
            (img_macro, "MACRO: MONOCOQUE + CNC HINGE + COPPER STATOR + AR GIMBAL"),
        ]
        y_img = header_h + sub_h
        for idx, (arr, lbl) in enumerate(panels):
            x0 = pad + idx * (panel_res + pad)
            VC.draw_text_numpy(sheet, lbl, x0 + 2, header_h + 9, color=(190, 200, 216), scale=1)
            sheet[y_img : y_img + panel_res, x0 : x0 + panel_res] = arr
            sheet[y_img : y_img + 1, x0 : x0 + panel_res] = (54, 62, 76)
            sheet[y_img + panel_res - 1 : y_img + panel_res, x0 : x0 + panel_res] = (54, 62, 76)

        pil = ca["pillars"]
        pil_str = (
            f"JUNC {pil['junction_craft']['score']:.0f}  SURF {pil['surface_storytelling']['score']:.0f}  "
            f"BEVEL {pil['bevel_hierarchy']['score']:.0f}  SILH {pil['silhouette_massing']['score']:.0f}  "
            f"WIRE {pil['wireframe_rhythm']['score']:.0f}"
        )
        VC._draw_badge_numpy(sheet, pil_str, pad + 2 * (panel_res + pad) + 8, y_img + panel_res - 26, accent_rgb=(228, 122, 46), scale=1)

        sheet_path = os.path.join(proofs_dir, "v51_survey_drone_sheet.png")
        VC.write_png_rgb(sheet_path, sheet)
    finally:
        vl.material_override = None
        if cam_obj is not None:
            bpy.data.objects.remove(cam_obj, do_unlink=True)
        if cam_data is not None:
            bpy.data.cameras.remove(cam_data)
        if clay_mat is not None:
            bpy.data.materials.remove(clay_mat)
        shutil.rmtree(tmp_dir, ignore_errors=True)

    return {"sheet_path": sheet_path, "diag_path": diag_path, "diag_meta": diag_res}


if __name__ == "__main__":
    argv = sys.argv[sys.argv.index("--") + 1 :] if "--" in sys.argv else []
    out_d = None
    proofs_d = None
    i = 0
    while i < len(argv):
        if argv[i] == "--render-proofs" and i + 1 < len(argv):
            proofs_d = argv[i + 1]
            i += 2
        elif not argv[i].startswith("--") and out_d is None:
            out_d = argv[i]
            i += 1
        else:
            i += 1

    res = build_survey_quadcopter(out_dir=out_d, run_maquette_stage=True, render_ortho=False)
    proof_out = None
    if proofs_d:
        proof_out = render_v51_proofs(res, proofs_d)

    print(
        "GAUNTLET_FLOW1 "
        + json.dumps(
            {
                "asset": res["asset"],
                "flow1_stage": res["flow1_stage"],
                "blueprint_proportions": {
                    "pass": res["blueprint_proportions"]["pass"],
                    "score": res["blueprint_proportions"]["score"],
                    "dimensions_mm": res["blueprint_proportions"]["dimensions_mm"],
                    "ratios": res["blueprint_proportions"]["ratios"],
                },
                "detail_rest_ratio": {
                    "pass": res["detail_rest_ratio"]["pass"],
                    "status": res["detail_rest_ratio"]["status"],
                    "primary_share": res["detail_rest_ratio"]["primary_share"],
                    "secondary_share": res["detail_rest_ratio"]["secondary_share"],
                    "tertiary_share": res["detail_rest_ratio"]["tertiary_share"],
                },
                "uv_metric": res["uv_metric"],
                "topo_audit": res["topo_audit"],
                "craft_score": res["craft_audit"]["craft_score"],
                "grade": res["craft_audit"]["grade"],
                "pillars": {k: v["score"] for k, v in res["craft_audit"]["pillars"].items()},
                "diagnostics": {
                    "uv_distortion": {
                        "score": res["craft_audit"]["diagnostics"]["uv_distortion"]["score"],
                        "p90_stretch": res["craft_audit"]["diagnostics"]["uv_distortion"]["p90_stretch"],
                        "stretched_area_share": res["craft_audit"]["diagnostics"]["uv_distortion"]["stretched_area_share"],
                    },
                    "detail_rest_balance": {
                        "score": res["craft_audit"]["diagnostics"]["detail_rest_balance"]["score"],
                    },
                },
                "tells": res["craft_audit"]["anti_ai_tells"],
                "proofs": proof_out,
            }
        )
    )
