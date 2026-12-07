"""pipeline.py -- Unified World-Integrated 3D Model Pipeline (kit/world/prop3d/).

Brings the full copied Parallax 3D Model Engine (`kit/world/prop3d/builder/rbx.py` + `rbx_*`
modeling, CAD, stamps, materials, wear layers, UVs, optimization, and lookdev sheets) AND
multi-engine synthesis / clean / pure-quad retopo / FLUX.2 sharpen / CoACD hulls directly into
Parallax's World Building pipeline (`build/worldprops/` -> `build/worldmeshes/meshes.json`).

Usage:
    python kit/world/prop3d/pipeline.py new <Name> [--world <W>] [--tier prop|complex|hero] [--route cad|sculpt|hybrid]
    python kit/world/prop3d/pipeline.py build <Name|script.py> [--geo] [--only <parts>] [--work build/worldprops]
    python kit/world/prop3d/pipeline.py optimize <Name|script.py> [--work build/worldprops]
    python kit/world/prop3d/pipeline.py look <Name|file.blend|file.glb> [sheet|closeup|lookdev] [--part <word>] [--view <v>]
    python kit/world/prop3d/pipeline.py publish <Name> [--height <studs>] [--raw] [--work build/worldprops] [--out build/worldmeshes]
    python kit/world/prop3d/pipeline.py manifest <World|blueprint.json> [--meshes build/worldmeshes] [--init]
    python kit/world/prop3d/pipeline.py make <Name> (--prompt | --image | --images | --glb | --cad) --height <studs> [...]
    python kit/world/prop3d/pipeline.py clean <in.glb> <out.glb> [--denoise] [--inner-wall] [--round]
    python kit/world/prop3d/pipeline.py retopo <in.glb> <out.glb> [--quads 6000] [--remesher instant|quadriflow] [--size 1024]
    python kit/world/prop3d/pipeline.py sharpen <in.glb> <out.glb> --about "<desc>" [--views side_left,front,side_right]
    python kit/world/prop3d/pipeline.py lookdev <Name|file.glb> [--out DIR] [--tile 512] [--samples 24]
    python kit/world/prop3d/pipeline.py check <Name|file.glb> [--max-tris 20000] [--require-manifold]
    python kit/world/prop3d/pipeline.py cad <Name> <script.py> --height <studs> [--out build/worldmeshes]
"""

from __future__ import annotations

import argparse
import glob
import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
import time
from typing import Any

HERE = os.path.dirname(os.path.abspath(__file__))
if HERE not in sys.path:
    sys.path.insert(0, HERE)

import paths as P  # noqa: E402
import manifest as prop_manifest  # noqa: E402
import world_bridge  # noqa: E402

SCHEMA_VERSION = "world_prop3d_v1"
NAME_RE = re.compile(r"^[A-Za-z0-9_]+$")
STUD_M = 0.28


def emit(status: str, summary: str, next_action: str, **extra: Any) -> int:
    payload = {"status": status, "summary": summary, "next_action": next_action}
    payload.update(extra)
    print(json.dumps(payload), flush=True)
    return 0 if status == "pass" else 1


def image_has_alpha(image_path: str) -> bool:
    """Return True if an image already has a meaningful transparent background cutout."""
    from PIL import Image
    import numpy as np

    with Image.open(image_path) as im:
        if "A" not in im.getbands():
            return False
        alpha = np.asarray(im.getchannel("A"), dtype=np.uint8)
        total = max(1, int(alpha.size))
        transparent_frac = float((alpha < 250).sum()) / total
        opaque_frac = float((alpha > 128).sum()) / total
        return transparent_frac >= 0.02 and opaque_frac >= 0.02


def _sha256_file(path: str) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as fh:
        while True:
            chunk = fh.read(1 << 20)
            if not chunk:
                break
            h.update(chunk)
    return h.hexdigest()


def _parse_last_json(text: str) -> dict[str, Any]:
    for line in reversed((text or "").splitlines()):
        s = line.strip()
        if s.startswith("{") and s.endswith("}"):
            try:
                return json.loads(s)
            except Exception:
                continue
    return {}


def _run_cmd(
    label: str,
    cmd: list[str],
    cwd: str | None = None,
    timeout: int = 1800,
    env: dict[str, str] | None = None,
) -> dict[str, Any]:
    run_env = os.environ.copy()
    if env:
        run_env.update(env)
    proc = subprocess.run(
        cmd,
        cwd=cwd or P.REPO_ROOT,
        env=run_env,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        timeout=timeout,
        check=False,
    )
    parsed = _parse_last_json(proc.stdout)
    if proc.returncode != 0 or parsed.get("status") == "fail":
        tail = ((proc.stderr or "") + "\n" + (proc.stdout or "")).strip().splitlines()[-18:]
        detail = parsed.get("summary") or ("\n".join(tail) if tail else f"exit code {proc.returncode}")
        raise RuntimeError(f"{label} failed (exit {proc.returncode}): {detail}")
    return parsed


def _require_blender() -> str:
    exe = P.find_blender()
    if not exe:
        raise RuntimeError("Blender executable not found (set KIT_BLENDER or install Blender)")
    return exe


def _blender_cmd(script_path: str, script_args: list[str]) -> list[str]:
    return [
        _require_blender(),
        "-b",
        "--factory-startup",
        "--python-exit-code",
        "2",
        "-P",
        script_path,
        "--",
        *script_args,
    ]


def _resolve_target_model(target: str, meshes_dir: str = "build/worldmeshes") -> str:
    """Resolve either an explicit file path or a registered world mesh name -> absolute path."""
    if os.path.isfile(target):
        return os.path.abspath(target)
    reg_path = os.path.join(os.path.abspath(meshes_dir), "meshes.json")
    if os.path.isfile(reg_path):
        reg = json.loads(open(reg_path, encoding="utf-8").read())
        entry = reg.get(target)
        if isinstance(entry, dict):
            parts = entry.get("parts") or [target]
            fbx = os.path.join(os.path.abspath(meshes_dir), f"{parts[0]}.fbx")
            if os.path.isfile(fbx):
                return fbx
    raise FileNotFoundError(f"Model not found as file or registered world mesh: {target}")


def _mesh_outputs_present(out_dir: str, name: str) -> dict[str, Any] | None:
    reg_path = os.path.join(out_dir, "meshes.json")
    if not os.path.isfile(reg_path):
        return None
    try:
        reg = json.loads(open(reg_path, encoding="utf-8").read())
    except Exception:
        return None
    entry = reg.get(name)
    if not isinstance(entry, dict):
        return None
    parts = entry.get("parts") or [name]
    for pname in parts:
        if not (
            isinstance(reg.get(pname), dict)
            and os.path.isfile(os.path.join(out_dir, f"{pname}.mesh.json"))
            and os.path.isfile(os.path.join(out_dir, f"{pname}.fbx"))
        ):
            return None
    return entry


def _ensure_cutout(img_path: str, work_dir: str, stem: str) -> str:
    if image_has_alpha(img_path):
        return img_path
    vision_py = os.environ.get("KIT_VISION_PYTHON") or sys.executable
    mask_path = os.path.join(work_dir, f"{stem}.mask.png")
    rgba_path = os.path.join(work_dir, f"{stem}.mask_rgba.png")
    _run_cmd(
        "birefnet-cutout",
        [vision_py, P.vision_cutout_script(), "cutout", img_path, "-o", mask_path, "--rgba"],
    )
    if not os.path.isfile(rgba_path):
        raise RuntimeError(f"BiRefNet cutout did not write expected RGBA file: {rgba_path}")
    return rgba_path


def _cad_npz_to_glb(npz_path: str, out_glb: str, color: tuple[float, float, float] = (0.38, 0.40, 0.44)) -> str:
    """Convert cad_run.py's tessellated .npz (verts/tris/normals in mm) into a smooth PBR GLB."""
    script = os.path.join(os.path.dirname(out_glb), "_npz_to_glb.py")
    with open(script, "w", encoding="utf-8") as fh:
        fh.write(
            f"""
import bpy, numpy as np
bpy.ops.wm.read_factory_settings(use_empty=True)
d = np.load({npz_path!r})
verts = [tuple(v) for v in (d["verts"] * 0.001).tolist()]
faces = [tuple(f) for f in d["tris"].tolist()]
me = bpy.data.meshes.new("cad_prop")
me.from_pydata(verts, [], faces)
me.validate()
for p in me.polygons:
    p.use_smooth = True
obj = bpy.data.objects.new("cad_prop", me)
bpy.context.scene.collection.objects.link(obj)
mat = bpy.data.materials.new("CADMetal")
mat.use_nodes = True
bsdf = next(n for n in mat.node_tree.nodes if n.type == "BSDF_PRINCIPLED")
bsdf.inputs["Base Color"].default_value = ({color[0]}, {color[1]}, {color[2]}, 1.0)
bsdf.inputs["Metallic"].default_value = 0.75
bsdf.inputs["Roughness"].default_value = 0.35
obj.data.materials.append(mat)
bpy.ops.object.select_all(action="DESELECT")
obj.select_set(True)
bpy.context.view_layer.objects.active = obj
bpy.ops.object.mode_set(mode="EDIT")
bpy.ops.mesh.select_all(action="SELECT")
bpy.ops.uv.smart_project(angle_limit=1.15, island_margin=0.004)
bpy.ops.object.mode_set(mode="OBJECT")
bpy.ops.export_scene.gltf(filepath={out_glb!r}, export_format="GLB", use_selection=True)
"""
        )
    _run_cmd("cad-npz-to-glb", _blender_cmd(script, []))
    return out_glb


# ------------------------------------------------------------------ Stage wrappers
def run_clean(
    in_glb: str,
    out_glb: str,
    denoise: bool = False,
    inner_wall: bool = False,
    round_body: bool = False,
    staves: int = 0,
    faces: int = 240000,
) -> dict[str, Any]:
    args = [os.path.abspath(in_glb), os.path.abspath(out_glb), "--faces", str(int(faces))]
    if denoise:
        args.append("--denoise")
    if inner_wall:
        args.append("--inner-wall")
    if round_body:
        args.append("--round")
    if staves > 0:
        args += ["--staves", str(int(staves))]
    return _run_cmd("prop3d-clean", _blender_cmd(os.path.join(P.MESH_DIR, "make_clean.py"), args))


def run_retopo(
    in_glb: str,
    out_glb: str,
    quads: int = 6000,
    remesher: str = "instant",
    size: int = 1024,
    no_normal: bool = False,
) -> dict[str, Any]:
    args = [
        os.path.abspath(in_glb),
        os.path.abspath(out_glb),
        "--quads",
        str(int(quads)),
        "--remesher",
        remesher,
        "--size",
        str(int(size)),
    ]
    if no_normal:
        args.append("--no-normal")
    return _run_cmd("prop3d-retopo", _blender_cmd(os.path.join(P.MESH_DIR, "retopo_part.py"), args))


def run_sharpen(
    in_glb: str,
    out_glb: str,
    about: str,
    work_dir: str,
    views: list[str] | None = None,
    size: int = 2048,
    seed: int = 7,
) -> dict[str, Any]:
    diffusers_py = P.resolve_env_python("diffusers", "KIT_DIFFUSERS_PYTHON")
    if not diffusers_py:
        raise RuntimeError("diffusers Python env not found (~/.cache/roblox-kit/envs/diffusers) for sharpen")
    sharpen_script = os.path.join(P.MESH_DIR, "sharpen_part.py")
    vision3_script = os.path.join(P.ENGINES_DIR, "vision3.py")
    os.makedirs(work_dir, exist_ok=True)
    _run_cmd("sharpen-prep", _blender_cmd(sharpen_script, ["prep", os.path.abspath(in_glb), work_dir, "--size", str(int(size))]))
    view_list = views or ["front", "side_left", "side_right"]
    first_pic: str | None = None
    for idx, view in enumerate(view_list):
        _run_cmd(f"sharpen-render-{view}", _blender_cmd(sharpen_script, ["render", work_dir, view]))
        raw_png = os.path.join(work_dir, f"{view}_in.png")
        plate_dir = os.path.join(work_dir, f"plate_{view}")
        _run_cmd(
            f"sharpen-plate-{view}",
            [
                diffusers_py,
                vision3_script,
                "plate",
                f"crisp high-detail studio photograph of {about}, sharp surface micro-detail, neutral flat lighting",
                "--from",
                raw_png,
                "--n",
                "1",
                "--seed",
                str(int(seed) + idx),
                "-o",
                plate_dir,
            ],
        )
        plate_png = os.path.join(plate_dir, f"plate_{int(seed) + idx:03d}.png")
        proj_args = ["project", work_dir, view, plate_png]
        if first_pic:
            proj_args += ["--match", first_pic]
        else:
            first_pic = plate_png
        _run_cmd(f"sharpen-project-{view}", _blender_cmd(sharpen_script, proj_args))
    return _run_cmd("sharpen-final", _blender_cmd(sharpen_script, ["final", work_dir, os.path.abspath(out_glb)]))


def run_check(
    model_path: str,
    max_tris: int = 20000,
    require_manifold: bool = False,
    out_json: str = "",
) -> dict[str, Any]:
    args = [os.path.abspath(model_path), "--max-tris", str(int(max_tris))]
    if require_manifold:
        args.append("--require-manifold")
    if out_json:
        args += ["--out", os.path.abspath(out_json)]
    proc = subprocess.run(
        _blender_cmd(os.path.join(P.QA_DIR, "prop_check.py"), args),
        cwd=P.REPO_ROOT,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        check=False,
    )
    res = _parse_last_json(proc.stdout)
    if not res:
        raise RuntimeError(f"prop_check failed without JSON output (exit {proc.returncode}): {(proc.stderr or proc.stdout)[-400:]}")
    return res


def run_lookdev(model_path: str, out_png: str, tile: int = 512, samples: int = 24) -> dict[str, Any]:
    args = [os.path.abspath(model_path), os.path.abspath(out_png), "--tile", str(int(tile)), "--samples", str(int(samples))]
    return _run_cmd("prop3d-lookdev", _blender_cmd(os.path.join(P.QA_DIR, "prop_lookdev.py"), args))


def run_hulls(in_mesh: str, out_json: str, max_hulls: int = 16, threshold: float = 0.05) -> dict[str, Any]:
    coacd_py = P.resolve_env_python("coacd", "KIT_COACD_PYTHON")
    if not coacd_py:
        raise RuntimeError("CoACD Python env not found (~/.cache/roblox-kit/envs/coacd)")
    # hulls.py expects an OBJ; export quickly via Blender if input is GLB/FBX
    obj_path = in_mesh
    if not in_mesh.lower().endswith(".obj"):
        obj_path = os.path.splitext(out_json)[0] + "_hullsrc.obj"
        conv = os.path.splitext(out_json)[0] + "_to_obj.py"
        with open(conv, "w", encoding="utf-8") as fh:
            fh.write(
                f"import bpy\nbpy.ops.wm.read_factory_settings(use_empty=True)\n"
                f"bpy.ops.import_scene.gltf(filepath={os.path.abspath(in_mesh)!r})\n"
                f"bpy.ops.wm.obj_export(filepath={os.path.abspath(obj_path)!r})\n"
            )
        _run_cmd("hulls-export-obj", _blender_cmd(conv, []))
    return _run_cmd(
        "prop3d-hulls",
        [coacd_py, os.path.join(P.ENGINES_DIR, "hulls.py"), os.path.abspath(obj_path), os.path.abspath(out_json),
         "--threshold", str(threshold), "--max", str(int(max_hulls))],
    )


def run_cad_build(script_path: str, work_dir: str, name: str, tol: float = 0.05, angle: float = 12.0, fillet_mm: float = 0.0) -> tuple[str, dict[str, Any]]:
    cad_py = P.resolve_env_python("cad", "KIT_CAD_PYTHON")
    if not cad_py:
        raise RuntimeError("CAD Python env not found (~/.cache/roblox-kit/envs/cad)")
    os.makedirs(work_dir, exist_ok=True)
    npz_path = os.path.join(work_dir, f"{name}.cad.npz")
    cmd = [cad_py, os.path.join(P.CAD_DIR, "cad_run.py"), os.path.abspath(script_path), "--out", npz_path, "--tol", str(tol), "--angle", str(angle)]
    if fillet_mm > 0:
        cmd += ["--fillet", str(fillet_mm)]
    cad_res = _run_cmd("prop3d-cad", cmd)
    glb_path = os.path.join(work_dir, f"{name}.cad.glb")
    _cad_npz_to_glb(npz_path, glb_path)
    return glb_path, cad_res


# ------------------------------------------------------------------ Full rbx.Asset World Craft Engine
def _starter_script(name: str, tier: str, route: str, world: str = "") -> str:
    world_note = f" for world '{world}'" if world else ""
    tier_comment = 'stage="master" (run `world prop optimize` before publish)' if tier in ("hero", "aaa") else "low=True (direct game-ready build)"
    stage_arg = 'stage="master"' if tier in ("hero", "aaa") else "low=True"
    if route == "building":
        body_block = (
            '    # Multi-group walkable building starter (R6/R15 doorway clearances: DOOR_W >= 6.0, DOOR_H >= 10.0 studs)\n'
            '    DOOR_W, DOOR_H = 6.0, 10.0\n'
            '    a.material("wall", **rbx.look("concrete"), life="used")\n'
            '    a.material("roof", **rbx.look("dark_wood"), life="used")\n'
            '    a.material("trim", **rbx.look("oak_wood"), life="used")\n'
            '    a.material("pane", color=(0.55, 0.72, 0.82), rough=0.08, metal=0.0)\n'
            '    a.box("Plinth", size=(22.0, 1.0, 18.0), pos=(0, 0.5, 0), mat="wall", bevel=0.08, group="walls")\n'
            '    a.box("WallBack", size=(21.0, 13.0, 1.2), pos=(0, 7.5, 8.2), mat="wall", bevel=0.06, group="walls")\n'
            '    a.box("WallLeft", size=(1.2, 13.0, 16.4), pos=(-9.9, 7.5, 0), mat="wall", bevel=0.06, group="walls")\n'
            '    a.box("WallRight", size=(1.2, 13.0, 16.4), pos=(9.9, 7.5, 0), mat="wall", bevel=0.06, group="walls")\n'
            '    a.box("FrontL", size=(7.2, 13.0, 1.2), pos=(-6.9, 7.5, -8.2), mat="wall", bevel=0.06, group="walls")\n'
            '    a.box("FrontR", size=(7.2, 13.0, 1.2), pos=(6.9, 7.5, -8.2), mat="wall", bevel=0.06, group="walls")\n'
            '    a.box("DoorLintel", size=(DOOR_W + 1.2, 13.0 - DOOR_H, 1.2), pos=(0, 1.0 + DOOR_H + (13.0 - DOOR_H) * 0.5, -8.2), mat="trim", bevel=0.05, group="trim")\n'
            '    a.box("RoofDeck", size=(23.6, 1.2, 19.6), pos=(0, 14.4, 0), mat="roof", bevel=0.10, group="roof")\n'
            '    a.box("WindowGlassL", size=(2.6, 3.2, 0.14), pos=(-6.9, 7.4, -8.55), mat="pane", bevel=0.01, group="glass")\n'
            '    a.box("WindowGlassR", size=(2.6, 3.2, 0.14), pos=(6.9, 7.4, -8.55), mat="pane", bevel=0.01, group="glass")\n'
        )
    elif route != "sculpt":
        body_block = (
            '    # Hard-surface / CAD-first starter (use a.cad(...) for machined profiles, a.box/a.cylinder/a.stamp for details)\n'
            '    a.box("Plinth", size=(3.2, 0.45, 2.2), pos=(0, 0.225, 0), mat="steel", bevel=0.06)\n'
            '    a.box("Chassis", size=(2.6, 2.2, 1.5), pos=(0, 1.55, 0), mat="body", bevel=0.08)\n'
            '    a.box("AccentBand", size=(2.66, 0.14, 1.56), pos=(0, 2.15, 0), mat="accent", bevel=0.02)\n'
            '    a.cylinder("PostL", radius=0.14, length=2.2, pos=(-1.15, 1.55, -0.62), mat="steel", axis="Y")\n'
            '    a.cylinder("PostR", radius=0.14, length=2.2, pos=(1.15, 1.55, -0.62), mat="steel", axis="Y")\n'
        )
    else:
        body_block = (
            '    # Sculpt / hybrid starter: import a cleaned + retopoed GLB via a.import_mesh("SculptBody", low, high=high)\n'
            '    # and compose precision rbx.Asset bases, collars, frames, and PBR wear layers around it.\n'
            '    a.box("Base", size=(3.0, 0.4, 3.0), pos=(0, 0.2, 0), mat="steel", bevel=0.06)\n'
            '    a.cylinder("Column", radius=0.85, length=2.6, pos=(0, 1.7, 0), mat="body", axis="Y")\n'
        )
    return f'''"""build_{name}.py -- World 3D prop crafted with the integrated Parallax 3D engine (kit/world/prop3d/builder/rbx.py).

Asset: {name}{world_note}
Tier : {tier} ({tier_comment})
Route: {route}

Run:
    lune run kit world prop build {name}
    lune run kit world prop look {name} sheet
    lune run kit world prop publish {name}
"""

import os
import sys


def _find_prop3d_builder() -> str:
    env_dir = os.environ.get("KIT_WORLD_PROP_BUILDER")
    if env_dir and os.path.isfile(os.path.join(env_dir, "rbx.py")):
        return env_dir
    cur = os.path.dirname(os.path.abspath(__file__))
    for _ in range(10):
        cand = os.path.join(cur, "kit", "world", "prop3d", "builder")
        if os.path.isfile(os.path.join(cand, "rbx.py")):
            return cand
        parent = os.path.dirname(cur)
        if parent == cur:
            break
        cur = parent
    raise RuntimeError("Could not locate kit/world/prop3d/builder/rbx.py")


sys.path.insert(0, _find_prop3d_builder())
import rbx  # noqa: E402


def build():
    a = rbx.Asset("{name}", quality="{tier}", {stage_arg})
    a.material("body", **rbx.finish("gunmetal_parkerized"), wear=0.25)
    a.material("steel", **rbx.real("Steel"), wear=0.2)
    a.material("accent", **rbx.real("Brass"), wear=0.15)
{body_block}
    return a.build()


if __name__ == "__main__":
    build()
'''


def _starter_brief(name: str, tier: str, route: str, world: str = "") -> str:
    return (
        f"# {name}\n\n"
        f"- **World:** {world or 'unspecified'}\n"
        f"- **Tier:** {tier}\n"
        f"- **Craft route:** {route} (`kit/world/prop3d/builder/rbx.py`)\n\n"
        "## Real-world proportions (1 stud = 0.28 m)\n"
        "- Target dimensions (W x H x D in studs): TBD\n"
        "- Hero silhouette reads from eye level (5.5 studs) and 30-stud approach.\n\n"
        "## Materials & wear\n"
        "- Primary material: `rbx.finish(...)` / `rbx.real(...)` / `rbx.look(...)`\n"
        "- Edge wear & dust layers via `wear=` and `rbx.layer(...)`\n"
    )


def scaffold_rbx_prop(
    name: str,
    props_dir: str = "assets/worlds/props",
    world: str = "",
    tier: str = "prop",
    route: str = "cad",
    force: bool = False,
) -> dict[str, Any]:
    clean_name = name.strip()
    if not NAME_RE.match(clean_name):
        raise ValueError(f"Invalid prop name '{clean_name}': use only letters, digits, and underscores")
    prop_dir = os.path.join(os.path.abspath(props_dir), clean_name)
    os.makedirs(prop_dir, exist_ok=True)
    script_path = os.path.join(prop_dir, f"build_{clean_name}.py")
    brief_path = os.path.join(prop_dir, f"{clean_name}.brief.md")
    if os.path.isfile(script_path) and not force:
        raise FileExistsError(f"Build script already exists: {script_path} (pass --force to overwrite)")
    with open(script_path, "w", encoding="utf-8") as fh:
        fh.write(_starter_script(clean_name, tier=tier, route=route, world=world))
    if force or not os.path.isfile(brief_path):
        with open(brief_path, "w", encoding="utf-8") as fh:
            fh.write(_starter_brief(clean_name, tier=tier, route=route, world=world))
    return {
        "name": clean_name,
        "tier": tier,
        "route": route,
        "world": world or None,
        "script": script_path.replace("\\", "/"),
        "brief": brief_path.replace("\\", "/"),
    }


def _resolve_rbx_script(target: str, props_dir: str = "assets/worlds/props", work_dir: str = "build/worldprops") -> tuple[str, str]:
    """Return (prop_name, abs_script_path) for an explicit script file or prop name."""
    if os.path.isfile(target):
        abs_p = os.path.abspath(target)
        stem = os.path.splitext(os.path.basename(abs_p))[0]
        prop_name = stem[6:] if stem.startswith("build_") else stem
        return prop_name, abs_p
    cands = [
        os.path.join(os.path.abspath(props_dir), target, f"build_{target}.py"),
        os.path.join(os.path.abspath(work_dir), target, f"build_{target}.py"),
        os.path.join(P.REPO_ROOT, "assets", "worlds", "props", target, f"build_{target}.py"),
        os.path.join(P.REPO_ROOT, "build", "worldprops", target, f"build_{target}.py"),
    ]
    for cand in cands:
        if os.path.isfile(cand):
            return target, cand
    raise FileNotFoundError(
        f"Could not find build_{target}.py in {props_dir}/{target}/ or {work_dir}/{target}/. "
        f"Scaffold it first: lune run kit world prop new {target}"
    )


def run_rbx_build(
    target: str,
    work_dir: str = "build/worldprops",
    props_dir: str = "assets/worlds/props",
    geo: bool = False,
    only: str = "",
    optimize: bool = False,
) -> dict[str, Any]:
    t0 = time.time()
    prop_name, script_path = _resolve_rbx_script(target, props_dir=props_dir, work_dir=work_dir)
    work_abs = os.path.abspath(work_dir)
    os.makedirs(work_abs, exist_ok=True)

    script_args: list[str] = []
    if geo:
        script_args.append("--geo")
    if only:
        if not geo:
            script_args.append("--geo")
        script_args += ["--only", only]
    if optimize:
        script_args.append("--optimize")

    env = os.environ.copy()
    env["KIT_WORLD_PROP_BUILD"] = work_abs
    env["KIT_WORLD_PROP_BUILDER"] = P.BUILDER_DIR

    proc = subprocess.run(
        _blender_cmd(script_path, script_args),
        cwd=P.REPO_ROOT,
        env=env,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        timeout=1800,
        check=False,
    )
    verdict = _parse_last_json(proc.stdout)
    if proc.returncode != 0 and not verdict:
        tail = ((proc.stderr or "") + "\n" + (proc.stdout or "")).strip().splitlines()[-20:]
        raise RuntimeError(f"rbx build failed (exit {proc.returncode}): " + "\n".join(tail))

    models_dir = os.path.join(work_abs, "models")
    stem = f"{prop_name}_game" if optimize else prop_name
    manifest_p = os.path.join(models_dir, f"{stem}.manifest.json")
    blend_p = os.path.join(models_dir, f"{stem}.blend")
    preview_p = os.path.join(work_abs, "renders", f"{stem}.png")
    return {
        "name": prop_name,
        "script": script_path.replace("\\", "/"),
        "work_dir": work_abs.replace("\\", "/"),
        "mode": "optimize" if optimize else ("geo" if geo else "build"),
        "verdict_status": verdict.get("status") or ("pass" if proc.returncode == 0 else "fail"),
        "verdict_summary": verdict.get("summary") or "",
        "build_id": verdict.get("build_id"),
        "manifest": manifest_p.replace("\\", "/") if os.path.isfile(manifest_p) else None,
        "blend": blend_p.replace("\\", "/") if os.path.isfile(blend_p) else None,
        "preview": preview_p.replace("\\", "/") if os.path.isfile(preview_p) else None,
        "verdict": verdict,
        "time_s": round(time.time() - t0, 2),
    }


def _stitch_tiles(tile_files: list[tuple[str, str]], out_png: str, cols: int = 3) -> str:
    """Stitch rendered tile PNGs into a labeled contact sheet."""
    from PIL import Image, ImageDraw

    loaded: list[tuple[str, Any]] = []
    for label, path in tile_files:
        if os.path.isfile(path):
            loaded.append((label, Image.open(path).convert("RGB")))
    if not loaded:
        raise RuntimeError("No look tiles were rendered to stitch")

    tw, th = loaded[0][1].size
    bar_h = 28
    pad = 8
    rows = (len(loaded) + cols - 1) // cols
    sheet = Image.new("RGB", (cols * tw + (cols + 1) * pad, rows * (th + bar_h) + (rows + 1) * pad), (18, 20, 24))
    draw = ImageDraw.Draw(sheet)
    for idx, (label, img) in enumerate(loaded):
        r, c = divmod(idx, cols)
        x = pad + c * (tw + pad)
        y = pad + r * (th + bar_h + pad)
        draw.rectangle([x, y, x + tw, y + bar_h], fill=(32, 36, 44))
        draw.text((x + 10, y + 7), label, fill=(235, 240, 248))
        sheet.paste(img.resize((tw, th)), (x, y + bar_h))
    os.makedirs(os.path.dirname(os.path.abspath(out_png)), exist_ok=True)
    sheet.save(out_png)
    return out_png


def _resolve_rbx_blend(target: str, work_dir: str = "build/worldprops", raw: bool = False) -> str | None:
    if os.path.isfile(target) and target.lower().endswith(".blend"):
        return os.path.abspath(target)
    models_dir = os.path.join(os.path.abspath(work_dir), "models")
    order = [f"{target}.blend", f"{target}_game.blend"] if raw else [f"{target}_game.blend", f"{target}.blend"]
    for fn in order:
        cand = os.path.join(models_dir, fn)
        if os.path.isfile(cand):
            return cand
    return None


def _blend_bounds(blend_path: str, part: str = "") -> tuple[list[float], float]:
    """Query center [cx, cy, cz] and diagonal size of meshes (or matching --part) in a .blend."""
    probe = (
        "import bpy, json, mathutils, numpy as np, sys\n"
        "part = sys.argv[sys.argv.index('--') + 1].lower()\n"
        "objs = [o for o in bpy.context.scene.objects if o.type == 'MESH' and not o.hide_render]\n"
        "if part:\n"
        "    m = [o for o in objs if part in o.name.lower()]\n"
        "    if m: objs = m\n"
        "pts = np.array([list(o.matrix_world @ mathutils.Vector(c)) for o in objs for c in o.bound_box])\n"
        "lo, hi = pts.min(axis=0), pts.max(axis=0)\n"
        "c = ((lo + hi) * 0.5).tolist()\n"
        "sz = float(np.linalg.norm(hi - lo))\n"
        "print(json.dumps({'center': c, 'size': sz}))\n"
    )
    proc = subprocess.run(
        [_require_blender(), "-b", blend_path, "--python-expr", probe, "--", part or ""],
        cwd=P.REPO_ROOT,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        check=False,
    )
    res = _parse_last_json(proc.stdout)
    if not res or "center" not in res:
        raise RuntimeError(f"Failed to query bounds of {blend_path}: {(proc.stderr or proc.stdout)[-300:]}")
    return [float(v) for v in res["center"]], max(0.05, float(res["size"]))


def run_rbx_look(
    target: str,
    mode: str = "sheet",
    work_dir: str = "build/worldprops",
    meshes_dir: str = "build/worldmeshes",
    out_path: str = "",
    part: str = "",
    view: str = "three-quarter",
    res: str = "560x420",
    samples: int = 48,
    raw: bool = False,
) -> dict[str, Any]:
    t0 = time.time()
    work_abs = os.path.abspath(work_dir)
    blend_path = _resolve_rbx_blend(target, work_dir=work_abs, raw=raw)
    if not blend_path:
        # Fallback for raw GLB/FBX or `world prop make` registered assets
        model_path = _resolve_target_model(target, meshes_dir)
        stem = os.path.splitext(os.path.basename(model_path))[0]
        out_png = out_path or os.path.join(work_abs, stem, "lookdev_sheet.png")
        ld = run_lookdev(model_path, out_png, tile=512, samples=min(samples, 32))
        ld["mode"] = "lookdev_fallback"
        ld["out"] = os.path.abspath(out_png).replace("\\", "/")
        return ld

    stem = os.path.splitext(os.path.basename(blend_path))[0]
    renders_dir = os.path.join(work_abs, "renders")
    os.makedirs(renders_dir, exist_ok=True)
    blender_exe = _require_blender()

    if mode == "sheet":
        tile_dir = os.path.join(renders_dir, f"{stem}_sheet_tiles")
        _run_cmd(
            "rbx-look-sheet",
            [blender_exe, "-b", blend_path, "-P", os.path.join(P.BUILDER_DIR, "look_sheet.py"), "--", tile_dir, "--res", res],
        )
        out_png = os.path.abspath(out_path or os.path.join(renders_dir, f"{stem}_sheet.png"))
        tiles = [
            ("1. Owner HDRI (EEVEE)", os.path.join(tile_dir, "owner.png")),
            ("2. Roblox Day", os.path.join(tile_dir, "roblox_day.png")),
            ("3. Roblox Night", os.path.join(tile_dir, "roblox_night.png")),
            ("4. Clay (Form)", os.path.join(tile_dir, "clay.png")),
            ("5. Wireframe (Cycles)", os.path.join(tile_dir, "wire.png")),
            ("6. Texel Checker", os.path.join(tile_dir, "texels.png")),
        ]
        _stitch_tiles(tiles, out_png, cols=3)
        return {
            "target": target,
            "mode": "sheet",
            "blend": blend_path.replace("\\", "/"),
            "out": out_png.replace("\\", "/"),
            "tiles_dir": tile_dir.replace("\\", "/"),
            "time_s": round(time.time() - t0, 2),
        }

    if mode == "lookdev":
        tile_dir = os.path.join(renders_dir, f"{stem}_lookdev_tiles")
        _run_cmd(
            "rbx-look-lookdev",
            [
                blender_exe,
                "-b",
                blend_path,
                "-P",
                os.path.join(P.BUILDER_DIR, "look_lookdev.py"),
                "--",
                tile_dir,
                "--res",
                res if res != "560x420" else "720x480",
                "--samples",
                str(int(samples)),
            ],
        )
        out_png = os.path.abspath(out_path or os.path.join(renders_dir, f"{stem}_lookdev.png"))
        tiles = [
            ("1. Studio HDRI", os.path.join(tile_dir, "studio.png")),
            ("2. Courtyard HDRI", os.path.join(tile_dir, "courtyard.png")),
            ("3. Sunset HDRI", os.path.join(tile_dir, "sunset.png")),
            ("4. Interior HDRI", os.path.join(tile_dir, "interior.png")),
            ("5. Clay (18% Grey)", os.path.join(tile_dir, "clay.png")),
        ]
        _stitch_tiles(tiles, out_png, cols=3)
        return {
            "target": target,
            "mode": "lookdev",
            "blend": blend_path.replace("\\", "/"),
            "out": out_png.replace("\\", "/"),
            "tiles_dir": tile_dir.replace("\\", "/"),
            "time_s": round(time.time() - t0, 2),
        }

    if mode == "closeup":
        center, size = _blend_bounds(blend_path, part=part)
        out_png = os.path.abspath(out_path or os.path.join(renders_dir, f"{stem}_closeup.png"))
        _run_cmd(
            "rbx-look-closeup",
            [
                blender_exe,
                "-b",
                blend_path,
                "-P",
                os.path.join(P.BUILDER_DIR, "look_closeup.py"),
                "--",
                out_png,
                f"{center[0]:.5f}",
                f"{center[1]:.5f}",
                f"{center[2]:.5f}",
                f"{size:.5f}",
                "--view",
                view,
                "--res",
                res if res != "560x420" else "1200x800",
                "--samples",
                str(int(samples)),
            ],
        )
        return {
            "target": target,
            "mode": "closeup",
            "part": part or "all",
            "view": view,
            "blend": blend_path.replace("\\", "/"),
            "out": out_png.replace("\\", "/"),
            "time_s": round(time.time() - t0, 2),
        }

    raise ValueError(f"Unknown look mode '{mode}' (expected sheet | closeup | lookdev)")


def _resolve_blueprint(target: str) -> str:
    if os.path.isfile(target):
        return os.path.abspath(target)
    for folder in ("assets/worlds", "build/worlds"):
        cand = os.path.join(P.REPO_ROOT, folder, f"{target}.json")
        if os.path.isfile(cand):
            return os.path.abspath(cand)
    raise FileNotFoundError(f"World blueprint not found: {target}")


def run_world_manifest(
    target: str,
    meshes_dir: str = "build/worldmeshes",
    props_path: str = "",
    init: bool = False,
    out_path: str = "",
) -> dict[str, Any]:
    bp_path = _resolve_blueprint(target)
    if not props_path:
        stem = os.path.splitext(bp_path)[0]
        cand = f"{stem}.props.json"
        if os.path.isfile(cand):
            props_path = cand
    audit = prop_manifest.audit_world_manifest(bp_path, meshes_dir=meshes_dir, props_manifest_path=props_path or None)
    written: str | None = None
    if init:
        dst = out_path or f"{os.path.splitext(bp_path)[0]}.props.json"
        written = prop_manifest.write_initial_manifest(audit, dst).replace("\\", "/")
    audit["props_manifest"] = written or (props_path.replace("\\", "/") if props_path else None)
    return audit


# ------------------------------------------------------------------ Unified `make` orchestrator
def compute_make_cache_key(args: argparse.Namespace, mode: str, source_val: Any, height_studs: float) -> str:
    payload: dict[str, Any] = {
        "schema": SCHEMA_VERSION,
        "name": args.name,
        "mode": mode,
        "route": args.route,
        "engine": args.engine,
        "height": round(float(height_studs), 4),
        "quads": int(args.quads),
        "remesher": args.remesher,
        "max_tris": int(args.max_tris),
        "tex_res": int(args.tex_res),
        "bake_res": int(args.bake_res),
        "seed": int(args.seed),
        "faces": int(args.faces),
        "clean": not args.no_clean,
        "retopo": not args.no_retopo,
        "sharpen": bool(args.sharpen),
        "sharpen_about": args.sharpen_about or "",
        "hulls": bool(args.hulls),
        "lookdev": not args.no_lookdev,
    }
    if mode in ("glb", "image", "cad"):
        payload["source_sha256"] = _sha256_file(source_val)
    elif mode == "images":
        payload["source_sha256"] = [_sha256_file(p) for p in source_val]
    else:
        payload["prompt"] = str(source_val).strip()
    return hashlib.sha256(json.dumps(payload, sort_keys=True).encode("utf-8")).hexdigest()


def build_world_prop(args: argparse.Namespace) -> dict[str, Any]:
    t0 = time.time()
    name = args.name.strip()
    if not NAME_RE.match(name):
        raise ValueError(f"Invalid prop name '{name}': use only letters, digits, and underscores")

    if args.height is not None:
        height_studs = float(args.height)
    elif args.meters is not None:
        height_studs = float(args.meters) / STUD_M
    else:
        raise ValueError("Provide --height <studs> or --meters <m>")
    if height_studs <= 0:
        raise ValueError(f"Target height must be > 0 (got {height_studs})")

    if args.glb:
        mode = "glb"
        source_val: Any = os.path.abspath(args.glb)
        if not os.path.isfile(source_val):
            raise FileNotFoundError(f"GLB/glTF file not found: {source_val}")
    elif args.cad:
        mode = "cad"
        source_val = os.path.abspath(args.cad)
        if not os.path.isfile(source_val):
            raise FileNotFoundError(f"CAD script not found: {source_val}")
    elif args.images:
        mode = "images"
        source_val = [os.path.abspath(p.strip()) for p in args.images.split(",") if p.strip()]
        if len(source_val) < 2:
            raise ValueError("--images requires at least 2 comma-separated image files")
        for p in source_val:
            if not os.path.isfile(p):
                raise FileNotFoundError(f"Image not found: {p}")
    elif args.image:
        mode = "image"
        source_val = os.path.abspath(args.image)
        if not os.path.isfile(source_val):
            raise FileNotFoundError(f"Image not found: {source_val}")
    else:
        mode = "prompt"
        source_val = args.prompt.strip()
        if not source_val:
            raise ValueError("--prompt cannot be empty")

    route = args.route
    if route == "auto":
        if mode == "cad":
            route = "cad"
        elif args.engine == "partcrafter":
            route = "multipart"
        else:
            route = "organic"

    out_dir = os.path.abspath(args.out)
    work_root = os.path.abspath(args.work)
    work_dir = os.path.join(work_root, name)
    os.makedirs(out_dir, exist_ok=True)
    os.makedirs(work_dir, exist_ok=True)

    cache_key = compute_make_cache_key(args, mode, source_val, height_studs)
    stamp_path = os.path.join(work_dir, f"{name}.prop3d.json")

    if not args.force and os.path.isfile(stamp_path):
        try:
            prev = json.loads(open(stamp_path, encoding="utf-8").read())
            if prev.get("cache_key") == cache_key:
                entry = _mesh_outputs_present(out_dir, name)
                if entry is not None:
                    return {
                        "name": name,
                        "mode": mode,
                        "route": route,
                        "cached": True,
                        "cache_key": cache_key,
                        "out_dir": out_dir.replace("\\", "/"),
                        "work_dir": work_dir.replace("\\", "/"),
                        "lookdev_sheet": prev.get("lookdev_sheet"),
                        "qa": prev.get("qa"),
                        "entry": entry,
                        "time_s": round(time.time() - t0, 2),
                    }
        except Exception:
            pass

    stages: list[dict[str, Any]] = []
    cur_glb: str | None = None
    high_glb: str | None = None
    concept_path: str | None = None
    cutout_paths: list[str] = []
    part_glbs: list[str] = []

    # -------------------------------- Stage 1 & 2: Acquire / Synthesize base 3D mesh
    if mode == "glb":
        cur_glb = source_val
    elif mode == "cad":
        s_t0 = time.time()
        cur_glb, cad_res = run_cad_build(source_val, work_dir, name, fillet_mm=float(args.fillet_mm or 0.0))
        stages.append({"stage": "cad", "out": cur_glb.replace("\\", "/"), "time_s": round(time.time() - s_t0, 2), "cad": cad_res})
    else:
        # Resolve engine
        engine = args.engine
        if engine == "auto":
            if route == "multipart":
                engine = "partcrafter"
            elif mode == "images":
                engine = "hunyuan"
            else:
                engine = "trellis2"

        if mode == "prompt":
            diffusers_py = P.resolve_env_python("diffusers", "KIT_DIFFUSERS_PYTHON")
            if not diffusers_py:
                raise RuntimeError("Local diffusers env not found (~/.cache/roblox-kit/envs/diffusers)")
            sheet_kind = "views" if engine in ("hunyuan", "pixal3d") else "single"
            concept_path = os.path.join(work_dir, f"{name}.concept.png")
            s_t0 = time.time()
            _run_cmd(
                "flux2-concept",
                [
                    diffusers_py,
                    os.path.join(P.ENGINES_DIR, "vision3.py"),
                    "concept",
                    source_val,
                    "--sheet",
                    sheet_kind,
                    "--seed",
                    str(args.seed),
                    "-o",
                    concept_path,
                ],
            )
            stages.append({"stage": "concept", "sheet": sheet_kind, "out": concept_path.replace("\\", "/"), "time_s": round(time.time() - s_t0, 2)})
            if sheet_kind == "views":
                base = os.path.splitext(concept_path)[0]
                src_images = [f"{base}.{v}.png" for v in ("front", "side", "back") if os.path.isfile(f"{base}.{v}.png")]
                if not src_images:
                    src_images = [concept_path]
            else:
                src_images = [concept_path]
        elif mode == "images":
            src_images = list(source_val)
        else:
            src_images = [source_val]

        s_t0 = time.time()
        for idx, img_p in enumerate(src_images):
            cutout_paths.append(_ensure_cutout(img_p, work_dir, f"{name}_{idx}"))
        stages.append({"stage": "cutout", "files": [p.replace("\\", "/") for p in cutout_paths], "time_s": round(time.time() - s_t0, 2)})

        s_t0 = time.time()
        if engine == "trellis2":
            trellis_py = P.resolve_env_python("trellis2", "KIT_TRELLIS2_PYTHON")
            if not trellis_py:
                raise RuntimeError("Local trellis2 env not found (~/.cache/roblox-kit/envs/trellis2)")
            cur_glb = os.path.join(work_dir, f"{name}.gen.glb")
            _run_cmd(
                "trellis2",
                [
                    trellis_py,
                    os.path.join(P.ENGINES_DIR, "trellis2_run.py"),
                    cutout_paths[0],
                    cur_glb,
                    "--seed",
                    str(args.seed),
                    "--faces",
                    str(args.faces),
                    "--texture",
                    str(args.tex_res),
                ],
            )
        elif engine == "hunyuan":
            hy_py = P.resolve_env_python("hunyuan3d2", "KIT_HUNYUAN_PYTHON")
            if not hy_py:
                raise RuntimeError("Local hunyuan3d2 env not found (~/.cache/roblox-kit/envs/hunyuan3d2)")
            shape_glb = os.path.join(work_dir, f"{name}.shape.glb")
            hy_cmd = [hy_py, os.path.join(P.ENGINES_DIR, "hunyuan_run.py"), "shape", shape_glb, "--front", cutout_paths[0]]
            if len(cutout_paths) > 1:
                hy_cmd += ["--left", cutout_paths[1]]
            if len(cutout_paths) > 2:
                hy_cmd += ["--back", cutout_paths[2]]
            _run_cmd("hunyuan-shape", hy_cmd)
            cur_glb = os.path.join(work_dir, f"{name}.gen.glb")
            _run_cmd("hunyuan-paint", [hy_py, os.path.join(P.ENGINES_DIR, "hunyuan_run.py"), "paint", shape_glb, cutout_paths[0], cur_glb])
        elif engine == "pixal3d":
            pix_py = P.resolve_env_python("trellis2", "KIT_TRELLIS2_PYTHON")
            if not pix_py:
                raise RuntimeError("Local trellis2/pixal3d env not found (~/.cache/roblox-kit/envs/trellis2)")
            cur_glb = os.path.join(work_dir, f"{name}.gen.glb")
            labels = ["front", "side", "back", "top"]
            pix_cmd = [pix_py, os.path.join(P.ENGINES_DIR, "pixal3d_run.py"), cur_glb]
            for lbl, cp in zip(labels, cutout_paths):
                pix_cmd += ["--view", f"{lbl}={cp}"]
            _run_cmd("pixal3d", pix_cmd)
        elif engine == "partcrafter":
            pc_py = P.resolve_env_python("partcrafter", "KIT_PARTCRAFTER_PYTHON")
            if not pc_py:
                raise RuntimeError("Local partcrafter env not found (~/.cache/roblox-kit/envs/partcrafter)")
            stem = os.path.join(work_dir, f"{name}_part")
            _run_cmd("partcrafter", [pc_py, os.path.join(P.ENGINES_DIR, "partcrafter_run.py"), cutout_paths[0], stem, "--parts", "4", "--seed", str(args.seed)])
            part_glbs = sorted(glob.glob(f"{stem}*.glb"))
            if not part_glbs:
                raise RuntimeError(f"PartCrafter produced no GLB files at {stem}*.glb")
            cur_glb = part_glbs[0]
        else:
            raise ValueError(f"Unknown 3D engine: {engine}")
        stages.append({"stage": f"synth:{engine}", "out": cur_glb.replace("\\", "/"), "time_s": round(time.time() - s_t0, 2)})

    assert cur_glb is not None

    # -------------------------------- Stage 3: Mesh Clean / Guided Denoise / Lathe
    if not args.no_clean and route != "cad":
        cleaned_glb = os.path.join(work_dir, f"{name}.clean.glb")
        s_t0 = time.time()
        clean_res = run_clean(
            cur_glb,
            cleaned_glb,
            denoise=(route == "hard_surface"),
            inner_wall=bool(args.inner_wall),
            round_body=(route == "round"),
            faces=max(120000, int(args.faces)),
        )
        cur_glb = cleaned_glb
        stages.append({"stage": "clean", "out": cur_glb.replace("\\", "/"), "time_s": round(time.time() - s_t0, 2), "facts": clean_res})

    # -------------------------------- Stage 4: Pure-Quad Retopo + 4-Map PBR Bake
    retopo_res: dict[str, Any] | None = None
    if not args.no_retopo and route != "cad":
        retopo_glb = os.path.join(work_dir, f"{name}.retopo.glb")
        s_t0 = time.time()
        retopo_res = run_retopo(
            cur_glb,
            retopo_glb,
            quads=int(args.quads),
            remesher=args.remesher,
            size=int(args.bake_res),
            no_normal=bool(args.no_normal),
        )
        cur_glb = retopo_glb
        high_glb = os.path.join(work_dir, f"{name}.retopo_high.glb")
        stages.append({"stage": "retopo", "out": cur_glb.replace("\\", "/"), "time_s": round(time.time() - s_t0, 2), "facts": retopo_res})

    # -------------------------------- Stage 5: Optional Multi-View FLUX.2 Texture Sharpen
    if args.sharpen:
        sharp_glb = os.path.join(work_dir, f"{name}.sharp.glb")
        about = args.sharpen_about or (args.prompt if mode == "prompt" else name.replace("_", " "))
        s_t0 = time.time()
        sharp_res = run_sharpen(cur_glb, sharp_glb, about=about, work_dir=os.path.join(work_dir, "sharpen"), size=int(args.bake_res), seed=int(args.seed))
        cur_glb = sharp_glb
        stages.append({"stage": "sharpen", "out": cur_glb.replace("\\", "/"), "time_s": round(time.time() - s_t0, 2), "facts": sharp_res})

    # -------------------------------- Stage 6: Roblox Prop QA Gate
    qa_json = os.path.join(work_dir, f"{name}.qa.json")
    s_t0 = time.time()
    qa_res = run_check(cur_glb, max_tris=int(args.max_tris), require_manifold=False, out_json=qa_json)
    stages.append({"stage": "qa", "status": qa_res.get("status"), "time_s": round(time.time() - s_t0, 2), "summary": qa_res.get("summary")})
    if qa_res.get("status") != "pass" and not args.allow_warn:
        raise RuntimeError(f"Prop QA gate failed ({qa_res.get('summary')}); pass --allow-warn to register anyway")

    # -------------------------------- Stage 7: 6-View Cycles Lookdev Sheet
    lookdev_sheet: str | None = None
    if not args.no_lookdev:
        lookdev_sheet = os.path.join(work_dir, "lookdev_sheet.png")
        s_t0 = time.time()
        ld_res = run_lookdev(cur_glb, lookdev_sheet, tile=int(args.lookdev_tile), samples=int(args.lookdev_samples))
        stages.append({"stage": "lookdev", "out": lookdev_sheet.replace("\\", "/"), "time_s": round(time.time() - s_t0, 2), "backend": ld_res.get("backend")})

    # -------------------------------- Stage 8: Optional CoACD Convex Collision Hulls
    hulls_path: str | None = None
    if args.hulls:
        hulls_path = os.path.join(work_dir, f"{name}.hulls.json")
        s_t0 = time.time()
        run_hulls(cur_glb, hulls_path)
        stages.append({"stage": "hulls", "out": hulls_path.replace("\\", "/"), "time_s": round(time.time() - s_t0, 2)})

    # -------------------------------- Stage 9: Register into build/worldmeshes/meshes.json
    import_list_path = os.path.join(work_dir, f"{name}.import.json")
    prop3d_meta = {
        "schema": SCHEMA_VERSION,
        "route": route,
        "tris": qa_res.get("tris"),
        "quad_share": (qa_res.get("quads") or {}).get("quad_share"),
        "qa_status": qa_res.get("status"),
        "lookdev_sheet": lookdev_sheet.replace("\\", "/") if lookdev_sheet else None,
        "high_glb": high_glb.replace("\\", "/") if (high_glb and os.path.isfile(high_glb)) else None,
        "hulls": hulls_path.replace("\\", "/") if hulls_path else None,
    }
    import_spec = [
        {
            "name": name,
            "file": os.path.abspath(cur_glb),
            "height": float(height_studs),
            "maxTris": int(args.max_tris),
            "texRes": int(args.tex_res),
            "recentre": True,
            "prop3d": prop3d_meta,
        }
    ]
    with open(import_list_path, "w", encoding="utf-8") as fh:
        json.dump(import_spec, fh, indent=2)

    s_t0 = time.time()
    _run_cmd("world-import", _blender_cmd(P.world_importer_script(), [import_list_path, out_dir]))
    stages.append({"stage": "import", "out": out_dir.replace("\\", "/"), "time_s": round(time.time() - s_t0, 2)})

    entry = _mesh_outputs_present(out_dir, name)
    if entry is None:
        raise RuntimeError(f"import_blender.py finished but '{name}' is missing from {out_dir}/meshes.json")

    rbx_wrapper_path: str | None = None
    if getattr(args, "rbx_wrap", False):
        rbx_wrapper_path = os.path.join(work_dir, f"build_{name}.py")
        with open(rbx_wrapper_path, "w", encoding="utf-8") as fh:
            fh.write(
                f'''"""build_{name}.py -- rbx.Asset wrapper around cleaned/retopoed mesh {name}."""
import os, sys
sys.path.insert(0, os.environ.get("KIT_WORLD_PROP_BUILDER") or {P.BUILDER_DIR!r})
import rbx

def build():
    a = rbx.Asset({name!r}, quality="prop", low=True)
    a.import_mesh("SculptBody", {os.path.abspath(cur_glb)!r}, height={float(height_studs):.4f})
    return a.build()

if __name__ == "__main__":
    build()
'''
            )

    stamp = {
        "schema": SCHEMA_VERSION,
        "name": name,
        "mode": mode,
        "route": route,
        "cache_key": cache_key,
        "height": float(height_studs),
        "concept": concept_path.replace("\\", "/") if concept_path else None,
        "cutouts": [p.replace("\\", "/") for p in cutout_paths],
        "final_glb": cur_glb.replace("\\", "/"),
        "high_glb": prop3d_meta["high_glb"],
        "lookdev_sheet": prop3d_meta["lookdev_sheet"],
        "hulls": prop3d_meta["hulls"],
        "rbx_wrapper": rbx_wrapper_path.replace("\\", "/") if rbx_wrapper_path else None,
        "qa": qa_res,
        "retopo": retopo_res,
        "out_dir": out_dir.replace("\\", "/"),
        "stages": stages,
        "entry": entry,
        "time_s": round(time.time() - t0, 2),
    }
    with open(stamp_path, "w", encoding="utf-8") as fh:
        json.dump(stamp, fh, indent=2)

    return {
        "name": name,
        "mode": mode,
        "route": route,
        "cached": False,
        "cache_key": cache_key,
        "out_dir": out_dir.replace("\\", "/"),
        "work_dir": work_dir.replace("\\", "/"),
        "lookdev_sheet": stamp["lookdev_sheet"],
        "rbx_wrapper": stamp["rbx_wrapper"],
        "qa": qa_res,
        "stages": stages,
        "entry": entry,
        "time_s": stamp["time_s"],
    }


def build_parser() -> argparse.ArgumentParser:
    ap = argparse.ArgumentParser(prog="world prop", description="Parallax World-Integrated Full 3D Model Pipeline")
    sub = ap.add_subparsers(dest="cmd", required=True)

    # new
    pn = sub.add_parser("new", help="Scaffold a new rbx.Asset world prop script + brief")
    pn.add_argument("name", help="Prop name (letters, digits, underscores)")
    pn.add_argument("--world", default="", help="Target world name")
    pn.add_argument("--tier", choices=("prop", "hero", "aaa"), default="prop")
    pn.add_argument("--route", choices=("cad", "sculpt", "hybrid", "building"), default="cad")
    pn.add_argument("--dir", dest="props_dir", default="assets/worlds/props", help="Props scripts directory")
    pn.add_argument("--force", action="store_true", help="Overwrite existing build_<Name>.py")

    # build
    pb = sub.add_parser("build", help="Run a prop's rbx.Asset build script in headless Blender")
    pb.add_argument("target", help="Prop name or path to build_<Name>.py")
    pb.add_argument("--geo", action="store_true", help="Fast geometry-only check (no UV/bake/export)")
    pb.add_argument("--only", default="", help="Filter parts for a fast --geo round")
    pb.add_argument("--optimize", action="store_true", help="Build game-optimized version (<name>_game) from master")
    pb.add_argument("--work", default="build/worldprops", help="Output build dir (KIT_WORLD_PROP_BUILD)")
    pb.add_argument("--props-dir", default="assets/worlds/props", help="Props scripts root directory")

    # optimize
    po = sub.add_parser("optimize", help="Optimize a master rbx.Asset into Roblox game budget (<name>_game)")
    po.add_argument("target", help="Prop name or path to build_<Name>.py")
    po.add_argument("--work", default="build/worldprops", help="Output build dir (KIT_WORLD_PROP_BUILD)")
    po.add_argument("--props-dir", default="assets/worlds/props", help="Props scripts root directory")

    # look
    plk = sub.add_parser("look", help="Render 6-panel studio sheet, Cycles lookdev, or 85mm closeup of a built prop")
    plk.add_argument("target", help="Prop name, .blend path, or .glb/.fbx path")
    plk.add_argument("mode", nargs="?", choices=("sheet", "closeup", "lookdev"), default="sheet")
    plk.add_argument("--part", default="", help="Part name filter for closeup mode")
    plk.add_argument("--view", default="three-quarter", help="Camera view for closeup mode")
    plk.add_argument("--res", default="560x420", help="Tile or render resolution WxH")
    plk.add_argument("--samples", type=int, default=48, help="Cycles samples for lookdev/closeup")
    plk.add_argument("--raw", action="store_true", help="Inspect master .blend instead of _game.blend")
    plk.add_argument("--work", default="build/worldprops")
    plk.add_argument("--meshes", default="build/worldmeshes")
    plk.add_argument("--out", default="")

    # publish
    pp = sub.add_parser("publish", help="Publish a built/optimized rbx.Asset into build/worldmeshes/meshes.json")
    pp.add_argument("name", help="Prop name")
    pp.add_argument("--height", type=float, default=None, help="Optional target height override in studs (default: authored stud scale)")
    pp.add_argument("--raw", action="store_true", help="Publish master build instead of _game optimized build")
    pp.add_argument("--work", default="build/worldprops")
    pp.add_argument("--out", default="build/worldmeshes")

    # manifest
    pmf = sub.add_parser("manifest", help="Audit a world blueprint's 3D assets against the integrated 3D pipeline")
    pmf.add_argument("target", help="World name or path to blueprint .json")
    pmf.add_argument("--meshes", default="build/worldmeshes")
    pmf.add_argument("--props", default="", help="Optional <World>.props.json manifest path")
    pmf.add_argument("--init", action="store_true", help="Scaffold <World>.props.json")
    pmf.add_argument("--out", default="", help="Output path for --init manifest")

    # make
    pm = sub.add_parser("make", help="Craft, clean, retopo, validate, lookdev, and register a 3D world prop")
    pm.add_argument("name", help="World mesh name (letters, digits, underscores)")
    src = pm.add_mutually_exclusive_group(required=True)
    src.add_argument("--glb", help="Existing .glb/.gltf model")
    src.add_argument("--image", help="Single concept/reference PNG/JPG")
    src.add_argument("--images", help="Comma-separated multi-view PNGs (front,side,back)")
    src.add_argument("--prompt", help="Text description for local FLUX.2 klein 4B concept")
    src.add_argument("--cad", help="build123d CAD Python script for hard-surface machined prop")
    pm.add_argument("--height", type=float, default=None, help="Target height in Roblox studs")
    pm.add_argument("--meters", type=float, default=None, help="Target height in meters (converted at 0.28 m/stud)")
    pm.add_argument("--route", choices=("auto", "organic", "hard_surface", "round", "multipart", "cad"), default="auto")
    pm.add_argument("--engine", choices=("auto", "trellis2", "hunyuan", "pixal3d", "partcrafter"), default="auto")
    pm.add_argument("--quads", type=int, default=6500, help="Target pure-quad face budget for retopo (default: 6500)")
    pm.add_argument("--remesher", choices=("instant", "quadriflow"), default="instant")
    pm.add_argument("--max-tris", type=int, default=19500, help="Roblox MeshPart triangle cap (default: 19500)")
    pm.add_argument("--tex-res", type=int, default=1024, help="Final world texture max px (default: 1024)")
    pm.add_argument("--bake-res", type=int, default=1024, help="Retopo/sharpen bake resolution (default: 1024)")
    pm.add_argument("--faces", type=int, default=80000, help="Pre-retopo generator face target (default: 80000)")
    pm.add_argument("--fillet-mm", type=float, default=0.0, help="CAD auto-fillet radius in mm")
    pm.add_argument("--seed", type=int, default=7)
    pm.add_argument("--inner-wall", action="store_true", help="Strip hidden hollow inner walls via BVH raycast")
    pm.add_argument("--sharpen", action="store_true", help="Run multi-view FLUX.2 projection texture sharpening")
    pm.add_argument("--sharpen-about", default="", help="Subject description for multi-view sharpen")
    pm.add_argument("--hulls", action="store_true", help="Compute CoACD convex collision hulls")
    pm.add_argument("--rbx-wrap", action="store_true", help="Also scaffold a build_<Name>.py rbx.Asset wrapper around the retopoed mesh")
    pm.add_argument("--no-clean", action="store_true", help="Skip make_clean pass")
    pm.add_argument("--no-retopo", action="store_true", help="Skip Instant Meshes / QuadriFlow quad retopo pass")
    pm.add_argument("--no-normal", action="store_true", help="Skip tangent-space normal map bake during retopo")
    pm.add_argument("--no-lookdev", action="store_true", help="Skip 6-view Cycles lookdev sheet render")
    pm.add_argument("--lookdev-tile", type=int, default=512)
    pm.add_argument("--lookdev-samples", type=int, default=24)
    pm.add_argument("--allow-warn", action="store_true", help="Register even if QA gate reports errors")
    pm.add_argument("--out", default="build/worldmeshes")
    pm.add_argument("--work", default="build/worldprops")
    pm.add_argument("--force", action="store_true")

    # clean
    pc = sub.add_parser("clean", help="Clean, weld, denoise, and orient a generated GLB")
    pc.add_argument("input")
    pc.add_argument("output")
    pc.add_argument("--denoise", action="store_true")
    pc.add_argument("--inner-wall", action="store_true")
    pc.add_argument("--round", dest="round_body", action="store_true")
    pc.add_argument("--staves", type=int, default=0)
    pc.add_argument("--faces", type=int, default=240000)

    # retopo
    pr = sub.add_parser("retopo", help="Field-aligned pure-quad retopology + 4-map PBR bake")
    pr.add_argument("input")
    pr.add_argument("output")
    pr.add_argument("--quads", type=int, default=6500)
    pr.add_argument("--remesher", choices=("instant", "quadriflow"), default="instant")
    pr.add_argument("--size", type=int, default=1024)
    pr.add_argument("--no-normal", action="store_true")

    # sharpen
    ps = sub.add_parser("sharpen", help="Multi-view FLUX.2 projection texture sharpening")
    ps.add_argument("input")
    ps.add_argument("output")
    ps.add_argument("--about", required=True)
    ps.add_argument("--views", default="front,side_left,side_right")
    ps.add_argument("--size", type=int, default=2048)
    ps.add_argument("--seed", type=int, default=7)
    ps.add_argument("--work", default="build/worldprops/_sharpen")

    # lookdev
    pl = sub.add_parser("lookdev", help="Render 6-panel Cycles GPU lookdev inspection sheet")
    pl.add_argument("target", help="Registered world mesh name or path to .glb/.fbx")
    pl.add_argument("--out", default="", help="Output PNG path (default: build/worldprops/<stem>/lookdev_sheet.png)")
    pl.add_argument("--meshes", default="build/worldmeshes")
    pl.add_argument("--tile", type=int, default=512)
    pl.add_argument("--samples", type=int, default=24)

    # check
    pk = sub.add_parser("check", help="Validate Roblox mesh budget, topology, UVs, and PBR albedo")
    pk.add_argument("target", help="Registered world mesh name or path to .glb/.fbx")
    pk.add_argument("--meshes", default="build/worldmeshes")
    pk.add_argument("--max-tris", type=int, default=20000)
    pk.add_argument("--require-manifold", action="store_true")
    pk.add_argument("--out", default="")

    # cad
    pd = sub.add_parser("cad", help="Build a precision build123d CAD prop and register into build/worldmeshes")
    pd.add_argument("name")
    pd.add_argument("script")
    pd.add_argument("--height", type=float, required=True)
    pd.add_argument("--fillet-mm", type=float, default=0.0)
    pd.add_argument("--out", default="build/worldmeshes")
    pd.add_argument("--work", default="build/worldprops")
    pd.add_argument("--no-lookdev", action="store_true")
    pd.add_argument("--force", action="store_true")

    return ap


def main(argv: list[str] | None = None) -> int:
    try:
        ap = build_parser()
        args = ap.parse_args(argv)
        if args.cmd == "new":
            res = scaffold_rbx_prop(
                args.name,
                props_dir=args.props_dir,
                world=args.world,
                tier=args.tier,
                route=args.route,
                force=args.force,
            )
            return emit(
                "pass",
                f"world prop new {res['name']} [{res['tier']}/{res['route']}] -> {res['script']}",
                f"edit {res['script']} then run: lune run kit world prop build {res['name']}",
                **res,
            )
        if args.cmd == "build":
            res = run_rbx_build(
                args.target,
                work_dir=args.work,
                props_dir=args.props_dir,
                geo=args.geo,
                only=args.only,
                optimize=args.optimize,
            )
            vstat = res.get("verdict_status")
            ok = vstat != "fail"
            nxt = (
                f"lune run kit world prop look {res['name']} sheet && lune run kit world prop publish {res['name']}"
                if ok and not args.geo
                else f"fix checks in {res['script']} and re-run build"
            )
            return emit(
                "pass" if ok else "fail",
                f"world prop {res['mode']} {res['name']} [{vstat}]: {res['verdict_summary'] or 'done'} ({res['time_s']}s)",
                nxt,
                **res,
            )
        if args.cmd == "optimize":
            res = run_rbx_build(
                args.target,
                work_dir=args.work,
                props_dir=args.props_dir,
                optimize=True,
            )
            vstat = res.get("verdict_status")
            ok = vstat != "fail"
            return emit(
                "pass" if ok else "fail",
                f"world prop optimize {res['name']} [{vstat}]: {res['verdict_summary'] or 'done'} ({res['time_s']}s)",
                f"lune run kit world prop look {res['name']} sheet && lune run kit world prop publish {res['name']}"
                if ok
                else f"review optimize verdict for {res['name']}",
                **res,
            )
        if args.cmd == "look":
            res = run_rbx_look(
                args.target,
                mode=args.mode,
                work_dir=args.work,
                meshes_dir=args.meshes,
                out_path=args.out,
                part=args.part,
                view=args.view,
                res=args.res,
                samples=args.samples,
                raw=args.raw,
            )
            return emit(
                "pass",
                f"world prop look {args.target} [{res.get('mode', args.mode)}] -> {res.get('out')}",
                f"LOOK at {res.get('out')} before publishing",
                **res,
            )
        if args.cmd == "publish":
            res = world_bridge.publish_rbx_asset(
                args.name,
                prop_build_dir=args.work,
                out_dir=args.out,
                height_studs=args.height,
                prefer_optimized=not args.raw,
            )
            return emit(
                "pass",
                f"world prop publish {res['name']}: {len(res['parts'])} piece(s), {res['tris']} tris -> {res['out_dir']} ({res['time_s']}s)",
                f'place in blueprint via {{ "mesh": {{ "mesh": "{res["name"]}", "pos": [x, y, z] }} }}',
                **res,
            )
        if args.cmd == "manifest":
            res = run_world_manifest(
                args.target,
                meshes_dir=args.meshes,
                props_path=args.props,
                init=args.init,
                out_path=args.out,
            )
            c = res["counts"]
            missing_n = c["missing"] + c["legacy_unverified"]
            return emit(
                "pass",
                f"world prop manifest {res['world']}: {res['total_assets']} asset(s) "
                f"(rbx={c['prop3d_rbx']}, retopo={c['prop3d_retopo']}, scan={c['photogrammetry_scan']}, "
                f"legacy={c['legacy_unverified']}, missing={c['missing']})",
                "all world 3D assets verified" if missing_n == 0 else f"craft/upgrade {missing_n} asset(s) via world prop new/build/publish",
                **res,
            )
        if args.cmd == "make":
            res = build_world_prop(args)
            tag = " (cached)" if res["cached"] else ""
            parts = (res.get("entry") or {}).get("parts") or [res["name"]]
            return emit(
                "pass",
                f"world prop {res['name']}{tag} [{res['route']}]: {len(parts)} piece(s) -> {res['out_dir']} ({res['time_s']}s)",
                f"LOOK at {res['lookdev_sheet']}; place via {{ \"mesh\": {{ \"mesh\": \"{res['name']}\", \"pos\": [x, y, z] }} }}"
                if res.get("lookdev_sheet")
                else f"place via {{ \"mesh\": {{ \"mesh\": \"{res['name']}\", \"pos\": [x, y, z] }} }}",
                **res,
            )
        if args.cmd == "clean":
            res = run_clean(args.input, args.output, denoise=args.denoise, inner_wall=args.inner_wall, round_body=args.round_body, staves=args.staves, faces=args.faces)
            return emit("pass", f"world prop clean: {args.output} ({res.get('faces_out', '?')} faces)", f"next: world prop retopo {args.output} <out.glb>", **res)
        if args.cmd == "retopo":
            res = run_retopo(args.input, args.output, quads=args.quads, remesher=args.remesher, size=args.size, no_normal=args.no_normal)
            return emit("pass", res.get("summary") or f"world prop retopo -> {args.output}", f"next: world prop lookdev {args.output}", **res)
        if args.cmd == "sharpen":
            views = [v.strip() for v in args.views.split(",") if v.strip()]
            res = run_sharpen(args.input, args.output, about=args.about, work_dir=args.work, views=views, size=args.size, seed=args.seed)
            return emit("pass", res.get("summary") or f"world prop sharpen -> {args.output}", f"next: world prop lookdev {args.output}", **res)
        if args.cmd == "lookdev":
            model_path = _resolve_target_model(args.target, args.meshes)
            stem = os.path.splitext(os.path.basename(model_path))[0]
            out_png = args.out or os.path.join("build", "worldprops", stem, "lookdev_sheet.png")
            res = run_lookdev(model_path, out_png, tile=args.tile, samples=args.samples)
            return emit("pass", res.get("summary") or f"lookdev -> {out_png}", res.get("next_action") or f"LOOK at {out_png}", **res)
        if args.cmd == "check":
            model_path = _resolve_target_model(args.target, args.meshes)
            res = run_check(model_path, max_tris=args.max_tris, require_manifold=args.require_manifold, out_json=args.out)
            return emit(res.get("status", "fail"), res.get("summary", "prop check finished"), res.get("next_action", "review report"), **res)
        if args.cmd == "cad":
            make_argv = [
                "make",
                args.name,
                "--cad",
                args.script,
                "--height",
                str(args.height),
                "--route",
                "cad",
                "--fillet-mm",
                str(args.fillet_mm),
                "--out",
                args.out,
                "--work",
                args.work,
            ]
            if args.no_lookdev:
                make_argv.append("--no-lookdev")
            if args.force:
                make_argv.append("--force")
            return main(make_argv)
        return emit("fail", f"unknown world prop subcommand: {args.cmd}", "use new|build|optimize|look|publish|manifest|make|clean|retopo|sharpen|lookdev|check|cad")
    except SystemExit as exc:
        return int(exc.code) if isinstance(exc.code, int) else 2
    except Exception as exc:
        return emit("fail", f"world prop failed: {exc}", "lune run kit world prop <new|build|optimize|look|publish|manifest|make|clean|retopo|sharpen|lookdev|check|cad> --help")


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
