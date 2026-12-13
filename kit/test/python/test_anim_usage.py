"""Tests for Sprint 2 activation ledger & anim registry (kit/anim/usage_ledger.py + kit/knowledge/routes.json)."""
import datetime
import json
import os
import re
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.abspath(os.path.join(HERE, "..", "..", ".."))
sys.path.insert(0, os.path.join(ROOT, "kit", "anim"))
os.chdir(ROOT)

import usage_ledger as UL  # noqa: E402


def _dispatcher_subs():
    with open(os.path.join(ROOT, "kit", "cmd", "anim.luau"), encoding="utf-8") as fh:
        cmd_text = fh.read()
    with open(os.path.join(ROOT, "kit", "core", "anim", "v32_commands.luau"), encoding="utf-8") as fh:
        v32_text = fh.read()
    s1 = set(re.findall(r'pos\[1\] == "([a-z][a-z0-9_-]*)"', cmd_text))
    s2 = set(re.findall(r'sub == "([a-z][a-z0-9_-]*)"', v32_text))
    return s1 | s2


def test_registry_covers_all_dispatcher_subcommands():
    cfg = UL.load_routes()
    reg = cfg["registry"]
    subs = _dispatcher_subs()
    missing = sorted(subs - set(reg))
    assert not missing, f"subcommands missing from routes.json anim.registry: {missing}"
    assert "<build>" in reg
    assert "usage" in reg


def test_registry_tools_fixtures_and_scripts_exist_on_disk():
    cfg = UL.load_routes()
    reg = cfg["registry"]
    scripts = cfg["scripts"]
    for sub, meta in reg.items():
        for tool in meta.get("tools") or []:
            assert os.path.isfile(os.path.join(ROOT, tool)), f"{sub} references missing tool: {tool}"
        fix = meta.get("fixture")
        if fix:
            assert os.path.isfile(os.path.join(ROOT, fix)), f"{sub} references missing fixture: {fix}"
    for script_path, meta in scripts.items():
        assert os.path.isfile(os.path.join(ROOT, script_path)), f"anim.scripts missing file: {script_path}"
        role = meta.get("role") if isinstance(meta, dict) else meta
        assert role in {"library", "orphan", "test"}, f"unexpected role for {script_path}: {role}"


def test_no_unregistered_anim_scripts(tmp_path):
    empty_ledger = tmp_path / "empty.jsonl"
    rep = UL.analyze(days=30, ledger_path=str(empty_ledger))
    assert rep["unregistered_scripts"] == []
    assert rep["missing_tools"] == []
    assert rep["missing_fixtures"] == []
    assert rep["scripts_on_disk"] > 0


def test_window_aggregation_and_stage_filters(tmp_path):
    ledger = tmp_path / "usage.jsonl"
    now = datetime.datetime(2026, 11, 29, 12, 0, 0, tzinfo=datetime.timezone.utc)
    old_ts = (now - datetime.timedelta(days=45)).isoformat().replace("+00:00", "Z")
    recent_ok = (now - datetime.timedelta(days=2)).isoformat().replace("+00:00", "Z")
    recent_fail = (now - datetime.timedelta(days=1)).isoformat().replace("+00:00", "Z")
    rows = [
        {"schema": 1, "at": old_ts, "sub": "sheet", "tools": ["kit/anim/sheet.py"], "exit": 0, "ok": True, "piece": "OldRun"},
        {"schema": 1, "at": recent_ok, "sub": "sheet", "tools": ["kit/anim/sheet.py"], "exit": 0, "ok": True, "piece": "Katana"},
        {"schema": 1, "at": recent_fail, "sub": "sheet", "tools": ["kit/anim/sheet.py"], "exit": 1, "ok": False, "piece": "Slash"},
        {"schema": 1, "at": recent_ok, "sub": "usage", "tools": ["kit/anim/usage_ledger.py"], "exit": 0, "ok": True},
    ]
    ledger.write_text("\n".join(json.dumps(r) for r in rows) + "\n", encoding="utf-8")

    rep = UL.analyze(days=30, ledger_path=str(ledger), now=now)
    assert rep["events_total"] == 4
    assert rep["events_in_window"] == 3
    assert rep["commands_used"] == 2
    sheet = rep["commands"]["sheet"]
    assert sheet["runs"] == 2
    assert sheet["passes"] == 1
    assert sheet["fails"] == 1
    assert sheet["pieces"] == ["Katana", "Slash"]
    assert "usage" not in rep["unused_commands"]
    assert "auto" in rep["unused_commands"]

    maint = UL.analyze(days=30, stage="maintenance", unused_only=True, ledger_path=str(ledger), now=now)
    assert "usage" not in maint["commands"]
    assert all(row["stage"] == "maintenance" and row["runs"] == 0 for row in maint["commands"].values())


def test_cli_json_output_is_valid(tmp_path, capsys):
    ledger = tmp_path / "cli_usage.jsonl"
    now_iso = datetime.datetime.now(datetime.timezone.utc).isoformat().replace("+00:00", "Z")
    ledger.write_text(json.dumps({"schema": 1, "at": now_iso, "sub": "usage", "tools": [], "exit": 0, "ok": True}) + "\n", encoding="utf-8")
    code = UL.main(["--json", "--ledger", str(ledger), "--days", "30"])
    assert code == 0
    out = json.loads(capsys.readouterr().out)
    assert out["status"] == "pass"
    assert out["events_in_window"] == 1
    assert out["unregistered_scripts"] == []
