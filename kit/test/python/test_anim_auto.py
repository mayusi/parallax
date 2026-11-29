"""THE PIPELINE ON ITS OWN (kit/anim/autoloop.py = kit anim auto, kit/anim/owner_judge.py; the owner 2026-11-28:
"You need to figure out the way", then "Build it"): jitter is a speed-proof artifact (a faster smooth move is not one,
judder is); artifacts count only over the top of his band; the judge is plain numbers that round-trip; the loop keeps a
clean design untouched, walks a failing one back to the nearest gate-clean build, never keeps a failing build, ranks by
jitter + drift (never by the score), and records every setting, the drift, the knobs moved and the generator gaps"""
import copy
import json
import math
import os
import sys

import numpy as np
import pytest

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.abspath(os.path.join(HERE, "..", "..", ".."))
sys.path.insert(0, os.path.join(ROOT, "kit", "anim"))
os.chdir(ROOT)
import autoloop as AL          # noqa: E402
import loved_lib as LL        # noqa: E402
import owner_judge as OJ      # noqa: E402

FPS = 60


def quat_y(deg):
    h = math.radians(deg) / 2.0
    return [math.cos(h), 0.0, math.sin(h), 0.0]


def clip(n=60, swing=90.0, speed=1.0, shake=0.0, slide_shake=0.0, seed=0):
    rs = np.random.default_rng(seed)
    n = int(round(n / speed))
    t = np.arange(n) / FPS
    arc = swing * (1.0 - np.cos(2.0 * np.pi * np.arange(n) / (n - 1))) / 2.0
    joints = {}
    for j in OJ.JOINTS:
        frames = []
        for i in range(n):
            deg = arc[i] + (rs.normal(0, shake) if j == "Torso" and shake else 0.0)
            pos = [0.0, 0.0, 0.0]
            if j == "Right Arm" and slide_shake:
                pos = [float(rs.normal(0, slide_shake)), 0.0, 0.0]
            frames.append(quat_y(deg if j in ("Torso", "Head") else arc[i] * 0.5) + pos)
        joints[j] = {"frames": frames}
    return {"rig": "R6", "fps": FPS, "times": t.tolist(), "joints": joints}


def jit_model():
    keys = [f"{j.replace(' ', '')}{s}" for j in OJ.JOINTS for s in OJ.ARTIFACT_KINDS]
    smooth = [OJ.features(clip(speed=s)) for s in (0.8, 1.0, 1.3)]
    band = {k: [min(f[k] for f in smooth), max(max(f[k] for f in smooth), 1e-4)] for k in keys}
    return {"features": keys, "mean": [0.0] * len(keys), "scale": [1.0] * len(keys), "coef": [0.1] * len(keys),
            "intercept": 0.0, "loved_band": band}


def test_jitter_is_speed_proof_and_catches_judder():
    smooth, fast, judder = (OJ.features(c) for c in (clip(), clip(speed=1.6), clip(shake=6.0)))
    assert abs(smooth["Torso_jit"] - fast["Torso_jit"]) < 0.05
    assert judder["Torso_jit"] > smooth["Torso_jit"] + 0.15
    assert fast["Torso_jerk"] > smooth["Torso_jerk"] * 1.3


def test_jitter_of_a_still_or_short_signal_is_quiet():
    assert OJ.jitter([0.0] * 40, 60, 30.0) == 0.0
    assert OJ.jitter([5.0, 6.0], 60, 30.0) == 0.0
    assert OJ.jitter(np.full(60, 1.0), 60, 30.0) < 1e-9


def test_artifacts_count_only_over_the_top_of_the_band():
    m = jit_model()
    cost0, rows0 = OJ.artifacts(clip(), m)
    assert cost0 == 0.0 and rows0 == []
    cost, rows = OJ.artifacts(clip(shake=8.0), m)
    assert cost > 0 and rows and rows[0]["measure"] == "Torso_jit" and "jitter" in rows[0]["says"]
    _c2, rows2 = OJ.artifacts(clip(slide_shake=0.3), m)
    assert any(r["measure"] == "RightArm_sjit" for r in rows2)
    low = copy.deepcopy(m)
    low["loved_band"] = {k: [v[1] * 10 + 1, v[1] * 20 + 2] for k, v in m["loved_band"].items()}
    assert OJ.artifacts(clip(shake=8.0), low)[0] == 0.0


def test_judge_is_plain_numbers_that_round_trip(tmp_path):
    rs = np.random.default_rng(3)
    X = rs.normal(size=(60, 4))
    y = (X[:, 0] + 0.3 * rs.normal(size=60) > 0).astype(int)
    m = OJ._fit(X, y)
    p = tmp_path / "m.json"
    p.write_text(json.dumps(m))
    m2 = json.loads(p.read_text())
    assert np.allclose(OJ._prob(m, X), OJ._prob(m2, X))
    # extreme logits are clipped cleanly instead of overflowing exp()
    extremes = OJ._prob(m, np.full((2, 4), 1e6))
    assert np.all(np.isfinite(extremes))
    assert OJ.auc(y, OJ._prob(m, X)) > 0.8
    assert OJ.auc([1, 0], [0.5, 0.5]) == 0.5 and math.isnan(OJ.auc([1, 1], [0.2, 0.3]))


def test_order_and_art_cost():
    share, n = OJ._order([("a", "b"), ("c", "d"), ("e", "f")], {"a": 2, "b": 1, "c": 0, "d": 1, "e": 3, "f": 3}.get)
    assert (share, n) == (0.5, 2)
    lo, hi = [0.0, 0.0], [1.0, 1.0]
    assert OJ._art_cost([0.5, 3.0], lo, hi, [0, 1]) == pytest.approx(0.5)
    assert OJ._art_cost([0.5, 3.0], lo, hi, []) == 0.0


def test_ab_versions_resolve_by_the_scripts_that_made_them(tmp_path):
    root = tmp_path / "out"
    for rel in ("r6_style/boxer_B.clip.json", "r6_style/boxer_styled.clip.json", "route_m/boxer_M.clip.json",
                "translate/GMR/boxer.clip.json", "style_ablation/boxer_arms_half.clip.json",
                "fold_ablation/boxer_fold_legs_05.clip.json"):
        (root / rel).parent.mkdir(parents=True, exist_ok=True)
        (root / rel).write_text("{}")
    r = str(root)
    assert OJ.ab_version("boxer", "B", r).endswith("boxer_B.clip.json")
    assert OJ.ab_version("boxer", "plain B", r).endswith("boxer_B.clip.json")
    assert OJ.ab_version("boxer", "B+style", r).endswith("boxer_styled.clip.json")
    assert OJ.ab_version("boxer", "M", r).endswith("boxer_M.clip.json")
    assert OJ.ab_version("boxer", "GMR", r).endswith(os.path.join("GMR", "boxer.clip.json"))
    assert OJ.ab_version("boxer", "B+arms half", r).endswith("boxer_arms_half.clip.json")
    assert OJ.ab_version("boxer", "B legs 0.5", r).endswith("boxer_fold_legs_05.clip.json")
    assert OJ.ab_version("boxer", "Kimodo-R6", r) is None and OJ.ab_version("boxer", "low", r) is None
    v = tmp_path / "verdicts.json"
    v.write_text(json.dumps({"pairwise": [{"clip": "boxer", "a": "B", "b": "B+style", "winner": "B"},
                                          {"clip": "boxer", "a": "B", "b": "M", "winner": "tie"},
                                          {"clip": "taste:X:s1:step", "a": "B", "b": "M", "winner": "B"},
                                          {"clip": "boxer", "a": "M", "b": "Kimodo-R6", "winner": "M"}]}))
    pairs = OJ.ab_pairs(str(v), r)
    assert len(pairs) == 1 and pairs[0][0].endswith("boxer_B.clip.json") and pairs[0][1].endswith("boxer_styled.clip.json")


def test_the_trained_judge_records_why_it_never_ranks_versions():
    m = OJ.load()
    wm = m["within_move"]
    assert wm["family_pairs"]["pairs"] > 0
    for k in ("score", "artifacts"):
        assert k in wm["family_pairs"]
    assert set(m["loved_band"]) == set(m["features"])
    assert any(k.endswith("_jit") for k in m["features"]) and any(k.endswith("_sjit") for k in m["features"])


def test_judged_and_scored_pieces_ignore_prose_after_frontmatter(tmp_path):
    verdicts = tmp_path / "verdicts"
    built = tmp_path / "built"
    verdicts.mkdir()
    built.mkdir()
    (built / "TruePiece.clip.json").write_text("{}")
    (verdicts / "p.md").write_text(
        "---\nname: TruePiece\nscore: 8\nsource: proc_blade\n---\n\nname: FakeBodyName\nscore: 1\n",
        encoding="utf-8",
    )
    assert [r[0] for r in OJ.judged_pieces(str(verdicts), str(built))] == ["TruePiece"]
    assert OJ.judged_pieces(str(verdicts), str(built))[0][2] == 1
    assert OJ.scored_pieces(str(verdicts), str(built))["TruePiece"][0] == 8.0


def test_owner_judge_train_handles_single_class_and_empty_safely(tmp_path, monkeypatch):
    verdicts = tmp_path / "verdicts"
    built = tmp_path / "built"
    verdicts.mkdir()
    built.mkdir()
    monkeypatch.setattr(OJ, "VERDICTS", str(verdicts))
    monkeypatch.setattr(OJ, "BUILT", str(built))
    monkeypatch.setattr(LL, "available", lambda: False)
    with pytest.raises(ValueError, match="no judged clips"):
        OJ.train(path=str(tmp_path / "m.json"))
    (built / "OnlyKept.clip.json").write_text(json.dumps(clip()))
    (verdicts / "kept.md").write_text("---\nname: OnlyKept\nscore: 9\n---\n", encoding="utf-8")
    with pytest.raises(ValueError, match="kept and rejected"):
        OJ.train(path=str(tmp_path / "m.json"))
    # Add one rejected piece so train succeeds without library clips and outputs valid JSON (no NaN)
    (built / "OneReject.clip.json").write_text(json.dumps(clip(shake=7.0)))
    (verdicts / "rej.md").write_text("---\nname: OneReject\nscore: 2\n---\n", encoding="utf-8")
    out_path = tmp_path / "owner_judge.json"
    m = OJ.train(path=str(out_path))
    raw = out_path.read_text(encoding="utf-8")
    assert "NaN" not in raw and m["held_out"]["library_auc"] is None
    json.loads(raw)


def test_loved_lib_parses_compact_json_without_spacing(tmp_path, monkeypatch):
    p = tmp_path / "labels.jsonl"
    p.write_text('{"id":"a","augmentation":null}\n{"id":"b","augmentation":"rot"}\n', encoding="utf-8")
    monkeypatch.setattr(LL, "LABELS", str(p))
    monkeypatch.setattr(LL, "_LAB", None)
    rows = LL.labels()
    assert [r["id"] for r in rows] == ["a"]


def design():
    return {"efforts": {e: 0.0 for e in AL.EFFORTS}, "taste": AL.design_taste(), "footwork": "planted"}


def test_drift_moved_blend_and_nudge_stay_in_range():
    d0 = design()
    assert AL.drift(d0, d0) == 0.0 and AL.moved(d0, d0) == []
    far = copy.deepcopy(d0)
    far["taste"]["hold"] = AL.KNOBS["hold"][1]
    far["footwork"] = "turning"
    assert AL.drift(far, d0) > AL.drift(AL.blend(d0, far, 0.5), d0) > 0
    assert any(w.startswith("hold ") for w in AL.moved(far, d0)) and any(w.startswith("footwork") for w in AL.moved(far, d0))
    rs = np.random.default_rng(0)
    for _ in range(50):
        st = AL.nudge(d0, rs, AL.LOCAL)
        assert all(lo <= st["taste"][k] <= hi for k, (lo, hi) in AL.KNOBS.items())
        assert all(-1.0 <= st["efforts"][e] <= 1.0 for e in AL.EFFORTS)
    s1, s2 = AL.sample(12, 4), AL.sample(12, 4)
    assert s1 == s2 and all(lo <= st["taste"][k] <= hi for st in s1 for k, (lo, hi) in AL.KNOBS.items())


def stub_make(log, gate=lambda st: True, shake=lambda st: 0.0):
    def make(st):
        st = {**st, "footwork": st.get("footwork") or "planted"}
        log.append(st)
        c = clip(shake=shake(st), seed=len(log))
        c["source"] = {"footwork": st["footwork"]}
        ok = gate(st)
        return c, ok, ([] if ok else ["dossier: blade_path 57.66 outside [0, 45]"])
    return make


def test_a_clean_design_is_kept_untouched(tmp_path):
    log = []
    rep = AL.run("Stub", {"name": "stub", "build": {}}, make=stub_make(log), model=jit_model(), render=False,
                 root=str(tmp_path), old_pick=False, budget=30)
    assert rep["best"]["is_design"] and rep["design"]["clean"] and rep["best"]["drift"] == 0.0
    assert len(log) == 1                                                  # evaluated once (no redundant double build)
    assert "nothing to change" in AL.say(rep)
    assert os.path.isfile(rep["best"]["clip"]) and os.path.isfile(rep["path"])


def test_a_failing_design_is_walked_back_to_the_nearest_clean_build(tmp_path):
    log = []
    gate = lambda st: st["taste"]["hold"] <= 0.95
    shake = lambda st: 6.0 if st["efforts"]["time"] > 0.3 else 0.0
    rep = AL.run("Stub", {"name": "stub", "build": {}}, make=stub_make(log, gate, shake), model=jit_model(), render=False,
                 root=str(tmp_path), old_pick=False, budget=40, seed=2)
    b = rep["best"]
    assert "failed" in rep["design"] and not b["is_design"]
    assert b["settings"]["taste"]["hold"] <= 0.95
    assert b["artifacts"] == 0.0
    assert 0 < b["drift"] < 0.5
    assert any(w.startswith("hold ") for w in b["moved"])
    assert rep["gate_clean"] >= 1 and rep["built"] == len(log)
    assert rep["refused_most"] and rep["refused_most"][0].startswith("dossier: blade_path")
    assert "the nearest clean build" in AL.say(rep)
    with open(rep["path"], encoding="utf-8") as fh:
        saved = json.load(fh)
    assert saved["best"]["settings"] == b["settings"] and "within_move" in saved["judge"]
    assert AL.next_run("Stub", str(tmp_path)) == 2


def test_search_respects_small_budget_and_repairs_footwork_drift(tmp_path):
    log = []
    # Only turning=False (planted) AND hold <= 0.95 fails; planted with default hold works once hold is nudged,
    # and we verify budget=2 builds at most 2 search rows and footwork repair reverts unnecessary footwork change.
    rows, good = AL.search(stub_make(log), design(), jit_model(), budget=2, seed=1)
    assert len(rows) <= 2 and len(good) == len(rows)
    gate = lambda st: st["taste"]["hold"] <= 0.95
    rep = AL.run("StubFW", {"name": "stub", "build": {}}, make=stub_make([], gate), model=jit_model(),
                 render=False, root=str(tmp_path), old_pick=False, budget=25, seed=3)
    assert rep["best"]["settings"]["footwork"] == "planted"


def test_autoloop_handles_missing_move_file_and_bad_cli_int(tmp_path, capsys):
    # Should not raise FileNotFoundError when build.move_file points to a nonexistent path
    rep = AL.run("StubMF", {"name": "stub", "build": {"move_file": str(tmp_path / "missing.move.json")}},
                 gesture="katana_kesa_cut", make=stub_make([]), model=jit_model(),
                 render=False, root=str(tmp_path), old_pick=False, budget=4)
    assert rep["best"]["is_design"]
    assert AL.main(["StubBad", "--dossier", "stub", "--budget", "abc"]) == 1
    err = json.loads(capsys.readouterr().out.strip().splitlines()[-1])
    assert err["status"] == "fail" and "invalid integer option" in err["summary"]


def test_generator_gaps_are_jitter_in_nearly_every_clean_build(tmp_path):
    rep = AL.run("Stub", {"name": "stub", "build": {}}, make=stub_make([], shake=lambda st: 7.0), model=jit_model(),
                 render=False, root=str(tmp_path), old_pick=False, budget=12)
    assert rep["generator_gaps"] and rep["generator_gaps"][0]["measure"] == "Torso_jit"
    assert rep["generator_gaps"][0]["share"] >= AL.GENERATOR_SHARE
    assert "fix the generator" in AL.say(rep)


def test_no_clean_build_fails_honestly(tmp_path):
    rep = AL.run("Stub", {"name": "stub", "build": {}}, make=stub_make([], gate=lambda st: False), model=jit_model(),
                 render=False, root=str(tmp_path), old_pick=False, budget=8)
    assert rep["status"] == "fail" and rep["built"] >= 1


def test_score_and_gaps_work_on_any_r6_clip():
    m = jit_model()
    for c in (clip(), clip(speed=1.6), clip(shake=6.0, slide_shake=0.3)):
        s = OJ.score(c, m)
        assert 0.0 < s < 1.0
    rows = OJ.gaps(clip(shake=6.0, slide_shake=0.3), m)
    assert rows and {"measure", "value", "band", "weight", "says"} <= set(rows[0])
    assert OJ.gaps(clip(), m) == []
    assert OJ.usable(clip()) and not OJ.usable({"rig": "R15", "joints": {}, "times": []})
