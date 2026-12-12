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
import rbx_primitives  # noqa: E402
from rbx_primitives import PrimitivesMixin  # noqa: E402, F401
import rbx_matops  # noqa: E402
from rbx_matops import MaterialOpsMixin  # noqa: E402, F401
import rbx_surface_ops  # noqa: E402
from rbx_surface_ops import SurfaceOpsMixin  # noqa: E402, F401
import rbx_build_pipeline  # noqa: E402
from rbx_build_pipeline import BuildPipelineMixin  # noqa: E402, F401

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


class Asset(
    rbx_primitives.PrimitivesMixin,
    rbx_matops.MaterialOpsMixin,
    rbx_surface_ops.SurfaceOpsMixin,
    rbx_build_pipeline.BuildPipelineMixin,
    rbx_cad_bridge.CadBridgeMixin,
    rbx_bake.BakeMixin,
    rbx_export.ExportMixin,
    rbx_v4_api.V4AuthoringMixin,
):
    CONTACT_KINDS = rbx_matops.CONTACT_KINDS
    PRIVATE_ONLY_ENGINES = rbx_surface_ops.PRIVATE_ONLY_ENGINES
    GEN_QUAD_BAR = rbx_build_pipeline.GEN_QUAD_BAR
    GEN_TOPO_MIN = rbx_build_pipeline.GEN_TOPO_MIN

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
        clean_cad_topo: bool | None = None,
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
        if clean_cad_topo is None:
            env_ct = os.environ.get("PARALLAX_CLEAN_CAD_TOPO", "").strip().lower()
            self.clean_cad_topo = env_ct in ("1", "true", "yes", "on")
        else:
            self.clean_cad_topo = bool(clean_cad_topo)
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

    def _part_of(self, name):
        """the part a joined face belongs to, for a rule that names parts: a copy is its part ("Name~m1"), and a
        PIECE of a broken part is that part ("Crate_p3" -> "Crate": a paint, a mask, a shading or a painted
        light said for the crate is on its pieces too)"""
        base = str(name).split("~")[0]
        return self._piece_of.get(base, base)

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

    def anchor(self, name, pos):
        """A named point the GAME needs (muzzle tip, eye/sight line, hit point, seat): in game it is an Attachment
        named `name` on the spawned model's Root, so code reads it instead of hard-coding offsets.
            a.anchor("Muzzle", (0, 0.1, -3.2))   # then: model.Root.Muzzle.WorldPosition"""
        if name in self.sockets:
            raise ValueError(f'anchor: "{name}" is a socket of this model already (a socket IS an anchor in the game)')
        self.anchors[name] = tuple(round(float(v), 4) for v in self._frames[-1] @ Vector(pos))

    def expect(self, name, **rules):
        """State what must be true; the build MEASURES it and fails with the exact distance it is off.
            a.expect("Guard", touches="Blade", below="Blade", above="Grip")
            a.expect("Blade", size={"y": (3.2, 3.8)}, at={"x": (-0.05, 0.05)})
            a.expect("Scope", gap=("Body", 0.0, 0.05), in_front_of="Grip")
        relations: touches, gap=(other, min, max), above, below, left_of, right_of, in_front_of (-Z), behind,
        size={axis: (min, max)}, at={axis: (min, max)} (centre). Roblox space, studs."""
        self.expects.append((name, rules))

    def material(
        self,
        name,
        color,
        metal=0.0,
        rough=0.6,
        wear=None,
        alpha=1.0,
        emit=0.0,
        chip=None,
        under=None,
        grime=None,
        pattern=None,
        pattern_scale=1.0,
        scan=None,
        scan_m=None,
        relief=None,
        scan_mix=1.0,
        pbr=True,
        satin=False,
        pattern_mm=None,
        burnish=None,
        smudge=None,
        pattern_depth=1.0,
        burnish_mm=None,
        rub=None,
        life=None,
        finish=None,
        vary=0.0,
        grain=None,
        grime_tone="dirt",
        scan_grain=None,
        scan_color=None,
        dust=None,
        layers=None,
        pattern_axis=None,
        relief_cap=None,
    ):
        """PBR material wrapper applying organic wood scan relief calibration (rbx_materials.calibrate_scan_relief)."""
        eff_relief = relief
        if scan is not None:
            eff_relief = rbx_materials.calibrate_scan_relief(
                scan, scan_mix=scan_mix, relief=relief, relief_cap=relief_cap
            )
        mat = super().material(
            name,
            color,
            metal=metal,
            rough=rough,
            wear=wear,
            alpha=alpha,
            emit=emit,
            chip=chip,
            under=under,
            grime=grime,
            pattern=pattern,
            pattern_scale=pattern_scale,
            scan=scan,
            scan_m=scan_m,
            relief=eff_relief,
            scan_mix=scan_mix,
            pbr=pbr,
            satin=satin,
            pattern_mm=pattern_mm,
            burnish=burnish,
            smudge=smudge,
            pattern_depth=pattern_depth,
            burnish_mm=burnish_mm,
            rub=rub,
            life=life,
            finish=finish,
            vary=vary,
            grain=grain,
            grime_tone=grime_tone,
            scan_grain=scan_grain,
            scan_color=scan_color,
            dust=dust,
            layers=layers,
            pattern_axis=pattern_axis,
        )
        if scan is not None and name in self.mats:
            self.mats[name]["relief"] = float(eff_relief)
        return mat

    def _lap(self, key, t0):
        """add the seconds since t0 to timing[key] -> now (chain them: t = self._lap("stage", t))"""
        now = time.time()
        self._timing[key] = round(self._timing.get(key, 0.0) + now - t0, 2)
        return now

    def _select_only(self, obj):
        bpy.ops.object.select_all(action="DESELECT")
        obj.select_set(True)
        bpy.context.view_layer.objects.active = obj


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
