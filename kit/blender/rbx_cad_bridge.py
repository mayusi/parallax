"""rbx_cad_bridge.py — build123d CAD, cage, pillow, and cast bridge helpers extracted from rbx.py.

Provides CadBridgeMixin (inherited by rbx.Asset) and module-level helper references.
Safe to import in both Blender 5.2 and standalone Python 3.11.
"""

import json
import math
import os
import re
import sys

_HERE = os.path.dirname(os.path.abspath(__file__))
if _HERE not in sys.path:
    sys.path.insert(0, _HERE)

from rbx_core import (  # noqa: E402, F401
    BL_FROM_RBX,
    BUILD,
    CAST_CAD,
    CAST_HIGH_TRIS,
    CAST_TRIS_MAX,
    CAST_TRIS_MIN,
    CAST_VOXEL_MM,
    HIGH_ANGLE,
    HIGH_TOL_MM,
    LOW_ANGLE,
    LOW_ROUND_MIN_MM,
    LOW_ROUND_SEGMENTS,
    LOW_ROUND_SHARE,
    LOW_ROUND_STEP_DEG,
    LOW_SILHOUETTE_MM,
    REPO,
    SHADE_CAP_MM,
    Vector,
    _EDGE_CODE,
    _chain_widths,
    _close_tears,
    _drop_micro_faces,
    _local,
    _rel,
    bmesh,
    bpy,
)


def _cad_python():
    """the cad environment's python (lune run kit tools setup cad; the CAD variable overrides it, as for Run.tool),
    or None"""
    env = os.environ.get("CAD")
    if env:
        return env
    home = os.path.expanduser("~")
    for c in (os.path.join(home, ".cache", "roblox-kit", "envs", "cad", "Scripts", "python.exe"),
              os.path.join(home, ".cache", "roblox-kit", "envs", "cad", "bin", "python")):
        if os.path.isfile(c):
            return c
    return None


class CadBridgeMixin:
    """Mixin providing CAD (`cad`), `cage`, `pillow`, and `cast` bridge methods for rbx.Asset."""

    @staticmethod
    def _generator_record(path):
        """the run record a kit generator wrote beside a mesh (<stem>.json / .gen.json / <name>.parts.json), or None"""
        base = os.path.splitext(path)[0]
        cands = [base + ".json", base + ".gen.json", re.sub(r"\.gen$", "", base) + ".gen.json"]
        m = re.match(r"^(.*)\.part\d+$", base)
        if m:
            cands.append(m.group(1) + ".parts.json")
        cands.append(base + ".parts.json")
        for c in cands:
            if os.path.isfile(c):
                try:
                    with open(c, encoding="utf-8") as fh:
                        rec = json.load(fh)
                except (OSError, ValueError):
                    continue
                if isinstance(rec, dict):
                    return rec
        return None

    def cad(self, name, code, mat, pos=(0, 0, 0), rot=(0, 0, 0), group="main", params=None, tol=0.05, angle=12.0,
            round_mm=None, edge_roles=None, fillet_mm=None, low=None, clean_topo=None):
        """A HARD-SURFACE PART IN CODE CAD — build123d on OpenCASCADE (lune run kit tools setup cad): an exact solid, so
        fillets, chamfers, holes, shells, sweeps and lofts come out clean (no boolean slivers, no guessed bevels) at
        the size the code says. `code`: a .py file (as given, under the repo, or assets/models/cad/<code>) or the code
        itself (a string with a newline in it). It builds the part with build123d's names already imported and leaves
        it in `part` (or builds it in `with BuildPart() as part:`), in MILLIMETRES, in the kit's axes — x right, y up,
        z back (the front is -Z) — about its own origin; `P` holds `params` (the measured numbers). 1 stud = the
        Asset's real_scale() mm, else Roblox's 280 mm. Placed at `pos` (studs), turned by `rot`, like any part: mirrors,
        groups, cuts and every gate apply. Tessellated to `tol` mm from the true surface and `angle` degrees between
        facets (12: a small fillet gets 8 facets a quarter turn and shades round; a big curve that fills the frame in
        a close-up: 6) — a flat face becomes one polygon, a curved one keeps its facets and shades smooth. Cached in
        build/cad by the code, params and tolerances (an unchanged part is read back, not rebuilt). Gate: cad_solid (a
        valid, closed solid). Facts: its volume (mm3), faces, triangles. round_mm=: every real edge (> 30 deg) rounded
        on the MESH that wide, 5 segments — for a traced / spline-fitted part whose fillets OpenCASCADE refuses (a
        game gun's soft, smoothed-out edges; facts: cad[].round_mm). edge_roles=[{"box": (x0, y0, z0, x1, y1, z1) in
        the part's own mm, "round_mm": r}]: the edges in a box rounded r instead (0 = kept CRISP: a cut face, a sight
        blade, a serration) — each edge by its role, never one size for the whole part (facts: cad[].edge_roles).
        fillet_mm=: every hard edge FILLETED IN CAD (cad_run fillet_auto): the asked radius where it fits, each
        edge's own largest radius where not — real rounds in the solid, silhouette included; a traced part needs
        TANGENT lines + arcs (cad_parts.redraw) for OpenCASCADE to take them (facts: cad[].fillet_auto).
            a.cad("Barrel", '''
            part = Cylinder(14, 600)                   # its axis is z: the barrel runs front to back
            part = fillet(part.edges(), 1.5)
            ''', "gunmetal", pos=(0, 1.2, -1.0))
        low= (only with Asset(low=...), the high-and-low route): None = this part is made twice, its HIGH as written
        (kept out of the game mesh: the bake source) and its LOW from the same code with P["low"] = True (the code can
        leave its own rounds out: `prof = prof if P.get("low") else rounded(prof, 2)`), no fillet_mm / round_mm /
        edge_roles, tessellated to LOW_SILHOUETTE_MM and LOW_ANGLE; a dict {"tol": mm, "angle": deg} overrides the
        low's tessellation; False = a part of the HIGH only (a thread, lettering, casting marks): baked into its
        group's maps (as a floater), never in the game mesh."""
        if not getattr(self, "_in_high", False) and not (params or {}).get("low"):
            self._cad_src[name] = {"code": code, "params": dict(params or {}), "local": self._frames[-1] @ _local(pos, rot),
                                   "tol": float(tol), "angle": float(angle), "group": group}
        chamfer_mm = None
        low_round_mm = 0.0
        if self.low_budget and not getattr(self, "_in_high", False):
            self._in_high = True
            try:   # the part as WRITTEN (its own name when it lives on the high only), meshed as a bake source
                # (P["kit_high"]: rounded() steps this high's profile rounds at 6 degrees - its B-rep normals shade
                # every step flat)
                high = self.cad(name if low is False else f"{name}~high", code, mat, pos, rot, group,
                                {**(params or {}), "kit_high": True},
                                min(float(tol), HIGH_TOL_MM), min(float(angle), HIGH_ANGLE), round_mm, edge_roles,
                                fillet_mm)
            finally:
                self._in_high = False
            if self.design.get("cad") and self.design["cad"][-1].get("part") == high.name:
                self.design["cad"][-1]["role"] = "high only" if low is False else "high"   # (its low is listed next)
            moved = {high, *self._copies.get(high.name, [])}
            self.parts = [(o, g) for o, g in self.parts if o not in moved]
            if low is False:   # the high only: baked into its group like a floater, never exported
                self._floater_parts += [(o, group) for o in moved]
                return high
            for o in moved:   # the bake source: out of every render but the bake's own (_make_high copies it)
                o.hide_render = True
                self._high_parts.append((o, group))
            over = low if isinstance(low, dict) else {}
            params = {**(params or {}), "low": True}
            tol, angle = float(over.get("tol", LOW_SILHOUETTE_MM)), float(over.get("angle", LOW_ANGLE))
            if fillet_mm and "tol" not in over and float(fillet_mm) >= LOW_ROUND_MIN_MM:
                tol = min(tol, float(fillet_mm) / LOW_ROUND_SHARE)   # (its facets inside its rounds: no wobbling band)
            # the high's fillets on the LOW as real rounds (LOW_ROUND_SEGMENTS mesh segments, below: mid-poly) - a
            # normal-mapped round on a sharp low corner was a 2-5 texel band that stair-stepped and wobbled along
            # every facet (the car rim's bore ring, lug-hole seats, lip: rework 6ebz). low={"round": mm} sets its
            # width (0: the low's corners stay sharp); low={"chamfer": mm}: one CAD chamfer instead
            chamfer_mm = float(over.get("chamfer", 0.0) or 0.0)
            low_round_mm = 0.0 if chamfer_mm else float(over.get("round", fillet_mm or 0.0) or 0.0)
            if "round" not in over and low_round_mm < LOW_ROUND_MIN_MM:
                low_round_mm = 0.0   # (a round under LOW_ROUND_MIN_MM stays baked)
            fillet_mm = round_mm = edge_roles = None
        import hashlib  # noqa: PLC0415
        import subprocess  # noqa: PLC0415
        import textwrap  # noqa: PLC0415

        import numpy as np  # noqa: PLC0415

        if not isinstance(code, str) or not code.strip():
            raise ValueError(f"cad {name}: code= is a .py file or the build123d code itself")
        if "\n" in code:
            text, source = textwrap.dedent(code).strip("\n") + "\n", "inline"
        else:
            found = next((p for p in (code, os.path.join(REPO, code),
                                      os.path.join(REPO, "assets", "models", "cad", code)) if os.path.isfile(p)), None)
            if found is None:
                raise FileNotFoundError(f"cad {name}: {code} not found (as given, under the repo, or "
                                        "assets/models/cad/) — or pass the code itself (a string with a newline)")
            with open(found, encoding="utf-8") as fh:
                text, source = fh.read(), _rel(found)
        params = dict(params or {})
        if float(tol) <= 0 or not 0.5 <= float(angle) <= 45:
            raise ValueError(f"cad {name}: tol={tol} mm (> 0) and angle={angle} degrees (0.5 .. 45)")
        mm = float(self.mm_per_stud or 280.0)
        runner = os.path.join(REPO, "kit", "tools", "cad_run.py")
        h = hashlib.sha256()
        with open(runner, "rb") as fh:
            h.update(fh.read())
        for piece in (text, json.dumps(params, sort_keys=True), f"{float(tol)}|{float(angle)}",
                      f"fillet {float(fillet_mm)}" if fillet_mm else "",
                      *([f"chamfer {float(chamfer_mm)}"] if chamfer_mm else [])):
            h.update(piece.encode("utf-8") + b"\0")
        key = h.hexdigest()[:16]
        cache = os.path.join(BUILD, "cad")
        os.makedirs(cache, exist_ok=True)
        npz, rec_path = os.path.join(cache, f"{name}-{key}.npz"), os.path.join(cache, f"{name}-{key}.json")
        if not (os.path.isfile(npz) and os.path.isfile(rec_path)):
            py = _cad_python()
            if py is None:
                raise RuntimeError(f"cad {name}: the cad environment is not installed — lune run kit tools setup cad")
            code_path = os.path.join(cache, f"{name}-{key}.py")
            with open(code_path, "w", encoding="utf-8") as fh:
                fh.write(text)
            # (-X faulthandler: when OpenCASCADE itself crashes — no Python error to catch — the stack still names
            # the line of the CAD code it died in)
            r = subprocess.run([py, "-X", "faulthandler", runner, code_path, "--out", npz, "--tol", str(float(tol)),
                                "--angle", str(float(angle)), "--params", json.dumps(params)]
                               + (["--fillet", str(float(fillet_mm))] if fillet_mm else [])
                               + (["--chamfer", str(float(chamfer_mm))] if chamfer_mm else []),
                               capture_output=True, text=True, cwd=REPO, timeout=3600 if fillet_mm else 900)
            said = None
            for line in reversed((r.stdout or "").splitlines()):
                if line.startswith("{"):
                    try:
                        said = json.loads(line)
                        break
                    except ValueError:
                        pass
            if r.returncode != 0 or not said or said.get("status") != "pass" or not os.path.isfile(npz):
                tail = (said or {}).get("summary") or ((r.stderr or r.stdout or "?").strip().splitlines() or ["?"])[-1]
                if not said:  # the process died (a segfault in OpenCASCADE): say where, and the usual cause
                    import re  # noqa: PLC0415
                    at_line = re.findall(r'File "[^"]*' + re.escape(os.path.basename(code_path)) + r'", line (\d+)',
                                         r.stderr or "")
                    tail = (f"the CAD process CRASHED (exit {r.returncode}: OpenCASCADE died inside an operation"
                            + (f", at line {at_line[0]} of the CAD code" if at_line else "")
                            + ") — most often a fillet bigger than a small feature of a traced outline: lower that "
                            "radius, or clean_profile() the outline first")
                raise RuntimeError(f"cad {name} ({source}): {tail}")
            with open(rec_path, "w", encoding="utf-8") as fh:
                json.dump(said, fh, indent=1)
        with open(rec_path, encoding="utf-8") as fh:
            said = json.load(fh)
        data = np.load(npz)
        verts, tris = data["verts"] / mm, data["tris"]
        # the high-and-low route's HIGH shades with the solid's OWN surface normals (cad_run: each vertex's B-rep
        # normal), never with normals guessed from its triangles: face-area weighting swung them on a fillet's or a
        # cone's long thin triangles and the bake copied it - the car rim's bore ring and lug-hole seats baked wavy
        # (rework 6ebz, seen on the high itself). The low keeps its own shading (the normal map is made against it)
        brep_n = None
        if self.low_budget and getattr(self, "_in_high", False) and "normals" in getattr(data, "files", ()):
            brep_n = data["normals"]
            if brep_n.shape != verts.shape or not (np.linalg.norm(brep_n, axis=1) > 0.5).all():
                brep_n = None   # (an older run, or a face OpenCASCADE gave no normals: the mesh's own shading)
        bm = bmesh.new()
        nl_ = bm.loops.layers.float_vector.new("kit_brep_n") if brep_n is not None else None   # (before the faces)
        vs = [bm.verts.new(v) for v in verts.tolist()]
        for a_, b_, c_ in tris.tolist():
            if len({a_, b_, c_}) == 3:
                try:
                    f_ = bm.faces.new((vs[a_], vs[b_], vs[c_]))
                except ValueError:  # (the same triangle twice)
                    continue
                if nl_ is not None:
                    for lp_, i_ in zip(f_.loops, (a_, b_, c_)):
                        lp_[nl_] = brep_n[i_].tolist()
        # each B-rep face came with its own vertices: weld the shared edges (OpenCASCADE gives both sides the same
        # points), then a flat face becomes one polygon — the curved ones keep their facets (skipped on clean_topo LOW
        # pass so cad_retopo.retopo_cad_low_mesh receives raw B-Rep triangles instead of giant multi-hole n-gons)
        use_clean_topo = bool(getattr(self, "clean_cad_topo", False) if clean_topo is None else clean_topo)
        is_low_clean_pass = bool(self.low_budget and not getattr(self, "_in_high", False) and use_clean_topo)
        bmesh.ops.remove_doubles(bm, verts=bm.verts, dist=1e-4 / mm)
        if not is_low_clean_pass:
            bmesh.ops.dissolve_limit(bm, angle_limit=math.radians(0.1), verts=bm.verts[:], edges=bm.edges[:])
        bm = _drop_micro_faces(bm)  # (a tessellated fillet can leave a sliver under the validator's zero-area line)
        # ... and a collapse there can leave a FIN (a sliver face standing on an edge two faces already close): the
        # Glock frame, 4 open edges from a closed CAD mesh — the boolean tear repair takes it off (kept only if better)
        bm = _close_tears(bm, self._scaled(0.05, 0.01, 0.25, 0.2))
        # OpenCASCADE REFUSED a fillet outright (fillet_soft tried r, 0.75r, 0.5r, 0.35r): that edge would stay sharp.
        # Bevel the part's still-sharp edges on the mesh instead — 0.35r, but never more than 12% of the part's
        # thinnest side (a radius OpenCASCADE refused is usually too big for the part: clamped, it turns in sharp
        # steps), 4 segments (each turns under 30 deg) — and say so in the facts (cad[].bevel_fallback_mm): never a
        # sharp edge in silence
        refused = [float(e[0]) for e in (said.get("fillets_reduced") or []) if len(e) == 2 and e[1] == 0.0]
        fallback = None
        if refused:
            hard = [e for e in bm.edges if len(e.link_faces) == 2 and e.calc_face_angle(0.0) > math.radians(30)]
            if hard:
                thin = min(hi_ - lo_ for lo_, hi_ in zip(*(said.get("bbox_mm") or [[0, 0, 0], [1e9, 1e9, 1e9]])))
                fallback = round(min(0.35 * min(refused), 0.12 * thin), 3)
                bmesh.ops.bevel(bm, geom=hard, offset=fallback / mm, segments=4, profile=0.5, affect="EDGES",
                                clamp_overlap=True)
                # a clamped bevel folds its rings flat where two edges meet closer than its width: zero-area faces
                # (the Silverballer's Hammer: 74, the build failed degenerate_faces) — the same clean-up as above
                bm = _close_tears(_drop_micro_faces(bm), self._scaled(0.05, 0.01, 0.25, 0.2))
        rounded = None
        roles_done = []
        round_built = []
        if fillet_mm and not round_mm and not edge_roles:   # (rounded in CAD: the shading still told its round)
            er = bm.faces.layers.float.get("kit_edge_r") or bm.faces.layers.float.new("kit_edge_r")
            for f_ in bm.faces:
                f_[er] = min(float(fillet_mm), SHADE_CAP_MM) / mm
        if round_mm or edge_roles:
            # ROUND EVERY REAL EDGE on the mesh, round_mm wide, 5 segments: OpenCASCADE refused every fillet and solid
            # offset on traced, spline-fitted outlines (Scarborough Fair's frame, hammer, spur, trigger: no radius took,
            # every edge stayed knife-sharp — the owner: "guns ... are all smoothen out ... work on that"). Edges sharper
            # than 30 deg only (a fitted curve's own facets stay smooth); narrowed only where the part is too narrow
            # there (below); cleaned.
            # EDGE ROLES: a box of the part (its own mm) gives its edges their own radius — 0 keeps a cut edge crisp
            # ("only some places are maybe straightened out edges", the owner) — the last box naming an edge wins
            roles = [(tuple(float(v) for v in r["box"]), float(r.get("round_mm", 0.0))) for r in (edge_roles or [])]

            def radius_of(e):
                mid = (e.verts[0].co + e.verts[1].co) * (0.5 * mm)
                r_ = float(round_mm or 0.0)
                for (x0, y0, z0, x1, y1, z1), rr in roles:
                    if x0 <= mid.x <= x1 and y0 <= mid.y <= y1 and z0 <= mid.z <= z1:
                        r_ = rr
                return r_
            import rbx_round  # noqa: PLC0415

            hard_ = lambda e: len(e.link_faces) == 2 and e.calc_face_angle(0.0) > math.radians(30)  # noqa: E731
            groups = {}
            for e in bm.edges:
                if hard_(e):
                    groups[round(radius_of(e), 4)] = groups.get(round(radius_of(e), 4), 0) + 1
            sharp_kept = groups.pop(0.0, 0)
            roles_done = [[r_, n] for r_, n in sorted(groups.items(), reverse=True)]
            # each edge rounded LOCALLY: as wide as its role asks, except where the part is too narrow there (a notch,
            # a thin plate) — Blender's clamp_overlap shrank the WHOLE bevel to its tightest spot (one 1 mm notch:
            # a 2 mm round came out 0.45 mm all round; kit look edges measured every Scarborough Fair part sharper
            # than the art) — kit/blender/rbx_round.py
            want_max = max(groups) / mm if groups else 0.0
            if want_max > 0:
                rbx_round.split_long(bm, want_max)   # (one width per edge: long edges cut, so a corner narrows only near it)
                room_of = rbx_round.room(bm, want_max)
                passes = rbx_round.round_edges(bm, hard_, lambda e: radius_of(e) / mm, room_of)
                round_built = [[round(p_[0] * mm, 3), p_[1], round(p_[2] * mm, 1)] + p_[3:] for p_ in passes]
                bm = _close_tears(_drop_micro_faces(bm), self._scaled(0.05, 0.01, 0.25, 0.2))
                rounded = float(round_mm) if round_mm else max(groups)
            # the round ASKED, on every face (kit_edge_r, studs): the bake's Bevel shader rounds the SHADING by it
            # where the mesh could not take it (a traced part's tessellation folds a mesh bevel past ~0.3 mm: the
            # measured truth on Scarborough Fair's hammer, 2026-10-22) — an edge kept crisp by a role: ~0
            er = bm.faces.layers.float.get("kit_edge_r") or bm.faces.layers.float.new("kit_edge_r")
            for f_ in bm.faces:
                rs = [radius_of(e) for e in f_.edges if hard_(e)] or [float(round_mm or 0.0)]
                f_[er] = max(1e-6, min(rs) / mm) if min(rs) <= 0 else min(max(rs), SHADE_CAP_MM) / mm
            if roles:
                roles_done.append([0.0, sharp_kept])
        if (fallback or round_built) and bm.loops.layers.float_vector.get("kit_brep_n") is not None:
            # (a mesh bevel copies its neighbours' B-rep normals onto its new faces: they shade as the two flat faces
            # meeting in a crease, and nothing smooths a flagged piece - this high shades by its mesh instead, smoothed:
            # the review of rework 6ebz)
            bm.loops.layers.float_vector.remove(bm.loops.layers.float_vector["kit_brep_n"])
        low_rounds = None
        seg_l = LOW_ROUND_SEGMENTS
        if low_round_mm and not (round_mm or edge_roles):
            # the LOW's mid-poly rounds: every edge its high filleted (over 30 degrees) rounded on the mesh, as wide as
            # the fillet, LOW_ROUND_SEGMENTS segments, narrowed only where the part is too narrow there (rbx_round)
            import rbx_round  # noqa: PLC0415

            want_l = low_round_mm / mm
            sharp_l = lambda e: len(e.link_faces) == 2 and e.calc_face_angle(0.0) > math.radians(45)  # noqa: E731
            if any(sharp_l(e) for e in bm.edges):
                room_l = rbx_round.room(bm, want_l)
                # (an edge with room for under 40% of the round stays sharp: its round is baked - squeezed thinner it
                # only made slivers, the rim hub's 277 edges at 0.15 mm)
                hard_l = lambda e: sharp_l(e) and min(room_l(e.verts[0].co), room_l(e.verts[1].co)) >= 0.4 * want_l  # noqa: E731
                # ONE width per chain of these edges (the chain's tightest room) and every step under the smoothing:
                # bevelled in passes of different widths, the rim spoke's arm (3 mm) and flare (2.25, 1.65) edges
                # left a 7-cornered face along the whole arm, cut into slivers and a 43-75 degree crease - the bright
                # slit where the spoke meets the lip (rework 6ebz)
                chain_w = _chain_widths(bm, hard_l, room_l, want_l)
                steepest = max((math.degrees(e.calc_face_angle(0.0)) for e in bm.edges if hard_l(e)), default=90.0)
                seg_l = max(LOW_ROUND_SEGMENTS, int(math.ceil(steepest / LOW_ROUND_STEP_DEG - 1e-9)))
                passes_l = rbx_round.round_edges(bm, hard_l, chain_w, room_l, segments=seg_l)
                bm = _close_tears(_drop_micro_faces(bm), self._scaled(0.05, 0.01, 0.25, 0.2))
                low_rounds = [[round(p_[0] * mm, 3), p_[1]] for p_ in passes_l]
        open_edges = sum(1 for e in bm.edges if e.is_boundary)
        # does the mesh hold the solid's own volume (cad_run.volume_truth)? A record cached before it said so: worked
        # out from its numbers the same way
        vol_err, vol_, area_ = said.get("mesh_volume_error"), said.get("volume_mm3") or 0.0, said.get("area_mm2") or 0.0
        untrue = said.get("volume_untrue") or (   # (cad_run.volume_truth's rule: 3 x what chords lose, 2% at least,
            # a closed mesh only)
            f"its mesh is {vol_err:.1%} off the solid's own volume: the SOLID is wrong (a kinked outline or a "
            "self-intersecting fillet)" if vol_err is not None and vol_ > 0 and not said.get("unmeshed_faces")
            and not said.get("open_edges") and vol_err > max(3.0 * max(0.005, area_ * float(tol) / vol_), 0.02)
            else None)
        self.design.setdefault("cad", []).append({
            "part": name, "code": source, "key": key, "mm_per_stud": mm, "params": params,
            "volume_mm3": said.get("volume_mm3"), "faces": said.get("faces"), "solids": said.get("solids"),
            "valid": said.get("valid"), "triangles": said.get("triangles"), "open_edges": open_edges,
            "bbox_mm": said.get("bbox_mm"), "tol_mm": float(tol), "angle_deg": float(angle),
            "mesh_volume_error": vol_err, **({"volume_untrue": untrue} if untrue else {}),
            **({"bevel_fallback_mm": fallback, "fillets_refused_mm": refused} if fallback else {}),
            **({"round_mm": rounded} if rounded else {}),
            **({"edge_roles": roles_done} if edge_roles else {}),
            **({"round_built": round_built} if round_built else {}),
            **({"low_rounds": low_rounds, "low_round_segments": seg_l} if low_rounds else {}),
            **({"fillet_mm": float(fillet_mm), "fillet_auto": said.get("fillet_auto")} if fillet_mm else {}),   # ([mm, edges, length mm(, "clamped")] per pass: the widths BUILT)
            # how its EDGES were decided (the owner, 2026-10-22: "the edges etc too, everything on anything"):
            # a round on the mesh, roles, a fillet / chamfer / rounded helper in the code, or not at all
            "edges": ("fillet" if fillet_mm else "roles" if edge_roles else "round_mm" if rounded else "low rounds"
                      if low_rounds else "fillet" if _EDGE_CODE.search(text)
                      else "none"),
            **({"low_rounded": said.get("low_rounded")} if said.get("low_rounded") else {})})
        obj_ = self._emit(name, bm, mat, group, pos, rot)
        if is_low_clean_pass:
            import cad_retopo  # noqa: PLC0415

            high_ref = next((o for o, _g in reversed(self._high_parts) if o.name == f"{name}~high"), None)
            if high_ref is None:
                high_ref = next((o for o, _g in reversed(self._high_parts) if o.name.split("~")[0] == name), None)
            clean_stats = cad_retopo.retopo_cad_low_mesh(obj_, high_obj=high_ref, mm_per_unit=mm)
            for twin in self._copies.get(name, []):
                suffix = twin.name.split("~", 1)[1] if "~" in twin.name else ""
                tw_high = next(
                    (o for o, _g in reversed(self._high_parts) if suffix and o.name == f"{name}~high~{suffix}"),
                    high_ref,
                )
                cad_retopo.retopo_cad_low_mesh(twin, high_obj=tw_high, mm_per_unit=mm)
            if self.design.get("cad"):
                self.design["cad"][-1]["clean_topo"] = clean_stats
        if self.low_budget and not getattr(self, "_in_high", False) and (low_rounds or said.get("low_rounded")):
            # a LOW whose rounds are geometry (mesh rounds, or rounded() corners): the only kind a flat normal map may
            # be baked for (_flat_parts) - a faceted or sharp low keeps the high's corrections in its map
            self._midpoly = getattr(self, "_midpoly", None) or set()
            self._midpoly.update(o_.name for o_ in (obj_, *self._copies.get(name, [])))
        return obj_

    def cage(self, name, outline, depth, mat, soft=1.5, levels=2, crisp_corners=False, pos=(0, 0, 0), rot=(0, 0, 0),
             group="main", step=None):
        """A SOFT-HARD PART by SUBDIVISION (kit/blender/rbx_cage.py): a quad cage from a traced outline (mm, the part's
        XY; a list of points, or kit refs redraw's primitives), `depth` mm thick along Z, holding loops `soft` mm in
        from every edge, Catmull-Clark `levels` times — smooth everywhere, crisp only where a loop holds it: the game
        art look of a grip, a hammer, an ornate frame (the owner, 2026-10-22: "most parts of the gun are all smooth
        edges"), where a.cad's fillets refuse a traced outline and round_mm only bevels the edges. crisp_corners: the
        outline's corners keep their point (creased). Facts: cage[] (soft_mm, levels, cage vertices, volume_mm3).
            a.cage("Grip", P["grip_outline"], 28, "black", soft=3.0, pos=(0.2, -0.3, 0))"""
        import rbx_cage  # noqa: PLC0415

        pts = outline
        if pts and isinstance(pts[0], dict):  # (kit refs redraw's primitives: sampled)
            sys.path.insert(0, os.path.join(REPO, "kit", "tools"))
            import primfit  # noqa: PLC0415

            pts = primfit.sample(pts, step=0.25).tolist()
        mm = float(self.mm_per_stud or 280.0)
        bm = rbx_cage.cage_mesh(pts, depth, soft_mm=soft, levels=levels, crisp_corners=crisp_corners, mm=mm,
                                step_mm=step)
        bm.faces.ensure_lookup_table()
        vol = abs(bm.calc_volume(signed=True)) * mm ** 3
        self.design.setdefault("cage", []).append({
            "part": name, "soft_mm": float(soft), "levels": int(levels), "depth_mm": float(depth),
            "crisp_corners": bool(crisp_corners), "faces": len(bm.faces), "volume_mm3": round(vol, 2),
            "open_edges": sum(1 for e in bm.edges if e.is_boundary)})
        return self._emit(name, bm, mat, group, pos, rot)

    def pillow(self, name, outline, mat, core=1.0, h=2.0, edge=2.0, top=0.0, holes=(), side="both", plane="XY",
               base=0.0, redraw=True, pos=(0, 0, 0), rot=(0, 0, 0), group="main", step=None, zones=(), ride=None,
               sink=0.3):
        """A SCULPTED PLATE PART by INFLATION (kit/blender/rbx_pillow.py): a traced outline (mm; `holes` too) made a
        solid with CONVEX faces — each face rises off the outline on a quarter ellipse `edge` mm wide x `h` mm high
        and crowns `top` mm more toward its middle (a part thinner than 2 x edge gets a round top) — no flat slab
        face, no box shoulder, the silhouette exactly the outline. For game-art frames, grips, hammers, triggers,
        housings: the owner, 2026-10-23 ("the straightest edges ON human history ... do not confuse smooth shading
        with smooth geometry") — a fillet on an extruded slab is still a slab. side="both": a core 2 x `core` mm
        thick and a dome on each face; "+" / "-": one dome on that face over a `core` mm wall, the other face flat
        (a grip panel). plane="XY": the outline in the part's XY, thickness along Z (like a.cage); "ZY": the outline's
        x along the part's Z and its y up, thickness along X (a gun's side view). `base`: the flat back's offset along
        the thickness axis (mm). redraw=True: the outline redrawn as lines + arcs first (kit refs redraw — the
        designer's curve, not the trace's wobble), kept only when it holds the trace's area within 3%. zones=[{"outline":
        [...mm], "core": c, "blend": 2.0}]: a region of the outline thicker or thinner (a frame's cradle cheeks, a
        slim handle), blended across its edge. ride="<part>" or a list of parts (side "+" / "-" only; with several the
        outermost surface under each point wins): the part SITS ON that part's real
        surface — every vertex moved along the thickness axis onto it (a ray cast), `sink` mm into it — so a grip
        panel, a rim or a gold trim follows a domed host instead of floating off its rolled edge. Facts:
        pillow[] (the profile, volume_mm3, thickness_mm, faces, open_edges, redrawn, zones, ride).
            a.pillow("GripR", grip_pts, "lacquer", core=0.6, h=2.6, edge=2.4, top=0.8, side="+", plane="ZY",
                     base=11.6, pos=(0, -yc / MM, -xc / MM))"""
        import rbx_pillow  # noqa: PLC0415

        if plane not in ("XY", "ZY"):
            raise ValueError(f'pillow {name}: plane="{plane}" — "XY" or "ZY"')
        sys.path.insert(0, os.path.join(REPO, "kit", "tools"))
        import primfit  # noqa: PLC0415

        def area(p):
            return abs(sum(x0 * y1 - x1 * y0 for (x0, y0), (x1, y1) in zip(p, p[1:] + p[:1]))) / 2

        redrawn = []

        def loop(pts):
            if pts and isinstance(pts[0], dict):   # (kit refs redraw's primitives)
                redrawn.append(True)
                return primfit.sample(pts, step=0.25).tolist()
            pts = [(float(x), float(y)) for x, y in pts]
            if redraw and len(pts) >= 8:
                try:
                    got = primfit.sample(primfit.fit(pts, tol=0.15, corner_deg=35.0), step=0.25).tolist()
                    # (kept only when it holds the area AND never crosses itself: a crossing redraw tears the mesh)
                    if abs(area(got) - area(pts)) <= 0.03 * area(pts) and not rbx_pillow.self_crossings(got):
                        redrawn.append(True)
                        return got
                except Exception:  # noqa: BLE001  (a fit that fails keeps the trace)
                    pass
            redrawn.append(False)
            return pts
        out = loop(outline)
        hls = [loop(hp) for hp in holes or ()]
        mm = float(self.mm_per_stud or 280.0)
        zl = [{**z_, "outline": loop(z_["outline"]) if z_.get("redraw") else z_["outline"]} for z_ in zones or ()]
        bm = rbx_pillow.pillow_mesh(out, hls, core=core, h=h, edge=edge, top=top, side=side, mm=mm, step=step,
                                    zones=zl)
        bm.verts.ensure_lookup_table()
        zs = [v.co.z for v in bm.verts]
        for v in bm.verts:
            v.co.z += float(base) / mm
            if plane == "ZY":   # (outline x -> Z, thickness -> X: a swap, so the winding flips)
                v.co.x, v.co.z = v.co.z, v.co.x
        if plane == "ZY":
            bmesh.ops.reverse_faces(bm, faces=bm.faces)
        rode = None
        if ride:
            rode = self._ride(bm, name, ride, side, plane, float(base) / mm, float(sink) / mm, pos, rot)
            ax = [v.co[0 if plane == "ZY" else 2] for v in bm.verts]
            rode["span_mm"] = [round(min(ax) * mm, 2), round(max(ax) * mm, 2)]   # (along the thickness axis, after)
        bm.normal_update()
        vol = abs(bm.calc_volume(signed=True)) * mm ** 3
        self.design.setdefault("pillow", []).append({
            "part": name, "core_mm": float(core), "h_mm": float(h), "edge_mm": float(edge), "top_mm": float(top),
            "side": side, "plane": plane, "base_mm": float(base), "holes": len(hls),
            "thickness_mm": round((max(zs) - min(zs)) * mm, 3), "volume_mm3": round(vol, 2),
            "outline_area_mm2": round(area(out), 2), "redrawn": redrawn, "faces": len(bm.faces),
            "open_edges": sum(1 for e in bm.edges if e.is_boundary),
            **({"zones": [[float(z_["core"]), float(z_.get("blend", 2.0))] for z_ in zl]} if zl else {}),
            **({"ride": rode} if rode else {})})
        return self._emit(name, bm, mat, group, pos, rot)

    def _ride(self, bm, name, host_name, side, plane, base, sink, pos, rot):
        """a.pillow(ride=): every vertex of `bm` (the part's own frame, studs) moved along its thickness axis onto the
        host part's surface on that side (a ray from outside), sunk `sink` in; a vertex whose ray misses the host
        (a trim running past the host's edge) takes the host's height at the NEAREST vertex that hit — never left
        behind at its flat back (Scarborough Fair's frame trim reached the gun's middle). -> {"host", "hit_share",
        "lift_mm": [min, max]}"""
        from mathutils.bvhtree import BVHTree  # noqa: PLC0415
        from mathutils.kdtree import KDTree  # noqa: PLC0415

        if side not in ("+", "-"):
            raise ValueError(f'pillow {name}: ride= needs side="+" or "-" (one face sitting on the host)')
        names = [host_name] if isinstance(host_name, str) else list(host_name)   # (several: the outermost surface wins)
        verts, polys = [], []
        for hn in names:
            host = next((o for o, _g in self.parts if o.name == hn), None)
            if host is None:
                raise ValueError(f'pillow {name}: ride="{hn}" — no part of that name built yet (build the host first)')
            hm, n0 = host.matrix_world, len(verts)
            verts += [hm @ v.co for v in host.data.vertices]
            polys += [[n0 + i for i in p.vertices] for p in host.data.polygons]
        bvh = BVHTree.FromPolygons(verts, polys)
        M = BL_FROM_RBX @ self._frames[-1] @ _local(pos, rot)
        Mi = M.inverted()
        k = 0 if plane == "ZY" else 2
        sg = 1.0 if side == "+" else -1.0
        axis = Vector((1.0, 0.0, 0.0)) if k == 0 else Vector((0.0, 0.0, 1.0))
        d_w = (M.to_3x3() @ (axis * -sg)).normalized()
        far = 4.0   # (studs: from well outside any part)
        uv = [i for i in range(3) if i != k and i != 1][0]   # (the outline plane: its other axis and y)
        got, missed = {}, []
        for v in bm.verts:
            o = v.co.copy()
            o[k] = sg * far
            loc, _n, _i, _d = bvh.ray_cast(M @ o, d_w, 2 * far + 1.0)
            if loc is None:
                missed.append(v)
            else:
                got[v] = (Mi @ loc)[k]
        if not got:
            raise ValueError(f'pillow {name}: ride={host_name!r} — no part of it lies over the host (wrong side / place?)')
        if missed:
            kd = KDTree(len(got))
            hit_vs = list(got)
            for i, v in enumerate(hit_vs):
                kd.insert((v.co[uv], v.co[1], 0.0), i)
            kd.balance()
            for v in missed:
                got[v] = got[hit_vs[kd.find((v.co[uv], v.co[1], 0.0))[1]]]
        lifts = []
        for v, t_host in got.items():
            rel = (v.co[k] - base) * sg   # (the vertex's own height above its flat back)
            new = t_host + sg * (rel - sink)
            lifts.append((new - v.co[k]) * sg)
            v.co[k] = new
        hits = len(bm.verts) - len(missed)
        mm = float(self.mm_per_stud or 280.0)
        return {"host": host_name if isinstance(host_name, str) else list(host_name),
                "hit_share": round(hits / max(1, len(bm.verts)), 3),
                "lift_mm": [round(min(lifts) * mm, 2), round(max(lifts) * mm, 2)] if lifts else None}

    def cast(self, name, parts, mat, fillet_mm=1.5, grain_mm=0.0, grain_amp_mm=None, voxel_mm=None, keep_sharp=None,
             adaptivity=0.25, tris=None, mode="auto"):
        """CAST AS ONE PIECE (S4): parts that a foundry pours as one - spokes into a rim's barrel, a guard into its
        grip, a bracket into its plate - joined with a real FILLET where they meet (a smooth minimum of their signed
        distances, fillet_mm wide: the radius a pattern-maker leaves in every inside corner), their crisp machined
        edges kept crisp (keep_sharp: corners and rims snapped back onto the parts' own planes - on by default, off
        with a grain: a sand-cast skin has no machined edge, and snapping its noise onto planes cracked it), and
        optionally the sand-cast skin (grain_mm: the grain's size, grain_amp_mm its depth - default a tenth of it).
        Without the high-and-low route the cast REPLACES the parts: one part `name`, meshed at voxel_mm (default the
        finer of 0.25 mm and a quarter of the fillet - coarser only where the grid budget forces it, said),
        adaptivity= fewer faces where flat, tris= a face budget (default four times the parts' own, 2,000..15,000).
        With Asset(low=...) the game mesh is the cast REDUCED to that budget (its fillets real rounds: one only baked
        onto a sharp corner wobbles close up) and the full cast - its grain, its finest fillet - is the group's bake
        source (the high); a.cad parts are cast from their own highs; the cast parts must be their group's only parts.
            a.cylinder("Spoke", 0.05, 1.0, (0, 0.5, 0), "alloy"); a.box("Hub", (0.4, 0.2, 0.4), (0, 0, 0), "alloy")
            a.cast("Wheel", ["Hub", "Spoke"], "alloy", fillet_mm=4.0)
        mode: "cad" - every part made by a.cad (one copy each): their own CAD code, each placed where its part
        stands, FUSED in OpenCASCADE and only the edges where they meet filleted (an exact solid: crisp machined
        edges stay exact, the high-and-low route makes its low the kit's own way, the fillet a real round on it);
        "sdf" - the distance-field cast below; "auto" (default) - cad when it can, else sdf (the reason said).
        Said in the facts (design.casts: the fillet asked, the voxel used, how far the fillet stands out from the
        plain union - its bulge - and the route); cast_fillet fails a cast whose fillet never formed (parts that do
        not touch), cast_voxel warns a voxel coarser than a quarter of the fillet."""
        import numpy as np  # noqa: PLC0415
        import rbx_sculpt  # noqa: PLC0415

        if mode not in ("auto", "cad", "sdf"):
            raise ValueError(f'cast: mode="{mode}" - "auto", "cad" or "sdf"')
        parts = [str(p_) for p_ in parts]
        cad_ok = all(p_ in self._cad_src and not self._copies.get(p_) for p_ in parts)
        why_not = None
        if mode == "cad" and not cad_ok:
            raise ValueError("cast mode=\"cad\": every part must be made by a.cad, once (no mirrored or repeated "
                             f"copies): {', '.join(p_ for p_ in parts if p_ not in self._cad_src or self._copies.get(p_))}")
        if mode != "sdf" and cad_ok and len(parts) >= 2 and float(fillet_mm) > 0:
            try:
                return self._cast_cad(name, parts, mat, float(fillet_mm))
            except RuntimeError as e:
                if mode == "cad":
                    raise
                why_not = f"the CAD fillet was refused ({str(e)[:200]})"
        elif mode == "auto":
            why_not = "not every part is a single a.cad part"
        if len(parts) < 2:
            raise ValueError("cast: parts= two or more part names (what is poured as one)")
        if float(fillet_mm) <= 0:
            raise ValueError("cast: fillet_mm= > 0 (the radius left in every inside corner)")
        if self._mirrors or self._repeats or len(self._frames) > 1:
            raise ValueError("cast: not inside a.mirror(...) / a.repeat(...) / a.frame(...) - cast the finished parts")
        found = {p_: [(o, g) for o, g in self.parts if o.name == p_] for p_ in parts}
        missing = [p_ for p_, h in found.items() if not h]
        if missing:
            raise ValueError(f"cast: no part {', '.join(missing)} (make the parts first)")
        groups = {g for h in found.values() for _o, g in h}
        if len(groups) > 1:
            raise ValueError(f"cast: {', '.join(parts)} lie in groups {', '.join(sorted(groups))} - a cast is one piece "
                             "of one group")
        group = groups.pop()
        high_route = bool(self.low_budget)
        highs = {o.name.replace("~high", ""): o for o, g in self._high_parts if g == group}
        if high_route:
            others = sorted({o.name for o, g in self.parts if g == group} - set(parts)
                            - {c.name for p_ in parts for c in self._copies.get(p_, [])})
            if others:
                raise ValueError(f"cast: with Asset(low=...) the cast is its group's bake source - {', '.join(others[:4])} "
                                 f"also lie in group {group}: give the cast parts a group of their own")
        mm = float(self.mm_per_stud or 280.0)
        # the clay: each part's high when it has one (a.cad on the high-and-low route), else the part itself - and
        # its mirrored / repeated copies
        clay = []
        for p_ in parts:
            src = highs.get(p_) if high_route else None
            objs = [src] if src is not None else [found[p_][0][0], *self._copies.get(p_, [])]
            if src is not None:
                objs += [o for o in highs.values() if o.name.startswith(f"{p_}~high~")]
            clay += objs
        meshes = []
        for o in clay:
            back = BL_FROM_RBX.inverted() @ o.matrix_world
            v = np.array([tuple(c * mm for c in (back @ x.co)) for x in o.data.vertices], np.float64)
            fs = [list(p_.vertices) for p_ in o.data.polygons]
            tri = [f for f in fs if len(f) in (3, 4)] + [[f[0], f[i], f[i + 1]] for f in fs if len(f) > 4
                                                        for i in range(1, len(f) - 1)]
            meshes.append((v, tri))
        pts = np.concatenate([v for v, _t in meshes])
        span = pts.max(axis=0) - pts.min(axis=0)
        want = float(voxel_mm) if voxel_mm else min(CAST_VOXEL_MM, float(fillet_mm) / 4.0)
        voxel, raised_from = want, None
        band = max(6.0, 4.0 + 1.5 * float(fillet_mm) / voxel)
        while float(np.prod(span / voxel + 2 * band + 1)) > rbx_sculpt.MAX_GRID_VOXELS * 0.8:
            raised_from = want
            voxel *= 1.25
            band = max(6.0, 4.0 + 1.5 * float(fillet_mm) / voxel)
        # the plain union's distances (no fillet): how far the cast stands out from it is the fillet's bulge
        plain = [rbx_sculpt.from_mesh(v, t, voxel, band=4.0) for v, t in meshes]
        # temporary copies are the clay (add_part removes what it takes): the parts themselves stay on the high route
        temp = []
        for k, o in enumerate(clay):
            c = o.copy()
            c.data = o.data.copy()
            c.name = f"{name}~clay{k}"
            self.collection.objects.link(c)
            self.parts.append((c, group))
            temp.append(c.name)
        for p_ in parts:   # (the cast replaces them: out of the build now - add_part takes only the copies)
            for o in [found[p_][0][0], *self._copies.pop(p_, [])]:
                self.parts = [(o_, g_) for o_, g_ in self.parts if o_ is not o]
                bpy.data.objects.remove(o, do_unlink=True)
        if tris is None:   # (the game part: four times its parts' own triangles, 2,000..15,000)
            own = sum(len(f) - 2 for _v, t_ in meshes for f in t_)
            tris = int(min(CAST_TRIS_MAX, max(CAST_TRIS_MIN, 4 * own)))
        cname = f"{name}~high" if high_route else name
        sc = self.sculpt(cname, mat, voxel_mm=voxel, group=group)
        for k, t_ in enumerate(temp):
            sc.add_part(t_, blend=0.0 if k == 0 else float(fillet_mm), edge="fillet")   # (a true radius: rmin)
        if grain_mm:
            amp = float(grain_amp_mm) if grain_amp_mm is not None else float(grain_mm) * 0.1
            sc.noise(amp, float(grain_mm), kind="fbm", seed=7)
        sharp_ = (not grain_mm) if keep_sharp is None else bool(keep_sharp)
        obj = sc.done(adaptivity=float(adaptivity), tris=CAST_HIGH_TRIS if high_route else tris, sharp=sharp_)
        # the kit's shading rule on the cast (a sculpt shades smooth everywhere): an edge turning more than 35 degrees
        # is hard - its machined rims stay crisp, its fillets round (the reduced game mesh takes them with it)
        bm_ = bmesh.new()
        bm_.from_mesh(obj.data)
        for e in bm_.edges:
            e.smooth = not (len(e.link_faces) == 2 and e.calc_face_angle(0.0) > math.radians(35))
        for f in bm_.faces:
            f.smooth = True
        bm_.to_mesh(obj.data)
        bm_.free()
        if high_route:
            # the bake source: the full cast (its grain, its finest fillet), out of every render but the bake's own;
            # the parts' own highs replaced. The GAME mesh is the same cast reduced to the budget - its fillets real
            # rounds (a fillet only baked onto a sharp low corner wobbled close up: rework 6ebz's lesson)
            self.parts = [(o_, g_) for o_, g_ in self.parts if o_ is not obj]
            obj.hide_render = True
            replaced = [o for o in clay if any(o is h for h in highs.values())]
            self._high_parts = [(o, g) for o, g in self._high_parts if all(o is not r for r in replaced)] + [(obj, group)]
            for o in replaced:
                bpy.data.objects.remove(o, do_unlink=True)
            n_ = sum(len(p_.vertices) - 2 for p_ in obj.data.polygons)
            dec = obj.modifiers.new("CastLow", "DECIMATE")
            dec.decimate_type, dec.ratio = "COLLAPSE", min(1.0, float(tris) / max(n_, 1))
            bm = bmesh.new()
            bm.from_object(obj, bpy.context.evaluated_depsgraph_get())
            obj.modifiers.remove(dec)
            bmesh.ops.triangulate(bm, faces=[f for f in bm.faces if len(f.verts) > 4])
            bmesh.ops.recalc_face_normals(bm, faces=bm.faces)
            # (the kit's hard-surface unwrap, not the sculpt's charts by form: on this route an edge stays hard only
            #  where its UVs split - charts by form ran smooth across the plate's crisp edges, a band in the bake)
            low = self._emit(name, bm, mat, group, (0, 0, 0), (0, 0, 0))
            high_obj, obj = obj, low
        meas = high_obj if high_route else obj
        back = BL_FROM_RBX.inverted() @ meas.matrix_world
        cv = np.array([tuple(c * mm for c in (back @ x.co)) for x in meas.data.vertices], np.float64)
        d = np.min([g_.d(cv) for g_ in plain], axis=0)
        bulge = float(np.percentile(d, 99.9)) if len(d) else 0.0
        self.design.setdefault("casts", []).append({
            "part": name, "from": parts, "fillet_mm": float(fillet_mm), "voxel_mm": round(voxel, 4),
            **({"voxel_raised_from": round(raised_from, 4)} if raised_from else {}),
            "bulge_mm": round(bulge, 3), "grain_mm": float(grain_mm or 0.0),
            "route": ("high and low (the cast reduced to the game budget, the full cast baked into its maps)"
                      if high_route else "geometry (replaces the parts)"),
            "mode": "sdf", **({"not_cad": why_not} if why_not else {}),
            "faces": len(obj.data.polygons), **({"high_faces": len(high_obj.data.polygons)} if high_route else {})})
        return obj

    def _cast_cad(self, name, parts, mat, fillet_mm):
        """a.cast's CAD route: one a.cad part from the parts' own code, fused and filleted where they meet (CAST_CAD)"""
        import numpy as np  # noqa: PLC0415
        import rbx_sculpt  # noqa: PLC0415

        mm = float(self.mm_per_stud or 280.0)
        srcs, params, places, tol, angle = [], [], [], [], []
        group = self._cad_src[parts[0]]["group"]
        if any(self._cad_src[p_]["group"] != group for p_ in parts):
            raise ValueError(f"cast: {', '.join(parts)} lie in different groups - a cast is one piece of one group")
        for p_ in parts:
            src = self._cad_src[p_]
            code = src["code"]
            if "\n" not in code:   # (a file, as a.cad found it)
                found = next((c for c in (code, os.path.join(REPO, code), os.path.join(REPO, "assets", "models", "cad", code))
                              if os.path.isfile(c)), None)
                with open(found, encoding="utf-8") as fh:
                    code = fh.read()
            m = src["local"]
            srcs.append(code)
            params.append(src["params"])
            places.append([float(m[i][j]) * (mm if j == 3 else 1.0) for i in range(3) for j in range(4)])
            tol.append(src["tol"])
            angle.append(src["angle"])
        # the plain union (no fillet) of the parts as they are: what the cast's bulge is measured against
        plain = []
        for p_ in parts:
            o = next(o for o, _g in self.parts if o.name == p_)
            back = BL_FROM_RBX.inverted() @ o.matrix_world
            v = np.array([tuple(c * mm for c in (back @ x.co)) for x in o.data.vertices], np.float64)
            fs = [list(q.vertices) for q in o.data.polygons]
            tri = [f for f in fs if len(f) in (3, 4)] + [[f[0], f[i], f[i + 1]] for f in fs if len(f) > 4
                                                        for i in range(1, len(f) - 1)]
            vox = max(0.25, float(max(v.max(axis=0) - v.min(axis=0))) / 300.0)
            plain.append(rbx_sculpt.from_mesh(v, tri, vox, band=4.0))
        code = CAST_CAD.format(srcs=srcs, params=params, places=places, r=float(fillet_mm))
        obj = self.cad(name, code, mat, group=group, tol=min(tol), angle=min(angle))
        for p_ in parts:   # the parts, their highs and their record: the cast is them now
            for o in [o for o, _g in self.parts if o.name == p_] + self._copies.pop(p_, []):
                self.parts = [(o_, g_) for o_, g_ in self.parts if o_ is not o]
                bpy.data.objects.remove(o, do_unlink=True)
            gone = [o for o, _g in self._high_parts if o.name.replace("~high", "").split("~")[0] == p_]
            self._high_parts = [(o, g) for o, g in self._high_parts if all(o is not x for x in gone)]
            for o in gone:
                bpy.data.objects.remove(o, do_unlink=True)
            self._cad_src.pop(p_, None)
        high_obj = next((o for o, _g in self._high_parts if o.name == f"{name}~high"), None)
        meas = high_obj or obj
        back = BL_FROM_RBX.inverted() @ meas.matrix_world
        cv = np.array([tuple(c * mm for c in (back @ x.co)) for x in meas.data.vertices], np.float64)
        d = np.min([g_.d(cv) for g_ in plain], axis=0)
        self.design.setdefault("casts", []).append({
            "part": name, "from": parts, "fillet_mm": float(fillet_mm), "voxel_mm": 0.0,
            "bulge_mm": round(float(np.percentile(d, 99.9)) if len(d) else 0.0, 3), "grain_mm": 0.0,
            "route": ("high and low (the CAD route: its low the kit's own)" if high_obj is not None
                      else "geometry (an exact CAD solid)"), "mode": "cad", "faces": len(obj.data.polygons)})
        return obj


# Module-level references to extracted methods
_generator_record = CadBridgeMixin._generator_record
cad = CadBridgeMixin.cad
cage = CadBridgeMixin.cage
pillow = CadBridgeMixin.pillow
_ride = CadBridgeMixin._ride
cast = CadBridgeMixin.cast
_cast_cad = CadBridgeMixin._cast_cad

__all__ = [
    "CAST_CAD",
    "CadBridgeMixin",
    "_EDGE_CODE",
    "_cad_python",
    "_cast_cad",
    "_generator_record",
    "_ride",
    "cad",
    "cage",
    "cast",
    "pillow",
]
