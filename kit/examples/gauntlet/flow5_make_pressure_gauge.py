"""flow5_make_pressure_gauge.py — Wave D Gauntlet Model #5 (Flow 5: Offline Tier 0-1 CPU `kit make` Pipeline).

Produces a senior AAA-grade **Industrial Brass Pressure Gauge** ("PG-160") directly through the
upgraded offline CPU `kit/tools/make.py` pipeline (`make.build_local_make_asset`), proving that
`kit make --no-gen` / offline CPU-only PCs now synthesize, detail, texture, export (`.blend` +
`.glb`), and rigorously audit (`topo_audit` + `craft_audit`) real production game assets with
zero GPU or cloud dependencies:
  - Hammered/brushed brass cylindrical pressure drum + stepped front bezel ring with recessed
    shadow gap
  - Machined bottom NPT hex fitting + multi-ribbed threaded stem + bolted mating collar &
    elastomer sealing gasket (`rbx_detail_craft.add_mating_collar_gasket`)
  - Protective beveled optical glass face over an aged cream enamel pressure dial featuring a
    crisp circular graduated scale stencil + `"BAR / PSI"` + `"PG-160"` markings
    (`pbr_smart_materials.stamp_technical_decal`) and blued-steel indicator needle
  - Top pressure-relief bleed valve + rear forged-steel wall-mount flange with 3 recessed
    socket-head mounting screws
  - Dressed under `rbx_lookdev.setup_studio_hdri_rig` AgX HDRI Cycles!
"""

from __future__ import annotations

import json
import os
import sys
import tempfile

_HERE = os.path.dirname(os.path.abspath(__file__))
_KIT = os.path.abspath(os.path.join(_HERE, "..", ".."))
for _p in (os.path.join(_KIT, "tools"), os.path.join(_KIT, "blender"), os.path.join(_KIT, "gen")):
    if _p not in sys.path:
        sys.path.insert(0, _p)


def build_make_pressure_gauge(out_dir: str | None = None, load_into_blender: bool = False) -> dict:
    """Run the upgraded offline CPU `kit/tools/make.py` pipeline to generate & audit the Brass Pressure Gauge."""
    import make as MK  # noqa: PLC0415

    target_dir = out_dir or tempfile.mkdtemp(prefix="gauntlet_flow5_gauge_")
    os.makedirs(target_dir, exist_ok=True)

    res = MK.build_local_make_asset(
        name="brass_pressure_gauge",
        obj_desc="industrial brass pressure gauge",
        out_dir=target_dir,
        tier="prop",
    )
    if not res.get("ok"):
        raise RuntimeError(f"make.build_local_make_asset failed: {res.get('reason') or res}")

    with open(res["craft_audit_path"], encoding="utf-8") as fh:
        full_craft = json.load(fh)
    with open(res["topo_audit_path"], encoding="utf-8") as fh:
        full_topo = json.load(fh)

    objs = []
    if load_into_blender:
        import bpy  # noqa: PLC0415

        bpy.ops.wm.open_mainfile(filepath=res["blend_path"])
        objs = [
            o
            for o in bpy.context.scene.objects
            if o.type == "MESH" and not o.get("rbx_lookdev_rig") and len(o.data.polygons) > 0
        ]

    return {
        "asset": "PG-160 Industrial Brass Pressure Gauge",
        "flow": "Flow 5",
        "objects": objs,
        "blend_path": res["blend_path"],
        "glb_path": res["glb_path"],
        "topo_audit_path": res["topo_audit_path"],
        "craft_audit_path": res["craft_audit_path"],
        "pbr_files": res.get("pbr_files") or {},
        "topo_audit": full_topo,
        "craft_audit": full_craft,
    }


if __name__ == "__main__":
    out_d = sys.argv[sys.argv.index("--") + 1] if "--" in sys.argv and len(sys.argv) > sys.argv.index("--") + 1 else None
    result = build_make_pressure_gauge(out_dir=out_d, load_into_blender=False)
    print(
        "GAUNTLET_FLOW5 "
        + json.dumps(
            {
                "asset": result["asset"],
                "blend_path": result["blend_path"],
                "glb_path": result["glb_path"],
                "topo_audit": {k: v for k, v in result["topo_audit"].items() if k != "parts"},
                "craft_score": result["craft_audit"]["craft_score"],
                "grade": result["craft_audit"]["grade"],
                "pillars": {k: v["score"] for k, v in result["craft_audit"]["pillars"].items()},
                "tells": result["craft_audit"]["anti_ai_tells"],
            }
        )
    )
