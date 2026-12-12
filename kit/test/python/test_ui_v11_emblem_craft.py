"""Tests for Parallax UI v11 Pillar 2 — AAA Emblems (emblem.py + emblem_blender.py)."""

from __future__ import annotations

import json
import sys
from pathlib import Path

import numpy as np
import pytest
from PIL import Image

ROOT = Path(__file__).resolve().parents[3]
UI_DIR = ROOT / "kit" / "ui"
KIT_DIR = ROOT / "kit"
if str(UI_DIR) not in sys.path:
    sys.path.insert(0, str(UI_DIR))
if str(KIT_DIR) not in sys.path:
    sys.path.insert(0, str(KIT_DIR))

import emblem  # noqa: E402
from blender_path import find_blender  # noqa: E402


# --------------------------------------------------------------------------- Helpers
def _opaque_fraction(img: Image.Image, thresh: int = 24) -> float:
    a = np.asarray(img.convert("RGBA").getchannel("A"))
    return float((a > thresh).mean())


def _has_clear_corners(img: Image.Image) -> bool:
    a = np.asarray(img.convert("RGBA").getchannel("A"))
    return all(int(c) < 16 for c in (a[0, 0], a[0, -1], a[-1, 0], a[-1, -1]))


# --------------------------------------------------------------------------- 1. Real Blender Cycles 3D Relief Test
@pytest.mark.skipif(find_blender() is None, reason="Blender binary not installed")
def test_emblem_cycles_live_gold_shield_sword_384(tmp_path: Path, capsys: pytest.CaptureFixture[str]):
    """Live headless Blender Cycles render of a 3D sculpted shield + sword + gold crest at 384x384."""
    art_root = tmp_path / "art"
    rc = emblem.main([
        "reliquary/gold_crest",
        "--engine", "cycles",
        "--backing", "shield",
        "--border", "riveted",
        "--charge", "sword",
        "--ribbon", "VANGUARD",
        "--stars", "1",
        "--tiers", "gold",
        "--size", "384",
        "--samples", "12",
        "--art", str(art_root),
    ])
    assert rc == 0
    payload = json.loads(capsys.readouterr().out.strip().splitlines()[-1])
    assert payload["status"] == "pass"
    assert payload["engine"] == "cycles"
    assert payload["backend"] == "blender_cycles"
    assert payload["tiers"] == ["gold"]

    out_dir = art_root / "reliquary"
    gold_png = out_dir / "gold_crest_gold.png"
    sheet_png = out_dir / "gold_crest_tiers.png"
    side_json = out_dir / "gold_crest.emblem.json"
    assert gold_png.is_file()
    assert sheet_png.is_file()
    assert side_json.is_file()

    # Verify non-empty RGBA, transparent corners, and rich 3D Cycles shading variance
    im = Image.open(gold_png).convert("RGBA")
    assert im.size == (384, 384)
    cov = _opaque_fraction(im)
    assert 0.25 < cov < 0.85, f"unexpected Cycles emblem coverage {cov:.3f}"
    assert _has_clear_corners(im), "Cycles emblem corners must stay transparent"

    arr = np.asarray(im, dtype=np.float32)
    fg = arr[..., 3] > 24
    rgb_fg = arr[..., :3][fg]
    luma_fg = 0.2126 * rgb_fg[:, 0] + 0.7152 * rgb_fg[:, 1] + 0.0722 * rgb_fg[:, 2]
    assert float(rgb_fg.std()) > 28.0, "3D Cycles emblem should have rich metallic/enamel shading variance"
    assert float(np.percentile(luma_fg, 95) - np.percentile(luma_fg, 5)) > 110.0, "expected strong Cycles highlight-to-shadow dynamic range"

    # Verify .emblem.json sidecar marks engine="cycles" cleanly
    side = json.loads(side_json.read_text(encoding="utf-8"))
    assert side["route"] == "emblem"
    assert side["engine"] == "cycles"
    assert side["samples"] == 12
    assert side["tier_files"] == {"gold": "gold_crest_gold.png"}
    assert side["per_tier"]["gold"]["mesh_count"] >= 20
    assert side["per_tier"]["gold"]["triangle_count"] >= 4000


# --------------------------------------------------------------------------- 2. Hybrid Dry-Run Wiring & Blueprint Tests
def test_emblem_hybrid_dry_run_tiers_and_wiring(tmp_path: Path, capsys: pytest.CaptureFixture[str]):
    """--engine hybrid --dry-run validates blueprint mask, tier evolution prompts, FLUX/Qwen wiring & .emblem.json schema."""
    art_root = tmp_path / "art"
    tiers_arg = "bronze,silver,gold,crimson,mythic"
    rc = emblem.main([
        "reliquary/rank_ladder",
        "--engine", "hybrid",
        "--backing", "shield",
        "--border", "filigree",
        "--charge", "sword",
        "--ribbon", "SOVEREIGN",
        "--tiers", tiers_arg,
        "--size", "512",
        "--dry-run",
        "--art", str(art_root),
    ])
    assert rc == 0
    payload = json.loads(capsys.readouterr().out.strip().splitlines()[-1])
    assert payload["status"] == "pass"
    assert payload["dry_run"] is True
    assert payload["engine"] == "hybrid"

    # Blueprint mask generated & validated internally (never shipped as final art)
    bp = payload["blueprint"]
    assert bp["shipped_as_final_art"] is False
    assert bp["size"][0] >= 128 and bp["size"][1] >= 128
    assert 0.15 < bp["coverage"] < 0.85

    # Wiring validates paint.py (FLUX/SDXL), qwen_edit.py, BiRefNet, Real-ESRGAN, typecraft.py, comp.py
    wiring = payload["wiring"]
    assert wiring["paint_module"] == "kit/ui/paint.py"
    assert wiring["master_painter"] in ("flux", "sdxl", "qwen")
    assert wiring["qwen_edit_script"] == "kit/gen/qwen_edit.py"
    assert wiring["cutout"] == "birefnet"
    assert wiring["upscale"] == "realesrgan-x4plus"
    assert wiring["ribbon_lettering"] == "kit/ui/typecraft.py"
    assert wiring["post_fx"] == "kit/ui/comp.py"

    # Rich AAA master prompt & distinct per-tier Qwen evolution prompts
    mp = payload["master_prompt"].lower()
    assert "pure black background" in mp
    assert "no text" in mp
    assert "broadsword" in mp or "sword" in mp
    assert "beveled" in mp

    tprompts = payload["tier_prompts"]
    expected_tiers = ["bronze", "silver", "gold", "crimson", "mythic"]
    assert list(tprompts.keys()) == expected_tiers
    assert len(set(tprompts.values())) == 5
    assert "bronze" in tprompts["bronze"].lower()
    assert "silver" in tprompts["silver"].lower() or "blued steel" in tprompts["silver"].lower()
    assert "laurel" in tprompts["gold"].lower()
    assert "crimson" in tprompts["crimson"].lower() and "wings" in tprompts["crimson"].lower()
    assert "mythic" in tprompts["mythic"].lower() or "celestial" in tprompts["mythic"].lower()

    # Planned .emblem.json schema validation
    ps = payload["planned_sidecar"]
    assert ps["route"] == "emblem"
    assert ps["engine"] == "hybrid"
    assert ps["kind"] == "emblem_tiers"
    assert ps["tier_evolver"] == "qwen-image-edit-2511"
    assert ps["tiers"] == expected_tiers
    assert ps["contact_sheet"] == "rank_ladder_tiers.png"
    assert set(ps["tier_files"].keys()) == set(expected_tiers)


def test_emblem_blueprint_guide_pure_black_bg_and_no_ribbon_text():
    """Internal hybrid blueprint guide produces clean grayscale relief on pure black without text."""
    bp = emblem.build_blueprint_guide(
        {"backing": "shield", "border": "riveted", "charge": "crown", "ribbon": "SHOULD_NOT_RENDER"},
        size=256,
        backend="python",
    )
    assert bp.mode == "RGB"
    assert bp.size == (256, 256)
    arr = np.asarray(bp)
    # Grayscale channels identical
    assert np.array_equal(arr[..., 0], arr[..., 1]) and np.array_equal(arr[..., 1], arr[..., 2])
    # Pure black corners
    for cy, cx in ((0, 0), (0, 255), (255, 0), (255, 255)):
        assert int(arr[cy, cx, 0]) == 0
    # Non-empty central relief mass
    assert float((arr[..., 0] > 24).mean()) > 0.20


# --------------------------------------------------------------------------- 3. SVG Engine Sidecar & Auto-Resolution Tests
def test_emblem_svg_engine_marks_sidecar_cleanly(tmp_path: Path, capsys: pytest.CaptureFixture[str]):
    """--engine svg writes \"engine\": \"svg\" cleanly into <piece>.emblem.json."""
    art_root = tmp_path / "art"
    rc = emblem.main([
        "reliquary/ci_fallback",
        "--engine", "svg",
        "--backing", "octagon",
        "--border", "bevel",
        "--charge", "star",
        "--size", "192",
        "--backend", "python",
        "--art", str(art_root),
    ])
    assert rc == 0
    payload = json.loads(capsys.readouterr().out.strip().splitlines()[-1])
    assert payload["status"] == "pass"
    assert payload["engine"] == "svg"

    out_png = art_root / "reliquary" / "ci_fallback.png"
    side_json = art_root / "reliquary" / "ci_fallback.emblem.json"
    assert out_png.is_file()
    assert side_json.is_file()

    side = json.loads(side_json.read_text(encoding="utf-8"))
    assert side["route"] == "emblem"
    assert side["engine"] == "svg"
    assert side["size"] == [192, 192]


def test_emblem_auto_engine_priority_fallback(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    """resolve_auto_engine picks hybrid -> cycles -> svg strictly in priority order."""
    # 1. Empty models dir + Blender available -> cycles
    empty_models = tmp_path / "empty_models"
    empty_models.mkdir()
    monkeypatch.setattr(emblem, "find_blender", lambda: "/fake/blender")
    assert emblem.resolve_auto_engine(models_dir=str(empty_models)) == "cycles"

    # 2. Empty models dir + no Blender -> svg
    monkeypatch.setattr(emblem, "find_blender", lambda: None)
    assert emblem.resolve_auto_engine(models_dir=str(empty_models)) == "svg"

    # 3. Cached FLUX.2 model -> hybrid (even without Blender)
    flux_dir = empty_models / "flux2-klein-4b"
    flux_dir.mkdir()
    (flux_dir / "model_index.json").write_text("{}", encoding="utf-8")
    assert emblem.resolve_auto_engine(models_dir=str(empty_models)) == "hybrid"
