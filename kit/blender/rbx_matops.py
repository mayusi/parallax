"""rbx_matops.py — PBR material definitions, scan layering, normal stamps/ornaments, wear masks,
vertex paint, trim sheets, decals, and wood-grain helpers extracted from rbx.py.

Provides MaterialOpsMixin (inherited by rbx.Asset) and module-level helper references.
Safe to import in both Blender 5.2 and standalone Python 3.11.
"""

import json
import math
import os
import re
import sys
import zlib

_HERE = os.path.dirname(os.path.abspath(__file__))
if _HERE not in sys.path:
    sys.path.insert(0, _HERE)

from rbx_core import (  # noqa: E402, F401
    BAKE_CACHE,
    BL_FROM_RBX,
    BUILD,
    PAINT_STALE,
    PATTERNS,
    REPO,
    STAMP_CAVITY_MM,
    STRIP_ON,
    STRIP_S,
    STRIP_T,
    TEXTURES,
    UPLOAD_TURN,
    Vector,
    _drop_micro_faces,
    _endgrain,
    _grain_along_u,
    _low_guarded,
    _rel,
    _svg_mask,
    _wood,
    bmesh,
    bpy,
    grain_axis,
    json,
    math,
    os,
    rbx_critic,
    rbx_cutout,
    rbx_layers,
    rbx_mask,
    rbx_paint,
    rbx_pbr,
    rbx_project,
    rbx_scans,
    rbx_stamps,
    rbx_trim,
    rbx_validate,
    rbx_wear,
    re,
    zlib,
)


class MaterialOpsMixin:
    """Mixin providing material, scan, stamp/ornament, mask, vertex-paint, trim, and decal helpers for rbx.Asset."""

    def material(self, name, color, metal=0.0, rough=0.6, wear=None, alpha=1.0, emit=0.0, chip=None, under=None, grime=None, pattern=None, pattern_scale=1.0, scan=None, scan_m=None, relief=None, scan_mix=1.0, pbr=True, satin=False, pattern_mm=None, burnish=None,
                 smudge=None, pattern_depth=1.0, burnish_mm=None, rub=None, life=None, finish=None, vary=0.0,
                 grain=None, grime_tone="dirt", scan_grain=None, scan_color=None, dust=None, layers=None,
                 pattern_axis=None):
        """PBR material. wear 0..1 bakes noise grime + rough patches so surfaces don't look plastic.
        emit > 0 makes it GLOW in game (SurfaceAppearance emissive: a mask + strength; 2-6 reads as lit-up).
        chip 0..1: paint chipped off the edges, showing `under` (default bare steel) — the AAA "used" read.
        dust 0..1: dust settled on the UPWARD faces (the baked world-space normal: a barrel's top head, a canister's
        upper flank — never its sides or underside), thicker in recesses, wiped off the edges, broken up by noise (the
        mesh-map texturing AAA tools do: Substance's world-space-normal dust generator).
        grime 0..1: dirt settled in crevices (darker, rougher, brownish where ambient occlusion is deep) AND low on
        the object (dirt settles at the bottom). pattern: hex | weave | brushed | grid | coat — fine machined micro-relief
        baked into normal + roughness (slate panels: hex, grips: grid, carbon parts: weave, bare metal: brushed,
        painted metal: coat); wood — grain along each part's own long axis and a tone that differs board to board
        (planks, crates, chests, handles: make every board its own part and the grain follows it);
        pattern_scale > 1 = bigger cells / wider rings.
        REAL-SCALE patterns (the sculpt a real part carries): pattern="checkering" (a grip's diamonds), "knurl" (a round
        part's rolled diamonds), "stipple" (punched dimples), "pebble" (a rubber grip's bumps), "pyramids" (raised
        flat-topped squares: a Glock Gen 5's grip) with pattern_mm= their real pitch — sized at the bake from the
        group's measured texture density (px per mm of its UVs), so 20 lines per inch IS 1.27 mm on the model
        (`kit refs dims` for the real pitch; `kit library inspect` measures it back).
        scan="Metal008": a SCANNED surface (rbx_scans: the owner-approved CC0 scans in ~/.cache/roblox-kit/materials —
        metal, wood, leather, plastic, concrete, rock, bricks): its real colour mottling, roughness patches and relief,
        box-projected at real size (scan_m metres per repeat: the scan's listed size, else 1 m; studs -> metres via
        real_scale(), else 1 stud = 0.28 m). `color` and `rough` stay the averages — the scan adds the variation.
        relief scales its bump (1 = about 1.5 mm of real height; default: scan_mix — a scan mixed in at 0.1 bumps at
        0.1 too: a full-strength scratch relief under a 10 % scan read as crackled grain on a lacquered shell, the
        Gjallarhorn 2026-10-07); scan_mix 0..1 how much of the scan's colour and roughness variation shows (a
        polished part: 0.4).
        Physically based (rbx_pbr, the critic's pbr_values + roughness_variation): metal 0 or 1, a metal's base
        180-255 sRGB, a non-metal's 30-240 — rbx.finish("gunmetal_parkerized") / rbx.real("Iron") give right values.
        satin=True: a partial metalness on purpose (a satin / silk look); pbr=False: deliberate stylisation — neither
        check judges this material (the verdict's facts.pbr lists it).
        burnish 0..1: a DARK finish's rubbed edges (a nitrided slide, a polymer frame, black anodizing): toward a worn
        satin grey and smoother — visible wear that is NOT bare metal (chips are: on a black gun they read as bake
        artifacts). smudge 0..1: handling marks — the open flats' roughness broken up in finger-sized patches
        (rbx_wear). pattern_depth: how deep the pattern's relief reads (its normal slope and the shadow between its
        features), 1 = the pattern's own; a moulded grip's raised squares read as "a faint dot pattern" at 1.
        burnish_mm: how wide the rubbed band is either side of an edge (mm of surface, default 1): a holstered slide's
        edges wear 2-3 mm wide — at 1 mm, ~4 px where judges look, eight fresh judges in a row read "no wear at all"
        (the Glock, 2026-10-10). A group bakes one band: its burnished materials' widest.
        rub 0..1: a dark finish WORN ON ITS FLATS in broad patches (a holstered slide's front flanks, a grip polished
        where the hand holds, a floor plate scuffed) toward a satin grey — the wear seen at a glance (rbx_wear.rub).
        life="new" | "light" | "used" | "heavy": what the object's life did to this surface — the wear keys above for
        its class (rbx_pbr.LIFE_CLASS: a bare metal, a dark coating, a dark polymer / rubber, paint, a lighter non-metal
        like wood or stone), worked out from its own values (finish= names it: rbx.finish(..., life=) passes both).
        Every wear key given here wins over the level's: life="used", rub=0.8. "used" = the owner-rated Glock's.
        vary 0..1: the colour VARIES about its own value — a board's tone drifting along it, an oxide's mottling, paint
        thicker here and thinner there (rbx_wear.vary: +-16% value over ~120 mm, +-8% over ~25 mm, a warm / cool
        drift; object-space noise, seamless across UV islands). The average stays the measured colour.
        pattern="endgrain": a sawn trunk's / log's growth rings round the tree's axis through each part's centre,
        pattern_mm a year (default 3) — grain=(x, y, z) that axis in Roblox axes (default: the part's long axis; a
        stump's cut: grain=(0, 1, 0)).
        grime_tone "dirt" (default: a dark brown that darkens) | "stain": an ochre-brown that soaks into porous recesses
        (aged bone, ivory, clay, old plaster) | "dust": a light grey-beige that settles in the
        recesses — the only grime a dark finish can show (a black gun's serrations, a dark car's seams).
        layers=[rbx.layer("rust", where="chipped", amount=0.8), rbx.layer("soot", where="low", opacity=0.6), ...]:
        the material's OWN LAYERS, in the order written (the last one lies on top) — each a named surface
        (rbx_layers.KINDS: rust, moss, snow, mud, soot; or any name with its own color=), as THICK as it lies
        (thick_mm=: relief in the normal map; a named layer has its own, 0 is a stain), shown where its source
        says (where= all | edges | cavities | flats | up | low | chipped) on the share of those texels asked
        (amount=: the share of that PLACE), the highest-ranked first, broken up by noise. They go on after this
        material's chips and grime and before its dust, and take the occlusion's shading of what they lie on. A
        layer changed, added or taken out reads the last bake's passes; ONE helper pass is baked the first time a
        group's layers need something no pass holds (its materials' coverage where no material has a wear number;
        "up"; "low"). The report says what each covered (facts.layers, the summary's `layers:`).
        """
        layers = rbx_layers.resolve(layers, name)
        worn = rbx_pbr.resolve_life({"wear": wear, "chip": chip, "grime": grime, "burnish": burnish,
                                     "burnish_mm": burnish_mm, "smudge": smudge, "rub": rub},
                                    life, color, metal, rough, finish=finish, painted=under is not None)
        wear, chip, grime, burnish, burnish_mm, smudge, rub = (worn[k] for k in ("wear", "chip", "grime", "burnish",
                                                                                 "burnish_mm", "smudge", "rub"))
        if not 0.25 <= float(pattern_depth) <= 4.0:
            raise ValueError(f'material "{name}": pattern_depth={pattern_depth} — 0.25..4')
        for k_, v_ in (("burnish", burnish), ("smudge", smudge), ("rub", rub), ("vary", vary)):
            if not 0.0 <= float(v_) <= 1.0:
                raise ValueError(f'material "{name}": {k_}={v_} — 0..1')
        if not 0.2 <= float(burnish_mm) <= 6.0:
            raise ValueError(f'material "{name}": burnish_mm={burnish_mm} — 0.2..6 mm')
        if dust is not None and not 0.0 <= float(dust) <= 1.0:
            raise ValueError(f'material "{name}": dust={dust} — 0..1')
        if grime_tone not in ("dirt", "dust", "stain"):
            raise ValueError(f'material "{name}": grime_tone="{grime_tone}" — "dirt", "dust" or "stain"')
        if pattern is not None and pattern not in PATTERNS:
            raise ValueError(f'pattern="{pattern}" — use one of {", ".join(PATTERNS)}')
        # pattern_axis (H6 / S3): the axis a pattern runs by ON THE MODEL - "lathe" rings round it, "brushed" streaks
        # along it (given, a brushed finish follows the model, not the map's rows; not given, as before), "flake"
        # needs none: "X" | "Y" | "Z", or (that, (x, y, z) a point on it in mm)
        if pattern_axis is not None:
            rbx_wear.axis_of(pattern_axis)   # (validates it)
            if pattern not in ("lathe", "brushed"):
                raise ValueError(f'material "{name}": pattern_axis= is read by pattern="lathe" or "brushed" only')
        mat = bpy.data.materials.new(f"{self.name}_{name}")
        mat.use_nodes = True
        nt = mat.node_tree
        bsdf = nt.nodes.get("Principled BSDF")
        base = (*color, 1.0)
        bsdf.inputs["Metallic"].default_value = metal
        bsdf.inputs["Roughness"].default_value = rough
        bsdf.inputs["Alpha"].default_value = alpha
        # (wear= is NOT in the nodes: its mottle is laid on the baked passes, rbx_wear.mottle in _bake_inner - a wood,
        # an end grain or a scan multiplies this colour, so the mottle multiplies their product just the same)
        bsdf.inputs["Base Color"].default_value = base
        if pattern == "wood":
            _wood(nt, bsdf, pattern_scale)
        elif pattern == "endgrain":   # (a ring pattern_mm wide, 3 mm a year by default — real_scale() first)
            _endgrain(nt, bsdf, float(pattern_mm or 3.0) / float(self.mm_per_stud or 280.0))
        if scan is not None:
            # (scan_color: the scan's COLOUR variation alone, 0..1 — its roughness and relief stay at scan_mix: a pale new
            #  oak wants a faint grain but a fully varied roughness, or it reads as plastic)
            self._scan_material(nt, bsdf, scan, scan_m, scan_mix if relief is None else relief, scan_mix,
                                color_mix=scan_color, grain_up=scan_grain == "up")
        if emit > 0:
            bsdf.inputs["Emission Color"].default_value = base
            bsdf.inputs["Emission Strength"].default_value = emit
        self.mats[name] = {
            "mat": mat,
            "alpha": alpha,
            "color": tuple(color),
            "metal": metal,
            "rough": rough,
            "pbr": bool(pbr),
            "satin": bool(satin),
            "emit": emit,
            "wear": wear,
            "chip": chip,
            "under": tuple(under) if under else (0.56, 0.57, 0.6),
            "grime": grime,
            "burnish": float(burnish),
            "burnish_mm": float(burnish_mm),
            "rub": float(rub),
            "smudge": float(smudge),
            "life": life,
            "vary": float(vary),
            "grain": tuple(float(c) for c in grain) if grain is not None else None,
            "grime_tone": grime_tone,
            "dust": float(dust or 0.0),
            "layers": layers,
            "pattern": pattern,
            "pattern_scale": pattern_scale,
            "pattern_mm": float(pattern_mm) if pattern_mm else None,
            "pattern_depth": float(pattern_depth),
            **({"pattern_axis": pattern_axis} if pattern_axis is not None else {}),
            "scan": scan,
        }
        return mat

    def _scan_material(self, nt, bsdf, scan, scan_m, relief, mix=1.0, color_mix=None, grain_up=False):
        """a scan's variation on top of the material's own colour / roughness, its height as a bump (rbx_scans).
        color_mix: the colour variation's own strength (default: mix; 0 = the colour untouched).
        grain_up (a.material(scan_grain="up")): the scan's grain runs UP a round body (a barrel's staves) — its side
        faces read the scan at (height, arc round the up axis), its lids flat; the box projection laid the grain
        across the barrel's staves"""
        import numpy as np

        info = rbx_scans.find(scan)

        def measure(path, srgb):
            img = bpy.data.images.load(path, check_existing=True)
            px = np.empty(len(img.pixels), np.float32)
            img.pixels.foreach_get(px)
            rgb = px.reshape(-1, 4)[::7, :3].astype(np.float64)  # (a sample of the texels is the same average)
            if srgb:  # (8-bit maps hold display values: averaged in linear, as `color` is)
                rgb = np.where(rgb <= 0.04045, rgb / 12.92, ((rgb + 0.055) / 1.055) ** 2.4)
            return [float(v) for v in rgb.mean(axis=0)]

        st = rbx_scans.stats(scan, measure)
        coord = nt.nodes.new("ShaderNodeTexCoord")
        mapping = nt.nodes.new("ShaderNodeMapping")
        if grain_up:
            # WORLD space, Z up (object space is the Roblox frame, Y up, on a part — and Blender's, Z up, on the joined
            # group the bake renders: read there, the grain stayed across the staves). Sides: (z, atan2(y, x) * rho) —
            # u along the height, the grain with it; lids (|normal.z| > 0.7): (x, y). A hard switch: a blended
            # coordinate is a smear.
            geo = nt.nodes.new("ShaderNodeNewGeometry")
            sep = nt.nodes.new("ShaderNodeSeparateXYZ")
            nt.links.new(geo.outputs["Position"], sep.inputs[0])

            def math(op, a, b=None):
                m = nt.nodes.new("ShaderNodeMath")
                m.operation = op
                for i, v in enumerate((a, b)):
                    if v is None:
                        continue
                    if isinstance(v, (int, float)):
                        m.inputs[i].default_value = float(v)
                    else:
                        nt.links.new(v, m.inputs[i])
                return m.outputs["Value"]

            x, y, z = sep.outputs["X"], sep.outputs["Y"], sep.outputs["Z"]
            rho = math("SQRT", math("ADD", math("MULTIPLY", x, x), math("MULTIPLY", y, y)))
            arc = math("MULTIPLY", math("ARCTAN2", y, x), rho)
            # (which way the scan's grain runs in ITS picture: Wood049 / Wood066 lie along u, Wood096 / Wood092 along v
            #  — measured, so any scan's grain ends up running up the staves)
            side = nt.nodes.new("ShaderNodeCombineXYZ")
            along_u = _grain_along_u(info["maps"]["color"])
            nt.links.new(z if along_u else arc, side.inputs["X"])
            nt.links.new(arc if along_u else z, side.inputs["Y"])
            lid = nt.nodes.new("ShaderNodeCombineXYZ")
            nt.links.new(x, lid.inputs["X"])
            nt.links.new(y, lid.inputs["Y"])
            nsep = nt.nodes.new("ShaderNodeSeparateXYZ")
            nt.links.new(geo.outputs["Normal"], nsep.inputs[0])
            is_lid = math("GREATER_THAN", math("ABSOLUTE", nsep.outputs["Z"]), 0.7)
            pick = nt.nodes.new("ShaderNodeMix")
            pick.data_type = "VECTOR"
            nt.links.new(is_lid, pick.inputs["Factor"])
            nt.links.new(side.outputs["Vector"], pick.inputs["A"])
            nt.links.new(lid.outputs["Vector"], pick.inputs["B"])
            nt.links.new(pick.outputs["Result"], mapping.inputs["Vector"])
        else:
            nt.links.new(coord.outputs["Object"], mapping.inputs["Vector"])

        def tex(kind):
            img = bpy.data.images.load(info["maps"][kind], check_existing=True)
            if kind != "color":
                img.colorspace_settings.name = "Non-Color"
            node = nt.nodes.new("ShaderNodeTexImage")
            node.image = img
            node.projection = "FLAT" if grain_up else "BOX"
            node.projection_blend = 0.3
            nt.links.new(mapping.outputs["Vector"], node.inputs["Vector"])
            return node

        # colour: the material's own colour x the scan's variation around 1 (wear's mottle is laid on the baked pass)
        col = tex("color")
        norm = nt.nodes.new("ShaderNodeMix")
        norm.data_type, norm.blend_type = "RGBA", "MULTIPLY"
        norm.inputs["Factor"].default_value = 1.0
        nt.links.new(col.outputs["Color"], norm.inputs["A"])
        norm.inputs["B"].default_value = (*[1.0 / max(m, 1e-4) for m in st["mean_color"]], 1.0)
        mul = nt.nodes.new("ShaderNodeMix")
        mul.data_type, mul.blend_type = "RGBA", "MULTIPLY"
        cm = mix if color_mix is None else color_mix
        mul.inputs["Factor"].default_value = max(0.0, min(1.0, cm))  # base x lerp(1, variation, mix)
        base_in = bsdf.inputs["Base Color"]
        if base_in.is_linked:
            nt.links.new(base_in.links[0].from_socket, mul.inputs["A"])
        else:
            mul.inputs["A"].default_value = tuple(base_in.default_value)
        nt.links.new(norm.outputs["Result"], mul.inputs["B"])
        nt.links.new(mul.outputs["Result"], base_in)
        # roughness: the material's own value + the scan's deviation from its average
        if "rough" in info["maps"] and "mean_rough" in st:
            r = tex("rough")
            dev = nt.nodes.new("ShaderNodeMath")
            dev.operation = "SUBTRACT"
            nt.links.new(r.outputs["Color"], dev.inputs[0])
            dev.inputs[1].default_value = st["mean_rough"]
            amt = nt.nodes.new("ShaderNodeMath")
            amt.operation = "MULTIPLY"
            nt.links.new(dev.outputs["Value"], amt.inputs[0])
            amt.inputs[1].default_value = max(0.0, min(1.0, mix))
            add = nt.nodes.new("ShaderNodeMath")
            add.operation, add.use_clamp = "ADD", True
            rough_in = bsdf.inputs["Roughness"]
            if rough_in.is_linked:
                nt.links.new(rough_in.links[0].from_socket, add.inputs[0])
            else:
                add.inputs[0].default_value = rough_in.default_value
            nt.links.new(amt.outputs["Value"], add.inputs[1])
            nt.links.new(add.outputs["Value"], rough_in)
        # metalness: a metal scan's own map — the rust streaks, oxide and grime on a scanned steel are NOT metal: the
        # material's metal x lerp(1, the map, mix). A fully metal scan (its map 1 everywhere) changes nothing; a
        # dielectric material (metal 0) never turns metal from a scan
        metal_in = bsdf.inputs["Metallic"]
        if "metal" in info["maps"] and (metal_in.is_linked or metal_in.default_value > 0.0):
            mt = tex("metal")
            k = max(0.0, min(1.0, mix))
            lerp = nt.nodes.new("ShaderNodeMath")
            lerp.operation, lerp.use_clamp = "MULTIPLY_ADD", True  # map x mix + (1 - mix)
            nt.links.new(mt.outputs["Color"], lerp.inputs[0])
            lerp.inputs[1].default_value = k
            lerp.inputs[2].default_value = 1.0 - k
            times = nt.nodes.new("ShaderNodeMath")
            times.operation, times.use_clamp = "MULTIPLY", True
            if metal_in.is_linked:
                nt.links.new(metal_in.links[0].from_socket, times.inputs[0])
            else:
                times.inputs[0].default_value = metal_in.default_value
            nt.links.new(lerp.outputs["Value"], times.inputs[1])
            nt.links.new(times.outputs["Value"], metal_in)
        # relief: the scan's height as a bump (the bake's rounded edges ride under it: _bake_inner)
        bump = None
        if "height" in info["maps"]:
            h = tex("height")
            bump = nt.nodes.new("ShaderNodeBump")
            bump.name = bump.label = "kit_scan_bump"
            nt.links.new(h.outputs["Color"], bump.inputs["Height"])
            normal_in = bsdf.inputs["Normal"]
            if normal_in.is_linked:
                nt.links.new(normal_in.links[0].from_socket, bump.inputs["Normal"])
            nt.links.new(bump.outputs["Normal"], normal_in)
        self._scan_nodes.append((mapping, bump, float(scan_m or info["tile_m"]), float(relief)))

    def _scale_scans(self):
        """the scans' repeat and relief in this model's units (studs), now that real_scale() is known"""
        stud_m = (self.mm_per_stud / 1000.0) if self.mm_per_stud else 0.28
        for mapping, bump, tile_m, relief in self._scan_nodes:
            k = stud_m / tile_m
            mapping.inputs["Scale"].default_value = (k, k, k)
            if bump is not None:
                bump.inputs["Distance"].default_value = relief * 0.0015 / stud_m

    def _mat(self, name):
        if name not in self.mats:
            known = ", ".join(sorted(self.mats)) or "(none — call a.material(...) first)"
            raise KeyError(f'unknown material "{name}"; defined: {known}')
        return self.mats[name]["mat"]

    CONTACT_KINDS = ("hand", "rub", "ground", "drip")

    def contact(self, kind, at=None, size=None, falloff=None, part=None, pad=0.0):
        """WHERE USE TOUCHES IT — an intent map the bake's wear follows (a real object wears where it is used, not
        evenly): kind="hand" (a grip, a handle, a trigger guard: smudged and polished, and the grime wiped off),
        "rub" (a holster's or a pocket's worn flats and burnished edges), "ground" (where it rests or is dragged:
        grime and scuffs), "drip" (what runs DOWN from a fitting, a seam, a bolt: rust-and-grime streaks under the
        box, rbx_wear.drip). at / size: a box in the model's frame (studs, x right, y up, z back) — or part=: the box
        of that part (and its mirrored twins), grown by pad studs: the use follows the part, never a box typed by hand
        (call it after the part is made). falloff: how far (studs) the touch fades outside the box (default a fifth
        of its smallest side); for "drip", how far the streaks run below it (default 4x the box's height). Several
        boxes of a kind add up. The build's facts say how much of each group's surface each kind touched (contacts).
            a.contact("hand", at=(0, 0.35, 0.1), size=(0.2, 0.4, 0.25))      # the grip
            a.contact("hand", part="GripPanelL", pad=0.01)                    # ...or the part the hand holds
            a.contact("ground", at=(0, 0.02, 0), size=(1.2, 0.05, 0.8))       # the base it stands on
            a.contact("drip", part="HoseFittingL", falloff=0.3)               # streaks under a fitting"""
        if kind not in self.CONTACT_KINDS:
            raise ValueError(f'contact: kind="{kind}" — one of {", ".join(self.CONTACT_KINDS)}')
        if part is not None:
            objs = [o for o, _g in self.parts if o.name == part]
            if not objs:
                raise ValueError(f'contact: no part "{part}" yet (parts: {", ".join(o.name for o, _g in self.parts)[:200]})')
            objs += self._copies.get(part, [])
            rbx_from_bl = BL_FROM_RBX.inverted()
            for o in objs:   # (each twin its own box: the left hand's grip is not the right one's)
                pts = [list(rbx_from_bl @ (o.matrix_world @ Vector(c))) for c in o.bound_box]
                at_, size_ = rbx_wear.box_from_points(pts, float(pad))
                self.contact(kind, at=at_, size=size_, falloff=falloff)
            return
        if at is None or size is None:
            raise ValueError("contact: at= and size= (a box, studs), or part= (a part's name)")
        size = tuple(float(v) for v in size)
        if len(size) != 3 or min(size) <= 0:
            raise ValueError("contact: size=(x, y, z) studs, all > 0")
        fall = float(falloff) if falloff is not None else (size[1] * 4.0 if kind == "drip" else min(size) / 5.0)
        self.contacts.append({"kind": kind, "at": tuple(float(v) for v in at), "size": size, "falloff": max(fall, 1e-4)})

    def stamp(self, kind, at, size, facing="-Z", reach=None, px_per_mm=8.0, around=None, turn=0.0, **opts):
        """DETAIL STAMPED INTO THE NORMAL MAP — no triangles (rbx_stamps: rivets, screws, bolts, vent, panel_line,
        grille, knurl, weld, stitches, socket, treadplate, louver, hinge, rib, hammered, nameplate; the ornament reliefs
        rope, fluting, milgrain, scales, scroll): the small detail an AAA artist stamps instead of modelling, where the
        light catches it (an acanthus, a feather row - organic ornament - is a.ornament from a drawn picture).
        at: the stamp's centre ON the surface (studs, the model's frame); size=(w, h): studs along the face's right
        and up as seen from outside it; facing: the face's outward axis (+X -X +Y -Y +Z -Z). Every surface facing
        that way within `reach` studs of `at` along it (default: a third of the stamp's short side) takes it — a
        curved part a little, a flat face fully. opts go to the kind (count=, radius_mm=, drive="cross", slats=,
        width_mm=, depth_mm=, line=True, pitch_mm=, height_mm=, ripple_mm=: see rbx_stamps). px_per_mm: the height
        field's sampling (the bake's own texel size limits what shows: kit look closeup at hero distance).
            a.stamp("rivets", at=(0, 0.6, -0.04), size=(0.24, 0.04), facing="-Z", count=5)
            a.stamp("panel_line", at=(0.2, 0.3, -0.04), size=(0.3, 0.2), width_mm=1.2)
        around=(axis, centre): WRAPPED round a cylinder instead of projected flat - axis "X" | "Y" | "Z" (the kit's
        frame), centre any point on it (studs); the radius is `at`'s distance from the axis, the stamp's width runs
        round it as arc length (its right as seen from outside at `at`), its height along the axis, and it lands on
        every surface within `reach` of that radius whose face turns outward (facing= is not read):
            a.stamp("knurl", at=(0, 0.3, -0.05), size=(0.31, 0.1), around=("Y", (0, 0, 0)))   # round a 0.05 grip
        turn=: degrees the stamp is turned about its facing (counter-clockwise as seen from outside) - its long
        side along any direction on the face, not only the face's right or up (a.stitch_line lays a seam that way)"""
        rbx_stamps.check(kind, **opts)   # (an unknown kind or option, a count under 1: refused here, not in the bake)
        rbx_stamps.facing_axes(facing)   # (validates it)
        if self._mirrors or self._repeats or len(self._frames) > 1:   # (at= is the model's own frame: never silently placed once)
            raise ValueError("stamp: not inside a.mirror(...) / a.repeat(...) / a.frame(...) — give each stamp its "
                             "own at= and facing= in the model's frame (one per side, one per copy)")
        w, h = (float(v) for v in size)
        if min(w, h) <= 0:
            raise ValueError("stamp: size=(w, h) studs, both > 0")
        group = "main"   # (the group of the smallest part round `at`: whose baked map the stamp lands in)
        best = None
        rbx_from_bl = BL_FROM_RBX.inverted()
        for o, g in self.parts:
            pts = [rbx_from_bl @ (o.matrix_world @ Vector(c)) for c in o.bound_box]
            lo = [min(p[i] for p in pts) - 0.01 for i in range(3)]
            hi = [max(p[i] for p in pts) + 0.01 for i in range(3)]
            if all(lo[i] <= at[i] <= hi[i] for i in range(3)):
                vol = (hi[0] - lo[0]) * (hi[1] - lo[1]) * (hi[2] - lo[2])
                if best is None or vol < best:
                    best, group = vol, g
        st = {"kind": kind, "at": tuple(float(v) for v in at), "size": (w, h), "facing": facing.upper(),
              "group": group,
              "reach": float(reach) if reach is not None else min(w, h) / 3.0,
              "px_per_mm": float(px_per_mm), "opts": dict(sorted(opts.items()))}
        if float(turn):   # (only when turned: every other stamp's dict - its bake key - unchanged)
            if around is not None:
                raise ValueError("stamp: turn= is for a stamp laid flat on a face, not one wrapped round= an axis")
            st["turn"] = float(turn)
        if around is not None:
            st["wrap"] = rbx_stamps.wrap_of(around, st["at"])
            if reach is None:   # (round a cylinder: the reach is radial - a third of the radius at most)
                st["reach"] = min(st["reach"], st["wrap"]["radius"] / 3.0)
        self.stamps.append(st)

    def stitch_line(self, points, facing="-Z", thread_mm=1.2, pitch_mm=None, width=None, reach=None):
        """A SEWN SEAM ALONG A LINE (card maah: "a seam that follows a curve"): stitches stamped leg by leg along
        `points` (the model's frame, studs, ON a face turned `facing`), each leg's stamp turned to run along it.
        thread_mm: the thread's width; pitch_mm: a stitch and its gap (default 4 threads); width: the stamp's
        height across the line (default 3 threads). A curve: give it as many points as it bends.
            a.stitch_line([(x, y, -0.05) for x, y in arc], facing="-Z", thread_mm=1.0)"""
        mm = float(self.mm_per_stud or 280.0)
        pts = [tuple(float(c) for c in p_) for p_ in points]
        if len(pts) < 2:
            raise ValueError("stitch_line: two or more points")
        n_, r_, u_ = rbx_stamps.facing_axes(facing)
        across = float(width) if width else 3.0 * float(thread_mm) / mm
        legs = 0
        for p0, p1 in zip(pts, pts[1:]):
            d = [b - a for a, b in zip(p0, p1)]
            dx, dy = sum(x * y for x, y in zip(d, r_)), sum(x * y for x, y in zip(d, u_))
            length = math.hypot(dx, dy)
            if length < 1e-9:
                continue
            opts = {"thread_mm": float(thread_mm)}
            if pitch_mm:
                opts["pitch_mm"] = float(pitch_mm)
            self.stamp("stitches", tuple((a + b) / 2 for a, b in zip(p0, p1)), (length, across), facing=facing,
                       reach=reach, turn=math.degrees(math.atan2(dy, dx)), **opts)
            legs += 1
        self.design.setdefault("stitch_lines", []).append({"legs": legs, "facing": facing})

    def ornament(self, mask, at, width=None, height=None, facing="-Z", depth_mm=0.8, profile="round", cut=False,
                 edge_mm=None, reach=None, px_per_mm=10.0, threshold=0.5, invert=False, around=None):
        """A DRAWN ORNAMENT AS RELIEF in the normal map (H4) - scrollwork, filigree, a crest, an engraved line, a
        moulding's motif - from a mask picture: a .png (dark lines on light paper, or by its alpha), a .npy / .npz,
        or an .svg (its filled shapes, drawn by Blender's own importer at 2048 px). Raised depth_mm (cut=True:
        engraved), its edge shaped over edge_mm (default: the depth) by profile: "round" (a rounded bead), "v" (a
        chamfer to a sharp ridge: an engraver's V cut) or "flat" (a sharp-walled plateau), from the EXACT distance of
        each pixel to the ornament's border. Placed like a.stamp: centre `at` on the surface, `width` (or `height`)
        in studs along the face as seen from outside it (the other side from the picture's own proportions), facing
        the face's outward axis. The build's stamp_texels check reads the THINNEST STROKE: an ornament finer than
        2.5 texels of its baked map is said (make it larger, give its group a larger map, or model it).
        around=(axis, centre): wrapped round a cylinder (a grip, a barrel, a column) instead of projected flat - its
        width as arc length round the axis (see a.stamp).
            a.ornament("assets/models/refs/scroll.svg", at=(0, 0.4, -0.051), width=0.3, depth_mm=0.6, profile="v")
            a.ornament("assets/models/refs/crest.png", at=(0.2, 0.3, -0.05), height=0.12, cut=True)"""
        if width is None and height is None:
            raise ValueError("ornament: width= or height= (studs)")
        src = str(mask).replace("\\", "/")
        if src.lower().endswith(".svg"):
            src = _svg_mask(src)
        opts = {"mask": src, "depth_mm": float(depth_mm), "profile": profile}
        if cut:
            opts["cut"] = True
        if edge_mm is not None:
            opts["edge_mm"] = float(edge_mm)
        if float(threshold) != 0.5:
            opts["threshold"] = float(threshold)
        if invert:
            opts["invert"] = True
        rbx_stamps.check("ornament", **opts)
        on = rbx_stamps.ornament_mask(dict(opts), rbx_stamps.read_mask(src).shape)
        if not on.any():
            raise ValueError(f"ornament: {mask} has no ornament in it (nothing past threshold={threshold}"
                             f"{'; invert=True reads light lines on dark' if not invert else ''})")
        rows, cols = on.shape
        if width is not None and height is not None:
            w, h = float(width), float(height)
        elif width is not None:
            w = float(width)
            h = w * rows / cols
        else:
            h = float(height)
            w = h * cols / rows
        self.stamp("ornament", at, (w, h), facing=facing, reach=reach, px_per_mm=px_per_mm, around=around, **opts)

    def _stamp_bump(self, nt, normal_in, cavity=False):
        """the normal bake's stamp layer: every a.stamp's height field projected along its facing and summed into
        one Bump node fed by `normal_in` (the bevel's rounded-edge normal) -> (its Normal output, the nodes made).
        cavity=True: the same field as a 0..1 RECESS mask instead (STAMP_CAVITY_MM of depth = 1) — the helper
        channel that darkens what a stamp cuts in (a vent's slots, a grille's holes read faint without it)"""
        import numpy as np  # noqa: PLC0415

        mm = float(self.mm_per_stud or 280.0)
        made = []
        geo = nt.nodes.new("ShaderNodeNewGeometry")
        made.append(geo)

        def node(kind_, **inputs):
            n_ = nt.nodes.new(kind_)
            made.append(n_)
            for k_, v_ in inputs.items():
                if isinstance(v_, (int, float, Vector)):
                    n_.inputs[k_].default_value = v_
                else:
                    nt.links.new(v_, n_.inputs[k_])
            return n_

        def vec(op, a_, b_):
            n_ = node("ShaderNodeVectorMath")
            n_.operation = op
            for i_, x_ in enumerate((a_, b_)):
                if isinstance(x_, Vector):
                    n_.inputs[i_].default_value = x_
                else:
                    nt.links.new(x_, n_.inputs[i_])
            return n_

        def math(op, a_, b_):
            n_ = node("ShaderNodeMath")
            n_.operation = op
            for i_, x_ in enumerate((a_, b_)):
                if isinstance(x_, (int, float)):
                    n_.inputs[i_].default_value = float(x_)
                else:
                    nt.links.new(x_, n_.inputs[i_])
            return n_.outputs["Value"]

        def ramp(value, lo, hi, to_lo, to_hi):
            r_ = node("ShaderNodeMapRange")
            r_.inputs["From Min"].default_value = lo
            r_.inputs["From Max"].default_value = max(hi, lo + 1e-6)
            r_.inputs["To Min"].default_value = to_lo
            r_.inputs["To Max"].default_value = to_hi
            nt.links.new(value, r_.inputs["Value"])
            return r_.outputs["Result"]

        total = None
        for i, st in enumerate(self.stamps):
            if cavity and st["kind"] in rbx_stamps.OPEN_KINDS:   # (an open, shallow dimple holds no dirt)
                continue
            w, h = st["size"]
            img = self._stamp_imgs.get(i)
            if img is None:
                hf = rbx_stamps.height(st["kind"], (w * mm, h * mm), st["px_per_mm"], **st["opts"])
                H, W = hf.shape
                img = bpy.data.images.new(f"kit_stamp_{i}_{st['kind']}", W, H, float_buffer=True, is_data=True)
                px = np.repeat(np.flipud(hf)[..., None], 4, axis=2)   # (Blender's rows run bottom to top)
                px[..., 3] = 1.0
                # (is_data: Non-Color already — setting a generated image's colour space AFTER its pixels regenerates
                #  it blank: every stamp baked as nothing, 2026-10-18)
                img.pixels.foreach_set(px.astype(np.float32).ravel())
                self._stamp_imgs[i] = img
            wrap = st.get("wrap")
            if wrap:   # round a cylinder: u = the arc from `at` round the axis, v = along the axis
                axis = BL_FROM_RBX.to_3x3() @ Vector(wrap["axis"])
                e1 = BL_FROM_RBX.to_3x3() @ Vector(wrap["out"])        # (outward at `at`)
                e2 = axis.cross(e1)                                    # (the picture's right there)
                c_ = BL_FROM_RBX @ Vector(wrap["centre"])
                d_ = vec("SUBTRACT", geo.outputs["Position"], c_).outputs["Vector"]
                a_ = vec("DOT_PRODUCT", d_, e1).outputs["Value"]
                b_ = vec("DOT_PRODUCT", d_, e2).outputs["Value"]
                ang = math("ARCTAN2", b_, a_)
                u_ = math("ADD", math("DIVIDE", math("MULTIPLY", ang, wrap["radius"]), w), 0.5)
                v_ = math("ADD", math("DIVIDE", math("SUBTRACT", vec("DOT_PRODUCT", d_, axis).outputs["Value"],
                                                     wrap["along"]), h), 0.5)
                rad = math("SQRT", math("ADD", math("MULTIPLY", a_, a_), math("MULTIPLY", b_, b_)), 0.0)
                # (the outward direction at each point: its offset from the axis, normalised)
                along_ = vec("DOT_PRODUCT", d_, axis).outputs["Value"]
                ax_ = node("ShaderNodeVectorMath")
                ax_.operation = "SCALE"
                ax_.inputs[0].default_value = Vector(axis)
                nt.links.new(along_, ax_.inputs["Scale"])
                out_ = vec("NORMALIZE", vec("SUBTRACT", d_, ax_.outputs["Vector"]).outputs["Vector"], Vector((0, 0, 0)))
                uv = node("ShaderNodeCombineXYZ", X=u_, Y=v_)
                tex = node("ShaderNodeTexImage", Vector=uv.outputs["Vector"])
                tex.image, tex.extension, tex.interpolation = img, "CLIP", "Linear"
                near = ramp(math("ABSOLUTE", math("SUBTRACT", rad, wrap["radius"]), 0.0), st["reach"] * 0.7,
                            st["reach"], 1.0, 0.0)
                turned = ramp(vec("DOT_PRODUCT", geo.outputs["Normal"], out_.outputs["Vector"]).outputs["Value"],
                              0.35, 0.7, 0.0, 1.0)
                # (only the half of the cylinder the picture covers: the arc's ends are where u leaves 0..1 - and
                #  the far side, where atan2 jumps, is beyond them for any picture under a full turn)
                sep = node("ShaderNodeSeparateColor", Color=tex.outputs["Color"])
                one = math("MULTIPLY", math("MULTIPLY", sep.outputs["Red"], near), turned)
                total = one if total is None else math("ADD", total, one)
                continue
            nrm, right, up = (BL_FROM_RBX.to_3x3() @ Vector(tuple(v)) for v in rbx_stamps.facing_axes(st["facing"]))
            if st.get("turn"):   # (turned about the facing: its long side along any direction on the face)
                c_, s_ = float(np.cos(np.radians(st["turn"]))), float(np.sin(np.radians(st["turn"])))   # (math: a node helper here)
                right, up = right * c_ + up * s_, up * c_ - right * s_
            centre = BL_FROM_RBX @ Vector(st["at"])
            d_ = vec("SUBTRACT", geo.outputs["Position"], centre).outputs["Vector"]
            u_ = math("ADD", math("DIVIDE", vec("DOT_PRODUCT", d_, right).outputs["Value"], w), 0.5)
            v_ = math("ADD", math("DIVIDE", vec("DOT_PRODUCT", d_, up).outputs["Value"], h), 0.5)
            uv = node("ShaderNodeCombineXYZ", X=u_, Y=v_)
            tex = node("ShaderNodeTexImage", Vector=uv.outputs["Vector"])
            tex.image, tex.extension, tex.interpolation = img, "CLIP", "Linear"
            # only the surface at the stamp (within reach along its facing) and turned toward it (not the back face)
            along = math("ABSOLUTE", vec("DOT_PRODUCT", d_, nrm).outputs["Value"], 0.0)
            near = ramp(along, st["reach"] * 0.7, st["reach"], 1.0, 0.0)
            turned = ramp(vec("DOT_PRODUCT", geo.outputs["Normal"], nrm).outputs["Value"], 0.35, 0.7, 0.0, 1.0)
            sep = node("ShaderNodeSeparateColor", Color=tex.outputs["Color"])
            one = math("MULTIPLY", math("MULTIPLY", sep.outputs["Red"], near), turned)
            total = one if total is None else math("ADD", total, one)
        if cavity:
            if total is None:   # (only open kinds: nothing is a recess)
                total = math("ADD", 0.0, 0.0)
            return ramp(total, -STAMP_CAVITY_MM, 0.0, 1.0, 0.0), made
        bump = node("ShaderNodeBump", Height=total, Normal=normal_in)
        bump.inputs["Strength"].default_value = 1.0
        bump.inputs["Distance"].default_value = 1.0 / mm   # (the field is in mm; the scene's unit is the stud)
        return bump.outputs["Normal"], made

    @_low_guarded("a.zone", lambda part, *a, **k: [part])
    def zone(self, part, mat, where, split=()):
        """A REGION of one part in another material: a grip's textured panels on a moulded frame (the real Glock Gen
        5: square pyramids on the grip's flat sides and straps, its rounded corners between them smooth border bands —
        one material per part showed none of it). where(center, normal) -> bool, called per face with both in the
        model's frame (studs; x right, y up, z back). split: [(point, normal), ...] planes (the same frame) the mesh is
        cut along FIRST, so the zone's edges run straight along them (by whole faces alone, a big-faceted grip's
        boundary came out in ragged blotches). The part's COPIES (a.mirror, a.repeat) are zoned as the part is:
        each of their faces is asked at the place on the PART it is a copy of (a tooth's painted tip is on every
        tooth of the row). -> the part's own faces given `mat` (said in the design facts: zones)"""
        obj = next((o for o, _g in self.parts if o.name == part), None)
        if obj is None:
            raise ValueError(f'zone: no part "{part}" (make the part first)')
        m = self._mat(mat)
        to_rbx = BL_FROM_RBX.inverted()
        n, twins = 0, [o for o in self._copies.get(part, []) if o.name in self._copy_place]
        for o in [obj, *twins]:
            # (the part as modelled -> this copy, the model's frame; the part itself only as a scattered piece)
            place = self._copy_place.get(o.name) if (o is not obj or part in self._placed) else None
            unplace = None if place is None else place.inverted()
            mats = o.data.materials
            idx = next((i for i, x in enumerate(mats) if x == m), None)
            if idx is None:
                mats.append(m)
                idx = len(mats) - 1
            mw = o.matrix_world
            if split:
                inv = mw.inverted()
                bm = bmesh.new()
                bm.from_mesh(o.data)
                for co, no in split:
                    co, no = Vector(co), Vector(no)
                    if place is not None:   # (the plane where this copy has it: a normal goes by the inverse transpose)
                        co, no = place @ co, unplace.to_3x3().transposed() @ no
                    p_l = inv @ (BL_FROM_RBX @ co)
                    n_l = (inv.to_3x3() @ (BL_FROM_RBX.to_3x3() @ no)).normalized()
                    bmesh.ops.bisect_plane(bm, geom=bm.verts[:] + bm.edges[:] + bm.faces[:], plane_co=p_l,
                                           plane_no=n_l)
                # a plane through a vertex, or along an edge, cuts zero-area slivers off its faces (the Glock's grip
                # split: 35 — the build failed degenerate_faces): collapsed, as after a clamped bevel
                bm = _drop_micro_faces(bm)
                bm.to_mesh(o.data)
                bm.free()
            nm = to_rbx.to_3x3() @ mw.to_3x3().inverted().transposed()
            back_n = None if place is None else place.to_3x3().transposed()
            hit = 0
            for poly in o.data.polygons:
                c = to_rbx @ (mw @ poly.center)
                nv = (nm @ poly.normal).normalized()
                if place is not None:
                    c, nv = unplace @ c, (back_n @ nv).normalized()
                if where((c.x, c.y, c.z), (nv.x, nv.y, nv.z)):
                    poly.material_index = idx
                    hit += 1
            if o is obj:
                n = hit
        self.design.setdefault("zones", []).append({"part": part, "mat": mat, "faces": n,
                                                    "of": len(obj.data.polygons),
                                                    **({"copies": len(twins)} if twins else {})})
        return n

    def mask(self, name, picture=None, keep=None, view="front", parts=None, stroke=None, radius=None, soft=0.5):
        """A MASK YOU PLACE (rbx_mask): where a layer goes because the DESIGN says so, not because the mesh does -
        the scorch round a muzzle, a painted stripe, moss up one side, a second material over half a blade.
            a.mask("stripe", keep=lambda p: 1.9 < p[1] < 2.3)             # a rule on the point (studs, the model's frame)
            a.mask("scorch", picture="refs/scorch.png", view="side")      # a picture laid over the model's box
            a.material("paint", color=..., layers=[rbx.layer("soot", where="mask:scorch", amount=1, breakup=0),
                                                    rbx.layer("gold", color=(0.9, 0.7, 0.2), metal=1.0,
                                                              where="mask:stripe", amount=1, breakup=0)])
        picture: an image file looked at from `view` ("front", "side", "top") and laid over the box of the model
        (or of `parts`): where it is LIGHT - or, with an alpha channel, solid - the mask is on; its greys are a
        soft edge (a blend between the two materials). keep: a rule on the point, True / False or a number 0..1.
        One of the two. A layer names it with where="mask:<name>"; amount=1, breakup=0 lays it exactly where the
        mask is (lower amount / higher breakup let the layer's own noise eat into it). The build says how much of
        each group's surface the mask is on; a layer that names a mask nobody placed stops the build. A picture
        goes straight through the model: the far side takes it too.
        stroke: A BRUSH THAT FOLLOWS THE SURFACE - the points it passes through ((x, y, z) studs, on the model),
        radius: how far it reaches (studs), soft: the share of the radius it fades over. Its reach is measured
        ALONG the surface (over the map's own texels, across seams where two islands meet on the model): a stroke
        down a box's edge paints round the edge onto both faces, never through the box to the far side.
            a.mask("worn", stroke=[(0.5, 0.2, -0.5), (0.5, 0.8, -0.5)], radius=0.15, soft=0.6)"""
        said_ = sum(x is not None for x in (keep, picture, stroke))
        if said_ != 1:
            raise ValueError("mask: say ONE of keep=<rule on a point>, picture=<an image file> or stroke=<points>")
        if stroke is not None:
            pts_ = [tuple(float(c) for c in p_) for p_ in stroke]
            if not pts_ or any(len(p_) != 3 for p_ in pts_):
                raise ValueError("mask: stroke= is the points the brush passes through: [(x, y, z), ...] studs")
            if radius is None or not float(radius) > 0:
                raise ValueError("mask: a stroke needs radius= (studs it reaches along the surface), over 0")
            if not 0.0 <= float(soft) <= 1.0:
                raise ValueError(f"mask: soft={soft!r} - the share of the radius it fades over, 0 to 1")
        if keep is not None and not callable(keep):
            raise ValueError("mask: keep= is a rule on a point: lambda p: p[1] > 0.5")
        if view not in rbx_mask.VIEWS:
            raise ValueError(f'mask: view="{view}" - one of {", ".join(rbx_mask.VIEWS)}')
        if not str(name) or ":" in str(name):
            raise ValueError(f"mask: its name ({name!r}) is a plain word (a layer names it where=\"mask:<name>\")")
        if str(name) in self._mask_specs:
            raise ValueError(f'mask: "{name}" is already a mask of this model')
        pic = None
        if picture is not None:
            path = picture if os.path.isabs(str(picture)) else os.path.join(REPO, str(picture))
            if not os.path.isfile(path):
                raise ValueError(f"mask: no picture at {picture}")
            pic = self._mask_picture(path)
        names = None
        if parts is not None:
            names = [self._part_points(p_, "mask")[0].name for p_ in ([parts] if isinstance(parts, str) else parts)]
        self._mask_specs[str(name)] = {"picture": pic, "keep": keep, "view": view, "parts": names,
                                       "stroke": None if stroke is None else
                                       {"points": pts_, "radius": float(radius), "soft": float(soft)}}

    def shade(self, part, how):
        """A PART'S SHADING, SAID (the kit's rule is by angle: an edge sharper than 35 degrees is hard):
            a.shade("Gem", "flat")       # every face its own plane: facets, low-poly, a cut stone
            a.shade("Shell", "smooth")   # no hard edge inside the part, whatever its angles
            a.shade("Body", 60)          # hard only where its faces turn more than 60 degrees
        Held: the mesh as exported is read and `shading` FAILS when a part asked flat is shaded round, or one
        asked smooth is shaded flat. Not on the high-and-low route (its shading is the baked normal map's)."""
        if not (how in ("flat", "smooth") or (isinstance(how, (int, float)) and not isinstance(how, bool)
                                               and 0 < how < 180)):
            raise ValueError(f'shade("{part}"): how={how!r} - "flat", "smooth", or degrees between 0 and 180')
        if self.low_budget:
            raise ValueError(f'shade("{part}"): the high-and-low route shades by its baked normal map (hard edges '
                             "only where its UVs split) - shape the HIGH instead")
        self._shade_specs[self._part_points(part, "shade")[0].name] = how

    def _shade_apply(self, obj):
        """a.shade: each named part's edges hard or soft as its script said (before the weighted normals)"""
        import numpy as np  # noqa: PLC0415

        names, me = list(obj.get("kit_parts") or []), obj.data
        attr = me.attributes.get("kit_part")
        mine = {p_: h_ for p_, h_ in self._shade_specs.items() if any(self._part_of(n_) == p_ for n_ in names)}
        if not mine or attr is None or len(attr.data) != len(me.polygons):
            return
        bm = bmesh.new()
        bm.from_mesh(me)
        layer = bm.faces.layers.int.get("kit_part")
        for part, how in mine.items():
            own = {i for i, n_ in enumerate(names) if self._part_of(n_) == part}
            for e in bm.edges:
                fs = [f for f in e.link_faces if f[layer] in own]
                if not fs:
                    continue
                if len(fs) < len(e.link_faces) or len(fs) != 2:
                    continue   # (the part's own border, an open edge: left to the rule)
                if how == "flat":
                    e.smooth = False
                elif how == "smooth":
                    e.smooth = True
                else:
                    e.smooth = math.degrees(e.calc_face_angle(0.0)) <= float(how)
            for f in bm.faces:
                if f[layer] in own:
                    f.smooth = True   # (flat is its hard edges: the exporter writes split normals either way)
        bm.to_mesh(me)
        bm.free()
        me.update()

    def tile(self, material, studs=8.0):
        """THIS ASSET IS A TILE (rbx_tile): a square of ONE finish whose left edge meets its right and whose top
        meets its bottom - laid side by side it covers a wall, a floor or a terrain with no line between copies.
        In Roblox it is a MaterialVariant: its four maps and StudsPerTile.
            a = rbx.Asset("tile_cobble", tex=1024, size=(8, 0.1, 8))
            a.material("cobble", ...)
            a.tile("cobble", studs=8)
            a.build()
        studs: how much surface one tile covers each way (its sharpness: tex / studs texels a stud). The build
        bakes the finish on a flat square, makes every map repeat BOTH ways and FAILS `tile_seam` when the colour
        still steps where two copies meet; the manifest's `tile` names the maps and the studs (what a
        MaterialVariant takes). A finish with structure across it (bricks, planks) shows a ghost where it was
        cross-faded: `trim_fade` warns - look at <...>_color_trim.png."""
        if self.parts:
            raise ValueError("tile: a tile is an asset of its own - no other parts in it")
        w = float(studs)
        if not w > 0:
            raise ValueError(f"tile: studs={studs!r} - how much surface one tile covers, over 0")
        # (one square that fills the whole map, edge to edge: no gutter - its edges are where the copies meet)
        self.mesh("Band_tile", [(-w / 2, 0, 0), (-w / 2, 0, w), (w / 2, 0, w), (w / 2, 0, 0)], [(0, 1, 2, 3)],
                  material, uvs=[[(0, 0), (0, 1), (1, 1), (1, 0)]])
        self._trim_spec = {"studs": w, "bands": {"tile": {"v0": 0.0, "v1": 1.0, "height": w}},
                           "at": {"tile": (0.0, w)}, "tile": True}
        self.limits["require_manifold"] = False   # (a tile is a square of surface, not a solid)
        self.design["size"] = (w, 0, w)

    def stylise(self, bands=3, light=(0.35, 1.0, 0.45), shade=0.45, rough=0.9, parts=None):
        """A STYLISED LOOK, PAINTED IN (rbx_tile.ramp): Roblox has one lighting model - no toon or cel shader - so
        a stylised model carries its light in its COLOUR: a few flat tones by which way a surface faces, drawn
        into the colour map; the surface is then left matt (rough) and not metal, so the engine's own light does
        not model it a second time.
            a.stylise()                                   # three tones, the light from above and a little in front
            a.stylise(bands=2, shade=0.5, parts=["Hat"])  # lit and shadow, these parts alone
        bands: how many flat tones (0 = a smooth painted ramp); light: where the painted light comes FROM (the
        model's frame, y up); shade: the darkest tone (the colour times this); rough: the roughness the painted
        surface is given. A metal material cannot be stylised (it mirrors the real light): the build stops.
        Under the material's own layers, like a.vertex_paint. The normal map is left as baked."""
        if not (isinstance(bands, int) and not isinstance(bands, bool) and (bands == 0 or 2 <= bands <= 8)):
            raise ValueError(f"stylise: bands={bands!r} - 0 (a smooth ramp) or 2 to 8 flat tones")
        if not 0.0 <= float(shade) < 1.0:
            raise ValueError(f"stylise: shade={shade!r} - the darkest tone, 0 up to (not) 1")
        names = None
        if parts is not None:
            names = [self._part_points(p_, "stylise")[0].name
                     for p_ in ([parts] if isinstance(parts, str) else parts)]
        self._style_specs.append({"bands": int(bands), "light": tuple(float(c) for c in light),
                                  "shade": float(shade), "rough": float(rough), "parts": names})

    def _style_map(self, obj, group):
        """the painted light of a group -> (tone (tex, tex, 1) float32 to multiply the colour by, on: a bool map
        of the texels it is on, rough: the roughness to give them), or None when nothing of it is stylised. Asked
        at every texel by the surface's own normal there (its corners' normals, carried across the face)."""
        import numpy as np  # noqa: PLC0415
        import rbx_tile  # noqa: PLC0415

        me = obj.data
        me.calc_loop_triangles()
        nt = len(me.loop_triangles)
        if not nt or not me.uv_layers or group in self._trim_groups:
            return None
        uv = np.empty(len(me.loops) * 2, np.float64)
        me.uv_layers.active.data.foreach_get("uv", uv)
        uv = uv.reshape(-1, 2)
        tri, tp = np.empty(nt * 3, np.int64), np.empty(nt, np.int64)
        me.loop_triangles.foreach_get("loops", tri)
        me.loop_triangles.foreach_get("polygon_index", tp)
        tri = tri.reshape(-1, 3)
        cn = np.empty(len(me.loops) * 3, np.float64)
        me.corner_normals.foreach_get("vector", cn)
        m = np.array(BL_FROM_RBX.inverted() @ obj.matrix_world, np.float64)[:3, :3]
        cn = cn.reshape(-1, 3) @ np.linalg.inv(m)          # (a normal turns by the inverse transpose)
        tone = np.ones((self.tex, self.tex), np.float32)
        on = np.zeros((self.tex, self.tex), bool)
        rough = np.zeros((self.tex, self.tex), np.float32)
        said = []
        for spec in self._style_specs:
            sel = self._paint_own(obj, spec)[tp]
            if not sel.any():
                continue
            for mat_ in {me.materials[me.polygons[int(i)].material_index] for i in np.unique(tp[sel])}:
                kit_ = next((n_ for n_, v_ in self.mats.items() if v_["mat"] is mat_), None)
                if kit_ and float(self.mats[kit_].get("metal", 0.0) or 0.0) > 0.2:
                    raise ValueError(f'stylise: the material "{kit_}" is metal (it mirrors the real light): a '
                                     "painted light is for a matt surface - leave that part out (parts=)")
            rows, cols, nrm = rbx_cutout.texels(uv[tri[sel]], cn[tri[sel]], self.tex)
            if not len(rows):
                continue
            vals = rbx_tile.ramp(nrm, spec["light"], spec["bands"], spec["shade"])
            others = rbx_cutout.texels(uv[tri[~sel]], cn[tri[~sel]], self.tex)[:2] if (~sel).any() else None
            layer = 1.0 - rbx_mask.to_map(self.tex, rows, cols, 1.0 - vals, others=others)[..., 0]
            tone *= layer.astype(np.float32)
            on[rows, cols] = True
            rough[rows, cols] = spec["rough"]
            said.append({"on": spec["parts"] or ["all"], "bands": spec["bands"],
                         "tones": rbx_tile.tones(vals), "darkest": round(float(vals.min()), 3),
                         "shade": spec["shade"]})
        if not said:
            return None
        self._style_facts[group] = said
        return tone[..., None], on[..., None], rough[..., None]

    def _style_check(self, obj, g, textures):
        """A STYLISED LOOK, HELD: the painted light is read off the colour map AS WRITTEN - where the ramp the
        script asks is brightest against where it is darkest (rbx_tile.lit_over_shade). The summary's words come
        from what was asked; this is what is on the map. -> checks (and the ratio into the group's facts)"""
        import numpy as np  # noqa: PLC0415
        import rbx_tile  # noqa: PLC0415

        color = (textures or {}).get("color") if isinstance(textures, dict) else None
        got = self._style_map(obj, g) if color else None
        if got is None:
            return []
        tone, on, _rough = got
        path = color if os.path.isabs(color) else os.path.join(REPO, color)
        img = bpy.data.images.load(path, check_existing=False)
        try:
            w, h = img.size
            px = np.empty(w * h * 4, np.float32)
            img.pixels.foreach_get(px)
        finally:
            bpy.data.images.remove(img)
        if (h, w) != tone.shape[:2]:
            return []
        luma = px.reshape(h, w, 4)[..., :3].mean(axis=2)
        sel = on[..., 0]
        shade = min(s_["shade"] for s_ in self._style_facts[g])
        ratio = rbx_tile.lit_over_shade(luma[sel], tone[..., 0][sel], shade)
        for s_ in self._style_facts[g]:
            s_["lit_over_shade"] = None if ratio is None else round(ratio, 2)
        fault = rbx_tile.style_problem(g, ratio, shade)
        return [rbx_validate._check(
            "stylised", fault is None, "no two tones to read" if ratio is None else f"lit {ratio:.2f}x its shade",
            "the painted light in the colour map", fault or "")]

    def vertex_paint(self, color, parts=None):
        """VERTEX PAINT (rbx_paint): a colour given to the surface by where a point is - darker toward the
        ground, one side warmer, a part a shade off its neighbour.
            a.vertex_paint(lambda p: 0.55 + 0.15 * p[1])            # a grey: 1 = as it is, lower = darker
            a.vertex_paint((1.0, 0.92, 0.85), parts=["Grip"])       # a colour, these parts alone
        color: (r, g, b), one grey number, or a rule on the point (x, y, z in the model's frame, studs, y up)
        giving either. It is MULTIPLIED INTO THE COLOUR MAP at every texel (what a SurfaceAppearance shows) and
        written into the mesh's vertex colours in the file (what a part with a plain material or a TextureID
        shows - Roblox does not show vertex colours under a SurfaceAppearance). Several paints multiply. The
        exported file is read back: a paint that did not reach it fails `export_read_back`."""
        names = None
        if parts is not None:
            names = [self._part_points(p_, "vertex_paint")[0].name
                     for p_ in ([parts] if isinstance(parts, str) else parts)]
        if not callable(color):
            rbx_paint.tint([(0, 0, 0)], color)   # (a wrong shape is said now)
        self._paint_specs.append({"color": color, "parts": names})

    def _paint_own(self, obj, spec):
        """the polygons of a joined group a paint is on -> a bool per polygon (all, with no parts named)"""
        import numpy as np  # noqa: PLC0415

        me = obj.data
        if not spec["parts"]:
            return np.ones(len(me.polygons), bool)
        names, attr = list(obj.get("kit_parts") or []), me.attributes.get("kit_part")
        if attr is None or len(attr.data) != len(me.polygons):   # (which face is which part is not known)
            return np.zeros(len(me.polygons), bool)
        ids = np.zeros(len(me.polygons), np.int32)
        attr.data.foreach_get("value", ids)
        return np.isin(ids, [i for i, n_ in enumerate(names) if self._part_of(n_) in spec["parts"]])

    def _paint_map(self, obj, group):
        """the paints of a group as a map to multiply its colour by -> (tex, tex, 3) float32, or None when no
        paint is on it. Asked at every texel's point of the surface (the model's frame, studs); carried into the
        islands' margins as a mask is."""
        import numpy as np  # noqa: PLC0415

        me = obj.data
        me.calc_loop_triangles()
        nt = len(me.loop_triangles)
        if not nt or not me.uv_layers:
            return None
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
        co = co.reshape(-1, 3) @ m[:3, :3].T + m[:3, 3]
        out, seen, on = np.ones((self.tex, self.tex, 3), np.float32), [], []
        for spec in self._paint_specs:
            sel = self._paint_own(obj, spec)[tp]
            if not sel.any() or group in self._trim_groups:
                continue
            rows, cols, pts = rbx_cutout.texels(uv[tri[sel]], co[tv[sel]], self.tex)
            if not len(rows):
                continue
            vals = rbx_paint.tint(pts, spec["color"])
            others = rbx_cutout.texels(uv[tri[~sel]], co[tv[~sel]], self.tex)[:2] if (~sel).any() else None
            # (to_map carries 0 past what was asked: the paint's distance from "as it is" is what is carried)
            layer = np.concatenate([1.0 - rbx_mask.to_map(self.tex, rows, cols, 1.0 - vals[:, c_], others=others)
                                    for c_ in range(3)], axis=2)
            out = rbx_paint.over(out, layer).astype(np.float32)
            seen.append(vals)
            on += spec["parts"] or ["all"]
        if not seen:
            return None
        self._paint_facts[group] = dict(rbx_paint.said(np.concatenate(seen)), on=sorted(set(on)))
        return out

    def _rule_text(self, rule):
        """a rule as written, for a bake key: its source (else its compiled code and constants) and the values it
        closes over (an object's address taken out: another one every run)"""
        import inspect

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
        return said + re.sub(r" at 0x[0-9a-fA-F]+", "", repr(cells))

    def _paint_corners(self, obj, group):
        """the paint the script asks at every corner of a joined group, by the rules themselves -> (rgb (loops, 3),
        painted: a bool per loop), or None when no paint is on the group. A trim-sheet group takes its band's
        maps: a paint cannot be laid in them - a paint that names its parts stops the build, one on everything
        leaves it out (map and vertex colours both)."""
        import numpy as np  # noqa: PLC0415

        me = obj.data
        own = [(s_, self._paint_own(obj, s_)) for s_ in self._paint_specs]
        if group in self._trim_groups:
            named = [s_ for s_, sel in own if s_["parts"] and sel.any()]
            if named:
                raise ValueError(f'vertex_paint: "{named[0]["parts"][0]}" is on a trim sheet (its maps are its '
                                 "band's, shared with every part on the sheet): a paint cannot be laid in them")
            return None
        if not any(sel.any() for _s, sel in own):
            return None
        co = np.empty(len(me.vertices) * 3, np.float64)
        me.vertices.foreach_get("co", co)
        m = np.array(BL_FROM_RBX.inverted() @ obj.matrix_world, np.float64)
        co = co.reshape(-1, 3) @ m[:3, :3].T + m[:3, 3]
        lv = np.empty(len(me.loops), np.int64)
        me.loops.foreach_get("vertex_index", lv)
        total = np.empty(len(me.polygons), np.int64)
        me.polygons.foreach_get("loop_total", total)
        poly_of = np.repeat(np.arange(len(me.polygons)), total)   # (loops run polygon by polygon)
        rgb = np.ones((len(me.loops), 3), np.float64)
        painted = np.zeros(len(me.loops), bool)
        for spec, sel in own:
            mine = sel[poly_of]
            if mine.any():
                rgb[mine] = rbx_paint.over(rgb[mine], rbx_paint.tint(co[lv[mine]], spec["color"]))
                painted |= mine
        return rgb, painted

    def _paint_attr(self, obj, group):
        """the paints written into a joined group's vertex colours (the attribute "Col", a colour a corner: white
        where no paint is). A group that baked nothing of its own this build (a game version: its maps are the
        master's) still says its paint."""
        import numpy as np  # noqa: PLC0415

        me = obj.data
        old = me.color_attributes.get("Col")
        if old is not None:   # (a mesh from the bake's cache may carry an older paint)
            me.color_attributes.remove(old)
        got = self._paint_corners(obj, group)
        if got is None:
            return
        rgb, painted = got
        attr = me.color_attributes.new("Col", "BYTE_COLOR", "CORNER")
        attr.data.foreach_set("color", np.concatenate([rgb, np.ones((len(rgb), 1))], axis=1).ravel())
        me.color_attributes.active_color = attr
        me.color_attributes.render_color_index = list(me.color_attributes).index(attr)
        me.update()
        if group not in self._paint_facts:
            on = sorted({p_ for s_ in self._paint_specs for p_ in (s_["parts"] or ["all"])})
            self._paint_facts[group] = dict(rbx_paint.said(rgb[painted]), on=on, map="the master's")
            if self.optimize_of:   # (card t5tr: a paint changed after the master was built - in the file, not the map)
                stale_ = self._paint_vs_master(group, self._paint_facts[group])
                if stale_:
                    self._paint_facts[group]["stale"] = stale_

    def _paint_vs_master(self, group, here):
        """a GAME VERSION's paint against the paint its master's maps were baked with (the master's bake record,
        build/cache: <master>[_<group>].json) -> a sentence when they differ, else None. The engine draws no vertex
        colour under a SurfaceAppearance (seen in Studio 2026-11-17): the map's paint is the one that shows"""
        names = ([self.optimize_of] if group == "main" else []) + [f"{self.optimize_of}_{group}"]
        rec = None
        for n_ in names:
            path_ = os.path.join(BAKE_CACHE, f"{n_}.json")
            if os.path.isfile(path_):
                try:
                    with open(path_, encoding="utf-8") as fh_:
                        rec = json.load(fh_)
                except (OSError, ValueError):
                    rec = None
                break
        if rec is None:
            return None   # (no record of the master's bake: nothing to hold it against - said by the bake's own facts)
        then = rec.get("paint")
        if not then:
            return (f"{group}: the script paints it (mean {here['mean']}) but its master {self.optimize_of}'s maps were "
                    "baked with no paint - the game shows the master's map: rebuild the master")
        far = max(abs(float(a_) - float(b_)) for a_, b_ in zip(here["mean"], then.get("mean") or [1, 1, 1]))
        if far > PAINT_STALE:
            return (f"{group}: the paint is now mean {here['mean']}, its master {self.optimize_of}'s maps were baked "
                    f"with {then.get('mean')} - the game shows the map's: rebuild the master (lune run kit asset "
                    f"{self.optimize_of}), then kit optimize")
        return None

    def _paint_read(self, obj, group, read):
        """the vertex colours in the exported file against what the RULES ask, corner by corner (never against
        the mesh's own attribute: a paint that was not written at all would agree with itself) -> None, or what
        differs. Each corner of the group is looked up in the file by its place; the file's corners there must
        hold its colour."""
        import numpy as np  # noqa: PLC0415
        from mathutils.kdtree import KDTree  # noqa: PLC0415

        got = self._paint_corners(obj, group)
        if got is None:
            return None
        rgb, _painted = got
        rme = read.data
        attr = rme.color_attributes.get("Col") or (rme.color_attributes[0] if len(rme.color_attributes) else None)
        if attr is None or not len(attr.data):
            return rbx_paint.read_problem([1, 1, 1], None)
        px = np.empty(len(attr.data) * 4, np.float64)
        attr.data.foreach_get("color", px)
        px = px.reshape(-1, 4)[:, :3]

        def corners(o, me, turn=None):
            co = np.empty(len(me.vertices) * 3, np.float64)
            me.vertices.foreach_get("co", co)
            m = np.array((turn @ o.matrix_world) if turn is not None else o.matrix_world, np.float64)
            co = co.reshape(-1, 3) @ m[:3, :3].T + m[:3, 3]
            lv = np.empty(len(me.loops), np.int64)
            me.loops.foreach_get("vertex_index", lv)
            return co[lv]

        if attr.domain == "POINT":
            there, theirs = corners(read, rme)[:0], None
            co = np.empty(len(rme.vertices) * 3, np.float64)
            rme.vertices.foreach_get("co", co)
            m = np.array(read.matrix_world, np.float64)
            there = co.reshape(-1, 3) @ m[:3, :3].T + m[:3, 3]
            theirs = px
        else:
            there, theirs = corners(read, rme), px
        if len(there) != len(theirs):
            return "the file's vertex colours do not fit its mesh"
        tree = KDTree(len(there))
        for i_, p_ in enumerate(there.tolist()):
            tree.insert(p_, i_)
        tree.balance()
        mine = corners(obj, obj.data, UPLOAD_TURN)
        pick = np.arange(len(mine)) if len(mine) <= 6000 else np.random.default_rng(7).choice(len(mine), 6000, False)
        reach = 1e-4 * max(float(np.ptp(mine, axis=0).max()), 1e-6) + 1e-6
        off = []
        for i in pick:
            near = tree.find_range(mine[i].tolist(), reach)
            if not near:
                near = [tree.find(mine[i].tolist())]
            off.append(min(float(np.abs(theirs[j] - rgb[i]).max()) for _p, j, _d in near))
        return rbx_paint.corner_problem(off)

    def mesh_maps(self):
        """WRITE THE MESH'S OWN MAPS beside its textures (the maps a texture artist bakes first and paints from):
        curvature (grey 0.5 = flat, lighter = an outer edge, darker = an inner one), occlusion (white = open) and
        the material id (one grey level a material). The kit's layers already read them inside the bake; this
        keeps them as files (<group>_curvature.png, _occlusion.png, _material_id.png) and names them in the
        manifest (mesh_maps) - for painting a mask over in another tool (then a.mask(picture=...)), or to look at.
        They are not shipped: the game takes the four maps of its SurfaceAppearance only."""
        self._maps_out = True

    def _mask_picture(self, path):
        """a mask's picture -> (H, W) 0..1, row 0 its TOP: its alpha when it has one, else how LIGHT it is"""
        import numpy as np  # noqa: PLC0415

        img = bpy.data.images.load(path, check_existing=False)
        try:
            # (its values as STORED: a 16-bit picture loaded as float was turned linear, its greys darker - card yp3e)
            img.colorspace_settings.name = "Non-Color"
            w, h = img.size
            px = np.empty(w * h * 4, np.float32)
            img.pixels.foreach_get(px)
        finally:
            bpy.data.images.remove(img)
        px = px.reshape(h, w, 4)[::-1]                                     # (Blender's rows run bottom-up)
        return rbx_mask.picture_values(px).astype(np.float64)

    def _mask_box(self):
        """the box a mask's picture is laid over: the WHOLE model's (every group that renders), the model's frame,
        studs -> (lo, hi). Read once a build."""
        import numpy as np  # noqa: PLC0415

        if self._mask_box_of is None:
            back = BL_FROM_RBX.inverted()
            pts = [back @ (o.matrix_world @ Vector(c)) for o in self.collection.objects
                   if o.type == "MESH" and not o.hide_render and len(o.data.polygons) for c in o.bound_box]
            arr = np.array([tuple(p) for p in pts], np.float64).reshape(-1, 3)
            self._mask_box_of = (arr.min(axis=0), arr.max(axis=0))
        return self._mask_box_of

    def _masks_named(self):
        """every layer's placed mask must exist - said before anything is joined or baked; and the box of a
        mask's named parts is read while the parts still stand apart"""
        import numpy as np  # noqa: PLC0415

        for mname, spec in self._mask_specs.items():
            if spec["parts"]:
                laid = sorted(p_ for p_ in spec["parts"] if p_ in self._trims)
                if laid:   # (a group laid into a trim sheet bakes nothing: the mask would never be laid - card yp3e)
                    raise ValueError(f'mask "{mname}": {", ".join(laid)} is laid into a trim sheet (a.trim) - it takes '
                                     "the sheet's finish and bakes nothing of its own, so no mask is ever laid on it: "
                                     "mask the sheet's band, or leave the part out of the trim")
                box = np.concatenate([self._part_points(p_, "mask")[1] for p_ in spec["parts"]])
                spec["box"] = (box.min(axis=0), box.max(axis=0))
        for mat, info in sorted(self.mats.items()):
            for lay in info.get("layers") or ():
                where = str(lay.get("where"))
                if where.startswith(rbx_layers.PLACED) and where[len(rbx_layers.PLACED):] not in self._mask_specs:
                    name = where[len(rbx_layers.PLACED):]
                    raise ValueError(f"material \"{mat}\": a layer names where=\"mask:{name}\" and no "
                                     f"a.mask(\"{name}\", ...) placed it (the model's masks: "
                                     f"{', '.join(sorted(self._mask_specs)) or 'none'})")

    def _placed_maps(self, obj, group, wanted):
        """the placed masks a group's layers name, each on the group's own map -> {name: (tex, tex, 1) 0..1}.
        The point of the surface under every texel is asked (the model's frame, studs)."""
        import numpy as np  # noqa: PLC0415

        missing = sorted(set(wanted) - set(self._mask_specs))
        if missing:
            raise ValueError(f"a layer names where=\"mask:{missing[0]}\" and no a.mask(\"{missing[0]}\", ...) placed it "
                             f"(the model's masks: {', '.join(sorted(self._mask_specs)) or 'none'})")
        me = obj.data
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
        m = np.array(BL_FROM_RBX.inverted() @ obj.matrix_world, np.float64)
        co = co.reshape(-1, 3) @ m[:3, :3].T + m[:3, 3]                    # the model's frame, studs
        names, attr = list(obj.get("kit_parts") or []), me.attributes.get("kit_part")
        ids = np.zeros(len(me.polygons), np.int32)
        if attr is not None:
            attr.data.foreach_get("value", ids)
        rows, cols, pts = rbx_cutout.texels(uv[tri], co[tv], self.tex)
        at_ = self._texel_places(obj)   # (each texel's place: its surface, so a share is of the SURFACE)
        area_map = rbx_wear.texel_area(*at_) if at_ is not None else None
        out, said = {}, {}
        stroke_grid_ = None   # (the texels' places, no margin: a stroke's distance is taken over them)
        for name in sorted(set(wanted)):
            spec = self._mask_specs[name]
            lo_, hi_ = self._mask_box()   # (the MODEL's box: a picture lies the same over every group)
            others_ = None
            if spec["parts"]:   # (a picture laid over the box of the parts named, and on their faces alone)
                own = [i for i, n_ in enumerate(names) if self._part_of(n_) in spec["parts"]]
                sel = np.isin(ids[tp], own)
                if not sel.any():
                    out[name] = np.zeros((self.tex, self.tex, 1), np.float32)
                    said[name] = {"on": 0.0, "mean": 0.0}
                    continue
                r_, c_, p_ = rbx_cutout.texels(uv[tri[sel]], co[tv[sel]], self.tex)
                lo_, hi_ = spec["box"]   # (the named parts' own box, read before the join: _masks_named)
                others_ = rbx_cutout.texels(uv[tri[~sel]], co[tv[~sel]], self.tex)[:2] if (~sel).any() else None
            else:
                r_, c_, p_ = rows, cols, pts
            if spec.get("stroke"):   # (a brush along the surface: its distance over the map's own texels)
                st_ = spec["stroke"]
                if stroke_grid_ is None:
                    mm_ = float(self.mm_per_stud or 280.0)
                    stroke_grid_ = rbx_wear.uv_positions(uv[tri], co[tv] * mm_, self.tex, pad=0)
                mm_ = float(self.mm_per_stud or 280.0)
                try:
                    d_ = rbx_mask.stroke_distance(stroke_grid_[0], stroke_grid_[1],
                                                  np.asarray(st_["points"]) * mm_, st_["radius"] * mm_)
                except ValueError as e_:
                    raise ValueError(f'mask "{name}": {e_}') from None
                vals = rbx_mask.stroke_values(d_, st_["radius"] * mm_, st_["soft"])[r_, c_]
            elif spec["keep"] is not None:
                vals = rbx_mask.by_rule(p_, spec["keep"])
            else:
                vals = rbx_mask.sample(p_, spec["picture"], rbx_mask.view_frame(lo_, hi_, spec["view"]))
            out[name] = rbx_mask.to_map(self.tex, r_, c_, vals, others=others_)
            said[name] = rbx_mask.said(vals, None if area_map is None else area_map[r_, c_])
            if spec["parts"]:   # (its share is of the parts it was asked on: said with their names)
                said[name]["of"] = ", ".join(spec["parts"])
        self._mask_facts[group] = said
        return out

    def _mesh_maps_of(self, obj, group):
        """the mesh's own maps of a group, as files: what this build wrote - or, on a bake taken from the cache,
        what an earlier one left"""
        if group in self._maps_files:
            return self._maps_files[group]
        out = {}
        for kind in ("curvature", "occlusion", "material_id"):
            path = os.path.join(TEXTURES, f"{obj.name}_{kind}.png")
            if os.path.isfile(path):
                out[kind] = _rel(path)
        return out

    def _maps_write(self, obj, group, convex, concave, occ, cov):
        """a.mesh_maps(): the bake's own curvature, occlusion and material id as files -> {kind: path}"""
        import numpy as np  # noqa: PLC0415

        n = self.tex
        curv = np.clip(0.5 + 0.5 * (convex[..., 0] - concave[..., 0]), 0, 1)
        ident = np.zeros((n, n), np.float32)
        if cov:
            idx = sorted(cov)
            stack_ = np.stack([np.asarray(cov[i]).reshape(n, n) for i in idx], axis=0)
            top = stack_.argmax(axis=0)
            ident = np.where(stack_.max(axis=0) > 0.01, (top + 1) / float(len(idx)), 0.0).astype(np.float32)
        out = {}
        os.makedirs(TEXTURES, exist_ok=True)
        for kind, grey in (("curvature", curv), ("occlusion", np.clip(occ[..., 0], 0, 1)), ("material_id", ident)):
            px = np.ones((n, n, 4), np.float32)
            px[..., :3] = grey[..., None]
            img = bpy.data.images.new(f"{obj.name}_{kind}", n, n, alpha=False)
            try:
                img.pixels.foreach_set(px.ravel())
                img.filepath_raw = os.path.join(TEXTURES, f"{obj.name}_{kind}.png")
                img.file_format = "PNG"
                img.save()
            finally:
                bpy.data.images.remove(img)
            out[kind] = _rel(os.path.join(TEXTURES, f"{obj.name}_{kind}.png"))
        self._maps_files[group] = out
        return out

    def trim_sheet(self, bands, studs=8.0):
        """THIS ASSET IS A TRIM SHEET (rbx_trim): one texture many models share - bands one above another, each a
        strip of one finish that repeats along its length.
            a = rbx.Asset("trim_keep", tex=1024, size=(8, 0.1, 4))
            a.material("planks", ...); a.material("iron", ...)
            a.trim_sheet([("planks", "planks", 2.0), ("edge", "iron", 0.5), ("rivets", "iron", 0.5)], studs=8)
            a.build()
        bands: [(band name, material name, height in studs)] top to bottom; studs: how much surface the sheet's
        WIDTH covers (its sharpness: tex / studs texels a stud, for every model that uses it) - the bands, each at
        that same scale, must fit that many studs of height too. The build lays each
        band as a flat strip on its own stretch of the map, bakes it like any asset, makes the maps repeat along
        their length (`trim_tile` fails a map whose two ends still do not meet) and writes the bands to the
        manifest. Other assets take a band with a.trim(part, sheet=<this asset's name>, band=...)."""
        if self.parts:
            raise ValueError("trim_sheet: a trim sheet is an asset of its own - no other parts in it")
        rows = [{"name": str(n_), "height": float(h_)} for n_, _m, h_ in bands]
        lay = rbx_trim.layout(rows, self.tex, float(studs))
        at, z = {}, 0.0
        w = float(studs)
        for name, mat, h in bands:
            h = float(h)
            b = lay[str(name)]
            self.mesh(f"Band_{name}", [(-w / 2, 0, z), (-w / 2, 0, z + h), (w / 2, 0, z + h), (w / 2, 0, z)],
                      [(0, 1, 2, 3)], mat, uvs=[[(0, b["v0"]), (0, b["v1"]), (1, b["v1"]), (1, b["v0"])]])
            at[str(name)] = (z, h)
            z += h + 0.5
        self._trim_spec = {"studs": w, "bands": lay, "at": at}
        self.limits["require_manifold"] = False   # (a sheet is strips of surface, not a solid)
        self.design["size"] = (w, 0, round(z - 0.5, 4))   # (its strips, half a stud apart: the build's own layout)

    def trim(self, part, sheet, band, along=None, start=0.0):
        """LAY A PART INTO A BAND OF A TRIM SHEET (rbx_trim): the part bakes nothing of its own - its faces take
        the sheet's finish, running along the band as far as they are long (past the sheet's edge and round
        again), every model of the family at the sheet's one sharpness.
            a.box("Wall", (12, 4, 1), (0, 2, 0), "any", group="walls"); a.trim("Wall", "trim_keep", "planks")
            a.box("Cap", (12, 0.5, 1.2), (0, 4.25, 0), "any", group="walls"); a.trim("Cap", "trim_keep", "edge")
        sheet: a trim sheet's asset name, BUILT first (its manifest names its bands). along: the direction the
        band runs on this part, in the model's frame (default: each face's own longest edge). start: studs along
        the band this part begins at (two parts in a row: the second starts where the first ends).
        Every part of a group is laid into the SAME sheet (the group is one mesh with one texture): give trimmed
        parts a group of their own. A face far taller or shorter than its band warns (`trim_fit`). The group's
        maps in the manifest ARE the sheet's files - one upload, shared by every model that uses the sheet."""
        obj, _pts = self._part_points(part, "trim")
        try:
            info = self._trim_sheet_of(str(sheet))
        except ValueError:
            if not self.geo:
                raise
            # (a --geo round lays no maps: the sheet need not be built yet - said, card fczy)
            self._trims[obj.name] = {"sheet": str(sheet), "band": str(band), "start": float(start),
                                     "along": tuple(float(v) for v in along) if along is not None else None,
                                     "unbuilt": True}
            return
        if str(band) not in info["bands"]:
            raise ValueError(f'trim: the sheet {sheet} has no band "{band}" (its bands: '
                             f"{', '.join(sorted(info['bands']))})")
        self._trims[obj.name] = {"sheet": str(sheet), "band": str(band), "start": float(start),
                                 "along": tuple(float(v) for v in along) if along is not None else None}

    def _trim_sheet_of(self, sheet):
        """a built trim sheet's bands and maps, from its manifest"""
        if sheet in self._trim_sheets:
            return self._trim_sheets[sheet]
        path = os.path.join(BUILD, "models", f"{sheet}.manifest.json")
        if not os.path.isfile(path):
            raise ValueError(f"trim: no built trim sheet {sheet} ({_rel(path)}) - build the sheet's own script first "
                             "(an asset that calls a.trim_sheet)")
        with open(path, encoding="utf-8") as fh:
            m = json.load(fh)
        ts = m.get("trim_sheet")
        if not ts:
            raise ValueError(f"trim: {sheet} is not a trim sheet (its build script does not call a.trim_sheet)")
        group = next(iter(m["groups"].values()))
        info = {"studs": ts["studs"], "px": ts["px"], "bands": ts["bands"], "textures": dict(group["textures"]),
                "build": m.get("build_id")}
        self._trim_sheets[sheet] = info
        return info

    def _sheet_uvs(self, obj):
        """a trim sheet's own strips, each laid on its band's stretch of the map (after the kit's unwrap, which
        would pack them anywhere)"""
        me = obj.data
        names, attr = list(obj.get("kit_parts") or []), me.attributes.get("kit_part")
        other = sorted(n for n in names if n.split("~")[0].replace("Band_", "", 1) not in self._trim_spec["bands"])
        if other:
            raise ValueError(f"trim_sheet: a trim sheet holds its bands and nothing else ({', '.join(other[:4])} "
                             "is not one): build other parts in an asset of their own")
        uv = me.uv_layers.active or me.uv_layers.new(name="UVMap")
        back = BL_FROM_RBX.inverted() @ obj.matrix_world
        w = self._trim_spec["studs"]
        for poly in me.polygons:
            part = names[attr.data[poly.index].value] if attr is not None and names else obj.name
            band = part.split("~")[0].replace("Band_", "", 1)
            b, (z0, h) = self._trim_spec["bands"][band], self._trim_spec["at"][band]
            for li in poly.loop_indices:
                p = back @ me.vertices[me.loops[li].vertex_index].co
                uv.data[li].uv = ((p.x + w / 2) / w, b["v0"] + (p.z - z0) / h * (b["v1"] - b["v0"]))

    def _trim_lay(self, obj, g):
        """a group whose parts are laid into a trim sheet: every face's UVs set into its part's band, the sheet's
        own maps shown on it. -> None (the group is baked as usual) | (textures, the checks)"""
        import numpy as np  # noqa: PLC0415

        me = obj.data
        names, attr = list(obj.get("kit_parts") or [obj.name]), me.attributes.get("kit_part")
        base = [n.split("~")[0] for n in names]
        trimmed = [n for n in base if n in self._trims]
        if not trimmed:
            return None
        plain = sorted({n for n in base if n not in self._trims})
        if plain:
            raise ValueError(f"trim: the group {g} holds parts laid into a trim sheet and parts that are not "
                             f"({', '.join(plain[:4])}): a group is one mesh with one texture - give the trimmed "
                             "parts a group of their own, or trim them all")
        sheets = sorted({self._trims[n]["sheet"] for n in trimmed})
        if len(sheets) > 1:
            raise ValueError(f"trim: the group {g} is laid into two sheets ({', '.join(sheets)}): one group, one "
                             "sheet - a group of their own for each")
        info = self._trim_sheet_of(sheets[0])
        uv = me.uv_layers.active or me.uv_layers.new(name="UVMap")
        back = np.array(BL_FROM_RBX.inverted() @ obj.matrix_world, np.float64)
        co = np.empty(len(me.vertices) * 3, np.float64)
        me.vertices.foreach_get("co", co)
        co = co.reshape(-1, 3) @ back[:3, :3].T + back[:3, 3]             # the model's frame, studs
        # each part (and each copy of it) is laid AS A WHOLE: every face of one flat side from the same origin,
        # the same way up (rbx_trim.lay)
        ids = np.zeros(len(me.polygons), np.int32)
        if attr is not None:
            attr.data.foreach_get("value", ids)
        strip_on = strip_s = strip_t = None   # (the swept parts' strips, when the group holds one: a.sweep)
        if all(n_ in me.attributes for n_ in (STRIP_ON, STRIP_S, STRIP_T)):
            strip_on = np.zeros(len(me.polygons), np.int32)
            me.attributes[STRIP_ON].data.foreach_get("value", strip_on)
            strip_s = np.zeros(len(me.loops), np.float32)
            strip_t = np.zeros(len(me.loops), np.float32)
            me.attributes[STRIP_S].data.foreach_get("value", strip_s)
            me.attributes[STRIP_T].data.foreach_get("value", strip_t)
        said = []
        for i in sorted(set(ids.tolist())):
            part = base[i]
            t = self._trims[part]
            band = info["bands"][t["band"]]
            polys = [poly for poly in me.polygons if ids[poly.index] == i]
            # a swept part's side faces run by their STRIP (a.sweep): U by the studs along its own length, V round its
            # section - continuous round a curve and through a mitre; its end caps (and every other part) flat
            strip_ = [poly for poly in polys if strip_on is not None and strip_on[poly.index]] if part in self._strips else []
            flat_ = [poly for poly in polys if not (strip_on is not None and strip_on[poly.index])] if strip_ else polys
            for poly in strip_:
                for li in poly.loop_indices:
                    uv.data[li].uv = ((t["start"] + float(strip_s[li])) / float(info["studs"]),
                                      band["v0"] + float(strip_t[li]) * (band["v1"] - band["v0"]))
            if strip_ and "~" not in names[i]:   # (its section's way round against the band's height)
                k_ = self._strips[part]["perimeter"] / float(band["height"]) if band["height"] > 0 else 0.0
                off_ = max(k_, 1.0 / k_) if k_ > 0 else 0.0
                if off_ > rbx_trim.STRETCH_MAX:
                    said.append(f"{part}: its section is {self._strips[part]['perimeter']:g} studs round, its band "
                                f"\"{t['band']}\" {band['height']:g} tall: the finish is "
                                f"{'pulled tall' if k_ > 1 else 'squeezed'} {off_:.1f}x round it")
            if not flat_:
                continue
            used = sorted({v for poly in flat_ for v in poly.vertices})
            local = {v: k for k, v in enumerate(used)}
            uvs, sides = rbx_trim.lay(co[used], [[local[v] for v in poly.vertices] for poly in flat_], band,
                                      info["studs"], t["along"], (0.0, 1.0, 0.0), t["start"])
            for poly, face in zip(flat_, uvs):
                for li, at in zip(poly.loop_indices, face):
                    uv.data[li].uv = (float(at[0]), float(at[1]))
            if "~" not in names[i] and not strip_:   # (a copy is its part again: said once)
                fault = rbx_trim.fit_problem(part, sides, t["band"], band)
                if fault:
                    said.append(fault)
        checks = []
        checks.append(rbx_validate._check(
            "trim_fit", not said, said[:4] or "every broad side of every part near its band's own height",
            f"within {rbx_trim.STRETCH_MAX:g}x", "; ".join(said[:3]), "warn"))
        images = {}
        for key, rel in info["textures"].items():
            path = rel if os.path.isabs(rel) else os.path.join(REPO, rel)
            if os.path.isfile(path):
                images[key] = bpy.data.images.load(path, check_existing=True)
        if all(k in images for k in ("color", "rough", "metal", "normal")):
            self._apply_baked(obj, images, 1.0, 0.0)                      # (the preview shows the sheet on it)
        self._trim_groups[g] = {"sheet": sheets[0], "parts": {p_: self._trims[p_]["band"] for p_ in sorted(set(trimmed))},
                                "studs": info["studs"], "px_per_stud": round(info["px"] / info["studs"], 2),
                                # (which build of the sheet these UVs were laid on: a sheet built again with other
                                # bands leaves this model's faces on the old ones)
                                "sheet_build": info.get("build")}
        return dict(info["textures"]), checks

    def cutout(self, part, keep=None, picture=None, level=0.5):
        """CUT THE PART'S OUTLINE BY ITS MAP (rbx_cutout; alpha clipping): shapes far too fine to model - a
        leaf's edge, a grille's bars, torn paper, a chain-link fence - become holes in the colour map's alpha,
        and Roblox cuts them out of the mesh (a hard cut, sorted by depth: the part stays opaque elsewhere).
            a.mesh("Leaf", verts, faces, "leaf"); a.two_sided("Leaf")
            a.cutout("Leaf", picture="refs/leaf_outline.png")          # where the picture is solid, the leaf stays
            a.cutout("Grille", keep=lambda p: (p[0] % 0.2) < 0.06)     # a rule: True where the surface stays
        picture: an image laid flat and upright on the part (its own plane, filling its width and height); solid
        where its alpha is over `level` - a picture with no alpha: where it is DARK. keep: a rule on the point
        (x, y, z) in the model's frame (a copy is asked where the part itself stands). One of the two. The
        geometry is not changed: the faces stay, the map says where they show - so the part still needs its
        back (a.two_sided) when it is a sheet. Its group's map carries the alpha (every other part of the group
        stays solid). Said in the facts: cutouts; a cut that takes nothing, or everything, fails the build."""
        obj, _pts = self._part_points(part, "cutout")
        if (keep is None) == (picture is None):
            raise ValueError("cutout: say ONE of keep=<rule on a point> or picture=<an image file>")
        if keep is not None and not callable(keep):
            raise ValueError("cutout: keep= is a rule on a point: lambda p: p[1] > 0.5")
        path = None
        if picture is not None:
            path = picture if os.path.isabs(str(picture)) else os.path.join(REPO, str(picture))
            if not os.path.isfile(path):
                raise ValueError(f"cutout: no picture at {picture}")
        if not 0.0 < float(level) < 1.0:
            raise ValueError(f"cutout: level={level!r} - between 0 and 1 (how solid the picture must be to stay)")
        if obj.name in self._cutouts:
            raise ValueError(f'cutout: "{part}" already has its cut - one rule or one picture a part (put both '
                             "conditions in one keep= rule)")
        self._cutouts[obj.name] = {"keep": keep, "picture": path, "level": float(level)}

    def fade(self, part, keep=None, picture=None):
        """SEE-THROUGH BY DEGREES (rbx_cutout; graded transparency): where a.cutout cuts all or nothing, a fade
        says how SOLID each point of a part is, 0..1 - a pane clear at its foot and frosted at its top, the soft
        edge of smoke, a ghost.
            a.box("Pane", ..., "glass", group="pane")
            a.fade("Pane", keep=lambda p: p[1] / 3.0)             # a rule: 0 = clear, 1 = solid (the model's frame)
            a.fade("Veil", picture="refs/veil_alpha.png")          # a picture: its alpha, or how dark it is
        The degrees go into the colour map's alpha and the group is marked for Roblox's Transparency mode and
        for BLENDING (`alpha_soft`): the game gives the part a hair of its own transparency, which is what makes
        the engine blend the map's alpha instead of cutting by it. Give faded parts a group of their own (the
        mode is the whole mesh's). A fade that leaves everything solid, or nothing, fails the build (`cutout`);
        one with only one or two degrees is a cut: said (`fade_grades`)."""
        obj, _pts = self._part_points(part, "fade")
        if (keep is None) == (picture is None):
            raise ValueError("fade: say ONE of keep=<rule on a point giving 0..1> or picture=<an image file>")
        if keep is not None and not callable(keep):
            raise ValueError("fade: keep= is a rule on a point: lambda p: p[1] / 3.0")
        path = None
        if picture is not None:
            path = picture if os.path.isabs(str(picture)) else os.path.join(REPO, str(picture))
            if not os.path.isfile(path):
                raise ValueError(f"fade: no picture at {picture}")
        if obj.name in self._cutouts:
            raise ValueError(f'fade: "{part}" already has its cut or its fade - one rule or one picture a part '
                             "(a fade can do both: 0 where it is cut away)")
        self._cutouts[obj.name] = {"keep": keep, "picture": path, "level": 0.5, "soft": True}

    def _cut_alpha(self, path, level):
        """a picture -> (H, W) 0..1, row 0 its top: its alpha - or, when it has none, how DARK it is"""
        import numpy as np  # noqa: PLC0415

        img = bpy.data.images.load(path, check_existing=False)
        try:
            w, h = img.size
            px = np.empty(w * h * 4, np.float32)
            img.pixels.foreach_get(px)
        finally:
            bpy.data.images.remove(img)
        px = px.reshape(h, w, 4)[::-1]                                      # (Blender's rows run bottom-up)
        if float(px[..., 3].min()) < 0.999:
            return px[..., 3].astype(np.float64)
        return 1.0 - px[..., :3].mean(axis=2).astype(np.float64)

    def texture_from(self, path, mix=1.0, groups=None, channels=("color", "rough", "metal"), distance=None):
        """The PICTURE's look on this asset's own geometry. `lune run kit gen texture <asset> --image <picture>` has
        TRELLIS.2 paint the asset's last full build from the picture -> assets/models/<asset>.tex.glb (the same mesh,
        its own UVs, base colour / roughness / metallic maps, in the asset's own frame). This bakes it onto the asset's
        atlas at build time — a closest-surface bake (selected-to-active: each texel takes the painted surface right
        over it) — and mixes it over the kit's own maps by `mix` (0..1) BEFORE the kit's surface pass, so AO, edge wear,
        chips, grime, patterns and the rounded-edge normals still ride on top. groups=("main", ...): only those groups
        (None: every group); channels: the maps it changes; distance: how far the painted surface may lie from the
        asset's (studs; default 0.1% of the group's size — it IS the build's surface; a game version adds its cut's
        deviation). Off unless called; part of the bake cache key. Facts per group: coverage % (of the atlas's texels,
        the share the painted surface was found over — low: the shape changed since it was painted, paint it again) and
        the mean difference it made per map. Shape edits after painting: run kit gen texture again.
            a.texture_from("arming_sword.tex.glb", mix=0.85)"""
        import hashlib

        import rbx_texture

        found = next((p for p in (path, os.path.join(REPO, path), os.path.join(REPO, "assets", "models", path))
                      if os.path.isfile(p)), None)
        if found is None:
            raise FileNotFoundError(f"texture_from: {path} not found — paint one: lune run kit gen texture "
                                    f"{self.optimize_of or self.name} --image <picture>")
        rec = self._generator_record(found)
        if rec and (rec.get("private_only") or rec.get("engine") in self.PRIVATE_ONLY_ENGINES) and not self.private:
            raise ValueError(
                f"texture_from: {path} was painted by {rec.get('engine')}, whose licence forbids showing its output "
                "outside its territory (the Tencent Hunyuan community licence, s.5(c)) — the owner's rule: private "
                "experiments only. Build this asset with rbx.Asset(..., private=True), or paint it with kit gen texture "
                "(TRELLIS.2, MIT)")
        if not 0.0 <= float(mix) <= 1.0:
            raise ValueError(f"texture_from: mix={mix} — 0 (the kit's own maps) .. 1 (the painted maps)")
        channels = tuple(channels)
        if not channels or any(c not in rbx_texture.CHANNELS for c in channels):
            raise ValueError(f"texture_from: channels={channels} — any of {', '.join(rbx_texture.CHANNELS)}")
        if isinstance(groups, str):
            groups = (groups,)
        h = hashlib.sha256()
        with open(found, "rb") as fh:
            for chunk in iter(lambda: fh.read(1 << 20), b""):
                h.update(chunk)
        self._texture_from = {"path": os.path.abspath(found), "rel": _rel(os.path.abspath(found)),
                              "sha": h.hexdigest(), "mix": float(mix), "groups": tuple(groups) if groups else None,
                              "channels": channels, "distance": None if distance is None else float(distance)}

    @staticmethod
    def _source_image(socket):
        """the image texture node that feeds a socket (through any number of plain nodes), or None"""
        seen, todo = set(), [socket]
        while todo:
            sk = todo.pop()
            for link in sk.links if sk.is_linked else []:
                node = link.from_node
                if node.type == "TEX_IMAGE":
                    return node
                if node.name not in seen:
                    seen.add(node.name)
                    todo += [i for i in node.inputs if i.is_linked]
        return None

    def project(self, trace, view="side", mix=1.0, parts=None, materials=None, flatten=0.0, feather=3.0,
                facing=(0.25, 0.6), mirror=False, ignore=None, detail=0.0, detail_px=None, bump=0.0, relief=0.0,
                relief_map=None):
        """PAINT THE MODEL WITH ITS REFERENCE: the traced picture (a `kit trace` outline: its picture, registered by
        the trace's frame) is projected along `view` onto every surface that view sees FIRST (a depth test: what
        is hidden behind another part gets nothing) and baked into the colour map — the real engraving, colours,
        markings and wear, where code-built surfaces only imitate them. One call per registered picture; several
        blend by how squarely each surface faces each picture.
            a.trace_match("m107_side")
            a.project("m107_side")                      # side: the front on the picture's right = the right side
            a.project("m107_top", view="top", mix=0.7)
        mix 0..1: how much over the material's colour (< 1 keeps the material's detail: scans, patterns, wear).
        parts= / materials=: only these parts (names given to box/extrude/...) or materials get it.
        flatten 0..1: CRUDE de-lighting (each pixel / the large-scale brightness around it): a lit photo's gradients
        and big shadows come out; small shading stays, and a dark paint is not told from a shadow.
        feather: picture pixels at the traced outline whose colour is not trusted (a photo's edge pixels are half
        backdrop): they take the colour from just inside.
        facing=(grazing, full): |n.v| at which a surface starts / fully takes the picture (grazing faces fade out).
        mirror=True (side view): the other side too, the picture mirrored (lettering reads backwards there).
        ignore: groups the picture does not show (default: the trace_match of this view on this trace's ignore=) —
        left out of the framing, never painted.
        DETAIL MODE (detail > 0): a LIT picture's colour is the wrong signal (its shading and shadows become albedo:
        the model goes darker and muddier than its own physically based materials). detail=1.0 keeps every texel's
        material colour and takes only the picture's FINE structure — engraving lines, seams, filigree, small
        markings: colour *= 1 + 0.5 * detail * s (in linear light), s = the THIN features of the picture's LOG
        luminance (morphological top-hats: lines up to ~2 x detail_px picture pixels wide, default 5 texels; light
        gradients, big shadows and their edges give ~0), normalised per picture (its 98th percentile, soft-limited:
        -1..1) and re-centred so every material keeps its mean colour. bump > 0 (1 = engraving depth) puts the same
        structure into the normal map (dark = deep), so engraving also reads in the light. flatten does nothing here
        (the extraction already drops the light). Decals stay colour.
        relief > 0 (COLOUR mode, 1 = engraving depth): the picture's colour is painted AND the same fine structure goes
        into the normal map — a photo of THIS object (its colour is right) whose serrations, stippling and stamped
        text should also catch the light (kit make projects every traced view of the object this way).
        relief_map= (with relief=): the picture's SCULPTED relief (`kit vision relief <its cut-out>`: MoGe-2 normals +
        Depth Anything 3, one height field) joins the lines — a grip's inset panel, serration depth, levers — not only
        what is darker.
        Framing = reference_match's: the model's silhouette box (minus ignore) is the trace outline's box. Only
        surfaces some picture sees get colour; roughness and metal stay the material's. The verdict says per picture
        how much it covered, how it moved each material's colour (material_shift_255), whether the picture is where
        its trace says (projection_alignment) and how the finished model looks from the picture's camera against the
        picture (projection_match: colour cell by cell, or in detail mode fine structure against fine structure;
        build/renders/<name>_project_<trace>.png)."""
        layer = rbx_project.make_layer("project", os.path.basename(trace).replace(".trace.json", ""), trace, REPO,
                                       view, mix=mix, parts=parts, materials=materials, flatten=flatten,
                                       feather=feather, facing=facing, mirror=mirror, ignore=ignore, detail=detail,
                                       detail_px=detail_px, bump=bump, relief=relief, relief_map=relief_map)
        self.projections.append(layer)

    def decal(self, name, trace, box, view="side", at=None, size=None, picture=None, mix=1.0, feather=2.0,
              parts=None, materials=None, facing=(0.25, 0.6)):
        """A PHOTO DECAL: one marking (a serial number, a logo, a stamp) cut out of a reference picture and painted onto
        the model where the picture shows it — without projecting the whole picture.
            a.decal("serial", "m107_side", box=(812, 240, 905, 262))                  # at its measured place
            a.decal("logo", "m107_side", box=((10, 12), (90, 20), (88, 60), (8, 52)))  # 4 corners: straightened
            a.decal("crest", "m107_side", box=(0, 0, 400, 400), picture="refs/crest_closeup.png",
                    at=(0.42, 0.11), size=(0.05, 0.05))                                 # from a close-up
        box: the marking in the picture's pixels — (x0, y0, x1, y1), or its 4 corners (top-left, top-right,
        bottom-right, bottom-left) when it was photographed at an angle (a perspective warp straightens it).
        trace: the picture registered to the model for `view` (its frame places the box on the model).
        at=(u, h) / size=(w, h): where it goes, in the trace's design units (u 0 back .. 1 front, h up, in lengths;
        `kit trace` previews and rbx_trace.px read them off the picture) — default: the box's own place and size.
        picture=: cut from another picture (a close-up): then at= and size= are needed.
        Decals paint over the projections, in call order; they project along `view` like a picture (first surface
        seen, faded on grazing faces)."""
        layer = rbx_project.make_layer("decal", name, trace, REPO, view, box=box, at=at, size=size, picture=picture,
                                       mix=mix, feather=feather, parts=parts, materials=materials, facing=facing)
        self.projections.append(layer)

    def _wood_attrs(self, objs):
        """kit_grain + kit_seed on every part made of a pattern="wood" material, BEFORE a join (the join keeps them
        per vertex; the wood nodes read them): the grain = the part's principal axis in world space (a brace at 45
        degrees grains along its length, a mirrored twin like its original), the seed = its name (a tone of its own)."""
        import numpy as np

        wood = {v["mat"].name for v in self.mats.values() if v.get("pattern") in ("wood", "endgrain")}
        axis_of = {v["mat"].name: v.get("grain") for v in self.mats.values() if v.get("pattern") == "endgrain"}
        for o in objs if wood else ():
            me = o.data
            if not me.vertices or not any(m_ is not None and m_.name in wood for m_ in me.materials):
                continue
            co = np.empty(len(me.vertices) * 3, dtype=np.float64)
            me.vertices.foreach_get("co", co)
            mw = np.array(o.matrix_world)
            world = co.reshape(-1, 3) @ mw[:3, :3].T + mw[:3, 3]
            grain = grain_axis(world - mw[:3, 3]).astype(np.float32)
            told = next((axis_of[m_.name] for m_ in me.materials if m_ is not None and axis_of.get(m_.name)), None)
            if told is not None:   # (an end-grain material's tree axis, given in Roblox axes: (x, y, z) -> (x, -z, y))
                g_ = np.array([told[0], -told[2], told[1]], dtype=np.float64)
                grain = (g_ / (np.linalg.norm(g_) or 1.0)).astype(np.float32)
            for name in ("kit_grain", "kit_seed", "kit_heart"):
                if name in me.attributes:
                    me.attributes.remove(me.attributes[name])
            n = len(me.vertices)
            me.attributes.new("kit_grain", "FLOAT_VECTOR", "POINT").data.foreach_set("vector", np.tile(grain, n))
            # the tree's heart: the centre of the part's END-GRAIN faces (the cut — on a stump the roots' uneven
            # reach put the box's centre 29 mm off the pith); a part with none: its box's centre
            cut = [i for i, m_ in enumerate(me.materials) if m_ is not None and m_.name in axis_of]
            idx = sorted({v_ for p_ in me.polygons if p_.material_index in cut for v_ in p_.vertices}) if cut else []
            pts = world[idx] if idx else world
            heart = ((pts.min(axis=0) + pts.max(axis=0)) / 2.0).astype(np.float32)
            me.attributes.new("kit_heart", "FLOAT_VECTOR", "POINT").data.foreach_set("vector", np.tile(heart, n))
            seed = (zlib.crc32(o.name.encode()) % 10007) / 10007.0
            me.attributes.new("kit_seed", "FLOAT", "POINT").data.foreach_set("value", np.full(n, seed, np.float32))

    def _measure_rough(self, obj, rough, info):
        """each material's roughness variation on obj's baked map (rbx_pbr.rough_zones): its zone = the texels its
        faces cover in the atlas (the material slots of the joined mesh, before the baked material replaces them).
        -> {material: {...}}, or {"error": why} — a measurement that fails is reported, never a silent pass"""
        import numpy as np

        try:
            me = obj.data
            me.calc_loop_triangles()
            n = len(me.loop_triangles)
            loops = np.empty(n * 3, np.int32)
            me.loop_triangles.foreach_get("loops", loops)
            slot = np.empty(n, np.int32)
            me.loop_triangles.foreach_get("material_index", slot)
            uv = np.empty(len(me.loops) * 2, np.float32)
            me.uv_layers.active.data.foreach_get("uv", uv)
            tri_uv = uv.reshape(-1, 2)[loops].reshape(n, 3, 2)
            key = {v["mat"].name: k for k, v in self.mats.items()}
            names = []
            for m in me.materials:
                v = info.get(m.name, {}) if m else {}
                # glowing or see-through surfaces are MEANT to be one value; pbr=False opted out
                judged = m and m.name in key and v.get("emit", 0) <= 0 and v.get("alpha", 1) >= 1 and v.get("pbr", True)
                names.append(key[m.name] if judged else None)
            zone = rbx_pbr.zone_map(tri_uv, slot, rough.shape[0])
            return rbx_pbr.rough_zones(rough, zone, names)
        except Exception as e:  # noqa: BLE001
            return {"error": f"{type(e).__name__}: {e}"}

    def _rough_check(self, facts):
        """roughness_variation: a material covering a real share of the baked surface at ONE roughness reads as plastic
        (measured on the finished maps by _measure_rough; a cached bake carries its measurement). A warning at every
        tier: variation is the strongest realism cue, not a defect."""
        maps = [z for z in self._rough_zones.values() if z is not None and "error" not in z]
        errors = [f"{o}: {z['error'] if z else 'its cached bake carries no measurement (--rebake)'}"
                  for o, z in self._rough_zones.items() if z is None or "error" in z]
        zones = rbx_pbr.merge_zones(maps)
        facts["roughness"] = {k: {s: v[s] for s in ("share", *rbx_pbr.SCALES)} for k, v in
                              sorted(zones.items(), key=lambda kv: -kv[1]["share"])}
        if errors:
            facts["roughness"]["not_measured"] = errors
        flat = rbx_pbr.judge_variation(zones, self.mats.get)
        ok = not flat and not errors
        return [rbx_critic._check(
            "roughness_variation", ok,
            [f"{p['material']}: {p['what']}" for p in flat[:4]] or errors[:2] or "every main material varies",
            f"every material on {rbx_pbr.FLAT_SHARE:.0%}+ of the surface varies by {rbx_pbr.FLAT_SPREAD}+ at 2 of 3 "
            "scales", "; ".join(rbx_pbr.say(p) for p in flat[:3]) or
            f"the roughness map could not be measured ({'; '.join(errors[:2])}) — report it", "warn")]


# Module-level references to extracted methods and constants
material = MaterialOpsMixin.material
_scan_material = MaterialOpsMixin._scan_material
_scale_scans = MaterialOpsMixin._scale_scans
_mat = MaterialOpsMixin._mat
CONTACT_KINDS = MaterialOpsMixin.CONTACT_KINDS
contact = MaterialOpsMixin.contact
stamp = MaterialOpsMixin.stamp
stitch_line = MaterialOpsMixin.stitch_line
ornament = MaterialOpsMixin.ornament
_stamp_bump = MaterialOpsMixin._stamp_bump
zone = MaterialOpsMixin.zone
mask = MaterialOpsMixin.mask
shade = MaterialOpsMixin.shade
_shade_apply = MaterialOpsMixin._shade_apply
tile = MaterialOpsMixin.tile
stylise = MaterialOpsMixin.stylise
_style_map = MaterialOpsMixin._style_map
_style_check = MaterialOpsMixin._style_check
vertex_paint = MaterialOpsMixin.vertex_paint
_paint_own = MaterialOpsMixin._paint_own
_paint_map = MaterialOpsMixin._paint_map
_rule_text = MaterialOpsMixin._rule_text
_paint_corners = MaterialOpsMixin._paint_corners
_paint_attr = MaterialOpsMixin._paint_attr
_paint_vs_master = MaterialOpsMixin._paint_vs_master
_paint_read = MaterialOpsMixin._paint_read
mesh_maps = MaterialOpsMixin.mesh_maps
_mask_picture = MaterialOpsMixin._mask_picture
_mask_box = MaterialOpsMixin._mask_box
_masks_named = MaterialOpsMixin._masks_named
_placed_maps = MaterialOpsMixin._placed_maps
_mesh_maps_of = MaterialOpsMixin._mesh_maps_of
_maps_write = MaterialOpsMixin._maps_write
trim_sheet = MaterialOpsMixin.trim_sheet
trim = MaterialOpsMixin.trim
_trim_sheet_of = MaterialOpsMixin._trim_sheet_of
_sheet_uvs = MaterialOpsMixin._sheet_uvs
_trim_lay = MaterialOpsMixin._trim_lay
cutout = MaterialOpsMixin.cutout
fade = MaterialOpsMixin.fade
_cut_alpha = MaterialOpsMixin._cut_alpha
texture_from = MaterialOpsMixin.texture_from
_source_image = MaterialOpsMixin._source_image
project = MaterialOpsMixin.project
decal = MaterialOpsMixin.decal
_wood_attrs = MaterialOpsMixin._wood_attrs
_measure_rough = MaterialOpsMixin._measure_rough
_rough_check = MaterialOpsMixin._rough_check

__all__ = [
    "CONTACT_KINDS",
    "MaterialOpsMixin",
    "_cut_alpha",
    "_maps_write",
    "_mask_box",
    "_mask_picture",
    "_masks_named",
    "_mat",
    "_measure_rough",
    "_mesh_maps_of",
    "_paint_attr",
    "_paint_corners",
    "_paint_map",
    "_paint_own",
    "_paint_read",
    "_paint_vs_master",
    "_placed_maps",
    "_rough_check",
    "_rule_text",
    "_scale_scans",
    "_scan_material",
    "_shade_apply",
    "_sheet_uvs",
    "_source_image",
    "_stamp_bump",
    "_style_check",
    "_style_map",
    "_trim_lay",
    "_trim_sheet_of",
    "_wood_attrs",
    "contact",
    "cutout",
    "decal",
    "fade",
    "mask",
    "material",
    "mesh_maps",
    "ornament",
    "project",
    "shade",
    "stamp",
    "stitch_line",
    "stylise",
    "texture_from",
    "tile",
    "trim",
    "trim_sheet",
    "vertex_paint",
    "zone",
]
