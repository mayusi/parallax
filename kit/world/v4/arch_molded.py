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
