"""rbx_surface_ops.py — Surface operations, boolean cutting/fusing, UV unwrapping & seam placement,
edge flow, cloth, sculpt, fracture, relief, kitbash, and mesh import helpers extracted from rbx.py.

Provides SurfaceOpsMixin (inherited by rbx.Asset) and module-level helper references.
Safe to import in both Blender 5.2 and standalone Python 3.11.
"""

import json
import math
import os
import sys
import time

_HERE = os.path.dirname(os.path.abspath(__file__))
if _HERE not in sys.path:
    sys.path.insert(0, _HERE)

import rbx_v4_api  # noqa: E402
from rbx_core import (  # noqa: E402, F401
    BL_FROM_RBX,
    BUILD,
    CHART_FACES,
    CLOTH_SETTLE,
    Matrix,
    REPO,
    UV_PACK_ENOUGH,
    UV_PACK_GAIN,
    UV_PACK_ISLANDS,
    UV_PACK_OVER_BOXES,
    UV_PACK_PLAIN,
    UV_PACK_SECONDS,
    UV_PAD_PX,
    Vector,
    _MANIFOLD,
    _bbox_overlap,
    _bevel_checked,
    _close_tears,
    _collapse_uv_giants,
    _drop_micro_faces,
    _gltf_declares_metal,
    _islands,
    _local,
    _low_guarded,
    _mesh_faults,
    _mesh_faults_of,
    _png_side,
    _rel,
    _replace,
    _same_matrix,
    _tagged_regions,
    bmesh,
    bpy,
    json,
    math,
    os,
    rbx_cutout,
    rbx_pbr,
    rbx_project,
    rbx_score,
    rbx_sizes,
    rbx_uvcheck,
    rbx_validate,
    sys,
    time,
)


class SurfaceOpsMixin:
    """Mixin providing boolean cuts, UV unwrapping/seams, flow, cloth, sculpt, fracture, relief, kitbash, and mesh import for rbx.Asset."""

    @_low_guarded("a.sdf_fuse", lambda name, parts, *a, **k: list(parts))
    def sdf_fuse(self, name, parts, voxel_mm=0.4, fillet=0, adaptivity=0.0):
        """WELD parts into ONE watertight mesh with Blender's own distance-field nodes (OpenVDB level sets in Geometry
        Nodes: Mesh to SDF Grid -> SDF Grid Boolean -> SDF Grid Fillet -> Grid to Mesh; rbx_sdfnodes): parts =
        ["Body", ("Knob", "UNION"), ("Bore", "DIFFERENCE"), ...] — part names, each with "UNION" (default) /
        "DIFFERENCE" / "INTERSECT", the first the base; fillet: SDF Grid Fillet iterations (0: every join sharp).
        Kitbashed, imported, generated or CAD parts that only overlap become one surface with real joins. The new
        part `name` takes the first part's material and group; the inputs leave the build"""
        import rbx_sdfnodes  # noqa: PLC0415

        spec = [(p, "UNION") if isinstance(p, str) else (p[0], p[1]) for p in parts]
        objs = []
        for pname, op in spec:
            o = next((o for o, _g in self.parts if o.name == pname), None)
            if o is None:
                raise ValueError(f'sdf_fuse: no part "{pname}" (parts: {", ".join(o.name for o, _g in self.parts)[:200]})')
            objs.append((o, op))
        group = next(g for o, g in self.parts if o is objs[0][0])
        mat = objs[0][0].data.materials[0] if objs[0][0].data.materials else None
        voxel = float(voxel_mm) / float(self.mm_per_stud or 280.0)   # (studs: the scene's unit)
        fused = rbx_sdfnodes.fuse(f"{name}__fused", objs, voxel=voxel, fillet=int(fillet), adaptivity=adaptivity)
        for o, _op in objs:
            self.remove(o.name)
        fused.name = name
        fused.data.name = name
        if self.collection not in fused.users_collection:
            self.collection.objects.link(fused)
        for c in list(fused.users_collection):
            if c is not self.collection:
                c.objects.unlink(fused)
        if mat is not None:
            fused.data.materials.clear()
            fused.data.materials.append(mat)
        self.parts.append((fused, group))
        self.design.setdefault("sdf_fuse", []).append({"part": name, "from": [p for p, _ in spec],
                                                      "voxel_mm": float(voxel_mm), "fillet": int(fillet),
                                                      "faces": len(fused.data.polygons)})
        return fused

    def drop_flat(self, part, angle=0.5):
        """TAKE OUT THE VERTICES THAT SHAPE NOTHING (card fw6p; the topology check's "spent on nothing"): a vertex in
        the middle of a flat face or along a straight edge (a box built of a grid, a plate sliced for nothing) is
        dissolved - the faces within `angle` degrees of flat merged, never across a material's border or an edge
        marked sharp - and the part re-laid in even triangles. Its copies the same way. Not a CAD part (its own
        surface normals ride on its points: build it coarser in its code).
            a.drop_flat("Panel")
        Said in the facts: flat_dropped (each part's triangles before and after)."""
        obj, _pts = self._part_points(part, "drop_flat")
        if obj.get("kit_brep_normals") or any(c.get("part") == part for c in self.design.get("cad") or []):
            raise ValueError(f'drop_flat: "{part}" is a CAD part - its normals ride on its points: build it coarser '
                             "in its own code")
        if not 0 < float(angle) <= 5:
            raise ValueError(f"drop_flat: angle={angle!r} - degrees from flat a face may turn and still merge (0..5)")
        before = after = 0
        for o in [obj, *self._copies.get(part, [])]:
            bm = bmesh.new()
            bm.from_mesh(o.data)
            n0 = sum(len(f.verts) - 2 for f in bm.faces)
            bmesh.ops.dissolve_limit(bm, angle_limit=math.radians(float(angle)), use_dissolve_boundaries=False,
                                     verts=bm.verts[:], edges=bm.edges[:], delimit={"MATERIAL", "SHARP", "SEAM"})
            bmesh.ops.triangulate(bm, faces=[f for f in bm.faces if len(f.verts) > 4], quad_method="BEAUTY",
                                  ngon_method="BEAUTY")
            bm.to_mesh(o.data)
            o.data.update()
            if o is obj:
                before, after = n0, sum(len(f.verts) - 2 for f in bm.faces)
            bm.free()
        self.design.setdefault("flat_dropped", []).append({"part": part, "tris_before": before, "tris_after": after})
        return obj

    def drop_hidden(self, group=None):
        """TAKE OUT THE FACES NO EYE CAN REACH (rbx_topology): a face from which 64 directions out all end on the
        model itself - inside a joint, under a part that sits on it - is drawn and lit every frame for nothing,
        and takes room on the map. Only what CANNOT move covers a face: a group that moves (a.joint) hides
        nothing of another group, so what it uncovers when it moves stays. group: one group, or every one.
        The build says how many went (`hidden faces dropped: main 48`); without this, `hidden_faces` warns."""
        self._drop_hidden.add("*" if group is None else str(group))

    def _eyes_blocked(self, obj, group, count, faces=None):
        """for each triangle of a joined group: can NO eye outside reach it? -> (blocked: a bool per loop
        triangle, its polygon index). A ray leaves the triangle's middle in `count` directions over its outer
        side; it is blocked when it meets the model - this group, and every group that cannot move."""
        import numpy as np  # noqa: PLC0415
        import rbx_topology  # noqa: PLC0415
        from mathutils.bvhtree import BVHTree  # noqa: PLC0415

        me = obj.data
        me.calc_loop_triangles()
        nt = len(me.loop_triangles)
        tv, tp = np.empty(nt * 3, np.int64), np.empty(nt, np.int64)
        me.loop_triangles.foreach_get("vertices", tv)
        me.loop_triangles.foreach_get("polygon_index", tp)
        tv = tv.reshape(-1, 3)
        verts, polys, base = [], [], 0
        mine = None
        # (what an eye sees THROUGH covers nothing: a cut-out part - its mesh stays whole, only its alpha is cut -
        # and a material that is not solid. The review put a grille and a glass case round a slab: all six of the
        # slab's faces went)
        glass = {v_["mat"] for v_ in self.mats.values()
                 if float(1.0 if v_.get("alpha") is None else v_["alpha"]) < 1.0}   # (0 is see-through too)
        for o in self.collection.objects:
            if o.type != "MESH" or o.hide_render or not len(o.data.polygons):
                continue
            g_ = next((gg for oo, gg in self.parts if oo is o), None)
            if g_ is None:   # (a joined group: by its name)
                g_ = "main" if o.name == self.name else o.name[len(self.name) + 1:] if o.name.startswith(
                    self.name + "_") else None
            if o is not obj and (g_ is None or g_ in self.joints or group in self.joints):
                continue   # (what can move away covers nothing; a moving group is covered by itself alone)
            if o is not obj and self._fractures and g_ in self._fracture_shy(group):
                continue   # (a.fracture: a piece and its whole are never there together)
            mw = o.matrix_world
            if o is obj:
                mine = base
            verts += [mw @ v.co for v in o.data.vertices]
            clear = {i for i, m_ in enumerate(o.data.materials) if m_ in glass}
            names_ = list(o.get("kit_parts") or [])
            cut = {i for i, n_ in enumerate(names_) if n_.split("~")[0] in self._cutouts}
            part_ = o.data.attributes.get("kit_part") if cut else None
            if not names_ and o.name.split("~")[0] in self._cutouts:
                pass   # (a cut-out part not yet joined: none of it covers)
            else:
                polys += [tuple(i + base for i in p_.vertices) for p_ in o.data.polygons
                          if p_.material_index not in clear
                          and not (part_ is not None and part_.data[p_.index].value in cut)]
            base += len(o.data.vertices)
        if mine is None or not nt or not polys:
            return np.zeros(nt, bool), tp
        tree = BVHTree.FromPolygons(verts, polys)
        pts = np.array([tuple(v) for v in verts[mine:mine + len(me.vertices)]], np.float64)
        tri = pts[tv]
        # (seven points a triangle - its middle, toward each corner, toward each edge: a big face half under a
        # part is not "never seen" because its middle is)
        # ... and a strip along one edge is not: each corner and each edge's middle are asked a hundredth in)
        bary = np.array([(1, 1, 1), (98, 1, 1), (1, 98, 1), (1, 1, 98), (99, 99, 2), (99, 2, 99), (2, 99, 99)], float)
        bary /= bary.sum(axis=1, keepdims=True)

        def grid(level):
            """a triangle's points on a grid `level` steps a side, pulled a hundredth in from its rim"""
            pts_ = [(i, j, level - i - j) for i in range(level + 1) for j in range(level + 1 - i)]
            g_ = np.array(pts_, float) / level
            return g_ * 0.97 + 0.01
        n = np.cross(tri[:, 1] - tri[:, 0], tri[:, 2] - tri[:, 0])
        length = np.linalg.norm(n, axis=1)
        size = float(np.ptp(np.array([tuple(v) for v in verts]), axis=0).max()) or 1.0
        eps = 1e-4 * size
        blocked = np.zeros(nt, bool)
        ask = np.arange(nt) if faces is None else np.nonzero(np.isin(tp, faces))[0]
        if faces is None and len(ask) > rbx_topology.HIDDEN_SAMPLE:   # (a share is enough to say it; dropping
            #                                                            asks every one)
            ask = ask[np.random.default_rng(7).choice(len(ask), rbx_topology.HIDDEN_SAMPLE, replace=False)]
        for i in ask:
            if length[i] <= 1e-14:
                continue
            nn = n[i] / length[i]
            dirs = rbx_topology.directions(nn, count, grazing=8 if faces is not None else 0)
            hit = True
            ask_ = bary
            if faces is not None:   # (the drop: a grid over the face too, a step every fiftieth of the model)
                longest = max(float(np.linalg.norm(tri[i][a_] - tri[i][b_])) for a_, b_ in ((0, 1), (1, 2), (2, 0)))
                ask_ = np.concatenate([bary, grid(int(min(max(np.ceil(longest / (size * 0.02)), 2), 24)))])
            for b in ask_:
                start = Vector(tri[i].T @ b + nn * eps)
                for d in dirs:
                    if tree.ray_cast(start, Vector(d), size * 4.0)[0] is None:
                        hit = False
                        break
                if not hit:
                    break
            blocked[i] = hit
        self._eyes_asked = len(ask)
        return blocked, tp

    def _hidden_drop(self, obj, group):
        """a.drop_hidden: the polygons of a joined group no eye can reach, taken out before it is unwrapped"""
        import numpy as np  # noqa: PLC0415

        if not ({"*", group} & self._drop_hidden) or self.optimize_of:
            return
        if any(group in f_["groups"] for f_ in self._fractures.values()):
            return   # (a piece's inner faces are what shows when the whole breaks)
        blocked, tp = self._eyes_blocked(obj, group, 64, faces=np.arange(len(obj.data.polygons)))
        gone = np.zeros(len(obj.data.polygons), bool)
        # (a polygon goes only when every triangle of it is blocked)
        seen = np.zeros(len(obj.data.polygons), bool)
        seen[tp[~blocked]] = True
        gone[np.unique(tp)] = True
        gone &= ~seen
        if not gone.any() or gone.all():
            self._dropped[group] = 0
            return
        bm = bmesh.new()
        bm.from_mesh(obj.data)
        bm.faces.ensure_lookup_table()
        # (the rim a dropped face leaves is an open edge the script MEANT: marked, so the closed-mesh gate knows
        # it from a hole nobody asked for - rbx_validate reads "kit_dropped")
        rim = bm.edges.layers.int.get("kit_dropped") or bm.edges.layers.int.new("kit_dropped")
        bm.faces.ensure_lookup_table()
        going = [bm.faces[i] for i in np.nonzero(gone)[0]]
        for f in going:
            for e in f.edges:
                e[rim] = 1
        bmesh.ops.delete(bm, geom=going, context="FACES")
        bm.to_mesh(obj.data)
        bm.free()
        obj.data.update()
        self._dropped[group] = int(gone.sum())

    def seams(self, part, cut=None, sharp=None):
        """SEAMS YOU PLACE (rbx_seamplace): say where a part's UVs are cut, and it is unwrapped along those cuts
        and nowhere else - so its seen side is ONE piece of the map, with no step in its grain or its paint.
            a.seams("Handle", cut=lambda a, b: a[2] > 0.49 and b[2] > 0.49, sharp=60)
        cut: a rule on an edge's two ends (x, y, z in the model's frame, studs, y up) - true where the seam goes
        (down the back, underneath, inside a strap). sharp: every edge of the part turning more than this many
        degrees is cut too (a cap off its tube). The build stops when the rule cuts no edge of the part, and
        FAILS (`seam_placed`) when a piece is left that cannot lie flat - nobody cut it open, or it lies stretched
        on the map. On every unwrap route but two: a sculpt's part leaves its charts and is laid along its cuts; on
        the high-and-low route's game mesh the part is laid along its cuts and then packed with the rest as a part
        that brings its own layout (2026-11-17); a GENERATED mesh (2026-11-18) is laid along its cuts in the atlas,
        the rest keeping the generator's layout, and its paint is baked across from that layout like every map.
        Joined with kit parts in one group it is laid afresh with them, its paint baked across all the same.
        Refused, said by the build: a generated mesh on a sculpt's charts or the high-and-low route's game mesh, and
        a trim-sheet group; a game version (kit optimize) is unwrapped afresh without them."""
        if cut is None and sharp is None:
            raise ValueError(f'seams("{part}"): give cut= (a rule on an edge\'s two ends), sharp= (degrees), or both')
        if cut is not None and not callable(cut):
            raise ValueError(f'seams("{part}"): cut= is a rule, e.g. lambda a, b: a[2] > 0.4 and b[2] > 0.4')
        if sharp is not None and not 0 < float(sharp) < 180:
            raise ValueError(f'seams("{part}"): sharp={sharp} - degrees between 0 and 180')
        name = self._part_points(part, "seams")[0].name
        self._seam_specs[name] = {"cut": cut, "sharp": None if sharp is None else float(sharp)}

    def _seams_chosen(self, obj):
        """the placed seams of the parts in a joined group -> {part: {"faces": its polygons, "seams": edge
        indices, "ruled": how many the rule cut, "pieces", "closed": pieces nobody cut open}}; {} when none of
        its parts has any (or on a game version: its edges are not the master's)"""
        import numpy as np  # noqa: PLC0415
        import rbx_seamplace  # noqa: PLC0415

        names, me = list(obj.get("kit_parts") or []), obj.data
        attr = me.attributes.get("kit_part")
        mine = [p_ for p_ in sorted(self._seam_specs) if any(n_.split("~")[0] == p_ for n_ in names)]
        if not mine or attr is None or self.optimize_of or len(attr.data) != len(me.polygons):
            return {}
        ids = np.zeros(len(me.polygons), np.int32)
        attr.data.foreach_get("value", ids)
        co = np.empty(len(me.vertices) * 3, np.float64)
        me.vertices.foreach_get("co", co)
        m = np.array(BL_FROM_RBX.inverted() @ obj.matrix_world, np.float64)
        co = co.reshape(-1, 3) @ m[:3, :3].T + m[:3, 3]                    # the model's frame, studs
        ev = np.empty(len(me.edges) * 2, np.int64)
        me.edges.foreach_get("vertices", ev)
        ev = ev.reshape(-1, 2)
        le = np.empty(len(me.loops), np.int64)
        me.loops.foreach_get("edge_index", le)
        start, total = np.empty(len(me.polygons), np.int64), np.empty(len(me.polygons), np.int64)
        me.polygons.foreach_get("loop_start", start)
        me.polygons.foreach_get("loop_total", total)
        nrm = np.empty(len(me.polygons) * 3, np.float64)
        me.polygons.foreach_get("normal", nrm)
        nrm = nrm.reshape(-1, 3)
        out = {}
        for part in mine:
            spec = self._seam_specs[part]
            own = [i for i, n_ in enumerate(names) if n_.split("~")[0] == part]
            fidx = np.nonzero(np.isin(ids, own))[0]
            faces = [le[start[f]:start[f] + total[f]].tolist() for f in fidx]
            edge_faces = {}
            for k, es in enumerate(faces):
                for e in es:
                    edge_faces.setdefault(e, []).append(k)
            used = sorted(edge_faces)
            ruled = []
            if spec["cut"] is not None and used:
                ruled = [used[i] for i in rbx_seamplace.by_rule(co, ev[used], spec["cut"])]
            elif spec.get("attr") and used:   # (a twisted sweep's own seam line: the edges with both ends on it)
                flag_ = me.attributes.get(spec["attr"])
                if flag_ is not None and flag_.domain == "POINT" and len(flag_.data) == len(me.vertices):
                    on_ = np.zeros(len(me.vertices), np.int32)
                    flag_.data.foreach_get("value", on_)
                    eu_ = ev[used]
                    ruled = [used[i] for i in np.nonzero((on_[eu_[:, 0]] == 1) & (on_[eu_[:, 1]] == 1))[0]]
            two = {e: (nrm[fidx[fs[0]]], nrm[fidx[fs[1]]]) for e, fs in edge_faces.items() if len(fs) == 2}
            seams = sorted(set(ruled) | set(rbx_seamplace.by_angle(two, spec["sharp"])))
            labels = rbx_seamplace.islands(faces, seams)
            out[part] = {"faces": fidx, "seams": seams, "ruled": len(ruled), "pieces": len(set(labels)),
                         "closed": len(rbx_seamplace.closed(faces, labels, seams)), "edges": used,
                         "inner": sorted(two)}   # (the edges two of its faces share: a cut can show on these)
        return out

    def _seams_lay(self, obj):
        """unwrap the parts with placed seams along their cuts (object mode in, object mode out) -> True when any
        was laid. The rest of the group keeps the layout it has."""
        import numpy as np  # noqa: PLC0415

        chosen = self._seams_chosen(obj)
        me = obj.data
        for part, c in chosen.items():
            if self._seam_specs[part]["cut"] is not None and not c["ruled"]:
                raise ValueError(f'a.seams("{part}"): the rule cut no edge of the part (an edge\'s two ends are '
                                 "given in the model's frame: studs, y up, the front at -z)")
            lv = np.empty(len(me.loops), np.int64)
            me.loops.foreach_get("vertex_index", lv)
            start, total = np.empty(len(me.polygons), np.int64), np.empty(len(me.polygons), np.int64)
            me.polygons.foreach_get("loop_start", start)
            me.polygons.foreach_get("loop_total", total)
            psel = np.zeros(len(me.polygons), bool)
            psel[c["faces"]] = True
            esel, vsel = np.zeros(len(me.edges), bool), np.zeros(len(me.vertices), bool)
            esel[c["edges"]] = True
            for f in c["faces"]:
                vsel[lv[start[f]:start[f] + total[f]]] = True
            seam = np.zeros(len(me.edges), bool)
            me.edges.foreach_get("use_seam", seam)
            seam[c["edges"]] = False
            seam[c["seams"]] = True
            me.vertices.foreach_set("select", vsel)
            me.edges.foreach_set("select", esel)
            me.polygons.foreach_set("select", psel)
            me.edges.foreach_set("use_seam", seam)
            self._select_only(obj)
            bpy.ops.object.mode_set(mode="EDIT")
            bpy.ops.mesh.select_mode(type="FACE")
            bpy.ops.uv.unwrap(method="ANGLE_BASED", margin=0.001)
            bpy.ops.object.mode_set(mode="OBJECT")
        # the faces laid along placed seams (their islands are brought to the rest's density, alone - card xxp7) and
        # the seam flags taken off again: they did their work, the saved mesh carries none (card xxp7)
        laid = np.zeros(len(me.polygons), bool)
        for c in chosen.values():
            laid[c["faces"]] = True
        self._seamed_faces = laid
        if chosen:
            me.edges.foreach_set("use_seam", np.zeros(len(me.edges), bool))
        return bool(chosen)

    def _seams_refused(self, obj, how):
        """a part with placed seams in a group that is laid its own way: said, never silently dropped"""
        names = list(obj.get("kit_parts") or [])
        mine = [p_ for p_ in sorted(self._seam_specs) if any(n_.split("~")[0] == p_ for n_ in names)]
        # (a twisted sweep's AUTOMATIC cut gives way: the group keeps its own layout, the part is not cut open)
        for p_ in [p_ for p_ in mine if self._seam_specs[p_].get("auto")]:
            del self._seam_specs[p_]
            for row in self.design.get("sweeps") or []:
                if row.get("cut_open") and row["part"] == p_.split("~")[0]:
                    row["cut_open"] = f"not cut open: its group is laid {how}"
        mine = [p_ for p_ in mine if p_ in self._seam_specs]
        if mine and not self.optimize_of:
            raise ValueError(f'a.seams("{mine[0]}"): placed seams are for the automatic unwrap - this group is '
                             f"laid {how}")

    def _seams_placed_check(self, obj):
        """PLACED SEAMS, HELD: every piece the author's cuts leave must lie flat - cut open (no closed tube or
        ball) and true on the map (the map's own stretch measure, on the part alone) -> (facts or None, checks)"""
        import numpy as np  # noqa: PLC0415

        chosen = self._seams_chosen(obj)
        me = obj.data
        if not chosen or not me.uv_layers:
            return None, []
        me.calc_loop_triangles()
        nt = len(me.loop_triangles)
        uv = np.empty(len(me.loops) * 2, np.float64)
        me.uv_layers.active.data.foreach_get("uv", uv)
        uv = uv.reshape(-1, 2)
        tri, tv, tp = np.empty(nt * 3, np.int64), np.empty(nt * 3, np.int64), np.empty(nt, np.int64)
        me.loop_triangles.foreach_get("loops", tri)
        me.loop_triangles.foreach_get("vertices", tv)
        me.loop_triangles.foreach_get("polygon_index", tp)
        tri, tv = tri.reshape(-1, 3), tv.reshape(-1, 3)
        co = np.empty(len(me.vertices) * 3, np.float64)
        me.vertices.foreach_get("co", co)
        m = np.array(obj.matrix_world, np.float64)
        co = co.reshape(-1, 3) @ m[:3, :3].T + m[:3, 3]
        facts, said = {}, []
        import rbx_seamplace  # noqa: PLC0415

        lv = np.empty(len(me.loops), np.int64)
        me.loops.foreach_get("vertex_index", lv)
        start, total = np.empty(len(me.polygons), np.int64), np.empty(len(me.polygons), np.int64)
        me.polygons.foreach_get("loop_start", start)
        me.polygons.foreach_get("loop_total", total)
        ev = np.empty(len(me.edges) * 2, np.int64)
        me.edges.foreach_get("vertices", ev)
        ev = ev.reshape(-1, 2)
        for part, c in chosen.items():
            sel = np.isin(tp, c["faces"])
            st = rbx_uvcheck.stretch(uv[tri[sel]], co[tv[sel]])
            # (what is ON the mesh, never what was asked: the review ran the build with the laying switched off
            # and it still said "3 pieces" and passed)
            labels, cuts, rings = rbx_seamplace.laid(
                [[(int(lv[i]), (float(uv[i][0]), float(uv[i][1]))) for i in range(start[f], start[f] + total[f])]
                 for f in c["faces"]])
            asked = {(int(min(a_, b_)), int(max(a_, b_))) for a_, b_ in ev[c["seams"]]}
            inner = {(int(min(a_, b_)), int(max(a_, b_))) for a_, b_ in ev[c["inner"]]}
            not_cut = sorted((asked & inner) - set(cuts))
            unasked = sorted(set(cuts) - asked)
            facts[part] = {"cut": len(cuts), "asked": len(asked & inner), "pieces": len(set(labels)),
                           "rings": len(rings), "stretched": round(float(st["share"]), 4),
                           "crushed": round(float(st["crushed"]), 4)}
            if not_cut or unasked:
                said.append(f"{part}: its map is not cut where the script said - {len(not_cut)} of "
                            f"{len(asked & inner)} asked edges are whole on the map, {len(unasked)} are cut that "
                            "nobody asked (the unwrap along the placed seams did not reach the mesh)")
            elif rings:
                said.append(f"{part}: {len(rings)} of its {len(set(labels))} piece(s) is not cut open (a band or "
                            "a tube laid round on itself, a ball): cut it - a rule that runs its length, or sharp=")
            elif st["share"] > rbx_uvcheck.STRETCH_BAR or st["crushed"] > rbx_uvcheck.CRUSHED_BAR:
                said.append(f"{part}: {st['share']:.0%} of it lies stretched on the map (texels over "
                            f"{rbx_uvcheck.STRETCHED:g}x longer than wide; {st['crushed']:.1%} has no room at "
                            "all) - its cuts do not let it lie flat: one more cut where it turns")
        check = rbx_validate._check(
            "seam_placed", not said,
            "; ".join(f"{p_} {f_['pieces']} piece(s), {f_['cut']} edges cut, {f_['stretched']:.0%} stretched"
                      for p_, f_ in sorted(facts.items())),
            f"cut where asked, every piece a disc, <= {rbx_uvcheck.STRETCH_BAR:.0%} stretched",
            "; ".join(said[:3]))
        return facts, [check]

    def _fracture_shy(self, group):
        """the groups that are NOT THERE for a group (a.fracture): for a piece, the whole it was cut from and the
        other pieces; for every other group, all pieces -> a set of group names"""
        pieces = {g_ for f_ in self._fractures.values() for g_ in f_["groups"]}
        if group in pieces:
            f_ = next(f_ for f_ in self._fractures.values() if group in f_["groups"])
            return (pieces | {f_["was"]}) - {group}
        return pieces

    def _fracture_hide(self, obj, group):
        """out of every render while `group` is baked: the objects of the groups that are not there for it
        -> the objects hidden (the caller shows them again)"""
        shy = self._fracture_shy(group) if self._fractures else set()
        out = []
        for o in self.collection.objects:
            if o is obj or o.type != "MESH" or o.hide_render:
                continue
            g_ = next((gg for oo, gg in self.parts if oo is o), None)
            if g_ is None:
                g_ = "main" if o.name == self.name else o.name[len(self.name) + 1:] if o.name.startswith(
                    self.name + "_") else None
            if g_ in shy:
                o.hide_render = True
                out.append(o)
        return out

    def fracture(self, part, pieces=6, seed=1, group=None):
        """BREAK A PART BEFOREHAND (rbx_fracture; destructible preparation): a thing that breaks in a game is
        modelled broken - its pieces made now, fitted together so it looks whole, each its own mesh - and the
        game lets them go (Models.shatter).
            a.box("Crate", (2, 2, 2), (0, 1, 0), "wood")
            a.fracture("Crate", pieces=8)            # Crate_p1 .. Crate_p8, groups crate_p1 .. crate_p8
        Points are scattered inside the part's box (the same for the same seed) and each piece is the part of it
        nearer one point than any other. The part must be ONE closed solid with no copies, alone in a group of
        its own. It STAYS - the whole is what is seen until it breaks (pieces baked apart never match each
        other's wear along the cracks) - and its pieces are added, each a group of its own, of its material:
        the game keeps them hidden and swaps them in (Models.shatter). Held: `fracture` FAILS when the pieces'
        volumes do not add up to the part's, or a piece came out empty. The manifest's `fracture` names the
        whole's group and the pieces'; each piece is a draw and a set of maps once broken - keep the count low."""
        import numpy as np  # noqa: PLC0415
        import rbx_fracture  # noqa: PLC0415

        lo_n, hi_n = rbx_fracture.PIECES
        if not (isinstance(pieces, int) and not isinstance(pieces, bool) and lo_n <= pieces <= hi_n):
            raise ValueError(f"fracture: pieces={pieces!r} - a whole number from {lo_n} to {hi_n}")
        src = self._part_points(part, "fracture")[0]
        group = str(group) if group else f"{src.name.lower()}_p"   # (its own: two broken parts never share one)
        taken = sorted({g_ for _o, g_ in self.parts} & {f"{group}{i_ + 1}" for i_ in range(pieces)})
        if taken:
            raise ValueError(f'fracture: the group "{taken[0]}" exists already - give the pieces a name of their '
                             f'own (group="{src.name.lower()}_piece")')
        if src.name in self._cutouts:
            raise ValueError(f'fracture: "{part}" is cut out or faded by its map - its pieces would not carry '
                             "that: break a solid part")
        if self._copies.get(src.name):
            raise ValueError(f'fracture: "{part}" has copies (a.repeat, a mirror) - break a part that stands alone')
        was = next(g for o, g in self.parts if o is src)
        others = [o.name for o, g in self.parts if g == was and o is not src]
        if others:
            raise ValueError(f'fracture: "{part}" shares its group "{was}" with {", ".join(others[:3])} - the '
                             'whole is swapped for its pieces when it breaks: give it a group of its own '
                             f'(group="{str(part).lower()}")')
        me = src.data
        probe = bmesh.new()
        probe.from_mesh(me)
        gaps = sum(1 for e in probe.edges if not e.is_manifold)
        probe.free()
        if gaps:   # (an open shell has no inside: its "pieces" would be scraps of skin, and their volumes mean
            # nothing - the first fixture of this passed on exactly that)
            raise ValueError(f'fracture: "{part}" is not one closed solid ({gaps} open edges) - close it first '
                             "(cap its ends), then break it")

        def tris_of(mesh):
            mesh.calc_loop_triangles()
            tv = np.empty(len(mesh.loop_triangles) * 3, np.int64)
            mesh.loop_triangles.foreach_get("vertices", tv)
            co = np.empty(len(mesh.vertices) * 3, np.float64)
            mesh.vertices.foreach_get("co", co)
            return co.reshape(-1, 3), tv.reshape(-1, 3)

        co, tv = tris_of(me)
        whole = abs(rbx_fracture.volume(co, tv))
        points = rbx_fracture.seeds(co.min(axis=0), co.max(axis=0), pieces, seed)
        mat = next((n_ for n_, v_ in self.mats.items() if me.materials and v_["mat"] is me.materials[0]), None)
        if mat is None:
            raise ValueError(f'fracture: "{part}" has no kit material')
        world = src.matrix_world.copy()
        made, volumes = [], []
        for i in range(pieces):
            bm = bmesh.new()
            bm.from_mesh(me)
            for at, nrm in rbx_fracture.planes(points, i):
                got = bmesh.ops.bisect_plane(bm, geom=bm.verts[:] + bm.edges[:] + bm.faces[:], dist=1e-6,
                                             plane_co=Vector(at), plane_no=Vector(nrm), clear_outer=True,
                                             clear_inner=False)
                cut = [e for e in got["geom_cut"] if isinstance(e, bmesh.types.BMEdge)]
                if cut:
                    caps = bmesh.ops.holes_fill(bm, edges=cut, sides=0).get("faces") or []
                    # a crack across a HOLE through the part cuts two loops, one inside the other: each is capped
                    # on its own and the outer cap plugs the hole (the volumes still add up - the review). Two
                    # caps on one plane, one inside the other: refused.
                    for a_ in caps:
                        for b_ in caps:
                            if a_ is not b_ and a_.calc_area() <= b_.calc_area() and \
                                    bmesh.geometry.intersect_face_point(b_, a_.calc_center_median()):
                                bm.free()
                                raise ValueError(
                                    f'fracture: "{part}" has a hole through it where a crack falls - its '
                                    "pieces cannot be capped: break a part with no hole through it (another "
                                    "seed= may miss the hole; a part in two halves, each solid, always works)")
                if not bm.faces:
                    break
            if not bm.faces:
                bm.free()
                volumes.append(0.0)
                continue
            bmesh.ops.recalc_face_normals(bm, faces=bm.faces[:])
            shut = not any(not e.is_manifold for e in bm.edges)
            name = f"{src.name}_p{i + 1}"
            piece = self._emit(name, bm, mat, f"{group}{i + 1}", (0, 0, 0), (0, 0, 0))
            piece = piece if isinstance(piece, bpy.types.Object) else next(o for o, _g in self.parts
                                                                           if o.name == name)
            piece.matrix_world = world
            pco, ptv = tris_of(piece.data)
            volumes.append(abs(rbx_fracture.volume(pco, ptv)) if shut else 0.0)   # (an open piece counts for 0)
            made.append((name, f"{group}{i + 1}"))
            self._piece_of[name] = src.name
        self._fractures[str(part)] = {"pieces": [n_ for n_, _g in made], "groups": [g_ for _n, g_ in made],
                                      "was": was, "whole": round(whole, 5),
                                      "held": round(sum(volumes) / whole, 4) if whole > 0 else 0.0,
                                      "problem": rbx_fracture.problem(str(part), whole, volumes)}

    def cloth(self, name, size, pos, mat, over=(), pin=None, cells=24, frames=60, thick_mm=4.0, bending=0.5,
              group="main"):
        """A CLOTH LAID BY SIMULATION, THEN FROZEN (rbx_garment; cloth simulation, simulation baking): a flat
        sheet dropped over parts - a tablecloth, a tarp over crates, a flag hung from its top edge, a rug's
        turned corner - simulated in Blender and kept as the still it comes to rest in. The game gets a plain
        mesh; nothing is simulated there.
            a.box("Table", (2, 1, 2), (0, 0.5, 0), "wood")
            a.cloth("Cover", (3.2, 3.2), (0, 1.3, 0), "linen", over=["Table"])        # falls on it, hangs round it
            a.cloth("Flag", (2, 1.2), (0, 3, 0), "silk", pin=lambda x, y, z: z < -0.55)  # hung by one edge
        size: (width along x, depth along z) studs, lying flat at pos (its centre) - put it ABOVE what it falls
        on. over: the parts it lands on (made before). pin(x, y, z) -> True holds a point where it is (the
        model's frame). cells: squares a side (more = finer folds, slower); frames: how long it falls;
        bending: 0.1 silk to 5 leather; thick_mm: its wall. Held: `cloth` FAILS when the sheet never came to
        rest on anything (and nothing held it), or lies inside what it should lie on."""
        import numpy as np  # noqa: PLC0415
        import rbx_garment  # noqa: PLC0415
        from mathutils.bvhtree import BVHTree  # noqa: PLC0415

        w, d = (float(v) for v in size)
        if min(w, d) <= 0 or not (isinstance(cells, int) and 4 <= cells <= 96):
            raise ValueError("cloth: size=(width, depth) studs, both over 0; cells a whole number from 4 to 96")
        if self._mirrors or self._repeats:   # (its copies would be made flat and never dropped - card maah)
            raise ValueError("cloth: not inside a.mirror(...) / a.repeat(...) - only the cloth itself falls, its copies "
                             "would hang in the air flat: drop each cloth on its own (a.cloth once per place)")
        over = [over] if isinstance(over, str) else list(over)
        for part in over:
            self._part_points(part, "cloth")
        if not over and pin is None:
            raise ValueError("cloth: nothing to land on and nothing holding it - give over=[parts] or pin=")
        cx, cy, cz = (float(v) for v in pos)
        rows = [[(cx - w / 2 + w * i / cells, cy, cz - d / 2 + d * j / cells) for i in range(cells + 1)]
                for j in range(cells + 1)]
        rbx_garment.sheet(self, name, mat, rows, group=group, closed=False)
        facts = rbx_garment.drape(self, name, over, pin_top=False, pin=pin, frames=int(frames),
                                  bending=float(bending))
        o = next(o_ for o_, _g in self.parts if o_.name == name)
        back = BL_FROM_RBX.inverted() @ o.matrix_world
        pts = np.array([tuple(back @ v.co) for v in o.data.vertices], np.float64)
        near, inside = np.full(len(pts), np.inf), np.zeros(len(pts), bool)
        for part in over:
            c = next(o_ for o_, _g in self.parts if o_.name == part)
            cb = BL_FROM_RBX.inverted() @ c.matrix_world
            tree = BVHTree.FromPolygons([cb @ v.co for v in c.data.vertices],
                                        [tuple(p_.vertices) for p_ in c.data.polygons])
            for i, p in enumerate(pts):
                loc, nrm, _idx, dist = tree.find_nearest(Vector(p))
                if loc is None:
                    continue
                near[i] = min(near[i], dist)
                if (Vector(p) - loc).dot(nrm) < -0.02:     # (behind the surface by more than the cloth's own gap)
                    inside[i] = True
        resting = float((near < 0.08).mean()) if over else 0.0
        through = float(inside.mean())
        fault = None
        if through > 0.02:
            fault = (f"{name}: {through:.0%} of the cloth lies INSIDE what it should lie on - it fell through: "
                     "more cells=, more frames=, or a thicker thing under it")
        elif over and resting < 0.03:   # (pinned or not: a cloth laid OVER a thing rests on it)
            boxes = np.array([tuple(BL_FROM_RBX.inverted() @ (c_.matrix_world @ Vector(b_)))
                              for c_ in (next(o_ for o_, _g in self.parts if o_.name == p_) for p_ in over)
                              for b_ in c_.bound_box], np.float64)
            tops = [float(boxes[:, 1].min())]
            # (it was laid ABOVE the thing - their footprints met - and still went by: only then did it fall PAST)
            above = (cx - w / 2 < boxes[:, 0].max() and cx + w / 2 > boxes[:, 0].min()
                     and cz - d / 2 < boxes[:, 2].max() and cz + d / 2 > boxes[:, 2].min())
            if pin is None and above and float(pts[:, 1].max()) < min(tops):
                fault = (f"{name}: the cloth fell PAST {', '.join(over)} and went on falling (it ended "
                         f"{min(tops) - float(pts[:, 1].max()):.1f} studs below it) - what it should land on is "
                         "smaller than the cloth's squares: more cells=, or a wider thing under it")
            else:
                fault = (f"{name}: the cloth never came to rest on {', '.join(over)} (it lies "
                         f"{float(near.min()):.2f} studs from it at the nearest) - put it above what it falls "
                         "on" + (", or pin it where it reaches it" if pin is not None else ", or give it more frames="))
        settled = 0
        if fault is None and over:
            # SETTLED FLUSH (card maah; his limitations review: "contacts host surfaces flush (0 air gap)"): the
            # simulation stops a hair OFF what it lands on (its collision margin, ~0.025 studs) - every point within
            # that margin is laid ON the surface, a point a little further out part of the way (no kink where it
            # starts to hang), and its wall then grows away from the surface (rbx_garment.finish: outward)
            trees = []
            for part in over:
                c = next(o_ for o_, _g in self.parts if o_.name == part)
                cb = BL_FROM_RBX.inverted() @ c.matrix_world
                trees.append(BVHTree.FromPolygons([cb @ v.co for v in c.data.vertices],
                                                  [tuple(p_.vertices) for p_ in c.data.polygons]))
            to_obj = (BL_FROM_RBX.inverted() @ o.matrix_world).inverted()
            ups = []
            for v, p in zip(o.data.vertices, pts):
                best = None
                for tree in trees:
                    loc, nrm, _idx, dist = tree.find_nearest(Vector(p))
                    if loc is not None and (best is None or dist < best[2]):
                        best = (loc, nrm, dist)
                if best is None or best[2] >= CLOTH_SETTLE[1]:
                    continue
                loc, nrm, dist = best
                k_ = 1.0 if dist <= CLOTH_SETTLE[0] else (CLOTH_SETTLE[1] - dist) / (CLOTH_SETTLE[1] - CLOTH_SETTLE[0])
                v.co = to_obj @ (Vector(p) + (loc - Vector(p)) * k_)
                ups.append((v.index, nrm))
                settled += 1
            o.data.update()
            if ups:   # (its faces turned AWAY from what it rests on: the wall grows up, never into the table)
                me_ = o.data
                vn = {i_: n_ for i_, n_ in ups}
                score = 0.0
                rot_ = (BL_FROM_RBX.inverted() @ o.matrix_world).to_3x3()
                for poly in me_.polygons:
                    hit_ = [vn[i_] for i_ in poly.vertices if i_ in vn]
                    if hit_:
                        score += float((rot_ @ poly.normal).normalized().dot(sum(hit_, Vector()).normalized()))
                if score < 0:
                    bm_ = bmesh.new()
                    bm_.from_mesh(me_)
                    bmesh.ops.reverse_faces(bm_, faces=bm_.faces[:])
                    bm_.to_mesh(me_)
                    bm_.free()
        rbx_garment.finish(self, name, float(thick_mm))
        o.vertex_groups.clear()   # (the simulation's pin group: nothing of the simulation stays on the mesh)
        if settled:
            self.design.setdefault("cloth_settled", {})[str(name)] = settled
        self._cloths[str(name)] = {"over": over, "pinned": pin is not None, "resting": round(resting, 3),
                                   "through": round(through, 4), "seconds": facts.get("seconds"),
                                   "y": [round(float(pts[:, 1].min()), 3), round(float(pts[:, 1].max()), 3)],
                                   "problem": fault}

    def kitbash(self, name=None, asset=None, part=None, mat=None, pos=(0, 0, 0), rot=(0, 0, 0), scale=1.0, group="main", **v4_kwargs):
        """A PART LENT BY ANOTHER BUILD (kitbashing) OR A V4 PARAMETRIC KITBASH PART (`rbx_assembly`):
        Legacy lender form:
            a.kitbash("Pommel", "claymore", "Pommel", "steel", pos=(0, -0.4, 0), scale=0.8)
        v4 Parametric library form (when first arg is in `rbx_assembly.PART_KINDS`):
            a.kitbash("fastener", "Bolt_01", kind="socket", diameter_mm=6.0, mat="titanium")"""
        import rbx_assembly as _rbx_assembly  # noqa: PLC0415

        if part is None and (
            (isinstance(name, str) and name.strip().lower() in _rbx_assembly.PART_KINDS)
            or (name is None and isinstance(v4_kwargs.get("kind"), str)
                and v4_kwargs["kind"].strip().lower() in _rbx_assembly.PART_KINDS)
        ):
            part_kind = name if name is not None else v4_kwargs.pop("kind")
            part_name = asset if asset is not None else v4_kwargs.pop("name")
            return rbx_v4_api.V4AuthoringMixin.kitbash(
                self,
                part_kind,
                part_name,
                mat=mat,
                group=group,
                pos=pos,
                rot=rot,
                scale=scale,
                **v4_kwargs,
            )
        if v4_kwargs:
            raise TypeError(f"kitbash() got unexpected keyword arguments: {', '.join(sorted(v4_kwargs))}")
        if name is None or asset is None or part is None or mat is None:
            raise TypeError("kitbash(name, asset, part, mat, ...) requires name, asset, part, and mat")
        asset, part = str(asset), str(part)
        if not asset.startswith("_selftest_"):   # (the kit's own fixtures are nobody's work to protect)
            sys.path.insert(0, os.path.join(REPO, "kit", "tools"))
            import parts as _parts  # noqa: PLC0415

            # (his own verdicts only: a guessed row neither lends nor hides the real one before it)
            mine = [v_ for v_ in _parts.verdicts(REPO, "3d") if v_["name"] == asset and not v_["guessed"]]
            last = max(mine, key=_parts.when) if mine else None
            loved = last is not None and (
                (last["score"] is not None and last["score"] >= _parts.LOVED) or last["direction"] == "keep")
            if not loved:
                raise ValueError(f'kitbash: "{asset}" may not lend its geometry - only a build the owner approved '
                                 "does (a verdict of 7 or more, or keep)"
                                 + (f': its last verdict is {last["score"] if last["score"] is not None else last["direction"]}'
                                    if last else ": it has no verdict of his"))
        path = os.path.join(BUILD, "models", f"{asset}.blend")
        if not os.path.isfile(path):
            raise ValueError(f'kitbash: no built model at {_rel(path)} - build "{asset}" first')
        if not asset.startswith("_selftest_"):
            # (his verdict is on a BUILD, not a name: one rebuilt since he judged it lends nothing - card upjv)
            man_ = os.path.join(BUILD, "models", f"{asset}.manifest.json")
            bid_ = None
            if os.path.isfile(man_):
                with open(man_, encoding="utf-8") as fh_:
                    bid_ = (json.load(fh_) or {}).get("build_id")
            ok_, why_ = _parts.judged_this_build(last, bid_, os.path.getmtime(path))
            if not ok_:
                raise ValueError(f'kitbash: "{asset}" may not lend its geometry - {why_}: his verdict is on the '
                                 "build he saw. Ask him about this build (kit verdict ... --build <its build_id>), "
                                 "or lend from the build he judged")
        kinds_ = (bpy.data.materials, bpy.data.images, bpy.data.textures, bpy.data.node_groups)
        before_ = [set(k_) for k_ in kinds_]
        with bpy.data.libraries.load(path, link=False) as (src, dst):
            dst.objects = [n_ for n_ in src.objects if n_ == asset or n_.startswith(asset + "_")]
        got, had = None, []
        try:
            for o in dst.objects:
                if o is None or o.type != "MESH":
                    continue
                names = list(o.get("kit_parts") or [])
                had += [n_ for n_ in names if "~" not in n_]
                attr = o.data.attributes.get("kit_part")
                if part not in names or attr is None:
                    continue
                want = names.index(part)
                bm = bmesh.new()
                bm.from_mesh(o.data)
                layer = bm.faces.layers.int.get("kit_part")
                bmesh.ops.delete(bm, geom=[f for f in bm.faces if f[layer] != want], context="FACES")
                loose = [v for v in bm.verts if not v.link_faces]
                if loose:
                    bmesh.ops.delete(bm, geom=loose, context="VERTS")
                # the lender's mesh is in the world as its build left it: into the model's frame, about its own middle
                to_rbx = BL_FROM_RBX.inverted() @ o.matrix_world
                for v in bm.verts:
                    v.co = to_rbx @ v.co
                lo = Vector([min(v.co[i] for v in bm.verts) for i in range(3)])
                hi = Vector([max(v.co[i] for v in bm.verts) for i in range(3)])
                for v in bm.verts:
                    v.co = (v.co - (lo + hi) / 2) * float(scale)
                bmesh.ops.recalc_face_normals(bm, faces=bm.faces[:])
                open_ = sum(1 for e in bm.edges if not e.is_manifold)
                got = bm
                break
        finally:
            for o in dst.objects:
                if o is not None:
                    data = o.data
                    bpy.data.objects.remove(o)
                    if data is not None and data.users == 0:
                        bpy.data.meshes.remove(data)
            # a build lends its SHAPE: the lender's materials and baked pictures came in with its objects and go
            for k_, was_ in zip(kinds_, before_):
                for item_ in [i_ for i_ in k_ if i_ not in was_]:
                    k_.remove(item_)
        if got is None:
            raise ValueError(f'kitbash: "{asset}" has no part "{part}" (its parts: {", ".join(sorted(set(had))[:12]) or "none"})')
        # (a lender's part comes as its build LEFT it: a face nobody could see there was dropped - said here, and
        #  closed by this build's own repair, which says so too)
        self.design.setdefault("kitbashed", []).append({"name": str(name), "from": asset, "part": part,
                                                         "scale": float(scale), "open_edges": int(open_)})
        return self._emit(name, got, mat, group, pos, rot)

    def _cut_out(self, obj, group, textures):
        """the group's colour map WITH ITS ALPHA, written beside the bake's own (<...>_color_cut.png): 0 at the
        texels a.cutout cuts away on its parts (and on their copies), 255 everywhere else, the cut carried into
        the margin round the islands. The bake's own file is never touched (its cache and its kept passes stay
        valid; a cut taken out of the script leaves nothing behind): the cut map is made again each build, from
        the mesh and the rule. -> ([{"part", "cut"}], the cut map's path) or None"""
        import numpy as np  # noqa: PLC0415
        import rbx_card  # noqa: PLC0415

        names, attr = list(obj.get("kit_parts") or []), obj.data.attributes.get("kit_part")
        mine = {i: n for i, n in enumerate(names) if n.split("~")[0] in self._cutouts}
        color = (textures or {}).get("color") if isinstance(textures, dict) else None
        if not mine or attr is None or not color:
            return None
        me = obj.data
        me.calc_loop_triangles()
        nt = len(me.loop_triangles)
        ids = np.empty(len(me.polygons), np.int32)
        attr.data.foreach_get("value", ids)
        uv = np.empty(len(me.loops) * 2, np.float64)
        me.uv_layers.active.data.foreach_get("uv", uv)
        uv = uv.reshape(-1, 2)
        tri, tv, tp = np.empty(nt * 3, np.int64), np.empty(nt * 3, np.int64), np.empty(nt, np.int64)
        me.loop_triangles.foreach_get("loops", tri)
        me.loop_triangles.foreach_get("vertices", tv)
        me.loop_triangles.foreach_get("polygon_index", tp)
        tri, tv = tri.reshape(-1, 3), tv.reshape(-1, 3)
        co = np.empty(len(me.vertices) * 3, np.float64)
        me.vertices.foreach_get("co", co)
        m = np.array(BL_FROM_RBX.inverted() @ obj.matrix_world, np.float64)
        co = co.reshape(-1, 3) @ m[:3, :3].T + m[:3, 3]                     # the model's frame, studs
        card_attr = me.attributes.get("kit_card")   # (a.card: each point's place ON the card - its picture bends with it)
        card_co = None
        if card_attr is not None and self._cards:
            card_co = np.empty(len(me.vertices) * 3, np.float64)
            card_attr.data.foreach_get("vector", card_co)
            card_co = card_co.reshape(-1, 3)
        path = color if os.path.isabs(color) else os.path.join(REPO, color)
        n = _png_side(path) or self.tex
        alpha = np.full((n, n), 255, np.uint8)
        said = []
        for i, name in sorted(mine.items()):
            rule = self._cutouts[name.split("~")[0]]
            sel = ids[tp] == i
            if not sel.any():
                continue
            on_card = card_co is not None and name.split("~")[0] in self._cards and rule["keep"] is None
            rows, cols, pts = rbx_cutout.texels(uv[tri[sel]], (card_co if on_card else co)[tv[sel]], n)
            corners = co[np.unique(tv[sel])]
            place = None if on_card else self._copy_place.get(name)   # (a copy is asked where the PART stands)
            if place is not None:
                back = np.array(place.inverted(), np.float64)
                pts = pts @ back[:3, :3].T + back[:3, 3]
                corners = corners @ back[:3, :3].T + back[:3, 3]
            if rule.get("soft"):   # (a.fade: every texel its own degree)
                solid = rbx_cutout.grade_by_rule(pts, rule["keep"]) if rule["keep"] is not None else \
                    rbx_cutout.grade_by_picture(pts, self._cut_alpha(rule["picture"], rule["level"]),
                                                rbx_card.frame() if on_card else rbx_cutout.frame_of(corners))
                alpha = np.minimum(alpha, rbx_cutout.alpha_graded(n, rows, cols, solid))
                said.append({"part": name, "cut": round(rbx_cutout.clear(solid), 4), "soft": True,
                             "grades": rbx_cutout.grades(solid), "kind": rbx_cutout.fade_kind(solid)})
                continue
            if rule["keep"] is not None:
                kept = rbx_cutout.by_rule(pts, rule["keep"])
            else:
                kept = rbx_cutout.by_picture(pts, self._cut_alpha(rule["picture"], rule["level"]),
                                             rbx_card.frame() if on_card else rbx_cutout.frame_of(corners),
                                             rule["level"])
            alpha = np.minimum(alpha, rbx_cutout.alpha_map(n, rows, cols, kept))
            said.append({"part": name, "cut": round(rbx_cutout.share(kept), 4)})
        if not said:
            return None
        w_, r_, a_, b_ = rbx_uvcheck.runs(uv[tri], n)                       # every texel some face of the group covers
        covered = np.zeros(n * (n + 1), np.int32)
        np.add.at(covered, r_ * (n + 1) + a_, 1)
        np.add.at(covered, r_ * (n + 1) + b_, -1)
        covered = np.cumsum(covered.reshape(n, n + 1), axis=1)[:, :n] > 0
        alpha = rbx_cutout.into_margin(alpha, covered, int(2 * UV_PAD_PX))
        cut_path = path[:-4] + "_cut.png"
        src = bpy.data.images.load(path, check_existing=False)
        try:
            px = np.empty(n * n * 4, np.float32)
            src.pixels.foreach_get(px)
        finally:
            bpy.data.images.remove(src)
        px = px.reshape(n, n, 4)
        px[..., 3] = alpha.astype(np.float32) / 255.0
        out = bpy.data.images.new(f"{obj.name}_color_cut", n, n, alpha=True)
        try:
            out.alpha_mode = "STRAIGHT"
            out.pixels.foreach_set(px.ravel())
            tmp = cut_path[:-4] + ".tmp.png"
            out.filepath_raw = tmp
            out.file_format = "PNG"
            out.save()
            _replace(tmp, cut_path)
        finally:
            bpy.data.images.remove(out)
        # the preview shows the cut too (what the game shows): the saved map's alpha drives the surface's
        mat = obj.data.materials[0] if obj.data.materials else None
        bsdf = mat.node_tree.nodes.get("Principled BSDF") if mat and mat.use_nodes else None
        if bsdf is not None:
            # (the surface's own colour node takes the cut map - the same colour, with its alpha - and is the
            #  material's active texture: the sheet's plain views draw THAT one, cut and all)
            link = bsdf.inputs["Base Color"].links[0] if bsdf.inputs["Base Color"].is_linked else None
            node = link.from_node if link and link.from_node.type == "TEX_IMAGE" else                 mat.node_tree.nodes.new("ShaderNodeTexImage")
            node.image = bpy.data.images.load(cut_path, check_existing=False)
            # (the colour as it is in the file, whatever its alpha: read "associated", a half-clear texel's colour
            #  comes out half as light - a faded master's game version was baked from that, a dirty dark fade)
            node.image.alpha_mode = "CHANNEL_PACKED"
            mat.node_tree.links.new(node.outputs["Alpha"], bsdf.inputs["Alpha"])
            mat.node_tree.nodes.active = node
        return said, _rel(cut_path)

    def flow(self, part, iterations=None, strength=None, sharp=None):
        """EDGE FLOW, MOVED (rbx_flow; Blender's LoopTools Relax / Space): every vertex of a part slides over the
        part's OWN surface toward the middle of its neighbours, so loops bunched together (a.loop at=[...] packed at
        one end, a generated mesh's crowded rings) spread out evenly and needle triangles open up. The shape is
        held: a vertex on a sharp edge (its faces turning past `sharp` degrees, default rbx_flow.SHARP_DEG) or on
        the part's border slides ALONG that edge only, a corner never moves, and every other vertex is laid back on
        the surface it started on - its own smooth region of it, never across a sharp edge. Its copies (a.mirror,
        a.repeat) move the same way; a line between two materials is held as a sharp edge is. Refused, with nothing
        moved: a CAD part (its tessellation is its code's), a generated or imported mesh still carrying its own
        painted map (gen_uv: the paint would slide), a copy no longer the part point for point (a.conform, a.repair).
            a.loop("Panel", "X", at=[0.02, 0.04, 0.06, 0.5])   # four bunched at one end ...
            a.flow("Panel")                                    # ... spread evenly
        iterations (default rbx_flow.ITERATIONS) passes of `strength` (0..1, default rbx_flow.STRENGTH) each. The
        design record says how even the loops were and are (rbx_flow.spread: 0 = evenly spaced) and how far any
        vertex lies off the surface it started on (mm). Refused when no vertex of the part may move."""
        import numpy as np  # noqa: PLC0415
        import rbx_flow  # noqa: PLC0415
        import rbx_transfer  # noqa: PLC0415
        from mathutils.bvhtree import BVHTree  # noqa: PLC0415

        it = rbx_flow.ITERATIONS if iterations is None else iterations
        st = rbx_flow.STRENGTH if strength is None else strength
        sh = rbx_flow.SHARP_DEG if sharp is None else sharp
        try:
            ok = float(it) == int(it) and 1 <= int(it) <= 500
        except (TypeError, ValueError, OverflowError):
            ok = False
        if not ok:
            raise ValueError(f"flow: iterations={iterations!r} - a whole number 1..500")
        if not (isinstance(st, (int, float)) and not isinstance(st, bool) and 0 < float(st) <= 1):
            raise ValueError(f"flow: strength={strength!r} - over 0 and at most 1")
        if not (isinstance(sh, (int, float)) and not isinstance(sh, bool) and 1 <= float(sh) < 180):
            raise ValueError(f"flow: sharp={sharp!r} - degrees, 1..179")
        obj, pts = self._part_points(part, "flow")
        me = obj.data
        # (refused, with nothing moved - review 2026-11-17: a CAD part's shape and own normals are its code's; a
        # generated or imported mesh's own map (gen_uv) is painted on its corners - slid vertices swim the paint)
        if (obj.get("kit_brep_normals") or any(o.name == f"{part}~high" for o, _g in self._high_parts)
                or any(c.get("part") == part for c in self.design.get("cad") or [])):
            raise ValueError(f'flow: "{part}" is a CAD part - its tessellation is its code\'s (a.cad(tol=, angle=))')
        if me.uv_layers.get("gen_uv") is not None:
            raise ValueError(f'flow: "{part}" carries its own painted map (gen_uv: a generated or imported mesh texture, '
                             "laid on its corners) - sliding its vertices would slide the paint")
        bm = bmesh.new()
        bm.from_mesh(me)
        bm.verts.ensure_lookup_table()
        bm.edges.ensure_lookup_table()
        edges = np.array([(e.verts[0].index, e.verts[1].index) for e in bm.edges], int).reshape(-1, 2)
        lim = math.radians(float(sh))
        # (held: a border, a sharp edge, and the line between two materials - a zone's straight cut stays straight)
        held = np.array([len(e.link_faces) != 2 or e.calc_face_angle(0.0) > lim
                         or e.link_faces[0].material_index != e.link_faces[1].material_index for e in bm.edges], bool)
        # each face's smooth REGION: faces joined across edges that are not held - a free vertex is laid back on its
        # own region only, never across a sharp edge onto the next (review: a rod's end ring at 2 passes collapsed
        # onto its cap - every vertex "on the surface", the shape gone)
        bm.faces.ensure_lookup_table()
        region = np.full(len(bm.faces), -1, int)
        for f0 in bm.faces:
            if region[f0.index] >= 0:
                continue
            region[f0.index] = f0.index
            stack = [f0]
            while stack:
                f_ = stack.pop()
                for e_ in f_.edges:
                    if held[e_.index]:
                        continue
                    for g_ in e_.link_faces:
                        if region[g_.index] < 0:
                            region[g_.index] = f0.index
                            stack.append(g_)
        vregion = np.full(len(bm.verts), -1, int)
        for v_ in bm.verts:
            if v_.link_faces:
                vregion[v_.index] = region[v_.link_faces[0].index]
        bm.free()
        polys = [tuple(p_.vertices) for p_ in me.polygons]
        if not len(edges) or not polys:
            raise ValueError(f'flow: "{part}" has no faces to slide over')
        kind, chain = rbx_flow.classify(pts, edges, held)
        if not (kind < 2).any():
            raise ValueError(f'flow: every vertex of "{part}" is a corner (no face with room to slide in) - nothing '
                             "moves; a.loop gives a long face vertices to spread")
        tree = BVHTree.FromPolygons([Vector(p_) for p_ in pts.tolist()], polys)
        verts_ = [Vector(p_) for p_ in pts.tolist()]
        trees = {}

        def tree_of(r_):
            if r_ not in trees:
                trees[r_] = BVHTree.FromPolygons(verts_, [polys[i_] for i_ in np.flatnonzero(region == r_)])
            return trees[r_]

        def project(q, idx):
            return np.array([tuple(tree_of(int(vregion[i_])).find_nearest(Vector(x))[0])
                             for x, i_ in zip(np.asarray(q).tolist(), idx)])

        new = rbx_flow.relax(pts, edges, kind, chain, project, int(it), float(st), held_edges=edges[held])
        k = float(getattr(self, "mm_per_stud", None) or rbx_transfer.MM_PER_STUD)
        off = max((tree.find_nearest(Vector(x))[3] or 0.0) for x in new.tolist()) * k if len(new) else 0.0
        disp = new - pts
        n = len(pts)
        go = np.flatnonzero(np.abs(disp).max(axis=1) > 0.0)   # (only the vertices that moved are written: twins stay
        to_rbx = BL_FROM_RBX.inverted()                         # bit for bit where nothing slid)
        writes = []
        for o_ in [obj, *self._copies.get(obj.name, [])]:   # (the part and its copies: never its detailed version)
            place = self._copy_place.get(o_.name) if (o_ is not obj or o_.name in self._placed) else None
            if place is None and o_ is not obj:
                continue
            world = to_rbx @ o_.matrix_world
            to_part = np.array(world if place is None else place.inverted() @ world, np.float64)
            co = np.empty(len(o_.data.vertices) * 3, np.float32)
            o_.data.vertices.foreach_get("co", co)
            q = co.reshape(-1, 3).astype(np.float64) @ to_part[:3, :3].T + to_part[:3, 3]
            # (a copy is moved by the part's slide vertex by vertex ONLY where it is still the part, point for point:
            # one a.conform bent where it stands, or a weld collapsed differently, is refused by name - never skipped)
            if len(q) != n or (o_ is not obj and float(np.abs(q - pts).max()) > 1e-4):
                raise ValueError(f'flow: "{o_.name}" (a copy of "{part}") is no longer the part point for point (a '
                                 "conform or repair changed it where it stands) - flow the part before those steps")
            writes.append((o_, to_part, co, q))
        for o_, to_part, co, q in writes:
            back = np.linalg.inv(to_part)
            q2 = q[go] + disp[go]
            co = co.reshape(-1, 3)
            co[go] = (q2 @ back[:3, :3].T + back[:3, 3]).astype(np.float32)
            o_.data.vertices.foreach_set("co", co.ravel())
            o_.data.update()
        moved = int((np.linalg.norm(disp, axis=1) * k > 1e-3).sum())
        rec = {"part": part, "said": f"flow x{int(it)}", "kind": "flow", "moved": moved,
               "spread_before": round(rbx_flow.spread(pts, edges), 4), "spread_after": round(rbx_flow.spread(new, edges), 4),
               "off_mm": round(float(off), 4)}
        self.design.setdefault("modelled", []).append(rec)
        return rec

    PRIVATE_ONLY_ENGINES = {"hunyuan3d-omni", "hunyuan3d-2mv", "hunyuan3d-paint", "hunyuan3d-2", "partcrafter"}

    def import_mesh(self, name, path, height=None, size=None, pos=(0, 0, 0), rot=(0, 0, 0), group="main",
                    ground=True, mat=None, crop=None, rough=None, scan=None, scan_m=None, scan_mix=0.5, stretch=False,
                    life=None, regions=None, bands=None, high=None, _fit=None):
        """A GENERATED (or downloaded) mesh as one part: a GLB / glTF — kit gen's <name>.gen.glb, TRELLIS.2's shape with
        its own PBR maps — or an OBJ / FBX. Scaled uniformly to `height` (studs, its Y size) or to fit inside `size`
        (x, y, z), else inside the Asset's size=, else to its kind's real height (Asset(kind=...): kit/real_sizes.json);
        turned by `rot`; its base centred on `pos` (ground=False: its centre).
        It is a part like any other: cut it into moving pieces (a.cut, groups, joints), decorate it, mirror it; every
        gate checks it, and the bake carries its own textures into the model's maps (mat= swaps in a kit material). A
        generated mesh is dense (100k+ triangles): build it as a MASTER (stage="master"), then `kit optimize`.
        crop=((x0, x1), (y0, y1), (z0, z1)): keep only that box of what was generated — fractions of its own extents
        as imported (x right, y up, z back; None = the whole range) — the cuts capped flat, so the part stays closed
        (a wolf's head without the wings the generator gave it). The size and the placement are the kept piece's.
        Its own material (no mat=) keeps its painted colour; rough= sets one finish (the generator's roughness and
        metalness maps are guesses — Hunyuan Paint writes 0.9 everywhere, Pixal3D patchy chrome — so they go: rough,
        metal 0) and scan= lays a real surface's variation over it (a.material's scan=:
        the scan's colour mottling and roughness patches at scan_mix, its height as a fine bump) — a flat roughness
        reads as plastic. stretch=True with size=: each axis to its own size (sourced real sizes, graded: a generator's
        proportions are a guess — Pixal3D's Glock came out 14% too thin), instead of one scale that fits inside.
            a.import_mesh("Body", "assets/models/chest.gen.glb", height=3.2)
            a.import_mesh("Body", "assets/models/glock.paint.glb", height=0.8, rough=0.55, scan="Plastic010")
        regions={kit material: (r, g, b) or [(r, g, b), ...] (its shades) sRGB 0-255, ...}: the generated shape keeps its FORM, its painted texture only
        decides which kit material each face gets — the nearest colour, read at the face's own UVs, smoothed by its
        neighbours — so a red body, a black hose and a steel valve get real finishes (scan, life, wear from data)
        instead of the generator's muddy texture (owner 2026-10-16: the made props' "colour and texture horrible").
        The materials are made first with a.material(...); kit make writes them from the texture's colour clusters.
            a.material("paint", **rbx.finish("painted_metal", color=(0.5, 0.01, 0.02)), life="light")
            a.material("hose", **rbx.finish("rubber"))
            a.import_mesh("Body", "assets/models/extinguisher.clean.glb", height=1.38, rough=0.6,
                          regions={"paint": (171, 27, 31), "hose": (30, 28, 30)})
        bands=[(t0, t1, kit material), ...] (with regions=): heights (0 its bottom .. 1 its top) where a ROUND body is
        one colour all the way round — read from the VIEW's rows, not the generator's smeared texture (kit make:
        rbx_lathe.bands on the slices make_clean --round trued): a barrel's hoop a whole steel ring, an extinguisher's
        dome red. Only the body's own side faces take it (a lid, a handle crossing that height keep theirs).
        high=<path> (with Asset(low=...)): the dense mesh this one was RETOPOLOGISED from (kit/gen/retopo_part.py
        writes <part>.glb, its quad game mesh, and <part>_high.glb, the generator's surface as one skin, in one
        frame) - placed by this mesh's own fit and baked into its normal map, as an a.cad part's high is:
            a.import_mesh("Pommel", "build/hybrid/sword/Pommel.glb", high="build/hybrid/sword/Pommel_high.glb",
                          height=0.2)"""
        import numpy as np
        if high is not None and crop:
            raise ValueError("import_mesh: high= with crop= - crop the generated part before it is retopologised")

        if not os.path.isfile(path):
            raise FileNotFoundError(f"import_mesh: {path} not found — kit gen writes assets/models/<name>.gen.glb")
        rec = self._generator_record(path)
        if rec and (rec.get("private_only") or rec.get("engine") in self.PRIVATE_ONLY_ENGINES) and not self.private:
            raise ValueError(
                f"import_mesh: {path} was made by {rec.get('engine')}, whose licence forbids showing its output outside "
                "its territory (the Tencent Hunyuan community licence, s.5(c): not the EU, the UK, South Korea) — the "
                "owner's rule: private experiments only. Build this asset with rbx.Asset(..., private=True), or make "
                "the piece with an MIT generator (kit gen, kit gen views, kit gen texture)")
        before = set(bpy.data.objects)
        ext = os.path.splitext(path)[1].lower()
        if ext in (".glb", ".gltf"):
            bpy.ops.import_scene.gltf(filepath=os.path.abspath(path), merge_vertices=True)  # (glTF splits at seams)
        elif ext == ".obj":
            bpy.ops.wm.obj_import(filepath=os.path.abspath(path))
        elif ext == ".fbx":
            bpy.ops.import_scene.fbx(filepath=os.path.abspath(path))
        else:
            raise ValueError(f"import_mesh: {ext} — use .glb / .gltf / .obj / .fbx")
        new = [o for o in bpy.data.objects if o not in before]
        meshes = [o for o in new if o.type == "MESH" and len(o.data.polygons)]
        if len(meshes) != 1:
            for o in new:
                bpy.data.objects.remove(o, do_unlink=True)
            raise ValueError(f"import_mesh: {path} holds {len(meshes)} meshes — one per call (split the file)")
        src = meshes[0]
        mats = [m for m in src.data.materials if m]
        if mat is None and not mats:  # (a shape-only generator, unpainted: a plain grey surface of its own)
            plain = bpy.data.materials.new(f"{name}_plain")
            plain.use_nodes = True
            src.data.materials.append(plain)
            mats = [plain]
        if mat is None and len(mats) != 1:
            for o in new:
                bpy.data.objects.remove(o, do_unlink=True)
            raise ValueError(f"import_mesh: {path} has {len(mats)} materials — one, or pass mat= (a kit material)")
        bm = bmesh.new()
        bm.from_mesh(src.data)
        # one surface: vertices split at UV / normal seams are welded (UVs live on the face corners, so they stay)
        span = max(max(src.dimensions), 1e-9)
        bmesh.ops.remove_doubles(bm, verts=bm.verts, dist=span * 1e-6)
        # its world placement, then Blender -> Roblox space (the frame _emit expects)
        bm.transform(BL_FROM_RBX.inverted() @ src.matrix_world)
        xs = np.array([v.co[:] for v in bm.verts], dtype=np.float64)
        lo, hi = xs.min(axis=0), xs.max(axis=0)
        if crop:
            for axis, rng in enumerate(crop):
                for end, sign in zip(rng or (), (-1.0, 1.0)):
                    if end is None or (sign < 0 and end <= 0) or (sign > 0 and end >= 1):
                        continue
                    no = Vector([sign if i == axis else 0.0 for i in range(3)])
                    co = Vector([lo[i] + (hi[i] - lo[i]) * end if i == axis else 0.0 for i in range(3)])
                    bmesh.ops.bisect_plane(bm, geom=bm.verts[:] + bm.edges[:] + bm.faces[:], plane_co=co, plane_no=no,
                                           clear_outer=True)  # (outer: past the plane, the side its normal points)
            bmesh.ops.holes_fill(bm, edges=[e for e in bm.edges if e.is_boundary], sides=0)  # the cuts, capped
            if not bm.faces:
                raise ValueError(f"import_mesh: crop={crop} keeps nothing of {path}")
            xs = np.array([v.co[:] for v in bm.verts], dtype=np.float64)
            lo, hi = xs.min(axis=0), xs.max(axis=0)
        ext3 = np.maximum(hi - lo, 1e-9)
        target = size or self.design.get("size")
        typical = rbx_sizes.typical(self.design["kind"], mm_per_stud=self.mm_per_stud) if self.design.get("kind") else None
        if stretch and not size:
            raise ValueError("import_mesh: stretch=True fits each axis to size=(x, y, z) — give size=")
        if height:
            k = float(height) / ext3[1]
        elif target:
            k = min(float(t) / e for t, e in zip(target, ext3) if t)
        elif typical and typical[1]:  # (a generator's output is a unit box: the kind's real height sizes it)
            k = float(typical[1]) / ext3[1]
        else:
            k = 1.0
        centre = (lo + hi) / 2
        shift = (-centre[0], -(lo[1] if ground else centre[1]), -centre[2])
        scale = Matrix.Scale(k, 4)
        if stretch:  # (an axis without a size takes the others' mean)
            ks = [float(t) / e if t else None for t, e in zip(size, ext3)]
            known = [q for q in ks if q]
            ks = [q or sum(known) / len(known) for q in ks]
            scale, k = Matrix.Diagonal((*ks, 1.0)), sum(ks) / 3
        if _fit is not None:   # (a high= mesh: placed by its LOW's own fit - the two share one frame, never refitted)
            scale, shift, k = _fit
        bm.transform(scale @ Matrix.Translation(Vector(shift)))
        # a generator's surface can keep a few pinholes: small boundary loops are filled (kept only if fewer faults)
        bm = _close_tears(bm, self._scaled(0.05, 0.01, 0.25, 0.2))
        # outward as a whole: a generator's surface can self-intersect, where per-island recalculation guesses wrong —
        # the sign of the enclosed volume decides
        vol = 0.0
        for f in bm.faces:
            vs = [v.co for v in f.verts]
            for i in range(1, len(vs) - 1):
                vol += vs[0].dot(vs[i].cross(vs[i + 1])) / 6.0
        if vol < 0:
            bmesh.ops.reverse_faces(bm, faces=bm.faces)
        kit_mat = mat
        if kit_mat is None:
            m = mats[0]
            kit_mat = f"gen_{name}"
            nt = m.node_tree
            # its textures read ITS OWN UVs ("gen_uv"); the kit's atlas unwrap writes "UVMap" (_unwrap)
            uvn = nt.nodes.new("ShaderNodeUVMap")
            uvn.uv_map = "gen_uv"
            for node in [n for n in nt.nodes if n.type == "TEX_IMAGE"]:
                nt.links.new(uvn.outputs["UV"], node.inputs["Vector"])
            bsdf = next((n for n in nt.nodes if n.type == "BSDF_PRINCIPLED"), None)
            color, metal = (0.5, 0.5, 0.5), 0.0
            if bsdf is not None:
                img_node = self._source_image(bsdf.inputs["Base Color"])
                if img_node is not None and img_node.image is not None:
                    px = np.empty(len(img_node.image.pixels), np.float32)
                    img_node.image.pixels.foreach_get(px)
                    rgb = px.reshape(-1, 4)[::7, :3].astype(np.float64)
                    if img_node.image.colorspace_settings.name == "sRGB":
                        rgb = np.where(rgb <= 0.04045, rgb / 12.92, ((rgb + 0.055) / 1.055) ** 2.4)
                    color = tuple(float(v) for v in rgb.mean(axis=0))
                elif not bsdf.inputs["Base Color"].is_linked:
                    color = tuple(bsdf.inputs["Base Color"].default_value)[:3]
                if not bsdf.inputs["Metallic"].is_linked:
                    # glTF's metallicFactor defaults to 1: a generator that leaves it unset (Hunyuan Paint) is not
                    # saying "chrome" — a black pistol read as dark metal, a white-edged sketch in the hero render
                    if ext in (".glb", ".gltf") and not _gltf_declares_metal(path):
                        bsdf.inputs["Metallic"].default_value = 0.0
                    metal = float(bsdf.inputs["Metallic"].default_value)
            if bsdf is not None and rough is not None:
                # one known finish replaces the generator's metal / roughness MAPS (its guesses: Pixal3D's Glock came
                # back patchy chrome, metal 5..223 over one polymer surface): rough, metal 0 (a coat)
                for socket, value in (("Roughness", float(rough)), ("Metallic", 0.0)):
                    for link in list(bsdf.inputs[socket].links):
                        nt.links.remove(link)
                    bsdf.inputs[socket].default_value = value
                metal = 0.0
            if bsdf is not None and scan:
                # (its roughness and a faint relief only: at full strength its colour streaks crossed the painted
                # photo colours — fresh judges, 2026-10-09: "diagonal scratch streaks across the slide")
                self._scan_material(nt, bsdf, scan, scan_m, 0.3 * scan_mix, scan_mix, color_mix=0.0)
            self.mats[kit_mat] = {"mat": m, "alpha": 1.0, "color": color, "metal": metal, "emit": 0.0, "wear": 0.0,
                                  "chip": 0.0, "under": (0.56, 0.57, 0.6), "grime": 0.0, "pattern": None,
                                  "pattern_scale": 1.0, "scan": scan, "imported": path.replace("\\", "/")}
            if life is not None:   # (what its life did to it, as a.material(life=): the class from its own average)
                self.mats[kit_mat].update(rbx_pbr.resolve_life({}, life, color, metal,
                                                               float(rough) if rough is not None else 0.5))
                self.mats[kit_mat]["life"] = life
        src_img = None
        if regions and mat is None:
            m0 = mats[0] if mats else None
            b0 = next((n for n in m0.node_tree.nodes if n.type == "BSDF_PRINCIPLED"), None) if m0 and m0.use_nodes else None
            node = self._source_image(b0.inputs["Base Color"]) if b0 is not None else None
            src_img = node.image if node is not None else None
            if src_img is None:
                raise ValueError(f"import_mesh: regions= needs {path}'s painted colour texture (it has none)")
        for o in new:
            bpy.data.objects.remove(o, do_unlink=True)
        obj = self._emit(name, bm, kit_mat, group, pos, rot)
        for o in [obj, *self._copies[name]]:
            o["kit_import"] = 1   # (form="organic" counts it in the quality score's organic share)
            if o.data.uv_layers:
                o.data.uv_layers[0].name = "gen_uv"
            if src_img is not None:
                self._regions_by_colour(o, src_img, regions, bands)
            if len(o.data.polygons) > CHART_FACES:   # (a dense scan / generated surface: UV charts by its form when it
                self._chart_names.add(o.name)        #  shares a group with kit parts — _unwrap_charts)
        rec_ = {"part": name, "path": path.replace("\\", "/"), "scale": round(k, 6), "group": group}
        if _fit is None:   # (its TOPOLOGY: quads, or the triangle soup a generator / a decimate leaves - rbx_quads)
            import rbx_quads  # noqa: PLC0415
            share_, tris_ = rbx_quads.polygon_share([list(p_.vertices) for p_ in obj.data.polygons],
                                                    np.array([v_.co[:] for v_ in obj.data.vertices]))
            rec_["topology"] = {"quad_share": round(share_, 4), "triangles": tris_}
        self.design.setdefault("imported", []).append(rec_)
        if high is not None:   # the part's HIGH: its bake source on the high-and-low route (kit/gen/retopo_part.py)
            self._import_high(obj, name, high, group, (scale.copy(), tuple(shift), k),
                              dict(pos=pos, rot=rot, ground=ground, mat=mat, rough=rough, scan=scan, scan_m=scan_m,
                                   scan_mix=scan_mix, life=life))
        return obj

    def _import_high(self, low, name, high, group, fit, kw):
        """import_mesh(..., high=<path>): the dense mesh the low was retopologised FROM (kit/gen/retopo_part.py writes
        both in one frame) imported as "<name>~high" by the low's own fit, and made the part's bake source - out of
        every render but the bake's, its relief baked into the low's normal map like an a.cad part's high"""
        if not self.low_budget:
            raise ValueError(f"import_mesh {name}: high= is the high-and-low route's - build with Asset(low=...) (the "
                             "low alone is a game mesh already: drop high=)")
        if self._copies.get(name):
            raise ValueError(f"import_mesh {name}: high= on a part already copied - give the high before a.mirror / "
                             "a.repeat")
        self._in_high = True
        try:
            h = self.import_mesh(f"{name}~high", high, group=group, _fit=fit, **kw)
        finally:
            self._in_high = False
        self.parts = [(o, g) for o, g in self.parts if o is not h]
        h.hide_render = True
        self._high_parts.append((h, group))
        self.design["imported"][-1]["role"] = "high"
        self.design["imported"][-2]["high"] = str(high).replace("\\", "/")
        return h

    def _regions_by_colour(self, obj, img, regions, bands=None):
        """each face of an imported mesh -> the kit material whose colour is nearest its painted colour (read at its
        own UV centre in the generator's texture), smoothed over its neighbours (import_mesh regions=)"""
        import numpy as np

        import rbx_regions

        names = list(regions)
        me = obj.data
        uvl = me.uv_layers.get("gen_uv") or (me.uv_layers[0] if me.uv_layers else None)
        if uvl is None:
            raise ValueError(f"import_mesh regions=: {obj.name} has no UVs to read its colour by")
        n_loops, n_polys = len(me.loops), len(me.polygons)
        uv = np.empty(n_loops * 2, np.float32)
        uvl.data.foreach_get("uv", uv)
        uv = uv.reshape(-1, 2)
        start = np.empty(n_polys, np.int32)
        total = np.empty(n_polys, np.int32)
        me.polygons.foreach_get("loop_start", start)
        me.polygons.foreach_get("loop_total", total)
        cen = np.add.reduceat(uv, start, axis=0) / total[:, None]
        w, h = img.size
        px = np.empty(w * h * 4, np.float32)
        img.pixels.foreach_get(px)
        px = px.reshape(h, w, 4)   # (bottom row first, as UV v)
        x = np.clip((cen[:, 0] % 1.0) * w, 0, w - 1).astype(np.int64)
        y = np.clip((cen[:, 1] % 1.0) * h, 0, h - 1).astype(np.int64)
        rgb = px[y, x, :3]
        if img.colorspace_settings.name != "sRGB":   # (a linear image: back to sRGB 0-255, the targets' space)
            rgb = np.where(rgb <= 0.0031308, rgb * 12.92, 1.055 * np.power(np.clip(rgb, 0, None), 1 / 2.4) - 0.055)
        lab = rbx_regions.nearest_family(rgb * 255.0, [regions[n] for n in names])   # (every shade of each region)
        # face adjacency in numpy (a Python loop over 280k faces ran the made props past their 10-minute budget): each
        # face corner's edge, sorted — two corners on one edge = two faces sharing it
        edge_of = np.empty(n_loops, np.int32)
        me.loops.foreach_get("edge_index", edge_of)
        face_of = np.repeat(np.arange(n_polys, dtype=np.int64), total)
        order = np.argsort(edge_of, kind="stable")
        se, sf = edge_of[order], face_of[order]
        same = se[1:] == se[:-1]
        pairs = np.stack([sf[:-1][same], sf[1:][same]], axis=1) if same.any() else np.zeros((0, 2), np.int64)
        lab = rbx_regions.smooth(lab, pairs)
        area = np.empty(n_polys, np.float32)
        me.polygons.foreach_get("area", area)
        lab = rbx_regions.despeckle(lab, pairs, area)   # (small stray patches -> the region around them)
        if bands:
            lab = self._band_labels(obj, lab, names, bands)
        me.materials.clear()
        for n in names:
            me.materials.append(self._mat(n))
        me.polygons.foreach_set("material_index", lab.astype(np.int32))
        me.update()
        shares = np.bincount(lab, minlength=len(names)) / max(n_polys, 1)
        self.design.setdefault("regions", {})[obj.name] = {n: round(float(s), 3) for n, s in zip(names, shares)}

    @staticmethod
    def _band_labels(obj, lab, names, bands, up=2):
        """import_mesh bands=: each band's ROUND-body side faces -> its material (a hoop row all steel in the view: the
        whole ring steel). Side faces only (|normal . up| < 0.75: a lid keeps its own), within 0.85-1.1 of the band's
        median radius round its median centre (a handle or a hose crossing that height keeps its own)."""
        import numpy as np

        # (in the WORLD's frame, Z up: the part's own data is in the kit's Roblox frame, Y up — read along its Z, the
        #  made barrel's bands ran front to back: a steel stripe down its side instead of hoops)
        me = obj.data
        M = np.array(obj.matrix_world, np.float64)
        n = len(me.polygons)
        cen = np.empty(n * 3, np.float32)
        nor = np.empty(n * 3, np.float32)
        me.polygons.foreach_get("center", cen)
        me.polygons.foreach_get("normal", nor)
        cen = cen.reshape(-1, 3) @ M[:3, :3].T + M[:3, 3]
        nor = nor.reshape(-1, 3) @ np.linalg.inv(M[:3, :3])
        nor /= np.maximum(np.linalg.norm(nor, axis=1, keepdims=True), 1e-12)
        co = np.empty(len(me.vertices) * 3, np.float32)
        me.vertices.foreach_get("co", co)
        z = (co.reshape(-1, 3) @ M[:3, :3].T + M[:3, 3])[:, up]
        lo, span = float(z.min()), max(float(np.ptp(z)), 1e-9)
        t = (cen[:, up] - lo) / span
        side = np.abs(nor[:, up]) < 0.75
        ax = [i for i in range(3) if i != up]
        lab = lab.copy()
        for t0, t1, name in bands:
            if name not in names:
                continue
            sel = side & (t >= t0) & (t < t1)
            if sel.sum() < 3:
                continue
            c0, c1 = np.median(cen[sel, ax[0]]), np.median(cen[sel, ax[1]])
            rho = np.hypot(cen[:, ax[0]] - c0, cen[:, ax[1]] - c1)
            rmed = float(np.median(rho[sel]))
            body = sel & (rho >= 0.85 * rmed) & (rho <= 1.1 * rmed)
            lab[body] = names.index(name)
        return lab

    @_low_guarded("a.fit_outline", group_of=lambda trace, view="side", group="main", *a, **k: group)
    def fit_outline(self, trace, view="side", group="main", max_move=0.06):
        """THE SHAPE TO ITS PHOTO'S OUTLINE: every vertex of the group's parts that this view shows outside the traced
        outline — or inside one of its holes (a trigger guard's opening) — is pulled, in the view's plane, onto the
        nearest outline edge; the depth along the view stays. The framing is a.project's (the parts' silhouette box
        is the outline's box), so what is carved and what is painted agree. For a generated shape fitted to a REAL
        photo (never a concept): its bulges come back to the measured outline (a Glock grip 10% too fat, the judges
        2026-10-09). max_move (box widths): a longer pull is a framing error, left alone.
            a.import_mesh("Body", "assets/models/glock.paint.glb", ...)
            a.fit_outline("glock_left", view="side")"""
        import numpy as np

        _tpath, t = rbx_project.load_trace(trace, REPO)
        hr = rbx_project.frame(t)[3]
        front = t.get("front", "right")
        bas = rbx_project.basis(view, front)
        _d, r_, u_ = bas
        objs = [o for o, g in self.parts if g == group]
        if not objs:
            raise ValueError(f'fit_outline: no part in group "{group}" (make the shape first)')
        rings = [np.array([rbx_project.design_to_ab(u, h, front, hr) for u, h in ring], np.float64)
                 for ring in [t["outline"]] + [hh for hh in t.get("holes", []) if len(hh) >= 3]]
        moved, worst = 0, 0.0
        for _pass in range(2):   # (a pulled-in extreme moves the box: the second pass frames by the new one)
            world = []
            for o in objs:
                M = np.array(o.matrix_world)
                co = np.empty(len(o.data.vertices) * 3)
                o.data.vertices.foreach_get("co", co)
                world.append((M, co.reshape(-1, 3) @ M[:3, :3].T + M[:3, 3]))
            ext = rbx_project.extents(np.concatenate([w for _m, w in world]), bas)
            for o, (M, W) in zip(objs, world):
                a, b = rbx_project.to_ab(W, bas, ext)
                da, db = rbx_project.outline_pull(a, b, rings, hr, max_move)
                if not (da.any() or db.any()):
                    continue
                dw = np.outer(da * (ext[1] - ext[0]), r_) + np.outer(db * (ext[3] - ext[2]), u_)
                local = (W + dw - M[:3, 3]) @ np.linalg.inv(M[:3, :3]).T
                o.data.vertices.foreach_set("co", local.ravel())
                o.data.update()
                if _pass == 0:
                    moved += int(((np.abs(da) + np.abs(db)) > 0).sum())
                worst = max(worst, float(np.linalg.norm(dw, axis=1).max()))
        self.design.setdefault("fit_outline", []).append(
            {"trace": os.path.basename(trace), "view": view, "vertices_moved": moved,
             "largest_move_mm": round(worst * (self.mm_per_stud or 280.0), 2)})
        return moved

    @_low_guarded("a.trim_to_outline", group_of=lambda trace, view="side", group="main", *a, **k: group)
    def trim_to_outline(self, trace, view="side", group="main"):
        """THE SHAPE CUT TO ITS PHOTO'S OUTLINE: the traced outline (its holes too — a trigger guard's opening) as a
        prism through the whole object along the view, framed exactly as a.project (the parts' silhouette box is the
        outline's box), and every part of the group INTERSECTED with it (a boolean): what a generator made outside
        the photographed silhouette is cut away with a crisp flat face, what it made inside stays. A REAL photo only
        (never a concept). Unlike fit_outline (vertices dragged onto the outline: a torn flank where many met), the
        cut leaves clean walls.
            a.import_mesh("Body", ...); a.trim_to_outline("glock_left", view="side")"""
        import numpy as np

        _tpath, t = rbx_project.load_trace(trace, REPO)
        hr = rbx_project.frame(t)[3]
        front = t.get("front", "right")
        d_, r_, u_ = (np.asarray(v, np.float64) for v in rbx_project.basis(view, front))
        objs = [o for o, g in self.parts if g == group]
        if not objs:
            raise ValueError(f'trim_to_outline: no part in group "{group}" (make the shape first)')
        pts = []
        for o in objs:
            M = np.array(o.matrix_world)
            co = np.empty(len(o.data.vertices) * 3)
            o.data.vertices.foreach_get("co", co)
            pts.append(co.reshape(-1, 3) @ M[:3, :3].T + M[:3, 3])
        ext = rbx_project.extents(np.concatenate(pts), (d_, r_, u_))
        rmin, rmax, umin, umax, dmin, dmax = ext
        margin = 0.05 * max(dmax - dmin, 1e-3)
        bm = bmesh.new()
        edges = []
        for ring in [t["outline"]] + [hh for hh in t.get("holes", []) if len(hh) >= 3]:
            ab = [rbx_project.design_to_ab(uu, hh, front, hr) for uu, hh in ring]
            vs = [bm.verts.new(Vector(r_ * (rmin + a * (rmax - rmin)) + u_ * (umin + b * (umax - umin))
                                      + d_ * (dmin - margin))) for a, b in ab]
            edges += [bm.edges.new((vs[k - 1], vs[k])) for k in range(len(vs)) if vs[k - 1] != vs[k]]
        bmesh.ops.remove_doubles(bm, verts=bm.verts, dist=1e-7)
        filled = bmesh.ops.triangle_fill(bm, use_beauty=True, use_dissolve=False, edges=bm.edges[:])
        faces = [f for f in filled["geom"] if isinstance(f, bmesh.types.BMFace)]
        if not faces:
            bm.free()
            raise ValueError(f"trim_to_outline: {trace}'s outline would not fill (a self-crossing trace?)")
        ex = bmesh.ops.extrude_face_region(bm, geom=faces)
        bmesh.ops.translate(bm, vec=Vector(d_ * ((dmax - dmin) + 2 * margin)),
                            verts=[e for e in ex["geom"] if isinstance(e, bmesh.types.BMVert)])
        bmesh.ops.recalc_face_normals(bm, faces=bm.faces)
        me = bpy.data.meshes.new(f"_trim_{view}")
        bm.to_mesh(me)
        bm.free()
        prism = bpy.data.objects.new(f"_trim_{view}", me)
        self.collection.objects.link(prism)
        cut_faces = 0
        try:
            for o in objs:
                if o.data.materials:
                    prism.data.materials.clear()
                    prism.data.materials.append(o.data.materials[0])   # (the cut walls: the part's own material)
                before = len(o.data.polygons)
                mod = o.modifiers.new("trim", "BOOLEAN")
                mod.operation, mod.object, mod.solver = "INTERSECT", prism, "EXACT"
                dg = bpy.context.evaluated_depsgraph_get()
                dg.update()
                result = bpy.data.meshes.new_from_object(o.evaluated_get(dg))
                o.modifiers.clear()
                if len(result.polygons) < 0.5 * before:   # (a boolean that ate the part: framing gone wrong, keep it)
                    bpy.data.meshes.remove(result)
                    continue
                old = o.data
                o.data = result
                bpy.data.meshes.remove(old)
                cut_faces += abs(len(result.polygons) - before)
        finally:
            bpy.data.objects.remove(prism, do_unlink=True)
            bpy.data.meshes.remove(me)
        self.design.setdefault("trim_to_outline", []).append(
            {"trace": os.path.basename(trace), "view": view, "faces_changed": cut_faces})
        return cut_faces

    def relief(self, name, path, mat, width=None, height=None, depth=0.05, base=0.01, pos=(0, 0, 0), rot=(0, 0, 0),
               group="main", step=1, both_sides=False, keep=None, bend=None, open_px=1, smooth=2):
        """An ORNAMENT as sculpture from its own reference picture — `lune run kit vision relief <cut-out>` writes
        <name>.relief.npz (heights from the picture's normals + depth, kit/gen/relief.py). Built in its own frame: the
        picture's right is +X, its up is +Y, the relief rises toward the viewer along +Z from a base `base` thick (so
        it can sink into the surface it decorates); `rot` turns that frame onto the part (a side of a gun: rot=(0, -90,
        0) faces -X with the picture's right toward +Z). Sized by `width` (or `height`) in studs; `depth` = the highest
        point's height. both_sides=True mirrors it through its base plane: a bilateral sculpture from its side profile
        (a head, a bust), the height at each point becoming its half-width. `keep`: a boolean mask (same size) to
        build only part of it (a head without its wing). `step` skips pixels (2 = a quarter of the triangles).
        open_px: strands of the outline thinner than 2 * open_px + 1 pixels are dropped first (a 2-pixel feather tip
        would be a sliver of geometry; the gates fail those). smooth: passes that round the outline's pixel steps (a
        45-degree run of stairs becomes a straight edge; 0 keeps the steps). bend(x, y) -> studs: shifts each point
        along +Z by that much, so a relief follows a curved surface (a wing on a housing that narrows toward its top:
        bend = how far the skin there stands out from the skin at the centre).
            a.relief("Wing", "build/vision/wolf.relief.npz", "bronze", width=0.7, depth=0.04, pos=..., rot=(0, -90, 0))"""
        import numpy as np

        if not os.path.isfile(path):
            raise FileNotFoundError(f"relief: {path} not found — lune run kit vision relief <cut-out.png> -o {path}")
        z = np.load(path)
        h, m = z["height"].astype(np.float64), z["mask"].astype(bool)
        if keep is not None:
            m = m & np.asarray(keep, dtype=bool)
        if step > 1:
            h, m = h[::step, ::step], m[::step, ::step]
        for _ in range(int(open_px)):  # opening: erode, then grow back what survived (3 x 3, numpy only)
            e = m.copy()
            e[1:, :] &= m[:-1, :]
            e[:-1, :] &= m[1:, :]
            e[:, 1:] &= m[:, :-1]
            e[:, :-1] &= m[:, 1:]
            g = e.copy()
            g[1:, :] |= e[:-1, :]
            g[:-1, :] |= e[1:, :]
            g[:, 1:] |= e[:, :-1]
            g[:, :-1] |= e[:, 1:]
            m = m & g
        Hp, Wp = m.shape
        if width:
            k = float(width) / Wp
        elif height:
            k = float(height) / Hp
        else:
            raise ValueError("relief: give width= or height= (studs)")
        # a cell is solid where all four of its corner pixels are inside the ornament
        cell = m[:-1, :-1] & m[1:, :-1] & m[:-1, 1:] & m[1:, 1:]
        if not cell.any():
            raise ValueError(f"relief: {path} has no solid area (its mask is thinner than 2 pixels everywhere)")
        used = np.zeros_like(m)
        used[:-1, :-1] |= cell
        used[1:, :-1] |= cell
        used[:-1, 1:] |= cell
        used[1:, 1:] |= cell
        # the outline: every cell edge with solid on one side only, as its two corner pixels (the walls)
        H1, W1 = cell.shape
        walls = []
        for i, j in zip(*np.nonzero(cell)):
            i, j = int(i), int(j)
            for (ni, nj), pq in (((i - 1, j), ((i, j), (i, j + 1))), ((i + 1, j), ((i + 1, j + 1), (i + 1, j))),
                                 ((i, j - 1), ((i + 1, j), (i, j))), ((i, j + 1), ((i, j + 1), (i + 1, j + 1)))):
                if not (0 <= ni < H1 and 0 <= nj < W1 and cell[ni, nj]):
                    walls.append(pq)
        xy = {(int(i), int(j)): ((j - (Wp - 1) / 2) * k, -(i - (Hp - 1) / 2) * k) for i, j in zip(*np.nonzero(used))}
        # round the pixel steps: Taubin smoothing of the outline's corners (a shrink pass, then an inflate pass, so the
        # ornament keeps its size); a corner where two runs of the outline touch (a bowtie) stays where it is
        nbr = {}
        for p, q in walls:
            nbr.setdefault(p, []).append(q)
            nbr.setdefault(q, []).append(p)
        ring = {p: n for p, n in nbr.items() if len(n) == 2}
        for _ in range(int(smooth)):
            for lam in (0.5, -0.53):
                xy.update({p: (xy[p][0] + lam * ((xy[a_][0] + xy[b_][0]) / 2 - xy[p][0]),
                               xy[p][1] + lam * ((xy[a_][1] + xy[b_][1]) / 2 - xy[p][1])) for p, (a_, b_) in ring.items()})
        bm = bmesh.new()
        top, bot = {}, {}
        lo = (-float(base)) if not both_sides else None
        for i, j in zip(*np.nonzero(used)):
            i, j = int(i), int(j)
            x, y = xy[i, j]
            ht = float(base) + h[i, j] * float(depth) if both_sides else h[i, j] * float(depth)
            dz = float(bend(x, y)) if bend else 0.0
            top[i, j] = bm.verts.new((x, y, ht + dz))
            bot[i, j] = bm.verts.new((x, y, (-ht if both_sides else lo) + dz))
        for i, j in zip(*np.nonzero(cell)):
            i, j = int(i), int(j)
            a_, b_, c_, d_ = (i, j), (i + 1, j), (i + 1, j + 1), (i, j + 1)
            bm.faces.new([top[a_], top[b_], top[c_], top[d_]])
            bm.faces.new([bot[d_], bot[c_], bot[b_], bot[a_]])
        for p, q in walls:  # the walls along the outline
            bm.faces.new([top[p], top[q], bot[q], bot[p]])
        bm.verts.ensure_lookup_table()
        bmesh.ops.remove_doubles(bm, verts=bm.verts, dist=k * 1e-4)  # (the walls' bottoms meet when both_sides is thin)
        bmesh.ops.recalc_face_normals(bm, faces=bm.faces)
        flat = [f for f in bm.faces if abs(f.normal.z) > 0.999 and all(abs(v.co.z - (lo or 0.0)) < 1e-9 for v in f.verts)]
        if flat and not bend:  # the flat base is many coplanar squares: one surface (fewer triangles, same shape)
            bmesh.ops.dissolve_faces(bm, faces=flat)
        self.design.setdefault("reliefs", []).append({"part": name, "path": path.replace("\\", "/"),
                                                      "studs_per_px": round(k, 6), "depth": depth,
                                                      "both_sides": bool(both_sides), "smooth": int(smooth)})
        return self._emit(name, bm, mat, group, pos, rot)

    @_low_guarded("a.displace", lambda name, *a, **k: [name])
    def displace(self, name, path, amount, width=None, height=None, pos=(0, 0, 0), rot=(0, 0, 0), detail_px=3.0,
                 level=2, smooth=1.0):
        """Press an ornament's SCULPTED DETAIL onto a part that already has its big form (a lofted head: its outline
        from the trace, its widths from the front view): the high-pass of a relief height field (`kit vision relief`
        — the eye socket, the lips, the fur ridges), projected through the part along the picture's view. The picture
        sits where `a.relief` would put it (pos / rot / width: the picture's right is +X, its up +Y, the view along
        its Z). Each vertex moves along its normal by detail x `amount` studs (the strongest detail = `amount`),
        faded where the surface turns away from the view; both sides of a part seen through its middle get the same
        detail (a head from its side profile). The part is subdivided `level` times first (each pass: 4x the faces,
        new vertices on the smooth surface) so the detail has vertices to move — call it BEFORE the part's cuts, so
        the cuts stay sharp. detail_px: the blur that separates detail from form (pixels of the picture).
            a.displace("WolfHead", "assets/models/wolf.relief.npz", s(2.5), width=s(104), pos=..., rot=(0, -90, 0))"""
        import numpy as np

        by_name = {o.name: o for o, _ in self.parts + self._floater_parts}
        if name not in by_name:
            raise KeyError(f'displace: no part named "{name}" — make the part first, then press the detail onto it')
        if not os.path.isfile(path):
            raise FileNotFoundError(f"displace: {path} not found — lune run kit vision relief <cut-out.png> -o {path}")
        z = np.load(path)
        h, m = z["height"].astype(np.float64), z["mask"].astype(bool)
        Hp, Wp = m.shape
        if not (width or height):
            raise ValueError("displace: give width= or height= (studs): the picture's size on the part")
        k = float(width) / Wp if width else float(height) / Hp
        # the detail: the relief minus its blur inside the ornament (a Gaussian; numpy only, Blender has no scipy)
        r = max(1, int(3 * detail_px))
        g = np.exp(-0.5 * (np.arange(-r, r + 1) / float(detail_px)) ** 2)
        g /= g.sum()

        def blur(a):
            a = np.apply_along_axis(lambda row: np.convolve(row, g, mode="same"), 1, a)
            return np.apply_along_axis(lambda col: np.convolve(col, g, mode="same"), 0, a)

        low = blur(np.where(m, h, 0.0)) / np.maximum(blur(m.astype(np.float64)), 1e-6)
        d = np.where(m, h - low, 0.0)
        top = float(np.percentile(np.abs(d[m]), 98)) if m.any() else 0.0
        d = np.clip(d / top, -1.0, 1.0) if top > 0 else d
        frame = (BL_FROM_RBX @ self._frames[-1] @ _local(pos, rot)).inverted()  # the world -> the picture's frame
        turn = frame.to_3x3()

        def sample(u, v):  # bilinear; 0 outside the picture
            if not (0.0 <= u <= Wp - 1 and 0.0 <= v <= Hp - 1):
                return 0.0
            j0, i0 = int(u), int(v)
            j1, i1 = min(j0 + 1, Wp - 1), min(i0 + 1, Hp - 1)
            fu, fv = u - j0, v - i0
            return float(d[i0, j0] * (1 - fu) * (1 - fv) + d[i0, j1] * fu * (1 - fv) + d[i1, j0] * (1 - fu) * fv
                         + d[i1, j1] * fu * fv)

        moved = 0
        part_mw = by_name[name].matrix_world.copy()
        for obj in [by_name[name]] + self._copies.get(name, []):
            M = obj.matrix_world.copy()
            Mi, Mn = M.inverted(), M.to_3x3()  # (a part's matrix is rigid: normals turn like directions)
            # a copy reads the picture where its PART has the point (its placement undone: a mirrored copy carries
            # the mirrored detail) - read where the copy stands, it sampled another part of the picture, or none
            # (card nrey)
            cp_ = self._copy_place.get(obj.name) if obj is not by_name[name] else None
            back = (BL_FROM_RBX @ cp_.inverted() @ BL_FROM_RBX.inverted() if cp_ is not None
                    else (M @ part_mw.inverted()).inverted())
            bm = bmesh.new()
            bm.from_mesh(obj.data)
            ngons = [f for f in bm.faces if len(f.verts) > 4]  # (a loft's end caps: a fan first, so they subdivide)
            if ngons:
                bmesh.ops.poke(bm, faces=ngons)
            for _ in range(int(level)):
                bmesh.ops.subdivide_edges(bm, edges=bm.edges[:], cuts=1, use_grid_fill=True, smooth=float(smooth))
            bm.normal_update()
            for v in bm.verts:
                w = M @ v.co
                p = frame @ (back @ w)
                dd = sample(p.x / k + (Wp - 1) / 2, -p.y / k + (Hp - 1) / 2)
                if dd:
                    n = (Mn @ v.normal).normalized()
                    n_part = (back.to_3x3() @ n).normalized()   # (how square to the picture: as the part has it)
                    v.co = Mi @ (w + n * (dd * float(amount) * abs((turn @ n_part).z)))
                    moved += 1
            bmesh.ops.dissolve_degenerate(bm, dist=k * 1e-3, edges=bm.edges[:])
            bm.normal_update()
            bm.to_mesh(obj.data)
            bm.free()
        self.design.setdefault("displaced", []).append({"part": name, "path": path.replace("\\", "/"),
                                                        "amount": amount, "level": int(level), "moved": moved})
        return by_name[name]

    def sculpt(self, name, mat, voxel_mm=None, mirror=None, pos=(0, 0, 0), rot=(0, 0, 0), group="main"):
        """A SCULPTED part (rbx_sculpt): clay added, carved, blended, stroked, creased, inflated and roughened in code,
        at its REAL size in MILLIMETRES (x right, y up, z back — Roblox's axes; the origin at `pos`), meshed into one
        closed surface — no booleans to fail, never a hole. Returns the canvas; s.done() builds the part:
            s = a.sculpt("Head", "skin", voxel_mm=0.5, mirror="x")
            s.ellipsoid((0, 100, 0), (70, 90, 80))                     # the skull
            s.ellipsoid((0, 50, 40), (45, 40, 45), blend=20)           # the jaw, filleted 20 mm into it
            s.stroke([(15, 125, 60), (40, 130, 45)], [10, 6], blend=6) # a brow ridge, tapering
            s.ball((30, 105, 62), 12, carve=True, blend=4)             # an eye socket
            s.crease([(10, 70, 82), (30, 62, 74)], 2.0)                # a wrinkle
            s.noise(0.8, 6.0, kind="ridged", where=rbx.sculpt_shapes.Ball((0, 160, 0), 60), falloff=20)
            s.add_part("Horn")                                         # an earlier CLOSED part becomes clay
            s.from_traces(side="x_side", front="x_front")             # (or START here: the photos' visual hull)
            s.done(adaptivity=0.2, tris=150_000)
        Shapes: ball, ellipsoid, capsule (tapered), box (round=), torus; add / carve / keep any rbx.sculpt_shapes node;
        stroke / crease along a path; inflate (a region swells); noise kinds fbm · ridged · cells · cracks.
        voxel_mm: the resolution (default: the longest side / 400, at least 0.2 mm) — a feature under 1.5 voxels is
        lost (the build's sculpt_detail warning names it). done(adaptivity=0..1: fewer faces where it is flat,
        tris=: a face budget, collapse-decimated, smooth=: Taubin passes — everywhere or in smooth_where=<a shape> over
        smooth_falloff mm: the smooth brush). The mesh is cached by its operations (build/sculpt)."""
        import rbx_sculpt  # noqa: PLC0415

        canvas = rbx_sculpt.Canvas(voxel=float(voxel_mm) if voxel_mm else 1.0, mirror=mirror)
        canvas.auto_voxel = voxel_mm is None
        frame = self._frames[-1] @ _local(pos, rot)

        def add_part(part, blend=0.0, thicken=0.0, edge="round"):
            """an earlier part (a generated mesh, a loft, a CAD solid) as clay — its mirrored twins too — turned into
            distances and removed from the build; remeshed as one surface with the rest. A CLOSED mesh comes back
            whole; an open one closed but not whole (the sculpt's facts say how much of its volume became clay).
            thicken: mm its surface moves out first — a generator's paper-thin wings, fins and cloth (0.9 mm: slivers
            to the gates) get a wall of 2 x thicken more (the whole part grows by it too: keep it under a voxel or two)"""
            import numpy as np  # noqa: PLC0415

            if getattr(self, "low_budget", None) and any(o.name.replace("~high", "") == part
                                                         for o, _g in getattr(self, "_high_parts", [])):
                raise ValueError(f"add_part: {part} is a high-and-low part (Asset(low=...)) — the sculpt would take "
                                 f"its low and leave its high (the bake source) behind: give the sculpt a part made "
                                 f"outside a.cad, or build this asset without low=")
            hit = [o for o, _g in self.parts if o.name == part]
            if not hit:
                raise ValueError(f'add_part: no part "{part}" (build it before the sculpt that takes it)')
            objs = hit[:1] + self._copies.pop(part, [])
            mm = float(self.mm_per_stud or 280.0)   # (Roblox's 1 stud = 0.28 m without real_scale)
            meshes = []
            for o in objs:
                to_canvas = frame.inverted() @ BL_FROM_RBX.inverted() @ o.matrix_world
                verts = [tuple(c * mm for c in (to_canvas @ v.co)) for v in o.data.vertices]
                faces = [list(p.vertices) for p in o.data.polygons]
                tris = [f for f in faces if len(f) in (3, 4)] + [[f[0], f[i], f[i + 1]] for f in faces if len(f) > 4
                                                                for i in range(1, len(f) - 1)]
                meshes.append((verts, tris))
            if canvas.auto_voxel:   # (the resolution fixed NOW, from everything so far: the part is sampled at it)
                pts = np.concatenate([np.asarray(v, dtype=np.float64) for v, _t in meshes])
                lo, hi = pts.min(axis=0), pts.max(axis=0)
                if canvas.root is not None:
                    lo_, hi_ = canvas.root.bounds()
                    lo, hi = np.minimum(lo, lo_), np.maximum(hi, hi_)
                canvas.voxel = max(0.2, float(max(hi - lo)) / 400.0)
                canvas.auto_voxel = False
            band = max(6.0, 4.0 + 1.5 * float(blend) / canvas.voxel)   # (true distances as far out as its blend)
            for (verts, tris), o in zip(meshes, objs):
                grid = rbx_sculpt.from_mesh(verts, tris, canvas.voxel, band=band + float(thicken) / canvas.voxel)
                canvas.add(rbx_sculpt.Offset(grid, float(thicken)) if thicken else grid, blend, f"part {o.name}", edge)
                if not 0.75 <= grid.clay_ratio <= 1.25:
                    canvas.warnings.append(f"part {o.name} became {grid.clay_ratio:.0%} of its own volume in clay — "
                                           "an open or self-crossing mesh: close it first (kit make's clean)")
            for o in objs:
                self.parts = [(o_, g_) for o_, g_ in self.parts if o_ is not o]
                bpy.data.objects.remove(o, do_unlink=True)
            return canvas

        def from_traces(side=None, front=None, length_mm=None, blend=0.0, mode="add", min_mm=0.0):
            """the REFERENCE'S traced views (kit trace: assets/models/<name>.trace.json) as the clay's start
            (mode="add": the photos' visual hull) or its trim (mode="keep"): side outline u back -> front over
            length_mm (default: the Asset's size z at real scale), its height from the trace's own ratio; the front
            outline's width from its proportions (the model's right on the picture's left). The canvas origin: the
            side's middle, the lowest point at y 0. min_mm: the outlines' features thinner than this dropped first
            (Canvas.views: a thin island in a keep trim's outline leaves a fin)"""
            import rbx_trace  # noqa: PLC0415

            mm = float(self.mm_per_stud or 280.0)
            size = self.design.get("size") or ()
            length = float(length_mm or (size[2] * mm if len(size) > 2 and size[2] else 0.0))
            st = rbx_trace.load(side) if side else None
            ft = rbx_trace.load(front) if front else None
            if st is not None and not length:
                raise ValueError("from_traces: the side's real length — length_mm=, or Asset(size=) + real_scale()")
            side_rings, front_rings = rbx_sculpt.trace_rings(
                (st.outline, st.holes, st.height) if st else None, (ft.outline, ft.holes, ft.height) if ft else None,
                length=length, width=(size[0] * mm if len(size) > 0 and size[0] else None))
            return canvas.views(side=side_rings, front=front_rings, blend=blend, mode=mode, min_mm=min_mm)

        canvas.add_part = add_part
        canvas.from_traces = from_traces
        canvas.warnings = []
        made_in = self._frames[-1].copy()

        def done(c, **kw):
            if self._frames[-1] != made_in:   # (add_part measured parts in the frame the sculpt was made in)
                raise ValueError(f'sculpt "{name}": done() inside another a.mirror / frame block than a.sculpt(...) — '
                                 "call both in the same block")
            return self._sculpt_done(name, mat, c, pos, rot, group, **kw)

        canvas.on_done = done
        return canvas

    def _sculpt_done(self, name, mat, canvas, pos, rot, group, adaptivity=0.0, tris=None, smooth=0, smooth_where=None,
                     smooth_falloff=0.0, sharp=False):
        """mesh a sculpt (cached by its operations), decimate it to its budget, and emit it as a part"""
        import hashlib  # noqa: PLC0415

        import numpy as np  # noqa: PLC0415
        import rbx_sculpt  # noqa: PLC0415

        t0 = time.time()
        if getattr(canvas, "auto_voxel", False):
            lo, hi = canvas.root.bounds()
            canvas.voxel = max(0.2, float(max(np.asarray(hi) - np.asarray(lo))) / 400.0)
        with open(rbx_sculpt.__file__, "rb") as fh:
            code = hashlib.sha1(fh.read()).hexdigest()[:12]
        key = hashlib.sha1(repr((canvas.key(), float(adaptivity), code, int(smooth),
                                 smooth_where.key() if smooth_where is not None else None,
                                 float(smooth_falloff)) + ((True,) if sharp else ())).encode("utf-8")).hexdigest()[:16]
        cache = os.path.join(BUILD, "sculpt", f"{name}-{key}.npz")
        cached = os.path.isfile(cache)
        if cached:
            with np.load(cache) as d:
                verts, faces = d["verts"], [list(map(int, f[f >= 0])) for f in d["faces"]]
                canvas.stats["specks"] = int(d["specks"]) if "specks" in d.files else 0
        else:
            verts, faces = canvas.mesh(adaptivity=float(adaptivity), smooth=int(smooth), smooth_where=smooth_where,
                                       smooth_falloff=float(smooth_falloff), sharp=bool(sharp))
            os.makedirs(os.path.dirname(cache), exist_ok=True)
            pad = np.full((len(faces), 4), -1, dtype=np.int64)
            for i, f in enumerate(faces):
                pad[i, :len(f)] = f
            np.savez_compressed(cache, verts=np.asarray(verts), faces=pad, specks=int(canvas.stats.get("specks", 0)))
        mm = float(self.mm_per_stud or 280.0)   # (Roblox's 1 stud = 0.28 m without real_scale)
        mesh = bpy.data.meshes.new(f"{name}_sculpt")
        mesh.from_pydata([tuple(float(c) / mm for c in v) for v in verts], [], faces)
        mesh.validate()
        tmp = bpy.data.objects.new(f"{name}_sculpt", mesh)
        self.collection.objects.link(tmp)
        n_tris = sum(len(p_.vertices) - 2 for p_ in mesh.polygons)   # (a quad is two triangles, a triangle one)
        if tris and n_tris > tris:
            dec = tmp.modifiers.new("Budget", "DECIMATE")
            dec.decimate_type, dec.ratio = "COLLAPSE", max(0.01, float(tris) / n_tris)
        bm = bmesh.new()
        bm.from_object(tmp, bpy.context.evaluated_depsgraph_get())
        bpy.data.objects.remove(tmp, do_unlink=True)
        bpy.data.meshes.remove(mesh)
        # (an adaptive mesher's merged quads and a collapse decimation leave a few zero-area slivers: 3 on a 33k-face
        #  head — collapsed the way a clamped bevel's are, the result kept only when it has fewer faults)
        bmesh.ops.triangulate(bm, faces=[f for f in bm.faces if len(f.verts) > 4])
        bm = _close_tears(_drop_micro_faces(bm), self._scaled(0.05, 0.01, 0.25, 0.2))
        bmesh.ops.recalc_face_normals(bm, faces=bm.faces)
        lost = canvas.lost()
        self.design.setdefault("sculpt", []).append({
            "part": name, "voxel_mm": round(canvas.voxel, 4), "operations": len(canvas.log),
            "faces": len(bm.faces), "seconds": round(time.time() - t0, 2), "cached": cached,
            **({"specks_dropped": canvas.stats["specks"]} if canvas.stats.get("specks") else {}),
            **({"warnings": list(canvas.warnings)} if getattr(canvas, "warnings", None) else {}),
            "lost": [f"{what} ({feature:.2f} mm)" for _op, what, feature in lost]})
        obj = self._emit(name, bm, mat, group, pos, rot)
        for o in (obj, *self._copies.get(name, [])):
            o["kit_sculpt"] = 1   # (the quality score's organic share: how much of what is seen was sculpted)
            self._chart_names.add(o.name)   # (its faces get UV charts by their form: _unwrap_charts)
        return obj

    @_low_guarded("a.cut", lambda target, cutter, *a, **k: [target, cutter])
    def cut(self, target, cutter, through=False, clean: bool = False, **clean_kwargs):
        """Carve `cutter` (a primitive you just made) out of part `target` (a name, or a list of names), then
        delete the cutter. The walls of the cut take the CUTTER's material — cut with a dark material for
        recesses, vents, panel lines, barrels, windows. Mirrored parts/cutters are cut on both sides.
            a.cut("Body", a.box("Vent", (0.1, 0.6, 1.2), (0.8, 1, 0), "dark"))
        A cut that splits a part in two is named in the critique (a groove deeper than the board, a slot across a bar);
        through=True says the split is the design (a split clamp ring, a hinge knuckle) and silences it.
        clean=True (opt-in): runs `topo_boolean.clean_boolean_junction` on each modified target to eliminate n-gons,
        dissolve slivers, and add support loops / chamfers (forward extra kwargs via `**clean_kwargs`)."""
        names = [target] if isinstance(target, str) else list(target)
        cutter_name = cutter.name  # the cutter object is deleted below
        by_name = {o.name: o for o, _ in self.parts + self._floater_parts}
        cutters = [cutter] + self._copies.pop(cutter.name, [])
        self._floater_parts = [(o, g) for o, g in self._floater_parts if o not in cutters]
        targets = []
        for n in names:
            if n not in by_name:
                raise KeyError(f'cut: no part named "{n}" (cut targets are part names, made before the cutter)')
            targets += [by_name[n]] + self._copies.get(n, [])
        self.parts = [(o, g) for o, g in self.parts if o not in cutters]
        hit = False
        modified_targets = []
        wood_hit = None  # the first wood part this cut changed (one cut = one entry, however many mirrored copies)
        carved = 0  # what this cut carved into wood: its own regions (their walls are marked: face layer kit_wood_cut)
        thin, mid, long_ = sorted(cutter.dimensions)  # the cutter's own box (object space), read before it is deleted
        # (the methods lock: cutters typed one by one are typed alike too - six holes typed as six cylinders; a
        #  cutter made in a.repeat / a.mirror is ONE typed, its copies never count - card 988z)
        self._cut_shapes.append((cutter_name, self._shape_of(cutter)))
        # a TAG material for every slot of the cutter, for the length of this cut: the boolean transfers them onto the
        # walls the cutter leaves, so this cut's faces are found exactly — whatever materials it declares (the part's
        # own, or two: a comb fused of a spine and teeth) and however its grooves meet earlier ones — then each
        # declared material takes its tag's place
        declared = list(cutter.data.materials) or [None]
        tags = [bpy.data.materials.new(f"_cut_tag_{cutter_name}_{i}") for i in range(len(declared))]
        for c in cutters:
            for i, tg in enumerate(tags):
                if i < len(c.data.materials):
                    c.data.materials[i] = tg
                else:
                    c.data.materials.append(tg)
        wood = {v["mat"].name for k, v in self.mats.items()  # wood by pattern, or by what it is called
                if v.get("pattern") == "wood" or rbx_score.is_wood_name(k)}
        for t in targets:
            touching = [c for c in cutters if _bbox_overlap(t, c)]
            if not touching:
                continue
            before = bmesh.new()
            before.from_mesh(t.data)
            base_open = _mesh_faults(before)[0]
            before.free()
            # MANIFOLD first (fast, watertight — needs a closed target). Then the EXACT solver, which tears (open edges)
            # where a cutter face is coplanar with / grazes a part face: nudge the cutter a hair (0.002% .. 0.01% of the
            # model) and redo; keep the cleanest result. A result that cut nothing ranks last.
            step = self._scaled(0.00004, 1e-6, 2e-4, 1e-5)
            n0 = (len(t.data.vertices), len(t.data.polygons))
            nudges = ((0, 0, 0), (1, 0.7, 0.4), (-0.6, 1, -0.8), (0.5, -0.9, 1), (-1, -0.4, -0.6))
            attempts = ([("MANIFOLD", (0, 0, 0))] if base_open == 0 and _MANIFOLD else []) + [("EXACT", nd) for nd in nudges]
            best = None
            for k, (solver, nudge) in enumerate(attempts):
                offset = Vector(nudge) * step * (1 + k)
                for c in touching:
                    c.location += offset
                bm, mats = self._boolean(t, touching, solver)
                for c in touching:
                    c.location -= offset
                changed = (len(bm.verts), len(bm.faces)) != n0
                score = (0 if changed else 1, _mesh_faults(bm))
                if best is None or score < best[0]:
                    if best is not None:
                        best[1].free()
                    best = (score, bm, mats, solver)
                else:
                    bm.free()
                if best[0][0] == 0 and best[0][1][0] <= base_open:
                    break
                if solver == "EXACT" and not changed and score[1][0] <= base_open:
                    break  # the cutter's box touches this part, the cutter does not: no 4 more nudged retries
            bm, mats = best[1], best[2]
            self._bool_stats[best[3]] += 1
            tagged = {i: tags.index(m_) for i, m_ in enumerate(mats) if m_ in tags}  # slot -> which tag
            wood_slots = {i for i, m_ in enumerate(mats) if i not in tagged and m_ is not None and m_.name in wood}
            carved_layer = bm.faces.layers.int.get("kit_wood_cut") or bm.faces.layers.int.new("kit_wood_cut")
            cut_regions, _cut_area, wood_regions, _wood_area, wood_faces = _tagged_regions(bm, tagged, wood_slots,
                                                                                           carved_layer)
            internal = self._is_internal(t)  # (an internal part is never seen: its carving is nobody's business)
            if not internal:
                for f in wood_faces:  # the walls carved into wood stay marked: the wood's own (carved) surface
                    f[carved_layer] = 1
            if tagged:  # every tag gives way to the material it stood for; a material already a slot takes its faces
                new_mats, remap = [], {}
                for i, m_ in enumerate(mats):
                    m_ = declared[tagged[i]] if i in tagged else m_
                    j = next((n for n, x in enumerate(new_mats) if x == m_), None)
                    if j is None:
                        new_mats.append(m_)
                        j = len(new_mats) - 1
                    remap[i] = j
                if any(i != j for i, j in remap.items()):
                    for f in bm.faces:
                        f.material_index = remap.get(f.material_index, f.material_index)
                mats = new_mats
            # bevel what the boolean made: a cut left razor edges (aliased, CG-looking) on every window, slot
            # and recess. Already-bevelled edges sit below 60 degrees and are left alone; parts built sharp
            # on purpose (bevel=0) stay sharp. Width: the part's own bevel, never more than the cut can hold.
            part_bevel = float(t.get("kit_bevel", 0.0))
            if part_bevel > 0 and len(bm.faces) != len(t.data.polygons):
                feature = min(min(c.dimensions) for c in touching)
                width = min(part_bevel * 0.6, feature * 0.18)
                # deferred: bevelling now would leave micro-faces that the NEXT cut slices into slivers / tears
                prev = float(t.get("kit_cut_bevel", 0.0))
                t["kit_cut_bevel"] = min(prev, width) if prev > 0 else width
            # edges with no face left (a boolean through thin lettering can leave one) are never part of a solid:
            # dropped here, with any vertex they leave alone (else the group fails wire_edges / loose_verts)
            wires = [e for e in bm.edges if not e.link_faces]
            if wires:
                bmesh.ops.delete(bm, geom=wires, context="EDGES")
                loose = [v for v in bm.verts if not v.link_edges]
                if loose:
                    bmesh.ops.delete(bm, geom=loose, context="VERTS")
            old = t.data
            baked = bpy.data.meshes.new(old.name)
            bm.to_mesh(baked)
            bm.free()
            for m_ in mats:
                baked.materials.append(m_)
            # boxes overlapping is not enough: the cut counts only if the geometry actually changed
            if (len(baked.vertices), len(baked.polygons)) != (len(old.vertices), len(old.polygons)):
                hit = True
                modified_targets.append(t)
                # PLAUSIBILITY: a cut that splits a part in two cut THROUGH it (a groove deeper than the board, a slot
                # across a bar) — and a thin groove carved into a wood part is hard-surface thinking on a plank
                pieces = 0 if through else _islands(baked)
                if pieces and pieces > _islands(old):
                    self.design.setdefault("split_cuts", []).append(
                        f"{cutter_name} cuts {t.name.split('~')[0]} into {pieces} pieces")
                # carved into WOOD: the cut's regions that border wood faces (a fused steel-and-wood part is judged
                # where its wood is) — or, when no tagged face survived to count, one region in a part with wood
                no_tags = not cut_regions and any(m_ is not None and m_.name in wood for m_ in old.materials)
                if (wood_regions or no_tags) and not internal:
                    wood_hit = wood_hit or t.name.split("~")[0]
                    carved += max(1, wood_regions)
            t.data = baked
            bpy.data.meshes.remove(old)
        for c in cutters:
            me = c.data
            bpy.data.objects.remove(c)
            if me is not None and me.users == 0:  # (an orphan cutter mesh would keep the tags alive)
                bpy.data.meshes.remove(me)
        for tg in tags:
            if not tg.users:
                bpy.data.materials.remove(tg)
        if not hit:
            raise ValueError(
                f'cut: "{cutter_name}" changed nothing on {names} — move it so it clearly overlaps the part'
            )
        if clean:
            import topo_boolean  # noqa: PLC0415

            unit_scale_val = clean_kwargs.pop(
                "unit_scale",
                getattr(self, "v4_unit_scale", None) or "studs",
            )
            for t in modified_targets:
                res_clean = topo_boolean.clean_boolean_junction(
                    t,
                    unit_scale=unit_scale_val,
                    **clean_kwargs,
                )
                t["kit_cut_bevel"] = 0.0
                self.design.setdefault("boolean_clean", []).append({
                    "part": t.name.split("~")[0],
                    "cutter": cutter_name,
                    "result": res_clean,
                })
        if through:  # a declared split: never judged — and listed in the verdict, so a reader sees what was declared
            self.design.setdefault("through_cuts", []).append(cutter_name)
        # a BLIND cut smaller than a finger: its two smaller sides under 2.5% of the model (the longest may be twice
        # that: a cutter usually pokes out of the surface), shallower than half the part it is cut into — detail the
        # normal map carries as well. Named (rbx_critic tiny_cuts), never charged
        size = self.design.get("size")
        model = max(size) if size else max(max(t.dimensions) for t in targets)
        part_thin = min(min(t.dimensions) for t in targets)
        if mid < 0.025 * model and long_ < 0.05 * model and thin < 0.5 * part_thin:
            self.design.setdefault("tiny_cuts", []).append(f"{cutter_name} ({long_:.3f} studs) in {names[0]}")
        if wood_hit:
            # PLAUSIBILITY of wood: every region carved into it is counted (rbx_quality charges many: real wooden things
            # are built from parts, not carved) — and a GROOVE (4x longer than wide: panel lines) or a RECESS (a broad
            # shallow slab: inset panels) is named as carving; a chunky cut (a keyhole, a peg hole) is joinery
            self.design.setdefault("wood_cuts", []).append(f"{cutter_name} into {wood_hit} ({carved} region(s))")
            self.design["wood_cut_regions"] = self.design.get("wood_cut_regions", 0) + carved
            if long_ >= 4 * mid or (thin <= 0.35 * mid and mid >= 0.15):
                self.design.setdefault("wood_grooves", []).append(f"{cutter_name} carved into {wood_hit}")
                self.design["wood_groove_regions"] = self.design.get("wood_groove_regions", 0) + carved
        return targets[0]

    def _boolean(self, t, cutters, solver="MANIFOLD"):
        """t minus cutters (cutter materials transferred) -> a cleaned bmesh; t is left unchanged. MANIFOLD (Blender
        4.5+, the Manifold library): ~7x faster than EXACT and watertight; it needs closed inputs (cut() falls back)."""
        for c in cutters:
            mod = t.modifiers.new("cut", "BOOLEAN")
            mod.operation = "DIFFERENCE"
            mod.object = c
            mod.solver = solver
            if hasattr(mod, "material_mode"):
                mod.material_mode = "TRANSFER"
        dg = bpy.context.evaluated_depsgraph_get()
        dg.update()
        baked = bpy.data.meshes.new_from_object(t.evaluated_get(dg))  # carries the transferred cutter materials
        mats = list(baked.materials)
        bm = bmesh.new()
        bm.from_mesh(baked)
        bpy.data.meshes.remove(baked)
        t.modifiers.clear()
        # slivers: a cut grazing an earlier cut's bevel leaves near-zero faces; collapse them at a tolerance
        # that follows the model's size (0.01% of it: ~0.03 mm on a pistol, 0.5 mm on a 5-stud rifle)
        tol = self._scaled(0.0001, 1e-5, 1e-3, 1e-5)
        bmesh.ops.remove_doubles(bm, verts=bm.verts, dist=tol)
        bmesh.ops.dissolve_degenerate(bm, dist=tol, edges=bm.edges)
        return bm, mats

    @_low_guarded("a.fuse", lambda target, *others, **k: [target, *others])
    def fuse(self, target, *others, radius=None):
        """Merge parts into ONE solid with filleted seams — a moulded / cast / welded look instead of pieces
        poking into each other (the "kitbash" tell). The grip into the frame, a trigger guard into the receiver,
        a boss onto a housing. `others` are part names made earlier; they are absorbed into `target` (which keeps
        its name, material and group); the concave seam where they meet gets a fillet of `radius` (default: the
        target's bevel). Mirrored copies fuse with their mirrored partners.
            a.fuse("Frame", "Grip", "TriggerGuard")"""
        by_name = {o.name: o for o, _ in self.parts}
        if target not in by_name:
            raise KeyError(f'fuse: no part named "{target}"')
        for n in others:
            if n not in by_name:
                raise KeyError(f'fuse: no part named "{n}" (fuse parts made before the fuse)')
        t = by_name[target]
        # each copy of an absorbed part goes into the copy of the target that stands the SAME way (the same mirror or
        # repeat placement: copy = placement @ part); a target without copies takes them all (one body, a pair of
        # wheels). They all went into the one target before, the target's own copies left as they were (card nrey)
        t_copies = list(self._copies.get(target, []))

        def placed(c, part_obj):   # (where a point of the part is on copy c: _copy_place, else from the transforms)
            return self._copy_place.get(c.name) or (c.matrix_world @ part_obj.matrix_world.inverted())

        place = {id(c): placed(c, t) for c in t_copies}
        into = {id(t): (t, [])}
        for c in t_copies:
            into[id(c)] = (c, [])
        for n in others:
            o_n = by_name[n]
            self._fused_shapes.append((n, self._shape_of(o_n)))   # (what it was: the methods lock)
            into[id(t)][1].append(o_n)
            for c in self._copies.pop(n, []):
                where = placed(c, o_n)
                twin = next((tc for tc in t_copies if _same_matrix(place[id(tc)], where)), None)
                into[id(twin if twin is not None else t)][1].append(c)
        for tt, absorb in into.values():
            if absorb:
                self._fuse_into(tt, absorb, target, others, radius)
        return t

    def _fuse_into(self, t, absorb, target, others, radius):
        """a.fuse's union of `absorb` into ONE object `t` (the target or one of its copies), its seams filleted"""
        before = sum(1 for _ in t.data.polygons)
        # tag each face with its source part: the fillet goes ONLY on the new seams (edges between sources), not on
        # every concave edge of the part (fillets inside an earlier thin slot would overlap and tear the mesh)
        for k, o in enumerate([t] + absorb):
            attr = o.data.attributes.get("kit_src") or o.data.attributes.new("kit_src", "INT", "FACE")
            attr.data.foreach_set("value", [k] * len(o.data.polygons))
        tol = self._scaled(0.0001, 1e-5, 1e-3, 1e-5)  # slivers where the union grazes earlier bevels
        # coplanar contact (a lip resting flush on a box, a knuckle as wide as its leg) makes the EXACT union leave
        # fins (edges with 3-4 faces). Retry with the absorbed parts inflated by a hair; keep the cleanest result.
        best = None
        closed = all(_mesh_faults_of(o)[0] == 0 for o in [t] + absorb)
        n0 = (len(t.data.vertices), len(t.data.polygons))
        tries = ([("MANIFOLD", 0.0)] if closed and _MANIFOLD else []) + [("EXACT", g) for g in (0.0, 0.0006, -0.0006, 0.0015)]
        for k, (solver, grow) in enumerate(tries):  # Manifold first (fast, watertight); Exact + inflate as the fallback
            scaled = []
            for o in absorb:
                if grow:  # about the part's own centre, so nothing shifts
                    c = sum((o.matrix_world @ Vector(v) for v in o.bound_box), Vector()) / 8
                    scaled.append((o, o.matrix_world.copy()))
                    o.matrix_world = Matrix.Translation(c) @ Matrix.Scale(1 + grow, 4) @ Matrix.Translation(-c) @ o.matrix_world
            for o in absorb:
                mod = t.modifiers.new("fuse", "BOOLEAN")
                mod.operation = "UNION"
                mod.object = o
                mod.solver = solver  # NOT use_self: each part is a closed solid; self-intersection mode tore 72 edges
                if hasattr(mod, "material_mode"):
                    mod.material_mode = "TRANSFER"
            dg = bpy.context.evaluated_depsgraph_get()
            dg.update()
            baked = bpy.data.meshes.new_from_object(t.evaluated_get(dg))
            t.modifiers.clear()
            for o, m in scaled:
                o.matrix_world = m
            bm = bmesh.new()
            bm.from_mesh(baked)
            bmesh.ops.remove_doubles(bm, verts=bm.verts, dist=tol)
            bmesh.ops.dissolve_degenerate(bm, dist=tol, edges=bm.edges)
            # a union that came back as the target alone (a solver that silently gave up) ranks last
            changed = (len(bm.verts), len(bm.faces)) != n0
            score = (0 if changed else 1, _mesh_faults(bm))
            if best is None or score < best[0]:
                if best is not None:
                    best[1].free()
                    bpy.data.meshes.remove(best[2])
                best = (score, bm, baked, solver)
            else:
                bm.free()
                bpy.data.meshes.remove(baked)
            if best[0][0] == 0 and best[0][1][0] == 0:
                break
        self._bool_stats[best[3]] += 1
        bm, baked = best[1], best[2]
        width = radius if radius is not None else max(float(t.get("kit_bevel", 0.0)), self._scaled(0.004, 0.003, 0.03, 0.01))
        # the seams: concave sharp edges BETWEEN faces of different source parts (the new intersection curve)
        src = bm.faces.layers.int.get("kit_src")
        bm.edges.index_update()
        seams = []
        for e in bm.edges:
            if not e.is_manifold or e.calc_face_angle(0) <= math.radians(25):
                continue
            f0, f1 = e.link_faces
            if src is not None and f0[src] == f1[src]:
                continue
            mid = (e.verts[0].co + e.verts[1].co) / 2
            if (f1.calc_center_median() - mid).dot(f0.normal) > 1e-6:  # f1 rises above f0's plane: concave
                seams.append(e)
        if seams and width > 0:
            seam_ids = {e.index for e in seams}
            bm = _bevel_checked(bm, width, 0.0, segments=2, pick=lambda e: e.index in seam_ids)
        bmesh.ops.dissolve_degenerate(bm, dist=tol, edges=bm.edges)
        bmesh.ops.recalc_face_normals(bm, faces=bm.faces)
        bm.to_mesh(baked)
        bm.free()
        old = t.data
        t.data = baked
        bpy.data.meshes.remove(old)
        # nothing merged = the target came back as it was. Vertices AND faces: Manifold merges coplanar faces, so a real
        # union can land on the target's face count by coincidence (a hex screw head: 82 faces before and after)
        if (len(baked.vertices), len(baked.polygons)) == n0:
            raise ValueError(f"fuse: {list(others)} do not touch {target} — move them so they overlap it")
        self.parts = [(o, g) for o, g in self.parts if o not in absorb]
        for o in absorb:
            bpy.data.objects.remove(o)
        return t

    def _mend(self, obj):
        """after a cut (kit optimize): the collapse tears a mesh where it folds a thin wall (measured: 12 open and 6
        three-face edges in the Gjallarhorn's launch tube and crown at 13% of its triangles) — close the small tears,
        drop the micro faces, shade it like a join -> its triangles"""
        bm = bmesh.new()
        bm.from_mesh(obj.data)
        bmesh.ops.remove_doubles(bm, verts=bm.verts, dist=1e-6)
        bm = _drop_micro_faces(_close_tears(bm, self._scaled(0.05, 0.01, 0.25, 0.2)))
        bm.to_mesh(obj.data)
        bm.free()
        bpy.ops.object.select_all(action="DESELECT")
        obj.select_set(True)
        bpy.context.view_layer.objects.active = obj
        bpy.ops.object.shade_smooth_by_angle(angle=math.radians(35))
        try:
            mod = obj.modifiers.new("WeightedNormal", "WEIGHTED_NORMAL")
            mod.keep_sharp = True
            mod.weight = 50
            bpy.ops.object.modifier_apply(modifier=mod.name)
        except Exception as e:  # noqa: BLE001
            # (not a nicety: without them the game shades the long CAD triangles as wedges - the build stops, said)
            raise RuntimeError(f"weighted normals on {obj.name} could not be applied ({e}): the shading "
                               "would show the triangles as wedges") from e
        return sum(len(p.vertices) - 2 for p in obj.data.polygons)

    @staticmethod
    def _gen_uv_whole(obj):
        """every face (99%+) carries a generator's own UVs, inside the unit square — the group is generated meshes
        alone (a kit part joined to one has no gen_uv: zeros, degenerate)"""
        import numpy as np  # noqa: PLC0415

        me = obj.data
        gen = me.uv_layers.get("gen_uv")
        if gen is None or not len(me.polygons):
            return False
        co = np.empty(len(me.loops) * 2, np.float32)
        gen.data.foreach_get("uv", co)
        co = co.reshape(-1, 2)
        if co.min() < -0.01 or co.max() > 1.01:
            return False
        starts = np.empty(len(me.polygons), np.int64)
        me.polygons.foreach_get("loop_start", starts)
        a, b, c = co[starts], co[starts + 1], co[starts + 2]
        area = np.abs((b[:, 0] - a[:, 0]) * (c[:, 1] - a[:, 1]) - (b[:, 1] - a[:, 1]) * (c[:, 0] - a[:, 0]))
        # weighted by SURFACE area, not face count: a kit part joined to a dense generated mesh is few faces but can
        # be most of the surface (a code blade under a 221k-face generated hilt: 0.5% of the faces, 65% of the area,
        # all of it on one UV point -> black, unbaked)
        surf = np.empty(len(me.polygons), np.float32)
        me.polygons.foreach_get("area", surf)
        return float(surf[area > 1e-12].sum() / max(float(surf.sum()), 1e-12)) >= 0.99

    def _unwrap(self, obj, group=None, auto_seams: bool = False, **autoseam_kwargs):
        self._select_only(obj)
        uvs = obj.data.uv_layers
        if auto_seams:
            import uv_autoseam  # noqa: PLC0415

            if bpy.context.object is not None and bpy.context.object.mode != "OBJECT":
                bpy.ops.object.mode_set(mode="OBJECT")
            if not uvs:
                uvs.new(name="UVMap")
            uvs.active = uvs.get("UVMap") or uvs[0]
            uvs.active.active_render = True
            autoseam_kwargs.setdefault("unwrap", True)
            res = uv_autoseam.auto_place_seams(obj, **autoseam_kwargs)
            self._auto_seams_reports = getattr(self, "_auto_seams_reports", {})
            self._auto_seams_reports[group or obj.name] = res
            tex = self.group_tex.get(group, self.tex) or self.tex
            self._select_only(obj)
            bpy.ops.object.mode_set(mode="EDIT")
            bpy.ops.mesh.select_all(action="SELECT")
            bpy.ops.uv.select_all(action="SELECT")
            try:
                bpy.ops.uv.pack_islands(rotate=True, scale=True, margin_method="FRACTION",
                                        margin=UV_PAD_PX / float(tex), shape_method="AABB")
            except TypeError:
                bpy.ops.uv.pack_islands(rotate=True, margin=UV_PAD_PX / float(tex))
            bpy.ops.object.mode_set(mode="OBJECT")
            self._pack_by_shape(obj, group, gain=UV_PACK_OVER_BOXES)
            return res
        if "gen_uv" in uvs:  # an imported mesh's own UVs stay as they are: the atlas is "UVMap"
            atlas = uvs.get("UVMap") or uvs.new(name="UVMap")
            uvs.active = atlas
            atlas.active_render = True
            if self._gen_uv_whole(obj) and not self.optimize_of:
                # (a GAME version unwraps afresh: the cut merged faces across the generator's UV seams — up to 42% of
                # the atlas overlapped, experiments/exp3 — and its maps are a transfer, rbx_transfer)
                # the group IS a generated mesh: its own UVs are a proper atlas (one texture, packed by the generator).
                # A smart projection of a 300k-face generated surface made thousands of islands the margins swallowed:
                # 4% of the map carried colour, the model rendered near-black (kit make's chair)
                import numpy as np  # noqa: PLC0415

                co = np.empty(len(obj.data.loops) * 2, np.float32)
                uvs["gen_uv"].data.foreach_get("uv", co)
                co = _collapse_uv_giants(obj.data, co.reshape(-1, 2), self._uv_giants.setdefault(obj.name, {}))
                atlas.data.foreach_set("uv", co.ravel())
                if self._seam_specs and self._seams_chosen(obj):
                    # PLACED SEAMS on a generated mesh (the 3D methods audit's last PARTLY of seam placement): its
                    # placed parts are laid along their cuts in the ATLAS; the rest keeps the generator's layout. Its
                    # paint is not lost: every map is baked from the generator's textures through gen_uv onto this
                    # atlas, whatever its layout (it silently kept the generator's and failed seam_placed before)
                    if bpy.context.object is not None and bpy.context.object.mode != "OBJECT":
                        bpy.ops.object.mode_set(mode="OBJECT")
                    uvs.active = atlas
                    self._seams_lay(obj)
                    import rbx_uvparts  # noqa: PLC0415

                    rbx_uvparts.match_density(obj.data, self._seamed_faces)
                    tex_ = self.group_tex.get(group, self.tex) or self.tex
                    self._select_only(obj)
                    bpy.ops.object.mode_set(mode="EDIT")
                    bpy.ops.mesh.select_all(action="SELECT")
                    bpy.ops.uv.select_all(action="SELECT")
                    bpy.ops.uv.pack_islands(rotate=True, scale=True, margin_method="FRACTION",
                                            margin=UV_PAD_PX / float(tex_), shape_method="AABB")
                    bpy.ops.object.mode_set(mode="OBJECT")
                    self._pack_by_shape(obj, group, gain=UV_PACK_OVER_BOXES)
                return
        sculpt = self._sculpt_faces(obj)
        placed_ = bool(self._seam_specs) and bool(self._seams_chosen(obj)) and not self.optimize_of
        if placed_ and "gen_uv" in uvs and (sculpt is not None or self.low_budget):
            # (a generated mesh joined to a sculpt's charts or on the high-and-low route: those keep layouts its
            #  re-laid paint has not been proven on; on the automatic route below every face is laid afresh and its
            #  paint baked across through gen_uv, as a whole generated group's is above)
            self._seams_refused(obj, "by its generator's own atlas")
        if sculpt is not None and placed_:   # (a.seams on a sculpt: its faces leave the charts, laid along their cuts)
            sculpt = sculpt.copy()
            for c_ in self._seams_chosen(obj).values():
                sculpt[c_["faces"]] = False
            if not sculpt.any():   # (every sculpted face placed: no charts left - laid by the next route down:
                sculpt = None      #  the high-and-low route's, or the automatic unwrap's)
        if sculpt is not None:
            self._unwrap_charts(obj, sculpt)
            if placed_:
                if bpy.context.object is not None and bpy.context.object.mode != "OBJECT":
                    bpy.ops.object.mode_set(mode="OBJECT")
                self._seams_lay(obj)
                import rbx_uvparts  # noqa: PLC0415

                rbx_uvparts.match_density(obj.data, self._seamed_faces)
                # (laid in 0..1 over the charts: packed APART first, by boxes, then by shape - as the automatic
                # route packs after its own placed seams; review 2026-11-17: they lay on the charts)
                tex_ = self.group_tex.get(group, self.tex) or self.tex
                self._select_only(obj)
                bpy.ops.object.mode_set(mode="EDIT")
                bpy.ops.mesh.select_all(action="SELECT")
                bpy.ops.uv.select_all(action="SELECT")
                bpy.ops.uv.pack_islands(rotate=True, scale=True, margin_method="FRACTION",
                                        margin=UV_PAD_PX / float(tex_), shape_method="AABB")
                bpy.ops.object.mode_set(mode="OBJECT")
                if self._pack_by_shape(obj, group, gain=UV_PACK_OVER_BOXES) == "untried":
                    self._select_only(obj)
                    bpy.ops.object.mode_set(mode="EDIT")
                    bpy.ops.mesh.select_all(action="SELECT")
                    bpy.ops.uv.select_all(action="SELECT")
                    bpy.ops.uv.pack_islands(rotate=True, scale=True, margin_method="FRACTION",
                                            margin=UV_PAD_PX / float(tex_), shape_method="CONCAVE")
                    bpy.ops.object.mode_set(mode="OBJECT")
                return
            self._pack_by_shape(obj, group)
            return
        if self.low_budget:   # the high-and-low route's game mesh: UVs BY PART (3D crafts S2)
            if placed_:   # (a.seams there: the part laid along its cuts first, then kept as given - only scaled and
                #           packed with the rest, as a.mesh(uvs=)'s own layout is)
                if bpy.context.object is not None and bpy.context.object.mode != "OBJECT":
                    bpy.ops.object.mode_set(mode="OBJECT")
                self._seams_lay(obj)
                import numpy as np  # noqa: PLC0415

                me_ = obj.data
                attr_ = me_.attributes.get("kit_uv_given") or me_.attributes.new("kit_uv_given", "INT", "FACE")
                cur_ = np.zeros(len(me_.polygons), np.int32)
                attr_.data.foreach_get("value", cur_)
                laid_ = np.asarray(self._seamed_faces, bool)
                if (cur_[laid_] == 1).any():   # (a part that brings its own layout AND placed seams: one or the other)
                    raise ValueError("a.seams: a part with placed seams also brings its own layout (a.mesh(uvs=)) - "
                                     "its seams would replace that layout: give it one or the other")
                cur_[laid_] = 1
                attr_.data.foreach_set("value", cur_)
            self._unwrap_by_part(obj, group)
            return
        bpy.ops.object.mode_set(mode="EDIT")
        bpy.ops.mesh.select_all(action="SELECT")
        # a tiny projection margin, then Blender's own packer: islands by their real SHAPE, rotated, a 4-texel pad.
        # smart_project's own 0.01 margin is ~20 px round EVERY island: a detailed hard-surface group (Scarborough
        # Fair: engraved letters, traced trim, gem facets, chain links — thousands of islands) carried colour on 4%
        # of its map, the body baked at 1.1 px/mm and read blurry ("doesnt look polished and CLEAN" — the owner,
        # 2026-10-21); packed this way the same mesh covers 42-51% of it
        bpy.ops.uv.smart_project(angle_limit=math.radians(66), island_margin=0.001)
        seamed_ = False
        if self._seam_specs:   # (a.seams: the parts whose cuts the author placed are laid along them)
            bpy.ops.object.mode_set(mode="OBJECT")
            seamed_ = self._seams_lay(obj)
            self._select_only(obj)
            bpy.ops.object.mode_set(mode="EDIT")
            bpy.ops.mesh.select_all(action="SELECT")
        bpy.ops.uv.select_all(action="SELECT")
        if seamed_:   # (an unwrap fills the map with its part: ITS islands back to the rest's scale, then the pack -
            #             every island averaged moved the parts without placed seams a few percent too: card xxp7)
            bpy.ops.object.mode_set(mode="OBJECT")
            import rbx_uvparts  # noqa: PLC0415

            rbx_uvparts.match_density(obj.data, self._seamed_faces)
            self._select_only(obj)
            bpy.ops.object.mode_set(mode="EDIT")
            bpy.ops.mesh.select_all(action="SELECT")
            bpy.ops.uv.select_all(action="SELECT")
        tex = self.group_tex.get(group, self.tex) or self.tex
        # THE LAYOUT: Blender's packer by BOXES first (a tenth of a second: a layout that always exists), then the
        # kit's own by shape (_pack_by_shape). Blender's packer by exact shape was the slow part of every build - a
        # median 13 s a group on 15 built models, 9 s for the six faces of a box, up to 84 s - and the kit's packer
        # gives a fuller map in a fifth of the time (reference/14 has the numbers of this very call). The exact-shape
        # pass runs only where the kit's layout is not on the mesh and Blender's boxes may be far from what it can
        # do: the kit's could not be tried (too many islands, it raised, its layout did not read back), or it
        # found nothing fuller on a group of many islands
        boxes = True
        try:
            bpy.ops.uv.pack_islands(rotate=True, scale=True, margin_method="FRACTION", margin=UV_PAD_PX / float(tex),
                                    shape_method="AABB")
        except TypeError:   # (an older Blender's packer: no shape_method / margin_method)
            boxes = False
            bpy.ops.uv.pack_islands(rotate=True, margin=UV_PAD_PX / float(tex))
        bpy.ops.object.mode_set(mode="OBJECT")
        how = self._pack_by_shape(obj, group, gain=UV_PACK_OVER_BOXES if boxes else UV_PACK_GAIN)
        if boxes and how == "untried":
            self._select_only(obj)
            bpy.ops.object.mode_set(mode="EDIT")
            bpy.ops.mesh.select_all(action="SELECT")
            bpy.ops.uv.select_all(action="SELECT")
            bpy.ops.uv.pack_islands(rotate=True, scale=True, margin_method="FRACTION", margin=UV_PAD_PX / float(tex),
                                    shape_method="CONCAVE")
            bpy.ops.object.mode_set(mode="OBJECT")
            if group in self._uv_pack:   # (what is on the mesh now: said as it is)
                import numpy as np  # noqa: PLC0415
                import rbx_uvpack  # noqa: PLC0415

                me_ = obj.data
                me_.calc_loop_triangles()
                lp_ = np.empty(len(me_.loop_triangles) * 3, np.int64)
                me_.loop_triangles.foreach_get("loops", lp_)
                uv_ = np.empty(len(me_.loops) * 2, np.float64)
                me_.uv_layers.active.data.foreach_get("uv", uv_)
                self._uv_pack[group].update(
                    exact=round(rbx_uvpack.cover(uv_.reshape(-1, 2)[lp_].reshape(-1, 3, 2)), 3),
                    kept="blender, by exact shape")

    def _pack_by_shape(self, obj, group, gain=UV_PACK_GAIN):
        """THE SAME ISLANDS, PACKED BY THEIR SHAPE (rbx_uvpack; reference/14): Blender's packer sets islands down in
        rows and leaves the holes between the big ones empty - the faces of a group covered a median 0.50 of their
        map, and no setting of it moves that. Here every island is placed by its real shape at the first free
        place, the small ones dropped into the holes (a ring's middle, an L's notch), at the largest common scale
        that fits; islands are only turned and scaled together, never mirrored or stretched, and stay UV_PAD_PX
        apart. Kept only where it covers `gain` more of the map than the layout Blender just made (which stays
        otherwise): more texels a metre from the same file. Only for the automatic unwraps - the UVs by part
        (stacked copies) and a generated mesh's own atlas are left as they are. facts.uv_pack[group]
        -> "kit" (its layout is on the mesh) | "enough" (Blender's already fills the map) | "blender" (the kit's
        did not beat it) | "untried" (too many islands, it raised, its layout did not read back, or it found
        nothing fuller on a group of over UV_PACK_PLAIN islands: the caller may pack another way)"""
        import numpy as np  # noqa: PLC0415
        import rbx_uvpack  # noqa: PLC0415

        me = obj.data
        layer = me.uv_layers.active
        me.calc_loop_triangles()
        n = len(me.loop_triangles)
        if layer is None or not n:
            return "untried"
        tex = int(self.group_tex.get(group, self.tex) or self.tex)
        loops = np.empty(n * 3, np.int64)
        verts = np.empty(n * 3, np.int64)
        me.loop_triangles.foreach_get("loops", loops)
        me.loop_triangles.foreach_get("vertices", verts)
        uv = np.empty(len(me.loops) * 2, np.float64)
        layer.data.foreach_get("uv", uv)
        uv = uv.reshape(-1, 2)
        tri = uv[loops].reshape(-1, 3, 2)
        isl = rbx_uvpack.islands(verts.reshape(-1, 3), tri)
        fact = {"blender": round(rbx_uvpack.cover(tri), 3), "islands": int(isl.max()) + 1, "kept": "blender"}
        self._uv_pack[group] = fact
        if fact["blender"] >= UV_PACK_ENOUGH and gain >= UV_PACK_GAIN:
            # (only against a layout Blender packed by SHAPE - the sculpt route's: its boxes can cover 80% where
            # its exact shapes would cover 95%, so against boxes the kit's packer is always tried: one try says so)
            fact["why"] = f"Blender's layout already covers {UV_PACK_ENOUGH:.0%} or more"
            return "enough"
        if fact["islands"] > UV_PACK_ISLANDS:
            fact["why"] = f"over {UV_PACK_ISLANDS} islands: not tried"
            return "untried"
        try:
            res = rbx_uvpack.pack_best(tri, isl, tex, UV_PAD_PX, budget_s=UV_PACK_SECONDS,
                                       at_least=fact["blender"] * gain)
        except Exception as e:  # noqa: BLE001 (whatever it raises, Blender's layout stands: never a lost build)
            fact["why"] = f"not packed: {type(e).__name__}: {str(e)[:80]}"
            return "untried"
        if res is None:
            fact["why"] = "no fuller layout fits"
            return "untried" if fact["islands"] > UV_PACK_PLAIN else "blender"
        fact.update(kit=round(res["cover"], 3), seconds=round(res["secs"], 1))
        out = res["tri"]
        if res["cover"] < fact["blender"] * gain or out.min() < 0.0 or out.max() > 1.0:
            return "blender"
        was = uv.copy()
        uv[loops] = out.reshape(-1, 2)
        layer.data.foreach_set("uv", uv.ravel())
        me.update()
        # READ BACK: what is on the mesh now must be the layout the packer made (the map's layer, every corner) -
        # else Blender's layout is put back and the build says so (a wrong layout would bake without a word)
        got = np.empty(len(me.loops) * 2, np.float64)
        me.uv_layers.active.data.foreach_get("uv", got)
        got = got.reshape(-1, 2)
        off = float(np.abs(got[loops] - out.reshape(-1, 2)).max())
        if off > 1e-5 or got[loops].min() < 0.0 or got[loops].max() > 1.0:
            layer.data.foreach_set("uv", was.ravel())
            me.update()
            fact["why"] = f"the packed layout did not read back from the mesh (off by {off:.2g}): Blender's kept"
            return "untried"
        fact["kept"] = "kit"
        return "kit"

    def _unwrap_by_part(self, obj, group):
        """3D crafts S2 - UVS BY PART on the high-and-low route's game mesh (kit/blender/rbx_uvparts.py): seams on
        its hard edges (over 66 degrees) and where a strip, ring or band is cut open, a turned band (a lathe's
        cylinder, cone, narrow ring) laid as straight strips, a flat face as it lies, a crushed island projected,
        identical parts (the rim's five spokes, its five threads) on ONE place (the bake writes the original; the
        copies' UVs leave the map while it runs), a part's own layout kept (a.mesh(uvs=)), the builder's density
        word a.texel(part, factor); the strips cut four ways, ranked by the box packer, the best two packed by
        shape, the fullest map kept. The smart projection left the car rim's maps 28% / 14% / 60% used and each
        spoke its own place (2026-11-10) -> facts.uv_parts[group]"""
        import rbx_uvparts  # noqa: PLC0415

        tex = self.group_tex.get(group, self.tex) or self.tex
        # what is seen is seen past the whole asset: its other parts and groups occlude too (never a hidden high)
        others = [o for o in self.collection.objects if o.type == "MESH" and o is not obj and not o.hide_render
                  and len(o.data.polygons)]
        facts = rbx_uvparts.unwrap(obj, tex, UV_PAD_PX, weights=self.texel_weights,
                                   mm=float(getattr(self, "mm_per_stud", None) or 280.0), others=others,
                                   stack=not getattr(self, "_uv_no_stack", None))
        self._uv_copies[obj.name] = facts.pop("copy_ids", [])
        if getattr(self, "_uv_no_stack", None):
            facts["not_stacked"] = f"copies keep their own places: {', '.join(self._uv_no_stack)} on the asset"
        self._uv_parts[group] = facts

    def _stash_copies(self, obj, again=False):
        """the high-and-low route: obj's identical parts (rbx_uvparts.copies: a rigid turn, vertex for vertex, the
        same faces and materials) -> obj["kit_copies"] = [copy, original, ...] (kit_part ids) for the unwrap. None when
        a stamp, a contact, a picture projected or a texture_from is on the asset: those differ copy to copy, and a
        copy's texels are its original's. again: the pairs already stashed, checked on the mesh as it is now (after
        _join triangulated and cleaned it) - one that no longer matches is dropped (obj["kit_copies_dropped"]: names)"""
        import numpy as np  # noqa: PLC0415
        import rbx_uvparts  # noqa: PLC0415

        why = [k for k, on in (("stamps", self.stamps), ("contacts", self.contacts),
                               ("projections", self.projections), ("texture_from", self._texture_from),
                               ("cutouts", self._cutouts)) if on]
        if why:
            obj["kit_copies"] = []
            self._uv_no_stack = why
            return
        me = obj.data
        fp = np.zeros(len(me.polygons), np.int64)
        if me.attributes.get("kit_part") is not None:
            me.attributes["kit_part"].data.foreach_get("value", fp)
        co = np.empty(len(me.vertices) * 3, np.float64)
        me.vertices.foreach_get("co", co)
        mats = np.empty(len(me.polygons), np.int64)
        me.polygons.foreach_get("material_index", mats)
        fverts = [tuple(p.vertices) for p in me.polygons]
        if again:
            flat = [int(x) for x in (obj.get("kit_copies") or [])]
            had = {flat[i]: flat[i + 1] for i in range(0, len(flat) - 1, 2)}
            dup = rbx_uvparts.keep_copies(co.reshape(-1, 3), fverts, fp, had, mats)
            names = list(obj.get("kit_parts") or [])
            gone = [str(names[q]) if q < len(names) else str(q) for q in sorted(had) if q not in dup]
            if gone:
                obj["kit_copies_dropped"] = gone
        else:
            dup = rbx_uvparts.copies(co.reshape(-1, 3), fverts, fp, mats)
        obj["kit_copies"] = [int(x) for q, p in sorted(dup.items()) for x in (q, p)]

    def _copies_off_map(self, obj, du):
        """the copies' UVs moved du along U (+10: off the map while their original bakes - Cycles writes only the
        texels under a face, the copies share them afterwards; -10: back) -> True when there were any"""
        ids = self._uv_copies.get(obj.name) or []
        kp = obj.data.attributes.get("kit_part")
        if not ids or kp is None:
            return False
        import numpy as np  # noqa: PLC0415
        import rbx_uvparts  # noqa: PLC0415

        fp = np.empty(len(obj.data.polygons), np.int64)
        kp.data.foreach_get("value", fp)
        rbx_uvparts._shift(obj.data, np.isin(fp, ids), du)
        return True

    def texel(self, part, factor):
        """DENSITY BY WHAT IS SEEN, the builder's word (the high-and-low route's UVs by part, 3D crafts S2): `part`'s
        islands get `factor` x the texels per mm of the rest of their map - a part the model cannot know is hidden
        in use (a barrel under its tyre: 0.5) or seen closer than the rest (a dial, a badge: 2). 0.25 .. 4; parts
        deep inside the model are already given fewer (rbx_uvparts.seen_weight). Facts: uv_parts[group].parts"""
        f = float(factor)
        if not 0.25 <= f <= 4.0:
            raise ValueError(f"texel {part}: factor {factor} (0.25 .. 4: a quarter to four times the texels per mm)")
        if not self.low_budget:
            raise ValueError(f"texel {part}: density by what is seen is a step of the UVs by part - the "
                             "high-and-low route's (rbx.Asset(..., low=True))")
        self.texel_weights[str(part)] = f

    def _sculpt_faces(self, obj):
        """the joined group's faces that came from a.sculpt parts or dense imported meshes (the kit_part face
        attribute) -> bool array, or None"""
        import numpy as np  # noqa: PLC0415

        names = list(obj.get("kit_parts") or [])
        mine = self._chart_names
        attr = obj.data.attributes.get("kit_part")
        if not mine or attr is None or attr.domain != "FACE" or not names:
            return None
        hit = np.array([n in mine for n in names] + [False])
        idx = np.empty(len(obj.data.polygons), dtype=np.int64)
        attr.data.foreach_get("value", idx)
        out = hit[np.clip(idx, -1, len(names) - 1)]
        return out if out.any() else None

    def _unwrap_charts(self, obj, sculpt):
        """a group with SCULPTED faces: those get charts by their FORM (rbx_uvcharts: the smoothed normal's side,
        seams only where two charts meet) flattened conformally — a smart projection cut the stump's relief into
        thousands of islands whose margins left 0.11% of its map on the surface; every other face gets the smart
        projection as before; then every island is scaled to its real area and packed together"""
        import numpy as np  # noqa: PLC0415
        import rbx_uvcharts  # noqa: PLC0415

        me = obj.data
        bpy.ops.object.mode_set(mode="EDIT")
        bm = bmesh.from_edit_mesh(me)
        bm.faces.index_update()   # (f.index = the mesh polygon's: `sculpt` is indexed by polygon)
        bm.faces.ensure_lookup_table()
        hard = [f for f in bm.faces if not sculpt[f.index]]
        for f in bm.faces:
            f.select_set(not sculpt[f.index])
        bmesh.update_edit_mesh(me)
        if hard:   # (the kit's own parts in the group: the smart projection, as everywhere)
            bpy.ops.uv.smart_project(angle_limit=math.radians(66), island_margin=0.01)
        bpy.ops.object.mode_set(mode="OBJECT")
        co = np.empty(len(me.vertices) * 3)
        me.vertices.foreach_get("co", co)
        polys = [p for p in me.polygons if sculpt[p.index]]
        faces = [list(p.vertices) for p in polys]
        part = self._face_parts(me)
        labels = rbx_uvcharts.charts(co.reshape(-1, 3), faces,
                                     parts=None if part is None else part[[p.index for p in polys]])
        seams = rbx_uvcharts.seam_edges(faces, labels)
        for e in me.edges:
            a, b = e.vertices
            e.use_seam = (min(a, b), max(a, b)) in seams
        bpy.ops.object.mode_set(mode="EDIT")
        bm = bmesh.from_edit_mesh(me)
        bm.faces.index_update()
        bm.faces.ensure_lookup_table()
        for f in bm.faces:
            f.select_set(bool(sculpt[f.index]))
        bmesh.update_edit_mesh(me)
        bpy.ops.uv.unwrap(method="CONFORMAL", margin=0.004)
        bpy.ops.mesh.select_all(action="SELECT")
        bpy.ops.uv.select_all(action="SELECT")
        bpy.ops.uv.average_islands_scale()   # (every island at its real area: one texel density for the group)
        bpy.ops.uv.pack_islands(rotate=True, margin=0.004)
        bpy.ops.object.mode_set(mode="OBJECT")
        # the safety net: a part whose UVs still collapsed (a conformal unwrap that found no boundary) gets the smart
        # projection, and everything is packed again — no part ever bakes onto nothing
        collapsed = self._collapsed_faces(me, sculpt)
        if collapsed is not None:
            bpy.ops.object.mode_set(mode="EDIT")
            bm = bmesh.from_edit_mesh(me)
            bm.faces.index_update()
            for f in bm.faces:
                f.select_set(bool(collapsed[f.index]))
            bmesh.update_edit_mesh(me)
            bpy.ops.uv.smart_project(angle_limit=math.radians(66), island_margin=0.01)
            bpy.ops.mesh.select_all(action="SELECT")
            bpy.ops.uv.select_all(action="SELECT")
            bpy.ops.uv.average_islands_scale()
            bpy.ops.uv.pack_islands(rotate=True, margin=0.004)
            bpy.ops.object.mode_set(mode="OBJECT")
        # and a chart laid over ITSELF (a conformal unwrap of a collapsed game mesh coils: Hero's game arm, 1.11%
        # of its map painted twice, every one of those faces in a chart over itself - card keak): projected too
        import rbx_uvparts  # noqa: PLC0415

        folded = (rbx_uvparts._folded(me, sculpt) if os.environ.get("KIT_UV_FOLD", "1") != "0"
                  else np.zeros(len(me.polygons), bool))
        if folded.any():
            bpy.ops.object.mode_set(mode="EDIT")
            bm = bmesh.from_edit_mesh(me)
            bm.faces.index_update()
            for f in bm.faces:
                f.select_set(bool(folded[f.index]))
            bmesh.update_edit_mesh(me)
            bpy.ops.uv.smart_project(angle_limit=math.radians(66), island_margin=0.01)
            bpy.ops.mesh.select_all(action="SELECT")
            bpy.ops.uv.select_all(action="SELECT")
            bpy.ops.uv.average_islands_scale()
            bpy.ops.uv.pack_islands(rotate=True, margin=0.004)
            bpy.ops.object.mode_set(mode="OBJECT")
        self._uv_charts[obj.name] = {"sculpt_faces": int(sculpt.sum()), "charts": int(len(set(labels.tolist()))),
                                     "seams": len(seams),
                                     **({"collapsed_faces": int(collapsed.sum())} if collapsed is not None else {}),
                                     **({"folded_faces": int(folded.sum())} if folded.any() else {})}

    @staticmethod
    def _face_parts(me):
        """the kit_part face attribute (which part each face of a joined group came from) -> (N,) ints, or None"""
        import numpy as np  # noqa: PLC0415

        attr = me.attributes.get("kit_part")
        if attr is None or attr.domain != "FACE":
            return None
        idx = np.empty(len(me.polygons), dtype=np.int64)
        attr.data.foreach_get("value", idx)
        return idx

    def _collapsed_faces(self, me, among):
        """the faces (of `among`) of every part whose UV area per real area is under 5% of the group's median -> bool
        array, or None when every part has its texels"""
        import numpy as np  # noqa: PLC0415

        part = self._face_parts(me)
        uv = me.uv_layers.active
        if part is None or uv is None:
            return None
        me.calc_loop_triangles()
        n = len(me.loop_triangles)
        tv = np.empty(n * 3, dtype=np.int64)
        tl = np.empty(n * 3, dtype=np.int64)
        tp = np.empty(n, dtype=np.int64)
        me.loop_triangles.foreach_get("vertices", tv)
        me.loop_triangles.foreach_get("loops", tl)
        me.loop_triangles.foreach_get("polygon_index", tp)
        co = np.empty(len(me.vertices) * 3)
        me.vertices.foreach_get("co", co)
        uvs = np.empty(len(me.loops) * 2)
        uv.data.foreach_get("uv", uvs)
        p = co.reshape(-1, 3)[tv.reshape(-1, 3)]
        q = uvs.reshape(-1, 2)[tl.reshape(-1, 3)]
        a3 = np.linalg.norm(np.cross(p[:, 1] - p[:, 0], p[:, 2] - p[:, 0]), axis=1) / 2
        e1, e2 = q[:, 1] - q[:, 0], q[:, 2] - q[:, 0]
        au = np.abs(e1[:, 0] * e2[:, 1] - e1[:, 1] * e2[:, 0]) / 2
        pid = part[tp]
        size = int(pid.max()) + 1 if len(pid) else 1
        area3 = np.bincount(pid, weights=a3, minlength=size)
        areau = np.bincount(pid, weights=au, minlength=size)
        mine = np.unique(part[np.asarray(among, dtype=bool)])
        ratio = areau[mine] / np.maximum(area3[mine], 1e-12)
        if not len(ratio):
            return None
        bad = mine[ratio < 0.05 * float(np.median(ratio))]
        if not len(bad):
            return None
        return np.isin(part, bad) & np.asarray(among, dtype=bool)


# Module-level references to extracted methods and constants
sdf_fuse = SurfaceOpsMixin.sdf_fuse
drop_flat = SurfaceOpsMixin.drop_flat
drop_hidden = SurfaceOpsMixin.drop_hidden
_eyes_blocked = SurfaceOpsMixin._eyes_blocked
_hidden_drop = SurfaceOpsMixin._hidden_drop
seams = SurfaceOpsMixin.seams
_seams_chosen = SurfaceOpsMixin._seams_chosen
_seams_lay = SurfaceOpsMixin._seams_lay
_seams_refused = SurfaceOpsMixin._seams_refused
_seams_placed_check = SurfaceOpsMixin._seams_placed_check
_fracture_shy = SurfaceOpsMixin._fracture_shy
_fracture_hide = SurfaceOpsMixin._fracture_hide
fracture = SurfaceOpsMixin.fracture
cloth = SurfaceOpsMixin.cloth
kitbash = SurfaceOpsMixin.kitbash
_cut_out = SurfaceOpsMixin._cut_out
flow = SurfaceOpsMixin.flow
PRIVATE_ONLY_ENGINES = SurfaceOpsMixin.PRIVATE_ONLY_ENGINES
import_mesh = SurfaceOpsMixin.import_mesh
_import_high = SurfaceOpsMixin._import_high
_regions_by_colour = SurfaceOpsMixin._regions_by_colour
_band_labels = SurfaceOpsMixin._band_labels
fit_outline = SurfaceOpsMixin.fit_outline
trim_to_outline = SurfaceOpsMixin.trim_to_outline
relief = SurfaceOpsMixin.relief
displace = SurfaceOpsMixin.displace
sculpt = SurfaceOpsMixin.sculpt
_sculpt_done = SurfaceOpsMixin._sculpt_done
cut = SurfaceOpsMixin.cut
_boolean = SurfaceOpsMixin._boolean
fuse = SurfaceOpsMixin.fuse
_fuse_into = SurfaceOpsMixin._fuse_into
_mend = SurfaceOpsMixin._mend
_gen_uv_whole = SurfaceOpsMixin._gen_uv_whole
_unwrap = SurfaceOpsMixin._unwrap
_pack_by_shape = SurfaceOpsMixin._pack_by_shape
_unwrap_by_part = SurfaceOpsMixin._unwrap_by_part
_stash_copies = SurfaceOpsMixin._stash_copies
_copies_off_map = SurfaceOpsMixin._copies_off_map
texel = SurfaceOpsMixin.texel
_sculpt_faces = SurfaceOpsMixin._sculpt_faces
_unwrap_charts = SurfaceOpsMixin._unwrap_charts
_face_parts = SurfaceOpsMixin._face_parts
_collapsed_faces = SurfaceOpsMixin._collapsed_faces

__all__ = [
    "PRIVATE_ONLY_ENGINES",
    "SurfaceOpsMixin",
    "_band_labels",
    "_boolean",
    "_collapsed_faces",
    "_copies_off_map",
    "_cut_out",
    "_eyes_blocked",
    "_face_parts",
    "_fracture_hide",
    "_fracture_shy",
    "_fuse_into",
    "_gen_uv_whole",
    "_hidden_drop",
    "_import_high",
    "_mend",
    "_pack_by_shape",
    "_regions_by_colour",
    "_sculpt_done",
    "_sculpt_faces",
    "_seams_chosen",
    "_seams_lay",
    "_seams_placed_check",
    "_seams_refused",
    "_stash_copies",
    "_unwrap",
    "_unwrap_by_part",
    "_unwrap_charts",
    "cloth",
    "cut",
    "displace",
    "drop_flat",
    "drop_hidden",
    "fit_outline",
    "flow",
    "fracture",
    "fuse",
    "import_mesh",
    "kitbash",
    "relief",
    "sculpt",
    "sdf_fuse",
    "seams",
    "texel",
    "trim_to_outline",
]
