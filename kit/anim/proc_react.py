"""proc_react.py — a PHYSICAL HIT REACTION built from its move dossier (mission 04-anim, the second action: the head
hook). The dossier's build names the base idle (a kit clip, e.g. BrawlerIdle: a fighter hit in stance), the hit (part,
direction, speed, spin, time) and the body's stiffness; MuJoCo (proc_physics.react) makes the reaction - the body
tracks its idle, takes the impulse, recovers - layered on the idle as the with-hit minus without-hit difference; the
feet are re-planted; the Hit event sits at the impact. The owner rated this route 'semi realistic, good job' (6/10,
2026-10-14); the dossier calibrates its size to the loved R6 reactions (react_measure.py, statistics only).
    python kit/anim/proc_react.py <dossier> [--out <clip.json>]"""
import copy
import json
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import clip as C  # noqa: E402
import motion_core as MC  # noqa: E402
import proc_dossier as DS  # noqa: E402
import proc_kick as PK  # noqa: E402
import proc_physics as PH  # noqa: E402


def base_clip(name, seconds):
    """the base idle (built by `kit anim <name>`), looped to `seconds`"""
    path = next((p for p in (os.path.join("build", "animations", f"{name}.clip.json"),
                             os.path.join("build", "animations", f"{name}.r6.clip.json")) if os.path.isfile(p)), None)
    if path is None:
        raise SystemExit(f"no built base clip '{name}': lune run kit anim {name}")
    c = json.load(open(path, encoding="utf-8"))
    fps = MC.clip_fps(c)
    n0, n = len(c["times"]), int(round(seconds * fps))
    out = copy.deepcopy(c)
    for j in out["joints"]:
        fr = c["joints"][j]["frames"]
        out["joints"][j]["frames"] = [fr[i % n0] for i in range(n)]
    out["times"] = [round(MC.frame_to_time(i, fps), 6) for i in range(n)]
    out["fps"] = int(round(fps)) if abs(fps - round(fps)) < 1e-6 else round(fps, 3)
    out["loop"] = False
    out.pop("events", None)
    out.pop("root", None)
    return out


HIT_KEYS = ("part", "dir", "speed", "spin", "t", "dur")


def build(d, hit=None, body=None, sim=None, name=None, *, verdict_edits=None):
    """-> (clip, the build used). hit: a candidate's own head-hit parameters (else the dossier's); body: its own
    body push (the hook's force reaching the torso; else the dossier's `body_hit`, if any)"""
    import importlib.util  # noqa: PLC0415

    if importlib.util.find_spec("mujoco") is None:
        raise RuntimeError(
            "proc_react requires 'mujoco' (not installed in this Python environment); "
            "run `lune run kit anim doctor` to inspect local physics readiness"
        )
    b = copy.deepcopy(d["build"])
    if sim:
        b["sim"] = {**(b.get("sim") or {}), **sim}
    h = {**b["hit"], **(hit or {})}
    b["hit"] = h
    applied_edits = []
    if verdict_edits:
        import verdict_feedback as VF  # noqa: PLC0415

        b, applied_edits = VF.apply_edits_for_route("proc_react", b, verdict_edits)
        h = dict(b["hit"])
    bh = {**b["body_hit"], **(body or {})} if b.get("body_hit") or body else None
    hits = [{k: h[k] for k in HIT_KEYS if k in h}]
    if bh:
        hits.append({k: {**h, **bh}[k] for k in HIT_KEYS if k in {**h, **bh}})
    base = base_clip(b["base"], b.get("seconds", 2.4))
    c, _ = PH.react(base, hits, w_joint=float(h.get("w_joint", 14.0)), neck_deg=b.get("neck_deg"), **(b.get("sim") or {}))
    c = MC.pin_planted_feet(c, PK.slide_ranges())
    # the Hit at the impact, settled on the head's snap using the clip's actual fps (never hardcoded 60)
    clip_fps = MC.clip_fps(c)
    c["events"] = [{"t": float(h["t"]), "name": "Hit", "by": h["part"]}]
    c["events"][0]["t"] = MC.snap_hit_to_local_peak(c, float(h["t"]), event_index=0, max_lag_frames=3)
    c["name"] = name or d["name"]
    c["dossier"] = d["name"]
    c.setdefault("source", {"kind": "proc_react"})
    if applied_edits:
        c["source"] = {**(c.get("source") or {}), "verdict_edits_applied": applied_edits}
    if b.get("polish"):
        import shared_polish as SP  # noqa: PLC0415
        c = SP.apply_default(c, b.get("polish"))
    import clip_beats as CB                                  # (its own beats: the blow and the settle after it, j6x7)
    hit_ev = next((e for e in (c.get("events") or []) if isinstance(e, dict) and e.get("name") == "Hit"), None)
    t_hit = float(hit_ev["t"]) if hit_ev is not None else float(h["t"])
    c["beats"] = CB.from_keys([(0.0, "before"), (t_hit, "hit"), (min(t_hit + 2.0 / clip_fps, float(c["times"][-1])), "recover")],
                              float(c["times"][-1]))
    b["hit"] = h
    if bh:
        b["body_hit"] = bh
    return c, b


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8")
    a = sys.argv[1:]
    d = DS.require(a[0])
    c, b = build(d)
    out = a[a.index("--out") + 1] if "--out" in a else os.path.join("build", "candidates", f"{d['name']}.base.clip.json")
    os.makedirs(os.path.dirname(out), exist_ok=True)
    json.dump(c, open(out, "w", encoding="utf-8"))
    r = DS.check(c, {**d, "build": b})
    m = C.metrics(c, C.load_rig("r6"))
    fails = [k for k, v in r["checks"].items() if not v["pass"]]
    print(json.dumps({"schema": 1, "status": "pass" if not fails and not m.get("problems") else "fail",
                      "summary": f"{d['name']}: built from {b['base']} + a {b['hit']['part']} hit -> {out}; dossier "
                                 + ("all checks pass" if not fails else f"fails {fails}")
                                 + (f"; engine {m['problems'][:2]}" if m.get("problems") else ""),
                      "next_action": f"python kit/anim/dossier_verify.py {out} --dossier {d['name']}"}))
