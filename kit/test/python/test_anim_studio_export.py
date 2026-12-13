"""Tests for kit/anim/studio_export.py (Animation Graph, Studio Review Harness, Send to Parallax plugin)."""
from __future__ import annotations

import json
import os
import subprocess
import sys
import xml.etree.ElementTree as ET
from pathlib import Path

ROOT = Path(__file__).resolve().parents[3]
ANIM_DIR = ROOT / "kit" / "anim"
if str(ANIM_DIR) not in sys.path:
    sys.path.insert(0, str(ANIM_DIR))

import studio_export as SE  # noqa: E402


def _run_cli(*args: str) -> tuple[int, str, dict]:
    proc = subprocess.run(
        [sys.executable, str(ANIM_DIR / "studio_export.py"), *args],
        cwd=str(ROOT),
        capture_output=True,
        text=True,
        check=False,
    )
    lines = [ln for ln in proc.stdout.splitlines() if ln.strip()]
    assert len(lines) == 1, f"Expected single-line JSON verdict, got {len(lines)} lines:\n{proc.stdout}\nSTDERR:\n{proc.stderr}"
    return proc.returncode, lines[0], json.loads(lines[0])


def _sample_clip() -> dict:
    return {
        "schema": 1,
        "name": "KatanaKesaTest",
        "rig": "R6",
        "fps": 60,
        "duration": 0.5,
        "loop": False,
        "times": [round(i / 60.0, 5) for i in range(31)],
        "events": [
            {"name": "Swing", "t": 0.15},
            {"name": "Hit", "t": 0.25},
        ],
        "joints": {
            "Torso": {"frames": [[0.0, 0.0, 0.0, 1.0, 0.0, 0.0, 0.0] for _ in range(31)]},
            "Head": {"frames": [[0.0, 0.0, 0.0, 1.0, 0.0, 0.0, 0.0] for _ in range(31)]},
            "Right Arm": {"frames": [[0.0, 0.0, 0.0, 1.0, 0.0, 0.0, 0.0] for _ in range(31)]},
            "Left Arm": {"frames": [[0.0, 0.0, 0.0, 1.0, 0.0, 0.0, 0.0] for _ in range(31)]},
            "Right Leg": {"frames": [[0.0, 0.0, 0.0, 1.0, 0.0, 0.0, 0.0] for _ in range(31)]},
            "Left Leg": {"frames": [[0.0, 0.0, 0.0, 1.0, 0.0, 0.0, 0.0] for _ in range(31)]},
        },
    }


def test_export_animation_graph_json_and_luau(tmp_path: Path) -> None:
    moveset = {
        "name": "KatanaSet",
        "rig": "R6",
        "moves": {
            "KatanaIdle": {"loop": True, "duration": 1.2},
            "KatanaM1": {
                "frames": {"fps": 60, "startup": 10, "active": 4, "recovery": 16},
                "cancel": {"into": ["KatanaM2", "Dash"], "from": 16, "to": 28},
                "events": [{"name": "Hit", "t": 0.2}],
            },
            "KatanaM2": {
                "frames": {"fps": 60, "startup": 12, "active": 4, "recovery": 20},
            },
            "Dash": {"duration": 0.35},
        },
        "chains": [["KatanaM1", "KatanaM2"]],
    }
    in_path = tmp_path / "katana.moveset.json"
    in_path.write_text(json.dumps(moveset), encoding="utf-8")
    out_dir = tmp_path / "graph_out"

    rc, _line, rep = _run_cli("graph", str(in_path), "--out", str(out_dir))
    assert rc == 0
    assert rep["status"] == "pass"
    assert rep["mode"] == "graph"
    assert rep["entry_state"] == "KatanaIdle"
    assert rep["state_count"] == 4
    assert rep["transition_count"] >= 4

    graph_json = json.loads(Path(rep["json_path"]).read_text(encoding="utf-8"))
    assert graph_json["format"] == "roblox_animation_graph"
    assert "KatanaM1" in graph_json["states"]
    assert any(t["from"] == "KatanaM1" and t["to"] == "KatanaM2" for t in graph_json["transitions"])
    assert any(t["from"] == "KatanaM1" and t["to"] == "Dash" for t in graph_json["transitions"])
    assert any(t["from"] == "KatanaM2" and t["to"] == "KatanaIdle" for t in graph_json["transitions"])

    luau_src = Path(rep["luau_path"]).read_text(encoding="utf-8")
    assert luau_src.startswith("--!strict")
    assert 'format = "roblox_animation_graph"' in luau_src
    assert "return Graph" in luau_src


def test_export_animation_graph_nodes_transitions_schema(tmp_path: Path) -> None:
    combo_tree = {
        "name": "BrawlerCombo",
        "nodes": {
            "Idle": {"loop": True, "duration_s": 1.0},
            "Jab": {"duration_s": 0.4},
            "Cross": {"duration_s": 0.5},
        },
        "transitions": [
            {"from": "Jab", "to": "Cross", "cancel_from_s": 0.2, "cancel_to_s": 0.38, "crossfade_s": 0.06}
        ],
    }
    rep = SE.export_animation_graph(combo_tree, str(tmp_path / "brawler_graph"))
    assert rep["status"] == "pass"
    assert rep["entry_state"] == "Idle"
    data = json.loads(Path(rep["json_path"]).read_text(encoding="utf-8"))
    edge = next(t for t in data["transitions"] if t["from"] == "Jab" and t["to"] == "Cross")
    assert edge["cancel_window"]["from_s"] == 0.2
    assert edge["cancel_window"]["to_s"] == 0.38
    assert edge["crossfade_s"] == 0.06


def test_export_studio_review_harness(tmp_path: Path) -> None:
    clip_path = tmp_path / "KatanaKesaTest.clip.json"
    clip_path.write_text(json.dumps(_sample_clip()), encoding="utf-8")
    out_dir = tmp_path / "review_out"

    rc, _line, rep = _run_cli("harness", str(clip_path), "--out", str(out_dir), "--weapon", "Katana", "--rig", "R6")
    assert rc == 0
    assert rep["status"] == "pass"
    assert rep["mode"] == "harness"

    luau_src = Path(rep["luau_path"]).read_text(encoding="utf-8")
    assert "ParallaxReviewRig" in luau_src
    assert "ParallaxTargetDummy" in luau_src
    assert "attachWeapon" in luau_src
    assert "Enum.KeyCode.R" in luau_src
    assert "Enum.KeyCode.T" in luau_src
    assert "CurrentCamera" in luau_src

    proj = json.loads(Path(rep["project_path"]).read_text(encoding="utf-8"))
    assert proj["tree"]["StarterPlayer"]["StarterPlayerScripts"]["ReviewHarness"]["$path"] == "ReviewHarness.client.luau"

    rbxlx_text = Path(rep["rbxlx_path"]).read_text(encoding="utf-8")
    root_el = ET.fromstring(rbxlx_text)
    assert root_el.tag == "roblox"
    scripts = [el for el in root_el.iter("Item") if el.attrib.get("class") == "LocalScript"]
    assert len(scripts) == 1
    assert "Enum.KeyCode.R" in rbxlx_text


def test_export_studio_plugin(tmp_path: Path) -> None:
    out_file = tmp_path / "SendToParallax.plugin.luau"
    rc, _line, rep = _run_cli("plugin", "--out", str(out_file), "--fps", "60")
    assert rc == 0
    assert rep["status"] == "pass"
    assert rep["mode"] == "plugin"
    assert rep["fps"] == 60

    src = out_file.read_text(encoding="utf-8")
    assert src.startswith("--!strict")
    assert 'plugin:CreateToolbar("Parallax Anim")' in src
    assert '"Send to Parallax"' in src
    assert "Selection:Get()" in src
    assert "HttpService:JSONEncode" in src
    for motor_name in ("RootJoint", "Neck", "Left Shoulder", "Right Shoulder", "Left Hip", "Right Hip"):
        assert motor_name in src
    for field in ("body", "head", "right_arm", "left_arm", "right_foot", "left_foot"):
        assert field in src


def test_cli_failure_emits_single_line_json(tmp_path: Path) -> None:
    rc, _line, rep = _run_cli("unknown-cmd")
    assert rc != 0
    assert rep["status"] == "fail"

    rc2, _line2, rep2 = _run_cli("graph", str(tmp_path / "does_not_exist.json"), "--out", str(tmp_path))
    assert rc2 != 0
    assert rep2["status"] == "fail"


def test_harness_on_real_repo_clip_if_present(tmp_path: Path) -> None:
    build_dir = ROOT / "build" / "animations"
    clips = sorted(build_dir.glob("*.clip.json")) if build_dir.is_dir() else []
    if not clips:
        return
    rep = SE.export_studio_review_harness(str(clips[0]), str(tmp_path / "real_review"))
    assert rep["status"] == "pass"
    assert os.path.isfile(rep["rbxlx_path"])
    ET.fromstring(Path(rep["rbxlx_path"]).read_text(encoding="utf-8"))
