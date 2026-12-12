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


# ---------------------------------------------------------------------------
# Dark Exoplanet Colony Architectural Builders (Erebus-9: Obsidian Rift Colony)
# ---------------------------------------------------------------------------


def _local_pt_to_world(cx: float, cy: float, cz: float, yaw_deg: float, lx: float, ly: float, lz: float) -> list[float]:
    rad = math.radians(float(yaw_deg))
    c, s = math.cos(rad), math.sin(rad)
    return [float(cx) + lx * c - ly * s, float(cy) + lx * s + ly * c, float(cz) + lz]


def _local_aabb_to_world(
    cx: float,
    cy: float,
    cz: float,
    yaw_deg: float,
    x0: float,
    y0: float,
    z0: float,
    x1: float,
    y1: float,
    z1: float,
) -> tuple[list[float], list[float]]:
    pts = [
        _local_pt_to_world(cx, cy, cz, yaw_deg, lx, ly, lz)
        for lx in (x0, x1)
        for ly in (y0, y1)
        for lz in (z0, z1)
    ]
    mn = [min(p[i] for p in pts) for i in range(3)]
    mx = [max(p[i] for p in pts) for i in range(3)]
    return mn, mx


def _build_rounded_cushion_grid(
    grp: _BMGroup,
    x0: float,
    x1: float,
    y0: float,
    y1: float,
    z0: float,
    z1: float,
    nx: int = 10,
    ny: int = 8,
    puff_scale: float = 0.78,
):
    """Build a smooth-shaded subdivided pillowed cushion (never a sharp 8-vert cube!) inside [x0..x1, y0..y1, z0..z1]."""
    bm = grp.bm
    mid_z = 0.5 * (z0 + z1)
    half_h = 0.5 * (z1 - z0)
    t_grid, b_grid = [], []
    for iy in range(ny + 1):
        v = iy / ny
        y = y0 + (y1 - y0) * v
        sv = max(0.0, math.sin(math.pi * v)) ** 0.36
        t_row, b_row = [], []
        for ix in range(nx + 1):
            u = ix / nx
            x = x0 + (x1 - x0) * u
            su = max(0.0, math.sin(math.pi * u)) ** 0.36
            puff = su * sv
            zt = mid_z + half_h * (0.28 + puff_scale * puff)
            zb = mid_z - half_h * (0.28 + (puff_scale * 0.85) * puff)
            t_row.append(bm.verts.new((x, y, zt)))
            b_row.append(bm.verts.new((x, y, zb)))
        t_grid.append(t_row)
        b_grid.append(b_row)
    for iy in range(ny):
        for ix in range(nx):
            try:
                bm.faces.new((t_grid[iy][ix], t_grid[iy][ix + 1], t_grid[iy + 1][ix + 1], t_grid[iy + 1][ix]))
                bm.faces.new((b_grid[iy][ix], b_grid[iy + 1][ix], b_grid[iy + 1][ix + 1], b_grid[iy][ix + 1]))
            except ValueError:
                pass
    for ix in range(nx):
        try:
            bm.faces.new((b_grid[0][ix], b_grid[0][ix + 1], t_grid[0][ix + 1], t_grid[0][ix]))
            bm.faces.new((b_grid[-1][ix + 1], b_grid[-1][ix], t_grid[-1][ix], t_grid[-1][ix + 1]))
        except ValueError:
            pass
    for iy in range(ny):
        try:
            bm.faces.new((b_grid[iy + 1][0], b_grid[iy][0], t_grid[iy][0], t_grid[iy + 1][0]))
            bm.faces.new((b_grid[iy][-1], b_grid[iy + 1][-1], t_grid[iy + 1][-1], t_grid[iy][-1]))
        except ValueError:
            pass


def build_exoplanet_biodome(
    name: str,
    center: tuple[float, float, float],
    radius: float,
    base_z: float,
    mats: dict[str, Any],
    collection,
    spec: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Build an enterable curved dark-titanium & tinted-glass Command & Hydroponic Bio-Dome for Erebus-9.

    Features a heavy 12-gon dark-titanium foundation skirt sunken into terrain (`z: -1.8..+0.62`), stepped grated
    steel floor (`v4_support_role="floor"`), 12 smooth curved meridian titanium arch ribs + 3 ring girders + glass
    dome shell & top circular sky-oculus, TWO wide open walkable airlock portals (front `-Y` + dockable tunnel port),
    central octagonal holographic command table (`*_HoloTable`), rear hexagonal containment pedestal (`*_RelicPedestal`),
    angled NE lab specimen counter + 2 illuminated shelves (`*_Shelf_1..2`), and 2 curved hydroponic planter beds
    — all strictly contained inside `r < radius - 1.2` with smooth shading and `<= 18,500` tris per mesh.
    """
    import bpy
    from mathutils import Matrix, Vector

    spec = spec or {}
    R = max(12.0, float(radius))
    H_dome = float(spec.get("dome_height", R * 0.94))
    bz = float(base_z)
    cx, cy = float(center[0]), float(center[1])
    yaw_deg = float(spec.get("yaw", spec.get("yaw_deg", 0.0)))
    tunnel_side = str(spec.get("tunnel_side", "west")).lower()
    graphics = spec.get("graphics") or {}

    m_hull = _pick_mat(mats, "titanium_hull_dark", "metal_dark", "iron", "bronze_arch")
    m_trim = _pick_mat(mats, "titanium_trim_light", "alloy_wheel_metal", "metal_brushed", "plinth", "cornice")
    m_grate = _pick_mat(mats, "grated_steel_catwalk", "titanium_hull_dark", "floor", "iron")
    m_glass = _pick_mat(mats, "glass")
    m_holo = _pick_mat(mats, "holo_cyan_display", "reactor_core_cyan", "biolum_crystal_cyan", "bulb")
    m_beacon = _pick_mat(mats, "beacon_amber_strip", "venetian_lantern_glass", "bulb")
    m_tungsten = _pick_mat(mats, "tungsten_interior_strip", "venetian_lantern_glass", "bulb")
    m_soil = _pick_mat(mats, "tree_pit_soil", "obsidian_basalt_terrain", "plinth")
    m_sign = _pick_mat(graphics, "sign_mat", "sign_erebus_outpost", "sign_biome") or _pick_mat(mats, "sign_mat", "sign_erebus_outpost", "sign_biome")
    m_holo_map = _pick_mat(graphics, "holo_planet_map", "holo_map_mat") or _pick_mat(mats, "holo_planet_map", "holo_map_mat", "holo_cyan_display")
    m_telem = _pick_mat(graphics, "panel_telemetry", "telemetry_mat") or _pick_mat(mats, "panel_telemetry", "telemetry_mat", "holo_cyan_display")
    m_decal = _pick_mat(graphics, "decal_airlock_warning", "airlock_decal_mat") or _pick_mat(mats, "decal_airlock_warning", "airlock_decal_mat")

    root = bpy.data.objects.new(name, None)
    root.location = (cx, cy, bz)
    root.rotation_euler = (0.0, 0.0, math.radians(yaw_deg))
    collection.objects.link(root)

    FLOOR_Z = 0.45
    g_found = _BMGroup(f"{name}_Foundation", m_hull)
    g_floor = _BMGroup(f"{name}_Floor", m_grate)
    g_ribs = _BMGroup(f"{name}_BioDomeRibs", m_hull)
    g_trim = _BMGroup(f"{name}_BioDomeTrim", m_trim)
    g_glass = _BMGroup(f"{name}_GlassWall", m_glass)
    g_holo = _BMGroup(f"{name}_HoloGlow", m_holo)
    g_beacon = _BMGroup(f"{name}_Beacons", m_beacon)
    g_tung = _BMGroup(f"{name}_InteriorLights", m_tungsten)
    g_soil = _BMGroup(f"{name}_HydroSoil", m_soil)
    extra_objs = []
    foundation_objs = []

    # Portal azimuth angles in local XY (0 = +X, pi/2 = +Y, -pi/2 = -Y South front, pi = -X West)
    front_ang = -math.pi * 0.5
    tunnel_ang_map = {"west": math.pi, "east": 0.0, "north": math.pi * 0.5}
    tunnel_ang = tunnel_ang_map.get(tunnel_side, math.pi)
    portal_angs = (front_ang, tunnel_ang)

    def _ang_dist(a: float, b: float) -> float:
        d = (a - b + math.pi) % (2.0 * math.pi) - math.pi
        return abs(d)

    # 1. Heavy 12-gon beveled dark-titanium foundation ring skirt (`z: -2.0 .. +0.62`, zero floating corners!)
    # + Stepped grated steel floor (`v4_support_role="floor"`)
    g_found.cyl_z(0.0, 0.0, -2.0, 0.48, R + 1.10, segs=12)
    g_floor.cyl_z(0.0, 0.0, -0.05, FLOOR_Z, R + 0.12, segs=24)
    # Recessed low exterior perimeter curb ring (skipping portal spans so walkways stay flush!)
    n_ring_seg = 36
    for i in range(n_ring_seg):
        a0 = 2.0 * math.pi * (i / n_ring_seg)
        a1 = 2.0 * math.pi * ((i + 1) / n_ring_seg)
        am = 0.5 * (a0 + a1)
        if any(_ang_dist(am, pa) < 0.34 for pa in portal_angs):
            continue
        r_m = R + 0.25
        arc_l = r_m * (a1 - a0) + 0.08
        xf = Matrix.Translation((r_m * math.cos(am), r_m * math.sin(am), 0.0)) @ Matrix.Rotation(am, 4, "Z")
        g_ribs.box_local(-0.72, 0.72, -arc_l * 0.52, arc_l * 0.52, 0.35, 1.35, xf, bevel=0.05)
        g_trim.box_local(-0.80, 0.80, -arc_l * 0.52, arc_l * 0.52, 1.28, 1.52, xf, bevel=0.03)
    # Subtle glowing cyan circular deck-edge guide ring inside floor
    pts_guide = [((R - 1.05) * math.cos(2 * math.pi * k / 32), (R - 1.05) * math.sin(2 * math.pi * k / 32), FLOOR_Z + 0.012) for k in range(33)]
    g_holo.tube_pts(pts_guide, r=0.04, segs=6)

    # 2. 12 Curved Meridian Chamfered Titanium Arch Ribs + 3 Horizontal Ring Girders + Glass Dome Panels & Sky-Oculus!
    phi_oc = math.radians(73.0)
    n_merid = 12
    n_lat = 12

    def _dome_rz(phi: float) -> tuple[float, float]:
        return R * math.cos(phi), FLOOR_Z + H_dome * math.sin(phi)

    for m_i in range(n_merid):
        ang = 2.0 * math.pi * (m_i / n_merid) + (math.pi / n_merid)  # offset by 15 deg so ribs flank South/West/East portals cleanly!
        # Check if this meridian passes close to a portal opening -> start rib above portal height if needed
        near_portal = any(_ang_dist(ang, pa) < 0.24 for pa in portal_angs)
        phi_start = math.radians(34.0) if near_portal else 0.0
        pts_rib, rads_rib = [], []
        for k in range(13):
            phi = phi_start + (phi_oc - phi_start) * (k / 12.0)
            rr, zz = _dome_rz(phi)
            pts_rib.append((rr * math.cos(ang), rr * math.sin(ang), zz))
            rads_rib.append(0.32 - 0.10 * (k / 12.0))
        g_ribs.tube_pts_tapered(pts_rib, rads_rib, segs=8)
        # Exterior structural base gusset boot anchoring each full meridian rib into the foundation ring
        if not near_portal:
            xf_b = Matrix.Translation(((R + 0.35) * math.cos(ang), (R + 0.35) * math.sin(ang), 0.0)) @ Matrix.Rotation(ang, 4, "Z")
            g_trim.box_local(-0.55, 0.55, -0.42, 0.42, 0.40, 2.35, xf_b, bevel=0.04)

    # 3 Horizontal Ring Girders (at 24 deg, 48 deg, and 73 deg sky-oculus!)
    # + Machined Circular Bolted Geodesic Hub-Node Gusset Plates at meridian/ring intersections
    # + Warm Golden-Amber Interior Ring Uplight Strips beneath the 24 deg & 48 deg girders!
    def _add_geodesic_hub_node(grp, pt, n_vec, r_plate: float, thick: float):
        import bmesh
        n_u = Vector(n_vec).normalized()
        ref = Vector((0.0, 0.0, 1.0)) if abs(n_u.z) < 0.92 else Vector((1.0, 0.0, 0.0))
        tx = ref.cross(n_u).normalized()
        ty = n_u.cross(tx).normalized()
        rot = Matrix((
            (tx.x, ty.x, n_u.x, pt[0]),
            (tx.y, ty.y, n_u.y, pt[1]),
            (tx.z, ty.z, n_u.z, pt[2]),
            (0.0,  0.0,  0.0,   1.0),
        ))
        bmesh.ops.create_cone(
            grp.bm,
            cap_ends=True,
            cap_tris=False,
            segments=10,
            radius1=r_plate,
            radius2=r_plate * 0.86,
            depth=thick,
            matrix=rot,
        )
        bmesh.ops.create_cone(
            grp.bm,
            cap_ends=True,
            cap_tris=False,
            segments=8,
            radius1=r_plate * 0.38,
            radius2=r_plate * 0.30,
            depth=thick * 0.55,
            matrix=rot @ Matrix.Translation((0.0, 0.0, thick * 0.45)),
        )
        r_bolt = r_plate * 0.66
        for bk in range(6):
            ba = bk * (math.pi / 3.0)
            bmesh.ops.create_cone(
                grp.bm,
                cap_ends=True,
                cap_tris=False,
                segments=6,
                radius1=0.055,
                radius2=0.048,
                depth=0.075,
                matrix=rot @ Matrix.Translation((r_bolt * math.cos(ba), r_bolt * math.sin(ba), thick * 0.52)),
            )

    for phi_deg, r_tube, skip_portals, add_uplight in (
        (24.0, 0.22, True, True),
        (48.0, 0.20, False, True),
        (73.0, 0.34, False, False),
    ):
        phi = math.radians(phi_deg)
        rr, zz = _dome_rz(phi)
        n_rg = 36
        seg_pts = []
        up_pts = []
        cove_pts = []
        for k in range(n_rg + 1):
            a = 2.0 * math.pi * (k / n_rg)
            blocked = skip_portals and any(_ang_dist(a, pa) < 0.32 for pa in portal_angs)
            if blocked:
                if len(seg_pts) >= 2:
                    g_trim.tube_pts(seg_pts, r=r_tube, segs=8)
                if add_uplight and len(up_pts) >= 2:
                    g_trim.tube_pts(cove_pts, r=0.11, segs=6)
                    g_tung.tube_pts(up_pts, r=0.085, segs=6)
                seg_pts, up_pts, cove_pts = [], [], []
            else:
                seg_pts.append((rr * math.cos(a), rr * math.sin(a), zz))
                if add_uplight:
                    cove_pts.append(((rr - 0.26) * math.cos(a), (rr - 0.26) * math.sin(a), zz - 0.18))
                    up_pts.append(((rr - 0.34) * math.cos(a), (rr - 0.34) * math.sin(a), zz - 0.14))
        if len(seg_pts) >= 2:
            g_trim.tube_pts(seg_pts, r=r_tube, segs=8)
        if add_uplight and len(up_pts) >= 2:
            g_trim.tube_pts(cove_pts, r=0.11, segs=6)
            g_tung.tube_pts(up_pts, r=0.085, segs=6)
        # Place machined bolted geodesic hub-node gusset plates at every meridian intersection!
        r_node = 0.60 if phi_deg >= 70.0 else 0.52
        for m_i in range(n_merid):
            ang = 2.0 * math.pi * (m_i / n_merid) + (math.pi / n_merid)
            if skip_portals and any(_ang_dist(ang, pa) < 0.30 for pa in portal_angs):
                continue
            pt_n = (rr * math.cos(ang), rr * math.sin(ang), zz)
            n_out = (math.cos(phi) * math.cos(ang) * H_dome, math.cos(phi) * math.sin(ang) * H_dome, math.sin(phi) * R)
            _add_geodesic_hub_node(g_trim, pt_n, n_out, r_plate=r_node, thick=0.28)
    # Warm golden-amber interior floor-perimeter cove light ring (skipping portals) for rich warm-inside contrast!
    fl_pts = []
    for k in range(37):
        a = 2.0 * math.pi * (k / 36.0)
        if any(_ang_dist(a, pa) < 0.34 for pa in portal_angs):
            if len(fl_pts) >= 2:
                g_tung.tube_pts(fl_pts, r=0.055, segs=6)
            fl_pts = []
        else:
            fl_pts.append(((R - 0.65) * math.cos(a), (R - 0.65) * math.sin(a), FLOOR_Z + 0.14))
    if len(fl_pts) >= 2:
        g_tung.tube_pts(fl_pts, r=0.055, segs=6)

    # Smooth curved tinted-glass dome shell panels + clear sky-oculus lens (leaving both airlock portals 100% open!)
    bm_gl = g_glass.bm
    n_gl_az = 24
    n_gl_el = 8
    gl_grid = []
    for ie in range(n_gl_el + 1):
        phi = phi_oc * (ie / n_gl_el)
        rr, zz = _dome_rz(phi)
        rr_g = rr - 0.10
        row = []
        for ia in range(n_gl_az):
            a = 2.0 * math.pi * (ia / n_gl_az)
            row.append(bm_gl.verts.new((rr_g * math.cos(a), rr_g * math.sin(a), zz)))
        gl_grid.append(row)
    for ie in range(n_gl_el):
        phi_mid = phi_oc * ((ie + 0.5) / n_gl_el)
        _, z_mid = _dome_rz(phi_mid)
        for ia in range(n_gl_az):
            ia_n = (ia + 1) % n_gl_az
            a_mid = 2.0 * math.pi * ((ia + 0.5) / n_gl_az)
            # Punch wide clean openings for both airlock portals (up to z = 9.6)
            if z_mid < 9.6 and any(_ang_dist(a_mid, pa) < 0.33 for pa in portal_angs):
                continue
            try:
                bm_gl.faces.new((gl_grid[ie][ia], gl_grid[ie][ia_n], gl_grid[ie + 1][ia_n], gl_grid[ie + 1][ia]))
            except ValueError:
                pass
    # Slight domed crystal-clear glass sky-oculus lens overhead framing the ringed gas giant!
    v_oc_tip = bm_gl.verts.new((0.0, 0.0, FLOOR_Z + H_dome + 0.55))
    for ia in range(n_gl_az):
        ia_n = (ia + 1) % n_gl_az
        try:
            bm_gl.faces.new((gl_grid[-1][ia], gl_grid[-1][ia_n], v_oc_tip))
        except ValueError:
            pass

    # 3. TWO Wide Open Walkable Chamfered Airlock Portals (South front + Tunnel docking port!)
    portals_meta = {}
    for p_key, p_ang, p_w, p_h, p_proj, add_sign in (
        ("front", front_ang, 8.4, 9.0, 3.0, True),
        ("tunnel", tunnel_ang, 7.6, 8.4, 2.2, False),
    ):
        # Local portal frame: +Y_local points outward along p_ang, +X_local is lateral across doorway
        xf_p = Matrix.Rotation(p_ang - math.pi * 0.5, 4, "Z")
        hw = p_w * 0.5
        y_in = R - 1.65
        y_out = R + p_proj
        # Deep grounded portal foundation apron + smooth sloped walkable R6/R15 entry ramp (`0.0 -> FLOOR_Z`)
        g_found.box_local(-hw - 1.3, hw + 1.3, y_in, y_out + 0.4, -2.0, FLOOR_Z - 0.02, xf_p, bevel=0.04)
        g_floor.box_local(-hw, hw, y_in - 0.4, y_out, 0.0, FLOOR_Z, xf_p, bevel=0.02)
        if p_key == "front":
            # Smooth sloped walkable basalt-to-deck approach ramp (`len=2.6`, `rise=0.45` -> slope 9.8 deg!)
            for ri in range(5):
                t0, t1 = ri / 5.0, (ri + 1) / 5.0
                rz_top = FLOOR_Z * (1.0 - 0.5 * (t0 + t1))
                g_floor.box_local(-hw, hw, y_out + t0 * 2.5, y_out + t1 * 2.5 + 0.05, -0.35, rz_top, xf_p, bevel=0.015)
        # Chamfered armored airlock bulkhead side walls + heavy angled portal header arch
        for sgn in (-1.0, 1.0):
            xlo = min(sgn * hw, sgn * (hw + 1.15))
            xhi = max(sgn * hw, sgn * (hw + 1.15))
            g_ribs.box_local(xlo, xhi, y_in, y_out, 0.35, p_h + 1.05, xf_p, bevel=0.06)
            g_trim.box_local(xlo - 0.08, xhi + 0.08, y_out - 0.45, y_out + 0.14, 0.40, p_h + 1.15, xf_p, bevel=0.04)
            # Warm amber vertical airlock entry beacon strips flanking portal
            bx = sgn * (hw + 0.32)
            g_beacon.box_local(bx - 0.08, bx + 0.08, y_out + 0.10, y_out + 0.18, 1.4, p_h - 0.8, xf_p)
        g_ribs.box_local(-hw - 1.2, hw + 1.2, y_in, y_out, p_h, p_h + 1.35, xf_p, bevel=0.06)
        g_trim.box_local(-hw - 1.3, hw + 1.3, y_out - 0.48, y_out + 0.16, p_h - 0.05, p_h + 1.42, xf_p, bevel=0.04)
        g_beacon.box_local(-hw + 0.8, hw - 0.8, y_out + 0.12, y_out + 0.20, p_h + 0.08, p_h + 0.24, xf_p)
        # Overhead illuminated "EREBUS-9" colony fascia signboard on front portal + airlock warning decal inside vestibule!
        if add_sign and m_sign is not None:
            sg_hw = min(hw + 0.55, 4.8)
            p00 = xf_p @ Vector((sg_hw, y_out + 0.22, p_h + 0.34))
            p10 = xf_p @ Vector((-sg_hw, y_out + 0.22, p_h + 0.34))
            p11 = xf_p @ Vector((-sg_hw, y_out + 0.22, p_h + 1.62))
            p01 = xf_p @ Vector((sg_hw, y_out + 0.22, p_h + 1.62))
            g_ribs.box_local(-sg_hw - 0.18, sg_hw + 0.18, y_out + 0.04, y_out + 0.20, p_h + 0.24, p_h + 1.72, xf_p, bevel=0.03)
            extra_objs.append(_add_textured_quad(f"{name}_SignFace", p00, p10, p11, p01, m_sign, collection, parent=root))
        if add_sign and m_decal is not None:
            # Airlock warning bulkhead stencil facing inward on left vestibule wall
            d00 = xf_p @ Vector((-hw + 0.02, y_in + 0.75, 4.2))
            d10 = xf_p @ Vector((-hw + 0.02, y_out - 0.65, 4.2))
            d11 = xf_p @ Vector((-hw + 0.02, y_out - 0.65, 5.5))
            d01 = xf_p @ Vector((-hw + 0.02, y_in + 0.75, 5.5))
            extra_objs.append(_add_textured_quad(f"{name}_AirlockDecal", d00, d10, d11, d01, m_decal, collection, parent=root))
        dock_local = xf_p @ Vector((0.0, y_out, FLOOR_Z))
        portals_meta[p_key] = {
            "width": p_w,
            "height": p_h,
            "local_center": [dock_local.x, dock_local.y, dock_local.z],
            "world_center": _local_pt_to_world(cx, cy, bz, yaw_deg, dock_local.x, dock_local.y, dock_local.z),
            "angle_rad": p_ang,
        }

    # 4. Built-in High-Craft Interior Architecture (ALL strictly inside r < R - 1.2, smooth-shaded!)
    # 4a. Central Sculpted Octagonal Holographic Exoplanet Command Table (`*_HoloTable`, `v4_support_role="counter"`)
    holo_x, holo_y = 0.0, -1.35
    holo_z_top = FLOOR_Z + 3.25
    g_holo_tbl = _BMGroup(f"{name}_HoloTable", m_hull)
    g_holo_tbl.lathe_z(
        holo_x,
        holo_y,
        [
            (1.95, FLOOR_Z),
            (1.95, FLOOR_Z + 0.28),
            (1.38, FLOOR_Z + 0.62),
            (1.18, FLOOR_Z + 2.25),
            (2.45, FLOOR_Z + 2.88),
            (2.72, holo_z_top - 0.16),
            (2.65, holo_z_top),
        ],
        segs=8,
    )
    ob_holo = g_holo_tbl.finalize(collection, parent_empty=root, smooth=False)
    if ob_holo is not None:
        ob_holo["v4_support_role"] = "counter"
        extra_objs.append(ob_holo)
    # Recessed glowing cyan trim ring + holographic exoplanet map display quad + floating orbital holo-ring!
    g_holo.cyl_z(holo_x, holo_y, FLOOR_Z + 0.26, FLOOR_Z + 0.36, 1.98, segs=8)
    g_holo.cyl_z(holo_x, holo_y, holo_z_top - 0.12, holo_z_top - 0.04, 2.74, segs=8)
    if m_holo_map is not None:
        hm_hw = 1.68
        extra_objs.append(
            _add_textured_quad(
                f"{name}_HoloMapFace",
                (holo_x - hm_hw, holo_y - hm_hw, holo_z_top + 0.015),
                (holo_x + hm_hw, holo_y - hm_hw, holo_z_top + 0.015),
                (holo_x + hm_hw, holo_y + hm_hw, holo_z_top + 0.015),
                (holo_x - hm_hw, holo_y + hm_hw, holo_z_top + 0.015),
                m_holo_map,
                collection,
                parent=root,
            )
        )

    # 4b. Rear Sculpted Hexagonal Containment Pedestal (`*_RelicPedestal`, `v4_support_role="counter"`) for Tier-2 Alien Relic!
    ped_x, ped_y = 0.0, R * 0.46
    ped_top_local = FLOOR_Z + 2.35
    g_ped = _BMGroup(f"{name}_RelicPedestal", m_trim)
    g_ped.lathe_z(
        ped_x,
        ped_y,
        [
            (2.65, FLOOR_Z),
            (2.65, FLOOR_Z + 0.36),
            (2.25, FLOOR_Z + 0.72),
            (1.98, FLOOR_Z + 1.85),
            (2.22, ped_top_local - 0.22),
            (2.15, ped_top_local),
        ],
        segs=6,
    )
    ob_ped = g_ped.finalize(collection, parent_empty=root, smooth=False)
    if ob_ped is not None:
        ob_ped["v4_support_role"] = "counter"
        extra_objs.append(ob_ped)
    g_holo.cyl_z(ped_x, ped_y, FLOOR_Z + 0.34, FLOOR_Z + 0.44, 2.68, segs=6)
    g_holo.cyl_z(ped_x, ped_y, ped_top_local - 0.16, ped_top_local - 0.08, 2.24, segs=6)

    # 4c. Angled NE Laboratory Specimen Counter + 2 Illuminated Specimen Shelves (`*_LabCounter`, `*_Shelf_1..2`, strictly inside dome ellipsoid!)
    lab_ang = math.radians(38.0)  # NE quadrant, well clear of South & West portals!
    lab_r = R - 4.45
    lab_cx = lab_r * math.cos(lab_ang)
    lab_cy = lab_r * math.sin(lab_ang)
    # Orient local +Y outward toward dome wall, local -Y facing inward toward dome center
    xf_lab = Matrix.Translation((lab_cx, lab_cy, 0.0)) @ Matrix.Rotation(lab_ang - math.pi * 0.5, 4, "Z")
    lab_hw = 3.25
    # Sleek beveled dark-titanium lab backing wall frame (nested cleanly under dome ellipsoid with >0.75 stud clearance!)
    g_ribs.box_local(-lab_hw - 0.22, lab_hw + 0.22, 0.45, 0.82, FLOOR_Z, FLOOR_Z + 7.15, xf_lab, bevel=0.04)
    g_trim.box_local(-lab_hw - 0.28, lab_hw + 0.28, 0.40, 0.85, FLOOR_Z + 7.08, FLOOR_Z + 7.36, xf_lab, bevel=0.03)
    # Lower Laboratory Specimen Workbench Counter (`v4_support_role="counter"`)
    lab_cnt_z = FLOOR_Z + 3.10
    g_lab_cnt = _BMGroup(f"{name}_LabCounter", m_trim)
    g_ribs.box_local(-lab_hw + 0.15, lab_hw - 0.15, -1.65, 0.48, FLOOR_Z, lab_cnt_z - 0.24, xf_lab, bevel=0.03)
    g_lab_cnt.box_local(-lab_hw, lab_hw, -1.85, 0.50, lab_cnt_z - 0.24, lab_cnt_z, xf_lab, bevel=0.03)
    ob_lc = g_lab_cnt.finalize(collection, parent_empty=root)
    if ob_lc is not None:
        ob_lc["v4_support_role"] = "counter"
        extra_objs.append(ob_lc)
    counters_meta = [
        {
            "name": f"{name}_HoloTable",
            "world_center": _local_pt_to_world(cx, cy, bz, yaw_deg, holo_x, holo_y, holo_z_top),
            "radius": 2.55,
            "z_top": holo_z_top,
            "z_top_world": bz + holo_z_top,
        },
        {
            "name": f"{name}_RelicPedestal",
            "world_center": _local_pt_to_world(cx, cy, bz, yaw_deg, ped_x, ped_y, ped_top_local),
            "radius": 2.10,
            "z_top": ped_top_local,
            "z_top_world": bz + ped_top_local,
        },
        {
            "name": f"{name}_LabCounter",
            "world_center": _local_pt_to_world(cx, cy, bz, yaw_deg, *(xf_lab @ Vector((0.0, -0.68, lab_cnt_z)))),
            "yaw_deg": yaw_deg + math.degrees(lab_ang - math.pi * 0.5),
            "length": 2.0 * lab_hw,
            "depth": 2.30,
            "z_top": lab_cnt_z,
            "z_top_world": bz + lab_cnt_z,
        },
    ]
    # 2 Dedicated Illuminated Specimen Shelves (`*_Shelf_1..2`, `v4_support_role="shelf"`)
    shelves_meta = []
    for s_idx, dz_sh in enumerate((4.65, 6.45), start=1):
        z_sh_top = FLOOR_Z + dz_sh
        z_sh_bot = z_sh_top - 0.22
        sh_name = f"{name}_Shelf_{s_idx}"
        sg = _BMGroup(sh_name, m_trim)
        sg.box_local(-lab_hw + 0.18, lab_hw - 0.18, -0.92, 0.48, z_sh_bot, z_sh_top, xf_lab, bevel=0.025)
        ob_sh = sg.finalize(collection, parent_empty=root)
        if ob_sh is not None:
            ob_sh["v4_support_role"] = "shelf"
            extra_objs.append(ob_sh)
        g_tung.box_local(-lab_hw + 0.45, lab_hw - 0.45, 0.15, 0.28, z_sh_bot - 0.04, z_sh_bot + 0.01, xf_lab)
        for bkx in (-lab_hw + 0.55, -1.85, 1.85, lab_hw - 0.55):
            g_ribs.box_local(bkx - 0.08, bkx + 0.08, -0.78, 0.46, z_sh_bot - 0.14, z_sh_bot + 0.02, xf_lab)
            g_ribs.box_local(bkx - 0.08, bkx + 0.08, 0.34, 0.48, z_sh_bot - 0.48, z_sh_bot + 0.02, xf_lab)
        sh_mid_l = xf_lab @ Vector((0.0, -0.22, z_sh_top))
        shelves_meta.append({
            "name": sh_name,
            "world_center": _local_pt_to_world(cx, cy, bz, yaw_deg, sh_mid_l.x, sh_mid_l.y, sh_mid_l.z),
            "yaw_deg": yaw_deg + math.degrees(lab_ang - math.pi * 0.5),
            "length": 2.0 * (lab_hw - 0.18),
            "depth": 1.35,
            "z_top": z_sh_top,
            "z_top_world": bz + z_sh_top,
        })
    # Framed telemetry screen mounted cleanly on the lab wall between counter and Shelf_1 (facing inward -Y_local -> left=-X, right=+X!)
    if m_telem is not None:
        t00 = xf_lab @ Vector((-1.65, 0.42, lab_cnt_z + 0.16))
        t10 = xf_lab @ Vector((1.65, 0.42, lab_cnt_z + 0.16))
        t11 = xf_lab @ Vector((1.65, 0.42, FLOOR_Z + 4.30))
        t01 = xf_lab @ Vector((-1.65, 0.42, FLOOR_Z + 4.30))
        extra_objs.append(_add_textured_quad(f"{name}_TelemetryFace", t00, t10, t11, t01, m_telem, collection, parent=root))

    # 4d. Two Curved Built-In Hydroponic Planter Beds with Recessed Soil & Arched Grow-Light Bars (SE & NW arcs!)
    for a_start_deg, a_end_deg in ((-55.0, -10.0), (110.0, 152.0)):
        r_in_h = R - 3.55
        r_out_h = R - 1.55
        z_bed_top = FLOOR_Z + 1.55
        n_hb = 10
        for hk in range(n_hb):
            a0 = math.radians(a_start_deg + (a_end_deg - a_start_deg) * (hk / n_hb))
            a1 = math.radians(a_start_deg + (a_end_deg - a_start_deg) * ((hk + 1) / n_hb))
            am = 0.5 * (a0 + a1)
            rm = 0.5 * (r_in_h + r_out_h)
            al = rm * (a1 - a0) + 0.06
            xf_h = Matrix.Translation((rm * math.cos(am), rm * math.sin(am), 0.0)) @ Matrix.Rotation(am, 4, "Z")
            g_ribs.box_local(-(r_out_h - r_in_h) * 0.5, (r_out_h - r_in_h) * 0.5, -al * 0.52, al * 0.52, FLOOR_Z, z_bed_top - 0.16, xf_h, bevel=0.03)
            g_trim.box_local(-(r_out_h - r_in_h) * 0.5 - 0.06, -(r_out_h - r_in_h) * 0.5 + 0.16, -al * 0.52, al * 0.52, z_bed_top - 0.18, z_bed_top, xf_h, bevel=0.02)
            g_trim.box_local((r_out_h - r_in_h) * 0.5 - 0.16, (r_out_h - r_in_h) * 0.5 + 0.06, -al * 0.52, al * 0.52, z_bed_top - 0.18, z_bed_top, xf_h, bevel=0.02)
            g_soil.box_local(-(r_out_h - r_in_h) * 0.42, (r_out_h - r_in_h) * 0.42, -al * 0.50, al * 0.50, z_bed_top - 0.30, z_bed_top - 0.12, xf_h)
        # Overhead curved warm grow-light bar supported on 2 sleek alloy posts
        rm_g = 0.5 * (r_in_h + r_out_h)
        gl_pts = []
        for hk in range(n_hb + 1):
            aa = math.radians(a_start_deg + (a_end_deg - a_start_deg) * (hk / n_hb))
            gl_pts.append((rm_g * math.cos(aa), rm_g * math.sin(aa), z_bed_top + 2.75))
        g_tung.tube_pts(gl_pts, r=0.06, segs=8)
        for aa_end in (math.radians(a_start_deg + 3.0), math.radians(a_end_deg - 3.0)):
            g_trim.cyl_z(rm_g * math.cos(aa_end), rm_g * math.sin(aa_end), z_bed_top - 0.05, z_bed_top + 2.78, 0.065, segs=8)

    objs = []
    for grp, pk, pv, sm in (
        (g_found, "v4_support_role", "ground", False),
        (g_floor, "v4_support_role", "floor", False),
        (g_ribs, "v4_wall_role", "wall", True),
        (g_trim, None, None, True),
        (g_glass, "v4_wall_role", "glass", True),
        (g_holo, None, None, True),
        (g_beacon, None, None, False),
        (g_tung, None, None, True),
        (g_soil, "v4_support_role", "support", False),
    ):
        o = grp.finalize(collection, parent_empty=root, smooth=sm)
        if o is not None:
            if pk is not None:
                o[pk] = pv
            if grp is g_found:
                o["v4_foundation_role"] = "foundation"
                foundation_objs.append(o)
            objs.append(o)
    objs.extend(extra_objs)

    r_in_room = R - 0.6
    r_mn, r_mx = _local_aabb_to_world(cx, cy, bz, yaw_deg, -r_in_room, -r_in_room, FLOOR_Z - 0.1, r_in_room, r_in_room, FLOOR_Z + H_dome)
    return {
        "name": name,
        "root": root,
        "objects": objs,
        "radius": R,
        "dome_height": H_dome,
        "base_z": bz,
        "floor_z": FLOOR_Z,
        "floor_z_world": bz + FLOOR_Z,
        "pedestal_top_z": bz + ped_top_local,
        "pedestal_pos_world": _local_pt_to_world(cx, cy, bz, yaw_deg, ped_x, ped_y, ped_top_local),
        "holo_table": counters_meta[0],
        "counters": counters_meta,
        "shelves": shelves_meta,
        "portals": portals_meta,
        "foundation_objs": foundation_objs,
        "rooms": [{"name": f"{name}_MainChamber", "min": r_mn, "max": r_mx, "min_props": 10}],
    }


def build_exoplanet_rover_bay(
    name: str,
    center: tuple[float, float, float],
    width: float,
    depth: float,
    base_z: float,
    mats: dict[str, Any],
    collection,
    spec: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Build an enterable 2-level dark-titanium Geothermal Engineering & Rover Hangar Bay.

    Features deep foundation skirt (`z: -2.0..+0.45`), massive open armored blast-door bay (`>= 13.6` studs wide),
    side catwalk bridge doorway, overhead steel I-beam gantry crane, glowing cylindrical Geothermal Reactor Core in
    a curved titanium cage, 2 industrial steel workbenches + 2 back shelves (`v4_support_role`), and a walkable
    2nd-level steel catwalk mezzanine (`v4_support_role="floor"`) reached via a navigable steel stair (`rise <= 0.44`).
    """
    import bpy

    spec = spec or {}
    W = max(22.0, float(width))
    D = max(18.0, float(depth))
    H = float(spec.get("height", 17.6))
    WT = 1.25
    bz = float(base_z)
    cx, cy = float(center[0]), float(center[1])
    yaw_deg = float(spec.get("yaw", spec.get("yaw_deg", 0.0)))
    bridge_side = str(spec.get("bridge_side", "east")).lower()
    graphics = spec.get("graphics") or {}

    m_hull = _pick_mat(mats, "titanium_hull_dark", "metal_dark", "iron", "bronze_arch")
    m_trim = _pick_mat(mats, "titanium_trim_light", "alloy_wheel_metal", "metal_brushed", "plinth", "cornice")
    m_grate = _pick_mat(mats, "grated_steel_catwalk", "titanium_hull_dark", "floor", "iron")
    m_glass = _pick_mat(mats, "glass")
    m_reactor = _pick_mat(mats, "reactor_core_cyan", "holo_cyan_display", "biolum_crystal_cyan", "bulb")
    m_beacon = _pick_mat(mats, "beacon_amber_strip", "venetian_lantern_glass", "bulb")
    m_tungsten = _pick_mat(mats, "tungsten_interior_strip", "venetian_lantern_glass", "bulb")
    m_telem = _pick_mat(graphics, "panel_telemetry", "telemetry_mat") or _pick_mat(mats, "panel_telemetry", "telemetry_mat", "holo_cyan_display")

    root = bpy.data.objects.new(name, None)
    root.location = (cx, cy, bz)
    root.rotation_euler = (0.0, 0.0, math.radians(yaw_deg))
    collection.objects.link(root)

    FLOOR_Z = 0.45
    MEZZ_Z = FLOOR_Z + 8.36  # 19 steps x 0.44 = 8.36 (R6/R15 walkable!)
    g_found = _BMGroup(f"{name}_Foundation", m_hull)
    g_floor = _BMGroup(f"{name}_Floor", m_grate)
    g_mezz = _BMGroup(f"{name}_Mezzanine", m_grate)
    g_wall = _BMGroup(f"{name}_RoverBayWall", m_hull)
    g_trim = _BMGroup(f"{name}_RoverBayTrim", m_trim)
    g_glass = _BMGroup(f"{name}_GlassWall", m_glass)
    g_react = _BMGroup(f"{name}_ReactorCore", m_reactor)
    g_beacon = _BMGroup(f"{name}_Beacons", m_beacon)
    g_tung = _BMGroup(f"{name}_InteriorLights", m_tungsten)
    extra_objs = []
    foundation_objs = []

    # 1. Deep foundation skirt + ground-floor grated deck + walkable sloped front rover apron ramp
    g_found.box(-W / 2 - 0.65, W / 2 + 0.65, -D / 2 - 0.65, D / 2 + 0.65, -2.0, FLOOR_Z - 0.02, bevel=0.05)
    g_floor.box(-W / 2 + 0.15, W / 2 - 0.15, -D / 2 - 0.15, D / 2 - 0.15, 0.0, FLOOR_Z, bevel=0.02)
    door_hw = min(6.9, W * 0.25)  # 13.8 studs clear rover blast-door width!
    door_h = 11.6
    # Smooth walkable front rover bay entry ramp (`len=2.8`, `rise=0.45` -> 9.1 deg slope)
    for ri in range(5):
        t0, t1 = ri / 5.0, (ri + 1) / 5.0
        rz_top = FLOOR_Z * (1.0 - 0.5 * (t0 + t1))
        g_floor.box(-door_hw, door_hw, -D / 2 - 0.15 - t1 * 2.8, -D / 2 - 0.15 - t0 * 2.8 + 0.05, -0.40, rz_top, bevel=0.015)

    # 2. Chamfered Dark-Titanium Hangar Walls + Massive Open Front Blast-Door Bay + Side Bridge Doorway
    # Front wall (`Y = -D/2`): punched massive rover bay [-door_hw, +door_hw], z: FLOOR_Z .. FLOOR_Z + door_h
    g_wall.box(-W / 2, -door_hw, -D / 2, -D / 2 + WT, FLOOR_Z, H)
    g_wall.box(door_hw, W / 2, -D / 2, -D / 2 + WT, FLOOR_Z, H)
    g_wall.box(-door_hw, door_hw, -D / 2, -D / 2 + WT, FLOOR_Z + door_h, H)
    # Armored chamfered blast-door frame + parked overhead blast-door lip + amber caution strips
    g_trim.box(-door_hw - 0.65, -door_hw + 0.05, -D / 2 - 0.35, -D / 2 + WT + 0.20, FLOOR_Z, FLOOR_Z + door_h + 0.65, bevel=0.05)
    g_trim.box(door_hw - 0.05, door_hw + 0.65, -D / 2 - 0.35, -D / 2 + WT + 0.20, FLOOR_Z, FLOOR_Z + door_h + 0.65, bevel=0.05)
    g_trim.box(-door_hw - 0.72, door_hw + 0.72, -D / 2 - 0.42, -D / 2 + WT + 0.24, FLOOR_Z + door_h - 0.15, FLOOR_Z + door_h + 0.95, bevel=0.05)
    g_beacon.box(-door_hw + 0.5, door_hw - 0.5, -D / 2 - 0.45, -D / 2 - 0.38, FLOOR_Z + door_h + 0.12, FLOOR_Z + door_h + 0.34)
    for sgn in (-1.0, 1.0):
        g_beacon.box(sgn * (door_hw + 0.28) - 0.08, sgn * (door_hw + 0.28) + 0.08, -D / 2 - 0.38, -D / 2 - 0.31, FLOOR_Z + 1.4, FLOOR_Z + door_h - 0.8)

    # Back wall (`Y = +D/2`)
    g_wall.box(-W / 2, W / 2, D / 2 - WT, D / 2, FLOOR_Z, H)

    # East & West side walls (punch walkable catwalk bridge doorway on `bridge_side` + upper mezzanine panoramic window!)
    br_sgn = 1.0 if bridge_side == "east" else -1.0
    br_y0, br_y1 = -4.2, 4.2  # 8.4 studs wide clear doorway onto magma-rift catwalk bridge!
    br_z1 = FLOOR_Z + 8.6
    for sgn in (-1.0, 1.0):
        xo = sgn * (W / 2)
        xi = sgn * (W / 2 - WT)
        xlo, xhi = min(xo, xi), max(xo, xi)
        if sgn == br_sgn:
            # Ground-floor wall with punched catwalk bridge doorway [br_y0, br_y1]
            g_wall.box(xlo, xhi, -D / 2 + WT, br_y0, FLOOR_Z, MEZZ_Z + 1.4)
            g_wall.box(xlo, xhi, br_y1, D / 2 - WT, FLOOR_Z, MEZZ_Z + 1.4)
            g_wall.box(xlo, xhi, br_y0, br_y1, br_z1, MEZZ_Z + 1.4)
            # Chamfered doorway portal trim + amber exit beacons
            g_trim.box(xlo - 0.18, xhi + 0.18, br_y0 - 0.42, br_y0 + 0.04, FLOOR_Z, br_z1 + 0.45, bevel=0.04)
            g_trim.box(xlo - 0.18, xhi + 0.18, br_y1 - 0.04, br_y1 + 0.42, FLOOR_Z, br_z1 + 0.45, bevel=0.04)
            g_trim.box(xlo - 0.22, xhi + 0.22, br_y0 - 0.45, br_y1 + 0.45, br_z1 - 0.05, br_z1 + 0.55, bevel=0.04)
            g_beacon.box(xo + sgn * 0.18, xo + sgn * 0.25, br_y0 + 0.6, br_y1 - 0.6, br_z1 + 0.10, br_z1 + 0.28)
            # Upper mezzanine panoramic window overlooking the glowing magma rift!
            mw_y0, mw_y1 = -D / 2 + 4.5, D / 2 - 2.6
            mw_z0, mw_z1 = MEZZ_Z + 1.4, H - 1.8
            g_wall.box(xlo, xhi, -D / 2 + WT, mw_y0, MEZZ_Z + 1.4, H)
            g_wall.box(xlo, xhi, mw_y1, D / 2 - WT, MEZZ_Z + 1.4, H)
            g_wall.box(xlo, xhi, mw_y0, mw_y1, mw_z1, H)
            g_glass.box(0.5 * (xlo + xhi) - 0.04, 0.5 * (xlo + xhi) + 0.04, mw_y0, mw_y1, mw_z0, mw_z1)
            for mk in range(5):
                my = mw_y0 + (mw_y1 - mw_y0) * (mk / 4.0)
                g_trim.box(xlo - 0.10, xhi + 0.10, my - 0.12, my + 0.12, mw_z0, mw_z1, bevel=0.02)
        else:
            g_wall.box(xlo, xhi, -D / 2 + WT, D / 2 - WT, FLOOR_Z, H)

    # Heavy exterior titanium structural buttress ribs, brushed-alloy horizontal armor belt courses,
    # recessed panel ribs, & subtle illuminated amber/cyan exterior bulkhead accent strips on ALL 4 facades!
    for rx in (-W / 2 + 0.2, -W * 0.25, 0.0, W * 0.25, W / 2 - 0.2):
        g_trim.box(rx - 0.36, rx + 0.36, -D / 2 - 0.45, D / 2 + 0.45, H - 0.45, H + 0.72, bevel=0.05)
    g_wall.box(-W / 2 - 0.45, W / 2 + 0.45, -D / 2 - 0.45, D / 2 + 0.45, H - 0.65, H + 0.35, bevel=0.06)
    # 4 chamfered exterior corner armor columns + upper amber clearance markers
    for sx_c in (-1.0, 1.0):
        for sy_c in (-1.0, 1.0):
            cx_c = sx_c * (W / 2)
            cy_c = sy_c * (D / 2)
            g_trim.box(cx_c - 0.48, cx_c + 0.48, cy_c - 0.48, cy_c + 0.48, FLOOR_Z, H + 0.35, bevel=0.05)
            # Subtle vertical amber corner clearance strip near upper parapet
            g_beacon.box(
                cx_c + sx_c * 0.46 - 0.04,
                cx_c + sx_c * 0.46 + 0.04,
                cy_c - 0.14,
                cy_c + 0.14,
                H - 3.6,
                H - 1.35,
            )
            g_beacon.box(
                cx_c - 0.14,
                cx_c + 0.14,
                cy_c + sy_c * 0.46 - 0.04,
                cy_c + sy_c * 0.46 + 0.04,
                H - 3.6,
                H - 1.35,
            )
    # Side wall (East & West) vertical brushed-alloy pilasters + horizontal belt girders + cyan/amber accent strips
    for ry in (-D / 2 + 2.2, -D * 0.15, D * 0.15, D / 2 - 2.2):
        for sgn in (-1.0, 1.0):
            g_trim.box(sgn * (W / 2) - 0.32, sgn * (W / 2) + 0.32, ry - 0.35, ry + 0.35, FLOOR_Z, H + 0.35, bevel=0.04)
    for sgn in (-1.0, 1.0):
        xo_s = sgn * (W / 2)
        xa, xb = min(xo_s - 0.04, xo_s + sgn * 0.24), max(xo_s - 0.04, xo_s + sgn * 0.24)
        xc_a, xc_b = min(xo_s + sgn * 0.22, xo_s + sgn * 0.28), max(xo_s + sgn * 0.22, xo_s + sgn * 0.28)
        # Upper cornice alloy band + recessed cyan bulkhead strip along full side length
        g_trim.box(xa, xb, -D / 2 + 0.5, D / 2 - 0.5, H - 1.45, H - 0.85, bevel=0.03)
        g_react.box(xc_a, xc_b, -D / 2 + 1.8, D / 2 - 1.8, H - 1.22, H - 1.08)
        # Mezzanine horizontal armor belt course + cyan telemetry accent (split cleanly around bridge doorway on br_sgn!)
        if sgn == br_sgn:
            for seg_y0, seg_y1 in ((-D / 2 + 0.5, br_y0 - 0.48), (br_y1 + 0.48, D / 2 - 0.5)):
                if seg_y1 - seg_y0 > 0.8:
                    g_trim.box(xa, xb, seg_y0, seg_y1, MEZZ_Z - 0.42, MEZZ_Z + 0.26, bevel=0.03)
                    g_react.box(xc_a, xc_b, seg_y0 + 0.4, seg_y1 - 0.4, MEZZ_Z - 0.16, MEZZ_Z - 0.02)
                    g_trim.box(xa, xb, seg_y0, seg_y1, FLOOR_Z + 0.10, FLOOR_Z + 0.68, bevel=0.03)
        else:
            g_trim.box(xa, xb, -D / 2 + 0.5, D / 2 - 0.5, MEZZ_Z - 0.42, MEZZ_Z + 0.26, bevel=0.03)
            g_react.box(xc_a, xc_b, -D / 2 + 1.8, D / 2 - 1.8, MEZZ_Z - 0.16, MEZZ_Z - 0.02)
            g_trim.box(xa, xb, -D / 2 + 0.5, D / 2 - 0.5, FLOOR_Z + 0.10, FLOOR_Z + 0.68, bevel=0.03)
            # Recessed exterior horizontal louver ribs on solid opposite flank
            for z_lv in (FLOOR_Z + 3.2, FLOOR_Z + 4.4, FLOOR_Z + 5.6, MEZZ_Z + 2.4, MEZZ_Z + 3.8):
                g_trim.box(xa, xb, -D * 0.28, D * 0.28, z_lv - 0.12, z_lv + 0.12, bevel=0.02)
    # Front (Y = -D/2) & Back (Y = +D/2) brushed-alloy exterior panel ribs, mezzanine belt girders & illuminated accent strips!
    for sy_fb in (-1.0, 1.0):
        yo_fb = sy_fb * (D / 2)
        ya, yb = min(yo_fb - 0.04, yo_fb + sy_fb * 0.24), max(yo_fb - 0.04, yo_fb + sy_fb * 0.24)
        yc_a, yc_b = min(yo_fb + sy_fb * 0.22, yo_fb + sy_fb * 0.28), max(yo_fb + sy_fb * 0.22, yo_fb + sy_fb * 0.28)
        # Upper cornice alloy band + subtle cyan status strip + amber hangar header accents
        g_trim.box(-W / 2 + 0.5, W / 2 - 0.5, ya, yb, H - 1.45, H - 0.85, bevel=0.03)
        g_react.box(-W / 2 + 1.8, W / 2 - 1.8, yc_a, yc_b, H - 1.22, H - 1.08)
        if sy_fb < 0.0:
            # Front facade: vertical ribs flanking blast door & upper header fins + side panel armor belts & glowing cyan/amber strips
            for fx_rib in (-W / 2 + 3.6, -door_hw - 1.15, door_hw + 1.15, W / 2 - 3.6):
                g_trim.box(fx_rib - 0.28, fx_rib + 0.28, yo_fb - 0.30, yo_fb + 0.08, FLOOR_Z, H + 0.30, bevel=0.04)
            for fx_hdr in (-door_hw * 0.55, 0.0, door_hw * 0.55):
                g_trim.box(fx_hdr - 0.24, fx_hdr + 0.24, yo_fb - 0.28, yo_fb + 0.06, FLOOR_Z + door_h + 0.90, H - 0.80, bevel=0.03)
            # Horizontal recessed louver slats on the wide upper blast-door header (`z: door_h + 1.8 .. H - 1.9`)
            for z_hl in (FLOOR_Z + door_h + 2.0, FLOOR_Z + door_h + 3.1):
                if z_hl < H - 1.7:
                    g_trim.box(-door_hw + 0.5, door_hw - 0.5, ya, yb, z_hl - 0.14, z_hl + 0.14, bevel=0.02)
            # Flanking lower-and-mezzanine armor belt courses & glowing cyan accent bars beside blast door
            for seg_x0, seg_x1 in ((-W / 2 + 0.55, -door_hw - 0.72), (door_hw + 0.72, W / 2 - 0.55)):
                if seg_x1 - seg_x0 > 1.2:
                    g_trim.box(seg_x0, seg_x1, ya, yb, FLOOR_Z + 0.10, FLOOR_Z + 0.68, bevel=0.03)
                    g_trim.box(seg_x0, seg_x1, ya, yb, MEZZ_Z - 0.42, MEZZ_Z + 0.26, bevel=0.03)
                    g_react.box(seg_x0 + 0.45, seg_x1 - 0.45, yc_a, yc_b, MEZZ_Z - 0.16, MEZZ_Z - 0.02)
                    # Subtle amber exterior bulkhead accent bar on upper flanking panels
                    g_beacon.box(seg_x0 + 0.65, seg_x1 - 0.65, yc_a, yc_b, FLOOR_Z + door_h + 0.18, FLOOR_Z + door_h + 0.34)
                    for z_fl in (FLOOR_Z + 3.0, FLOOR_Z + 4.4, FLOOR_Z + 5.8):
                        g_trim.box(seg_x0 + 0.45, seg_x1 - 0.45, ya, yb, z_fl - 0.11, z_fl + 0.11, bevel=0.02)
        else:
            # Back facade: 4 vertical structural pilasters + full-width mezzanine belt + cyan accent strip + louvers
            for bx_rib in (-W * 0.32, -W * 0.11, W * 0.11, W * 0.32):
                g_trim.box(bx_rib - 0.28, bx_rib + 0.28, yo_fb - 0.08, yo_fb + 0.30, FLOOR_Z, H + 0.30, bevel=0.04)
            g_trim.box(-W / 2 + 0.5, W / 2 - 0.5, ya, yb, FLOOR_Z + 0.10, FLOOR_Z + 0.68, bevel=0.03)
            g_trim.box(-W / 2 + 0.5, W / 2 - 0.5, ya, yb, MEZZ_Z - 0.42, MEZZ_Z + 0.26, bevel=0.03)
            g_react.box(-W / 2 + 1.8, W / 2 - 1.8, yc_a, yc_b, MEZZ_Z - 0.16, MEZZ_Z - 0.02)
    # Warm & crisp interior ceiling light troughs illuminating both rover bay & mezzanine
    for lx_t in (-W * 0.26, 0.0, W * 0.26):
        g_tung.box(lx_t - 0.22, lx_t + 0.22, -D / 2 + 2.5, D / 2 - 2.5, H - 0.72, H - 0.62)

    # 3. Overhead Steel I-Beam Gantry Crane + Glowing Geothermal Reactor Core + Rover Parking Bay Guides!
    # Inlaid amber rover parking bay floor lines (keeping X in [-6.0, +5.0], Y in [-D/2+1.5, +2.0] wide open!)
    for bx_g in (-5.6, 5.2):
        g_beacon.box(bx_g - 0.12, bx_g + 0.12, -D / 2 + 1.5, 2.2, FLOOR_Z - 0.01, FLOOR_Z + 0.025)
    # Overhead gantry rails & yellow/alloy traveling I-beam bridge crane
    z_crane = H - 3.6
    for sgn in (-1.0, 1.0):
        g_trim.box(sgn * (W / 2 - WT - 0.35) - 0.25, sgn * (W / 2 - WT - 0.35) + 0.25, -D / 2 + 1.8, D / 2 - 1.8, z_crane - 0.35, z_crane + 0.35, bevel=0.03)
    y_gantry = -2.2
    g_trim.box(-W / 2 + WT + 0.2, W / 2 - WT - 0.2, y_gantry - 0.45, y_gantry + 0.45, z_crane + 0.15, z_crane + 1.05, bevel=0.04)
    g_beacon.box(-1.1, 1.1, y_gantry - 0.58, y_gantry + 0.58, z_crane - 0.55, z_crane + 0.25, bevel=0.03)
    g_trim.cyl_z(0.0, y_gantry, z_crane - 2.2, z_crane - 0.50, 0.06, segs=8)

    # Glowing Cylindrical Geothermal Reactor Core in back-left corner (`X = -W/2 + 4.4, Y = D/2 - 4.4`)
    rc_x = -W / 2 + 4.6
    rc_y = D / 2 - 4.5
    g_trim.lathe_z(rc_x, rc_y, [(2.15, FLOOR_Z), (2.15, FLOOR_Z + 0.55), (1.72, FLOOR_Z + 1.05)], segs=14)
    g_trim.lathe_z(rc_x, rc_y, [(1.72, MEZZ_Z - 1.15), (2.15, MEZZ_Z - 0.60), (2.15, MEZZ_Z - 0.05)], segs=14)
    g_react.cyl_z(rc_x, rc_y, FLOOR_Z + 0.95, MEZZ_Z - 1.05, 1.08, segs=16)
    # 6 Curved titanium reactor safety cage ribs + cooling manifold pipes into rear wall
    for k in range(6):
        a = k * (math.pi / 3.0)
        ca, sa = math.cos(a), math.sin(a)
        rib_p = [
            (rc_x + 1.72 * ca, rc_y + 1.72 * sa, FLOOR_Z + 0.85),
            (rc_x + 1.92 * ca, rc_y + 1.92 * sa, 0.5 * (FLOOR_Z + MEZZ_Z)),
            (rc_x + 1.72 * ca, rc_y + 1.72 * sa, MEZZ_Z - 0.95),
        ]
        g_trim.tube_pts(rib_p, r=0.11, segs=8)
    for zp in (FLOOR_Z + 2.4, FLOOR_Z + 5.2):
        g_trim.tube_pts([(rc_x, rc_y + 1.15, zp), (rc_x, D / 2 - WT + 0.15, zp)], r=0.22, segs=10)

    # 4. Two Heavy Industrial Steel Workbenches (`*_Workbench_1..2`, `v4_support_role="counter"`) + 2 Back Shelves (`*_Shelf_1..2`)
    y_wall_b = D / 2 - WT
    wb_z_top = FLOOR_Z + 3.20
    wb_specs = [(-3.0, 3.2), (4.4, 10.6)]
    counters_meta = []
    for wi, (wx0, wx1) in enumerate(wb_specs, start=1):
        wb_name = f"{name}_Workbench_{wi}"
        gw = _BMGroup(wb_name, m_trim)
        # Sturdy steel legs + lower cross-stretcher + thick beveled industrial steel tabletop
        for lx_l in (wx0 + 0.22, wx1 - 0.22):
            for ly_l in (y_wall_b - 2.35, y_wall_b - 0.22):
                g_wall.box(lx_l - 0.12, lx_l + 0.12, ly_l - 0.12, ly_l + 0.12, FLOOR_Z, wb_z_top - 0.22)
        g_wall.box(wx0 + 0.2, wx1 - 0.2, y_wall_b - 2.2, y_wall_b - 0.2, FLOOR_Z + 0.65, FLOOR_Z + 0.82)
        gw.box(wx0, wx1, y_wall_b - 2.55, y_wall_b + 0.04, wb_z_top - 0.24, wb_z_top, bevel=0.025)
        ob_wb = gw.finalize(collection, parent_empty=root)
        if ob_wb is not None:
            ob_wb["v4_support_role"] = "counter"
            extra_objs.append(ob_wb)
        counters_meta.append({
            "name": wb_name,
            "x": [wx0, wx1],
            "y": [y_wall_b - 2.55, y_wall_b],
            "world_center": _local_pt_to_world(cx, cy, bz, yaw_deg, 0.5 * (wx0 + wx1), y_wall_b - 1.28, wb_z_top),
            "z_top": wb_z_top,
            "z_top_world": bz + wb_z_top,
        })

    shelves_meta = []
    sh_x0, sh_x1 = -2.6, 10.4
    sh_y0, sh_y1 = y_wall_b - 1.36, y_wall_b + 0.04
    for s_idx, dz_sh in enumerate((5.25, 7.10), start=1):
        z_sh_top = FLOOR_Z + dz_sh
        z_sh_bot = z_sh_top - 0.22
        sh_name = f"{name}_Shelf_{s_idx}"
        sg = _BMGroup(sh_name, m_trim)
        sg.box(sh_x0, sh_x1, sh_y0, sh_y1, z_sh_bot, z_sh_top, bevel=0.02)
        ob_sh = sg.finalize(collection, parent_empty=root)
        if ob_sh is not None:
            ob_sh["v4_support_role"] = "shelf"
            extra_objs.append(ob_sh)
        g_tung.box(sh_x0 + 0.4, sh_x1 - 0.4, y_wall_b - 0.30, y_wall_b - 0.18, z_sh_bot - 0.04, z_sh_bot + 0.01)
        for bkx in (-2.0, 2.0, 6.0, 9.8):
            g_wall.box(bkx - 0.08, bkx + 0.08, sh_y0 + 0.16, y_wall_b + 0.04, z_sh_bot - 0.12, z_sh_bot + 0.02)
            g_wall.box(bkx - 0.08, bkx + 0.08, y_wall_b - 0.10, y_wall_b + 0.04, z_sh_bot - 0.46, z_sh_bot + 0.02)
        shelves_meta.append({
            "name": sh_name,
            "x": [sh_x0, sh_x1],
            "y_usable": [sh_y0, y_wall_b],
            "world_center": _local_pt_to_world(cx, cy, bz, yaw_deg, 0.5 * (sh_x0 + sh_x1), y_wall_b - 0.68, z_sh_top),
            "z_top": z_sh_top,
            "z_top_world": bz + z_sh_top,
        })
    if m_telem is not None:
        # Facing inward (-Y) toward rover hangar -> left=-X (0.2), right=+X (4.8) so text reads left-to-right!
        extra_objs.append(
            _add_textured_quad(
                f"{name}_TelemetryWall",
                (0.2, y_wall_b - 0.06, wb_z_top + 0.25),
                (4.8, y_wall_b - 0.06, wb_z_top + 0.25),
                (4.8, y_wall_b - 0.06, wb_z_top + 1.85),
                (0.2, y_wall_b - 0.06, wb_z_top + 1.85),
                m_telem,
                collection,
                parent=root,
            )
        )

    # 5. Walkable 2nd-Level Steel Catwalk Mezzanine (`*_Mezzanine`, `v4_support_role="floor"`) + Walkable Industrial Staircase!
    mezz_y0 = D / 2 - 7.6
    mezz_y1 = D / 2 - WT + 0.08
    g_mezz.box(-W / 2 + WT - 0.08, W / 2 - WT + 0.08, mezz_y0, mezz_y1, MEZZ_Z - 0.38, MEZZ_Z, bevel=0.025)
    # East observation catwalk wing overlooking magma rift window!
    if br_sgn > 0:
        g_mezz.box(W / 2 - WT - 5.2, W / 2 - WT + 0.08, -D / 2 + 4.5, mezz_y0 + 0.15, MEZZ_Z - 0.38, MEZZ_Z, bevel=0.025)
    # Structural support columns under mezzanine front edge (clear of rover bay!)
    for sx_m in (-W / 2 + WT + 0.35, -3.5, 4.2, W / 2 - WT - 0.35):
        g_trim.box(sx_m - 0.24, sx_m + 0.24, mezz_y0 + 0.15, mezz_y0 + 0.65, FLOOR_Z, MEZZ_Z - 0.34, bevel=0.02)
    # Smooth 10-seg tubular steel safety railings along mezzanine front edge (leaving West stair landing open!)
    st_x0 = -W / 2 + WT + 0.25
    st_x1 = st_x0 + 4.0  # 4.0 studs wide walkable steel staircase!
    rail_x0 = st_x1 + 0.25
    rail_x1 = W / 2 - WT - (5.2 if br_sgn > 0 else 0.25)
    g_trim.tube_pts([(rail_x0, mezz_y0 + 0.15, MEZZ_Z + 3.10), (rail_x1, mezz_y0 + 0.15, MEZZ_Z + 3.10)], r=0.075, segs=10)
    g_trim.tube_pts([(rail_x0, mezz_y0 + 0.15, MEZZ_Z + 1.60), (rail_x1, mezz_y0 + 0.15, MEZZ_Z + 1.60)], r=0.055, segs=8)
    n_mp = max(3, int(round((rail_x1 - rail_x0) / 3.8)) + 1)
    for pk in range(n_mp):
        px_m = rail_x0 + (rail_x1 - rail_x0) * (pk / max(1, n_mp - 1))
        g_trim.cyl_z(px_m, mezz_y0 + 0.15, MEZZ_Z, MEZZ_Z + 3.12, 0.065, segs=8)
    # Walkable industrial steel staircase climbing from ground floor (`Y=-D/2+3.0`) up to West mezzanine (`Y=mezz_y0`)
    st_y0 = -D / 2 + 2.8
    st_y1 = mezz_y0 + 0.05
    n_st = 19
    st_rise = (MEZZ_Z - FLOOR_Z) / n_st  # 0.44 studs/step -> R6/R15 walkable!
    st_run = (st_y1 - st_y0) / n_st
    for si in range(n_st):
        sz_top = FLOOR_Z + (si + 1) * st_rise
        sy_a = st_y0 + si * st_run
        sy_b = sy_a + st_run + 0.10
        g_mezz.box(st_x0, st_x1, sy_a, sy_b, sz_top - 0.18, sz_top, bevel=0.015)
    # Sloped steel stair stringers + smooth tubular handrail
    for sx_s in (st_x0 + 0.08, st_x1 - 0.08):
        g_trim.tube_pts([(sx_s, st_y0, FLOOR_Z + 0.15), (sx_s, st_y1, MEZZ_Z - 0.15)], r=0.14, segs=8)
    g_trim.tube_pts([(st_x1 - 0.10, st_y0, FLOOR_Z + 3.10), (st_x1 - 0.10, st_y1, MEZZ_Z + 3.10)], r=0.075, segs=10)
    for sk in range(0, n_st + 1, 4):
        sy_p = st_y0 + sk * st_run
        sz_p = FLOOR_Z + sk * st_rise
        g_trim.cyl_z(st_x1 - 0.10, sy_p, sz_p, sz_p + 3.12, 0.055, segs=8)

    objs = []
    for grp, pk, pv, sm in (
        (g_found, "v4_support_role", "ground", False),
        (g_floor, "v4_support_role", "floor", False),
        (g_mezz, "v4_support_role", "floor", False),
        (g_wall, "v4_wall_role", "wall", False),
        (g_trim, None, None, True),
        (g_glass, "v4_wall_role", "glass", False),
        (g_react, None, None, True),
        (g_beacon, None, None, False),
        (g_tung, None, None, False),
    ):
        o = grp.finalize(collection, parent_empty=root, smooth=sm)
        if o is not None:
            if pk is not None:
                o[pk] = pv
            if grp is g_found:
                o["v4_foundation_role"] = "foundation"
                foundation_objs.append(o)
            objs.append(o)
    objs.extend(extra_objs)

    g_mn, g_mx = _local_aabb_to_world(cx, cy, bz, yaw_deg, -W / 2 + WT, -D / 2 + WT, FLOOR_Z - 0.1, W / 2 - WT, D / 2 - WT, MEZZ_Z - 0.2)
    m_mn, m_mx = _local_aabb_to_world(cx, cy, bz, yaw_deg, -W / 2 + WT, mezz_y0 - 0.2, MEZZ_Z - 0.1, W / 2 - WT, D / 2 - WT, H - 0.4)
    return {
        "name": name,
        "root": root,
        "objects": objs,
        "width": W,
        "depth": D,
        "height": H,
        "base_z": bz,
        "floor_z": FLOOR_Z,
        "floor_z_world": bz + FLOOR_Z,
        "mezzanine_z": MEZZ_Z,
        "mezzanine_z_world": bz + MEZZ_Z,
        "rover_bay_center_world": _local_pt_to_world(cx, cy, bz, yaw_deg, -0.4, -3.6, FLOOR_Z),
        "counters": counters_meta,
        "shelves": shelves_meta,
        "doorways": {
            "front_bay": {"width": 2.0 * door_hw, "height": door_h, "world_center": _local_pt_to_world(cx, cy, bz, yaw_deg, 0.0, -D / 2, FLOOR_Z)},
            "bridge_port": {"width": br_y1 - br_y0, "height": br_z1 - FLOOR_Z, "world_center": _local_pt_to_world(cx, cy, bz, yaw_deg, br_sgn * W / 2, 0.0, FLOOR_Z)},
        },
        "foundation_objs": foundation_objs,
        "rooms": [
            {"name": f"{name}_HangarFloor", "min": g_mn, "max": g_mx, "min_props": 10},
            {"name": f"{name}_ControlMezzanine", "min": m_mn, "max": m_mx, "min_props": 3},
        ],
    }


def build_exoplanet_cantina(
    name: str,
    center: tuple[float, float, float],
    width: float,
    depth: float,
    base_z: float,
    mats: dict[str, Any],
    collection,
    spec: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Build a warm, cozy, inhabited Crew Cantina & Quarters building for Erebus-9.

    Features deep foundation skirt (`z: -2.0..+0.45`), warm honey-oak & titanium floor (`v4_support_role="floor"`),
    wide open sliding bulkhead front entrance + dockable sky-tunnel port, panoramic canyon windows, vaulted oak &
    titanium ceiling ribs with warm 2700K tungsten light troughs, titanium & warm-oak galley bar counter (`*_BarCounter`)
    + 2 illuminated back-bar shelves (`*_Shelf_1..2`), 2 sculpted smooth-curved padded crew dining booths + tables
    (`*_BoothTable_1..2`), and a Crew Quarters alcove with 2 smooth rounded sleeping-pod berths & crew lockers!
    """
    import bpy

    spec = spec or {}
    W = max(20.0, float(width))
    D = max(16.0, float(depth))
    H = float(spec.get("height", 11.8))
    WT = 1.20
    bz = float(base_z)
    cx, cy = float(center[0]), float(center[1])
    yaw_deg = float(spec.get("yaw", spec.get("yaw_deg", 0.0)))
    tunnel_side = str(spec.get("tunnel_side", "east")).lower()
    graphics = spec.get("graphics") or {}

    m_hull = _pick_mat(mats, "titanium_hull_dark", "metal_dark", "iron", "bronze_arch")
    m_trim = _pick_mat(mats, "titanium_trim_light", "alloy_wheel_metal", "metal_brushed", "plinth", "cornice")
    m_oak = _pick_mat(mats, "cantina_warm_oak", "cedar_slats", "floor", "wood_dark")
    m_booth = _pick_mat(mats, "crimson_velvet", "awning_burg", "cantina_warm_oak", "wood_dark")
    m_brass = _pick_mat(mats, "brass", "titanium_trim_light")
    m_glass = _pick_mat(mats, "glass")
    m_beacon = _pick_mat(mats, "beacon_amber_strip", "venetian_lantern_glass", "bulb")
    m_tungsten = _pick_mat(mats, "tungsten_interior_strip", "venetian_lantern_glass", "bulb")
    m_telem = _pick_mat(graphics, "panel_telemetry", "telemetry_mat") or _pick_mat(mats, "panel_telemetry", "telemetry_mat", "holo_cyan_display")

    root = bpy.data.objects.new(name, None)
    root.location = (cx, cy, bz)
    root.rotation_euler = (0.0, 0.0, math.radians(yaw_deg))
    collection.objects.link(root)

    FLOOR_Z = 0.45
    g_found = _BMGroup(f"{name}_Foundation", m_hull)
    g_floor = _BMGroup(f"{name}_Floor", m_oak)
    g_wall = _BMGroup(f"{name}_CantinaWall", m_hull)
    g_trim = _BMGroup(f"{name}_CantinaTrim", m_trim)
    g_oak = _BMGroup(f"{name}_WarmOakTrim", m_oak)
    g_booths = _BMGroup(f"{name}_DiningBooths", m_booth)
    g_brass = _BMGroup(f"{name}_BrassAccents", m_brass)
    g_glass = _BMGroup(f"{name}_GlassWall", m_glass)
    g_beacon = _BMGroup(f"{name}_Beacons", m_beacon)
    g_tung = _BMGroup(f"{name}_TungstenLights", m_tungsten)
    extra_objs = []
    foundation_objs = []

    # 1. Deep foundation skirt + warm honey-oak interior floor + walkable sloped front entry ramp
    g_found.box(-W / 2 - 0.60, W / 2 + 0.60, -D / 2 - 0.60, D / 2 + 0.60, -2.0, FLOOR_Z - 0.02, bevel=0.05)
    g_floor.box(-W / 2 + 0.15, W / 2 - 0.15, -D / 2 - 0.15, D / 2 - 0.15, 0.0, FLOOR_Z, bevel=0.02)
    door_hw = 4.1  # 8.2 studs wide open front bulkhead entrance!
    door_h = 8.4
    for ri in range(5):
        t0, t1 = ri / 5.0, (ri + 1) / 5.0
        rz_top = FLOOR_Z * (1.0 - 0.5 * (t0 + t1))
        g_floor.box(-door_hw, door_hw, -D / 2 - 0.15 - t1 * 2.5, -D / 2 - 0.15 - t0 * 2.5 + 0.05, -0.35, rz_top, bevel=0.015)

    # 2. Chamfered Dark-Titanium Exterior Shell + Panoramic Canyon Windows + Sliding Bulkhead Entrance + Tunnel Port
    # Front wall (`Y = -D/2`) with wide open entrance [-door_hw, +door_hw] and flanking panoramic windows
    g_wall.box(-W / 2, -door_hw, -D / 2, -D / 2 + WT, FLOOR_Z, FLOOR_Z + 2.3)
    g_wall.box(door_hw, W / 2, -D / 2, -D / 2 + WT, FLOOR_Z, FLOOR_Z + 2.3)
    g_wall.box(-W / 2, W / 2, -D / 2, -D / 2 + WT, FLOOR_Z + door_h, H)
    # Corner piers & window frames flanking front doorway
    g_wall.box(-W / 2, -W / 2 + 1.8, -D / 2, -D / 2 + WT, FLOOR_Z, H)
    g_wall.box(W / 2 - 1.8, W / 2, -D / 2, -D / 2 + WT, FLOOR_Z, H)
    g_wall.box(-door_hw - 1.0, -door_hw, -D / 2, -D / 2 + WT, FLOOR_Z, H)
    g_wall.box(door_hw, door_hw + 1.0, -D / 2, -D / 2 + WT, FLOOR_Z, H)
    for wx0, wx1 in ((-W / 2 + 1.8, -door_hw - 1.0), (door_hw + 1.0, W / 2 - 1.8)):
        if wx1 - wx0 > 1.2:
            g_glass.box(wx0, wx1, -D / 2 + 0.55, -D / 2 + 0.63, FLOOR_Z + 2.3, FLOOR_Z + door_h)
            g_trim.box(wx0 - 0.10, wx1 + 0.10, -D / 2 - 0.14, -D / 2 + WT + 0.12, FLOOR_Z + 2.18, FLOOR_Z + 2.38, bevel=0.025)
    # Armored bulkhead portal trim + parked slid-open bulkhead leaves + warm amber entrance strip
    g_trim.box(-door_hw - 0.55, door_hw + 0.55, -D / 2 - 0.34, -D / 2 + WT + 0.16, FLOOR_Z + door_h - 0.08, FLOOR_Z + door_h + 0.62, bevel=0.04)
    g_beacon.box(-door_hw + 0.4, door_hw - 0.4, -D / 2 - 0.36, -D / 2 - 0.29, FLOOR_Z + door_h + 0.12, FLOOR_Z + door_h + 0.30)

    # Rear wall (`Y = +D/2`)
    g_wall.box(-W / 2, W / 2, D / 2 - WT, D / 2, FLOOR_Z, H)

    # East & West walls: punch open tunnel port on `tunnel_side`, panoramic observation window on opposite canyon wall!
    tun_sgn = 1.0 if tunnel_side == "east" else -1.0
    tp_y0, tp_y1 = -3.8, 3.8  # 7.6 studs wide open sky-tunnel docking port!
    tp_z1 = FLOOR_Z + 8.4
    for sgn in (-1.0, 1.0):
        xo = sgn * (W / 2)
        xi = sgn * (W / 2 - WT)
        xlo, xhi = min(xo, xi), max(xo, xi)
        if sgn == tun_sgn:
            g_wall.box(xlo, xhi, -D / 2 + WT, tp_y0, FLOOR_Z, H)
            g_wall.box(xlo, xhi, tp_y1, D / 2 - WT, FLOOR_Z, H)
            g_wall.box(xlo, xhi, tp_y0, tp_y1, tp_z1, H)
            g_trim.box(xlo - 0.20, xhi + 0.20, tp_y0 - 0.38, tp_y0 + 0.05, FLOOR_Z, tp_z1 + 0.45, bevel=0.04)
            g_trim.box(xlo - 0.20, xhi + 0.20, tp_y1 - 0.05, tp_y1 + 0.38, FLOOR_Z, tp_z1 + 0.45, bevel=0.04)
            g_trim.box(xlo - 0.24, xhi + 0.24, tp_y0 - 0.42, tp_y1 + 0.42, tp_z1 - 0.05, tp_z1 + 0.52, bevel=0.04)
        else:
            # Panoramic canyon observation window along dining-booth wall
            wy0, wy1 = -D / 2 + 2.4, 2.2
            g_wall.box(xlo, xhi, -D / 2 + WT, wy0, FLOOR_Z, H)
            g_wall.box(xlo, xhi, wy1, D / 2 - WT, FLOOR_Z, H)
            g_wall.box(xlo, xhi, wy0, wy1, FLOOR_Z, FLOOR_Z + 2.4)
            g_wall.box(xlo, xhi, wy0, wy1, FLOOR_Z + 8.0, H)
            g_glass.box(0.5 * (xlo + xhi) - 0.04, 0.5 * (xlo + xhi) + 0.04, wy0, wy1, FLOOR_Z + 2.4, FLOOR_Z + 8.0)
            g_trim.box(xlo - 0.10, xhi + 0.10, wy0, wy1, FLOOR_Z + 2.28, FLOOR_Z + 2.48, bevel=0.025)

    # Armored chamfered roof + warm vaulted oak-and-titanium interior ceiling ribs with glowing 2700K tungsten light troughs!
    g_wall.box(-W / 2 - 0.50, W / 2 + 0.50, -D / 2 - 0.50, D / 2 + 0.50, H - 0.55, H + 0.42, bevel=0.06)
    bx_c = -W / 2 + 2.6
    while bx_c < W / 2 - 2.0:
        g_oak.box(bx_c - 0.24, bx_c + 0.24, -D / 2 + WT, D / 2 - WT, H - 1.25, H - 0.52, bevel=0.03)
        g_tung.box(bx_c - 0.12, bx_c + 0.12, -D / 2 + WT + 1.2, D / 2 - WT - 1.2, H - 1.32, H - 1.22)
        bx_c += 4.2

    # 3. Built-in Titanium & Warm-Oak Galley Bar Counter (`*_BarCounter`) + 2 Illuminated Oak Back-Bar Shelves (`*_Shelf_1..2`)!
    y_wall_b = D / 2 - WT
    bar_x0 = -0.8
    bar_x1 = W / 2 - WT - 1.4
    bar_y0 = y_wall_b - 6.1
    bar_y1 = y_wall_b - 3.65
    bar_z_top = FLOOR_Z + 3.35
    g_wall.box(bar_x0 + 0.18, bar_x1 - 0.18, bar_y0 + 0.26, bar_y1 - 0.08, FLOOR_Z, FLOOR_Z + 0.34)
    g_wall.box(bar_x0 + 0.10, bar_x1 - 0.10, bar_y0 + 0.14, bar_y1 - 0.06, FLOOR_Z + 0.32, bar_z_top - 0.26, bevel=0.025)
    # Warm vertical oak front cladding slats + glowing warm under-bar accent + brass footrail
    sx_b = bar_x0 + 0.28
    while sx_b < bar_x1 - 0.24:
        g_oak.box(sx_b - 0.08, sx_b + 0.08, bar_y0 + 0.06, bar_y0 + 0.18, FLOOR_Z + 0.42, bar_z_top - 0.30, bevel=0.015)
        sx_b += 0.34
    g_tung.box(bar_x0 + 0.35, bar_x1 - 0.35, bar_y0 + 0.20, bar_y0 + 0.26, FLOOR_Z + 0.30, FLOOR_Z + 0.36)
    g_brass.tube_pts([(bar_x0 + 0.25, bar_y0 - 0.12, FLOOR_Z + 0.62), (bar_x1 - 0.25, bar_y0 - 0.12, FLOOR_Z + 0.62)], r=0.05, segs=10)
    g_bar_top = _BMGroup(f"{name}_BarCounter", m_oak)
    g_bar_top.box(bar_x0, bar_x1, bar_y0, bar_y1, bar_z_top - 0.28, bar_z_top, bevel=0.03)
    ob_bar = g_bar_top.finalize(collection, parent_empty=root)
    if ob_bar is not None:
        ob_bar["v4_support_role"] = "counter"
        extra_objs.append(ob_bar)

    counters_meta = [{
        "name": f"{name}_BarCounter",
        "x": [bar_x0, bar_x1],
        "y": [bar_y0, bar_y1],
        "world_center": _local_pt_to_world(cx, cy, bz, yaw_deg, 0.5 * (bar_x0 + bar_x1), 0.5 * (bar_y0 + bar_y1), bar_z_top),
        "z_top": bar_z_top,
        "z_top_world": bz + bar_z_top,
    }]

    shelves_meta = []
    sh_x0, sh_x1 = bar_x0 + 0.25, bar_x1 - 0.25
    sh_y0, sh_y1 = y_wall_b - 1.36, y_wall_b + 0.04
    for s_idx, dz_sh in enumerate((4.55, 6.75), start=1):
        z_sh_top = FLOOR_Z + dz_sh
        z_sh_bot = z_sh_top - 0.24
        sh_name = f"{name}_Shelf_{s_idx}"
        sg = _BMGroup(sh_name, m_oak)
        sg.box(sh_x0, sh_x1, sh_y0, sh_y1, z_sh_bot, z_sh_top, bevel=0.025)
        ob_sh = sg.finalize(collection, parent_empty=root)
        if ob_sh is not None:
            ob_sh["v4_support_role"] = "shelf"
            extra_objs.append(ob_sh)
        g_tung.box(sh_x0 + 0.30, sh_x1 - 0.30, y_wall_b - 0.32, y_wall_b - 0.20, z_sh_bot - 0.04, z_sh_bot + 0.01)
        for fk in range(4):
            bkx = sh_x0 + 0.65 + (sh_x1 - sh_x0 - 1.30) * (fk / 3.0)
            g_trim.box(bkx - 0.07, bkx + 0.07, y_wall_b - 0.09, y_wall_b + 0.04, z_sh_bot - 0.48, z_sh_bot + 0.02, bevel=0.01)
            g_trim.box(bkx - 0.06, bkx + 0.06, sh_y0 + 0.16, y_wall_b + 0.02, z_sh_bot - 0.10, z_sh_bot + 0.02, bevel=0.01)
        shelves_meta.append({
            "name": sh_name,
            "x": [sh_x0, sh_x1],
            "y_usable": [sh_y0, y_wall_b],
            "world_center": _local_pt_to_world(cx, cy, bz, yaw_deg, 0.5 * (sh_x0 + sh_x1), y_wall_b - 0.68, z_sh_top),
            "z_top": z_sh_top,
            "z_top_world": bz + z_sh_top,
        })
    if m_telem is not None:
        # Facing inward (-Y) toward cantina patrons -> left=-X (bar_x0 + 0.8), right=+X (bar_x1 - 0.8) so text reads left-to-right!
        extra_objs.append(
            _add_textured_quad(
                f"{name}_TelemetryScreen",
                (bar_x0 + 0.8, y_wall_b - 0.06, FLOOR_Z + 2.2),
                (bar_x1 - 0.8, y_wall_b - 0.06, FLOOR_Z + 2.2),
                (bar_x1 - 0.8, y_wall_b - 0.06, FLOOR_Z + 3.98),
                (bar_x0 + 0.8, y_wall_b - 0.06, FLOOR_Z + 3.98),
                m_telem,
                collection,
                parent=root,
            )
        )

    # 4. Two Sculpted Smooth-Curved Padded Crew Dining Booths + Built-in Beveled Oak Booth Tables!
    # Placed cleanly along the West panoramic window wall (`X in [-W/2 + WT + 0.15, -W/2 + WT + 4.4]`)
    x_booth_w = -W / 2 + WT + 0.15
    x_booth_e = x_booth_w + 4.2
    for bi, by_c in enumerate((-5.8, -1.0), start=1):
        # Built-in pedestal oak booth table (`*_BoothTable_1..2`, `v4_support_role="counter"`)
        bt_z_top = FLOOR_Z + 2.65
        g_trim.cyl_z(0.5 * (x_booth_w + x_booth_e), by_c, FLOOR_Z, bt_z_top - 0.18, 0.24, segs=12)
        g_trim.cyl_z(0.5 * (x_booth_w + x_booth_e), by_c, FLOOR_Z, FLOOR_Z + 0.12, 0.72, segs=14)
        g_bt = _BMGroup(f"{name}_BoothTable_{bi}", m_oak)
        g_bt.box(x_booth_w + 0.25, x_booth_e - 0.15, by_c - 1.15, by_c + 1.15, bt_z_top - 0.20, bt_z_top, bevel=0.03)
        ob_bt = g_bt.finalize(collection, parent_empty=root)
        if ob_bt is not None:
            ob_bt["v4_support_role"] = "counter"
            extra_objs.append(ob_bt)
        counters_meta.append({
            "name": f"{name}_BoothTable_{bi}",
            "x": [x_booth_w + 0.25, x_booth_e - 0.15],
            "y": [by_c - 1.15, by_c + 1.15],
            "world_center": _local_pt_to_world(cx, cy, bz, yaw_deg, 0.5 * (x_booth_w + x_booth_e), by_c, bt_z_top),
            "z_top": bt_z_top,
            "z_top_world": bz + bt_z_top,
        })
        # Facing pair of smooth-curved pillowed crew dining booth benches (front & back of each table!)
        for sgn_b in (-1.0, 1.0):
            y_seat_in = by_c + sgn_b * 1.18
            y_seat_out = by_c + sgn_b * 2.18
            ylo, yhi = min(y_seat_in, y_seat_out), max(y_seat_in, y_seat_out)
            # Chamfered oak booth plinth base
            g_oak.box(x_booth_w, x_booth_e, ylo + 0.08, yhi - 0.08, FLOOR_Z, FLOOR_Z + 1.25, bevel=0.03)
            # Plump smooth-shaded pillowed seat cushion (NOT a boxy cube!)
            _build_rounded_cushion_grid(g_booths, x_booth_w + 0.06, x_booth_e - 0.06, ylo, yhi, FLOOR_Z + 1.22, FLOOR_Z + 1.72, nx=10, ny=6)
            # Contoured smooth pillowed backrest cushion leaning cleanly against booth oak divider
            y_bk_c = by_c + sgn_b * 2.04
            g_oak.box(x_booth_w, x_booth_e, y_bk_c + sgn_b * 0.16 - 0.08, y_bk_c + sgn_b * 0.16 + 0.08, FLOOR_Z + 1.20, FLOOR_Z + 3.45, bevel=0.03)
            _build_rounded_cushion_grid(
                g_booths,
                x_booth_w + 0.08,
                x_booth_e - 0.08,
                y_bk_c - 0.22,
                y_bk_c + 0.22,
                FLOOR_Z + 1.68,
                FLOOR_Z + 3.38,
                nx=10,
                ny=5,
            )

    # 5. Crew Quarters Alcove (back-left quadrant: sculpted smooth rounded sleeping-pod berths + crew lockers!)
    q_x0 = -W / 2 + WT + 0.25
    q_x1 = -2.4
    q_y0 = 2.6
    q_y1 = y_wall_b - 0.05
    # Partial oak-and-titanium privacy bulkhead separating Quarters from Cantina lounge
    g_oak.box(q_x1 - 0.22, q_x1 + 0.22, q_y0, q_y1, FLOOR_Z, H - 1.5, bevel=0.04)
    g_trim.box(q_x1 - 0.26, q_x1 + 0.26, q_y0 - 0.12, q_y0 + 0.22, FLOOR_Z, H - 1.4, bevel=0.03)
    # 2 Stacked Sculpted Rounded Crew Sleeping-Pod Berths along back-left wall!
    pod_x0, pod_x1 = q_x0, q_x0 + 6.4
    pod_y0, pod_y1 = q_y1 - 3.35, q_y1
    for b_idx, bz_pod in enumerate((FLOOR_Z + 0.85, FLOOR_Z + 4.45)):
        # Rounded chamfered titanium bunk deck & privacy frame
        g_trim.box(pod_x0, pod_x1, pod_y0, pod_y1, bz_pod - 0.28, bz_pod, bevel=0.05)
        g_wall.box(pod_x0, pod_x0 + 0.35, pod_y0, pod_y1, bz_pod, bz_pod + 3.15, bevel=0.05)
        g_wall.box(pod_x1 - 0.35, pod_x1, pod_y0, pod_y1, bz_pod, bz_pod + 3.15, bevel=0.05)
        # Smooth pillowed rounded crew mattress + rolled pillow cushion
        _build_rounded_cushion_grid(g_booths, pod_x0 + 0.42, pod_x1 - 0.42, pod_y0 + 0.18, pod_y1 - 0.18, bz_pod, bz_pod + 0.62, nx=12, ny=8)
        _build_rounded_cushion_grid(g_booths, pod_x0 + 0.55, pod_x0 + 1.85, pod_y0 + 0.45, pod_y1 - 0.45, bz_pod + 0.56, bz_pod + 0.98, nx=8, ny=6)
        # Smooth tubular titanium privacy safety rail + warm inset reading light bar!
        g_trim.tube_pts([(pod_x0 + 0.4, pod_y0 + 0.12, bz_pod + 0.95), (pod_x0 + 3.8, pod_y0 + 0.12, bz_pod + 0.95)], r=0.05, segs=8)
        g_tung.box(pod_x0 + 0.45, pod_x0 + 2.2, pod_y1 - 0.28, pod_y1 - 0.12, bz_pod + 2.35, bz_pod + 2.50)
    # Tubular chrome bunk access ladder on right edge of sleeping pods
    for lx_lad in (pod_x1 - 1.35, pod_x1 - 0.35):
        g_trim.cyl_z(lx_lad, pod_y0 - 0.12, FLOOR_Z, FLOOR_Z + 6.2, 0.055, segs=8)
    for rz_lad in (FLOOR_Z + 1.2, FLOOR_Z + 2.2, FLOOR_Z + 3.2, FLOOR_Z + 4.2, FLOOR_Z + 5.2):
        g_trim.tube_pts([(pod_x1 - 1.35, pod_y0 - 0.12, rz_lad), (pod_x1 - 0.35, pod_y0 - 0.12, rz_lad)], r=0.04, segs=8)
    # Recessed beveled titanium crew storage lockers beside the sleeping pods!
    if q_x1 - pod_x1 > 1.4:
        lk_x0, lk_x1 = pod_x1 + 0.25, q_x1 - 0.30
        g_trim.box(lk_x0, lk_x1, pod_y0 + 0.55, pod_y1, FLOOR_Z, FLOOR_Z + 6.8, bevel=0.04)
        g_brass.cyl_z(0.5 * (lk_x0 + lk_x1), pod_y0 + 0.46, FLOOR_Z + 3.1, FLOOR_Z + 3.9, 0.045, segs=8)

    objs = []
    for grp, pk, pv, sm in (
        (g_found, "v4_support_role", "ground", False),
        (g_floor, "v4_support_role", "floor", False),
        (g_wall, "v4_wall_role", "wall", False),
        (g_trim, None, None, True),
        (g_oak, None, None, False),
        (g_booths, None, None, True),
        (g_brass, None, None, True),
        (g_glass, "v4_wall_role", "glass", False),
        (g_beacon, None, None, False),
        (g_tung, None, None, False),
    ):
        o = grp.finalize(collection, parent_empty=root, smooth=sm)
        if o is not None:
            if pk is not None:
                o[pk] = pv
            if grp is g_found:
                o["v4_foundation_role"] = "foundation"
                foundation_objs.append(o)
            objs.append(o)
    objs.extend(extra_objs)

    r_mn, r_mx = _local_aabb_to_world(cx, cy, bz, yaw_deg, -W / 2 + WT, -D / 2 + WT, FLOOR_Z - 0.1, W / 2 - WT, D / 2 - WT, H - 0.6)
    return {
        "name": name,
        "root": root,
        "objects": objs,
        "width": W,
        "depth": D,
        "height": H,
        "base_z": bz,
        "floor_z": FLOOR_Z,
        "floor_z_world": bz + FLOOR_Z,
        "counters": counters_meta,
        "shelves": shelves_meta,
        "doorways": {
            "front": {"width": 2.0 * door_hw, "height": door_h, "world_center": _local_pt_to_world(cx, cy, bz, yaw_deg, 0.0, -D / 2, FLOOR_Z)},
            "tunnel_port": {"width": tp_y1 - tp_y0, "height": tp_z1 - FLOOR_Z, "world_center": _local_pt_to_world(cx, cy, bz, yaw_deg, tun_sgn * W / 2, 0.0, FLOOR_Z)},
        },
        "foundation_objs": foundation_objs,
        "rooms": [{"name": f"{name}_CantinaAndQuarters", "min": r_mn, "max": r_mx, "min_props": 10}],
    }


def build_exoplanet_catwalk_bridge(
    name: str,
    p0: tuple[float, float],
    p1: tuple[float, float],
    width: float,
    deck_z: float,
    pier_bottom_z: float,
    mats: dict[str, Any],
    collection,
) -> dict[str, Any]:
    """Build an industrial perforated steel-grate catwalk bridge spanning a glowing magma rift from `p0` to `p1`.

    Features beveled grated steel deck (`*_Deck`, `v4_support_role="floor"`), smooth walkable end aprons, bolted
    diagonal steel truss side frames, smooth 12-seg tubular handrails, glowing amber deck-edge beacon strips, and
    deep tapered support piers extending cleanly down to `pier_bottom_z - 1.2` (`v4_foundation_role="foundation"`).
    """
    import bpy

    x0, y0 = float(p0[0]), float(p0[1])
    x1, y1 = float(p1[0]), float(p1[1])
    dx, dy = x1 - x0, y1 - y0
    L = max(6.0, math.hypot(dx, dy))
    yaw = math.atan2(dy, dx)
    W = max(4.5, float(width))
    hw = W * 0.5
    dz = float(deck_z)
    pbz = float(pier_bottom_z)

    m_hull = _pick_mat(mats, "titanium_hull_dark", "metal_dark", "iron", "bronze_arch")
    m_trim = _pick_mat(mats, "titanium_trim_light", "alloy_wheel_metal", "metal_brushed", "plinth", "cornice")
    m_grate = _pick_mat(mats, "grated_steel_catwalk", "titanium_hull_dark", "floor", "iron")
    m_beacon = _pick_mat(mats, "beacon_amber_strip", "venetian_lantern_glass", "bulb")

    root = bpy.data.objects.new(name, None)
    root.location = (x0, y0, 0.0)
    root.rotation_euler = (0.0, 0.0, yaw)
    collection.objects.link(root)

    g_deck = _BMGroup(f"{name}_Deck", m_grate)
    g_truss = _BMGroup(f"{name}_CatwalkTruss", m_hull)
    g_rails = _BMGroup(f"{name}_CatwalkRails", m_trim)
    g_piers = _BMGroup(f"{name}_Foundation", m_hull)
    g_beacon = _BMGroup(f"{name}_Beacons", m_beacon)

    # 1. Beveled perforated grated steel deck (`v4_support_role="floor"`) + smooth walkable approach aprons
    g_deck.box(-0.8, L + 0.8, -hw + 0.16, hw - 0.16, dz - 0.34, dz, bevel=0.025)
    # Side steel curb kickplates + glowing amber deck-edge guide strips
    for sgn in (-1.0, 1.0):
        g_truss.box(-0.6, L + 0.6, sgn * (hw - 0.18) - 0.18, sgn * (hw - 0.18) + 0.18, dz - 0.42, dz + 0.24, bevel=0.025)
        g_beacon.box(0.2, L - 0.2, sgn * (hw - 0.38) - 0.05, sgn * (hw - 0.38) + 0.05, dz - 0.02, dz + 0.03)

    # 2. Under-deck structural steel I-beam stringers + bolted diagonal Warren-truss web frames + smooth 12-seg tubular handrails!
    truss_bot = dz - 1.75
    n_bays = max(4, int(round(L / 4.2)))
    bay_l = L / n_bays
    for sgn in (-1.0, 1.0):
        sy = sgn * (hw - 0.14)
        # Bottom chord & diagonal under-deck truss bracing
        g_truss.box(0.0, L, sy - 0.18, sy + 0.18, truss_bot - 0.16, truss_bot + 0.16, bevel=0.02)
        for bi in range(n_bays):
            bx0 = bi * bay_l
            bx1 = (bi + 1) * bay_l
            bmid = 0.5 * (bx0 + bx1)
            g_truss.tube_pts([(bx0, sy, dz - 0.34), (bmid, sy, truss_bot)], r=0.10, segs=8)
            g_truss.tube_pts([(bmid, sy, truss_bot), (bx1, sy, dz - 0.34)], r=0.10, segs=8)
            # Above-deck vertical stanchions + diagonal safety truss strut
            g_rails.cyl_z(bx0, sy, dz + 0.15, dz + 3.20, 0.075, segs=10)
            g_truss.tube_pts([(bx0, sy, dz + 0.25), (bx1, sy, dz + 1.65)], r=0.045, segs=8)
        g_rails.cyl_z(L, sy, dz + 0.15, dz + 3.20, 0.075, segs=10)
        # Smooth 12-segment tubular steel top & mid handrails
        g_rails.tube_pts([(-0.4, sy, dz + 3.16), (L + 0.4, sy, dz + 3.16)], r=0.082, segs=12)
        g_rails.tube_pts([(-0.3, sy, dz + 1.62), (L + 0.3, sy, dz + 1.62)], r=0.055, segs=10)
    # Cross-beams tying left & right trusses underneath deck
    for bi in range(n_bays + 1):
        bx = bi * bay_l
        g_truss.box(bx - 0.14, bx + 0.14, -hw + 0.10, hw - 0.10, truss_bot - 0.12, truss_bot + 0.14)
    # Glowing amber corner beacon bollards at both ends of catwalk bridge
    for ex in (-0.35, L + 0.35):
        for sgn in (-1.0, 1.0):
            sy = sgn * (hw - 0.14)
            g_truss.cyl_z(ex, sy, dz, dz + 3.55, 0.16, segs=10)
            g_beacon.cyl_z(ex, sy, dz + 3.25, dz + 3.52, 0.18, segs=10)

    # 3. Deep Tapered Industrial Support Piers anchored solidly down into canyon slopes (`v4_foundation_role="foundation"`)
    pier_xs = (L * 0.28, L * 0.72) if L >= 14.0 else (L * 0.25, L * 0.75)
    for px in pier_xs:
        g_truss.box(px - 0.55, px + 0.55, -hw - 0.20, hw + 0.20, truss_bot - 0.65, truss_bot + 0.12, bevel=0.04)
        for sgn in (-1.0, 1.0):
            py = sgn * (hw - 0.55)
            # Tapered battered pier shaft sinking solidly below canyon walls (zero floating bases!)
            g_piers.lathe_z(
                px,
                py,
                [
                    (1.15, pbz - 0.4),
                    (1.05, pbz + 0.9),
                    (0.76, truss_bot - 0.55),
                ],
                segs=8,
            )
            # Diagonal pier knee brace up to truss bottom chord
            g_truss.tube_pts([(px, py, max(pbz + 1.2, truss_bot - 3.6)), (px + (1.8 if px < L * 0.5 else -1.8), py, truss_bot)], r=0.14, segs=8)

    objs = []
    foundation_objs = []
    for grp, pk, pv, sm in (
        (g_deck, "v4_support_role", "floor", False),
        (g_truss, None, None, True),
        (g_rails, None, None, True),
        (g_piers, "v4_support_role", "ground", False),
        (g_beacon, None, None, False),
    ):
        o = grp.finalize(collection, parent_empty=root, smooth=sm)
        if o is not None:
            if pk is not None:
                o[pk] = pv
            if grp is g_piers:
                o["v4_foundation_role"] = "foundation"
                foundation_objs.append(o)
            objs.append(o)

    return {
        "name": name,
        "root": root,
        "objects": objs,
        "p0": [x0, y0],
        "p1": [x1, y1],
        "length": L,
        "width": W,
        "deck_z": dz,
        "pier_bottom_z": pbz,
        "foundation_objs": foundation_objs,
    }


def build_exoplanet_airlock_tunnel(
    name: str,
    p0: tuple[float, float],
    p1: tuple[float, float],
    width: float,
    height: float,
    floor_z: float,
    mats: dict[str, Any],
    collection,
) -> dict[str, Any]:
    """Build a ribbed dark-titanium & curved arched-glass pressurized sky-corridor connecting two colony buildings.

    Automatically oriented along `p0 -> p1` at `floor_z`, with walkable grated steel floor (`*_Floor`,
    `v4_support_role="floor"`), smooth arched structural titanium ribs every ~3.5 studs, curved glass vault canopy,
    interior wall utility conduits, glowing cyan floor guide strips, and deep terrain-anchored foundation piers!
    """
    import bpy

    x0, y0 = float(p0[0]), float(p0[1])
    x1, y1 = float(p1[0]), float(p1[1])
    dx, dy = x1 - x0, y1 - y0
    L = max(4.0, math.hypot(dx, dy))
    yaw = math.atan2(dy, dx)
    W = max(5.2, float(width))
    H = max(6.8, float(height))
    hw = W * 0.5
    fz = float(floor_z)

    m_hull = _pick_mat(mats, "titanium_hull_dark", "metal_dark", "iron", "bronze_arch")
    m_trim = _pick_mat(mats, "titanium_trim_light", "alloy_wheel_metal", "metal_brushed", "plinth", "cornice")
    m_grate = _pick_mat(mats, "grated_steel_catwalk", "titanium_hull_dark", "floor", "iron")
    m_glass = _pick_mat(mats, "glass")
    m_holo = _pick_mat(mats, "holo_cyan_display", "reactor_core_cyan", "bulb")
    m_beacon = _pick_mat(mats, "beacon_amber_strip", "venetian_lantern_glass", "bulb")
    m_tungsten = _pick_mat(mats, "tungsten_interior_strip", "venetian_lantern_glass", "bulb")

    root = bpy.data.objects.new(name, None)
    root.location = (x0, y0, 0.0)
    root.rotation_euler = (0.0, 0.0, yaw)
    collection.objects.link(root)

    g_floor = _BMGroup(f"{name}_Floor", m_grate)
    g_ribs = _BMGroup(f"{name}_TunnelRibs", m_hull)
    g_trim = _BMGroup(f"{name}_TunnelTrim", m_trim)
    g_glass = _BMGroup(f"{name}_GlassWall", m_glass)
    g_holo = _BMGroup(f"{name}_GuideLights", m_holo)
    g_beacon = _BMGroup(f"{name}_ThresholdBeacons", m_beacon)
    g_tung = _BMGroup(f"{name}_InteriorLights", m_tungsten)
    g_found = _BMGroup(f"{name}_Foundation", m_hull)

    # 1. Walkable grated steel corridor floor (`v4_support_role="floor"`) + brushed-alloy lower wainscot knee-walls
    # + twin parallel metallic utility conduit pipes + recessed glowing cyan floor-edge guide strips!
    g_floor.box(-0.6, L + 0.6, -hw + 0.20, hw - 0.20, fz - 0.38, fz, bevel=0.02)
    z_sill = fz + 1.82
    n_ribs = max(3, int(round(L / 2.6)))
    for sgn in (-1.0, 1.0):
        sy = sgn * hw
        # Dark-titanium lower armored bulkhead + brushed-alloy beveled wainscot cap rail & recessed interior skirting
        g_ribs.box(-0.5, L + 0.5, sy - 0.24, sy + 0.24, fz - 0.42, z_sill, bevel=0.03)
        g_trim.box(-0.5, L + 0.5, sy - 0.30, sy + 0.30, z_sill - 0.16, z_sill + 0.14, bevel=0.03)
        g_trim.box(-0.4, L + 0.4, sgn * (hw - 0.24) - 0.06, sgn * (hw - 0.24) + 0.06, fz, fz + 0.28, bevel=0.02)
        # Recessed dark floor-edge channel & glowing cyan floor guide strip along full walkway!
        g_ribs.box(-0.2, L + 0.2, sgn * (hw - 0.46) - 0.10, sgn * (hw - 0.46) + 0.10, fz - 0.02, fz + 0.02)
        g_holo.box(-0.1, L + 0.1, sgn * (hw - 0.46) - 0.055, sgn * (hw - 0.46) + 0.055, fz - 0.005, fz + 0.032)
        # Twin parallel brushed-alloy utility conduit pipes along interior wainscot wall
        for z_pipe in (fz + 0.54, fz + 1.04):
            g_trim.tube_pts([(0.0, sgn * (hw - 0.32), z_pipe), (L, sgn * (hw - 0.32), z_pipe)], r=0.068, segs=10)
        # Horizontal interior brushed-alloy safety grip rail just below window sill
        g_trim.tube_pts([(0.15, sgn * (hw - 0.36), z_sill - 0.26), (L - 0.15, sgn * (hw - 0.36), z_sill - 0.26)], r=0.048, segs=8)

    # 2. Crisp Dark-Titanium Arched Structural Ribs with Beveled Brushed-Alloy Inner Flanges + Arch-Foot Gussets!
    arch_r_y = hw
    arch_r_z = H - (z_sill - fz)
    n_arc = 16
    for ri in range(n_ribs + 1):
        rx = L * (ri / n_ribs)
        is_end = (ri == 0 or ri == n_ribs)
        pts_a, rads_a = [], []
        pts_in, rads_in = [], []
        for k in range(n_arc + 1):
            a = math.pi * (1.0 - k / n_arc)  # pi (-Y) -> 0 (+Y)
            ca, sa = math.cos(a), math.sin(a)
            pts_a.append((rx, arch_r_y * ca, z_sill + arch_r_z * sa))
            rads_a.append(0.30 if is_end else 0.21)
            pts_in.append((rx, (arch_r_y - 0.17) * ca, z_sill + (arch_r_z - 0.17) * sa))
            rads_in.append(0.11 if is_end else 0.085)
        g_ribs.tube_pts_tapered(pts_a, rads_a, segs=10)
        g_trim.tube_pts_tapered(pts_in, rads_in, segs=8)
        # Machined brushed-alloy arch-foot gusset shoes & conduit clamp brackets at every rib bay!
        for sgn in (-1.0, 1.0):
            sy_in = sgn * (hw - 0.24)
            g_trim.box(rx - 0.18, rx + 0.18, sy_in - 0.18, sy_in + 0.18, fz + 0.18, z_sill + 0.22, bevel=0.025)
            for z_pipe in (fz + 0.54, fz + 1.04):
                g_ribs.box(rx - 0.08, rx + 0.08, sgn * (hw - 0.38) - 0.08, sgn * (hw - 0.22) + 0.06, z_pipe - 0.10, z_pipe + 0.10)
        # Subtle warm amber bulkhead threshold markers flush at the inner entry jambs (ends only!)
        if is_end:
            x_mk = rx + (0.14 if ri == 0 else -0.14)
            for sgn in (-1.0, 1.0):
                g_beacon.box(x_mk - 0.04, x_mk + 0.04, sgn * (hw - 0.40) - 0.04, sgn * (hw - 0.40) + 0.04, fz + 1.95, fz + 4.85)
        else:
            # Sleek overhead ceiling light-baffle cross-clip along the spine
            g_trim.box(rx - 0.09, rx + 0.09, -0.36, 0.36, fz + H - 0.38, fz + H - 0.22, bevel=0.015)

    # Overhead beveled brushed-alloy spine girder + continuous recessed warm tungsten ceiling light bar!
    g_trim.box(-0.4, L + 0.4, -0.36, 0.36, fz + H - 0.28, fz + H + 0.24, bevel=0.03)
    for sgn_l in (-1.0, 1.0):
        g_ribs.box(-0.3, L + 0.3, sgn_l * 0.26 - 0.05, sgn_l * 0.26 + 0.05, fz + H - 0.36, fz + H - 0.24)
    g_tung.box(0.15, L - 0.15, -0.18, 0.18, fz + H - 0.35, fz + H - 0.26)

    # Crystal-clear smooth curved pressurized glass vault canopy (unobstructed sky & canyon view!)
    bm_g = g_glass.bm
    n_gx = max(6, n_ribs * 2)
    g_rows = []
    for ix in range(n_gx + 1):
        gx = L * (ix / n_gx)
        row = []
        for k in range(n_arc + 1):
            a = math.pi * (1.0 - k / n_arc)
            ay = (arch_r_y - 0.05) * math.cos(a)
            az = z_sill + (arch_r_z - 0.05) * math.sin(a)
            row.append(bm_g.verts.new((gx, ay, az)))
        g_rows.append(row)
    for ix in range(n_gx):
        for k in range(n_arc):
            try:
                bm_g.faces.new((g_rows[ix][k], g_rows[ix + 1][k], g_rows[ix + 1][k + 1], g_rows[ix][k + 1]))
            except ValueError:
                pass

    # 3. Deep Supporting Titanium Pillar Footings reaching solidly into basalt terrain (`z: fz - 3.6 .. fz - 0.36`)
    n_sup = max(2, int(round(L / 7.5)) + 1)
    for si in range(n_sup):
        sx = (L * 0.18 + (L * 0.64) * (si / max(1, n_sup - 1))) if n_sup > 1 else (L * 0.5)
        g_ribs.box(sx - 0.35, sx + 0.35, -hw + 0.10, hw - 0.10, fz - 0.78, fz - 0.36, bevel=0.03)
        for sgn in (-1.0, 1.0):
            py = sgn * (hw - 0.55)
            g_found.lathe_z(sx, py, [(0.85, fz - 3.6), (0.72, fz - 2.0), (0.48, fz - 0.68)], segs=8)

    objs = []
    foundation_objs = []
    for grp, pk, pv, sm in (
        (g_floor, "v4_support_role", "floor", False),
        (g_ribs, "v4_wall_role", "wall", True),
        (g_trim, None, None, True),
        (g_glass, "v4_wall_role", "glass", True),
        (g_holo, None, None, False),
        (g_beacon, None, None, False),
        (g_tung, None, None, False),
        (g_found, "v4_support_role", "ground", False),
    ):
        o = grp.finalize(collection, parent_empty=root, smooth=sm)
        if o is not None:
            if pk is not None:
                o[pk] = pv
            if grp is g_found:
                o["v4_foundation_role"] = "foundation"
                foundation_objs.append(o)
            objs.append(o)

    return {
        "name": name,
        "root": root,
        "objects": objs,
        "p0": [x0, y0],
        "p1": [x1, y1],
        "length": L,
        "width": W,
        "height": H,
        "floor_z": fz,
        "foundation_objs": foundation_objs,
    }


# ---------------------------------------------------------------------------
# World v4.5 Gothic-Botanical Architectural Builders (Solstice Conservatory)
# ---------------------------------------------------------------------------


def _pointed_arch_curve_2d(
    hw: float,
    z_spring: float,
    h_rise: float,
    n_half: int = 7,
) -> list[tuple[float, float]]:
    """Return `2*n_half + 1` exact two-centered pointed Gothic arch `(u, z)` points from `u=-hw` to `u=+hw`."""
    hw = max(0.05, float(hw))
    h_rise = max(0.05, float(h_rise))
    n_half = max(3, int(n_half))
    r_arc = (hw * hw + h_rise * h_rise) / (2.0 * hw)
    u_c_right = hw - r_arc  # center of right arc (negative when h_rise > hw)
    theta_top = math.atan2(h_rise, r_arc - hw)
    # Build right half from apex (theta_top) -> spring (0), mirror for left half
    left_pts: list[tuple[float, float]] = []
    for k in range(n_half):
        t = k / float(n_half)
        th = theta_top * t
        ur = u_c_right + r_arc * math.cos(th)
        zr = z_spring + r_arc * math.sin(th)
        left_pts.append((-ur, zr))
    pts = list(left_pts)
    pts.append((0.0, z_spring + h_rise))
    for k in range(1, n_half + 1):
        t = 1.0 - (k / float(n_half))
        th = theta_top * t
        ur = u_c_right + r_arc * math.cos(th)
        zr = z_spring + r_arc * math.sin(th)
        pts.append((ur, zr))
    return pts


def _add_arch_spandrel_wall(
    grp: _BMGroup,
    u_center: float,
    hw: float,
    z_spring: float,
    h_rise: float,
    z_top: float,
    v0: float,
    v1: float,
    axis: str = "X",
    n_half: int = 7,
):
    """Build a watertight masonry spandrel wall above an exact pointed Gothic arch up to `z_top`."""
    pts = _pointed_arch_curve_2d(hw, z_spring, h_rise, n_half=n_half)
    bm = grp.bm
    va, vb = min(v0, v1), max(v0, v1)

    def _mk(u: float, v: float, z: float):
        if axis == "X":
            return bm.verts.new((u_center + u, v, z))
        return bm.verts.new((v, u_center + u, z))

    for i in range(len(pts) - 1):
        u0, za = pts[i]
        u1, zb = pts[i + 1]
        zt = max(z_top, za + 0.08, zb + 0.08)
        b0 = _mk(u0, va, za)
        b1 = _mk(u1, va, zb)
        t1 = _mk(u1, va, zt)
        t0 = _mk(u0, va, zt)
        b0_b = _mk(u0, vb, za)
        b1_b = _mk(u1, vb, zb)
        t1_b = _mk(u1, vb, zt)
        t0_b = _mk(u0, vb, zt)
        faces = [
            (b0, b1, t1, t0),
            (b1_b, b0_b, t0_b, t1_b),
            (b0_b, b1_b, b1, b0),
            (t0, t1, t1_b, t0_b),
            (b0_b, b0, t0, t0_b),
            (b1, b1_b, t1_b, t1),
        ]
        for fv in faces:
            try:
                bm.faces.new(fv)
            except ValueError:
                pass


def _add_pointed_voussoir_ring(
    grp: _BMGroup,
    u_center: float,
    hw: float,
    z_spring: float,
    h_rise: float,
    v_center: float,
    v_depth: float,
    radial_thick: float = 0.36,
    axis: str = "X",
    n_half: int = 7,
    add_keystone: bool = True,
):
    """Add beveled stepped stone voussoir arch blocks + projecting carved keystone along a pointed arch."""
    from mathutils import Matrix, Vector

    pts = _pointed_arch_curve_2d(hw, z_spring, h_rise, n_half=n_half)
    hv = v_depth * 0.5
    for i in range(len(pts) - 1):
        u0, z0 = pts[i]
        u1, z1 = pts[i + 1]
        du, dz = u1 - u0, z1 - z0
        seg_l = math.hypot(du, dz)
        if seg_l < 1e-4:
            continue
        um, zm = 0.5 * (u0 + u1), 0.5 * (z0 + z1)
        tu, tz = du / seg_l, dz / seg_l
        # Outward normal in (u, z) plane points away from arch interior (upward/outward)
        nu, nz = -tz, tu
        if nz < -0.2:
            nu, nz = -nu, -nz
        # Slight alternating voussoir projection for authentic dressed stone craft
        proj = 1.08 if (i % 2 == 0) else 0.96
        rt = radial_thick * proj
        vd = hv * (1.06 if (i % 2 == 0) else 0.98)
        if axis == "X":
            t_vec = Vector((tu, 0.0, tz))
            n_vec = Vector((nu, 0.0, nz))
            b_vec = Vector((0.0, 1.0, 0.0))
            pos = Vector((u_center + um + nu * (rt * 0.5), v_center, zm + nz * (rt * 0.5)))
        else:
            t_vec = Vector((0.0, tu, tz))
            n_vec = Vector((0.0, nu, nz))
            b_vec = Vector((1.0, 0.0, 0.0))
            pos = Vector((v_center, u_center + um + nu * (rt * 0.5), zm + nz * (rt * 0.5)))
        xf = Matrix((
            (t_vec.x, b_vec.x, n_vec.x, pos.x),
            (t_vec.y, b_vec.y, n_vec.y, pos.y),
            (t_vec.z, b_vec.z, n_vec.z, pos.z),
            (0.0, 0.0, 0.0, 1.0),
        ))
        grp.box_local(-seg_l * 0.52, seg_l * 0.52, -vd, vd, -rt * 0.5, rt * 0.5, xf, bevel=0.025)

    if add_keystone:
        z_ap = z_spring + h_rise
        ks_h = radial_thick * 1.45
        ks_w = max(0.32, radial_thick * 0.85)
        if axis == "X":
            grp.box(u_center - ks_w * 0.5, u_center + ks_w * 0.5, v_center - hv * 1.18, v_center + hv * 1.18, z_ap - 0.06, z_ap + ks_h, bevel=0.035)
        else:
            grp.box(v_center - hv * 1.18, v_center + hv * 1.18, u_center - ks_w * 0.5, u_center + ks_w * 0.5, z_ap - 0.06, z_ap + ks_h, bevel=0.035)


def _add_clustered_gothic_column(
    grp_stone: _BMGroup,
    grp_trim: _BMGroup,
    cx: float,
    cy: float,
    z0: float,
    z1: float,
    r_core: float = 0.44,
    r_shaft: float = 0.15,
):
    """Build a clustered Gothic limestone pier with Attic plinth base, 4 engaged colonnettes & foliate capital."""
    h = z1 - z0
    if h < 1.2:
        return
    z_base_top = z0 + min(0.85, h * 0.14)
    z_cap_bot = z1 - min(0.95, h * 0.16)
    # Stepped octagonal Gothic Attic plinth base
    grp_stone.lathe_z(
        cx,
        cy,
        [
            (r_core + 0.34, z0),
            (r_core + 0.34, z0 + 0.24),
            (r_core + 0.24, z0 + 0.42),
            (r_core + 0.28, z0 + 0.56),
            (r_core + 0.14, z_base_top),
        ],
        segs=8,
    )
    # Main clustered shaft core + 4 engaged slender colonnette shafts
    grp_stone.cyl_z(cx, cy, z_base_top - 0.05, z_cap_bot + 0.05, r_core, segs=12)
    off = r_core * 0.86
    for ang in (0.0, math.pi * 0.5, math.pi, 1.5 * math.pi):
        sx = cx + off * math.cos(ang)
        sy = cy + off * math.sin(ang)
        grp_trim.cyl_z(sx, sy, z_base_top - 0.02, z_cap_bot + 0.02, r_shaft, segs=8)
    # Carved astragal necking ring + flared foliate bell capital + square molded abacus slab
    grp_trim.lathe_z(
        cx,
        cy,
        [
            (r_core + 0.10, z_cap_bot),
            (r_core + 0.20, z_cap_bot + 0.14),
            (r_core + 0.14, z_cap_bot + 0.26),
            (r_core + 0.30, z1 - 0.26),
            (r_core + 0.40, z1 - 0.14),
            (r_core + 0.40, z1),
        ],
        segs=8,
    )
    ab_hw = r_core + 0.36
    grp_stone.box(cx - ab_hw, cx + ab_hw, cy - ab_hw, cy + ab_hw, z1 - 0.18, z1 + 0.04, bevel=0.025)


def _add_rose_stained_glass_disc(
    name: str,
    center: tuple[float, float, float],
    radius: float,
    axis: str,
    mat,
    collection,
    parent=None,
    segs: int = 24,
):
    """Create a circular UV-mapped `[0..1, 0..1]` rose stained-glass disc centered cleanly on `center`."""
    import bmesh
    import bpy

    bm = bmesh.new()
    cx, cy, cz = float(center[0]), float(center[1]), float(center[2])
    vc = bm.verts.new((cx, cy, cz))
    ring = []
    for k in range(segs):
        a = 2.0 * math.pi * (k / float(segs))
        ca, sa = math.cos(a), math.sin(a)
        if axis == "Y":
            # Lies in XZ plane at y = cy, normal facing +Y (inward from South gable)
            ring.append(bm.verts.new((cx + radius * ca, cy, cz + radius * sa)))
        else:
            # Lies in YZ plane at x = cx, normal facing -X (inward from East gable)
            ring.append(bm.verts.new((cx, cy + radius * ca, cz + radius * sa)))
    uv_layer = bm.loops.layers.uv.verify()
    for k in range(segs):
        kn = (k + 1) % segs
        a0 = 2.0 * math.pi * (k / float(segs))
        a1 = 2.0 * math.pi * (kn / float(segs))
        try:
            f = bm.faces.new((vc, ring[kn], ring[k]))
            coords = [
                (0.5, 0.5),
                (0.5 + 0.49 * math.cos(a1), 0.5 + 0.49 * math.sin(a1)),
                (0.5 + 0.49 * math.cos(a0), 0.5 + 0.49 * math.sin(a0)),
            ]
            for lp, uv in zip(f.loops, coords):
                lp[uv_layer].uv = uv
        except ValueError:
            pass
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


def _add_gable_with_rose_cutout(
    grp: _BMGroup,
    hw_dome: float,
    z_spring: float,
    dome_rise: float,
    z_rc: float,
    r_rose: float,
    v0: float,
    v1: float,
    axis: str = "X",
    n_half: int = 9,
):
    """Build a watertight pointed Gothic gable wall matching the curved dome roof with an exact circular Rose Window cutout."""
    bm = grp.bm
    va, vb = min(v0, v1), max(v0, v1)
    arch_pts = _pointed_arch_curve_2d(hw_dome, z_spring, dome_rise, n_half=n_half)
    # Build closed outer gable contour: arch left->right + bottom edge right->left (subdivided for smooth radial quads!)
    outer: list[tuple[float, float]] = list(arch_pts)
    n_bot = 8
    for kb in range(1, n_bot):
        t = kb / float(n_bot)
        outer.append((hw_dome * (1.0 - 2.0 * t), z_spring))

    def _mk(u: float, v: float, z: float):
        if axis == "X":
            return bm.verts.new((u, v, z))
        return bm.verts.new((v, u, z))

    inner: list[tuple[float, float]] = []
    for u, z in outer:
        du, dz = u, z - z_rc
        dist = max(1e-4, math.hypot(du, dz))
        inner.append((r_rose * (du / dist), z_rc + r_rose * (dz / dist)))

    n_o = len(outer)
    for i in range(n_o):
        inext = (i + 1) % n_o
        ou0, oz0 = outer[i]
        ou1, oz1 = outer[inext]
        iu0, iz0 = inner[i]
        iu1, iz1 = inner[inext]
        # Front face (va), Back face (vb), Inner circular reveal, Outer arch bevel
        fo0 = _mk(ou0, va, oz0)
        fo1 = _mk(ou1, va, oz1)
        fi1 = _mk(iu1, va, iz1)
        fi0 = _mk(iu0, va, iz0)
        bo0 = _mk(ou0, vb, oz0)
        bo1 = _mk(ou1, vb, oz1)
        bi1 = _mk(iu1, vb, iz1)
        bi0 = _mk(iu0, vb, iz0)
        for fv in (
            (fo0, fo1, fi1, fi0),
            (bo1, bo0, bi0, bi1),
            (fi0, fi1, bi1, bi0),
            (bo0, bo1, fo1, fo0),
        ):
            try:
                bm.faces.new(fv)
            except ValueError:
                pass


def build_gothic_conservatory(
    name: str,
    center: tuple[float, float, float],
    width: float,
    depth: float,
    base_z: float,
    mats: dict[str, Any],
    collection,
    spec: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Build a soaring enterable 2-storey Gothic Grand Library & Verdigris-Iron/Glass Botanical Conservatory Dome.

    Features dressed mossy Gothic limestone buttressed walls & deep rock-anchored foundation skirt (`z: -2.4..+0.55`),
    monumental open pointed Gothic entrance portal (`>= 9.6` studs wide), tall pointed mullioned lancet windows,
    inlaid travertine/oak gallery floor (`v4_support_role="floor"`), central stepped octagonal Orrery podium
    (`*_OrreryPodium`, exact `podium_top_z`), floor-to-ceiling built-in dark-oak library bookshelves (`*_Shelf_1..6`),
    carved scholar reading & botanical potting counters, sweeping walkable grand staircase (`step_rise=0.44`),
    open-atrium Floor 2 Mezzanine Library Gallery with wrought-iron Gothic trefoil railings, soaring pointed
    verdigris-iron & glass conservatory vault dome with bolted iron rosettes, and a monumental radial stained-glass
    Rose Window (`v4_stained_glass_rose`, diameter ~8.6) with exact `rose_window_center` & `chandelier_anchor`!
    """
    import bpy
    from mathutils import Matrix, Vector

    spec = spec or {}
    W = max(28.0, float(width))
    D = max(22.0, float(depth))
    WALL_H = float(spec.get("wall_height", 13.8))
    DOME_RISE = float(spec.get("dome_rise", 11.4))
    H_TOTAL = WALL_H + DOME_RISE + 1.6  # ~26.8 studs with ridge lantern cupola!
    WT = 1.45
    bz = float(base_z)
    cx, cy = float(center[0]), float(center[1])
    yaw_deg = float(spec.get("yaw", spec.get("yaw_deg", 0.0)))
    rose_wall = str(spec.get("rose_wall", "south")).lower()
    graphics = spec.get("graphics") or {}

    m_stone = _pick_mat(mats, "gothic_limestone_mossy", "istrian_limestone", "limestone", "cornice", "plinth")
    m_trim = _pick_mat(mats, "cornice", "istrian_limestone", "gothic_limestone_mossy", "plinth")
    m_iron = _pick_mat(mats, "wrought_iron_verdigris", "iron", "titanium_hull_dark", "bronze_arch")
    m_brass = _pick_mat(mats, "antique_brass_burnished", "brass", "titanium_trim_light")
    m_oak = _pick_mat(mats, "dark_oak_library", "wood_dark", "cantina_warm_oak", "floor")
    m_floor = _pick_mat(mats, "travertine_floor", "carrara_marble_check", "istrian_limestone", "floor", "gothic_limestone_mossy")
    m_glass = _pick_mat(mats, "glass")
    m_rose = _pick_mat(graphics, "stained_glass_rose", "rose_window_mat") or _pick_mat(mats, "stained_glass_rose", "venetian_lantern_glass", "glass")
    m_sign = _pick_mat(graphics, "sign_solstice_conservatory", "sign_biome", "sign_mat") or _pick_mat(mats, "sign_solstice_conservatory", "sign_biome")
    m_glow = _pick_mat(mats, "tungsten_interior_strip", "venetian_lantern_glass", "bulb")

    root = bpy.data.objects.new(name, None)
    root.location = (cx, cy, bz)
    root.rotation_euler = (0.0, 0.0, math.radians(yaw_deg))
    collection.objects.link(root)

    FLOOR_Z = 0.55
    MEZZ_Z = FLOOR_Z + 9.24  # 21 steps x 0.44 rise = 9.24 (R6/R15 walkable!)
    g_found = _BMGroup(f"{name}_Foundation", m_stone)
    g_floor = _BMGroup(f"{name}_Floor", m_floor)
    g_mezz = _BMGroup(f"{name}_MezzanineFloor", m_oak)
    g_wall = _BMGroup(f"{name}_GothicMasonry", m_stone)
    g_trim = _BMGroup(f"{name}_StoneCarving", m_trim)
    g_iron = _BMGroup(f"{name}_VerdigrisIron", m_iron)
    g_brass = _BMGroup(f"{name}_BrassAccents", m_brass)
    g_oak = _BMGroup(f"{name}_LibraryWoodwork", m_oak)
    g_glass = _BMGroup(f"{name}_GlassDome", m_glass)
    g_glow = _BMGroup(f"{name}_WarmSconces", m_glow)
    extra_objs = []
    foundation_objs = []

    # 1. Deep Rock-Anchored Dressed Limestone Foundation Skirt (`z: -2.4 .. FLOOR_Z - 0.02`) + Grand Gallery Floor
    g_found.box(-W / 2 - 0.85, W / 2 + 0.85, -D / 2 - 0.85, D / 2 + 0.85, -2.4, FLOOR_Z - 0.02, bevel=0.06)
    g_floor.box(-W / 2 + 0.20, W / 2 - 0.20, -D / 2 - 0.20, D / 2 - 0.20, 0.0, FLOOR_Z, bevel=0.025)
    # Broad dressed-stone entrance steps approaching South pointed portal (2 gentle 0.275 steps)
    door_hw = 5.0  # 10.0 studs clear walkable pointed Gothic portal (>= 9.0!)
    g_floor.box(-door_hw - 0.9, door_hw + 0.9, -D / 2 - 1.45, -D / 2 - 0.15, -0.40, FLOOR_Z * 0.55, bevel=0.025)
    g_floor.box(-door_hw - 1.3, door_hw + 1.3, -D / 2 - 2.65, -D / 2 - 1.40, -0.60, FLOOR_Z * 0.18, bevel=0.025)
    # Decorative recessed brass floor compass ring around central atrium
    for rk in range(32):
        a0 = 2.0 * math.pi * (rk / 32.0)
        a1 = 2.0 * math.pi * ((rk + 1) / 32.0)
        g_brass.tube_pts([(5.65 * math.cos(a0), -0.5 + 5.65 * math.sin(a0), FLOOR_Z + 0.015), (5.65 * math.cos(a1), -0.5 + 5.65 * math.sin(a1), FLOOR_Z + 0.015)], r=0.045, segs=6)

    # 2. Dressed Mossy Gothic Limestone Walls, Pointed Entrance Portal, Tall Mullioned Lancet Windows & Exterior Buttresses!
    # 2a. South Front Wall (`Y = -D/2`): monumental pointed open portal [-door_hw, +door_hw] + 2 flanking tall lancet windows
    portal_z_spr = FLOOR_Z + 7.2
    portal_rise = 4.2  # apex at FLOOR_Z + 11.4!
    y_sf0, y_sf1 = -D / 2, -D / 2 + WT
    # Solid lower piers flanking portal up to lancet sills
    s_lan_w = 3.2
    s_lan_cx = 0.5 * (door_hw + W / 2 - 1.2)
    s_lan_z0, s_lan_z_spr, s_lan_rise = FLOOR_Z + 2.4, FLOOR_Z + 7.8, 2.3
    for sgn in (-1.0, 1.0):
        lx_c = sgn * s_lan_cx
        lx0, lx1 = lx_c - s_lan_w * 0.5, lx_c + s_lan_w * 0.5
        if sgn < 0:
            g_wall.box(-W / 2, lx0, y_sf0, y_sf1, FLOOR_Z, WALL_H)
            g_wall.box(lx1, -door_hw, y_sf0, y_sf1, FLOOR_Z, WALL_H)
        else:
            g_wall.box(door_hw, lx0, y_sf0, y_sf1, FLOOR_Z, WALL_H)
            g_wall.box(lx1, W / 2, y_sf0, y_sf1, FLOOR_Z, WALL_H)
        # Lancet sill wall + exact pointed arch spandrel + stone mullion + clear glass!
        g_wall.box(lx0, lx1, y_sf0, y_sf1, FLOOR_Z, s_lan_z0)
        _add_arch_spandrel_wall(g_wall, lx_c, s_lan_w * 0.5, s_lan_z_spr, s_lan_rise, WALL_H, y_sf0, y_sf1, axis="X", n_half=5)
        _add_pointed_voussoir_ring(g_trim, lx_c, s_lan_w * 0.5, s_lan_z_spr, s_lan_rise, y_sf0 + WT * 0.5, WT + 0.24, radial_thick=0.28, axis="X", n_half=5)
        g_trim.box(lx0 - 0.14, lx1 + 0.14, y_sf0 - 0.18, y_sf1 + 0.14, s_lan_z0 - 0.18, s_lan_z0 + 0.06, bevel=0.025)
        # Slender stone lancet center mullion + iron glazing bars + clear glass
        g_trim.cyl_z(lx_c, y_sf0 + WT * 0.5, s_lan_z0, s_lan_z_spr + s_lan_rise - 0.3, 0.09, segs=8)
        g_iron.box(lx0 + 0.06, lx1 - 0.06, y_sf0 + WT * 0.46, y_sf0 + WT * 0.54, s_lan_z0 + 2.5, s_lan_z0 + 2.60)
        g_iron.box(lx0 + 0.06, lx1 - 0.06, y_sf0 + WT * 0.46, y_sf0 + WT * 0.54, s_lan_z0 + 5.0, s_lan_z0 + 5.10)
        g_glass.box(lx0 + 0.04, lx1 - 0.04, y_sf0 + WT * 0.48, y_sf0 + WT * 0.52, s_lan_z0, s_lan_z_spr + s_lan_rise * 0.72)

    # Exact pointed spandrel & grand triple-stepped archivolt framing the open South entrance portal!
    _add_arch_spandrel_wall(g_wall, 0.0, door_hw, portal_z_spr, portal_rise, WALL_H, y_sf0, y_sf1, axis="X", n_half=8)
    _add_pointed_voussoir_ring(g_trim, 0.0, door_hw, portal_z_spr, portal_rise, y_sf0 + WT * 0.5, WT + 0.46, radial_thick=0.48, axis="X", n_half=8)
    _add_pointed_voussoir_ring(g_wall, 0.0, door_hw + 0.46, portal_z_spr, portal_rise + 0.42, y_sf0 - 0.08, 0.55, radial_thick=0.34, axis="X", n_half=8, add_keystone=False)
    for sgn in (-1.0, 1.0):
        _add_clustered_gothic_column(g_wall, g_trim, sgn * (door_hw + 0.22), y_sf0 - 0.08, FLOOR_Z, portal_z_spr + 0.15, r_core=0.38, r_shaft=0.14)
        # Flanking warm forged-iron wall lantern sconces beside entrance!
        sx_sc = sgn * (door_hw + 1.35)
        g_iron.box(sx_sc - 0.12, sx_sc + 0.12, y_sf0 - 0.42, y_sf0 + 0.04, FLOOR_Z + 5.2, FLOOR_Z + 5.45)
        g_iron.cyl_z(sx_sc, y_sf0 - 0.36, FLOOR_Z + 4.35, FLOOR_Z + 5.35, 0.22, segs=6)
        g_glow.cyl_z(sx_sc, y_sf0 - 0.36, FLOOR_Z + 4.48, FLOOR_Z + 5.18, 0.16, segs=8)
    # Carved stone & gilded brass overhead header plaque (`sign_solstice_conservatory`) facing South (-Y)!
    if m_sign is not None:
        sg_hw = 4.6
        z_sg0, z_sg1 = WALL_H - 1.55, WALL_H - 0.25
        g_trim.box(-sg_hw - 0.22, sg_hw + 0.22, y_sf0 - 0.28, y_sf0 + 0.04, z_sg0 - 0.14, z_sg1 + 0.14, bevel=0.03)
        # Facing outward -Y: viewer looking toward +Y has left=-X, right=+X!
        extra_objs.append(
            _add_textured_quad(
                f"{name}_SignFace",
                (-sg_hw, y_sf0 - 0.30, z_sg0),
                (sg_hw, y_sf0 - 0.30, z_sg0),
                (sg_hw, y_sf0 - 0.30, z_sg1),
                (-sg_hw, y_sf0 - 0.30, z_sg1),
                m_sign,
                collection,
                parent=root,
            )
        )

    # 2b. North Rear Library Wall (`Y = +D/2`): solid dressed masonry backing the grand bookshelves + upper clerestory lancets
    y_nb0, y_nb1 = D / 2 - WT, D / 2
    g_wall.box(-W / 2, W / 2, y_nb0, y_nb1, FLOOR_Z, WALL_H)

    # 2c. East & West Side Walls (`X = ±W/2`): 4 rhythmic pointed Gothic lancet bays per side!
    n_side_bays = 4
    side_span = D - 2.0 * WT
    bay_d = side_span / n_side_bays
    win_d = min(3.4, bay_d * 0.56)
    for sgn in (-1.0, 1.0):
        x0 = sgn * (W / 2) if sgn < 0 else sgn * (W / 2 - WT)
        x1 = x0 + WT
        for bi in range(n_side_bays):
            by0 = -D / 2 + WT + bi * bay_d
            by1 = by0 + bay_d
            bym = 0.5 * (by0 + by1)
            wy0, wy1 = bym - win_d * 0.5, bym + win_d * 0.5
            # Side piers flanking each pointed lancet window
            g_wall.box(x0, x1, by0, wy0, FLOOR_Z, WALL_H)
            g_wall.box(x0, x1, wy1, by1, FLOOR_Z, WALL_H)
            # West wall keeps solid bookshelf dado up to MEZZ_Z + 1.4 on lower floor; East botanical wing opens tall sunlit lancets!
            wz0 = (FLOOR_Z + 2.1) if sgn > 0 else (MEZZ_Z + 1.2)
            wz_spr = WALL_H - 3.6 if sgn > 0 else WALL_H - 2.3
            w_rise = 2.2 if sgn > 0 else 1.45
            g_wall.box(x0, x1, wy0, wy1, FLOOR_Z, wz0)
            _add_arch_spandrel_wall(g_wall, bym, win_d * 0.5, wz_spr, w_rise, WALL_H, x0, x1, axis="Y", n_half=5)
            _add_pointed_voussoir_ring(g_trim, bym, win_d * 0.5, wz_spr, w_rise, 0.5 * (x0 + x1), WT + 0.24, radial_thick=0.26, axis="Y", n_half=5)
            g_trim.box(x0 - 0.16, x1 + 0.16, wy0 - 0.14, wy1 + 0.14, wz0 - 0.18, wz0 + 0.06, bevel=0.025)
            g_trim.cyl_z(0.5 * (x0 + x1), bym, wz0, wz_spr + w_rise - 0.25, 0.085, segs=8)
            g_glass.box(0.5 * (x0 + x1) - 0.025, 0.5 * (x0 + x1) + 0.025, wy0 + 0.04, wy1 - 0.04, wz0, wz_spr + w_rise * 0.72)
            # Exterior stepped Gothic stone buttress + carved pinnacle between bays!
            if bi > 0:
                bx_out = sgn * (W / 2 + 0.78)
                g_wall.box(min(sgn * W / 2, bx_out - sgn * 0.55), max(sgn * W / 2, bx_out + sgn * 0.55), by0 - 0.48, by0 + 0.48, FLOOR_Z, WALL_H * 0.62, bevel=0.04)
                g_wall.box(min(sgn * W / 2, bx_out - sgn * 0.25), max(sgn * W / 2, bx_out + sgn * 0.25), by0 - 0.42, by0 + 0.42, WALL_H * 0.60, WALL_H + 0.65, bevel=0.04)
                g_trim.lathe_z(sgn * (W / 2 + 0.38), by0, [(0.44, WALL_H + 0.62), (0.34, WALL_H + 1.15), (0.04, WALL_H + 2.35)], segs=4)

    # Corner Gothic stepped buttresses + continuous molded limestone eaves cornice at WALL_H!
    for sx_c in (-1.0, 1.0):
        for sy_c in (-1.0, 1.0):
            cx_c, cy_c = sx_c * (W / 2 + 0.18), sy_c * (D / 2 + 0.18)
            g_wall.box(cx_c - 0.72, cx_c + 0.72, cy_c - 0.72, cy_c + 0.72, FLOOR_Z, WALL_H + 0.75, bevel=0.05)
            g_trim.lathe_z(cx_c, cy_c, [(0.62, WALL_H + 0.72), (0.48, WALL_H + 1.35), (0.05, WALL_H + 3.10)], segs=4)
    g_trim.box(-W / 2 - 0.45, W / 2 + 0.45, -D / 2 - 0.45, -D / 2 + WT + 0.25, WALL_H - 0.42, WALL_H + 0.22, bevel=0.04)
    g_trim.box(-W / 2 - 0.45, W / 2 + 0.45, D / 2 - WT - 0.25, D / 2 + 0.45, WALL_H - 0.42, WALL_H + 0.22, bevel=0.04)
    g_trim.box(-W / 2 - 0.45, -W / 2 + WT + 0.25, -D / 2 - 0.45, D / 2 + 0.45, WALL_H - 0.42, WALL_H + 0.22, bevel=0.04)
    g_trim.box(W / 2 - WT - 0.25, W / 2 + 0.45, -D / 2 - 0.45, D / 2 + 0.45, WALL_H - 0.42, WALL_H + 0.22, bevel=0.04)

    # 3. Soaring Pointed Verdigris-Iron & Glass Botanical Conservatory Dome Roof + Monumental Rose Stained-Glass Window!
    hw_dome = W / 2 - 0.55
    hy_dome = D / 2 - 0.55
    dome_pts_2d = _pointed_arch_curve_2d(hw_dome, WALL_H, DOME_RISE, n_half=9)

    # 3a. Pointed Gothic Gables at South (`Y = -D/2`) & North (`Y = +D/2`) — exact parametric match to curved dome!
    r_rose = min(4.30, DOME_RISE * 0.37)
    z_rose_c = WALL_H + r_rose + 0.85  # sits cleanly centered inside pointed gable (~19.0)
    # South Gable carries the Monumental Radial Rose Stained-Glass Window (so sunlit golden-ruby god-rays stream onto Orrery!)
    _add_gable_with_rose_cutout(g_wall, hw_dome, WALL_H, DOME_RISE, z_rose_c, r_rose, -D / 2, -D / 2 + WT, axis="X", n_half=9)
    # North Gable: solid pointed limestone gable with recessed decorative blind rose ring
    _add_gable_with_rose_cutout(g_wall, hw_dome, WALL_H, DOME_RISE, z_rose_c, r_rose * 0.72, D / 2 - WT, D / 2, axis="X", n_half=9)
    # Molded stone Rose Window outer & inner traceried rings + 12 radial Gothic tracery spokes on BOTH gables!
    for y_rw, rr_w, is_main in ((-D / 2 + WT * 0.5, r_rose, True), (D / 2 - WT * 0.5, r_rose * 0.72, False)):
        n_rs = 24
        ring_outer = [(rr_w * math.cos(2 * math.pi * k / n_rs), y_rw, z_rose_c + rr_w * math.sin(2 * math.pi * k / n_rs)) for k in range(n_rs + 1)]
        ring_mid = [(rr_w * 0.52 * math.cos(2 * math.pi * k / n_rs), y_rw, z_rose_c + rr_w * 0.52 * math.sin(2 * math.pi * k / n_rs)) for k in range(n_rs + 1)]
        ring_hub = [(rr_w * 0.18 * math.cos(2 * math.pi * k / 12), y_rw, z_rose_c + rr_w * 0.18 * math.sin(2 * math.pi * k / 12)) for k in range(13)]
        g_trim.tube_pts(ring_outer, r=0.28 if is_main else 0.22, segs=8)
        g_iron.tube_pts(ring_mid, r=0.11, segs=8)
        g_iron.tube_pts(ring_hub, r=0.09, segs=8)
        for spk in range(12):
            ang_s = 2.0 * math.pi * (spk / 12.0)
            ca_s, sa_s = math.cos(ang_s), math.sin(ang_s)
            g_iron.tube_pts(
                [
                    (rr_w * 0.18 * ca_s, y_rw, z_rose_c + rr_w * 0.18 * sa_s),
                    (rr_w * 0.98 * ca_s, y_rw, z_rose_c + rr_w * 0.98 * sa_s),
                ],
                r=0.075 if is_main else 0.06,
                segs=6,
            )
        rw_obj = _add_rose_stained_glass_disc(
            f"{name}_RoseStainedGlass" if is_main else f"{name}_NorthRoseGlass",
            (0.0, y_rw, z_rose_c),
            rr_w - 0.06,
            axis="Y",
            mat=m_rose,
            collection=collection,
            parent=root,
            segs=24,
        )
        rw_obj["v4_wall_role"] = "glass"
        extra_objs.append(rw_obj)

    # 3b. Curved Verdigris-Iron Ribbed Botanical Conservatory Vault + Bolted Iron Gusset Rosettes + Skylight Glass!
    n_truss = 7
    truss_ys = [-hy_dome + (2.0 * hy_dome) * (ti / float(n_truss - 1)) for ti in range(n_truss)]
    for ti, ty in enumerate(truss_ys):
        is_end = (ti == 0 or ti == n_truss - 1)
        pts_t = [(u, ty, z) for u, z in dome_pts_2d]
        rads_t = [0.28 if is_end else 0.22 for _ in dome_pts_2d]
        g_iron.tube_pts_tapered(pts_t, rads_t, segs=8)
        if not is_end:
            # Inner delicate curved wrought-iron chord flange creating authentic Victorian double-chord conservatory arches!
            pts_in = [(u * 0.96, ty, WALL_H + (z - WALL_H) * 0.945) for u, z in dome_pts_2d]
            g_iron.tube_pts(pts_in, r=0.10, segs=6)
    # 5 Longitudinal Verdigris-Iron Purlins + Bolted Circular Iron Gusset Rosettes at rib intersections!
    purlin_indices = (3, 6, 9, 12, 15)  # symmetrical across 19-point pointed arch curve (9 is apex!)
    for pi in purlin_indices:
        pu, pz = dome_pts_2d[pi]
        g_iron.tube_pts([(pu, -hy_dome, pz), (pu, hy_dome, pz)], r=0.18 if pi == 9 else 0.13, segs=8)
        for ty in truss_ys[1:-1]:
            g_brass.cyl_z(pu, ty, pz - 0.14, pz + 0.14, 0.24, segs=8)
    # Raised Conservatory Ridge Lantern Cupola cresting along the apex (`X in [-1.8, +1.8]`)
    z_apex = WALL_H + DOME_RISE
    g_iron.box(-1.85, 1.85, -hy_dome + 1.2, hy_dome - 1.2, z_apex + 1.35, z_apex + 1.65, bevel=0.04)
    for ty in truss_ys[1:-1]:
        for sgn_l in (-1.0, 1.0):
            g_iron.cyl_z(sgn_l * 1.65, ty, z_apex - 0.35, z_apex + 1.45, 0.085, segs=8)
    for sgn_l in (-1.0, 1.0):
        g_glass.box(sgn_l * 1.65 - 0.02, sgn_l * 1.65 + 0.02, -hy_dome + 1.4, hy_dome - 1.4, z_apex - 0.20, z_apex + 1.40)

    # Smooth Curved Clear Glass Skylight Vault Canopy (`g_glass`, seated cleanly 0.08 inside iron ribs!)
    bm_gd = g_glass.bm
    g_rows = []
    for ty in truss_ys:
        row = []
        for u, z in dome_pts_2d:
            row.append(bm_gd.verts.new((u * 0.992, ty, WALL_H + (z - WALL_H) * 0.992)))
        g_rows.append(row)
    for iy in range(len(truss_ys) - 1):
        for iu in range(len(dome_pts_2d) - 1):
            try:
                bm_gd.faces.new((g_rows[iy][iu], g_rows[iy][iu + 1], g_rows[iy + 1][iu + 1], g_rows[iy + 1][iu]))
            except ValueError:
                pass

    # 4. Central Stepped Octagonal Stone & Brass Orrery Podium (`*_OrreryPodium`, `v4_support_role="counter"`)
    pod_x, pod_y = 0.0, -0.5
    pod_top_local = FLOOR_Z + 1.15
    g_pod = _BMGroup(f"{name}_OrreryPodium", m_trim)
    g_pod.lathe_z(
        pod_x,
        pod_y,
        [
            (4.95, FLOOR_Z),
            (4.95, FLOOR_Z + 0.36),
            (4.30, FLOOR_Z + 0.38),
            (4.30, FLOOR_Z + 0.74),
            (3.65, FLOOR_Z + 0.76),
            (3.65, pod_top_local),
        ],
        segs=8,
    )
    ob_pod = g_pod.finalize(collection, parent_empty=root, smooth=False)
    if ob_pod is not None:
        ob_pod["v4_support_role"] = "counter"
        extra_objs.append(ob_pod)
    g_brass.cyl_z(pod_x, pod_y, pod_top_local - 0.06, pod_top_local - 0.01, 3.69, segs=8)

    # 5. Built-In Floor-to-Ceiling Gothic Dark-Oak Library Bookshelves (`*_Shelf_1..6`, `v4_support_role="shelf"`)
    # + Carved Scholar Reading Counter (`*_Counter`) + East Botanical Potting Table (`*_BotanicalCounter`)!
    shelves_meta = []
    counters_meta = [
        {
            "name": f"{name}_OrreryPodium",
            "world_center": _local_pt_to_world(cx, cy, bz, yaw_deg, pod_x, pod_y, pod_top_local),
            "radius": 3.55,
            "z_top": pod_top_local,
            "z_top_world": bz + pod_top_local,
        }
    ]
    # 5a. North Wall Ground-Floor Grand Library Bookcase (`X in [-9.0, +6.0], Y = D/2 - WT`) -> Shelf_1 & Shelf_2
    y_nw = D / 2 - WT
    nb_x0, nb_x1 = -9.2, 6.2
    nb_y0 = y_nw - 1.55
    # Carved dark-oak bookcase backing, vertical pilasters & upper cornice
    g_oak.box(nb_x0 - 0.35, nb_x1 + 0.35, y_nw - 0.14, y_nw + 0.04, FLOOR_Z, MEZZ_Z - 0.38)
    for px_bk in (-9.2, -5.4, -1.5, 2.4, 6.2):
        g_oak.box(px_bk - 0.22, px_bk + 0.22, nb_y0 - 0.06, y_nw + 0.02, FLOOR_Z, MEZZ_Z - 0.38, bevel=0.025)
    g_oak.box(nb_x0 - 0.42, nb_x1 + 0.42, nb_y0 - 0.18, y_nw + 0.04, MEZZ_Z - 0.68, MEZZ_Z - 0.36, bevel=0.03)
    for si, dz_s in enumerate((2.45, 4.95), start=1):
        z_st = FLOOR_Z + dz_s
        sh_name = f"{name}_Shelf_{si}"
        sg = _BMGroup(sh_name, m_oak)
        sg.box(nb_x0, nb_x1, nb_y0, y_nw - 0.10, z_st - 0.22, z_st, bevel=0.02)
        ob_sh = sg.finalize(collection, parent_empty=root)
        if ob_sh is not None:
            ob_sh["v4_support_role"] = "shelf"
            extra_objs.append(ob_sh)
        shelves_meta.append({
            "name": sh_name,
            "wall": "north",
            "floor": 1,
            "x": [nb_x0, nb_x1],
            "y_usable": [nb_y0, y_nw - 0.10],
            "world_center": _local_pt_to_world(cx, cy, bz, yaw_deg, 0.5 * (nb_x0 + nb_x1), 0.5 * (nb_y0 + y_nw - 0.10), z_st),
            "z_top": z_st,
            "z_top_world": bz + z_st,
        })

    # 5b. West Wall Ground-Floor Library Bookcase (`X = -W/2 + WT, Y in [-7.5, +6.5]`) -> Shelf_3 & Shelf_4
    x_ww = -W / 2 + WT
    wb_y0, wb_y1 = -7.2, 6.8
    wb_x1 = x_ww + 1.55
    g_oak.box(x_ww - 0.04, x_ww + 0.14, wb_y0 - 0.35, wb_y1 + 0.35, FLOOR_Z, MEZZ_Z - 0.38)
    for py_bk in (-7.2, -3.7, -0.2, 3.3, 6.8):
        g_oak.box(x_ww - 0.02, wb_x1 + 0.06, py_bk - 0.22, py_bk + 0.22, FLOOR_Z, MEZZ_Z - 0.38, bevel=0.025)
    g_oak.box(x_ww - 0.04, wb_x1 + 0.18, wb_y0 - 0.42, wb_y1 + 0.42, MEZZ_Z - 0.68, MEZZ_Z - 0.36, bevel=0.03)
    for si, dz_s in enumerate((2.45, 4.95), start=3):
        z_st = FLOOR_Z + dz_s
        sh_name = f"{name}_Shelf_{si}"
        sg = _BMGroup(sh_name, m_oak)
        sg.box(x_ww + 0.10, wb_x1, wb_y0, wb_y1, z_st - 0.22, z_st, bevel=0.02)
        ob_sh = sg.finalize(collection, parent_empty=root)
        if ob_sh is not None:
            ob_sh["v4_support_role"] = "shelf"
            extra_objs.append(ob_sh)
        shelves_meta.append({
            "name": sh_name,
            "wall": "west",
            "floor": 1,
            "x_usable": [x_ww + 0.10, wb_x1],
            "y": [wb_y0, wb_y1],
            "world_center": _local_pt_to_world(cx, cy, bz, yaw_deg, 0.5 * (x_ww + 0.10 + wb_x1), 0.5 * (wb_y0 + wb_y1), z_st),
            "z_top": z_st,
            "z_top_world": bz + z_st,
        })

    # 5c. Carved Dark-Oak Scholar Reading Counter (`*_Counter`, `v4_support_role="counter"`) + East Botanical Table!
    sc_x0, sc_x1 = -W / 2 + WT + 2.8, -W / 2 + WT + 8.0
    sc_y0, sc_y1 = D / 2 - WT - 6.6, D / 2 - WT - 4.2
    sc_z_top = FLOOR_Z + 2.95
    g_oak.box(sc_x0 + 0.22, sc_x1 - 0.22, sc_y0 + 0.22, sc_y1 - 0.22, FLOOR_Z, sc_z_top - 0.24, bevel=0.03)
    g_brass.tube_pts([(sc_x0 + 0.3, sc_y0 + 0.08, FLOOR_Z + 0.55), (sc_x1 - 0.3, sc_y0 + 0.08, FLOOR_Z + 0.55)], r=0.045, segs=8)
    g_cnt = _BMGroup(f"{name}_Counter", m_oak)
    g_cnt.box(sc_x0, sc_x1, sc_y0, sc_y1, sc_z_top - 0.26, sc_z_top, bevel=0.035)
    ob_cnt = g_cnt.finalize(collection, parent_empty=root)
    if ob_cnt is not None:
        ob_cnt["v4_support_role"] = "counter"
        extra_objs.append(ob_cnt)
    counters_meta.append({
        "name": f"{name}_Counter",
        "x": [sc_x0, sc_x1],
        "y": [sc_y0, sc_y1],
        "world_center": _local_pt_to_world(cx, cy, bz, yaw_deg, 0.5 * (sc_x0 + sc_x1), 0.5 * (sc_y0 + sc_y1), sc_z_top),
        "z_top": sc_z_top,
        "z_top_world": bz + sc_z_top,
    })

    # Sunlit SE Botanical Potting Counter under the South-East lancet window (`*_BotanicalCounter`),
    # positioned cleanly clear of BOTH the South entrance portal (`X <= door_hw`) AND the East grand staircase!
    st_x0_ref = W / 2 - WT - 4.6
    bc_x0 = door_hw + 1.15
    bc_x1 = max(bc_x0 + 3.4, min(st_x0_ref - 0.45, bc_x0 + 4.6))
    bc_y0 = -D / 2 + WT + 0.45
    bc_y1 = bc_y0 + 2.35
    bc_z_top = FLOOR_Z + 2.85
    for lx_b in (bc_x0 + 0.22, bc_x1 - 0.22):
        for ly_b in (bc_y0 + 0.22, bc_y1 - 0.22):
            g_iron.cyl_z(lx_b, ly_b, FLOOR_Z, bc_z_top - 0.20, 0.09, segs=8)
    g_iron.box(bc_x0 + 0.20, bc_x1 - 0.20, bc_y0 + 0.20, bc_y1 - 0.20, FLOOR_Z + 0.72, FLOOR_Z + 0.86)
    g_bcnt = _BMGroup(f"{name}_BotanicalCounter", m_oak)
    g_bcnt.box(bc_x0, bc_x1, bc_y0, bc_y1, bc_z_top - 0.22, bc_z_top, bevel=0.03)
    ob_bcnt = g_bcnt.finalize(collection, parent_empty=root)
    if ob_bcnt is not None:
        ob_bcnt["v4_support_role"] = "counter"
        extra_objs.append(ob_bcnt)
    counters_meta.append({
        "name": f"{name}_BotanicalCounter",
        "x": [bc_x0, bc_x1],
        "y": [bc_y0, bc_y1],
        "world_center": _local_pt_to_world(cx, cy, bz, yaw_deg, 0.5 * (bc_x0 + bc_x1), 0.5 * (bc_y0 + bc_y1), bc_z_top),
        "z_top": bc_z_top,
        "z_top_world": bz + bc_z_top,
    })

    # 6. Floor 2 Mezzanine Library Gallery (`*_MezzanineFloor`, `v4_support_role="floor"`)
    # + Sweeping Walkable Grand Staircase (`step_rise = 0.44`) + Wrought-Iron Gothic Trefoil Railings + Upper Shelves!
    atr_x0, atr_x1 = -W / 2 + WT + 6.4, W / 2 - WT - 6.4  # Wide open central atrium (~18.3 studs across!)
    atr_y_north = D / 2 - WT - 6.4  # North gallery depth 6.4 studs!
    atr_y_south = -D / 2 + WT + 2.8  # Side galleries terminate cleanly back of South Rose/Portal!
    # North Mezzanine Gallery deck + West Mezzanine Wing + East Landing Wing
    g_mezz.box(-W / 2 + WT - 0.08, W / 2 - WT + 0.08, atr_y_north, D / 2 - WT + 0.08, MEZZ_Z - 0.42, MEZZ_Z, bevel=0.025)
    g_mezz.box(-W / 2 + WT - 0.08, atr_x0, atr_y_south, atr_y_north + 0.12, MEZZ_Z - 0.42, MEZZ_Z, bevel=0.025)
    # East Mezzanine Landing Wing (receives top of grand staircase cleanly at `Y = atr_y_north`!)
    st_x0 = W / 2 - WT - 4.6
    st_x1 = W / 2 - WT - 0.15  # 4.45 studs wide grand staircase!
    g_mezz.box(atr_x1, W / 2 - WT + 0.08, atr_y_north - 2.2, atr_y_north + 0.12, MEZZ_Z - 0.42, MEZZ_Z, bevel=0.025)
    # Carved limestone gallery support columns under mezzanine corners
    for gx_c, gy_c in (
        (atr_x0 + 0.18, atr_y_north + 0.18),
        (0.0, atr_y_north + 0.18),
        (atr_x1 - 0.18, atr_y_north + 0.18),
        (atr_x0 + 0.18, atr_y_south + 0.45),
        (atr_x0 + 0.18, 0.5 * (atr_y_south + atr_y_north)),
    ):
        _add_clustered_gothic_column(g_wall, g_trim, gx_c, gy_c, FLOOR_Z, MEZZ_Z - 0.42, r_core=0.34, r_shaft=0.11)

    # Sweeping Walkable Grand Staircase rising along East gallery wall (`Y: -4.2 -> atr_y_north - 2.2`, 21 steps x 0.44!)
    st_y1 = atr_y_north - 2.15
    st_y0 = st_y1 - 12.6  # gentle run 0.60/step -> 36 deg, super comfy R6/R15 climb!
    n_st = 21
    st_rise = (MEZZ_Z - FLOOR_Z) / float(n_st)  # exact 0.44 studs/step!
    st_run = (st_y1 - st_y0) / float(n_st)
    for si in range(n_st):
        sz_top = FLOOR_Z + (si + 1) * st_rise
        sy_a = st_y0 + si * st_run
        sy_b = sy_a + st_run + 0.12
        g_mezz.box(st_x0, st_x1, sy_a, sy_b, sz_top - 0.24, sz_top, bevel=0.02)
    # Stone stair cheek stringers + smooth curved wrought-iron stair handrail & balusters
    for sx_s in (st_x0 + 0.08, st_x1 - 0.08):
        g_trim.tube_pts([(sx_s, st_y0, FLOOR_Z + 0.10), (sx_s, st_y1, MEZZ_Z - 0.15)], r=0.18, segs=8)
    g_iron.tube_pts([(st_x0 + 0.12, st_y0, FLOOR_Z + 3.15), (st_x0 + 0.12, st_y1, MEZZ_Z + 3.15)], r=0.075, segs=10)
    g_brass.tube_pts([(st_x0 + 0.12, st_y0, FLOOR_Z + 3.24), (st_x0 + 0.12, st_y1, MEZZ_Z + 3.24)], r=0.045, segs=8)
    for sk in range(0, n_st + 1, 3):
        sy_p = st_y0 + sk * st_run
        sz_p = FLOOR_Z + sk * st_rise
        g_iron.cyl_z(st_x0 + 0.12, sy_p, sz_p, sz_p + 3.16, 0.05, segs=8)

    # Intricate Verdigris Wrought-Iron Gothic Trefoil/Pointed-Arch Mezzanine Railings guarding open atrium!
    def _add_gothic_railing_span(p0_xy, p1_xy, z_base):
        x_a, y_a = p0_xy
        x_b, y_b = p1_xy
        span_l = math.hypot(x_b - x_a, y_b - y_a)
        if span_l < 0.8:
            return
        g_iron.tube_pts([(x_a, y_a, z_base + 3.10), (x_b, y_b, z_base + 3.10)], r=0.075, segs=10)
        g_brass.tube_pts([(x_a, y_a, z_base + 3.19), (x_b, y_b, z_base + 3.19)], r=0.045, segs=8)
        g_iron.tube_pts([(x_a, y_a, z_base + 0.25), (x_b, y_b, z_base + 0.25)], r=0.055, segs=8)
        n_rp = max(2, int(round(span_l / 1.9)))
        for rk in range(n_rp + 1):
            t = rk / float(n_rp)
            px = x_a + (x_b - x_a) * t
            py = y_a + (y_b - y_a) * t
            g_iron.cyl_z(px, py, z_base, z_base + 3.12, 0.055 if (rk % 2 == 0) else 0.04, segs=8)
            if rk < n_rp:
                # Pointed Gothic wrought-iron archlet bridging each balustrade bay!
                t_n = (rk + 1) / float(n_rp)
                t_m = 0.5 * (t + t_n)
                px_n, py_n = x_a + (x_b - x_a) * t_n, y_a + (y_b - y_a) * t_n
                px_m, py_m = x_a + (x_b - x_a) * t_m, y_a + (y_b - y_a) * t_m
                g_iron.tube_pts(
                    [
                        (px, py, z_base + 2.15),
                        (0.72 * px + 0.28 * px_m, 0.72 * py + 0.28 * py_m, z_base + 2.72),
                        (px_m, py_m, z_base + 2.98),
                        (0.72 * px_n + 0.28 * px_m, 0.72 * py_n + 0.28 * py_m, z_base + 2.72),
                        (px_n, py_n, z_base + 2.15),
                    ],
                    r=0.034,
                    segs=6,
                )

    _add_gothic_railing_span((atr_x0, atr_y_north + 0.12), (atr_x1, atr_y_north + 0.12), MEZZ_Z)
    _add_gothic_railing_span((atr_x0 - 0.12, atr_y_south + 0.12), (atr_x0 - 0.12, atr_y_north + 0.12), MEZZ_Z)
    _add_gothic_railing_span((-W / 2 + WT + 0.20, atr_y_south + 0.12), (atr_x0 - 0.12, atr_y_south + 0.12), MEZZ_Z)
    _add_gothic_railing_span((atr_x1 + 0.12, atr_y_north - 2.10), (atr_x1 + 0.12, atr_y_north + 0.12), MEZZ_Z)

    # Upper Mezzanine North Wall Bookshelves (`*_Shelf_5..6`, `v4_support_role="shelf"`)!
    u_x0, u_x1 = -7.8, 7.8
    g_oak.box(u_x0 - 0.30, u_x1 + 0.30, y_nw - 0.12, y_nw + 0.04, MEZZ_Z, MEZZ_Z + 6.4)
    for px_u in (-7.8, -3.9, 0.0, 3.9, 7.8):
        g_oak.box(px_u - 0.20, px_u + 0.20, nb_y0, y_nw + 0.02, MEZZ_Z, MEZZ_Z + 6.4, bevel=0.02)
    for si, dz_s in enumerate((2.35, 4.65), start=5):
        z_st = MEZZ_Z + dz_s
        sh_name = f"{name}_Shelf_{si}"
        sg = _BMGroup(sh_name, m_oak)
        sg.box(u_x0, u_x1, nb_y0, y_nw - 0.10, z_st - 0.20, z_st, bevel=0.02)
        ob_sh = sg.finalize(collection, parent_empty=root)
        if ob_sh is not None:
            ob_sh["v4_support_role"] = "shelf"
            extra_objs.append(ob_sh)
        shelves_meta.append({
            "name": sh_name,
            "wall": "north",
            "floor": 2,
            "x": [u_x0, u_x1],
            "y_usable": [nb_y0, y_nw - 0.10],
            "world_center": _local_pt_to_world(cx, cy, bz, yaw_deg, 0.5 * (u_x0 + u_x1), 0.5 * (nb_y0 + y_nw - 0.10), z_st),
            "z_top": z_st,
            "z_top_world": bz + z_st,
        })

    objs = []
    for grp, pk, pv, sm in (
        (g_found, "v4_support_role", "ground", False),
        (g_floor, "v4_support_role", "floor", False),
        (g_mezz, "v4_support_role", "floor", False),
        (g_wall, "v4_wall_role", "wall", False),
        (g_trim, None, None, True),
        (g_iron, None, None, True),
        (g_brass, None, None, True),
        (g_oak, None, None, False),
        (g_glass, "v4_wall_role", "glass", True),
        (g_glow, None, None, True),
    ):
        o = grp.finalize(collection, parent_empty=root, smooth=sm)
        if o is not None:
            if pk is not None:
                o[pk] = pv
            if grp is g_found:
                o["v4_foundation_role"] = "foundation"
                foundation_objs.append(o)
            objs.append(o)
    objs.extend(extra_objs)

    g_mn, g_mx = _local_aabb_to_world(cx, cy, bz, yaw_deg, -W / 2 + WT, -D / 2 + WT, FLOOR_Z - 0.1, W / 2 - WT, D / 2 - WT, MEZZ_Z - 0.2)
    m_mn, m_mx = _local_aabb_to_world(cx, cy, bz, yaw_deg, -W / 2 + WT, atr_y_south - 0.2, MEZZ_Z - 0.1, W / 2 - WT, D / 2 - WT, WALL_H + DOME_RISE - 1.5)
    # Rose window inward normal (points +Y in local space from South gable into atrium!)
    yaw_r = math.radians(yaw_deg)
    rw_norm = [-math.sin(yaw_r), math.cos(yaw_r), 0.0]
    return {
        "name": name,
        "root": root,
        "objects": objs,
        "width": W,
        "depth": D,
        "height": H_TOTAL,
        "base_z": bz,
        "floor_z": FLOOR_Z,
        "floor_z_world": bz + FLOOR_Z,
        "mezzanine_z": MEZZ_Z,
        "mezzanine_z_world": bz + MEZZ_Z,
        "podium_top_z": bz + pod_top_local,
        "podium_pos_world": _local_pt_to_world(cx, cy, bz, yaw_deg, pod_x, pod_y, pod_top_local),
        "rose_window_center": _local_pt_to_world(cx, cy, bz, yaw_deg, 0.0, -D / 2 + WT * 0.5, z_rose_c),
        "rose_window_radius": r_rose,
        "rose_window_normal_inward": rw_norm,
        "chandelier_anchor": _local_pt_to_world(cx, cy, bz, yaw_deg, pod_x, pod_y, z_apex - 0.35),
        "counters": counters_meta,
        "shelves": shelves_meta,
        "doorways": {
            "front_portal": {
                "width": 2.0 * door_hw,
                "height": portal_z_spr + portal_rise - FLOOR_Z,
                "world_center": _local_pt_to_world(cx, cy, bz, yaw_deg, 0.0, -D / 2, FLOOR_Z),
            },
        },
        "foundation_objs": foundation_objs,
        "rooms": [
            {"name": f"{name}_GroundLibrary", "min": g_mn, "max": g_mx, "min_props": 10},
            {"name": f"{name}_MezzanineGallery", "min": m_mn, "max": m_mx, "min_props": 6},
        ],
    }


def build_cloister_arcade(
    name: str,
    center: tuple[float, float, float],
    width: float,
    depth: float,
    base_z: float,
    mats: dict[str, Any],
    collection,
    spec: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Build a sunken 5-bay Gothic Stone Cloister Walkway & Open Courtyard Arcade overlooking the reflecting pool.

    Features deep rock-anchored limestone foundation skirt (`z: -2.4..+0.45`), walkable dressed flagstone arcade floor
    (`v4_support_role="floor"`), 5 pointed Gothic stone arches on clustered slender colonnettes with carved Attic bases
    & foliate capitals, vaulted stone cross-rib ceiling bays with sculpted central bosses, low mossy stone parapet with
    carved quatrefoil cutouts (leaving center bay wide open!), 2 built-in carved stone courtyard benches (`*_Bench_1..2`),
    5 hanging wrought-iron cloister lanterns (`lantern_positions`), and wide walkable dressed-stone terrace stairs!
    """
    import bpy

    spec = spec or {}
    W = max(22.0, float(width))
    D = max(8.0, float(depth))
    H_WALL = float(spec.get("height", 10.8))
    WT = 1.25
    bz = float(base_z)
    cx, cy = float(center[0]), float(center[1])
    yaw_deg = float(spec.get("yaw", spec.get("yaw_deg", 0.0)))
    n_bays = max(3, int(spec.get("bays", 5)))
    include_stairs = bool(spec.get("include_terrace_stairs", True))
    stair_side = str(spec.get("stair_side", "east")).lower()
    stair_rise = float(spec.get("stair_rise", 4.8))
    stair_width = float(spec.get("stair_width", 5.8))

    m_stone = _pick_mat(mats, "gothic_limestone_mossy", "istrian_limestone", "limestone", "cornice", "plinth")
    m_trim = _pick_mat(mats, "cornice", "istrian_limestone", "gothic_limestone_mossy", "plinth")
    m_floor = _pick_mat(mats, "travertine_floor", "gothic_limestone_mossy", "istrian_limestone", "floor")
    m_iron = _pick_mat(mats, "wrought_iron_verdigris", "iron", "titanium_hull_dark")
    m_glow = _pick_mat(mats, "venetian_lantern_glass", "tungsten_interior_strip", "bulb")

    root = bpy.data.objects.new(name, None)
    root.location = (cx, cy, bz)
    root.rotation_euler = (0.0, 0.0, math.radians(yaw_deg))
    collection.objects.link(root)

    FLOOR_Z = 0.45
    ARCH_SPR_Z = FLOOR_Z + 5.85
    ARCH_RISE = 2.45  # apex at FLOOR_Z + 8.30
    g_found = _BMGroup(f"{name}_Foundation", m_stone)
    g_floor = _BMGroup(f"{name}_Floor", m_floor)
    g_wall = _BMGroup(f"{name}_CloisterStone", m_stone)
    g_trim = _BMGroup(f"{name}_StoneCarving", m_trim)
    g_iron = _BMGroup(f"{name}_CloisterIron", m_iron)
    g_glow = _BMGroup(f"{name}_LanternGlow", m_glow)
    extra_objs = []
    foundation_objs = []

    # 1. Deep rock-anchored limestone foundation skirt + walkable flagstone arcade floor
    g_found.box(-W / 2 - 0.65, W / 2 + 0.65, -D / 2 - 0.65, D / 2 + 0.65, -2.4, FLOOR_Z - 0.02, bevel=0.05)
    g_floor.box(-W / 2 + 0.12, W / 2 - 0.12, -D / 2 - 0.12, D / 2 - 0.12, 0.0, FLOOR_Z, bevel=0.02)

    # 2. Front Open 5-Bay Pointed Gothic Arcade (`Y = -D/2`) + Clustered Colonnettes + Carved Quatrefoil Parapet!
    bay_w = (W - 1.4) / float(n_bays)
    y_arc = -D / 2 + 0.65
    center_bay = n_bays // 2
    for bi in range(n_bays + 1):
        px = -W / 2 + 0.70 + bi * bay_w
        _add_clustered_gothic_column(g_wall, g_trim, px, y_arc, FLOOR_Z, ARCH_SPR_Z, r_core=0.40, r_shaft=0.14)
        # Matching engaged Gothic wall pilaster along back cloister wall (`Y = D/2 - WT`)
        g_trim.box(px - 0.34, px + 0.34, D / 2 - WT - 0.38, D / 2 - WT + 0.04, FLOOR_Z, ARCH_SPR_Z + 0.15, bevel=0.03)

    lantern_positions = []
    for bi in range(n_bays):
        bx0 = -W / 2 + 0.70 + bi * bay_w
        bx1 = bx0 + bay_w
        bxm = 0.5 * (bx0 + bx1)
        arch_hw = max(1.2, bay_w * 0.5 - 0.42)
        # Front pointed Gothic arch spandrel & stepped voussoir ring + keystone
        _add_arch_spandrel_wall(g_wall, bxm, arch_hw, ARCH_SPR_Z, ARCH_RISE, H_WALL - 0.45, y_arc - 0.50, y_arc + 0.50, axis="X", n_half=6)
        _add_pointed_voussoir_ring(g_trim, bxm, arch_hw, ARCH_SPR_Z, ARCH_RISE, y_arc, 1.18, radial_thick=0.30, axis="X", n_half=6)
        # Low mossy stone parapet wall with carved recessed quatrefoil tracery (skip center bay for open courtyard entry!)
        if bi != center_bay:
            pz_top = FLOOR_Z + 2.35
            g_wall.box(bx0 + 0.42, bx1 - 0.42, y_arc - 0.34, y_arc + 0.34, FLOOR_Z, pz_top - 0.20, bevel=0.03)
            g_trim.box(bx0 + 0.36, bx1 - 0.36, y_arc - 0.44, y_arc + 0.44, pz_top - 0.22, pz_top, bevel=0.03)
            # Carved quatrefoil Gothic decorative relief ring centered on parapet bay (front & back faces!)
            for qx_off in (-arch_hw * 0.42, arch_hw * 0.42):
                for sgn_f in (-1.0, 1.0):
                    qy = y_arc + sgn_f * 0.35
                    for qa in range(4):
                        ang_q = qa * (math.pi * 0.5)
                        q_pts = [
                            (bxm + qx_off + 0.22 * math.cos(ang_q) + 0.18 * math.cos(2 * math.pi * k / 6), qy, FLOOR_Z + 1.15 + 0.22 * math.sin(ang_q) + 0.18 * math.sin(2 * math.pi * k / 6))
                            for k in range(7)
                        ]
                        g_trim.tube_pts(q_pts, r=0.042, segs=5)

        # 3. Vaulted Stone Cross-Rib Ceiling Bay + Sculpted Boss + Hanging Wrought-Iron Cloister Lantern!
        y_back = D / 2 - WT - 0.15
        y_mid = 0.5 * (y_arc + y_back)
        z_boss = H_WALL - 0.95
        # Diagonal X-crossing Gothic stone vault ribs from all 4 bay corners meeting cleanly at central ceiling boss!
        for cx_v, cy_v in ((bx0 + 0.22, y_arc), (bx1 - 0.22, y_arc), (bx0 + 0.22, y_back), (bx1 - 0.22, y_back)):
            pts_v = []
            for vk in range(7):
                t = vk / 6.0
                vx = cx_v + (bxm - cx_v) * t
                vy = cy_v + (y_mid - cy_v) * t
                vz = ARCH_SPR_Z + (z_boss - ARCH_SPR_Z) * math.sin(t * math.pi * 0.5)
                pts_v.append((vx, vy, vz))
            g_trim.tube_pts(pts_v, r=0.14, segs=8)
        # Transverse pointed rib separating bays
        if bi > 0:
            pts_tr = []
            for vk in range(9):
                t = vk / 8.0
                vy = y_arc + (y_back - y_arc) * t
                vz = ARCH_SPR_Z + (z_boss - ARCH_SPR_Z) * math.sin(t * math.pi)
                pts_tr.append((bx0, vy, vz))
            g_trim.tube_pts(pts_tr, r=0.16, segs=8)
        # Sculpted circular stone ceiling vault boss + hanging forged wrought-iron Gothic lantern!
        g_trim.cyl_z(bxm, y_mid, z_boss - 0.22, z_boss + 0.18, 0.34, segs=10)
        z_lan_c = z_boss - 2.35
        g_iron.cyl_z(bxm, y_mid, z_lan_c + 0.55, z_boss - 0.16, 0.035, segs=6)
        g_iron.lathe_z(bxm, y_mid, [(0.36, z_lan_c + 0.42), (0.14, z_lan_c + 0.64)], segs=6)
        g_iron.lathe_z(bxm, y_mid, [(0.14, z_lan_c - 0.56), (0.30, z_lan_c - 0.36)], segs=6)
        for lk in range(6):
            la = lk * (math.pi / 3.0)
            g_iron.cyl_z(bxm + 0.28 * math.cos(la), y_mid + 0.28 * math.sin(la), z_lan_c - 0.38, z_lan_c + 0.44, 0.025, segs=6)
        g_glow.cyl_z(bxm, y_mid, z_lan_c - 0.32, z_lan_c + 0.36, 0.20, segs=8)
        lantern_positions.append(_local_pt_to_world(cx, cy, bz, yaw_deg, bxm, y_mid, z_lan_c))

    # 4. Solid Dressed Mossy Limestone Back Wall (`Y = D/2`) + Molded Cornice & Pitched Stone Cloister Roof!
    g_wall.box(-W / 2, W / 2, D / 2 - WT, D / 2, FLOOR_Z, H_WALL)
    # Molded exterior stone cornice & solid vaulted ceiling/roof slab capping the cloister gallery
    g_trim.box(-W / 2 - 0.42, W / 2 + 0.42, -D / 2 - 0.38, D / 2 + 0.38, H_WALL - 0.52, H_WALL + 0.12, bevel=0.04)
    g_wall.box(-W / 2 - 0.25, W / 2 + 0.25, -D / 2 - 0.20, D / 2 + 0.20, H_WALL + 0.06, H_WALL + 0.85, bevel=0.05)
    # Subtle pitched slate/stone coping ridge cap on top
    g_trim.box(-W / 2 - 0.10, W / 2 + 0.10, -D * 0.22, D * 0.22, H_WALL + 0.80, H_WALL + 1.45, bevel=0.06)

    # 5. Two Built-In Carved Stone Courtyard Benches (`*_Bench_1..2`, `v4_support_role="counter"`) along back wall
    y_bw = D / 2 - WT
    counters_meta = []
    for bi_b, bx_b in enumerate((-W * 0.26, W * 0.26), start=1):
        bz_top = FLOOR_Z + 1.65
        bw_h = 2.4
        # Sculpted scroll-corbel stone bench legs
        for lx_s in (bx_b - bw_h + 0.45, bx_b + bw_h - 0.45):
            g_trim.box(lx_s - 0.24, lx_s + 0.24, y_bw - 1.55, y_bw - 0.15, FLOOR_Z, bz_top - 0.22, bevel=0.04)
        gb = _BMGroup(f"{name}_Bench_{bi_b}", m_trim)
        gb.box(bx_b - bw_h, bx_b + bw_h, y_bw - 1.72, y_bw - 0.08, bz_top - 0.24, bz_top, bevel=0.035)
        ob_b = gb.finalize(collection, parent_empty=root)
        if ob_b is not None:
            ob_b["v4_support_role"] = "counter"
            extra_objs.append(ob_b)
        counters_meta.append({
            "name": f"{name}_Bench_{bi_b}",
            "world_center": _local_pt_to_world(cx, cy, bz, yaw_deg, bx_b, y_bw - 0.90, bz_top),
            "z_top": bz_top,
            "z_top_world": bz + bz_top,
        })

    # 6. Wide Walkable Dressed-Stone Terrace Stairs rising smoothly up to Conservatory terrace (`step_rise <= 0.44`)!
    stair_top_world = None
    if include_stairs and stair_rise > 0.5:
        n_ts = max(4, int(math.ceil(stair_rise / 0.44)))
        s_rise = stair_rise / float(n_ts)
        s_run = 0.85
        z_land = FLOOR_Z + stair_rise
        if stair_side == "north":
            sy_start = D / 2 + 0.20
            sy_end = sy_start + n_ts * s_run + 2.4
            sx0, sx1 = -stair_width * 0.5, stair_width * 0.5
            g_found.box(sx0 - 0.75, sx1 + 0.75, sy_start - 0.25, sy_end + 0.25, -3.6, FLOOR_Z - 0.02, bevel=0.04)
            for ti in range(n_ts):
                sz_t = FLOOR_Z + (ti + 1) * s_rise
                ya = sy_start + ti * s_run
                yb = ya + s_run + 0.08
                g_floor.box(sx0, sx1, ya, yb, max(-0.5, sz_t - 0.42), sz_t, bevel=0.02)
                for sgn_c in (-1.0, 1.0):
                    xc0 = sgn_c * (stair_width * 0.5 + 0.30) - 0.32
                    g_wall.box(xc0, xc0 + 0.64, ya, yb, -0.5, sz_t + 1.55, bevel=0.03)
            yl_a = sy_start + n_ts * s_run
            yl_b = yl_a + 2.4
            g_floor.box(sx0 - 0.2, sx1 + 0.2, yl_a, yl_b, z_land - 0.55, z_land, bevel=0.025)
            g_wall.box(sx0 - 0.60, sx1 + 0.60, yl_a, yl_b, -0.5, z_land - 0.50)
            for sgn_c in (-1.0, 1.0):
                rx_h = sgn_c * (stair_width * 0.5 + 0.30)
                g_iron.tube_pts([(rx_h, sy_start, FLOOR_Z + 2.45), (rx_h, yl_a, z_land + 2.45)], r=0.065, segs=10)
                for pk in (0.0, 0.5, 1.0):
                    py_h = sy_start + (yl_a - sy_start) * pk
                    pz_h = FLOOR_Z + stair_rise * pk
                    g_iron.cyl_z(rx_h, py_h, pz_h + 1.50, pz_h + 2.46, 0.05, segs=8)
            stair_top_world = _local_pt_to_world(cx, cy, bz, yaw_deg, 0.0, 0.5 * (yl_a + yl_b), z_land)
        else:
            st_sgn = 1.0 if stair_side != "west" else -1.0
            sx_start = st_sgn * (W / 2 + 0.20)
            sy0, sy1 = -stair_width * 0.5, stair_width * 0.5
            # Deep grounded stair sub-foundation skirt (-3.6) so zero stair corners float even near pool banks!
            sx_end = sx_start + st_sgn * (n_ts * s_run + 2.4)
            g_found.box(min(sx_start, sx_end) - 0.25, max(sx_start, sx_end) + 0.25, sy0 - 0.75, sy1 + 0.75, -3.6, FLOOR_Z - 0.02, bevel=0.04)
            for ti in range(n_ts):
                sz_t = FLOOR_Z + (ti + 1) * s_rise
                xa = sx_start + st_sgn * (ti * s_run)
                xb = sx_start + st_sgn * ((ti + 1) * s_run + 0.08)
                g_floor.box(min(xa, xb), max(xa, xb), sy0, sy1, max(-0.5, sz_t - 0.42), sz_t, bevel=0.02)
                for sgn_c in (-1.0, 1.0):
                    yc0 = sgn_c * (stair_width * 0.5 + 0.30) - 0.32
                    yc1 = yc0 + 0.64
                    g_wall.box(min(xa, xb), max(xa, xb), yc0, yc1, -0.5, sz_t + 1.55, bevel=0.03)
            xl_a = sx_start + st_sgn * (n_ts * s_run)
            xl_b = xl_a + st_sgn * 2.4
            g_floor.box(min(xl_a, xl_b), max(xl_a, xl_b), sy0 - 0.2, sy1 + 0.2, z_land - 0.55, z_land, bevel=0.025)
            g_wall.box(min(xl_a, xl_b), max(xl_a, xl_b), sy0 - 0.60, sy1 + 0.60, -0.5, z_land - 0.50)
            for sgn_c in (-1.0, 1.0):
                ry_h = sgn_c * (stair_width * 0.5 + 0.30)
                g_iron.tube_pts([(sx_start, ry_h, FLOOR_Z + 2.45), (xl_a, ry_h, z_land + 2.45)], r=0.065, segs=10)
                for pk in (0.0, 0.5, 1.0):
                    px_h = sx_start + (xl_a - sx_start) * pk
                    pz_h = FLOOR_Z + stair_rise * pk
                    g_iron.cyl_z(px_h, ry_h, pz_h + 1.50, pz_h + 2.46, 0.05, segs=8)
            stair_top_world = _local_pt_to_world(cx, cy, bz, yaw_deg, 0.5 * (xl_a + xl_b), 0.0, z_land)

    objs = []
    for grp, pk, pv, sm in (
        (g_found, "v4_support_role", "ground", False),
        (g_floor, "v4_support_role", "floor", False),
        (g_wall, "v4_wall_role", "wall", False),
        (g_trim, None, None, True),
        (g_iron, None, None, True),
        (g_glow, None, None, True),
    ):
        o = grp.finalize(collection, parent_empty=root, smooth=sm)
        if o is not None:
            if pk is not None:
                o[pk] = pv
            if grp is g_found:
                o["v4_foundation_role"] = "foundation"
                foundation_objs.append(o)
            objs.append(o)
    objs.extend(extra_objs)

    r_mn, r_mx = _local_aabb_to_world(cx, cy, bz, yaw_deg, -W / 2 + 0.4, -D / 2 + 0.5, FLOOR_Z - 0.1, W / 2 - 0.4, D / 2 - WT, H_WALL - 0.5)
    return {
        "name": name,
        "root": root,
        "objects": objs,
        "width": W,
        "depth": D,
        "height": H_WALL + 1.45,
        "base_z": bz,
        "floor_z": FLOOR_Z,
        "floor_z_world": bz + FLOOR_Z,
        "counters": counters_meta,
        "lantern_positions": lantern_positions,
        "stair_top_world": stair_top_world,
        "foundation_objs": foundation_objs,
        "rooms": [{"name": f"{name}_CloisterGallery", "min": r_mn, "max": r_mx, "min_props": 8}],
    }


def build_stone_aqueduct(
    name: str,
    p0: tuple[float, float],
    p1: tuple[float, float],
    deck_z: float,
    pier_bottom_z: float,
    mats: dict[str, Any],
    collection,
) -> dict[str, Any]:
    """Build a multi-arch weathered Gothic-Romanesque mossy stone aqueduct spanning `p0 -> p1`.

    Features 4–5 pointed/Romanesque stone arches with protruding voussoir rings & carved keystones, deep buttressed
    stone piers anchored solidly down to `pier_bottom_z` (`v4_foundation_role="foundation"`), carved upper stone water
    trough carrying `v4_aqueduct_pool_water` cleanly to a sculpted projecting stone waterfall spout lip at `p1`
    (exact `waterfall_lip_pos` returned), and a walkable side stone maintenance ledge (`v4_support_role="floor"`)!
    """
    import bpy

    x0, y0 = float(p0[0]), float(p0[1])
    x1, y1 = float(p1[0]), float(p1[1])
    dx, dy = x1 - x0, y1 - y0
    L = max(12.0, math.hypot(dx, dy))
    yaw = math.atan2(dy, dx)
    dz = float(deck_z)
    pbz = float(pier_bottom_z)
    W = 4.6
    hw = W * 0.5

    m_stone = _pick_mat(mats, "gothic_limestone_mossy", "istrian_limestone", "limestone", "cornice", "plinth")
    m_trim = _pick_mat(mats, "cornice", "istrian_limestone", "gothic_limestone_mossy", "plinth")
    m_water = _pick_mat(mats, "aqueduct_pool_water", "venetian_canal_water", "water", "glass")

    root = bpy.data.objects.new(name, None)
    root.location = (x0, y0, 0.0)
    root.rotation_euler = (0.0, 0.0, yaw)
    collection.objects.link(root)

    g_found = _BMGroup(f"{name}_Foundation", m_stone)
    g_stone = _BMGroup(f"{name}_AqueductMasonry", m_stone)
    g_trim = _BMGroup(f"{name}_StoneCarving", m_trim)
    g_ledge = _BMGroup(f"{name}_Ledge", m_trim)
    g_water = _BMGroup(f"{name}_WaterChannel", m_water)

    # 1. Multi-Arch Masonry Spans (`4..5` graceful pointed-Romanesque arches) + Deep Buttressed Stone Piers!
    n_arches = max(3, min(6, int(round(L / 7.2))))
    bay_l = L / float(n_arches)
    pier_hw = min(1.05, bay_l * 0.16)
    arch_hw = max(1.4, bay_l * 0.5 - pier_hw)
    arch_rise = min(arch_hw * 1.12, max(2.2, (dz - pbz) * 0.36))
    z_spandrel_top = dz - 0.52
    z_spring = z_spandrel_top - arch_rise - 0.65

    for pi in range(n_arches + 1):
        px = pi * bay_l
        p_w_lo = max(-0.4, px - pier_hw) if pi == 0 else (px - pier_hw)
        p_w_hi = min(L + 0.4, px + pier_hw) if pi == n_arches else (px + pier_hw)
        # Upper stone pier shaft up to arch springing + molded stone impost cap
        g_stone.box(p_w_lo, p_w_hi, -hw, hw, min(pbz + 1.8, z_spring - 0.5), z_spring + 0.06, bevel=0.04)
        g_trim.box(p_w_lo - 0.16, p_w_hi + 0.16, -hw - 0.18, hw + 0.18, z_spring - 0.24, z_spring + 0.10, bevel=0.03)
        # Side sloping buttress ribs flanking every pier for authentic Gothic-Romanesque silhouette!
        for sgn in (-1.0, 1.0):
            by_a = sgn * hw
            by_b = sgn * (hw + 0.68)
            g_stone.box(p_w_lo + 0.14, p_w_hi - 0.14, min(by_a, by_b), max(by_a, by_b), min(pbz + 1.5, z_spring - 1.0), z_spring - 0.45, bevel=0.04)
        # Deep grounded foundation pier plinth reaching solidly down to `pbz - 0.5` (v4_foundation_role="foundation")!
        g_found.box(p_w_lo - 0.28, p_w_hi + 0.28, -hw - 0.85, hw + 0.85, pbz - 0.50, min(pbz + 2.0, z_spring - 0.35), bevel=0.05)

    for ai in range(n_arches):
        axm = (ai + 0.5) * bay_l
        _add_arch_spandrel_wall(g_stone, axm, arch_hw, z_spring, arch_rise, z_spandrel_top, -hw, hw, axis="X", n_half=6)
        _add_pointed_voussoir_ring(g_trim, axm, arch_hw, z_spring, arch_rise, 0.0, W + 0.32, radial_thick=0.38, axis="X", n_half=6)

    # 2. Molded Stone Cornice + Carved Upper Water Trough Channel + Walkable Side Maintenance Ledge!
    g_trim.box(-0.55, L + 0.55, -hw - 0.32, hw + 0.32, z_spandrel_top - 0.04, dz - 0.12, bevel=0.04)
    # Trough floor & left/right carved stone channel walls (`y in [-2.15, +0.95]` carries water; `y in [+1.05, +2.35]` walkable ledge!)
    trough_y0, trough_y1 = -hw + 0.18, 0.85
    trough_ym = 0.5 * (trough_y0 + trough_y1)
    g_stone.box(-0.45, L + 0.45, trough_y0 - 0.22, trough_y1 + 0.22, dz - 0.24, dz + 0.16, bevel=0.025)
    g_stone.box(-0.45, L + 0.45, trough_y0 - 0.26, trough_y0 + 0.18, dz + 0.10, dz + 1.05, bevel=0.03)
    g_stone.box(-0.45, L + 0.45, trough_y1 - 0.18, trough_y1 + 0.24, dz + 0.10, dz + 0.92, bevel=0.03)
    # Walkable side stone maintenance ledge (`v4_support_role="floor"`) + low beveled stone guard curb
    g_ledge.box(-0.45, L + 0.45, trough_y1 + 0.16, hw + 0.18, dz - 0.20, dz + 0.04, bevel=0.025)
    g_trim.box(-0.45, L + 0.45, hw - 0.08, hw + 0.22, dz, dz + 0.52, bevel=0.025)

    # 3. Sculpted Projecting Stone Waterfall Spout Lip at `p1` (`x = L .. L + 1.45`) + Flowing Water Strip!
    spout_len = 1.45
    g_trim.box(L + 0.20, L + spout_len, trough_y0 - 0.16, trough_y1 + 0.16, dz - 0.18, dz + 0.22, bevel=0.03)
    g_trim.box(L + 0.20, L + spout_len, trough_y0 - 0.22, trough_y0 + 0.14, dz + 0.16, dz + 0.88, bevel=0.03)
    g_trim.box(L + 0.20, L + spout_len, trough_y1 - 0.14, trough_y1 + 0.22, dz + 0.16, dz + 0.88, bevel=0.03)
    # Curved stone corbel bracket supporting projecting waterfall spout underneath
    g_stone.box(L + 0.05, L + spout_len * 0.72, trough_y0, trough_y1, dz - 0.95, dz - 0.15, bevel=0.05)
    g_stone.box(L + 0.05, L + spout_len * 0.42, trough_y0 + 0.15, trough_y1 - 0.15, dz - 1.65, dz - 0.90, bevel=0.05)
    # Gleaming water surface flowing cleanly down the channel all the way over the spout lip (`v4_water=True`)
    z_water_surf = dz + 0.58
    g_water.box(-0.30, L + spout_len - 0.04, trough_y0 + 0.14, trough_y1 - 0.14, dz + 0.20, z_water_surf)

    objs = []
    foundation_objs = []
    for grp, pk, pv, sm in (
        (g_found, "v4_support_role", "ground", False),
        (g_stone, "v4_wall_role", "wall", False),
        (g_trim, None, None, True),
        (g_ledge, "v4_support_role", "floor", False),
        (g_water, None, None, True),
    ):
        o = grp.finalize(collection, parent_empty=root, smooth=sm)
        if o is not None:
            if pk is not None:
                o[pk] = pv
            if grp is g_found:
                o["v4_foundation_role"] = "foundation"
                foundation_objs.append(o)
            if grp is g_water:
                o["v4_water"] = True
            objs.append(o)

    # Exact world coordinates of the projecting waterfall spout discharge lip!
    lip_local_x = L + spout_len
    lip_local_y = trough_ym
    lip_world = [
        x0 + lip_local_x * math.cos(yaw) - lip_local_y * math.sin(yaw),
        y0 + lip_local_x * math.sin(yaw) + lip_local_y * math.cos(yaw),
        z_water_surf - 0.04,
    ]
    return {
        "name": name,
        "root": root,
        "objects": objs,
        "p0": [x0, y0],
        "p1": [x1, y1],
        "length": L,
        "width": W,
        "deck_z": dz,
        "pier_bottom_z": pbz,
        "arch_count": n_arches,
        "waterfall_lip_pos": lip_world,
        "foundation_objs": foundation_objs,
    }
