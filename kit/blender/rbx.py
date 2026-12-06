"""rbx.py — the Roblox asset kit for Blender. Same API headless (production) and via Blender MCP (iterating).

AUTHOR IN ROBLOX SPACE: studs, Y is up, -Z is the FRONT, +X is the right side.
rot=(rx, ry, rz) is in degrees and means exactly CFrame.Angles(math.rad(rx), math.rad(ry), math.rad(rz)).
The kit converts to Blender space, bakes every material into one texture set, exports FBX, validates,
renders a 2x2 preview sheet and prints one JSON verdict line. You never touch bpy.ops for the basics.

    import rbx
    a = rbx.Asset("crate")                              # wipes the scene, sets up outputs
    a.material("wood", color=(0.45, 0.3, 0.18), rough=0.8, wear=0.3)
    a.material("metal", color=(0.5, 0.5, 0.52), metal=0.9, rough=0.35)
    a.box("Body", size=(4, 4, 4), pos=(0, 2, 0), mat="wood", bevel=0.1)
    with a.frame(pos=(0, 4, 0), rot=(0, 45, 0)):        # children are placed relative to this frame
        a.cylinder("Bolt", radius=0.2, length=0.3, pos=(1.5, 0, 0), mat="metal", axis="Y")
    a.build()                                           # bake -> export -> validate -> preview -> verdict

Outputs (git-ignored): build/models/<name>[_<group>].fbx,
build/models/textures/<name>[_<group>]_{color,rough,metal}.png, build/models/<name>.blend,
build/models/<name>.manifest.json, build/renders/<name>.png (2x2 sheet: front-left, back-right, top, right side).
"""

import contextlib
import json
import math
import os
import re
import sys
import time
import zlib

import bmesh
import bpy
from mathutils import Matrix, Vector

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import rbx_core  # noqa: E402
from rbx_core import *  # noqa: E402, F401, F403
import rbx_cad_bridge  # noqa: E402
from rbx_cad_bridge import _cad_python  # noqa: E402, F401
import rbx_bake  # noqa: E402
import rbx_export  # noqa: E402
import rbx_v4_api  # noqa: E402
from rbx_v4_api import V4AuthoringMixin  # noqa: E402, F401

PATTERNS = ("hex", "weave", "brushed", "grid", "coat", "engraved", "wood", "endgrain", "checkering", "stipple", "knurl",
            "pebble", "pyramids", "lathe", "flake")   # (lathe, flake: on the model only - rbx_wear.PATTERNS3)
NODE_PATTERNS = ("wood", "endgrain")  # built in the material's nodes (object space) — not a UV-space height field


def grain_axis(points):
    """The direction a part's wood grain runs: its principal (longest) axis, the SAME every build. Points: (n, 3)
    world-space vertices. Deterministic where plain eigenvectors are not: the sign is fixed (first clearly non-zero
    component positive — argmax |c| ties on a 45-degree brace), and a part with no clear long axis (square plank,
    cube: top eigenvalues within 2%) takes the world axis lying most in that plane (X, then Y, then Z), not whatever
    the eigen-solver returns for a degenerate pair (that changed with vertex order)."""
    import numpy as np

    w = np.asarray(points, dtype=np.float64)
    w = w - w.mean(axis=0)
    vals, vecs = np.linalg.eigh(w.T @ w)
    order = np.argsort(vals)[::-1]
    top = vals[order[0]]
    if top <= 0:
        return np.array([1.0, 0.0, 0.0])
    k = 1 + sum(1 for i in order[1:] if vals[i] > 0.98 * top)
    if k == 1:
        g = vecs[:, order[0]]
    else:
        basis = vecs[:, order[:k]]
        proj = [basis @ (basis.T @ e) for e in np.eye(3)]
        lens = [float(np.linalg.norm(p)) for p in proj]
        best = next(i for i in range(3) if lens[i] >= max(lens) - 1e-3)
        g = proj[best] / lens[best]
    for c in g:
        if abs(c) > 1e-3:
            return -g if c < 0 else g
    return g


class Asset(rbx_cad_bridge.CadBridgeMixin, rbx_bake.BakeMixin, rbx_export.ExportMixin, rbx_v4_api.V4AuthoringMixin):
    def __init__(
        self,
        name,
        tex=None,
        max_tris=20000,
        require_manifold=True,
        wipe=True,
        size=None,
        bevel=None,
        ground=True,
        symmetric=False,
        allow_floating=(),
        reference=None,
        edge_radius=None,
        ao=0.75,
        ao_distance=None,
        edge_wear=0.3,
        spec_occlusion=None,
        noise_3d=None,
        quality=None,
        ref_image=None,
        see_through=False,
        style=None,
        private=False,
        stage="game",
        kind=None,
        stage_gate=None,
        form=None,
        low=None,
    ):
        """low=True (or a triangle budget): the HIGH AND LOW route (the 3D crafts plan S1, board card macm): every a.cad
        part is made twice — its HIGH as written (fillets, rounds, fine facets: the bake source, never exported) and its
        LOW from the same code with P["low"] = True, no fillets, tessellated to LOW_SILHOUETTE_MM — and the high's
        detail is baked into the low's maps (normal, colour, roughness, metal). a.cad(..., low=False): a part that
        lives on the high only (a thread, lettering, casting marks), baked into its group. The low's hard edges stay
        hard only where its UVs split; facts.low: each group's triangles, the silhouette (the high's surface against
        the low's, mm) and RenderFidelity; the low's triangles are held to the budget (LOW_BUDGET by tier).
        size=(x, y, z) studs: the design target, checked (±25%). bevel: default edge bevel for box/wedge/
        cylinder/extrude (catches light — 0 for hard-edged blocks). ground: the base should rest on y=0 (False for
        handheld items). symmetric: left/right (X) symmetry is checked. allow_floating: part names that may hover.
        reference={"side": "refs/blaster_side.png"}: concept art / screenshots to match the silhouette against
        (views: front, side, back, top; paths relative to the project root). see_through=True: the design is MEANT
        to let light through (a slatted crate, a grille, open rails) — the quality judge stops charging a wooden model
        for the gaps you can see through. style=["refs/style/a.png", ...]: pictures of OTHER objects in the wanted
        style (the kit's starters, a CC0 pack, concept art) — every full build reports how close the model's look and
        silhouette come to them (kit/vision/style.py: build/renders/<name>_style.png). kind="chair": what the object is
        in the real world (a key of kit/real_sizes.json) — its measured size is checked against the range real ones come
        in, a warning (studs become metres through real_scale(), or Roblox's 1 stud = 0.28 m).
        stage_gate: silhouette first (rbx_plan) — a build with NO traced view registered and measured fails outright
        (the owner, 2026-11-12: "Yes, make it fail"); while any traced view (a.trace_match) is below its bar, the build
        is a BLOCKOUT: it fails on `stage` with the outline as its one next step, and the detail-level problems (part
        review, texel density, colour, quality score, ...) are deferred, not piled on. On by default for hero / aaa;
        True turns it on for a prop, False turns it off (named in `declared`). The stage is MEASURED, never declared:
        a build cannot call itself "detail" while its outline is wrong.
        form: "organic" / "hard" — what the quality score weighs it as. By default it is MEASURED: the share of what is
        seen that was sculpted (a.sculpt). An organic form earns variety by its surface detail and materials by its
        colour variation (rbx_score.effective); form="organic" counts the IMPORTED meshes too (a generated creature, a
        scanned rock — never the kit's own boxes and CAD), form="hard" none (a machined sculpt)."""
        self.name = name
        self.tex = tex
        self.limits = {"max_tris": max_tris, "require_manifold": require_manifold}
        self.design = {
            "size": size,
            "ground": ground,
            "symmetric": symmetric,
            "allow_floating": set(allow_floating),
            "see_through_ok": bool(see_through),
            "style_refs": [str(x).replace("\\", "/") for x in (style or [])],
            "kind": kind,
            "form": form,
        }
        if form not in (None, "organic", "hard"):
            raise ValueError(f'form="{form}" — "organic", "hard", or leave it out (measured from the sculpted parts)')
        self.style_bevel = bevel
        # surface bake (every asset): edge_radius = rounded-edge highlight baked into the normal map (studs);
        # ao = how much crevices darken (0..1); edge_wear = how much sharp edges lighten + polish (0..1);
        # ao_distance = how far (studs) the AO rays look for an occluder — None: Cycles' world default (10 units, i.e.
        # every part shades every other: a wing 2 cm over a housing paints a broad grey patch into its colour, which
        # the game's own lighting then shades again); a crevice scale (~3% of the model's longest side) keeps the
        # seams, corners and contact lines and drops the broad shadows
        self.surface = {"edge_radius": edge_radius, "ao": ao, "edge_wear": edge_wear}
        if ao_distance is not None:  # (only when set: the bake cache key of every other asset stays as it was)
            self.surface["ao_distance"] = float(ao_distance)
        # spec_occlusion = how much a crevice's reflection is taken down (0..1: rougher, less metallic where the
        # occlusion map is dark). None: on for a new piece, off for one built before 2026-11-17 (rbx_wear)
        so_, self.spec_occ_from = (rbx_wear.spec_occ_default(name, REPO) if spec_occlusion is None
                                   else (float(spec_occlusion), "the script (spec_occlusion=)"))
        if not 0 <= so_ <= 1:
            raise ValueError(f"spec_occlusion={spec_occlusion} - 0..1, or leave it out")
        if so_ > 0:   # (only when on: an older piece's bake cache key and maps stay byte for byte as they were)
            self.surface["spec_occ"] = so_
        # noise_3d: the bake's noise fields (grunge, chips, smudges, rubs, the layers and their tops) at each texel's
        # place on the model instead of across the map, so a patch runs on over the unwrap's seams. None: on for a
        # new piece, off for one built before 2026-11-17 (rbx_wear.built_before)
        old_, why_ = rbx_wear.built_before(name, REPO)
        self.noise_3d_from = why_ if noise_3d is None else "the script (noise_3d=)"
        if (not old_) if noise_3d is None else bool(noise_3d):
            self.surface["noise_3d"] = 1
        # THE TIER (the owner, 2026-11-11: "Yes, turn them on" - hero checks on hero pieces from now on, keeping the
        # pieces he scored 7+): quality= in the script wins; else its BRIEF's quality answer (<name>.brief.md beside the
        # script: hero / aaa), else prop. The quality bar (rbx_quality): prop 55 · hero 75 · aaa 88. His 7+ / keep pieces
        # whose script is byte for byte the one he judged (board/grandfathered.json, by sha1) build as before: never
        # raised to a hero tier, never held to a hand-written hero's checks - any edit to the script ends that
        script = _build_script()
        declared, self.tier_from = (quality, "the script (quality=)") if quality is not None else _brief_tier(name, script)
        if declared not in rbx_quality.TIERS:
            raise ValueError(f'quality must be one of {", ".join(rbx_quality.TIERS)}')
        self.tier_declared = declared
        self.grandfathered = _grandfathered(name, script) if script else None
        if self.grandfathered and declared in ("hero", "aaa") and not _made_by_kit_make(script):
            quality = "prop"
            self.tier_from = (f"grandfathered: the owner's {self.grandfathered.get('verdict')} on "
                              f"{self.grandfathered.get('date')}, the script unchanged since (board/grandfathered.json)")
        else:
            quality = declared
        self.quality = quality
        # A HAND-WRITTEN HERO (the owner, 2026-11-11, card 38a9: "Yes, allow them" - it replaced his 2026-10-09 rule that
        # refused every hero / aaa script kit make did not write, and the KIT_HAND_BUILD switch with it): it builds at its
        # tier and must pass EVERY hero check with no waiver - a judgement it declares off (see_through=True, through=True
        # cuts, stage_gate=False) FAILS it ("declared"). A made model's hand fixes still ride on it in
        # assets/models/<name>.override.py. Selftest fixtures named _selftest_* are exempt (each tests one check); `kit
        # optimize` of a built master is its master's (a game version is judged by what the cut lost)
        self.hand_hero = (quality in ("hero", "aaa") and not name.startswith("_selftest")
                          and not _made_by_kit_make(script) and not _optimizing_built_master(name))
        # the STAGE GATE (silhouette before detail): None = by tier (hero / aaa on), True / False = declared
        self.stage_gate = None if stage_gate is None else bool(stage_gate)
        self.design["stage_gate"] = self.stage_gate
        self.design["quality"] = quality  # (the critic: pbr_values fails hero / aaa, holds aaa to the strict range)
        # PRIVATE: a study of someone else's design (a game's weapon, a film prop): built, judged and kept on this
        # machine, but never compiled into the game (src/models) and never uploaded — `kit upload` and `kit models`
        # skip it by its manifest, so no command can publish it by accident
        self.private = bool(private)
        # STAGE: "game" (the default) is built within Roblox's limits (20k triangles a mesh, the tier's budget, 1024
        # maps). "master" is the no-limits original — every form as real geometry, 2048 maps (a hero's larger where
        # its surface needs it: _maps_by_need), no triangle budget:
        # the FIRST product must look its best; `kit optimize <asset>` then makes the game version from it (baked,
        # checked against it). A master never ships as built (kit models / kit upload skip it), its game version does
        if stage not in ("game", "master"):
            raise ValueError(f'stage must be "game" or "master", not {stage!r}')
        if kind is not None and kind not in rbx_sizes.load()["kinds"]:
            raise ValueError(f'kind must be one of {", ".join(rbx_sizes.kinds())}, not {kind!r} — or add a row (with '
                             f"its source) to kit/real_sizes.json")
        # OPTIMIZE (`kit optimize <name>` runs the master's script with --optimize): build its GAME version instead —
        # <name>_game at the game stage (Roblox's limits, 1024 maps, floaters baked), every group cut to its share of
        # the tier's triangle budget with the master's full detail baked onto it (rbx_optimize), the loss measured
        self.optimize_of, self.optimize_budget, self.optimize_retopo = None, None, set()
        self._texel = {}  # group -> texel density (rbx_optimize.density_stats), every full build
        self._map_need = {}  # group -> {"tex", "area_m2"}: the map sizes _maps_by_need chose
        self._map_px = {}  # group -> its BAKED colour map's size, read off the file (what the summary says)
        if "--optimize" in _args():
            if stage != "master":
                raise ValueError(f'kit optimize: {name} is not a master — build it as rbx.Asset(..., stage="master")')
            self.optimize_of, self.name, stage = name, f"{name}_game", "game"
            self.optimize_master_tex = tex if tex is not None else 2048  # (what the master's maps were)
            for a_ in _args():
                if a_.startswith("--budget="):
                    self.optimize_budget = int(a_.split("=", 1)[1])
                if a_ == "--retopo" or a_.startswith("--retopo="):   # QuadriFlow for every group, or the named ones
                    self.optimize_retopo = set(filter(None, a_.split("=", 1)[1].split(","))) if "=" in a_ else {"*"}
        self.stage = stage
        self.design["stage"] = stage  # (the critic judges a master's detail as geometry, a game build's as maps)
        if stage == "master":
            self.limits["max_tris"] = None
        import rbx_optimize as _ro  # noqa: PLC0415

        self.tex_given = self.tex is not None   # (a size the script named is never changed: _maps_by_need)
        if self.tex is None:  # (not given: the stage decides — a master's maps carry its detail at 2048)
            self.tex = 2048 if stage == "master" else _ro.GAME_TEX
        if self.optimize_of:
            # the GAME version's maps: its master's size (the size its script named, else a master's 2048), held to
            # what the kit has seen Roblox keep (rbx_optimize.GAME_MAP_CAP: 4096 since the test upload of
            # 2026-11-12) - so the main mesh keeps its master's ONE map; only under a lower cap is it cut into more
            # maps for the same sharpness (_split_for_maps). Every OTHER group gets the size its own surface needs.
            self.tex = min(int(self.optimize_master_tex), _ro.GAME_MAP_CAP)
        self.limits["game_tex"] = _ro.GAME_MAP_CAP
        # the owner's picture of what this should look like: build/renders/<name>_compare.png puts it beside the
        # model, and hero/aaa builds need a fresh written critique against it (assets/models/<name>.review.md)
        self.ref_image = ref_image
        self.args = _args()
        # the BUILD SCRIPT and its identity (sha of its text, LF endings): every quality-history entry carries it, so a
        # floor or a grade is tied to the script that MADE the build — never to whatever the file holds later
        self.script_path = _caller_script()
        self._internal_starts = []  # where each open `with a.internal():` began in self.parts
        # FITTABLE numbers (a.param): each param's default, overridden by the values `kit fit --write` KEPT beside the
        # script (rbx_score.params_path: build_<x>.py -> <x>.params.json), overridden by a fit's TRIAL values — which
        # apply only to the script being fitted (KIT_PARAMS_SCRIPT): a stray KIT_PARAMS in a shell changes no build
        self._params = {}
        self._packs = {}  # asset name -> rbx_pack.Pack: what the build READ from a pack (facts.pack)
        kept = rbx_score.params_path(self.script_path) if self.script_path else None
        params_text = ""
        values = {}
        try:
            if kept and os.path.isfile(kept):
                with open(kept, encoding="utf-8") as fh:
                    params_text = fh.read()
                values = dict(json.loads(params_text).get("params") or {})
            trial = os.environ.get("KIT_PARAMS")
            target = os.environ.get("KIT_PARAMS_SCRIPT")
            if trial and target and self.script_path and \
                    os.path.normcase(os.path.abspath(target)) == os.path.normcase(os.path.abspath(self.script_path)):
                tried = dict(json.loads(trial))
                values.update(tried)  # (a trial MERGES over the kept values: a fit of some params keeps the rest)
                params_text += "\n#trial\n" + json.dumps(tried, sort_keys=True)
        except (OSError, ValueError, TypeError, AttributeError) as e:
            raise ValueError(f"a.param values could not be read ({kept} / KIT_PARAMS): {e}") from e
        self._param_values = values
        # the BUILD SCRIPT's identity — the script AND the a.param values it ran with: the same script with other
        # numbers is another model (every quality-history entry carries it, so a floor or a grade is tied to the model
        # that was built, never to whatever the files hold later)
        self.script_sha = rbx_score.build_identity(self.script_path, params_text) if self.script_path else None
        self._bool_stats = {"MANIFOLD": 0, "EXACT": 0}  # which solver each cut / fuse / carve ended up using
        # --geo: geometry only — every geometry / mechanism / reference / deep check, no UV-bake-export, no sheets.
        # The bake was 84% of a full build (measured 425 of 508 s on the M107); most iterations change only shapes.
        self.geo = "--geo" in self.args
        # --only <words> (H3, his limitations review 2026-11-17: "< 30 s, skip unrelated parts"): a shape round of the
        # parts whose names hold the words, alone - the rest are dropped after the script, and the checks of the WHOLE
        # model (the reference outlines, hero features, joints, cycles, solved poses) are not run, and said so. A shape
        # round only: a full build of some parts would export a model with parts missing.
        argv_ = sys.argv[sys.argv.index("--") + 1:] if "--" in sys.argv else []
        self.only = (argv_[argv_.index("--only") + 1] if "--only" in argv_ and argv_.index("--only") + 1 < len(argv_)
                     else None)
        if self.only is not None and not self.geo:
            raise ValueError("--only <part> is for a shape round: run it with --geo (a full build exports the whole "
                             "model)")
        self._only_said = None
        # bake cache: a group whose geometry, UVs, materials, floaters and surroundings are unchanged keeps its maps
        # (--rebake or KIT_BAKE_CACHE=0 bakes everything)
        self.rebake = "--rebake" in self.args or os.environ.get("KIT_BAKE_CACHE", "1") == "0"
        self._bake_stats = {"baked": 0, "reused": 0}
        self._bake_keys = {}  # group -> (key, parts) its maps were baked from (what the renders of it show)
        self._bake_why = {}  # group -> why it was baked again (report "bakes")
        self._rough_zones = {}  # group object -> each material's roughness variation on its baked map (rbx_pbr)
        self._uv_giants = {}  # group object -> its hole fills' UVs collapsed (_collapse_uv_giants)
        self._pattern_facts = {}  # group object -> {pattern: real pitch, the map's px per mm, its cell in px}
        self._uv_charts = {}  # group object -> how its sculpted faces were unwrapped (_unwrap_charts)
        self._uv_parts = {}  # group -> its UVs by part (the high-and-low route, 3D crafts S2: rbx_uvparts)
        self._uv_pack = {}  # group -> how its automatic UVs were packed (_pack_by_shape: Blender's cover, the kit's)
        self._raw = None  # the open record of the group being baked: its kept passes and the ones this bake makes
        self._spec_occ = {}  # baked object -> the share of its texels specular occlusion touched (when on)
        self._relayer = {}  # group -> {"kept", "baked"}: how many of its passes were read off the kept file / baked
        self._uv_copies = {}  # group object -> the kit_part ids of parts laid on an original's UVs (off the map in bakes)
        self.texel_weights = {}  # a.texel(part, factor): the builder's density by what is seen
        self._chart_names = set()  # parts whose faces are unwrapped by their form: sculpts, dense imported meshes
        self.contacts = []  # a.contact: where use touches it (hand / rub / ground boxes) — the bake's wear follows
        self.stamps = []  # a.stamp: detail stamped into the normal map (rivets, vents, panel lines: no triangles)
        self._stamp_imgs = {}  # stamp index -> its height image (made once, at the first normal bake)
        self._contact_facts = {}  # group object -> {kind: share of its texels touched}
        self._layer_facts = {}  # group -> {material: [each of its own layers: where, the share asked, the share laid]}
        self._mask_specs = {}  # name -> {"picture": (H, W) 0..1 | None, "keep": rule | None, "view", "parts"} (a.mask)
        self._batch = None  # rbx_batch: the model's draws and the see-through layers a line of sight crosses
        self._far = None  # a.far: Roblox's ModelLevelOfDetail name for the spawned model, or None (left alone)
        self._physics = {}  # a.physics: group -> {"friction", "elasticity", "density"} as said
        self._piece_of = {}  # a.fracture: piece name -> the part it was cut from
        self._fractures = {}  # a.fracture: part -> {"pieces", "groups", "was", "whole", "held", "problem"}
        self._cloths = {}  # a.cloth: name -> {"over", "pinned", "resting", "through", "y", "problem"}
        self._chains = {}  # a.reach: name -> {"joints", "tip", "span", "poses": {pose: {"target", "values", "miss"}}}
        self._also_glb = False  # a.also_gltf: every group is also written as a .glb
        self._glb_made = 0  # ... how many were written
        self._style_specs = []  # a.stylise: [{"bands", "light", "shade", "rough", "parts"}]
        self._style_facts = {}  # group -> [{"on", "bands", "tones", "darkest"}]: the painted light as laid
        self._shade_specs = {}  # a.shade: part -> "flat" | "smooth" | degrees
        self._drop_hidden = set()  # a.drop_hidden: the groups ("*": every one) whose never-seen faces go
        self._dropped = {}  # group -> how many polygons a.drop_hidden took out
        self._topology = {}  # group -> {"tris", "spent_on_nothing", "needles", "poles", "never_seen", "shading"}
        self._eyes_asked = 0
        self._paint_specs = []  # a.vertex_paint: [{"color": a colour or a rule on the point, "parts": names or None}]
        self._paint_facts = {}  # group -> {"mean", "darkest", "lightest", "on"}: the paint as laid in its colour map
        self._cage_specs = {}  # a.bake_cage: group -> {"mm": the group's cage or None, "parts": {part: mm}}
        self._cage_now = None  # the group being baked (its parts' own cages: _cage_object)
        self._cage_off = {}  # group -> (vertices, (V,) studs): the cage's depth at each vertex, measured once a bake
        self._seam_specs = {}  # a.seams: part -> {"cut": a rule on an edge's two ends, "sharp": degrees}
        self._seam_facts = {}  # group -> {part: {"cut", "pieces", "closed", "stretched"}}: placed seams, as laid
        self._mask_box_of = None  # (lo, hi): the model's box a mask's picture is laid over, read once
        self._mask_facts = {}  # group -> {mask name: {"on", "mean"}}: how much of the group's surface each is on
        self._maps_out = False  # a.mesh_maps(): the mesh's own maps (curvature, occlusion, material id) written out
        self._maps_files = {}  # group -> {"curvature", "occlusion", "material_id"}: their files
        self._members = {}  # group -> its part + floater names, taken before the joins (part of the bake key)
        self._cache_warnings = []  # cache files that could not be written (never fails a build)
        self._texture_from = None  # a.texture_from(...): a painted mesh whose maps the bake mixes in (off by default)
        self._tex_facts = {}  # group -> what that transfer did (coverage %, mean difference per map)
        self._transfer_facts = {}  # kit optimize: group -> the master objects its maps came from, cage, seconds
        self._scene_gen = None  # the whole model's geometry generation (see _scene_generation)
        self.preview = bpy.app.background and "--no-preview" not in self.args and not self.geo
        self.started = time.time()
        self._timing = {}  # seconds per build stage (report "timing"): where the next speed-up should go
        self.mats = {}
        self._scan_nodes = []  # (Mapping, Bump, tile metres, relief) of scanned materials: scaled at build()
        self.parts = []  # (object, group)
        self._frames = [Matrix.Identity(4)]
        self._mirrors = []  # active mirror axes (Roblox space, through the origin)
        self._repeats = []  # active a.repeat blocks, outermost first: {"kind", "places": [4 x 4], "vary"}
        self._repeat_facts = {}  # part -> {"copies", "how": ["row x12", ...]} (said in the facts and the summary)
        self._vary_mid = {}  # part -> the centre its varied copies differ about (its high's too: the same copies)
        self._scatter_facts = []  # a.scatter blocks: {"onto", "pieces", "pitch", ("asked")}
        self._fused_shapes = []  # (name, shape) of every part a.fuse absorbed, as it was (the methods lock)
        self._cut_shapes = []  # (name, shape) of every cutter a.cut used up - its own, never its copies (the methods lock)
        self._open_parts = {}  # part -> what is open on it, in words (rbx_repair.said): the `openings` check
        self._kept_open = {}  # part -> the named openings (a.open_way) a repair left open on it
        self._cutouts = {}  # part -> {"keep": rule | None, "picture": path | None, "level"} (a.cutout)
        self._cut_groups = {}  # group -> [{"part", "cut": share of its map cut away}] once its map has its alpha
        self._patched = {}  # part -> the open rims (not flat) the build filled with a patch: the `patched` check
        self._uv_checked = {}  # group -> its map's overlap and stretch (rbx_uvcheck), said in the facts
        self._seams = {}  # group -> the colour map's step across its smooth UV seams (rbx_seams), in the facts
        self._ways = {}  # name -> {"from", "to", "width"} (Roblox space): an opening that must stay open (a.open_way)
        self._trim_spec = None  # a.trim_sheet: this asset IS a trim sheet {"studs", "bands": layout, "at": {band: (z, h)}}
        self._trims = {}  # part -> {"sheet", "band", "along", "start"} (a.trim): its faces laid into a sheet's band
        self._trim_sheets = {}  # sheet name -> {"studs", "px", "bands", "textures"} read from its built manifest
        self._trim_groups = {}  # group -> {"sheet", "parts": {part: band}, "stretch": worst} once its UVs are laid
        self._module = None  # a.module(grid): this asset is a module of a kit (its box held to the grid)
        self._module_family = None  # a.module(grid, family=): the family it snaps with (rbx_family: its sides' cuts)
        self._ways_seen = {}  # name -> {"parts": words | None, "export": words | None}: what closed it, where
        self._collision_said = {}  # group -> Roblox's CollisionFidelity the script declared (a.collision)
        self._detail_said = {}  # group -> Roblox's RenderFidelity the script declared (a.detail)
        self._fidelity = {}  # group -> {"collision", "collision_why", "render", "render_why", ...} for the game
        self._lod = {}  # group -> rbx_optimize.lod_preview of its exported mesh (simulated once)
        self._cad_src = {}  # an a.cad part -> its code, params and placement (a.cast's CAD route fuses them)
        self._strips = {}  # a swept part -> its strip's length and section perimeter (studs): a.trim lays it by them
        self._calls = {}  # builder call -> times used (stamp, tube, loft, cad ...: the methods lock reads them)
        self._placed = set()  # parts that are themselves a scattered PIECE (they have a _copy_place of their own)
        self._copy_place = {}  # a copy's name -> 4 x 4: where a point of the part is on that copy (the model's frame)
        self._copies = {}  # object name -> its mirrored copies
        self._floater_parts = []  # (object, group): detail baked INTO the group's maps, never exported (see floaters())
        self._floater_group = None
        self.floater_depth = 0.08  # how far above the surface floaters may sit (the bake cage)
        # the HIGH AND LOW route (low=): each a.cad part's high, by group (the bake source, never exported)
        self._high_parts = []  # (object, group)
        self.low_budget = (int(low) if isinstance(low, (int, float)) and not isinstance(low, bool) and low > 1
                           else LOW_BUDGET.get(quality, LOW_BUDGET["prop"]) if low else None)
        self._low = {}  # group -> {"low_tris", "high_tris", silhouette mm, "cage_mm", "render_fidelity", ...}
        self.reference = reference or {}
        self.spec_name = None  # refs/<name>.spec.json: what the real object IS, part by part (see spec())
        self.regions_path = None  # the region map when it is not refs/<name>.regions.json (see region_map())
        self.spec_inline = None  # ... or the spec itself (a.spec({...}))
        self.clear_paths = []  # bores, sight lines, ducts that must stay open (see clear_path())
        self.ref_options = {}  # view -> {"ignore": (...), "bar": float} (see trace_match)
        self._plan_features, self._plan_traces = [], {}  # (the brief's hero features + the traced views: _plan)
        self._not_refs = {}  # trace name -> why it must not be matched (see not_reference)
        self.projections = []  # reference pictures painted onto the model + decals cut from them (project, decal)
        self._proj_prep = None  # layer index -> its picture as the bake samples it (rbx_project.prepare_all)
        self._proj_facts = {}  # group -> what each layer painted on it (kept in the bake cache)
        self.expects = []  # [(part name, {relation: value})] — checked numerically at build
        self.checks = []  # extra design checks (templates add proportion checks here) — same shape as rbx_critic
        self.anchors = {}  # name -> Roblox-space point; becomes an Attachment on the spawned model (Models.spawn)
        self._claims = []  # a.cite: what a reference says of the overall sizes (rbx_agree claims)
        self._agree_facts = None  # the references solved together: what they agree on
        self.sockets = {}  # a.socket: name -> {"part", "pos", "axis", "size"} (the model's frame)
        self._mates = []  # a.mate: [{"name", "plug", "socket", "how", "fit"}]
        self._cards = set()  # a.card: the parts whose cut-out picture is read in their own card coordinates
        self._protected = {}  # a.protect: name -> {"pos", "radius", "hold"} (the model's frame)
        self._protect_found = {}  # name -> the best the game version did there: {"p99", "points", "group", "spared"}
        self._mate_facts = None  # what the `mates` check measured
        self.joints = {}  # moving group -> joint (a Motor6D in game; see joint())
        self.cycles = []  # action cycles: the joints moving together, keyed on the .blend's timeline (see cycle())
        self.strip = None  # the take-apart order (disassembly()): steps + the parts that stay
        self.group_tex = {}  # group -> texture size (small moving parts need less than the body)
        self.mm_per_stud = None  # real-world scale for the schematic's dimensions (real_scale())
        for d in (EXPORTS, TEXTURES, RENDERS, BAKE_CACHE):
            os.makedirs(d, exist_ok=True)
        if wipe:
            bpy.ops.wm.read_homefile(use_empty=True)
        bpy.context.preferences.filepaths.save_version = 0  # no .blend1 backups littering exports/
        self.scene = bpy.context.scene
        self.collection = self.scene.collection

    # ------------------------------------------------------------------ materials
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

    # ------------------------------------------------------------------ frames
    @contextlib.contextmanager
    def frame(self, pos=(0, 0, 0), rot=(0, 0, 0)):
        """Everything created inside is positioned relative to this frame (a hinge, a turret, a lid)."""
        self._frames.append(self._frames[-1] @ _local(pos, rot))
        try:
            yield
        finally:
            self._frames.pop()

    @contextlib.contextmanager
    def floaters(self, onto="main", depth=None):
        """Everything made inside is a FLOATER: surface detail (screws, rivets, vents, grilles, seams, plates,
        stencils) that is BAKED into the normal / AO / colour maps of group `onto` and then thrown away — the AAA
        high-to-low workflow. Zero triangles, and no exact contact needed: sit it on (or up to `depth` studs
        above) the surface it decorates. Can't be a cut target. Use it for every detail smaller than a finger.
            with a.floaters():
                P.screws(a, "Screw", [...], "steel", facing="+X")
        On a MASTER (stage="master") floaters are the HIGH-QUALITY detail: kept as real geometry in the group they
        decorate, checked like every part (seat them on / a hair into the surface), tagged kit_floater_onto so the
        game version bakes them again."""
        prev = self._floater_group
        self._floater_group = onto
        if depth is not None:
            self.floater_depth = max(self.floater_depth, depth)
        try:
            yield
        finally:
            self._floater_group = prev

    @contextlib.contextmanager
    def internal(self):
        """Everything made inside is an INTERNAL part of a mechanism (striker, springs, trigger bar, rounds in a
        magazine, a gearbox): meant to be enclosed, so the buried-part check skips it. It still ships (the model
        is complete for animation, cutaways and the schematic's section view)."""
        self._internal_starts.append(len(self.parts))
        try:
            yield
        finally:
            self._internal_starts.pop()
            self.design.setdefault("internal", set())
            self.design["internal"] = set(self.design["internal"]) | {
                o.name.split("~")[0] for o, _g in self.parts + self._floater_parts if o.get("kit_internal")}

    def _is_internal(self, obj):
        """an internal part (a.internal: tagged when it was made) — also inside a block that is still open"""
        return bool(obj.get("kit_internal")) or obj.name.split("~")[0] in (self.design.get("internal") or ())

    @contextlib.contextmanager
    def mirror(self, axis="X"):
        """Everything created inside ALSO gets a mirrored copy across the model's centre plane (X: left/right,
        Z: front/back, Y: up/down). Model one side at +X; the other side appears. Nest for 4-way symmetry."""
        self._mirrors.append(axis.upper())
        try:
            yield
        finally:
            self._mirrors.pop()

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

    @_low_guarded("a.remove", lambda part, *a, **k: [part])
    def remove(self, part):
        """drop a part (and its mirrored twins) from the build: an override replacing what kit make made (a sculpted
        skull over the photos' rough hull — assets/models/<name>.override.py; the made shape stays in the make report)"""
        hit = [o for o, _g in self.parts if o.name == part]
        if not hit:
            raise ValueError(f'remove: no part "{part}" (parts: {", ".join(o.name for o, _g in self.parts)[:200]})')
        gone = set(hit + self._copies.pop(part, []))
        self.parts = [(o, g) for o, g in self.parts if o not in gone]
        for o in gone:
            bpy.data.objects.remove(o, do_unlink=True)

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

    # ------------------------------------------------------------------ deform: bend, twist, taper, conform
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

    # ------------------------------------------------------------------ box modelling by rule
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

    # ------------------------------------------------------------------ placed masks, the mesh's own maps (rbx_mask)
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

    # ------------------------------------------------------------------ trim sheets and modules (rbx_trim)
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

    def module(self, grid, family=None):
        """THIS ASSET IS A MODULE OF A KIT (rbx_trim.module_problem): a wall, a floor tile, a corner that snaps to
        its neighbours. grid: the cell in studs - one number, or (x, y, z) with 0 for an axis left free (a wall's
        thickness). The model's box must span a whole number of cells on every gridded axis and start on the grid,
        so its origin is a grid point and its far faces lie where the next module begins (`module_grid` fails
        one that does not). The manifest and the model file carry the grid and the cells it takes.
            a.module((4, 4, 0))        # 4-stud cells across and up; its depth is its own
        family="Hall" (rbx_family; the audit's "a family of parts that snap to each other"): the build also cuts the
        model a hair inside every gridded side and keeps the cut, one raster a grid cell, in the manifest
        (module.sides), and puts an Attachment "Snap<side>_<v>_<u>" (side PX, NX, PY, NY, PZ, NZ) at every side
        cell's middle. `kit family Hall` then checks the whole family: which sides meet with no seam, which ALMOST
        meet (a seam a player sees: it fails), and writes the table the game snaps by (src/kit Modules)."""
        g = (float(grid),) * 3 if isinstance(grid, (int, float)) else tuple(float(v) for v in grid)
        if len(g) != 3 or min(g) < 0 or max(g) <= 0:
            raise ValueError(f"module: grid={grid!r} - a cell in studs: one number, or (x, y, z) with 0 for a free axis")
        self._module = g
        if family is not None:
            fam = str(family)
            if not fam.replace("_", "").isalnum():
                raise ValueError(f"module: family={family!r} - a name (letters, digits, _)")
            self._module_family = fam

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

    def open_way(self, name, start, end, width):
        """AN OPENING THAT MUST STAY OPEN (rbx_through): a bore, a sight line, a slot a strap runs through - named
        as a straight way from `start` to `end`, `width` studs across, that NOTHING may stand in.
            a.open_way("Bore", (0, 0.5, -2.1), (0, 0.5, 2.1), 0.3)      # right through the barrel, end to end
        The build looks down it (fifteen lines of sight: the middle, a ring at 0.8 of the half width, a ring at
        0.4) on the parts as modelled AND on the meshes it exports - after the join and the game version's
        reduction. A way something stops fails the build (`open_ways`) by the opening's name, what stands in it
        and where. Start and end a little OUTSIDE the model (a start inside the solid reads as stopped at the far
        wall). It proves those lines: a wire thinner than the gap between two of them can pass. A face along the
        way (a sight line laid ON a deck) stops it: lift the way clear. Faces cut away by a.cutout still count."""
        s_ = tuple(float(v) for v in self._frames[-1] @ Vector(start))
        e_ = tuple(float(v) for v in self._frames[-1] @ Vector(end))
        if not float(width) > 0:
            raise ValueError(f"open_way: width={width!r} - studs across the opening, over 0")
        rbx_through.rays(s_, e_, float(width))   # (two different points, or it says so here)
        if name in self._ways:
            raise ValueError(f'open_way: "{name}" is already an opening of this model')
        if self.design.get("repaired"):   # (a repair reads the names there ARE: one said later steers nothing)
            raise ValueError(f'open_way "{name}": say it BEFORE a.repair ({self.design["repaired"][0]["part"]} is '
                             "repaired already) - a repair leaves open only the openings named by then")
        self._ways[str(name)] = {"from": s_, "to": e_, "width": float(width)}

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

    def r6_wear(self, group, on="Torso"):
        """THIS GROUP IS AN R6 CLOTHING PIECE worn on the block `on` (Torso, LeftArm, RightArm, LeftLeg, RightLeg),
        built in the R6 rig's own frame (studs, the feet at y = 0: rbx_garment's frame; Asset(ground=False)). The
        build holds it to the game's standard (rbx_r6wear: LIMITATIONS_FIXES_V4 3D-X, the Roblox accessory specs):
        at most 4,000 triangles (r6_tris), quads (r6_quads), watertight (r6_closed), nothing nearer its block than
        0.022 studs - its faces 0.035 off (r6_clearance). rbx_r6wear.shell makes a piece to it:
            W.shell(a, "Shirt", "cloth", on="Torso", group="shirt"); a.r6_wear("shirt", on="Torso")"""
        import rbx_r6wear  # noqa: PLC0415

        rbx_r6wear.block(on)   # (an unknown block is refused here, by name)
        if not hasattr(self, "_r6_wear"):
            self._r6_wear = {}
        self._r6_wear[str(group)] = on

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

    def _part_of(self, name):
        """the part a joined face belongs to, for a rule that names parts: a copy is its part ("Name~m1"), and a
        PIECE of a broken part is that part ("Crate_p3" -> "Crate": a paint, a mask, a shading or a painted
        light said for the crate is on its pieces too)"""
        base = str(name).split("~")[0]
        return self._piece_of.get(base, base)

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

    def far(self, how="StreamingMesh"):
        """THE FAR STAND-IN (an impostor), Roblox's own: a model whose LevelOfDetail is "StreamingMesh" is drawn
        as ONE coarse mesh the engine makes itself while the model is streamed out - a far building, a tree line,
        a ship on the horizon keep their outline for almost nothing.
            a.far()                  # "StreamingMesh"
            a.far("Disabled")        # never: it vanishes when streamed out
        It goes to the manifest (`far`) and the kit's Models sets the spawned model's LevelOfDetail. It tells
        only in a place with streaming on. THE ENGINE makes the stand-in: the kit bakes no billboard of its own."""
        if how not in ("Automatic", "StreamingMesh", "Disabled"):
            raise ValueError(f'far: how={how!r} - "StreamingMesh", "Automatic" or "Disabled" (Roblox\'s own names)')
        self._far = how

    def physics(self, group="main", friction=None, elasticity=None, density=None, like=None):
        """A GROUP'S PHYSICS MATERIAL (Roblox's PhysicalProperties): how its part slides and bounces in the game.
            a.physics("tyre", friction=1.6, elasticity=0.6)      # grips, bounces
            a.physics("blade", friction=0.1)                     # slides off what it hits
            a.physics("guard", like="bronze")                    # Roblox's own Metal: 7.85, 0.4, 0.25
            a.physics("blade", like="Metal", friction=0.1)       # its Metal, but slides
        like=: a Roblox material's name (any case; iron / steel / bronze / stone / timber / cloth ... say theirs:
        rbx_physics.ALIASES) - the engine's own density, friction and elasticity for it (measured in Studio:
        rbx_physics.MATERIALS), any number given beside it wins.
        friction 0..2 (0 = ice, about 0.3 = a plain part, 2 = it grips), elasticity 0..1 (how much of a bounce
        comes back), density 0.01..100 (a spawned model's parts are massless: density tells only once the game
        makes a part heavy). What is left out takes a plain part's. The numbers go to the manifest (`physics`)
        and the kit's Models gives the spawned part its CustomPhysicalProperties. A number out of range, or a
        group the asset has not, stops the build."""
        said = {}
        if like is not None:
            import rbx_physics  # noqa: PLC0415

            real, (d0, f0, e0) = rbx_physics.like(like)
            density = d0 if density is None else density
            friction = f0 if friction is None else friction
            elasticity = e0 if elasticity is None else elasticity
            said["like"] = real
        for key, v, lo, hi in (("friction", friction, 0.0, 2.0), ("elasticity", elasticity, 0.0, 1.0),
                               ("density", density, 0.01, 100.0)):
            if v is None:
                continue
            if not isinstance(v, (int, float)) or isinstance(v, bool) or not lo <= float(v) <= hi:
                raise ValueError(f"physics: {key}={v!r} - a number from {lo:g} to {hi:g}")
            said[key] = float(v)
        if not [k for k in said if k != "like"]:
            raise ValueError("physics: say at least one of friction=, elasticity=, density= - or like=<material>")
        self._physics[str(group)] = said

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

    def reach(self, name, joints, tip, poses=None):
        """A CHAIN OF JOINTS, POSED BY WHERE ITS TIP SHOULD BE (rbx_ik: inverse kinematics): a crane's boom, an
        excavator's arm, a desk lamp, a walker's leg - joints made with a.joint, each carried by the one before.
            a.reach("Arm", ["Shoulder", "Elbow"], tip=(0, 5.3, 0), poses={"out": (3, 2.5, 0), "stowed": (0.5, 2, 0)})
        joints: the chain from its base outward (each one's parent is the group the one before it moves: checked).
        tip: the point the last joint carries, where the model is BUILT (the model's frame, studs). poses: named
        places for the tip - each is solved now (the joints' values, held to their limits), replayed through the
        kit's own joint rule, and written to the manifest (`chains`); the game can ask for any other place
        (Models.reach). Held: `reach` FAILS when a pose you named cannot be met - too far for the chain's
        length, or stopped by a limit - and says which."""
        import numpy as np  # noqa: PLC0415
        import rbx_ik  # noqa: PLC0415

        if len(self._frames) > 1 or self._mirrors or self._repeats:   # (tip and targets are the MODEL's frame)
            raise ValueError(f'reach "{name}": not inside a.frame(...) / a.mirror(...) / a.repeat(...) - its tip '
                             "and its targets are places in the model's own frame")
        by_name = {j_["name"]: j_ for j_ in self.joints.values()}
        chain, prev = [], None
        for jn in joints:
            j = by_name.get(str(jn))
            if j is None:
                raise ValueError(f'reach "{name}": no joint "{jn}" (its joints: {", ".join(sorted(by_name)) or "none"})')
            if j["kind"] not in ("hinge", "slide"):
                raise ValueError(f'reach "{name}": "{jn}" is a {j["kind"]} joint - a chain is hinges and slides')
            if prev is not None and j["parent"] != prev["group"]:
                raise ValueError(f'reach "{name}": "{jn}" is carried by the group "{j["parent"]}", not by '
                                 f'"{prev["name"]}" (its group "{prev["group"]}") - list the joints from the '
                                 "base outward, each the parent of the next")
            chain.append(j)
            prev = j
        if len(chain) < 1:
            raise ValueError(f'reach "{name}": a chain needs a joint')
        tip = tuple(float(c) for c in tip)
        solved = {}
        for pose, target in sorted((poses or {}).items()):
            target = tuple(float(c) for c in target)
            found = rbx_ik.reach(chain, tip, target)
            # replayed through the kit's OWN joint rule (rbx_mech.pose: what the schematic, the travel check and
            # the game's Motor6D use) - the solver and the rig must mean the same turn by the same number
            p = BL_FROM_RBX @ Vector(tip)                # (the kit's joint rule works in Blender's frame)
            for j, v in reversed(list(zip(chain, found["values"]))):
                p = rbx_mech.pose(j, v) @ p
            p = BL_FROM_RBX.inverted() @ p
            kit_miss = float((p - Vector(target)).length)
            found = dict(found, miss=round(max(found["miss"], kit_miss), 4))
            solved[str(pose)] = {"target": list(target), "values": dict(zip([str(n_) for n_ in joints],
                                                                         found["values"])),
                                 "miss": found["miss"],
                                 "problem": rbx_ik.problem(f"{name} / {pose}", found, target, chain, tip)}
        self._chain_follows(str(name), [str(n_) for n_ in joints])
        self._chains[str(name)] = {"joints": [str(n_) for n_ in joints], "tip": list(tip),
                                   "span": round(rbx_ik.span(chain, tip), 4), "poses": solved}

    def _chain_follows(self, name, joints):
        """a chain's joints are solved each on its own: none of them may follow, or drive, another joint of the
        chain (the solver would turn one and the couple would turn it back) - said, never solved wrong"""
        by_name = {j_["name"]: j_ for j_ in self.joints.values()}
        for jn in joints:
            f = (by_name.get(jn) or {}).get("follows")
            if f:
                raise ValueError(f'reach "{name}": "{jn}" follows "{f["joint"]}" (a.couple) - a joint of a chain is '
                                 "posed by the chain alone: take it out of the chain, or drop the couple")

    def couple(self, joint, drives, ratio=1.0, offset=0.0):
        """ONE JOINT FOLLOWS ANOTHER (a constraint): a gear turned by its neighbour, a wrist that stays level as
        the elbow bends, a second door leaf that mirrors the first, a piston that runs out as its arm lifts.
            a.couple("Wrist", drives="Elbow", ratio=-1.0)          # the wrist undoes the elbow: its hand stays level
            a.couple("GearB", drives="GearA", ratio=-2.0)          # half the teeth: twice as fast, the other way
        follower value = ratio x driver value + offset (each in its own unit: degrees or studs). Posing the
        driver in the game poses the follower (Models.pose); the manifest's joint carries `follows`. The build
        STOPS when the driver's travel would push the follower past its own limits."""
        by_name = {j_["name"]: j_ for j_ in self.joints.values()}
        f, d = by_name.get(str(joint)), by_name.get(str(drives))
        if f is None or d is None:
            raise ValueError(f'couple: no joint "{joint if f is None else drives}" (its joints: '
                             f'{", ".join(sorted(by_name)) or "none"})')
        if f.get("follows"):
            raise ValueError(f'couple: "{joint}" follows "{f["follows"]["joint"]}" already - one driver a joint')
        seen, at = {f["name"]}, d
        while at is not None:   # (walk up the drivers: none may be the follower itself - a ring of any length)
            if at["name"] in seen:
                raise ValueError(f'couple: "{joint}" following "{drives}" closes a ring of joints that drive '
                                 "each other")
            seen.add(at["name"])
            at = by_name.get((at.get("follows") or {}).get("joint"))
        for c_name, c_ in self._chains.items():   # (a chain said before this couple: the same rule)
            if f["name"] in c_["joints"]:
                raise ValueError(f'couple: "{joint}" is a joint of the chain "{c_name}" (a.reach) - a chain poses '
                                 "its own joints")
        ends = sorted(float(ratio) * v + float(offset) for v in (d["min"], d["max"]))
        if ends[0] < f["min"] - 1e-6 or ends[1] > f["max"] + 1e-6:
            raise ValueError(f'couple: over "{drives}"\'s travel ({d["min"]:g} to {d["max"]:g}) "{joint}" would '
                             f'go from {ends[0]:g} to {ends[1]:g}, past its own limits ({f["min"]:g} to '
                             f'{f["max"]:g}) - widen them, or a smaller ratio=')
        f["follows"] = {"joint": d["name"], "ratio": float(ratio), "offset": float(offset)}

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


    def collision(self, group, how):
        """THE COLLISION SHAPE of a group's mesh in the game, said on purpose. Without this call the build CHOOSES
        it from the mesh (rbx_fidelity): "box" when its box holds no empty space a stud across, "hull" when its
        convex hull holds none, "precise" when a standing character fits in a space the hull would close (a
        doorway, an arch), "default" (an approximate concave shape) for the rest. Say it only when the rule cannot
        know: a thing no player ever touches (a.collision("main", "box")).
            a.collision("arch", "precise")
        A cheap shape that closes a space a character stands in fails the build (`collision`); a dear one the
        mesh does not need warns. The choice goes to the manifest, the model file and the spawned MeshPart."""
        if str(how).lower() not in rbx_fidelity.NAMES:
            raise ValueError(f"collision: {how!r} - one of {', '.join(rbx_fidelity.NAMES)}")
        self._collision_said[str(group)] = rbx_fidelity.NAMES[str(how).lower()]

    def detail(self, group, how):
        """THE LEVEL OF DETAIL of a group's mesh in the game (Roblox's RenderFidelity), said on purpose. Without
        this call the build chooses: "automatic" (Roblox halves the triangles at 250 studs and again at 500)
        unless that would move the surface by pixels a player sees - then "precise" (never reduced).
        "performance" (reduced from close up) is only ever declared: for filler nobody looks at.
            a.detail("main", "performance")"""
        if str(how).lower() not in rbx_fidelity.RENDER:
            raise ValueError(f"detail: {how!r} - one of {', '.join(rbx_fidelity.RENDER)}")
        self._detail_said[str(group)] = rbx_fidelity.RENDER[str(how).lower()]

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

    # ------------------------------------------------------------------ placement core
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

    # ------------------------------------------------------------------ primitives (all Roblox space)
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

    # generators whose licence forbids SHOWING their output outside a territory (the Tencent Hunyuan community licences,
    # s.5(c): not in the EU, the UK, South Korea) — a public Roblox game shows it everywhere, so the owner's rule
    # (2026-10-07): their meshes go into PRIVATE assets only (never compiled into the game, never uploaded)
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

    def joint(self, name, group, kind, axis, pivot=(0, 0, 0), min=0.0, max=1.0, parent="main", explode_axis=None,
              after=None):
        """A part that MOVES: everything built with group=`group` turns into one mesh that slides along `axis`
        (kind="slide", min/max in studs) or turns about `axis` through `pivot` (kind="hinge", min/max in degrees),
        relative to its `parent` group. In game it is a Motor6D named `name` (animate it in the Animation Editor, or
        Models.pose(model, name, value)). The build checks the whole travel for collisions and draws it in the
        schematic (kit schematic <asset>).
            a.joint("Slide", "slide", "slide", axis=(0, 0, 1), max=0.3)             # slides back 0.3 studs
            a.joint("Trigger", "trigger", "hinge", axis=(1, 0, 0), pivot=(0, -0.1, -0.2), max=18)
            a.joint("Magazine", "mag", "slide", axis=(0, -1, 0), max=1.2)
            a.joint("SlideMarks", "slidemarks", "fixed", axis=(0, 0, 1), parent="slide")   # rides on the slide
        kind="fixed": a separate mesh welded to its parent (its own small texture keeps text crisp).
        after={"Lid": "max"}: a SEQUENCE — this part moves only once those joints have (a chest unlocks, THEN the
        lid opens; a launcher's housing slides forward, THEN the shell lifts out): its travel is checked with them
        posed ("max" / "min" / a value), never against the closed state it could not move in."""
        if kind not in ("slide", "hinge", "fixed"):
            raise ValueError('joint kind is "slide", "hinge" or "fixed" (welded to a moving parent: markings, sights)')
        if group == "main":
            raise ValueError("the main group is the frame everything moves against — give the moving part its own group")
        if kind != "fixed" and float(min) > float(max):   # (said, not sorted quietly by the solvers - card ver5)
            raise ValueError(f'joint "{name}": min={min} is past max={max} - give the lower limit first (the travel '
                             "from min to max along the axis: a negative min turns the other way)")
        frame = self._frames[-1]
        self.joints[group] = {
            "name": name, "group": group, "kind": kind, "parent": parent,
            "axis": [round(float(v), 5) for v in (frame.to_3x3() @ Vector(axis)).normalized()],
            "pivot": [round(float(v), 5) for v in frame @ Vector(pivot)],
            "min": float(min), "max": float(max),
            "explode_axis": list(explode_axis) if explode_axis else None,
            "after": {str(k): v for k, v in (after or {}).items()},
        }

    def cycle(self, name, keys, fps=24, marks=None, every=2, loop=False):
        """An ACTION CYCLE (kit/blender/rbx_cycle.py): the joints moving TOGETHER as the real action moves them,
        keyed on the saved .blend's timeline - the owner presses play in Blender and watches the mechanism work.
            a.cycle("Cock and fire", [(1, {"Hammer": 0, "Cylinder": 0}), (12, {"Bolt": 4}),
                                      (22, {"Hammer": "max", "Cylinder": -60}), (30, {"Hammer": 0})],
                    marks={"cock": 1, "fire": 26})
        keys: [(frame, {joint name: value | "min" | "max"})] - each joint eased between ITS OWN keys and held
        before / after them (one joint leading or lagging another is the coupling); a joint never keyed stays at
        rest. Several cycles play one after another on the timeline. The build checks every `every`-th frame with
        ALL the joints posed together - a moving group driving into another past what touched at rest is gate
        `mechanism_cycle` (an error at hero / aaa: parts that clear alone can still meet when they move together) -
        and writes the cycle to the manifest (its keys, fps) for the game. (the owner, 2026-11-10: "It's really bad
        at making hero weapons ... especially with detail and proper mechanisms")
        IN THE GAME (rbx_cycleplay, 2026-11-15): the cycle is also written as the table the game PLAYS - every
        joint's value over time, sampled from the same eased curve the build checked and thinned to the keys it
        needs - and `Models.play(model, "Cock and fire")` moves the spawned model's joints through it, its marks
        called back by name. loop=True: it plays round and round, so it must END where it BEGAN (`cycle_loop`
        fails a joint that would jump)."""
        if not keys:
            raise ValueError(f"cycle {name}: no keys")
        if any(c["name"] == str(name) for c in self.cycles):
            raise ValueError(f'cycle "{name}": this model already has a cycle of that name (the game plays it by name)')
        first_, last_ = min(int(f) for f, _v in keys), max(int(f) for f, _v in keys)
        for mark_, f_ in (marks or {}).items():   # (a mark before the first key or after the last never plays right)
            if not first_ <= int(f_) <= last_:
                raise ValueError(f'cycle "{name}": the mark "{mark_}" is at frame {f_}, outside the cycle\'s own '
                                 f"frames {first_} to {last_}")
        self.cycles.append({"name": str(name), "keys": [(int(f), dict(v)) for f, v in keys], "fps": int(fps),
                            "marks": {str(k): int(v) for k, v in (marks or {}).items()}, "every": int(every),
                            "loop": bool(loop)})

    def disassembly(self, steps, base=()):
        """How it COMES APART, in order — a field strip and a detail strip, like a manual: each step a dict
            {"name": "slide off", "parts": ["Slide", "Barrel*", ...], "move": (0, 0, -0.8)}
        or with a path of several straight moves: "path": [(0, 0, 0.03), (0, 0.15, 0)] (studs, the build's frame),
        and TURNS among them: {"turn": deg, "axis": (1, 0, 0), "pivot": (x, y, z)} — the parts rotated about a pivot
        they carry with them (a pistol's barrel tips out of its slide: muzzle held in the front ring, chamber against
        the breech face, no straight move frees it — "path": [{"turn": 12, "axis": (1, 0, 0), "pivot": muzzle},
        back_along_its_axis, down]);
        "outward": True moves each part away from the middle on x (left parts left, right parts right: grip panels,
        pins pushed out). Part names match with * (Round*). base: the parts everything comes off (a frame).
        The build checks that every step's parts come out along their path without driving into what is still
        assembled (else "Slide runs into Frame at 40% of its path"), and that every part is taken apart by the end —
        gate `disassembly` (an error at hero / aaa); a sheet of the steps (build/renders/<name>_strip.png); the
        assembly as one FBX with every part its own mesh and maps (exports/<name>_assembly.fbx), the steps in the
        manifest (studs). Declare it once the parts exist; a part added later must get its step."""
        import rbx_strip  # noqa: PLC0415

        self.strip = {"steps": [dict(st) for st in steps], "base": list(base),
                      "plan": rbx_strip.plan(steps, self._frames[-1])}

    def group_texture(self, group, size):
        """Texture size for one mesh group (default: the asset's tex) — a trigger or a spring does not need 1024."""
        self.group_tex[group] = int(size)

    def spec(self, name):
        """Build against a DESIGN SPEC: refs/<name>.spec.json, written from the references / manual BEFORE modelling.
        Its "parts" list says what each part IS, what it attaches to (must touch) and whether it is seen
        (visible: exterior | through | hidden). The build checks every one, and lists model parts the spec does not
        describe ("what is this in reality?"). The spec's "features" also check a trace (kit trace --spec).
        A small asset (or a selftest fixture) can pass the spec itself: a.spec({"parts": [...]})."""
        if isinstance(name, dict):
            self.spec_inline = name
            name = name.get("name", self.name)
        self.spec_name = name

    def clear_path(self, name, p0, p1, radius, why="open the path"):
        """Something must be able to pass from p0 to p1 (a bullet down a bore, an eye down a scope, air down a duct,
        a character through a doorway): rays along it must hit nothing. Points in the current frame (studs).
            a.clear_path("Bore", chamber_pt, muzzle_pt, radius=s(6.0), why="the barrel is a TUBE")"""
        f = self._frames[-1]
        self.clear_paths.append({"name": name, "p0": tuple(f @ Vector(p0)), "p1": tuple(f @ Vector(p1)),
                                 "radius": float(radius), "why": why})

    def trace_match(self, trace, view="side", ignore=(), bar=0.9, dont_care=(), albedo=None, regions=None, parts=None,
                    pose=None, align=None, lines=True, depth=False):
        """Measure the built silhouette against a `kit trace` outline (assets/models/<trace>.trace.json, or a path to a
        .trace.json): IoU at the
        build, a diff image (red = the reference has it, blue = the model sticks out) at build/renders/<name>_ref_<view>.png.
        `ignore`: mesh groups the trace does not show (excluded when tracing: a bipod, a scope).
        `dont_care`: boxes (u0, h0, u1, h1, design units of the trace) where the REFERENCE is unreliable - a cutout that
        left see-through vents opaque, a reflection - excluded from the IoU on both sides.
        Trace-first modelling target: IoU >= 0.9 before any detail work.
        view= side | front | back | top: one call per traced view. Each is also measured EDGE TO EDGE: where the
        model's outline and the trace's disagree, in mm with a.real_scale (else studs), per 3 x 3 window of the view
        and per region (regions=) — warning `view_gaps_<view>` ("front view: the model is 12 mm too wide at the left
        (top to bottom)"), facts.references[].gaps, the places drawn in yellow on the diff picture.
        albedo= (any traced view: side, side_left, front, back, top): the traced picture's colour with its lighting taken out (`lune run kit vision albedo
        <picture> -o <file>.npz`); with regions= (refs/<asset>.regions.json: boxes on the same picture) every build
        compares the model's colour map with it, region by region (colour_match: a warning, with how each differs).
        parts= {"<traced part>": ["<model part>", ...]}: PER PART — each part traced in the picture (kit trace
        --part-box / --part-text) against the model parts it names: their own outline (IoU >= 0.85) and edges in mm,
        `part_match_<view>` (an error at hero / aaa) with a sheet of one tile per part. The whole outline can match
        while a trigger or a barrel is wrong: this is what catches it. "<traced part>!" compares OUTLINES only (both
        sides' holes filled: a part whose openings differ on purpose); dont_care= boxes are left out of the fit too.
        pose= {"<joint name>": value | "max" | "min"}: the moving parts AS THE PICTURE SHOWS THEM (a pistol photographed
        with its hammer cocked, a rifle with its bolt open): they are moved there for this view's measurement only —
        a picture is never "fixed" by moving the model's rest pose to suit it.
        align="<traced part>" (a key of parts=): lay the model on the picture by THAT part — its box's left end and
        length, its height's middle — not by the whole outline's box, which a part that sticks out differently (a
        cocked hammer, a longer beavertail) shifts and scales for every part. Pick a big part both show whole.
        lines=False: the silhouette only — the picture is ANOTHER specimen of the kind (kit make --no-gen's found
        photos: another skull's seams and edges are not this one's), so its inside lines are never compared.
        depth=True: the RELIEF inside the view too - a recess, a step, a fuller no outline shows (his V3 list, 3D stage
        A.3): the photo's relief (MoGe-2 normals + Depth Anything 3, made once per trace: kit/vision/depth_ref.py)
        against the model's own depth from this camera; facts.references[].depth (corr, the places the picture is
        recessed and the model is not), warning depth_<view> under DEPTH_BAR, and kit fit weighs it."""
        self.reference[view] = trace if trace.endswith(".trace.json") else f"assets/models/{trace}.trace.json"
        self.ref_options[view] = {"ignore": tuple(ignore), "bar": float(bar), "dont_care": tuple(tuple(b) for b in dont_care),
                                  "albedo": albedo, "regions": regions, "pose": dict(pose or {}), "align": align,
                                  "parts": {str(k): list(v) if isinstance(v, (list, tuple)) else [v]
                                            for k, v in (parts or {}).items()},
                                  "lines": bool(lines), "depth": bool(depth)}

    def not_reference(self, trace, why):
        """a traced view (assets/models/<trace>.trace.json) that must NOT be matched — made from data found wrong (a
        scan 7% short, a perspective photo): a hero build matches every trace it has unless it is named here, and the
        reason is said in the build's checks (references_auto), never silent"""
        if not str(why or "").strip():
            raise ValueError("not_reference: say why the trace must not be matched (the build reports it)")
        self._not_refs[str(trace)] = str(why)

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

    def param(self, name, default, lo=None, hi=None):
        """A FITTABLE number — a proportion the references should decide (where the body ends, how tall a barrel is):
            split = a.param("split", 0.50, lo=0.35, hi=0.85)
        -> `default`, or the value `kit fit <asset> --write` found (<asset>.params.json beside build_<asset>.py), or a fit's
        trial value — always clamped to [lo, hi] (default: half to twice the default's size, either sign; a default of
        0 needs its own bounds). `kit fit` moves these numbers to match the asset's REFERENCES (silhouette IoU per view,
        proportions) — never the quality score. Listed in the verdict (facts.params) with their bounds."""
        d = float(default)
        if (lo is None or hi is None) and d == 0:
            raise ValueError(f'param "{name}": a default of 0 has no size to scale — give it lo= and hi=')
        lo = min(d * 0.5, d * 2.0) if lo is None else float(lo)
        hi = max(d * 0.5, d * 2.0) if hi is None else float(hi)
        if lo > hi:
            raise ValueError(f'param "{name}": lo {lo} > hi {hi}')
        v = min(max(float(self._param_values.get(name, default)), lo), hi)
        self._params[name] = {"value": v, "default": float(default), "lo": lo, "hi": hi,
                              "fitted": name in self._param_values}
        return v

    def pack(self, name=None):
        """The asset's PACK (assets/models/<name>.pack.json, `kit pack <name>`): the data every 3D module gathered, READ
        here instead of typed from memory or copied by hand between tools —
            pk = a.pack()
            pk.size("slide.length") · pk.length_mm · pk.profile("slide") · pk.extents("slide") · pk.outline() · pk.holes()
            pk.colour("slide") · pk.rough("slide") · pk.metal("slide") · pk.levels("<reference model>") · pk.draft()
        A value the pack lacks raises with the exact command that puts it there (`default=` on a size: used, and said
        UNSOURCED). Every value read is listed in the verdict (facts.pack: how many, their kinds, the unsourced ones)."""
        key = name or self.name
        if key not in self._packs:
            folder = os.path.dirname(os.path.abspath(self.script_path)) if self.script_path else None
            self._packs[key] = rbx_pack.Pack(key, REPO, folder)
        return self._packs[key]

    def maker(self, name, folder=None):
        """The piece belongs to a MAKER and carries its design language (kit design maker <Maker>:
        assets/models/makers/<Maker>.md — shape family, motif, edge rule, materials, detail share, bans; Destiny's
        foundries are the model: one maker's pieces share a language, two makers never look alike). Returns the
        language as data for the build to follow (e.g. language["radius_mm"] for its rounds); facts: maker (the rules
        this build declared). A maker doc still in draft is refused: decide the language before building to it."""
        sys.path.insert(0, os.path.join(REPO, "kit", "tools"))
        import design  # noqa: PLC0415

        path = os.path.join(folder or os.path.join(design.models_root(), "makers"), f"{name}.md")
        if not os.path.isfile(path):
            raise FileNotFoundError(f"maker {name}: no {path} — lune run kit design maker {name} --new")
        status, probs, mk = design.check_maker(path)
        if status != "ready":
            raise ValueError(f"maker {name}: its design language is a draft ({probs[0]}) — finish it first")
        lang = {k: v for k, v in mk.items() if k != "sections"}
        self.design["maker"] = lang
        return lang

    def real_scale(self, mm_per_stud):
        """Real-world scale, for the schematic's dimensions (e.g. a 204 mm pistol built 1.4 studs long: 145.7)."""
        self.mm_per_stud = float(mm_per_stud)
        self.design["mm_per_stud"] = self.mm_per_stud  # (the size_plausible gate measures in this scale)

    def section_match(self, ref, levels=(0.15, 0.3, 0.45), bar=1.0):
        """Hold the build's HORIZONTAL slices to a reference's — kit refs measure <model> (refs/<ref>.measure.json
        "levels") or a .json path: at each height (a fraction of the object's height) the biggest island must not be
        BOXIER than the reference's by more than `bar` (squareness: 2 = an ellipse, 6+ = a box with small corners),
        nor its depth / width off by more than 25%. The owner (2026-10-07): "the grip isn't squarish, it wraps around"
        — build it with cad_parts.loft_sections(from_levels(...)). Gate section_match (an error at hero / aaa).
            a.section_match("colt1911_s70", levels=(0.1, 0.2, 0.3, 0.4))"""
        path = ref if str(ref).endswith(".json") else os.path.join(REPO, "refs", f"{ref}.measure.json")
        self.design.setdefault("section_match", []).append(
            {"ref": path, "levels": [round(float(h), 2) for h in levels], "bar": float(bar)})

    def form_match(self, ref, height, rot=(0, 0, 0), bar_mm=None):
        """THE FORM-MATCH TEACHER: measure the build's surface against a REAL reference model's (a checked download,
        kit library get) placed as a.import_mesh would place it — `height` studs tall, turned by `rot`, its base on y 0
        and centred — never built, only measured: where the build has EXTRA material and where it is MISSING some, in
        mm, region by region (front-high-left ...), the worst first (facts.form_match, gate form_match: a warning
        while the worse of the two 90th percentiles is over bar_mm). A sculptor's reference: the sculpt stays its own.
            a.form_match(os.path.expanduser("~/.cache/roblox-kit/library/<uid>/model.glb"), height=217 / MM,
                         rot=(0, 180, 0), bar_mm=3.0)"""
        self.design.setdefault("form_match", []).append(
            {"path": str(ref), "height": float(height), "rot": tuple(float(v) for v in rot),
             "bar_mm": None if bar_mm is None else float(bar_mm)})

    def learned_from(self, category):
        """Hold this build to what REAL models of `category` do — the kit's knowledge from dissected references
        (kit library inspect -> kit learn: kit/learned/<category>.json). The sharp_edges gate's bar per part role
        becomes the real models' typical bevelled share (where 2+ agree), and its fix names their typical bevel size:
            a.learned_from("firearm")"""
        self.design["learned"] = str(category)

    def socket(self, name, part, pos, axis, size=None):
        """A SOCKET: a named place on a part where another part meets it (rbx_mate; his D-R04) - a magazine well's
        mouth, a rail's front stop, the seat of a hinge pin, the hole a peg goes into, on a part you built OR one
        you generated / imported (a.import_mesh): the name is what makes a shapeless piece's place usable.
            a.socket("Well", "Body", (0, 1.0, 0), axis=(0, 1, 0), size=0.5)     # on Body's top, facing up
        pos: the place (the model's frame); axis: the direction it faces OUT of its part; size: how far across the
        hole or the pin is (needed for a mate's fit=; left out, the build MEASURES it where the part is a hole or a
        pin there - a generated piece's socket gets its size from its own surface; given, a size the part does
        not measure is said: `socket_size`). Say it at the top level of the script, from the SAME numbers
        as the part (h = 1.0 ... a.box(..., (2, h, 2), ...) ... a.socket(..., (0, h, 0), ...)). Then:
          a.at("Well")  - its place, to put the part that meets it: pos=a.at("Well"), pivot=a.at("Hinge");
          a.mate(...)   - two sockets that must meet;
          in the game   - an Attachment of that name on the model's Root, as an a.anchor is (its place only).
        Held (`mates`): a socket that is no longer ON its part's surface - the part changed, the socket did not -
        fails the build by its name."""
        import rbx_mate  # noqa: PLC0415

        name, part = str(name), str(part)
        if len(self._frames) > 1 or self._mirrors or self._repeats:
            raise ValueError(f'socket "{name}": not inside a.frame(...) / a.mirror(...) / a.repeat(...) - its place '
                             "is in the model's own frame")
        if name in self.sockets or name in self.anchors:
            raise ValueError(f'socket: "{name}" is already a socket or an anchor of this model')
        if not any(o.name == part for o, _g in self.parts + self._floater_parts):
            raise ValueError(f'socket "{name}": no part "{part}" (make the part first)')
        if size is not None and not float(size) > 0:
            raise ValueError(f'socket "{name}": size={size!r} - studs across, over 0')
        self.sockets[name] = {"part": part, "pos": tuple(round(float(v), 5) for v in pos),
                              "axis": tuple(round(c, 6) for c in rbx_mate.unit(axis)),
                              "size": None if size is None else float(size)}
        self.anchors[name] = tuple(round(float(v), 4) for v in pos)
        return name

    def at(self, socket, out=0.0):
        """a socket's place (the model's frame), `out` studs along the way it faces -> (x, y, z): where the part
        that meets it goes - pos=a.at("Well"), pos=a.at("RailFront", out=0.2), pivot=a.at("Hinge"). The part then
        FOLLOWS the socket when the numbers behind it change."""
        if socket not in self.sockets:
            raise ValueError(f'at: no socket "{socket}" (a.socket first; there are: '
                             f'{", ".join(sorted(self.sockets)) or "none"})')
        s_ = self.sockets[socket]
        return tuple(round(p_ + a_ * float(out), 5) for p_, a_ in zip(s_["pos"], s_["axis"]))

    def mate(self, name, plug, socket, how="seat", fit=None):
        """A MATE: two sockets that must meet (rbx_mate; his D-R04: "mate / clearance relationships; changing a
        dimension should ... report incompatible constraints").
            a.mate("Peg in Well", "PegFoot", "Well", fit=(0.01, 0.05))
        how="seat": the two at one place, facing each other (a foot on its seat, a lid on its rim);
        how="slide": the plug's place anywhere on the socket's LINE, the two directions along one line (a magazine
        in its well, a pin in its bore, a rail). fit=(least, most): the clearance each side between the plug's
        size and the socket's, studs. Held (`mates`): a mate that no longer holds fails the build with what is
        off and by how much - one part moved or resized and the other not."""
        import rbx_mate  # noqa: PLC0415

        for s_ in (plug, socket):
            if s_ not in self.sockets:
                raise ValueError(f'mate "{name}": no socket "{s_}" (a.socket first)')
        if plug == socket or self.sockets[plug]["part"] == self.sockets[socket]["part"]:
            raise ValueError(f'mate "{name}": a mate is between sockets on two different parts')
        if how not in rbx_mate.HOWS:
            raise ValueError(f"mate: how={how!r} - one of {', '.join(rbx_mate.HOWS)}")
        if fit is not None and not (len(tuple(fit)) == 2 and 0 <= float(fit[0]) <= float(fit[1])):
            raise ValueError(f"mate: fit={fit!r} - (least, most) clearance each side in studs, least first")
        if any(m_["name"] == str(name) for m_ in self._mates):
            raise ValueError(f'mate: "{name}" is said twice')
        self._mates.append({"name": str(name), "plug": plug, "socket": socket, "how": how,
                            "fit": None if fit is None else [float(fit[0]), float(fit[1])]})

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

    def protect(self, name, pos, radius, within=None, hold=True):
        """A PLACE THE GAME VERSION MUST KEEP (rbx_optimize; his D-R08: "Protect important features and moving
        interfaces"): a sight's notch, a rail's lip, a boss a pin seats on, the edge a hand rests against - a small
        thing that reads large, which a reduction to a triangle budget is first to flatten.
            a.protect("Notch", (0, 1.2, -0.8), 0.15)
        pos: the place (the model's frame); radius: studs round it. kit optimize's decimator then spares the points
        inside it until last, and the build MEASURES there: `protected` fails when the game surface lies further
        off the model than `within` studs (default: a tenth of the radius, 0.005 at least - give `within` for a
        fine thing: half its depth). Every a.socket is protected the same way
        (its size across, 0.1 studs at least). hold=False only measures (the decimator is not steered): for
        finding out what a budget does to a place. NOT spared by a retopology (--retopo rebuilds the whole
        surface): the place is still measured, and fails if it was lost."""
        name = str(name)
        if len(self._frames) > 1 or self._mirrors or self._repeats:
            raise ValueError(f'protect "{name}": not inside a.frame(...) / a.mirror(...) / a.repeat(...) - its '
                             "place is in the model's own frame")
        if not float(radius) > 0:
            raise ValueError(f'protect "{name}": radius={radius!r} - studs round the place, over 0')
        if name in self._protected:
            raise ValueError(f'protect: "{name}" is already a protected place of this model')
        if within is not None and not float(within) > 0:
            raise ValueError(f'protect "{name}": within={within!r} - studs the game surface may lie off, over 0')
        self._protected[name] = {"pos": tuple(float(v) for v in pos), "radius": float(radius), "hold": bool(hold),
                                 "within": None if within is None else float(within)}

    def _protect_places(self):
        """every protected place: the named ones, and each socket -> [(name, pos, radius, hold)]"""
        rows = [(n_, p_["pos"], p_["radius"], p_["hold"]) for n_, p_ in sorted(self._protected.items())]
        rows += [(n_, s_["pos"], max(0.1, 0.75 * float(s_["size"] or 0.0)), True) for n_, s_ in sorted(self.sockets.items())
                 if n_ not in self._protected]
        return rows

    def cite(self, name, value, axis=None, of=None, trust="medium"):
        """A REFERENCE'S OWN STATEMENT about the model's overall size, cited in the script (rbx_agree; his D-R01):
            a.cite("maker's drawing", 1000, axis="length", trust="high")      # a size, in millimetres
            a.cite("side photo", 0.25, of=("height", "length"))               # a proportion: height over length
        axis / of: "length" (along the model's Z: the way a side view sees across - a weapon's barrel), "height"
        (Y), "width" (X: the way the front view sees across). trust: "high" (the maker, a drawing, a measurement:
        held to 2%), "medium" (5%), "low" (10%); a proportion read off a picture "medium" is held to 4%. Every
        such statement - these, the pack's sourced sizes and each traced side / front view's own proportion - is
        solved TOGETHER by the build: `reference_agree` FAILS when one of them does not fit what the others say
        (each is held out and predicted from the rest), naming it and by how much; `reference_fit` says where the
        BUILT model leaves what they agree on. The script's own Asset(size=) is not a reference: it is the aim."""
        import rbx_agree  # noqa: PLC0415

        name = str(name)
        if any(c_["name"] == name for c_ in self._claims):
            raise ValueError(f'cite: "{name}" is cited twice')
        if (axis is None) == (of is None):
            raise ValueError("cite: axis= for a size in millimetres, or of=(one, other) for a proportion")
        if trust not in ("high", "medium", "low"):
            raise ValueError(f'cite "{name}": trust={trust!r} - "high", "medium" or "low"')
        if axis is not None:
            self._claims.append(rbx_agree.size(name, axis, value, trust))
        else:
            if len(tuple(of)) != 2:
                raise ValueError(f"cite: of={of!r} - two axes: (the one, over the other)")
            self._claims.append(rbx_agree.ratio(name, of[0], of[1], value, "trace" if trust == "medium" else trust))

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

    def anchor(self, name, pos):
        """A named point the GAME needs (muzzle tip, eye/sight line, hit point, seat): in game it is an Attachment
        named `name` on the spawned model's Root, so code reads it instead of hard-coding offsets.
            a.anchor("Muzzle", (0, 0.1, -3.2))   # then: model.Root.Muzzle.WorldPosition"""
        if name in self.sockets:
            raise ValueError(f'anchor: "{name}" is a socket of this model already (a socket IS an anchor in the game)')
        self.anchors[name] = tuple(round(float(v), 4) for v in self._frames[-1] @ Vector(pos))

    # ------------------------------------------------------------------ stated intentions (checked by numbers)
    def expect(self, name, **rules):
        """State what must be true; the build MEASURES it and fails with the exact distance it is off.
            a.expect("Guard", touches="Blade", below="Blade", above="Grip")
            a.expect("Blade", size={"y": (3.2, 3.8)}, at={"x": (-0.05, 0.05)})
            a.expect("Scope", gap=("Body", 0.0, 0.05), in_front_of="Grip")
        relations: touches, gap=(other, min, max), above, below, left_of, right_of, in_front_of (-Z), behind,
        size={axis: (min, max)}, at={axis: (min, max)} (centre). Roblox space, studs."""
        self.expects.append((name, rules))

    # ------------------------------------------------------------------ boolean cuts
    @_low_guarded("a.cut", lambda target, cutter, *a, **k: [target, cutter])
    def cut(self, target, cutter, through=False):
        """Carve `cutter` (a primitive you just made) out of part `target` (a name, or a list of names), then
        delete the cutter. The walls of the cut take the CUTTER's material — cut with a dark material for
        recesses, vents, panel lines, barrels, windows. Mirrored parts/cutters are cut on both sides.
            a.cut("Body", a.box("Vent", (0.1, 0.6, 1.2), (0.8, 1, 0), "dark"))
        A cut that splits a part in two is named in the critique (a groove deeper than the board, a slot across a bar);
        through=True says the split is the design (a split clamp ring, a hinge knuckle) and silences it."""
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

    # ------------------------------------------------------------------ build
    def _lap(self, key, t0):
        """add the seconds since t0 to timing[key] -> now (chain them: t = self._lap("stage", t))"""
        now = time.time()
        self._timing[key] = round(self._timing.get(key, 0.0) + now - t0, 2)
        return now

    def _select_only(self, obj):
        bpy.ops.object.select_all(action="DESELECT")
        obj.select_set(True)
        bpy.context.view_layer.objects.active = obj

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

    def _unwrap(self, obj, group=None):
        self._select_only(obj)
        uvs = obj.data.uv_layers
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

    # ------------------------------------------------------------------ preview sheet


_COUNTED_CALLS = ("stamp", "ornament", "cast", "scatter_relief", "mirror", "tube", "loft", "cad", "cage", "import_mesh")


def _count_calls(cls, names):
    """each use of these builder calls is counted on the asset (Asset._calls): the methods lock holds a build to
    the calls its plan names, from the build's own record"""
    import functools  # noqa: PLC0415

    def counted(name, fn):
        @functools.wraps(fn)
        def inner(self, *args, **kwargs):
            self._calls[name] = self._calls.get(name, 0) + 1
            return fn(self, *args, **kwargs)
        return inner

    for name in names:
        setattr(cls, name, counted(name, getattr(cls, name)))


_count_calls(Asset, _COUNTED_CALLS)
