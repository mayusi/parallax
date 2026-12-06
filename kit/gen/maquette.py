"""maquette.py — 3D-First Volumetric Maquette Builder & Consistent Ortho Sheet Renderer (Phase 4.1).

Eliminates 2D concept-view contradictions by building a fast, coarse 3D volumetric maquette first
and rendering mathematically consistent orthographic `front`, `side`, `top`, `back`, and `3-4`
beauty + depth + normal + silhouette maps from one shared camera scale and bounding volume.

LOW-TIER PC FIRST-CLASS:
  - `backend="local"` (default) runs 100% locally on any Tier 0–1 CPU PC in seconds with zero GPU
    or cloud account required, using declarative procedural/SubD/loft/lathe part specs.
  - Optional `backend="glb"|"trellis2"|"colab"` hooks accept a pre-generated `.glb` (or emit a
    clean handoff manifest / fallback cleanly to `"local"` when offline or on CPU-only PCs).

Pure-Python spec utilities (`sample_maquette_spec`, `expand_spec_parts`, `validate_spec`,
`resolve_backend`) work without Blender. Blender functions target Blender 5.2+.
"""

import json
import math
import os
import sys

import numpy as np

_HERE = os.path.dirname(os.path.abspath(__file__))
_KIT = os.path.abspath(os.path.join(_HERE, ".."))
_BLENDER_DIR = os.path.join(_KIT, "blender")
if _BLENDER_DIR not in sys.path:
    sys.path.insert(0, _BLENDER_DIR)

MM_PER_STUD = 280.0
_UNIT_TO_MM = {
    "mm": 1.0,
    "cm": 10.0,
    "m": 1000.0,
    "meter": 1000.0,
    "meters": 1000.0,
    "stud": MM_PER_STUD,
    "studs": MM_PER_STUD,
}

# Deterministic studio clay/material palette for readable maquette part separation.
MATERIAL_PALETTE = {
    "matte_polymer": (0.24, 0.27, 0.31, 1.0),
    "anodized_slate": (0.34, 0.39, 0.46, 1.0),
    "ceramic_white": (0.80, 0.82, 0.84, 1.0),
    "titanium": (0.58, 0.62, 0.66, 1.0),
    "signal_amber": (0.86, 0.56, 0.16, 1.0),
    "optic_cyan": (0.18, 0.68, 0.82, 1.0),
    "rubber_grip": (0.16, 0.17, 0.19, 1.0),
    "brass_accent": (0.76, 0.60, 0.28, 1.0),
    "foliage_card": (0.28, 0.56, 0.30, 1.0),
    "default": (0.64, 0.67, 0.71, 1.0),
}

# Compact 5x7 pixel font for crisp pure-numpy sheet annotations (no PIL/TTF dependency required).
_FONT_5X7 = {
    "A": ["01110", "10001", "10001", "11111", "10001", "10001", "10001"],
    "B": ["11110", "10001", "10001", "11110", "10001", "10001", "11110"],
    "C": ["01110", "10001", "10000", "10000", "10000", "10001", "01110"],
    "D": ["11100", "10010", "10001", "10001", "10001", "10010", "11100"],
    "E": ["11111", "10000", "10000", "11110", "10000", "10000", "11111"],
    "F": ["11111", "10000", "10000", "11110", "10000", "10000", "10000"],
    "G": ["01110", "10001", "10000", "10111", "10001", "10001", "01110"],
    "H": ["10001", "10001", "10001", "11111", "10001", "10001", "10001"],
    "I": ["01110", "00100", "00100", "00100", "00100", "00100", "01110"],
    "J": ["00111", "00010", "00010", "00010", "10010", "10010", "01100"],
    "K": ["10001", "10010", "10100", "11000", "10100", "10010", "10001"],
    "L": ["10000", "10000", "10000", "10000", "10000", "10000", "11111"],
    "M": ["10001", "11011", "10101", "10101", "10001", "10001", "10001"],
    "N": ["10001", "11001", "10101", "10011", "10001", "10001", "10001"],
    "O": ["01110", "10001", "10001", "10001", "10001", "10001", "01110"],
    "P": ["11110", "10001", "10001", "11110", "10000", "10000", "10000"],
    "Q": ["01110", "10001", "10001", "10001", "10101", "10010", "01101"],
    "R": ["11110", "10001", "10001", "11110", "10100", "10010", "10001"],
    "S": ["01111", "10000", "10000", "01110", "00001", "00001", "11110"],
    "T": ["11111", "00100", "00100", "00100", "00100", "00100", "00100"],
    "U": ["10001", "10001", "10001", "10001", "10001", "10001", "01110"],
    "V": ["10001", "10001", "10001", "10001", "10001", "01010", "00100"],
    "W": ["10001", "10001", "10001", "10101", "10101", "11011", "10001"],
    "X": ["10001", "10001", "01010", "00100", "01010", "10001", "10001"],
    "Y": ["10001", "10001", "01010", "00100", "00100", "00100", "00100"],
    "Z": ["11111", "00001", "00010", "00100", "01000", "10000", "11111"],
    "0": ["01110", "10011", "10101", "10101", "11001", "10001", "01110"],
    "1": ["00100", "01100", "00100", "00100", "00100", "00100", "01110"],
    "2": ["01110", "10001", "00001", "00110", "01000", "10000", "11111"],
    "3": ["11110", "00001", "00001", "01110", "00001", "00001", "11110"],
    "4": ["00010", "00110", "01010", "10010", "11111", "00010", "00010"],
    "5": ["11111", "10000", "11110", "00001", "00001", "10001", "01110"],
    "6": ["01110", "10000", "11110", "10001", "10001", "10001", "01110"],
    "7": ["11111", "00001", "00010", "00100", "01000", "01000", "01000"],
    "8": ["01110", "10001", "10001", "01110", "10001", "10001", "01110"],
    "9": ["01110", "10001", "10001", "01111", "00001", "00010", "01100"],
    "-": ["00000", "00000", "00000", "11111", "00000", "00000", "00000"],
    "+": ["00000", "00100", "00100", "11111", "00100", "00100", "00000"],
    "/": ["00001", "00010", "00010", "00100", "01000", "01000", "10000"],
    ".": ["00000", "00000", "00000", "00000", "00000", "01100", "01100"],
    ":": ["00000", "01100", "01100", "00000", "01100", "01100", "00000"],
    "(": ["00010", "00100", "01000", "01000", "01000", "00100", "00010"],
    ")": ["01000", "00100", "00010", "00010", "00010", "00100", "01000"],
    "_": ["00000", "00000", "00000", "00000", "00000", "00000", "11111"],
    "|": ["00100", "00100", "00100", "00100", "00100", "00100", "00100"],
    "%": ["11001", "11010", "00010", "00100", "01000", "01011", "10011"],
    " ": ["00000", "00000", "00000", "00000", "00000", "00000", "00000"],
}


def unit_to_mm(unit_scale):
    """Return millimetres per 1 scene unit."""
    if isinstance(unit_scale, (int, float)) and not isinstance(unit_scale, bool):
        val = float(unit_scale)
        if val <= 0.0:
            raise ValueError(f"unit_scale must be > 0, got {unit_scale!r}")
        return val
    key = str(unit_scale).strip().lower()
    if key not in _UNIT_TO_MM:
        raise ValueError(f"Unknown unit_scale={unit_scale!r}; expected one of {sorted(_UNIT_TO_MM)}")
    return _UNIT_TO_MM[key]


def sample_maquette_spec(name="aegis_recon_drone"):
    """Return a clean, original, MIT-safe multi-part 3D maquette spec (in mm).

    Includes compound-curved SubD canopy/fuselage, machined chassis & thruster nacelles,
    symmetric twin arms/skids, hero front optic lens, and thin tail stabilizer fins so every
    modeling route (`cad`, `subd`, `cards`) and symmetry/mating test is richly exercised.
    """
    return {
        "name": name,
        "unit": "mm",
        "symmetry": "X",
        "parts": [
            {
                "name": "fuselage_hull",
                "primitive": "subd_box",
                "size": [150.0, 260.0, 88.0],
                "location": [0.0, 0.0, 120.0],
                "subdiv_levels": 2,
                "material": "ceramic_white",
                "role": "hero",
            },
            {
                "name": "canopy_dome",
                "primitive": "sphere",
                "size": [116.0, 148.0, 62.0],
                "location": [0.0, -32.0, 162.0],
                "material": "anodized_slate",
                "role": "hero",
            },
            {
                "name": "chassis_spine",
                "primitive": "box",
                "size": [112.0, 220.0, 42.0],
                "location": [0.0, 8.0, 68.0],
                "material": "matte_polymer",
                "role": "structural",
            },
            {
                "name": "optic_gimbal_housing",
                "primitive": "cylinder",
                "size": [60.0, 64.0, 60.0],
                "location": [0.0, -138.0, 96.0],
                "rotation_deg": [90.0, 0.0, 0.0],
                "material": "titanium",
                "role": "hero",
            },
            {
                "name": "optic_lens",
                "primitive": "sphere",
                "size": [42.0, 22.0, 42.0],
                "location": [0.0, -168.0, 96.0],
                "material": "optic_cyan",
                "role": "hero",
            },
            {
                "name": "wing_pylon",
                "primitive": "box",
                "size": [92.0, 56.0, 26.0],
                "location": [108.0, 12.0, 118.0],
                "symmetry": "X",
                "material": "titanium",
                "role": "structural",
            },
            {
                "name": "thruster_nacelle",
                "primitive": "capsule",
                "size": [58.0, 58.0, 148.0],
                "location": [174.0, 14.0, 118.0],
                "rotation_deg": [90.0, 0.0, 0.0],
                "symmetry": "X",
                "material": "signal_amber",
                "role": "hero",
            },
            {
                "name": "thruster_nozzle",
                "primitive": "cone",
                "size": [44.0, 44.0, 42.0],
                "location": [174.0, 92.0, 118.0],
                "rotation_deg": [90.0, 0.0, 0.0],
                "symmetry": "X",
                "material": "brass_accent",
                "role": "detail",
            },
            {
                "name": "landing_skid",
                "primitive": "box",
                "size": [18.0, 180.0, 18.0],
                "location": [68.0, 4.0, 9.0],
                "symmetry": "X",
                "material": "rubber_grip",
                "role": "structural",
            },
            {
                "name": "skid_strut",
                "primitive": "box",
                "size": [16.0, 26.0, 48.0],
                "location": [62.0, 4.0, 40.0],
                "symmetry": "X",
                "material": "matte_polymer",
                "role": "structural",
            },
            {
                "name": "tail_fin",
                "primitive": "fin",
                "size": [3.0, 68.0, 74.0],
                "location": [36.0, 122.0, 168.0],
                "symmetry": "X",
                "material": "signal_amber",
                "role": "detail",
            },
        ],
    }


def validate_spec(spec):
    """Validate a declarative 3D maquette spec dict and return a list of error strings."""
    errors = []
    if not isinstance(spec, dict):
        return ["spec must be a dict"]
    if not spec.get("name"):
        errors.append("spec missing 'name'")
    parts = spec.get("parts")
    if not isinstance(parts, list) or not parts:
        errors.append("spec must contain a non-empty 'parts' list")
        return errors

    valid_prims = {"box", "cylinder", "cone", "sphere", "ellipsoid", "capsule", "subd_box", "loft", "lathe", "card", "fin"}
    seen = set()
    for idx, p in enumerate(parts):
        if not isinstance(p, dict):
            errors.append(f"parts[{idx}] must be a dict")
            continue
        pname = p.get("name")
        if not pname:
            errors.append(f"parts[{idx}] missing 'name'")
        elif pname in seen:
            errors.append(f"duplicate part name {pname!r}")
        else:
            seen.add(pname)
        prim = str(p.get("primitive", "box")).lower()
        if prim not in valid_prims:
            errors.append(f"part {pname!r} has unknown primitive {prim!r}")
        if prim not in ("loft", "lathe"):
            sz = p.get("size")
            if not sz or len(sz) != 3 or any(float(v) <= 0.0 for v in sz):
                errors.append(f"part {pname!r} requires positive 3-tuple 'size'")
    return errors


def expand_spec_parts(spec):
    """Expand per-part symmetry rules into concrete part entries in millimetres.

    If a part specifies `symmetry: "X"|"Y"|"Z"` and its center lies off that symmetry plane,
    emits paired `<name>_R` (+axis) and `<name>_L` (-axis) entries automatically.
    """
    scale_to_mm = unit_to_mm(spec.get("unit", "mm"))
    out = []
    axis_idx = {"X": 0, "Y": 1, "Z": 2}

    for raw in spec.get("parts", []):
        base = dict(raw)
        loc = [float(v) * scale_to_mm for v in base.get("location", [0.0, 0.0, 0.0])]
        rot = [float(v) for v in base.get("rotation_deg", [0.0, 0.0, 0.0])]
        size = [float(v) * scale_to_mm for v in base.get("size", [50.0, 50.0, 50.0])]
        base["location_mm"] = loc
        base["rotation_deg"] = rot
        base["size_mm"] = size

        sym = base.get("symmetry")
        if sym and str(sym).upper() in axis_idx:
            ax = axis_idx[str(sym).upper()]
            if abs(loc[ax]) > 1e-3:
                p_pos = dict(base)
                p_pos["name"] = f"{base['name']}_R"
                p_pos["mirrored_from"] = base["name"]
                p_pos["mirror_side"] = "+"
                p_pos["symmetry_axis"] = str(sym).upper()

                p_neg = dict(base)
                p_neg["name"] = f"{base['name']}_L"
                neg_loc = list(loc)
                neg_loc[ax] = -neg_loc[ax]
                neg_rot = list(rot)
                for r_i in range(3):
                    if r_i != ax:
                        neg_rot[r_i] = -neg_rot[r_i]
                p_neg["location_mm"] = neg_loc
                p_neg["rotation_deg"] = neg_rot
                p_neg["mirrored_from"] = base["name"]
                p_neg["mirror_side"] = "-"
                p_neg["symmetry_axis"] = str(sym).upper()
                out.append(p_pos)
                out.append(p_neg)
                continue
        out.append(base)
    return out


def resolve_backend(backend="local", glb_path=None, image_path=None, out_dir=None, fallback_local=True):
    """Resolve the maquette generation backend with low-tier CPU first-class safety.

    Returns a status dict describing which backend will execute (`"local"` or `"glb"`), plus
    any optional Tier-4/Colab handoff metadata. Never crashes on CPU-only PCs without GPU/cloud.
    """
    key = str(backend or "local").strip().lower()
    if key == "local":
        return {"requested": "local", "active": "local", "glb_path": None, "reason": "Local CPU procedural/SubD maquette"}

    if glb_path and os.path.isfile(glb_path):
        return {
            "requested": key,
            "active": "glb",
            "glb_path": os.path.abspath(glb_path),
            "reason": f"Loaded pre-generated GLB from {key} backend",
        }

    if key in ("trellis2", "colab", "glb"):
        handoff_path = None
        if key == "colab" and out_dir:
            os.makedirs(out_dir, exist_ok=True)
            handoff_path = os.path.join(out_dir, "colab_maquette_handoff.json")
            with open(handoff_path, "w", encoding="utf-8") as fh:
                json.dump(
                    {
                        "schema": 1,
                        "backend": "colab",
                        "image_path": image_path,
                        "expected_output_glb": os.path.join(out_dir, "maquette_ai.glb"),
                        "note": "Optional Tier-4 Colab maquette hook; pass --glb <path> once generated.",
                    },
                    fh,
                    indent=2,
                )
        if fallback_local:
            return {
                "requested": key,
                "active": "local",
                "glb_path": None,
                "handoff_manifest": handoff_path,
                "reason": f"{key} GLB not supplied; fell back cleanly to local CPU procedural maquette",
            }
        raise FileNotFoundError(f"Backend {key!r} requested without an existing glb_path and fallback_local=False")

    raise ValueError(f"Unknown backend={backend!r}; expected 'local', 'glb', 'trellis2', or 'colab'")


# ---------------------------------------------------------------------------
# Blender 5.2 Volumetric Maquette Construction
# ---------------------------------------------------------------------------


def _color_for_material(tag, override_rgba=None):
    if override_rgba is not None and len(override_rgba) >= 3:
        r, g, b = float(override_rgba[0]), float(override_rgba[1]), float(override_rgba[2])
        a = float(override_rgba[3]) if len(override_rgba) >= 4 else 1.0
        return (r, g, b, a)
    return MATERIAL_PALETTE.get(str(tag or "default").lower(), MATERIAL_PALETTE["default"])


def _build_part_mesh_blender(part, scale_from_mm, collection):
    """Build one coarse volumetric part mesh in Blender from an expanded part dict."""
    import bmesh  # noqa: PLC0415
    import bpy  # noqa: PLC0415
    from mathutils import Euler  # noqa: PLC0415

    import rbx_subd_kit as SK  # noqa: PLC0415

    name = part["name"]
    prim = str(part.get("primitive", "box")).lower()
    sx, sy, sz = (float(v) * scale_from_mm for v in part["size_mm"])
    lx, ly, lz = (float(v) * scale_from_mm for v in part["location_mm"])
    rx, ry, rz = (math.radians(float(v)) for v in part.get("rotation_deg", [0.0, 0.0, 0.0]))
    max_d_mm = max(part["size_mm"])

    if prim == "loft" and part.get("sections"):
        secs = [
            [(p[0] * scale_from_mm, p[1] * scale_from_mm, p[2] * scale_from_mm) for p in sec]
            for sec in part["sections"]
        ]
        obj = SK.patch_loft(
            name,
            secs,
            closed_u=bool(part.get("closed_u", True)),
            closed_v=bool(part.get("closed_v", False)),
            subdiv_levels=int(part.get("subdiv_levels", 0)),
            collection=collection,
        )
    else:
        bm = bmesh.new()
        if prim in ("box", "subd_box", "card", "fin"):
            ret = bmesh.ops.create_cube(bm, size=1.0)
            bmesh.ops.scale(bm, vec=(sx, sy, sz), verts=ret["verts"])
        elif prim == "cylinder":
            segs = int(part.get("segments") or SK.adaptive_segments(max_d_mm, tier="standard", min_seg=12, max_seg=32))
            ret = bmesh.ops.create_cone(
                bm, cap_ends=True, cap_tris=False, segments=segs, radius1=0.5, radius2=0.5, depth=1.0
            )
            bmesh.ops.scale(bm, vec=(sx, sy, sz), verts=ret["verts"])
        elif prim == "cone":
            segs = int(part.get("segments") or SK.adaptive_segments(max_d_mm, tier="standard", min_seg=12, max_seg=32))
            r1 = float(part.get("radius1_ratio", 0.5))
            r2 = float(part.get("radius2_ratio", 0.30))
            ret = bmesh.ops.create_cone(
                bm, cap_ends=True, cap_tris=False, segments=segs, radius1=r1, radius2=r2, depth=1.0
            )
            bmesh.ops.scale(bm, vec=(sx, sy, sz), verts=ret["verts"])
        elif prim in ("sphere", "ellipsoid"):
            segs = int(part.get("segments") or SK.adaptive_segments(max_d_mm, tier="standard", min_seg=16, max_seg=32))
            rings = max(8, segs // 2)
            ret = bmesh.ops.create_uvsphere(bm, u_segments=segs, v_segments=rings, radius=0.5)
            bmesh.ops.scale(bm, vec=(sx, sy, sz), verts=ret["verts"])
        elif prim == "capsule":
            segs = int(part.get("segments") or SK.adaptive_segments(max_d_mm, tier="standard", min_seg=16, max_seg=32))
            rings = max(8, segs // 2)
            ret = bmesh.ops.create_uvsphere(bm, u_segments=segs, v_segments=rings, radius=0.5)
            # Stretch top/bottom hemispheres apart along Z to form a clean capsule
            body_ratio = max(0.0, (sz - min(sx, sy)) / max(sz, 1e-6))
            half_stretch = 0.5 * body_ratio * sz
            r_xy = 0.5 * min(sx, sy)
            for v in ret["verts"]:
                v.co.x *= sx
                v.co.y *= sy
                v.co.z = v.co.z * (2.0 * r_xy) + (half_stretch if v.co.z > 0.0 else (-half_stretch if v.co.z < 0.0 else 0.0))
        elif prim == "lathe" and part.get("profile"):
            segs = int(part.get("segments") or SK.adaptive_segments(max_d_mm, tier="standard", min_seg=16, max_seg=32))
            prof = [(float(r) * scale_from_mm, float(z) * scale_from_mm) for r, z in part["profile"]]
            rings_v = []
            for r_val, z_val in prof:
                ring = [
                    bm.verts.new((r_val * math.cos(2.0 * math.pi * k / segs), r_val * math.sin(2.0 * math.pi * k / segs), z_val))
                    for k in range(segs)
                ]
                rings_v.append(ring)
            for i in range(len(rings_v) - 1):
                for k in range(segs):
                    kn = (k + 1) % segs
                    bm.faces.new((rings_v[i][k], rings_v[i][kn], rings_v[i + 1][kn], rings_v[i + 1][k]))
        else:
            ret = bmesh.ops.create_cube(bm, size=1.0)
            bmesh.ops.scale(bm, vec=(sx, sy, sz), verts=ret["verts"])

        bmesh.ops.recalc_face_normals(bm, faces=bm.faces)
        bm.normal_update()
        smooth_prim = prim in ("sphere", "ellipsoid", "capsule", "subd_box", "cylinder", "cone", "lathe")
        for f in bm.faces:
            f.smooth = smooth_prim

        me = bpy.data.meshes.new(name)
        bm.to_mesh(me)
        bm.free()
        me.update()

        obj = bpy.data.objects.new(name, me)
        collection.objects.link(obj)

        if prim == "subd_box":
            lvl = max(1, min(3, int(part.get("subdiv_levels", 2))))
            mod = obj.modifiers.new("MaquetteSubd", "SUBSURF")
            mod.levels = lvl
            mod.render_levels = lvl
            mod.subdivision_type = "CATMULL_CLARK"
            SK._apply_evaluated_mesh(obj)
            if len(obj.data.polygons):
                obj.data.polygons.foreach_set("use_smooth", [True] * len(obj.data.polygons))
            obj.data.update()
        elif prim in ("box", "cylinder", "cone") and float(part.get("bevel_mm", 2.0)) > 0.0:
            bev_u = min(float(part.get("bevel_mm", 2.0)) * scale_from_mm, min(sx, sy, sz) * 0.15)
            if bev_u > 1e-5:
                bev = obj.modifiers.new("MaquetteBevel", "BEVEL")
                bev.width = bev_u
                bev.segments = 1
                bev.limit_method = "ANGLE"
                bev.angle_limit = math.radians(35.0)
                bev.use_clamp_overlap = True
                SK._apply_evaluated_mesh(obj)

        obj.location = (lx, ly, lz)
        obj.rotation_euler = Euler((rx, ry, rz), "XYZ")

    mat_tag = str(part.get("material", "default"))
    obj.color = _color_for_material(mat_tag, part.get("color"))
    obj["maquette_part"] = True
    obj["maquette_material"] = mat_tag
    obj["maquette_role"] = str(part.get("role", "structural"))
    obj["maquette_primitive"] = prim
    if part.get("route_hint"):
        obj["maquette_route_hint"] = str(part["route_hint"])
    return obj


def _scene_bounds(objects):
    from mathutils import Vector  # noqa: PLC0415

    pts = []
    for o in objects:
        if o.type != "MESH":
            continue
        mw = o.matrix_world
        for c in o.bound_box:
            pts.append(mw @ Vector(c))
    if not pts:
        return Vector((-0.5, -0.5, -0.5)), Vector((0.5, 0.5, 0.5))
    lo = Vector((min(p.x for p in pts), min(p.y for p in pts), min(p.z for p in pts)))
    hi = Vector((max(p.x for p in pts), max(p.y for p in pts), max(p.z for p in pts)))
    return lo, hi


def build_maquette(
    spec,
    unit_scale="mm",
    backend="local",
    glb_path=None,
    image_path=None,
    out_dir=None,
    fallback_local=True,
    collection=None,
):
    """Build a fast coarse 3D volumetric maquette in Blender (100% CPU-ready).

    Supports `backend="local"` (declarative procedural/SubD spec) and optional
    `backend="glb"|"trellis2"|"colab"` GLB import with safe local fallback.
    """
    import bpy  # noqa: PLC0415

    backend_info = resolve_backend(
        backend=backend,
        glb_path=glb_path,
        image_path=image_path,
        out_dir=out_dir,
        fallback_local=fallback_local,
    )

    name = spec.get("name", "maquette") if isinstance(spec, dict) else "maquette"
    if collection is None:
        col = bpy.data.collections.new(f"Maquette_{name}")
        bpy.context.scene.collection.children.link(col)
    else:
        col = collection

    mm_per_unit = unit_to_mm(unit_scale)
    scale_from_mm = 1.0 / mm_per_unit
    objects = []

    if backend_info["active"] == "glb":
        before = set(bpy.data.objects)
        bpy.ops.import_scene.gltf(filepath=backend_info["glb_path"])
        imported = [o for o in bpy.data.objects if o not in before and o.type == "MESH"]
        for o in imported:
            for c in list(o.users_collection):
                c.objects.unlink(o)
            col.objects.link(o)
            o["maquette_part"] = True
            o["maquette_material"] = "default"
            o["maquette_role"] = "hero"
            o["maquette_primitive"] = "glb_import"
            objects.append(o)
    else:
        errs = validate_spec(spec)
        if errs:
            raise ValueError("Invalid maquette spec: " + "; ".join(errs))
        expanded = expand_spec_parts(spec)
        for part in expanded:
            obj = _build_part_mesh_blender(part, scale_from_mm, col)
            objects.append(obj)

    bpy.context.view_layer.update()
    lo, hi = _scene_bounds(objects)
    ext = hi - lo

    return {
        "name": name,
        "collection": col,
        "objects": objects,
        "unit_scale": unit_scale,
        "mm_per_unit": mm_per_unit,
        "bbox_min": [round(float(lo.x), 4), round(float(lo.y), 4), round(float(lo.z), 4)],
        "bbox_max": [round(float(hi.x), 4), round(float(hi.y), 4), round(float(hi.z), 4)],
        "size_mm": [
            round(float(ext.x) * mm_per_unit, 2),
            round(float(ext.y) * mm_per_unit, 2),
            round(float(ext.z) * mm_per_unit, 2),
        ],
        "backend_used": backend_info["active"],
        "backend_info": backend_info,
    }


# ---------------------------------------------------------------------------
# Mathematically Consistent Multi-View Ortho Rendering & Sheet Compositing
# ---------------------------------------------------------------------------


# Camera direction FROM target TO camera, and camera screen-UP vector.
ORTHO_VIEWS = {
    "front": ((0.0, -1.0, 0.0), (0.0, 0.0, 1.0)),
    "side": ((1.0, 0.0, 0.0), (0.0, 0.0, 1.0)),
    "top": ((0.0, 0.0, 1.0), (0.0, 1.0, 0.0)),
    "back": ((0.0, 1.0, 0.0), (0.0, 0.0, 1.0)),
    "three_quarter": ((1.0, -1.15, 0.72), (0.0, 0.0, 1.0)),
    "3-4": ((1.0, -1.15, 0.72), (0.0, 0.0, 1.0)),
}


def _configure_ortho_camera(cam, center, direction, up_vec, ortho_scale, radius, ext=None):
    from mathutils import Matrix, Vector  # noqa: PLC0415

    d = Vector(direction).normalized()
    up = Vector(up_vec).normalized()
    dist = max(radius * 3.5, ortho_scale * 2.0, 1.0)
    cam.data.type = "ORTHO"
    cam.data.ortho_scale = float(ortho_scale)
    cam.location = center + d * dist

    # Aim -Z toward center, then roll so camera +Y aligns strictly with `up`.
    q = (-d).to_track_quat("-Z", "Y")
    rot_m = q.to_matrix().to_4x4()
    cam_up = rot_m.to_3x3() @ Vector((0.0, 1.0, 0.0))
    # Project `up` orthogonal to viewing axis `-d`
    up_proj = up - d * float(up.dot(d))
    if up_proj.length > 1e-6:
        up_proj.normalize()
        ang = math.atan2(cam_up.cross(up_proj).dot(-d), cam_up.dot(up_proj))
        rot_m = Matrix.Rotation(ang, 4, -d) @ rot_m
    cam.rotation_euler = rot_m.to_euler()
    cam.data.clip_start = max(1e-4, dist - radius * 2.0)
    cam.data.clip_end = dist + radius * 3.0
    if ext is not None:
        half_depth = max(0.5 * (abs(ext.x * d.x) + abs(ext.y * d.y) + abs(ext.z * d.z)), 1e-3)
        return dist - half_depth * 1.05, dist + half_depth * 1.05
    return dist - radius * 1.05, dist + radius * 1.05


def _make_depth_material(z_near, z_far):
    import bpy  # noqa: PLC0415

    mat = bpy.data.materials.new("_maq_depth_mat")
    mat.use_nodes = True
    nt = mat.node_tree
    nt.nodes.clear()
    out = nt.nodes.new("ShaderNodeOutputMaterial")
    em = nt.nodes.new("ShaderNodeEmission")
    cam_data = nt.nodes.new("ShaderNodeCameraData")
    map_r = nt.nodes.new("ShaderNodeMapRange")
    map_r.clamp = True
    map_r.inputs["From Min"].default_value = float(z_near)
    map_r.inputs["From Max"].default_value = float(z_far)
    map_r.inputs["To Min"].default_value = 0.96
    map_r.inputs["To Max"].default_value = 0.14
    comb = nt.nodes.new("ShaderNodeCombineColor")
    nt.links.new(cam_data.outputs["View Z Depth"], map_r.inputs["Value"])
    for idx in range(3):
        nt.links.new(map_r.outputs["Result"], comb.inputs[idx])
    nt.links.new(comb.outputs["Color"], em.inputs["Color"])
    em.inputs["Strength"].default_value = 1.0
    nt.links.new(em.outputs["Emission"], out.inputs["Surface"])
    return mat


def _make_normal_material():
    import bpy  # noqa: PLC0415

    mat = bpy.data.materials.new("_maq_normal_mat")
    mat.use_nodes = True
    nt = mat.node_tree
    nt.nodes.clear()
    out = nt.nodes.new("ShaderNodeOutputMaterial")
    em = nt.nodes.new("ShaderNodeEmission")
    geom = nt.nodes.new("ShaderNodeNewGeometry")
    vmath = nt.nodes.new("ShaderNodeVectorMath")
    vmath.operation = "MULTIPLY_ADD"
    vmath.inputs[1].default_value = (0.5, 0.5, 0.5)
    vmath.inputs[2].default_value = (0.5, 0.5, 0.5)
    nt.links.new(geom.outputs["Normal"], vmath.inputs[0])
    nt.links.new(vmath.outputs["Vector"], em.inputs["Color"])
    em.inputs["Strength"].default_value = 1.0
    nt.links.new(em.outputs["Emission"], out.inputs["Surface"])
    return mat


def _load_png_rgba(path):
    """Load an image file into an `(H, W, 4)` float32 array in [0, 1], top row first."""
    try:
        from PIL import Image  # noqa: PLC0415

        img = Image.open(path).convert("RGBA")
        return np.asarray(img, dtype=np.float32) / 255.0
    except ImportError:
        import bpy  # noqa: PLC0415

        bl_img = bpy.data.images.load(path, check_existing=False)
        try:
            w, h = int(bl_img.size[0]), int(bl_img.size[1])
            buf = np.empty(w * h * 4, dtype=np.float32)
            bl_img.pixels.foreach_get(buf)
            arr = buf.reshape((h, w, 4))[::-1].copy()
            return arr
        finally:
            bpy.data.images.remove(bl_img)


def _save_png_rgba(arr_top_first, path):
    """Save an `(H, W, 4)` float32 [0, 1] array (top row first) to PNG without requiring PIL."""
    os.makedirs(os.path.dirname(os.path.abspath(path)), exist_ok=True)
    arr = np.clip(arr_top_first, 0.0, 1.0).astype(np.float32)
    try:
        from PIL import Image  # noqa: PLC0415

        u8 = np.round(arr * 255.0).astype(np.uint8)
        Image.fromarray(u8, mode="RGBA").save(path)
    except ImportError:
        import bpy  # noqa: PLC0415

        h, w, _ = arr.shape
        bl_img = bpy.data.images.new("_maq_sheet_tmp", width=w, height=h, alpha=True)
        try:
            bl_img.pixels.foreach_set(arr[::-1].ravel())
            bl_img.filepath_raw = path
            bl_img.file_format = "PNG"
            bl_img.save()
        finally:
            bpy.data.images.remove(bl_img)


def _draw_text(canvas, text, x0, y0, scale=2, color=(0.92, 0.94, 0.97, 1.0)):
    """Stamp crisp bitmap text onto an `(H, W, 4)` float32 canvas (top row first)."""
    h, w, _ = canvas.shape
    cx = int(x0)
    cy = int(y0)
    col = np.asarray(color, dtype=np.float32)
    for ch in str(text).upper():
        glyph = _FONT_5X7.get(ch, _FONT_5X7[" "])
        for ry, row_str in enumerate(glyph):
            for rx, bit in enumerate(row_str):
                if bit == "1":
                    py0 = cy + ry * scale
                    px0 = cx + rx * scale
                    py1 = min(h, py0 + scale)
                    px1 = min(w, px0 + scale)
                    if 0 <= py0 < h and 0 <= px0 < w:
                        canvas[max(0, py0):py1, max(0, px0):px1] = col
        cx += 6 * scale


def _silhouette_bounds_px(sil_path):
    """Return `(x_min, x_max, y_min, y_max)` pixel extents of foreground in a silhouette PNG."""
    arr = _load_png_rgba(sil_path)
    mask = arr[:, :, 0] > 0.35
    if not np.any(mask):
        return None
    ys, xs = np.nonzero(mask)
    return {
        "x_min": int(xs.min()),
        "x_max": int(xs.max()),
        "y_min": int(ys.min()),
        "y_max": int(ys.max()),
        "width_px": int(xs.max() - xs.min() + 1),
        "height_px": int(ys.max() - ys.min() + 1),
    }


def compose_ortho_sheet(view_paths, out_path, title="3D MAQUETTE ORTHO SHEET", subtitle="", sil_extents=None):
    """Compose a 4x2 labeled orthographic sheet PNG (Row 1: Beauty, Row 2: Depth & 3/4 Normal)."""
    q_key = "three_quarter" if "three_quarter" in view_paths else ("3-4" if "3-4" in view_paths else None)
    top_row = [
        ("FRONT (-Y)", view_paths["front"]["beauty"]),
        ("SIDE (+X)", view_paths["side"]["beauty"]),
        ("TOP (+Z)", view_paths["top"]["beauty"]),
        ("3/4 ORTHO", view_paths[q_key]["beauty"] if q_key else view_paths["back"]["beauty"]),
    ]
    bot_row = [
        ("FRONT DEPTH", view_paths["front"]["depth"]),
        ("SIDE DEPTH", view_paths["side"]["depth"]),
        ("TOP DEPTH", view_paths["top"]["depth"]),
        ("3/4 NORMAL", view_paths[q_key]["normal"] if q_key else view_paths["back"]["normal"]),
    ]

    sample = _load_png_rgba(top_row[0][1])
    tile_h, tile_w, _ = sample.shape
    header_h = 56
    label_h = 26
    pad = 8
    cols = 4
    rows = 2
    total_w = cols * tile_w + (cols + 1) * pad
    total_h = header_h + rows * (tile_h + label_h) + (rows + 1) * pad

    canvas = np.zeros((total_h, total_w, 4), dtype=np.float32)
    canvas[:, :, 0] = 0.08
    canvas[:, :, 1] = 0.09
    canvas[:, :, 2] = 0.11
    canvas[:, :, 3] = 1.0

    # Header bar
    canvas[:header_h, :, :3] = (0.11, 0.13, 0.16)
    _draw_text(canvas, title, 16, 12, scale=2, color=(0.95, 0.97, 1.0, 1.0))
    if subtitle:
        _draw_text(canvas, subtitle, 16, 34, scale=1, color=(0.66, 0.78, 0.88, 1.0))

    grid_rows = [top_row, bot_row]
    for r_idx, row_items in enumerate(grid_rows):
        y_base = header_h + pad + r_idx * (tile_h + label_h + pad)
        for c_idx, (label, img_path) in enumerate(row_items):
            x_base = pad + c_idx * (tile_w + pad)
            tile = _load_png_rgba(img_path)
            # Label strip
            canvas[y_base:y_base + label_h, x_base:x_base + tile_w, :3] = (0.14, 0.16, 0.20)
            _draw_text(canvas, label, x_base + 10, y_base + 7, scale=2, color=(0.86, 0.90, 0.96, 1.0))
            # Image tile
            img_y = y_base + label_h
            canvas[img_y:img_y + tile_h, x_base:x_base + tile_w] = tile
            # Thin border around tile
            border = np.array([0.24, 0.28, 0.34, 1.0], dtype=np.float32)
            canvas[y_base:y_base + 1, x_base:x_base + tile_w] = border
            canvas[img_y + tile_h - 1:img_y + tile_h, x_base:x_base + tile_w] = border
            canvas[y_base:img_y + tile_h, x_base:x_base + 1] = border
            canvas[y_base:img_y + tile_h, x_base + tile_w - 1:x_base + tile_w] = border

    # Draw subtle cyan horizontal alignment guides across FRONT and SIDE beauty tiles proving 1:1 Z match.
    if sil_extents and sil_extents.get("front") and sil_extents.get("side"):
        f_ext = sil_extents["front"]
        img_y = header_h + pad + label_h
        x_start = pad
        x_end = pad + 2 * tile_w + pad
        guide_col = np.array([0.20, 0.82, 0.92, 1.0], dtype=np.float32)
        for py in (f_ext["y_min"], f_ext["y_max"]):
            gy = img_y + int(py)
            if 0 <= gy < total_h:
                for gx in range(x_start, x_end, 10):
                    canvas[gy:gy + 1, gx:min(gx + 5, x_end)] = guide_col

    _save_png_rgba(canvas, out_path)
    return out_path


def render_maquette_views(
    objects,
    out_dir,
    views=("front", "side", "top", "back", "three_quarter"),
    res=512,
    pad=1.18,
    unit_scale="mm",
    title="3D MAQUETTE ORTHO SHEET",
    sheet_path=None,
):
    """Render mathematically consistent orthographic beauty, depth, normal, and silhouette maps.

    All orthographic views share the exact same `center` and `ortho_scale` so pixel-per-mm scale
    is identical across `front`, `side`, `top`, and `back`. Runs 100% on CPU.
    """
    import bpy  # noqa: PLC0415

    os.makedirs(out_dir, exist_ok=True)
    sc = bpy.context.scene
    mesh_objs = [o for o in objects if o.type == "MESH"]
    if not mesh_objs:
        raise ValueError("render_maquette_views requires at least one MESH object")

    lo, hi = _scene_bounds(mesh_objs)
    center = 0.5 * (lo + hi)
    ext = hi - lo
    max_ext = max(float(ext.x), float(ext.y), float(ext.z), 1e-3)
    ortho_scale = max_ext * float(pad)
    radius = max(float(ext.length) * 0.5, 1e-3)
    mm_per_u = unit_to_mm(unit_scale)
    mm_per_px = (ortho_scale * mm_per_u) / float(res)

    # Isolate maquette objects during render.
    target_set = set(mesh_objs)
    hidden = []
    for o in sc.objects:
        if o.type in ("MESH", "CURVE", "FONT") and o not in target_set and not o.hide_render:
            o.hide_render = True
            hidden.append(o)

    cam_data = bpy.data.cameras.new("_maq_ortho_cam")
    cam = bpy.data.objects.new("_maq_ortho_cam", cam_data)
    sc.collection.objects.link(cam)

    # Save previous scene settings
    prev_cam = sc.camera
    prev_engine = sc.render.engine
    prev_rx, prev_ry = sc.render.resolution_x, sc.render.resolution_y
    prev_pct = sc.render.resolution_percentage
    prev_trans = sc.render.film_transparent
    prev_vt = sc.view_settings.view_transform
    prev_look = sc.view_settings.look
    prev_exp = sc.view_settings.exposure
    prev_colors = {o: tuple(o.color) for o in mesh_objs}
    prev_world = sc.world
    prev_override = sc.view_layers[0].material_override

    maq_world = bpy.data.worlds.new("_maq_world")
    if maq_world.node_tree is None:
        maq_world.use_nodes = True
    sc.world = maq_world
    bg = maq_world.node_tree.nodes.get("Background") if maq_world.node_tree else None

    sc.camera = cam
    sc.render.resolution_x = int(res)
    sc.render.resolution_y = int(res)
    sc.render.resolution_percentage = 100
    sc.render.film_transparent = False
    sc.render.image_settings.file_format = "PNG"
    sc.render.image_settings.color_mode = "RGBA"
    sc.view_settings.view_transform = "Standard"
    sc.view_settings.look = "None"
    sc.view_settings.exposure = 0.0

    # Configure fast deterministic 1-sample CPU Cycles for exact depth & normal passes.
    sc.cycles.device = "CPU"
    sc.cycles.samples = 1
    sc.cycles.use_adaptive_sampling = False
    sc.cycles.use_denoising = False
    sc.cycles.max_bounces = 0
    sc.cycles.diffuse_bounces = 0
    sc.cycles.glossy_bounces = 0
    sc.cycles.transmission_bounces = 0
    sc.cycles.transparent_max_bounces = 0

    normal_mat = _make_normal_material()
    view_paths = {}
    sil_extents = {}

    try:
        sh = sc.display.shading
        for vname in views:
            vkey = str(vname).strip().lower()
            if vkey not in ORTHO_VIEWS:
                raise ValueError(f"Unknown view {vname!r}; expected one of {sorted(ORTHO_VIEWS)}")
            direction, up_vec = ORTHO_VIEWS[vkey]
            # Keep exact identical ortho_scale for all canonical ortho views; slight 1.12 breathing room for 3/4.
            v_scale = ortho_scale * 1.12 if vkey in ("three_quarter", "3-4") else ortho_scale
            z_near, z_far = _configure_ortho_camera(cam, center, direction, up_vec, v_scale, radius, ext=ext)

            safe_name = vkey.replace("-", "_")
            paths = {}

            # 1. Beauty shaded (Workbench CPU — ultra-fast studio look)
            sc.render.engine = "BLENDER_WORKBENCH"
            sc.view_layers[0].material_override = None
            for o, col in prev_colors.items():
                o.color = col
            if bg is not None:
                bg.inputs[0].default_value = (0.12, 0.13, 0.16, 1.0)
            maq_world.color = (0.12, 0.13, 0.16)
            sh.light = "STUDIO"
            sh.color_type = "OBJECT"
            sh.show_cavity = True
            sh.cavity_type = "BOTH"
            sh.show_object_outline = True
            paths["beauty"] = os.path.join(out_dir, f"{safe_name}_beauty.png")
            sc.render.filepath = paths["beauty"]
            bpy.ops.render.render(write_still=True)

            # 2. Silhouette mask (Workbench FLAT white on black)
            for o in mesh_objs:
                o.color = (1.0, 1.0, 1.0, 1.0)
            if bg is not None:
                bg.inputs[0].default_value = (0.0, 0.0, 0.0, 1.0)
            maq_world.color = (0.0, 0.0, 0.0)
            sh.light = "FLAT"
            sh.color_type = "OBJECT"
            sh.show_cavity = False
            sh.show_object_outline = False
            paths["silhouette"] = os.path.join(out_dir, f"{safe_name}_silhouette.png")
            sc.render.filepath = paths["silhouette"]
            bpy.ops.render.render(write_still=True)
            sil_extents[vkey] = _silhouette_bounds_px(paths["silhouette"])

            # 3. Exact linear depth map (Cycles CPU 1-sample, 0-bounce Emission)
            depth_mat = _make_depth_material(z_near, z_far)
            try:
                sc.render.engine = "CYCLES"
                if bg is not None:
                    bg.inputs[0].default_value = (0.0, 0.0, 0.0, 1.0)
                    bg.inputs[1].default_value = 1.0
                sc.view_layers[0].material_override = depth_mat
                paths["depth"] = os.path.join(out_dir, f"{safe_name}_depth.png")
                sc.render.filepath = paths["depth"]
                bpy.ops.render.render(write_still=True)
            finally:
                sc.view_layers[0].material_override = None
                bpy.data.materials.remove(depth_mat)

            # 4. Exact surface normal map (Cycles CPU 1-sample, 0-bounce Emission)
            if bg is not None:
                bg.inputs[0].default_value = (0.08, 0.09, 0.12, 1.0)
                bg.inputs[1].default_value = 1.0
            sc.view_layers[0].material_override = normal_mat
            paths["normal"] = os.path.join(out_dir, f"{safe_name}_normal.png")
            sc.render.filepath = paths["normal"]
            bpy.ops.render.render(write_still=True)
            sc.view_layers[0].material_override = None

            view_paths[vkey] = paths

        # Cross-view mathematical pixel consistency report
        consistency = {}
        if sil_extents.get("front") and sil_extents.get("side"):
            f_e, s_e = sil_extents["front"], sil_extents["side"]
            consistency["front_side_z_err_px"] = max(
                abs(f_e["y_min"] - s_e["y_min"]),
                abs(f_e["y_max"] - s_e["y_max"]),
            )
            consistency["front_z_height_px"] = f_e["height_px"]
            consistency["side_z_height_px"] = s_e["height_px"]
        if sil_extents.get("front") and sil_extents.get("top"):
            f_e, t_e = sil_extents["front"], sil_extents["top"]
            consistency["front_top_x_err_px"] = max(
                abs(f_e["x_min"] - t_e["x_min"]),
                abs(f_e["x_max"] - t_e["x_max"]),
            )
            consistency["front_x_width_px"] = f_e["width_px"]
            consistency["top_x_width_px"] = t_e["width_px"]
        if sil_extents.get("side") and sil_extents.get("top"):
            s_e, t_e = sil_extents["side"], sil_extents["top"]
            consistency["side_top_y_span_err_px"] = abs(s_e["width_px"] - t_e["height_px"])

        final_sheet = sheet_path or os.path.join(out_dir, "maquette_ortho_sheet.png")
        if all(k in view_paths for k in ("front", "side", "top")):
            size_mm = (ext.x * mm_per_u, ext.y * mm_per_u, ext.z * mm_per_u)
            subtitle = (
                f"SIZE: {size_mm[0]:.0f}X{size_mm[1]:.0f}X{size_mm[2]:.0f} MM  |  "
                f"SCALE: {mm_per_px:.2f} MM/PX  |  CPU ORTHO CONSISTENT"
            )
            compose_ortho_sheet(
                view_paths,
                final_sheet,
                title=title,
                subtitle=subtitle,
                sil_extents=sil_extents,
            )
        else:
            final_sheet = None

        return {
            "out_dir": os.path.abspath(out_dir),
            "sheet_path": os.path.abspath(final_sheet) if final_sheet else None,
            "res": int(res),
            "ortho_scale": round(float(ortho_scale), 6),
            "mm_per_px": round(float(mm_per_px), 5),
            "bbox_min": [round(float(lo.x), 4), round(float(lo.y), 4), round(float(lo.z), 4)],
            "bbox_max": [round(float(hi.x), 4), round(float(hi.y), 4), round(float(hi.z), 4)],
            "views": view_paths,
            "silhouette_extents_px": sil_extents,
            "consistency": consistency,
        }
    finally:
        sc.view_layers[0].material_override = prev_override
        for o, col in prev_colors.items():
            o.color = col
        for o in hidden:
            o.hide_render = False
        sc.camera = prev_cam
        sc.render.engine = prev_engine
        sc.render.resolution_x, sc.render.resolution_y = prev_rx, prev_ry
        sc.render.resolution_percentage = prev_pct
        sc.render.film_transparent = prev_trans
        sc.view_settings.view_transform = prev_vt
        sc.view_settings.look = prev_look
        sc.view_settings.exposure = prev_exp
        sc.world = prev_world
        bpy.data.materials.remove(normal_mat)
        bpy.data.worlds.remove(maq_world)
        bpy.data.objects.remove(cam, do_unlink=True)
        bpy.data.cameras.remove(cam_data)


def main(argv=None):
    """CLI entry point for building and rendering a local 3D maquette from Blender."""
    args = list(sys.argv[sys.argv.index("--") + 1:] if (argv is None and "--" in sys.argv) else (argv or []))
    spec_path = None
    out_dir = os.path.join(os.getcwd(), "build", "maquette_out")
    res = 512
    backend = "local"
    glb_path = None

    i = 0
    while i < len(args):
        tok = args[i]
        if tok == "--spec" and i + 1 < len(args):
            spec_path = args[i + 1]
            i += 2
        elif tok == "--out" and i + 1 < len(args):
            out_dir = args[i + 1]
            i += 2
        elif tok == "--res" and i + 1 < len(args):
            res = int(args[i + 1])
            i += 2
        elif tok == "--backend" and i + 1 < len(args):
            backend = args[i + 1]
            i += 2
        elif tok == "--glb" and i + 1 < len(args):
            glb_path = args[i + 1]
            i += 2
        else:
            i += 1

    if spec_path and os.path.isfile(spec_path):
        with open(spec_path, encoding="utf-8") as fh:
            spec = json.load(fh)
    else:
        spec = sample_maquette_spec()

    import bpy  # noqa: PLC0415

    bpy.ops.wm.read_factory_settings(use_empty=True)
    built = build_maquette(spec, unit_scale="mm", backend=backend, glb_path=glb_path, out_dir=out_dir)
    rendered = render_maquette_views(
        built["objects"],
        out_dir=out_dir,
        res=res,
        unit_scale="mm",
        title=f"MAQUETTE: {built['name']}",
    )
    manifest_path = os.path.join(out_dir, "maquette_render_manifest.json")
    summary = {
        "schema": 1,
        "name": built["name"],
        "size_mm": built["size_mm"],
        "backend_used": built["backend_used"],
        "part_count": len(built["objects"]),
        "render": rendered,
    }
    with open(manifest_path, "w", encoding="utf-8") as fh:
        json.dump(summary, fh, indent=2)
    print(json.dumps({"schema": 1, "status": "pass", "manifest": manifest_path, "sheet": rendered["sheet_path"]}))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
