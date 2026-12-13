"""THE OWNER'S TASTE SESSION (kit/anim/taste_session.py + proc_blade.TASTE_DEFAULT + pairwise.py's taste page; B6)."""
import json
import math
import os
import sys
import threading
import urllib.request

import numpy as np
import pytest

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.abspath(os.path.join(HERE, "..", "..", ".."))
sys.path.insert(0, os.path.join(ROOT, "kit", "anim"))
os.chdir(ROOT)
import clip as C               # noqa: E402
import pairwise as PW          # noqa: E402
import proc_blade as PB        # noqa: E402
import proc_dossier as DS      # noqa: E402
import taste_session as TS     # noqa: E402

HAS_KATANA = os.path.isfile(os.path.join(ROOT, DS.DIR, "katana_kesa.json")) and os.path.isfile(
    os.path.join(ROOT, "assets", "animations", "gestures", "katana_kesa_cut.json")
)
_B = {}


def katana():
    d = DS.require("katana_kesa")
    with open(d["build"]["move_file"], encoding="utf-8") as fh:
        sw = json.load(fh)["sword"]
    return {**d, "build": {**d["build"], "gestures": {"*": "katana_kesa_cut"}, "sword": sw}}


def built(taste=None, footwork=None):
    k = (json.dumps(taste or {}, sort_keys=True), footwork)
    if k not in _B:
        _B[k] = PB.build(katana(), {"arms": PB.HABITS[0]}, "TasteTest", intent="proper", taste=taste, footwork=footwork)[0]
    return _B[k]


def frames(c):
    return np.array([f[:7] for f in c["joints"]["Torso"]["frames"]], float)


def guard_width(c):
    W = C.world_frames(c, C.load_rig("R6"))
    Ti = np.linalg.inv(W[0]["Torso"])
    x = [float((Ti @ np.r_[(W[0][leg] @ np.array([0.0, -1.0, 0.0, 1.0]))[:3], 1.0])[0]) for leg in ("Right Leg", "Left Leg")]
    return abs(x[0] - x[1])


def lunge(c):
    h = int(round(next(e["t"] for e in c["events"] if e["name"] == "Hit") * 60))
    return -float(c["joints"]["Torso"]["frames"][h][6])


def yaw_after_hit(c):
    h = int(round(next(e["t"] for e in c["events"] if e["name"] == "Hit") * 60)) + 8
    q = c["joints"]["Torso"]["frames"][min(h, len(c["times"]) - 1)][:4]
    f = C.quat_mat(q) @ np.array([0.0, 0.0, -1.0])
    return math.degrees(math.atan2(-f[0], -f[2]))


@pytest.mark.skipif(not HAS_KATANA, reason="katana_kesa dossier/gesture not present in this checkout")
def test_no_taste_changes_nothing():
    a, b = built(), built(dict(PB.TASTE_DEFAULT))
    assert np.allclose(frames(a), frames(b)) and len(a["times"]) == len(b["times"])
    assert a["source"]["taste"] == {}


@pytest.mark.skipif(not HAS_KATANA, reason="katana_kesa dossier/gesture not present in this checkout")
def test_an_unknown_axis_is_refused():
    with pytest.raises(ValueError, match="taste axis"):
        PB.build(katana(), {"arms": PB.HABITS[0]}, "TasteTest", taste={"stanse_width": 2.0})


@pytest.mark.skipif(not HAS_KATANA, reason="katana_kesa dossier/gesture not present in this checkout")
def test_each_axis_moves_its_own_measure():
    base = built()
    assert guard_width(built({"stance_width": 1.8})) > guard_width(base) + 0.3
    low = built({"crouch": 0.12})
    assert float(-low["joints"]["Torso"]["frames"][0][5]) > float(-base["joints"]["Torso"]["frames"][0][5]) + 0.08
    assert lunge(built({"step": 1.33})) > lunge(base) + 0.1
    assert yaw_after_hit(built({"turn": 15.0})) > yaw_after_hit(base) + 8.0
    held = built({"hold": 1.7})
    assert held["times"][-1] > base["times"][-1] + 0.1
    fast = built({"snap": 0.75})
    assert abs(fast["times"][-1] - base["times"][-1]) < 0.02
    hit = lambda c: next(e["t"] for e in c["events"] if e["name"] == "Hit")  # noqa: E731
    assert hit(fast) < hit(base)
    loose = built({"follow": 1.5})
    assert not np.allclose(frames(loose), frames(base)) and loose["source"]["taste"] == {"follow": 1.5}


@pytest.mark.skipif(not HAS_KATANA, reason="katana_kesa dossier/gesture not present in this checkout")
def test_the_footwork_axis_rides_in_the_taste():
    c = built({"footwork": "turning"})
    assert c["source"]["footwork"] == "turning" and c.get("slides")


def test_a_session_is_the_base_and_one_step_either_way():
    base, rows = TS.plan(profile={"kinds": {}})
    assert rows[0] == ("base", None, "base", None)
    assert {r[0] for r in rows[1:]} == {f"{ax}-{v}" for ax in TS.AXES if ax != "footwork" for v in ("low", "high")} | {"footwork-other"}
    assert base["stance_width"] == PB.STANCE_WIDTH and base["footwork"] == "planted"
    lo = next(r for r in rows if r[0] == "snap-low")[3]
    assert lo == pytest.approx(1.0 / 1.33, abs=1e-3)
    prof = {"kinds": {"blade": {"axes": {"stance_width": {"value": 2.3, "step": 0.4, "clear": True}}}}}
    base2, rows2 = TS.plan(["stance_width"], profile=prof)
    assert base2["stance_width"] == 2.3 and [r[3] for r in rows2[1:]] == [1.9, 2.4]


@pytest.mark.parametrize("taps,best", [
    ([("low", "base", "base"), ("base", "high", "base"), ("low", "high", "high")], "base"),
    ([("low", "base", "low"), ("base", "high", "base"), ("low", "high", "low")], "low"),
    ([("low", "base", "tie"), ("base", "high", "tie"), ("low", "high", "tie")], None),
    ([("low", "base", "low"), ("base", "high", "high"), ("low", "high", "tie")], None),
])
def test_a_preference_is_clear_only_when_his_taps_agree(taps, best):
    assert TS.preference(taps)[0] == best


def test_learning_writes_his_profile_and_looks_closer_where_the_middle_won(tmp_path, monkeypatch):
    monkeypatch.setattr(TS, "TASTE_DIR", str(tmp_path / "taste"))
    os.makedirs(tmp_path / "taste" / "TasteProbe")
    rec = {"name": "TasteProbe", "session": 1, "kind": "blade",
           "base": {"stance_width": 1.3, "hold": 1.0, "turn": 0.0},
           "axes": {"stance_width": {"values": {"low": 0.9, "high": 1.7}}, "hold": {"values": {"low": 0.59, "high": 1.7}},
                    "turn": {"values": {"low": -15.0, "high": 15.0}}}}
    with open(tmp_path / "taste" / "TasteProbe" / "session_1.json", "w", encoding="utf-8") as fh:
        json.dump(rec, fh)
    key = "taste:TasteProbe:s1:"
    votes = [{"clip": key + "stance_width", "a": "low", "b": "base", "winner": "base"},
             {"clip": key + "stance_width", "a": "base", "b": "high", "winner": "high"},
             {"clip": key + "stance_width", "a": "low", "b": "high", "winner": "high"},
             {"clip": key + "hold", "a": "low", "b": "base", "winner": "base"},
             {"clip": key + "hold", "a": "base", "b": "high", "winner": "base"},
             {"clip": key + "turn", "a": "low", "b": "base", "winner": "tie"},
             {"clip": "taste:Other:s1:turn", "a": "low", "b": "base", "winner": "low"}]
    prof, lines = TS.learn("TasteProbe", 1, votes=votes, profile_path=str(tmp_path / "profile.json"))
    with open(tmp_path / "profile.json", encoding="utf-8") as fh:
        axes = json.load(fh)["kinds"]["blade"]["axes"]
    assert axes["stance_width"]["value"] == 1.7 and axes["stance_width"]["clear"] and axes["stance_width"]["step"] == 0.4
    assert axes["hold"]["value"] == 1.0 and axes["hold"]["clear"] and axes["hold"]["step"] == pytest.approx(1.7 ** 0.5, abs=1e-3)
    assert axes["turn"]["clear"] is False and axes["turn"]["value"] == 0.0
    assert TS.clear_taste(prof) == {"stance_width": 1.7, "hold": 1.0}
    assert any(ln.startswith("stance_width") and "high = 1.7" in ln for ln in lines)


def test_the_taste_page_shows_progress_and_saves_a_tap(tmp_path, monkeypatch):
    import socket
    from PIL import Image
    gifs = []
    for n in ("base", "low"):
        p = tmp_path / f"{n}.gif"
        Image.new("RGB", (4, 4)).save(p)
        gifs.append(os.path.relpath(p, ROOT))
    man = {"title": "Taste: Probe (session 1)", "kind": "taste",
           "clips": {"taste:Probe:s1:stance_width": {"reference": gifs[0], "versions": {"base": gifs[0], "low": gifs[1]},
                                                     "pairs": [["low", "base"]]}}}
    mp = tmp_path / "m.json"
    with open(mp, "w", encoding="utf-8") as fh:
        json.dump(man, fh)
    monkeypatch.setattr(PW, "VERDICTS", str(tmp_path / "verdicts.json"))
    s = socket.socket()
    s.bind(("127.0.0.1", 0))
    port = s.getsockname()[1]
    s.close()
    threading.Thread(target=PW.serve, args=(str(mp), port), daemon=True).start()
    base = f"http://127.0.0.1:{port}"
    for _ in range(50):
        try:
            page = urllib.request.urlopen(base + "/").read().decode()
            break
        except OSError:
            import time
            time.sleep(0.1)
    assert "Which of the two do you like better" in page and "tally" not in page
    nxt = json.loads(urllib.request.urlopen(base + "/next").read())
    assert nxt["pairs_total"] == 1 and nxt["pairs_voted"] == 0 and "tally" not in nxt
    body = json.dumps({"clip": nxt["clip"], "a": nxt["a"], "b": nxt["b"], "winner": nxt["a"]}).encode()
    req = urllib.request.Request(base + "/vote", data=body, headers={"Content-Type": "application/json"}, method="POST")
    assert urllib.request.urlopen(req).status == 200
    with open(tmp_path / "verdicts.json", encoding="utf-8") as fh:
        saved = json.load(fh)["pairwise"]
    assert saved[-1]["clip"] == "taste:Probe:s1:stance_width" and saved[-1]["winner"] == nxt["a"]
    assert json.loads(urllib.request.urlopen(base + "/next").read())["pairs_voted"] == 1


REFUSED_WORDS = "without doing all this BS"


def test_making_or_serving_a_taste_session_is_refused_with_his_words(capsys):
    for argv in (["make", "Probe", "--dossier", "katana_kesa"], ["serve", "Probe"]):
        assert TS.main(argv) == 1
        out = json.loads(capsys.readouterr().out.strip().splitlines()[-1])
        assert out["status"] == "fail" and "REFUSED" in out["summary"] and REFUSED_WORDS in out["summary"], out
        assert "kit verdict anim" in out["next_action"] and "--serve" not in out["next_action"], out


def test_the_kit_command_refuses_a_session_and_still_shows_what_his_taps_taught(tmp_path):
    import shutil
    import subprocess
    lune = shutil.which("lune") or os.path.join(os.path.expanduser("~"), ".rokit", "bin", "lune.exe")
    env = {**os.environ, "KIT_GAME": "none", "PARALLAX_GAME": "none", "PARALLAX_ENFORCE": "off",
           "PARALLAX_ANIM_USAGE_LOG": str(tmp_path / "anim_usage.jsonl")}

    def kit(*args):
        r = subprocess.run([lune, "run", "kit", "anim", "taste", "TasteProbe", *args], cwd=ROOT, env=env,
                           capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=600)
        return r.returncode, r.stdout + r.stderr

    for args in (["--serve"], ["--dossier", "katana_kesa"], ["--serve", "--learn"]):
        code, out = kit(*args)
        assert code != 0 and "REFUSED - the owner rejected the taste session 1/10" in out and REFUSED_WORDS in out, (args, out)
    code, out = kit("--show")
    assert code == 0 and "taste profile:" in out, out
    r = subprocess.run([lune, "run", "kit", "anim", "taste", "--show"], cwd=ROOT, env=env, capture_output=True,
                       text=True, encoding="utf-8", errors="replace", timeout=600)
    assert r.returncode == 0 and "taste profile:" in r.stdout + r.stderr, r.stdout + r.stderr


def test_the_pairwise_page_never_serves_a_taste_session(tmp_path, capsys):
    man = tmp_path / "session_1.pairwise.json"
    man.write_text(json.dumps({"kind": "taste", "clips": {}}), encoding="utf-8")
    assert PW.main(["serve", str(man), "--port", "8799"]) == 2
    out = capsys.readouterr().out
    assert "REFUSED" in out and "1/10" in out, out
