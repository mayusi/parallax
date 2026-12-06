"""arch_blender.py — Blender bmesh hero architecture builder for style_packs/*.json.

Starts from `arch_kit.py` exact socket/aperture dimensions and upgrades each module
(`portal_8`, `window_4`, `wall_4`, `wall_8`, `roof_4`, `parapet_4`, `plinth_4`,
`cornice_4`, `pilaster_1`, `ground_4`) with:
  - Style-specific architectural geometry:
      * medieval_stone    — pointed arch voussoirs/keystone, crenellations, corbels, mullions
      * japanese_timber   — curved kawara eaves, exposed rafters, shoji muntin lattice, hinoki beams
      * cyberpunk_concrete— recessed conduits, louvered AC housings, cantilevered fins, neon channels
      * modern_urban      — precast stone coping/parapets, recessed brick reveals, anodized mullions
      * desert_sandstone  — protruding palm-timber vigas, arched wall niches, stepped adobe merlons
      * scifi_industrial  — chamfered octagonal bulkheads, structural ribs, viewport bezels
  - Real `bmesh` edge bevels (`clamp_overlap=True`) and weighted face normals
  - Strip-bounded planar UVs at `35..70 px/stud` mapped onto 2 shared hybrid PBR trim sheets
    compiled via `kit/world/trims_pbr.py` (<= 6 maps total)
  - Roblox-ready `.fbx` (180-deg Z pre-turn) + `.mesh.json` + `.preview.png` + `meshes.json`

Standalone CLI (headless Blender):
    blender -b --factory-startup --python-exit-code 2 -P kit/world/arch_blender.py -- \
        --style japanese_timber --module portal_8 --out build/worldmeshes \
        [--name arch_japanese_timber_portal_8] [--size 1024] [--no-preview]
"""

import base64
import json
import math
import os
import shutil
import struct
import sys

import bmesh
import bpy
from mathutils import Matrix, Vector

_HERE = os.path.dirname(os.path.abspath(__file__))
if _HERE not in sys.path:
    sys.path.insert(0, _HERE)

import arch_kit  # noqa: E402
import trims_pbr  # noqa: E402

MAX_TRIS = arch_kit.MAX_TRIS
INSET_PX = arch_kit.INSET_PX
DENSITY_RANGE = arch_kit.DENSITY_RANGE

SUPPORTED_MODULES = (
    "portal_8",
    "window_4",
    "wall_4",
    "wall_8",
    "roof_4",
    "parapet_4",
    "plinth_4",
    "cornice_4",
    "pilaster_1",
    "ground_4",
)


def to_blender(p):
    """Convert Roblox (x, y_up, z_front) to Blender Z-up (x, -z, y) (det=+1)."""
    return (float(p[0]), -float(p[2]), float(p[1]))


def to_roblox(p):
    """Convert Blender Z-up (bx, by, bz) to Roblox (x, y_up, z_front)."""
    return (float(p[0]), float(p[2]), -float(p[1]))


# ------------------------------------------------------------------ bmesh solid builder
class _HeroSheetMesh:
    """Single-sheet bmesh accumulator with per-face strip tagging and bevel/UV support."""

    def __init__(self, sheet_key, layout, sheet_px=1024):
        self.sheet_key = sheet_key
        self.layout = layout
        self.sheet_px = float(sheet_px)
        self.px_per_stud = max(DENSITY_RANGE[0], min(DENSITY_RANGE[1], self.sheet_px / 16.0))
        self.span_studs = self.sheet_px / self.px_per_stud

        self.bm = bmesh.new()
        self.strip_layer = self.bm.faces.layers.int.new("strip_idx")
        self.strip_names = list(layout.keys())
        self.strip_to_idx = {name: idx for idx, name in enumerate(self.strip_names)}

    def _idx(self, strip_name):
        if strip_name in self.strip_to_idx:
            return self.strip_to_idx[strip_name]
        return 0

    def box(self, x0, x1, y0, y1, z0, z1, strip_name, top_strip=None):
        """Add a watertight axis-aligned box in Roblox coordinates."""
        if x1 <= x0 + 1e-5 or y1 <= y0 + 1e-5 or z1 <= z0 + 1e-5:
            return
        bx0, bx1 = float(x0), float(x1)
        by0, by1 = -float(z1), -float(z0)
        bz0, bz1 = float(y0), float(y1)
        cx, cy, cz = 0.5 * (bx0 + bx1), 0.5 * (by0 + by1), 0.5 * (bz0 + bz1)
        sx, sy, sz = bx1 - bx0, by1 - by0, bz1 - bz0
        mat = Matrix.Translation((cx, cy, cz)) @ Matrix.Diagonal((sx, sy, sz, 1.0))
        ret = bmesh.ops.create_cube(self.bm, size=1.0, matrix=mat)
        verts = set(ret["verts"])
        sidx = self._idx(strip_name)
        tidx = self._idx(top_strip) if top_strip else sidx
        for f in self.bm.faces:
            if all(v in verts for v in f.verts):
                f.normal_update()
                f[self.strip_layer] = tidx if f.normal.z > 0.7 else sidx

    def prism_xy(self, pts_xy, z0, z1, strip_name):
        """Add a watertight solid extruded from a 2D Roblox XY polygon across [z0, z1]."""
        if len(pts_xy) < 3 or z1 <= z0 + 1e-5:
            return
        # Ensure CCW in XY plane so front (+Z) cap faces outward
        area2 = sum(
            pts_xy[i][0] * pts_xy[(i + 1) % len(pts_xy)][1]
            - pts_xy[(i + 1) % len(pts_xy)][0] * pts_xy[i][1]
            for i in range(len(pts_xy))
        )
        pts = list(pts_xy) if area2 > 0 else list(reversed(pts_xy))
        if abs(area2) < 1e-7:
            return
        n = len(pts)
        sidx = self._idx(strip_name)
        vb = [self.bm.verts.new(to_blender((x, y, z0))) for (x, y) in pts]
        vf = [self.bm.verts.new(to_blender((x, y, z1))) for (x, y) in pts]
        created = []
        try:
            created.append(self.bm.faces.new(list(reversed(vb))))
            created.append(self.bm.faces.new(vf))
            for i in range(n):
                j = (i + 1) % n
                created.append(self.bm.faces.new((vb[i], vb[j], vf[j], vf[i])))
        except ValueError:
            return
        for f in created:
            f[self.strip_layer] = sidx

    def prism_yz(self, pts_yz, x0, x1, strip_name):
        """Add a watertight solid extruded from a 2D Roblox (y, z) profile across [x0, x1]."""
        if len(pts_yz) < 3 or x1 <= x0 + 1e-5:
            return
        area2 = sum(
            pts_yz[i][0] * pts_yz[(i + 1) % len(pts_yz)][1]
            - pts_yz[(i + 1) % len(pts_yz)][0] * pts_yz[i][1]
            for i in range(len(pts_yz))
        )
        pts = list(pts_yz) if area2 > 0 else list(reversed(pts_yz))
        if abs(area2) < 1e-7:
            return
        n = len(pts)
        sidx = self._idx(strip_name)
        vl = [self.bm.verts.new(to_blender((x0, y, z))) for (y, z) in pts]
        vr = [self.bm.verts.new(to_blender((x1, y, z))) for (y, z) in pts]
        created = []
        try:
            created.append(self.bm.faces.new(list(reversed(vl))))
            created.append(self.bm.faces.new(vr))
            for i in range(n):
                j = (i + 1) % n
                created.append(self.bm.faces.new((vl[i], vl[j], vr[j], vr[i])))
        except ValueError:
            return
        for f in created:
            f[self.strip_layer] = sidx

    def cylinder(self, p0, p1, radius, strip_name, segs=8):
        """Add a watertight capped cylinder from Roblox point p0 to p1."""
        a = Vector(to_blender(p0))
        b = Vector(to_blender(p1))
        delta = b - a
        length = delta.length
        if length < 1e-4 or radius < 1e-4:
            return
        mid = 0.5 * (a + b)
        quat = Vector((0.0, 0.0, 1.0)).rotation_difference(delta.normalized())
        mat = Matrix.Translation(mid) @ quat.to_matrix().to_4x4()
        ret = bmesh.ops.create_cone(
            self.bm,
            cap_ends=True,
            cap_tris=False,
            segments=int(segs),
            radius1=float(radius),
            radius2=float(radius),
            depth=float(length),
            matrix=mat,
        )
        verts = set(ret["verts"])
        sidx = self._idx(strip_name)
        for f in self.bm.faces:
            if all(v in verts for v in f.verts):
                f[self.strip_layer] = sidx

    def finalize(self, obj_name, material, bevel_width=0.045, bevel_segments=1):
        """Apply bevels, outward normals, strip-bounded UVs, and weighted face normals."""
        bm = self.bm
        if not bm.faces:
            bm.free()
            return None, {"tris": 0, "beveled_edge_ratio": 0.0, "px_per_stud": self.px_per_stud}

        bmesh.ops.recalc_face_normals(bm, faces=list(bm.faces))
        bm.edges.ensure_lookup_table()
        bm.faces.ensure_lookup_table()

        # Tag existing faces before bevel so new bevel faces can inherit neighbor strips
        orig_faces = set(bm.faces)
        sharp_edges = [
            e for e in bm.edges
            if len(e.link_faces) == 2 and e.calc_face_angle(0.0) >= math.radians(38.0)
        ]

        if sharp_edges and bevel_width > 1e-4:
            ret = bmesh.ops.bevel(
                bm,
                geom=sharp_edges,
                offset=float(bevel_width),
                offset_type="OFFSET",
                segments=int(bevel_segments),
                profile=0.5,
                affect="EDGES",
                clamp_overlap=True,
            )
            new_faces = [f for f in ret.get("faces", []) if f.is_valid]
            for nf in new_faces:
                if nf in orig_faces:
                    continue
                counts = {}
                for e in nf.edges:
                    for lf in e.link_faces:
                        if lf is not nf and lf in orig_faces:
                            idx = lf[self.strip_layer]
                            counts[idx] = counts.get(idx, 0) + 1
                if counts:
                    nf[self.strip_layer] = max(counts, key=counts.get)

        bmesh.ops.recalc_face_normals(bm, faces=list(bm.faces))
        bm.edges.ensure_lookup_table()
        bm.faces.ensure_lookup_table()

        # Measure beveled edge ratio (chamfer edges 5..78 deg vs all non-planar edges > 5 deg)
        non_planar = 0
        beveled_edges = 0
        for e in bm.edges:
            if len(e.link_faces) == 2:
                ang = math.degrees(e.calc_face_angle(0.0))
                if ang > 5.0:
                    non_planar += 1
                    if ang < 78.0:
                        beveled_edges += 1
        beveled_ratio = (beveled_edges / non_planar) if non_planar > 0 else 0.0

        # Assign strip-bounded planar UVs at exact px_per_stud (35..70 px/stud)
        uv_layer = bm.loops.layers.uv.verify()
        for f in bm.faces:
            f.normal_update()
            sidx = f[self.strip_layer]
            sname = self.strip_names[sidx] if 0 <= sidx < len(self.strip_names) else self.strip_names[0]
            info = self.layout[sname]
            top_px = float(info["top_px"])
            h_px = float(info["height_px"])
            strip_h_studs = max(0.25, (h_px - 2.0 * INSET_PX) / self.px_per_stud)

            n_rbx = Vector(to_roblox(f.normal))
            if n_rbx.length < 1e-6:
                n_rbx = Vector((0.0, 0.0, 1.0))
            else:
                n_rbx.normalize()

            if abs(n_rbx.y) > 0.88:
                u_vec = Vector((1.0, 0.0, 0.0))
                v_vec = n_rbx.cross(u_vec)
                if v_vec.length < 1e-6:
                    v_vec = Vector((0.0, 0.0, -1.0))
                else:
                    v_vec.normalize()
            else:
                ref_v = Vector((0.0, 1.0, 0.0))
                u_vec = ref_v.cross(n_rbx)
                if u_vec.length < 1e-6:
                    u_vec = Vector((1.0, 0.0, 0.0))
                else:
                    u_vec.normalize()
                v_vec = n_rbx.cross(u_vec).normalized()

            rbx_pts = [Vector(to_roblox(loop.vert.co)) for loop in f.loops]
            vs = [p.dot(v_vec) for p in rbx_pts]
            v_min = min(vs)
            for loop, p, vv in zip(f.loops, rbx_pts, vs):
                u = p.dot(u_vec) / self.span_studs
                rel_v = min(max(0.0, vv - v_min), strip_h_studs)
                row = top_px + h_px - INSET_PX - rel_v * self.px_per_stud
                row = min(max(row, top_px + INSET_PX), top_px + h_px - INSET_PX)
                v_uv = 1.0 - row / self.sheet_px
                loop[uv_layer].uv = (u, v_uv)

        me = bpy.data.meshes.new(obj_name)
        bm.to_mesh(me)
        bm.free()
        me.update()

        # Enable smooth shading and mark extreme creases sharp before weighted normals
        for p in me.polygons:
            p.use_smooth = True
        if material is not None:
            me.materials.append(material)

        obj = bpy.data.objects.new(obj_name, me)
        bpy.context.collection.objects.link(obj)
        bpy.context.view_layer.objects.active = obj
        obj.select_set(True)

        # Apply Blender Weighted Normal modifier (area-weighted face normals)
        try:
            wn = obj.modifiers.new("WeightedNormal", "WEIGHTED_NORMAL")
            wn.weight = 50
            wn.keep_sharp = True
            bpy.ops.object.modifier_apply(modifier=wn.name)
        except Exception:
            pass

        tris = sum(max(0, len(p.vertices) - 2) for p in obj.data.polygons)
        return obj, {
            "tris": tris,
            "beveled_edge_ratio": round(float(beveled_ratio), 4),
            "px_per_stud": round(float(self.px_per_stud), 2),
        }


class _HeroBuilder:
    """Routes strip geometry calls to the owning trim sheet's `_HeroSheetMesh`."""

    def __init__(self, pack, sheet_px=1024):
        self.pack = pack
        self.style = pack["name"]
        self.sheet_px = int(sheet_px)
        self.layouts = {
            skey: arch_kit.strip_layout(pack, skey, size=self.sheet_px)
            for skey in sorted(pack["trim_sheets"])
        }
        self.sheets = {
            skey: _HeroSheetMesh(skey, self.layouts[skey], sheet_px=self.sheet_px)
            for skey in self.layouts
        }

    def sheet_for(self, strip_name):
        for skey in ("primary", "secondary"):
            if strip_name in self.layouts.get(skey, {}):
                return skey
        return next(iter(self.layouts.keys()))

    def _m(self, strip_name):
        return self.sheets[self.sheet_for(strip_name)]

    def box(self, x0, x1, y0, y1, z0, z1, strip_name, top_strip=None):
        skey = self.sheet_for(strip_name)
        t_strip = top_strip if (top_strip and self.sheet_for(top_strip) == skey) else None
        self.sheets[skey].box(x0, x1, y0, y1, z0, z1, strip_name, top_strip=t_strip)

    def prism_xy(self, pts_xy, z0, z1, strip_name):
        self._m(strip_name).prism_xy(pts_xy, z0, z1, strip_name)

    def prism_yz(self, pts_yz, x0, x1, strip_name):
        self._m(strip_name).prism_yz(pts_yz, x0, x1, strip_name)

    def cylinder(self, p0, p1, radius, strip_name, segs=8):
        self._m(strip_name).cylinder(p0, p1, radius, strip_name, segs=segs)


# ------------------------------------------------------------------ style-specific detailing
def _add_pointed_arch_hood(hb, cx, half_w, spring_y, rise, z0, z1, strip_name, segments=6, thick=0.38):
    """Build a pointed arch ring of stone voussoir prisms starting at `spring_y`."""
    half_segs = max(2, segments // 2)
    for side in (-1.0, 1.0):
        for i in range(half_segs):
            t0 = i / half_segs
            t1 = (i + 1) / half_segs
            a0 = t0 * (math.pi * 0.5)
            a1 = t1 * (math.pi * 0.5)
            # Pointed ogive curve from (cx + side*half_w, spring_y) to (cx, spring_y + rise)
            ix0 = cx + side * half_w * math.cos(a0)
            iy0 = spring_y + rise * math.sin(a0)
            ix1 = cx + side * half_w * math.cos(a1)
            iy1 = spring_y + rise * math.sin(a1)
            ox0 = cx + side * (half_w + thick) * math.cos(a0)
            oy0 = spring_y + (rise + thick) * math.sin(a0)
            ox1 = cx + side * (half_w + thick) * math.cos(a1)
            oy1 = spring_y + (rise + thick) * math.sin(a1)
            hb.prism_xy([(ix0, iy0), (ox0, oy0), (ox1, oy1), (ix1, iy1)], z0, z1, strip_name)
    # Protruding keystone at apex
    hb.box(cx - 0.24, cx + 0.24, spring_y + rise - 0.12, spring_y + rise + thick + 0.22, z0 - 0.04, z1 + 0.12, strip_name)


def _add_shoji_lattice(hb, x0, x1, y0, y1, z_center, strip_name, cols=3, rows=4):
    """Add delicate shoji timber muntins (`kumiko`) across a window opening."""
    bar = 0.07
    zt0, zt1 = z_center - 0.06, z_center + 0.09
    w = x1 - x0
    h = y1 - y0
    for c in range(1, cols):
        mx = x0 + w * (c / cols)
        hb.box(mx - bar * 0.5, mx + bar * 0.5, y0, y1, zt0, zt1, strip_name)
    for r in range(1, rows):
        my = y0 + h * (r / rows)
        hb.box(x0, x1, my - bar * 0.5, my + bar * 0.5, zt0, zt1, strip_name)


def _add_louver_unit(hb, x0, x1, y0, y1, z0, z1, strip_name, blades=4):
    """Add a recessed cyberpunk AC / ventilation louver box."""
    hb.box(x0, x1, y0, y1, z0, z1, strip_name)
    bh = (y1 - y0) / (blades + 1)
    for i in range(1, blades + 1):
        ly = y0 + i * bh
        hb.box(x0 + 0.08, x1 - 0.08, ly - 0.05, ly + 0.05, z1 - 0.04, z1 + 0.10, strip_name)


def _build_module_geometry(hb, pack, module_name):
    """Populate `_HeroBuilder` with base arch_kit dimensions + style-specific hero details."""
    style = pack["name"]
    G = float(pack["grid"])
    H = float(pack["floor_height"])
    W = float(pack["wall_thickness"])
    door = pack["door"]
    win = pack["window"]
    roof = pack.get("roof") or {}

    meta = {
        "module": module_name,
        "style": style,
        "grid": G,
        "sockets": {},
    }

    if module_name == "wall_4":
        hb.box(0.0, G, 0.0, H, -W, 0.0, "wall", top_strip="moulding")
        meta["sockets"] = {"left": [0.0, 0.0, 0.0], "right": [G, 0.0, 0.0]}
        if style == "medieval_stone":
            # Coursed stone belt moulding + corner quoin reliefs
            hb.box(0.0, G, H * 0.48, H * 0.48 + 0.45, -W - 0.08, 0.16, "moulding")
            for k in range(3):
                qy = 1.6 + k * 3.4
                hb.box(0.0, 0.55, qy, qy + 1.2, -W - 0.05, 0.12, "plinth")
        elif style == "japanese_timber":
            # Vertical hinoki posts + nageshi horizontal tie rail + timber plinth skirt
            hb.box(0.0, 0.34, 0.0, H, -W - 0.08, 0.16, "wood")
            hb.box(G - 0.34, G, 0.0, H, -W - 0.08, 0.16, "wood")
            hb.box(0.0, G, H * 0.72, H * 0.72 + 0.36, -W - 0.06, 0.14, "moulding")
            hb.box(0.0, G, 0.0, 0.65, -W - 0.06, 0.12, "plinth")
        elif style == "cyberpunk_concrete":
            # Brutalist horizontal panel reveal + vertical steel conduit pipes + louver box
            hb.box(0.0, G, H * 0.52, H * 0.52 + 0.32, -W - 0.08, 0.18, "plinth")
            hb.cylinder((0.55, 0.2, 0.14), (0.55, H - 0.2, 0.14), 0.09, "metal", segs=8)
            hb.cylinder((0.88, 0.2, 0.14), (0.88, H - 0.2, 0.14), 0.07, "metal", segs=8)
            _add_louver_unit(hb, G * 0.42, G - 0.45, 2.2, 4.2, -0.02, 0.38, "metal", blades=4)
            hb.box(0.25, G - 0.25, H - 0.9, H - 0.55, -0.02, 0.22, "wood")  # neon strip
        elif style == "modern_urban":
            # Precast stone belt course + recessed vertical pier pilasters
            hb.box(0.0, G, H - 0.75, H, -W - 0.12, 0.20, "moulding")
            hb.box(0.0, G, 0.0, 1.1, -W - 0.08, 0.14, "plinth")
            hb.box(0.0, 0.35, 1.1, H - 0.75, -W - 0.05, 0.12, "moulding")
        elif style == "desert_sandstone":
            # Protruding palm-timber vigas near roofline + shallow arched niche
            for vx in (0.7, G * 0.5, G - 0.7):
                hb.cylinder((vx, H - 1.1, -0.2), (vx, H - 1.1, 0.75), 0.16, "wood", segs=8)
            hb.box(G * 0.25, G * 0.75, 3.0, 3.35, -0.04, 0.22, "moulding")
            _add_pointed_arch_hood(hb, G * 0.5, G * 0.22, 6.2, 0.95, -0.04, 0.20, "moulding", segments=4, thick=0.26)
        elif style == "scifi_industrial":
            # Chamfered structural bulkhead ribs + angled armor panel + trim collar
            for rx in (0.35, G - 0.35):
                hb.prism_yz(
                    [(0.4, 0.0), (H - 0.4, 0.0), (H - 1.1, 0.32), (1.1, 0.32)],
                    rx - 0.22, rx + 0.22, "metal",
                )
            hb.box(0.65, G - 0.65, H * 0.45, H * 0.55, -0.02, 0.18, "moulding")
            hb.box(0.8, G - 0.8, 1.8, H * 0.42, -0.02, 0.12, "plinth")

    elif module_name == "wall_8":
        hb.box(0.0, 2 * G, 0.0, H, -W, 0.0, "wall", top_strip="moulding")
        hb.box(0.0, 2 * G, H - 0.8, H, -W - 0.15, 0.18, "moulding")
        meta["sockets"] = {"left": [0.0, 0.0, 0.0], "right": [2 * G, 0.0, 0.0]}
        if style == "japanese_timber":
            for px in (0.18, G, 2 * G - 0.18):
                hb.box(px - 0.18, px + 0.18, 0.0, H, -W - 0.08, 0.16, "wood")
        elif style == "cyberpunk_concrete":
            hb.cylinder((0.7, 0.2, 0.16), (0.7, H - 0.9, 0.16), 0.10, "metal", segs=8)
            hb.cylinder((2 * G - 0.7, 0.2, 0.16), (2 * G - 0.7, H - 0.9, 0.16), 0.10, "metal", segs=8)
            hb.box(1.2, 2 * G - 1.2, H - 1.35, H - 0.95, -0.02, 0.24, "wood")
        elif style == "desert_sandstone":
            for i in range(5):
                vx = 0.7 + i * ((2 * G - 1.4) / 4.0)
                hb.cylinder((vx, H - 1.2, -0.2), (vx, H - 1.2, 0.75), 0.16, "wood", segs=8)
        elif style == "scifi_industrial":
            for rx in (0.4, G, 2 * G - 0.4):
                hb.prism_yz([(0.4, 0.0), (H - 0.9, 0.0), (H - 1.5, 0.30), (1.0, 0.30)], rx - 0.22, rx + 0.22, "metal")
        else:
            hb.box(G - 0.25, G + 0.25, 0.0, H - 0.8, -W - 0.08, 0.16, "moulding")

    elif module_name == "window_4":
        ww = min(float(win.get("width") or 2.2), G - 0.8)
        wsill = float(win.get("sill") or 3.4)
        wh = min(float(win.get("height") or 5.0), H - wsill - 1.4)
        lx0, lx1 = (G - ww) / 2.0, (G + ww) / 2.0
        wy1 = wsill + wh

        # Base pierced wall (matching arch_kit exact aperture)
        hb.box(0.0, G, 0.0, wsill, -W, 0.0, "wall")
        hb.box(0.0, lx0, wsill, wy1, -W, 0.0, "wall")
        hb.box(lx1, G, wsill, wy1, -W, 0.0, "wall")
        hb.box(0.0, G, wy1, H, -W, 0.0, "wall")
        # Beveled window sill + recessed glazing
        hb.box(lx0 - 0.24, lx1 + 0.24, wsill - 0.38, wsill + 0.10, -W - 0.14, 0.26, "moulding")
        hb.box(lx0 + 0.12, lx1 - 0.12, wsill + 0.10, wy1 - 0.12, -W * 0.56, -W * 0.44, "glass")

        meta["sockets"] = {"left": [0.0, 0.0, 0.0], "right": [G, 0.0, 0.0]}
        meta["aperture"] = {"width": ww, "height": wh, "sill": wsill}

        if style == "medieval_stone":
            # Pointed stone arch hood moulding + vertical mullion + transom
            hb.box(lx0 - 0.20, lx0 + 0.12, wsill, wy1, -W - 0.08, 0.16, "moulding")
            hb.box(lx1 - 0.12, lx1 + 0.20, wsill, wy1, -W - 0.08, 0.16, "moulding")
            _add_pointed_arch_hood(hb, G * 0.5, ww * 0.52, wy1 - 0.05, min(1.15, H - wy1 - 0.45), -0.05, 0.24, "moulding", segments=6, thick=0.28)
            hb.box(G * 0.5 - 0.08, G * 0.5 + 0.08, wsill + 0.10, wy1 - 0.10, -W * 0.60, -W * 0.32, "metal")
            hb.box(lx0 + 0.10, lx1 - 0.10, wsill + wh * 0.55 - 0.07, wsill + wh * 0.55 + 0.07, -W * 0.60, -W * 0.32, "metal")
        elif style == "japanese_timber":
            # Hinoki timber surround + projecting lintel + fine shoji lattice muntins
            hb.box(lx0 - 0.22, lx0 + 0.08, wsill, wy1 + 0.15, -W - 0.08, 0.18, "wood")
            hb.box(lx1 - 0.08, lx1 + 0.22, wsill, wy1 + 0.15, -W - 0.08, 0.18, "wood")
            hb.box(lx0 - 0.40, lx1 + 0.40, wy1, wy1 + 0.32, -W - 0.10, 0.34, "wood")
            _add_shoji_lattice(hb, lx0 + 0.10, lx1 - 0.10, wsill + 0.10, wy1 - 0.10, -W * 0.46, "wood", cols=3, rows=4)
        elif style == "cyberpunk_concrete":
            # Concrete sun-visor hood + under-sill louvered AC unit + vertical conduit + frame
            hb.box(lx0 - 0.28, lx1 + 0.28, wy1, wy1 + 0.36, -0.04, 0.62, "plinth")
            hb.box(lx0 - 0.14, lx0 + 0.08, wsill, wy1, -W * 0.7, 0.14, "metal")
            hb.box(lx1 - 0.08, lx1 + 0.14, wsill, wy1, -W * 0.7, 0.14, "metal")
            _add_louver_unit(hb, lx0 + 0.15, lx1 - 0.15, max(0.6, wsill - 1.9), wsill - 0.45, -0.02, 0.52, "metal", blades=4)
            hb.cylinder((0.25, 0.2, 0.14), (0.25, H - 0.2, 0.14), 0.08, "metal", segs=8)
        elif style == "modern_urban":
            # Precast stone lintel + anodized aluminum frame & mullions
            hb.box(lx0 - 0.26, lx1 + 0.26, wy1, wy1 + 0.46, -W - 0.10, 0.22, "moulding")
            hb.box(lx0, lx0 + 0.12, wsill + 0.10, wy1, -W * 0.65, -W * 0.25, "metal")
            hb.box(lx1 - 0.12, lx1, wsill + 0.10, wy1, -W * 0.65, -W * 0.25, "metal")
            hb.box(G * 0.5 - 0.06, G * 0.5 + 0.06, wsill + 0.10, wy1 - 0.08, -W * 0.62, -W * 0.28, "metal")
            hb.box(lx0 + 0.10, lx1 - 0.10, wsill + wh * 0.65 - 0.06, wsill + wh * 0.65 + 0.06, -W * 0.62, -W * 0.28, "metal")
        elif style == "desert_sandstone":
            # Deep niche surround + pointed desert arch + timber lintel beam + mashrabiya lattice
            hb.box(lx0 - 0.38, lx1 + 0.38, wy1, wy1 + 0.34, -W - 0.06, 0.28, "wood")
            _add_pointed_arch_hood(hb, G * 0.5, ww * 0.52, wy1 + 0.18, min(0.95, H - wy1 - 0.55), -0.04, 0.22, "moulding", segments=4, thick=0.26)
            _add_shoji_lattice(hb, lx0 + 0.12, lx1 - 0.12, wsill + 0.12, wy1 - 0.10, -W * 0.36, "wood", cols=3, rows=3)
        elif style == "scifi_industrial":
            # Chamfered armored viewport bezel with diagonal corner gussets
            bezel = 0.28
            hb.box(lx0 - bezel, lx1 + bezel, wy1 - 0.04, wy1 + bezel, -W * 0.6, 0.22, "metal")
            hb.box(lx0 - bezel, lx1 + bezel, wsill - bezel, wsill + 0.06, -W * 0.6, 0.22, "metal")
            hb.box(lx0 - bezel, lx0 + 0.06, wsill, wy1, -W * 0.6, 0.22, "metal")
            hb.box(lx1 - 0.06, lx1 + bezel, wsill, wy1, -W * 0.6, 0.22, "metal")
            # Corner diagonal chamfer plates inside viewport corners (still plenty open)
            c = 0.38
            hb.prism_xy([(lx0, wy1), (lx0 + c, wy1), (lx0, wy1 - c)], -W * 0.62, 0.24, "plinth")
            hb.prism_xy([(lx1, wy1), (lx1, wy1 - c), (lx1 - c, wy1)], -W * 0.62, 0.24, "plinth")
            hb.prism_xy([(lx0, wsill), (lx0, wsill + c), (lx0 + c, wsill)], -W * 0.62, 0.24, "plinth")
            hb.prism_xy([(lx1, wsill), (lx1 - c, wsill), (lx1, wsill + c)], -W * 0.62, 0.24, "plinth")

    elif module_name == "portal_8":
        dw = float(door["width"])
        dh = float(door["height"])
        dx0, dx1 = G - dw / 2.0, G + dw / 2.0

        # Base pierced portal walls (100% preserving R6/R15 clear doorway [dx0..dx1] x [0..dh])
        hb.box(0.0, dx0, 0.0, H, -W, 0.0, "wall")
        hb.box(dx1, 2 * G, 0.0, H, -W, 0.0, "wall")
        hb.box(dx0, dx1, dh, H, -W, 0.0, "wall")
        # Threshold sill (low step matching arch_kit)
        hb.box(dx0 + 0.15, dx1 - 0.15, 0.0, 0.22, -W, 0.18, "wood")

        meta["sockets"] = {"left": [0.0, 0.0, 0.0], "right": [2 * G, 0.0, 0.0]}
        meta["aperture"] = {"width": dw, "height": dh}

        if style == "medieval_stone":
            # Stepped jamb pilasters + pointed gothic arch voussoirs + protruding keystone
            hb.box(dx0 - 0.48, dx0, 0.0, dh + 0.15, -W - 0.14, 0.26, "moulding")
            hb.box(dx1, dx1 + 0.48, 0.0, dh + 0.15, -W - 0.14, 0.26, "moulding")
            hb.box(dx0 - 0.62, dx0 + 0.04, 0.0, 1.4, -W - 0.20, 0.34, "plinth")
            hb.box(dx1 - 0.04, dx1 + 0.62, 0.0, 1.4, -W - 0.20, 0.34, "plinth")
            arch_rise = min(2.2, max(1.1, H - dh - 0.75))
            _add_pointed_arch_hood(hb, G, dw * 0.5 + 0.10, dh, arch_rise, -0.06, 0.34, "moulding", segments=8, thick=0.42)
        elif style == "japanese_timber":
            # Hinoki gateway posts + double-tiered nuki tie-beam + overhanging lintel & brackets
            hb.box(dx0 - 0.44, dx0, 0.0, dh + 0.85, -W - 0.14, 0.24, "wood")
            hb.box(dx1, dx1 + 0.44, 0.0, dh + 0.85, -W - 0.14, 0.24, "wood")
            # Stone post shoes (soseki)
            hb.box(dx0 - 0.56, dx0 + 0.02, 0.0, 0.9, -W - 0.20, 0.32, "plinth")
            hb.box(dx1 - 0.02, dx1 + 0.56, 0.0, 0.9, -W - 0.20, 0.32, "plinth")
            # Double tie-beam header (kasagi / nuki)
            hb.box(dx0 - 0.85, dx1 + 0.85, dh, dh + 0.42, -W - 0.16, 0.36, "wood")
            hb.box(dx0 - 1.15, dx1 + 1.15, dh + 0.88, dh + 1.32, -W - 0.22, 0.55, "moulding")
            # Bracket blocks between the two beams
            for bx in (dx0 - 0.22, G, dx1 + 0.22):
                hb.box(bx - 0.24, bx + 0.24, dh + 0.42, dh + 0.88, -0.08, 0.42, "wood")
        elif style == "cyberpunk_concrete":
            # Heavy chamfered concrete surround + twin conduits + overhead neon signage bar
            hb.box(dx0 - 0.52, dx0, 0.0, dh + 0.55, -W - 0.14, 0.32, "plinth")
            hb.box(dx1, dx1 + 0.52, 0.0, dh + 0.55, -W - 0.14, 0.32, "plinth")
            hb.box(dx0 - 0.65, dx1 + 0.65, dh, dh + 0.65, -W - 0.16, 0.52, "plinth")
            # Neon header housing
            hb.box(dx0 - 0.35, dx1 + 0.35, dh + 0.72, dh + 1.42, -0.02, 0.42, "wood")
            # Vertical conduit pipes beside jambs
            hb.cylinder((dx0 - 0.75, 0.2, 0.18), (dx0 - 0.75, H - 0.4, 0.18), 0.10, "metal", segs=8)
            hb.cylinder((dx1 + 0.75, 0.2, 0.18), (dx1 + 0.75, H - 0.4, 0.18), 0.10, "metal", segs=8)
        elif style == "modern_urban":
            # Precast stone portal surround + recessed storefront transom + metal frame
            hb.box(dx0 - 0.42, dx0, 0.0, dh + 0.45, -W - 0.12, 0.24, "moulding")
            hb.box(dx1, dx1 + 0.42, 0.0, dh + 0.45, -W - 0.12, 0.24, "moulding")
            hb.box(dx0 - 0.55, dx1 + 0.55, dh, dh + 0.62, -W - 0.16, 0.38, "moulding")
            hb.box(dx0 - 0.15, dx1 + 0.15, dh + 0.68, min(H - 0.5, dh + 1.95), -0.04, 0.16, "glass")
            hb.box(G - 0.08, G + 0.08, dh + 0.68, min(H - 0.5, dh + 1.95), -0.02, 0.20, "metal")
        elif style == "desert_sandstone":
            # Stepped sandstone jambs + pointed desert arch + row of projecting timber vigas
            hb.box(dx0 - 0.52, dx0, 0.0, dh + 0.2, -W - 0.12, 0.28, "moulding")
            hb.box(dx1, dx1 + 0.52, 0.0, dh + 0.2, -W - 0.12, 0.28, "moulding")
            arch_rise = min(1.9, max(1.0, H - dh - 1.1))
            _add_pointed_arch_hood(hb, G, dw * 0.5 + 0.08, dh, arch_rise, -0.06, 0.30, "moulding", segments=6, thick=0.38)
            for i in range(4):
                vx = dx0 - 0.3 + i * ((dw + 0.6) / 3.0)
                hb.cylinder((vx, H - 0.9, -0.2), (vx, H - 0.9, 0.85), 0.16, "wood", segs=8)
        elif style == "scifi_industrial":
            # Chamfered bulkhead frame + angled shoulder ribs + status light bar
            hb.box(dx0 - 0.55, dx0, 0.0, dh + 0.5, -W - 0.14, 0.34, "metal")
            hb.box(dx1, dx1 + 0.55, 0.0, dh + 0.5, -W - 0.14, 0.34, "metal")
            hb.box(dx0 - 0.55, dx1 + 0.55, dh, dh + 0.55, -W - 0.14, 0.38, "metal")
            # Outer chamfered ribs flanking the doorway
            hb.prism_xy(
                [(dx0 - 0.95, 0.0), (dx0 - 0.55, 0.0), (dx0 - 0.55, dh + 0.55), (dx0 - 0.95, dh - 0.45)],
                -0.04, 0.28, "plinth",
            )
            hb.prism_xy(
                [(dx1 + 0.55, 0.0), (dx1 + 0.95, 0.0), (dx1 + 0.95, dh - 0.45), (dx1 + 0.55, dh + 0.55)],
                -0.04, 0.28, "plinth",
            )
            # Overhead illuminated status bar
            hb.box(dx0 + 0.4, dx1 - 0.4, dh + 0.68, dh + 1.05, -0.02, 0.32, "wood")

    elif module_name == "roof_4":
        rkind = str(roof.get("kind") or "pitched").lower()
        overhang = float(roof.get("overhang") or 0.8)
        pitch_deg = float(roof.get("pitch_deg") or 30.0)
        roof_depth = max(4.0, 2.0 * G)
        rise = 1.5 if rkind == "flat" else max(2.0, math.tan(math.radians(pitch_deg)) * (roof_depth * 0.5))
        z_front = overhang
        z_back = -roof_depth * 0.5

        if style == "japanese_timber" or rkind == "eaves":
            # Curved kawara tile roof profile (sweeping upward-flared eaves!)
            segs = 6
            thick = 0.42
            top_pts = []
            bot_pts = []
            for i in range(segs + 1):
                t = i / segs  # 0 at eave front, 1 at ridge back
                z = z_front + (z_back - z_front) * t
                # Quadratic catenary-like sweep: gentle flare at eave, steeper toward ridge
                y = rise * (0.28 * t + 0.72 * (t ** 1.75))
                top_pts.append((y + thick, z))
                bot_pts.append((y, z))
            profile = top_pts + list(reversed(bot_pts))
            hb.prism_yz(profile, 0.0, G, "roof")
            # Ridge beam + tile cap
            hb.box(0.0, G, rise + thick - 0.05, rise + thick + 0.55, z_back - 0.25, z_back + 0.30, "moulding")
            # Exposed rafters (taruki) beneath the wide overhang
            for rx in (0.45, G * 0.5, G - 0.45):
                hb.cylinder((rx, 0.05, z_front - 0.15), (rx, rise * 0.38, z_back * 0.35), 0.12, "wood", segs=6)
        elif rkind == "flat":
            # Flat roof deck + coping curb
            hb.box(0.0, G, 0.0, 1.15, -roof_depth, overhang, "roof")
            hb.box(0.0, G, 1.15, 1.65, overhang - 0.55, overhang + 0.12, "moulding")
            if style == "desert_sandstone":
                for vx in (0.65, G * 0.5, G - 0.65):
                    hb.cylinder((vx, 0.45, -0.4), (vx, 0.45, overhang + 0.75), 0.15, "wood", segs=8)
        elif rkind == "beveled":
            # Beveled brutalist / sci-fi roof canopy with chamfered ribs
            profile = [
                (0.0, z_front),
                (0.55, z_front),
                (rise, z_back),
                (rise - 0.55, z_back),
                (-0.2, z_back * 0.5),
            ]
            hb.prism_yz(profile, 0.0, G, "roof")
            if style == "cyberpunk_concrete":
                _add_louver_unit(hb, 0.5, G - 0.5, rise * 0.45, rise * 0.45 + 1.2, z_back * 0.75, z_back * 0.35, "metal", blades=3)
                hb.box(0.0, G, 0.05, 0.38, z_front - 0.05, z_front + 0.18, "wood")
            else:
                # scifi_industrial truss ribs
                for rx in (0.32, G - 0.32):
                    hb.prism_yz([(0.0, z_front), (0.75, z_front), (rise + 0.25, z_back), (rise - 0.45, z_back)], rx - 0.18, rx + 0.18, "metal")
        else:
            # Pitched slate roof (medieval_stone / default) with eave fascia, ridge beam & corbels
            thick = 0.48
            profile = [
                (0.0, z_front),
                (thick, z_front),
                (rise + thick, z_back),
                (rise, z_back),
            ]
            hb.prism_yz(profile, 0.0, G, "roof")
            hb.box(0.0, G, rise + thick - 0.06, rise + thick + 0.45, z_back - 0.24, z_back + 0.24, "moulding")
            hb.box(0.0, G, -0.35, 0.22, -0.45, z_front, "moulding")
            for cx in (0.55, G - 0.55):
                hb.box(cx - 0.22, cx + 0.22, -0.85, -0.15, -0.25, z_front * 0.65, "plinth")

    elif module_name == "parapet_4":
        if style in ("medieval_stone", "desert_sandstone"):
            hb.box(0.0, G, 0.0, 1.8, -W, 0.14, "moulding")
            hb.box(0.18, G * 0.46, 1.8, 3.25, -W, 0.14, "moulding")
            hb.box(G * 0.54, G - 0.18, 1.8, 3.25, -W, 0.14, "moulding")
            # Beveled merlon coping caps
            hb.box(0.10, G * 0.46 + 0.08, 3.25, 3.55, -W - 0.08, 0.22, "plinth")
            hb.box(G * 0.54 - 0.08, G - 0.10, 3.25, 3.55, -W - 0.08, 0.22, "plinth")
        elif style == "japanese_timber":
            hb.box(0.0, G, 0.0, 0.55, -W, 0.16, "wood")
            hb.box(0.0, G, 2.0, 2.45, -W - 0.08, 0.24, "wood")
            hb.box(0.0, G, 1.15, 1.45, -W * 0.85, 0.08, "moulding")
            for px in (0.25, G * 0.5, G - 0.25):
                hb.box(px - 0.16, px + 0.16, 0.55, 2.0, -W * 0.9, 0.14, "wood")
        elif style == "cyberpunk_concrete":
            hb.box(0.0, G, 0.0, 2.35, -W, 0.18, "plinth")
            hb.box(0.0, G, 2.35, 2.65, -W - 0.10, 0.28, "metal")
            hb.box(0.15, G - 0.15, 1.55, 1.92, 0.14, 0.30, "wood")
        elif style == "scifi_industrial":
            hb.prism_yz([(0.0, -W), (2.4, -W), (2.4, 0.05), (1.7, 0.26), (0.0, 0.18)], 0.0, G, "metal")
            hb.box(0.0, G, 2.4, 2.68, -W - 0.06, 0.18, "moulding")
            for rx in (0.35, G - 0.35):
                hb.box(rx - 0.18, rx + 0.18, 0.0, 2.55, -W - 0.12, 0.32, "plinth")
        else:  # modern_urban / generic
            hb.box(0.0, G, 0.0, 2.2, -W, 0.14, "wall")
            hb.box(0.0, G, 2.2, 2.65, -W - 0.14, 0.30, "moulding")

    elif module_name == "plinth_4":
        # Battered / stepped base course with top water-table moulding
        hb.box(0.0, G, 0.0, 2.15, -W - 0.28, 0.28, "plinth")
        hb.prism_yz(
            [(2.15, -W - 0.28), (2.55, -W - 0.05), (2.55, 0.06), (2.15, 0.28)],
            0.0, G, "moulding",
        )
        if style == "scifi_industrial":
            for gx in (0.45, G - 0.45):
                hb.prism_yz([(0.0, 0.28), (1.8, 0.28), (0.0, 0.62)], gx - 0.18, gx + 0.18, "metal")

    elif module_name == "cornice_4":
        hb.box(0.0, G, 0.0, 0.55, -W - 0.24, 0.26, "moulding")
        hb.box(0.0, G, 0.55, 1.05, -W - 0.36, 0.46, "moulding")
        if style == "medieval_stone":
            for cx in (0.45, G * 0.5, G - 0.45):
                hb.box(cx - 0.22, cx + 0.22, -0.45, 0.05, -0.05, 0.34, "plinth")
        elif style == "desert_sandstone":
            for vx in (0.65, G * 0.5, G - 0.65):
                hb.cylinder((vx, 0.25, -0.2), (vx, 0.25, 0.85), 0.14, "wood", segs=8)
        elif style == "cyberpunk_concrete":
            hb.cylinder((0.0, 0.18, 0.34), (G, 0.18, 0.34), 0.08, "metal", segs=8)
        elif style == "japanese_timber":
            for rx in (0.4, G * 0.5, G - 0.4):
                hb.box(rx - 0.14, rx + 0.14, -0.22, 0.12, -0.1, 0.62, "wood")

    elif module_name == "pilaster_1":
        # Vertical corner pier with base shoe and capital
        strip_shaft = "wood" if style == "japanese_timber" else ("metal" if style == "scifi_industrial" else "moulding")
        hb.box(-0.5, 0.5, 0.9, H - 0.9, -W - 0.25, 0.30, strip_shaft)
        hb.box(-0.62, 0.62, 0.0, 0.9, -W - 0.34, 0.40, "plinth")
        hb.box(-0.62, 0.62, H - 0.9, H, -W - 0.34, 0.42, "moulding")
        if style == "cyberpunk_concrete":
            hb.cylinder((0.0, 0.9, 0.38), (0.0, H - 0.9, 0.38), 0.09, "metal", segs=8)

    elif module_name == "ground_4":
        hb.box(0.0, G, -0.5, 0.0, 0.0, G, "ground")

    else:
        raise ValueError(f"Unknown arch_blender module {module_name!r} (supported: {', '.join(SUPPORTED_MODULES)})")

    return meta


# ------------------------------------------------------------------ PBR materials & export
def make_trim_material(style_name, sheet_key, map_paths):
    """Build a Cycles/Principled BSDF PBR material referencing the style's trim-sheet PNGs."""
    mat_name = f"arch_{style_name}_{sheet_key}"
    mat = bpy.data.materials.new(mat_name)
    mat.use_nodes = True
    nt = mat.node_tree
    bsdf = nt.nodes.get("Principled BSDF")
    for mname, socket in (("color", "Base Color"), ("roughness", "Roughness"), ("normal", None)):
        fpath = map_paths.get(mname)
        if not fpath or not os.path.isfile(fpath):
            continue
        node = nt.nodes.new("ShaderNodeTexImage")
        node.image = bpy.data.images.load(fpath, check_existing=True)
        if mname != "color":
            node.image.colorspace_settings.name = "Non-Color"
        if socket:
            nt.links.new(node.outputs["Color"], bsdf.inputs[socket])
        else:
            nm = nt.nodes.new("ShaderNodeNormalMap")
            nt.links.new(node.outputs["Color"], nm.inputs["Color"])
            nt.links.new(nm.outputs["Normal"], bsdf.inputs["Normal"])
    return mat


def export_fbx(obj, path):
    """Export Blender object to Roblox-ready FBX (180-deg Z pre-turn, then restore)."""
    os.makedirs(os.path.dirname(os.path.abspath(path)) or ".", exist_ok=True)
    bpy.ops.object.select_all(action="DESELECT")
    obj.select_set(True)
    bpy.context.view_layer.objects.active = obj
    obj.data.transform(Matrix.Rotation(math.pi, 4, "Z"))
    try:
        bpy.ops.export_scene.fbx(
            filepath=path,
            use_selection=True,
            axis_forward="-Z",
            axis_up="Y",
            apply_unit_scale=True,
            apply_scale_options="FBX_SCALE_UNITS",
            bake_anim=False,
            add_leaf_bones=False,
            path_mode="COPY",
            embed_textures=False,
        )
    finally:
        obj.data.transform(Matrix.Rotation(-math.pi, 4, "Z"))


def export_mesh_json(obj, path, extra=None):
    """Export Roblox-space (y up) base64 `.mesh.json` matching meshes_blender.py schema."""
    os.makedirs(os.path.dirname(os.path.abspath(path)) or ".", exist_ok=True)
    dg = bpy.context.evaluated_depsgraph_get()
    ev = obj.evaluated_get(dg)
    me = ev.to_mesh()
    me.calc_loop_triangles()
    uv = me.uv_layers.active.data if me.uv_layers.active else None
    corner = me.corner_normals if hasattr(me, "corner_normals") else None

    pos, nrm, uvs = [], [], []
    for tri in me.loop_triangles:
        for li in tri.loops:
            v = me.vertices[me.loops[li].vertex_index].co
            n = corner[li].vector if corner is not None else me.loops[li].normal
            pos += [v.x, v.z, -v.y]
            nrm += [n.x, n.z, -n.y]
            uvs += list(uv[li].uv) if uv else [0.0, 0.0]
    ev.to_mesh_clear()

    tris = len(pos) // 9
    if not pos:
        lo, hi = [0.0, 0.0, 0.0], [0.0, 0.0, 0.0]
    else:
        xs, ys, zs = pos[0::3], pos[1::3], pos[2::3]
        lo = [round(min(xs), 5), round(min(ys), 5), round(min(zs), 5)]
        hi = [round(max(xs), 5), round(max(ys), 5), round(max(zs), 5)]

    def b64(vals):
        return base64.b64encode(struct.pack(f"<{len(vals)}f", *vals)).decode("ascii")

    data = {
        "tris": tris,
        "min": lo,
        "max": hi,
        "position": b64(pos),
        "normal": b64(nrm),
        "uv": b64(uvs),
    }
    if extra:
        data.update(extra)
    with open(path, "w", encoding="utf-8") as fh:
        json.dump(data, fh)
    return data


def render_preview(objs, path, res=512, samples=16):
    """Render Cycles CPU preview PNG framing all sheet parts of the hero module."""
    os.makedirs(os.path.dirname(os.path.abspath(path)) or ".", exist_ok=True)
    scene = bpy.context.scene
    visible = set(objs)
    for o in list(scene.objects):
        o.hide_render = o not in visible

    scene.render.engine = "CYCLES"
    scene.cycles.device = "CPU"
    scene.cycles.samples = int(samples)
    scene.cycles.use_denoising = False
    scene.render.resolution_x = scene.render.resolution_y = int(res)
    scene.render.film_transparent = False

    world = bpy.data.worlds.new("arch_world") if not scene.world else scene.world
    scene.world = world
    world.use_nodes = True
    bg = world.node_tree.nodes.get("Background")
    if bg:
        bg.inputs[0].default_value = (0.55, 0.62, 0.72, 1.0)
        bg.inputs[1].default_value = 0.85

    sun = bpy.data.lights.new("arch_sun", "SUN")
    sun.energy = 3.8
    so = bpy.data.objects.new("arch_sun", sun)
    so.rotation_euler = (math.radians(52), math.radians(12), math.radians(32))
    scene.collection.objects.link(so)

    bpy.context.view_layer.update()
    pts = [o.matrix_world @ Vector(c) for o in objs for c in o.bound_box]
    lo = Vector((min(v.x for v in pts), min(v.y for v in pts), min(v.z for v in pts)))
    hi = Vector((max(v.x for v in pts), max(v.y for v in pts), max(v.z for v in pts)))
    mid = (lo + hi) * 0.5
    span = max((hi - lo).length, 1.0)

    cam = bpy.data.cameras.new("arch_cam")
    cam.lens = 42
    co = bpy.data.objects.new("arch_cam", cam)
    co.location = mid + Vector((span * 0.58, -span * 0.85, span * 0.24))
    co.rotation_euler = (mid - co.location).to_track_quat("-Z", "Y").to_euler()
    scene.collection.objects.link(co)
    scene.camera = co

    scene.render.filepath = path
    bpy.ops.render.render(write_still=True)
    bpy.data.objects.remove(so)
    bpy.data.objects.remove(co)


# ------------------------------------------------------------------ recipe / high-level entrypoints
def build_recipe_objects(rec, out_dir):
    """Build Blender hero objects for an `"arch_module"` recipe (used by `meshes_blender.py`).

    Returns `(parts_list, meta)` where `parts_list` is `[(part_name, sheet_key, bpy_obj, stats), ...]`.
    """
    style_ref = rec.get("style") or "medieval_stone"
    module_name = rec.get("module") or "wall_4"
    name = rec.get("name") or f"arch_{style_ref}_{module_name}"
    seed = int(rec.get("seed", 7))
    sheet_size = int(rec.get("sheet_size", trims_pbr.DEFAULT_SIZE))
    materials_dir = rec.get("materials_dir")
    scan_overrides = rec.get("scan_overrides")
    bevel_width = float(rec.get("bevel_width", 0.045))
    bevel_segments = int(rec.get("bevel_segments", 1))

    pack = arch_kit.load_style(style_ref) if isinstance(style_ref, str) else style_ref
    style_name = pack["name"]
    trim_paths, _ = trims_pbr.ensure_trim_sheets(
        pack,
        out_dir=out_dir,
        seed=seed,
        size=sheet_size,
        materials_dir=materials_dir,
        scan_overrides=scan_overrides,
    )

    hb = _HeroBuilder(pack, sheet_px=sheet_size)
    meta = _build_module_geometry(hb, pack, module_name)

    # Always order primary first if present so primary mesh wears the canonical asset name
    ordered_keys = [k for k in ("primary", "secondary") if k in hb.sheets]
    for k in sorted(hb.sheets):
        if k not in ordered_keys:
            ordered_keys.append(k)

    parts_list = []
    total_tris = 0
    bevel_ratios = []
    for skey in ordered_keys:
        sm = hb.sheets[skey]
        if not sm.bm.faces:
            sm.bm.free()
            continue
        mat = make_trim_material(style_name, skey, trim_paths.get(skey, {}))
        part_name = name if not parts_list else f"{name}__{skey}"
        obj, stats = sm.finalize(part_name, mat, bevel_width=bevel_width, bevel_segments=bevel_segments)
        if obj is not None:
            parts_list.append((part_name, skey, obj, stats))
            total_tris += stats["tris"]
            bevel_ratios.append(stats["beveled_edge_ratio"])

    if not parts_list:
        raise ValueError(f"{name}: arch_module produced no geometry for {style_name}/{module_name}")

    meta["total_tris"] = total_tris
    meta["beveled_edge_ratio"] = round(sum(bevel_ratios) / len(bevel_ratios), 4) if bevel_ratios else 0.0
    meta["px_per_stud"] = parts_list[0][3]["px_per_stud"]
    meta["trim_prefix"] = f"arch_{style_name}"
    meta["trim_paths"] = trim_paths
    return parts_list, meta


def bake_module(
    style,
    module_name,
    out_dir,
    name=None,
    seed=7,
    sheet_size=trims_pbr.DEFAULT_SIZE,
    materials_dir=None,
    scan_overrides=None,
    render_preview_png=True,
    preview_res=512,
    preview_samples=16,
    bevel_width=0.045,
):
    """Build and export a single hero module (FBX, `.mesh.json`, `.preview.png`, `meshes.json`)."""
    out_dir = os.path.abspath(out_dir)
    os.makedirs(out_dir, exist_ok=True)
    bpy.ops.wm.read_factory_settings(use_empty=True)

    pack = arch_kit.load_style(style) if isinstance(style, str) else style
    style_name = pack["name"]
    asset_name = name or f"arch_{style_name}_{module_name}"

    rec = {
        "name": asset_name,
        "kind": "arch_module",
        "style": pack,
        "module": module_name,
        "seed": seed,
        "sheet_size": sheet_size,
        "materials_dir": materials_dir,
        "scan_overrides": scan_overrides,
        "bevel_width": bevel_width,
    }
    parts_list, meta = build_recipe_objects(rec, out_dir)

    reg_path = os.path.join(out_dir, "meshes.json")
    reg = json.load(open(reg_path, encoding="utf-8")) if os.path.isfile(reg_path) else {}

    errors = []
    if meta["total_tris"] > MAX_TRIS:
        errors.append(f"{asset_name}: {meta['total_tris']} tris > {MAX_TRIS}")

    primary_name, primary_sheet, primary_obj, primary_stats = parts_list[0]
    extra_names = []
    all_objs = [p[2] for p in parts_list]
    exported_files = {}

    for idx, (pname, skey, pobj, pstats) in enumerate(parts_list):
        if pstats["tris"] > MAX_TRIS:
            errors.append(f"{pname}: {pstats['tris']} tris > {MAX_TRIS}")
        mj_path = os.path.join(out_dir, f"{pname}.mesh.json")
        fbx_path = os.path.join(out_dir, f"{pname}.fbx")
        extra_meta = {
            "style": style_name,
            "module": module_name,
            "sheet": skey,
            "px_per_stud": pstats["px_per_stud"],
            "beveled_edge_ratio": pstats["beveled_edge_ratio"],
        }
        if meta.get("sockets"):
            extra_meta["sockets"] = meta["sockets"]
        if meta.get("aperture"):
            extra_meta["aperture"] = meta["aperture"]
        mdata = export_mesh_json(pobj, mj_path, extra=extra_meta)
        export_fbx(pobj, fbx_path)
        shutil.rmtree(os.path.join(out_dir, pname + ".fbm"), ignore_errors=True)
        size = [round(mdata["max"][i] - mdata["min"][i], 3) for i in range(3)]
        exported_files[pname] = {
            "fbx": fbx_path.replace(os.sep, "/"),
            "mesh_json": mj_path.replace(os.sep, "/"),
            "tris": mdata["tris"],
            "min": mdata["min"],
            "max": mdata["max"],
            "size": size,
            "sheet": skey,
        }
        if idx == 0:
            primary_data = mdata
            primary_size = size
        else:
            extra_names.append(pname)
            reg[pname] = {
                "kind": "arch_module_part",
                "style": style_name,
                "module": module_name,
                "tris": mdata["tris"],
                "min": mdata["min"],
                "size": size,
                "textured": True,
                "fbx": pname + ".fbx",
                "texture": None,
                "trim": skey,
                "trim_prefix": meta["trim_prefix"],
                "of": asset_name,
            }

    preview_path = None
    if render_preview_png:
        preview_path = os.path.join(out_dir, f"{asset_name}.preview.png")
        render_preview(all_objs, preview_path, res=preview_res, samples=preview_samples)
        preview_path = preview_path.replace(os.sep, "/")

    reg_entry = {
        "kind": "arch_module",
        "style": style_name,
        "module": module_name,
        "tris": primary_data["tris"],
        "total_tris": meta["total_tris"],
        "size": primary_size,
        "min": primary_data["min"],
        "textured": True,
        "fbx": asset_name + ".fbx",
        "texture": None,
        "trim": primary_sheet,
        "trim_prefix": meta["trim_prefix"],
        "parts": extra_names,
        "px_per_stud": meta["px_per_stud"],
        "beveled_edge_ratio": meta["beveled_edge_ratio"],
    }
    if meta.get("sockets"):
        reg_entry["sockets"] = meta["sockets"]
    if meta.get("aperture"):
        reg_entry["aperture"] = meta["aperture"]
    reg[asset_name] = reg_entry

    with open(reg_path, "w", encoding="utf-8") as fh:
        json.dump(reg, fh, indent=1)

    return {
        "name": asset_name,
        "style": style_name,
        "module": module_name,
        "tris": meta["total_tris"],
        "primary_tris": primary_data["tris"],
        "size": primary_size,
        "min": primary_data["min"],
        "max": primary_data["max"],
        "px_per_stud": meta["px_per_stud"],
        "beveled_edge_ratio": meta["beveled_edge_ratio"],
        "parts": exported_files,
        "preview": preview_path,
        "trims": meta["trim_paths"],
        "errors": errors,
    }


def _arg(argv, flag, default=None):
    if flag in argv and argv.index(flag) + 1 < len(argv):
        return argv[argv.index(flag) + 1]
    return default


def main():
    argv = sys.argv[sys.argv.index("--") + 1 :] if "--" in sys.argv else []
    style = _arg(argv, "--style", "medieval_stone")
    out_dir = os.path.abspath(_arg(argv, "--out", os.path.join("build", "worldmeshes")))
    mod_arg = _arg(argv, "--module")
    mods_arg = _arg(argv, "--modules")
    if "--all" in argv:
        modules = list(SUPPORTED_MODULES)
    elif mods_arg:
        modules = [m.strip() for m in mods_arg.split(",") if m.strip()]
    else:
        modules = [mod_arg or "portal_8"]

    name_override = _arg(argv, "--name")
    seed = int(_arg(argv, "--seed", "7"))
    sheet_size = int(_arg(argv, "--size", str(trims_pbr.DEFAULT_SIZE)))
    materials_dir = _arg(argv, "--materials")
    no_preview = "--no-preview" in argv
    preview_res = int(_arg(argv, "--preview-res", "512"))
    preview_samples = int(_arg(argv, "--preview-samples", "16"))

    results = []
    errors = []
    for mod in modules:
        nm = name_override if (name_override and len(modules) == 1) else None
        res = bake_module(
            style=style,
            module_name=mod,
            out_dir=out_dir,
            name=nm,
            seed=seed,
            sheet_size=sheet_size,
            materials_dir=materials_dir,
            render_preview_png=not no_preview,
            preview_res=preview_res,
            preview_samples=preview_samples,
        )
        results.append(res)
        errors.extend(res["errors"])

    ok = not errors
    payload = json.dumps({
        "status": "pass" if ok else "fail",
        "style": style,
        "out": out_dir.replace(os.sep, "/"),
        "count": len(results),
        "modules": results,
        "summary": f"{len(results)} arch hero module(s) for {style}" + (f"; {len(errors)} error(s): {errors[0]}" if errors else ""),
    })
    sys.stdout.write("\n" + payload + "\n")
    sys.stdout.flush()
    if not ok:
        sys.exit(1)


if __name__ == "__main__":
    main()
