"""rbx_core.py — Shared constants, transforms, scene/view utilities, mesh repair, and procedural material helpers for rbx.

Extracted from kit/blender/rbx.py for clean modularity while keeping 100% API compatibility
via re-exports in rbx.py. Safe to import in both Blender 5.2 and standalone Python 3.11.
"""

import contextlib
import json
import math
import os
import re
import sys
import time
import zlib

try:
    import bmesh
    import bpy
    from mathutils import Matrix, Vector
    HAS_BPY = True
except ImportError:
    bmesh = None
    bpy = None
    Matrix = None
    Vector = None
    HAS_BPY = False

_HERE = os.path.dirname(os.path.abspath(__file__))
if _HERE not in sys.path:
    sys.path.insert(0, _HERE)

import rbx_materials  # noqa: E402
import rbx_pbr  # noqa: E402
import rbx_score  # noqa: E402
import rbx_scans  # noqa: E402
import rbx_sizes  # noqa: E402
import rbx_stamps  # noqa: E402
import rbx_wear  # noqa: E402
import rbx_layers  # noqa: E402
import rbx_repeat  # noqa: E402
import rbx_deform  # noqa: E402
import rbx_sweep  # noqa: E402
import rbx_strew  # noqa: E402
import rbx_repair  # noqa: E402
import rbx_uvcheck  # noqa: E402
import rbx_cutout  # noqa: E402
import rbx_fidelity  # noqa: E402
import rbx_seams  # noqa: E402
import rbx_through  # noqa: E402
import rbx_conventions  # noqa: E402
import rbx_cycleplay  # noqa: E402
import rbx_trim  # noqa: E402
import rbx_fracture  # noqa: E402
import rbx_mask  # noqa: E402
import rbx_paint  # noqa: E402
import rbx_plan  # noqa: E402
import rbx_pack  # noqa: E402
import rbx_judgeviews  # noqa: E402
import rbx_project  # noqa: E402
import rbx_profile  # noqa: E402
import rbx_looks  # noqa: E402
import unit_scale  # noqa: E402
from unit_scale import (  # noqa: E402, F401
    detect_blender_unit_scale,
    mm_to_units,
    resolve_mm_per_unit,
    units_to_mm,
)

if HAS_BPY:
    import rbx_critic  # noqa: E402
    import rbx_mech  # noqa: E402
    import rbx_poly  # noqa: E402
    import rbx_precision  # noqa: E402
    import rbx_quality  # noqa: E402
    import rbx_subd  # noqa: E402
    import rbx_validate  # noqa: E402
else:
    rbx_critic = None
    rbx_mech = None
    rbx_poly = None
    rbx_precision = None
    rbx_quality = None
    rbx_subd = None
    rbx_validate = None

REPO = os.path.abspath(os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", ".."))
# MEASURED materials (physicallybased.info, CC0): a.material("brass", **rbx.real("Brass"), wear=0.3) — albedo,
# metalness and roughness of the real substance (`lune run kit materials [query]` lists them)
real = rbx_materials.real
# FINISHES (rbx_pbr): the right values for what a model asks for most — a.material("frame",
# **rbx.finish("gunmetal_parkerized"), wear=0.3); a dark gun finish is a COATING (metal 0), never a dark metal
finish = rbx_pbr.finish
# LOOKS (rbx_looks, kit/materials/looks.json): a real surface's whole recipe — a.material("stock",
# **rbx.look("walnut_wood"), life="used"); rbx_looks.looks() lists them with their sources
look = rbx_looks.look
# A MATERIAL'S OWN LAYERS (rbx_layers): what lies on a surface as a named stack, each layer with its mask source -
# a.material("paint", ..., layers=[rbx.layer("rust", where="chipped", amount=0.8), rbx.layer("soot", where="low")]);
# rbx_layers.KINDS are the named ones (tones measured off the kit's scans), rbx_layers.SOURCES where one may lie
layer = rbx_layers.layer
# OUTLINES (rbx_profile): clip / span / edge / simplify a traced outline, smooth a run of it, sweep a measured
# section through its keys (catmull), cut a U-trough — g = rbx.profile; g.clip_h(trace, lo, hi) (also `profile` in a.cad code)
profile = rbx_profile
# SCULPT SHAPES (rbx_sculpt): the nodes a.sculpt's add / carve / keep / where= take — rbx.sculpt_shapes.Ball((0, 50, 0), 20)
import rbx_sculpt as sculpt_shapes  # noqa: E402


def learned(category, metric, group="all", stat="typical"):
    """what REAL models of a category do, learned from dissected references (kit library inspect -> kit learn):
    rbx.learned("firearm", "bevel_size_mm", "role:slide") -> the typical value, stat="low" / "high" its range; None
    when nothing is known yet (`lune run kit learned show firearm` lists every metric and group)"""
    refs = os.path.join(REPO, "kit", "refs")
    if refs not in sys.path:
        sys.path.insert(0, refs)
    import learn  # noqa: PLC0415

    return learn.learned(category, metric, group, stat)


BUILD = os.path.join(REPO, os.environ.get("KIT_BUILD", "build"))
EXPORTS = os.path.join(BUILD, "models")
# the GAME version (kit optimize) is blocked only by what decides whether it can ship: Roblox's limits, the budget, the
# loss and the fidelity to its master. Every other check still runs and is reported as a warning — judged on the master
# (open_ways: a named opening the REDUCTION closed is the game version's own fault - its master never sees it)
GAME_GATES = ("tris", "manifold", "uv", "texture_size", "size_studs", "materials", "optimize_loss", "game_fidelity",
              "open_ways", "protected")   # (protected: a place the REDUCTION did not keep, the same way)
GAME_NOTE = "design check — judged on the master"
# the checks of the WHOLE model: a shape round of some parts (--only) says them as warnings - one part is not the
# model's size, has no traced outline of its own, and has nothing to touch or move against
ONLY_WHOLE = ("size_vs_target", "stage", "floating", "disconnected", "contacts", "mechanism", "reach", "reach_clear",
              "cycle", "travel", "silhouette", "reference", "hero_features", "proportions")
# a group laid into a trim sheet (a.trim) has no baked layout of its own: these checks of one do not apply to it
TRIM_SKIP = ("uv", "uv_overlap", "uv_stretch", "texel_density_spread", "uv_coverage", "seams", "texel_bar")
TEXTURES = os.path.join(EXPORTS, "textures")
AO_TRUSTED_MEDIAN = 0.3  # (an occlusion map whose median over the part reads under this is a broken bake: not applied)
UV_PAD_PX = 4.0         # the pad round each UV island, in texels of its map (bleed-safe through Roblox's mips)
UV_COVERAGE_MIN = 0.25  # an atlas whose faces cover less of its map than this wastes the texture (uv_coverage gate)
# PACKED BY SHAPE (rbx_uvpack, 2026-11-12): the automatic UVs' islands placed by their real shape, the small ones in
# the holes the big ones leave. It replaces Blender's layout only where it covers more of the map:
UV_PACK_GAIN = 1.03       # ... by at least this factor (under it the two are the same and Blender's is kept)
UV_PACK_OVER_BOXES = 1.005  # ... or, where Blender only packed by BOXES first (the default unwrap), by any gain at
#                           all (the layout is at least as good: a tile's two squares pack 1.6% fuller on the kit's
#                           grid). The summary only SAYS "packed by shape" for a gain of UV_PACK_GAIN: a percent is
#                           no news
UV_PACK_PLAIN = 64        # a group of this many islands or fewer that the kit's packer cannot pack fuller than Blender's
#                           boxes is a few plain rectangles: left. A LARGER one goes to Blender's packer by exact shape
#                           (thousands of islands on a small map: its boxes cover half of what its exact shapes do)
UV_PACK_ENOUGH = 0.80     # ... never tried where Blender's already covers this much (the pads leave little more)
UV_PACK_ISLANDS = 12000   # ... never tried on a group with more islands than this
UV_PACK_SECONDS = 60.0    # ... nor searched for longer than this (the best layout found so far is used)
# THE PASSES KEPT (2026-11-12; reference/14): a group's Cycles passes (colour, the packed one-number channels, normal,
# occlusion) are kept beside its bake cache with the UVs they were baked on (bakecache/<obj>.passes.npz). A build
# that changes only HOW MUCH wear, dirt and dust a material asks for (RELAYER_KEYS: numbers the passes do not hold)
# puts those UVs back, reads the passes off the file and runs only the numpy layering again - no unwrap, no Cycles.
# A pass the file lacks (a layer turned on for the first time) is baked and added. KIT_RELAYER=0 turns it off.
RELAYER_KEYS = ("wear", "chip", "grime", "grime_tone", "dust", "burnish", "burnish_mm", "rub", "smudge", "vary",
                "life", "layers")
# ... and the channels that are ONE such number per material: never baked - each is the materials' numbers weighted
# by how much of a texel each material covers (one "matcov_<i>" channel a material, three to a pass). Only for a
# group of RELAYER_MATS materials or fewer (more would be more passes than the numbers ever were): a larger group
# bakes its numbers as before and keeps no passes
ID_CHANNELS = ("chipmask", "grimemask", "burnishmask", "smudgemask", "rubmask", "dustmask", "stainmask", "varymask",
               "dustlayer", "wearmask", "wearrough")
# (a.material(wear=) is two of them: its mottle is laid on the passes by rbx_wear.mottle - it was a colour ramp and
# a map range in the material's nodes, baked into the colour pass, so a changed wear - and a changed life word,
# which sets it - baked everything again)
RELAYER_MATS = 18    # (123 built models: a median 3 materials a model, 2 of them over 18)
RAW_SPARE = 6        # passes a group's kept record carries that its last build did not read (a few MB each at 4096)
# the HIGH AND LOW route (Asset(low=...), the 3D crafts plan S1): the low is the same CAD code, no fillets, tessellated
# to LOW_SILHOUETTE_MM from its true surface and at most LOW_ANGLE degrees a facet (a 467 mm rim: 48 sides, 0.5 mm off;
# a 14 mm hole: 18) — its silhouette p95 is checked against the high at the same line; LOW_BUDGET: its triangles
LOW_SILHOUETTE_MM = 0.5
LOW_ANGLE = 20.0
LOW_BUDGET = {"prop": 5500, "hero": 9000, "aaa": 16000}
HIGH_TOL_MM, HIGH_ANGLE = 0.1, 6.0   # the high-and-low route's HIGH is only ever a bake source: meshed this fine at
                                     # least (the builder's tol/angle were for a game mesh) - its long fillet triangles
                                     # shaded the rim's bore ring wavy and the bake copied it (rework 6ebz)
LOW_FLAT_MM = 0.35  # a part whose low lies within this of its high everywhere (its rounds are geometry: mid-poly) and has
                    # no floater detail bakes from its OWN surface - a flat normal map: on the rim's polished lip the
                    # high's near-flat corrections only showed as lines along the UV seams (rework 6ebz)
LOW_CAGE_FLOOR_MM = 1.0   # the high-and-low route's bake cage floor (kit optimize keeps rbx_transfer's 2 mm)
LOW_NORMAL_Z_MIN = 0.3    # the high-and-low route's normal map: a texel tilted past ~72 degrees (tangent z under 0.3) is
                          # no detail but a ray that fell past the low's edge - a turned hole's polygon overhangs the
                          # high's round hole, and rays there drop in and land on its wall (the rim's valve hole: one
                          # texel z 0.04, a glint; 245 round the lug holes). Each takes its neighbours' mean (6ebz)
LOW_ROUND_MIN_MM = 0.8    # a fillet under this stays baked on the low - no mesh rounds, no finer facets for it: a
                          # 0.2 mm screw round as 3 mesh segments is slivers, and its facets at 0.03 mm a triangle bill
LOW_ROUND_STEP_DEG = 32.0  # a low mesh round's segments each turn at most this (under the low's 35-degree smoothing)
LOW_FLAT_EDGE_DEG = 12.0  # a flat-baked part's every hard low edge must be hard on its high too: the high's normal there
                          # within this of one of the edge's faces (a sharp low corner the high rounds keeps its map)
LOW_CAGE_CAP_MM = 2.5     # the cage reaches past the widest gap up to this: one feature the low leaves out on purpose
                          # (a 10 mm hole) must not start every ray deep inside the part (the review of rework 6ebz)
LOW_ROUND_SEGMENTS = 3  # the high-and-low route's low: a filleted part's rounds as this many real segments (mid-poly,
                        # 30 degrees each on a right angle: shaded smooth by their own normals - rework 6ebz)
LOW_ROUND_SHARE = 6.0   # a filleted part's low lies within its fillet / this of the true surface: coarser, the baked
                        # round's band wobbles with every facet (the rim hub's 18-sided bore, 0.49 mm off a 1.5 mm round)
STAMP_CAVITY_MM = 0.8   # a.stamp: this much recess (mm) is a full cavity in the colour map...
STAMP_CAVITY_DARK = 0.6  # ...darkened this much (a vent's slot, a grille's hole, a panel line read like AO)
CHART_FACES = 5000  # an imported mesh denser than this gets UV charts by its form (rbx_uvcharts), not a smart projection
BAKE_CACHE = os.path.join(EXPORTS, "bakecache")  # <group object>.json: exactly what its maps were baked from
RENDERS = os.path.join(BUILD, "renders")

# Roblox (x, y, z) -> Blender (x, -z, y). The FBX exporter's default axes (forward -Z, up Y) undo this, and
# UPLOAD_TURN cancels the half turn Roblox's mesh import adds, so an uploaded mesh lands in Roblox space 1:1
# (1 Blender unit = 1 stud). Verified by uploading build_calibration.py's mesh and reading its vertices back.
if Matrix is not None:
    BL_FROM_RBX = Matrix(((1, 0, 0, 0), (0, 0, -1, 0), (0, 1, 0, 0), (0, 0, 0, 1)))
    # Roblox Y is Blender Z: a half turn about it, applied to every exported mesh (see Asset._export)
    UPLOAD_TURN = Matrix.Rotation(math.pi, 4, "Z")
else:
    BL_FROM_RBX = None
    UPLOAD_TURN = None

SHEET_LAYOUT = (
    "top row: HERO close-up (Cycles, real lighting + the baked maps: judge surface quality here) | 3/4 back-right "
    "(labelled parts) | SCALE beside an R6 character (5 studs); bottom row (orthographic, no perspective): "
    "front | right side (front points right) | top (front points down)"
)

# create_cone builds along local Z; these turn a +Y-running shape to run along the requested axis.
if Matrix is not None:
    _Z_TO_Y = Matrix.Rotation(math.radians(-90), 4, "X")
    _Y_TO_AXIS = {
        "Y": Matrix.Identity(4),
        "X": Matrix.Rotation(math.radians(-90), 4, "Z"),
        "Z": Matrix.Rotation(math.radians(90), 4, "X"),
    }
else:
    _Z_TO_Y = None
    _Y_TO_AXIS = {}


GEO_SKIP = {"materials", "uv", "texture_size", "texture_pow2", "texture_roblox"}  # need the bake: full builds only


def _args():
    return set(sys.argv[sys.argv.index("--") + 1 :]) if "--" in sys.argv else set()


def _optimizing_built_master(name):
    """`kit optimize <name>` (--optimize) of a master whose build exists (build/models/<name>.manifest.json, stage
    master) -> True"""
    if "--optimize" not in _args():
        return False
    try:
        with open(os.path.join(EXPORTS, f"{name}.manifest.json"), encoding="utf-8") as fh:
            return json.load(fh).get("stage") == "master"
    except (OSError, ValueError, AttributeError):
        return False


def _build_script():
    """the build_*.py being run (sys.argv first: the worker and kit asset pass it), else the Asset's caller"""
    script = next((x for x in sys.argv if x.endswith(".py") and os.path.basename(x).startswith("build_")), None)
    return script if script and os.path.isfile(script) else _caller_script()


def _png_side(path):
    """a PNG file's larger side in pixels, read off its header - None when it is no PNG or cannot be read"""
    import struct  # noqa: PLC0415

    try:
        with open(path, "rb") as fh:
            head = fh.read(24)
    except OSError:
        return None
    if len(head) < 24 or head[:8] != b"\x89PNG\r\n\x1a\n":
        return None
    return max(struct.unpack(">II", head[16:24]))


def _made_by_kit_make(script):
    """kit make writes 'MADE BY kit make' on the first line of the script it makes"""
    try:
        with open(script, encoding="utf-8") as fh:
            return "MADE BY kit make" in fh.readline()
    except (OSError, TypeError, UnicodeDecodeError):
        return False


def _grandfathered(name, script):
    """the owner's 7+ / keep piece whose build script is byte for byte the one he judged (board/grandfathered.json:
    asset + sha1) -> its entry, else None. Any edit changes the sha1: the piece then builds at its tier, every check"""
    import hashlib  # noqa: PLC0415

    try:
        with open(os.path.join(REPO, "board", "grandfathered.json"), encoding="utf-8") as fh:
            pieces = json.load(fh).get("pieces") or []
        with open(script, "rb") as fh:
            sha = hashlib.sha1(fh.read()).hexdigest()
    except (OSError, ValueError, TypeError, AttributeError):
        return None
    return next((g for g in pieces if g.get("asset") == name and g.get("sha1") == sha), None)


def _brief_tier(name, script):
    """(tier, where it came from) for a script that names no quality=: the brief's quality answer (<name>.brief.md
    beside the script: '- quality: hero ...', the tier kit plan's clock runs on) when it says hero / aaa, else prop
    (prop and complex build at the prop gates)"""
    path = rbx_plan.brief_path(name, script, REPO)
    try:
        brief = rbx_plan.load_brief(path, REPO)
    except (OSError, ValueError, UnicodeDecodeError):
        brief = None
    said = str(((brief or {}).get("answers") or {}).get("quality") or "").lower()
    m = re.search(r"\b(prop|complex|hero|aaa)\b", said)
    if m and m.group(1) in ("hero", "aaa"):
        return m.group(1), f"its brief ({brief['path']}: quality {m.group(1)})"
    return "prop", (f"its brief ({brief['path']}: quality {m.group(1)})" if m and brief else "the default (no brief tier)")


_DEVICE = None
# boolean solver: Manifold first (~7x faster, watertight), Exact as the fallback; KIT_BOOLEAN_SOLVER=EXACT goes back to
# Exact only (the pre-5.x behaviour) if Manifold ever misbehaves on a model
_MANIFOLD = os.environ.get("KIT_BOOLEAN_SOLVER", "MANIFOLD").upper() != "EXACT"


# the PRODUCT studio's reflections (Asset._studio(look="product")): (where on the view's height, -1 straight down ..
# +1 straight up, mapped 0..1; linear grey) — a mid-grey room, the floor dark, a long softbox strip just above the
# horizon and one overhead, each with a dark band beside it (all dark, polished stainless read as blued steel)
STUDIO_PRODUCT_STOPS = [(0.0, 0.03, 0.03, 0.03), (0.45, 0.06, 0.06, 0.06), (0.5, 0.25, 0.25, 0.25),
                        (0.55, 1.0, 1.0, 1.0), (0.6, 1.0, 1.0, 1.0), (0.63, 0.15, 0.15, 0.15), (0.7, 0.7, 0.7, 0.7),
                        (0.78, 0.8, 0.8, 0.8), (0.84, 0.15, 0.15, 0.15), (0.88, 0.9, 0.9, 0.9), (0.93, 0.9, 0.9, 0.9),
                        (0.96, 0.3, 0.3, 0.3), (1.0, 0.3, 0.3, 0.3)]
STUDIO_PRODUCT_STRENGTH = 2.2


def studio_view(scene):
    """HONEST colour for lit (Cycles) presentation renders — what the owner and every judge look at. Measured on a
    chart of known albedos under the studio (kit selftest "studio is honest"): AgX at 0 EV rendered 18% grey at 0.58
    (too bright) and halved the saturation of warm colours (chest wood chroma 18 against a true 36 — the "pale pink
    wood"); Khronos PBR Neutral at -0.8 EV puts 18% grey at middle grey (0.46) and keeps base colours true (mean dE
    23 -> 6, wood saturation 39% -> 88%)."""
    vs = scene.view_settings
    try:
        vs.view_transform = "Khronos PBR Neutral"
    except TypeError:  # (Blender < 4.2)
        vs.view_transform = "AgX"
    vs.look = "None"
    vs.exposure = -0.8


def flat_view(scene):
    """Flat / measuring renders (Workbench, silhouettes, the quality score's views): Standard, no exposure shift — a
    studio render before them must never leave its -0.8 EV behind (it would darken what the score measures)."""
    vs = scene.view_settings
    vs.view_transform = "Standard"
    vs.look = "None"
    vs.exposure = 0.0


def cycles_device(scene):
    """Cycles on the GPU when there is one — measured on an RTX 5070: AO bake 0.60 s on CUDA vs 4.99 s on CPU with
    identical pixels; the Bevel normal bake 1.1 s vs 10.6 s (1024 px), NOT identical: within 8/255 inside the UV
    islands (more in the margins), and a CUDA rerun can move ~1 pixel by 1 level — a CPU bake is the exact,
    reproducible one (KIT_CYCLES_DEVICE=CPU). Emission passes run on the CPU anyway (faster, see _bake_pass).
    KIT_CYCLES_DEVICE=CPU|CUDA|OPTIX|HIP|METAL|ONEAPI|AUTO (default AUTO) overrides. The kit runs Blender with
    --factory-startup (no saved preferences), so the device is switched on here, in code, every run.
    -> the device type in use ("CPU" when there is no GPU)."""
    global _DEVICE
    if _DEVICE is None:
        want = os.environ.get("KIT_CYCLES_DEVICE", "AUTO").upper()
        _DEVICE = "CPU"
        if want != "CPU":
            try:
                prefs = bpy.context.preferences.addons["cycles"].preferences
                for kind in ([want] if want != "AUTO" else ["CUDA", "OPTIX", "HIP", "METAL", "ONEAPI"]):
                    try:
                        prefs.compute_device_type = kind
                    except TypeError:
                        continue  # not available on this build / OS
                    prefs.get_devices()
                    if any(d.type == kind for d in prefs.devices):
                        for d in prefs.devices:
                            d.use = d.type == kind
                        _DEVICE = kind
                        break
            except Exception:  # noqa: BLE001 — device selection never fails a build: CPU always works
                _DEVICE = "CPU"
        print(f"kit: Cycles device {_DEVICE}")
    scene.cycles.device = "CPU" if _DEVICE == "CPU" else "GPU"
    return _DEVICE


def current_cycles_device():
    """Return the active Cycles device string (or None before cycles_device() runs)."""
    return _DEVICE


def _rot(rot):
    rx, ry, rz = (math.radians(v) for v in rot)
    # CFrame.Angles(rx, ry, rz) == Rx * Ry * Rz
    return Matrix.Rotation(rx, 4, "X") @ Matrix.Rotation(ry, 4, "Y") @ Matrix.Rotation(rz, 4, "Z")


def _local(pos, rot):
    return Matrix.Translation(Vector(pos)) @ _rot(rot)


def _file_bytes(path):
    """a file's bytes (repo-relative or absolute; b"" when it is not there: the build says so elsewhere)"""
    try:
        with open(path if os.path.isabs(path) else os.path.join(REPO, path), "rb") as fh:
            return fh.read()
    except OSError:
        return b""


def _read_mask_bpy(path):
    """a picture -> float (H, W, 4) 0..1, row 0 the TOP (rbx_stamps.MASK_READER inside Blender: it has no PIL)"""
    import numpy as np  # noqa: PLC0415

    img = bpy.data.images.load(path, check_existing=False)
    try:
        img.colorspace_settings.name = "Non-Color"
        w, h = img.size
        px = np.empty(w * h * 4, np.float32)
        img.pixels.foreach_get(px)
        return np.flipud(px.reshape(h, w, 4))
    finally:
        bpy.data.images.remove(img)


rbx_stamps.MASK_READER = _read_mask_bpy
SVG_MASK_PX = 2048   # an .svg ornament is drawn at this many pixels along its long side
PAINT_STALE = 0.04   # a game version's paint mean further than this (0..1, a channel) from its master's bake: said
MASK_KEY_POINTS = 32   # a placed mask's rule asked on this many points a side of the model's box (its bake key)
CLOTH_SETTLE = (0.035, 0.07)   # a.cloth: points this near what they rest on (studs) laid on it; out to the second, part way
LARGE_OPENING = 0.25   # a.repair: a flat opening over this share of the part's surface may be a real one (warned)
CAST_VOXEL_MM = 0.25   # a.cast: the finest voxel (his limitations review: "pitch <= min(0.25 mm, fillet_mm / 4)")
CAST_TRIS_MIN, CAST_TRIS_MAX, CAST_HIGH_TRIS = 2000, 15000, 400000
CAST_CAD = """# a.cast (S4), the CAD route: the parts' own build123d code, each placed where its part stands, FUSED, and only the
# edges where they meet filleted (an edge on the surface of two of the parts)
from OCP.gp import gp_Trsf

_SRCS = {srcs!r}
_PARAMS = {params!r}
_PLACES = {places!r}
_R = {r!r}
_solids = []
for _src, _p, _m in zip(_SRCS, _PARAMS, _PLACES):
    _ns = dict(globals())
    _ns["P"] = {{**_p, **{{k: v for k, v in P.items() if k in ("low", "kit_high")}}}}
    exec(compile(_src, "<a.cast part>", "exec"), _ns)
    _s = _ns.get("part", _ns.get("result"))
    _s = getattr(_s, "part", _s)
    _t = gp_Trsf()
    _t.SetValues(*_m)
    _solids.append(_s.moved(Location(_t)))
part = _solids[0]
for _s in _solids[1:]:
    part = part + _s
_skins = [Compound(_s.faces()) for _s in _solids]
_join = [e for e in part.edges() if sum(1 for _k in _skins if _k.distance_to(e.center()) < 1e-3) >= 2]
if not _join:
    raise RuntimeError("a.cast: the parts do not meet - no edge lies on two of them")
part = fillet(_join, radius=_R)
"""   # a.cast's default face budgets (game / bake source)
STRIP_S, STRIP_T, STRIP_ON = "kit_strip_s", "kit_strip_t", "kit_strip_on"   # (a swept part's strip: a.sweep)
SWEEP_SEAM = "kit_sweep_seam"   # (a swept part's seam line: the first point of its section at every station)
SWEEP_SEAM_TWIST = 180.0        # degrees of twist past which a sweep's map is cut open along that line


def _svg_mask(path):
    """an .svg's FILLED shapes drawn as a mask (Blender's own SVG importer, its curves filled and triangulated, the
    triangles drawn in numpy) -> the .npy it was saved to (build/ornaments/<name>_<sha1 of the file>.npy, repo
    relative). A drawing of lines with no fill has nothing to fill: refused, said"""
    import hashlib  # noqa: PLC0415

    import addon_utils  # noqa: PLC0415
    import numpy as np  # noqa: PLC0415

    full = path if os.path.isabs(path) else os.path.join(REPO, path)
    with open(full, "rb") as fh:
        sha = hashlib.sha1(fh.read()).hexdigest()[:12]
    out = os.path.join(BUILD, "ornaments", f"{os.path.splitext(os.path.basename(full))[0]}_{sha}.npy")
    if os.path.isfile(out):
        return _rel(out)
    addon_utils.enable("io_curve_svg", default_set=False)
    before = set(bpy.data.objects)
    bpy.ops.import_curve.svg(filepath=full)
    made = [o for o in bpy.data.objects if o not in before]
    tris = []
    try:
        for o in made:
            if o.type != "CURVE":
                continue
            o.data.dimensions = "2D"
            o.data.fill_mode = "BOTH"
            me = o.to_mesh()
            me.calc_loop_triangles()
            co = np.array([(o.matrix_world @ v.co)[:2] for v in me.vertices], np.float64)
            for t in me.loop_triangles:
                tris.append(co[list(t.vertices)])
            o.to_mesh_clear()
    finally:
        for o in made:
            data = o.data
            bpy.data.objects.remove(o)
            if data is not None and data.users == 0 and isinstance(data, bpy.types.Curve):
                bpy.data.curves.remove(data)
    if not tris:
        raise ValueError(f"ornament: {path} has no FILLED shape (a drawing of lines only) - give its shapes a fill")
    tris = np.array(tris)
    lo, hi = tris.reshape(-1, 2).min(0), tris.reshape(-1, 2).max(0)
    span = np.maximum(hi - lo, 1e-9)
    k = SVG_MASK_PX / span.max()
    W, H = max(8, int(np.ceil(span[0] * k))), max(8, int(np.ceil(span[1] * k)))
    px = (tris - lo) * k
    px[..., 1] = H - px[..., 1]   # (row 0 the top: the drawing's up is +Y)
    os.makedirs(os.path.dirname(out), exist_ok=True)
    np.save(out, rbx_stamps.raster_triangles(px, H, W).astype(np.float32))
    return _rel(out)


def _rel(path):
    return os.path.relpath(path, REPO).replace("\\", "/")


def _bbox_overlap(a, b):
    def box(o):
        cs = [o.matrix_world @ Vector(c) for c in o.bound_box]
        return [min(c[i] for c in cs) for i in range(3)], [max(c[i] for c in cs) for i in range(3)]

    (alo, ahi), (blo, bhi) = box(a), box(b)
    return all(alo[i] <= bhi[i] and blo[i] <= ahi[i] for i in range(3))


def _fillet(outline):
    """2D outline [(u, v) | (u, v, r)] -> plain points; r > 0 rounds that corner with radius r."""
    pts = [Vector((p[0], p[1])) for p in outline]
    out = []
    n = len(pts)
    for i, p in enumerate(pts):
        r = outline[i][2] if len(outline[i]) > 2 else 0.0
        if r <= 0:
            out.append(p)
            continue
        a, c = pts[i - 1], pts[(i + 1) % n]
        d1, d2 = a - p, c - p
        if d1.length < 1e-6 or d2.length < 1e-6:
            out.append(p)
            continue
        theta = d1.angle(d2)
        if theta < 1e-3 or theta > math.pi - 1e-3:
            out.append(p)
            continue
        t = min(r / math.tan(theta / 2), 0.45 * d1.length, 0.45 * d2.length)
        start, end = p + d1.normalized() * t, p + d2.normalized() * t
        steps = max(2, int(round((math.pi - theta) / math.radians(15))))
        for s in range(steps + 1):
            k = s / steps
            out.append((1 - k) ** 2 * start + 2 * (1 - k) * k * p + k**2 * end)
    return out


# plane -> (u, v, w) basis in Roblox local space. u/v are the drawing axes, w the extrusion axis.
# front: drawn as seen from the front (u = right +X, v = up).       extruded along Z (depth = front-to-back)
# side:  drawn as seen from the right (u = toward the FRONT, v = up). extruded along X (depth = width)
# top:   drawn as seen from above (u = right +X, v = toward the FRONT). extruded along Y (depth = height)
if Vector is not None:
    _PLANES = {
        "front": (Vector((1, 0, 0)), Vector((0, 1, 0)), Vector((0, 0, 1))),
        "side": (Vector((0, 0, -1)), Vector((0, 1, 0)), Vector((1, 0, 0))),
        "top": (Vector((1, 0, 0)), Vector((0, 0, -1)), Vector((0, 1, 0))),
    }
else:
    _PLANES = {}


def _replace(tmp, path):
    """Move a finished file into place; on Windows another process (an image viewer, antivirus, a file watcher)
    can hold the old one for a moment — retry instead of failing the whole build."""
    for _ in range(40):
        try:
            os.replace(tmp, path)
            return
        except PermissionError:
            time.sleep(0.25)
    os.replace(tmp, path)


def _shrink(pts, d):
    """Offset a CCW 2D polygon inward by d (vertex moves along the bisector; clamped on sharp corners)."""
    out = []
    n = len(pts)
    for i in range(n):
        a, p, b = pts[i - 1], pts[i], pts[(i + 1) % n]
        e1 = (p - a).normalized()
        e2 = (b - p).normalized()
        n1 = Vector((-e1.y, e1.x))
        n2 = Vector((-e2.y, e2.x))
        bis = n1 + n2
        if bis.length < 1e-6:
            out.append(p + n1 * d)
            continue
        bis.normalize()
        cos_half = max(0.35, bis.dot(n1))
        out.append(p + bis * (d / cos_half))
    return out


def _fbm(n, rng, octaves=4, cells=6):
    """n x n fractal value noise in 0..1 (bilinear-interpolated random grids); `cells` = the coarsest grid."""
    return rbx_wear.fbm(n, rng, octaves, cells)


def _islands(mesh):
    """how many separate pieces (face-connected) a mesh has"""
    parent = list(range(len(mesh.vertices)))

    def find(i):
        while parent[i] != i:
            parent[i] = parent[parent[i]]
            i = parent[i]
        return i

    for poly in mesh.polygons:
        vs = poly.vertices
        r0 = find(vs[0])
        for v in vs[1:]:
            r = find(v)
            if r != r0:
                parent[r] = r0
    used = {v for poly in mesh.polygons for v in poly.vertices}
    return len({find(v) for v in used})


def _caller_script():
    """the BUILD SCRIPT that made this Asset: the file Blender — or a runner (the worker, a wrapper, runpy) — was asked
    to run (__main__'s file: a helper module the script imports is not the build's identity); only when there is none,
    the innermost caller outside kit/blender -> its path, or None"""
    here = os.path.dirname(os.path.abspath(__file__))
    main = getattr(sys.modules.get("__main__"), "__file__", None)
    if main:
        f = os.path.abspath(main)
        if f.endswith(".py") and os.path.dirname(f) != here and os.path.isfile(f):
            return f
    fr = sys._getframe(1)
    while fr is not None:
        f = os.path.abspath(fr.f_code.co_filename)
        if f.endswith(".py") and os.path.dirname(f) != here and os.path.isfile(f):
            return f
        fr = fr.f_back
    return None


def _tagged_regions(bm, idxs, wood_idxs=(), carved=None):
    """one cut's own faces in a bmesh — the faces of the tag materials it carried through the boolean (material
    indices `idxs`), as vertex-connected regions -> (regions, area, regions in wood, their area, their faces). A region
    is IN WOOD when it borders wood: a face of a wood material (`wood_idxs`: a part fused of steel and wood is carved
    where its wood is) or a wall an earlier cut carved into wood (face layer `carved`: grooves cut into the floor of a
    dark recess are still cut into the wood)"""
    idxs, wood_idxs = set(idxs), set(wood_idxs)
    faces = [f for f in bm.faces if f.material_index in idxs]
    parent = {}

    def find(i):
        while parent[i] != i:
            parent[i] = parent[parent[i]]
            i = parent[i]
        return i

    for f in faces:
        vs = [v.index for v in f.verts]
        for v in vs:
            parent.setdefault(v, v)
        r0 = find(vs[0])
        for v in vs[1:]:
            r = find(v)
            if r != r0:
                parent[r] = r0
    area, wood_roots, root_of = {}, set(), {}

    def woody(g):
        return g.material_index not in idxs and (g.material_index in wood_idxs or (carved is not None and g[carved]))

    for f in faces:
        r = find(f.verts[0].index)
        root_of[f] = r
        area[r] = area.get(r, 0.0) + f.calc_area()
        if any(woody(g) for e in f.edges for g in e.link_faces if g is not f):
            wood_roots.add(r)
    in_wood = [f for f in faces if root_of[f] in wood_roots]
    return len(area), sum(area.values()), len(wood_roots), sum(area[r] for r in wood_roots), in_wood


def _mesh_faults(bm):
    """(open edges, zero-area faces) of a bmesh — the SAME thresholds the validator fails a build on."""
    return (sum(1 for e in bm.edges if not e.is_manifold and not e.is_wire), sum(1 for f in bm.faces if f.calc_area() < 1e-9))


def _same_matrix(a, b, tol=1e-5):
    """two 4 x 4 transforms equal within tol (each entry)"""
    return all(abs(a[i][j] - b[i][j]) <= tol for i in range(4) for j in range(4))


DROP_HINT = 0.10   # a group whose triangles are this much never seen: the summary says what a.drop_hidden would take
SHADE_WRONG_SHARE = 0.05   # a.shade(part, degrees): over this share of its edges shaded the other way fails


def _angle_held(me, cn, polys, deg, margin=3.0):
    """a.shade(part, degrees) as exported: each edge two of the part's faces share - turning more than deg + margin
    must have its corners SPLIT (each face its own normal there), under deg - margin SHARED (one normal) ->
    {"judged", "wrong"}. cn: every corner's normal (L, 3)"""
    import numpy as np  # noqa: PLC0415

    at = {}   # (face, vertex) -> its corner's normal
    for p in me.polygons:
        if p.index in polys:
            for li, vi in zip(p.loop_indices, p.vertices):
                at[(p.index, vi)] = cn[li]
    faces_of = {}
    for p in me.polygons:
        if p.index in polys:
            for ek in p.edge_keys:
                faces_of.setdefault(ek, []).append(p.index)
    judged = wrong = 0
    for ek, fs in faces_of.items():
        if len(fs) != 2:
            continue
        na, nb = (np.array(me.polygons[f].normal) for f in fs)
        ang = float(np.degrees(np.arccos(np.clip(na @ nb, -1.0, 1.0))))
        if abs(ang - deg) < margin:
            continue   # (too near the line to say)
        split = any(float(np.dot(at[(fs[0], v)], at[(fs[1], v)])) < 0.9999 for v in ek)
        judged += 1
        wrong += int(split != (ang > deg))
    return {"judged": judged, "wrong": wrong}


def _in_scope_piece(script):
    """a piece's own build script (assets/models/build_<name>.py, a game's too): what the methods lock may hold"""
    rel = os.path.relpath(os.path.abspath(script), REPO).replace("\\", "/").lower()
    return bool(rbx_plan._IN_SCOPE.match(rel))


def _faces_in_order(bm):
    """the same mesh with its faces in ONE order: by their centres, each face from its lowest vertex (its winding
    kept), the vertices as they were. Blender 5.2's bmesh.ops.create_uvsphere lists the same faces in another order
    every run (cones, cubes, icospheres, circles and grids do not): the order every later step - an unwrap, a split,
    a collapse - reads, so a sphere baked differently each build (the zone fixture: three normal maps from three
    runs, card nrey)"""
    bm.verts.index_update()
    co = [v.co.copy() for v in bm.verts]
    faces = []
    for f in bm.faces:
        idx = [v.index for v in f.verts]
        k = idx.index(min(idx))
        faces.append(idx[k:] + idx[:k])
    faces.sort(key=lambda idx: (tuple(round(sum(co[i][a] for i in idx) / len(idx), 6) for a in range(3)), idx))
    out = bmesh.new()
    vs = [out.verts.new(c) for c in co]
    for idx in faces:
        out.faces.new([vs[i] for i in idx])
    bm.free()
    return out


def _drop_micro_faces(bm, area=1e-9, dist=1e-4):
    """collapse the faces too small to exist — a clamped bevel where several sharp edges meet leaves faces 0.003-0.009
    mm across, under the validator's zero-area line (1e-9 sq studs). ONLY their edges: the blanket
    dissolve_degenerate(every edge) this replaces tore a carved spine open (3 open edges) and, run after, made a new
    zero-area face (the Gjallarhorn's SideSpine, 2026-10-06). -> the bmesh to keep (the blanket pass survives as a
    fallback, kept only when it leaves fewer faults)."""
    for _ in range(3):
        tiny = [f for f in bm.faces if f.calc_area() < area]
        if not tiny:
            return bm
        # (in the faces' own order: a SET of edges is ordered by memory address, another order every run - the zone
        #  fixture's split meshed and baked differently each time, card nrey)
        bmesh.ops.dissolve_degenerate(bm, dist=dist, edges=list(dict.fromkeys(e for f in tiny for e in f.edges)))
    trial = bm.copy()  # still some (a collinear sliver with long edges): the blanket pass, if it does better
    bmesh.ops.dissolve_degenerate(trial, dist=1e-5, edges=trial.edges)
    if _mesh_faults(trial) < _mesh_faults(bm):  # (open edges first, then zero-area faces)
        bm.free()
        return trial
    trial.free()
    return bm


def _bm_arrays(bm):
    """a bmesh as rbx_repair reads a mesh -> (points (N, 3), the vertex of every face corner, each face's first
    corner, each face's corners)"""
    import numpy as np  # noqa: PLC0415

    bm.verts.index_update()
    verts = np.array([v.co[:] for v in bm.verts], np.float64).reshape(-1, 3)
    total = np.fromiter((len(f.verts) for f in bm.faces), np.int64, len(bm.faces))
    corner = np.fromiter((v.index for f in bm.faces for v in f.verts), np.int64, int(total.sum()))
    return verts, corner, np.cumsum(total) - total, total


def _repair_bm(bm, tol, cap, keep=None):
    """CLOSE what a repair can close (rbx_repair): a seam never welded is welded (points within tol of each
    other, a rounding error apart); with cap, a flat hole gets its missing face. Each step is kept only when the
    mesh has fewer open edges after it and no more faces of no area. An open rim that is not flat, a slit and
    the border of a surface with no thickness are left: no repair is right for them.
    -> (the bmesh to keep, seam points welded, holes capped, what is still open: rbx_repair.read's facts)"""
    import numpy as np  # noqa: PLC0415

    def state(m):
        """(open edges, edges three or more faces share, faces of no area): none of them may rise"""
        t = rbx_repair.faults(rbx_repair.edge_table(*_bm_arrays(m)[1:]))
        return t["open"], t["fins"], _mesh_faults(m)[1]

    found = rbx_repair.read(*_bm_arrays(bm), weld=tol)
    welded = capped = 0
    if found["weld"]:
        trial = bm.copy()
        trial.verts.ensure_lookup_table()
        bmesh.ops.weld_verts(trial, targetmap={trial.verts[k]: trial.verts[v] for k, v in found["weld"].items()})
        was, now = state(bm), state(trial)
        # (three cards on one spine, each with its own points: welded, the spine is ONE edge of three faces -
        #  fewer open edges, and no solid: a weld that makes such an edge is not kept)
        if now[0] < was[0] and now[1] <= was[1] and now[2] <= was[2]:
            bm.free()
            bm, welded = trial, len(found["weld"])
            found = rbx_repair.read(*_bm_arrays(bm), weld=tol)
        else:
            trial.free()
    holes = [d for d in found["loops"] if d["kind"] == "hole"] if cap else []
    if holes and keep is not None:   # (a named opening - a.open_way - is never capped)
        at = _bm_arrays(bm)[0]
        open_ = keep([[tuple(float(c) for c in at[i]) for i in d["verts"].tolist()] for d in holes])
        holes = [d for k_, d in enumerate(holes) if k_ not in open_]
    if holes:
        trial = bm.copy()
        trial.verts.ensure_lookup_table()
        verts = _bm_arrays(trial)[0]
        # holes in ONE plane are filled together: a ring-shaped opening (a thick pipe's end) is an outer loop with
        # an inner one, and a face on each would be two discs lying on each other over the bore
        planes = []   # [(normal, a point, [holes])]
        for d in holes:
            n_, c_ = np.array(d["normal"]), np.array(d["centre"])
            for pn, pc, group in planes:
                if abs(float(pn @ n_)) > 0.999 and abs(float((c_ - pc) @ pn)) <= max(1e-5, 1e-4 * d["size"]):
                    group.append(d)
                    break
            else:
                planes.append((n_, c_, [d]))
        made = 0
        for _pn, _pc, group in planes:
            if len(group) == 1:
                try:   # (wound against the faces beside it: the loop is walked the way THEY run its edges)
                    trial.faces.new([trial.verts[i] for i in reversed(group[0]["verts"].tolist())])
                    made += 1
                except ValueError:   # (a face on those points already)
                    pass
                continue
            edges, ok_ = [], True
            for d in group:
                ring = d["verts"].tolist()
                for a_, b_ in zip(ring, ring[1:] + ring[:1], strict=True):
                    e_ = trial.edges.get((trial.verts[a_], trial.verts[b_]))
                    ok_ = ok_ and e_ is not None
                    edges.append(e_)
            if not ok_:
                continue
            outer = max(group, key=lambda d: d["area"])["verts"].tolist()   # (its winding, turned, is the cap's)
            p_ = verts[outer]
            q_ = np.roll(p_, -1, axis=0)
            newell = np.array([((p_[:, 1] - q_[:, 1]) * (p_[:, 2] + q_[:, 2])).sum(),
                               ((p_[:, 2] - q_[:, 2]) * (p_[:, 0] + q_[:, 0])).sum(),
                               ((p_[:, 0] - q_[:, 0]) * (p_[:, 1] + q_[:, 1])).sum()])
            got = bmesh.ops.triangle_fill(trial, use_beauty=True, use_dissolve=False, edges=edges,
                                          normal=Vector((-newell).tolist()))
            made += len(group) if any(isinstance(g_, bmesh.types.BMFace) for g_ in got.get("geom", [])) else 0
        trial.normal_update()
        was, now = state(bm), state(trial)
        if made and now[0] < was[0] and now[1] <= was[1] and now[2] <= was[2] \
                and rbx_poly.doubled(trial) <= rbx_poly.doubled(bm):
            bm.free()
            bm, capped = trial, made
            found = rbx_repair.read(*_bm_arrays(bm), weld=tol)
        else:
            trial.free()
    return bm, welded, capped, found


def _two_sided_bm(bm, thickness):
    """a surface with no thickness -> a thin shell: every face again, turned over, a hair (`thickness`) behind the
    front, the two joined by a rim along the surface's border. A closed solid: each side is seen and lit from its
    own side in any engine (no two-sided switch needed) and the two sides can be painted apart. (The back lying
    EXACTLY on the front was tried first: closed, and the bake's shading rays could not tell the two apart - a
    banner came out in blotches.) -> faces added (0: it has no border - it is a solid already, nothing is done)"""
    if not any(e.is_boundary for e in bm.edges):
        return 0
    before = len(bm.faces)
    bm.normal_update()
    bmesh.ops.solidify(bm, geom=bm.faces[:], thickness=float(thickness))
    bmesh.ops.recalc_face_normals(bm, faces=bm.faces[:])
    bm.normal_update()
    return len(bm.faces) - before


def _mesh_faults_of(obj):
    bm = bmesh.new()
    bm.from_mesh(obj.data)
    out = _mesh_faults(bm)
    bm.free()
    return out


def _gltf_declares_metal(path):
    """True when a .glb / .gltf's first material STATES its metalness (a metallicFactor or a metallicRoughness map).
    Left unset, glTF means 1.0 — fully metal — which generators rarely intend."""
    import struct

    try:
        with open(path, "rb") as fh:
            raw = fh.read()
        if raw[:4] == b"glTF":
            doc = json.loads(raw[20:20 + struct.unpack("<I", raw[12:16])[0]])
        else:
            doc = json.loads(raw)
        pbr = (doc.get("materials") or [{}])[0].get("pbrMetallicRoughness") or {}
    except (OSError, ValueError, struct.error):
        return True  # (unreadable: keep what Blender's importer read)
    return "metallicFactor" in pbr or "metallicRoughnessTexture" in pbr


_GRAIN_U = {}


def _grain_along_u(path):
    """does a wood scan's grain run along its picture's u (across) — lines that vary DOWN the picture? (its colour
    map's mean change between rows vs between columns, on a small copy; cached)"""
    if path not in _GRAIN_U:
        import numpy as np  # noqa: PLC0415

        img = bpy.data.images.load(path, check_existing=True)
        w, h = img.size
        px = np.empty(w * h * 4, np.float32)
        img.pixels.foreach_get(px)
        lum = px.reshape(h, w, 4)[::4, ::4, :3].mean(axis=2)
        _GRAIN_U[path] = bool(np.abs(np.diff(lum, axis=0)).mean() >= np.abs(np.diff(lum, axis=1)).mean())
    return _GRAIN_U[path]


UV_GIANT = 50.0   # a face whose UV area / 3D area is 50x the mesh's median: a hole fill with no UVs of its own


def _collapse_uv_giants(me, uv, facts=None):
    """the generator's own UV atlas, with the faces made AFTER it (make_clean's and _close_tears' hole fills: new
    faces, their corners at UV (0, 0) or anywhere) collapsed onto one point of a neighbouring face's UV — the made
    barrel's and extinguisher's fills spread single tiny faces across the whole atlas (the extinguisher's covered it
    6x over): whatever baked last there won, straight-edged steel rectangles on the wood, black triangles on the
    paint. A collapsed face takes its neighbour's colour. uv (loops, 2) -> uv"""
    import numpy as np  # noqa: PLC0415

    n = len(me.polygons)
    st = np.empty(n, np.int32)
    tot = np.empty(n, np.int32)
    me.polygons.foreach_get("loop_start", st)
    me.polygons.foreach_get("loop_total", tot)
    area = np.empty(n, np.float32)
    me.polygons.foreach_get("area", area)
    uva = np.zeros(n)
    for k in range(1, int(tot.max(initial=3)) - 1):
        m = tot > k + 1
        a, b, c = uv[st[m]], uv[st[m] + k], uv[st[m] + k + 1]
        uva[m] += 0.5 * np.abs((b[:, 0] - a[:, 0]) * (c[:, 1] - a[:, 1]) - (b[:, 1] - a[:, 1]) * (c[:, 0] - a[:, 0]))
    ok = area > 0
    if not ok.any():
        return uv
    ratio = uva / np.maximum(area, 1e-20)
    med = float(np.median(ratio[ok & (uva > 0)])) if (ok & (uva > 0)).any() else 0.0
    giant = (ratio > UV_GIANT * med) & (uva > 0) if med > 0 else np.zeros(n, bool)
    if not giant.any():
        return uv
    lv = np.empty(len(me.loops), np.int32)
    me.loops.foreach_get("vertex_index", lv)
    face_of = np.repeat(np.arange(n), tot)
    good = ~giant[face_of]
    at = np.full((len(me.vertices), 2), np.nan)
    at[lv[good]] = uv[good]   # (a vertex's UV in some face that is not a giant)
    uv = uv.copy()
    for f in np.where(giant)[0]:
        corners = np.arange(st[f], st[f] + tot[f])
        pts = at[lv[corners]]
        pick = pts[np.isfinite(pts[:, 0])]
        uv[corners] = pick[0] if len(pick) else uv[corners[0]]
    if facts is not None:
        facts.update(collapsed=int(giant.sum()), atlas_area_before=round(float(uva.sum()), 3),
                     atlas_area_freed=round(float(uva[giant].sum()), 3))
    return uv


def _wind_like_neighbours(faces):
    """each new face wound like the old face across one of its edges (two faces agree when they run their shared
    edge in opposite directions); a face with no old neighbour stays as made"""
    new = set(faces)
    for f in faces:
        if not f.is_valid:
            continue
        for lp in f.loops:
            other = next((m for m in lp.edge.link_loops if m.face is not f and m.face not in new), None)
            if other is None:
                continue
            if other.vert is lp.vert:   # (both run the edge the same way: f is wound against its neighbour)
                f.normal_flip()
            break


def _ring_points(loop):
    """an open loop's edges -> its points walked in order ([(x, y, z)]), or [] when it is not one simple ring"""
    vs = [loop[0].verts[0], loop[0].verts[1]]
    rest = list(loop[1:])
    while rest:
        nxt = next((e for e in rest if vs[-1] in e.verts), None)
        if nxt is None:
            return []
        rest.remove(nxt)
        v = nxt.other_vert(vs[-1])
        if v is vs[0]:
            break
        vs.append(v)
    return [] if rest else [tuple(v.co) for v in vs]


def _close_tears(bm, max_loop, keep=None):
    """booleans (EXACT solver) occasionally leave a tear: a tiny boundary loop where a triangle went missing. Fill
    every boundary loop shorter than `max_loop` (a real opening is never that small on a closed solid), then keep
    the result only if it has fewer faults. keep: None, or a function of a loop's points (in order where the loop
    is a simple ring) -> True for a loop that is NEVER filled (an opening the script named: a.open_way).
    -> the bmesh to keep."""
    open_edges = [e for e in bm.edges if not e.is_manifold and not e.is_wire]
    if not open_edges:
        return bm
    trial = bm.copy()
    # fins first: an edge shared by 3-4 faces is a boolean sliver (two duplicate micro-triangles on a real edge) —
    # keep the two largest faces on it, delete the slivers (measured: 0.4 mm2 slivers beside 130 mm2 faces)
    fins = [e for e in trial.edges if len(e.link_faces) > 2]
    kill = set()
    for e in fins:
        for f in sorted(e.link_faces, key=lambda f: f.calc_area())[: len(e.link_faces) - 2]:
            kill.add(f)
    if kill:
        bmesh.ops.delete(trial, geom=list(kill), context="FACES_ONLY")
        wires = [e for e in trial.edges if not e.link_faces]  # the deleted slivers' edges: no face left on them
        if wires:
            bmesh.ops.delete(trial, geom=wires, context="EDGES")
        loose = [v for v in trial.verts if not v.link_faces]
        if loose:
            bmesh.ops.delete(trial, geom=loose, context="VERTS")
    trial.edges.index_update()
    loops, seen = [], set()
    boundary = {e.index for e in trial.edges if not e.is_manifold and not e.is_wire}
    by_index = {e.index: e for e in trial.edges}
    for i in boundary:
        if i in seen:
            continue
        stack, loop = [i], []
        while stack:
            k = stack.pop()
            if k in seen:
                continue
            seen.add(k)
            loop.append(by_index[k])
            for v in by_index[k].verts:
                stack += [e.index for e in v.link_edges if e.index in boundary and e.index not in seen]
        loops.append(loop)
    held = set()
    if keep is not None:   # (a named opening: its loop is left out of every fill below)
        for i in keep([_ring_points(loop) for loop in loops]):
            held.update(loops[i])
        loops = [loop for loop in loops if loop[0] not in held]
    small_loops = [loop for loop in loops if sum(e.calc_length() for e in loop) < max_loop]
    made = []
    for loop in small_loops:
        # walk the loop's vertices in order and build the face directly (holes_fill refuses T-junction cracks:
        # a big face whose boundary runs A-B-C beside a neighbour that runs A-C)
        vs = [loop[0].verts[0], loop[0].verts[1]]
        rest = list(loop[1:])
        while rest:
            nxt = next((e for e in rest if vs[-1] in e.verts), None)
            if nxt is None:
                break
            rest.remove(nxt)
            v = nxt.other_vert(vs[-1])
            if v is vs[0]:
                break
            vs.append(v)
        if len(vs) >= 3 and not rest:
            try:
                made.append(trial.faces.new(vs))
            except ValueError:
                pass
    leftover = [e for e in trial.edges if not e.is_manifold and not e.is_wire and e not in held]
    if leftover:
        made += bmesh.ops.holes_fill(trial, edges=leftover, sides=0).get("faces", [])
    if made:
        if any(not e.is_manifold and not e.is_wire for e in trial.edges):
            # still OPEN (a generated shell with a real opening): recalculating the whole mesh's normals guesses
            # wrong on an open shell — the made extinguisher came out 40-74% inward, black patches, inside_out —
            # so each new face only takes its neighbour's winding
            _wind_like_neighbours(made)
        else:
            bmesh.ops.recalc_face_normals(trial, faces=trial.faces)
    bmesh.ops.dissolve_degenerate(trial, dist=1e-6, edges=trial.edges)
    if _mesh_faults(trial) < _mesh_faults(bm):
        bm.free()
        return trial
    trial.free()
    return bm


def _bevel_checked(bm, width, min_angle, segments=1, pick=None):
    """Bevel sharp edges (> min_angle, or those `pick` selects) on a COPY; keep it only if it adds no open edges
    and no zero-area faces (thin walls and overlapping cuts make bevels collide). -> the bmesh to keep."""
    trial = bm.copy()
    trial.edges.index_update()
    edges = [e for e in trial.edges if e.is_manifold and (pick(e) if pick else e.calc_face_angle(0) > min_angle)]
    if not edges:
        trial.free()
        return bm
    bmesh.ops.bevel(trial, geom=edges, offset=width, offset_type="OFFSET", segments=segments, profile=0.5,
                    affect="EDGES", clamp_overlap=True)
    bmesh.ops.dissolve_degenerate(trial, dist=1e-5, edges=trial.edges)
    if any(t > b for t, b in zip(_mesh_faults(trial), _mesh_faults(bm))):
        trial.free()
        return bm
    bm.free()
    return trial


def _blur(a, r):
    """two box passes of radius r (~ a gaussian), edge-padded; a: 2D float array."""
    import numpy as np

    out = a
    k = 2 * r + 1
    for _ in range(2):
        c = np.cumsum(np.pad(out, ((0, 0), (r + 1, r)), mode="edge"), axis=1)
        out = (c[:, k:] - c[:, :-k]) / k
        c = np.cumsum(np.pad(out, ((r + 1, r), (0, 0)), mode="edge"), axis=0)
        out = (c[k:, :] - c[:-k, :]) / k
    return out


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


def _wood(nt, bsdf, scale):
    """WOOD, a node pattern baked like any colour: growth rings round each part's OWN long axis (the kit_grain
    attribute, written per part at the join — so every board, brace and slat grains along its length, whatever its
    rotation), the tree's heart off the board (long flat-sawn lines, not bullseyes), wavered by noise, fine fibres
    along the grain, and a tone that differs part to part (kit_seed: no two boards the same). Multiplies whatever
    feeds Base Color (the wear ramp or the flat colour). scale > 1 = wider rings."""
    N, L = nt.nodes.new, nt.links.new

    def op(kind, node_type, *ins, out="Value"):
        n = N(node_type)
        n.operation = kind
        for i, s in enumerate(ins):
            if isinstance(s, (int, float)):
                n.inputs[i].default_value = s
            elif isinstance(s, tuple):
                n.inputs[i].default_value = s
            else:
                L(s, n.inputs[i])
        return n.outputs[out]

    def m(kind, *ins):
        return op(kind, "ShaderNodeMath", *ins)

    def vec(kind, *ins):
        return op(kind, "ShaderNodeVectorMath", *ins, out="Vector")

    def scaled(v, k):  # vector * float (a float socket or a number)
        n = N("ShaderNodeVectorMath")
        n.operation = "SCALE"
        L(v, n.inputs[0])
        if isinstance(k, (int, float)):
            n.inputs["Scale"].default_value = k
        else:
            L(k, n.inputs["Scale"])
        return n.outputs["Vector"]

    geo = N("ShaderNodeNewGeometry")
    g = N("ShaderNodeAttribute")
    g.attribute_name = "kit_grain"
    sd = N("ShaderNodeAttribute")
    sd.attribute_name = "kit_seed"
    p, gv, s = geo.outputs["Position"], g.outputs["Vector"], sd.outputs["Fac"]
    # the tree's axis leans a few degrees off the board's — by a different amount AND in a different direction for
    # every part (turned round the grain by the seed): where the board's face cuts the rings at that shallow angle the
    # lines curve into the long "cathedral" arches of flat-sawn timber, never the same on two boards
    side_a = vec("NORMALIZE", vec("CROSS_PRODUCT", gv, (0.31, 0.83, 0.47)))
    side_b = vec("CROSS_PRODUCT", gv, side_a)
    turn = m("MULTIPLY", m("FRACT", m("MULTIPLY", s, 3.3)), 6.2832)
    lean = vec("ADD", scaled(side_a, m("COSINE", turn)), scaled(side_b, m("SINE", turn)))
    tree = vec("NORMALIZE", vec("ADD", gv, scaled(lean, m("MULTIPLY_ADD", m("FRACT", m("MULTIPLY", s, 5.3)), 0.08, 0.04))))
    t = op("DOT_PRODUCT", "ShaderNodeVectorMath", p, tree)  # along the grain
    along = scaled(tree, t)
    q = vec("SUBTRACT", p, along)  # across the grain
    heart = N("ShaderNodeCombineXYZ")  # where the tree's heart is: different for every part, off the board
    L(m("MULTIPLY_ADD", s, 1.6, 0.9), heart.inputs[0])
    L(m("MULTIPLY_ADD", m("FRACT", m("MULTIPLY", s, 7.13)), 2.4, -1.2), heart.inputs[1])
    L(m("MULTIPLY_ADD", m("FRACT", m("MULTIPLY", s, 3.71)), 1.5, 0.7), heart.inputs[2])
    r = op("LENGTH", "ShaderNodeVectorMath", vec("ADD", q, heart.outputs["Vector"]))
    # rings waver — slowly along the grain, faster across it (long gentle undulation, never contour lines)
    wave = N("ShaderNodeTexNoise")
    wave.inputs["Scale"].default_value = 1.0
    wave.inputs["Detail"].default_value = 2.0
    L(vec("ADD", scaled(q, 1.6), scaled(along, 0.3)), wave.inputs["Vector"])
    r = m("ADD", r, m("MULTIPLY", m("SUBTRACT", wave.outputs["Fac"], 0.5), 0.2))
    # ...and no two years grow the same: the ring spacing itself varies (a 1-D noise along the radius)
    years = N("ShaderNodeCombineXYZ")
    L(m("MULTIPLY", r, 1.4), years.inputs[0])
    L(m("MULTIPLY", s, 9.0), years.inputs[1])
    yn = N("ShaderNodeTexNoise")
    yn.inputs["Scale"].default_value = 1.0
    yn.inputs["Detail"].default_value = 1.0
    L(years.outputs["Vector"], yn.inputs["Vector"])
    r = m("ADD", r, m("MULTIPLY", m("SUBTRACT", yn.outputs["Fac"], 0.5), 0.5))
    ring = m("FRACT", m("MULTIPLY", r, 4.8 / max(scale, 0.1)))
    ramp = N("ShaderNodeValToRGB")  # one ring: a dark latewood band, soft into the light earlywood
    ramp.color_ramp.interpolation = "EASE"
    e = ramp.color_ramp.elements
    e[0].position, e[0].color = 0.0, (0.74, 0.74, 0.74, 1)
    e[1].position, e[1].color = 0.26, (1.0, 1.0, 1.0, 1)
    e3 = e.new(0.78)
    e3.color = (0.97, 0.97, 0.97, 1)
    e4 = e.new(1.0)
    e4.color = (0.74, 0.74, 0.74, 1)
    L(ring, ramp.inputs["Fac"])
    fib = N("ShaderNodeCombineXYZ")  # fine fibres: noise stretched along the grain
    L(m("MULTIPLY", t, 0.7), fib.inputs[0])
    L(m("MULTIPLY", r, 34.0), fib.inputs[1])
    L(m("MULTIPLY", s, 13.0), fib.inputs[2])
    fn = N("ShaderNodeTexNoise")
    fn.inputs["Scale"].default_value = 1.0
    fn.inputs["Detail"].default_value = 2.0
    L(fib.outputs["Vector"], fn.inputs["Vector"])
    tone = m("MULTIPLY_ADD", s, 0.34, 0.83)  # 0.83 .. 1.17: board to board
    factor = m("ADD", m("MULTIPLY", ramp.outputs["Color"], tone), m("MULTIPLY", m("SUBTRACT", fn.outputs["Fac"], 0.5), 0.18))
    src = bsdf.inputs["Base Color"]
    if src.is_linked:
        colour = src.links[0].from_socket
    else:
        rgb = N("ShaderNodeRGB")
        rgb.outputs[0].default_value = tuple(src.default_value)
        colour = rgb.outputs[0]
    out = N("ShaderNodeVectorMath")
    out.operation = "SCALE"
    L(colour, out.inputs[0])
    L(factor, out.inputs["Scale"])
    L(out.outputs["Vector"], bsdf.inputs["Base Color"])


def _endgrain(nt, bsdf, ring):
    """END GRAIN, a node pattern baked like any colour: a sawn trunk's or log's growth rings, CONCENTRIC round the
    tree's axis (kit_grain) through the part's own centre (kit_heart) — `ring` studs a year — each ring a soft dark
    latewood band into pale earlywood, wavering (no tree grows round), no two years the same width, the heartwood a
    touch darker. Multiplies whatever feeds Base Color; varies the roughness ring by ring, heart to sapwood and in
    drying patches."""
    N, L = nt.nodes.new, nt.links.new

    def op(kind, node_type, *ins, out="Value"):
        n = N(node_type)
        n.operation = kind
        for i, v in enumerate(ins):
            if isinstance(v, (int, float, tuple)):
                n.inputs[i].default_value = v
            else:
                L(v, n.inputs[i])
        return n.outputs[out]

    def m(kind, *ins):
        return op(kind, "ShaderNodeMath", *ins)

    def vec(kind, *ins):
        return op(kind, "ShaderNodeVectorMath", *ins, out="Vector")

    geo = N("ShaderNodeNewGeometry")
    g = N("ShaderNodeAttribute")
    g.attribute_name = "kit_grain"
    h = N("ShaderNodeAttribute")
    h.attribute_name = "kit_heart"
    d = vec("SUBTRACT", geo.outputs["Position"], h.outputs["Vector"])
    along = op("DOT_PRODUCT", "ShaderNodeVectorMath", d, g.outputs["Vector"])
    sc = N("ShaderNodeVectorMath")
    sc.operation = "SCALE"
    L(g.outputs["Vector"], sc.inputs[0])
    L(along, sc.inputs["Scale"])
    q = vec("SUBTRACT", d, sc.outputs["Vector"])   # across the tree's axis
    r = op("LENGTH", "ShaderNodeVectorMath", q)
    warp = N("ShaderNodeTexNoise")   # the rings waver (a slow noise across the face)
    warp.inputs["Scale"].default_value = 0.35 / max(ring, 1e-6) * 0.12
    warp.inputs["Detail"].default_value = 2.0
    L(q, warp.inputs["Vector"])
    r = m("ADD", r, m("MULTIPLY", m("SUBTRACT", warp.outputs["Fac"], 0.5), ring * 6.0))
    years = N("ShaderNodeCombineXYZ")   # ...and no two years grow the same width
    L(m("MULTIPLY", r, 0.35 / max(ring, 1e-6)), years.inputs[0])
    yn = N("ShaderNodeTexNoise")
    yn.inputs["Scale"].default_value = 1.0
    yn.inputs["Detail"].default_value = 1.0
    L(years.outputs["Vector"], yn.inputs["Vector"])
    r = m("ADD", r, m("MULTIPLY", m("SUBTRACT", yn.outputs["Fac"], 0.5), ring * 1.6))
    band = m("FRACT", m("DIVIDE", r, max(ring, 1e-6)))
    ramp = N("ShaderNodeValToRGB")   # one year: the dark latewood band, soft into the light earlywood
    ramp.color_ramp.interpolation = "EASE"
    e = ramp.color_ramp.elements
    e[0].position, e[0].color = 0.0, (0.68, 0.68, 0.68, 1)
    e[1].position, e[1].color = 0.22, (1.0, 1.0, 1.0, 1)
    e3 = e.new(0.82)
    e3.color = (0.96, 0.96, 0.96, 1)
    e4 = e.new(1.0)
    e4.color = (0.68, 0.68, 0.68, 1)
    L(band, ramp.inputs["Fac"])
    heart = m("MULTIPLY_ADD", m("MINIMUM", m("DIVIDE", r, ring * 35.0), 1.0), 0.16, 0.84)   # darker within ~35 years
    factor = m("MULTIPLY", ramp.outputs["Color"], heart)
    src = bsdf.inputs["Base Color"]
    if src.is_linked:
        colour = src.links[0].from_socket
    else:
        rgb = N("ShaderNodeRGB")
        rgb.outputs[0].default_value = tuple(src.default_value)
        colour = rgb.outputs[0]
    out = N("ShaderNodeVectorMath")
    out.operation = "SCALE"
    L(colour, out.inputs[0])
    L(factor, out.inputs["Scale"])
    L(out.outputs["Vector"], bsdf.inputs["Base Color"])
    # ...and its ROUGHNESS at every scale (a flat-roughness end grain reads as plastic — the stump's
    # roughness_variation): ring by ring the dense latewood cuts smoother than the porous earlywood (+-0.04); the
    # heartwood smoother than the sapwood (+-0.024 across the cut); and the cut dries unevenly, in patches a few rings
    # wide (+-0.03)
    rin = bsdf.inputs["Roughness"]
    base_r = rin.links[0].from_socket if rin.is_linked else float(rin.default_value)
    lum = N("ShaderNodeRGBToBW")
    L(ramp.outputs["Color"], lum.inputs["Color"])
    dry = N("ShaderNodeTexNoise")
    dry.inputs["Scale"].default_value = 1.0 / max(ring * 5.0, 1e-6)
    dry.inputs["Detail"].default_value = 3.0
    L(geo.outputs["Position"], dry.inputs["Vector"])
    rough = m("ADD", m("ADD", base_r, m("MULTIPLY", m("SUBTRACT", lum.outputs["Val"], 0.84), 0.25)),
              m("ADD", m("MULTIPLY", m("SUBTRACT", heart, 0.92), 0.3),
                m("MULTIPLY", m("SUBTRACT", dry.outputs["Fac"], 0.5), 0.12)))
    clamp = N("ShaderNodeClamp")
    L(rough, clamp.inputs["Value"])
    L(clamp.outputs["Result"], rin)


def _pattern(kind, n, cell):
    """n x n micro-relief height field 0..1 (1 = top surface, 0 = groove) for a material pattern, `cell` px."""
    import numpy as np

    y, x = np.mgrid[0:n, 0:n].astype(np.float32)
    if kind == "hex":
        # distance to the nearest hex-cell centre on an offset grid; grooves where two cells meet
        s3 = math.sqrt(3)
        q = (x * s3 / 3 - y / 3) / cell
        r = (y * 2 / 3) / cell
        cx, cz = q, r
        cy = -cx - cz
        rx, ry, rz = np.round(cx), np.round(cy), np.round(cz)
        dx, dy, dz = np.abs(rx - cx), np.abs(ry - cy), np.abs(rz - cz)
        fix_x = (dx > dy) & (dx > dz)
        fix_y = ~fix_x & (dy > dz)
        rx = np.where(fix_x, -ry - rz, rx)
        ry = np.where(fix_y, -rx - rz, ry)
        d = np.maximum(np.maximum(np.abs(cx - rx), np.abs(cy - ry)), np.abs(cz - rz))  # 0 centre .. 0.5 edge
        return np.clip((0.5 - d) / 0.09, 0, 1).astype(np.float32)
    if kind == "weave":
        # carbon-fibre twill: alternating tows running across / along
        k = 2 * math.pi / cell
        check = ((np.floor(x / cell) + np.floor(y / cell)) % 2) == 0
        return np.where(check, 0.5 + 0.5 * np.sin(y * k * 2), 0.5 + 0.5 * np.sin(x * k * 2)).astype(np.float32)
    if kind == "brushed":
        rng = np.random.default_rng(7)
        rows = rng.random(n).astype(np.float32)
        lines = np.repeat(rows[:, None], n, axis=1)
        return (0.75 + 0.25 * lines).astype(np.float32)
    if kind == "engraved":
        # ornamental scrollwork (engraved bronze, chased silver, a gunsmith's scroll): spiral scrolls in brick rows,
        # neighbours turning opposite ways (S-scrolls), a wavy vine with a leaf between each pair tying every row
        # together — the grooves (0) hold dark tarnish. (A grid of ringed spirals read as buttons, not ornament.)
        row = np.floor(y / cell)
        xs = x / cell + 0.5 * (row % 2)
        cx = xs % 1.0 - 0.5
        cy = (y / cell) % 1.0 - 0.5
        turn = ((np.floor(xs) + row) % 2) * 2 - 1
        r = np.sqrt(cx * cx + cy * cy)
        s_ = r * 6.0 + np.arctan2(cy * turn, cx) / (2 * math.pi)  # an Archimedean spiral: a line at every whole s_
        spiral = np.where(r < 0.36, np.clip((np.abs(s_ - np.round(s_)) - 0.07) / 0.09, 0, 1), 1.0)
        vine = np.clip((np.abs(np.abs(cy) - (0.5 - 0.09 * np.sin(2 * math.pi * (xs + 0.25))) * 0.92) - 0.018) / 0.025, 0, 1)
        lx, ly = (xs + 0.5) % 1.0 - 0.5, np.abs(cy) - 0.42
        leaf = np.clip(((lx / 0.16) ** 2 + (ly / 0.05) ** 2 - 1.0) / 0.6, 0, 1)
        return np.minimum(np.minimum(spiral, vine), np.maximum(leaf, 0.35)).astype(np.float32)
    if kind in ("checkering", "knurl"):
        # CHECKERING (a grip's hand-cut diamonds) / KNURLING (a rolled diamond grip on a round part): two sets of
        # lines crossing at 90 deg, turned 45 deg; `cell` = the LINE PITCH (perpendicular spacing, what "20 lines per
        # inch" means: 1.27 mm) — pointed pyramids between them; a knurl's points are sharper
        p = cell * math.sqrt(2)
        u, v = (x + y) / p, (x - y) / p
        tri = np.minimum(1 - 2 * np.abs(u - np.floor(u) - 0.5), 1 - 2 * np.abs(v - np.floor(v) - 0.5))
        return (tri ** (0.7 if kind == "knurl" else 1.0)).astype(np.float32)
    if kind in ("stipple", "pebble"):
        # STIPPLING (punched dimples, a frame's grip area) / PEBBLE (a rubber grip's soft bumps): one feature per
        # `cell` px on a jittered grid (deterministic): a dimple is a round pit, a pebble a rounded bump
        rng = np.random.default_rng(23 if kind == "stipple" else 29)
        g = int(math.ceil(n / cell)) + 2
        jit = rng.random((g, g, 2)).astype(np.float32) * 0.7 + 0.15
        gx_, gy_ = np.floor(x / cell).astype(int), np.floor(y / cell).astype(int)
        best = np.full((n, n), 9.0, dtype=np.float32)
        for dy_ in (-1, 0, 1):
            for dx_ in (-1, 0, 1):
                cx_, cy_ = np.clip(gx_ + dx_, 0, g - 1), np.clip(gy_ + dy_, 0, g - 1)
                px_ = (cx_ + jit[cy_, cx_, 0]) * cell
                py_ = (cy_ + jit[cy_, cx_, 1]) * cell
                best = np.minimum(best, np.hypot(x - px_, y - py_) / cell)
        if kind == "stipple":
            return np.clip(best / 0.32, 0, 1).astype(np.float32)  # a pit of 0.32 cell around each point
        return np.clip(1 - (best / 0.62) ** 2, 0, 1).astype(np.float32)  # a dome of 0.62 cell
    if kind == "pyramids":
        # raised FLAT-TOPPED SQUARES on a square grid, flat between (a moulded grip texture: the Glock Gen 5's): `cell`
        # = the pitch; each square 0.56 of it across at its foot, its top 0.36, a steep edge between. MEASURED: the
        # 35 px/mm photo's grip folded into one lattice cell (2.23 mm pitch) — a lit top edge and a shadowed bottom
        # edge 0.56 of the pitch apart, each ~0.1 of it wide, flat between; the pointed 0.44 pyramids this replaced
        # rendered as faint specks beside the photo's bold squares
        fx, fy = (x / cell) % 1.0 - 0.5, (y / cell) % 1.0 - 0.5
        return np.clip((0.28 - np.maximum(np.abs(fx), np.abs(fy))) / 0.1, 0, 1).astype(np.float32)
    if kind == "coat":
        # powder coat / orange peel: fine soft speckle (coated metal, not flat plastic)
        rng = np.random.default_rng(11)
        noise = rng.random((n, n)).astype(np.float32)
        for _ in range(2):  # soften: average with shifted copies
            noise = (noise + np.roll(noise, 1, 0) + np.roll(noise, 1, 1) + np.roll(noise, -1, 0) + np.roll(noise, -1, 1)) / 5
        return np.clip((noise - noise.mean()) * 4 + 0.5, 0, 1).astype(np.float32)
    # grid: a fine diamond knurl / anti-slip tread
    u, v = (x + y) / cell, (x - y) / cell
    return np.clip(np.minimum(np.abs(np.sin(u * math.pi)), np.abs(np.sin(v * math.pi))) * 3, 0, 1).astype(np.float32)


def _scratches(n, rng, count):
    """n x n mask of thin random strokes (scuffs and scratches)."""
    import numpy as np

    m = np.zeros((n, n), dtype=np.float32)
    for _ in range(count):
        x0, y0 = rng.random(2) * n
        ang = rng.random() * math.pi
        length = 6 + rng.random() * n * 0.04
        steps = int(length)
        xs = (x0 + np.cos(ang) * np.arange(steps)).astype(np.int32) % n
        ys = (y0 + np.sin(ang) * np.arange(steps)).astype(np.int32) % n
        m[ys, xs] = np.maximum(m[ys, xs], 0.4 + rng.random() * 0.6)
    return m


def calm_normals(nrm, z_min, rounds=4):
    """a baked tangent-space normal map (H, W, 4 floats 0..1) -> (the map with every texel whose normal tilts past
    z_min (its z under it) set to the mean of its 3 x 3 neighbours that do not - outward, `rounds` times - else flat,
    how many texels were replaced). No detail the game can show tilts a texel that far: such a texel is a bake ray that
    fell past the low's edge (LOW_NORMAL_Z_MIN)"""
    import numpy as np

    v = nrm[..., :3].astype(np.float32) * 2 - 1
    bad = v[..., 2] < z_min
    n_bad = int(bad.sum())
    if not n_bad:
        return nrm, 0
    h, w = bad.shape
    for _ in range(rounds):
        if not bad.any():
            break
        good = ~bad
        acc = np.zeros_like(v)
        cnt = np.zeros(bad.shape, np.float32)
        for dy in (-1, 0, 1):
            for dx in (-1, 0, 1):
                if dy == 0 and dx == 0:
                    continue
                src = (slice(max(0, dy), h + min(0, dy)), slice(max(0, dx), w + min(0, dx)))
                dst = (slice(max(0, -dy), h - max(0, dy)), slice(max(0, -dx), w - max(0, dx)))
                g = good[src]
                acc[dst] += v[src] * g[..., None]
                cnt[dst] += g
        fix = bad & (cnt > 0)
        m = acc[fix] / cnt[fix][:, None]
        v[fix] = m / (np.linalg.norm(m, axis=1, keepdims=True) + 1e-9)
        bad &= ~fix
    v[bad] = (0.0, 0.0, 1.0)
    out = nrm.copy()
    out[..., :3] = v * 0.5 + 0.5
    return out, n_bad


def _chain_widths(bm, pick, room_of, want):
    """the high-and-low route's mid-poly rounds: ONE width per chain of the picked edges (joined where exactly two of
    them meet), the chain's tightest room, so rbx_round.round_edges bevels a chain in one pass -> f(edge) -> width,
    found by the edge's middle (each pass changes the mesh round the next chains)"""
    from mathutils import kdtree

    edges = [e for e in bm.edges if pick(e)]
    if not edges:
        return lambda e: want
    parent = list(range(len(edges)))

    def find(i):
        while parent[i] != i:
            parent[i] = parent[parent[i]]
            i = parent[i]
        return i
    at = {}
    for i, e in enumerate(edges):
        for v in e.verts:
            at.setdefault(v, []).append(i)
    for es in at.values():
        if len(es) == 2:
            a_, b_ = find(es[0]), find(es[1])
            if a_ != b_:
                parent[a_] = b_
    tight = {}
    for i, e in enumerate(edges):
        k = find(i)
        tight[k] = min(tight.get(k, want), want, room_of(e.verts[0].co), room_of(e.verts[1].co))
    width = [tight[find(i)] for i in range(len(edges))]
    tree = kdtree.KDTree(len(edges))
    for i, e in enumerate(edges):
        tree.insert((e.verts[0].co + e.verts[1].co) / 2, i)
    tree.balance()

    def f(e):
        _co, i, _d = tree.find((e.verts[0].co + e.verts[1].co) / 2)
        return width[i] if i is not None else want
    return f



# a SHADED round wider than the part's smallest relief smears it: Scarborough Fair's 3-4 mm part rounds made the
# frame and its 0.85 mm gold inlays read melted (looked at, 2026-10-22; the same as the 1.7 mm auto radius before)
SHADE_CAP_MM = 0.8


def edge_radius_input(nt, socket, fallback):
    """a Bevel node's Radius from the face attribute kit_edge_r (a.cad: each part's asked round, studs) where it is
    set, else `fallback`: radius = fallback + (attr - fallback) x (attr > 0) -> the nodes made"""
    attr = nt.nodes.new("ShaderNodeAttribute")
    attr.attribute_type = "GEOMETRY"
    attr.attribute_name = "kit_edge_r"
    has = nt.nodes.new("ShaderNodeMath")
    has.operation = "GREATER_THAN"
    has.inputs[1].default_value = 0.0
    nt.links.new(attr.outputs["Fac"], has.inputs[0])
    diff = nt.nodes.new("ShaderNodeMath")
    diff.operation = "SUBTRACT"
    nt.links.new(attr.outputs["Fac"], diff.inputs[0])
    diff.inputs[1].default_value = float(fallback)
    mul = nt.nodes.new("ShaderNodeMath")
    mul.operation = "MULTIPLY"
    nt.links.new(diff.outputs[0], mul.inputs[0])
    nt.links.new(has.outputs[0], mul.inputs[1])
    add = nt.nodes.new("ShaderNodeMath")
    add.operation = "ADD"
    nt.links.new(mul.outputs[0], add.inputs[0])
    add.inputs[1].default_value = float(fallback)
    nt.links.new(add.outputs[0], socket)
    return [attr, has, diff, mul, add]

# a.cad code that decides its own edges: a fillet / chamfer, a helper that makes rounded geometry, or a shape
# that is round by construction (a dome, a torus, a swept / lofted section)
_EDGE_CODE = re.compile(r"\b(fillet|chamfer|fillet_soft|fillet_each|ring|bead|setting|redraw|loft|revolve|sweep|"
                        r"Sphere|Torus|section|loft_sections)\s*\(")   # (round by construction: a dome, a torus)

def _low_guarded(op, names_of=None, group_of=None):
    """an operation that changes PARTS after a.cad changes a high-and-low part's LOW only (Asset(low=...)): its high,
    the bake source, keeps the old shape (a cut hole the high does not have, a zone the bake never sees) — refused with
    the way round: do it in the part's CAD code, where both are made"""
    import functools  # noqa: PLC0415

    def wrap(fn):
        @functools.wraps(fn)
        def inner(self, *args, **kwargs):
            if getattr(self, "low_budget", None) and getattr(self, "_high_parts", None):
                # (a high's mirrored twin is "X~high~m1": its low is "X~m1")
                highs = {o.name.replace("~high", ""): g for o, g in self._high_parts}
                named = []
                for n in (names_of(*args, **kwargs) if names_of else []):   # (a cut's target may be a list of parts)
                    named += list(n) if isinstance(n, (list, tuple, set)) else [n]
                hit = [n for n in named if isinstance(n, str) and n in highs]
                if group_of is not None:
                    g_ = group_of(*args, **kwargs)
                    hit += [n for n, g in highs.items() if g == g_][:1]
                if hit:
                    raise ValueError(f"{op}: {hit[0]} is a high-and-low part (Asset(low=...)) — {op} would change its "
                                     f"low and not its high (the bake source): do it in its CAD code instead, where "
                                     f"both are made")
            return fn(self, *args, **kwargs)
        return inner
    return wrap


__all__ = [
    'AO_TRUSTED_MEDIAN',
    'BAKE_CACHE',
    'BL_FROM_RBX',
    'BUILD',
    'Matrix',
    'Vector',
    'bmesh',
    'bpy',
    'CAST_CAD',
    'CAST_HIGH_TRIS',
    'CAST_TRIS_MAX',
    'CAST_TRIS_MIN',
    'CAST_VOXEL_MM',
    'CHART_FACES',
    'CLOTH_SETTLE',
    'DROP_HINT',
    'EXPORTS',
    'GAME_GATES',
    'GAME_NOTE',
    'GEO_SKIP',
    'HIGH_ANGLE',
    'HIGH_TOL_MM',
    'ID_CHANNELS',
    'LARGE_OPENING',
    'LOW_ANGLE',
    'LOW_BUDGET',
    'LOW_CAGE_CAP_MM',
    'LOW_CAGE_FLOOR_MM',
    'LOW_FLAT_EDGE_DEG',
    'LOW_FLAT_MM',
    'LOW_NORMAL_Z_MIN',
    'LOW_ROUND_MIN_MM',
    'LOW_ROUND_SEGMENTS',
    'LOW_ROUND_SHARE',
    'LOW_ROUND_STEP_DEG',
    'LOW_SILHOUETTE_MM',
    'MASK_KEY_POINTS',
    'NODE_PATTERNS',
    'ONLY_WHOLE',
    'PAINT_STALE',
    'PATTERNS',
    'RAW_SPARE',
    'RELAYER_KEYS',
    'RELAYER_MATS',
    'RENDERS',
    'REPO',
    'SHADE_CAP_MM',
    'SHADE_WRONG_SHARE',
    'SHEET_LAYOUT',
    'STAMP_CAVITY_DARK',
    'STAMP_CAVITY_MM',
    'STRIP_ON',
    'STRIP_S',
    'STRIP_T',
    'STUDIO_PRODUCT_STOPS',
    'STUDIO_PRODUCT_STRENGTH',
    'SVG_MASK_PX',
    'SWEEP_SEAM',
    'SWEEP_SEAM_TWIST',
    'TEXTURES',
    'TRIM_SKIP',
    'UPLOAD_TURN',
    'UV_COVERAGE_MIN',
    'UV_GIANT',
    'UV_PACK_ENOUGH',
    'UV_PACK_GAIN',
    'UV_PACK_ISLANDS',
    'UV_PACK_OVER_BOXES',
    'UV_PACK_PLAIN',
    'UV_PACK_SECONDS',
    'UV_PAD_PX',
    '_DEVICE',
    '_EDGE_CODE',
    '_GRAIN_U',
    '_MANIFOLD',
    '_PLANES',
    '_Y_TO_AXIS',
    '_Z_TO_Y',
    '_angle_held',
    '_args',
    '_bbox_overlap',
    '_bevel_checked',
    '_blur',
    '_bm_arrays',
    '_brief_tier',
    '_build_script',
    '_caller_script',
    '_chain_widths',
    '_close_tears',
    '_collapse_uv_giants',
    '_drop_micro_faces',
    '_endgrain',
    '_faces_in_order',
    '_fbm',
    '_file_bytes',
    '_fillet',
    '_gltf_declares_metal',
    '_grain_along_u',
    '_grandfathered',
    '_in_scope_piece',
    '_islands',
    '_local',
    '_low_guarded',
    '_made_by_kit_make',
    '_mesh_faults',
    '_mesh_faults_of',
    '_optimizing_built_master',
    '_pattern',
    '_png_side',
    '_read_mask_bpy',
    '_rel',
    '_repair_bm',
    '_replace',
    '_ring_points',
    '_rot',
    '_same_matrix',
    '_scratches',
    '_shrink',
    '_svg_mask',
    '_tagged_regions',
    '_two_sided_bm',
    '_wind_like_neighbours',
    '_wood',
    'calm_normals',
    'contextlib',
    'current_cycles_device',
    'cycles_device',
    'detect_blender_unit_scale',
    'edge_radius_input',
    'finish',
    'flat_view',
    'grain_axis',
    'json',
    'layer',
    'learned',
    'look',
    'math',
    'mm_to_units',
    'os',
    'profile',
    'rbx_conventions',
    'rbx_critic',
    'rbx_cutout',
    'rbx_cycleplay',
    'rbx_deform',
    'rbx_fidelity',
    'rbx_fracture',
    'rbx_judgeviews',
    'rbx_layers',
    'rbx_looks',
    'rbx_mask',
    'rbx_materials',
    'rbx_mech',
    'rbx_pack',
    'rbx_paint',
    'rbx_pbr',
    'rbx_plan',
    'rbx_poly',
    'rbx_precision',
    'rbx_profile',
    'rbx_project',
    'rbx_quality',
    'rbx_repair',
    'rbx_repeat',
    'rbx_scans',
    'rbx_score',
    'rbx_seams',
    'rbx_sizes',
    'rbx_stamps',
    'rbx_strew',
    'rbx_subd',
    'rbx_sweep',
    'rbx_through',
    'rbx_trim',
    'rbx_uvcheck',
    'rbx_validate',
    'rbx_wear',
    're',
    'real',
    'resolve_mm_per_unit',
    'sculpt_shapes',
    'studio_view',
    'sys',
    'time',
    'unit_scale',
    'units_to_mm',
    'zlib',
]
