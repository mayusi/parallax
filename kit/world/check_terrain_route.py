"""check_terrain_route.py — Terrain route provenance gate: verifies every heightmap uses
stream-power river incision or real DEM elevation, proved by re-running kit/world/terrain.py.
"""

import hashlib
import importlib.util
import json
import os
import sys

import numpy as np

_HERE = os.path.dirname(os.path.abspath(__file__))


def _load_sibling(name):
    mod_key = f"_kit_world_shared_{name}"
    cached = sys.modules.get(mod_key)
    if cached is not None:
        return cached
    spec = importlib.util.spec_from_file_location(mod_key, os.path.join(_HERE, f"{name}.py"))
    mod = importlib.util.module_from_spec(spec)
    sys.modules[mod_key] = mod
    spec.loader.exec_module(mod)
    return mod


_VOX = _load_sibling("check_voxels")
_LINTS = _load_sibling("check_lints")
_load_kit_module = _VOX._load_kit_module
_find_blueprint = _LINTS._find_blueprint

_TERRAIN_ROUTE_GRANDFATHERED = {
    ("kit/selftest/world/_selftest_valley.json", "8c5806fd85ff22eb55d57ec257dd0906bb231079"): "_selftest_valley.hm.json (2026-10-13)",
}
ROUTE_TOLERANCE = 0.05
RIVER_EFFECT_MIN = 0.03
DEM_FOLLOW_MIN = 0.6
ROUTE_CACHE = os.path.join("build", "worlds", "checks", "terrain_routes.json")
_ROUTE_PROOF = 2
_TERRAIN_PY = os.path.join(_HERE, "terrain.py")
_ROUTE_RULE = ("the route ruled out by terrain_route_v1 (\"the quality of the terrain is horrid\": "
               "noise + thermal erosion alone)")
_ROUTE_NOTE = "a route gate: it holds how the land is made; the look stays the owner's verdict"


def _heights_hash(hm):
    """SHA-1 of the heights as loaded (json.dumps)."""
    return hashlib.sha1(json.dumps(hm.get("heights")).encode()).hexdigest()


def _json_hash(obj):
    return hashlib.sha1(json.dumps(obj, sort_keys=True, default=str).encode()).hexdigest()


def _file_sha1(path):
    h = hashlib.sha1()
    with open(path, "rb") as fh:
        for chunk in iter(lambda: fh.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def _num(v):
    try:
        return float(v or 0)
    except (TypeError, ValueError):
        return 0.0


def _project_rel(path):
    try:
        return os.path.relpath(os.path.abspath(path)).replace(os.sep, "/")
    except ValueError:
        return os.path.abspath(path).replace(os.sep, "/")


def _game_root(bp_path):
    d = os.path.dirname(os.path.abspath(bp_path))
    if os.path.basename(d) == "worlds" and os.path.basename(os.path.dirname(d)) == "assets":
        return os.path.dirname(os.path.dirname(d))
    return None


def _active_game_root():
    name = (os.environ.get("KIT_GAME") or "").strip()
    if not name:
        try:
            with open(os.path.join("games", ".active"), encoding="utf-8") as fh:
                name = fh.read().strip()
        except OSError:
            name = ""
    if not name or name == "none" or not os.path.isdir(os.path.join("games", name)):
        return None
    return os.path.join("games", name)


def _resolve(rel, bases):
    if not isinstance(rel, str) or not rel:
        return None
    if os.path.isabs(rel):
        return rel if os.path.isfile(rel) else None
    for b in bases:
        if b is None:
            continue
        p = os.path.join(b, rel)
        if os.path.isfile(p):
            return p
    return None


def _recipe_file(rel, bases, hm_path, kind=None):
    """Resolve a recipe file (design or source image): as written, beside heightmap, or <stem>.design.json."""
    found = _resolve(rel, bases)
    if found or not isinstance(rel, str) or not rel:
        return found
    here = os.path.dirname(os.path.abspath(hm_path))
    cands = [os.path.join(here, os.path.basename(rel))]
    if kind == "design":
        cands.append(os.path.join(here, os.path.basename(hm_path).split(".")[0] + ".design.json"))
    return next((c for c in cands if os.path.isfile(c)), None)


def _dem_sidecar_ok(path):
    """Check whether path has a valid kit world dem sidecar recording source, bbox, and width_m."""
    try:
        with open(os.path.splitext(str(path))[0] + ".json", encoding="utf-8") as fh:
            m = json.load(fh)
    except (OSError, ValueError):
        return False
    if not isinstance(m, dict):
        return False
    box = m.get("bbox")
    return (isinstance(m.get("source"), str) and m["source"].strip() != "" and _num(m.get("width_m")) > 0
            and isinstance(box, list) and len(box) == 4 and all(isinstance(v, (int, float)) for v in box))


def _recipe_text(opts, how=None):
    base = "a design" if opts.get("design") else ("an image" if opts.get("from") else "noise")
    base += {"dem": " on a DEM", "from": " (a DEM)"}.get(how, "")
    bits = [base]
    if _num(opts.get("erosion")) > 0:
        bits.append(f"{_num(opts.get('erosion')):.0f} erosion droplets")
    if _num(opts.get("thermal")) > 0:
        bits.append(f"thermal erosion x{_num(opts.get('thermal')):.0f}")
    s = _num(opts.get("stream"))
    return " + ".join(bits) + (f", rivers (stream {s:g})" if s > 0 else ", no rivers")


def _route_of(opts, bases, hm_path):
    """Determine claimed route -> (route 'rivers'|'real land'|None, design_path, land_path, how)."""
    design = _recipe_file(opts.get("design"), bases, hm_path, "design") if opts.get("design") else None
    land, how = None, None
    if design:
        try:
            with open(design, encoding="utf-8") as fh:
                d = json.load(fh)
        except (OSError, ValueError):
            d = None
        dem = d.get("dem") if isinstance(d, dict) else None
        if isinstance(dem, dict) and isinstance(dem.get("file"), str) and dem["file"]:
            near = os.path.join(os.path.dirname(os.path.abspath(design)), dem["file"])
            land = dem["file"] if os.path.isfile(dem["file"]) else (near if os.path.isfile(near) else dem["file"])
            how = "dem"
    if land is None and opts.get("from"):
        img = _recipe_file(opts["from"], bases, hm_path)
        if img and _dem_sidecar_ok(img):
            land, how = img, "from"
    if _num(opts.get("stream")) > 0:
        return "rivers", design, land, how
    if land:
        return "real land", design, land, how
    return None, design, None, None


def _remake(hm, opts, design, bases, hm_path, route=None, land=None, how=None, timeout=900):
    """Prove a claimed route by re-running kit/world/terrain.py on the recorded recipe and checking
    that rivers carved >= RIVER_EFFECT_MIN or real DEM elevation correlates >= DEM_FOLLOW_MIN."""
    import shutil
    import subprocess
    import tempfile

    def fail(why):
        return {"ok": False, "max_dh": None, "why": why}

    if hm.get("made_by") != "kit/world/terrain.py":
        return fail(f"it was not made by kit world terrain (made_by {hm.get('made_by')!r}): no recipe to re-make")
    try:
        mine = np.asarray(hm.get("heights") or [], float)
    except (TypeError, ValueError):
        return fail("its heights are not all numbers")
    args = []
    for k, v in opts.items():
        if k in ("design", "from", "flat", "stamp", "sink") or isinstance(v, bool) or not isinstance(v, (int, float)):
            continue
        args += [f"--{k}", repr(float(v))]
    if opts.get("design"):
        if not design:
            return fail(f"its design {opts['design']} is missing")
        args += ["--design", os.path.abspath(design)]
    if opts.get("from"):
        img = _recipe_file(opts["from"], bases, hm_path)
        if not img:
            return fail(f"its source image {opts['from']} is missing")
        args += ["--from", os.path.abspath(img)]
    try:
        for f in opts.get("flat") or []:
            args += ["--flat", ",".join(repr(float(x)) for x in f)]
    except (TypeError, ValueError):
        return fail(f"its recorded flats are not [x, z, r] numbers: {opts.get('flat')!r}")
    laid_after = []
    recorded = opts.get("stamp")
    if recorded is not None:
        if not isinstance(recorded, list) or not all(isinstance(st, str) for st in recorded):
            return fail(f"its recorded stamps are not a list of texts: {recorded!r}")
        for st in recorded:
            if st.strip().endswith(",worked"):
                args += ["--stamp", st]
            else:
                laid_after += ["--stamp", st]
    sunk = opts.get("sink")
    if sunk is not None:
        if not isinstance(sunk, list) or not all(isinstance(st, str) for st in sunk):
            return fail(f"its recorded sinks are not a list of texts: {sunk!r}")
        for st in sunk:
            args += ["--sink", st]
    tmp = tempfile.mkdtemp(prefix="kit_terrain_route_")

    def make(extra, tag):
        out = os.path.join(tmp, f"{tag}.hm.json")
        try:
            r = subprocess.run([sys.executable, _TERRAIN_PY, out] + args + extra + ["--no-paint"], capture_output=True,
                               text=True, timeout=timeout)
        except subprocess.TimeoutExpired:
            return None, f"kit/world/terrain.py did not finish re-making it in {timeout} s"
        if r.returncode != 0 or not os.path.isfile(out):
            tail = ((r.stderr or "").strip().splitlines() or (r.stdout or "").strip().splitlines() or ["?"])[-1][:160]
            return None, f"kit/world/terrain.py could not re-make it ({tail})"
        with open(out, encoding="utf-8") as fh:
            again = json.load(fh)
        return again, None

    try:
        again, why = make(laid_after, "remade")
        if why:
            return fail(why)
        theirs = np.asarray(again.get("heights") or [], float)
        if mine.size == 0 or mine.shape != theirs.shape or (hm.get("nx"), hm.get("nz")) != (again.get("nx"), again.get("nz")):
            return {"ok": False, "max_dh": None, "why": None, "grid": f"{again.get('nx')}x{again.get('nz')} instead of {hm.get('nx')}x{hm.get('nz')}"}
        dh = float(np.max(np.abs(mine - theirs)))
        proof = {"ok": dh <= ROUTE_TOLERANCE, "max_dh": round(dh, 3), "why": None}
        if not proof["ok"]:
            return proof
        if route == "rivers":
            wet, why = make(["--erosion", "0", "--thermal", "0"], "rivers_only")
            dry, why2 = (None, why) if why else make(["--stream", "0", "--erosion", "0", "--thermal", "0"], "no_rivers")
            if why or why2:
                return fail(why or why2)
            a = np.asarray(wet.get("heights") or [], float)
            b = np.asarray(dry.get("heights") or [], float)
            if a.size == 0 or a.shape != b.shape:
                return fail("its recipe without erosion gives another grid")
            cut = float(np.mean(np.abs(a - b)))
            share = cut / (float(a.max() - a.min()) or 1.0)
            proof["cut"], proof["effect"] = round(cut, 2), round(share, 4)
            if share < RIVER_EFFECT_MIN:
                proof["ok"] = False
                proof["fault"] = (f"its river step barely carved the land: on its own it cuts only {cut:.2f} studs on average "
                                  f"({share * 100:.1f} % of the relief; the kit's river recipe, stream 80 / streamK 0.015, cuts "
                                  f"6-25 %, the floor is {RIVER_EFFECT_MIN * 100:.0f} %) - a token stream")
        elif route == "real land":
            if not _dem_sidecar_ok(land):
                proof["ok"] = False
                proof["fault"] = (f"{os.path.basename(str(land))} has no kit world dem sidecar (source, bbox, width_m): only "
                                  "elevation fetched by kit world dem counts as real land")
            else:
                n = int(_num(hm.get("nx")))
                try:
                    if how == "dem":
                        base, _ = _load_kit_module("dem").load(land, n)
                    else:
                        base = _load_kit_module("terrain").from_image(land, n)
                    base = np.asarray(base, float).ravel()
                except Exception as e:
                    return fail(f"its elevation {os.path.basename(str(land))} cannot be read ({type(e).__name__})")
                ok_std = base.size == mine.size and base.std() > 0 and mine.std() > 0
                r = float(np.corrcoef(base, mine)[0, 1]) if ok_std else 0.0
                proof["follow"] = round(r, 3)
                if not r >= DEM_FOLLOW_MIN:
                    proof["ok"] = False
                    proof["fault"] = (f"its heights follow the elevation by only r = {r:.2f} (the floor is {DEM_FOLLOW_MIN}): the "
                                      "noise and shapes on top make this land, not the real elevation")
        return proof
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


def _route_cache_load(path):
    try:
        with open(path, encoding="utf-8") as fh:
            c = json.load(fh)
        return c if isinstance(c, dict) else {}
    except (OSError, ValueError):
        return {}


def _route_cache_save(path, new):
    if not new:
        return
    tmp = f"{path}.{os.getpid()}.tmp"
    try:
        os.makedirs(os.path.dirname(path) or ".", exist_ok=True)
        cur = _route_cache_load(path)
        cur.update(new)
        with open(tmp, "w", encoding="utf-8") as fh:
            json.dump(cur, fh, indent=1, sort_keys=True)
        os.replace(tmp, path)
    except OSError:
        pass
    finally:
        try:
            if os.path.exists(tmp):
                os.remove(tmp)
        except OSError:
            pass


def terrain_route(world_path, name, blueprint=None, cache_path=None, use_cache=True, remake_fn=None):
    """Verify every heightmap in a blueprint uses rivers (stream > 0) or real DEM elevation,
    proved by re-making it with kit/world/terrain.py. Returns ([errors], [warnings], {stats})."""
    import time

    remake = remake_fn or _remake
    bp_path = blueprint if isinstance(blueprint, str) and os.path.isfile(blueprint) else _find_blueprint(world_path, name)
    if not bp_path:
        return [], [], {}
    try:
        with open(bp_path, encoding="utf-8") as fh:
            bp = json.load(fh)
    except (OSError, ValueError):
        return [], [], {}
    terr = bp.get("terrain") if isinstance(bp, dict) else None
    if not isinstance(terr, list):
        return [], [], {}
    bp_rel = _project_rel(bp_path)
    bases = [_game_root(bp_path), _active_game_root(), "", os.path.dirname(os.path.abspath(bp_path))]
    cache = None if use_cache else {}
    new = {}
    errors, warns, rows = [], [], []
    for i, t in enumerate(terr):
        if not isinstance(t, dict):
            continue
        g = t.get("ground")
        if isinstance(g, dict):
            noise = g.get("noise") if isinstance(g.get("noise"), dict) else {}
            amp = _num(noise.get("amplitude"))
            samples = g.get("samples")
            if isinstance(samples, dict) and samples.get("heights") is not None:
                what = "carries its own heights (samples) and no recorded recipe"
            elif amp != 0:
                what = f"makes its relief from noise (amplitude {amp:g})"
            else:
                continue
            gsha = _json_hash(g)
            label = f"ground #{i + 1}{' (far ring)' if g.get('backdrop') else ''}"
            msg = f"terrain {label} {what} - {_ROUTE_RULE}"
            gfix = ("keep a ground flat (no noise), or make the land with kit world terrain on the river route (--stream 80 "
                    "--streamK 0.015) or from real land (a design \"dem\": kit world dem)")
            row = {"source": f"ground #{i + 1}", "content_sha1": gsha, "route": None}
            if (bp_rel, gsha) in _TERRAIN_ROUTE_GRANDFATHERED:
                warns.append(f"improve: {msg}; grandfathered by its content (made before this gate, 2026-11-10): changed, "
                             f"it must take the route - {gfix}")
                row["grandfathered"] = True
            else:
                errors.append(f"design: {msg}; {gfix}. ({_ROUTE_NOTE})")
            rows.append(row)
            continue
        op = t.get("heightmap")
        if not isinstance(op, dict):
            continue
        src = op.get("source")
        label = f"{src}{' (far ring)' if op.get('backdrop') else ''}"
        path = _resolve(src, bases)
        hm = None
        if path:
            try:
                with open(path, encoding="utf-8") as fh:
                    hm = json.load(fh)
            except (OSError, ValueError):
                hm = None
        if not isinstance(hm, dict) or not isinstance(hm.get("heights"), list):
            where = "cannot be read as a heightmap" if path else "cannot be found where the compiler looks (the blueprint's game, the active game, the project)"
            errors.append(f"design: terrain {label}: its heightmap {where} - its route cannot be checked; fix the source and "
                          f"re-compile the world. ({_ROUTE_NOTE})")
            rows.append({"source": src, "route": None, "missing": True})
            continue
        opts = hm.get("options") if isinstance(hm.get("options"), dict) else {}
        hsha = _heights_hash(hm)
        stem = os.path.basename(path).split(".")[0]
        fix = (f"re-make it on the river route (lune run kit world terrain {stem} --stream 80 --streamK 0.015"
               + (f" --design {opts['design']}" if isinstance(opts.get("design"), str) else "")
               + ") or from real land (a design \"dem\": kit world dem)")
        route, design, land, how = _route_of(opts, bases, path)
        row = {"source": src, "heights_sha1": hsha, "route": route}
        if route is None:
            notes = ""
            if opts.get("design") and not design:
                notes += f"; its design {opts['design']} is missing, so no \"dem\" can be seen"
            if opts.get("from"):
                notes += "; its base image has no kit world dem sidecar, so it is not real elevation"
            msg = f"terrain {label} was made without rivers or real elevation ({_recipe_text(opts)}{notes}) - {_ROUTE_RULE}"
            if (bp_rel, hsha) in _TERRAIN_ROUTE_GRANDFATHERED:
                warns.append(f"improve: {msg}; grandfathered by its heights' hash (made before this gate, 2026-11-10): "
                             f"re-made, or used in another world, it must take the route - {fix}")
                row["grandfathered"] = True
            else:
                errors.append(f"design: {msg}; {fix}. ({_ROUTE_NOTE})")
            rows.append(row)
            continue
        if cache is None:
            cache = _route_cache_load(cache_path or ROUTE_CACHE)
        try:
            key = _json_hash({
                "v": _ROUTE_PROOF, "route": route, "how": how, "heights": hsha, "nx": hm.get("nx"), "nz": hm.get("nz"),
                "recipe": opts, "design": _file_sha1(design) if design else None,
                "land": _file_sha1(land) if land and os.path.isfile(str(land)) else land,
            })
        except OSError as e:
            key, proof = None, {"ok": False, "max_dh": None, "why": f"its design / elevation cannot be read ({e})"}
        else:
            proof = cache.get(key)
        row["cached"] = key is not None and proof is not None
        if key is not None and proof is None:
            proof = remake(hm, opts, design, bases, path, route, land, how)
            if proof.get("why") is None:
                proof["terrain_py"] = _file_sha1(_TERRAIN_PY)[:12]
                proof["curve_py"] = _file_sha1(os.path.join(_HERE, "curve.py"))[:12]
                proof["date"] = time.strftime("%Y-%m-%d")
                cache[key] = proof
                if use_cache:
                    new[key] = proof
        row["proved"] = bool(proof.get("ok"))
        for k in ("max_dh", "effect", "follow"):
            if k in proof:
                row[k] = proof[k]
        if not proof.get("ok"):
            claim = f"terrain {label} claims the {route} route ({_recipe_text(opts, how)})"
            if proof.get("why"):
                errors.append(f"design: {claim} but it cannot be proved: {proof['why']}; {fix}. ({_ROUTE_NOTE})")
            elif proof.get("fault"):
                errors.append(f"design: {claim} but {proof['fault']}; {fix}. ({_ROUTE_NOTE})")
            else:
                apart = f"a {proof['grid']} grid" if proof.get("grid") else f"heights up to {proof.get('max_dh')} studs apart"
                errors.append(f"design: {claim} but its heights do not come from that recipe: kit/world/terrain.py re-run on it "
                              f"gives {apart} (a recipe in the metadata is proved, never trusted); {fix}. ({_ROUTE_NOTE})")
        rows.append(row)
    if use_cache:
        _route_cache_save(cache_path or ROUTE_CACHE, new)
    return errors, warns, {"terrain_routes": rows}
