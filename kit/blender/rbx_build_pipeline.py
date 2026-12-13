"""rbx_build_pipeline.py — Asset build orchestration, mesh emission/joining, exploded bake groups,
topology/seam/UV/texel/mate/roundtrip checks, and trim-sheet finishing extracted from rbx.py.

Provides BuildPipelineMixin (inherited by rbx.Asset) and module-level helper references.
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

import rbx_core  # noqa: E402
from rbx_core import (  # noqa: E402, F401
    BL_FROM_RBX,
    BUILD,
    DROP_HINT,
    EXPORTS,
    GAME_GATES,
    GAME_NOTE,
    GEO_SKIP,
    LARGE_OPENING,
    LOW_CAGE_CAP_MM,
    LOW_CAGE_FLOOR_MM,
    LOW_FLAT_EDGE_DEG,
    LOW_FLAT_MM,
    LOW_SILHOUETTE_MM,
    Matrix,
    ONLY_WHOLE,
    RENDERS,
    REPO,
    SHADE_WRONG_SHARE,
    SHEET_LAYOUT,
    TRIM_SKIP,
    UPLOAD_TURN,
    UV_COVERAGE_MIN,
    UV_PACK_GAIN,
    Vector,
    _angle_held,
    _bevel_checked,
    _bm_arrays,
    _close_tears,
    _local,
    _mesh_faults,
    _mesh_faults_of,
    _png_side,
    _rel,
    _repair_bm,
    bmesh,
    bpy,
    json,
    math,
    os,
    rbx_conventions,
    rbx_critic,
    rbx_cycleplay,
    rbx_fidelity,
    rbx_fracture,
    rbx_judgeviews,
    rbx_layers,
    rbx_mech,
    rbx_plan,
    rbx_precision,
    rbx_project,
    rbx_quality,
    rbx_repair,
    rbx_repeat,
    rbx_score,
    rbx_seams,
    rbx_stamps,
    rbx_through,
    rbx_trim,
    rbx_uvcheck,
    rbx_validate,
    rbx_wear,
    sys,
    time,
)


class BuildPipelineMixin:
    """Mixin providing Asset.build(), emission/joining, exploded bake groups, and quality/topology/seam checks for rbx.Asset."""

    def _read_back(self, obj, fbx, group=None):
        """THE EXPORTED FILE READ BACK (rbx_conventions.roundtrip_problem): the same triangles, size and place as
        the mesh the build meant to export - a wrong unit scale or axis in the file is how a model arrives 100
        times too large or lying on its side. -> None, or what differs"""
        import numpy as np  # noqa: PLC0415

        def stats(o, turn=None):
            me = o.data
            me.calc_loop_triangles()
            m = np.array((turn @ o.matrix_world) if turn is not None else o.matrix_world, np.float64)
            co = np.empty(len(me.vertices) * 3, np.float64)
            me.vertices.foreach_get("co", co)
            co = co.reshape(-1, 3) @ m[:3, :3].T + m[:3, 3]
            lo, hi = co.min(axis=0), co.max(axis=0)
            tv = np.empty(len(me.loop_triangles) * 3, np.int64)
            me.loop_triangles.foreach_get("vertices", tv)
            p = co[tv.reshape(-1, 3)] - (lo + hi) / 2
            vol = float(np.einsum("ij,ij->i", p[:, 0], np.cross(p[:, 1], p[:, 2])).sum()) / 6.0
            return {"tris": len(me.loop_triangles), "size": tuple(float(v) for v in hi - lo),
                    "centre": tuple(float(v) for v in (lo + hi) / 2), "points": co, "volume": vol}

        path = fbx if os.path.isabs(fbx) else os.path.join(REPO, fbx)
        kinds = (bpy.data.objects, bpy.data.meshes, bpy.data.materials, bpy.data.images, bpy.data.textures,
                 bpy.data.collections)
        before = [set(k) for k in kinds]
        was_active, was_selected = bpy.context.view_layer.objects.active, list(bpy.context.selected_objects)
        try:
            # (read the way Roblox does: the file's own axis header is NOT trusted - the axes the exporter is
            # meant to write are forced, so a file written with other axes reads back turned)
            bpy.ops.import_scene.fbx(filepath=path, use_manual_orientation=True, axis_forward="-Z", axis_up="Y")
            new = [o for o in bpy.data.objects if o not in before[0] and o.type == "MESH"]
            bpy.context.view_layer.update()
            if len(new) != 1:
                return f"{len(new)} meshes read back from the file, 1 exported"
            # (the file holds the mesh pre-turned for Roblox's importer: _export)
            meant, read = stats(obj, UPLOAD_TURN), stats(new[0])
            # every point where it was: the furthest any exported point lies from its NEAREST read-back point
            # (order-free; a sort is not - a ball's points tie on every axis)
            from mathutils.kdtree import KDTree  # noqa: PLC0415

            tree = KDTree(len(read["points"]))
            for i_, p_ in enumerate(read["points"].tolist()):
                tree.insert(p_, i_)
            tree.balance()
            pts_ = meant["points"]
            if len(pts_) > 4000:   # (a spread of them is enough to tell a turn or a mirror)
                pts_ = pts_[:: len(pts_) // 4000 + 1]
            far = max((tree.find(p_)[2] for p_ in pts_.tolist()), default=0.0)
            flipped = meant["volume"] * read["volume"] < 0 and abs(meant["volume"]) > 1e-9
            wrong = rbx_conventions.roundtrip_problem(meant, read, far=far, inside_out=flipped)
            if wrong is None and self._paint_specs:   # (a.vertex_paint: the paint must be in the file)
                wrong = self._paint_read(obj, group, new[0])
            return wrong
        except Exception as e:  # noqa: BLE001  (a check never ends a build: what went wrong is its finding)
            return f"the file could not be read back ({type(e).__name__}: {str(e).strip()[:120]})"
        finally:
            for k, was in zip(kinds, before):
                for item in [i for i in k if i not in was]:
                    k.remove(item)
            for o in bpy.context.selected_objects:
                o.select_set(False)
            for o in was_selected:
                try:
                    o.select_set(True)
                except ReferenceError:
                    pass
            bpy.context.view_layer.objects.active = was_active

    def _normal_said(self, textures):
        """the baked normal map held to the convention Roblox reads -> (None, or why its colours are not a
        tangent-space map; None, or why its green points the wrong way)"""
        import numpy as np  # noqa: PLC0415

        rel = (textures or {}).get("normal") if isinstance(textures, dict) else None
        path = rel if not rel or os.path.isabs(rel) else os.path.join(REPO, rel)
        if not path or not os.path.isfile(path):
            return None, None
        try:
            img = bpy.data.images.load(path, check_existing=False)
        except RuntimeError:
            return None, None
        try:
            w, h = img.size
            if not (w and h):
                return None, None
            px = np.empty(w * h * 4, np.float32)
            img.pixels.foreach_get(px)
        finally:
            bpy.data.images.remove(img)
        rgb = px.reshape(-1, 4)[:, :3]
        # (the flat fill round the islands - and every flat face - is not judged: only the surface's own normals)
        own = (np.abs(rgb[:, 0] - 0.5) > rbx_conventions.FLAT) | (np.abs(rgb[:, 1] - 0.5) > rbx_conventions.FLAT) \
            | (rgb[:, 2] < 1.0 - rbx_conventions.FLAT)
        if not own.any():
            return None, None
        # (the green's way, from the map's own slopes: Blender's pixel rows run with v, as green_reading wants)
        return (rbx_conventions.normal_problem(rgb[own].mean(axis=0), float(own.mean())),
                rbx_conventions.green_problem(rgb.reshape(h, w, 3)))

    def _topology_check(self, obj, g):
        """THE TOPOLOGY OF THE GAME MESH (rbx_topology): triangles spent on nothing, needles, poles, faces no
        eye can reach, and the shading a script asked -> (facts, checks)"""
        import numpy as np  # noqa: PLC0415
        import rbx_topology  # noqa: PLC0415

        me = obj.data
        me.calc_loop_triangles()
        nt = len(me.loop_triangles)
        if not nt:
            return None, []
        tv, tl, tp = np.empty(nt * 3, np.int64), np.empty(nt * 3, np.int64), np.empty(nt, np.int64)
        me.loop_triangles.foreach_get("vertices", tv)
        me.loop_triangles.foreach_get("loops", tl)
        me.loop_triangles.foreach_get("polygon_index", tp)
        tv = tv.reshape(-1, 3)
        co = np.empty(len(me.vertices) * 3, np.float64)
        me.vertices.foreach_get("co", co)
        co = co.reshape(-1, 3)
        names, attr = list(obj.get("kit_parts") or []), me.attributes.get("kit_part")
        ids = np.zeros(len(me.polygons), np.int32)
        if attr is not None and len(attr.data) == len(me.polygons):
            attr.data.foreach_get("value", ids)
        lv = np.empty(len(me.loops), np.int64)
        me.loops.foreach_get("vertex_index", lv)
        # a vertex is kept when it lies in two places of the map, or on two parts or two materials: taking it
        # out would move a seam or a border
        keep = np.zeros(len(me.vertices), bool)
        if me.uv_layers:
            uv = np.empty(len(me.loops) * 2, np.float64)
            me.uv_layers.active.data.foreach_get("uv", uv)
            uv = np.round(uv.reshape(-1, 2), 5)
            first = np.full((len(me.vertices), 2), np.nan)
            for i in range(len(lv)):
                v = lv[i]
                if np.isnan(first[v, 0]):
                    first[v] = uv[i]
                elif first[v, 0] != uv[i, 0] or first[v, 1] != uv[i, 1]:
                    keep[v] = True
        total = np.empty(len(me.polygons), np.int64)
        me.polygons.foreach_get("loop_total", total)
        mat = np.empty(len(me.polygons), np.int64)
        me.polygons.foreach_get("material_index", mat)
        tag = (ids.astype(np.int64) * 1000 + mat)[np.repeat(np.arange(len(me.polygons)), total)]
        seen = np.full(len(me.vertices), -1, np.int64)
        for i in range(len(lv)):
            v = lv[i]
            if seen[v] < 0:
                seen[v] = tag[i]
            elif seen[v] != tag[i]:
                keep[v] = True
        w = rbx_topology.waste(co, tv, keep)
        s = rbx_topology.slivers(co, tv, width=rbx_topology.NEEDLE_WIDTH)
        found = rbx_topology.poles(co, tv)
        dropped_here = bool({"*", g} & self._drop_hidden)
        if dropped_here:   # (a.drop_hidden asked every face with more rays: what it left is seen from somewhere)
            blocked, asked, hid = np.zeros(nt, bool), nt, 0.0
        else:
            blocked, _tp = self._eyes_blocked(obj, g, 24)
            asked = max(int(getattr(self, "_eyes_asked", 0)), 1)
            hid = float(blocked.sum()) / asked
        part_of = ids[tp]

        def where(mask):
            hit = np.bincount(part_of[mask], minlength=max(len(names), 1))
            return [str(names[i]) for i in np.argsort(-hit)[:3] if hit[i] and i < len(names)]

        pole_parts = []
        for v in found[:50]:
            pid = int(part_of[(tv == v).any(axis=1)][0])
            if pid < len(names) and names[pid] not in pole_parts:
                pole_parts.append(str(names[pid]))
        facts = {"tris": nt, "spent_on_nothing": w["share"], "needles": s["share"], "poles": len(found),
                 "never_seen": round(hid, 4)}
        checks = [
            rbx_validate._check("polygon_waste", w["share"] <= rbx_topology.WASTE_BAR,
                                f"{w['share']:.0%} of {nt} triangles", f"<= {rbx_topology.WASTE_BAR:.0%}",
                                rbx_topology.waste_problem(g, w) or "", "warn"),
            rbx_validate._check("needles", s["share"] <= rbx_topology.SLIVER_BAR,
                                f"{s['share']:.1%} of {nt} triangles (the worst {s['worst']:g}x)",
                                f"<= {rbx_topology.SLIVER_BAR:.1%}", rbx_topology.sliver_problem(g, s) or "", "warn"),
            rbx_validate._check("poles", not found, len(found), 0,
                                rbx_topology.pole_problem(g, found, pole_parts) or "", "warn"),
            rbx_validate._check("hidden_faces", hid <= rbx_topology.HIDDEN_BAR,
                                f"{hid:.0%} of {asked} triangles asked", f"<= {rbx_topology.HIDDEN_BAR:.0%}",
                                rbx_topology.hidden_problem(g, hid, int(blocked.sum()), where(blocked)) or "",
                                "warn"),
        ]
        mine = {p_: h_ for p_, h_ in self._shade_specs.items() if any(self._part_of(n_) == p_ for n_ in names)}
        if mine:
            cn = np.empty(len(me.loops) * 3, np.float64)
            me.corner_normals.foreach_get("vector", cn)
            cn = cn.reshape(-1, 3)
            fn = np.empty(len(me.polygons) * 3, np.float64)
            me.polygons.foreach_get("normal", fn)
            fn = fn.reshape(-1, 3)[np.repeat(np.arange(len(me.polygons)), total)]
            pid = ids[np.repeat(np.arange(len(me.polygons)), total)]
            said, shading = [], {}
            for part, how in sorted(mine.items()):
                sel = np.isin(pid, [i for i, n_ in enumerate(names) if self._part_of(n_) == part])
                share = rbx_topology.shaded(cn[sel], fn[sel])
                shading[part] = {"asked": how, "flat": round(share, 3)}
                fault = rbx_topology.shade_problem(part, how, share) if isinstance(how, str) else None
                if not isinstance(how, str):   # a NUMBER: held edge by edge (card fw6p: applied, never checked)
                    part_polys = set(np.nonzero(np.isin(ids, [i for i, n_ in enumerate(names)
                                                               if self._part_of(n_) == part]))[0].tolist())
                    held = _angle_held(me, cn, part_polys, float(how))
                    shading[part].update(held)
                    if held["judged"] and held["wrong"] / held["judged"] > SHADE_WRONG_SHARE:
                        fault = (f"{part} shaded at {how:g} degrees: {held['wrong']} of its {held['judged']} edges "
                                 f"are not (a sharper edge shaded round, or a gentler one split) - a.shade(\"{part}\", "
                                 f"{how:g}) after every step that moves its faces")
                if fault:
                    said.append(fault)
            facts["shading"] = shading
            checks.append(rbx_validate._check(
                "shading", not said, "; ".join(f"{p_} {v_['asked']}: {v_['flat']:.0%} flat"
                                               for p_, v_ in shading.items()), "as its script asked",
                "; ".join(said[:3])))
        return facts, checks

    def _module_sides(self, lo, hi):
        """A FAMILY'S SIDES (rbx_family): every closed part cut a hair inside each gridded side of the module's box
        (lo..hi, the model's frame) - its TRIANGLES (a concave face is never dropped), each connected island filled
        alone (two overlapping in one part never cancel), the islands together - into one window a side cell
        (rbx_family.windows: the same size on every module), looked at from outside the side. A part that is not
        closed (a card, a pane) has no inside to fill: left out and named (module.open_parts).
        -> ({side: [[packed cell for u] for v]}, {anchor name: place})"""
        import numpy as np  # noqa: PLC0415
        import rbx_family  # noqa: PLC0415

        g = np.asarray(self._module, float)
        lo, hi = np.asarray(lo, float), np.asarray(hi, float)
        inset = 0.01
        islands, open_ = [], []
        for o_, _g in self.parts:
            if o_.type != "MESH" or not len(o_.data.polygons):
                continue
            me_ = o_.data
            uses = {}
            for poly in me_.polygons:
                for ek in poly.edge_keys:
                    uses[ek] = uses.get(ek, 0) + 1
            if any(n_ != 2 for n_ in uses.values()):
                open_.append(o_.name)
                continue
            m_ = np.array(BL_FROM_RBX.inverted() @ o_.matrix_world, np.float64)
            co = np.empty(len(me_.vertices) * 3, np.float64)
            me_.vertices.foreach_get("co", co)
            pts = co.reshape(-1, 3) @ m_[:3, :3].T + m_[:3, 3]
            me_.calc_loop_triangles()
            tv = np.empty(len(me_.loop_triangles) * 3, np.int64)
            me_.loop_triangles.foreach_get("vertices", tv)
            tv = tv.reshape(-1, 3)
            parent = list(range(len(pts)))   # (islands: triangles joined by their vertices)

            def root(x):
                while parent[x] != x:
                    parent[x] = parent[parent[x]]
                    x = parent[x]
                return x
            for a_, b_, c_ in tv.tolist():
                ra, rb, rc = root(a_), root(b_), root(c_)
                parent[rb] = ra
                parent[rc] = ra
            lab = np.array([root(t_[0]) for t_ in tv.tolist()])
            for r_ in np.unique(lab):
                islands.append((pts, tv[lab == r_]))
        sides, anchors = {}, {}
        for axis in range(3):
            if g[axis] <= 0:
                continue
            for sign in (1, -1):
                key = ("+" if sign > 0 else "-") + "XYZ"[axis]
                right, up = (np.array(v_, float) for v_ in rbx_family.FRAMES[key])
                at = (hi[axis] - inset) if sign > 0 else (lo[axis] + inset)
                corners = np.array([[x, y, z] for x in (lo[0], hi[0]) for y in (lo[1], hi[1]) for z in (lo[2], hi[2])])
                cu, cv = corners @ right, corners @ up
                ax_u, ax_v = int(np.argmax(np.abs(right))), int(np.argmax(np.abs(up)))
                wins = rbx_family.windows((float(cu.min()), float(cv.min())), (float(cu.max()), float(cv.max())),
                                          float(g[ax_u]), float(g[ax_v]))
                segs_by = []
                for pts, tris in islands:   # (each island's cut: a segment a triangle crossing the plane)
                    q = pts[tris]                                  # (T, 3, 3)
                    d = q[:, :, axis] - at
                    below = d < 0
                    cross = below.any(1) & ~below.all(1)
                    segs = []
                    for qq, dd in zip(q[cross], d[cross]):
                        hit = []
                        for k in range(3):
                            a_, b_ = qq[k], qq[(k + 1) % 3]
                            da, db = dd[k], dd[(k + 1) % 3]
                            if (da < 0) != (db < 0):
                                hit.append(a_ + (b_ - a_) * (da / (da - db)))
                        if len(hit) == 2:
                            segs.append([(float(c @ right), float(c @ up)) for c in hit])
                    if segs:
                        segs_by.append(segs)
                tag = ("P" if sign > 0 else "N") + "XYZ"[axis]
                grid = {}
                for vj, ui, wlo, wsize, wmid in wins:
                    cell = None
                    for segs in segs_by:
                        r_ = rbx_family.fill_segments(segs, wlo, wsize)
                        cell = r_ if cell is None else (cell | r_)
                    if cell is None:
                        cell = rbx_family.fill_segments([], wlo, wsize)
                    grid.setdefault(vj, {})[ui] = rbx_family.pack(cell)
                    p_ = right * wmid[0] + up * wmid[1]
                    p_[axis] = hi[axis] if sign > 0 else lo[axis]
                    anchors[f"Snap{tag}_{vj}_{ui}"] = tuple(round(float(c), 4) for c in p_)
                sides[key] = [[grid[vj][ui] for ui in sorted(grid[vj])] for vj in sorted(grid)]
        self._module_open = open_
        return sides, anchors

    def _sheet_finish(self, g, textures):
        """a trim sheet's baked maps made to repeat along their length, each written beside the bake's own file
        (<...>_trim.png: the bake's file, its cache and its kept passes are never touched)
        -> (the textures to ship, the facts, the checks)"""
        import numpy as np  # noqa: PLC0415

        out, steps, maps = dict(textures), {}, {}
        # the rows NO band lies on (above, below, between the gutters) take their nearest band's row: left black, a
        # low mip blended the top band's edge with black (card fczy)
        rows_v = sorted((b_["v0"], b_["v1"]) for b_ in self._trim_spec["bands"].values())
        for key, rel in sorted(textures.items()):
            path = rel if os.path.isabs(rel) else os.path.join(REPO, rel)
            if not os.path.isfile(path):
                continue
            img = bpy.data.images.load(path, check_existing=False)
            try:
                w, h = img.size
                px = np.empty(w * h * 4, np.float32)
                img.pixels.foreach_get(px)
            finally:
                bpy.data.images.remove(img)
            px = px.reshape(h, w, 4)
            if rows_v and not self._trim_spec.get("tile"):
                yc = (np.arange(h) + 0.5) / h
                on = np.zeros(h, bool)
                for v0_, v1_ in rows_v:
                    on |= (yc >= v0_) & (yc <= v1_)
                if on.any() and not on.all():
                    have = np.nonzero(on)[0]
                    near = have[np.clip(np.searchsorted(have, np.arange(h)), 0, len(have) - 1)]
                    left_ = have[np.clip(np.searchsorted(have, np.arange(h)) - 1, 0, len(have) - 1)]
                    near = np.where(np.abs(left_ - np.arange(h)) < np.abs(near - np.arange(h)), left_, near)
                    px = np.where(on[:, None, None], px, px[near])
            maps[key] = (path, w, h, px)
        # ONE decision for the whole sheet: when any map's two ends do not meet, EVERY map is faded the same way
        # (colour faded over roughness and normals left as baked would be one strip's colour on another's surface)
        both = bool(self._trim_spec.get("tile"))   # (a.tile: a square that repeats BOTH ways)
        if both:
            import rbx_tile  # noqa: PLC0415

            def worst(px_):
                st_ = rbx_tile.steps(px_)
                return max(st_.values(), key=lambda v_: (v_["share"], v_["step"]))
        else:
            worst = rbx_trim.tile_step
        faded = any(worst(px)["share"] > 0 for _p, _w, _h, px in maps.values())
        for key, (path, w, h, px) in maps.items():
            before = worst(px)
            made = (rbx_tile.tileable(px) if both else rbx_trim.tileable_u(px)) if faded else px
            if both and faded and key == "normal":   # (two normals blended are shorter than one)
                made = rbx_tile.unit_normals(made)
            made[..., 3] = 1.0
            after = worst(made)
            steps[key] = {"before": before["step"], "after": after["step"], "share": after["share"]}
            if both:
                steps[key]["ways"] = rbx_tile.steps(made)
            tile = path[:-4] + "_trim.png"
            new = bpy.data.images.new(f"{g}_{key}_trim", w, h, alpha=False)
            try:
                new.pixels.foreach_set(made.astype(np.float32).ravel())
                new.filepath_raw = tile
                new.file_format = "PNG"
                new.save()
            finally:
                bpy.data.images.remove(new)
            out[key] = _rel(tile)
        bad = {k: v for k, v in steps.items() if k == "color" and v["share"] > 0}
        if both:   # (a tile: its colour held both ways, by name)
            # (EVERY map: a roughness or a normal map that steps shows its line under any light - the review)
            fault = "; ".join(f_ for f_ in (rbx_tile.tile_problem(f"the tile's {k_} map", v_.get("ways", {}))
                                            for k_, v_ in sorted(steps.items())) if f_) or None
            checks = [rbx_validate._check("tile_seam", fault is None, {k: v["after"] for k, v in steps.items()},
                                          rbx_tile.TILE_BAR, fault or "")]
        else:
            checks = [None]
        checks[0] = checks[0] or rbx_validate._check(
            "trim_tile", not bad, {k: v["after"] for k, v in steps.items()}, rbx_trim.TILE_SEEN,
            f"the sheet's colour map still does not repeat along its length (a step of "
            f"{steps.get('color', {}).get('after', 0) * 255:.0f}/255 where its two ends meet): a band's pattern "
            "runs across the sheet's width - lay it to repeat within the sheet's own studs")
        # a fade makes the ENDS meet; it cannot make a pattern repeat - inside the faded eighth at each end a strip
        # of the finish lies over another strip of it. Said, so a band with structure across it is not trusted blind
        checks.append(rbx_validate._check(
            "trim_fade", not faded, "made to repeat by a cross-fade at each end" if faded else "repeats as baked",
            "a finish that repeats within the sheet's own studs",
            ("the baked tile did not repeat, so an eighth of it at each of its four edges was cross-faded into the "
             "tile half its size on: fine for a finish with no structure (worn paint, stone, rust, sand); one with "
             "joints or a pattern (bricks, planks, a grid) shows a ghost there - LOOK at the tile's colour map "
             "(<...>_color_trim.png)") if both else
            "the baked sheet did not repeat along its length, so an eighth of it at each end was cross-faded into "
            "the sheet half its width on: fine for a finish with no structure across it (worn paint, stone, rust); "
            "a band with joints or marks across it (plank ends, rivets) shows a ghost there - LOOK at the sheet's "
            "colour map (<...>_color_trim.png) before using that band", "warn"))
        return out, {"studs": self._trim_spec["studs"], "px": self.tex, "tile": steps, "faded": faded,
                     **({"noise_on_a_loop": True} if self._trim_spec.get("wrapped") else {})}, checks

    def _ways_check(self, objects, stage, only=None):
        """every named opening (or those in `only`) looked down on `objects` ([(object, the name to say)]):
        -> [words], one for each opening something stands in. stage: "parts" | "export" (kept in the facts)."""
        import numpy as np  # noqa: PLC0415
        from mathutils.bvhtree import BVHTree  # noqa: PLC0415

        if not self._ways:
            return []
        trees = []
        for obj, said in objects:
            try:
                me = obj.data
                if obj.type != "MESH" or not me.polygons:
                    continue
            except ReferenceError:   # (an object the build has already joined away)
                continue
            m = np.array(obj.matrix_world, np.float64)
            co = np.empty(len(me.vertices) * 3, np.float64)
            me.vertices.foreach_get("co", co)
            co = co.reshape(-1, 3) @ m[:3, :3].T + m[:3, 3]
            trees.append((BVHTree.FromPolygons([tuple(v) for v in co.tolist()],
                                               [tuple(p.vertices) for p in me.polygons]), said))
        out = []
        back = BL_FROM_RBX.inverted()
        for name, way in sorted(self._ways.items()):
            if only is not None and name not in only:
                continue
            stopped, first = 0, None
            bundle = rbx_through.rays(way["from"], way["to"], way["width"])
            for origin, direction, length in bundle:
                o_, d_ = BL_FROM_RBX @ Vector(origin), (BL_FROM_RBX.to_3x3() @ Vector(direction)).normalized()
                hit = None
                for tree, said in trees:
                    loc, _nor, _idx, dist = tree.ray_cast(o_, d_, length)
                    if loc is not None and (hit is None or dist < hit[0]):
                        hit = (dist, loc, said)
                if hit:
                    stopped += 1
                    if first is None or hit[0] < first[0]:
                        first = hit
            words = rbx_through.verdict(
                name, stopped, len(bundle),
                tuple(round(float(c), 3) for c in back @ first[1]) if first else None, first[2] if first else None)
            self._ways_seen.setdefault(name, {})[stage] = words
            if words:
                out.append(words)
        return out

    def _r6_wear_checks(self, obj, g):
        """an r6_wear group's final mesh against the standard -> [checks] (facts in design.r6_wear)"""
        on = (getattr(self, "_r6_wear", None) or {}).get(g)
        if not on:
            return []
        import numpy as np  # noqa: PLC0415
        import rbx_r6wear as W  # noqa: PLC0415

        me = obj.data
        co = np.empty(len(me.vertices) * 3, np.float64)
        me.vertices.foreach_get("co", co)
        to_rbx = np.array(BL_FROM_RBX.inverted() @ obj.matrix_world, np.float64)
        co = co.reshape(-1, 3) @ to_rbx[:3, :3].T + to_rbx[:3, 3]
        polys = [list(p.vertices) for p in me.polygons]
        f = W.judge(co, polys, on, samples=W.face_middles(co, polys))
        far = f["nearest"] is not None and f["nearest"] > 0.5
        self.design.setdefault("r6_wear", {})[g] = {k: v for k, v in f.items() if k != "ok"}
        why = {
            "r6_tris": (f["tris"], W.TRI_BUDGET, f"{g}: {f['tris']:,} triangles - an R6 clothing piece is at most "
                        f"{W.TRI_BUDGET:,} (Roblox's accessory budget): a quad loft (rbx_r6wear.shell) or a "
                        "retopology (kit/gen/retopo_part.py), never a decimated sculpt"),
            "r6_quads": (f["quad_share"], W.QUAD_BAR, f"{g}: {f['quad_share']:.0%} of its triangles in quads - "
                         "triangle soup shades in facets and slivers; loops round the block (rbx_r6wear.shell)"),
            "r6_closed": (f"{f['open_edges']} open, {f['pinched_edges']} pinched", "0 open, 0 pinched",
                          f"{g}: not watertight ({f['open_edges']} open edges, {f['pinched_edges']} shared by three "
                          "or more faces) - Roblox: 'watertight without exposed holes or backfaces'"),
            "r6_clearance": (f["nearest"], W.CORNER, f"{g}: stands {f['nearest']} studs from the {on} block at its "
                             "nearest" + (" - not in the R6 rig's frame (the feet at y = 0, Asset(ground=False))"
                                          if far else f" ({f['inside']} of {f['points']} points INSIDE it): the "
                             f"block pokes through when it moves - its faces {W.CLEARANCE} studs off, its corners "
                             f"no nearer than {W.CORNER}")),
        }
        out = []
        for name_, ok_ in f["ok"].items():
            if name_ == "r6_clearance":
                ok_ = ok_ and not far
            val_, lim_, fix_ = why[name_]
            out.append(rbx_validate._check(name_, ok_, val_, lim_, fix_))
        return out

    GEN_QUAD_BAR = 0.8      # of an imported part's triangles in good quads (rbx_quads): a retopology, not soup

    GEN_TOPO_MIN = 1000     # triangles: a smaller imported piece is not judged (a bolt, a card)

    def _generated_topology(self, g):
        """A GENERATED part on a GAME mesh is retopologised (the hybrid route, LIMITATIONS_FIXES_V4 3D-X: kit/gen/
        retopo_part.py): its triangles pair into quads (rbx_quads) - not the soup a generator or a plain decimate
        leaves (slivers, smooth shading smeared across them, no loops round the form; the Hero outfit: 100%
        triangles). A master is not judged (kit optimize makes its game mesh), nor a part's high. An ERROR on the
        high-and-low route (Asset(low=...): where the hybrid route builds), a warning elsewhere -> [checks]"""
        if self.stage == "master":
            return []
        out = []
        for r_ in self.design.get("imported") or []:
            topo_ = r_.get("topology")
            if r_.get("group") != g or r_.get("role") == "high" or not topo_ \
                    or topo_["triangles"] < self.GEN_TOPO_MIN:
                continue
            ok_ = topo_["quad_share"] >= self.GEN_QUAD_BAR
            out.append(rbx_validate._check(
                "generated_topology", ok_, topo_["quad_share"], self.GEN_QUAD_BAR,
                f"{g}: the imported part {r_['part']} ({topo_['triangles']:,} triangles) is triangle soup - "
                f"{topo_['quad_share']:.0%} of it pairs into quads: retopologise it (kit/gen/retopo_part.py: "
                "Instant Meshes quads, its colour baked across) and give its dense surface as its high "
                "(a.import_mesh(low, high=...))", "error" if self.low_budget else "warn"))
        return out

    def _seam_check(self, obj, g, textures):
        """THE MAP ACROSS ITS SEAMS (rbx_seams): every edge the unwrap cut on a SMOOTH run of surface lies in two
        places of the colour map - after the bake both must show the same colour, or the model shows a line there.
        -> (facts or None, checks)"""
        import numpy as np  # noqa: PLC0415

        color = (textures or {}).get("color") if isinstance(textures, dict) else None
        me = obj.data
        if not color or not me.uv_layers or not me.polygons:
            return None, []
        path = color if os.path.isabs(color) else os.path.join(REPO, color)
        if not os.path.isfile(path):
            return None, []

        def load(key):   # (a baked map's pixels (h, w, 4), row 0 at v = 0, or None)
            rel = (textures or {}).get(key)
            if not rel:
                return None
            full = rel if os.path.isabs(rel) else os.path.join(REPO, rel)
            if not os.path.isfile(full):
                return None
            try:
                im = bpy.data.images.load(full, check_existing=False)
            except RuntimeError:
                return None
            try:
                im.colorspace_settings.name = "Non-Color"
                w_, h_ = im.size
                buf = np.empty(w_ * h_ * 4, np.float32)
                if w_ and h_:
                    im.pixels.foreach_get(buf)
            finally:
                bpy.data.images.remove(im)
            return buf.reshape(h_, w_, 4) if (w_ and h_) else None
        me.calc_loop_triangles()
        nt = len(me.loop_triangles)
        uv = np.empty(len(me.loops) * 2, np.float64)
        me.uv_layers.active.data.foreach_get("uv", uv)
        tri, tv = np.empty(nt * 3, np.int64), np.empty(nt * 3, np.int64)
        me.loop_triangles.foreach_get("loops", tri)
        me.loop_triangles.foreach_get("vertices", tv)
        tri, tv = tri.reshape(-1, 3), tv.reshape(-1, 3)
        co = np.empty(len(me.vertices) * 3, np.float64)
        me.vertices.foreach_get("co", co)
        co = co.reshape(-1, 3)
        seams = rbx_seams.seam_edges(tv, uv.reshape(-1, 2)[tri])
        if not len(seams["a"]):
            return {"edges": 0, "share": 0.0}, []
        try:   # (a warning's check never stops a build: a map that cannot be read is simply not judged)
            img = bpy.data.images.load(path, check_existing=False)
        except RuntimeError:
            return None, []
        try:
            w, h = img.size
            px = np.empty(w * h * 4, np.float32)
            if w and h:
                img.pixels.foreach_get(px)
        finally:
            bpy.data.images.remove(img)
        if not (w and h):
            return None, []
        # which seams run over SMOOTH surface: the two faces turn under 30 degrees - or the mesh itself shades the
        # edge smooth (both faces smooth-shaded, the edge not marked sharp: a coarse cylinder's lengthwise seams)
        keep = rbx_seams.smooth(seams, co[tv])
        tp = np.empty(nt, np.int64)
        me.loop_triangles.foreach_get("polygon_index", tp)
        soft = np.empty(len(me.polygons), bool)
        me.polygons.foreach_get("use_smooth", soft)
        ev = np.empty(len(me.edges) * 2, np.int64)
        me.edges.foreach_get("vertices", ev)
        hard = np.empty(len(me.edges), bool)
        me.edges.foreach_get("use_edge_sharp", hard)
        ev = np.sort(ev.reshape(-1, 2), axis=1)
        marked = set(map(tuple, ev[hard].tolist()))
        shaded = soft[tp[seams["tris"][:, 0]]] & soft[tp[seams["tris"][:, 1]]]
        shaded &= np.array([tuple(v) not in marked for v in seams["verts"].tolist()], bool)
        col = px.reshape(h, w, 4)
        cut_ = col[..., 3] if float(col[..., 3].min()) < 0.5 else None   # (a cut-out's alpha: its holes not read)
        m = rbx_seams.measure(col, seams, keep | shaded, alpha=cut_)
        # the ROUGHNESS map and the NORMAL map across the same seams (card 7cka): roughness as it is; a normal by
        # its WORLD direction - each side's own tangent frame (from its triangle's corners and their map places)
        rough_ = load("rough")
        if rough_ is not None:
            m["rough"] = {k_: v_ for k_, v_ in rbx_seams.measure(
                rough_[..., :1].repeat(3, axis=2), seams, keep | shaded, seen=rbx_seams.SEEN_ROUGH, alpha=cut_).items()
                if k_ in ("edges", "share", "floor", "beyond", "p95")}
        nmap_ = load("normal")
        if nmap_ is not None:
            uvt = uv.reshape(-1, 2)[tri]
            p_ = co[tv]
            d1, d2 = p_[:, 1] - p_[:, 0], p_[:, 2] - p_[:, 0]
            e1, e2 = uvt[:, 1] - uvt[:, 0], uvt[:, 2] - uvt[:, 0]
            det = e1[:, 0] * e2[:, 1] - e1[:, 1] * e2[:, 0]
            det = np.where(np.abs(det) > 1e-20, det, 1e-20)
            tan_ = (d1 * e2[:, 1:2] - d2 * e1[:, 1:2]) / det[:, None]
            bit_ = (d2 * e1[:, 0:1] - d1 * e2[:, 0:1]) / det[:, None]
            for v_ in (tan_, bit_):
                v_ /= np.maximum(np.linalg.norm(v_, axis=1, keepdims=True), 1e-20)
            # the SHADING normal along the edge (the mesh's own corner normals at its two ends, lerped): on a seam the
            # mesh shades smooth, both sides share it - a face normal there turned every coarse cylinder's seam into
            # a 30 degree "step" (the topology fixture's flat drum: 100%)
            cnr = np.empty(len(me.loops) * 3, np.float64)
            me.corner_normals.foreach_get("vector", cnr)
            cnr = cnr.reshape(-1, 3)

            def ends(tris_):   # (each side triangle's corner normals at the seam edge's two ends)
                tv_, tl_ = tv[tris_], tri[tris_]
                e0 = (tv_ == seams["verts"][:, :1]).argmax(axis=1)
                e1 = (tv_ == seams["verts"][:, 1:2]).argmax(axis=1)
                r_ = np.arange(len(tris_))
                return cnr[tl_[r_, e0]], cnr[tl_[r_, e1]]
            side_tri = {"a": seams["tris"][:, 0], "b": seams["tris"][:, 1]}
            side_n = {k_: ends(v_) for k_, v_ in side_tri.items()}

            def world(values, side, edges, tt):
                t_ = side_tri[side][edges]
                n0, n1 = side_n[side][0][edges], side_n[side][1][edges]
                nrm_ = n0 * (1 - tt[:, None]) + n1 * tt[:, None]
                nrm_ /= np.maximum(np.linalg.norm(nrm_, axis=1, keepdims=True), 1e-20)
                tg = tan_[t_] - nrm_ * (tan_[t_] * nrm_).sum(axis=1, keepdims=True)   # (Gram-Schmidt on the normal)
                tg /= np.maximum(np.linalg.norm(tg, axis=1, keepdims=True), 1e-20)
                bt = bit_[t_] - nrm_ * (bit_[t_] * nrm_).sum(axis=1, keepdims=True)
                bt /= np.maximum(np.linalg.norm(bt, axis=1, keepdims=True), 1e-20)
                v = values * 2.0 - 1.0
                out = v[:, :1] * tg + v[:, 1:2] * bt + v[:, 2:3] * nrm_
                return out / np.maximum(np.linalg.norm(out, axis=1, keepdims=True), 1e-12)
            # (judged only where the mesh SHADES the edge smooth: a hard edge shows its turn whatever the map holds)
            m["normal"] = {k_: v_ for k_, v_ in rbx_seams.measure(
                nmap_, seams, shaded, seen=rbx_seams.SEEN_NORMAL, alpha=cut_, to_world=world).items()
                if k_ in ("edges", "share", "floor", "beyond", "p95")}
        m["cut_edges"], m["crowded"] = int(len(seams["a"])), seams["crowded"]
        m["judged"] = round(m["length_px"] / m["of_px"], 3) if m["of_px"] else 0.0   # (of the seams' length)
        where = []
        to_rbx = np.array(BL_FROM_RBX.inverted() @ obj.matrix_world, np.float64)
        for va, vb, step in m.pop("worst"):   # (where the worst steps are, in the model's frame: studs)
            mid = (co[va] + co[vb]) / 2 @ to_rbx[:3, :3].T + to_rbx[:3, 3]
            where.append({"at": [round(float(x), 2) for x in mid], "step": round(step * 255)})
        m["worst"] = where
        checks = []
        if m["edges"]:
            said = "; ".join(f"a step of {w_['step']}/255 at {tuple(w_['at'])}" for w_ in where[:3])
            others_ = [f"the {k_} map {m[k_]['beyond']:.0%} beyond its floor" for k_ in ("normal", "rough")
                       if m.get(k_, {}).get("beyond", 0) > rbx_seams.SHARE_BAR]
            worst_ = max([m["beyond"]] + [m[k_]["beyond"] for k_ in ("normal", "rough") if k_ in m])
            checks.append(rbx_validate._check(
                "seams", worst_ <= rbx_seams.SHARE_BAR, round(worst_, 4), rbx_seams.SHARE_BAR,
                f"{g}: the colour map does not meet itself across {m['share']:.0%} of its seams on smooth surface "
                f"({m['seen_px']:.0f} of {m['length_px']:.0f} texels; the same reading with no seam in it shows "
                f"{m['floor']:.0%}; {said})" + (f"; {', '.join(others_)}" if others_ else "") + ": the model shows "
                "a line there. A texture laid by its place in the map and not in space (a new piece's noise and "
                "patterns are on the model: noise_3d, pattern_axis), a picture projected from one side, or a seam "
                "cut across an open face - move the seam to an edge or under another part", "warn"))
        return m, checks

    def _batch_checks(self):
        """WHAT THE MODEL COSTS TO DRAW, PAST ITS TRIANGLES (rbx_batch), read off the parts before they are joined:
        its draws (a group each; which move, which are seen through, which are solid and never move apart) and
        the see-through layers a line of sight crosses, from its six sides -> [checks]; the numbers into
        facts.batch"""
        import numpy as np  # noqa: PLC0415
        import rbx_batch  # noqa: PLC0415
        from mathutils.bvhtree import BVHTree  # noqa: PLC0415

        glass = {v_["mat"] for v_ in self.mats.values()
                 if float(1.0 if v_.get("alpha") is None else v_["alpha"]) < 1.0}   # (0 is see-through too)

        def clear(o):
            return o.name.split("~")[0] in self._cutouts or any(m_ in glass for m_ in o.data.materials)

        def blended(o):
            """drawn OVER what is behind it: glass and a fade. A hard cut-out is not - it is sorted by depth and
            drawn once (it is the fix this check names)"""
            soft = (self._cutouts.get(o.name.split("~")[0]) or {}).get("soft")
            return bool(soft) or any(m_ in glass for m_ in o.data.materials)

        both = set(self.design.get("two_sided") or [])
        order = []
        for _o, g in self.parts:
            if g not in order:
                order.append(g)
        shards_ = {g_ for f_ in self._fractures.values() for g_ in f_["groups"]}
        groups = [{"name": g,   # (a FIXED joint is a weld: it never moves. Pieces fly apart: each its own draw)
                   "moves": (g in self.joints and self.joints[g].get("kind") != "fixed") or g in shards_,
                   "see_through": any(clear(o) for o, gg in self.parts if gg == g)} for g in order]
        found = rbx_batch.draws(groups)
        verts, polys, base, every, owner = [], [], 0, [], []
        for o, _g in self.parts:
            if o.type != "MESH" or not len(o.data.polygons):
                continue
            mw = o.matrix_world
            world = [mw @ v.co for v in o.data.vertices]
            every += world
            if blended(o):
                owner += [o.name.split("~")[0]] * len(o.data.polygons)
            if blended(o):
                verts += world
                polys += [tuple(i + base for i in p_.vertices) for p_ in o.data.polygons]
                base += len(world)
        seen = {"rays": 0, "mean": 0.0, "p95": 0.0, "most": 0}
        if polys and every:
            tree = BVHTree.FromPolygons(verts, polys)
            pts = np.array([tuple(v) for v in every], np.float64)
            lo, hi = pts.min(axis=0), pts.max(axis=0)
            eps = 1e-5 * float((hi - lo).max() or 1.0)
            counts = []
            for axis in range(3):
                for sign in (1, -1):
                    starts, d, reach = rbx_batch.grid(lo, hi, axis, sign)
                    dv = Vector(d)
                    for s in starts:
                        n, pos, left = 0, Vector(s), reach
                        while left > 0 and n < 64:
                            hit = tree.ray_cast(pos, dv, left)
                            if hit[0] is None:
                                break
                            # (a face is drawn when it FACES the eye - its back is culled - unless its part
                            # was given a back, a.two_sided)
                            if hit[1].dot(dv) < 0 or owner[hit[2]] in both:
                                n += 1
                            step = hit[3] + eps
                            pos, left = pos + dv * step, left - step
                        counts.append(n)
            seen = rbx_batch.layers(counts)
        self._batch = {"draws": found["draws"], "moving": found["moving"], "see_through": found["see_through"],
                       "solid": found["solid"], "layers": seen}
        fault_d, fault_o = rbx_batch.draw_problem(found), rbx_batch.overdraw_problem(seen)
        return [rbx_critic._check("draw_calls", fault_d is None,
                                  f"{found['draws']} draws ({len(found['solid'])} solid and unmoving)",
                                  f"<= {rbx_batch.DRAWS_BAR} solid groups that never move apart", fault_d or "",
                                  "warn"),
                rbx_critic._check("overdraw", fault_o is None,
                                  f"{seen['p95']:g} see-through layers at the 95th percentile ({seen['most']} at most)"
                                  if seen["rays"] else "nothing see-through",
                                  f"<= {rbx_batch.LAYERS_BAR:g} layers", fault_o or "", "warn")]

    def _collision_cells(self, obj):
        """the group's exported mesh on a grid of cells, in the model's frame (studs, Y up)
        -> (solid, hull, studs a cell per axis, size)"""
        import numpy as np  # noqa: PLC0415
        from mathutils.bvhtree import BVHTree  # noqa: PLC0415

        me = obj.data
        m = np.array(BL_FROM_RBX.inverted() @ obj.matrix_world, np.float64)
        co = np.empty(len(me.vertices) * 3, np.float64)
        me.vertices.foreach_get("co", co)
        co = co.reshape(-1, 3) @ m[:3, :3].T + m[:3, 3]
        flip = -1.0 if np.linalg.det(m[:3, :3]) < 0 else 1.0               # (a mirrored frame turns the normals)
        tree = BVHTree.FromPolygons([tuple(v) for v in co.tolist()], [tuple(p.vertices) for p in me.polygons])
        lo, hi = co.min(axis=0), co.max(axis=0)
        _pitch, shape, pts = rbx_fidelity.grid(lo, hi)
        step = np.maximum(hi - lo, 1e-9) / np.asarray(shape, float)
        # a ray down every column of cells, along each of the three axes: every face it crosses is counted IN or
        # OUT (the winding number - a cell inside two parts that overlap is inside, which the nearest face alone
        # got wrong); a cell is solid when a face lies in it, or two of the three axes say it is inside
        votes = np.zeros(shape, np.int8)
        on = np.zeros(shape, bool)
        eps = 1e-5
        for axis in range(3):
            (u, v), (nu, nv) = rbx_fidelity.columns(shape, axis)
            d = [0.0, 0.0, 0.0]
            d[axis] = 1.0
            length = float(hi[axis] - lo[axis])
            for i in range(nu):
                for j in range(nv):
                    o = [0.0, 0.0, 0.0]
                    o[u] = float(lo[u] + (i + 0.5) * step[u])
                    o[v] = float(lo[v] + (j + 0.5) * step[v])
                    o[axis] = float(lo[axis]) - eps
                    hits, travelled = [], 0.0
                    while len(hits) < 4096:
                        loc, nor, _idx, dist = tree.ray_cast(o, d, length - travelled + 3 * eps)
                        if loc is None:
                            break
                        travelled += dist
                        s = flip * nor[axis]
                        if abs(s) > 1e-9:   # (a face seen edge-on is neither in nor out)
                            hits.append((travelled - eps, 1 if s < 0 else -1))
                        travelled += eps
                        o[axis] = float(lo[axis]) - eps + travelled
                    if not hits:
                        continue
                    inside, face = rbx_fidelity.fill_column(shape[axis], 0.0, float(step[axis]), hits)
                    idx = [slice(None)] * 3
                    idx[u], idx[v] = i, j
                    votes[tuple(idx)] += inside
                    on[tuple(idx)] |= face
        solid = on | (votes >= 2)
        hull = rbx_fidelity.in_hull(co, pts).reshape(shape)
        return solid, hull, step, (hi - lo)

    def _lod_cache_dir(self):
        """where level-of-detail answers are kept between builds (build/cache/lod), or None: --rebake or
        KIT_BAKE_CACHE=0 asks everything again"""
        return None if self.rebake else os.path.join(BUILD, "cache", "lod")

    def _fidelity_of(self, obj, g):
        """the collision shape and the level of detail of ONE exported group: chosen by rule, or as declared and
        held against the rule -> (what goes into the manifest, the checks)"""
        import rbx_optimize  # noqa: PLC0415

        checks = []
        solid, hull, step, size = self._collision_cells(obj)
        m = rbx_fidelity.measure(solid, hull, step)
        chosen, why = rbx_fidelity.choose(m, [float(v) for v in size])
        said = self._collision_said.get(g)
        out = {"collision": said or chosen, "collision_why": why if not said else f"declared (the rule: {chosen})",
               "gap_box": m["gap_box"], "gap_hull": m["gap_hull"], "doorway": bool(m["body_hull"])}
        wrong = rbx_fidelity.judge(said, m, [float(v) for v in size]) if said else None
        if wrong:
            level, what, fix = wrong
            checks.append(rbx_validate._check("collision", False, said, chosen, f"{g}: {what}. {fix}", level))
        # the level of detail: both of Roblox's levels simulated (once a group), the move counted in pixels
        lod = self._lod.get(g)
        if lod is None:   # (kept between builds by the mesh's own key: the same mesh is never simulated twice)
            lod, kept_ = rbx_optimize.lod_preview_kept(obj, getattr(self, "mm_per_stud", None), self._lod_cache_dir())
            self._lod_kept = getattr(self, "_lod_kept", 0) + (1 if kept_ else 0)
        self._lod[g] = lod
        k = getattr(self, "mm_per_stud", None) or 1.0
        moves = {lvl: float(lod[lvl]["p95_mm"]) / k for lvl in ("lod1", "lod2")}
        rule, rwhy, px = rbx_fidelity.render_choice(moves, rbx_optimize.tris(obj))
        rsaid = self._detail_said.get(g)
        out.update({"render": rsaid or rule, "render_why": rwhy if not rsaid else f"declared (the rule: {rule})",
                    "render_px": px})
        if rsaid and rsaid != "Precise" and rule == "Precise":
            checks.append(rbx_validate._check(
                "render_detail", False, rsaid, rule, f"{g}: declared {rsaid}, but {rwhy}. Leave it to the rule, or "
                "keep it for a mesh never seen from afar", "warn"))
        return out, checks

    def _openings_check(self):
        """the parts that are not closed solids, each with WHAT is open on it (rbx_repair.said) and what closes
        that - where the `manifold` gate only counts edges. None when every part is closed, or the asset said
        require_manifold=False."""
        if not self._open_parts or not self.limits.get("require_manifold", True):
            return None
        copies = {c.name for cs in self._copies.values() for c in cs}
        rows = [f"{n}: {said}" for n, said in sorted(self._open_parts.items()) if n not in copies]
        if not rows:
            return None
        return rbx_critic._check(
            "openings", False, rows[:6], "every part a closed solid",
            'a seam and a flat hole: a.repair("<part>") welds and caps them; an open rim that is not flat: build '
            'its missing faces; the border of a surface with no thickness: a.two_sided("<part>") gives it its '
            "back (a leaf, a card, a cloth's hem), or model it as a solid (a.box, a.cage, a.sweep); a slit: give "
            "both its sides the same points - or "
            "Asset(require_manifold=False) with a comment saying why", "error")

    def _uv_check(self, obj, tex):
        """a baked group's map CHECKED for what its density does not show (rbx_uvcheck): faces lying on each
        other by accident (one shows the other's paint; a copy laid on its original is meant, and not counted)
        and texels pulled long over the surface (a pattern that reads as streaks) -> (facts, [checks]); (None,
        []) for a mesh with no map."""
        import numpy as np  # noqa: PLC0415

        me = obj.data
        if not me.uv_layers or not me.polygons:
            return None, []
        me.calc_loop_triangles()
        nt = len(me.loop_triangles)
        uv = np.empty(len(me.loops) * 2, np.float64)
        me.uv_layers.active.data.foreach_get("uv", uv)
        uv = uv.reshape(-1, 2)
        start, total = np.empty(len(me.polygons), np.int64), np.empty(len(me.polygons), np.int64)
        me.polygons.foreach_get("loop_start", start)
        me.polygons.foreach_get("loop_total", total)
        tri, tv, tp = np.empty(nt * 3, np.int64), np.empty(nt * 3, np.int64), np.empty(nt, np.int64)
        me.loop_triangles.foreach_get("loops", tri)
        me.loop_triangles.foreach_get("vertices", tv)
        me.loop_triangles.foreach_get("polygon_index", tp)
        tri = tri.reshape(-1, 3)
        co = np.empty(len(me.vertices) * 3, np.float64)
        me.vertices.foreach_get("co", co)
        m = np.array(obj.matrix_world, np.float64)
        co = co.reshape(-1, 3) @ m[:3, :3].T + m[:3, 3]
        tv = tv.reshape(-1, 3)
        names, attr = obj.get("kit_parts"), me.attributes.get("kit_part")
        ids = None
        if attr is not None and len(attr.data) == len(me.polygons):
            ids = np.empty(len(me.polygons), np.int32)
            attr.data.foreach_get("value", ids)
        # the copies the unwrap ITSELF laid on their original's place (the route that unwraps by part: its record,
        # obj["kit_copies"] = [copy, original, ...]): left off the grid. Nothing else is taken for a copy - two
        # faces on the very same place are an accident like any other two
        laid = {int(x) for x in list(obj.get("kit_copies") or [])[0::2]} | \
            {int(x) for x in self._uv_copies.get(obj.name) or []}
        meant = np.isin(ids, sorted(laid)) if ids is not None and laid else None
        # (twice the map's side on every map, 4096 too: counted in bands it costs ~30 MB - the whole 8192 grid at once
        #  was 1.6 GB, so a hero map was checked at its own size, the coarsest of all: card b7qe)
        ov = rbx_uvcheck.overlap(uv, start, total, tri, tp, res=int(min(max(2 * int(tex), 512), 8192)), meant=meant)
        st = rbx_uvcheck.stretch(uv[tri], co[tv])
        where = []
        if ov["polys"] and names and ids is not None:
            hit = np.bincount(ids[ov["mask"]], minlength=len(names))
            where = [str(names[i]) for i in np.argsort(-hit)[:3] if hit[i] and i < len(names)]
        facts = {"overlap": round(ov["share"], 5), "overlap_texels": ov["texels"], "overlap_faces": ov["polys"],
                 "stacked": ov["stacked"], "overlap_at": [list(a) for a in ov["at"][:3]], "overlap_parts": where,
                 "stretch_p50": st["p50"], "stretch_p90": st["p90"], "stretched": st["share"],
                 "crushed": st["crushed"], "stretch_at": [list(a) for a in st["at"][:3]]}
        spots = ", ".join(f"({u}, {v})" for u, v, _d in ov["at"][:3])
        checks = [rbx_validate._check(
            "uv_overlap", ov["share"] <= rbx_uvcheck.OVERLAP_BAR,
            f"{ov['share'] * 100:.2f}% of the map is painted twice ({ov['texels']} texels, {ov['polys']} faces)"
            + (f" - on {', '.join(where)}" if where else ""), f"<= {rbx_uvcheck.OVERLAP_BAR * 100:.1f}%",
            f"faces lie ON each other on the map (most at u, v {spots}): one of them shows the other's paint. "
            "Open the group's colour map there; the part named needs a place of its own - a group of its own "
            "unwraps it afresh, a hand-given uvs= must not overlap; on a game version the collapse folded the "
            "map: a higher budget, or kit optimize again")]   # (an ERROR since 2026-11-17: his limitations review)
        streak = ", ".join(f"({u}, {v}) x{r}" for u, v, r in st["at"][:3])
        checks.append(rbx_validate._check(
            "uv_stretch", st["share"] <= rbx_uvcheck.STRETCH_BAR and st["crushed"] <= rbx_uvcheck.CRUSHED_BAR,
            f"{st['share'] * 100:.1f}% of the surface has texels over {rbx_uvcheck.STRETCHED:g}x longer than "
            f"wide ({st['crushed'] * 100:.2f}% has no room on the map at all); the middle face {st['p50']}x, "
            f"nine in ten under {st['p90']}x", f"<= {rbx_uvcheck.STRETCH_BAR * 100:.0f}% stretched, "
            f"<= {rbx_uvcheck.CRUSHED_BAR * 100:.1f}% crushed",
            f"texels lie long over the surface (worst at u, v {streak}): that way the map is so many times "
            "coarser than its density says - sharp one way, blurred the other. That part needs more seams (a "
            "group of its own unwraps it afresh), or a strip its own uvs="))   # (an ERROR since 2026-11-17)
        return facts, checks

    def _emit(self, name, bm, mat, group, pos, rot):
        if name in self._copies or any(o.name == name for o, _ in self.parts):
            raise ValueError(f'part name "{name}" is used twice — names must be unique (they appear in the gates)')
        many = 2 ** len(self._mirrors)
        for block in self._repeats:
            many *= len(block["places"])
        if many > rbx_repeat.MAX_COPIES:   # (said before anything of the part exists)
            raise ValueError(f'part "{name}": {many} copies (repeat blocks times mirrors) - at most '
                             f"{rbx_repeat.MAX_COPIES} of one part")
        local = self._frames[-1] @ _local(pos, rot)
        mesh = bpy.data.meshes.new(name)
        bm.to_mesh(mesh)
        bm.free()
        brep = self._brep_normals(mesh)
        obj = bpy.data.objects.new(name, mesh)
        if brep:
            obj["kit_brep_normals"] = 1
        obj["kit_bevel"] = float(getattr(self, "_last_bevel", 0.0) or 0.0)
        self._last_bevel = 0.0
        self.collection.objects.link(obj)
        obj.data.materials.append(self._mat(mat))
        obj.matrix_world = BL_FROM_RBX @ local
        if self._internal_starts:
            obj["kit_internal"] = 1  # made inside `with a.internal():` (its mirrored copies too, below)
        self.parts.append((obj, group))
        self._copies[name] = []
        # THE COPIES. a.repeat: every active block's placements, an inner block inside each of an outer one's (a
        # row in a ring: every pair), each copy with its own small difference about the part's own centre when the
        # block varies. Then every combination of the active mirror axes (X -> 1 copy, X+Z -> 3 copies), of all
        # of them. The first is the part itself, where its script put it.
        reps = [(Matrix.Identity(4), Matrix.Identity(4))]
        if self._repeats:
            # (a part made twice - its detailed version "X~high" and its game version "X" - gets the SAME copies:
            # one name for the draws, one centre to differ about; the game copy is baked from its own detailed one)
            base = name.replace("~high", "")
            if base not in self._vary_mid:
                cs = [v.co for v in mesh.vertices]
                self._vary_mid[base] = (
                    Vector((min(c[0] for c in cs), min(c[1] for c in cs), min(c[2] for c in cs)))
                    + Vector((max(c[0] for c in cs), max(c[1] for c in cs), max(c[2] for c in cs)))) / 2 if cs \
                    else Vector((0, 0, 0))
            mid = self._vary_mid[base]
            for depth, block in enumerate(self._repeats):
                # (a difference of its own for EVERY copy this block makes - one draw per copy of the outer
                # blocks times its own places: the same three differences row after row read as a pattern)
                n_ = len(block["places"])
                pivot, lift = mid, None
                if block.get("moves_first"):
                    # (a scattered piece differs about its FOOT - the origin it was modelled at - and shifts only
                    # along the surface: a bigger stone still stands on it, none floats or sinks)
                    own_frame = local.inverted() @ block["frame"]
                    pivot = own_frame @ Vector((0, 0, 0))
                    lift = (own_frame.to_3x3() @ Vector((0, 1, 0))).normalized()
                own = []
                for v in rbx_repeat.varied(len(reps) * n_, block["vary"], f"{self.name}/{base}/{depth}"):
                    m_ = Matrix(v.tolist())
                    if lift is not None:
                        shift_ = m_.to_translation()
                        m_.translation = shift_ - lift * shift_.dot(lift)
                    own.append(Matrix.Translation(pivot) @ m_ @ Matrix.Translation(-pivot))
                reps = [(t0 @ t1, v0 @ own[i_ * n_ + j_]) for i_, (t0, v0) in enumerate(reps)
                        for j_, t1 in enumerate(block["places"])]
            if base == name:
                self._repeat_facts[name] = {"copies": len(reps), "how": [f'{b["kind"]} x{len(b["places"])}'
                                                                         for b in self._repeats]}
        flips = [Matrix.Identity(4)]
        for axis in self._mirrors:
            flip = Matrix.Diagonal(Vector((-1 if axis == "X" else 1, -1 if axis == "Y" else 1, -1 if axis == "Z" else 1, 1)))
            flips += [flip @ c for c in flips]
        # (a part with no repeat gets `flip @ local` to the bit, as before a.repeat: a mirrored twin's vertices -
        # and with them its mesh signature and bake key - must not move by a rounding. A block's placements are
        # already in the model's frame: outside the part's own frame, inside the mirrors)
        if self._repeats:
            combos = [flip @ (t_ @ local @ v_) for flip in flips for t_, v_ in reps]
        else:
            combos = [flip @ local for flip in flips]
        unplace = local.inverted()
        if any(b.get("moves_first") for b in self._repeats):
            # (a.scatter: the part itself is the first PIECE - on the surface, not where it was modelled. It is
            # kept as a copy of the part AS MODELLED, like every other piece: a.zone and the deforms read that)
            obj.matrix_world = BL_FROM_RBX @ combos[0]
            self._copy_place[name] = combos[0] @ unplace
            self._placed.add(name)
        for k, whole in enumerate(combos[1:], 1):
            data = mesh.copy()
            data.transform(BL_FROM_RBX @ whole)
            if whole.determinant() < 0:  # an odd number of mirrors turns the mesh inside out; flip it back
                data.flip_normals()
            twin = bpy.data.objects.new(f"{name}~m{k}", data)
            if self._internal_starts:
                twin["kit_internal"] = 1
            if brep:   # (its corners' B-rep normals carried over and mirrored: Mesh.transform / flip_normals leave
                # custom normals wrong - 7.75 degrees off on a coarse ellipsoid, the review of rework 6ebz)
                if self._twin_normals(mesh, data, BL_FROM_RBX @ whole):
                    twin["kit_brep_normals"] = 1
            self.collection.objects.link(twin)
            self.parts.append((twin, group))
            self._copies[name].append(twin)
            self._copy_place[twin.name] = whole @ unplace
        if self._floater_group is not None:
            moved = {obj, *self._copies[name]}
            if self.stage == "master":
                # a MASTER keeps its detail as REAL geometry in the group it decorates (fidelity first: baked away,
                # a rivet or an emblem is only a picture on a flat face); tagged, so the game version bakes it again
                for o in moved:
                    o["kit_floater_onto"] = self._floater_group
                self.parts = [(o, self._floater_group if o in moved else g) for o, g in self.parts]
            else:
                self.parts = [(o, g) for o, g in self.parts if o not in moved]
                self._floater_parts += [(o, self._floater_group) for o in moved]
        return obj

    @staticmethod
    def _brep_normals(mesh):
        """a CAD high's face-corner layer kit_brep_n (cad(): the B-rep's own normals) -> its custom split normals,
        every face smooth (the corners decide: a real edge has a normal each side, a curved face one smooth field);
        the layer removed -> True when set"""
        at = mesh.attributes.get("kit_brep_n")
        if at is None:
            return False
        try:
            import numpy as np  # noqa: PLC0415

            if at.domain != "CORNER" or not len(mesh.loops):
                return False
            n = np.empty(len(mesh.loops) * 3, np.float32)
            at.data.foreach_get("vector", n)
            n = n.reshape(-1, 3)
            ln = np.linalg.norm(n, axis=1)
            if not (ln > 0.5).all():   # (a corner a clean-up made with no normal of its own: the mesh's shading)
                return False
            mesh.polygons.foreach_set("use_smooth", [True] * len(mesh.polygons))
            mesh.normals_split_custom_set((n / ln[:, None]).tolist())
            return True
        finally:
            if mesh.attributes.get("kit_brep_n") is not None:
                mesh.attributes.remove(mesh.attributes["kit_brep_n"])

    @staticmethod
    def _twin_normals(src, dst, m):
        """a mirrored twin (dst: src copied, transformed by m and flipped back) of a mesh with B-rep normals: each
        corner takes the normal of src's same polygon's corner at the same vertex, turned by m's inverse transpose;
        anything that does not match: the mesh's own normals (zero vectors) -> True when the B-rep normals are set"""
        import numpy as np  # noqa: PLC0415

        n = len(src.loops)
        if not n or n != len(dst.loops) or len(src.polygons) != len(dst.polygons):
            return False
        sn = np.empty(n * 3, np.float32)
        src.corner_normals.foreach_get("vector", sn)
        sn = sn.reshape(-1, 3)
        sv, dv = np.empty(n, np.int64), np.empty(n, np.int64)
        src.loops.foreach_get("vertex_index", sv)
        dst.loops.foreach_get("vertex_index", dv)
        out = np.zeros((n, 3), np.float32)
        try:
            for ps, pd in zip(src.polygons, dst.polygons):
                at = {int(sv[k]): k for k in range(ps.loop_start, ps.loop_start + ps.loop_total)}
                for k in range(pd.loop_start, pd.loop_start + pd.loop_total):
                    out[k] = sn[at[int(dv[k])]]
        except KeyError:
            dst.normals_split_custom_set([(0.0, 0.0, 0.0)] * n)
            return False
        nm = np.array(m.to_3x3().inverted().transposed(), np.float32)
        out = out @ nm.T
        out /= np.linalg.norm(out, axis=1, keepdims=True) + 1e-12
        dst.polygons.foreach_set("use_smooth", [True] * len(dst.polygons))
        dst.normals_split_custom_set(out.tolist())
        return True

    @staticmethod
    def _smooth_pieces(objs):
        """every piece WITHOUT the B-rep's own normals wound outward and smoothed by angle (30 degrees) on its own,
        before a join that keeps the others' (a floater made as a raw mesh - rbx_parts.thread's fine twin - is flat
        until then; the joined high's own winding pass is skipped when it keeps B-rep normals)"""
        for o in objs:
            if o.get("kit_brep_normals") or o.type != "MESH":
                continue
            bpy.ops.object.select_all(action="DESELECT")
            o.select_set(True)
            bpy.context.view_layer.objects.active = o
            try:
                bpy.ops.object.mode_set(mode="EDIT")
                bpy.ops.mesh.select_all(action="SELECT")
                bpy.ops.mesh.normals_make_consistent(inside=False)
            except Exception:  # noqa: BLE001 — a piece the operator refuses keeps its winding
                pass
            finally:
                if o.mode != "OBJECT":
                    bpy.ops.object.mode_set(mode="OBJECT")
            try:
                bpy.ops.object.shade_smooth_by_angle(angle=math.radians(30))
            except Exception:  # noqa: BLE001 — shading nicety
                pass

    def _auto_references(self):
        """hero / aaa: every traced view of this asset (assets/models/<name>_*.trace.json) is a REQUIREMENT at IoU 0.9
        unless trace_match() named one for that view or not_reference() excluded it with a reason. Two traces of one
        view and neither named: an error — say which one is the reference"""
        if self.quality not in ("hero", "aaa"):
            return
        import glob  # noqa: PLC0415

        pending, notes = {}, []
        named = {os.path.basename(str(t)) for t in self.reference.values()}  # (already matched under some view)
        for path in sorted(glob.glob(os.path.join(REPO, "assets", "models", f"{self.name}_*.trace.json"))):
            stem = os.path.basename(path)[:-len(".trace.json")]
            if os.path.basename(path) in named:
                continue
            if stem in self._not_refs:
                notes.append(f"{stem} NOT matched ({self._not_refs[stem]})")
                continue
            try:
                with open(path, encoding="utf-8") as fh:
                    stated = (json.load(fh) or {}).get("view")
            except (OSError, ValueError):
                stated = None
            tail = stem[len(self.name) + 1:]
            view = stated or ("side_left" if tail.endswith("side_left") else
                              next((v for v in ("side", "top", "front", "back") if tail == v or tail.endswith("_" + v)),
                                   "back" if tail == "rear" or tail.endswith("_rear") else None))
            if view is None or view in self.reference:
                continue
            pending.setdefault(view, []).append(stem)
        for view, stems in sorted(pending.items()):
            if len(stems) > 1:
                self.checks.append(rbx_critic._check(
                    f"references_auto_{view}", False, ", ".join(stems), "one trace per view",
                    f"{len(stems)} traces of the {view} view and none named: a.trace_match('<the right one>', "
                    f"view='{view}') and a.not_reference('<each other>', why='...') — a hero build is matched against "
                    "every view it has"))
                continue
            self.trace_match(stems[0], view=view, bar=0.9)
            notes.append(f"{view}: {stems[0]} (matched: IoU >= 0.9)")
        if notes:
            self.checks.append(rbx_critic._check("references_auto", True, "; ".join(notes), "", "",
                                                 severity="warning"))

    def _pose_as_pictured(self, objs, pose):
        """trace_match(pose=): move the named joints' groups (and what rides on them) to the picture's pose
        -> [(object, its rest matrix)] to put back"""
        if not pose:
            return []
        import rbx_mech  # noqa: PLC0415

        by_name = {j["name"]: g for g, j in self.joints.items()}
        moves = []
        for nm, val in pose.items():
            g = by_name.get(nm, nm if nm in self.joints else None)
            if g is None:
                raise ValueError(f"trace_match pose: no joint named {nm!r} (the joints: {', '.join(sorted(by_name))})")
            j = self.joints[g]
            moves.append((g, j["max"] if val == "max" else j["min"] if val == "min" else float(val)))
        saved = [(o, o.matrix_world.copy()) for o in objs.values()]
        # deepest joints first: a child turns about its REST pivot, then its parent's move carries it
        # (M_parent @ M_child @ rest) — in the dict's order a child listed after its parent turned about the wrong place
        for g, v in sorted(moves, key=lambda gv: -len(rbx_mech._chain(self.joints, gv[0]))):
            m = rbx_mech.pose(self.joints[g], v)
            for k, o in objs.items():
                if g in rbx_mech._chain(self.joints, k):
                    o.matrix_world = m @ o.matrix_world
        bpy.context.view_layer.update()
        return saved

    def _mates_check(self):
        """every socket still ON its part (measured to the part's nearest surface), every mate still holding ->
        (the `mates` check or None, facts)"""
        import rbx_mate  # noqa: PLC0415
        from mathutils.bvhtree import BVHTree  # noqa: PLC0415

        if not self.sockets:
            return None, None
        rows, trees, measured_, sized_ = [], {}, {}, []
        self._socket_size_warn = None
        for name, s_ in sorted(self.sockets.items()):
            o = next((o_ for o_, _g in self.parts + self._floater_parts if o_.name == s_["part"]), None)
            dist, big = None, 1.0
            try:
                if o is not None and o.type == "MESH" and len(o.data.polygons):
                    if o.name not in trees:
                        dg = bpy.context.evaluated_depsgraph_get()
                        trees[o.name] = BVHTree.FromObject(o, dg)
                    here = o.matrix_world.inverted() @ (BL_FROM_RBX @ Vector(s_["pos"]))
                    hit = trees[o.name].find_nearest(here)
                    if hit and hit[0] is not None:
                        dist = float(((o.matrix_world @ hit[0]) - (BL_FROM_RBX @ Vector(s_["pos"]))).length)
                    big = float(max(o.dimensions))
            except ReferenceError:   # (a part a cut or a fuse took away)
                dist = None
            # its WIDTH read off the part (card 9bsn: a socket's size was the number given, never measured)
            got_ = None
            if dist is not None and o is not None and o.name in trees:
                got_ = self._socket_across(o, trees[o.name], s_, big)
            if got_ and got_[0] == "hole" and dist <= got_[1] / 2.0 + rbx_mate.on_tolerance(big):
                dist = 0.0   # (the middle of a HOLE's mouth is on its part: its nearest surface is the wall round it)
            off = rbx_mate.on_problem(name, s_["part"], dist, big)
            if off:
                rows.append(off)
            elif got_:
                if got_:
                    measured_[name] = {"kind": got_[0], "across": round(got_[1], 4)}
                    if s_["size"] is None:   # (left out: the measured width is its size - a mate's fit= reads it)
                        s_["size"], s_["size_from"] = round(got_[1], 4), "measured"
                    else:
                        bad_ = rbx_mate.size_problem(name, s_["size"], got_[1], got_[0])
                        if bad_:
                            sized_.append(bad_)
        off_sockets, held = len(rows), 0
        for m_ in self._mates:
            bad = rbx_mate.mate_problem(m_["name"], self.sockets[m_["plug"]], self.sockets[m_["socket"]],
                                        m_["how"], m_["fit"])
            if bad:
                rows.append(bad)
            else:
                held += 1
        facts = {"sockets": len(self.sockets), "mates": len(self._mates), "held": held, "off": off_sockets,
                 "failed": len(rows), "measured": measured_}
        if sized_:
            self._socket_size_warn = rbx_critic._check(
                "socket_size", False, sized_[:6], "each socket's size as its part measures it",
                "; ".join(sized_[:3]), "warning")
        if not rows:
            return None, facts
        return rbx_critic._check(
            "mates", False, rows[:6], "every socket on its part, every mate holding",
            "; ".join(rows[:3]) + " - say the socket from the same numbers as its part, place the meeting part "
            "with pos=a.at(<socket>), or change the mate if the design changed", "error"), facts

    def _socket_across(self, o, tree, s_, big):
        """a socket's hole or pin, measured on its part -> ("hole" | "pin", studs across) or None (a flat seat: the
        part is neither there). Just inside the mouth (a little along its facing, inward): in the air, the rays
        round it meet the hole's walls; in the material, they leave a pin's side - read only when the part is
        narrow there (a pin, not a face: within twice the size said, else three quarters of the part's largest size)
        and round (a square peg, a slot or a face is not read)"""
        import rbx_mate  # noqa: PLC0415

        inv = o.matrix_world.inverted()
        axis = (BL_FROM_RBX.to_3x3() @ Vector(s_["axis"])).normalized()
        mouth = BL_FROM_RBX @ Vector(s_["pos"])
        depth = max(0.01, 0.1 * float(s_["size"] or 0.2))
        q = mouth - axis * depth
        side = axis.orthogonal().normalized()
        other = axis.cross(side).normalized()
        bound = 2.0 * float(s_["size"]) if s_["size"] else 0.75 * float(big)
        near = tree.find_nearest(inv @ q)
        if not near or near[0] is None:
            return None
        hit_w = o.matrix_world @ near[0]
        n_w = (o.matrix_world.inverted().transposed().to_3x3() @ near[1]).normalized()
        inside = (q - hit_w).dot(n_w) < 0
        dists = []
        for k in range(rbx_mate.RAYS):
            t = 2 * math.pi * k / rbx_mate.RAYS
            d = side * math.cos(t) + other * math.sin(t)
            lq, ld = inv @ q, (inv.to_3x3() @ d).normalized()
            hit = tree.ray_cast(lq, ld, 1e6)
            if not hit or hit[0] is None:
                dists.append(None)
                continue
            dists.append(float(((o.matrix_world @ hit[0]) - q).length))
        got = rbx_mate.across(dists)
        if got is None or got[0] > bound or got[1] > 0.25:   # (not round enough to have one width: a slot, a face)
            return None
        return ("pin" if inside else "hole"), got[0]

    def _protect_places(self):
        """every protected place: the named ones, and each socket -> [(name, pos, radius, hold)]"""
        rows = [(n_, p_["pos"], p_["radius"], p_["hold"]) for n_, p_ in sorted(self._protected.items())]
        rows += [(n_, s_["pos"], max(0.1, 0.75 * float(s_["size"] or 0.0)), True) for n_, s_ in sorted(self.sockets.items())
                 if n_ not in self._protected]
        return rows

    def _agree_check(self, lo, hi):
        """every reference's statement about the overall sizes, solved together -> ([checks], facts or None).
        lo, hi: the built model's box (studs, the model's frame)."""
        import rbx_agree  # noqa: PLC0415

        claims = list(self._claims)
        try:   # the asset's own pack, whether or not the script read it: its sourced overall sizes
            sizes = self.pack().data.get("sizes") or {}
        except Exception:  # noqa: BLE001  (no pack, or one that cannot be read: nothing from it)
            sizes = {}
        for axis in rbx_agree.AXES:
            s_ = sizes.get("object." + axis)
            if isinstance(s_, dict) and s_.get("mm") and s_.get("trust") in ("high", "medium", "low"):
                claims.append(rbx_agree.size(f"the pack's {axis} ({s_.get('source') or 'no source'})", axis,
                                             s_["mm"], s_["trust"]))
        for view, path in sorted((self.reference or {}).items()):   # each traced view's own proportion
            if view not in ("side", "front") or not str(path).endswith(".trace.json"):
                continue
            stem_ = os.path.basename(str(path))[:-11]
            if stem_ in self._not_refs or float((self.ref_options.get(view) or {}).get("bar", 1.0)) <= 0.0:
                continue   # (a trace the owner turned off - bar=0, a.not_reference - says nothing here either)
            try:
                with open(path if os.path.isabs(path) else os.path.join(REPO, path), encoding="utf-8") as fh:
                    hr = json.load(fh).get("height_ratio")
            except (OSError, ValueError):
                hr = None
            if hr and float(hr) > 0:
                claims.append(rbx_agree.ratio(f"the {view} trace ({os.path.basename(str(path))[:-11]})", "height",
                                              "length" if view == "side" else "width", float(hr)))
        mm = getattr(self, "mm_per_stud", None)
        # (the script's own Asset(size=) is NOT a claim: it is the aim, and the review found it outvoting real
        #  references - two traces predicted from it alone were failed for its 25%)
        if len(claims) < 2:   # (one statement has nothing to agree with)
            return [], None
        said = rbx_agree.contradictions(claims)
        solved = rbx_agree.solve(claims)
        dx, dy, dz = (float(h_ - l_) for l_, h_ in zip(lo, hi))
        k = float(mm) if mm else 1.0
        built = {"length": dz * k, "height": dy * k, "width": dx * k}   # (Z the side view's across, X the front's)
        if not mm:   # (no declared scale: studs are not millimetres - proportions only)
            solved = {**solved, "sizes": {a_: None for a_ in rbx_agree.AXES}}
        off = rbx_agree.build_off(solved, built)
        facts = {"claims": len(claims), "contradictions": len(said), "build_off": len(off),
                 "agreed": {k_: v_ for k_, v_ in solved["sizes"].items() if v_ is not None},
                 "proportions": {k_: v_ for k_, v_ in solved["ratios"].items()
                                 if v_ is not None and k_ in ("height/length", "width/length", "width/height")}}
        checks = []
        if said:
            checks.append(rbx_critic._check(
                "reference_agree", False, said[:6], "every reference's statement fits what the others say",
                "; ".join(said[:3]) + " - one of these is wrong: look at the source of each (a trace of another "
                "variant, a size of another model, a typo), take the wrong one out or correct it; no build can "
                "satisfy references that contradict each other", "error"))
        if off and not said:
            checks.append(rbx_critic._check(
                "reference_fit", False, off[:6], "the built model within 5% of what its references agree on",
                "; ".join(off[:3]) + " - the references agree with each other and the model leaves them", "warn"))
        return checks, facts

    def _low_source(self, obj, group):
        """the high-and-low route, one joined group (its LOW): its parts' HIGHS joined into one object out of every
        render (the bake source; _make_high bakes from a copy), how far the high's surface sits from the low's
        (rbx_optimize.deviation: mm — the silhouette) and the bake cage from it -> facts, or None (no high)"""
        import rbx_optimize  # noqa: PLC0415
        import rbx_transfer  # noqa: PLC0415

        highs = [o for o, g in self._high_parts if g == group]
        if not highs:
            return None
        copies = []
        for o in highs:
            c = o.copy()
            c.data = o.data.copy()
            self.collection.objects.link(c)
            copies.append(c)
        # A LOW PART WITH NO HIGH (an a.box / a.cylinder / a.sweep / an imported mesh beside the CAD parts): its own
        # surface is its high - as the exploded bake already bakes it (_exploded). Left out of this source, every
        # check that reads it (bake_misses, the cage's need, the silhouette) saw nothing there: a mixed group's box
        # and post read 76% and 89% of their rays as misses the bake never had (LIMITATIONS_FIXES_V4 3D-X, "mixed
        # low=True CAD+primitive hits 97.11% misses")
        names_ = [str(n) for n in (obj.get("kit_parts") or [])]
        with_high = {o.name.replace("~high", "") for o in highs}
        own_ids = {i for i, n in enumerate(names_) if n not in with_high}
        own_made = False
        if own_ids and obj.data.attributes.get("kit_part") is not None:
            piece = obj.copy()
            piece.data = obj.data.copy()
            self.collection.objects.link(piece)
            bm_ = bmesh.new()
            bm_.from_mesh(piece.data)
            lay_ = bm_.faces.layers.int.get("kit_part")
            bmesh.ops.delete(bm_, geom=[f_ for f_ in bm_.faces if f_[lay_] not in own_ids], context="FACES")
            bm_.to_mesh(piece.data)
            bm_.free()
            if len(piece.data.polygons):
                copies.append(piece)
                own_made = True
            else:
                gone_ = piece.data
                bpy.data.objects.remove(piece)
                bpy.data.meshes.remove(gone_)
        self._wood_attrs(copies)   # (before the join, as every low part gets them: the high is what the bake shades)
        # (read before the join removes the copies; ANY, as _exploded decides for the bake: <name>_high.blend must
        # show game_fidelity the shading the bake read - the pieces without B-rep normals smoothed alone, below)
        brep = any(c.get("kit_brep_normals") for c in copies)
        if any(c.get("kit_brep_normals") for c in copies):
            self._smooth_pieces(copies)
        bpy.ops.object.select_all(action="DESELECT")
        for c in copies:
            c.select_set(True)
        bpy.context.view_layer.objects.active = copies[0]
        if len(copies) > 1:
            bpy.ops.object.join()
        src = bpy.context.view_layer.objects.active
        src.name = f"{obj.name}_SRC"
        if own_made:   # (<name>_high.blend shows it as it is: no second copy of those parts there)
            src["kit_own_parts"] = 1
        bpy.ops.object.transform_apply(location=True, rotation=True, scale=True)   # (as the low's join did)
        if brep:   # (the B-rep's own normals: exact - nothing to smooth or weight)
            src["kit_brep_normals"] = 1
        else:
            bpy.ops.object.shade_smooth_by_angle(angle=math.radians(30))
            self._weighted_high(src)   # (as baked: <name>_high.blend shows game_fidelity the shading the bake read)
        src.hide_render = True
        # (in mm always: an asset with no real_scale() is at Roblox's 280 mm a stud — in studs, 0.5 mm rounds to 0.00)
        mm = getattr(self, "mm_per_stud", None) or rbx_transfer.MM_PER_STUD
        dev = rbx_optimize.deviation(src, obj, mm)
        p99 = dev.pop("p99_studs")
        far = 0.0   # a part of the high only (low=False: a thread) must be inside the cage too
        for f, g in self._floater_parts:
            if g == group:
                far = max(far, rbx_optimize.deviation(f, obj, mm).get("p99_studs", 0.0))
        # (the high-and-low route: as deep as this low's own widest gap to its high needs (x 1.2), 1 mm at least -
        # never kit optimize's fixed 2: this low hugs its high (its rounds are geometry) and a 2 mm reach went past
        # the rim's valve hole edge into its wall; 1 mm flat missed the spokes' ends, 1.36 mm off: rework 6ebz)
        k_ = float(mm or rbx_transfer.MM_PER_STUD)
        cage = max(LOW_CAGE_FLOOR_MM / k_, 1.5 * max(p99, far),
                   min(1.2 * float(dev.get("max_mm") or 0.0), LOW_CAGE_CAP_MM) / k_)
        cage_spec = self._cage_specs.get(group)
        if cage_spec and cage_spec["mm"] is not None:   # (a.bake_cage: the depth the script set for the group)
            cage = cage_spec["mm"] / k_
        self._opt_high = getattr(self, "_opt_high", None) or {}
        self._opt_cage = getattr(self, "_opt_cage", None) or {}
        self._opt_high[group], self._opt_cage[group] = src, cage
        k = float(mm or rbx_transfer.MM_PER_STUD)
        self._low[group] = {"low_tris": rbx_optimize.tris(obj), "high_tris": rbx_optimize.tris(src),
                            "silhouette_mm": dev, "cage_mm": round(cage * k, 2),
                            "high_only_parts": sum(1 for _f, g in self._floater_parts if g == group)}
        if cage_spec:   # (a.bake_cage: what was set, and what each needs - held by the check `bake_cage`)
            self._low[group]["cage_set"] = self._cage_need(
                src, obj, cage_spec, k, [f for f, g in self._floater_parts if g == group and f.type == "MESH"])
        return self._low[group]

    def _exploded(self, obj, group):
        """BAKE GROUPS (the high-and-low route, as Marmoset's bake groups): a copy of the joined low with every part
        moved apart (part i by i x 3 model lengths along X) and every part's own high moved with it — a high-only
        part (a thread) with the low part it sits in — so a bake ray from one part can never land on its neighbour's
        high where the two meet (the car rim's hub and spokes: a zigzag of each other's normals along the joint,
        2026-11-09). -> (exploded low copy, exploded high) for every pass but the occlusion (it needs the real
        neighbours), or None (one part: nothing to keep apart)"""
        import numpy as np  # noqa: PLC0415

        names = [str(n) for n in (obj.get("kit_parts") or [])]
        kp = obj.data.attributes.get("kit_part")
        if len(names) < 2 or kp is None:
            return None
        span = 3.0 * max(max(obj.dimensions), 1e-3)
        low = obj.copy()
        low.data = obj.data.copy()
        low.name = f"{obj.name}_LOWX"
        self.collection.objects.link(low)
        low.hide_render = False
        me = low.data
        ids = np.empty(len(me.polygons), np.int64)
        me.attributes["kit_part"].data.foreach_get("value", ids)
        vpart = np.full(len(me.vertices), -1, np.int64)
        for p in me.polygons:
            for v in p.vertices:
                if vpart[v] < 0:
                    vpart[v] = ids[p.index]
        co = np.empty(len(me.vertices) * 3, np.float64)
        me.vertices.foreach_get("co", co)
        co = co.reshape(-1, 3)
        from mathutils.bvhtree import BVHTree  # noqa: PLC0415

        parts_ = sorted(i for i in set(vpart.tolist()) if i >= 0)
        verts_ = [Vector(v) for v in co.tolist()]   # (each part's own surface, not yet moved: the hosts' test below)
        trees = {i: BVHTree.FromPolygons(verts_, [tuple(p.vertices) for p in me.polygons if ids[p.index] == i])
                 for i in parts_}
        co[:, 0] += np.maximum(vpart, 0) * span
        me.vertices.foreach_set("co", co.ravel())
        me.update()
        index = {n: i for i, n in enumerate(names)}
        pieces = []   # (object, part index, floater 0/1, made here: no copy needed)
        hosts = {}   # a high-only part (a thread's fine twin) -> the low part its points sit nearest to
        for f, g in self._floater_parts:
            if g != group or f.type != "MESH" or not trees:
                continue
            vs, mw_ = f.data.vertices, f.matrix_world
            pts = [mw_ @ vs[k].co for k in range(0, len(vs), max(1, len(vs) // 200))]

            def far(i, pts=pts):
                return sum((d if d is not None else 1e9) for d in (trees[i].find_nearest(p)[3] for p in pts))
            hosts[f] = min(trees, key=far)
        flat = self._flat_parts(group, names, trees, set(hosts.values()), obj)
        for o, g in self._high_parts:
            i = index.get(o.name.replace("~high", "")) if g == group else None
            if i is not None and i not in flat:
                pieces.append((o, i, 0.0, False))
        # a low part with no high (an a.box / a.cylinder / a.text / an imported mesh beside the CAD parts): its own
        # surface is its high — or every pass misses there
        covered = {i for _o, i, _f, _t in pieces}
        for i in parts_:
            if i in covered:
                continue
            own = obj.copy()
            own.data = obj.data.copy()
            self.collection.objects.link(own)
            bm = bmesh.new()
            bm.from_mesh(own.data)
            lay = bm.faces.layers.int.get("kit_part")
            bmesh.ops.delete(bm, geom=[f_ for f_ in bm.faces if f_[lay] != i], context="FACES")
            bm.to_mesh(own.data)
            bm.free()
            pieces.append((own, i, 0.0, True))
        for f, i in hosts.items():   # a high-only part goes with the low part its points sit nearest to
            pieces.append((f, i, 1.0, False))
        if not pieces:
            bpy.data.objects.remove(low)
            return None
        copies = []
        for o, i, floater, made in pieces:
            if made:
                cp = o
            else:
                cp = o.copy()
                cp.data = o.data.copy()
                self.collection.objects.link(cp)
            cp.hide_render = False
            mw = o.matrix_world.copy()
            # its TRUE place, before the move: every mask that reads a position reads this instead (_bake_pass)
            flat = []
            for v in cp.data.vertices:
                flat.extend(mw @ v.co)
            cp.data.attributes.new("kit_pos", "FLOAT_VECTOR", "POINT").data.foreach_set("vector", flat)
            # (the wood's heart too: a world-space centre, read against kit_pos — taken after the move, every part
            # but the first had its rings 3 model lengths away)
            self._wood_attrs([cp])
            cp.matrix_world = Matrix.Translation((i * span, 0.0, 0.0)) @ mw
            attr = cp.data.attributes.new("kit_floater", "FLOAT", "POINT")
            attr.data.foreach_set("value", [floater] * len(cp.data.vertices))
            copies.append(cp)
        brep = any(cp.get("kit_brep_normals") for cp in copies)
        if brep:   # (the CAD highs keep the B-rep's own normals: a floater or a part with no high smoothed alone)
            self._smooth_pieces([cp for cp, (_o, _i, floater, made) in zip(copies, pieces) if not made])
        bpy.ops.object.select_all(action="DESELECT")
        for cp in copies:
            cp.select_set(True)
        bpy.context.view_layer.objects.active = copies[0]
        if len(copies) > 1:
            bpy.ops.object.join()
        high = bpy.context.view_layer.objects.active
        high.name = f"{obj.name}_HIGHX"
        if not brep:
            bpy.ops.object.mode_set(mode="EDIT")
            bpy.ops.mesh.select_all(action="SELECT")
            bpy.ops.mesh.normals_make_consistent(inside=False)
            bpy.ops.object.mode_set(mode="OBJECT")
            bpy.ops.object.shade_smooth_by_angle(angle=math.radians(30))
            self._weighted_high(high)
        return low, high

    def _flat_parts(self, group, names, trees, hosts, low=None):
        """the parts of a group whose LOW already carries their high and that host no floater: they bake from their
        OWN surface (a flat normal map; on the rim's polished lip the near-flat corrections only drew seam lines),
        noted in facts low.<group>.flat_parts -> {part index}. All three: (1) the low's rounds are geometry
        (self._midpoly: mesh rounds or rounded() corners - a faceted low keeps its tilt corrections), (2) every point
        of the high within LOW_FLAT_MM of the low part, (3) every hard edge of the low hard on the high too
        (_hard_edges_match: a sharp low corner the high rounds keeps that round in its map) - the review of rework
        6ebz: (2) alone would have flattened most of a small knife"""
        mm = float(getattr(self, "mm_per_stud", None) or 280.0)
        mid = getattr(self, "_midpoly", None) or set()
        index = {n: i for i, n in enumerate(names)}
        out, said = set(), []
        for o, g in self._high_parts:
            nm_ = o.name.replace("~high", "")
            i = index.get(nm_) if g == group else None
            if i is None or i in hosts or i not in trees or nm_ not in mid:
                continue
            vs, mw_ = o.data.vertices, o.matrix_world
            step = max(1, len(vs) // 4000)
            worst = 0.0
            for k in range(0, len(vs), step):
                hit = trees[i].find_nearest(mw_ @ vs[k].co)
                if hit[3] is None:
                    worst = 1e9
                    break
                worst = max(worst, hit[3] * mm)
                if worst > LOW_FLAT_MM:
                    break
            if worst <= LOW_FLAT_MM and (low is None or self._hard_edges_match(low, i, o)):
                out.add(i)
                said.append(names[i])
        if said and group in (getattr(self, "_low", None) or {}):
            self._low[group]["flat_parts"] = said
        return out

    @staticmethod
    def _hard_edges_match(low, i, high):
        """every edge of part i of the joined low (its kit_part faces) sharper than 35 degrees is hard on the high too:
        at its middle the high's own normal (its corner normals, interpolated) lies within LOW_FLAT_EDGE_DEG of one of
        the edge's two faces (a high that rounds it: about half the edge's angle from both) -> True"""
        import bmesh  # noqa: PLC0415
        import numpy as np  # noqa: PLC0415
        from mathutils.bvhtree import BVHTree  # noqa: PLC0415
        from mathutils.geometry import barycentric_transform  # noqa: PLC0415

        hm = high.data
        hv = [high.matrix_world @ v.co for v in hm.vertices]
        tree = BVHTree.FromPolygons(hv, [tuple(p.vertices) for p in hm.polygons])
        hcn = np.empty(len(hm.loops) * 3, np.float32)
        hm.corner_normals.foreach_get("vector", hcn)
        hcn = hcn.reshape(-1, 3)
        r3 = high.matrix_world.to_3x3()
        bm = bmesh.new()
        try:
            bm.from_mesh(low.data)
            bm.transform(low.matrix_world)
            bm.normal_update()
            kp = bm.faces.layers.int.get("kit_part")
            for e in bm.edges:
                fs = e.link_faces
                if len(fs) != 2 or (kp is not None and (fs[0][kp] != i or fs[1][kp] != i)):
                    continue
                if e.calc_face_angle(0.0) <= math.radians(35):
                    continue
                loc, _n, fi, _d = tree.find_nearest((e.verts[0].co + e.verts[1].co) / 2)
                if fi is None:
                    return False
                hl = list(hm.polygons[fi].loop_indices)[:3]
                vs = [hv[hm.loops[k].vertex_index] for k in hl]
                ns = [Vector(hcn[k].tolist()) for k in hl]
                n_h = (r3 @ barycentric_transform(loc, vs[0], vs[1], vs[2], ns[0], ns[1], ns[2])).normalized()
                if min(math.degrees(n_h.angle(f.normal, math.pi)) for f in fs) > LOW_FLAT_EDGE_DEG:
                    return False
            return True
        finally:
            bm.free()

    @staticmethod
    def _weighted_high(high):
        """a CAD high's shading for the bake, after its smoothing by angle: weighted by face area — a big flat face
        keeps its true normal right up to its fillet; smoothed plainly, the long CAD triangles tilted it into wedges
        the bake copied (the rim's hub face, 2026-11-09: there with the normal map, gone without it). Every high of the
        high-and-low route: the exploded pair's and a one-part group's (_make_high)"""
        try:
            bpy.ops.object.select_all(action="DESELECT")
            high.select_set(True)
            bpy.context.view_layer.objects.active = high
            mod = high.modifiers.new("WeightedNormal", "WEIGHTED_NORMAL")
            mod.mode = "FACE_AREA"
            mod.keep_sharp = True
            bpy.ops.object.modifier_apply(modifier=mod.name)
        except Exception as e:  # noqa: BLE001
            # (not a nicety: without them the game shades the long CAD triangles as wedges - the build stops, said)
            raise RuntimeError(f"weighted normals on {high.name} could not be applied ({e}): the shading "
                               "would show the triangles as wedges") from e

    def _hard_edges_on_seams(self, obj):
        """a LOW that takes a baked normal map: an edge stays hard only where its UVs split (game art's rule, Marmoset:
        'break apart your UV islands along all hard-edge borders' — kept here the other way: no hard edge inside an
        island, where the bake would leave a seam), every other edge smooth, the weighted normals made again
        -> {"hard_kept", "made_smooth"}"""
        me = obj.data
        bm = bmesh.new()
        bm.from_mesh(me)
        uvl = bm.loops.layers.uv.active
        kept = made = 0
        if uvl is not None:
            for e in bm.edges:
                if e.smooth or len(e.link_faces) != 2:
                    continue
                fa, fb = e.link_faces
                split = False
                for v in e.verts:
                    la = next(lp for lp in fa.loops if lp.vert == v)
                    lb = next(lp for lp in fb.loops if lp.vert == v)
                    if (la[uvl].uv - lb[uvl].uv).length > 1e-6:
                        split = True
                        break
                if split:
                    kept += 1
                else:
                    e.smooth = True
                    made += 1
        bm.to_mesh(me)
        bm.free()
        if made:   # the custom normals came from the old hard edges: made again from the new ones
            bpy.ops.object.select_all(action="DESELECT")
            obj.select_set(True)
            bpy.context.view_layer.objects.active = obj
            try:
                bpy.ops.mesh.customdata_custom_splitnormals_clear()
            except Exception:  # noqa: BLE001 — (no custom normals to clear)
                pass
            try:
                mod = obj.modifiers.new("WeightedNormal", "WEIGHTED_NORMAL")
                mod.keep_sharp = True
                mod.weight = 50
                bpy.ops.object.modifier_apply(modifier=mod.name)
            except Exception as e:  # noqa: BLE001
                # (not a nicety: without them the game shades the long CAD triangles as wedges - the build stops, said)
                raise RuntimeError(f"weighted normals on {obj.name} could not be applied ({e}): the shading "
                                   "would show the triangles as wedges") from e
        return {"hard_kept": kept, "made_smooth": made}

    def _join(self, group):
        objs = [o for o, g in self.parts if g == group]
        self._wood_attrs(objs)
        # every face remembers its part: a joined group is one mesh, and "the slide drives into 'main'" names nothing
        # to fix — rbx_mech reads this back to say WHICH part runs into WHICH (the Gjallarhorn test, 2026-10-06)
        names = []
        for o in objs:
            if o.data.users > 1:  # (a shared mesh would carry the last part's tag for all its users)
                o.data = o.data.copy()
            attr = o.data.attributes.get("kit_part") or o.data.attributes.new("kit_part", "INT", "FACE")
            attr.data.foreach_set("value", [len(names)] * len(o.data.polygons))
            names.append(o.name)
        bpy.ops.object.select_all(action="DESELECT")
        for o in objs:
            o.select_set(True)
        bpy.context.view_layer.objects.active = objs[0]
        if len(objs) > 1:
            bpy.ops.object.join()
        obj = bpy.context.view_layer.objects.active
        obj["kit_parts"] = names  # the "kit_part" face attribute's index -> the part's name
        obj.name = self.name if group == "main" else f"{self.name}_{group}"
        obj.data.name = obj.name
        # bake the object transform into the mesh so the FBX pivot is the Roblox origin
        bpy.ops.object.transform_apply(location=True, rotation=True, scale=True)
        if self.low_budget:
            # the high-and-low route (UVs by part): identical parts found on their faces as the CAD made them, then
            # every n-gon as its triangles - the mesh the unwrap and the bake cache see is the one the game exports
            # (the cache saved it triangulated: compared with the n-gons it never hit again)
            self._stash_copies(obj)
            bm_ = bmesh.new()
            bm_.from_mesh(obj.data)
            big_ = [f_ for f_ in bm_.faces if len(f_.verts) > 4]
            if big_:
                import rbx_uvparts  # noqa: PLC0415
                # a copy cut along its original's diagonals (BEAUTY alone flipped a turned copy's ties: the rim's
                # Spoke2 laid 54 corners from other islands - a striped blotch, rework 6ebz)
                flat_ = [int(x) for x in (obj.get("kit_copies") or [])]
                rbx_uvparts.triangulate_like(bm_, {flat_[i]: flat_[i + 1] for i in range(0, len(flat_) - 1, 2)},
                                             bm_.faces.layers.int.get("kit_part"))
                # (an n-gon with three points on one line - where the low's rounds meet - leaves a zero-area triangle:
                # dissolved, the validator's degenerate_faces line)
                bmesh.ops.dissolve_degenerate(bm_, dist=1e-6, edges=bm_.edges[:])
            bm_.to_mesh(obj.data)
            bm_.free()
            if big_:
                self._stash_copies(obj, again=True)   # (every pair checked again on the triangles the game exports)
        bpy.ops.object.shade_smooth_by_angle(angle=math.radians(35))
        if self._shade_specs:   # (a.shade: a part's edges hard or soft as its script said)
            self._shade_apply(obj)
        # weighted normals: big faces stay flat, bevels carry the curvature -> crisp hard-surface shading
        try:
            mod = obj.modifiers.new("WeightedNormal", "WEIGHTED_NORMAL")
            mod.keep_sharp = True
            mod.weight = 50
            bpy.ops.object.modifier_apply(modifier=mod.name)
        except Exception as e:  # noqa: BLE001
            # (not a nicety: without them the game shades the long CAD triangles as wedges - the build stops, said)
            raise RuntimeError(f"weighted normals on {obj.name} could not be applied ({e}): the shading "
                               "would show the triangles as wedges") from e
        return obj

    def _need(self, area_m2, floor, cap):
        """the map a surface of area_m2 needs at this build's tier (rbx_optimize.map_for_area: one texel a screen
        pixel where the tier is judged; never under `floor`, never over `cap`) - for a hero / aaa piece whose script
        names no size. Any other piece: `floor`, as it always was."""
        if self.tex_given or self.quality not in ("hero", "aaa"):
            return int(floor)
        import rbx_optimize  # noqa: PLC0415

        return rbx_optimize.map_for_area(area_m2, rbx_optimize.texel_bar(self.quality), floor=floor, cap=max(cap, floor))

    def _maps_by_need(self):
        """THE MAP'S SIZE FROM THE NEED (the 3D studio route's H3): a hero / aaa MASTER whose script names no size
        gets, group by group, the smallest map that gives its surface one texel a screen pixel where it is judged
        from (rbx_optimize.texel_bar: 1028 px a metre at 0.75 m) - 2048 as before for most, 4096 for a large one (two
        square metres and more: at 2048 its body is under the bar). The master is what the owner judges in Blender
        and what every game map is baked from. A GAME build and a game version are held to rbx_optimize.GAME_MAP_CAP
        (4096: what the kit has seen Roblox keep, the test upload of 2026-11-12): a game version's group takes its
        master's size where it is the main mesh and the size ITS OWN surface needs where it is not (a trigger never
        gets a body's map); a hero game build that names no size is sized like a master. Decided ONCE, from the parts' own surface, before anything reads a map's size (the texel rule
        for small coloured details, the UVs, the bake and its cache key; a --geo check sees the same sizes as the
        full build). Never for a size the script gave (Asset(tex=), a.group_texture) or for a prop.
        -> {group: the size it chose} (only where that is not the build's own tex)"""
        import rbx_optimize  # noqa: PLC0415

        top, cap, mm, area = rbx_optimize.ROBLOX_MAX_TEX, rbx_optimize.GAME_MAP_CAP, getattr(self, "mm_per_stud", None), {}
        for o, g in self.parts:
            area[g] = area.get(g, 0.0) + rbx_optimize.surface_m2(o, mm)
        is_main = lambda g: g == "main" or g.startswith("main_")  # noqa: E731 (the main mesh and its split meshes)
        main_area = sum(a_ for g, a_ in area.items() if is_main(g))
        for g, a_ in area.items():
            if g in self.group_tex:
                continue
            if self.optimize_of:
                master = self._need(main_area if is_main(g) else a_, self.optimize_master_tex, top)  # its master's map
                size = master if is_main(g) else rbx_optimize.map_for_area(
                    a_, rbx_optimize.texel_bar(self.quality), floor=min(rbx_optimize.GAME_TEX, master), cap=master)
                size = min(size, cap)
            else:
                size = self._need(a_, self.tex, top if self.stage == "master" else cap)
            if size != self.tex:
                self.group_tex[g] = size
                self._map_need[g] = {"tex": size, "area_m2": round(a_, 4)}
        return {g: v["tex"] for g, v in self._map_need.items()}

    def _texel_bar_check(self):
        """every group's MEASURED texture density against what its tier needs where it is judged (rbx_optimize.
        texel_bar): a group under it is named with the map size that reaches it - a warning, and a fact (the owner's
        6/10 on gjallarhorn_anniv was its texture's sharpness; nothing in the build said its maps were short).
        -> (the check, {group: {"px_per_m", "bar", "tex", "needs"}})"""
        import rbx_optimize  # noqa: PLC0415

        bar = rbx_optimize.texel_bar(self.quality)
        cap = rbx_optimize.ROBLOX_MAX_TEX if self.stage == "master" else rbx_optimize.GAME_MAP_CAP
        facts, short = {}, []
        for g, td in self._texel.items():
            if self.optimize_of and g == "detail":   # (its map is sized to its smallest detail on purpose)
                continue
            if g in self._trim_groups:
                # (laid into a trim sheet: its sharpness is the SHEET's, whatever map size this asset names)
                tg_ = self._trim_groups[g]
                per_m = round(tg_["px_per_stud"] * 1000.0 / (getattr(self, "mm_per_stud", None) or 280.0), 1)
                facts[g] = {"px_per_m": per_m, "bar": bar, "sheet": tg_["sheet"]}
                if per_m < bar:
                    short.append(f"{g} {per_m} px/m on the trim sheet {tg_['sheet']} (a sharper sheet: more texels, "
                                 "or fewer studs across it)")
                continue
            tex = self.group_tex.get(g, self.tex)
            need = rbx_optimize.map_to_reach(td["px_per_m"], tex, bar, cap=max(cap, tex))
            facts[g] = {"px_per_m": td["px_per_m"], "bar": bar, "tex": tex, **({"needs": need} if need else {})}
            if need:
                how = (f"a {need['tex']} map gives {need['px_per_m']}" if need["reaches"] else
                       f"a {need['tex']} map, the largest a {self.stage} build gets, gives {need['px_per_m']}: its "
                       f"parts in a group of their own (group=)")
                short.append(f"{g} {td['px_per_m']} px/m at {tex} ({how})")
        seen = rbx_optimize.SEEN_M.get(self.quality, rbx_optimize.SEEN_M["prop"])
        return rbx_critic._check(
            "texel_bar", not short, short[:6] or f"every group at {bar} px a metre or more", f">= {bar} px/m",
            f"{len(short)} group(s) blurrier than one texel a screen pixel at {seen} m, where a {self.quality} piece is "
            f"judged ({'; '.join(short[:3])}) - a.group_texture(group, size) or Asset(tex=), {cap} at most for a "
            f"{self.stage} build (reference/14)", "warn"), facts

    def _split_texel_poor(self):
        """kit optimize: a game map is at most rbx_optimize.GAME_MAP_CAP — the small coloured details that would smear in
        the main mesh's shared map (the texel_density rule) move to a static `detail` mesh with a map of their own
        (welded to the root in game, like every unjointed group). -> the names moved"""
        poor = {o for _t, o in self._texel_poor()}
        moved = [o.name for o, g in self.parts if g == "main" and o in poor]
        if moved:
            self.parts = [(o, "detail" if (g == "main" and o in poor) else g) for o, g in self.parts]
            if "detail" not in self.group_tex:   # its map sized to its smallest detail, never a whole 1024 by default
                import rbx_optimize  # noqa: PLC0415

                objs = [o for o, g in self.parts if g == "detail"]
                feats = [o["kit_text"] * 0.15 if "kit_text" in o else sorted(o.dimensions)[1] for o in objs]
                area = sum(p.area for o in objs for p in o.data.polygons)
                self.group_tex["detail"] = rbx_optimize.detail_map_size(feats, area, cap=self.tex)
        return moved

    def _split_for_maps(self):
        """kit optimize, ONLY when a game map may not be as large as its master's (rbx_optimize.GAME_MAP_CAP under the
        master's size; with the cap at 4096 since the test upload of 2026-11-12 this cuts nothing and the main mesh
        keeps its master's one map): the master's main map was (say) 2048 and a game map 1024 at most — the SAME
        texel density needs (2048 / 1024)^2 = 4 maps, so the main mesh is cut into that many static meshes along
        its length (whole parts, balanced by surface area), each with a map of its own (welded to the root in
        game); 16 for a 4096 master, or - with too few parts for 16 meshes - 4. With one 1024 map the Gjallarhorn's
        game version lost 0.035 of its look against the reference: all of it texture, none of it shape (its
        surface stayed within 0.5 mm).
        -> the new group names"""
        import rbx_optimize  # noqa: PLC0415

        mains = [o for o, g in self.parts if g == "main"]
        mm = getattr(self, "mm_per_stud", None)
        master = self._need(sum(rbx_optimize.surface_m2(o, mm) for o in mains), self.optimize_master_tex,
                            rbx_optimize.ROBLOX_MAX_TEX)
        k = int(round((master / min(master, rbx_optimize.GAME_MAP_CAP)) ** 2))
        while k >= 2 and len(mains) < 2 * k:   # too few parts for that many meshes: the next fewer (16 -> 4 -> none)
            k //= 4
        if k < 2:
            return []
        cs = [o.matrix_world @ (sum((Vector(c) for c in o.bound_box), Vector()) / 8) for o in mains]
        span = [max(c[i] for c in cs) - min(c[i] for c in cs) for i in range(3)]
        axis = span.index(max(span))  # along the model's length
        area = {o: sum(p.area for p in o.data.polygons) for o in mains}
        order = sorted(range(len(mains)), key=lambda i: cs[i][axis])
        total, run, group_of = sum(area.values()), 0.0, {}
        for i in order:
            o = mains[i]
            slab = min(k - 1, int(run / max(total, 1e-9) * k))
            group_of[o] = "main" if slab == 0 else f"main_{slab + 1}"
            run += area[o]
        self.parts = [(o, group_of.get(o, g) if g == "main" else g) for o, g in self.parts]
        return sorted({g for g in group_of.values() if g != "main"})

    def _texel_places(self, obj):
        """each texel of a baked group's map: its place on the model (mm, the kit's frame) and whether it lies on
        the model (rbx_wear.uv_positions over the bake's own UVs) -> (positions, inside), or None without UVs"""
        import numpy as np  # noqa: PLC0415

        me = obj.data
        uv = me.uv_layers.active
        if uv is None or not me.polygons:
            return None
        me.calc_loop_triangles()
        mm = float(self.mm_per_stud or 280.0)
        to_kit = BL_FROM_RBX.inverted() @ obj.matrix_world
        co = np.array([tuple(to_kit @ v.co) for v in me.vertices], np.float64) * mm
        uvs = np.empty(len(me.loops) * 2, np.float32)
        uv.data.foreach_get("uv", uvs)
        uvs = uvs.reshape(-1, 2)
        tl = np.array([tuple(t.loops) for t in me.loop_triangles], np.int64)
        tv = np.array([tuple(t.vertices) for t in me.loop_triangles], np.int64)
        return rbx_wear.uv_positions(uvs[tl], co[tv], self.tex)

    def _px_per_mm(self, obj):
        """a baked group's MEASURED texture density: px of its map per mm of its surface — its UV area x tex^2 over its
        real area (a real-scale pattern's cell comes from it). None without UVs."""
        import numpy as np  # noqa: PLC0415

        me = obj.data
        uv = me.uv_layers.active
        if uv is None or not me.polygons:
            return None
        me.calc_loop_triangles()
        mw = obj.matrix_world
        co = np.array([(mw @ v.co)[:] for v in me.vertices])
        tri_v = np.array([t.vertices[:] for t in me.loop_triangles])
        tri_l = np.array([t.loops[:] for t in me.loop_triangles])
        uvs = np.empty(len(me.loops) * 2, dtype=np.float64)
        uv.data.foreach_get("uv", uvs)
        uvs = uvs.reshape(-1, 2)
        p = co[tri_v]
        a3 = np.linalg.norm(np.cross(p[:, 1] - p[:, 0], p[:, 2] - p[:, 0]), axis=1).sum() / 2
        q = uvs[tri_l]
        e1, e2 = q[:, 1] - q[:, 0], q[:, 2] - q[:, 0]
        auv = np.abs(e1[:, 0] * e2[:, 1] - e1[:, 1] * e2[:, 0]).sum() / 2
        mm = getattr(self, "mm_per_stud", None) or 280.0
        if a3 <= 0 or auv <= 0:
            return None
        return float(np.sqrt(auv * self.tex * self.tex / (a3 * mm * mm)))

    def _texel_poor(self):
        """-> [(texels, part)], fewest first: the coloured details under 5 texels across in their group's map"""
        areas, dominant = {}, {}
        for o, g in self.parts:
            a_ = sum(p.area for p in o.data.polygons)
            areas[g] = areas.get(g, 0.0) + a_
            m = o.data.materials[0].name if o.data.materials else "?"
            dominant.setdefault(g, {})
            dominant[g][m] = dominant[g].get(m, 0.0) + a_
        info = {v["mat"].name: v for v in self.mats.values()}

        def lum(name):
            c = info.get(name, {}).get("color", (0.5, 0.5, 0.5))
            return 0.2126 * c[0] + 0.7152 * c[1] + 0.0722 * c[2]

        bad = []
        for o, g in self.parts:
            m = o.data.materials[0].name if o.data.materials else "?"
            main_mat = max(dominant[g], key=dominant[g].get)
            if m == main_mat:
                continue
            # only where a smear would SHOW: strong value contrast with the group's main colour, or a glow
            if abs(lum(m) - lum(main_mat)) < 0.2 and info.get(m, {}).get("emit", 0) <= 0:
                continue
            tps = self.group_tex.get(g, self.tex) / math.sqrt(max(areas[g], 1e-6) * 1.4)  # packing margin
            dims = sorted(o.dimensions)
            feature = o["kit_text"] * 0.15 if "kit_text" in o else dims[1]
            texels = feature * tps
            if texels < 5:
                bad.append((texels, o))
        bad.sort(key=lambda t: t[0])
        return bad

    def _texel_check(self):
        """Small coloured details share their group's texture: a letter 2 texels tall bakes as a smear of the body
        colour (measured: "REAPER INDUSTRIES" lost half its letters). Texels per stud ~ tex / sqrt(group area);
        a detail whose colour differs from its group's main colour needs >= 5 texels across its middle size."""
        bad = self._texel_poor()
        names = [f"{o.name} ({t:.1f} texels)" for t, o in bad[:5]]
        return [
            rbx_critic._check(
                "texel_density",
                not bad,
                names,
                ">= 5 texels for coloured details",
                f"too small to hold their colour in the shared {self.tex}px texture: {', '.join(names)} — give markings, "
                "text and small lights their own group= (e.g. group=\"marks\": a separate mesh with its own texture) "
                "or make them bigger",
                "error" if self.quality in ("hero", "aaa") else "warn",
            )
        ]

    def build(self):
        """Join each group -> unwrap -> bake -> export FBX -> validate -> preview sheet -> one JSON line."""
        if not self.parts:
            raise RuntimeError("nothing to build — add primitives before a.build()")
        self._masks_named()  # (a layer naming a mask nobody placed: said now, not after a bake)
        for g_ in sorted(self._physics):   # (a.physics: its group, by name)
            in_ = sorted({gg for _o, gg in self.parts})
            if g_ not in in_:
                raise ValueError(f'physics: no group "{g_}" - this asset\'s groups: {", ".join(in_)}')
        for g_, cs_ in sorted(self._cage_specs.items()):   # (a.bake_cage: its group and its parts, by name)
            in_ = sorted({gg for _o, gg in self.parts})
            if g_ not in in_:
                raise ValueError(f'bake_cage: no group "{g_}" - this asset\'s groups: {", ".join(in_)}')
            for p_ in sorted(set(cs_["parts"]) | set(cs_["fit"] if isinstance(cs_.get("fit"), list) else [])):
                at_ = next((gg for o_, gg in self.parts if o_.name == p_), None)
                if at_ != g_:
                    raise ValueError(f'bake_cage: part "{p_}" is in group "{at_}", not "{g_}" - say '
                                     f'group="{at_}"')
        if self.only is not None:
            self._keep_only(self.only)
        self._typed = self._typed_alike()  # (the parts as their script made them: before any join)
        self._auto_references()  # (hero / aaa: every traced view is matched — none of them silently skipped)
        self._scale_scans()
        detail_moved = self._split_texel_poor() if self.optimize_of and not self.geo else []
        map_groups = self._split_for_maps() if self.optimize_of and not self.geo else []
        groups = []
        for _, g in self.parts:
            if g not in groups:
                groups.append(g)
        tf = self._texture_from
        if tf and tf["groups"] and not self.optimize_of and any(g not in groups for g in tf["groups"]):
            raise ValueError(f"texture_from: groups={tf['groups']} — this asset's groups: {', '.join(groups)}")
        t = time.time()
        self._timing["script"] = round(t - self.started, 2)  # the build script itself: shapes, cuts, fuses
        # the cuts' own edges (window rims, slot corners): bevelled once now that every cut is done, validated
        # then any boolean tear (a tiny open loop) is closed — validated, never forced
        tear = self._scaled(0.01, 1e-3, 0.05, 0.01)
        for o, _g in self.parts:
            w = float(o.get("kit_cut_bevel", 0.0))
            bm = bmesh.new()
            bm.from_mesh(o.data)
            before = _mesh_faults(bm)
            # (what is open BEFORE anything closes it: the step below fills every hole it can, of any size - a
            #  missing cap rightly, a torn-out curved patch with a flat one - and until now said nothing)
            was = rbx_repair.read(*_bm_arrays(bm), weld=0.0)["loops"] if before[0] else []
            keep_, named_ = self._way_keeper(o) if before[0] else (None, [])
            bm = _close_tears(bm, tear, keep_)
            if named_:
                self._kept_open[o.name] = sorted(set(named_) | set(self._kept_open.get(o.name, ())))
            big = [d for d in was if d["size"] > tear and d["kind"] in ("hole", "rim")]
            if big and not _mesh_faults(bm)[0]:
                rims = [d for d in big if d["kind"] == "rim"]
                self.design.setdefault("repaired", []).append({
                    "part": o.name, "open_edges": int(before[0]), "welded": 0, "capped": len(big),
                    "said": f"{len(big)} opening{'s' if len(big) != 1 else ''} filled by the build"})
                if rims:
                    across = ", ".join(format(d_["size"], ".3g") for d_ in rims[:3])
                    self._patched[o.name] = (f"{len(rims)} open rim{'s' if len(rims) != 1 else ''} that "
                                             f"{'are' if len(rims) != 1 else 'is'} not flat ({across} studs across)")
            if w > 1e-4:
                bm = _bevel_checked(bm, w, math.radians(60), segments=1)
                o["kit_cut_bevel"] = 0.0
            if _mesh_faults(bm)[0]:
                # STILL open: a seam never welded (points on each other, a rounding error apart) is welded here,
                # as a tear is closed - and what is left is READ, so the build says what kind of opening it is
                # and which call closes it (a.repair), where `manifold` only counts edges. A CAD part is left to
                # its code (its own normals ride on its points).
                # ... and so is an asset that said it is not a solid (require_manifold=False: its seams may be
                # split on purpose - cards on one spine)
                solid = self.limits.get("require_manifold", True) and not o.get("kit_brep_normals")
                bm, welded, _capped, found = _repair_bm(bm, 1e-5 if solid else 0.0, False)
                if welded:
                    self.design.setdefault("repaired", []).append({
                        "part": o.name, "open_edges": int(before[0]), "welded": int(welded), "capped": 0,
                        "said": f"{welded} seam point{'s' if welded != 1 else ''} welded"})
                if _mesh_faults(bm)[0]:
                    self._open_parts[o.name] = (rbx_repair.said(found) or f"{_mesh_faults(bm)[0]} open edges") + (
                        f' (left open as named: {", ".join(self._kept_open[o.name])} - a named opening in a wall '
                        'with no thickness: a.two_sided gives the wall its back and keeps the opening)'
                        if self._kept_open.get(o.name) else "")
            if _mesh_faults(bm) != before or w > 1e-4:
                bm.to_mesh(o.data)
            bm.free()
        # a jointed part (magazine in its well, slide on its rails) connects THROUGH its joint: clearance is
        # intended, so it is not "floating" (the mechanism check covers it instead)
        t = self._lap("seams", t)
        self.design["allow_floating"] = set(self.design.get("allow_floating", ())) | {
            o.name.split("~")[0] for o, g in self.parts if g in self.joints
        }
        # lines baked on wood (floater seams) are named by the critic with the grooves carved into it
        self.design["wood_lines"] = rbx_quality.wood_lines(self.parts, self.mats, self._floater_parts,
                                                           self.design.get("internal", set()), self.floater_depth)
        # (a floater's material is baked into the maps too: the pbr check judges it with the parts' own)
        self.design["floater_materials"] = {m.name for o, _g in self._floater_parts for m in o.data.materials if m}
        design, facts = rbx_critic.critique(self.parts, self.mats, self.design)
        design += self.checks
        if self.expects:
            stated = rbx_precision.check_expectations(self.parts, self.expects, 0.02)
            design += stated
            facts["expectations"] = f"{sum(1 for c in stated if c['ok'])}/{len(stated)} hold"
        # deep checks, part by part (visibility, fasteners in mid-air, clear paths, the design spec)
        import rbx_inspect

        t = self._lap("critique", t)
        deep, deep_facts, world = rbx_inspect.run(self, self.parts, self.design.get("internal", set()), BL_FROM_RBX)
        if self.strip:  # the take-apart order: each step clear, every part off by the end (rbx_strip)
            import rbx_strip  # noqa: PLC0415

            probs, sfacts, soff, shist = rbx_strip.check(self.parts + self._floater_parts, self.strip["plan"],
                                                        self.strip["base"], asset=self.name)
            facts["disassembly"] = sfacts
            try:
                facts["disassembly"]["sheet"] = _rel(rbx_strip.sheet(
                    self, self.parts + self._floater_parts, self.strip["plan"], soff,
                    os.path.join(RENDERS, f"{self.name}_strip.png"), history=shist))
            except Exception as e:  # noqa: BLE001 — the picture is for the eye; the check stands without it
                facts["disassembly"]["sheet"] = f"not rendered: {type(e).__name__}: {e}"
            squeezed = [r["squeezed"] for r in sfacts["steps"] if r.get("squeezed")]  # (soft parts: said, never silent)
            deep.append(rbx_critic._check(
                "disassembly", not probs, probs[:4] or f"{len(self.strip['plan'])} steps, every part comes off"
                + (f"; soft parts squeezed: {'; '.join(squeezed[:3])}" if squeezed else ""),
                "every step comes out clear; every part taken apart by the end",
                "; ".join(probs[:3]) + f" — the steps: build/renders/{self.name}_strip.png",
                "error" if self.quality in ("hero", "aaa") else "warn"))
        t = self._lap("deep_checks", t)
        design += deep
        for name_, c_ in sorted(self._chains.items()):   # (a.reach: every pose its script named can be taken)
            bad_ = [p_["problem"] for _n, p_ in sorted(c_["poses"].items()) if p_["problem"]]
            design.append(rbx_critic._check(
                "reach", not bad_, f"{name_}: {len(c_['poses']) - len(bad_)} of {len(c_['poses'])} poses met",
                "every named pose within a fiftieth of a stud", "; ".join(bad_[:3])))
        for name_, c_ in sorted(self._cloths.items()):   # (a.cloth: it came to rest on what it was laid over)
            design.append(rbx_critic._check(
                "cloth", c_["problem"] is None,
                f"{name_}: {c_['resting']:.0%} of it rests on {', '.join(c_['over']) or 'nothing'}, "
                f"{c_['through']:.0%} inside it", "resting on what it was laid over, not inside it",
                c_["problem"] or ""))
        for part_, f_ in sorted(self._fractures.items()):   # (a.fracture: the pieces add up to the part)
            design.append(rbx_critic._check(
                "fracture", f_["problem"] is None,
                f"{part_}: {len(f_['pieces'])} pieces holding {f_['held']:.0%} of it",
                f"within {rbx_fracture.VOLUME_TOL:.0%} of the part's volume, no piece empty", f_["problem"] or ""))
        if not self.geo:   # (what the model costs to draw, past its triangles: draws, see-through layers)
            design += self._batch_checks()
        facts["deep"] = deep_facts
        # the PLAN: the owner's brief as data (how players see it, the hero features and how each gets made), every
        # hero feature's route, and whether some picture shows it at >= 2 px/mm (rbx_plan)
        brief, cov, plan_checks = self._plan()
        if brief:
            facts["brief"] = brief
        if cov["rows"] or cov["features"]:
            facts["coverage"] = cov
        hero_table = rbx_plan.routes_table((brief or {}).get("hero_features") or [], cov)
        design += plan_checks
        # THE CONVENTIONS (rbx_conventions): names the game can index; the origin on the model
        named_ = [rbx_conventions.name_problem("group", g_) for g_ in sorted({g_ for _o, g_ in self.parts})]
        named_ += [rbx_conventions.name_problem("material", m_) for m_ in sorted(self.mats)
                   if not str(m_).startswith("gen_")]
        named_ = [n_ for n_ in named_ if n_]
        if named_:
            design.append(rbx_critic._check(
                "naming", False, named_[:6], "groups and materials named like identifiers",
                "; ".join(named_[:3]) + " - the group's name is the spawned part's name in the game and the "
                "manifest's key", "warn"))
        box_ = [BL_FROM_RBX.inverted() @ (o_.matrix_world @ Vector(c_)) for o_, _g in self.parts
                if o_.type == "MESH" for c_ in o_.bound_box]
        # (an R6 outfit is modelled ON the body standing at the origin - a hat sits 4.5 studs up by design)
        worn_ = any(g_ in rbx_conventions.R6_GROUPS for _o, g_ in self.parts)
        if box_ and not worn_:
            lo_ = tuple(round(min(p_[i] for p_ in box_), 3) for i in range(3))
            hi_ = tuple(round(max(p_[i] for p_ in box_), 3) for i in range(3))
            agree_, self._agree_facts = self._agree_check(lo_, hi_)   # (his D-R01: the references, together)
            design.extend(agree_)
            off_ = rbx_conventions.pivot_problem(lo_, hi_)
            if off_:
                design.append(rbx_critic._check("pivot", False, off_, "the origin on the model", off_, "warn"))
            if self._module:   # (a.module: a kit's piece snaps - whole cells, from a grid point)
                snap_ = rbx_trim.module_problem(lo_, hi_, self._module)
                self._module_cells = rbx_trim.cells(lo_, hi_, self._module)
                if self._module_family and not snap_:   # (a family's sides: only a module that is on its grid)
                    self._module_sides_got, snaps_ = self._module_sides(lo_, hi_)
                    for n_, p_ in snaps_.items():
                        self.anchors.setdefault(n_, p_)
                if snap_:
                    design.append(rbx_critic._check("module_grid", False, snap_, "whole cells from a grid point",
                                                    snap_, "error"))
        mates_, self._mate_facts = self._mates_check()   # (a.socket / a.mate: measured on the parts as built)
        if mates_:
            design.append(mates_)
        if getattr(self, "_socket_size_warn", None):   # (a size said that its part does not measure)
            design.append(self._socket_size_warn)
        shut_ = self._ways_check([(o_, o_.name) for o_, _g in self.parts], "parts")
        if shut_:   # (a named opening - a.open_way - that a part as MODELLED stands in)
            design.append(rbx_critic._check(
                "open_ways", False, shut_[:6], "every named opening open from end to end",
                "an opening the script named (a.open_way) is not open: cut it through (a.cut(..., through=True), "
                "a bore in the a.cad part), or move the part that stands in it - or take the a.open_way out if the "
                "design changed", "error"))
        openings = self._openings_check()   # (which part is open, what kind of opening, which call closes it)
        if openings:
            design.append(openings)
        if self._patched:   # (a torn-out patch that was not flat, filled flat by the build: closed, not right)
            copies_ = {c.name for cs in self._copies.values() for c in cs}
            rows_ = [f"{n}: {said}" for n, said in sorted(self._patched.items()) if n not in copies_]
            if rows_:
                design.append(rbx_critic._check(
                    "patched", False, rows_[:6], "no opening filled with a shape that is not the part's",
                    "the build filled an opening whose rim is not flat with a patch across it: the part is "
                    "closed, and that patch is not its true surface. Look at it there; build the missing faces "
                    "in the part's own script (the same points on both sides), or model the part as a solid",
                    "warn"))
        held = next((c for c in plan_checks if c.get("name") == "methods"), None)
        if held:   # (the methods lock holds this piece: said in the facts whether it passed or not)
            facts["methods"] = {"held": True, "ok": bool(held["ok"]), "value": held["value"]}
        # THE BLOCKOUT the owner approved (kit blockout: <name>.blockout.json beside the script): its proportions are
        # what he said yes to — a model whose size has moved since is said so, before more detail is built on it
        cs_ = [o.matrix_world @ Vector(c) for o, _g in self.parts for c in o.bound_box]
        drift = rbx_plan.blockout_drift(
            os.path.join(os.path.dirname(rbx_plan.brief_path(self.name, self.script_path, REPO)),
                         f"{self.optimize_of or self.name}.blockout.json"),
            # (Roblox studs: x across, y up, z along — Blender's x, z, y)
            [max(c[i] for c in cs_) - min(c[i] for c in cs_) for i in (0, 2, 1)] if cs_ else None,
            self.optimize_of or self.name,
            rbx_plan.approved_stage(os.path.join(REPO, "board", "locks.json"), self.optimize_of or self.name,
                                    "blockout"))
        if drift:
            design.append(drift)
        if self.quality in ("hero", "aaa") and not self.optimize_of:  # (hero/aaa discipline; a game version's is
            # its master's: same parts, same answers)
            # the forced per-part review: every family answered, re-answered when it changes
            fams = rbx_inspect.families(self.parts)
            fps = rbx_inspect.fingerprints(fams)
            review_path = os.path.join(os.path.dirname(rbx_plan.brief_path(self.name, self.script_path, REPO)),
                                       f"{self.name}.parts.md")   # (beside the build script, as its brief)
            todo, fix, stale, norefs = rbx_inspect.sync_review(self, fams, review_path, fps, repo=REPO)
            facts["part_review"] = {"families": len(fams), "todo": todo, "fix": fix, "changed": stale,
                                    "no_reference": norefs}
            if self.preview or self.geo:  # tiles on demand: a --geo check renders just the families that changed
                _index, n_tiles = rbx_inspect.part_tiles(self, fams, os.path.join(RENDERS, "parts", self.name), world,
                                                         fps=fps, todo=todo + fix, changed_only=self.geo)
                facts["part_review"]["tiles_rendered"] = n_tiles
            sheets = (f"build/renders/parts/{self.name}_parts_todo.png (just these; every part: {self.name}_parts_*.png)"
                      if self.preview or self.geo else "the part sheets (run without --fast to render them)")
            design.append(rbx_critic._check(
                "part_review", not todo and not fix and not norefs,
                (todo + fix + sorted(norefs))[:8] or f"{len(fams)} part families answered, each from its picture",
                "every part answered from a reference picture, none 'fix'",
                (f"{len(todo)} part(s) unanswered{f' ({len(stale)} changed since reviewed)' if stale else ''}: "
                 f"{', '.join(todo[:8])}" if todo else "") + ("; " if todo and fix else "") +
                (f"{len(fix)} marked fix: {', '.join(fix[:6])}" if fix else "") +
                (("; " if todo or fix else "") + f"{len(norefs)} answered WITHOUT a reference picture: "
                 + ", ".join(f"{k} ({v[0]})" for k, v in sorted(norefs.items())[:5])
                 + f" — find one (the part on the real object, else the closest similar part): lune run kit refs "
                 f"parts {self.name}" if norefs else "") +
                f" — look at {sheets} and answer each line in "
                f"{_rel(review_path)} (real | attaches | works | verdict), from the references",
                "error" if self.quality in ("hero", "aaa") else "warn"))
        t = self._lap("part_review", t)
        self._labels = rbx_precision.label_points(self.parts)
        # (the surface as baked: an unasked round on the high-and-low route is none - _edge_round - never "auto")
        part_stats = rbx_quality.collect(self.parts, self.mats, {**self.surface, "edge_radius": self._edge_round()},
                                         self.quality, self._floater_parts,
                                         self.design.get("internal", set()), self.floater_depth)
        facts["floaters"] = len(self._floater_parts)
        if self.design.get("style_refs"):
            facts["style_refs"] = list(self.design["style_refs"])
        self._region_boxes = self._regions_from_parts()
        self._maps_by_need()   # (a hero's maps sized to where it is seen: before every rule that reads a map's size)
        design += self._texel_check()
        inspected = []
        for arg in sys.argv:
            if arg.startswith("--inspect="):
                inspected.append(rbx_precision.render_inspect(self, arg.split("=", 1)[1], RENDERS))
        t = self._lap("stats", t)
        if not self.geo:
            self._members = {}
            for o, g in self.parts:
                self._members.setdefault(g, []).append(o.name)
            for o, g in self._floater_parts:
                self._members.setdefault(g, []).append("floater " + o.name)
            self._scene_gen = self._scene_generation()  # before any join: every part and floater as it was made
            t = self._lap("bake:cache_check", t)
        if self.projections:  # every picture as the bake samples it, framed on the model's silhouette box
            self._proj_prep = rbx_project.prepare_all(self, REPO, geo=self.geo)
            t = self._lap("project:prepare", t)
        results, objs = {}, {}
        manifest = {
            "asset": self.name,
            "space": "roblox studs, Y up, -Z front; center = where each group sits",
            "anchors": {k: list(v) for k, v in self.anchors.items()},
            **({"sockets": {k: {"part": v["part"], "pos": list(v["pos"]), "axis": list(v["axis"]),
                                **({"size": v["size"]} if v["size"] is not None else {})}
                            for k, v in self.sockets.items()},
                "mates": [dict(m_) for m_ in self._mates]} if self.sockets else {}),
            "reference_image": self.ref_image,
            **({"regions_file": _rel(self.regions_path)} if self.regions_path else {}),
            **({"private": True} if self.private else {}),
            **({"stage": "master"} if self.stage == "master" else {}),
            "groups": {},
            "facts": facts,
        }
        # every part's box in the saved .blend's own frame (Blender world, studs), taken before the join: `kit look
        # closeup <asset> --part <name>` frames one part from it (the joined mesh no longer knows its parts)
        bounds = {}
        for o, _g in self.parts:
            try:
                pts = [o.matrix_world @ Vector(c) for c in o.bound_box]
            except ReferenceError:
                continue
            bounds[o.name] = [[round(min(p[i] for p in pts), 4) for i in range(3)],
                              [round(max(p[i] for p in pts), 4) for i in range(3)]]
        manifest["part_bounds"] = bounds
        self._part_names = set(bounds)   # (every part's name, before the joins: a.texel's names are checked on it)
        # every part's faces carry its id (face attribute kit_part, through the join): `kit look edges` renders them
        # as flat colours and compares EVERY part's edges with the art — not a few traced regions (the owner,
        # 2026-10-22: "the edges too of every part of the weapon")
        part_ids = {}
        for k, (o, _g) in enumerate(self.parts, 1):
            me = getattr(o, "data", None)
            if me is None or not hasattr(me, "attributes") or not len(getattr(me, "polygons", [])):
                continue
            try:
                at = me.attributes.get("kit_part") or me.attributes.new("kit_part", "INT", "FACE")
                at.data.foreach_set("value", [k] * len(me.polygons))
                part_ids[o.name] = k
            except (ReferenceError, RuntimeError, TypeError):
                continue
        manifest["part_ids"] = part_ids
        opt_groups = {}
        if self.optimize_of and not self.geo:
            import rbx_optimize  # noqa: PLC0415
            import rbx_transfer  # noqa: PLC0415

            manifest["master"] = self.optimize_of
            master_tris = {g: sum(len(p.vertices) - 2 for o, gg in self.parts if gg == g and o.type == "MESH"
                                  for p in o.data.polygons) for g in groups}
            total = self.optimize_budget or int(rbx_score.TRI_TARGET[self.quality] * 1.45)  # (under the 1.5x line)
            self._opt_total = total
            self._opt_budget = rbx_optimize.budgets(master_tris, total)
            self._opt_high, self._opt_cage = {}, {}
        for g in groups:
            obj = self._join(g)
            if self._drop_hidden:   # (a.drop_hidden: before the unwrap - the map is not spent on them)
                self._hidden_drop(obj, g)
            t = self._lap("join", t)
            if self.optimize_of and not self.geo:
                # the master's full detail stays as the bake SOURCE; the game mesh is cut to its share of the budget,
                # and how far its surface moved is measured before the bake puts the detail back (high-to-low)
                high = rbx_optimize.keep_high(obj, self.collection)
                n_master = rbx_optimize.tris(obj)
                m_open_ = _mesh_faults_of(obj)[0]   # (the master's open edges, before the cut and its mend)
                places_ = self._protect_places()
                to_obj_ = obj.matrix_world.inverted() @ BL_FROM_RBX
                rbx_optimize.reduce(obj, self._opt_budget[g],
                                    use_retopo="*" in self.optimize_retopo or g in self.optimize_retopo,
                                    protect=[(tuple(to_obj_ @ Vector(p_)), r_) for _n, p_, r_, h_ in places_ if h_],
                                    form=self.design.get("form"))
                n_game = self._mend(obj)
                if places_:   # (measured on what the reduction left: a place belongs to the group whose surface is there)
                    got_ = rbx_optimize.place_deviation(
                        high, obj, [(tuple(BL_FROM_RBX @ Vector(p_)), r_) for _n, p_, r_, _h in places_])
                    for (n_, _p, _r, _h), f_ in zip(places_, got_):
                        was_ = self._protect_found.get(n_)
                        if f_["p99"] is not None and (was_ is None or was_["p99"] is None
                                                      or f_["points"] > was_["points"]):
                            self._protect_found[n_] = {**f_, "group": g, "spared": int(obj.get("kit_protected", 0))}
                        elif was_ is None:
                            self._protect_found[n_] = {**f_, "group": g, "spared": 0}
                if "kit_protected" in obj:   # (the reduction's own note: never a property of the exported mesh)
                    del obj["kit_protected"]
                dev = rbx_optimize.deviation(high, obj, getattr(self, "mm_per_stud", None))
                cage = rbx_transfer.cage(dev.pop("p99_studs"), getattr(self, "mm_per_stud", None))
                self._opt_high[g], self._opt_cage[g] = high, cage
                g_open_ = _mesh_faults_of(obj)[0]
                opt_groups[g] = {"master_tris": n_master, "game_tris": n_game, **dev,
                                 # (a mend that closed what the master leaves open: the game passes where its master
                                 #  fails - said, card b7qe)
                                 **({"master_open_edges": int(m_open_), "game_open_edges": int(g_open_)}
                                    if m_open_ else {}),
                                 "reduce": obj.get("kit_reduce", "decimate"),
                                 # (its simulated levels; which RenderFidelity it gets: facts.fidelity)
                                 "lod": {k_: v_ for k_, v_ in self._lod.setdefault(g, rbx_optimize.lod_preview_kept(
                                     obj, getattr(self, "mm_per_stud", None), self._lod_cache_dir())[0]).items()
                                     if k_ not in ("render_fidelity", "why")},
                                 "cage_mm": round(cage * (getattr(self, "mm_per_stud", None) or rbx_transfer.MM_PER_STUD), 2)}
                t = self._lap("optimize", t)
            elif self.low_budget and not self.geo:
                # the high-and-low route: this group's highs become its bake source; the silhouette is measured
                if self._low_source(obj, g) is not None:
                    t = self._lap("low:source", t)
            if self.geo:
                # the mesh checks that need maps or files (one baked material, UVs, texture sizes) wait for a full build
                res = rbx_validate.validate_mesh(obj, self.limits)
                res["checks"] = [c for c in res["checks"] if c["name"] not in GEO_SKIP]
                results[g] = res
                objs[g] = obj
                continue
            trim_checks = []
            laid_ = self._trim_lay(obj, g) if self._trims else None
            if laid_ is not None:   # (a.trim: the group takes a trim sheet's maps - nothing of its own is baked)
                self._seams_refused(obj, "by its trim sheet's bands")
                cached, trim_checks = (laid_[0], 1.0, 0.0), laid_[1]
            else:
                cached = self._bake_cached(obj, g)
            if cached is None:
                try:
                    if not self._raw_open(obj, g):   # (else: the UVs its kept passes were baked on are on it)
                        self._unwrap(obj, g)
                        if self._trim_spec:   # (a trim sheet's strips lie on their bands, not where a packer puts them)
                            self._sheet_uvs(obj)
                    self._raw_uv(obj, g)
                    t = self._lap("unwrap", t)
                    if g in self._low:   # the low takes a baked normal map: hard edges only where its UVs split
                        self._low[g]["shading"] = self._hard_edges_on_seams(obj)
                    cached = self._bake(obj, g)
                    self._raw_close(obj, g)
                finally:
                    self._raw = None
            elif g in self._low:
                self._low[g]["shading"] = "as baked (the bake cache's mesh: hard edges only where its UVs split)"
            if g in (getattr(self, "_opt_high", None) or {}):
                src_ = self._opt_high.pop(g)
                if self.low_budget and g in self._low:   # (kept for <name>_high.blend: game_fidelity's master)
                    self._low_keep = getattr(self, "_low_keep", []) + [src_]
                else:
                    bpy.data.objects.remove(src_)
            textures, alpha, glow = cached
            if self._paint_specs:   # (a.vertex_paint: the same paint in the mesh's vertex colours, for the file)
                self._paint_attr(obj, g)
            cut_ = self._cut_out(obj, g, textures) if self._cutouts else None
            if cut_:   # (a.cutout: the group's colour map is the CUT one - its alpha says where these parts show)
                self._cut_groups[g] = cut_[0]
                textures = dict(textures, color=cut_[1])
            first = next(iter(textures.values() if isinstance(textures, dict) else textures), None)
            if first:   # the size the summary names is the baked FILE's, never the number the build meant to use
                self._map_px[g] = _png_side(first if os.path.isabs(first) else os.path.join(REPO, first))
            t = self._lap("bake", t)
            fbx = self._export(obj)
            glb_, glb_wrong_ = None, None
            if self._also_glb and not self.geo:   # (a.also_gltf: the same group as a .glb, read back)
                glb_, glb_wrong_ = self._export_glb(obj, fbx)
                self._glb_made += 1
            t = self._lap("export", t)
            results[g] = rbx_validate.validate_mesh(obj, self.limits)
            # THE CONVENTIONS on the way into the engine (rbx_conventions): the file read back, the normal map
            back_ = self._read_back(obj, fbx, g)
            results[g]["checks"].append(rbx_validate._check(
                "export_read_back", back_ is None, back_ or "the same mesh", "the exported file reads back as the "
                "mesh that was exported", f"{g}: {back_} - the model would arrive in Roblox wrong; the exporter's "
                "settings (Asset._fbx) or the group's own transform" if back_ else ""))
            if glb_:
                results[g]["checks"].append(rbx_validate._check(
                    "gltf", glb_wrong_ is None, glb_wrong_ or "the same triangles", "the .glb reads back as the "
                    "group that was exported", f"{g}: {glb_wrong_} - the .glb is not this model; the FBX is still "
                    "the one the game is built from" if glb_wrong_ else ""))
            leans_, green_ = self._normal_said(textures)
            results[g]["checks"].append(rbx_validate._check(
                "normal_convention", leans_ is None, leans_ or rbx_conventions.NORMAL_SAID,
                rbx_conventions.NORMAL_SAID, f"{g}: the normal map is not one Roblox reads right - {leans_}"
                if leans_ else "", "warn"))
            # (its green, read from its own slopes: an ERROR when it clearly points the DirectX way - every bump
            # would light from below in the game; most baked maps do not show it, and then nothing is claimed)
            results[g]["checks"].append(rbx_validate._check(
                "normal_green", green_ is None, green_ or "OpenGL, or not shown by the map",
                "the green points up (OpenGL), as Roblox reads it", f"{g}: {green_}" if green_ else ""))
            t = self._lap("conventions", t)
            bad_ = [f"{r_['part']}: the {'fade' if r_.get('soft') else 'cut'} takes "
                    f"{'nothing' if r_['cut'] <= 0.001 else 'everything'} "
                    f"({r_['cut'] * 100:.1f}% of its map)" for r_ in self._cut_groups.get(g) or []
                    if r_["cut"] <= 0.001 or r_["cut"] >= 0.999]
            if g in self._cut_groups:
                cut_names = {r_["part"] for r_ in self._cut_groups[g]}
                rest_ = [n_ for n_ in list(obj.get("kit_parts") or []) if n_ not in cut_names]
                if rest_:   # (Roblox's cut-out mode is a whole mesh's: the uncut parts of the group pay for it too)
                    results[g]["checks"].append(rbx_validate._check(
                        "cut_group", False, f"{len(rest_)} part(s) that are not cut share the group "
                        f"({', '.join(rest_[:4])})", "cut parts in a group of their own",
                        'the cut-out mode is set for the whole group\'s mesh: give the cut parts group="cut" (a '
                        "group of their own), so the solid parts stay plain opaque", "warn"))
            flat_ = [(r_["part"], r_.get("kind")) for r_ in self._cut_groups.get(g) or []
                     if r_.get("soft") and r_.get("kind") in ("cut", "even")]
            if flat_:   # (a.fade that is not a fade: only clear and solid, or one degree everywhere)
                why_ = {"cut": "is only clear and solid: that is a cut-out - a.cutout does it with a hard edge, "
                               "sorted by depth, with no blending cost",
                        "even": "is one degree everywhere: that is the part's own transparency - "
                                "a.material(alpha=...) says it with no map"}
                results[g]["checks"].append(rbx_validate._check(
                    "fade_grades", False, [f"{p_} ({k_})" for p_, k_ in flat_[:6]], "three degrees of solid or more",
                    "; ".join(f"{p_} {why_[k_]}" for p_, k_ in flat_[:3])
                    + " - or give the rule a slope (lambda p: p[1] / 3.0)", "warn"))
            rows_ = self._cut_groups.get(g) or []
            if any(r_.get("soft") for r_ in rows_) and any(not r_.get("soft") for r_ in rows_):
                results[g]["checks"].append(rbx_validate._check(   # (one mesh, one mode: the fade's blending)
                    "fade_mixed", False,
                    f"{', '.join(r_['part'] for r_ in rows_ if not r_.get('soft'))[:80]} cut, "
                    f"{', '.join(r_['part'] for r_ in rows_ if r_.get('soft'))[:80]} faded",
                    "cut parts and faded parts in groups of their own",
                    "a group is one mesh with one mode: with a faded part in it the whole group is BLENDED, and the "
                    "cut parts lose their hard, depth-sorted edge - give the faded parts a group of their own",
                    "warn"))
            if bad_:   # (a.cutout that cut no outline: the rule or the picture does not meet the part)
                results[g]["checks"].append(rbx_validate._check(
                    "cutout", False, bad_[:6], "some of the part stays, some goes",
                    "the rule or the picture does not meet the part: a keep= rule is asked the point in the "
                    "model's frame (studs, where the part stands); a picture is laid on the part's own plane, "
                    "upright - solid where it has alpha, or where it is dark"))
            import rbx_optimize  # noqa: PLC0415

            if self._trim_spec:   # (a trim sheet: its maps made to repeat along their length, and held to it)
                textures, sheet_facts, sheet_checks = self._sheet_finish(g, textures)
                self._trim_spec["facts"] = sheet_facts
                results[g]["checks"] += sheet_checks
            results[g]["checks"] += trim_checks
            results[g]["checks"] += self._generated_topology(g)
            results[g]["checks"] += self._r6_wear_checks(obj, g)
            seam_facts, seam_checks = (None, []) if g in self._trim_groups else self._seam_check(obj, g, textures)
            if seam_facts:   # THE MAP ACROSS ITS SEAMS: the same line of the surface, the same colour on both sides
                self._seams[g] = seam_facts
                results[g]["checks"] += seam_checks
            uv_facts, uv_checks = self._uv_check(obj, self._map_px.get(g) or self.group_tex.get(g, self.tex))
            if uv_facts:   # THE MAP ITSELF: faces lying on each other by accident, texels pulled long
                self._uv_checked[g] = uv_facts
                results[g]["checks"] += uv_checks
            if (self._low.get(g) or {}).get("cage_set"):   # A CAGE THE SCRIPT SET: never under its high's need
                results[g]["checks"] += self._cage_checks(g, self._low[g]["cage_set"])
            miss_facts, miss_checks = self._bake_misses(obj, g) if g in self._low and not self.geo else (None, [])
            if miss_facts:   # THE RAYS THAT FOUND NOTHING: texels the bake left black or filled from a neighbour
                self._low[g]["bake_misses"] = miss_facts
                results[g]["checks"] += miss_checks
            results[g]["checks"] += self._cross_checks(g)
            if self._style_specs:   # A STYLISED LOOK: the painted light, read off the colour map as written
                results[g]["checks"] += self._style_check(obj, g, textures)
            topo_facts, topo_checks = self._topology_check(obj, g) if not self.optimize_of else (None, [])
            if topo_facts:   # THE TOPOLOGY: spent on nothing, needles, poles, never seen, the shading asked
                self._topology[g] = topo_facts
                results[g]["checks"] += topo_checks
            placed_facts, placed_checks = self._seams_placed_check(obj)
            if placed_facts:   # PLACED SEAMS: every piece the author's cuts leave lies flat
                self._seam_facts[g] = placed_facts
                results[g]["checks"] += placed_checks
            td = rbx_optimize.texel_density(obj, self.group_tex.get(g, self.tex), getattr(self, "mm_per_stud", None))
            if td:   # TEXEL DENSITY: one even sharpness over the model (a blurred part beside a sharp one reads wrong)
                self._texel[g] = td
                results[g]["checks"].append(rbx_validate._check(
                    "texel_density_spread", td["spread"] <= 2.5, td["spread"], 2.5,
                    f"some faces get {td['spread']}x the texels of others (p10 {td['p10']} / p90 {td['p90']} px/m): "
                    "unwrap with the islands scaled by their surface (one texel density), or give the blurred part "
                    "its own group", "warn"))
                if g in self._uv_parts:   # (UVs by part: the map's texels under a face, copies once - never their sum)
                    td["coverage"] = self._uv_parts[g]["use"]
                results[g]["checks"].append(rbx_validate._check(
                    "uv_coverage", td.get("coverage", 1.0) >= UV_COVERAGE_MIN, td.get("coverage"), UV_COVERAGE_MIN,
                    f"the faces cover only {td.get('coverage', 0):.0%} of the {g} map — the rest is island padding: "
                    "every surface bakes blurry (Scarborough Fair: 4%, 1.1 px/mm, 'not clean'); fewer, larger islands "
                    "(merge tiny parts into one, or give the small details their own group / map)", "warn"))
            objs[g] = obj
            fid_, fid_checks = self._fidelity_of(obj, g)   # THE GAME'S SETTINGS: collision shape, level of detail
            self._fidelity[g] = fid_
            results[g]["checks"] += fid_checks
            manifest["groups"][g] = {
                "fbx": fbx,
                "textures": textures,
                "tris": results[g]["tris"],
                "size_studs": results[g]["size_studs"],
                "center": rbx_validate.center_studs(obj),
                "transparency": round(1 - alpha, 3),
                "emissiveStrength": glow,
                **({"alpha_mode": "Transparency"} if g in self._cut_groups else {}),
                # (a.fade: the map's alpha is BLENDED, not cut by - the game gives the part a hair of transparency)
                **({"alpha_soft": True} if any(r_.get("soft") for r_ in self._cut_groups.get(g) or []) else {}),
                "collision_fidelity": fid_["collision"],
                **({"glb": glb_} if glb_ else {}),
                **({"physics": dict(self._physics[g])} if g in self._physics else {}),
                "normal_convention": rbx_conventions.NORMAL_SAID,
                **({"render_fidelity": fid_["render"]} if "render" in fid_ else {}),
                **({"mesh_maps": self._mesh_maps_of(obj, g)} if self._maps_out else {}),
                **({"trim": self._trim_groups[g]} if g in self._trim_groups else {}),
            }
            if g in self._trim_groups:
                # (a trimmed group's UVs run past the map's edge and lie on each other ON PURPOSE - the sheet
                # repeats, and every part shares it: the checks of a baked layout do not apply to it)
                results[g]["checks"] = [c_ for c_ in results[g]["checks"] if c_["name"] not in TRIM_SKIP]
        if self.optimize_of and not self.geo and self._protect_found:
            import rbx_optimize  # noqa: PLC0415

            radius_ = {n_: r_ for n_, _p, r_, _h in self._protect_places()}
            within_ = {n_: (self._protected.get(n_) or {}).get("within") for n_ in radius_}
            lost_ = [w_ for w_ in (rbx_optimize.protect_problem(n_, f_, radius_[n_], within_[n_])
                                   for n_, f_ in sorted(self._protect_found.items())) if w_]
            manifest["protected"] = {n_: {"studs_off": None if f_["p99"] is None else round(f_["p99"], 4),
                                          "holds": round(rbx_optimize.protect_bar(radius_[n_], within_[n_]), 4),
                                          "group": f_["group"], "points_spared": f_["spared"]}
                                     for n_, f_ in sorted(self._protect_found.items())}
            self._protect_said = (len(self._protect_found) - len(lost_), len(self._protect_found))
            if lost_:   # (a.protect / a.socket: a place the game version did not keep)
                design.append(rbx_critic._check(
                    "protected", False, lost_[:6], "every protected place kept by the game version",
                    "; ".join(lost_[:3]) + " - a larger budget (--budget=), no --retopo for this model (a "
                    "retopology spares nothing), or the feature in a group of its own", "error"))
        if self._ways and not self.geo:
            # the same openings on what is EXPORTED: after the join and the game version's reduction (each one
            # that was open on the parts: a fault is said once)
            still_ = {n_ for n_ in self._ways if not self._ways_seen.get(n_, {}).get("parts")}
            shut_ = self._ways_check([(o_, g_) for g_, o_ in objs.items()], "export", still_)
            if shut_:
                design.append(rbx_critic._check(
                    "open_ways", False, shut_[:6], "every named opening open from end to end in the exported mesh",
                    "an opening the script named (a.open_way) was open on the parts and is CLOSED in the exported "
                    "mesh: the game version's reduction filled it (a retopology rebuilds the surface and loses a "
                    "fine bore) - a larger budget, no --retopo for this model, or the bored part in a group of "
                    "its own that keeps its triangles", "error"))
        for said_, call_ in ((self._collision_said, "collision"), (self._detail_said, "detail")):
            # (a shape-only round, --geo, exports no group: nothing to hold a declaration against)
            lost_ = [] if self.geo else sorted(n_ for n_ in said_ if n_ not in manifest["groups"])
            if lost_:   # (a declaration for a group the model does not have: a typo would pass in silence)
                raise ValueError(f"a.{call_}: no group named {', '.join(lost_)} - the model's groups are "
                                 f"{', '.join(sorted(manifest['groups']))}")
        self._high_blend = None
        if self.low_budget and not self.geo and getattr(self, "_low_keep", None):
            # the HIGH as its own file (every group's bake source + the high-only parts): what game_fidelity holds the
            # low against, and what the owner can open beside it
            # (a copy of the whole file with only the high shown: game_fidelity reads visible meshes alone — Blender
            # 5.2's partial write of a new scene, bpy.data.libraries.write, crashed in BKE_view_layer_copy_data)
            path_ = os.path.join(EXPORTS, f"{self.name}_high.blend")
            show = set(self._low_keep) | {f for f, _g in self._floater_parts if f.name in bpy.data.objects}
            # a part with no high (an a.box / a.text / an imported mesh beside the CAD parts) and a group with none:
            # their own surface is their best — shown too, or game_fidelity holds the low against nothing there
            own_pieces = []
            for g_, o_ in objs.items():
                if g_ not in self._low:
                    show.add(o_)
                    continue
                with_high = {h.name.replace("~high", "") for h, hg in self._high_parts if hg == g_}
                own_ids = {i for i, n in enumerate(o_.get("kit_parts") or []) if str(n) not in with_high}
                src_ = bpy.data.objects.get(f"{o_.name}_SRC")
                if src_ is not None and src_.get("kit_own_parts"):   # (its source carries them already: _low_source)
                    continue
                if not own_ids or o_.data.attributes.get("kit_part") is None:
                    continue
                piece = o_.copy()
                piece.data = o_.data.copy()
                piece.name = f"{o_.name}_OWN"
                self.collection.objects.link(piece)
                bm_ = bmesh.new()
                bm_.from_mesh(piece.data)
                lay_ = bm_.faces.layers.int.get("kit_part")
                bmesh.ops.delete(bm_, geom=[f_ for f_ in bm_.faces if f_[lay_] not in own_ids], context="FACES")
                bm_.to_mesh(piece.data)
                bm_.free()
                own_pieces.append(piece)
                show.add(piece)
            was = [(o, o.hide_render, o.hide_get()) for o in self.scene.objects if o.type == "MESH"]
            for o, _hr, _hv in was:
                o.hide_render = o not in show
                o.hide_set(o not in show)
            try:
                bpy.ops.wm.save_as_mainfile(filepath=path_, check_existing=False, copy=True)
                self._high_blend = path_
            except (OSError, RuntimeError) as e:
                print(f"[low] the high could not be written: {e}")
            for o, hr, hv in was:
                o.hide_render = hr
                o.hide_set(hv)
            for o in self._low_keep + own_pieces:
                if o.name in bpy.data.objects:
                    bpy.data.objects.remove(o)
            self._low_keep = []
        for f, _g in self._floater_parts + self._high_parts:   # (bake sources only: never exported, never saved)
            if f.name in bpy.data.objects:
                bpy.data.objects.remove(f)
        if self.low_budget and not self.geo and objs:
            # the high-and-low route's record and its gates: the low's triangles against the budget (it fails the
            # build, like Roblox's cap), each group's silhouette (warns), RenderFidelity from the LOD simulation
            import rbx_optimize  # noqa: PLC0415

            mm_ = getattr(self, "mm_per_stud", None)
            low_tris = sum(rbx_optimize.tris(o) for o in objs.values())
            for g_, o_ in objs.items():
                # (the level of detail was chosen with the group's other game settings: _fidelity_of)
                rec = self._low.setdefault(g_, {"low_tris": rbx_optimize.tris(o_), "high": False})
                rec["render_fidelity"] = (self._fidelity.get(g_) or {}).get("render")
                sil = rec.get("silhouette_mm")
                if sil and g_ in results:
                    results[g_]["checks"].append(rbx_validate._check(
                        "silhouette", sil["p95_mm"] <= LOW_SILHOUETTE_MM, sil["p95_mm"], LOW_SILHOUETTE_MM,
                        f"the low's surface sits up to {sil['p95_mm']} mm (95%) / {sil['max_mm']} mm from its high's "
                        f"in {g_}: finer low facets there (a.cad(..., low={{'tol': 0.3}})) or the high's round kept",
                        "warn"))
            facts["low"] = {"budget": self.low_budget, "tris": low_tris, "silhouette_line_mm": LOW_SILHOUETTE_MM,
                            "groups": self._low}
            design.append(rbx_critic._check(
                "low_budget", low_tris <= self.low_budget, low_tris, self.low_budget,
                f"the low has {low_tris} triangles over its budget {self.low_budget}: coarser low facets "
                "(a.cad(..., low={'tol': 1.0})), a part of the high only (low=False), or Asset(low=<budget>)"))
        if self.strip and not self.geo and objs:  # the assembly: every part its own mesh, its maps kept
            import rbx_strip  # noqa: PLC0415

            asm = os.path.join(EXPORTS, f"{self.name}_assembly.fbx")

            def _turned_fbx(path_, _fbx=self._fbx):
                sel = [o for o in bpy.context.selected_objects]
                for o in sel:
                    o.data.transform(UPLOAD_TURN)  # (Roblox's import turns it back, as for every export)
                _fbx(path_)

            names = rbx_strip.export(self, objs, asm, _turned_fbx)
            manifest["assembly"] = {"fbx": _rel(asm), "parts": len(names)}
            t = self._lap("export:assembly", t)
        if not self.geo:  # (measured on the baked maps: a --geo check bakes none)
            design += self._rough_check(facts)
        if self._contact_facts:   # a.contact: the share of each group's map each kind of use touched
            facts["contacts"] = dict(self._contact_facts)
        if self.design.get("modelled"):   # a.inset / push / loop / round: each part's steps, in order
            facts["modelled"] = self.design["modelled"]
        if self.design.get("repaired"):   # a.repair, and the seams the build welded itself
            facts["repaired"] = self.design["repaired"]
            big_ = [f"{r_['part']}: a flat opening {c_['share']:.0%} of its surface ({c_['size_studs']:g} studs across)"
                    for r_ in self.design["repaired"] for c_ in r_.get("large_capped", [])]
            if big_:   # (a capped opening that large may be a REAL one: a bowl, a cup, a lampshade - card b7qe)
                design.append(rbx_critic._check(
                    "repair_large_cap", False, big_[:4], f"<= {LARGE_OPENING:.0%} of the part's surface",
                    "; ".join(big_[:3]) + " was capped as asked - if it is a real opening (a bowl, a cup, a shade), "
                    "keep it: a.open_way(...) through it before a.repair (or cap=False), and give the part thickness",
                    "warn"))
        if self.design.get("two_sided"):   # a.two_sided: sheets of faces given their backs
            facts["two_sided"] = list(self.design["two_sided"])
        if self._cut_groups:   # a.cutout: each cut part, and how much of its map is cut away
            facts["cutouts"] = {g_: rows_ for g_, rows_ in self._cut_groups.items()}
        if self._ways:   # a.open_way: each named opening, and what closed it where (None: open)
            facts["open_ways"] = {n_: {**w_, **self._ways_seen.get(n_, {})} for n_, w_ in self._ways.items()}
        if self._batch:   # the model's draws (which groups move, are seen through, are solid) and its overdraw
            facts["batch"] = dict(self._batch)
        if self._paint_facts:   # a.vertex_paint: the paint as laid in each group's colour map
            facts["paint"] = dict(self._paint_facts)
            stale_ = [v_["stale"] for _g, v_ in sorted(self._paint_facts.items()) if v_.get("stale")]
            if stale_:   # (a game version whose paint is not its master's map's: the map shows, unsaid before)
                design.append(rbx_critic._check(
                    "paint_stale", False, stale_[:4], "the paint the master's maps were baked with",
                    "; ".join(stale_[:3]), "warn"))
        if self._cloths:   # a.cloth: each cloth as it came to rest - on what, how much of it, how much inside
            facts["cloths"] = {n_: {k_: v_ for k_, v_ in c_.items() if k_ != "problem"}
                               for n_, c_ in sorted(self._cloths.items())}
        if self._style_facts:   # a.stylise: the painted light as laid - where, how many tones, the darkest
            facts["stylised"] = dict(self._style_facts)
        if self._topology:   # each group's game mesh: spent on nothing, needles, poles, never seen, its shading
            facts["topology"] = dict(self._topology)

        if self._dropped:   # a.drop_hidden: the polygons no eye could reach, taken out
            facts["hidden_dropped"] = dict(self._dropped)
        if self.design.get("flat_dropped"):   # a.drop_flat: the vertices that shaped nothing, dissolved
            facts["flat_dropped"] = list(self.design["flat_dropped"])
        if self._seam_facts:   # a.seams: each part's cuts as laid - pieces, edges cut, how much lies stretched
            facts["seams_placed"] = dict(self._seam_facts)
        if self._mask_facts:   # a.mask: how much of each group's surface each placed mask is on
            facts["masks"] = dict(self._mask_facts)
        elif self._mask_specs and self.optimize_of:
            # a GAME version: its maps are the master's, transferred - the masks with them, laid on the master
            # (said, card yp3e: it said nothing), and a.mesh_maps has no passes of its own to write here
            facts["masks"] = {"carried_from": self.optimize_of, "masks": sorted(self._mask_specs),
                              "how": "laid on the master and carried in its transferred maps (kit optimize)",
                              **({"mesh_maps": "none here: the game version's maps are a transfer - read the "
                                               "master's"} if getattr(self, "_maps_out", None) else {})}
        if self._trim_groups:   # a.trim: each group laid into a trim sheet - which sheet, which band a part
            facts["trim"] = dict(self._trim_groups)
        if self._trim_spec and "facts" in self._trim_spec:   # a.trim_sheet: how each map repeats along its length
            facts["trim_sheet"] = {**self._trim_spec["facts"], "bands": sorted(self._trim_spec["bands"])}
        if self._module:
            facts["module"] = {"grid": list(self._module), "cells": getattr(self, "_module_cells", None)}
            if self._module_family:   # (only a family's module: every other keeps its record as it was)
                facts["module"].update(family=self._module_family,
                                       sides=sorted(getattr(self, "_module_sides_got", None) or {}))
        if self._seams:   # each group's colour map across its smooth seams: how much of them shows a step
            facts["seams"] = dict(self._seams)
        if self._fidelity:   # each mesh's collision shape and level of detail in the game, and why
            facts["fidelity"] = dict(self._fidelity)
        if self._uv_checked:   # each group's map: what lies on what by accident, what is stretched
            facts["uv_check"] = dict(self._uv_checked)
        if self._scatter_facts:   # a.scatter: each block's surface, pieces and the distance they keep
            facts["scatters"] = list(self._scatter_facts)
        if self.design.get("sweeps"):   # a.sweep: each swept part's size and volume
            facts["sweeps"] = self.design["sweeps"]
        if self.design.get("deforms"):   # a.bend / twist / taper / conform: each part's deforms, in order
            facts["deforms"] = self.design["deforms"]
        if self._repeat_facts:   # a.repeat: which parts were repeated, how, and how many copies that made
            # (a repeated cutter, or a part fused away or removed, is no part any more: said so)
            facts["repeats"] = {n: v if n in self._copies else {**v, "part": False}
                                for n, v in self._repeat_facts.items()}
        if self._layer_facts:   # a.material(layers=): per group and material, each layer - where, asked, laid
            facts["layers"] = dict(self._layer_facts)
        if self._texel:   # every group's texel density (px per metre / per stud; Roblox's guidance ~51 px a stud)
            facts["texel_density"] = dict(self._texel)
            bar_check, facts["texel_bar"] = self._texel_bar_check()   # ... against what its tier needs where it is seen
            design.append(bar_check)
            if self._map_need:   # the sizes _maps_by_need chose (and the surface it chose them for)
                facts["map_by_need"] = dict(self._map_need)
        if self.stamps and self._texel:   # a stamp too fine for its map bakes as nothing (the ODM's 3 mm screws)
            mm_ = float(self.mm_per_stud or 280.0)
            small = []
            for st in self.stamps:
                td = self._texel.get(st.get("group", "main")) or next(iter(self._texel.values()))
                f_mm = rbx_stamps.finest_mm(st["kind"], (st["size"][0] * mm_, st["size"][1] * mm_),
                                            px_per_mm=st["px_per_mm"], **st["opts"])
                tx = f_mm * td["px_per_m"] / 1000.0
                if tx < 2.5:
                    small.append(f"{st['kind']} at {tuple(round(v, 3) for v in st['at'])}: {f_mm:.1f} mm = {tx:.1f} texels")
            facts["stamps_too_fine"] = small
            design.append(rbx_critic._check(
                "stamp_texels", not small, small[:4] or "every stamp's finest feature covers >= 2.5 texels", ">= 2.5 texels",
                f"{len(small)} stamp(s) finer than their baked map can show ({'; '.join(small[:3])}) — make them bigger, "
                "give their group a larger map (a.group_texture), or model them (rbx_parts)", "warn"))
        casts_ = self.design.get("casts") or []
        if casts_:   # a.cast: the fillet formed (it stands out from the plain union), at a voxel fine enough for it
            never = [f"{c['part']}: no fillet formed (bulge {c['bulge_mm']} mm of {c['fillet_mm']} asked) - its parts "
                     "do not touch or overlap" for c in casts_ if c["bulge_mm"] < 0.1 * c["fillet_mm"]]
            design.append(rbx_critic._check(
                "cast_fillet", not never, never[:4] or "every cast's fillet stands out from its parts' plain union",
                ">= a tenth of fillet_mm", "; ".join(never[:3]) + " - move the parts into each other (a cast joins what "
                "meets) or leave them apart (no a.cast)", "error"))
            coarse = [f"{c['part']}: voxel {c['voxel_mm']} mm for a {c['fillet_mm']} mm fillet" for c in casts_
                      if c["voxel_mm"] > c["fillet_mm"] / 4.0 + 1e-9]
            design.append(rbx_critic._check(
                "cast_voxel", not coarse, coarse[:4] or "every cast meshed at a quarter of its fillet or finer",
                "<= fillet_mm / 4", "; ".join(coarse[:3]) + " - the fillet is drawn by too few voxels (it facets): a "
                "smaller cast (cast the joint's own parts, not the whole model) or a larger fillet", "warn"))
        if self.stamps:   # a.stamp: how many of each kind went into the normal map
            facts["stamps"] = {k: sum(1 for st in self.stamps if st["kind"] == k) for k in sorted({st["kind"] for st in self.stamps})}
        if self._uv_charts:   # (sculpted faces unwrapped by their form, this build)
            facts["uv_charts"] = dict(self._uv_charts)
        # specular occlusion: on or off, why, and the share of each baked object's texels it touched
        facts["spec_occlusion"] = {"strength": self.surface.get("spec_occ", 0), "from": self.spec_occ_from,
                                   **({"touched": {o: v for o, v in self._spec_occ.items()}} if self._spec_occ else {})}
        if self._relayer:   # (maps made from the passes kept of an earlier bake: how many were read, how many baked)
            facts["passes_kept"] = {g: v for g, v in self._relayer.items() if g in objs}
        if self._uv_pack:   # (the automatic UVs: what Blender's packer covered, what the kit's did, which was kept)
            facts["uv_pack"] = {g: v for g, v in self._uv_pack.items() if g in objs}
        if self._uv_parts:   # (the high-and-low route's UVs by part: map use, strips, stacked copies, texels per mm)
            facts["uv_parts"] = {g: v for g, v in self._uv_parts.items() if g in objs}
            unknown = sorted(set(self.texel_weights) - (getattr(self, "_part_names", None) or set()))
            if unknown:
                design.append(rbx_critic._check(
                    "texel_parts", False, unknown, "a.texel names a part of this asset",
                    f"a.texel names {', '.join(unknown)} - no group has such a part (a typo, or a part since "
                    "removed or renamed): its density is not set", "warn"))
        pats = {o: ks for o, ks in self._pattern_facts.items() if ks and o in {ob.name for ob in objs.values()}}
        if pats and not self.geo:   # every real-pitch pattern (pattern_mm) against its group's texels
            facts["patterns"] = pats
            fuzzy = [f"{o}: {k} {f['pitch_mm']:g} mm = {f['cell_px']:.1f} px ({f['px_per_mm']} px/mm)"
                     for o, ks in pats.items() for k, f in ks.items() if not f.get("resolved", True)]
            design.append(rbx_critic._check(
                "pattern_resolution", not fuzzy, fuzzy[:4] or f"{sum(len(k) for k in pats.values())} pattern(s), "
                "every cell 4+ px", "every real-pitch pattern at least 4 px of map a cell",
                f"{'; '.join(fuzzy[:3])} — under 4 px a cell the bake blurs a pattern to mottling: give that part more "
                "texels (Asset(tex=...), or its own group= so it gets a map of its own) or a coarser pitch where the "
                "real object allows", "warn"))
        if self._tex_facts:  # a.texture_from: what the painted maps did to each group (baked now or kept by the cache)
            facts["texture_from"] = {g: v for g, v in self._tex_facts.items() if g in objs}
            thin = [f"{g}: {v.get('coverage_pct')}%" for g, v in facts["texture_from"].items()
                    if (v.get("coverage_pct") or 0) < 90]
            design.append(rbx_critic._check(
                "texture_coverage", not thin, thin[:4] or ", ".join(
                    f"{g}: {v.get('coverage_pct')}%" for g, v in facts["texture_from"].items()),
                "the painted surface found over 90% of each group's texels",
                f"the painted mesh no longer covers {', '.join(thin[:3])} — the shape changed since it was painted: "
                f"lune run kit gen texture {self.optimize_of or self.name} --image <picture> (or a.texture_from(..., "
                f"distance=...) for a game version far from its master)", "warn"))
        for key_ in ("imported", "r6_wear", "casts"):   # (imported meshes: their topology and high; R6 clothes; casts)
            if self.design.get(key_):
                facts[key_] = self.design[key_]
        if self.design.get("sculpt"):  # a.sculpt: what each sculpt was meshed at, and the detail its voxels lost
            facts["sculpt"] = self.design["sculpt"]
            lost = [f"{c['part']}: {', '.join(c['lost'][:3])} under 1.5 voxels ({c['voxel_mm']} mm)"
                    for c in facts["sculpt"] if c.get("lost")]
            lost += [f"{c['part']}: {w}" for c in facts["sculpt"] for w in c.get("warnings", [])]
            design.append(rbx_critic._check(
                "sculpt_detail", not lost, lost[:4] or f"{len(facts['sculpt'])} sculpt(s), every feature over 1.5 voxels",
                "every sculpted feature at least 1.5 voxels", f"{'; '.join(lost[:3])} — the meshing cannot keep a "
                "feature that thin: a finer voxel_mm (the part's longest side / 400 is the default), a wider stroke / "
                "crease, or the detail as a normal-map pattern (a.material(pattern=...))", "warn"))
        if self.design.get("cad"):  # a.cad: each part's solid as OpenCASCADE measured it, and its mesh's open edges
            facts["cad"] = self.design["cad"]
            bad = [f"{c['part']}: " + ("not valid" if not c.get("valid") else "no solid" if not c.get("solids")
                                      else f"{c['open_edges']} open edges" + (
                                          f" — the cause: {c['volume_untrue']}" if c.get("volume_untrue") else ""))
                   for c in facts["cad"] if not c.get("valid") or not c.get("solids") or c.get("open_edges")]
            untrue = [f"{c['part']}: {c['volume_untrue']}" for c in facts["cad"]
                      if c.get("volume_untrue") and not c.get("open_edges")]
            if untrue:  # (closed after its import, for now: the next edit may tear it — kit cad check names it too)
                design.append(rbx_critic._check(
                    "cad_volume", False, untrue[:4], "every a.cad part's mesh holds its solid's volume",
                    f"{'; '.join(untrue[:2])} — kit cad check {self.name} --only <Part> after each change", "warn"))
            design.append(rbx_critic._check(
                "cad_solid", not bad, bad[:4] or f"{len(facts['cad'])} part(s), all closed solids",
                "every a.cad part a valid, closed solid",
                f"{', '.join(bad[:3])} — build a SOLID (BuildPart, extrude / revolve / loft a closed profile; not a "
                "Face or a Wire), and check its booleans: OpenCASCADE's `part.is_valid` must be True", "error"))
        if self.design.get("cad"):  # every CAD part's EDGES decided — a round, roles, a fillet — never left as cut
            undecided = [c["part"] for c in self.design["cad"] if c.get("edges") == "none"
                         and min((hi_ - lo_ for lo_, hi_ in zip(*(c.get("bbox_mm") or [[0, 0, 0], [0, 0, 0]])))) >= 3.0]
            design.append(rbx_critic._check(
                "cad_edges", not undecided, undecided[:6] or f"{len(self.design['cad'])} CAD part(s), every edge decided",
                "every CAD part's edges decided from the reference (round_mm / edge_roles / a fillet / a.cage)",
                f"{', '.join(undecided[:4])}: knife-sharp CAD edges read as a blockout — measure the art's rounds "
                "(lune run kit refs edges <picture> ... / kit look edges <asset> ...) and set round_mm or edge_roles",
                "warn"))
        if self.design.get("cage"):  # a.cage: the subdivided parts, their softness and volume (open edges: none)
            facts["cage"] = self.design["cage"]
        if self.design.get("maker"):  # a.maker: the design language this piece declared
            facts["maker"] = self.design["maker"]
        if self.design.get("pillow"):  # a.pillow: the inflated parts, their profile, thickness and volume
            facts["pillow"] = self.design["pillow"]
        if opt_groups:
            # the LOSS of the cut, before the maps put the detail back: how far the game surface lies from the master's
            mm = getattr(self, "mm_per_stud", None)
            unit = "mm" if mm else "studs"
            span = max(max(o.dimensions) for o in objs.values()) * (mm or 1.0)  # the model's longest side
            tol95, tolmax = round(span * 0.0025, 2), round(span * 0.012, 2)
            n0 = sum(v["master_tris"] for v in opt_groups.values())
            n1 = sum(v["game_tris"] for v in opt_groups.values())
            worst = max(opt_groups, key=lambda g_: opt_groups[g_]["p95_mm"])
            far = max(opt_groups, key=lambda g_: opt_groups[g_]["max_mm"])
            summary = (f"{n0} -> {n1} triangles ({n1 / max(1, n0):.0%}); the surface within "
                       f"{opt_groups[worst]['p95_mm']} {unit} of the master's (95% of it, worst: {worst}), "
                       f"{opt_groups[far]['max_mm']} {unit} at most ({far})")
            if map_groups:
                summary += f"; the main mesh in {len(map_groups) + 1} (a {self.tex} map each: the master's texel density)"
            if detail_moved:
                summary += (f"; {len(detail_moved)} small coloured detail(s) in a mesh of their own (a "
                            f"{self.group_tex.get('detail', self.tex)} map: their smallest one ~8 texels across)")
            hid_ = [f"{g_}: its master {v['master_open_edges']} open edges, the game {v['game_open_edges']}"
                    for g_, v in opt_groups.items() if v.get("master_open_edges") and not v.get("game_open_edges")]
            if hid_:   # (the cut's mend closed an opening the master fails on: fix it in the MASTER - card b7qe)
                design.append(rbx_critic._check(
                    "game_mend_hides", False, hid_[:4], "the game closed only where its master is",
                    "; ".join(hid_[:3]) + " - the game version's mend closed openings its master still has: the game "
                    "passes where the master fails. Close them in the master (a.repair, or its own code) and build "
                    "the game version again", "warn"))
            retopod = [g_ for g_, v in opt_groups.items() if v.get("reduce") == "quadriflow"]
            if retopod:
                summary += f"; QuadriFlow retopo: {', '.join(retopod)}"
            # (each mesh's RenderFidelity is said once, with its collision shape: "in game: ..." below)
            for g_, tf_ in self._transfer_facts.items():
                if g_ in opt_groups:
                    opt_groups[g_]["transfer"] = tf_
            facts["optimize"] = {"master": self.optimize_of, "budget": sum(self._opt_budget.values()),
                                 "groups": opt_groups, "summary": summary, "detail_mesh": detail_moved,
                                 "tolerance": {"p95": tol95, "max": tolmax, "unit": unit}}
            bad = [f"{g_}: 95% within {v['p95_mm']} {unit}, at most {v['max_mm']} {unit}"
                   for g_, v in opt_groups.items() if v["p95_mm"] > tol95 or v["max_mm"] > tolmax]
            design.append(rbx_critic._check(
                "tris", n1 <= self._opt_total, n1, f"the optimize budget {self._opt_total} (all meshes together)",
                f"the game version has {n1} triangles over its budget {self._opt_total} — lune run kit optimize "
                f"{self.optimize_of} --budget <more>, or cut what the player never sees in the master"))
            design.append(rbx_critic._check(
                "optimize_loss", not bad, bad[:4] or summary,
                f"the game surface within {tol95} {unit} of the master's (95%), {tolmax} at most",
                f"the cut moved the surface too far: {'; '.join(bad[:3])} — give the game version more triangles "
                f"(lune run kit optimize {self.optimize_of} --budget <more>) or spend the master's on what is seen"))
        if not self.geo:  # the full build's .blend stays the last FULL build
            # dressed for the owner, who judges in Blender (3D crafts plan S0): his own view (Material Preview, forest
            # HDRI) in every viewport, and the game's Roblox look as the scene's light (Z -> Rendered); undone right
            # after the save, so this build's own renders below keep their own light (kit/blender/rbx_lookdev.py)
            import rbx_lookdev  # noqa: PLC0415

            # the action cycles (cycle()): checked with every joint posed together, then keyed on the timeline of
            # the .blend the owner opens - taken off again after the save (the checks below pose by matrix)
            cycle_rest = None
            if self._chains and self.joints:
                # a.reach's solved poses with the WHOLE model posed together: from rest into each pose, every part
                # against every other (each joint's own travel is checked alone; a chain folded can drive one link
                # into another, or into the body - the audit's 2.10)
                import rbx_cycle  # noqa: PLC0415

                live_ = {g: j for g, j in self.joints.items() if g in objs}
                group_of_ = {j["name"]: g for g, j in self.joints.items()}
                bad_, poses_ = [], 0
                for c_name, c_ in sorted(self._chains.items()):
                    for p_name, p_ in sorted(c_["poses"].items()):
                        if p_["problem"]:
                            continue   # (a pose the chain cannot take is failed by `reach` already)
                        steps_ = {f_: {group_of_[jn]: float(v) * f_ / 10.0 for jn, v in p_["values"].items()
                                       if group_of_.get(jn) in live_} for f_ in range(0, 11)}
                        # a chain joint with after= moves only once those joints have: they stand at their values
                        # the whole way (card ver5: "after= sequences are not looked at by a.reach")
                        first_ = {}
                        for jn in p_["values"]:
                            for nm_, at_ in ((self.joints.get(group_of_.get(jn)) or {}).get("after") or {}).items():
                                g2_ = group_of_.get(nm_)
                                if g2_ in live_ and nm_ not in p_["values"]:
                                    j2_ = self.joints[g2_]
                                    first_[g2_] = (j2_["max"] if at_ == "max" else j2_["min"] if at_ == "min"
                                                   else float(at_))
                        for vals_ in steps_.values():
                            vals_.update(first_)
                        for vals_ in steps_.values():   # (a joint that follows one of them is posed by it too)
                            by_name_ = {self.joints[g_]["name"]: v_ for g_, v_ in vals_.items()}
                            for g_, j_ in live_.items():
                                f_ = j_.get("follows")
                                if f_ and f_["joint"] in by_name_ and g_ not in vals_:
                                    vals_[g_] = by_name_[f_["joint"]] * f_["ratio"] + f_["offset"]
                        probs_, _f = rbx_cycle.check(objs, live_, steps_, every=1)
                        poses_ += 1
                        bad_ += [f"{c_name} / {p_name}: " + x.replace("at frame", "on the way in, at step")
                                 for x in probs_[:2]]
                design.append(rbx_critic._check(
                    "reach_clear", not bad_, bad_[:4] or f"{poses_} solved poses: the whole model clear in each",
                    "every solved pose, and the way into it, with no part driven into another",
                    "; ".join(bad_[:3]) + " - a limit on the joint, another pose, or clearance cut for the link"
                    if bad_ else "", severity="error"))
            if self.cycles and self.joints:
                import rbx_cycle  # noqa: PLC0415

                live = {g: j for g, j in self.joints.items() if g in objs}
                timeline, marks = {}, {}
                looped_ = []
                for cy in self.cycles:
                    pf = rbx_cycle.frames(cy["keys"], live)
                    # THE TABLE THE GAME PLAYS (rbx_cycleplay): the same eased frames the check below poses
                    full_ = rbx_cycleplay.table(pf, live, cy["fps"])
                    play_ = rbx_cycleplay.thin(full_)
                    f0_ = min(pf)
                    play_.update({"loop": cy["loop"], "length": full_["times"][-1], "frames": len(full_["times"]),
                                  "marks": {nm: round((f - f0_) / float(cy["fps"]), 6)
                                            for nm, f in cy["marks"].items()}})
                    cy["play"] = play_
                    if cy["loop"]:
                        jump_ = rbx_cycleplay.loop_problem(full_)
                        if jump_:
                            looped_.append(f"{cy['name']}: {jump_}")
                    shift = (max(timeline) + 1 - min(pf)) if timeline else 0
                    timeline.update({f + shift: v for f, v in pf.items()})
                    marks.setdefault(cy["name"], min(pf) + shift)
                    marks.update({nm: f + shift for nm, f in cy["marks"].items()})
                cyc_problems, facts["cycle"] = rbx_cycle.check(objs, live, timeline,
                                                               every=min(c["every"] for c in self.cycles))
                facts["cycle"]["cycles"] = [c["name"] for c in self.cycles]
                if facts["cycle"].get("coarse"):   # (said, never only in the facts)
                    design.append(rbx_critic._check(
                        "cycle_coarse", False, facts["cycle"]["coarse"], "every pose within a part's own step",
                        f"the action cycle was checked at poses up to {facts['cycle']['coarse']:.3g} studs of travel "
                        f"apart ({facts['cycle']['coarse_of']}): a thing thinner than that can pass between two of "
                        "them unseen - give the fast move more frames, or split a very long cycle in two", "warn"))
                facts["cycle"]["play"] = {c["name"]: {"keys": len(c["play"]["times"]), "of": c["play"]["frames"],
                                                     "seconds": c["play"]["length"], "loop": c["loop"],
                                                     "joints": c["play"]["joints"]} for c in self.cycles}
                if looped_:   # (a cycle said to loop that does not end where it began)
                    design.append(rbx_critic._check(
                        "cycle_loop", False, looped_[:4], "a looped cycle ends where it began",
                        "; ".join(looped_[:2]), "error"))
                design.append(rbx_critic._check(
                    "mechanism_cycle", not cyc_problems,
                    cyc_problems[:4] or f"{len(timeline)} frames: every moving part clear of the others",
                    "the joints moving together never drive one part into another",
                    "; ".join(cyc_problems[:3]),
                    severity="error"))   # (a part driving into another while the action runs is a fault at any tier)
                # THE FADES BETWEEN THEM (Models.play(..., {fade = s}): the poses on the way from rest, from a
                # one-shot's end, from any moment of a loop, into each cycle's first pose - the audit's "the poses
                # inside a fade are not checked"; rbx_cycleplay.fades, the game's own blend)
                fade_rest, fade_other, fade_n = [], [], 0
                for label_, steps_ in rbx_cycleplay.fades(
                        [(cy["name"], cy["loop"], rbx_cycle.frames(cy["keys"], live)) for cy in self.cycles], live):
                    probs_, _f = rbx_cycle.check(objs, live, steps_, every=1)
                    fade_n += 1
                    (fade_rest if label_.startswith("from rest ") else fade_other).extend(
                        f"{label_}: " + x.replace("at frame", "at step") for x in probs_[:1])
                facts["cycle"]["fades"] = {"checked": fade_n, "from_rest": len(fade_rest), "between": len(fade_other)}
                # (from rest: every model spawns there - certain to be played, an error; from another cycle: the
                # build cannot know the game plays that one - said, by name, so it is never played with a fade)
                design.append(rbx_critic._check(
                    "cycle_fade", not fade_rest, fade_rest[:4] or f"{fade_n} fades: from rest, every pose on the way clear",
                    "a fade from rest (where every model spawns) with no part driven into another",
                    "; ".join(fade_rest[:3]) + " - the fade passes a pose the cycle never takes: key the cycle to start "
                    "at rest, or play it without a fade", severity="error"))
                if fade_other:
                    design.append(rbx_critic._check(
                        "cycle_fade_between", False, fade_other[:4], "every fade between two cycles clear",
                        "; ".join(fade_other[:3]) + " - never play that change with a fade (play the cycle that frees "
                        "the part first), or key the two to meet", severity="warn"))
                cycle_rest = rbx_cycle.key(objs, live, timeline, bpy.context.scene, fps=self.cycles[0]["fps"],
                                           marks=marks)
            undo_look, facts["lookdev"] = rbx_lookdev.dress(bpy.context.scene, rbx_lookdev.game_of_build())
            try:
                bpy.ops.wm.save_as_mainfile(filepath=os.path.join(EXPORTS, f"{self.name}.blend"), check_existing=False)
            finally:
                undo_look()
                if cycle_rest is not None:
                    rbx_cycle.clear(objs, cycle_rest, bpy.context.scene)
        t = self._lap("validate+save", t)
        if self.optimize_of and not self.geo:
            design.append(self._game_fidelity(facts))
            t = self._lap("game_fidelity", t)
        elif self.low_budget and not self.geo and self._high_blend:
            # the high-and-low route: the low (its baked maps) against its own high, from the same 6 cameras
            design.append(self._game_fidelity(facts, master_blend=self._high_blend, own_colour=True))
            t = self._lap("game_fidelity", t)
        # (a.fracture: the pieces wait hidden inside their whole - in the game, and so on the sheet and in the
        # saved file: shown together they fight for the same pixels)
        shards_ = {g_ for f_ in self._fractures.values() for g_ in f_["groups"]}
        for g_, o_ in objs.items():
            if g_ in shards_:
                o_.hide_render = True
                o_.hide_viewport = True
        seen_ = [o_ for g_, o_ in objs.items() if g_ not in shards_]
        sheet = self._preview(seen_) if self.preview else None
        t = self._lap("render:sheet", t)
        details = self._details(seen_) if self.preview and self.quality in ("hero", "aaa") else None
        t = self._lap("render:details", t)
        if self.preview and self._region_boxes:
            manifest["regions"] = self._region_renders(list(objs.values()))
        t = self._lap("render:regions", t)
        for view, ref in self.reference.items():
            posed = []
            try:
                posed = self._pose_as_pictured(objs, self.ref_options.get(view, {}).get("pose"))
                ref_facts, ref_checks, _ = rbx_precision.reference_match(
                    self, [o for g, o in objs.items() if g not in self.ref_options.get(view, {}).get("ignore", ())],
                    view, os.path.join(REPO, ref), RENDERS, bar=self.ref_options.get(view, {}).get("bar", 0.75),
                    dont_care=self.ref_options.get(view, {}).get("dont_care", ()),
                    regions=(os.path.join(REPO, self.ref_options[view]["regions"])
                             if self.ref_options.get(view, {}).get("regions") else None),
                    parts=self.ref_options.get(view, {}).get("parts") or None,
                    align=self.ref_options.get(view, {}).get("align"),
                    depth=bool(self.ref_options.get(view, {}).get("depth")),
                )
                opts = self.ref_options.get(view, {})
                if view in rbx_precision.COLOUR_VIEWS and opts.get("albedo") and opts.get("regions"):  # (posed too)
                    col_facts, col_checks = rbx_precision.colour_match(
                        self, [o for g, o in objs.items() if g not in opts.get("ignore", ())], os.path.join(REPO, ref),
                        os.path.join(REPO, opts["albedo"]), os.path.join(REPO, opts["regions"]), RENDERS, view=view)
                    if view == "side":
                        facts["colours"] = col_facts   # (as it always was)
                    facts.setdefault("colours_by_view", {})[view] = col_facts
                    design += col_checks
            finally:
                for o_, m_ in posed:
                    o_.matrix_world = m_
                if posed:
                    bpy.context.view_layer.update()
            if posed:
                ref_facts["reference"]["pose"] = self.ref_options[view]["pose"]
            facts.setdefault("references", []).append(ref_facts["reference"])
            if view in self.ref_options:  # a stated trace target is a requirement, not advice
                for c in ref_checks:
                    if c["name"] == f"reference_{view}":
                        c["severity"] = "error"
            design += ref_checks
        if inspected:
            facts["inspect"] = [_rel(x) for x in inspected]
        t = self._lap("reference", t)
        if self.projections:
            proj_facts, proj_checks = rbx_project.report(self, objs, RENDERS, geo=self.geo)
            facts["projection"] = proj_facts
            design += proj_checks
            t = self._lap("project:check", t)
        ious = [r["iou"] for r in facts.get("references", [])]
        if self.geo:  # the score reads baked maps + renders and advances the iteration: full builds only
            quality = {"tier": self.quality, "score": None, "bar": None, "owner_estimate": None, "iteration": None}
        else:
            quality, quality_checks = rbx_quality.score(
                self, list(objs.values()), part_stats, RENDERS, sum(ious) / len(ious) if ious else None
            )
            design += quality_checks
        facts["quality"] = quality
        if self._params:
            facts["params"] = self._params
        if self._packs:
            facts["pack"] = {k: p.facts() for k, p in self._packs.items()}
        t = self._lap("quality", t)
        if self.joints:
            # a mechanism: every joint through its whole travel must stay clear; then the schematic's views
            from rbx_critic import _check

            missing = [g for g in self.joints if g not in objs]
            problems, mech = rbx_mech.interference({g: o for g, o in objs.items()}, {g: j for g, j in self.joints.items() if g in objs})
            problems = [f"joint group '{g}' has no parts" for g in missing] + problems
            import rbx_cycle  # noqa: PLC0415  (a trigger is pulled back toward the grip, never pushed toward the muzzle)

            problems = rbx_cycle.trigger_pull(objs, {g: j for g, j in self.joints.items() if g in objs},
                                              getattr(self, "mm_per_stud", None)) + problems
            facts["mechanism"] = mech
            design.append(_check("mechanism", not problems, problems[:4] or "every joint clear through its travel",
                                 "moving parts never drive into another part",
                                 "; ".join(problems[:3]) + " — move the part, shorten the travel, or cut clearance"))
            t = self._lap("mechanism", t)
            # THE SCHEMATIC'S VIEWS ARE ASKED FOR (2026-11-11, card 32nd): `kit asset <name> --schematic`. They were
            # rendered by every full build: 1,017 of one hero's 1,224 seconds, on a round that changed its colour.
            # The clearance check above runs on every build; only the take-apart pictures wait until they are wanted.
            wanted = "--schematic" in self.args or os.environ.get("KIT_MECH_RENDERS") == "1"
            if self.preview and wanted and os.environ.get("KIT_SKIP_MECH_RENDERS") != "1":
                live = {g: j for g, j in self.joints.items() if g in objs}
                meta = rbx_mech.renders(self, objs, live, RENDERS, key=self._render_key(objs, live), force=self.rebake)
                facts["schematic"] = f"build/renders/{self.name}_schematic.json (lune run kit schematic {self.name})"
                facts["schematic_renders"] = "reused: nothing they show changed" if meta.get("reused") else "rendered"
            elif self.preview:
                live = {g: j for g, j in self.joints.items() if g in objs}
                facts["schematic_renders"] = rbx_mech.views_waiting(
                    RENDERS, self.name, self._render_key(objs, live),
                    "KIT_SKIP_MECH_RENDERS=1" if wanted else None)
            else:  # (--geo / --no-preview: this build renders no picture at all)
                facts["schematic_renders"] = "not rendered (a build without pictures)"
            t = self._lap("render:mechanism", t)
        facts["tier"] = {"tier": self.quality, "declared": getattr(self, "tier_declared", self.quality),
                         "from": getattr(self, "tier_from", None), "hand_hero": bool(getattr(self, "hand_hero", False)),
                         **({"grandfathered": self.grandfathered} if getattr(self, "grandfathered", None) else {})}
        if getattr(self, "hand_hero", False):
            # a HAND-WRITTEN hero builds with no waiver (the owner, 2026-11-11, card 38a9): what it declares off fails it
            for c in design:
                if c["name"] == "declared" and not c["ok"]:
                    c["severity"] = "error"
                    c["fix"] = ("a hand-written hero passes every hero check with no waiver (the owner, 2026-11-11): "
                                "remove what the script declares off — " + c["fix"])
        if self.quality in ("hero", "aaa"):
            # hero / aaa: small mistakes are defects, not taste — buried parts and zero-area faces FAIL
            for c in design:
                if c["name"] == "hidden_parts":
                    c["severity"] = "error"
            for res in results.values():
                for c in res["checks"]:
                    if c["name"] in ("degenerate_faces", "loose_verts", "wire_edges"):
                        c["severity"] = "error"
                        if c["name"] == "degenerate_faces" and not c["ok"] and facts.get("degenerate_parts"):
                            c["fix"] = f"zero-area faces in: {', '.join(facts['degenerate_parts'][:5])} — " + c["fix"]
        for res in results.values():
            for c in res["checks"]:
                if c["name"] == "manifold" and not c["ok"] and facts.get("open_parts"):
                    c["fix"] = f"open edges in: {', '.join(facts['open_parts'][:4])} — " + c["fix"]
        # the STAGE: silhouette first. While a traced view is below its bar the outline is the one next step: the
        # reference checks the gate carries are folded into it, the detail-level failures wait (rbx_plan.apply_gate)
        gate_on = self.stage_gate if self.stage_gate is not None else self.quality in ("hero", "aaa")
        gate_on = gate_on and not self.optimize_of  # (a game version defers nothing: its design checks are reported)
        refs = [{**r, "diff": _rel(r["diff"]) if r.get("diff") else None} for r in facts.get("references", [])]
        stage = rbx_plan.stage_of(refs, self.ref_options, gate_on)
        design, gate = rbx_plan.apply_gate(design, stage)
        if gate and gate.get("fix"):
            gate["fix"] = gate["fix"].replace("<asset>", self.name)
        facts["stage"] = stage
        if gate and stage["stage"] == "blockout":  # (an unmeasured build holds nothing back: rbx_plan.apply_gate)
            self._defer_lines(stage)
        if self.optimize_of:  # THE game-stage severity: only GAME_GATES may block; the rest are warnings
            for c in [*design, *(c for res in results.values() for c in res["checks"])]:
                if c["name"] not in GAME_GATES:
                    c["severity"], c["note"] = "warn", GAME_NOTE
        if self._only_said:   # (--only: the whole model's checks are not judged on some of its parts)
            for c in design:
                if c["name"] in ONLY_WHOLE:
                    c["severity"], c["note"] = "warn", "the whole model's check: not judged on a part alone (--only)"
        status, summary, next_action = rbx_validate.verdict(results, design)
        if self.optimize_of and not self.geo:   # a game version says the maps it really baked (their files' sizes)
            summary += " · game maps: " + ", ".join(f"{g} {s}" for g, s in sorted(self._map_px.items()))
        elif self._map_need:   # (said in the one line every session reads: a larger map is a larger file and bake)
            summary += " · maps by need: " + ", ".join(
                f"{g} {self._map_px.get(g) or v['tex']}" for g, v in sorted(self._map_need.items()))
        kept_ = {g: v for g, v in sorted(self._relayer.items(), key=lambda kv: (kv[0] != "main", kv[0])) if g in objs}
        if kept_ and not self.geo:   # (only the wear numbers changed: the last bake's passes were used again)
            summary += " · passes kept: " + ", ".join(
                f"{g} {v['kept']} of {v['kept'] + v['baked']}" for g, v in kept_.items())
        if self.design.get("repaired"):   # (a part that was not closed, closed: seams welded, flat holes capped)
            summary += " · repaired: " + ", ".join(f"{r_['part']} ({r_['said']})" for r_ in self.design["repaired"])
        cages_ = {g_: v_["cage_set"] for g_, v_ in sorted(self._low.items()) if v_.get("cage_set") and g_ in objs}
        if cages_:   # (cages the script set: the group's, then each part's own)
            summary += " · cage set: " + ", ".join(
                f"{g_} " + ", ".join(([f"{c_['group_mm']:g} mm"] if c_["group_mm"] is not None else [])
                                     + [f"{p_} {v_['mm']:g} mm" for p_, v_ in c_["parts"].items()]
                                     + ([("fit" if c_["fit"] == "all" else "fit " + " ".join(c_["fit"]))
                                         + (f" {self._low[g_]['cage_fit']['mm']['min']:g}-"
                                            f"{self._low[g_]['cage_fit']['mm']['max']:g} mm"
                                            if self._low[g_].get("cage_fit") else "")]
                                        if c_.get("fit") else []))
                for g_, c_ in cages_.items())
        if self._physics or self._far:   # (the game's settings the script said: physics material, far stand-in)
            summary += " · game: " + ", ".join(
                [f"{g_} " + " ".join(f"{k_} {v_:g}" if isinstance(v_, (int, float)) else f"{k_} {v_}"
                                     for k_, v_ in sorted(p_.items()))
                 for g_, p_ in sorted(self._physics.items()) if g_ in objs]
                + ([f"far {self._far}"] if self._far else []))
        if self._fractures:   # (a.fracture: the parts broken beforehand)
            summary += " · broken beforehand: " + ", ".join(
                f"{p_} in {len(f_['pieces'])} pieces" for p_, f_ in sorted(self._fractures.items()))
        if self._cloths:   # (a.cloth: laid by simulation, frozen)
            summary += " · cloth laid: " + ", ".join(
                f"{n_} " + (f"over {', '.join(c_['over'])}" if c_["over"] else "hung")
                for n_, c_ in sorted(self._cloths.items()))
        if self._chains:   # (a.reach: chains of joints posed by their tip)
            summary += " · chains: " + ", ".join(
                f"{n_} ({' > '.join(c_['joints'])}; {sum(1 for p_ in c_['poses'].values() if not p_['problem'])} "
                f"of {len(c_['poses'])} poses met)" for n_, c_ in sorted(self._chains.items()))
        made_ = [f"{len(self.design[k_])} {w_}" for k_, w_ in (("surfaces", "drawn by a net"), ("blobs", "blob(s)"),
                                                                  ("kitbashed", "lent by another build"))
                 if self.design.get(k_)]
        if made_ or self._glb_made:   # (a.patch, a.blob, a.kitbash, a.also_gltf: a .glb said only when written)
            summary += " · kit: " + ", ".join(made_ + (["a .glb a group"] if self._glb_made else []))
        if getattr(self, "_protect_said", None):   # (a.protect: the places the game version was held to)
            summary += f" · protected: {self._protect_said[0]} of {self._protect_said[1]} places kept"
        if self._mate_facts:   # (a.socket / a.mate)
            mf_ = self._mate_facts
            summary += (" · sockets: " + (f"{mf_['off']} OFF their parts" if mf_["off"]
                                          else f"{mf_['sockets']} on their parts")
                        + (f", {mf_['held']} of {mf_['mates']} mates held" if mf_["mates"] else "")
                        + (" · measured: " + ", ".join(f"{n_} a {m_['kind']} {m_['across']:g} across"
                                                       for n_, m_ in sorted(mf_["measured"].items())[:4])
                           if mf_.get("measured") else ""))
        if self._agree_facts:   # (the references solved together)
            af_ = self._agree_facts
            summary += (f" · references: {af_['claims']} statements agree"
                        + (f", the build leaves them in {af_['build_off']}" if af_["build_off"] else "")
                        if not af_["contradictions"] else
                        f" · references: {af_['contradictions']} of {af_['claims']} statements CONTRADICT the others")
        if self._style_facts:   # (a.stylise: the light painted in)
            summary += " · stylised: " + ", ".join(
                f"{g_} " + ", ".join(
                    f"{', '.join(s_['on'])} " + (f"in {s_['bands']} flat tones" if s_["bands"] else "by a smooth ramp")
                    + (f" (lit {s_['lit_over_shade']:g}x its shade on the map)" if s_.get("lit_over_shade") else "")
                    for s_ in v_)
                for g_, v_ in sorted(self._style_facts.items()))
        if any(self._dropped.values()):   # (a.drop_hidden: what went)
            summary += " · hidden faces dropped: " + ", ".join(
                f"{g_} {n_}" for g_, n_ in sorted(self._dropped.items()) if n_)
        if self._paint_facts:   # (vertex paint: where, and how dark it goes)
            summary += " · painted: " + ", ".join(
                f"{g_} ({', '.join(v_['on'])}: {v_['darkest']:.2f} to {v_['lightest']:.2f})"
                for g_, v_ in sorted(self._paint_facts.items()))
        if self._seam_facts:   # (seams the script placed: the pieces each part was cut into)
            summary += " · placed seams: " + ", ".join(
                f"{p_} {f_['pieces']} piece(s), {f_['cut']} edges cut"
                for _g, ps_ in sorted(self._seam_facts.items()) for p_, f_ in sorted(ps_.items()))
        if self._mask_facts:   # (masks the script placed: how much of the surface each is on)
            summary += " · masks: " + ", ".join(
                f"{n_} on {v_['on']:.0%} of {v_.get('of') or g_}" for g_, ms_ in sorted(self._mask_facts.items())
                for n_, v_ in sorted(ms_.items()))
        if self._trim_groups:   # (groups that bake nothing: laid into a shared trim sheet)
            summary += " · trim: " + ", ".join(f"{g_} on {v_['sheet']} ({v_['px_per_stud']:g} px a stud)"
                                               for g_, v_ in sorted(self._trim_groups.items()))
        if self._trim_spec and "facts" in self._trim_spec and self._trim_spec.get("tile"):
            summary += (f" · tile: {self._trim_spec['studs']:g} studs a tile, "
                        + ("repeats both ways" if not any(v_.get("share") for v_ in
                                                          self._trim_spec["facts"]["tile"].values())
                           else "DOES NOT REPEAT"))
        elif self._trim_spec and "facts" in self._trim_spec:
            summary += (f" · trim sheet: {len(self._trim_spec['bands'])} bands over {self._trim_spec['studs']:g} studs, "
                        + ("repeats along its length" if not self._trim_spec["facts"]["tile"].get("color", {}).get("share")
                           else "does NOT repeat"))
        if self._module:
            summary += " · module: " + " x ".join(str(c_) for c_ in (getattr(self, "_module_cells", None) or []) if c_)\
                + " cells"
        if self._ways:   # (named openings: open from end to end, or what stands in them)
            shut_n = sorted(n_ for n_, v_ in self._ways_seen.items() if any(v_.values()))
            summary += " · openings: " + (f"{len(self._ways)} open" if not shut_n else
                                          f"CLOSED {', '.join(shut_n)}")
        # a triangle saving nobody takes (card fw6p: sunk parts hide 10 to 25% of healthy models, under the 30%
        # warning): said, with the call that takes it
        save_ = [f"{g_} {v_['never_seen']:.0%} of {v_['tris']}" for g_, v_ in sorted(self._topology.items())
                 if v_.get("never_seen", 0) >= DROP_HINT and not ({"*", g_} & self._drop_hidden)]
        if save_:
            summary += (" · never seen: " + ", ".join(save_) + " triangles - a.drop_hidden() takes them out "
                        "(each face asked from every side, grazing too, before it goes)")
        judged_ = {g_: v_ for g_, v_ in self._seams.items() if v_.get("edges")}
        if judged_:   # (each map across its seams on smooth surface: how much of their length shows a step)
            def worst_map(v_):   # (the colour, normal and roughness maps: the one that steps most beyond its floor)
                rows_ = [("colour", v_["beyond"])] + [(k_, v_[k_]["beyond"]) for k_ in ("normal", "rough") if k_ in v_]
                return max(rows_, key=lambda r_: r_[1])
            summary += " · seams: " + ", ".join(
                f"{g_} " + ("meet" if worst_map(v_)[1] <= rbx_seams.SHARE_BAR else
                            f"{worst_map(v_)[1]:.0%} show a step beyond the texture's own ({worst_map(v_)[0]} map)")
                + f" ({v_.get('judged', 0):.0%} of their length judged)" for g_, v_ in sorted(judged_.items()))
        if self._fidelity:   # (what each mesh is in the game: its collision shape, its level of detail)
            summary += " · in game: " + ", ".join(
                f"{g_} {v_['collision']}" + (f" / {v_['render']}" if "render" in v_ else "")
                for g_, v_ in sorted(self._fidelity.items()))
        hard_ = [r_ for rows_ in self._cut_groups.values() for r_ in rows_
                 if "~" not in r_["part"] and not r_.get("soft")]
        soft_ = [r_ for rows_ in self._cut_groups.values() for r_ in rows_ if "~" not in r_["part"] and r_.get("soft")]
        if hard_:   # (outlines cut by the map's alpha)
            summary += " · cut out: " + ", ".join(f"{r_['part']} {r_['cut'] * 100:.0f}%" for r_ in hard_)
        if soft_:   # (a.fade: see-through by degrees)
            summary += " · faded: " + ", ".join(
                f"{r_['part']} {r_['cut'] * 100:.0f}% clear over {r_['grades']} "
                f"degree{'' if r_['grades'] == 1 else 's'}" for r_ in soft_)
        if self.design.get("two_sided"):   # (a surface with no thickness, its back made as real faces)
            summary += " · two-sided: " + ", ".join(self.design["two_sided"])
        if self.design.get("modelled"):   # (box modelling by rule: a part cut, inset, pushed, rounded)
            steps_ = {}
            for row_ in self.design["modelled"]:
                steps_.setdefault(row_["part"], []).append(row_["said"])
            summary += " · modelled: " + ", ".join(f"{n} ({', '.join(v)})" for n, v in sorted(steps_.items()))
        if self.design.get("sweeps"):   # (a section carried along a path)
            summary += " · swept: " + ", ".join(sorted(r_["part"] for r_ in self.design["sweeps"]))
        if self.design.get("deforms"):   # (a part built straight, then bent, twisted, tapered or laid on another)
            bent_ = {}
            for row_ in self.design["deforms"]:
                bent_.setdefault(row_["part"], []).append(row_["said"])
            summary += " · deformed: " + ", ".join(f"{n} ({', '.join(v)})" for n, v in sorted(bent_.items()))
        short_ = [f"{r_['pieces']} of the {r_['asked']} asked fit on {' + '.join(r_['onto'])}"
                  for r_ in self._scatter_facts if "asked" in r_]
        if short_:   # (a.scatter: fewer pieces than were asked for kept their distance)
            summary += " · scatter: " + ", ".join(short_)
        live_ = {n: v for n, v in self._repeat_facts.items() if n in self._copies}
        if live_:   # (a.repeat: one part modelled, so many made - the parts the model still has)
            summary += " · repeats: " + ", ".join(
                f"{n} x{v['copies']} ({' in '.join(reversed(v['how']))})" for n, v in sorted(live_.items()))
        laid_ = {g: v for g, v in sorted(self._layer_facts.items(), key=lambda kv: (kv[0] != "main", kv[0])) if v}
        if laid_ and not self.geo:   # (each material's own layers and the share of the material each one covers)
            # (per layer: the share of its place that was asked -> the share of the material it covers)
            summary += " · layers: " + "; ".join(
                f"{g} " + ", ".join(f"{m_} " + " + ".join(rbx_layers.said(r_) for r_ in rows_)
                                    for m_, rows_ in sorted(v.items()))
                for g, v in laid_.items())
        tight = {g: v for g, v in sorted(self._uv_pack.items(), key=lambda kv: (kv[0] != "main", kv[0]))
                 if v.get("kept") == "kit" and g in objs and v["kit"] >= v["blender"] * UV_PACK_GAIN}
        # (the main mesh first, whatever the others are called; only a gain worth saying: UV_PACK_GAIN)
        if tight and not self.geo:   # (what the kit's own packing gained: the share of each map its faces cover)
            summary += " · packed by shape: " + ", ".join(   # (and what Blender's own layout covered)
                f"{g} {v['kit']:.0%} (Blender's {v['blender']:.0%})" for g, v in tight.items())
        if gate:
            next_action = gate["fix"]
            if stage["deferred"]:
                summary += f" · deferred until the silhouette is right: {', '.join(stage['deferred'])}"
        if self.geo:
            summary = "GEO check (shapes, mechanism, reference, deep checks — no bake / export; run without --geo for " \
                      "the full build) · " + (self._only_said + " · " if self._only_said else "") + summary
        elif quality["tier"] in ("hero", "aaa"):   # (the score LAST, as a report: never the lead, never the target)
            summary += (f" · report: floor {quality['score']}/100 ({quality['tier']} floor {quality['bar']}, iteration "
                        f"{quality['iteration']}) — the verdict is the verifier's and the owner's: lune run kit judge "
                        f"{self.name}")
        else:
            summary += (f" · report: score {quality['score']}/100 ({quality['tier']} bar {quality['bar']}, iteration "
                        f"{quality['iteration']}) — never the verdict: the owner's is")
        if self.geo:
            # a shape round is LOOKED AT (2026-11-11, card 32nd): the six views in the parts' own colours and a pair
            # per hero feature, in seconds (Workbench) — it printed numbers only, so a session shaped blind for rounds
            if bpy.app.background and "--no-preview" not in self.args:
                # (--blockout, kit blockout: also the clay views its sheet is made of, and each traced view's
                # overlap kept beside them)
                try:
                    facts["geo_views"] = rbx_judgeviews.geo(
                        self, list(objs.values()), self._plan_features, self._plan_traces, groups=objs,
                        clay="--blockout" in self.args,
                        extra={"references": [{k: r.get(k) for k in ("view", "iou", "diff")} for r in refs],
                               "bars": {v: o.get("bar") for v, o in self.ref_options.items()},
                               "stage": stage["stage"], "status": status})
                    summary += " · " + rbx_judgeviews.say(facts["geo_views"])
                except Exception as e:  # noqa: BLE001 — (the round's checks stand: its pictures are extra)
                    facts["geo_views_error"] = f"{type(e).__name__}: {str(e)[:200]}"
                    summary += f" · NO PICTURES of this round ({facts['geo_views_error']})"
                t = self._lap("render:geo_views", t)
            report = {"schema": 1, "asset": self.name, "mode": "geo", "status": status, "summary": summary,
                      "next_action": next_action, "stage": stage["stage"], "hero_features": hero_table,
                      "seconds": round(time.time() - self.started, 1), "facts": facts,
                      "design": [c for c in design if not c["ok"]], "groups": results,
                      "booleans": dict(self._bool_stats), "timing": self._timing}
            print(json.dumps(report))
            return report
        # build_id: fingerprint of what ships (meshes + maps) — a judge's verdict is valid for this exact build only
        import hashlib

        # (the mesh data + the maps — not the FBX bytes: an FBX carries its creation time, so an unchanged rebuild
        # got a new build_id and every judge verdict expired for nothing)
        digest = hashlib.sha1()
        for g in sorted(manifest["groups"]):
            info = manifest["groups"][g]
            self._mesh_sig(digest, objs[g], shading=True)
            for f in sorted(info["textures"].values() if isinstance(info["textures"], dict) else info["textures"]):
                path = f if os.path.isabs(f) else os.path.join(REPO, f)
                if os.path.isfile(path):
                    with open(path, "rb") as fh:
                        digest.update(fh.read())
        manifest["build_id"] = digest.hexdigest()[:12]
        manifest["joints"] = {j["name"]: j for j in self.joints.values() if j["group"] in manifest["groups"]}
        if self._trim_spec:   # a trim sheet: its bands, for every asset that takes one (a.trim)
            if self._trim_spec.get("tile"):   # (a.tile: what a Roblox MaterialVariant takes)
                tex_ = next(iter(manifest.get("groups", {}).values()), {}).get("textures") or {}
                manifest["tile"] = {"studs": self._trim_spec["studs"], "px": self.tex,
                                    "maps": {k_: os.path.basename(str(v_)) for k_, v_ in sorted(tex_.items())}}
            manifest["trim_sheet"] = {"studs": self._trim_spec["studs"], "px": self.tex, "bands": self._trim_spec["bands"],
                                      **({"tile": self._trim_spec["facts"]["tile"]} if "facts" in self._trim_spec else {})}
        if self._module:   # a module of a kit: its cell and the cells it takes
            manifest["module"] = {"grid": list(self._module), "cells": getattr(self, "_module_cells", None)}
            if self._module_family:   # (only a family's module: every other keeps its record as it was)
                manifest["module"].update(family=self._module_family,
                                          sides=getattr(self, "_module_sides_got", None) or {},
                                          open_parts=getattr(self, "_module_open", None) or [])
        if self._chains:   # a.reach: each chain's joints, its tip and its solved poses (Models.reach, Models.pose)
            manifest["chains"] = {n_: {"joints": c_["joints"], "tip": c_["tip"], "span": c_["span"],
                                       "poses": {p_: {"target": v_["target"], "values": v_["values"]}
                                                 for p_, v_ in c_["poses"].items() if not v_["problem"]}}
                                  for n_, c_ in sorted(self._chains.items())}
        if self._fractures:   # a.fracture: the whole's group and its pieces' groups (hidden until Models.shatter)
            manifest["fracture"] = {p_: {"whole": f_["was"], "groups": f_["groups"], "held": f_["held"]}
                                    for p_, f_ in sorted(self._fractures.items())}
        if self._far:   # a.far: the model's far stand-in, by Roblox's own name
            manifest["far"] = self._far
        if self.cycles:  # the action cycles for the game (Models.pose per key; frames at their fps)
            manifest["cycles"] = [{"name": c["name"], "fps": c["fps"], "keys": [[f, v] for f, v in c["keys"]],
                                   "marks": c["marks"], **({"play": c["play"]} if "play" in c else {})}
                                  for c in self.cycles]
        if self.strip:  # the take-apart order for the game / an animator (studs, the build's frame)
            manifest["disassembly"] = {"steps": self.strip["steps"], "base": self.strip["base"]}
        manifest["tier"] = self.quality
        manifest_path = os.path.join(EXPORTS, f"{self.name}.manifest.json")
        with open(manifest_path, "w", encoding="utf-8") as fh:
            json.dump(manifest, fh, indent=2)
        t = self._lap("manifest", t)
        if self.preview:  # six views (+ the brief's game camera) KEPT per build: kit judge <name> --pair compares two
            facts["judge_views"] = rbx_judgeviews.render(self, list(objs.values()), manifest, facts,
                                                         self._plan_features, self._plan_traces, groups=objs)
            self._lap("render:judge_views", t)
            if facts["judge_views"]:
                summary += " · " + rbx_judgeviews.say(facts["judge_views"])
        report = {
            "schema": 1,
            "asset": self.name,
            "status": status,
            "summary": summary,
            "next_action": next_action,
            "stage": stage["stage"],  # blockout (an outline below its bar) | detail | unmeasured (no traced view)
            "hero_features": hero_table,  # the brief's ranked features: route, picture, best px/mm
            "preview": _rel(sheet) if sheet else None,
            "details": _rel(details) if details else None,
            "manifest": _rel(manifest_path),
            "seconds": round(time.time() - self.started, 1),
            "cycles_device": rbx_core.current_cycles_device() or "unused",
            "booleans": dict(self._bool_stats),
            # baked vs reused from the bake cache, why, and any cache file that could not be written
            "bakes": {**self._bake_stats, "why": self._bake_why, **({"warnings": self._cache_warnings} if self._cache_warnings else {})},
            "timing": self._timing,
            "facts": facts,
            "design": [c for c in design if not c["ok"]],
            "sheet": SHEET_LAYOUT if sheet else None,
            "groups": results,
        }
        print(json.dumps(report))
        return report


# Module-level references to extracted methods and constants
_read_back = BuildPipelineMixin._read_back
_normal_said = BuildPipelineMixin._normal_said
_topology_check = BuildPipelineMixin._topology_check
_module_sides = BuildPipelineMixin._module_sides
_sheet_finish = BuildPipelineMixin._sheet_finish
_ways_check = BuildPipelineMixin._ways_check
_r6_wear_checks = BuildPipelineMixin._r6_wear_checks
GEN_QUAD_BAR = BuildPipelineMixin.GEN_QUAD_BAR
GEN_TOPO_MIN = BuildPipelineMixin.GEN_TOPO_MIN
_generated_topology = BuildPipelineMixin._generated_topology
_seam_check = BuildPipelineMixin._seam_check
_batch_checks = BuildPipelineMixin._batch_checks
_collision_cells = BuildPipelineMixin._collision_cells
_lod_cache_dir = BuildPipelineMixin._lod_cache_dir
_fidelity_of = BuildPipelineMixin._fidelity_of
_openings_check = BuildPipelineMixin._openings_check
_uv_check = BuildPipelineMixin._uv_check
_emit = BuildPipelineMixin._emit
_brep_normals = BuildPipelineMixin._brep_normals
_twin_normals = BuildPipelineMixin._twin_normals
_smooth_pieces = BuildPipelineMixin._smooth_pieces
_auto_references = BuildPipelineMixin._auto_references
_pose_as_pictured = BuildPipelineMixin._pose_as_pictured
_mates_check = BuildPipelineMixin._mates_check
_socket_across = BuildPipelineMixin._socket_across
_protect_places = BuildPipelineMixin._protect_places
_agree_check = BuildPipelineMixin._agree_check
_low_source = BuildPipelineMixin._low_source
_exploded = BuildPipelineMixin._exploded
_flat_parts = BuildPipelineMixin._flat_parts
_hard_edges_match = BuildPipelineMixin._hard_edges_match
_weighted_high = BuildPipelineMixin._weighted_high
_hard_edges_on_seams = BuildPipelineMixin._hard_edges_on_seams
_join = BuildPipelineMixin._join
_need = BuildPipelineMixin._need
_maps_by_need = BuildPipelineMixin._maps_by_need
_texel_bar_check = BuildPipelineMixin._texel_bar_check
_split_texel_poor = BuildPipelineMixin._split_texel_poor
_split_for_maps = BuildPipelineMixin._split_for_maps
_texel_places = BuildPipelineMixin._texel_places
_px_per_mm = BuildPipelineMixin._px_per_mm
_texel_poor = BuildPipelineMixin._texel_poor
_texel_check = BuildPipelineMixin._texel_check
build = BuildPipelineMixin.build

__all__ = [
    "BuildPipelineMixin",
    "GEN_QUAD_BAR",
    "GEN_TOPO_MIN",
    "_agree_check",
    "_auto_references",
    "_batch_checks",
    "_brep_normals",
    "_collision_cells",
    "_emit",
    "_exploded",
    "_fidelity_of",
    "_flat_parts",
    "_generated_topology",
    "_hard_edges_match",
    "_hard_edges_on_seams",
    "_join",
    "_lod_cache_dir",
    "_low_source",
    "_maps_by_need",
    "_mates_check",
    "_module_sides",
    "_need",
    "_normal_said",
    "_openings_check",
    "_pose_as_pictured",
    "_protect_places",
    "_px_per_mm",
    "_r6_wear_checks",
    "_read_back",
    "_seam_check",
    "_sheet_finish",
    "_smooth_pieces",
    "_socket_across",
    "_split_for_maps",
    "_split_texel_poor",
    "_texel_bar_check",
    "_texel_check",
    "_texel_places",
    "_texel_poor",
    "_topology_check",
    "_twin_normals",
    "_uv_check",
    "_ways_check",
    "_weighted_high",
    "build",
]
