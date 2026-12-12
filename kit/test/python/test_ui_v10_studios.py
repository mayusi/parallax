"""Tests for Parallax UI v10 Pillar C — Bespoke GFX Studios (emblem.py, portrait.py, portrait_blender.py)."""

from __future__ import annotations

import json
import os
import sys
from pathlib import Path

import numpy as np
import pytest
from PIL import Image, ImageDraw

ROOT = Path(__file__).resolve().parents[3]
UI_DIR = ROOT / "kit" / "ui"
KIT_DIR = ROOT / "kit"
if str(UI_DIR) not in sys.path:
    sys.path.insert(0, str(UI_DIR))
if str(KIT_DIR) not in sys.path:
    sys.path.insert(0, str(KIT_DIR))

import emblem  # noqa: E402
import portrait  # noqa: E402
from blender_path import find_blender  # noqa: E402


# --------------------------------------------------------------------------- Helpers
def _write_box_obj(lines: list[str], v_offset: int, x0: float, x1: float, y0: float, y1: float, z0: float, z1: float) -> int:
    """Append an axis-aligned watertight box mesh to Wavefront OBJ lines; return next 1-based vertex index."""
    verts = [
        (x0, y0, z0), (x1, y0, z0), (x1, y1, z0), (x0, y1, z0),
        (x0, y0, z1), (x1, y0, z1), (x1, y1, z1), (x0, y1, z1),
    ]
    for vx, vy, vz in verts:
        lines.append(f"v {vx:.4f} {vy:.4f} {vz:.4f}")
    faces = [
        (0, 3, 2, 1), (4, 5, 6, 7),
        (0, 1, 5, 4), (2, 3, 7, 6),
        (0, 4, 7, 3), (1, 2, 6, 5),
    ]
    for f in faces:
        idx = " ".join(str(v_offset + k) for k in f)
        lines.append(f"f {idx}")
    return v_offset + 8


def _write_procedural_sword_obj(path: Path) -> Path:
    """Create a procedural 3D broadsword OBJ (blade + crossguard + grip + pommel, elongated along X)."""
    lines = ["# Procedural v10 Studio Test Broadsword", "o Broadsword"]
    vo = 1
    # Blade (long along X, thin along Z, moderate along Y)
    vo = _write_box_obj(lines, vo, -0.10, 1.35, -0.09, 0.09, -0.025, 0.025)
    # Tapered tip extension
    vo = _write_box_obj(lines, vo, 1.35, 1.62, -0.045, 0.045, -0.015, 0.015)
    # Crossguard (tall along Y)
    vo = _write_box_obj(lines, vo, -0.18, -0.08, -0.36, 0.36, -0.045, 0.045)
    # Grip
    vo = _write_box_obj(lines, vo, -0.56, -0.18, -0.055, 0.055, -0.035, 0.035)
    # Pommel
    vo = _write_box_obj(lines, vo, -0.70, -0.56, -0.10, 0.10, -0.06, 0.06)
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")
    return path


def _opaque_fraction(img: Image.Image, thresh: int = 24) -> float:
    a = np.asarray(img.convert("RGBA").getchannel("A"))
    return float((a > thresh).mean())


def _has_clear_corners(img: Image.Image) -> bool:
    a = np.asarray(img.convert("RGBA").getchannel("A"))
    corners = [a[0, 0], a[0, -1], a[-1, 0], a[-1, -1]]
    return all(int(c) < 16 for c in corners)


def _mean_abs_diff(a: Image.Image, b: Image.Image) -> float:
    arr_a = np.asarray(a.convert("RGBA"), dtype=np.float32)
    arr_b = np.asarray(b.convert("RGBA"), dtype=np.float32)
    return float(np.mean(np.abs(arr_a - arr_b)))


# --------------------------------------------------------------------------- Emblem Lab Tests
def test_emblem_all_six_backings_distinct_and_valid(tmp_path: Path):
    """All 6 heraldic backings render clean RGBA badges with distinct silhouettes & cubic Bezier SVGs."""
    images: dict[str, Image.Image] = {}
    for backing in emblem.BACKINGS:
        recipe = {
            "backing": backing,
            "border": "riveted" if backing != "wax_seal" else "bevel",
            "charge": "crown",
            "color": "#c89b42",
            "accent": "#6a1826",
            "stars": 2,
            "seed": 11,
        }
        svg, pal = emblem.build_emblem_svg(recipe)
        assert "<svg" in svg and "viewBox=\"0 0 512 512\"" in svg
        assert "C " in svg or "Q " in svg or "circle" in svg
        assert pal["metal"].startswith("#")

        img, meta = emblem.render_emblem(recipe, size=192, backend="python")
        assert img.mode == "RGBA"
        assert img.size == (192, 192)
        cov = _opaque_fraction(img)
        assert 0.18 < cov < 0.92, f"unexpected coverage {cov:.3f} for backing {backing}"
        assert _has_clear_corners(img), f"corners should remain transparent for {backing}"
        assert meta["size"] == [192, 192]
        images[backing] = img

    # Every pair of backings must look visually distinct
    names = list(images.keys())
    for i in range(len(names)):
        for j in range(i + 1, len(names)):
            diff = _mean_abs_diff(images[names[i]], images[names[j]])
            assert diff > 6.0, f"backings {names[i]} and {names[j]} look too similar (diff={diff:.2f})"


def test_emblem_borders_charges_and_ribbon_text():
    """All 4 borders, all 6 built-in charges, and curved ribbon lettering via typecraft.py work cleanly."""
    for border in emblem.BORDERS:
        svg, _ = emblem.build_emblem_svg({"backing": "shield", "border": border, "charge": "star"})
        assert "<svg" in svg

    for charge in emblem.CHARGES:
        svg, _ = emblem.build_emblem_svg({"backing": "rosette", "border": "filigree", "charge": charge})
        assert "<svg" in svg

    base_recipe = {"backing": "shield", "border": "filigree", "charge": "sword", "stars": 3}
    im_plain, _ = emblem.render_emblem(base_recipe, size=256, backend="python")
    im_ribbon, _ = emblem.render_emblem({**base_recipe, "ribbon": "VANGUARD"}, size=256, backend="python")
    assert im_ribbon.size == (256, 256)
    assert _mean_abs_diff(im_plain, im_ribbon) > 4.0, "ribbon + typecraft text should visibly alter lower badge"


def test_emblem_custom_png_and_svg_charge(tmp_path: Path):
    """Custom external PNG and SVG charges composite cleanly into the emblem medallion well."""
    # Create custom PNG charge (bright cyan diamond)
    ch_png = tmp_path / "custom_charge.png"
    cim = Image.new("RGBA", (96, 96), (0, 0, 0, 0))
    dr = ImageDraw.Draw(cim)
    dr.polygon([(48, 8), (88, 48), (48, 88), (8, 48)], fill=(40, 240, 255, 255))
    cim.save(ch_png)

    # Create custom SVG charge
    ch_svg = tmp_path / "custom_charge.svg"
    ch_svg.write_text(
        '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 100 100" width="100" height="100">'
        '<circle cx="50" cy="50" r="38" fill="#ff5533" stroke="#ffffff" stroke-width="5"/></svg>',
        encoding="utf-8",
    )

    im_base, _ = emblem.render_emblem({"backing": "octagon", "charge": "star"}, size=192, backend="python")
    im_png, _ = emblem.render_emblem({"backing": "octagon", "charge": str(ch_png)}, size=192, backend="python")
    im_svg, _ = emblem.render_emblem({"backing": "octagon", "charge": str(ch_svg)}, size=192, backend="python")

    assert _mean_abs_diff(im_base, im_png) > 3.0
    assert _mean_abs_diff(im_base, im_svg) > 3.0
    assert _mean_abs_diff(im_png, im_svg) > 2.0


def test_emblem_cli_multi_tier_ladder_and_recipe(tmp_path: Path, capsys: pytest.CaptureFixture[str]):
    """CLI --tiers bronze,silver,gold,mythic with --recipe outputs escalating distinct badges, sheet & sidecar."""
    recipe_path = tmp_path / "crest.emblem.json"
    recipe_path.write_text(
        json.dumps({
            "backing": "shield",
            "border": "riveted",
            "charge": "crown",
            "ribbon": "SOVEREIGN",
            "stars": 1,
            "size": 256,
        }),
        encoding="utf-8",
    )
    art_root = tmp_path / "art"
    rc = emblem.main([
        "reliquary/rank_crest",
        "--recipe", str(recipe_path),
        "--tiers", "bronze,silver,gold,mythic",
        "--size", "256",
        "--backend", "auto",
        "--art", str(art_root),
    ])
    assert rc == 0
    payload = json.loads(capsys.readouterr().out.strip().splitlines()[-1])
    assert payload["status"] == "pass"
    assert payload["tiers"] == ["bronze", "silver", "gold", "mythic"]

    out_dir = art_root / "reliquary"
    tier_imgs: dict[str, Image.Image] = {}
    for tier in ("bronze", "silver", "gold", "mythic"):
        p = out_dir / f"rank_crest_{tier}.png"
        assert p.is_file(), f"missing tier badge {p}"
        im = Image.open(p).convert("RGBA")
        assert im.size == (256, 256)
        assert _opaque_fraction(im) > 0.25
        tier_imgs[tier] = im

    # Contact sheet exists and is wider than 4 single badges
    sheet_p = out_dir / "rank_crest_tiers.png"
    assert sheet_p.is_file()
    sheet = Image.open(sheet_p).convert("RGBA")
    assert sheet.width > 256 * 4
    assert sheet.height > 256

    # Provenance sidecar valid
    side_p = out_dir / "rank_crest.emblem.json"
    assert side_p.is_file()
    side = json.loads(side_p.read_text(encoding="utf-8"))
    assert side["route"] == "emblem"
    assert side["tiers"] == ["bronze", "silver", "gold", "mythic"]
    assert side["contact_sheet"] == "rank_crest_tiers.png"
    assert set(side["tier_files"].keys()) == {"bronze", "silver", "gold", "mythic"}

    # Distinct visual escalation across tiers: mythic should cover strictly more silhouette area (wings + aura + laurel)
    assert _mean_abs_diff(tier_imgs["bronze"], tier_imgs["silver"]) > 8.0
    assert _mean_abs_diff(tier_imgs["silver"], tier_imgs["gold"]) > 8.0
    assert _mean_abs_diff(tier_imgs["gold"], tier_imgs["mythic"]) > 10.0
    assert _opaque_fraction(tier_imgs["mythic"]) > _opaque_fraction(tier_imgs["bronze"]) + 0.05


# --------------------------------------------------------------------------- Portrait Studio Tests
def test_portrait_model_resolver_explicit_and_asset_name(tmp_path: Path):
    """resolve_model_path resolves explicit files and Parallax asset names under assets/models & build/models."""
    fake_root = tmp_path / "repo"
    (fake_root / "assets" / "models").mkdir(parents=True)
    (fake_root / "build" / "models" / "lantern").mkdir(parents=True)

    sword = _write_procedural_sword_obj(fake_root / "assets" / "models" / "claymore.obj")
    lantern = fake_root / "build" / "models" / "lantern" / "lantern.glb"
    lantern.write_bytes(b"glTF")

    p1, e1 = portrait.resolve_model_path(str(sword), root=str(fake_root))
    assert p1 == str(sword.resolve()) and e1 == ".obj"

    p2, e2 = portrait.resolve_model_path("claymore", root=str(fake_root))
    assert p2 == str(sword.resolve()) and e2 == ".obj"

    p3, e3 = portrait.resolve_model_path("lantern", root=str(fake_root))
    assert p3 == str(lantern.resolve()) and e3 == ".glb"

    with pytest.raises(FileNotFoundError):
        portrait.resolve_model_path("nonexistent_relic_999", root=str(fake_root))


def test_portrait_dry_run_framing_all_five_shots(tmp_path: Path, capsys: pytest.CaptureFixture[str]):
    """--dry-run validates model path and computes exact framing math for all 5 shots without invoking Blender."""
    # Tall humanoid-like prop bbox via OBJ (x in [-0.4,0.4], y_obj(height) in [0,2.0], z_obj in [-0.25,0.25])
    char_obj = tmp_path / "knight.obj"
    lines = ["o Knight"]
    _write_box_obj(lines, 1, -0.4, 0.4, 0.0, 2.0, -0.25, 0.25)
    char_obj.write_text("\n".join(lines) + "\n", encoding="utf-8")

    cameras: dict[str, dict] = {}
    for shot in portrait.SHOTS:
        rc = portrait.main([
            f"reliquary/knight_{shot}",
            "--model", str(char_obj),
            "--shot", shot,
            "--style", "raw",
            "--fov", "35",
            "--dry-run",
        ])
        assert rc == 0
        payload = json.loads(capsys.readouterr().out.strip().splitlines()[-1])
        assert payload["status"] == "pass"
        assert payload["dry_run"] is True
        assert payload["model_format"] == ".obj"
        assert payload["bbox"]["source"] == "obj_vertices"
        cameras[shot] = payload["camera"]

    # Verify shot-specific geometric invariants
    assert cameras["bust"]["projection"] == "PERSP"
    assert cameras["bust"]["z_crop"] == [0.55, 1.0]
    assert cameras["bust"]["target"][2] > cameras["hero"]["target"][2] + 0.4
    assert cameras["bust"]["distance"] < cameras["hero"]["distance"]

    assert cameras["hero"]["projection"] == "PERSP"
    assert cameras["hero"]["z_crop"] == [0.0, 1.0]

    assert cameras["side_icon"]["projection"] == "ORTHO"
    assert cameras["side_icon"]["elevation_deg"] == 0.0
    assert cameras["side_icon"]["ortho_scale"] > 2.0

    assert cameras["isometric"]["projection"] == "ORTHO"
    assert cameras["isometric"]["azimuth_deg"] == 45.0
    assert abs(cameras["isometric"]["elevation_deg"] - 35.264) < 0.01

    assert cameras["closeup"]["projection"] == "PERSP"
    assert cameras["closeup"]["distance"] < cameras["hero"]["distance"]

    # Broadside auto-axis check: sword along X vs sword along Y
    fx = portrait.compute_shot_framing([-1.0, -0.1, 0.0], [1.0, 0.1, 0.3], shot="side_icon")
    fy = portrait.compute_shot_framing([-0.1, -1.0, 0.0], [0.1, 1.0, 0.3], shot="side_icon")
    assert fx["azimuth_deg"] == 0.0
    assert fy["azimuth_deg"] == 90.0


def test_portrait_all_five_post_styles_on_synthetic_render(tmp_path: Path):
    """Every portrait --style (raw, cel, painterly, etched_icon, silhouette) produces clean RGBA outputs."""
    # Create a shaded synthetic RGBA sword render
    raw_p = tmp_path / "synth_raw.png"
    im = Image.new("RGBA", (256, 256), (0, 0, 0, 0))
    dr = ImageDraw.Draw(im)
    dr.polygon([(40, 128), (190, 96), (226, 128), (190, 160)], fill=(175, 185, 205, 255))
    dr.polygon([(40, 128), (190, 128), (226, 128), (190, 160)], fill=(85, 95, 118, 255))
    dr.rectangle([62, 68, 82, 188], fill=(210, 168, 72, 255))
    dr.rectangle([22, 116, 62, 140], fill=(95, 42, 34, 255))
    im.save(raw_p)

    outs: dict[str, Image.Image] = {}
    for st in portrait.STYLES:
        out_dir = tmp_path / st
        out_dir.mkdir()
        png_path, svg_path = portrait.apply_portrait_style(
            str(raw_p), style=st, rim_hex="#ffaa44", size=256, out_dir=str(out_dir), piece="blade"
        )
        assert os.path.isfile(png_path)
        if st == "etched_icon":
            assert svg_path is not None and os.path.isfile(svg_path)
            assert "<svg" in Path(svg_path).read_text(encoding="utf-8")
        res = Image.open(png_path).convert("RGBA")
        assert _opaque_fraction(res) > 0.04
        outs[st] = res

    # Raw, painterly, and silhouette stay exact size and visibly distinct
    assert _mean_abs_diff(outs["raw"], outs["silhouette"]) > 8.0
    assert _mean_abs_diff(outs["raw"], outs["painterly"]) > 0.5


@pytest.mark.skipif(find_blender() is None, reason="Blender binary not installed")
def test_portrait_blender_cycles_smoke_hero_and_side_icon(tmp_path: Path, capsys: pytest.CaptureFixture[str]):
    """Real headless Blender Cycles smoke test rendering a procedural .obj sword in hero/raw and side_icon/etched_icon."""
    sword_obj = _write_procedural_sword_obj(tmp_path / "test_broadsword.obj")
    art_root = tmp_path / "art"

    # 1. Hero shot + raw style + optional depth pass
    rc1 = portrait.main([
        "reliquary/sword_hero",
        "--model", str(sword_obj),
        "--shot", "hero",
        "--style", "raw",
        "--rim", "#ffbe55",
        "--size", "256",
        "--samples", "8",
        "--depth",
        "--art", str(art_root),
    ])
    assert rc1 == 0
    out1 = json.loads(capsys.readouterr().out.strip().splitlines()[-1])
    assert out1["status"] == "pass"

    hero_raw = art_root / "reliquary" / "sword_hero_raw.png"
    hero_png = art_root / "reliquary" / "sword_hero.png"
    hero_depth = art_root / "reliquary" / "sword_hero_depth.png"
    hero_side = art_root / "reliquary" / "sword_hero.portrait.json"
    assert hero_raw.is_file()
    assert hero_png.is_file()
    assert hero_depth.is_file()
    assert hero_side.is_file()

    im_hero = Image.open(hero_png).convert("RGBA")
    assert im_hero.size == (256, 256)
    cov_hero = _opaque_fraction(im_hero)
    assert 0.02 < cov_hero < 0.85, f"unexpected hero coverage {cov_hero:.4f}"
    assert _has_clear_corners(im_hero)

    side1 = json.loads(hero_side.read_text(encoding="utf-8"))
    assert side1["route"] == "portrait"
    assert side1["shot"] == "hero"
    assert side1["style"] == "raw"
    assert side1["mesh_count"] >= 1
    assert side1["triangle_count"] >= 20
    assert side1["depth"] == "sword_hero_depth.png"

    # 2. Side icon orthographic shot + etched_icon vector HUD style
    rc2 = portrait.main([
        "reliquary/sword_hud",
        "--model", str(sword_obj),
        "--shot", "side_icon",
        "--style", "etched_icon",
        "--rim", "#66d8ff",
        "--size", "256",
        "--samples", "8",
        "--art", str(art_root),
    ])
    assert rc2 == 0
    out2 = json.loads(capsys.readouterr().out.strip().splitlines()[-1])
    assert out2["status"] == "pass"

    icon_png = art_root / "reliquary" / "sword_hud.png"
    icon_svg = art_root / "reliquary" / "sword_hud.svg"
    icon_side = art_root / "reliquary" / "sword_hud.portrait.json"
    assert icon_png.is_file()
    assert icon_svg.is_file()
    assert icon_side.is_file()

    im_icon = Image.open(icon_png).convert("RGBA")
    assert im_icon.width > 32 and im_icon.height > 16
    assert _opaque_fraction(im_icon) > 0.08
    assert "<svg" in icon_svg.read_text(encoding="utf-8")

    side2 = json.loads(icon_side.read_text(encoding="utf-8"))
    assert side2["shot"] == "side_icon"
    assert side2["style"] == "etched_icon"
    assert side2["svg"] == "sword_hud.svg"
    assert side2["camera"]["projection"] == "ORTHO"
