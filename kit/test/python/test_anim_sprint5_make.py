"""Sprint 5 tests: generated route card (route_card.py) and `kit anim make` stage orchestrator (make_orchestrator.py)."""
import json
import os
import sys

import pytest

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.abspath(os.path.join(HERE, "..", "..", ".."))
sys.path.insert(0, os.path.join(ROOT, "kit", "anim"))
os.chdir(ROOT)

import make_orchestrator as MO  # noqa: E402
import route_card as RC         # noqa: E402


def test_route_card_generate_and_drift_check(tmp_path):
    card = tmp_path / "ROUTE_CARD.md"
    RC.generate(out_path=str(card))
    assert card.is_file()
    text = card.read_text(encoding="utf-8")
    assert "## Stages & Gates" in text and "lune run kit anim make" in text
    rep = RC.check(card_path=str(card))
    assert rep["status"] == "pass" and rep["problems"] == []

    # Simulate drift on ROUTE_CARD.md
    card.write_text("# Stale\n", encoding="utf-8")
    stale = RC.check(card_path=str(card))
    assert stale["status"] == "fail" and any("out of sync" in p for p in stale["problems"])


def test_make_orchestrator_stages_skips_and_owner_stops(tmp_path):
    out_rec = tmp_path / "make" / "SmokeSlash.json"
    with pytest.raises(ValueError, match="--why"):
        MO.run_make("SmokeSlash", "cut", skip_tools=["block"], why=None, dry_run=True, out_path=str(out_rec))

    dry = MO.run_make(
        "SmokeSlash",
        "overhead katana cut",
        skip_tools=["ab"],
        why="single candidate pass",
        dry_run=True,
        out_path=str(out_rec),
    )
    assert dry["status"] == "pass"
    assert len(dry["stages"]) == 8
    assert out_rec.is_file()
    saved = json.loads(out_rec.read_text(encoding="utf-8"))
    assert saved["skipped_tools"] == [{"tool": "ab", "why": "single candidate pass"}]

    # Live run stops at missing dossier owner_stop cleanly
    live_rec = tmp_path / "make" / "MissingDossierMove.json"
    live = MO.run_make("MissingDossierMove", "new attack", dossier="definitely_missing_xyz", dry_run=False, out_path=str(live_rec))
    assert live["owner_stop"] == "dossier"
    assert live["stages"][0]["status"] == "owner_stop"


def test_make_orchestrator_live_gates_execution(tmp_path):
    # Test live gates stage running real metrics.py + proc_gates.py + validate_r6.py on a valid R6 clip
    import math
    n = 60
    times = [round(i / 60.0, 6) for i in range(n)]
    joints = {}
    for j in ("Torso", "Head", "Right Arm", "Left Arm", "Right Leg", "Left Leg"):
        amp = 0.01 if "Leg" in j else 0.06
        joints[j] = {
            "frames": [
                [
                    0.0,
                    amp * (1.0 - math.cos(2.0 * math.pi * i / (n - 1))),
                    0.0,
                    math.sqrt(max(0.0, 1.0 - (amp * (1.0 - math.cos(2.0 * math.pi * i / (n - 1)))) ** 2)),
                    0.0, 0.0, 0.0,
                ]
                for i in range(n)
            ]
        }
    clip_file = tmp_path / "LiveMove.clip.json"
    clip_file.write_text(json.dumps({
        "schema": 1, "name": "LiveMove", "rig": "R6", "fps": 60, "loop": True,
        "duration": times[-1], "times": times, "events": [], "joints": joints, "source": {"kind": "proc_blade"},
    }))
    cat = "idle"
    piece = "LiveMove"

    out_rec = tmp_path / "live_rec.json"
    live_gates = MO.run_make(
        piece, "live test", dossier="missing_ok", category=cat, clip_path=str(clip_file),
        skip_tools=["dossier", "find", "block", "sheet", "look", "picks"], why="isolated live gates test",
        dry_run=False, out_path=str(out_rec),
    )
    assert out_rec.is_file()
    assert live_gates["status"] == "pass"
    gates_stage = next(s for s in live_gates["stages"] if s["stage"] == "gates")
    ran_cmds = {r["command"]: r["exit"] for r in gates_stage["ran"]}
    assert ran_cmds.get("metrics") == 0 and ran_cmds.get("proc_gates") == 0
    assert live_gates["owner_stop"] == "verdict"


def test_make_orchestrator_protects_validate_r6_and_idle_emote_dossier(tmp_path):
    out_rec = tmp_path / "make" / "ProtectedGate.json"
    with pytest.raises(ValueError, match="validate_r6"):
        MO.run_make(
            "ProtectedGate",
            "idle wave",
            skip_tools=["block", "validate_r6"],
            why="attempt bypass",
            dry_run=True,
            out_path=str(out_rec),
        )

    import proc_dossier as PD
    import action_director as AD
    idle_c = AD.direct_move({"prompt": "relaxed idle wave", "style": "aggressive"})["clip"]
    d = PD.require("idle_emote")
    rep = PD.check(idle_c, d)
    assert rep["pass"], f"idle_emote dossier check failed: {rep['checks']}"
