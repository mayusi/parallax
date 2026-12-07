"""Tests for Phase V3: high-detail stratified rock/cliff geology in meshes_blender.py
and Poly Haven CC0 photogrammetry pack discovery/import in polyhaven_pack.py."""

import json
import os
import subprocess
import sys

import pytest

REPO = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", "..", ".."))
sys.path.insert(0, os.path.join(REPO, "kit"))
sys.path.insert(0, os.path.join(REPO, "kit", "world"))

from blender_path import find_blender  # noqa: E402
import polyhaven_pack  # noqa: E402


def test_high_res_rock_and_cliff_geology_with_uvs(tmp_path):
    blender = find_blender()
    if not blender:
        pytest.skip("Blender not installed")

    recipes = tmp_path / "rock_recipes.json"
    out_dir = tmp_path / "meshes"
    recipes.write_text(
        json.dumps(
            [
                {"name": "hq_cliff", "kind": "cliff", "seed": 5, "size": [30, 42, 18], "roughness": 0.7, "strata": 0.65, "scan": "Rock051"},
                {"name": "hq_boulder", "kind": "rock", "seed": 9, "size": [14, 10, 12], "roughness": 0.6, "scan": "Rock064"},
                {"name": "legacy_rock", "kind": "rock", "seed": 3, "size": [10, 7, 9], "lowpoly": True},
            ]
        ),
        encoding="utf-8",
    )
    res = subprocess.run(
        [blender, "-b", "--factory-startup", "--python-exit-code", "2", "-P", os.path.join(REPO, "kit", "world", "meshes_blender.py"), "--", str(recipes), str(out_dir)],
        capture_output=True,
        text=True,
    )
    assert res.returncode == 0, res.stderr + "\n" + res.stdout
    reg = json.loads((out_dir / "meshes.json").read_text(encoding="utf-8"))
    assert reg["hq_cliff"]["tris"] >= 3000
    assert reg["hq_cliff"]["scan"] == "Rock051"
    assert reg["hq_boulder"]["tris"] >= 2000
    assert reg["hq_boulder"]["scan"] == "Rock064"
    assert reg["legacy_rock"]["tris"] < 1200


def test_polyhaven_discovery_and_optional_local_import(tmp_path):
    # Synthetic cache discovery test (works offline in any CI)
    fake_cache = tmp_path / "ph"
    (fake_cache / "rock_face_01").mkdir(parents=True)
    (fake_cache / "rock_face_01" / "rock_face_01_2k.gltf").write_text("{}", encoding="utf-8")
    (fake_cache / "rock_moss_set_01").mkdir(parents=True)
    (fake_cache / "rock_moss_set_01" / "rock_moss_set_01_2k.gltf").write_text("{}", encoding="utf-8")

    found = polyhaven_pack.discover_polyhaven_scans(cache_dir=str(fake_cache))
    assert [s["name"] for s in found] == ["ph_rock_face_01", "ph_rock_moss_set_01"]
    assert found[0]["split"] is False
    assert found[1]["split"] is True

    # If real local Poly Haven scans exist on this machine, verify real full-PBR import of rock_face_01!
    real_scans = polyhaven_pack.discover_polyhaven_scans()
    if any(s["id"] == "rock_face_01" for s in real_scans) and find_blender():
        out = tmp_path / "real_ph"
        res = polyhaven_pack.import_polyhaven_pack(out_dir=str(out), only=["rock_face_01"], max_tris=6000, tex_res=512)
        assert res["status"] == "pass", res
        reg = json.loads((out / "meshes.json").read_text(encoding="utf-8"))
        assert "ph_rock_face_01" in reg
        piece = reg[reg["ph_rock_face_01"]["parts"][0]]
        assert "color" in (piece.get("maps") or {})
        assert "normal" in (piece.get("maps") or {})
        assert "roughness" in (piece.get("maps") or {})
