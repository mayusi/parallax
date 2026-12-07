"""pipeline.py -- Unified World-Integrated 3D Prop Crafting Pipeline (kit/world/prop3d/).

Bridges the copied core of the Parallax 3D pipeline (multi-engine 3D synthesis,
guided mesh cleaning/denoising/lathe, Instant Meshes / QuadriFlow pure-quad retopo
with 4-map PBR baking, multi-view FLUX.2 texture sharpening, build123d CAD props,
CoACD convex hulls, and 6-view Cycles lookdev + Roblox QA validation) directly into
Parallax's world mesh registry (`build/worldmeshes/meshes.json`).

Usage:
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


def _run_cmd(label: str, cmd: list[str], cwd: str | None = None, timeout: int = 1800) -> dict[str, Any]:
    proc = subprocess.run(
        cmd,
        cwd=cwd or P.REPO_ROOT,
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
        "qa": qa_res,
        "stages": stages,
        "entry": entry,
        "time_s": stamp["time_s"],
    }


def build_parser() -> argparse.ArgumentParser:
    ap = argparse.ArgumentParser(prog="world prop", description="Parallax World-Integrated 3D Prop Pipeline")
    sub = ap.add_subparsers(dest="cmd", required=True)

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
        return emit("fail", f"unknown world prop subcommand: {args.cmd}", "use make|clean|retopo|sharpen|lookdev|check|cad")
    except SystemExit as exc:
        return int(exc.code) if isinstance(exc.code, int) else 2
    except Exception as exc:
        return emit("fail", f"world prop failed: {exc}", "lune run kit world prop <make|clean|retopo|sharpen|lookdev|check|cad> --help")


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
