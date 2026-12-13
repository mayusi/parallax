"""Roblox engine VFX emitters: Rojo .model.json shell pack & MeshPart manifest adapter."""

from __future__ import annotations

import argparse
import json
import os
import sys
from typing import Any

CANONICAL_SHELL_NAMES: tuple[str, ...] = (
    "slash_crescent",
    "slash_double_arc",
    "slash_thrust_lance",
    "beam_cone",
    "beam_cylinder_ribbed",
    "shockwave_ring",
    "shockwave_dome",
    "shockwave_torus",
    "vortex_spiral",
    "lightning_bolt",
    "aura_crown",
    "ground_crack_disc",
    "ground_crater_bowl",
    "impact_starburst",
    "energy_sphere_layered",
    "wind_ribbon_wrap",
    "crystal_spire_cluster",
    "claw_rake_triple",
    "wave_crest_curl",
    "meteor_boulder",
    "tendril_whip",
    "chain_link_helix",
    "portal_rift_tear",
    "shield_hex_dome",
    "wing_feather_fan",
    "flame_lick_crown",
    "slash_smear_ribbon",
    "rift_curtain_tear",
    "ornate_incense_censer",
    "spiral_torsion_ribbons",
    "water_bore_crest",
    "water_crescent_wave",
    "water_splash_crown",
    "vortex_lance_helix",
    "crescent_slash_blade",
    "hex_aegis_buckler",
    "lotus_petal_bloom",
    "glacial_crystal_cluster",
    "origami_crane_folded",
    "time_mirror_shards",
    "cymatic_wave_lens",
    "void_singularity_horizon",
    "marionette_crossbar_3d",
    "glitch_rift_shard",
    "abyssal_jelly_bell",
    "ferrofluid_spike_crown",
    "cathedral_rose_window",
    "orrery_armillary_rings",
    "kintsugi_vessel_shards",
    "aurora_curtain_ribbon",
    "clockwork_butterfly_wing",
    "basalt_hex_pillars",
    "mycelium_canopy_cluster",
    "leviathan_dragon_head",
    "leviathan_spine_seg",
    "chain_link_spiked",
)


def load_shell_registry(registry_path: str = os.path.join("assets", "effects", "_shells.json")) -> dict[str, Any]:
    """Load the generated static shell registry."""
    with open(registry_path, encoding="utf-8") as fh:
        return json.load(fh)


def _format_mesh_id(asset_id: Any) -> str:
    raw = str(asset_id or "").strip()
    if not raw:
        return ""
    if raw.startswith("rbxassetid://"):
        return raw
    if raw.isdigit():
        return f"rbxassetid://{raw}"
    return raw


def _build_meshpart_node(name: str, entry: dict[str, Any]) -> dict[str, Any]:
    native = entry.get("native") or [1.0, 1.0, 1.0]
    size = [float(native[0]), float(native[1]), float(native[2])]
    return {
        "Name": name,
        "ClassName": "MeshPart",
        "Properties": {
            "Anchored": True,
            "CanCollide": False,
            "CanQuery": False,
            "CanTouch": False,
            "CastShadow": False,
            "Massless": True,
            "MeshId": _format_mesh_id(entry.get("assetId")),
            "Size": size,
            "DoubleSided": bool(entry.get("doubleSided", True)),
        },
        "Attributes": {
            "Pivot": str(entry.get("pivot", "center")),
            "UvScrollAxis": str(entry.get("uvScrollAxis", "v")),
            "Triangles": int(entry.get("tris", 0)),
        },
    }


def emit_rojo_shell_model(
    registry_path: str = os.path.join("assets", "effects", "_shells.json"),
    out_path: str | None = None,
    require_all_canonical: bool = False,
) -> dict[str, Any]:
    """Emit a Rojo .model.json Folder containing all 16 static MeshPart descriptors for VfxShells."""
    reg = load_shell_registry(registry_path)
    shells = reg.get("shells") if isinstance(reg, dict) else {}
    if not isinstance(shells, dict):
        shells = {}

    if require_all_canonical:
        missing = [n for n in CANONICAL_SHELL_NAMES if not isinstance(shells.get(n), dict)]
        if missing:
            raise ValueError(f"shell registry missing canonical shell(s): {', '.join(missing)}")

    # Emit canonical shells first in deterministic canonical order, followed by any custom shells sorted.
    ordered_names = [n for n in CANONICAL_SHELL_NAMES if isinstance(shells.get(n), dict)]
    extras = sorted(n for n in shells if n not in ordered_names and isinstance(shells.get(n), dict))
    children = [_build_meshpart_node(name, shells[name]) for name in (*ordered_names, *extras)]

    model = {
        "Name": "VfxShells",
        "ClassName": "Folder",
        "Children": children,
    }
    if out_path:
        os.makedirs(os.path.dirname(out_path) or ".", exist_ok=True)
        tmp_out = f"{out_path}.tmp.{os.getpid()}"
        with open(tmp_out, "w", encoding="utf-8", newline="\n") as fh:
            json.dump(model, fh, indent=2)
            fh.write("\n")
        os.replace(tmp_out, out_path)
    return model


def validate_rojo_shell_model(
    model: Any,
    expected_shells: tuple[str, ...] = CANONICAL_SHELL_NAMES,
) -> list[str]:
    """Validate a Rojo VfxShells .model.json dictionary."""
    problems: list[str] = []
    if not isinstance(model, dict):
        return ["Rojo shell model must be a dict"]
    if model.get("Name") != "VfxShells" or model.get("ClassName") != "Folder":
        problems.append("root node must be Folder named 'VfxShells'")
    children = model.get("Children")
    if not isinstance(children, list):
        return [*problems, "missing Children list"]

    by_name: dict[str, dict[str, Any]] = {}
    for ch in children:
        if not isinstance(ch, dict):
            problems.append("non-dict child in VfxShells")
            continue
        name = ch.get("Name")
        if ch.get("ClassName") != "MeshPart":
            problems.append(f"{name}: ClassName must be MeshPart")
        props = ch.get("Properties") if isinstance(ch.get("Properties"), dict) else {}
        if not props.get("Anchored") or props.get("CanCollide") or not props.get("DoubleSided"):
            problems.append(f"{name}: MeshPart must be Anchored=true, CanCollide=false, DoubleSided=true")
        size = props.get("Size")
        if not isinstance(size, list) or len(size) != 3 or any(float(x) <= 0 for x in size):
            problems.append(f"{name}: invalid MeshPart Size {size!r}")
        if isinstance(name, str):
            by_name[name] = ch

    for req in expected_shells:
        if req not in by_name:
            problems.append(f"missing canonical MeshPart '{req}'")
    return problems


def verify_shell_ids(
    model: dict[str, Any],
    expected_shells: tuple[str, ...] = CANONICAL_SHELL_NAMES,
) -> dict[str, Any]:
    """Inspect how many of the 16 canonical shells have populated rbxassetid:// MeshIds."""
    children = model.get("Children") if isinstance(model, dict) and isinstance(model.get("Children"), list) else []
    by_name: dict[str, dict[str, Any]] = {
        ch["Name"]: ch for ch in children if isinstance(ch, dict) and isinstance(ch.get("Name"), str)
    }
    uploaded: dict[str, str] = {}
    missing: list[str] = []
    for name in expected_shells:
        ch = by_name.get(name)
        props = ch.get("Properties") if isinstance(ch, dict) and isinstance(ch.get("Properties"), dict) else {}
        mesh_id = str(props.get("MeshId") or "").strip()
        if mesh_id.startswith("rbxassetid://") and len(mesh_id) > len("rbxassetid://"):
            uploaded[name] = mesh_id
        else:
            missing.append(name)
    return {
        "total": len(expected_shells),
        "uploaded_count": len(uploaded),
        "missing_ids": missing,
        "uploaded_ids": uploaded,
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="manifest.py")
    parser.add_argument("--registry", default=os.path.join("assets", "effects", "_shells.json"))
    parser.add_argument("--out", default=None)
    parser.add_argument("--require-all", action="store_true")
    parser.add_argument(
        "--verify-ids",
        action="store_true",
        help="Report uploaded_count and missing_ids across the 16 canonical shells (warns without failing)",
    )
    parser.add_argument(
        "--strict-publish",
        action="store_true",
        help="Fail non-zero if any canonical shell lacks a populated rbxassetid:// MeshId",
    )
    ns = parser.parse_args(argv)
    model = emit_rojo_shell_model(ns.registry, out_path=ns.out, require_all_canonical=ns.require_all)
    problems = validate_rojo_shell_model(model)
    warnings: list[str] = []
    id_report: dict[str, Any] | None = None

    if ns.verify_ids or ns.strict_publish:
        id_report = verify_shell_ids(model)
        if id_report["missing_ids"]:
            msg = (
                f"{id_report['uploaded_count']}/{id_report['total']} shells have rbxassetid:// MeshIds; "
                f"missing {len(id_report['missing_ids'])}: {', '.join(id_report['missing_ids'])}"
            )
            if ns.strict_publish:
                problems.append(msg)
            else:
                warnings.append(msg)

    ok = len(problems) == 0
    payload: dict[str, Any] = {
        "schema": 1,
        "status": "pass" if ok else "fail",
        "summary": f"emitted {len(model['Children'])} Rojo MeshPart(s)",
        "problems": problems,
        "warnings": warnings,
        "out": ns.out,
    }
    if id_report is not None:
        payload["uploaded_count"] = id_report["uploaded_count"]
        payload["total_canonical"] = id_report["total"]
        payload["missing_ids"] = id_report["missing_ids"]
    print(json.dumps(payload))
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
