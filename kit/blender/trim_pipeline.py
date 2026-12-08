"""trim_pipeline.py — Full PBR trim-sheet, Dual-UV 3D grounding & micro-detail pipeline (v3).

Builds cleanly on top of ``kit/blender/rbx_trim.py`` and ``kit/blender/unit_scale.py``:
  - ``TrimBand`` / ``TrimSheetSpec`` declarative horizontal/vertical trim-sheet band
    definitions with validation, mip-safe gutter checks, JSON serialization,
    ``default_industrial_8band``, and ``rbx_trim.layout`` bridge.
  - Pure-numpy ``rectify_quad_strip_uvs`` + Blender 5.2 ``snap_quad_strip_to_trim``
    for rectifying open or closed quad strips onto exact trim bands with world-scale-
    accurate U tiling and zero V bleeding.
  - v2 Mitered/chamfered quad-corner unwrap & sliver-free frame snapping
    (``rectify_frame_quads_uvs``, ``snap_frame_to_trim_band``, ``build_mitered_trim_frame``)
    eliminating inset corner sliver triangles (0.00% slivers, 100% quads, 0.0 V-bleed).
  - v2 ``auto_assign_trim_bands(obj, trim_spec, unit_scale="meters")`` automatically
    mapping beveled strips, flat armor faces, recessed frames, vent faces, gaskets,
    rails, hazard strips, and treadplate strips of multi-part assets onto matching
    horizontal bands with calibrated world-scale texel density.
  - v3 AAA Dual-UV Trim + 3D Mesh Grounding pipeline (Unreal / Star-Citizen style):
    ``build_uv1_grounding_layout``, ``synthesize_grounding_mask_from_geometry``,
    ``bake_trim_grounding_mask``, and ``setup_dual_uv_trim_material`` combining
    UV0 (2K trim atlas) with unique non-overlapping UV1 3D AO / Edge Curvature /
    World-Z Gravity Grime grounding masks.
  - ``attach_detail_normal_node`` wiring a secondary tileable micro-detail normal &
    roughness mask blend into a Blender Principled BSDF shader graph for 2x-4x
    closer-up surface crispness.
"""

from __future__ import annotations

from dataclasses import dataclass, field
import json
import math
import os
import struct
import sys
import time
import zlib

import numpy as np

_HERE = os.path.dirname(os.path.abspath(__file__))
if _HERE not in sys.path:
    sys.path.insert(0, _HERE)

import rbx_trim  # noqa: E402
import unit_scale as US  # noqa: E402

VALID_ROLES = frozenset(
    {
        "chamfer",
        "panel",
        "armor",
        "rivet_row",
        "vent",
        "treadplate",
        "gasket",
        "weld",
        "rail",
        "hazard",
        "recess",
        "frame",
        "wood_plank",
        "fabric_hem",
        "bevel",
        "groove",
        "bolt_strip",
        "trim_edge",
        "custom",
    }
)


@dataclass
class TrimBand:
    """Declarative specification for one band on a PBR trim sheet."""

    name: str
    v0: float
    v1: float
    tile_u: bool = True
    bevel_width_mm: float = 0.0
    material_role: str = "panel"
    orientation: str = "horizontal"
    gutter_px: int = rbx_trim.GUTTER_PX

    def __post_init__(self) -> None:
        self.v0 = float(self.v0)
        self.v1 = float(self.v1)
        self.bevel_width_mm = float(self.bevel_width_mm)
        self.gutter_px = int(self.gutter_px)
        self.orientation = str(self.orientation).strip().lower()
        if self.orientation not in ("horizontal", "vertical"):
            raise ValueError(f"TrimBand orientation must be 'horizontal' or 'vertical', got {self.orientation!r}")
        if not (0.0 <= self.v0 < self.v1 <= 1.0):
            raise ValueError(f"TrimBand {self.name!r} requires 0 <= v0 < v1 <= 1, got ({self.v0}, {self.v1})")

    @property
    def v_span(self) -> float:
        return self.v1 - self.v0

    def safe_v_bounds(self, tex_res: int = 2048, inset_px: float = 1.0) -> tuple[float, float]:
        """Return (v0_safe, v1_safe) inset inward to prevent bilinear/mip bleeding across bands."""
        tex = max(1, int(tex_res))
        max_inset = 0.20 * self.v_span
        inset = min(max(float(inset_px), 0.0) / float(tex), max_inset)
        return self.v0 + inset, self.v1 - inset

    def to_rbx_band(self, sheet_span_studs: float = 8.0) -> dict:
        """Convert to ``rbx_trim.lay`` compatible band dictionary."""
        return {
            "v0": self.v0,
            "v1": self.v1,
            "height": round(self.v_span * float(sheet_span_studs), 6),
        }

    def to_dict(self) -> dict:
        return {
            "name": self.name,
            "v0": round(self.v0, 6),
            "v1": round(self.v1, 6),
            "tile_u": bool(self.tile_u),
            "bevel_width_mm": self.bevel_width_mm,
            "material_role": self.material_role,
            "orientation": self.orientation,
            "gutter_px": self.gutter_px,
        }


@dataclass
class TrimSheetSpec:
    """Declarative trim-sheet layout specification combining multiple ``TrimBand`` strips."""

    name: str
    bands: list[TrimBand] = field(default_factory=list)
    tex_res: int = 2048
    sheet_width_m: float = 2.0
    orientation: str = "horizontal"
    gutter_px: int = rbx_trim.GUTTER_PX

    def validate(self) -> dict:
        """Validate band bounds, uniqueness, non-overlap, and mip-safe gutter separation."""
        errors: list[str] = []
        warnings: list[str] = []
        if not self.bands:
            errors.append("TrimSheetSpec has no bands")
            return {"ok": False, "errors": errors, "warnings": warnings, "band_count": 0, "coverage": 0.0}

        names = [b.name for b in self.bands]
        if len(set(names)) != len(names):
            errors.append("Duplicate TrimBand names in TrimSheetSpec")

        ordered = sorted(self.bands, key=lambda b: b.v0)
        min_gap = float(self.gutter_px) / float(max(1, int(self.tex_res)))
        for prev, curr in zip(ordered[:-1], ordered[1:]):
            gap = curr.v0 - prev.v1
            if gap < -1e-7:
                errors.append(f"TrimBand overlap between {prev.name!r} and {curr.name!r} (gap={gap:.6f})")
            elif gap < min_gap - 1e-7:
                warnings.append(
                    f"Tight gutter between {prev.name!r} and {curr.name!r} ({gap * self.tex_res:.1f}px < {self.gutter_px}px)"
                )

        coverage = float(sum(b.v_span for b in self.bands))
        return {
            "ok": len(errors) == 0,
            "errors": errors,
            "warnings": warnings,
            "band_count": len(self.bands),
            "coverage": round(coverage, 4),
        }

    def get_band(self, name_or_role: str) -> TrimBand:
        """Lookup a TrimBand by exact name first, then by material_role, then by semantic role alias."""
        key = str(name_or_role).strip()
        for b in self.bands:
            if b.name == key:
                return b
        for b in self.bands:
            if b.material_role == key:
                return b
        low = key.lower()
        alias_map = {
            "armor": ("panel", "armor", "chamfer"),
            "panel": ("panel", "armor"),
            "bevel": ("rail", "chamfer", "bevel", "weld", "panel"),
            "chamfer": ("chamfer", "weld", "rail", "bevel", "panel"),
            "bolt_strip": ("rivet_row", "bolt_strip", "weld"),
            "rivet": ("rivet_row", "bolt_strip"),
            "frame": ("weld", "rivet_row", "chamfer", "panel"),
            "recess": ("gasket", "groove", "rivet_row", "weld"),
            "groove": ("groove", "gasket", "rivet_row"),
            "gasket": ("gasket", "groove", "trim_edge"),
            "tread": ("treadplate", "panel"),
            "treadplate": ("treadplate", "panel"),
            "vent": ("vent", "groove"),
            "rail": ("rail", "trim_edge", "chamfer", "bevel"),
            "weld": ("weld", "rivet_row", "chamfer"),
            "hazard": ("hazard", "trim_edge", "panel"),
            "trim_edge": ("rail", "chamfer", "trim_edge", "weld"),
        }
        for cand in alias_map.get(low, ()):
            for b in self.bands:
                if b.material_role == cand or b.name == cand:
                    return b
        raise KeyError(f"TrimBand {name_or_role!r} not found in sheet {self.name!r}")

    @classmethod
    def default_industrial_8band(cls, tex_res: int = 2048, gutter_px: int = 4) -> "TrimSheetSpec":
        """Canonical 8-band 2K AAA mechanical / industrial PBR trim sheet layout.

        Matches ``trim_atlas_baker.build_industrial_trim_atlas`` band-for-band:
          - Band 0 (0.00-0.16): Beveled heavy steel armor plating
          - Band 1 (0.16-0.28): Counterbored rivet & bolted seam strip
          - Band 2 (0.28-0.42): Angled louver cooling vent band
          - Band 3 (0.42-0.56): Diamond checker treadplate deck strip
          - Band 4 (0.56-0.66): Ribbed dark matte rubber compression gasket / seal
          - Band 5 (0.66-0.76): Welded structural seam & reinforced flange band
          - Band 6 (0.76-0.88): Anisotropic brushed titanium rail / sliding track
          - Band 7 (0.88-1.00): Technical yellow-black hazard chevron & stenciled serial strip
        """
        g = int(gutter_px)
        bands = [
            TrimBand("armor_bevel", 0.00, 0.16, tile_u=True, bevel_width_mm=3.5, material_role="panel", gutter_px=g),
            TrimBand("rivet_bolt_seam", 0.16, 0.28, tile_u=True, bevel_width_mm=1.8, material_role="rivet_row", gutter_px=g),
            TrimBand("louver_vent", 0.28, 0.42, tile_u=True, bevel_width_mm=1.2, material_role="vent", gutter_px=g),
            TrimBand("treadplate_deck", 0.42, 0.56, tile_u=True, bevel_width_mm=1.5, material_role="treadplate", gutter_px=g),
            TrimBand("rubber_gasket", 0.56, 0.66, tile_u=True, bevel_width_mm=1.0, material_role="gasket", gutter_px=g),
            TrimBand("weld_flange", 0.66, 0.76, tile_u=True, bevel_width_mm=2.2, material_role="weld", gutter_px=g),
            TrimBand("brushed_rail", 0.76, 0.88, tile_u=True, bevel_width_mm=1.6, material_role="rail", gutter_px=g),
            TrimBand("hazard_stencil", 0.88, 1.00, tile_u=True, bevel_width_mm=1.0, material_role="hazard", gutter_px=g),
        ]
        return cls(
            name="Industrial8BandTrim",
            bands=bands,
            tex_res=int(tex_res),
            sheet_width_m=2.0,
            orientation="horizontal",
            gutter_px=g,
        )

    @classmethod
    def from_dict(cls, data: dict) -> "TrimSheetSpec":
        """Deserialize a ``TrimSheetSpec`` from a JSON-compatible dictionary."""
        bands = [
            TrimBand(
                name=str(b["name"]),
                v0=float(b["v0"]),
                v1=float(b["v1"]),
                tile_u=bool(b.get("tile_u", True)),
                bevel_width_mm=float(b.get("bevel_width_mm", 0.0)),
                material_role=str(b.get("material_role", "panel")),
                orientation=str(b.get("orientation", data.get("orientation", "horizontal"))),
                gutter_px=int(b.get("gutter_px", data.get("gutter_px", rbx_trim.GUTTER_PX))),
            )
            for b in data.get("bands", [])
        ]
        return cls(
            name=str(data.get("name", "TrimSheet")),
            bands=bands,
            tex_res=int(data.get("tex_res", 2048)),
            sheet_width_m=float(data.get("sheet_width_m", 2.0)),
            orientation=str(data.get("orientation", "horizontal")),
            gutter_px=int(data.get("gutter_px", rbx_trim.GUTTER_PX)),
        )

    def to_json(self, path: str) -> str:
        """Write this ``TrimSheetSpec`` to a JSON file on disk."""
        abs_path = os.path.abspath(path)
        os.makedirs(os.path.dirname(abs_path), exist_ok=True)
        with open(abs_path, "w", encoding="utf-8") as fh:
            json.dump(self.to_dict(), fh, indent=2)
        return abs_path

    @classmethod
    def from_json(cls, path: str) -> "TrimSheetSpec":
        """Load a ``TrimSheetSpec`` from a JSON file on disk."""
        with open(os.path.abspath(path), "r", encoding="utf-8") as fh:
            return cls.from_dict(json.load(fh))

    @classmethod
    def from_rbx_layout(
        cls,
        name: str,
        band_defs: list[dict],
        tex_res: int = 2048,
        studs: float = 8.0,
        gutter_px: int = rbx_trim.GUTTER_PX,
        orientation: str = "horizontal",
    ) -> "TrimSheetSpec":
        """Build a ``TrimSheetSpec`` cleanly on top of ``rbx_trim.layout``."""
        laid = rbx_trim.layout(band_defs, px=int(tex_res), studs=float(studs), gutter_px=int(gutter_px))
        bands = []
        for bd in band_defs:
            bname = bd["name"]
            info = laid[bname]
            bands.append(
                TrimBand(
                    name=bname,
                    v0=info["v0"],
                    v1=info["v1"],
                    tile_u=bool(bd.get("tile_u", True)),
                    bevel_width_mm=float(bd.get("bevel_width_mm", 0.0)),
                    material_role=str(bd.get("material_role", "panel")),
                    orientation=orientation,
                    gutter_px=int(gutter_px),
                )
            )
        sheet_width_m = US.units_to_mm(float(studs), unit_scale="studs") / 1000.0
        return cls(
            name=name,
            bands=bands,
            tex_res=int(tex_res),
            sheet_width_m=round(sheet_width_m, 4),
            orientation=orientation,
            gutter_px=int(gutter_px),
        )

    @classmethod
    def default_hard_surface(cls, tex_res: int = 2048, gutter_px: int = 4) -> "TrimSheetSpec":
        """Production hard-surface trim sheet: chamfer, panel, rivet_row, vent, groove."""
        band_defs = [
            {"name": "chamfer_wide", "height": 1.0, "material_role": "chamfer", "bevel_width_mm": 6.0},
            {"name": "panel_main", "height": 2.4, "material_role": "panel", "bevel_width_mm": 2.0},
            {"name": "rivet_row", "height": 0.9, "material_role": "rivet_row", "bevel_width_mm": 1.5},
            {"name": "vent_louvers", "height": 1.5, "material_role": "vent", "bevel_width_mm": 1.0},
            {"name": "chamfer_fine", "height": 0.7, "material_role": "chamfer", "bevel_width_mm": 2.0},
            {"name": "groove_seam", "height": 1.0, "material_role": "groove", "bevel_width_mm": 1.0},
        ]
        return cls.from_rbx_layout("HardSurfaceTrim", band_defs, tex_res=tex_res, studs=8.0, gutter_px=gutter_px)

    @classmethod
    def default_architectural(cls, tex_res: int = 2048, gutter_px: int = 4) -> "TrimSheetSpec":
        """Production architectural / prop trim sheet: wood_plank, panel, chamfer, fabric_hem."""
        band_defs = [
            {"name": "wood_plank_broad", "height": 2.5, "material_role": "wood_plank", "bevel_width_mm": 3.0},
            {"name": "panel_trim", "height": 2.0, "material_role": "panel", "bevel_width_mm": 2.5},
            {"name": "chamfer_molding", "height": 1.2, "material_role": "chamfer", "bevel_width_mm": 4.0},
            {"name": "fabric_hem", "height": 1.8, "material_role": "fabric_hem", "bevel_width_mm": 0.0},
        ]
        return cls.from_rbx_layout("ArchitecturalTrim", band_defs, tex_res=tex_res, studs=8.0, gutter_px=gutter_px)

    def to_dict(self) -> dict:
        return {
            "name": self.name,
            "tex_res": int(self.tex_res),
            "sheet_width_m": float(self.sheet_width_m),
            "orientation": self.orientation,
            "gutter_px": int(self.gutter_px),
            "bands": [b.to_dict() for b in self.bands],
        }


# ---------------------------------------------------------------------------
# Pure-numpy quad-strip walker & UV rectifier
# ---------------------------------------------------------------------------

def _coerce_band(band) -> TrimBand:
    if isinstance(band, TrimBand):
        return band
    if isinstance(band, dict):
        return TrimBand(
            name=str(band.get("name", "band")),
            v0=float(band["v0"]),
            v1=float(band["v1"]),
            tile_u=bool(band.get("tile_u", True)),
            bevel_width_mm=float(band.get("bevel_width_mm", 0.0)),
            material_role=str(band.get("material_role", "panel")),
            orientation=str(band.get("orientation", "horizontal")),
            gutter_px=int(band.get("gutter_px", rbx_trim.GUTTER_PX)),
        )
    raise TypeError(f"Expected TrimBand or dict, got {type(band).__name__}")


def _quad_edge_pairs(q: tuple[int, int, int, int]) -> list[tuple[int, int]]:
    return [(q[i], q[(i + 1) % 4]) for i in range(4)]


def _undirected(a: int, b: int) -> tuple[int, int]:
    return (a, b) if a < b else (b, a)


def rectify_quad_strip_uvs(
    verts,
    quad_faces: list[tuple[int, int, int, int]],
    band,
    texel_density_px_per_m: float = 512.0,
    tex_res: int = 2048,
    unit_scale: str | float = "studs",
    v_inset_px: float = 1.0,
) -> dict:
    """Rectify one or more connected quad strips onto a trim band with world-scale U tiling.

    Walks connected quad strips cleanly (both open ribbons and closed circular rings),
    accumulates physical 3D arc length along the strip in meters using ``unit_scale``,
    maps U to exact ``length_m * texel_density_px_per_m / tex_res`` (clamped to ``[0, 1]``
    when ``band.tile_u=False``), and pins V strictly inside ``band.safe_v_bounds(tex_res)``
    so zero V bleeding can occur across adjacent trim bands.

    Returns
    -------
    dict with ``face_uvs`` (list of (4, 2) float arrays matching ``quad_faces`` order),
    ``strips`` (count of connected strips), ``strip_length_m``, ``u_span``,
    ``v_min``, ``v_max``, ``v_bleed``.
    """
    tb = _coerce_band(band)
    pts = np.asarray(verts, dtype=np.float64).reshape(-1, 3)
    n_q = len(quad_faces)
    if n_q == 0:
        return {
            "face_uvs": [],
            "strips": 0,
            "strip_length_m": 0.0,
            "u_span": 0.0,
            "v_min": tb.v0,
            "v_max": tb.v1,
            "v_bleed": 0.0,
        }

    mm_per_unit = US.resolve_mm_per_unit(unit_scale=unit_scale)
    meters_per_unit = mm_per_unit / 1000.0
    u_per_meter = float(texel_density_px_per_m) / float(max(1, int(tex_res)))
    v0_safe, v1_safe = tb.safe_v_bounds(tex_res=tex_res, inset_px=v_inset_px)

    quads = [tuple(int(v) for v in f) for f in quad_faces]

    # Build edge -> incident quad indices map.
    edge_to_q: dict[tuple[int, int], list[int]] = {}
    for qi, q in enumerate(quads):
        if len(q) != 4:
            raise ValueError(f"rectify_quad_strip_uvs requires quad faces (4 verts), got face {qi} with {len(q)} verts")
        for a, b in _quad_edge_pairs(q):
            edge_to_q.setdefault(_undirected(a, b), []).append(qi)

    # Adjacency among quads (sharing an edge).
    q_nbrs: list[list[tuple[int, tuple[int, int]]]] = [[] for _ in range(n_q)]
    for ek, qs in edge_to_q.items():
        if len(qs) == 2:
            a, b = qs
            q_nbrs[a].append((b, ek))
            q_nbrs[b].append((a, ek))

    visited = [False] * n_q
    face_uvs: list[np.ndarray | None] = [None] * n_q
    strip_count = 0
    total_len_m = 0.0
    max_u_span = 0.0

    def _assign_quad_uv(qi: int, bot_l: int, bot_r: int, top_r: int, top_l: int, u0: float, u1: float) -> None:
        q = quads[qi]
        if tb.orientation == "horizontal":
            uv_map = {
                bot_l: (u0, v0_safe),
                bot_r: (u1, v0_safe),
                top_r: (u1, v1_safe),
                top_l: (u0, v1_safe),
            }
        else:
            uv_map = {
                bot_l: (v0_safe, u0),
                bot_r: (v0_safe, u1),
                top_r: (v1_safe, u1),
                top_l: (v1_safe, u0),
            }
        face_uvs[qi] = np.array([uv_map[v] for v in q], dtype=np.float64)

    for start_seed in range(n_q):
        if visited[start_seed]:
            continue

        # Collect connected component of quads.
        comp = []
        stack = [start_seed]
        visited[start_seed] = True
        while stack:
            cur = stack.pop()
            comp.append(cur)
            for nb, _ek in q_nbrs[cur]:
                if not visited[nb]:
                    visited[nb] = True
                    stack.append(nb)

        strip_count += 1
        # Choose an endpoint (degree 1) if open strip, else lowest-index quad (closed loop).
        endpoints = [qi for qi in comp if len(q_nbrs[qi]) == 1]
        cur = min(endpoints) if endpoints else min(comp)

        if len(comp) == 1:
            # Single isolated quad: orient U along its longer edge pair.
            q = quads[cur]
            len01 = float(np.linalg.norm(pts[q[1]] - pts[q[0]]) + np.linalg.norm(pts[q[2]] - pts[q[3]])) * 0.5
            len12 = float(np.linalg.norm(pts[q[2]] - pts[q[1]]) + np.linalg.norm(pts[q[3]] - pts[q[0]])) * 0.5
            if len01 >= len12:
                bl, br, tr, tl = q[0], q[1], q[2], q[3]
                step_m = len01 * meters_per_unit
            else:
                bl, br, tr, tl = q[1], q[2], q[3], q[0]
                step_m = len12 * meters_per_unit
            du = step_m * u_per_meter if tb.tile_u else 1.0
            _assign_quad_uv(cur, bl, br, tr, tl, 0.0, du)
            total_len_m += step_m
            max_u_span = max(max_u_span, du)
            continue

        # Order the strip starting from `cur` -> `nxt`.
        ordered_strip: list[tuple[int, tuple[int, int] | None]] = []
        used_in_strip: set[int] = set()
        prev_edge: tuple[int, int] | None = None
        curr_q = cur
        while curr_q is not None and curr_q not in used_in_strip:
            used_in_strip.add(curr_q)
            next_cand = None
            shared_next_edge = None
            for nb, ek in q_nbrs[curr_q]:
                if nb not in used_in_strip and ek != prev_edge:
                    # On a strip, the exit edge must be OPPOSITE to prev_edge (disjoint vertices).
                    if prev_edge is None or not (set(ek) & set(prev_edge)):
                        next_cand = nb
                        shared_next_edge = ek
                        break
            ordered_strip.append((curr_q, shared_next_edge))
            prev_edge = shared_next_edge
            curr_q = next_cand

        # Walk the ordered strip, maintaining consistent (bot_l, top_l) -> (bot_r, top_r) rail pairing.
        first_q, first_exit_edge = ordered_strip[0]
        q0 = quads[first_q]
        if first_exit_edge is not None:
            # Find which edge index in q0 is `first_exit_edge`.
            exit_idx = next(
                idx for idx in range(4) if _undirected(q0[idx], q0[(idx + 1) % 4]) == first_exit_edge
            )
            # Opposite edge is the start (left) transverse edge.
            entry_idx = (exit_idx + 2) % 4
            # q0[entry_idx] -> q0[(entry_idx+1)%4] is entry edge;
            # walking along quad perimeter: bot_l = q0[(entry_idx+1)%4], bot_r = q0[(entry_idx+2)%4],
            # top_r = q0[(entry_idx+3)%4], top_l = q0[entry_idx]
            tl = q0[entry_idx]
            bl = q0[(entry_idx + 1) % 4]
            br = q0[(entry_idx + 2) % 4]
            tr = q0[(entry_idx + 3) % 4]
        else:
            bl, br, tr, tl = q0[0], q0[1], q0[2], q0[3]

        strip_entries: list[tuple[int, int, int, int, int, float]] = []
        strip_m = 0.0
        for step_idx, (qi, _exit_ek) in enumerate(ordered_strip):
            if step_idx > 0:
                # Previous right rail (br, tr) becomes this quad's left rail (bl, tl)!
                bl, tl = br, tr
                q = quads[qi]
                # Find the two vertices connected to bl and tl along this quad's perimeter (other than each other).
                idx_bl = q.index(bl)
                idx_tl = q.index(tl)
                # Next neighbor of bl not equal to tl is br; neighbor of tl not equal to bl is tr.
                cand_br = [q[(idx_bl - 1) % 4], q[(idx_bl + 1) % 4]]
                br = next(v for v in cand_br if v != tl)
                cand_tr = [q[(idx_tl - 1) % 4], q[(idx_tl + 1) % 4]]
                tr = next(v for v in cand_tr if v != bl)

            edge_bot = float(np.linalg.norm(pts[br] - pts[bl]))
            edge_top = float(np.linalg.norm(pts[tr] - pts[tl]))
            step_m = 0.5 * (edge_bot + edge_top) * meters_per_unit
            strip_entries.append((qi, bl, br, tr, tl, step_m))
            strip_m += step_m

        # Compute cumulative U coordinates along the strip.
        u_cur = 0.0
        for qi, bl, br, tr, tl, step_m in strip_entries:
            if tb.tile_u:
                du = step_m * u_per_meter
            else:
                du = step_m / max(strip_m, 1e-12)
            _assign_quad_uv(qi, bl, br, tr, tl, u_cur, u_cur + du)
            u_cur += du

        total_len_m += strip_m
        max_u_span = max(max_u_span, u_cur)

        # Handle any remaining branched quads in this component gracefully.
        for qi in comp:
            if face_uvs[qi] is None:
                q = quads[qi]
                step_m = 0.5 * (
                    float(np.linalg.norm(pts[q[1]] - pts[q[0]])) + float(np.linalg.norm(pts[q[2]] - pts[q[3]]))
                ) * meters_per_unit
                du = step_m * u_per_meter if tb.tile_u else 1.0
                _assign_quad_uv(qi, q[0], q[1], q[2], q[3], 0.0, du)

    all_uv = np.vstack([u for u in face_uvs if u is not None])
    band_axis = 1 if tb.orientation == "horizontal" else 0
    v_min = float(all_uv[:, band_axis].min())
    v_max = float(all_uv[:, band_axis].max())
    bleed_lo = max(0.0, tb.v0 - v_min)
    bleed_hi = max(0.0, v_max - tb.v1)
    v_bleed = max(bleed_lo, bleed_hi)

    return {
        "face_uvs": face_uvs,
        "strips": strip_count,
        "strip_length_m": round(float(total_len_m), 5),
        "u_span": round(float(max_u_span), 5),
        "v_min": round(v_min, 6),
        "v_max": round(v_max, 6),
        "v_bleed": round(float(v_bleed), 8),
    }


# ---------------------------------------------------------------------------
# Blender 5.2 Pipeline
# ---------------------------------------------------------------------------

def snap_quad_strip_to_trim(
    obj,
    face_indices,
    band,
    texel_density_px_per_m: float = 512.0,
    tex_res: int = 2048,
    unit_scale: str | float = "studs",
    v_inset_px: float = 1.0,
) -> dict:
    """Rectify quad strips on a Blender mesh object onto an exact trim-sheet band.

    Parameters
    ----------
    obj : bpy.types.Object (MESH)
    face_indices : sequence[int] or None (None snaps all quad polygons on ``obj``)
    band : TrimBand or dict with ``v0``, ``v1``
    texel_density_px_per_m : float, world-scale target texel density (px per meter)
    tex_res : int, trim sheet resolution in pixels
    unit_scale : str or float (``"studs"``, ``"meters"``, ``"cm"``, ...)
    v_inset_px : float, inward band inset in pixels to guarantee zero V bleeding

    Returns
    -------
    dict with ``band_name``, ``faces_snapped``, ``strips``, ``strip_length_m``,
    ``u_span``, ``v_min``, ``v_max``, ``v_bleed``, ``texel_density_px_per_m``, ``ok``.
    """
    tb = _coerce_band(band)
    me = obj.data
    if not me.uv_layers:
        me.uv_layers.new(name="UVMap")
    uv_layer = me.uv_layers.active

    if face_indices is None:
        sel_faces = [p.index for p in me.polygons if p.loop_total == 4]
    else:
        sel_faces = [int(i) for i in face_indices if 0 <= int(i) < len(me.polygons) and me.polygons[int(i)].loop_total == 4]

    if not sel_faces:
        return {
            "band_name": tb.name,
            "faces_snapped": 0,
            "strips": 0,
            "strip_length_m": 0.0,
            "u_span": 0.0,
            "v_min": tb.v0,
            "v_max": tb.v1,
            "v_bleed": 0.0,
            "texel_density_px_per_m": float(texel_density_px_per_m),
            "ok": False,
        }

    # Read world-scaled vertex coordinates (so object scale is accurately reflected in U tiling).
    n_verts = len(me.vertices)
    verts = np.empty(n_verts * 3, dtype=np.float64)
    me.vertices.foreach_get("co", verts)
    verts = verts.reshape(-1, 3)
    mw3 = np.array(obj.matrix_world.to_3x3(), dtype=np.float64)
    verts_scaled = verts @ mw3.T

    quad_faces = [tuple(me.polygons[fi].vertices) for fi in sel_faces]
    rect = rectify_quad_strip_uvs(
        verts_scaled,
        quad_faces,
        tb,
        texel_density_px_per_m=texel_density_px_per_m,
        tex_res=tex_res,
        unit_scale=unit_scale,
        v_inset_px=v_inset_px,
    )

    all_uv = np.empty(len(me.loops) * 2, dtype=np.float64)
    uv_layer.data.foreach_get("uv", all_uv)
    all_uv = all_uv.reshape(-1, 2)

    for fi, q_uv in zip(sel_faces, rect["face_uvs"]):
        poly = me.polygons[fi]
        ls = poly.loop_start
        for k in range(4):
            all_uv[ls + k] = q_uv[k]

    uv_layer.data.foreach_set("uv", all_uv.ravel())
    me.update()

    return {
        "band_name": tb.name,
        "faces_snapped": len(sel_faces),
        "strips": rect["strips"],
        "strip_length_m": rect["strip_length_m"],
        "u_span": rect["u_span"],
        "v_min": rect["v_min"],
        "v_max": rect["v_max"],
        "v_bleed": rect["v_bleed"],
        "texel_density_px_per_m": float(texel_density_px_per_m),
        "ok": bool(rect["v_bleed"] <= 1e-7 and len(sel_faces) > 0),
    }


def attach_detail_normal_node(
    material,
    detail_strength: float = 0.35,
    detail_scale: float = 8.0,
    detail_normal_image=None,
    detail_roughness_strength: float = 0.08,
) -> dict:
    """Wire a secondary tileable micro-detail normal & roughness blend into a Principled BSDF.

    Supports both:
      - Procedural micro-grain detail normal (default when ``detail_normal_image=None``):
        ``TexCoord(UV) -> Mapping(Scale=detail_scale) -> TexNoise -> Bump(Strength=detail_strength)``
        chained seamlessly after any existing Base Normal Map so macro bevel normals stay intact.
      - Image-based tileable micro-normal map (when ``detail_normal_image`` is a ``bpy.types.Image``):
        ``TexCoord(UV) -> Mapping(Scale=detail_scale) -> TexImage(Non-Color) -> NormalMap``
        blended cleanly with any existing Base Normal via ``ShaderNodeMix(VECTOR)`` + ``Normalize``.

    Also blends a subtle micro-roughness variation into ``Principled BSDF.inputs["Roughness"]``
    (preserving any existing roughness texture link) for 2x-4x closer-up surface crispness.
    Idempotent: re-calling updates existing ``TrimDetail_*`` nodes in place.
    """
    material.use_nodes = True
    nt = material.node_tree
    nodes = nt.nodes
    links = nt.links

    # Locate or create Principled BSDF.
    bsdf = next((n for n in nodes if n.type == "BSDF_PRINCIPLED"), None)
    if bsdf is None:
        bsdf = nodes.new("ShaderNodeBsdfPrincipled")
        out = next((n for n in nodes if n.type == "OUTPUT_MATERIAL"), None)
        if out is None:
            out = nodes.new("ShaderNodeOutputMaterial")
        links.new(bsdf.outputs["BSDF"], out.inputs["Surface"])

    prefix = "TrimDetail_"

    # Capture existing non-TrimDetail normal & roughness upstream sockets before cleanup.
    base_normal_socket = None
    norm_in = bsdf.inputs.get("Normal")
    if norm_in and norm_in.is_linked:
        src_node = norm_in.links[0].from_node
        if not src_node.name.startswith(prefix):
            base_normal_socket = norm_in.links[0].from_socket
        else:
            # Recover base normal socket from previously chained TrimDetail_Bump or TrimDetail_NormalMix.
            prev_bump = nodes.get(f"{prefix}Bump")
            prev_mix = nodes.get(f"{prefix}NormalMix")
            if prev_bump is not None and prev_bump.inputs["Normal"].is_linked:
                base_normal_socket = prev_bump.inputs["Normal"].links[0].from_socket
            elif prev_mix is not None and prev_mix.inputs["A"].is_linked:
                base_normal_socket = prev_mix.inputs["A"].links[0].from_socket

    base_rough_socket = None
    base_rough_val = float(bsdf.inputs["Roughness"].default_value) if "Roughness" in bsdf.inputs else 0.5
    rough_in = bsdf.inputs.get("Roughness")
    if rough_in and rough_in.is_linked:
        src_node = rough_in.links[0].from_node
        if not src_node.name.startswith(prefix):
            base_rough_socket = rough_in.links[0].from_socket
        else:
            prev_radd = nodes.get(f"{prefix}RoughAdd")
            if prev_radd is not None and prev_radd.inputs[0].is_linked:
                base_rough_socket = prev_radd.inputs[0].links[0].from_socket
            elif prev_radd is not None:
                base_rough_val = float(prev_radd.inputs[0].default_value)

    # Remove old TrimDetail_ nodes cleanly for idempotent rebuild.
    for n in [n for n in nodes if n.name.startswith(prefix)]:
        nodes.remove(n)

    bx, by = bsdf.location.x, bsdf.location.y
    created: list[str] = []

    def _add(bl_idname: str, suffix: str, dx: float, dy: float):
        n = nodes.new(bl_idname)
        n.name = f"{prefix}{suffix}"
        n.label = f"Detail {suffix}"
        n.location = (bx + dx, by + dy)
        created.append(n.name)
        return n

    tc = _add("ShaderNodeTexCoord", "TexCoord", -1100, -320)
    mapping = _add("ShaderNodeMapping", "Mapping", -900, -320)
    scale_val = float(detail_scale)
    mapping.inputs["Scale"].default_value = (scale_val, scale_val, 1.0)
    links.new(tc.outputs["UV"], mapping.inputs["Vector"])

    strength = float(np.clip(detail_strength, 0.0, 2.0))
    mode = "image" if detail_normal_image is not None else "procedural"

    if detail_normal_image is not None:
        tex_img = _add("ShaderNodeTexImage", "TexImage", -660, -360)
        tex_img.image = detail_normal_image
        tex_img.extension = "REPEAT"
        try:
            detail_normal_image.colorspace_settings.name = "Non-Color"
        except Exception:
            pass
        links.new(mapping.outputs["Vector"], tex_img.inputs["Vector"])

        nmap = _add("ShaderNodeNormalMap", "NormalMap", -400, -360)
        nmap.space = "TANGENT"
        nmap.inputs["Strength"].default_value = strength
        links.new(tex_img.outputs["Color"], nmap.inputs["Color"])

        detail_scalar_out = tex_img.outputs["Color"]

        if base_normal_socket is not None:
            nmix = _add("ShaderNodeMix", "NormalMix", -200, -320)
            nmix.data_type = "VECTOR"
            nmix.inputs["Factor"].default_value = float(np.clip(strength, 0.0, 1.0))
            links.new(base_normal_socket, nmix.inputs["A"])
            links.new(nmap.outputs["Normal"], nmix.inputs["B"])

            vnorm = _add("ShaderNodeVectorMath", "NormalNorm", -40, -320)
            vnorm.operation = "NORMALIZE"
            links.new(nmix.outputs["Result"], vnorm.inputs[0])
            links.new(vnorm.outputs["Vector"], bsdf.inputs["Normal"])
        else:
            links.new(nmap.outputs["Normal"], bsdf.inputs["Normal"])
    else:
        noise = _add("ShaderNodeTexNoise", "Noise", -660, -360)
        noise.inputs["Scale"].default_value = 12.0
        noise.inputs["Detail"].default_value = 8.0
        noise.inputs["Roughness"].default_value = 0.6
        links.new(mapping.outputs["Vector"], noise.inputs["Vector"])

        bump = _add("ShaderNodeBump", "Bump", -300, -360)
        bump.inputs["Strength"].default_value = float(np.clip(strength, 0.0, 1.0))
        bump.inputs["Distance"].default_value = 0.002
        links.new(noise.outputs["Fac"], bump.inputs["Height"])
        if base_normal_socket is not None:
            links.new(base_normal_socket, bump.inputs["Normal"])
        links.new(bump.outputs["Normal"], bsdf.inputs["Normal"])
        detail_scalar_out = noise.outputs["Fac"]

    # Micro-roughness variation mask blend.
    rough_linked = False
    r_amp = float(max(0.0, detail_roughness_strength))
    if r_amp > 1e-6 and "Roughness" in bsdf.inputs:
        mr = _add("ShaderNodeMapRange", "RoughRange", -420, -120)
        mr.inputs["From Min"].default_value = 0.0
        mr.inputs["From Max"].default_value = 1.0
        mr.inputs["To Min"].default_value = -r_amp
        mr.inputs["To Max"].default_value = r_amp
        links.new(detail_scalar_out, mr.inputs["Value"])

        radd = _add("ShaderNodeMath", "RoughAdd", -200, -120)
        radd.operation = "ADD"
        radd.use_clamp = True
        if base_rough_socket is not None:
            links.new(base_rough_socket, radd.inputs[0])
        else:
            radd.inputs[0].default_value = base_rough_val
        links.new(mr.outputs["Result"], radd.inputs[1])
        links.new(radd.outputs["Value"], bsdf.inputs["Roughness"])
        rough_linked = True

    return {
        "material": material.name,
        "mode": mode,
        "detail_strength": strength,
        "detail_scale": scale_val,
        "detail_roughness_strength": r_amp,
        "preserved_base_normal": base_normal_socket is not None,
        "preserved_base_roughness": base_rough_socket is not None,
        "nodes_created": created,
        "normal_linked": bool(bsdf.inputs["Normal"].is_linked),
        "roughness_linked": rough_linked,
    }


# ---------------------------------------------------------------------------
# v2: Mitered / Chamfered Quad-Corner Unwrap & Sliver-Free Frame Snapping
# ---------------------------------------------------------------------------

def _tri_aspect_and_min_angle(p0: np.ndarray, p1: np.ndarray, p2: np.ndarray) -> tuple[float, float]:
    e0 = p1 - p0
    e1 = p2 - p1
    e2 = p0 - p2
    l0 = float(np.linalg.norm(e0))
    l1 = float(np.linalg.norm(e1))
    l2 = float(np.linalg.norm(e2))
    longest = max(l0, l1, l2)
    area = 0.5 * float(np.linalg.norm(np.cross(e0, -e2)))
    if area <= 1e-14 or longest <= 1e-12:
        return 1e6, 0.0
    aspect = (longest * longest) / (2.0 * area)

    def _ang(u, v, lu, lv):
        denom = max(lu * lv, 1e-24)
        c = max(-1.0, min(1.0, float(np.dot(u, v)) / denom))
        return math.degrees(math.acos(c))

    min_ang = min(_ang(e0, -e2, l0, l2), _ang(-e0, e1, l0, l1), _ang(-e1, e2, l1, l2))
    return aspect, min_ang


def _clean_frame_corner_slivers_bmesh(
    bm,
    sliver_aspect: float = 12.0,
    sliver_min_angle_deg: float = 12.0,
    sharp_deg: float = 30.0,
) -> dict:
    """Eliminate inset/bevel corner sliver triangles in-place inside a Blender BMesh.

    Returns counts of removed slivers and post-cleanup topology metrics.
    """
    import bmesh  # noqa: PLC0415

    def _count_slivers() -> tuple[int, list]:
        sliv_faces = []
        for f in bm.faces:
            if not f.is_valid or len(f.verts) != 3:
                continue
            pts = [np.array(v.co, dtype=np.float64) for v in f.verts]
            asp, mang = _tri_aspect_and_min_angle(pts[0], pts[1], pts[2])
            if asp > sliver_aspect or mang < sliver_min_angle_deg:
                sliv_faces.append(f)
        return len(sliv_faces), sliv_faces

    initial_slivers, _ = _count_slivers()
    initial_tris = sum(1 for f in bm.faces if len(f.verts) == 3)

    # Pass 1: Merge any adjacent pairs of coplanar/corner triangles into clean quads.
    tris_all = [f for f in bm.faces if f.is_valid and len(f.verts) == 3]
    if len(tris_all) >= 2:
        bmesh.ops.join_triangles(
            bm,
            faces=tris_all,
            cmp_seam=False,
            cmp_sharp=False,
            cmp_uvs=False,
            cmp_vcols=False,
            cmp_materials=False,
            angle_face_threshold=math.radians(48.0),
            angle_shape_threshold=math.radians(70.0),
        )

    # Pass 2: Collapse shortest edge on any remaining corner sliver / needle triangles.
    for _ in range(6):
        n_sliv, sliv_faces = _count_slivers()
        if n_sliv == 0:
            break
        edges_to_collapse = []
        seen_e = set()
        for f in sliv_faces:
            if not f.is_valid or len(f.verts) != 3:
                continue
            shortest = min(f.edges, key=lambda e: e.calc_length())
            if shortest.is_valid and shortest not in seen_e:
                seen_e.add(shortest)
                edges_to_collapse.append(shortest)
        if not edges_to_collapse:
            break
        bmesh.ops.collapse(bm, edges=edges_to_collapse, uvs=True)
        bmesh.ops.dissolve_degenerate(bm, dist=1e-6, edges=list(bm.edges))

    # Pass 3: Convert any remaining stray n-gons (> 4 verts) cleanly to quads/tris.
    ngons = [f for f in bm.faces if f.is_valid and len(f.verts) > 4]
    if ngons:
        res_tri = bmesh.ops.triangulate(bm, faces=ngons, quad_method="BEAUTY", ngon_method="BEAUTY")
        new_tris = [f for f in res_tri.get("faces", []) if f.is_valid and len(f.verts) == 3]
        if len(new_tris) >= 2:
            bmesh.ops.join_triangles(
                bm,
                faces=new_tris,
                cmp_seam=False,
                cmp_sharp=False,
                cmp_uvs=False,
                cmp_vcols=False,
                cmp_materials=False,
                angle_face_threshold=math.radians(40.0),
                angle_shape_threshold=math.radians(60.0),
            )

    bmesh.ops.recalc_face_normals(bm, faces=list(bm.faces))
    bm.normal_update()

    # Synchronize sharp edges <-> UV seams and smooth shading.
    sharp_rad = math.radians(float(sharp_deg))
    for f in bm.faces:
        f.smooth = True
    for e in bm.edges:
        if len(e.link_faces) == 2:
            ang = e.calc_face_angle(0.0)
            if ang >= sharp_rad or not e.smooth:
                e.seam = True
                if ang >= math.radians(42.0):
                    e.smooth = False
            else:
                e.smooth = True
        else:
            e.seam = True

    rem_slivers, _ = _count_slivers()
    total_f = max(len(bm.faces), 1)
    quad_f = sum(1 for f in bm.faces if len(f.verts) == 4)
    ngon_f = sum(1 for f in bm.faces if len(f.verts) > 4)
    return {
        "initial_slivers": int(initial_slivers),
        "initial_tris": int(initial_tris),
        "slivers_removed": max(0, int(initial_slivers - rem_slivers)),
        "remaining_slivers": int(rem_slivers),
        "sliver_rate": round(rem_slivers / total_f, 6),
        "quad_rate": round(quad_f / total_f, 6),
        "ngon_count": int(ngon_f),
        "total_faces": int(len(bm.faces)),
    }


def rectify_frame_quads_uvs(
    verts,
    quad_faces: list[tuple[int, int, int, int]],
    band,
    texel_density_px_per_m: float = 512.0,
    tex_res: int = 2048,
    unit_scale: str | float = "meters",
    v_inset_px: float = 2.0,
    miter_compensate: bool = True,
    flip_v: bool = False,
) -> dict:
    """Pure-NumPy mitered/chamfered quad-frame UV rectifier with zero V-bleed.

    Designed specifically for rectangular, chamfered, or octagonal mitered trim
    frames where outer rails are physically longer than inner rails across
    45-degree mitered corners. Automatically identifies the outer vs inner rail
    on every connected frame loop, pins V strictly inside ``band.safe_v_bounds``
    (zero V-bleed), and optionally applies symmetric miter-corner U compensation
    so horizontal trim patterns wrap 90-degree and 45-degree corners without
    diagonal shear or corner sliver distortion.
    """
    tb = _coerce_band(band)
    pts = np.asarray(verts, dtype=np.float64).reshape(-1, 3)
    n_q = len(quad_faces)
    if n_q == 0:
        return {
            "face_uvs": [],
            "strips": 0,
            "strip_length_m": 0.0,
            "u_span": 0.0,
            "v_min": tb.v0,
            "v_max": tb.v1,
            "v_bleed": 0.0,
            "miter_compensated": bool(miter_compensate),
        }

    mm_per_unit = US.resolve_mm_per_unit(unit_scale=unit_scale)
    meters_per_unit = mm_per_unit / 1000.0
    u_per_meter = float(texel_density_px_per_m) / float(max(1, int(tex_res)))
    v0_safe, v1_safe = tb.safe_v_bounds(tex_res=tex_res, inset_px=v_inset_px)
    v_lo, v_hi = (v1_safe, v0_safe) if flip_v else (v0_safe, v1_safe)

    quads = [tuple(int(v) for v in f) for f in quad_faces]
    edge_to_q: dict[tuple[int, int], list[int]] = {}
    for qi, q in enumerate(quads):
        if len(q) != 4:
            raise ValueError(f"rectify_frame_quads_uvs requires quad faces, got face {qi} with {len(q)} verts")
        for a, b in _quad_edge_pairs(q):
            edge_to_q.setdefault(_undirected(a, b), []).append(qi)

    q_nbrs: list[list[tuple[int, tuple[int, int]]]] = [[] for _ in range(n_q)]
    for ek, qs in edge_to_q.items():
        if len(qs) == 2:
            a, b = qs
            q_nbrs[a].append((b, ek))
            q_nbrs[b].append((a, ek))

    visited = [False] * n_q
    face_uvs: list[np.ndarray | None] = [None] * n_q
    strip_count = 0
    total_len_m = 0.0
    max_u_span = 0.0

    def _put_uv(
        qi: int,
        bot_l: int,
        bot_r: int,
        top_r: int,
        top_l: int,
        u_bl: float,
        u_br: float,
        u_tr: float,
        u_tl: float,
    ) -> None:
        q = quads[qi]
        if tb.orientation == "horizontal":
            uv_map = {
                bot_l: (u_bl, v_lo),
                bot_r: (u_br, v_lo),
                top_r: (u_tr, v_hi),
                top_l: (u_tl, v_hi),
            }
        else:
            uv_map = {
                bot_l: (v_lo, u_bl),
                bot_r: (v_lo, u_br),
                top_r: (v_hi, u_tr),
                top_l: (v_hi, u_tl),
            }
        face_uvs[qi] = np.array([uv_map[v] for v in q], dtype=np.float64)

    for start_seed in range(n_q):
        if visited[start_seed]:
            continue
        comp = []
        stack = [start_seed]
        visited[start_seed] = True
        while stack:
            cur = stack.pop()
            comp.append(cur)
            for nb, _ek in q_nbrs[cur]:
                if not visited[nb]:
                    visited[nb] = True
                    stack.append(nb)

        strip_count += 1
        endpoints = [qi for qi in comp if len(q_nbrs[qi]) == 1]
        cur = min(endpoints) if endpoints else min(comp)

        if len(comp) == 1:
            q = quads[cur]
            len01 = 0.5 * (float(np.linalg.norm(pts[q[1]] - pts[q[0]])) + float(np.linalg.norm(pts[q[2]] - pts[q[3]])))
            len12 = 0.5 * (float(np.linalg.norm(pts[q[2]] - pts[q[1]])) + float(np.linalg.norm(pts[q[3]] - pts[q[0]])))
            if len01 >= len12:
                bl, br, tr, tl = q[0], q[1], q[2], q[3]
            else:
                bl, br, tr, tl = q[1], q[2], q[3], q[0]
            l_bot = float(np.linalg.norm(pts[br] - pts[bl])) * meters_per_unit
            l_top = float(np.linalg.norm(pts[tr] - pts[tl])) * meters_per_unit
            if l_bot > l_top:
                bl, br, tr, tl = tl, tr, br, bl
                l_bot, l_top = l_top, l_bot
            l_outer = max(l_bot, l_top)
            du_outer = l_outer * u_per_meter if tb.tile_u else 1.0
            du_inner = (l_bot * u_per_meter if tb.tile_u else (l_bot / max(l_outer, 1e-12)))
            inset = min(0.35 * du_outer, max(0.0, 0.5 * (du_outer - du_inner))) if miter_compensate else 0.0
            _put_uv(cur, bl, br, tr, tl, inset, du_outer - inset, du_outer, 0.0)
            total_len_m += 0.5 * (l_bot + l_top)
            max_u_span = max(max_u_span, du_outer)
            continue

        ordered: list[tuple[int, tuple[int, int] | None]] = []
        used: set[int] = set()
        prev_edge: tuple[int, int] | None = None
        curr_q = cur
        while curr_q is not None and curr_q not in used:
            used.add(curr_q)
            next_cand = None
            shared_next_edge = None
            for nb, ek in q_nbrs[curr_q]:
                if nb not in used and ek != prev_edge:
                    if prev_edge is None or not (set(ek) & set(prev_edge)):
                        next_cand = nb
                        shared_next_edge = ek
                        break
            ordered.append((curr_q, shared_next_edge))
            prev_edge = shared_next_edge
            curr_q = next_cand

        first_q, first_exit_edge = ordered[0]
        q0 = quads[first_q]
        if first_exit_edge is not None:
            exit_idx = next(idx for idx in range(4) if _undirected(q0[idx], q0[(idx + 1) % 4]) == first_exit_edge)
            entry_idx = (exit_idx + 2) % 4
            tl = q0[entry_idx]
            bl = q0[(entry_idx + 1) % 4]
            br = q0[(entry_idx + 2) % 4]
            tr = q0[(entry_idx + 3) % 4]
        else:
            bl, br, tr, tl = q0[0], q0[1], q0[2], q0[3]

        entries: list[tuple[int, int, int, int, int, float, float]] = []
        sum_bot = 0.0
        sum_top = 0.0
        for step_idx, (qi, _ek) in enumerate(ordered):
            if step_idx > 0:
                bl, tl = br, tr
                q = quads[qi]
                idx_bl = q.index(bl)
                idx_tl = q.index(tl)
                br = next(v for v in (q[(idx_bl - 1) % 4], q[(idx_bl + 1) % 4]) if v != tl)
                tr = next(v for v in (q[(idx_tl - 1) % 4], q[(idx_tl + 1) % 4]) if v != bl)
            lb = float(np.linalg.norm(pts[br] - pts[bl])) * meters_per_unit
            lt = float(np.linalg.norm(pts[tr] - pts[tl])) * meters_per_unit
            entries.append((qi, bl, br, tr, tl, lb, lt))
            sum_bot += lb
            sum_top += lt

        # Consistently put the shorter (inner) rail on v_lo and longer (outer) rail on v_hi.
        if sum_bot > sum_top * 1.001:
            entries = [(qi, tl, tr, br, bl, lt, lb) for qi, bl, br, tr, tl, lb, lt in entries]
            sum_bot, sum_top = sum_top, sum_bot

        strip_outer_m = max(sum_top, 1e-12)
        u_cur = 0.0
        for qi, bl, br, tr, tl, l_in, l_out in entries:
            if tb.tile_u:
                du_out = max(l_out, l_in) * u_per_meter
                du_in = min(l_out, l_in) * u_per_meter
            else:
                du_out = l_out / strip_outer_m
                du_in = l_in / strip_outer_m

            if miter_compensate and du_out > 1e-8 and abs(l_out - l_in) > 1e-5:
                inset = min(0.35 * du_out, max(0.0, 0.5 * (du_out - du_in)))
                if l_out >= l_in:
                    _put_uv(qi, bl, br, tr, tl, u_cur + inset, u_cur + du_out - inset, u_cur + du_out, u_cur)
                else:
                    _put_uv(qi, bl, br, tr, tl, u_cur, u_cur + du_out, u_cur + du_out - inset, u_cur + inset)
            else:
                _put_uv(qi, bl, br, tr, tl, u_cur, u_cur + du_out, u_cur + du_out, u_cur)
            u_cur += du_out

        total_len_m += 0.5 * (sum_bot + sum_top)
        max_u_span = max(max_u_span, u_cur)

        # Fallback for any branched quads inside this component
        for qi in comp:
            if face_uvs[qi] is None:
                q = quads[qi]
                l_m = 0.5 * (
                    float(np.linalg.norm(pts[q[1]] - pts[q[0]])) + float(np.linalg.norm(pts[q[2]] - pts[q[3]]))
                ) * meters_per_unit
                du = l_m * u_per_meter if tb.tile_u else 1.0
                _put_uv(qi, q[0], q[1], q[2], q[3], 0.0, du, du, 0.0)

    all_uv = np.vstack([u for u in face_uvs if u is not None])
    band_axis = 1 if tb.orientation == "horizontal" else 0
    v_min = float(all_uv[:, band_axis].min())
    v_max = float(all_uv[:, band_axis].max())
    v_bleed = max(max(0.0, tb.v0 - v_min), max(0.0, v_max - tb.v1))
    return {
        "face_uvs": face_uvs,
        "strips": strip_count,
        "strip_length_m": round(float(total_len_m), 5),
        "u_span": round(float(max_u_span), 5),
        "v_min": round(v_min, 6),
        "v_max": round(v_max, 6),
        "v_bleed": round(float(v_bleed), 8),
        "miter_compensated": bool(miter_compensate),
    }


def snap_frame_to_trim_band(
    obj,
    face_indices,
    band,
    texel_density_px_per_m: float = 512.0,
    tex_res: int = 2048,
    unit_scale: str | float = "meters",
    v_inset_px: float = 2.0,
    clean_corner_slivers: bool = True,
    miter_compensate: bool = True,
    flip_v: bool = False,
) -> dict:
    """Sliver-free mitered/chamfered frame cleanup + trim-band UV snap in Blender 5.2+.

    Eliminates inset/bevel corner sliver triangles (targeting 0.00% slivers and
    100% quads), syncs sharp edges with UV seams, and unwraps the frame's quad
    strips cleanly onto ``band`` with calibrated world-scale U tiling and 0.0 V-bleed.
    """
    import bmesh  # noqa: PLC0415

    tb = _coerce_band(band)
    me = obj.data
    if not me.uv_layers:
        me.uv_layers.new(name="UVMap")

    cleanup_stats = {
        "initial_slivers": 0,
        "initial_tris": 0,
        "slivers_removed": 0,
        "remaining_slivers": 0,
        "sliver_rate": 0.0,
        "quad_rate": 1.0,
        "ngon_count": 0,
        "total_faces": len(me.polygons),
    }

    topo_changed = False
    if clean_corner_slivers:
        bm = bmesh.new()
        bm.from_mesh(me)
        prev_n = len(bm.faces)
        cleanup_stats = _clean_frame_corner_slivers_bmesh(bm)
        topo_changed = (len(bm.faces) != prev_n) or (cleanup_stats["slivers_removed"] > 0)
        bm.to_mesh(me)
        bm.free()
        if len(me.polygons):
            me.polygons.foreach_set("use_smooth", [True] * len(me.polygons))
        me.update()

    uv_layer = me.uv_layers.active
    if face_indices is None or topo_changed:
        sel_faces = [p.index for p in me.polygons if p.loop_total == 4]
    else:
        sel_faces = [int(i) for i in face_indices if 0 <= int(i) < len(me.polygons) and me.polygons[int(i)].loop_total == 4]

    if not sel_faces:
        return {
            "band_name": tb.name,
            "faces_snapped": 0,
            "strips": 0,
            "strip_length_m": 0.0,
            "u_span": 0.0,
            "v_min": tb.v0,
            "v_max": tb.v1,
            "v_bleed": 0.0,
            "texel_density_px_per_m": float(texel_density_px_per_m),
            **cleanup_stats,
            "ok": False,
        }

    n_verts = len(me.vertices)
    verts = np.empty(n_verts * 3, dtype=np.float64)
    me.vertices.foreach_get("co", verts)
    verts = verts.reshape(-1, 3)
    mw3 = np.array(obj.matrix_world.to_3x3(), dtype=np.float64)
    verts_scaled = verts @ mw3.T

    quad_faces = [tuple(me.polygons[fi].vertices) for fi in sel_faces]
    rect = rectify_frame_quads_uvs(
        verts_scaled,
        quad_faces,
        tb,
        texel_density_px_per_m=texel_density_px_per_m,
        tex_res=tex_res,
        unit_scale=unit_scale,
        v_inset_px=v_inset_px,
        miter_compensate=miter_compensate,
        flip_v=flip_v,
    )

    all_uv = np.empty(len(me.loops) * 2, dtype=np.float64)
    uv_layer.data.foreach_get("uv", all_uv)
    all_uv = all_uv.reshape(-1, 2)
    for fi, q_uv in zip(sel_faces, rect["face_uvs"]):
        poly = me.polygons[fi]
        ls = poly.loop_start
        for k in range(4):
            all_uv[ls + k] = q_uv[k]
    uv_layer.data.foreach_set("uv", all_uv.ravel())
    me.update()

    ok = bool(
        rect["v_bleed"] <= 1e-7
        and len(sel_faces) > 0
        and cleanup_stats["remaining_slivers"] == 0
        and cleanup_stats["ngon_count"] == 0
    )
    return {
        "band_name": tb.name,
        "faces_snapped": len(sel_faces),
        "strips": rect["strips"],
        "strip_length_m": rect["strip_length_m"],
        "u_span": rect["u_span"],
        "v_min": rect["v_min"],
        "v_max": rect["v_max"],
        "v_bleed": rect["v_bleed"],
        "texel_density_px_per_m": float(texel_density_px_per_m),
        "miter_compensated": bool(miter_compensate),
        **cleanup_stats,
        "ok": ok,
    }


def _frame_loop_points_2d(
    width_m: float,
    height_m: float,
    corner_chamfer_m: float = 0.0,
) -> list[tuple[float, float]]:
    """Return CCW 2D closed perimeter points (X, Z) centered at (0, height_m/2)."""
    hw = 0.5 * float(width_m)
    hh = 0.5 * float(height_m)
    cz = hh
    ch = float(max(0.0, min(corner_chamfer_m, min(hw, hh) * 0.45)))
    if ch <= 1e-5:
        return [
            (-hw, cz - hh),
            (hw, cz - hh),
            (hw, cz + hh),
            (-hw, cz + hh),
        ]
    return [
        (-hw + ch, cz - hh),
        (hw - ch, cz - hh),
        (hw, cz - hh + ch),
        (hw, cz + hh - ch),
        (hw - ch, cz + hh),
        (-hw + ch, cz + hh),
        (-hw, cz + hh - ch),
        (-hw, cz - hh + ch),
    ]


def _miter_normals_2d(loop_pts: list[tuple[float, float]]) -> list[tuple[float, float]]:
    """Return outward-pointing miter offset vectors (length = 1 / cos(half_turn)) at each 2D vertex."""
    n = len(loop_pts)
    pts = [np.array(p, dtype=np.float64) for p in loop_pts]
    out_vecs: list[tuple[float, float]] = []
    for i in range(n):
        p_prev = pts[(i - 1) % n]
        p_cur = pts[i]
        p_next = pts[(i + 1) % n]
        e0 = p_cur - p_prev
        e1 = p_next - p_cur
        e0 /= max(float(np.linalg.norm(e0)), 1e-12)
        e1 /= max(float(np.linalg.norm(e1)), 1e-12)
        # CCW loop in (X, Z): outward normal to edge (dx, dz) is (dz, -dx)
        n0 = np.array([e0[1], -e0[0]], dtype=np.float64)
        n1 = np.array([e1[1], -e1[0]], dtype=np.float64)
        bis = n0 + n1
        blen = float(np.linalg.norm(bis))
        if blen <= 1e-9:
            mvec = n0
        else:
            bunit = bis / blen
            denom = max(0.35, float(np.dot(bunit, n0)))
            mvec = bunit / denom
        out_vecs.append((float(mvec[0]), float(mvec[1])))
    return out_vecs


def build_mitered_trim_frame(
    name: str,
    width_m: float = 1.6,
    height_m: float = 2.0,
    frame_width_m: float = 0.16,
    depth_m: float = 0.14,
    corner_chamfer_m: float = 0.0,
    primary_bevel_mm: float = 3.2,
    secondary_bevel_mm: float = 1.2,
    band=None,
    tex_res: int = 2048,
    texel_density_px_per_m: float = 512.0,
    z_base: float = 0.0,
):
    """Build a 100%-quad, 0.00%-sliver, 2-tier beveled mitered trim frame in Blender.

    Sweeps an 8-point chamfered cross-section profile around a rectangular or
    octagonal closed loop with exact analytic miter vectors:
      - Outer rim corners carry ``primary_bevel_mm`` light-catching chamfers
      - Inner opening corners carry ``secondary_bevel_mm`` recessed chamfers
      - 100% clean quads, 0 corner sliver triangles, 0 n-gons, 100% seam sync
      - Optionally snapped straight onto ``band`` via ``snap_frame_to_trim_band``.
    """
    import bmesh  # noqa: PLC0415
    import bpy  # noqa: PLC0415

    outer_loop = _frame_loop_points_2d(width_m, height_m, corner_chamfer_m=corner_chamfer_m)
    miters = _miter_normals_2d(outer_loop)

    fw = float(max(0.01, frame_width_m))
    hd = 0.5 * float(max(0.01, depth_m))
    bp = min(float(primary_bevel_mm) / 1000.0, fw * 0.25, hd * 0.35)
    bs = min(float(secondary_bevel_mm) / 1000.0, fw * 0.25, hd * 0.35)

    # Cross-section profile in (radial_inward_offset_r, depth_y):
    # r = 0 is outer boundary, r = fw is inner opening boundary; y = -hd front, +hd rear.
    profile = [
        (0.0, -hd + bp),      # 0: outer front-side bevel start
        (bp, -hd),            # 1: outer front face edge
        (fw - bs, -hd),       # 2: inner front face edge
        (fw, -hd + bs),       # 3: inner opening front bevel end
        (fw, hd - bs),        # 4: inner opening rear bevel start
        (fw - bs, hd),        # 5: inner rear face edge
        (bp, hd),             # 6: outer rear face edge
        (0.0, hd - bp),       # 7: outer rear-side bevel end
    ]

    bm = bmesh.new()
    rings = []
    for (px, pz), (mx, mz) in zip(outer_loop, miters):
        ring_verts = []
        for r_in, py in profile:
            vx = px - mx * r_in
            vz = (pz - mz * r_in) + float(z_base)
            ring_verts.append(bm.verts.new((vx, py, vz)))
        rings.append(ring_verts)

    n_st = len(rings)
    n_pr = len(profile)
    for i in range(n_st):
        r0 = rings[i]
        r1 = rings[(i + 1) % n_st]
        for j in range(n_pr):
            jn = (j + 1) % n_pr
            f = bm.faces.new((r0[j], r1[j], r1[jn], r0[jn]))
            f.smooth = True

    bmesh.ops.recalc_face_normals(bm, faces=list(bm.faces))
    bm.normal_update()
    for e in bm.edges:
        ang = e.calc_face_angle(0.0) if len(e.link_faces) == 2 else 0.0
        if ang >= math.radians(30.0):
            e.seam = True
            if ang >= math.radians(42.0):
                e.smooth = False
        else:
            e.smooth = True

    me = bpy.data.meshes.new(name)
    bm.to_mesh(me)
    bm.free()
    if len(me.polygons):
        me.polygons.foreach_set("use_smooth", [True] * len(me.polygons))
    me.uv_layers.new(name="UVMap")
    me.update()

    obj = bpy.data.objects.new(name, me)
    bpy.context.scene.collection.objects.link(obj)
    wn = obj.modifiers.new("WeightedNormal", "WEIGHTED_NORMAL")
    wn.mode = "FACE_AREA"
    wn.weight = 50
    wn.keep_sharp = True

    if band is not None:
        snap_frame_to_trim_band(
            obj,
            None,
            band,
            texel_density_px_per_m=texel_density_px_per_m,
            tex_res=tex_res,
            unit_scale="meters",
            clean_corner_slivers=False,
            miter_compensate=True,
        )
    return obj


# ---------------------------------------------------------------------------
# v2: Automatic Multi-Part Trim Band Mapper (`auto_assign_trim_bands`)
# ---------------------------------------------------------------------------

def _safe_get_band(spec: TrimSheetSpec, candidates: tuple[str, ...]) -> TrimBand:
    for cand in candidates:
        try:
            return spec.get_band(cand)
        except KeyError:
            continue
    return spec.bands[0]


def _infer_object_role_hint(obj_name: str, custom_hint: str | None = None, role_overrides: dict | None = None) -> str | None:
    if role_overrides:
        if obj_name in role_overrides:
            return str(role_overrides[obj_name])
        low_n = obj_name.lower()
        for k, v in role_overrides.items():
            if str(k).lower() in low_n:
                return str(v)
    if custom_hint:
        return str(custom_hint)

    low = obj_name.lower()
    rules = (
        (("hazard", "chevron", "bumper", "caution", "warning", "stencil", "stripe"), "hazard"),
        (("tread", "deck", "threshold", "floor_plate", "step_plate", "walkway"), "treadplate"),
        (("vent", "louver", "grille", "intake", "exhaust"), "vent"),
        (("gasket", "seal", "rubber", "boot", "cushion"), "gasket"),
        (("rail", "track", "slide", "piston", "rod", "lock_bar", "lockbar", "actuator", "shaft", "hydraulic"), "rail"),
        (("weld", "flange", "collar", "bracket", "lug", "hinge", "mount", "clamp", "boss"), "weld"),
        (("rivet", "bolt", "fastener", "trim_strip", "seam_strip", "bezel"), "rivet_row"),
    )
    for tokens, role in rules:
        if any(tok in low for tok in tokens):
            return role
    return None


def _project_panel_faces_to_band(
    verts_world: np.ndarray,
    poly_verts_list: list[tuple[int, ...]],
    band: TrimBand,
    texel_density_px_per_m: float,
    tex_res: int,
    meters_per_unit: float,
    v_inset_px: float = 2.0,
) -> tuple[list[np.ndarray], float]:
    """Project arbitrary planar/curved polygons onto ``band`` with world-scale U and zero V-bleed."""
    u_per_m = float(texel_density_px_per_m) / float(max(1, int(tex_res)))
    v0_s, v1_s = band.safe_v_bounds(tex_res=tex_res, inset_px=v_inset_px)
    v_span = max(v1_s - v0_s, 1e-6)

    # Compute overall group bounds in each cardinal projection plane for consistent tiling.
    face_uvs: list[np.ndarray] = []
    max_bleed = 0.0

    for vids in poly_verts_list:
        p = verts_world[np.asarray(vids, dtype=np.int64)]
        c = p.mean(axis=0)
        # Newell normal
        nxt = np.roll(p, -1, axis=0)
        nrm = np.cross(p - c, nxt - c).sum(axis=0)
        nlen = float(np.linalg.norm(nrm))
        if nlen > 1e-12:
            nrm = nrm / nlen
        else:
            nrm = np.array([0.0, -1.0, 0.0], dtype=np.float64)

        # Build clean tangent frame: U horizontal (along X/Y), V vertical (or along secondary axis)
        if abs(nrm[2]) > 0.72:
            # Horizontal deck / top / bottom face: U along world X, V along world Y
            u_ax = np.array([1.0, 0.0, 0.0], dtype=np.float64)
            v_ax = np.cross(nrm, u_ax)
            v_ax /= max(float(np.linalg.norm(v_ax)), 1e-12)
            u_ax = np.cross(v_ax, nrm)
            u_ax /= max(float(np.linalg.norm(u_ax)), 1e-12)
        else:
            # Vertical / angled wall face: V along world Z (up), U horizontal
            up = np.array([0.0, 0.0, 1.0], dtype=np.float64)
            u_ax = np.cross(up, nrm)
            ulen = float(np.linalg.norm(u_ax))
            if ulen <= 1e-8:
                u_ax = np.array([1.0, 0.0, 0.0], dtype=np.float64)
            else:
                u_ax /= ulen
            v_ax = np.cross(nrm, u_ax)
            v_ax /= max(float(np.linalg.norm(v_ax)), 1e-12)

        u_m = (p @ u_ax) * meters_per_unit
        v_m = (p @ v_ax) * meters_per_unit

        u_span_m = float(u_m.max() - u_m.min())
        v_span_m = float(v_m.max() - v_m.min())
        # Orient long axis along U when face is clearly elongated vertically on narrow vertical trim rails
        if v_span_m > u_span_m * 1.8 and u_span_m < 0.25:
            u_m, v_m = v_m, u_m
            u_span_m, v_span_m = v_span_m, u_span_m

        if band.tile_u:
            u_coord = u_m * u_per_m
        else:
            u_coord = (u_m - u_m.min()) / max(u_span_m, 1e-9)

        if v_span_m > 1e-9:
            v_norm = (v_m - v_m.min()) / v_span_m
            v_coord = v0_s + v_norm * v_span
        else:
            v_coord = np.full_like(v_m, 0.5 * (v0_s + v1_s))

        v_coord = np.clip(v_coord, v0_s, v1_s)
        if band.orientation == "horizontal":
            uv = np.stack([u_coord, v_coord], axis=1)
            bleed = max(max(0.0, band.v0 - float(v_coord.min())), max(0.0, float(v_coord.max()) - band.v1))
        else:
            uv = np.stack([v_coord, u_coord], axis=1)
            bleed = max(max(0.0, band.v0 - float(v_coord.min())), max(0.0, float(v_coord.max()) - band.v1))
        max_bleed = max(max_bleed, bleed)
        face_uvs.append(uv)

    return face_uvs, max_bleed


def auto_assign_trim_bands(
    obj,
    trim_spec,
    unit_scale: str | float = "meters",
    texel_density_px_per_m: float = 512.0,
    role_overrides: dict[str, str] | None = None,
    v_inset_px: float = 2.0,
    per_face_classify: bool = True,
) -> dict:
    """Automatically map an entire single- or multi-part Blender asset onto a ``TrimSheetSpec``.

    Classifies beveled strips, flat armor faces, recessed frames/grooves, vent faces,
    treadplate strips, rubber gaskets, welded flanges, brushed rails, and hazard
    decal strips onto matching horizontal bands with calibrated world-scale texel
    density and 0.0 V-bleed.

    Parameters
    ----------
    obj : bpy.types.Object or sequence[bpy.types.Object]
    trim_spec : TrimSheetSpec or dict
    unit_scale : str or float (default ``"meters"``)
    texel_density_px_per_m : float (default ``512.0`` px/m)
    role_overrides : optional dict mapping object name or substring -> band name/role
    v_inset_px : float inward gutter safety margin in pixels
    per_face_classify : bool, when True subdivides structural/armor meshes into
        bevel strips, recessed steps, perimeter frames, and flat panels automatically.
    """
    spec = trim_spec if isinstance(trim_spec, TrimSheetSpec) else TrimSheetSpec.from_dict(trim_spec)
    objs = list(obj) if isinstance(obj, (list, tuple)) else [obj]
    mesh_objs = [o for o in objs if o is not None and getattr(o, "type", "") == "MESH" and len(o.data.polygons) > 0]

    mm_per_unit = US.resolve_mm_per_unit(unit_scale=unit_scale)
    meters_per_unit = mm_per_unit / 1000.0
    tex_res = int(spec.tex_res)

    band_panel = _safe_get_band(spec, ("armor_bevel", "panel", "armor"))
    band_bevel = _safe_get_band(spec, ("brushed_rail", "chamfer_wide", "chamfer", "rail", "bevel", "weld_flange"))
    band_recess = _safe_get_band(spec, ("rubber_gasket", "groove_seam", "groove", "gasket", "rivet_row"))
    band_frame = _safe_get_band(spec, ("rivet_bolt_seam", "rivet_row", "weld_flange", "weld", "chamfer"))

    band_counts: dict[str, int] = {}
    per_object: dict[str, dict] = {}
    total_mapped = 0
    max_v_bleed = 0.0

    for o in mesh_objs:
        me = o.data
        if not me.uv_layers:
            me.uv_layers.new(name="UVMap")
        uv_layer = me.uv_layers.active

        n_verts = len(me.vertices)
        verts_local = np.empty(n_verts * 3, dtype=np.float64)
        me.vertices.foreach_get("co", verts_local)
        verts_local = verts_local.reshape(-1, 3)
        mw = np.array(o.matrix_world, dtype=np.float64)
        verts_world = verts_local @ mw[:3, :3].T + mw[:3, 3]

        n_polys = len(me.polygons)
        polys = [tuple(int(v) for v in p.vertices) for p in me.polygons]

        custom_hint = o.get("trim_band") or o.get("trim_role")
        obj_role = _infer_object_role_hint(o.name, custom_hint=custom_hint, role_overrides=role_overrides)

        # Group face indices by target TrimBand
        band_to_faces: dict[str, tuple[TrimBand, list[int]]] = {}

        def _add_face(tb: TrimBand, fi: int) -> None:
            if tb.name not in band_to_faces:
                band_to_faces[tb.name] = (tb, [])
            band_to_faces[tb.name][1].append(fi)

        if obj_role is not None:
            # Explicit semantic part (vent, treadplate, gasket, rail, hazard, weld, rivet, etc.)
            target_band = _safe_get_band(spec, (obj_role,))
            # Optionally still catch tiny physical chamfer strips on hardware parts unless hazard/tread/vent
            if per_face_classify and obj_role in ("weld", "rivet_row"):
                for fi, vids in enumerate(polys):
                    if len(vids) == 4:
                        p = verts_world[np.asarray(vids, dtype=np.int64)]
                        lens = [float(np.linalg.norm(p[(k + 1) % 4] - p[k])) * meters_per_unit for k in range(4)]
                        s0 = 0.5 * (lens[0] + lens[2])
                        s1 = 0.5 * (lens[1] + lens[3])
                        short_m, long_m = min(s0, s1), max(s0, s1)
                        if short_m <= 0.008 and long_m >= short_m * 3.0:
                            _add_face(band_bevel, fi)
                            continue
                    _add_face(target_band, fi)
            else:
                for fi in range(n_polys):
                    _add_face(target_band, fi)
        else:
            # Structural / armor / frame mesh: classify every face by geometry!
            # Precompute face normals & edge-to-face adjacency for bevel/recess detection.
            f_normals = np.zeros((n_polys, 3), dtype=np.float64)
            f_areas = np.zeros(n_polys, dtype=np.float64)
            edge_faces: dict[tuple[int, int], list[int]] = {}
            for fi, vids in enumerate(polys):
                p = verts_world[np.asarray(vids, dtype=np.int64)]
                c = p.mean(axis=0)
                nxt = np.roll(p, -1, axis=0)
                cr = np.cross(p - c, nxt - c).sum(axis=0)
                ln = float(np.linalg.norm(cr))
                f_areas[fi] = 0.5 * ln * (meters_per_unit ** 2)
                f_normals[fi] = cr / ln if ln > 1e-12 else np.array([0.0, 0.0, 1.0])
                m = len(vids)
                for k in range(m):
                    edge_faces.setdefault(_undirected(vids[k], vids[(k + 1) % m]), []).append(fi)

            for fi, vids in enumerate(polys):
                if len(vids) == 4:
                    p = verts_world[np.asarray(vids, dtype=np.int64)]
                    lens = [float(np.linalg.norm(p[(k + 1) % 4] - p[k])) * meters_per_unit for k in range(4)]
                    pair0 = 0.5 * (lens[0] + lens[2])
                    pair1 = 0.5 * (lens[1] + lens[3])
                    if pair0 <= pair1:
                        short_m, long_m, long_idxs = pair0, pair1, (1, 3)
                    else:
                        short_m, long_m, long_idxs = pair1, pair0, (0, 2)
                    aspect = long_m / max(short_m, 1e-9)

                    # Check normal turn across long edges to detect bevel strips accurately
                    flank_norms = []
                    for ei in long_idxs:
                        fids = edge_faces.get(_undirected(vids[ei], vids[(ei + 1) % 4]), [])
                        if len(fids) == 2:
                            other = fids[0] if fids[1] == fi else fids[1]
                            flank_norms.append(f_normals[other])
                    flank_turn = 0.0
                    if len(flank_norms) == 2:
                        dot_f = max(-1.0, min(1.0, float(np.dot(flank_norms[0], flank_norms[1]))))
                        flank_turn = math.degrees(math.acos(dot_f))

                    if short_m <= 0.018 and aspect >= 2.2 and flank_turn >= 25.0:
                        _add_face(band_bevel, fi)
                    elif short_m <= 0.045 and aspect >= 3.2 and abs(f_normals[fi][1]) < 0.35:
                        # Narrow recessed depth wall / groove / rabbet edge
                        _add_face(band_recess, fi)
                    elif short_m <= 0.16 and aspect >= 2.6:
                        # Elongated perimeter frame strip
                        _add_face(band_frame, fi)
                    else:
                        _add_face(band_panel, fi)
                else:
                    _add_face(band_panel, fi)

        # Write UVs for every assigned band on this object
        all_uv = np.empty(len(me.loops) * 2, dtype=np.float64)
        uv_layer.data.foreach_get("uv", all_uv)
        all_uv = all_uv.reshape(-1, 2)

        obj_bands: dict[str, int] = {}
        for bname, (tb, fids) in band_to_faces.items():
            # Use strip rectification for narrow trim bands / quad strips; calibrated planar projection for broad panels
            quad_fids = [fi for fi in fids if len(polys[fi]) == 4]
            non_quad_fids = [fi for fi in fids if len(polys[fi]) != 4]

            use_strip = (
                len(quad_fids) > 0
                and len(non_quad_fids) == 0
                and tb.material_role in ("bevel", "chamfer", "rail", "gasket", "groove", "rivet_row", "weld", "trim_edge")
            )
            if use_strip:
                q_verts = [polys[fi] for fi in quad_fids]
                rect = rectify_frame_quads_uvs(
                    verts_world,
                    q_verts,
                    tb,
                    texel_density_px_per_m=texel_density_px_per_m,
                    tex_res=tex_res,
                    unit_scale=unit_scale,
                    v_inset_px=v_inset_px,
                    miter_compensate=True,
                )
                for fi, q_uv in zip(quad_fids, rect["face_uvs"]):
                    poly = me.polygons[fi]
                    ls = poly.loop_start
                    for k in range(4):
                        all_uv[ls + k] = q_uv[k]
                max_v_bleed = max(max_v_bleed, float(rect["v_bleed"]))
            else:
                p_list = [polys[fi] for fi in fids]
                uvs_list, bleed = _project_panel_faces_to_band(
                    verts_world,
                    p_list,
                    tb,
                    texel_density_px_per_m=texel_density_px_per_m,
                    tex_res=tex_res,
                    meters_per_unit=meters_per_unit,
                    v_inset_px=v_inset_px,
                )
                for fi, f_uv in zip(fids, uvs_list):
                    poly = me.polygons[fi]
                    ls = poly.loop_start
                    for k in range(poly.loop_total):
                        all_uv[ls + k] = f_uv[k]
                max_v_bleed = max(max_v_bleed, float(bleed))

            obj_bands[bname] = len(fids)
            band_counts[bname] = band_counts.get(bname, 0) + len(fids)
            total_mapped += len(fids)

        uv_layer.data.foreach_set("uv", all_uv.ravel())
        me.update()
        per_object[o.name] = {
            "role_hint": obj_role,
            "faces_mapped": n_polys,
            "bands": obj_bands,
        }

    return {
        "ok": bool(total_mapped > 0 and max_v_bleed <= 1e-7),
        "sheet_name": spec.name,
        "objects_processed": len(mesh_objs),
        "faces_mapped": int(total_mapped),
        "band_assignments": band_counts,
        "per_object": per_object,
        "max_v_bleed": round(float(max_v_bleed), 8),
        "texel_density_px_per_m": float(texel_density_px_per_m),
        "unit_scale": str(unit_scale),
    }


# ---------------------------------------------------------------------------
# v3: AAA Dual-UV Trim + 3D Mesh Grounding Pipeline (UV0 Trim + UV1 Grounding)
# ---------------------------------------------------------------------------

def _write_rgb_png_linear(path: str, img: np.ndarray) -> str:
    """Write a linear float32 [0,1] or uint8 RGB/RGBA/Gray image to PNG without view-transform distortion."""
    arr = np.asarray(img)
    if arr.dtype != np.uint8:
        f = arr.astype(np.float32)
        if f.size and float(np.nanmax(f)) <= 1.001:
            f = f * np.float32(255.0)
        arr = np.clip(np.rint(f), 0, 255).astype(np.uint8)

    abs_path = os.path.abspath(path)
    os.makedirs(os.path.dirname(abs_path), exist_ok=True)
    try:
        from PIL import Image  # type: ignore  # noqa: PLC0415

        Image.fromarray(arr).save(abs_path, format="PNG", compress_level=1)
        return abs_path
    except Exception:
        pass

    if arr.ndim == 2:
        h, w = arr.shape
        color_type = 0
        raw_rows = arr
    elif arr.ndim == 3 and arr.shape[2] == 3:
        h, w, _ = arr.shape
        color_type = 2
        raw_rows = arr.reshape(h, w * 3)
    elif arr.ndim == 3 and arr.shape[2] == 4:
        h, w, _ = arr.shape
        color_type = 6
        raw_rows = arr.reshape(h, w * 4)
    else:
        raise ValueError(f"Unsupported PNG array shape: {arr.shape}")

    def _chunk(ctype: bytes, data: bytes) -> bytes:
        return struct.pack(">I", len(data)) + ctype + data + struct.pack(">I", zlib.crc32(ctype + data) & 0xFFFFFFFF)

    filtered = np.concatenate([np.zeros((h, 1), dtype=np.uint8), np.ascontiguousarray(raw_rows)], axis=1)
    compressed = zlib.compress(filtered.tobytes(), level=3)
    ihdr = struct.pack(">IIBBBBB", w, h, 8, color_type, 0, 0, 0)
    payload = b"\x89PNG\r\n\x1a\n" + _chunk(b"IHDR", ihdr) + _chunk(b"IDAT", compressed) + _chunk(b"IEND", b"")
    with open(abs_path, "wb") as fh:
        fh.write(payload)
    return abs_path


def _value_noise_2d(shape: tuple[int, int], grid_y: int, grid_x: int, seed: int) -> np.ndarray:
    """Fast pure-NumPy tileable 2D value noise in [0, 1] (float32)."""
    h, w = int(shape[0]), int(shape[1])
    gy = max(2, min(int(grid_y), h))
    gx = max(2, min(int(grid_x), w))
    rng = np.random.default_rng(int(seed) & 0xFFFFFFFF)
    grid = rng.random((gy, gx), dtype=np.float32)

    y = np.linspace(0.0, float(gy), h, endpoint=False, dtype=np.float32)
    x = np.linspace(0.0, float(gx), w, endpoint=False, dtype=np.float32)
    y0 = np.floor(y).astype(np.int32) % gy
    x0 = np.floor(x).astype(np.int32) % gx
    y1 = (y0 + 1) % gy
    x1 = (x0 + 1) % gx
    wy = y - np.floor(y)
    wx = x - np.floor(x)
    wy = wy * wy * (np.float32(3.0) - np.float32(2.0) * wy)
    wx = wx * wx * (np.float32(3.0) - np.float32(2.0) * wx)

    tmp0 = grid[:, x0]
    tmp = tmp0 + (grid[:, x1] - tmp0) * wx[None, :]
    out = tmp[y0, :] + (tmp[y1, :] - tmp[y0, :]) * wy[:, None]
    return np.clip(out, 0.0, 1.0).astype(np.float32, copy=False)


def _dilate_uv_gutters(rgb: np.ndarray, cov: np.ndarray, iterations: int = 4) -> np.ndarray:
    """Dilate covered UV island border pixels outward into empty gutters so bilinear sampling never bleeds black."""
    out = rgb.copy()
    mask = cov.copy()
    for _ in range(max(0, int(iterations))):
        if np.all(mask):
            break
        acc = np.zeros_like(out, dtype=np.float32)
        cnt = np.zeros(mask.shape, dtype=np.float32)
        for dy, dx in ((-1, 0), (1, 0), (0, -1), (0, 1), (-1, -1), (-1, 1), (1, -1), (1, 1)):
            m_pad = np.pad(mask, ((1, 1), (1, 1)), mode="constant", constant_values=False)
            c_pad = np.pad(out, ((1, 1), (1, 1), (0, 0)), mode="edge")
            sy = slice(1 + dy, 1 + dy + mask.shape[0])
            sx = slice(1 + dx, 1 + dx + mask.shape[1])
            nm = m_pad[sy, sx]
            w = np.float32(1.0 if (dy == 0 or dx == 0) else 0.7)
            acc += c_pad[sy, sx] * (nm.astype(np.float32) * w)[..., None]
            cnt += nm.astype(np.float32) * w
        fill = (~mask) & (cnt > 0.0)
        if not np.any(fill):
            break
        out[fill] = acc[fill] / cnt[fill, None]
        mask[fill] = True
    return out


def _compute_grounding_stats(rgb: np.ndarray, cov: np.ndarray | None = None) -> dict:
    """Compute diagnostic statistics for a 3-channel RGB grounding mask (R=AO, G=Curvature, B=Grime)."""
    arr = np.asarray(rgb, dtype=np.float32)
    if cov is not None and np.any(cov):
        r = arr[..., 0][cov]
        g = arr[..., 1][cov]
        b = arr[..., 2][cov]
        coverage = float(np.mean(cov))
    else:
        r = arr[..., 0].ravel()
        g = arr[..., 1].ravel()
        b = arr[..., 2].ravel()
        coverage = 1.0

    ao_std = float(np.std(r)) if r.size else 0.0
    curv_std = float(np.std(g)) if g.size else 0.0
    grime_std = float(np.std(b)) if b.size else 0.0
    edge_share = float(np.mean(g > 0.65)) if g.size else 0.0
    flat_share = float(np.mean(np.abs(g - 0.50) <= 0.08)) if g.size else 0.0
    return {
        "coverage": round(coverage, 4),
        "ao_min": round(float(np.min(r)) if r.size else 1.0, 4),
        "ao_mean": round(float(np.mean(r)) if r.size else 1.0, 4),
        "ao_std": round(ao_std, 5),
        "curvature_mean": round(float(np.mean(g)) if g.size else 0.5, 4),
        "curvature_p95": round(float(np.percentile(g, 95)) if g.size else 0.5, 4),
        "curvature_max": round(float(np.max(g)) if g.size else 0.5, 4),
        "curvature_std": round(curv_std, 5),
        "curvature_edge_share": round(edge_share, 5),
        "curvature_flat_share": round(flat_share, 5),
        "grime_mean": round(float(np.mean(b)) if b.size else 0.0, 4),
        "grime_max": round(float(np.max(b)) if b.size else 0.0, 4),
        "grime_std": round(grime_std, 5),
        "non_trivial_channels": bool(ao_std > 0.015 and curv_std > 0.015 and grime_std > 0.015),
    }


def synthesize_grounding_mask_from_geometry(
    verts,
    faces: list[tuple[int, ...]],
    uv1_face_uvs: list[np.ndarray],
    res: int = 512,
    unit_scale: str | float = "meters",
    ao_radius_m: float = 0.24,
    curvature_sharp_deg: float = 28.0,
    grime_height_frac: float = 0.28,
    edge_band_px: float = 2.6,
    seed: int = 42,
) -> dict:
    """Pure-NumPy 3D Mesh Grounding Mask synthesizer into UV1 (R=AO, G=Edge Curvature, B=Gravity Grime).

    Fast & unit-testable even without Cycles/Blender, and also serves as the analytical
    fallback for ``bake_trim_grounding_mask``:
      - **R (3D Mesh AO)**: Concave crease darkening + real hemisphere proximity contact AO
        where bolts, bars, frames, vents, and portholes meet adjacent panels.
      - **G (3D Edge Curvature)**: Strictly localizes sharp convex 3D edge highlights (> 0.65)
        along actual 3D convex mesh edges (dihedral >= ``curvature_sharp_deg``), keeping flat
        panel interiors cleanly neutral (~0.50).
      - **B (World-Z Gravity Grime & Drips)**: Bottom kickplate contact dirt gradient +
        downward streak modulation + concave overhang/crevice accumulation.
    """
    size = max(32, int(res))
    pts_raw = np.asarray(verts, dtype=np.float64).reshape(-1, 3)
    n_verts = len(pts_raw)
    n_faces = len(faces)
    if n_verts == 0 or n_faces == 0:
        empty = np.zeros((size, size, 3), dtype=np.float32)
        empty[..., 0] = 1.0
        empty[..., 1] = 0.5
        return {
            "ok": False,
            "res": size,
            "mask": empty,
            "ao": empty[..., 0],
            "curvature": empty[..., 1],
            "grime": empty[..., 2],
            "coverage": 0.0,
            "stats": _compute_grounding_stats(empty, None),
        }

    mm_per_unit = US.resolve_mm_per_unit(unit_scale=unit_scale)
    meters_per_unit = mm_per_unit / 1000.0
    pts = pts_raw * meters_per_unit

    # 1. Face normals, centroids, areas, and edge adjacency
    f_normals = np.zeros((n_faces, 3), dtype=np.float64)
    f_centers = np.zeros((n_faces, 3), dtype=np.float64)
    f_areas = np.zeros(n_faces, dtype=np.float64)
    v_normals = np.zeros((n_verts, 3), dtype=np.float64)
    edge_to_faces: dict[tuple[int, int], list[int]] = {}

    poly_list = [tuple(int(v) for v in f) for f in faces]
    for fi, vids in enumerate(poly_list):
        m = len(vids)
        if m < 3:
            continue
        p = pts[np.asarray(vids, dtype=np.int64)]
        c = p.mean(axis=0)
        nxt = np.roll(p, -1, axis=0)
        cr = np.cross(p - c, nxt - c).sum(axis=0)
        ln = float(np.linalg.norm(cr))
        area = 0.5 * ln
        nrm = (cr / ln) if ln > 1e-12 else np.array([0.0, 0.0, 1.0], dtype=np.float64)
        f_normals[fi] = nrm
        f_centers[fi] = c
        f_areas[fi] = area
        for v in vids:
            v_normals[v] += nrm * max(area, 1e-9)
        for k in range(m):
            edge_to_faces.setdefault(_undirected(vids[k], vids[(k + 1) % m]), []).append(fi)

    vn_lens = np.linalg.norm(v_normals, axis=1, keepdims=True)
    v_normals = np.where(vn_lens > 1e-12, v_normals / np.maximum(vn_lens, 1e-12), np.array([0.0, 0.0, 1.0]))

    # 2. Signed dihedral angles -> convex 3D edge sharpness & concave crevice AO
    edge_convex: dict[tuple[int, int], float] = {}
    edge_concave: dict[tuple[int, int], float] = {}
    sharp_thr = float(max(8.0, curvature_sharp_deg))
    v_ao = np.ones(n_verts, dtype=np.float64)

    for ek, fids in edge_to_faces.items():
        if len(fids) == 2:
            fa, fb = fids
            dot_n = max(-1.0, min(1.0, float(np.dot(f_normals[fa], f_normals[fb]))))
            ang_deg = math.degrees(math.acos(dot_n))
            if ang_deg < 10.0:
                continue
            # Convexity test: if fb's centroid lies behind fa's tangent plane -> convex edge
            d_ab = f_centers[fb] - f_centers[fa]
            sign_val = float(np.dot(d_ab, f_normals[fa]))
            if sign_val <= 1e-9:
                if ang_deg >= sharp_thr:
                    strength = min(1.0, max(0.38, (ang_deg - sharp_thr * 0.55) / max(90.0 - sharp_thr * 0.55, 10.0)))
                    edge_convex[ek] = strength
            else:
                conc = min(1.0, max(0.0, (ang_deg - 10.0) / 80.0))
                edge_concave[ek] = conc
                a, b = ek
                v_ao[a] *= (1.0 - 0.36 * conc)
                v_ao[b] *= (1.0 - 0.36 * conc)

    # 3. Build dense surface occluder sample points (including 3x3 subsamples on large faces so big slabs cast real contact AO)
    occ_pts_list: list[np.ndarray] = []
    occ_nrm_list: list[np.ndarray] = []
    occ_area_list: list[float] = []
    for fi, vids in enumerate(poly_list):
        area = float(f_areas[fi])
        if area <= 1e-10:
            continue
        nrm = f_normals[fi]
        if len(vids) == 4 and area > 0.04:
            p0, p1, p2, p3 = pts[vids[0]], pts[vids[1]], pts[vids[2]], pts[vids[3]]
            sub_a = area / 9.0
            for su in (0.17, 0.50, 0.83):
                for sv in (0.17, 0.50, 0.83):
                    pt = (1.0 - su) * (1.0 - sv) * p0 + su * (1.0 - sv) * p1 + su * sv * p2 + (1.0 - su) * sv * p3
                    occ_pts_list.append(pt)
                    occ_nrm_list.append(nrm)
                    occ_area_list.append(sub_a)
        else:
            occ_pts_list.append(f_centers[fi])
            occ_nrm_list.append(nrm)
            occ_area_list.append(area)

    if occ_pts_list:
        occ_pts_all = np.asarray(occ_pts_list, dtype=np.float32)
        occ_nrm_all = np.asarray(occ_nrm_list, dtype=np.float32)
        occ_area_all = np.asarray(occ_area_list, dtype=np.float32)
        max_occ = 360
        if len(occ_pts_all) > max_occ:
            rng_occ = np.random.default_rng(int(seed) + 701)
            probs = occ_area_all / max(float(occ_area_all.sum()), 1e-12)
            sel = rng_occ.choice(len(occ_pts_all), size=max_occ, replace=False, p=probs)
            area_scale = float(occ_area_all.sum()) / max(float(occ_area_all[sel].sum()), 1e-12)
            occ_pts = occ_pts_all[sel]
            occ_nrm = occ_nrm_all[sel]
            occ_area = occ_area_all[sel] * np.float32(area_scale)
        else:
            occ_pts = occ_pts_all
            occ_nrm = occ_nrm_all
            occ_area = occ_area_all
    else:
        occ_pts = np.zeros((0, 3), dtype=np.float32)
        occ_nrm = np.zeros((0, 3), dtype=np.float32)
        occ_area = np.zeros((0,), dtype=np.float32)

    z_vals = pts[:, 2]
    z_min = float(z_vals.min())
    z_max = float(z_vals.max())
    z_span = max(z_max - z_min, 1e-4)
    gf = float(np.clip(grime_height_frac, 0.05, 0.90))

    # 4. Vectorized barycentric UV1 rasterization (capturing world pos, world normal, crease AO, and razor-sharp 3D edge curvature)
    img_r = np.ones((size, size), dtype=np.float32)
    img_g = np.full((size, size), 0.50, dtype=np.float32)
    img_b = np.zeros((size, size), dtype=np.float32)
    px_pos_map = np.zeros((size, size, 3), dtype=np.float32)
    px_nrm_map = np.zeros((size, size, 3), dtype=np.float32)
    cov = np.zeros((size, size), dtype=bool)

    sigma_edge = max(float(edge_band_px) * 0.55, 0.65)
    inv_2sig2 = np.float32(1.0 / (2.0 * sigma_edge * sigma_edge))
    sigma_conc = max(float(edge_band_px) * 1.15, 1.25)
    inv_2conc2 = np.float32(1.0 / (2.0 * sigma_conc * sigma_conc))

    def _pt_seg_dist2(px: np.ndarray, py: np.ndarray, ax: float, ay: float, bx: float, by: float) -> np.ndarray:
        vx, vy = bx - ax, by - ay
        l2 = vx * vx + vy * vy
        if l2 <= 1e-10:
            return (px - ax) ** 2 + (py - ay) ** 2
        t = np.clip(((px - ax) * vx + (py - ay) * vy) / np.float32(l2), 0.0, 1.0)
        dx = px - (np.float32(ax) + t * np.float32(vx))
        dy = py - (np.float32(ay) + t * np.float32(vy))
        return dx * dx + dy * dy

    for fi, vids in enumerate(poly_list):
        m = len(vids)
        if m < 3 or fi >= len(uv1_face_uvs) or uv1_face_uvs[fi] is None:
            continue
        f_uv = np.asarray(uv1_face_uvs[fi], dtype=np.float64)
        if f_uv.shape[0] != m:
            continue

        # Convert UV [0, 1] -> pixel center coords (x in [0..size], y=0 top -> v=1)
        px_poly = f_uv[:, 0] * float(size)
        py_poly = (1.0 - f_uv[:, 1]) * float(size)
        fn_f32 = f_normals[fi].astype(np.float32)

        # Fan-triangulate polygon (v0, vk, v{k+1}); only original polygon boundary edges carry 3D edge curvature!
        for k in range(1, m - 1):
            i0, i1, i2 = 0, k, k + 1
            v0, v1, v2 = vids[i0], vids[i1], vids[i2]
            x0, y0 = float(px_poly[i0]), float(py_poly[i0])
            x1, y1 = float(px_poly[i1]), float(py_poly[i1])
            x2, y2 = float(px_poly[i2]), float(py_poly[i2])

            denom = (y1 - y2) * (x0 - x2) + (x2 - x1) * (y0 - y2)
            if abs(denom) < 1e-7:
                continue

            bx0 = max(0, int(math.floor(min(x0, x1, x2))))
            bx1 = min(size, int(math.ceil(max(x0, x1, x2))) + 1)
            by0 = max(0, int(math.floor(min(y0, y1, y2))))
            by1 = min(size, int(math.ceil(max(y0, y1, y2))) + 1)
            if bx0 >= bx1 or by0 >= by1:
                continue

            xs = np.arange(bx0, bx1, dtype=np.float32) + np.float32(0.5)
            ys = np.arange(by0, by1, dtype=np.float32) + np.float32(0.5)
            gx, gy = np.meshgrid(xs, ys)

            inv_d = np.float32(1.0 / denom)
            w0 = ((np.float32(y1 - y2) * (gx - np.float32(x2))) + (np.float32(x2 - x1) * (gy - np.float32(y2)))) * inv_d
            w1 = ((np.float32(y2 - y0) * (gx - np.float32(x2))) + (np.float32(x0 - x2) * (gy - np.float32(y2)))) * inv_d
            w2 = np.float32(1.0) - w0 - w1
            inside = (w0 >= -1e-4) & (w1 >= -1e-4) & (w2 >= -1e-4)
            if not np.any(inside):
                continue

            tri_edges = (
                (k == 1, _undirected(v0, v1), x0, y0, x1, y1),
                (True, _undirected(v1, v2), x1, y1, x2, y2),
                (k == m - 2, _undirected(v2, v0), x2, y2, x0, y0),
            )

            px_in = gx[inside]
            py_in = gy[inside]
            w0_in = np.clip(w0[inside], 0.0, 1.0)
            w1_in = np.clip(w1[inside], 0.0, 1.0)
            w2_in = np.clip(w2[inside], 0.0, 1.0)
            wsum = np.maximum(w0_in + w1_in + w2_in, np.float32(1e-6))
            w0_in /= wsum
            w1_in /= wsum
            w2_in /= wsum

            p0_3d = pts[v0].astype(np.float32)
            p1_3d = pts[v1].astype(np.float32)
            p2_3d = pts[v2].astype(np.float32)
            world_p = w0_in[:, None] * p0_3d[None, :] + w1_in[:, None] * p1_3d[None, :] + w2_in[:, None] * p2_3d[None, :]

            ao_val = (
                w0_in * np.float32(v_ao[v0])
                + w1_in * np.float32(v_ao[v1])
                + w2_in * np.float32(v_ao[v2])
            )
            curv_boost = np.zeros_like(ao_val)
            conc_boost = np.zeros_like(ao_val)

            for is_bnd, ek, eax, eay, ebx, eby in tri_edges:
                if not is_bnd:
                    continue
                ec = edge_convex.get(ek, 0.0)
                if ec > 0.0:
                    d2_e = _pt_seg_dist2(px_in, py_in, eax, eay, ebx, eby)
                    curv_boost = np.maximum(curv_boost, np.float32(ec) * np.exp(-d2_e * inv_2sig2))
                cc = edge_concave.get(ek, 0.0)
                if cc > 0.0:
                    d2_e = _pt_seg_dist2(px_in, py_in, eax, eay, ebx, eby)
                    conc_boost = np.maximum(conc_boost, np.float32(cc) * np.exp(-d2_e * inv_2conc2))

            ao_final = np.clip(ao_val * (np.float32(1.0) - np.float32(0.55) * conc_boost), 0.05, 1.0)
            curv_final = np.clip(
                np.float32(0.50) + np.float32(0.48) * curv_boost - np.float32(0.28) * conc_boost,
                0.0,
                1.0,
            )

            sub_cov = cov[by0:by1, bx0:bx1]
            sub_r = img_r[by0:by1, bx0:bx1]
            sub_g = img_g[by0:by1, bx0:bx1]
            sub_p = px_pos_map[by0:by1, bx0:bx1]
            sub_n = px_nrm_map[by0:by1, bx0:bx1]
            sub_cov[inside] = True
            sub_r[inside] = ao_final
            sub_g[inside] = curv_final
            sub_p[inside] = world_p
            sub_n[inside] = fn_f32

    # 5. Fast pixel-space 3D hemisphere contact AO (captures bolt/bar/frame contact shadows even on 1-quad panels!)
    if len(occ_pts) > 0 and np.any(cov):
        step = max(1, int(math.ceil(size / 96.0)))
        sub_cov_g = cov[::step, ::step]
        sy_idx, sx_idx = np.where(sub_cov_g)
        if len(sy_idx) > 0:
            gp = px_pos_map[::step, ::step][sy_idx, sx_idx]
            gn = px_nrm_map[::step, ::step][sy_idx, sx_idx]
            rad = np.float32(max(float(ao_radius_m), 1e-3))
            rad2 = rad * rad
            occ_acc = np.zeros(len(sy_idx), dtype=np.float32)
            chunk = 512
            for s0 in range(0, len(sy_idx), chunk):
                s1 = min(len(sy_idx), s0 + chunk)
                vp = gp[s0:s1]
                vn = gn[s0:s1]
                diff = occ_pts[None, :, :] - vp[:, None, :]
                d2 = np.sum(diff * diff, axis=2)
                in_r = (d2 > np.float32(1e-5)) & (d2 < rad2)
                if not np.any(in_r):
                    continue
                d = np.sqrt(np.maximum(d2, np.float32(1e-8)))
                inv_d = np.float32(1.0) / d
                cos_v = np.sum(diff * vn[:, None, :], axis=2) * inv_d
                # Occluder lies in front of the pixel normal (positive hemisphere contact/overhang)
                vis = in_r & (cos_v > np.float32(0.05))
                falloff = np.maximum(np.float32(0.0), np.float32(1.0) - d / rad)
                solid = np.where(
                    vis,
                    np.maximum(np.float32(0.0), cos_v)
                    * (falloff * falloff)
                    * (occ_area[None, :] / (d2 + occ_area[None, :] * np.float32(0.45) + np.float32(1e-4))),
                    np.float32(0.0),
                )
                occ_acc[s0:s1] = np.sum(solid, axis=1)

            prox_sub = np.ones(sub_cov_g.shape, dtype=np.float32)
            prox_sub[sy_idx, sx_idx] = np.clip(np.float32(1.0) / (np.float32(1.0) + np.float32(1.85) * occ_acc), 0.08, 1.0)
            # Upsample cleanly back to full (size, size)
            if step == 1:
                prox_full = prox_sub
            else:
                sh, sw = prox_sub.shape
                yi = np.clip(np.arange(size) // step, 0, sh - 1)
                xi = np.clip(np.arange(size) // step, 0, sw - 1)
                prox_full = prox_sub[yi[:, None], xi[None, :]]
            img_r = np.where(cov, np.clip(img_r * prox_full, 0.06, 1.0), np.float32(1.0))

    # 6. Exact pixel-world-Z Gravity Grime & Drip Mask (B) + vertically stretched drip streak modulation
    z_norm_px = np.clip((px_pos_map[..., 2] - np.float32(z_min)) / np.float32(z_span), 0.0, 1.0)
    kick_px = np.clip(np.float32(1.0) - z_norm_px / np.float32(gf), 0.0, 1.0) ** np.float32(1.35)
    crev_px = np.clip(np.float32(1.0) - img_r, 0.0, 1.0) * np.float32(0.65)
    over_px = np.clip(-px_nrm_map[..., 2], 0.0, 1.0) * np.float32(0.32) * (np.float32(1.0) - np.float32(0.45) * z_norm_px)
    streak_n = (
        np.float32(0.60) * _value_noise_2d((size, size), grid_y=10, grid_x=48, seed=int(seed) + 311)
        + np.float32(0.40) * _value_noise_2d((size, size), grid_y=28, grid_x=112, seed=int(seed) + 523)
    )
    raw_b = np.clip(np.float32(0.84) * kick_px + crev_px + over_px, 0.0, 1.0)
    img_b = np.where(cov, np.clip(raw_b * (np.float32(0.65) + np.float32(0.62) * streak_n), 0.0, 1.0), np.float32(0.0))

    rgb = np.stack([img_r, img_g, img_b], axis=-1).astype(np.float32, copy=False)
    rgb = _dilate_uv_gutters(rgb, cov, iterations=4)
    stats = _compute_grounding_stats(rgb, cov)
    return {
        "ok": bool(stats["coverage"] > 0.0),
        "res": size,
        "mask": rgb,
        "ao": rgb[..., 0],
        "curvature": rgb[..., 1],
        "grime": rgb[..., 2],
        "coverage": stats["coverage"],
        "stats": stats,
    }


def _pack_rectangles_shelf(
    sizes: list[tuple[float, float]],
    margin: float,
) -> tuple[list[tuple[float, float]], float]:
    """Pack rectangles `(w_i, h_i)` cleanly into `[0, 1] x [0, 1]` with guaranteed non-overlapping shelf layout.

    Uses binary search over global scale factor ``S`` so relative metric island scale is
    100% preserved across all objects and zero islands overlap or leave `[0, 1]^2`.
    """
    n = len(sizes)
    if n == 0:
        return [], 0.0

    # Clamp effective margin gracefully only if island count is huge so packing ALWAYS fits inside [0, 1]^2
    grid_side = max(1.0, math.sqrt(float(n)))
    eff_margin = min(max(float(margin), 0.001), 0.36 / (grid_side + 1.0))

    # Sort tallest-first for tight shelf packing
    order = sorted(range(n), key=lambda i: (-sizes[i][1], -sizes[i][0]))

    def _try_pack(scale: float) -> list[tuple[float, float]] | None:
        placed: list[tuple[float, float] | None] = [None] * n
        x = eff_margin
        y = eff_margin
        shelf_h = 0.0
        for idx in order:
            w = max(sizes[idx][0] * scale, 1e-5)
            h = max(sizes[idx][1] * scale, 1e-5)
            if w + 2.0 * eff_margin > 1.0 or h + 2.0 * eff_margin > 1.0:
                return None
            if x + w + eff_margin > 1.0:
                x = eff_margin
                y += shelf_h + eff_margin
                shelf_h = 0.0
            if y + h + eff_margin > 1.0:
                return None
            placed[idx] = (x, y)
            x += w + eff_margin
            if h > shelf_h:
                shelf_h = h
        return [p for p in placed if p is not None]

    # Compute sensible upper bound from total area & max dimension
    total_area = sum(max(w * h, 1e-9) for w, h in sizes)
    max_dim = max(max(w, h) for w, h in sizes)
    avail = max(0.05, 1.0 - 2.0 * eff_margin)
    s_hi = min(avail / max(max_dim, 1e-9), math.sqrt(avail * avail / max(total_area, 1e-9)) * 1.15)
    s_lo = 1e-6

    best_pos = _try_pack(s_lo)
    best_s = s_lo
    if _try_pack(s_hi) is not None:
        best_s = s_hi
        best_pos = _try_pack(s_hi)
    else:
        for _ in range(28):
            mid = 0.5 * (s_lo + s_hi)
            res = _try_pack(mid)
            if res is not None:
                best_s = mid
                best_pos = res
                s_lo = mid
            else:
                s_hi = mid

    if best_pos is None:
        # Degenerate fallback: uniform grid
        cols = max(1, int(math.ceil(math.sqrt(n))))
        rows = max(1, int(math.ceil(n / float(cols))))
        cw = (1.0 - (cols + 1) * eff_margin) / cols
        ch = (1.0 - (rows + 1) * eff_margin) / rows
        best_s = min(cw, ch) / max(max_dim, 1e-6)
        best_pos = [
            (eff_margin + (i % cols) * (cw + eff_margin), eff_margin + (i // cols) * (ch + eff_margin))
            for i in range(n)
        ]

    return best_pos, best_s


def build_uv1_grounding_layout(
    objs,
    uv_name: str = "UV_Ground",
    island_margin: float = 0.025,
    angle_limit_deg: float = 48.0,
) -> dict:
    """Create a clean, non-overlapping UV1 layout (``UV_Ground``) across mesh(es) while preserving UV0 untouched.

    Never modifies UV0 (``UVMap`` trim atlas) coordinates and keeps UV0 as the active &
    active-render UV layer on every mesh. Clusters faces across all supplied objects into
    low-distortion dihedral islands, projects each island into world-metric tangent space
    (V aligned to world +Z on vertical walls for clean gravity drips), and packs all islands
    non-overlapping into ``[0, 1] x [0, 1]`` with guaranteed ``island_margin`` gutters.
    """
    obj_list = list(objs) if isinstance(objs, (list, tuple)) else [objs]
    mesh_objs = [o for o in obj_list if o is not None and getattr(o, "type", "") == "MESH" and len(o.data.polygons) > 0]
    if not mesh_objs:
        return {
            "ok": False,
            "uv_name": str(uv_name),
            "objects_processed": 0,
            "island_count": 0,
            "island_margin": float(island_margin),
            "uv_bounds": [0.0, 0.0, 0.0, 0.0],
            "packing_efficiency": 0.0,
            "uv0_preserved": True,
        }

    cos_lim = math.cos(math.radians(float(np.clip(angle_limit_deg, 10.0, 85.0))))
    cos_spread = math.cos(math.radians(min(72.0, float(angle_limit_deg) + 18.0)))

    # Each island entry: (obj_idx, face_indices, local_uvs_list, bbox_w, bbox_h)
    islands: list[tuple[int, list[int], list[np.ndarray], float, float]] = []
    mesh_records = []

    for obj_idx, o in enumerate(mesh_objs):
        me = o.data
        # Ensure UV0 exists before creating UV1 so UV0 trim coordinates are never displaced!
        if not me.uv_layers:
            me.uv_layers.new(name="UVMap")
        orig_active_name = me.uv_layers.active.name if me.uv_layers.active else me.uv_layers[0].name
        orig_render_name = next((u.name for u in me.uv_layers if u.active_render), me.uv_layers[0].name)

        n_verts = len(me.vertices)
        verts_l = np.empty(n_verts * 3, dtype=np.float64)
        me.vertices.foreach_get("co", verts_l)
        verts_l = verts_l.reshape(-1, 3)
        mw = np.array(o.matrix_world, dtype=np.float64)
        verts_w = verts_l @ mw[:3, :3].T + mw[:3, 3]

        n_polys = len(me.polygons)
        polys = [tuple(int(v) for v in p.vertices) for p in me.polygons]
        f_normals = np.zeros((n_polys, 3), dtype=np.float64)
        f_areas = np.zeros(n_polys, dtype=np.float64)
        edge_to_f: dict[tuple[int, int], list[int]] = {}
        seam_edges: set[tuple[int, int]] = set()
        for e in me.edges:
            if e.use_seam:
                seam_edges.add(_undirected(int(e.vertices[0]), int(e.vertices[1])))

        for fi, vids in enumerate(polys):
            p = verts_w[np.asarray(vids, dtype=np.int64)]
            c = p.mean(axis=0)
            nxt = np.roll(p, -1, axis=0)
            cr = np.cross(p - c, nxt - c).sum(axis=0)
            ln = float(np.linalg.norm(cr))
            f_areas[fi] = 0.5 * ln
            f_normals[fi] = (cr / ln) if ln > 1e-12 else np.array([0.0, 0.0, 1.0])
            m = len(vids)
            for k in range(m):
                edge_to_f.setdefault(_undirected(vids[k], vids[(k + 1) % m]), []).append(fi)

        f_nbrs: list[list[int]] = [[] for _ in range(n_polys)]
        for ek, fids in edge_to_f.items():
            if len(fids) == 2 and ek not in seam_edges:
                a, b = fids
                if float(np.dot(f_normals[a], f_normals[b])) >= cos_lim:
                    f_nbrs[a].append(b)
                    f_nbrs[b].append(a)

        # Flood-fill connected smooth/planar face islands with bounded normal spread
        visited = [False] * n_polys
        obj_island_count = 0
        for seed_f in range(n_polys):
            if visited[seed_f]:
                continue
            visited[seed_f] = True
            seed_n = f_normals[seed_f]
            comp = [seed_f]
            queue = [seed_f]
            while queue:
                cur = queue.pop()
                for nb in f_nbrs[cur]:
                    if not visited[nb] and float(np.dot(f_normals[nb], seed_n)) >= cos_spread:
                        visited[nb] = True
                        comp.append(nb)
                        queue.append(nb)

            # Area-weighted island normal -> orthonormal tangent frame (V aligned to world +Z for vertical surfaces)
            avg_n = np.sum(f_normals[comp] * np.maximum(f_areas[comp], 1e-9)[:, None], axis=0)
            nlen = float(np.linalg.norm(avg_n))
            avg_n = (avg_n / nlen) if nlen > 1e-12 else np.array([0.0, 0.0, 1.0])
            if abs(avg_n[2]) > 0.72:
                u_ax = np.array([1.0, 0.0, 0.0], dtype=np.float64)
                v_ax = np.cross(avg_n, u_ax)
                v_ax /= max(float(np.linalg.norm(v_ax)), 1e-12)
                u_ax = np.cross(v_ax, avg_n)
                u_ax /= max(float(np.linalg.norm(u_ax)), 1e-12)
            else:
                up = np.array([0.0, 0.0, 1.0], dtype=np.float64)
                u_ax = np.cross(up, avg_n)
                ulen = float(np.linalg.norm(u_ax))
                u_ax = (u_ax / ulen) if ulen > 1e-9 else np.array([1.0, 0.0, 0.0])
                v_ax = np.cross(avg_n, u_ax)
                v_ax /= max(float(np.linalg.norm(v_ax)), 1e-12)

            raw_uvs = []
            umin = float("inf")
            vmin = float("inf")
            umax = float("-inf")
            vmax = float("-inf")
            for fi in comp:
                p = verts_w[np.asarray(polys[fi], dtype=np.int64)]
                u = p @ u_ax
                v = p @ v_ax
                umin = min(umin, float(u.min()))
                vmin = min(vmin, float(v.min()))
                umax = max(umax, float(u.max()))
                vmax = max(vmax, float(v.max()))
                raw_uvs.append(np.stack([u, v], axis=1))

            bw = max(umax - umin, 1e-5)
            bh = max(vmax - vmin, 1e-5)
            norm_uvs = [uv - np.array([umin, vmin], dtype=np.float64) for uv in raw_uvs]
            islands.append((obj_idx, comp, norm_uvs, bw, bh))
            obj_island_count += 1

        mesh_records.append((o, orig_active_name, orig_render_name, obj_island_count))

    # Pack all islands across all objects non-overlapping into [0, 1]^2
    sizes = [(isl[3], isl[4]) for isl in islands]
    grid_side = max(1.0, math.sqrt(float(max(1, len(sizes)))))
    eff_margin = min(max(float(island_margin), 0.001), 0.36 / (grid_side + 1.0))
    offsets, scale = _pack_rectangles_shelf(sizes, margin=eff_margin)

    # Allocate per-object UV1 loop buffers
    obj_uv1_bufs: list[np.ndarray] = [np.zeros((len(o.data.loops), 2), dtype=np.float64) for o in mesh_objs]
    total_uv_area = 0.0
    u_lo, v_lo = 1.0, 1.0
    u_hi, v_hi = 0.0, 0.0

    for (obj_idx, comp, norm_uvs, bw, bh), (ox, oy) in zip(islands, offsets):
        me = mesh_objs[obj_idx].data
        buf = obj_uv1_bufs[obj_idx]
        total_uv_area += (bw * scale) * (bh * scale)
        for fi, luv in zip(comp, norm_uvs):
            poly = me.polygons[fi]
            ls = poly.loop_start
            puv = np.empty_like(luv)
            puv[:, 0] = np.clip(ox + luv[:, 0] * scale, 0.0, 1.0)
            puv[:, 1] = np.clip(oy + luv[:, 1] * scale, 0.0, 1.0)
            u_lo = min(u_lo, float(puv[:, 0].min()))
            v_lo = min(v_lo, float(puv[:, 1].min()))
            u_hi = max(u_hi, float(puv[:, 0].max()))
            v_hi = max(v_hi, float(puv[:, 1].max()))
            for k in range(poly.loop_total):
                buf[ls + k] = puv[k]

    # Write ONLY UV_Ground; restore UV0 (UVMap) active & active_render untouched!
    per_obj_info: dict[str, dict] = {}
    for obj_idx, (o, orig_active_name, orig_render_name, isl_cnt) in enumerate(mesh_records):
        me = o.data
        uv1 = me.uv_layers.get(uv_name)
        if uv1 is None:
            uv1 = me.uv_layers.new(name=uv_name)
        uv1.data.foreach_set("uv", obj_uv1_bufs[obj_idx].ravel())

        # Restore original UV0 active & active_render flags explicitly
        if orig_active_name in me.uv_layers:
            me.uv_layers.active = me.uv_layers[orig_active_name]
        if orig_render_name in me.uv_layers:
            me.uv_layers[orig_render_name].active_render = True
        me.update()
        per_obj_info[o.name] = {
            "uv0": orig_active_name,
            "uv1": uv1.name,
            "islands": isl_cnt,
            "uv_layers": [u.name for u in me.uv_layers],
        }

    return {
        "ok": True,
        "uv_name": str(uv_name),
        "objects_processed": len(mesh_objs),
        "island_count": len(islands),
        "island_margin": round(float(eff_margin), 6),
        "requested_margin": float(island_margin),
        "uv_bounds": [round(u_lo, 6), round(v_lo, 6), round(u_hi, 6), round(v_hi, 6)],
        "packing_efficiency": round(float(min(1.0, total_uv_area)), 4),
        "uv0_preserved": True,
        "per_object": per_obj_info,
    }


def _collect_combined_geometry_for_uv1(mesh_objs, uv_name: str) -> tuple[np.ndarray, list[tuple[int, ...]], list[np.ndarray]]:
    """Gather combined world-space vertices, faces, and UV1 face coordinates across multiple Blender objects."""
    verts_chunks: list[np.ndarray] = []
    all_faces: list[tuple[int, ...]] = []
    all_uvs: list[np.ndarray] = []
    v_offset = 0

    for o in mesh_objs:
        me = o.data
        uv1 = me.uv_layers.get(uv_name)
        if uv1 is None:
            continue
        nv = len(me.vertices)
        vl = np.empty(nv * 3, dtype=np.float64)
        me.vertices.foreach_get("co", vl)
        vl = vl.reshape(-1, 3)
        mw = np.array(o.matrix_world, dtype=np.float64)
        vw = vl @ mw[:3, :3].T + mw[:3, 3]
        verts_chunks.append(vw)

        uv_buf = np.empty(len(me.loops) * 2, dtype=np.float64)
        uv1.data.foreach_get("uv", uv_buf)
        uv_buf = uv_buf.reshape(-1, 2)

        for p in me.polygons:
            vids = tuple(int(v) + v_offset for v in p.vertices)
            all_faces.append(vids)
            ls = p.loop_start
            all_uvs.append(uv_buf[ls : ls + p.loop_total].copy())
        v_offset += nv

    verts_all = np.vstack(verts_chunks) if verts_chunks else np.zeros((0, 3), dtype=np.float64)
    return verts_all, all_faces, all_uvs


def _build_cycles_grounding_bake_material(
    bake_image,
    z_min: float,
    z_max: float,
    ao_dist_units: float,
    bevel_rad_units: float,
    ao_samples: int,
):
    """Build a single-pass Cycles EMIT shader packing R=3D AO, G=3D Edge Curvature, B=World-Z Grime."""
    import bpy  # noqa: PLC0415

    mat = bpy.data.materials.new(name="_Temp_DualUV_GroundingBake_Mat")
    mat.use_nodes = True
    nt = mat.node_tree
    nodes = nt.nodes
    links = nt.links
    nodes.clear()

    out = nodes.new("ShaderNodeOutputMaterial")
    out.location = (900, 0)
    emit = nodes.new("ShaderNodeEmission")
    emit.location = (660, 0)
    emit.inputs["Strength"].default_value = 1.0
    links.new(emit.outputs["Emission"], out.inputs["Surface"])

    comb = nodes.new("ShaderNodeCombineColor")
    comb.location = (440, 0)
    links.new(comb.outputs["Color"], emit.inputs["Color"])

    # Active bake target Image Texture node (unconnected, selected & active for Cycles bake!)
    img_node = nodes.new("ShaderNodeTexImage")
    img_node.name = "GroundBakeTarget"
    img_node.location = (440, -320)
    img_node.image = bake_image
    for n in nodes:
        n.select = False
    img_node.select = True
    nodes.active = img_node

    geom = nodes.new("ShaderNodeNewGeometry")
    geom.location = (-820, 0)

    # --- R: Real 3D Mesh Ambient Occlusion (cross-object contact darkening!) ---
    ao_node = nodes.new("ShaderNodeAmbientOcclusion")
    ao_node.samples = max(4, min(16, int(ao_samples)))
    ao_node.only_local = False
    ao_node.location = (-440, 260)
    ao_node.inputs["Distance"].default_value = float(ao_dist_units)
    links.new(ao_node.outputs["AO"], comb.inputs["Red"])

    # --- G: Real 3D Edge Curvature (strictly on actual 3D convex edges, flat panels == 0.50!) ---
    bev = nodes.new("ShaderNodeBevel")
    bev.samples = 4
    bev.location = (-560, 20)
    bev.inputs["Radius"].default_value = float(bevel_rad_units)

    vdot = nodes.new("ShaderNodeVectorMath")
    vdot.operation = "DOT_PRODUCT"
    vdot.location = (-340, 20)
    links.new(bev.outputs["Normal"], vdot.inputs[0])
    links.new(geom.outputs["Normal"], vdot.inputs[1])

    edge_map = nodes.new("ShaderNodeMapRange")
    edge_map.clamp = True
    edge_map.location = (-140, 20)
    # 0.97 (~14 deg) -> 0.72 (~44 deg) saturates crisp 90-deg 3D edges cleanly to G=0.80..1.00 while flat faces (dot=1.0) stay strictly 0.50
    edge_map.inputs["From Min"].default_value = 0.97
    edge_map.inputs["From Max"].default_value = 0.72
    edge_map.inputs["To Min"].default_value = 0.0
    edge_map.inputs["To Max"].default_value = 1.0
    links.new(vdot.outputs["Value"], edge_map.inputs["Value"])

    # Gate edge curvature by AO exposure so concave crevices don't register as convex wear edges
    ao_gate = nodes.new("ShaderNodeMapRange")
    ao_gate.clamp = True
    ao_gate.location = (-140, 220)
    ao_gate.inputs["From Min"].default_value = 0.42
    ao_gate.inputs["From Max"].default_value = 0.78
    ao_gate.inputs["To Min"].default_value = 0.0
    ao_gate.inputs["To Max"].default_value = 1.0
    links.new(ao_node.outputs["AO"], ao_gate.inputs["Value"])

    edge_convex = nodes.new("ShaderNodeMath")
    edge_convex.operation = "MULTIPLY"
    edge_convex.use_clamp = True
    edge_convex.location = (60, 60)
    links.new(edge_map.outputs["Result"], edge_convex.inputs[0])
    links.new(ao_gate.outputs["Result"], edge_convex.inputs[1])

    # Map convex edge [0..1] into [0.50..1.00] (flat = 0.50, convex 3D edges > 0.65)
    g_scale = nodes.new("ShaderNodeMath")
    g_scale.operation = "MULTIPLY_ADD"
    g_scale.use_clamp = True
    g_scale.location = (240, 60)
    links.new(edge_convex.outputs["Value"], g_scale.inputs[0])
    g_scale.inputs[1].default_value = 0.50
    g_scale.inputs[2].default_value = 0.50
    links.new(g_scale.outputs["Value"], comb.inputs["Green"])

    # --- B: World-Z Gravity Grime & Drip Mask (kickplate dirt + vertical streaks + crevice overhang grime) ---
    sep_pos = nodes.new("ShaderNodeSeparateXYZ")
    sep_pos.location = (-560, -240)
    links.new(geom.outputs["Position"], sep_pos.inputs["Vector"])

    z_span = max(float(z_max - z_min), 1e-3)
    kick_map = nodes.new("ShaderNodeMapRange")
    kick_map.clamp = True
    kick_map.location = (-340, -240)
    kick_map.inputs["From Min"].default_value = float(z_min)
    kick_map.inputs["From Max"].default_value = float(z_min + z_span * 0.32)
    kick_map.inputs["To Min"].default_value = 0.85
    kick_map.inputs["To Max"].default_value = 0.0
    links.new(sep_pos.outputs["Z"], kick_map.inputs["Value"])

    # Vertically stretched 3D noise for subtle gravity drip streaks
    drip_map = nodes.new("ShaderNodeMapping")
    drip_map.location = (-560, -440)
    drip_scale_xy = max(1.0, 3.2 / max(z_span, 0.2))
    drip_map.inputs["Scale"].default_value = (drip_scale_xy, drip_scale_xy, drip_scale_xy * 0.22)
    links.new(geom.outputs["Position"], drip_map.inputs["Vector"])

    drip_noise = nodes.new("ShaderNodeTexNoise")
    drip_noise.location = (-340, -440)
    drip_noise.inputs["Scale"].default_value = 2.8
    drip_noise.inputs["Detail"].default_value = 4.0
    drip_noise.inputs["Roughness"].default_value = 0.55
    links.new(drip_map.outputs["Vector"], drip_noise.inputs["Vector"])

    drip_mod = nodes.new("ShaderNodeMapRange")
    drip_mod.clamp = True
    drip_mod.location = (-140, -440)
    drip_mod.inputs["From Min"].default_value = 0.25
    drip_mod.inputs["From Max"].default_value = 0.78
    drip_mod.inputs["To Min"].default_value = 0.52
    drip_mod.inputs["To Max"].default_value = 1.18
    links.new(drip_noise.outputs["Fac"], drip_mod.inputs["Value"])

    kick_streaked = nodes.new("ShaderNodeMath")
    kick_streaked.operation = "MULTIPLY"
    kick_streaked.use_clamp = True
    kick_streaked.location = (60, -240)
    links.new(kick_map.outputs["Result"], kick_streaked.inputs[0])
    links.new(drip_mod.outputs["Result"], kick_streaked.inputs[1])

    # Crevice / overhang grime: (1 - AO) * 0.62
    inv_ao = nodes.new("ShaderNodeMath")
    inv_ao.operation = "SUBTRACT"
    inv_ao.use_clamp = True
    inv_ao.location = (-140, -140)
    inv_ao.inputs[0].default_value = 1.0
    links.new(ao_node.outputs["AO"], inv_ao.inputs[1])

    crev_g = nodes.new("ShaderNodeMath")
    crev_g.operation = "MULTIPLY"
    crev_g.use_clamp = True
    crev_g.location = (60, -120)
    links.new(inv_ao.outputs["Value"], crev_g.inputs[0])
    crev_g.inputs[1].default_value = 0.65

    grime_sum = nodes.new("ShaderNodeMath")
    grime_sum.operation = "ADD"
    grime_sum.use_clamp = True
    grime_sum.location = (240, -180)
    links.new(kick_streaked.outputs["Value"], grime_sum.inputs[0])
    links.new(crev_g.outputs["Value"], grime_sum.inputs[1])
    links.new(grime_sum.outputs["Value"], comb.inputs["Blue"])

    return mat


def bake_trim_grounding_mask(
    objs,
    out_path: str,
    res: int = 512,
    samples: int = 16,
    uv_name: str = "UV_Ground",
    unit_scale: str | float = "meters",
    fast_analytical: bool = False,
) -> dict:
    """Bake a 3-channel RGB 3D Grounding Mask into UV1 (``UV_Ground``) and write to ``out_path``.

    Packs three physical 3D grounding channels into a single linear RGB PNG:
      - **R**: Real 3D Mesh Ambient Occlusion (contact darkening where bolts, bars, frames, vents meet panels)
      - **G**: Real 3D Edge Curvature (strictly on actual 3D edges > 0.65, flat panel centers ~0.50)
      - **B**: World-Z Gravity Grime & Drip Mask (bottom kickplate dirt + vertical streaks + crevice grime)

    Runs a fast single-pass Tier 0-1 CPU Cycles ``EMIT`` bake by default inside Blender, with an
    automatic pure-NumPy analytical fallback (``synthesize_grounding_mask_from_geometry``) when
    ``fast_analytical=True`` or Cycles is unavailable. Restores all scene/material/UV states cleanly.
    """
    t0 = time.perf_counter()
    size = max(32, int(res))
    abs_out = os.path.abspath(out_path)
    obj_list = list(objs) if isinstance(objs, (list, tuple)) else [objs]
    mesh_objs = [o for o in obj_list if o is not None and getattr(o, "type", "") == "MESH" and len(o.data.polygons) > 0]
    if not mesh_objs:
        return {"ok": False, "out_path": abs_out, "mode": "none", "res": size, "samples": int(samples), "stats": {}}

    # Ensure UV1 (UV_Ground) exists on every object without disturbing UV0
    if any(o.data.uv_layers.get(uv_name) is None for o in mesh_objs):
        build_uv1_grounding_layout(mesh_objs, uv_name=uv_name)

    mm_per_unit = US.resolve_mm_per_unit(unit_scale=unit_scale)
    meters_per_unit = mm_per_unit / 1000.0
    units_per_meter = 1.0 / max(meters_per_unit, 1e-9)

    # Try fast single-pass Cycles CPU EMIT bake first unless fast_analytical is requested
    baked_rgb: np.ndarray | None = None
    bake_mode = "analytical"
    cycles_error: str | None = None

    if not fast_analytical:
        try:
            import bpy  # noqa: PLC0415

            sc = bpy.context.scene
            vl = bpy.context.view_layer

            # World Z bounds across all target mesh objects
            z_lo, z_hi = float("inf"), float("-inf")
            for o in mesh_objs:
                mw = np.array(o.matrix_world, dtype=np.float64)
                nv = len(o.data.vertices)
                vl_co = np.empty(nv * 3, dtype=np.float64)
                o.data.vertices.foreach_get("co", vl_co)
                vw = vl_co.reshape(-1, 3) @ mw[:3, :3].T + mw[:3, 3]
                z_lo = min(z_lo, float(vw[:, 2].min()))
                z_hi = max(z_hi, float(vw[:, 2].max()))
            if not math.isfinite(z_lo):
                z_lo, z_hi = 0.0, 1.0

            # Save scene & object states to restore cleanly in finally
            orig_engine = sc.render.engine
            orig_device = getattr(sc.cycles, "device", "CPU")
            orig_samples = getattr(sc.cycles, "samples", 16)
            orig_adaptive = getattr(sc.cycles, "use_adaptive_sampling", False)
            orig_denoise = getattr(sc.cycles, "use_denoising", False)
            orig_bounces = getattr(sc.cycles, "max_bounces", 4)
            orig_clear = sc.render.bake.use_clear
            orig_margin = sc.render.bake.margin
            orig_selected = [o for o in sc.objects if o.select_get()]
            orig_active = vl.objects.active

            saved_objs = []
            for o in mesh_objs:
                me = o.data
                orig_mats = list(me.materials)
                orig_uv_act = me.uv_layers.active.name if me.uv_layers.active else None
                orig_uv_ren = next((u.name for u in me.uv_layers if u.active_render), None)
                orig_hide = o.hide_render
                saved_objs.append((o, orig_mats, orig_uv_act, orig_uv_ren, orig_hide))

            bake_img = bpy.data.images.new(
                name="_Temp_DualUV_GroundMask",
                width=size,
                height=size,
                alpha=False,
                float_buffer=True,
            )
            try:
                bake_img.colorspace_settings.name = "Non-Color"
            except Exception:
                pass
            # Initialize neutral background (R=1, G=0.5, B=0, A=1)
            init_px = np.zeros((size * size, 4), dtype=np.float32)
            init_px[:, 0] = 1.0
            init_px[:, 1] = 0.5
            init_px[:, 3] = 1.0
            bake_img.pixels.foreach_set(init_px.ravel())

            bake_mat = _build_cycles_grounding_bake_material(
                bake_image=bake_img,
                z_min=z_lo,
                z_max=z_hi,
                ao_dist_units=0.26 * units_per_meter,
                bevel_rad_units=max(0.006 * units_per_meter, (z_hi - z_lo) * 0.0085),
                ao_samples=max(4, min(16, int(samples))),
            )

            try:
                sc.render.engine = "CYCLES"
                sc.cycles.device = "CPU"
                sc.cycles.samples = max(4, int(samples))
                sc.cycles.use_adaptive_sampling = False
                sc.cycles.use_denoising = False
                sc.cycles.max_bounces = 0
                sc.render.bake.use_clear = True
                sc.render.bake.margin = 4

                for o in sc.objects:
                    o.select_set(False)
                for o in mesh_objs:
                    o.hide_render = False
                    o.select_set(True)
                    me = o.data
                    me.materials.clear()
                    me.materials.append(bake_mat)
                    if uv_name in me.uv_layers:
                        me.uv_layers.active = me.uv_layers[uv_name]
                vl.objects.active = mesh_objs[0]

                bpy.ops.object.bake(type="EMIT", margin=4, use_clear=True)

                buf = np.empty(size * size * 4, dtype=np.float32)
                bake_img.pixels.foreach_get(buf)
                # Flip vertically from Blender bottom-up pixels to standard top-down image layout
                rgba = buf.reshape(size, size, 4)[::-1].copy()
                baked_rgb = np.clip(rgba[..., :3], 0.0, 1.0)
                bake_mode = "cycles"
            finally:
                for o, orig_mats, orig_uv_act, orig_uv_ren, orig_hide in saved_objs:
                    me = o.data
                    me.materials.clear()
                    for m in orig_mats:
                        me.materials.append(m)
                    if orig_uv_act and orig_uv_act in me.uv_layers:
                        me.uv_layers.active = me.uv_layers[orig_uv_act]
                    if orig_uv_ren and orig_uv_ren in me.uv_layers:
                        me.uv_layers[orig_uv_ren].active_render = True
                    o.hide_render = orig_hide
                for o in sc.objects:
                    o.select_set(o in orig_selected)
                vl.objects.active = orig_active

                sc.render.engine = orig_engine
                sc.cycles.device = orig_device
                sc.cycles.samples = orig_samples
                sc.cycles.use_adaptive_sampling = orig_adaptive
                sc.cycles.use_denoising = orig_denoise
                sc.cycles.max_bounces = orig_bounces
                sc.render.bake.use_clear = orig_clear
                sc.render.bake.margin = orig_margin

                if bake_mat.name in bpy.data.materials:
                    bpy.data.materials.remove(bake_mat)
                if bake_img.name in bpy.data.images:
                    bpy.data.images.remove(bake_img)
        except Exception as exc:
            cycles_error = str(exc)
            baked_rgb = None

    # Analytical fallback if fast_analytical=True or Cycles unavailable/failed
    cov_mask = None
    if baked_rgb is None:
        verts_all, faces_all, uvs_all = _collect_combined_geometry_for_uv1(mesh_objs, uv_name=uv_name)
        synth = synthesize_grounding_mask_from_geometry(
            verts_all,
            faces_all,
            uvs_all,
            res=size,
            unit_scale=unit_scale,
        )
        baked_rgb = synth["mask"]
        stats = synth["stats"]
        bake_mode = "analytical"
    else:
        # Compute coverage mask from UV1 layout for accurate stats (ignoring unbaked gutter pixels)
        verts_all, faces_all, uvs_all = _collect_combined_geometry_for_uv1(mesh_objs, uv_name=uv_name)
        # Estimate non-background pixels cleanly: Cycles clears unbaked pixels to (0,0,0) when use_clear=True
        cov_mask = np.any(baked_rgb > 1e-4, axis=2)
        if np.any(cov_mask) and not np.all(cov_mask):
            baked_rgb = _dilate_uv_gutters(baked_rgb, cov_mask, iterations=4)
        stats = _compute_grounding_stats(baked_rgb, cov_mask if np.any(cov_mask) else None)

    written_path = _write_rgb_png_linear(abs_out, baked_rgb)
    elapsed_s = time.perf_counter() - t0
    res_dict = {
        "ok": bool(os.path.isfile(written_path)),
        "out_path": written_path,
        "mode": bake_mode,
        "res": size,
        "samples": int(samples),
        "uv_name": str(uv_name),
        "objects_baked": len(mesh_objs),
        "elapsed_s": round(float(elapsed_s), 4),
        "stats": stats,
    }
    if cycles_error is not None:
        res_dict["cycles_fallback_reason"] = cycles_error
    return res_dict


def setup_dual_uv_trim_material(
    objs,
    trim_maps_paths: dict,
    grounding_mask_path: str | None = None,
    uv_trim: str = "UVMap",
    uv_ground: str = "UV_Ground",
    ao_strength: float = 0.68,
    edge_wear_strength: float = 0.35,
    grime_strength: float = 0.32,
    name: str = "DualUV_TrimMat",
    normal_strength: float = 1.05,
):
    """Build & assign an AAA Blender 5.2 Dual-UV Cycles Principled BSDF shader (UV0 Trim + UV1 Grounding).

    - Reads ``uv_trim`` (UV0, default ``'UVMap'``) via explicit ``ShaderNodeUVMap`` for the
      2K trim atlas (``albedo``, ``orm`` or individual ``roughness``/``metalness``/``ao``, ``normal_gl``).
    - Reads ``uv_ground`` (UV1, default ``'UV_Ground'``) via explicit ``ShaderNodeUVMap`` for
      the baked 3-channel RGB 3D Grounding Mask (or uses live Cycles AO + sharp-edge Bevel +
      World-Z Gravity Grime fallback when ``grounding_mask_path=None``):
        * **R (3D Mesh AO)**: Multiplies contact darkening into Albedo crevices & darkens crevice specular.
        * **G (3D Edge Curvature > 0.65)**: Mixes crisp bare-steel micro-edge highlights strictly on 3D edges.
        * **B (World-Z Gravity Grime)**: Adds subtle matte contact dirt along lower kickplates & drips.
    """
    import bpy  # noqa: PLC0415

    # Unwrap full atlas_result dict from trim_atlas_baker.build_industrial_trim_atlas seamlessly
    paths = dict(trim_maps_paths.get("files") if isinstance(trim_maps_paths, dict) and isinstance(trim_maps_paths.get("files"), dict) else (trim_maps_paths or {}))

    mat = bpy.data.materials.new(name=str(name))
    mat.use_nodes = True
    nt = mat.node_tree
    nodes = nt.nodes
    links = nt.links
    nodes.clear()

    out = nodes.new("ShaderNodeOutputMaterial")
    out.location = (1260, 0)
    bsdf = nodes.new("ShaderNodeBsdfPrincipled")
    bsdf.location = (940, 0)
    links.new(bsdf.outputs["BSDF"], out.inputs["Surface"])

    # --- Explicit UV0 (Trim Atlas) & UV1 (3D Grounding Mask) ShaderNodeUVMap nodes ---
    uv0_node = nodes.new("ShaderNodeUVMap")
    uv0_node.name = "DualUV_TrimUV"
    uv0_node.label = f"UV0 ({uv_trim})"
    uv0_node.uv_map = str(uv_trim)
    uv0_node.location = (-1180, 220)

    uv1_node = nodes.new("ShaderNodeUVMap")
    uv1_node.name = "DualUV_GroundUV"
    uv1_node.label = f"UV1 ({uv_ground})"
    uv1_node.uv_map = str(uv_ground)
    uv1_node.location = (-1180, -360)

    def _load_trim_tex(key: str, cs: str, loc: tuple[float, float]):
        p = paths.get(key)
        if not p or not os.path.isfile(str(p)):
            return None
        tex = nodes.new("ShaderNodeTexImage")
        tex.name = f"DualUV_Trim_{key}"
        tex.label = f"Trim {key}"
        tex.location = loc
        tex.extension = "REPEAT"
        img = bpy.data.images.load(os.path.abspath(str(p)), check_existing=False)
        img.name = f"DualUV_{name}_{key}"
        try:
            img.colorspace_settings.name = cs
        except Exception:
            pass
        tex.image = img
        links.new(uv0_node.outputs["UV"], tex.inputs["Vector"])
        return tex

    t_alb = _load_trim_tex("albedo", "sRGB", (-820, 440))
    t_rough = _load_trim_tex("roughness", "Non-Color", (-820, 140))
    t_metal = _load_trim_tex("metalness", "Non-Color", (-820, -100))
    t_ao_trim = _load_trim_tex("ao", "Non-Color", (-820, 680))
    t_orm = None
    if t_rough is None or t_metal is None:
        t_orm = _load_trim_tex("orm", "Non-Color", (-820, 40))
    t_norm = _load_trim_tex("normal_gl", "Non-Color", (-820, -760))
    if t_norm is None:
        t_norm = _load_trim_tex("normal", "Non-Color", (-820, -760))

    # Resolve trim base sockets (Albedo, Roughness, Metalness, Trim AO)
    if t_alb is not None:
        base_col_sock = t_alb.outputs["Color"]
    else:
        rgb_fb = nodes.new("ShaderNodeRGB")
        rgb_fb.location = (-820, 440)
        rgb_fb.outputs[0].default_value = (0.18, 0.20, 0.23, 1.0)
        base_col_sock = rgb_fb.outputs[0]

    orm_sep = None
    if t_orm is not None:
        orm_sep = nodes.new("ShaderNodeSeparateColor")
        orm_sep.name = "DualUV_TrimORM_Sep"
        orm_sep.location = (-520, 40)
        links.new(t_orm.outputs["Color"], orm_sep.inputs["Color"])

    if t_rough is not None:
        base_rough_sock = t_rough.outputs["Color"]
    elif orm_sep is not None:
        base_rough_sock = orm_sep.outputs["Green"]
    else:
        val_r = nodes.new("ShaderNodeValue")
        val_r.location = (-520, 140)
        val_r.outputs[0].default_value = 0.42
        base_rough_sock = val_r.outputs[0]

    if t_metal is not None:
        base_metal_sock = t_metal.outputs["Color"]
    elif orm_sep is not None:
        base_metal_sock = orm_sep.outputs["Blue"]
    else:
        val_m = nodes.new("ShaderNodeValue")
        val_m.location = (-520, -100)
        val_m.outputs[0].default_value = 0.35
        base_metal_sock = val_m.outputs[0]

    trim_ao_sock = t_ao_trim.outputs["Color"] if t_ao_trim is not None else (orm_sep.outputs["Red"] if orm_sep is not None else None)

    # --- UV1 Grounding Mask (R=3D AO, G=3D Edge Curvature, B=World-Z Grime) OR Live Cycles Fallback ---
    use_ground_tex = bool(grounding_mask_path and os.path.isfile(str(grounding_mask_path)))
    if use_ground_tex:
        t_ground = nodes.new("ShaderNodeTexImage")
        t_ground.name = "DualUV_GroundMaskTex"
        t_ground.label = "UV1 Grounding Mask (R=AO G=Curv B=Grime)"
        t_ground.location = (-820, -400)
        t_ground.extension = "EXTEND"
        g_img = bpy.data.images.load(os.path.abspath(str(grounding_mask_path)), check_existing=False)
        g_img.name = f"DualUV_{name}_GroundMask"
        try:
            g_img.colorspace_settings.name = "Non-Color"
        except Exception:
            pass
        t_ground.image = g_img
        links.new(uv1_node.outputs["UV"], t_ground.inputs["Vector"])

        g_sep = nodes.new("ShaderNodeSeparateColor")
        g_sep.name = "DualUV_GroundSep"
        g_sep.location = (-520, -400)
        links.new(t_ground.outputs["Color"], g_sep.inputs["Color"])
        ao3d_sock = g_sep.outputs["Red"]
        curv3d_sock = g_sep.outputs["Green"]
        grime3d_sock = g_sep.outputs["Blue"]
    else:
        # Live Cycles AO + sharp-edge Bevel + World-Z Gravity Grime fallback
        geom = nodes.new("ShaderNodeNewGeometry")
        geom.name = "DualUV_LiveGeom"
        geom.location = (-960, -440)

        live_ao = nodes.new("ShaderNodeAmbientOcclusion")
        live_ao.name = "DualUV_LiveAO"
        live_ao.samples = 8
        live_ao.only_local = False
        live_ao.location = (-680, -300)
        live_ao.inputs["Distance"].default_value = 0.24
        ao3d_sock = live_ao.outputs["AO"]

        live_bev = nodes.new("ShaderNodeBevel")
        live_bev.name = "DualUV_LiveBevel"
        live_bev.samples = 4
        live_bev.location = (-680, -460)
        live_bev.inputs["Radius"].default_value = 0.0025

        live_dot = nodes.new("ShaderNodeVectorMath")
        live_dot.operation = "DOT_PRODUCT"
        live_dot.location = (-480, -460)
        links.new(live_bev.outputs["Normal"], live_dot.inputs[0])
        links.new(geom.outputs["Normal"], live_dot.inputs[1])

        live_edge = nodes.new("ShaderNodeMapRange")
        live_edge.clamp = True
        live_edge.location = (-280, -460)
        live_edge.inputs["From Min"].default_value = 0.94
        live_edge.inputs["From Max"].default_value = 0.56
        live_edge.inputs["To Min"].default_value = 0.50
        live_edge.inputs["To Max"].default_value = 1.00
        links.new(live_dot.outputs["Value"], live_edge.inputs["Value"])
        curv3d_sock = live_edge.outputs["Result"]

        sep_z = nodes.new("ShaderNodeSeparateXYZ")
        sep_z.location = (-680, -620)
        links.new(geom.outputs["Position"], sep_z.inputs["Vector"])

        live_grime = nodes.new("ShaderNodeMapRange")
        live_grime.name = "DualUV_LiveGrime"
        live_grime.clamp = True
        live_grime.location = (-440, -620)
        live_grime.inputs["From Min"].default_value = 0.0
        live_grime.inputs["From Max"].default_value = 0.65
        live_grime.inputs["To Min"].default_value = 0.78
        live_grime.inputs["To Max"].default_value = 0.0
        links.new(sep_z.outputs["Z"], live_grime.inputs["Value"])
        grime3d_sock = live_grime.outputs["Result"]

    # --- 1. Combine Trim AO + 3D Grounding AO (R) into Base Color & Crevice Specular ---
    ao_str = float(np.clip(ao_strength, 0.0, 1.0))
    col_sock = base_col_sock
    if trim_ao_sock is not None:
        mix_trim_ao = nodes.new("ShaderNodeMix")
        mix_trim_ao.name = "DualUV_TrimAOMul"
        mix_trim_ao.data_type = "RGBA"
        mix_trim_ao.blend_type = "MULTIPLY"
        mix_trim_ao.location = (-220, 440)
        mix_trim_ao.inputs["Factor"].default_value = 0.38
        links.new(col_sock, mix_trim_ao.inputs["A"])
        links.new(trim_ao_sock, mix_trim_ao.inputs["B"])
        col_sock = mix_trim_ao.outputs["Result"]

    if ao_str > 1e-4:
        mix_3d_ao = nodes.new("ShaderNodeMix")
        mix_3d_ao.name = "DualUV_GroundAOMul"
        mix_3d_ao.data_type = "RGBA"
        mix_3d_ao.blend_type = "MULTIPLY"
        mix_3d_ao.location = (0, 440)
        mix_3d_ao.inputs["Factor"].default_value = ao_str
        links.new(col_sock, mix_3d_ao.inputs["A"])
        links.new(ao3d_sock, mix_3d_ao.inputs["B"])
        col_sock = mix_3d_ao.outputs["Result"]

        # Darken crevice specular so deep contact shadows never carry plastic specular halos
        if "Specular IOR Level" in bsdf.inputs:
            spec_ao = nodes.new("ShaderNodeMapRange")
            spec_ao.name = "DualUV_CreviceSpecAO"
            spec_ao.clamp = True
            spec_ao.location = (560, -140)
            spec_ao.inputs["From Min"].default_value = 0.0
            spec_ao.inputs["From Max"].default_value = 1.0
            spec_ao.inputs["To Min"].default_value = max(0.06, 0.50 * (1.0 - 0.72 * ao_str))
            spec_ao.inputs["To Max"].default_value = 0.50
            links.new(ao3d_sock, spec_ao.inputs["Value"])
            links.new(spec_ao.outputs["Result"], bsdf.inputs["Specular IOR Level"])

    # --- 2. 3D Edge Curvature (G > 0.65) -> Crisp Bare-Steel Micro-Edge Highlights ---
    ew_str = float(np.clip(edge_wear_strength, 0.0, 1.0))
    rough_sock = base_rough_sock
    metal_sock = base_metal_sock

    if ew_str > 1e-4:
        curv_thr = nodes.new("ShaderNodeMapRange")
        curv_thr.name = "DualUV_CurvThreshold"
        curv_thr.clamp = True
        curv_thr.location = (-20, -260)
        curv_thr.inputs["From Min"].default_value = 0.65
        curv_thr.inputs["From Max"].default_value = 0.92
        curv_thr.inputs["To Min"].default_value = 0.0
        curv_thr.inputs["To Max"].default_value = 1.0
        links.new(curv3d_sock, curv_thr.inputs["Value"])

        # Fine micro-chip breakup driven in UV1 space so 3D edge wear looks naturally chipped
        chip_n = nodes.new("ShaderNodeTexNoise")
        chip_n.name = "DualUV_EdgeChipNoise"
        chip_n.location = (-220, -480)
        chip_n.inputs["Scale"].default_value = 38.0
        chip_n.inputs["Detail"].default_value = 6.0
        chip_n.inputs["Roughness"].default_value = 0.65
        links.new(uv1_node.outputs["UV"], chip_n.inputs["Vector"])

        chip_rng = nodes.new("ShaderNodeMapRange")
        chip_rng.clamp = True
        chip_rng.location = (-20, -480)
        chip_rng.inputs["From Min"].default_value = 0.32
        chip_rng.inputs["From Max"].default_value = 0.72
        chip_rng.inputs["To Min"].default_value = 0.38
        chip_rng.inputs["To Max"].default_value = 1.12
        links.new(chip_n.outputs["Fac"], chip_rng.inputs["Value"])

        ew_mod = nodes.new("ShaderNodeMath")
        ew_mod.operation = "MULTIPLY"
        ew_mod.use_clamp = True
        ew_mod.location = (180, -320)
        links.new(curv_thr.outputs["Result"], ew_mod.inputs[0])
        links.new(chip_rng.outputs["Result"], ew_mod.inputs[1])

        ew_fac = nodes.new("ShaderNodeMath")
        ew_fac.name = "DualUV_EdgeWearFactor"
        ew_fac.operation = "MULTIPLY"
        ew_fac.use_clamp = True
        ew_fac.location = (340, -320)
        links.new(ew_mod.outputs["Value"], ew_fac.inputs[0])
        ew_fac.inputs[1].default_value = ew_str

        mix_ew_col = nodes.new("ShaderNodeMix")
        mix_ew_col.name = "DualUV_EdgeWearAlbedo"
        mix_ew_col.data_type = "RGBA"
        mix_ew_col.blend_type = "MIX"
        mix_ew_col.location = (280, 400)
        links.new(ew_fac.outputs["Value"], mix_ew_col.inputs["Factor"])
        links.new(col_sock, mix_ew_col.inputs["A"])
        mix_ew_col.inputs["B"].default_value = (0.74, 0.77, 0.81, 1.0)
        col_sock = mix_ew_col.outputs["Result"]

        mix_ew_r = nodes.new("ShaderNodeMix")
        mix_ew_r.name = "DualUV_EdgeWearRough"
        mix_ew_r.data_type = "FLOAT"
        mix_ew_r.location = (320, 140)
        links.new(ew_fac.outputs["Value"], mix_ew_r.inputs["Factor"])
        links.new(rough_sock, mix_ew_r.inputs["A"])
        mix_ew_r.inputs["B"].default_value = 0.22
        rough_sock = mix_ew_r.outputs["Result"]

        mix_ew_m = nodes.new("ShaderNodeMix")
        mix_ew_m.name = "DualUV_EdgeWearMetal"
        mix_ew_m.data_type = "FLOAT"
        mix_ew_m.location = (320, -40)
        links.new(ew_fac.outputs["Value"], mix_ew_m.inputs["Factor"])
        links.new(metal_sock, mix_ew_m.inputs["A"])
        mix_ew_m.inputs["B"].default_value = 0.94
        metal_sock = mix_ew_m.outputs["Result"]

    # --- 3. World-Z Gravity Grime & Drip Mask (B) -> Matte Contact Dirt ---
    gr_str = float(np.clip(grime_strength, 0.0, 1.0))
    if gr_str > 1e-4:
        gr_fac = nodes.new("ShaderNodeMath")
        gr_fac.name = "DualUV_GrimeFactor"
        gr_fac.operation = "MULTIPLY"
        gr_fac.use_clamp = True
        gr_fac.location = (440, -520)
        links.new(grime3d_sock, gr_fac.inputs[0])
        gr_fac.inputs[1].default_value = gr_str

        mix_gr_col = nodes.new("ShaderNodeMix")
        mix_gr_col.name = "DualUV_GrimeAlbedo"
        mix_gr_col.data_type = "RGBA"
        mix_gr_col.blend_type = "MIX"
        mix_gr_col.location = (580, 380)
        links.new(gr_fac.outputs["Value"], mix_gr_col.inputs["Factor"])
        links.new(col_sock, mix_gr_col.inputs["A"])
        mix_gr_col.inputs["B"].default_value = (0.055, 0.052, 0.046, 1.0)
        col_sock = mix_gr_col.outputs["Result"]

        mix_gr_r = nodes.new("ShaderNodeMix")
        mix_gr_r.name = "DualUV_GrimeRough"
        mix_gr_r.data_type = "FLOAT"
        mix_gr_r.location = (580, 140)
        links.new(gr_fac.outputs["Value"], mix_gr_r.inputs["Factor"])
        links.new(rough_sock, mix_gr_r.inputs["A"])
        mix_gr_r.inputs["B"].default_value = 0.86
        rough_sock = mix_gr_r.outputs["Result"]

        mix_gr_m = nodes.new("ShaderNodeMix")
        mix_gr_m.name = "DualUV_GrimeMetal"
        mix_gr_m.data_type = "FLOAT"
        mix_gr_m.location = (580, -40)
        links.new(gr_fac.outputs["Value"], mix_gr_m.inputs["Factor"])
        links.new(metal_sock, mix_gr_m.inputs["A"])
        mix_gr_m.inputs["B"].default_value = 0.04
        metal_sock = mix_gr_m.outputs["Result"]

    links.new(col_sock, bsdf.inputs["Base Color"])
    links.new(rough_sock, bsdf.inputs["Roughness"])
    links.new(metal_sock, bsdf.inputs["Metallic"])

    # --- 4. Trim Atlas Tangent-Space Normal Map bound strictly to UV0 (uv_trim) ---
    if t_norm is not None:
        nmap = nodes.new("ShaderNodeNormalMap")
        nmap.name = "DualUV_TrimNormalMap"
        nmap.location = (560, -720)
        nmap.space = "TANGENT"
        nmap.uv_map = str(uv_trim)
        nmap.inputs["Strength"].default_value = float(normal_strength)
        links.new(t_norm.outputs["Color"], nmap.inputs["Color"])
        links.new(nmap.outputs["Normal"], bsdf.inputs["Normal"])

    # Assign material cleanly to all mesh objects supplied in `objs`
    if objs is not None:
        obj_list = list(objs) if isinstance(objs, (list, tuple)) else [objs]
        for o in obj_list:
            if o is not None and getattr(o, "type", "") == "MESH":
                o.data.materials.clear()
                o.data.materials.append(mat)

    return mat
