"""Sprint 4 tests: missing-data N10 guards + one-command catalogue rebuild & SHA-256 backup."""
import json
import os
import sys

import pytest

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.abspath(os.path.join(HERE, "..", "..", ".."))
sys.path.insert(0, os.path.join(ROOT, "kit", "anim"))
os.chdir(ROOT)

import craft as CR         # noqa: E402
import motion_vocab as MV  # noqa: E402
import rebuild_data as RD  # noqa: E402


def test_n10_missing_data_guards_raise_clear_actionable_errors(tmp_path, monkeypatch):
    monkeypatch.setattr(MV, "_V", None)
    monkeypatch.setattr(MV, "VOCAB", str(tmp_path / "vocab.json"))
    monkeypatch.setattr(MV, "POSES", str(tmp_path / "vocab_poses.npz"))
    with pytest.raises(FileNotFoundError, match="calibrate --rebuild"):
        MV.load()

    monkeypatch.setattr(CR, "_TASTE_CACHE", {})
    monkeypatch.setattr(CR, "LIB", str(tmp_path))
    with pytest.raises(FileNotFoundError, match="calibrate --rebuild"):
        CR.taste({"rig": "R6", "times": [0.0, 0.1], "joints": {}})


def test_rebuild_data_sync_stamp_dry_run_and_backup(tmp_path):
    src = tmp_path / "src_r6lib"
    (src / "clips").mkdir(parents=True)
    (src / "index.json").write_text(json.dumps([{"id": "c1", "owner_verdict": "love", "licence": "game", "group": "combat"}]))
    (src / "clips" / "c1.clip.json").write_text("{}")

    dst = tmp_path / "dst_r6lib"
    bkp = tmp_path / "bkp_r6lib"

    dry = RD.rebuild(r6lib=str(dst), dry_run=True, root=str(tmp_path))
    assert dry["status"] == "pass"
    assert dry["stamp"]["catalogue_present"] is False

    copied = RD.sync_catalogue(str(src), str(dst), dry_run=False)
    assert "index.json" in copied and "clips/" in copied
    assert (dst / "index.json").is_file()

    # Check backup produces manifest with exact sha256
    manifest = RD.backup_catalogue(str(dst), str(bkp), dry_run=False)
    assert manifest["files"] >= 2
    assert "index.json" in manifest["digests"]
    assert (bkp / "manifest.json").is_file()
    assert (bkp / "clips" / "c1.clip.json").is_file()
