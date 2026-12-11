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

    def finalize(self, collection, parent_empty=None):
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
