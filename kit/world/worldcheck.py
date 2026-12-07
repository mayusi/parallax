"""worldcheck.py — prove a world PLAYS, by numbers, in seconds (no Studio): `kit world check <Name|blueprint.json>`.

Reads build/worlds/<name>.json (parts with collide/class, terrain ground sampled by the compiler, objectives,
zones, player numbers, checks) and models an R6 character on a voxel grid:
  STANDABLE  a floor top with 5 studs of headroom over a 2x2 footprint
  MOVES      walk to a neighbour column (a rise up to `step`), climb a ledge up to `jump` (default 7.2 = the
             default JumpHeight), drop any height, gap-jump across open air up to `gap` studs (16 st/s for 0.54 s)
Gates (errors): a spawn that cannot reach another spawn or an objective; a TRAP (a reachable place from which no
  spawn can be reached again: a pit you fall into for good) of `trap_cells` or more.
  SCALE: with "scale": "<sheet>" (r6) every claim (stairs; a part's "fit"; the "fit" op) out of the rig's numbers
  (doors, steps, rails, sills, ceilings, alleys, streets, run walls, push-up walls, roof gaps) - SCALE_SHEETS.
  DESIGN: primitive-only generators (design_lint); the terrain ROUTE (terrain_route: land made by rivers or real
  elevation, proved by re-making the heightmap; "route_cache": false re-proves).
Warnings (next_action "improve ..."): unreachable walkable areas (a platform with no way up), spawn unfairness
  (path distance to the centre / objectives differs by more than `fair` %), cramped camera (where a third-person
  camera 12 studs back hits a wall within 4 studs, over `camera_pct` % of the reachable floor), too little open
  room for knockback (battlegrounds: share of floor with `open` studs to the nearest wall), exposure balance
  between spawns.
Sheet: build/worlds/checks/<name>.png — reachability (+ spawns, objectives, traps, unreachable), exposure (how
  much of the map sees each spot), camera clearance, open room for knockback, the sightline histogram.
blueprint "player": { "step": 1, "jump": 7.2, "gap": 8, "height": 5 } · "checks": { "open": 30, "fair": 15,
  "camera_pct": 20, "trap_cells": 12, "res": 1 } · "objectives": [{ "name": "Centre", "pos": [x, y, z] }]
"""

import importlib.util
import json
import math
import os
import sys

import numpy as np

_HERE = os.path.dirname(os.path.abspath(__file__))


def _load_submodule(name):
    mod_key = f"_kit_world_shared_{name}"
    cached = sys.modules.get(mod_key)
    if cached is not None:
        return cached
    spec = importlib.util.spec_from_file_location(mod_key, os.path.join(_HERE, f"{name}.py"))
    mod = importlib.util.module_from_spec(spec)
    sys.modules[mod_key] = mod
    spec.loader.exec_module(mod)
    return mod


_vox = _load_submodule("check_voxels")
_lints = _load_submodule("check_lints")
_route = _load_submodule("check_terrain_route")

# ------------------------------------------------------------------ backwards-compatible re-exports
# Voxels, graph, sightlines, and oblique lane measurement (check_voxels.py)
_load_kit_module = _vox._load_kit_module
_MESH_CACHE = _vox._MESH_CACHE
mesh_points = _vox.mesh_points
mesh_hulls = _vox.mesh_hulls
is_solid = _vox.is_solid
rot_matrix = _vox.rot_matrix
part_inside = _vox.part_inside
part_aabb = _vox.part_aabb
_ground_height = _vox._ground_height
_solid_boxes = _vox._solid_boxes
Grid = _vox.Grid
standable_levels = _vox.standable_levels
build_graph = _vox.build_graph
fine_walk = _vox.fine_walk
fine_reach = _vox.fine_reach
fine_trap = _vox.fine_trap
nearest_node = _vox.nearest_node
los_mask = _vox.los_mask
road_samples = _vox.road_samples
guidance = _vox.guidance
_span = _vox._span
OBLIQUE_STEP = _vox.OBLIQUE_STEP
_BODY = _vox._BODY
_BODY_HEIGHTS = _vox._BODY_HEIGHTS
_is_oblique = _vox._is_oblique
_upright_box = _vox._upright_box
Lane = _vox.Lane
_lane_of = _vox._lane_of

# Scale, look, fixture, footpath, z-fighting, design, lamp, and steep lints (check_lints.py)
SCALE_SHEETS = _lints.SCALE_SHEETS
LAMP_PLACES = _lints.LAMP_PLACES
LAMP_SIDE = _lints.LAMP_SIDE
_within = _lints._within
scale_check = _lints.scale_check
look_lint = _lints.look_lint
FIXTURE_WORDS = _lints.FIXTURE_WORDS
FOOTPATH = _lints.FOOTPATH
FOOTPATH_STEP = _lints.FOOTPATH_STEP
ROAD_NAMES = _lints.ROAD_NAMES
_name_words = _lints._name_words
is_fixture = _lints.is_fixture
fixture_lint = _lints.fixture_lint
footpath_lint = _lints.footpath_lint
ZFIGHT_TOL = _lints.ZFIGHT_TOL
ZFIGHT_AREA = _lints.ZFIGHT_AREA
ZFIGHT_BURY_OPACITY = _lints.ZFIGHT_BURY_OPACITY
ZFIGHT_CEIL_CLEAR = _lints.ZFIGHT_CEIL_CLEAR
_ZF_NQ = _lints._ZF_NQ
_zf_floor_below = _lints._zf_floor_below
_zf_clip = _lints._zf_clip
_zf_area = _lints._zf_area
_zf_probes = _lints._zf_probes
zfight_lint = _lints.zfight_lint
_PRIMITIVE_GRANDFATHERED = _lints._PRIMITIVE_GRANDFATHERED
_MESH_GENERATORS = _lints._MESH_GENERATORS
_BUILDING_ALWAYS_PRIMITIVE = _lints._BUILDING_ALWAYS_PRIMITIVE
_find_blueprint = _lints._find_blueprint
_is_name = _lints._is_name
_laid_steps = _lints._laid_steps
design_lint = _lints.design_lint
LAMP_REACH = _lints.LAMP_REACH
LAMP_CROWD = _lints.LAMP_CROWD
LAMP_MIN = _lints.LAMP_MIN
LAMP_SAME = _lints.LAMP_SAME
lamp_points = _lints.lamp_points
lamp_spacing = _lints.lamp_spacing
lamp_density = _lints.lamp_density
STEEP_SLOPE = _lints.STEEP_SLOPE
STEEP_BARE_MAX = _lints.STEEP_BARE_MAX
STEEP_RIM = _lints.STEEP_RIM
STEEP_REACH = _lints.STEEP_REACH
STEEP_ROCK_WORDS = _lints.STEEP_ROCK_WORDS
_STEEP_GRANDFATHERED = _lints._STEEP_GRANDFATHERED
steep_lint = _lints.steep_lint

# Terrain route provenance gate (check_terrain_route.py)
_TERRAIN_ROUTE_GRANDFATHERED = _route._TERRAIN_ROUTE_GRANDFATHERED
ROUTE_TOLERANCE = _route.ROUTE_TOLERANCE
RIVER_EFFECT_MIN = _route.RIVER_EFFECT_MIN
DEM_FOLLOW_MIN = _route.DEM_FOLLOW_MIN
ROUTE_CACHE = _route.ROUTE_CACHE
_ROUTE_PROOF = _route._ROUTE_PROOF
_TERRAIN_PY = _route._TERRAIN_PY
_ROUTE_RULE = _route._ROUTE_RULE
_ROUTE_NOTE = _route._ROUTE_NOTE
_heights_hash = _route._heights_hash
_json_hash = _route._json_hash
_file_sha1 = _route._file_sha1
_num = _route._num
_project_rel = _route._project_rel
_game_root = _route._game_root
_active_game_root = _route._active_game_root
_resolve = _route._resolve
_recipe_file = _route._recipe_file
_dem_sidecar_ok = _route._dem_sidecar_ok
_recipe_text = _route._recipe_text
_route_of = _route._route_of
_remake = _route._remake
_route_cache_load = _route._route_cache_load
_route_cache_save = _route._route_cache_save


def terrain_route(world_path, name, blueprint=None, cache_path=None, use_cache=True):
    """Forward to check_terrain_route.terrain_route while honoring monkeypatches to worldcheck._remake."""
    return _route.terrain_route(
        world_path,
        name,
        blueprint=blueprint,
        cache_path=cache_path,
        use_cache=use_cache,
        remake_fn=_remake,
    )


PLAYER = {"step": 1.0, "jump": 7.2, "gap": 8.7, "height": 5.0, "eye": 4.5, "speed": 16.0}
CHECKS = {
    "open": 30.0, "fair": 15.0, "camera_pct": 20.0, "trap_cells": 12, "res": 1.0,
    "unreachable_cells": 30, "exposure_points": 700, "landmark_pct": 70.0,
    "pacing_s": 60.0, "route_cache": True,
}


def run(world_path, out_dir):
    with open(world_path, encoding="utf-8") as fh:
        w = json.load(fh)
    # World meshes live at <root>/build/worldmeshes beside <root>/build/worlds/<Name>.json
    mesh_dir = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(world_path))), "worldmeshes")
    mesh_hulls(w, mesh_dir)
    name = w.get("name") or os.path.splitext(os.path.basename(world_path))[0]
    P = dict(PLAYER)
    P.update(w.get("player") or {})
    C = dict(CHECKS)
    C.update(w.get("checks") or {})
    solids = [p for p in w["parts"] if is_solid(p) and not p.get("backdrop")]
    if not solids and not (w.get("terrain") or {}).get("ground"):
        return {"status": "fail", "summary": "nothing solid to stand on", "next_action": "add a floor / terrain ground"}
    los, his = [], []
    for p in solids:
        a, b = part_aabb(p)
        los.append(a)
        his.append(b)
    for gr in [g for g in (w.get("terrain") or {}).get("ground", []) if not g.get("backdrop")]:
        hs = np.array(gr["heights"], float)
        los.append([gr["x0"], hs.min() - 2, gr["z0"]])
        his.append([gr["x0"] + (gr["nx"] - 1) * gr["step"], hs.max(), gr["z0"] + (gr["nz"] - 1) * gr["step"]])
    for op in (w.get("terrain") or {}).get("solids", []):
        sp = op.get("spec") or {}
        if op.get("kind") == "sdf":
            a, b = _load_kit_module("sdf").bounds(sp)
        elif op.get("kind") == "ball" and sp.get("center") and sp.get("radius"):
            a, b = [c - sp["radius"] for c in sp["center"]], [c + sp["radius"] for c in sp["center"]]
        elif op.get("kind") == "block" and sp.get("center") and sp.get("size"):
            a, b = [sp["center"][k] - sp["size"][k] / 2 for k in range(3)], [sp["center"][k] + sp["size"][k] / 2 for k in range(3)]
        elif op.get("kind") == "cylinder" and sp.get("center") and sp.get("radius") and sp.get("height"):
            half = [sp["radius"], sp["height"] / 2, sp["radius"]]
            a, b = [sp["center"][k] - half[k] for k in range(3)], [sp["center"][k] + half[k] for k in range(3)]
        else:
            continue
        if los:
            a = [max(a[0], min(l[0] for l in los)), a[1], max(a[2], min(l[2] for l in los))]
            b = [min(b[0], max(h[0] for h in his)), b[1], min(b[2], max(h[2] for h in his))]
            if a[0] > b[0] or a[2] > b[2]:
                continue
        los.append(a)
        his.append(b)
    lo = np.min(los, axis=0) - [2, 2, 2]
    hi = np.max(his, axis=0) + [2, P["height"] + 4, 2]
    res = float(C["res"])
    area = (hi[0] - lo[0]) * (hi[2] - lo[2])
    if area / res**2 > 400_000:
        res = 2.0
    g = Grid(lo, hi, res)
    for gr in [gr for gr in (w.get("terrain") or {}).get("ground", []) if not gr.get("backdrop")]:
        g.fill_ground(gr)
    for op in (w.get("terrain") or {}).get("solids", []):
        g.fill_solid(op)
    for p in solids:
        g.fill_part(p)
    L = standable_levels(g, P["height"])
    n, src, dst, cost = build_graph(g, L, P)
    from scipy.sparse import csr_matrix
    from scipy.sparse.csgraph import breadth_first_order, dijkstra

    A = csr_matrix((np.ones(len(src)), (src, dst)), shape=(n, n))
    W = csr_matrix((cost * res, (src, dst)), shape=(n, n))
    nx_, nz_, K = L.shape
    valid = (L >= 0).ravel()
    spawns = [p for p in w["parts"] if p.get("spawn")]
    starts = []
    for s in spawns:
        top = np.array(s["pos"], float) + [0, s["size"][1] / 2 + 0.5, 0]
        nd = nearest_node(g, L, top)
        if nd is not None:
            starts.append((s, nd))
    objectives = [(o.get("name", f"objective {i + 1}"), nearest_node(g, L, o["pos"]), o["pos"]) for i, o in enumerate(w.get("objectives") or [])]
    errors, warns = [], []
    if not spawns:
        warns.append("no spawn: nothing to walk from (add a spawn step)")
    reach = np.zeros(n, bool)
    for _, nd in starts:
        reach[breadth_first_order(A, nd, directed=True, return_predecessors=False)] = True
    back = np.zeros(n, bool)
    AT = A.T.tocsr()
    for _, nd in starts:
        back[breadth_first_order(AT, nd, directed=True, return_predecessors=False)] = True

    dist_from = {}
    for s, nd in starts:
        dist_from[nd] = dijkstra(W, directed=True, indices=nd)
    for i, (s, nd) in enumerate(starts):
        for j, (s2, nd2) in enumerate(starts):
            if i != j and not np.isfinite(dist_from[nd][nd2]):
                errors.append(f"spawn at ({s['pos'][0]:.0f}, {s['pos'][2]:.0f}) cannot reach the spawn at ({s2['pos'][0]:.0f}, {s2['pos'][2]:.0f}) — add stairs / a ramp / a door")
        for oname, ond, opos in objectives:
            if ond is None:
                errors.append(f'objective "{oname}" at {opos} has no floor to stand on')
            elif not np.isfinite(dist_from[nd][ond]):
                errors.append(f'spawn at ({s["pos"][0]:.0f}, {s["pos"][2]:.0f}) cannot reach objective "{oname}"')

    serr, sstats = scale_check(w, g)
    errors.extend(serr)

    fine_ok = []
    trap = reach & ~back & valid
    trap_cells = int(trap.sum())
    trap_pos = []
    if trap_cells:
        from scipy.ndimage import label as _label

        ids = np.nonzero(trap)[0]
        x, z, k = ids // (nz_ * K), (ids // K) % nz_, ids % K
        wx = g.lo[0] + (x + 0.5) * res
        wz = g.lo[2] + (z + 0.5) * res
        grid2 = np.zeros((nx_, nz_), bool)
        grid2[x, z] = True
        lab, n_lab = _label(grid2, structure=np.ones((3, 3), bool))
        pid = lab[x, z]
        kept = np.zeros(len(ids), bool)
        for i_p in range(1, n_lab + 1):
            sel = pid == i_p
            cells = int(sel.sum())
            if cells * res * res < 4:
                continue
            pos = [round(float(np.mean(wx[sel])), 1), round(float(np.mean(wz[sel])), 1)]
            fine = None
            if res > 1 and cells < C["trap_cells"]:
                ty = float(g.lo[1] + np.median(L[x[sel], z[sel], k[sel]]) * res)
                fine = fine_trap(pos, ty, g, L, reach, back, solids, w.get("terrain") or {}, P)
            if fine is not None and fine < 4:
                fine_ok.append({"trap": pos, "coarse_sq_studs": round(cells * res * res), "fine_sq_studs": fine})
            else:
                kept |= sel
        trap_cells = int(kept.sum())
        if trap_cells:
            big = max(range(1, n_lab + 1), key=lambda i_p: int((kept & (pid == i_p)).sum()))
            bs = kept & (pid == big)
            trap_pos = [round(float(np.mean(wx[bs])), 1), round(float(np.mean(wz[bs])), 1)]
            n_kept = len({int(v) for v in pid[kept]})
            span = f"x {wx[bs].min():.0f}..{wx[bs].max():.0f}, z {wz[bs].min():.0f}..{wz[bs].max():.0f}, {g.lo[1] + np.median(L[x[bs], z[bs], k[bs]]) * res:.0f} up"
            more = f" (+{n_kept - 1} more pocket(s))" if n_kept > 1 else ""
            msg = f"{trap_cells * res * res:.0f} sq studs are a TRAP; the biggest near ({trap_pos[0]}, {trap_pos[1]}) [{span}]{more}: you can get in and never get back to a spawn — add a way out (stairs, a ramp, a ledge under {P['jump']} studs)"
            if trap_cells >= C["trap_cells"]:
                errors.append(msg)
            else:
                warns.append("improve: " + msg)

    unreachable = valid & ~reach
    platforms = []
    if starts and unreachable.sum() >= C["unreachable_cells"]:
        from scipy.ndimage import distance_transform_edt, label

        ids = np.nonzero(unreachable)[0]
        x, z, k = ids // (nz_ * K), (ids // K) % nz_, ids % K
        y = L[x, z, k]
        for band in np.unique((y * res // 4).astype(int)):
            sel = (y * res // 4).astype(int) == band
            grid2 = np.zeros((nx_, nz_), bool)
            grid2[x[sel], z[sel]] = True
            lab, n_lab = label(grid2)
            for i in range(1, n_lab + 1):
                mask = lab == i
                width = 2 * distance_transform_edt(mask).max() * res
                cells = int(mask.sum())
                if width < 5 or cells * res * res < C["unreachable_cells"]:
                    continue
                cx, cz = np.nonzero(mask)
                platforms.append({
                    "sq_studs": round(cells * res * res),
                    "x": [round(float(g.lo[0] + cx.min() * res)), round(float(g.lo[0] + (cx.max() + 1) * res))],
                    "z": [round(float(g.lo[2] + cz.min() * res)), round(float(g.lo[2] + (cz.max() + 1) * res))],
                    "y": round(float(g.lo[1] + np.median(y[sel]) * res), 1),
                })
        platforms.sort(key=lambda p: -p["sq_studs"])
        if res > 1 and platforms:
            kept = []
            terr = w.get("terrain") or {}
            for p in platforms[:8]:
                frac = fine_reach(p, g, L, reach, solids, terr, P)
                if frac is not None and frac >= 0.5:
                    fine_ok.append({**p, "fine_reached": round(frac, 2)})
                else:
                    kept.append(p)
            platforms = kept + platforms[8:]
        for p in platforms[:4]:
            warns.append(f"improve: {p['sq_studs']} sq studs of floor no one can reach at x {p['x'][0]}..{p['x'][1]}, z {p['z'][0]}..{p['z'][1]}, {p['y']} studs up — a platform with no way up (stairs, a ledge under {P['jump']} studs), or decoration (then CanCollide off)")

    rid = np.nonzero(reach & valid)[0]
    rx, rz, rk = rid // (nz_ * K), (rid // K) % nz_, rid % K
    ry = L[rx, rz, rk]
    floor = np.stack([g.lo[0] + (rx + 0.5) * res, g.lo[1] + ry * res, g.lo[2] + (rz + 0.5) * res], axis=1)
    stats = {"reachable_sq_studs": round(float(len(rid) * res * res)), "trap_sq_studs": round(trap_cells * res * res),
             "unreachable_sq_studs": round(float(unreachable.sum() * res * res)), "res": res}
    if fine_ok:
        stats["fine_rechecked"] = fine_ok

    rng = np.random.default_rng(1)
    exposure = np.zeros(len(floor))
    sight_lengths = np.zeros(0)
    if len(floor) > 1:
        m = min(int(C["exposure_points"] if res <= 1 else C["exposure_points"] * 0.6), len(floor))
        pick = rng.choice(len(floor), m, replace=False)
        eyes = floor[pick] + [0, P["eye"], 0]
        vis = np.zeros((m, m), bool)
        lengths = []
        for i in range(m - 1):
            j = np.arange(i + 1, m)
            ok = los_mask(
                g, np.repeat(eyes[i : i + 1], len(j), 0), eyes[j],
                step=0.9 * res, mesh_dirs=mesh_dir,
            )
            vis[i, j] = ok
            vis[j, i] = ok
            lengths.append(np.linalg.norm(eyes[j][ok] - eyes[i], axis=1))
        sight_lengths = np.concatenate(lengths) if lengths else np.zeros(0)
        exp_pick = vis.mean(axis=1)
        from scipy.spatial import cKDTree

        _, near = cKDTree(eyes[:, [0, 2]]).query(floor[:, [0, 2]])
        exposure = exp_pick[near]
        stats["sightline_median"] = round(float(np.median(sight_lengths)), 1) if len(sight_lengths) else 0
        stats["sightline_p90"] = round(float(np.percentile(sight_lengths, 90)), 1) if len(sight_lengths) else 0
        stats["exposure_mean"] = round(float(exposure.mean()), 3)

    cam = np.zeros(len(floor))
    if len(floor):
        head = floor + [0, P["eye"], 0]
        hits = np.zeros(len(floor))
        for ang in np.linspace(0, 2 * np.pi, 8, endpoint=False):
            back4 = head + np.array([math.cos(ang) * 4, 1, math.sin(ang) * 4])
            hits += ~los_mask(g, head, back4, step=0.5, mesh_dirs=mesh_dir)
        cam = hits / 8
        cramped = float((cam >= 0.5).mean() * 100)
        stats["camera_cramped_pct"] = round(cramped, 1)
        if cramped > C["camera_pct"]:
            warns.append(f"improve: the third-person camera is cramped on {cramped:.0f} % of the floor (a wall within 4 studs behind the player in half the directions) — widen corridors / raise ceilings")

    room = np.zeros(len(floor))
    if len(floor):
        from scipy.ndimage import distance_transform_edt

        bins = (ry * res // 2).astype(int)
        for b in np.unique(bins):
            sel = bins == b
            y1 = max(0, int(np.min(ry[sel])) + max(1, int(round(1 / res))))
            y2 = min(g.n[1], y1 + int(P["height"] / res))
            if y2 <= y1:
                continue
            band = g.occ[:, y1:y2, :].any(axis=1)
            room[sel] = (distance_transform_edt(~band) * res)[rx[sel], rz[sel]]
        open_share = float((room >= C["open"]).mean() * 100)
        stats["open_room_pct"] = round(open_share, 1)
        stats["open_room_max"] = round(float(room.max()), 1)

    fair = {}
    if len(starts) > 1:
        targets = [(o[0], o[1]) for o in objectives if o[1] is not None]
        if not targets and len(floor):
            c = floor.mean(axis=0)
            targets = [("the centre", nearest_node(g, L, c))]
        for tname, tnd in targets:
            if tnd is None:
                continue
            ds = [float(dist_from[nd][tnd]) for _, nd in starts]
            if all(np.isfinite(ds)) and max(ds) > 0:
                spread = (max(ds) - min(ds)) / max(ds) * 100
                fair[tname] = {"distances": [round(d, 1) for d in ds], "spread_pct": round(spread, 1)}
                if spread > C["fair"] and max(ds) - min(ds) > 8:
                    warns.append(f"improve: spawns are unfair to {tname}: path distances {', '.join(f'{d:.0f}' for d in ds)} studs ({spread:.0f} % apart, max {C['fair']} %)")
    stats["fairness"] = fair
    stats.update(sstats)

    lookout = {}
    look = look_lint(w, lookout)
    warns.extend(look)
    stats["look_warnings"] = len(look)
    errors.extend(fixture_lint(lookout))
    fe, fs = footpath_lint(w)
    errors.extend(fe)
    stats.update(fs)
    ze, zpairs = zfight_lint(w)
    errors.extend(ze)
    stats["zfight_pairs"] = len(zpairs)
    stats["zfight"] = zpairs[:8]

    de, dw, ds = design_lint(world_path, name, w.get("blueprint"))
    errors.extend(de)
    warns.extend(dw)
    stats.update(ds)

    te, tw, ts = terrain_route(world_path, name, w.get("blueprint"), use_cache=bool(C.get("route_cache", True)))
    errors.extend(te)
    warns.extend(tw)
    stats.update(ts)

    le, lw, ls = lamp_density(w, name)
    errors.extend(le)
    warns.extend(lw)
    stats.update(ls)

    se, sw, ss = steep_lint(w, name)
    errors.extend(se)
    warns.extend(sw)
    stats.update(ss)

    gw, gs = guidance(w, g, P, C)
    warns.extend(gw)
    stats.update(gs)

    na = _load_kit_module("nav_audit")
    cap_rep = na.audit_stairs_ramps_doorways(w, mesh_dirs=mesh_dir)
    perf_rep = na.audit_perf_cells(w, cell_size=(w.get("streaming") or {}).get("cell") or 256.0)
    stats["rig_capsule"] = {
        "passed": cap_rep["passed"],
        "checked": cap_rep["checked"],
        "failures": cap_rep["failures"][:8],
    }
    stats["perf_cells"] = {
        "cell_size": perf_rep["cell_size"],
        "cell_count": perf_rep["cell_count"],
        "over_budget_count": len(perf_rep["over_budget_cells"]),
        "totals": perf_rep["totals"],
        "hotspots": perf_rep["hotspots"][:3],
    }
    warns.extend(perf_rep["warnings"])

    # Non-breaking 3D asset provenance audit (prop3d rbx.Asset / retopo / photogrammetry / legacy)
    reg_path = os.path.join(mesh_dir, "meshes.json")
    reg_data = {}
    if os.path.isfile(reg_path):
        try:
            reg_data = json.loads(open(reg_path, encoding="utf-8").read())
        except Exception:
            reg_data = {}
    placed_roots = set()
    for p in w.get("parts") or []:
        m = p.get("mesh")
        if not isinstance(m, str) or not m:
            continue
        ent = reg_data.get(m)
        root_name = ent.get("of") if isinstance(ent, dict) and ent.get("of") else m
        placed_roots.add(root_name)
    p3d_counts = {"prop3d_rbx": 0, "prop3d_retopo": 0, "photogrammetry_scan": 0, "legacy_unverified": 0, "total": len(placed_roots)}
    for rname in sorted(placed_roots):
        ent = reg_data.get(rname)
        if not isinstance(ent, dict):
            p3d_counts["legacy_unverified"] += 1
        elif isinstance(ent.get("prop3d"), dict):
            if ent["prop3d"].get("source") == "rbx_asset":
                p3d_counts["prop3d_rbx"] += 1
            else:
                p3d_counts["prop3d_retopo"] += 1
        elif ent.get("scan") or rname.startswith("ph_"):
            p3d_counts["photogrammetry_scan"] += 1
        else:
            p3d_counts["legacy_unverified"] += 1
    stats["prop3d_audit"] = p3d_counts

    png = os.path.join(out_dir, f"{name}.png")
    draw(png, name, g, L, floor, reach, valid, trap, nz_, K, exposure, cam, room, sight_lengths, spawns, objectives, errors, warns, stats, C)
    status = "fail" if errors else "pass"
    nxt = errors[0] if errors else (next((x for x in warns if x.startswith("improve")), None) or f"look at {png.replace(os.sep, '/')}")
    summary = (f"{name}: {stats['reachable_sq_studs']} sq studs walkable from the spawns, {len(errors)} error(s), {len(warns)} warning(s)"
               + (f"; sightlines median {stats.get('sightline_median')} studs" if "sightline_median" in stats else "")
               + (f" — {errors[0]}" if errors else ""))
    return {"status": status, "summary": summary, "next_action": nxt, "errors": errors, "warnings": warns, "stats": stats, "sheet": png.replace(os.sep, "/")}


def draw(png, name, g, L, floor, reach, valid, trap, nz_, K, exposure, cam, room, sight, spawns, objectives, errors, warns, stats, C):
    import matplotlib

    matplotlib.use("Agg")
    import matplotlib.pyplot as plt

    BG, FG = "#14161b", "#e8e6e1"
    ext = [g.lo[0], g.lo[0] + g.n[0] * g.res, g.lo[2] + g.n[2] * g.res, g.lo[2]]
    top = np.where(L.max(axis=2) >= 0, L.max(axis=2), np.nan).T * g.res + g.lo[1]
    fig, axes = plt.subplots(2, 3, figsize=(16, 10.5), facecolor=BG)

    def base(ax, title):
        ax.set_facecolor(BG)
        ax.imshow(top, extent=ext, cmap="Greys_r", alpha=0.55, interpolation="nearest")
        ax.set_title(title, color=FG, fontsize=10, loc="left")
        ax.tick_params(colors="#8a8f99", labelsize=7)
        for s in spawns:
            ax.add_patch(plt.Circle((s["pos"][0], s["pos"][2]), 3.5, fill=False, color="white", lw=2.2, zorder=5))
            ax.plot(s["pos"][0], s["pos"][2], marker="o", ms=4, color="white", zorder=5)
        for o in objectives:
            ax.plot(o[2][0], o[2][2], marker="*", ms=14, color="#ffd34d")

    def scatter(ax, vals, cmap, vmin, vmax, label):
        if len(floor):
            sc = ax.scatter(floor[:, 0], floor[:, 2], c=vals, s=max(1.5, 6 * g.res * g.res), marker="s", cmap=cmap, vmin=vmin, vmax=vmax, linewidths=0)
            cb = fig.colorbar(sc, ax=ax, fraction=0.04)
            cb.ax.tick_params(colors="#8a8f99", labelsize=7)
            cb.set_label(label, color="#8a8f99", fontsize=8)

    ax = axes[0][0]
    base(ax, "1 reachability: green = walkable from a spawn · red = no one gets there · orange = trap")
    ids = np.nonzero(valid)[0]
    x, z, k = ids // (nz_ * K), (ids // K) % nz_, ids % K
    colkey = x * nz_ + z
    order = np.lexsort((k, colkey))
    last = np.r_[colkey[order][1:] != colkey[order][:-1], True]
    top_ids = ids[order][last]
    x, z = top_ids // (nz_ * K), (top_ids // K) % nz_
    col = np.where(trap[top_ids], 2, np.where(reach[top_ids], 0, 1))
    colors = np.array(["#3fbf6a", "#e0473e", "#ff9e3d"])[col]
    ax.scatter(g.lo[0] + (x + 0.5) * g.res, g.lo[2] + (z + 0.5) * g.res, c=colors, s=max(1.5, 6 * g.res * g.res), marker="s", linewidths=0)

    base(axes[0][1], "2 exposure: how much of the map sees this spot (dark = cover)")
    scatter(axes[0][1], exposure, "inferno", 0, max(0.05, float(np.percentile(exposure, 98)) if len(exposure) else 1), "share seen from")
    base(axes[0][2], "3 camera: share of directions where a wall is within 4 studs behind")
    scatter(axes[0][2], cam, "RdYlGn_r", 0, 1, "cramped")
    base(axes[1][0], f"4 open room: studs to the nearest wall (knockback needs {C['open']:.0f})")
    scatter(axes[1][0], room, "viridis", 0, max(C["open"] * 1.5, 1), "studs")

    ax = axes[1][1]
    ax.set_facecolor(BG)
    if len(sight):
        ax.hist(sight, bins=40, color="#5ec8ff")
    ax.set_title("5 sightline lengths between eye points (studs)", color=FG, fontsize=10, loc="left")
    ax.tick_params(colors="#8a8f99", labelsize=7)

    ax = axes[1][2]
    ax.axis("off")
    lines = [f"{name}  ({'FAIL' if errors else 'pass'})", ""]
    for e in errors:
        lines.append("ERROR " + e)
    for wv in warns:
        lines.append("warn  " + wv)
    lines.append("")
    for k2, v in stats.items():
        if k2 not in ("fairness", "terrain_routes", "prop3d_audit"):
            lines.append(f"{k2:<22}{v}")
    p3a = stats.get("prop3d_audit") or {}
    if p3a.get("total"):
        lines.append(
            f"prop3d_audit          rbx={p3a['prop3d_rbx']} retopo={p3a['prop3d_retopo']} "
            f"scan={p3a['photogrammetry_scan']} legacy={p3a['legacy_unverified']}"
        )
    for t, f in stats.get("fairness", {}).items():
        lines.append(f"fair to {t}: {f['distances']} ({f['spread_pct']} %)")
    for r in stats.get("terrain_routes", []):
        how = "grandfathered" if r.get("grandfathered") else ("proved" if r.get("proved") else "NOT proved") if r.get("route") else "made the rejected way"
        lines.append(f"terrain {os.path.basename(str(r.get('source')))}: {r.get('route') or 'no rivers / real land'}, {how}")
    import textwrap

    wrapped = []
    for ln in lines:
        wrapped += textwrap.wrap(ln, 70) or [""]
    ax.text(0, 1, "\n".join(wrapped[:46]), color=FG, family="monospace", fontsize=7.4, va="top")
    fig.tight_layout()
    os.makedirs(os.path.dirname(png), exist_ok=True)
    fig.savefig(png, dpi=80, facecolor=BG)
    plt.close(fig)


def main(argv):
    if not argv:
        print(json.dumps({"status": "fail", "summary": "usage: check.py build/worlds/<name>.json [--out DIR]", "next_action": "lune run kit world check <Name>"}))
        return 1
    out_dir = os.path.join("build", "worlds", "checks")
    if "--out" in argv:
        out_dir = argv[argv.index("--out") + 1]
    path = argv[0]
    if not os.path.isfile(path):
        print(json.dumps({"status": "fail", "summary": f"no compiled world {path}", "next_action": "lune run kit world (compiles assets/worlds/*.json)"}))
        return 1
    r = run(path, out_dir)
    print(json.dumps(r))
    return 0 if r["status"] == "pass" else 1


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
