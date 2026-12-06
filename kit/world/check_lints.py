"""check_lints.py — World structural, visual, scale, and design lints:
scale_check, look_lint, fixture_lint, footpath_lint, zfight_lint, design_lint, lamp_density, steep_lint.
"""

import importlib.util
import json
import math
import os
import re
import sys

import numpy as np

_HERE = os.path.dirname(os.path.abspath(__file__))


def _load_voxels():
    mod_key = "_kit_world_shared_check_voxels"
    cached = sys.modules.get(mod_key)
    if cached is not None:
        return cached
    spec = importlib.util.spec_from_file_location(mod_key, os.path.join(_HERE, "check_voxels.py"))
    mod = importlib.util.module_from_spec(spec)
    sys.modules[mod_key] = mod
    spec.loader.exec_module(mod)
    return mod


_VOX = _load_voxels()
_load_kit_module = _VOX._load_kit_module
is_solid = _VOX.is_solid
rot_matrix = _VOX.rot_matrix
part_aabb = _VOX.part_aabb
_ground_height = _VOX._ground_height
_span = _VOX._span
_is_oblique = _VOX._is_oblique
_lane_of = _VOX._lane_of


# ------------------------------------------------------------------ scale sheets

SCALE_SHEETS = {
    "r6": {
        "door": {"w": (4.5, 6.0), "h": (7.5, 9.0)},
        "gate": {"w": (8.0, None), "h": (12.0, None)},
        "room": {"h": (12.0, 14.0)},
        "step": {"rise": (0.9, 1.1), "run": (1.8, 2.5), "width": (4.0, None)},
        "rail": {"h": (2.8, 3.4)},
        "sill": {"h": (3.2, 3.8)},
        "alley": {"w": (8.0, None)},
        "street": {"w": (30.0, None)},
        "runwall": {"len": (40.0, None), "h": (10.0, None)},
        "pushwall": {"h": (18.0, 24.0)},
        "roofgap": {"gap": (2.0, 20.0)},
        # Generator minimums: 5-stud rig + 7.2 jump -> >= 12 clear storey height, >= 4.5x7.5 opening
        "ceiling": {"h": (12.0, None)},
        "opening": {"w": (4.5, None), "h": (7.5, None)},
        "exterior": {"w": (23.0, None), "d": (23.0, None)},
        "mainstreet": {"w": (29.0, 43.0)},
        "lamp_spacing": {"avenue": (90.0, 130.0), "lane": (None, 12.0), "square": (None, 15.0)},
    },
}
LAMP_PLACES = ("avenue", "lane", "square")
LAMP_SIDE = 20.0


def _within(v, rng):
    lo, hi = rng
    return v is not None and (lo is None or v >= lo - 1e-6) and (hi is None or v <= hi + 1e-6)


def scale_check(w, g):
    """[errors], {stats}: every claim against the sheet; alleys / streets / run walls measured too."""
    name = w.get("scale")
    fits = w.get("fits") or []
    if not name:
        return [], {}
    sheet = SCALE_SHEETS.get(name)
    if sheet is None:
        return [f'scale: no sheet "{name}" (known: {", ".join(SCALE_SHEETS)})'], {}
    errors, counts = [], {}
    lane = None
    for f in fits:
        kind = f.get("kind")
        rule = sheet.get(kind)
        label = f'{kind} "{f.get("name") or "?"}" at ({f["pos"][0]:.0f}, {f["pos"][2]:.0f})'
        if rule is None:
            errors.append(f"scale: {label}: no {name} rule for a {kind} (known: {', '.join(sheet)})")
            continue
        if kind not in ("alley", "street", "mainstreet") and (f.get("ground") is not None or f.get("cross") is not None):
            errors.append(f'scale: {label}: "ground" / "cross" are an alley\'s or a street\'s (a {kind} has one height: pos)')
            continue
        counts[kind] = counts.get(kind, 0) + 1
        size = f.get("size") or [None, None, None]
        got = {}
        if kind in ("door", "gate", "opening"):
            got = {"w": size[0], "h": size[1]}
        elif kind in ("room", "rail", "pushwall", "ceiling"):
            got = {"h": size[1]}
        elif kind == "sill":
            got = {"h": f.get("sill", size[1])}
        elif kind == "step":
            got = {"rise": f.get("rise"), "run": f.get("run"), "width": f.get("width")}
        elif kind == "runwall":
            got = {"len": max(size[0], size[2]), "h": size[1]}
        elif kind == "roofgap":
            a, b = f.get("from"), f.get("to")
            got = {"gap": math.dist(a, b) if a and b else size[0]}
        elif kind == "lamp_spacing":
            errors.extend(f"scale: {label}: {why}" for why in lamp_spacing(w, f, rule))
            continue
        elif kind == "exterior":
            got = {"w": size[0], "d": size[2]}
        elif kind in ("alley", "street", "mainstreet"):
            a, b = f.get("from"), f.get("to")
            if not (a and b):
                errors.append(f"scale: {label}: an {kind} claim needs from / to (its centre line)")
                continue
            ax = 2 if abs(b[0] - a[0]) >= abs(b[1] - a[1]) else 0
            oblique = _is_oblique(b[0] - a[0], b[1] - a[1])
            n = max(2, int(math.ceil(math.dist(a, b) * (4 if oblique else 1))) + 1)
            spans = []
            ground, cross = f.get("ground"), f.get("cross")

            def number(v):
                return isinstance(v, (int, float)) and not isinstance(v, bool) and math.isfinite(v)

            sloped = isinstance(ground, (list, tuple)) and len(ground) == 2 and all(number(v) for v in ground)
            if ground is not None and not sloped:
                errors.append(f'scale: {label}: "ground" is the floor\'s height at from and at to: two numbers')
                continue
            if cross is not None and not (sloped and number(cross)):
                errors.append(f'scale: {label}: "cross" is one number (the floor\'s climb across the street), with "ground"')
                continue
            length = math.dist(a, b)
            if sloped and length < 1e-6:
                errors.append(f"scale: {label}: from and to are one point: a claim on sloping ground needs a line")
                continue
            if oblique or sloped:
                lane = lane or _lane_of(w, g)
                ux, uz = -(b[1] - a[1]) / length, (b[0] - a[0]) / length
            for k in range(n):
                t = k / (n - 1)
                px, pz = a[0] + (b[0] - a[0]) * t, a[1] + (b[1] - a[1]) * t
                if sloped:
                    ax_, az_ = (b[0] - a[0]) / length, (b[1] - a[1]) / length
                    here = px * ax_ + pz * az_
                    start = math.floor(here + 1e-9)
                    sides = []
                    for sgn in (-1, 1):
                        runs = []
                        for step in (0.0, 0.25, 0.5, 0.75):
                            off = start + step - here
                            tt = t + off / length
                            r = lane.run_on(px + ax_ * off, ground[0] + (ground[1] - ground[0]) * tt, pz + az_ * off,
                                            sgn * ux, sgn * uz, sgn * (cross or 0.0))
                            if r is not None:
                                runs.append(r)
                        sides.append(min(runs) if runs else None)
                    sp = None if None in sides else sides[0] + sides[1]
                elif oblique:
                    sp = lane.span(px, f["pos"][1], pz, ux, uz)
                else:
                    sp = _span(g, px, f["pos"][1], pz, ax)
                if sp is not None:
                    spans.append(sp)
            got = {"w": min(spans) if spans else None}
            if not spans:
                errors.append(f"scale: {label}: no walls either side to measure (is it a lane?)")
                continue
        bad = [f"{k} {got.get(k) if got.get(k) is None else round(got[k], 2)} (wants {r[0]}..{'' if r[1] is None else r[1]})"
               for k, r in rule.items() if not _within(got.get(k), r)]
        if kind == "runwall" and not bad:
            ax = 0 if size[0] >= size[2] else 2
            other = 2 - ax
            ok_face = False
            yaw = math.radians(float(f.get("yaw") or 0.0))
            cy, sy = math.cos(yaw), math.sin(yaw)
            turned = abs(math.sin(2 * yaw)) > 1e-9
            if turned:
                lane = lane or _lane_of(w, g)
            for sgn in (-1, 1):
                clear = True
                face = []
                for t in np.arange(-size[ax] / 2 + 1, size[ax] / 2 - 1 + 1e-6, max(1.0, g.res)):
                    for yy in np.arange(f["pos"][1] - size[1] / 2 + 2, f["pos"][1] + size[1] / 2 - 1 + 1e-6, max(1.0, g.res)):
                        off = [0.0, 0.0, 0.0]
                        off[ax] = t
                        off[other] = sgn * (size[other] / 2 + g.res * 0.75)
                        pt = [f["pos"][0] + cy * off[0] + sy * off[2], yy, f["pos"][2] - sy * off[0] + cy * off[2]]
                        if turned:
                            face.append(pt)
                            continue
                        i = g.index(pt)
                        if 0 <= i[0] < g.n[0] and 0 <= i[1] < g.n[1] and 0 <= i[2] < g.n[2] and g.occ[i[0], i[1], i[2]]:
                            clear = False
                            break
                    if not clear:
                        break
                if turned and face:
                    clear = not lane.proud(face)
                ok_face = ok_face or clear
            if not ok_face:
                bad.append("not flush: something stands proud on both long faces")
        if bad:
            errors.append(f"scale: {label} does not fit the {name} rig: " + "; ".join(bad))
    return errors, {"scale_sheet": name, "scale_claims": counts}


# ------------------------------------------------------------------ look_lint


def look_lint(w, out=None):
    """Detect floaters, buried parts, trees growing through buildings, and rocks/trunks blocking roads."""
    parts = [p for p in w.get("parts", []) if not p.get("backdrop")]
    grounds = [g for g in (w.get("terrain") or {}).get("ground", []) if not g.get("backdrop")]
    if not parts:
        return []

    solids_t = (w.get("terrain") or {}).get("solids") or []

    def gh(x, z):
        best = None
        for op in solids_t:
            sp = op.get("spec") or {}
            if op.get("kind") == "sdf":
                sdf = _load_kit_module("sdf")
                lo_, hi_ = sdf.bounds(sp)
                if lo_[0] <= x <= hi_[0] and lo_[2] <= z <= hi_[2]:
                    y = hi_[1]
                    while y >= lo_[1]:
                        if sdf.at(sp, x, y, z)[0] < 0:
                            under, over = y, y + 1.0
                            while over - under > 0.01:
                                mid = (under + over) / 2
                                if sdf.at(sp, x, mid, z)[0] < 0:
                                    under = mid
                                else:
                                    over = mid
                            best = over if best is None else max(best, over)
                            break
                        y -= 1.0
                continue
            c = sp.get("center")
            if not c:
                continue
            if op.get("kind") == "ball" and sp.get("radius"):
                d2 = (x - c[0]) ** 2 + (z - c[2]) ** 2
                if d2 < sp["radius"] ** 2:
                    h = c[1] + (sp["radius"] ** 2 - d2) ** 0.5
                    best = h if best is None else max(best, h)
            elif op.get("kind") == "block" and sp.get("size"):
                sz = sp["size"]
                if abs(x - c[0]) <= sz[0] / 2 and abs(z - c[2]) <= sz[2] / 2:
                    h = c[1] + sz[1] / 2
                    best = h if best is None else max(best, h)
        for g in grounds:
            fx, fz = (x - g["x0"]) / g["step"], (z - g["z0"]) / g["step"]
            if 0 <= fx <= g["nx"] - 1 and 0 <= fz <= g["nz"] - 1:
                ix, iz = min(int(fx), g["nx"] - 2), min(int(fz), g["nz"] - 2)
                tx, tz = fx - ix, fz - iz
                H, nz = g["heights"], g["nz"]
                h = ((H[ix * nz + iz] * (1 - tx) + H[(ix + 1) * nz + iz] * tx) * (1 - tz)
                     + (H[ix * nz + iz + 1] * (1 - tx) + H[(ix + 1) * nz + iz + 1] * tx) * tz)
                best = h if best is None else max(best, h)
        return best

    boxes = [part_aabb(p) for p in parts]
    under = []
    for (a, b) in boxes:
        hs = [gh(x, z) for x, z in ((a[0], a[2]), (b[0], a[2]), (a[0], b[2]), (b[0], b[2]), ((a[0] + b[0]) / 2, (a[2] + b[2]) / 2))]
        hs = [h for h in hs if h is not None]
        under.append((min(hs), max(hs)) if hs else (None, None))
    warns = []

    def where(i):
        p = parts[i]
        return f"{p.get('name', 'Part')} at ({p['pos'][0]:.0f}, {p['pos'][1]:.0f}, {p['pos'][2]:.0f})"

    buried = [i for i, (a, b) in enumerate(boxes) if under[i][1] is not None and b[1] < under[i][0] - 0.3]
    if buried:
        warns.append(f"look: {len(buried)} part(s) lie wholly under the land (wasted budget), e.g. {where(buried[0])}")

    solid = [i for i, p in enumerate(parts) if is_solid(p)]
    cell = 16.0
    index = {}
    for i in solid:
        a, b = boxes[i]
        for cx in range(int(np.floor(a[0] / cell)), int(np.floor(b[0] / cell)) + 1):
            for cz in range(int(np.floor(a[2] / cell)), int(np.floor(b[2] / cell)) + 1):
                index.setdefault((cx, cz), []).append(i)

    def touching(i):
        a, b = boxes[i]
        seen = set()
        for cx in range(int(np.floor(a[0] / cell)), int(np.floor(b[0] / cell)) + 1):
            for cz in range(int(np.floor(a[2] / cell)), int(np.floor(b[2] / cell)) + 1):
                for j in index.get((cx, cz), ()):
                    if j == i or j in seen:
                        continue
                    seen.add(j)
                    c, d = boxes[j]
                    if np.all(a <= d + 0.35) and np.all(c <= b + 0.35):
                        yield j

    floor_y = min((boxes[i][0][1] for i in solid), default=0.0)
    grounded = [i for i in solid if ((boxes[i][0][1] <= floor_y + 1.0) if under[i][0] is None else (boxes[i][0][1] <= under[i][1] + 0.6))]
    held = set(grounded)
    queue = list(grounded)
    while queue:
        i = queue.pop()
        for j in touching(i):
            if j not in held:
                held.add(j)
                queue.append(j)
    floaters = [i for i in solid if i not in held]
    if out is not None:
        out["floaters"] = [(str(parts[i].get("name") or "Part"), list(parts[i]["pos"])) for i in floaters]
    if floaters:
        warns.append(f"look: {len(floaters)} solid part(s) float, touching neither the land nor anything on it, e.g. {where(floaters[0])}")

    tree = {"Trunk", "Needles", "Canopy", "Frond", "Branch"}
    built = {"Wall", "TowerWall", "Building", "RuinWall", "Log", "Roof", "Slab", "RoomFloor"}
    clips = set()
    bindex = {}
    for j, q in enumerate(parts):
        if q.get("name") in built:
            c, d = boxes[j]
            for cx in range(int(np.floor(c[0] / cell)), int(np.floor(d[0] / cell)) + 1):
                for cz in range(int(np.floor(c[2] / cell)), int(np.floor(d[2] / cell)) + 1):
                    bindex.setdefault((cx, cz), []).append(j)
    for i, p in enumerate(parts):
        if p.get("name") in tree:
            a, b = boxes[i]
            hit = False
            for cx in range(int(np.floor(a[0] / cell)), int(np.floor(b[0] / cell)) + 1):
                for cz in range(int(np.floor(a[2] / cell)), int(np.floor(b[2] / cell)) + 1):
                    for j in bindex.get((cx, cz), ()):
                        c, d = boxes[j]
                        if np.all(a + 0.5 < d) and np.all(c + 0.5 < b):
                            hit = True
                            break
                    if hit:
                        break
                if hit:
                    break
            if hit:
                clips.add(i)
    if clips:
        warns.append(f"look: {len(clips)} tree part(s) grow through a building or wall, e.g. {where(min(clips))}")

    roads = [boxes[i] for i, p in enumerate(parts) if p.get("name") in ("Road", "Path", "PathJoint")]
    strokes = w.get("paints") or []
    blockers = []
    for i, p in enumerate(parts):
        if not (p.get("name") in ("Rock", "Spire", "Boulder", "Gravestone", "Trunk", "Stone", "TrunkCollider")
                or p.get("meshCollide")) or not is_solid(p):
            continue
        a, b = boxes[i]
        if under[i][1] is not None and b[1] - under[i][1] < 1.5:
            continue
        hit = any(np.all(a[[0, 2]] < d[[0, 2]]) and np.all(c[[0, 2]] < b[[0, 2]]) for (c, d) in roads)
        if not hit:
            x, z = p["pos"][0], p["pos"][2]
            for s in strokes:
                pts = s.get("points") or []
                r = s.get("width", 8) / 2
                for k in range(len(pts) - 1):
                    (x1, _, z1), (x2, _, z2) = pts[k], pts[k + 1]
                    vx, vz = x2 - x1, z2 - z1
                    t = max(0.0, min(1.0, ((x - x1) * vx + (z - z1) * vz) / max(vx * vx + vz * vz, 1e-9)))
                    if (x - x1 - vx * t) ** 2 + (z - z1 - vz * t) ** 2 < r * r:
                        hit = True
                        break
                if hit:
                    break
        if hit:
            blockers.append(i)
    if blockers:
        warns.append(f"look: {len(blockers)} rock(s) / trunk(s) stand in a road or worn trail, e.g. {where(blockers[0])} — add the road to that step's \"avoid\"")
    return warns


# ------------------------------------------------------------------ street fixtures + footpath_lint

FIXTURE_WORDS = {
    "plinth", "pedestal", "pole", "post", "lamppost", "bollard", "bench", "fountain", "statue", "pump", "well",
    "brazier", "fingerpost", "milestone", "grate", "hatch", "lantern", "signpost",
}
FOOTPATH = 7.0
FOOTPATH_STEP = 1.5
ROAD_NAMES = {"Road", "Path", "Street", "Pavement", "Sidewalk", "Footpath"}


def _name_words(name):
    s = str(name or "")
    words = re.findall(r"[A-Z]+(?![a-z])|[A-Z]?[a-z]+", s)
    return {x.lower() for x in words} | {re.sub(r"[^a-z]", "", s.lower())}


def is_fixture(name):
    return bool(_name_words(name) & FIXTURE_WORDS)


def fixture_lint(look):
    """[errors]: street fixtures that float (look: the dict look_lint filled)."""
    bad = [(n, pos) for n, pos in look.get("floaters") or [] if is_fixture(n)]
    if not bad:
        return []
    n, pos = bad[0]
    return [f"fixture: {len(bad)} street fixture(s) float, touching neither the land nor anything on it, e.g. {n} at "
            f"({pos[0]:.0f}, {pos[1]:.0f}, {pos[2]:.0f}) - stand it on the land (a row's \"ground\": true) or on what "
            "holds it (0 floating plinths)"]


def footpath_lint(w):
    """([errors], {stats}): every road part keeps FOOTPATH studs clear across it past solid things standing on it."""
    parts = [p for p in w.get("parts", []) if not p.get("backdrop")]
    roads = [i for i, p in enumerate(parts) if p.get("name") in ROAD_NAMES and isinstance(p.get("size"), list)]
    if not roads:
        return [], {"footpath_roads": 0}
    boxes = [part_aabb(p) for p in parts]
    cell = 16.0
    index = {}
    for i, p in enumerate(parts):
        if p.get("name") in ROAD_NAMES or p.get("name") == "PathJoint" or not is_solid(p):
            continue
        a, b = boxes[i]
        for cx in range(int(np.floor(a[0] / cell)), int(np.floor(b[0] / cell)) + 1):
            for cz in range(int(np.floor(a[2] / cell)), int(np.floor(b[2] / cell)) + 1):
                index.setdefault((cx, cz), []).append(i)
    errors = []
    narrow = 0
    worst = None
    for ri in roads:
        rp = parts[ri]
        r = rot_matrix(rp)
        size = np.array(rp["size"], float)
        centre = np.array(rp["pos"], float)
        flat = sorted(range(3), key=lambda k: abs(r[1, k]))[:2]
        up = ({0, 1, 2} - set(flat)).pop()
        along, across = (flat[0], flat[1]) if size[flat[0]] >= size[flat[1]] else (flat[1], flat[0])
        L, W = size[along] / 2, size[across] / 2
        top = centre[1] + abs(r[1, up]) * size[up] / 2
        need = min(FOOTPATH, 2 * W)
        a, b = boxes[ri]
        seen = set()
        spans = []
        for cx in range(int(np.floor(a[0] / cell)), int(np.floor(b[0] / cell)) + 1):
            for cz in range(int(np.floor(a[2] / cell)), int(np.floor(b[2] / cell)) + 1):
                for j in index.get((cx, cz), ()):
                    if j in seen:
                        continue
                    seen.add(j)
                    c, d = boxes[j]
                    if c[1] > top + FOOTPATH_STEP or d[1] < top + FOOTPATH_STEP:
                        continue
                    q = parts[j]
                    qr = rot_matrix(q)
                    qh = np.array(q["size"], float) / 2
                    corners = np.array([[sx, sy, sz] for sx in (-1, 1) for sy in (-1, 1) for sz in (-1, 1)]) * qh
                    world = corners @ qr.T + np.array(q["pos"], float)
                    loc = (world - centre) @ r
                    whole = (loc[:, along].max() - loc[:, along].min()) * (loc[:, across].max() - loc[:, across].min())
                    a0, a1 = max(loc[:, along].min(), -L), min(loc[:, along].max(), L)
                    c0, c1 = max(loc[:, across].min(), -W), min(loc[:, across].max(), W)
                    if a1 - a0 > 0.25 and c1 - c0 > 0.25 and (a1 - a0) * (c1 - c0) >= 0.5 * whole:
                        spans.append((a0, a1, c0, c1, j))
        for (a0, a1, _, _, j) in spans:
            cuts = sorted((s[2], s[3]) for s in spans if s[0] < a1 and a0 < s[1])
            best, at = 0.0, -W
            for c0, c1 in cuts:
                best = max(best, c0 - at)
                at = max(at, c1)
            best = max(best, W - at)
            if best < need - 1e-6:
                narrow += 1
                if worst is None or best < worst[0]:
                    q = parts[j]
                    worst = (best, q.get("name", "Part"), q["pos"], rp["pos"], need)
    if worst:
        best, qn, qp, rpos, need = worst
        errors.append(f"footpath: {narrow} thing(s) on a road leave less than {need:.0f} studs clear across it - the "
                      f"worst {qn} at ({qp[0]:.0f}, {qp[1]:.0f}, {qp[2]:.0f}) leaves {best:.1f} on the road at "
                      f"({rpos[0]:.0f}, {rpos[2]:.0f}) - move it to the road's edge or off it "
                      f"(>= {FOOTPATH:.0f}-stud clear footpath)")
    return errors, {"footpath_roads": len(roads), "footpath_narrow": narrow}


# ------------------------------------------------------------------ z-fighting

# Two coplanar faces within ZFIGHT_TOL studs facing the same direction with different
# material/color and overlapping by more than ZFIGHT_AREA sq studs flicker in Roblox.
# Undersides (ceilings/arches) are checked where a floor lies >= ZFIGHT_CEIL_CLEAR below.
ZFIGHT_TOL = 0.03
ZFIGHT_AREA = 0.1
ZFIGHT_BURY_OPACITY = 0.05
ZFIGHT_CEIL_CLEAR = 2.0
_ZF_NQ = 50.0


def _zf_floor_below(q, boxes, grounds, skip):
    """Distance straight down from q to the first opaque box top or terrain ground; None if void."""
    best = None
    for o, (c, r, h) in enumerate(boxes):
        if o in skip:
            continue
        p = (q - c) @ r
        d = -r[1, :]
        t0, t1 = 0.0, math.inf
        hit = True
        for a in range(3):
            if abs(d[a]) < 1e-12:
                if abs(p[a]) > h[a] + 1e-6:
                    hit = False
                    break
                continue
            ta, tb = (-h[a] - p[a]) / d[a], (h[a] - p[a]) / d[a]
            if ta > tb:
                ta, tb = tb, ta
            t0, t1 = max(t0, ta), min(t1, tb)
            if t0 > t1:
                hit = False
                break
        if hit and (best is None or t0 < best):
            best = t0
    for gr in grounds:
        hy = float(_ground_height(gr, [q[0]], [q[2]])[0])
        if np.isfinite(hy) and hy <= q[1] + 1e-6:
            best = q[1] - hy if best is None else min(best, q[1] - hy)
    return best


def _zf_clip(poly, a, b, c):
    out = []
    for m in range(len(poly)):
        P, Q = poly[m], poly[(m + 1) % len(poly)]
        fp, fq = a * P[0] + b * P[1] - c, a * Q[0] + b * Q[1] - c
        if fp <= 0:
            out.append(P)
        if (fp < 0) != (fq < 0) and abs(fp - fq) > 1e-12:
            t = fp / (fp - fq)
            out.append((P[0] + t * (Q[0] - P[0]), P[1] + t * (Q[1] - P[1])))
    return out


def _zf_area(poly):
    s = 0.0
    for m in range(len(poly)):
        x0, y0 = poly[m]
        x1, y1 = poly[(m + 1) % len(poly)]
        s += x0 * y1 - x1 * y0
    return abs(s) / 2


def _zf_probes(poly, step=0.5, cap=15):
    us = [q[0] for q in poly]
    vs = [q[1] for q in poly]
    mu, mv = sum(us) / len(us), sum(vs) / len(vs)
    pts = [(mu, mv)]
    for q in poly:
        d = math.hypot(q[0] - mu, q[1] - mv) or 1.0
        pts.append((q[0] + (mu - q[0]) * 0.01 / d, q[1] + (mv - q[1]) * 0.01 / d))
    for m in range(len(poly)):
        P, Q = poly[m], poly[(m + 1) % len(poly)]
        e = ((P[0] + Q[0]) / 2, (P[1] + Q[1]) / 2)
        d = math.hypot(e[0] - mu, e[1] - mv) or 1.0
        pts.append((e[0] + (mu - e[0]) * 0.01 / d, e[1] + (mv - e[1]) * 0.01 / d))
    nu = min(cap, max(2, int((max(us) - min(us)) / step) + 1))
    nv = min(cap, max(2, int((max(vs) - min(vs)) / step) + 1))

    def inside(u, v):
        sgn = 0
        for m in range(len(poly)):
            P, Q = poly[m], poly[(m + 1) % len(poly)]
            c = (Q[0] - P[0]) * (v - P[1]) - (Q[1] - P[1]) * (u - P[0])
            if abs(c) < 1e-12:
                continue
            if sgn == 0:
                sgn = 1 if c > 0 else -1
            elif (c > 0) != (sgn > 0):
                return False
        return True

    for a in range(nu):
        for b in range(nv):
            u = min(us) + (max(us) - min(us)) * (a + 0.5) / nu
            v = min(vs) + (max(vs) - min(vs)) * (b + 0.5) / nv
            if inside(u, v):
                pts.append((u, v))
    return pts


def zfight_lint(w, tol=ZFIGHT_TOL, min_area=ZFIGHT_AREA):
    """-> (errors, pairs): coplanar visible block faces of two looks overlapping above min_area."""
    seen = [p for p in w.get("parts", []) if p.get("class") in ("Part", "SpawnLocation")
            and (p.get("shape") or "Block") == "Block" and float(p.get("transparency") or 0) < 1]
    if not seen:
        return [], []
    rots = [rot_matrix(p) for p in seen]
    lo, hi = [], []
    for p, r in zip(seen, rots):
        e = np.abs(r) @ (np.array(p["size"], float) / 2)
        c = np.array(p["pos"], float)
        lo.append(c - e)
        hi.append(c + e)
    lo, hi = np.array(lo), np.array(hi)
    opaque = np.array([float(p.get("transparency") or 0) <= ZFIGHT_BURY_OPACITY for p in seen])
    sizes = [np.array(p["size"], float) / 2 for p in seen]
    poss = [np.array(p["pos"], float) for p in seen]

    def buried(q, skip):
        for o in np.nonzero(opaque & np.all((lo <= q + 1e-6) & (hi >= q - 1e-6), axis=1))[0]:
            if o in skip:
                continue
            if np.all(np.abs((q - poss[o]) @ rots[o]) <= sizes[o] + 1e-6):
                return True
        return False

    terr = w.get("terrain") or {}
    floor_boxes = [(poss[o], rots[o], sizes[o]) for o in range(len(seen)) if opaque[o]]
    floor_owner = [o for o in range(len(seen)) if opaque[o]]
    for s in terr.get("solids") or []:
        if s.get("size") and s.get("pos"):
            floor_boxes.append((np.array(s["pos"], float), rot_matrix(s), np.array(s["size"], float) / 2))
    grounds = terr.get("ground") or []

    faces = []
    for i, (p, r) in enumerate(zip(seen, rots)):
        h = sizes[i]
        for ax in range(3):
            j, k = (ax + 1) % 3, (ax + 2) % 3
            for s in (-1, 1):
                n = s * r[:, ax]
                fc = poss[i] + n * h[ax]
                faces.append((i, n, float(n @ fc), fc, r[:, j], h[j], r[:, k], h[k]))
    if not faces:
        return [], []
    flo = np.array([f[3] - np.abs(f[4]) * f[5] - np.abs(f[6]) * f[7] - tol for f in faces])
    fhi = np.array([f[3] + np.abs(f[4]) * f[5] + np.abs(f[6]) * f[7] + tol for f in faces])
    looks = [(seen[f[0]].get("material"), tuple(seen[f[0]].get("color") or ())) for f in faces]
    buckets = {}
    keys = []
    for fi, f in enumerate(faces):
        n, d = f[1], f[2]
        key = (int(round(n[0] * _ZF_NQ)), int(round(n[1] * _ZF_NQ)), int(round(n[2] * _ZF_NQ)), math.floor(d / tol))
        keys.append(key)
        buckets.setdefault(key, []).append(fi)
    bucket_idx = {k: np.array(v) for k, v in buckets.items()}
    pairs = []
    steps = (-1, 0, 1)
    for fa, A in enumerate(faces):
        ka = keys[fa]
        cand = []
        for dx in steps:
            for dy in steps:
                for dz in steps:
                    for dd in steps:
                        b = bucket_idx.get((ka[0] + dx, ka[1] + dy, ka[2] + dz, ka[3] + dd))
                        if b is not None:
                            cand.append(b[b > fa])
        if not cand:
            continue
        cand = np.concatenate(cand)
        if cand.size == 0:
            continue
        near = cand[np.all((flo[cand] <= fhi[fa]) & (fhi[cand] >= flo[fa]), axis=1)]
        ia, na, da, ca, ua, hua, va, hva = A
        for fb in near.tolist():
            ib, nb, db, cb, ub, hub, vb, hvb = faces[fb]
            if ia == ib or looks[fa] == looks[fb] or float(na @ nb) < 0.9999 or abs(da - db) > tol:
                continue
            corners = [cb + su * hub * ub + sv * hvb * vb for su, sv in ((-1, -1), (1, -1), (1, 1), (-1, 1))]
            poly = [(float((q - ca) @ ua), float((q - ca) @ va)) for q in corners]
            for e in ((1, 0, hua), (-1, 0, hua), (0, 1, hva), (0, -1, hva)):
                poly = _zf_clip(poly, *e)
                if not poly:
                    break
            if len(poly) < 3:
                continue
            area = _zf_area(poly)
            if area <= min_area:
                continue
            if all(buried(ca + ua * u + va * v + na * 0.05, (ia, ib)) for u, v in _zf_probes(poly)):
                continue
            mu = sum(q[0] for q in poly) / len(poly)
            mv = sum(q[1] for q in poly) / len(poly)
            at = ca + ua * mu + va * mv
            ceiling = bool(na[1] < -0.7)
            if ceiling:
                skip = {k for k, o in enumerate(floor_owner) if o in (ia, ib)}
                gap = _zf_floor_below(at + na * 0.01, floor_boxes, grounds, skip)
                if gap is None or gap + 0.01 < ZFIGHT_CEIL_CLEAR - 1e-6:
                    continue
            pa, pb = seen[ia], seen[ib]
            pairs.append({"a": pa.get("name"), "b": pb.get("name"), "area": round(area, 2), "gap": round(abs(da - db), 3),
                          "at": [round(float(x), 1) for x in at],
                          "looks": [f"{pa.get('material')}", f"{pb.get('material')}"], "ceiling": ceiling})
    pairs.sort(key=lambda x: -x["area"])
    if not pairs:
        return [], []
    total = sum(x["area"] for x in pairs)
    top = pairs[0]
    ceil = sum(1 for x in pairs if x["ceiling"])
    errors = [f"z-fighting: {len(pairs)} pair(s) of faces of two looks lie in one plane and overlap ({total:.0f} sq studs; "
              f"the largest: \"{top['a']}\" ({top['looks'][0]}) and \"{top['b']}\" ({top['looks'][1]}), {top['area']:.0f} sq studs at "
              f"({top['at'][0]:.0f}, {top['at'][1]:.1f}, {top['at'][2]:.0f})"
              f"{', an underside seen from the floor below' if top['ceiling'] else ''})"
              f"{f' ({ceil} of them undersides: ceilings)' if ceil else ''} - they flicker in Roblox; move one face 0.08+ "
              f"studs clear of the other, or cut one where the other lies"]
    return errors, pairs


# ------------------------------------------------------------------ design_lint

_PRIMITIVE_GRANDFATHERED = frozenset({
    "SelftestTrap", "SelftestTrapFixed", "SelftestScale", "SelftestScaleFixed",
    "SelftestValley", "SelftestVaelmouth", "SelftestVaelmouthFixed",
    "SelftestTown", "SelftestTownTight",
    "SelftestTownBent", "SelftestTownBentTight",
    "SelftestTownSlope",
    "SelftestTownYards",
    "SelftestRooms",
    "SelftestZFight", "SelftestZFightFixed",
})

_MESH_GENERATORS = {
    "forest": "meshes",
    "tree": "mesh",
    "rocks": "meshes",
}
_BUILDING_ALWAYS_PRIMITIVE = True


def _find_blueprint(world_path, name):
    """Locate matching blueprint for compiled world path (.../build/worlds/<Name>.json)."""
    build_dir = os.path.dirname(os.path.abspath(world_path))
    root_candidates = [
        os.path.dirname(os.path.dirname(build_dir)),
        os.path.dirname(os.path.dirname(os.path.dirname(build_dir))),
    ]
    for root in root_candidates:
        candidate = os.path.join(root, "assets", "worlds", f"{name}.json")
        if os.path.isfile(candidate):
            return candidate
        snake = re.sub(r"(?<!^)(?=[A-Z])", "_", name).lower()
        selftest_candidate = os.path.join(root, "kit", "selftest", "world", f"_{snake}.json")
        if os.path.isfile(selftest_candidate):
            return selftest_candidate
    return None


def _is_name(v):
    return isinstance(v, str) and bool(v.strip())


def _laid_steps(bp):
    """Expand blueprint build steps with prefabs inlined."""
    steps = bp.get("build") or []
    prefabs = bp.get("prefabs")
    if not isinstance(prefabs, dict):
        return steps
    out = []

    def opened(items, depth):
        for step in items:
            spec = step.get("prefab") if isinstance(step, dict) and len(step) == 1 else None
            inner = prefabs.get(spec.get("name")) if isinstance(spec, dict) and isinstance(spec.get("name"), str) else None
            if isinstance(inner, list) and depth < 4 and len(out) < 8000:
                opened(inner, depth + 1)
            else:
                out.append(step)

    opened(steps, 0)
    return out


def design_lint(world_path, name, blueprint=None):
    """Check blueprint for primitive-only generators lacking mesh/skin/facade assets.

    Returns ([errors], [warnings], {stats}).
    """
    bp_path = blueprint if isinstance(blueprint, str) and os.path.isfile(blueprint) else _find_blueprint(world_path, name)
    if not bp_path:
        return [], [], {}
    try:
        with open(bp_path, encoding="utf-8") as fh:
            bp = json.load(fh)
    except (OSError, ValueError):
        return [], [], {}
    build_steps = _laid_steps(bp)
    faults = []
    for step in build_steps:
        if not isinstance(step, dict):
            continue
        for gen, mesh_field in _MESH_GENERATORS.items():
            spec = step.get(gen)
            if spec is None:
                continue
            if not spec.get(mesh_field):
                label = spec.get("name") or f"{gen} at {spec.get('center') or spec.get('pos') or '?'}"
                faults.append(f'design: "{gen}" step "{label}" uses only primitive parts — add "{mesh_field}": [<mesh names>] (scanned or generated) to reach production quality')
        if _BUILDING_ALWAYS_PRIMITIVE and step.get("building") is not None and not ((step["building"] or {}).get("skin") or _is_name((step["building"] or {}).get("facade"))):
            spec = step["building"]
            label = spec.get("name") or f"building at {spec.get('center') or '?'}"
            faults.append(f'design: "building" step "{label}" produces primitive box-and-wall geometry — replace with mesh buildings (kit world import), a "skin", or a "facade" module prefix')
        _skins = step["town"].get("skins") if isinstance(step.get("town"), dict) else None
        if _BUILDING_ALWAYS_PRIMITIVE and isinstance(step.get("town"), dict) and not (isinstance(_skins, str) and _skins.strip()):
            label = step["town"].get("name") or "town"
            faults.append(f'design: "town" step "{label}" builds every house as primitive box-and-wall geometry — give it "skins": "<prefix>" and one house mesh per type (lune run kit world town <Name> lists the types)')
        if _BUILDING_ALWAYS_PRIMITIVE and step.get("city") is not None:
            spec = step["city"] if isinstance(step["city"], dict) else {}
            label = spec.get("name") or f"city at {spec.get('center') or '?'}"
            faults.append(f'design: "city" step "{label}" is a regular grid of primitive box blocks — lay the place out with a "town" step (streets round a closed square, terraced lots, landmark vista: lune run kit world town <Name>) and give it "skins"')
    if not faults:
        return [], [], {"design_blueprint": bp_path}
    grandfathered = name in _PRIMITIVE_GRANDFATHERED
    if grandfathered:
        return [], [f"improve: {f}" for f in faults], {"design_blueprint": bp_path, "design_grandfathered": True}
    return faults, [], {"design_blueprint": bp_path}


# ------------------------------------------------------------------ lamps

LAMP_REACH = 80.0
LAMP_CROWD = 3
LAMP_MIN = 6
LAMP_SAME = 4.0


def lamp_points(w):
    """Deduplicated (x, z) points for all lit lamps or lamp mesh placeholders."""
    pts = []
    for p in w.get("parts") or []:
        if p.get("backdrop") or not isinstance(p.get("pos"), list) or len(p["pos"]) < 3:
            continue
        nm = str(p.get("name") or "").lower()
        mesh = str(p.get("mesh") or "").lower()
        lit = any(isinstance(c, dict) and c.get("kind") == "light" for c in p.get("children") or [])
        if (lit and ("lamp" in nm or "lantern" in nm)) or ("lamp" in mesh or "lantern" in mesh):
            try:
                pts.append((float(p["pos"][0]), float(p["pos"][2])))
            except (TypeError, ValueError):
                continue
    lamps = []
    for x, z in pts:
        if all((x - a) ** 2 + (z - b) ** 2 > LAMP_SAME ** 2 for a, b in lamps):
            lamps.append((x, z))
    return lamps


def lamp_spacing(w, f, rule):
    """[why ...]: validate a lamp_spacing scale claim for avenue, lane, or square."""
    place = f.get("place")
    if place not in LAMP_PLACES:
        return [f'"place" is one of {" | ".join(LAMP_PLACES)} (got {place!r})']
    lamps = lamp_points(w)
    if place == "square":
        size = f.get("size") or []
        if len(size) < 3:
            return ["a square's lamps need its size: [w, h, d]"]
        cx, cz = f["pos"][0], f["pos"][2]
        hw, hd = size[0] / 2, size[2] / 2
        corners = [(cx - hw, cz - hd), (cx + hw, cz - hd), (cx + hw, cz + hd), (cx - hw, cz + hd)]
        on = [(x, z) for x, z in lamps if abs(x - cx) <= hw + 1e-6 and abs(z - cz) <= hd + 1e-6]
        far = [(x, z) for x, z in on if min(math.dist((x, z), c) for c in corners) > rule["square"][1] + 1e-6]
        if far:
            x, z = far[0]
            return [f"{len(far)} lamp(s) stand off the square's corners (a square is lit at its corners, within "
                    f"{rule['square'][1]:.0f} studs), e.g. one at ({x:.0f}, {z:.0f})"]
        return []
    a, b = f.get("from"), f.get("to")
    if not (a and b) or math.dist(a, b) < 1e-6:
        return [f"a {place}'s lamps need from / to (its centre line)"]
    L = math.dist(a, b)
    ux, uz = (b[0] - a[0]) / L, (b[1] - a[1]) / L
    on = []
    for x, z in lamps:
        t = (x - a[0]) * ux + (z - a[1]) * uz
        side = (x - a[0]) * -uz + (z - a[1]) * ux
        if -1e-6 <= t <= L + 1e-6 and abs(side) <= LAMP_SIDE:
            on.append((t, side, x, z))
    on.sort()
    if place == "lane":
        at = [p for p in f.get("at") or [] if isinstance(p, (list, tuple)) and len(p) == 2]
        far = [(x, z) for _, _, x, z in on if not at or min(math.dist((x, z), p) for p in at) > rule["lane"][1] + 1e-6]
        if far:
            x, z = far[0]
            return [f"{len(far)} lamp(s) on the lane stand where it names no junction or door (\"at\"; within "
                    f"{rule['lane'][1]:.0f} studs), e.g. one at ({x:.0f}, {z:.0f}) - a lane is lit only where it meets "
                    "another or at a door"]
        return []
    lo, hi = rule["avenue"]
    if len(on) < 2:
        return [f"an avenue's lamps: {len(on)} found within {LAMP_SIDE:.0f} studs of its line (it is lit along its length)"]
    out = []
    for (t0, s0, x0, z0), (t1, s1, x1, z1) in zip(on, on[1:]):
        gap = t1 - t0
        if not _within(gap, (lo, hi)):
            out.append(f"two lamps {gap:.0f} studs apart along the avenue at ({x0:.0f}, {z0:.0f}) and ({x1:.0f}, "
                       f"{z1:.0f}) (wants {lo:.0f}..{hi:.0f})")
        if s0 * s1 >= 0:
            out.append(f"two lamps in a row on one side of the avenue at ({x0:.0f}, {z0:.0f}) and ({x1:.0f}, {z1:.0f})"
                       " (each on the other side from the last)")
    return out[:3]


def lamp_density(w, name):
    """([errors], [warnings], {stats}): check median nearby lamp crowd to prevent lamp spam."""
    if name in _PRIMITIVE_GRANDFATHERED:
        return [], [], {}
    pts = []
    for p in w.get("parts") or []:
        if p.get("backdrop") or not isinstance(p.get("pos"), list) or len(p["pos"]) < 3:
            continue
        nm = str(p.get("name") or "").lower()
        mesh = str(p.get("mesh") or "").lower()
        lit = any(isinstance(c, dict) and c.get("kind") == "light" for c in p.get("children") or [])
        if (lit and ("lamp" in nm or "lantern" in nm)) or ("lamp" in mesh or "lantern" in mesh):
            try:
                pts.append((float(p["pos"][0]), float(p["pos"][2])))
            except (TypeError, ValueError):
                continue
    if not pts:
        return [], [], {"lamps": 0}
    from scipy.spatial import cKDTree

    arr = np.array(pts, float)
    tree = cKDTree(arr)
    taken = np.zeros(len(arr), bool)
    lamps = []
    for i in range(len(arr)):
        if taken[i]:
            continue
        for j in tree.query_ball_point(arr[i], LAMP_SAME):
            taken[j] = True
        lamps.append(arr[i])
    stats = {"lamps": len(lamps)}
    if len(lamps) < LAMP_MIN:
        return [], [], stats
    lamps = np.array(lamps)
    near = np.array([len(n) - 1 for n in cKDTree(lamps).query_ball_point(lamps, LAMP_REACH)])
    crowd = float(np.median(near))
    stats["lamp_crowd_median"] = crowd
    if crowd < LAMP_CROWD:
        return [], [], stats
    return [f"design: a lamp everywhere - {len(lamps)} lamps, the median one has {crowd:.0f} others within {LAMP_REACH:.0f} studs "
            "(keep a lamp only where it has a reason: a gate, a stair head, a crossing - a pair across a street counts as one "
            "stop; light comes from the moon, fires and windows)"], [], stats


# ------------------------------------------------------------------ steep_lint

STEEP_SLOPE = 42.0
STEEP_BARE_MAX = 0.01
STEEP_RIM = 48.0
STEEP_REACH = 6.0
STEEP_ROCK_WORDS = ("rock", "cliff", "boulder", "scree", "crag")
_STEEP_GRANDFATHERED = _PRIMITIVE_GRANDFATHERED | frozenset({
    "BigTerrain", "SelftestTerrainForged", "SelftestTerrainRivers", "SelftestTerrainV1", "SelftestValley",
})


def steep_lint(w, name):
    """([errors], [warnings], {stats}): detect play land steeper than STEEP_SLOPE without rock/cliff dressing."""
    grounds = [g for g in (w.get("terrain") or {}).get("ground", []) if not g.get("backdrop")]
    if not grounds:
        return [], [], {}
    rocks = []
    for q in w.get("parts") or []:
        words = (str(q.get("name") or "") + " " + str(q.get("mesh") or "")).lower()
        if any(r in words for r in STEEP_ROCK_WORDS) and isinstance(q.get("size"), list) and isinstance(q.get("pos"), list):
            rocks.append((float(q["pos"][0]), float(q["pos"][2]), max(float(q["size"][0]), float(q["size"][2])) / 2))
    R = np.array(rocks, float) if rocks else np.zeros((0, 3))
    land = steep = bare = 0
    where = None
    for g in grounds:
        nx, nz, st = int(g["nx"]), int(g["nz"]), float(g["step"])
        H = np.array(g["heights"], float).reshape(nx, nz)
        if nx < 3 or nz < 3:
            continue
        gx, gz = np.gradient(H, st)
        slope = np.degrees(np.arctan(np.hypot(gx, gz)))
        xs = float(g["x0"]) + np.arange(nx) * st
        zs = float(g["z0"]) + np.arange(nz) * st
        inner_x = (xs - xs[0] >= STEEP_RIM) & (xs[-1] - xs >= STEEP_RIM)
        inner_z = (zs - zs[0] >= STEEP_RIM) & (zs[-1] - zs >= STEEP_RIM)
        inner = np.outer(inner_x, inner_z)
        land += int(inner.sum())
        idx = np.argwhere(inner & (slope > STEEP_SLOPE))
        steep += len(idx)
        for i, j in idx:
            x, z = xs[i], zs[j]
            if len(R) and np.any((R[:, 0] - x) ** 2 + (R[:, 1] - z) ** 2 <= (R[:, 2] + STEEP_REACH) ** 2):
                continue
            bare += 1
            if where is None:
                where = (x, z, float(slope[i, j]))
    stats = {"steep_samples": steep, "steep_bare": bare, "steep_bare_share": round(bare / land, 4) if land else 0.0}
    if not land or bare / land <= STEEP_BARE_MAX:
        return [], [], stats
    x, z, sl = where
    say = (f"{100 * bare / land:.1f} % of the play land is steeper than {STEEP_SLOPE:.0f} deg with no rock on it (Roblox's "
           f"4-stud voxels draw it as a staircase, never a cliff), e.g. at ({x:.0f}, {z:.0f}), {sl:.0f} deg - give it a "
           "\"cliffs\" step with rock faces, or soften the land")
    if name in _STEEP_GRANDFATHERED:
        return [], [f"improve: {say}"], stats
    return [f"steep: {say}"], [], stats
