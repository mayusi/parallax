"""rbx_bake.py — Cycles texture/cage baking orchestration helpers extracted from rbx.py.

Provides BakeMixin (inherited by rbx.Asset), v3.2 cage-baking delegation helpers
(`build_v32_bake_cage`, `bake_v32_maps`) backed by `bake_cage.py`, and module-level
references to all extracted baking helpers.
Safe to import in both Blender 5.2 and standalone Python 3.11.
"""

import json
import math
import os
import re
import sys
import time
import zlib

_HERE = os.path.dirname(os.path.abspath(__file__))
if _HERE not in sys.path:
    sys.path.insert(0, _HERE)

import rbx_core  # noqa: E402
from rbx_core import (  # noqa: E402, F401
    AO_TRUSTED_MEDIAN,
    BAKE_CACHE,
    BL_FROM_RBX,
    EXPORTS,
    ID_CHANNELS,
    LOW_FLAT_MM,
    LOW_NORMAL_Z_MIN,
    MASK_KEY_POINTS,
    NODE_PATTERNS,
    RAW_SPARE,
    RELAYER_KEYS,
    RELAYER_MATS,
    RENDERS,
    REPO,
    STAMP_CAVITY_DARK,
    TEXTURES,
    Vector,
    _blur,
    _fbm,
    _file_bytes,
    _pattern,
    _rel,
    _scratches,
    bpy,
    calm_normals,
    cycles_device,
    edge_radius_input,
    layer,
    rbx_critic,
    rbx_cutout,
    rbx_layers,
    rbx_mask,
    rbx_paint,
    rbx_pbr,
    rbx_project,
    rbx_stamps,
    rbx_validate,
    rbx_wear,
)


def build_v32_bake_cage(low_obj, high_obj, unit_scale="studs", mm_per_unit=None, **kwargs):
    """Build a non-self-intersecting v3.2 projection cage via `bake_cage.build_bake_cage`."""
    import bake_cage  # noqa: PLC0415

    return bake_cage.build_bake_cage(
        low_obj, high_obj, unit_scale=unit_scale, mm_per_unit=mm_per_unit, **kwargs
    )


def bake_v32_maps(high_obj, low_obj, cage_obj, out_dir, name, **kwargs):
    """Bake synced tangent-space normal/AO/curvature maps via `bake_cage.bake_maps`."""
    import bake_cage  # noqa: PLC0415

    return bake_cage.bake_maps(high_obj, low_obj, cage_obj, out_dir, name, **kwargs)


class BakeMixin:
    """Mixin providing bake-cage computation and Cycles baking orchestration for rbx.Asset."""

    def bake_cage(self, mm, group="main", parts=None):
        """THE BAKE CAGE, SET BY YOU (rbx_bakecage; the high-and-low route, Asset(low=...)): how far above the game
        mesh the rays start that look back for the high's detail. The kit measures one depth for the group; set
        it yourself where that is wrong - deeper where a boss stands proud of its low, shallower in a narrow gap
        where a deep cage reaches the next part and bakes ITS detail on.
            a.bake_cage(2.0, group="face")                  # the whole group, millimetres
            a.bake_cage(3.5, group="face", parts=["Boss"])  # these parts alone; the rest keep the group's
        The build FAILS (`bake_cage`) when a cage you set is under what its high needs (the rays would start
        inside the detail and miss it) and says the depth it needs; one far deeper than it needs warns
        (`bake_cage_deep`). The manifest's low facts carry what you set and what was needed.

        THE FITTED CAGE - what an artist sculpts by hand around a complex part, measured: one part can need a deep
        cage at a boss and a shallow one in a slot beside it, and no one depth does both.
            a.bake_cage("fit")                              # the whole group
            a.bake_cage("fit", group="face", parts=["Body"])  # these parts; the rest keep the group's depth
        Every point of the high lies over a triangle of the low; the cage over it (each corner pushed along its own
        normal, as Blender's bake pushes one depth) must clear it by rbx_bakecage.FIT_MARGIN + FIT_PAD_MM, never
        past GAP_SHARE of the room in front of a corner (a slot's far wall), never stepping under FIT_RATIO of a
        neighbour (a sharp step folds the cage). Points the room stops it short of are said (`bake_cage_pinch`, with
        the part). A part with a depth of its own (a number above) keeps it. Every cage on this route is held by
        `bake_cross` too: texels whose ray, sent as Blender sends it, lands on another surface than the one over
        them (an error where the script set the cage, a warning on the kit's own). The manifest's low facts carry
        the fitted depths (`cage_fit`)."""
        if not self.low_budget:
            raise ValueError("bake_cage: a cage is the high-and-low route's (Asset(low=<triangles>)): this asset "
                             "bakes its own surface, there is no high to reach")
        fit = isinstance(mm, str) and mm == "fit"
        if not fit and (not isinstance(mm, (int, float)) or isinstance(mm, bool) or not 0 < float(mm) <= 50):
            raise ValueError(f'bake_cage: mm={mm!r} - millimetres, over 0 and at most 50, or "fit"')
        spec = self._cage_specs.setdefault(str(group), {"mm": None, "parts": {}, "fit": None})
        if fit:
            if parts is None:
                spec["fit"] = "all"
            elif spec.get("fit") != "all":
                spec["fit"] = sorted(set(spec.get("fit") or []) | {
                    self._part_points(p_, "bake_cage")[0].name for p_ in ([parts] if isinstance(parts, str) else parts)})
            return
        if parts is None:
            spec["mm"] = float(mm)
            return
        for p_ in ([parts] if isinstance(parts, str) else parts):
            spec["parts"][self._part_points(p_, "bake_cage")[0].name] = float(mm)

    def _cage_need(self, src, low, spec, k, extra=()):
        """what the cages a script set must reach: the high's distance over the low, by the low's part nearest
        each of 20,000 points of the high (mm) -> {"group_mm", "need_mm": the parts with no cage of their own,
        "parts": {part: {"mm", "need_mm"}}}"""
        import numpy as np  # noqa: PLC0415
        import rbx_bakecage  # noqa: PLC0415
        import rbx_optimize  # noqa: PLC0415
        from mathutils.bvhtree import BVHTree  # noqa: PLC0415

        me = low.data
        names, attr = list(low.get("kit_parts") or []), me.attributes.get("kit_part")
        # two parts STACKED on one place of the map (identical copies: kit_copies) share one bake - two cages there,
        # the last bake would win silently (card xxp7): refused, by their names
        flat_ = [int(x) for x in (low.get("kit_copies") or [])]
        for q_, p_ in zip(flat_[0::2], flat_[1::2]):
            nq_ = self._part_of(names[q_]) if q_ < len(names) else str(q_)
            np_ = self._part_of(names[p_]) if p_ < len(names) else str(p_)
            fit_ = spec.get("fit")

            def kind_(n_):
                if n_ in spec["parts"]:
                    return spec["parts"][n_]
                return "fit" if fit_ == "all" or (isinstance(fit_, list) and n_ in fit_) else spec["mm"]
            cq_, cp_ = kind_(nq_), kind_(np_)
            if cq_ != cp_:
                raise ValueError(f"bake_cage: {nq_} and {np_} lie on one place of the map (identical parts share "
                                 f"one bake) and were given different cages ({cq_} and {cp_} mm): give them the "
                                 "same cage, or make them differ")
        ids = np.zeros(len(me.polygons), np.int32)
        if attr is not None and len(attr.data) == len(me.polygons):
            attr.data.foreach_get("value", ids)
        mw = low.matrix_world
        tree = BVHTree.FromPolygons([mw @ v.co for v in me.vertices], [tuple(p.vertices) for p in me.polygons])
        d, part = [], []
        pts_ = list(rbx_optimize._surface_points(src, 20000))
        for f_ in extra:   # (a part of the high only - a thread, a dome - stands off the low too)
            pts_ += list(rbx_optimize._surface_points(f_, 5000))
        for p in pts_:
            _loc, _n, idx, dist = tree.find_nearest(p)
            if idx is not None:
                d.append(dist * k)
                part.append(int(ids[idx]))
        base = [n_.split("~")[0] for n_ in names] or [""]
        needs = rbx_bakecage.need(d, part, len(base))
        by = {}
        for i, b in enumerate(base):
            by[b] = max(by.get(b, 0.0), needs[i])
        own = set(spec["parts"])
        rest = [x for x, p_ in zip(d, part) if base[min(p_, len(base) - 1)] not in own]
        return {"group_mm": spec["mm"], "fit": spec.get("fit"),
                "need_mm": round(rbx_bakecage.need(rest, [0] * len(rest), 1)[0], 2),
                "parts": {p_: {"mm": mm_, "need_mm": round(by.get(p_, 0.0), 2)}
                          for p_, mm_ in sorted(spec["parts"].items())}}

    def _cage_depths(self, obj, high=None):
        """each vertex's cage depth (studs) when the group's cage is not one depth - parts with cages of their own
        (a.bake_cage(mm, parts=)), the deepest of the faces that meet at a vertex, and the FITTED cage
        (a.bake_cage("fit"): _cage_fit) -> (V,) array, or None (one depth: the bake's own extrusion). Measured once
        a bake (every pass bakes through the same cage)"""
        import numpy as np  # noqa: PLC0415
        import rbx_bakecage  # noqa: PLC0415
        import rbx_transfer  # noqa: PLC0415

        group = self._cage_now
        spec = self._cage_specs.get(group) if group else None
        if not spec or not (spec["parts"] or spec.get("fit")) or group not in self._low:
            return None
        me = obj.data
        had = self._cage_off.get(group)
        if had is not None and had[0] == len(me.vertices):
            return had[1]
        names, attr = list(obj.get("kit_parts") or []), me.attributes.get("kit_part")
        if attr is None or len(attr.data) != len(me.polygons):
            return None
        k = float(getattr(self, "mm_per_stud", None) or rbx_transfer.MM_PER_STUD)
        ids = np.zeros(len(me.polygons), np.int32)
        attr.data.foreach_get("value", ids)
        face = np.full(len(me.polygons), float(self.floater_depth))
        own = np.zeros(len(me.polygons), bool)
        for part, mm in spec["parts"].items():
            sel = np.isin(ids, [i for i, n_ in enumerate(names) if n_.split("~")[0] == part])
            face[sel] = mm / k
            own |= sel
        fit = spec.get("fit")
        fitted = np.zeros(len(me.polygons), bool)
        if fit and high is not None:
            fitted = ~own if fit == "all" else np.isin(
                ids, [i for i, n_ in enumerate(names) if n_.split("~")[0] in set(fit)]) & ~own
        vert_faces = [[] for _ in range(len(me.vertices))]
        for poly in me.polygons:
            for v in poly.vertices:
                vert_faces[v].append(poly.index)
        off = rbx_bakecage.offsets(vert_faces, np.where(fitted, 0.0, face))
        if fitted.any():   # (where a fitted face meets one with a depth of its own: the deeper of the two)
            fit_mm, facts = self._cage_fit(obj, high, fitted, ids, names, k)
            off = np.maximum(off, fit_mm / k)
            self._low[group]["cage_fit"] = facts
        self._cage_off[group] = (len(me.vertices), off)
        return off

    def _cage_fit(self, obj, high, fitted, ids, names, k):
        """THE FITTED CAGE (rbx_bakecage.fit_solve): every point of the high (20,000) over its nearest triangle of the
        bake's own low; the cage over it - each corner pushed along its OWN normal (the split normal, as Blender's
        bake pushes one depth), the depths shared by the point's place in the triangle - must clear it, never past
        the room in front of a corner (the next surface of this low along that normal: a slot's far wall)
        -> ((V,) mm, 0 where no fitted face meets; facts)"""
        import numpy as np  # noqa: PLC0415
        import rbx_bakecage  # noqa: PLC0415
        import rbx_optimize  # noqa: PLC0415
        from mathutils.bvhtree import BVHTree  # noqa: PLC0415

        me = obj.data
        me.calc_loop_triangles()
        nt = len(me.loop_triangles)
        tv, tl, tp = np.empty(nt * 3, np.int64), np.empty(nt * 3, np.int64), np.empty(nt, np.int64)
        me.loop_triangles.foreach_get("vertices", tv)
        me.loop_triangles.foreach_get("loops", tl)
        me.loop_triangles.foreach_get("polygon_index", tp)
        tv, tl = tv.reshape(-1, 3), tl.reshape(-1, 3)
        co = self._world_points(obj)
        cn = self._world_corner_normals(obj)
        tn = np.cross(co[tv[:, 1]] - co[tv[:, 0]], co[tv[:, 2]] - co[tv[:, 0]])
        tn /= np.maximum(np.linalg.norm(tn, axis=1, keepdims=True), 1e-12)
        fit_t = fitted[tp]
        tree = BVHTree.FromPolygons([Vector(c_) for c_ in co.tolist()], [tuple(t_) for t_ in tv.tolist()])
        qs, locs, tis = [], [], []
        for q in rbx_optimize._surface_points(high, 20000):
            loc, _n, ti, _d = tree.find_nearest(q)
            if ti is not None and fit_t[ti]:
                qs.append(tuple(q))
                locs.append(tuple(loc))
                tis.append(ti)
        nv = len(co)
        on = np.zeros(nv, bool)
        on[tv[fit_t].ravel()] = True
        if not tis:
            return np.zeros(nv), {"vertices": int(on.sum()), "points": 0, "mm": {"min": 0.0, "p50": 0.0, "max": 0.0},
                                  "pinched": 0, "pinched_parts": {}}
        Q, L, T = np.array(qs), np.array(locs), np.array(tis)
        a_, b_, c_ = co[tv[T, 0]], co[tv[T, 1]], co[tv[T, 2]]
        v0, v1, v2 = b_ - a_, c_ - a_, L - a_
        d00, d01, d11 = (v0 * v0).sum(1), (v0 * v1).sum(1), (v1 * v1).sum(1)
        d20, d21 = (v2 * v0).sum(1), (v2 * v1).sum(1)
        den = np.where(np.abs(d00 * d11 - d01 * d01) < 1e-30, 1e-30, d00 * d11 - d01 * d01)
        w1, w2 = (d11 * d20 - d01 * d21) / den, (d00 * d21 - d01 * d20) / den
        place = np.clip(np.stack([1.0 - w1 - w2, w1, w2], axis=1), 0.0, 1.0)
        place /= np.maximum(place.sum(1, keepdims=True), 1e-12)
        side = ((Q - L) * tn[T]).sum(1)
        dist_mm = np.linalg.norm(Q - L, axis=1) * k
        need = np.where(side > 0, rbx_bakecage.FIT_MARGIN * dist_mm + rbx_bakecage.FIT_PAD_MM, rbx_bakecage.FIT_PAD_MM)
        along = (cn[tl[T]] * tn[T][:, None, :]).sum(axis=2)
        # the room in front of each corner: from the corner (a hair into its face), along its own normal
        room = np.full(nv, np.inf)
        far = 50.0 / k
        eps = self._ray_step(co)
        pn = np.empty(len(me.polygons) * 3, np.float64)
        me.polygons.foreach_get("normal", pn)
        pn = pn.reshape(-1, 3) @ np.linalg.inv(np.array(obj.matrix_world, np.float64)[:3, :3])
        pn /= np.maximum(np.linalg.norm(pn, axis=1, keepdims=True), 1e-12)
        for poly in me.polygons:
            if not fitted[poly.index]:
                continue
            cent = co[list(poly.vertices)].mean(axis=0)
            for li in range(poly.loop_start, poly.loop_start + poly.loop_total):
                v = me.loops[li].vertex_index
                # (along the corner's own normal AND its face's: a corner smoothed toward its neighbour face looks
                # over the wall in front of the face - the fin's top corner saw no wall, took 10.66 mm, and its face's
                # rays started past the 2.3 mm gap)
                for dv in (cn[li], pn[poly.index]):
                    n_ = Vector(dv)
                    hit = tree.ray_cast(Vector(co[v] + (cent - co[v]) * 0.01) + n_ * eps, n_, far)
                    if hit[0] is not None:
                        room[v] = min(room[v], (hit[3] + eps) * k)
        cap = rbx_bakecage.GAP_SHARE * room
        # the room ACROSS each fitted face: seven points of every triangle, along the face's normal to the next surface
        grid = np.array([(1 / 3, 1 / 3, 1 / 3), (0.6, 0.2, 0.2), (0.2, 0.6, 0.2), (0.2, 0.2, 0.6),
                         (0.9, 0.05, 0.05), (0.05, 0.9, 0.05), (0.05, 0.05, 0.9)])
        c_corners, c_place, c_along, c_most = [], [], [], []
        for ti in np.flatnonzero(fit_t):
            n_ = Vector(tn[ti])
            for w_ in grid:
                pt = w_ @ co[tv[ti]]
                hit = tree.ray_cast(Vector(pt) + n_ * eps, n_, far)
                if hit[0] is None:
                    continue
                c_corners.append(tv[ti])
                c_place.append(w_)
                c_along.append((cn[tl[ti]] * tn[ti]).sum(axis=1))
                c_most.append(rbx_bakecage.GAP_SHARE * (hit[3] + eps) * k)
        ceiling = (np.array(c_corners), np.array(c_place), np.array(c_along), np.array(c_most)) if c_most else None
        h, _short, cap = rbx_bakecage.fit_solve(tv[T], place, along, need, nv, cap, ceiling=ceiling)
        nbrs = [set() for _ in range(nv)]
        for e in me.edges:
            x_, y_ = e.vertices
            if on[x_] and on[y_]:
                nbrs[x_].add(y_)
                nbrs[y_].add(x_)
        edges = np.array([(x_, y_) for x_, ns_ in enumerate(nbrs) for y_ in ns_ if x_ < y_], int).reshape(-1, 2)
        # (the taper never past the caps the faces tightened, and the room across every face held again after it:
        # review 2026-11-17 - a face held to 0.45 mm went to 4.6 beside an 8 mm need)
        h = np.where(on, rbx_bakecage.hold_down(rbx_bakecage.taper(h, edges, cap), ceiling), 0.0)
        # (pinched: the cage over a point short of where the high itself stands - never of the margin over it: a
        # point lying ON the low at a fin's foot needs no depth, however little room there is)
        unmet = rbx_bakecage.short_of(tv[T], place, along, np.where(side > 0, dist_mm, 0.0), h)
        where = {}
        for ti in T[unmet]:
            part_ = str(names[int(ids[tp[ti]])]) if int(ids[tp[ti]]) < len(names) else ""
            where[part_] = where.get(part_, 0) + 1
        got = h[on]
        return h, {"vertices": int(on.sum()), "points": int(len(T)),
                   "mm": {"min": round(float(got.min()), 2), "p50": round(float(np.median(got)), 2),
                          "max": round(float(got.max()), 2)},
                   "pinched": int(unmet.sum()),
                   "pinched_parts": dict(sorted(where.items(), key=lambda kv: -kv[1]))}

    @staticmethod
    def _ray_step(coords):
        """a step past a face a ray just met, sized to the coordinates (the BVH works in float32: a fixed 1e-5 met the
        same face again 32 times 60 studs out - an exploded bake group's place) -> studs"""
        import numpy as np  # noqa: PLC0415

        big = float(np.abs(np.asarray(coords, np.float64)).max()) if np.size(coords) else 1.0
        return max(1e-6, 16.0 * float(np.spacing(np.float32(big))))

    @staticmethod
    def _world_points(obj):
        """obj's vertices in the world -> (V, 3)"""
        import numpy as np  # noqa: PLC0415

        me = obj.data
        co = np.empty(len(me.vertices) * 3, np.float64)
        me.vertices.foreach_get("co", co)
        m = np.array(obj.matrix_world, np.float64)
        return co.reshape(-1, 3) @ m[:3, :3].T + m[:3, 3]

    @staticmethod
    def _world_corner_normals(obj):
        """obj's corner (split) normals in the world, unit length -> (L, 3): the direction Blender's bake pushes its
        one depth along at each corner (a normal turns by the inverse transpose)"""
        import numpy as np  # noqa: PLC0415

        me = obj.data
        nrm = np.empty(len(me.loops) * 3, np.float64)
        me.corner_normals.foreach_get("vector", nrm)
        m = np.array(obj.matrix_world, np.float64)
        wn = nrm.reshape(-1, 3) @ np.linalg.inv(m[:3, :3])
        return wn / np.maximum(np.linalg.norm(wn, axis=1, keepdims=True), 1e-12)

    def _cage_object(self, obj, high=None):
        """the cage of a group whose cage is not one depth (_cage_depths): every corner of the game mesh pushed along
        its OWN (split) normal by its vertex's depth - one cage vertex a corner, the faces as the low's (same count,
        same order: Blender maps them face by face), so a flat face rises square as Blender's own one-depth push
        does (a cage pushed along the averaged normal lifts a box's corner by 58% of its depth: measured, the 3 mm
        dome baked 2.8-13 deg wrong) -> the object (out of every render; the caller removes it), or None when the
        group's one depth does"""
        import numpy as np  # noqa: PLC0415

        off = self._cage_depths(obj, high)
        if off is None:
            return None
        me = obj.data
        lv = np.empty(len(me.loops), np.int64)
        me.loops.foreach_get("vertex_index", lv)
        world = self._world_points(obj)[lv] + self._world_corner_normals(obj) * off[lv][:, None]
        m = np.array(obj.matrix_world, np.float64)
        local = (world - m[:3, 3]) @ np.linalg.inv(m[:3, :3]).T
        mesh = bpy.data.meshes.new(f"{obj.name}_CAGE")
        mesh.from_pydata(local.tolist(), [], [list(range(p_.loop_start, p_.loop_start + p_.loop_total))
                                              for p_ in me.polygons])
        mesh.update()
        me.calc_loop_triangles()
        mesh.calc_loop_triangles()
        if len(mesh.loop_triangles) == len(me.loop_triangles):
            lt_ = np.empty(len(me.loop_triangles) * 3, np.int64)
            me.loop_triangles.foreach_get("loops", lt_)
            ct_ = np.empty(len(mesh.loop_triangles) * 3, np.int64)
            mesh.loop_triangles.foreach_get("vertices", ct_)
            mismatched = int((np.sort(lt_.reshape(-1, 3), 1) != np.sort(ct_.reshape(-1, 3), 1)).any(1).sum())
        else:
            mismatched = len(me.loop_triangles)
        if mismatched and self._cage_now in self._low:   # (a face the cage splits otherwise than the low: said)
            self._low[self._cage_now]["cage_split_mismatch"] = mismatched
        cage = bpy.data.objects.new(f"{obj.name}_CAGE", mesh)
        cage.matrix_world = obj.matrix_world.copy()
        self.collection.objects.link(cage)
        cage.hide_render = True
        cage["kit_reach"] = float(off.max()) if len(off) else 0.0
        return cage

    def _bake_misses(self, obj, g):
        """THE RAYS THAT FOUND NOTHING (the high-and-low route): from up to 20,000 texels of the finished game
        mesh a ray is sent as the bake sent it - from the cage, inward, as far as the bake looks - at the group's
        high. Those that meet nothing are texels the bake left black or filled from a neighbour.
        -> (facts or None, checks): an error where the script set the cage (a.bake_cage), a warning otherwise"""
        import numpy as np  # noqa: PLC0415
        import rbx_bakecage  # noqa: PLC0415
        import rbx_transfer  # noqa: PLC0415
        from mathutils.bvhtree import BVHTree  # noqa: PLC0415

        # (the group's high, kept past its bake for <name>_high.blend: _low_keep)
        src = next((o for o in getattr(self, "_low_keep", []) if o.name == f"{obj.name}_SRC"), None)
        low = self._low.get(g)
        me = obj.data
        if src is None or not low or self.optimize_of or not me.uv_layers or not len(src.data.polygons):
            return None, []
        k = float(getattr(self, "mm_per_stud", None) or rbx_transfer.MM_PER_STUD)
        me.calc_loop_triangles()
        nt = len(me.loop_triangles)
        uv = np.empty(len(me.loops) * 2, np.float64)
        me.uv_layers.active.data.foreach_get("uv", uv)
        tri, tv = np.empty(nt * 3, np.int64), np.empty(nt * 3, np.int64)
        me.loop_triangles.foreach_get("loops", tri)
        me.loop_triangles.foreach_get("vertices", tv)
        co = np.empty(len(me.vertices) * 3, np.float64)
        me.vertices.foreach_get("co", co)
        m = np.array(obj.matrix_world, np.float64)
        co = co.reshape(-1, 3) @ m[:3, :3].T + m[:3, 3]
        tex = int(self._map_px.get(g) or self.group_tex.get(g, self.tex) or self.tex)
        _rows, _cols, pts = rbx_cutout.texels(uv.reshape(-1, 2)[tri.reshape(-1, 3)], co[tv.reshape(-1, 3)], tex)
        if not len(pts):
            return None, []
        if len(pts) > 20000:
            pts = pts[np.random.default_rng(7).choice(len(pts), 20000, replace=False)]
        names, attr = list(obj.get("kit_parts") or []), me.attributes.get("kit_part")
        ids = np.zeros(len(me.polygons), np.int32)
        if attr is not None and len(attr.data) == len(me.polygons):
            attr.data.foreach_get("value", ids)
        depth = np.full(max(len(names), 1), float(low.get("cage_mm") or 0.0) / k)
        for part, v_ in ((low.get("cage_set") or {}).get("parts") or {}).items():
            for i, n_ in enumerate(names):
                if n_.split("~")[0] == part:
                    depth[i] = v_["mm"] / k
        # (a fitted cage: each face's own depth, its corners' mean - the bake's target has this mesh's vertices)
        had = self._cage_off.get(g) if (low.get("cage_set") or {}).get("fit") else None
        vdepth = had[1] if had is not None and had[0] == len(me.vertices) else None
        mw = obj.matrix_world
        near = BVHTree.FromPolygons([mw @ v.co for v in me.vertices], [tuple(p.vertices) for p in me.polygons])
        sw = src.matrix_world
        high = BVHTree.FromPolygons([sw @ v.co for v in src.data.vertices],
                                    [tuple(p.vertices) for p in src.data.polygons])
        missed = np.zeros(max(len(names), 1), np.int64)
        asked = np.zeros(max(len(names), 1), np.int64)
        for p in pts:
            _loc, n, idx, _d = near.find_nearest(Vector(p))
            if idx is None:
                continue
            part = min(int(ids[idx]), len(depth) - 1)
            c = float(depth[part]) if vdepth is None else float(vdepth[list(me.polygons[idx].vertices)].mean())
            asked[part] += 1
            # (as the bake: from the cage inward, as far as it looks - 2.5 cages from the ray's start; a hair
            # above, for a high lying ON the cage)
            if high.ray_cast(Vector(p) + n * (c * 1.001), -n, c * 2.5)[0] is None:
                missed[part] += 1
        total = int(asked.sum())
        if not total:
            return None, []
        share = float(missed.sum()) / total
        order = [i for i in np.argsort(-missed) if missed[i]]
        where = [str(names[i]) for i in order if i < len(names)]
        facts = {"missed": round(share, 4), "asked": total,
                 "parts": {str(names[i]): round(float(missed[i]) / max(int(asked[i]), 1), 4)
                           for i in order if i < len(names)}}
        said = rbx_bakecage.miss_problem(g, share, where)
        return facts, [rbx_validate._check(
            "bake_misses", said is None, f"{share:.1%} of {total} texels asked", f"<= {rbx_bakecage.MISSES:.0%}",
            said or "", "error" if low.get("cage_set") else "warn")]

    def _cage_probe(self, obj, high, group):
        """THE WRONG SURFACE (rbx_bakecage.column_truth / bake_hit; any cage on the high-and-low route): up to 20,000
        texels of the bake's own low, each ray as Blender's bake sends it - from one depth out along the texel's own
        (split) normal, or from the cage's point over it - toward the texel. Along that line every crossing of the
        bake's own high is found; the bake's pick (the first face met from the front, as far as it looks) against the
        surface over the texel (the face nearest it and any body sitting on that). -> facts, or None"""
        import numpy as np  # noqa: PLC0415
        import rbx_bakecage  # noqa: PLC0415
        import rbx_cutout  # noqa: PLC0415
        import rbx_transfer  # noqa: PLC0415
        from mathutils.bvhtree import BVHTree  # noqa: PLC0415

        me = obj.data
        if high is None or not me.uv_layers or not len(high.data.polygons):
            return None
        k = float(getattr(self, "mm_per_stud", None) or rbx_transfer.MM_PER_STUD)
        me.calc_loop_triangles()
        nt = len(me.loop_triangles)
        uv = np.empty(len(me.loops) * 2, np.float64)
        me.uv_layers.active.data.foreach_get("uv", uv)
        tl, tv, tp = np.empty(nt * 3, np.int64), np.empty(nt * 3, np.int64), np.empty(nt, np.int64)
        me.loop_triangles.foreach_get("loops", tl)
        me.loop_triangles.foreach_get("vertices", tv)
        me.loop_triangles.foreach_get("polygon_index", tp)
        tl, tv = tl.reshape(-1, 3), tv.reshape(-1, 3)
        co = self._world_points(obj)
        cn = self._world_corner_normals(obj)
        per = self._cage_depths(obj, high)
        if per is None:   # (one depth: from the texel out along its own split normal, that far - unit length over it)
            start = None
            reach = float(self.floater_depth) * 2.5
        else:             # (a cage object: from the cage's point over the texel)
            start = co[tv] + cn[tl] * per[tv][..., None]
            reach = max(float(self.floater_depth), float(per.max())) * 2.5
        names, attr = list(obj.get("kit_parts") or []), me.attributes.get("kit_part")
        ids = np.zeros(len(me.polygons), np.int32)
        if attr is not None and len(attr.data) == len(me.polygons):
            attr.data.foreach_get("value", ids)
        # (texel places at no more than 1024 a side: 20,000 of them are sampled - a 4096 map's ten million are not
        # needed to pick them, and cost gigabytes)
        tex = min(int(self._map_px.get(group) or self.group_tex.get(group, self.tex) or self.tex), 1024)
        uvt = uv.reshape(-1, 2)[tl]
        tag = np.zeros((nt, 3, 3))
        tag[:, :, 0] = ids[tp][:, None]
        _r, _c, pts = rbx_cutout.texels(uvt, co[tv], tex)
        if start is None:
            _r, _c, nrm_ = rbx_cutout.texels(uvt, cn[tl], tex)
            nrm_ /= np.maximum(np.linalg.norm(nrm_, axis=1, keepdims=True), 1e-12)
            starts = pts + nrm_ * float(self.floater_depth)
        else:
            _r, _c, starts = rbx_cutout.texels(uvt, start, tex)
        _r, _c, part = rbx_cutout.texels(uvt, tag, tex)
        if not len(pts):
            return None
        if len(pts) > 20000:
            pick = np.random.default_rng(7).choice(len(pts), 20000, replace=False)
            pts, starts, part = pts[pick], starts[pick], part[pick]
        part = np.clip(np.rint(part[:, 0]).astype(np.int64), 0, max(len(names), 1) - 1)
        hw = high.matrix_world
        tree = BVHTree.FromPolygons([hw @ v.co for v in high.data.vertices],
                                    [tuple(p_.vertices) for p_ in high.data.polygons])
        # (4) a face of a part of the high ONLY (kit_floater 1 on its points): baked onto the surface under it
        fl_attr = high.data.attributes.get("kit_floater")
        sits_face = np.zeros(len(high.data.polygons), bool)
        if fl_attr is not None and fl_attr.domain == "POINT" and len(fl_attr.data) == len(high.data.vertices):
            fv = np.zeros(len(high.data.vertices), np.float32)
            fl_attr.data.foreach_get("value", fv)
            first = np.empty(len(high.data.polygons), np.int64)
            high.data.polygons.foreach_get("loop_start", first)
            lv = np.empty(len(high.data.loops), np.int64)
            high.data.loops.foreach_get("vertex_index", lv)
            sits_face = fv[lv[first]] > 0.5
        above = max(reach, 5.0 / k)   # (the surface over a texel may stand past where a shallow cage starts)
        eps = self._ray_step(np.vstack([co, np.array([tuple(hw @ v.co) for v in high.data.vertices[:1]])]))
        n_parts = max(len(names), 1)
        asked, bad = np.zeros(n_parts, np.int64), np.zeros(n_parts, np.int64)
        at = []   # (where: a few of the wrong texels, [x, y, z] mm in the model + the mm out the ray landed and should have)
        for p_, s_, i_ in zip(pts, starts, part):
            d_ = s_ - p_
            t_from = float(np.linalg.norm(d_))
            if t_from < 1e-9:
                continue
            u = d_ / t_from
            uv_ = Vector(u)
            lo_, span = t_from - reach - eps, reach + above + 2 * eps
            o_ = Vector(p_ + u * lo_)
            ts, outs, sits, gone = [], [], [], 0.0
            for _ in range(32):   # (every crossing along the line: one cast sees one face; step past it)
                loc, nrm, idx_, dist = tree.ray_cast(o_, uv_, span - gone)
                if loc is None:
                    break
                ts.append(lo_ + gone + dist)
                outs.append(float(nrm.dot(uv_)) > 0.0)
                sits.append(bool(sits_face[idx_]) if idx_ is not None and idx_ < len(sits_face) else False)
                gone += dist + eps
                o_ = loc + uv_ * eps
                if gone >= span:
                    break
            if not ts:
                continue
            # (does the line start in solid material: the first face behind its start is one it would leave by)
            back = tree.ray_cast(Vector(p_ + u * lo_), -uv_, 50.0 / k)
            inside = back[0] is not None and float(back[1].dot(-uv_)) > 0.0
            order_ = np.argsort(np.array(ts), kind="stable")
            tmm, outs = rbx_bakecage.repair_column(np.array(ts) * k, outs, inside)
            sits_ = np.zeros(len(tmm), bool)   # (repair_column only ever adds a host face: sits stays False there)
            sits_[np.searchsorted(tmm, np.array(ts)[order_] * k, side="right") - 1] = np.array(sits, bool)[order_]
            truth = rbx_bakecage.column_truth(tmm, outs, sits=sits_)
            hit = rbx_bakecage.bake_hit(tmm, outs, t_from * k, reach * k)
            if truth is None or hit is None:
                continue
            asked[i_] += 1
            if rbx_bakecage.wrong(truth, hit):
                bad[i_] += 1
                if len(at) < 400:
                    at.append([round(float(c_) * k, 1) for c_ in p_] + [round(hit, 2), round(truth, 2)])
        total = int(asked.sum())
        if not total:
            return None
        order = [i for i in np.argsort(-bad) if bad[i]]
        return {"crossed": round(float(bad.sum()) / total, 4), "asked": total, "at": at[::max(1, len(at) // 8)][:8],
                "parts": {str(names[i]): round(float(bad[i]) / max(int(asked[i]), 1), 4)
                          for i in order if i < len(names)},
                "by_part": {str(names[i]).split("~")[0]: [int(bad[i]), int(asked[i])]
                            for i in range(min(len(names), n_parts)) if asked[i]}}

    def _cross_checks(self, g):
        """RAYS THAT STARTED INSIDE THE HIGH (`bake_cross`: an error where the script set the cage, a warning on the
        kit's own) and A FITTED CAGE PINCHED by the room in front of it (`bake_cage_pinch`, a warning: the misses
        it causes are held by `bake_misses`)"""
        import rbx_bakecage  # noqa: PLC0415

        low = self._low.get(g) or {}
        out = []
        cross = low.get("bake_cross")
        if cross and not self.geo:
            # (an error on the parts whose depth the script set - the group's depth or "fit" for it: all; parts=:
            # those - a warning on the rest, which kept the kit's own: review 2026-11-17)
            spec = self._cage_specs.get(g) or {}
            whole = spec.get("mm") is not None or spec.get("fit") == "all"
            named = set(spec.get("parts") or {}) | set(spec.get("fit") if isinstance(spec.get("fit"), list) else [])
            by = cross.get("by_part") or {}
            set_ = [v_ for p_, v_ in by.items() if whole or p_ in named] if low.get("cage_set") else []
            rest = [v_ for p_, v_ in by.items() if not (low.get("cage_set") and (whole or p_ in named))]
            for sev_, rows_ in (("error", set_), ("warn", rest)):
                if not rows_ and not (sev_ == "warn" and not by):
                    continue
                bad_, asked_ = (sum(r_[0] for r_ in rows_), sum(r_[1] for r_ in rows_)) if by else \
                    (round(cross["crossed"] * cross["asked"]), cross["asked"])
                share_ = bad_ / max(asked_, 1)
                where_ = [p_ for p_ in cross["parts"] if not by or (p_.split("~")[0] in by and
                                                                  ((whole or p_.split("~")[0] in named) ==
                                                                   (sev_ == "error")))]
                said = rbx_bakecage.cross_problem(g, share_, where_)
                out.append(rbx_validate._check(
                    "bake_cross", said is None, f"{share_:.1%} of {asked_} texels" + (
                        " (the parts whose cage the script set)" if sev_ == "error" else ""),
                    f"<= {rbx_bakecage.CROSS:.0%}", said or "", sev_))
        if low.get("cage_split_mismatch"):   # (a cage face split otherwise than the low's: Blender pairs them by triangle)
            out.append(rbx_validate._check(
                "bake_cage_split", False, f"{low['cage_split_mismatch']} triangles", "0",
                f"{g}: the cage splits {low['cage_split_mismatch']} faces otherwise than the game mesh (an n-gon or a quad "
                "bent by uneven depths) - the bake pairs them by triangle and casts those texels from the wrong "
                "place: give that part one depth (a.bake_cage(mm, parts=[...])) - its faces then rise flat", "warn"))
        fit = low.get("cage_fit")
        if fit:
            said = rbx_bakecage.pinch_problem(g, fit["pinched"], fit["points"], list(fit["pinched_parts"]))
            out.append(rbx_validate._check(
                "bake_cage_pinch", said is None, f"{fit['pinched']} of {fit['points']} points of the high", "0",
                said or "", "warn"))
        return out

    def _cage_checks(self, g, held):
        """A CAGE THE SCRIPT SET, HELD: never under what its high needs (error), said when far deeper (warn)"""
        import rbx_bakecage  # noqa: PLC0415

        asked = ([(f'group "{g}"', held["group_mm"], held["need_mm"])] if held["group_mm"] is not None else []) + \
            [(p_, v_["mm"], v_["need_mm"]) for p_, v_ in held["parts"].items()]
        under = [s_ for s_ in (rbx_bakecage.problem(*a_) for a_ in asked) if s_]
        deep = [s_ for s_ in (rbx_bakecage.deep(*a_) for a_ in asked) if s_]
        value = ", ".join(f"{n_} {mm_:g} mm (needs {need_:.2f})" for n_, mm_, need_ in asked)
        return [rbx_validate._check("bake_cage", not under, value, "every cage at least what its high needs",
                                    "; ".join(under[:3])),
                rbx_validate._check("bake_cage_deep", not deep, value,
                                    f"<= {rbx_bakecage.TOO_DEEP:g}x its need", "; ".join(deep[:3]), "warn")]

    def _bake_pass(self, obj, img, kind, samples, setup, key=None):
        """One Cycles bake of every material on obj into img. setup(nt, bsdf, out, mat) -> (nodes to remove, relink).
        (Use `mat.name`, never the node tree's id_data: a material's node tree is its own ID, "Shader Nodetree".)
        key: this pass's name in the group's kept passes (_raw_open); without one, its place among the unnamed
        passes. A pass the kept file holds at this size is READ from it - nothing is baked."""
        import numpy as _np  # noqa: PLC0415

        raw = self._raw
        if raw is not None:
            if key is None:
                raw["n"] += 1
                key = f"{kind}#{raw['n']}"
            kept = raw["play"].get(key)
            if kept is not None and kept.shape == (img.size[1], img.size[0], 4) and kept.dtype == _np.uint8 \
                    and not img.is_float:
                t0 = time.time()
                img.pixels.foreach_set((kept.astype(_np.float32) / 255.0).ravel())
                raw["rec"][key] = kept
                raw["kept"].append(key)
                self._lap("bake:kept", t0)
                return
        self.scene.cycles.samples = samples
        cleanup = []
        high = getattr(self, "_high", None)
        # bake groups: the exploded copy of the low (same UVs, same maps) takes the rays — from the exploded high only
        # (a.texture_from bakes from its painted mesh, which lies on the REAL low: the moved parts would miss it)
        if high is not None and getattr(self, "_bake_target", None) is not None and high is getattr(self, "_bake_high", None):
            obj = self._bake_target
        mats = list(obj.data.materials)
        if high is not None:
            mats += [m for m in high.data.materials if m not in mats]
        for mat in mats:
            nt = mat.node_tree
            bsdf = nt.nodes.get("Principled BSDF")
            out = nt.nodes.get("Material Output")
            extra, relink = setup(nt, bsdf, out, mat)
            node = nt.nodes.new("ShaderNodeTexImage")
            node.image = img
            nt.nodes.active = node
            cleanup.append((nt, extra + [node], relink))
        # bake groups (the exploded high): every position a mask reads (Geometry > Position, Texture Coordinate >
        # Object: wood, scans, stamps, contacts, dirt height, the vary noise) is the part's TRUE place, kit_pos — the
        # move apart must never show in a map. Put back right after the bake
        moved_links = []
        if high is not None and getattr(self, "_bake_target", None) is obj and high.data.attributes.get("kit_pos"):
            for mat in mats:
                nt = mat.node_tree
                pos_node = None
                for link in list(nt.links):
                    fn, fs = link.from_node, link.from_socket
                    if (fn.type == "NEW_GEOMETRY" and fs.name == "Position") or (fn.type == "TEX_COORD" and fs.name == "Object"):
                        if pos_node is None:
                            pos_node = nt.nodes.new("ShaderNodeAttribute")
                            pos_node.attribute_type = "GEOMETRY"
                            pos_node.attribute_name = "kit_pos"
                        to = link.to_socket
                        nt.links.remove(link)
                        nt.links.new(pos_node.outputs["Vector"], to)
                        moved_links.append((nt, fs, to, pos_node))
        self._select_only(obj)
        extra = {}
        cage_ob = None
        if high is not None:
            # high-to-low: rays leave a cage `floater_depth` above the low surface and land on the floaters (or the
            # low surface's own copy where there are none)
            high.select_set(True)
            bpy.context.view_layer.objects.active = obj
            extra = dict(use_selected_to_active=True, cage_extrusion=self.floater_depth, max_ray_distance=self.floater_depth * 2.5)
            cage_ob = self._cage_object(obj, high)
            g_ = self._cage_now
            if kind == "NORMAL" and self.low_budget and g_ in self._low and "bake_cross" not in self._low[g_] \
                    and not self.optimize_of:   # (once a group: every pass bakes through the same cage)
                t_probe = time.time()
                self._low[g_]["bake_cross"] = self._cage_probe(obj, high, g_)
                self._lap("bake:cross_probe", t_probe)
            if cage_ob is not None:   # (a.bake_cage(parts=): a cage of its own shape, deeper where the script said)
                extra.update(use_cage=True, cage_object=cage_ob.name,
                             max_ray_distance=max(self.floater_depth, cage_ob["kit_reach"]) * 2.5)
                self._select_only(obj)
                high.select_set(True)
                bpy.context.view_layer.objects.active = obj
        t0 = time.time()
        # only AO looks past this object (every other part is an occluder: contact shadows). An EMIT or NORMAL pass
        # reads obj (+ its _HIGH) alone — the Bevel node intersects its own object only — so every other part leaves
        # the Cycles scene for it: same pixels, without re-syncing ~100 objects per pass (most of a 1-sample pass)
        dev = self.scene.cycles.device
        if kind == "EMIT":  # a 1-sample emission pass is faster on the CPU (measured: 0.82 vs 0.92 s at 2048, 0.29 vs 0.41 at 1024)
            self.scene.cycles.device = "CPU"
        alone = []
        if kind != "AO":
            keep = {obj.name} | ({high.name} if high is not None else set())
            for o in self.scene.objects:
                if o.type == "MESH" and not o.hide_render and o.name not in keep:
                    o.hide_render = True
                    alone.append(o)
        try:
            if kind == "NORMAL":
                # THE CONVENTION Roblox reads, told to the bake itself (never left to a default): tangent space,
                # red +X, green +Y (OpenGL), blue +Z - what the manifest's normal_convention says
                bk_ = self.scene.render.bake
                bk_.normal_r, bk_.normal_g, bk_.normal_b = "POS_X", "POS_Y", "POS_Z"
                bpy.ops.object.bake(type="NORMAL", normal_space="TANGENT", **extra)
            else:
                bpy.ops.object.bake(type=kind, **extra)
        finally:
            if cage_ob is not None:
                gone_ = cage_ob.data
                bpy.data.objects.remove(cage_ob)
                bpy.data.meshes.remove(gone_)
            for o in alone:
                o.hide_render = False
            self.scene.cycles.device = dev
            nodes_ = []
            for nt, fs, to, pos_node in moved_links:   # (the true-place links back as they were, then each node once)
                nt.links.new(fs, to)
                if not any(pos_node is n_ for _t, n_ in nodes_):
                    nodes_.append((nt, pos_node))
            for nt, pos_node in nodes_:
                nt.nodes.remove(pos_node)
        self._lap(f"bake:{kind.lower()}", t0)
        for nt, nodes, relink in cleanup:
            if relink:
                nt.links.new(*relink)
            for n in nodes:
                nt.nodes.remove(n)
        if raw is not None and not img.is_float:
            # the pass as it was baked, kept for the next build (the bytes of a byte image: exact). A FLOAT pass (a
            # projection's helper bakes: positions and normals, a GB at 4096) is never kept: baked each time
            buf = _np.empty(len(img.pixels), _np.float32)
            img.pixels.foreach_get(buf)
            raw["rec"][key] = _np.rint(buf.reshape(img.size[1], img.size[0], 4) * 255.0).astype(_np.uint8)
            raw["baked"].append(key)

    def _raw_open(self, obj, group):
        """THE PASSES KEPT: open this group's record before it is unwrapped and baked. When its last bake's passes
        were made from the same shape, UVs-to-be, map size, code and materials - all but the wear NUMBERS
        (RELAYER_KEYS) - their UVs are put on obj and the passes are ready for _bake_pass to read.
        -> True when the kept UVs are on obj (no unwrap). Never for a game version (its maps are transferred), the
        high-and-low route (its copies and exploded bake) or a generated mesh's own atlas."""
        import hashlib

        import numpy as _np  # noqa: PLC0415

        self._raw = None
        me = obj.data
        if self.optimize_of or self.low_budget or "gen_uv" in me.uv_layers or os.environ.get("KIT_RELAYER", "1") == "0" \
                or len(self._group_mats(obj, group)) > RELAYER_MATS:
            return False
        parts = self._bake_parts(obj, group, raw=True)
        sig = hashlib.sha1()
        self._mesh_sig(sig, obj)   # (the mesh corner for corner: the kept UVs are one pair a corner)
        raw = self._raw = {"key": hashlib.sha1(json.dumps(parts, sort_keys=True).encode()).hexdigest()[:20],
                           "sig": sig.hexdigest()[:20], "path": os.path.join(BAKE_CACHE, f"{obj.name}.passes.npz"),
                           "play": {}, "rec": {}, "n": 0, "kept": [], "baked": [], "was": set()}
        if self.rebake:
            return False
        if not os.path.isfile(raw["path"]):
            return False
        try:
            with _np.load(raw["path"], allow_pickle=False) as z:
                meta = json.loads(str(z["meta"]))
                if meta.get("key") != raw["key"]:
                    return False
                if meta.get("sig") != raw["sig"]:
                    # (the same model by its parts, but its mesh came out in another order - Blender's booleans do
                    # that between two builds: the kept UVs are one pair a corner and fit only the order they had)
                    raw["miss"] = "its kept passes do not fit this build's mesh (its corners came out in another order)"
                    return False
                uv = _np.asarray(z["uv"], _np.float32)
                play = {k[5:]: z[k] for k in z.files if k.startswith("pass:")}
        except Exception as e:  # noqa: BLE001 (a file cut short, a zip that does not open: a miss, never a lost build)
            raw["miss"] = f"its kept passes could not be read ({type(e).__name__}): baked again"
            return False
        if uv.shape != (len(me.loops) * 2,) or not play:
            return False
        layer = me.uv_layers.get(meta.get("layer") or "UVMap") or me.uv_layers.new(name=meta.get("layer") or "UVMap")
        me.uv_layers.active = layer
        layer.active_render = True
        layer.data.foreach_set("uv", uv)
        me.update()
        raw["play"], raw["was"] = play, set(play)
        if meta.get("uv_pack"):   # (how these UVs were unwrapped and packed, when the passes were baked)
            self._uv_pack[group] = meta["uv_pack"]
        if meta.get("uv_charts"):
            self._uv_charts[obj.name] = meta["uv_charts"]
        return True

    def _group_mats(self, obj, group):
        """the names of every material a group's passes can show: its own and its floaters' (sorted: a material's
        place in this list is its coverage channel)"""
        mine = [o for o, g in self._floater_parts if g == group]
        return sorted({m_.name for o in [obj, *mine] for m_ in o.data.materials if m_})

    def _raw_uv(self, obj, group):
        """the UVs the passes are about to be baked on (or were), noted for the record"""
        import numpy as _np  # noqa: PLC0415

        raw = self._raw
        layer = obj.data.uv_layers.active
        if raw is None or layer is None:
            self._raw = None
            return
        uv = _np.empty(len(obj.data.loops) * 2, _np.float32)
        layer.data.foreach_get("uv", uv)
        raw["uv"], raw["layer"] = uv, layer.name
        raw["facts"] = {"uv_pack": self._uv_pack.get(group), "uv_charts": self._uv_charts.get(obj.name)}

    def _raw_close(self, obj, group):
        """write the group's record when this bake made a pass the file did not hold (each array deflated fast: the
        masks are flat, a 2048 group's passes are a few MB); a record that cannot be written costs the next build
        its Cycles time, never this one"""
        import zipfile

        import numpy as _np  # noqa: PLC0415

        raw, self._raw = self._raw, None
        if raw is None or not raw["rec"] or (not raw["baked"] and set(raw["rec"]) <= raw["was"]):
            return   # (nothing new: the file holds all of it - and what this build did not read stays there)
        # a pass the file held and this build did not read is CARRIED OVER (the same model, the same passes: a
        # layer or a dust taken out and put back bakes nothing again) - the newest RAW_SPARE of them
        spare_ = [k for k in raw["play"] if k not in raw["rec"]][-RAW_SPARE:]
        raw["rec"] = {**{k: raw["play"][k] for k in spare_}, **raw["rec"]}
        t0 = time.time()
        try:
            tmp = f"{raw['path']}.{os.getpid()}.tmp"   # (its own name: two builds of one asset never share it)
            os.makedirs(BAKE_CACHE, exist_ok=True)
            meta = {"key": raw["key"], "sig": raw["sig"], "layer": raw["layer"], **raw["facts"]}
            with zipfile.ZipFile(tmp, "w", zipfile.ZIP_DEFLATED, compresslevel=1) as zf:
                for name, arr in [("meta", _np.array(json.dumps(meta))), ("uv", raw["uv"]),
                                  *((f"pass:{k}", a) for k, a in raw["rec"].items())]:
                    with zf.open(name + ".npy", "w", force_zip64=True) as fh:
                        _np.lib.format.write_array(fh, _np.asanyarray(arr), allow_pickle=False)
            os.replace(tmp, raw["path"])
        except Exception as e:  # noqa: BLE001
            self._cache_warnings.append(f"{obj.name}: its passes were not kept ({e})")
        self._lap("bake:keep", t0)

    def _make_high(self, obj, group):
        """low copy + this group's floaters joined into one object (the bake source), or None."""
        mine = [o for o, g in self._floater_parts if g == group]
        src = (getattr(self, "_opt_high", None) or {}).get(group)  # kit optimize: the master's full detail
        low_ = (getattr(self, "_low", None) or {}).get(group)
        parts_ = [str(n) for n in (obj.get("kit_parts") or [])]
        highs_ = [o for o, g in self._high_parts if g == group]
        if (src is not None and not mine and self.low_budget and low_ is not None
                and (low_.get("silhouette_mm") or {}).get("max_mm", 1e9) <= LOW_FLAT_MM
                and len(parts_) == 1 and len(highs_) == 1 and parts_[0] in (getattr(self, "_midpoly", None) or set())
                and self._hard_edges_match(obj, 0, highs_[0])):
            # the high-and-low route, a one-part group whose low carries its high (_flat_parts' three tests): it bakes
            # from its own surface - a flat normal map, no seam lines (rework 6ebz)
            low_["flat_parts"] = parts_
            return None
        if not mine and src is None:
            return None
        copies = []
        base = (src or obj).copy()
        base.data = (src or obj).data.copy()
        base.hide_render = False   # (the high-and-low route keeps its source out of renders: the bake's copy is seen)
        self.collection.objects.link(base)
        copies.append(base)
        for f in mine:
            c = f.copy()
            c.data = f.data.copy()
            self.collection.objects.link(c)
            copies.append(c)
        self._wood_attrs(copies[1:])  # (the low's copy already has its grain from the join)
        # mark which surface is a floater (1) and which is the low's own copy (0): the coverage mask
        for c in copies:
            attr = c.data.attributes.new("kit_floater", "FLOAT", "POINT")
            attr.data.foreach_set("value", [0.0 if c is base else 1.0] * len(c.data.vertices))
        brep = bool(src is not None and src.get("kit_brep_normals"))
        if brep:   # (the CAD high keeps the B-rep's own normals: its floaters smoothed alone, before the join)
            self._smooth_pieces(copies[1:])
        bpy.ops.object.select_all(action="DESELECT")
        for c in copies:
            c.select_set(True)
        bpy.context.view_layer.objects.active = base
        bpy.ops.object.join()
        high = bpy.context.view_layer.objects.active
        high.name = f"{obj.name}_HIGH"
        # every floater faces OUT: a flipped cap triangle is hit from behind, its AO rays go into the surface and
        # bake a black triangle (seen on a plate) — recalculate per island before baking
        bpy.ops.object.mode_set(mode="EDIT")
        bpy.ops.mesh.select_all(action="SELECT")
        bpy.ops.mesh.normals_make_consistent(inside=False)
        bpy.ops.object.mode_set(mode="OBJECT")
        if not brep:
            # sharp floater edges stay sharp (smooth shading across a plate's corner smears its normals diagonally)
            bpy.ops.object.shade_smooth_by_angle(angle=math.radians(30))
            if src is not None and self.low_budget and group in self._low:   # a one-part group's CAD high
                self._weighted_high(high)
        return high

    def _bake(self, obj, group="main"):
        """bake obj's maps (it is joined + unwrapped), then remember the result for the next build (bake cache)"""
        tex, depth = self.tex, self.floater_depth
        self.tex = self.group_tex.get(group, tex)
        # kit optimize: the cage must reach the master's surface wherever the cut moved it (1.5x its 99th percentile)
        cage = (getattr(self, "_opt_cage", None) or {}).get(group, 0.0)
        # the high-and-low route: the cage is what this group's high needs (measured), never the floaters' 0.08-stud
        # default — a cage that deep lets a ray from the hub land on a spoke's high above it
        self.floater_depth = cage if (self.low_budget and group in self._low and cage) else max(depth, cage)
        self._cage_now = group
        self._cage_off.pop(group, None)   # (measured again for this bake's low)
        try:
            if self.optimize_of and group in (getattr(self, "_opt_high", None) or {}):
                # kit optimize: the master's own baked maps, transferred (rbx_transfer) — never the material again
                import rbx_transfer  # noqa: PLC0415

                self._high = None
                out = rbx_transfer.bake(self, obj, group, self._opt_cage[group], exports=EXPORTS, textures=TEXTURES,
                                        repo=REPO, rel=_rel, cycles_device=cycles_device)
                self._bake_record(obj, group, out)
                self._bake_stats["baked"] += 1
                return out
            # UVs by part: a copy laid on its original's place leaves the map while the group bakes (else every
            # copy's own rays write the shared texels again, each a little differently: seams inside one island)
            off = self._copies_off_map(obj, 10.0)
            pair = self._exploded(obj, group) if (self.low_budget and group in self._low) else None
            if pair is not None:   # bake groups: every part from its own high (the occlusion still sees them together)
                self._bake_target, self._high = pair
                self._bake_high = self._high
            else:
                self._high = self._make_high(obj, group)
            self._bake_group = group
            shy_ = self._fracture_hide(obj, group)
            try:
                out = self._bake_inner(obj, group)
            finally:
                for o_ in shy_:
                    o_.hide_render = False
            if off:
                self._copies_off_map(obj, -10.0)
                off = False
            self._bake_record(obj, group, out)
            self._bake_stats["baked"] += 1
            return out
        finally:
            if locals().get("off"):   # (a bake that failed half way: the copies' UVs back on the map)
                self._copies_off_map(obj, -10.0)
            self.tex, self.floater_depth = tex, depth
            if self._high is not None:
                bpy.data.objects.remove(self._high)
            self._high = None
            if getattr(self, "_bake_target", None) is not None:
                bpy.data.objects.remove(self._bake_target)
            self._bake_target = self._bake_high = None

    @staticmethod
    def _mesh_sig(h, o, shading=False):
        """o's exact geometry in world space -> sha1 h (+ its UVs and shading normals when shading)"""
        import numpy as np

        me = o.data
        nv, nl, npo = len(me.vertices), len(me.loops), len(me.polygons)
        co = np.empty(nv * 3, np.float32)
        me.vertices.foreach_get("co", co)
        m = np.array(o.matrix_world, dtype=np.float64)
        co = (co.reshape(-1, 3).astype(np.float64) @ m[:3, :3].T + m[:3, 3]).astype(np.float32)
        lv = np.empty(nl, np.int32)
        me.loops.foreach_get("vertex_index", lv)
        lt = np.empty(npo, np.int32)
        me.polygons.foreach_get("loop_total", lt)
        mi = np.empty(npo, np.int32)
        me.polygons.foreach_get("material_index", mi)
        for a in (co, lv, lt, mi):
            h.update(a.tobytes())
        h.update(",".join(m_.name if m_ else "-" for m_ in me.materials).encode())
        if shading:
            if me.uv_layers.active:
                uv = np.empty(nl * 2, np.float32)
                me.uv_layers.active.data.foreach_get("uv", uv)
                h.update(uv.tobytes())
            cn = np.empty(nl * 3, np.float32)
            me.corner_normals.foreach_get("vector", cn)
            h.update(cn.tobytes())

    def _mat_sig(self, mat, raw=False):
        """everything that decides what a material bakes to: its material() arguments and its node tree.
        raw: what its Cycles PASSES hold - all of that but the wear numbers (RELAYER_KEYS: layered in numpy after)"""

        def val(v):
            if isinstance(v, set):
                return sorted(v)
            if hasattr(v, "__len__") and not isinstance(v, str):
                return tuple(v)
            return v

        spec = next((v for v in self.mats.values() if v["mat"] == mat), {})
        out = [mat.name, repr(sorted((k, v) for k, v in spec.items() if k != "mat" and not (raw and k in RELAYER_KEYS)))]
        if mat.use_nodes and mat.node_tree:
            nt = mat.node_tree
            for n in sorted(nt.nodes, key=lambda n_: n_.name):
                out.append(f"{n.bl_idname}:{n.name}")
                for p in n.bl_rna.properties:
                    if p.type in ("ENUM", "BOOLEAN", "INT", "FLOAT", "STRING") and not p.is_readonly and \
                            p.identifier not in ("name", "label", "location", "width", "height", "select"):
                        out.append(f"{p.identifier}={val(getattr(n, p.identifier))!r}")
                for s in n.inputs:
                    if not s.is_linked and hasattr(s, "default_value"):
                        out.append(f"{s.identifier}={val(s.default_value)!r}")
                ramp = getattr(n, "color_ramp", None)
                if ramp is not None:
                    out += [ramp.interpolation] + [f"{e.position!r}:{tuple(e.color)!r}" for e in ramp.elements]
                if getattr(n, "image", None) is not None:
                    out.append(f"image={n.image.name}")
            out += sorted(f"{lk.from_node.name}.{lk.from_socket.identifier}>{lk.to_node.name}.{lk.to_socket.identifier}"
                          for lk in nt.links)
        return "|".join(out)

    def _bake_parts(self, obj, group, raw=False):
        """what a group's maps (and the mesh they were baked onto) are made from, as named digests: the kit's code +
        Blender + the Cycles device; texture size + surface settings; the group's SHAPE; its materials; its
        floaters; its surroundings (the AO bake sees every other part: contact shadows). Taken BEFORE the bake
        source (_HIGH) exists."""
        import hashlib

        import numpy as np  # noqa: PLC0415

        code = hashlib.sha1()
        here_ = os.path.dirname(os.path.abspath(__file__))
        for src in (os.path.abspath(__file__), os.path.join(here_, "rbx.py"), os.path.join(here_, "rbx_core.py"), os.path.abspath(rbx_wear.__file__),   # (wear tones: rbx_wear)
                    os.path.abspath(rbx_layers.__file__),   # (a material's own layers: their tones, their masks)
                    os.path.join(here_, "rbx_uvcharts.py"),   # (sculpts' UVs)
                    # (UVs by part: only the high-and-low route's maps are laid by it - other assets keep their keys)
                    *([os.path.join(here_, "rbx_uvparts.py")] if self.low_budget else []),
                    os.path.join(here_, "rbx_uvpack.py")):   # (the automatic UVs' islands: packed by shape)
            with open(src, "rb") as fh:
                code.update(fh.read())
        radius = self._edge_round()
        mine = [o for o, g in self._floater_parts if g == group]
        mats = sorted({m_.name: self._mat_sig(m_, raw) for o in [obj, *mine] for m_ in o.data.materials if m_}.items())
        parts = {
            "members": hashlib.sha1(repr(sorted(self._members.get(group, ()))).encode()).hexdigest()[:16],
            # (+ the roughness measurement's version: a cached bake carries what _measure_rough found on its maps)
            "code": f"{code.hexdigest()[:12]} {bpy.app.version_string} {cycles_device(self.scene)} "
                    f"m{rbx_pbr.MEASURE}",
            # (REPO too: the cached material points at its maps by absolute path — a moved project bakes again)
            **({"texel": repr(sorted(self.texel_weights.items()))} if self.texel_weights else {}),
            "settings": repr((REPO, obj.name, self.group_tex.get(group, self.tex), sorted(self.surface.items()), radius,
                              self.floater_depth)),
            "materials": hashlib.sha1(repr(mats).encode()).hexdigest()[:16],
            "geometry": self._scene_gen,  # the whole model's shape (every group's AO sees all of it)
        }
        if getattr(self, "mm_per_stud", None):
            # (real_scale: the vary noise and every real-size pattern are laid in millimetres - it was in no key: a
            # changed scale alone kept the old maps. Only when set: other assets keep their keys)
            parts["real_scale"] = repr(float(self.mm_per_stud))
        if self.optimize_of:   # a game version's maps are the master's, transferred: they change when the master's do
            here = os.path.join(os.path.dirname(os.path.abspath(__file__)), "rbx_transfer.py")
            src = [os.path.join(EXPORTS, f"{self.optimize_of}.{x}") for x in ("blend", "manifest.json")]
            stats = [(os.stat(f).st_size, os.stat(f).st_mtime_ns) if os.path.isfile(f) else None for f in src]
            parts["transfer"] = hashlib.sha1(repr((stats, open(here, "rb").read())).encode()).hexdigest()[:16]
        highs = [o for o, g in self._high_parts if g == group]
        if highs:   # the high-and-low route: the bake source's exact shape (hidden: the scene's geometry skips it)
            hh = hashlib.sha1()
            for o in sorted(highs, key=lambda o_: o_.name):
                self._mesh_sig(hh, o)
            parts["high"] = hh.hexdigest()[:16]
        if self.contacts:   # (only then: other assets keep their keys)
            parts["contacts"] = hashlib.sha1(repr(self.contacts).encode()).hexdigest()[:16]
        if self._cage_specs.get(group):   # (only then: other assets keep their keys) - the cages the script set
            cs_ = self._cage_specs[group]
            with open(os.path.join(os.path.dirname(os.path.abspath(__file__)), "rbx_bakecage.py"), "rb") as fh:
                parts["cage"] = hashlib.sha1(repr((cs_["mm"], sorted(cs_["parts"].items()))
                                                  + ((cs_["fit"],) if cs_.get("fit") else ())).encode()
                                             + fh.read()).hexdigest()[:16]
        if self._seam_specs:   # (only then: other assets keep their keys) - the cuts as they fall on this mesh
            cut_ = {p_: (c_["seams"], self._seam_specs[p_]["sharp"]) for p_, c_ in self._seams_chosen(obj).items()}
            if cut_:
                parts["seams"] = hashlib.sha1(repr(sorted(cut_.items())).encode()).hexdigest()[:16]
        if self.stamps:   # (only then: other assets keep their keys) — the stamps, the height fields' code, the scale
            with open(rbx_stamps.__file__, "rb") as fh:
                masks_ = b"".join(_file_bytes(st["opts"]["mask"]) for st in self.stamps if st["opts"].get("mask"))
                parts["stamps"] = hashlib.sha1(repr((self.stamps, self.mm_per_stud)).encode() + fh.read()
                                               + masks_).hexdigest()[:16]
        tf = self._texture_from
        if self._tex_applies(group):  # (only then: other assets keep their keys)
            parts["texture_from"] = repr((tf["sha"][:16], tf["mix"], tf["channels"], tf["distance"]))
        if self.projections:  # the pictures painted on (their traces, pixels, options) and the code that paints
            here = os.path.join(os.path.dirname(os.path.abspath(__file__)), "rbx_project.py")
            parts["projection"] = hashlib.sha1(repr(([(p["digest"], p["ignore"]) for p in self.projections],
                                                   rbx_project._sha(here))).encode()).hexdigest()[:16]
        if self._style_specs and not raw:   # (only then: other assets keep their keys; laid on the kept passes)
            parts["style"] = repr([sorted(s_.items(), key=lambda kv: kv[0]) for s_ in self._style_specs])
        if self._shade_specs or self._drop_hidden:   # (only then: other assets keep their keys)
            parts["topology"] = repr((sorted((p_, str(h_)) for p_, h_ in self._shade_specs.items()),
                                      sorted(self._drop_hidden)))
        if self._paint_specs and not raw:   # (only then: other assets keep their keys; laid on the kept passes)
            lo_, hi_ = self._mask_box()
            ax_ = [np.linspace(lo_[i], hi_[i], 12) for i in range(3)]
            grid_ = np.stack(np.meshgrid(*ax_, indexing="ij"), axis=-1).reshape(-1, 3)
            own_ = np.empty(len(obj.data.vertices) * 3, np.float64)
            obj.data.vertices.foreach_get("co", own_)
            mb_ = np.array(BL_FROM_RBX.inverted() @ obj.matrix_world, np.float64)
            own_ = own_.reshape(-1, 3) @ mb_[:3, :3].T + mb_[:3, 3]
            if len(own_) > 4000:
                own_ = own_[:: len(own_) // 4000 + 1]
            # (the review moved a thin band between two lattice planes and the old map was kept: the rule's own
            # text too, and what it answers at this group's own points)
            with open(rbx_paint.__file__, "rb") as fh:
                parts["paint"] = hashlib.sha1(repr([
                    (np.round(rbx_paint.tint(grid_, s_["color"]), 4).tobytes(),
                     np.round(rbx_paint.tint(own_, s_["color"]), 4).tobytes(),
                     self._rule_text(s_["color"]) if callable(s_["color"]) else repr(s_["color"]),
                     s_["parts"]) for s_ in self._paint_specs]).encode() + fh.read()).hexdigest()[:16]
        if (self._mask_specs or self._maps_out) and not raw:
            # (only then: other assets keep their keys. Not in the kept passes' key: a moved mask lays the layers
            # again on the passes it has, it bakes nothing)
            with open(rbx_mask.__file__, "rb") as fh:
                parts["masks"] = hashlib.sha1(repr((self._mask_sigs(), self._maps_out)).encode()
                                              + fh.read()).hexdigest()[:16]
        return parts

    def _mask_sigs(self):
        """what every placed mask is made from, for the bake's key: its picture's bytes, its view, its parts and
        its rule as written (its source; else its compiled code) with the values it closes over"""
        import hashlib
        import inspect

        import numpy as np  # noqa: PLC0415

        out = []
        for name, spec in sorted(self._mask_specs.items()):
            pic = None
            if spec["picture"] is not None:   # (the picture as read: its values and its size)
                arr = np.ascontiguousarray(spec["picture"])
                pic = hashlib.sha1(repr(arr.shape).encode() + arr.tobytes()).hexdigest()[:16]
            rule = spec["keep"]
            said = None
            if rule is not None:
                try:
                    said = inspect.getsource(rule)
                except (OSError, TypeError):
                    code = getattr(rule, "__code__", None)
                    said = repr(rule) if code is None else code.co_code.hex() + repr(code.co_consts)
                cells = []
                for cell in getattr(rule, "__closure__", None) or ():
                    try:
                        cells.append(repr(cell.cell_contents))
                    except ValueError:
                        cells.append("?")
                # (an object's printed form may hold its address: another one every run, a bake every build)
                said += re.sub(r" at 0x[0-9a-fA-F]+", "", repr(cells))
                # ... and what the rule ANSWERS over the model's box, MASK_KEY_POINTS a side: a global or a helper
                # it reads is in neither its text nor its cells (the review: H moved from 1.0 to 2.5, the old mask
                # kept; at 12 a side a change finer than a twelfth of the box was missed - card yp3e)
                lo_, hi_ = self._mask_box()
                ax = [np.linspace(lo_[i], hi_[i], MASK_KEY_POINTS) for i in range(3)]
                grid = np.stack(np.meshgrid(*ax, indexing="ij"), axis=-1).reshape(-1, 3)
                said += hashlib.sha1(np.round(rbx_mask.by_rule(grid, rule), 4).tobytes()).hexdigest()[:16]
            if spec.get("stroke"):   # (a brush stroke: its points, radius and fade are its key)
                said = repr(spec["stroke"])
            out.append((name, pic, spec["view"], spec["parts"], said))
        return out

    def _scene_generation(self):
        """ONE comparison of the whole model's geometry with the last build's, before the first bake: every part
        and floater by name — same face count, same materials, every vertex within 2x the merge tolerance of where
        it was (KD-tree, both ways). -> the last generation id if nothing moved, else a new one (+ saved as the new
        reference). Why a tolerance and not a hash: identical builds differ — Blender's booleans and merges emit
        elements in a run-dependent order, with float noise and vertices that land up to the merge tolerance apart
        (measured on the M107: 26 of 95 parts reordered, 8 bipod vertices 0.06 mm apart). And why the whole model:
        a group's AO sees every other part, so any real change re-bakes everything anyway (a material change does
        not: those keys are per group)."""
        import hashlib

        import numpy as np
        from mathutils.kdtree import KDTree

        objs = sorted((o for o in self.scene.objects if o.type == "MESH" and not o.hide_render), key=lambda o: o.name)
        now = {}  # name -> (vertices, face centres, face material slots, slot names), world space
        for o in objs:
            me = o.data
            mw = np.array(o.matrix_world, dtype=np.float64)
            co = np.empty(len(me.vertices) * 3, np.float64)
            me.vertices.foreach_get("co", co)
            fc = np.empty(len(me.polygons) * 3, np.float64)
            me.polygons.foreach_get("center", fc)
            mi = np.empty(len(me.polygons), np.int32)
            me.polygons.foreach_get("material_index", mi)
            now[o.name] = ((co.reshape(-1, 3) @ mw[:3, :3].T + mw[:3, 3]).astype(np.float32),
                           (fc.reshape(-1, 3) @ mw[:3, :3].T + mw[:3, 3]).astype(np.float32), mi,
                           [m.name if m else "-" for m in me.materials])
        tol = 2 * self._scaled(0.0001, 1e-5, 1e-3, 1e-5)
        path = os.path.join(BAKE_CACHE, f"{self.name}.geometry.npz")

        def close(a, b):
            """every point of a within tol of one of b, and back"""
            if len(a) != len(b):
                return False
            for x, y in ((a, b), (b, a)):
                if not len(y):
                    continue
                kd = KDTree(len(y))
                for n, p in enumerate(y):
                    kd.insert(p, n)
                kd.balance()
                if any(kd.find(p)[2] > tol for p in x):
                    return False
            return True

        def same():
            with np.load(path) as z:
                meta = json.loads(str(z["meta"]))
                if [x["name"] for x in meta["objects"]] != list(now):
                    return None
                for k, x in enumerate(meta["objects"]):
                    verts, centres, mi, mats = now[x["name"]]
                    if mats != x["mats"] or not close(verts, z[f"v{k}"]):
                        return None
                    omi, oc = z[f"m{k}"], z[f"c{k}"]
                    if len(omi) != len(mi):
                        return None
                    # which faces wear which material: per slot, the same faces in the same places (a cut's walls
                    # switching from "trim" to "body" keeps every vertex where it was)
                    for m_ in np.union1d(np.unique(mi), np.unique(omi)):
                        if not close(centres[mi == m_], oc[omi == m_]):
                            return None
            return meta["generation"]

        try:
            gen = None if self.rebake else same()
        except (OSError, ValueError, KeyError, TypeError):
            gen = None
        if gen is not None:
            return gen
        digest = hashlib.sha1()
        for name, (verts, centres, mi, mats) in now.items():
            digest.update(f"{name}|{mats}".encode())
            for arr in (verts, centres, mi):
                digest.update(arr.tobytes())
        gen = digest.hexdigest()[:16]
        meta = {"generation": gen, "tolerance": tol, "objects": [{"name": n, "mats": now[n][3]} for n in now]}
        arrays = {"meta": np.array(json.dumps(meta))}
        for k, n in enumerate(now):
            arrays[f"v{k}"], arrays[f"c{k}"], arrays[f"m{k}"] = now[n][0], now[n][1], now[n][2]
        try:  # ONE file, replaced atomically: the id and the arrays it describes can never disagree
            tmp = os.path.join(BAKE_CACHE, f"{self.name}.geometry.tmp.npz")
            np.savez_compressed(tmp, **arrays)
            os.replace(tmp, path)
            legacy = os.path.join(BAKE_CACHE, f"{self.name}.geometry.json")
            if os.path.isfile(legacy):
                os.remove(legacy)
        except OSError as e:
            self._cache_warnings.append(f"geometry reference not saved ({e})")
        return gen

    def _bake_cached(self, obj, group):
        """BAKE CACHE: when nothing this group is made from changed since its last bake, obj's mesh is swapped for
        the one that bake wrote (its exact UVs: the maps fit it) -> (textures, alpha, strength). Else None — and
        why (which of _bake_parts changed) goes in the report."""
        import hashlib

        parts = self._bake_parts(obj, group)
        key = hashlib.sha1(json.dumps(parts, sort_keys=True).encode()).hexdigest()[:20]
        self._bake_keys[group] = (key, parts)
        if self.rebake:
            self._bake_why[group] = "--rebake"
            return None
        try:
            with open(os.path.join(BAKE_CACHE, f"{obj.name}.json"), encoding="utf-8") as fh:
                meta = json.load(fh)
        except (OSError, ValueError):
            self._bake_why[group] = "first bake"
            return None
        if meta.get("key") != key:
            old = meta.get("parts") or {}
            names = list(parts) + [n for n in old if n not in parts]  # (a part only one side has: texture_from)
            self._bake_why[group] = ", ".join(n for n in names if old.get(n) != parts.get(n)) + " changed"
            if self._bake_why[group] == "geometry changed":
                self._bake_why[group] = "the model's geometry changed (AO sees every part)"
            return None
        try:
            for ch, rel in meta["textures"].items():
                st = os.stat(os.path.join(REPO, rel))
                if [st.st_size, st.st_mtime_ns] != meta["files"][ch]:
                    raise OSError(f"{rel} was rewritten")
            with bpy.data.libraries.load(os.path.join(BAKE_CACHE, f"{obj.name}.blend"), link=False) as (_src, dst):
                dst.meshes = [meta["mesh"]]
            mesh = dst.meshes[0]
            if mesh is None:
                raise OSError("no mesh in the cache file")
        except (OSError, KeyError, TypeError, ValueError):
            self._bake_why[group] = "cache files missing"
            return None
        if (len(mesh.vertices), len(mesh.polygons)) != (len(obj.data.vertices), len(obj.data.polygons)):
            self._drop_loaded(mesh)
            self._bake_why[group] = "the joined mesh differs from the cached one"
            return None
        old = obj.data
        obj.data = mesh
        bpy.data.meshes.remove(old)
        mesh.name = obj.name
        self._rough_zones[obj.name] = meta.get("rough_zones")  # (measured on these maps when they were baked)
        if meta.get("patterns"):   # (each real-pitch pattern's cell in px, measured when these maps were baked)
            self._pattern_facts[obj.name] = meta["patterns"]
        if meta.get("contacts"):   # (what a.contact's use touched, when these maps were baked)
            self._contact_facts[obj.name] = meta["contacts"]
        if meta.get("layers"):   # (what each material's own layers covered, when these maps were baked)
            self._layer_facts[group] = meta["layers"]
        if meta.get("style"):   # (the painted light as it was laid, when these maps were baked)
            self._style_facts[group] = meta["style"]
        if meta.get("paint"):   # (the paint as it was laid, when these maps were baked)
            self._paint_facts[group] = meta["paint"]
        if meta.get("masks"):   # (how much of the surface each placed mask was on, when these maps were baked)
            self._mask_facts[group] = meta["masks"]
        if meta.get("uv_charts"):   # (how its sculpted faces were unwrapped, when these maps were baked)
            self._uv_charts[obj.name] = meta["uv_charts"]
        if meta.get("uv_parts"):   # (its UVs by part, when these maps were baked)
            self._uv_parts[group] = meta["uv_parts"]
        if meta.get("uv_pack"):   # (how its islands were packed, when these maps were baked)
            self._uv_pack[group] = meta["uv_pack"]
        self._bake_stats["reused"] += 1
        if meta.get("texture_from"):  # (what a.texture_from did when these maps were baked)
            self._tex_facts[group] = meta["texture_from"]
        if meta.get("low_occlusion") and group in (getattr(self, "_low", None) or {}):   # (the shadow, when baked)
            self._low[group]["occlusion"] = meta["low_occlusion"]
        # (what the bake decided and measured, when these maps were baked - a cached bake keeps its rays' verdict)
        for k_ in ("flat_parts", "normal_texels_calmed", "bake_cross", "cage_fit"):
            if meta.get(f"low_{k_}") and group in (getattr(self, "_low", None) or {}):
                self._low[group][k_] = meta[f"low_{k_}"]
        if meta.get("cage_depths"):   # (the cage's depth at each vertex, as baked: bake_misses sends its rays from it)
            import numpy as np  # noqa: PLC0415

            self._cage_off[group] = (len(meta["cage_depths"]), np.array(meta["cage_depths"], np.float64))
        if meta.get("spec_occ") is not None:
            self._spec_occ[obj.name] = meta["spec_occ"]
        if meta.get("ao_check") is not None:
            self._ao_check = getattr(self, "_ao_check", {})
            self._ao_check[obj.name] = meta["ao_check"]
        self._proj_facts[group] = meta.get("projection") or {}  # (what the pictures painted, when baked)
        return dict(meta["textures"]), meta["alpha"], meta["strength"]

    @staticmethod
    def _drop_loaded(mesh):
        """remove a mesh loaded from the cache with its material and maps (their names must stay free: the quality
        score finds maps by name, and a fresh bake would otherwise get ".001" names)"""
        mats = [m for m in mesh.materials if m]
        imgs = {n.image for m in mats if m.node_tree for n in m.node_tree.nodes if n.type == "TEX_IMAGE" and n.image}
        bpy.data.meshes.remove(mesh)
        for m in mats:
            bpy.data.materials.remove(m)
        for img in imgs:
            bpy.data.images.remove(img)

    def _bake_record(self, obj, group, out):
        textures, alpha, strength = out
        key, parts = self._bake_keys[group]
        raw = self._raw
        if raw is not None and raw["kept"]:   # (said in the summary, the facts and the report's "bakes")
            self._relayer[group] = {"kept": len(raw["kept"]), "baked": len(raw["baked"])}
            self._bake_stats["relayered"] = self._bake_stats.get("relayered", 0) + 1
            self._bake_why[group] = (f"{self._bake_why.get(group) or 'changed'} - only what the layering reads: "
                                     f"{len(raw['kept'])} pass(es) kept, {len(raw['baked'])} baked")
        elif raw is not None and raw.get("miss"):   # (a record that was there and could not be used: never silent)
            self._bake_why[group] = f"{self._bake_why.get(group) or 'changed'}; {raw['miss']}"
        try:  # a cache that cannot be written (locked file, full disk) costs the next build time, never this one
            files = {}
            for ch, rel in textures.items():
                st = os.stat(os.path.join(REPO, rel))
                files[ch] = [st.st_size, st.st_mtime_ns]
            # the mesh as it is now (UVs, shading normals, the baked material + its maps): what a cache hit puts back;
            # each file is written beside its place and then swapped in (os.replace), so none is ever half-written
            blend = os.path.join(BAKE_CACHE, f"{obj.name}.blend")
            bpy.data.libraries.write(blend[:-6] + ".tmp.blend", {obj.data}, compress=True)
            os.replace(blend[:-6] + ".tmp.blend", blend)
            side = os.path.join(BAKE_CACHE, f"{obj.name}.json")
            with open(side + ".tmp", "w", encoding="utf-8") as fh:
                extra = {"texture_from": self._tex_facts[group]} if group in self._tex_facts else {}
                if (getattr(self, "_low", None) or {}).get(group, {}).get("occlusion"):   # (the high-and-low route)
                    extra["low_occlusion"] = self._low[group]["occlusion"]
                for k_ in ("flat_parts", "normal_texels_calmed", "bake_cross", "cage_fit"):
                    if (getattr(self, "_low", None) or {}).get(group, {}).get(k_):
                        extra[f"low_{k_}"] = self._low[group][k_]
                if group in self._cage_off:
                    extra["cage_depths"] = [round(float(x_), 8) for x_ in self._cage_off[group][1]]
                if obj.name in self._spec_occ:
                    extra["spec_occ"] = self._spec_occ[obj.name]
                if obj.name in (getattr(self, "_ao_check", None) or {}):
                    extra["ao_check"] = self._ao_check[obj.name]
                json.dump({"key": key, "parts": parts, "mesh": obj.data.name, "textures": textures, "alpha": alpha,
                           "strength": strength, "files": files, "rough_zones": self._rough_zones.get(obj.name),
                           "patterns": self._pattern_facts.get(obj.name),
                           "uv_charts": self._uv_charts.get(obj.name),
                           "uv_parts": self._uv_parts.get(group),
                           "uv_pack": self._uv_pack.get(group),
                           "contacts": self._contact_facts.get(obj.name),
                           "layers": self._layer_facts.get(group),
                           "masks": self._mask_facts.get(group),
                           "paint": self._paint_facts.get(group),
                           "style": self._style_facts.get(group),
                           "projection": self._proj_facts.get(group) or {},
                           **extra}, fh, indent=1)
            os.replace(side + ".tmp", side)
        except Exception as e:  # noqa: BLE001
            self._cache_warnings.append(f"{obj.name} not cached ({e})")

    def _render_key(self, objs, joints):
        """everything the presentation / schematic renders show: each group's bake key (its shape, materials,
        floaters, surroundings), the joints, the render code, Blender and the device. Same key -> the last renders
        are still true."""
        import hashlib

        h = hashlib.sha1()
        here = os.path.dirname(os.path.abspath(__file__))
        for f in ("rbx.py", "rbx_mech.py"):
            with open(os.path.join(here, f), "rb") as fh:
                h.update(fh.read())
        h.update(f"{bpy.app.version_string}|{rbx_core.current_cycles_device()}|{getattr(self, 'mm_per_stud', None)}".encode())
        for g in sorted(objs):
            h.update(f"{g}|{(self._bake_keys.get(g) or ('-',))[0]}".encode())
        h.update(json.dumps(joints, sort_keys=True, default=str).encode())
        return h.hexdigest()[:20]

    def _bake_inner(self, obj, group="main"):
        """Bake every material on obj into Roblox PBR maps, then swap all slots for ONE baked material.
        Channels (deterministic emission bakes): color, rough, metal (+ emissive mask when a material glows);
        a.texture_from mixes a painted mesh's maps into them here (_transfer_texture), before the surface pass.
        Surface (Cycles): normal = rounded-edge highlights (Bevel shader: no extra triangles), ao = crevice shadow.
        Then numpy: AO darkens the colour; sharp edges lighten + polish (edge wear) — the "machined" read."""
        import numpy as np

        sc = self.scene
        sc.render.engine = "CYCLES"
        cycles_device(sc)
        sc.render.bake.margin = 8
        sc.render.bake.use_clear = True
        used = list(obj.data.materials)
        glow = {v["mat"].name: v["emit"] for v in self.mats.values() if v["mat"] in used and v["emit"] > 0}
        images = {}

        def new_image(channel, data):
            img = bpy.data.images.new(f"{obj.name}_{channel}", self.tex, self.tex, alpha=False)
            if data:
                img.colorspace_settings.name = "Non-Color"
            return img

        channels = [("color", "Base Color", False), ("rough", "Roughness", True), ("metal", "Metallic", True)]
        if glow:
            channels.append(("emissive", None, True))
        info = {v["mat"].name: v for v in self.mats.values()}
        handled = any(v.get("burnish", 0) > 0 or v.get("smudge", 0) > 0 or v.get("rub", 0) > 0
                      for v in info.values() if v["mat"] in used)
        rubbed = any(v.get("rub", 0) > 0 for v in info.values() if v["mat"] in used)
        kinds = sorted({c["kind"] for c in self.contacts})
        dusty = any(v.get("dust", 0) > 0 for v in info.values() if v["mat"] in used)
        story = bool(kinds) or handled or dusty or any(v["chip"] > 0 or v["grime"] > 0 for v in info.values()
                                                       if v["mat"] in used)
        if story:
            # helper channels (never shipped): where paint chips, what is underneath, where grime settles, how low
            channels += [("chipmask", None, True), ("under", None, False), ("grimemask", None, True), ("lowmask", None, True)]
            if handled:   # (only where a material asks: every other bake keeps its channels, its cache key)
                channels += [("burnishmask", None, True), ("smudgemask", None, True)]
                if rubbed:   # (the same: only where a material asks for worn flats)
                    channels.append(("rubmask", None, True))
        for kind in kinds:   # (only where a.contact asks: every other bake keeps its channels, its cache key)
            channels.append((f"contact_{kind}", None, True))
        if self.stamps:   # (only with a.stamp: the recesses its stamps cut, darkened in the colour)
            channels.append(("stampcav", None, True))
        if story and any(v.get("grime_tone") == "dust" and v["grime"] > 0 for v in info.values() if v["mat"] in used):
            channels.append(("dustmask", None, True))   # (only where a material asks for dust)
        if story and any(v.get("grime_tone") == "stain" and v["grime"] > 0 for v in info.values() if v["mat"] in used):
            channels.append(("stainmask", None, True))   # (only where a material asks for stain)
        if dusty:   # (world-space up + how much dust each material takes: only where a material asks)
            channels += [("upmask", None, True), ("dustlayer", None, True)]
        if any(v.get("vary", 0) > 0 for v in info.values() if v["mat"] in used):   # (only where a material asks)
            channels += [("varymask", None, True), ("varylo", None, True), ("varymid", None, True)]
        def mottled(v_):
            """how much a material's colour is mottled by wear: a.material's own - an IMPORTED mesh's record carries
            the wear its life word resolves to (for its chips and grime), and never had a mottle"""
            return 0.0 if v_.get("imported") else float(v_.get("wear", 0.0) or 0.0)

        worn_ = [v for v in info.values() if mottled(v) > 0
                 and (v["mat"] in used or v["mat"].name in self._group_mats(obj, group))]
        if worn_:
            # (a.material(wear=): the noise itself, how much each material wears, how much rougher it gets)
            channels += [("wearfac", None, True), ("wearmask", None, True), ("wearrough", None, True)]
            if any(v["mat"].node_tree.nodes.get("Principled BSDF").inputs["Base Color"].is_linked for v in worn_):
                # (a scan or a grain multiplies a worn material's colour: what that lifts over 1 the byte pass
                # would lose BEFORE the mottle darkens it - rbx_wear.WEAR_OVER)
                channels.append(("colorover", "Base Color", False))
        patterned = sorted({v["pattern"] for v in info.values()
                            if v["mat"] in used and v.get("pattern") and v["pattern"] not in NODE_PATTERNS})
        for kind in patterned:
            channels.append((f"pattern_{kind}", None, True))
        # THE WEAR NUMBERS ARE NOT BAKED (the passes kept, _raw_open): a channel that is ONE number per material -
        # how much chip, grime, burnish, dust each asks for - used to be baked as that number. What Cycles wrote
        # was the materials' numbers weighted by how much of each texel each material covers (an island's edge
        # texels are blended). So the weights are baked instead - "matcov_<i>": 1 where material i shows - and each
        # such channel is the numbers times the weights, summed. The baked passes then hold nothing a wear number
        # changes, and the sum is the channel the bake gave (to a level at a blended edge texel).
        derived = [c for c in channels if c[0] in ID_CHANNELS]
        mat_names = self._group_mats(obj, group)
        if derived and len(mat_names) <= RELAYER_MATS and \
                not ({m_.name for m_ in used if m_} | ({m_.name for m_ in self._high.data.materials if m_}
                                                       if self._high is not None else set())) - set(mat_names):
            channels = [c for c in channels if c[0] not in ID_CHANNELS] + \
                [(f"matcov_{i_}", None, True) for i_ in range(len(mat_names))]
        else:
            if derived:   # (the numbers are baked into this group's passes after all: none of them is kept)
                self._raw = None
            derived = []
        # A MATERIAL'S OWN LAYERS (a.material(layers=), rbx_layers): each is laid on its own material's texels, so
        # the group needs that material's coverage ("matcov_<i>": baked above where a wear number asked, else here,
        # for the layered materials alone) and the helper pass its source reads (up, low). Nothing of a layer is in
        # a Cycles pass: one changed, added or taken out reads the kept passes (a first "up" or "low" bakes one).
        # (every material the group's passes can show - its floaters' too: their texels are in its coverage)
        layered = {n_: info[n_]["layers"] for n_ in mat_names if info.get(n_, {}).get("layers")}
        shown_ = {m_.name for m_ in used if m_} | ({m_.name for m_ in self._high.data.materials if m_}
                                                    if self._high is not None else set())
        unlaid = sorted(n_ for n_ in shown_ if n_ not in layered and info.get(n_, {}).get("layers"))
        layer_only = []   # the channels only the layers read: PACKS OF THEIR OWN below, so a first layer (or the
        #                   last one taken out) changes no other pass's key - nothing else is baked again
        if layered:
            have = {c[0] for c in channels}
            layer_only = [f"matcov_{i_}" for i_, n_ in enumerate(mat_names)
                          if n_ in layered and f"matcov_{i_}" not in have]
            layer_only += [ch for ch in rbx_layers.needs([d for ls in layered.values() for d in ls])
                           if ch not in have]
            channels += [(ch, None, True) for ch in layer_only]
        # a NODE pattern's real pitch against this group's texels (end grain: a ring a year): under 4 px of map a ring
        # blurs to mottling (the stump's 6 mm rings at 0.05 px/mm before its UVs were charted: 0.3 px) — the
        # pattern_resolution check says so, each end-grain material on its own
        for v in info.values():
            if v["mat"] in used and v.get("pattern") == "endgrain":
                ppm = self._px_per_mm(obj)
                if ppm:
                    ring = float(v.get("pattern_mm") or 3.0)
                    short = v["mat"].name[len(self.name) + 1:] if v["mat"].name.startswith(self.name + "_") \
                        else v["mat"].name
                    self._pattern_facts.setdefault(obj.name, {})[f"endgrain ({short})"] = {
                        "pitch_mm": ring, "px_per_mm": round(ppm, 2), "cell_px": round(ring * ppm, 2),
                        "resolved": ring * ppm >= 4.0}
        corners = [obj.matrix_world @ Vector(c) for c in obj.bound_box]
        zlo, zhi = min(c.z for c in corners), max(c.z for c in corners)
        sheet_loop = bool(getattr(self, "_trim_spec", None) and not self._trim_spec.get("tile")
                          and self.surface.get("noise_3d"))
        tile_loop = bool(getattr(self, "_trim_spec", None) and self._trim_spec.get("tile")
                         and self.surface.get("noise_3d"))

        def torus(nt, nz_, space, span):
            """a NEW tile's noise node read on a flat torus (x and its other axis each round a circle `span` long,
            4D): it repeats both ways - card s4wc -> the nodes made"""
            co_ = nt.nodes.new("ShaderNodeTexCoord")
            sp_ = nt.nodes.new("ShaderNodeSeparateXYZ")
            nt.links.new(co_.outputs[space], sp_.inputs["Vector"])
            r_ = float(span) / (2 * math.pi)
            made_ = [co_, sp_]

            def m_(op, a_, b_=None):
                n_ = nt.nodes.new("ShaderNodeMath")
                n_.operation = op
                made_.append(n_)
                for i_, x_ in enumerate((a_, b_)):
                    if x_ is None:
                        continue
                    if isinstance(x_, (int, float)):
                        n_.inputs[i_].default_value = float(x_)
                    else:
                        nt.links.new(x_, n_.inputs[i_])
                return n_.outputs["Value"]
            ax_, bz_ = m_("DIVIDE", sp_.outputs["X"], r_), m_("DIVIDE", sp_.outputs["Y"], r_)
            cb_ = nt.nodes.new("ShaderNodeCombineXYZ")
            made_.append(cb_)
            nt.links.new(m_("MULTIPLY", m_("COSINE", ax_), r_), cb_.inputs["X"])
            nt.links.new(m_("MULTIPLY", m_("SINE", ax_), r_), cb_.inputs["Y"])
            nt.links.new(m_("MULTIPLY", m_("COSINE", bz_), r_), cb_.inputs["Z"])
            nz_.noise_dimensions = "4D"
            nt.links.new(cb_.outputs["Vector"], nz_.inputs["Vector"])
            nt.links.new(m_("MULTIPLY", m_("SINE", bz_), r_), nz_.inputs["W"])
            return made_

        def looped(nt, space, span):
            """a NEW trim sheet's noise nodes read their coordinates round a loop the sheet's width long (x on a circle
            of that circumference: the field repeats along the sheet exactly - card fczy); space: the TexCoord output,
            span: the sheet's width in it -> (the vector socket, the nodes made)"""
            co_ = nt.nodes.new("ShaderNodeTexCoord")
            sp_ = nt.nodes.new("ShaderNodeSeparateXYZ")
            nt.links.new(co_.outputs[space], sp_.inputs["Vector"])
            r_ = float(span) / (2 * math.pi)
            made_ = [co_, sp_]

            def m_(op, a_, b_=None):
                n_ = nt.nodes.new("ShaderNodeMath")
                n_.operation = op
                made_.append(n_)
                for i_, x_ in enumerate((a_, b_)):
                    if x_ is None:
                        continue
                    if isinstance(x_, (int, float)):
                        n_.inputs[i_].default_value = float(x_)
                    else:
                        nt.links.new(x_, n_.inputs[i_])
                return n_.outputs["Value"]
            ang_ = m_("DIVIDE", sp_.outputs["X"], r_)
            cb_ = nt.nodes.new("ShaderNodeCombineXYZ")
            made_.append(cb_)
            nt.links.new(m_("MULTIPLY", m_("COSINE", ang_), r_), cb_.inputs["X"])
            nt.links.new(m_("MULTIPLY", m_("SINE", ang_), r_), cb_.inputs["Y"])
            nt.links.new(sp_.outputs["Y"], cb_.inputs["Z"])
            return cb_.outputs["Vector"], made_

        def scalar_of(channel, nt, bsdf, mat):
            """one material's value for a one-number channel -> (a float or a float socket, nodes made for it)"""
            v = info.get(mat.name, {})
            if channel.startswith("matcov_"):
                return (1.0 if mat.name == mat_names[int(channel[7:])] else 0.0), []
            if channel == "wearfac":   # (the noise a.material's wear ramp read, in the object's own space)
                wn = nt.nodes.new("ShaderNodeTexNoise")
                for k_, x_ in rbx_wear.WEAR_NOISE.items():
                    wn.inputs[k_].default_value = x_
                if sheet_loop:   # (its default coordinates are Generated: the sheet's width is 1 there)
                    vec_, made_ = looped(nt, "Generated", 1.0)
                    nt.links.new(vec_, wn.inputs["Vector"])
                    return wn.outputs["Fac"], [wn, *made_]
                if tile_loop:   # (a tile: both ways, on the torus - Generated: the square is 1 x 1 there)
                    return wn.outputs["Fac"], [wn, *torus(nt, wn, "Generated", 1.0)]
                return wn.outputs["Fac"], [wn]
            if channel == "wearmask":
                return mottled(v), []
            if channel == "wearrough":   # (how much rougher where the noise is 0: never past 1)
                return rbx_wear.mottle_rougher(float(v.get("rough", 0.6)), mottled(v)), []
            if channel == "emissive":
                return (1.0 if mat.name in glow else 0.0), []
            if channel == "lowmask":
                # 1 at the bottom of the object .. 0 at the top (Blender z = Roblox up)
                geo = nt.nodes.new("ShaderNodeNewGeometry")
                sep = nt.nodes.new("ShaderNodeSeparateXYZ")
                rng_ = nt.nodes.new("ShaderNodeMapRange")
                rng_.inputs["From Min"].default_value = zlo
                rng_.inputs["From Max"].default_value = max(zhi, zlo + 1e-4)
                rng_.inputs["To Min"].default_value = 1.0
                rng_.inputs["To Max"].default_value = 0.0
                nt.links.new(geo.outputs["Position"], sep.inputs["Vector"])
                nt.links.new(sep.outputs["Z"], rng_.inputs["Value"])
                return rng_.outputs["Result"], [geo, sep, rng_]
            if channel == "stampcav":
                return self._stamp_bump(nt, None, cavity=True)
            if channel.startswith("contact_"):
                made, field = [], None
                geo = nt.nodes.new("ShaderNodeNewGeometry")
                made.append(geo)
                for c in (c_ for c_ in self.contacts if c_["kind"] == channel[8:]):
                    cx, cy, cz = c["at"]
                    sx, sy, sz = c["size"]
                    centre = BL_FROM_RBX @ Vector((cx, cy, cz))
                    half = Vector((sx / 2.0, sz / 2.0, sy / 2.0))   # (Roblox x, y, z sizes -> Blender x, y(=z), z(=y))
                    nodes = []

                    def vm(op, a_, b_=None):
                        n_ = nt.nodes.new("ShaderNodeVectorMath")
                        n_.operation = op
                        for i_, x_ in enumerate((a_, b_)):
                            if x_ is None:
                                continue
                            if isinstance(x_, Vector):
                                n_.inputs[i_].default_value = x_
                            else:
                                nt.links.new(x_, n_.inputs[i_])
                        nodes.append(n_)
                        return n_
                    def ramp(value, lo, hi, to_lo=1.0, to_hi=0.0):
                        r_ = nt.nodes.new("ShaderNodeMapRange")   # (clamped: past either end it holds)
                        r_.inputs["From Min"].default_value = lo
                        r_.inputs["From Max"].default_value = max(hi, lo + 1e-5)
                        r_.inputs["To Min"].default_value = to_lo
                        r_.inputs["To Max"].default_value = to_hi
                        nt.links.new(value, r_.inputs["Value"])
                        nodes.append(r_)
                        return r_

                    def mth(op, a_, b_, c_=None):
                        n_ = nt.nodes.new("ShaderNodeMath")
                        n_.operation = op
                        for i_, x_ in enumerate((a_, b_, c_)):
                            if x_ is None:
                                continue
                            if isinstance(x_, float):
                                n_.inputs[i_].default_value = x_
                            else:
                                nt.links.new(x_, n_.inputs[i_])
                        nodes.append(n_)
                        return n_
                    d_ = vm("SUBTRACT", geo.outputs["Position"], centre)
                    a_ = vm("ABSOLUTE", d_.outputs["Vector"])
                    q_ = vm("SUBTRACT", a_.outputs["Vector"], half)
                    if c["kind"] == "drip":
                        # STREAKS RUN DOWN: inside the box's footprint (a short fade round it), from its top down to
                        # falloff below its bottom, thinning out; broken into vertical runs by a noise stretched 10x
                        # along Blender Z (up) — never a painted band
                        side = min(sx, sz) / 5.0
                        qh = vm("MULTIPLY", q_.outputs["Vector"], Vector((1.0, 1.0, 0.0)))
                        mh = vm("MAXIMUM", qh.outputs["Vector"], Vector((0.0, 0.0, 0.0)))
                        hfade = ramp(vm("LENGTH", mh.outputs["Vector"]).outputs["Value"], 0.0, side)
                        sep_ = nt.nodes.new("ShaderNodeSeparateXYZ")
                        nodes.append(sep_)
                        nt.links.new(d_.outputs["Vector"], sep_.inputs["Vector"])
                        below = mth("MULTIPLY_ADD", sep_.outputs["Z"], -1.0, -half.z)   # (how far under the box)
                        vfade = ramp(below.outputs["Value"], 0.0, c["falloff"])
                        above = mth("SUBTRACT", sep_.outputs["Z"], half.z)
                        afade = ramp(above.outputs["Value"], 0.0, side)
                        w_ = max(min(sx, sz) / 6.0, 0.004)   # (a streak's width: studs)
                        sc_ = vm("MULTIPLY", geo.outputs["Position"], Vector((1.0 / w_, 1.0 / w_, 0.1 / w_)))
                        nz = nt.nodes.new("ShaderNodeTexNoise")
                        nz.inputs["Scale"].default_value = 1.0
                        nz.inputs["Detail"].default_value = 2.0
                        nodes.append(nz)
                        nt.links.new(sc_.outputs["Vector"], nz.inputs["Vector"])
                        streak = ramp(nz.outputs["Fac"], 0.47, 0.6, 0.0, 1.0)
                        f1 = mth("MULTIPLY", hfade.outputs["Result"], vfade.outputs["Result"])
                        f2 = mth("MULTIPLY", afade.outputs["Result"], streak.outputs["Result"])
                        fade = mth("MULTIPLY", f1.outputs["Value"], f2.outputs["Value"])
                        out_ = fade.outputs["Value"]
                    else:
                        m_ = vm("MAXIMUM", q_.outputs["Vector"], Vector((0.0, 0.0, 0.0)))
                        ln = vm("LENGTH", m_.outputs["Vector"])
                        out_ = ramp(ln.outputs["Value"], 0.0, c["falloff"]).outputs["Result"]
                    made += nodes
                    if field is None:
                        field = out_
                    else:
                        mx = nt.nodes.new("ShaderNodeMath")
                        mx.operation = "MAXIMUM"
                        nt.links.new(field, mx.inputs[0])
                        nt.links.new(out_, mx.inputs[1])
                        made.append(mx)
                        field = mx.outputs["Value"]
                return (field if field is not None else 0.0), made
            if channel.startswith("pattern_"):
                return (1.0 if v.get("pattern") == channel[8:] else 0.0), []
            if channel in ("burnishmask", "smudgemask", "rubmask"):
                return float(v.get({"burnishmask": "burnish", "smudgemask": "smudge"}.get(channel, "rub"), 0.0)), []
            if channel == "dustmask":
                return (1.0 if v.get("grime_tone") == "dust" else 0.0), []
            if channel == "stainmask":
                return (1.0 if v.get("grime_tone") == "stain" else 0.0), []
            if channel == "varymask":
                return float(v.get("vary", 0.0)), []
            if channel == "dustlayer":
                return float(v.get("dust", 0.0)), []
            if channel == "upmask":
                # the WORLD-space normal's up (Blender z = Roblox up): 1 on a face looking at the sky, 0 on a wall
                geo = nt.nodes.new("ShaderNodeNewGeometry")
                sep = nt.nodes.new("ShaderNodeSeparateXYZ")
                clamp = nt.nodes.new("ShaderNodeMath")
                clamp.operation = "MAXIMUM"
                clamp.inputs[1].default_value = 0.0
                nt.links.new(geo.outputs["Normal"], sep.inputs["Vector"])
                nt.links.new(sep.outputs["Z"], clamp.inputs[0])
                return clamp.outputs["Value"], [geo, sep, clamp]
            if channel in ("varylo", "varymid"):
                # object-space noise (seamless across UV islands), its features ~120 / ~25 mm at the model's real size
                coord = nt.nodes.new("ShaderNodeTexCoord")
                nz = nt.nodes.new("ShaderNodeTexNoise")
                nz.inputs["Scale"].default_value = float(self.mm_per_stud or 280.0) / (120.0 if channel == "varylo"
                                                                                         else 25.0)
                nz.inputs["Detail"].default_value = 2.0
                if sheet_loop:
                    vec_, made_ = looped(nt, "Object", float(self._trim_spec["studs"]))
                    nt.links.new(vec_, nz.inputs["Vector"])
                    return nz.outputs["Fac"], [coord, nz, *made_]
                if tile_loop:
                    return nz.outputs["Fac"], [coord, nz, *torus(nt, nz, "Object", float(self._trim_spec["studs"]))]
                nt.links.new(coord.outputs["Object"], nz.inputs["Vector"])
                return nz.outputs["Fac"], [coord, nz]
            if channel in ("chipmask", "grimemask"):
                return float(v.get("chip" if channel == "chipmask" else "grime", 0.0)), []
            # rough / metal: the BSDF input (a linked one carries a float — material() links a Map Range — and a
            # colour linked there would be read as its grey value)
            src = bsdf.inputs["Roughness" if channel == "rough" else "Metallic"]
            return (src.links[0].from_socket if src.is_linked else float(src.default_value)), []

        # colour channels: one bake each (sRGB)
        for channel, socket, data in [c for c in channels if not c[2]]:
            img = images[channel] = new_image(channel, data)

            def color_of(nt, bsdf, out, mat, channel=channel, socket=socket):
                emit = nt.nodes.new("ShaderNodeEmission")
                if channel == "under":
                    emit.inputs["Color"].default_value = (*info.get(mat.name, {}).get("under", (0.56, 0.57, 0.6)), 1.0)
                elif channel == "colorover":   # (colour - 1) / WEAR_OVER: under 0 it bakes as 0
                    src = bsdf.inputs[socket]
                    if src.is_linked:
                        sub = nt.nodes.new("ShaderNodeVectorMath")
                        sub.operation = "SUBTRACT"
                        sub.inputs[1].default_value = (1.0, 1.0, 1.0)
                        nt.links.new(src.links[0].from_socket, sub.inputs[0])
                        part = nt.nodes.new("ShaderNodeVectorMath")
                        part.operation = "SCALE"
                        part.inputs["Scale"].default_value = 1.0 / rbx_wear.WEAR_OVER
                        nt.links.new(sub.outputs["Vector"], part.inputs[0])
                        nt.links.new(part.outputs["Vector"], emit.inputs["Color"])
                        old = out.inputs["Surface"].links[0].from_socket
                        nt.links.new(emit.outputs["Emission"], out.inputs["Surface"])
                        return [emit, sub, part], (old, out.inputs["Surface"])
                    emit.inputs["Color"].default_value = (
                        *[max(0.0, (c_ - 1.0) / rbx_wear.WEAR_OVER) for c_ in tuple(src.default_value)[:3]], 1.0)
                else:
                    src = bsdf.inputs[socket]
                    if src.is_linked:
                        nt.links.new(src.links[0].from_socket, emit.inputs["Color"])
                    else:
                        emit.inputs["Color"].default_value = tuple(src.default_value)
                old = out.inputs["Surface"].links[0].from_socket
                nt.links.new(emit.outputs["Emission"], out.inputs["Surface"])
                return [emit], (old, out.inputs["Surface"])

            self._bake_pass(obj, img, "EMIT", 1, color_of, key=channel)
        # one-number channels: THREE to a bake (the R, G, B of one Non-Color image), split after. A pass costs about
        # the same whatever it carries (measured on the M107: 109 one-channel passes = 63 s); the split is byte-exact.
        # KIT_BAKE_PACK=0 bakes them one at a time (same path, same bytes: the A/B check).
        per = 1 if os.environ.get("KIT_BAKE_PACK", "1") == "0" else 3
        scalars = [c[0] for c in channels if c[2] and c[0] not in layer_only]
        trios = [scalars[k:k + per] for k in range(0, len(scalars), per)] + \
            [layer_only[k:k + per] for k in range(0, len(layer_only), per)]
        for k, trio in enumerate(trios):
            packed = new_image(f"pack{k}", True)

            def packed_of(nt, bsdf, out, mat, trio=trio):
                comb = nt.nodes.new("ShaderNodeCombineColor")
                emit = nt.nodes.new("ShaderNodeEmission")
                made = [comb, emit]
                for i_, ch in enumerate(trio):
                    src, extra = scalar_of(ch, nt, bsdf, mat)
                    made += extra
                    if isinstance(src, float):
                        comb.inputs[i_].default_value = src
                    else:
                        nt.links.new(src, comb.inputs[i_])
                nt.links.new(comb.outputs["Color"], emit.inputs["Color"])
                old = out.inputs["Surface"].links[0].from_socket
                nt.links.new(emit.outputs["Emission"], out.inputs["Surface"])
                return made, (old, out.inputs["Surface"])

            self._bake_pass(obj, packed, "EMIT", 1, packed_of, key="pack:" + "+".join(trio))
            arr = np.empty(self.tex * self.tex * 4, dtype=np.float32)
            packed.pixels.foreach_get(arr)
            arr = arr.reshape(-1, 4)
            for i_, ch in enumerate(trio):
                one = np.empty((arr.shape[0], 4), np.float32)   # (the channel three times and 1: no repeat's copy)
                one[:, :3] = arr[:, i_:i_ + 1]
                one[:, 3] = 1.0
                img = images[ch] = new_image(ch, True)
                img.pixels.foreach_set(one.ravel())
            bpy.data.images.remove(packed)
        cov_ = {}   # how much of each texel a material covers (every material's where a wear number asked; a
        #             layered material's own otherwise)
        for i_ in range(len(mat_names)):
            c_img = images.pop(f"matcov_{i_}", None)
            if c_img is None:
                continue
            arr = np.empty(self.tex * self.tex * 4, dtype=np.float32)
            c_img.pixels.foreach_get(arr)
            bpy.data.images.remove(c_img)
            cov_[i_] = arr[0::4].copy()
        if derived:   # each one-number channel: the materials' numbers times how much of the texel each covers
            for ch, _socket, _data in derived:
                acc = np.zeros(self.tex * self.tex, np.float32)
                for i_, n_ in enumerate(mat_names):
                    num = float(scalar_of(ch, None, None, type("M", (), {"name": n_}))[0])
                    if num:
                        acc += np.float32(num) * cov_[i_]
                one = np.empty((acc.shape[0], 4), np.float32)
                one[:, :3] = acc[:, None]
                one[:, 3] = 1.0
                img = images[ch] = new_image(ch, True)
                img.pixels.foreach_set(one.ravel())
        if "wearfac" in images:
            # a.material(wear=) ON THE PASSES (rbx_wear.mottle: it was a ramp in the material's nodes) - before
            # anything else reads them (a.texture_from, the layering): what they see is what the nodes gave
            def take(ch):
                im_ = images.pop(ch)
                b_ = np.empty(self.tex * self.tex * 4, dtype=np.float32)
                im_.pixels.foreach_get(b_)
                bpy.data.images.remove(im_)
                return b_[0::4].copy()

            fac, wm_, wr_ = take("wearfac"), take("wearmask"), take("wearrough")
            over_ = None
            if "colorover" in images:   # (what the colour had over 1: a byte pass stops there)
                ov_img = images.pop("colorover")
                over_ = np.empty(self.tex * self.tex * 4, dtype=np.float32)
                ov_img.pixels.foreach_get(over_)
                bpy.data.images.remove(ov_img)
                over_ = over_.reshape(-1, 4)[:, :3]
            col_ = np.empty(self.tex * self.tex * 4, dtype=np.float32)
            images["color"].pixels.foreach_get(col_)
            col_ = col_.reshape(-1, 4)
            ro_ = np.empty(self.tex * self.tex * 4, dtype=np.float32)
            images["rough"].pixels.foreach_get(ro_)
            ro_ = ro_.reshape(-1, 4)
            col_[:, :3], ro_[:, :3] = rbx_wear.mottle(col_[:, :3], ro_[:, :3], fac, wm_, wr_, over=over_)
            images["color"].pixels.foreach_set(col_.ravel())
            images["rough"].pixels.foreach_set(ro_.ravel())

        if self._tex_applies(group):
            self._transfer_texture(obj, group, images)
        # rounded-edge normals: a Bevel shader node feeds the BSDF normal; the bake records it in tangent space
        radius = self._edge_round()
        normal = new_image("normal", True)

        def bevel_normals(nt, bsdf, out, mat):
            bevel = nt.nodes.new("ShaderNodeBevel")
            bevel.samples = 16
            bevel.inputs["Radius"].default_value = radius
            made_, normal_ = [bevel], bevel.outputs["Normal"]
            made_ += edge_radius_input(nt, bevel.inputs["Radius"], radius)   # (each a.cad part's own asked round)
            if self.stamps:   # a.stamp: the detail stamps ride on the rounded edges
                normal_, more = self._stamp_bump(nt, normal_)
                made_ += more
            src = bsdf.inputs["Normal"]
            if src.is_linked and src.links[0].from_node.name.startswith("kit_scan_bump"):
                # a scanned material's relief rides on the rounded edges (replacing the link would bake it away)
                nt.links.new(normal_, src.links[0].from_node.inputs["Normal"])
            else:
                nt.links.new(normal_, bsdf.inputs["Normal"])
            return made_, None

        if radius > 0 or self.stamps:
            self._bake_pass(obj, normal, "NORMAL", 64, bevel_normals, key="normal")
        elif self._high is not None and self.low_budget:
            # the high-and-low route with no shader rounds: the high's own surface (its fillets, rounds, threads) into
            # the low's tangent space, as it is
            self._bake_pass(obj, normal, "NORMAL", 64, lambda nt, bsdf, out, mat: ([], None), key="normal")
        else:
            normal.generated_color = (0.5, 0.5, 1.0, 1.0)
        cover = None
        if self._high is not None:
            # where the bake rays landed on a floater (1) vs the low's own surface (0)
            cover = new_image("cover", True)

            def coverage(nt, bsdf, out, mat):
                attr = nt.nodes.new("ShaderNodeAttribute")
                attr.attribute_name = "kit_floater"
                emit = nt.nodes.new("ShaderNodeEmission")
                nt.links.new(attr.outputs["Fac"], emit.inputs["Color"])
                old = out.inputs["Surface"].links[0].from_socket
                nt.links.new(emit.outputs["Emission"], out.inputs["Surface"])
                return [attr, emit], (old, out.inputs["Surface"])

            self._bake_pass(obj, cover, "EMIT", 1, coverage, key="cover")
        ao = new_image("ao", True)
        # the high-and-low route (3D crafts S1, ahead of S3 for every build): the occlusion is measured over the texels
        # the bake WROTE (an RGBA image, empty = alpha 0) — over the whole map, the empty 40% read 0 and threw the
        # rim's shadow away (median 0.13 against 0.45) — and its rays reach a crevice's depth by default (3% of the
        # model, the comment on ao_distance in __init__): at Blender's 10 studs a fixed hub went black
        low_ao = bool(self.low_budget and group in self._low)
        if low_ao:
            bpy.data.images.remove(ao)
            ao = bpy.data.images.new(f"{obj.name}_ao", self.tex, self.tex, alpha=True)
            ao.colorspace_settings.name = "Non-Color"
            ao.pixels.foreach_set(np.zeros(self.tex * self.tex * 4, np.float32))
        ao_dist = None
        if self.surface["ao"] > 0:
            if sc.world is None:
                sc.world = bpy.data.worlds.new("BakeWorld")
            dist_was = sc.world.light_settings.distance   # (put back after the pass: never the next group's distance)
            if self.surface.get("ao_distance"):
                sc.world.light_settings.distance = self.surface["ao_distance"]
            elif low_ao:   # 3% of the MODEL (Asset size=; else this group's own size): a small group by a big one
                sc.world.light_settings.distance = self._scaled(0.03, 0.005, 1.0, 0.03 * max(max(obj.dimensions), 1e-3))
            ao_dist = sc.world.light_settings.distance
            # AO is NOT baked high-to-low (Cycles evaluates it at the low's own copy, under the floater = black).
            # Bake it on the low with the floaters standing on it as occluders (real contact shadow around a plate),
            # then the floater footprints take the floater's own (open) occlusion via the coverage mask.
            high, self._high = self._high, None
            target = getattr(self, "_bake_target", None)   # (bake groups' exploded low: its part 0 sits ON the low)
            for o_ in (high, target):
                if o_ is not None:
                    o_.hide_render = True
            clear_ = sc.render.bake.use_clear
            if low_ao:   # (no clear: the texels the bake never writes keep alpha 0 — the coverage the median uses)
                sc.render.bake.use_clear = False
            try:
                # (the high-and-low route: 128 rays - at 32 the crevice shadow's grain showed as a speckled band
                # beside the rim's bead seat, up close; its game mesh is light, its bake can take the time)
                self._bake_pass(obj, ao, "AO", 128 if (self.low_budget and group in self._low) else 32,
                                lambda nt, bsdf, out, mat: ([], None), key="ao")
            finally:
                sc.render.bake.use_clear = clear_
                sc.world.light_settings.distance = dist_was
                for o_ in (high, target):
                    if o_ is not None:
                        o_.hide_render = False
                self._high = high
        if os.environ.get("KIT_BAKE_DEBUG"):
            # the raw passes before any compositing (find which pass a bake artifact comes from)
            # (a COPY is saved: Image.save(filepath=) turns the bake image into a file image with no pixels in memory,
            # and the composite below then has nothing to read)
            for channel, img in [*images.items(), ("normal", normal), ("ao", ao)] + ([("cover", cover)] if cover else []):
                buf = np.empty(len(img.pixels), dtype=np.float32)
                img.pixels.foreach_get(buf)
                dbg = bpy.data.images.new(f"kit_raw_{channel}", img.size[0], img.size[1], alpha=True,
                                          float_buffer=img.is_float)
                dbg.colorspace_settings.name = img.colorspace_settings.name
                dbg.pixels.foreach_set(buf)
                dbg.filepath_raw = os.path.join(TEXTURES, f"{obj.name}_raw_{channel}.png")
                dbg.file_format = "PNG"
                dbg.save()
                bpy.data.images.remove(dbg)

        t_comp = time.time()

        def px(img):
            a = np.empty(self.tex * self.tex * 4, dtype=np.float32)
            img.pixels.foreach_get(a)
            return a.reshape(self.tex, self.tex, 4)

        color, rough, nrm = px(images["color"]), px(images["rough"]), px(normal)
        # THE LAYERING'S ARRAYS (2026-11-13: the same bytes out, 28 s -> 16 s of layering at 4096): the colour without
        # its alpha, one contiguous RGB array (every step read it through a view four floats wide); the roughness
        # and - below - the metalness as ONE channel when their three are the same (every step did the same sum
        # three times). Every `[..., :3]` below reads and writes them whole; the alphas go back on at the end
        color_a, color = color[..., 3:4].copy(), np.ascontiguousarray(color[..., :3])
        rough_a, rough = rough[..., 3:4].copy(), rbx_wear.one_channel(rough)
        if self._high is not None and self.low_budget and group in (getattr(self, "_low", None) or {}):
            # (a baked texel tilted past LOW_NORMAL_Z_MIN: a ray that fell past the low's edge -> its neighbours' mean)
            nrm, calmed = calm_normals(nrm, LOW_NORMAL_Z_MIN)
            if calmed:
                normal.pixels.foreach_set(nrm.ravel())
                self._low[group]["normal_texels_calmed"] = calmed
        if "varymask" in images:   # (a.material(vary=): the base colour's own variation, before light and wear)
            vm_ = np.clip(px(images.pop("varymask"))[..., :1], 0, 1)
            color[..., :3] = rbx_wear.vary(color[..., :3], px(images.pop("varylo"))[..., :1],
                                           px(images.pop("varymid"))[..., :1], vm_)
        # SIGNED CURVATURE from the baked normal map (how texturing tools derive it): the divergence of the
        # tangent-space normal. Convex (> 0) = edges that get knocked and rubbed -> wear; concave (< 0) = inside
        # corners, recesses, panel lines -> dirt, never wear. Smoothed at two scales (the bevel bake is stochastic:
        # used raw it turns every edge into speckle).
        tnx, tny = nrm[..., 0] * 2 - 1, nrm[..., 1] * 2 - 1
        div = np.gradient(tnx, axis=1) + np.gradient(tny, axis=0)  # Blender pixel rows run bottom-up (+V)
        curv = 0.6 * _blur(div, 1) + 0.4 * _blur(div, 4)
        ref = float(np.percentile(np.abs(curv), 99.0)) or 1.0
        curv = np.clip(curv / ref, -1, 1)
        convex = np.clip(curv * 1.4, 0, 1)[..., None]
        concave = np.clip(-curv * 1.4, 0, 1)[..., None]
        if cover is not None and self.surface["ao"] > 0:
            occ_px = px(ao)
            cov = np.clip(px(cover)[..., :1], 0, 1)
            occ_px[..., :3] = occ_px[..., :3] * (1 - cov) + cov  # a floater top is open to the sky
            ao.pixels.foreach_set(occ_px.ravel())
            bpy.data.images.remove(cover)
        occ = px(ao)[..., :1] if self.surface["ao"] > 0 else np.ones_like(convex)
        if self.surface["ao"] > 0:
            # an UNTRUSTWORTHY occlusion map: most of a real object's surface is open to the sky (median occlusion
            # 0.8+); one that reads buried nearly everywhere is a broken bake — a generated shell's faces turned inward
            # on the way here: the made extinguisher baked 171 -> 42 red, the street lamp's black 28 -> 9 (with the
            # darkening off: 170, its true red). Its darkening is skipped, said in the facts
            # ("covered", never "used": that name is this function's set of materials — shadowed, the bake crashed)
            if low_ao:   # (the texels the bake wrote: alpha 1)
                covered = px(ao)[..., 3:4] > 0.5
            else:
                covered = (color_a > 0.5 if (color_a > 0.5).any()
                           else np.ones_like(occ, bool))
            med = float(np.median(occ[covered])) if covered.any() else 1.0
            self._ao_check = getattr(self, "_ao_check", {})
            self._ao_check[obj.name] = round(med, 3)
            if med < AO_TRUSTED_MEDIAN:
                occ = np.ones_like(occ)
            else:
                color[..., :3] *= 1 - self.surface["ao"] * (1 - occ)
            if low_ao:   # said in the facts (facts.low.<group>.occlusion): applied or thrown away, and why
                self._low[group]["occlusion"] = {
                    "applied": med >= AO_TRUSTED_MEDIAN, "median": round(med, 3), "strength": self.surface["ao"],
                    "distance_studs": round(ao_dist, 4),
                    "covered_share": round(float(covered.mean()), 3)}
        exposed = np.clip((occ - 0.55) / 0.4, 0, 1)  # 0 deep in a crevice: nothing rubs there
        wear = self.surface["edge_wear"]
        metal = px(images["metal"])  # (read before the wear: polished edges raise it)
        metal_a, metal = metal[..., 3:4].copy(), rbx_wear.one_channel(metal)
        # crc32, not hash(): Python salts str hashes per process, so the wear moved on every build (and build_id with it)
        rng = np.random.default_rng(zlib.crc32(obj.name.encode()))
        places_ = self._texel_places(obj) if self.surface.get("noise_3d") else None
        ppm3_ = self._px_per_mm(obj) if places_ is not None else None
        if places_ is not None and not ppm3_:
            places_ = None
        if places_ is not None and getattr(self, "_trim_spec", None) and self._trim_spec.get("tile"):
            # A TILE's noise drawn on a flat torus (rbx_wear.wrap_xz: 4D): it repeats along x AND z as baked - no
            # cross-fade smearing its edges (card s4wc)
            span_ = float(self._trim_spec["studs"]) * float(self.mm_per_stud or 280.0)
            places_ = (rbx_wear.wrap_xz(places_[0], span_, span_), places_[1])
            self._trim_spec["wrapped"] = True
        elif places_ is not None and getattr(self, "_trim_spec", None) and not self._trim_spec.get("tile"):
            # A TRIM SHEET's noise drawn on a LOOP its width long (rbx_wear.wrap_x): it repeats along the sheet
            # exactly - no cross-fade at its ends, no ghost of one strip over another (card fczy)
            places_ = (rbx_wear.wrap_x(places_[0], float(self._trim_spec["studs"]) * float(self.mm_per_stud or 280.0)),
                       places_[1])
            self._trim_spec["wrapped"] = True

        def noise_(octaves=4, cells=6):
            """a noise field over the map (_fbm), or - noise_3d - the same field at each texel's place on the model"""
            if places_ is None:
                return _fbm(self.tex, rng, octaves, cells)
            return rbx_wear.fbm3(places_[0], places_[1], int(rng.integers(1 << 30)), octaves, (self.tex / cells) / ppm3_)

        n1, n2 = noise_(), noise_()
        breakup = np.clip((n1[..., None] - 0.38) / 0.24, 0, 1)  # large-scale grunge: wear comes in patches
        n3 = noise_(3, 28)[..., None]  # mid-scale: the ragged shape of a chip
        # how far wear REACHES from a convex edge into the face (paint flakes a few texels in, not a 1 px line)
        reach = np.clip(_blur(convex[..., 0], 3) * 2.4, 0, 1)[..., None]
        # polished edges: convex + exposed + broken up (never a chalk outline round every face and recess).
        # Rubbed METAL moves toward bare steel: lighter, more metallic, smoother. Rubbed wood, plastic or rubber does
        # not turn into steel (that read as grey chalk on every board edge): it only lightens a little, in its own hue.
        polish = np.clip(convex * 1.3, 0, 1) * exposed * (0.35 + 0.65 * breakup)
        m0 = np.clip(metal[..., :1], 0, 1)  # how metallic the surface is
        to_steel = np.maximum(color[..., :3], 0.55) - color[..., :3]  # toward bare steel ~0.55
        # a BRIGHT metal (stainless, chrome, aluminium) is already lighter than bare steel: rubbed, its edges burnish a
        # little lighter still than the brushed flats around them (+0.25 at the most-rubbed edge) — moving toward 0.55
        # left a stainless slide (0.62) untouched: "completely clean", the judge, 54.5
        bright = np.clip((color[..., :3].mean(-1, keepdims=True) - 0.45) / 0.15, 0, 1)
        to_steel = to_steel * (1 - bright) + (np.minimum(color[..., :3] + 0.25, 0.95) - color[..., :3]) * bright
        color[..., :3] += (to_steel * m0 + color[..., :3] * 0.22 * (1 - m0)) * polish * 0.9 * wear
        metal[..., :3] = np.clip(metal[..., :3] + polish * 0.8 * wear * m0, 0, 1)
        rough[..., :3] = np.clip(rough[..., :3] - polish * 0.5 * wear * m0, 0.05, 1)
        chipped = None
        helpers_ = {}
        relief_ = [None]   # the layers' slopes together (a.material(layers=): thick_mm) - into the normal map
        if self._maps_out:   # (a.mesh_maps(): the maps the layering reads, kept as files)
            self._maps_write(obj, group, convex, concave, occ, cov_)

        def helper(ch):
            """a helper pass (lowmask, upmask), read once: the kit's own layers and a material's share it"""
            if ch not in helpers_:
                helpers_[ch] = px(images.pop(ch))[..., :1] if ch in images else None
            return helpers_[ch]

        def stack():
            """A MATERIAL'S OWN LAYERS (a.material(layers=), rbx_layers), in the order written - after the chips and
            the grime, before the dust. Each has its own noise (its own seed: no other layer's patches move, nor
            the kit's wear) and is laid on its own material's texels alone"""
            nonlocal color, rough, metal
            if self._style_specs:   # (a.stylise: the light painted into the colour; the surface left matt)
                style_ = self._style_map(obj, group)
                if style_ is not None:
                    tone_, on_, rough_ = style_
                    color[..., :3] *= rbx_paint.to_srgb(tone_).astype(np.float32)
                    rough[..., :3] = np.where(on_, rough_, rough[..., :3])
                    metal[..., :3] = np.where(on_, 0.0, metal[..., :3])
            if self._paint_specs:   # (a.vertex_paint: multiplied into the colour, under every layer)
                paint_ = self._paint_map(obj, group)
                if paint_ is not None:   # (the buffer is sRGB: the paint goes in as sRGB, the product is the same)
                    color[..., :3] *= rbx_paint.to_srgb(paint_).astype(np.float32)
            if not layered and not unlaid:
                return
            up_ = helper("upmask")
            lmaps = {"convex": convex, "concave": concave, "occ": occ, "exposed": exposed, "reach": reach,
                     "up": None if up_ is None else np.clip(up_, 0, 1), "low": helper("lowmask"),
                     "chipped": chipped}
            placed_ = sorted({d["where"][len(rbx_layers.PLACED):] for ls in layered.values() for d in ls
                              if str(d["where"]).startswith(rbx_layers.PLACED)})
            if placed_:   # (a.mask: masks the script placed, each on this group's own map)
                lmaps["masks"] = self._placed_maps(obj, group, placed_)
            if any(d["where"] in ("radial", "radial_out") for ls in layered.values() for d in ls):
                lmaps["places"] = places_ if places_ is not None else self._texel_places(obj)   # (each texel's place)
            cut_ = len(self.name) + 1
            said_ = {}
            # (what the occlusion left of the colour under a layer: `occ` is 1 where it was not applied)
            shade_ = (1 - self.surface["ao"] * (1 - occ)).astype(np.float32)
            # (a layer's thickness is millimetres: the map's texels per mm make it a slope - measured only where
            # a layer has one)
            ppm_ = self._px_per_mm(obj) if any(d.get("thick_mm") for ls in layered.values() for d in ls) else None
            for i_, n_ in enumerate(mat_names):
                if n_ not in layered or i_ not in cov_:
                    continue
                short = n_[cut_:] if n_.startswith(self.name + "_") else n_
                cov2 = cov_[i_].reshape(self.tex, self.tex, 1)
                rows = []
                for lay, seed_ in zip(layered[n_], rbx_layers.seeds(obj.name, short, layered[n_])):
                    m_, f_ = rbx_layers.mask(
                        rbx_layers.field(lay["where"], lmaps, lay.get("axis")),
                        lambda seed_=seed_, lay=lay: rbx_layers.noise(self.tex, np.random.default_rng(seed_),
                                                                      lay["grain"], places_, ppm3_),
                        cov2, lay["amount"], lay["breakup"])
                    if f_["covered"]:
                        color, rough, metal = rbx_layers.apply(color, rough, metal, m_, lay, shade_)
                    row_ = {"layer": lay["kind"], "where": lay["where"], "asked": lay["amount"], **f_}
                    if lay.get("thick_mm") and f_["covered"] and ppm_:
                        # ITS RELIEF: the mask times its thickness, its top uneven (a noise of its own); its slope
                        # taken on its own material's texels (no cliff where the material ends)
                        h_ = rbx_layers.height(m_, lay["thick_mm"], rbx_layers.top_noise(
                            self.tex, np.random.default_rng([seed_, 1]), lay["thick_mm"], ppm_, places_))
                        gx_, gy_ = rbx_layers.slopes(h_, ppm_, cov2 > 0.5)
                        t_ = rbx_layers.tilts(*rbx_layers.hold(gx_, gy_), m_)
                        row_.update(thick_mm=lay["thick_mm"], tilt_deg=max(t_.values()), bank_deg=t_["bank"],
                                    top_deg=t_["top"])
                        relief_[0] = (gx_, gy_) if relief_[0] is None else (relief_[0][0] + gx_, relief_[0][1] + gy_)
                    rows.append(row_)
                said_[short] = rows
            if relief_[0] is not None:   # (the layers' slopes together, held once, into the tangent-space normal)
                nrm[..., :3] = rbx_layers.raised(nrm, *rbx_layers.hold(*relief_[0]))
            for n_ in unlaid:   # (a layered material this group's passes cannot tell from the others: said, not laid)
                said_[n_[cut_:] if n_.startswith(self.name + "_") else n_] = [
                    {"layer": d["kind"], "where": d["where"], "asked": d["amount"], "eligible": 0.0, "covered": 0.0,
                     "not_laid": "its material is not one of this group's own"} for d in info[n_]["layers"]]
            self._layer_facts[group] = said_

        if story:
            # paint chipping: worn through where edges are sharp AND the noise says so, more where chip is high
            chip = px(images.pop("chipmask"))[..., :1]
            under = px(images.pop("under"))[..., :3]
            grime = px(images.pop("grimemask"))[..., :1]
            score = reach * exposed * 0.95 + (n3 - 0.5) * 0.9 + (breakup - 0.5) * 0.35
            painted = (chip[..., 0] > 0.001) & (color[..., :3].sum(-1) > 0.0)
            if painted.any():
                target = float(np.clip(chip[..., 0][painted].mean() * 0.145, 0.0, 0.25))
                cut_at = float(np.percentile(score[..., 0][painted], 100 * (1 - target))) if target > 0 else 9.0
            else:
                cut_at = 9.0
            chipped = np.clip((score - cut_at) / 0.05 + 0.5, 0, 1) * (chip > 0.001)
            color[..., :3] = color[..., :3] * (1 - chipped) + under * chipped
            metal[..., :3] = metal[..., :3] * (1 - chipped) + chipped
            rough[..., :3] = rough[..., :3] * (1 - chipped) + 0.32 * chipped
            # grime: dirt in concave corners and where occlusion is deep, broken up by noise
            g = grime * np.clip(concave * 1.1 + (1 - occ) * 1.6, 0, 1) * (0.5 + 0.8 * n2[..., None])
            # ...and dirt settles LOW on the object (a soft gradient, broken by noise)
            low = helper("lowmask")
            g = np.clip(g + grime * np.clip(low - 0.35, 0, 1) ** 1.5 * (0.35 + 0.65 * n2[..., None]) * 0.9, 0, 1)
            # (an sRGB-ENCODED dark brown — 41 / 33 / 26 of 255 — as the colour buffer holds it: grime DARKENS, as asked
            # (audited 2026-10-10 beside rbx_wear's sRGB fix; the chips' `under` is baked into an sRGB image like the
            # colour, the same space). On a finish already that dark it cannot show: a dark finish's wear is burnish /
            # rub, lighter — dust in a black gun's serrations is a design call for the owner, not this constant)
            dirt = np.array([0.16, 0.13, 0.1], dtype=np.float32)
            if "dustmask" in images:   # (grime_tone="dust": a LINEAR grey-beige, encoded for this sRGB buffer)
                dm_ = np.clip(px(images.pop("dustmask"))[..., :1], 0, 1)
                dust = np.array([rbx_wear.to_srgb(c) for c in rbx_wear.DUST_TONE], dtype=np.float32)
                dirt = dirt * (1 - dm_) + dust * dm_
            if "stainmask" in images:   # (grime_tone="stain": a LINEAR ochre-brown, encoded for this sRGB buffer)
                sm_ = np.clip(px(images.pop("stainmask"))[..., :1], 0, 1)
                stain = np.array([rbx_wear.to_srgb(c) for c in rbx_wear.STAIN_TONE], dtype=np.float32)
                dirt = dirt * (1 - sm_) + stain * sm_
            cm = {k: np.clip(px(images.pop(f"contact_{k}"))[..., :1], 0, 1) for k in kinds}
            if "hand" in cm:   # a hand wipes the grime off what it holds
                g = g * (1 - 0.85 * cm["hand"])
            if "ground" in cm:   # ...and where it rests, dirt and scuffs gather (broken up: never a painted band)
                g = np.clip(g + cm["ground"] * (0.35 + 0.65 * n2[..., None]) * 0.8, 0, 1)
            color[..., :3] = color[..., :3] * (1 - 0.65 * g) + dirt * 0.65 * g
            rough[..., :3] = np.clip(rough[..., :3] + 0.3 * g, 0, 1)
            stack()
            if "dustlayer" in images:
                # DUST on the upward faces (the world-space normal, as AAA texturing tools place it): a soft ramp from
                # ~40 deg off level, deeper in recesses, wiped off the edges, broken by noise
                dl = np.clip(px(images.pop("dustlayer"))[..., :1], 0, 1)
                up = np.clip(helper("upmask"), 0, 1)
                dmask = rbx_wear.dust_mask(up, concave, convex, n2[..., None]) * dl
                dust_c = np.array([rbx_wear.to_srgb(c) for c in rbx_wear.DUST_TONE], dtype=np.float32)
                color[..., :3] = color[..., :3] * (1 - 0.7 * dmask) + dust_c * 0.7 * dmask
                rough[..., :3] = np.clip(rough[..., :3] + 0.35 * dmask, 0, 1)
                metal[..., :3] = metal[..., :3] * (1 - 0.85 * dmask)
            if "drip" in cm:   # streaks run down from fittings (rbx_wear.drip: rust-and-grime, duller, a film on metal)
                color[..., :3], rough[..., :3], metal[..., :3] = rbx_wear.drip(color[..., :3], rough[..., :3],
                                                                               metal[..., :3], cm["drip"])
            if cm:
                # USE: polish and smudges under the hand, worn flats and burnished edges where it rubs (rbx_wear, the
                # same strokes a material's life draws — here where the use IS, whatever the material asks)
                band_c = rbx_wear.edge_band(convex[..., 0], self._px_per_mm(obj), width_mm=2.0)[..., None]
                if "hand" in cm:
                    hm = cm["hand"]
                    blobs_c = noise_(3, 14)[..., None]
                    color[..., :3], rough[..., :3] = rbx_wear.smudge(color[..., :3], rough[..., :3], blobs_c,
                                                                     exposed * hm, 0.8)
                    color[..., :3], rough[..., :3] = rbx_wear.burnish(color[..., :3], rough[..., :3],
                                                                      band_c * hm * (0.5 + 0.5 * breakup))
                if "rub" in cm:
                    rmk = cm["rub"]
                    wide_c = rbx_wear.patches(noise_(2, 5)[..., None])
                    color[..., :3], rough[..., :3] = rbx_wear.rub(color[..., :3], rough[..., :3], rmk * wide_c * exposed)
                    color[..., :3], rough[..., :3] = rbx_wear.burnish(color[..., :3], rough[..., :3], band_c * rmk)
                self._contact_facts[obj.name] = {k: round(float((m_ > 0.5).mean()), 4) for k, m_ in cm.items()}  # (of the map)
            if handled:
                # a dark finish's wear (rbx_wear): rubbed edges toward a satin grey — the edge band a few texels wide
                # (reach), where exposed, in patches — and handling marks on the open flats
                bm_ = np.clip(px(images.pop("burnishmask"))[..., :1], 0, 1)
                sm_ = np.clip(px(images.pop("smudgemask"))[..., :1], 0, 1)
                bw_ = max([v.get("burnish_mm", 1.0) for v in info.values() if v["mat"] in used and v.get("burnish", 0) > 0]
                          or [1.0])   # (the group's burnished materials' widest band, mm at any map size)
                band = rbx_wear.edge_band(convex[..., 0], self._px_per_mm(obj), width_mm=bw_)[..., None]
                rub = band * exposed * (0.4 + 0.6 * breakup) * bm_
                color[..., :3], rough[..., :3] = rbx_wear.burnish(color[..., :3], rough[..., :3], rub)
                blobs = noise_(3, 14)[..., None]
                flat = (1 - np.clip(convex * 2.0, 0, 1)) * exposed
                color[..., :3], rough[..., :3] = rbx_wear.smudge(color[..., :3], rough[..., :3], blobs, flat, sm_)
                if "rubmask" in images:   # worn FLATS: broad patches where exposed (a holster, a hand)
                    rm_ = np.clip(px(images.pop("rubmask"))[..., :1], 0, 1)
                    wide = rbx_wear.patches(noise_(2, 5)[..., None])
                    color[..., :3], rough[..., :3] = rbx_wear.rub(color[..., :3], rough[..., :3], rm_ * wide * exposed)
        if not story:
            stack()
        for kind in patterned:
            # machined micro-relief: height field -> tangent-space slope added to the normal map; grooves darker
            pm = np.clip(px(images.pop(f"pattern_{kind}"))[..., :1], 0, 1)
            scale = max(v.get("pattern_scale", 1.0) for v in info.values() if v.get("pattern") == kind and v["mat"] in used)
            real_mm = next((v["pattern_mm"] for v in info.values()
                            if v.get("pattern") == kind and v["mat"] in used and v.get("pattern_mm")), None)
            base = {"hex": 170, "weave": 300, "grid": 220, "brushed": 170, "coat": 170, "engraved": 40, "checkering": 200,
                    "stipple": 260, "knurl": 300, "pebble": 180, "pyramids": 160, "lathe": 300, "flake": 400}[kind]  # cells per width
            cell = max(2.5, self.tex / base * scale)
            ppm = self._px_per_mm(obj) if real_mm else None
            if ppm:  # a REAL pitch: its cell from the group's measured texture density (px of map per mm of surface)
                cell = max(2.5, real_mm * ppm)
                self._pattern_facts.setdefault(obj.name, {})[kind] = {"pitch_mm": real_mm, "px_per_mm": round(ppm, 2),
                                                                      "cell_px": round(cell, 2),
                                                                      "resolved": cell >= 4.0}
            axis_ = next((v.get("pattern_axis") for v in info.values()
                          if v.get("pattern") == kind and v["mat"] in used and v.get("pattern_axis") is not None), None)
            if kind in rbx_wear.PATTERNS3 or (kind == "brushed" and axis_ is not None):
                # ON THE MODEL (rbx_wear.pattern3): rings round a real axis, flakes in space, streaks along a real
                # direction - the same over every UV seam; its pitch in mm (real_mm, else the cell at this map)
                at_ = places_ if places_ is not None else self._texel_places(obj)
                ppm3 = self._px_per_mm(obj)
                if at_ is None or not ppm3:
                    raise ValueError(f'pattern="{kind}": the group {group} has no UVs to place it on the model')
                pitch_ = float(real_mm) if real_mm else cell / ppm3
                hgt = rbx_wear.pattern3(kind, at_[0], at_[1], pitch_, axis_)[..., None]
                self._pattern_facts.setdefault(obj.name, {})[kind] = {
                    "on_the_model": True, "pitch_mm": round(pitch_, 4), "px_per_mm": round(ppm3, 2),
                    "cell_px": round(pitch_ * ppm3, 2), "resolved": pitch_ * ppm3 >= 4.0,
                    **({"axis": str(axis_)} if axis_ is not None else {})}
            else:
                hgt = _pattern(kind, self.tex, cell)[..., None]
            deep = max(v.get("pattern_depth", 1.0) for v in info.values() if v.get("pattern") == kind and v["mat"] in used)
            gy, gx = np.gradient(hgt[..., 0])
            strength = {"hex": 1.6, "weave": 0.9, "grid": 1.4, "brushed": 0.4, "coat": 0.5, "engraved": 1.3,
                        "checkering": 1.6, "stipple": 1.0, "knurl": 1.6, "pebble": 0.8, "pyramids": 1.5,
                        "lathe": 0.5, "flake": 0.6}[kind]
            nv = nrm[..., :3] * 2 - 1
            nv[..., 0] -= gx * strength * deep * pm[..., 0]
            nv[..., 1] -= gy * strength * deep * pm[..., 0]
            nv /= np.linalg.norm(nv, axis=-1, keepdims=True) + 1e-6
            nrm[..., :3] = nv * 0.5 + 0.5
            # (pyramids 0.32: the floor between raised squares sits in their shadow — the Glock photo's grip reads as bold
            # squares on dark lines; at 0.14 the judges saw a faint fine texture, the AO bake sees no pattern relief)
            color[..., :3] *= 1 - pm * (1 - hgt) * min(deep, 2.5) * {"hex": 0.22, "weave": 0.08, "grid": 0.18, "brushed": 0.06, "coat": 0.05,
                                                    "engraved": 0.5, "checkering": 0.15, "stipple": 0.10, "knurl": 0.18,
                                                    "pebble": 0.06, "pyramids": 0.32, "lathe": 0.04,
                                                    "flake": 0.0}[kind]
            rough[..., :3] = np.clip(rough[..., :3] + pm * (1 - hgt) * 0.12 - pm * hgt * 0.03, 0.05, 1)
        if patterned or relief_[0] is not None:
            normal.pixels.foreach_set(nrm.ravel())
        if wear > 0:
            # fine scratches: short bright, smoother strokes (handled surfaces get scuffed)
            scr = _scratches(self.tex, rng, int(220 * wear))
            rough[..., :3] = np.clip(rough[..., :3] - 0.22 * scr[..., None] * wear, 0.05, 1)
            color[..., :3] = np.clip(color[..., :3] + 0.06 * scr[..., None] * wear, 0, 1)
        so_ = self.surface.get("spec_occ", 0)
        if so_ > 0:
            # specular occlusion: where the occlusion map is dark (a slot, under a guard, a seam), the surface reflects
            # less - rougher, less metallic. An untrusted or skipped occlusion map is all 1 here: nothing changes
            rough[..., :3], metal[..., :3], cav_ = rbx_wear.spec_occlusion(rough[..., :3], metal[..., :3], occ, so_)
            touched_ = (cav_[..., 0] > 0.05) & (color_a[..., 0] > 0.5)
            self._spec_occ[obj.name] = round(float(touched_.sum()) / max(1, int((color_a[..., 0] > 0.5).sum())), 4)
        # the finished roughness map, material by material: does each surface vary (critic: roughness_variation)?
        self._rough_zones[obj.name] = self._measure_rough(obj, rough[..., 0], info)
        if self._proj_prep and getattr(self, "_bake_group", None) is not None:
            # the reference pictures and decals (a.project / a.decal) over everything: their own light, wear and
            # dirt are the real ones (rbx_project: helper bakes + a depth render per picture, then numpy)
            t_p = time.time()
            color[..., :3], self._proj_facts[self._bake_group], bumped = rbx_project.paint(
                self, obj, self._bake_group, color[..., :3], nrm)
            if bumped:  # (a detail projection's bump=: its fine structure as relief)
                normal.pixels.foreach_set(nrm.ravel())
            t_comp += self._lap("bake:project", t_p) - t_p
        if "stampcav" in images:   # a.stamp's recesses: dark and a little rougher (dirt in the slot), as AO would
            cav = np.clip(px(images.pop("stampcav"))[..., :1], 0, 1)
            color[..., :3] = color[..., :3] * (1 - STAMP_CAVITY_DARK * cav)
            rough[..., :3] = np.clip(rough[..., :3] + 0.12 * cav, 0, 1)
        for ch_, a_, al_ in (("color", color, color_a), ("rough", rough, rough_a), ("metal", metal, metal_a)):
            full = np.empty((self.tex, self.tex, 4), np.float32)   # (one channel or three, and its own alpha back)
            full[..., :3] = a_
            full[..., 3:] = al_
            images[ch_].pixels.foreach_set(full.ravel())
        images["normal"] = normal
        t_comp = self._lap("bake:composite", t_comp)
        for channel, img in images.items():
            img.filepath_raw = os.path.join(TEXTURES, f"{obj.name}_{channel}.png")
            img.file_format = "PNG"
            img.save()
        self._lap("bake:save", t_comp)
        bpy.data.images.remove(ao)

        alpha = min(v["alpha"] for v in self.mats.values() if v["mat"] in used)
        strength = max(glow.values()) if glow else 0
        self._apply_baked(obj, images, alpha, strength)
        return {ch: _rel(images[ch].filepath_raw) for ch in images}, alpha, strength

    def _tex_applies(self, group):
        """does a.texture_from paint this group? (groups=None: all; a game version's main mesh, cut into main_2.. and
        detail by kit optimize, is still "main")"""
        tf = self._texture_from
        if not tf:
            return False
        if tf["groups"] is None:
            return True
        cut = self.optimize_of and (group == "detail" or (group.startswith("main_") and group[5:].isdigit()))
        return ("main" if cut else group) in tf["groups"]

    def _transfer_texture(self, obj, group, images):
        """a.texture_from: the painted mesh's base colour / roughness / metallic onto obj's atlas, by the closest
        surface — a selected-to-active bake from the painted mesh, which lies ON obj's surface (the cage starts
        `distance` out, a ray may travel 2.5x that) — then mixed into images (the kit's raw maps) where a ray found it.
        One more bake on obj alone, without margin, marks the atlas's own texels: the coverage is counted on those."""
        import numpy as np

        import rbx_texture

        tf, sc, t0 = self._texture_from, self.scene, time.time()
        had = {k: set(getattr(bpy.data, k)) for k in ("objects", "meshes", "materials", "images", "textures")}
        bpy.ops.import_scene.gltf(filepath=tf["path"], merge_vertices=False)
        new = [o for o in bpy.data.objects if o not in had["objects"]]
        made = []

        def image(kind, data):
            img = bpy.data.images.new(f"{obj.name}_tex_{kind}", self.tex, self.tex, alpha=False)
            if data:
                img.colorspace_settings.name = "Non-Color"
            made.append(img)
            return img

        def px(img):
            a = np.empty(self.tex * self.tex * 4, dtype=np.float32)
            img.pixels.foreach_get(a)
            return a.reshape(self.tex, self.tex, 4)

        def emitting(nt, value):
            """the material's surface swapped for an emission of value (a socket or an RGBA) -> (nodes, relink)"""
            out = next((n for n in nt.nodes if n.type == "OUTPUT_MATERIAL" and n.is_active_output), None) or \
                next(n for n in nt.nodes if n.type == "OUTPUT_MATERIAL")
            emit = nt.nodes.new("ShaderNodeEmission")
            if isinstance(value, tuple):
                emit.inputs["Color"].default_value = value
            else:
                nt.links.new(value, emit.inputs["Color"])
            old = out.inputs["Surface"].links[0].from_socket if out.inputs["Surface"].is_linked else None
            nt.links.new(emit.outputs["Emission"], out.inputs["Surface"])
            return [emit], ((old, out.inputs["Surface"]) if old is not None else None)

        high, depth, margin = self._high, self.floater_depth, sc.render.bake.margin
        try:
            meshes = [o for o in new if o.type == "MESH" and len(o.data.polygons)]
            if not meshes:
                raise ValueError(f"texture_from: {tf['rel']} holds no mesh")
            if len(meshes) > 1:
                bpy.ops.object.select_all(action="DESELECT")
                for o in meshes:
                    o.select_set(True)
                bpy.context.view_layer.objects.active = meshes[0]
                bpy.ops.object.join()
            src = meshes[0]
            src_mats = {m for m in src.data.materials if m}
            if not src_mats:
                raise ValueError(f"texture_from: {tf['rel']} has no material (no painted maps)")
            dist = tf["distance"]
            if dist is None:  # (the painted mesh IS the build's surface: float noise apart)
                dist = min(max(0.001 * max(obj.dimensions), 0.0005), 0.02)
            dist = max(dist, (getattr(self, "_opt_cage", None) or {}).get(group, 0.0))  # a game version's cut
            self._high, self.floater_depth = src, dist

            def channel_of(socket_name):
                def setup(nt, bsdf, out, mat):
                    if mat not in src_mats:
                        return [], None  # (obj's own materials: they only hold the bake's target image)
                    p = next((n for n in nt.nodes if n.type == "BSDF_PRINCIPLED"), None)
                    if p is None:
                        return emitting(nt, (0.5, 0.5, 0.5, 1.0))
                    s = p.inputs[socket_name]
                    if s.is_linked:
                        return emitting(nt, s.links[0].from_socket)
                    v = s.default_value
                    return emitting(nt, tuple(v) if hasattr(v, "__len__") else (float(v), float(v), float(v), 1.0))
                return setup

            def packed(nt, bsdf, out, mat):  # R = roughness, G = metallic, B = 1 (the ray found the painted surface)
                if mat not in src_mats:
                    return [], None
                p = next((n for n in nt.nodes if n.type == "BSDF_PRINCIPLED"), None)
                comb = nt.nodes.new("ShaderNodeCombineColor")
                for i_, name in ((0, "Roughness"), (1, "Metallic")):
                    s = p.inputs[name] if p is not None else None
                    if s is not None and s.is_linked:
                        nt.links.new(s.links[0].from_socket, comb.inputs[i_])
                    else:
                        comb.inputs[i_].default_value = float(s.default_value) if s is not None else 0.5
                comb.inputs[2].default_value = 1.0
                nodes, relink = emitting(nt, comb.outputs["Color"])
                return [comb, *nodes], relink

            col, pack = image("color", False), image("pack", True)
            self._bake_pass(obj, col, "EMIT", 1, channel_of("Base Color"))
            self._bake_pass(obj, pack, "EMIT", 1, packed)
            # the atlas's own texels (obj alone, no margin): where the coverage is counted
            self._high = None
            sc.render.bake.margin = 0
            island = image("island", True)
            self._bake_pass(obj, island, "EMIT", 1, lambda nt, bsdf, out, mat: emitting(nt, (1.0, 1.0, 1.0, 1.0)))
            p = px(pack)
            hit = p[..., 2]

            def one(a):
                o = np.repeat(a[..., None], 4, axis=2)
                o[..., 3] = 1.0
                return o

            src_maps = {"color": px(col), "rough": one(p[..., 0]), "metal": one(p[..., 1])}
            kit = {ch: px(images[ch]) for ch in tf["channels"]}
            facts = rbx_texture.facts(kit, src_maps, hit, px(island)[..., 0], tf["channels"])
            for ch in tf["channels"]:
                images[ch].pixels.foreach_set(rbx_texture.mix(kit[ch], src_maps[ch], hit, tf["mix"]).ravel())
            self._tex_facts[group] = {"source": tf["rel"], "mix": tf["mix"], "channels": list(tf["channels"]),
                                      "distance": round(dist, 5), **facts, "seconds": round(time.time() - t0, 2)}
        finally:
            self._high, self.floater_depth, sc.render.bake.margin = high, depth, margin
            # everything the import brought and the transfer's own images: gone again (objects before their meshes)
            for kind in ("objects", "meshes", "materials", "images", "textures"):
                coll = getattr(bpy.data, kind)
                for x in [x for x in coll if x not in had[kind]]:
                    coll.remove(x)
        self._lap("bake:texture_from", t0)

    def _game_fidelity(self, facts, master_blend=None, own_colour=False):
        """game_fidelity (an error): the saved game version against its master — albedo and shading normals from the
        same 6 cameras (kit/blender/game_fidelity.py, its own Blender: it opens both .blend files) -> the check.
        master_blend + own_colour: the high-and-low route's low against its own HIGH (<name>_high.blend), whose
        colour is its materials' own"""
        import subprocess  # noqa: PLC0415

        out = os.path.join(RENDERS, f"{self.name}.fidelity")
        cmd = [bpy.app.binary_path, "-b", "--factory-startup", os.path.join(EXPORTS, f"{self.name}.blend"), "-P",
               os.path.join(os.path.dirname(os.path.abspath(__file__)), "game_fidelity.py"), "--",
               master_blend or os.path.join(EXPORTS, f"{self.optimize_of}.blend"), out,
               "--mm", str(float(getattr(self, "mm_per_stud", None) or 280.0))]  # (the close-up pass's millimetres)
        if own_colour:
            cmd.append("--master-own-colour")
        verdict = None
        try:
            run = subprocess.run(cmd, capture_output=True, text=True, timeout=900)
            for line in reversed(run.stdout.splitlines()):
                if line.startswith("{"):
                    verdict = json.loads(line)
                    break
        except (OSError, ValueError, subprocess.SubprocessError) as e:
            verdict = {"status": "fail", "summary": f"game_fidelity could not run: {type(e).__name__}: {e}"}
        verdict = verdict or {"status": "fail", "summary": "game_fidelity printed no verdict"}
        facts["game_fidelity"] = {"summary": verdict.get("summary"), **(verdict.get("game_fidelity") or {}),
                                  "pictures": _rel(out)}
        ok = verdict.get("status") == "pass"
        if own_colour:
            # the high-and-low route (game_fidelity.verdict): the albedo's MEDIAN gates — a wrong colour map shows over
            # the open surface — and its p95 is reported only: the low's colour carries its baked crevice shadow, the
            # high's own colour none
            facts["game_fidelity"]["albedo_note"] = ("the median gated; the p95 reported only: the low's colour "
                                                     "carries its baked shadow, the high's own colour none")
            return rbx_critic._check(
                "game_fidelity", ok, verdict.get("summary"),
                "the low against its own high (<name>_high.blend): its albedo's median within |dluma| 8 (the p95 "
                "reported only), its shading normals within 4 / 20 degrees (6 views), and up close (2048 px, 32 px "
                "windows) no more than 3 windows where its shading or its surface parts from the high's",
                f"{verdict.get('summary')} — the low's maps must carry its high: look at the pictures ({_rel(out)}), "
                f"then rebuild (lune run kit asset {self.name})")
        return rbx_critic._check(
            "game_fidelity", ok, verdict.get("summary"),
            "the game version's albedo within |dluma| median 8 / p95 25 of the master's, its shading normals within "
            "4 / 20 degrees (6 views)",
            f"{verdict.get('summary')} — the game maps must be the master's own, transferred (rbx_transfer): rebuild "
            f"the master (lune run kit asset {self.optimize_of}), then lune run kit optimize {self.optimize_of}; the "
            f"pictures: {_rel(out)}")

    def _apply_baked(self, obj, images, alpha, strength):
        """swap every material slot on obj for ONE material sampling its baked maps (what the game shows)"""
        baked = bpy.data.materials.new(f"{obj.name}_baked")
        baked.use_nodes = True
        nt = baked.node_tree
        bsdf = nt.nodes.get("Principled BSDF")
        for channel, socket in (("color", "Base Color"), ("rough", "Roughness"), ("metal", "Metallic")):
            node = nt.nodes.new("ShaderNodeTexImage")
            node.image = images[channel]
            nt.links.new(node.outputs["Color"], bsdf.inputs[socket])
        nmap = nt.nodes.new("ShaderNodeNormalMap")
        ntex = nt.nodes.new("ShaderNodeTexImage")
        ntex.image = images["normal"]
        nt.links.new(ntex.outputs["Color"], nmap.inputs["Color"])
        nt.links.new(nmap.outputs["Normal"], bsdf.inputs["Normal"])
        if strength > 0:
            # the preview matches the game: emissive = colour x mask x strength
            mix = nt.nodes.new("ShaderNodeMix")
            mix.data_type = "RGBA"
            mix.blend_type = "MULTIPLY"
            mix.inputs["Factor"].default_value = 1.0
            ctex = nt.nodes.new("ShaderNodeTexImage")
            ctex.image = images["color"]
            etex = nt.nodes.new("ShaderNodeTexImage")
            etex.image = images["emissive"]
            nt.links.new(ctex.outputs["Color"], mix.inputs[6])
            nt.links.new(etex.outputs["Color"], mix.inputs[7])
            nt.links.new(mix.outputs[2], bsdf.inputs["Emission Color"])
            bsdf.inputs["Emission Strength"].default_value = strength
        bsdf.inputs["Alpha"].default_value = alpha
        obj.data.materials.clear()
        obj.data.materials.append(baked)


# Module-level references to extracted methods
bake_cage = BakeMixin.bake_cage
_cage_need = BakeMixin._cage_need
_cage_depths = BakeMixin._cage_depths
_cage_fit = BakeMixin._cage_fit
_ray_step = BakeMixin._ray_step
_world_points = BakeMixin._world_points
_world_corner_normals = BakeMixin._world_corner_normals
_cage_object = BakeMixin._cage_object
_bake_misses = BakeMixin._bake_misses
_cage_probe = BakeMixin._cage_probe
_cross_checks = BakeMixin._cross_checks
_cage_checks = BakeMixin._cage_checks
_bake_pass = BakeMixin._bake_pass
_raw_open = BakeMixin._raw_open
_group_mats = BakeMixin._group_mats
_raw_uv = BakeMixin._raw_uv
_raw_close = BakeMixin._raw_close
_make_high = BakeMixin._make_high
_bake = BakeMixin._bake
_mesh_sig = BakeMixin._mesh_sig
_mat_sig = BakeMixin._mat_sig
_bake_parts = BakeMixin._bake_parts
_mask_sigs = BakeMixin._mask_sigs
_scene_generation = BakeMixin._scene_generation
_bake_cached = BakeMixin._bake_cached
_drop_loaded = BakeMixin._drop_loaded
_bake_record = BakeMixin._bake_record
_render_key = BakeMixin._render_key
_bake_inner = BakeMixin._bake_inner
_tex_applies = BakeMixin._tex_applies
_transfer_texture = BakeMixin._transfer_texture
_game_fidelity = BakeMixin._game_fidelity
_apply_baked = BakeMixin._apply_baked

__all__ = [
    "BakeMixin",
    "_apply_baked",
    "_bake",
    "_bake_cached",
    "_bake_inner",
    "_bake_misses",
    "_bake_parts",
    "_bake_pass",
    "_bake_record",
    "_cage_checks",
    "_cage_depths",
    "_cage_fit",
    "_cage_need",
    "_cage_object",
    "_cage_probe",
    "_cross_checks",
    "_drop_loaded",
    "_game_fidelity",
    "_group_mats",
    "_make_high",
    "_mask_sigs",
    "_mat_sig",
    "_mesh_sig",
    "_raw_close",
    "_raw_open",
    "_raw_uv",
    "_ray_step",
    "_render_key",
    "_scene_generation",
    "_tex_applies",
    "_transfer_texture",
    "_world_corner_normals",
    "_world_points",
    "bake_cage",
    "bake_v32_maps",
    "build_v32_bake_cage",
]
