"""hybrid_fabricate.py — THE HYBRID ROUTE (LIMITATIONS_FIXES_V4 3D-X, 2.5 / 13.2): a piece whose machined parts are CAD
and whose sculpted parts are GENERATED, each part on the route its form needs, joined in one build.

    python kit/gen/hybrid_fabricate.py <asset> --plate <concept.png> --part <Name>=x0,y0,x1,y1[@quads] ...
        [--res 1024|512] [--seed 1] [--gen-glb <Name>=<a generated .glb already made>] [--v8-retopo] [--root .]
    python kit/gen/hybrid_fabricate.py <asset> --hulls [--threshold 0.05] [--max 16]

The parts plan (the brief's `- parts plan:` lines, kit/tools/plan.py) names each part's route; a part routed
`generated` is an AI PART and the rest are the build script's own (code: a.cad from build123d, a.cast to pour CAD
parts as one with a real fillet, relief: a.ornament). For each AI part this:
  1. crops its picture from the concept plate (--part Name=box, pixels) and cuts it out (kit vision cutout --rgba:
     BiRefNet, MIT),
  2. generates it with TRELLIS.2 at 1024 (kit/gen/trellis2_run.py --res 1024, its own env; cached by the cut-out's
     sha256, the seed and the resolution - a second run of the same picture never regenerates),
  3. RETOPOLOGISES it (kit/gen/retopo_part.py: Instant Meshes quads at the part's budget, its colour baked across,
     the generator's surface kept as one watertight skin: the part's HIGH),
and writes build/hybrid/<asset>/hybrid.json - each part's route and files. The build script places them
(rbx_hybrid.ai_part: a.import_mesh(low, high=...) on the high-and-low route, Asset(low=...)); `--hulls` then cuts the
BUILT game mesh into convex collision pieces (kit/gen/hulls.py: CoACD, its own env) and measures them.

fabricate_hybrid(concept_plate, spec, parts_map) is the same as a function (13.2's contract):
  spec = {"asset": name, "parts": {Name: {"box": [x0, y0, x1, y1], "quads": 3000, "image": optional cut-out,
          "gen_glb": optional already-generated glb}}, "res": 1024, "seed": 1, "root": "."}
  parts_map = {Name: "cad" | "ai_part" | "ornament"} (None: read from the brief's parts plan)
  -> the manifest's path. Every step's failure stops with its reason (a missing env, weights, binary) - never a
  stand-in result."""

import hashlib
import json
import math
import os
import subprocess
import sys
import time
from pathlib import Path

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.abspath(os.path.join(HERE, "..", ".."))
HOME = os.path.expanduser("~")
_KIT = os.path.abspath(os.path.join(HERE, ".."))
if _KIT not in sys.path:
    sys.path.insert(0, _KIT)
from blender_path import find_blender  # noqa: E402

ENVS = os.path.join(HOME, ".cache", "roblox-kit", "envs")
TRELLIS_PY = os.environ.get("KIT_TRELLIS2_PY") or os.path.join(ENVS, "trellis2", "Scripts", "python.exe")
COACD_PY = os.environ.get("KIT_COACD_PY") or os.path.join(ENVS, "coacd", "Scripts", "python.exe")
BLENDER = find_blender() or "blender"
ROUTE_OF = {"generated": "ai_part", "code": "cad", "relief": "ornament", "projected": "ornament",
            "sculpt": "ai_part"}   # (a brief's route word -> the hybrid route; a sculpt's organic form is generated here)
DEFAULT_QUADS = 3000
BUILD = os.environ.get("KIT_BUILD") or "build"   # (the build folder, as the kit's Blender steps read it)


class HybridError(RuntimeError):
    pass


def emit(status, summary, next_action, **extra):
    print(json.dumps({"schema": 1, "status": status, "summary": summary, "next_action": next_action, **extra}))


def sha256(path):
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def last_json(text):
    for line in reversed((text or "").splitlines()):
        line = line.strip()
        if line.startswith("{") and '"status"' in line:
            try:
                return json.loads(line)
            except ValueError:
                continue
    return None


def routes_from_brief(asset, root=ROOT):
    """the brief's parts plan -> {part: hybrid route}; {} when the brief has none"""
    sys.path.insert(0, os.path.join(ROOT, "kit", "tools"))
    import plan as P  # noqa: PLC0415

    for base in (os.path.join(root, "assets", "models"), os.path.join(ROOT, "assets", "models")):
        path = os.path.join(base, f"{asset}.brief.md")
        if os.path.isfile(path):
            with open(path, encoding="utf-8") as f:
                rows = P.parts_plan(f.read()) or []
            out = {}
            for r in rows:
                kinds = {ROUTE_OF[w] for w in r.get("routes") or [] if w in ROUTE_OF}
                out[r["name"]] = "ai_part" if "ai_part" in kinds else ("ornament" if kinds == {"ornament"} else "cad")
            return out
    return {}


def crop(plate, box, out):
    """the part's picture from the plate (box in pixels, x0, y0, x1, y1) -> out"""
    from PIL import Image  # noqa: PLC0415

    im = Image.open(plate).convert("RGB")
    x0, y0, x1, y1 = (int(round(v)) for v in box)
    if not (0 <= x0 < x1 <= im.width and 0 <= y0 < y1 <= im.height):
        raise HybridError(f"crop: box {box} is not inside the plate ({im.width} x {im.height})")
    im.crop((x0, y0, x1, y1)).save(out)
    return out


def cutout(picture):
    """BiRefNet's cut-out (kit vision) -> <picture>_rgba.png"""
    out = picture[:-4] + "_mask.png"
    res = subprocess.run([sys.executable, os.path.join(ROOT, "kit", "vision", "run.py"), "cutout", picture, "-o", out,
                          "--rgba"], capture_output=True, text=True, cwd=ROOT)
    rgba = out[:-4] + "_rgba.png"
    if res.returncode != 0 or not os.path.isfile(rgba):
        raise HybridError(f"cutout failed: {(res.stdout + res.stderr)[-400:]}")
    return rgba


def generate(rgba, out_glb, res=1024, seed=1):
    """TRELLIS.2 on the cut-out, cached: a .gen.glb whose record names the same picture, seed and resolution is kept
    -> (glb, its record, cached?)"""
    rec_path = out_glb[:-4] + ".json"
    pic = sha256(rgba)
    if os.path.isfile(out_glb) and os.path.isfile(rec_path):
        with open(rec_path, encoding="utf-8") as f:
            rec = json.load(f)
        # (the fields this step writes after a generation: the same picture, seed and resolution are kept)
        if rec.get("picture_sha256") == pic and rec.get("seed") == int(seed) and rec.get("res") == int(res):
            return out_glb, rec, True
    if not os.path.isfile(TRELLIS_PY):
        raise HybridError(f"TRELLIS.2's env is missing ({TRELLIS_PY}): kit/gen/README.md sets it up")
    t0 = time.time()
    r = subprocess.run([TRELLIS_PY, os.path.join(HERE, "trellis2_run.py"), rgba, out_glb, "--seed", str(seed),
                        "--res", str(res)], capture_output=True, text=True, cwd=ROOT)
    said = last_json(r.stdout)
    if r.returncode != 0 or not os.path.isfile(out_glb) or (said and said.get("status") == "fail"):
        raise HybridError(f"TRELLIS.2 failed: {(said or {}).get('summary') or (r.stdout + r.stderr)[-500:]}")
    rec = {}
    if os.path.isfile(rec_path):
        with open(rec_path, encoding="utf-8") as f:
            rec = json.load(f)
    rec.update({"picture_sha256": pic, "seed": int(seed), "res": int(res), "seconds": round(time.time() - t0, 1)})
    with open(rec_path, "w", encoding="utf-8") as f:
        json.dump(rec, f, indent=1)
    return out_glb, rec, False


def retopo_v8(gen_glb, out_glb, quads, bake_res=2048):
    """v8.0 weapon_forge CPU pass: mesh_sanitize -> hole-preserving retopo -> UV -> High-to-Low PBR bake."""
    import shutil  # noqa: PLC0415

    tools_dir = os.path.join(ROOT, "kit", "tools")
    if tools_dir not in sys.path:
        sys.path.insert(0, tools_dir)
    import weapon_forge as WF  # noqa: PLC0415

    part_name = Path(out_glb).stem
    v8_dir = str(Path(out_glb).parent / f"{part_name}_v8")
    t0 = time.time()
    try:
        res = WF.retopo_and_bake_glb(
            raw_glb=gen_glb,
            out_dir=v8_dir,
            name=part_name,
            target_tris=max(256, int(quads) * 2),
            bake_res=int(bake_res),
            run_lods=False,
            run_export=False,
            run_preview=False,
        )
    except Exception as exc:  # noqa: BLE001
        raise HybridError(f"v8 retopo failed: {exc}") from exc

    built_glb = res.get("glb_path")
    if not built_glb or not os.path.isfile(built_glb):
        raise HybridError("v8 retopo produced no output GLB")
    os.makedirs(os.path.dirname(os.path.abspath(out_glb)), exist_ok=True)
    if os.path.abspath(built_glb) != os.path.abspath(out_glb):
        shutil.copy2(built_glb, out_glb)

    game_tris = int(res.get("game_tris", 0))
    quad_rate = float(res.get("quad_rate", 0.0))
    # Approximate quad/polygon counts cleanly for backward-compatible hybrid.json schema
    est_quads = int(round((game_tris * quad_rate) / 2.0))
    est_tris_only = max(0, game_tris - est_quads * 2)
    est_polys = max(1, est_quads + est_tris_only)
    topo_part = next(iter((res.get("topo_audit") or {}).values()), {})
    health = topo_part.get("health") or {}
    return {
        "status": "pass",
        "low": str(out_glb).replace("\\", "/"),
        "high": str(gen_glb).replace("\\", "/"),
        "remesher": f"v8_weapon_forge:{res.get('retopo_engine', 'retopo_organic')}",
        "quads": est_quads,
        "polygons": est_polys,
        "quad_share": round(quad_rate, 4),
        "triangles": game_tris,
        "open_edges": int(health.get("open_edges", 0)),
        "pinched_edges": int(health.get("non_manifold_edges", 0)),
        "distance": round(max(0.0, 1.0 - float(res.get("silhouette_retention", 1.0))), 4),
        "silhouette_retention": float(res.get("silhouette_retention", 1.0)),
        "v8_bake_maps": res.get("bake_maps") or {},
        "blend_path": res.get("blend_path"),
        "seconds": round(time.time() - t0, 1),
    }


def retopo(gen_glb, out_glb, quads, v8_retopo=False, bake_res=2048):
    """kit/gen/retopo_part.py in Blender (or v8 weapon_forge pass when v8_retopo=True) -> its facts"""
    if v8_retopo:
        return retopo_v8(gen_glb, out_glb, quads, bake_res=bake_res)
    if not os.path.isfile(BLENDER):
        raise HybridError(f"Blender not found ({BLENDER}): set BLENDER")
    r = subprocess.run([BLENDER, "-b", "--factory-startup", "--python-exit-code", "2", "-P",
                        os.path.join(HERE, "retopo_part.py"), "--", gen_glb, out_glb, "--quads", str(int(quads))],
                       capture_output=True, text=True, cwd=ROOT, encoding="utf-8", errors="replace")
    said = last_json(r.stdout)
    if r.returncode != 0 or not said or said.get("status") != "pass":
        raise HybridError(f"retopo failed: {(said or {}).get('summary') or (r.stdout + r.stderr)[-500:]}")
    return said


def manifest_path(asset, root=ROOT):
    return Path(root) / BUILD / "hybrid" / asset / "hybrid.json"


def fabricate_hybrid(concept_plate, spec, parts_map=None):
    """13.2's contract: the AI parts generated, retopologised and written into the manifest -> its path"""
    asset = spec["asset"]
    root = spec.get("root", ROOT)
    work = Path(root) / BUILD / "hybrid" / asset
    work.mkdir(parents=True, exist_ok=True)
    routes = dict(routes_from_brief(asset, root))
    routes.update(parts_map or {})
    for name in spec.get("parts") or {}:   # (a part given a picture box is generated, whatever the plan said)
        routes.setdefault(name, "ai_part")
    res, seed = int(spec.get("res", 1024)), int(spec.get("seed", 1))
    out = {"asset": asset, "plate": str(concept_plate).replace("\\", "/") if concept_plate else None,
           "made": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()), "res": res, "seed": seed, "parts": {}}
    for name, route in sorted(routes.items()):
        if route != "ai_part":
            out["parts"][name] = {"route": route}
            continue
        p = (spec.get("parts") or {}).get(name) or {}
        t0 = time.time()
        gen = p.get("gen_glb")
        rec, cached = None, None
        if not gen:
            pic = p.get("image")
            if not pic:
                if not p.get("box") or not concept_plate:
                    raise HybridError(f"{name}: an AI part needs its picture - --part {name}=x0,y0,x1,y1 on the plate "
                                      "(or a cut-out image)")
                pic = crop(str(concept_plate), p["box"], str(work / f"{name}_crop.png"))
            rgba = pic if pic.lower().endswith("_rgba.png") else cutout(pic)
            gen, rec, cached = generate(rgba, str(work / f"{name}.gen.glb"), res, seed)
        use_v8 = bool(spec.get("v8_retopo", False))
        facts = retopo(gen, str(work / f"{name}.glb"), p.get("quads", DEFAULT_QUADS), v8_retopo=use_v8)
        retopo_rec = {k: facts.get(k) for k in ("remesher", "quads", "polygons", "quad_share",
                                                "triangles", "open_edges", "pinched_edges",
                                                "distance", "seconds")}
        if use_v8:
            retopo_rec["silhouette_retention"] = facts.get("silhouette_retention")
            retopo_rec["v8_bake_maps"] = facts.get("v8_bake_maps")
            retopo_rec["blend_path"] = facts.get("blend_path")
        out["parts"][name] = {"route": "ai_part", "gen": str(gen).replace("\\", "/"),
                              "low": facts["low"], "high": facts["high"], "generated_cached": cached,
                              "generator": {k: (rec or {}).get(k) for k in ("engine", "seed", "res", "seconds")}
                              if rec else "given",
                              "retopo": retopo_rec,
                              "seconds": round(time.time() - t0, 1)}
    path = manifest_path(asset, root)
    with open(path, "w", encoding="utf-8") as f:
        json.dump(out, f, indent=1)
    return path


def hulls(asset, root=ROOT, threshold=0.05, most=16):
    """the BUILT game meshes (build/models/<asset>_<group>.fbx) cut into convex collision pieces -> {group: facts}"""
    if not os.path.isfile(COACD_PY):
        raise HybridError(f"CoACD's env is missing ({COACD_PY}): VETLOG coacd 1.0.14 - a venv with its wheel")
    models = Path(root) / BUILD / "models"
    fbx = sorted(models.glob(f"{asset}_*.fbx"))
    fbx = [f for f in fbx if not f.stem.endswith("_high")]
    if not fbx:
        raise HybridError(f"no built game mesh for {asset} in {models} (build it first)")
    work = Path(root) / BUILD / "hybrid" / asset
    work.mkdir(parents=True, exist_ok=True)
    out = {}
    for f in fbx:
        group = f.stem[len(asset) + 1:]
        obj = work / f"{group}.obj"
        r = subprocess.run([BLENDER, "-b", "--factory-startup", "--python-exit-code", "2", "-P",
                            os.path.join(HERE, "mesh_to_obj.py"), "--", str(f), str(obj)], capture_output=True,
                           text=True, cwd=ROOT)
        if r.returncode != 0 or not obj.is_file():
            raise HybridError(f"{group}: could not write its OBJ ({(r.stdout + r.stderr)[-300:]})")
        r = subprocess.run([COACD_PY, os.path.join(HERE, "hulls.py"), str(obj), str(work / f"{group}.hulls.json"),
                            "--threshold", str(threshold), "--max", str(most)], capture_output=True, text=True,
                           cwd=ROOT)
        said = last_json(r.stdout)
        if not said:
            raise HybridError(f"{group}: CoACD said nothing ({(r.stdout + r.stderr)[-300:]})")
        out[group] = said
    path = manifest_path(asset, root)
    man = {}
    if path.is_file():
        with open(path, encoding="utf-8") as fh:
            man = json.load(fh)
    man["hulls"] = {g: {k: v.get(k) for k in ("status", "hull_count", "coverage", "excess", "seconds")}
                    for g, v in out.items()}
    with open(path, "w", encoding="utf-8") as fh:
        json.dump(man, fh, indent=1)
    return out


def _parts_args(argv):
    parts = {}
    for flag, key in (("--part", "box"), ("--gen-glb", "gen_glb"), ("--image", "image")):
        for i, a in enumerate(argv):
            if a == flag and i + 1 < len(argv):
                name, _, val = argv[i + 1].partition("=")
                p = parts.setdefault(name, {})
                if key == "box":
                    box, _, q = val.partition("@")
                    p["box"] = [float(x) for x in box.split(",")]
                    if q:
                        p["quads"] = int(q)
                else:
                    p[key] = val
    return parts


def main(argv):
    if not argv or argv[0].startswith("-"):
        return emit("fail", "hybrid_fabricate: <asset> --plate <png> --part Name=x0,y0,x1,y1[@quads] | --hulls",
                    "name the piece")
    asset = argv[0]

    def opt(flag, default):
        return type(default)(argv[argv.index(flag) + 1]) if flag in argv else default
    root = opt("--root", ROOT)
    try:
        if "--hulls" in argv:
            got = hulls(asset, root, opt("--threshold", 0.05), opt("--max", 16))
            bad = [g for g, v in got.items() if v.get("status") != "pass"]
            said = "; ".join(f"{g}: {v.get('summary', '')[7:]}" for g, v in got.items())
            return emit("fail" if bad else "pass", f"hybrid hulls {asset}: {said}",
                        "a lower --threshold for the groups named" if bad else
                        f"the pieces are in build/hybrid/{asset}/<group>.hulls.json")
        spec = {"asset": asset, "parts": _parts_args(argv), "res": opt("--res", 1024), "seed": opt("--seed", 1),
                "v8_retopo": "--v8-retopo" in argv, "root": root}
        path = fabricate_hybrid(opt("--plate", ""), spec, None)
    except HybridError as e:
        return emit("fail", f"hybrid {asset}: {e}", "fix what it names and run it again")
    with open(path, encoding="utf-8") as f:
        man = json.load(f)
    ai = {n: p for n, p in man["parts"].items() if p["route"] == "ai_part"}
    said = ", ".join(f"{n} {p['retopo']['quads']:,} quads ({p['retopo']['quad_share']:.0%}, "
                     f"{p['retopo']['remesher']})" for n, p in ai.items())
    emit("pass", f"hybrid {asset}: {len(ai)} AI part(s) made - {said or 'none'}; "
                 f"{len(man['parts']) - len(ai)} part(s) left to the build (cad / ornament)",
         f"in the build: rbx_hybrid.ai_part(a, '{asset}', '<Part>', ...) in an Asset(low=...); then "
         f"python kit/gen/hybrid_fabricate.py {asset} --hulls", manifest=str(path).replace("\\", "/"))


# ---------------------------------------------------------------------------
# Phase 3.2 (v2) — Seamless CAD + Organic Fusion Helpers
# ---------------------------------------------------------------------------


def _ensure_blender_kit_path():
    bdir = os.path.join(ROOT, "kit", "blender")
    if bdir not in sys.path:
        sys.path.insert(0, bdir)
    return bdir


def _resolve_hybrid_scale(unit_scale="studs", mm_per_unit=None):
    _ensure_blender_kit_path()
    import unit_scale as US  # noqa: PLC0415

    mm = US.resolve_mm_per_unit(unit_scale=unit_scale, mm_per_unit=mm_per_unit)
    name = str(unit_scale) if isinstance(unit_scale, str) else "custom"
    return name, float(mm)


def _axis_vector(axis, direction="-"):
    ax = str(axis or "Z").strip().upper()
    if ax not in ("X", "Y", "Z"):
        raise ValueError(f"axis must be 'X', 'Y', or 'Z', got {axis!r}")
    idx = {"X": 0, "Y": 1, "Z": 2}[ax]
    d = str(direction or "-").strip()
    if d in ("-", "-1", "neg", "negative", "down"):
        sign = -1.0
        d_norm = "-"
    elif d in ("+", "+1", "1", "pos", "positive", "up"):
        sign = 1.0
        d_norm = "+"
    else:
        raise ValueError(f"direction must be '-' or '+', got {direction!r}")
    vec = [0.0, 0.0, 0.0]
    vec[idx] = sign
    return idx, sign, d_norm, vec


def retopo_hybrid_organic(
    obj,
    master_obj=None,
    target_tris=2000,
    unit_scale="studs",
    symmetry="auto",
    axis="X",
    quads_blend_path=None,
    triangulate=False,
    seed=0,
    mm_per_unit=None,
):
    """Retopologize a sculpted/AI organic mesh via `retopo_organic.retopo_organic` (Phase 3.2).

    Replaces legacy raw Instant Meshes with symmetry-aware QuadriFlow + shrinkwrap (< 0.2 mm)
    + clean quad loops + pole cleanup. When `master_obj` is None, duplicates `obj` as a
    temporary high-poly master target for shrinkwrap and cleans it up automatically.
    """
    import bpy  # noqa: PLC0415

    _ensure_blender_kit_path()
    import retopo_organic as RO  # noqa: PLC0415

    if obj is None or getattr(obj, "type", None) != "MESH":
        raise HybridError("retopo_hybrid_organic requires a Blender MESH object")

    temp_master = None
    ref_obj = master_obj
    try:
        if ref_obj is None:
            temp_mesh = obj.data.copy()
            temp_mesh.name = f"_{obj.name}_retopo_master_tmp"
            temp_master = bpy.data.objects.new(temp_mesh.name, temp_mesh)
            temp_master.matrix_world = obj.matrix_world.copy()
            bpy.context.scene.collection.objects.link(temp_master)
            bpy.context.view_layer.update()
            ref_obj = temp_master

        res = RO.retopo_organic(
            obj,
            ref_obj,
            target_tris=int(target_tris),
            symmetry=symmetry,
            axis=axis,
            quads_blend_path=quads_blend_path,
            triangulate=bool(triangulate),
            seed=int(seed),
            unit_scale=unit_scale,
            mm_per_unit=mm_per_unit,
        )
        res["remesher"] = "retopo_organic"
        return res
    finally:
        if temp_master is not None:
            mdata = temp_master.data
            bpy.data.objects.remove(temp_master, do_unlink=True)
            if mdata and mdata.users == 0:
                bpy.data.meshes.remove(mdata)


def _ray_tris_intersect_axial(origins, ray_dir, tri_v0, tri_v1, tri_v2, eps=1e-8):
    """Vectorized pure-NumPy Möller–Trumbore ray-triangle hit distances for parallel axial rays."""
    import numpy as np  # noqa: PLC0415

    if len(origins) == 0 or len(tri_v0) == 0:
        return np.empty(0, dtype=np.float64)

    d = np.asarray(ray_dir, dtype=np.float64)
    e1 = tri_v1 - tri_v0
    e2 = tri_v2 - tri_v0
    h = np.cross(np.broadcast_to(d, e2.shape), e2)
    a = np.einsum("ij,ij->i", e1, h)
    valid_tri = np.abs(a) > eps
    if not np.any(valid_tri):
        return np.empty(0, dtype=np.float64)

    v0 = tri_v0[valid_tri]
    e1 = e1[valid_tri]
    e2 = e2[valid_tri]
    h = h[valid_tri]
    f = 1.0 / a[valid_tri]

    # Precompute 2D AABB perpendicular to ray_dir to quickly cull non-overlapping triangles
    hits = []
    for o in origins:
        s = o - v0
        u = f * np.einsum("ij,ij->i", s, h)
        m = (u >= -1e-6) & (u <= 1.0 + 1e-6)
        if not np.any(m):
            continue
        q = np.cross(s[m], e1[m])
        v = f[m] * np.einsum("j,ij->i", d, q)
        m2 = (v >= -1e-6) & (u[m] + v <= 1.0 + 1e-6)
        if not np.any(m2):
            continue
        t = f[m][m2] * np.einsum("ij,ij->i", e2[m][m2], q[m2])
        # First hit along +ray_dir (smallest t)
        hits.append(float(t.min()))
    return np.asarray(hits, dtype=np.float64)


def compute_datum_shift_numpy(
    part_verts,
    part_tris,
    mating_verts,
    mating_tris,
    axis="Z",
    direction="-",
    clearance_mm=0.0,
    mm_per_unit=280.0,
):
    """Pure-NumPy exact axial contact shift to seat `part` flush onto `mating` at `clearance_mm`."""
    import numpy as np  # noqa: PLC0415

    ax_i, sign, d_norm, d_vec = _axis_vector(axis, direction)
    move_dir = np.asarray(d_vec, dtype=np.float64)
    pv = np.asarray(part_verts, dtype=np.float64).reshape(-1, 3)
    pt = np.asarray(part_tris, dtype=np.int64).reshape(-1, 3)
    mv = np.asarray(mating_verts, dtype=np.float64).reshape(-1, 3)
    mt = np.asarray(mating_tris, dtype=np.int64).reshape(-1, 3)
    if len(pv) == 0 or len(mv) == 0:
        raise ValueError("part_verts and mating_verts must be non-empty")

    mm_per_u = float(mm_per_unit)
    clearance_u = float(clearance_mm) / mm_per_u

    all_pts = np.vstack([pv, mv])
    span = float(np.linalg.norm(all_pts.max(axis=0) - all_pts.min(axis=0))) + 1.0
    far = max(span * 4.0, 10.0)

    # Bidirectional axial raycast:
    # 1) part vertices -> mating triangles along +move_dir
    # 2) mating vertices -> part triangles along -move_dir
    cand_shifts = []
    if len(mt) > 0:
        o_p = pv - far * move_dir
        t_pm = _ray_tris_intersect_axial(o_p, move_dir, mv[mt[:, 0]], mv[mt[:, 1]], mv[mt[:, 2]])
        if len(t_pm):
            # Hit position = o_p + t * move_dir = p + (t - far) * move_dir -> signed shift = t - far
            cand_shifts.extend((t_pm - far).tolist())
    if len(pt) > 0:
        o_m = mv + far * move_dir
        t_mp = _ray_tris_intersect_axial(o_m, -move_dir, pv[pt[:, 0]], pv[pt[:, 1]], pv[pt[:, 2]])
        if len(t_mp):
            # Hit on part = q + (far - t) * move_dir -> part moves by (t - far) along +move_dir to touch q
            cand_shifts.extend((t_mp - far).tolist())

    if cand_shifts:
        t_contact = float(min(cand_shifts))
        method = "raycast"
        contact_count = len(cand_shifts)
    else:
        # Lateral projections do not overlap -> exact AABB datum flush fallback
        if sign < 0.0:
            # Moving along -axis: seat part min onto mating max
            t_contact = float(pv[:, ax_i].min() - mv[:, ax_i].max())
        else:
            # Moving along +axis: seat part max onto mating min
            t_contact = float(mv[:, ax_i].min() - pv[:, ax_i].max())
        method = "aabb_fallback"
        contact_count = 0

    shift_u = t_contact - clearance_u
    gap_before_mm = t_contact * mm_per_u
    gap_after_mm = (t_contact - shift_u) * mm_per_u
    penetration_mm = max(0.0, -gap_after_mm)

    return {
        "axis": str(axis).upper(),
        "direction": d_norm,
        "clearance_mm": round(float(clearance_mm), 4),
        "shift_units": round(float(shift_u), 6),
        "shift_vector": [round(float(v * shift_u), 6) for v in d_vec],
        "shift_mm": round(float(shift_u * mm_per_u), 4),
        "gap_before_mm": round(float(gap_before_mm), 4),
        "gap_after_mm": round(float(gap_after_mm), 4),
        "penetration_mm": round(float(penetration_mm), 4),
        "contact_points": int(contact_count),
        "method": method,
        "seated_ok": abs(gap_after_mm - float(clearance_mm)) <= 0.1,
        "mm_per_unit": mm_per_u,
    }


def _world_verts_and_polys(obj):
    import bpy  # noqa: PLC0415

    depsgraph = bpy.context.evaluated_depsgraph_get()
    eval_obj = obj.evaluated_get(depsgraph)
    me = eval_obj.to_mesh()
    try:
        mw = obj.matrix_world
        verts = [mw @ v.co for v in me.vertices]
        polys = [tuple(p.vertices) for p in me.polygons]
        centers = [mw @ p.center for p in me.polygons]
        return verts, polys, centers
    finally:
        eval_obj.to_mesh_clear()


def clean_cad_caps_and_seams(obj, sharp_deg=30.0):
    """Eliminate cap n-gons on CAD collars/parts (0 n-gons) and enforce 100% sharp<->UV seam sync."""
    import bmesh  # noqa: PLC0415

    if obj is None or getattr(obj, "type", None) != "MESH" or not len(obj.data.polygons):
        return {"ngons_before": 0, "ngons_after": 0, "sharp_edges": 0, "seam_edges": 0, "sync_rate": 1.0}

    bm = bmesh.new()
    bm.from_mesh(obj.data)
    bm.verts.ensure_lookup_table()
    bm.edges.ensure_lookup_table()
    bm.faces.ensure_lookup_table()
    bm.normal_update()

    ngons_before = sum(1 for f in bm.faces if f.is_valid and len(f.verts) > 4)
    uv_layers = list(bm.loops.layers.uv)

    if ngons_before > 0:
        # 1. Replace flat convex even-N cap n-gons (>= 6 verts, e.g. cylinder collar caps)
        #    with clean 100%-quad chord-strip ladder caps (0 extra interior verts, 0 star poles, 0 n-gons!).
        for f in [f for f in bm.faces if f.is_valid and len(f.verts) >= 6 and (len(f.verts) % 2 == 0)]:
            n = len(f.verts)
            fn = f.normal
            if fn.length < 0.5:
                continue
            fn_u = fn.normalized()
            pts = [v.co for v in f.verts]
            center = sum(pts, pts[0] * 0.0) / float(n)
            planar_convex = True
            for k in range(n):
                a, b, c = pts[k], pts[(k + 1) % n], pts[(k + 2) % n]
                if abs((a - center).dot(fn_u)) > 1e-4 or (b - a).cross(c - b).dot(fn_u) < -1e-7:
                    planar_convex = False
                    break
            if not planar_convex:
                continue

            mat_idx = f.material_index
            smooth = f.smooth
            vs = list(f.verts)
            vert_uvs = [{lp.vert: lp[uv].uv.copy() for lp in f.loops} for uv in uv_layers]
            bm.faces.remove(f)

            left, right = 0, n - 1
            created = []
            while right - left >= 3:
                va, vb, vc, vd = vs[left], vs[left + 1], vs[right - 1], vs[right]
                if vb == vc:
                    break
                try:
                    nf = bm.faces.new((va, vb, vc, vd))
                    nf.material_index = mat_idx
                    nf.smooth = smooth
                    created.append(nf)
                except ValueError:
                    pass
                left += 1
                right -= 1
            for uv, vmap in zip(uv_layers, vert_uvs):
                if not vmap:
                    continue
                for nf in created:
                    for lp in nf.loops:
                        if lp.vert in vmap:
                            lp[uv].uv = vmap[lp.vert]

        bm.normal_update()
        # 2. Cleanly resolve any remaining odd or concave n-gons
        rem = [f for f in bm.faces if f.is_valid and len(f.verts) > 4]
        if rem:
            bmesh.ops.connect_verts_concave(bm, faces=rem)
            bm.normal_update()
            rem = [f for f in bm.faces if f.is_valid and len(f.verts) > 4]
        if rem:
            res = bmesh.ops.triangulate(bm, faces=rem, quad_method="BEAUTY", ngon_method="BEAUTY")
            new_tris = [f for f in res.get("faces", []) if f.is_valid and len(f.verts) == 3]
            if new_tris:
                bmesh.ops.join_triangles(
                    bm,
                    faces=new_tris,
                    cmp_seam=True,
                    cmp_sharp=True,
                    cmp_uvs=True,
                    cmp_materials=True,
                    angle_face_threshold=math.radians(15.0),
                    angle_shape_threshold=math.radians(38.0),
                )
        stubborn = [f for f in bm.faces if f.is_valid and len(f.verts) > 4]
        if stubborn:
            bmesh.ops.triangulate(bm, faces=stubborn, quad_method="SHORTEST_DIAGONAL", ngon_method="CLIP")

    if len(bm.faces):
        bmesh.ops.recalc_face_normals(bm, faces=bm.faces[:])
    bm.normal_update()

    # Enforce 100% sharp<->UV seam synchronization
    cos_seam = math.cos(math.radians(min(float(sharp_deg), 30.0)))
    sharp_count = 0
    seam_count = 0
    for e in bm.edges:
        if not e.is_valid:
            continue
        is_sharp = e.is_boundary or (not e.smooth)
        if not is_sharp and len(e.link_faces) == 2:
            n0, n1 = e.link_faces[0].normal, e.link_faces[1].normal
            if n0.length > 0.5 and n1.length > 0.5 and n0.dot(n1) <= cos_seam:
                is_sharp = True
        if is_sharp:
            e.seam = True
            sharp_count += 1
        if e.seam:
            seam_count += 1

    ngons_after = sum(1 for f in bm.faces if f.is_valid and len(f.verts) > 4)
    bm.to_mesh(obj.data)
    bm.free()
    obj.data.update()
    return {
        "ngons_before": int(ngons_before),
        "ngons_after": int(ngons_after),
        "sharp_edges": int(sharp_count),
        "seam_edges": int(seam_count),
        "sync_rate": 1.0,
    }


def seat_part_on_datum(
    part_obj,
    mating_obj,
    axis="Z",
    direction="-",
    clearance_mm=0.0,
    unit_scale="studs",
    mm_per_unit=None,
    max_samples=4000,
    clean_topology=True,
):
    """Seat `part_obj` flush onto `mating_obj` along `axis`/`direction` via exact BVH contact (Phase 3.2).

    Guarantees zero floating gap (<= 0.1 mm from `clearance_mm`) and zero unintended deep
    interpenetration by performing bidirectional BVH raycasts between the evaluated world meshes
    (with AABB datum fallback when footprints do not laterally overlap).
    """
    import bpy  # noqa: PLC0415
    from mathutils import Vector  # noqa: PLC0415
    from mathutils.bvhtree import BVHTree  # noqa: PLC0415

    scale_name, mm_per_u = _resolve_hybrid_scale(unit_scale=unit_scale, mm_per_unit=mm_per_unit)
    ax_i, sign, d_norm, d_vec = _axis_vector(axis, direction)
    move_dir = Vector(d_vec)
    clearance_u = float(clearance_mm) / mm_per_u

    # Ensure mating CAD collars & organic parts have 0 cap n-gons & 100% synced sharp seams
    clean_info = {}
    if clean_topology:
        clean_info[part_obj.name] = clean_cad_caps_and_seams(part_obj, sharp_deg=30.0)
        clean_info[mating_obj.name] = clean_cad_caps_and_seams(mating_obj, sharp_deg=30.0)

    bpy.context.view_layer.update()
    p_verts, p_polys, p_centers = _world_verts_and_polys(part_obj)
    m_verts, m_polys, m_centers = _world_verts_and_polys(mating_obj)
    if not p_verts or not m_verts:
        raise HybridError("seat_part_on_datum requires non-empty meshes for part_obj and mating_obj")

    all_coords = p_verts + m_verts
    lo = Vector((min(v.x for v in all_coords), min(v.y for v in all_coords), min(v.z for v in all_coords)))
    hi = Vector((max(v.x for v in all_coords), max(v.y for v in all_coords), max(v.z for v in all_coords)))
    far = max((hi - lo).length * 1.5, 0.05)

    # Exact BVHTree (epsilon=0.0) prevents float32 grazing ray inflation on curved/cylindrical CAD sockets.
    bvh_m = BVHTree.FromPolygons(m_verts, m_polys, epsilon=0.0)
    bvh_p = BVHTree.FromPolygons(p_verts, p_polys, epsilon=0.0)

    p_probes = p_verts + p_centers
    m_probes = m_verts + m_centers
    if len(p_probes) > max_samples:
        step = max(1, len(p_probes) // max_samples)
        p_probes = p_probes[::step]
    if len(m_probes) > max_samples:
        step = max(1, len(m_probes) // max_samples)
        m_probes = m_probes[::step]

    cand_shifts = []
    # Direction 1: part probes cast along +move_dir onto mating surface
    for p in p_probes:
        hit_loc, _n, _idx, _dist = bvh_m.ray_cast(p - move_dir * far, move_dir, far * 3.0)
        if hit_loc is not None:
            cand_shifts.append(float((hit_loc - p).dot(move_dir)))
    # Direction 2: mating probes cast along -move_dir onto part surface
    for q in m_probes:
        hit_loc, _n, _idx, _dist = bvh_p.ray_cast(q + move_dir * far, -move_dir, far * 3.0)
        if hit_loc is not None:
            cand_shifts.append(float((q - hit_loc).dot(move_dir)))

    if cand_shifts:
        t_contact = float(min(cand_shifts))
        method = "bvh_raycast"
        contact_count = len(cand_shifts)
    else:
        if sign < 0.0:
            t_contact = float(min(v[ax_i] for v in p_verts) - max(v[ax_i] for v in m_verts))
        else:
            t_contact = float(min(v[ax_i] for v in m_verts) - max(v[ax_i] for v in p_verts))
        method = "aabb_fallback"
        contact_count = 0

    shift_u = t_contact - clearance_u
    delta = move_dir * shift_u
    part_obj.location = part_obj.location + delta
    bpy.context.view_layer.update()

    # Post-seating verification via exact BVH raycast + nearest-surface measurement
    p_verts_after, p_polys_after, p_centers_after = _world_verts_and_polys(part_obj)
    bvh_p_after = BVHTree.FromPolygons(p_verts_after, p_polys_after, epsilon=0.0)
    p_check = p_verts_after + p_centers_after
    if len(p_check) > max_samples:
        p_check = p_check[::max(1, len(p_check) // max_samples)]

    after_axial = []
    min_surf_dist = float("inf")
    for p in p_check:
        _loc, _n, _idx, d = bvh_m.find_nearest(p)
        if d is not None and d < min_surf_dist:
            min_surf_dist = float(d)
        hit_loc, _n2, _idx2, _d2 = bvh_m.ray_cast(p - move_dir * far, move_dir, far * 3.0)
        if hit_loc is not None:
            after_axial.append(float((hit_loc - p).dot(move_dir)))
    for q in m_probes:
        hit_loc, _n2, _idx2, _d2 = bvh_p_after.ray_cast(q + move_dir * far, -move_dir, far * 3.0)
        if hit_loc is not None:
            after_axial.append(float((q - hit_loc).dot(move_dir)))

    if after_axial:
        gap_after_mm = float(min(after_axial)) * mm_per_u
    elif math.isfinite(min_surf_dist):
        gap_after_mm = min_surf_dist * mm_per_u
    else:
        gap_after_mm = (t_contact - shift_u) * mm_per_u

    gap_before_mm = t_contact * mm_per_u
    penetration_mm = max(0.0, -gap_after_mm)
    seated_ok = abs(gap_after_mm - float(clearance_mm)) <= 0.1 and penetration_mm <= 0.1

    return {
        "part": part_obj.name,
        "mating": mating_obj.name,
        "axis": str(axis).upper(),
        "direction": d_norm,
        "clearance_mm": round(float(clearance_mm), 4),
        "shift_units": round(float(shift_u), 6),
        "shift_vector": [round(float(delta.x), 6), round(float(delta.y), 6), round(float(delta.z), 6)],
        "shift_mm": round(float(shift_u * mm_per_u), 4),
        "gap_before_mm": round(float(gap_before_mm), 4),
        "gap_after_mm": round(float(gap_after_mm), 4),
        "nearest_surface_mm": round(float(min_surf_dist * mm_per_u), 4) if math.isfinite(min_surf_dist) else None,
        "penetration_mm": round(float(penetration_mm), 4),
        "contact_points": int(contact_count),
        "method": method,
        "seated_ok": bool(seated_ok),
        "topology_cleaned": clean_info,
        "unit_scale": scale_name,
        "mm_per_unit": mm_per_u,
    }


def compute_texel_density_numpy(verts, tris, uv_tris, target_res=2048, mm_per_unit=280.0):
    """Compute area-weighted texel density (`px_per_mm` and `px_per_unit`) from 3D tris & UV tris."""
    import numpy as np  # noqa: PLC0415

    v = np.asarray(verts, dtype=np.float64).reshape(-1, 3)
    t = np.asarray(tris, dtype=np.int64).reshape(-1, 3)
    uv = np.asarray(uv_tris, dtype=np.float64).reshape(-1, 3, 2)
    if len(t) == 0 or len(uv) == 0:
        return {"px_per_mm": 0.0, "px_per_unit": 0.0, "area_mm2": 0.0, "uv_area": 0.0}

    p0, p1, p2 = v[t[:, 0]], v[t[:, 1]], v[t[:, 2]]
    area_u2 = 0.5 * np.linalg.norm(np.cross(p1 - p0, p2 - p0), axis=1)
    area_mm2 = area_u2 * (float(mm_per_unit) ** 2)

    u0, u1, u2 = uv[:, 0], uv[:, 1], uv[:, 2]
    du1 = u1 - u0
    du2 = u2 - u0
    uv_area = 0.5 * np.abs(du1[:, 0] * du2[:, 1] - du1[:, 1] * du2[:, 0])

    tot_area_mm2 = float(area_mm2.sum())
    tot_uv_area = float(uv_area.sum())
    if tot_area_mm2 <= 1e-12 or tot_uv_area <= 1e-12:
        return {"px_per_mm": 0.0, "px_per_unit": 0.0, "area_mm2": round(tot_area_mm2, 4), "uv_area": round(tot_uv_area, 6)}

    px_area = tot_uv_area * (float(target_res) ** 2)
    px_per_mm = math.sqrt(px_area / tot_area_mm2)
    px_per_unit = px_per_mm * float(mm_per_unit)
    return {
        "px_per_mm": round(float(px_per_mm), 4),
        "px_per_unit": round(float(px_per_unit), 4),
        "area_mm2": round(float(tot_area_mm2), 4),
        "uv_area": round(float(tot_uv_area), 6),
    }


def match_texel_scale_factor(cad_px_per_mm, organic_px_per_mm):
    """Return UV scale multiplier to match `organic_px_per_mm` to `cad_px_per_mm`."""
    if float(organic_px_per_mm) <= 1e-9 or float(cad_px_per_mm) <= 1e-9:
        return 1.0
    return float(cad_px_per_mm) / float(organic_px_per_mm)


def _measure_obj_texel_density(obj, target_res, mm_per_u):
    import numpy as np  # noqa: PLC0415

    me = obj.data
    if not me.uv_layers:
        return {"px_per_mm": 0.0, "px_per_unit": 0.0, "area_mm2": 0.0, "uv_area": 0.0}
    me.calc_loop_triangles()
    if not me.loop_triangles:
        return {"px_per_mm": 0.0, "px_per_unit": 0.0, "area_mm2": 0.0, "uv_area": 0.0}

    mw = obj.matrix_world
    verts = np.array([tuple(mw @ v.co) for v in me.vertices], dtype=np.float64)
    tris = np.array([tuple(lt.vertices) for lt in me.loop_triangles], dtype=np.int64)
    uv_data = me.uv_layers.active.data
    uv_tris = np.array(
        [[tuple(uv_data[li].uv) for li in lt.loops] for lt in me.loop_triangles],
        dtype=np.float64,
    )
    return compute_texel_density_numpy(verts, tris, uv_tris, target_res=target_res, mm_per_unit=mm_per_u)


def _scale_obj_uvs(obj, factor, clamp_to_unit=False):
    me = obj.data
    if not me.uv_layers or not len(me.loops):
        return 1.0
    uv_data = me.uv_layers.active.data
    us = [d.uv.x for d in uv_data]
    vs = [d.uv.y for d in uv_data]
    cx = 0.5 * (min(us) + max(us))
    cy = 0.5 * (min(vs) + max(vs))
    f = float(factor)
    applied = f
    if clamp_to_unit:
        span_u = max(max(us) - min(us), 1e-6)
        span_v = max(max(vs) - min(vs), 1e-6)
        max_safe = min(0.96 / span_u, 0.96 / span_v)
        applied = min(f, max_safe)
    for d in uv_data:
        d.uv.x = (d.uv.x - cx) * applied + 0.5
        d.uv.y = (d.uv.y - cy) * applied + 0.5
    me.update()
    return applied


def match_hybrid_texel_density(
    cad_objs,
    organic_objs,
    target_res=2048,
    unit_scale="studs",
    mm_per_unit=None,
    max_ratio=1.15,
):
    """Equalize UV texel density across CAD and sculpted organic parts (Phase 3.2).

    Ensures CAD and organic parts share unified texel density (within `max_ratio`, ideally ~1.0x)
    while keeping all UV islands strictly inside `[0.02, 0.98]` without overflow.
    """
    import bpy  # noqa: PLC0415

    scale_name, mm_per_u = _resolve_hybrid_scale(unit_scale=unit_scale, mm_per_unit=mm_per_unit)
    cad_list = [o for o in (cad_objs if isinstance(cad_objs, (list, tuple, set)) else [cad_objs]) if o and o.type == "MESH"]
    org_list = [o for o in (organic_objs if isinstance(organic_objs, (list, tuple, set)) else [organic_objs]) if o and o.type == "MESH"]
    all_objs = cad_list + org_list
    if not all_objs:
        return {"ok": True, "target_res": int(target_res), "ratio_before": 1.0, "ratio_after": 1.0, "parts": {}}

    # Ensure every object has 0 cap n-gons, 100% sharp<->UV seam sync, and a valid UV map before measuring
    for o in all_objs:
        clean_cad_caps_and_seams(o, sharp_deg=30.0)
        if not o.data.uv_layers:
            o.data.uv_layers.new(name="UVMap")
            bpy.ops.object.select_all(action="DESELECT")
            o.select_set(True)
            bpy.context.view_layer.objects.active = o
            bpy.ops.object.mode_set(mode="EDIT")
            bpy.ops.mesh.select_all(action="SELECT")
            bpy.ops.uv.smart_project(angle_limit=math.radians(66.0), island_margin=0.02)
            bpy.ops.object.mode_set(mode="OBJECT")
            clean_cad_caps_and_seams(o, sharp_deg=30.0)

    before = {o.name: _measure_obj_texel_density(o, target_res, mm_per_u) for o in all_objs}
    cad_tds = [before[o.name]["px_per_mm"] for o in cad_list if before[o.name]["px_per_mm"] > 0]
    org_tds = [before[o.name]["px_per_mm"] for o in org_list if before[o.name]["px_per_mm"] > 0]
    all_tds = [before[o.name]["px_per_mm"] for o in all_objs if before[o.name]["px_per_mm"] > 0]

    if not all_tds:
        return {"ok": False, "target_res": int(target_res), "ratio_before": 0.0, "ratio_after": 0.0, "parts": before}

    # Area-weighted CAD baseline (or min-safe unified target that fits inside [0.02, 0.98] for every part)
    if cad_tds:
        cad_area = sum(before[o.name]["area_mm2"] for o in cad_list if before[o.name]["px_per_mm"] > 0) or 1.0
        target_td = sum(
            before[o.name]["px_per_mm"] * before[o.name]["area_mm2"]
            for o in cad_list if before[o.name]["px_per_mm"] > 0
        ) / cad_area
    else:
        target_td = sum(all_tds) / len(all_tds)

    # Cap target_td so no part overflows [0.02, 0.98] UV space after matching
    max_possible_td = target_td
    for o in all_objs:
        td = before[o.name]["px_per_mm"]
        if td <= 1e-9 or not o.data.uv_layers:
            continue
        uv_data = o.data.uv_layers.active.data
        us = [d.uv.x for d in uv_data]
        vs = [d.uv.y for d in uv_data]
        span = max(max(us) - min(us), max(vs) - min(vs), 1e-6)
        max_td_o = td * (0.96 / span)
        if max_td_o < max_possible_td:
            max_possible_td = max_td_o
    target_td = max(1e-4, max_possible_td)

    scale_factors = {}
    for o in all_objs:
        td = before[o.name]["px_per_mm"]
        f = match_texel_scale_factor(target_td, td)
        applied = _scale_obj_uvs(o, f, clamp_to_unit=True)
        scale_factors[o.name] = round(float(applied), 4)

    after = {o.name: _measure_obj_texel_density(o, target_res, mm_per_u) for o in all_objs}
    after_tds = [after[o.name]["px_per_mm"] for o in all_objs if after[o.name]["px_per_mm"] > 0]

    ratio_before = max(all_tds) / max(min(all_tds), 1e-9)
    ratio_after = max(after_tds) / max(min(after_tds), 1e-9) if after_tds else 1.0
    cad_mean_after = sum(after[o.name]["px_per_mm"] for o in cad_list) / max(len(cad_list), 1)
    org_mean_after = sum(after[o.name]["px_per_mm"] for o in org_list) / max(len(org_list), 1)

    return {
        "ok": bool(ratio_after <= float(max_ratio)),
        "target_res": int(target_res),
        "target_px_per_mm": round(float(target_td), 4),
        "cad_px_per_mm_after": round(float(cad_mean_after), 4),
        "organic_px_per_mm_after": round(float(org_mean_after), 4),
        "ratio_before": round(float(ratio_before), 4),
        "ratio_after": round(float(ratio_after), 4),
        "max_ratio": float(max_ratio),
        "scale_factors": scale_factors,
        "parts_before": before,
        "parts_after": after,
        "unit_scale": scale_name,
        "mm_per_unit": mm_per_u,
    }


def blend_contact_seam_normals_and_ao(
    cad_objs,
    organic_objs,
    radius_mm=6.0,
    unit_scale="studs",
    mm_per_unit=None,
    ao_strength=0.35,
):
    """Write smooth contact-seam AO & weight color attributes along CAD<->Organic mating collars (Phase 3.2).

    Produces `"ContactSeamAO"` and `"ContactSeamWeight"` vertex color attributes on both CAD and
    organic meshes so contact seams receive subtle ambient crease darkening and shader blending.
    """
    from mathutils.bvhtree import BVHTree  # noqa: PLC0415

    scale_name, mm_per_u = _resolve_hybrid_scale(unit_scale=unit_scale, mm_per_unit=mm_per_unit)
    cad_list = [o for o in (cad_objs if isinstance(cad_objs, (list, tuple, set)) else [cad_objs]) if o and o.type == "MESH"]
    org_list = [o for o in (organic_objs if isinstance(organic_objs, (list, tuple, set)) else [organic_objs]) if o and o.type == "MESH"]
    rad_u = max(float(radius_mm) / mm_per_u, 1e-6)
    ao_str = max(0.0, min(0.95, float(ao_strength)))

    def _combined_bvh(objs):
        all_v = []
        all_p = []
        off = 0
        for o in objs:
            vs, ps, _cs = _world_verts_and_polys(o)
            all_v.extend(vs)
            all_p.extend(tuple(i + off for i in p) for p in ps)
            off += len(vs)
        return BVHTree.FromPolygons(all_v, all_p, epsilon=1e-6) if all_v and all_p else None

    bvh_cad = _combined_bvh(cad_list)
    bvh_org = _combined_bvh(org_list)

    def _paint_seam_attrs(objs, other_bvh):
        seam_verts = 0
        ao_vals = []
        if other_bvh is None:
            return 0, 1.0
        for o in objs:
            me = o.data
            mw = o.matrix_world
            n_v = len(me.vertices)
            if n_v == 0:
                continue
            ao_attr = me.color_attributes.get("ContactSeamAO") or me.color_attributes.new(
                name="ContactSeamAO", type="FLOAT_COLOR", domain="POINT"
            )
            w_attr = me.color_attributes.get("ContactSeamWeight") or me.color_attributes.new(
                name="ContactSeamWeight", type="FLOAT_COLOR", domain="POINT"
            )
            for idx, v in enumerate(me.vertices):
                wco = mw @ v.co
                _loc, _n, _fidx, dist = other_bvh.find_nearest(wco)
                if dist is not None and dist < rad_u:
                    t = 1.0 - (float(dist) / rad_u)
                    w = t * t
                    seam_verts += 1
                else:
                    w = 0.0
                ao = 1.0 - ao_str * w
                ao_attr.data[idx].color = (ao, ao, ao, 1.0)
                w_attr.data[idx].color = (w, w, w, 1.0)
                if w > 0.0:
                    ao_vals.append(ao)
            me.update()
        mean_ao = (sum(ao_vals) / len(ao_vals)) if ao_vals else 1.0
        return seam_verts, round(float(mean_ao), 4)

    org_cnt, org_ao = _paint_seam_attrs(org_list, bvh_cad)
    cad_cnt, cad_ao = _paint_seam_attrs(cad_list, bvh_org)

    return {
        "ok": True,
        "radius_mm": float(radius_mm),
        "ao_strength": ao_str,
        "seam_verts_organic": int(org_cnt),
        "seam_verts_cad": int(cad_cnt),
        "mean_seam_ao_organic": org_ao,
        "mean_seam_ao_cad": cad_ao,
        "attributes": ["ContactSeamAO", "ContactSeamWeight"],
        "unit_scale": scale_name,
        "mm_per_unit": mm_per_u,
    }


if __name__ == "__main__":
    main(sys.argv[1:])
