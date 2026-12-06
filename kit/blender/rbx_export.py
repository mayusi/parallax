"""rbx_export.py — FBX/GLB export, plan/manifest checks, and preview/sheet rendering helpers extracted from rbx.py.

Provides ExportMixin (inherited by rbx.Asset) and module-level helper references.
Safe to import in both Blender 5.2 and standalone Python 3.11.
"""

import json
import math
import os
import sys

_HERE = os.path.dirname(os.path.abspath(__file__))
if _HERE not in sys.path:
    sys.path.insert(0, _HERE)

from rbx_core import (  # noqa: E402, F401
    BL_FROM_RBX,
    EXPORTS,
    Matrix,
    RENDERS,
    REPO,
    STUDIO_PRODUCT_STOPS,
    STUDIO_PRODUCT_STRENGTH,
    UPLOAD_TURN,
    Vector,
    _in_scope_piece,
    _rel,
    _replace,
    bmesh,
    bpy,
    cycles_device,
    flat_view,
    look,
    rbx_judgeviews,
    rbx_plan,
    rbx_precision,
    rbx_validate,
    studio_view,
)


class ExportMixin:
    """Mixin providing FBX/GLB export, build-plan checking, and preview/sheet helpers for rbx.Asset."""

    def also_gltf(self):
        """A glTF BESIDE THE FBX: every group is also written as <group>.glb (Roblox Studio's importer and most
        other tools read it) and named in the manifest (`glb`). The game is still built from the FBX; the glb is
        read back and must hold the same triangles in a box of the same size at the same place (`gltf` fails
        otherwise). A shape-only build (--geo) writes none."""
        self._also_glb = True

    def _export_glb(self, obj, fbx):
        """the group as a .glb beside its .fbx -> (the file's path as the manifest names it, None or what is
        wrong with it: the file read back must hold the group's triangles)"""
        path = (fbx if os.path.isabs(fbx) else os.path.join(REPO, fbx))[:-4] + ".glb"
        self._select_only(obj)
        bpy.ops.export_scene.gltf(filepath=path, export_format="GLB", use_selection=True, export_yup=True,
                                  export_apply=True)
        kinds = (bpy.data.objects, bpy.data.meshes, bpy.data.materials, bpy.data.images, bpy.data.textures,
                 bpy.data.collections, bpy.data.cameras, bpy.data.lights)
        before = [set(k) for k in kinds]
        wrong = None
        try:
            bpy.ops.import_scene.gltf(filepath=path)
            new = [o for o in bpy.data.objects if o not in before[0] and o.type == "MESH"]
            tris = 0
            for o in new:
                o.data.calc_loop_triangles()
                tris += len(o.data.loop_triangles)
            obj.data.calc_loop_triangles()
            bpy.context.view_layer.update()

            def box(objs_):
                pts = [o_.matrix_world @ Vector(c_) for o_ in objs_ for c_ in o_.bound_box]
                lo_ = [min(p_[i] for p_ in pts) for i in range(3)]
                hi_ = [max(p_[i] for p_ in pts) for i in range(3)]
                return lo_, hi_

            if tris != len(obj.data.loop_triangles):
                wrong = f"{obj.name}: its .glb holds {tris} triangles, the group {len(obj.data.loop_triangles)}"
            elif new:   # (the same box in the same place: a file on its side, or ten times too large, has neither)
                (la, ha), (lb, hb) = box([obj]), box(new)
                tol = max(1e-4, 2e-3 * max(h_ - l_ for l_, h_ in zip(la, ha)))
                if any(abs(a_ - b_) > tol for a_, b_ in zip(la + ha, lb + hb)):
                    wrong = (f"{obj.name}: its .glb reads back "
                             f"{' x '.join(format(h_ - l_, '.3g') for l_, h_ in zip(lb, hb))} at "
                             f"{', '.join(format((h_ + l_) / 2, '.3g') for l_, h_ in zip(lb, hb))}, the group is "
                             f"{' x '.join(format(h_ - l_, '.3g') for l_, h_ in zip(la, ha))} at "
                             f"{', '.join(format((h_ + l_) / 2, '.3g') for l_, h_ in zip(la, ha))}")
        except Exception as e:  # noqa: BLE001  (a check never ends a build: what went wrong is its finding)
            wrong = f"{obj.name}: its .glb could not be read back ({type(e).__name__}: {str(e).strip()[:100]})"
        finally:
            for k, was in zip(kinds, before):
                for item in [i for i in k if i not in was]:
                    k.remove(item)
            self._select_only(obj)
        return _rel(path), wrong

    def _export(self, obj):
        path = os.path.join(EXPORTS, f"{obj.name}.fbx")
        self._select_only(obj)
        gen = obj.data.uv_layers.get("gen_uv")
        if gen is not None:  # (baked into the atlas by now; Roblox reads the FIRST UV channel)
            obj.data.uv_layers.remove(gen)
        # measured (calibration mesh, read back with EditableMesh): Roblox's mesh import turns the FBX 180 deg
        # about Y and ignores the FBX axis header — so the geometry is pre-turned for the file, then restored
        obj.data.transform(UPLOAD_TURN)
        try:
            self._fbx(path)
        finally:
            obj.data.transform(UPLOAD_TURN.inverted())
        return _rel(path)

    @staticmethod
    def _fbx(path):
        bpy.ops.export_scene.fbx(
            filepath=path,
            use_selection=True,
            axis_forward="-Z",
            axis_up="Y",
            apply_unit_scale=True,
            apply_scale_options="FBX_SCALE_UNITS",
            bake_anim=False,
            add_leaf_bones=False,
            use_custom_props=True,
            path_mode="COPY",
            embed_textures=True,
        )

    def _plan(self):
        """-> (the parsed brief or None, the reference coverage, checks): routes (hero / aaa) and coverage (rbx_plan)"""
        name = self.optimize_of or self.name  # (a game version's brief and references are its master's)
        brief = rbx_plan.load_brief(rbx_plan.brief_path(name, self.script_path, REPO), REPO)
        ref_name = self.spec_name or name

        def read(rel):
            path = os.path.join(REPO, rel)
            if not os.path.isfile(path):
                return None
            with open(path, encoding="utf-8") as fh:
                return json.load(fh)

        spec = self.spec_inline or read(f"refs/{ref_name}.spec.json")
        views = read((spec or {}).get("views") or f"refs/{ref_name}.views.json")
        traces = rbx_plan.load_traces(ref_name, REPO, self.reference)
        # (kept for the pictures: every hero feature that names a box in a traced picture gets its own close-up
        # beside that box — rbx_judgeviews)
        self._plan_features, self._plan_traces = (brief or {}).get("hero_features") or [], traces
        cov = rbx_plan.coverage((brief or {}).get("hero_features") or [], traces, views, (spec or {}).get("length_mm"))
        checks = [c for c in (rbx_plan.routes_check(brief, self.quality),
                              rbx_plan.coverage_check(cov, self.quality, name),
                              self._methods_check(name)) if c]
        return brief, cov, checks

    def _methods_used(self):
        """the modelling methods this build really used, from its own records (never its script's text) ->
        {method: [(the part(s) each use was on, how many pieces it made)]}: a.repeat on Tooth with eleven copies ->
        {"repeat": [("Tooth", 12)]} (the part names let the check pair a use with its plan line: card 988z)"""
        used = {}
        for row in self._scatter_facts:
            used.setdefault("scatter", []).append((tuple(str(n) for n in row.get("onto") or ()),
                                                   int(row.get("pieces") or 0)))
        for name, v in self._repeat_facts.items():
            if any(not str(h).startswith("scatter") for h in v.get("how", ())):
                used.setdefault("repeat", []).append((name, 1 + len(self._copies.get(name, ()))))
        for part in sorted({str(r.get("part")) for r in self.design.get("deforms") or []}):
            used.setdefault("deform", []).append((part, 1))
        for row in self.design.get("sweeps") or []:
            used.setdefault("sweep", []).append((str(row.get("part") or ""), 1))
        for kind, part in sorted({("smooth" if r.get("kind") == "smooth" else "box modelling", str(r.get("part")))
                                  for r in self.design.get("modelled") or []}):
            used.setdefault(kind, []).append((part, 1))
        for call, times in self._calls.items():
            used.setdefault(call, []).extend([1] * times)
        return used

    @staticmethod
    def _shape_of(o):
        """a part's shape as the methods lock compares it: (vertices, faces, its three sizes sorted, its area)"""
        return (len(o.data.vertices), len(o.data.polygons), tuple(sorted(float(d) for d in o.dimensions)),
                float(sum(p.area for p in o.data.polygons)))

    def _typed_alike(self):
        """parts that are ONE shape made one by one: four or more with the same vertices and faces and, within
        1%, the same size and area - whatever their material, their group or a hair of difference (a part a.fuse
        absorbed counts as it was, and so does a cutter a.cut used up). Never the copies a.mirror / a.repeat /
        a.scatter made, never floaters.
        -> [[names], ...]. Read before anything is joined (build() keeps it)."""
        copies = {c.name for cs in self._copies.values() for c in cs}
        rows = [(o.name, self._shape_of(o)) for o, _g in self.parts
                if o.name not in copies and o.type == "MESH" and len(o.data.polygons) >= 4]
        rows += [(n, s) for n, s in self._fused_shapes if s[1] >= 4]
        rows += [(n, s) for n, s in self._cut_shapes if s[1] >= 4]   # (cutters a.cut used up, as they were)
        groups = []   # [(shape of the first, [names])]

        def near(a, b):
            return abs(a - b) <= 0.01 * max(abs(a), abs(b), 1e-9)

        for name, shape in rows:
            for first, names in groups:
                if shape[:2] == first[:2] and near(shape[3], first[3]) and \
                        all(near(x, y) for x, y in zip(shape[2], first[2], strict=True)):
                    names.append(name)
                    break
            else:
                groups.append((shape, [name]))
        return [sorted(set(names)) for _first, names in groups if len(set(names)) >= 4]

    def _methods_check(self, name):
        """THE METHODS LOCK at build time (rbx_plan.methods_check): a piece held to the lock (a new piece's own
        script: rbx_plan.methods_locked) is built by the methods its plan names, and types nothing alike one by
        one. -> a check, or None for a piece the lock does not hold."""
        if self.script_path and _in_scope_piece(self.script_path) and rbx_plan.lock_forced_off(self.script_path):
            # (switched off from the environment on a real piece: said, never silent - card 988z)
            return rbx_validate._check("methods_lock_off", False, "KIT_METHODS_LOCK=0", "unset",
                                       rbx_plan.lock_forced_off(self.script_path), "warn")
        if not self.script_path or not rbx_plan.methods_locked(self.script_path, REPO):
            return None
        if "--blockout" in self.args:   # (a blockout is boxes on purpose: the methods come with the real build)
            return None
        try:
            with open(rbx_plan.brief_path(name, self.script_path, REPO), encoding="utf-8") as fh:
                plan = rbx_plan.plan_parts(fh.read())
        except OSError:
            plan = []
        typed = self._typed if hasattr(self, "_typed") else self._typed_alike()
        return rbx_plan.methods_check(plan, self._methods_used(), typed)

    def _defer_lines(self, stage):
        """a blockout's internal-lines inputs say so: kit/vision/lines.py reports the lines as deferred, not failed"""
        for view in self.reference:
            path = os.path.join(RENDERS, f"{self.name}_ref_{view}_lines.json")
            if not os.path.isfile(path):
                continue
            with open(path, encoding="utf-8") as fh:
                info = json.load(fh)
            info["deferred"] = f"silhouette first: {rbx_plan.below_text(stage)}"
            with open(path, "w", encoding="utf-8") as fh:
                json.dump(info, fh, indent=1)

    def _keep_only(self, words):
        """--only: the parts whose names hold `words` (any case) stay, every other part is removed; the whole model's
        checks are switched off and said (self._only_said rides on the summary)"""
        w = str(words).lower()
        keep = [(o, g) for o, g in self.parts if w in o.name.lower()]
        if not keep:
            names = sorted({o.name.split("~")[0] for o, _g in self.parts})
            raise ValueError(f'--only "{words}": no part name holds it - the parts of this model: {", ".join(names)}')
        kept = {id(o) for o, _g in keep}
        for o, _g in self.parts:
            if id(o) not in kept:
                bpy.data.objects.remove(o, do_unlink=True)
        self.parts = keep
        # (the whole model's checks: they would read the missing parts as faults)
        self.reference, self.ref_options = {}, {}
        self._plan_features, self._plan_traces = [], {}
        self.joints, self.cycles, self._chains = {}, [], {}
        self._only_said = (f"ONLY {', '.join(sorted({o.name.split('~')[0] for o, _g in keep}))} "
                           f"({len(keep)} part{'s' if len(keep) != 1 else ''}): the whole model's checks (reference "
                           "outlines, hero features, joints, cycles, poses) were not run - a full --geo round runs them")

    def _r6(self, lo, hi):
        """A plain R6 character (5 studs tall) standing beside the model, for scale. Preview only."""
        mat = bpy.data.materials.new("PreviewR6")
        mat.use_nodes = True
        mat.node_tree.nodes.get("Principled BSDF").inputs["Base Color"].default_value = (0.32, 0.42, 0.62, 1)
        # Roblox-space placement: right of the model (+X), centred front/back, feet on the model's base
        x = hi.x + 2.5
        z = -(lo.y + hi.y) / 2  # Blender y -> Roblox -z
        out = []
        for nm, size, pos in (
            ("L Leg", (1, 2, 1), (-0.5, 1, 0)),
            ("R Leg", (1, 2, 1), (0.5, 1, 0)),
            ("Torso", (2, 2, 1), (0, 3, 0)),
            ("L Arm", (1, 2, 1), (-1.5, 3, 0)),
            ("R Arm", (1, 2, 1), (1.5, 3, 0)),
            ("Head", (1.2, 1.2, 1.2), (0, 4.6, 0)),
        ):
            bm = bmesh.new()
            bmesh.ops.create_cube(bm, size=1.0)
            bmesh.ops.scale(bm, vec=Vector(size), verts=bm.verts)
            mesh = bpy.data.meshes.new(f"R6_{nm}")
            bm.to_mesh(mesh)
            bm.free()
            obj = bpy.data.objects.new(f"R6_{nm}", mesh)
            obj.data.materials.append(mat)
            self.collection.objects.link(obj)
            obj.matrix_world = BL_FROM_RBX @ Matrix.Translation(Vector((x + pos[0], lo.z + pos[1], z + pos[2])))
            out.append(obj)
        return out

    def _preview(self, objs):
        """6 views: what a model needs to judge its own work (see SHEET_LAYOUT)."""
        sc = self.scene
        world = bpy.data.worlds.new("PreviewWorld")
        world.use_nodes = True
        bg = world.node_tree.nodes.get("Background")
        bg.inputs[0].default_value = (0.42, 0.45, 0.5, 1)
        bg.inputs[1].default_value = 0.8
        sc.world = world
        for nm, energy, rot in (("Key", 4.0, (50, 0, 30)), ("Fill", 1.3, (35, 0, 210))):
            light = bpy.data.objects.new(nm, bpy.data.lights.new(nm, "SUN"))
            light.data.energy = energy
            light.rotation_euler = [math.radians(v) for v in rot]
            self.collection.objects.link(light)
        corners = [o.matrix_world @ Vector(c) for o in objs for c in o.bound_box]
        lo = Vector((min(c.x for c in corners), min(c.y for c in corners), min(c.z for c in corners)))
        hi = Vector((max(c.x for c in corners), max(c.y for c in corners), max(c.z for c in corners)))
        center, radius = (lo + hi) / 2, max((hi - lo).length / 2, 0.01)
        r6 = self._r6(lo, hi)  # lo/hi are Blender space; _r6 converts
        r6_corners = [o.matrix_world @ Vector(c) for o in r6 for c in o.bound_box]
        all_c = corners + r6_corners
        hlo = Vector((min(c.x for c in all_c), min(c.y for c in all_c), min(c.z for c in all_c)))
        hhi = Vector((max(c.x for c in all_c), max(c.y for c in all_c), max(c.z for c in all_c)))
        bpy.ops.mesh.primitive_plane_add(size=max(radius, (hhi - hlo).length) * 20, location=(center.x, center.y, lo.z - 0.001))
        ground = bpy.context.active_object
        gm = bpy.data.materials.new("PreviewGround")
        gm.use_nodes = True
        gm.node_tree.nodes.get("Principled BSDF").inputs["Base Color"].default_value = (0.18, 0.19, 0.21, 1)
        ground.data.materials.append(gm)
        cam = bpy.data.objects.new("PreviewCam", bpy.data.cameras.new("PreviewCam"))
        self.collection.objects.link(cam)
        sc.camera = cam
        sc.render.resolution_x, sc.render.resolution_y = 640, 480
        sc.render.image_settings.file_format = "PNG"

        def fit_distance(focus, direction, pts, lens=50, margin=0.9):
            """Camera distance along `direction` at which every point fits the frame (tight, not a sphere)."""
            right = direction.cross(Vector((0, 0, 1)))
            right = right.normalized() if right.length > 1e-6 else Vector((1, 0, 0))
            up = right.cross(direction).normalized()
            sensor = 36.0
            tan_h = (sensor / 2) / lens * margin
            tan_v = tan_h * sc.render.resolution_y / sc.render.resolution_x
            need = 0.0
            for p in pts:
                rel = p - focus
                z = rel.dot(direction)
                need = max(need, z + abs(rel.dot(right)) / tan_h, z + abs(rel.dot(up)) / tan_v)
            return need

        def shoot(i, d, focus, rad, ortho=False, fit=None):
            direction = (BL_FROM_RBX.to_3x3() @ Vector(d)).normalized()
            if fit is not None:
                cam.data.type = "PERSP"
                cam.data.lens = 50
                cam.location = focus + direction * fit_distance(focus, direction, fit)
            elif ortho:
                cam.data.type = "ORTHO"
                # ortho_scale spans the WIDTH; the sheet tiles are 4:3, so fit the height too
                cam.data.ortho_scale = rad * 2 * 1.1 * (sc.render.resolution_x / sc.render.resolution_y)
                cam.location = focus + direction * (rad * 4 + 10)
            else:
                cam.data.type = "PERSP"
                cam.data.lens = 50
                cam.location = focus + direction * (rad / math.tan(math.radians(17)) * 1.15)
            cam.data.clip_end = rad * 50 + 100
            cam.rotation_euler = (focus - cam.location).to_track_quat("-Z", "Y").to_euler()
            path = os.path.join(RENDERS, f"_{self.name}_{i}.png")
            sc.render.filepath = path
            bpy.ops.render.render(write_still=True)
            return path

        def show(objs_, visible):
            for o in objs_:
                o.hide_render = not visible

        tiles = []
        # hero: Cycles close-up of the model alone, filling the frame — the baked normal/AO/edge wear show here
        show(r6, False)
        rim = bpy.data.objects.new("Rim", bpy.data.lights.new("Rim", "SUN"))
        rim.data.energy = 3.0
        rim.rotation_euler = [math.radians(v) for v in (60, 0, 160)]
        self.collection.objects.link(rim)
        sc.render.engine = "CYCLES"
        cycles_device(sc)
        sc.cycles.samples = 48
        sc.cycles.use_denoising = True
        sc.cycles.denoising_use_gpu = sc.cycles.device == "GPU"  # same denoiser (OIDN) on the GPU: 4.8 -> 1.0 s a shot, within 1/255 of the CPU (= a CPU rerun)
        self._studio(objs, (0.42, 0.45, 0.5))
        show([ground], False)
        tiles.append(shoot(0, (-0.75, 0.4, -0.6), center, radius, fit=corners))
        show([ground], True)
        rim.hide_render = True
        bpy.data.objects["StudioSoftbox"].hide_render = True
        sc.world = world
        hcenter, hradius = (hlo + hhi) / 2, max((hhi - hlo).length / 2, 0.01)
        # the rest: Workbench (fast, flat studio light + cavity + outline: reads FORM, not lighting)
        sc.render.engine = "BLENDER_WORKBENCH"
        flat_view(sc)  # flat colours stay true (white is white), no studio exposure left behind
        sh = sc.display.shading
        sh.light = "STUDIO"
        sh.color_type = "TEXTURE"
        sh.show_cavity = True
        sh.cavity_type = "BOTH"
        sh.show_object_outline = True
        sh.object_outline_color = (0.05, 0.05, 0.05)
        world.color = (0.42, 0.45, 0.5)
        tiles.append(shoot(1, (0.7, 0.45, 0.7), center, radius))
        labels = {1: rbx_precision.project_labels(sc, cam, self._labels)}
        # scale: the model beside an R6 character — is it the right size for a player?
        show(r6, True)
        tiles.append(shoot(2, (-0.7, 0.35, -0.7), hcenter, hradius, fit=corners + r6_corners))
        show(r6, False)
        show([ground], False)
        # orthographic front / side / top
        # each orthographic view is framed on ITS OWN extents (a tall lamp still fills its top view)
        ex = hi - lo  # Blender: x = Roblox x, y = Roblox -z, z = Roblox y
        aspect = sc.render.resolution_x / sc.render.resolution_y
        for i, d, (w, h) in ((3, (0, 0, -1), (ex.x, ex.z)), (4, (1, 0, 0), (ex.y, ex.z)), (5, (0, 1, 0.0001), (ex.x, ex.y))):
            tiles.append(shoot(i, d, center, max(w / aspect, h) / 2, ortho=True))
            if i in (3, 4):
                labels[i] = rbx_precision.project_labels(sc, cam, self._labels)
        with open(os.path.join(RENDERS, f"{self.name}.labels.json"), "w", encoding="utf-8") as fh:
            json.dump({"cols": 3, "tile": [sc.render.resolution_x, sc.render.resolution_y], "tiles": labels}, fh)
        return self._sheet(tiles, cols=3)

    def _studio(self, objs, camera_bg, box=None, look="honest"):
        """Product-shot light: the camera sees `camera_bg`; reflections and lighting see a bright soft environment;
        one large area light gives graded highlights. Suns are hidden (a sun gives a flat face ONE uniform highlight
        — whole faces blow out — and a dark world makes polished metal reflect black). -> the softbox object.
        look="honest" (default: every measured render, the colour chart's selftest) reflects a soft sky — colours
        true, the way Roblox metal reflects its sky; look="product" (the judge's and the showcase's pictures: the
        owner's call, 2026-10-07) reflects a DARK room with bright softbox strips, the way a product photographer
        lights polished steel — under the soft sky a polished slide read as matte grey primer (the judge, 54.5)."""
        sc = self.scene
        for nm in ("Key", "Fill", "Rim"):
            if nm in bpy.data.objects:
                bpy.data.objects[nm].hide_render = True
        world = bpy.data.worlds.new("StudioWorld")
        world.use_nodes = True
        wn = world.node_tree.nodes
        cam_bg, env = wn.get("Background"), wn.new("ShaderNodeBackground")
        cam_bg.inputs[0].default_value = (*camera_bg, 1)
        env.inputs[0].default_value = (0.55, 0.57, 0.6, 1)
        env.inputs[1].default_value = 0.9
        # reflections + light from a real photo studio (Blender's bundled CC0 HDRI, Poly Haven studio_small_01):
        # metal shows softbox gradients instead of a flat grey, the way product shots make materials read
        hdri = os.path.join(bpy.utils.system_resource("DATAFILES", path="studiolights/world"), "studio.exr")
        if os.path.isfile(hdri):
            tex = wn.new("ShaderNodeTexEnvironment")
            tex.image = bpy.data.images.load(hdri, check_existing=True)
            world.node_tree.links.new(tex.outputs["Color"], env.inputs["Color"])
            env.inputs[1].default_value = 0.8
        # reflections see a bright sky gradient (ground, white horizon, pale blue zenith) instead of the dark studio
        # room — the way Roblox metals reflect its sky. Measured on a chart of known albedos: gold read near-black
        # (L 51 against its albedo's 85); with the sky, L 75 at 90% of its true chroma (kit selftest: studio is honest)
        links = world.node_tree.links
        tc, sep, rng, ramp, sky = (wn.new(t) for t in ("ShaderNodeTexCoord", "ShaderNodeSeparateXYZ", "ShaderNodeMapRange",
                                                       "ShaderNodeValToRGB", "ShaderNodeBackground"))
        links.new(tc.outputs["Generated"], sep.inputs["Vector"])  # (in a world: the view direction)
        rng.inputs["From Min"].default_value, rng.inputs["From Max"].default_value = -1.0, 1.0
        links.new(sep.outputs["Z"], rng.inputs["Value"])
        links.new(rng.outputs["Result"], ramp.inputs["Fac"])
        el = ramp.color_ramp.elements
        if look == "product":
            # a dark room (the floor darkest), one long softbox strip just above the horizon and one overhead: a
            # polished flat shows a dark face with a bright band, a round part (the can, a pin) stripes of light
            stops = STUDIO_PRODUCT_STOPS
            el[0].position, el[0].color = stops[0][0], (*stops[0][1:], 1)
            el[1].position, el[1].color = stops[-1][0], (*stops[-1][1:], 1)
            for pos, *rgb in stops[1:-1]:
                el.new(pos).color = (*rgb, 1)
        else:
            el[0].position, el[0].color = 0.42, (0.30, 0.28, 0.25, 1)
            el[1].position, el[1].color = 1.0, (0.70, 0.78, 0.92, 1)
            el.new(0.5).color = (0.95, 0.95, 0.95, 1)
        links.new(ramp.outputs["Color"], sky.inputs["Color"])
        sky.inputs["Strength"].default_value = STUDIO_PRODUCT_STRENGTH if look == "product" else 1.5
        gloss, refl = wn.new("ShaderNodeLightPath"), wn.new("ShaderNodeMixShader")
        links.new(gloss.outputs["Is Glossy Ray"], refl.inputs["Fac"])
        links.new(env.outputs["Background"], refl.inputs[1])
        links.new(sky.outputs["Background"], refl.inputs[2])
        path_, mix = wn.new("ShaderNodeLightPath"), wn.new("ShaderNodeMixShader")
        links.new(path_.outputs["Is Camera Ray"], mix.inputs["Fac"])
        links.new(refl.outputs["Shader"], mix.inputs[1])
        links.new(cam_bg.outputs["Background"], mix.inputs[2])
        links.new(mix.outputs["Shader"], wn.get("World Output").inputs["Surface"])
        sc.world = world
        if box is not None:  # (the judge views' sticky frame: the same light, build after build)
            lo, hi = Vector(box[0]), Vector(box[1])
        else:
            cs = [o.matrix_world @ Vector(c) for o in objs for c in o.bound_box]
            lo = Vector((min(c.x for c in cs), min(c.y for c in cs), min(c.z for c in cs)))
            hi = Vector((max(c.x for c in cs), max(c.y for c in cs), max(c.z for c in cs)))
        rad = max((hi - lo).length / 2, 0.1)
        name = "StudioSoftbox"
        if name in bpy.data.objects:
            bpy.data.objects.remove(bpy.data.objects[name])
        soft = bpy.data.objects.new(name, bpy.data.lights.new(name, "AREA"))
        soft.data.size = rad * 1.6
        soft.data.energy = 60 * rad * rad
        soft.location = (lo + hi) / 2 + (BL_FROM_RBX.to_3x3() @ Vector((-0.4, 1.0, -0.3))).normalized() * rad * 2.2
        soft.rotation_euler = ((lo + hi) / 2 - soft.location).to_track_quat("-Z", "Y").to_euler()
        self.collection.objects.link(soft)
        studio_view(sc)
        return soft

    def _regions_file(self):
        """refs/<name>.regions.json — the reference split into named regions, each with its model parts and yes/no
        questions (made once per reference; see the 3D skill). None when there is none."""
        path = self.regions_path or os.path.join(REPO, "refs", f"{self.name}.regions.json")
        if not os.path.isfile(path):
            return None
        with open(path, encoding="utf-8") as fh:
            return json.load(fh)

    def region_map(self, path):
        """Use this region map instead of refs/<name>.regions.json (a fixture's, made at run time). The manifest names
        it (regions_file), so `kit judge` reads the same one."""
        self.regions_path = path if os.path.isabs(path) else os.path.join(REPO, path)

    def _regions_from_parts(self):
        """[(region name, lo, hi)] world boxes of the parts each region names (prefix match), before the join."""
        spec = self._regions_file()
        if not spec:
            return []
        out = []
        for reg in spec.get("regions", []):
            prefixes = tuple(reg.get("parts", []))
            pts = [o.matrix_world @ Vector(c) for o, _g in self.parts if prefixes and o.name.startswith(prefixes) for c in o.bound_box]
            if not pts:
                out.append((reg["name"], None, None))
                continue
            lo = Vector((min(c.x for c in pts), min(c.y for c in pts), min(c.z for c in pts)))
            hi = Vector((max(c.x for c in pts), max(c.y for c in pts), max(c.z for c in pts)))
            out.append((reg["name"], lo, hi))
        return out

    def _region_renders(self, objs):
        """Cycles close-up of every region, from the hero (reference) viewpoint, framed on that region's parts:
        build/renders/<name>_r_<region>.png. The judge sheet pairs each with its reference crop — details too
        small to see on the whole-model sheet become a third of the frame. Each region is framed on a STICKY box
        (rbx_judgeviews: kept while its parts still fit it), so two builds' close-ups share a camera and the light
        is placed on the model's sticky frame. -> {region: path or None}"""
        sc = self.scene
        for o in sc.objects:
            if o.type == "MESH":
                o.hide_render = o not in objs
        boxes = rbx_judgeviews.region_boxes(self, objs)
        self._studio(objs, (0.012, 0.012, 0.015), box=rbx_judgeviews.frame(self, objs)["box"], look="product")
        sc.render.engine = "CYCLES"
        cycles_device(sc)
        sc.cycles.samples = 32
        sc.cycles.use_denoising = True
        sc.cycles.denoising_use_gpu = sc.cycles.device == "GPU"
        sc.render.resolution_x, sc.render.resolution_y = 640, 480
        cam = bpy.data.objects.new("RegionCam", bpy.data.cameras.new("RegionCam"))
        self.collection.objects.link(cam)
        sc.camera = cam
        cam.data.lens = 50
        direction = (BL_FROM_RBX.to_3x3() @ Vector((-0.75, 0.4, -0.6))).normalized()
        right = direction.cross(Vector((0, 0, 1))).normalized()
        up = right.cross(direction).normalized()
        tan_h = 18.0 / 50 * 0.78
        tan_v = tan_h * 480 / 640
        out = {}
        for name, lo, hi in boxes:
            if lo is None:
                out[name] = None  # no part matches its prefixes: the region map names parts this model lacks
                continue
            focus = (lo + hi) / 2
            pts = [Vector((x, y, z)) for x in (lo.x, hi.x) for y in (lo.y, hi.y) for z in (lo.z, hi.z)]
            need = max(
                max(
                    max((p - focus).dot(direction) + abs((p - focus).dot(right)) / tan_h, (p - focus).dot(direction) + abs((p - focus).dot(up)) / tan_v)
                    for p in pts
                ),
                0.05,
            )
            cam.location = focus + direction * need
            cam.rotation_euler = (focus - cam.location).to_track_quat("-Z", "Y").to_euler()
            cam.data.clip_start = 0.005
            cam.data.clip_end = need * 20 + 50
            path = os.path.join(RENDERS, f"{self.name}_r_{name}.png")
            tmp = path[:-4] + ".tmp.png"
            sc.render.filepath = tmp
            bpy.ops.render.render(write_still=True)
            _replace(tmp, path)
            out[name] = _rel(path)
        bpy.data.objects.remove(cam)
        return out

    def _details(self, objs):
        """Close-ups for the critique: the model split in thirds along its longest axis, each third seen from the
        upper right and from above-left, filling the frame — joints, mounts, screws, text, gaps are visible here
        and NOT on the full sheet. Cycles under the PRODUCT studio (the judge's pictures: the owner's call,
        2026-10-07) — a Workbench render showed albedo under a matcap: no roughness, no sheen, no normal map, so a
        burnished edge, a smudge or a satin slide could not be seen where the judges look closest ("clean flat CG",
        the Glock, 2026-10-09). -> build/renders/<name>_details.png"""
        sc = self.scene
        corners = [o.matrix_world @ Vector(c) for o in objs for c in o.bound_box]
        lo = Vector((min(c.x for c in corners), min(c.y for c in corners), min(c.z for c in corners)))
        hi = Vector((max(c.x for c in corners), max(c.y for c in corners), max(c.z for c in corners)))
        ext = hi - lo
        ax = max(range(3), key=lambda i: ext[i])
        for o in sc.objects:
            if o.type == "MESH" and o not in objs:
                o.hide_render = True
        self._studio(objs, rbx_judgeviews.BG, box=(lo, hi), look="product")
        sc.render.engine = "CYCLES"
        cycles_device(sc)
        sc.cycles.samples = 32
        sc.cycles.use_denoising = True
        sc.cycles.denoising_use_gpu = sc.cycles.device == "GPU"
        cam = bpy.data.objects.new("DetailCam", bpy.data.cameras.new("DetailCam"))
        self.collection.objects.link(cam)
        sc.camera = cam
        cam.data.lens = 50
        sc.render.resolution_x, sc.render.resolution_y = 640, 480
        tiles = []
        k = 0
        for third in range(3):
            a0 = lo[ax] + ext[ax] * third / 3
            a1 = lo[ax] + ext[ax] * (third + 1) / 3
            sub_lo, sub_hi = lo.copy(), hi.copy()
            sub_lo[ax], sub_hi[ax] = a0, a1
            focus = (sub_lo + sub_hi) / 2
            rad = max((sub_hi - sub_lo).length / 2, 0.01)
            for d in ((0.75, -0.25, 0.45), (-0.55, -0.35, 0.8)):
                direction = Vector(d).normalized()
                cam.location = focus + direction * (rad / math.tan(math.radians(17)) * 0.95)
                cam.rotation_euler = (focus - cam.location).to_track_quat("-Z", "Y").to_euler()
                cam.data.clip_start = 0.01
                cam.data.clip_end = rad * 60 + 50
                path = os.path.join(RENDERS, f"_{self.name}_d{k}.png")
                sc.render.filepath = path
                bpy.ops.render.render(write_still=True)
                tiles.append(path)
                k += 1
        bpy.data.objects.remove(cam)
        return self._sheet(tiles, cols=3, suffix="_details")

    def _sheet(self, tiles, cols, suffix=""):
        import numpy as np

        imgs = []
        for p in tiles:
            im = bpy.data.images.load(p)
            w, h = im.size
            px = np.empty(w * h * 4, dtype=np.float32)
            im.pixels.foreach_get(px)
            imgs.append(px.reshape(h, w, 4))
            bpy.data.images.remove(im)
            os.remove(p)
        h, w = imgs[0].shape[:2]
        rows = (len(imgs) + cols - 1) // cols
        grid = np.ones((h * rows, w * cols, 4), dtype=np.float32)
        for k, img in enumerate(imgs):
            r, c = divmod(k, cols)
            # Blender pixel rows run bottom-up: sheet row 0 (top) is the highest band of the array.
            y0 = (rows - 1 - r) * h
            grid[y0 : y0 + h, c * w : (c + 1) * w] = img
        out = bpy.data.images.new(f"{self.name}_sheet", w * cols, h * rows, alpha=True)
        out.pixels.foreach_set(grid.ravel())
        path = os.path.join(RENDERS, f"{self.name}{suffix}.png")
        tmp = path[:-4] + ".tmp.png"
        out.filepath_raw = tmp
        out.file_format = "PNG"
        out.save()
        _replace(tmp, path)
        return path


# Module-level references to extracted methods
also_gltf = ExportMixin.also_gltf
_export_glb = ExportMixin._export_glb
_export = ExportMixin._export
_fbx = ExportMixin._fbx
_plan = ExportMixin._plan
_methods_used = ExportMixin._methods_used
_shape_of = ExportMixin._shape_of
_typed_alike = ExportMixin._typed_alike
_methods_check = ExportMixin._methods_check
_defer_lines = ExportMixin._defer_lines
_keep_only = ExportMixin._keep_only
_r6 = ExportMixin._r6
_preview = ExportMixin._preview
_studio = ExportMixin._studio
_regions_file = ExportMixin._regions_file
region_map = ExportMixin.region_map
_regions_from_parts = ExportMixin._regions_from_parts
_region_renders = ExportMixin._region_renders
_details = ExportMixin._details
_sheet = ExportMixin._sheet

__all__ = [
    "ExportMixin",
    "_defer_lines",
    "_details",
    "_export",
    "_export_glb",
    "_fbx",
    "_keep_only",
    "_methods_check",
    "_methods_used",
    "_plan",
    "_preview",
    "_r6",
    "_region_renders",
    "_regions_file",
    "_regions_from_parts",
    "_shape_of",
    "_sheet",
    "_studio",
    "_typed_alike",
    "also_gltf",
    "region_map",
]
