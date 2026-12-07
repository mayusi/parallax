"""paths.py -- Centralized path & environment resolution for kit/world/prop3d/.

Reads shared local model weights, Python virtualenvs, and Instant Meshes binary
under ~/.cache/roblox-kit/ read-only while keeping all World 3D prop scripts
100% decoupled from the standalone Parallax 3D pipeline.
"""

from __future__ import annotations

import os
import shutil
import sys

COPIED_FROM_3D_COMMIT = "342c332"

PROP3D_DIR = os.path.dirname(os.path.abspath(__file__))
WORLD_DIR = os.path.dirname(PROP3D_DIR)
KIT_DIR = os.path.dirname(WORLD_DIR)
REPO_ROOT = os.path.dirname(KIT_DIR)

BUILDER_DIR = os.path.join(PROP3D_DIR, "builder")
ENGINES_DIR = os.path.join(PROP3D_DIR, "engines")
MESH_DIR = os.path.join(PROP3D_DIR, "mesh")
CAD_DIR = os.path.join(PROP3D_DIR, "cad")
QA_DIR = os.path.join(PROP3D_DIR, "qa")

DEFAULT_CACHE_ROOT = os.path.join(os.path.expanduser("~"), ".cache", "roblox-kit")

if KIT_DIR not in sys.path:
    sys.path.insert(0, KIT_DIR)

import blender_path  # noqa: E402


def cache_root() -> str:
    return os.environ.get("KIT_CACHE_ROOT") or DEFAULT_CACHE_ROOT


def find_blender() -> str | None:
    return blender_path.find_blender()


def resolve_env_python(env_name: str, env_override_var: str | None = None) -> str | None:
    """Locate a local Python executable under ~/.cache/roblox-kit/envs/<env_name>."""
    if env_override_var:
        override = os.environ.get(env_override_var)
        if override and os.path.isfile(override):
            return os.path.abspath(override)
    env_dir = os.path.join(cache_root(), "envs", env_name)
    for cand in (
        os.path.join(env_dir, "Scripts", "python.exe"),
        os.path.join(env_dir, "bin", "python"),
        os.path.join(env_dir, "python.exe"),
    ):
        if os.path.isfile(cand):
            return os.path.abspath(cand)
    return None


def find_instant_meshes() -> str | None:
    """Locate the local BSD-3 Instant Meshes binary if built/installed."""
    forced = os.environ.get("KIT_INSTANT_MESHES")
    if forced:
        return os.path.abspath(forced) if os.path.isfile(forced) else None
    base = os.path.join(cache_root(), "src", "instant-meshes", "build")
    for cand in (
        os.path.join(base, "Release", "Instant Meshes.exe"),
        os.path.join(base, "Instant Meshes"),
        os.path.join(base, "Instant Meshes.app", "Contents", "MacOS", "Instant Meshes"),
    ):
        if os.path.isfile(cand):
            return os.path.abspath(cand)
    return shutil.which("instant-meshes") or shutil.which("Instant Meshes")


def vision_cutout_script() -> str:
    """Read-only path to the kit's local offline BiRefNet cutout runner."""
    return os.path.join(KIT_DIR, "vision", "run.py")


def world_importer_script() -> str:
    return os.path.join(WORLD_DIR, "import_blender.py")
