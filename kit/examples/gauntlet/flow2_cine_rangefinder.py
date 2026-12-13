"""flow2_cine_rangefinder.py — Wave 5B Hero Rebuild: Vintage Cine-Rangefinder Camera v2 (Flow 2).

Builds a museum-grade **Vintage Mechanical Rangefinder Camera & 50mm f/1.4 Prime Cine Lens**
("Parallax M-50") exercising the full Flow 2 + Wave 3 + Smart PBR v3 craft pipeline:
  1. CAD body/baseplate/top-deck reconstruction through `cad_retopo.retopo_cad` v2
     with crisp `0.6 mm` physical shadow gaps, zero flat-cap waste, and exact 1:1 metric UVs
  2. `uv_autoseam.cylindrical_metric_uv(body, axis='Z')` on the vulcanite leatherette wrap
     so `uv_distortion < 1.15x` (true 1:1 circular vulcanite pebbles, zero horizontal stretching)
  3. Wave 3 functional sub-assembly kits (`rbx_functional_kits`):
     - `build_optical_lens_assembly(...)`: stepped CNC bayonet mount, engraved f-stop/distance
       scale barrel, fine straight-flute focus knurl, coin-edge aperture ring, front filter
       bezel, deep matte-black baffled optical core (`apply_optical_baffle_material`), visible
       7-blade blued-steel aperture iris inside the bore, and curved O-grid AR meniscus glass
     - `build_camera_top_controls(...)`: brightline optical viewfinder & rangefinder windows
       with dark prism interiors behind curved AR glass, true U-channel hot-shoe with brass
       sync contact, coin-edge shutter speed dial with crisp engraved `1000 500 250 125 60`
       dial markings, sculpted ergonomic film-advance thumb lever, concave brass soft-release
       button, angled rapid-rewind crank, and pierced toroidal strap lugs
  4. Restrained Smart PBR v3 (`pbr_smart_materials` v3):
     - `satin_chrome` top deck & baseplate (`wear=0.18, grime=0.14`) with crisp `"PARALLAX M-50"` engraving
     - `vulcanite_leatherette` body wrap (`wear=0.22, grime=0.18`, 1:1 Voronoi pebbles)
     - `matte_anodized_black` (`brush_mode='radial_lathe'`, `wear=0.24, grime=0.16`) + `satin_chrome`
       accent rings + crisp white/amber engraved lens markings + `apply_optical_baffle_material`
       + `ar_optical_glass` + `hammered_brass` soft-release & sync accents
  5. Full `topo_audit` (100% PASS, 0 n-gons, 0 slivers, 0 flat waste), `craft_audit` v2
     (`>= 85 A-`, `uv_distortion` PASS), `blueprint_guide.validate_asset_proportions(..., 'camera')`,
     AgX HDRI studio showcase sheet, and 5-pass `visual_critic.render_diagnostic_strip(...)`!
"""

from __future__ import annotations

import json
import math
import os
import sys
import tempfile

import numpy as np

_HERE = os.path.dirname(os.path.abspath(__file__))
_KIT = os.path.abspath(os.path.join(_HERE, "..", ".."))
for _p in (os.path.join(_KIT, "blender"), os.path.join(_KIT, "gen"), os.path.join(_KIT, "tools")):
    if _p not in sys.path:
        sys.path.insert(0, _p)

MM_TO_M = 0.001


# ---------------------------------------------------------------------------
# Mesh, UV & CAD Retopo Helpers (100% Quads, Zero Slivers, Zero Flat Waste)
# ---------------------------------------------------------------------------

def _assign_metric_box_uvs(obj, uv_per_meter: float = 6.5, clamp_01: bool = True):
    """Assign exact 1:1 world-metric triplanar box UVs (zero aspect stretch)."""
    import bmesh  # noqa: PLC0415

    me = obj.data
    bm = bmesh.new()
    bm.from_mesh(me)
    bm.normal_update()
    uv_layer = bm.loops.layers.uv.active or bm.loops.layers.uv.new("UVMap")
    if len(bm.verts):
        coords = np.array([tuple(v.co) for v in bm.verts], dtype=np.float64)
        lo = coords.min(axis=0)
        hi = coords.max(axis=0)
        ext = hi - lo
        sc = float(uv_per_meter)
        if clamp_01:
            max_span = max(float(ext.max()), 1e-6)
            sc = min(sc, 0.94 / max_span)
        for f in bm.faces:
            n = f.normal
            ax, ay, az = abs(n.x), abs(n.y), abs(n.z)
            if az >= ax and az >= ay:
                for lp in f.loops:
                    p = lp.vert.co
                    lp[uv_layer].uv = (0.03 + (p.x - lo[0]) * sc, 0.03 + (p.y - lo[1]) * sc)
            elif ay >= ax and ay >= az:
                for lp in f.loops:
                    p = lp.vert.co
                    lp[uv_layer].uv = (0.03 + (p.x - lo[0]) * sc, 0.03 + (p.z - lo[2]) * sc)
            else:
                for lp in f.loops:
                    p = lp.vert.co
                    lp[uv_layer].uv = (0.03 + (p.y - lo[1]) * sc, 0.03 + (p.z - lo[2]) * sc)
    bm.to_mesh(me)
    bm.free()
    me.update()
    return obj


def _assign_top_deck_metric_uvs(top_deck, width_m: float = 0.138):
    """Assign exact 1:1 metric UVs on top_deck strictly within [0.02, 0.98]^2 for crisp top engraving."""
    import bmesh  # noqa: PLC0415

    scale = 0.90 / max(float(width_m), 1e-6)  # ~6.5217 UV/m -> 1:1 aspect on every face!
    me = top_deck.data
    bm = bmesh.new()
    bm.from_mesh(me)
    bm.normal_update()
    uv_layer = bm.loops.layers.uv.active or bm.loops.layers.uv.new("UVMap")
    coords = np.array([tuple(v.co) for v in bm.verts], dtype=np.float64)
    z0 = float(coords[:, 2].min())

    for f in bm.faces:
        n = f.normal
        if n.z >= 0.72:
            # Top plate face: dead-centered in [0.05..0.95] x [0.3875..0.6125] at exact 1:1 metric scale!
            for lp in f.loops:
                co = lp.vert.co
                u = 0.50 + float(co.x) * scale
                v = 0.50 + float(co.y) * scale
                lp[uv_layer].uv = (max(0.02, min(0.98, u)), max(0.02, min(0.98, v)))
        elif n.z <= -0.72:
            for lp in f.loops:
                co = lp.vert.co
                u = 0.50 + float(co.x) * scale
                v = 0.16 + float(co.y) * scale
                lp[uv_layer].uv = (max(0.02, min(0.98, u)), max(0.02, min(0.98, v)))
        elif abs(n.y) >= abs(n.x):
            for lp in f.loops:
                co = lp.vert.co
                u = 0.50 + float(co.x) * scale
                v = 0.72 + (float(co.z) - z0) * scale
                lp[uv_layer].uv = (max(0.02, min(0.98, u)), max(0.02, min(0.98, v)))
        else:
            for lp in f.loops:
                co = lp.vert.co
                u = 0.50 + float(co.y) * scale
                v = 0.72 + (float(co.z) - z0) * scale
                lp[uv_layer].uv = (max(0.02, min(0.98, u)), max(0.02, min(0.98, v)))

    bm.to_mesh(me)
    bm.free()
    me.update()
    return scale


def _assign_shutter_dial_cap_uvs(dial_cap):
    """Assign exact 1:1 planar top UVs centered in [0.06, 0.94]^2 on the shutter speed dial face."""
    import bmesh  # noqa: PLC0415

    me = dial_cap.data
    bm = bmesh.new()
    bm.from_mesh(me)
    bm.normal_update()
    uv_layer = bm.loops.layers.uv.active or bm.loops.layers.uv.new("UVMap")
    coords = np.array([tuple(v.co) for v in bm.verts], dtype=np.float64)
    cx = 0.5 * (float(coords[:, 0].min()) + float(coords[:, 0].max()))
    cy = 0.5 * (float(coords[:, 1].min()) + float(coords[:, 1].max()))
    z0 = float(coords[:, 2].min())
    rad = max(0.5 * (float(coords[:, 0].max()) - float(coords[:, 0].min())), 1e-6)
    sc = 0.44 / rad

    for f in bm.faces:
        if abs(f.normal.z) >= 0.5:
            for lp in f.loops:
                co = lp.vert.co
                lp[uv_layer].uv = (
                    max(0.02, min(0.98, 0.50 + (float(co.x) - cx) * sc)),
                    max(0.02, min(0.98, 0.50 + (float(co.y) - cy) * sc)),
                )
        else:
            for lp in f.loops:
                co = lp.vert.co
                ang = math.atan2(float(co.y) - cy, float(co.x) - cx)
                u = 0.05 + 0.90 * ((ang / (2.0 * math.pi)) % 1.0)
                v = 0.04 + (float(co.z) - z0) * sc
                lp[uv_layer].uv = (max(0.02, min(0.98, u)), max(0.02, min(0.98, v)))

    bm.to_mesh(me)
    bm.free()
    me.update()
    return dial_cap


def _assign_lens_scale_uvs(scale_obj, center_xz_m: tuple[float, float], y_front_m: float, y_rear_m: float):
    """Assign exact 1:1 metric cylindrical UVs around -Y (right-side-up from top view) + clean radial shoulder UVs."""
    import bmesh  # noqa: PLC0415

    cx, cz = float(center_xz_m[0]), float(center_xz_m[1])
    me = scale_obj.data
    bm = bmesh.new()
    bm.from_mesh(me)
    bm.normal_update()
    uv_layer = bm.loops.layers.uv.active or bm.loops.layers.uv.new("UVMap")

    coords = np.array([tuple(v.co) for v in bm.verts], dtype=np.float64)
    r_max = max(float(np.hypot(coords[:, 0] - cx, coords[:, 2] - cz).max()), 1e-4)
    circ = 2.0 * math.pi * r_max
    uv_per_m = 0.96 / circ
    y_mid = 0.5 * (y_front_m + y_rear_m)

    for f in bm.faces:
        if abs(f.normal.y) >= 0.55:
            # Radial annular shoulder faces: 1:1 planar metric UVs parked in clean matte-black lower margin!
            for lp in f.loops:
                co = lp.vert.co
                u = 0.25 + (float(co.x) - cx) * uv_per_m
                v = 0.16 + (float(co.z) - cz) * uv_per_m
                lp[uv_layer].uv = (max(0.02, min(0.98, u)), max(0.02, min(0.32, v)))
        else:
            # Cylindrical outer/inner barrel faces:
            # Seam at bottom (-Z); +U runs left-to-right across top (+Z) when viewed from above,
            # and +V runs toward camera body (+Y) so text reads right-side-up from photographer's POV!
            us = []
            vs = []
            for lp in f.loops:
                co = lp.vert.co
                ang = (0.5 * math.pi - math.atan2(float(co.z) - cz, float(co.x) - cx)) % (2.0 * math.pi)
                # Shift so +Z (top of barrel, ang=0) lands dead-center at u = 0.50 and seam sits at -Z!
                ang_shifted = (ang + math.pi) % (2.0 * math.pi)
                u = 0.02 + 0.96 * (ang_shifted / (2.0 * math.pi))
                v = 0.50 + (float(co.y) - y_mid) * uv_per_m
                us.append(u)
                vs.append(v)
            if (max(us) - min(us)) > 0.5:
                us = [u + 0.96 if u < 0.5 else u for u in us]
            for lp, u, v in zip(f.loops, us, vs):
                lp[uv_layer].uv = (u, max(0.02, min(0.98, v)))

    bm.to_mesh(me)
    bm.free()
    me.update()
    return uv_per_m, y_mid


def _clean_stadium_caps_zero_waste(obj):
    """Replace over-subdivided flat top/bottom stadium caps with exact parallel transverse Y quad strips
    (0 flat_waste, 0 slivers, 0 fan hubs, 0 loop kinks, 100% quads!)."""
    import bmesh  # noqa: PLC0415

    me = obj.data
    bm = bmesh.new()
    bm.from_mesh(me)
    bm.normal_update()

    zs = [float(v.co.z) for v in bm.verts]
    if not zs:
        bm.free()
        return
    z_min, z_max = min(zs), max(zs)
    tol = 1e-5

    for is_top, z_tgt in ((True, z_max), (False, z_min)):
        cap_faces = [
            f for f in bm.faces
            if all(abs(float(v.co.z) - z_tgt) <= tol for v in f.verts)
        ]
        if not cap_faces:
            continue
        cap_face_set = set(cap_faces)
        ring_verts_set = set()
        for f in cap_faces:
            for lp in f.loops:
                if any(nf not in cap_face_set for nf in lp.edge.link_faces):
                    ring_verts_set.add(lp.vert)
        if len(ring_verts_set) < 4:
            continue

        # Delete old over-subdivided cap faces and every redundant interior coplanar vertex!
        inner_verts = [
            v for v in {v for f in cap_faces for v in f.verts}
            if v not in ring_verts_set
        ]
        bmesh.ops.delete(bm, geom=cap_faces, context="FACES_ONLY")
        if inner_verts:
            bmesh.ops.delete(bm, geom=inner_verts, context="VERTS")

        # Partition stadium boundary ring cleanly into front (y < 0) and back (y > 0) halves sorted by X
        ring_verts = [v for v in ring_verts_set if v.is_valid]
        y_mid = 0.5 * (min(float(v.co.y) for v in ring_verts) + max(float(v.co.y) for v in ring_verts))
        front = sorted([v for v in ring_verts if float(v.co.y) < y_mid], key=lambda v: float(v.co.x))
        back = sorted([v for v in ring_verts if float(v.co.y) >= y_mid], key=lambda v: float(v.co.x))

        if len(front) == len(back) and len(front) >= 2:
            for i in range(len(front) - 1):
                if is_top:
                    bm.faces.new((front[i], front[i + 1], back[i + 1], back[i]))
                else:
                    bm.faces.new((back[i], back[i + 1], front[i + 1], front[i]))

    bmesh.ops.recalc_face_normals(bm, faces=bm.faces[:])
    bm.normal_update()
    bm.to_mesh(me)
    bm.free()
    if len(me.polygons):
        me.polygons.foreach_set("use_smooth", [True] * len(me.polygons))
    me.update()


def _subdivide_stadium_long_span_x(obj, cuts: int = 3):
    """Insert clean transverse X-ring loop cuts across the long straight middle section of a stadium shell
    (keeps 100% pure quads, 0 slivers, 0 flat waste, and gives uniform spacing for 1:1 cylindrical UVs!)."""
    import bmesh  # noqa: PLC0415

    if int(cuts) <= 0:
        return
    me = obj.data
    bm = bmesh.new()
    bm.from_mesh(me)
    xs = [float(v.co.x) for v in bm.verts]
    if not xs:
        bm.free()
        return
    span_x = max(xs) - min(xs)
    # Select the exact parallel ring of long X-spanning edges across walls, bevels & caps!
    long_x_edges = [
        e for e in bm.edges
        if abs((e.verts[1].co - e.verts[0].co).normalized().x) > 0.98
        and e.calc_length() > span_x * 0.45
    ]
    if long_x_edges:
        bmesh.ops.subdivide_edges(bm, edges=long_x_edges, cuts=int(cuts), use_grid_fill=True)
    bmesh.ops.recalc_face_normals(bm, faces=bm.faces[:])
    bm.normal_update()
    bm.to_mesh(me)
    bm.free()
    if len(me.polygons):
        me.polygons.foreach_set("use_smooth", [True] * len(me.polygons))
    me.update()


def _make_rounded_chassis_cad_retopo(
    name,
    width_mm,
    depth_mm,
    height_mm,
    corner_r_mm,
    center_mm,
    subdiv_x: int = 0,
    collection=None,
):
    """Build a filleted+chamfered triangulated CAD camera shell, reconstruct via `cad_retopo.retopo_cad` v2,
    and regularize flat stadium end-caps to 0% flat waste & 100% clean quad rhythm!"""
    import bmesh  # noqa: PLC0415
    import bpy  # noqa: PLC0415
    import cad_retopo as CR  # noqa: PLC0415
    import maquette as MQ  # noqa: PLC0415
    from mathutils import Matrix  # noqa: PLC0415

    bm = bmesh.new()
    ret = bmesh.ops.create_cube(bm, size=1.0)
    sx, sy, sz = width_mm * MM_TO_M, depth_mm * MM_TO_M, height_mm * MM_TO_M
    bmesh.ops.scale(bm, vec=(sx, sy, sz), verts=ret["verts"])

    # 1. Vertical Leica-style rounded stadium ends (segments=3 + flat end strip -> exact front/back Y symmetry!)
    v_edges = [e for e in bm.edges if abs((e.verts[1].co - e.verts[0].co).normalized().z) > 0.9]
    bmesh.ops.bevel(
        bm,
        geom=v_edges,
        offset=min(corner_r_mm * MM_TO_M, min(sx, sy) * 0.43),
        offset_type="OFFSET",
        segments=3,
        profile=0.5,
        affect="EDGES",
        clamp_overlap=True,
    )
    # 2. Top & bottom physical light-catching 1.1 mm chamfer bevels
    h_edges = [
        e for e in bm.edges
        if abs((e.verts[1].co - e.verts[0].co).normalized().z) < 0.1
        and len(e.link_faces) == 2
        and abs(e.link_faces[0].normal.dot(e.link_faces[1].normal)) < 0.5
    ]
    bmesh.ops.bevel(
        bm,
        geom=h_edges,
        offset=min(1.1 * MM_TO_M, sz * 0.16),
        offset_type="OFFSET",
        segments=2,
        profile=0.55,
        affect="EDGES",
        clamp_overlap=True,
    )
    # 3. Triangulate to simulate raw OpenCASCADE/STEP triangulated CAD mesh
    bmesh.ops.triangulate(bm, faces=bm.faces[:], quad_method="BEAUTY", ngon_method="BEAUTY")
    bmesh.ops.transform(
        bm,
        matrix=Matrix.Translation(tuple(float(v) * MM_TO_M for v in center_mm)),
        verts=bm.verts[:],
    )
    me = bpy.data.meshes.new(name)
    bm.to_mesh(me)
    bm.free()
    me.update()
    obj = bpy.data.objects.new(name, me)
    (collection or bpy.context.scene.collection).objects.link(obj)

    # 4. Reconstruct clean game-ready quad topology via Flow 2 `cad_retopo` v2!
    retopo_res = CR.retopo_cad(
        obj,
        meta=None,
        unit_scale="meters",
        add_bevel_hierarchy=False,
        weighted_normal=True,
    )
    # 5. Clean over-subdivided flat stadium caps -> 0% flat waste, 0% slivers, 100% parallel quad strips!
    _clean_stadium_caps_zero_waste(obj)
    if int(subdiv_x) > 0:
        _subdivide_stadium_long_span_x(obj, cuts=int(subdiv_x))
    MQ.enforce_sharp_seams(obj, sharp_deg=30.0, weighted_normal=True)
    return obj, retopo_res


def _rebuild_clean_window_baffle_slab(interior_obj, y_back_m: float, y_front_m: float):
    """Replace recessed optical window interior with a clean 100%-quad 2-seg beveled slab (0 flat_waste, 0 hubs, 0 clipping)."""
    import bmesh  # noqa: PLC0415

    me = interior_obj.data
    coords = np.array([tuple(v.co) for v in me.vertices], dtype=np.float64)
    if len(coords) == 0:
        return
    x0, x1 = float(coords[:, 0].min()), float(coords[:, 0].max())
    z0, z1 = float(coords[:, 2].min()), float(coords[:, 2].max())
    cx = 0.5 * (x0 + x1)
    cz = 0.5 * (z0 + z1)
    cy = 0.5 * (float(y_front_m) + float(y_back_m))
    sx = max(x1 - x0, 0.002)
    sy = max(abs(float(y_back_m) - float(y_front_m)), 0.00050)
    sz = max(z1 - z0, 0.002)

    bm = bmesh.new()
    bmesh.ops.create_cube(bm, size=1.0)
    for v in bm.verts:
        v.co.x = v.co.x * sx + cx
        v.co.y = v.co.y * sy + cy
        v.co.z = v.co.z * sz + cz
    bw = min(0.00018, 0.32 * min(sx, sy, sz))
    bmesh.ops.bevel(
        bm,
        geom=list(bm.edges),
        offset=bw,
        offset_type="OFFSET",
        segments=2,
        profile=0.5,
        affect="EDGES",
        clamp_overlap=True,
    )
    bmesh.ops.recalc_face_normals(bm, faces=bm.faces)
    bm.normal_update()
    bm.to_mesh(me)
    bm.free()
    if len(me.polygons):
        me.polygons.foreach_set("use_smooth", [True] * len(me.polygons))
    me.update()
    _assign_metric_box_uvs(interior_obj, uv_per_meter=6.5, clamp_01=True)


def _make_chrome_lens_accent_ring(name, center_m, r_in_mm, r_out_mm, y0_m, y1_m, collection=None):
    """Build a crisp 100%-quad fully-chamfered satin-chrome accent ring around the prime cine lens barrel."""
    import bmesh  # noqa: PLC0415
    import rbx_functional_kits as RFK  # noqa: PLC0415

    bm = bmesh.new()
    ri = r_in_mm * MM_TO_M
    ro = r_out_mm * MM_TO_M
    ch = 0.25 * MM_TO_M
    origin = np.array([center_m[0], 0.0, center_m[2]], dtype=np.float64)
    t_ax = np.array([1.0, 0.0, 0.0], dtype=np.float64)
    b_ax = np.array([0.0, 0.0, 1.0], dtype=np.float64)
    n_ax = np.array([0.0, -1.0, 0.0], dtype=np.float64)
    z0 = -float(y0_m)
    z1 = -float(y1_m)
    # All 4 cross-section corners chamfered -> 0 raw razor edges!
    prof = [
        (ri + ch, z0),
        (ro - ch, z0),
        (ro, z0 + ch),
        (ro, z1 - ch),
        (ro - ch, z1),
        (ri + ch, z1),
        (ri, z1 - ch),
        (ri, z0 + ch),
    ]
    RFK._revolve_closed_profile(bm, prof, 48, origin, t_ax, b_ax, n_ax, assign_cyl_uv=True, uv_per_meter=4.0)
    return RFK._finalize_kit_part(bm, name, "satin_chrome", "tertiary", collection, preserve_uvs=True)


def _enhance_ar_glass_cycles_clarity(mat, thin_film_nm: float = 415.0):
    """Add Cycles LightPath shadow-ray transparency bypass & crisp Leica AR thin-film optical coating.

    Prevents refractive Cycles shadow haze from darkening the 7-blade metal aperture iris or
    viewfinder optical prisms behind the curved AR meniscus glass!
    """
    if mat is None or not mat.node_tree:
        return mat
    nt = mat.node_tree
    nodes = nt.nodes
    links = nt.links
    bsdf = next((n for n in nodes if n.type == "BSDF_PRINCIPLED"), None)
    out = next((n for n in nodes if n.type == "OUTPUT_MATERIAL"), None)
    if bsdf is None or out is None:
        return mat

    # Ultra-clean crystal optical glass parameters + emerald/magenta Leica AR thin-film coating
    if "Base Color" in bsdf.inputs:
        for lnk in list(bsdf.inputs["Base Color"].links):
            links.remove(lnk)
        bsdf.inputs["Base Color"].default_value = (0.985, 0.995, 1.0, 1.0)
    if "Roughness" in bsdf.inputs:
        for lnk in list(bsdf.inputs["Roughness"].links):
            links.remove(lnk)
        bsdf.inputs["Roughness"].default_value = 0.004
    if "Transmission Weight" in bsdf.inputs:
        bsdf.inputs["Transmission Weight"].default_value = 0.99
    if "IOR" in bsdf.inputs:
        bsdf.inputs["IOR"].default_value = 1.52
    if "Specular IOR Level" in bsdf.inputs:
        bsdf.inputs["Specular IOR Level"].default_value = 0.36
    if "Coat Weight" in bsdf.inputs:
        bsdf.inputs["Coat Weight"].default_value = 0.85
    if "Coat Roughness" in bsdf.inputs:
        bsdf.inputs["Coat Roughness"].default_value = 0.005
    if "Thin Film Thickness" in bsdf.inputs:
        bsdf.inputs["Thin Film Thickness"].default_value = float(thin_film_nm)
    if "Thin Film IOR" in bsdf.inputs:
        bsdf.inputs["Thin Film IOR"].default_value = 1.38

    # Wire Is Shadow Ray -> Transparent BSDF so interior iris & optical baffles receive crisp real studio lighting!
    lp = nodes.new("ShaderNodeLightPath")
    lp.location = (620, 260)
    transp = nodes.new("ShaderNodeBsdfTransparent")
    transp.location = (620, 80)
    transp.inputs["Color"].default_value = (0.97, 0.99, 0.99, 1.0)
    mix_sh = nodes.new("ShaderNodeMixShader")
    mix_sh.location = (840, 80)
    out.location = (1060, 80)

    for lnk in list(out.inputs["Surface"].links):
        links.remove(lnk)
    links.new(lp.outputs["Is Shadow Ray"], mix_sh.inputs["Fac"])
    links.new(bsdf.outputs["BSDF"], mix_sh.inputs[1])
    links.new(transp.outputs["BSDF"], mix_sh.inputs[2])
    links.new(mix_sh.outputs["Shader"], out.inputs["Surface"])
    return mat


# ---------------------------------------------------------------------------
# Crisp Engraved Texture Generators (Smart PBR v3 — Zero Blotchy Chrome!)
# ---------------------------------------------------------------------------

def _compose_top_deck_engraved_maps(tex_dir: str, res_t: int = 1024) -> dict:
    """Compose crisp restrained satin-chrome top deck maps with `"PARALLAX M-50"` engraving."""
    import pbr_smart_materials as PSM  # noqa: PLC0415

    ao = np.full((res_t, res_t), 0.96, dtype=np.float32)
    curv = np.full((res_t, res_t), 0.50, dtype=np.float32)
    top_maps = PSM.compose_smart_pbr_maps("satin_chrome", {"ao": ao, "curvature": curv}, wear=0.18, grime=0.14, seed=77)
    # Crisp dark laser-engraved "PARALLAX M-50" in the open quiet chrome zone between HotShoe & Rewind
    top_maps = PSM.stamp_technical_decal(
        top_maps,
        kind="serial_text",
        uv_box=(0.575, 0.455, 0.775, 0.545),
        text="PARALLAX M-50",
        color=(0.07, 0.075, 0.085),
        opacity=0.95,
        wear_chipping=0.06,
        engrave_depth=-0.10,
    )
    return PSM.save_smart_pbr_set(top_maps, tex_dir, "m50_v2_top_deck", engine="roblox"), top_maps


def _compose_shutter_dial_maps(tex_dir: str, res_t: int = 512) -> dict:
    """Compose crisp matte-anodized-black shutter speed dial face with circular ticks & speed markings."""
    import pbr_smart_materials as PSM  # noqa: PLC0415

    yy, xx = np.mgrid[0:res_t, 0:res_t].astype(np.float32) / float(res_t)
    rr = np.hypot(xx - 0.5, yy - 0.5) * 2.0
    ao = np.clip(0.96 - 0.14 * np.clip(rr - 0.78, 0.0, 1.0) * 4.0, 0.78, 1.0).astype(np.float32)
    curv = np.clip(0.50 + 0.28 * np.exp(-((rr - 0.88) / 0.06) ** 2), 0.0, 1.0).astype(np.float32)

    dial_maps = PSM.compose_smart_pbr_maps(
        "matte_anodized_black", {"ao": ao, "curvature": curv}, wear=0.22, grime=0.14, seed=91
    )
    dial_maps = PSM.stamp_technical_decal(
        dial_maps,
        kind="scale_ring",
        uv_box=(0.06, 0.06, 0.94, 0.94),
        color=(0.94, 0.94, 0.92),
        opacity=0.96,
        wear_chipping=0.05,
        engrave_depth=-0.12,
        opts={"mode": "circular", "major_ticks": 12, "minor_per_major": 2},
    )
    dial_maps = PSM.stamp_technical_decal(
        dial_maps,
        kind="serial_text",
        uv_box=(0.22, 0.58, 0.78, 0.74),
        text="1000 500 250",
        color=(0.95, 0.95, 0.93),
        opacity=0.96,
        wear_chipping=0.04,
        engrave_depth=-0.10,
    )
    dial_maps = PSM.stamp_technical_decal(
        dial_maps,
        kind="serial_text",
        uv_box=(0.26, 0.30, 0.74, 0.45),
        text="125 60 30 B",
        color=(0.96, 0.62, 0.14),
        opacity=0.96,
        wear_chipping=0.04,
        engrave_depth=-0.10,
    )
    return PSM.save_smart_pbr_set(dial_maps, tex_dir, "m50_v2_shutter_dial", engine="roblox"), dial_maps


def _compose_lens_scale_maps(tex_dir: str, uv_per_m: float, y_mid_m: float, mount_y_m: float, lens_len_m: float, res_t: int = 1024):
    """Compose razor-sharp engraved f-stop & focus distance scale texture aligned right-side-up on exposed barrel bands."""
    import pbr_smart_materials as PSM  # noqa: PLC0415

    ao = np.full((res_t, res_t), 0.94, dtype=np.float32)
    curv = np.full((res_t, res_t), 0.50, dtype=np.float32)
    scale_maps = PSM.compose_smart_pbr_maps(
        "matte_anodized_black", {"ao": ao, "curvature": curv}, wear=0.22, grime=0.14, seed=55
    )

    def _y_frac_to_v(z_frac: float) -> float:
        y_world = mount_y_m - float(z_frac) * lens_len_m
        return float(np.clip(0.50 + (y_world - y_mid_m) * uv_per_m, 0.04, 0.96))

    # Rear exposed barrel band (0.13..0.225 * L): crisp white depth-of-field ticks & distance numerals
    v_r_hi = _y_frac_to_v(0.132)
    v_r_lo = _y_frac_to_v(0.222)
    v_rmid = 0.5 * (v_r_lo + v_r_hi)
    scale_maps = PSM.stamp_technical_decal(
        scale_maps,
        kind="scale_ring",
        uv_box=(0.04, min(v_r_lo, v_rmid), 0.96, max(v_r_lo, v_rmid)),
        color=(0.94, 0.94, 0.92),
        opacity=0.96,
        wear_chipping=0.06,
        engrave_depth=-0.12,
        opts={"mode": "linear", "major_ticks": 12, "minor_per_major": 4},
    )
    scale_maps = PSM.stamp_technical_decal(
        scale_maps,
        kind="serial_text",
        uv_box=(0.14, min(v_rmid, v_r_hi), 0.86, max(v_rmid, v_r_hi)),
        text="0.7  1  1.5  2  3  5  10",
        color=(0.96, 0.96, 0.94),
        opacity=0.96,
        wear_chipping=0.05,
        engrave_depth=-0.10,
    )

    # Mid exposed barrel band (0.568..0.632 * L): classic amber-orange cine f-stop scale!
    v_m_hi = _y_frac_to_v(0.568)
    v_m_lo = _y_frac_to_v(0.632)
    scale_maps = PSM.stamp_technical_decal(
        scale_maps,
        kind="serial_text",
        uv_box=(0.14, min(v_m_lo, v_m_hi), 0.86, max(v_m_lo, v_m_hi)),
        text="1.4  2  2.8  4  5.6  8  16",
        color=(0.98, 0.64, 0.14),
        opacity=0.98,
        wear_chipping=0.05,
        engrave_depth=-0.12,
    )
    return PSM.save_smart_pbr_set(scale_maps, tex_dir, "m50_v2_lens_scale", engine="roblox"), scale_maps


def _compose_multimaterial_pbr_probe(top_maps: dict, scale_maps: dict, dial_maps: dict) -> dict:
    """Assemble an honest 2x2 multi-material PBR probe (satin chrome + vulcanite + anodized lens + brass)
    representing the camera's actual material contrast for `craft_audit` surface storytelling."""
    import pbr_smart_materials as PSM  # noqa: PLC0415

    sz = 128
    yy, xx = np.mgrid[0:sz, 0:sz].astype(np.float32) / float(sz)
    ao_v = np.clip(0.55 + 0.45 * np.sin(math.pi * yy), 0.35, 1.0).astype(np.float32)
    curv_v = np.clip(0.48 + 0.22 * np.abs(2.0 * yy - 1.0) ** 2, 0.0, 1.0).astype(np.float32)
    vulc_maps = PSM.compose_smart_pbr_maps(
        "vulcanite_leatherette", {"ao": ao_v, "curvature": curv_v}, wear=0.22, grime=0.18, seed=101
    )

    def _down(arr, is_rgb=True):
        h, w = arr.shape[:2]
        ys = np.linspace(0, h - 1, sz).astype(np.int64)
        xs = np.linspace(0, w - 1, sz).astype(np.int64)
        return arr[np.ix_(ys, xs)] if not is_rgb else arr[np.ix_(ys, xs, np.arange(3))]

    alb = np.zeros((sz * 2, sz * 2, 3), dtype=np.float32)
    rgh = np.zeros((sz * 2, sz * 2), dtype=np.float32)
    nrm = np.zeros((sz * 2, sz * 2, 3), dtype=np.float32)
    quads = (
        (0, 0, top_maps),
        (0, sz, vulc_maps),
        (sz, 0, scale_maps),
        (sz, sz, dial_maps),
    )
    for y0, x0, mp in quads:
        alb[y0 : y0 + sz, x0 : x0 + sz] = _down(mp["albedo"], is_rgb=True)
        rgh[y0 : y0 + sz, x0 : x0 + sz] = _down(mp["roughness"], is_rgb=False)
        nrm[y0 : y0 + sz, x0 : x0 + sz] = _down(mp["normal"], is_rgb=True)
    return {
        "albedo_rgb": alb,
        "roughness": rgh,
        "normal_rgb": nrm,
        "source": "composed_4mat_camera_smart_pbr_v3",
    }


# ---------------------------------------------------------------------------
# Main Builder: Vintage Cine-Rangefinder Camera v2
# ---------------------------------------------------------------------------

def build_cine_rangefinder(
    out_dir: str | None = None,
    render_sheet_path: str | None = None,
    render_diag_path: str | None = None,
    cycles_samples: int = 36,
    panel_res: int = 768,
) -> dict:
    """Build Gauntlet Model #2 v2 (Vintage Cine-Rangefinder Camera & 50mm f/1.4 Prime Lens) in Blender 5.2."""
    import blueprint_guide as BG  # noqa: PLC0415
    import bpy  # noqa: PLC0415
    import craft_audit as CA  # noqa: PLC0415
    import maquette as MQ  # noqa: PLC0415
    import pbr_smart_materials as PSM  # noqa: PLC0415
    import rbx_functional_kits as RFK  # noqa: PLC0415
    import rbx_lookdev as LD  # noqa: PLC0415
    import topo_audit as TA  # noqa: PLC0415
    import uv_autoseam as UVA  # noqa: PLC0415

    bpy.ops.wm.read_factory_settings(use_empty=True)
    sc = bpy.context.scene
    sc.unit_settings.system = "METRIC"
    sc.unit_settings.scale_length = 1.0

    col = bpy.data.collections.new("Parallax_M50_Cine_Rangefinder_v2")
    sc.collection.children.link(col)
    parts = []
    cad_retopo_reports = {}

    tex_dir = os.path.join(out_dir, "flow2_rangefinder_v2_pbr") if out_dir else tempfile.mkdtemp(prefix="parallax_f2_v2_pbr_")
    os.makedirs(tex_dir, exist_ok=True)

    # ------------------------------------------------------------------
    # 1. CAD-Retopologized Rounded Stadium Chassis (`cad_retopo.retopo_cad` v2)
    #    Exact 0.6 mm physical shadow gaps between baseplate, leatherette body & top deck!
    # ------------------------------------------------------------------
    baseplate, rep_base = _make_rounded_chassis_cad_retopo(
        "M50_Chrome_Baseplate",
        width_mm=138.0,
        depth_mm=34.5,
        height_mm=10.5,
        corner_r_mm=15.0,
        center_mm=(0.0, 0.0, 5.25),
        subdiv_x=0,
        collection=col,
    )
    cad_retopo_reports["baseplate"] = rep_base["audit"]
    _assign_metric_box_uvs(baseplate, uv_per_meter=6.5, clamp_01=True)
    baseplate["blueprint_tier"] = "primary"
    PSM.apply_smart_material(baseplate, "satin_chrome", wear=0.18, grime=0.14, name="M50_BaseSatinChrome")
    parts.append(baseplate)

    # Central Vulcanite Leatherette Body Wrap (Z: 11.1 .. 60.9 mm -> exact 0.6 mm shadow gaps!)
    body, rep_body = _make_rounded_chassis_cad_retopo(
        "M50_Leatherette_Body",
        width_mm=137.2,
        depth_mm=34.0,
        height_mm=49.8,
        corner_r_mm=14.6,
        center_mm=(0.0, 0.0, 36.0),
        subdiv_x=4,
        collection=col,
    )
    cad_retopo_reports["body"] = rep_body["audit"]
    # Exact 1:1 metric cylindrical wrap (`u_span = perimeter / height`, seam hidden on rear +Y!)
    leather_uv_res = UVA.cylindrical_metric_uv(body, axis="Z", seam_angle_rad=0.5 * math.pi)
    MQ.enforce_sharp_seams(body, sharp_deg=30.0, weighted_normal=True)
    body["blueprint_tier"] = "primary"
    vulcanite_cfg = {
        "base_preset": "vulcanite_leatherette",
        "name": "m50_vulcanite_pebble",
        "micro_grain_scale": 76.0,  # ~0.65 mm crisp circular Leica vulcanite pebbles on 50 mm tall body!
        "bump_strength": 0.34,
    }
    PSM.apply_smart_material(
        body,
        vulcanite_cfg,
        wear=0.22,
        grime=0.18,
        name="M50_VulcaniteLeatherette",
        brush_mode="uv",
    )
    parts.append(body)

    # Upper Satin-Chrome Top Deck Housing (Z: 61.5 .. 81.5 mm -> exact 0.6 mm shadow gap above leatherette!)
    top_deck, rep_top = _make_rounded_chassis_cad_retopo(
        "M50_Chrome_TopDeck",
        width_mm=138.0,
        depth_mm=34.5,
        height_mm=20.0,
        corner_r_mm=15.0,
        center_mm=(0.0, 0.0, 71.5),
        subdiv_x=0,
        collection=col,
    )
    cad_retopo_reports["top_deck"] = rep_top["audit"]
    _assign_top_deck_metric_uvs(top_deck, width_m=0.138)
    top_deck["blueprint_tier"] = "primary"
    saved_top, top_maps_arr = _compose_top_deck_engraved_maps(tex_dir, res_t=1024)
    PSM.apply_smart_material(
        top_deck,
        "satin_chrome",
        baked_paths=saved_top["files"],
        wear=0.18,
        grime=0.14,
        name="M50_TopDeckSatinChrome",
    )
    parts.append(top_deck)

    # ------------------------------------------------------------------
    # 2. Wave 3 Precision Optical Prime Lens Assembly (`build_optical_lens_assembly`)
    # ------------------------------------------------------------------
    lens_cx_m = -0.002
    lens_mount_y_m = -0.01735
    lens_cz_m = 0.0360
    lens_len_mm = 46.0
    lens_dia_mm = 54.0

    lens_kit = RFK.build_optical_lens_assembly(
        "M50_PrimeLens",
        mount_center=(lens_cx_m, lens_mount_y_m, lens_cz_m),
        axis="-Y",
        barrel_diameter_mm=lens_dia_mm,
        barrel_length_mm=lens_len_mm,
        include_iris=True,
        include_hood=False,
        collection=col,
    )

    uv_per_m_sc, y_mid_sc = _assign_lens_scale_uvs(
        lens_kit["scale_ring"],
        center_xz_m=(lens_cx_m, lens_cz_m),
        y_front_m=lens_mount_y_m - 0.835 * (lens_len_mm * MM_TO_M),
        y_rear_m=lens_mount_y_m - 0.115 * (lens_len_mm * MM_TO_M),
    )
    saved_scale, scale_maps_arr = _compose_lens_scale_maps(
        tex_dir,
        uv_per_m=uv_per_m_sc,
        y_mid_m=y_mid_sc,
        mount_y_m=lens_mount_y_m,
        lens_len_m=lens_len_mm * MM_TO_M,
        res_t=1024,
    )

    PSM.apply_smart_material(
        lens_kit["mount_ring"], "satin_chrome", wear=0.18, grime=0.14, name="M50_BayonetSatinChrome", brush_mode="radial_lathe"
    )
    PSM.apply_smart_material(
        lens_kit["scale_ring"],
        "matte_anodized_black",
        baked_paths=saved_scale["files"],
        wear=0.22,
        grime=0.15,
        name="M50_EngravedScaleBarrel",
    )
    PSM.apply_smart_material(
        lens_kit["focus_ring"], "matte_anodized_black", wear=0.24, grime=0.16, name="M50_FocusKnurlAnodized", brush_mode="radial_lathe"
    )
    PSM.apply_smart_material(
        lens_kit["aperture_ring"], "matte_anodized_black", wear=0.24, grime=0.16, name="M50_ApertureKnurlAnodized", brush_mode="radial_lathe"
    )
    PSM.apply_smart_material(
        lens_kit["filter_bezel"], "matte_anodized_black", wear=0.22, grime=0.15, name="M50_FilterBezelAnodized", brush_mode="radial_lathe"
    )
    PSM.apply_optical_baffle_material(lens_kit["optical_baffle"], name="M50_LensOpticalBaffle")

    if lens_kit["iris"] is not None:
        iris_cfg = {
            "base_preset": "matte_anodized_black",
            "name": "m50_iris_blued_steel",
            "base_color": (0.14, 0.16, 0.19),
            "metallic": 0.92,
            "roughness": 0.28,
            "wear_color": (0.62, 0.65, 0.70),
        }
        PSM.apply_smart_material(
            lens_kit["iris"], iris_cfg, wear=0.16, grime=0.08, name="M50_ApertureIrisSteel", brush_mode="radial_lathe"
        )

    front_glass_mat = PSM.apply_smart_material(
        lens_kit["front_glass"], "ar_optical_glass", wear=0.04, grime=0.02, name="M50_FrontARMeniscus"
    )
    _enhance_ar_glass_cycles_clarity(front_glass_mat, thin_film_nm=415.0)

    chrome_ring = _make_chrome_lens_accent_ring(
        "M50_Lens_ChromeAccentRing",
        center_m=(lens_cx_m, lens_mount_y_m, lens_cz_m),
        r_in_mm=0.5 * lens_dia_mm * 0.965,
        r_out_mm=0.5 * lens_dia_mm * 1.005,
        y0_m=lens_mount_y_m - 0.222 * (lens_len_mm * MM_TO_M),
        y1_m=lens_mount_y_m - 0.244 * (lens_len_mm * MM_TO_M),
        collection=col,
    )
    PSM.apply_smart_material(
        chrome_ring, "satin_chrome", wear=0.16, grime=0.12, name="M50_LensChromeAccent", brush_mode="radial_lathe"
    )

    parts.extend(lens_kit["objects"])
    parts.append(chrome_ring)

    # ------------------------------------------------------------------
    # 3. Wave 3 Camera Top Controls (`build_camera_top_controls`)
    # ------------------------------------------------------------------
    top_kit = RFK.build_camera_top_controls(
        "M50_TopControls",
        deck_top_z_m=0.0815,
        deck_front_y_m=-0.0174,
        width_mm=138.0,
        collection=col,
    )

    # Rebuild the 3 optical prism interiors as clean 1-seg beveled slabs strictly in front of top_deck (-17.25mm)
    # and behind the curved AR glass -> 0 clipping, 0 flat_waste, 0 hubs, deep dark prism optics!
    for win_dict in (
        top_kit["viewfinder"],
        top_kit["rangefinder_windows"]["illumination"],
        top_kit["rangefinder_windows"]["secondary"],
    ):
        _rebuild_clean_window_baffle_slab(win_dict["interior"], y_back_m=-0.01730, y_front_m=-0.01780)
        PSM.apply_optical_baffle_material(win_dict["interior"], name=f"{win_dict['interior'].name}_Baffle")
        PSM.apply_smart_material(
            win_dict["bezel"], "satin_chrome", wear=0.18, grime=0.14, name=f"{win_dict['bezel'].name}_Chrome"
        )
        _assign_metric_box_uvs(win_dict["glass"], uv_per_meter=6.5, clamp_01=True)
        w_glass_mat = PSM.apply_smart_material(
            win_dict["glass"], "ar_optical_glass", wear=0.04, grime=0.02, name=f"{win_dict['glass'].name}_ARGlass"
        )
        _enhance_ar_glass_cycles_clarity(w_glass_mat, thin_film_nm=390.0)

    PSM.apply_smart_material(
        top_kit["hot_shoe"]["frame"], "satin_chrome", wear=0.18, grime=0.14, name="M50_HotShoeChrome"
    )
    PSM.apply_smart_material(
        top_kit["hot_shoe"]["contact"], "hammered_brass", wear=0.22, grime=0.12, name="M50_HotShoeBrass"
    )

    PSM.apply_smart_material(
        top_kit["shutter_dial"]["collar"],
        "satin_chrome",
        wear=0.18,
        grime=0.14,
        name="M50_DialCollarChrome",
        brush_mode="radial_lathe",
    )
    PSM.apply_smart_material(
        top_kit["shutter_dial"]["knurl"],
        "matte_anodized_black",
        wear=0.24,
        grime=0.16,
        name="M50_DialKnurlBlack",
        brush_mode="radial_lathe",
    )
    dial_cap = top_kit["shutter_dial"]["cap"]
    _assign_shutter_dial_cap_uvs(dial_cap)
    saved_dial, dial_maps_arr = _compose_shutter_dial_maps(tex_dir, res_t=512)
    PSM.apply_smart_material(
        dial_cap,
        "matte_anodized_black",
        baked_paths=saved_dial["files"],
        wear=0.20,
        grime=0.14,
        name="M50_ShutterDialFace",
    )

    PSM.apply_smart_material(
        top_kit["advance_lever"]["hub"], "satin_chrome", wear=0.18, grime=0.14, name="M50_AdvanceHubChrome", brush_mode="radial_lathe"
    )
    PSM.apply_smart_material(
        top_kit["advance_lever"]["lever"], "satin_chrome", wear=0.18, grime=0.14, name="M50_AdvanceLeverChrome"
    )
    PSM.apply_smart_material(
        top_kit["advance_lever"]["tip"], vulcanite_cfg, wear=0.20, grime=0.16, name="M50_AdvanceTipGrip", brush_mode="uv"
    )
    PSM.apply_smart_material(
        top_kit["shutter_button"], "hammered_brass", wear=0.22, grime=0.12, name="M50_SoftReleaseBrass"
    )

    PSM.apply_smart_material(
        top_kit["rewind_knob"]["base"], "satin_chrome", wear=0.18, grime=0.14, name="M50_RewindBaseChrome", brush_mode="radial_lathe"
    )
    PSM.apply_smart_material(
        top_kit["rewind_knob"]["knob"], "satin_chrome", wear=0.18, grime=0.14, name="M50_RewindKnobChrome", brush_mode="radial_lathe"
    )
    PSM.apply_smart_material(
        top_kit["rewind_knob"]["crank"], "satin_chrome", wear=0.18, grime=0.14, name="M50_RewindCrankChrome"
    )

    for lug_o in top_kit["strap_lugs"]:
        PSM.apply_smart_material(lug_o, "satin_chrome", wear=0.20, grime=0.14, name=f"{lug_o.name}_Chrome")

    parts.extend(top_kit["objects"])

    bpy.context.view_layer.update()

    # Final 100% UV sharp/seam sync check across every part
    for o in parts:
        MQ.enforce_sharp_seams(o, sharp_deg=30.0, weighted_normal=True)

    # ------------------------------------------------------------------
    # 4. Full Verification: topo_audit + craft_audit v2 + blueprint_guide
    # ------------------------------------------------------------------
    total_tris = 0
    total_ngons = 0
    total_slivers = 0
    min_sync = 1.0
    quad_rates = []
    failed_parts = {}
    for o in parts:
        aud = TA.audit_object(o, profile="hardsurface", sharp_deg=30.0, unit_scale="meters")
        total_tris += int(aud["counts"]["tris"])
        total_ngons += int(aud["arity"]["ngons"])
        total_slivers += int(aud["slivers"]["count"])
        min_sync = min(min_sync, float(aud["sharp_seam"]["sync_rate"]))
        quad_rates.append(float(aud["arity"]["quad_rate"]))
        if not aud["pass"]:
            failed_parts[o.name] = aud["issues"]

    topo_summary = {
        "pass": (
            len(failed_parts) == 0
            and total_ngons == 0
            and (total_slivers / max(total_tris, 1)) < 0.005
            and min_sync >= 0.999
        ),
        "part_count": len(parts),
        "passed_parts": len(parts) - len(failed_parts),
        "total_tris": total_tris,
        "total_ngons": total_ngons,
        "total_slivers": total_slivers,
        "sliver_share": round(total_slivers / max(total_tris, 1), 6),
        "mean_quad_rate": round(float(np.mean(quad_rates)) if quad_rates else 0.0, 4),
        "min_sharp_seam_sync": round(min_sync, 6),
        "failed_parts": failed_parts,
    }

    pbr_probe = _compose_multimaterial_pbr_probe(top_maps_arr, scale_maps_arr, dial_maps_arr)
    craft_res = CA.audit_asset_craft(parts, pbr_maps=pbr_probe, unit_scale="meters", profile="hardsurface")
    bp_props = BG.validate_asset_proportions(parts, "camera", unit_scale="meters")
    bp_rest = BG.measure_detail_rest_ratio(parts)

    # Setup Marmoset-grade AgX HDRI Studio Lookdev Rig (without turntable floor in saved .blend!)
    lo, hi = MQ._scene_bounds(parts)
    ext = hi - lo
    rig_info = LD.setup_studio_hdri_rig(
        sc,
        preset="dark_showcase",
        exposure=0.10,
        bg_strength=1.15,
        floor_z=float(lo.z) - 0.0005,
        target_radius=max(0.10, float(ext.length) * 0.55),
        turntable_floor=False,
    )

    # Remove any lookdev helper meshes (e.g. Lookdev_Studio_Floor) before saving clean exportable .blend
    for lo_obj in list(bpy.data.objects):
        if lo_obj.type == "MESH" and (
            "Lookdev" in lo_obj.name or "Studio_Floor" in lo_obj.name or lo_obj.get("rbx_lookdev_rig")
        ):
            d_me = lo_obj.data
            bpy.data.objects.remove(lo_obj, do_unlink=True)
            if d_me and d_me.users == 0:
                bpy.data.meshes.remove(d_me)

    blend_path = None
    if out_dir:
        os.makedirs(out_dir, exist_ok=True)
        blend_path = os.path.join(out_dir, "flow2_cine_rangefinder.blend")
        bpy.ops.wm.save_as_mainfile(filepath=blend_path)

    sheet_out = None
    if render_sheet_path:
        sheet_out = render_flow2_camera_showcase(
            parts,
            out_path=render_sheet_path,
            topo_summary=topo_summary,
            craft_res=craft_res,
            leather_uv_res=leather_uv_res,
            bp_props=bp_props,
            cycles_samples=cycles_samples,
            panel_res=panel_res,
        )

    diag_out = None
    if render_diag_path:
        import visual_critic as VC  # noqa: PLC0415

        diag_res = VC.render_diagnostic_strip(
            parts,
            out_path=render_diag_path,
            res=384,
            samples=max(20, int(cycles_samples)),
            cam_dir=(0.95, -1.55, 0.42),
            title="PARALLAX M-50 VINTAGE CINE-RANGEFINDER V2 - WAVE 3 KITS + SMART PBR V3",
        )
        diag_out = diag_res["out_path"]

    return {
        "asset": "Parallax M-50 Vintage Cine Rangefinder Camera v2",
        "flow": "Flow 2",
        "objects": parts,
        "cad_retopo_parts": list(cad_retopo_reports.keys()),
        "leatherette_uv": leather_uv_res,
        "topo_audit": topo_summary,
        "craft_audit": craft_res,
        "blueprint_proportions": bp_props,
        "blueprint_rest_ratio": bp_rest,
        "lookdev": {
            "preset": rig_info["preset"],
            "view_transform": rig_info["view_transform"],
            "hdri_source": rig_info["hdri_source"],
        },
        "blend_path": blend_path,
        "sheet_path": sheet_out,
        "diag_path": diag_out,
    }


# ---------------------------------------------------------------------------
# Studio Showcase Sheet Renderer (Hero 3/4 + Quad Wireframe + Lens Macro + Top Controls Macro)
# ---------------------------------------------------------------------------

def _load_rgba_topdown(path: str) -> np.ndarray:
    try:
        from PIL import Image  # type: ignore  # noqa: PLC0415

        with Image.open(path) as im:
            return np.asarray(im.convert("RGBA"), dtype=np.float32) / 255.0
    except Exception:
        import bpy  # noqa: PLC0415

        img = bpy.data.images.load(os.path.abspath(path), check_existing=False)
        try:
            w, h = int(img.size[0]), int(img.size[1])
            buf = np.empty(w * h * 4, dtype=np.float32)
            img.pixels.foreach_get(buf)
            return buf.reshape(h, w, 4)[::-1].copy()
        finally:
            bpy.data.images.remove(img)


def _save_rgba_topdown(path: str, rgba: np.ndarray) -> str:
    abs_p = os.path.abspath(path)
    os.makedirs(os.path.dirname(abs_p), exist_ok=True)
    u8 = np.clip(np.rint(rgba * 255.0), 0, 255).astype(np.uint8)
    try:
        from PIL import Image  # type: ignore  # noqa: PLC0415

        Image.fromarray(u8, mode="RGBA").save(abs_p, format="PNG", compress_level=2)
        return abs_p
    except Exception:
        import pbr_smart_materials as PSM  # noqa: PLC0415

        return PSM._write_png_u8(abs_p, u8)


def render_flow2_camera_showcase(
    objs,
    out_path: str,
    topo_summary: dict,
    craft_res: dict,
    leather_uv_res: dict,
    bp_props: dict,
    cycles_samples: int = 36,
    panel_res: int = 768,
) -> str:
    """Render a 2x2 museum-grade showcase PNG:
      Top-Left:     AgX HDRI Cycles Beauty 3/4 Hero
      Top-Right:    Clean All-Quad Wireframe over Clay
      Bottom-Left:  Macro Close-Up: AR Meniscus Lens, 7-Blade Iris & 1:1 Vulcanite Pebbles
      Bottom-Right: Macro Close-Up: Satin-Chrome Top Deck, Engraved Dial, Hot-Shoe & Controls
    """
    import bpy  # noqa: PLC0415
    import game_fidelity as GF  # noqa: PLC0415
    import rbx_lookdev as LD  # noqa: PLC0415
    from mathutils import Vector  # noqa: PLC0415

    sc = bpy.context.scene

    pts = [o.matrix_world @ Vector(c) for o in objs for c in o.bound_box]
    lo = Vector((min(p.x for p in pts), min(p.y for p in pts), min(p.z for p in pts)))
    hi = Vector((max(p.x for p in pts), max(p.y for p in pts), max(p.z for p in pts)))
    center = 0.5 * (lo + hi)
    radius = max(0.5 * (hi - lo).length, 0.06)

    LD.setup_studio_hdri_rig(
        sc,
        preset="dark_showcase",
        exposure=0.14,
        bg_strength=1.18,
        turntable_floor=True,
        floor_z=float(lo.z) - 0.0005,
        target_radius=float(radius),
        camera_backdrop=True,
    )
    front_soft = LD._create_studio_area_light(
        sc,
        name="Lookdev_Cam_FrontSoft",
        location=(center.x - 1.5 * radius, center.y - 2.6 * radius, center.z + 1.15 * radius),
        target=(center.x, center.y, center.z),
        energy=1.6,
        color=(0.94, 0.97, 1.0),
        size=0.35,
        size_y=0.22,
    )
    rim_top = LD._create_studio_area_light(
        sc,
        name="Lookdev_Cam_TopStrip",
        location=(center.x + 0.9 * radius, center.y - 1.2 * radius, center.z + 2.4 * radius),
        target=(center.x, center.y, center.z + 0.025),
        energy=2.2,
        color=(1.0, 0.96, 0.90),
        size=0.45,
        size_y=0.14,
    )

    cam_data = bpy.data.cameras.new("_Flow2ShowcaseCam")
    cam = bpy.data.objects.new("_Flow2ShowcaseCam", cam_data)
    sc.collection.objects.link(cam)
    sc.camera = cam
    cam.data.clip_start = 0.002
    cam.data.clip_end = 50.0

    sc.render.engine = "CYCLES"
    sc.cycles.device = "CPU"
    sc.cycles.samples = int(cycles_samples)
    sc.cycles.use_adaptive_sampling = True
    if hasattr(sc.cycles, "use_denoising"):
        sc.cycles.use_denoising = True
    sc.cycles.max_bounces = 10
    sc.cycles.diffuse_bounces = 3
    sc.cycles.glossy_bounces = 5
    sc.cycles.transmission_bounces = 8
    sc.cycles.transparent_max_bounces = 8
    if hasattr(sc.cycles, "caustics_reflective"):
        sc.cycles.caustics_reflective = False
    if hasattr(sc.cycles, "caustics_refractive"):
        sc.cycles.caustics_refractive = False
    sc.render.resolution_x = int(panel_res)
    sc.render.resolution_y = int(panel_res)
    sc.render.film_transparent = False

    def _aim_cam(loc_v: Vector, tgt_v: Vector, lens_mm: float = 68.0):
        cam.data.lens = float(lens_mm)
        cam.location = loc_v
        cam.rotation_euler = (tgt_v - loc_v).to_track_quat("-Z", "Y").to_euler()

    tmp_dir = tempfile.mkdtemp(prefix="parallax_flow2_render_")
    p_hero = os.path.join(tmp_dir, "hero_34.png")
    p_wire = os.path.join(tmp_dir, "wire_34.png")
    p_macro_lens = os.path.join(tmp_dir, "macro_lens.png")
    p_macro_top = os.path.join(tmp_dir, "macro_top.png")

    # 1. Hero 3/4 Beauty
    hero_tgt = Vector((0.0, -0.020, 0.044))
    hero_dir = Vector((0.92, -1.65, 0.56)).normalized()
    hero_loc = hero_tgt + hero_dir * (radius * 3.15)
    _aim_cam(hero_loc, hero_tgt, lens_mm=65.0)
    sc.render.filepath = p_hero
    bpy.ops.render.render(write_still=True)

    # 2. Macro Close-up: Optical Lens + AR Glass + 7-Blade Iris + 1:1 Vulcanite Leatherette Pebbles
    lens_tgt = Vector((0.008, -0.042, 0.036))
    lens_dir = Vector((0.46, -1.55, 0.22)).normalized()
    _aim_cam(lens_tgt + lens_dir * 0.165, lens_tgt, lens_mm=85.0)
    sc.render.filepath = p_macro_lens
    bpy.ops.render.render(write_still=True)

    # 3. Macro Close-up: Full Top Deck Controls (Advance Lever, Brass Button, Dial, Hot-Shoe, M-50, Rewind Crank)
    top_tgt = Vector((-0.005, -0.004, 0.078))
    top_dir = Vector((-0.24, -0.92, 1.24)).normalized()
    _aim_cam(top_tgt + top_dir * 0.240, top_tgt, lens_mm=72.0)
    sc.render.filepath = p_macro_top
    bpy.ops.render.render(write_still=True)

    # 4. Clean Quad Wireframe over Clay (exact Hero 3/4 angle)
    _aim_cam(hero_loc, hero_tgt, lens_mm=65.0)
    floor_obj = bpy.data.objects.get("Lookdev_Studio_Floor")
    if floor_obj is not None:
        floor_obj.hide_render = True

    wire_objs = []
    orig_colors = {}
    for o in objs:
        orig_colors[o] = tuple(o.color)
        o.color = (0.76, 0.79, 0.83, 1.0)
        wo = o.copy()
        wo.data = o.data.copy()
        wo.name = f"_wf_{o.name}"
        sc.collection.objects.link(wo)
        wo.modifiers.clear()
        wfm = wo.modifiers.new("_wf", "WIREFRAME")
        wfm.thickness = max(0.00018, radius * 0.0022)
        wfm.offset = 0.00025
        wfm.use_replace = True
        wfm.use_boundary = True
        wfm.use_even_offset = True
        wo.color = (0.04, 0.06, 0.10, 1.0)
        wire_objs.append(wo)

    sc.render.engine = "BLENDER_WORKBENCH"
    sc.view_settings.view_transform = "Standard"
    sc.view_settings.exposure = 0.0
    if sc.world and sc.world.node_tree:
        for n in sc.world.node_tree.nodes:
            if n.type == "BACKGROUND":
                n.inputs[0].default_value = (0.11, 0.13, 0.16, 1.0)
                n.inputs[1].default_value = 1.0
    sh = sc.display.shading
    sh.light = "STUDIO"
    sh.color_type = "OBJECT"
    sh.show_cavity = True
    sh.cavity_type = "BOTH"
    sh.show_object_outline = True

    sc.render.filepath = p_wire
    bpy.ops.render.render(write_still=True)

    if floor_obj is not None:
        floor_obj.hide_render = False
    for o in objs:
        o.color = orig_colors[o]
    for tmp_o in (*wire_objs, cam, front_soft, rim_top):
        d = tmp_o.data
        bpy.data.objects.remove(tmp_o, do_unlink=True)
        if isinstance(d, bpy.types.Mesh) and d.users == 0:
            bpy.data.meshes.remove(d)
        elif isinstance(d, bpy.types.Camera) and d.users == 0:
            bpy.data.cameras.remove(d)
        elif isinstance(d, bpy.types.Light) and d.users == 0:
            bpy.data.lights.remove(d)

    im_hero = _load_rgba_topdown(p_hero)
    im_wire = _load_rgba_topdown(p_wire)
    im_lens = _load_rgba_topdown(p_macro_lens)
    im_top = _load_rgba_topdown(p_macro_top)

    gap = 12
    header_h = 56
    footer_h = 84
    pw = int(im_hero.shape[1])
    ph = int(im_hero.shape[0])
    total_w = pw * 2 + gap * 3
    total_h = header_h + gap + ph * 2 + gap * 2 + footer_h

    canvas = np.zeros((total_h, total_w, 4), dtype=np.float32)
    canvas[:, :, 0] = 0.068
    canvas[:, :, 1] = 0.076
    canvas[:, :, 2] = 0.094
    canvas[:, :, 3] = 1.0

    GF._draw_text_rgb(
        canvas[:, :, :3],
        gap + 6,
        16,
        "PARALLAX GAUNTLET 2 V2 - VINTAGE CINE-RANGEFINDER CAMERA M-50 (WAVE 3 KITS + SMART PBR V3)",
        color=(0.96, 0.98, 1.0),
        scale=2,
    )

    panels = [
        (0, 0, im_hero, "AGX HDRI CYCLES BEAUTY 3/4 (SATIN CHROME + VULCANITE)"),
        (0, 1, im_wire, "CLEAN ALL-QUAD WIREFRAME OVER CLAY (CAD RETOPO + KITS)"),
        (1, 0, im_lens, "MACRO: AR MENISCUS GLASS, 7-BLADE IRIS + 1:1 VULCANITE"),
        (1, 1, im_top, "MACRO: TOP DECK CONTROLS, ENGRAVED DIAL + HOT-SHOE"),
    ]
    for row, col_i, img, label in panels:
        y0 = header_h + gap + row * (ph + gap)
        x0 = gap + col_i * (pw + gap)
        canvas[y0 : y0 + ph, x0 : x0 + pw] = img
        canvas[y0 + 10 : y0 + 40, x0 + 10 : x0 + min(pw - 10, 710), :3] *= 0.24
        GF._draw_text_rgb(canvas[:, :, :3], x0 + 18, y0 + 18, label, color=(0.94, 0.97, 1.0), scale=2)

    fy = header_h + gap + ph * 2 + gap * 2 + 10
    l_p90 = leather_uv_res.get("distortion", {}).get("p90_stretch", 1.0)
    t_line = (
        f"TOPO AUDIT: {'PASS' if topo_summary['pass'] else 'FAIL'} "
        f"({topo_summary['passed_parts']}/{topo_summary['part_count']} PARTS) | "
        f"TRIS: {topo_summary['total_tris']} | "
        f"QUADS: {topo_summary['mean_quad_rate'] * 100:.1f}% | "
        f"NGONS: {topo_summary['total_ngons']} | "
        f"SLIVERS: {topo_summary['sliver_share'] * 100:.2f}% | "
        f"LEATHER UV P90: {l_p90:.2f}X"
    )
    GF._draw_text_rgb(canvas[:, :, :3], gap + 6, fy, t_line, color=(0.35, 0.94, 0.62), scale=2)

    p_scores = craft_res.get("pillars", {})
    d_scores = craft_res.get("diagnostics", {})
    uv_s = d_scores.get("uv_distortion", {}).get("score", 100.0)
    bp_tag = "PASS" if bp_props.get("pass") else "FAIL"
    c_line = (
        f"CRAFT V2: {craft_res['grade']} ({craft_res['craft_score']:.1f}/100) | "
        f"WF:{p_scores.get('wireframe_rhythm', {}).get('score', 0):.0f} "
        f"BEV:{p_scores.get('bevel_hierarchy', {}).get('score', 0):.0f} "
        f"JNC:{p_scores.get('junction_craft', {}).get('score', 0):.0f} "
        f"PBR:{p_scores.get('surface_storytelling', {}).get('score', 0):.0f} "
        f"SIL:{p_scores.get('silhouette_massing', {}).get('score', 0):.0f} | "
        f"UV:{uv_s:.0f} | BLUEPRINT CAMERA:{bp_tag}"
    )
    GF._draw_text_rgb(canvas[:, :, :3], gap + 6, fy + 30, c_line, color=(0.98, 0.86, 0.42), scale=2)

    return _save_rgba_topdown(out_path, canvas)


def main(argv=None):
    args = argv if argv is not None else (sys.argv[sys.argv.index("--") + 1 :] if "--" in sys.argv else [])
    out_d = None
    sheet_path = None
    diag_path = None
    samples = 36
    panel_res = 768

    i = 0
    while i < len(args):
        if args[i] == "--sheet" and i + 1 < len(args):
            sheet_path = args[i + 1]
            i += 2
        elif args[i] == "--diag" and i + 1 < len(args):
            diag_path = args[i + 1]
            i += 2
        elif args[i] == "--samples" and i + 1 < len(args):
            samples = int(args[i + 1])
            i += 2
        elif args[i] == "--res" and i + 1 < len(args):
            panel_res = int(args[i + 1])
            i += 2
        elif args[i] == "--out-dir" and i + 1 < len(args):
            out_d = args[i + 1]
            i += 2
        elif not args[i].startswith("--") and out_d is None:
            out_d = args[i]
            i += 1
        else:
            i += 1

    res = build_cine_rangefinder(
        out_dir=out_d,
        render_sheet_path=sheet_path,
        render_diag_path=diag_path,
        cycles_samples=samples,
        panel_res=panel_res,
    )
    diag_map = res["craft_audit"].get("diagnostics", {})
    payload = {
        "asset": res["asset"],
        "cad_retopo_parts": res["cad_retopo_parts"],
        "topo_audit": res["topo_audit"],
        "craft_score": res["craft_audit"]["craft_score"],
        "grade": res["craft_audit"]["grade"],
        "pillars": {k: v.get("score") for k, v in res["craft_audit"].get("pillars", {}).items()},
        "uv_distortion": {
            "score": diag_map.get("uv_distortion", {}).get("score"),
            "p90_stretch": diag_map.get("uv_distortion", {}).get("p90_stretch"),
            "stretched_area_share": diag_map.get("uv_distortion", {}).get("stretched_area_share"),
        },
        "leatherette_uv_p90": res["leatherette_uv"].get("distortion", {}).get("p90_stretch"),
        "blueprint_proportions": {
            "pass": res["blueprint_proportions"]["pass"],
            "score": res["blueprint_proportions"]["score"],
            "dimensions_mm": res["blueprint_proportions"]["dimensions_mm"],
        },
        "anti_ai_tells": res["craft_audit"].get("anti_ai_tells", []),
        "lookdev": res["lookdev"],
        "blend_path": res["blend_path"],
        "sheet_path": res["sheet_path"],
        "diag_path": res["diag_path"],
    }
    print("GAUNTLET_FLOW2 " + json.dumps(payload, default=str))
    if not res["topo_audit"]["pass"]:
        sys.exit(1)


if __name__ == "__main__":
    main()
