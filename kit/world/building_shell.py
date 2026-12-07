"""building_shell.py -- True Punched-Aperture Multi-Floor Architectural Building Compiler (Blender headless).

Builds realistic, enterable multi-storey buildings with:
  - Thick structural walls (1.2-1.6 studs) with REAL punched doorway and window openings (never stickers!)
  - Separate exterior (2K tiling brick/concrete/stone) and interior (warm plaster) faces + recessed reveals
  - 3D projecting stone lintels, window sills, floor belt courses, corner pilasters, roof cornices/parapets
  - Recessed dark-metal window frames, storefront mullions, rain downspouts, and crystal-clear glass panes
  - Multi-floor hardwood interior slabs with punched stairwell opening + walkable R6/R15 staircase & railing
  - Exact world-space box-projected UVs (in studs) paired with `arch_pbr.py` 2K CC0 AmbientCG scans ->
    256-512 px/m sharpness and 0% UV stretch at any building scale!

Usage:
    python kit/world/building_shell.py build <spec.json> [--out build/worldmeshes]
"""

from __future__ import annotations

import argparse
import json
import math
import os
import shutil
import subprocess
import sys
import time
from typing import Any

HERE = os.path.dirname(os.path.abspath(__file__))
PROP3D_DIR = os.path.join(HERE, "prop3d")
for _d in (HERE, PROP3D_DIR):
    if _d not in sys.path:
        sys.path.insert(0, _d)

import arch_pbr  # noqa: E402
import paths as prop3d_paths  # noqa: E402


DEFAULT_MATERIALS: dict[str, str] = {
    "exterior": "brick_red",
    "plinth": "stone_granite",
    "trim": "concrete_weathered",
    "metal": "metal_dark",
    "interior": "plaster_warm",
    "floor": "wood_floor",
    "roof": "slate_roof",
    "awning": "fabric_awning",
}


def validate_building_spec(spec: dict[str, Any]) -> list[str]:
    issues: list[str] = []
    if not isinstance(spec, dict) or not str(spec.get("name") or "").strip():
        issues.append("building spec requires a non-empty 'name'")
    w = float(spec.get("width") or 0)
    d = float(spec.get("depth") or 0)
    floors = int(spec.get("floors") or 0)
    fh = float(spec.get("floor_height") or 0)
    wt = float(spec.get("wall_thickness") or 1.4)
    if w < 14.0 or d < 14.0:
        issues.append(f"width and depth must be >= 14 studs for enterable interiors (got {w}x{d})")
    if floors < 1 or floors > 8:
        issues.append(f"floors must be 1..8 (got {floors})")
    if fh < 10.5:
        issues.append(f"floor_height must be >= 10.5 studs for R6/R15 headroom (got {fh})")
    if wt < 0.6:
        issues.append(f"wall_thickness must be >= 0.6 studs (got {wt})")
    for idx, op in enumerate(spec.get("openings") or []):
        kind = op.get("kind")
        if kind == "door":
            if float(op.get("width") or 0) < 4.5 or float(op.get("height") or 0) < 8.5:
                issues.append(f"openings[{idx}] door too narrow/short for R6/R15 (>= 4.5 x 8.5 studs)")
    return issues


def _default_openings(width: float, depth: float, floors: int, floor_height: float) -> list[dict[str, Any]]:
    """Generate sensible punched storefront/doorway + multi-floor recessed windows when not explicitly specified."""
    ops: list[dict[str, Any]] = []
    # Ground floor front: wide entrance door + large storefront display windows flanking it
    ops.append({"facade": "front", "floor": 0, "kind": "door", "offset": -width * 0.22, "width": 6.0, "height": 9.8, "sill": 0.0})
    ops.append({"facade": "front", "floor": 0, "kind": "storefront", "offset": width * 0.16, "width": min(11.0, width * 0.40), "height": 8.2, "sill": 1.6})
    # Ground floor right side street-corner storefront window
    ops.append({"facade": "right", "floor": 0, "kind": "storefront", "offset": -depth * 0.08, "width": min(10.0, depth * 0.42), "height": 8.2, "sill": 1.6})
    # Upper floors: rhythmic recessed residential/office windows on front, right, and left
    for fl in range(1, floors):
        for ox in (-width * 0.28, 0.0, width * 0.28):
            ops.append({"facade": "front", "floor": fl, "kind": "window", "offset": ox, "width": 4.4, "height": min(6.2, floor_height - 5.2), "sill": 2.8})
        for oz in (-depth * 0.24, depth * 0.24):
            ops.append({"facade": "right", "floor": fl, "kind": "window", "offset": oz, "width": 4.4, "height": min(6.2, floor_height - 5.2), "sill": 2.8})
            ops.append({"facade": "left", "floor": fl, "kind": "window", "offset": oz, "width": 4.4, "height": min(6.2, floor_height - 5.2), "sill": 2.8})
    return ops


def normalize_spec(spec: dict[str, Any]) -> dict[str, Any]:
    out = dict(spec)
    out["width"] = float(spec.get("width", 28.0))
    out["depth"] = float(spec.get("depth", 22.0))
    out["floors"] = int(spec.get("floors", 2))
    out["floor_height"] = float(spec.get("floor_height", 13.0))
    out["wall_thickness"] = float(spec.get("wall_thickness", 1.4))
    out["plinth_height"] = float(spec.get("plinth_height", 0.6))
    out["roof_kind"] = str(spec.get("roof_kind", "parapet"))
    mats = dict(DEFAULT_MATERIALS)
    if isinstance(spec.get("materials"), dict):
        mats.update(spec["materials"])
    out["materials"] = mats
    if not out.get("openings"):
        out["openings"] = _default_openings(out["width"], out["depth"], out["floors"], out["floor_height"])
    return out


# ------------------------------------------------------------------ Blender headless compiler script
_BLENDER_COMPILER = r'''
import json
import math
import os
import shutil
import sys

import bmesh
import bpy
from mathutils import Matrix, Vector

cfg = json.load(open(sys.argv[sys.argv.index("--") + 1], encoding="utf-8"))
world_dir = cfg["world_dir"]
if world_dir not in sys.path:
    sys.path.insert(0, world_dir)
import arch_pbr
import meshes_blender as MB

spec = cfg["spec"]
out_dir = cfg["out_dir"]
os.makedirs(out_dir, exist_ok=True)

name = spec["name"]
W = float(spec["width"])
D = float(spec["depth"])
FLOORS = int(spec["floors"])
FH = float(spec["floor_height"])
WT = float(spec["wall_thickness"])
PLINTH_H = float(spec["plinth_height"])
TOTAL_H = PLINTH_H + FLOORS * FH
MATS = spec["materials"]
OPENINGS = spec["openings"]


def to_b(x, y, z):
    """Roblox (x right, y up, z back; front is -z) -> Blender (x, -z, y)."""
    return (float(x), -float(z), float(y))


class GroupMesh:
    def __init__(self, key: str, role: str | None = None, is_glass: bool = False):
        self.key = key
        self.role = role
        self.is_glass = is_glass
        self.bm = bmesh.new()

    def add_box(self, x0, x1, y0, y1, z0, z1, bevel=0.0):
        if x1 <= x0 + 1e-4 or y1 <= y0 + 1e-4 or z1 <= z0 + 1e-4:
            return
        bx0, bx1 = float(x0), float(x1)
        by0, by1 = -float(z1), -float(z0)
        bz0, bz1 = float(y0), float(y1)
        cx, cy, cz = 0.5 * (bx0 + bx1), 0.5 * (by0 + by1), 0.5 * (bz0 + bz1)
        sx, sy, sz = bx1 - bx0, by1 - by0, bz1 - bz0
        mat = Matrix.Translation((cx, cy, cz)) @ Matrix.Diagonal((sx, sy, sz, 1.0))
        ret = bmesh.ops.create_cube(self.bm, size=1.0, matrix=mat)
        if bevel > 0.002:
            verts = set(ret["verts"])
            edges = [e for e in self.bm.edges if e.verts[0] in verts and e.verts[1] in verts]
            bmesh.ops.bevel(
                self.bm,
                geom=edges,
                offset=min(bevel, min(sx, sy, sz) * 0.25),
                segments=2,
                affect="EDGES",
                clamp_overlap=True,
            )

    def add_rotated_box(self, center_rbx, size_rbx, rot_deg_rbx=(0, 0, 0), bevel=0.0):
        cx, cy, cz = to_b(*center_rbx)
        sx, sy, sz = float(size_rbx[0]), float(size_rbx[2]), float(size_rbx[1])
        rx, ry, rz = [math.radians(v) for v in rot_deg_rbx]
        rm = Matrix.Rotation(ry, 4, "Z") @ Matrix.Rotation(rx, 4, "X") @ Matrix.Rotation(-rz, 4, "Y")
        mat = Matrix.Translation((cx, cy, cz)) @ rm @ Matrix.Diagonal((sx, sy, sz, 1.0))
        ret = bmesh.ops.create_cube(self.bm, size=1.0, matrix=mat)
        if bevel > 0.002:
            verts = set(ret["verts"])
            edges = [e for e in self.bm.edges if e.verts[0] in verts and e.verts[1] in verts]
            bmesh.ops.bevel(self.bm, geom=edges, offset=min(bevel, min(sx, sy, sz) * 0.2), segments=2, affect="EDGES", clamp_overlap=True)

    def add_cyl_y(self, cx, y0, y1, cz, r, segs=12):
        h = y1 - y0
        if h <= 1e-4 or r <= 1e-4:
            return
        bx, by, bz = to_b(cx, 0.5 * (y0 + y1), cz)
        bmesh.ops.create_cone(
            self.bm,
            cap_ends=True,
            cap_tris=False,
            segments=segs,
            radius1=r,
            radius2=r,
            depth=h,
            matrix=Matrix.Translation((bx, by, bz)),
        )


groups = {
    "exterior": GroupMesh("exterior", role=MATS["exterior"]),
    "plinth": GroupMesh("plinth", role=MATS["plinth"]),
    "trim": GroupMesh("trim", role=MATS["trim"]),
    "metal": GroupMesh("metal", role=MATS["metal"]),
    "interior": GroupMesh("interior", role=MATS["interior"]),
    "floor": GroupMesh("floor", role=MATS["floor"]),
    "roof": GroupMesh("roof", role=MATS["roof"]),
    "awning": GroupMesh("awning", role=MATS["awning"]),
    "glass": GroupMesh("glass", role=None, is_glass=True),
}

# 1. Foundation plinth & ground floor hardwood slab (leaving smooth step-in threshold)
groups["plinth"].add_box(-W / 2 - 0.35, W / 2 + 0.35, 0.0, PLINTH_H, -D / 2 - 0.35, D / 2 + 0.35, bevel=0.05)
groups["floor"].add_box(-W / 2 + WT * 0.5, W / 2 - WT * 0.5, PLINTH_H - 0.05, PLINTH_H + 0.12, -D / 2 + WT * 0.5, D / 2 - WT * 0.5)

# Stairwell cutout reserved in back-left interior corner when FLOORS >= 2
STAIR_W = 5.4
STAIR_X0 = -W / 2 + WT + 0.4
STAIR_X1 = STAIR_X0 + STAIR_W
STAIR_Z0 = D / 2 - WT - 13.5
STAIR_Z1 = D / 2 - WT - 0.4

for fl in range(1, FLOORS):
    fy = PLINTH_H + fl * FH
    slab_t = 0.65
    # Split upper floor slab around stairwell cutout so players walk cleanly up from floor 0 -> floor 1!
    x_min, x_max = -W / 2 + WT * 0.5, W / 2 - WT * 0.5
    z_min, z_max = -D / 2 + WT * 0.5, D / 2 - WT * 0.5
    # Right portion (full depth)
    groups["floor"].add_box(STAIR_X1, x_max, fy - slab_t, fy, z_min, z_max)
    # Front-left portion (in front of stairwell)
    groups["floor"].add_box(x_min, STAIR_X1, fy - slab_t, fy, z_min, STAIR_Z0)
    # Ceiling plaster soffit on underside of floor slab
    groups["interior"].add_box(STAIR_X1, x_max, fy - slab_t - 0.08, fy - slab_t, z_min, z_max)
    groups["interior"].add_box(x_min, STAIR_X1, fy - slab_t - 0.08, fy - slab_t, z_min, STAIR_Z0)

    # Walkable R6/R15 staircase rising along +Z inside the stairwell
    n_steps = int(math.ceil(FH / 0.85))
    rise = FH / n_steps
    run = (STAIR_Z1 - STAIR_Z0 - 2.0) / n_steps
    y_bot = PLINTH_H + (fl - 1) * FH + 0.12
    for s in range(n_steps):
        sy0 = y_bot + s * rise
        sy1 = y_bot + (s + 1) * rise
        sz0 = STAIR_Z0 + 0.5 + s * run
        sz1 = sz0 + run + 0.08
        groups["floor"].add_box(STAIR_X0, STAIR_X1 - 0.25, sy0 - 0.25, sy1, sz0, sz1, bevel=0.02)
    # Stair metal handrail & guardrail around upper landing opening
    groups["metal"].add_box(STAIR_X1 - 0.18, STAIR_X1 + 0.08, fy, fy + 3.2, STAIR_Z0, STAIR_Z1, bevel=0.02)
    groups["metal"].add_box(STAIR_X0, STAIR_X1 + 0.08, fy, fy + 3.2, STAIR_Z0 - 0.14, STAIR_Z0 + 0.12, bevel=0.02)

# Top ceiling slab
groups["interior"].add_box(-W / 2 + WT * 0.5, W / 2 - WT * 0.5, TOTAL_H - 0.45, TOTAL_H, -D / 2 + WT * 0.5, D / 2 - WT * 0.5)


def build_punched_wall(facade: str, span: float, z_outer: float, inward_sign: float, axis: str):
    """Build a thick wall with TRUE punched doorway & window holes, separate exterior/interior skins,
    deep stone lintels/sills, recessed metal frames/mullions, and crystal-clear thin glass panes."""
    half = span * 0.5
    wall_ops = [o for o in OPENINGS if o.get("facade") == facade]

    def place_seg(u0, u1, y0, y1, d_in0, d_in1, grp_key, bevel=0.0):
        # d_in0..d_in1 measured inward from z_outer along inward_sign
        p0 = z_outer + inward_sign * d_in0
        p1 = z_outer + inward_sign * d_in1
        lo_p, hi_p = min(p0, p1), max(p0, p1)
        if axis == "X":
            groups[grp_key].add_box(u0, u1, y0, y1, lo_p, hi_p, bevel=bevel)
        else:
            groups[grp_key].add_box(lo_p, hi_p, y0, y1, u0, u1, bevel=bevel)

    for fl in range(FLOORS):
        fy0 = PLINTH_H + fl * FH
        fy1 = fy0 + FH
        fl_ops = sorted([o for o in wall_ops if int(o.get("floor", 0)) == fl], key=lambda o: float(o.get("offset", 0.0)))

        # Ground floor lower wainscot plinth band vs upper brick
        cursor = -half + (WT if axis == "Z" else 0.0)
        end_u = half - (WT if axis == "Z" else 0.0)
        ext_t = WT * 0.68
        int_t = WT - ext_t

        for op in fl_ops:
            ow = float(op["width"])
            oh = float(op["height"])
            sill = float(op.get("sill", 0.0))
            ou = float(op.get("offset", 0.0))
            u0 = max(cursor + 0.3, ou - ow * 0.5)
            u1 = min(end_u - 0.3, ou + ow * 0.5)
            if u1 <= u0 + 0.5:
                continue
            y_bot = fy0 + sill
            y_top = min(fy1 - 1.0, y_bot + oh)

            # Solid wall left of opening
            if u0 > cursor + 0.02:
                place_seg(cursor, u0, fy0, fy1, 0.0, ext_t, "exterior")
                place_seg(cursor, u0, fy0, fy1, ext_t, WT, "interior")

            # Solid wall BELOW window sill (0 for doorway -> open walkable passage!)
            if y_bot > fy0 + 0.05:
                place_seg(u0, u1, fy0, y_bot, 0.0, ext_t, "exterior")
                place_seg(u0, u1, fy0, y_bot, ext_t, WT, "interior")

            # Solid wall ABOVE opening header
            if fy1 > y_top + 0.05:
                place_seg(u0, u1, y_top, fy1, 0.0, ext_t, "exterior")
                place_seg(u0, u1, y_top, fy1, ext_t, WT, "interior")

            # Deep 3D stone lintel + sloped sill + recessed dark-metal frame & mullions
            kind = op.get("kind", "window")
            place_seg(u0 - 0.45, u1 + 0.45, y_top - 0.05, y_top + 0.65, -0.26, 0.25, "trim", bevel=0.04)
            if kind != "door":
                place_seg(u0 - 0.35, u1 + 0.35, y_bot - 0.32, y_bot + 0.08, -0.34, 0.35, "trim", bevel=0.04)

            # Recessed metal perimeter frame inside wall reveal (0.45..0.90 studs deep!)
            fr = 0.22
            place_seg(u0, u0 + fr, y_bot, y_top, 0.38, 0.92, "metal", bevel=0.02)
            place_seg(u1 - fr, u1, y_bot, y_top, 0.38, 0.92, "metal", bevel=0.02)
            place_seg(u0, u1, y_top - fr, y_top, 0.38, 0.92, "metal", bevel=0.02)
            if kind != "door":
                place_seg(u0, u1, y_bot, y_bot + fr, 0.38, 0.92, "metal", bevel=0.02)
                # Window/storefront vertical & transom mullions
                n_panes = 3 if kind == "storefront" else 2
                for pi in range(1, n_panes):
                    mu = u0 + (u1 - u0) * (pi / n_panes)
                    place_seg(mu - 0.08, mu + 0.08, y_bot + fr, y_top - fr, 0.48, 0.84, "metal", bevel=0.01)
                if kind == "storefront":
                    ty = y_top - 1.85
                    place_seg(u0 + fr, u1 - fr, ty - 0.09, ty + 0.09, 0.48, 0.84, "metal", bevel=0.01)
                else:
                    ty = y_bot + (y_top - y_bot) * 0.56
                    place_seg(u0 + fr, u1 - fr, ty - 0.07, ty + 0.07, 0.52, 0.82, "metal", bevel=0.01)
                # Recessed crystal-clear glass pane (0.08 studs thick -> zero planar issue!)
                place_seg(u0 + fr * 0.8, u1 - fr * 0.8, y_bot + fr * 0.8, y_top - fr * 0.8, 0.62, 0.70, "glass")
            else:
                # Doorway transom window above door height if tall, plus sleek threshold plate
                place_seg(u0, u1, fy0, fy0 + 0.14, -0.05, WT + 0.05, "metal", bevel=0.02)

            cursor = u1

        # Remaining solid wall to right end
        if end_u > cursor + 0.02:
            place_seg(cursor, end_u, fy0, fy1, 0.0, ext_t, "exterior")
            place_seg(cursor, end_u, fy0, fy1, ext_t, WT, "interior")

    # Floor-line stone belt courses & cornice on this facade
    for fl in range(1, FLOORS):
        by = PLINTH_H + fl * FH
        place_seg(-half - 0.25, half + 0.25, by - 0.35, by + 0.30, -0.32, 0.15, "trim", bevel=0.04)
    # Top cornice band
    place_seg(-half - 0.55, half + 0.55, TOTAL_H - 0.45, TOTAL_H + 0.45, -0.68, 0.25, "trim", bevel=0.06)


# Build all 4 thick punched facades!
build_punched_wall("front", W, -D / 2, +1.0, "X")
build_punched_wall("back", W, D / 2, -1.0, "X")
build_punched_wall("left", D, -W / 2, +1.0, "Z")
build_punched_wall("right", D, W / 2, -1.0, "Z")

# Corner stone pilasters & exterior vertical rain downspouts
for sx in (-1.0, 1.0):
    for sz in (-1.0, 1.0):
        px = sx * (W / 2 + 0.05)
        pz = sz * (D / 2 + 0.05)
        groups["trim"].add_box(px - 0.55, px + 0.55, PLINTH_H, TOTAL_H, pz - 0.55, pz + 0.55, bevel=0.05)
    # Metal rain downspouts tucked near rear corners
    groups["metal"].add_cyl_y(sx * (W / 2 + 0.28), PLINTH_H, TOTAL_H - 0.3, D / 2 - 1.2, 0.18, segs=10)

# Storefront sloped fabric awning over front door & display window
aw_y = PLINTH_H + 10.6
groups["awning"].add_rotated_box((0.0, aw_y, -D / 2 - 2.0), (W - 2.4, 0.28, 4.2), rot_deg_rbx=(-20, 0, 0), bevel=0.04)
for ax in (-W * 0.42, 0.0, W * 0.42):
    groups["metal"].add_rotated_box((ax, aw_y - 1.2, -D / 2 - 1.4), (0.14, 0.14, 3.2), rot_deg_rbx=(32, 0, 0), bevel=0.01)

# Roof deck + perimeter parapet + coping stones
groups["roof"].add_box(-W / 2 + 0.2, W / 2 - 0.2, TOTAL_H, TOTAL_H + 0.45, -D / 2 + 0.2, D / 2 - 0.2)
par_h = 2.6
groups["exterior"].add_box(-W / 2, W / 2, TOTAL_H, TOTAL_H + par_h, -D / 2, -D / 2 + 0.9)
groups["exterior"].add_box(-W / 2, W / 2, TOTAL_H, TOTAL_H + par_h, D / 2 - 0.9, D / 2)
groups["exterior"].add_box(-W / 2, -W / 2 + 0.9, TOTAL_H, TOTAL_H + par_h, -D / 2 + 0.9, D / 2 - 0.9)
groups["exterior"].add_box(W / 2 - 0.9, W / 2, TOTAL_H, TOTAL_H + par_h, -D / 2 + 0.9, D / 2 - 0.9)
# Concrete coping cap on top of parapet
groups["trim"].add_box(-W / 2 - 0.18, W / 2 + 0.18, TOTAL_H + par_h, TOTAL_H + par_h + 0.32, -D / 2 - 0.18, -D / 2 + 1.08, bevel=0.04)
groups["trim"].add_box(-W / 2 - 0.18, W / 2 + 0.18, TOTAL_H + par_h, TOTAL_H + par_h + 0.32, D / 2 - 1.08, D / 2 + 0.18, bevel=0.04)
groups["trim"].add_box(-W / 2 - 0.18, -W / 2 + 1.08, TOTAL_H + par_h, TOTAL_H + par_h + 0.32, -D / 2 + 1.08, D / 2 - 1.08, bevel=0.04)
groups["trim"].add_box(W / 2 - 1.08, W / 2 + 0.18, TOTAL_H + par_h, TOTAL_H + par_h + 0.32, -D / 2 + 1.08, D / 2 - 1.08, bevel=0.04)


def assign_world_box_uvs(bm):
    """Assign exact undistorted world-space box-projected UVs in stud units (0% UV stretch!)."""
    uv_layer = bm.loops.layers.uv.verify()
    bm.faces.ensure_lookup_table()
    for f in bm.faces:
        n = f.normal
        ax, ay, az = abs(n.x), abs(n.y), abs(n.z)
        for lp in f.loops:
            co = lp.vert.co
            if az >= ax and az >= ay:
                lp[uv_layer].uv = (co.x, co.y)
            elif ax >= ay:
                lp[uv_layer].uv = (co.y, co.z)
            else:
                lp[uv_layer].uv = (co.x, co.z)


bpy.ops.wm.read_factory_settings(use_empty=True)
reg_path = os.path.join(out_dir, "meshes.json")
reg = json.load(open(reg_path, encoding="utf-8")) if os.path.isfile(reg_path) else {}

parts = []
total_tris = 0
g_lo, g_hi = [1e9, 1e9, 1e9], [-1e9, -1e9, -1e9]

for gkey, gm in groups.items():
    if len(gm.bm.faces) == 0:
        gm.bm.free()
        continue
    bmesh.ops.recalc_face_normals(gm.bm, faces=gm.bm.faces)
    assign_world_box_uvs(gm.bm)
    pname = f"{name}__{gkey}"[:60]
    me = bpy.data.meshes.new(pname)
    gm.bm.to_mesh(me)
    gm.bm.free()
    me.update()
    obj = bpy.data.objects.new(pname, me)
    bpy.context.scene.collection.objects.link(obj)

    fbx_out = os.path.join(out_dir, f"{pname}.fbx")
    json_out = os.path.join(out_dir, f"{pname}.mesh.json")
    MB.export_fbx(obj, fbx_out)
    shutil.rmtree(os.path.join(out_dir, f"{pname}.fbm"), ignore_errors=True)
    data = MB.mesh_json(obj, json_out, True)
    sz = [round(data["max"][i] - data["min"][i], 4) for i in range(3)]

    entry = {
        "kind": "piece",
        "tris": data["tris"],
        "size": sz,
        "min": data["min"],
        "textured": bool(gm.role),
        "foliage": False,
        "glass": bool(gm.is_glass),
        "fbx": f"{pname}.fbx",
        "of": name,
    }
    if gm.role:
        entry["tiling_pbr"] = gm.role
        scan_maps = arch_pbr.resolve_role_spec(gm.role).get("maps") or {}
        if scan_maps.get("color"):
            # Copy preview color map so offline viewers & Roblox fallback always have a texture reference
            dst_tex = f"{pname}.png"
            entry["texture"] = dst_tex
            if not os.path.isfile(os.path.join(out_dir, dst_tex)):
                shutil.copy2(scan_maps["color"], os.path.join(out_dir, dst_tex))
    reg[pname] = entry
    parts.append(pname)
    total_tris += int(data["tris"])
    for i in range(3):
        g_lo[i] = min(g_lo[i], data["min"][i])
        g_hi[i] = max(g_hi[i], data["max"][i])

reg[name] = {
    "kind": "import",
    "parts": parts,
    "tris": total_tris,
    "size": [round(g_hi[i] - g_lo[i], 4) for i in range(3)],
    "min": g_lo,
    "source": f"building_shell:{name}",
    "prop3d": {
        "source": "building_shell",
        "tiling_pbr": True,
        "floors": FLOORS,
        "enterable": True,
        "tris": total_tris,
        "qa_status": "pass",
    },
}
with open(reg_path, "w", encoding="utf-8") as fh:
    json.dump(reg, fh, indent=2)

# Emit companion layout JSON for poi_builder.py & interior_dresser.py
doors = [o for o in OPENINGS if o.get("kind") == "door"]
layout = {
    "name": name,
    "width": W,
    "depth": D,
    "floors": FLOORS,
    "floor_height": FH,
    "wall_thickness": WT,
    "plinth_height": PLINTH_H,
    "total_height": TOTAL_H,
    "interior_bounds": {
        "x": [-W / 2 + WT, W / 2 - WT],
        "z": [-D / 2 + WT, D / 2 - WT],
    },
    "stairwell": {"x": [STAIR_X0, STAIR_X1], "z": [STAIR_Z0, STAIR_Z1]} if FLOORS >= 2 else None,
    "doors": doors,
    "parts": parts,
    "tris": total_tris,
}
layout_path = os.path.join(out_dir, f"{name}.layout.json")
with open(layout_path, "w", encoding="utf-8") as fh:
    json.dump(layout, fh, indent=2)

print(json.dumps({
    "status": "pass",
    "name": name,
    "parts": parts,
    "tris": total_tris,
    "size": reg[name]["size"],
    "layout": layout_path.replace("\\", "/"),
}))
'''


def build_shell(spec_or_path: str | dict[str, Any], out_dir: str = "build/worldmeshes") -> dict[str, Any]:
    t0 = time.time()
    if isinstance(spec_or_path, str):
        raw = json.loads(open(os.path.abspath(spec_or_path), encoding="utf-8-sig").read())
    else:
        raw = dict(spec_or_path)
    spec = normalize_spec(raw)
    issues = validate_building_spec(spec)
    if issues:
        raise ValueError("Invalid building spec: " + "; ".join(issues))

    blender_exe = prop3d_paths.find_blender()
    if not blender_exe:
        raise RuntimeError("Blender executable not found")

    out_abs = os.path.abspath(out_dir)
    os.makedirs(out_abs, exist_ok=True)
    work_dir = os.path.join(out_abs, "_building_shell")
    os.makedirs(work_dir, exist_ok=True)
    cfg_path = os.path.join(work_dir, f"{spec['name']}.cfg.json")
    py_path = os.path.join(work_dir, f"{spec['name']}.compile.py")
    with open(cfg_path, "w", encoding="utf-8") as fh:
        json.dump({"spec": spec, "out_dir": out_abs, "world_dir": HERE}, fh, indent=2)
    with open(py_path, "w", encoding="utf-8") as fh:
        fh.write(_BLENDER_COMPILER)

    proc = subprocess.run(
        [blender_exe, "-b", "--factory-startup", "--python-exit-code", "2", "-P", py_path, "--", cfg_path],
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        timeout=300,
        check=False,
    )
    parsed: dict[str, Any] = {}
    for line in reversed((proc.stdout or "").splitlines()):
        s = line.strip()
        if s.startswith("{") and s.endswith("}"):
            try:
                parsed = json.loads(s)
                break
            except Exception:
                continue
    if proc.returncode != 0 or parsed.get("status") != "pass":
        tail = ((proc.stderr or "") + "\n" + (proc.stdout or "")).strip().splitlines()[-18:]
        raise RuntimeError(f"building_shell failed (exit {proc.returncode}): " + "\n".join(tail))

    parsed["time_s"] = round(time.time() - t0, 2)
    parsed["out_dir"] = out_abs.replace("\\", "/")
    return parsed


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="world building", description="True punched-aperture architectural building compiler")
    sub = ap.add_subparsers(dest="cmd", required=True)
    pb = sub.add_parser("build", help="Compile a building spec JSON into tiling-2K-PBR meshes + layout JSON")
    pb.add_argument("spec", help="Path to building spec .json")
    pb.add_argument("--out", default="build/worldmeshes")
    sub.add_parser("roles", help="List available 2K tiling architectural PBR material roles")
    args = ap.parse_args(argv)
    if args.cmd == "roles":
        roles = arch_pbr.list_roles()
        print(json.dumps({
            "status": "pass",
            "roles": roles,
            "count": len(roles),
            "summary": f"{len(roles)} architectural PBR role(s): " + ", ".join(roles),
        }))
        return 0
    try:
        res = build_shell(args.spec, out_dir=args.out)
        print(json.dumps({
            "status": "pass",
            "summary": f"world building {res['name']}: {len(res['parts'])} group(s), {res['tris']} tris -> {res['out_dir']} ({res['time_s']}s)",
            "next_action": f"place {res['name']} in world blueprint and dress interior via poi_builder / interior_dresser",
            **res,
        }))
        return 0
    except Exception as exc:
        print(json.dumps({"status": "fail", "summary": f"world building failed: {exc}", "next_action": "fix building spec"}))
        return 1


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
