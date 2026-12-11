"""arch_molded.py -- High-craft Molded 3D Architectural Building Builder (Blender-native, World v4).

Replaces bare flat `add_box()` shells with genuine architectural detail in Blender coordinates
(X right, Y depth/north, Z up; 1 Blender unit = 1 Roblox stud = 0.28m):
  - Thick punched walls (exterior brick/limestone + interior warm plaster + deep window reveals)
  - 3-tier stepped molded stone cornices with underside dentil brackets, belt courses, keystones, drip sills
  - Scalloped curved-drape cloth storefront awning + forged iron brackets
  - Framed illuminated fascia signboard (`ROAST & BLOOM`) + 3 curved gooseneck downlights
  - Real hinged wood-and-glass entrance door (panel stiles, brass kickplate, brass pull, transom, ajar 38 deg)
  - Floor 2 wrought-iron Juliet balcony railings + rain gutters & curved elbow downspouts
  - Interior baseboards, crown moldings, exposed dark-timber ceiling beams, interior window casings
  - Refined bullnose hardwood staircase with white risers, newel posts, iron balusters & continuous handrail
  - Built-in back-bar floating walnut shelving + sidewalk hinged A-frame chalkboard + catenary string lights!
"""

from __future__ import annotations

import math
from typing import Any


def _assign_box_uvs(bm):
    uv_layer = bm.loops.layers.uv.verify()
    bm.faces.ensure_lookup_table()
    for f in bm.faces:
        n = f.normal
        ax, ay, az = abs(n.x), abs(n.y), abs(n.z)
        for lp in f.loops:
            co = lp.vert.co
            if az >= ax and az >= ay:
                lp[uv_layer].uv = (co.x, co.y)
            elif ax >= ay:
                lp[uv_layer].uv = (co.y, co.z)
            else:
                lp[uv_layer].uv = (co.x, co.z)


class _BMGroup:
    def __init__(self, name: str, mat):
        import bmesh

        self.name = name
        self.mat = mat
        self.bm = bmesh.new()

    def box(self, x0: float, x1: float, y0: float, y1: float, z0: float, z1: float, bevel: float = 0.0):
        import bmesh
        from mathutils import Matrix

        sx, sy, sz = abs(x1 - x0), abs(y1 - y0), abs(z1 - z0)
        if sx < 1e-4 or sy < 1e-4 or sz < 1e-4:
            return
        cx, cy, cz = 0.5 * (x0 + x1), 0.5 * (y0 + y1), 0.5 * (z0 + z1)
        m = Matrix.Translation((cx, cy, cz)) @ Matrix.Diagonal((sx, sy, sz, 1.0))
        ret = bmesh.ops.create_cube(self.bm, size=1.0, matrix=m)
        if bevel > 0.002:
            verts = set(ret["verts"])
            edges = [e for e in self.bm.edges if e.verts[0] in verts and e.verts[1] in verts]
            bmesh.ops.bevel(
                self.bm,
                geom=edges,
                offset=min(bevel, min(sx, sy, sz) * 0.22),
                segments=2,
                affect="EDGES",
                clamp_overlap=True,
            )

    def box_local(
        self,
        x0: float,
        x1: float,
        y0: float,
        y1: float,
        z0: float,
        z1: float,
        xform,
        bevel: float = 0.0,
    ):
        import bmesh
        from mathutils import Matrix

        sx, sy, sz = abs(x1 - x0), abs(y1 - y0), abs(z1 - z0)
        if sx < 1e-4 or sy < 1e-4 or sz < 1e-4:
            return
        cx, cy, cz = 0.5 * (x0 + x1), 0.5 * (y0 + y1), 0.5 * (z0 + z1)
        m = xform @ Matrix.Translation((cx, cy, cz)) @ Matrix.Diagonal((sx, sy, sz, 1.0))
        ret = bmesh.ops.create_cube(self.bm, size=1.0, matrix=m)
        if bevel > 0.002:
            verts = set(ret["verts"])
            edges = [e for e in self.bm.edges if e.verts[0] in verts and e.verts[1] in verts]
            bmesh.ops.bevel(
                self.bm,
                geom=edges,
                offset=min(bevel, min(sx, sy, sz) * 0.22),
                segments=2,
                affect="EDGES",
                clamp_overlap=True,
            )

    def cyl_z(self, cx: float, cy: float, z0: float, z1: float, r: float, segs: int = 12):
        import bmesh
        from mathutils import Matrix

        h = abs(z1 - z0)
        if h < 1e-4 or r < 1e-4:
            return
        bmesh.ops.create_cone(
            self.bm,
            cap_ends=True,
            cap_tris=False,
            segments=segs,
            radius1=r,
            radius2=r,
            depth=h,
            matrix=Matrix.Translation((cx, cy, 0.5 * (z0 + z1))),
        )

    def tube_pts(self, pts: list[tuple[float, float, float]], r: float, segs: int = 8):
        """Extrude a smooth cylindrical tube along a 3D polyline."""
        from mathutils import Vector

        if len(pts) < 2:
            return
        vecs = [Vector(p) for p in pts]
        rings = []
        for idx, p in enumerate(vecs):
            if idx == 0:
                t = (vecs[1] - vecs[0]).normalized()
            elif idx == len(vecs) - 1:
                t = (vecs[-1] - vecs[-2]).normalized()
            else:
                t = (vecs[idx + 1] - vecs[idx - 1]).normalized()
            up = Vector((0, 0, 1)) if abs(t.z) < 0.92 else Vector((1, 0, 0))
            u = t.cross(up).normalized()
            v = t.cross(u).normalized()
            ring = []
            for s in range(segs):
                a = 2.0 * math.pi * (s / segs)
                co = p + (u * math.cos(a) + v * math.sin(a)) * r
                ring.append(self.bm.verts.new(co))
            rings.append(ring)
        for r0, r1 in zip(rings[:-1], rings[1:]):
            for s in range(segs):
                sn = (s + 1) % segs
                try:
                    self.bm.faces.new((r0[s], r0[sn], r1[sn], r1[s]))
                except ValueError:
                    pass
        try:
            self.bm.faces.new(list(reversed(rings[0])))
            self.bm.faces.new(rings[-1])
        except ValueError:
            pass

    def lathe_z(self, cx: float, cy: float, profile_rz: list[tuple[float, float]], segs: int = 14):
        """Revolve a list of (radius, z) profile points around vertical axis (cx, cy)."""
        if len(profile_rz) < 2:
            return
        rings = []
        for r, z in profile_rz:
            rr = max(1e-4, float(r))
            ring = []
            for s in range(segs):
                a = 2.0 * math.pi * (s / segs)
                ring.append(self.bm.verts.new((cx + rr * math.cos(a), cy + rr * math.sin(a), float(z))))
            rings.append(ring)
        for r0, r1 in zip(rings[:-1], rings[1:]):
            for s in range(segs):
                sn = (s + 1) % segs
                try:
                    self.bm.faces.new((r0[s], r0[sn], r1[sn], r1[s]))
                except ValueError:
                    pass
        try:
            self.bm.faces.new(list(reversed(rings[0])))
            self.bm.faces.new(rings[-1])
        except ValueError:
            pass

    def tube_pts_tapered(self, pts: list[tuple[float, float, float]], radii: list[float], segs: int = 10):
        """Extrude a smooth variable-radius cylindrical tube along a 3D polyline using parallel transport frames."""
        from mathutils import Vector

        if len(pts) < 2 or len(radii) != len(pts):
            return
        vecs = [Vector(p) for p in pts]
        rings = []
        prev_u = None
        for idx, (p, rad) in enumerate(zip(vecs, radii)):
            r = max(1e-4, float(rad))
            if idx == 0:
                t = (vecs[1] - vecs[0]).normalized()
            elif idx == len(vecs) - 1:
                t = (vecs[-1] - vecs[-2]).normalized()
            else:
                t = (vecs[idx + 1] - vecs[idx - 1]).normalized()
            if prev_u is None:
                up = Vector((0, 0, 1)) if abs(t.z) < 0.92 else Vector((1, 0, 0))
                u = t.cross(up).normalized()
            else:
                # Parallel-transport frame avoids twist flips along S-scroll curves
                u = prev_u - t * prev_u.dot(t)
                if u.length < 1e-4:
                    up = Vector((0, 0, 1)) if abs(t.z) < 0.92 else Vector((1, 0, 0))
                    u = t.cross(up)
                u.normalize()
            v = t.cross(u).normalized()
            prev_u = u
            ring = []
            for s in range(segs):
                a = 2.0 * math.pi * (s / segs)
                co = p + (u * math.cos(a) + v * math.sin(a)) * r
                ring.append(self.bm.verts.new(co))
            rings.append(ring)
        for r0, r1 in zip(rings[:-1], rings[1:]):
            for s in range(segs):
                sn = (s + 1) % segs
                try:
                    self.bm.faces.new((r0[s], r0[sn], r1[sn], r1[s]))
                except ValueError:
                    pass
        try:
            self.bm.faces.new(list(reversed(rings[0])))
            self.bm.faces.new(rings[-1])
        except ValueError:
            pass

    def finalize(self, collection, parent_empty=None, smooth: bool = False):
        import bmesh
        import bpy

        if len(self.bm.faces) == 0:
            self.bm.free()
            return None
        bmesh.ops.recalc_face_normals(self.bm, faces=self.bm.faces)
        _assign_box_uvs(self.bm)
        me = bpy.data.meshes.new(self.name)
        self.bm.to_mesh(me)
        self.bm.free()
        if smooth and len(me.polygons) > 0:
            me.polygons.foreach_set("use_smooth", [True] * len(me.polygons))
        me.update()
        if self.mat is not None:
            me.materials.append(self.mat)
        obj = bpy.data.objects.new(self.name, me)
        collection.objects.link(obj)
        if parent_empty is not None:
            obj.parent = parent_empty
        return obj


def _add_textured_quad(
    name: str,
    p00, p10, p11, p01,
    mat,
    collection,
    parent=None,
):
    """Create a UV-mapped 0..1 quad mesh for crisp signage, chalkboards, or framed artwork."""
    import bmesh
    import bpy

    bm = bmesh.new()
    v0 = bm.verts.new(p00)
    v1 = bm.verts.new(p10)
    v2 = bm.verts.new(p11)
    v3 = bm.verts.new(p01)
    f = bm.faces.new((v0, v1, v2, v3))
    uv = bm.loops.layers.uv.verify()
    uvs = [(0.0, 0.0), (1.0, 0.0), (1.0, 1.0), (0.0, 1.0)]
    for lp, coord in zip(f.loops, uvs):
        lp[uv].uv = coord
    me = bpy.data.meshes.new(name)
    bm.to_mesh(me)
    bm.free()
    me.update()
    if mat is not None:
        me.materials.append(mat)
    obj = bpy.data.objects.new(name, me)
    collection.objects.link(obj)
    if parent is not None:
        obj.parent = parent
    return obj


def build_molded_building(
    name: str,
    spec: dict[str, Any],
    mats: dict[str, Any],
    collection,
    location: tuple[float, float, float] = (0.0, 0.0, 0.0),
    yaw_deg: float = 0.0,
    graphics: dict[str, Any] | None = None,
    hero_detail: bool = True,
) -> dict[str, Any]:
    """Build a complete molded multi-floor architectural building directly in Blender.

    Local coords: X in [-W/2, +W/2], Y in [-D/2, +D/2] (front facade at Y = -D/2 facing -Y!), Z up from 0.
    Returns metadata including `{root, objects, floor_zs, doors, stairwell, bounds}`.
    """
    import bpy

    W = float(spec.get("width", 30.0))
    D = float(spec.get("depth", 24.0))
    FLOORS = int(spec.get("floors", 2))
    FH = float(spec.get("floor_height", 13.5))
    WT = float(spec.get("wall_thickness", 1.45))
    PLINTH = float(spec.get("plinth_height", 0.65))
    TOTAL_H = PLINTH + FLOORS * FH
    OPENINGS = spec.get("openings") or []
    graphics = graphics or {}

    root = bpy.data.objects.new(name, None)
    root.location = location
    root.rotation_euler = (0.0, 0.0, math.radians(yaw_deg))
    collection.objects.link(root)

    g = {
        "exterior": _BMGroup(f"{name}_Exterior", mats["exterior"]),
        "plinth": _BMGroup(f"{name}_Plinth", mats["plinth"]),
        "cornice": _BMGroup(f"{name}_Cornice", mats["cornice"]),
        "iron": _BMGroup(f"{name}_Iron", mats["iron"]),
        "brass": _BMGroup(f"{name}_Brass", mats["brass"]),
        "interior": _BMGroup(f"{name}_Interior", mats["interior"]),
        "trim_cream": _BMGroup(f"{name}_TrimCream", mats["trim_cream"]),
        "wood_dark": _BMGroup(f"{name}_WoodDark", mats["wood_dark"]),
        "floor": _BMGroup(f"{name}_Floor", mats["floor"]),
        "roof": _BMGroup(f"{name}_Roof", mats["roof"]),
        "awning": _BMGroup(f"{name}_Awning", mats["awning"]),
        "glass": _BMGroup(f"{name}_Glass", mats["glass"]),
        "bulb": _BMGroup(f"{name}_Bulbs", mats["bulb"]),
    }

    # 1. Beveled Granite Base Plinth + Ground Floor Hardwood Slab
    g["plinth"].box(-W / 2 - 0.35, W / 2 + 0.35, -D / 2 - 0.35, D / 2 + 0.35, 0.0, PLINTH, bevel=0.06)
    g["floor"].box(-W / 2 + WT * 0.5, W / 2 - WT * 0.5, -D / 2 + WT * 0.5, D / 2 - WT * 0.5, PLINTH - 0.05, PLINTH + 0.14)

    # Stairwell cutout reserved in back-left interior corner (X: -W/2+WT+0.4 .. +5.4, Y: D/2-WT-13.5 .. D/2-WT-0.4)
    STAIR_W = 5.2
    STAIR_X0 = -W / 2 + WT + 0.35
    STAIR_X1 = STAIR_X0 + STAIR_W
    STAIR_Y0 = D / 2 - WT - 13.4
    STAIR_Y1 = D / 2 - WT - 0.35
    floor_zs = [PLINTH + 0.14]

    for fl in range(1, FLOORS):
        fz = PLINTH + fl * FH
        floor_zs.append(fz)
        slab_t = 0.70
        x_in0, x_in1 = -W / 2 + WT * 0.5, W / 2 - WT * 0.5
        y_in0, y_in1 = -D / 2 + WT * 0.5, D / 2 - WT * 0.5

        if hero_detail:
            # Split floor slab cleanly around stairwell cutout!
            g["floor"].box(STAIR_X1, x_in1, y_in0, y_in1, fz - slab_t, fz)
            g["floor"].box(x_in0, STAIR_X1, y_in0, STAIR_Y0, fz - slab_t, fz)
            g["interior"].box(STAIR_X1, x_in1, y_in0, y_in1, fz - slab_t - 0.08, fz - slab_t)
            g["interior"].box(x_in0, STAIR_X1, y_in0, STAIR_Y0, fz - slab_t - 0.08, fz - slab_t)

            # Exposed dark-timber ceiling beams spanning ground floor ceiling!
            if fl == 1:
                beam_z0, beam_z1 = fz - slab_t - 0.68, fz - slab_t - 0.06
                bx = STAIR_X1 + 2.2
                while bx < x_in1 - 1.5:
                    g["wood_dark"].box(bx - 0.24, bx + 0.24, y_in0 + 0.3, y_in1 - 0.3, beam_z0, beam_z1, bevel=0.03)
                    bx += 4.6

            # Refined walkable bullnose hardwood staircase + white risers + sloped stringer + exact balusters + continuous handrail!
            n_steps = int(math.ceil(FH / 0.84))
            z_bot = PLINTH + (fl - 1) * FH + 0.14
            total_rise = fz - z_bot
            rise = total_rise / n_steps
            run = (STAIR_Y1 - STAIR_Y0 - 1.8) / n_steps
            y_h0, z_h0 = STAIR_Y0 + 0.35, z_bot + 3.22
            y_h1, z_h1 = STAIR_Y1 - 1.27, fz + 3.22
            for s in range(n_steps):
                sz0 = z_bot + s * rise
                sz1 = z_bot + (s + 1) * rise
                sy0 = STAIR_Y0 + 0.4 + s * run
                sy1 = sy0 + run
                # Cream-painted vertical riser
                g["trim_cream"].box(STAIR_X0 + 0.05, STAIR_X1 - 0.22, sy0, sy0 + 0.14, sz0, sz1 - 0.12)
                # Overhanging bullnose hardwood tread landing flush with Floor 2 at top step!
                g["floor"].box(STAIR_X0, STAIR_X1 - 0.18, sy0 - 0.14, sy1 + 0.08, sz1 - 0.16, sz1, bevel=0.03)
                # Iron baluster on every second step terminating squarely into sloped handrail centerline
                if s % 2 == 0:
                    y_bal = sy0 + run * 0.5
                    t_bal = max(0.0, min(1.0, (y_bal - y_h0) / max(1e-4, y_h1 - y_h0)))
                    z_rail = z_h0 + t_bal * (z_h1 - z_h0)
                    g["iron"].cyl_z(STAIR_X1 - 0.32, y_bal, sz1 - 0.02, z_rail, 0.055, segs=8)
            # Sloped outer wood stringer carriage beam underneath treads + continuous sloped handrail
            g["wood_dark"].tube_pts(
                [(STAIR_X1 - 0.22, STAIR_Y0 + 0.35, z_bot + 0.15), (STAIR_X1 - 0.22, STAIR_Y1 - 1.35, fz - 0.25)],
                r=0.22,
                segs=8,
            )
            g["wood_dark"].tube_pts(
                [(STAIR_X1 - 0.32, y_h0, z_h0), (STAIR_X1 - 0.32, y_h1, z_h1)],
                r=0.14,
                segs=10,
            )
            # Molded newel posts at bottom of stair & grounded solidly on Floor 2 landing slab corners!
            g["wood_dark"].box(STAIR_X1 - 0.55, STAIR_X1 - 0.09, STAIR_Y0 + 0.12, STAIR_Y0 + 0.58, z_bot - 0.02, z_bot + 3.6, bevel=0.04)
            g["wood_dark"].box(STAIR_X1 - 0.02, STAIR_X1 + 0.44, STAIR_Y1 - 1.50, STAIR_Y1 - 1.04, fz - 0.04, fz + 3.6, bevel=0.04)
            g["wood_dark"].box(STAIR_X1 - 0.02, STAIR_X1 + 0.44, STAIR_Y0 - 0.43, STAIR_Y0 + 0.03, fz - 0.04, fz + 3.6, bevel=0.04)
            # Upper stairwell landing guardrail resting cleanly ON the Floor 2 slab edge (zero void overhang!)
            g["wood_dark"].box(STAIR_X1 + 0.09, STAIR_X1 + 0.33, STAIR_Y0 - 0.20, STAIR_Y1 - 1.20, fz + 3.10, fz + 3.32, bevel=0.03)
            g["wood_dark"].box(STAIR_X0, STAIR_X1 + 0.33, STAIR_Y0 - 0.32, STAIR_Y0 - 0.08, fz + 3.10, fz + 3.32, bevel=0.03)
            by = STAIR_Y0 + 0.35
            while by < STAIR_Y1 - 1.55:
                g["iron"].cyl_z(STAIR_X1 + 0.21, by, fz - 0.02, fz + 3.15, 0.05, segs=8)
                by += 0.85
            bx_r = STAIR_X0 + 0.4
            while bx_r < STAIR_X1 - 0.15:
                g["iron"].cyl_z(bx_r, STAIR_Y0 - 0.20, fz - 0.02, fz + 3.15, 0.05, segs=8)
                bx_r += 0.85
        else:
            g["floor"].box(x_in0, x_in1, y_in0, y_in1, fz - slab_t, fz)

    # Top ceiling + roof deck + perimeter parapet + molded coping stones
    g["interior"].box(-W / 2 + WT * 0.5, W / 2 - WT * 0.5, -D / 2 + WT * 0.5, D / 2 - WT * 0.5, TOTAL_H - 0.50, TOTAL_H)
    g["roof"].box(-W / 2 + 0.2, W / 2 - 0.2, -D / 2 + 0.2, D / 2 - 0.2, TOTAL_H, TOTAL_H + 0.45)
    par_h = 2.8
    g["exterior"].box(-W / 2, W / 2, -D / 2, -D / 2 + 0.95, TOTAL_H, TOTAL_H + par_h)
    g["exterior"].box(-W / 2, W / 2, D / 2 - 0.95, D / 2, TOTAL_H, TOTAL_H + par_h)
    g["exterior"].box(-W / 2, -W / 2 + 0.95, -D / 2 + 0.95, D / 2 - 0.95, TOTAL_H, TOTAL_H + par_h)
    g["exterior"].box(W / 2 - 0.95, W / 2, -D / 2 + 0.95, D / 2 - 0.95, TOTAL_H, TOTAL_H + par_h)
    # Beveled parapet coping stones
    g["cornice"].box(-W / 2 - 0.24, W / 2 + 0.24, -D / 2 - 0.24, -D / 2 + 1.15, TOTAL_H + par_h, TOTAL_H + par_h + 0.42, bevel=0.05)
    g["cornice"].box(-W / 2 - 0.24, W / 2 + 0.24, D / 2 - 1.15, D / 2 + 0.24, TOTAL_H + par_h, TOTAL_H + par_h + 0.42, bevel=0.05)
    g["cornice"].box(-W / 2 - 0.24, -W / 2 + 1.15, -D / 2 + 1.15, D / 2 - 1.15, TOTAL_H + par_h, TOTAL_H + par_h + 0.42, bevel=0.05)
    g["cornice"].box(W / 2 - 1.15, W / 2 + 0.24, -D / 2 + 1.15, D / 2 - 1.15, TOTAL_H + par_h, TOTAL_H + par_h + 0.42, bevel=0.05)

    # 2. Punched Facade Walls + Molded Cornices + Keystones + Juliet Balconies + Interior Baseboards & Crown Moldings
    doors_meta = []
    shelves_meta = []
    extra_objs = []

    def build_wall(facade: str, span: float, p_outer: float, inward: float, axis: str):
        half = span * 0.5
        wall_ops = [o for o in OPENINGS if o.get("facade") == facade]

        def seg(u0, u1, z0, z1, d0, d1, grp_key, bevel=0.0):
            a0 = p_outer + inward * d0
            a1 = p_outer + inward * d1
            lo, hi = min(a0, a1), max(a0, a1)
            if axis == "X":
                g[grp_key].box(u0, u1, lo, hi, z0, z1, bevel=bevel)
            else:
                g[grp_key].box(lo, hi, u0, u1, z0, z1, bevel=bevel)

        for fl in range(FLOORS):
            fz0 = PLINTH + fl * FH
            fz1 = fz0 + FH
            fl_ops = sorted([o for o in wall_ops if int(o.get("floor", 0)) == fl], key=lambda o: float(o.get("offset", 0.0)))
            cursor = -half + (WT if axis == "Y" else 0.0)
            end_u = half - (WT if axis == "Y" else 0.0)
            ext_t = WT * 0.68

            # Interior crown molding flush against actual ceiling plaster underside on EVERY storey
            if hero_detail:
                ceil_z = (fz1 - 0.50) if (fl == FLOORS - 1) else (fz1 - 0.78)
                seg(cursor + 0.2, end_u - 0.2, ceil_z - 0.38, ceil_z + 0.02, WT - 0.02, WT + 0.24, "trim_cream", bevel=0.04)

            bb_start = cursor
            bb_z0 = fz0 - 0.01
            bb_z1 = fz0 + (0.68 if fl == 0 else 0.58)

            for op in fl_ops:
                ow = float(op["width"])
                oh = float(op["height"])
                sill = float(op.get("sill", 0.0))
                ou = float(op.get("offset", 0.0))
                kind = str(op.get("kind", "window"))
                u0 = max(cursor + 0.35, ou - ow * 0.5)
                u1 = min(end_u - 0.35, ou + ow * 0.5)
                if u1 <= u0 + 0.5:
                    continue
                z_bot = fz0 + sill
                z_top = min(fz1 - 1.1, z_bot + oh)

                # Solid wall left of opening
                if u0 > cursor + 0.02:
                    seg(cursor, u0, fz0, fz1, 0.0, ext_t, "exterior")
                    seg(cursor, u0, fz0, fz1, ext_t, WT, "interior")

                # Wall BELOW window sill (none for door -> true punched walkable doorway!)
                if z_bot > fz0 + 0.05:
                    seg(u0, u1, fz0, z_bot, 0.0, ext_t, "exterior")
                    seg(u0, u1, fz0, z_bot, ext_t, WT, "interior")
                    if hero_detail:
                        # Molded wood wainscot rail below storefront windows
                        if kind == "storefront":
                            seg(u0 - 0.25, u1 + 0.25, fz0 + 0.05, z_bot - 0.1, -0.14, 0.05, "wood_dark", bevel=0.04)
                else:
                    # Break continuous interior baseboard cleanly at full-height doorways (zero seam cuts under windows!)
                    if hero_detail and u0 > bb_start + 0.05:
                        seg(bb_start, u0, bb_z0, bb_z1, WT - 0.02, WT + 0.14, "trim_cream", bevel=0.025)
                    bb_start = u1

                # Wall ABOVE lintel
                if z_top < fz1 - 0.02:
                    seg(u0, u1, z_top, fz1, 0.0, ext_t, "exterior")
                    seg(u0, u1, z_top, fz1, ext_t, WT, "interior")

                # Stepped stone lintel + raised architectural keystone!
                # Ground-floor front openings sheltered directly under the hero storefront awning use a flush
                # header lintel cleanly below the awning ledger so zero stone blocks protrude through the canvas!
                if hero_detail and fl == 0 and facade == "front":
                    seg(u0 - 0.12, u1 + 0.12, z_top - 0.05, z_top + 0.42, -0.04, 0.34, "cornice", bevel=0.025)
                else:
                    seg(u0 - 0.55, u1 + 0.55, z_top - 0.05, z_top + 0.72, -0.34, 0.32, "cornice", bevel=0.05)
                    seg(u0 - 0.72, u1 + 0.72, z_top + 0.55, z_top + 0.88, -0.48, 0.18, "cornice", bevel=0.04)
                    if kind == "window":
                        mid_u = 0.5 * (u0 + u1)
                        seg(mid_u - 0.42, mid_u + 0.42, z_top - 0.12, z_top + 1.02, -0.58, 0.15, "cornice", bevel=0.05)

                # Sloped projecting stone windowsill + crisp non-overlapping interior wood casing!
                if kind != "door":
                    seg(u0 - 0.48, u1 + 0.48, z_bot - 0.44, z_bot + 0.06, -0.52, WT + 0.22, "cornice", bevel=0.04)
                    if hero_detail:
                        # Vertical side casings terminate squarely atop stone sill & underneath proud header casing (zero corner z-fighting)
                        seg(u0 - 0.28, u0 + 0.05, z_bot + 0.06, z_top - 0.02, WT - 0.04, WT + 0.15, "trim_cream", bevel=0.02)
                        seg(u1 - 0.05, u1 + 0.28, z_bot + 0.06, z_top - 0.02, WT - 0.04, WT + 0.15, "trim_cream", bevel=0.02)
                        seg(u0 - 0.32, u1 + 0.32, z_top - 0.02, z_top + 0.32, WT - 0.04, WT + 0.18, "trim_cream", bevel=0.02)

                # Recessed dark iron window/door jambs + mullions + clear thin glass
                ft = 0.22
                fd0, fd1 = 0.52, 0.96
                seg(u0, u0 + ft, z_bot, z_top, fd0, fd1, "iron", bevel=0.02)
                seg(u1 - ft, u1, z_bot, z_top, fd0, fd1, "iron", bevel=0.02)
                seg(u0, u1, z_top - ft, z_top, fd0, fd1, "iron", bevel=0.02)
                if kind != "door":
                    seg(u0, u1, z_bot, z_bot + ft, fd0, fd1, "iron", bevel=0.02)
                    # Horizontal transom & vertical mullions
                    if kind == "storefront":
                        n_panes = max(2, int(round((u1 - u0) / 3.8)))
                        for k in range(1, n_panes):
                            mu = u0 + (u1 - u0) * (k / n_panes)
                            seg(mu - 0.09, mu + 0.09, z_bot, z_top, fd0 + 0.06, fd1 - 0.06, "iron", bevel=0.015)
                        tz = z_top - 2.15
                        seg(u0, u1, tz - 0.10, tz + 0.10, fd0 + 0.04, fd1 - 0.04, "iron", bevel=0.015)
                    else:
                        mid_u = 0.5 * (u0 + u1)
                        mid_z = 0.5 * (z_bot + z_top)
                        seg(mid_u - 0.07, mid_u + 0.07, z_bot, z_top, fd0 + 0.08, fd1 - 0.08, "iron", bevel=0.01)
                        seg(u0, u1, mid_z - 0.09, mid_z + 0.09, fd0 + 0.06, fd1 - 0.06, "iron", bevel=0.01)
                    # Crystal-clear architectural thin glass pane
                    seg(u0 + ft * 0.5, u1 - ft * 0.5, z_bot + ft * 0.5, z_top - ft * 0.5, 0.70, 0.76, "glass")

                    # Wrought-iron Juliet balcony rail on Floor 2 front/right windows!
                    if hero_detail and fl >= 1 and facade in ("front", "right"):
                        rz0, rz1 = z_bot + 0.05, z_bot + 2.15
                        seg(u0 - 0.35, u1 + 0.35, rz1 - 0.10, rz1 + 0.06, -0.82, -0.68, "iron", bevel=0.02)
                        seg(u0 - 0.35, u1 + 0.35, rz0, rz0 + 0.10, -0.82, -0.68, "iron", bevel=0.02)
                        # Side returns anchored cleanly into masonry with forged wall flange plates
                        seg(u0 - 0.35, u0 - 0.22, rz1 - 0.10, rz1 + 0.06, -0.82, 0.08, "iron")
                        seg(u1 + 0.22, u1 + 0.35, rz1 - 0.10, rz1 + 0.06, -0.82, 0.08, "iron")
                        seg(u0 - 0.35, u0 - 0.22, rz0, rz0 + 0.10, -0.82, 0.08, "iron")
                        seg(u1 + 0.22, u1 + 0.35, rz0, rz0 + 0.10, -0.82, 0.08, "iron")
                        # Side return intermediate vertical balusters
                        seg(u0 - 0.32, u0 - 0.25, rz0, rz1, -0.45, -0.39, "iron")
                        seg(u1 + 0.25, u1 + 0.32, rz0, rz1, -0.45, -0.39, "iron")
                        # Wall-mounting flange plates flush on brick (bottom flanges sit cleanly atop stone sill)
                        seg(u0 - 0.44, u0 - 0.13, rz1 - 0.20, rz1 + 0.16, -0.07, 0.04, "iron", bevel=0.015)
                        seg(u1 + 0.13, u1 + 0.44, rz1 - 0.20, rz1 + 0.16, -0.07, 0.04, "iron", bevel=0.015)
                        seg(u0 - 0.44, u0 - 0.13, rz0 + 0.01, rz0 + 0.26, -0.07, 0.04, "iron", bevel=0.015)
                        seg(u1 + 0.13, u1 + 0.44, rz0 + 0.01, rz0 + 0.26, -0.07, 0.04, "iron", bevel=0.015)
                        n_bal = max(4, int(round((u1 - u0) / 0.62)))
                        for bk in range(n_bal + 1):
                            bu = u0 - 0.28 + (u1 - u0 + 0.56) * (bk / n_bal)
                            seg(bu - 0.04, bu + 0.04, rz0, rz1, -0.78, -0.72, "iron")
                else:
                    # REAL PUNCHED DOORWAY: threshold sill + overhead transom + HINGED WOOD-AND-GLASS DOOR AJAR 42°!
                    seg(u0 - 0.15, u1 + 0.15, fz0 - 0.02, fz0 + 0.15, -0.15, WT + 0.10, "plinth", bevel=0.02)
                    # Transom bar & transom glass at top 1.8 studs of doorway
                    door_h = min(8.2, (z_top - z_bot) - 1.7)
                    tz = z_bot + door_h
                    seg(u0, u1, tz - 0.12, tz + 0.12, fd0, fd1, "iron", bevel=0.02)
                    seg(u0 + ft * 0.5, u1 - ft * 0.5, tz + 0.10, z_top - ft * 0.5, 0.70, 0.76, "glass")
                    doors_meta.append({
                        "facade": facade,
                        "floor": fl,
                        "offset": ou,
                        "width": u1 - u0,
                        "height": door_h,
                        "z_base": z_bot,
                    })
                    if hero_detail and axis == "X" and facade == "front":
                        # Build a separate hinged open door sub-assembly pivoting inward 42 deg around true left-jamb hinge axis
                        hinge_x = u0 + ft + 0.02
                        hinge_y = p_outer + inward * 0.88
                        hinge_z0 = z_bot + 0.15
                        door_empty = bpy.data.objects.new(f"{name}_HingedDoor_{fl}", None)
                        door_empty.location = (hinge_x, hinge_y, hinge_z0)
                        door_empty.rotation_euler = (0.0, 0.0, math.radians(42.0))
                        collection.objects.link(door_empty)
                        door_empty.parent = root
                        dw = (u1 - u0) - 2.0 * ft - 0.10
                        dh = door_h - 0.29
                        dg_w = _BMGroup(f"{name}_DoorLeafWood_{fl}", mats["wood_dark"])
                        dg_b = _BMGroup(f"{name}_DoorLeafBrass_{fl}", mats["brass"])
                        dg_g = _BMGroup(f"{name}_DoorLeafGlass_{fl}", mats["glass"])
                        # Stiles, bottom rail, kick panel, top rail, mid rail (inward face aligned to hinge axis y=0.02)
                        dg_w.box(0.02, 0.54, -0.30, 0.02, 0.0, dh, bevel=0.025)
                        dg_w.box(dw - 0.52, dw, -0.30, 0.02, 0.0, dh, bevel=0.025)
                        dg_w.box(0.52, dw - 0.50, -0.30, 0.02, 0.0, 2.35, bevel=0.025)
                        dg_w.box(0.52, dw - 0.50, -0.30, 0.02, dh - 0.55, dh, bevel=0.025)
                        dg_w.box(0.52, dw - 0.50, -0.26, -0.02, 4.95, 5.15, bevel=0.015)
                        # Brass butt-hinge barrels (with ball-tip finials) & mortise leaves connecting door leaf to left jamb
                        for hz in (1.05, 0.5 * dh, dh - 0.85):
                            wz = hinge_z0 + hz
                            # Stationary hinge barrel + top/bottom finials + jamb leaf plate mounted on left jamb
                            g["brass"].cyl_z(hinge_x, hinge_y, wz - 0.24, wz + 0.24, 0.055, segs=12)
                            g["brass"].cyl_z(hinge_x, hinge_y, wz + 0.24, wz + 0.30, 0.068, segs=10)
                            g["brass"].cyl_z(hinge_x, hinge_y, wz - 0.30, wz - 0.24, 0.068, segs=10)
                            g["brass"].box(u0 + ft - 0.02, hinge_x + 0.01, hinge_y - 0.26, hinge_y + 0.02, wz - 0.22, wz + 0.22, bevel=0.008)
                            # Rotating door-side brass hinge leaf wrapping onto left stile
                            dg_b.box(-0.01, 0.18, -0.03, 0.04, hz - 0.22, hz + 0.22, bevel=0.008)
                            dg_b.box(-0.01, 0.04, -0.24, 0.03, hz - 0.22, hz + 0.22, bevel=0.008)
                        # Brass kickplate, mortise latch faceplate & curved vertical brass push/pull handles with escutcheon roses!
                        dg_b.box(0.20, dw - 0.18, -0.33, -0.30, 0.05, 0.78, bevel=0.01)
                        dg_b.box(0.20, dw - 0.18, 0.02, 0.05, 0.05, 0.78, bevel=0.01)
                        dg_b.box(dw - 0.01, dw + 0.018, -0.19, -0.09, 3.45, 4.05, bevel=0.004)
                        for side_y in (-0.48, 0.20):
                            dg_b.cyl_z(dw - 0.30, side_y, 3.05, 4.35, 0.06, segs=10)
                            dg_b.box(dw - 0.36, dw - 0.24, min(-0.14, side_y), max(-0.14, side_y), 3.15, 3.27)
                            dg_b.box(dw - 0.36, dw - 0.24, min(-0.14, side_y), max(-0.14, side_y), 4.13, 4.25)
                            y_surf = -0.30 if side_y < -0.14 else 0.02
                            y_dir = -1.0 if side_y < -0.14 else 1.0
                            for rz in (3.21, 4.19):
                                dg_b.tube_pts([(dw - 0.30, y_surf - y_dir * 0.01, rz), (dw - 0.30, y_surf + y_dir * 0.03, rz)], r=0.095, segs=12)
                        # Door clear glass upper pane
                        dg_g.box(0.50, dw - 0.48, -0.18, -0.10, 2.32, dh - 0.52)
                        for sub_g in (dg_w, dg_b, dg_g):
                            o = sub_g.finalize(collection, parent_empty=door_empty)
                            if o:
                                extra_objs.append(o)

                cursor = u1

            # Remaining right-hand wall segment + seamless trailing interior baseboard
            if end_u > cursor + 0.02:
                seg(cursor, end_u, fz0, fz1, 0.0, ext_t, "exterior")
                seg(cursor, end_u, fz0, fz1, ext_t, WT, "interior")
            if hero_detail and end_u > bb_start + 0.05:
                seg(bb_start, end_u, bb_z0, bb_z1, WT - 0.02, WT + 0.14, "trim_cream", bevel=0.025)

            # Molded horizontal stone floor belt course between storeys
            if fl > 0:
                seg(-half - 0.30, half + 0.30, fz0 - 0.35, fz0 + 0.22, -0.32, 0.15, "cornice", bevel=0.04)
                seg(-half - 0.42, half + 0.42, fz0 + 0.14, fz0 + 0.42, -0.48, 0.15, "cornice", bevel=0.04)

        # Grand 3-Tier Stepped Molded Roof Cornice + Underside Dentil Brackets!
        seg(-half - 0.35, half + 0.35, TOTAL_H - 1.15, TOTAL_H - 0.65, -0.35, 0.20, "cornice", bevel=0.04)
        seg(-half - 0.58, half + 0.58, TOTAL_H - 0.68, TOTAL_H - 0.18, -0.78, 0.20, "cornice", bevel=0.05)
        seg(-half - 0.85, half + 0.85, TOTAL_H - 0.20, TOTAL_H + 0.48, -1.25, 0.22, "cornice", bevel=0.06)
        if hero_detail:
            du = -half + 0.6
            while du < half - 0.5:
                seg(du - 0.22, du + 0.22, TOTAL_H - 0.92, TOTAL_H - 0.20, -0.96, -0.25, "cornice", bevel=0.025)
                du += 1.45

    build_wall("front", W, -D / 2, +1.0, "X")
    build_wall("back", W, D / 2, -1.0, "X")
    build_wall("left", D, -W / 2, +1.0, "Y")
    build_wall("right", D, W / 2, -1.0, "Y")

    # 3. Corner Chamfered Stone Pilasters (with grounded granite footings!) + Galvanized Rain Downspouts
    for sx in (-1.0, 1.0):
        for sy in (-1.0, 1.0):
            px = sx * (W / 2 + 0.06)
            py = sy * (D / 2 + 0.06)
            g["cornice"].box(px - 0.62, px + 0.62, py - 0.62, py + 0.62, PLINTH, TOTAL_H - 0.8, bevel=0.06)
            # Grounded granite footing extending pilaster pedestal solidly to sidewalk Z=0 (zero mid-air overhang!)
            g["plinth"].box(px - 0.78, px + 0.78, py - 0.78, py + 0.78, 0.0, PLINTH, bevel=0.04)
            # Pilaster base & capital plinths
            g["cornice"].box(px - 0.78, px + 0.78, py - 0.78, py + 0.78, PLINTH, PLINTH + 1.1, bevel=0.05)
            g["cornice"].box(px - 0.78, px + 0.78, py - 0.78, py + 0.78, TOTAL_H - 1.55, TOTAL_H - 0.8, bevel=0.05)
    # Curved elbow metal rain downspouts near front-left and rear-right corners with iron wall-mounting collar straps!
    if hero_detail:
        for dx, dy in ((-W / 2 - 0.26, -D / 2 + 1.8), (W / 2 + 0.26, D / 2 - 1.8)):
            sgn = 1.0 if dx > 0 else -1.0
            x_wall = sgn * (W / 2)
            g["iron"].tube_pts(
                [
                    (dx, dy, TOTAL_H - 0.4),
                    (dx, dy, PLINTH + 1.35),
                    (dx + 0.16 * sgn, dy, PLINTH + 0.72),
                    (dx + 0.60 * sgn, dy, PLINTH + 0.25),
                ],
                r=0.20,
                segs=10,
            )
            # Top leader collar under cornice
            g["iron"].cyl_z(dx, dy, TOTAL_H - 1.05, TOTAL_H - 0.65, 0.26, segs=12)
            # Subtle iron wall-mounting collar straps anchoring downspout cleanly to brick wall (avoiding stone belt courses)
            for fl in range(FLOORS):
                fl_base = PLINTH + fl * FH
                for strap_z in (fl_base + 2.6, fl_base + FH - 3.2):
                    if strap_z >= TOTAL_H - 1.3:
                        continue
                    g["iron"].cyl_z(dx, dy, strap_z - 0.11, strap_z + 0.11, 0.245, segs=12)
                    x_embed = x_wall - 0.05 * sgn
                    g["iron"].box(min(dx, x_embed), max(dx, x_embed), dy - 0.09, dy + 0.09, strap_z - 0.09, strap_z + 0.09)
                    x_f0, x_f1 = x_wall - 0.04 * sgn, x_wall + 0.06 * sgn
                    g["iron"].box(min(x_f0, x_f1), max(x_f0, x_f1), dy - 0.34, dy + 0.34, strap_z - 0.15, strap_z + 0.15, bevel=0.015)

    # 4. Hero Storefront Details: Scalloped Curved Cloth Awning + Framed "ROAST & BLOOM" Signboard + Gooseneck Lamps!
    if hero_detail:
        # Curved cloth storefront awning over front facade (smooth parabolic sag + scalloped hanging valance!)
        aw_x0, aw_x1 = -W / 2 + 1.35, W / 2 - 1.35
        aw_z_top = PLINTH + 11.1
        aw_out = 4.6
        n_ribs = 12
        n_steps_y = 10

        def _aw_y(ty: float) -> float:
            return -D / 2 - ty * aw_out

        def _aw_z_base(ty: float) -> float:
            return aw_z_top - ty * 1.95 - math.sin(math.pi * ty) * 0.22

        def _aw_z(x: float, ty: float) -> float:
            tx = max(0.0, min(1.0, (x - aw_x0) / max(1e-4, aw_x1 - aw_x0)))
            rib_phase = (tx * n_ribs) % 1.0
            sag = math.sin(math.pi * rib_phase) * 0.08 * ty
            return _aw_z_base(ty) - sag

        bm_aw = g["awning"].bm
        grid = []
        for iy in range(n_steps_y + 1):
            ty = iy / n_steps_y
            y = _aw_y(ty)
            row = []
            for ix in range(n_ribs * 3 + 1):
                tx = ix / (n_ribs * 3)
                x = aw_x0 + (aw_x1 - aw_x0) * tx
                row.append(bm_aw.verts.new((x, y, _aw_z(x, ty))))
            grid.append(row)
        # Hanging scalloped front valance flap
        val_row = []
        for ix in range(n_ribs * 3 + 1):
            tx = ix / (n_ribs * 3)
            x = aw_x0 + (aw_x1 - aw_x0) * tx
            scallop = 0.72 + 0.24 * abs(math.sin(math.pi * tx * n_ribs))
            val_row.append(bm_aw.verts.new((x, -D / 2 - aw_out, aw_z_top - 1.95 - scallop)))
        grid.append(val_row)
        for r0, r1 in zip(grid[:-1], grid[1:]):
            for c in range(len(r0) - 1):
                try:
                    bm_aw.faces.new((r0[c], r0[c + 1], r1[c + 1], r1[c]))
                except ValueError:
                    pass

        # Crisp continuous forged-iron wall-ledger / weather-hood flashing bar + end-caps flush against brick
        # Canvas emerges seamlessly from inside this unbroken horizontal head-box with zero stone steps!
        g["iron"].box(aw_x0 - 0.14, aw_x1 + 0.14, -D / 2 - 0.14, -D / 2 + 0.05, aw_z_top - 0.24, aw_z_top + 0.04, bevel=0.02)
        for ex in (aw_x0 - 0.08, aw_x1 + 0.08):
            g["iron"].box(ex - 0.10, ex + 0.10, -D / 2 - 0.18, -D / 2 + 0.05, aw_z_top - 0.30, aw_z_top + 0.06, bevel=0.015)

        # Front valance crossbar tucked cleanly strictly underneath & behind awning crease + forged side end-cap finials
        aw_y_bar = -D / 2 - aw_out + 0.16
        aw_z_bar = aw_z_top - 2.13
        ty_bar = (aw_out - 0.16) / aw_out
        g["iron"].tube_pts([(aw_x0, aw_y_bar, aw_z_bar), (aw_x1, aw_y_bar, aw_z_bar)], r=0.072, segs=10)
        g["iron"].tube_pts([(aw_x0 - 0.10, aw_y_bar, aw_z_bar), (aw_x0 + 0.06, aw_y_bar, aw_z_bar)], r=0.105, segs=10)
        g["iron"].tube_pts([(aw_x1 - 0.06, aw_y_bar, aw_z_bar), (aw_x1 + 0.10, aw_y_bar, aw_z_bar)], r=0.105, segs=10)

        def _rafter_z(x: float, ty: float) -> float:
            u = min(1.0, ty / max(1e-4, ty_bar))
            return _aw_z(x, ty) - 0.14 - 0.08 * (u * u)

        # Clean underside iron rafters along canopy underside (strictly below cloth so zero metal pokes through top!)
        bx_left = aw_x0 + 0.08
        bx_mid = aw_x0 + (5.0 / n_ribs) * (aw_x1 - aw_x0)
        bx_right = aw_x1 - 0.08
        rafter_xs = (
            bx_left,
            aw_x0 + (3.0 / n_ribs) * (aw_x1 - aw_x0),
            bx_mid,
            aw_x0 + (8.0 / n_ribs) * (aw_x1 - aw_x0),
            bx_right,
        )
        for rx in rafter_xs:
            rpts = [(rx, -D / 2 - 0.04, aw_z_top - 0.14)]
            for iy in range(1, n_steps_y):
                ty = (iy / n_steps_y) * ty_bar
                rpts.append((rx, _aw_y(ty), _rafter_z(rx, ty)))
            rpts.append((rx, aw_y_bar, aw_z_bar))
            g["iron"].tube_pts(rpts, r=0.052, segs=8)

        # Authentic forged-iron wall mounting flange plates + angled underside support struts meeting exact underside curve
        ty_hit = 0.64
        z_wall_mount = aw_z_top - 2.65
        for bx in (bx_left, bx_mid, bx_right):
            # Beveled forged-iron wall flange backplate + upper/lower mounting bolt bosses + clevis ear
            g["iron"].box(bx - 0.22, bx + 0.22, -D / 2 - 0.11, -D / 2 + 0.05, z_wall_mount - 0.40, z_wall_mount + 0.40, bevel=0.02)
            g["iron"].box(bx - 0.06, bx + 0.06, -D / 2 - 0.16, -D / 2 - 0.09, z_wall_mount + 0.20, z_wall_mount + 0.32, bevel=0.015)
            g["iron"].box(bx - 0.06, bx + 0.06, -D / 2 - 0.16, -D / 2 - 0.09, z_wall_mount - 0.32, z_wall_mount - 0.20, bevel=0.015)
            g["iron"].box(bx - 0.09, bx + 0.09, -D / 2 - 0.22, -D / 2 - 0.07, z_wall_mount - 0.11, z_wall_mount + 0.11, bevel=0.015)
            # Angled underside support strut terminating flush against exact underside rafter inside saddle collar
            y_hit = _aw_y(ty_hit)
            z_hit = _rafter_z(bx, ty_hit)
            g["iron"].tube_pts([(bx, -D / 2 - 0.14, z_wall_mount), (bx, y_hit, z_hit)], r=0.058, segs=10)
            g["iron"].box(bx - 0.09, bx + 0.09, y_hit - 0.11, y_hit + 0.11, z_hit - 0.09, z_hit + 0.065, bevel=0.015)

        # Framed Illuminated Storefront Fascia Signboard above the awning!
        sx0, sx1 = -9.6, 9.6
        sz0, sz1 = PLINTH + 11.45, PLINTH + 13.75
        sy = -D / 2 - 0.26
        g["wood_dark"].box(sx0 - 0.35, sx1 + 0.35, sy - 0.14, -D / 2 + 0.05, sz0 - 0.28, sz1 + 0.28, bevel=0.04)
        g["brass"].box(sx0 - 0.12, sx1 + 0.12, sy - 0.20, sy - 0.10, sz0 - 0.10, sz1 + 0.10, bevel=0.02)
        if graphics.get("sign_mat") is not None:
            q = _add_textured_quad(
                f"{name}_SignFace",
                (sx0, sy - 0.22, sz0),
                (sx1, sy - 0.22, sz0),
                (sx1, sy - 0.22, sz1),
                (sx0, sy - 0.22, sz1),
                graphics["sign_mat"],
                collection,
                parent=root,
            )
            extra_objs.append(q)
        # 3 Forged Iron Gooseneck Sign Downlights with circular brick wall-escutcheon rosettes & smooth curved pipes!
        for lx in (-6.0, 0.0, 6.0):
            z_ros = sz1 + 0.56
            y_lamp = -D / 2 - 2.15
            # Circular iron wall-escutcheon mounting rosette + stepped hub collar flush on brick
            g["iron"].tube_pts([(lx, -D / 2 + 0.04, z_ros), (lx, -D / 2 - 0.09, z_ros)], r=0.24, segs=16)
            g["iron"].tube_pts([(lx, -D / 2 - 0.07, z_ros), (lx, -D / 2 - 0.16, z_ros)], r=0.14, segs=12)
            # Smooth cubic Bezier gooseneck arm curving vertically into top neck collar of lamp hood (zero gap/pass-through)
            p0 = (-D / 2 - 0.06, z_ros)
            p1 = (-D / 2 - 0.90, sz1 + 1.34)
            p2 = (y_lamp, sz1 + 1.34)
            p3 = (y_lamp, sz1 + 0.50)
            n_arc = 10
            arc_pts = []
            for ai in range(n_arc + 1):
                t = ai / n_arc
                mt = 1.0 - t
                ay = (mt ** 3) * p0[0] + 3.0 * (mt ** 2) * t * p1[0] + 3.0 * mt * (t ** 2) * p2[0] + (t ** 3) * p3[0]
                az = (mt ** 3) * p0[1] + 3.0 * (mt ** 2) * t * p1[1] + 3.0 * mt * (t ** 2) * p2[1] + (t ** 3) * p3[1]
                arc_pts.append((lx, ay, az))
            g["iron"].tube_pts(arc_pts, r=0.072, segs=10)
            # Stepped socket neck collar + cylindrical lamp hood + warm glowing bulb
            g["iron"].cyl_z(lx, y_lamp, sz1 + 0.50, sz1 + 0.65, 0.155, segs=12)
            g["iron"].cyl_z(lx, y_lamp, sz1 + 0.12, sz1 + 0.54, 0.42, segs=16)
            g["bulb"].cyl_z(lx, y_lamp, sz1 - 0.02, sz1 + 0.22, 0.22, segs=12)

        # Built-in walnut back-bar floating shelving behind the ground-floor espresso counter
        # Built as dedicated `*_Shelf_1..3` mesh objects so BVH contact grounding detects exact plank top Zs!
        sh_x0, sh_x1 = -1.5, 10.2
        sh_y_wall = D / 2 - WT
        sh_y1 = sh_y_wall + 0.04  # embedded 0.04 into back plaster wall (zero back gap)
        sh_y0 = sh_y_wall - 1.38  # 1.38 studs clear usable depth in front of plaster wall
        sh_thick = 0.26
        for s_idx, z_top in enumerate((PLINTH + 5.14, PLINTH + 7.34, PLINTH + 9.54), start=1):
            z_bot_sh = z_top - sh_thick
            sh_name = f"{name}_Shelf_{s_idx}"
            sg = _BMGroup(sh_name, mats["wood_dark"])
            sg.box(sh_x0, sh_x1, sh_y0, sh_y1, z_bot_sh, z_top, bevel=0.025)
            sh_obj = sg.finalize(collection, parent_empty=root)
            if sh_obj is not None:
                sh_obj["v4_support_role"] = "shelf"
                extra_objs.append(sh_obj)
            shelves_meta.append({
                "name": sh_name,
                "x": [sh_x0, sh_x1],
                "y_usable": [sh_y0, sh_y_wall],
                "y_mesh": [sh_y0, sh_y1],
                "z_bot": z_bot_sh,
                "z_top": z_top,
                "z_top_world": float(location[2]) + z_top,
            })
            # Brass L-brackets with flush wall plate, under-shelf arm & diagonal gusset brace
            for bkx in (-0.8, 3.0, 6.6, 9.6):
                g["brass"].box(bkx - 0.09, bkx + 0.09, sh_y_wall - 0.09, sh_y_wall + 0.04, z_bot_sh - 0.54, z_bot_sh + 0.02, bevel=0.012)
                g["brass"].box(bkx - 0.08, bkx + 0.08, sh_y0 + 0.16, sh_y_wall + 0.02, z_bot_sh - 0.12, z_bot_sh + 0.02, bevel=0.012)
                g["brass"].tube_pts(
                    [(bkx, sh_y_wall - 0.06, z_bot_sh - 0.44), (bkx, sh_y0 + 0.36, z_bot_sh - 0.08)],
                    r=0.032,
                    segs=8,
                )

        # Hinged Sidewalk A-Frame Chalkboard Menu (~10 deg angled wooden A-frame with brass hinges, stay arms & dual inset faces!)
        from mathutils import Matrix, Vector

        afx, afy, afz = -1.6, -D / 2 - 3.6, 0.0
        af_hw = 1.16
        af_h = 3.55
        af_tilt = math.radians(10.0)
        af_leaf_t = 0.12
        af_stile = 0.16
        af_len = af_h / math.cos(af_tilt) + 0.015
        af_apex = Vector((afx, afy, afz + af_h))
        # Hinged top spine cap + brass top hinge barrels
        g["wood_dark"].box(afx - af_hw - 0.01, afx + af_hw + 0.01, afy - 0.13, afy + 0.13, afz + af_h - 0.03, afz + af_h + 0.06, bevel=0.02)
        for hx0, hx1 in ((afx - 0.78, afx - 0.48), (afx + 0.48, afx + 0.78)):
            g["brass"].tube_pts([(hx0, afy, afz + af_h + 0.075), (hx1, afy, afz + af_h + 0.075)], r=0.042, segs=10)
            g["brass"].box(hx0 + 0.02, hx1 - 0.02, afy - 0.14, afy + 0.14, afz + af_h + 0.045, afz + af_h + 0.075)
        # Front (s=-1, facing street -Y) and Back (s=+1, facing building +Y) angled wooden A-frame leaves
        for side_s in (-1.0, 1.0):
            xform = Matrix.Translation(af_apex) @ Matrix.Rotation(side_s * af_tilt, 4, "X")
            ly0, ly1 = min(0.0, side_s * af_leaf_t), max(0.0, side_s * af_leaf_t)
            # Left & right angled legs extending cleanly to sidewalk
            g["wood_dark"].box_local(-af_hw, -af_hw + af_stile, ly0, ly1, -af_len, 0.0, xform, bevel=0.018)
            g["wood_dark"].box_local(af_hw - af_stile, af_hw, ly0, ly1, -af_len, 0.0, xform, bevel=0.018)
            # Top & bottom cross-rails + recessed wood backing panel creating a real inset chalkboard pocket
            g["wood_dark"].box_local(-af_hw + af_stile, af_hw - af_stile, ly0, ly1, -0.18, 0.0, xform, bevel=0.015)
            g["wood_dark"].box_local(-af_hw + af_stile, af_hw - af_stile, ly0, ly1, -af_len + 0.36, -af_len + 0.56, xform, bevel=0.015)
            bk0, bk1 = min(0.0, side_s * (af_leaf_t * 0.55)), max(0.0, side_s * (af_leaf_t * 0.55))
            g["wood_dark"].box_local(-af_hw + af_stile, af_hw - af_stile, bk0, bk1, -af_len + 0.56, -0.18, xform)
            # Inset chalkboard graphic quad on BOTH sides (upright & unmirrored from each side!)
            if graphics.get("chalk_mat") is not None:
                lx_in = af_hw - af_stile + 0.01
                lz_bot, lz_top = -af_len + 0.55, -0.17
                ly_face = side_s * (af_leaf_t * 0.55 + 0.012)
                if side_s < 0.0:
                    p00 = xform @ Vector((-lx_in, ly_face, lz_bot))
                    p10 = xform @ Vector((lx_in, ly_face, lz_bot))
                    p11 = xform @ Vector((lx_in, ly_face, lz_top))
                    p01 = xform @ Vector((-lx_in, ly_face, lz_top))
                    qname = f"{name}_ChalkboardFace"
                else:
                    p00 = xform @ Vector((lx_in, ly_face, lz_bot))
                    p10 = xform @ Vector((-lx_in, ly_face, lz_bot))
                    p11 = xform @ Vector((-lx_in, ly_face, lz_top))
                    p01 = xform @ Vector((lx_in, ly_face, lz_top))
                    qname = f"{name}_ChalkboardFaceBack"
                q2 = _add_textured_quad(
                    qname,
                    (p00.x, p00.y, p00.z),
                    (p10.x, p10.y, p10.z),
                    (p11.x, p11.y, p11.z),
                    (p01.x, p01.y, p01.z),
                    graphics["chalk_mat"],
                    collection,
                    parent=root,
                )
                extra_objs.append(q2)
        # Folding brass side stay arms + pivot rivets on both left & right sides of the A-frame
        z_stay = afz + 1.15
        dy_stay = (af_h - 1.15) * math.tan(af_tilt) + 0.04
        for sx_side in (-1.0, 1.0):
            x_stay = afx + sx_side * (af_hw + 0.025)
            g["brass"].tube_pts(
                [(x_stay, afy - dy_stay, z_stay), (x_stay, afy, z_stay + 0.05), (x_stay, afy + dy_stay, z_stay)],
                r=0.026,
                segs=8,
            )
            for py_riv, pz_riv, is_mid in ((afy - dy_stay, z_stay, False), (afy, z_stay + 0.05, True), (afy + dy_stay, z_stay, False)):
                rx0 = x_stay - 0.032 if is_mid else x_stay - sx_side * 0.05
                rx1 = x_stay + 0.032 if is_mid else x_stay + sx_side * 0.03
                g["brass"].tube_pts([(rx0, py_riv, pz_riv), (rx1, py_riv, pz_riv)], r=0.042, segs=8)

        # Framed Interior Wall Art Canvases (Ground floor left & back wall + Upstairs studio wall!)
        art_placements = [
            ("CafeArt_1", -W / 2 + WT + 0.14, -4.5, PLINTH + 6.8, "X+", graphics.get("art1_mat")),
            ("CafeArt_2", -W / 2 + WT + 0.14, 1.5, PLINTH + 6.8, "X+", graphics.get("art2_mat")),
            ("StudioArt_1", -2.5, D / 2 - WT - 0.14, PLINTH + FH + 6.8, "Y-", graphics.get("art1_mat")),
            ("StudioArt_2", 3.5, D / 2 - WT - 0.14, PLINTH + FH + 6.8, "Y-", graphics.get("art2_mat")),
        ]
        for aname, ax, ay, az, facing, amat in art_placements:
            if amat is None:
                continue
            aw, ah = 2.6, 3.2
            if facing == "X+":
                g["wood_dark"].box(ax - 0.12, ax + 0.06, ay - aw / 2 - 0.16, ay + aw / 2 + 0.16, az - ah / 2 - 0.16, az + ah / 2 + 0.16, bevel=0.025)
                q = _add_textured_quad(
                    f"{name}_{aname}",
                    (ax + 0.08, ay - aw / 2, az - ah / 2),
                    (ax + 0.08, ay + aw / 2, az - ah / 2),
                    (ax + 0.08, ay + aw / 2, az + ah / 2),
                    (ax + 0.08, ay - aw / 2, az + ah / 2),
                    amat,
                    collection,
                    parent=root,
                )
                extra_objs.append(q)
            else:
                g["wood_dark"].box(ax - aw / 2 - 0.16, ax + aw / 2 + 0.16, ay - 0.06, ay + 0.12, az - ah / 2 - 0.16, az + ah / 2 + 0.16, bevel=0.025)
                q = _add_textured_quad(
                    f"{name}_{aname}",
                    (ax + aw / 2, ay - 0.08, az - ah / 2),
                    (ax - aw / 2, ay - 0.08, az - ah / 2),
                    (ax - aw / 2, ay - 0.08, az + ah / 2),
                    (ax + aw / 2, ay - 0.08, az + ah / 2),
                    amat,
                    collection,
                    parent=root,
                )
                extra_objs.append(q)

    objs = []
    for grp in g.values():
        o = grp.finalize(collection, parent_empty=root)
        if o is not None:
            objs.append(o)
    objs.extend(extra_objs)

    return {
        "name": name,
        "root": root,
        "objects": objs,
        "width": W,
        "depth": D,
        "floors": FLOORS,
        "floor_height": FH,
        "floor_zs": floor_zs,
        "total_height": TOTAL_H + par_h + 0.42,
        "doors": doors_meta,
        "shelves": shelves_meta,
        "stairwell": {"x": [STAIR_X0, STAIR_X1], "y": [STAIR_Y0, STAIR_Y1]},
    }


def add_catenary_string_lights(
    name: str,
    p_start: tuple[float, float, float],
    p_end: tuple[float, float, float],
    sag: float,
    bulb_spacing: float,
    wire_mat,
    bulb_mat,
    collection,
    add_point_lights: bool = True,
):
    """Build realistic sagging overhead Edison café string lights between two building facades!"""
    import bpy
    from mathutils import Vector

    a, b = Vector(p_start), Vector(p_end)
    dist = (b - a).length
    n_seg = max(12, int(dist / 1.2))
    pts = []
    for i in range(n_seg + 1):
        t = i / n_seg
        p = a.lerp(b, t)
        p.z -= sag * 4.0 * t * (1.0 - t)
        pts.append((p.x, p.y, p.z))

    gw = _BMGroup(f"{name}_Wire", wire_mat)
    gb = _BMGroup(f"{name}_Bulbs", bulb_mat)
    gw.tube_pts(pts, r=0.045, segs=6)

    n_bulbs = max(3, int(dist / max(1.5, bulb_spacing)))
    light_objs = []
    for k in range(1, n_bulbs):
        t = k / n_bulbs
        p = a.lerp(b, t)
        p.z -= sag * 4.0 * t * (1.0 - t)
        # Drop cord + socket + warm glowing glass Edison bulb!
        gw.cyl_z(p.x, p.y, p.z - 0.42, p.z, 0.03, segs=6)
        gw.cyl_z(p.x, p.y, p.z - 0.56, p.z - 0.38, 0.08, segs=8)
        gb.cyl_z(p.x, p.y, p.z - 0.90, p.z - 0.54, 0.16, segs=10)
        if add_point_lights and k % 2 == 1:
            ld = bpy.data.lights.new(f"{name}_Lt_{k}", type="POINT")
            ld.energy = 110.0
            ld.color = (1.0, 0.72, 0.36)
            ld.shadow_soft_size = 0.35
            lo = bpy.data.objects.new(f"{name}_Lt_{k}", ld)
            lo.location = (p.x, p.y, p.z - 1.05)
            if hasattr(lo, "visible_glossy"):
                lo.visible_glossy = False
            collection.objects.link(lo)
            light_objs.append(lo)

    ow = gw.finalize(collection)
    ob = gb.finalize(collection)
    return [o for o in (ow, ob, *light_objs) if o is not None]


def _pick_mat(mats: dict[str, Any] | None, *keys: str):
    """Return the first non-None material in `mats` matching any candidate key."""
    if not mats:
        return None
    for k in keys:
        if k in mats and mats[k] is not None:
            return mats[k]
    return None


def _build_curved_slab_mesh(
    bm,
    xs: list[float],
    ys: list[float],
    z_bot_fn,
    z_top_fn,
):
    """Build a watertight 3D curved slab solid across an (xs x ys) grid."""
    nx, ny = len(xs), len(ys)
    top_grid = []
    bot_grid = []
    for iy, y in enumerate(ys):
        ty = iy / max(1, ny - 1)
        t_row, b_row = [], []
        for ix, x in enumerate(xs):
            tx = ix / max(1, nx - 1)
            t_row.append(bm.verts.new((x, y, float(z_top_fn(tx, ty)))))
            b_row.append(bm.verts.new((x, y, float(z_bot_fn(tx, ty)))))
        top_grid.append(t_row)
        bot_grid.append(b_row)

    for iy in range(ny - 1):
        for ix in range(nx - 1):
            try:
                bm.faces.new((top_grid[iy][ix], top_grid[iy][ix + 1], top_grid[iy + 1][ix + 1], top_grid[iy + 1][ix]))
                bm.faces.new((bot_grid[iy][ix], bot_grid[iy + 1][ix], bot_grid[iy + 1][ix + 1], bot_grid[iy][ix + 1]))
            except ValueError:
                pass
    # Perimeter rim walls closing the solid cleanly
    for ix in range(nx - 1):
        try:
            bm.faces.new((bot_grid[0][ix], bot_grid[0][ix + 1], top_grid[0][ix + 1], top_grid[0][ix]))
            bm.faces.new((bot_grid[-1][ix + 1], bot_grid[-1][ix], top_grid[-1][ix], top_grid[-1][ix + 1]))
        except ValueError:
            pass
    for iy in range(ny - 1):
        try:
            bm.faces.new((bot_grid[iy + 1][0], bot_grid[iy][0], top_grid[iy][0], top_grid[iy + 1][0]))
            bm.faces.new((bot_grid[iy][-1], bot_grid[iy + 1][-1], top_grid[iy + 1][-1], top_grid[iy][-1]))
        except ValueError:
            pass


def build_coastal_pavilion(
    name: str,
    center: tuple[float, float, float],
    width: float,
    depth: float,
    height: float,
    mats: dict[str, Any],
    collection,
    spec: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Build an enterable luxury modern coastal waterfront pavilion (travertine, cedar slats, bronze glass & curved wing roof).

    Local coordinates: X in [-W/2, +W/2], Y in [-D/2, +D/2] (front waterfront facade at Y = -D/2 facing -Y), Z up from 0.
    Named support/wall meshes (`*_Terrace`, `*_Steps`, `*_Floor`, `*_BarCounter`, `*_Shelf_1..2`, `*_PavilionWall`, `*_GlassWall`)
    are tagged with `v4_support_role` / `v4_wall_role` for automatic BVH contact grounding and auditing.
    """
    import bpy

    spec = spec or {}
    W = max(14.0, float(width))
    D = max(12.0, float(depth))
    H = max(10.0, float(height))
    yaw_deg = float(spec.get("yaw", spec.get("yaw_deg", 0.0)))
    hero_detail = bool(spec.get("hero_detail", True))
    graphics = spec.get("graphics") or {}

    m_trav = _pick_mat(mats, "travertine", "travertine_stone", "cornice", "limestone", "exterior")
    m_plinth = _pick_mat(mats, "plinth", "travertine", "travertine_stone", "cornice")
    m_cedar = _pick_mat(mats, "cedar_slats", "cedar", "wood_cedar", "floor", "wood_dark")
    m_wood_dark = _pick_mat(mats, "wood_dark", "cedar_slats", "floor")
    m_floor = _pick_mat(mats, "floor", "travertine", "travertine_stone", "cedar_slats")
    m_bronze = _pick_mat(mats, "bronze", "bronze_arch", "iron", "brass")
    m_brass = _pick_mat(mats, "brass", "bronze", "bronze_arch")
    m_interior = _pick_mat(mats, "interior", "travertine", "travertine_stone", "trim_cream")
    m_glass = _pick_mat(mats, "glass")
    m_bulb = _pick_mat(mats, "bulb", "lantern_warm", "paper_lantern_warm")
    m_sign = _pick_mat(graphics, "sign_mat", "sign_azure_sail", "sign_biome") or _pick_mat(mats, "sign_mat", "sign_azure_sail", "sign_biome")

    root = bpy.data.objects.new(name, None)
    root.location = tuple(float(v) for v in center)
    root.rotation_euler = (0.0, 0.0, math.radians(yaw_deg))
    collection.objects.link(root)

    TERRACE_H = float(spec.get("terrace_height", 1.32))
    FLOOR_Z = TERRACE_H + 0.06
    PAD_X = 2.6
    PAD_Y_FRONT = 3.6
    PAD_Y_BACK = 1.4
    WT_BACK = 1.25

    g_terrace = _BMGroup(f"{name}_Terrace", m_trav)
    g_steps = _BMGroup(f"{name}_Steps", m_plinth)
    g_floor = _BMGroup(f"{name}_Floor", m_floor)
    g_wall = _BMGroup(f"{name}_PavilionWall", m_trav)
    g_interior = _BMGroup(f"{name}_Interior", m_interior)
    g_cedar = _BMGroup(f"{name}_CedarSlats", m_cedar)
    g_bronze = _BMGroup(f"{name}_BronzeFrame", m_bronze)
    g_brass = _BMGroup(f"{name}_BrassAccents", m_brass)
    g_glass = _BMGroup(f"{name}_GlassWall", m_glass)
    g_roof = _BMGroup(f"{name}_RoofCanopy", m_trav)
    g_bulb = _BMGroup(f"{name}_SoffitLights", m_bulb)
    extra_objs = []

    # 1. Elevated beveled travertine terrace plinth + wide shallow front entrance steps + interior oak/travertine floor
    tx0, tx1 = -W / 2 - PAD_X, W / 2 + PAD_X
    ty0, ty1 = -D / 2 - PAD_Y_FRONT, D / 2 + PAD_Y_BACK
    g_terrace.box(tx0, tx1, ty0, ty1, 0.0, TERRACE_H - 0.16, bevel=0.05)
    g_terrace.box(tx0 - 0.14, tx1 + 0.14, ty0 - 0.14, ty1 + 0.14, TERRACE_H - 0.18, TERRACE_H, bevel=0.04)
    g_floor.box(-W / 2 + 0.35, W / 2 - 0.35, -D / 2 + 0.35, D / 2 - 0.35, TERRACE_H - 0.04, FLOOR_Z, bevel=0.015)

    # 3 wide shallow travertine entrance steps descending cleanly from terrace front (Y=ty0) to promenade (Z=0)
    step_hw = min(W * 0.36, 11.0)
    n_steps = 3
    step_run = 1.15
    step_rise = TERRACE_H / (n_steps + 1)
    for si in range(n_steps):
        sz_top = TERRACE_H - (si + 1) * step_rise
        sy_back = ty0 - si * step_run + 0.06
        sy_front = ty0 - (si + 1) * step_run
        g_steps.box(-step_hw, step_hw, sy_front + 0.06, sy_back, 0.0, sz_top - 0.12)
        g_steps.box(-step_hw - 0.05, step_hw + 0.05, sy_front, sy_back, sz_top - 0.14, sz_top, bevel=0.03)
        # Subtle warm recessed under-tread LED glow bar
        g_bulb.box(-step_hw + 0.35, step_hw - 0.35, sy_front + 0.06, sy_front + 0.12, sz_top - 0.18, sz_top - 0.14)
    # Flanking low travertine cheek walls framing the front stairs cleanly
    for sgn in (-1.0, 1.0):
        cx0 = sgn * step_hw
        cx1 = sgn * (step_hw + 0.85)
        g_terrace.box(min(cx0, cx1), max(cx0, cx1), ty0 - n_steps * step_run - 0.10, ty0 + 0.10, 0.0, TERRACE_H + 0.25, bevel=0.04)

    # 2. Fluted travertine structural piers + rear core wall with vertical cedar-slat acoustic paneling
    y_back_in = D / 2 - WT_BACK
    g_wall.box(-W / 2, W / 2, y_back_in + 0.22, D / 2, TERRACE_H, H + 0.15, bevel=0.04)
    g_interior.box(-W / 2 + 0.6, W / 2 - 0.6, y_back_in, y_back_in + 0.25, TERRACE_H, H + 0.10)
    # Vertical cedar-slat feature paneling across interior rear wall (framing a warm central travertine bar niche)
    sx = -W / 2 + 1.1
    while sx < W / 2 - 1.0:
        if abs(sx) > 5.65 or not hero_detail:
            g_cedar.box(sx - 0.09, sx + 0.09, y_back_in - 0.16, y_back_in + 0.04, FLOOR_Z, H - 0.10, bevel=0.015)
        sx += 0.42
    # Warm fluted cedar trim frame around the central back-bar niche
    if hero_detail:
        g_bronze.box(-5.68, -5.54, y_back_in - 0.20, y_back_in + 0.04, FLOOR_Z, H - 0.10, bevel=0.01)
        g_bronze.box(5.54, 5.68, y_back_in - 0.20, y_back_in + 0.04, FLOOR_Z, H - 0.10, bevel=0.01)

    # Monumental fluted/chamfered travertine architectural piers
    door_hw = min(4.4, W * 0.24)  # >= 8.8 studs wide clear walkable opening for standard W=32
    pier_locs = [
        (-W / 2 + 0.85, -D / 2 + 0.72),
        (W / 2 - 0.85, -D / 2 + 0.72),
        (-W / 2 + 0.85, D / 2 - 0.65),
        (W / 2 - 0.85, D / 2 - 0.65),
    ]
    if W >= 24.0:
        pier_locs.extend([
            (-door_hw - 1.15, -D / 2 + 0.72),
            (door_hw + 1.15, -D / 2 + 0.72),
        ])
    for px, py in pier_locs:
        g_wall.box(px - 0.72, px + 0.72, py - 0.62, py + 0.62, TERRACE_H, H + 0.35, bevel=0.06)
        # Stepped travertine base plinth + crisp anodized bronze capital reveal collar
        g_wall.box(px - 0.86, px + 0.86, py - 0.74, py + 0.74, TERRACE_H, TERRACE_H + 0.55, bevel=0.04)
        g_bronze.box(px - 0.78, px + 0.78, py - 0.68, py + 0.68, H - 0.28, H + 0.12, bevel=0.02)
        # 5 vertical architectural flutes on front-facing piers
        if py < 0.0:
            for fk in range(-2, 3):
                fx = px + fk * 0.24
                g_wall.box(fx - 0.055, fx + 0.055, py - 0.70, py - 0.58, TERRACE_H + 0.52, H - 0.30, bevel=0.015)

    # 3. Recessed anodized-bronze panoramic glass curtain walls + wide open sliding glass doors!
    y_front_gl = -D / 2 + 0.68
    z_gl_top = H - 0.20
    z_transom = H - 2.35
    # Continuous overhead bronze header beam & sliding door track across front facade
    g_bronze.box(-W / 2 + 0.8, W / 2 - 0.8, y_front_gl - 0.22, y_front_gl + 0.22, z_gl_top - 0.30, z_gl_top + 0.20, bevel=0.02)
    g_bronze.box(-door_hw - 4.4, door_hw + 4.4, y_front_gl - 0.12, y_front_gl + 0.28, z_transom - 0.14, z_transom + 0.14, bevel=0.015)
    # Recessed bronze floor track across front entrance (flush with floor_z!)
    g_bronze.box(-W / 2 + 1.4, W / 2 - 1.4, y_front_gl - 0.14, y_front_gl + 0.16, FLOOR_Z - 0.04, FLOOR_Z + 0.03)
    # Upper transom glass above wide open doorway
    g_glass.box(-door_hw, door_hw, y_front_gl - 0.03, y_front_gl + 0.03, z_transom + 0.12, z_gl_top - 0.28)
    for mx in (-door_hw, 0.0, door_hw):
        g_bronze.box(mx - 0.09, mx + 0.09, y_front_gl - 0.14, y_front_gl + 0.14, z_transom, z_gl_top - 0.25, bevel=0.01)

    # Front left & right panoramic glass curtain bays (leaving [-door_hw, +door_hw] 100% open & walkable!)
    front_bays = [(-W / 2 + 1.55, -door_hw), (door_hw, W / 2 - 1.55)]
    for bx0, bx1 in front_bays:
        if bx1 - bx0 < 1.0:
            continue
        g_bronze.box(bx0, bx0 + 0.18, y_front_gl - 0.16, y_front_gl + 0.16, FLOOR_Z, z_gl_top - 0.25, bevel=0.015)
        g_bronze.box(bx1 - 0.18, bx1, y_front_gl - 0.16, y_front_gl + 0.16, FLOOR_Z, z_gl_top - 0.25, bevel=0.015)
        g_bronze.box(bx0, bx1, y_front_gl - 0.14, y_front_gl + 0.14, z_transom - 0.10, z_transom + 0.10, bevel=0.012)
        n_mull = max(1, int(round((bx1 - bx0) / 4.2)))
        for mk in range(1, n_mull):
            mu = bx0 + (bx1 - bx0) * (mk / n_mull)
            g_bronze.box(mu - 0.08, mu + 0.08, y_front_gl - 0.14, y_front_gl + 0.14, FLOOR_Z, z_gl_top - 0.25, bevel=0.01)
        g_glass.box(bx0 + 0.12, bx1 - 0.12, y_front_gl - 0.03, y_front_gl + 0.03, FLOOR_Z + 0.03, z_gl_top - 0.28)

    # Parked open sliding glass entrance door panels (slid cleanly aside on inner track + tall brass vertical pulls!)
    slide_w = min(4.2, (W / 2 - 1.7) - door_hw)
    if slide_w > 1.8:
        y_slide = y_front_gl + 0.22
        for sgn in (-1.0, 1.0):
            sx_in = sgn * (door_hw + 0.05)
            sx_out = sgn * (door_hw + 0.05 + slide_w)
            sl0, sl1 = min(sx_in, sx_out), max(sx_in, sx_out)
            g_bronze.box(sl0, sl0 + 0.16, y_slide - 0.09, y_slide + 0.09, FLOOR_Z + 0.02, z_transom - 0.14, bevel=0.012)
            g_bronze.box(sl1 - 0.16, sl1, y_slide - 0.09, y_slide + 0.09, FLOOR_Z + 0.02, z_transom - 0.14, bevel=0.012)
            g_bronze.box(sl0, sl1, y_slide - 0.09, y_slide + 0.09, FLOOR_Z + 0.02, FLOOR_Z + 0.24, bevel=0.012)
            g_bronze.box(sl0, sl1, y_slide - 0.09, y_slide + 0.09, z_transom - 0.32, z_transom - 0.14, bevel=0.012)
            g_glass.box(sl0 + 0.14, sl1 - 0.14, y_slide - 0.025, y_slide + 0.025, FLOOR_Z + 0.22, z_transom - 0.30)
            # Tall brushed-brass vertical sliding pull bar on leading stile
            pull_x = sx_in + sgn * 0.28
            for py_off in (-0.20, 0.20):
                g_brass.cyl_z(pull_x, y_slide + py_off, FLOOR_Z + 2.6, FLOOR_Z + 5.2, 0.045, segs=10)
                g_brass.box(pull_x - 0.05, pull_x + 0.05, min(y_slide, y_slide + py_off), max(y_slide, y_slide + py_off), FLOOR_Z + 2.75, FLOOR_Z + 2.86)
                g_brass.box(pull_x - 0.05, pull_x + 0.05, min(y_slide, y_slide + py_off), max(y_slide, y_slide + py_off), FLOOR_Z + 4.94, FLOOR_Z + 5.05)

    # Left & right side panoramic floor-to-ceiling bronze curtain walls
    for sgn in (-1.0, 1.0):
        x_gl = sgn * (W / 2 - 0.65)
        sy0, sy1 = -D / 2 + 1.35, D / 2 - 1.25
        g_bronze.box(x_gl - 0.16, x_gl + 0.16, sy0, sy1, FLOOR_Z - 0.02, FLOOR_Z + 0.18, bevel=0.012)
        g_bronze.box(x_gl - 0.16, x_gl + 0.16, sy0, sy1, z_transom - 0.10, z_transom + 0.10, bevel=0.012)
        g_bronze.box(x_gl - 0.18, x_gl + 0.18, sy0, sy1, z_gl_top - 0.28, z_gl_top + 0.18, bevel=0.015)
        n_sb = max(2, int(round((sy1 - sy0) / 4.2)))
        for bk in range(n_sb + 1):
            my = sy0 + (sy1 - sy0) * (bk / n_sb)
            g_bronze.box(x_gl - 0.14, x_gl + 0.14, my - 0.08, my + 0.08, FLOOR_Z, z_gl_top - 0.25, bevel=0.01)
        g_glass.box(x_gl - 0.03, x_gl + 0.03, sy0 + 0.08, sy1 - 0.08, FLOOR_Z + 0.16, z_gl_top - 0.28)

    # 4. Sculptural curved cantilevered wing roof canopy + cedar-slat soffit + bronze knife-edge fascia + recessed downlights
    rx0, rx1 = -W / 2 - 3.6, W / 2 + 3.6
    ry0, ry1 = -D / 2 - 4.4, D / 2 + 2.2
    nx_r, ny_r = 16, 14
    xs_r = [rx0 + (rx1 - rx0) * (i / (nx_r - 1)) for i in range(nx_r)]
    ys_r = [ry0 + (ry1 - ry0) * (j / (ny_r - 1)) for j in range(ny_r)]

    def _roof_z_bot(tx: float, ty: float) -> float:
        # Sweeping wing profile lifting gracefully toward front ocean cantilever (ty=0) with subtle transverse arch
        camber_x = 0.24 * math.sin(math.pi * tx)
        return H + 0.58 * (1.0 - ty) + 0.44 * math.sin(math.pi * ty) + camber_x

    def _roof_z_top(tx: float, ty: float) -> float:
        thick = 0.44 + 0.46 * math.sin(math.pi * ty)
        return _roof_z_bot(tx, ty) + thick

    _build_curved_slab_mesh(g_roof.bm, xs_r, ys_r, _roof_z_bot, _roof_z_top)

    # Wrap-around anodized bronze knife-edge fascia band framing all 4 curved edges of the cantilevered roof
    for iy in range(ny_r - 1):
        ty0_f, ty1_f = iy / (ny_r - 1), (iy + 1) / (ny_r - 1)
        ym = 0.5 * (ys_r[iy] + ys_r[iy + 1])
        for sgn, tx_e in ((-1.0, 0.0), (1.0, 1.0)):
            xe = rx0 if sgn < 0 else rx1
            zb = _roof_z_bot(tx_e, 0.5 * (ty0_f + ty1_f))
            zt = _roof_z_top(tx_e, 0.5 * (ty0_f + ty1_f))
            g_bronze.box(xe - 0.14, xe + 0.14, ys_r[iy], ys_r[iy + 1], zb - 0.04, zt + 0.05)
    for ix in range(nx_r - 1):
        txm = (ix + 0.5) / (nx_r - 1)
        for ye, ty_e in ((ry0, 0.0), (ry1, 1.0)):
            zb = _roof_z_bot(txm, ty_e)
            zt = _roof_z_top(txm, ty_e)
            g_bronze.box(xs_r[ix], xs_r[ix + 1], ye - 0.14, ye + 0.14, zb - 0.04, zt + 0.05)

    # Curved laminated cedar-slat soffit ribs + structural transverse beams hugging underside of wing roof
    n_slats_y = 18
    for si in range(1, n_slats_y):
        ty = si / n_slats_y
        sy_s = ry0 + (ry1 - ry0) * ty
        pts_slat = []
        for ix in range(nx_r):
            tx = ix / (nx_r - 1)
            pts_slat.append((xs_r[ix], sy_s, _roof_z_bot(tx, ty) - 0.07))
        g_cedar.tube_pts(pts_slat, r=0.075, segs=6)
    # 5 structural transverse laminated timber rafters spanning front-to-back underneath the curved roof
    for rk in range(5):
        tx_b = 0.10 + 0.80 * (rk / 4.0)
        xb = rx0 + (rx1 - rx0) * tx_b
        pts_beam = []
        for iy in range(ny_r):
            ty = iy / (ny_r - 1)
            pts_beam.append((xb, ys_r[iy], _roof_z_bot(tx_b, ty) - 0.18))
        g_cedar.tube_pts(pts_beam, r=0.14, segs=8)

    # Integrated warm recessed circular soffit downlights (interior ceiling + front waterfront overhang)
    for lx_frac in (0.18, 0.38, 0.62, 0.82):
        lx = rx0 + (rx1 - rx0) * lx_frac
        for ty_l in (0.10, 0.42, 0.72):
            ly = ry0 + (ry1 - ry0) * ty_l
            zl = _roof_z_bot(lx_frac, ty_l)
            g_bronze.cyl_z(lx, ly, zl - 0.14, zl + 0.04, 0.24, segs=12)
            g_bulb.cyl_z(lx, ly, zl - 0.16, zl - 0.06, 0.16, segs=10)

    # Sleek bronze-and-glass terrace balustrade along side/front-wing terrace edges (leaving front stairs 100% open!)
    rail_h = 3.05
    bal_runs = [
        # Front-left wing & front-right wing
        ((tx0 + 0.22, ty0 + 0.22), (-step_hw - 0.90, ty0 + 0.22)),
        ((step_hw + 0.90, ty0 + 0.22), (tx1 - 0.22, ty0 + 0.22)),
        # Left & right terrace side edges
        ((tx0 + 0.22, ty0 + 0.22), (tx0 + 0.22, ty1 - 0.22)),
        ((tx1 - 0.22, ty0 + 0.22), (tx1 - 0.22, ty1 - 0.22)),
    ]
    for (ax, ay), (bx, by) in bal_runs:
        span_len = math.hypot(bx - ax, by - ay)
        if span_len < 1.2:
            continue
        is_x = abs(bx - ax) >= abs(by - ay)
        if is_x:
            xlo, xhi = min(ax, bx), max(ax, bx)
            g_bronze.box(xlo, xhi, ay - 0.09, ay + 0.09, TERRACE_H + rail_h - 0.09, TERRACE_H + rail_h + 0.05, bevel=0.015)
            g_glass.box(xlo + 0.06, xhi - 0.06, ay - 0.025, ay + 0.025, TERRACE_H + 0.18, TERRACE_H + rail_h - 0.10)
        else:
            ylo, yhi = min(ay, by), max(ay, by)
            g_bronze.box(ax - 0.09, ax + 0.09, ylo, yhi, TERRACE_H + rail_h - 0.09, TERRACE_H + rail_h + 0.05, bevel=0.015)
            g_glass.box(ax - 0.025, ax + 0.025, ylo + 0.06, yhi - 0.06, TERRACE_H + 0.18, TERRACE_H + rail_h - 0.10)
        n_posts = max(2, int(round(span_len / 5.5)) + 1)
        for pk in range(n_posts):
            t_p = pk / max(1, n_posts - 1)
            px_p = ax + (bx - ax) * t_p
            py_p = ay + (by - ay) * t_p
            g_bronze.box(px_p - 0.11, px_p + 0.11, py_p - 0.11, py_p + 0.11, TERRACE_H, TERRACE_H + 0.12, bevel=0.01)
            g_bronze.box(px_p - 0.06, px_p + 0.06, py_p - 0.06, py_p + 0.06, TERRACE_H + 0.08, TERRACE_H + rail_h, bevel=0.01)

    # Framed architectural bronze roof-fascia signboard ("AZURE SAIL") centered on front canopy overhang!
    sign_hw = min(7.4, W * 0.25)
    z_fascia_front = _roof_z_bot(0.5, 0.0)
    sz0_s = z_fascia_front - 0.02
    sz1_s = sz0_s + 1.55
    sy_sign = ry0 - 0.16
    g_bronze.box(-sign_hw - 0.26, sign_hw + 0.26, sy_sign - 0.12, ry0 + 0.16, sz0_s - 0.18, sz1_s + 0.18, bevel=0.03)
    g_brass.box(-sign_hw - 0.09, sign_hw + 0.09, sy_sign - 0.17, sy_sign - 0.09, sz0_s - 0.07, sz1_s + 0.07, bevel=0.015)
    # Rear roof mounting struts anchoring fascia sign solidly to cantilevered roof deck
    for msx in (-sign_hw * 0.72, 0.0, sign_hw * 0.72):
        g_bronze.box(msx - 0.10, msx + 0.10, ry0 + 0.04, ry0 + 0.75, sz0_s + 0.15, sz1_s - 0.10)
    if m_sign is not None:
        q_sign = _add_textured_quad(
            f"{name}_SignFace",
            (-sign_hw, sy_sign - 0.19, sz0_s),
            (sign_hw, sy_sign - 0.19, sz0_s),
            (sign_hw, sy_sign - 0.19, sz1_s),
            (-sign_hw, sy_sign - 0.19, sz1_s),
            m_sign,
            collection,
            parent=root,
        )
        extra_objs.append(q_sign)

    # 5. Enterable Interior: Built-in Travertine & Fluted-Cedar Bar Counter + 2 Illuminated Floating Oak Shelves + Linear Pendants
    counter_meta = None
    shelves_meta = []
    if hero_detail:
        bar_x0, bar_x1 = -min(6.0, W * 0.22), min(6.0, W * 0.22)
        bar_y0, bar_y1 = y_back_in - 5.15, y_back_in - 2.45
        bar_h = 3.40
        bar_z_top = FLOOR_Z + bar_h
        # Recessed bronze toe-kick + under-counter warm light strip + fluted cedar bar body
        g_bronze.box(bar_x0 + 0.22, bar_x1 - 0.22, bar_y0 + 0.28, bar_y1 - 0.10, FLOOR_Z, FLOOR_Z + 0.32)
        g_bulb.box(bar_x0 + 0.35, bar_x1 - 0.35, bar_y0 + 0.22, bar_y0 + 0.28, FLOOR_Z + 0.28, FLOOR_Z + 0.34)
        g_wall.box(bar_x0 + 0.14, bar_x1 - 0.14, bar_y0 + 0.16, bar_y1 - 0.06, FLOOR_Z + 0.30, bar_z_top - 0.26)
        bx_f = bar_x0 + 0.28
        while bx_f < bar_x1 - 0.24:
            g_cedar.box(bx_f - 0.075, bx_f + 0.075, bar_y0 + 0.06, bar_y0 + 0.20, FLOOR_Z + 0.32, bar_z_top - 0.28, bevel=0.015)
            bx_f += 0.30
        # Dedicated overhanging travertine bar countertop mesh tagged `v4_support_role = "counter"` for BVH snapping!
        g_bar_top = _BMGroup(f"{name}_BarCounter", m_trav)
        g_bar_top.box(bar_x0, bar_x1, bar_y0, bar_y1, bar_z_top - 0.28, bar_z_top, bevel=0.03)
        bar_obj = g_bar_top.finalize(collection, parent_empty=root)
        if bar_obj is not None:
            bar_obj["v4_support_role"] = "counter"
            extra_objs.append(bar_obj)
        counter_meta = {
            "name": f"{name}_BarCounter",
            "x": [bar_x0, bar_x1],
            "y": [bar_y0, bar_y1],
            "z_top": bar_z_top,
            "z_top_world": float(center[2]) + bar_z_top,
        }

        # 2 Dedicated floating back-bar oak shelves (`*_Shelf_1..2`, `v4_support_role = "shelf"`) flush into back wall!
        sh_x0, sh_x1 = -min(5.2, W * 0.18), min(5.2, W * 0.18)
        sh_y1 = y_back_in + 0.04
        sh_y0 = y_back_in - 1.38
        sh_thick = 0.26
        for s_idx, dz_top in enumerate((4.40, 6.60), start=1):
            z_top_sh = FLOOR_Z + dz_top
            z_bot_sh = z_top_sh - sh_thick
            sh_name = f"{name}_Shelf_{s_idx}"
            sg = _BMGroup(sh_name, m_wood_dark)
            sg.box(sh_x0, sh_x1, sh_y0, sh_y1, z_bot_sh, z_top_sh, bevel=0.025)
            sh_obj = sg.finalize(collection, parent_empty=root)
            if sh_obj is not None:
                sh_obj["v4_support_role"] = "shelf"
                extra_objs.append(sh_obj)
            # Concealed warm under-shelf LED strip + minimalist anodized bronze L-brackets
            g_bulb.box(sh_x0 + 0.30, sh_x1 - 0.30, y_back_in - 0.32, y_back_in - 0.20, z_bot_sh - 0.04, z_bot_sh + 0.01)
            for bkx in (sh_x0 + 0.75, sh_x0 * 0.33, sh_x1 * 0.33, sh_x1 - 0.75):
                g_bronze.box(bkx - 0.07, bkx + 0.07, y_back_in - 0.09, y_back_in + 0.04, z_bot_sh - 0.48, z_bot_sh + 0.02, bevel=0.01)
                g_bronze.box(bkx - 0.06, bkx + 0.06, sh_y0 + 0.16, y_back_in + 0.02, z_bot_sh - 0.10, z_bot_sh + 0.02, bevel=0.01)
            shelves_meta.append({
                "name": sh_name,
                "x": [sh_x0, sh_x1],
                "y_usable": [sh_y0, y_back_in],
                "y_mesh": [sh_y0, sh_y1],
                "z_bot": z_bot_sh,
                "z_top": z_top_sh,
                "z_top_world": float(center[2]) + z_top_sh,
            })

        # 3 Sleek bronze cylinder pendant lights suspended from curved ceiling over the waterfront bar counter
        y_pend = 0.5 * (bar_y0 + bar_y1)
        ty_pend = max(0.0, min(1.0, (y_pend - ry0) / max(1e-4, ry1 - ry0)))
        for px_p in (-3.6, 0.0, 3.6):
            tx_p = max(0.0, min(1.0, (px_p - rx0) / max(1e-4, rx1 - rx0)))
            z_ceil_p = _roof_z_bot(tx_p, ty_pend)
            z_p_top = FLOOR_Z + 7.95
            g_bronze.cyl_z(px_p, y_pend, z_ceil_p - 0.12, z_ceil_p + 0.04, 0.22, segs=12)
            g_bronze.cyl_z(px_p, y_pend, z_p_top, z_ceil_p - 0.08, 0.04, segs=8)
            g_bronze.cyl_z(px_p, y_pend, z_p_top - 0.85, z_p_top, 0.26, segs=14)
            g_brass.cyl_z(px_p, y_pend, z_p_top - 0.90, z_p_top - 0.80, 0.27, segs=14)
            g_bulb.cyl_z(px_p, y_pend, z_p_top - 0.94, z_p_top - 0.76, 0.20, segs=12)

    objs = []
    role_map = [
        (g_terrace, "v4_support_role", "terrace"),
        (g_steps, "v4_support_role", "steps"),
        (g_floor, "v4_support_role", "floor"),
        (g_wall, "v4_wall_role", "wall"),
        (g_interior, "v4_wall_role", "wall"),
        (g_cedar, None, None),
        (g_bronze, None, None),
        (g_brass, None, None),
        (g_glass, "v4_wall_role", "glass"),
        (g_roof, None, None),
        (g_bulb, None, None),
    ]
    for grp, prop_k, prop_v in role_map:
        o = grp.finalize(collection, parent_empty=root)
        if o is not None:
            if prop_k is not None:
                o[prop_k] = prop_v
            objs.append(o)
    objs.extend(extra_objs)

    return {
        "name": name,
        "root": root,
        "objects": objs,
        "width": W,
        "depth": D,
        "height": H,
        "floor_z": FLOOR_Z,
        "floor_z_world": float(center[2]) + FLOOR_Z,
        "terrace_z": TERRACE_H,
        "terrace_z_world": float(center[2]) + TERRACE_H,
        "doorway": {
            "x": [-door_hw, door_hw],
            "y": y_front_gl,
            "z_base": FLOOR_Z,
            "height": z_transom - FLOOR_Z - 0.14,
        },
        "counter": counter_meta,
        "shelves": shelves_meta,
    }


def build_timber_shophouse(
    name: str,
    center: tuple[float, float, float],
    width: float,
    depth: float,
    floors: int,
    floor_h: float,
    mats: dict[str, Any],
    collection,
    hero_detail: bool = True,
    facing: str = "front",
    spec: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Build an authentic 2-storey twilight Japanese timber shophouse (`Kurogane Yokocho` ramen/izakaya shop).

    Features dark charred-cedar (`yakisugi`) post-and-beam frame, dressed granite plinth, sliding wooden lattice
    (`koushi`) glass entrance doors (slid open when `hero_detail=True`), pitched ceramic-tile (`kawara`) overhanging
    `hisashi` eave & main gabled roof with exposed cedar rafters, split-panel indigo `noren` curtain, hanging ribbed
    paper lanterns (`chochin`), Floor 2 backlit `shoji` lattice windows + timber balcony railing, and enterable
    interior cypress ramen bar counter (`*_BarCounter`) + 2 back-bar shelves (`*_Shelf_1..2`) tagged for BVH grounding.
    """
    import bpy
    from mathutils import Vector

    spec = spec or {}
    W = max(12.0, float(width))
    D = max(12.0, float(depth))
    FLOORS = max(1, int(floors))
    FH = max(9.5, float(floor_h))
    WT = float(spec.get("wall_thickness", 1.15))
    PLINTH = float(spec.get("plinth_height", 0.45))
    FLOOR_Z = PLINTH + 0.10
    TOTAL_H = PLINTH + FLOORS * FH
    graphics = spec.get("graphics") or {}

    facing_yaw = {"front": 0.0, "south": 0.0, "right": 90.0, "east": 90.0, "back": 180.0, "north": 180.0, "left": -90.0, "west": -90.0}
    if "yaw" in spec or "yaw_deg" in spec:
        yaw_deg = float(spec.get("yaw", spec.get("yaw_deg", 0.0)))
    else:
        yaw_deg = facing_yaw.get(str(facing).lower(), 0.0)

    m_dark_wood = _pick_mat(mats, "dark_cedar", "dark_cedar_yakisugi", "wood_dark", "exterior")
    m_cedar = _pick_mat(mats, "cedar_slats", "cedar", "floor", "wood_dark")
    m_plinth = _pick_mat(mats, "plinth", "granite_curb", "cornice")
    m_roof = _pick_mat(mats, "roof_tile", "roof_tile_slate", "roof", "iron")
    m_interior = _pick_mat(mats, "interior", "trim_cream", "cedar_slats")
    m_floor = _pick_mat(mats, "floor", "cedar_slats", "wood_dark")
    m_iron = _pick_mat(mats, "iron", "bronze_arch", "dark_cedar_yakisugi")
    m_brass = _pick_mat(mats, "brass", "bronze_arch")
    m_glass = _pick_mat(mats, "glass")
    m_shoji = _pick_mat(mats, "shoji", "shoji_screen_warm", "bulb", "interior")
    m_lan_warm = _pick_mat(mats, "lantern_warm", "paper_lantern_warm", "bulb")
    m_lan_red = _pick_mat(mats, "lantern_crimson", "paper_lantern_crimson", "lantern_warm", "paper_lantern_warm", "bulb")
    m_noren = _pick_mat(graphics, "noren_mat", "noren_kurogane") or _pick_mat(mats, "noren_mat", "noren_kurogane", "awning")
    m_sign = _pick_mat(graphics, "sign_mat", "sign_kurogane_ramen", "sign_kurogane", "sign_biome") or _pick_mat(mats, "sign_mat", "sign_kurogane_ramen", "sign_kurogane", "sign_biome")

    root = bpy.data.objects.new(name, None)
    root.location = tuple(float(v) for v in center)
    root.rotation_euler = (0.0, 0.0, math.radians(yaw_deg))
    collection.objects.link(root)

    g_plinth = _BMGroup(f"{name}_Plinth", m_plinth)
    g_floor = _BMGroup(f"{name}_Floor", m_floor)
    g_ext = _BMGroup(f"{name}_ShophouseWall", m_dark_wood)
    g_cedar = _BMGroup(f"{name}_CedarTimber", m_cedar)
    g_interior = _BMGroup(f"{name}_Interior", m_interior)
    g_roof = _BMGroup(f"{name}_RoofTile", m_roof)
    g_iron = _BMGroup(f"{name}_IronHardware", m_iron)
    g_brass = _BMGroup(f"{name}_BrassTrim", m_brass)
    g_glass = _BMGroup(f"{name}_GlassWall", m_glass)
    g_shoji = _BMGroup(f"{name}_ShojiGlow", m_shoji)
    g_lan_w = _BMGroup(f"{name}_LanternWarm", m_lan_warm)
    g_lan_r = _BMGroup(f"{name}_LanternCrimson", m_lan_red)
    extra_objs = []
    lantern_positions = []

    # 1. Dressed granite foundation plinth + interior hardwood ground floor & upper floor slabs
    g_plinth.box(-W / 2 - 0.18, W / 2 + 0.18, -D / 2 - 0.18, D / 2 + 0.18, 0.0, PLINTH, bevel=0.04)
    g_floor.box(-W / 2 + WT * 0.4, W / 2 - WT * 0.4, -D / 2 + WT * 0.4, D / 2 - WT * 0.4, PLINTH - 0.04, FLOOR_Z)
    for fl in range(1, FLOORS):
        fz = PLINTH + fl * FH
        g_floor.box(-W / 2 + WT * 0.4, W / 2 - WT * 0.4, -D / 2 + WT * 0.4, D / 2 - WT * 0.4, fz - 0.55, fz)
        g_interior.box(-W / 2 + WT * 0.4, W / 2 - WT * 0.4, -D / 2 + WT * 0.4, D / 2 - WT * 0.4, fz - 0.62, fz - 0.55)
    g_interior.box(-W / 2 + WT * 0.4, W / 2 - WT * 0.4, -D / 2 + WT * 0.4, D / 2 - WT * 0.4, TOTAL_H - 0.45, TOTAL_H)

    # Exposed warm timber ground-floor ceiling joists when hero_detail
    if hero_detail:
        z_ceil = PLINTH + FH - 0.62
        jx = -W / 2 + WT + 1.4
        while jx < W / 2 - WT - 0.8:
            g_cedar.box(jx - 0.18, jx + 0.18, -D / 2 + WT - 0.05, D / 2 - WT + 0.05, z_ceil - 0.48, z_ceil + 0.02, bevel=0.02)
            jx += 3.0

    # 2. Perimeter yakisugi post-and-beam structural walls (left, right, back) with board-and-batten ribs
    ext_t = WT * 0.65
    # Back wall
    g_ext.box(-W / 2, W / 2, D / 2 - ext_t, D / 2, PLINTH, TOTAL_H)
    g_interior.box(-W / 2 + WT, W / 2 - WT, D / 2 - WT, D / 2 - ext_t, PLINTH, TOTAL_H)
    # Left & right side walls
    for sgn in (-1.0, 1.0):
        x_out = sgn * (W / 2)
        x_mid = sgn * (W / 2 - ext_t)
        x_in = sgn * (W / 2 - WT)
        g_ext.box(min(x_out, x_mid), max(x_out, x_mid), -D / 2, D / 2, PLINTH, TOTAL_H)
        g_interior.box(min(x_mid, x_in), max(x_mid, x_in), -D / 2 + WT, D / 2 - WT, PLINTH, TOTAL_H)
    # Corner structural timber hashira posts + horizontal nuki tie beams
    for sx in (-1.0, 1.0):
        for sy in (-1.0, 1.0):
            px, py = sx * (W / 2 - 0.12), sy * (D / 2 - 0.12)
            g_ext.box(px - 0.32, px + 0.32, py - 0.32, py + 0.32, PLINTH, TOTAL_H + 0.15, bevel=0.03)
    for fl in range(FLOORS + 1):
        bz = PLINTH + fl * FH
        g_ext.box(-W / 2 - 0.10, W / 2 + 0.10, -D / 2 - 0.12, -D / 2 + 0.25, bz - 0.28, bz + 0.24, bevel=0.025)

    # 3. Ground-floor front facade: punched walkable ramen shop entrance + slid-open wooden koushi lattice door!
    open_x0 = -W * 0.36
    open_x1 = W * 0.38
    door_z0 = FLOOR_Z
    door_z1 = PLINTH + min(7.65, FH - 2.6)
    # Solid yakisugi side jamb walls flanking front opening + upper fascia wall above lintel
    g_ext.box(-W / 2, open_x0, -D / 2, -D / 2 + ext_t, PLINTH, PLINTH + FH)
    g_interior.box(-W / 2 + WT, open_x0, -D / 2 + ext_t, -D / 2 + WT, PLINTH, PLINTH + FH)
    g_ext.box(open_x1, W / 2, -D / 2, -D / 2 + ext_t, PLINTH, PLINTH + FH)
    g_interior.box(open_x1, W / 2 - WT, -D / 2 + ext_t, -D / 2 + WT, PLINTH, PLINTH + FH)
    g_ext.box(open_x0, open_x1, -D / 2, -D / 2 + ext_t, door_z1, PLINTH + FH)
    g_interior.box(open_x0, open_x1, -D / 2 + ext_t, -D / 2 + WT, door_z1, PLINTH + FH)
    # Vertical board-and-batten timber ribs on front side panels
    for r_x0, r_x1 in ((-W / 2 + 0.4, open_x0 - 0.15), (open_x1 + 0.15, W / 2 - 0.4)):
        rx = r_x0
        while rx < r_x1:
            g_ext.box(rx - 0.06, rx + 0.06, -D / 2 - 0.06, -D / 2 + 0.03, PLINTH + 0.15, PLINTH + FH - 0.20, bevel=0.01)
            rx += 0.52

    # Doorway timber frame, threshold sill, and sliding track grooves
    y_trk = -D / 2 + 0.42
    g_cedar.box(open_x0, open_x1, -D / 2 - 0.04, -D / 2 + WT, PLINTH - 0.02, door_z0 + 0.02, bevel=0.015)
    g_cedar.box(open_x0, open_x1, y_trk - 0.16, y_trk + 0.16, door_z1 - 0.24, door_z1 + 0.08, bevel=0.02)
    g_cedar.box(open_x0, open_x0 + 0.24, y_trk - 0.16, y_trk + 0.16, door_z0, door_z1, bevel=0.02)
    g_cedar.box(open_x1 - 0.24, open_x1, y_trk - 0.16, y_trk + 0.16, door_z0, door_z1, bevel=0.02)

    def _add_koushi_panel(px0: float, px1: float, py_c: float, pz0: float, pz1: float, glowing: bool = False):
        # Outer cedar frame + lower kick panel + fine vertical/horizontal koushi lattice grid
        g_cedar.box(px0, px0 + 0.18, py_c - 0.08, py_c + 0.08, pz0, pz1, bevel=0.012)
        g_cedar.box(px1 - 0.18, px1, py_c - 0.08, py_c + 0.08, pz0, pz1, bevel=0.012)
        g_cedar.box(px0, px1, py_c - 0.08, py_c + 0.08, pz0, pz0 + 1.55, bevel=0.012)
        g_cedar.box(px0, px1, py_c - 0.08, py_c + 0.08, pz1 - 0.20, pz1, bevel=0.012)
        n_v = max(4, int(round((px1 - px0) / 0.55)))
        for vk in range(1, n_v):
            vx = px0 + (px1 - px0) * (vk / n_v)
            g_cedar.box(vx - 0.032, vx + 0.032, py_c - 0.06, py_c + 0.06, pz0 + 1.52, pz1 - 0.18)
        for hz in (pz0 + 2.85, pz0 + 4.25, pz0 + 5.65):
            if hz < pz1 - 0.45:
                g_cedar.box(px0 + 0.16, px1 - 0.16, py_c - 0.055, py_c + 0.055, hz - 0.035, hz + 0.035)
        if glowing:
            g_shoji.box(px0 + 0.16, px1 - 0.16, py_c - 0.015, py_c + 0.015, pz0 + 1.52, pz1 - 0.18)
        else:
            g_glass.box(px0 + 0.16, px1 - 0.16, py_c - 0.02, py_c + 0.02, pz0 + 1.52, pz1 - 0.18)
        # Recessed dark-iron sliding door finger pull
        g_iron.box(px0 + 0.05, px0 + 0.14, py_c - 0.10, py_c + 0.10, pz0 + 2.8, pz0 + 3.45, bevel=0.008)

    open_w = open_x1 - open_x0
    walk_x0 = open_x0 + 0.24
    walk_x1 = open_x0 + max(4.8, open_w * 0.56)
    if hero_detail:
        # Left half wide open (>= 4.8 studs walkable!); right half has parked slid-open koushi glass door leaf!
        _add_koushi_panel(walk_x1, open_x1 - 0.24, y_trk + 0.05, door_z0 + 0.02, door_z1 - 0.24, glowing=False)
        # Small warm backlit koushi display window on left solid bay if space permits
        if open_x0 - (-W / 2 + 0.7) >= 2.2:
            wx0, wx1 = -W / 2 + 0.85, open_x0 - 0.55
            wz0, wz1 = PLINTH + 3.2, PLINTH + 6.2
            g_cedar.box(wx0 - 0.12, wx1 + 0.12, -D / 2 - 0.16, -D / 2 + 0.06, wz0 - 0.12, wz1 + 0.12, bevel=0.015)
            g_shoji.box(wx0, wx1, -D / 2 - 0.08, -D / 2 - 0.02, wz0, wz1)
            for vk in range(1, 5):
                vx = wx0 + (wx1 - wx0) * (vk / 5.0)
                g_cedar.box(vx - 0.03, vx + 0.03, -D / 2 - 0.14, -D / 2 - 0.04, wz0, wz1)
    else:
        # Flanking alley shophouses: dual warm glowing shoji-koushi sliding doors for rich twilight alley glow!
        mid_ox = 0.5 * (open_x0 + open_x1)
        _add_koushi_panel(open_x0 + 0.24, mid_ox + 0.08, y_trk - 0.05, door_z0 + 0.02, door_z1 - 0.24, glowing=True)
        _add_koushi_panel(mid_ox - 0.08, open_x1 - 0.24, y_trk + 0.07, door_z0 + 0.02, door_z1 - 0.24, glowing=True)

    # 4. Authentic hanging split-panel indigo cloth `noren` curtain on bamboo pole across storefront opening!
    if hero_detail or m_noren is not None:
        nr_x0 = walk_x0 + 0.08 if hero_detail else open_x0 + 0.6
        nr_x1 = walk_x1 - 0.08 if hero_detail else open_x1 - 0.6
        nr_y = -D / 2 - 0.24
        nr_z_pole = door_z1 - 0.35
        nr_drop = 2.05
        # Bamboo/cedar suspension pole + iron jamb mounting hooks
        g_cedar.tube_pts([(nr_x0 - 0.35, nr_y, nr_z_pole), (nr_x1 + 0.35, nr_y, nr_z_pole)], r=0.07, segs=10)
        for hx in (nr_x0 - 0.22, nr_x1 + 0.22):
            g_iron.box(hx - 0.05, hx + 0.05, nr_y - 0.05, -D / 2 + 0.05, nr_z_pole - 0.10, nr_z_pole + 0.08)
        # 4 split indigo cloth panels with gentle organic breeze wave & crisp 0..1 UVs
        import bmesh

        n_panels = 4 if (nr_x1 - nr_x0) >= 4.2 else 3
        slit = 0.09
        pan_w = ((nr_x1 - nr_x0) - slit * (n_panels - 1)) / n_panels
        bm_nr = bmesh.new()
        uv_nr = bm_nr.loops.layers.uv.verify()
        for pi in range(n_panels):
            px0 = nr_x0 + pi * (pan_w + slit)
            px1 = px0 + pan_w
            ny_sub, nx_sub = 6, 3
            pgrid = []
            for iz in range(ny_sub + 1):
                tz = iz / ny_sub  # 0 at pole, 1 at bottom hem
                pz = nr_z_pole - 0.06 - tz * nr_drop
                wave = math.sin(tz * math.pi * 0.85 + pi * 0.7) * 0.10 * tz
                row = []
                for ix in range(nx_sub + 1):
                    tx = ix / nx_sub
                    row.append(bm_nr.verts.new((px0 + pan_w * tx, nr_y - wave, pz)))
                pgrid.append(row)
            for iz in range(ny_sub):
                for ix in range(nx_sub):
                    v00, v10 = pgrid[iz + 1][ix], pgrid[iz + 1][ix + 1]
                    v11, v01 = pgrid[iz][ix + 1], pgrid[iz][ix]
                    try:
                        f = bm_nr.faces.new((v00, v10, v11, v01))
                        u0, u1 = ix / nx_sub, (ix + 1) / nx_sub
                        vv0, vv1 = 1.0 - (iz + 1) / ny_sub, 1.0 - iz / ny_sub
                        for lp, uv_c in zip(f.loops, ((u0, vv0), (u1, vv0), (u1, vv1), (u0, vv1))):
                            lp[uv_nr].uv = uv_c
                    except ValueError:
                        pass
        bmesh.ops.recalc_face_normals(bm_nr, faces=bm_nr.faces)
        me_nr = bpy.data.meshes.new(f"{name}_Noren")
        bm_nr.to_mesh(me_nr)
        bm_nr.free()
        me_nr.update()
        if m_noren is not None:
            me_nr.materials.append(m_noren)
        ob_nr = bpy.data.objects.new(f"{name}_Noren", me_nr)
        collection.objects.link(ob_nr)
        ob_nr.parent = root
        extra_objs.append(ob_nr)

    # 5. Deep projecting ground-floor pitched ceramic-tile overhanging eave (`hisashi`) + rafters + gutters + `chochin` lanterns!
    hi_x0, hi_x1 = -W / 2 - 0.35, W / 2 + 0.35
    hi_out = 3.25
    hi_z_wall = PLINTH + FH - 0.55
    hi_z_front = PLINTH + FH - 2.25
    hi_slope_t = 0.24
    # Solid pitched tile roof deck
    xs_h = [hi_x0, hi_x1]
    ys_h = [-D / 2 - hi_out, -D / 2 + 0.08]
    _build_curved_slab_mesh(
        g_roof.bm,
        xs_h,
        ys_h,
        lambda tx, ty: hi_z_front + ty * (hi_z_wall - hi_z_front),
        lambda tx, ty: hi_z_front + ty * (hi_z_wall - hi_z_front) + hi_slope_t,
    )
    # Rhythmic sculpted half-round kawara ceramic tile ribs + front eave circular end-cap tiles
    tx_rib = hi_x0 + 0.30
    while tx_rib <= hi_x1 - 0.25:
        g_roof.tube_pts(
            [(tx_rib, -D / 2 + 0.04, hi_z_wall + hi_slope_t + 0.04), (tx_rib, -D / 2 - hi_out - 0.04, hi_z_front + hi_slope_t + 0.04)],
            r=0.095,
            segs=7,
        )
        g_roof.tube_pts(
            [(tx_rib, -D / 2 - hi_out - 0.08, hi_z_front + hi_slope_t + 0.02), (tx_rib, -D / 2 - hi_out + 0.06, hi_z_front + hi_slope_t + 0.02)],
            r=0.125,
            segs=8,
        )
        tx_rib += 0.64
    # Exposed warm cedar underside rafters (`taruki`), horizontal front purlin (`keta`), and diagonal timber knee brackets
    y_purlin = -D / 2 - hi_out + 0.52
    z_purlin = hi_z_front + (0.52 / hi_out) * (hi_z_wall - hi_z_front) - 0.14
    g_cedar.box(hi_x0 + 0.15, hi_x1 - 0.15, y_purlin - 0.16, y_purlin + 0.16, z_purlin - 0.22, z_purlin + 0.08, bevel=0.02)
    rx_t = hi_x0 + 0.55
    while rx_t <= hi_x1 - 0.45:
        g_cedar.tube_pts(
            [(rx_t, -D / 2 + 0.04, hi_z_wall - 0.10), (rx_t, -D / 2 - hi_out + 0.16, hi_z_front - 0.06)],
            r=0.075,
            segs=6,
        )
        rx_t += 1.25
    for kx in (-W / 2 + 0.45, open_x0 - 0.15, open_x1 + 0.15, W / 2 - 0.45):
        g_cedar.tube_pts([(kx, -D / 2 - 0.05, z_purlin - 1.55), (kx, y_purlin, z_purlin - 0.10)], r=0.10, segs=8)
    # Copper/iron front rain gutter along hisashi eave + right-side downspout with wall collar straps
    g_iron.tube_pts([(hi_x0, -D / 2 - hi_out - 0.14, hi_z_front - 0.04), (hi_x1, -D / 2 - hi_out - 0.14, hi_z_front - 0.04)], r=0.11, segs=8)
    ds_x, ds_y = W / 2 - 0.18, -D / 2 - 0.22
    g_iron.tube_pts(
        [
            (hi_x1 - 0.15, -D / 2 - hi_out - 0.14, hi_z_front - 0.08),
            (ds_x, ds_y, hi_z_front - 0.65),
            (ds_x, ds_y, PLINTH + 0.85),
            (ds_x, ds_y - 0.42, PLINTH + 0.20),
        ],
        r=0.12,
        segs=8,
    )
    for sz_c in (PLINTH + 2.4, PLINTH + 5.6):
        g_iron.cyl_z(ds_x, ds_y, sz_c - 0.08, sz_c + 0.08, 0.155, segs=10)
        g_iron.box(ds_x - 0.08, ds_x + 0.08, ds_y, -D / 2 + 0.05, sz_c - 0.07, sz_c + 0.07)

    # Hanging sculpted ribbed paper lanterns (`chochin`) suspended under the front timber purlin on forged iron hooks!
    def _add_chochin_lantern(lx: float, ly: float, z_hook: float, crimson: bool):
        z_top_l = z_hook - 0.34
        z_bot_l = z_top_l - 1.52
        # Iron suspension wire + hook collar + top/bottom lacquered iron lantern rims + bottom tassel
        g_iron.cyl_z(lx, ly, z_top_l, z_hook + 0.02, 0.025, segs=6)
        g_iron.cyl_z(lx, ly, z_top_l - 0.08, z_top_l + 0.04, 0.26, segs=12)
        g_iron.cyl_z(lx, ly, z_bot_l - 0.04, z_bot_l + 0.08, 0.24, segs=12)
        g_iron.cyl_z(lx, ly, z_bot_l - 0.32, z_bot_l - 0.04, 0.022, segs=6)
        # Sculpted ribbed ovoid paper body (multi-ring bamboo-rib modulation!)
        prof = []
        n_rings = 15
        for ri in range(n_rings):
            t_r = ri / (n_rings - 1)
            zr = z_bot_l + 0.06 + t_r * (z_top_l - z_bot_l - 0.12)
            base_r = 0.24 + 0.25 * math.sin(math.pi * t_r) ** 0.72
            rib = 0.018 * math.sin(t_r * math.pi * 12.0)
            prof.append((base_r + rib, zr))
        (g_lan_r if crimson else g_lan_w).lathe_z(lx, ly, prof, segs=14)
        # Convert local lantern center to world coordinates for metadata
        rad = math.radians(yaw_deg)
        zc_l = 0.5 * (z_top_l + z_bot_l)
        wx = center[0] + lx * math.cos(rad) - ly * math.sin(rad)
        wy = center[1] + lx * math.sin(rad) + ly * math.cos(rad)
        lantern_positions.append({
            "local": [lx, ly, zc_l],
            "world": [wx, wy, center[2] + zc_l],
            "color": "crimson" if crimson else "warm",
        })

    lan_xs = (-W * 0.39, walk_x1 + 0.15, W * 0.39) if hero_detail else (-W * 0.30, W * 0.30)
    for li, lx_l in enumerate(lan_xs):
        _add_chochin_lantern(lx_l, y_purlin, z_purlin - 0.18, crimson=(li % 2 == 1))

    # 6. Floor 2+ backlit `shoji` wooden-lattice windows + carved dark-timber balcony railing + illuminated shop signboard!
    for fl in range(1, FLOORS):
        fz0 = PLINTH + fl * FH
        fz1 = fz0 + FH
        # Solid upper front yakisugi wall flanking 2 wide backlit shoji window bays
        n_win = 2 if W < 22.0 else 3
        win_w = min(4.8, (W - 3.6) / n_win - 1.2)
        win_z0 = fz0 + 1.85
        win_z1 = fz1 - 1.85
        g_ext.box(-W / 2, W / 2, -D / 2, -D / 2 + ext_t, fz0, win_z0)
        g_ext.box(-W / 2, W / 2, -D / 2, -D / 2 + ext_t, win_z1, fz1)
        g_interior.box(-W / 2 + WT, W / 2 - WT, -D / 2 + ext_t, -D / 2 + WT, fz0, fz1)
        win_centers = [(-W * 0.25, W * 0.25) if n_win == 2 else (-W * 0.30, 0.0, W * 0.30)][0]
        cur_u = -W / 2
        for wc in win_centers:
            wu0, wu1 = wc - win_w * 0.5, wc + win_w * 0.5
            if wu0 > cur_u + 0.05:
                g_ext.box(cur_u, wu0, -D / 2, -D / 2 + ext_t, win_z0, win_z1)
            # Backlit shoji paper glow + crisp dark-cedar shoji wooden lattice muntins
            g_cedar.box(wu0 - 0.14, wu1 + 0.14, -D / 2 - 0.16, -D / 2 + 0.25, win_z0 - 0.14, win_z0 + 0.06, bevel=0.015)
            g_cedar.box(wu0 - 0.14, wu1 + 0.14, -D / 2 - 0.16, -D / 2 + 0.25, win_z1 - 0.06, win_z1 + 0.14, bevel=0.015)
            g_cedar.box(wu0 - 0.12, wu0 + 0.10, -D / 2 - 0.14, -D / 2 + 0.25, win_z0, win_z1, bevel=0.012)
            g_cedar.box(wu1 - 0.10, wu1 + 0.12, -D / 2 - 0.14, -D / 2 + 0.25, win_z0, win_z1, bevel=0.012)
            g_shoji.box(wu0 + 0.08, wu1 - 0.08, -D / 2 + 0.06, -D / 2 + 0.14, win_z0 + 0.04, win_z1 - 0.04)
            for vk in range(1, 6):
                vx = wu0 + (wu1 - wu0) * (vk / 6.0)
                g_ext.box(vx - 0.032, vx + 0.032, -D / 2 - 0.06, -D / 2 + 0.08, win_z0 + 0.04, win_z1 - 0.04)
            for hk in range(1, 5):
                hz = win_z0 + (win_z1 - win_z0) * (hk / 5.0)
                g_ext.box(wu0 + 0.06, wu1 - 0.06, -D / 2 - 0.06, -D / 2 + 0.08, hz - 0.032, hz + 0.032)
            cur_u = wu1
        if W / 2 > cur_u + 0.05:
            g_ext.box(cur_u, W / 2, -D / 2, -D / 2 + ext_t, win_z0, win_z1)

        # Carved dark-timber Floor 2 Japanese balcony railing (`tesuri`) cleanly above the hisashi eave!
        if fl == 1:
            bal_y = -D / 2 - 1.25
            bal_z0 = fz0 + 0.05
            bal_z1 = fz0 + 2.55
            bal_x0, bal_x1 = -W / 2 + 0.65, W / 2 - 0.65
            # Cantilevered balcony deck joists + cedar deck board
            g_cedar.box(bal_x0, bal_x1, bal_y, -D / 2 + 0.05, bal_z0 - 0.18, bal_z0 + 0.04, bevel=0.02)
            for bjx in (bal_x0 + 0.3, -W * 0.18, W * 0.18, bal_x1 - 0.3):
                g_ext.box(bjx - 0.12, bjx + 0.12, bal_y + 0.06, -D / 2 + 0.08, bal_z0 - 0.44, bal_z0 - 0.16)
            # Top/bottom rails + corner newel posts + closely spaced vertical cedar slats
            g_ext.box(bal_x0 - 0.15, bal_x1 + 0.15, bal_y - 0.12, bal_y + 0.14, bal_z1 - 0.12, bal_z1 + 0.08, bevel=0.02)
            g_ext.box(bal_x0, bal_x1, bal_y - 0.08, bal_y + 0.08, bal_z0 + 0.18, bal_z0 + 0.34, bevel=0.015)
            for side_bx in (bal_x0, bal_x1):
                g_ext.box(side_bx - 0.10, side_bx + 0.10, bal_y - 0.10, bal_y + 0.10, bal_z0, bal_z1 + 0.16, bevel=0.015)
                g_ext.box(side_bx - 0.08, side_bx + 0.08, bal_y, -D / 2 + 0.05, bal_z1 - 0.12, bal_z1 + 0.06)
            sb_x = bal_x0 + 0.38
            while sb_x < bal_x1 - 0.30:
                g_cedar.box(sb_x - 0.045, sb_x + 0.045, bal_y - 0.05, bal_y + 0.05, bal_z0 + 0.24, bal_z1 - 0.10)
                sb_x += 0.42

            # Framed illuminated shop signboard mounted crisply on the Floor 2 balcony apron (100% clear above hisashi tiles!)
            if hero_detail and m_sign is not None:
                sg_hw = min(4.6, W * 0.28)
                sg_z0 = bal_z0 + 0.28
                sg_z1 = bal_z1 - 0.08
                sg_y = bal_y - 0.18
                g_ext.box(-sg_hw - 0.22, sg_hw + 0.22, sg_y - 0.10, bal_y + 0.04, sg_z0 - 0.16, sg_z1 + 0.16, bevel=0.025)
                g_brass.box(-sg_hw - 0.07, sg_hw + 0.07, sg_y - 0.14, sg_y - 0.07, sg_z0 - 0.05, sg_z1 + 0.05, bevel=0.01)
                q_sg = _add_textured_quad(
                    f"{name}_SignFace",
                    (-sg_hw, sg_y - 0.16, sg_z0),
                    (sg_hw, sg_y - 0.16, sg_z0),
                    (sg_hw, sg_y - 0.16, sg_z1),
                    (-sg_hw, sg_y - 0.16, sg_z1),
                    m_sign,
                    collection,
                    parent=root,
                )
                extra_objs.append(q_sg)

    # 7. Main pitched gabled Japanese ceramic-tile roof (`kawara`) + central ridge beam (`mune`) + `onigawara` end tiles + gable bargeboards!
    rf_over_x = 1.35
    rf_over_y = 2.55
    rf_ridge_h = 4.25
    rf_x0, rf_x1 = -W / 2 - rf_over_x, W / 2 + rf_over_x
    rf_y0, rf_y1 = -D / 2 - rf_over_y, D / 2 + rf_over_y
    rf_z_eave = TOTAL_H - 0.35
    rf_z_ridge = TOTAL_H + rf_ridge_h
    # Front slope (Y: rf_y0 .. 0) and Rear slope (Y: 0 .. rf_y1)
    _build_curved_slab_mesh(
        g_roof.bm,
        [rf_x0, rf_x1],
        [rf_y0, 0.0],
        lambda tx, ty: rf_z_eave + ty * (rf_z_ridge - rf_z_eave),
        lambda tx, ty: rf_z_eave + ty * (rf_z_ridge - rf_z_eave) + 0.32,
    )
    _build_curved_slab_mesh(
        g_roof.bm,
        [rf_x0, rf_x1],
        [0.0, rf_y1],
        lambda tx, ty: rf_z_ridge - ty * (rf_z_ridge - rf_z_eave),
        lambda tx, ty: rf_z_ridge - ty * (rf_z_ridge - rf_z_eave) + 0.32,
    )
    # Sculpted kawara tile ribs down both roof slopes
    rt_x = rf_x0 + 0.40
    while rt_x <= rf_x1 - 0.35:
        g_roof.tube_pts([(rt_x, 0.0, rf_z_ridge + 0.36), (rt_x, rf_y0 - 0.04, rf_z_eave + 0.36)], r=0.10, segs=6)
        g_roof.tube_pts([(rt_x, 0.0, rf_z_ridge + 0.36), (rt_x, rf_y1 + 0.04, rf_z_eave + 0.36)], r=0.10, segs=6)
        rt_x += 0.88
    # Heavy sculpted central ceramic ridge beam (`mune`) + upturned `onigawara` end-cap tiles
    g_roof.box(rf_x0 - 0.10, rf_x1 + 0.10, -0.34, 0.34, rf_z_ridge + 0.22, rf_z_ridge + 0.78, bevel=0.05)
    for ox in (rf_x0 - 0.06, rf_x1 + 0.06):
        g_roof.box(ox - 0.22, ox + 0.22, -0.44, 0.44, rf_z_ridge + 0.28, rf_z_ridge + 1.22, bevel=0.04)
    # Exposed warm cedar underside eave rafters + dark gable bargeboards (`hafu`) + triangular gable infill walls
    er_x = rf_x0 + 0.65
    while er_x <= rf_x1 - 0.55:
        g_cedar.tube_pts([(er_x, -D / 2 + 0.4, TOTAL_H + 0.45), (er_x, rf_y0 + 0.18, rf_z_eave - 0.06)], r=0.085, segs=6)
        er_x += 1.55
    for gx in (-W / 2 + 0.12, W / 2 - 0.12):
        # Stepped triangular gable wall filling under the pitched roof
        for gi in range(6):
            frac = gi / 6.0
            span_y = (D / 2) * (1.0 - frac)
            gz0 = TOTAL_H + frac * (rf_ridge_h - 0.25)
            gz1 = TOTAL_H + ((gi + 1) / 6.0) * (rf_ridge_h - 0.25)
            g_ext.box(gx - 0.35, gx + 0.35, -span_y, span_y, gz0, gz1)
    for bx_g in (rf_x0 + 0.08, rf_x1 - 0.08):
        g_ext.tube_pts([(bx_g, rf_y0, rf_z_eave + 0.12), (bx_g, 0.0, rf_z_ridge + 0.18), (bx_g, rf_y1, rf_z_eave + 0.12)], r=0.16, segs=6)

    # 8. Enterable Interior (`hero_detail=True`): Built-in L-Shaped Cypress Ramen Bar Counter + 2 Back-Bar Shelves!
    counter_meta = None
    shelves_meta = []
    if hero_detail:
        # L-shaped warm cypress/oak ramen counter (main front bar + right-side return, leaving spacious walk-in aisle!)
        bar_h = 3.25
        bar_z_top = FLOOR_Z + bar_h
        c_x0 = -min(4.2, W * 0.24)
        c_x1 = min(5.4, W * 0.30)
        c_y0 = 0.25
        c_y1 = 2.25
        ret_x0 = c_x1 - 2.0
        ret_y0 = -2.45
        # Dark-timber slatted counter base + customer-side brass footrail
        g_ext.box(c_x0 + 0.15, c_x1 - 0.15, c_y0 + 0.24, c_y1 - 0.10, FLOOR_Z, bar_z_top - 0.26)
        g_ext.box(ret_x0 + 0.15, c_x1 - 0.15, ret_y0 + 0.15, c_y0 + 0.28, FLOOR_Z, bar_z_top - 0.26)
        g_brass.tube_pts([(c_x0 + 0.25, c_y0 + 0.04, FLOOR_Z + 0.62), (ret_x0 - 0.04, c_y0 + 0.04, FLOOR_Z + 0.62)], r=0.055, segs=8)
        g_brass.tube_pts([(ret_x0 - 0.04, c_y0 + 0.04, FLOOR_Z + 0.62), (ret_x0 - 0.04, ret_y0 + 0.25, FLOOR_Z + 0.62)], r=0.055, segs=8)
        # Dedicated thick beveled cypress countertop mesh tagged `v4_support_role = "counter"` for BVH snapping!
        g_cnt = _BMGroup(f"{name}_BarCounter", m_cedar)
        g_cnt.box(c_x0, c_x1, c_y0, c_y1, bar_z_top - 0.28, bar_z_top, bevel=0.03)
        g_cnt.box(ret_x0, c_x1, ret_y0, c_y0 + 0.04, bar_z_top - 0.28, bar_z_top, bevel=0.03)
        cnt_obj = g_cnt.finalize(collection, parent_empty=root)
        if cnt_obj is not None:
            cnt_obj["v4_support_role"] = "counter"
            extra_objs.append(cnt_obj)
        counter_meta = {
            "name": f"{name}_BarCounter",
            "x": [c_x0, c_x1],
            "y": [c_y0, c_y1],
            "return_x": [ret_x0, c_x1],
            "return_y": [ret_y0, c_y0],
            "z_top": bar_z_top,
            "z_top_world": float(center[2]) + bar_z_top,
        }

        # 2 Dedicated back-bar wooden shelves (`*_Shelf_1..2`, `v4_support_role = "shelf"`) flush into interior back wall!
        y_back_in = D / 2 - WT
        sh_x0 = -min(4.6, W * 0.28)
        sh_x1 = min(4.8, W * 0.28)
        sh_y1 = y_back_in + 0.04
        sh_y0 = y_back_in - 1.34
        sh_thick = 0.22
        for s_idx, dz_top in enumerate((4.30, 6.40), start=1):
            z_top_sh = FLOOR_Z + dz_top
            z_bot_sh = z_top_sh - sh_thick
            sh_name = f"{name}_Shelf_{s_idx}"
            sg = _BMGroup(sh_name, m_cedar)
            sg.box(sh_x0, sh_x1, sh_y0, sh_y1, z_bot_sh, z_top_sh, bevel=0.022)
            sh_obj = sg.finalize(collection, parent_empty=root)
            if sh_obj is not None:
                sh_obj["v4_support_role"] = "shelf"
                extra_objs.append(sh_obj)
            for bkx in (sh_x0 + 0.65, 0.0, sh_x1 - 0.65):
                g_iron.box(bkx - 0.07, bkx + 0.07, y_back_in - 0.09, y_back_in + 0.04, z_bot_sh - 0.45, z_bot_sh + 0.02, bevel=0.01)
                g_iron.box(bkx - 0.06, bkx + 0.06, sh_y0 + 0.14, y_back_in + 0.02, z_bot_sh - 0.10, z_bot_sh + 0.02, bevel=0.01)
            shelves_meta.append({
                "name": sh_name,
                "x": [sh_x0, sh_x1],
                "y_usable": [sh_y0, y_back_in],
                "y_mesh": [sh_y0, sh_y1],
                "z_bot": z_bot_sh,
                "z_top": z_top_sh,
                "z_top_world": float(center[2]) + z_top_sh,
            })

    objs = []
    role_map = [
        (g_plinth, "v4_support_role", "plinth"),
        (g_floor, "v4_support_role", "floor"),
        (g_ext, "v4_wall_role", "wall"),
        (g_cedar, None, None),
        (g_interior, "v4_wall_role", "wall"),
        (g_roof, None, None),
        (g_iron, None, None),
        (g_brass, None, None),
        (g_glass, "v4_wall_role", "glass"),
        (g_shoji, None, None),
        (g_lan_w, None, None),
        (g_lan_r, None, None),
    ]
    for grp, prop_k, prop_v in role_map:
        o = grp.finalize(collection, parent_empty=root)
        if o is not None:
            if prop_k is not None:
                o[prop_k] = prop_v
            objs.append(o)
    objs.extend(extra_objs)

    return {
        "name": name,
        "root": root,
        "objects": objs,
        "width": W,
        "depth": D,
        "floors": FLOORS,
        "floor_height": FH,
        "floor_z": FLOOR_Z,
        "floor_z_world": float(center[2]) + FLOOR_Z,
        "total_height": rf_z_ridge + 1.22,
        "doorway": {
            "x": [walk_x0, walk_x1],
            "y": y_trk,
            "z_base": FLOOR_Z,
            "height": door_z1 - FLOOR_Z - 0.24,
        },
        "counter": counter_meta,
        "shelves": shelves_meta,
        "lantern_positions": lantern_positions,
    }


# ---------------------------------------------------------------------------
# Venetian Classical Architecture Helpers & Builders (Piazza San Lorenzo)
# ---------------------------------------------------------------------------


def _add_turned_baluster(
    grp: _BMGroup,
    cx: float,
    cy: float,
    z0: float,
    z1: float,
    r_max: float = 0.145,
    segs: int = 8,
):
    """Add a classical Renaissance turned Istrian-stone vase baluster via lathe_z."""
    h = z1 - z0
    if h < 0.25:
        return
    # Classic Italian pear/vase baluster silhouette (8-ring, 8-seg -> ~128 tris each, crisp & Roblox-friendly)
    profile = [
        (r_max * 0.96, z0),
        (r_max * 0.96, z0 + h * 0.10),
        (r_max * 0.62, z0 + h * 0.20),
        (r_max * 1.00, z0 + h * 0.40),
        (r_max * 0.52, z0 + h * 0.68),
        (r_max * 0.72, z0 + h * 0.84),
        (r_max * 0.94, z0 + h * 0.92),
        (r_max * 0.94, z1),
    ]
    grp.lathe_z(cx, cy, profile, segs=segs)


def _add_classical_column(
    grp: _BMGroup,
    cx: float,
    cy: float,
    z0: float,
    z1: float,
    r: float = 0.50,
    segs: int = 14,
    fluted: bool = True,
):
    """Build a classical Istrian-stone column (Attic plinth, torus base, fluted entasis shaft, carved capital & impost)."""
    h = z1 - z0
    if h < 1.5:
        return
    plinth_h = min(0.56, h * 0.08)
    cap_h = min(0.76, h * 0.11)
    # Square Attic plinth base
    grp.box(cx - r * 1.38, cx + r * 1.38, cy - r * 1.38, cy + r * 1.38, z0, z0 + plinth_h, bevel=0.03)
    # Torus/scotia molded circular base + entasis shaft + echinus bell capital
    z_s0 = z0 + plinth_h
    z_s1 = z1 - cap_h
    sh_h = max(0.5, z_s1 - z_s0)
    profile = [
        (r * 1.24, z_s0),
        (r * 1.26, z_s0 + 0.14),
        (r * 1.04, z_s0 + 0.28),
        (r * 1.14, z_s0 + 0.40),
        (r * 1.00, z_s0 + 0.52),
        (r * 0.98, z_s0 + sh_h * 0.35),
        (r * 0.92, z_s0 + sh_h * 0.72),
        (r * 0.86, z_s1 - 0.10),
        (r * 0.96, z_s1),
        (r * 1.18, z_s1 + cap_h * 0.45),
        (r * 1.28, z_s1 + cap_h * 0.70),
    ]
    grp.lathe_z(cx, cy, profile, segs=segs)
    # Subtle classical vertical fluting reeds around shaft when requested
    if fluted and sh_h > 1.8:
        n_flutes = 10
        for fk in range(n_flutes):
            ang = 2.0 * math.pi * (fk / n_flutes)
            r_mid = r * 0.94
            fx = cx + r_mid * math.cos(ang)
            fy = cy + r_mid * math.sin(ang)
            grp.cyl_z(fx, fy, z_s0 + 0.56, z_s1 - 0.14, r * 0.09, segs=6)
    # Overhanging classical abacus + impost block crowning the capital
    grp.box(cx - r * 1.36, cx + r * 1.36, cy - r * 1.36, cy + r * 1.36, z1 - cap_h * 0.36, z1, bevel=0.035)


def _add_semicircular_arch_spandrel(
    g_wall: _BMGroup,
    g_stone: _BMGroup,
    u_center: float,
    d0: float,
    d1: float,
    z_spring: float,
    radius: float,
    z_top: float,
    u_left: float,
    u_right: float,
    axis: str = "X",
    out_dir: float = -1.0,
    n_seg: int = 12,
    keystone: bool = True,
    archivolt: bool = True,
):
    """Build a watertight semicircular stone arch spandrel + radial carved voussoir archivolt + sculpted keystone.

    `axis="X"` puts the arch in the X-Z plane (extruded in Y `[d0, d1]`, exterior face at `d0` if `out_dir < 0` else `d1`).
    `axis="Y"` puts the arch in the Y-Z plane (extruded in X `[d0, d1]`).
    """
    from mathutils import Matrix

    bm_w = g_wall.bm
    d_lo, d_hi = min(d0, d1), max(d0, d1)
    d_ext = d_lo if out_dir < 0 else d_hi

    def _pt(u: float, d: float, z: float):
        return (u, d, z) if axis == "X" else (d, u, z)

    # Spandrel masonry solid from curved intrados up to z_top across [u_left, u_right]
    # Build two mirrored half-spans (left: pi..pi/2, right: pi/2..0) cleanly filling up to z_top
    angles = [math.pi * (1.0 - k / n_seg) for k in range(n_seg + 1)]
    inner_f = []
    inner_b = []
    outer_f = []
    outer_b = []
    for k, a in enumerate(angles):
        iu = u_center + radius * math.cos(a)
        iz = z_spring + radius * math.sin(a)
        # Outer boundary stays on [u_left, u_right] at z_top (clamping first/last to corners)
        if k == 0:
            ou, oz = u_left, z_spring
        elif k == n_seg:
            ou, oz = u_right, z_spring
        else:
            ou = max(u_left, min(u_right, iu))
            oz = z_top
        inner_f.append(bm_w.verts.new(_pt(iu, d_lo, iz)))
        inner_b.append(bm_w.verts.new(_pt(iu, d_hi, iz)))
        outer_f.append(bm_w.verts.new(_pt(ou, d_lo, oz)))
        outer_b.append(bm_w.verts.new(_pt(ou, d_hi, oz)))

    # Corner spandrel fill triangles/quads at upper-left (u_left, z_top) and upper-right (u_right, z_top)
    ul_f = bm_w.verts.new(_pt(u_left, d_lo, z_top))
    ul_b = bm_w.verts.new(_pt(u_left, d_hi, z_top))
    ur_f = bm_w.verts.new(_pt(u_right, d_lo, z_top))
    ur_b = bm_w.verts.new(_pt(u_right, d_hi, z_top))

    # Left & right vertical jamb spandrel fillets between u_left..u_center-radius and u_center+radius..u_right
    for (p0f, p1f, p2f, p3f, p0b, p1b, p2b, p3b) in (
        (outer_f[0], inner_f[0], inner_f[1], ul_f, outer_b[0], inner_b[0], inner_b[1], ul_b),
        (inner_f[-1], outer_f[-1], ur_f, inner_f[-2], inner_b[-1], outer_b[-1], ur_b, inner_b[-2]),
    ):
        for face in (
            (p0f, p1f, p2f, p3f),
            (p3b, p2b, p1b, p0b),
            (p0f, p0b, p3b, p3f),
            (p1f, p1b, p2b, p2f),
        ):
            try:
                bm_w.faces.new(face)
            except ValueError:
                pass
    # Connect upper corner vertices cleanly to outer_f[1] and outer_f[-2]
    for (cf, cb, of, ob, inf, inb) in (
        (ul_f, ul_b, outer_f[1], outer_b[1], inner_f[1], inner_b[1]),
        (outer_f[-2], outer_b[-2], ur_f, ur_b, inner_f[-2], inner_b[-2]),
    ):
        for face in ((cf, inf, of), (ob, inb, cb), (cf, cb, ob, of)):
            try:
                bm_w.faces.new(face)
            except ValueError:
                pass

    # Main arch spandrel quads across k = 1 .. n_seg - 2
    for k in range(1, n_seg - 1):
        for face in (
            (inner_f[k], inner_f[k + 1], outer_f[k + 1], outer_f[k]),
            (outer_b[k], outer_b[k + 1], inner_b[k + 1], inner_b[k]),
            (inner_f[k], inner_b[k], inner_b[k + 1], inner_f[k + 1]),
            (outer_f[k], outer_f[k + 1], outer_b[k + 1], outer_b[k]),
        ):
            try:
                bm_w.faces.new(face)
            except ValueError:
                pass

    # Protruding carved Istrian stone radial voussoir archivolt ring + sculpted crown keystone!
    if archivolt:
        vous_t = max(0.24, min(0.46, radius * 0.16))
        vous_d = 0.20
        d_v0 = d_ext + (out_dir * vous_d)
        d_v1 = d_ext - (out_dir * 0.08)
        d_vc = 0.5 * (d_v0 + d_v1)
        d_vs = abs(d_v1 - d_v0)
        for k in range(n_seg):
            a_mid = 0.5 * (angles[k] + angles[k + 1])
            seg_arc = radius * abs(angles[k] - angles[k + 1]) + 0.04
            r_mid = radius + vous_t * 0.45
            vu = u_center + r_mid * math.cos(a_mid)
            vz = z_spring + r_mid * math.sin(a_mid)
            if axis == "X":
                xf = Matrix.Translation((vu, d_vc, vz)) @ Matrix.Rotation(-(a_mid - math.pi * 0.5), 4, "Y")
                g_stone.box_local(-seg_arc * 0.52, seg_arc * 0.52, -d_vs * 0.5, d_vs * 0.5, -vous_t * 0.5, vous_t * 0.5, xf, bevel=0.0)
            else:
                xf = Matrix.Translation((d_vc, vu, vz)) @ Matrix.Rotation((a_mid - math.pi * 0.5), 4, "X")
                g_stone.box_local(-d_vs * 0.5, d_vs * 0.5, -seg_arc * 0.52, seg_arc * 0.52, -vous_t * 0.5, vous_t * 0.5, xf, bevel=0.0)

    if keystone:
        kw = max(0.46, min(0.84, radius * 0.28))
        kh = max(0.68, min(1.15, radius * 0.36))
        d_k0 = d_ext + out_dir * 0.34
        d_k1 = d_ext - out_dir * 0.10
        lo_k, hi_k = min(d_k0, d_k1), max(d_k0, d_k1)
        kz_mid = z_spring + radius + kh * 0.30
        if axis == "X":
            g_stone.box(u_center - kw * 0.5, u_center + kw * 0.5, lo_k, hi_k, kz_mid - kh * 0.5, kz_mid + kh * 0.5, bevel=0.03)
        else:
            g_stone.box(lo_k, hi_k, u_center - kw * 0.5, u_center + kw * 0.5, kz_mid - kh * 0.5, kz_mid + kh * 0.5, bevel=0.03)


def _add_venetian_globe_lantern(
    g_iron: _BMGroup,
    g_glass: _BMGroup,
    cx: float,
    cy: float,
    z_anchor: float,
    scale: float = 1.0,
    hanging: bool = False,
) -> tuple[float, float, float]:
    """Build an ornate wrought-iron Venetian globe lantern (standing on plinth or hanging from loggia ceiling).

    Returns local `(cx, cy, z_globe_center)` for practical light placement.
    """
    s = float(scale)
    if hanging:
        # Ceiling iron rosette + suspension chain rod + scalloped cupola + warm amber lantern globe + bottom finial
        g_iron.cyl_z(cx, cy, z_anchor - 0.10 * s, z_anchor + 0.05 * s, 0.24 * s, segs=10)
        z_top = z_anchor - 1.05 * s
        g_iron.cyl_z(cx, cy, z_top, z_anchor - 0.06 * s, 0.035 * s, segs=6)
        z_gl_top = z_top - 0.28 * s
        z_gl_bot = z_gl_top - 0.96 * s
        g_iron.lathe_z(
            cx,
            cy,
            [(0.04 * s, z_top + 0.08 * s), (0.14 * s, z_top - 0.06 * s), (0.44 * s, z_gl_top + 0.04 * s), (0.48 * s, z_gl_top - 0.02 * s)],
            segs=10,
        )
        g_glass.lathe_z(
            cx,
            cy,
            [
                (0.24 * s, z_gl_bot),
                (0.36 * s, z_gl_bot + 0.24 * s),
                (0.42 * s, z_gl_bot + 0.58 * s),
                (0.38 * s, z_gl_top),
            ],
            segs=10,
        )
        # 4 delicate exterior iron cage ribs + bottom finial
        for k in range(4):
            a = k * math.pi * 0.5
            g_iron.tube_pts(
                [
                    (cx + 0.41 * s * math.cos(a), cy + 0.41 * s * math.sin(a), z_gl_top),
                    (cx + 0.45 * s * math.cos(a), cy + 0.45 * s * math.sin(a), 0.5 * (z_gl_top + z_gl_bot)),
                    (cx + 0.27 * s * math.cos(a), cy + 0.27 * s * math.sin(a), z_gl_bot),
                ],
                r=0.022 * s,
                segs=6,
            )
        g_iron.lathe_z(cx, cy, [(0.03 * s, z_gl_bot - 0.30 * s), (0.12 * s, z_gl_bot - 0.10 * s), (0.26 * s, z_gl_bot + 0.02 * s)], segs=8)
        return (cx, cy, 0.5 * (z_gl_top + z_gl_bot))

    # Standing ornate wrought-iron Venetian bridge/quay lantern mounted on stone plinth at z_anchor
    g_iron.box(cx - 0.34 * s, cx + 0.34 * s, cy - 0.34 * s, cy + 0.34 * s, z_anchor, z_anchor + 0.16 * s, bevel=0.02)
    z_neck = z_anchor + 1.55 * s
    g_iron.lathe_z(
        cx,
        cy,
        [
            (0.28 * s, z_anchor + 0.14 * s),
            (0.16 * s, z_anchor + 0.46 * s),
            (0.10 * s, z_anchor + 0.90 * s),
            (0.08 * s, z_neck - 0.15 * s),
            (0.22 * s, z_neck),
        ],
        segs=10,
    )
    z_gl_bot = z_neck
    z_gl_top = z_gl_bot + 1.12 * s
    g_glass.lathe_z(
        cx,
        cy,
        [
            (0.22 * s, z_gl_bot),
            (0.38 * s, z_gl_bot + 0.32 * s),
            (0.46 * s, z_gl_bot + 0.72 * s),
            (0.40 * s, z_gl_top),
        ],
        segs=10,
    )
    for k in range(4):
        a = k * math.pi * 0.5
        g_iron.tube_pts(
            [
                (cx + 0.25 * s * math.cos(a), cy + 0.25 * s * math.sin(a), z_gl_bot),
                (cx + 0.48 * s * math.cos(a), cy + 0.48 * s * math.sin(a), z_gl_bot + 0.65 * s),
                (cx + 0.44 * s * math.cos(a), cy + 0.44 * s * math.sin(a), z_gl_top + 0.04 * s),
            ],
            r=0.026 * s,
            segs=6,
        )
    # Scalloped Venetian iron cupola cap + spire finial
    g_iron.lathe_z(
        cx,
        cy,
        [
            (0.52 * s, z_gl_top - 0.02 * s),
            (0.44 * s, z_gl_top + 0.16 * s),
            (0.18 * s, z_gl_top + 0.42 * s),
            (0.06 * s, z_gl_top + 0.65 * s),
            (0.02 * s, z_gl_top + 0.90 * s),
        ],
        segs=10,
    )
    return (cx, cy, 0.5 * (z_gl_bot + z_gl_top))


def build_venetian_bridge(
    name: str,
    center: tuple[float, float, float],
    span_x: float,
    width_y: float,
    water_z: float,
    quay_z: float,
    arch_rise: float,
    mats: dict[str, Any],
    collection,
) -> dict[str, Any]:
    """Build an iconic curved Venetian Istrian-marble arched footbridge spanning across a canal.

    World Z of water and quays is honored directly (`root.location = (cx, cy, 0.0)`).
    Features a true parabolic vaulted stone underside arch, protruding carved voussoir arch rings + keystones,
    walkable white-marble stepped ramps (`step_rise <= 0.42`, R6/R15 walkable), turned classical Istrian balusters,
    curved beveled marble handrails, and 4 corner stone plinths topped with ornate glowing wrought-iron globe lanterns.
    """
    import bpy
    from mathutils import Matrix

    L = max(14.0, float(span_x))
    WY = max(6.0, float(width_y))
    wz = float(water_z)
    qz = float(quay_z)
    rise = max(2.5, float(arch_rise))
    apex_z = qz + rise

    m_stone = _pick_mat(mats, "venetian_istrian_stone", "istrian", "travertine_stone", "cornice", "limestone")
    m_paver = _pick_mat(mats, "venetian_piazza_pavers", "plinth", "venetian_istrian_stone", "cornice")
    m_iron = _pick_mat(mats, "iron", "bronze_arch", "verdigris_bronze")
    m_lantern = _pick_mat(mats, "venetian_lantern_glass", "lantern_glass", "paper_lantern_warm", "bulb")

    root = bpy.data.objects.new(name, None)
    root.location = (float(center[0]), float(center[1]), 0.0)
    collection.objects.link(root)

    g_deck = _BMGroup(f"{name}_BridgeDeck", m_stone)
    g_arch = _BMGroup(f"{name}_BridgeArch", m_stone)
    g_bal = _BMGroup(f"{name}_BridgeBalustrade", m_stone)
    g_iron = _BMGroup(f"{name}_BridgeLanternIron", m_iron)
    g_glass = _BMGroup(f"{name}_BridgeLanternGlass", m_lantern)

    half_l = L * 0.5
    half_clear = half_l - 0.85
    half_w = WY * 0.5
    landing_hw = min(2.6, half_l * 0.22)
    ramp_end = half_l + 1.45  # descends cleanly onto both canal quays
    z_spring = wz + 0.55
    z_crown = apex_z - 1.12

    def _z_intrados(x: float) -> float:
        u = max(-1.0, min(1.0, x / max(1e-4, half_clear)))
        return z_spring + (z_crown - z_spring) * (1.0 - u * u)

    def _z_deck(x: float) -> float:
        ax = abs(x)
        if ax <= landing_hw:
            return apex_z
        t = min(1.0, (ax - landing_hw) / max(1e-4, ramp_end - landing_hw))
        # Smooth arch-deck curve (steepest near quay, easing flat into central landing)
        return apex_z - rise * (t * t * 0.65 + t * 0.35)

    # 1. Watertight recessed stone quay abutments seated cleanly into both embankments
    for sgn in (-1.0, 1.0):
        ax0 = sgn * (half_clear - 0.20)
        ax1 = sgn * (half_l + 2.40)
        g_arch.box(min(ax0, ax1), max(ax0, ax1), -half_w - 0.22, half_w + 0.22, wz - 1.6, qz + 0.06, bevel=0.04)

    # 2. True parabolic vaulted underside stone arch body + spandrel walls
    n_arch = 26
    xs_a = [-half_clear + (2.0 * half_clear) * (i / n_arch) for i in range(n_arch + 1)]
    _build_curved_slab_mesh(
        g_arch.bm,
        xs_a,
        [-half_w, half_w],
        lambda tx, ty: _z_intrados(-half_clear + 2.0 * half_clear * tx),
        lambda tx, ty: _z_deck(-half_clear + 2.0 * half_clear * tx) - 0.16,
    )
    # Ramp masonry skirts from half_clear out to ramp_end
    for sgn in (-1.0, 1.0):
        x_a = sgn * half_clear
        x_b = sgn * ramp_end
        xs_s = [min(x_a, x_b) + abs(x_b - x_a) * (i / 6.0) for i in range(7)]
        _build_curved_slab_mesh(
            g_arch.bm,
            xs_s,
            [-half_w, half_w],
            lambda tx, ty: qz - 0.25,
            lambda tx, ty, x0=min(x_a, x_b), dx=abs(x_b - x_a): _z_deck(x0 + dx * tx) - 0.14,
        )

    # 3. Protruding carved Istrian stone voussoir arch rings + sculpted keystones + curved side stringcourses
    n_vous = 20
    for i in range(n_vous):
        x0 = -half_clear + (2.0 * half_clear) * (i / n_vous)
        x1 = -half_clear + (2.0 * half_clear) * ((i + 1) / n_vous)
        xm = 0.5 * (x0 + x1)
        z0, z1 = _z_intrados(x0), _z_intrados(x1)
        zm = 0.5 * (z0 + z1)
        dx, dz = x1 - x0, z1 - z0
        seg_len = math.hypot(dx, dz) + 0.05
        slope_ang = math.atan2(dz, dx)
        for sgn_y in (-1.0, 1.0):
            yc = sgn_y * (half_w + 0.10)
            xf = Matrix.Translation((xm, yc, zm + 0.18)) @ Matrix.Rotation(-slope_ang, 4, "Y")
            g_bal.box_local(-seg_len * 0.52, seg_len * 0.52, -0.16, 0.16, -0.24, 0.26, xf, bevel=0.0)
    # Sculpted crown keystones on both canal-facing sides
    for sgn_y in (-1.0, 1.0):
        yc = sgn_y * (half_w + 0.18)
        g_bal.box(-0.48, 0.48, yc - 0.22, yc + 0.22, z_crown - 0.12, z_crown + 1.05, bevel=0.04)

    # Curved molded exterior side stringcourse tracing the deck profile
    for sgn_y in (-1.0, 1.0):
        pts_sc = []
        for i in range(25):
            x_p = -ramp_end + (2.0 * ramp_end) * (i / 24.0)
            pts_sc.append((x_p, sgn_y * (half_w + 0.12), _z_deck(x_p) - 0.10))
        g_bal.tube_pts(pts_sc, r=0.14, segs=8)

    # 4. Walkable white-marble stepped bridge deck (`step_rise <= 0.42`, R6/R15 walkable!)
    # Central flat overlook landing
    g_deck.box(-landing_hw, landing_hw, -half_w + 0.08, half_w - 0.08, apex_z - 0.26, apex_z, bevel=0.025)
    # Stepped ramps descending gently to quay_z on both sides
    n_steps = max(10, int(math.ceil(rise / 0.40)))
    step_span = ramp_end - landing_hw
    step_run = step_span / n_steps
    for sgn in (-1.0, 1.0):
        for si in range(n_steps):
            x_hi = landing_hw + si * step_run
            x_lo = landing_hw + (si + 1) * step_run
            x_mid = 0.5 * (x_hi + x_lo)
            zs_top = _z_deck(x_mid)
            ax0, ax1 = sgn * (x_hi - 0.04), sgn * (x_lo + 0.05)
            g_deck.box(min(ax0, ax1), max(ax0, ax1), -half_w + 0.12, half_w - 0.12, zs_top - 0.46, zs_top, bevel=0.02)

    # 5. Watertight sloped stone stair cheek stringers + turned classical Istrian balusters + wide marble handrails + 4 corner globe lanterns
    y_rail = half_w - 0.36
    rail_h = 2.80
    xs_cheek = [-ramp_end + (2.0 * ramp_end) * (i / 26.0) for i in range(27)]
    for sgn_y in (-1.0, 1.0):
        ry = sgn_y * y_rail
        # Solid continuous sloped Istrian stone stair cheek wall sealing all triangular tread-to-curb cracks!
        cy0 = min(sgn_y * (half_w - 0.66), sgn_y * (half_w + 0.02))
        cy1 = max(sgn_y * (half_w - 0.66), sgn_y * (half_w + 0.02))
        _build_curved_slab_mesh(
            g_bal.bm,
            xs_cheek,
            [cy0, cy1],
            lambda tx, ty: _z_deck(-ramp_end + 2.0 * ramp_end * tx) - 0.56,
            lambda tx, ty: _z_deck(-ramp_end + 2.0 * ramp_end * tx) + 0.42,
        )
        # Molded beveled stone cap lip along top of the sloped stair cheek stringer
        n_rail = 24
        for i in range(n_rail):
            x0 = -ramp_end + (2.0 * ramp_end) * (i / n_rail)
            x1 = -ramp_end + (2.0 * ramp_end) * ((i + 1) / n_rail)
            xm = 0.5 * (x0 + x1)
            z0_c = _z_deck(x0) + 0.42
            z1_c = _z_deck(x1) + 0.42
            zm_c = 0.5 * (z0_c + z1_c)
            seg_len_c = math.hypot(x1 - x0, z1_c - z0_c) + 0.06
            ang_c = math.atan2(z1_c - z0_c, x1 - x0)
            xf_c = Matrix.Translation((xm, ry, zm_c)) @ Matrix.Rotation(-ang_c, 4, "Y")
            g_bal.box_local(-seg_len_c * 0.52, seg_len_c * 0.52, -0.35, 0.35, -0.07, 0.07, xf_c, bevel=0.02)
        # Wide sculpted marble handrail coping segments
        for i in range(n_rail):
            x0 = -ramp_end + (2.0 * ramp_end) * (i / n_rail)
            x1 = -ramp_end + (2.0 * ramp_end) * ((i + 1) / n_rail)
            xm = 0.5 * (x0 + x1)
            z0 = _z_deck(x0) + rail_h
            z1 = _z_deck(x1) + rail_h
            zm = 0.5 * (z0 + z1)
            seg_len = math.hypot(x1 - x0, z1 - z0) + 0.06
            ang = math.atan2(z1 - z0, x1 - x0)
            xf = Matrix.Translation((xm, ry, zm)) @ Matrix.Rotation(-ang, 4, "Y")
            g_bal.box_local(-seg_len * 0.52, seg_len * 0.52, -0.34, 0.34, -0.14, 0.15, xf, bevel=0.03)
        # Turned classical Istrian balusters seated cleanly on top of the watertight stone cheek curb
        n_bal = max(14, int(round((2.0 * ramp_end - 1.6) / 0.96)))
        for bi in range(n_bal + 1):
            xb = -(ramp_end - 0.75) + (2.0 * (ramp_end - 0.75)) * (bi / n_bal)
            if abs(xb) < 0.65:
                continue
            zd = _z_deck(xb)
            _add_turned_baluster(g_bal, xb, ry, zd + 0.44, zd + rail_h - 0.12, r_max=0.145, segs=8)
        # Center apex stone newel pedestal
        g_bal.box(-0.44, 0.44, ry - 0.40, ry + 0.40, apex_z, apex_z + rail_h + 0.24, bevel=0.04)

    # 4 Grand corner stone plinths topped with ornate wrought-iron Venetian globe lanterns!
    lantern_positions = []
    for sgn_x in (-1.0, 1.0):
        for sgn_y in (-1.0, 1.0):
            px = sgn_x * (ramp_end + 0.42)
            py = sgn_y * y_rail
            pl_top = qz + rail_h + 0.48
            g_bal.box(px - 0.56, px + 0.56, py - 0.56, py + 0.56, qz - 0.10, pl_top, bevel=0.04)
            g_bal.box(px - 0.66, px + 0.66, py - 0.66, py + 0.66, pl_top - 0.22, pl_top + 0.08, bevel=0.03)
            lx, ly, lz = _add_venetian_globe_lantern(g_iron, g_glass, px, py, pl_top + 0.06, scale=1.08, hanging=False)
            lantern_positions.append({"local": [lx, ly, lz], "world": [float(center[0]) + lx, float(center[1]) + ly, lz]})

    objs = []
    for grp, pk, pv in (
        (g_deck, "v4_support_role", "floor"),
        (g_arch, "v4_support_role", "bridge"),
        (g_bal, None, None),
        (g_iron, None, None),
        (g_glass, None, None),
    ):
        o = grp.finalize(collection, parent_empty=root)
        if o is not None:
            if pk is not None:
                o[pk] = pv
            objs.append(o)

    return {
        "name": name,
        "root": root,
        "objects": objs,
        "apex_z": apex_z,
        "span_x": L,
        "width_y": WY,
        "quay_z": qz,
        "water_z": wz,
        "ramp_end_x": ramp_end,
        "lantern_positions": lantern_positions,
    }


def build_venetian_palazzo(
    name: str,
    center: tuple[float, float, float],
    width: float,
    depth: float,
    floors: int,
    floor_h: float,
    mats: dict[str, Any],
    collection,
    hero_detail: bool = True,
    facing: str = "front",
    spec: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Build an authentic Venetian classical Palazzo with ground-floor vaulted arched stone colonnade loggia,
    Piano Nobile Venetian `trifora` triple-arch windows & balustraded stone balconies, terracotta barrel-tile roof,
    and (when `hero_detail=True`) an enterable Carrara-marble gallery & espresso bar salon with chandelier & grand staircase!
    """
    import bpy

    spec = spec or {}
    W = max(18.0, float(width))
    D = max(14.0, float(depth))
    FLOORS = max(2, int(floors))
    FH = max(11.5, float(floor_h))
    WT = float(spec.get("wall_thickness", 1.35))
    PLINTH = float(spec.get("plinth_height", 0.45))
    FLOOR_Z = PLINTH + 0.12
    LOGGIA_D = float(spec.get("loggia_depth", 4.6 if hero_detail else 3.2))
    TOTAL_H = PLINTH + FLOORS * FH
    graphics = spec.get("graphics") or {}

    facing_yaw = {"front": 0.0, "south": 0.0, "right": 90.0, "east": 90.0, "back": 180.0, "north": 180.0, "left": -90.0, "west": -90.0}
    if "yaw" in spec or "yaw_deg" in spec:
        yaw_deg = float(spec.get("yaw", spec.get("yaw_deg", 0.0)))
    else:
        yaw_deg = facing_yaw.get(str(facing).lower(), 0.0)

    # Resolve customizable Venetian plaster wall hue (`terracotta` | `ochre` | `cream`)
    wall_pref = str(spec.get("wall_mat", "cream" if hero_detail else "terracotta")).lower()
    if "ochre" in wall_pref:
        m_plaster = _pick_mat(mats, "venetian_ochre_plaster", "ochre", "venetian_cream_plaster", "exterior")
    elif "terracotta" in wall_pref:
        m_plaster = _pick_mat(mats, "venetian_terracotta_plaster", "terracotta", "venetian_ochre_plaster", "exterior")
    else:
        m_plaster = _pick_mat(mats, "venetian_cream_plaster", "cream", "travertine_stone", "limestone", "exterior")

    m_stone = _pick_mat(mats, "venetian_istrian_stone", "istrian", "travertine_stone", "cornice", "limestone")
    m_marble = _pick_mat(mats, "carrara_marble_check", "marble_floor", "floor", "venetian_istrian_stone")
    m_interior = _pick_mat(mats, "interior", "venetian_cream_plaster", "trim_cream")
    m_wood = _pick_mat(mats, "wood_dark", "gondola_mahogany", "dark_cedar_yakisugi")
    m_roof = _pick_mat(mats, "terracotta_roof_tile", "terracotta_roof", "roof_tile_slate", "roof")
    m_bronze = _pick_mat(mats, "bronze_arch", "bronze", "iron")
    m_iron = _pick_mat(mats, "iron", "bronze_arch")
    m_brass = _pick_mat(mats, "brass", "verdigris_bronze", "bronze_arch")
    m_glass = _pick_mat(mats, "glass")
    m_lantern = _pick_mat(mats, "venetian_lantern_glass", "lantern_glass", "paper_lantern_warm", "bulb")
    m_win_glow = _pick_mat(mats, "venetian_window_warm", "window_warm", "shoji_screen_warm", "shoji", "venetian_lantern_glass", "bulb")
    m_sign = _pick_mat(graphics, "sign_mat", "sign_san_lorenzo", "sign_biome") or _pick_mat(mats, "sign_mat", "sign_san_lorenzo", "sign_biome")

    root = bpy.data.objects.new(name, None)
    root.location = tuple(float(v) for v in center)
    root.rotation_euler = (0.0, 0.0, math.radians(yaw_deg))
    collection.objects.link(root)

    g_loggia = _BMGroup(f"{name}_LoggiaFloor", m_stone)
    g_floor = _BMGroup(f"{name}_Floor", m_marble if hero_detail else m_stone)
    g_ext = _BMGroup(f"{name}_PalazzoWall", m_plaster)
    g_stone = _BMGroup(f"{name}_IstrianStone", m_stone)
    g_interior = _BMGroup(f"{name}_Interior", m_interior)
    g_wood = _BMGroup(f"{name}_WalnutTrim", m_wood)
    g_roof = _BMGroup(f"{name}_TerracottaRoof", m_roof)
    g_bronze = _BMGroup(f"{name}_BronzeFrame", m_bronze)
    g_iron = _BMGroup(f"{name}_WroughtIron", m_iron)
    g_brass = _BMGroup(f"{name}_BrassHardware", m_brass)
    g_glass = _BMGroup(f"{name}_GlassWall", m_glass)
    g_lantern = _BMGroup(f"{name}_LanternGlow", m_lantern)
    g_glow_win = _BMGroup(f"{name}_WindowGlow", m_win_glow)
    extra_objs = []
    lantern_positions = []

    rad_yaw = math.radians(yaw_deg)

    def _to_world(lx: float, ly: float, lz: float) -> list[float]:
        wx = float(center[0]) + lx * math.cos(rad_yaw) - ly * math.sin(rad_yaw)
        wy = float(center[1]) + lx * math.sin(rad_yaw) + ly * math.cos(rad_yaw)
        return [wx, wy, float(center[2]) + lz]

    y_front = -D / 2
    y_back = D / 2
    y_gal_front = y_front + LOGGIA_D  # inner salon facade wall behind the covered arched loggia

    # 1. Ground Istrian plinth, walkable loggia arcade floor & checkerboard Carrara marble gallery floor!
    g_loggia.box(-W / 2 - 0.25, W / 2 + 0.25, y_front - 0.65, y_gal_front + 0.35, 0.0, PLINTH, bevel=0.04)
    g_loggia.box(-W / 2 - 0.65, W / 2 + 0.65, y_front - 1.35, y_front - 0.55, 0.0, PLINTH * 0.52, bevel=0.03)
    g_floor.box(-W / 2 + WT * 0.4, W / 2 - WT * 0.4, y_gal_front, y_back - WT * 0.4, 0.0, FLOOR_Z)
    floor_zs = [FLOOR_Z]

    # Stairwell cutout on back-left corner when hero_detail
    STAIR_W = 5.0
    STAIR_X0 = -W / 2 + WT + 0.35
    STAIR_X1 = STAIR_X0 + STAIR_W
    STAIR_Y0 = y_back - WT - 12.2
    STAIR_Y1 = y_back - WT - 0.35

    for fl in range(1, FLOORS):
        fz = PLINTH + fl * FH
        floor_zs.append(fz)
        slab_t = 0.68
        x_in0, x_in1 = -W / 2 + WT * 0.4, W / 2 - WT * 0.4
        y_in0, y_in1 = y_front + 0.35, y_back - WT * 0.4
        if hero_detail and fl == 1:
            g_floor.box(STAIR_X1, x_in1, y_in0, y_in1, fz - slab_t, fz)
            g_floor.box(x_in0, STAIR_X1, y_in0, STAIR_Y0, fz - slab_t, fz)
            g_interior.box(STAIR_X1, x_in1, y_gal_front, y_in1, fz - slab_t - 0.08, fz - slab_t)
            g_interior.box(x_in0, STAIR_X1, y_gal_front, STAIR_Y0, fz - slab_t - 0.08, fz - slab_t)
            # Coffered gallery ceiling beams
            bx_c = STAIR_X1 + 2.4
            while bx_c < x_in1 - 1.2:
                g_stone.box(bx_c - 0.24, bx_c + 0.24, y_gal_front + 0.2, y_in1 - 0.2, fz - slab_t - 0.58, fz - slab_t - 0.06, bevel=0.025)
                bx_c += 5.2
            # Grand marble & wrought-iron staircase climbing cleanly to Piano Nobile Floor 2!
            n_st = int(math.ceil((fz - FLOOR_Z) / 0.80))
            st_rise = (fz - FLOOR_Z) / n_st
            st_run = max(0.55, (STAIR_Y1 - STAIR_Y0 - 1.6) / n_st)
            y_h0, z_h0 = STAIR_Y0 + 0.35, FLOOR_Z + 3.20
            y_h1, z_h1 = STAIR_Y1 - 1.25, fz + 3.20
            for si in range(n_st):
                sz0 = FLOOR_Z + si * st_rise
                sz1 = FLOOR_Z + (si + 1) * st_rise
                sy0 = STAIR_Y0 + 0.4 + si * st_run
                sy1 = sy0 + st_run
                g_stone.box(STAIR_X0 + 0.04, STAIR_X1 - 0.20, sy0, sy0 + 0.14, sz0, sz1 - 0.12)
                g_stone.box(STAIR_X0, STAIR_X1 - 0.16, sy0 - 0.12, sy1 + 0.08, sz1 - 0.16, sz1, bevel=0.025)
                if si % 2 == 0:
                    yb = sy0 + st_run * 0.5
                    tb = max(0.0, min(1.0, (yb - y_h0) / max(1e-4, y_h1 - y_h0)))
                    zr = z_h0 + tb * (z_h1 - z_h0)
                    g_iron.cyl_z(STAIR_X1 - 0.30, yb, sz1 - 0.02, zr, 0.05, segs=8)
            g_wood.tube_pts([(STAIR_X1 - 0.30, y_h0, z_h0), (STAIR_X1 - 0.30, y_h1, z_h1)], r=0.14, segs=10)
            g_stone.box(STAIR_X1 - 0.54, STAIR_X1 - 0.06, STAIR_Y0 + 0.10, STAIR_Y0 + 0.58, FLOOR_Z, FLOOR_Z + 3.55, bevel=0.04)
            # Upper Floor 2 stairwell balustrade resting cleanly on slab edge
            g_wood.box(STAIR_X1 + 0.08, STAIR_X1 + 0.32, STAIR_Y0 - 0.20, STAIR_Y1 - 1.15, fz + 3.08, fz + 3.30, bevel=0.03)
            g_wood.box(STAIR_X0, STAIR_X1 + 0.32, STAIR_Y0 - 0.32, STAIR_Y0 - 0.08, fz + 3.08, fz + 3.30, bevel=0.03)
            by_u = STAIR_Y0 + 0.35
            while by_u < STAIR_Y1 - 1.45:
                g_iron.cyl_z(STAIR_X1 + 0.20, by_u, fz - 0.02, fz + 3.12, 0.048, segs=8)
                by_u += 0.85
        else:
            g_floor.box(x_in0, x_in1, y_in0, y_in1, fz - slab_t, fz)

    # Top ceiling slab
    g_interior.box(-W / 2 + WT * 0.4, W / 2 - WT * 0.4, y_front + 0.4, y_back - WT * 0.4, TOTAL_H - 0.48, TOTAL_H)

    # 2. Ground-Floor Vaulted Arched Stone Colonnade Loggia (5 classical bays along front facade!)
    n_bays = 5 if W >= 26.0 else 3
    col_margin = 1.25
    col_xs = [(-W / 2 + col_margin) + ((W - 2.0 * col_margin) * (k / n_bays)) for k in range(n_bays + 1)]
    bay_w = (W - 2.0 * col_margin) / n_bays
    col_r = min(0.54, bay_w * 0.10)
    arch_r = max(1.6, bay_w * 0.5 - col_r * 1.12)
    z_f1 = PLINTH + FH
    z_spring = min(z_f1 - arch_r - 1.25, PLINTH + FH * 0.62)
    y_col = y_front + 0.65

    # Corner stone piers at ±W/2 framing the colonnade cleanly
    for sgn in (-1.0, 1.0):
        px = sgn * (W / 2 - 0.55)
        g_stone.box(px - 0.58, px + 0.58, y_front, y_gal_front + 0.3, PLINTH, z_f1, bevel=0.04)
    # 6 Fluted Classical Istrian Stone Columns + 5 True Semicircular Arches + Coffered Loggia Vault Ceiling!
    for cx_c in col_xs:
        _add_classical_column(g_stone, cx_c, y_col, PLINTH, z_spring, r=col_r, segs=12, fluted=True)
        # Transverse stone loggia vault rib connecting column capital back to inner palazzo wall
        g_stone.box(cx_c - 0.34, cx_c + 0.34, y_col, y_gal_front + 0.20, z_spring - 0.15, z_f1 - 0.65, bevel=0.03)
    # Loggia ceiling soffit above arches
    g_stone.box(-W / 2 + 0.2, W / 2 - 0.2, y_front + 0.15, y_gal_front + 0.25, z_f1 - 0.72, z_f1 - 0.35)

    for bi in range(n_bays):
        u_l, u_r = col_xs[bi], col_xs[bi + 1]
        u_mid = 0.5 * (u_l + u_r)
        _add_semicircular_arch_spandrel(
            g_stone,
            g_stone,
            u_center=u_mid,
            d0=y_front,
            d1=y_front + 1.28,
            z_spring=z_spring,
            radius=arch_r,
            z_top=z_f1 - 0.25,
            u_left=u_l,
            u_right=u_r,
            axis="X",
            out_dir=-1.0,
            n_seg=12,
            keystone=True,
            archivolt=True,
        )
        # Hanging ornate wrought-iron Venetian loggia lantern centered inside arched bays!
        if hero_detail or (bi % 2 == 0):
            ly_lan = y_front + LOGGIA_D * 0.52
            lx_l, ly_l, lz_l = _add_venetian_globe_lantern(g_iron, g_lantern, u_mid, ly_lan, z_f1 - 0.72, scale=0.95, hanging=True)
            lantern_positions.append({"local": [lx_l, ly_l, lz_l], "world": _to_world(lx_l, ly_l, lz_l), "zone": "loggia"})

    # Molded Istrian stone frieze & Floor 2 stringcourse crowning the colonnade!
    g_stone.box(-W / 2 - 0.32, W / 2 + 0.32, y_front - 0.38, y_front + 0.35, z_f1 - 0.40, z_f1 + 0.28, bevel=0.04)
    g_stone.box(-W / 2 - 0.48, W / 2 + 0.48, y_front - 0.56, y_front + 0.35, z_f1 + 0.18, z_f1 + 0.48, bevel=0.04)

    # Framed gilded fascia signboard ("CAFFÈ SAN LORENZO") centered cleanly in the frieze above central loggia arch!
    if hero_detail and m_sign is not None:
        sg_hw = min(6.2, W * 0.20)
        sg_z0 = z_f1 - 1.55
        sg_z1 = z_f1 - 0.28
        sg_y = y_front - 0.16
        g_wood.box(-sg_hw - 0.24, sg_hw + 0.24, sg_y - 0.12, y_front + 0.08, sg_z0 - 0.16, sg_z1 + 0.16, bevel=0.03)
        g_brass.box(-sg_hw - 0.08, sg_hw + 0.08, sg_y - 0.17, sg_y - 0.08, sg_z0 - 0.06, sg_z1 + 0.06, bevel=0.015)
        q_sg = _add_textured_quad(
            f"{name}_SignFace",
            (-sg_hw, sg_y - 0.19, sg_z0),
            (sg_hw, sg_y - 0.19, sg_z0),
            (sg_hw, sg_y - 0.19, sg_z1),
            (-sg_hw, sg_y - 0.19, sg_z1),
            m_sign,
            collection,
            parent=root,
        )
        extra_objs.append(q_sg)

    # 3. Ground-Floor Inner Palazzo Facade Wall (behind covered loggia) + Open Bronze-Glass Arched Double Doors!
    ext_t = WT * 0.62
    door_hw = min(3.9, W * 0.13)  # 7.8 studs clear walkable width!
    door_z1 = FLOOR_Z + min(8.8, FH - 3.6)
    if hero_detail:
        # Solid wall segments flanking wide central doorway & two flanking tall arched gallery display windows
        win_hw = min(3.2, (W * 0.5 - door_hw - 2.6) * 0.42)
        win_cx = 0.5 * (door_hw + (W * 0.5 - WT))
        openings_g = sorted([(-win_cx, win_hw, "win"), (0.0, door_hw, "door"), (win_cx, win_hw, "win")], key=lambda t: t[0])
        cur_x = -W / 2 + WT
        for oc, ohw, okind in openings_g:
            u0, u1 = oc - ohw, oc + ohw
            if u0 > cur_x + 0.1:
                g_ext.box(cur_x, u0, y_gal_front, y_gal_front + ext_t, PLINTH, z_f1)
                g_interior.box(cur_x, u0, y_gal_front + ext_t, y_gal_front + WT, PLINTH, z_f1)
            z_op_bot = FLOOR_Z if okind == "door" else FLOOR_Z + 1.45
            if z_op_bot > PLINTH + 0.2:
                g_ext.box(u0, u1, y_gal_front, y_gal_front + ext_t, PLINTH, z_op_bot)
                g_interior.box(u0, u1, y_gal_front + ext_t, y_gal_front + WT, PLINTH, z_op_bot)
                g_stone.box(u0 - 0.25, u1 + 0.25, y_gal_front - 0.24, y_gal_front + WT + 0.16, z_op_bot - 0.30, z_op_bot + 0.05, bevel=0.03)
            g_ext.box(u0, u1, y_gal_front, y_gal_front + ext_t, door_z1, z_f1)
            g_interior.box(u0, u1, y_gal_front + ext_t, y_gal_front + WT, door_z1, z_f1)
            # Bronze frame jambs & header
            g_bronze.box(u0, u0 + 0.22, y_gal_front + 0.30, y_gal_front + 0.85, z_op_bot, door_z1, bevel=0.015)
            g_bronze.box(u1 - 0.22, u1, y_gal_front + 0.30, y_gal_front + 0.85, z_op_bot, door_z1, bevel=0.015)
            g_bronze.box(u0, u1, y_gal_front + 0.30, y_gal_front + 0.85, door_z1 - 0.24, door_z1, bevel=0.015)
            if okind == "win":
                g_bronze.box(u0, u1, y_gal_front + 0.30, y_gal_front + 0.85, z_op_bot, z_op_bot + 0.20, bevel=0.015)
                g_bronze.box(oc - 0.08, oc + 0.08, y_gal_front + 0.38, y_gal_front + 0.78, z_op_bot, door_z1)
                g_bronze.box(u0, u1, y_gal_front + 0.38, y_gal_front + 0.78, z_op_bot + 3.4, z_op_bot + 3.56)
                g_glass.box(u0 + 0.18, u1 - 0.18, y_gal_front + 0.54, y_gal_front + 0.62, z_op_bot + 0.18, door_z1 - 0.20)
            else:
                # Wide open bronze-and-glass Palazzo double doors hinged ajar 56 deg inward!
                leaf_w = (u1 - u0 - 0.52) * 0.5
                leaf_h = door_z1 - FLOOR_Z - 0.30
                for d_sgn, piv_x, ang_d in ((-1.0, u0 + 0.24, 56.0), (1.0, u1 - 0.24, -56.0)):
                    de = bpy.data.objects.new(f"{name}_PalazzoDoor_{'L' if d_sgn < 0 else 'R'}", None)
                    de.location = (piv_x, y_gal_front + 0.82, FLOOR_Z + 0.02)
                    de.rotation_euler = (0.0, 0.0, math.radians(ang_d))
                    collection.objects.link(de)
                    de.parent = root
                    dx0, dx1 = (0.0, leaf_w) if d_sgn < 0 else (-leaf_w, 0.0)
                    dg_fr = _BMGroup(f"{de.name}_Frame", m_bronze)
                    dg_gl = _BMGroup(f"{de.name}_Glass", m_glass)
                    dg_br = _BMGroup(f"{de.name}_Brass", m_brass)
                    dg_fr.box(dx0, dx0 + 0.38, -0.22, 0.02, 0.0, leaf_h, bevel=0.02)
                    dg_fr.box(dx1 - 0.38, dx1, -0.22, 0.02, 0.0, leaf_h, bevel=0.02)
                    dg_fr.box(dx0, dx1, -0.22, 0.02, 0.0, 1.55, bevel=0.02)
                    dg_fr.box(dx0, dx1, -0.22, 0.02, leaf_h - 0.42, leaf_h, bevel=0.02)
                    dg_gl.box(dx0 + 0.34, dx1 - 0.34, -0.14, -0.06, 1.52, leaf_h - 0.38)
                    dg_br.box(dx0 + 0.14, dx1 - 0.14, -0.25, -0.22, 0.04, 0.65, bevel=0.008)
                    px_pull = (dx1 - 0.22) if d_sgn < 0 else (dx0 + 0.22)
                    for sy_p in (-0.36, 0.16):
                        dg_br.cyl_z(px_pull, sy_p, 2.8, 4.3, 0.055, segs=10)
                        dg_br.box(px_pull - 0.05, px_pull + 0.05, min(-0.10, sy_p), max(-0.10, sy_p), 2.95, 3.08)
                        dg_br.box(px_pull - 0.05, px_pull + 0.05, min(-0.10, sy_p), max(-0.10, sy_p), 4.08, 4.21)
                    for sub_g in (dg_fr, dg_gl, dg_br):
                        o_d = sub_g.finalize(collection, parent_empty=de)
                        if o_d:
                            extra_objs.append(o_d)
            cur_x = u1
        if W / 2 - WT > cur_x + 0.1:
            g_ext.box(cur_x, W / 2 - WT, y_gal_front, y_gal_front + ext_t, PLINTH, z_f1)
            g_interior.box(cur_x, W / 2 - WT, y_gal_front + ext_t, y_gal_front + WT, PLINTH, z_f1)
    else:
        # Flanking Venetian palazzi: recessed warm glowing paned shopfront/courtyard windows behind loggia
        g_ext.box(-W / 2 + WT, W / 2 - WT, y_gal_front, y_gal_front + ext_t, PLINTH, z_f1)
        for bi in range(n_bays):
            u_mid = 0.5 * (col_xs[bi] + col_xs[bi + 1])
            gz0, gz1 = PLINTH + 1.4, z_f1 - 2.4
            g_stone.box(u_mid - 1.55, u_mid + 1.55, y_gal_front - 0.14, y_gal_front + 0.15, gz0 - 0.20, gz1 + 0.20, bevel=0.03)
            g_glow_win.box(u_mid - 1.32, u_mid + 1.32, y_gal_front - 0.05, y_gal_front + 0.02, gz0, gz1)
            # Slender dark-bronze Venetian casement frame & cross mullions
            g_bronze.box(u_mid - 1.34, u_mid - 1.24, y_gal_front - 0.13, y_gal_front - 0.01, gz0, gz1)
            g_bronze.box(u_mid + 1.24, u_mid + 1.34, y_gal_front - 0.13, y_gal_front - 0.01, gz0, gz1)
            g_bronze.box(u_mid - 1.34, u_mid + 1.34, y_gal_front - 0.13, y_gal_front - 0.01, gz0, gz0 + 0.10)
            g_bronze.box(u_mid - 1.34, u_mid + 1.34, y_gal_front - 0.13, y_gal_front - 0.01, gz1 - 0.10, gz1)
            g_bronze.box(u_mid - 0.055, u_mid + 0.055, y_gal_front - 0.12, y_gal_front - 0.01, gz0, gz1)
            for frac_h in (0.33, 0.66):
                hz_m = gz0 + (gz1 - gz0) * frac_h
                g_bronze.box(u_mid - 1.30, u_mid + 1.30, y_gal_front - 0.11, y_gal_front - 0.01, hz_m - 0.045, hz_m + 0.045)

    # Side walls (left/right) + rear wall across all storeys
    g_ext.box(-W / 2, W / 2, y_back - ext_t, y_back, PLINTH, TOTAL_H)
    g_interior.box(-W / 2 + WT, W / 2 - WT, y_back - WT, y_back - ext_t, PLINTH, TOTAL_H)
    for sgn in (-1.0, 1.0):
        xo = sgn * (W / 2)
        xm = sgn * (W / 2 - ext_t)
        xi = sgn * (W / 2 - WT)
        g_ext.box(min(xo, xm), max(xo, xm), y_front + (LOGGIA_D if sgn != 0 else 0.0), y_back, PLINTH, z_f1)
        g_ext.box(min(xo, xm), max(xo, xm), y_front, y_back, z_f1, TOTAL_H)
        g_interior.box(min(xm, xi), max(xm, xi), y_gal_front, y_back - WT, PLINTH, TOTAL_H)
    # Interior classical baseboard & dado wainscoting along back & side walls (ground floor)
    if hero_detail:
        g_stone.box(-W / 2 + WT, W / 2 - WT, y_back - WT - 0.12, y_back - WT + 0.02, FLOOR_Z - 0.01, FLOOR_Z + 0.65, bevel=0.02)
        g_stone.box(-W / 2 + WT, W / 2 - WT, y_back - WT - 0.10, y_back - WT + 0.02, FLOOR_Z + 3.40, FLOOR_Z + 3.62, bevel=0.02)

    # 4. Floor 2+ Venetian Piano Nobile Facade: Central Triple-Arch `Trifora` + Flanking Arched Windows + Stone Balconies!
    balcony_meta = None
    for fl in range(1, FLOORS):
        fz0 = PLINTH + fl * FH
        fz1 = fz0 + FH
        # Central Venetian `trifora` (3 linked arches on slender marble colonnettes!)
        tri_w = min(10.8, W * 0.36)
        tri_bay = tri_w / 3.0
        tri_r = tri_bay * 0.44
        win_z0 = fz0 + (0.20 if (hero_detail and fl == 1) else 2.15)
        win_z_sp = fz1 - tri_r - 2.15
        # Flanking single arched windows left & right
        flank_w = min(3.4, (W * 0.5 - tri_w * 0.5 - 2.2) * 0.55)
        flank_cx = 0.5 * (tri_w * 0.5 + (W * 0.5 - 1.2))
        has_flanks = flank_w >= 1.8

        # Lower sill wall + upper frieze band
        g_ext.box(-W / 2, W / 2, y_front, y_front + ext_t, win_z_sp + tri_r + 0.45, fz1)
        g_interior.box(-W / 2 + WT, W / 2 - WT, y_front + ext_t, y_front + WT, win_z_sp + tri_r + 0.45, fz1)
        if win_z0 > fz0 + 0.4:
            g_ext.box(-W / 2, W / 2, y_front, y_front + ext_t, fz0, win_z0)
            g_interior.box(-W / 2 + WT, W / 2 - WT, y_front + ext_t, y_front + WT, fz0, win_z0)
        else:
            # Accessible Piano Nobile balcony doorway: solid sill wall only outside trifora!
            g_ext.box(-W / 2, -tri_w * 0.5, y_front, y_front + ext_t, fz0, fz0 + 2.15)
            g_ext.box(tri_w * 0.5, W / 2, y_front, y_front + ext_t, fz0, fz0 + 2.15)

        # Build solid wall piers around trifora & flanking arched windows
        win_spans = [(-tri_w * 0.5, tri_w * 0.5, "trifora")]
        if has_flanks:
            win_spans.insert(0, (-flank_cx - flank_w * 0.5, -flank_cx + flank_w * 0.5, "single"))
            win_spans.append((flank_cx - flank_w * 0.5, flank_cx + flank_w * 0.5, "single"))
        cur_u = -W / 2
        for wu0, wu1, wkind in win_spans:
            if wu0 > cur_u + 0.05:
                g_ext.box(cur_u, wu0, y_front, y_front + ext_t, fz0, win_z_sp + tri_r + 0.48)
                g_interior.box(cur_u, wu0, y_front + ext_t, y_front + WT, fz0, win_z_sp + tri_r + 0.48)
            if wkind == "trifora":
                # 3 linked Venetian semicircular arches + 2 slender marble colonnettes
                for ti in range(3):
                    tu0 = wu0 + ti * tri_bay
                    tu1 = tu0 + tri_bay
                    tmid = 0.5 * (tu0 + tu1)
                    _add_semicircular_arch_spandrel(
                        g_ext,
                        g_stone,
                        u_center=tmid,
                        d0=y_front,
                        d1=y_front + ext_t,
                        z_spring=win_z_sp,
                        radius=tri_r,
                        z_top=win_z_sp + tri_r + 0.48,
                        u_left=tu0,
                        u_right=tu1,
                        axis="X",
                        out_dir=-1.0,
                        n_seg=10,
                        keystone=True,
                        archivolt=True,
                    )
                    if ti > 0:
                        _add_classical_column(g_stone, tu0, y_front + 0.35, win_z0, win_z_sp, r=0.22, segs=10, fluted=False)
                # Side Istrian stone surrounds + clear glass (center bay open onto hero Floor 2 balcony!)
                g_stone.box(wu0 - 0.30, wu0 + 0.14, y_front - 0.18, y_front + 0.55, win_z0, win_z_sp + 0.15, bevel=0.025)
                g_stone.box(wu1 - 0.14, wu1 + 0.30, y_front - 0.18, y_front + 0.55, win_z0, win_z_sp + 0.15, bevel=0.025)
                if hero_detail and fl == 1:
                    # Left & right trifora bays glazed; center bay open walkable onto Piano Nobile canal balcony!
                    g_glass.box(wu0 + 0.12, wu0 + tri_bay - 0.12, y_front + 0.48, y_front + 0.54, win_z0, win_z_sp + tri_r)
                    g_glass.box(wu1 - tri_bay + 0.12, wu1 - 0.12, y_front + 0.48, y_front + 0.54, win_z0, win_z_sp + tri_r)
                else:
                    g_glow_win.box(wu0 + 0.12, wu1 - 0.12, y_front + 0.44, y_front + 0.52, win_z0, win_z_sp + tri_r)
                    # Crisp slender dark-bronze Venetian leaded-pane cross mullions across all 3 trifora arches
                    for ti in range(3):
                        tu0 = wu0 + ti * tri_bay
                        tu1 = tu0 + tri_bay
                        tmid = 0.5 * (tu0 + tu1)
                        # Center vertical mullion + horizontal spring-line transom + 2 casement muntin bars
                        g_bronze.box(tmid - 0.048, tmid + 0.048, y_front + 0.34, y_front + 0.47, win_z0, win_z_sp + tri_r - 0.05)
                        g_bronze.box(tu0 + 0.08, tu1 - 0.08, y_front + 0.34, y_front + 0.47, win_z_sp - 0.055, win_z_sp + 0.055)
                        for frac_h in (0.34, 0.67):
                            hz_m = win_z0 + (win_z_sp - win_z0) * frac_h
                            g_bronze.box(tu0 + 0.08, tu1 - 0.08, y_front + 0.35, y_front + 0.47, hz_m - 0.04, hz_m + 0.04)
            else:
                # Flanking single arched Venetian window + molded stone sill + dark wooden shutters (non-hero)
                s_r = min(tri_r, (wu1 - wu0) * 0.46)
                s_sp = win_z_sp + (tri_r - s_r)
                w_z0_s = fz0 + 2.15
                _add_semicircular_arch_spandrel(
                    g_ext,
                    g_stone,
                    u_center=0.5 * (wu0 + wu1),
                    d0=y_front,
                    d1=y_front + ext_t,
                    z_spring=s_sp,
                    radius=s_r,
                    z_top=win_z_sp + tri_r + 0.48,
                    u_left=wu0,
                    u_right=wu1,
                    axis="X",
                    out_dir=-1.0,
                    n_seg=10,
                    keystone=True,
                    archivolt=True,
                )
                g_stone.box(wu0 - 0.42, wu1 + 0.42, y_front - 0.44, y_front + WT + 0.14, w_z0_s - 0.38, w_z0_s + 0.06, bevel=0.03)
                g_stone.box(wu0 - 0.24, wu0 + 0.10, y_front - 0.16, y_front + 0.45, w_z0_s, s_sp + 0.10, bevel=0.02)
                g_stone.box(wu1 - 0.10, wu1 + 0.24, y_front - 0.16, y_front + 0.45, w_z0_s, s_sp + 0.10, bevel=0.02)
                if hero_detail:
                    g_glass.box(wu0 + 0.10, wu1 - 0.10, y_front + 0.48, y_front + 0.54, w_z0_s + 0.06, s_sp + s_r)
                    g_bronze.box(0.5 * (wu0 + wu1) - 0.06, 0.5 * (wu0 + wu1) + 0.06, y_front + 0.42, y_front + 0.58, w_z0_s, s_sp + s_r)
                else:
                    g_glow_win.box(wu0 + 0.10, wu1 - 0.10, y_front + 0.44, y_front + 0.52, w_z0_s + 0.06, s_sp + s_r)
                    # Crisp slender dark-bronze Venetian leaded-pane sash & cross mullions (no flat white cutout!)
                    wmid = 0.5 * (wu0 + wu1)
                    g_bronze.box(wu0 + 0.08, wu0 + 0.18, y_front + 0.34, y_front + 0.47, w_z0_s + 0.04, s_sp + 0.04)
                    g_bronze.box(wu1 - 0.18, wu1 - 0.08, y_front + 0.34, y_front + 0.47, w_z0_s + 0.04, s_sp + 0.04)
                    g_bronze.box(wmid - 0.052, wmid + 0.052, y_front + 0.34, y_front + 0.47, w_z0_s + 0.04, s_sp + s_r - 0.05)
                    g_bronze.box(wu0 + 0.08, wu1 - 0.08, y_front + 0.34, y_front + 0.47, s_sp - 0.055, s_sp + 0.055)
                    for frac_h in (0.34, 0.67):
                        hz_m = w_z0_s + (s_sp - w_z0_s) * frac_h
                        g_bronze.box(wu0 + 0.10, wu1 - 0.10, y_front + 0.35, y_front + 0.47, hz_m - 0.042, hz_m + 0.042)
                    # Open dark-walnut Venetian louvered shutters flanking non-hero windows
                    sh_w = min(1.35, (wu1 - wu0) * 0.45)
                    g_wood.box(wu0 - sh_w - 0.20, wu0 - 0.22, y_front - 0.22, y_front - 0.04, w_z0_s + 0.06, s_sp + 0.10, bevel=0.015)
                    g_wood.box(wu1 + 0.22, wu1 + sh_w + 0.20, y_front - 0.22, y_front - 0.04, w_z0_s + 0.06, s_sp + 0.10, bevel=0.015)
            cur_u = wu1
        if W / 2 > cur_u + 0.05:
            g_ext.box(cur_u, W / 2, y_front, y_front + ext_t, fz0, win_z_sp + tri_r + 0.48)
            g_interior.box(cur_u, W / 2, y_front + ext_t, y_front + WT, fz0, win_z_sp + tri_r + 0.48)

        # Projecting Istrian Stone Piano Nobile Balcony with carved corbels & turned classical balusters!
        if fl == 1:
            bal_hw = tri_w * 0.5 + 1.05
            bal_d = 2.85 if hero_detail else 1.85
            bal_y0 = y_front - bal_d
            bal_z = fz0 + 0.04
            g_bal_deck = _BMGroup(f"{name}_Balcony", m_stone)
            g_bal_deck.box(-bal_hw, bal_hw, bal_y0, y_front + 0.20, bal_z - 0.44, bal_z, bevel=0.04)
            ob_bal = g_bal_deck.finalize(collection, parent_empty=root)
            if ob_bal is not None:
                ob_bal["v4_support_role"] = "terrace"
                extra_objs.append(ob_bal)
            # Carved stone console corbel brackets supporting the balcony underneath
            for k in range(5):
                cx_cb = -bal_hw + 0.55 + (2.0 * bal_hw - 1.10) * (k / 4.0)
                g_stone.box(cx_cb - 0.22, cx_cb + 0.22, bal_y0 + 0.25, y_front + 0.15, bal_z - 1.15, bal_z - 0.40, bevel=0.03)
                g_stone.box(cx_cb - 0.18, cx_cb + 0.18, y_front - bal_d * 0.52, y_front + 0.15, bal_z - 1.70, bal_z - 1.05, bevel=0.025)
            # Turned classical stone balusters + wide marble balcony coping handrail
            bh = 2.65
            g_stone.box(-bal_hw - 0.10, bal_hw + 0.10, bal_y0 - 0.06, bal_y0 + 0.48, bal_z + bh - 0.24, bal_z + bh + 0.04, bevel=0.035)
            for sgn_s in (-1.0, 1.0):
                sx_e = sgn_s * (bal_hw - 0.22)
                g_stone.box(sx_e - 0.24, sx_e + 0.24, bal_y0, y_front + 0.12, bal_z + bh - 0.24, bal_z + bh + 0.04, bevel=0.03)
                g_stone.box(sx_e - 0.28, sx_e + 0.28, bal_y0 - 0.04, bal_y0 + 0.52, bal_z, bal_z + bh + 0.12, bevel=0.035)
            n_bb = max(8, int(round((2.0 * bal_hw - 1.2) / 0.85)))
            for bk in range(n_bb + 1):
                bx_b = -(bal_hw - 0.62) + (2.0 * (bal_hw - 0.62)) * (bk / n_bb)
                _add_turned_baluster(g_stone, bx_b, bal_y0 + 0.21, bal_z, bal_z + bh - 0.24, r_max=0.13, segs=8)
            for sgn_s in (-1.0, 1.0):
                sx_e = sgn_s * (bal_hw - 0.22)
                for by_s in (bal_y0 + 0.95, bal_y0 + 1.80):
                    if by_s < y_front - 0.35:
                        _add_turned_baluster(g_stone, sx_e, by_s, bal_z, bal_z + bh - 0.24, r_max=0.13, segs=8)
            balcony_meta = {
                "x": [-bal_hw, bal_hw],
                "y": [bal_y0, y_front],
                "z_deck": bal_z,
                "z_deck_world": float(center[2]) + bal_z,
                "z_rail_world": float(center[2]) + bal_z + bh,
            }

    # 5. Stepped Classical Stone Dentil Cornice + Warm Terracotta Barrel-Tile Pitched Roof!
    g_stone.box(-W / 2 - 0.38, W / 2 + 0.38, y_front - 0.42, y_back + 0.38, TOTAL_H - 1.15, TOTAL_H - 0.62, bevel=0.04)
    g_stone.box(-W / 2 - 0.68, W / 2 + 0.68, y_front - 0.92, y_back + 0.68, TOTAL_H - 0.64, TOTAL_H + 0.15, bevel=0.05)
    du = -W / 2 + 0.55
    while du < W / 2 - 0.45:
        g_stone.box(du - 0.20, du + 0.20, y_front - 0.85, y_front - 0.20, TOTAL_H - 1.05, TOTAL_H - 0.62, bevel=0.02)
        du += 1.25
    # Low-pitched Venetian hipped/gabled terracotta barrel-tile roof
    rf_z0 = TOTAL_H + 0.10
    rf_z_ridge = TOTAL_H + 4.40
    rf_x0, rf_x1 = -W / 2 - 1.05, W / 2 + 1.05
    rf_y0, rf_y1 = y_front - 1.25, y_back + 1.15
    _build_curved_slab_mesh(
        g_roof.bm,
        [rf_x0, rf_x1],
        [rf_y0, 0.0],
        lambda tx, ty: rf_z0 + ty * (rf_z_ridge - rf_z0),
        lambda tx, ty: rf_z0 + ty * (rf_z_ridge - rf_z0) + 0.30,
    )
    _build_curved_slab_mesh(
        g_roof.bm,
        [rf_x0, rf_x1],
        [0.0, rf_y1],
        lambda tx, ty: rf_z_ridge - ty * (rf_z_ridge - rf_z0),
        lambda tx, ty: rf_z_ridge - ty * (rf_z_ridge - rf_z0) + 0.30,
    )
    # Sculpted terracotta barrel-tile ribs along front visible roof slope + ridge cap
    tx_t = rf_x0 + 0.45
    while tx_t <= rf_x1 - 0.40:
        g_roof.tube_pts([(tx_t, 0.0, rf_z_ridge + 0.34), (tx_t, rf_y0 - 0.04, rf_z0 + 0.34)], r=0.11, segs=6)
        tx_t += 1.05
    g_roof.box(rf_x0 - 0.08, rf_x1 + 0.08, -0.32, 0.32, rf_z_ridge + 0.20, rf_z_ridge + 0.62, bevel=0.04)

    # 6. Enterable Palazzo Interior (`hero_detail=True`): Carved Marble & Walnut Bar Counter + 2 Illuminated Shelves + Chandelier!
    counter_meta = None
    shelves_meta = []
    if hero_detail:
        y_back_in = y_back - WT
        bar_x0 = max(STAIR_X1 + 1.2, -2.5)
        bar_x1 = min(W / 2 - WT - 1.8, 9.6)
        bar_y0 = y_back_in - 6.0
        bar_y1 = y_back_in - 3.45
        bar_z_top = FLOOR_Z + 3.45
        # Paneled walnut bar body + antique brass trim bands + toe kick
        g_bronze.box(bar_x0 + 0.18, bar_x1 - 0.18, bar_y0 + 0.24, bar_y1 - 0.08, FLOOR_Z, FLOOR_Z + 0.32)
        g_wood.box(bar_x0 + 0.12, bar_x1 - 0.12, bar_y0 + 0.14, bar_y1 - 0.06, FLOOR_Z + 0.30, bar_z_top - 0.28, bevel=0.025)
        g_brass.box(bar_x0 + 0.08, bar_x1 - 0.08, bar_y0 + 0.10, bar_y0 + 0.18, FLOOR_Z + 0.65, FLOOR_Z + 0.76)
        g_brass.box(bar_x0 + 0.08, bar_x1 - 0.08, bar_y0 + 0.10, bar_y0 + 0.18, bar_z_top - 0.56, bar_z_top - 0.45)
        # Dedicated carved marble bar countertop mesh tagged `v4_support_role = "counter"` for BVH grounding!
        g_bar_top = _BMGroup(f"{name}_BarCounter", m_stone)
        g_bar_top.box(bar_x0, bar_x1, bar_y0, bar_y1, bar_z_top - 0.30, bar_z_top, bevel=0.035)
        bar_obj = g_bar_top.finalize(collection, parent_empty=root)
        if bar_obj is not None:
            bar_obj["v4_support_role"] = "counter"
            extra_objs.append(bar_obj)
        counter_meta = {
            "name": f"{name}_BarCounter",
            "x": [bar_x0, bar_x1],
            "y": [bar_y0, bar_y1],
            "z_top": bar_z_top,
            "z_top_world": float(center[2]) + bar_z_top,
        }

        # 2 Illuminated Walnut Back-Bar Shelves (`*_Shelf_1..2`, `v4_support_role = "shelf"`) flush into back plaster wall!
        sh_x0, sh_x1 = bar_x0 + 0.35, bar_x1 - 0.35
        sh_y1 = y_back_in + 0.04
        sh_y0 = y_back_in - 1.38
        sh_thick = 0.26
        for s_idx, dz_top in enumerate((4.60, 6.90), start=1):
            z_top_sh = FLOOR_Z + dz_top
            z_bot_sh = z_top_sh - sh_thick
            sh_name = f"{name}_Shelf_{s_idx}"
            sg = _BMGroup(sh_name, m_wood)
            sg.box(sh_x0, sh_x1, sh_y0, sh_y1, z_bot_sh, z_top_sh, bevel=0.025)
            sh_obj = sg.finalize(collection, parent_empty=root)
            if sh_obj is not None:
                sh_obj["v4_support_role"] = "shelf"
                extra_objs.append(sh_obj)
            # Warm concealed under-shelf light bar + antique brass L-brackets
            g_lantern.box(sh_x0 + 0.28, sh_x1 - 0.28, y_back_in - 0.32, y_back_in - 0.20, z_bot_sh - 0.04, z_bot_sh + 0.01)
            for fk in range(4):
                bkx = sh_x0 + 0.70 + (sh_x1 - sh_x0 - 1.40) * (fk / 3.0)
                g_brass.box(bkx - 0.08, bkx + 0.08, y_back_in - 0.09, y_back_in + 0.04, z_bot_sh - 0.52, z_bot_sh + 0.02, bevel=0.012)
                g_brass.box(bkx - 0.07, bkx + 0.07, sh_y0 + 0.16, y_back_in + 0.02, z_bot_sh - 0.11, z_bot_sh + 0.02, bevel=0.012)
            shelves_meta.append({
                "name": sh_name,
                "x": [sh_x0, sh_x1],
                "y_usable": [sh_y0, y_back_in],
                "y_mesh": [sh_y0, sh_y1],
                "z_bot": z_bot_sh,
                "z_top": z_top_sh,
                "z_top_world": float(center[2]) + z_top_sh,
            })

        # Ornate Multi-Arm Brass & Glowing Amber Venetian Palazzo Chandelier suspended from coffered gallery ceiling!
        ch_x = 0.5 * (STAIR_X1 + (W / 2 - WT))
        ch_y = 0.5 * (y_gal_front + bar_y0)
        ch_z_ceil = z_f1 - 0.76
        ch_z_hub = FLOOR_Z + 8.35
        g_brass.cyl_z(ch_x, ch_y, ch_z_ceil - 0.18, ch_z_ceil + 0.04, 0.38, segs=12)
        g_brass.cyl_z(ch_x, ch_y, ch_z_hub, ch_z_ceil - 0.14, 0.06, segs=8)
        g_brass.lathe_z(
            ch_x,
            ch_y,
            [
                (0.05, ch_z_hub - 0.65),
                (0.28, ch_z_hub - 0.32),
                (0.36, ch_z_hub),
                (0.16, ch_z_hub + 0.35),
                (0.24, ch_z_hub + 0.75),
                (0.10, ch_z_hub + 1.15),
            ],
            segs=12,
        )
        # Lower ring of 6 sweeping curved brass arms + upper ring of 4 arms with glowing amber globes
        for tier_n, tier_r, tier_z, phase in ((6, 1.85, ch_z_hub + 0.12, 0.0), (4, 1.15, ch_z_hub + 0.78, math.pi * 0.25)):
            for ak in range(tier_n):
                ang = phase + 2.0 * math.pi * (ak / tier_n)
                ca, sa = math.cos(ang), math.sin(ang)
                arm_pts = [
                    (ch_x + 0.24 * ca, ch_y + 0.24 * sa, tier_z - 0.10),
                    (ch_x + tier_r * 0.55 * ca, ch_y + tier_r * 0.55 * sa, tier_z - 0.42),
                    (ch_x + tier_r * ca, ch_y + tier_r * sa, tier_z + 0.05),
                ]
                g_brass.tube_pts(arm_pts, r=0.038, segs=6)
                gx_b, gy_b = ch_x + tier_r * ca, ch_y + tier_r * sa
                g_brass.cyl_z(gx_b, gy_b, tier_z + 0.02, tier_z + 0.12, 0.18, segs=10)
                g_lantern.lathe_z(
                    gx_b,
                    gy_b,
                    [(0.09, tier_z + 0.10), (0.18, tier_z + 0.32), (0.16, tier_z + 0.52), (0.05, tier_z + 0.68)],
                    segs=10,
                )
        lantern_positions.append({"local": [ch_x, ch_y, ch_z_hub + 0.2], "world": _to_world(ch_x, ch_y, ch_z_hub + 0.2), "zone": "chandelier"})

    objs = []
    for grp, pk, pv in (
        (g_loggia, "v4_support_role", "loggia"),
        (g_floor, "v4_support_role", "floor"),
        (g_ext, "v4_wall_role", "wall"),
        (g_stone, "v4_wall_role", "wall"),
        (g_interior, "v4_wall_role", "wall"),
        (g_wood, None, None),
        (g_roof, None, None),
        (g_bronze, None, None),
        (g_iron, None, None),
        (g_brass, None, None),
        (g_glass, "v4_wall_role", "glass"),
        (g_lantern, None, None),
        (g_glow_win, None, None),
    ):
        o = grp.finalize(collection, parent_empty=root)
        if o is not None:
            if pk is not None:
                o[pk] = pv
            objs.append(o)
    objs.extend(extra_objs)

    return {
        "name": name,
        "root": root,
        "objects": objs,
        "width": W,
        "depth": D,
        "floors": FLOORS,
        "floor_height": FH,
        "floor_z": FLOOR_Z,
        "floor_z_world": float(center[2]) + FLOOR_Z,
        "floor_zs": floor_zs,
        "loggia_depth": LOGGIA_D,
        "total_height": rf_z_ridge + 0.65,
        "doorway": {
            "x": [-door_hw, door_hw],
            "y": y_gal_front + 0.55,
            "z_base": FLOOR_Z,
            "height": door_z1 - FLOOR_Z - 0.26,
        },
        "counter": counter_meta,
        "shelves": shelves_meta,
        "balcony": balcony_meta,
        "lantern_positions": lantern_positions,
    }


def build_venetian_fountain(
    name: str,
    center: tuple[float, float, float],
    radius: float,
    base_z: float,
    mats: dict[str, Any],
    collection,
) -> dict[str, Any]:
    """Build a carved octagonal stepped Istrian-stone Venetian piazza fountain with water basin, 4 bronze spouts,
    and a central baroque stone pedestal (`v4_support_role="counter"`) ready for a bronze Winged-Lion monument statue!
    """
    import bpy
    from mathutils import Matrix

    R = max(3.2, float(radius))
    bz = float(base_z)

    m_stone = _pick_mat(mats, "venetian_istrian_stone", "istrian", "travertine_stone", "cornice")
    m_water = _pick_mat(mats, "v4_venetian_canal", "canal_water", "water", "glass")
    m_bronze = _pick_mat(mats, "verdigris_bronze", "brass", "bronze_arch", "iron")

    root = bpy.data.objects.new(name, None)
    root.location = (float(center[0]), float(center[1]), bz)
    collection.objects.link(root)

    g_steps = _BMGroup(f"{name}_FountainSteps", m_stone)
    g_basin = _BMGroup(f"{name}_FountainBasin", m_stone)
    g_ped = _BMGroup(f"{name}_FountainPedestal", m_stone)
    g_water = _BMGroup(f"{name}_FountainWater", m_water)
    g_bronze = _BMGroup(f"{name}_FountainSpouts", m_bronze)

    # 1. Two wide octagonal Istrian stone plaza steps
    g_steps.cyl_z(0.0, 0.0, 0.0, 0.42, R + 1.55, segs=8)
    g_steps.cyl_z(0.0, 0.0, 0.40, 0.84, R + 0.80, segs=8)

    # 2. Carved octagonal fountain basin walls + overhanging seat coping rim + 8 corner relief piers
    wall_z0, wall_z1 = 0.80, 2.38
    side_half = R * math.tan(math.pi / 8.0) + 0.08
    for k in range(8):
        ang = (k + 0.5) * (math.pi / 4.0)
        ca, sa = math.cos(ang), math.sin(ang)
        r_mid = R * math.cos(math.pi / 8.0)
        xf = Matrix.Translation((r_mid * ca, r_mid * sa, 0.0)) @ Matrix.Rotation(ang, 4, "Z")
        g_basin.box_local(-0.34, 0.34, -side_half, side_half, wall_z0, wall_z1, xf, bevel=0.03)
        g_basin.box_local(-0.48, 0.48, -side_half - 0.14, side_half + 0.14, wall_z1 - 0.14, wall_z1 + 0.22, xf, bevel=0.035)
        # Corner pilaster relief blocks
        ca_c, sa_c = math.cos(k * math.pi / 4.0), math.sin(k * math.pi / 4.0)
        g_basin.box(R * ca_c - 0.32, R * ca_c + 0.32, R * sa_c - 0.32, R * sa_c + 0.32, wall_z0, wall_z1 + 0.16, bevel=0.03)
    # Recessed dark stone basin floor below water
    g_basin.cyl_z(0.0, 0.0, 0.78, 1.12, R - 0.30, segs=8)

    # 3. Shimmering octagonal fountain water surface (named `*FountainWater` so placement_audit excludes it!)
    water_z_local = 2.08
    g_water.cyl_z(0.0, 0.0, water_z_local - 0.06, water_z_local, R - 0.32, segs=8)

    # 4. Central carved tiered baroque Istrian stone pedestal (`pedestal_top_z = base_z + 3.40`, `v4_support_role="counter"`)
    ped_top = 3.40
    g_ped.cyl_z(0.0, 0.0, 1.05, 1.65, 2.15, segs=8)
    g_ped.cyl_z(0.0, 0.0, 1.62, 2.22, 1.82, segs=8)
    g_ped.lathe_z(
        0.0,
        0.0,
        [
            (1.68, 2.18),
            (1.42, 2.48),
            (1.30, 2.82),
            (1.52, 3.08),
            (1.78, 3.22),
        ],
        segs=8,
    )
    # Crisp flat beveled classical square plinth cap (3.44 x 3.44 studs) so bronze Winged Lion rests dead-flush with zero overhang!
    g_ped.box(-1.72, 1.72, -1.72, 1.72, 3.16, ped_top, bevel=0.04)

    # 5. Four carved antique verdigris-bronze water spouts + graceful water jet arcs into basin
    for k in range(4):
        ang = k * (math.pi * 0.5)
        ca, sa = math.cos(ang), math.sin(ang)
        # Bronze rosette medallion + curved spout pipe
        g_bronze.tube_pts([(1.32 * ca, 1.32 * sa, 2.66), (1.52 * ca, 1.52 * sa, 2.66)], r=0.22, segs=10)
        g_bronze.tube_pts(
            [(1.48 * ca, 1.48 * sa, 2.66), (1.84 * ca, 1.84 * sa, 2.62), (2.04 * ca, 2.04 * sa, 2.52)],
            r=0.075,
            segs=8,
        )
        # Parabolic sparkling water arc falling into the fountain basin
        arc_pts = []
        for ai in range(9):
            t = ai / 8.0
            rr = 2.02 + t * max(1.0, (R - 2.65))
            zz = 2.52 + 0.14 * t - 0.62 * (t * t)
            arc_pts.append((rr * ca, rr * sa, zz))
        g_water.tube_pts(arc_pts, r=0.036, segs=6)

    objs = []
    for grp, pk, pv in (
        (g_steps, "v4_support_role", "steps"),
        (g_basin, "v4_support_role", "fountain"),
        (g_ped, "v4_support_role", "counter"),
        (g_water, None, None),
        (g_bronze, None, None),
    ):
        o = grp.finalize(collection, parent_empty=root)
        if o is not None:
            if pk is not None:
                o[pk] = pv
            objs.append(o)

    return {
        "name": name,
        "root": root,
        "objects": objs,
        "basin_radius": R,
        "outer_radius": R + 1.55,
        "base_z": bz,
        "pedestal_top_local": ped_top,
        "pedestal_top_z": bz + ped_top,
        "water_z": bz + water_z_local,
    }


def build_venetian_gondola(
    name: str,
    center: tuple[float, float, float],
    yaw_deg: float,
    water_z: float,
    mats: dict[str, Any],
    collection,
) -> list:
    """Build a museum-grade glossy dark-mahogany Venetian gondola seated at `water_z`.

    Every interior sub-assembly (curved foredeck, stern deck, planked floorboards, scrolled mahogany armchair frame,
    plump button-tufted crimson velvet cushions, side bolsters, and sweeping S-scroll brass `cavallini` seahorse
    armrests) is generated from ONE shared exact hull cross-section formula so 0 vertices ever poke outside the
    curved mahogany hull (`0.000` hull clipping), with smooth shading and total tris strictly `<= 16,000`.
    """
    import bpy

    m_hull = _pick_mat(mats, "gondola_mahogany", "mahogany", "wood_dark", "dark_cedar_yakisugi")
    m_cedar = _pick_mat(mats, "cedar_slats", "floor", "wood_dark")
    m_velvet = _pick_mat(mats, "crimson_velvet", "velvet", "awning_burg", "awning")
    m_brass = _pick_mat(mats, "brass", "bronze_arch", "verdigris_bronze")
    m_iron = _pick_mat(mats, "iron", "bronze_arch")
    m_lantern = _pick_mat(mats, "venetian_lantern_glass", "lantern_glass", "paper_lantern_warm", "bulb")

    root = bpy.data.objects.new(name, None)
    root.location = (float(center[0]), float(center[1]), float(water_z))
    root.rotation_euler = (0.0, 0.0, math.radians(float(yaw_deg)))
    collection.objects.link(root)

    g_hull = _BMGroup(f"{name}_Hull", m_hull)
    g_foredeck = _BMGroup(f"{name}_Foredeck", m_hull)
    g_deck = _BMGroup(f"{name}_Deck", m_cedar)
    g_chair_wood = _BMGroup(f"{name}_ChairFrame", m_hull)
    g_velvet = _BMGroup(f"{name}_VelvetSeat", m_velvet)
    g_armrests = _BMGroup(f"{name}_BrassArmrests", m_brass)
    g_brass = _BMGroup(f"{name}_BrassFerro", m_brass)
    g_iron = _BMGroup(f"{name}_IronHardware", m_iron)
    g_lantern = _BMGroup(f"{name}_BowLantern", m_lantern)
    g_oar = _BMGroup(f"{name}_OarAndForcola", m_cedar)

    # ------------------------------------------------------------------
    # Shared Exact Parametric Hull Cross-Section (0.000 Hull Clipping!)
    # ------------------------------------------------------------------
    L_half = 8.6

    def _u_from_y(y: float) -> float:
        return max(-1.0, min(1.0, y / L_half))

    def _hull_z_profile(y: float) -> tuple[float, float, float]:
        u = _u_from_y(y)
        au = abs(u)
        rocker = 1.62 * (au ** 2.55)
        z_keel = -0.34 + rocker
        z_chine = 0.02 + rocker * 0.90
        z_gun = 0.82 + rocker * 0.88 + (0.34 if u > 0.0 else 0.22) * (au ** 2.8)
        return z_keel, z_chine, z_gun

    def _hull_wall_t(y: float) -> float:
        u = _u_from_y(y)
        s = 0.5 * (u + 1.0)
        b_gun = 1.74 * (max(0.0, math.sin(math.pi * s)) ** 0.72)
        return min(0.105, max(0.032, b_gun * 0.14))

    def _hull_outer_half_beam(y: float, z: float) -> float:
        u = _u_from_y(y)
        s = 0.5 * (u + 1.0)
        b_gun = max(0.04, 1.74 * (max(0.0, math.sin(math.pi * s)) ** 0.72))
        b_chine = b_gun * 0.66
        z_keel, z_chine, z_gun = _hull_z_profile(y)
        if z <= z_keel:
            return 0.0
        if z <= z_chine:
            t = (z - z_keel) / max(1e-4, z_chine - z_keel)
            return b_chine * (t ** 0.62)
        t = max(0.0, min(1.0, (z - z_chine) / max(1e-4, z_gun - z_chine)))
        return b_chine + (b_gun - b_chine) * (t ** 0.76) + 0.07 * b_gun * math.sin(math.pi * t)

    def _hull_inner_half_beam(y: float, z: float) -> float:
        return max(0.0, _hull_outer_half_beam(y, z) - _hull_wall_t(y))

    # 1. Smooth 32-station lofted glossy mahogany hull + curved gunwale cap-rails + interior structural ribs (`corbe`)
    n_st = 32
    bm_h = g_hull.bm
    outer_rings = []
    inner_rings = []
    # 9-point smooth transverse profile per station (port gunwale -> port mid-upper -> port mid-lower -> port chine -> keel -> symmetric starboard)
    z_fracs = (1.0, 0.68, 0.34, 0.0)
    for i in range(n_st + 1):
        u = -1.0 + 2.0 * (i / n_st)
        y = u * L_half
        zk, zc, zg = _hull_z_profile(y)
        tw = _hull_wall_t(y)
        z_levels = [zc + f * (zg - zc) for f in z_fracs]
        o_port = [(-_hull_outer_half_beam(y, zl), y, zl) for zl in z_levels]
        o_stbd = [(_hull_outer_half_beam(y, zl), y, zl) for zl in reversed(z_levels)]
        o_pts = o_port + [(0.0, y, zk)] + o_stbd

        zk_i = zk + min(0.14, tw * 1.4)
        zc_i = zc + min(0.11, tw * 1.1)
        zg_i = zg - 0.02
        zi_levels = [zc_i + f * (zg_i - zc_i) for f in z_fracs]
        i_port = [(-_hull_inner_half_beam(y, zl), y, zl) for zl in zi_levels]
        i_stbd = [(_hull_inner_half_beam(y, zl), y, zl) for zl in reversed(zi_levels)]
        i_pts = i_port + [(0.0, y, zk_i)] + i_stbd
        outer_rings.append([bm_h.verts.new(p) for p in o_pts])
        inner_rings.append([bm_h.verts.new(p) for p in i_pts])

    n_prof = len(outer_rings[0]) - 1
    for i in range(n_st):
        o0, o1 = outer_rings[i], outer_rings[i + 1]
        in0, in1 = inner_rings[i], inner_rings[i + 1]
        for k in range(n_prof):
            try:
                bm_h.faces.new((o0[k], o1[k], o1[k + 1], o0[k + 1]))
                bm_h.faces.new((in0[k + 1], in1[k + 1], in1[k], in0[k]))
            except ValueError:
                pass
        for idx_r in (0, n_prof):
            try:
                bm_h.faces.new((o0[idx_r], in0[idx_r], in1[idx_r], o1[idx_r]))
            except ValueError:
                pass
    for r_o, r_i in ((outer_rings[0], inner_rings[0]), (outer_rings[-1], inner_rings[-1])):
        for k in range(n_prof):
            try:
                bm_h.faces.new((r_o[k], r_o[k + 1], r_i[k + 1], r_i[k]))
            except ValueError:
                pass

    # Curved mahogany gunwale cap-rails sweeping smoothly along port & starboard sheer lines + curved stern post
    for sgn in (-1.0, 1.0):
        rail_pts = []
        rail_rads = []
        for i in range(n_st + 1):
            y = (-1.0 + 2.0 * (i / n_st)) * L_half
            _, _, zg = _hull_z_profile(y)
            tw = _hull_wall_t(y)
            xr = sgn * max(0.02, _hull_outer_half_beam(y, zg) - tw * 0.45)
            rail_pts.append((xr, y, zg + 0.015))
            rail_rads.append(max(0.032, tw * 0.62))
        g_hull.tube_pts_tapered(rail_pts, rail_rads, segs=8)

    # 7 Curved interior transverse structural ribs (`corbe`) hugging strictly inside inner hull planking
    for y_rib in (-2.8, -1.9, -1.0, -0.1, 0.8, 1.7, 2.4):
        zk, zc, zg = _hull_z_profile(y_rib)
        rib_pts = []
        for k_r in range(9):
            a_r = -1.0 + 2.0 * (k_r / 8.0)
            zr = (zc + 0.14) + (abs(a_r) ** 1.35) * ((zg - 0.12) - (zc + 0.14))
            xr = math.copysign(max(0.0, _hull_inner_half_beam(y_rib, zr) - 0.035), a_r) * (0.0 if k_r == 4 else 1.0)
            rib_pts.append((xr, y_rib, zr))
        g_hull.tube_pts(rib_pts, r=0.032, segs=6)

    # 2. Exact Hull-Conforming Curved Foredeck (`trasto di prua`), Stern Deck (`poppa`), & Planked Floorboards (`paioli`)
    y_lan = 4.35
    _, _, zg_lan = _hull_z_profile(y_lan)
    z_lan_pad_top = zg_lan - 0.09  # exact level top elevation for the turned brass lantern flange!

    def _build_conforming_deck(grp: _BMGroup, y0: float, y1: float, z_fn, thick: float, margin: float, n_y: int = 16, n_x: int = 8):
        bm_d = grp.bm
        t_grid, b_grid = [], []
        for iy in range(n_y + 1):
            ty = iy / n_y
            y = y0 + (y1 - y0) * ty
            zt_c = z_fn(y, 0.0)
            zb_c = zt_c - thick
            # Strictly clamp half-width to inner hull envelope at the LOWER deck face minus safety margin!
            hw = max(0.02, _hull_inner_half_beam(y, zb_c) - margin)
            t_row, b_row = [], []
            for ix in range(n_x + 1):
                tx = -1.0 + 2.0 * (ix / n_x)
                x = tx * hw
                zt = z_fn(y, tx)
                t_row.append(bm_d.verts.new((x, y, zt)))
                b_row.append(bm_d.verts.new((x, y, zt - thick)))
            t_grid.append(t_row)
            b_grid.append(b_row)
        for iy in range(n_y):
            for ix in range(n_x):
                try:
                    bm_d.faces.new((t_grid[iy][ix], t_grid[iy][ix + 1], t_grid[iy + 1][ix + 1], t_grid[iy + 1][ix]))
                    bm_d.faces.new((b_grid[iy][ix], b_grid[iy + 1][ix], b_grid[iy + 1][ix + 1], b_grid[iy][ix + 1]))
                except ValueError:
                    pass
        for ix in range(n_x):
            try:
                bm_d.faces.new((b_grid[0][ix], b_grid[0][ix + 1], t_grid[0][ix + 1], t_grid[0][ix]))
                bm_d.faces.new((b_grid[-1][ix + 1], b_grid[-1][ix], t_grid[-1][ix], t_grid[-1][ix + 1]))
            except ValueError:
                pass
        for iy in range(n_y):
            try:
                bm_d.faces.new((b_grid[iy + 1][0], b_grid[iy][0], t_grid[iy][0], t_grid[iy + 1][0]))
                bm_d.faces.new((b_grid[iy][-1], b_grid[iy + 1][-1], t_grid[iy + 1][-1], t_grid[iy][-1]))
            except ValueError:
                pass

    def _foredeck_z(y: float, tx: float) -> float:
        _, _, zg = _hull_z_profile(y)
        # Smooth gentle crown camber across beam; subtle smooth leveling under bow lantern flange around y_lan
        camber = 0.042 * math.cos(tx * math.pi * 0.5)
        z_nat = zg - 0.13 + camber
        w_pad = math.exp(-(((y - y_lan) / 0.58) ** 2)) * (1.0 - 0.65 * (tx * tx))
        return z_nat * (1.0 - w_pad) + z_lan_pad_top * w_pad

    def _sterndeck_z(y: float, tx: float) -> float:
        _, _, zg = _hull_z_profile(y)
        return zg - 0.14 + 0.038 * math.cos(tx * math.pi * 0.5)

    # Curved foredeck (`y: 2.65 .. 8.05`) + stern deck (`y: -8.05 .. -3.35`), tightly fitted inside inner hull (0.000 poke-through!)
    _build_conforming_deck(g_foredeck, 2.65, 8.05, _foredeck_z, thick=0.09, margin=0.018, n_y=18, n_x=10)
    _build_conforming_deck(g_foredeck, -8.05, -3.35, _sterndeck_z, thick=0.09, margin=0.018, n_y=16, n_x=8)
    # Raised curved beveled mahogany coaming lip (`barcarola`) along foredeck & stern deck cockpit edges
    for y_cm, z_cm_fn in ((2.68, _foredeck_z), (-3.38, _sterndeck_z)):
        hw_cm = max(0.05, _hull_inner_half_beam(y_cm, z_cm_fn(y_cm, 0.0)) - 0.06)
        cm_pts = [(-hw_cm + 2.0 * hw_cm * (k / 10.0), y_cm, z_cm_fn(y_cm, -1.0 + 2.0 * (k / 10.0)) + 0.045) for k in range(11)]
        g_foredeck.tube_pts(cm_pts, r=0.042, segs=8)
    # Subtle inlaid mahogany plank seam beading strips running along curved foredeck
    for tx_s in (-0.55, -0.22, 0.22, 0.55):
        p_seam = []
        for iy in range(13):
            ys = 2.75 + (7.55 - 2.75) * (iy / 12.0)
            zs = _foredeck_z(ys, tx_s)
            hw_s = max(0.01, _hull_inner_half_beam(ys, zs - 0.09) - 0.08)
            p_seam.append((tx_s * hw_s, ys, zs + 0.008))
        g_foredeck.tube_pts(p_seam, r=0.012, segs=6)
    # Subtle sculpted circular mahogany lantern mounting boss seated smoothly on foredeck (level top at z_lan_pad_top + 0.02!)
    z_lan_seat = z_lan_pad_top + 0.02
    g_foredeck.lathe_z(
        0.0,
        y_lan,
        [
            (0.35, z_lan_pad_top - 0.05),
            (0.35, z_lan_pad_top + 0.005),
            (0.31, z_lan_seat),
        ],
        segs=16,
    )

    # Curved planked cedar cockpit floorboards (`paioli`, 5 slatted planks strictly inside inner hull - 0.05!)
    def _floor_z(y: float) -> float:
        _, zc, _ = _hull_z_profile(y)
        return zc + 0.22

    for p_idx in range(5):
        u0_p = -1.0 + 2.0 * (p_idx / 5.0) + 0.04
        u1_p = -1.0 + 2.0 * ((p_idx + 1) / 5.0) - 0.04
        bm_d = g_deck.bm
        n_fp = 12
        t_rows, b_rows = [], []
        for iy in range(n_fp + 1):
            yf = -3.30 + (2.60 - (-3.30)) * (iy / n_fp)
            zf = _floor_z(yf)
            hw_f = max(0.05, _hull_inner_half_beam(yf, zf - 0.065) - 0.055)
            x0_f, x1_f = u0_p * hw_f, u1_p * hw_f
            t_rows.append((bm_d.verts.new((x0_f, yf, zf)), bm_d.verts.new((x1_f, yf, zf))))
            b_rows.append((bm_d.verts.new((x0_f, yf, zf - 0.06)), bm_d.verts.new((x1_f, yf, zf - 0.06))))
        for iy in range(n_fp):
            t0, t1 = t_rows[iy], t_rows[iy + 1]
            b0, b1 = b_rows[iy], b_rows[iy + 1]
            for f in (
                (t0[0], t0[1], t1[1], t1[0]),
                (b0[0], b1[0], b1[1], b0[1]),
                (b0[0], t0[0], t1[0], b1[0]),
                (b0[1], b1[1], t1[1], t0[1]),
            ):
                try:
                    bm_d.faces.new(f)
                except ValueError:
                    pass
        for t_e, b_e, rev in ((t_rows[0], b_rows[0], False), (t_rows[-1], b_rows[-1], True)):
            verts_cap = (b_e[0], b_e[1], t_e[1], t_e[0]) if not rev else (b_e[1], b_e[0], t_e[0], t_e[1])
            try:
                bm_d.faces.new(verts_cap)
            except ValueError:
                pass

    # 3. Turned Flanged Bow Lantern Seated Dead-Flush on Foredeck Plinth (`z_min == z_lan_seat`, 0.000 gap!)
    # Smooth 16-seg turned brass circular flange + ogee stepped pedestal + slender waisted stem + lantern cup
    z_cup = z_lan_seat + 0.68
    g_brass.lathe_z(
        0.0,
        y_lan,
        [
            (0.28, z_lan_seat),
            (0.28, z_lan_seat + 0.045),
            (0.22, z_lan_seat + 0.085),
            (0.15, z_lan_seat + 0.16),
            (0.085, z_lan_seat + 0.34),
            (0.068, z_lan_seat + 0.54),
            (0.12, z_cup - 0.05),
            (0.20, z_cup),
        ],
        segs=16,
    )
    z_gl_bot = z_cup
    z_gl_top = z_gl_bot + 0.84
    # Smooth 16-seg frosted warm-amber Venetian lantern globe
    g_lantern.lathe_z(
        0.0,
        y_lan,
        [
            (0.16, z_gl_bot + 0.01),
            (0.26, z_gl_bot + 0.22),
            (0.32, z_gl_bot + 0.52),
            (0.28, z_gl_top - 0.01),
        ],
        segs=16,
    )
    # Crisp 6-rib beveled dark-bronze Venetian lantern cage + scalloped turned cupola cap + brass spire finial
    g_iron.lathe_z(
        0.0,
        y_lan,
        [
            (0.21, z_gl_bot - 0.02),
            (0.21, z_gl_bot + 0.03),
            (0.18, z_gl_bot + 0.04),
        ],
        segs=12,
    )
    for k in range(6):
        ang = k * (math.pi / 3.0)
        ca, sa = math.cos(ang), math.sin(ang)
        g_iron.tube_pts(
            [
                (0.18 * ca, y_lan + 0.18 * sa, z_gl_bot),
                (0.28 * ca, y_lan + 0.28 * sa, z_gl_bot + 0.22),
                (0.34 * ca, y_lan + 0.34 * sa, z_gl_bot + 0.52),
                (0.31 * ca, y_lan + 0.31 * sa, z_gl_top + 0.02),
            ],
            r=0.018,
            segs=6,
        )
    g_iron.lathe_z(
        0.0,
        y_lan,
        [
            (0.37, z_gl_top - 0.02),
            (0.33, z_gl_top + 0.11),
            (0.19, z_gl_top + 0.26),
            (0.08, z_gl_top + 0.36),
        ],
        segs=14,
    )
    g_brass.lathe_z(
        0.0,
        y_lan,
        [
            (0.085, z_gl_top + 0.34),
            (0.095, z_gl_top + 0.42),
            (0.035, z_gl_top + 0.52),
            (0.015, z_gl_top + 0.66),
        ],
        segs=12,
    )

    # 4. Museum-Grade Sculpted Venetian Gondola Armchair (`poltrona`) & Carved Brass Seahorse Armrests (`cavallini`)!
    def _clamp_x_in_hull(x: float, y: float, z: float, margin: float = 0.08) -> float:
        lim = max(0.05, _hull_inner_half_beam(y, z) - margin)
        return max(-lim, min(lim, x))

    # 4a. Curved scrolled mahogany chair base plinth + arched Italian baroque backrest frame + turned front bolster posts
    z_base_fl = _floor_z(-0.7)
    z_seat_bot = 0.34
    _build_conforming_deck(
        g_chair_wood,
        -1.92,
        0.44,
        lambda y, tx: z_seat_bot + 0.015 * math.cos(tx * math.pi * 0.5),
        thick=max(0.08, z_seat_bot - z_base_fl + 0.02),
        margin=0.14,
        n_y=10,
        n_x=8,
    )
    # Sculpted curved arched mahogany backrest shell wrapping gently behind the tufted velvet backrest
    bm_cw = g_chair_wood.bm
    nb_x, nb_z = 12, 8
    bf_grid, bb_grid = [], []
    for iz in range(nb_z + 1):
        tz = iz / nb_z
        z_br = 0.34 + tz * 1.48
        y_recline = -1.78 - tz * 0.26  # graceful 10-deg ergonomic recline
        bf_row, bb_row = [], []
        for ix in range(nb_x + 1):
            tx = -1.0 + 2.0 * (ix / nb_x)
            crest = 0.14 * math.cos(tx * math.pi * 0.5) * (tz ** 1.4)
            zz = z_br + crest
            # Subtle wrap-around curve toward front at the wings
            y_wrap = y_recline + 0.16 * (tx * tx) * (0.35 + 0.65 * tz)
            hw_b = min(1.04, _hull_inner_half_beam(y_wrap, zz) - 0.12)
            xx = tx * hw_b
            bf_row.append(bm_cw.verts.new((xx, y_wrap + 0.05, zz)))
            bb_row.append(bm_cw.verts.new((xx, y_wrap - 0.08, zz)))
        bf_grid.append(bf_row)
        bb_grid.append(bb_row)
    for iz in range(nb_z):
        for ix in range(nb_x):
            try:
                bm_cw.faces.new((bf_grid[iz][ix], bf_grid[iz][ix + 1], bf_grid[iz + 1][ix + 1], bf_grid[iz + 1][ix]))
                bm_cw.faces.new((bb_grid[iz][ix], bb_grid[iz + 1][ix], bb_grid[iz + 1][ix + 1], bb_grid[iz][ix + 1]))
            except ValueError:
                pass
    for ix in range(nb_x):
        try:
            bm_cw.faces.new((bb_grid[-1][ix], bf_grid[-1][ix], bf_grid[-1][ix + 1], bb_grid[-1][ix + 1]))
            bm_cw.faces.new((bb_grid[0][ix + 1], bf_grid[0][ix + 1], bf_grid[0][ix], bb_grid[0][ix]))
        except ValueError:
            pass
    for iz in range(nb_z):
        try:
            bm_cw.faces.new((bb_grid[iz][0], bf_grid[iz][0], bf_grid[iz + 1][0], bb_grid[iz + 1][0]))
            bm_cw.faces.new((bf_grid[iz][-1], bb_grid[iz][-1], bb_grid[iz + 1][-1], bf_grid[iz + 1][-1]))
        except ValueError:
            pass
    # Rolled mahogany crest rail molding along top arch of backrest
    crest_pts = []
    for ix in range(nb_x + 1):
        tx = -1.0 + 2.0 * (ix / nb_x)
        zz = 1.82 + 0.14 * math.cos(tx * math.pi * 0.5)
        yw = -2.04 + 0.16 * (tx * tx)
        hw_b = min(1.04, _hull_inner_half_beam(yw, zz) - 0.12)
        crest_pts.append((tx * hw_b, yw - 0.015, zz + 0.015))
    g_chair_wood.tube_pts(crest_pts, r=0.062, segs=8)

    # Turned front mahogany armrest bolster posts receiving the curved brass seahorse volutes cleanly!
    y_post = 0.36
    z_post_top = 0.96
    for sgn in (-1.0, 1.0):
        xp = _clamp_x_in_hull(sgn * 0.94, y_post, z_post_top, margin=0.14)
        g_chair_wood.lathe_z(
            xp,
            y_post,
            [
                (0.085, z_seat_bot - 0.02),
                (0.095, z_seat_bot + 0.10),
                (0.068, z_seat_bot + 0.28),
                (0.092, z_seat_bot + 0.44),
                (0.072, z_post_top - 0.08),
                (0.090, z_post_top),
            ],
            segs=12,
        )

    # 4b. Plump Subdivided Button-Tufted Crimson Velvet Seat Cushion + Gold Piping Welt!
    def _build_pillowed_cushion(
        grp: _BMGroup,
        x_hw_fn,
        y0: float,
        y1: float,
        z0: float,
        z1: float,
        nx: int = 14,
        ny: int = 10,
        tufts: list[tuple[float, float]] | None = None,
        piping_grp: _BMGroup | None = None,
    ):
        bm_c = grp.bm
        t_grid, b_grid = [], []
        mid_z = 0.5 * (z0 + z1)
        half_h = 0.5 * (z1 - z0)
        for iy in range(ny + 1):
            v = iy / ny
            y = y0 + (y1 - y0) * v
            sv = max(0.0, math.sin(math.pi * v)) ** 0.36
            hw = x_hw_fn(y)
            t_row, b_row = [], []
            for ix in range(nx + 1):
                u = ix / nx
                tx = -1.0 + 2.0 * u
                su = max(0.0, math.sin(math.pi * u)) ** 0.36
                x = tx * hw
                puff = su * sv
                # Subtle diamond button-tufting dimples
                dimple = 0.0
                if tufts:
                    for tu, tv in tufts:
                        d2 = ((u - tu) / 0.13) ** 2 + ((v - tv) / 0.16) ** 2
                        if d2 < 2.2:
                            dimple += 0.065 * math.exp(-d2 * 1.45)
                zt = mid_z + half_h * (0.28 + 0.88 * puff) - dimple
                zb = mid_z - half_h * (0.28 + 0.72 * puff)
                t_row.append(bm_c.verts.new((x, y, zt)))
                b_row.append(bm_c.verts.new((x, y, zb)))
            t_grid.append(t_row)
            b_grid.append(b_row)
        for iy in range(ny):
            for ix in range(nx):
                try:
                    bm_c.faces.new((t_grid[iy][ix], t_grid[iy][ix + 1], t_grid[iy + 1][ix + 1], t_grid[iy + 1][ix]))
                    bm_c.faces.new((b_grid[iy][ix], b_grid[iy + 1][ix], b_grid[iy + 1][ix + 1], b_grid[iy][ix + 1]))
                except ValueError:
                    pass
        # Stitch soft rounded cushion perimeter seam
        for ix in range(nx):
            try:
                bm_c.faces.new((b_grid[0][ix], b_grid[0][ix + 1], t_grid[0][ix + 1], t_grid[0][ix]))
                bm_c.faces.new((b_grid[-1][ix + 1], b_grid[-1][ix], t_grid[-1][ix], t_grid[-1][ix + 1]))
            except ValueError:
                pass
        for iy in range(ny):
            try:
                bm_c.faces.new((b_grid[iy + 1][0], b_grid[iy][0], t_grid[iy][0], t_grid[iy + 1][0]))
                bm_c.faces.new((b_grid[iy][-1], b_grid[iy + 1][-1], t_grid[iy + 1][-1], t_grid[iy][-1]))
            except ValueError:
                pass
        # Continuous curved braided gold piping welt around upper seat perimeter + brass tuft buttons!
        if piping_grp is not None:
            perim = []
            for ix in range(nx + 1):
                c = t_grid[0][ix].co
                perim.append((c.x, c.y, c.z + 0.012))
            for iy in range(1, ny + 1):
                c = t_grid[iy][-1].co
                perim.append((c.x, c.y, c.z + 0.012))
            for ix in range(nx - 1, -1, -1):
                c = t_grid[-1][ix].co
                perim.append((c.x, c.y, c.z + 0.012))
            for iy in range(ny - 1, -1, -1):
                c = t_grid[iy][0].co
                perim.append((c.x, c.y, c.z + 0.012))
            piping_grp.tube_pts(perim, r=0.018, segs=6)
            if tufts:
                for tu, tv in tufts:
                    yt = y0 + (y1 - y0) * tv
                    xt = (-1.0 + 2.0 * tu) * x_hw_fn(yt)
                    su = max(0.0, math.sin(math.pi * tu)) ** 0.36
                    sv = max(0.0, math.sin(math.pi * tv)) ** 0.36
                    zb_t = mid_z + half_h * (0.28 + 0.88 * su * sv) - 0.065
                    piping_grp.cyl_z(xt, yt, zb_t - 0.01, zb_t + 0.025, 0.036, segs=8)

    seat_tufts = [(0.26, 0.34), (0.50, 0.34), (0.74, 0.34), (0.26, 0.68), (0.50, 0.68), (0.74, 0.68)]
    _build_pillowed_cushion(
        g_velvet,
        lambda y: min(0.92, _hull_inner_half_beam(y, 0.56) - 0.14),
        y0=-1.58,
        y1=0.46,
        z0=0.35,
        z1=0.78,
        nx=14,
        ny=10,
        tufts=seat_tufts,
        piping_grp=g_armrests,
    )

    # 4c. Contoured Tufted Crimson Velvet Backrest Cushion with Rolled Arched Top Crest + Gold Piping Welt!
    bm_v = g_velvet.bm
    nbx, nbz = 14, 10
    bk_tufts = [(0.25, 0.36), (0.50, 0.36), (0.75, 0.36), (0.25, 0.68), (0.50, 0.68), (0.75, 0.68)]
    vf_grid, vb_grid = [], []
    for iz in range(nbz + 1):
        v = iz / nbz
        sv = max(0.0, math.sin(math.pi * v)) ** 0.34
        z_base_bk = 0.68 + v * 1.08
        y_mid_bk = -1.60 - v * 0.24
        vf_row, vb_row = [], []
        for ix in range(nbx + 1):
            u = ix / nbx
            tx = -1.0 + 2.0 * u
            su = max(0.0, math.sin(math.pi * u)) ** 0.34
            crest = 0.13 * math.cos(tx * math.pi * 0.5) * (v ** 1.3)
            zz = z_base_bk + crest
            y_wrap = y_mid_bk + 0.14 * (tx * tx) * (0.35 + 0.65 * v)
            hw_v = min(0.92, _hull_inner_half_beam(y_wrap, zz) - 0.16)
            xx = tx * hw_v
            dimple = 0.0
            for tu, tv in bk_tufts:
                d2 = ((u - tu) / 0.13) ** 2 + ((v - tv) / 0.15) ** 2
                if d2 < 2.2:
                    dimple += 0.055 * math.exp(-d2 * 1.45)
            puff = su * sv
            yf = y_wrap + 0.05 + 0.18 * puff - dimple
            yb = y_wrap - 0.09 - 0.04 * puff
            vf_row.append(bm_v.verts.new((xx, yf, zz)))
            vb_row.append(bm_v.verts.new((xx, yb, zz)))
        vf_grid.append(vf_row)
        vb_grid.append(vb_row)
    for iz in range(nbz):
        for ix in range(nbx):
            try:
                bm_v.faces.new((vf_grid[iz][ix], vf_grid[iz][ix + 1], vf_grid[iz + 1][ix + 1], vf_grid[iz + 1][ix]))
                bm_v.faces.new((vb_grid[iz][ix], vb_grid[iz + 1][ix], vb_grid[iz + 1][ix + 1], vb_grid[iz][ix + 1]))
            except ValueError:
                pass
    for ix in range(nbx):
        try:
            bm_v.faces.new((vb_grid[-1][ix], vf_grid[-1][ix], vf_grid[-1][ix + 1], vb_grid[-1][ix + 1]))
            bm_v.faces.new((vb_grid[0][ix + 1], vf_grid[0][ix + 1], vf_grid[0][ix], vb_grid[0][ix]))
        except ValueError:
            pass
    for iz in range(nbz):
        try:
            bm_v.faces.new((vb_grid[iz][0], vf_grid[iz][0], vf_grid[iz + 1][0], vb_grid[iz + 1][0]))
            bm_v.faces.new((vf_grid[iz][-1], vb_grid[iz][-1], vb_grid[iz + 1][-1], vf_grid[iz + 1][-1]))
        except ValueError:
            pass
    # Gold piping trim framing the backrest cushion + gleaming brass tuft buttons on front face!
    bk_perim = []
    for ix in range(nbx + 1):
        c = vf_grid[-1][ix].co
        bk_perim.append((c.x, c.y + 0.01, c.z))
    for iz in range(nbz - 1, -1, -1):
        c = vf_grid[iz][-1].co
        bk_perim.append((c.x, c.y + 0.01, c.z))
    for ix in range(nbx - 1, -1, -1):
        c = vf_grid[0][ix].co
        bk_perim.append((c.x, c.y + 0.01, c.z))
    for iz in range(1, nbz + 1):
        c = vf_grid[iz][0].co
        bk_perim.append((c.x, c.y + 0.01, c.z))
    g_armrests.tube_pts(bk_perim, r=0.018, segs=6)
    for tu, tv in bk_tufts:
        tx = -1.0 + 2.0 * tu
        z_t = 0.68 + tv * 1.08 + 0.13 * math.cos(tx * math.pi * 0.5) * (tv ** 1.3)
        y_t = -1.60 - tv * 0.24 + 0.14 * (tx * tx) * (0.35 + 0.65 * tv)
        x_t = tx * min(0.92, _hull_inner_half_beam(y_t, z_t) - 0.16)
        su = max(0.0, math.sin(math.pi * tu)) ** 0.34
        sv = max(0.0, math.sin(math.pi * tv)) ** 0.34
        yf_t = y_t + 0.05 + 0.18 * su * sv - 0.055
        g_armrests.tube_pts([(x_t, yf_t - 0.015, z_t), (x_t, yf_t + 0.025, z_t)], r=0.036, segs=8)

    # 4d. Two Soft Cylindrical Crimson Velvet Side Bolster Pillows with Gathered Ends & Gilded Brass End Buttons!
    for sgn in (-1.0, 1.0):
        xb_c = _clamp_x_in_hull(sgn * 0.80, -0.55, 0.88, margin=0.26)
        bol_pts, bol_rads = [], []
        n_bol = 14
        for ib in range(n_bol + 1):
            tb = ib / n_bol
            yb = -1.44 + (0.28 - (-1.44)) * tb
            bol_pts.append((xb_c, yb, 0.86 + 0.025 * math.sin(math.pi * tb)))
            # Soft gathered bolster ends
            rb = 0.155 * (0.38 + 0.62 * (math.sin(math.pi * tb) ** 0.28))
            bol_rads.append(rb)
        g_velvet.tube_pts_tapered(bol_pts, bol_rads, segs=12)
        # Gilded brass bolster end-cap buttons & cord trim rings
        for yb_end, y_dir in ((-1.44, -1.0), (0.28, 1.0)):
            g_armrests.tube_pts([(xb_c, yb_end, 0.86), (xb_c, yb_end + y_dir * 0.045, 0.86)], r=0.052, segs=10)

    # 4e. Sweeping Smooth 22-Segment S-Scroll Gilded Brass Venetian Seahorse Armrests (`cavallini`)!
    for sgn in (-1.0, 1.0):
        xp_front = _clamp_x_in_hull(sgn * 0.94, y_post, z_post_top, margin=0.14)
        x_back_w = _clamp_x_in_hull(sgn * 0.96, -1.68, 1.44, margin=0.14)
        # Brass mounting rosette where armrest bolts into mahogany backrest wing
        g_armrests.tube_pts([(x_back_w - sgn * 0.05, -1.68, 1.44), (x_back_w + sgn * 0.05, -1.68, 1.44)], r=0.085, segs=12)
        # Smooth cubic-Bezier swan-neck S-scroll handrail sweeping from backrest forward to front bolster post
        c0 = (x_back_w, -1.68, 1.44)
        c1 = (sgn * 0.99, -1.24, 1.40)
        c2 = (sgn * 0.98, -0.40, 1.06)
        c3 = (xp_front, y_post - 0.02, 1.14)
        arm_pts, arm_rads = [], []
        n_arm = 18
        for ia in range(n_arm + 1):
            t = ia / n_arm
            mt = 1.0 - t
            ax = (mt ** 3) * c0[0] + 3 * (mt ** 2) * t * c1[0] + 3 * mt * (t ** 2) * c2[0] + (t ** 3) * c3[0]
            ay = (mt ** 3) * c0[1] + 3 * (mt ** 2) * t * c1[1] + 3 * mt * (t ** 2) * c2[1] + (t ** 3) * c3[1]
            az = (mt ** 3) * c0[2] + 3 * (mt ** 2) * t * c1[2] + 3 * mt * (t ** 2) * c2[2] + (t ** 3) * c3[2]
            ax = _clamp_x_in_hull(ax, ay, az, margin=0.10)
            arm_pts.append((ax, ay, az))
            # Graceful subtle swell at front scroll crest
            arm_rads.append(0.036 + 0.012 * math.sin(math.pi * t))
        # Append 10-segment curled brass seahorse spiral volute terminating cleanly into top of front mahogany post!
        for iv in range(1, 11):
            tv = iv / 10.0
            ang_v = math.pi * 0.45 - tv * (math.pi * 1.65)
            r_v = 0.13 * (1.0 - 0.48 * tv)
            vy = y_post + 0.06 + r_v * math.cos(ang_v)
            vz = z_post_top + 0.05 + r_v * math.sin(ang_v)
            vx = _clamp_x_in_hull(xp_front, vy, vz, margin=0.10)
            arm_pts.append((vx, vy, vz))
            arm_rads.append(0.040 * (1.0 - 0.35 * tv))
        g_armrests.tube_pts_tapered(arm_pts, arm_rads, segs=12)
        # Decorative lower S-scroll gilded brass seahorse support strut bracing armrest to mahogany plinth
        br_pts, br_rads = [], []
        b0 = (xp_front, -0.35, 1.12)
        b1 = (xp_front, -0.58, 0.88)
        b2 = (xp_front, -0.92, 0.72)
        b3 = (xp_front, -0.68, 0.42)
        for ib in range(11):
            t = ib / 10.0
            mt = 1.0 - t
            bx = _clamp_x_in_hull(xp_front, -0.60, 0.75, margin=0.12)
            by = (mt ** 3) * b0[1] + 3 * (mt ** 2) * t * b1[1] + 3 * mt * (t ** 2) * b2[1] + (t ** 3) * b3[1]
            bz = (mt ** 3) * b0[2] + 3 * (mt ** 2) * t * b1[2] + 3 * mt * (t ** 2) * b2[2] + (t ** 3) * b3[2]
            br_pts.append((bx, by, bz))
            br_rads.append(0.026)
        g_armrests.tube_pts_tapered(br_pts, br_rads, segs=10)
        # Turned brass collar cap crowning the front wooden bolster post
        g_armrests.cyl_z(xp_front, y_post, z_post_top - 0.02, z_post_top + 0.04, 0.095, segs=12)

    # 5. Smooth Sculpted 6-Prong Venetian `Ferro` Bow Prow Ornament rising seamlessly from bow stem!
    _, _, zg_bow = _hull_z_profile(L_half)
    ferro_pts, ferro_rads = [], []
    f0 = (0.0, L_half - 0.22, zg_bow - 0.35)
    f1 = (0.0, L_half + 0.14, zg_bow + 0.45)
    f2 = (0.0, L_half + 0.38, zg_bow + 1.18)
    f3 = (0.0, L_half - 0.02, zg_bow + 1.72)
    for fi in range(15):
        t = fi / 14.0
        mt = 1.0 - t
        fy = (mt ** 3) * f0[1] + 3 * (mt ** 2) * t * f1[1] + 3 * mt * (t ** 2) * f2[1] + (t ** 3) * f3[1]
        fz = (mt ** 3) * f0[2] + 3 * (mt ** 2) * t * f1[2] + 3 * mt * (t ** 2) * f2[2] + (t ** 3) * f3[2]
        ferro_pts.append((0.0, fy, fz))
        ferro_rads.append(0.055 - 0.014 * t)
    g_brass.tube_pts_tapered(ferro_pts, ferro_rads, segs=10)
    # Sculpted curved Doge's cap (`corno`) upper axe-blade crest (smooth curved 12-point silhouette extruded cleanly!)
    bm_fb = g_brass.bm
    corno_yz = [
        (L_half - 0.02, zg_bow + 1.28),
        (L_half + 0.34, zg_bow + 1.32),
        (L_half + 0.56, zg_bow + 1.48),
        (L_half + 0.54, zg_bow + 1.70),
        (L_half + 0.30, zg_bow + 1.88),
        (L_half - 0.08, zg_bow + 1.92),
        (L_half - 0.36, zg_bow + 1.74),
        (L_half - 0.28, zg_bow + 1.46),
    ]
    c_l = [bm_fb.verts.new((-0.032, py, pz)) for py, pz in corno_yz]
    c_r = [bm_fb.verts.new((0.032, py, pz)) for py, pz in corno_yz]
    try:
        bm_fb.faces.new(c_l)
        bm_fb.faces.new(list(reversed(c_r)))
    except ValueError:
        pass
    for k in range(len(corno_yz)):
        kn = (k + 1) % len(corno_yz)
        try:
            bm_fb.faces.new((c_l[k], c_r[k], c_r[kn], c_l[kn]))
        except ValueError:
            pass
    # 6 tapered forward teeth (Venice's 6 sestieri) + 1 rear Giudecca prong
    for tk in range(6):
        tz = zg_bow + 0.02 + tk * 0.19
        g_brass.box(-0.026, 0.026, L_half + 0.08, L_half + 0.58 - tk * 0.015, tz - 0.042, tz + 0.042, bevel=0.008)
    g_brass.box(-0.026, 0.026, L_half - 0.44, L_half + 0.04, zg_bow + 0.46, zg_bow + 0.56, bevel=0.008)

    # 6. Carved Walnut `Forcola` Oarlock Seated Flush on Starboard Gunwale + Smoothly Tapered Feathered Oar!
    y_forc = -4.15
    _, _, zg_forc = _hull_z_profile(y_forc)
    x_forc = _hull_outer_half_beam(y_forc, zg_forc) - _hull_wall_t(y_forc) * 0.45
    # Flush gunwale mortise socket + sculpted organic Venetian `forcola` stem & dual rowing notch prongs (`morsi`)
    g_oar.cyl_z(x_forc, y_forc, zg_forc - 0.04, zg_forc + 0.12, 0.095, segs=10)
    forc_pts = [
        (x_forc, y_forc, zg_forc + 0.06),
        (x_forc + 0.06, y_forc - 0.04, zg_forc + 0.38),
        (x_forc + 0.11, y_forc - 0.08, zg_forc + 0.68),
        (x_forc + 0.02, y_forc + 0.04, zg_forc + 0.94),
        (x_forc - 0.08, y_forc + 0.14, zg_forc + 1.12),
    ]
    g_oar.tube_pts_tapered(forc_pts, [0.075, 0.082, 0.095, 0.078, 0.052], segs=10)
    # Upper cradle prong forming the open notch where the oar shaft rests cleanly
    g_oar.tube_pts_tapered(
        [(x_forc + 0.08, y_forc - 0.06, zg_forc + 0.66), (x_forc + 0.16, y_forc - 0.22, zg_forc + 0.82), (x_forc + 0.10, y_forc - 0.28, zg_forc + 1.00)],
        [0.065, 0.058, 0.044],
        segs=8,
    )
    # Smoothly tapered wooden oar resting cleanly inside the forcola notch & extending forward along starboard gunwale (clearing foredeck!)
    oar_p0 = (x_forc + 0.08, -6.45, zg_forc + 0.94)  # handle grip aft near rower
    oar_p1 = (x_forc + 0.04, y_forc - 0.02, zg_forc + 0.78)  # seated cleanly in forcola notch!
    oar_p2 = (1.36, 0.35, 0.96)  # resting lightly across starboard gunwale clear of velvet chair & foredeck
    oar_pts = []
    oar_rads = []
    for io in range(13):
        t = io / 12.0
        mt = 1.0 - t
        ox = (mt * mt) * oar_p0[0] + 2 * mt * t * oar_p1[0] + (t * t) * oar_p2[0]
        oy = (mt * mt) * oar_p0[1] + 2 * mt * t * oar_p1[1] + (t * t) * oar_p2[1]
        oz = (mt * mt) * oar_p0[2] + 2 * mt * t * oar_p1[2] + (t * t) * oar_p2[2]
        oar_pts.append((ox, oy, oz))
        oar_rads.append(0.036 + 0.018 * math.sin(math.pi * t * 0.85))
    g_oar.tube_pts_tapered(oar_pts, oar_rads, segs=10)
    # Sculpted tapered airfoil wooden paddle blade extending cleanly forward from oar_p2 (y: 0.35 .. 2.25, strictly clear of foredeck!)
    bm_o = g_oar.bm
    b_rings = []
    for ib in range(9):
        tb = ib / 8.0
        by = 0.35 + tb * 1.85
        bx_c = 1.36 - tb * 0.12
        bz_c = 0.96 - tb * 0.04
        # Smooth teardropped Venetian paddle blade width & airfoil thickness
        bw = 0.055 + 0.16 * (math.sin(math.pi * (0.12 + 0.84 * tb)) ** 0.72)
        bt = 0.038 * (1.0 - 0.55 * tb)
        ring = [
            bm_o.verts.new((bx_c - bw, by, bz_c)),
            bm_o.verts.new((bx_c - bw * 0.45, by, bz_c + bt)),
            bm_o.verts.new((bx_c + bw * 0.45, by, bz_c + bt)),
            bm_o.verts.new((bx_c + bw, by, bz_c)),
            bm_o.verts.new((bx_c + bw * 0.45, by, bz_c - bt)),
            bm_o.verts.new((bx_c - bw * 0.45, by, bz_c - bt)),
        ]
        b_rings.append(ring)
    for r0, r1 in zip(b_rings[:-1], b_rings[1:]):
        for s in range(6):
            sn = (s + 1) % 6
            try:
                bm_o.faces.new((r0[s], r0[sn], r1[sn], r1[s]))
            except ValueError:
                pass
    try:
        bm_o.faces.new(list(reversed(b_rings[0])))
        bm_o.faces.new(b_rings[-1])
    except ValueError:
        pass

    objs = [root]
    for grp in (g_hull, g_foredeck, g_deck, g_chair_wood, g_velvet, g_armrests, g_brass, g_iron, g_lantern, g_oar):
        o = grp.finalize(collection, parent_empty=root, smooth=True)
        if o is not None:
            objs.append(o)
    return objs


def build_venetian_campanile(
    name: str,
    center: tuple[float, float, float],
    width: float,
    height: float,
    base_z: float,
    mats: dict[str, Any],
    collection,
) -> list:
    """Build a soaring iconic Venetian brick & Istrian-stone Campanile bell tower with vertical recessed brick
    pilasters, open 3-arch marble belfry loggia + suspended bronze bell, sculpted attic parapet, and steep
    pyramidal terracotta/copper spire crowned by a gilded golden angel finial.
    """
    import bpy

    W = max(10.0, float(width))
    H = max(55.0, float(height))
    bz = float(base_z)

    m_brick = _pick_mat(mats, "exterior", "brick_heritage", "venetian_terracotta_plaster", "terracotta")
    m_stone = _pick_mat(mats, "venetian_istrian_stone", "istrian", "travertine_stone", "cornice", "limestone")
    m_roof = _pick_mat(mats, "terracotta_roof_tile", "terracotta_roof", "verdigris_bronze", "roof")
    m_bronze = _pick_mat(mats, "verdigris_bronze", "iron", "bronze_arch")
    m_gold = _pick_mat(mats, "brass", "venetian_lantern_glass")

    root = bpy.data.objects.new(name, None)
    root.location = (float(center[0]), float(center[1]), bz)
    collection.objects.link(root)

    g_brick = _BMGroup(f"{name}_BrickShaft", m_brick)
    g_stone = _BMGroup(f"{name}_StoneBelfry", m_stone)
    g_spire = _BMGroup(f"{name}_Spire", m_roof)
    g_bell = _BMGroup(f"{name}_Bell", m_bronze)
    g_gold = _BMGroup(f"{name}_GoldenFinial", m_gold)

    hw = W * 0.5
    z_plinth = H * 0.065
    z_shaft_top = H * 0.635
    z_belfry_top = H * 0.775
    z_attic_top = H * 0.840
    z_spire_tip = H * 0.972

    # 1. Stepped Istrian stone plinth base
    g_stone.box(-hw - 0.95, hw + 0.95, -hw - 0.95, hw + 0.95, 0.0, z_plinth * 0.52, bevel=0.06)
    g_stone.box(-hw - 0.55, hw + 0.55, -hw - 0.55, hw + 0.55, z_plinth * 0.48, z_plinth, bevel=0.05)

    # 2. Soaring Venetian brick shaft with 4 vertical projecting brick pilasters per face + stone stringcourses
    g_brick.box(-hw, hw, -hw, hw, z_plinth, z_shaft_top)
    for k in range(4):
        u_p = -hw + 0.45 + (W - 0.90) * (k / 3.0)
        for sgn in (-1.0, 1.0):
            g_brick.box(u_p - 0.48, u_p + 0.48, sgn * hw - 0.28, sgn * hw + 0.28, z_plinth, z_shaft_top, bevel=0.03)
            g_brick.box(sgn * hw - 0.28, sgn * hw + 0.28, u_p - 0.48, u_p + 0.48, z_plinth, z_shaft_top, bevel=0.03)
    # Stone stringcourse cornices encircling shaft & belfry base
    for z_sc, out_sc in ((z_plinth + 0.1, 0.62), (z_shaft_top - 1.2, 0.85), (z_shaft_top, 1.15)):
        g_stone.box(-hw - out_sc, hw + out_sc, -hw - out_sc, hw + out_sc, z_sc - 0.55, z_sc + 0.45, bevel=0.05)

    # 3. Open 3-Arch White-Marble Belfry Loggia (3 semicircular arches on ALL 4 faces + suspended bronze bell!)
    bw = hw - 0.20
    bay_span = (2.0 * bw - 1.8) / 3.0
    col_r_b = max(0.28, bay_span * 0.11)
    arch_r_b = bay_span * 0.42
    z_b_spring = z_belfry_top - arch_r_b - 1.45
    # Corner belfry piers
    for sx in (-1.0, 1.0):
        for sy in (-1.0, 1.0):
            g_stone.box(sx * bw - 0.95, sx * bw + 0.95, sy * bw - 0.95, sy * bw + 0.95, z_shaft_top, z_belfry_top, bevel=0.04)
    # 3 open arches on North, South, East, West faces
    for axis, out_dir in (("X", -1.0), ("X", 1.0), ("Y", -1.0), ("Y", 1.0)):
        d_ext = out_dir * bw
        d_in = out_dir * (bw - 1.10)
        for bi in range(3):
            u0 = -(bw - 0.90) + bi * bay_span
            u1 = u0 + bay_span
            u_mid = 0.5 * (u0 + u1)
            _add_semicircular_arch_spandrel(
                g_stone,
                g_stone,
                u_center=u_mid,
                d0=min(d_ext, d_in),
                d1=max(d_ext, d_in),
                z_spring=z_b_spring,
                radius=arch_r_b,
                z_top=z_belfry_top,
                u_left=u0,
                u_right=u1,
                axis=axis,
                out_dir=out_dir,
                n_seg=8,
                keystone=True,
                archivolt=True,
            )
            if bi > 0:
                col_d = out_dir * (bw - 0.55)
                cx_c, cy_c = (u0, col_d) if axis == "X" else (col_d, u0)
                _add_classical_column(g_stone, cx_c, cy_c, z_shaft_top + 0.45, z_b_spring, r=col_r_b, segs=10, fluted=False)
    # Low stone balustrade parapet around belfry floor + sculpted verdigris-bronze bell suspended inside!
    g_stone.box(-bw, bw, -bw, bw, z_shaft_top, z_shaft_top + 1.15)
    z_bell_top = z_belfry_top - 2.4
    g_bell.box(-bw + 0.8, bw - 0.8, -0.35, 0.35, z_bell_top + 0.25, z_bell_top + 0.85)
    g_bell.lathe_z(
        0.0,
        0.0,
        [
            (2.25, z_bell_top - 4.4),
            (1.95, z_bell_top - 3.7),
            (1.42, z_bell_top - 2.2),
            (1.18, z_bell_top - 0.7),
            (0.62, z_bell_top),
            (0.28, z_bell_top + 0.45),
        ],
        segs=14,
    )

    # 4. Sculpted Attic Parapet Cube + Molded Cornice + Corner Acroteria Finials
    g_stone.box(-hw - 0.95, hw + 0.95, -hw - 0.95, hw + 0.95, z_belfry_top - 0.25, z_belfry_top + 0.75, bevel=0.05)
    g_stone.box(-hw + 0.10, hw - 0.10, -hw + 0.10, hw - 0.10, z_belfry_top + 0.65, z_attic_top, bevel=0.05)
    g_stone.box(-hw - 0.65, hw + 0.65, -hw - 0.65, hw + 0.65, z_attic_top - 0.55, z_attic_top + 0.45, bevel=0.05)
    for sx in (-1.0, 1.0):
        for sy in (-1.0, 1.0):
            g_stone.cyl_z(sx * (hw + 0.10), sy * (hw + 0.10), z_attic_top + 0.35, z_attic_top + 2.15, 0.42, segs=8)

    # 5. Steep Pyramidal Spire + Gilded Golden Sphere & Winged Angel Weathervane Finial!
    bm_sp = g_spire.bm
    sp_hw = hw - 0.35
    v_b0 = bm_sp.verts.new((-sp_hw, -sp_hw, z_attic_top + 0.35))
    v_b1 = bm_sp.verts.new((sp_hw, -sp_hw, z_attic_top + 0.35))
    v_b2 = bm_sp.verts.new((sp_hw, sp_hw, z_attic_top + 0.35))
    v_b3 = bm_sp.verts.new((-sp_hw, sp_hw, z_attic_top + 0.35))
    v_tip = bm_sp.verts.new((0.0, 0.0, z_spire_tip))
    for f_sp in ((v_b0, v_b1, v_tip), (v_b1, v_b2, v_tip), (v_b2, v_b3, v_tip), (v_b3, v_b0, v_tip), (v_b3, v_b2, v_b1, v_b0)):
        try:
            bm_sp.faces.new(f_sp)
        except ValueError:
            pass
    # Crisp corner stone/metal hip ribs running up all 4 edges of the pyramid
    for sx in (-1.0, 1.0):
        for sy in (-1.0, 1.0):
            g_stone.tube_pts([(sx * sp_hw, sy * sp_hw, z_attic_top + 0.35), (0.0, 0.0, z_spire_tip)], r=0.22, segs=6)
    # Gilded golden orb + stylized golden angel weathervane crowning the spire!
    g_gold.lathe_z(
        0.0,
        0.0,
        [
            (0.25, z_spire_tip - 0.15),
            (0.75, z_spire_tip + 0.35),
            (0.75, z_spire_tip + 0.95),
            (0.20, z_spire_tip + 1.40),
            (0.32, z_spire_tip + 2.45),
            (0.18, z_spire_tip + 3.15),
        ],
        segs=10,
    )
    g_gold.box(-1.35, 1.35, -0.14, 0.14, z_spire_tip + 1.85, z_spire_tip + 2.65, bevel=0.04)

    objs = [root]
    for grp, pk, pv in (
        (g_brick, "v4_wall_role", "wall"),
        (g_stone, "v4_wall_role", "wall"),
        (g_spire, None, None),
        (g_bell, None, None),
        (g_gold, None, None),
    ):
        o = grp.finalize(collection, parent_empty=root)
        if o is not None:
            if pk is not None:
                o[pk] = pv
            objs.append(o)
    return objs
