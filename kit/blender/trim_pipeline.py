"""trim_pipeline.py — Full PBR trim-sheet & tileable micro-detail normal pipeline (v2).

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
  - ``attach_detail_normal_node`` wiring a secondary tileable micro-detail normal &
    roughness mask blend into a Blender Principled BSDF shader graph for 2x-4x
    closer-up surface crispness.
"""

from __future__ import annotations

from dataclasses import dataclass, field
import json
import math
import os
import sys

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
