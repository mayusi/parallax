"""hero_gen.py -- Local GPU 3D Hero Prop Bridge for Parallax World Pipeline.

Turns a prompt, reference image, or prebuilt GLB/glTF mesh into a full-PBR
Parallax world mesh registered in `<out>/meshes.json`:

    prompt  --> FLUX.2 klein 4B (kit/gen/vision3.py concept --sheet single)
    image   --> BiRefNet RGBA cutout (kit/vision/run.py cutout --rgba)
    cutout  --> TRELLIS.2-4B local GPU mesh + PBR maps (kit/gen/trellis2_run.py)
    glb     --> Blender full-PBR world importer (kit/world/import_blender.py)

Usage:
    python kit/world/hero_gen.py <Name>
        (--glb <file.glb> | --image <img.png> | --prompt "<description>")
        --height <studs>
        [--max-tris 16000] [--tex-res 1024] [--seed 7]
        [--res 512|1024] [--faces 200000]
        [--out build/worldmeshes] [--work build/worldheroes] [--force]
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import subprocess
import sys
import time
from typing import Any

HERE = os.path.dirname(os.path.abspath(__file__))
KIT_DIR = os.path.dirname(HERE)
REPO_ROOT = os.path.dirname(KIT_DIR)
if KIT_DIR not in sys.path:
    sys.path.insert(0, KIT_DIR)

import blender_path  # noqa: E402

SCHEMA_VERSION = "hero_gen_v1"
NAME_RE = re.compile(r"^[A-Za-z0-9_]+$")
DEFAULT_CACHE_ROOT = os.path.join(os.path.expanduser("~"), ".cache", "roblox-kit")


def emit(status: str, summary: str, next_action: str, **extra: Any) -> int:
    payload = {"status": status, "summary": summary, "next_action": next_action}
    payload.update(extra)
    print(json.dumps(payload), flush=True)
    return 0 if status == "pass" else 1


def resolve_env_python(env_name: str, env_override_var: str | None = None) -> str | None:
    """Locate a dedicated local conda/venv Python under ~/.cache/roblox-kit/envs/<env_name>."""
    if env_override_var:
        override = os.environ.get(env_override_var)
        if override and os.path.isfile(override):
            return os.path.abspath(override)
    cache_root = os.environ.get("KIT_CACHE_ROOT") or DEFAULT_CACHE_ROOT
    env_dir = os.path.join(cache_root, "envs", env_name)
    candidates = [
        os.path.join(env_dir, "Scripts", "python.exe"),
        os.path.join(env_dir, "bin", "python"),
        os.path.join(env_dir, "python.exe"),
    ]
    for cand in candidates:
        if os.path.isfile(cand):
            return os.path.abspath(cand)
    return None


def image_has_alpha(image_path: str) -> bool:
    """Return True if the image already has a meaningful transparent background cutout."""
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


def compute_cache_key(
    name: str,
    mode: str,
    source_value: str,
    height: float,
    max_tris: int,
    tex_res: int,
    seed: int,
    res: int,
    faces: int,
) -> str:
    payload: dict[str, Any] = {
        "schema": SCHEMA_VERSION,
        "name": name,
        "mode": mode,
        "height": round(float(height), 4),
        "max_tris": int(max_tris),
        "tex_res": int(tex_res),
        "seed": int(seed),
        "res": int(res),
        "faces": int(faces),
    }
    if mode in ("glb", "image"):
        payload["source_sha256"] = _sha256_file(source_value)
    else:
        payload["prompt"] = source_value.strip()
    raw = json.dumps(payload, sort_keys=True).encode("utf-8")
    return hashlib.sha256(raw).hexdigest()


def _mesh_outputs_present(out_dir: str, name: str) -> dict[str, Any] | None:
    reg_path = os.path.join(out_dir, "meshes.json")
    if not os.path.isfile(reg_path):
        return None
    try:
        with open(reg_path, "r", encoding="utf-8") as fh:
            reg = json.load(fh)
    except Exception:
        return None
    entry = reg.get(name)
    if not isinstance(entry, dict):
        return None
    parts = entry.get("parts") or [name]
    for part_name in parts:
        part_entry = reg.get(part_name)
        if not isinstance(part_entry, dict):
            return None
        mesh_json = os.path.join(out_dir, f"{part_name}.mesh.json")
        fbx_path = os.path.join(out_dir, f"{part_name}.fbx")
        if not (os.path.isfile(mesh_json) and os.path.isfile(fbx_path)):
            return None
    return entry


def _run_step(label: str, cmd: list[str], cwd: str | None = None) -> None:
    proc = subprocess.run(
        cmd,
        cwd=cwd or REPO_ROOT,
        capture_output=True,
        text=True,
        check=False,
    )
    if proc.returncode != 0:
        tail = ((proc.stderr or "") + "\n" + (proc.stdout or "")).strip().splitlines()[-15:]
        detail = "\n".join(tail) if tail else f"exit code {proc.returncode}"
        raise RuntimeError(f"{label} failed (exit {proc.returncode}):\n{detail}")


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    p = argparse.ArgumentParser(
        prog="hero_gen.py",
        description="Build a full-PBR Parallax world hero mesh from a GLB, image, or text prompt.",
    )
    p.add_argument("name", help="World mesh name (letters, digits, underscores)")
    src = p.add_mutually_exclusive_group(required=True)
    src.add_argument("--glb", help="Path to an existing .glb or .gltf model")
    src.add_argument("--image", help="Path to a concept/reference PNG/JPG image")
    src.add_argument("--prompt", help="Text description for local FLUX.2 klein 4B concept generation")
    p.add_argument("--height", type=float, required=True, help="Target uniform height in Roblox studs")
    p.add_argument("--max-tris", type=int, default=16000, help="Triangle cap for world import (default: 16000)")
    p.add_argument("--tex-res", type=int, default=1024, help="Max PBR texture resolution in px (default: 1024)")
    p.add_argument("--seed", type=int, default=7, help="Deterministic seed for concept and 3D generation (default: 7)")
    p.add_argument("--res", type=int, choices=(512, 1024), default=512, help="TRELLIS.2 voxel resolution (default: 512)")
    p.add_argument("--faces", type=int, default=80000, help="Pre-decimation TRELLIS.2 face target (default: 80000)")
    p.add_argument("--out", default="build/worldmeshes", help="Output worldmeshes directory (default: build/worldmeshes)")
    p.add_argument("--work", default="build/worldheroes", help="Working cache directory (default: build/worldheroes)")
    p.add_argument("--force", action="store_true", help="Ignore cached hero stamp and rebuild from scratch")
    return p.parse_args(argv)


def build_hero_prop(args: argparse.Namespace) -> dict[str, Any]:
    t0 = time.time()
    name = args.name.strip()
    if not NAME_RE.match(name):
        raise ValueError(f"Invalid hero name '{name}': use only letters, digits, and underscores")
    if args.height <= 0:
        raise ValueError(f"--height must be > 0 studs (got {args.height})")
    if args.max_tris < 100:
        raise ValueError(f"--max-tris must be >= 100 (got {args.max_tris})")

    if args.glb:
        mode = "glb"
        source_val = os.path.abspath(args.glb)
        if not os.path.isfile(source_val):
            raise FileNotFoundError(f"GLB/glTF file not found: {source_val}")
    elif args.image:
        mode = "image"
        source_val = os.path.abspath(args.image)
        if not os.path.isfile(source_val):
            raise FileNotFoundError(f"Image file not found: {source_val}")
    else:
        mode = "prompt"
        source_val = args.prompt.strip()
        if not source_val:
            raise ValueError("--prompt cannot be empty")

    out_dir = os.path.abspath(args.out)
    work_dir = os.path.abspath(args.work)
    os.makedirs(out_dir, exist_ok=True)
    os.makedirs(work_dir, exist_ok=True)

    cache_key = compute_cache_key(
        name=name,
        mode=mode,
        source_value=source_val,
        height=args.height,
        max_tris=args.max_tris,
        tex_res=args.tex_res,
        seed=args.seed,
        res=args.res,
        faces=args.faces,
    )
    stamp_path = os.path.join(work_dir, f"{name}.hero.json")

    if not args.force and os.path.isfile(stamp_path):
        try:
            with open(stamp_path, "r", encoding="utf-8") as fh:
                prev = json.load(fh)
            if prev.get("cache_key") == cache_key:
                entry = _mesh_outputs_present(out_dir, name)
                if entry is not None:
                    return {
                        "name": name,
                        "mode": mode,
                        "cached": True,
                        "cache_key": cache_key,
                        "out_dir": out_dir.replace("\\", "/"),
                        "work_dir": work_dir.replace("\\", "/"),
                        "entry": entry,
                        "time_s": round(time.time() - t0, 2),
                    }
        except Exception:
            pass

    stages: list[dict[str, Any]] = []
    concept_path: str | None = None
    cutout_path: str | None = None
    glb_path: str | None = None

    if mode == "glb":
        glb_path = source_val
    else:
        # Stage 1 (optional): text prompt -> FLUX.2 klein 4B single studio concept PNG
        if mode == "prompt":
            diffusers_py = resolve_env_python("diffusers", "KIT_DIFFUSERS_PYTHON")
            if not diffusers_py:
                raise RuntimeError(
                    "Local diffusers Python env not found (~/.cache/roblox-kit/envs/diffusers). "
                    "Pass --image or --glb, or install the local vision/diffusers environment."
                )
            concept_path = os.path.join(work_dir, f"{name}.concept.png")
            s_t0 = time.time()
            _run_step(
                "flux2-concept",
                [
                    diffusers_py,
                    os.path.join(REPO_ROOT, "kit", "gen", "vision3.py"),
                    "concept",
                    source_val,
                    "--sheet",
                    "single",
                    "--seed",
                    str(args.seed),
                    "-o",
                    concept_path,
                ],
            )
            stages.append({"stage": "concept", "out": concept_path.replace("\\", "/"), "time_s": round(time.time() - s_t0, 2)})
            src_image = concept_path
        else:
            src_image = source_val

        # Stage 2: ensure clean RGBA cutout via local BiRefNet
        if image_has_alpha(src_image):
            cutout_path = src_image
            stages.append({"stage": "cutout", "skipped": True, "out": cutout_path.replace("\\", "/")})
        else:
            vision_py = os.environ.get("KIT_VISION_PYTHON") or sys.executable
            mask_path = os.path.join(work_dir, f"{name}.mask.png")
            rgba_path = os.path.join(work_dir, f"{name}.mask_rgba.png")
            s_t0 = time.time()
            _run_step(
                "birefnet-cutout",
                [
                    vision_py,
                    os.path.join(REPO_ROOT, "kit", "vision", "run.py"),
                    "cutout",
                    src_image,
                    "-o",
                    mask_path,
                    "--rgba",
                ],
            )
            if not os.path.isfile(rgba_path):
                raise RuntimeError(f"BiRefNet cutout did not produce expected RGBA file: {rgba_path}")
            cutout_path = rgba_path
            stages.append({"stage": "cutout", "out": cutout_path.replace("\\", "/"), "time_s": round(time.time() - s_t0, 2)})

        # Stage 3: TRELLIS.2-4B local GPU 3D mesh + PBR generation
        trellis_py = resolve_env_python("trellis2", "KIT_TRELLIS2_PYTHON")
        if not trellis_py:
            raise RuntimeError(
                "Local TRELLIS.2 Python env not found (~/.cache/roblox-kit/envs/trellis2). "
                "Pass --glb to import an existing 3D model, or set up the trellis2 env."
            )
        glb_path = os.path.join(work_dir, f"{name}.gen.glb")
        s_t0 = time.time()
        _run_step(
            "trellis2-3d",
            [
                trellis_py,
                os.path.join(REPO_ROOT, "kit", "gen", "trellis2_run.py"),
                cutout_path,
                glb_path,
                "--seed",
                str(args.seed),
                "--faces",
                str(args.faces),
                "--texture",
                str(args.tex_res),
                "--res",
                str(args.res),
            ],
        )
        if not os.path.isfile(glb_path):
            raise RuntimeError(f"TRELLIS.2 did not write expected GLB: {glb_path}")
        stages.append({"stage": "trellis2", "out": glb_path.replace("\\", "/"), "time_s": round(time.time() - s_t0, 2)})

    # Stage 4: Blender full-PBR import into build/worldmeshes
    blender_exe = blender_path.find_blender()
    if not blender_exe:
        raise RuntimeError("Blender executable not found (configure kit/blender_path.py or BLENDER_EXE)")

    import_list_path = os.path.join(work_dir, f"{name}.import.json")
    import_spec = [
        {
            "name": name,
            "file": os.path.abspath(glb_path),
            "height": float(args.height),
            "maxTris": int(args.max_tris),
            "texRes": int(args.tex_res),
            "recentre": True,
        }
    ]
    with open(import_list_path, "w", encoding="utf-8") as fh:
        json.dump(import_spec, fh, indent=2)

    s_t0 = time.time()
    _run_step(
        "blender-import",
        [
            blender_exe,
            "-b",
            "--factory-startup",
            "--python-exit-code",
            "2",
            "-P",
            os.path.join(REPO_ROOT, "kit", "world", "import_blender.py"),
            "--",
            import_list_path,
            out_dir,
        ],
    )
    stages.append({"stage": "import", "out": out_dir.replace("\\", "/"), "time_s": round(time.time() - s_t0, 2)})

    entry = _mesh_outputs_present(out_dir, name)
    if entry is None:
        raise RuntimeError(f"import_blender.py finished but '{name}' is missing from {out_dir}/meshes.json")

    stamp = {
        "schema": SCHEMA_VERSION,
        "name": name,
        "mode": mode,
        "cache_key": cache_key,
        "height": float(args.height),
        "max_tris": int(args.max_tris),
        "tex_res": int(args.tex_res),
        "seed": int(args.seed),
        "res": int(args.res),
        "faces": int(args.faces),
        "concept": concept_path.replace("\\", "/") if concept_path else None,
        "cutout": cutout_path.replace("\\", "/") if cutout_path else None,
        "glb": glb_path.replace("\\", "/") if glb_path else None,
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
        "cached": False,
        "cache_key": cache_key,
        "out_dir": out_dir.replace("\\", "/"),
        "work_dir": work_dir.replace("\\", "/"),
        "concept": stamp["concept"],
        "cutout": stamp["cutout"],
        "glb": stamp["glb"],
        "stages": stages,
        "entry": entry,
        "time_s": stamp["time_s"],
    }


def main(argv: list[str] | None = None) -> int:
    try:
        args = parse_args(argv)
        res = build_hero_prop(args)
        cached_tag = " (cached)" if res["cached"] else ""
        parts = (res.get("entry") or {}).get("parts") or [res["name"]]
        return emit(
            "pass",
            f"world hero {res['name']}{cached_tag}: {len(parts)} piece(s), height={args.height:g} studs -> {res['out_dir']} ({res['time_s']}s)",
            f'place in blueprint via {{ "mesh": {{ "mesh": "{res["name"]}", "pos": [x, y, z], "height": {args.height:g} }} }}',
            **res,
        )
    except SystemExit as exc:
        return int(exc.code) if isinstance(exc.code, int) else 2
    except Exception as exc:
        return emit(
            "fail",
            f"world hero failed: {exc}",
            'usage: lune run kit world hero <Name> (--glb <file> | --image <png> | --prompt "<desc>") --height <studs>',
        )


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
