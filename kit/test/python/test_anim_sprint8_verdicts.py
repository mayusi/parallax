"""Sprint 8 tests: verdicts that act (cross-piece rejection blocking, keeper tracking, proc_candidates guard)."""
import os
import sys

import pytest

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.abspath(os.path.join(HERE, "..", "..", ".."))
sys.path.insert(0, os.path.join(ROOT, "kit", "anim"))
os.chdir(ROOT)

import verdict_actions as VA  # noqa: E402


def test_rejected_route_blocks_same_settings_across_pieces_until_structural_change(tmp_path):
    rej_file = tmp_path / "rejected_routes.json"
    VA.record_rejection(
        "BoxingRun",
        score=1.0,
        route="proc_blade",
        settings={"footwork": "planted", "intent": "proper", "taste": False},
        words="horrible stiff loop",
        path=str(rej_file),
    )
    blocked, why = VA.check_blocked(
        "proc_blade",
        settings={"footwork": "planted", "intent": "proper", "taste": False},
        change=None,
        path=str(rej_file),
    )
    assert blocked is True
    assert "BoxingRun" in why and "--change" in why

    # Different settings or explicit structural change are permitted
    ok_diff, _ = VA.check_blocked(
        "proc_blade",
        settings={"footwork": "turning", "intent": "proper", "taste": False},
        change=None,
        path=str(rej_file),
    )
    assert ok_diff is False

    ok_changed, _ = VA.check_blocked(
        "proc_blade",
        settings={"footwork": "planted", "intent": "proper", "taste": False},
        change="switched to turning footwork + smash windup",
        path=str(rej_file),
    )
    assert ok_changed is False


def test_keeper_records_score_and_handles_partial_judge_safely(tmp_path):
    keep_file = tmp_path / "accepted_keepers.json"
    res = VA.on_keeper("KatanaKesa", 8.5, clip_path="build/animations/KatanaKesa.clip.json", path=str(keep_file))
    assert res["status"] == "pass"
    assert res["keeper"]["piece"] == "KatanaKesa"
    assert keep_file.is_file()


def test_record_rejection_auto_extracts_route_and_settings_from_built_clip(tmp_path):
    import json
    rej_file = tmp_path / "rejected_routes.json"
    clip_file = tmp_path / "BadBlade_R6.clip.json"
    clip_file.write_text(
        json.dumps({
            "name": "BadBlade",
            "source": {"kind": "proc_blade", "footwork": "planted", "intent": "proper", "taste": {"stance_width": 1.2}},
        }),
        encoding="utf-8",
    )
    entry = VA.record_rejection("BadBlade", 2.0, route="unknown", settings={}, words="stiff limbs", path=str(rej_file), clip_path=str(clip_file))
    assert entry["route"] == "proc_blade"
    assert entry["settings"]["footwork"] == "planted"
    assert entry["settings"]["taste"] is True

    blocked, why = VA.check_blocked("proc_blade", settings={"footwork": "planted", "intent": "proper", "taste": True}, path=str(rej_file))
    assert blocked is True and "BadBlade" in why
