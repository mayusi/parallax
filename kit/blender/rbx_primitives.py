"""rbx_primitives.py — Procedural geometry primitives, profiles, extrusions, sweeps, lofts,
deformations, and adaptive cylinder segment helpers extracted from rbx.py.

Provides PrimitivesMixin (inherited by rbx.Asset) and module-level helper references.
Safe to import in both Blender 5.2 and standalone Python 3.11.
"""

import contextlib
import math
import os
import sys

_HERE = os.path.dirname(os.path.abspath(__file__))
if _HERE not in sys.path:
    sys.path.insert(0, _HERE)

from rbx_core import (  # noqa: E402, F401
    BL_FROM_RBX,
    LARGE_OPENING,
    Matrix,
    REPO,
    STRIP_ON,
    STRIP_S,
    STRIP_T,
    SWEEP_SEAM,
    SWEEP_SEAM_TWIST,
    Vector,
    _MANIFOLD,
    _PLANES,
    _Y_TO_AXIS,
    _Z_TO_Y,
    _bm_arrays,
    _drop_micro_faces,
    _faces_in_order,
    _fillet,
    _mesh_faults,
    _repair_bm,
    _shrink,
    _two_sided_bm,
    bmesh,
    bpy,
    contextlib,
    math,
    os,
    rbx_deform,
    rbx_poly,
    rbx_repair,
    rbx_repeat,
    rbx_stamps,
    rbx_strew,
    rbx_subd,
    rbx_sweep,
    rbx_through,
)


class PrimitivesMixin:
    """Mixin providing procedural primitives, sweeps/lofts, deformations, and adaptive segment helpers for rbx.Asset."""

    @contextlib.contextmanager
    def repeat(self, count=None, step=None, around=None, along=None, centre=None, angle=None, rise=None,
               spacing=None, follow=None, smooth=None, vary=None, at=None):
        """Everything created inside is REPEATED (rbx_repeat) - build ONE tooth, spoke or link:
            with a.repeat(12, step=(0, 0, 0.3)):                 a ROW: each copy `step` (studs) from the last
            with a.repeat(8, around="Y", centre=(0, 1, 0)):      a RING about an axis through `centre`: a full turn,
                                                                 or angle=120 for an arc with a copy at each end;
                                                                 rise=2 climbs along the axis (a spiral stair)
            with a.repeat(20, along=[(x, y, z), ...]):           ALONG A PATH from its first point (where the part is
                                                                 modelled) to its last, turned to follow it;
                                                                 spacing=0.4 instead of a count: one every 0.4 studs
            with a.repeat(at=[(x, y, z), ...]):                  AT GIVEN PLACES: the first is where the part is
                                                                 modelled (screws at uneven spots, four feet)
        `count` includes the part itself. step, centre and the path's points are read in the a.frame that is open
        WHERE THE BLOCK IS OPENED (a frame opened inside the block moves the part, not the row). Blocks nest (a row
        inside a ring: every pair) and combine with a.mirror. vary={"size": 0.1, "turn": 12, "shift": 0.02} gives
        every copy a small difference of its own about its own centre (the same on every build, and the same on a
        part's detailed and game versions): a row of teeth that is not a stamp. The copies are the part's COPIES,
        as a mirror's are: a.cut, a.zone, a.seat and the gates treat them with it. NOT with it: a.fuse joins the
        copies of what it absorbs into the ONE target, a.texel's density reaches the part and not its copies, and
        a.displace reads its picture where each copy stands."""
        if at is not None and not isinstance(at, (str, bytes)):
            try:
                at = [tuple(q) for q in at]   # (read ONCE: a generator is used up by the first look)
            except TypeError:
                pass
        kind, places = rbx_repeat.resolve(count, step, around, along, centre, angle, rise, spacing, follow, smooth,
                                          at)
        rbx_repeat.varied(1, vary, "check")   # (a bad vary= is said here, not at the first part)
        made = len(places)
        for block in self._repeats:
            made *= len(block["places"])
        if made > rbx_repeat.MAX_COPIES:
            raise ValueError(f"repeat: {len(places)} here inside the open blocks "
                             f"({' x '.join(str(len(b['places'])) for b in self._repeats)}) is {made} of every part "
                             f"- at most {rbx_repeat.MAX_COPIES}")
        f0 = self._frames[-1].copy()   # (the block's own frame: its placements, said in the model's frame)
        back = f0.inverted()
        self._repeats.append({"kind": kind, "places": [f0 @ Matrix(m.tolist()) @ back for m in places],
                              "vary": vary})
        n0 = len(self.parts)
        try:
            yield
            if kind == "places":
                self._first_place(f0 @ Vector(at[0]), at[0], n0)
        finally:
            self._repeats.pop()

    def _first_place(self, place, said, n0):
        """a.repeat(at=): its FIRST place is where the part was modelled - the others are reached from it. A
        first place that is nowhere near any part made in the block would put every copy somewhere unmeant, and
        nothing would say so: refused."""
        import numpy as np  # noqa: PLC0415

        copies = {c.name for cs in self._copies.values() for c in cs}
        made = [o.name for o, _g in self.parts[n0:] if o.name not in copies and o.type == "MESH"]
        where = []
        for name in made:
            pts = self._part_points(name, "repeat")[1]
            lo, hi = pts.min(axis=0), pts.max(axis=0)
            away = float(np.linalg.norm(np.maximum(np.maximum(lo - np.array(place), np.array(place) - hi), 0.0)))
            if away <= max(0.25 * float((hi - lo).max()), 0.02):
                return
            where.append(f"{name} is round ({', '.join(f'{c:.3g}' for c in (lo + hi) / 2)})")
        if where:
            raise ValueError(f"repeat: at= - its first place ({', '.join(f'{float(c):.3g}' for c in said)}) is not "
                             f"where the part was modelled ({'; '.join(where[:3])}): the first place is the part's "
                             "own, the others are reached from it")

    @contextlib.contextmanager
    def scatter(self, onto, count=None, pitch=None, where=None, facing=None, spin=True, vary=None, sink=0.0,
                margin=0.0, seed=None):
        """Everything created inside is SCATTERED over the surface of `onto` (rbx_strew; Geometry Nodes' points on
        faces + instances): scales, shingles, a field of rivets, barnacles, studs, stones - model ONE.
            with a.scatter("Roof", pitch=0.25, facing=(0, -1, 0), sink=0.005):     # shingles, fronts down the slope
                a.box("Shingle", (0.22, 0.02, 0.3), (0, 0.01, 0), "slate")
            with a.scatter("Hull", count=40, where=lambda c, n: c[1] < 0.5, vary={"size": 0.3}):
                a.sphere("Barnacle", 0.05, (0, 0, 0), "shell")
        Model the piece AT THE ORIGIN of the frame the block is opened in, standing on y = 0, +Y its up: each
        copy stands on the surface with its up along the surface's own direction there. onto: a part name or
        several, made before - with their copies; but inside an open a.mirror / a.repeat only the parts
        themselves (the open block carries the pieces to the copies, as it carries everything else).
        count: so many; pitch: none closer than this (studs), as many as fit (with count: the least distance - then
        fewer than count may fit, and the summary says so). The points are spread by AREA and keep their distance
        (no clumps, no rows; the two sides of a thin part do not crowd each other), the same on every build.
        where(center, normal) -> bool picks the faces, as a.zone's (the model's frame); margin: studs kept from
        the picked faces' border (pieces then do not hang over a roof's edge). spin=True turns each about its up
        at random (spin=False: the smallest turn from upright, which swirls where the surface faces straight
        down); facing=(x, y, z) instead lays every piece's +Z along that direction on the surface (a nap:
        shingles down a roof; where the surface squarely faces that way the direction is its own choice).
        sink: studs each piece is pushed INTO the surface (a flat foot on a curve touches all round). vary= as
        a.repeat's, but about the piece's FOOT and shifting only along the surface: a bigger piece stays standing
        on it. The pieces are the part's copies: a.cut takes them, and a.zone, a.taper / twist / bend read the
        piece AS IT WAS MODELLED (its own y up, at the origin), every piece alike. Two scatter blocks on one
        surface do not know of each other. Each piece is real triangles: 512 at most, and for a field that only
        needs to READ as relief a.stamp / a.scatter_relief stay the tools."""
        names = [onto] if isinstance(onto, str) else list(onto)
        by_name = {o.name: o for o, _g in self.parts}
        to_rbx = BL_FROM_RBX.inverted()
        nested = bool(self._repeats or self._mirrors)   # (an open block copies the pieces: sample the part alone)
        verts, faces = [], []
        for n_ in names:
            if n_ not in by_name:
                raise ValueError(f'scatter: no part "{n_}" to scatter on (make it first)')
            for o in [by_name[n_], *([] if nested else self._copies.get(n_, []))]:
                m = to_rbx @ o.matrix_world
                base = len(verts)
                verts += [tuple(m @ v.co) for v in o.data.vertices]
                faces += [[base + i for i in p.vertices] for p in o.data.polygons]
        key = f"{self.name}/{'+'.join(names)}/{len(self._scatter_facts)}" if seed is None else str(seed)
        try:
            sink = float(sink)
        except (TypeError, ValueError):
            sink = float("nan")
        if not (math.isfinite(sink) and sink >= 0.0):
            raise ValueError(f"scatter: sink={sink!r} - studs INTO the surface, 0 or more (a piece that should "
                             "stand off it: model it above y = 0)")
        pts, nrm, used = rbx_strew.sample(rbx_strew.triangles(verts, faces), count, pitch, where, key, margin)
        places = rbx_strew.placements(pts - nrm * sink, nrm, facing, spin, key)
        rbx_repeat.varied(1, vary, "check")
        made = len(places)
        for block in self._repeats:
            made *= len(block["places"])
        if made > rbx_repeat.MAX_COPIES:
            raise ValueError(f"scatter: {len(places)} here inside the open blocks is {made} of every part - at most "
                             f"{rbx_repeat.MAX_COPIES}")
        self._scatter_facts.append({"onto": names, "pieces": len(places), "pitch": round(float(used), 4),
                                    **({"asked": int(count)} if count is not None and len(places) < int(count)
                                       else {})})
        f0 = self._frames[-1].copy()   # (the piece is modelled at THIS frame's origin: taken out of its place)
        back = f0.inverted()
        self._repeats.append({"kind": f"scatter on {' + '.join(names)}",
                              "places": [Matrix(m.tolist()) @ back for m in places], "vary": vary,
                              "moves_first": True, "frame": f0})
        try:
            yield
        finally:
            self._repeats.pop()

    def _part_points(self, part, what):
        """a part's vertices in the model's frame (studs) -> (the part, points (N, 3) float64). A scattered piece
        is read where it was MODELLED (its own y up, at the origin), not where it stands. Floaters count."""
        import numpy as np  # noqa: PLC0415

        obj = next((o for o, _g in self.parts + self._floater_parts if o.name == part), None)
        if obj is None:
            raise ValueError(f'{what}: no part "{part}" (make the part first)')
        owner = next((n for n, cs in self._copies.items() if any(c is obj for c in cs)), None)
        if owner is not None:
            raise ValueError(f'{what}: "{part}" is a copy of "{owner}" - name the part: its copies follow it')
        to_part = BL_FROM_RBX.inverted() @ obj.matrix_world
        if obj.name in self._placed:
            to_part = self._copy_place[obj.name].inverted() @ to_part
        m = np.array(to_part, np.float64)
        co = np.empty(len(obj.data.vertices) * 3, np.float32)
        obj.data.vertices.foreach_get("co", co)
        return obj, co.reshape(-1, 3).astype(np.float64) @ m[:3, :3].T + m[:3, 3]

    def _deform(self, obj, move, planes=(), own=False):
        """the part moved as a whole: `move(points) -> points`, the points where the PART has them (the model's
        frame). Moved with it, the same way: its detailed version on the high-and-low route and every copy of both
        (a.mirror, a.repeat: a mirrored horn curls the mirrored way). planes: [(point, normal)] every mesh is
        sliced along first, so there are vertices to move. own=True (a.conform): every copy is moved WHERE IT
        STANDS instead - move(points, object) and planes(points) are then asked per mesh, in the model's frame.
        Everything is tried on every mesh BEFORE anything is sliced: a refusal leaves the model as it was. A CAD
        part's own normals (the solid's) are turned with its surface: by the inverse transpose of the deform at
        each vertex. -> how many meshes moved"""
        import numpy as np  # noqa: PLC0415

        todo = [obj, *self._copies.get(obj.name, [])]
        high = next((o for o, _g in self._high_parts if o.name == f"{obj.name}~high"), None)
        if high is not None:
            todo += [high, *self._copies.get(high.name, [])]
        to_rbx = BL_FROM_RBX.inverted()

        def frame_of(o):
            place = self._copy_place.get(o.name) if (o is not obj and o is not high) or o.name in self._placed \
                else None
            if place is None and o is not obj and o is not high:
                return None
            world = to_rbx @ o.matrix_world
            return world if (own or place is None) else place.inverted() @ world

        def points_of(o, to_part):
            m = np.array(to_part, np.float64)
            co = np.empty(len(o.data.vertices) * 3, np.float32)
            o.data.vertices.foreach_get("co", co)
            return co.reshape(-1, 3).astype(np.float64) @ m[:3, :3].T + m[:3, 3]

        def go(pts, o):
            return move(pts, o) if own else move(pts)

        todo = [(o, frame_of(o)) for o in todo]
        todo = [(o, f) for o, f in todo if f is not None]
        for o, to_part in todo:   # (what is not allowed is said here, with nothing cut yet)
            go(points_of(o, to_part), o)
        for o, to_part in todo:
            back = to_part.inverted()
            mesh = o.data
            cut = planes(points_of(o, to_part)) if callable(planes) else planes
            if cut:
                normal_to = to_part.to_3x3().transposed()   # (a plane's normal goes the other way round: transposed)
                bm = bmesh.new()
                bm.from_mesh(mesh)
                for co, no in cut:
                    bmesh.ops.bisect_plane(bm, geom=bm.verts[:] + bm.edges[:] + bm.faces[:],
                                           plane_co=back @ Vector([float(c) for c in co]),
                                           plane_no=(normal_to @ Vector([float(c) for c in no])).normalized())
                bm = _drop_micro_faces(bm)   # (a plane through a vertex leaves slivers: collapsed, as in a.zone)
                bm.to_mesh(mesh)
                bm.free()
            m, mb = np.array(to_part, np.float64), np.array(back, np.float64)
            pts = points_of(o, to_part)
            new = go(pts, o)
            normals = None
            if o.get("kit_brep_normals") and len(mesh.loops):
                eps = 1e-4   # (studs: the deform's slope at each vertex, measured a hair to each side)
                jac = np.stack([(go(pts + eps * np.eye(3)[i], o) - new) / eps for i in range(3)], axis=2)
                ln = np.empty(len(mesh.loops) * 3, np.float32)
                mesh.corner_normals.foreach_get("vector", ln)
                vi = np.empty(len(mesh.loops), np.int32)
                mesh.loops.foreach_get("vertex_index", vi)
                a_ = m[:3, :3]
                n_part = ln.reshape(-1, 3).astype(np.float64) @ np.linalg.inv(a_)          # (own -> the part's frame)
                try:
                    n_new = np.einsum("nij,nj->ni", np.linalg.inv(jac[vi]).transpose(0, 2, 1), n_part)
                except np.linalg.LinAlgError:
                    n_new = n_part
                normals = n_new @ a_                                                       # (and back)
                normals /= np.maximum(np.linalg.norm(normals, axis=1), 1e-12)[:, None]
            mesh.vertices.foreach_set("co", (new @ mb[:3, :3].T + mb[:3, 3]).astype(np.float32).ravel())
            if normals is not None:
                mesh.normals_split_custom_set(normals.tolist())
            mesh.update()
        return len(todo)

    def _deformed(self, part, said, **facts):
        self.design.setdefault("deforms", []).append({"part": part, "said": said, **facts})

    def bend(self, part, along, toward, angle, start=0.0, stop=1.0, cuts=None):
        """BEND a part built straight (rbx_deform; Blender's Simple Deform): a horn, a hook, a fang, a scroll.
            a.bend("Horn", along="Y", toward="X", angle=70)
        along: the part's LENGTH - "X" / "Y" / "Z" (or "-Y", or a direction) in the model's frame (a scattered
        piece: as it was modelled); the bend runs from its low end on that axis to its high end, or between start
        and stop (shares 0..1 of its length). toward: the way it curls (across the length). The line through the
        middle of the part's box keeps its length; what lies before the bend does not move, what lies past it
        goes on straight, turned by the whole angle. The part is sliced first so the curve has vertices: at the
        stretch's own ends and every 10 degrees between (cuts= says how many). Its copies (a.mirror, a.repeat,
        a.scatter) and its detailed version bend with it, each as the part does. Refused, with nothing cut: a
        bend tighter than the part is thick toward its inside, more than a full turn. A long tail past a bend of
        over 180 degrees can still run into the part's own stem: look. Said in the facts: deforms."""
        obj, pts = self._part_points(part, "bend")
        within = rbx_deform.span(pts, along, start, stop)
        planes = rbx_deform.edges(pts, along, start, stop) + rbx_deform.cuts(
            pts, along, rbx_deform.needed(angle) if cuts is None else cuts, start, stop)
        self._deform(obj, lambda p: rbx_deform.bend(p, along, toward, angle, within=within), planes)
        self._deformed(part, f"bend {float(angle):g}", kind="bend", angle=float(angle), slices=len(planes))
        return obj

    def twist(self, part, along, angle, start=0.0, stop=1.0, cuts=None):
        """TWIST a part about its own length: a drill, a rope strand, a spiral horn, a twisted bar.
            a.twist("Bar", along="Y", angle=180)
        Every section is turned about the line through the middle of the part's box, from nothing at the low end
        (or start) to `angle` degrees at the high end (or stop), right-handed about `along`. Sliced first: at the
        stretch's own ends and every 10 degrees between (cuts=). Copies and the detailed version twist with it."""
        obj, pts = self._part_points(part, "twist")
        within = rbx_deform.span(pts, along, start, stop)
        planes = rbx_deform.edges(pts, along, start, stop) + rbx_deform.cuts(
            pts, along, rbx_deform.needed(angle) if cuts is None else cuts, start, stop)
        self._deform(obj, lambda p: rbx_deform.twist(p, along, angle, within=within), planes)
        self._deformed(part, f"twist {float(angle):g}", kind="twist", angle=float(angle), slices=len(planes))
        return obj

    def taper(self, part, along, end=None, profile=None, keep=None, start=0.0, stop=1.0, cuts=None):
        """TAPER a part along its length: a horn to its point, a blade to its tip, a leg to its ankle.
            a.taper("Horn", along="Y", end=0.15)                          # its far end 15% of its section
            a.taper("Vase", along="Y", profile=[(0, 0.6), (0.4, 1.3), (1, 0.5)])   # a belly, by shares of the length
        Every section is scaled about the line through the middle of the part's box: from 1 at the low end (or
        start) to `end` at the high end (or stop), or by the profile's (share of the length, scale) points with
        straight runs between them. The part is sliced at the stretch's own ends and at each of the profile's
        points (cuts= adds even slices instead). keep: a direction across the length that is NOT scaled (a blade
        narrows and keeps its thickness: keep="X")."""
        obj, pts = self._part_points(part, "taper")
        within = rbx_deform.span(pts, along, start, stop)
        planes = rbx_deform.edges(pts, along, start, stop)
        if cuts is not None:
            planes += rbx_deform.cuts(pts, along, cuts, start, stop)
        elif profile is not None:
            planes += rbx_deform.profile_cuts(pts, along, profile, start, stop)
        self._deform(obj, lambda p: rbx_deform.taper(p, along, end, profile=profile, keep=keep, within=within),
                     planes)
        self._deformed(part, "taper by profile" if profile is not None else f"taper {float(end):g}", kind="taper",
                       slices=len(planes), **({"end": float(end)} if profile is None else
                                              {"profile": [[float(a_), float(b_)] for a_, b_ in profile]}))
        return obj

    def conform(self, part, onto, toward, gap=0.0, pitch=None):
        """LAY a part ONTO another's surface (rbx_deform.conform; Blender's Shrinkwrap, projected): a strap that
        hugs a body, a plate that follows a hull, a patch on a curved panel (a floater too).
            a.conform("Strap", "Body", toward="-Y", gap=0.005)
        Build the part flat, off the surface, on the side it comes from. Every vertex moves along `toward` (the
        model's frame) until the part's side that faces `toward` lies on `onto` (a part name or several, their
        copies too), `gap` studs off it along `toward`; the part keeps its own thickness. A part already sunk in
        the surface is brought back out onto it. It is sliced first, both ways across `toward`, into pieces at
        most `pitch` studs wide (a sixteenth of its width by default): a flat plate needs vertices to follow a
        curve. Where the part reaches past the surface's edge it carries on level (the share of its vertices is
        said in the facts: deforms.past). Its copies (a.mirror, a.repeat) are each laid WHERE THEY STAND, onto
        what is under them; its detailed version lies exactly as the part does."""
        import numpy as np  # noqa: PLC0415
        from mathutils.bvhtree import BVHTree  # noqa: PLC0415

        if part in self._placed:
            raise ValueError(f'conform: "{part}" is scattered - its pieces stand on their surface already')
        obj, pts = self._part_points(part, "conform")
        d = rbx_deform.direction(toward, "toward")
        names = [onto] if isinstance(onto, str) else list(onto)
        by_name = {o.name: o for o, _g in self.parts}
        to_rbx = BL_FROM_RBX.inverted()
        mine = {part, *(c.name for c in self._copies.get(part, []))}
        verts, polys = [], []
        for n_ in names:
            if n_ in mine:
                raise ValueError(f'conform: "{part}" cannot lie on itself or on a copy of itself')
            if n_ not in by_name:
                raise ValueError(f'conform: no part "{n_}" to lie on (make it first)')
            for o in [by_name[n_], *self._copies.get(n_, [])]:
                m = to_rbx @ o.matrix_world
                base = len(verts)
                verts += [m @ v.co for v in o.data.vertices]
                polys += [[base + i for i in p.vertices] for p in o.data.polygons]
        tree = BVHTree.FromPolygons(verts, polys)
        way, back_way = Vector(d.tolist()), Vector((-d).tolist())
        sides = {}   # a mesh's base name -> where its leading and trailing sides are along `toward` (the game
        # version's: its detailed version is laid from the same two numbers, so the two stay one shape)

        def reach(p, key):   # each point's ray, started behind the whole mesh
            trail = sides[key][1]
            out = np.full(len(p), np.nan)
            for i, q in enumerate(p):
                behind = max(float(q @ d) - trail, 0.0) + 1e-4
                start = Vector((q - d * behind).tolist())
                hit = tree.ray_cast(start, way)
                if hit[0] is None:
                    continue
                if hit[1].dot(way) > 0.0:   # (it met the surface from INSIDE: the part is sunk in it - the skin it
                    # must lie on is behind the ray's start)
                    hit = tree.ray_cast(start, back_way)
                    if hit[0] is not None:
                        out[i] = -hit[3] - behind
                    continue
                out[i] = hit[3] - behind
            return out

        def move(p, o):
            key = o.name.replace("~high", "")
            if key not in sides:
                s_ = p @ d
                sides[key] = (float(s_.max()), float(s_.min()))
            return rbx_deform.conform(p, toward, reach(p, key), gap, lead=sides[key][0])[0]

        across = pts - np.outer(pts @ d, d)
        if pitch is None:
            pitch = max(float((across.max(axis=0) - across.min(axis=0)).max()) / 16.0, 1e-3)
        self._deform(obj, move, lambda p: rbx_deform.grid(p, toward, pitch), own=True)
        _obj, laid = self._part_points(part, "conform")
        past = float(np.isnan(reach(laid, part)).mean())   # (of the part as it lies now, sliced)
        self._deformed(part, f"onto {' + '.join(names)}", kind="conform", onto=names, gap=float(gap),
                       pitch=round(float(pitch), 4), past=round(past, 3), verts=len(laid))
        return obj

    def _poly(self, part, what, work, said, **facts):
        """one box-modelling step on a part and on every copy of it (rbx_poly): work(bmesh, to_part) -> a number
        said in the facts. Tried on a copy of every mesh first: a refusal leaves the model as it was. A CAD part
        is refused (its shape is its code's: its measured volume and its own normals would no longer be true).
        Every result must be a closed solid with no two faces lying on each other."""
        obj, _pts = self._part_points(part, what)
        todo = [obj, *self._copies.get(part, [])]
        if (obj.get("kit_brep_normals") or any(o.name == f"{part}~high" for o, _g in self._high_parts)
                or any(c.get("part") == part for c in self.design.get("cad") or [])):
            raise ValueError(f'{what}: "{part}" is a CAD part - change its shape in its own code (a.cad)')
        to_rbx = BL_FROM_RBX.inverted()
        done = []
        try:
            for o in todo:
                place = self._copy_place.get(o.name) if (o is not obj or part in self._placed) else None
                if place is None and o is not obj:
                    continue
                world = to_rbx @ o.matrix_world
                to_part = world if place is None else place.inverted() @ world
                bm = bmesh.new()
                done.append((o, bm))
                bm.from_mesh(o.data)
                bm.normal_update()
                if rbx_poly.faults(bm)[0]:
                    raise ValueError(f'{what}: "{o.name}" is not a closed solid to begin with')
                lying, through = rbx_poly.doubled(bm), rbx_poly.crossing(bm)
                n = work(bm, to_part)
                if o is obj:
                    count, patches = n if isinstance(n, tuple) else (n, 1)
                open_, flat_ = rbx_poly.faults(bm)
                if open_ or flat_:
                    raise ValueError(f'{what}: "{o.name}" would not stay a closed solid ({open_} open edge(s), '
                                     f"{flat_} face(s) of no area) - a smaller amount, or pick whole sides")
                if rbx_poly.doubled(bm) > lying or rbx_poly.crossing(bm) > through:
                    why = ("smoothing pulled one face through or onto another: hold more edges (crisp=), cut the "
                           "faces smaller (a.loop), or other levels" if what == "smooth" else
                           "the faces were moved through or onto a wall of the part: a smaller amount, or pick "
                           "faces that do not touch a wall running the way they move")
                    raise ValueError(f'{what}: "{o.name}" would fold through itself or get faces lying on each '
                                     f"other - {why}")
        except Exception:
            for _o, bm in done:
                bm.free()
            raise
        for o, bm in done:
            bm.to_mesh(o.data)
            bm.free()
            o.data.update()
        # (a rule that picked faces in more than one patch is said: a direction alone also takes a pocket's walls)
        self.design.setdefault("modelled", []).append({
            "part": part, "said": said + (f" ({patches} places)" if patches > 1 else ""), "faces": int(count),
            **({"places": int(patches)} if patches > 1 else {}), **facts})
        return obj

    def repair(self, part, cap=True, weld=1e-5):
        """CLOSE a part that is not a closed solid (rbx_repair; a modeller's Merge by Distance and Fill): an
        imported or hand-listed mesh (a.mesh, a.import_mesh), a shell a cut left open.
            a.repair("Bin")
        A SEAM never welded (two edges on each other, their points a rounding error apart: within `weld` studs)
        is welded; with cap=True a flat HOLE (a missing cap: a tube's end, a face a cut took with it) gets its
        face. NOT closed, and refused with the part as it was: an open rim that is not flat (build its missing
        faces), a slit (the two sides do not have the same points), the border of a surface with no thickness
        (a.two_sided gives it its back, or model it as a solid). The part's copies are repaired as the part is. Said in the facts: repaired."""
        obj, _pts = self._part_points(part, "repair")
        if obj.get("kit_brep_normals") or any(c.get("part") == part for c in self.design.get("cad") or []):
            raise ValueError(f'repair: "{part}" is a CAD part - an opening on it is for its own code to close (a.cad)')
        if not 0 < float(weld) <= 1e-3:
            raise ValueError(f"repair: weld={weld!r} - a rounding error's size in studs (up to 0.001): never a "
                             "modelling distance, which would pull real points together")
        done, row = [], None
        try:
            for o in [obj, *self._copies.get(part, [])]:
                bm = bmesh.new()
                done.append((o, bm))
                bm.from_mesh(o.data)
                was = _mesh_faults(bm)[0]
                keep_, named_ = self._way_keeper(o)
                # the flat openings before anything (their areas against the part's surface: a large one capped
                # may be a REAL opening - a bowl, a cup, a lampshade: the rim alone cannot tell, card b7qe)
                pre_ = rbx_repair.read(*_bm_arrays(bm), weld=float(weld)) if (cap and was) else {"loops": []}
                surf_ = sum(f.calc_area() for f in bm.faces) or 1.0
                bm, welded, capped, found = _repair_bm(bm, float(weld), bool(cap), keep_)
                done[-1] = (o, bm)
                left_ = [d for d in found["loops"]] if _mesh_faults(bm)[0] else []
                at_ = _bm_arrays(bm)[0] if left_ else None
                if left_ and named_ and keep_ is not None and all(d["kind"] == "hole" for d in left_) and len(
                        keep_([[tuple(float(c) for c in at_[i]) for i in d["verts"].tolist()]
                               for d in left_])) == len(left_):
                    # all that is still open is what the script NAMED open: left as it is, and said
                    if o is obj:
                        self._kept_open[part] = sorted(set(named_))
                        row = {"part": part, "open_edges": int(was), "welded": int(welded), "capped": int(capped),
                               "kept": sorted(set(named_))}
                    continue
                if _mesh_faults(bm)[0]:
                    raise ValueError(f'repair: "{o.name}" cannot be closed by a repair - {rbx_repair.said(found)}: '
                                     "an open rim that is not flat is either a torn solid (build its missing "
                                     "faces) or the edge of a surface with no thickness - a half-pipe, a cloth, "
                                     "a shell (give it thickness: a.two_sided, or model it as a solid); a slit "
                                     "needs the same points on both its sides"
                                     + ("" if cap else " (cap=False: flat holes were left)"))
                if o is obj:
                    row = {"part": part, "open_edges": int(was), "welded": int(welded), "capped": int(capped)}
                    big_ = [d for d in pre_["loops"] if d["kind"] == "hole" and d["area"] > LARGE_OPENING * surf_]
                    if capped and big_:
                        row["large_capped"] = [{"size_studs": d["size"], "share": round(d["area"] / surf_, 3)}
                                               for d in big_]
        except Exception:
            for _o, bm in done:
                bm.free()
            raise
        for o, bm in done:
            bm.to_mesh(o.data)
            bm.free()
            o.data.update()
        if row["open_edges"]:
            did = ([f"{row['welded']} seam point{'s' if row['welded'] != 1 else ''} welded"] if row["welded"] else []) \
                + ([f"{row['capped']} hole{'s' if row['capped'] != 1 else ''} capped"] if row["capped"] else [])
            if row.get("kept"):
                did.append("left open as named: " + ", ".join(row["kept"]))
            row["said"] = ", ".join(did)
            self.design.setdefault("repaired", []).append(row)
        return obj

    def _way_keeper(self, o):
        """for a part's object: (a function of its open loops - each its points in order, the part's own frame -
        that says which of them a named opening's way keeps open, the list it adds those openings' names to) -
        (None, []) when the script named no opening"""
        if not self._ways:
            return None, []
        to_part = o.matrix_world.inverted() @ BL_FROM_RBX
        ways = [(n_, tuple(to_part @ Vector(w_["from"])), tuple(to_part @ Vector(w_["to"])))
                for n_, w_ in sorted(self._ways.items())]
        named = []

        def keep(rings):
            """the open loops (each its points in order) a named way keeps open -> {index: [names]}"""
            got = rbx_through.kept(rings, ways)
            for names_ in got.values():
                named.extend(n_ for n_ in names_ if n_ not in named)
            return got

        return keep, named

    def two_sided(self, *parts, thickness=0.01):
        """A SURFACE WITH NO THICKNESS, seen from both sides (a leaf, a hair card, a cloth's hem, a banner, a
        grille's sheet, torn paper): the part's back is made as real faces - the same faces turned over, a hair
        behind the front (thickness=, studs: 0.01 is 3 mm on a 280 mm stud), joined to it by a rim along its border.
            a.mesh("Leaf", verts, faces, "leaf")       # one sheet of faces
            a.two_sided("Leaf")
        It is then a thin closed solid: it passes the closed-solid gates as it is, each side is lit from its own
        side in any engine, and the two sides get their own places on the map (the underside of a leaf is
        another colour). Twice the triangles of the sheet, and its rim's. The part's copies get their backs too. Refused,
        with nothing changed: a part that has no border (a solid already), a CAD part. Do it AFTER the sheet's
        own shaping (a.bend / a.taper move both sides alike; a.inset / a.push / a.smooth are for solids). Said
        in the facts: two_sided."""
        if not parts:
            raise ValueError('two_sided: name the part(s): a.two_sided("Leaf")')
        if not 1e-4 <= float(thickness) <= 0.2:
            raise ValueError(f"two_sided: thickness={thickness!r} - studs between the two sides, 0.0001 .. 0.2 "
                             "(a thicker part is a solid: model it as one)")
        parts = tuple(dict.fromkeys(parts))   # (a name said twice is one part)
        done = []
        try:
            for part in parts:
                obj, _pts = self._part_points(part, "two_sided")
                if obj.get("kit_brep_normals") or any(c.get("part") == part for c in self.design.get("cad") or []):
                    raise ValueError(f'two_sided: "{part}" is a CAD part - a solid from its own code, not a sheet')
                for o in [obj, *self._copies.get(part, [])]:
                    bm = bmesh.new()
                    done.append((o, bm, part))
                    bm.from_mesh(o.data)
                    if not _two_sided_bm(bm, thickness):
                        raise ValueError(f'two_sided: "{o.name}" has no border - it is a solid already (a sheet of '
                                         "faces with no thickness is what gets a back)")
                    left = _mesh_faults(bm)
                    if left[0]:
                        raise ValueError(f'two_sided: "{o.name}" would still have {left[0]} open edge(s) - an edge '
                                         "three faces share, or a point two borders meet in: clean the sheet first")
                    # closed is not enough: a sheet with ONE side (a twisted band) comes out wound against itself,
                    # and a back pushed further than the sheet bends comes out THROUGH itself
                    wound = rbx_repair.faults(rbx_repair.edge_table(*_bm_arrays(bm)[1:]))["flipped"]
                    if wound or bm.calc_volume(signed=True) <= 0:
                        raise ValueError(f'two_sided: "{o.name}" has no two sides to tell apart (a band with a '
                                         "half turn in it, or faces wound against each other): make the sheet "
                                         "one surface with a front")
                    if rbx_poly.crossing(bm):
                        raise ValueError(f'two_sided: "{o.name}" - its back would pass through itself: the sheet '
                                         f"bends tighter than thickness={thickness:g} studs; a smaller thickness=, "
                                         "or a gentler fold")
        except Exception:
            for _o, bm, _p in done:
                bm.free()
            raise
        for o, bm, _p in done:
            bm.to_mesh(o.data)
            bm.free()
            o.data.update()
        for part in parts:
            self.design.setdefault("two_sided", []).append(part)
        return [o for o, _bm, p in done if o.name == p]

    def card(self, name, along, width, mat, taper=0.3, facing=None, twist=0.0, cup=0.0, segments=None, across=2,
             picture=None, level=0.5, pos=(0, 0, 0), rot=(0, 0, 0), group="main"):
        """A HAIR CARD BENT ALONG A FLOW (rbx_card; the owner's method lists: hair cards): a narrow strip laid
        along the hair's flow from root to tip, carrying a picture of many strands in its alpha - one card reads as
        a lock of a hundred hairs.
            a.card("Fringe", [(0, 2.0, -0.4), (0.1, 1.9, -0.7), (0.15, 1.5, -0.8)], 0.35, "hair",
                   picture="refs/strands.png", taper=0.4, twist=20)
        along: the flow, root first ((x, y, z) studs, 2 points at least; a smooth line runs through them). width:
        across at the root; taper: the tip's width as a share of it (0 = a point); facing: the way its face looks at
        the root (default the front, -Z); twist: degrees it turns about the flow from root to tip; cup: its middle
        bowed toward its face (a share of its width); segments / across: rows along it, columns across.
        picture: the strand picture (its alpha, or where it is DARK) - read IN THE CARD'S OWN COORDINATES, its top
        at the root and its bottom at the tip, so it bends with the card (a.cutout lays a picture flat in one plane:
        on a bent card it smeared). The card is made two-sided (a.two_sided: its back real faces). Without a
        picture it is a plain strip (give it a.cutout / a.fade yourself). Said in the facts: cards."""
        import numpy as np  # noqa: PLC0415
        import rbx_card  # noqa: PLC0415

        verts, card_, faces, length = rbx_card.ribbon(along, width, taper, facing, twist, cup, segments, across)
        if picture is not None:
            path_ = picture if os.path.isabs(str(picture)) else os.path.join(REPO, str(picture))
            if not os.path.isfile(path_):
                raise ValueError(f"card: no picture at {picture}")
        bm = bmesh.new()
        lay = bm.verts.layers.float_vector.new("kit_card")
        made = []
        for v_, c_ in zip(verts, rbx_card.card_points(card_)):
            bv = bm.verts.new(tuple(float(x) for x in v_))
            bv[lay] = tuple(float(x) for x in c_)
            made.append(bv)
        for f_ in faces:
            bm.faces.new([made[k_] for k_ in f_])
        if float(taper) == 0.0:   # (a point: the tip row's corners welded, its faces triangles)
            tip_ = [made[len(made) - 1 - j] for j in range(int(across) + 1)]
            bmesh.ops.pointmerge(bm, verts=tip_, merge_co=tip_[len(tip_) // 2].co.copy())
        part = self._emit(name, bm, mat, group, pos, rot)
        self._cards.add(str(name))
        self.design.setdefault("cards", []).append({"name": str(name), "length": round(length, 4),
                                                     "width": float(width), "rows": len(card_) // (int(across) + 1) - 1,
                                                     "picture": None if picture is None else str(picture)})
        self.two_sided(str(name))
        if picture is not None:
            self.cutout(str(name), picture=picture, level=level)
        return part

    def lock(self, name, length, width, mat, droop=0.4, curl=0.0, segments=4, pos=(0, 0, 0), rot=(0, 0, 0),
             group="main"):
        """A LOCK OF HAIR (or a tuft of fur, a blade of grass, a feather's barb): a tapered strand standing on
        y = 0 at the origin, bending over toward +Z as it rises - a closed solid of three sides, so it needs no
        alpha and no back. HAIR AND FUR ARE LOCKS SCATTERED ALONG A FLOW (a.scatter is the groom: where they
        root, how dense, which way they lie, how they differ):
            with a.scatter("Scalp", count=140, facing=(0, -0.2, -1), vary={"size": 0.35, "turn": 12}):
                a.lock("Lock", 1.1, 0.14, "hair", droop=0.6)             # long hair, swept back
            with a.scatter("Pelt", pitch=0.06, facing=(0, 0, -1), vary={"size": 0.4}):
                a.lock("Tuft", 0.12, 0.05, "fur", droop=0.3, segments=2)  # fur: short, dense, a nap
        length, width: studs (the width at its root; it tapers to a point). droop: how far it bends over (0 =
        straight up; 1 = it ends level, its tip half its length up; 2 = it hangs, its tip back down at its
        root's height). curl: a sideways wave (studs of swing over its length, as a share of its width).
        segments: rings along it (2 to 8): 6 x segments - 2 triangles a lock (22 at 4 segments - a head of 140
        is 3,080)."""
        if not (isinstance(segments, int) and not isinstance(segments, bool) and 2 <= segments <= 8):
            raise ValueError(f"lock: segments={segments!r} - a whole number from 2 to 8")
        if not (float(length) > 0 and float(width) > 0):
            raise ValueError("lock: length and width are studs, both over 0")
        if not 0.0 <= float(droop) <= 2.0:
            raise ValueError(f"lock: droop={droop!r} - 0 (straight up) to 2 (it hangs)")
        bm = bmesh.new()
        rings = []
        ln, dr, wd, cu = float(length), float(droop), float(width), float(curl)

        def at(t):
            return Vector((wd * cu * math.sin(2 * math.pi * t), ln * (t - 0.5 * dr * t * t), ln * 0.7 * dr * t * t))

        for j in range(segments):
            t = j / segments
            # each ring stands ACROSS the strand's own run there (a ring kept level folds back through the
            # strand once it turns downward: a hanging lock came out inside out - the review)
            run = (at(min(t + 1e-3, 1.0)) - at(max(t - 1e-3, 0.0))).normalized()
            side = Vector((1.0, 0.0, 0.0))
            side = (side - run * side.dot(run)).normalized()
            fore = run.cross(side)
            r = wd / 2 * (1 - t) ** 0.6
            rings.append([bm.verts.new(at(t) + (side * math.cos(a_) + fore * math.sin(a_)) * r)
                          for a_ in (math.radians(90), math.radians(210), math.radians(330))])
        tip = bm.verts.new(at(1.0))
        bm.faces.new(list(reversed(rings[0])))
        for j in range(segments - 1):
            for k in range(3):
                bm.faces.new([rings[j][k], rings[j][(k + 1) % 3], rings[j + 1][(k + 1) % 3], rings[j + 1][k]])
        for k in range(3):
            bm.faces.new([rings[-1][k], rings[-1][(k + 1) % 3], tip])
        bmesh.ops.recalc_face_normals(bm, faces=bm.faces[:])
        return self._emit(name, bm, mat, group, pos, rot)

    def patch(self, name, net, mat, steps=(16, 16), degree=3, thick_mm=20.0, pos=(0, 0, 0), rot=(0, 0, 0),
                group="main"):
        """A SURFACE DRAWN BY CONTROL POINTS (rbx_nurbs; a NURBS patch): a shape that is neither turned nor
        extruded nor lofted - a wing, a saddle, a hull's flare, a leaf's cup. Give a NET - rows of points the
        surface is pulled toward; it passes through the net's four corners and runs smooth between.
            net = [[(-2, 0, -1), (0, 0.6, -1), (2, 0, -1)],
                   [(-2, 0.3, 0), (0, 1.2, 0), (2, 0.3, 0)],
                   [(-2, 0, 1), (0, 0.6, 1), (2, 0, 1)]]
            a.patch("Wing", net, "paint", thick_mm=15)
        net: rows x columns of (x, y, z) studs in the part's own frame, 2 x 2 at least. steps: quads across and
        down (finer = smoother, more triangles: 2 x steps_u x steps_v for each side). degree: 3 is smooth, 1 is
        straight between the points. thick_mm: its wall (it is a closed solid; the wall grows on the side the
        rows-then-columns turn away from - reverse the rows to grow the other way). A net whose first and last
        column (or row) are the same points is a RING - its seam is welded, no wall there; a row gathered into one
        point is a POLE - welded to one point, its wall as thick as the rest (a cone's tip, a dome's top). The build
        STOPS on a net that folds its surface over itself."""
        import numpy as np  # noqa: PLC0415
        import rbx_nurbs  # noqa: PLC0415

        su, sv = (int(s_) for s_ in steps)
        if not (2 <= su <= 96 and 2 <= sv <= 96):
            raise ValueError(f"patch: steps={steps!r} - quads across and down, 2 to 96 each")
        grid = rbx_nurbs.surface(net, su, sv, degree)
        fold_ = max(rbx_nurbs.net_folded(net, degree), rbx_nurbs.folded(grid))   # (on a fine grid, and as built)
        if fold_ > 0:
            raise ValueError(f'patch "{name}": its net folds the surface over itself ({fold_:.0%} '
                             "of it turns against its neighbours) - a net's points keep their order along each "
                             "row and each column")
        span_ = float(np.ptp(grid.reshape(-1, 3), axis=0).max())
        if rbx_nurbs.area(grid) < 1e-6 * span_ * span_:
            raise ValueError(f'patch "{name}": its net draws no surface (its points lie on one line)')
        thick = float(thick_mm) / float(getattr(self, "mm_per_stud", None) or 280.0)
        if not thick > 0:
            raise ValueError("patch: thick_mm over 0 (a surface with no wall is a.mesh + a.two_sided)")
        joins_ = rbx_nurbs.seams(grid)
        back = grid - rbx_nurbs.normals(grid, joins_) * thick
        cross_ = rbx_nurbs.crossed(grid, back)
        if cross_ > 0:   # (the back skin, pushed in further than a bend's radius, has turned inside out there)
            raise ValueError(f'patch "{name}": its wall ({float(thick_mm):g} mm) is thicker than its tightest bend '
                             f"- the back runs through itself over {cross_:.0%} of the surface: a thinner wall, "
                             "or a gentler net")
        if joins_["ring_u"] and joins_["ring_v"]:
            raise ValueError(f'patch "{name}": its net is closed both ways (a torus) - close one way, a.sweep '
                             "along a ring for the other")

        def key_(v_, u_):   # (one place for the points a ring's seam or a pole makes the same - card upjv)
            if joins_["ring_u"] and u_ == su:
                u_ = 0
            if joins_["ring_v"] and v_ == sv:
                v_ = 0
            if (joins_["pole_v0"] and v_ == 0) or (joins_["pole_v1"] and v_ == sv):
                u_ = 0
            if (joins_["pole_u0"] and u_ == 0) or (joins_["pole_u1"] and u_ == su):
                v_ = 0
            return v_, u_

        bm = bmesh.new()
        made_ = {}

        def at_(skin, v_, u_):
            k_ = (skin, *key_(v_, u_))
            if k_ not in made_:
                made_[k_] = bm.verts.new(tuple((grid if skin == 0 else back)[k_[1], k_[2]]))
            return made_[k_]

        def face_(vs_):
            out_ = []
            for x_ in vs_:   # (a pole's two corners are one point: that cell is a triangle)
                if x_ not in out_:
                    out_.append(x_)
            if len(out_) >= 3:
                bm.faces.new(out_)

        for v_ in range(sv):
            for u_ in range(su):
                face_([at_(0, v_, u_), at_(0, v_, u_ + 1), at_(0, v_ + 1, u_ + 1), at_(0, v_ + 1, u_)])
                face_([at_(1, v_, u_), at_(1, v_ + 1, u_), at_(1, v_ + 1, u_ + 1), at_(1, v_, u_ + 1)])
        # the wall's rim: only along the edges still OPEN (a ring's seam and a pole close theirs - there two walls
        # lay on each other, and a pole's rim was faces of no size)
        bot_of = {made_[k_]: made_[(1, *k_[1:])] for k_ in made_ if k_[0] == 0}
        for e_ in [e_ for e_ in bm.edges if len(e_.link_faces) == 1 and e_.verts[0] in bot_of]:
            a_, b_ = e_.verts
            bm.faces.new([a_, bot_of[a_], bot_of[b_], b_])
        if any(not e_.is_manifold for e_ in bm.edges):
            bm.free()
            raise ValueError(f'patch "{name}": its skin did not close (its net joins itself in a way the builder '
                             "does not weld: a ring's seam and a pole at an edge are welded, nothing else)")
        bmesh.ops.recalc_face_normals(bm, faces=bm.faces[:])
        self.design.setdefault("surfaces", []).append({
            "name": str(name), "net": list(np.asarray(net).shape[:2]), "steps": [su, sv], "thick_mm": float(thick_mm),
            **({"joins": sorted(k_ for k_, on_ in joins_.items() if on_)} if any(joins_.values()) else {})})
        return self._emit(name, bm, mat, group, pos, rot)

    def blob(self, name, balls, mat, resolution=0.08, pos=(0, 0, 0), rot=(0, 0, 0), group="main"):
        """SHAPES THAT FLOW TOGETHER (metaballs): balls that melt into one skin where they come near - a cloud, a
        blob of slime, a knuckle of molten wax, a cartoon puff of smoke, the lumps of a boulder before it is cut.
            a.blob("Puff", [(0, 0, 0, 1.0), (0.9, 0.3, 0, 0.7), (-0.8, 0.2, 0.3, 0.6)], "smoke")
        balls: [(x, y, z, radius)] studs in the part's own frame. resolution: the size of the skin's cells in
        studs (smaller = smoother, more triangles: it grows fast). The result is one closed mesh; a ball too
        small for the resolution, or balls that leave no skin at all, stop the build."""
        import numpy as np  # noqa: PLC0415

        balls = [tuple(float(c) for c in b_) for b_ in balls]
        if not balls or any(len(b_) != 4 or b_[3] <= 0 for b_ in balls):
            raise ValueError("blob: balls=[(x, y, z, radius)] - one at least, every radius over 0")
        if not 0.01 <= float(resolution) <= 2.0:
            raise ValueError(f"blob: resolution={resolution!r} - the skin's cell in studs, 0.01 to 2")
        small = [b_ for b_ in balls if b_[3] < 1.5 * float(resolution)]
        if small:
            raise ValueError(f"blob: a ball of radius {small[0][3]:g} is under one and a half cells of the skin "
                             f"(resolution={resolution:g}): it would not show - a finer resolution, or a larger ball")
        # (metaballs of one BASE name - the name before its first dot - fuse into one skin: the part's name loses its
        #  dots, and a metaball already in the scene under that base is refused, not melted in - card upjv)
        tag_ = f"KitBlob{len(self.design.get('blobs') or [])}x{str(name).replace('.', '_')}"
        kin_ = [o_.name for o_ in bpy.data.objects if o_.type == "META" and o_.name.split(".")[0] == tag_]
        if kin_:
            raise ValueError(f'blob "{name}": a metaball "{kin_[0]}" is already in the scene under its name - it '
                             "would melt into this one: remove it, or name the part apart")
        mb = bpy.data.metaballs.new(tag_)
        mb.resolution = mb.render_resolution = float(resolution)
        for x, y, z, r in balls:
            el = mb.elements.new()
            el.co = (x, y, z)
            el.radius = r * 1.74      # (Blender's metaball radius is its reach: the skin sits at 0.575 of it -
            #                            measured: a lone ball asked at 1.0 came out 1.15 with the 2.0 first used)
        ob = bpy.data.objects.new(tag_, mb)
        self.collection.objects.link(ob)
        try:
            dg = bpy.context.evaluated_depsgraph_get()
            dg.update()
            me = bpy.data.meshes.new_from_object(ob.evaluated_get(dg))
        finally:
            bpy.data.objects.remove(ob)
            bpy.data.metaballs.remove(mb)
        if not len(me.polygons):
            bpy.data.meshes.remove(me)
            raise ValueError(f'blob "{name}": its balls left no skin (resolution={resolution:g})')
        bm = bmesh.new()
        bm.from_mesh(me)
        bpy.data.meshes.remove(me)
        bmesh.ops.remove_doubles(bm, verts=bm.verts[:], dist=float(resolution) * 1e-3)
        bmesh.ops.recalc_face_normals(bm, faces=bm.faces[:])
        if any(not e.is_manifold for e in bm.edges):
            bm.free()
            raise ValueError(f'blob "{name}": its skin did not close - a finer resolution')
        pts = np.array([tuple(v.co) for v in bm.verts])
        self.design.setdefault("blobs", []).append({"name": str(name), "balls": len(balls),
                                                     "size": [round(float(c), 3) for c in np.ptp(pts, axis=0)]})
        return self._emit(name, bm, mat, group, pos, rot)

    def inset(self, part, where, amount, depth=0.0):
        """INSET the faces a rule picks (rbx_poly; Blender's Inset): a rim `amount` studs wide inside their
        border, the faces inside it moved `depth` along the way they look (over 0: a raised panel; under 0: sunk) -
        a lid's rim, a door panel, a window recess, a screen's bezel.
            a.inset("Crate", "+Y", 0.12, depth=-0.04)
        where: "+Y", "-X" ... (the faces that look that way, within 12 degrees, in the model's frame) or
        lambda centre, normal: True / False, as a.zone's. A direction alone picks EVERY face that looks that way,
        the walls of an earlier pocket too: say where the face is as well; the build says "(2 places)" when a
        rule picked more than one patch. Picked faces that touch are inset as ONE region. The
        part's copies (a.mirror, a.repeat, a.scatter) are inset as the part is. Refused, with nothing changed: no
        face picked, a rim wider than the faces have room for, a CAD part. Build the part with bevel=0 and a.round
        it last. Said in the facts: modelled."""
        amount, depth = float(amount), float(depth)

        def work(bm, m):
            faces = rbx_poly.picked(bm, m, where, "inset")
            patches = rbx_poly.places(faces)
            rbx_poly.inset(bm, faces, amount / rbx_poly.scale_of(m), depth / rbx_poly.scale_of(m))
            return len(faces), patches

        return self._poly(part, "inset", work, "inset" + (f" {where}" if isinstance(where, str) else ""),
                          kind="inset", amount=amount, depth=depth)

    def push(self, part, where, amount):
        """PUSH the faces a rule picks `amount` studs along the way they look together, walls made behind them
        (Blender's Extrude): over 0 a boss, a foot, a handle's stub; under 0 a recess, a slot, a socket.
            a.push("Crate", lambda c, n: n[2] > 0.9 and abs(c[0]) < 0.3, 0.1)
        where: as a.inset's. Whole faces move: cut the part first (a.loop) so there IS a face where the boss goes.
        The walls take the pushed faces' material. Copies follow. Refused, with nothing changed: no face picked,
        faces that look every way at once, a new wall that would lie ON a wall already there (a face at the
        part's own edge pushed IN; a pocket's floor pushed OUT), a result that is not a closed solid, a CAD part.
        A push deeper than the part is thick would pass through its far side: refused as a fold."""
        amount = float(amount)

        def work(bm, m):
            faces = rbx_poly.picked(bm, m, where, "push")
            patches = rbx_poly.places(faces)
            rbx_poly.push(bm, faces, amount / rbx_poly.scale_of(m))
            return len(faces), patches

        return self._poly(part, "push", work, "push" + (f" {where}" if isinstance(where, str) else ""),
                          kind="push", amount=amount)

    def loop(self, part, along, at=None, count=None, start=0.0, stop=1.0):
        """LOOP CUTS: slice a part across its length so there are faces and edges where the form needs them
        (Blender's Loop Cut) - before a.push or a.inset on a piece of a side, or to give a long face somewhere
        to bend.
            a.loop("Crate", "X", at=[0.35, 0.65])        # at shares of its length along X
            a.loop("Blade", "Y", count=7)                # seven, evenly
        along: the part's length, as a.bend's. at: shares 0..1 of that length (of the stretch start..stop when
        those are given); or count: so many, evenly, between start and stop. Nothing moves; copies and the
        detailed version are cut the same (a CAD part too: a cut changes no shape)."""
        obj, pts = self._part_points(part, "loop")
        if (at is None) == (count is None):
            raise ValueError("loop: say at=[shares of the length] or count= (so many, evenly)")
        if count is not None:
            planes = rbx_deform.cuts(pts, along, count, start, stop)
            if not planes:
                raise ValueError("loop: count=0 cuts nothing")
        else:
            o_, u_, s0, s1 = rbx_deform.span(pts, along, start, stop)   # (shares of the stretch start..stop)
            try:
                shares = sorted({float(t) for t in at})
            except (TypeError, ValueError):
                shares = []
            if not shares or not all(1e-6 < t < 1 - 1e-6 for t in shares):
                raise ValueError(f"loop: at={at!r} - shares of the part's length, each between 0 and 1")
            planes = [(o_ + u_ * (s0 + (s1 - s0) * t), u_) for t in shares]
        self._deform(obj, lambda p: p, planes)
        self.design.setdefault("modelled", []).append({"part": part, "said": f"loop x{len(planes)}", "kind": "loop",
                                                       "cuts": len(planes)})
        return obj

    def round(self, part, width, segments=2, angle=30.0):
        """ROUND a part's sharp edges, last, after its form is cut (Blender's Bevel on every edge sharper than
        `angle` degrees): `width` studs, `segments` steps. A part built with bevel=0 and box-modelled gets its
        rounds here - rounding first and cutting after leaves sharp cuts through round edges. Once: a second
        a.round rounds the first one's rounds. Refused, with nothing changed: a width over half the part's
        shortest sharp-cornered edge (a pocket 0.02 deep takes a round under 0.01: two rounds would run into
        each other and leave slivers).
            a.round("Crate", 0.02)"""
        width = float(width)
        if not (math.isfinite(width) and width > 0):
            raise ValueError(f"round: width={width!r} - studs, over 0")
        try:
            ok = float(segments) == int(segments) and 1 <= int(segments) <= 8
        except (TypeError, ValueError, OverflowError):
            ok = False
        if not ok:
            raise ValueError(f"round: segments={segments!r} - a whole number 1..8")

        def work(bm, m):
            room = rbx_poly.sharp_room(bm, float(angle)) * rbx_poly.scale_of(m)
            if not math.isfinite(room):
                raise ValueError(f'round: "{part}" has no edge sharper than {float(angle):g} degrees to round '
                                 "(a smoothed part is round already)")
            if width > room * 0.5 + 1e-9:
                raise ValueError(f'round: {width:g} is more than half of "{part}"\'s shortest sharp-cornered edge '
                                 f"({room:.3g} studs): its rounds would run into each other - under {room / 2:.3g}, "
                                 "or a deeper pocket / a wider rim")
            self._bevel(bm, width / rbx_poly.scale_of(m), int(segments), float(angle))
            for _ in range(3):   # (a round clamped where sharp edges meet leaves faces of no area: collapsed)
                tiny = [f for f in bm.faces if f.calc_area() < 1e-9]
                if not tiny:
                    break
                bmesh.ops.dissolve_degenerate(bm, dist=1e-4, edges=list(dict.fromkeys(e for f in tiny for e in f.edges)))
            return len(bm.faces)

        obj = self._poly(part, "round", work, f"round {width:g}", kind="round", width=width)
        for o in [obj, *self._copies.get(part, [])]:
            o["kit_bevel"] = width
        return obj

    def smooth(self, part, levels=2, crisp=None, angle=30.0, hold=1.0, corners=True):
        """SMOOTH a part by SUBDIVISION, its chosen edges held crisp (rbx_subd; Blender's Subdivision Surface with
        edge creases): the other half of box modelling - cut ONE sharp box (bevel=0) into a rough form (a.loop,
        a.inset, a.push), then smooth it into a pod, a helmet, a moulded handle, a pebble, a seat.
            a.smooth("Pod", levels=2)                                      # all soft: a sharp box becomes a pebble
            a.smooth("Pod", levels=2, crisp=lambda c, d: c[1] < 0.01)      # everything soft but its foot
            a.smooth("Case", levels=2, crisp="sharp", hold=0.25)           # its shape kept, every hard edge eased
        levels: 1..4, each four times the faces (1 leaves facets: 2 or more for a soft form). crisp: which edges
        are HELD - None (none), "sharp" (every edge whose faces meet at more than `angle` degrees, and the edges
        that only divide a flat face between them: a part of flat faces keeps its shape exactly; rounded strips
        under the angle - a default bevel, a cylinder's side - go soft) or a rule lambda centre, way: True /
        False / 0..1 (the edge's middle and its direction, largest part positive; the model's frame; a scattered
        piece: as modelled). hold: how hard a held edge stays, the same at every level count - 1 a true edge, 0.5
        clearly rounded, 0.25 soft but still an edge. corners=True: a held OUTLINE keeps its corners (a held
        foot stays a full square; False: subdivision rounds them off like any curve through its points). A cut
        made close beside an edge (a.loop) holds it too, the way a modeller's holding loop does. A face of more
        than four corners (round a cut's hole, a cylinder's cap) is split first. The part's copies are smoothed
        as the part is; face materials are kept. A soft part is SMALLER than its cage: a sharp box all soft
        keeps about a third of its volume and 85 to 88% of its width - build the cage bigger than the form, or
        hold what must keep its size. Refused, with nothing changed: a result that folds through itself (hold
        more edges, cut the faces smaller with a.loop, or other levels), a CAD part, a copy's name, more than
        120,000 faces. Do it INSTEAD of a.round; said in the facts: modelled."""
        levels = rbx_subd.levels_of(levels)
        count = {}

        def work(bm, m):
            rbx_subd.prepare(bm)
            held = rbx_subd.crease(bm, m, crisp, angle, hold, corners, levels)
            count.setdefault("held", held)   # (the part's own: it is worked first)
            rbx_subd.subdivide(bm, levels)
            return len(bm.faces)

        obj = self._poly(part, "smooth", work, f"smooth x{levels}", kind="smooth", levels=levels, held=0)
        self.design["modelled"][-1]["held"] = int(count.get("held", 0))
        for o in [obj, *self._copies.get(part, [])]:
            o["kit_bevel"] = 0.0   # (its edges are what the smoothing left: no round's width to pass on)
        return obj

    @staticmethod
    def _bevel(bm, width, segments=2, angle=30):
        """Round the SHARP edges only (> angle°): silhouettes catch light without bloating smooth curves."""
        if width > 0:
            sharp = [e for e in bm.edges if e.is_manifold and e.calc_face_angle(0) > math.radians(angle)]
            if sharp:
                bmesh.ops.bevel(
                    bm,
                    geom=sharp,
                    offset=width,
                    offset_type="OFFSET",
                    segments=segments,
                    profile=0.5,
                    affect="EDGES",
                    clamp_overlap=True,
                )

    def _scaled(self, frac, lo, hi, fallback):
        """a size that follows the model: frac x its largest dimension (Asset size= or the template's design
        size), clamped to [lo, hi]; `fallback` when nothing says how big the model is. A fixed 0.03-stud edge is a
        crisp highlight on a 5-stud rifle and a 5 mm blob on a 1.6-stud pistol."""
        size = self.design.get("size") or ()
        span = max([abs(v) for v in size if v] or [0])
        return max(lo, min(hi, frac * span)) if span > 0 else fallback

    def _edge_round(self):
        """the rounded-edge highlight the normal bake adds (studs): edge_radius as asked; unasked, scale-aware (~0.55%
        of the model's largest dimension: a 1.6-stud pistol ~1.5 mm) - except on the HIGH AND LOW route (low=), where
        the high's own fillets and rounds are the shape and the bake adds none. An unasked shader round on a crisp CAD
        high is a ~1 mm band the high does not have, a fault the close-up finds at every rim (card 3aan, the plate and
        post: the map's last 4 texels before each edge ramped 1 -> 38 degrees); the car rim and the karambit had each
        turned it off by hand (edge_radius=0.0)"""
        radius = self.surface["edge_radius"]
        if radius is not None:
            return radius
        return 0.0 if self.low_budget else self._scaled(0.0055, 0.004, 0.05, 0.03)

    def _bevel_width(self, bevel, *dims):
        width = (self.style_bevel if self.style_bevel is not None else self._scaled(0.0075, 0.004, 0.06, 0.04)) if bevel is None else bevel
        width = max(0.0, min(width, min(dims) * 0.3))
        self._last_bevel = width  # _emit stores it on the part: cut() bevels its new edges to match
        return width

    def box(self, name, size, pos, mat, rot=(0, 0, 0), bevel=None, group="main"):
        bm = bmesh.new()
        bmesh.ops.create_cube(bm, size=1.0)
        bmesh.ops.scale(bm, vec=Vector(size), verts=bm.verts)
        self._bevel(bm, self._bevel_width(bevel, *size))
        return self._emit(name, bm, mat, group, pos, rot)

    def wedge(self, name, size, pos, mat, rot=(0, 0, 0), bevel=None, group="main"):
        """Roblox WedgePart shape: full height at the back (+Z), slopes down to the front (-Z)."""
        sx, sy, sz = (v / 2 for v in size)
        bm = bmesh.new()
        pts = [(-sx, -sy, -sz), (sx, -sy, -sz), (sx, -sy, sz), (-sx, -sy, sz), (-sx, sy, sz), (sx, sy, sz)]
        v = [bm.verts.new(p) for p in pts]
        for f in [(0, 3, 2, 1), (3, 4, 5, 2), (0, 1, 5, 4), (0, 4, 3), (1, 2, 5)]:
            bm.faces.new([v[i] for i in f])
        bmesh.ops.recalc_face_normals(bm, faces=bm.faces)
        self._bevel(bm, self._bevel_width(bevel, *size) * 0.5)
        return self._emit(name, bm, mat, group, pos, rot)

    def extrude(self, name, outline, depth, mat, plane="side", pos=(0, 0, 0), rot=(0, 0, 0), bevel=None, group="main"):
        """THE main modelling tool: draw a 2D outline, get a solid of thickness `depth`, centred on pos.
        outline: [(u, v), (u, v, r), ...] in studs, any order, concave is fine; r rounds that corner.
        plane="side": drawn as seen from the right, u = toward the FRONT, v = up, thickness along X
                      (blades, guns, axes, chair sides, car bodies — anything with a strong side profile)
        plane="front": u = right, v = up, thickness along Z (signs, doors, shields, gates, arches)
        plane="top":   u = right, v = toward the front, thickness along Y (floors, tabletops, plates, logos)"""
        if len(outline) < 3:
            raise ValueError(f"extrude {name}: an outline needs at least 3 points")
        if plane not in _PLANES:
            raise ValueError(f'extrude {name}: plane must be "side", "front" or "top"')
        pts = _fillet(outline)
        area = sum(pts[i].x * pts[i - 1].y - pts[i - 1].x * pts[i].y for i in range(len(pts))) / -2
        if area < 0:
            pts.reverse()
        u, v, w = _PLANES[plane]
        bm = bmesh.new()
        cap = bm.faces.new([bm.verts.new(u * p.x + v * p.y - w * (depth / 2)) for p in pts])
        ext = bmesh.ops.extrude_face_region(bm, geom=[cap])
        moved = [e for e in ext["geom"] if isinstance(e, bmesh.types.BMVert)]
        bmesh.ops.translate(bm, vec=w * depth, verts=moved)
        bmesh.ops.recalc_face_normals(bm, faces=bm.faces)
        span = max(max(p.x for p in pts) - min(p.x for p in pts), max(p.y for p in pts) - min(p.y for p in pts))
        self._bevel(bm, self._bevel_width(bevel, depth, span))
        bmesh.ops.triangulate(
            bm, faces=[f for f in bm.faces if len(f.verts) > 4], quad_method="BEAUTY", ngon_method="BEAUTY"
        )
        bm = _drop_micro_faces(bm)  # slivers from near-straight outline runs, micro faces from clamped bevels
        return self._emit(name, bm, mat, group, pos, rot)

    def carve(self, name, mat, side=None, top=None, front=None, bevel=None, segments=2, pos=(0, 0, 0), group="main"):
        """A REAL 3D form from orthographic outlines (blueprint carving): each outline is extruded through the
        whole object and the solids are intersected — the result matches the side, top AND front silhouettes.
        A slide that tapers in top view and is chamfered in front view; a grip that is curved from the side and
        narrows from the front; a stock that is shaped in all three. Give 2 or 3 of:
            side  = [(u, v), ...]  u = toward the FRONT (-Z), v = up         (as extrude plane="side")
            top   = [(u, v), ...]  u = right (+X),           v = toward the front (as extrude plane="top")
            front = [(u, v), ...]  u = right (+X),           v = up         (as extrude plane="front")
        Corner radii (u, v, r) work in every outline. Then the sharp edges are bevelled (segments: 2-3 = mid-poly
        quality — chamfers that catch light, weighted normals at the join)."""
        views = [(o, pl) for o, pl in ((side, "side"), (top, "top"), (front, "front")) if o]
        if len(views) < 2:
            raise ValueError(f"carve {name}: give at least two of side / top / front")
        span = 0.0
        for o, _pl in views:
            for p in o:
                span = max(span, abs(p[0]), abs(p[1]))
        depth = span * 4 + 2
        solids = []
        for o, pl in views:
            pts = _fillet(o)
            area = sum(pts[i].x * pts[i - 1].y - pts[i - 1].x * pts[i].y for i in range(len(pts))) / -2
            if area < 0:
                pts.reverse()
            u, v, w = _PLANES[pl]
            bm = bmesh.new()
            cap = bm.faces.new([bm.verts.new(u * p.x + v * p.y - w * (depth / 2)) for p in pts])
            ext = bmesh.ops.extrude_face_region(bm, geom=[cap])
            bmesh.ops.translate(bm, vec=w * depth, verts=[e for e in ext["geom"] if isinstance(e, bmesh.types.BMVert)])
            bmesh.ops.recalc_face_normals(bm, faces=bm.faces)
            me = bpy.data.meshes.new(f"_{name}_{pl}")
            bm.to_mesh(me)
            bm.free()
            ob = bpy.data.objects.new(f"_{name}_{pl}", me)
            self.collection.objects.link(ob)
            solids.append(ob)
        base = solids[0]
        bm, used = None, None
        base_n = (len(base.data.vertices), len(base.data.polygons))
        for solver in ("MANIFOLD", "EXACT") if _MANIFOLD else ("EXACT",):  # Exact if Manifold comes back open/empty
            for other in solids[1:]:
                mod = base.modifiers.new("carve", "BOOLEAN")
                mod.operation = "INTERSECT"
                mod.object = other
                mod.solver = solver
            dg = bpy.context.evaluated_depsgraph_get()
            dg.update()
            result = bpy.data.meshes.new_from_object(base.evaluated_get(dg))
            base.modifiers.clear()
            trial = bmesh.new()
            trial.from_mesh(result)
            bpy.data.meshes.remove(result)
            # (Manifold gives up on a non-manifold operand by returning the target UNCHANGED and closed: not a result)
            unchanged = (len(trial.verts), len(trial.faces)) == base_n
            if trial.faces and _mesh_faults(trial)[0] == 0 and not (solver == "MANIFOLD" and unchanged):
                bm, used = trial, solver
                break
            if bm is not None:
                bm.free()
            bm = trial
        self._bool_stats[used or "EXACT"] += 1
        for ob in solids:
            bpy.data.objects.remove(ob)
        bmesh.ops.remove_doubles(bm, verts=bm.verts, dist=1e-5)
        bmesh.ops.dissolve_limit(bm, angle_limit=math.radians(0.5), verts=bm.verts, edges=bm.edges)
        if not bm.faces:
            raise ValueError(f"carve {name}: the outlines do not overlap — check that they describe the same object")
        dims = [max(v.co[i] for v in bm.verts) - min(v.co[i] for v in bm.verts) for i in range(3)]
        width = self._bevel_width(bevel, *dims)
        if width > 0:
            sharp = [e for e in bm.edges if e.is_manifold and e.calc_face_angle(0) > math.radians(30)]
            if sharp:
                bmesh.ops.bevel(bm, geom=sharp, offset=width, offset_type="OFFSET", segments=segments, profile=0.5,
                                affect="EDGES", clamp_overlap=True)
        bmesh.ops.triangulate(bm, faces=[f for f in bm.faces if len(f.verts) > 4], quad_method="BEAUTY", ngon_method="BEAUTY")
        bm = _drop_micro_faces(bm)
        bmesh.ops.recalc_face_normals(bm, faces=bm.faces)
        return self._emit(name, bm, mat, group, pos, (0, 0, 0))

    def cylinder(
        self,
        name,
        radius,
        length,
        pos,
        mat,
        axis="Y",
        rot=(0, 0, 0),
        segments=16,
        radius_top=None,
        bevel=None,
        group="main",
    ):
        """Cylinder whose length runs along `axis` (X, Y or Z). radius_top makes a cone/frustum;
        the top is the +axis end (radius_top=0 -> point at +axis)."""
        bm = bmesh.new()
        top = radius if radius_top is None else radius_top
        bmesh.ops.create_cone(
            bm,
            cap_ends=True,
            cap_tris=False,
            segments=segments,
            radius1=radius,
            radius2=max(top, 1e-4),
            depth=length,
        )
        bmesh.ops.transform(bm, matrix=_Y_TO_AXIS[axis.upper()] @ _Z_TO_Y, verts=bm.verts)
        if top < 1e-3:
            bmesh.ops.remove_doubles(bm, verts=bm.verts, dist=1e-3)
        self._bevel(bm, self._bevel_width(bevel, radius, length) * 0.6, angle=360 / segments + 1)
        return self._emit(name, bm, mat, group, pos, rot)

    def sphere(self, name, radius, pos, mat, scale=(1, 1, 1), rot=(0, 0, 0), segments=16, rings=8, group="main"):
        bm = bmesh.new()
        bmesh.ops.create_uvsphere(bm, u_segments=segments, v_segments=rings, radius=radius)
        bm = _faces_in_order(bm)   # (Blender 5.2's create_uvsphere lists its faces in another order every run)
        bmesh.ops.scale(bm, vec=Vector(scale), verts=bm.verts)
        return self._emit(name, bm, mat, group, pos, rot)

    def loft(self, name, stations, mat, axis="Z", pos=(0, 0, 0), rot=(0, 0, 0), segments=16, group="main", squareness=2.0):
        """Closed hull through cross-sections (fuselages, bottles, missiles, bodies, GRIPS).
        stations, ordered along `axis`: (along, radius) | (along, rx, ry) | (along, rx, ry, (off_a, off_b))
        | (along, rx, ry, (off_a, off_b), squareness). squareness 2 = ellipse, 3-5 = rounded rectangle (a pistol
        grip, a slide, a handle), 8+ = nearly square with soft corners."""
        axis = axis.upper()
        bm = bmesh.new()
        rings = []
        for st in stations:
            along, rx = st[0], st[1]
            ry = st[2] if len(st) > 2 else rx
            oa, ob = st[3] if len(st) > 3 else (0.0, 0.0)
            n_ = st[4] if len(st) > 4 else squareness
            ring = []
            for i in range(segments):
                ang = 2 * math.pi * i / segments
                c, s_ = math.cos(ang), math.sin(ang)
                # superellipse |x|^n + |y|^n = 1
                a = math.copysign(abs(c) ** (2.0 / n_), c) * rx + oa
                b = math.copysign(abs(s_) ** (2.0 / n_), s_) * ry + ob
                p = {"Z": (a, b, along), "X": (along, a, b), "Y": (b, along, a)}[axis]
                ring.append(bm.verts.new(p))
            rings.append(ring)
        for r0, r1 in zip(rings, rings[1:]):
            for i in range(segments):
                j = (i + 1) % segments
                bm.faces.new((r0[i], r0[j], r1[j], r1[i]))
        bm.faces.new(list(reversed(rings[0])))
        bm.faces.new(rings[-1])
        bmesh.ops.remove_doubles(bm, verts=bm.verts, dist=1e-4)
        bmesh.ops.recalc_face_normals(bm, faces=bm.faces)
        return self._emit(name, bm, mat, group, pos, rot)

    def tube(self, name, points, radius, mat, segments=8, smooth=6, group="main"):
        """Capped tube through points (cables, hoses, pipes, handles). Points are in the current frame."""
        pts = [Vector(p) for p in points]
        ext = [pts[0] - (pts[1] - pts[0])] + pts + [pts[-1] + (pts[-1] - pts[-2])]
        path = []
        for k in range(1, len(ext) - 2):
            p0, p1, p2, p3 = ext[k - 1], ext[k], ext[k + 1], ext[k + 2]
            for s in range(smooth):
                t = s / smooth
                path.append(
                    0.5
                    * (
                        (2 * p1)
                        + (-p0 + p2) * t
                        + (2 * p0 - 5 * p1 + 4 * p2 - p3) * t * t
                        + (-p0 + 3 * p1 - 3 * p2 + p3) * t**3
                    )
                )
        path.append(pts[-1])
        bm = bmesh.new()
        rings = []
        tangent = (path[1] - path[0]).normalized()
        normal = tangent.orthogonal().normalized()
        for idx, p in enumerate(path):
            if idx > 0:
                nt = (path[min(idx + 1, len(path) - 1)] - path[idx - 1]).normalized()
                axis = tangent.cross(nt)
                if axis.length > 1e-6:
                    normal = Matrix.Rotation(tangent.angle(nt), 3, axis.normalized()) @ normal
                tangent = nt
            binormal = tangent.cross(normal)
            ring = []
            for i in range(segments):
                ang = 2 * math.pi * i / segments
                ring.append(bm.verts.new(p + (normal * math.cos(ang) + binormal * math.sin(ang)) * radius))
            rings.append(ring)
        for r0, r1 in zip(rings, rings[1:]):
            for i in range(segments):
                j = (i + 1) % segments
                bm.faces.new((r0[i], r0[j], r1[j], r1[i]))
        bm.faces.new(list(reversed(rings[0])))
        bm.faces.new(rings[-1])
        bmesh.ops.recalc_face_normals(bm, faces=bm.faces)
        obj = self._emit(name, bm, mat, group, (0, 0, 0), (0, 0, 0))
        obj["kit_tube"] = 1  # a wire / spring / cable: no faces to seat
        return obj

    def sweep(self, name, points, section, mat, scale=1.0, twist=0.0, smooth=True, closed=False, up=None, sides=12,
              pos=(0, 0, 0), rot=(0, 0, 0), group="main"):
        """A SECTION carried ALONG A PATH, its size and its turn changing on the way (rbx_sweep; Blender's curve
        with a bevel object, a taper and a tilt): a tapering horn, a tentacle, a cable, an ornate handle, a rail,
        a moulding round a frame. a.tube is the plain case (one round section, one radius).
            a.sweep("Horn", [(0, 0, 0), (0, 1, 0.2), (0.4, 1.6, 0.3)], 0.2, "bone", scale=[(0, 1), (1, 0)])
            a.sweep("Rail", path, [(-0.1, 0), (0.1, 0), (0.1, 0.05), (0, 0.12), (-0.1, 0.05)], "iron", smooth=False)
            a.sweep("Rope", ring, 0.05, "hemp", sides=6, twist=720, closed=True)
        points: the path, in the current frame (smooth=True: a curve through them; False: straight legs, their
        corners MITRED so each leg keeps its size). closed=True (or a path that ends where it starts): a loop
        with no ends. section: a radius (a regular polygon of `sides`) or an outline [(x, y), ...] - x to the
        section's side, y to its UP: the direction `up` at the path's start (the model's up by default), carried
        along the path without rolling. scale: one number or [(share of the length, scale), ...] with straight
        runs between; 0 at an end is a POINT; (sx, sy) scales the two ways apart. twist: degrees turned about
        the path from start to end, or [(share, degrees), ...] (on a loop: whole turns). Refused: a section that
        reaches further toward the inside of a bend than the bend's radius (it would fold through itself), a
        corner too sharp to mitre. Said in the facts: sweeps."""
        import numpy as np  # noqa: PLC0415

        points = list(points)   # (a generator is read once)
        verts, faces, face_st, length, perimeter = rbx_sweep.solid(points, section, scale, twist, smooth, closed, up,
                                                                   sides, strip=True)
        bm = bmesh.new()
        # THE STRIP each side face carries (a.trim lays a swept part by it: studs along its own length, the share
        # round its section - not face by face, so a band runs on round a curve and through a mitre): two plain
        # per-corner numbers and a per-face flag, never a UV map (nothing exports them). (The layers first: one
        # added later reallocates the faces already made)
        ls, lt = bm.loops.layers.float.new(STRIP_S), bm.loops.layers.float.new(STRIP_T)
        on = bm.faces.layers.int.new(STRIP_ON)
        # THE SECTION'S SEAM LINE: the first point of its outline at every station (the strip's t = 0) - where a
        # twisted sweep's map is cut open (below)
        line = bm.verts.layers.int.new(SWEEP_SEAM)
        vs = [bm.verts.new(v) for v in verts.tolist()]
        made = [bm.faces.new([vs[i] for i in f]) for f in faces]
        bmesh.ops.recalc_face_normals(bm, faces=bm.faces)
        on_line = set()
        for f_, st in zip(made, face_st):
            if st is None:
                continue
            f_[on] = 1
            for lp in f_.loops:
                lp[ls], lp[lt] = st[lp.vert.index]
            on_line.update(v_ for v_, (_s, t_) in st.items() if t_ == 0.0)
            if rbx_sweep.loops(points, closed):   # (a loop is a ring of a tube: also cut ACROSS at its first station,
                on_line.update(v_ for v_, (s_, _t) in st.items() if s_ == 0.0)   # or it lies round on itself)
        for i in on_line:
            vs[i][line] = 1
        obj = self._emit(name, bm, mat, group, pos, rot)
        # A TWISTED SWEEP IS CUT OPEN ON ITS OWN (V4 Phase 1, 3D-X): a section turned more than half a turn about
        # its path is a helicoid - a smart projection lays it out stretched (a flat bar twisted two turns: 8.8% of
        # it over 2x longer than wide, uv_stretch failed) and an unwrap by part coiled it over itself (card keak).
        # Its map is cut along the section's seam line and every edge sharper than 70 degrees (a flat bar's four
        # long edges, the caps), and laid along those cuts as straight strips - held like any placed seams
        # (seam_placed). An a.seams(...) the script gives the part wins; a group laid its own way (a trim sheet, a
        # generator's atlas) keeps its way and the automatic cut gives way (said in facts.sweeps).
        _tx, ty = rbx_sweep._profile(twist if not isinstance(twist, (int, float)) or isinstance(twist, bool)
                                     else [(0.0, 0.0), (1.0, twist)], "twist")
        turned = float(np.abs(np.diff(ty)).sum()) if len(ty) > 1 else 0.0
        # (KIT_SWEEP_CUT=0: the cut off - only kit/test/python/test_sweep_cut.py's proof that without it the map fails)
        auto_cut = (turned > SWEEP_SEAM_TWIST and obj.name not in self._seam_specs
                    and os.environ.get("KIT_SWEEP_CUT", "1") != "0")
        if auto_cut:
            self._seam_specs[obj.name] = {"cut": None, "sharp": 70.0, "attr": SWEEP_SEAM, "auto": True}
        self._strips[name] = {"length": round(length, 6), "perimeter": round(perimeter, 6)}
        row = {"part": name, "verts": len(verts), "faces": len(faces), "closed": rbx_sweep.loops(points, closed),
               "volume": round(rbx_sweep.volume(verts, faces), 6)}
        if auto_cut:
            row["cut_open"] = f"twisted {turned:.0f} degrees: its map cut along its seam line"
        self.design.setdefault("sweeps", []).append(row)
        return obj

    def moulding(self, name, profile, along, mat, facing=None, mitre=True, closed=None, group="main"):
        """A MOULDING (H4): a 2D profile run along a line with its corners MITRED - a picture frame, a door's
        architrave, a panel's raised rim, a cornice, a sword guard's edge bead. along: a part's name with facing=
        ("+Y", "-Z", ...): the OUTLINE of that part's face(s) turned that way (its longest closed boundary, run
        round it counter-clockwise as seen from outside), or a list of points (the model's frame; closed= for a
        loop, default: a part's outline is closed, points are open). profile [(x, y), ...] in studs: y stands
        PROUD of the face, x runs INWARD over it (x < 0 overhangs its edge) - drawn as seen along the run.
        mitre=True: straight legs, each corner cut on the bisector of its two legs (the frame-maker's 45 degrees on
        a square); False: a smooth curve through the points. The part carries its STRIP: laid into a trim sheet
        (a.trim) it runs the band by its own length - round a curve and through every mitre with no jump.
            a.box("Panel", (2, 3, 0.1), (0, 1.5, 0), "oak")
            a.moulding("Frame", [(0, 0), (0.06, 0), (0.06, 0.03), (0.03, 0.05), (0, 0.04)], "Panel", "oak",
                       facing="-Z")"""
        import numpy as np  # noqa: PLC0415

        if self._mirrors or self._repeats or len(self._frames) > 1:
            raise ValueError("moulding: not inside a.mirror(...) / a.repeat(...) / a.frame(...) - its line is in the "
                             "model's frame; mirror or repeat the finished part instead")
        prof = [(float(x), float(y)) for x, y in profile]
        if len(prof) < 3:
            raise ValueError("moulding: profile= at least three (x, y) points (a closed section)")
        if isinstance(along, str):
            if facing is None:
                raise ValueError("moulding: along=<part> needs facing= - which of its faces' outline to follow")
            n_ = np.array(rbx_stamps.facing_axes(facing)[0])
            pts = self._face_outline(along, n_)
            loop = True if closed is None else bool(closed)
            up = tuple(n_)
        else:
            pts = [tuple(float(c) for c in p_) for p_ in along]
            if len(pts) < 2:
                raise ValueError("moulding: along= a part name or two or more points")
            loop = bool(closed)
            up = tuple(float(v) for v in rbx_stamps.facing_axes(facing)[0]) if facing else None
        # (the sweep's section is seen from the path's END looking back: its +x on the traveller's left - INWARD on
        #  a counter-clockwise outline - and its +y the `up` it was given: proud of the face)
        obj = self.sweep(name, pts, prof, mat, smooth=not mitre, closed=loop, up=up, group=group)
        self.design.setdefault("mouldings", []).append({
            "part": name, "along": along if isinstance(along, str) else f"{len(pts)} points",
            "corners": len(pts), "mitre": bool(mitre), "closed": loop,
            "length": self._strips[name]["length"]})
        return obj

    def _face_outline(self, part, n):
        """the longest closed boundary of a part's faces turned toward n (the kit's frame), counter-clockwise as
        seen from outside (from +n), its straight runs' middle points dropped -> [(x, y, z), ...] studs"""
        import numpy as np  # noqa: PLC0415

        obj, _p = self._part_points(part, "moulding")
        back = BL_FROM_RBX.inverted() @ obj.matrix_world
        me = obj.data
        co = [back @ v.co for v in me.vertices]
        rot = back.to_3x3()
        picked = [p_ for p_ in me.polygons if float((rot @ p_.normal).normalized() @ Vector(tuple(n))) > 0.99]
        if not picked:
            raise ValueError(f"moulding: {part} has no face turned {tuple(round(float(c), 3) for c in n)}")
        count = {}
        for p_ in picked:
            for e in p_.edge_keys:
                count[e] = count.get(e, 0) + 1
        edges = [e for e, c in count.items() if c == 1]
        nxt = {}
        for a_, b_ in edges:
            nxt.setdefault(a_, []).append(b_)
            nxt.setdefault(b_, []).append(a_)
        loops, seen = [], set()
        for start in list(nxt):
            if start in seen:
                continue
            ring, prev, at = [start], None, start
            seen.add(start)
            while True:
                step = [v for v in nxt[at] if v != prev]
                if not step:
                    break
                prev, at = at, step[0]
                if at == start:
                    break
                if at in seen:
                    break
                ring.append(at)
                seen.add(at)
            if len(ring) >= 3:
                loops.append(ring)
        if not loops:
            raise ValueError(f"moulding: {part}'s faces turned that way have no closed outline")
        pts = [np.array(co[i]) for i in max(loops, key=lambda r: sum(
            (co[r[k]] - co[r[(k + 1) % len(r)]]).length for k in range(len(r))))]
        # counter-clockwise seen from +n: the signed area about n positive
        area = sum(np.cross(pts[k], pts[(k + 1) % len(pts)]) for k in range(len(pts)))
        if float(np.dot(area, n)) < 0:
            pts = pts[::-1]
        keep = []
        for k in range(len(pts)):   # (a point in the middle of a straight run is no corner: dropped)
            a_, b_, c_ = pts[k - 1], pts[k], pts[(k + 1) % len(pts)]
            u_, w_ = b_ - a_, c_ - b_
            if np.linalg.norm(np.cross(u_, w_)) > 1e-6 * max(np.linalg.norm(u_) * np.linalg.norm(w_), 1e-12):
                keep.append(tuple(float(c) for c in b_))
        return keep

    def slab(self, name, outline, plane, at, thickness, mat, chamfer=0.0, direction=1, group="main"):
        """A chamfered slab: `outline` (2D, the plane's u/v like extrude) at depth `at` along the plane's normal,
        rising `thickness` in `direction` (+1 / -1) and shrinking by `chamfer` toward its top face. The building
        block of raised plates and recessed panels (rbx_parts.plate / inset_panel) — chamfers catch light."""
        if plane not in _PLANES:
            raise ValueError(f'slab {name}: plane must be "side", "front" or "top"')
        pts = _fillet(outline)
        area = sum(pts[i].x * pts[i - 1].y - pts[i - 1].x * pts[i].y for i in range(len(pts))) / -2
        if area < 0:
            pts.reverse()
        top = _shrink(pts, chamfer) if chamfer > 0 else pts
        u, v, w = _PLANES[plane]
        bm = bmesh.new()
        base = [bm.verts.new(u * p.x + v * p.y + w * at) for p in pts]
        cap = [bm.verts.new(u * p.x + v * p.y + w * (at + direction * thickness)) for p in top]
        n = len(pts)
        bm.faces.new(base)
        bm.faces.new(list(reversed(cap)))
        for i in range(n):
            j = (i + 1) % n
            bm.faces.new((base[i], base[j], cap[j], cap[i]))
        bmesh.ops.recalc_face_normals(bm, faces=bm.faces)
        bmesh.ops.triangulate(bm, faces=[f for f in bm.faces if len(f.verts) > 4], quad_method="BEAUTY", ngon_method="BEAUTY")
        return self._emit(name, bm, mat, group, (0, 0, 0), (0, 0, 0))

    def seat(self, part, pos, facing, size=(0.0, 0.0), up="+Y", raised=0.0, sunk=0.0):
        """WHERE A DETAIL SITS ON A CURVED PART: a logo moulded on a grip, a badge on a rounded hull, a plate on a
        lofted body — where the surface is found by measuring, not guessed: rays come in along -facing (from outside
        the part) through `pos` and the corners and edge midpoints of a size=(w, h) footprint (w across, h along
        `up`), and meet part `part` (or its mirrored copies).
            centre, thick = a.seat("Frame", at(f, h), "-X", size=(0.04, 0.03), raised=0.0015, sunk=0.001)
        -> (centre, thickness): the detail's centre (studs; pos moved along facing) and the thickness that keeps its
        back face `sunk` inside the innermost hit and its face `raised` above the outermost one — on a curve nothing
        floats and nothing is buried. Raises when no ray meets the part (the footprint missed it)."""
        out = {"+X": Vector((1, 0, 0)), "-X": Vector((-1, 0, 0)), "+Y": Vector((0, 1, 0)), "-Y": Vector((0, -1, 0)),
               "+Z": Vector((0, 0, 1)), "-Z": Vector((0, 0, -1))}
        if facing not in out or up not in out:
            raise ValueError("seat facing/up must be one of +X -X +Y -Y +Z -Z")
        n, upv = out[facing], out[up]
        right = upv.cross(n)
        objs = [o for o, _g in self.parts if o.name == part]
        objs += self._copies.get(part, [])
        if not objs:
            raise ValueError(f'seat: no part "{part}" (make the part first)')
        p0 = Vector(pos)
        reach = 2.0 * max(max(o.dimensions) for o in objs) + 1.0   # (from well outside the part)
        to_world = BL_FROM_RBX @ self._frames[-1]
        from_world = to_world.inverted()
        dg = bpy.context.evaluated_depsgraph_get()
        w, h = size
        dists = []
        for su in (-0.5, 0.0, 0.5):
            for sv in (-0.5, 0.0, 0.5):
                p = p0 + right * (w * su) + upv * (h * sv)
                origin_w = to_world @ (p + n * reach)
                dir_w = (to_world.to_3x3() @ -n).normalized()
                best = None
                for o in objs:
                    inv = o.matrix_world.inverted()
                    ok, loc, _nrm, _i = o.ray_cast(inv @ origin_w, (inv.to_3x3() @ dir_w).normalized(), depsgraph=dg)
                    if ok:
                        d = (from_world @ (o.matrix_world @ loc) - p).dot(n)
                        best = d if best is None else max(best, d)   # (the outermost: the surface seen from outside)
                if best is not None:
                    dists.append(best)
        if not dists:
            raise ValueError(f'seat: no ray along {facing} met part "{part}" around {tuple(round(c, 4) for c in pos)}')
        lo, hi = min(dists), max(dists)
        back, face = lo - sunk, hi + raised
        return tuple(p0 + n * ((back + face) / 2)), face - back

    def scatter_relief(self, name, part, mat, origin, u, v, half, pitch, facing, where=None, foot=0.56, top=0.36,
                       height=None, sink=None, rake=0.0, group=None, whole=True):
        """MOULDED RELIEF AS REAL GEOMETRY — raised squares on a grip (a Glock Gen 5's), studs, dots: a lattice of
        square frustums seated on part `part`'s measured surface, each square to the surface where a ray met it.
            a.scatter_relief("GripTexL", "Frame", "polymer_grip", at(30, -81), (0, 0, -1), (0, 1, 0),
                             (35 / MM, 35 / MM), 2.22 / MM, "-X", where=grip_textured, rake=-22)
        origin, u, v: the lattice's centre and its plane's axes (studs, the model's frame); half=(hu, hv): its extent
        along u and v; pitch (studs); rake: the rows turned this many degrees in that plane (a grip's texture runs
        with its rake); facing: the surface's outward axis — rays come in along -facing from outside the part;
        where(center, normal) -> bool: which hits carry a feature (a.zone's own test fits); foot / top: the square's
        foot and top as fractions of the pitch; height (default 0.22 pitch) above the surface, sink (default 0.05
        pitch) below it. whole=True: a feature only where its whole foot is in the zone (its four corners pass `where`
        too) — a clean border; by its centre alone the border was ragged, squares spilling over the zone's edge ("a
        clumpy scatter that spills onto the edges", the judges, 2026-10-10). A normal map cannot give each feature its
        own light and shadow: fresh judges read the Glock's normal-mapped grip as "a flat printed dot patch"
        (2026-10-09). -> the part (one mesh, every feature)"""
        import numpy as np

        import rbx_scatter

        out = {"+X": Vector((1, 0, 0)), "-X": Vector((-1, 0, 0)), "+Y": Vector((0, 1, 0)), "-Y": Vector((0, -1, 0)),
               "+Z": Vector((0, 0, 1)), "-Z": Vector((0, 0, -1))}
        if facing not in out:
            raise ValueError("scatter_relief facing must be one of +X -X +Y -Y +Z -Z")
        n = out[facing]
        objs = [o for o, _g in self.parts if o.name == part] + self._copies.get(part, [])
        if not objs:
            raise ValueError(f'scatter_relief: no part "{part}" (make the part first)')
        if group is None:
            group = next(g for o, g in self.parts if o.name == part)
        height = 0.22 * pitch if height is None else height
        sink = 0.05 * pitch if sink is None else sink
        pts, a_ax, _b_ax = rbx_scatter.lattice(origin, u, v, pitch, half[0], half[1], rake_deg=rake)
        reach = 2.0 * max(max(o.dimensions) for o in objs) + 1.0
        to_world = BL_FROM_RBX @ self._frames[-1]
        from_world = to_world.inverted()
        dg = bpy.context.evaluated_depsgraph_get()
        dir_w = (to_world.to_3x3() @ -n).normalized()
        bm = bmesh.new()
        placed = 0
        for p in pts:
            origin_w = to_world @ (Vector(p) + n * reach)
            best = None
            for o in objs:
                inv = o.matrix_world.inverted()
                ok, loc, nrm, _i = o.ray_cast(inv @ origin_w, (inv.to_3x3() @ dir_w).normalized(), depsgraph=dg)
                if ok:
                    hit = from_world @ (o.matrix_world @ loc)
                    d = (hit - Vector(p)).dot(n)
                    if best is None or d > best[0]:
                        nw = (o.matrix_world.inverted().transposed().to_3x3() @ nrm).normalized()
                        best = (d, hit, (from_world.to_3x3() @ nw).normalized())
            if best is None:
                continue
            _d, hit, nm = best
            if nm.dot(n) < 0.2 or (where is not None and not where(tuple(hit), tuple(nm))):
                continue
            if whole and where is not None:
                # the foot's corners on the surface's tangent plane (its own normal): all must be in the zone
                ax_ = Vector(a_ax) - nm * Vector(a_ax).dot(nm)
                ax_ = ax_.normalized() if ax_.length > 1e-9 else Vector(a_ax)
                ay_ = nm.cross(ax_)
                hf_ = foot * pitch / 2
                if not all(where(tuple(hit + ax_ * (sx_ * hf_) + ay_ * (sy_ * hf_)), tuple(nm))
                           for sx_ in (-1, 1) for sy_ in (-1, 1)):
                    continue
            verts, faces = rbx_scatter.frustum(tuple(hit), tuple(nm), tuple(a_ax), foot * pitch, top * pitch, height,
                                               sink)
            vs = [bm.verts.new(tuple(c)) for c in verts]
            for f in faces:
                bm.faces.new([vs[i] for i in f])
            placed += 1
        if not placed:
            bm.free()
            raise ValueError(f'scatter_relief "{name}": no feature landed on "{part}" (its zone, its facing)')
        bmesh.ops.recalc_face_normals(bm, faces=bm.faces)
        obj = self._emit(name, bm, mat, group, (0, 0, 0), (0, 0, 0))
        obj["kit_relief_features"] = placed
        return obj

    def text(self, name, text, pos, mat, size=0.2, facing="+X", depth=0.01, align="CENTER", up="+Y", group="main",
             on=None, font=None):
        """Raised 3D lettering on a surface: serials, maker marks, warnings ("XV 331", "DANGER").
        pos = the centre of the text ON the surface; facing = the surface's outward direction; size = letter height
        in studs; up = which way is up on the surface. Thin (depth) so it reads like printed/embossed text.
        on="<part>": seated on that part's surface, measured (a.seat) — pos's place along `facing` is ignored; the
        letters stand depth * 0.75 proud of the surface's outermost point under them and reach depth * 0.25 below its
        innermost (a curved grip: nothing floats, nothing is buried). font=: a .ttf / .otf path (the one kit refs font
        matched to the reference's letters), else Blender's own."""
        curve = bpy.data.curves.new(f"{name}_txt", type="FONT")
        if font:
            fp = font if os.path.isabs(font) else os.path.join(REPO, font)
            if not os.path.isfile(fp):
                raise FileNotFoundError(f"text {name}: font {font} not found")
            curve.font = bpy.data.fonts.load(fp, check_existing=True)
        curve.body = text
        curve.size = size
        curve.extrude = depth / 2
        curve.resolution_u = 3  # letters stay readable at game distance with a fraction of the triangles
        curve.fill_mode = "BOTH"
        curve.align_x = align
        curve.align_y = "CENTER"
        tmp = bpy.data.objects.new(f"{name}_tmp", curve)
        self.collection.objects.link(tmp)
        dg = bpy.context.evaluated_depsgraph_get()
        dg.update()
        me = bpy.data.meshes.new_from_object(tmp.evaluated_get(dg))
        bpy.data.objects.remove(tmp)
        bpy.data.curves.remove(curve)
        bm = bmesh.new()
        bm.from_mesh(me)
        bpy.data.meshes.remove(me)
        bmesh.ops.remove_doubles(bm, verts=bm.verts, dist=1e-5)
        # the text is built in Blender's XY plane facing +Z: turn it so it faces `facing` (Roblox space)
        out = {"+X": Vector((1, 0, 0)), "-X": Vector((-1, 0, 0)), "+Y": Vector((0, 1, 0)), "-Y": Vector((0, -1, 0)),
               "+Z": Vector((0, 0, 1)), "-Z": Vector((0, 0, -1))}
        if facing not in out or up not in out:
            raise ValueError("text facing/up must be one of +X -X +Y -Y +Z -Z")
        n, upv = out[facing], out[up]
        right = upv.cross(n)
        if on is not None:
            # seated on a measured surface: the footprint from the letters' own extent, the thickness from the curve
            xs, ys = [v.co.x for v in bm.verts], [v.co.y for v in bm.verts]
            cx, cy = (min(xs) + max(xs)) / 2, (min(ys) + max(ys)) / 2
            centre, thick = self.seat(on, tuple(Vector(pos) + right * cx + upv * cy), facing,
                                      size=(max(xs) - min(xs), max(ys) - min(ys)), up=up, raised=depth * 0.75,
                                      sunk=depth * 0.25)
            for v in bm.verts:
                v.co.z *= thick / max(depth, 1e-9)
            pos = tuple(Vector(centre) - right * cx - upv * cy - n * (depth * 0.25))
        basis = Matrix((right, upv, n)).transposed()  # columns: x->right, y->up, z->facing
        bmesh.ops.transform(bm, matrix=basis.to_4x4(), verts=bm.verts)
        bmesh.ops.recalc_face_normals(bm, faces=bm.faces)
        offset = tuple(pos[i] + n[i] * depth * 0.25 for i in range(3))
        obj = self._emit(name, bm, mat, group, offset, (0, 0, 0))
        obj["kit_text"] = size  # the texel check measures letter STROKES (~15% of the size), not the letter height
        obj["kit_facing"] = facing  # the marking check looks for ONE flat host face behind it
        for o in [obj] + self._copies.get(obj.name, []):
            o["kit_marking"] = 1  # text, mirrored copies included: a marking, never a line drawn into wood
        return obj

    def mesh(self, name, verts, faces, mat, pos=(0, 0, 0), rot=(0, 0, 0), group="main", uvs=None):
        """Escape hatch: raw vertices (Roblox local space) + faces (index lists). Must be closed to pass.
        uvs=: a (u, v) per face corner, one list per face in the faces' order — a part that knows its own UV layout
        (rbx_parts.thread: straight strips along its helix). On the high-and-low route its islands are kept as
        given, only scaled and packed with the rest (face attribute kit_uv_given); give the faces outward (their
        normals are not recomputed, so a given island is never turned over)."""
        if uvs is not None and (len(uvs) != len(faces) or any(len(u_) != len(f_) for u_, f_ in zip(uvs, faces))):
            raise ValueError(f"mesh {name}: uvs= needs one (u, v) per corner of every face, in the faces' order")
        bm = bmesh.new()
        if uvs is not None:   # (the layers before the faces: adding a layer afterwards drops their Python handles)
            uvl = bm.loops.layers.uv.new("UVMap")
            given = bm.faces.layers.int.new("kit_uv_given")
        vs = [bm.verts.new(v) for v in verts]
        made = [bm.faces.new([vs[i] for i in f]) for f in faces]
        if uvs is None:
            bmesh.ops.recalc_face_normals(bm, faces=bm.faces)
        else:
            for f_, uv_ in zip(made, uvs):
                for lp, (u_, v_) in zip(f_.loops, uv_):
                    lp[uvl].uv = (float(u_), float(v_))
                f_[given] = 1
        return self._emit(name, bm, mat, group, pos, rot)

    def adaptive_segments(self, radius, unit_scale=None, *, min_segs=8, max_segs=64):
        """Return physical-radius adaptive cylinder segment count via ``retopo_hardsurface.target_cylinder_segments``."""
        import retopo_hardsurface  # noqa: PLC0415

        scale_val = unit_scale if unit_scale is not None else (getattr(self, "v4_unit_scale", None) or "studs")
        segs = int(retopo_hardsurface.target_cylinder_segments(float(radius), unit_scale=scale_val))
        return max(int(min_segs), min(int(max_segs), segs))


# Module-level references to extracted methods and constants
adaptive_segments = PrimitivesMixin.adaptive_segments
repeat = PrimitivesMixin.repeat
_first_place = PrimitivesMixin._first_place
scatter = PrimitivesMixin.scatter
_part_points = PrimitivesMixin._part_points
_deform = PrimitivesMixin._deform
_deformed = PrimitivesMixin._deformed
bend = PrimitivesMixin.bend
twist = PrimitivesMixin.twist
taper = PrimitivesMixin.taper
conform = PrimitivesMixin.conform
_poly = PrimitivesMixin._poly
repair = PrimitivesMixin.repair
_way_keeper = PrimitivesMixin._way_keeper
two_sided = PrimitivesMixin.two_sided
card = PrimitivesMixin.card
lock = PrimitivesMixin.lock
patch = PrimitivesMixin.patch
blob = PrimitivesMixin.blob
inset = PrimitivesMixin.inset
push = PrimitivesMixin.push
loop = PrimitivesMixin.loop
round = PrimitivesMixin.round
smooth = PrimitivesMixin.smooth
_bevel = PrimitivesMixin._bevel
_scaled = PrimitivesMixin._scaled
_edge_round = PrimitivesMixin._edge_round
_bevel_width = PrimitivesMixin._bevel_width
box = PrimitivesMixin.box
wedge = PrimitivesMixin.wedge
extrude = PrimitivesMixin.extrude
carve = PrimitivesMixin.carve
cylinder = PrimitivesMixin.cylinder
sphere = PrimitivesMixin.sphere
loft = PrimitivesMixin.loft
tube = PrimitivesMixin.tube
sweep = PrimitivesMixin.sweep
moulding = PrimitivesMixin.moulding
_face_outline = PrimitivesMixin._face_outline
slab = PrimitivesMixin.slab
seat = PrimitivesMixin.seat
scatter_relief = PrimitivesMixin.scatter_relief
text = PrimitivesMixin.text
mesh = PrimitivesMixin.mesh

__all__ = [
    "PrimitivesMixin",
    "_bevel",
    "_bevel_width",
    "_deform",
    "_deformed",
    "_edge_round",
    "_face_outline",
    "_first_place",
    "_part_points",
    "_poly",
    "_scaled",
    "_way_keeper",
    "adaptive_segments",
    "bend",
    "blob",
    "box",
    "card",
    "carve",
    "conform",
    "cylinder",
    "extrude",
    "inset",
    "lock",
    "loft",
    "loop",
    "mesh",
    "moulding",
    "patch",
    "push",
    "repair",
    "repeat",
    "round",
    "scatter",
    "scatter_relief",
    "seat",
    "slab",
    "smooth",
    "sphere",
    "sweep",
    "taper",
    "text",
    "tube",
    "twist",
    "two_sided",
    "wedge",
]
