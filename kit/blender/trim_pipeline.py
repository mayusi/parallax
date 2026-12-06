"""trim_pipeline.py — Full PBR trim-sheet & tileable micro-detail normal pipeline.

Builds cleanly on top of ``kit/blender/rbx_trim.py`` and ``kit/blender/unit_scale.py``:
  - ``TrimBand`` / ``TrimSheetSpec`` declarative horizontal/vertical trim-sheet band
    definitions with validation, mip-safe gutter checks, and ``rbx_trim.layout`` bridge.
  - Pure-numpy ``rectify_quad_strip_uvs`` + Blender 5.2 ``snap_quad_strip_to_trim``
    for rectifying open or closed quad strips onto exact trim bands with world-scale-
    accurate U tiling and zero V bleeding.
  - ``attach_detail_normal_node`` wiring a secondary tileable micro-detail normal &
    roughness mask blend into a Blender Principled BSDF shader graph for 2x-4x
    closer-up surface crispness.
"""

from __future__ import annotations

from dataclasses import dataclass, field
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
        "rivet_row",
        "vent",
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
        """Lookup a TrimBand by exact name first, then by material_role."""
        for b in self.bands:
            if b.name == name_or_role:
                return b
        for b in self.bands:
            if b.material_role == name_or_role:
                return b
        raise KeyError(f"TrimBand {name_or_role!r} not found in sheet {self.name!r}")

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
