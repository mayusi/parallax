"""rbx_v4_api.py — First-Class v4 Authoring Mixin for `rbx.Asset` (Track B1).

Provides `V4AuthoringMixin` (mixed into `rbx.Asset` in `kit/blender/rbx.py`),
exposing clean, ergonomic 1-line authoring, topology, UV, LOD, collision,
atlas, audit, kitbash, and PBR-parity methods directly on `rbx.Asset` while
registering created objects cleanly into the asset's `collection`, `parts`,
`_copies`, and material lifecycle.

Safe to import in both Blender 5.2+ and standalone Python 3.11.
"""

from __future__ import annotations

import math
import os
import sys

_HERE = os.path.dirname(os.path.abspath(__file__))
if _HERE not in sys.path:
    sys.path.insert(0, _HERE)

V4_METHODS = (
    "patch_loft",
    "panel_on_shell",
    "tapered_ribbon",
    "holding_loops",
    "boolean_clean",
    "retopo_holes",
    "auto_seams",
    "trim_snap",
    "make_lods",
    "make_collision",
    "atlas_consolidate",
    "audit_topology",
    "check_pbr_parity",
    "kitbash",
    "bevel_hierarchy",
    "shadow_gap",
    "counterbore_seat",
    "mating_collar",
    "knurl_band",
)


class V4AuthoringMixin:
    """First-class v4 authoring, topology, kitbash, LOD, collision, and audit API for `rbx.Asset`."""

    def _v4_collection(self):
        col = getattr(self, "collection", None)
        if col is not None:
            return col
        try:
            import bpy  # noqa: PLC0415

            return bpy.context.scene.collection
        except ImportError:
            return None

    def _v4_unit_scale(self, unit_scale=None, default="studs"):
        if unit_scale is not None:
            return unit_scale
        return getattr(self, "v4_unit_scale", default)

    def _v4_resolve_obj(self, obj_or_name):
        """Resolve a Blender object from either an object instance or a registered part name."""
        if obj_or_name is None:
            return None
        if isinstance(obj_or_name, str):
            for o, _g in getattr(self, "parts", ()):
                if o is not None and o.name == obj_or_name:
                    return o
            import bpy  # noqa: PLC0415

            found = bpy.data.objects.get(obj_or_name)
            if found is None:
                raise KeyError(f"Asset part or Blender object {obj_or_name!r} not found")
            return found
        return obj_or_name

    def _v4_assign_material(self, obj, mat):
        if mat is None or obj is None or getattr(obj, "data", None) is None:
            return
        if isinstance(mat, str):
            mats_map = getattr(self, "mats", None)
            resolved = None
            if isinstance(mats_map, dict) and mat in mats_map:
                entry = mats_map[mat]
                resolved = entry["mat"] if isinstance(entry, dict) and "mat" in entry else entry
            if resolved is None and hasattr(self, "_mat"):
                try:
                    resolved = self._mat(mat)
                except KeyError:
                    resolved = None
            if resolved is None:
                import bpy  # noqa: PLC0415

                resolved = bpy.data.materials.get(mat)
            if resolved is None:
                raise KeyError(f"Material {mat!r} not found")
        else:
            resolved = mat
        obj.data.materials.clear()
        obj.data.materials.append(resolved)

    def _v4_apply_transform(self, obj, pos=None, rot=None, scale=None):
        if obj is None:
            return
        if pos is not None:
            obj.location = tuple(float(v) for v in pos)
        if rot is not None:
            rx, ry, rz = (float(v) for v in rot)
            obj.rotation_euler = (math.radians(rx), math.radians(ry), math.radians(rz))
        if scale is not None:
            if isinstance(scale, (int, float)):
                s = float(scale)
                obj.scale = (s, s, s)
            else:
                obj.scale = tuple(float(v) for v in scale)

    def _v4_register_part(self, obj, mat=None, group="main", pos=None, rot=None, scale=None, register=True):
        """Link `obj` into the asset collection, assign material/transform, and register in `self.parts`."""
        col = self._v4_collection()
        if col is not None and obj.name not in col.objects:
            col.objects.link(obj)
        self._v4_assign_material(obj, mat)
        self._v4_apply_transform(obj, pos=pos, rot=rot, scale=scale)
        if register:
            parts = getattr(self, "parts", None)
            if parts is not None and not any(o is obj for o, _ in parts):
                parts.append((obj, group))
            copies = getattr(self, "_copies", None)
            if isinstance(copies, dict):
                copies.setdefault(obj.name, [])
        return obj

    def _v4_unregister_part(self, obj):
        parts = getattr(self, "parts", None)
        if parts is not None:
            self.parts = [(o, g) for o, g in parts if o is not obj]
        copies = getattr(self, "_copies", None)
        if isinstance(copies, dict) and obj is not None:
            copies.pop(obj.name, None)

    def _v4_mesh_parts(self, objs=None):
        if objs is None:
            return [o for o, _ in getattr(self, "parts", ()) if o is not None and getattr(o, "type", None) == "MESH"]
        return [self._v4_resolve_obj(o) for o in objs]

    # ------------------------------------------------------------------
    # 1. SubD & Compound-Curved Quad Patch Authoring (`rbx_subd_kit`)
    # ------------------------------------------------------------------

    def patch_loft(
        self,
        name,
        sections,
        *,
        mat=None,
        group="main",
        pos=None,
        rot=None,
        scale=None,
        closed_u=False,
        closed_v=False,
        subdiv_levels=0,
        register=True,
        **kwargs,
    ):
        """Build a 100%-quad multi-section loft via `rbx_subd_kit.patch_loft` and register on the Asset."""
        import rbx_subd_kit  # noqa: PLC0415

        col = kwargs.pop("collection", None) or self._v4_collection()
        obj = rbx_subd_kit.patch_loft(
            name,
            sections,
            closed_u=closed_u,
            closed_v=closed_v,
            subdiv_levels=subdiv_levels,
            collection=col,
            **kwargs,
        )
        return self._v4_register_part(obj, mat=mat, group=group, pos=pos, rot=rot, scale=scale, register=register)

    def panel_on_shell(
        self,
        name,
        guide,
        outline,
        *,
        mat=None,
        group="main",
        thickness_mm=3.0,
        bevel_mm=0.6,
        unit_scale=None,
        gap_mm=0.5,
        grid_res=8,
        register=True,
        **kwargs,
    ):
        """Project a clean 100%-quad armored panel onto a smooth guide shell via `rbx_subd_kit.panel_on_guide_shell`."""
        import rbx_subd_kit  # noqa: PLC0415

        guide_obj = self._v4_resolve_obj(guide)
        col = kwargs.pop("collection", None) or self._v4_collection()
        scale_val = self._v4_unit_scale(unit_scale, default="studs")
        obj = rbx_subd_kit.panel_on_guide_shell(
            name,
            guide_obj,
            outline,
            thickness_mm=thickness_mm,
            bevel_mm=bevel_mm,
            unit_scale=scale_val,
            gap_mm=gap_mm,
            grid_res=grid_res,
            collection=col,
            **kwargs,
        )
        return self._v4_register_part(obj, mat=mat, group=group, register=register)

    def tapered_ribbon(
        self,
        name,
        spine_pts,
        widths,
        *,
        mat=None,
        group="main",
        pos=None,
        rot=None,
        scale=None,
        twist_deg=None,
        across=2,
        register=True,
        **kwargs,
    ):
        """Build a clean parallel-transport quad ribbon/strap via `rbx_subd_kit.tapered_ribbon`."""
        import rbx_subd_kit  # noqa: PLC0415

        col = kwargs.pop("collection", None) or self._v4_collection()
        obj = rbx_subd_kit.tapered_ribbon(
            name,
            spine_pts,
            widths,
            twist_deg=twist_deg,
            across=across,
            collection=col,
            **kwargs,
        )
        return self._v4_register_part(obj, mat=mat, group=group, pos=pos, rot=rot, scale=scale, register=register)

    def holding_loops(self, obj, angle_deg=35.0, offset_mm=1.2, unit_scale=None, **kwargs):
        """Insert real 2-segment `profile=1.0` holding bevel loops via `rbx_subd_kit.insert_holding_loops`."""
        import rbx_subd_kit  # noqa: PLC0415

        target = self._v4_resolve_obj(obj)
        scale_val = self._v4_unit_scale(unit_scale, default="studs")
        return rbx_subd_kit.insert_holding_loops(
            target,
            angle_deg=angle_deg,
            offset_mm=offset_mm,
            unit_scale=scale_val,
            **kwargs,
        )

    # ------------------------------------------------------------------
    # 2. Clean Booleans & Planar Hole Retopo (`topo_boolean`, `topo_holes`)
    # ------------------------------------------------------------------

    def boolean_clean(
        self,
        target,
        cutter,
        operation="DIFFERENCE",
        *,
        unit_scale=None,
        remove_cutter=False,
        **kwargs,
    ):
        """Execute a clean boolean junction via `topo_boolean.boolean_clean`."""
        import topo_boolean  # noqa: PLC0415

        t_obj = self._v4_resolve_obj(target)
        c_obj = self._v4_resolve_obj(cutter)
        scale_val = self._v4_unit_scale(unit_scale, default="studs")
        res = topo_boolean.boolean_clean(
            t_obj,
            c_obj,
            operation=operation,
            unit_scale=scale_val,
            **kwargs,
        )
        if remove_cutter and c_obj is not None:
            import bpy  # noqa: PLC0415

            self._v4_unregister_part(c_obj)
            me = c_obj.data
            bpy.data.objects.remove(c_obj, do_unlink=True)
            if me is not None and me.users == 0:
                bpy.data.meshes.remove(me)
        return res

    def retopo_holes(self, obj, *, unit_scale=None, **kwargs):
        """Rebuild planar perforated faces with quad support rings via `topo_holes.retopo_planar_holes`."""
        import topo_holes  # noqa: PLC0415

        target = self._v4_resolve_obj(obj)
        scale_val = self._v4_unit_scale(unit_scale, default="studs")
        return topo_holes.retopo_planar_holes(target, unit_scale=scale_val, **kwargs)

    # ------------------------------------------------------------------
    # 3. UV Seams, Trim Sheets, Atlas Consolidation
    # ------------------------------------------------------------------

    def auto_seams(self, obj, **kwargs):
        """Automatically place visibility-, occlusion-, and curvature-guided UV seams via `uv_autoseam.auto_place_seams`."""
        import uv_autoseam  # noqa: PLC0415

        target = self._v4_resolve_obj(obj)
        return uv_autoseam.auto_place_seams(target, **kwargs)

    def trim_snap(self, obj, face_indices, band, *, unit_scale=None, **kwargs):
        """Snap quad strips to a trim-sheet band via `trim_pipeline.snap_quad_strip_to_trim`."""
        import trim_pipeline  # noqa: PLC0415

        target = self._v4_resolve_obj(obj)
        scale_val = self._v4_unit_scale(unit_scale, default="studs")
        return trim_pipeline.snap_quad_strip_to_trim(target, face_indices, band, unit_scale=scale_val, **kwargs)

    def atlas_consolidate(self, objs=None, **kwargs):
        """Consolidate multi-part meshes into shared-UV instances & draw-call groups via `atlas_consolidate.consolidate_atlas`."""
        import atlas_consolidate  # noqa: PLC0415

        targets = self._v4_mesh_parts(objs)
        return atlas_consolidate.consolidate_atlas(targets, **kwargs)

    # ------------------------------------------------------------------
    # 4. LOD Chains & Collision Hulls (`lod_chain`, `collision_build`)
    # ------------------------------------------------------------------

    def make_lods(self, obj, *, unit_scale=None, **kwargs):
        """Build a multi-LOD mesh chain (LOD0..LOD3) via `lod_chain.build_lod_chain`."""
        import lod_chain  # noqa: PLC0415

        target = self._v4_resolve_obj(obj)
        scale_val = self._v4_unit_scale(unit_scale, default="studs")
        return lod_chain.build_lod_chain(target, unit_scale=scale_val, **kwargs)

    def make_collision(self, obj, profile="roblox", **kwargs):
        """Build engine-named convex collision hulls via `collision_build.build_collision_hulls`."""
        import collision_build  # noqa: PLC0415

        target = self._v4_resolve_obj(obj)
        col = kwargs.pop("collection", None) or self._v4_collection()
        return collision_build.build_collision_hulls(target, profile=profile, collection=col, **kwargs)

    # ------------------------------------------------------------------
    # 5. Topology Audit & Lit PBR Parity (`topo_audit`, `game_fidelity`)
    # ------------------------------------------------------------------

    def audit_topology(self, obj=None, *, unit_scale=None, **kwargs):
        """Run `topo_audit.audit_object` on a single part or aggregate across all registered mesh parts."""
        import topo_audit  # noqa: PLC0415

        scale_val = self._v4_unit_scale(unit_scale, default="studs")
        if obj is not None:
            target = self._v4_resolve_obj(obj)
            return topo_audit.audit_object(target, unit_scale=scale_val, **kwargs)

        targets = self._v4_mesh_parts(None)
        per_part = {}
        all_pass = True
        total_tris = 0
        total_ngons = 0
        worst_sliver = 0.0
        min_sync = 1.0
        for part_obj in targets:
            rep = topo_audit.audit_object(part_obj, unit_scale=scale_val, **kwargs)
            per_part[part_obj.name] = rep
            all_pass = all_pass and bool(rep.get("pass", False))
            total_tris += int(rep["counts"]["tris"])
            total_ngons += int(rep["arity"]["ngons"])
            worst_sliver = max(worst_sliver, float(rep["slivers"]["share"]))
            min_sync = min(min_sync, float(rep["sharp_seam"]["sync_rate"]))

        return {
            "pass": bool(all_pass and len(per_part) > 0),
            "part_count": len(per_part),
            "passed_parts": sum(1 for r in per_part.values() if r.get("pass")),
            "failed_parts": [n for n, r in per_part.items() if not r.get("pass")],
            "summary": {
                "total_tris": total_tris,
                "total_ngons": total_ngons,
                "worst_sliver_rate": round(worst_sliver, 6),
                "min_sharp_seam_sync": round(min_sync, 6),
            },
            "parts": per_part,
        }

    def check_pbr_parity(self, master_objs, game_objs, out_dir, **kwargs):
        """Run lit PBR Master-vs-Game perceptual parity check via `game_fidelity.check_lit_pbr_parity`."""
        import game_fidelity  # noqa: PLC0415

        masters = [self._v4_resolve_obj(o) for o in master_objs]
        games = [self._v4_resolve_obj(o) for o in game_objs]
        return game_fidelity.check_lit_pbr_parity(masters, games, out_dir, **kwargs)

    # ------------------------------------------------------------------
    # 6. Parametric Mechanical Kitbash Library (`rbx_assembly`)
    # ------------------------------------------------------------------

    def kitbash(
        self,
        part_kind=None,
        name=None,
        /,
        *,
        mat=None,
        group="main",
        pos=None,
        rot=None,
        scale=None,
        unit_scale=None,
        register=True,
        **kwargs,
    ):
        """Build a parametric mechanical kitbash part via `rbx_assembly.build_part` and register on the Asset.

        Supports both positional (`a.kitbash("fastener", "Bolt_01", kind="socket", ...)`)
        and keyword (`a.kitbash(kind="vent_grille", name="Vent_01", ...)`) call styles.
        """
        import rbx_assembly  # noqa: PLC0415

        if part_kind is None:
            if "kind" not in kwargs:
                raise TypeError("kitbash() requires part kind (positional or kind=...)")
            part_kind = kwargs.pop("kind")
        if name is None:
            if "name" not in kwargs:
                raise TypeError("kitbash() requires part name")
            name = kwargs.pop("name")

        col = kwargs.pop("collection", None) or self._v4_collection()
        scale_val = self._v4_unit_scale(unit_scale, default="meters")
        obj = rbx_assembly.build_part(
            part_kind,
            name,
            unit_scale=scale_val,
            collection=col,
            **kwargs,
        )
        return self._v4_register_part(obj, mat=mat, group=group, pos=pos, rot=rot, scale=scale, register=register)

    # ------------------------------------------------------------------
    # 7. Hard-Surface Structural Detail Craft Grammar (`rbx_detail_craft`)
    # ------------------------------------------------------------------

    def bevel_hierarchy(
        self,
        obj,
        primary_mm=2.0,
        secondary_mm=0.8,
        micro_mm=0.25,
        segments=2,
        *,
        unit_scale=None,
        weighted_normal=True,
        **kwargs,
    ):
        """Apply 3-tier variable bevel weights + live BEVEL/WeightedNormal via `rbx_detail_craft.apply_bevel_hierarchy`."""
        import rbx_detail_craft  # noqa: PLC0415

        target = self._v4_resolve_obj(obj)
        scale_val = self._v4_unit_scale(unit_scale, default="meters")
        return rbx_detail_craft.apply_bevel_hierarchy(
            target,
            primary_mm=primary_mm,
            secondary_mm=secondary_mm,
            micro_mm=micro_mm,
            segments=segments,
            unit_scale=scale_val,
            weighted_normal=weighted_normal,
            **kwargs,
        )

    def shadow_gap(
        self,
        obj,
        plane_point,
        plane_normal,
        gap_mm=0.8,
        depth_mm=1.2,
        bevel_mm=0.2,
        *,
        unit_scale=None,
        **kwargs,
    ):
        """Cut a recessed panel separation shadow gap via `rbx_detail_craft.add_shadow_gap_seam`."""
        import rbx_detail_craft  # noqa: PLC0415

        target = self._v4_resolve_obj(obj)
        scale_val = self._v4_unit_scale(unit_scale, default="meters")
        return rbx_detail_craft.add_shadow_gap_seam(
            target,
            plane_point,
            plane_normal,
            gap_mm=gap_mm,
            depth_mm=depth_mm,
            bevel_mm=bevel_mm,
            unit_scale=scale_val,
            **kwargs,
        )

    def counterbore_seat(
        self,
        host_obj,
        center,
        normal,
        bolt_dia_mm=6.0,
        seat_dia_mm=None,
        seat_depth_mm=2.5,
        chamfer_mm=0.5,
        *,
        unit_scale=None,
        **kwargs,
    ):
        """Build a 100%-quad machined counterbore pocket + datum via `rbx_detail_craft.add_counterbored_seat`."""
        import rbx_detail_craft  # noqa: PLC0415

        target = self._v4_resolve_obj(host_obj)
        scale_val = self._v4_unit_scale(unit_scale, default="meters")
        return rbx_detail_craft.add_counterbored_seat(
            target,
            center,
            normal,
            bolt_dia_mm=bolt_dia_mm,
            seat_dia_mm=seat_dia_mm,
            seat_depth_mm=seat_depth_mm,
            chamfer_mm=chamfer_mm,
            unit_scale=scale_val,
            **kwargs,
        )

    def mating_collar(
        self,
        name,
        center=(0.0, 0.0, 0.0),
        axis="Z",
        *,
        radius_mm=18.0,
        flange_width_mm=4.5,
        collar_height_mm=5.0,
        gasket_mm=1.2,
        bolts=6,
        mat=None,
        gasket_mat=None,
        bolt_mat=None,
        group="main",
        unit_scale=None,
        register=True,
        **kwargs,
    ):
        """Build a machined mounting collar + rubber gasket + bolt ring via `rbx_detail_craft.add_mating_collar_gasket`."""
        import rbx_detail_craft  # noqa: PLC0415

        col = kwargs.pop("collection", None) or self._v4_collection()
        scale_val = self._v4_unit_scale(unit_scale, default="meters")
        res = rbx_detail_craft.add_mating_collar_gasket(
            name,
            center,
            axis=axis,
            radius_mm=radius_mm,
            flange_width_mm=flange_width_mm,
            collar_height_mm=collar_height_mm,
            gasket_mm=gasket_mm,
            bolts=bolts,
            unit_scale=scale_val,
            collection=col,
            **kwargs,
        )
        self._v4_register_part(res["collar"], mat=mat, group=group, register=register)
        self._v4_register_part(res["gasket"], mat=gasket_mat, group=group, register=register)
        if res.get("bolts_obj") is not None:
            self._v4_register_part(res["bolts_obj"], mat=bolt_mat if bolt_mat is not None else mat, group=group, register=register)
        return res

    def knurl_band(
        self,
        name,
        radius_mm=22.0,
        length_mm=14.0,
        pitch_mm=2.0,
        depth_mm=0.4,
        *,
        mat=None,
        group="main",
        pos=None,
        rot=None,
        scale=None,
        unit_scale=None,
        register=True,
        **kwargs,
    ):
        """Build a 100%-quad beveled diamond-knurl grip ring via `rbx_detail_craft.add_machined_knurl_band`."""
        import rbx_detail_craft  # noqa: PLC0415

        col = kwargs.pop("collection", None) or self._v4_collection()
        scale_val = self._v4_unit_scale(unit_scale, default="meters")
        obj = rbx_detail_craft.add_machined_knurl_band(
            name,
            radius_mm=radius_mm,
            length_mm=length_mm,
            pitch_mm=pitch_mm,
            depth_mm=depth_mm,
            unit_scale=scale_val,
            collection=col,
            **kwargs,
        )
        return self._v4_register_part(obj, mat=mat, group=group, pos=pos, rot=rot, scale=scale, register=register)


# Module-level unbound references mirroring rbx_cad_bridge / rbx_bake / rbx_export convention.
patch_loft = V4AuthoringMixin.patch_loft
panel_on_shell = V4AuthoringMixin.panel_on_shell
tapered_ribbon = V4AuthoringMixin.tapered_ribbon
holding_loops = V4AuthoringMixin.holding_loops
boolean_clean = V4AuthoringMixin.boolean_clean
retopo_holes = V4AuthoringMixin.retopo_holes
auto_seams = V4AuthoringMixin.auto_seams
trim_snap = V4AuthoringMixin.trim_snap
make_lods = V4AuthoringMixin.make_lods
make_collision = V4AuthoringMixin.make_collision
atlas_consolidate = V4AuthoringMixin.atlas_consolidate
audit_topology = V4AuthoringMixin.audit_topology
check_pbr_parity = V4AuthoringMixin.check_pbr_parity
kitbash = V4AuthoringMixin.kitbash
bevel_hierarchy = V4AuthoringMixin.bevel_hierarchy
shadow_gap = V4AuthoringMixin.shadow_gap
counterbore_seat = V4AuthoringMixin.counterbore_seat
mating_collar = V4AuthoringMixin.mating_collar
knurl_band = V4AuthoringMixin.knurl_band

__all__ = [
    "V4AuthoringMixin",
    "V4_METHODS",
    *V4_METHODS,
]
