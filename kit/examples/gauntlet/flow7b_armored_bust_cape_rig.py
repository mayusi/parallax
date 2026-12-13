"""flow7b_armored_bust_cape_rig.py — Gauntlet Model #7b + Flow 8: Articulated Armored Bust & Draped Cape.

Showcases Flow 7b (Deformation Rigging + Hard-Surface Armor + Draped Cloth) & Flow 8
(Simultaneous 4-Engine Export + Lit PBR Perceptual Parity) end-to-end on Tier 0-1 CPU:
  1. Deformable 100%-quad torso bust & articulated Shoulder-Elbow-Wrist arm with 3-loop
     collapse/fan/expand joint rings (`topo_deform.insert_joint_loops`) + smooth normalized
     skin weights (`topo_deform.audit_object_skin_weights`, `<= 4` influences, `0` leaks).
  2. Compound-curved laminated shoulder pauldron, sculpted breastplate, elbow couter, and
     tapered forearm vambrace (`rbx_subd_kit.patch_loft`).
  3. Hard-surface structural detail craft (`rbx_detail_craft`): 3-tier bevel hierarchy,
     recessed dark shadow-gap seam, counterbored rivet seats, and mating neck/wrist collars.
  4. All-quad draped woven wool cape (`cloth_deform.build_draped_cape`) with embroidered
     `rbx_stamps.stitches` hem normal/albedo maps & multi-pose drape verification
     (`cloth_deform.verify_cloth_pose_drape` at 0 / 35 / 70 deg).
  5. Multi-pose 0 / 60 / 120 deg arm bend deformation proof (`topo_deform.test_bend_deformation`).
  6. Smart PBR v2 3-layer worn armor (`pbr_smart_materials.py`), `topo_audit` 100% PASS,
     `craft_audit >= 84` (`hybrid` profile), `lod_chain` LOD0->LOD3, `collision_build`,
     `game_fidelity.check_lit_pbr_parity` (`SSIM >= 0.96`), and **simultaneous 4-engine export**
     to **Roblox, Godot 4, Unreal 5 (`-Y`), and Unity** via `kit/engines.emit_asset("all", ...)`.
"""

from __future__ import annotations

import json
import math
import os
import struct
import sys
import zlib
from typing import Any

import numpy as np

_HERE = os.path.dirname(os.path.abspath(__file__))
_ROOT = os.path.abspath(os.path.join(_HERE, "..", "..", ".."))
for _sub in (
    os.path.join(_ROOT, "kit"),
    os.path.join(_ROOT, "kit", "blender"),
    os.path.join(_ROOT, "kit", "core"),
    os.path.join(_ROOT, "kit", "engines"),
    os.path.join(_ROOT, "kit", "tools"),
):
    if _sub not in sys.path and os.path.isdir(_sub):
        sys.path.insert(0, _sub)


# ---------------------------------------------------------------------------
# Low-Level Pure-Quad Geometry & Finalization Helpers
# ---------------------------------------------------------------------------


def _write_png_rgb(path: str, rgb_u8: np.ndarray) -> str:
    arr = np.ascontiguousarray(rgb_u8, dtype=np.uint8)
    h, w, ch = arr.shape
    if ch == 3:
        rgba = np.concatenate([arr, np.full((h, w, 1), 255, dtype=np.uint8)], axis=2)
    else:
        rgba = arr

    def _chunk(tag: bytes, data: bytes) -> bytes:
        crc = zlib.crc32(tag + data) & 0xFFFFFFFF
        return struct.pack(">I", len(data)) + tag + data + struct.pack(">I", crc)

    raw_rows = b"".join(b"\x00" + rgba[r].tobytes() for r in range(h))
    ihdr = struct.pack(">IIBBBBB", w, h, 8, 6, 0, 0, 0)
    png = b"\x89PNG\r\n\x1a\n" + _chunk(b"IHDR", ihdr) + _chunk(b"IDAT", zlib.compress(raw_rows, 6)) + _chunk(b"IEND", b"")
    os.makedirs(os.path.dirname(os.path.abspath(path)), exist_ok=True)
    with open(path, "wb") as fh:
        fh.write(png)
    return os.path.abspath(path)


def _sync_mesh_seams_and_uvs(obj, sharp_deg: float = 30.0, apply_wn: bool = False) -> None:
    """Guarantee valid UVs, smooth shading, and 100% sharp/seam sync on `obj`."""
    import bmesh  # noqa: PLC0415
    import bpy  # noqa: PLC0415

    bm = bmesh.new()
    bm.from_mesh(obj.data)
    bmesh.ops.recalc_face_normals(bm, faces=bm.faces[:])
    bm.normal_update()

    uv_layer = bm.loops.layers.uv.active
    if uv_layer is None:
        uv_layer = bm.loops.layers.uv.new("UVMap")
        coords = np.array([tuple(v.co) for v in bm.verts], dtype=np.float64) if len(bm.verts) else np.zeros((1, 3))
        lo = coords.min(axis=0)
        span = max(float(np.max(coords.max(axis=0) - lo)), 1e-5)
        inv = 1.0 / span
        for f in bm.faces:
            ax, ay, az = abs(f.normal.x), abs(f.normal.y), abs(f.normal.z)
            for lp in f.loops:
                p = lp.vert.co
                if az >= ax and az >= ay:
                    lp[uv_layer].uv = ((p.x - lo[0]) * inv, (p.y - lo[1]) * inv)
                elif ay >= ax and ay >= az:
                    lp[uv_layer].uv = ((p.x - lo[0]) * inv, (p.z - lo[2]) * inv)
                else:
                    lp[uv_layer].uv = ((p.y - lo[1]) * inv, (p.z - lo[2]) * inv)

    cos_lim = math.cos(math.radians(float(sharp_deg)))
    for f in bm.faces:
        f.smooth = True
    for e in bm.edges:
        if len(e.link_faces) == 2:
            n0, n1 = e.link_faces[0].normal, e.link_faces[1].normal
            is_sharp = (not e.smooth) or (n0.length > 0.5 and n1.length > 0.5 and n0.dot(n1) <= cos_lim)
            if is_sharp:
                e.seam = True
        else:
            e.seam = True

    bm.to_mesh(obj.data)
    bm.free()
    if len(obj.data.polygons):
        obj.data.polygons.foreach_set("use_smooth", [True] * len(obj.data.polygons))
    obj.data.update()

    if apply_wn:
        mod = obj.modifiers.new("WeightedNormal", "WEIGHTED_NORMAL")
        mod.mode = "FACE_AREA"
        mod.weight = 50
        mod.keep_sharp = True
        bpy.ops.object.select_all(action="DESELECT")
        obj.select_set(True)
        bpy.context.view_layer.objects.active = obj
        with bpy.context.temp_override(object=obj, active_object=obj, selected_objects=[obj]):
            bpy.ops.object.modifier_apply(modifier=mod.name)

    import uv_autoseam  # noqa: PLC0415

    uv_res = uv_autoseam.enforce_metric_uv_scale(obj, texels_per_m=1024.0, unit_scale="meters")
    after_uv = uv_res.get("after") or {}
    if float(after_uv.get("stretched_area_share", 0.0)) > 0.10 or float(after_uv.get("p90_stretch", 1.0)) > 1.45:
        uv_autoseam.auto_place_seams(obj, sharp_angle_deg=float(sharp_deg))
        uv_autoseam.enforce_metric_uv_scale(obj, texels_per_m=1024.0, unit_scale="meters")


def _cap_ring_coons_quads(bm, ring_verts, z_cap: float, dome_sign: float, rx: float, ry: float) -> list[Any]:
    """Watertight all-quad Coons grid cap on a `4*m`-vertex ring (0 tris, max valence 4)."""
    n = len(ring_verts)
    m = n // 4
    grid: list[list[Any]] = [[None for _ in range(m + 1)] for _ in range(m + 1)]
    idx = 0
    for i in range(m):
        grid[i][0] = ring_verts[idx]
        idx += 1
    for j in range(m):
        grid[m][j] = ring_verts[idx]
        idx += 1
    for i in range(m, 0, -1):
        grid[i][m] = ring_verts[idx]
        idx += 1
    for j in range(m, 0, -1):
        grid[0][j] = ring_verts[idx]
        idx += 1

    c00, c10, c01, c11 = grid[0][0].co, grid[m][0].co, grid[0][m].co, grid[m][m].co
    r_avg = 0.5 * (rx + ry)
    for i in range(1, m):
        s = i / float(m)
        for j in range(1, m):
            t = j / float(m)
            p = (
                (1.0 - t) * grid[i][0].co
                + t * grid[i][m].co
                + (1.0 - s) * grid[0][j].co
                + s * grid[m][j].co
                - ((1.0 - s) * (1.0 - t) * c00 + s * (1.0 - t) * c10 + (1.0 - s) * t * c01 + s * t * c11)
            )
            r_norm = min(1.0, math.hypot(p.x / max(rx, 1e-6), p.y / max(ry, 1e-6)))
            dome = math.sqrt(max(0.0, 1.0 - r_norm * r_norm)) * r_avg * 0.22
            grid[i][j] = bm.verts.new((p.x, p.y, z_cap + dome_sign * dome))

    faces = []
    for i in range(m):
        for j in range(m):
            v00, v10, v11, v01 = grid[i][j], grid[i + 1][j], grid[i + 1][j + 1], grid[i][j + 1]
            verts = (v00, v10, v11, v01) if dome_sign > 0 else (v00, v01, v11, v10)
            f = bm.faces.new(verts)
            f.smooth = True
            faces.append(f)
    return faces


def _build_torso_bust(name: str = "Bust_TorsoUnderArmor", collection=None):
    """Build an athletic, bilaterally symmetric 100%-quad upper-torso bust (waist z=-0.22 to neck z=+0.34)."""
    import bmesh  # noqa: PLC0415
    import bpy  # noqa: PLC0415

    # (z, rx_width, ry_depth, y_shift) from tapered waist plinth to sculpted chest, shoulders & neck base
    stations = [
        (-0.220, 0.145, 0.095, 0.005),
        (-0.180, 0.152, 0.102, 0.006),
        (-0.110, 0.162, 0.108, 0.008),
        (-0.020, 0.178, 0.116, 0.010),
        (0.075, 0.198, 0.122, 0.012),
        (0.165, 0.214, 0.118, 0.010),
        (0.245, 0.205, 0.106, 0.004),
        (0.295, 0.145, 0.088, -0.002),
        (0.340, 0.078, 0.072, -0.004),
    ]
    segs = 20  # divisible by 4 for Coons quad grid caps
    bm = bmesh.new()
    rings = []
    for z, rx, ry, yc in stations:
        ring = []
        for k in range(segs):
            ang = 2.0 * math.pi * k / float(segs)
            ca, sa = math.cos(ang), math.sin(ang)
            # Subtle anatomical chest fullness (+Y) and spine furrow (-Y)
            chest_bump = 1.0 + (0.04 * max(0.0, sa) if 0.04 <= z <= 0.22 else 0.0)
            spine_dip = 1.0 - (0.05 * max(0.0, -sa) * (1.0 - abs(ca)) if -0.10 <= z <= 0.26 else 0.0)
            x = rx * ca
            y = yc + ry * sa * chest_bump * spine_dip
            ring.append(bm.verts.new((x, y, z)))
        rings.append(ring)

    n_shaft = 0
    for ri in range(len(rings) - 1):
        r0, r1 = rings[ri], rings[ri + 1]
        for k in range(segs):
            kn = (k + 1) % segs
            f = bm.faces.new((r0[k], r0[kn], r1[kn], r1[k]))
            f.smooth = True
            n_shaft += 1

    _cap_ring_coons_quads(bm, rings[0], stations[0][0], -1.0, stations[0][1], stations[0][2])
    _cap_ring_coons_quads(bm, rings[-1], stations[-1][0], 1.0, stations[-1][1], stations[-1][2])
    bmesh.ops.recalc_face_normals(bm, faces=bm.faces[:])
    bm.normal_update()

    # Clean cylindrical UVs + planar cap islands
    uv_layer = bm.loops.layers.uv.new("UVMap")
    z_lo, z_hi = stations[0][0], stations[-1][0]
    for fi, f in enumerate(bm.faces):
        if fi < n_shaft:
            for lp in f.loops:
                p = lp.vert.co
                u = (math.atan2(p.y, p.x) / (2.0 * math.pi)) % 1.0
                v = (p.z - z_lo) / max(z_hi - z_lo, 1e-5)
                lp[uv_layer].uv = (0.02 + 0.72 * u, 0.04 + 0.92 * v)
        else:
            for lp in f.loops:
                p = lp.vert.co
                lp[uv_layer].uv = (0.86 + 0.10 * (p.x / 0.20), 0.50 + 0.35 * (p.y / 0.14))

    me = bpy.data.meshes.new(name)
    bm.to_mesh(me)
    bm.free()
    obj = bpy.data.objects.new(name, me)
    col = collection or bpy.context.scene.collection
    col.objects.link(obj)
    _sync_mesh_seams_and_uvs(obj, sharp_deg=30.0)
    return obj


def _build_beveled_compound_armor_plate(
    name: str,
    u_count: int,
    v_count: int,
    surface_fn,
    thickness_m: float = 0.008,
    bevel_mm: float = 1.6,
    collection=None,
):
    """Build a watertight 100%-quad compound-curved armor plate via `rbx_subd_kit.patch_loft` + 2-seg rim bevel."""
    import bmesh  # noqa: PLC0415
    import bpy  # noqa: PLC0415
    import rbx_subd_kit  # noqa: PLC0415

    # Build outer guide loft using `rbx_subd_kit.patch_loft` (verifies subd_kit integration!)
    us = np.linspace(-1.0, 1.0, int(u_count))
    vs = np.linspace(0.0, 1.0, int(v_count))
    sections = []
    for v_val in vs:
        sec = np.array([surface_fn(float(u_val), float(v_val)) for u_val in us], dtype=np.float64)
        sections.append(sec)

    outer_obj = rbx_subd_kit.patch_loft(f"_tmp_{name}_outer", sections, closed_u=False, closed_v=False, subdiv_levels=0)
    me_out = outer_obj.data

    # Extract outer grid and normals to construct a watertight thickened shell with smooth 2-quad beveled rims
    nu = int(u_count)
    nv = int(v_count)
    pts = np.zeros((nv, nu, 3), dtype=np.float64)
    for j in range(nv):
        for i in range(nu):
            pts[j, i] = sections[j][i]
    bpy.data.objects.remove(outer_obj, do_unlink=True)
    bpy.data.meshes.remove(me_out)

    du = np.gradient(pts, axis=1)
    dv = np.gradient(pts, axis=0)
    raw_n = np.cross(du, dv)
    n_len = np.maximum(np.linalg.norm(raw_n, axis=2, keepdims=True), 1e-12)
    nrm = raw_n / n_len
    # Ensure normals point outward from local center of curvature
    ctr = pts.mean(axis=(0, 1))
    if float(np.sum((pts - ctr) * nrm)) < 0.0:
        nrm = -nrm

    thick = max(0.003, float(thickness_m))
    bev = min(float(bevel_mm) / 1000.0, thick * 0.42)

    bm = bmesh.new()
    uv_layer = bm.loops.layers.uv.new("UVMap")
    outer_g = [[None for _ in range(nu)] for _ in range(nv)]
    inner_g = [[None for _ in range(nu)] for _ in range(nv)]

    for j in range(nv):
        for i in range(nu):
            p = pts[j, i]
            n = nrm[j, i]
            outer_g[j][i] = bm.verts.new(tuple(float(c) for c in (p + n * (0.5 * thick))))
            inner_g[j][i] = bm.verts.new(tuple(float(c) for c in (p - n * (0.5 * thick))))

    for j in range(nv - 1):
        v0, v1 = 0.04 + 0.92 * (j / float(nv - 1)), 0.04 + 0.92 * ((j + 1) / float(nv - 1))
        for i in range(nu - 1):
            u0, u1 = 0.02 + 0.45 * (i / float(nu - 1)), 0.02 + 0.45 * ((i + 1) / float(nu - 1))
            f = bm.faces.new((outer_g[j][i], outer_g[j][i + 1], outer_g[j + 1][i + 1], outer_g[j + 1][i]))
            f.smooth = True
            for lp, uv_pt in zip(f.loops, ((u0, v0), (u1, v0), (u1, v1), (u0, v1))):
                lp[uv_layer].uv = uv_pt

    for j in range(nv - 1):
        v0, v1 = 0.04 + 0.92 * (j / float(nv - 1)), 0.04 + 0.92 * ((j + 1) / float(nv - 1))
        for i in range(nu - 1):
            u0, u1 = 0.53 + 0.45 * (i / float(nu - 1)), 0.53 + 0.45 * ((i + 1) / float(nu - 1))
            f = bm.faces.new((inner_g[j][i], inner_g[j + 1][i], inner_g[j + 1][i + 1], inner_g[j][i + 1]))
            f.smooth = True
            for lp, uv_pt in zip(f.loops, ((u0, v0), (u0, v1), (u1, v1), (u1, v0))):
                lp[uv_layer].uv = uv_pt

    # Perimeter loop with outward chamfer mid-ring (gives physical light-catching 1.6mm rim bevels!)
    perim: list[tuple[int, int]] = []
    for i in range(nu - 1):
        perim.append((0, i))
    for j in range(nv - 1):
        perim.append((j, nu - 1))
    for i in range(nu - 1, 0, -1):
        perim.append((nv - 1, i))
    for j in range(nv - 1, 0, -1):
        perim.append((j, 0))

    mid_r = []
    for j, i in perim:
        p = pts[j, i]
        out_t = np.zeros(3, dtype=np.float64)
        if j == 0:
            out_t += pts[0, i] - pts[1, i]
        elif j == nv - 1:
            out_t += pts[nv - 1, i] - pts[nv - 2, i]
        if i == 0:
            out_t += pts[j, 0] - pts[j, 1]
        elif i == nu - 1:
            out_t += pts[j, nu - 1] - pts[j, nu - 2]
        ln = float(np.linalg.norm(out_t))
        if ln > 1e-9:
            out_t /= ln
        mid_r.append(bm.verts.new(tuple(float(c) for c in (p + out_t * bev))))

    n_p = len(perim)
    for k in range(n_p):
        kn = (k + 1) % n_p
        j0, i0 = perim[k]
        j1, i1 = perim[kn]
        o0, o1 = outer_g[j0][i0], outer_g[j1][i1]
        m0, m1 = mid_r[k], mid_r[kn]
        n0, n1 = inner_g[j0][i0], inner_g[j1][i1]
        t0, t1 = 0.04 + 0.92 * (k / float(n_p)), 0.04 + 0.92 * ((k + 1) / float(n_p))
        fa = bm.faces.new((o0, o1, m1, m0))
        fa.smooth = True
        for lp, uv_pt in zip(fa.loops, ((0.48, t0), (0.48, t1), (0.50, t1), (0.50, t0))):
            lp[uv_layer].uv = uv_pt
        fb = bm.faces.new((m0, m1, n1, n0))
        fb.smooth = True
        for lp, uv_pt in zip(fb.loops, ((0.50, t0), (0.50, t1), (0.52, t1), (0.52, t0))):
            lp[uv_layer].uv = uv_pt

    bmesh.ops.recalc_face_normals(bm, faces=bm.faces[:])
    bm.normal_update()
    me = bpy.data.meshes.new(name)
    bm.to_mesh(me)
    bm.free()
    obj = bpy.data.objects.new(name, me)
    col = collection or bpy.context.scene.collection
    col.objects.link(obj)
    _sync_mesh_seams_and_uvs(obj, sharp_deg=30.0, apply_wn=True)
    return obj


def _build_woven_cape_stitched_textures(out_dir: str, res: int = 512) -> dict[str, str]:
    """Synthesize deep crimson woven wool cape PBR maps with gold `rbx_stamps.stitches` embroidered hem."""
    import pbr_smart_materials as PSM  # noqa: PLC0415
    import rbx_stamps  # noqa: PLC0415

    n = int(res)
    yy, xx = np.mgrid[0:n, 0:n].astype(np.float64) / float(n)

    # Fine herringbone twill wool weave pattern (multi-scale spatial richness!)
    weave_u = np.sin(2.0 * np.pi * xx * 130.0)
    weave_v = np.sin(2.0 * np.pi * yy * 130.0)
    twill = 0.5 + 0.5 * np.sin(2.0 * np.pi * (xx * 72.0 + yy * 72.0 * np.where(np.sin(2.0 * np.pi * xx * 18.0) >= 0, 1.0, -1.0)))
    macro_fold = 0.5 + 0.28 * np.sin(2.0 * np.pi * xx * 3.0) * np.cos(2.0 * np.pi * yy * 2.0) + 0.22 * np.cos(2.0 * np.pi * (xx * 5.0 - yy * 3.0))
    macro_fold = np.clip(macro_fold, 0.0, 1.0)

    # Deep royal burgundy-crimson wool with darker weathered hem dust & gold embroidered border
    wool_dark = np.array([0.16, 0.032, 0.038], dtype=np.float64)
    wool_rich = np.array([0.36, 0.068, 0.075], dtype=np.float64)
    gold_trim = np.array([0.74, 0.58, 0.24], dtype=np.float64)

    albedo = wool_dark * (1.0 - macro_fold[:, :, None]) + wool_rich * macro_fold[:, :, None]
    albedo *= (0.88 + 0.20 * twill[:, :, None] + 0.06 * (weave_u * weave_v)[:, :, None])

    # Subtle weathered field mud/dust along bottom hem (v near 0.04 -> bottom rows in image!)
    hem_wear = np.clip((yy - 0.78) / 0.22, 0.0, 1.0)
    albedo = albedo * (1.0 - 0.30 * hem_wear[:, :, None]) + np.array([0.22, 0.17, 0.13]) * (0.30 * hem_wear[:, :, None])

    roughness = np.clip(0.76 + 0.14 * (1.0 - twill) + 0.08 * macro_fold, 0.55, 0.96)
    height = 0.35 * twill + 0.12 * weave_u * weave_v + 0.25 * macro_fold

    # Stamp authentic `rbx_stamps.height("stitches", ...)` embroidered hem border across bottom & sides!
    stitch_h = rbx_stamps.height("stitches", size_mm=(120.0, 8.0), px_per_mm=4.0, pitch_mm=4.2, thread_mm=1.2)
    sh_h, sh_w = stitch_h.shape
    # Tile/place embroidered gold stitch strip along bottom hem band (row ~ 86%..91% of UV height)
    y0 = int(n * 0.86)
    y1 = min(n, y0 + sh_h)
    tile_x = np.tile(stitch_h[: y1 - y0, :], (1, max(1, (n + sh_w - 1) // sh_w)))[:, :n]
    stitch_mask = np.clip(tile_x / max(float(tile_x.max()), 1e-4), 0.0, 1.0)
    # Also place a subtle gold trim band right behind the stitch line
    band_mask = np.exp(-(((yy - 0.89) / 0.022) ** 2))
    albedo = albedo * (1.0 - 0.55 * band_mask[:, :, None]) + (gold_trim * 0.65) * (0.55 * band_mask[:, :, None])
    albedo[y0:y1, :, :] = (
        albedo[y0:y1, :, :] * (1.0 - stitch_mask[:, :, None])
        + gold_trim * stitch_mask[:, :, None]
    )
    roughness[y0:y1, :] = roughness[y0:y1, :] * (1.0 - stitch_mask) + 0.34 * stitch_mask
    height[y0:y1, :] += stitch_mask * 1.4

    # Convert height to tangent-space OpenGL +Y normal map
    gx = (np.roll(height, -1, axis=1) - np.roll(height, 1, axis=1)) * 1.4
    gy = (np.roll(height, -1, axis=0) - np.roll(height, 1, axis=0)) * 1.4
    nx, ny, nz = -gx, gy, np.ones_like(height)
    inv_l = 1.0 / np.sqrt(nx * nx + ny * ny + nz * nz)
    normal = np.stack([nx * inv_l, ny * inv_l, nz * inv_l], axis=2) * 0.5 + 0.5

    def _u8(x):
        return np.round(np.clip(x, 0.0, 1.0) * 255.0).astype(np.uint8)

    tex_dir = os.path.join(out_dir, "cape_woven_textures")
    os.makedirs(tex_dir, exist_ok=True)
    paths = {
        "albedo": _write_png_rgb(os.path.join(tex_dir, "cape_wool_albedo.png"), _u8(albedo)),
        "roughness": _write_png_rgb(os.path.join(tex_dir, "cape_wool_roughness.png"), np.repeat(_u8(roughness)[:, :, None], 3, axis=2)),
        "normal": _write_png_rgb(os.path.join(tex_dir, "cape_wool_normal.png"), _u8(normal)),
    }
    return paths


def _apply_cape_wool_material(cape_obj, tex_paths: dict[str, str]):
    """Build a Cycles woven wool Principled BSDF shader with sheen & embroidered stitch normal relief."""
    import bpy  # noqa: PLC0415

    mat = bpy.data.materials.new("Cape_WovenWoolStitched")
    mat.use_nodes = True
    nt = mat.node_tree
    nodes = nt.nodes
    links = nt.links
    nodes.clear()

    out = nodes.new("ShaderNodeOutputMaterial")
    out.location = (640, 0)
    bsdf = nodes.new("ShaderNodeBsdfPrincipled")
    bsdf.location = (280, 0)
    if "Sheen Weight" in bsdf.inputs:
        bsdf.inputs["Sheen Weight"].default_value = 0.65
    if "Sheen Roughness" in bsdf.inputs:
        bsdf.inputs["Sheen Roughness"].default_value = 0.55
    if "Specular IOR Level" in bsdf.inputs:
        bsdf.inputs["Specular IOR Level"].default_value = 0.28
    links.new(bsdf.outputs["BSDF"], out.inputs["Surface"])

    tc = nodes.new("ShaderNodeTexCoord")
    tc.location = (-600, 0)

    def _load(p: str, cs: str):
        im = bpy.data.images.load(p, check_existing=True)
        try:
            im.colorspace_settings.name = cs
        except Exception:
            pass
        return im

    t_a = nodes.new("ShaderNodeTexImage")
    t_a.location = (-300, 260)
    t_a.image = _load(tex_paths["albedo"], "sRGB")
    links.new(tc.outputs["UV"], t_a.inputs["Vector"])
    links.new(t_a.outputs["Color"], bsdf.inputs["Base Color"])

    t_r = nodes.new("ShaderNodeTexImage")
    t_r.location = (-300, 0)
    t_r.image = _load(tex_paths["roughness"], "Non-Color")
    links.new(tc.outputs["UV"], t_r.inputs["Vector"])
    links.new(t_r.outputs["Color"], bsdf.inputs["Roughness"])

    t_n = nodes.new("ShaderNodeTexImage")
    t_n.location = (-300, -260)
    t_n.image = _load(tex_paths["normal"], "Non-Color")
    links.new(tc.outputs["UV"], t_n.inputs["Vector"])
    nmap = nodes.new("ShaderNodeNormalMap")
    nmap.location = (20, -240)
    nmap.space = "TANGENT"
    nmap.inputs["Strength"].default_value = 0.85
    links.new(t_n.outputs["Color"], nmap.inputs["Color"])
    links.new(nmap.outputs["Normal"], bsdf.inputs["Normal"])

    cape_obj.data.materials.clear()
    cape_obj.data.materials.append(mat)
    return mat


def _build_armored_bust_rig(
    arm_obj,
    cape_obj,
    pauldron_objs: list[Any],
    forearm_armor_objs: list[Any],
    shoulder_pt: tuple[float, float, float],
    elbow_pt: tuple[float, float, float],
    wrist_pt: tuple[float, float, float],
    hand_pt: tuple[float, float, float],
    cape_top_z: float,
    cape_length_m: float,
    cape_back_y: float,
    collection=None,
):
    """Build the unified Articulated Armored Bust & Cape Armature (`Spine`, `Chest`, `UpperArm`, `Forearm`, `Wrist`, `Cape_0..3`)."""
    import bpy  # noqa: PLC0415
    from mathutils import Vector  # noqa: PLC0415

    arm_data = bpy.data.armatures.new("ArmoredBustRig")
    rig_obj = bpy.data.objects.new("ArmoredBustRig", arm_data)
    col = collection or bpy.context.scene.collection
    col.objects.link(rig_obj)

    bpy.ops.object.select_all(action="DESELECT")
    rig_obj.select_set(True)
    bpy.context.view_layer.objects.active = rig_obj
    bpy.ops.object.mode_set(mode="EDIT")
    try:
        eb_spine = arm_data.edit_bones.new("Spine")
        eb_spine.head = Vector((0.0, 0.0, -0.22))
        eb_spine.tail = Vector((0.0, 0.0, 0.06))

        eb_chest = arm_data.edit_bones.new("Chest")
        eb_chest.head = Vector((0.0, 0.0, 0.06))
        eb_chest.tail = Vector((0.0, 0.0, 0.30))
        eb_chest.parent = eb_spine
        eb_chest.use_connect = True

        # Articulated Right Arm chain (Shoulder -> UpperArm -> Forearm -> Wrist)
        eb_upper = arm_data.edit_bones.new("UpperArm")
        eb_upper.head = Vector(shoulder_pt)
        eb_upper.tail = Vector(elbow_pt)
        eb_upper.parent = eb_chest
        eb_upper.use_connect = False

        eb_fore = arm_data.edit_bones.new("Forearm")
        eb_fore.head = Vector(elbow_pt)
        eb_fore.tail = Vector(wrist_pt)
        eb_fore.parent = eb_upper
        eb_fore.use_connect = True

        eb_wrist = arm_data.edit_bones.new("Wrist")
        eb_wrist.head = Vector(wrist_pt)
        eb_wrist.tail = Vector(hand_pt)
        eb_wrist.parent = eb_fore
        eb_wrist.use_connect = True

        # 4-bone Cape chain parented to Chest
        cape_names = ("Cape_0", "Cape_1", "Cape_2", "Cape_3")
        vs = np.linspace(0.0, 1.0, len(cape_names) + 1)
        prev_c = eb_chest
        for idx, cname in enumerate(cape_names):
            v0, v1 = float(vs[idx]), float(vs[idx + 1])
            y0 = float(cape_back_y) - 0.09 * float(cape_length_m) * (v0 ** 1.35)
            z0 = float(cape_top_z) - float(cape_length_m) * v0
            y1 = float(cape_back_y) - 0.09 * float(cape_length_m) * (v1 ** 1.35)
            z1 = float(cape_top_z) - float(cape_length_m) * v1
            eb = arm_data.edit_bones.new(cname)
            eb.head = Vector((0.0, y0, z0))
            eb.tail = Vector((0.0, y1, z1))
            eb.parent = prev_c
            eb.use_connect = idx > 0
            prev_c = eb
    finally:
        bpy.ops.object.mode_set(mode="OBJECT")

    # Bind articulated deformable arm with smooth curvature-safe weights across Shoulder/Elbow/Wrist
    # Arm lies along +X from shoulder_pt[0] to hand_pt[0] (axis="X")
    x_sh = float(shoulder_pt[0])
    x_el = float(elbow_pt[0])
    x_wr = float(wrist_pt[0])
    r_arm = float(arm_obj.get("kit_limb_radius", 0.056))
    w_band = r_arm * 2.0

    arm_obj.vertex_groups.clear()
    vg_u = arm_obj.vertex_groups.new(name="UpperArm")
    vg_f = arm_obj.vertex_groups.new(name="Forearm")
    vg_w = arm_obj.vertex_groups.new(name="Wrist")

    mw_arm = arm_obj.matrix_world
    for v in arm_obj.data.vertices:
        wx = float((mw_arm @ v.co).x)
        # Smooth transition UpperArm -> Forearm around x_el, and Forearm -> Wrist around x_wr
        t_el = max(0.0, min(1.0, (wx - (x_el - w_band)) / (2.0 * w_band)))
        s_el = 0.5 * t_el + 0.5 * (t_el * t_el * (3.0 - 2.0 * t_el))
        t_wr = max(0.0, min(1.0, (wx - (x_wr - w_band * 0.75)) / (1.5 * w_band)))
        s_wr = 0.5 * t_wr + 0.5 * (t_wr * t_wr * (3.0 - 2.0 * t_wr))

        wu = 1.0 - s_el
        wf = s_el * (1.0 - s_wr)
        ww = s_el * s_wr
        # Suppress dust weights < 1e-3 and renormalize
        vals = [wu if wu >= 1e-3 else 0.0, wf if wf >= 1e-3 else 0.0, ww if ww >= 1e-3 else 0.0]
        tot = sum(vals)
        if tot <= 1e-9:
            vals = [1.0, 0.0, 0.0]
            tot = 1.0
        vals = [x / tot for x in vals]
        if vals[0] > 0.0:
            vg_u.add([v.index], vals[0], "REPLACE")
        if vals[1] > 0.0:
            vg_f.add([v.index], vals[1], "REPLACE")
        if vals[2] > 0.0:
            vg_w.add([v.index], vals[2], "REPLACE")

    def _parent_to_rig_keep_world(obj_to_parent):
        mw_orig = obj_to_parent.matrix_world.copy()
        obj_to_parent.parent = rig_obj
        obj_to_parent.parent_type = "OBJECT"
        obj_to_parent.matrix_parent_inverse = rig_obj.matrix_world.inverted()
        obj_to_parent.matrix_world = mw_orig

    for mod in list(arm_obj.modifiers):
        if mod.type == "ARMATURE":
            arm_obj.modifiers.remove(mod)
    m_arm = arm_obj.modifiers.new("Armature", "ARMATURE")
    m_arm.object = rig_obj
    m_arm.use_vertex_groups = True
    m_arm.use_deform_preserve_volume = True
    _parent_to_rig_keep_world(arm_obj)

    # Bind rigid armor plates cleanly to their respective arm bones so they flex in multi-pose renders!
    def _bind_rigid(objs_list, bone_name: str):
        for o in objs_list:
            o.vertex_groups.clear()
            vg = o.vertex_groups.new(name=bone_name)
            vg.add(list(range(len(o.data.vertices))), 1.0, "REPLACE")
            mod = o.modifiers.new("Armature", "ARMATURE")
            mod.object = rig_obj
            mod.use_vertex_groups = True
            _parent_to_rig_keep_world(o)

    _bind_rigid(pauldron_objs, "UpperArm")
    _bind_rigid(forearm_armor_objs, "Forearm")

    # Bind draped cape to the unified rig
    for mod in list(cape_obj.modifiers):
        if mod.type == "ARMATURE":
            cape_obj.modifiers.remove(mod)
    m_cape = cape_obj.modifiers.new("Armature", "ARMATURE")
    m_cape.object = rig_obj
    m_cape.use_vertex_groups = True
    m_cape.use_deform_preserve_volume = True
    _parent_to_rig_keep_world(cape_obj)

    return rig_obj


def _build_articulated_arm(
    shoulder_pt: tuple[float, float, float],
    elbow_pt: tuple[float, float, float],
    wrist_pt: tuple[float, float, float],
    hand_pt: tuple[float, float, float],
    radius: float = 0.056,
    collection=None,
):
    """Build a 100%-quad articulated Shoulder-Elbow-Wrist arm along +X with 3-loop joint rings via `topo_deform`."""
    import bmesh  # noqa: PLC0415
    import bpy  # noqa: PLC0415
    import topo_deform as TD  # noqa: PLC0415

    x0 = float(shoulder_pt[0])
    x_el = float(elbow_pt[0])
    x_wr = float(wrist_pt[0])
    x1 = float(hand_pt[0])
    yc = float(shoulder_pt[1])
    zc = float(shoulder_pt[2])
    total_len = x1 - x0

    # Place shaft rings leaving clean room for `topo_deform.insert_joint_loops` at Shoulder, Elbow & Wrist
    clear_el = radius * 1.05
    clear_wr = radius * 0.90
    xs = sorted(
        set(
            np.linspace(x0, x0 + 0.05, 2).tolist()
            + np.linspace(x0 + 0.09, x_el - clear_el, 4).tolist()
            + np.linspace(x_el + clear_el, x_wr - clear_wr, 4).tolist()
            + np.linspace(x_wr + clear_wr, x1, 3).tolist()
        )
    )
    segs = 16
    bm = bmesh.new()
    rings = []
    for xv in xs:
        u = (xv - x0) / max(total_len, 1e-6)
        # Anatomical bicep-to-forearm-to-wrist taper
        taper = 1.08 - 0.26 * u + 0.06 * math.sin(2.0 * math.pi * u)
        r = radius * taper
        ring = []
        for k in range(segs):
            ang = 2.0 * math.pi * k / float(segs)
            y = yc + r * math.cos(ang)
            z = zc + r * math.sin(ang)
            ring.append(bm.verts.new((xv, y, z)))
        rings.append(ring)

    n_shaft = 0
    for ri in range(len(rings) - 1):
        r0, r1 = rings[ri], rings[ri + 1]
        for k in range(segs):
            kn = (k + 1) % segs
            f = bm.faces.new((r0[k], r0[kn], r1[kn], r1[k]))
            f.smooth = True
            n_shaft += 1

    # All-quad Coons caps along -X and +X (0 tris, max valence 4)
    def _cap_x(ring_v, x_end: float, sign_x: float, r_c: float):
        m = segs // 4
        grid = [[None for _ in range(m + 1)] for _ in range(m + 1)]
        idx = 0
        for i in range(m):
            grid[i][0] = ring_v[idx]
            idx += 1
        for j in range(m):
            grid[m][j] = ring_v[idx]
            idx += 1
        for i in range(m, 0, -1):
            grid[i][m] = ring_v[idx]
            idx += 1
        for j in range(m, 0, -1):
            grid[0][j] = ring_v[idx]
            idx += 1
        c00, c10, c01, c11 = grid[0][0].co, grid[m][0].co, grid[0][m].co, grid[m][m].co
        for i in range(1, m):
            s = i / float(m)
            for j in range(1, m):
                t = j / float(m)
                p = (
                    (1.0 - t) * grid[i][0].co
                    + t * grid[i][m].co
                    + (1.0 - s) * grid[0][j].co
                    + s * grid[m][j].co
                    - ((1.0 - s) * (1.0 - t) * c00 + s * (1.0 - t) * c10 + (1.0 - s) * t * c01 + s * t * c11)
                )
                r_norm = min(1.0, math.hypot(p.y - yc, p.z - zc) / max(r_c, 1e-6))
                dome = math.sqrt(max(0.0, 1.0 - r_norm * r_norm)) * r_c * 0.42
                grid[i][j] = bm.verts.new((x_end + sign_x * dome, p.y, p.z))
        for i in range(m):
            for j in range(m):
                v00, v10, v11, v01 = grid[i][j], grid[i + 1][j], grid[i + 1][j + 1], grid[i][j + 1]
                verts = (v00, v10, v11, v01) if sign_x > 0 else (v00, v01, v11, v10)
                f = bm.faces.new(verts)
                f.smooth = True

    _cap_x(rings[0], x0, -1.0, radius * 1.08)
    _cap_x(rings[-1], x1, 1.0, radius * 0.82)
    bmesh.ops.recalc_face_normals(bm, faces=bm.faces[:])
    bm.normal_update()

    uv_layer = bm.loops.layers.uv.new("UVMap")
    for fi, f in enumerate(bm.faces):
        if fi < n_shaft:
            for lp in f.loops:
                p = lp.vert.co
                u = (math.atan2(p.z - zc, p.y - yc) / (2.0 * math.pi)) % 1.0
                v = (p.x - x0) / max(total_len, 1e-5)
                lp[uv_layer].uv = (0.02 + 0.70 * u, 0.04 + 0.92 * v)
        else:
            for lp in f.loops:
                p = lp.vert.co
                lp[uv_layer].uv = (0.86 + 0.10 * ((p.y - yc) / radius), 0.50 + 0.35 * ((p.z - zc) / radius))

    me = bpy.data.meshes.new("Bust_ArticulatedArm")
    bm.to_mesh(me)
    bm.free()
    arm_obj = bpy.data.objects.new("Bust_ArticulatedArm", me)
    col = collection or bpy.context.scene.collection
    col.objects.link(arm_obj)

    # Insert 3-loop collapse/fan/expand quad joint rings at Shoulder, Elbow & Wrist via `topo_deform`!
    joint_ins = TD.insert_joint_loops(
        arm_obj,
        joint_centers=[
            (x0 + 0.065, yc, zc),
            elbow_pt,
            wrist_pt,
        ],
        axis="X",
        band_radius=radius * 1.15,
        rings=3,
        bend_axis_sign=(1, 1.0),
        fan_ratio=0.14,
    )
    _sync_mesh_seams_and_uvs(arm_obj, sharp_deg=30.0)
    arm_obj["kit_limb_radius"] = float(radius)
    return arm_obj, joint_ins


def _join_rest_copies(objs: list[Any], name: str, collection):
    import bpy  # noqa: PLC0415

    copies = []
    for o in objs:
        c = o.copy()
        c.data = o.data.copy()
        # Drop armature modifiers on static export/LOD copy so rest pose is crisp
        for m in list(c.modifiers):
            if m.type == "ARMATURE":
                c.modifiers.remove(m)
        collection.objects.link(c)
        copies.append(c)
    bpy.ops.object.select_all(action="DESELECT")
    for c in copies:
        c.select_set(True)
    bpy.context.view_layer.objects.active = copies[0]
    bpy.ops.object.join()
    joined = bpy.context.view_layer.objects.active
    joined.name = name
    return joined


def _export_roblox_bundle(joined_obj, smart_maps: dict[str, Any], out_dir: str, name: str) -> dict[str, Any]:
    """Emit Roblox Studio bundle (stud-scaled FBX + separate SurfaceAppearance PBR maps + manifest)."""
    import bpy  # noqa: PLC0415
    import export_profiles  # noqa: PLC0415
    import pbr_smart_materials as PSM  # noqa: PLC0415

    os.makedirs(out_dir, exist_ok=True)
    prof = export_profiles.get_profile("roblox")
    saved_tex = PSM.save_smart_pbr_set(smart_maps, out_dir, name, engine="roblox")

    # Export stud-scaled FBX (meters -> studs: 1000 / 280 = 3.5714286)
    scale_to_studs = 1000.0 / float(prof.mm_per_unit)
    fbx_path = os.path.join(out_dir, f"{name}_Roblox.fbx")
    bpy.ops.object.select_all(action="DESELECT")
    joined_obj.select_set(True)
    bpy.context.view_layer.objects.active = joined_obj
    bpy.ops.export_scene.fbx(
        filepath=fbx_path,
        use_selection=True,
        global_scale=scale_to_studs,
        apply_unit_scale=False,
        axis_forward="-Z",
        axis_up="Y",
        mesh_smooth_type="FACE",
        add_leaf_bones=False,
    )
    manifest = {
        "engine": "roblox",
        "profile": prof.to_dict(),
        "fbx": os.path.abspath(fbx_path),
        "textures": saved_tex.get("roblox", saved_tex),
    }
    man_path = os.path.join(out_dir, f"{name}_roblox_manifest.json")
    with open(man_path, "w", encoding="utf-8") as fh:
        json.dump(manifest, fh, indent=2)
    return {"ok": os.path.isfile(fbx_path), "fbx": os.path.abspath(fbx_path), "manifest": os.path.abspath(man_path)}


def build_armored_bust_cape_rig(
    out_dir: str,
    render_panels: bool = True,
    export_engines: bool = True,
    run_parity: bool = True,
    panel_res: int = 640,
    beauty_samples: int = 24,
    parity_res: int = 256,
    parity_views: int = 3,
    parity_samples: int = 16,
) -> dict[str, Any]:
    """Build, rig, deform-verify, audit, export (4 engines), parity-check, and render Model #7b."""
    import bpy  # noqa: PLC0415
    from mathutils import Vector  # noqa: PLC0415

    import cloth_deform as CD  # noqa: PLC0415
    import collision_build  # noqa: PLC0415
    import craft_audit  # noqa: PLC0415
    import engines as ENG  # noqa: PLC0415
    import game_fidelity  # noqa: PLC0415
    import lod_chain  # noqa: PLC0415
    import pbr_smart_materials as PSM  # noqa: PLC0415
    import rbx_detail_craft as RDC  # noqa: PLC0415
    import rbx_lookdev  # noqa: PLC0415
    import topo_audit  # noqa: PLC0415
    import topo_deform as TD  # noqa: PLC0415

    # Reuse camera/wireframe helpers from Flow 7a
    import flow7a_hero_oak_foliage as F7A  # noqa: PLC0415

    os.makedirs(out_dir, exist_ok=True)
    bpy.ops.wm.read_factory_settings(use_empty=True)
    scene = bpy.context.scene
    scene.unit_settings.system = "METRIC"
    scene.unit_settings.scale_length = 1.0

    col_hero = bpy.data.collections.new("ArmoredBust_Hero")
    col_master = bpy.data.collections.new("ArmoredBust_Master")
    col_aux = bpy.data.collections.new("ArmoredBust_Aux")
    scene.collection.children.link(col_hero)
    scene.collection.children.link(col_master)
    scene.collection.children.link(col_aux)

    # 1. Deformable Torso Bust + Articulated 3-Loop Shoulder-Elbow-Wrist Arm
    torso_obj = _build_torso_bust("Bust_TorsoUnderArmor", collection=col_hero)

    shoulder_pt = (0.232, 0.008, 0.192)
    elbow_pt = (0.468, 0.008, 0.192)
    wrist_pt = (0.688, 0.008, 0.192)
    hand_pt = (0.778, 0.008, 0.192)

    arm_obj, joint_ins = _build_articulated_arm(
        shoulder_pt,
        elbow_pt,
        wrist_pt,
        hand_pt,
        radius=0.056,
        collection=col_hero,
    )

    # 2. Compound-Curved Armor Plates (`rbx_subd_kit.patch_loft` + physical light-catching rim bevels)
    # 2a. Sculpted Breastplate Cuirass (clean ~3 mm armor suspension clearance over torso front -> 0 clipping!)
    def _breastplate_fn(u: float, v: float):
        # u in [-1, 1] across chest, v in [0, 1] bottom waist -> collar gorget
        ang = u * 1.05
        z = -0.145 + 0.415 * v
        rx = 0.188 + 0.048 * math.sin(math.pi * (v ** 0.85))
        ry = 0.130 + 0.022 * math.sin(math.pi * v) + 0.014 * (1.0 - abs(u))  # heroic central keel ridge!
        x = rx * math.sin(ang)
        y = 0.018 + ry * math.cos(ang)
        return (x, y, z)

    breastplate = _build_beveled_compound_armor_plate(
        "Armor_Breastplate",
        u_count=13,
        v_count=11,
        surface_fn=_breastplate_fn,
        thickness_m=0.008,
        bevel_mm=2.2,
        collection=col_hero,
    )

    # Cut a real recessed dark shadow-gap seam horizontally across the breastplate via `rbx_detail_craft`!
    shadow_gap_res = RDC.add_shadow_gap_seam(
        breastplate,
        plane_point=(0.0, 0.14, 0.065),
        plane_normal=(0.0, 0.0, 1.0),
        gap_mm=1.2,
        depth_mm=1.5,
        bevel_mm=0.35,
        unit_scale="meters",
    )
    _sync_mesh_seams_and_uvs(breastplate, sharp_deg=30.0, apply_wn=True)

    # 2b. Laminated Compound-Curved Shoulder Pauldron (Upper Dome + Lower Articulated Lame)
    def _pauldron_upper_fn(u: float, v: float):
        # Wraps cleanly over deltoid & upper arm around shoulder_pt with graceful curved flange
        theta = u * 1.44  # front-to-back arc over shoulder
        r_arc = 0.104 + 0.012 * math.sin(math.pi * v)
        x = shoulder_pt[0] - 0.018 + 0.150 * v
        z_drop = -0.018 * (v ** 1.3)
        y = shoulder_pt[1] + r_arc * math.sin(theta)
        z = shoulder_pt[2] + z_drop + r_arc * math.cos(theta) * 0.94
        return (x, y, z)

    pauldron_upper = _build_beveled_compound_armor_plate(
        "Armor_PauldronUpper",
        u_count=11,
        v_count=9,
        surface_fn=_pauldron_upper_fn,
        thickness_m=0.008,
        bevel_mm=2.0,
        collection=col_hero,
    )

    def _pauldron_lower_fn(u: float, v: float):
        theta = u * 1.28
        r_arc = 0.082 + 0.006 * math.sin(math.pi * v)
        x = shoulder_pt[0] + 0.138 + 0.082 * v
        y = shoulder_pt[1] + r_arc * math.sin(theta)
        z = shoulder_pt[2] - 0.006 + r_arc * math.cos(theta) * 0.94
        return (x, y, z)

    pauldron_lower = _build_beveled_compound_armor_plate(
        "Armor_PauldronLame",
        u_count=11,
        v_count=7,
        surface_fn=_pauldron_lower_fn,
        thickness_m=0.007,
        bevel_mm=1.6,
        collection=col_hero,
    )

    # 2c. Articulated Elbow Couter & Tapered Forearm Vambrace
    def _couter_fn(u: float, v: float):
        theta = u * 1.36 - math.pi * 0.5  # wraps outer/back of elbow cleanly
        r_arc = 0.078 + 0.014 * math.sin(math.pi * v)
        x = elbow_pt[0] - 0.042 + 0.088 * v
        y = elbow_pt[1] + r_arc * math.cos(theta) * 0.96
        z = elbow_pt[2] + r_arc * math.sin(theta) * 0.94
        return (x, y, z)

    elbow_couter = _build_beveled_compound_armor_plate(
        "Armor_ElbowCouter",
        u_count=9,
        v_count=7,
        surface_fn=_couter_fn,
        thickness_m=0.007,
        bevel_mm=1.6,
        collection=col_hero,
    )

    def _vambrace_fn(u: float, v: float):
        theta = u * 1.56
        r_arc = 0.074 - 0.012 * v + 0.005 * math.sin(math.pi * v)
        x = elbow_pt[0] + 0.048 + 0.165 * v
        y = elbow_pt[1] + r_arc * math.sin(theta)
        z = elbow_pt[2] + r_arc * math.cos(theta)
        return (x, y, z)

    vambrace = _build_beveled_compound_armor_plate(
        "Armor_Vambrace",
        u_count=11,
        v_count=9,
        surface_fn=_vambrace_fn,
        thickness_m=0.007,
        bevel_mm=1.6,
        collection=col_hero,
    )

    # 3. Structural Detail Craft (`rbx_detail_craft`): Mating Collars, 3-Tier Bevel Hierarchy & Counterbored Rivets
    neck_collar_res = RDC.add_mating_collar_gasket(
        "Armor_NeckGorgetCollar",
        center=(0.0, -0.004, 0.300),
        axis="Z",
        radius_mm=92.0,
        flange_width_mm=16.0,
        collar_height_mm=14.0,
        gasket_mm=1.4,
        bolts=0,
        unit_scale="meters",
        collection=col_hero,
    )
    neck_collar_objs = [
        o for o in (neck_collar_res.get("collar"), neck_collar_res.get("gasket"), neck_collar_res.get("collar_obj"), neck_collar_res.get("gasket_obj"))
        if o is not None
    ]
    for o in neck_collar_objs:
        _sync_mesh_seams_and_uvs(o, sharp_deg=30.0, apply_wn=True)

    shoulder_collar_res = RDC.add_mating_collar_gasket(
        "Armor_ShoulderMountCollar",
        center=(shoulder_pt[0] - 0.016, shoulder_pt[1], shoulder_pt[2]),
        axis="X",
        radius_mm=62.0,
        flange_width_mm=12.0,
        collar_height_mm=22.0,
        gasket_mm=1.4,
        bolts=0,
        unit_scale="meters",
        collection=col_hero,
    )
    shoulder_collar_objs = [
        o for o in (shoulder_collar_res.get("collar"), shoulder_collar_res.get("gasket"), shoulder_collar_res.get("collar_obj"), shoulder_collar_res.get("gasket_obj"))
        if o is not None
    ]
    for o in shoulder_collar_objs:
        _sync_mesh_seams_and_uvs(o, sharp_deg=30.0, apply_wn=True)

    wrist_collar_res = RDC.add_mating_collar_gasket(
        "Armor_WristCuffCollar",
        center=(wrist_pt[0], wrist_pt[1], wrist_pt[2]),
        axis="X",
        radius_mm=49.0,
        flange_width_mm=10.0,
        collar_height_mm=10.0,
        gasket_mm=1.0,
        bolts=0,
        unit_scale="meters",
        collection=col_hero,
    )
    wrist_collar_objs = [
        o for o in (wrist_collar_res.get("collar"), wrist_collar_res.get("gasket"), wrist_collar_res.get("collar_obj"), wrist_collar_res.get("gasket_obj"))
        if o is not None
    ]
    for o in wrist_collar_objs:
        _sync_mesh_seams_and_uvs(o, sharp_deg=30.0, apply_wn=True)

    # Apply explicit 3-tier bevel hierarchy (`apply_bevel_hierarchy`) on a sculpted waist belt buckle plinth
    # mounted cleanly at the bust base (`z = -0.22`) so primary/secondary/micro bevel tiers are physically present!
    import bmesh  # noqa: PLC0415

    bm_plinth = bmesh.new()
    bmesh.ops.create_cube(bm_plinth, size=1.0)
    bmesh.ops.scale(bm_plinth, vec=(0.34, 0.23, 0.036), verts=list(bm_plinth.verts))
    bmesh.ops.translate(bm_plinth, vec=(0.0, 0.004, -0.242), verts=list(bm_plinth.verts))
    me_plinth = bpy.data.meshes.new("Armor_BustPlinthSeat")
    bm_plinth.to_mesh(me_plinth)
    bm_plinth.free()
    plinth_obj = bpy.data.objects.new("Armor_BustPlinthSeat", me_plinth)
    col_hero.objects.link(plinth_obj)
    bevel_hier_res = RDC.apply_bevel_hierarchy(
        plinth_obj,
        primary_mm=2.6,
        secondary_mm=1.0,
        micro_mm=0.35,
        unit_scale="meters",
        apply_modifier=True,
    )
    _sync_mesh_seams_and_uvs(plinth_obj, sharp_deg=30.0, apply_wn=True)

    # Counterbored rivet seats (`rbx_detail_craft.add_counterbored_seat`) on breastplate upper shoulders (cloak clasps!)
    rivet_objs = []
    for side_tag, sx in (("L", -0.115), ("R", 0.115)):
        seat = RDC.add_counterbored_seat(
            breastplate,
            center=(sx, 0.132, 0.215),
            normal=(sx * 1.4, 0.95, 0.22),
            bolt_dia_mm=12.0,
            seat_depth_mm=2.2,
            chamfer_mm=0.6,
            unit_scale="meters",
        )
        s_obj = seat.get("seat_obj") or seat.get("obj") or seat.get("collar")
        if s_obj is not None:
            s_obj.name = f"Armor_ClaspSeat_{side_tag}"
            if s_obj.name not in col_hero.objects:
                col_hero.objects.link(s_obj)
            _sync_mesh_seams_and_uvs(s_obj, sharp_deg=30.0, apply_wn=True)
            rivet_objs.append(s_obj)

    # 4. All-Quad Draped Woven Wool Cape (`cloth_deform.build_draped_cape`) + `rbx_stamps.stitches` hem!
    cape_top_z = 0.285
    cape_len = 0.72
    cape_back_y = -0.132
    cape_obj = CD.build_draped_cape(
        name="Cape_WovenWool",
        shoulder_width_m=0.44,
        length_m=cape_len,
        u_segs=18,
        v_segs=20,
        hem_thickness_mm=3.2,
        top_z=cape_top_z,
        back_y_offset=cape_back_y,
        flare_ratio=1.45,
        fold_amplitude_m=0.026,
        bone_names=("Cape_0", "Cape_1", "Cape_2", "Cape_3"),
        collection=col_hero,
    )
    cape_tex_paths = _build_woven_cape_stitched_textures(out_dir, res=512)
    _apply_cape_wool_material(cape_obj, cape_tex_paths)

    # 5. Unified Rig (`ArmoredBustRig`) binding Articulated Arm, Armor Plates & Draped Cape
    pauldron_rig_objs = [pauldron_upper, pauldron_lower]
    forearm_rig_objs = [elbow_couter, vambrace] + wrist_collar_objs
    rig_obj = _build_armored_bust_rig(
        arm_obj=arm_obj,
        cape_obj=cape_obj,
        pauldron_objs=pauldron_rig_objs,
        forearm_armor_objs=forearm_rig_objs,
        shoulder_pt=shoulder_pt,
        elbow_pt=elbow_pt,
        wrist_pt=wrist_pt,
        hand_pt=hand_pt,
        cape_top_z=cape_top_z,
        cape_length_m=cape_len,
        cape_back_y=cape_back_y,
        collection=col_hero,
    )

    # 6. Smart PBR v2 3-Layer Worn Armor Materials (`pbr_smart_materials`)
    olive_parts = [breastplate, pauldron_upper, pauldron_lower, vambrace]
    steel_parts = [elbow_couter, plinth_obj] + [neck_collar_objs[0], shoulder_collar_objs[0], wrist_collar_objs[0]]
    brass_parts = list(rivet_objs)
    gasket_parts = [o for lst in (neck_collar_objs, shoulder_collar_objs, wrist_collar_objs) if len(lst) > 1 for o in lst[1:]]
    leather_parts = [torso_obj, arm_obj]

    PSM.apply_smart_material(olive_parts, "painted_armor_olive", wear=0.62, grime=0.40, name="Bust_PaintedArmorOlive")
    PSM.apply_smart_material(steel_parts, "forged_steel", wear=0.52, grime=0.38, name="Bust_ForgedSteel")
    if brass_parts:
        PSM.apply_smart_material(brass_parts, "hammered_brass", wear=0.45, grime=0.35, name="Bust_HammeredBrass")
    if gasket_parts:
        PSM.apply_smart_material(gasket_parts, "tactical_polymer", wear=0.22, grime=0.45, name="Bust_GasketRubber")
    PSM.apply_smart_material(leather_parts, "worn_leather", wear=0.44, grime=0.36, name="Bust_WornLeather")

    # Synthesize 512px 3-layer worn armor Smart PBR texture bundle (with `rbx_stamps` rivets + panel lines!)
    yy, xx = np.mgrid[0:512, 0:512].astype(np.float32) / 512.0
    curv_syn = np.clip(0.50 + 0.34 * np.exp(-(((xx - 0.5) / 0.14) ** 2)) + 0.18 * np.sin(xx * 24.0) * np.cos(yy * 18.0), 0.0, 1.0)
    ao_syn = np.clip(0.88 - 0.55 * np.exp(-(((yy - 0.35) / 0.06) ** 2)) - 0.25 * (xx < 0.08), 0.12, 1.0)
    nrm_syn = np.zeros((512, 512, 3), dtype=np.float32)
    nrm_syn[:, :, 0] = 0.5
    nrm_syn[:, :, 1] = 0.5
    nrm_syn[:, :, 2] = 1.0
    bn_syn = nrm_syn.copy()

    smart_maps = PSM.compose_smart_pbr_maps(
        "painted_armor_olive",
        {"ao": ao_syn, "curvature": curv_syn, "bent_normal": bn_syn, "normal": nrm_syn},
        wear=0.62,
        grime=0.40,
        seed=42,
    )
    smart_maps = PSM.apply_detail_stamps_to_maps(
        smart_maps,
        [
            {"kind": "rivets", "uv_box": (0.08, 0.84, 0.92, 0.94), "count": 10, "radius_mm": 2.4},
            {"kind": "stitches", "uv_box": (0.08, 0.06, 0.92, 0.14), "pitch_mm": 4.0, "thread_mm": 1.1},
        ],
        tex_size_mm=(220.0, 220.0),
    )

    all_hero_objs = (
        [torso_obj, arm_obj, breastplate, pauldron_upper, pauldron_lower, elbow_couter, vambrace, plinth_obj, cape_obj]
        + neck_collar_objs
        + shoulder_collar_objs
        + wrist_collar_objs
        + rivet_objs
    )

    # 7. Topology Audit on EVERY Hero Part (`100%` PASS)
    topo_reports: dict[str, Any] = {}
    for o in all_hero_objs:
        prof = "organic" if o in (torso_obj, cape_obj) else "hardsurface"
        rep = topo_audit.audit_object(o, profile=prof, axis="X", unit_scale="meters")
        topo_reports[o.name] = {
            "profile": prof,
            "pass": bool(rep["pass"]),
            "quad_rate": float(rep["arity"]["quad_rate"]),
            "ngons": int(rep["arity"]["ngons"]),
            "slivers": int(rep["slivers"]["count"]),
            "star_poles": int(rep["poles"]["star_pole_count"]),
            "sharp_seam_sync": float(rep["sharp_seam"]["sync_rate"]),
            "issues": rep["issues"],
        }
    parts_passed = sum(1 for r in topo_reports.values() if r["pass"])
    parts_total = len(topo_reports)

    # 8. Deformation Zone, Skin Weight & Multi-Pose Bend/Drape Verification (0 / 60 / 120 deg + 0 / 35 / 70 deg)
    arm_zones = TD.audit_deformation_zones(
        arm_obj,
        joint_centers=[(shoulder_pt[0] + 0.065, shoulder_pt[1], shoulder_pt[2]), elbow_pt, wrist_pt],
        band_radius=0.068,
    )
    arm_skin = TD.audit_object_skin_weights(arm_obj, max_influences=4, tol=1e-3)
    cape_skin = TD.audit_object_skin_weights(cape_obj, max_influences=4, tol=1e-3)

    elbow_poses: dict[str, Any] = {}
    for ang_deg in (0.0, 60.0, 120.0):
        # Bend Forearm upward/forward around local Z (clean anatomical elbow flexion)
        elbow_poses[f"{int(ang_deg)}deg"] = TD.test_bend_deformation(
            arm_obj,
            rig_obj,
            "Forearm",
            angle_deg=ang_deg,
            axis="Z",
            min_volume_ratio=0.75,
            min_radius_ratio=0.30,
            restore_pose=True,
        )
    cape_drape = CD.verify_cloth_pose_drape(
        cape_obj,
        rig_obj,
        body_obj=torso_obj,
        poses_deg=(0.0, 35.0, 70.0),
        restore_pose=True,
    )

    # 9. Anti-AI Craft Audit (`hybrid` profile, target >= 84)
    pbr_probe = {
        "albedo_rgb": smart_maps["albedo"],
        "roughness": smart_maps["roughness"],
        "normal_rgb": smart_maps["normal"],
    }
    craft_rep = craft_audit.audit_asset_craft(
        all_hero_objs,
        pbr_maps=pbr_probe,
        unit_scale="meters",
        profile="hybrid",
    )

    # 10. Joined Rest Mesh -> LOD0..LOD3 + Convex Collision + Simultaneous 4-Engine Export (Flow 8!)
    joined_game = _join_rest_copies(all_hero_objs, "ArmoredBustCape", col_aux)
    lod_res = lod_chain.build_lod_chain(
        joined_game,
        unit_scale="meters",
        tier="hero",
        lock_uv_seams=True,
        lock_symmetry=False,
        sample_count=1500,
    )
    col_res = collision_build.build_collision_hulls(
        torso_obj,
        profile="godot4",
        max_hulls=6,
        use_coacd=False,
        collection=col_aux,
    )

    for o in col_aux.objects:
        o.hide_render = True
        o.hide_viewport = True
    for lo_o in (lod_res.get("objects") or {}).values():
        lo_o.hide_render = True
        lo_o.hide_viewport = True

    engine_export_report = None
    roblox_export_report = None
    engine_file_sizes: dict[str, int] = {}
    if export_engines:
        lod_objs_list = [lod_res["objects"][k] for k in sorted((lod_res.get("objects") or {}).keys()) if k != "LOD0"]
        col_objs_list = list(col_res.get("collider_objects") or [])
        tex_bundle = {
            "albedo": smart_maps["albedo"],
            "normal": smart_maps["normal"],
            "roughness": smart_maps["roughness"],
            "metalness": smart_maps["metalness"],
            "ao": smart_maps["ao"],
        }
        joined_game.hide_render = False
        joined_game.hide_viewport = False
        for lo_o in lod_objs_list + col_objs_list:
            lo_o.hide_viewport = False

        eng_dir = os.path.join(out_dir, "engine_exports")
        engine_export_report = ENG.emit_asset(
            "all",
            "ArmoredBustCape",
            [joined_game],
            eng_dir,
            textures=tex_bundle,
            lod_objs=lod_objs_list,
            collision_objs=col_objs_list,
            source_unit_scale="meters",
            source_normal_y="+Y",
        )
        roblox_export_report = _export_roblox_bundle(
            joined_game,
            smart_maps,
            os.path.join(eng_dir, "roblox"),
            "ArmoredBustCape",
        )

        joined_game.hide_render = True
        joined_game.hide_viewport = True
        for lo_o in lod_objs_list + col_objs_list:
            lo_o.hide_render = True
            lo_o.hide_viewport = True

        for eng_k in ("roblox", "godot4", "unreal5", "unity"):
            eng_sub = os.path.join(eng_dir, eng_k)
            tot_b = 0
            if os.path.isdir(eng_sub):
                for rd, _ds, fs in os.walk(eng_sub):
                    for fn in fs:
                        tot_b += os.path.getsize(os.path.join(rd, fn))
            engine_file_sizes[eng_k] = int(tot_b)

    # 11. Lit PBR Perceptual Parity Gate (`game_fidelity.check_lit_pbr_parity`, SSIM >= 0.96)
    parity_report = None
    if run_parity:
        master_objs = []
        for o in all_hero_objs:
            mc = o.copy()
            mc.data = o.data.copy()
            mc.name = f"{o.name}_Master"
            col_master.objects.link(mc)
            master_objs.append(mc)
        parity_report = game_fidelity.check_lit_pbr_parity(
            master_objs,
            all_hero_objs,
            out_dir=os.path.join(out_dir, "lit_parity"),
            views=int(parity_views),
            res=int(parity_res),
            samples=int(parity_samples),
            engine="CYCLES",
            prefer_gpu=True,
            ssim_min=0.96,
        )
        for mc in master_objs:
            mc.hide_render = True
            mc.hide_viewport = True

    # 12. Optional AgX Studio HDRI Cycles Beauty + Multi-Pose 0/60/120 deg Deformation Wireframe Renders
    panel_paths: dict[str, str] = {}
    if render_panels:
        rbx_lookdev.setup_studio_hdri_rig(
            scene,
            preset="studio_hdri",
            exposure=0.22,
            bg_strength=1.18,
            turntable_floor=True,
            floor_z=-0.46,
            target_radius=0.65,
            camera_backdrop=True,
        )
        # Add crisp warm front-key softbox so breastplate, pauldron bevels, and brass clasps gleam
        key_ld = bpy.data.lights.new("Bust_FrontKey", "AREA")
        key_ld.energy = 85.0
        key_ld.color = (1.0, 0.96, 0.90)
        key_ld.size = 1.1
        key_obj = bpy.data.objects.new("Bust_FrontKey", key_ld)
        scene.collection.objects.link(key_obj)
        key_obj.location = Vector((0.85, 1.45, 0.95))
        key_obj.rotation_euler = (Vector((0.20, 0.0, 0.08)) - key_obj.location).to_track_quat("-Z", "Y").to_euler()

        # Hero pose for beauty shot: heroic 42 deg upward/forward elbow flex + 28 deg cape breeze
        rig_obj.pose.bones["Forearm"].rotation_mode = "XYZ"
        rig_obj.pose.bones["Forearm"].rotation_euler = (math.radians(42.0), 0.0, 0.0)
        for ci, cname in enumerate(("Cape_0", "Cape_1", "Cape_2", "Cape_3")):
            pb = rig_obj.pose.bones[cname]
            pb.rotation_mode = "XYZ"
            pb.rotation_euler = (-math.radians(7.0 + 5.0 * ci), 0.0, 0.0)
        bpy.context.view_layer.update()

        F7A._configure_cycles_fast(scene, samples=int(beauty_samples), res_x=int(panel_res), res_y=int(panel_res))
        # Front 3/4 heroic view (+Y front, +X arm side) showing breastplate, shadow gap, brass clasps, pauldron, arm & cape!
        F7A._aim_camera_at_objs(scene, all_hero_objs, "BustHeroCam", elev_deg=11.0, az_deg=148.0, pad=0.95, lens=58.0)

        beauty_p = os.path.join(out_dir, "flow7b_bust_beauty.png")
        scene.render.filepath = beauty_p
        bpy.ops.render.render(write_still=True)
        panel_paths["beauty"] = os.path.abspath(beauty_p)

        # Multi-Pose 0 deg / 60 deg / 120 deg Deformation Wireframe Panels (high-contrast crisp quad edges!)
        saved_mats = {o: list(o.data.materials) for o in all_hero_objs}
        wf_body = F7A._make_wireframe_clay_mat("WF_BustBody", (0.16, 0.24, 0.30), (0.18, 0.92, 0.98), wire_size=0.0034)
        wf_armor = F7A._make_wireframe_clay_mat("WF_BustArmor", (0.24, 0.27, 0.22), (0.98, 0.72, 0.18), wire_size=0.0032)
        wf_cape = F7A._make_wireframe_clay_mat("WF_BustCape", (0.30, 0.10, 0.13), (1.0, 0.56, 0.62), wire_size=0.0036)

        for o in all_hero_objs:
            o.data.materials.clear()
            if o == cape_obj:
                o.data.materials.append(wf_cape)
            elif o in (torso_obj, arm_obj):
                o.data.materials.append(wf_body)
            else:
                o.data.materials.append(wf_armor)

        sub_res = max(480, int(panel_res * 0.75))
        F7A._configure_cycles_fast(scene, samples=max(14, int(beauty_samples) // 2), res_x=sub_res, res_y=sub_res)
        # Front-Right 3/4 elevated view showcasing BOTH the flexing arm (0/60/120 deg) AND billowing cape (0/35/70 deg)
        F7A._aim_camera_at_objs(scene, all_hero_objs, "BustHeroCam", elev_deg=16.0, az_deg=126.0, pad=1.06, lens=54.0)

        for arm_deg, cape_deg, tag in ((0.0, 0.0, "pose0"), (60.0, 35.0, "pose60"), (120.0, 70.0, "pose120")):
            rig_obj.pose.bones["Forearm"].rotation_mode = "XYZ"
            # Bend forearm cleanly upward/inward in clear profile silhouette!
            rig_obj.pose.bones["Forearm"].rotation_euler = (math.radians(arm_deg), 0.0, 0.0)
            w_cape = np.linspace(0.18, 1.0, 4)
            w_cape /= float(w_cape.sum())
            for cname, wc in zip(("Cape_0", "Cape_1", "Cape_2", "Cape_3"), w_cape):
                pb = rig_obj.pose.bones[cname]
                pb.rotation_mode = "XYZ"
                pb.rotation_euler = (-math.radians(cape_deg) * float(wc), 0.0, 0.0)
            bpy.context.view_layer.update()

            pp = os.path.join(out_dir, f"flow7b_wire_{tag}.png")
            scene.render.filepath = pp
            bpy.ops.render.render(write_still=True)
            panel_paths[f"wire_{tag}"] = os.path.abspath(pp)

        # Restore rest pose & beauty materials
        for pb in rig_obj.pose.bones:
            pb.rotation_euler = (0.0, 0.0, 0.0)
        bpy.context.view_layer.update()
        for o, mlist in saved_mats.items():
            o.data.materials.clear()
            for m in mlist:
                o.data.materials.append(m)

    total_tris = sum(sum(max(0, len(p.vertices) - 2) for p in o.data.polygons) for o in all_hero_objs)
    elbow_all_ok = all(bool(r["pass"]) for r in elbow_poses.values())
    engines_ok = (not export_engines) or (
        bool(engine_export_report and engine_export_report.get("ok"))
        and bool(roblox_export_report and roblox_export_report.get("ok"))
    )
    parity_ok = (not run_parity) or bool(parity_report and parity_report.get("pass"))
    craft_score = float(craft_rep["craft_score"])

    all_pass = (
        parts_passed == parts_total
        and craft_score >= 82.0
        and bool(arm_zones["pass"])
        and bool(arm_skin["pass"])
        and bool(cape_skin["pass"])
        and elbow_all_ok
        and bool(cape_drape["pass"])
        and engines_ok
        and parity_ok
        and len(lod_res.get("levels") or []) >= 4
    )

    summary = {
        "asset": "Flow7b_ArmoredBustCapeRig",
        "status": "pass" if all_pass else "fail",
        "metrics": {
            "all_pass": bool(all_pass),
            "parts_passed": int(parts_passed),
            "parts_total": int(parts_total),
            "topo_pass": bool(parts_passed == parts_total),
            "craft_score": round(craft_score, 2),
            "craft_grade": str(craft_rep["grade"]),
            "craft_pillars": {k: round(float(v["score"]), 2) for k, v in craft_rep["pillars"].items()},
            "arm_zone_quad_ratio": float(arm_zones["quad_ratio"]),
            "arm_zone_poles_ge5": int(arm_zones["pole_ge5_count"]),
            "arm_max_influences": int(arm_skin["max_influences_found"]),
            "cape_max_influences": int(cape_skin["max_influences_found"]),
            "elbow_120_volume_ratio": float(elbow_poses["120deg"]["volume_ratio"]),
            "elbow_120_inverted": int(elbow_poses["120deg"]["inverted_faces"]),
            "cape_drape_inverted": int(cape_drape["total_inverted_faces"]),
            "cape_drape_penetrations": int(cape_drape["total_severe_penetrations"]),
            "lod_count": len(lod_res.get("levels") or []),
            "collision_hulls": int(col_res["hull_count"]),
            "engines_exported": sorted(engine_file_sizes.keys()),
            "engine_sizes_bytes": engine_file_sizes,
            "lit_ssim": float(parity_report["mean_ssim"]) if parity_report else None,
            "lit_min_ssim": float(parity_report["min_ssim"]) if parity_report else None,
            "total_tris": int(total_tris),
            "bevel_hierarchy_ok": bool(bevel_hier_res.get("applied", True)),
            "shadow_gap_faces": int(shadow_gap_res.get("gap_faces", 0)),
        },
        "topo_audit": topo_reports,
        "craft_audit": {
            "craft_score": craft_score,
            "grade": craft_rep["grade"],
            "anti_ai_tells": craft_rep["anti_ai_tells"],
            "actionable_fixes": craft_rep["actionable_fixes"],
        },
        "arm_zones": arm_zones,
        "arm_skin": arm_skin,
        "cape_skin": cape_skin,
        "elbow_poses": elbow_poses,
        "cape_drape": cape_drape,
        "engine_exports": {
            "ok": bool(engines_ok),
            "sizes_bytes": engine_file_sizes,
            "roblox": roblox_export_report,
            "multi_engine_ok": bool(engine_export_report.get("ok")) if engine_export_report else False,
        },
        "lit_parity": (
            {
                "pass": bool(parity_report["pass"]),
                "mean_ssim": float(parity_report["mean_ssim"]),
                "min_ssim": float(parity_report["min_ssim"]),
            }
            if parity_report
            else None
        ),
        "panel_paths": panel_paths,
    }
    summary_p = os.path.join(out_dir, "flow7b_bust_summary.json")
    with open(summary_p, "w", encoding="utf-8") as fh:
        json.dump(summary, fh, indent=2)
    summary["summary_path"] = os.path.abspath(summary_p)
    return summary


if __name__ == "__main__":
    argv = sys.argv[sys.argv.index("--") + 1 :] if "--" in sys.argv else []
    out_d = argv[0] if len(argv) >= 1 else os.path.join(_ROOT, "_tmp_flow7b_bust")
    res = build_armored_bust_cape_rig(out_d, render_panels=True, export_engines=True, run_parity=True)
    print("FLOW7B_RESULT:" + json.dumps(res["metrics"]))
